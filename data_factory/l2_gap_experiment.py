"""Controlled C1/C2/NL experiment for P0-4 gap compensation and P0-6 handoff.

Groups (all on the original six ablation tasks; C0 is historical only):
* C1: L1 -> lightweight L2 behavior plan with an empty catalog -> L3 with
  plan-faithful structured handoff;
* C2: L1 -> lightweight L2 behavior plan with real Top-N catalog retrieval -> L3
  with exact selected-Primitive contract handoff;
* NL: L1 -> natural-language L2 plan control (same empty catalog as C1) -> L3,
  isolating "an extra planning call" from "structured behavior representation".

L1 is executed once per task on a shared Store/run and reused by all groups
(virtual combined-pipeline cost is recorded separately from actual calls).  First-pass
L1/L2/L3 calls use the school ``UNIVERSITY_*`` channel (Qwen3.8-27B by default);
DeepSeek (``DEEPSEEK_*``) is used only for at most one repair per task per
group.  Every call is persisted in a TraceLedger with resumable idempotency;
completed calls replay without budget consumption or a new HTTP request.
No Primitive is bound, installed, promoted or executed; no frozen protocol is
changed; every record keeps ``training_eligible=False``.
"""
from __future__ import annotations

import argparse
import copy
import os
import time
from collections import Counter
from pathlib import Path

from jsonschema import Draft202012Validator

from . import gap_compensation as gaps
from . import l2_ablation as ablation
from . import l2_behavior_plan as bp
from . import l3_plan_handoff as handoff_mod
from . import layered_contrast as base
from . import layered_harness as layered
from .common.schema import ROOT, canonical, digest
from .common.storage import Store
from .repair_wiring import RepairBridge
from .retrieval_v012 import (
    DEFAULT_PROJECTION_MAX_CHARS,
    DEFAULT_PROJECTION_TOP_K,
)
from .teacher_schema import core_defs
from .teacher_tools import public
from .trace_ledger import (
    FAILURE_BUSINESS_SEMANTIC,
    FAILURE_ENVIRONMENT_INFRASTRUCTURE,
    FAILURE_SCHEMA_FORMAT,
    FAILURE_UNKNOWN_INSUFFICIENT_INFO,
    ROUTE_ENVIRONMENT_REPORT_ONLY,
    ROUTE_UPWARD_NO_REPAIR,
    TraceLedger,
    classify_failure,
    estimate_tokens,
    utc_now,
)

VERSION = 'l2-gap-experiment-0.1'
GROUPS = ('C1', 'C2', 'NL')
GROUP_LABELS = {
    'C1': 'L1→轻量 L2（空库）→L3（计划保真交接）',
    'C2': 'L1→轻量 L2（真实 Top-N）→L3（计划保真交接）',
    'NL': 'L1→自然语言 L2 规划→L3（对照）',
}
GROUP_SEQUENCES = {group: ('L1', 'L2', 'L3') for group in GROUPS}
GROUP_RUN_IDS = {
    'C1': 'df-l2-gap-20261221-C1',
    'C2': 'df-l2-gap-20261221-C2',
    'NL': 'df-l2-gap-20261221-NL',
}
SHARED_L1_ARM = 'SHARED-L1'
SHARED_L1_RUN_ID = 'df-l2-gap-20261221-shared-L1'
SHARED_STORE_DIR = 'shared-L1'

DEFAULT_STORE_ROOT = Path('/tmp/minari-df-l2-gap-20261221')
DEFAULT_REPORT_PATH = ROOT / 'reports' / 'data_factory' / 'L2_GAP_COMPENSATION_20261221.md'
DEFAULT_PREFLIGHT_LOG = 'preflight.json'
DEFAULT_CONFIG_PATH = ROOT / 'configs' / 'data_factory.json'
DEFAULT_MAX_OUTPUT_TOKENS = 8192
DEFAULT_TIMEOUT_SECONDS = 360
DEFAULT_MIN_INTERVAL_SECONDS = 6.8
DEFAULT_MAX_TRANSPORT_RETRIES = 2
DEFAULT_TRANSPORT_BACKOFF_SECONDS = 2.0
DEFAULT_RATE_LIMIT_BACKOFF_SECONDS = 15.0
DEFAULT_RETRY_BACKOFF_CAP_SECONDS = 60.0
DEFAULT_COMPENSATION_CAP_PER_TASK = 1
DEFAULT_REPAIR_CAP_PER_TASK = 1
DEFAULT_RETRY_RESERVE_PER_GROUP = 6
DEFAULT_SHARED_L1_RETRY_RESERVE = 10
DEFAULT_MAX_TOKENS_PER_GROUP = 200000
DEFAULT_MAX_TOKENS_SHARED_L1 = 100000
DEFAULT_MAX_TOKENS_TOTAL = 700000
DEFAULT_RETRIEVAL_TOP_N = DEFAULT_PROJECTION_TOP_K
DEFAULT_RETRIEVAL_MAX_CHARS = DEFAULT_PROJECTION_MAX_CHARS

HANDOFF_RECORD_KIND = 'l2-l3-plan-handoff'
L1_REUSE_RECORD_KIND = 'l2-gap-l1-reuse'

EVALUATION_POLICY = {
    'same_task_obligations': True,
    'same_hidden_oracle': True,
    'first_pass_frozen': True,
    'diagnostic_repair_max_per_task_group': 1,
    'diagnostic_repair_excluded_from_first_pass': True,
    'plan_fidelity_required': False,
    'reuse_claim_requires_code_evidence': True,
    'execution_reuse_verification': False,
    'same_model_route_fallback_only': True,
    'paid_model_switch_allowed': False,
    'training_eligible': False,
}


def classify_infrastructure_error(error_or_row):
    """Separate transport, 429, 402 and other infra failures deterministically."""
    parts = []
    status_code = None
    if isinstance(error_or_row, BaseException):
        parts.extend([type(error_or_row).__name__, str(error_or_row)])
        status_code = getattr(error_or_row, 'status_code', None)
        parts.extend([str(getattr(error_or_row, 'kind', '') or '')])
        details = getattr(error_or_row, 'details', None)
    elif isinstance(error_or_row, dict):
        error = error_or_row.get('error') if isinstance(error_or_row.get('error'), dict) else {}
        details = error.get('details') if isinstance(error.get('details'), dict) else {}
        parts.extend([
            str(error_or_row.get('status') or ''),
            str(error_or_row.get('transport') or ''),
            str(error_or_row.get('reason') or ''),
            str(error.get('error_type') or ''),
            str(error.get('reason') or ''),
            str(details.get('kind') or ''),
        ])
        status_code = details.get('status_code')
    elif isinstance(error_or_row, str):
        parts.append(error_or_row)
    else:
        details = {}
        parts.append(str(error_or_row))
    if status_code is None and isinstance(details, dict):
        status_code = details.get('status_code')
    text = ' '.join(part for part in parts if part).lower()
    if ('interrupted' in text or 'unknown-outcome' in text
            or 'unknown_outcome' in text):
        return 'interrupted_unknown_outcome'
    if (status_code == 402 or 'http 402' in text or 'payment required' in text
            or 'insufficient balance' in text):
        return 'insufficient_balance_402'
    if status_code == 429 or 'http 429' in text or 'rate limit' in text or 'rate_limit' in text:
        return 'rate_limit_429'
    if ('provider transport failed' in text or 'transport' in text
            or 'timeout' in text or 'connection' in text):
        return 'transport'
    if (status_code in {500, 502, 503, 504}
            or any('http ' + str(code) in text for code in (500, 502, 503, 504))):
        return 'provider_5xx'
    if ('empty' in text or 'missing message content' in text
            or 'malformed' in text):
        return 'empty_or_malformed_response'
    if 'callcapreached' in text or 'cap reached' in text or 'budget' in text:
        return 'budget_cap'
    return 'other_infrastructure'


def _infra_breakdown(rows, retries=()):
    by_kind = Counter()
    by_status = Counter()
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        status = str(row.get('status') or '')
        if status not in {'INFRASTRUCTURE_ERROR', 'PROVIDER_ERROR'}:
            continue
        by_status[status] += 1
        by_kind[classify_infrastructure_error(row)] += 1
    retry_counts = Counter()
    for event in retries or ():
        if isinstance(event, dict):
            retry_counts[str(event.get('retry_reason') or 'unknown')] += 1
    return {
        'total': sum(by_kind.values()),
        'by_kind': dict(sorted(by_kind.items())),
        'by_status': dict(sorted(by_status.items())),
        'retries_by_reason': dict(sorted(retry_counts.items())),
        'counts_as_reasoning_error': False,
        'training_eligible': False,
    }


def _error_diagnostics(error):
    if error is None:
        return {}
    details = copy.deepcopy(getattr(error, 'details', {}) or {})
    code = (details.get('code') or getattr(error, 'code', None)
            or (error.get('error_type') if isinstance(error, dict) else None))
    if not code and details.get('constraint'):
        code = 'SCHEMA_' + str(details['constraint']).upper()
    field = details.get('field') or getattr(error, 'field', None)
    error_class = details.get('error_class') or getattr(error, 'error_class', None)
    if not error_class:
        if isinstance(error, base.SCHEMA_GATE_ERRORS) or str(code or '').startswith('SCHEMA_'):
            error_class = 'FORMAT'
        elif getattr(error, 'repair_category', None) == 'MODEL_ERROR':
            error_class = 'SEMANTIC'
    result = {}
    if code:
        result['error_code'] = str(code)
    if field:
        result['error_field'] = field
    if error_class:
        result['error_class'] = str(error_class)
    return result


class ExperimentBlocked(RuntimeError):
    """Configuration or budget block; carries environment names only."""

    def __init__(self, reasons, *, stage='configuration'):
        self.reasons = list(reasons)
        self.stage = stage
        super().__init__('; '.join(self.reasons) or 'blocked')


