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

EVENT_ROUTES = ('NEXT', 'FETCH', 'ASK', 'SUGGEST', 'REPLAN', 'REPAIR', 'RETRY', 'STOP')
EVENT_TARGETS = ('L0', 'L1', 'L2', 'L3', 'Runtime', 'User')
EVENT_FIELDS = ('origin', 'node', 'resume', 'to', 'category', 'reason',
                'blocked', 'refs', 'rules', 'route')
COVERAGE_STATES = ('present', 'omitted', 'absent', 'unsearched')
ROUTING_MODE_LEGACY = 'legacy'
ROUTING_MODE_EVIDENCE = 'evidence'

ACTION_PROCEED = 'proceed'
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



def _safe_ref(value):
    """Return a public-safe short reference string, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 256:
        return None
    try:
        public(text)
    except (ValueError, TypeError):
        return None
    return text


def _safe_text(value, limit=512):
    """Return a public-safe bounded string without normalizing meaningful ids."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        public(text)
    except (ValueError, TypeError):
        return None
    return text[:limit]


def _normalize_slot_registration(slot, meta, *, default_critical=True, index_snapshot=None):
    meta = meta if isinstance(meta, dict) else {}
    critical = meta.get('critical')
    if not isinstance(critical, bool):
        critical = bool(meta.get('required')) if isinstance(meta.get('required'), bool) else default_critical
    owner = _safe_text(meta.get('owner'), 128) or _safe_text(meta.get('registered_by'), 128) or 'runtime'
    source = _safe_text(meta.get('source'), 128) or _safe_text(meta.get('origin'), 128) or 'unspecified'
    snapshot = (meta.get('snapshot') if isinstance(meta.get('snapshot'), (str, int, float, bool))
                else index_snapshot if isinstance(index_snapshot, (str, int, float, bool))
                else None)
    if isinstance(snapshot, str):
        snapshot = _safe_text(snapshot, 256)
    return slot, dict(owner=owner, critical=bool(critical), source=source, snapshot=snapshot)


def _required_slot_specs(evidence_index, task_meta):
    """Collect trusted required-slot registrations from the evidence index/task meta.

    Supported forms (all optional):
      evidence_index['required_slots'] = {'slot': {'owner':..., 'critical':..., 'source':..., 'snapshot':...}}
      evidence_index['required_slots'] = [{'slot': 'name', 'owner': ...}, 'slot']
      task_meta['required_slots'] = same forms
    """
    evidence_index = evidence_index if isinstance(evidence_index, dict) else {}
    task_meta = task_meta if isinstance(task_meta, dict) else {}
    index_snapshot = evidence_index.get('snapshot')
    specs = {}
    for container in (task_meta.get('required_slots'), evidence_index.get('required_slots')):
        if isinstance(container, dict):
            for slot, meta in container.items():
                if not isinstance(slot, str) or not slot.strip():
                    continue
                slot = _safe_text(slot, 128)
                if slot:
                    name, reg = _normalize_slot_registration(
                        slot, meta, default_critical=True, index_snapshot=index_snapshot)
                    specs[name] = reg
        elif isinstance(container, list):
            for item in container:
                if isinstance(item, str):
                    slot = _safe_text(item, 128)
                    meta = {}
                elif isinstance(item, dict):
                    slot = (_safe_text(item.get('slot'), 128)
                            or _safe_text(item.get('name'), 128)
                            or _safe_text(item.get('id'), 128)
                            or _safe_text(item.get('field'), 128))
                    meta = item
                else:
                    continue
                if slot:
                    name, reg = _normalize_slot_registration(
                        slot, meta, default_critical=True, index_snapshot=index_snapshot)
                    specs[name] = reg
    # Entries explicitly marked critical/required in the slot table are also
    # registrations, even when a separate required_slots list was omitted.
    slots_table = evidence_index.get('slots')
    if isinstance(slots_table, dict):
        for slot, entry in slots_table.items():
            if not isinstance(slot, str) or not slot.strip() or not isinstance(entry, dict):
                continue
            if entry.get('required') is True or entry.get('critical') is True:
                safe_slot = _safe_text(slot, 128)
                if safe_slot and safe_slot not in specs:
                    name, reg = _normalize_slot_registration(
                        safe_slot, entry, default_critical=True, index_snapshot=index_snapshot)
                    specs[name] = reg
    return specs


def _slot_table(evidence_index):
    if not isinstance(evidence_index, dict):
        return {}
    reserved = {
        'required_slots', 'slots', 'evidence', 'coverage', 'conflicts',
        'evidence_refs', 'projection', 'projected', 'searched', 'unsearched',
        'snapshot', 'permissions', 'permission_conflict', 'tool_available',
        'tool_authorized', 'authorized_tools', 'rules', 'index_version',
    }
    table = evidence_index.get('slots')
    if not isinstance(table, dict):
        table = evidence_index.get('evidence') if isinstance(evidence_index.get('evidence'), dict) else {}
    result = dict(table) if isinstance(table, dict) else {}
    # Convenience: a plain {slot: metadata} mapping is accepted as well.
    for key, value in evidence_index.items():
        if key in reserved or key in result:
            continue
        if isinstance(value, dict) and any(marker in value for marker in (
                'present', 'projected', 'searched', 'coverage', 'status',
                'has_value', 'has_field', 'omitted', 'projection_lost')):
            result[key] = value
        elif isinstance(value, str) and value in COVERAGE_STATES:
            result[key] = {'coverage': value}
    return result


def _search_members(value, slot):
    if isinstance(value, dict):
        return bool(value.get(slot))
    if isinstance(value, list):
        return slot in value
    return False


def _slot_coverage(evidence_index, required_slots):
    evidence_index = evidence_index if isinstance(evidence_index, dict) else {}
    table = _slot_table(evidence_index)
    explicit_coverage = evidence_index.get('coverage') if isinstance(evidence_index.get('coverage'), dict) else {}
    projection = evidence_index.get('projection')
    projection = projection if isinstance(projection, dict) else (
        evidence_index.get('projected') if isinstance(evidence_index.get('projected'), dict) else None)
    searched = evidence_index.get('searched')
    unsearched = evidence_index.get('unsearched')
    slots = list(required_slots)
    for slot in list(explicit_coverage) + [key for key, row in table.items()
                                           if isinstance(row, dict) and row.get('critical') is True]:
        if isinstance(slot, str) and slot not in slots:
            slots.append(slot)
    coverage = {}
    for slot in slots:
        entry = table.get(slot)
        if entry is None:
            # Some fixtures put per-slot state directly under coverage.
            entry = explicit_coverage.get(slot)
        if isinstance(entry, str) and entry in COVERAGE_STATES:
            coverage[slot] = entry
            continue
        entry = entry if isinstance(entry, dict) else {}
        explicit = entry.get('coverage', entry.get('status'))
        if isinstance(explicit, str) and explicit in COVERAGE_STATES:
            state = explicit
            if state == 'present' and (entry.get('projected') is False
                                       or entry.get('omitted') is True
                                       or entry.get('projection_lost') is True):
                state = 'omitted'
            coverage[slot] = state
            continue
        present = entry.get('present')
        if present is None:
            present = entry.get('field_present') if isinstance(entry.get('field_present'), bool) else None
        if present is None:
            present = entry.get('has_field') if isinstance(entry.get('has_field'), bool) else None
        if present is None:
            present = entry.get('has_value') if isinstance(entry.get('has_value'), bool) else None
        if present is None and 'value' in entry:
            present = entry.get('value') is not None and entry.get('value') != ''
        was_searched = entry.get('searched')
        if not isinstance(was_searched, bool):
            if _search_members(searched, slot):
                was_searched = True
            elif _search_members(unsearched, slot):
                was_searched = False
            else:
                was_searched = None
        projected = entry.get('projected')
        if not isinstance(projected, bool):
            if isinstance(entry.get('in_projection'), bool):
                projected = entry.get('in_projection')
            elif isinstance(entry.get('visible'), bool):
                projected = entry.get('visible')
        omitted = bool(entry.get('omitted') or entry.get('projection_lost'))
        if projection is not None and present is True and projected is None:
            projected = slot in projection
        if present is True:
            if omitted or projected is False:
                coverage[slot] = 'omitted'
            else:
                coverage[slot] = 'present'
        elif present is False:
            if was_searched is True or (was_searched is None and (entry.get('searched') is True
                                                                   or entry.get('absence_confirmed') is True)):
                coverage[slot] = 'absent'
            else:
                coverage[slot] = 'unsearched'
        elif was_searched is True:
            coverage[slot] = 'absent'
        else:
            coverage[slot] = 'unsearched'
    return coverage


