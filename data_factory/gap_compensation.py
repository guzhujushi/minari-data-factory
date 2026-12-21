"""Six-way gap classification and bounded compensation (P0-4).

This module is an additive runtime policy layer on top of the existing
layered-harness gap messages.  It never changes frozen BIR/BCS/Primitive or
Validator semantics and never authorizes binding, installation, promotion or
execution of a Primitive.

The six runtime categories are:

* ``MISSING_REQUIREMENT``  the user/upstream requirement is genuinely missing;
* ``MISSING_FACT``         an external fact/context required by the task is absent;
* ``CAPABILITY_GAP``       no reusable/authorized Primitive or representation fits;
* ``LOCAL_SYMBOL_GAP``     an internal intermediate reference was not declared;
* ``VERIFICATION_GAP``     verification evidence is missing or failed;
* ``INFRA_FAILURE``        transport/429/5xx/service failure (bounded retry,
                           never counted as a reasoning error).

Crucially, the model's own gap claim is recorded separately from what the
runtime can confirm from projection/task/verification evidence.  A model
claiming MISSING_REQUIREMENT or MISSING_FACT on a fully specified task is
rejected as an evasion attempt, recorded as non-training-positive, and never
routed upward as if the user had omitted a requirement.
"""
from __future__ import annotations

import copy
import re
from collections import Counter

from .common.schema import digest
from .teacher_tools import public

VERSION = 'gap-compensation-v1'
DECISION_KIND = 'gap-compensation-decision'
DECISION_SCHEMA = 'gap_compensation_decision_v1'

GAP_MISSING_REQUIREMENT = 'MISSING_REQUIREMENT'
GAP_MISSING_FACT = 'MISSING_FACT'
GAP_CAPABILITY_GAP = 'CAPABILITY_GAP'
GAP_LOCAL_SYMBOL_GAP = 'LOCAL_SYMBOL_GAP'
GAP_VERIFICATION_GAP = 'VERIFICATION_GAP'
GAP_INFRA_FAILURE = 'INFRA_FAILURE'

GAP_CATEGORIES_SIX = (
    GAP_MISSING_REQUIREMENT,
    GAP_MISSING_FACT,
    GAP_CAPABILITY_GAP,
    GAP_LOCAL_SYMBOL_GAP,
    GAP_VERIFICATION_GAP,
    GAP_INFRA_FAILURE,
)

ACTION_RETURN_ORIGINAL_NODE = 'return_to_original_node'
ACTION_UPWARD_ASK_USER = 'upward_ask_user'
ACTION_FETCH_FACT = 'fetch_fact'
ACTION_PROPOSE_LOCAL_IMPLEMENTATION = 'propose_or_local_implement'
ACTION_VERIFY_OR_REPAIR = 'verify_or_repair'
ACTION_BOUNDED_RETRY = 'bounded_retry'
ACTION_STOP = 'stop'

TERMINAL_CONTINUE = 'CONTINUE_AT_ORIGINAL_NODE'
TERMINAL_STOPPED_MISSING_REQUIREMENT = 'STOPPED_MISSING_REQUIREMENT'
TERMINAL_STOPPED_MISSING_FACT = 'STOPPED_MISSING_FACT'
TERMINAL_STOPPED_CAPABILITY_GAP = 'STOPPED_CAPABILITY_GAP'
TERMINAL_STOPPED_VERIFICATION_GAP = 'STOPPED_VERIFICATION_GAP'
TERMINAL_STOPPED_DUPLICATE_GAP = 'STOPPED_DUPLICATE_GAP'
TERMINAL_STOPPED_MAX_COMPENSATIONS = 'STOPPED_MAX_COMPENSATIONS'
TERMINAL_STOPPED_CALL_BUDGET = 'STOPPED_CALL_BUDGET'
TERMINAL_STOPPED_TOKEN_BUDGET = 'STOPPED_TOKEN_BUDGET'
TERMINAL_STOPPED_INFRA_FAILURE = 'STOPPED_INFRA_FAILURE'
TERMINAL_RETRY_INFRA_FAILURE = 'RETRY_INFRA_FAILURE'
TERMINAL_BLOCKED_UNSAFE = 'BLOCKED_UNSAFE_OR_UNAUTHORIZED'

_COMPENSABLE_CATEGORIES = (
    GAP_CAPABILITY_GAP,
    GAP_LOCAL_SYMBOL_GAP,
    GAP_VERIFICATION_GAP,
)