class ExperimentBudget(ablation.AblationBudget):
    """Enforce token ceilings at the actual HTTP reservation boundary."""

    def __init__(self, *args, token_check=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.token_check = token_check

    def consume(self, *, kind, role_id=None):
        if self.token_check is not None and not self.token_check():
            raise base.CallCapReached()
        return super().consume(kind=kind, role_id=role_id)



class FreeRouteRoleProducer(ablation.AblationRoleProducer):
    """Free local OpenAI-compatible route for same-model fallback.

    The school channel is tried first.  If it fails after its bounded retries
    (transport/429/service), the same demonstration model can be served by the
    configured free route (``FREE_LLM_*``) without changing model identity.
    Every HTTP attempt still consumes the same budget and is recorded in the
    retry tracker; credential/base URL values are never persisted.
    """

    def __init__(self, *, environ=None, budget=None, timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                 max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS, rate_limiter=None,
                 max_transport_retries=DEFAULT_MAX_TRANSPORT_RETRIES,
                 transport_backoff_seconds=DEFAULT_TRANSPORT_BACKOFF_SECONDS,
                 rate_limit_backoff_seconds=DEFAULT_RATE_LIMIT_BACKOFF_SECONDS,
                 retry_backoff_cap_seconds=DEFAULT_RETRY_BACKOFF_CAP_SECONDS,
                 sleep=time.sleep, store=None, run_id=None, arm=None,
                 retry_tracker=None, model=None):
        env = os.environ if environ is None else environ
        super().__init__(
            environ=env, transport=None, budget=budget, provider_name='deepseek',
            timeout_seconds=timeout_seconds,
            max_output_tokens=max_output_tokens, rate_limiter=rate_limiter,
            max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds,
            retry_backoff_cap_seconds=retry_backoff_cap_seconds, sleep=sleep,
            store=store, run_id=run_id, arm=arm, retry_tracker=retry_tracker,
        )
        api_key = str(env.get('FREE_LLM_API_KEY', '')).strip()
        base_url = str(env.get('FREE_LLM_BASE_URL', '')).strip().rstrip('/')
        env_names = dict(api_key='FREE_LLM_API_KEY', base_url='FREE_LLM_BASE_URL',
                         model='UNIVERSITY_MODEL')
        if api_key and base_url:
            self.provider = 'free-router'
            self._api_key = api_key
            self._endpoint = base._chat_completions_url(base_url)
            self._model = (model or str(env.get('UNIVERSITY_MODEL', '')).strip()
                           or 'qwen3.8-27b')
            self.model = self._model
            self.configured = True
            self.env_status = dict(status='READY', missing=[], env_names=env_names,
                                   reason=None, model_source='same_as_school_model')
        else:
            self.provider = 'free-router'
            self._api_key = None
            self._endpoint = None
            self._model = None
            self.model = 'UNKNOWN'
            self.configured = False
            self.env_status = dict(
                status='BLOCKED', missing=[n for n, v in (
                    ('FREE_LLM_API_KEY', api_key), ('FREE_LLM_BASE_URL', base_url)) if not v],
                env_names=env_names, reason='free route is not configured')


class RouteFallbackProducer:
    """Try the school route first, then the configured free route for the same model."""

    name = 'l2-gap-route-fallback-producer'

    def __init__(self, primary, fallback=None, *, store=None, run_id=None,
                 prefer_fallback=False):
        self.primary = primary
        self.fallback = fallback
        self.store = store
        self.run_id = run_id
        self.provider = getattr(primary, 'provider', 'university')
        self.model = getattr(primary, 'model', 'UNKNOWN')
        self.mode = getattr(primary, 'mode', 'real')
        self.budget = getattr(primary, 'budget', None)
        self.retry_tracker = getattr(primary, 'retry_tracker', None)
        self.retry_events = getattr(primary, 'retry_events', [])
        primary_model = getattr(primary, 'model', None)
        fallback_model = getattr(fallback, 'model', None) if fallback is not None else None
        self.fallback_same_model = bool(
            primary_model and fallback_model and primary_model == fallback_model)
        self.configured = bool(
            getattr(primary, 'configured', False)
            or (fallback is not None and getattr(fallback, 'configured', False)))
        self.env_status = getattr(primary, 'env_status', None)
        self.prefer_fallback = bool(prefer_fallback and self._can_fallback())
        self.fallback_calls = 0
        self.fallback_blocked_model_mismatch = 0
        self.route_switched = False
        self.route_events = []

    def _can_fallback(self):
        return bool(self.fallback is not None
                    and getattr(self.fallback, 'configured', False)
                    and self.fallback_same_model)

    def _record_blocked_fallback(self, role_id, task_id, call_kind):
        self.fallback_blocked_model_mismatch += 1
        self._public_event(
            'l2-gap-route-fallback-blocked', role=role_id, task_id=task_id,
            call_kind=call_kind,
            reason='fallback_model_must_match_primary_model',
        )

    @property
    def provider_retries(self):
        return sum(getattr(p, 'provider_retries', 0)
                   for p in (self.primary, self.fallback) if p is not None)

    @property
    def rate_limit_retries(self):
        return sum(getattr(p, 'rate_limit_retries', 0)
                   for p in (self.primary, self.fallback) if p is not None)

    @property
    def transport_retries(self):
        return sum(getattr(p, 'transport_retries', 0)
                   for p in (self.primary, self.fallback) if p is not None)

    def _public_event(self, kind, **fields):
        row = dict(version=VERSION, kind=kind, run_id=self.run_id,
                   primary_provider=self.provider, primary_model=self.model,
                   fallback_provider='free-router',
                   fallback_model=(getattr(self.fallback, 'model', None)
                                   if self.fallback is not None else None),
                   timestamp=utc_now(), training_eligible=False)
        row.update(fields)
        public(row)
        self.route_events.append(copy.deepcopy(row))
        if self.store is not None and self.run_id:
            try:
                self.store.append('raw', f'{kind}:{self.run_id}:{len(self.route_events)}', row)
            except Exception:
                pass
        return row

    def _switch(self, reason, error=None):
        if self.route_switched or not self._can_fallback():
            return
        self.route_switched = True
        self.prefer_fallback = True
        self._public_event(
            'l2-gap-route-switch', reason=reason,
            error_type=(type(error).__name__ if error is not None else None),
        )

    def _record_fallback_call(self, role_id, task_id, call_kind, error):
        self.fallback_calls += 1
        self._public_event(
            'l2-gap-route-fallback', role=role_id, task_id=task_id,
            call_kind=call_kind,
            reason='primary_route_failed_after_bounded_retries',
            error_type=(type(error).__name__ if error is not None else None),
        )

    def propose(self, request):
        role_id = request.get('role', {}).get('id')
        task_id = request.get('projection', {}).get('node_id')
        if self.prefer_fallback and self._can_fallback():
            self._record_fallback_call(role_id, task_id, 'initial', None)
            return self.fallback.propose(request)
        try:
            return self.primary.propose(request)
        except base.ProviderCallError as error:
            if not self._can_fallback():
                if self.fallback is not None and getattr(self.fallback, 'configured', False):
                    self._record_blocked_fallback(role_id, task_id, 'initial')
                raise
            self._switch('primary_route_failed', error)
            self._record_fallback_call(role_id, task_id, 'initial', error)
            return self.fallback.propose(request)

    def repair(self, *, role_id, response_schema, packet):
        visible = (packet or {}).get('visible') or {}
        task_id = (visible.get('projection') or {}).get('node_id')
        if self.prefer_fallback and self._can_fallback():
            self._record_fallback_call(role_id, task_id, 'repair', None)
            return self.fallback.repair(role_id=role_id, response_schema=response_schema,
                                        packet=packet)
        try:
            return self.primary.repair(role_id=role_id, response_schema=response_schema,
                                       packet=packet)
        except base.ProviderCallError as error:
            if not self._can_fallback():
                if self.fallback is not None and getattr(self.fallback, 'configured', False):
                    self._record_blocked_fallback(role_id, task_id, 'repair')
                raise
            self._switch('primary_route_failed', error)
            self._record_fallback_call(role_id, task_id, 'repair', error)
            return self.fallback.repair(role_id=role_id, response_schema=response_schema,
                                        packet=packet)


class EmptyCatalogExecutor:
    """Read-only empty catalog used by C1 and the NL control group."""

    name = 'empty-catalog'

    def __init__(self):
        self.catalog = {}
        self.providers = {}
        self.contracts = {}
        self.snapshot = {'catalog': 'empty', 'providers': 'empty'}

    def bind(self, node, identifier):
        return dict(status='UNKNOWN',
                    reason='no operator input contract/exact domain is unavailable')


def _obj(properties, required=None):
    return dict(type='object', additionalProperties=False, properties=properties,
                required=list(properties) if required is None else list(required))


def _text(limits, *, min_length=0, max_chars=None):
    return {'type': 'string', 'minLength': min_length,
            'maxLength': limits['max_text_chars'] if max_chars is None else max_chars}


def lightweight_l2_output_schema(projection, limits=None):
    """Narrow L2 schema for C1/C2: lightweight behavior plan or explicit gap only."""
    resolved = layered.resolve_limits(limits)
    node_id = projection.get('node_id') if isinstance(projection, dict) else None
    has_primitives = isinstance(projection, dict) and 'primitives' in projection
    allowed = (sorted(set(projection.get('primitives') or [])) if has_primitives else None)
    branch = bp.behavior_plan_branch(
        target=node_id if isinstance(node_id, str) and node_id else None,
        allowed_primitives=allowed, limits=resolved,
    )
    target_schema = {'const': node_id} if isinstance(node_id, str) and node_id else layered._target()
    gap_message = layered._gap_message_schema('L2', target_schema, resolved)
    defs = {'profile_type': core_defs()['profile_type']}
    return layered._schema_document({'oneOf': [branch, gap_message], '$defs': defs})


def lightweight_l2_validator(projection, limits=None):
    resolved = layered.resolve_limits(limits)

    def validate(value):
        if not isinstance(value, dict):
            raise layered.LayeredSchemaError('L2', 'output must be an object')
        if value.get('kind') == 'l2_need_context':
            return layered.validate_role_output('L2', value, projection=projection, limits=resolved)
        if value.get('kind') != 'l2_behavior_plan':
            raise layered.LayeredSchemaError(
                'L2', 'C1/C2 lightweight groups only accept l2_behavior_plan or l2_need_context')
        try:
            bp.validate_behavior_plan(value, projection=projection, limits=resolved)
        except ValueError as error:
            if isinstance(error, layered.LayeredSchemaError):
                raise
            details = copy.deepcopy(getattr(error, 'details', {}) or {})
            code = details.pop('code', None) or getattr(error, 'code', 'BEHAVIOR_PLAN_INVALID')
            field = details.pop('field', None) or getattr(error, 'field', None)
            error_class = details.pop('error_class', None) or getattr(error, 'error_class', 'FORMAT')
            details.pop('role', None)
            details.pop('reason', None)
            raise layered.LayeredSchemaError(
                'L2', str(error), code=code, field=field,
                error_class=error_class, **details) from error
        return value

    return validate


def nl_plan_output_schema(projection, limits=None):
    """Narrow L2 schema for the natural-language planning control group."""
    resolved = layered.resolve_limits(limits)
    node_id = projection.get('node_id') if isinstance(projection, dict) else None
    target_schema = {'const': node_id} if isinstance(node_id, str) and node_id else layered._target()
    plan_branch = _obj({
        'kind': {'const': 'l2_natural_plan'},
        'schema_version': {'const': 'l2_natural_plan_v1'},
        'target': copy.deepcopy(target_schema),
        'plan_text': _text(resolved, min_length=1, max_chars=resolved['max_text_chars']),
    }, ['kind', 'target', 'plan_text'])
    gap_message = layered._gap_message_schema('L2', target_schema, resolved)
    return layered._schema_document({'oneOf': [plan_branch, gap_message]})


def nl_plan_validator(projection, limits=None):
    resolved = layered.resolve_limits(limits)
    document = nl_plan_output_schema(projection, limits=resolved)

    def validate(value):
        if not isinstance(value, dict):
            raise layered.LayeredSchemaError('L2', 'output must be an object')
        if value.get('kind') == 'l2_need_context':
            return layered.validate_role_output('L2', value, projection=projection, limits=resolved)
        errors = sorted(Draft202012Validator(document).iter_errors(value),
                        key=lambda error: (str(error.path), error.message))
        if errors:
            first = errors[0]
            raise layered.LayeredSchemaError(
                'L2', f'l2_natural_plan_v1: {first.json_path}: {first.message}',
                code='L2_NATURAL_PLAN_SCHEMA', field=first.json_path,
                error_class='FORMAT', constraint=first.validator,
                expected=first.validator_value, actual=first.instance)
        node_id = projection.get('node_id') if isinstance(projection, dict) else None
        if isinstance(node_id, str) and value.get('target') != node_id:
            raise layered.LayeredSchemaError(
                'L2', 'output target differs from projected node_id',
                code='L2_NATURAL_PLAN_TARGET', field='$.target',
                error_class='SEMANTIC', expected=node_id, actual=value.get('target'))
        return value

    return validate


def structured_l2_prompt(base_prompt):
    """Concise experiment-only L2 prompt (avoids repeating unused branches)."""
    del base_prompt
    return (
        '你是 Minari L2 行为推理教师。只输出一个 JSON 对象：l2_behavior_plan 或 l2_need_context；'
        '不要输出 BIR、Python 代码、解释或私有推理。\n'
        '- target 复制投影 node_id；schema_version、有效目录 revision、待审提案的常规样板字段由 Harness '
        '确定性填充并记录，不要重复抄写。\n'
        '- steps 表达行为顺序与依赖；仅投影 primitives 中明确授权且非 reference_only 的候选可写 primitive_ref。'
        ' reference_candidates 只能作为参考，不得据此绑定、安装、执行或声称已认证；缺失行为用 '
        'implementation_obligation，并在 proposals 中只写必要契约（名称、输入输出、requires/ensures/effects）。\n'
        '- 外部符号只能来自 bcs/symbol_scope；中间结果可创建局部输出 ID；return 只能是一个引用。\n'
        '- 省略空可选字段；不要重复描述同一约束。若任务已充分指定，不要以询问用户或缺少需求为由停止。'
    )


def nl_l2_prompt(base_prompt):
    """Concise natural-language control prompt with the same context policy."""
    del base_prompt
    return (
        '你是 Minari L2 自然语言规划对照教师。只输出 l2_natural_plan 或 l2_need_context JSON 对象。'
        ' l2_natural_plan 的 plan_text 写出实现步骤、边界条件、可参考的平台能力和 L3 需局部实现的行为；'
        '参考能力仅作参考，不得声称已绑定或已认证。不要输出 BIR、l2_behavior_plan、Python 代码或工具调用。'
        ' target 复制投影 node_id，schema_version 可由 Harness 补齐。若任务已充分指定，不要以询问用户为由停止。'
    )


def l3_prompt_for_group(base_prompt, group):
    """Unified L3 prompt for every group: shared obligations, no forced self-proof."""
    del base_prompt, group
    return (
        '你是 Minari L3 局部实现教师。只输出一个 l3_local_edit 或 l3_need_context JSON 对象，'
        '无 Markdown、解释或私有推理。\n'
        '- target/path/base_hash 由上下文唯一确定；省略或抄错这些回显字段时由 Harness 填充并记录，'
        '行为选择、行范围与代码仍由你负责。\n'
        '- 依据 plan_handoff 中的 L1 契约、L2 计划和同一任务级义务清单提出有界编辑。'
        ' selected_primitives 只是精确契约参考（binding_authorized=false、executable=false）；'
        'reference_only 候选只能参考，不得声称调用了已认证 Primitive，可局部实现或适配。\n'
        '- plan_fidelity 是可选诊断记录，不是额外语义证明；若提供，不得声明 contract_change 或 '
        'error_ignoring；需要改变契约时返回 l3_need_context 上行。\n'
        '- 编辑必须位于 region 内并精确匹配 original/prefix/suffix；无法形成合法编辑时返回 l3_need_context。'
    )


def _source_instruction(task):
    return ablation._l3_source_instruction(task)


def _prepare_l2_projection(task, group, l1_content, ctx):
    executor = ctx['empty_executor'] if group in ('C1', 'NL') else ctx['retrieval_executor']
    projection = ablation._l2_projection(
        task, l1_content=l1_content, executor=executor,
        top_n=ctx.get('retrieval_top_n', DEFAULT_RETRIEVAL_TOP_N),
        max_chars=ctx.get('retrieval_max_chars', DEFAULT_RETRIEVAL_MAX_CHARS),
    )
    if group == 'C1':
        projection['primitives'] = []
        projection['task'] = projection['task'] + (
            '\n\n[实验 C1] 空库：没有可复用 Primitive。请输出 l2_behavior_plan，'
            '用 implementation_obligation 与 proposals 表达待实现行为，交给 L3 局部实现。'
        )
    elif group == 'C2':
        # Retrieval candidates are visible observations only.  Do not copy them
        # into projection.primitives: that would silently authorize reference
        # candidates merely because they appeared in the candidate list.
        pp = projection.get('primitive_projection') or {}
        reference_ids = [row.get('id') for row in (pp.get('reference_candidates') or [])
                         if isinstance(row, dict) and isinstance(row.get('id'), str)]
        formal_ids = [row.get('id') for row in (pp.get('formal_candidates') or [])
                      if isinstance(row, dict) and isinstance(row.get('id'), str)]
        projection['task'] = projection['task'] + (
            '\n\n[实验 C2] 真实 Top-N 检索：primitive_projection 列出目录候选；'
            'reference_candidates 仅为参考（reference_only=true，binding_authorized=false，executable=false），'
            '未在 primitives 明确授权的参考候选不得写 primitive_ref，不得声称绑定/执行已认证 Primitive。'
            ' formal_candidates 也只有同时列在 primitives 时才可按精确 ID/revision 计划引用。'
            '其余行为用 implementation_obligation，交给 L3 按契约局部实现或适配。'
            ' 当前 formal=' + str(len(formal_ids)) + '，reference_only=' + str(len(reference_ids)) + '。'
        )
    else:
        projection['primitives'] = []
        projection['task'] = projection['task'] + (
            '\n\n[实验 NL 对照组] 不提供结构化行为计划，请输出 l2_natural_plan 自然语言计划。'
        )
    return bp.apply_candidate_permissions(projection)


def _build_handoff_and_l3_projection(task, group, l1_content, l2_content, l2_projection):
    handoff = handoff_mod.build_l3_plan_handoff(
        node_id=task['id'], l1_content=l1_content, l2_content=l2_content,
        l2_projection=l2_projection,
        task=task, constraints=task.get('constraints'),
        path=task['path'], region=task['region'], base_hash=task['base_hash'],
        source=task['source'], repo_files={task['path']: task['source']},
        require_fidelity=False,
    )
    constraints = []
    for item in task.get('constraints') or []:
        if isinstance(item, str) and item.strip() and item not in constraints:
            constraints.append(item)
    task_text = task['task'] + '\n\n' + _source_instruction(task)
    task_text += (
        '\n\n[交接] 先阅读 plan_handoff：L1 目标/契约、L2 计划、selected_primitives 的精确版本/契约、'
        'pending_behaviors、edit_boundary/base_hash 与 verification_mapping。'
        ' selected_primitives 仅为契约参考（binding_authorized=false、executable=false），'
        '不得声称调用了已认证 Primitive；reference_only 候选只能参考，可局部实现或适配。'
        ' 语义正确性按同一任务级义务清单与隐藏验证判断；plan_fidelity 是可选诊断记录，'
        '不是额外语义证明。需要修改契约时返回 l3_need_context 上行。'
    )
    return handoff, dict(
        node_id=task['id'], task=task_text, constraints=constraints,
        path=task['path'], region=dict(task['region']), base_hash=task['base_hash'],
        plan_handoff=handoff,
    )


def _record_for(runtime, invocation_id):
    for row in reversed(runtime.trajectory.records):
        if row.get('kind') == 'layered-role-trajectory' and row.get('invocation_id') == invocation_id:
            return row
    return None


def _invoke_role(runtime, producer, adapter, task, role_id, projection, *, trajectory_id,
                 invocation_id, run_id, ledger, attempt=1, call_kind='original',
                 response_schema=None, system_prompt=None, validator=None):
    before_attempts = adapter.repair_attempts
    before_verified = adapter.repair_verified
    message = None
    error = None
    try:
        message = runtime.invoke(
            role_id, projection, trajectory_id=trajectory_id,
            invocation_id=invocation_id, run_id=run_id,
            task_id=task['id'], attempt=attempt, call_kind=call_kind,
            response_schema=response_schema, system_prompt=system_prompt,
            validator=validator,
        )
    except Exception as exc:
        error = exc
    key = ledger.idempotency_key(run_id, task['id'], role_id, attempt, call_kind)
    row = ledger.get(key)
    attempted = bool(row and row.get('completed'))
    if not attempted and getattr(runtime.invoker, 'last_call_reused', False):
        attempted = True
    schema_failed = bool(row and row.get('status') == 'SCHEMA_ERROR')
    repair_attempted = adapter.repair_attempts > before_attempts
    repair_verified = adapter.repair_verified > before_verified
    record = _record_for(runtime, invocation_id) or {}
    repair = copy.deepcopy(record.get('repair') or {})
    return dict(message=message, error=error, ledger_row=row, attempted=attempted,
                schema_failed=schema_failed, repair_attempted=repair_attempted,
                repair_verified=repair_verified, repair=repair)


def _verification_counts(verification):
    cases = ((verification.get('test_result') or {}).get('cases') or [])
    total = len(cases)
    passed = sum(1 for row in cases if row.get('status') == 'PASS')
    return dict(passed=passed, total=total, failed=total - passed,
                status=verification.get('status'))


def _new_first_pass(task):
    return dict(original_calls=0, schema_errors=0, schema_error_task=False,
                cases_passed=0, cases_total=len(task['hidden_cases']),
                business_pass=False, compensation_used=False,
                unknown_gap=False, environment_error=False, l2_to_l3_arrived=False,
                plan_faithful=False, plan_fidelity_observed=False,
                interface_verified=False, frozen=False)


def _task_reuse_value_assessment(task, group):
    """Conservative assessment for whole-task ablation fixtures."""
    return {
        'assessed': True,
        'has_reuse_value': False,
        'scope': 'task_local_only',
        'generic_candidate': False,
        'rationale': (
            f'Group {group} task {task["id"]} has only whole-task fixture verification; '
            'no independent per-behavior or reusable CP evidence is established.'
        ),
        'training_eligible': False,
    }


def _new_post_repair(task):
    return dict(cases_passed=0, cases_total=len(task['hidden_cases']),
                business_pass=False)


def _append_feedback(projection, feedback):
    updated = copy.deepcopy(projection)
    existing = list(updated.get('feedback') or [])
    known = {canonical(row) for row in existing}
    for row in feedback or []:
        if not isinstance(row, dict) or not row.get('code'):
            continue
        marker = canonical(row)
        if marker not in known:
            existing.append(copy.deepcopy(row))
            known.add(marker)
    updated['feedback'] = existing[:64]
    return updated


def _ensure_l1_reuse_record(store, *, run_id, task_id, l1_outcome, shared_store_path):
    row = l1_outcome.get('ledger_row') or {}
    record = dict(
        version=VERSION, kind=L1_REUSE_RECORD_KIND, run_id=run_id, task_id=task_id,
        shared_run_id=SHARED_L1_RUN_ID,
        shared_store=str(shared_store_path),
        shared_ledger_key=row.get('idempotency_key'),
        shared_raw_ref=row.get('raw_ref'),
        shared_status=row.get('status'),
        prompt_tokens=int(row.get('prompt_tokens') or 0),
        completion_tokens=int(row.get('completion_tokens') or 0),
        total_tokens=int(row.get('total_tokens') or 0),
        estimated=bool(row.get('estimated')),
        l1_message_digest=(digest(l1_outcome['message']['content'])
                           if l1_outcome.get('message') else None),
        virtual_cost_tokens=int(row.get('total_tokens') or 0),
        training_eligible=False,
    )
    public(record)
    record_id = f'{L1_REUSE_RECORD_KIND}:{run_id}:{task_id}'
    try:
        store.append('raw', record_id, record)
    except Exception:
        pass
    return record


def _record_plan_handoff(store, *, trajectory_id, handoff, l2_content, group):
    row = dict(
        version=VERSION, kind=HANDOFF_RECORD_KIND, trajectory_id=trajectory_id,
        group=group, handoff_digest=handoff.get('handoff_digest'),
        node_id=handoff.get('node_id'),
        l2_plan_kind=((handoff.get('l2_plan') or {}).get('kind')
                      if isinstance(handoff.get('l2_plan'), dict) else None),
        l2_plan_digest=((handoff.get('l2_plan') or {}).get('plan_digest')
                        if isinstance(handoff.get('l2_plan'), dict) else None),
        selected_primitives=[row.get('primitive_id') for row in handoff.get('selected_primitives') or []],
        pending_behaviors=[row.get('id') for row in handoff.get('pending_behaviors') or []],
        accountability=[row.get('id') for row in handoff.get('accountability') or []],
        require_fidelity=handoff.get('require_fidelity'),
        binding_authorized=False, executable=False, training_eligible=False,
    )
    public(row)
    try:
        store.append('raw', f'{HANDOFF_RECORD_KIND}:{digest([trajectory_id, handoff.get("handoff_digest")])}', row)
    except Exception:
        pass
    return row


def _attach_cost_metrics(result, ledger, producer, run_id, *, l1_reuse=None, shared_ledger=None):
    rows = [row for row in ledger.completed_calls(run_id)
            if str(row.get('task_id')) == str(result['id'])]
    tracker_events = getattr(getattr(producer, 'retry_tracker', None), 'events', None)
    if tracker_events is None:
        tracker_events = getattr(producer, 'retry_events', [])
    retries = [row for row in tracker_events if str(row.get('task_id')) == str(result['id'])]
    original = [row for row in rows if row.get('call_kind') == 'original']
    repairs = [row for row in rows if row.get('call_kind') == 'repair']
    result['first_pass']['original_calls'] = len(original)
    result['first_pass']['schema_errors'] = sum(
        1 for row in original if row.get('status') == 'SCHEMA_ERROR')
    result['first_pass']['schema_error_task'] = result['first_pass']['schema_errors'] > 0
    result['first_pass']['environment_error'] = any(
        row.get('status') == 'INFRASTRUCTURE_ERROR' for row in original)
    result['first_pass']['unknown_gap'] = any(
        row.get('outcome') == 'UNKNOWN_INSUFFICIENT_INFO'
        or row.get('status') == 'UNKNOWN_INSUFFICIENT_INFO' for row in original)
    result['calls'] = dict(
        original=len(original), repair=len(repairs),
        transport_retries=len(retries), logical_total=len(rows),
        total_http_attempts=len(rows) + len(retries),
    )
    result['tokens'] = dict(
        prompt=sum(int(row.get('prompt_tokens') or 0) for row in rows),
        completion=sum(int(row.get('completion_tokens') or 0) for row in rows),
        total=sum(int(row.get('total_tokens') or 0) for row in rows),
        estimated_calls=sum(1 for row in rows if row.get('estimated')),
    )
    if l1_reuse is not None:
        result['l1_reuse'] = copy.deepcopy(l1_reuse)
        result['virtual_tokens'] = dict(
            prompt=result['tokens']['prompt'] + int(l1_reuse.get('prompt_tokens') or 0),
            completion=result['tokens']['completion'] + int(l1_reuse.get('completion_tokens') or 0),
            total=result['tokens']['total'] + int(l1_reuse.get('total_tokens') or 0),
        )
        result['virtual_calls'] = dict(
            actual_group_original=len(original),
            actual_group_repair=len(repairs),
            shared_l1=1,
            virtual_total_original=len(original) + 1,
        )
    result['ledger_duration_ms'] = sum(int(row.get('duration_ms') or 0) for row in rows)
    result['infrastructure'] = _infra_breakdown(rows, retries)
    result['training_eligible'] = False
    return result


def _base_terminal(task, group, state, detail, *, first_pass, post_repair, repair_events=None,
                   l2_summary=None, l3_summary=None, compensation_summary=None,
                   failure_category=None, failure_route=None, counts_as_reasoning_error=None,
                   gap_event=None):
    result = dict(
        id=task['id'], task_id=task['id'], group=group, function=task['function'],
        path=task['path'], state=state, detail=detail,
        first_pass=copy.deepcopy(first_pass), post_repair=copy.deepcopy(post_repair),
        repair_events=copy.deepcopy(repair_events or []),
        l2=copy.deepcopy(l2_summary or {}),
        l3=copy.deepcopy(l3_summary or {}),
        compensation=copy.deepcopy(compensation_summary or {}),
        training_eligible=False,
    )
    if failure_category is not None:
        result['failure_category'] = failure_category
    if failure_route is not None:
        result['failure_route'] = failure_route
    if counts_as_reasoning_error is not None:
        result['counts_as_reasoning_error'] = bool(counts_as_reasoning_error)
    if gap_event is not None:
        result['trusted_event'] = copy.deepcopy(gap_event)
    return result


def _finish_infra_or_error(task, group, role_id, invoked, *, first_pass, post_repair,
                           repair_events, l2_summary=None, l3_summary=None,
                           compensation_summary=None, controller=None):
    error = invoked['error']
    detail = ablation.classify_failure(error)
    diagnostics = _error_diagnostics(error)

    def decorate(result, *, infrastructure=False):
        if diagnostics.get('error_code'):
            result['failure_error_code'] = diagnostics['error_code']
        if diagnostics.get('error_field'):
            result['failure_field'] = diagnostics['error_field']
        if diagnostics.get('error_class'):
            result['failure_error_class'] = diagnostics['error_class']
        if infrastructure:
            result['infrastructure_kind'] = classify_infrastructure_error(error)
            result['infrastructure'] = {
                'kind': result['infrastructure_kind'],
                'counts_as_reasoning_error': False,
                'training_eligible': False,
            }
        return result

    if type(error).__name__ == 'CallCapReached':
        return decorate(_base_terminal(
            task, group, 'BLOCKED', f'{role_id} 前达到真实调用上限',
            first_pass=first_pass, post_repair=post_repair, repair_events=repair_events,
            l2_summary=l2_summary, l3_summary=l3_summary, compensation_summary=compensation_summary,
            counts_as_reasoning_error=False,
        ))
    if isinstance(error, base.SCHEMA_GATE_ERRORS) or detail['category'] == FAILURE_SCHEMA_FORMAT:
        return decorate(_base_terminal(
            task, group, 'SCHEMA_REJECTED',
            f'{role_id} SchemaError（每题每组至多一次修复，修复未形成可执行输出）',
            first_pass=first_pass, post_repair=post_repair, repair_events=repair_events,
            l2_summary=l2_summary, l3_summary=l3_summary, compensation_summary=compensation_summary,
            failure_category=FAILURE_SCHEMA_FORMAT, failure_route=detail['route'],
            counts_as_reasoning_error=False,
        ))
    decision = None
    if controller is not None:
        retry_events = getattr(getattr(controller, '_retry_source', None), 'events', [])
        decision = controller.observe(
            runtime_error=error, role_id=role_id, projection=None,
            task_meta={'specified': True},
            retry_evidence={'retries': len([e for e in retry_events if e.get('layer') == role_id])},
        )
    if decision is not None and decision.get('category') == gaps.GAP_INFRA_FAILURE:
        state = ('STOPPED_INFRA_FAILURE'
                 if decision.get('terminal_state') == gaps.TERMINAL_STOPPED_INFRA_FAILURE
                 else 'RETRY_INFRA_FAILURE')
        return decorate(_base_terminal(
            task, group, state,
            f'{role_id} 基础设施故障（有界重试后仍失败，不计入推理错误）',
            first_pass=first_pass, post_repair=post_repair, repair_events=repair_events,
            l2_summary=l2_summary, l3_summary=l3_summary, compensation_summary=compensation_summary,
            failure_category=FAILURE_ENVIRONMENT_INFRASTRUCTURE,
            failure_route=ROUTE_ENVIRONMENT_REPORT_ONLY,
            counts_as_reasoning_error=False,
        ), infrastructure=True)
    return decorate(_base_terminal(
        task, group, 'PROVIDER_ERROR',
        f'{role_id} 非预期失败：' + type(error).__name__,
        first_pass=first_pass, post_repair=post_repair, repair_events=repair_events,
        l2_summary=l2_summary, l3_summary=l3_summary, compensation_summary=compensation_summary,
        failure_category=detail['category'], failure_route=detail['route'],
        counts_as_reasoning_error=False,
    ), infrastructure=detail['category'] == FAILURE_ENVIRONMENT_INFRASTRUCTURE)


def _record_gap_decision(controller, gap_message, *, role_id, projection, l1_content, task,
                         verification=None, runtime_error=None, runtime=None,
                         routing_mode=gaps.ROUTING_MODE_LEGACY, evidence_index=None):
    if routing_mode == gaps.ROUTING_MODE_EVIDENCE and runtime is not None:
        context = gaps.l1_resolution_context(
            task, projection, evidence_index=(evidence_index if isinstance(evidence_index, dict)
                                              else gaps.evidence_index_for_task(task)),
            l1_content=l1_content)
        if isinstance(runtime_error, dict):
            context['runtime_error'] = copy.deepcopy(runtime_error)
        if isinstance(verification, dict):
            context['verification'] = {
                key: copy.deepcopy(verification[key])
                for key in ('status', 'stage', 'error_code')
                if key in verification
            }
        content = gap_message.get('content') if isinstance(gap_message, dict) else gap_message
        if not isinstance(content, dict):
            raise ValueError('gap message lacks structured content')
        resolution = runtime.resolve_gap(role_id, content, context)
        return controller.observe(decision=resolution['event'], ledger=controller.ledger)
    task_meta = {
        'specified': True,
        'requirement_complete': True,
        'verification_required': True,
        'verification_obligations': True,
    }
    return controller.observe(
        gap_message, role_id=role_id, projection=projection, l1_content=l1_content,
        task_meta=task_meta, verification=verification, runtime_error=runtime_error,
    )


def _contract_change_upward_message(task, l3_content):
    reason = ''
    fidelity = l3_content.get('plan_fidelity') if isinstance(l3_content, dict) else {}
    if isinstance(fidelity, dict):
        reason = fidelity.get('contract_change_reason') or ''
    if not isinstance(reason, str) or not reason.strip():
        reason = 'L3 requested a contract change'
    content = dict(
        kind='l3_need_context', target=task['id'], status='NEED_CONTEXT',
        gap=dict(
            category='CONTEXT',
            description=('契约变更需上行：' + reason)[:2000],
            missing=['upstream contract decision for L3 deviation'],
            needed_from='L2',
        ),
    )
    return dict(
        version=layered.LAYERED_VERSION, kind='layered_role_message', role='L3',
        role_name='implementation', layer_index=3, node_id=task['id'],
        invocation_id='contract-change-upward:' + task['id'], trajectory_id=None,
        content=content, adaptation={'applied': [], 'semantic_repairs': False},
        transport='runtime-policy', training_eligible=False,
    )


def _route_upward_safely(runtime, message, trajectory_id, *, trusted_event=None):
    try:
        runtime.route_upward(message, trajectory_id=trajectory_id,
                              trusted_event=trusted_event)
        return True, None
    except Exception as error:
        return False, type(error).__name__




def _resolve_layer_attempt(ledger, run_id, task_id, layer, requested_attempt=1,
                           *, max_extra_infra_attempts=1):
    """Resolve ledger attempt for resume without duplicating completed calls.

    Completed ACCEPTED calls replay on their recorded attempt.  A previously
    paused INFRASTRUCTURE_ERROR is target-retried with at most
    ``max_extra_infra_attempts`` additional logical attempts; failed rows stay
    in the ledger and keep counting toward budget.
    """
    rows = [row for row in ledger.completed_calls(run_id)
            if str(row.get('task_id')) == str(task_id) and row.get('layer') == layer]
    by_attempt = {int(row.get('attempt') or 0): row for row in rows}
    current = by_attempt.get(int(requested_attempt))
    if current is None:
        return int(requested_attempt)
    if current.get('status') != 'INFRASTRUCTURE_ERROR':
        return int(requested_attempt)
    next_attempt = int(requested_attempt) + 1
    extra_count = 0
    while next_attempt in by_attempt:
        row = by_attempt[next_attempt]
        if row.get('status') == 'ACCEPTED':
            return next_attempt
        if row.get('status') != 'INFRASTRUCTURE_ERROR':
            # A schema failure may have a verified repair on this attempt.
            # Replay that attempt instead of falling back to the old infra row.
            return next_attempt
        extra_count += 1
        if extra_count >= max_extra_infra_attempts:
            return next_attempt
        next_attempt += 1
    return next_attempt


def _run_group_task(ctx, task, l1_outcome):
    """Run one task for one group (C1/C2/NL) with bounded compensation and handoff."""
    group = ctx['group']
    runtime = ctx['runtime']
    producer = ctx['producer']
    adapter = ctx['adapter']
    bridge = ctx['bridge']
    ledger = ctx['ledger']
    run_id = ctx['run_id']
    trajectory_id = f'{run_id}:gap:{task["id"]}'
    started_wall = time.monotonic()
    adapter.repair_disabled_reason = None

    first_pass = _new_first_pass(task)
    post_repair = _new_post_repair(task)
    repair_events = []
    repair_used = False
    l2_summary = {}
    l3_summary = {}
    controller = gaps.GapCompensationController(
        store=ctx['store'], run_id=run_id, node_id=task['id'],
        max_compensations=ctx['compensation_cap'],
        max_total_compensations=ctx['compensation_cap'],
        max_calls=ctx['max_calls_for_task'],
        max_tokens=ctx['max_tokens_for_task'],
        duplicate_threshold=2,
        max_infra_retries=0,
        prior_infra_retries=0,
    )
    controller._retry_source = ctx['retry_tracker']
    l1_reuse = _ensure_l1_reuse_record(
        ctx['store'], run_id=run_id, task_id=task['id'],
        l1_outcome=l1_outcome, shared_store_path=ctx['shared_store_root'],
    )

    def finish(result):
        result = _attach_cost_metrics(
            result, ledger, producer, run_id,
            l1_reuse=l1_reuse, shared_ledger=ctx.get('shared_ledger'),
        )
        result['wall_duration_ms'] = int((time.monotonic() - started_wall) * 1000)
        result['compensation'] = dict(
            copy.deepcopy(controller.summary()),
            decisions=copy.deepcopy(controller.decisions),
        )
        result['first_pass']['frozen'] = True
        result['diagnostic_repair'] = {
            'policy': {
                'optional': True,
                'max_per_task_group': 1,
                'excluded_from_first_pass': True,
                'diagnostic_only': True,
            },
            'triggered': bool(repair_events),
            'events': copy.deepcopy(repair_events),
            'verified': any(event.get('passed') is True for event in repair_events),
            'post_repair_business_pass': bool(
                (result.get('post_repair') or {}).get('business_pass')),
            'training_eligible': False,
        }
        result['evaluation_policy'] = copy.deepcopy(EVALUATION_POLICY)
        result['training_eligible'] = False
        return result

    # Reused L1 outcome.
    if l1_outcome.get('paused'):
        return finish(_base_terminal(
            task, group, 'BLOCKED', '前序基础设施故障暂停，同 run_id 续跑',
            first_pass=first_pass, post_repair=post_repair,
            counts_as_reasoning_error=False,
        ))
    if l1_outcome.get('error') is not None or l1_outcome.get('message') is None:
        if type(l1_outcome.get('error')).__name__ == 'CallCapReached':
            return finish(_base_terminal(
                task, group, 'BLOCKED', '共享 L1 前达到真实调用上限',
                first_pass=first_pass, post_repair=post_repair,
                counts_as_reasoning_error=False,
            ))
        err = l1_outcome.get('error')
        category = classify_failure(err)['category'] if err is not None else FAILURE_ENVIRONMENT_INFRASTRUCTURE
        state = ('L1_SCHEMA_REJECTED' if category == FAILURE_SCHEMA_FORMAT else
                 'L1_INFRA_FAILURE' if category == FAILURE_ENVIRONMENT_INFRASTRUCTURE else
                 'L1_PROVIDER_ERROR')
        return finish(_base_terminal(
            task, group, state, '共享 L1 调用未形成有效输出（复用结果）',
            first_pass=first_pass, post_repair=post_repair,
            failure_category=category,
            counts_as_reasoning_error=False,
        ))
    l1_message = l1_outcome['message']
    l1_content = l1_message['content']
    first_pass['l1_reused'] = True
    routing_mode = ctx.get('routing_mode', gaps.ROUTING_MODE_LEGACY)
    evidence_index = gaps.evidence_index_for_task(task, ctx.get('evidence_index'))
    l1_event = None
    if routing_mode == gaps.ROUTING_MODE_EVIDENCE:
        resolution = l1_outcome.get('l1_resolution')
        if resolution is None:
            resolution = runtime.resolve_l1(
                l1_content, gaps.l1_resolution_context(
                    task, ablation._l1_projection(task), evidence_index=evidence_index))
        l1_event = resolution.get('event')
        if resolution.get('accepted_content_ref') is None:
            routed = False
            route_error = None
            if l1_event and l1_event.get('to') == layered.UPWARD_TARGETS.get('L1'):
                runtime.register_trusted_event(
                    l1_event, l1_content, context={'node_id': task['id']})
                routed, route_error = _route_upward_safely(
                    runtime, l1_message, trajectory_id, trusted_event=l1_event)
            l2_summary['l1_event'] = copy.deepcopy(l1_event)
            l2_summary['routed_upward'] = routed
            if route_error:
                l2_summary['upward_route_error'] = route_error
            return finish(_base_terminal(
                task, group, 'L1_UPWARD_GAP',
                f'L1 受信事件未接受（reason={l1_event.get("reason")}，route={l1_event.get("route")}），不进入 L2',
                first_pass=first_pass, post_repair=post_repair,
                l2_summary=l2_summary,
                failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                failure_route=ROUTE_UPWARD_NO_REPAIR,
                counts_as_reasoning_error=False,
                gap_event=l1_event,
            ))
    elif ablation._l1_has_blocking_holes(l1_content):
        return finish(_base_terminal(
            task, group, 'L1_UPWARD_GAP', 'L1 输出 blocking hole（共享 L1 复用，不进入 L2）',
            first_pass=first_pass, post_repair=post_repair,
            failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
            failure_route=ROUTE_UPWARD_NO_REPAIR,
            counts_as_reasoning_error=False,
        ))

    # ---- L2 (structured lightweight plan or NL control plan) ----
    l2_local = _prepare_l2_projection(task, group, l1_content, ctx)
    l2_projection = runtime.handoff(
        l1_message, 'L2', local_projection=l2_local, trajectory_id=trajectory_id,
        trusted_event=l1_event,
    )
    if group in ('C1', 'C2'):
        l2_schema = lightweight_l2_output_schema(l2_local, ctx['limits'])
        l2_system = structured_l2_prompt(runtime.invoker.template('L2'))
        l2_validator = lightweight_l2_validator(l2_local, ctx['limits'])
    else:
        l2_schema = nl_plan_output_schema(l2_local, ctx['limits'])
        l2_system = nl_l2_prompt(runtime.invoker.template('L2'))
        l2_validator = nl_plan_validator(l2_local, ctx['limits'])

    l2_attempt = _resolve_layer_attempt(ledger, run_id, task['id'], 'L2', 1,
                                        max_extra_infra_attempts=2)
    l2_invocation = trajectory_id + ':L2' + ('' if l2_attempt == 1 else f':a{l2_attempt}')
    l2 = _invoke_role(
        runtime, producer, adapter, task, 'L2', l2_projection,
        trajectory_id=trajectory_id, invocation_id=l2_invocation,
        run_id=run_id, ledger=ledger, attempt=l2_attempt,
        response_schema=l2_schema, system_prompt=l2_system, validator=l2_validator,
    )
    l2_summary['retrieval'] = (
        (l2_local.get('primitive_projection') or {}).get('evidence', {})
        .get('injection', {}) if isinstance(l2_local.get('primitive_projection'), dict) else {}
    )
    l2_summary['primitives_listed'] = list(l2_local.get('primitives') or [])
    pp_l2 = l2_local.get('primitive_projection')
    if isinstance(pp_l2, dict):
        l2_summary['formal_candidates_listed'] = [
            row.get('id') for row in (pp_l2.get('formal_candidates') or [])
            if isinstance(row, dict) and isinstance(row.get('id'), str)
        ]
        l2_summary['reference_candidates_listed'] = [
            row.get('id') for row in (pp_l2.get('reference_candidates') or [])
            if isinstance(row, dict) and isinstance(row.get('id'), str)
        ]
    l2_summary['primitive_permissions'] = copy.deepcopy(
        l2_local.get('primitive_permissions') or {})
    if l2['schema_failed']:
        repair_used = True
        repair_events.append(dict(
            task_id=task['id'], group=group, source='schema', role='L2', layer='L2',
            triggered=True, attempted=l2['repair_attempted'], passed=l2['repair_verified'],
            status=l2['repair'].get('status'),
        ))
        adapter.repair_disabled_reason = '每题每组最多一次修复（已使用）'
    elif l2['repair_attempted']:
        repair_used = True
        adapter.repair_disabled_reason = '每题每组最多一次修复（已使用）'
    if l2['error'] is not None:
        return finish(_finish_infra_or_error(
            task, group, 'L2', l2, first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, controller=controller,
        ))
    l2_content = l2['message']['content']

    if layered.is_gap_output('L2', l2_content):
        decision = _record_gap_decision(
            controller, l2['message'], role_id='L2', projection=l2_local,
            l1_content=l1_content, task=task, runtime=runtime,
            routing_mode=routing_mode, evidence_index=evidence_index,
        )
        l2_summary['gap_classification'] = decision
        if decision['action'] == gaps.ACTION_RETURN_ORIGINAL_NODE:
            compensated_projection = _append_feedback(l2_projection, decision.get('feedback'))
            first_pass['compensation_used'] = True
            l2_comp_attempt = l2_attempt + 1
            l2_invocation = trajectory_id + f':L2:compensated:{l2_comp_attempt}'
            l2_retry = _invoke_role(
                runtime, producer, adapter, task, 'L2', compensated_projection,
                trajectory_id=trajectory_id, invocation_id=l2_invocation,
                run_id=run_id, ledger=ledger, attempt=l2_comp_attempt,
                response_schema=l2_schema, system_prompt=l2_system, validator=l2_validator,
            )
            if l2_retry['schema_failed']:
                repair_used = True
                repair_events.append(dict(
                    task_id=task['id'], group=group, source='schema', role='L2', layer='L2',
                    triggered=True, attempted=l2_retry['repair_attempted'],
                    passed=l2_retry['repair_verified'], status=l2_retry['repair'].get('status'),
                    compensated_attempt=True,
                ))
                adapter.repair_disabled_reason = '每题每组最多一次修复（已使用）'
            elif l2_retry['repair_attempted']:
                repair_used = True
                repair_events.append(dict(
                    task_id=task['id'], group=group, source='repair', role='L2', layer='L2',
                    triggered=True, attempted=True, passed=l2_retry['repair_verified'],
                    status=l2_retry['repair'].get('status'), compensated_attempt=True,
                ))
                adapter.repair_disabled_reason = '每题每组最多一次修复（已使用）'
            if l2_retry['error'] is not None:
                return finish(_finish_infra_or_error(
                    task, group, 'L2', l2_retry, first_pass=first_pass,
                    post_repair=post_repair, repair_events=repair_events,
                    l2_summary=l2_summary, controller=controller,
                ))
            l2 = l2_retry
            l2_content = l2['message']['content']
            if layered.is_gap_output('L2', l2_content):
                decision2 = _record_gap_decision(
                    controller, l2['message'], role_id='L2', projection=compensated_projection,
                    l1_content=l1_content, task=task, runtime=runtime,
                    routing_mode=routing_mode, evidence_index=evidence_index,
                )
                l2_summary['gap_classification_after_compensation'] = decision2
                routed, route_error = _route_upward_safely(runtime, l2['message'], trajectory_id, trusted_event=decision2.get('event'))
                l2_summary['routed_upward'] = routed
                if not routed:
                    l2_summary['upward_route_error'] = route_error
                return finish(_base_terminal(
                    task, group, decision2.get('terminal_state') or 'STOPPED_DUPLICATE_GAP',
                    f'L2 缺口经有界补偿后仍未解除（分类：{decision2.get("category")}；'
                    f'终止：{decision2.get("terminal_state")}）',
                    first_pass=first_pass, post_repair=post_repair,
                    repair_events=repair_events, l2_summary=l2_summary,
                    compensation_summary=controller.summary(),
                    failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                    failure_route=ROUTE_UPWARD_NO_REPAIR,
                    counts_as_reasoning_error=False,
                ))
        else:
            routed, route_error = _route_upward_safely(
                runtime, l2['message'], trajectory_id, trusted_event=decision.get('event'))
            l2_summary['routed_upward'] = routed
            if not routed:
                l2_summary['upward_route_error'] = route_error
            return finish(_base_terminal(
                task, group, decision.get('terminal_state') or 'UPWARD_GAP',
                f'L2 缺口（分类：{decision.get("category")}，运行时确认：'
                f'{decision.get("confirmed_by_runtime")}，动作：{decision.get("action")}）',
                first_pass=first_pass, post_repair=post_repair,
                repair_events=repair_events, l2_summary=l2_summary,
                compensation_summary=controller.summary(),
                failure_category=(FAILURE_ENVIRONMENT_INFRASTRUCTURE
                                  if decision.get('category') == gaps.GAP_INFRA_FAILURE
                                  else FAILURE_UNKNOWN_INSUFFICIENT_INFO),
                failure_route=(ROUTE_ENVIRONMENT_REPORT_ONLY
                               if decision.get('category') == gaps.GAP_INFRA_FAILURE
                               else ROUTE_UPWARD_NO_REPAIR),
                counts_as_reasoning_error=bool(decision.get('counts_as_reasoning_error')),
            ))

    l2_first_pass_clean = not (l2['schema_failed'] or l2['repair_attempted'])
    l2_summary['first_pass_clean'] = l2_first_pass_clean
    l2_summary['repaired'] = not l2_first_pass_clean
    l2_summary['status'] = 'PLAN'
    l2_summary['kind'] = l2_content.get('kind')
    l2_summary['plan_digest'] = digest(l2_content)
    if group in ('C1', 'C2') and l2_content.get('kind') == 'l2_behavior_plan':
        l2_summary['step_count'] = len(l2_content.get('steps') or [])
        l2_summary['proposal_count'] = len(l2_content.get('proposals') or [])
        try:
            staged = runtime.stage_behavior_plan_proposals(
                l2['message'], trajectory_id=trajectory_id, scope=run_id,
                projection=l2_local,
            )
            l2_summary['proposals_staged'] = len(staged)
            l2_summary['staged_outcomes'] = [
                dict(state=row.get('state'), stored=row.get('stored'),
                     available_for_bind=row.get('available_for_bind'),
                     installed=row.get('installed'),
                     formal_verification=row.get('formal_verification'),
                     training_eligible=False)
                for row in staged
            ]
        except Exception as error:
            l2_summary['proposals_staged'] = 0
            l2_summary['stage_error_type'] = type(error).__name__

    # ---- L3 structured plan-faithful handoff ----
    handoff, l3_local = _build_handoff_and_l3_projection(
        task, group, l1_content, l2_content, l2_local,
    )
    _record_plan_handoff(ctx['store'], trajectory_id=trajectory_id, handoff=handoff,
                         l2_content=l2_content, group=group)
    if group in ('C1', 'C2'):
        l3_projection = runtime.handoff(
            l2['message'], 'L3', local_projection=l3_local, trajectory_id=trajectory_id,
        )
    else:
        l3_projection = copy.deepcopy(l3_local)

    l3_system = l3_prompt_for_group(runtime.invoker.template('L3'), group)
    l3_attempt = _resolve_layer_attempt(ledger, run_id, task['id'], 'L3', 1,
                                        max_extra_infra_attempts=2)
    l3_invocation = trajectory_id + ':L3' + ('' if l3_attempt == 1 else f':a{l3_attempt}')
    l3 = _invoke_role(
        runtime, producer, adapter, task, 'L3', l3_projection,
        trajectory_id=trajectory_id, invocation_id=l3_invocation,
        run_id=run_id, ledger=ledger, attempt=l3_attempt,
        system_prompt=l3_system,
    )
    if l3['schema_failed']:
        repair_used = True
        repair_events.append(dict(
            task_id=task['id'], group=group, source='schema', role='L3', layer='L3',
            triggered=True, attempted=l3['repair_attempted'], passed=l3['repair_verified'],
            status=l3['repair'].get('status'),
        ))
        adapter.repair_disabled_reason = '每题每组最多一次修复（已使用）'
    elif l3['repair_attempted']:
        repair_used = True
        adapter.repair_disabled_reason = '每题每组最多一次修复（已使用）'
    if l3['error'] is not None:
        return finish(_finish_infra_or_error(
            task, group, 'L3', l3, first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            controller=controller,
        ))
    l3_content = l3['message']['content']

    if layered.is_gap_output('L3', l3_content):
        decision = _record_gap_decision(
            controller, l3['message'], role_id='L3', projection=l3_projection,
            l1_content=l1_content, task=task, runtime=runtime,
            routing_mode=routing_mode, evidence_index=evidence_index,
        )
        l3_summary['gap_classification'] = decision
        if decision['action'] == gaps.ACTION_RETURN_ORIGINAL_NODE:
            compensated_l3 = _append_feedback(l3_projection, decision.get('feedback'))
            first_pass['compensation_used'] = True
            l3_comp_attempt = l3_attempt + 1
            l3_retry = _invoke_role(
                runtime, producer, adapter, task, 'L3', compensated_l3,
                trajectory_id=trajectory_id,
                invocation_id=trajectory_id + f':L3:compensated:{l3_comp_attempt}',
                run_id=run_id, ledger=ledger, attempt=l3_comp_attempt,
                system_prompt=l3_system,
            )
            if l3_retry['schema_failed']:
                repair_used = True
                repair_events.append(dict(
                    task_id=task['id'], group=group, source='schema', role='L3', layer='L3',
                    triggered=True, attempted=l3_retry['repair_attempted'],
                    passed=l3_retry['repair_verified'], status=l3_retry['repair'].get('status'),
                    compensated_attempt=True,
                ))
                adapter.repair_disabled_reason = '每题每组最多一次修复（已使用）'
            elif l3_retry['repair_attempted']:
                repair_used = True
                repair_events.append(dict(
                    task_id=task['id'], group=group, source='repair', role='L3', layer='L3',
                    triggered=True, attempted=True, passed=l3_retry['repair_verified'],
                    status=l3_retry['repair'].get('status'), compensated_attempt=True,
                ))
                adapter.repair_disabled_reason = '每题每组最多一次修复（已使用）'
            if l3_retry['error'] is not None:
                return finish(_finish_infra_or_error(
                    task, group, 'L3', l3_retry, first_pass=first_pass,
                    post_repair=post_repair, repair_events=repair_events,
                    l2_summary=l2_summary, l3_summary=l3_summary,
                    controller=controller,
                ))
            l3 = l3_retry
            l3_content = l3['message']['content']
            if layered.is_gap_output('L3', l3_content):
                decision2 = _record_gap_decision(
                    controller, l3['message'], role_id='L3', projection=compensated_l3,
                    l1_content=l1_content, task=task, runtime=runtime,
                    routing_mode=routing_mode, evidence_index=evidence_index,
                )
                l3_summary['gap_classification_after_compensation'] = decision2
                routed, route_error = _route_upward_safely(
                    runtime, l3['message'], trajectory_id, trusted_event=decision2.get('event'))
                l3_summary['routed_upward'] = routed
                if not routed:
                    l3_summary['upward_route_error'] = route_error
                return finish(_base_terminal(
                    task, group, decision2.get('terminal_state') or 'UPWARD_GAP',
                    f'L3 缺口经有界补偿后仍未解除（分类：{decision2.get("category")}；'
                    f'终止：{decision2.get("terminal_state")}）',
                    first_pass=first_pass, post_repair=post_repair,
                    repair_events=repair_events, l2_summary=l2_summary,
                    l3_summary=l3_summary, compensation_summary=controller.summary(),
                    failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                    failure_route=ROUTE_UPWARD_NO_REPAIR,
                    counts_as_reasoning_error=False,
                ))
        else:
            routed, route_error = _route_upward_safely(
                runtime, l3['message'], trajectory_id, trusted_event=decision.get('event'))
            l3_summary['routed_upward'] = routed
            if not routed:
                l3_summary['upward_route_error'] = route_error
            return finish(_base_terminal(
                task, group, decision.get('terminal_state') or 'UPWARD_GAP',
                f'L3 缺口（分类：{decision.get("category")}，运行时确认：'
                f'{decision.get("confirmed_by_runtime")}，动作：{decision.get("action")}）',
                first_pass=first_pass, post_repair=post_repair,
                repair_events=repair_events, l2_summary=l2_summary,
                l3_summary=l3_summary, compensation_summary=controller.summary(),
                failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                failure_route=ROUTE_UPWARD_NO_REPAIR,
                counts_as_reasoning_error=bool(decision.get('counts_as_reasoning_error')),
            ))

    # L3 edit: validate role output, audit plan fidelity, verify independently,
    # and allow at most one DeepSeek repair.
    l3_first_pass_clean = bool(
        l2_first_pass_clean and not (l3['schema_failed'] or l3['repair_attempted']))
    try:
        layered.validate_role_output('L3', l3_content, projection=l3_projection,
                                     limits=ctx['limits'])
    except Exception as error:
        result = _base_terminal(
            task, group, 'PLAN_FIDELITY_REJECTED',
            'L3 计划保真/契约校验失败：' + type(error).__name__,
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            failure_category=FAILURE_SCHEMA_FORMAT,
            counts_as_reasoning_error=True,
        )
        diagnostics = _error_diagnostics(error)
        if diagnostics.get('error_code'):
            result['failure_error_code'] = diagnostics['error_code']
        if diagnostics.get('error_field'):
            result['failure_field'] = diagnostics['error_field']
        if diagnostics.get('error_class'):
            result['failure_error_class'] = diagnostics['error_class']
        return finish(result)
    first_pass['l2_to_l3_arrived'] = bool(l3_first_pass_clean)
    preliminary_consumption = handoff_mod.audit_l3_plan_fidelity(
        handoff, l3_content, verification=None, trajectory_id=trajectory_id,
        invocation_id=l3_invocation,
    )
    if preliminary_consumption.get('requires_upward'):
        upward = _contract_change_upward_message(task, l3_content)
        upward_event = None
        if routing_mode == gaps.ROUTING_MODE_EVIDENCE:
            upward_event = gaps._make_event(
                origin='L3', node=task['id'], resume=task['id'], to='L2',
                category=gaps.GAP_VERIFICATION_GAP, reason='contractMismatch',
                blocked=True, refs=['contract_change_' + digest(upward['content'])[:16]],
                rules=[], route='REPLAN')
            runtime.register_trusted_event(upward_event, upward['content'],
                                           context={'node_id': task['id']})
        routed, route_error = _route_upward_safely(
            runtime, upward, trajectory_id, trusted_event=upward_event)
        l3_summary['contract_change_upward'] = True
        l3_summary['routed_upward'] = routed
        if not routed:
            l3_summary['upward_route_error'] = route_error
        return finish(_base_terminal(
            task, group, 'CONTRACT_CHANGE_UPWARD',
            'L3 要求修改契约，已按上行处理，未静默应用编辑',
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            compensation_summary=controller.summary(),
            failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
            failure_route=ROUTE_UPWARD_NO_REPAIR,
            counts_as_reasoning_error=False,
        ))

    verification = ablation._verify_business(
        task, l3_content, l3_projection,
        trajectory_id=trajectory_id,
        attempt_id=trajectory_id + ':L3:business',
        limits=ctx['limits'],
    )
    counts = _verification_counts(verification)
    first_pass_clean = bool(
        l2_first_pass_clean and l3_first_pass_clean
        and (not repair_used) and (not first_pass['schema_error_task']))
    repair_free = first_pass_clean
    first_pass['cases_passed'] = counts['passed'] if first_pass_clean else 0
    first_pass['business_pass'] = bool(first_pass_clean and verification.get('status') == 'PASS')
    post_repair['cases_passed'] = counts['passed']
    post_repair['business_pass'] = verification.get('status') == 'PASS'
    post_repair['l2_to_l3_arrived'] = True
    consumption = runtime.record_l3_plan_consumption(
        l3['message'], handoff=handoff, verification=verification,
        trajectory_id=trajectory_id, invocation_id=l3_invocation,
    )
    status_report = handoff_mod.plan_handoff_report(handoff, consumption)
    reuse_summary = copy.deepcopy(consumption.get('reuse_summary') or {})
    l3_summary.update(
        status=verification.get('status'),
        verification=verification,
        verification_counts=counts,
        plan_fidelity=status_report,
        reuse_summary=reuse_summary,
        consumption_excerpt=dict(
            consumption_classification=consumption.get('consumption_classification'),
            faithful=consumption.get('faithful'),
            plan_fidelity_observed=consumption.get('plan_fidelity_observed'),
            plan_consumption_verified=consumption.get('plan_consumption_verified'),
            interface_verified=consumption.get('interface_verified'),
            requires_upward=consumption.get('requires_upward'),
            adopted=len(consumption.get('adopted') or []),
            adapted=len(consumption.get('adapted') or []),
            not_adopted=len(consumption.get('not_adopted') or []),
            declared_adopted=(reuse_summary.get('declared_adopted') or 0),
            reuse_summary=reuse_summary,
            deviation_classification=copy.deepcopy(consumption.get('deviation_classification')),
            training_eligible=False,
        ),
    )
    first_pass['plan_faithful'] = (consumption.get('faithful')
                                   if first_pass_clean else False)
    first_pass['plan_fidelity_observed'] = (
        bool(consumption.get('plan_fidelity_observed')) if first_pass_clean else False)
    first_pass['interface_verified'] = (
        bool(status_report.get('interface_verified')) if first_pass_clean else False)
    post_repair['plan_faithful'] = consumption.get('faithful')
    post_repair['plan_fidelity_observed'] = consumption.get('plan_fidelity_observed')
    post_repair['interface_verified'] = status_report.get('interface_verified')
    post_repair['reuse_summary'] = reuse_summary

    if verification.get('status') == 'PASS':
        if group in ('C1', 'C2') and l2_content.get('kind') == 'l2_behavior_plan':
            try:
                reuse_assessment = _task_reuse_value_assessment(task, group)
                synthetic_source = {
                    'path': task['path'],
                    'base_hash': task['base_hash'],
                    'source_refs': [{
                        'repo': 'l2-ablation-task-fixture',
                        'path': task['path'],
                        'sha256': digest(task['source']),
                        'line': 1,
                        'end_line': len(task['source'].splitlines()),
                        'source_kind': 'synthetic_experiment',
                        'experiment_source': True,
                        'fixture_id': task['id'],
                    }],
                }
                recorded = bp.record_verified_local_implementation(
                    ctx['store'], l2_content, l3_message=l3['message'],
                    verification=verification,
                    suggestion_outcomes=l2_summary.get('staged_outcomes'),
                    source=synthetic_source,
                    task_id=task['id'], trajectory_id=trajectory_id,
                    reuse_value=reuse_assessment,
                    projection=l2_local,
                )
                l3_summary['local_candidate_feedback'] = dict(
                    recorded=recorded.get('recorded'),
                    reason=recorded.get('reason'),
                    candidates=len(recorded.get('candidate_records') or []),
                    reuse_value_assessment=copy.deepcopy(
                        recorded.get('reuse_value_assessment') or reuse_assessment),
                    source_provenance=copy.deepcopy(recorded.get('source_provenance') or {}),
                    promoted=recorded.get('promoted', False),
                    installed=recorded.get('installed', False),
                    training_eligible=False,
                )
            except Exception as error:
                l3_summary['local_candidate_feedback'] = dict(
                    recorded=False, error_type=type(error).__name__, training_eligible=False)

    if verification.get('status') == 'PASS':
        return finish(_base_terminal(
            task, group, 'COMPLETED',
            '隐藏业务断言全部通过' + ('（首过路径，无修复）' if repair_free else '（修复后复验通过）'),
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary,
            l3_summary=l3_summary, compensation_summary=controller.summary(),
        ))

    gap_decision = gaps.classify_gap(
        None, role_id='L3', projection=l3_projection, l1_content=l1_content,
        task_meta={'specified': True, 'verification_required': True},
        verification=verification,
    )
    l3_summary['verification_gap_classification'] = gap_decision
    if repair_used:
        return finish(_base_terminal(
            task, group, 'BUSINESS_FAILED',
            '隐藏业务断言失败；每题每组一次修复机会已使用',
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary,
            l3_summary=l3_summary, compensation_summary=controller.summary(),
            failure_category=FAILURE_BUSINESS_SEMANTIC,
            counts_as_reasoning_error=True,
        ))

    adapter.repair_disabled_reason = None
    l3_schema = runtime.invoker.build_request('L3', l3_projection,
                                              system_prompt=l3_system)['response_schema']
    outcome, event = ablation._trigger_business_repair(
        store=ctx['store'], bridge=bridge, producer=producer, adapter=adapter,
        task=task, arm=group, l3_projection=l3_projection, l3_schema=l3_schema,
        bad_edit=l3_content, verification=verification,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3:business-repair',
        limits=ctx['limits'], run_id=run_id, ledger=ledger,
    )
    repair_events.append(event)
    if outcome.get('status') in {'VERIFIED', 'REJECTED', 'PROVIDER_ERROR'}:
        repair_used = True
    adapter.repair_disabled_reason = '每题每组最多一次修复（已使用）'
    if outcome.get('verified') and outcome.get('output') is not None:
        repaired_content = outcome['output']
        final_verification = ablation._verify_business(
            task, repaired_content, l3_projection,
            trajectory_id=trajectory_id,
            attempt_id=trajectory_id + ':L3:business-final',
            limits=ctx['limits'],
        )
        final_counts = _verification_counts(final_verification)
        post_repair['cases_passed'] = final_counts['passed']
        post_repair['business_pass'] = final_verification.get('status') == 'PASS'
        repaired_envelope = dict(
            version=layered.LAYERED_VERSION, kind='layered_role_message',
            role='L3', role_name='implementation', layer_index=3,
            node_id=task['id'], invocation_id=trajectory_id + ':L3:repaired',
            trajectory_id=trajectory_id, content=repaired_content,
            adaptation={'applied': [], 'semantic_repairs': False},
            transport='repair', training_eligible=False,
        )
        final_consumption = runtime.record_l3_plan_consumption(
            repaired_envelope, handoff=handoff, verification=final_verification,
            trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3:repaired',
        )
        l3_summary['repaired_consumption'] = dict(
            faithful=final_consumption.get('faithful'),
            interface_verified=final_consumption.get('interface_verified'),
            consumption_classification=final_consumption.get('consumption_classification'),
            training_eligible=False,
        )
        state = 'COMPLETED' if final_verification.get('status') == 'PASS' else 'BUSINESS_FAILED'
        detail = ('业务失败经 DeepSeek 一次修复并复验通过'
                  if state == 'COMPLETED' else '业务失败经 DeepSeek 一次修复后复验仍失败')
        return finish(_base_terminal(
            task, group, state, detail,
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary,
            l3_summary=l3_summary, compensation_summary=controller.summary(),
            failure_category=(None if state == 'COMPLETED' else FAILURE_BUSINESS_SEMANTIC),
            counts_as_reasoning_error=(state != 'COMPLETED'),
        ))
    post_repair['business_pass'] = False
    state = 'BUSINESS_FAILED' if outcome.get('status') == 'BLOCKED' else 'REPAIR_FAILED'
    return finish(_base_terminal(
        task, group, state,
        '隐藏业务断言失败，DeepSeek 修复未通过复验（状态：' + str(outcome.get('status')) + '）',
        first_pass=first_pass, post_repair=post_repair,
        repair_events=repair_events, l2_summary=l2_summary,
        l3_summary=l3_summary, compensation_summary=controller.summary(),
        failure_category=FAILURE_BUSINESS_SEMANTIC,
        counts_as_reasoning_error=True,
    ))


# ---------------------------------------------------------------------------
# Budget precomputation, experiment orchestration and metrics


def _precomputed_budget(task_count, *, groups=GROUPS,
                        compensation_cap_per_task=DEFAULT_COMPENSATION_CAP_PER_TASK,
                        repair_cap_per_task=DEFAULT_REPAIR_CAP_PER_TASK,
                        retry_reserve_per_group=DEFAULT_RETRY_RESERVE_PER_GROUP,
                        shared_l1_retry_reserve=DEFAULT_SHARED_L1_RETRY_RESERVE,
                        total_call_limit=None):
    """Compute per-group x task x layer estimates and hard caps before calls."""
    shared_first = task_count
    shared_repair = task_count * repair_cap_per_task
    shared_cap = shared_first + shared_repair + shared_l1_retry_reserve
    per_group = {}
    for group in groups:
        first = {'L1': task_count, 'L2': task_count, 'L3': task_count}
        actual_first = {'L1': 0, 'L2': task_count, 'L3': task_count}
        comp = {'L1': 0, 'L2': task_count * compensation_cap_per_task, 'L3': 0}
        repair = task_count * repair_cap_per_task
        hard = (actual_first['L2'] + actual_first['L3']) + sum(comp.values()) + repair + retry_reserve_per_group
        virtual_hard = sum(first.values()) + sum(comp.values()) + repair + retry_reserve_per_group
        per_group[group] = dict(
            first_pass_by_layer_virtual=first,
            first_pass_by_layer_actual=actual_first,
            compensation_by_layer=comp,
            repair_cap=repair,
            retry_reserve=retry_reserve_per_group,
            hard_limit=hard,
            virtual_pipeline_hard_limit=virtual_hard,
            per_task_by_layer={
                'L1': {'virtual': 1, 'actual': 0, 'compensation_cap': 0},
                'L2': {'virtual': 1, 'actual': 1, 'compensation_cap': compensation_cap_per_task},
                'L3': {'virtual': 1, 'actual': 1, 'compensation_cap': 0},
            },
        )
    actual_total_cap = shared_cap + sum(row['hard_limit'] for row in per_group.values())
    virtual_total = sum(task_count * len(GROUP_SEQUENCES[g]) for g in groups)
    actual_first_total = task_count + sum(
        row['first_pass_by_layer_actual']['L2'] + row['first_pass_by_layer_actual']['L3']
        for row in per_group.values())
    planned_logical_total = (actual_first_total
                             + task_count * len(groups) * compensation_cap_per_task
                             + shared_repair
                             + task_count * len(groups) * repair_cap_per_task)
    return dict(
        task_count=task_count,
        groups=list(groups),
        shared_l1=dict(
            run_id=SHARED_L1_RUN_ID,
            first_pass=shared_first,
            repair_cap=shared_repair,
            retry_reserve=shared_l1_retry_reserve,
            hard_limit=shared_cap,
        ),
        per_group=per_group,
        virtual_first_pass_total=virtual_total,
        virtual_compensation_cap_total=task_count * len(groups) * compensation_cap_per_task,
        virtual_repair_cap_total=task_count * len(groups) * repair_cap_per_task,
        actual_first_pass_total=actual_first_total,
        actual_hard_limit=total_call_limit if total_call_limit is not None else actual_total_cap,
        computed_actual_hard_limit=actual_total_cap,
        planned_logical_total=planned_logical_total,
        token_budget=dict(
            max_tokens_per_group=DEFAULT_MAX_TOKENS_PER_GROUP,
            max_tokens_shared_l1=DEFAULT_MAX_TOKENS_SHARED_L1,
            max_tokens_total=DEFAULT_MAX_TOKENS_TOTAL,
        ),
        cap_semantics=(
            '每个 HTTP 尝试（含传输/429 重试）计 1 次；共享 L1 每任务 1 次并复用给 C1/C2/NL，'
            '虚拟完整链路成本按每组各计一次 L1 用于对照；每组上限=实际 L2+L3 首过+补偿上限+修复上限+重试储备；'
            '全局硬上限另有约束。'
        ),
        training_eligible=False,
    )


def _estimate_prompt_tokens_for_plan(env, defaults, task_list, *, retrieval_top_n, retrieval_max_chars):
    """Zero-API prompt-size estimate for preflight (no model calls)."""
    empty = EmptyCatalogExecutor()
    estimates = {}
    for group in GROUPS:
        l1_tokens, l2_tokens, l3_tokens = [], [], []
        for task in task_list:
            l1_projection = ablation._l1_projection(task)
            l1_request_text = (layered.load_role_template('L1') + '\n' + canonical(l1_projection))
            l1_tokens.append(estimate_tokens(l1_request_text))
            executor = empty if group in ('C1', 'NL') else ablation._retrieval_executor()
            l2_proj = _prepare_l2_projection(
                task, group,
                {'kind': 'l1_formal_goal_contract', 'target': task['id'],
                 'goal': {'statement': 'estimate'}, 'contract': {}, 'holes': []},
                dict(empty_executor=empty, retrieval_executor=executor,
                     retrieval_top_n=retrieval_top_n, retrieval_max_chars=retrieval_max_chars),
            )
            l2_prompt = (structured_l2_prompt(layered.load_role_template('L2'))
                         if group in ('C1', 'C2') else nl_l2_prompt(layered.load_role_template('L2')))
            l2_schema = (lightweight_l2_output_schema(l2_proj)
                         if group in ('C1', 'C2') else nl_plan_output_schema(l2_proj))
            l2_tokens.append(estimate_tokens(l2_prompt + canonical(l2_schema) + canonical(l2_proj)))
            l3_base = dict(node_id=task['id'], task=task['task'], constraints=task['constraints'],
                           path=task['path'], region=task['region'], base_hash=task['base_hash'])
            l3_prompt = l3_prompt_for_group(layered.load_role_template('L3'), group)
            l3_schema = layered._l3_output_schema(l3_base, layered.DEFAULT_LIMITS)
            l3_tokens.append(estimate_tokens(l3_prompt + canonical(l3_schema) + canonical(l3_base)))
        estimates[group] = dict(
            L1=dict(per_task=l1_tokens, total=sum(l1_tokens), repurposed_from_shared_l1=True),
            L2=dict(per_task=l2_tokens, total=sum(l2_tokens),
                    max_completion=DEFAULT_MAX_OUTPUT_TOKENS * len(task_list)),
            L3=dict(per_task=l3_tokens, total=sum(l3_tokens),
                    max_completion=DEFAULT_MAX_OUTPUT_TOKENS * len(task_list)),
        )
    return estimates


def _empty_group_summary(group, run_id, prior, store, ledger, preflight=False):
    row = dict(
        group=group, label=GROUP_LABELS[group], run_id=run_id,
        sequence=list(GROUP_SEQUENCES[group]),
        resume=dict(prior_http_attempts=prior.get('total', 0),
                    prior_ledger_calls=prior.get('counts', {}).get('total', 0),
                    prior_transport_retries=prior.get('retries', 0)),
        training_eligible=False,
    )
    if preflight:
        row['ledger_calls'] = ledger.completed_calls(run_id)
        row['token_ledger'] = ledger.aggregate(run_id)
        row['failure_routing'] = ledger.route_summary(run_id)
    return row


def _historical_c0_reference(store_root=None):
    """Read-only reference of the historical C0 arm; zero API calls."""
    path = (Path(store_root) if store_root is not None
            else Path('/tmp/minari-df-l2-ablation-20261221/C'))
    if not (path / 'index.sqlite').exists():
        return dict(available=False, path=str(path), training_eligible=False)
    try:
        store = Store(path)
        ledger = TraceLedger(store)
        agg = ledger.aggregate('df-l2-ablation-20261221-C')
        return dict(
            available=True, path=str(path), source='historical C0 (not rerun)',
            run_id='df-l2-ablation-20261221-C', aggregate=agg,
            training_eligible=False,
        )
    except Exception as error:
        return dict(available=False, path=str(path),
                    error_type=type(error).__name__, training_eligible=False)


def _group_metrics(group, task_results, ledger, budget, run_id):
    total_cases = sum(len(task['hidden_cases']) for task in ablation.tasks())
    first_business = sum(1 for row in task_results if row['first_pass']['business_pass'])
    first_cases = sum(row['first_pass']['cases_passed'] for row in task_results)
    original_calls = sum(row['first_pass']['original_calls'] for row in task_results)
    schema_errors = sum(row['first_pass']['schema_errors'] for row in task_results)
    schema_tasks = sum(1 for row in task_results if row['first_pass']['schema_error_task'])
    env_errors = sum(1 for row in task_results if row['first_pass']['environment_error'])
    unknown_gaps = sum(1 for row in task_results if row['first_pass']['unknown_gap'])
    post_business = sum(1 for row in task_results if row['post_repair']['business_pass'])
    post_cases = sum(row['post_repair']['cases_passed'] for row in task_results)
    arrived = sum(1 for row in task_results if row['first_pass'].get('l2_to_l3_arrived'))
    plan_faithful = sum(1 for row in task_results if row['first_pass'].get('plan_faithful'))
    plan_fidelity_observed = sum(
        1 for row in task_results if row['first_pass'].get('plan_fidelity_observed'))
    interface_verified = sum(1 for row in task_results if row['first_pass'].get('interface_verified'))
    l2_plans = sum(1 for row in task_results if row.get('l2', {}).get('status') == 'PLAN')
    compensation_calls = sum(
        1 for row in task_results
        for event in (row.get('compensation') or {}).get('decisions') or []
        if event.get('action') == gaps.ACTION_RETURN_ORIGINAL_NODE)
    gap_categories = Counter()
    claim_rejections = 0
    for row in task_results:
        for event in (row.get('compensation') or {}).get('decisions') or []:
            gap_categories[event.get('category')] += 1
            if event.get('model_claim_rejected'):
                claim_rejections += 1
        classification = (row.get('l3') or {}).get('verification_gap_classification')
        if isinstance(classification, dict):
            gap_categories[classification.get('category')] += 1
    adopted = adapted = not_adopted = 0
    deviation_counts = Counter()
    for row in task_results:
        excerpt = ((row.get('l3') or {}).get('consumption_excerpt') or {})
        adopted += int(excerpt.get('adopted') or 0)
        adapted += int(excerpt.get('adapted') or 0)
        not_adopted += int(excerpt.get('not_adopted') or 0)
        for key, rows in (excerpt.get('deviation_classification') or {}).items():
            if rows:
                deviation_counts[key] += len(rows)

    repair_events = [event for row in task_results for event in row.get('repair_events', [])]
    repair_attempted = sum(1 for event in repair_events if event.get('attempted'))
    repair_passed = sum(1 for event in repair_events if event.get('passed'))
    diagnostic_triggered = sum(
        1 for row in task_results if (row.get('diagnostic_repair') or {}).get('triggered'))
    reuse_totals = Counter()
    for row in task_results:
        summary = ((row.get('l3') or {}).get('reuse_summary') or {})
        for key in ('declared_adopted', 'static_call_evidence', 'local_implementation',
                    'unknown', 'verified_reuse', 'execution_verified'):
            reuse_totals[key] += int(summary.get(key) or 0)
    infra_by_kind = Counter()
    for row in task_results:
        infra = row.get('infrastructure') or {}
        for kind, count in (infra.get('by_kind') or {}).items():
            infra_by_kind[kind] += int(count or 0)
    return dict(
        first_pass=dict(
            tasks_total=len(task_results),
            business_passed=first_business,
            business_rate=ablation._ratio(first_business, len(task_results)),
            assertions_passed=first_cases,
            assertions_total=total_cases,
            assertion_rate=ablation._ratio(first_cases, total_cases),
            original_calls=original_calls,
            schema_errors=schema_errors,
            schema_error_rate_by_call=ablation._ratio(schema_errors, original_calls),
            schema_error_tasks=schema_tasks,
            schema_error_rate_by_task=ablation._ratio(schema_tasks, len(task_results)),
            environment_errors=env_errors,
            unknown_gaps=unknown_gaps,
            l2_plans=l2_plans,
            l2_to_l3_arrived=arrived,
            l2_to_l3_arrival_rate=ablation._ratio(arrived, len(task_results)),
            l2_to_l3_arrival_rate_among_plans=ablation._ratio(arrived, l2_plans),
            plan_faithful=plan_faithful,
            plan_fidelity_observed=plan_fidelity_observed,
            interface_verified=interface_verified,
            frozen=True,
        ),
        post_repair=dict(
            business_passed=post_business,
            business_rate=ablation._ratio(post_business, len(task_results)),
            assertions_passed=post_cases,
            assertions_total=total_cases,
            assertion_rate=ablation._ratio(post_cases, total_cases),
        ),
        repair=dict(
            triggered=len(repair_events),
            attempted=repair_attempted,
            passed=repair_passed,
            revalidation_rate=ablation._ratio(repair_passed, repair_attempted),
            policy='optional_one_diagnostic_repair_excluded_from_first_pass',
        ),
        diagnostic_repair=dict(
            triggered_tasks=diagnostic_triggered,
            max_per_task_group=1,
            excluded_from_first_pass=True,
            diagnostic_only=True,
            verified=repair_passed,
            attempted=repair_attempted,
        ),
        plan_consumption=dict(
            adopted=adopted, adapted=adapted, not_adopted=not_adopted,
            declared_adopted=reuse_totals.get('declared_adopted', 0),
            reuse_evidence=dict(sorted(reuse_totals.items())),
            deviations=dict(sorted(deviation_counts.items())),
        ),
        infrastructure=dict(
            total=sum(infra_by_kind.values()),
            by_kind=dict(sorted(infra_by_kind.items())),
            counts_as_reasoning_error=False,
        ),
        evaluation_policy=copy.deepcopy(EVALUATION_POLICY),
        compensation=dict(
            compensation_calls=compensation_calls,
            gap_categories=dict(sorted((k, v) for k, v in gap_categories.items() if k)),
            model_claim_rejections=claim_rejections,
        ),
        call_budget=budget.snapshot(),
        token_ledger=ledger.aggregate(run_id),
        failure_routing=ledger.route_summary(run_id),
        training_eligible=False,
    )


def _summary_status(task_map, global_stopped=False):
    states = [row['state'] for row in task_map.values()]
    bad = {'BLOCKED', 'STOPPED_INFRA_FAILURE', 'RETRY_INFRA_FAILURE',
           'L1_INFRA_FAILURE', 'ENVIRONMENT_ERROR', 'PROVIDER_ERROR',
           'L1_PROVIDER_ERROR'}
    if global_stopped or any(state in bad for state in states):
        return 'PARTIAL'
    return 'COMPLETED'


def run_experiment(*, environ=None, transport=None, store_root=None, config_path=None,
                   max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
                   timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                   min_interval_seconds=DEFAULT_MIN_INTERVAL_SECONDS,
                   total_call_limit=None,
                   retry_reserve_per_group=DEFAULT_RETRY_RESERVE_PER_GROUP,
                   shared_l1_retry_reserve=DEFAULT_SHARED_L1_RETRY_RESERVE,
                   max_transport_retries=DEFAULT_MAX_TRANSPORT_RETRIES,
                   transport_backoff_seconds=DEFAULT_TRANSPORT_BACKOFF_SECONDS,
                   rate_limit_backoff_seconds=DEFAULT_RATE_LIMIT_BACKOFF_SECONDS,
                   retry_backoff_cap_seconds=DEFAULT_RETRY_BACKOFF_CAP_SECONDS,
                   allow_synthetic_repair=False, preflight_only=False,
                   clock=time.monotonic, sleep=time.sleep,
                   group_run_ids=None, tasks_override=None,
                   retrieval_top_n=DEFAULT_RETRIEVAL_TOP_N,
                   retrieval_max_chars=DEFAULT_RETRIEVAL_MAX_CHARS,
                   compensation_cap=DEFAULT_COMPENSATION_CAP_PER_TASK,
                   max_tokens_per_group=DEFAULT_MAX_TOKENS_PER_GROUP,
                   max_tokens_shared_l1=DEFAULT_MAX_TOKENS_SHARED_L1,
                   max_tokens_total=DEFAULT_MAX_TOKENS_TOTAL,
                   allow_free_fallback=True, force_free_route=False,
                   routing_mode='legacy', evidence_routing=None, evidence_index=None):
    """Run or preflight the C1/C2/NL controlled experiment."""
    if total_call_limit is not None and (type(total_call_limit) is not int or total_call_limit < 1):
        raise ValueError('total_call_limit must be a positive integer')
    if type(compensation_cap) is not int or compensation_cap < 0:
        raise ValueError('compensation_cap must be a nonnegative integer')
    if type(max_tokens_per_group) is not int or max_tokens_per_group < 1:
        raise ValueError('max_tokens_per_group must be a positive integer')
    routing_mode = gaps.normalize_routing_mode(
        routing_mode, evidence_routing=evidence_routing)
    env = os.environ if environ is None else environ
    defaults = base.load_trace_defaults(config_path)
    env_status = base.provider_env_status(env, default_model=defaults['demo_model'])
    task_list = list(tasks_override) if tasks_override is not None else ablation.tasks()
    run_ids = dict(GROUP_RUN_IDS)
    if group_run_ids:
        run_ids.update({group: str(group_run_ids[group]) for group in GROUPS if group in group_run_ids})
    precomputed = _precomputed_budget(
        len(task_list), groups=GROUPS, compensation_cap_per_task=compensation_cap,
        retry_reserve_per_group=retry_reserve_per_group,
        shared_l1_retry_reserve=shared_l1_retry_reserve,
        total_call_limit=total_call_limit,
    )
    root = Path(store_root) if store_root is not None else DEFAULT_STORE_ROOT
    shared_store_root = root / SHARED_STORE_DIR
    shared_store = Store(shared_store_root)
    shared_ledger = TraceLedger(shared_store)
    shared_counts = shared_ledger.budget_counts(SHARED_L1_RUN_ID, roles=('L1',))
    shared_retries = ablation._load_prior_retries(shared_store, SHARED_L1_RUN_ID)
    shared_prior = dict(counts=shared_counts, retries=len(shared_retries),
                        total=shared_counts.get('total', 0) + len(shared_retries))

    stores, ledgers, priors = {}, {}, {}
    for group in GROUPS:
        store = Store(root / group)
        ledger = TraceLedger(store)
        counts = ledger.budget_counts(run_ids[group])
        retry_events = ablation._load_prior_retries(store, run_ids[group])
        priors[group] = dict(counts=counts, retries=len(retry_events),
                             total=counts.get('total', 0) + len(retry_events))
        stores[group] = store
        ledgers[group] = ledger

    preflight_estimates = _estimate_prompt_tokens_for_plan(
        env, defaults, task_list, retrieval_top_n=retrieval_top_n,
        retrieval_max_chars=retrieval_max_chars,
    )
    base_summary = dict(
        version=VERSION,
        training_eligible=False,
        date='2026-12-21',
        run_ids=run_ids,
        shared_l1_run_id=SHARED_L1_RUN_ID,
        env=env_status,
        models=dict(
            school=ablation._public_model_name(env, 'school', defaults['demo_model']),
            repair=ablation._public_model_name(env, 'repair', defaults['demo_model']),
        ),
        decoding_params=dict(
            temperature=ablation.DEFAULT_TEMPERATURE,
            stream=False,
            response_format={'type': 'json_object'},
            max_tokens=max_output_tokens,
            timeout_seconds=float(timeout_seconds),
            retry_backoff_cap_seconds=retry_backoff_cap_seconds,
            request_top_p='not_sent',
        ),
        rate_limit=dict(
            school_min_interval_seconds=float(min_interval_seconds),
            school_approx_calls_per_minute=(60.0 / min_interval_seconds
                                            if min_interval_seconds > 0 else None),
            max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds,
        ),
        retrieval=dict(top_n=retrieval_top_n, max_chars=retrieval_max_chars,
                       projection_only=True, binding_authorized=False,
                       training_eligible=False),
        compensation=dict(six_categories=list(gaps.GAP_CATEGORIES_SIX),
                          compensation_cap_per_task=compensation_cap,
                          duplicate_threshold=2, training_eligible=False),
        precomputed_budget=precomputed,
        prompt_token_estimates=preflight_estimates,
        task_ids=[task['id'] for task in task_list],
        rotation_order=[
            dict(task_id=task['id'], group_order=list(GROUPS[index % 3:] + GROUPS[:index % 3]))
            for index, task in enumerate(task_list)
        ],
        historical_c0=_historical_c0_reference(),
        evaluation_policy=copy.deepcopy(EVALUATION_POLICY),
        repair_policy=dict(
            optional_diagnostic_repair=True,
            max_per_task_group=1,
            excluded_from_first_pass=True,
            paid_model_switch_allowed=False,
            same_model_route_fallback_only=True,
        ),
    )

    if routing_mode == gaps.ROUTING_MODE_EVIDENCE:
        base_summary['routing_policy'] = dict(
            mode=routing_mode, evidence_gate=True, legacy_mode_preserved=True,
            scoring_truth_in_decisions=False, training_eligible=False)
    if preflight_only:
        arms = {}
        for group in GROUPS:
            arms[group] = _empty_group_summary(
                group, run_ids[group], priors[group], stores[group], ledgers[group], preflight=True,
            )
        base_summary.update(
            status='PREFLIGHT',
            groups=arms,
            shared_l1=dict(run_id=SHARED_L1_RUN_ID, prior=shared_prior,
                           ledger_calls=shared_ledger.completed_calls(SHARED_L1_RUN_ID),
                           token_ledger=shared_ledger.aggregate(SHARED_L1_RUN_ID)),
            global_budget=dict(
                limit=precomputed['actual_hard_limit'],
                computed_limit=precomputed['computed_actual_hard_limit'],
                prior_total=shared_prior['total'] + sum(row['total'] for row in priors.values()),
            ),
            task_results=[],
            paired=[],
        )
        return base_summary

    if env_status.get('status') != 'READY':
        base_summary.update(
            status='BLOCKED', groups={}, task_results=[], paired=[],
            block_reason=env_status.get('reason') or 'demonstration configuration blocked',
        )
        return base_summary

    shared_global = ablation.GlobalAttemptBudget(precomputed['actual_hard_limit'])
    # GlobalAttemptBudget.restore only knows the historical A/B/C arms.
    # Seed this experiment's arms explicitly so resume retains *all* prior
    # HTTP attempts, including shared L1, before any new call is permitted.
    prior_by_arm = {SHARED_L1_ARM: shared_prior['total']}
    prior_by_arm.update({group: priors[group]['total'] for group in GROUPS})
    shared_global.restore({})
    shared_global.by_arm.update(prior_by_arm)
    shared_global.total = sum(prior_by_arm.values())

    school_limiter = ablation.RateLimiter(min_interval_seconds, clock=clock, sleep=sleep)
    retrieval_executor = ablation._retrieval_executor()
    empty_executor = EmptyCatalogExecutor()

    def _build_context(arm, run_id, store, ledger, prior, limit, repair_limit,
                       max_tokens, is_shared=False, prefer_fallback=False):
        retry_tracker = ablation.RetryTracker(store, run_id, arm)
        def tokens_available():
            own = ledger.aggregate(run_id).get('total_tokens', 0)
            global_used = (shared_ledger.aggregate(SHARED_L1_RUN_ID).get('total_tokens', 0)
                           + sum(ledgers[group].aggregate(run_ids[group]).get('total_tokens', 0)
                                 for group in GROUPS))
            return own < max_tokens and global_used < max_tokens_total

        budget = ExperimentBudget(
            limit, arm=arm, shared=shared_global, repair_limit=repair_limit,
            token_check=tokens_available,
        )
        budget.restore(prior['counts'], transport_retries=len(retry_tracker.events))
        school_producer = ablation.AblationRoleProducer(
            environ=env, transport=transport, budget=budget,
            provider_name='university', default_model=defaults['demo_model'],
            timeout_seconds=float(timeout_seconds), max_output_tokens=max_output_tokens,
            rate_limiter=school_limiter, max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds,
            retry_backoff_cap_seconds=retry_backoff_cap_seconds,
            sleep=sleep, store=store, run_id=run_id, arm=arm,
            retry_tracker=retry_tracker,
        )
        free_producer = FreeRouteRoleProducer(
            environ=env, budget=budget, timeout_seconds=float(timeout_seconds),
            max_output_tokens=max_output_tokens, rate_limiter=school_limiter,
            max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds,
            retry_backoff_cap_seconds=retry_backoff_cap_seconds,
            sleep=sleep, store=store, run_id=run_id, arm=arm,
            retry_tracker=retry_tracker, model=school_producer.model,
        )
        producer = (RouteFallbackProducer(
            school_producer, free_producer, store=store, run_id=run_id,
            prefer_fallback=prefer_fallback,
        ) if allow_free_fallback and transport is None else school_producer)
        deepseek_producer = ablation.AblationRoleProducer(
            environ=env, transport=transport, budget=budget,
            provider_name='deepseek', timeout_seconds=float(timeout_seconds),
            max_output_tokens=max_output_tokens, rate_limiter=None,
            max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds,
            retry_backoff_cap_seconds=retry_backoff_cap_seconds,
            sleep=sleep, store=store, run_id=run_id, arm=arm,
            retry_tracker=retry_tracker,
        )
        if allow_free_fallback and transport is None:
            repair_model = str(env.get('DEEPSEEK_MODEL', '')).strip() or 'deepseek-flash'
            free_repair_producer = FreeRouteRoleProducer(
                environ=env, budget=budget, timeout_seconds=float(timeout_seconds),
                max_output_tokens=max_output_tokens, rate_limiter=None,
                max_transport_retries=max_transport_retries,
                transport_backoff_seconds=transport_backoff_seconds,
                rate_limit_backoff_seconds=rate_limit_backoff_seconds,
                retry_backoff_cap_seconds=retry_backoff_cap_seconds,
                sleep=sleep, store=store, run_id=run_id, arm=arm,
                retry_tracker=retry_tracker, model=repair_model,
            )
            repair_producer = RouteFallbackProducer(
                deepseek_producer, free_repair_producer, store=store, run_id=run_id,
                prefer_fallback=False,
            )
        else:
            repair_producer = deepseek_producer
        adapter = ablation.AblationRepairAdapter(
            store, producer, repair_producer=repair_producer,
            allow_synthetic=allow_synthetic_repair, ledger=ledger,
            repair_cap_per_arm=repair_limit,
        )
        runtime = layered.LayeredRuntime(
            producer, store=store, repair_adapter=adapter,
            run_id=run_id, ledger=ledger, routing_mode=routing_mode,
        )
        bridge = RepairBridge(store, adapter)
        return dict(
            arm=arm, run_id=run_id, store=store, ledger=ledger,
            retry_tracker=retry_tracker, budget=budget, producer=producer,
            repair_producer=repair_producer, adapter=adapter,
            runtime=runtime, bridge=bridge, limits=runtime.limits,
            retrieval_executor=retrieval_executor, empty_executor=empty_executor,
            retrieval_top_n=retrieval_top_n, retrieval_max_chars=retrieval_max_chars,
            shared_store_root=shared_store_root, shared_ledger=shared_ledger,
            max_tokens_for_group=max_tokens, max_tokens_total=max_tokens_total,
            is_shared=is_shared, routing_mode=routing_mode,
            evidence_index=evidence_index,
        )

    prior_infra = bool(
        any(row.get('status') == 'INFRASTRUCTURE_ERROR'
            for row in shared_ledger.completed_calls(SHARED_L1_RUN_ID))
        or any(row.get('status') == 'INFRASTRUCTURE_ERROR'
               for group in GROUPS for row in ledgers[group].completed_calls(run_ids[group]))
    )
    shared_ctx = _build_context(
        SHARED_L1_ARM, SHARED_L1_RUN_ID, shared_store, shared_ledger,
        shared_prior, precomputed['shared_l1']['hard_limit'],
        len(task_list), max_tokens_shared_l1, is_shared=True,
        prefer_fallback=bool(force_free_route),
    )
    contexts = {}
    for group in GROUPS:
        ctx = _build_context(
            group, run_ids[group], stores[group], ledgers[group], priors[group],
            precomputed['per_group'][group]['hard_limit'],
            len(task_list) * DEFAULT_REPAIR_CAP_PER_TASK,
            max_tokens_per_group, prefer_fallback=bool(force_free_route),
        )
        ctx.update(
            group=group,
            compensation_cap=compensation_cap,
            max_calls_for_task=precomputed['per_group'][group]['hard_limit'],
            max_tokens_for_task=max_tokens_per_group,
        )
        contexts[group] = ctx

    # ---- Shared L1: one call per task, reused by all three groups ----
    l1_outcomes = {}
    global_stopped = False
    stop_reason = None
    for task in task_list:
        if global_stopped:
            l1_outcomes[task['id']] = dict(
                message=None, error=None, paused=True, ledger_row=None,
                attempted=False, schema_failed=False, repair_attempted=False,
                repair_verified=False, repair={}, reused=True,
            )
            continue
        if shared_global.remaining() <= 0:
            global_stopped = True
            stop_reason = 'global_hard_limit_reached'
            l1_outcomes[task['id']] = dict(
                message=None, error=base.CallCapReached(), ledger_row=None,
                attempted=False, schema_failed=False, repair_attempted=False,
                repair_verified=False, repair={}, reused=True,
            )
            continue
        if shared_ctx['budget'].remaining() <= 0:
            global_stopped = True
            stop_reason = 'shared_l1_budget_reached'
            l1_outcomes[task['id']] = dict(
                message=None, error=None, paused=True, ledger_row=None,
                attempted=False, schema_failed=False, repair_attempted=False,
                repair_verified=False, repair={}, reused=True,
            )
            continue
        if shared_ctx['ledger'].aggregate(SHARED_L1_RUN_ID).get('total_tokens', 0) >= max_tokens_shared_l1:
            global_stopped = True
            stop_reason = 'token_budget_reached'
            l1_outcomes[task['id']] = dict(
                message=None, error=RuntimeError('provider transport failed: shared L1 token budget exhausted'),
                ledger_row=None, attempted=False, schema_failed=False,
                repair_attempted=False, repair_verified=False, repair={}, reused=True,
            )
            continue
        global_tokens = (shared_ctx['ledger'].aggregate(SHARED_L1_RUN_ID).get('total_tokens', 0)
                         + sum(ledgers[group].aggregate(run_ids[group]).get('total_tokens', 0)
                               for group in GROUPS))
        if global_tokens >= max_tokens_total:
            global_stopped = True
            stop_reason = 'global_token_budget_reached'
            l1_outcomes[task['id']] = dict(
                message=None, error=None, paused=True, ledger_row=None,
                attempted=False, schema_failed=False, repair_attempted=False,
                repair_verified=False, repair={}, reused=True,
            )
            continue
        projection = ablation._l1_projection(task)
        shared_attempt = _resolve_layer_attempt(
            shared_ctx['ledger'], SHARED_L1_RUN_ID, task['id'], 'L1', 1,
            max_extra_infra_attempts=2,
        )
        trajectory_id = f'{SHARED_L1_RUN_ID}:L1:{task["id"]}'
        invocation_id = trajectory_id + ':L1' + ('' if shared_attempt == 1 else f':a{shared_attempt}')
        shared_ctx['adapter'].repair_disabled_reason = None
        invoked = _invoke_role(
            shared_ctx['runtime'], shared_ctx['producer'], shared_ctx['adapter'],
            task, 'L1', projection, trajectory_id=trajectory_id,
            invocation_id=invocation_id, run_id=SHARED_L1_RUN_ID,
            ledger=shared_ctx['ledger'], attempt=shared_attempt,
        )
        if invoked['schema_failed']:
            shared_ctx['adapter'].repair_disabled_reason = '每个共享 L1 任务最多一次修复（已使用）'
        elif invoked['repair_attempted']:
            shared_ctx['adapter'].repair_disabled_reason = None
        invoked['reused'] = True
        if (routing_mode == gaps.ROUTING_MODE_EVIDENCE
                and invoked.get('error') is None
                and isinstance(invoked.get('message'), dict)
                and isinstance(invoked['message'].get('content'), dict)):
            evidence_idx = gaps.evidence_index_for_task(task, evidence_index)
            comp_rows = [
                row for row in shared_ledger.completed_calls(SHARED_L1_RUN_ID)
                if str(row.get('task_id')) == str(task['id'])
                and row.get('layer') == 'L1' and row.get('call_kind') == 'compensation'
                and row.get('status') == 'ACCEPTED'
            ]
            replayed_compensation = bool(comp_rows)
            if comp_rows:
                comp_attempt = max(int(row.get('attempt') or 2) for row in comp_rows)
                comp_invoked = _invoke_role(
                    shared_ctx['runtime'], shared_ctx['producer'], shared_ctx['adapter'],
                    task, 'L1', projection, trajectory_id=trajectory_id,
                    invocation_id=trajectory_id + f':L1:compensated:a{comp_attempt}',
                    run_id=SHARED_L1_RUN_ID, ledger=shared_ledger,
                    attempt=comp_attempt, call_kind='compensation')
                if (comp_invoked.get('error') is None
                        and isinstance(comp_invoked.get('message'), dict)
                        and isinstance(comp_invoked['message'].get('content'), dict)):
                    invoked = comp_invoked
                    invoked['reused'] = True
                    invoked['l1_compensation_replayed'] = True
            l1_context = gaps.l1_resolution_context(
                task, projection, evidence_index=evidence_idx,
                model_correction_attempted=replayed_compensation)
            resolution = shared_ctx['runtime'].resolve_l1(
                invoked['message']['content'], l1_context)
            l1_event = resolution['event']
            if (not replayed_compensation
                    and resolution.get('accepted_content_ref') is None
                    and ablation._l1_model_correction(l1_event)):
                shared_ctrl = gaps.GapCompensationController(
                    store=shared_store, run_id=SHARED_L1_RUN_ID, node_id=task['id'],
                    max_compensations=1, max_total_compensations=1,
                    max_infra_retries=0, ledger=shared_ledger)
                compensation = shared_ctrl.observe(decision=l1_event, ledger=shared_ledger)
                invoked['l1_compensation'] = copy.deepcopy(compensation)
                if compensation.get('terminal_state') == gaps.TERMINAL_CONTINUE:
                    comp_projection = copy.deepcopy(projection)
                    constraints = list(comp_projection.get('constraints') or [])
                    constraints.append('Evidence routing correction: '
                                       + ablation._l1_correction_message(l1_event))
                    comp_projection['constraints'] = constraints[:64]
                    comp_attempt = max(2, int(shared_attempt) + 1)
                    comp_invocation = trajectory_id + f':L1:compensated:a{comp_attempt}'
                    comp_invoked = _invoke_role(
                        shared_ctx['runtime'], shared_ctx['producer'], shared_ctx['adapter'],
                        task, 'L1', comp_projection, trajectory_id=trajectory_id,
                        invocation_id=comp_invocation, run_id=SHARED_L1_RUN_ID,
                        ledger=shared_ctx['ledger'], attempt=comp_attempt,
                        call_kind='compensation')
                    if (comp_invoked.get('error') is None
                            and isinstance(comp_invoked.get('message'), dict)
                            and isinstance(comp_invoked['message'].get('content'), dict)):
                        retry_context = gaps.l1_resolution_context(
                            task, comp_projection, evidence_index=evidence_idx,
                            model_correction_attempted=True)
                        resolution = shared_ctx['runtime'].resolve_l1(
                            comp_invoked['message']['content'], retry_context)
                    comp_invoked['l1_compensation'] = copy.deepcopy(compensation)
                    comp_invoked['reused'] = True
                    invoked = comp_invoked
            invoked['l1_resolution'] = resolution
            invoked['reused'] = True
        l1_outcomes[task['id']] = invoked
        if invoked['ledger_row'] and invoked['ledger_row'].get('status') == 'INFRASTRUCTURE_ERROR':
            global_stopped = True
            stop_reason = 'infra_pause'
        elif invoked['error'] is not None:
            if type(invoked['error']).__name__ == 'CallCapReached':
                global_stopped = True
                stop_reason = 'shared_l1_budget_reached'
            else:
                decision = classify_failure(invoked['error'])
                if decision['category'] == FAILURE_ENVIRONMENT_INFRASTRUCTURE:
                    global_stopped = True
                    stop_reason = 'infra_pause' 

    # ---- Per-task, rotated groups ----
    results_by_group = {group: [] for group in GROUPS}
    task_map = {}
    for index, task in enumerate(task_list):
        group_order = GROUPS[index % 3:] + GROUPS[:index % 3]
        for group in group_order:
            ctx = contexts[group]
            prior_l2 = any(
                row.get('task_id') == task['id'] and row.get('layer') == 'L2'
                for row in ctx['ledger'].completed_calls(ctx['run_id'])
            )
            global_tokens = (shared_ctx['ledger'].aggregate(SHARED_L1_RUN_ID).get('total_tokens', 0)
                             + sum(ledgers[arm].aggregate(run_ids[arm]).get('total_tokens', 0)
                                   for arm in GROUPS))
            if global_tokens >= max_tokens_total:
                global_stopped = True
                stop_reason = 'global_token_budget_reached'
            if global_stopped or shared_global.remaining() <= 0:
                global_stopped = True
                stop_reason = stop_reason or 'global_hard_limit_reached'
                result = _base_terminal(
                    task, group, 'BLOCKED', '全局真实调用硬上限已到达，停止发起新调用',
                    first_pass=_new_first_pass(task), post_repair=_new_post_repair(task),
                    counts_as_reasoning_error=False,
                )
                result = _attach_cost_metrics(result, ctx['ledger'], ctx['producer'], ctx['run_id'])
                result['wall_duration_ms'] = 0
            elif ctx['budget'].remaining() <= 0 and not prior_l2:
                result = _base_terminal(
                    task, group, 'BLOCKED', '本组调用预算上限已到达，停止发起新调用',
                    first_pass=_new_first_pass(task), post_repair=_new_post_repair(task),
                    counts_as_reasoning_error=False,
                )
                result = _attach_cost_metrics(result, ctx['ledger'], ctx['producer'], ctx['run_id'])
                result['wall_duration_ms'] = 0
            elif (ctx['ledger'].aggregate(ctx['run_id']).get('total_tokens', 0)
                  >= max_tokens_per_group and not prior_l2):
                result = _base_terminal(
                    task, group, 'STOPPED_TOKEN_BUDGET', '本组 Token 预算上限已到达，停止发起新调用',
                    first_pass=_new_first_pass(task), post_repair=_new_post_repair(task),
                    counts_as_reasoning_error=False,
                )
                result = _attach_cost_metrics(result, ctx['ledger'], ctx['producer'], ctx['run_id'])
                result['wall_duration_ms'] = 0
            else:
                try:
                    result = _run_group_task(ctx, task, l1_outcomes[task['id']])
                except Exception as error:
                    if type(error).__name__ == 'CallCapReached':
                        global_stopped = shared_global.remaining() <= 0
                        result = _base_terminal(
                            task, group, 'BLOCKED', '调用前达到真实调用上限',
                            first_pass=_new_first_pass(task), post_repair=_new_post_repair(task),
                            counts_as_reasoning_error=False,
                        )
                        result = _attach_cost_metrics(
                            result, ctx['ledger'], ctx['producer'], ctx['run_id'])
                        result['wall_duration_ms'] = 0
                    else:
                        raise
            results_by_group[group].append(result)
            task_map[(task['id'], group)] = result
            if result.get('state') in {'STOPPED_INFRA_FAILURE', 'L1_INFRA_FAILURE'}:
                global_stopped = True
                stop_reason = 'infra_pause'
        if shared_global.remaining() <= 0:
            global_stopped = True
            stop_reason = stop_reason or 'global_hard_limit_reached'


    groups_summary = {}
    for group in GROUPS:
        ctx = contexts[group]
        run_id = run_ids[group]
        ledger_rows = ctx['ledger'].completed_calls(run_id)
        metrics = _group_metrics(group, results_by_group[group], ctx['ledger'], ctx['budget'], run_id)
        groups_summary[group] = dict(
            group=group, label=GROUP_LABELS[group], run_id=run_id,
            sequence=list(GROUP_SEQUENCES[group]),
            model=ctx['producer'].model,
            repair_model=ctx['repair_producer'].model,
            provider_retries=ctx['producer'].provider_retries,
            rate_limit_retries=ctx['producer'].rate_limit_retries,
            transport_retries_provider=ctx['producer'].transport_retries,
            total_transport_retries=len(ctx['retry_tracker'].events),
            retry_events=copy.deepcopy(ctx['retry_tracker'].events),
            route_fallback=dict(
                switched=getattr(ctx['producer'], 'route_switched', False),
                prefer_fallback_initial=bool(prior_infra),
                fallback_calls=getattr(ctx['producer'], 'fallback_calls', 0),
                blocked_model_mismatch=getattr(
                    ctx['producer'], 'fallback_blocked_model_mismatch', 0),
                same_model_only=bool(getattr(ctx['producer'], 'fallback_same_model', False)),
                paid_fallback_allowed=False,
                events=copy.deepcopy(getattr(ctx['producer'], 'route_events', [])),
                training_eligible=False,
            ),
            resume=dict(
                prior_http_attempts=priors[group]['total'],
                prior_ledger_calls=priors[group]['counts'].get('total', 0),
                prior_transport_retries=priors[group]['retries'],
                new_http_attempts=ctx['budget'].total - priors[group]['total'],
                total_http_attempts=ctx['budget'].total,
                new_ledger_calls=len(ledger_rows) - priors[group]['counts'].get('total', 0),
                total_ledger_calls=len(ledger_rows),
            ),
            metrics=metrics,
            call_budget=ctx['budget'].snapshot(),
            tasks=results_by_group[group],
            ledger_calls=ledger_rows,
            token_ledger=ctx['ledger'].aggregate(run_id),
            failure_routing=ctx['ledger'].route_summary(run_id),
            infrastructure=copy.deepcopy(metrics.get('infrastructure') or {}),
            evaluation_policy=copy.deepcopy(EVALUATION_POLICY),
            training_eligible=False,
        )

    shared_ledger_rows = shared_ledger.completed_calls(SHARED_L1_RUN_ID)
    shared_summary = dict(
        run_id=SHARED_L1_RUN_ID, store=str(shared_store_root), arm=SHARED_L1_ARM,
        model=shared_ctx['producer'].model,
        repair_model=shared_ctx['repair_producer'].model,
        ledger_calls=shared_ledger_rows,
        token_ledger=shared_ledger.aggregate(SHARED_L1_RUN_ID),
        call_budget=shared_ctx['budget'].snapshot(),
        total_transport_retries=len(shared_ctx['retry_tracker'].events),
        retry_events=copy.deepcopy(shared_ctx['retry_tracker'].events),
        route_fallback=dict(
            switched=getattr(shared_ctx['producer'], 'route_switched', False),
            prefer_fallback_initial=bool(prior_infra),
            fallback_calls=getattr(shared_ctx['producer'], 'fallback_calls', 0),
            blocked_model_mismatch=getattr(
                shared_ctx['producer'], 'fallback_blocked_model_mismatch', 0),
            same_model_only=bool(getattr(shared_ctx['producer'], 'fallback_same_model', False)),
            paid_fallback_allowed=False,
            events=copy.deepcopy(getattr(shared_ctx['producer'], 'route_events', [])),
            training_eligible=False,
        ),
        infrastructure=_infra_breakdown(
            shared_ledger_rows, shared_ctx['retry_tracker'].events),
        tasks={task_id: dict(
            status=(outcome['ledger_row'] or {}).get('status'),
            ledger_key=(outcome['ledger_row'] or {}).get('idempotency_key'),
            raw_ref=(outcome['ledger_row'] or {}).get('raw_ref'),
            tokens=dict(
                prompt=int((outcome['ledger_row'] or {}).get('prompt_tokens') or 0),
                completion=int((outcome['ledger_row'] or {}).get('completion_tokens') or 0),
                total=int((outcome['ledger_row'] or {}).get('total_tokens') or 0),
            ),
            training_eligible=False,
        ) for task_id, outcome in l1_outcomes.items()},
        training_eligible=False,
    )

    paired = []
    for task in task_list:
        row = dict(task_id=task['id'], function=task['function'], groups={})
        for group in GROUPS:
            result = task_map[(task['id'], group)]
            row['groups'][group] = dict(
                state=result['state'], detail=result['detail'],
                first_pass=copy.deepcopy(result['first_pass']),
                post_repair=copy.deepcopy(result['post_repair']),
                calls=copy.deepcopy(result.get('calls', {})),
                tokens=copy.deepcopy(result.get('tokens', {})),
                virtual_tokens=copy.deepcopy(result.get('virtual_tokens', {})),
                compensation=copy.deepcopy((result.get('compensation') or {}).get('by_category', {})),
                plan_fidelity=copy.deepcopy((result.get('l3') or {}).get('plan_fidelity', {})),
                reuse_summary=copy.deepcopy((result.get('l3') or {}).get('reuse_summary', {})),
                diagnostic_repair=copy.deepcopy(result.get('diagnostic_repair') or {}),
                training_eligible=False,
            )
        paired.append(row)

    actual_ledger = {}
    for group in GROUPS:
        ledger = groups_summary[group]['token_ledger']
        actual_ledger[group] = dict(
            original_calls=groups_summary[group]['metrics']['first_pass']['original_calls'],
            repair_calls=groups_summary[group]['metrics']['repair']['attempted'],
            ledger_logical_calls=ledger.get('total_calls', 0) if ledger else 0,
            transport_retries=groups_summary[group]['total_transport_retries'],
            total_http_attempts=groups_summary[group]['resume']['total_http_attempts'],
            per_group_hard_limit=precomputed['per_group'][group]['hard_limit'],
            planned_actual_first_pass=precomputed['per_group'][group]['first_pass_by_layer_actual'],
            planned_compensation_cap=precomputed['per_group'][group]['compensation_by_layer'],
            planned_repair_cap=precomputed['per_group'][group]['repair_cap'],
            infrastructure=copy.deepcopy(groups_summary[group]['infrastructure']),
        )

    base_summary.update(
        status=_summary_status(task_map, global_stopped=global_stopped),
        groups=groups_summary,
        shared_l1=shared_summary,
        global_budget=shared_global.snapshot(),
        actual_budget=dict(
            groups=actual_ledger,
            shared_l1_http_attempts=shared_ctx['budget'].total,
            shared_l1_hard_limit=precomputed['shared_l1']['hard_limit'],
            global_http_attempts=shared_global.total,
            global_hard_limit=shared_global.limit,
            virtual_pipeline_tokens=dict(
                (group, sum(int((row.get('virtual_tokens') or {}).get('total') or 0)
                            for row in groups_summary[group]['tasks']))
                for group in GROUPS
            ),
        ),
        task_results=[task_map[(task['id'], group)] for task in task_list for group in GROUPS],
        paired=paired,
        stop_reason=stop_reason,
        infrastructure=dict(
            shared_l1=copy.deepcopy(shared_summary.get('infrastructure') or {}),
            groups={group: copy.deepcopy(groups_summary[group].get('infrastructure') or {})
                    for group in GROUPS},
            counts_as_reasoning_error=False,
            training_eligible=False,
        ),
    )
    return base_summary


# ---------------------------------------------------------------------------
# Markdown report rendering


def _fmt_rate(value):
    return 'N/A' if value is None else f'{value * 100:.1f}%'


def _fmt_int(value):
    try:
        return f'{int(value):,}'
    except (TypeError, ValueError):
        return str(value)


def render_report(summary, *, date='2026-12-21'):
    lines = []
    append = lines.append
    status = summary.get('status')
    append('# L2 缺口六分类有界补偿、L3 计划保真交接与 C1/C2 对照实验（df-l2-gap-compensation）')
    append('')
    append(f'- 日期：{date}')
    append('- 工单：`df-l2-gap-compensation`（三张串行工单第 3 张；用户 2026-12-21 20:49 已批准）')
    c2_metrics = ((summary.get('groups') or {}).get('C2') or {}).get('metrics') or {}
    c2_post = c2_metrics.get('post_repair') or {}
    c2_first = c2_metrics.get('first_pass') or {}
    if status == 'PREFLIGHT':
        conclusion = 'PREFLIGHT'
    elif status != 'COMPLETED':
        conclusion = 'BLOCKED（实验未完成）'
    elif c2_post.get('business_passed', 0) < c2_first.get('tasks_total', 0):
        conclusion = 'FAIL（C2 六题回归未全通过）'
    else:
        conclusion = 'PASS（六题回归完成）'
    append(f'- 状态：**{conclusion}**；实验运行状态：`{status}`')
    append('- 训练资格：所有记录保持 `training_eligible=false`；本实验不进入正式训练导出')
    append('')
    append('## 0. 预算预计算（真实调用前写入）')
    append('')
    pre = summary.get('precomputed_budget') or {}
    append(f"- 任务数：{pre.get('task_count')}；组：{', '.join(pre.get('groups') or [])}；"
           f"共享 L1 run_id：`{summary.get('shared_l1_run_id')}`。")
    append(f"- 全局真实调用硬上限：`{pre.get('actual_hard_limit')}`（按每组配置计算合计 "
           f"`{pre.get('computed_actual_hard_limit')}`，含共享 L1 修复/重试与每组修复/重试储备）。")
    append(f"- 说明：{pre.get('cap_semantics')}")
    append('')
    append('| 组 | 每任务每层首过（虚拟） | 每任务每层实际 | 每任务补偿上限 | 修复上限 | 重试储备 | 实际硬上限 | 虚拟完整链路硬上限 |')
    append('|---|---|---|---:|---:|---:|---:|---:|')
    for group in pre.get('groups') or []:
        row = pre['per_group'][group]
        append(f"| `{group}` | L1=1(复用), L2=1, L3=1 | L2=1, L3=1 | "
               f"L2={row['per_task_by_layer']['L2']['compensation_cap']} | {row['repair_cap']} | "
               f"{row['retry_reserve']} | {row['hard_limit']} | {row['virtual_pipeline_hard_limit']} |")
    shared = pre.get('shared_l1') or {}
    append(f"| 共享 L1 | L1={shared.get('first_pass')} | L1={shared.get('first_pass')} | 0 | "
           f"{shared.get('repair_cap')} | {shared.get('retry_reserve')} | {shared.get('hard_limit')} | — |")
    append('')
    token_budget = pre.get('token_budget') or {}
    append(f"- Token 上限：每组 `{token_budget.get('max_tokens_per_group')}`，共享 L1 "
           f"`{token_budget.get('max_tokens_shared_l1')}`，全局 `{token_budget.get('max_tokens_total')}`；"
           '每次真实调用前按 TraceLedger 累计核账，超限即停止。')
    append('- 续跑口径：同一 `run_id` 已完成的调用通过 TraceLedger 幂等键重放，不再次计数/不重发 HTTP；'
           '学校通道 429 按既有退避口径计数并在持续 429 时暂停，同 `run_id` 续跑，不无差别补跑。')
    append('- C0 不重跑：以历史 `/tmp/minari-df-l2-ablation-20261221/C` 作跨版本参考。')
    append('')
    estimates = summary.get('prompt_token_estimates') or {}
    if estimates:
        append('### 0.1 按组×层 Prompt Token 预估计（零 API；未含 L2/L3 实际输出）')
        append('')
        append('| 组 | L1 估算（共享复用） | L2 估算 | L3 基础估算 | L2/L3 最大补全上限 |')
        append('|---|---:|---:|---:|---:|')
        for group in GROUPS:
            row = estimates.get(group) or {}
            comp = max((row.get('L2', {}).get('max_completion', 0),
                        row.get('L3', {}).get('max_completion', 0)) or [0])
            append(f"| `{group}` | {row.get('L1', {}).get('total', 0):,}（复用） | "
                   f"{row.get('L2', {}).get('total', 0):,} | {row.get('L3', {}).get('total', 0):,} | {comp:,} |")
        append('')

    if status == 'PREFLIGHT':
        append('## 1. 预检（尚未发起真实调用）')
        append('')
        append(f"- 环境状态：`{(summary.get('env') or {}).get('status')}`；"
               f"模型：`{(summary.get('models') or {}).get('school')}`（首过）/`{(summary.get('models') or {}).get('repair')}`（修复）。")
        append(f"- 账本已有调用：共享 L1 {len((summary.get('shared_l1') or {}).get('ledger_calls') or [])} 条；"
               + '；'.join(f"{g} {len((summary.get('groups') or {}).get(g, {}).get('ledger_calls') or [])} 条"
                          for g in GROUPS) + '。')
        append('')
        return '\n'.join(lines) + '\n'

    if status == 'BLOCKED':
        append(f"## 1. 配置阻塞\n\n- 原因：`{summary.get('block_reason')}`\n")
        return '\n'.join(lines) + '\n'

    append('## 1. 对照实验结果（n=6，仅描述性）')
    append('')
    append('> 说明：n=6 为原消融开发回归题，样本小且题目已参与设计调整；以下数字只作描述性对照，'
           '不作统计显著性或泛化收益结论。C0 为历史跨版本参考，不重跑。')
    append('')
    append('| 组 | 首过题通过 | 首过断言 | 修复后题通过 | 修复后断言 | 逻辑调用 | Token | 估算调用 | 传输/429 重试 | L2→L3 到达 | 计划保真 |')
    append('|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
    for group in GROUPS:
        row = (summary.get('groups') or {}).get(group) or {}
        m = row.get('metrics') or {}
        fp = m.get('first_pass') or {}
        pr = m.get('post_repair') or {}
        tl = row.get('token_ledger') or {}
        append(f"| `{group}` | {fp.get('business_passed', 0)}/{fp.get('tasks_total', 0)} | "
               f"{fp.get('assertions_passed', 0)}/{fp.get('assertions_total', 0)} | "
               f"{pr.get('business_passed', 0)}/{fp.get('tasks_total', 0)} | "
               f"{pr.get('assertions_passed', 0)}/{pr.get('assertions_total', 0)} | "
               f"{tl.get('total_calls', 0)} | {_fmt_int(tl.get('total_tokens', 0))} | "
               f"{tl.get('estimated_calls', 0)} | {row.get('total_transport_retries', 0)} | "
               f"{fp.get('l2_to_l3_arrived', 0)}/{fp.get('tasks_total', 0)} | "
               f"{fp.get('plan_faithful', 0)}/{fp.get('tasks_total', 0)} |")
    hist = summary.get('historical_c0') or {}
    if hist.get('available'):
        hagg = hist.get('aggregate') or {}
        append(f"| C0（历史，不重跑） | 0/6 | 0/73 | 0/6 | 0/73 | {hagg.get('total_calls', 0)} | "
               f"{_fmt_int(hagg.get('total_tokens', 0))} | {hagg.get('estimated_calls', 0)} | — | 0/6 | — |")
    append('')
    append('## 2. 逐题结果（首过/修复后/到达 L3/补偿与保真）')
    append('')
    append('| 题目 | C1 状态/断言 | C2 状态/断言 | NL 状态/断言 | C1/C2/NL L2→L3 | C1/C2 计划保真 |')
    append('|---|---|---|---|---|---|')
    paired = summary.get('paired') or []
    for row in paired:
        cells = []
        for group in GROUPS:
            cell = (row.get('groups') or {}).get(group) or {}
            fp = cell.get('first_pass') or {}
            pr = cell.get('post_repair') or {}
            cells.append(f"{cell.get('state')} / 首过 {fp.get('cases_passed', 0)}/{fp.get('cases_total', 0)}"
                         f" / 修复后 {pr.get('cases_passed', 0)}/{pr.get('cases_total', 0)}")
        arrived = '/'.join(
            ('是' if ((row.get('groups') or {}).get(g, {}).get('first_pass') or {}).get('l2_to_l3_arrived') else '否')
            for g in GROUPS)
        faithful = '/'.join(
            (str(((row.get('groups') or {}).get(g, {}).get('first_pass') or {}).get('plan_faithful')))
            for g in ('C1', 'C2'))
        append(f"| `{row.get('task_id')}` | " + ' | '.join(cells) + f" | {arrived} | {faithful} |")
    append('')

    append('## 3. 账本、预算与实际调用')
    append('')
    append('| 范围 | run_id | 首过逻辑调用 | 修复 | 账本逻辑调用 | 传输/429 重试 | 总 HTTP 尝试 | 硬上限 | 上游 Token | 补全 Token | 总 Token | 估算调用 |')
    append('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
    shared_row = summary.get('shared_l1') or {}
    stl = shared_row.get('token_ledger') or {}
    append(f"| 共享 L1 | `{shared_row.get('run_id')}` | {len(shared_row.get('ledger_calls') or [])} | 0 | "
           f"{stl.get('total_calls', 0)} | {shared_row.get('total_transport_retries', 0)} | "
           f"{(shared_row.get('call_budget') or {}).get('total', 0)} | "
           f"{pre.get('shared_l1', {}).get('hard_limit')} | {stl.get('prompt_tokens', 0)} | "
           f"{stl.get('completion_tokens', 0)} | {stl.get('total_tokens', 0)} | {stl.get('estimated_calls', 0)} |")
    for group in GROUPS:
        row = (summary.get('groups') or {}).get(group) or {}
        tl = row.get('token_ledger') or {}
        m = row.get('metrics') or {}
        append(f"| `{group}` | `{row.get('run_id')}` | {(m.get('first_pass') or {}).get('original_calls', 0)} | "
               f"{(m.get('repair') or {}).get('attempted', 0)} | {tl.get('total_calls', 0)} | "
               f"{row.get('total_transport_retries', 0)} | {(row.get('resume') or {}).get('total_http_attempts', 0)} | "
               f"{pre.get('per_group', {}).get(group, {}).get('hard_limit')} | {tl.get('prompt_tokens', 0)} | "
               f"{tl.get('completion_tokens', 0)} | {tl.get('total_tokens', 0)} | {tl.get('estimated_calls', 0)} |")
    append('')
    virtual = (summary.get('actual_budget') or {}).get('virtual_pipeline_tokens') or {}
    if virtual:
        append('- 虚拟完整链路 Token（含每组各自复用共享 L1 的虚拟成本）：' +
               '；'.join(f"`{g}` {_fmt_int(v)}" for g, v in virtual.items()) + '。')
    append(f"- 账本防重复：同一 run_id/Store 续跑重放已完成调用，不重复计费/不重发；"
           f"实际总 HTTP 尝试 `{(summary.get('actual_budget') or {}).get('global_http_attempts', 0)}` / 硬上限 "
           f"`{(summary.get('actual_budget') or {}).get('global_hard_limit', pre.get('actual_hard_limit'))}`。")
    append(f"- 停止/暂停原因：`{summary.get('stop_reason') or '无'}`；"
           '持续 429/传输故障时按既有口径暂停，同 run_id 续跑只补失败调用，不无差别重跑。')
    fallback_rows = []
    shared_fb = (summary.get('shared_l1') or {}).get('route_fallback') or {}
    if shared_fb:
        fallback_rows.append(('共享 L1', shared_fb))
    for group in GROUPS:
        fb = ((summary.get('groups') or {}).get(group) or {}).get('route_fallback') or {}
        if fb:
            fallback_rows.append((group, fb))
    if any(row.get('switched') or row.get('fallback_calls') for _, row in fallback_rows):
        append('- 路由回退：学校 `UNIVERSITY_*` 通道在传输/429 有界重试后仍失败时，改走 `FREE_LLM_*` 免费路由'
               '（仍请求同一示范模型 `qwen3.8-27b`），每次回退写入 `l2-gap-route-switch`/'
               '`l2-gap-route-fallback` 原始记录并保持 `training_eligible=false`：')
        for name, fb in fallback_rows:
            append(f"  - `{name}`：switched={fb.get('switched')}，fallback_calls={fb.get('fallback_calls')}，"
                   f"prefer_fallback_initial={fb.get('prefer_fallback_initial')}")
    append('')

    append('## 4. 缺口六分类与补偿（P0-4）')
    append('')
    append('| 组 | 补偿决策数 | 补偿调用 | 模型声称被拒 | 运行时确认 | 六分类分布 |')
    append('|---|---:|---:|---:|---:|---|')
    for group in GROUPS:
        row = (summary.get('groups') or {}).get(group) or {}
        comp = (row.get('metrics') or {}).get('compensation') or {}
        cat_text = '，'.join(f'{k}={v}' for k, v in sorted((comp.get('gap_categories') or {}).items())) or '无'
        decisions = sum(len((task.get('compensation') or {}).get('decisions') or [])
                        for task in row.get('tasks') or [])
        confirmed = sum(1 for task in row.get('tasks') or []
                        if (task.get('compensation') or {}).get('runtime_confirmed', 0))
        append(f"| `{group}` | {decisions} | {comp.get('compensation_calls', 0)} | "
               f"{comp.get('model_claim_rejections', 0)} | {confirmed} | {cat_text} |")
    append('')
    append('- 模型提报与运行时确认分离：每条补偿记录同时保存 `model_reported`（模型 gap 字段/信号）与 '
           '`runtime_evidence`/`confirmed_by_runtime`（projection、候选、验证、错误类型）；'
           '未获运行时确认的模型声称不自动获得失败类别或绕过安全。')
    append('- `INFRA_FAILURE` 仅由运行时传输/429/服务错误确认，按有界重试计数且 `counts_as_reasoning_error=false`；'
           '充分指定任务上模型声称缺需求/缺事实会被拒绝（`EVASION_REJECTED_TASK_FULLY_SPECIFIED`），'
           '相关记录 `supervision_label=evasion_not_training_positive`、`training_eligible=false`。')
    append('')

    append('## 5. L3 计划保真交接（P0-6）')
    append('')
    append('| 组 | 到达 L3 | 计划保真（faithful） | 接口已验证 | 采用 | 改造 | 未采用 | 偏离分类 |')
    append('|---|---:|---:|---:|---:|---:|---:|---|')
    for group in GROUPS:
        row = (summary.get('groups') or {}).get(group) or {}
        m = row.get('metrics') or {}
        fp = m.get('first_pass') or {}
        cons = m.get('plan_consumption') or {}
        dev = '，'.join(f'{k}={v}' for k, v in sorted((cons.get('deviations') or {}).items())) or '无'
        append(f"| `{group}` | {fp.get('l2_to_l3_arrived', 0)}/6 | {fp.get('plan_faithful', 0)}/6 | "
               f"{fp.get('interface_verified', 0)}/6 | {cons.get('adopted', 0)} | "
               f"{cons.get('adapted', 0)} | {cons.get('not_adopted', 0)} | {dev} |")
    append('')
    append('- 交接结构 `l3_plan_handoff_v1`：L1 目标/契约/约束、L2 计划、所选 Primitive 精确 ID/revision/契约摘要、'
           '待实现行为与 proposals、CP 编辑区域/base_hash、真实源码上下文、约束到验证项映射。')
    append('- 无 L3 到达记录时 `plan_handoff_report` 返回 `l3_arrived=false`、`interface_verified=false`，'
           '不宣称 L2→L3 接口已验证；需要改契约时 L3 必须上行，运行时拒绝静默改需求。')
    append('- P0-3 统一政策：`plan_fidelity` 是可选的模型自报，不再是 BIR 组额外承担的逐项自证；'
           '未自报时 `faithful=未观测`（不计为已核实），语义正确性统一按同一任务级隐藏义务清单。'
           ' L3 自报 `adopted` 也不等同于已验证复用；证据核查结果单独列出：')
    for group in GROUPS:
        row = (summary.get('groups') or {}).get(group) or {}
        reuse = ((row.get('metrics') or {}).get('plan_consumption') or {}).get('reuse_evidence') or {}
        append(f"- `{group}` 复用证据：声明 adopted={reuse.get('declared_adopted', 0)}，"
               f"静态代码调用={reuse.get('static_call_evidence', 0)}，"
               f"本地实现/适配={reuse.get('local_implementation', 0)}，"
               f"unknown={reuse.get('unknown', 0)}，已执行验证={reuse.get('execution_verified', 0)}，"
               f"verified_reuse={reuse.get('verified_reuse', 0)}。")
    append('')

    append('## 6. 失败路由与修复')
    append('')
    append('| 组 | 路由数 | 修复尝试 | 修复复验通过 | 修复复验率 | 路由分布 |')
    append('|---|---:|---:|---:|---:|---|')
    for group in GROUPS:
        row = (summary.get('groups') or {}).get(group) or {}
        m = row.get('metrics') or {}
        rep = m.get('repair') or {}
        routing = row.get('failure_routing') or {}
        append(f"| `{group}` | {routing.get('total', 0)} | {rep.get('attempted', 0)} | "
               f"{rep.get('passed', 0)} | {_fmt_rate(rep.get('revalidation_rate'))} | "
               f"category={routing.get('by_category', {})}, route={routing.get('by_route', {})} |")
    append('')
    append('- 修复政策：每题每组最多 1 次可选诊断性修复；首过结果在修复前独立冻结，'
           '诊断性修复及其复验结果单独统计，不并入首过。')
    for group in GROUPS:
        row = (summary.get('groups') or {}).get(group) or {}
        m = row.get('metrics') or {}
        diag = m.get('diagnostic_repair') or {}
        infra = row.get('infrastructure') or {}
        append(f"- `{group}`：诊断性修复触发任务 {diag.get('triggered_tasks', 0)}，"
               f"尝试 {diag.get('attempted', 0)}，复验通过 {diag.get('verified', 0)}；"
               f"基础设施分类={infra.get('by_kind', {})}（不计入推理错误）。")
    append('- 路由回退仅允许同一模型；模型不一致时拒绝回退并记录，不静默升级或切换付费模型。')
    append('')

    append('## 7. 结论与限制')
    append('')
    append('- 本报告数字来自真实学校 Qwen 通道调用（仅 DeepSeek 作失败修复兜底），逐题轨迹/账本/Token 保存在 '
           f"`{summary.get('store_root', DEFAULT_STORE_ROOT)}` 各 Store 的 SQLite/artifacts 与共享 L1 Store 中；"
           '均为 `training_eligible=false`。')
    append('- n=6 仅描述性：不宣称统计显著、不宣称对目标小模型的泛化收益；原六题已参与设计调整，'
           '不是无偏最终评测；C0 为历史跨版本参考。')
    append('- 本单未绑定、安装、晋升任何 Primitive；C2 的 Top-N 候选仅作计划参考（`binding_authorized=false`、'
           '`executable=false`），未修改冻结 `behavior_proto/` 目录或 `admitted` 字段。')
    append('')
    return '\n'.join(lines) + '\n'


def write_report(summary, path=None, *, date='2026-12-21'):
    target = DEFAULT_REPORT_PATH if path is None else Path(path)
    if not target.is_absolute():
        target = ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_report(summary, date=date), encoding='utf-8')
    return target


def write_preflight_log(summary, store_root=None):
    root = Path(store_root) if store_root is not None else DEFAULT_STORE_ROOT
    root.mkdir(parents=True, exist_ok=True)
    path = root / DEFAULT_PREFLIGHT_LOG
    path.write_text(canonical(summary), encoding='utf-8')
    return path


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("l2_gap_experiment", argv)
    parser = argparse.ArgumentParser(
        description='Run the C1/C2/NL gap-compensation controlled experiment. '
                    'UNIVERSITY_* is first-pass; DeepSeek is repair-only; secrets are never printed.'
    )
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--store-root', type=str, default=None)
    parser.add_argument('--report', type=str, default=None)
    parser.add_argument('--config', type=str, default=None)
    parser.add_argument('--max-output-tokens', type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    parser.add_argument('--timeout-seconds', type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument('--min-interval-seconds', type=float, default=DEFAULT_MIN_INTERVAL_SECONDS)
    parser.add_argument('--total-call-limit', type=int, default=None)
    parser.add_argument('--max-transport-retries', type=int, default=DEFAULT_MAX_TRANSPORT_RETRIES)
    parser.add_argument('--transport-backoff-seconds', type=float,
                        default=DEFAULT_TRANSPORT_BACKOFF_SECONDS)
    parser.add_argument('--rate-limit-backoff-seconds', type=float,
                        default=DEFAULT_RATE_LIMIT_BACKOFF_SECONDS)
    parser.add_argument('--retry-backoff-cap-seconds', type=float,
                        default=DEFAULT_RETRY_BACKOFF_CAP_SECONDS)
    parser.add_argument('--retry-reserve-per-group', type=int,
                        default=DEFAULT_RETRY_RESERVE_PER_GROUP)
    parser.add_argument('--compensation-cap', type=int, default=DEFAULT_COMPENSATION_CAP_PER_TASK)
    parser.add_argument('--max-tokens-per-group', type=int, default=DEFAULT_MAX_TOKENS_PER_GROUP)
    parser.add_argument('--retrieval-top-n', type=int, default=DEFAULT_RETRIEVAL_TOP_N)
    parser.add_argument('--retrieval-max-chars', type=int, default=DEFAULT_RETRIEVAL_MAX_CHARS)
    args = parser.parse_args(argv)
    if not args.live and not args.preflight:
        defaults = base.load_trace_defaults(args.config)
        print(canonical(dict(
            version=VERSION, status='DRY_RUN', training_eligible=False,
            env=base.provider_env_status(os.environ, default_model=defaults['demo_model']),
            precomputed_budget=_precomputed_budget(
                len(ablation.tasks()), compensation_cap_per_task=args.compensation_cap,
                retry_reserve_per_group=args.retry_reserve_per_group,
                total_call_limit=args.total_call_limit,
            ),
            instruction='pass --preflight to write the budget draft or --live to issue real calls',
        )))
        return 0
    try:
        summary = run_experiment(
            store_root=args.store_root, config_path=args.config,
            max_output_tokens=args.max_output_tokens,
            timeout_seconds=args.timeout_seconds,
            min_interval_seconds=args.min_interval_seconds,
            total_call_limit=args.total_call_limit,
            retry_reserve_per_group=args.retry_reserve_per_group,
            max_transport_retries=args.max_transport_retries,
            transport_backoff_seconds=args.transport_backoff_seconds,
            rate_limit_backoff_seconds=args.rate_limit_backoff_seconds,
            retry_backoff_cap_seconds=args.retry_backoff_cap_seconds,
            preflight_only=args.preflight and not args.live,
            retrieval_top_n=args.retrieval_top_n,
            retrieval_max_chars=args.retrieval_max_chars,
            compensation_cap=args.compensation_cap,
            max_tokens_per_group=args.max_tokens_per_group,
        )
    except Exception as error:
        print(canonical(dict(version=VERSION, status='ERROR', training_eligible=False,
                             error_type=type(error).__name__)))
        return 1
    summary['store_root'] = str(Path(args.store_root) if args.store_root is not None else DEFAULT_STORE_ROOT)
    if args.preflight and not args.live:
        log_path = write_preflight_log(summary, args.store_root)
        summary['preflight_log'] = str(log_path)
        if args.report:
            write_report(summary, path=args.report)
    elif args.report:
        write_report(summary, path=args.report)
    print(canonical(summary))
    if summary.get('status') == 'BLOCKED':
        return 2
    if args.live and summary.get('status') != 'COMPLETED':
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("l2_gap_experiment")