def _normalize_conflicts(evidence_index, task_meta):
    evidence_index = evidence_index if isinstance(evidence_index, dict) else {}
    task_meta = task_meta if isinstance(task_meta, dict) else {}
    raw = []
    for source in (task_meta.get('conflicts'), evidence_index.get('conflicts'),
                   evidence_index.get('permission_conflicts')):
        if isinstance(source, list):
            raw.extend(source)
        elif isinstance(source, dict):
            raw.append(source)
    if evidence_index.get('permission_conflict') is True or task_meta.get('permission_conflict') is True:
        raw.append(dict(kind='permission', sources=['runtime', 'evidence_index']))
    permissions = evidence_index.get('permissions')
    if isinstance(permissions, dict):
        values = []
        for value in permissions.values():
            if isinstance(value, str):
                values.append(value.casefold())
            elif isinstance(value, bool):
                values.append('allow' if value else 'deny')
        if any('allow' in v or 'grant' in v or 'authorize' in v or '允许' in v for v in values) and any(
                'deny' in v or 'forbid' in v or 'block' in v or '禁止' in v or '拒绝' in v for v in values):
            raw.append(dict(kind='permission', sources=['permissions'], values=values))
    conflicts = []
    seen = set()
    for row in raw[:32]:
        if isinstance(row, str):
            text = _safe_text(row, 256)
            if not text:
                continue
            kind = 'permission' if any(term in text.casefold() for term in (
                'permission', 'authorize', '授权', '权限', '禁止', 'deny')) else 'conflict'
            item = dict(kind=kind, slot=None, sources=[text], evidence_refs=[])
        elif isinstance(row, dict):
            raw_kind = row.get('kind') or row.get('type') or row.get('category') or 'conflict'
            kind = _safe_text(str(raw_kind), 64) or 'conflict'
            joined = ' '.join(str(row.get(k) or '') for k in ('kind', 'type', 'category', 'field', 'description', 'reason'))
            if any(term in joined.casefold() for term in (
                    'permission', 'authorize', '授权', '权限', 'forbid', 'deny', '禁止', '拒绝')):
                kind = 'permission'
            slot = _safe_text(row.get('slot'), 128) or _safe_text(row.get('field'), 128)
            sources = []
            for candidate in (row.get('sources'), row.get('source'), row.get('claims')):
                if isinstance(candidate, list):
                    sources.extend(candidate)
                elif candidate is not None:
                    sources.append(candidate)
            clean_sources = []
            for source in sources[:16]:
                text = _safe_text(str(source), 128) if not isinstance(source, str) else _safe_text(source, 128)
                if text and text not in clean_sources:
                    clean_sources.append(text)
            refs = []
            for ref in (row.get('evidence_refs') or row.get('refs') or []):
                clean = _safe_ref(ref)
                if clean and clean not in refs:
                    refs.append(clean)
            item = dict(kind=kind, slot=slot, sources=clean_sources,
                        evidence_refs=refs[:32])
            if isinstance(row.get('snapshot'), (str, int, float, bool)):
                item['snapshot'] = _safe_text(row['snapshot'], 256) if isinstance(row['snapshot'], str) else row['snapshot']
        else:
            continue
        signature = digest([item.get('kind'), item.get('slot'), item.get('sources'),
                            item.get('evidence_refs')])
        if signature not in seen:
            seen.add(signature)
            conflicts.append(item)
    return conflicts


def _collect_evidence_refs(evidence_index, task_meta, required_slots, conflicts):
    evidence_index = evidence_index if isinstance(evidence_index, dict) else {}
    task_meta = task_meta if isinstance(task_meta, dict) else {}
    refs = []
    candidates = []
    for source in (task_meta.get('evidence_refs'), evidence_index.get('evidence_refs'),
                   evidence_index.get('refs')):
        if isinstance(source, list):
            candidates.extend(source)
    for row in _slot_table(evidence_index).values():
        if isinstance(row, dict):
            candidates.extend(row.get('evidence_refs') or row.get('refs') or [])
            if isinstance(row.get('evidence_ref'), str):
                candidates.append(row['evidence_ref'])
    for conflict in conflicts:
        candidates.extend(conflict.get('evidence_refs') or [])
    for candidate in candidates:
        ref = _safe_ref(candidate)
        if ref and ref not in refs and len(refs) < 32:
            refs.append(ref)
    return refs


def _claimed_holes(l1_content):
    if not isinstance(l1_content, dict):
        return []
    result = []
    for hole in l1_content.get('holes') or []:
        if not isinstance(hole, dict):
            continue
        row = {}
        for key in ('id', 'kind', 'blocking'):
            if isinstance(hole.get(key), (str, bool)):
                row[key] = _safe_text(hole[key], 128) if isinstance(hole[key], str) else hole[key]
        for key in ('description', 'question', 'acceptance'):
            text = _safe_text(hole.get(key), 320)
            if text is not None:
                row[key] = text
        if row:
            result.append(row)
    return result


def _evidence_version(evidence):
    """Digest of trusted runtime evidence only (never model prose/answers)."""
    if not isinstance(evidence, dict):
        return digest({})
    reliable = {}
    for key in ('role_id', 'task_specified', 'required_slots', 'coverage', 'conflicts',
                'missing_requirements', 'missing_facts', 'missing_external_symbols',
                'missing_projection_parts', 'primitives_count', 'formal_candidate_count',
                'reference_candidate_count', 'catalog_count', 'abstain_reason_code',
                'no_reusable_primitive', 'reference_only_primitives', 'local_ids_allowed',
                'verification_status', 'verification_executed', 'verification_insufficient',
                'verification_obligations_present', 'runtime_error', 'retries_observed'):
        if key in evidence:
            reliable[key] = copy.deepcopy(evidence.get(key))
    return digest(reliable)


def _event_refs(evidence, extra=()):
    refs = []
    for ref in list(evidence.get('evidence_refs') or []) + list(extra):
        clean = _safe_ref(ref)
        if clean and clean not in refs and len(refs) < 32:
            refs.append(clean)
    if not refs:
        refs.append('runtime_evidence_' + _evidence_version(evidence)[:16])
    return refs[:32]


def _normalize_claim(claim):
    """Normalize either a raw gap message or a lightweight claim dictionary."""
    info = inspect_gap_message(claim) if (isinstance(claim, dict) and (
        claim.get('kind') == 'layered_role_message' or 'gap' in claim or 'content' in claim)) else {}
    raw = {}
    if isinstance(claim, dict):
        if isinstance(claim.get('content'), dict):
            inner = claim['content']
            raw = inner.get('gap') if isinstance(inner.get('gap'), dict) else inner
        elif isinstance(claim.get('gap'), dict):
            raw = claim['gap']
        else:
            raw = claim
    description = raw.get('description') if isinstance(raw.get('description'), str) else ''
    if not description and isinstance(raw.get('description_summary'), str):
        description = raw.get('description_summary')
    missing = raw.get('missing') if isinstance(raw.get('missing'), list) else []
    evidence_items = raw.get('evidence') if isinstance(raw.get('evidence'), list) else []
    text = ' '.join([description] + [str(item) for item in missing + evidence_items
                                    if isinstance(item, (str, int, float))]).strip()
    if isinstance(raw.get('signals'), dict):
        signals = {key: bool(raw['signals'].get(key)) for key in (
            'local_symbol', 'capability', 'expression', 'information',
            'contract', 'verification', 'requirement')}
    elif isinstance(info.get('signals'), dict):
        signals = info['signals']
    else:
        signals = {
            'local_symbol': bool(_LOCAL_SYMBOL_RE.search(text)),
            'capability': bool(_CAPABILITY_RE.search(text)),
            'expression': bool(_EXPRESSION_RE.search(text)),
            'information': bool(_INFORMATION_RE.search(text)),
            'contract': bool(_CONTRACT_RE.search(text)),
            'verification': bool(_VERIFICATION_RE.search(text)),
            'requirement': bool(_REQUIREMENT_RE.search(text)),
        }
    example_only = bool(raw.get('example_only')) if isinstance(raw.get('example_only'), bool) else False
    if re.search(r'示例|样例|example|sample|specimen|eg\b', text, re.IGNORECASE):
        example_only = True
    category = (raw.get('category') if isinstance(raw.get('category'), str)
                else raw.get('model_category') if isinstance(raw.get('model_category'), str)
                else info.get('model_category'))
    slot = (_safe_text(raw.get('slot'), 128) or _safe_text(raw.get('requested_slot'), 128)
            or _safe_text(raw.get('field'), 128))
    reason = _safe_text(raw.get('reason'), 64)
    normalized_text = (_safe_text(text, 1024) or '').strip()
    benign = normalized_text.casefold() in {'', 'ready', 'ready.', 'ok', 'none', 'no gap', '无缺口'}
    meaningful = bool(
        category or [item for item in missing if item] or evidence_items
        or example_only or slot or reason
        or (isinstance(raw.get('present'), bool) and raw.get('present'))
        or any(bool(value) for value in signals.values())
        or (not benign and normalized_text)
    )
    return dict(
        raw=copy.deepcopy(raw), category=category, description=_safe_text(description, 512) or '',
        missing=[_safe_text(str(item), 256) or '' for item in missing][:32],
        needed_from=_safe_text(raw.get('needed_from'), 64), text=normalized_text,
        signals=signals, example_only=example_only, slot=slot, reason=reason,
        has_claim=meaningful,
    )