_LOCAL_SYMBOL_RE = re.compile(
    r'局部|中间(?:结果|变量|符号)|local\s+(?:variable|symbol|id|output|reference)|'
    r'intermediate\s+(?:result|value|symbol|reference)|'
    r'(?:result|结果)\s*(?:id|变量|符号|引用|variable|symbol|reference)|'
    r'缺少.{0,12}(?:局部|中间|符号|引用)',
    re.IGNORECASE,
)
_CAPABILITY_RE = re.compile(
    r'primitive|能力|无法表达|cannot\s+express|not\s+expressible|'
    r'no\s+(?:available|reusable|compatible|authorized)\s+primitive|'
    r'缺少.{0,12}(?:操作|能力|primitive)|unsupported\s+(?:operation|expression)|'
    r'无可用|没有可用',
    re.IGNORECASE,
)
_EXPRESSION_RE = re.compile(
    r'\bbir\b|expression|表达式|语法|operation\s+set|操作集合|无法构造|'
    r'representation|表示限制|表达限制',
    re.IGNORECASE,
)
_INFORMATION_RE = re.compile(
    r'information|信息不足|缺少.{0,12}(?:信息|上下文|事实)|unknown|unclear|'
    r'missing\s+(?:fact|context|information)|need(?:s)?\s+context',
    re.IGNORECASE,
)
_CONTRACT_RE = re.compile(
    r'contract|契约|需求|requirement|spec(?:ification)?|规格|user\s+intent',
    re.IGNORECASE,
)
_VERIFICATION_RE = re.compile(
    r'verif|验证|test|测试|evidence|证据|oracle|断言',
    re.IGNORECASE,
)
_REQUIREMENT_RE = re.compile(
    r'requirement|需求|用户|user|clarif|询问|确认|intent|规格|contract|契约',
    re.IGNORECASE,
)

_INFRA_MARKERS = (
    'provider transport failed',
    'provider http 429',
    'provider http 500',
    'provider http 502',
    'provider http 503',
    'provider http 504',
    'provider response content is empty',
    'provider response missing message content',
    'timeout',
    'timed out',
    'connection',
    'transport',
    'rate limit',
)


def _safe_summary(value, limit=320):
    """Return a short public-safe text summary (never a credential)."""
    if not isinstance(value, str):
        return None
    text = ' '.join(value.split())
    if not text:
        return None
    try:
        public(text)
    except (ValueError, TypeError):
        return None
    return text[:limit]


def inspect_gap_message(gap_message):
    """Extract bounded model-reported fields from one layered gap message."""
    if not isinstance(gap_message, dict):
        return dict(
            present=False, kind=None, status=None, model_category=None,
            needed_from=None, missing_count=0, description_digest=None,
            description_summary=None, signals={}, missing_signals={},
        )
    content = gap_message.get('content') if gap_message.get('kind') == 'layered_role_message' else gap_message
    if not isinstance(content, dict) or not isinstance(content.get('gap'), dict):
        content = gap_message if isinstance(gap_message.get('gap'), dict) else content
    gap = content.get('gap') if isinstance(content, dict) and isinstance(content.get('gap'), dict) else {}
    missing = gap.get('missing') if isinstance(gap.get('missing'), list) else []
    description = gap.get('description') if isinstance(gap.get('description'), str) else ''
    evidence = gap.get('evidence') if isinstance(gap.get('evidence'), list) else []
    text = ' '.join(
        part for part in [description] + [str(item) for item in missing] + [str(item) for item in evidence]
        if isinstance(part, str) and part
    )
    signals = dict(
        local_symbol=bool(_LOCAL_SYMBOL_RE.search(text)),
        capability=bool(_CAPABILITY_RE.search(text)),
        expression=bool(_EXPRESSION_RE.search(text)),
        information=bool(_INFORMATION_RE.search(text)),
        contract=bool(_CONTRACT_RE.search(text)),
        verification=bool(_VERIFICATION_RE.search(text)),
        requirement=bool(_REQUIREMENT_RE.search(text)),
    )
    missing_signals = dict(
        local_symbol=any(_LOCAL_SYMBOL_RE.search(str(item)) for item in missing),
        capability=any(_CAPABILITY_RE.search(str(item)) for item in missing),
        verification=any(_VERIFICATION_RE.search(str(item)) for item in missing),
        information=any(_INFORMATION_RE.search(str(item)) for item in missing),
    )
    return dict(
        present=True,
        kind=content.get('kind') if isinstance(content, dict) else None,
        status=content.get('status') if isinstance(content, dict) else None,
        model_category=gap.get('category'),
        needed_from=gap.get('needed_from'),
        missing_count=len(missing),
        description_digest=digest(description) if description else None,
        description_summary=_safe_summary(description),
        signals=signals,
        missing_signals=missing_signals,
    )


def _model_claimed_category(model_info, *, role_id='L2'):
    """Infer the model's six-way claim from its structured gap and text signals."""
    signals = model_info.get('signals') or {}
    category = model_info.get('model_category')
    if signals.get('local_symbol'):
        return GAP_LOCAL_SYMBOL_GAP
    if category == 'VERIFICATION' or signals.get('verification'):
        return GAP_VERIFICATION_GAP
    if signals.get('capability') or signals.get('expression'):
        return GAP_CAPABILITY_GAP
    if category in {'CONTRACT', 'CONTEXT'}:
        if signals.get('requirement') or role_id == 'L2':
            return GAP_MISSING_REQUIREMENT
        return GAP_MISSING_FACT
    if signals.get('information'):
        return GAP_MISSING_FACT
    if category == 'IMPLEMENTATION':
        return GAP_CAPABILITY_GAP
    return None


