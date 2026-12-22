"""Zero-API attribution over the persisted L2 ablation Stores.

This module reads the SQLite-backed Stores left by ``l2_ablation`` and emits a
structured, sanitized attribution report.  It never constructs a model client,
never performs network I/O, and never persists raw prompt/response prose: only
counts, lengths, digests, identifiers, enums and derived classification signals
leave the process.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Mapping

from .common.schema import digest
from . import gap_compensation as gaps
from .common.storage import SECRET, Store

ATTRIBUTION_VERSION = 'l2-ablation-attribution-v1'
ARMS = ('A', 'B', 'C')
CATEGORY_LABELS = {
    'TRANSPORT_TIMEOUT': '传输超时/传输故障',
    'REAL_MISSING': '真实缺失',
    'EXPRESSION_LIMITATION': '表达限制',
    'SYMBOL_LIMITATION': '符号限制',
    'CANDIDATE_INSUFFICIENCY': '候选不足',
}
_PRIMARY_ORDER = ('REAL_MISSING', 'SYMBOL_LIMITATION', 'CANDIDATE_INSUFFICIENCY',
                  'EXPRESSION_LIMITATION', 'TRANSPORT_TIMEOUT')
_FORBIDDEN_KEYS = {
    'api_key', 'password', 'authorization', 'access_token', 'private_key',
    'oracle_cases', 'hidden_tests', 'reference_implementation', 'expected_results',
    'oracle_ref',
}
_RESULT_TOKEN = re.compile(r'(?<![a-z0-9_])result(?![a-z0-9_])')


def _length(value):
    if isinstance(value, str):
        return len(value)
    return 0


def _strings(value):
    if isinstance(value, Mapping):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, str):
        yield value


def _count_terms(text, terms):
    return sum(text.count(term.casefold()) for term in terms)


def _safe_scalar(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:128]
    return type(value).__name__


def _short_error_type(error):
    if isinstance(error, Mapping):
        value = error.get('error_type') or error.get('type')
        if isinstance(value, str) and value:
            return value[:128]
    return None


def _error_keyword_flags(error):
    text = ' '.join(_strings(error)).casefold()
    return {
        'transport_observed': 'transport' in text or 'providercallerror' in text,
        'timeout_observed': any(term in text for term in ('timeout', 'timed out', 'readtimeout')),
        'connection_observed': any(term in text for term in ('connect', 'connection reset', 'network')),
        'rate_limit_observed': '429' in text or 'rate limit' in text,
        'error_text_length': len(text),
    }


def _schema_summary(projection):
    """Summarize the L2 response schema without storing the whole schema."""
    from . import layered_harness as layered
    try:
        document = layered.role_output_schema('L2', projection=projection)
    except Exception as error:  # pragma: no cover - defensive for old/corrupt Stores
        return dict(available=False, error_type=type(error).__name__)
    branches = []
    for branch in document.get('oneOf', []):
        kind = ((branch.get('properties') or {}).get('kind') or {}).get('const')
        if isinstance(kind, str):
            branches.append(kind)
    defs = document.get('$defs') or {}
    ref_variants = [row.get('properties', {}).get('ref') for row in
                    (defs.get('expression') or {}).get('oneOf', [])
                    if isinstance(row, Mapping)]
    ref_enums = [variant.get('enum') for variant in ref_variants
                 if isinstance(variant, Mapping) and isinstance(variant.get('enum'), list)]
    bir_symbols = list(ref_enums[0]) if ref_enums else []
    bind_enum, plan_enum = None, None
    for branch in document.get('oneOf', []):
        props = branch.get('properties') or {}
        kind = (props.get('kind') or {}).get('const')
        if kind == 'l2_primitive_bind':
            primitive = props.get('primitive') or {}
            bind_enum = primitive.get('enum') if isinstance(primitive.get('enum'), list) else None
        if kind == 'l2_primitive_plan':
            step = ((((props.get('plan') or {}).get('properties') or {}).get('steps') or {})
                    .get('items') or {})
            primitive = ((step.get('properties') or {}).get('primitive') or {})
            plan_enum = primitive.get('enum') if isinstance(primitive.get('enum'), list) else None
    return dict(
        available=True,
        branches=branches,
        bir_symbol_count=len(bir_symbols),
        bir_symbols=bir_symbols,
        primitive_bind_enum=bind_enum,
        primitive_plan_enum=plan_enum,
        allows_bir=True if 'bir_body' in branches else False,
        allows_bind=True if 'l2_primitive_bind' in branches else False,
        allows_plan=True if 'l2_primitive_plan' in branches else False,
        allows_gap=True if 'l2_need_context' in branches else False,
    )


def _claimed_l2_categories(text, local_mentions, expression_mentions,
                           primitive_mentions, zero_primitives, gap):
    """Model-only category hypotheses; never runtime confirmation."""
    categories = []
    if local_mentions or (any(term in text for term in ('局部变量', '局部符号', 'local variable', 'local symbol'))):
        categories.append('SYMBOL_LIMITATION')
    if expression_mentions:
        categories.append('EXPRESSION_LIMITATION')
    if primitive_mentions or (zero_primitives and any(term in text for term in ('primitive', '能力', '候选', 'capability'))):
        categories.append('CANDIDATE_INSUFFICIENCY')
    if any(term in text for term in ('timeout', 'timed out', '超时', '429', 'transport', '连接')):
        categories.append('TRANSPORT_TIMEOUT')
    if (isinstance(gap, Mapping) and gap.get('category') in {'CONTRACT', 'CONTEXT'}
            and any(term in text for term in ('需求', 'requirement', '用户', 'user', '未指定',
                                              'missing requirement', '缺少需求', '缺需求'))):
        categories.append('REAL_MISSING')
    if not categories:
        categories.append('EXPRESSION_LIMITATION')
    return categories


def _confirmed_l2_evidence(gap, projection, l1, runtime_evidence=None):
    """Runtime confirmation derived only from trusted evidence, never model prose."""
    l1 = l1 if isinstance(l1, Mapping) else {}
    projection = projection if isinstance(projection, Mapping) else {}
    basis = []
    categories = []
    event_category = None
    event_route = None
    if runtime_evidence is not None and isinstance(runtime_evidence, Mapping):
        if runtime_evidence.get('confirmed_by_runtime') is True:
            basis.append('persisted_runtime_decision')
            ev_cat = runtime_evidence.get('category')
            if ev_cat in gaps.GAP_CATEGORIES_SIX:
                event_category = ev_cat
                if ev_cat in {gaps.GAP_MISSING_FACT, gaps.GAP_MISSING_REQUIREMENT}:
                    categories.append('REAL_MISSING')
        if runtime_evidence.get('runtime_error'):
            categories.append('TRANSPORT_TIMEOUT')
            basis.append('runtime_error')
    evidence_index = l1.get('evidence_index') if isinstance(l1.get('evidence_index'), Mapping) else None
    missing_projection_parts = [field for field in ('node_id', 'task', 'bcs') if not projection.get(field)]
    if missing_projection_parts:
        categories.append('REAL_MISSING')
        basis.append('missing_projection_part')
    if evidence_index is not None:
        try:
            evidence = gaps.gather_runtime_evidence(
                role_id='L2', projection=projection, l1_content=l1,
                task_meta={'specified': True}, evidence_index=evidence_index)
            claim = gap if isinstance(gap, Mapping) else {}
            event = gaps.decide_gap(evidence, claim)
            event_category = event.get('category')
            event_route = event.get('route')
            if event_category in {gaps.GAP_MISSING_FACT, gaps.GAP_MISSING_REQUIREMENT}:
                categories.append('REAL_MISSING')
                basis.append('trusted_evidence_index')
            if evidence.get('conflicts'):
                categories.append('REAL_MISSING')
                basis.append('trusted_conflict')
            if (event_category in {gaps.GAP_CAPABILITY_GAP} and
                    event.get('reason') in {'noBinding', 'missingTool', 'mappingOutOfDomain'}):
                categories.append('CANDIDATE_INSUFFICIENCY')
                basis.append('trusted_capability_event')
        except Exception as error:  # pragma: no cover - defensive for old/corrupt Stores
            basis.append('evidence_error:' + type(error).__name__)
    # Legacy blocking holes are model claims, not trusted confirmation, unless
    # an evidence index above confirmed absence.  Keep this fact explicit.
    holes = l1.get('holes') if isinstance(l1.get('holes'), list) else []
    blocking = [row for row in holes if isinstance(row, Mapping) and row.get('blocking') is True]
    if blocking and not basis:
        basis.append('model_blocking_holes_only_unconfirmed')
    return dict(
        categories=list(dict.fromkeys(categories)),
        confirmed_by_runtime=bool(categories),
        event_category=event_category,
        event_route=event_route,
        basis=basis,
    )


def classify_l2_gap(gap, *, projection, l1=None, runtime_evidence=None):
    """Classify one L2 INFORMATION/NEED_CONTEXT gap using structured signals.

    Raw gap prose is inspected only in memory for phrase-presence counts and is
    never returned.  Each category is an attribution hypothesis supported by
    persisted structured evidence; it is not an independently ablated cause.
    """
    gap = gap if isinstance(gap, Mapping) else {}
    projection = projection if isinstance(projection, Mapping) else {}
    parts = [gap.get('description') or '']
    parts.extend(str(item) for item in (gap.get('missing') or []))
    parts.extend(str(item) for item in (gap.get('evidence') or []))
    text = ' '.join(parts).casefold()

    local_terms = ('局部变量', '局部符号', '局部逻辑', 'local variable', 'local symbol')
    expression_terms = ('bir', '表达', 'expression', '语句', 'statement', '无法表达', '不能表达')
    primitive_terms = ('primitive', '能力', '候选', 'capability')
    operation_terms = ('操作', 'operator')
    symbol_terms = ('符号', 'symbol')
    local_mentions = _count_terms(text, local_terms)
    expression_mentions = _count_terms(text, expression_terms)
    primitive_mentions = _count_terms(text, primitive_terms)
    operation_mentions = _count_terms(text, operation_terms)
    symbol_mentions = _count_terms(text, symbol_terms)
    result_token = bool(_RESULT_TOKEN.search(text)) and any(
        term in text for term in ('变量', '局部', 'symbol', 'local'))
    projection_task = str(projection.get('task') or '')
    legacy_result_only_hint = ('只使用' in projection_task and 'result' in projection_task)
    primitives = projection.get('primitives') if isinstance(projection.get('primitives'), list) else []
    zero_primitives = not primitives

    l1 = l1 if isinstance(l1, Mapping) else {}
    holes = l1.get('holes') if isinstance(l1.get('holes'), list) else []
    blocking_holes = [row for row in holes if isinstance(row, Mapping) and row.get('blocking') is True]
    missing_projection_parts = [
        field for field in ('node_id', 'task', 'bcs')
        if not projection.get(field)
    ]
    runtime_real_missing = bool(blocking_holes or missing_projection_parts)

    scores = {
        'REAL_MISSING': 10 if runtime_real_missing else 0,
        'SYMBOL_LIMITATION': (3 * local_mentions
                              + (2 if result_token else 0)
                              + (3 if legacy_result_only_hint and result_token else 0)
                              + symbol_mentions),
        'EXPRESSION_LIMITATION': expression_mentions + (2 if ('无法表达' in text or '不能表达' in text) else 0),
        'CANDIDATE_INSUFFICIENCY': (2 * primitive_mentions
                                    + (3 if zero_primitives and primitive_mentions else 0)),
        'TRANSPORT_TIMEOUT': 0,
    }
    categories = []
    if runtime_real_missing:
        categories.append('REAL_MISSING')
    if scores['EXPRESSION_LIMITATION'] > 0:
        categories.append('EXPRESSION_LIMITATION')
    if scores['SYMBOL_LIMITATION'] > 0 and (local_mentions or (legacy_result_only_hint and result_token)):
        categories.append('SYMBOL_LIMITATION')
    if zero_primitives and (primitive_mentions > 0 or not categories):
        categories.append('CANDIDATE_INSUFFICIENCY')
    if not categories:
        categories.append('EXPRESSION_LIMITATION')
    primary = max(categories, key=lambda name: (scores.get(name, 0), -_PRIMARY_ORDER.index(name)))

    evidence_codes = [
        'L1_BLOCKING_HOLES_OBSERVED' if blocking_holes else 'L1_NO_BLOCKING_HOLES',
        'TASK_TEXT_PRESENT' if projection_task else 'TASK_TEXT_MISSING',
        'ZERO_PRIMITIVE_CANDIDATES' if zero_primitives else 'HAS_PRIMITIVE_CANDIDATES',
        'PROJECTION_HAS_LEGACY_RESULT_ONLY_HINT' if legacy_result_only_hint else 'NO_LEGACY_RESULT_ONLY_HINT',
    ]
    if expression_mentions:
        evidence_codes.append('GAP_MENTIONS_BIR_OR_EXPRESSION')
    if primitive_mentions:
        evidence_codes.append('GAP_MENTIONS_PRIMITIVE_OR_CAPABILITY')
    if local_mentions or result_token:
        evidence_codes.append('GAP_MENTIONS_LOCAL_VARIABLE_OR_SYMBOL_RESTRICTION')
    if not runtime_real_missing:
        evidence_codes.append('NO_RUNTIME_EVIDENCE_OF_MISSING_PROJECTION_FACT')

    claimed_categories = _claimed_l2_categories(
        text, local_mentions, expression_mentions, primitive_mentions,
        zero_primitives, gap)
    claimed_primary = max(
        claimed_categories,
        key=lambda name: (scores.get(name, 0) if name != 'REAL_MISSING' else 1,
                          -_PRIMARY_ORDER.index(name)))
    confirmed = _confirmed_l2_evidence(
        gap, projection, l1, runtime_evidence=runtime_evidence)
    return dict(
        primary_category=primary,
        primary_label=CATEGORY_LABELS[primary],
        categories=categories,
        category_labels=[CATEGORY_LABELS[name] for name in categories],
        claimed=dict(
            primary_category=claimed_primary,
            primary_label=CATEGORY_LABELS[claimed_primary],
            categories=claimed_categories,
            source='model_gap_prose',
        ),
        confirmed=dict(
            primary_category=(confirmed['categories'][0] if confirmed['categories'] else None),
            primary_label=(CATEGORY_LABELS[confirmed['categories'][0]]
                           if confirmed['categories'] else None),
            confirmed_by_runtime=confirmed['confirmed_by_runtime'],
            categories=confirmed['categories'],
            basis=confirmed['basis'],
            event_category=confirmed['event_category'],
            event_route=confirmed['event_route'],
        ),
        signal_scores=scores,
        signals=dict(
            local_mention_count=local_mentions,
            expression_mention_count=expression_mentions,
            primitive_mention_count=primitive_mentions,
            operation_mention_count=operation_mentions,
            symbol_mention_count=symbol_mentions,
            result_token_in_local_context=result_token,
            legacy_result_only_hint=legacy_result_only_hint,
            zero_primitive_candidates=zero_primitives,
            runtime_real_missing=runtime_real_missing,
            trusted_runtime_real_missing=confirmed['confirmed_by_runtime'],
        ),
        evidence_codes=evidence_codes,
    )


def _transport_classification(*, retries, calls, route):
    retry_reasons = [row.get('retry_reason') for row in retries if isinstance(row.get('retry_reason'), str)]
    error_types = [row.get('error_type') for row in retries if isinstance(row.get('error_type'), str)]
    timeout_observed = False
    transport_observed = bool(retry_reasons or error_types)
    for call in calls:
        flags = _error_keyword_flags(call.get('error'))
        timeout_observed = timeout_observed or flags['timeout_observed']
        transport_observed = transport_observed or flags['transport_observed']
    for row in retries:
        flags = _error_keyword_flags(row.get('error'))
        timeout_observed = timeout_observed or flags['timeout_observed']
        transport_observed = transport_observed or flags['transport_observed']
    evidence_codes = []
    if 'ProviderCallError' in error_types:
        evidence_codes.append('PROVIDER_CALL_ERROR')
    if retry_reasons and set(retry_reasons) == {'transport'}:
        evidence_codes.append('TRANSPORT_RETRIES_EXHAUSTED')
    if route and route.get('route') == 'ENVIRONMENT_REPORT_ONLY':
        evidence_codes.append('ENVIRONMENT_REPORT_ONLY')
    if not timeout_observed:
        evidence_codes.append('STORE_CONFIRMS_TRANSPORT_ONLY')
    return dict(
        primary_category='TRANSPORT_TIMEOUT',
        primary_label=CATEGORY_LABELS['TRANSPORT_TIMEOUT'],
        categories=['TRANSPORT_TIMEOUT'],
        category_labels=[CATEGORY_LABELS['TRANSPORT_TIMEOUT']],
        claimed=dict(primary_category=None, primary_label=None, categories=[],
                     source='not_a_model_gap_claim'),
        confirmed=dict(primary_category='TRANSPORT_TIMEOUT',
                       primary_label=CATEGORY_LABELS['TRANSPORT_TIMEOUT'],
                       confirmed_by_runtime=True,
                       categories=['TRANSPORT_TIMEOUT'],
                       basis=['runtime_transport_or_timeout'],
                       event_category=gaps.GAP_INFRA_FAILURE,
                       event_route='RETRY' if timeout_observed else 'STOP'),
        signal_scores={'TRANSPORT_TIMEOUT': 10},
        signals=dict(transport_observed=transport_observed,
                     timeout_literal_observed=timeout_observed,
                     retry_count=len(retries),
                     error_types=error_types,
                     retry_reasons=retry_reasons),
        evidence_codes=evidence_codes,
    )


def _gap_summary(gap):
    gap = gap if isinstance(gap, Mapping) else {}
    missing = gap.get('missing') if isinstance(gap.get('missing'), list) else []
    evidence = gap.get('evidence') if isinstance(gap.get('evidence'), list) else []
    return dict(
        category=gap.get('category'),
        status=gap.get('status'),
        needed_from=gap.get('needed_from'),
        description_length=_length(gap.get('description')),
        missing_count=len(missing),
        missing_lengths=[_length(item) for item in missing],
        evidence_count=len(evidence),
        evidence_lengths=[_length(item) for item in evidence],
    )


def _projection_summary(projection, trajectory=None):
    projection = projection if isinstance(projection, Mapping) else {}
    bcs = projection.get('bcs') if isinstance(projection.get('bcs'), Mapping) else {}
    upstream = projection.get('upstream') if isinstance(projection.get('upstream'), Mapping) else {}
    upstream_message = upstream.get('message') if isinstance(upstream.get('message'), Mapping) else {}
    upstream_holes = upstream_message.get('holes') if isinstance(upstream_message.get('holes'), list) else []
    symbols = bcs.get('symbols') if isinstance(bcs.get('symbols'), list) else []
    primitives = projection.get('primitives') if isinstance(projection.get('primitives'), list) else []
    summary = dict(
        keys=sorted(projection),
        task_length=_length(projection.get('task')),
        constraints_count=len(projection.get('constraints') or []) if isinstance(projection.get('constraints'), list) else 0,
        bcs_function=bcs.get('function') if isinstance(bcs.get('function'), str) else None,
        bcs_symbol_count=len(symbols),
        bcs_symbols=[symbol for symbol in symbols if isinstance(symbol, str)],
        primitives=[item for item in primitives if isinstance(item, str)],
        primitives_count=len(primitives),
        upstream_present=bool(upstream),
        upstream_from_role=upstream.get('from_role'),
        upstream_message_kind=upstream_message.get('kind'),
        upstream_holes_count=len(upstream_holes),
        legacy_result_only_hint=('只使用' in str(projection.get('task') or '')
                                 and 'result' in str(projection.get('task') or '')),
    )
    if trajectory is not None:
        summary['projection_digest'] = trajectory.get('projection_digest')
        summary['schema_digest'] = trajectory.get('schema_digest')
    return summary


def _message_summary(role, message):
    if not isinstance(message, Mapping):
        return dict(present=False)
    kind = message.get('kind')
    summary = dict(present=True, kind=kind, target=message.get('target'))
    if role == 'L1':
        goal = message.get('goal') if isinstance(message.get('goal'), Mapping) else {}
        contract = message.get('contract') if isinstance(message.get('contract'), Mapping) else {}
        holes = message.get('holes') if isinstance(message.get('holes'), list) else []
        summary.update(
            holes_count=len(holes),
            blocking_holes_count=sum(1 for row in holes if isinstance(row, Mapping) and row.get('blocking') is True),
            goal_statement_length=_length(goal.get('statement')),
            goal_obligations_count=len(goal.get('obligations') or []) if isinstance(goal.get('obligations'), list) else 0,
            contract_inputs_count=len(contract.get('inputs') or []) if isinstance(contract.get('inputs'), list) else 0,
            contract_output_type=contract.get('output') if isinstance(contract.get('output'), Mapping) else None,
            contract_requires_count=len(contract.get('requires') or []) if isinstance(contract.get('requires'), list) else 0,
            contract_ensures_count=len(contract.get('ensures') or []) if isinstance(contract.get('ensures'), list) else 0,
            contract_effects_count=len(contract.get('effects') or []) if isinstance(contract.get('effects'), list) else 0,
        )
    elif role == 'L2' and kind == 'l2_need_context':
        summary.update(status=message.get('status'), gap=_gap_summary(message.get('gap')))
    elif role == 'L3' and kind == 'l3_local_edit':
        summary.update(
            mode=message.get('mode'),
            path=message.get('path') if isinstance(message.get('path'), str) else None,
            replacement_length=_length(message.get('replacement')),
            original_length=_length(message.get('original')),
            prefix_length=_length(message.get('prefix')),
            suffix_length=_length(message.get('suffix')),
            base_hash_present=isinstance(message.get('base_hash'), str),
        )
    return summary


def _call_summary(row):
    error = row.get('error')
    return dict(
        task_id=row.get('task_id'),
        layer=row.get('layer'),
        attempt=row.get('attempt'),
        call_kind=row.get('call_kind'),
        status=row.get('status'),
        outcome=row.get('outcome'),
        completed=row.get('completed'),
        error_type=_short_error_type(error),
        error_length=_length(error.get('reason')) if isinstance(error, Mapping) else 0,
        error_keywords=_error_keyword_flags(error) if error else None,
        prompt_tokens=row.get('prompt_tokens'),
        completion_tokens=row.get('completion_tokens'),
        total_tokens=row.get('total_tokens'),
        duration_ms=row.get('duration_ms'),
        training_eligible=row.get('training_eligible'),
    )


def _trajectory_summary(store, row):
    projection = store.read(row['projection_ref']) if row.get('projection_ref') else {}
    message = store.read(row['message_ref']) if row.get('message_ref') else None
    role = row.get('role')
    result = dict(
        role=role,
        layer_index=row.get('layer_index'),
        attempt=row.get('attempt'),
        call_kind=row.get('call_kind'),
        status=row.get('status'),
        transport=row.get('transport'),
        adaptation=row.get('adaptation'),
        training_eligible=row.get('training_eligible'),
        invocation_id=row.get('invocation_id'),
        projection=_projection_summary(projection, row),
        message=_message_summary(role, message),
        error_type=_short_error_type(row.get('error')),
        error_length=_length(row.get('error', {}).get('reason')) if isinstance(row.get('error'), Mapping) else 0,
    )
    if role == 'L2' and projection:
        result['projection']['schema_summary'] = _schema_summary(projection)
    return result


def _arm_store_summary(arm, store_root):
    arm_root = Path(store_root) / arm
    if not (arm_root / 'index.sqlite').is_file():
        return dict(available=False, records=0, artifacts=0)
    store = Store(arm_root)
    records = store.records('raw')
    artifact_dir = arm_root / 'artifacts'
    artifacts = len(list(artifact_dir.glob('*.json'))) if artifact_dir.is_dir() else 0
    return dict(available=True, records=len(records), artifacts=artifacts, store=store, raw=records)


def _collect_arm(arm, store_info):
    if not store_info.get('available'):
        return dict(observed_tasks=[], repair_records=[], counts=dict(records=0, artifacts=0))
    store = store_info['store']
    raw = store_info['raw']
    trajectories = [row for row in raw if row.get('kind') == 'layered-role-trajectory']
    calls = [row for row in raw if row.get('kind') == 'trace-ledger-call']
    retries = [row for row in raw if row.get('kind') == 'l2-ablation-retry-attempt']
    routes = [row for row in raw if row.get('kind') == 'layered-failure-route']
    handoffs = [row for row in raw if row.get('kind') == 'layered-handoff']
    repair_items = [row for row in raw if row.get('kind') == 'teacher-repair-item']
    repair_results = [row for row in raw if row.get('kind') == 'layered-contrast-repair-result']

    task_ids = sorted({row.get('node_id') for row in trajectories if isinstance(row.get('node_id'), str)}
                      | {row.get('task_id') for row in calls if isinstance(row.get('task_id'), str)}
                      | {row.get('task_id') for row in routes if isinstance(row.get('task_id'), str)})
    observed = []
    for task_id in task_ids:
        task_traj = [row for row in trajectories if row.get('node_id') == task_id]
        task_calls = [row for row in calls if row.get('task_id') == task_id]
        task_retries = [row for row in retries if row.get('task_id') == task_id]
        task_routes = [row for row in routes if row.get('task_id') == task_id]
        task_handoffs = [row for row in handoffs if row.get('node_id') == task_id]
        task_summ = sorted(
            [_trajectory_summary(store, row) for row in task_traj],
            key=lambda row: (row.get('layer_index') or 0, row.get('attempt') or 0,
                             row.get('call_kind') or ''),
        )
        call_summ = [_call_summary(row) for row in task_calls]
        route_summ = [dict(layer=row.get('layer'), category=row.get('category'),
                           outcome_status=row.get('outcome_status'), route=row.get('route'),
                           repair_attempted=row.get('repair_attempted'),
                           repair_status=row.get('repair_status'),
                           repair_allowed=row.get('repair_allowed'),
                           revalidated=row.get('revalidated'),
                           training_eligible=row.get('training_eligible'))
                      for row in task_routes]
        retry_summ = [dict(layer=row.get('layer'), retry_index=row.get('retry_index'),
                           error_type=row.get('error_type'), retry_reason=row.get('retry_reason'),
                           backoff_seconds=row.get('backoff_seconds'),
                           error_keywords=_error_keyword_flags(row.get('error')))
                      for row in task_retries]
        handoff_summ = [dict(from_role=row.get('from_role'), to_role=row.get('to_role'),
                             handoff_kind=row.get('handoff_kind'),
                             gap=_gap_summary(row.get('gap')) if isinstance(row.get('gap'), Mapping) else None)
                        for row in task_handoffs]
        entry = dict(task_id=task_id, trajectories=task_summ, calls=call_summ,
                     retries=retry_summ, routes=route_summ, handoffs=handoff_summ,
                     observed_roles=[row['role'] for row in task_summ])
        if arm == 'C':
            l1_traj = next((row for row in task_summ if row['role'] == 'L1'), None)
            l2_traj = next((row for row in task_summ if row['role'] == 'L2'), None)
            infra_route = next((row for row in route_summ
                                if row.get('category') == 'ENVIRONMENT_INFRASTRUCTURE'), None)
            if l2_traj and isinstance((l2_traj.get('message') or {}).get('gap'), Mapping):
                raw_gap = None
                for row in task_traj:
                    if row.get('role') == 'L2' and row.get('message_ref'):
                        raw_message = store.read(row['message_ref'])
                        if isinstance(raw_message, Mapping) and isinstance(raw_message.get('gap'), Mapping):
                            raw_gap = raw_message['gap']
                            break
                l1_message = None
                for row in task_traj:
                    if row.get('role') == 'L1' and row.get('message_ref'):
                        l1_message = store.read(row['message_ref'])
                        break
                projection = store.read(next(row['projection_ref'] for row in task_traj
                                             if row.get('role') == 'L2' and row.get('projection_ref')))
                entry['classification'] = classify_l2_gap(raw_gap, projection=projection, l1=l1_message)
                entry['gap_summary'] = _gap_summary(raw_gap)
            elif infra_route or any(row.get('layer') == 'L2' and row.get('status') == 'INFRASTRUCTURE_ERROR'
                                    for row in call_summ):
                entry['classification'] = _transport_classification(
                    retries=task_retries, calls=task_calls, route=infra_route)
                entry['transport_summary'] = dict(
                    retries=retry_summ,
                    calls=[row for row in call_summ if row.get('layer') == 'L2'],
                    route=infra_route,
                    l2_message_present=bool(l2_traj and (l2_traj.get('message') or {}).get('present')),
                )
        if arm == 'B':
            failure_route = next((row for row in route_summ
                                  if row.get('category') == 'BUSINESS_SEMANTIC'), None)
            if failure_route:
                item = next((row for row in repair_items
                             if str(row.get('task_id') or '').startswith(task_id)), None)
                item_id = (item or {}).get('item_id')
                result = next((row for row in repair_results
                               if item_id is not None and row.get('item_id') == item_id), None)
                if result is None and len(repair_results) == 1:
                    result = repair_results[0]
                failure = (item or {}).get('failure') if isinstance((item or {}).get('failure'), Mapping) else {}
                verification = failure.get('verification') if isinstance(failure.get('verification'), Mapping) else {}
                details = failure.get('details') if isinstance(failure.get('details'), Mapping) else {}
                entry['b_unique_failure'] = dict(
                    route=failure_route,
                    failure_category=failure.get('category'),
                    failure_error_type=failure.get('error_type'),
                    failure_stage=failure.get('stage'),
                    verification_status=verification.get('status'),
                    verification_executed=verification.get('executed'),
                    passed_count=details.get('passed_count'),
                    failed_count=details.get('failed_count'),
                    total_count=details.get('total_count'),
                    repair_candidate=dict(
                        status=(result or {}).get('status'),
                        verified=(result or {}).get('verified'),
                        training_eligible=(result or {}).get('training_eligible'),
                        failure_category=(((result or {}).get('failure') or {}).get('category')),
                        failure_error_type=(((result or {}).get('failure') or {}).get('error_type')),
                        failure_reason_length=_length(((result or {}).get('failure') or {}).get('reason')),
                    ) if result else None,
                    repair_item_present=bool(item),
                    repair_item_mode=(item or {}).get('mode'),
                    repair_item_initial_status=(item or {}).get('initial_status'),
                    repair_item_category=(item or {}).get('category'),
                )
        observed.append(entry)

    counts = dict(
        records=store_info.get('records', 0),
        artifacts=store_info.get('artifacts', 0),
        trajectories=len(trajectories),
        calls=len(calls),
        retries=len(retries),
        routes=len(routes),
        handoffs=len(handoffs),
        repair_items=len(repair_items),
        repair_results=len(repair_results),
        l2_gaps=sum(1 for task in observed if isinstance(task.get('classification'), Mapping)
                    and task['classification'].get('primary_category') != 'TRANSPORT_TIMEOUT'),
        transport_failures=sum(1 for task in observed if isinstance(task.get('classification'), Mapping)
                               and task['classification'].get('primary_category') == 'TRANSPORT_TIMEOUT'),
        business_failures=sum(1 for task in observed if task.get('b_unique_failure')),
        model_claimed_gaps=sum(1 for task in observed
                               if isinstance(task.get('classification'), Mapping)
                               and (task['classification'].get('claimed') or {}).get('categories')),
        runtime_confirmed_gaps=sum(1 for task in observed
                                   if isinstance(task.get('classification'), Mapping)
                                   and (task['classification'].get('confirmed') or {}).get('confirmed_by_runtime')),
    )
    return dict(observed_tasks=observed, counts=counts)


def _sanitize_guard(value, path='root'):
    """Defense-in-depth check that no raw prose or secret-like value escaped."""
    if isinstance(value, Mapping):
        for key, child in value.items():
            if str(key).lower() in _FORBIDDEN_KEYS:
                raise ValueError(f'forbidden attribution key at {path}: {key}')
            _sanitize_guard(child, path + '.' + str(key))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _sanitize_guard(child, f'{path}[{index}]')
    elif isinstance(value, str):
        if len(value) > 256:
            raise ValueError(f'free-text-like string too long at {path}')
        if SECRET.search(value):
            raise ValueError(f'secret-like string rejected at {path}')
    return value


def extract_l2_attribution(store_root):
    """Extract sanitized attribution for A/B/C Stores; never calls a model."""
    store_root = Path(store_root)
    arms = {arm: _arm_store_summary(arm, store_root) for arm in ARMS}
    available = all(info.get('available') for info in arms.values())
    result = dict(
        version=ATTRIBUTION_VERSION,
        status='AVAILABLE' if available else 'PARTIAL_OR_MISSING',
        store_root=str(store_root),
        goal_constraints_untouched=True,
        api_calls_made=0,
        training_eligible=False,
        arms={},
    )
    for arm in ARMS:
        info = arms[arm]
        collected = _collect_arm(arm, info)
        result['arms'][arm] = dict(
            available=info.get('available', False),
            records=info.get('records', 0),
            artifacts=info.get('artifacts', 0),
            observed_tasks=collected['observed_tasks'],
            counts=collected['counts'],
        )
    primary, multilabel = Counter(), Counter()
    claimed_counts, confirmed_counts = Counter(), Counter()
    claimed_tasks = confirmed_tasks = 0
    tasks_by_arm = {}
    for arm in ARMS:
        tasks_by_arm[arm] = {row['task_id']: row for row in result['arms'][arm]['observed_tasks']}
        for row in result['arms'][arm]['observed_tasks']:
            classification = row.get('classification')
            if isinstance(classification, Mapping):
                primary[classification['primary_category']] += 1
                multilabel.update(classification.get('categories') or [])
                claimed = classification.get('claimed') or {}
                confirmed = classification.get('confirmed') or {}
                if claimed.get('categories'):
                    claimed_tasks += 1
                    claimed_counts.update(claimed.get('categories') or [])
                if confirmed.get('confirmed_by_runtime'):
                    confirmed_tasks += 1
                    confirmed_counts.update(confirmed.get('categories') or [])
    category_order = ('TRANSPORT_TIMEOUT', 'REAL_MISSING', 'EXPRESSION_LIMITATION',
                      'SYMBOL_LIMITATION', 'CANDIDATE_INSUFFICIENCY')
    result['classification_summary'] = dict(
        primary=[dict(category=name, label=CATEGORY_LABELS[name], count=primary.get(name, 0))
                 for name in category_order],
        multi_label=[dict(category=name, label=CATEGORY_LABELS[name], count=multilabel.get(name, 0))
                     for name in category_order],
        claimed=[dict(category=name, label=CATEGORY_LABELS[name],
                      count=claimed_counts.get(name, 0)) for name in category_order],
        confirmed=[dict(category=name, label=CATEGORY_LABELS[name],
                        count=confirmed_counts.get(name, 0)) for name in category_order],
        claimed_tasks=claimed_tasks,
        confirmed_tasks=confirmed_tasks,
        separation_policy=('claimed = model gap prose signals; confirmed = trusted evidence/'
                           'persisted runtime decision only; legacy primary/multi_label kept for compatibility'),
        classification_basis='persisted Store fields + structured keyword-presence signals; not an independent causal ablation',
    )
    b_unique = []
    for task_id, row in sorted(tasks_by_arm.get('B', {}).items()):
        if row.get('b_unique_failure'):
            b_unique.append(dict(task_id=task_id, **row['b_unique_failure']))
    result['b_unique_failure'] = b_unique
    c_transport = []
    for task_id, row in sorted(tasks_by_arm.get('C', {}).items()):
        if isinstance(row.get('classification'), Mapping) and row['classification'].get('primary_category') == 'TRANSPORT_TIMEOUT':
            c_transport.append(dict(task_id=task_id, classification=row['classification'],
                                    transport_summary=row.get('transport_summary')))
    result['c_transport_failures'] = c_transport
    result['attribution_digest'] = digest({key: value for key, value in result.items()
                                           if key != 'attribution_digest'})
    return _sanitize_guard(result)


def write_l2_attribution(store_root, output_path):
    """Write sanitized attribution JSON to ``output_path`` and return the payload."""
    result = extract_l2_attribution(store_root)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
                           encoding='utf-8')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description='Extract sanitized zero-API L2 ablation attribution.')
    parser.add_argument('--store-root', required=True, help='directory containing A/B/C Stores')
    parser.add_argument('--output', required=True, help='sanitized JSON output path')
    args = parser.parse_args(argv)
    result = write_l2_attribution(args.store_root, args.output)
    print(json.dumps(dict(status=result['status'], output=args.output,
                          attribution_digest=result['attribution_digest']), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