def _select_claim_slot(claim, required_slots, coverage):
    if not required_slots:
        return None
    explicit = claim.get('slot')
    if explicit in required_slots:
        return explicit
    haystack = ' '.join([claim.get('text') or ''] + list(claim.get('missing') or [])).casefold()
    matches = [slot for slot in required_slots if slot.casefold() in haystack]
    if len(matches) == 1:
        return matches[0]
    if len(required_slots) == 1:
        return next(iter(required_slots))
    non_present = [slot for slot in required_slots if coverage.get(slot) != 'present']
    if len(non_present) == 1:
        return non_present[0]
    return None


def _is_business_requirement_slot(slot, registration, evidence, claim):
    source = str(registration.get('source') or '').casefold()
    owner = str(registration.get('owner') or '').casefold()
    if any(term in source + ' ' + owner for term in (
            'user', 'business', 'requirement', 'decision', 'policy', 'product', '用户', '业务', '需求', '决策')):
        return True
    if evidence.get('business_slot') is True or evidence.get('business_decision') is True:
        return True
    if slot in (evidence.get('missing_requirements') or []):
        return True
    if claim.get('signals', {}).get('requirement') and claim.get('category') in {'CONTRACT', 'CONTEXT'}:
        return True
    return False


def _make_event(*, origin, node, resume, to, category, reason, blocked, refs, rules, route):
    category = category if category in GAP_CATEGORIES_SIX else None
    if category not in (None,) + GAP_CATEGORIES_SIX:
        raise ValueError('event category must be one of the six runtime categories or null')
    if route not in EVENT_ROUTES:
        raise ValueError('unsupported event route: ' + str(route))
    if to not in EVENT_TARGETS:
        raise ValueError('unsupported event target: ' + str(to))
    if not isinstance(reason, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,47}', reason):
        reason = 'gapEvent'
    clean_refs = []
    for ref in refs or []:
        clean = _safe_ref(ref)
        if clean and clean not in clean_refs:
            clean_refs.append(clean)
    if not clean_refs:
        clean_refs = ['runtime_evidence_event']
    clean_rules = []
    for rule in rules or []:
        clean = _safe_ref(rule)
        if clean and clean not in clean_rules:
            clean_rules.append(clean)
    event = dict(
        origin=_safe_text(origin, 128) or 'node',
        node=_safe_text(node, 128) or _safe_text(origin, 128) or 'node',
        resume=_safe_text(resume, 128) or _safe_text(origin, 128) or 'node',
        to=to, category=category, reason=reason, blocked=bool(blocked),
        refs=clean_refs[:32], rules=clean_rules[:32], route=route,
    )
    public(event)
    return event


def normalize_routing_mode(routing_mode='legacy', *, evidence_routing=None):
    """Normalize the opt-in routing mode; legacy remains the default."""
    if evidence_routing is not None:
        if not isinstance(evidence_routing, bool):
            raise ValueError('evidence_routing must be boolean when provided')
        routing_mode = ROUTING_MODE_EVIDENCE if evidence_routing else ROUTING_MODE_LEGACY
    value = 'legacy' if routing_mode is None else str(routing_mode).strip().casefold()
    if value in {'legacy', 'old', 'v1', 'full', 'classify_gap'}:
        return ROUTING_MODE_LEGACY
    if value in {'evidence', 'evidence_routing', 'lightweight', 'lw', 'lw/0.1', 'lw_v0.1', 'v0.1'}:
        return ROUTING_MODE_EVIDENCE
    raise ValueError('unknown routing mode: ' + str(routing_mode))


def public_task_meta(task):
    """Return the public, non-oracle task metadata allowed in routing decisions."""
    task = task if isinstance(task, dict) else {}
    keys = (
        'id', 'specified', 'requirement_complete', 'requirement_incomplete',
        'missing_facts', 'missing_requirements', 'required_external_symbols',
        'verification_required', 'verification_obligations',
        'verification_obligations_unmet', 'tool_required', 'tool_available',
        'tool_authorized', 'can_fetch', 'authorized', 'permission_denied',
        'project_authority_available', 'authority_available',
        'different_choices_change_output', 'choices_change_output',
        'mapping_out_of_domain', 'out_of_domain', 'local_implementation_allowed',
        'business_slot', 'business_decision', 'contract_conflict', 'contract_mismatch',
        'rules', 'conflicts', 'evidence_refs',
    )
    meta = {key: copy.deepcopy(task[key]) for key in keys if key in task}
    if 'specified' not in meta:
        meta['specified'] = True
    if meta.get('missing_facts') or meta.get('requirement_incomplete') is True:
        meta['specified'] = False
    return meta


def l1_resolution_context(task, projection, *, evidence_index=None, **extra):
    """Build a clean public context for ``Runtime.resolve_l1`` (no oracle fields)."""
    task = task if isinstance(task, dict) else {}
    projection = projection if isinstance(projection, dict) else {}
    node_id = projection.get('node_id') or task.get('id') or 'node'
    context = dict(
        node_id=node_id, origin=node_id, projection=copy.deepcopy(projection),
        task_meta=public_task_meta(task),
        evidence_index=(copy.deepcopy(evidence_index) if isinstance(evidence_index, dict)
                        else evidence_index_for_task(task)),
    )
    for key, value in extra.items():
        if key not in {'hidden_cases', 'expected_return', 'expected_results', 'expected_semantics',
                       'oracle_cases', 'hidden_tests', 'reference_implementation', 'scoring_truth'}:
            context[key] = copy.deepcopy(value)
    return context


def evidence_index_for_task(task, mapping=None):
    """Resolve a public evidence index for a task without reading scoring truth."""
    task = task if isinstance(task, dict) else {}
    if isinstance(mapping, dict):
        task_id = task.get('id')
        if task_id in mapping and isinstance(mapping[task_id], dict):
            return copy.deepcopy(mapping[task_id])
        if any(key in mapping for key in ('required_slots', 'slots', 'evidence_refs',
                                          'conflicts', 'coverage', 'projection')):
            return copy.deepcopy(mapping)
    if isinstance(task.get('evidence_index'), dict):
        return copy.deepcopy(task['evidence_index'])
    # Missing-fact tasks carry trusted public facts in their task manifest.
    missing_facts = [item for item in (task.get('missing_facts') or []) if isinstance(item, str) and item.strip()]
    if missing_facts:
        required = {}
        slots = {}
        for index, fact in enumerate(missing_facts[:16]):
            slot = 'missing_fact_' + str(index + 1)
            required[slot] = dict(owner='project', critical=True, source='frozen_table',
                                  snapshot=task.get('id'))
            slots[slot] = dict(present=False, searched=True, source='frozen_table',
                               description=fact, snapshot=task.get('id'))
        return dict(required_slots=required, slots=slots,
                    evidence_refs=['task_missing_facts_' + digest(missing_facts)[:16]])
    return None