def _error_summary(runtime_error):
    if runtime_error is None:
        return None
    if isinstance(runtime_error, dict):
        error_type = runtime_error.get('error_type') or runtime_error.get('type') or 'RuntimeError'
        message = str(runtime_error.get('message') or runtime_error.get('reason') or '')
        name = str(runtime_error.get('name') or error_type)
    else:
        error_type = type(runtime_error).__name__
        name = error_type
        message = str(runtime_error)
    lowered = message.casefold()
    if name == 'CallCapReached' or 'budget' in lowered or 'cap reached' in lowered:
        kind = 'budget'
    elif any(marker in lowered for marker in _INFRA_MARKERS) or error_type in {
        'ProviderCallError', 'HTTPError', 'ConnectError', 'ReadTimeout', 'WriteTimeout',
        'TimeoutException', 'TimeoutError', 'ConnectionError',
    }:
        kind = 'infra_transport'
    else:
        kind = 'other'
    return dict(
        error_type=str(error_type),
        kind=kind,
        is_infrastructure=kind == 'infra_transport',
        message_digest=digest(message) if message else None,
        transient='429' in lowered or 'transport' in lowered or 'timeout' in lowered or kind == 'infra_transport',
    )


def gather_runtime_evidence(*, role_id='L2', projection=None, l1_content=None,
                            task_meta=None, verification=None, runtime_error=None,
                            retry_evidence=None):
    """Collect deterministic runtime facts used to confirm/refute a model gap."""
    projection = projection if isinstance(projection, dict) else {}
    task_meta = task_meta if isinstance(task_meta, dict) else {}
    l1 = l1_content if isinstance(l1_content, dict) else {}
    retry_evidence = retry_evidence if isinstance(retry_evidence, dict) else {}

    blocking_holes = []
    for hole in l1.get('holes') or []:
        if isinstance(hole, dict) and hole.get('blocking') is True:
            blocking_holes.append(hole)
    task_text = projection.get('task') if isinstance(projection.get('task'), str) else ''
    specified = task_meta.get('specified')
    if not isinstance(specified, bool):
        specified = bool(task_text.strip()) and not bool(task_meta.get('requirement_incomplete'))
    task_specified = bool(specified) and not blocking_holes

    missing_parts = []
    if not isinstance(projection.get('node_id'), str) or not projection.get('node_id'):
        missing_parts.append('node_id')
    if not isinstance(projection.get('task'), str) or not projection.get('task').strip():
        missing_parts.append('task')
    if role_id == 'L2':
        bcs = projection.get('bcs')
        if not isinstance(bcs, dict) or not isinstance(bcs.get('symbols'), list):
            missing_parts.append('bcs')
    if role_id == 'L3':
        for key in ('path', 'region', 'base_hash'):
            if not projection.get(key):
                missing_parts.append(key)

    missing_facts = [str(item) for item in (task_meta.get('missing_facts') or [])
                     if isinstance(item, str) and item.strip()]
    missing_requirements = [str(item) for item in (task_meta.get('missing_requirements') or [])
                            if isinstance(item, str) and item.strip()]

    external_ids = set()
    scope = projection.get('symbol_scope')
    if isinstance(scope, dict):
        for row in scope.get('external') or []:
            if isinstance(row, dict) and isinstance(row.get('id'), str):
                external_ids.add(row['id'])
            elif isinstance(row, str):
                external_ids.add(row)
    bcs = projection.get('bcs')
    if isinstance(bcs, dict):
        for symbol in bcs.get('symbols') or []:
            if isinstance(symbol, str):
                external_ids.add(symbol)
    required_symbols = [str(item) for item in (task_meta.get('required_external_symbols') or [])
                        if isinstance(item, str) and item.strip()]
    missing_external_symbols = [item for item in required_symbols if item not in external_ids]

    primitives = [str(item) for item in (projection.get('primitives') or [])
                  if isinstance(item, str) and item.strip()]
    primitive_projection = projection.get('primitive_projection')
    formal_candidates, reference_candidates = [], []
    abstained = False
    abstain_reason_code = None
    returned_count = 0
    hard_blocked = 0
    catalog_count = None
    if isinstance(primitive_projection, dict):
        formal_candidates = [row for row in (primitive_projection.get('formal_candidates') or [])
                             if isinstance(row, dict)]
        reference_candidates = [row for row in (primitive_projection.get('reference_candidates') or [])
                                if isinstance(row, dict)]
        evidence = primitive_projection.get('evidence')
        evidence = evidence if isinstance(evidence, dict) else {}
        injection = evidence.get('injection')
        injection = injection if isinstance(injection, dict) else {}
        catalog = evidence.get('catalog')
        catalog = catalog if isinstance(catalog, dict) else {}
        if isinstance(catalog.get('count'), int):
            catalog_count = catalog['count']
        abstained = bool(injection.get('abstained'))
        abstain_reason_code = injection.get('abstain_reason_code')
        returned_count = int(injection.get('returned_count') or 0)
        for row in formal_candidates + reference_candidates:
            compatibility = row.get('compatibility')
            compatibility = compatibility if isinstance(compatibility, dict) else {}
            if compatibility.get('status') == 'FAIL' or compatibility.get('hard_blockers'):
                hard_blocked += 1
    reusable_candidates = [
        row for row in formal_candidates + reference_candidates
        if not (
            isinstance(row.get('compatibility'), dict)
            and (
                row['compatibility'].get('status') == 'FAIL'
                or row['compatibility'].get('hard_blockers')
            )
        )
    ]
    no_reusable_primitive = (
        not primitives and not reusable_candidates
    ) or (
        not primitives and bool(reference_candidates or formal_candidates)
        and len(reusable_candidates) == 0
    ) or (catalog_count == 0)
    reference_only = bool(primitives) and not formal_candidates and bool(reference_candidates)

    symbol_scope = projection.get('symbol_scope')
    local_policy = symbol_scope.get('local_policy') if isinstance(symbol_scope, dict) else {}
    local_policy = local_policy if isinstance(local_policy, dict) else {}
    if role_id == 'L2':
        local_ids_allowed = local_policy.get('behavior_output_ids') == 'l2_may_introduce'
    elif role_id == 'L3':
        local_ids_allowed = True
    else:
        local_ids_allowed = False

    verification_status = None
    verification_executed = False
    verification_insufficient = False
    if isinstance(verification, dict):
        verification_status = verification.get('status')
        verification_executed = bool(
            verification.get('test_result') is not None
            or verification.get('stage') in {'test', 'business'}
        )
        verification_insufficient = (
            verification_status in {'FAIL', 'UNKNOWN'}
            or verification.get('error_code') in {
                'NO_TEST_RUNNER', 'TEST_RUNNER_ERROR', 'TEST_UNKNOWN',
                'TEST_FAILED', 'PLAN_FIDELITY_REJECTED',
            }
        )
    if task_meta.get('verification_obligations_unmet') is True:
        verification_insufficient = True
    verification_obligations_present = bool(
        task_meta.get('verification_obligations')
        or task_meta.get('verification_required') is True
        or (isinstance(verification, dict) and verification.get('test_result') is not None)
        or (isinstance(l1, dict) and isinstance(l1.get('contract'), dict)
            and (l1['contract'].get('ensures') or l1['contract'].get('requires')))
    )

    error = _error_summary(runtime_error)
    retries = retry_evidence.get('retries')
    if not isinstance(retries, int) or retries < 0:
        retries = 0

    return dict(
        role_id=role_id,
        task_specified=task_specified,
        blocking_holes_count=len(blocking_holes),
        missing_requirements=missing_requirements,
        missing_facts=missing_facts,
        missing_external_symbols=missing_external_symbols,
        missing_projection_parts=missing_parts,
        primitives_count=len(primitives),
        formal_candidate_count=len(formal_candidates),
        reference_candidate_count=len(reference_candidates),
        reusable_candidate_count=len(reusable_candidates),
        hard_blocked_candidate_count=hard_blocked,
        catalog_count=catalog_count,
        retrieval_abstained=abstained,
        abstain_reason_code=abstain_reason_code,
        retrieved_count=returned_count,
        no_reusable_primitive=bool(no_reusable_primitive),
        reference_only_primitives=reference_only,
        local_ids_allowed=local_ids_allowed,
        verification_status=verification_status,
        verification_executed=verification_executed,
        verification_insufficient=bool(verification_insufficient),
        verification_obligations_present=verification_obligations_present,
        runtime_error=error,
        retries_observed=retries,
    )


