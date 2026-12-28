"""Compact lw/0.1 view for Lightweight BIR/BCS v0.1 (proposal §3, §4, §6, §7-C).

This module is additive.  It stores the closed Draft 2020-12 view schemas,
projects a legacy L1 goal/contract into the compact BCS wire, expands a compact
Plan v2 for Runtime/L3 consumption, and checks all cross-object links against
an explicit snapshot.  It never mutates the frozen BIR/BCS/Primitive schemas,
never upgrades a draft with an unresolved critical hole into a complete
contract, and never emits a formal PASS or training eligibility.
"""
from __future__ import annotations

import copy
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Mapping

from jsonschema import Draft202012Validator

from .common.schema import canonical

LEGACY_VIEW = 'legacy'
LIGHTWEIGHT_VIEW = 'lw/0.1'
SUPPORTED_VIEWS = (LEGACY_VIEW, LIGHTWEIGHT_VIEW)

PLAN_KIND = 'l2_behavior_plan_v2'
PLAN_SCHEMA_VERSION = PLAN_KIND

DEFAULT_JSON_MAX_BYTES = 131072
DEFAULT_JSON_MAX_DEPTH = 32

_ID_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,47}$')
_HEX_RE = re.compile(r'^[0-9a-f]{64}$')

_ID = {'type': 'string', 'pattern': '^[A-Za-z][A-Za-z0-9_]{0,47}$'}
_TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 512}
_HASH_FIELDS = {'digest', 'sha256', 'content_ref', 'store_ref', 'artifact_ref'}

# Scoped to an isolated experiment call; the default remains the strict gate.
_diagnostic_clause_coverage = ContextVar('lw_diagnostic_clause_coverage', default=False)


@contextmanager
def diagnostic_clause_coverage(enabled=True):
    token = _diagnostic_clause_coverage.set(bool(enabled))
    try:
        yield
    finally:
        _diagnostic_clause_coverage.reset(token)


def diagnostic_clause_coverage_enabled():
    return _diagnostic_clause_coverage.get()


def clause_coverage_diagnostics(plan, bcs):
    """Report original references without changing or completing the plan."""
    ensures = set((bcs or {}).get('ensures') or [])
    steps = (plan or {}).get('steps') or []
    checked = set().union(*(set(step.get('checks') or []) for step in steps)) if steps else set()
    do_without_acceptance = [index for index, step in enumerate(steps)
                             if ensures and step.get('do')
                             and not (set(step.get('checks') or []) & ensures)]
    return dict(missing_ensures=sorted(ensures - checked),
                do_without_acceptance=do_without_acceptance,
                checked_ensures=sorted(ensures & checked),
                total_ensures=len(ensures), training_eligible=False)


class LightweightError(ValueError):
    """Closed lw/0.1 command or semantic-link failure."""

    def __init__(self, reason, *, code='LIGHTWEIGHT_INVALID', field=None, **details):
        self.code = code
        self.field = field
        self.details = dict(details, code=code)
        if field is not None:
            self.details['field'] = field
        super().__init__(reason)


def normalize_view(view):
    if view is None:
        return LEGACY_VIEW
    if not isinstance(view, str) or view not in SUPPORTED_VIEWS:
        raise ValueError('unknown lightweight view: ' + str(view))
    return view


# ---------------------------------------------------------------------------
# §6 closed schemas


def _obj(properties, required=None):
    return dict(type='object', additionalProperties=False, properties=properties,
                required=list(properties) if required is None else list(required))


def _arr(items, limit):
    return dict(type='array', items=items, maxItems=limit)


def schema_defs(limits=None):
    """Return a fresh copy of the exact §6 definitions (capped by old limits)."""
    id_ref = {'$ref': '#/$defs/Id'}
    text_ref = {'$ref': '#/$defs/Text'}
    fact_ref = {'$ref': '#/$defs/Fact'}
    def arr(items, max_items, min_items=None):
        value = {'type': 'array', 'items': copy.deepcopy(items), 'maxItems': max_items}
        if min_items is not None:
            value['minItems'] = min_items
        return value
    fact = _obj({
        'value': copy.deepcopy(text_ref),
        'knowledge': {'enum': ['KNOWN', 'INFERRED', 'ASSUMED', 'UNKNOWN', 'CONFLICT']},
        'refs': arr(id_ref, 32, 0),
        'critical': {'type': 'boolean'},
    }, ['value', 'knowledge', 'refs', 'critical'])
    bcs = _obj({
        'goal': copy.deepcopy(text_ref),
        'inputs': {
            'type': 'object',
            'propertyNames': copy.deepcopy(id_ref),
            'additionalProperties': copy.deepcopy(id_ref),
            'maxProperties': 64,
        },
        'result': copy.deepcopy(id_ref),
        'terms': {
            'type': 'object',
            'propertyNames': copy.deepcopy(id_ref),
            'additionalProperties': copy.deepcopy(text_ref),
            'maxProperties': 64,
        },
        'requires': arr(id_ref, 32, 0),
        'ensures': arr(id_ref, 32, 1),
        'effects': arr(id_ref, 32, 0),
        'facts': {
            'type': 'object',
            'propertyNames': copy.deepcopy(id_ref),
            'additionalProperties': copy.deepcopy(fact_ref),
            'maxProperties': 64,
        },
        'scope': copy.deepcopy(id_ref),
        'profile': copy.deepcopy(id_ref),
    }, ['goal', 'inputs', 'result', 'terms', 'requires', 'ensures',
        'effects', 'facts', 'scope', 'profile'])
    step = _obj({
        'in': arr(id_ref, 32, 0),
        'out': copy.deepcopy(id_ref),
        'use': copy.deepcopy(id_ref),
        'do': copy.deepcopy(text_ref),
        'after': arr(id_ref, 32, 0),
        'when': copy.deepcopy(id_ref),
        'otherwise': copy.deepcopy(id_ref),
        'state': copy.deepcopy(id_ref),
        'variant': copy.deepcopy(id_ref),
        'rules': arr(id_ref, 32, 0),
        'checks': arr(id_ref, 32, 1),
        'effects': arr(id_ref, 32, 0),
        'suggest': copy.deepcopy(id_ref),
    }, ['in', 'out', 'checks'])
    step['oneOf'] = [{'required': ['use']}, {'required': ['do']}]
    step['dependentRequired'] = {
        'when': ['otherwise'], 'otherwise': ['when'], 'suggest': ['do'],
    }
    plan = _obj({
        'kind': {'const': PLAN_KIND},
        'steps': arr({'$ref': '#/$defs/Step'}, 32, 1),
        'return': copy.deepcopy(id_ref),
    }, ['kind', 'steps', 'return'])
    check = _obj({
        'scope': copy.deepcopy(id_ref),
        'status': {'enum': ['UNVERIFIED', 'PASS', 'FAIL', 'UNKNOWN']},
        'refs': arr(id_ref, 32, 0),
    }, ['scope', 'status', 'refs'])
    event = _obj({
        'origin': copy.deepcopy(id_ref),
        'node': copy.deepcopy(id_ref),
        'resume': copy.deepcopy(id_ref),
        'to': {'enum': ['L0', 'L1', 'L2', 'L3', 'Runtime', 'User']},
        'category': {'enum': [None, 'MISSING_REQUIREMENT', 'MISSING_FACT', 'CAPABILITY_GAP',
                              'LOCAL_SYMBOL_GAP', 'VERIFICATION_GAP', 'INFRA_FAILURE']},
        'reason': copy.deepcopy(id_ref),
        'blocked': {'type': 'boolean'},
        'refs': arr(id_ref, 32, 1),
        'rules': arr(id_ref, 32, 0),
        'route': {'enum': ['NEXT', 'FETCH', 'ASK', 'SUGGEST', 'REPLAN', 'REPAIR', 'RETRY', 'STOP']},
    }, ['origin', 'node', 'resume', 'to', 'category', 'reason', 'blocked',
        'refs', 'rules', 'route'])
    definitions = {
        'Id': copy.deepcopy(_ID),
        'Text': copy.deepcopy(_TEXT),
        'Fact': fact,
        'BCS': bcs,
        'Step': step,
        'Plan': plan,
        'Check': check,
        'Event': event,
    }
    return _cap_array_defs(definitions, limits)

def _cap_array_defs(definitions, limits=None):
    if not isinstance(limits, Mapping):
        return definitions
    try:
        cap = int(limits.get('max_array_items'))
    except (TypeError, ValueError):
        cap = None
    if not cap or cap <= 0:
        return definitions
    cap = min(cap, 64)

    def visit(node):
        if isinstance(node, dict):
            if isinstance(node.get('maxItems'), int):
                node['maxItems'] = min(node['maxItems'], cap)
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)
    visit(definitions)
    return definitions


def _capped_defs(limits=None):
    return schema_defs(limits)


_ROOT_ALIASES = {
    'fact': 'Fact', 'facts': 'Fact',
    'bcs': 'BCS', 'lw_bcs': 'BCS', 'lwbcs': 'BCS',
    'plan': 'Plan', 'lw_plan': 'Plan', 'lwplan': 'Plan',
    'l2_behavior_plan_v2': 'Plan', 'l2_behavior_plan': 'Plan',
    'check': 'Check', 'checks': 'Check',
    'event': 'Event', 'events': 'Event',
}