def gather_runtime_evidence(*, role_id='L2', projection=None, l1_content=None,
                            task_meta=None, verification=None, runtime_error=None,
                            retry_evidence=None, evidence_index=None):
    """Collect deterministic runtime facts used to confirm/refute a model gap.

    ``evidence_index`` is the trusted slot/evidence registry supplied by Runtime.
    It never accepts scoring truth; only slot registrations, projection coverage,
    conflict records and evidence references are retained in the observation.
    Lack of evidence remains ``unsearched`` and therefore cannot confirm a
    MISSING_REQUIREMENT claim.
    """
    projection = projection if isinstance(projection, dict) else {}
    task_meta = task_meta if isinstance(task_meta, dict) else {}
    l1 = l1_content if isinstance(l1_content, dict) else {}
    retry_evidence = retry_evidence if isinstance(retry_evidence, dict) else {}
    evidence_index = evidence_index if isinstance(evidence_index, dict) else {}

    claimed_holes = _claimed_holes(l1)
    blocking_holes = [hole for hole in claimed_holes if hole.get('blocking') is True]
    required_slots = _required_slot_specs(evidence_index, task_meta)
    coverage = _slot_coverage(evidence_index, required_slots)
    conflicts = _normalize_conflicts(evidence_index, task_meta)
    evidence_refs = _collect_evidence_refs(
        evidence_index, task_meta, required_slots, conflicts)
    task_text = projection.get('task') if isinstance(projection.get('task'), str) else ''
    lightweight = isinstance(projection.get('bcs'), dict) and isinstance(
        projection['bcs'].get('terms'), dict)
    specified = task_meta.get('specified')
    if not isinstance(specified, bool):
        specified = bool(task_text.strip()) and not bool(task_meta.get('requirement_incomplete'))
    # Deliberately independent of claimed/blocking holes: a model-authored hole
    # is not runtime evidence that the user's task is incomplete.
    task_specified = bool(specified)

    missing_parts = []
    if not isinstance(projection.get('node_id'), str) or not projection.get('node_id'):
        missing_parts.append('node_id')
    if (role_id != 'L2' or not lightweight) and (
            not isinstance(projection.get('task'), str) or not projection.get('task').strip()):
        missing_parts.append('task')
    if role_id == 'L2':
        bcs = projection.get('bcs')
        if not isinstance(bcs, dict) or (not lightweight and
                not isinstance(bcs.get('symbols'), list)):
            missing_parts.append('bcs')
    if role_id == 'L3':
        for key in ('path', 'region', 'base_hash'):
            if not projection.get(key):
                missing_parts.append(key)
        if lightweight and task_text.strip() and (
                not isinstance(projection.get('source_context'), str)
                or not projection['source_context'].strip()):
            missing_parts.append('source_context')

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
        claimed_holes=copy.deepcopy(claimed_holes),
        required_slots=copy.deepcopy(required_slots),
        coverage=copy.deepcopy(coverage),
        conflicts=copy.deepcopy(conflicts),
        evidence_refs=copy.deepcopy(evidence_refs),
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



def _normalize_required_slots_from_evidence(evidence, coverage):
    required = evidence.get('required_slots')
    if isinstance(required, dict):
        result = {}
        for slot, meta in required.items():
            name = _safe_text(slot, 128)
            if not name:
                continue
            meta = meta if isinstance(meta, dict) else {}
            critical = meta.get('critical')
            result[name] = dict(
                owner=_safe_text(meta.get('owner'), 128) or 'runtime',
                critical=bool(critical) if isinstance(critical, bool) else True,
                source=_safe_text(meta.get('source'), 128) or 'unspecified',
                snapshot=(meta.get('snapshot') if isinstance(meta.get('snapshot'), (str, int, float, bool))
                          else None),
            )
        return result
    if isinstance(required, list):
        normalized = _required_slot_specs({'required_slots': required}, {})
        return normalized
    # Convenience for hand-built evidence dictionaries that only provide
    # coverage: every explicitly tracked slot is treated as required unless
    # the caller supplies a registration table.
    return {slot: dict(owner='runtime', critical=True, source='unspecified', snapshot=None)
            for slot in coverage}


def _flag(evidence, *names):
    for name in names:
        if name in evidence:
            value = evidence.get(name)
            if isinstance(value, bool):
                return value
            if value is not None:
                return bool(value)
    return None


def _fact_reason(slot, claim, evidence):
    text = ' '.join([slot or '', claim.get('text') or '',
                     ' '.join(claim.get('missing') or [])]).casefold()
    if any(term in text for term in ('binding', '绑定', '来源', 'source')):
        return 'bindingSource'
    if any(term in text for term in ('冻结表', 'frozen table', 'frozen_table', 'exclusion', '排除表')):
        return 'frozenTable'
    if any(term in text for term in ('api', '字段', 'field', 'project')):
        return 'missingProjectFact'
    return _safe_text(claim.get('reason'), 64) or 'missingFact'