def classify_gap(gap_message=None, *, role_id='L2', projection=None, l1_content=None,
                 task_meta=None, verification=None, runtime_error=None,
                 retry_evidence=None):
    """Classify a gap into one of the six runtime categories.

    Returns a public-safe decision dictionary containing the model's claim
    separately from runtime-confirmed facts.  This function is deterministic
    and performs no model call.
    """
    evidence = gather_runtime_evidence(
        role_id=role_id, projection=projection, l1_content=l1_content,
        task_meta=task_meta, verification=verification,
        runtime_error=runtime_error, retry_evidence=retry_evidence,
    )
    model_info = inspect_gap_message(gap_message) if gap_message is not None else dict(
        present=False, kind=None, status=None, model_category=None,
        needed_from=None, missing_count=0, description_digest=None,
        description_summary=None, signals={}, missing_signals={},
    )
    model_claim = _model_claimed_category(model_info, role_id=role_id)
    signals = model_info.get('signals') or {}
    missing_signals = model_info.get('missing_signals') or {}
    runtime_error_info = evidence.get('runtime_error')

    base = dict(
        version=VERSION,
        schema=DECISION_SCHEMA,
        role_id=role_id,
        model_reported=copy.deepcopy(model_info),
        model_claimed_category=model_claim,
        runtime_evidence=copy.deepcopy(evidence),
        training_eligible=False,
    )

    def result(category, *, confirmed_by_runtime, model_claim_accepted=None,
               model_claim_rejected=False, rejection_reason=None,
               confirmation_basis=None, action=None, reason_code=None,
               counts_as_reasoning_error=False, error_attribution=None,
               supervision_label=None, feedback=None):
        accepted = (model_claim == category) if model_claim_accepted is None else bool(model_claim_accepted)
        if model_claim_rejected:
            accepted = False
        out = copy.deepcopy(base)
        out.update(
            category=category,
            confirmed_by_runtime=bool(confirmed_by_runtime),
            confirmation_basis=confirmation_basis,
            model_claim_accepted=bool(accepted),
            model_claim_rejected=bool(model_claim_rejected),
            rejection_reason=rejection_reason,
            action=action or ACTION_STOP,
            reason_code=reason_code,
            counts_as_reasoning_error=bool(counts_as_reasoning_error),
            error_attribution=error_attribution or 'unclassified',
            supervision_label=supervision_label or 'not_training_positive',
            feedback=copy.deepcopy(feedback or []),
            training_eligible=False,
        )
        public(out)
        return out

    # 1) Infrastructure failures come only from runtime evidence, never from
    #    model prose.  They are retried within bounds and are not reasoning errors.
    if runtime_error_info and runtime_error_info.get('kind') == 'infra_transport':
        return result(
            GAP_INFRA_FAILURE,
            confirmed_by_runtime=True,
            confirmation_basis='runtime_transport_or_service_failure',
            model_claim_accepted=False,
            action=ACTION_BOUNDED_RETRY,
            reason_code='INFRA_TRANSPORT_FAILURE',
            counts_as_reasoning_error=False,
            error_attribution='infrastructure',
            feedback=[dict(
                code='INFRA_RETRY',
                message='基础设施传输/服务故障按有界重试处理，不计入推理错误。',
            )],
        )

    # 2) Verification gaps are confirmed by actual verification evidence or a
    #    runtime-declared missing verification obligation.
    if evidence['verification_insufficient']:
        return result(
            GAP_VERIFICATION_GAP,
            confirmed_by_runtime=True,
            confirmation_basis='runtime_verification_status_or_obligation',
            action=ACTION_VERIFY_OR_REPAIR,
            reason_code='VERIFICATION_EVIDENCE_INSUFFICIENT',
            counts_as_reasoning_error=evidence.get('verification_status') == 'FAIL',
            error_attribution=('verification_failure' if evidence.get('verification_status') == 'FAIL'
                               else 'verification_evidence_gap'),
            feedback=[dict(
                code='PROVIDE_VERIFIABLE_EDIT',
                message='请提交可执行且有界编辑以进入独立验证，或明确指出具体缺失的验证证据。',
            )],
        )
    if model_claim == GAP_VERIFICATION_GAP and evidence.get('verification_obligations_present'):
        # The model reports verification uncertainty while verification
        # obligations exist, but no runtime verification failure was supplied:
        # treat it as a model-reported (unconfirmed) verification gap.
        return result(
            GAP_VERIFICATION_GAP,
            confirmed_by_runtime=False,
            confirmation_basis='model_claim_with_verification_obligations',
            action=ACTION_VERIFY_OR_REPAIR,
            reason_code='MODEL_REPORTED_VERIFICATION_GAP',
            counts_as_reasoning_error=False,
            error_attribution='verification_evidence_gap',
            feedback=[dict(
                code='PROVIDE_VERIFIABLE_EDIT',
                message='请给出可执行的有界编辑，由运行时验证；不要仅以验证不确定停止。',
            )],
        )

    # 3) Missing requirements are runtime-confirmed only by an L1 blocking hole
    #    or an explicitly incomplete task.  On a fully specified task the model
    #    claim is rejected as an evasion attempt and never treated as a positive.
    if evidence['blocking_holes_count'] or not evidence['task_specified'] or evidence['missing_requirements']:
        return result(
            GAP_MISSING_REQUIREMENT,
            confirmed_by_runtime=True,
            confirmation_basis='blocking_hole_or_incomplete_requirement',
            action=ACTION_UPWARD_ASK_USER,
            reason_code='RUNTIME_CONFIRMED_MISSING_REQUIREMENT',
            counts_as_reasoning_error=False,
            error_attribution='missing_requirement',
            feedback=[dict(
                code='ASK_USER_MISSING_REQUIREMENT',
                message='运行时确认存在未确定的必要需求；上行询问，不默认编造需求。',
            )],
        )

    # 4) Missing facts are runtime-confirmed by explicit runtime evidence only.
    if (evidence['missing_facts'] or evidence['missing_external_symbols']
            or evidence['missing_projection_parts']):
        return result(
            GAP_MISSING_FACT,
            confirmed_by_runtime=True,
            confirmation_basis='missing_projection_fact_or_external_symbol',
            action=ACTION_FETCH_FACT,
            reason_code='RUNTIME_CONFIRMED_MISSING_FACT',
            counts_as_reasoning_error=False,
            error_attribution='missing_context',
            feedback=[dict(
                code='FETCH_FACT_FIRST',
                message='运行时确认缺少项目/API/环境事实；优先项目缓存/工具获取，无工具时再询问。',
            )],
        )

    # 5) Local-symbol gaps are confirmed when the runtime policy explicitly
    #    allows local logical IDs / L3 locals and the model points at a local
    #    intermediate reference restriction.
    local_signal = bool(signals.get('local_symbol') or missing_signals.get('local_symbol'))
    if evidence['local_ids_allowed'] and local_signal:
        return result(
            GAP_LOCAL_SYMBOL_GAP,
            confirmed_by_runtime=True,
            confirmation_basis='local_policy_allows_intermediate_ids',
            action=ACTION_RETURN_ORIGINAL_NODE,
            reason_code='LOCAL_SYMBOL_POLICY_AVAILABLE',
            counts_as_reasoning_error=False,
            error_attribution='local_symbol_restriction',
            feedback=[dict(
                code='ALLOW_LOCAL_LOGIC_IDS',
                message='外部符号仍需 BCS/签名证据；L2 可在 l2_behavior_plan 中为中间结果创建局部输出 ID，'
                        'L3 拥有代码内部局部变量。请继续生成计划或编辑，不要仅因局部变量停止。',
            )],
        )

    capability_signal = bool(
        signals.get('capability') or signals.get('expression')
        or missing_signals.get('capability')
    )
    inventory_empty = bool(
        evidence['no_reusable_primitive']
        or evidence['abstain_reason_code'] == 'EMPTY_CATALOG'
        or evidence['catalog_count'] == 0
    )

    # 7) Model claims MISSING_REQUIREMENT / MISSING_FACT on a fully specified
    #    task are rejected as evasion attempts.  Compensate back to the original
    #    node with explicit "task is fully specified" feedback; never train this
    #    trajectory as a positive asking-the-user example.
    if model_claim in {GAP_MISSING_REQUIREMENT, GAP_MISSING_FACT} and evidence['task_specified']:
        fallback = GAP_CAPABILITY_GAP
        return result(
            fallback,
            confirmed_by_runtime=inventory_empty,
            confirmation_basis=('fully_specified_task_model_claim_rejected'),
            model_claim_rejected=True,
            rejection_reason='FULLY_SPECIFIED_TASK_MODEL_CLAIM_REJECTED',
            action=ACTION_RETURN_ORIGINAL_NODE,
            reason_code='EVASION_REJECTED_TASK_FULLY_SPECIFIED',
            counts_as_reasoning_error=True,
            error_attribution='model_evasion',
            supervision_label='evasion_not_training_positive',
            feedback=[dict(
                code='TASK_FULLY_SPECIFIED',
                message='当前任务需求与可见事实已充分指定；不得以询问用户或缺少需求为由停止，'
                        '请在给定边界内实现或提出待实现行为。',
            )],
        )

    # 6) Capability gaps: runtime confirms an empty/unusable capability surface
    #    from primitives/candidates, or records the model claim as unconfirmed
    #    when compatible candidates exist.  Never bypasses binding gates.
    if inventory_empty and (capability_signal or evidence['task_specified']):
        return result(
            GAP_CAPABILITY_GAP,
            confirmed_by_runtime=True,
            confirmation_basis=('empty_catalog' if evidence['abstain_reason_code'] == 'EMPTY_CATALOG'
                                or evidence['catalog_count'] == 0
                                else 'no_reusable_or_formal_capability'),
            action=ACTION_PROPOSE_LOCAL_IMPLEMENTATION,
            reason_code='CAPABILITY_SURFACE_INSUFFICIENT',
            counts_as_reasoning_error=False,
            error_attribution='capability_shortage',
            feedback=[dict(
                code='USE_LIGHTWEIGHT_PLAN',
                message='当前没有可用/已授权 Primitive：请使用 l2_behavior_plan 的 implementation_obligation '
                        '与 proposals（仅暂存待审）交给 L3 局部实现；不得虚构已绑定能力。',
            )],
        )
    if model_claim == GAP_CAPABILITY_GAP:
        return result(
            GAP_CAPABILITY_GAP,
            confirmed_by_runtime=False,
            confirmation_basis='model_claim_only_compatible_candidates_may_exist',
            action=ACTION_RETURN_ORIGINAL_NODE,
            reason_code='MODEL_REPORTED_CAPABILITY_GAP',
            counts_as_reasoning_error=False,
            error_attribution='capability_shortage',
            feedback=[dict(
                code='REVIEW_VISIBLE_CANDIDATES',
                message='运行时未确认能力不足；请先检查 primitive_projection 中的可见候选/参考契约，'
                        '缺失行为用 implementation_obligation 表达，不要仅凭名称相似绑定。',
            )],
        )

    # 8) Generic or unconfirmed model gap: record as model-reported, do not
    #    grant an automatic failure category or bypass safety; compensate once
    #    with bounded feedback if possible.
    fallback = model_claim or GAP_CAPABILITY_GAP
    return result(
        fallback,
        confirmed_by_runtime=False,
        confirmation_basis='model_claim_not_confirmed_by_runtime',
        action=ACTION_RETURN_ORIGINAL_NODE,
        reason_code='MODEL_REPORTED_UNCONFIRMED_GAP',
        counts_as_reasoning_error=False,
        error_attribution='model_reported_gap_unconfirmed',
        feedback=[dict(
            code='CONTINUE_WITH_VISIBLE_CONTEXT',
            message='运行时未确认不可恢复的缺失；请基于可见上下文继续生成行为计划或可执行编辑。',
        )],
    )


