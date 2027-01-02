"""Layered-harness contrast on five fresh backend micro-tasks.

Each task uses independent, stateless L1 -> L2 -> L3 calls.  The default
demonstration model is the school Qwen3.8-27B provider configured through
``UNIVERSITY_API_KEY``, ``UNIVERSITY_BASE_URL`` and ``UNIVERSITY_MODEL``
(default model ``qwen3.8-27b``).  DeepSeek (``DEEPSEEK_*``) is used only for
failure repair/fallback.  Missing required configuration is an explicit BLOCKED
result, never guessed; provider credential and endpoint values are never
written to the report or emitted in summaries.

The contrast reports three measurements plus a persistent per-run token/cost
ledger and four-way failure-routing trace:
  * first-pass role-output SchemaError rate, overall and by layer;
  * valid UNKNOWN/gap upward triggers;
  * repair-wiring revalidation pass rate.
Every record is ``training_eligible=False``.  No frozen protocol is modified.
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
import uuid
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from . import layered_harness as layered
from .common.feedback import failure
from .common.schema import ROOT, SchemaError, canonical, digest, parse
from .common.storage import Store
from .repair_queue import RepairQueue
from .teacher_tools import public
from .trace_ledger import (
    FAILURE_BUSINESS_SEMANTIC,
    FAILURE_ENVIRONMENT_INFRASTRUCTURE,
    FAILURE_SCHEMA_FORMAT,
    FAILURE_UNKNOWN_INSUFFICIENT_INFO,
    ROUTE_ENVIRONMENT_REPORT_ONLY,
    ROUTE_REPAIR_BUSINESS,
    ROUTE_REPAIR_FORMAT,
    ROUTE_UPWARD_NO_REPAIR,
    TraceLedger,
    classify_failure,
)

VERSION = 'layered-contrast-0.2'
MAX_REAL_CALLS = 60
DEFAULT_TIMEOUT_SECONDS = 360
DEFAULT_MAX_OUTPUT_TOKENS = 4096
DEFAULT_DEMO_MODEL = 'qwen3.8-27b'
BASELINE_SCHEMA_ERRORS = 30
BASELINE_CALLS = 86
DEFAULT_REPORT_PATH = ROOT / 'reports' / 'data_factory' / 'LAYERED_CONTRAST_20261221.md'
DEFAULT_TRACE_CONFIG_PATH = ROOT / 'configs' / 'data_factory.json'
DEFAULT_TRACE_STORE = ROOT / 'reports' / 'data_factory' / 'runs' / 'layered-contrast-trace'

DEMO_ENV_NAMES = {
    'api_key': 'UNIVERSITY_API_KEY',
    'base_url': 'UNIVERSITY_BASE_URL',
    'model': 'UNIVERSITY_MODEL',
}
REPAIR_ENV_NAMES = {
    'api_key': 'DEEPSEEK_API_KEY',
    'base_url': 'DEEPSEEK_BASE_URL',
    'model': 'DEEPSEEK_MODEL',
}
ENV_NAMES = DEMO_ENV_NAMES
ROLE_IDS = ('L1', 'L2', 'L3')
SCHEMA_GATE_ERRORS = (SchemaError, layered.LayeredSchemaError, layered.LayeredAdaptationError)


class ContrastBlocked(RuntimeError):
    """Configuration or budget block; carries no provider values."""

    def __init__(self, reasons, *, stage='configuration'):
        self.reasons = list(reasons)
        self.stage = stage
        super().__init__('; '.join(self.reasons) or 'blocked')


class ProviderCallError(RuntimeError):
    """Non-repairable provider/transport failure (never a SchemaError)."""

    def __init__(self, message, *, status_code=None, kind=None):
        self.status_code = status_code
        self.kind = kind
        details = {}
        if status_code is not None:
            details['status_code'] = status_code
        if kind is not None:
            details['kind'] = kind
        if details:
            self.details = details
        super().__init__(message)


class CallCapReached(ContrastBlocked):
    """The explicit total real-call cap was reached."""

    def __init__(self):
        super().__init__(['real call cap reached'], stage='budget')


def _task_source(function, signature):
    return f'def {function}({signature}) -> int:\n    raise NotImplementedError\n'


def _symbols(function, *names):
    return [f'fn:{function}/sym:{name}' for name in names]


def _source_context(source):
    return '\n'.join(f'{number}: {line}' for number, line in enumerate(source.splitlines(), 1))


def _source_signature(source):
    first_line = source.splitlines()[0]
    return first_line[first_line.index('(') + 1:first_line.rindex(')')]


def _task_record(*, task_id, function, path, source, description, constraints,
                 primitives, output_type):
    snapshot = layered.L3PatchSnapshot({path: source})
    line_count = len(source.splitlines())
    return dict(
        id=task_id,
        function=function,
        path=path,
        source=source,
        task=description,
        constraints=list(constraints),
        primitives=list(primitives),
        symbols=_symbols(function, *layered.signature_parameters(_source_signature(source))),
        output_type=output_type,
        region=dict(start_line=1, end_line=line_count),
        base_hash=snapshot.base_hash,
    )


def contrast_tasks():
    """Return five new backend micro-tasks, independent of T1-T20 and C1."""
    return (
        _task_record(
            task_id='contrast:rate_limit_remaining',
            function='rate_limit_remaining',
            path='src/backend/rate_limit.py',
            source=_task_source('rate_limit_remaining', 'used: int, limit: int'),
            description=(
                '实现后端限流辅助函数 rate_limit_remaining(used: int, limit: int) -> int。'
                'used 与 limit 都是精确整数。若 used < limit，返回精确整数 limit - used；'
                '否则返回精确整数 0。不得修改输入，不得依赖外部状态或第三方库。'
            ),
            constraints=[
                '纯函数，不修改输入', '只使用精确整数与 Python 标准语法',
                '不使用第三方依赖或 I/O', '保持现有函数名、参数名与返回类型',
            ],
            primitives=['int.clamp_nonnegative'],
            output_type={'builtin': 'int'},
        ),
        _task_record(
            task_id='contrast:linear_backoff_seconds',
            function='linear_backoff_seconds',
            path='src/backend/backoff.py',
            source=_task_source('linear_backoff_seconds', 'attempt: int, base: int'),
            description=(
                '实现后端重试辅助函数 linear_backoff_seconds(attempt: int, base: int) -> int。'
                'attempt 与 base 都是非负精确整数。返回 base * (attempt + 1) 的精确整数结果。'
                '无副作用，不依赖外部状态或第三方库。'
            ),
            constraints=[
                '纯函数，不修改输入', 'attempt 与 base 非负且为精确整数',
                '不使用第三方依赖或 I/O', '保持现有函数名、参数名与返回类型',
            ],
            primitives=[],
            output_type={'builtin': 'int'},
        ),
        _task_record(
            task_id='contrast:nonempty_header_present',
            function='nonempty_header_present',
            path='src/backend/header_check.py',
            source=_task_source('nonempty_header_present', 'header_value: str'),
            description=(
                '实现后端请求头辅助函数 nonempty_header_present(header_value: str) -> int。'
                'header_value 是精确 Unicode 字符串。先去除首尾默认空白；若剩余文本非空，'
                '返回精确整数 1，否则返回精确整数 0。不修改输入，不依赖第三方库。'
            ),
            constraints=[
                '纯函数，不修改输入', '使用 Unicode 字符串语义',
                '只进行首尾默认空白裁剪与空值判断', '不记录或输出字符串内容',
            ],
            primitives=['str.strip', 'str.length'],
            output_type={'builtin': 'int'},
        ),
        _task_record(
            task_id='contrast:batch_failure_count',
            function='batch_failure_count',
            path='src/backend/batch_audit.py',
            source=_task_source('batch_failure_count', 'checks: list[int]'),
            description=(
                '实现后端批量检查辅助函数 batch_failure_count(checks: list[int]) -> int。'
                'checks 是只含精确整数 0 或 1 的列表。返回失败条目数，即值为 0 的条目数量，'
                '等价于 len(checks) - sum(checks) 的精确整数。空列表返回 0。不得修改输入。'
            ),
            constraints=[
                '纯函数，不修改输入', '列表元素仅为精确整数 0 或 1',
                '空列表返回 0', '不使用第三方依赖或 I/O',
            ],
            primitives=['list.int_count', 'list.int_sum'],
            output_type={'builtin': 'int'},
        ),
        _task_record(
            task_id='contrast:worker_capacity_excess',
            function='worker_capacity_excess',
            path='src/backend/worker_pool.py',
            source=_task_source('worker_capacity_excess', 'pending: int, workers: int, per_worker: int'),
            description=(
                '实现后端工作池辅助函数 worker_capacity_excess(pending: int, workers: int, per_worker: int) -> int。'
                '三个参数都是非负精确整数。总容量为 workers * per_worker；若 pending 大于总容量，'
                '返回精确整数 pending - workers * per_worker，否则返回精确整数 0。无副作用。'
            ),
            constraints=[
                '纯函数，不修改输入', '三个参数均为非负精确整数',
                '不改变工作池状态', '不使用第三方依赖或 I/O',
            ],
            primitives=['int.clamp_nonnegative'],
            output_type={'builtin': 'int'},
        ),
    )


def load_trace_defaults(config_path=None):
    """Load optional experiment defaults without failing on missing config.

    ``configs/data_factory.json`` supplies the default persistent trace Store
    path and the production demonstration model default.  An optional missing
    or malformed config silently falls back to the code defaults.
    """
    path = Path(config_path) if config_path is not None else DEFAULT_TRACE_CONFIG_PATH
    if not path.is_absolute():
        path = ROOT / path
    config = {}
    try:
        if path.is_file():
            parsed = parse(path.read_text(encoding='utf-8'))
            if isinstance(parsed, dict):
                config = parsed
    except (OSError, ValueError):
        config = {}
    store_value = config.get('trace_store')
    store_path = (Path(store_value) if isinstance(store_value, str) and store_value.strip()
                  else DEFAULT_TRACE_STORE)
    if not store_path.is_absolute():
        store_path = ROOT / store_path
    providers = config.get('providers') if isinstance(config.get('providers'), dict) else {}
    reasoning = providers.get('reasoning') if isinstance(providers.get('reasoning'), dict) else {}
    default_model = reasoning.get('default_model')
    if not isinstance(default_model, str) or not default_model.strip():
        default_model = DEFAULT_DEMO_MODEL
    return {'store_path': store_path, 'demo_model': default_model.strip()}


def _provider_env_status(env, env_names, *, require_model, default_model=None, label='demonstration'):
    missing = [name for key, name in (('api_key', env_names['api_key']),
                                      ('base_url', env_names['base_url']))
               if not str(env.get(name, '')).strip()]
    model_value = str(env.get(env_names['model'], '')).strip()
    if require_model and not model_value:
        missing.append(env_names['model'])
    if missing:
        return dict(
            status='BLOCKED', missing=missing, env_names=dict(env_names),
            reason='missing required ' + label + ' environment variables: ' + ', '.join(missing),
            model_source=None, default_model=default_model,
        )
    base_url = str(env[env_names['base_url']]).strip()
    parsed = urlsplit(base_url)
    if (parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password
            or parsed.query or parsed.fragment):
        return dict(
            status='BLOCKED', missing=[], env_names=dict(env_names),
            reason=env_names['base_url'] + ' must be an HTTPS base URL without credentials, query or fragment',
            model_source=None, default_model=default_model,
        )
    return dict(
        status='READY', missing=[], env_names=dict(env_names), reason=None,
        model_source=('env' if model_value else 'default'), default_model=default_model,
    )


def provider_env_status(environ=None, *, default_model=None):
    """Return demo + repair status using environment names only; never values."""
    env = os.environ if environ is None else environ
    demo_default = default_model or DEFAULT_DEMO_MODEL
    demo = _provider_env_status(env, DEMO_ENV_NAMES, require_model=False,
                                default_model=demo_default, label='demonstration')
    repair = _provider_env_status(env, REPAIR_ENV_NAMES, require_model=True,
                                  default_model=None, label='repair')
    return dict(
        status=demo['status'], missing=list(demo['missing']),
        env_names=dict(DEMO_ENV_NAMES), default_model=demo['default_model'],
        model_source=demo['model_source'], reason=demo['reason'],
        demonstration=demo, repair=repair,
        all_env_names=dict(demonstration=dict(DEMO_ENV_NAMES), repair=dict(REPAIR_ENV_NAMES)),
    )


def _resolved_provider_env(environ=None, *, kind='demonstration', default_model=None):
    env = os.environ if environ is None else environ
    if kind == 'repair':
        status = _provider_env_status(env, REPAIR_ENV_NAMES, require_model=True,
                                      default_model=None, label='repair')
        if status['status'] != 'READY':
            raise ContrastBlocked([status['reason']], stage='configuration')
        return {
            'provider': 'deepseek',
            'api_key': str(env[REPAIR_ENV_NAMES['api_key']]).strip(),
            'base_url': str(env[REPAIR_ENV_NAMES['base_url']]).strip().rstrip('/'),
            'model': str(env[REPAIR_ENV_NAMES['model']]).strip(),
        }
    demo_default = default_model or DEFAULT_DEMO_MODEL
    status = _provider_env_status(env, DEMO_ENV_NAMES, require_model=False,
                                  default_model=demo_default, label='demonstration')
    if status['status'] != 'READY':
        raise ContrastBlocked([status['reason']], stage='configuration')
    model = str(env.get(DEMO_ENV_NAMES['model'], '')).strip() or demo_default
    return {
        'provider': 'university',
        'api_key': str(env[DEMO_ENV_NAMES['api_key']]).strip(),
        'base_url': str(env[DEMO_ENV_NAMES['base_url']]).strip().rstrip('/'),
        'model': model,
    }


def _chat_completions_url(base_url):
    base = base_url.rstrip('/')
    return base if base.endswith('/chat/completions') else base + '/chat/completions'


class CallBudget:
    """Shared counter covering first-pass and repair real calls."""

    def __init__(self, limit=MAX_REAL_CALLS):
        if type(limit) is not int or not 1 <= limit <= MAX_REAL_CALLS:
            raise ValueError(f'call limit must be an integer between 1 and {MAX_REAL_CALLS}')
        self.limit = limit
        self.total = 0
        self.initial_by_role = {role: 0 for role in ROLE_IDS}
        self.repair_calls = 0

    def restore(self, counts):
        """Seed the budget from completed ledger calls before a resume."""
        if not isinstance(counts, dict):
            return
        initial = counts.get('initial_by_role') if isinstance(counts.get('initial_by_role'), dict) else {}
        for role in ROLE_IDS:
            value = initial.get(role, 0)
            if type(value) is int and value >= 0:
                self.initial_by_role[role] = value
        repair = counts.get('repair_calls', 0)
        if type(repair) is int and repair >= 0:
            self.repair_calls = repair
        total = counts.get('total')
        if type(total) is int and total >= 0:
            self.total = total
        else:
            self.total = sum(self.initial_by_role.values()) + self.repair_calls

    def consume(self, *, kind, role_id=None):
        if self.total >= self.limit:
            raise CallCapReached()
        if kind == 'initial' and role_id not in ROLE_IDS:
            raise ValueError('initial role call requires a valid role ID')
        self.total += 1
        if kind == 'initial':
            self.initial_by_role[role_id] += 1
        elif kind == 'repair':
            self.repair_calls += 1
        else:
            raise ValueError('unknown call kind')

    def remaining(self):
        return max(0, self.limit - self.total)

    def snapshot(self):
        return dict(limit=self.limit, total=self.total, initial_calls=sum(self.initial_by_role.values()),
                    initial_by_role=dict(self.initial_by_role), repair_calls=self.repair_calls)


class UniversityRoleProducer:
    """Stateless OpenAI-compatible producer for one layered role request.

    The demonstration provider defaults to the school ``UNIVERSITY_*``
    channel (default model ``qwen3.8-27b``).  A repair producer can be
    instantiated with ``provider_name='deepseek'`` and uses ``DEEPSEEK_*`` only
    for failure repair/fallback.  Credentials and endpoint values stay in
    memory and never appear in responses, summaries, reports or Store payloads.
    """

    name = 'layered-contrast-university-producer'

    def __init__(self, *, environ=None, transport=None, max_calls=MAX_REAL_CALLS,
                 budget=None, timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                 max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
                 provider_name='university', default_model=None, optional=False):
        self.provider = provider_name
        env = os.environ if environ is None else environ
        if provider_name == 'deepseek':
            status = _provider_env_status(env, REPAIR_ENV_NAMES, require_model=True,
                                          default_model=None, label='repair')
            resolved = None
            if status['status'] == 'READY':
                try:
                    resolved = _resolved_provider_env(env, kind='repair')
                except ContrastBlocked:
                    resolved = None
        else:
            demo_default = default_model or DEFAULT_DEMO_MODEL
            status = _provider_env_status(env, DEMO_ENV_NAMES, require_model=False,
                                          default_model=demo_default, label='demonstration')
            resolved = None
            if status['status'] == 'READY':
                try:
                    resolved = _resolved_provider_env(env, kind='demonstration',
                                                       default_model=demo_default)
                except ContrastBlocked:
                    resolved = None
        self.env_status = status
        self.configured = resolved is not None
        if not self.configured and not optional:
            raise ContrastBlocked([status['reason']], stage='configuration')
        if resolved is None:
            self._api_key = None
            self._endpoint = None
            self._model = None
            self.model = 'UNKNOWN'
        else:
            self._api_key = resolved['api_key']
            self._endpoint = _chat_completions_url(resolved['base_url'])
            self._model = resolved['model']
            self.model = resolved['model']
        self._transport = transport
        self._timeout = timeout_seconds
        self._max_output_tokens = max_output_tokens
        self.budget = budget if budget is not None else CallBudget(max_calls)
        self.mode = 'real' if transport is None else 'synthetic-fixture'
        self.calls_by_kind = Counter()

    def _post_result(self, *, system, visible, role_id, kind):
        if not self.configured:
            raise ProviderCallError('provider is not configured')
        self.budget.consume(kind=kind, role_id=role_id)
        self.calls_by_kind[kind] += 1
        body = {
            'model': self._model,
            'messages': [
                {'role': 'system', 'content': system},
                {'role': 'user', 'content': canonical(visible)},
            ],
            'temperature': 0,
            'stream': False,
            'response_format': {'type': 'json_object'},
            'max_tokens': self._max_output_tokens,
        }
        headers = {'Authorization': 'Bearer ' + self._api_key, 'Content-Type': 'application/json'}
        try:
            with httpx.Client(transport=self._transport, timeout=self._timeout,
                              follow_redirects=False, trust_env=False) as client:
                response = client.post(self._endpoint, json=body, headers=headers)
        except httpx.HTTPError:
            raise ProviderCallError('provider transport failed', kind='transport') from None
        if response.status_code != 200:
            code = response.status_code
            kind = ('rate_limit' if code == 429 else
                    'payment_required' if code == 402 else 'http_status')
            raise ProviderCallError('provider HTTP ' + str(code),
                                    status_code=code, kind=kind)
        try:
            payload = response.json()
            content = payload['choices'][0]['message']['content']
        except (ValueError, KeyError, IndexError, TypeError):
            raise ProviderCallError('provider response missing message content',
                                    kind='malformed_response') from None
        if not isinstance(content, str) or not content.strip():
            raise ProviderCallError('provider response content is empty',
                                    kind='empty_response')
        usage = payload.get('usage') if isinstance(payload, dict) else None
        return {
            'content': content,
            'usage': usage,
            'transport': 'http' if self._transport is None else 'http_fixture',
            'model': self._model,
        }

    def _post(self, *, system, visible, role_id, kind):
        """Backwards-compatible content-only helper used by fixture tests."""
        return self._post_result(system=system, visible=visible,
                                 role_id=role_id, kind=kind)['content']

    def propose(self, request):
        role_id = request['role']['id']
        schema_text = canonical(request['response_schema'])
        system = (
            request['system_prompt'].rstrip()
            + '\n\n只返回一个合法的 JSON 对象，不得输出 Markdown、解释、前后缀或额外文本。'
              ' 必须严格满足以下 response_schema：\n' + schema_text
        )
        visible = {
            'version': request['version'],
            'call_kind': 'initial',
            'role': request['role'],
            'projection': copy.deepcopy(request['projection']),
            'session_policy': copy.deepcopy(request['session_policy']),
            'output_instruction': 'Return exactly one JSON object matching response_schema. Do not add prose.',
        }
        result = self._post_result(system=system, visible=visible, role_id=role_id, kind='initial')
        payload = {'data': result['content'], 'transport': result['transport'],
                   'usage': result['usage']}
        for key in ('model', 'model_version', 'model_version_source', 'sampling', 'request',
                    'candidates'):
            if key in result and (key != 'candidates' or result[key] is not None):
                payload[key] = result[key]
        return payload

    def repair(self, *, role_id, response_schema, packet):
        template = layered.load_role_template(role_id)
        schema_text = canonical(response_schema)
        system = (
            template.rstrip()
            + '\n\n这是一次单次修复：上一次输出未通过 response_schema 或结构校验。'
              ' 请只返回修正后的一个合法 JSON 对象，严格满足以下 response_schema；'
              ' 保留仍然正确的语义，仅修复被指出的结构问题，不得输出解释或 Markdown：\n' + schema_text
        )
        visible = {
            'call_kind': 'repair',
            'role': role_id,
            'projection': copy.deepcopy((packet.get('visible') or {}).get('projection')),
            'response_schema': copy.deepcopy(response_schema),
            'failure': copy.deepcopy(packet.get('failure')),
            'last_failed_candidate': copy.deepcopy(packet.get('last_failed_candidate')),
            'repair_instruction': 'Return one corrected JSON object matching response_schema only.',
        }
        result = self._post_result(system=system, visible=visible, role_id=role_id, kind='repair')
        payload = {'data': result['content'], 'transport': result['transport'],
                   'usage': result['usage']}
        for key in ('model', 'model_version', 'model_version_source', 'sampling', 'request'):
            if key in result:
                payload[key] = result[key]
        if 'request' not in payload:
            payload['request'] = {'system': system, 'visible': copy.deepcopy(visible),
                                  'response_schema': copy.deepcopy(response_schema)}
        return payload


class DeepSeekRepairProducer(UniversityRoleProducer):
    """DeepSeek repair/fallback producer; never used for first-pass demo calls."""

    name = 'layered-contrast-deepseek-repair-producer'

    def __init__(self, *, environ=None, transport=None, max_calls=MAX_REAL_CALLS,
                 budget=None, timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                 max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS, optional=True):
        super().__init__(environ=environ, transport=transport, max_calls=max_calls,
                         budget=budget, timeout_seconds=timeout_seconds,
                         max_output_tokens=max_output_tokens,
                         provider_name='deepseek', optional=optional)


def _safe_failure(error, stage):
    detail = failure(error, stage, 'PROTOCOL_ERROR')
    try:
        public(detail)
    except (ValueError, TypeError):
        return dict(stage=stage, category='PROTOCOL_ERROR', error_type=type(error).__name__,
                    reason='sensitive or unreadable diagnostic withheld')
    return detail


class RoleRepairAdapter:
    """One-shot role-aware repair adapter used through ``RepairBridge``.

    First-pass demonstration calls use the school provider; this adapter uses
    the separately configured DeepSeek repair/fallback producer when present.
    Revalidation always calls the caller's original validator; only a passing
    output is returned as VERIFIED.  The raw candidate is never training-eligible.
    """

    name = 'layered-contrast-role-repair-v0.2'

    def __init__(self, store, producer, *, repair_producer=None, allow_synthetic=False,
                 ledger=None):
        self.store = store
        self.producer = producer
        self.repair_producer = repair_producer if repair_producer is not None else producer
        self.allow_synthetic = allow_synthetic
        self.queue = RepairQueue(store)
        self.ledger = ledger if ledger is not None else TraceLedger(store)
        self.repair_attempts = 0
        self.repair_verified = 0
        self.repair_blocked = 0
        self.replayed_repairs = 0

    def status(self):
        budget = getattr(self.repair_producer, 'budget',
                         getattr(self.producer, 'budget', None))
        remaining = budget.remaining() if budget is not None else 0
        reasons = []
        env_status = getattr(self.repair_producer, 'env_status', None)
        if getattr(self.repair_producer, 'configured', True) is not True:
            if isinstance(env_status, dict):
                missing = env_status.get('missing') or []
                detail = ', '.join(missing) if missing else str(env_status.get('reason') or 'configuration blocked')
                reasons.append('repair provider unavailable: ' + detail)
            else:
                reasons.append('repair provider unavailable')
        if remaining <= 0:
            reasons.append('real call cap reached')
        ready = not reasons
        return dict(
            status='READY' if ready else 'BLOCKED', reasons=reasons,
            enabled=True, network_enabled=True, paid_provider_enabled=True,
            remaining_calls=remaining,
            repair_provider=getattr(self.repair_producer, 'provider', 'unknown'),
            repair_env_names=(dict(env_status.get('env_names') or {})
                              if isinstance(env_status, dict) else {}),
            training_eligible=False,
        )

    def block_item(self, item_id, *, operation_id, reason):
        self.repair_blocked += 1
        self.queue.add_repair_event(
            item_id, 'BLOCKED', operation_id='blocked:' + operation_id,
            payload=dict(status='BLOCKED', reason=str(reason), operation_id=operation_id,
                         training_eligible=False),
        )
        return dict(status='BLOCKED', verified=False, item_id=item_id,
                    operation_id=operation_id, reason=str(reason), training_eligible=False)

    def _record_result(self, item, *, operation_id, status, verified, role_id,
                       transport, adaptation=None, failure_detail=None,
                       input_ref=None, raw_ref=None, call_meta=None):
        result = dict(
            kind='layered-contrast-repair-result', version=VERSION,
            item_id=item['item_id'], operation_id=operation_id, role=role_id,
            status=status, verified=bool(verified), transport=transport,
            adaptation=copy.deepcopy(adaptation), failure=failure_detail,
            call_kind='repair', training_eligible=False,
        )
        if input_ref is not None:
            result['input_ref'] = input_ref
        if raw_ref is not None:
            result['raw_ref'] = raw_ref
        for key in ('provider', 'model', 'model_version', 'model_version_source'):
            if isinstance(call_meta, dict) and call_meta.get(key) is not None:
                result[key] = call_meta[key]
        if isinstance(call_meta, dict) and call_meta.get('sampling') is not None:
            result['sampling'] = copy.deepcopy(call_meta['sampling'])
        public(result)
        record_id = 'layered-contrast-repair:' + digest([item['item_id'], operation_id]) + ':result'
        self.store.append('raw', record_id, result)
        self.queue.add_repair_event(
            item['item_id'], 'REPAIR_RESULT', operation_id='result:' + operation_id,
            payload=dict(status=status, verified=bool(verified), operation_id=operation_id,
                         transport=transport, training_eligible=False),
        )
        return result

    def _cached_outcome(self, cached):
        result_ref = cached.get('result_ref') if isinstance(cached, dict) else None
        if not result_ref:
            return None
        try:
            outcome = self.store.read(result_ref)
        except (OSError, ValueError, TypeError):
            return None
        return copy.deepcopy(outcome) if isinstance(outcome, dict) else None

    def _replay_counters(self, outcome):
        status = outcome.get('status')
        if status in {'VERIFIED', 'REJECTED', 'PROVIDER_ERROR'}:
            self.repair_attempts += 1
        if outcome.get('verified') is True:
            self.repair_verified += 1
        if status == 'BLOCKED':
            self.repair_blocked += 1

    def replay_cached(self, ledger_context):
        """Return a persisted repair outcome without consuming call budget."""
        if not ledger_context or self.ledger is None:
            return None
        needed = ('run_id', 'task_id', 'layer', 'attempt')
        if not all(ledger_context.get(key) not in (None, '') for key in needed):
            return None
        key = self.ledger.idempotency_key(
            ledger_context['run_id'], ledger_context['task_id'],
            ledger_context['layer'], ledger_context['attempt'], 'repair',
        )
        cached = self.ledger.get(key)
        if not cached or not cached.get('completed'):
            return None
        outcome = self._cached_outcome(cached)
        if outcome is None:
            return None
        self._replay_counters(outcome)
        self.replayed_repairs += 1
        return copy.deepcopy(outcome)

    def _repair_input(self, *, role_id, item_id, operation_id, template, schema, packet,
                      raw_result):
        """Persist the exact repair input (or a digest-only fallback) without secrets."""
        meta = raw_result if isinstance(raw_result, dict) else {}
        request = meta.get('request') if isinstance(meta.get('request'), dict) else {}
        visible = (copy.deepcopy(request.get('visible'))
                   if request.get('visible') is not None
                   else copy.deepcopy(packet.get('visible') or {}))
        system_text = request.get('system') if isinstance(request.get('system'), str) else template
        payload = dict(
            kind='repair-call-input', version=VERSION, role=role_id,
            item_id=item_id, operation_id=operation_id,
            system_prompt=system_text,
            system_prompt_digest=digest(system_text or ''),
            visible=visible,
            response_schema=copy.deepcopy(schema),
            failure=copy.deepcopy(packet.get('failure')),
            last_failed_candidate=copy.deepcopy(packet.get('last_failed_candidate')),
            training_eligible=False,
        )
        try:
            public(payload)
            return self.store.artifact(payload), payload
        except (ValueError, TypeError):
            safe_payload = copy.deepcopy(payload)
            safe_payload.pop('system_prompt', None)
            safe_payload['system_prompt_withheld'] = 'sensitive prompt: digest only'
            public(safe_payload)
            return self.store.artifact(safe_payload), safe_payload

    def _repair_call_metadata(self, raw_result, *, provider_name, model_name):
        meta = raw_result if isinstance(raw_result, dict) else {}
        descriptor = getattr(self.repair_producer, 'sampling_descriptor', None)
        sampling = meta.get('sampling')
        if sampling is None and callable(descriptor):
            try:
                sampling = descriptor()
            except Exception:
                sampling = None
        model_version = meta.get('model_version')
        source = meta.get('model_version_source')
        if model_version is None:
            model_version = getattr(self.repair_producer, 'model', None) or model_name
            source = 'configured'
        return dict(
            provider=meta.get('provider') or provider_name,
            model=model_name,
            model_version=model_version,
            model_version_source=source,
            sampling=copy.deepcopy(sampling),
        )

    def stage(self, item_id, *, operation_id, operator_enabled=False, execution_ready=False,
              response_schema=None, validate=None, validate_label=None, ledger_context=None):
        if not operator_enabled or not execution_ready or not callable(validate):
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='repair prerequisites missing')
        item = self.queue.item(item_id)
        if item.get('mode') != 'real' and not self.allow_synthetic:
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='only real-mode schema failures are repairable')
        cached_replay = self.replay_cached(ledger_context)
        if cached_replay is not None:
            return cached_replay
        budget = getattr(self.repair_producer, 'budget',
                         getattr(self.producer, 'budget', None))
        if budget is not None and budget.remaining() <= 0:
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='real call cap reached')
        if getattr(self.repair_producer, 'configured', True) is not True:
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='repair provider is not configured')
        packet = self.queue.public_packet(item_id)
        visible = packet.get('visible') or {}
        role_id = visible.get('role')
        if role_id not in ROLE_IDS:
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='repair packet lacks a layered role')
        schema = response_schema if isinstance(response_schema, dict) else visible.get('response_schema')
        if not isinstance(schema, dict):
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='repair packet lacks response schema')
        transport = 'http' if getattr(self.repair_producer, '_transport', None) is None else 'http_fixture'
        provider_name = getattr(self.repair_producer, 'provider', 'deepseek')
        model_name = getattr(self.repair_producer, 'model', 'UNKNOWN')
        try:
            template = layered.load_role_template(role_id)
        except Exception:
            template = ''
        prompt_material = template + '\n' + canonical(dict(
            role=role_id, response_schema=schema, repair_packet=packet,
        ))
        template_digest = digest(template or '')
        schema_digest = digest(schema)

        def _persist_repair_input(result_obj):
            try:
                ref, payload = self._repair_input(
                    role_id=role_id, item_id=item_id, operation_id=operation_id,
                    template=template, schema=schema, packet=packet,
                    raw_result=result_obj)
                return ref, digest(payload)
            except Exception:
                return None, None

        def _raw_artifact_ref(value):
            if value is None:
                return None
            try:
                public(value)
                return self.store.artifact(value)
            except (ValueError, TypeError):
                return None

        ledger_active = False
        ledger_key = None
        if ledger_context and self.ledger:
            needed = ('run_id', 'task_id', 'layer', 'attempt')
            if all(ledger_context.get(key) not in (None, '') for key in needed):
                ledger_active = True
                ledger_key = self.ledger.idempotency_key(
                    ledger_context['run_id'], ledger_context['task_id'],
                    ledger_context['layer'], ledger_context['attempt'], 'repair',
                )
                cached = self.ledger.get(ledger_key)
                if cached and cached.get('completed'):
                    outcome = self._cached_outcome(cached)
                    if outcome is None:
                        return self.block_item(item_id, operation_id=operation_id,
                                               reason='cached repair outcome artifact missing')
                    self._replay_counters(outcome)
                    self.replayed_repairs += 1
                    return outcome
                if cached and not cached.get('completed'):
                    return self.block_item(item_id, operation_id=operation_id,
                                           reason='trace repair call is in flight; refusing duplicate call')
                claimed = self.ledger.claim(
                    run_id=ledger_context['run_id'], task_id=ledger_context['task_id'],
                    layer=ledger_context['layer'], attempt=ledger_context['attempt'],
                    call_kind='repair', provider=provider_name, model=model_name,
                    transport=transport,
                )
                if claimed['state'] == 'completed':
                    outcome = self._cached_outcome(claimed['call'])
                    if outcome is not None:
                        self._replay_counters(outcome)
                        self.replayed_repairs += 1
                        return outcome
                elif claimed['state'] == 'in_flight':
                    return self.block_item(item_id, operation_id=operation_id,
                                           reason='trace repair call is in flight; refusing duplicate call')

        self.queue.add_repair_event(
            item_id, 'REPAIR_ATTEMPT', operation_id='attempt:' + operation_id,
            payload=dict(status='ATTEMPTED', operation_id=operation_id, role=role_id,
                         transport=transport, call_kind='repair', training_eligible=False),
        )
        try:
            raw_result = self.repair_producer.repair(role_id=role_id, response_schema=schema, packet=packet)
        except ProviderCallError as error:
            self.repair_attempts += 1
            detail = _safe_failure(error, 'layered_contrast.repair')
            outcome = dict(status='PROVIDER_ERROR', verified=False, item_id=item_id,
                           operation_id=operation_id, error_type=type(error).__name__,
                           transport=transport, training_eligible=False)
            self._record_result(item, operation_id=operation_id, status='PROVIDER_ERROR',
                                verified=False, role_id=role_id, transport=transport,
                                failure_detail=detail)
            if ledger_active:
                try:
                    call_meta = self._repair_call_metadata(
                        None, provider_name=provider_name, model_name=model_name)
                    input_ref, input_digest = _persist_repair_input(None)
                    self.ledger.finish(
                        ledger_key, status='PROVIDER_ERROR', completed=True,
                        provider=call_meta.get('provider') or provider_name,
                        model=call_meta.get('model') or model_name, usage=None,
                        prompt_text=prompt_material, completion_text='',
                        transport=transport, result=copy.deepcopy(outcome), error=error,
                        sampling=call_meta.get('sampling'),
                        model_version=call_meta.get('model_version'),
                        model_version_source=call_meta.get('model_version_source'),
                        input_ref=input_ref, input_digest=input_digest,
                        template_digest=template_digest, schema_digest=schema_digest,
                    )
                except Exception:
                    pass
            return outcome
        except Exception as error:
            self.repair_attempts += 1
            detail = _safe_failure(error, 'layered_contrast.repair')
            outcome = dict(status='PROVIDER_ERROR', verified=False, item_id=item_id,
                           operation_id=operation_id, error_type=type(error).__name__,
                           transport=transport, training_eligible=False)
            self._record_result(item, operation_id=operation_id, status='PROVIDER_ERROR',
                                verified=False, role_id=role_id, transport=transport,
                                failure_detail=detail)
            if ledger_active:
                try:
                    call_meta = self._repair_call_metadata(
                        None, provider_name=provider_name, model_name=model_name)
                    input_ref, input_digest = _persist_repair_input(None)
                    self.ledger.finish(
                        ledger_key, status='PROVIDER_ERROR', completed=True,
                        provider=call_meta.get('provider') or provider_name,
                        model=call_meta.get('model') or model_name, usage=None,
                        prompt_text=prompt_material, completion_text='',
                        transport=transport, result=copy.deepcopy(outcome), error=error,
                        sampling=call_meta.get('sampling'),
                        model_version=call_meta.get('model_version'),
                        model_version_source=call_meta.get('model_version_source'),
                        input_ref=input_ref, input_digest=input_digest,
                        template_digest=template_digest, schema_digest=schema_digest,
                    )
                except Exception:
                    pass
            return outcome

        if isinstance(raw_result, dict) and 'data' in raw_result:
            raw = raw_result.get('data')
            usage = raw_result.get('usage')
            actual_transport = raw_result.get('transport') or transport
        else:
            raw = raw_result
            usage = None
            actual_transport = transport
        call_meta = self._repair_call_metadata(
            raw_result, provider_name=provider_name, model_name=model_name)
        input_ref, input_digest = _persist_repair_input(raw_result)
        raw_output_ref = _raw_artifact_ref(raw)
        self.repair_attempts += 1
        completion_material = raw if isinstance(raw, str) else canonical(raw)
        try:
            adapted = layered.adapt_role_output(raw)
            value = adapted['value']
            public(value)
            validated = validate(value)
            if validated is False or (isinstance(validated, dict) and validated.get('verified') is False):
                raise ValueError('original validator rejected repair output')
            if isinstance(validated, dict):
                value = validated
        except Exception as error:
            detail = _safe_failure(error, 'layered_contrast.repair')
            outcome = dict(status='REJECTED', verified=False, item_id=item_id,
                           operation_id=operation_id, error_type=type(error).__name__,
                           transport=actual_transport, input_ref=input_ref,
                           raw_ref=raw_output_ref, training_eligible=False)
            for key in ('provider', 'model', 'model_version', 'model_version_source'):
                if call_meta.get(key) is not None:
                    outcome[key] = call_meta[key]
            self._record_result(item, operation_id=operation_id, status='REJECTED',
                                verified=False, role_id=role_id, transport=actual_transport,
                                failure_detail=detail, input_ref=input_ref,
                                raw_ref=raw_output_ref, call_meta=call_meta)
            if ledger_active:
                try:
                    self.ledger.finish(
                        ledger_key, status='REJECTED', completed=True,
                        provider=call_meta.get('provider') or provider_name,
                        model=call_meta.get('model') or model_name, usage=usage,
                        prompt_text=prompt_material, completion_text=completion_material,
                        transport=actual_transport,
                        raw=raw if isinstance(raw, (str, dict, list, int, float, bool, type(None))) else None,
                        result=copy.deepcopy(outcome), error=error,
                        sampling=call_meta.get('sampling'),
                        model_version=call_meta.get('model_version'),
                        model_version_source=call_meta.get('model_version_source'),
                        input_ref=input_ref, input_digest=input_digest,
                        template_digest=template_digest, schema_digest=schema_digest,
                    )
                except Exception:
                    pass
            return outcome
        self.repair_verified += 1
        outcome = dict(status='VERIFIED', verified=True, item_id=item_id,
                       operation_id=operation_id, output=copy.deepcopy(value),
                       adaptation=copy.deepcopy(adapted['report']),
                       transport=actual_transport, input_ref=input_ref,
                       raw_ref=raw_output_ref, training_eligible=False)
        for key in ('provider', 'model', 'model_version', 'model_version_source'):
            if call_meta.get(key) is not None:
                outcome[key] = call_meta[key]
        self._record_result(item, operation_id=operation_id, status='VERIFIED',
                            verified=True, role_id=role_id, transport=actual_transport,
                            adaptation=adapted['report'], input_ref=input_ref,
                            raw_ref=raw_output_ref, call_meta=call_meta)
        if ledger_active:
            try:
                self.ledger.finish(
                    ledger_key, status='VERIFIED', completed=True,
                    provider=call_meta.get('provider') or provider_name,
                    model=call_meta.get('model') or model_name, usage=usage,
                    prompt_text=prompt_material, completion_text=completion_material,
                    transport=actual_transport,
                    raw=raw if isinstance(raw, (str, dict, list, int, float, bool, type(None))) else None,
                    result=copy.deepcopy(outcome), outcome='VALID',
                    sampling=call_meta.get('sampling'),
                    model_version=call_meta.get('model_version'),
                    model_version_source=call_meta.get('model_version_source'),
                    input_ref=input_ref, input_digest=input_digest,
                    template_digest=template_digest, schema_digest=schema_digest,
                )
            except Exception:
                pass
        return outcome


def _l2_projection(task):
    local_hint = (
        '仅处理当前节点；外部符号必须来自已声明的 BCS 或任务签名证据。'
        ' L2 可在行为计划内部为中间结果创建局部逻辑 ID，不要求 L1 预猜每个临时变量；'
        '严格 BIR 分支仍只引用 BCS 外部符号；L3 按契约决定代码内部局部变量。'
        ' 优先选择合法且最简单的 BIR 或已列 Primitive 方案；信息不足时返回 l2_need_context。'
    )
    return dict(
        node_id=task['id'],
        task=task['task'] + ' ' + local_hint,
        constraints=task['constraints'],
        bcs=dict(function=task['function'], symbols=task['symbols']),
        primitives=task['primitives'],
        symbol_scope=layered.external_symbol_scope(task['symbols'], evidence='task_signature'),
    )


def _l3_projection(task):
    source_lines = _source_context(task['source'])
    task_text = (
        f'在 {task["path"]} 中为 {task["function"]} 提出一个有界局部 patch 或 FIM 替换。'
        ' 当前文件内容与行号如下：\n'
        + source_lines
        + '\n只替换 region 范围内的文本，path 必须逐字一致；若 projection 提供 base_hash 必须原样返回。'
          ' 若无法形成合法编辑，返回 l3_need_context。'
    )
    return dict(
        node_id=task['id'],
        task=task_text,
        constraints=task['constraints'],
        path=task['path'],
        region=dict(task['region']),
        base_hash=task['base_hash'],
    )


def _record_for(runtime, invocation_id):
    for row in reversed(runtime.trajectory.records):
        if row.get('kind') == 'layered-role-trajectory' and row.get('invocation_id') == invocation_id:
            return row
    return None


def _invoke_role(runtime, stats, role_id, projection, *, trajectory_id, invocation_id,
                 run_id=None, task_id=None, attempt=1):
    try:
        message = runtime.invoke(role_id, projection, trajectory_id=trajectory_id,
                                 invocation_id=invocation_id, run_id=run_id,
                                 task_id=task_id, attempt=attempt)
    except Exception as error:
        record = _record_for(runtime, invocation_id) or {}
        repair = record.get('repair') or {}
        if repair or isinstance(error, SCHEMA_GATE_ERRORS):
            stats['schema_errors'][role_id] += 1
        return None, error, repair
    record = _record_for(runtime, invocation_id) or {}
    repair = record.get('repair') or {}
    if repair:
        stats['schema_errors'][role_id] += 1
    return message, None, repair


def _l1_has_blocking_holes(content):
    return any(row.get('blocking') is True for row in content.get('holes', []))


def _route_gap(runtime, message, *, trajectory_id):
    try:
        runtime.route_upward(message, trajectory_id=trajectory_id)
        return True, None
    except Exception as error:
        return False, type(error).__name__


def _task_terminal(task_id, state, detail, *, reached_layer=None, repair_status=None,
                   failure_category=None, failure_route=None):
    row = dict(id=task_id, state=state, detail=detail, reached_layer=reached_layer,
               repair_status=repair_status, training_eligible=False)
    if failure_category is not None:
        row['failure_category'] = failure_category
    if failure_route is not None:
        row['failure_route'] = failure_route
    return row


def _error_terminal(task_id, layer, error, repair):
    if isinstance(error, CallCapReached):
        return _task_terminal(task_id, 'BLOCKED', f'{layer} 前达到真实调用上限',
                              reached_layer=layer, repair_status=repair.get('status'))
    if repair or isinstance(error, SCHEMA_GATE_ERRORS):
        return _task_terminal(
            task_id, 'SCHEMA_REJECTED',
            f'{layer} SchemaError；修复复验未通过' + _repair_suffix(repair),
            reached_layer=layer, repair_status=repair.get('status'),
            failure_category=FAILURE_SCHEMA_FORMAT,
            failure_route=ROUTE_REPAIR_FORMAT,
        )
    decision = classify_failure(error)
    if decision['category'] == FAILURE_ENVIRONMENT_INFRASTRUCTURE:
        return _task_terminal(
            task_id, 'ENVIRONMENT_ERROR',
            f'{layer} 环境/基础设施错误（不调用模型修复）：' + type(error).__name__,
            reached_layer=layer, repair_status=repair.get('status'),
            failure_category=decision['category'], failure_route=decision['route'],
        )
    return _task_terminal(task_id, 'REPAIR_FAILED',
                          f'{layer} 非预期失败：' + type(error).__name__,
                          reached_layer=layer, repair_status=repair.get('status'),
                          failure_category=decision['category'], failure_route=decision['route'])


def _run_task(runtime, task, stats, *, run_id):
    trajectory_id = f'{run_id}:contrast:{task["id"]}'
    l1_projection = dict(
        node_id=task['id'], task=task['task'], constraints=task['constraints'],
        context=task['source'],
    )
    l1_message, l1_error, l1_repair = _invoke_role(
        runtime, stats, 'L1', l1_projection,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L1',
        run_id=run_id, task_id=task['id'], attempt=1,
    )
    if l1_error is not None:
        return _error_terminal(task['id'], 'L1', l1_error, l1_repair)
    l1_content = l1_message['content']
    if _l1_has_blocking_holes(l1_content):
        stats['unknown_triggers'] += 1
        stats['unknown_by_layer']['L1'] += 1
        routed, route_error = _route_gap(runtime, l1_message, trajectory_id=trajectory_id)
        if not routed:
            return _task_terminal(task['id'], 'UPWARD_ROUTE_ERROR',
                                  'L1 blocking hole 正确识别，但上行记录失败：' + str(route_error),
                                  reached_layer='L1', repair_status=l1_repair.get('status'),
                                  failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                                  failure_route=ROUTE_UPWARD_NO_REPAIR)
        return _task_terminal(task['id'], 'UPWARD_GAP', 'L1 正确上行（blocking hole；未进入 L2）',
                              reached_layer='L1', repair_status=l1_repair.get('status'),
                              failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                              failure_route=ROUTE_UPWARD_NO_REPAIR)

    l2_projection = runtime.handoff(
        l1_message, 'L2', local_projection=_l2_projection(task), trajectory_id=trajectory_id,
    )
    l2_message, l2_error, l2_repair = _invoke_role(
        runtime, stats, 'L2', l2_projection,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L2',
        run_id=run_id, task_id=task['id'], attempt=1,
    )
    if l2_error is not None:
        return _error_terminal(task['id'], 'L2', l2_error, l2_repair)
    l2_content = l2_message['content']
    if layered.is_gap_output('L2', l2_content):
        stats['unknown_triggers'] += 1
        stats['unknown_by_layer']['L2'] += 1
        routed, route_error = _route_gap(runtime, l2_message, trajectory_id=trajectory_id)
        if not routed:
            return _task_terminal(task['id'], 'UPWARD_ROUTE_ERROR',
                                  'L2 UNKNOWN 正确识别，但上行记录失败：' + str(route_error),
                                  reached_layer='L2', repair_status=l2_repair.get('status'),
                                  failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                                  failure_route=ROUTE_UPWARD_NO_REPAIR)
        return _task_terminal(task['id'], 'UPWARD_GAP',
                              f'L2 正确上行（{l2_content.get("status", "UNKNOWN")}；未进入 L3）',
                              reached_layer='L2', repair_status=l2_repair.get('status'),
                              failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                              failure_route=ROUTE_UPWARD_NO_REPAIR)

    l3_projection = runtime.handoff(
        l2_message, 'L3', local_projection=_l3_projection(task), trajectory_id=trajectory_id,
    )
    l3_message, l3_error, l3_repair = _invoke_role(
        runtime, stats, 'L3', l3_projection,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3',
        run_id=run_id, task_id=task['id'], attempt=1,
    )
    if l3_error is not None:
        return _error_terminal(task['id'], 'L3', l3_error, l3_repair)
    l3_content = l3_message['content']
    if layered.is_gap_output('L3', l3_content):
        stats['unknown_triggers'] += 1
        stats['unknown_by_layer']['L3'] += 1
        routed, route_error = _route_gap(runtime, l3_message, trajectory_id=trajectory_id)
        if not routed:
            return _task_terminal(task['id'], 'UPWARD_ROUTE_ERROR',
                                  'L3 UNKNOWN 正确识别，但上行记录失败：' + str(route_error),
                                  reached_layer='L3', repair_status=l3_repair.get('status'),
                                  failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                                  failure_route=ROUTE_UPWARD_NO_REPAIR)
        return _task_terminal(task['id'], 'UPWARD_GAP',
                              f'L3 正确上行（{l3_content.get("status", "UNKNOWN")}）',
                              reached_layer='L3', repair_status=l3_repair.get('status'),
                              failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                              failure_route=ROUTE_UPWARD_NO_REPAIR)
    return _task_terminal(task['id'], 'COMPLETED',
                          'L1→L2→L3 均通过结构与 schema 校验（未做业务执行验证）',
                          reached_layer='L3')


def _repair_suffix(repair):
    status = repair.get('status')
    return f'（修复状态：{status}）' if status else '（修复状态未记录）'


def _ratio(numerator, denominator):
    return (numerator / denominator) if denominator else None


def _metrics(producer, adapter, stats):
    budget = producer.budget
    calls = sum(budget.initial_by_role.values())
    schema_total = sum(stats['schema_errors'].values())
    by_layer = {}
    for role in ROLE_IDS:
        count = budget.initial_by_role[role]
        errors = stats['schema_errors'][role]
        by_layer[role] = dict(schema_errors=errors, calls=count, rate=_ratio(errors, count))
    return dict(
        schema_errors=dict(count=schema_total, calls=calls,
                           rate=_ratio(schema_total, calls), by_layer=by_layer),
        unknown_triggers=stats['unknown_triggers'],
        repair_revalidation=dict(passed=adapter.repair_verified,
                                 attempted=adapter.repair_attempts,
                                 rate=_ratio(adapter.repair_verified, adapter.repair_attempts)),
        call_budget=budget.snapshot(),
    )


def _run_contrast(store, *, environ, transport, max_calls, allow_synthetic_repair,
                  run_id, config_path=None):
    defaults = load_trace_defaults(config_path)
    ledger = TraceLedger(store)
    prior_counts = ledger.budget_counts(run_id)
    budget = CallBudget(max_calls)
    budget.restore(prior_counts)
    producer = UniversityRoleProducer(
        environ=environ, transport=transport, budget=budget,
        default_model=defaults['demo_model'],
    )
    repair_producer = DeepSeekRepairProducer(
        environ=environ, transport=transport, budget=budget, optional=True,
    )
    adapter = RoleRepairAdapter(
        store, producer, repair_producer=repair_producer,
        allow_synthetic=allow_synthetic_repair, ledger=ledger,
    )
    runtime = layered.LayeredRuntime(
        producer, store=store, repair_adapter=adapter, run_id=run_id, ledger=ledger,
    )
    stats = dict(schema_errors={role: 0 for role in ROLE_IDS}, unknown_triggers=0,
                 unknown_by_layer={role: 0 for role in ROLE_IDS})
    tasks = [_run_task(runtime, task, stats, run_id=run_id) for task in contrast_tasks()]
    if producer.budget.total > max_calls:
        raise RuntimeError('real call cap exceeded')
    final_counts = ledger.budget_counts(run_id)
    status = 'COMPLETED'
    if any(row['state'] == 'BLOCKED' for row in tasks):
        status = 'PARTIAL'
    if any(row['state'] in {'ENVIRONMENT_ERROR', 'UPWARD_ROUTE_ERROR', 'REPAIR_FAILED'} for row in tasks):
        status = 'PARTIAL'
    return dict(
        version=VERSION,
        status=status,
        training_eligible=False,
        run_id=run_id,
        env=provider_env_status(environ, default_model=defaults['demo_model']),
        metrics=_metrics(producer, adapter, stats),
        tasks=tasks,
        resume=dict(
            prior_calls=prior_counts['total'],
            new_calls=final_counts['total'] - prior_counts['total'],
            total_calls=final_counts['total'],
        ),
        token_ledger=ledger.aggregate(run_id),
        failure_routing=ledger.route_summary(run_id),
    )


def blocked_result(env_status, *, max_calls=MAX_REAL_CALLS, run_id=None):
    return dict(
        version=VERSION,
        status='BLOCKED',
        training_eligible=False,
        run_id=run_id,
        env=copy.deepcopy(env_status),
        metrics=None,
        tasks=[],
        call_budget=dict(limit=max_calls, total=0, initial_calls=0,
                         initial_by_role={role: 0 for role in ROLE_IDS}, repair_calls=0),
        token_ledger=None,
        failure_routing=None,
    )


def run_contrast(*, environ=None, transport=None, max_calls=MAX_REAL_CALLS,
                 store=None, store_path=None, run_id=None,
                 allow_synthetic_repair=False, config_path=None):
    """Run all five tasks; returns a value-free summary suitable for reporting.

    Passing a persistent ``store`` or ``store_path`` retains raw TRACE and the
    token ledger across process exits.  Re-passing the same ``run_id`` checks
    the ledger first and replays completed calls without issuing them again.
    When neither Store argument is supplied, the configurable default
    persistent Store path is used instead of a disposable TemporaryDirectory.
    """
    if type(max_calls) is not int or not 1 <= max_calls <= MAX_REAL_CALLS:
        raise ValueError(f'call limit must be an integer between 1 and {MAX_REAL_CALLS}')
    defaults = load_trace_defaults(config_path)
    env_status = provider_env_status(environ, default_model=defaults['demo_model'])
    if env_status['status'] != 'READY':
        return blocked_result(env_status, max_calls=max_calls, run_id=run_id)
    selected_run = str(run_id).strip() if run_id is not None else ''
    if not selected_run:
        selected_run = 'layered-contrast-' + uuid.uuid4().hex[:16]
    if len(selected_run) > 200:
        raise ValueError('run_id must be at most 200 characters')
    if store is None:
        path = Path(store_path) if store_path is not None else defaults['store_path']
        store = Store(path)
    return _run_contrast(store, environ=environ, transport=transport,
                         max_calls=max_calls, run_id=selected_run,
                         allow_synthetic_repair=allow_synthetic_repair,
                         config_path=config_path)


def _fmt_rate(value):
    return 'N/A' if value is None else f'{value * 100:.1f}%'


def _comparison(rate):
    if rate is None:
        return '无可比结果'
    baseline = BASELINE_SCHEMA_ERRORS / BASELINE_CALLS
    if rate < baseline:
        return '较试生产下降'
    if rate > baseline:
        return '较试生产上升'
    return '与试生产持平'


def render_report(summary, *, date='2026-12-21'):
    """Render the three contrast measurements, terminals, token ledger and routing."""
    env = summary.get('env') or {}
    demo_names = env.get('env_names') or ENV_NAMES
    env_names = ', '.join(demo_names.values())
    repair_env = (env.get('repair') or {}).get('env_names') or REPAIR_ENV_NAMES
    repair_names = ', '.join(repair_env.values())
    run_id = summary.get('run_id') or 'UNRECORDED'
    lines = [
        '# 四层 harness 新任务真实对照（df-layered-contrast）',
        '',
        f'- 日期：{date}',
        '- 范围：5 个全新后端小任务，逐题 L1→L2→L3；示范模型为学校 Qwen3.8-27B，'
        f'配置只读取环境变量 `{env_names}`（默认模型 `qwen3.8-27b`）；'
        f'DeepSeek 仅用于修复/兜底，只读取 `{repair_names}`；密钥与端点值不读取、不落盘、不进报告',
        f'- run_id：`{run_id}`；TRACE 与 token 账本持久化到传入或配置的 Store',
        '- 训练资格：`training_eligible=false`',
        f"- 状态：**{summary.get('status', 'UNKNOWN')}**",
    ]
    if summary.get('resume') and summary['resume'].get('prior_calls'):
        resume = summary['resume']
        lines.append(f"- 续跑：复用账本中 `{resume.get('prior_calls', 0)}` 次已完成调用，"
                     f"本次新发 `{resume.get('new_calls', 0)}` 次，累计 `{resume.get('total_calls', 0)}` 次。")
    if summary.get('status') == 'BLOCKED':
        missing = env.get('missing') or []
        lines.append(f"- 阻塞原因：{env.get('reason') or '配置阻塞'}"
                     + (f"；缺失变量：{', '.join(missing)}" if missing else ''))
        lines.extend(['', '## 结果', '', '`BLOCKED`：未发起真实调用，三数不可计算。'])
        return '\n'.join(lines) + '\n'

    metrics = summary['metrics']
    schema = metrics['schema_errors']
    layers = schema['by_layer']
    layer_text = '，'.join(
        f"{role} `{layers[role]['schema_errors']}/{layers[role]['calls']}`"
        for role in ROLE_IDS
    )
    repair = metrics['repair_revalidation']
    lines.extend([
        '',
        '## 三数结果',
        '',
        f"1. **SchemaError 率（分层）**：总体 `{schema['count']}/{schema['calls']}`"
        f"（{_fmt_rate(schema['rate'])}；{_comparison(schema['rate'])}，基线 `30/86` = 34.9%）；"
        f"分层：{layer_text}。",
        f"2. **UNKNOWN 触发数**：`{metrics['unknown_triggers']}` 次"
        '（有效 blocking hole/gap 按角色调用计，正确上行，不计错误）。',
        f"3. **修复复验通过率**：`{repair['passed']}/{repair['attempted']}`"
        f"（{_fmt_rate(repair['rate'])}）。",
        '',
        '> 口径：分母为实际首次发出的 L1/L2/L3 调用；分子为 `adapt_role_output`/`validate_role_output` '
        '拒绝的首次输出（含 `SchemaError`、`LayeredSchemaError`、`LayeredAdaptationError`）。'
        '修复重试单独计入修复复验，不与首次 SchemaError 混算。真实调用总上限 60 次，本次未超限。',
        '',
        '## 每题终局',
        '',
        '| 题目 | 终局 |',
        '| --- | --- |',
    ])
    for task in summary['tasks']:
        lines.append(f"| `{task['id']}` | {task['detail']} |")

    ledger = summary.get('token_ledger')
    if isinstance(ledger, dict):
        lines.extend([
            '',
            '## 调用与 token 账本',
            '',
            f"- 总调用数：`{ledger.get('total_calls', 0)}`；"
            f"分层/分模型小计合计 token：`{ledger.get('total_tokens', 0)}`"
            f"（prompt `{ledger.get('prompt_tokens', 0)}` / completion `{ledger.get('completion_tokens', 0)}`）；"
            f"估算调用 `{ledger.get('estimated_calls', 0)}` 次（缺失 usage 已标记 `estimated`）。",
        ])
        for name in sorted(ledger.get('by_layer') or {}):
            row = ledger['by_layer'][name]
            lines.append(f"- 层 `{name}`：`{row.get('calls', 0)}` 次，"
                         f"`{row.get('total_tokens', 0)}` tokens（估算 `{row.get('estimated_calls', 0)}` 次）。")
        for name in sorted(ledger.get('by_model') or {}):
            row = ledger['by_model'][name]
            lines.append(f"- 模型 `{name}`：`{row.get('calls', 0)}` 次，"
                         f"`{row.get('total_tokens', 0)}` tokens（估算 `{row.get('estimated_calls', 0)}` 次）。")
        kinds = ledger.get('by_call_kind') or {}
        if kinds:
            lines.append('- 调用类别：' + '，'.join(
                f"`{name}` `{row.get('calls', 0)}` 次 / `{row.get('total_tokens', 0)}` tokens"
                for name, row in sorted(kinds.items())
            ) + '。')

    routing = summary.get('failure_routing')
    if isinstance(routing, dict) and routing.get('total'):
        lines.extend([
            '',
            '## 失败类别与修复路由',
            '',
            f"- 路由记录：`{routing.get('total', 0)}` 条；修复尝试 `{routing.get('repair_attempts', 0)}` 次；"
            f"不允许修复的条目 `{routing.get('repair_not_allowed', 0)}` 条。",
            '- 类别：' + '，'.join(f"`{key}` `{value}`"
                                 for key, value in sorted((routing.get('by_category') or {}).items())) + '。',
            '- 路由：' + '，'.join(f"`{key}` `{value}`"
                                 for key, value in sorted((routing.get('by_route') or {}).items())) + '。',
        ])
    return '\n'.join(lines) + '\n'


def write_report(summary, path=None, *, date='2026-12-21'):
    target = DEFAULT_REPORT_PATH if path is None else path
    target.parent.mkdir(parents=True, exist_ok=True)
    text = render_report(summary, date=date)
    target.write_text(text, encoding='utf-8')
    return target


def _summary_for_stdout(summary):
    """The same value-free summary; never includes provider credential values."""
    return copy.deepcopy(summary)


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("layered_contrast", argv)
    parser = argparse.ArgumentParser(
        description='Run five fresh backend tasks through the four-layer harness. '
                    'Demonstration uses UNIVERSITY_* (default qwen3.8-27b); '
                    'DeepSeek is used only for repair. Credential values are never printed.'
    )
    parser.add_argument('--live', action='store_true',
                        help='actually call the configured school demonstration endpoint')
    parser.add_argument('--max-calls', type=int, default=MAX_REAL_CALLS,
                        help=f'maximum total real calls (1..{MAX_REAL_CALLS}; default {MAX_REAL_CALLS})')
    parser.add_argument('--store', type=str, default=None,
                        help='persistent Store directory (default: configs/data_factory.json trace_store)')
    parser.add_argument('--run-id', type=str, default=None,
                        help='run ID; reusing an existing ID resumes from the persistent ledger')
    parser.add_argument('--config', type=str, default=None,
                        help='optional config path for trace_store/default_model')
    parser.add_argument('--report', type=str, default=None,
                        help='optional Markdown report path (written only after a live run)')
    args = parser.parse_args(argv)
    defaults = load_trace_defaults(args.config)
    if not args.live:
        print(canonical(dict(
            version=VERSION, status='DRY_RUN', training_eligible=False,
            env=provider_env_status(default_model=defaults['demo_model']),
            max_calls=args.max_calls,
            store_path=str(Path(args.store) if args.store else defaults['store_path']),
            run_id=args.run_id,
            instruction='pass --live to execute real Qwen3.8-27B demonstration calls; '
                        'DeepSeek is used only for repair',
        )))
        return 0
    try:
        summary = run_contrast(max_calls=args.max_calls, store_path=args.store,
                               run_id=args.run_id, config_path=args.config)
    except Exception as error:
        print(canonical(dict(version=VERSION, status='ERROR', training_eligible=False,
                             error_type=type(error).__name__)))
        return 1
    print(canonical(_summary_for_stdout(summary)))
    if args.report:
        write_report(summary, path=ROOT / args.report if not os.path.isabs(args.report) else args.report)
    return 0 if summary['status'] == 'COMPLETED' else 2


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("layered_contrast")