def decide_gap(evidence: dict, claim: dict) -> dict:
    """Return a trusted Event using the §5 decision order and six categories.

    The returned object is the closed Event payload (origin/node/resume/to/
    category/reason/blocked/refs/rules/route).  Categories remain exactly the
    six runtime categories plus ``None``; model misreads, example-only requests,
    projection omissions and conflicting permissions are represented by
    ``category=None``/``MISSING_FACT`` with distinct reasons, never by a seventh
    category.  A model's missing-requirement string alone can never produce
    MISSING_REQUIREMENT.
    """
    evidence = evidence if isinstance(evidence, dict) else {}
    claim_norm = _normalize_claim(claim)
    if not claim_norm['has_claim']:
        inferred_holes = [hole for hole in (evidence.get('claimed_holes') or [])
                          if isinstance(hole, dict) and hole.get('blocking') is True]
        if inferred_holes:
            descriptions = [str(hole.get('description') or hole.get('question') or hole.get('id') or '')
                            for hole in inferred_holes]
            claim_norm = _normalize_claim(dict(
                category='CONTRACT', description='; '.join(part for part in descriptions if part),
                missing=descriptions, target=evidence.get('origin') or evidence.get('node_id')))
    role_id = evidence.get('role_id') if evidence.get('role_id') in ('L1', 'L2', 'L3') else 'L1'
    upstream_target = {'L1': 'L0', 'L2': 'L1', 'L3': 'L2'}[role_id]
    origin = (_safe_text(evidence.get('origin'), 128)
              or _safe_text(evidence.get('node_id'), 128)
              or _safe_text(claim_norm['raw'].get('target'), 128)
              or _safe_text(claim_norm['raw'].get('node'), 128)
              or 'node')
    node = _safe_text(evidence.get('node'), 128) or origin
    resume = _safe_text(evidence.get('resume'), 128) or origin
    rules = []
    for source in (evidence.get('rules'), claim_norm['raw'].get('rules')):
        if isinstance(source, list):
            for rule in source:
                ref = _safe_ref(rule)
                if ref and ref not in rules:
                    rules.append(ref)
    claim_holes = evidence.get('claimed_holes') if isinstance(evidence.get('claimed_holes'), list) else []
    blocking_claims = [hole for hole in claim_holes if isinstance(hole, dict) and hole.get('blocking') is True]
    has_claim = bool(claim_norm['has_claim'] or blocking_claims)

    def event(to, category, reason, route, blocked, extra_refs=()):
        return _make_event(
            origin=origin, node=node, resume=resume, to=to, category=category,
            reason=reason, blocked=blocked, refs=_event_refs(evidence, extra_refs),
            rules=rules, route=route)

    # 1) Infrastructure failures first; only runtime evidence can establish them.
    runtime_error = evidence.get('runtime_error')
    if isinstance(runtime_error, dict):
        error_text = ' '.join(str(runtime_error.get(k) or '') for k in (
            'error_type', 'kind', 'message', 'reason')).casefold()
        transient = bool(runtime_error.get('transient')) or runtime_error.get('kind') == 'infra_transport' or any(
            marker in error_text for marker in ('timeout', 'timed out', 'transport', 'connection',
                                                '429', '500', '502', '503', '504', 'rate limit'))
        if transient:
            return event('Runtime', GAP_INFRA_FAILURE,
                         'timeout' if ('timeout' in error_text or 'timed out' in error_text) else 'transportFailure',
                         'RETRY', True)
        if runtime_error.get('kind') == 'budget':
            return event('Runtime', GAP_INFRA_FAILURE, 'budgetExhausted', 'STOP', True)
        return event('Runtime', None, 'runtimeFailure', 'STOP', True)

    # 2) Independent verification failures and missing verification obligations.
    verification_status = evidence.get('verification_status')
    verification_insufficient = bool(evidence.get('verification_insufficient'))
    if verification_insufficient or verification_status in {'FAIL', 'UNKNOWN'}:
        claim_text = claim_norm['text'].casefold()
        if evidence.get('contract_conflict') is True or claim_norm.get('reason') == 'contractConflict' or (
                'contract conflict' in claim_text or '条款冲突' in claim_text):
            return event('L1', GAP_VERIFICATION_GAP, 'contractConflict', 'REPLAN', True)
        if evidence.get('contract_mismatch') is True or claim_norm.get('reason') == 'contractMismatch' or (
                'contract mismatch' in claim_text or '契约不一致' in claim_text):
            return event('L2', GAP_VERIFICATION_GAP, 'contractMismatch', 'REPLAN', True)
        if verification_status == 'FAIL' or evidence.get('counterexample') is True or (
                claim_norm.get('signals', {}).get('verification') and verification_status == 'FAIL'):
            return event('L3', GAP_VERIFICATION_GAP, 'counterexample', 'REPAIR', True)
        return event('L2', GAP_VERIFICATION_GAP, 'missingObligation', 'REPLAN', True)

    # 3) Conflicting sources freeze the affected branch; permissions are never guessed.
    conflicts = evidence.get('conflicts') if isinstance(evidence.get('conflicts'), list) else []
    if conflicts:
        permission = any(str(row.get('kind') or '').casefold() == 'permission'
                         for row in conflicts if isinstance(row, dict))
        return event('Runtime', GAP_MISSING_FACT,
                     'permissionConflict' if permission else 'evidenceConflict',
                     'STOP', True)

    coverage = evidence.get('coverage') if isinstance(evidence.get('coverage'), dict) else {}
    required_slots = _normalize_required_slots_from_evidence(evidence, coverage)
    if not coverage and required_slots:
        coverage = {slot: 'unsearched' for slot in required_slots}

    can_fetch = _flag(evidence, 'can_fetch', 'tool_authorized', 'tool_available')
    permission_denied = bool(_flag(evidence, 'permission_denied', 'unauthorized') or
                             _flag(evidence, 'authorized') is False)
    missing_tool = bool(evidence.get('missing_tool') is True or evidence.get('missing_tools'))
    if evidence.get('tool_available') is False:
        missing_tool = True
    if missing_tool:
        can_fetch = False
    if evidence.get('tool_required') is True and can_fetch is not True:
        missing_tool = True
    if can_fetch is None:
        can_fetch = not permission_denied and not missing_tool

    # 3b) Mapping outside the profile/type domain is a capability branch, never
    #     a missing user requirement.
    mapping_text = ' '.join([claim_norm['text'], str(claim_norm.get('category') or '')]).casefold()
    mapping_signal = bool(
        evidence.get('mapping_out_of_domain') is True
        or evidence.get('mapping_outside_domain') is True
        or evidence.get('out_of_domain') is True
        or any(term in mapping_text for term in (
            'mapping out of domain', 'out of domain', 'outside domain',
            'unsupported domain', 'mapping exceed', '映射超域', '映射超出',
            '映射不支持', '映射域外')))
    if not mapping_signal and 'mapping' in mapping_text and any(
            term in mapping_text for term in ('超域', '超出', 'unsupported', 'exceed')):
        mapping_signal = True
    if mapping_signal:
        if evidence.get('local_implementation_allowed') is False:
            return event('Runtime', GAP_CAPABILITY_GAP, 'mappingOutOfDomain', 'STOP', True)
        return event('L3', GAP_CAPABILITY_GAP, 'mappingOutOfDomain', 'SUGGEST', False)

    # 4) Required-slot coverage.  Omitted projection is re-projected; absent
    #    slots split into trusted business decision vs. project fact; unsearched
    #    slots gather evidence and never infer a missing requirement.
    claim_slot = _select_claim_slot(claim_norm, required_slots, coverage)
    ordered_slots = []
    if claim_slot in required_slots:
        ordered_slots.append(claim_slot)
    ordered_slots.extend(slot for slot in required_slots if slot not in ordered_slots)
    bounded_gap = False
    for slot in ordered_slots:
        registration = required_slots[slot]
        if registration.get('critical') is False:
            if coverage.get(slot, 'unsearched') != 'present':
                bounded_gap = True
            continue
        state = coverage.get(slot, 'unsearched')
        if state == 'omitted':
            return event(role_id, None, 'projectionOmitted', 'NEXT', False)
        if state == 'unsearched':
            if permission_denied or missing_tool:
                return event('Runtime', None, 'insufficientEvidence', 'STOP', True)
            if can_fetch:
                return event(upstream_target, None, 'evidenceUnsearched', 'FETCH', True)
            return event('Runtime', None, 'insufficientEvidence', 'STOP', True)
        if state == 'present':
            continue
        # state == 'absent' (confirmed by the trusted evidence index)
        # Missing tool is a capability branch, never a user requirement.
        if missing_tool:
            return event('Runtime', GAP_CAPABILITY_GAP, 'missingTool', 'STOP', True)
        business = _is_business_requirement_slot(slot, registration, evidence, claim_norm)
        changes_output = _flag(evidence, 'different_choices_change_output', 'choices_change_output')
        if changes_output is None:
            changes_output = business
        authority_available = bool(_flag(evidence, 'project_authority_available', 'authority_available'))
        if business and changes_output and not authority_available:
            return event(upstream_target, GAP_MISSING_REQUIREMENT,
                         _safe_text(claim_norm.get('reason'), 64) or 'missingRequirement',
                         'ASK', True)
        reason = _fact_reason(slot, claim_norm, evidence)
        missing_projection_now = [part for part in
                                  (evidence.get('missing_projection_parts') or [])
                                  if part in {'task', 'source_context'}]
        if missing_projection_now:
            return event('Runtime', GAP_MISSING_FACT, 'missingProjection', 'STOP', True)
        if permission_denied:
            return event(upstream_target, GAP_MISSING_FACT, 'permissionDenied', 'STOP', True)
        if can_fetch:
            return event(upstream_target, GAP_MISSING_FACT, reason, 'FETCH', True)
        return event('Runtime', GAP_MISSING_FACT, reason, 'STOP', True)

    # 5) Trusted required business slots explicitly missing without a slot table.
    missing_requirements = [item for item in (evidence.get('missing_requirements') or [])
                            if isinstance(item, str) and item.strip()]
    if missing_requirements:
        return event(upstream_target, GAP_MISSING_REQUIREMENT, 'missingRequirement', 'ASK', True)

    # 6) Missing project facts: explicit facts, external symbols or incomplete projection.
    missing_facts = [item for item in (evidence.get('missing_facts') or [])
                     if isinstance(item, str) and item.strip()]
    missing_external = [item for item in (evidence.get('missing_external_symbols') or [])
                        if isinstance(item, str) and item.strip()]
    missing_projection = [item for item in (evidence.get('missing_projection_parts') or [])
                          if isinstance(item, str) and item.strip()]
    if missing_projection and evidence.get('role_id') == 'L3' and has_claim:
        claim_text = claim_norm['text'].casefold()
        source_claim = any(word in claim_text for word in (
            'source', '源码', '现有代码', '旧代码', '代码文本', '原文',
            '原始文件', '文件内容', 'original', 'prefix', 'suffix', '锚点'))
        task_claim = any(word in claim_text for word in ('task字段', 'task field', '任务文本'))
        if source_claim and not task_claim:
            missing_projection = [part for part in missing_projection
                                  if part == 'source_context']
        elif task_claim and not source_claim:
            missing_projection = [part for part in missing_projection if part == 'task']
        elif source_claim and task_claim:
            missing_projection = [part for part in missing_projection
                                  if part in {'task', 'source_context'}]
        # An unrelated missing field does not authenticate the model's claim.
    if missing_facts or missing_external or missing_projection:
        probe_text = ' '.join(missing_facts + missing_external + missing_projection + [
            claim_norm['text'], str(claim_norm.get('category') or '')]).casefold()
        if any(term in probe_text for term in ('冻结表', 'frozen table', 'frozen_table', 'exclusion', '排除表')):
            reason = 'frozenTable'
        elif missing_external or any(term in probe_text for term in ('binding', '绑定', '来源')):
            reason = 'bindingSource'
        elif missing_projection:
            reason = 'missingProjection'
        else:
            reason = 'missingFact'
        # An absent projection is a preparation failure, not an attempted
        # operation. Keep an actual permission denial in its own category.
        if missing_projection and not (missing_facts or missing_external):
            return event('Runtime', GAP_MISSING_FACT, 'missingProjection', 'STOP', True)
        if permission_denied:
            return event(upstream_target, GAP_MISSING_FACT, 'permissionDenied', 'STOP', True)
        if missing_tool:
            return event('Runtime', GAP_CAPABILITY_GAP, 'missingTool', 'STOP', True)
        if can_fetch:
            return event(upstream_target, GAP_MISSING_FACT, reason, 'FETCH', True)
        return event('Runtime', GAP_MISSING_FACT, reason, 'STOP', True)

    # 7) Provided but misread / example-only: model correction, not a user requirement.
    if required_slots and claim_slot in required_slots and coverage.get(claim_slot) == 'present':
        if claim_norm['example_only']:
            return event(role_id, None, 'exampleOnly', 'NEXT', False)
        if has_claim and (
                claim_norm['signals'].get('requirement') or claim_norm['signals'].get('information')
                or claim_norm.get('category') in {'CONTRACT', 'CONTEXT'}):
            return event(role_id, None, 'providedButMisread', 'NEXT', False)

    # 8) Local naming errors and capability gaps.
    local_policy_allowed = bool(evidence.get('local_ids_allowed'))
    if local_policy_allowed and claim_norm['signals'].get('local_symbol'):
        target = 'L2' if role_id in ('L1', 'L2') else 'L3'
        return event(target, GAP_LOCAL_SYMBOL_GAP, 'localSymbol', 'REPAIR', False)

    capability_claim = bool(claim_norm['signals'].get('capability') or claim_norm['signals'].get('expression'))
    inventory_empty = bool(
        evidence.get('no_reusable_primitive')
        or evidence.get('abstain_reason_code') == 'EMPTY_CATALOG'
        or evidence.get('catalog_count') == 0)
    if role_id in ('L2', 'L3') and inventory_empty and (
            capability_claim or evidence.get('no_binding') is True):
        return event('L3', GAP_CAPABILITY_GAP, 'noBinding', 'SUGGEST', False)
    if capability_claim and role_id in ('L2', 'L3') and not inventory_empty and not has_claim:
        return event('L3', GAP_CAPABILITY_GAP, 'noBinding', 'SUGGEST', False)

    # 9) Unselected algorithm is deferred, not a gap category.
    combined_text = ' '.join([claim_norm['text'], str(claim_norm.get('category') or '')]).casefold()
    if any(term in combined_text for term in ('algorithm', '算法')) and any(
            term in combined_text for term in ('not selected', '未选', 'defer', '暂缓', '暂定')):
        return event('L2', None, 'algorithmDeferred', 'NEXT', False)

    # 10) Model-authored holes/claims without trusted evidence never become
    #     MISSING_REQUIREMENT.  They are correction events (or insufficient
    #     evidence) and the referenced holes are retained in runtime evidence.
    if (has_claim or claim_norm['signals'].get('information') or claim_norm['signals'].get('requirement')):
        if evidence.get('task_specified') is True:
            reason = 'exampleOnly' if claim_norm['example_only'] else (
                'unconfirmedHoleClaim' if blocking_claims else 'unconfirmedModelClaim')
            return event(role_id, None, reason, 'NEXT', False)
        if claim_norm['example_only']:
            return event(role_id, None, 'exampleOnly', 'NEXT', False)
        return event('Runtime', None, 'insufficientEvidence', 'STOP', True)

    # 11) Ready: proceed to the next professional layer (graph 1).
    if role_id == 'L3':
        target = 'Runtime'
        reason = 'readyForVerification'
    elif role_id == 'L2':
        target = 'L3'
        reason = 'ready'
    else:
        target = 'L2'
        reason = 'boundedGap' if bounded_gap else 'ready'
    return event(target, None, reason, 'NEXT', False)