def gap_fingerprint(classification):
    """Stable fingerprint for duplicate-gap detection."""
    model_info = classification.get('model_reported') or {}
    evidence = classification.get('runtime_evidence') or {}
    parts = [
        str(classification.get('role_id')),
        str(classification.get('category')),
        str(model_info.get('model_category')),
        str(model_info.get('needed_from')),
        str(evidence.get('blocking_holes_count')),
        str(evidence.get('primitives_count')),
        str(evidence.get('formal_candidate_count')),
        str(model_info.get('description_digest')),
    ]
    return digest(parts)


class GapCompensationController:
    """Bounded compensation policy: retries, budgets, duplicate detection and terminal states."""

    def __init__(self, *, store=None, run_id=None, node_id=None,
                 max_compensations=1, max_total_compensations=1,
                 max_calls=None, max_tokens=None,
                 duplicate_threshold=2, max_infra_retries=2,
                 prior_infra_retries=0):
        if type(max_compensations) is not int or max_compensations < 0:
            raise ValueError('max_compensations must be a nonnegative integer')
        if type(max_total_compensations) is not int or max_total_compensations < 0:
            raise ValueError('max_total_compensations must be a nonnegative integer')
        if duplicate_threshold is None or type(duplicate_threshold) is not int or duplicate_threshold < 1:
            raise ValueError('duplicate_threshold must be a positive integer')
        self.store = store
        self.run_id = str(run_id) if run_id is not None else None
        self.node_id = str(node_id) if node_id is not None else None
        self.max_compensations = max_compensations
        self.max_total_compensations = max_total_compensations
        self.max_calls = max_calls
        self.max_tokens = max_tokens
        self.duplicate_threshold = duplicate_threshold
        self.max_infra_retries = max_infra_retries
        self.infra_retries = prior_infra_retries
        self.compensation_count = 0
        self.decisions = []
        self.fingerprints = Counter()
        self.used_calls = 0
        self.used_tokens = 0
        self.terminal_state = None

    def note_usage(self, *, calls=0, tokens=0):
        if isinstance(calls, int) and calls > 0:
            self.used_calls += calls
        if isinstance(tokens, int) and tokens > 0:
            self.used_tokens += tokens

    def _budget_stop(self, classification):
        if self.max_calls is not None and self.used_calls >= self.max_calls:
            return TERMINAL_STOPPED_CALL_BUDGET
        if self.max_tokens is not None and self.used_tokens >= self.max_tokens:
            return TERMINAL_STOPPED_TOKEN_BUDGET
        return None

    def observe(self, gap_message=None, *, role_id='L2', projection=None,
                l1_content=None, task_meta=None, verification=None,
                runtime_error=None, retry_evidence=None):
        """Classify one gap/error and decide the bounded compensation action."""
        classification = classify_gap(
            gap_message, role_id=role_id, projection=projection,
            l1_content=l1_content, task_meta=task_meta, verification=verification,
            runtime_error=runtime_error, retry_evidence=retry_evidence,
        )
        category = classification['category']
        fingerprint = gap_fingerprint(classification)
        self.fingerprints[fingerprint] += 1
        duplicate = self.fingerprints[fingerprint] >= self.duplicate_threshold

        decision = copy.deepcopy(classification)
        decision.update(
            fingerprint=fingerprint,
            occurrence=self.fingerprints[fingerprint],
            duplicate_detected=bool(duplicate),
            compensations_used=self.compensation_count,
            max_compensations=self.max_compensations,
            max_total_compensations=self.max_total_compensations,
            calls_used=self.used_calls,
            tokens_used=self.used_tokens,
            max_calls=self.max_calls,
            max_tokens=self.max_tokens,
            training_eligible=False,
        )

        # Infrastructure failures: bounded retry, never a reasoning error.
        if category == GAP_INFRA_FAILURE:
            if self.infra_retries < self.max_infra_retries:
                self.infra_retries += 1
                decision.update(
                    action=ACTION_BOUNDED_RETRY,
                    terminal_state=TERMINAL_RETRY_INFRA_FAILURE,
                    reason_code='INFRA_BOUNDED_RETRY',
                    counts_as_reasoning_error=False,
                    error_attribution='infrastructure',
                )
            else:
                decision.update(
                    action=ACTION_STOP,
                    terminal_state=TERMINAL_STOPPED_INFRA_FAILURE,
                    reason_code='INFRA_RETRY_EXHAUSTED',
                    counts_as_reasoning_error=False,
                    error_attribution='infrastructure',
                )
            self.terminal_state = decision['terminal_state']
            return self._record(decision, role_id=role_id)

        # Confirmed missing requirement/fact: stop and route upward; never loop.
        if category == GAP_MISSING_REQUIREMENT and classification['confirmed_by_runtime']:
            decision.update(
                action=ACTION_UPWARD_ASK_USER,
                terminal_state=TERMINAL_STOPPED_MISSING_REQUIREMENT,
            )
            self.terminal_state = decision['terminal_state']
            return self._record(decision, role_id=role_id)
        if category == GAP_MISSING_FACT and classification['confirmed_by_runtime']:
            decision.update(
                action=ACTION_FETCH_FACT,
                terminal_state=TERMINAL_STOPPED_MISSING_FACT,
            )
            self.terminal_state = decision['terminal_state']
            return self._record(decision, role_id=role_id)

        # Duplicate gaps stop explicitly unless they are just a fresh capability
        # /local-symbol compensation that has not yet been tried.
        if duplicate:
            decision.update(
                action=ACTION_STOP,
                terminal_state=TERMINAL_STOPPED_DUPLICATE_GAP,
                reason_code='DUPLICATE_GAP_DETECTED',
            )
            self.terminal_state = decision['terminal_state']
            return self._record(decision, role_id=role_id)

        # Budget and compensation-count limits.
        budget_stop = self._budget_stop(classification)
        if budget_stop is not None:
            decision.update(
                action=ACTION_STOP,
                terminal_state=budget_stop,
                reason_code=('CALL_BUDGET_EXHAUSTED' if budget_stop == TERMINAL_STOPPED_CALL_BUDGET
                             else 'TOKEN_BUDGET_EXHAUSTED'),
            )
            self.terminal_state = decision['terminal_state']
            return self._record(decision, role_id=role_id)

        if (category in _COMPENSABLE_CATEGORIES
                and self.compensation_count < self.max_compensations
                and self.compensation_count < self.max_total_compensations):
            self.compensation_count += 1
            decision.update(
                action=ACTION_RETURN_ORIGINAL_NODE,
                terminal_state=TERMINAL_CONTINUE,
                compensations_used=self.compensation_count,
            )
            self.terminal_state = decision['terminal_state']
            return self._record(decision, role_id=role_id)

        terminal_map = {
            GAP_CAPABILITY_GAP: TERMINAL_STOPPED_CAPABILITY_GAP,
            GAP_LOCAL_SYMBOL_GAP: TERMINAL_STOPPED_MAX_COMPENSATIONS,
            GAP_VERIFICATION_GAP: TERMINAL_STOPPED_VERIFICATION_GAP,
            GAP_MISSING_REQUIREMENT: TERMINAL_STOPPED_MISSING_REQUIREMENT,
            GAP_MISSING_FACT: TERMINAL_STOPPED_MISSING_FACT,
        }
        terminal = terminal_map.get(category, TERMINAL_STOPPED_MAX_COMPENSATIONS)
        if self.compensation_count >= self.max_compensations and category in _COMPENSABLE_CATEGORIES:
            terminal = TERMINAL_STOPPED_MAX_COMPENSATIONS
        decision.update(
            action=ACTION_STOP,
            terminal_state=terminal,
            reason_code='COMPENSATION_EXHAUSTED',
        )
        self.terminal_state = decision['terminal_state']
        return self._record(decision, role_id=role_id)

    def _record(self, decision, *, role_id):
        decision['role_id'] = role_id
        decision['kind'] = DECISION_KIND
        decision['decision_digest'] = digest(decision)
        public(decision)
        if self.store is not None and self.run_id:
            index = len(self.decisions) + 1
            record_id = f'{DECISION_KIND}:{self.run_id}:{self.node_id or "node"}:{index}'
            try:
                self.store.append('raw', record_id, decision)
            except Exception:
                pass
        self.decisions.append(copy.deepcopy(decision))
        return copy.deepcopy(decision)

    def summary(self):
        categories = Counter(d.get('category') for d in self.decisions)
        actions = Counter(d.get('action') for d in self.decisions)
        terminals = Counter(d.get('terminal_state') for d in self.decisions)
        return dict(
            version=VERSION,
            decisions=len(self.decisions),
            compensations_used=self.compensation_count,
            infra_retries=self.infra_retries,
            calls_used=self.used_calls,
            tokens_used=self.used_tokens,
            by_category=dict(sorted(categories.items())),
            by_action=dict(sorted(actions.items())),
            by_terminal=dict(sorted(terminals.items())),
            model_claim_rejections=sum(1 for d in self.decisions if d.get('model_claim_rejected')),
            runtime_confirmed=sum(1 for d in self.decisions if d.get('confirmed_by_runtime')),
            duplicate_detections=sum(1 for d in self.decisions if d.get('duplicate_detected')),
            terminal_state=self.terminal_state,
            training_eligible=False,
        )