def schema_for_view(name: str) -> dict:
    """Return one standalone Draft 2020-12 schema selected by root name.

    The five document roots are ``Fact``, ``BCS``, ``Plan``, ``Check`` and
    ``Event``.  Lower-case and ``lw_*`` aliases are accepted; ``root`` returns
    the combined oneOf boundary.
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError('schema root name must be a nonempty string')
    key = name.strip()
    lower = key.lower()
    defs = schema_defs()
    if lower in {'root', 'oneof', 'record', 'lw/0.1', 'lw'}:
        return {
            '$schema': 'https://json-schema.org/draft/2020-12/schema',
            '$defs': defs,
            'oneOf': [{'$ref': '#/$defs/' + root}
                      for root in ('Fact', 'BCS', 'Plan', 'Check', 'Event')],
        }
    root = _ROOT_ALIASES.get(lower)
    if root is None and key in defs:
        root = key
    if root is None:
        raise ValueError('unknown lightweight schema root: ' + name)
    # Return the actual root object (repo style) with its shared definitions,
    # not only a bare $ref, so callers can inspect required/properties too.
    document = copy.deepcopy(defs[root])
    document['$schema'] = 'https://json-schema.org/draft/2020-12/schema'
    document['$defs'] = defs
    return document


def plan_branch(*, limits=None):
    """Return the closed Plan object for embedding in a role oneOf.

    Callers embedding it must merge ``lightweight.schema_defs()`` into the
    root ``$defs`` because the Step and Id references are local to the root.
    """
    return copy.deepcopy(_capped_defs(limits)['Plan'])


def bcs_branch(*, limits=None):
    return copy.deepcopy(_capped_defs(limits)['BCS'])


def fact_branch(*, limits=None):
    return copy.deepcopy(_capped_defs(limits)['Fact'])


def check_branch(*, limits=None):
    return copy.deepcopy(_capped_defs(limits)['Check'])


def event_branch(*, limits=None):
    return copy.deepcopy(_capped_defs(limits)['Event'])


def id_schema():
    return copy.deepcopy(_ID)


# ---------------------------------------------------------------------------
# Limited JSON decoding (bytes + nesting before decode; duplicate/nonfinite reject)


def _predecode_depth(text, max_depth):
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in '{[':
            depth += 1
            if depth > max_depth:
                raise ValueError('JSON nesting exceeds limit')
        elif char in '}]':
            depth = max(0, depth - 1)


def _value_depth(value, limit, depth=0):
    if depth > limit:
        raise ValueError('JSON nesting exceeds limit')
    if isinstance(value, Mapping):
        for child in value.values():
            _value_depth(child, limit, depth + 1)
    elif isinstance(value, list):
        for child in value:
            _value_depth(child, limit, depth + 1)


def parse_json(text, *, max_bytes=DEFAULT_JSON_MAX_BYTES,
               max_depth=DEFAULT_JSON_MAX_DEPTH):
    """Decode bounded JSON, rejecting duplicate keys and non-finite values."""
    if isinstance(text, bytes):
        raw = text
        if len(raw) > max_bytes:
            raise ValueError('JSON exceeds byte limit before decode')
        text = raw.decode('utf-8')
    elif isinstance(text, str):
        raw = text.encode('utf-8')
        if len(raw) > max_bytes:
            raise ValueError('JSON exceeds byte limit before decode')
    else:
        raise TypeError('JSON input must be text or bytes')
    _predecode_depth(text, max_depth)

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate JSON key: ' + str(key))
            result[key] = value
        return result

    def reject(value):
        raise ValueError('non-JSON constant: ' + str(value))

    value = json.loads(text, object_pairs_hook=pairs, parse_constant=reject)
    _value_depth(value, max_depth)
    canonical(value)
    return value


def validate_json_limits(value, *, max_bytes=DEFAULT_JSON_MAX_BYTES,
                         max_depth=DEFAULT_JSON_MAX_DEPTH):
    raw = canonical(value).encode('utf-8')
    if len(raw) > max_bytes:
        raise ValueError('JSON exceeds byte limit')
    _value_depth(value, max_depth)
    return value


# ---------------------------------------------------------------------------
# Snapshot helpers


def _as_mapping(value, name):
    if not isinstance(value, Mapping):
        raise LightweightError(name + ' must be an object', code='LIGHTWEIGHT_TYPE')
    return value


def _id_ok(value):
    return isinstance(value, str) and bool(_ID_RE.fullmatch(value))


def _is_bare_hash(value):
    return isinstance(value, str) and bool(_HEX_RE.fullmatch(value))


def _snapshot(record=None, snapshot=None):
    """Normalize the many Runtime snapshot containers without mutating them."""
    base = copy.deepcopy(dict(snapshot)) if isinstance(snapshot, Mapping) else {}
    if not base and isinstance(record, Mapping):
        # A projection record can itself carry the Runtime snapshot fields.
        for key in ('bcs', 'symbol_scope', 'candidates', 'feedback', 'scope',
                    'profile', 'types', 'type_descriptions', 'receipts',
                    'evidence', 'refs', 'model_holes', 'facts', 'snapshot'):
            if key in record and key not in base:
                base[key] = copy.deepcopy(record[key])
    nested = base.get('snapshot')
    if isinstance(nested, Mapping):
        for key, value in nested.items():
            base.setdefault(key, copy.deepcopy(value))
    projection = base.get('projection')
    if isinstance(projection, Mapping):
        for key in ('bcs', 'symbol_scope', 'candidates', 'feedback', 'node_id'):
            if key in projection:
                base.setdefault(key, copy.deepcopy(projection[key]))
    if isinstance(record, Mapping):
        if isinstance(record.get('bcs'), Mapping):
            base.setdefault('bcs', copy.deepcopy(record['bcs']))
        for key in ('symbol_scope', 'candidates'):
            if key in record:
                base.setdefault(key, copy.deepcopy(record[key]))
    if isinstance(base.get('bcs'), Mapping):
        bcs = base['bcs']
        if 'terms' not in base and isinstance(bcs.get('terms'), Mapping):
            base['terms'] = copy.deepcopy(bcs['terms'])
        if 'inputs' not in base and isinstance(bcs.get('inputs'), Mapping):
            base['inputs'] = copy.deepcopy(bcs['inputs'])
        # BCS scope/profile ids are the semantic references to resolve.
        if 'scope' not in base and isinstance(bcs.get('scope'), str):
            base['scope'] = bcs['scope']
        if 'profile' not in base and isinstance(bcs.get('profile'), str):
            base['profile'] = bcs['profile']
    return base


def _snapshot_terms(snapshot):
    terms = snapshot.get('terms')
    if isinstance(terms, Mapping):
        return terms
    bcs = snapshot.get('bcs')
    if isinstance(bcs, Mapping) and isinstance(bcs.get('terms'), Mapping):
        return bcs['terms']
    return {}


def _snapshot_inputs(snapshot):
    inputs = snapshot.get('inputs')
    if isinstance(inputs, Mapping):
        return inputs
    bcs = snapshot.get('bcs')
    if isinstance(bcs, Mapping) and isinstance(bcs.get('inputs'), Mapping):
        return bcs['inputs']
    return {}


def _scope_id(value):
    if isinstance(value, str) and value:
        return value
    if isinstance(value, Mapping):
        for key in ('id', 'scope', 'scope_id'):
            if isinstance(value.get(key), str) and value[key]:
                return value[key]
    return None


def _profile_id(value):
    if isinstance(value, str) and value:
        return value
    if isinstance(value, Mapping):
        for key in ('id', 'profile', 'profile_id'):
            if isinstance(value.get(key), str) and value[key]:
                return value[key]
    return None


def _known_scope(snapshot, ref):
    if not _id_ok(ref):
        return False
    candidates = []
    for key in ('scope', 'scope_id', 'project', 'project_id'):
        value = snapshot.get(key)
        identifier = _scope_id(value)
        if identifier:
            candidates.append(identifier)
    for key in ('scope_refs', 'scopes', 'projects', 'snapshots'):
        value = snapshot.get(key)
        if isinstance(value, Mapping) and ref in value:
            return True
        if isinstance(value, list) and ref in value:
            return True
    return bool(candidates) and ref in candidates


def _known_profile(snapshot, ref):
    if not _id_ok(ref):
        return False
    candidates = []
    for key in ('profile', 'profile_id', 'language_profile'):
        value = snapshot.get(key)
        identifier = _profile_id(value)
        if identifier:
            candidates.append(identifier)
    for key in ('profiles', 'profile_refs', 'language_profiles'):
        value = snapshot.get(key)
        if isinstance(value, Mapping) and ref in value:
            return True
        if isinstance(value, list) and ref in value:
            return True
    return bool(candidates) and ref in candidates


def resolve_type_ref(ref, snapshot):
    """Resolve a short type ref to a semantic description; reject bare hashes."""
    if not _id_ok(ref):
        return None
    snapshot = _snapshot(snapshot=snapshot)
    for key in ('types', 'type_descriptions', 'profile_types', 'scope_types'):
        table = snapshot.get(key)
        if isinstance(table, Mapping) and ref in table:
            entry = table[ref]
            if _is_bare_hash(entry):
                return None
            if isinstance(entry, str) and entry.strip():
                return dict(domain='snapshot:' + ref, description=entry)
            if isinstance(entry, Mapping):
                if _is_bare_hash(entry.get('description')) or _is_bare_hash(entry.get('value')):
                    return None
                if entry.get('domain') or entry.get('description') or entry.get('type') or entry.get('builtin'):
                    return copy.deepcopy(dict(entry))
    # The compact builtins below belong only to the frozen Python profile.
    # An explicit other-language snapshot must supply its own type entry.
    languages = [snapshot.get('language')]
    profile = snapshot.get('profile')
    if isinstance(profile, Mapping):
        languages.append(profile.get('language'))
    if isinstance(snapshot.get('profiles'), Mapping):
        profile_id = snapshot.get('profile_id') or profile
        profile_entry = snapshot['profiles'].get(profile_id) if isinstance(profile_id, str) else None
        if isinstance(profile_entry, Mapping):
            languages.append(profile_entry.get('language'))
    if any(isinstance(language, str) and language
           and not language.lower().startswith('python') for language in languages):
        return None
    # Builtin compact refs generated by project_bcs are resolved from the
    # frozen profile, never invented here.
    builtin = {
        'int': 'int', 'bool': 'bool', 'str': 'str', 'none': 'none',
        'ty_int': 'int', 'ty_bool': 'bool', 'ty_str': 'str', 'ty_none': 'none',
    }
    if ref in builtin:
        return dict(domain='python-3.12:r3:' + builtin[ref], type={'builtin': builtin[ref]})
    if ref == 'ty_unknown':
        return dict(domain='python-3.12:r3:dynamic', match='dynamic')
    if ref.startswith('ty_list_'):
        inner = ref[len('ty_list_'):]
        inner_desc = resolve_type_ref(inner, snapshot)
        if inner_desc is not None:
            return dict(domain='python-3.12:r3:list<' + str(inner_desc.get('domain')) + '>',
                        type={'list': inner_desc.get('type', {'unknown': True})},
                        match=inner_desc.get('match', 'dynamic'))
    if ref.startswith('ty_optional_'):
        inner_desc = resolve_type_ref(ref[len('ty_optional_'):], snapshot)
        if inner_desc is not None:
            return dict(domain='python-3.12:r3:optional<' + str(inner_desc.get('domain')) + '>',
                        nullable=True, match=inner_desc.get('match', 'dynamic'))
    return None


def _snapshot_valid_refs(snapshot):
    refs = set()
    for key in ('refs', 'evidence_refs', 'receipts', 'artifacts', 'evidence',
                'runtime_refs', 'trusted_refs'):
        value = snapshot.get(key)
        if isinstance(value, Mapping):
            refs.update(str(k) for k in value.keys())
        elif isinstance(value, list):
            for row in value:
                if isinstance(row, str):
                    refs.add(row)
                elif isinstance(row, Mapping) and isinstance(row.get('id'), str):
                    refs.add(row['id'])
    for table_key in ('facts', 'fact_slots'):
        table = snapshot.get(table_key)
        if isinstance(table, Mapping):
            for row in table.values():
                if isinstance(row, Mapping) and isinstance(row.get('refs'), list):
                    refs.update(r for r in row['refs'] if isinstance(r, str))
    bcs = snapshot.get('bcs')
    if isinstance(bcs, Mapping):
        for row in (bcs.get('facts') or {}).values():
            if isinstance(row, Mapping) and isinstance(row.get('refs'), list):
                refs.update(r for r in row['refs'] if isinstance(r, str))
    return refs


def _model_holes(snapshot):
    holes = set()
    for key in ('model_holes', 'holes'):
        value = snapshot.get(key)
        if isinstance(value, Mapping):
            for hole_id, row in value.items():
                if not isinstance(row, Mapping) or row.get('author') in (None, 'model', 'teacher') or row.get('source') in (None, 'model', 'teacher'):
                    holes.add(str(hole_id))
        elif isinstance(value, list):
            for row in value:
                if isinstance(row, str):
                    holes.add(row)
                elif isinstance(row, Mapping) and isinstance(row.get('id'), str):
                    if row.get('author') in (None, 'model', 'teacher') or row.get('source') in (None, 'model', 'teacher'):
                        holes.add(row['id'])
    return holes


def _critical_fact_open(snapshot):
    facts = []
    for key in ('facts', 'fact_slots'):
        value = snapshot.get(key)
        if isinstance(value, Mapping):
            facts.extend(row for row in value.values() if isinstance(row, Mapping))
    bcs = snapshot.get('bcs')
    if isinstance(bcs, Mapping) and isinstance(bcs.get('facts'), Mapping):
        facts.extend(row for row in bcs['facts'].values() if isinstance(row, Mapping))
    for row in facts:
        if row.get('critical') is True and row.get('knowledge') != 'KNOWN':
            return True
    return bool(snapshot.get('critical_fact_open') or snapshot.get('open_critical_holes'))


# ---------------------------------------------------------------------------
# Projection: L1 goal/contract -> compact BCS


def _kind_domain(kind):
    if not isinstance(kind, Mapping):
        return None
    if 'builtin' in kind:
        return 'python-3.12:r3:' + str(kind['builtin'])
    if 'list' in kind:
        inner = _kind_domain(kind['list'])
        return 'python-3.12:r3:list[' + inner + ']' if inner else None
    if 'optional' in kind:
        inner = _kind_domain(kind['optional'])
        return 'python-3.12:r3:optional[' + inner + ']' if inner else None
    if 'unknown' in kind:
        return 'python-3.12:r3:dynamic'
    return None


def _type_id(kind, snapshot):
    """Return a short type ref that resolves semantically (never a bare hash)."""
    if not isinstance(kind, Mapping):
        kind = {'unknown': True}
    if 'type_ref' in kind:
        ref = kind.get('type_ref')
        if _id_ok(ref) and resolve_type_ref(ref, snapshot) is not None:
            return ref
        raise LightweightError('type_ref does not resolve in snapshot: ' + str(ref),
                               code='LIGHTWEIGHT_TYPE_UNMAPPED', field='type')
    for key in ('types', 'type_descriptions', 'profile_types', 'scope_types'):
        table = snapshot.get(key)
        if isinstance(table, Mapping):
            for ref, entry in table.items():
                if _is_bare_hash(entry):
                    continue
                entry_kind = entry
                if isinstance(entry, Mapping):
                    entry_kind = None
                    for field in ('type', 'profile_type', 'kind', 'base', 'value'):
                        if isinstance(entry.get(field), Mapping):
                            entry_kind = entry[field]
                            break
                    if entry_kind is None and entry.get('builtin'):
                        entry_kind = {'builtin': entry['builtin']}
                    if entry_kind is None and isinstance(entry.get('domain'), str):
                        wanted_domain = _kind_domain(kind)
                        if wanted_domain and entry['domain'] == wanted_domain:
                            entry_kind = kind
                if entry_kind == kind and _id_ok(ref):
                    return ref
    if kind == {'builtin': 'int'}:
        return 'ty_int'
    if kind == {'builtin': 'bool'}:
        return 'ty_bool'
    if kind == {'builtin': 'str'}:
        return 'ty_str'
    if kind == {'builtin': 'none'}:
        return 'ty_none'
    if kind == {'unknown': True}:
        return 'ty_unknown'
    if 'list' in kind:
        inner = _type_id(kind['list'], snapshot)
        candidate = 'ty_list_' + inner[len('ty_'):] if inner.startswith('ty_') else 'ty_list_' + inner
        if _id_ok(candidate):
            return candidate
        return 'ty_unknown'
    if 'optional' in kind:
        inner = _type_id(kind['optional'], snapshot)
        candidate = 'ty_optional_' + inner[len('ty_'):] if inner.startswith('ty_') else 'ty_optional_' + inner
        if _id_ok(candidate):
            return candidate
        return 'ty_unknown'
    # Complex profile types must be present in snapshot by a semantic ref;
    # do not hide them behind a bare digest.
    raise LightweightError(
        'type description is not present in snapshot; cannot replace semantics with a bare hash',
        code='LIGHTWEIGHT_TYPE_UNMAPPED', field='type')


def _resolved_holes(l1, snapshot):
    resolved = snapshot.get('resolved_holes') or snapshot.get('hole_answers') or {}
    if not isinstance(resolved, Mapping):
        return copy.deepcopy(l1)

    def replace(value):
        if isinstance(value, Mapping):
            if set(value.keys()) == {'hole'} and isinstance(value.get('hole'), str):
                answer = resolved.get(value['hole'])
                return copy.deepcopy(answer) if answer is not None else copy.deepcopy(value)
            return {key: replace(child) for key, child in value.items()}
        if isinstance(value, list):
            return [replace(child) for child in value]
        return copy.deepcopy(value)
    return replace(l1)


def _collect_hole_refs(value, found):
    if isinstance(value, Mapping):
        if set(value.keys()) == {'hole'} and isinstance(value.get('hole'), str):
            found.add(value['hole'])
            return
        for child in value.values():
            _collect_hole_refs(child, found)
    elif isinstance(value, list):
        for child in value:
            _collect_hole_refs(child, found)


def _clause_text(item, field):
    if isinstance(item, str):
        return item
    if isinstance(item, Mapping):
        value = item.get(field)
        if isinstance(value, str):
            return value
        for key in ('predicate', 'effect', 'statement', 'text'):
            value = item.get(key)
            if isinstance(value, str):
                return value
    raise LightweightError('clause has no original text', code='LIGHTWEIGHT_CLAUSE_TEXT',
                           field=field)


def _check_text(text, field):
    if not isinstance(text, str) or not text:
        raise LightweightError('BCS text must be nonempty', code='LIGHTWEIGHT_TEXT', field=field)
    if len(text) > 512:
        raise LightweightError(
            'BCS text exceeds 512 characters; fetch shards instead of truncating',
            code='LIGHTWEIGHT_TEXT_TOO_LONG', field=field, length=len(text))
    return text


def project_bcs(l1: dict, snapshot: dict) -> dict:
    """Project a legacy L1 message plus snapshot into a compact BCS wire object.

    Deterministic: only explicit facts/terms in L1 and snapshot are used.
    Blocking holes, unresolved effects and critical non-KNOWN facts cannot be
    materialized into a complete BCS; they remain an L1 draft/upstream gap.
    """
    l1 = copy.deepcopy(_as_mapping(l1, 'l1'))
    snapshot = _as_mapping(snapshot, 'snapshot')
    resolved = _resolved_holes(l1, snapshot)
    answers = snapshot.get('resolved_holes') or snapshot.get('hole_answers') or {}
    if not isinstance(answers, Mapping):
        answers = {}
    hole_defs = {row.get('id'): row for row in (resolved.get('holes') or [])
                 if isinstance(row, Mapping) and isinstance(row.get('id'), str)}
    blocking = [row for row in (resolved.get('holes') or [])
                if isinstance(row, Mapping) and row.get('blocking') is True
                and row.get('id') not in answers]
    if blocking:
        raise LightweightError(
            'blocking L1 holes remain unresolved; save a draft instead of materializing a contract',
            code='LIGHTWEIGHT_UNRESOLVED_CRITICAL_HOLE',
            holes=[row.get('id') for row in blocking])
    found_holes = set()
    _collect_hole_refs(resolved.get('goal'), found_holes)
    _collect_hole_refs(resolved.get('contract'), found_holes)
    unresolved = {hole for hole in found_holes
                  if hole not in hole_defs or hole_defs[hole].get('blocking') is True}
    if unresolved:
        raise LightweightError(
            'unresolved critical hole reference remains in L1; cannot materialize a complete BCS',
            code='LIGHTWEIGHT_UNRESOLVED_HOLE_REF', holes=sorted(unresolved))

    scope_id = _scope_id(snapshot.get('scope')) or snapshot.get('scope_id')
    profile_id = _profile_id(snapshot.get('profile')) or snapshot.get('profile_id') or snapshot.get('language_profile')
    if not scope_id and isinstance(snapshot.get('scopes'), Mapping) and len(snapshot['scopes']) == 1:
        scope_id = next(iter(snapshot['scopes'].keys()))
    if not profile_id and isinstance(snapshot.get('profiles'), Mapping) and len(snapshot['profiles']) == 1:
        profile_id = next(iter(snapshot['profiles'].keys()))
    if not _id_ok(scope_id):
        raise LightweightError('snapshot must supply a valid scope id', code='LIGHTWEIGHT_SCOPE_ID')
    if not _id_ok(profile_id):
        raise LightweightError('snapshot must supply a valid profile id', code='LIGHTWEIGHT_PROFILE_ID')

    goal_obj = resolved.get('goal')
    if isinstance(goal_obj, str):
        goal_text = goal_obj
    elif isinstance(goal_obj, Mapping):
        goal_text = goal_obj.get('statement')
    else:
        goal_text = None
    if not isinstance(goal_text, str) or not goal_text:
        raise LightweightError('L1 goal.statement is required for BCS', code='LIGHTWEIGHT_GOAL')
    goal_text = _check_text(goal_text, 'goal')

    contract = resolved.get('contract')
    if not isinstance(contract, Mapping):
        raise LightweightError('L1 contract is required for BCS projection',
                               code='LIGHTWEIGHT_CONTRACT')

    inputs = {}
    raw_inputs = contract.get('inputs')
    input_rows = []
    if isinstance(raw_inputs, list):
        input_rows = [(index, row.get('name'), row.get('type'))
                      for index, row in enumerate(raw_inputs)
                      if isinstance(row, Mapping)]
        if len(input_rows) != len(raw_inputs):
            raise LightweightError('contract input must be an object',
                                   code='LIGHTWEIGHT_INPUT')
    elif isinstance(raw_inputs, Mapping):
        input_rows = [(name, name, type_value) for name, type_value in raw_inputs.items()]
    elif raw_inputs is not None:
        raise LightweightError('contract.inputs must be a list or object',
                               code='LIGHTWEIGHT_INPUT')
    for index, name, type_value in input_rows:
        if not _id_ok(name):
            raise LightweightError(
                'public input symbol must be a compact Id: ' + str(name),
                code='LIGHTWEIGHT_INPUT_ID', field=f'inputs[{index}].name')
        if name in inputs:
            raise LightweightError('duplicate contract input: ' + name,
                                   code='LIGHTWEIGHT_DUPLICATE_INPUT')
        if isinstance(type_value, Mapping) and set(type_value.keys()) == {'hole'}:
            hole_id = type_value['hole']
            if hole_id not in hole_defs or hole_defs[hole_id].get('blocking') is True:
                raise LightweightError('input type hole is unresolved',
                                       code='LIGHTWEIGHT_UNRESOLVED_CRITICAL_HOLE')
            inputs[name] = 'ty_unknown'
            continue
        inputs[name] = _type_id(type_value if isinstance(type_value, Mapping) else {'unknown': True}, snapshot)

    output = contract.get('output')
    if isinstance(output, Mapping) and set(output.keys()) == {'hole'}:
        hole_id = output['hole']
        if hole_id not in hole_defs or hole_defs[hole_id].get('blocking') is True:
            raise LightweightError('output type hole is unresolved',
                                   code='LIGHTWEIGHT_UNRESOLVED_CRITICAL_HOLE')
        result = 'ty_unknown'
    else:
        result = _type_id(output if isinstance(output, Mapping) else {'unknown': True}, snapshot)

    terms = {}
    groups = {'requires': [], 'ensures': [], 'effects': []}
    counter = 0

    def add_clause(group, item):
        nonlocal counter
        if isinstance(item, Mapping) and set(item.keys()) == {'hole'}:
            hole_id = item['hole']
            if hole_id not in hole_defs or hole_defs[hole_id].get('blocking') is True:
                raise LightweightError(
                    'unresolved critical clause hole cannot be materialized into BCS',
                    code='LIGHTWEIGHT_UNRESOLVED_CRITICAL_HOLE', group=group)
            return
        text = _clause_text(item, group)
        if not isinstance(text, str) or not text:
            raise LightweightError('BCS text must be nonempty',
                                   code='LIGHTWEIGHT_TEXT', field=group)
        # Oversized critical clauses are sharded without truncation; callers
        # fetch all referenced shards before execution.
        for start in range(0, len(text), 512):
            counter += 1
            term_id = 'c' + str(counter)
            terms[term_id] = text[start:start + 512]
            groups[group].append(term_id)

    for group in ('requires', 'ensures', 'effects'):
        raw = contract.get(group, [])
        if raw is None:
            raw = []
        if not isinstance(raw, list):
            raise LightweightError(f'contract.{group} must be a list',
                                   code='LIGHTWEIGHT_CLAUSE_LIST', field=group)
        for item in raw:
            add_clause(group, item)

    # L1 goal obligations are independent checkable requirements; keep them
    # in ensures rather than silently dropping them from the compact view.
    goal_obligations = goal_obj.get('obligations') if isinstance(goal_obj, Mapping) else None
    existing_ensures = {terms[ref] for ref in groups['ensures']}
    for obligation in goal_obligations or []:
        if not isinstance(obligation, str) or not obligation or obligation in existing_ensures:
            continue
        add_clause('ensures', obligation)
        existing_ensures.add(obligation)
    if not groups['ensures']:
        raise LightweightError('BCS requires at least one ensures clause',
                               code='LIGHTWEIGHT_ENSURES_REQUIRED', field='ensures')

    # Empty effects is confirmed only when no unresolved effect hole exists.
    effect_holes = [row for row in (resolved.get('holes') or [])
                    if isinstance(row, Mapping) and row.get('kind') == 'effect'
                    and not (snapshot.get('resolved_holes') or {}).get(row.get('id'))]
    if (effect_holes or snapshot.get('unresolved_effects')
            or snapshot.get('effects_confirmed') is False
            or str(snapshot.get('effects_status') or '').upper() in {'UNKNOWN', 'UNRESOLVED'}):
        raise LightweightError('effect status is unresolved and cannot be treated as empty',
                               code='LIGHTWEIGHT_UNRESOLVED_EFFECT')

    facts = {}
    existing_facts = snapshot.get('facts') or snapshot.get('fact_slots')
    if isinstance(existing_facts, Mapping):
        for key, row in existing_facts.items():
            if not _id_ok(key) or not isinstance(row, Mapping):
                continue
            if not all(field in row for field in ('value', 'knowledge', 'refs', 'critical')):
                continue
            facts[key] = copy.deepcopy(dict(row))
    for index, assumption in enumerate(resolved.get('assumptions') or [], 1):
        if not isinstance(assumption, str) or not assumption:
            continue
        key = 'a' + str(index)
        while key in facts:
            key = key + '_x'
        facts[key] = dict(value=_check_text(assumption, 'assumptions'),
                          knowledge='ASSUMED', refs=[], critical=False)
    for index, hole in enumerate(resolved.get('holes') or [], 1):
        if not isinstance(hole, Mapping) or hole.get('blocking') is True:
            continue
        hole_id = hole.get('id')
        key = hole_id if _id_ok(hole_id) else 'h' + str(index)
        while key in facts:
            key = key + '_x'
        text = hole.get('question') or hole.get('description')
        if isinstance(text, str) and text:
            facts[key] = dict(value=_check_text(text, 'holes'),
                              knowledge='UNKNOWN', refs=[], critical=False)

    if any(row.get('critical') is True and row.get('knowledge') != 'KNOWN'
           for row in facts.values() if isinstance(row, Mapping)):
        raise LightweightError('critical fact is not KNOWN; cannot materialize a complete BCS',
                               code='LIGHTWEIGHT_UNRESOLVED_CRITICAL_FACT')

    bcs = {
        'goal': goal_text,
        'inputs': inputs,
        'result': result,
        'terms': terms,
        'requires': groups['requires'],
        'ensures': groups['ensures'],
        'effects': groups['effects'],
        'facts': facts,
        'scope': scope_id,
        'profile': profile_id,
    }
    _validate_wire('BCS', bcs)
    validate_links(bcs, snapshot)
    return bcs


# ---------------------------------------------------------------------------
# Cross-object link validation


def _validate_wire(root, value):
    if root != 'Plan' or not isinstance(value, Mapping) or value.get('kind') == PLAN_KIND:
        document = schema_for_view(root)
    else:
        document = schema_for_view(root)
    validator = Draft202012Validator(document)
    errors = sorted(validator.iter_errors(value),
                    key=lambda error: (-len(list(error.absolute_path)),
                                       str(error.path), error.message))
    if errors:
        first = errors[0]
        raise LightweightError(
            f'{root} schema: {first.json_path}: {first.message}',
            code='LIGHTWEIGHT_SCHEMA', field=first.json_path,
            constraint=first.validator, expected=first.validator_value,
            actual=first.instance)


def _require_term(ref, terms, field):
    if not isinstance(ref, str) or ref not in terms:
        raise LightweightError(f'{field} references unknown term {ref!r}',
                               code='LIGHTWEIGHT_UNKNOWN_TERM', field=field, actual=ref)
    if _is_bare_hash(terms[ref]):
        raise LightweightError('term value is a bare hash, not original clause text',
                               code='LIGHTWEIGHT_BARE_HASH', field=field + '.' + ref)


def _check_terms_groups(bcs):
    terms = bcs.get('terms') or {}
    groups = {}
    for group in ('requires', 'ensures', 'effects'):
        refs = bcs.get(group) or []
        if len(refs) != len(set(refs)):
            raise LightweightError('duplicate term reference in ' + group,
                                   code='LIGHTWEIGHT_DUPLICATE_TERM', field=group)
        for ref in refs:
            _require_term(ref, terms, group)
        groups[group] = set(refs)
    for left, right in (('requires', 'ensures'), ('requires', 'effects'), ('ensures', 'effects')):
        overlap = groups[left] & groups[right]
        if overlap:
            raise LightweightError('term groups are not mutually exclusive: ' + ', '.join(sorted(overlap)),
                                   code='LIGHTWEIGHT_TERM_GROUP_OVERLAP')
    covered = groups['requires'] | groups['ensures'] | groups['effects']
    missing = set(terms) - covered
    if missing:
        raise LightweightError('terms are not covered by requires/ensures/effects: ' + ', '.join(sorted(missing)),
                               code='LIGHTWEIGHT_TERM_COVERAGE')
    for key, value in terms.items():
        _check_text(value, 'terms.' + key)
    for ref in list((bcs.get('inputs') or {}).values()) + [bcs.get('result')]:
        if not _id_ok(ref):
            raise LightweightError('type description ref must be a compact Id',
                                   code='LIGHTWEIGHT_TYPE_REF')


def _check_fact(ref, fact, snapshot, valid_refs, field):
    if not isinstance(fact, Mapping):
        raise LightweightError('fact must be an object', code='LIGHTWEIGHT_FACT', field=field)
    _validate_wire('Fact', fact)
    _check_text(fact['value'], field + '.value')
    if _is_bare_hash(fact['value']):
        raise LightweightError('fact value is a bare hash, not a proposition',
                               code='LIGHTWEIGHT_BARE_HASH', field=field + '.value')
    if fact['knowledge'] == 'KNOWN' and not fact['refs']:
        raise LightweightError('KNOWN fact requires source refs',
                               code='LIGHTWEIGHT_KNOWN_WITHOUT_SOURCE', field=field + '.refs')
    for source in fact['refs']:
        if not _id_ok(source):
            raise LightweightError('fact source ref must be a compact Id',
                                   code='LIGHTWEIGHT_FACT_REF', field=field + '.refs')
        if valid_refs is not None and source not in valid_refs:
            raise LightweightError('fact source ref does not resolve in snapshot: ' + source,
                                   code='LIGHTWEIGHT_FACT_REF_UNRESOLVED',
                                   field=field + '.refs', actual=source)


def _validate_bcs_links(bcs, snapshot):
    _validate_wire('BCS', bcs)
    _check_terms_groups(bcs)
    if not _known_scope(snapshot, bcs['scope']):
        raise LightweightError('scope ref does not resolve in snapshot: ' + str(bcs['scope']),
                               code='LIGHTWEIGHT_SCOPE_UNRESOLVED', field='$.scope')
    if not _known_profile(snapshot, bcs['profile']):
        raise LightweightError('profile ref does not resolve in snapshot: ' + str(bcs['profile']),
                               code='LIGHTWEIGHT_PROFILE_UNRESOLVED', field='$.profile')
    for name, ref in (bcs.get('inputs') or {}).items():
        if not _id_ok(name) or resolve_type_ref(ref, snapshot) is None:
            raise LightweightError('input type description does not resolve: ' + str(ref),
                                   code='LIGHTWEIGHT_TYPE_UNRESOLVED',
                                   field='$.inputs.' + str(name))
    if resolve_type_ref(bcs.get('result'), snapshot) is None:
        raise LightweightError('result type description does not resolve: ' + str(bcs.get('result')),
                               code='LIGHTWEIGHT_TYPE_UNRESOLVED', field='$.result')
    if not bcs.get('effects') and (
            snapshot.get('unresolved_effects') or snapshot.get('effect_holes')
            or snapshot.get('effects_confirmed') is False
            or str(snapshot.get('effects_status') or '').upper() in {'UNKNOWN', 'UNRESOLVED'}):
        raise LightweightError('effects are unresolved and cannot be treated as empty',
                               code='LIGHTWEIGHT_UNRESOLVED_EFFECT', field='$.effects')
    refs = _snapshot_valid_refs(snapshot)
    for key, fact in (bcs.get('facts') or {}).items():
        _check_fact(key, fact, snapshot, refs, '$.facts.' + key)
        if fact.get('critical') is True and fact.get('knowledge') != 'KNOWN':
            raise LightweightError(
                'critical fact is unresolved; complete contract cannot proceed',
                code='LIGHTWEIGHT_UNRESOLVED_CRITICAL_FACT', field='$.facts.' + key)
    for fact in (bcs.get('facts') or {}).values():
        if fact.get('knowledge') != 'KNOWN' and fact.get('critical') is True:
            raise LightweightError('critical fact is not KNOWN',
                                   code='LIGHTWEIGHT_UNRESOLVED_CRITICAL_FACT')


def _external_names(snapshot):
    names = set()
    bcs = snapshot.get('bcs') if isinstance(snapshot.get('bcs'), Mapping) else {}
    names.update(bcs.get('inputs', {}).keys())
    scope = snapshot.get('symbol_scope')
    if isinstance(scope, Mapping):
        for row in scope.get('external') or []:
            if isinstance(row, str):
                names.add(row)
            elif isinstance(row, Mapping):
                for key in ('id', 'name'):
                    if isinstance(row.get(key), str):
                        names.add(row[key])
    for row in snapshot.get('external_symbols') or []:
        if isinstance(row, str):
            names.add(row)
        elif isinstance(row, Mapping):
            for key in ('id', 'name'):
                if isinstance(row.get(key), str):
                    names.add(row[key])
    return names


def _authorized_values(snapshot):
    values = set()
    for key in ('scope_values', 'authorized_values', 'authorized'):
        value = snapshot.get(key)
        if isinstance(value, Mapping):
            values.update(str(k) for k in value.keys())
        elif isinstance(value, list):
            values.update(str(row) for row in value if isinstance(row, str))
    scope = snapshot.get('scope')
    if isinstance(scope, Mapping):
        for key in ('values', 'authorized_values', 'authorized'):
            value = scope.get(key)
            if isinstance(value, Mapping):
                values.update(str(k) for k in value.keys())
            elif isinstance(value, list):
                values.update(str(row) for row in value if isinstance(row, str))
    return values


def _permission_for(candidate):
    if not isinstance(candidate, Mapping):
        return None
    permission = candidate.get('permission') if isinstance(candidate.get('permission'), Mapping) else None
    candidate_class = candidate.get('candidate_class')
    if permission is not None:
        formal = permission.get('formal_candidate') is True
        reference_only = permission.get('reference_only') is True
        allowed = permission.get('plan_reference_allowed') is True
        conflict = formal and reference_only
        if candidate.get('binding_authorized') is True or candidate.get('executable') is True:
            conflict = True
        return dict(formal_candidate=formal and not conflict,
                    reference_only=reference_only or not formal,
                    plan_reference_allowed=allowed and formal and not reference_only and not conflict,
                    conflict=conflict)
    if candidate_class is not None:
        formal = candidate_class == 'formal_candidate'
        reference_only = candidate_class == 'reference_candidate'
        conflict = formal and reference_only
        if candidate.get('binding_authorized') is True or candidate.get('executable') is True:
            conflict = True
        return dict(formal_candidate=formal and not conflict,
                    reference_only=reference_only or not formal,
                    plan_reference_allowed=formal and not reference_only and not conflict,
                    conflict=conflict)
    return None


def _check_use(alias, snapshot, field):
    candidates = snapshot.get('candidates')
    if not isinstance(candidates, Mapping):
        candidates = {}
    candidate = candidates.get(alias)
    if not isinstance(candidate, Mapping):
        raise LightweightError('use references an unprojected candidate alias: ' + str(alias),
                               code='LIGHTWEIGHT_USE_UNPROJECTED', field=field, actual=alias)
    permission = _permission_for(candidate)
    if permission is None:
        raise LightweightError('use candidate lacks an explicit permission entry: ' + str(alias),
                               code='LIGHTWEIGHT_USE_PERMISSION_UNKNOWN', field=field, actual=alias)
    if permission['conflict']:
        raise LightweightError('use candidate has conflicting permission flags: ' + str(alias),
                               code='LIGHTWEIGHT_USE_PERMISSION_CONFLICT', field=field, actual=alias)
    if permission['reference_only'] or not permission['formal_candidate']:
        raise LightweightError('use cannot adopt a reference-only candidate: ' + str(alias),
                               code='LIGHTWEIGHT_REFERENCE_ONLY', field=field, actual=alias)
    if not permission['plan_reference_allowed']:
        raise LightweightError('use candidate is not authorized for plan reference: ' + str(alias),
                               code='LIGHTWEIGHT_USE_NOT_AUTHORIZED', field=field, actual=alias)
    compatibility = candidate.get('compatibility')
    if isinstance(compatibility, Mapping) and compatibility.get('status') == 'FAIL':
        raise LightweightError('use candidate has a failed contract check: ' + str(alias),
                               code='LIGHTWEIGHT_USE_INCOMPATIBLE', field=field, actual=alias)
    return candidate


def _type_for_out(out, snapshot):
    for key in ('out_types', 'outputs', 'output_types'):
        table = snapshot.get(key)
        if isinstance(table, Mapping) and out in table:
            return table[out]
    return None


def _same_type(left, right, snapshot=None):
    if left is None or right is None:
        return True
    if left == right:
        return True
    left_desc = resolve_type_ref(left, snapshot or {}) if isinstance(left, str) else None
    right_desc = resolve_type_ref(right, snapshot or {}) if isinstance(right, str) else None
    if left_desc and right_desc:
        return left_desc.get('domain') == right_desc.get('domain')
    return False


def _validate_plan_links(plan, snapshot, *, expanded=False):
    if not expanded:
        _validate_wire('Plan', plan)
    if plan.get('kind') != PLAN_KIND:
        raise LightweightError('Plan kind must be ' + PLAN_KIND,
                               code='LIGHTWEIGHT_VERSION', field='$.kind')
    if 'schema_version' in plan and plan['schema_version'] not in (PLAN_KIND, None):
        raise LightweightError('Plan schema_version cannot switch to legacy',
                               code='LIGHTWEIGHT_VERSION', field='$.schema_version')
    bcs = snapshot.get('bcs') if isinstance(snapshot.get('bcs'), Mapping) else None
    if bcs is None and isinstance(plan.get('bcs'), Mapping):
        bcs = plan['bcs']
    if bcs is not None:
        _validate_bcs_links(bcs, snapshot)
    terms = _snapshot_terms(snapshot)
    if not terms and bcs is not None:
        terms = bcs.get('terms') or {}
    if not isinstance(terms, Mapping):
        terms = {}
    if not terms:
        raise LightweightError('Plan requires the snapshot/BCS term dictionary for rule/check refs',
                               code='LIGHTWEIGHT_TERMS_MISSING', field='$.steps')
    external = _external_names(snapshot)
    scope_values = _authorized_values(snapshot)
    steps = plan.get('steps')
    if not isinstance(steps, list) or not steps:
        raise LightweightError('Plan must contain steps', code='LIGHTWEIGHT_PLAN_EMPTY')

    output_owner = {}
    produced_types = {}
    state_writes = {}
    step_ids = []
    reserved_step_ids = {('s' + str(i + 1)) for i in range(len(steps))}
    for index, step in enumerate(steps):
        if not isinstance(step, Mapping):
            raise LightweightError('step must be an object', code='LIGHTWEIGHT_STEP', field=f'$.steps[{index}]')
        step_id = step.get('id') if expanded and isinstance(step.get('id'), str) else 's' + str(index + 1)
        step_ids.append(step_id)
        out = step.get('out')
        if not _id_ok(out):
            raise LightweightError('step out must be a compact Id', code='LIGHTWEIGHT_OUT',
                                   field=f'$.steps[{index}].out')
        if out in output_owner:
            raise LightweightError('duplicate output ID in plan: ' + out,
                                   code='LIGHTWEIGHT_DUPLICATE_OUT',
                                   field=f'$.steps[{index}].out', actual=out)
        if out in external or out in scope_values:
            raise LightweightError('local output shadows an external/authorized symbol: ' + out,
                                   code='LIGHTWEIGHT_OUTPUT_SHADOWS_EXTERNAL',
                                   field=f'$.steps[{index}].out', actual=out)
        if not expanded and out in reserved_step_ids:
            raise LightweightError('local output collides with a generated step ID: ' + out,
                                   code='LIGHTWEIGHT_OUTPUT_COLLIDES_STEP_ID',
                                   field=f'$.steps[{index}].out', actual=out)
        output_owner[out] = index
        out_type = _type_for_out(out, snapshot)
        if out_type is None and isinstance(step.get('use'), str):
            candidates = snapshot.get('candidates') if isinstance(snapshot.get('candidates'), Mapping) else {}
            candidate = candidates.get(step['use']) if isinstance(candidates, Mapping) else None
            if isinstance(candidate, Mapping) and isinstance(candidate.get('output'), Mapping):
                out_type = candidate['output']
        if out_type is not None:
            produced_types[out] = out_type

    edges = []
    for index, step in enumerate(steps):
        step_id = step_ids[index]
        has_use = isinstance(step.get('use'), str) and bool(step.get('use'))
        has_do = isinstance(step.get('do'), str) and bool(step.get('do'))
        if has_use == has_do:
            raise LightweightError('step must contain exactly one of use or do',
                                   code='LIGHTWEIGHT_STEP_BRANCH', field=f'$.steps[{index}]')
        inputs = step.get('in') or []
        if not isinstance(inputs, list):
            raise LightweightError('step.in must be a list', code='LIGHTWEIGHT_INPUTS',
                                   field=f'$.steps[{index}].in')
        for ref in inputs:
            if not isinstance(ref, str):
                raise LightweightError('step.in reference must be a string',
                                       code='LIGHTWEIGHT_INPUT_REF', field=f'$.steps[{index}].in')
            if ref in output_owner:
                producer = output_owner[ref]
                if producer == index:
                    raise LightweightError('step uses its own output as input',
                                           code='LIGHTWEIGHT_SELF_REFERENCE',
                                           field=f'$.steps[{index}].in', actual=ref)
                edges.append((producer, index))
            elif ref in external or ref in scope_values:
                continue
            else:
                raise LightweightError('step.in reference has no input/scope/prior-out source: ' + ref,
                                       code='LIGHTWEIGHT_INPUT_SOURCE',
                                       field=f'$.steps[{index}].in', actual=ref)
        after = step.get('after') or []
        if not isinstance(after, list):
            raise LightweightError('step.after must be a list', code='LIGHTWEIGHT_AFTER',
                                   field=f'$.steps[{index}].after')
        for ref in after:
            if ref not in output_owner:
                raise LightweightError('after references an unknown output: ' + str(ref),
                                       code='LIGHTWEIGHT_UNDEFINED_AFTER',
                                       field=f'$.steps[{index}].after', actual=ref)
            producer = output_owner[ref]
            if producer == index:
                raise LightweightError('after references the current output: ' + ref,
                                       code='LIGHTWEIGHT_SELF_REFERENCE',
                                       field=f'$.steps[{index}].after', actual=ref)
            edges.append((producer, index))

        checks = step.get('checks')
        if not isinstance(checks, list) or not checks:
            raise LightweightError('every step requires at least one check clause',
                                   code='LIGHTWEIGHT_EMPTY_CHECKS',
                                   field=f'$.steps[{index}].checks')
        for ref in checks:
            if terms:
                _require_term(ref, terms, f'$.steps[{index}].checks')
        rules = step.get('rules') or []
        for ref in rules:
            if terms:
                _require_term(ref, terms, f'$.steps[{index}].rules')
        effects = step.get('effects')
        if effects is not None:
            if not isinstance(effects, list):
                raise LightweightError('step.effects must be a list',
                                       code='LIGHTWEIGHT_EFFECTS', field=f'$.steps[{index}].effects')
            for ref in effects:
                if terms:
                    _require_term(ref, terms, f'$.steps[{index}].effects')
                if bcs is not None and ref not in (bcs.get('effects') or []):
                    raise LightweightError('step effect is not in the complete BCS effect set: ' + str(ref),
                                           code='LIGHTWEIGHT_EFFECT_NOT_ALLOWED',
                                           field=f'$.steps[{index}].effects', actual=ref)
        if has_do:
            # Explicit external writes are never a clause-reference diagnostic.
            # A missing effect reference may be observed, but an unapproved
            # operation must still stop before L3.
            operation = step['do'].casefold()
            write_call = re.search(
                r'\b(?:requests|httpx)\.(?:post|put|patch|delete)\s*\(|'
                r'\b(?:os\.remove|os\.unlink|subprocess\.run)\s*\(|'
                r'\bopen\s*\([^\n]*,[^\n]*["\'](?:w|a|x)[bt]?["\']',
                operation)
            # BCS effect clauses describe behavior, not operator authority.
            # This compact projection has no structured external-write grant.
            if write_call:
                raise LightweightError('do contains an unauthorized external side effect',
                                       code='LIGHTWEIGHT_UNAUTHORIZED_EFFECT',
                                       field=f'$.steps[{index}].do')
            ensures = set((bcs or {}).get('ensures') or [])
            if ensures and not (set(checks) & ensures) and not _diagnostic_clause_coverage.get():
                raise LightweightError('each do step needs an acceptance check in ensures',
                                       code='LIGHTWEIGHT_DO_ACCEPTANCE',
                                       field=f'$.steps[{index}].checks')
        if has_use:
            _check_use(step['use'], snapshot, f'$.steps[{index}].use')
        if 'suggest' in step and not has_do:
            raise LightweightError('suggest is only valid with do',
                                   code='LIGHTWEIGHT_SUGGEST_DO_ONLY', field=f'$.steps[{index}].suggest')

        when = step.get('when')
        otherwise = step.get('otherwise')
        if (when is None) != (otherwise is None):
            raise LightweightError('when and otherwise must be supplied together',
                                   code='LIGHTWEIGHT_FALLBACK_PAIR', field=f'$.steps[{index}]')
        if when is not None:
            if when not in output_owner or output_owner[when] >= index:
                raise LightweightError('when must reference a prior output',
                                       code='LIGHTWEIGHT_WHEN_UNDEFINED',
                                       field=f'$.steps[{index}].when', actual=when)
            when_type = produced_types.get(when)
            if when_type is not None:
                if isinstance(when_type, Mapping):
                    bool_ok = when_type == {'builtin': 'bool'}
                elif isinstance(when_type, str):
                    desc = resolve_type_ref(when_type, snapshot) or {}
                    bool_ok = (str(desc.get('domain', '')).endswith(':bool')
                               or desc.get('type') == {'builtin': 'bool'}
                               or 'bool' in str(desc.get('description') or '').lower())
                else:
                    bool_ok = False
                if not bool_ok:
                    raise LightweightError('when must reference a boolean output',
                                           code='LIGHTWEIGHT_WHEN_TYPE',
                                           field=f'$.steps[{index}].when')
            if otherwise in output_owner:
                if output_owner[otherwise] >= index:
                    raise LightweightError('otherwise must reference an already available value',
                                           code='LIGHTWEIGHT_OTHERWISE_FORWARD',
                                           field=f'$.steps[{index}].otherwise', actual=otherwise)
            elif otherwise not in external and otherwise not in scope_values:
                raise LightweightError('otherwise is undefined: ' + str(otherwise),
                                       code='LIGHTWEIGHT_OTHERWISE_UNDEFINED',
                                       field=f'$.steps[{index}].otherwise', actual=otherwise)
            if otherwise in output_owner:
                other_type = produced_types.get(otherwise)
                if not _same_type(when_type, other_type, snapshot):
                    raise LightweightError('otherwise type differs from when type',
                                           code='LIGHTWEIGHT_OTHERWISE_TYPE',
                                           field=f'$.steps[{index}].otherwise')

        state = step.get('state')
        if state is not None:
            if not _id_ok(state):
                raise LightweightError('state must be a compact Id',
                                       code='LIGHTWEIGHT_STATE', field=f'$.steps[{index}].state')
            if state in state_writes:
                raise LightweightError('conflicting conditional/state write: ' + state,
                                       code='LIGHTWEIGHT_STATE_WRITE_CONFLICT',
                                       field=f'$.steps[{index}].state', actual=state)
            state_writes[state] = index
            states = snapshot.get('states')
            if isinstance(states, (Mapping, list)) and state not in states:
                raise LightweightError('state is not supported by snapshot: ' + state,
                                       code='LIGHTWEIGHT_STATE_UNSUPPORTED',
                                       field=f'$.steps[{index}].state')
        variant = step.get('variant')
        if variant is not None:
            if not _id_ok(variant):
                raise LightweightError('variant must be a compact Id',
                                       code='LIGHTWEIGHT_VARIANT',
                                       field=f'$.steps[{index}].variant')
            variants = snapshot.get('variants')
            if isinstance(variants, (Mapping, list)) and variant not in variants:
                raise LightweightError('variant is not supported by snapshot: ' + variant,
                                       code='LIGHTWEIGHT_VARIANT_UNSUPPORTED',
                                       field=f'$.steps[{index}].variant')

    _assert_acyclic(step_ids, edges)
    for index, step in enumerate(steps):
        for ref in step.get('in') or []:
            if ref in output_owner and output_owner[ref] > index:
                raise LightweightError('step uses an output before its producer: ' + ref,
                                       code='LIGHTWEIGHT_FORWARD_REFERENCE',
                                       field=f'$.steps[{index}].in', actual=ref)
        for ref in step.get('after') or []:
            if ref in output_owner and output_owner[ref] > index:
                raise LightweightError('after references a later output: ' + ref,
                                       code='LIGHTWEIGHT_FORWARD_DEPENDENCY',
                                       field=f'$.steps[{index}].after', actual=ref)

    return_ref = plan.get('return')
    if return_ref not in output_owner:
        raise LightweightError('return must be an unconditionally available step out',
                               code='LIGHTWEIGHT_RETURN_NOT_OUT', field='$.return',
                               actual=return_ref)
    if bcs is not None:
        ensures = set(bcs.get('ensures') or [])
        checked = set()
        declared_effects = set()
        for step in steps:
            checked.update(step.get('checks') or [])
            declared_effects.update(step.get('effects') or [])
        missing = ensures - checked
        if missing and not _diagnostic_clause_coverage.get():
            raise LightweightError('plan does not cover ensures: ' + ', '.join(sorted(missing)),
                                   code='LIGHTWEIGHT_UNCOVERED_ENSURE', field='$.steps')
        effect_missing = set(bcs.get('effects') or []) - declared_effects
        if effect_missing and not _diagnostic_clause_coverage.get():
            raise LightweightError('plan does not cover effects: ' + ', '.join(sorted(effect_missing)),
                                   code='LIGHTWEIGHT_UNCOVERED_EFFECT', field='$.steps')
        if _critical_fact_open(snapshot):
            raise LightweightError('critical fact is unresolved; plan cannot proceed',
                                   code='LIGHTWEIGHT_UNRESOLVED_CRITICAL_FACT')


def _assert_acyclic(labels, edges):
    graph = {index: [] for index in range(len(labels))}
    for source, target in edges:
        graph.setdefault(source, []).append(target)
    state = {}
    stack = []

    def visit(node):
        state[node] = 1
        stack.append(node)
        for nxt in graph.get(node, ()):
            if state.get(nxt) == 1:
                cycle = stack[stack.index(nxt):] + [nxt]
                names = [labels[i] for i in cycle]
                raise LightweightError('plan dependency cycle: ' + ' -> '.join(names),
                                       code='LIGHTWEIGHT_PLAN_CYCLE', cycle=names)
            if state.get(nxt, 0) == 0:
                visit(nxt)
        stack.pop()
        state[node] = 2

    for node in range(len(labels)):
        if state.get(node, 0) == 0:
            visit(node)


def _validate_check_links(check, snapshot):
    _validate_wire('Check', check)
    scope = check.get('scope')
    if not _id_ok(scope):
        raise LightweightError('check scope must be a compact Id',
                               code='LIGHTWEIGHT_CHECK_SCOPE', field='$.scope')
    known_scopes = snapshot.get('scopes') or snapshot.get('runs') or snapshot.get('checks')
    if isinstance(known_scopes, (Mapping, list)) and scope not in known_scopes:
        scope_id = _scope_id(snapshot.get('scope'))
        if scope != scope_id:
            raise LightweightError('check scope does not resolve in snapshot: ' + scope,
                                   code='LIGHTWEIGHT_CHECK_SCOPE_UNRESOLVED', field='$.scope')
    refs = check.get('refs') or []
    valid = _snapshot_valid_refs(snapshot)
    if check.get('status') == 'PASS':
        if not refs:
            raise LightweightError('PASS check requires at least one receipt ref',
                                   code='LIGHTWEIGHT_PASS_WITHOUT_RECEIPT', field='$.refs')
        for ref in refs:
            if ref not in valid:
                raise LightweightError('PASS check receipt does not resolve in snapshot: ' + ref,
                                       code='LIGHTWEIGHT_PASS_WITHOUT_RECEIPT', field='$.refs')
    if check.get('status') == 'PASS' and snapshot.get('author') in {'teacher', 'model'}:
        raise LightweightError('teacher-authored Plan/Check cannot claim PASS',
                               code='LIGHTWEIGHT_TEACHER_PASS')


def _validate_event_links(event, snapshot):
    _validate_wire('Event', event)
    terms = _snapshot_terms(snapshot)
    valid = _snapshot_valid_refs(snapshot)
    model_holes = _model_holes(snapshot)
    valid.update(model_holes)
    valid.update(_snapshot_terms(snapshot).keys())
    valid.update(_snapshot_inputs(snapshot).keys())
    for ref in event.get('refs') or []:
        if _is_bare_hash(ref):
            raise LightweightError('event ref is a bare hash, not a semantic reference',
                                   code='LIGHTWEIGHT_BARE_HASH', field='$.refs')
        if valid and ref not in valid:
            raise LightweightError('event ref does not resolve in snapshot: ' + ref,
                                   code='LIGHTWEIGHT_EVENT_REF_UNRESOLVED', field='$.refs')
    rules = event.get('rules') or []
    if rules and not terms:
        raise LightweightError('Event rules require the snapshot/BCS term dictionary',
                               code='LIGHTWEIGHT_TERMS_MISSING', field='$.rules')
    for ref in rules:
        if ref not in terms:
            raise LightweightError('event rule does not resolve in terms: ' + ref,
                                   code='LIGHTWEIGHT_EVENT_RULE_UNRESOLVED', field='$.rules')
    refs = set(event.get('refs') or [])
    if event.get('route') == 'ASK' and refs and refs <= model_holes:
        raise LightweightError('ASK may not rely solely on model-authored holes',
                               code='LIGHTWEIGHT_ASK_MODEL_HOLE_ONLY', field='$.refs')
    if event.get('route') == 'NEXT' and _critical_fact_open(snapshot):
        raise LightweightError('NEXT is forbidden while a critical fact is unresolved',
                               code='LIGHTWEIGHT_NEXT_WITH_CRITICAL_FACT', field='$.route')


def validate_links(record: dict, snapshot: dict) -> None:
    """Validate a compact record and every cross-object link against snapshot.

    Structural JSON Schema checks run first.  Semantic checks then reject
    dangling type/term/fact/scope/profile refs, incomplete BCS term coverage,
    reference-only use, duplicate/shadowed outputs, cycles, undefined fallback,
    missing acceptance clauses, uncovered ensures/effects, PASS without
    receipts, model-hole-only ASK, and NEXT with unresolved critical facts.
    """
    record = _as_mapping(record, 'record')
    snapshot = _snapshot(record, snapshot)
    if 'route' in record and 'origin' in record and 'node' in record:
        _validate_event_links(record, snapshot)
        return None
    if 'goal' in record and 'terms' in record and 'profile' in record:
        _validate_bcs_links(record, snapshot)
        return None
    if record.get('kind') == PLAN_KIND or ('steps' in record and 'return' in record):
        expanded = (record.get('view') == LIGHTWEIGHT_VIEW
                    or 'lossless_v1' in record or 'strict_validation' in record)
        _validate_plan_links(record, snapshot, expanded=expanded)
        return None
    if 'value' in record and 'knowledge' in record and 'refs' in record:
        _validate_wire('Fact', record)
        _check_fact('fact', record, snapshot, _snapshot_valid_refs(snapshot), '$')
        return None
    if 'status' in record and 'refs' in record and 'scope' in record:
        _validate_check_links(record, snapshot)
        return None
    raise LightweightError('record does not match Fact/BCS/Plan/Check/Event',
                           code='LIGHTWEIGHT_ROOT')


# ---------------------------------------------------------------------------
# Expansion and lossless legacy round-trip


def _projection_snapshot(projection):
    projection = _as_mapping(projection, 'projection')
    snapshot = _snapshot(snapshot=projection)
    bcs = projection.get('bcs') if isinstance(projection.get('bcs'), Mapping) else None
    if bcs is not None:
        snapshot['bcs'] = copy.deepcopy(bcs)
        snapshot.setdefault('terms', copy.deepcopy(bcs.get('terms') or {}))
        snapshot.setdefault('inputs', copy.deepcopy(bcs.get('inputs') or {}))
        snapshot.setdefault('scope', bcs.get('scope'))
        snapshot.setdefault('profile', bcs.get('profile'))
    for key in ('candidates', 'symbol_scope', 'feedback'):
        if key in projection:
            snapshot.setdefault(key, copy.deepcopy(projection[key]))
    if 'snapshot' in projection and isinstance(projection['snapshot'], Mapping):
        for key, value in projection['snapshot'].items():
            snapshot.setdefault(key, copy.deepcopy(value))
    return snapshot


def _candidate_rows(snapshot):
    candidates = snapshot.get('candidates')
    if not isinstance(candidates, Mapping):
        return []
    rows = []
    for alias, row in candidates.items():
        if not isinstance(alias, str) or not isinstance(row, Mapping):
            continue
        item = copy.deepcopy(dict(row))
        item['_alias'] = alias
        rows.append(item)
    return rows


def _complete_proposal_for(step, expanded, projection, snapshot):
    """Return a complete teacher_schema.primitive_suggestion when supplied."""
    proposals = []
    for container in (projection, snapshot):
        if isinstance(container, Mapping):
            raw = container.get('proposals')
            if isinstance(raw, Mapping):
                proposals.extend(copy.deepcopy(row) for row in raw.values() if isinstance(row, Mapping))
            elif isinstance(raw, list):
                proposals.extend(copy.deepcopy(row) for row in raw if isinstance(row, Mapping))
            raw_map = container.get('proposals_by_out')
            if isinstance(raw_map, Mapping) and step.get('out') in raw_map:
                value = raw_map[step['out']]
                if isinstance(value, Mapping):
                    proposals.append(copy.deepcopy(value))
    suggest = step.get('suggest')
    for proposal in proposals:
        if suggest is not None and proposal.get('name') not in (suggest, 'proposal:' + str(suggest)):
            continue
        if suggest is None and proposal.get('related_task') != expanded.get('target'):
            continue
        # Check completeness against the frozen schema, without filling fields.
        try:
            from .teacher_schema import schema_for
            errors = list(Draft202012Validator(schema_for('primitive_suggestion_v012')).iter_errors(proposal))
        except Exception:
            errors = [1]
        if not errors:
            return proposal
    return None


def _legacy_v1_from_expanded(expanded, projection, snapshot):
    reasons = []
    steps_v1 = []
    proposals = []
    step_id_by_out = {step['output']: step['id'] for step in expanded['steps']}
    if any(step.get('when') is not None or step.get('otherwise') is not None for step in expanded['steps']):
        reasons.append('fallback_control_not_expressible_in_v1')
    if any(step.get('state') is not None or step.get('variant') is not None for step in expanded['steps']):
        reasons.append('state_or_variant_selection_not_losslessly_mappable')
    for step in expanded['steps']:
        if step['kind'] == 'primitive_ref':
            if not isinstance(step.get('primitive_id'), str) or not isinstance(step.get('revision'), (int, str)):
                reasons.append('primitive_binding_missing_id_or_revision')
            row = dict(
                id=step['id'], kind='primitive_ref', primitive_id=step.get('primitive_id'),
                revision=copy.deepcopy(step.get('revision')),
                inputs=copy.deepcopy(step.get('in') or []), output=step['out'],
            )
            if step.get('depends_on'):
                row['depends_on'] = copy.deepcopy(step['depends_on'])
            if step.get('constraints'):
                row['constraints'] = copy.deepcopy(step['constraints'])
            if step.get('effects_present') or step.get('effects'):
                row['effects'] = copy.deepcopy(step.get('effects_text') or step.get('effects') or [])
            if step.get('verification_obligations'):
                row['verification_obligations'] = copy.deepcopy(step['verification_obligations'])
            if step.get('state') is not None:
                row['state'] = {'selected': step['state']}
            if step.get('variant') is not None:
                row['variant'] = {'variant_id': step['variant']}
            steps_v1.append(row)
        else:
            proposal = _complete_proposal_for(step, expanded, projection, snapshot)
            if proposal is None:
                reasons.append('local_obligation_without_complete_proposal')
                continue
            proposals.append(proposal)
            row = dict(
                id=step['id'], kind='implementation_obligation',
                proposal_ref='proposal:' + str(proposal.get('name')),
                inputs=copy.deepcopy(step.get('in') or []), output=step['out'],
                constraints=copy.deepcopy(step.get('constraints') or [step.get('do') or 'local implementation']),
                allowed_effects=copy.deepcopy(step.get('allowed_effects') or []),
                verification_obligations=copy.deepcopy(step.get('verification_obligations') or []),
                description=step.get('do') or 'local implementation',
            )
            if not step.get('effects_present') and not step.get('allowed_effects'):
                row.pop('allowed_effects', None)
            if step.get('depends_on'):
                row['depends_on'] = copy.deepcopy(step['depends_on'])
            if step.get('state') is not None:
                row['state'] = {'selected': step['state']}
            if step.get('variant') is not None:
                row['variant'] = {'variant_id': step['variant']}
            steps_v1.append(row)
    if reasons:
        return None, sorted(set(reasons))
    legacy = {
        'kind': 'l2_behavior_plan',
        'schema_version': 'l2_behavior_plan_v1',
        'target': expanded.get('target') or 'unknown',
        'goal_ref': expanded.get('goal_ref') or 'L1:goal',
        'contract_ref': expanded.get('contract_ref') or 'L1:contract',
        'steps': steps_v1,
        'return': expanded['return'],
    }
    if proposals:
        legacy['proposals'] = proposals
    return legacy, []


def expand_plan(view: dict, projection: dict) -> dict:
    """Validate a compact Plan and expand short refs for Runtime/L3 consumption.

    The returned record always remains ``l2_behavior_plan_v2``.  ``legacy_v1``
    is populated only when every step maps without inventing proposals or
    dropping control; otherwise it stays ``None`` (no downgrade).
    """
    view = copy.deepcopy(_as_mapping(view, 'view'))
    projection = _as_mapping(projection, 'projection')
    if view.get('kind') != PLAN_KIND:
        raise LightweightError('compact view must be ' + PLAN_KIND,
                               code='LIGHTWEIGHT_VERSION', field='$.kind')
    if 'schema_version' in view:
        raise LightweightError('compact Plan must not carry a forged schema_version',
                               code='LIGHTWEIGHT_VERSION', field='$.schema_version')
    snapshot = _projection_snapshot(projection)
    _validate_wire('Plan', view)
    _validate_plan_links(view, snapshot)
    terms = copy.deepcopy(_snapshot_terms(snapshot))
    candidates = snapshot.get('candidates') if isinstance(snapshot.get('candidates'), Mapping) else {}
    steps = []
    output_to_step = {}
    for index, step in enumerate(view['steps']):
        step_id = 's' + str(index + 1)
        output_to_step[step['out']] = step_id
    for index, step in enumerate(view['steps']):
        step_id = 's' + str(index + 1)
        checks = list(step.get('checks') or [])
        rules = list(step.get('rules') or [])
        effects = list(step.get('effects') or [])
        expanded_step = {
            'id': step_id,
            'in': copy.deepcopy(step.get('in') or []),
            'inputs': copy.deepcopy(step.get('in') or []),
            'out': step['out'],
            'output': step['out'],
            'checks': checks,
            'rules': rules,
            'constraints': [terms.get(ref, ref) for ref in rules],
            'verification_obligations': [terms.get(ref, ref) for ref in checks],
            'effects': effects,
            'effects_present': 'effects' in step,
        }
        if isinstance(step.get('use'), str):
            candidate = candidates.get(step['use']) or {}
            expanded_step.update({
                'kind': 'primitive_ref',
                'use': step['use'],
                'primitive_id': candidate.get('id') if isinstance(candidate, Mapping) else None,
                'revision': copy.deepcopy(candidate.get('revision')) if isinstance(candidate, Mapping) else None,
                'effects_text': [terms.get(ref, ref) for ref in effects] if effects else copy.deepcopy(candidate.get('effects') or []),
            })
        else:
            expanded_step.update({
                'kind': 'implementation_obligation',
                'do': step['do'],
                'description': step['do'],
                'allowed_effects': [terms.get(ref, ref) for ref in effects],
            })
        if step.get('after'):
            expanded_step['depends_on'] = [output_to_step[ref] for ref in step['after']]
            expanded_step['after'] = copy.deepcopy(step['after'])
        for key in ('when', 'otherwise', 'state', 'variant', 'suggest'):
            if key in step:
                expanded_step[key] = copy.deepcopy(step[key])
        steps.append(expanded_step)

    node_id = projection.get('node_id') if isinstance(projection, Mapping) else None
    if not isinstance(node_id, str):
        node_id = snapshot.get('node_id') or snapshot.get('target')
    goal_ref = snapshot.get('goal_ref') or projection.get('goal_ref') or 'L1:goal'
    contract_ref = snapshot.get('contract_ref') or projection.get('contract_ref') or 'L1:contract'
    expanded = {
        'kind': PLAN_KIND,
        'schema_version': PLAN_KIND,
        'view': LIGHTWEIGHT_VIEW,
        'target': node_id,
        'goal_ref': goal_ref,
        'contract_ref': contract_ref,
        'terms': terms,
        'steps': steps,
        'return': view['return'],
        'strict_validation': 'NOT_APPLIED',
        'formal_pass': False,
        'binding_authorized': False,
        'executable': False,
        'training_eligible': False,
    }
    legacy, reasons = _legacy_v1_from_expanded(expanded, projection, snapshot)
    expanded['lossless_v1'] = legacy is not None
    expanded['non_lossless_reasons'] = reasons
    expanded['legacy_v1'] = legacy
    if legacy is not None:
        expanded['legacy_digest'] = None  # filled below without circular imports
        try:
            from .common.schema import digest as _digest
            expanded['legacy_digest'] = _digest(legacy)
        except Exception:
            pass
    return expanded


def project_plan(legacy_plan: dict, projection: dict) -> dict:
    """Project a canonical v1 plan into the compact view (best-effort round-trip).

    Used by round-trip acceptance tests and by Runtime when an explicit legacy
    plan is offered in lw/0.1 mode.  It refuses to invent term mappings,
    completes no missing proposal, and leaves non-lossless details untouched.
    """
    plan = copy.deepcopy(_as_mapping(legacy_plan, 'legacy_plan'))
    projection = _as_mapping(projection, 'projection')
    if plan.get('kind') != 'l2_behavior_plan':
        raise LightweightError('project_plan accepts l2_behavior_plan_v1 only',
                               code='LIGHTWEIGHT_VERSION')
    if plan.get('gaps') or plan.get('assumptions'):
        raise LightweightError('v1 gaps/assumptions cannot be dropped in a lossless compact projection',
                               code='LIGHTWEIGHT_NOT_LOSSLESS')
    snapshot = _projection_snapshot(projection)
    terms = _snapshot_terms(snapshot)
    text_to_term = {text: key for key, text in terms.items()}
    candidates = snapshot.get('candidates') if isinstance(snapshot.get('candidates'), Mapping) else {}
    id_to_alias = {}
    for alias, row in candidates.items():
        if isinstance(row, Mapping) and isinstance(row.get('id'), str):
            id_to_alias.setdefault(row['id'], alias)
    output_by_step = {step['id']: step['output'] for step in plan.get('steps') or []
                      if isinstance(step, Mapping)}
    proposals_by_name = {}
    for proposal in plan.get('proposals') or []:
        if isinstance(proposal, Mapping) and isinstance(proposal.get('name'), str):
            proposals_by_name[proposal['name']] = copy.deepcopy(proposal)
    steps = []
    for step in plan.get('steps') or []:
        if not isinstance(step, Mapping):
            raise LightweightError('legacy step must be an object', code='LIGHTWEIGHT_STEP')
        control = step.get('control')
        if isinstance(control, Mapping) and control.get('kind') not in (None, 'sequence'):
            raise LightweightError('v1 conditional/loop control cannot be dropped',
                                   code='LIGHTWEIGHT_NOT_LOSSLESS')
        if step.get('state') or step.get('variant'):
            raise LightweightError('v1 state/variant cannot be dropped',
                                   code='LIGHTWEIGHT_NOT_LOSSLESS')
        out = step['output']
        row = {'in': copy.deepcopy(step.get('inputs') or []), 'out': out}
        if step.get('kind') == 'primitive_ref':
            alias = id_to_alias.get(step.get('primitive_id'))
            if alias is None:
                raise LightweightError('no compact candidate alias for primitive: ' + str(step.get('primitive_id')),
                                       code='LIGHTWEIGHT_USE_UNPROJECTED')
            row['use'] = alias
        else:
            row['do'] = step.get('description') or ''
        if step.get('depends_on'):
            refs = []
            for dep in step['depends_on']:
                if dep not in output_by_step:
                    raise LightweightError('depends_on references unknown step: ' + str(dep),
                                           code='LIGHTWEIGHT_UNKNOWN_DEPENDENCY')
                refs.append(output_by_step[dep])
            row['after'] = refs
        checks = []
        for text in step.get('verification_obligations') or []:
            if text not in text_to_term:
                raise LightweightError('verification obligation has no compact term: ' + str(text),
                                       code='LIGHTWEIGHT_UNKNOWN_TERM')
            checks.append(text_to_term[text])
        if not checks:
            raise LightweightError('compact projection requires checks terms',
                                   code='LIGHTWEIGHT_EMPTY_CHECKS')
        row['checks'] = checks
        rules = []
        for text in step.get('constraints') or []:
            if text in text_to_term:
                rules.append(text_to_term[text])
        if rules:
            row['rules'] = rules
        effects = []
        source_key = 'effects' if step.get('kind') == 'primitive_ref' else 'allowed_effects'
        source_present = source_key in step
        source_effects = step.get(source_key) or []
        for text in source_effects:
            if text not in text_to_term:
                raise LightweightError('effect has no compact term: ' + str(text),
                                       code='LIGHTWEIGHT_UNKNOWN_TERM')
            effects.append(text_to_term[text])
        if source_present or effects:
            row['effects'] = effects
        if step.get('kind') == 'implementation_obligation' and isinstance(step.get('proposal_ref'), str):
            ref = step['proposal_ref']
            name = ref[9:] if ref.startswith('proposal:') else ref
            if name in proposals_by_name and _id_ok(name):
                row['suggest'] = name
        steps.append(row)
    compact = {'kind': PLAN_KIND, 'steps': steps, 'return': plan['return']}
    _validate_wire('Plan', compact)
    expanded = expand_plan(compact, projection)
    if not expanded.get('lossless_v1'):
        raise LightweightError('legacy plan cannot be losslessly projected: ' +
                               ','.join(expanded.get('non_lossless_reasons') or []),
                               code='LIGHTWEIGHT_NOT_LOSSLESS')
    return compact


__all__ = [
    'LEGACY_VIEW', 'LIGHTWEIGHT_VIEW', 'SUPPORTED_VIEWS', 'PLAN_KIND',
    'PLAN_SCHEMA_VERSION', 'LightweightError', 'normalize_view', 'schema_defs',
    'schema_for_view', 'plan_branch', 'bcs_branch', 'fact_branch', 'check_branch',
    'event_branch', 'id_schema', 'parse_json', 'validate_json_limits',
    'project_bcs', 'expand_plan', 'project_plan', 'validate_links',
    'resolve_type_ref',
]