def _decision_event(decision):
    if not isinstance(decision, dict):
        raise ValueError('decision must be an object')
    event = decision.get('event') if isinstance(decision.get('event'), dict) else decision
    if not isinstance(event, dict) or not all(key in event for key in EVENT_FIELDS):
        raise ValueError('decision lacks a trusted Event payload')
    category = event.get('category')
    if category not in (None,) + GAP_CATEGORIES_SIX:
        raise ValueError('unexpected gap category; only the six runtime categories or null are allowed')
    if event.get('route') not in EVENT_ROUTES:
        raise ValueError('unexpected Event route')
    if event.get('to') not in EVENT_TARGETS:
        raise ValueError('unexpected Event target')
    if not isinstance(event.get('blocked'), bool):
        raise ValueError('Event blocked must be boolean')
    if not isinstance(event.get('refs'), list) or not event.get('refs'):
        raise ValueError('Event refs must be a non-empty list')
    if not isinstance(event.get('rules'), list):
        raise ValueError('Event rules must be a list')
    clean = {key: copy.deepcopy(event.get(key)) for key in EVENT_FIELDS}
    public(clean)
    return clean


def event_identity(event, *, run_id=None, node_id=None):
    """Stable outer idempotency key for one trusted Event and its evidence version."""
    event = _decision_event(event)
    return 'gap-event:' + digest([
        run_id or '', node_id or event.get('node') or event.get('origin'),
        [event.get(key) for key in EVENT_FIELDS],
    ])