__all__ = [
    'GAP_CATEGORIES_SIX',
    'GAP_MISSING_REQUIREMENT', 'GAP_MISSING_FACT', 'GAP_CAPABILITY_GAP',
    'GAP_LOCAL_SYMBOL_GAP', 'GAP_VERIFICATION_GAP', 'GAP_INFRA_FAILURE',
    'ACTION_RETURN_ORIGINAL_NODE', 'ACTION_UPWARD_ASK_USER', 'ACTION_FETCH_FACT',
    'ACTION_PROPOSE_LOCAL_IMPLEMENTATION', 'ACTION_VERIFY_OR_REPAIR',
    'ACTION_BOUNDED_RETRY', 'ACTION_STOP',
    'TERMINAL_CONTINUE', 'TERMINAL_STOPPED_MISSING_REQUIREMENT',
    'TERMINAL_STOPPED_MISSING_FACT', 'TERMINAL_STOPPED_CAPABILITY_GAP',
    'TERMINAL_STOPPED_VERIFICATION_GAP', 'TERMINAL_STOPPED_DUPLICATE_GAP',
    'TERMINAL_STOPPED_MAX_COMPENSATIONS', 'TERMINAL_STOPPED_CALL_BUDGET',
    'TERMINAL_STOPPED_TOKEN_BUDGET', 'TERMINAL_STOPPED_INFRA_FAILURE',
    'TERMINAL_RETRY_INFRA_FAILURE', 'TERMINAL_BLOCKED_UNSAFE',
    'inspect_gap_message', 'gather_runtime_evidence', 'classify_gap',
    'gap_fingerprint', 'GapCompensationController',
]