def gap_fingerprint(classification, *, ledger=None):
    """Stable duplicate fingerprint.

    For trusted Events the key follows §5: origin + slot + category +
    clause digest + evidence version.  The legacy classification shape remains
    supported for compatibility statistics and historical Stores.
    """
    if not isinstance(classification, dict):
        raise ValueError('classification must be an object')
    event = classification.get('event') if isinstance(classification.get('event'), dict) else None
    if event is None and all(key in classification for key in EVENT_FIELDS):
        event = classification
    if event is not None:
        event = _decision_event(event)
        origin = str(event.get('origin') or '')
        slot = (classification.get('slot') or classification.get('claimed_slot')
                or (ledger.get('slot') if isinstance(ledger, dict) else None)
                or event.get('node') or '')
        category = event.get('category') or 'NONE'
        clause_digest = digest(event.get('rules') or [])
        evidence_version = None
        if isinstance(ledger, dict):
            evidence_version = ledger.get('evidence_version') or ledger.get('snapshot')
        if not evidence_version:
            evidence_version = digest(event.get('refs') or [])
        return digest(['event', origin, str(slot), str(category), clause_digest, evidence_version])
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
    """Bounded compensation policy: retries, budgets, duplicate detection and terminal states.

    ``observe`` accepts either the historical gap-message arguments or a trusted
    Event ``decision`` (plus optional ``evidence``/``claim`` and a ``ledger``).
    New Event decisions are persisted under their ``event_id`` so a restarted
    controller restores spent compensations and ``resume`` can return the
    persisted result without charging budget again.  Legacy state is not
    auto-restored, preserving historical experiment replay semantics.
    """

    def __init__(self, *, store=None, run_id=None, node_id=None,
                 max_compensations=1, max_total_compensations=1,
                 max_calls=None, max_tokens=None,
                 duplicate_threshold=2, max_infra_retries=2,
                 prior_infra_retries=0, ledger=None, restore_persisted=True):
        if type(max_compensations) is not int or max_compensations < 0:
            raise ValueError('max_compensations must be a nonnegative integer')
        if type(max_total_compensations) is not int or max_total_compensations < 0:
            raise ValueError('max_total_compensations must be a nonnegative integer')
        if duplicate_threshold is None or type(duplicate_threshold) is not int or duplicate_threshold < 1:
            raise ValueError('duplicate_threshold must be a positive integer')
        self.store = store
        self.run_id = str(run_id) if run_id is not None else None
        self.node_id = str(node_id) if node_id is not None else None
        self.ledger = ledger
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
        self._event_results = {}
        self._restored_events = 0
        if restore_persisted:
            self._restore_persisted_event_state()

    def _restore_persisted_event_state(self):
        if self.store is None or not self.run_id:
            return
        try:
            rows = self.store.records('raw')
        except Exception:
            return
        for row in rows:
            if not isinstance(row, dict) or row.get('kind') != DECISION_KIND:
                continue
            if not isinstance(row.get('event'), dict) or not row.get('event_id'):
                continue
            if row.get('run_id') != self.run_id:
                continue
            if self.node_id is not None and row.get('node_id') not in (None, self.node_id):
                continue
            self.decisions.append(copy.deepcopy(row))
            self._event_results[row['event_id']] = copy.deepcopy(row)
            self._restored_events += 1
            if isinstance(row.get('compensations_used'), int):
                self.compensation_count = max(self.compensation_count, row['compensations_used'])
            if isinstance(row.get('infra_retries_used'), int):
                self.infra_retries = max(self.infra_retries, row['infra_retries_used'])
            if isinstance(row.get('calls_used'), int):
                self.used_calls = max(self.used_calls, row['calls_used'])
            if isinstance(row.get('tokens_used'), int):
                self.used_tokens = max(self.used_tokens, row['tokens_used'])
            if row.get('fingerprint'):
                self.fingerprints[row['fingerprint']] += 1
            if row.get('terminal_state'):
                self.terminal_state = row['terminal_state']

    def note_usage(self, *, calls=0, tokens=0):
        if isinstance(calls, int) and calls > 0:
            self.used_calls += calls
        if isinstance(tokens, int) and tokens > 0:
            self.used_tokens += tokens

    def _budget_stop(self):
        if self.max_calls is not None and self.used_calls >= self.max_calls:
            return TERMINAL_STOPPED_CALL_BUDGET
        if self.max_tokens is not None and self.used_tokens >= self.max_tokens:
            return TERMINAL_STOPPED_TOKEN_BUDGET
        return None

    def _terminal_for_event(self, event):
        category = event.get('category')
        reason = event.get('reason')
        if reason in {'permissionConflict', 'evidenceConflict', 'permissionDenied'}:
            return TERMINAL_BLOCKED_UNSAFE
        return {
            GAP_MISSING_REQUIREMENT: TERMINAL_STOPPED_MISSING_REQUIREMENT,
            GAP_MISSING_FACT: TERMINAL_STOPPED_MISSING_FACT,
            GAP_CAPABILITY_GAP: TERMINAL_STOPPED_CAPABILITY_GAP,
            GAP_LOCAL_SYMBOL_GAP: TERMINAL_STOPPED_MAX_COMPENSATIONS,
            GAP_VERIFICATION_GAP: TERMINAL_STOPPED_VERIFICATION_GAP,
            GAP_INFRA_FAILURE: TERMINAL_STOPPED_INFRA_FAILURE,
        }.get(category, TERMINAL_STOPPED_MAX_COMPENSATIONS)

    def _observe_event_decision(self, decision, *, role_id, slot=None, evidence_refs=None):
        wrapper = copy.deepcopy(decision) if isinstance(decision, dict) else {}
        event = _decision_event(wrapper)
        if evidence_refs:
            for ref in evidence_refs:
                clean = _safe_ref(ref)
                if clean and clean not in event['refs'] and len(event['refs']) < 32:
                    event['refs'].append(clean)
        event_id = (_safe_ref(wrapper.get('event_id'))
                    or event_identity(event, run_id=self.run_id, node_id=self.node_id))
        fingerprint = gap_fingerprint(dict(wrapper, event=event, slot=slot or wrapper.get('slot')),
                                      ledger=self.ledger)
        self.fingerprints[fingerprint] += 1
        duplicate = self.fingerprints[fingerprint] >= self.duplicate_threshold
        category = event['category']
        route = event['route']
        reason = event['reason']
        base = dict(
            version=VERSION,
            schema=DECISION_SCHEMA,
            role_id=role_id,
            run_id=self.run_id,
            node_id=self.node_id,
            event=copy.deepcopy(event),
            event_id=event_id,
            origin=event['origin'], node=event['node'], resume=event['resume'],
            to=event['to'], category=category, reason=reason, blocked=event['blocked'],
            refs=list(event['refs']), rules=list(event['rules']), route=route,
            slot=slot or wrapper.get('slot'),
            fingerprint=fingerprint,
            occurrence=self.fingerprints[fingerprint],
            duplicate_detected=bool(duplicate),
            confirmed_by_runtime=bool(wrapper.get('confirmed_by_runtime', category is not None)),
            model_claimed_category=wrapper.get('model_claimed_category'),
            model_claim_accepted=bool(wrapper.get('model_claim_accepted', False)),
            model_claim_rejected=bool(wrapper.get('model_claim_rejected', False)),
            rejection_reason=wrapper.get('rejection_reason'),
            counts_as_reasoning_error=bool(wrapper.get('counts_as_reasoning_error', False)),
            error_attribution=wrapper.get('error_attribution') or 'unclassified',
            supervision_label=wrapper.get('supervision_label') or 'not_training_positive',
            feedback=copy.deepcopy(wrapper.get('feedback') or []),
            training_eligible=False,
            compensation_applied=False,
            infra_retry_applied=False,
        )

        def finish(action, terminal, reason_code, *, compensation=False, infra_retry=False):
            nonlocal base
            base.update(
                action=action, terminal_state=terminal, reason_code=reason_code,
                compensation_applied=compensation, infra_retry_applied=infra_retry,
                compensations_used=self.compensation_count,
                max_compensations=self.max_compensations,
                max_total_compensations=self.max_total_compensations,
                infra_retries_used=self.infra_retries,
                calls_used=self.used_calls,
                tokens_used=self.used_tokens,
                max_calls=self.max_calls,
                max_tokens=self.max_tokens,
                terminal_state_reason=reason,
            )
            self.terminal_state = terminal
            return self._record(base, role_id=role_id)

        if duplicate:
            return finish(ACTION_STOP, TERMINAL_STOPPED_DUPLICATE_GAP,
                          'DUPLICATE_GAP_DETECTED')

        # Infra timeout/retry uses the existing bounded transport counter.
        if category == GAP_INFRA_FAILURE:
            budget_stop = self._budget_stop()
            if route == 'RETRY' and budget_stop is None and self.infra_retries < self.max_infra_retries:
                self.infra_retries += 1
                return finish(ACTION_BOUNDED_RETRY, TERMINAL_RETRY_INFRA_FAILURE,
                              'INFRA_BOUNDED_RETRY', infra_retry=True)
            if budget_stop is not None and route == 'RETRY':
                return finish(ACTION_STOP, budget_stop, 'BUDGET_EXHAUSTED')
            return finish(ACTION_STOP, TERMINAL_STOPPED_INFRA_FAILURE,
                          'INFRA_RETRY_EXHAUSTED')

        if route == 'ASK':
            return finish(ACTION_UPWARD_ASK_USER, TERMINAL_STOPPED_MISSING_REQUIREMENT,
                          'AWAIT_AUTHORIZED_ANSWER')
        if route == 'FETCH':
            if category == GAP_CAPABILITY_GAP:
                return finish(ACTION_STOP, TERMINAL_STOPPED_CAPABILITY_GAP,
                              'MISSING_TOOL_OR_CAPABILITY')
            return finish(ACTION_FETCH_FACT, TERMINAL_STOPPED_MISSING_FACT,
                          'FETCH_FACT_OR_STOP_IF_UNAUTHORIZED')
        if route == 'STOP':
            return finish(ACTION_STOP, self._terminal_for_event(event),
                          wrapper.get('reason_code') or 'EVENT_STOP')

        # Model correction/reprojection events target L1 and are semantic
        # compensations, bounded once per original node/task by the counters.
        correction = (category is None and event['to'] in {'L1', 'L2', 'L3'}
                      and route == 'NEXT' and reason in {
                          'exampleOnly', 'providedButMisread', 'projectionOmitted',
                          'unconfirmedHoleClaim', 'unconfirmedModelClaim',
                          'evidenceUnsearched'})
        if correction:
            budget_stop = self._budget_stop()
            if budget_stop is not None:
                return finish(ACTION_STOP, budget_stop, 'BUDGET_EXHAUSTED')
            if (self.compensation_count < self.max_compensations
                    and self.compensation_count < self.max_total_compensations):
                self.compensation_count += 1
                return finish(ACTION_RETURN_ORIGINAL_NODE, TERMINAL_CONTINUE,
                              'MODEL_CORRECTION_COMPENSATION', compensation=True)
            return finish(ACTION_STOP, TERMINAL_STOPPED_MAX_COMPENSATIONS,
                          'COMPENSATION_EXHAUSTED')

        if route in {'SUGGEST', 'REPLAN', 'REPAIR'} or category in _COMPENSABLE_CATEGORIES:
            budget_stop = self._budget_stop()
            if budget_stop is not None:
                return finish(ACTION_STOP, budget_stop, 'BUDGET_EXHAUSTED')
            if (self.compensation_count < self.max_compensations
                    and self.compensation_count < self.max_total_compensations):
                self.compensation_count += 1
                if route == 'SUGGEST':
                    action = ACTION_PROPOSE_LOCAL_IMPLEMENTATION
                elif category == GAP_VERIFICATION_GAP:
                    action = ACTION_VERIFY_OR_REPAIR
                else:
                    action = ACTION_RETURN_ORIGINAL_NODE
                return finish(action, TERMINAL_CONTINUE, 'COMPENSATION_GRANTED',
                              compensation=True)
            return finish(ACTION_STOP, TERMINAL_STOPPED_MAX_COMPENSATIONS,
                          'COMPENSATION_EXHAUSTED')

        if route == 'NEXT' and category is None and not event['blocked']:
            return finish(ACTION_PROCEED, TERMINAL_CONTINUE, 'EVENT_READY')
        return finish(ACTION_STOP, self._terminal_for_event(event), 'UNHANDLED_EVENT_ROUTE')

    def observe(self, gap_message=None, *, role_id='L2', projection=None,
                l1_content=None, task_meta=None, verification=None,
                runtime_error=None, retry_evidence=None,
                decision=None, evidence=None, claim=None, ledger=None,
                slot=None, evidence_refs=None):
        """Classify one gap/error and decide the bounded compensation action.

        Legacy callers provide ``gap_message`` and runtime observations exactly
        as before.  New callers may provide a trusted ``decision`` (or
        ``evidence`` + ``claim``) and an optional ``ledger``.  The decision/Event
        path never invents a seventh category and never infers a missing user
        requirement from model prose alone.
        """
        if ledger is not None:
            self.ledger = ledger
        if decision is not None or evidence is not None or claim is not None:
            if decision is None:
                if evidence is None:
                    evidence = gather_runtime_evidence(
                        role_id=role_id, projection=projection, l1_content=l1_content,
                        task_meta=task_meta, verification=verification,
                        runtime_error=runtime_error, retry_evidence=retry_evidence,
                    )
                if claim is None:
                    claim = gap_message if gap_message is not None else dict(
                        target=(projection or {}).get('node_id') if isinstance(projection, dict) else None,
                        description='ready')
                decision = decide_gap(evidence, claim)
            return self._observe_event_decision(
                decision, role_id=role_id, slot=slot, evidence_refs=evidence_refs)

        # ---- Legacy compatibility path: classification retained for statistics ----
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
        budget_stop = self._budget_stop()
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

    def _ledger_lookup(self, event_id):
        ledger = self.ledger
        if ledger is None:
            return None
        for attr in ('resume_result', 'lookup_result', 'get_result', 'get_persisted_result'):
            method = getattr(ledger, attr, None)
            if callable(method):
                try:
                    found = method(event_id)
                except (KeyError, TypeError, ValueError):
                    found = None
                if found is not None:
                    return copy.deepcopy(found)
        if isinstance(ledger, dict):
            for key in (event_id, ('results', event_id)):
                if key in ledger and ledger[key] is not None:
                    return copy.deepcopy(ledger[key])
            results = ledger.get('results') if isinstance(ledger.get('results'), dict) else None
            if results and event_id in results:
                return copy.deepcopy(results[event_id])
            return None
        getter = getattr(ledger, 'get', None)
        if callable(getter):
            try:
                found = getter(event_id)
            except (KeyError, TypeError, ValueError):
                found = None
            if found is not None:
                return copy.deepcopy(found)
        return None

    def _lookup_persisted_result(self, event_id):
        # Prefer an external/ledger result (e.g. a late provider response);
        # in-memory and Store decisions are fallback idempotency records.
        found = self._ledger_lookup(event_id)
        if found is not None:
            return found
        if event_id in self._event_results:
            return copy.deepcopy(self._event_results[event_id])
        if self.store is not None:
            try:
                result_id = 'gap-compensation-result:' + digest([self.run_id or '', event_id])
                row = self.store.get('raw', result_id)
                if isinstance(row, dict):
                    decision = row.get('decision') if isinstance(row.get('decision'), dict) else row
                    if decision.get('event_id') == event_id:
                        return copy.deepcopy(decision)
                for row in self.store.records('raw'):
                    if row.get('kind') == DECISION_KIND and row.get('event_id') == event_id:
                        return copy.deepcopy(row)
            except Exception:
                pass
        for row in reversed(self.decisions):
            if row.get('event_id') == event_id:
                return copy.deepcopy(row)
        return None

    def resume(self, event_id: str, evidence_refs: list[str]) -> dict:
        """Idempotently resume one Event without resetting or double-charging budget.

        Persisted/ledger results are checked before any budget or compensation
        counter is touched.  The counter restoration happens in ``__init__`` so
        a restarted controller continues from the persisted usage.
        """
        if not isinstance(event_id, str) or not event_id.strip():
            raise ValueError('event_id must be a non-empty string')
        if not isinstance(evidence_refs, list) or any(
                not isinstance(ref, str) or not ref.strip() for ref in evidence_refs):
            raise ValueError('evidence_refs must be a list of non-empty strings')
        persisted = self._lookup_persisted_result(event_id)
        if persisted is not None:
            out = copy.deepcopy(persisted)
            out['resumed'] = True
            out['resumed_from_persisted'] = True
            out['budget_charged'] = False
            out['resume_evidence_refs'] = list(evidence_refs)
            out['compensations_used'] = self.compensation_count
            out['calls_used'] = self.used_calls
            out['tokens_used'] = self.used_tokens
            out['training_eligible'] = False
            return out
        # No prior result: stop safely without guessing the missing event.  A
        # caller with a pending Event must persist it before resume.
        return dict(
            version=VERSION,
            schema=DECISION_SCHEMA,
            kind=DECISION_KIND,
            role_id='Runtime',
            run_id=self.run_id,
            node_id=self.node_id,
            event_id=event_id,
            event=None,
            category=None,
            route='STOP',
            action=ACTION_STOP,
            terminal_state=TERMINAL_BLOCKED_UNSAFE,
            reason_code='EVENT_NOT_FOUND',
            resumed=True,
            resumed_from_persisted=False,
            budget_charged=False,
            compensations_used=self.compensation_count,
            calls_used=self.used_calls,
            tokens_used=self.used_tokens,
            evidence_refs=list(evidence_refs),
            training_eligible=False,
        )

    def _record(self, decision, *, role_id):
        decision['role_id'] = role_id
        decision['kind'] = DECISION_KIND
        decision['decision_digest'] = digest(decision)
        public(decision)
        if self.store is not None and self.run_id:
            index = len(self.decisions) + 1
            event_id = decision.get('event_id')
            if event_id:
                record_id = ('gap-compensation-event:'
                             + digest([self.run_id, self.node_id, event_id]))
            else:
                record_id = f'{DECISION_KIND}:{self.run_id}:{self.node_id or "node"}:{index}'
            try:
                self.store.append('raw', record_id, decision)
            except Exception:
                pass
            if event_id:
                result_id = 'gap-compensation-result:' + digest([self.run_id, event_id])
                try:
                    self.store.append('raw', result_id, dict(
                        kind='gap-compensation-result', event_id=event_id,
                        decision=copy.deepcopy(decision), training_eligible=False))
                except Exception:
                    pass
        self.decisions.append(copy.deepcopy(decision))
        if decision.get('event_id'):
            self._event_results[decision['event_id']] = copy.deepcopy(decision)
        return copy.deepcopy(decision)

    def summary(self):
        categories = Counter(d.get('category') for d in self.decisions)
        actions = Counter(d.get('action') for d in self.decisions)
        terminals = Counter(d.get('terminal_state') for d in self.decisions)
        routes = Counter(d.get('route') for d in self.decisions if d.get('route'))
        return dict(
            version=VERSION,
            decisions=len(self.decisions),
            compensations_used=self.compensation_count,
            infra_retries=self.infra_retries,
            calls_used=self.used_calls,
            tokens_used=self.used_tokens,
            by_category=dict(sorted((str(k), v) for k, v in categories.items())),
            by_action=dict(sorted((str(k), v) for k, v in actions.items())),
            by_terminal=dict(sorted((str(k), v) for k, v in terminals.items())),
            by_route=dict(sorted(routes.items())),
            model_claim_rejections=sum(1 for d in self.decisions if d.get('model_claim_rejected')),
            runtime_confirmed=sum(1 for d in self.decisions if d.get('confirmed_by_runtime')),
            duplicate_detections=sum(1 for d in self.decisions if d.get('duplicate_detected')),
            event_decisions=sum(1 for d in self.decisions if d.get('event_id')),
            restored_event_decisions=self._restored_events,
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
    'EVENT_ROUTES', 'EVENT_TARGETS', 'EVENT_FIELDS', 'COVERAGE_STATES',
    'ROUTING_MODE_LEGACY', 'ROUTING_MODE_EVIDENCE', 'ACTION_PROCEED',
    'inspect_gap_message', 'gather_runtime_evidence', 'classify_gap',
    'decide_gap', 'event_identity', 'normalize_routing_mode',
    'public_task_meta', 'l1_resolution_context',
    'evidence_index_for_task', 'gap_fingerprint', 'GapCompensationController',
]
