"""Lightweight L2 behavior plan (l2_behavior_plan_v1) and cold-start handoff.

This module is an additive Teacher-Harness surface.  It does not change the
frozen BIR/BCS/Primitive wire schemas or Validator semantics: strict BIR still
uses only BCS external symbols, while a lightweight plan may introduce local
logical IDs for intermediate behavior outputs.

Missing capabilities are represented as implementation obligations linked to
existing ``primitive_suggestion`` proposals.  Proposals are staged through the
existing ``stage_suggestion``/``ingest`` lane and never bound, installed,
promoted or written into the trusted catalog by this module.
"""
from __future__ import annotations

import copy
import re
from collections.abc import Mapping

from jsonschema import Draft202012Validator

from .common.feedback import failure
from .common.schema import SchemaError, digest, validate
from .common.storage import safe
from .primitive_ingest import ingest
from .teacher_schema import core_defs, primitive_suggestion
from .teacher_suggestions import stage_suggestion
from .teacher_tools import public

BEHAVIOR_PLAN_SCHEMA = 'l2_behavior_plan_v1'
BEHAVIOR_PLAN_KIND = 'l2_behavior_plan'
LOCAL_IMPLEMENTATION_EVIDENCE_SCHEMA = 'l2_local_implementation_evidence_v1'
LOCAL_IMPLEMENTATION_CANDIDATE_SCHEMA = 'l2_local_implementation_candidate_v1'
PLAN_SUGGESTION_LINK_KIND = 'l2-behavior-plan-suggestion'

DEFAULT_PLAN_LIMITS = {
    'max_text_chars': 8000,
    'max_array_items': 64,
    'max_plan_steps': 32,
    'max_plan_proposals': 16,
}

REVISION_SCHEMA = {
    'oneOf': [
        {'type': 'integer', 'minimum': 0},
        {'type': 'string', 'minLength': 1, 'maxLength': 64},
    ]
}


_FORMAT_CODES = frozenset({
    'BEHAVIOR_PLAN_INVALID', 'BEHAVIOR_PLAN_KIND', 'BEHAVIOR_PLAN_SCHEMA',
})
_AUTHORIZATION_CODES = frozenset({
    'BEHAVIOR_PLAN_PRIMITIVE_NOT_AUTHORIZED',
    'BEHAVIOR_PLAN_PRIMITIVE_REFERENCE_ONLY',
    'BEHAVIOR_PLAN_PRIMITIVE_PERMISSION_CONFLICT',
    'BEHAVIOR_PLAN_PRIMITIVE_INCOMPATIBLE',
})
_REFERENCE_CODES = frozenset({
    'BEHAVIOR_PLAN_DUPLICATE_STEP', 'BEHAVIOR_PLAN_DUPLICATE_OUTPUT',
    'BEHAVIOR_PLAN_OUTPUT_SHADOWS_EXTERNAL', 'BEHAVIOR_PLAN_STEP_ID_REF',
    'BEHAVIOR_PLAN_EXTERNAL_SOURCE', 'BEHAVIOR_PLAN_CYCLE',
    'BEHAVIOR_PLAN_UNKNOWN_DEPENDENCY', 'BEHAVIOR_PLAN_FORWARD_REFERENCE',
    'BEHAVIOR_PLAN_FORWARD_DEPENDENCY', 'BEHAVIOR_PLAN_DUPLICATE_PROPOSAL',
    'BEHAVIOR_PLAN_PROPOSAL_MISSING', 'BEHAVIOR_PLAN_PRIMITIVE_REVISION',
    'BEHAVIOR_PLAN_PRIMITIVE_VARIANT',
})


def _error_class_for(code):
    if code in _FORMAT_CODES:
        return 'FORMAT'
    if code in _AUTHORIZATION_CODES:
        return 'AUTHORIZATION'
    if code in _REFERENCE_CODES:
        return 'REFERENCE'
    return 'SEMANTIC'


class BehaviorPlanError(ValueError):
    """Structural or referential failure in a lightweight L2 behavior plan."""

    def __init__(self, reason, *, code='BEHAVIOR_PLAN_INVALID', error_class=None,
                 field=None, **details):
        self.code = code
        self.error_class = error_class or _error_class_for(code)
        self.field = field
        payload = dict(details, code=code, error_class=self.error_class)
        if field is not None:
            payload['field'] = field
        self.details = payload
        super().__init__(reason)


def _limits(limits=None):
    resolved = dict(DEFAULT_PLAN_LIMITS)
    if isinstance(limits, Mapping):
        for key in resolved:
            value = limits.get(key)
            if type(value) is int and value > 0:
                resolved[key] = value
    return resolved


def _obj(properties, required=None):
    return dict(type='object', additionalProperties=False, properties=properties,
                required=list(properties) if required is None else list(required))


def _arr(items, limit):
    return dict(type='array', items=items, maxItems=limit)


def _text(limits, min_length=1, max_chars=None):
    return {'type': 'string', 'minLength': min_length,
            'maxLength': limits['max_text_chars'] if max_chars is None else max_chars}


def _local_id():
    return {'type': 'string', 'minLength': 1, 'maxLength': 128,
            'pattern': r'^[A-Za-z0-9_][A-Za-z0-9_.:-]*$'}


def _ref_id():
    return {'type': 'string', 'minLength': 1, 'maxLength': 256,
            'pattern': r'^[A-Za-z0-9_][A-Za-z0-9_.:/-]*$'}


def _target():
    return {'type': 'string', 'minLength': 1, 'maxLength': 1024}


def _state(limits):
    return {'type': 'object', 'additionalProperties': True,
            'maxProperties': limits['max_array_items']}


def _variant_ref(limits):
    return _obj({
        'family_id': _text(limits, max_chars=256),
        'variant_id': _text(limits, max_chars=256),
        'semantic_difference': _text(limits, min_length=0),
    }, [])


def _control(limits):
    return _obj({
        'kind': {'enum': ['sequence', 'conditional', 'loop']},
        'condition': _text(limits),
    }, ['kind'])


def _pop_defs(schema):
    value = copy.deepcopy(schema)
    value.pop('$defs', None)
    return value


def _proposal_schema():
    """Compact model-facing proposal shape.

    The staging lane still receives a complete primitive_suggestion_v012;
    deterministic boilerplate is filled by ``normalize_plan_proposal`` rather
    than asked from the model repeatedly.
    """
    schema = _pop_defs(primitive_suggestion())
    schema['required'] = ['kind', 'name', 'needed_function', 'inputs', 'output',
                          'requires', 'ensures', 'effects']
    return schema


def _gap_schema(limits):
    return _obj({
        'id': _local_id(),
        'description': _text(limits),
        'blocking': {'type': 'boolean'},
        'needed_from': {'enum': ['L0', 'L1', 'L2', 'L3', 'user', 'runtime', 'external']},
        'source_ref': _text(limits, max_chars=512),
    }, ['id', 'description'])


def _primitive_step_schema(limits, allowed_primitives):
    text = _text(limits)
    if allowed_primitives is not None:
        primitive_id = {'type': 'string', 'enum': sorted(set(allowed_primitives))}
    else:
        primitive_id = {'type': 'string', 'minLength': 1, 'maxLength': 256}
    return _obj({
        'id': _local_id(),
        'kind': {'const': 'primitive_ref'},
        'primitive_id': primitive_id,
        'revision': copy.deepcopy(REVISION_SCHEMA),
        'inputs': _arr(_ref_id(), limits['max_array_items']),
        'output': _local_id(),
        'state': _state(limits),
        'variant': _variant_ref(limits),
        'depends_on': _arr(_local_id(), limits['max_array_items']),
        'control': _control(limits),
        'constraints': _arr(text, limits['max_array_items']),
        'effects': _arr(text, limits['max_array_items']),
        'verification_obligations': _arr(text, limits['max_array_items']),
        'description': text,
    }, ['id', 'kind', 'primitive_id', 'revision', 'inputs', 'output'])


def _obligation_step_schema(limits):
    text = _text(limits)
    return _obj({
        'id': _local_id(),
        'kind': {'const': 'implementation_obligation'},
        'proposal_ref': _text(limits, max_chars=256),
        'inputs': _arr(_ref_id(), limits['max_array_items']),
        'output': _local_id(),
        'constraints': dict(_arr(text, limits['max_array_items']), minItems=1),
        'allowed_effects': _arr(text, limits['max_array_items']),
        'verification_obligations': dict(_arr(text, limits['max_array_items']), minItems=1),
        'state': _state(limits),
        'variant': _variant_ref(limits),
        'depends_on': _arr(_local_id(), limits['max_array_items']),
        'control': _control(limits),
        'description': text,
    }, ['id', 'kind', 'proposal_ref', 'inputs', 'output', 'constraints',
        'allowed_effects', 'verification_obligations'])


def behavior_plan_branch(*, target=None, allowed_primitives=None, limits=None):
    """Return the closed L2 output branch for a lightweight behavior plan.

    The returned branch has no local ``$defs``.  Callers embedding it in a
    oneOf must supply the frozen core ``profile_type`` definition in the root
    ``$defs`` (``primitive_suggestion`` reuses it for input/output types).
    """
    limits = _limits(limits)
    text = _text(limits)
    target_schema = {'const': target} if isinstance(target, str) and target else _target()
    primitive_step = _primitive_step_schema(limits, allowed_primitives)
    obligation_step = _obligation_step_schema(limits)
    step = {'oneOf': [primitive_step, obligation_step]}
    return _obj({
        'kind': {'const': BEHAVIOR_PLAN_KIND},
        'schema_version': {'const': BEHAVIOR_PLAN_SCHEMA},
        'target': copy.deepcopy(target_schema),
        'goal_ref': _text(limits, max_chars=256),
        'contract_ref': _text(limits, max_chars=256),
        'steps': dict(_arr(step, limits['max_plan_steps']), minItems=1),
        'return': _ref_id(),
        'proposals': _arr(_proposal_schema(), limits['max_plan_proposals']),
        'gaps': _arr(_gap_schema(limits), limits['max_array_items']),
        'assumptions': _arr(text, limits['max_array_items']),
    }, ['kind', 'target', 'goal_ref', 'steps', 'return'])


def behavior_plan_schema(*, target=None, allowed_primitives=None, limits=None):
    """Return the standalone closed JSON Schema for l2_behavior_plan_v1."""
    branch = behavior_plan_branch(target=target, allowed_primitives=allowed_primitives,
                                  limits=limits)
    document = copy.deepcopy(branch)
    document['$schema'] = 'https://json-schema.org/draft/2020-12/schema'
    # The lightweight plan only reuses profile_type for proposal inputs/outputs;
    # do not repeat the whole BIR expression/statement grammar in this schema.
    document['$defs'] = {'profile_type': core_defs()['profile_type']}
    return document


def plan_branch(view='legacy', *, target=None, allowed_primitives=None, limits=None):
    """Dispatch the closed plan branch by explicit Runtime view.

    ``legacy`` keeps l2_behavior_plan_v1 byte-for-byte.  ``lw/0.1`` returns the
    compact §6 Plan (l2_behavior_plan_v2); callers must merge
    ``lightweight.schema_defs()`` into the enclosing schema's root ``$defs``.
    Unknown views are rejected; parsing failure never guesses a version.
    """
    from . import lightweight
    selected = lightweight.normalize_view(view)
    if selected == lightweight.LEGACY_VIEW:
        return behavior_plan_branch(target=target, allowed_primitives=allowed_primitives,
                                    limits=limits)
    return lightweight.plan_branch(limits=limits)


def _best_jsonschema_error(document, value):
    errors = sorted(Draft202012Validator(document).iter_errors(value),
                    key=lambda error: (-len(list(error.absolute_path)),
                                       str(error.path), error.message))
    if not errors:
        return None
    first = errors[0]
    # A root oneOf/step oneOf can hide the concrete field error.  Re-validate
    # the matching kind branch so diagnostics report the actual field.
    if (first.validator in {'oneOf', 'anyOf'} and isinstance(value, Mapping)
            and isinstance(value.get('steps'), list)):
        step_schema = (((document.get('properties') or {}).get('steps') or {})
                       .get('items') or {})
        branches = step_schema.get('oneOf') if isinstance(step_schema, Mapping) else None
        if isinstance(branches, list):
            for index, step in enumerate(value.get('steps') or []):
                if not isinstance(step, Mapping):
                    continue
                kind = step.get('kind')
                for branch in branches:
                    if ((branch.get('properties') or {}).get('kind') or {}).get('const') != kind:
                        continue
                    branch_doc = copy.deepcopy(branch)
                    branch_doc['$defs'] = copy.deepcopy(document.get('$defs') or {})
                    branch_errors = sorted(
                        Draft202012Validator(branch_doc).iter_errors(step),
                        key=lambda error: (-len(list(error.absolute_path)),
                                           str(error.path), error.message),
                    )
                    if branch_errors:
                        return branch_errors[0]
    return first


def _validate_jsonschema(document, value):
    first = _best_jsonschema_error(document, value)
    if first is not None:
        hint = None
        if first.json_path.endswith('.return'):
            hint = ('return accepts exactly one local output ID or one external symbol; '
                    'use a local output ID for multi-value results')
        extra = {'hint': hint} if hint else {}
        raise BehaviorPlanError(
            f'{BEHAVIOR_PLAN_SCHEMA}: {first.json_path}: {first.message}',
            code='BEHAVIOR_PLAN_SCHEMA', field=first.json_path,
            constraint=first.validator, expected=first.validator_value,
            actual=first.instance, **extra)


def _projection_external_refs(projection):
    ids, names = set(), set()
    if not isinstance(projection, Mapping):
        return ids, names
    scope = projection.get('symbol_scope')
    if isinstance(scope, Mapping):
        for row in scope.get('external') or []:
            if isinstance(row, str):
                ids.add(row)
                names.add(row)
            elif isinstance(row, Mapping):
                identifier = row.get('id')
                name = row.get('name')
                if isinstance(identifier, str) and identifier:
                    ids.add(identifier)
                if isinstance(name, str) and name:
                    names.add(name)
    bcs = projection.get('bcs')
    if isinstance(bcs, Mapping):
        for symbol in bcs.get('symbols') or []:
            if isinstance(symbol, str) and symbol:
                ids.add(symbol)
                name = symbol.rsplit('/sym:', 1)[-1] if '/sym:' in symbol else symbol.rsplit(':', 1)[-1]
                if name:
                    names.add(name)
    return ids, names


def _projection_candidates(projection):
    rows = []
    if not isinstance(projection, Mapping):
        return rows
    projection_data = projection.get('primitive_projection')
    if not isinstance(projection_data, Mapping):
        return rows
    for key in ('formal_candidates', 'reference_candidates', 'suggestions'):
        for row in projection_data.get(key) or []:
            if isinstance(row, Mapping) and isinstance(row.get('id'), str):
                rows.append(row)
    return rows


def candidate_permission(row):
    """Normalize candidate permission flags into mutually exclusive booleans."""
    if not isinstance(row, Mapping):
        return dict(formal_candidate=False, reference_only=False,
                    plan_reference_allowed=False, binding_authorized=False,
                    executable=False, known=False)
    flags = row.get('permission') if isinstance(row.get('permission'), Mapping) else {}
    candidate_class = row.get('candidate_class')
    formal = flags.get('formal_candidate') is True or candidate_class == 'formal_candidate'
    reference_only = (flags.get('reference_only') is True
                      or candidate_class == 'reference_candidate')
    known = bool(flags) or isinstance(candidate_class, str)
    # Fail closed: a conflicting row is never treated as formal/bindable.
    conflict = formal and reference_only
    return dict(
        formal_candidate=bool(formal and not conflict),
        reference_only=bool(reference_only or not formal),
        plan_reference_allowed=bool(flags.get('plan_reference_allowed') is True
                                    and formal and not reference_only and not conflict),
        binding_authorized=False,
        executable=False,
        known=known,
        conflict=conflict,
    )


def projection_permission_index(projection):
    """Index explicit authorization and retrieval permission from one projection."""
    authorized = set()
    if isinstance(projection, Mapping):
        authorized = {row for row in (projection.get('primitives') or [])
                      if isinstance(row, str) and row}
    by_id = {}
    formal_ids = set()
    reference_only_ids = set()
    for row in _projection_candidates(projection):
        permission = candidate_permission(row)
        by_id.setdefault(row['id'], []).append((row, permission))
        if permission['reference_only']:
            reference_only_ids.add(row['id'])
        if permission['formal_candidate']:
            formal_ids.add(row['id'])
    return dict(
        authorized=sorted(authorized),
        authorized_set=authorized,
        formal_ids=formal_ids,
        reference_only_ids=reference_only_ids,
        by_id=by_id,
    )


def apply_candidate_permissions(projection):
    """Return a copy with explicit, mutually exclusive plan permission flags."""
    if not isinstance(projection, Mapping):
        return copy.deepcopy(projection)
    result = copy.deepcopy(dict(projection))
    authorized = {row for row in (result.get('primitives') or [])
                  if isinstance(row, str) and row}
    formal_ids, reference_only_ids, allowed_ids = set(), set(), set()
    pp = result.get('primitive_projection')
    if isinstance(pp, dict):
        for key in ('formal_candidates', 'reference_candidates', 'suggestions'):
            rows = pp.get(key)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get('id'), str):
                    continue
                formal = (row.get('candidate_class') == 'formal_candidate')
                reference_only = not formal
                # Retrieval alone never grants plan authorization; explicit
                # projection.primitives plus a formal candidate is required.
                allowed = bool(formal and row['id'] in authorized)
                row['permission'] = {
                    'formal_candidate': formal,
                    'reference_only': reference_only,
                    'plan_reference_allowed': allowed,
                    'binding_authorized': False,
                    'executable': False,
                    'mutually_exclusive': True,
                }
                if formal:
                    formal_ids.add(row['id'])
                else:
                    reference_only_ids.add(row['id'])
                if allowed:
                    allowed_ids.add(row['id'])
    result['primitive_permissions'] = {
        'authorized_plan_refs': sorted(authorized),
        'formal_candidate_ids': sorted(formal_ids),
        'reference_only_ids': sorted(reference_only_ids),
        'plan_reference_allowed_ids': sorted(allowed_ids),
        'binding_authorized': False,
        'executable': False,
        'mutually_exclusive': True,
        'training_eligible': False,
    }
    return result


def _context_fill(field, action, value, previous=None):
    row = {'field': field, 'action': action, 'value_digest': digest(value)}
    if previous is not None:
        row['previous_digest'] = digest(previous)
        row['previous_type'] = type(previous).__name__
    return row


def _set_context_field(container, key, value, field, fills, *, replace_conflict=True):
    present = key in container
    current = container.get(key)
    if present and current == value:
        return False
    if present and not replace_conflict:
        return False
    action = 'replaced_context_owned_conflict' if present else 'filled_missing'
    container[key] = copy.deepcopy(value)
    fills.append(_context_fill(field, action, value, current if present else None))
    return True


def _step_for_proposal(plan, proposal_name):
    if not isinstance(plan, Mapping):
        return None
    for step in plan.get('steps') or []:
        if not isinstance(step, Mapping) or step.get('kind') != 'implementation_obligation':
            continue
        reference = step.get('proposal_ref')
        if reference in {proposal_name, 'proposal:' + proposal_name}:
            return step
    return None


def normalize_plan_proposal(proposal, *, target, step=None, index=None):
    """Fill only deterministic boilerplate to reach primitive_suggestion_v012.

    The original plan proposal is not rewritten.  Semantic fields (name,
    inputs/output, contracts, effects) are never invented; optional descriptive
    boilerplate is marked as pending review.
    """
    if not isinstance(proposal, Mapping):
        return copy.deepcopy(proposal), []
    normalized = copy.deepcopy(dict(proposal))
    fills = []
    prefix = f'$.proposals[{index}]' if index is not None else '$.proposal'
    defaults = {
        'use_case': 'Pending review: behavior-plan proposal for ' + str(target),
        'applicability': 'Not separately specified by the model; pending human review',
        'gap_reason': 'Proposed as an implementation obligation in the current L2 behavior plan',
        'possible_providers': ['L3 local implementation pending review'],
    }
    validation_plan = None
    if isinstance(step, Mapping):
        obligations = [row for row in (step.get('verification_obligations') or [])
                       if isinstance(row, str) and row.strip()]
        if obligations:
            validation_plan = '; '.join(obligations)
    if validation_plan is None:
        validation_plan = 'Independent behavior tests and human review required'
    defaults['validation_plan'] = validation_plan
    for key, value in defaults.items():
        if key not in normalized:
            normalized[key] = copy.deepcopy(value)
            fills.append(dict(field=f'{prefix}.{key}', action='filled_default',
                              value_digest=digest(value),
                              reason='deterministic behavior-plan boilerplate'))
    if 'related_task' not in normalized and isinstance(target, str) and target:
        normalized['related_task'] = target
        fills.append(dict(field=f'{prefix}.related_task', action='filled_default',
                          value_digest=digest(target),
                          reason='current plan target'))
    if 'related_failures' not in normalized:
        normalized['related_failures'] = []
        fills.append(dict(field=f'{prefix}.related_failures', action='filled_default',
                          value_digest=digest([]),
                          reason='no observed failures are claimed'))
    return normalized, fills


def fill_behavior_plan_context(value, *, projection=None, limits=None):
    """Fill context-owned echo fields before validation; return (value, fills).

    Only uniquely determined fields are touched: schema version, target,
    missing L1 references, proposal target echo, and unique catalog revisions.
    Semantic choices (return shape, dependencies, states, constraints and
    behavior steps) are never repaired here.
    """
    if not isinstance(value, Mapping) or value.get('kind') != BEHAVIOR_PLAN_KIND:
        return copy.deepcopy(value), []
    filled = copy.deepcopy(dict(value))
    fills = []
    node_id = projection.get('node_id') if isinstance(projection, Mapping) else None
    _set_context_field(filled, 'schema_version', BEHAVIOR_PLAN_SCHEMA,
                       '$.schema_version', fills, replace_conflict=True)
    if isinstance(node_id, str) and node_id:
        _set_context_field(filled, 'target', node_id, '$.target', fills,
                           replace_conflict=True)
    upstream = projection.get('upstream') if isinstance(projection, Mapping) else None
    message = upstream.get('message') if isinstance(upstream, Mapping) else None
    if isinstance(message, Mapping) and message.get('kind') == 'l1_formal_goal_contract':
        if 'goal_ref' not in filled:
            _set_context_field(filled, 'goal_ref', 'L1:goal', '$.goal_ref', fills,
                               replace_conflict=False)
        if isinstance(message.get('contract'), Mapping) and 'contract_ref' not in filled:
            _set_context_field(filled, 'contract_ref', 'L1:contract', '$.contract_ref',
                               fills, replace_conflict=False)
    target = filled.get('target') if isinstance(filled.get('target'), str) else node_id
    proposals = filled.get('proposals')
    if isinstance(proposals, list) and isinstance(target, str) and target:
        for index, proposal in enumerate(proposals):
            if isinstance(proposal, dict):
                _set_context_field(proposal, 'related_task', target,
                                   f'$.proposals[{index}].related_task', fills,
                                   replace_conflict=True)
    permissions = projection_permission_index(projection)
    revisions_by_id = {}
    for identifier, rows in permissions['by_id'].items():
        revisions = []
        for row, _ in rows:
            revision = row.get('revision')
            if revision is not None and revision not in revisions:
                revisions.append(revision)
        if len(revisions) == 1:
            revisions_by_id[identifier] = revisions[0]
    steps = filled.get('steps')
    if isinstance(steps, list):
        for index, step in enumerate(steps):
            if not isinstance(step, dict) or step.get('kind') != 'primitive_ref':
                continue
            primitive_id = step.get('primitive_id')
            if (isinstance(primitive_id, str)
                    and primitive_id in permissions['authorized_set']
                    and primitive_id not in permissions['reference_only_ids']
                    and primitive_id in revisions_by_id):
                _set_context_field(step, 'revision', revisions_by_id[primitive_id],
                                   f'$.steps[{index}].revision', fills,
                                   replace_conflict=True)
    return filled, fills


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
                names = [labels[index] for index in cycle]
                raise BehaviorPlanError(
                    'behavior plan has a dependency cycle: ' + ' -> '.join(names),
                    code='BEHAVIOR_PLAN_CYCLE', cycle=names)
            if state.get(nxt, 0) == 0:
                visit(nxt)
        stack.pop()
        state[node] = 2

    for node in range(len(labels)):
        if state.get(node, 0) == 0:
            visit(node)


def _resolve_proposal_ref(reference, proposals_by_name):
    name = reference[9:] if reference.startswith('proposal:') else reference
    return proposals_by_name.get(name)


def validate_behavior_plan(value, *, projection=None, limits=None):
    """Validate a closed lightweight plan: structure, references and sources.

    This is deliberately not a formal proof and not execution verification.
    It checks: closed schema, target consistency, local ID resolution and
    acyclicity, external symbol provenance, authorized Primitive IDs/revisions,
    permission separation, proposal linkage, and blocking-gap separation.
    """
    limits = _limits(limits)
    public(value)
    if not isinstance(value, Mapping) or value.get('kind') != BEHAVIOR_PLAN_KIND:
        raise BehaviorPlanError('value is not a lightweight behavior plan',
                                code='BEHAVIOR_PLAN_KIND', field='$.kind')
    node_id = projection.get('node_id') if isinstance(projection, Mapping) else None
    has_projection = isinstance(projection, Mapping)
    allowed_primitives = None
    permissions = {'authorized_set': set(), 'authorized': [], 'by_id': {},
                   'reference_only_ids': set(), 'formal_ids': set()}
    if has_projection:
        # Only operator-authorized IDs are adoptable.  A projection without an
        # explicit primitives list authorizes none (retrieval candidates never
        # become bindable merely by being retrieved).
        allowed_primitives = list(projection.get('primitives') or [])
        permissions = projection_permission_index(projection)
        # Give authorization/reference errors their own codes before the schema
        # enum can collapse them into a generic oneOf/enum error.
        if isinstance(value.get('steps'), list):
            for index, step in enumerate(value['steps']):
                if not isinstance(step, Mapping) or step.get('kind') != 'primitive_ref':
                    continue
                primitive_id = step.get('primitive_id')
                if not isinstance(primitive_id, str) or not primitive_id:
                    continue
                field = f'$.steps[{index}].primitive_id'
                matched = [permission for _, permission in
                           (permissions['by_id'].get(primitive_id) or [])]
                if any(permission.get('conflict') for permission in matched):
                    raise BehaviorPlanError(
                        'primitive_ref points at a candidate with conflicting permission flags: '
                        + primitive_id,
                        code='BEHAVIOR_PLAN_PRIMITIVE_PERMISSION_CONFLICT',
                        field=field, error_class='AUTHORIZATION',
                        expected='formal_candidate xor reference_only',
                        actual=primitive_id)
                if matched and all(permission.get('reference_only') for permission in matched):
                    raise BehaviorPlanError(
                        'primitive_ref points at a reference-only candidate (not authorized for plan binding): '
                        + primitive_id,
                        code='BEHAVIOR_PLAN_PRIMITIVE_REFERENCE_ONLY',
                        field=field, error_class='AUTHORIZATION',
                        expected=sorted(permissions['authorized_set']),
                        actual=primitive_id)
                if primitive_id not in permissions['authorized_set']:
                    raise BehaviorPlanError(
                        'primitive_ref is not in the operator-authorized primitives list: '
                        + primitive_id,
                        code='BEHAVIOR_PLAN_PRIMITIVE_NOT_AUTHORIZED',
                        field=field, error_class='AUTHORIZATION',
                        expected=sorted(permissions['authorized_set']),
                        actual=primitive_id)
    document = behavior_plan_schema(
        target=node_id if isinstance(node_id, str) and node_id else None,
        allowed_primitives=allowed_primitives, limits=limits)
    _validate_jsonschema(document, value)

    target = value['target']
    if isinstance(node_id, str) and node_id and target != node_id:
        raise BehaviorPlanError('behavior plan target differs from projected node_id',
                                code='BEHAVIOR_PLAN_TARGET', field='$.target',
                                expected=node_id, actual=target)
    steps = value['steps']
    proposals = list(value.get('proposals') or [])
    gaps = list(value.get('gaps') or [])

    if any(gap.get('blocking') is True for gap in gaps):
        raise BehaviorPlanError(
            'blocking gaps must use l2_need_context instead of a behavior plan',
            code='BEHAVIOR_PLAN_BLOCKING_GAP', field='$.gaps')

    # Validate proposals against the exact existing primitive_suggestion schema
    # after deterministic boilerplate normalization.  Semantic fields are not
    # filled or repaired.
    proposals_by_name = {}
    for index, proposal in enumerate(proposals):
        proposal_name = proposal.get('name') if isinstance(proposal, Mapping) else None
        step = _step_for_proposal(value, proposal_name) if proposal_name else None
        normalized, _normalization = normalize_plan_proposal(
            proposal, target=target, step=step, index=index)
        try:
            validate('primitive_suggestion_v012', normalized)
        except SchemaError as error:
            raise BehaviorPlanError(
                'behavior plan proposal is not a valid primitive_suggestion: ' + str(error),
                code='BEHAVIOR_PLAN_PROPOSAL_SCHEMA', field=f'$.proposals[{index}]',
                error_class='FORMAT') from error
        name = normalized['name']
        if name in proposals_by_name:
            raise BehaviorPlanError('duplicate proposal name in behavior plan: ' + name,
                                    code='BEHAVIOR_PLAN_DUPLICATE_PROPOSAL',
                                    field=f'$.proposals[{index}].name', actual=name)
        proposals_by_name[name] = normalized
        if normalized.get('related_task') != target:
            raise BehaviorPlanError(
                'proposal related_task differs from behavior plan target: ' + name,
                code='BEHAVIOR_PLAN_PROPOSAL_TASK',
                field=f'$.proposals[{index}].related_task',
                expected=target, actual=normalized.get('related_task'))

    external_ids, external_names = _projection_external_refs(projection)
    step_by_id = {}
    output_owner = {}
    for index, step in enumerate(steps):
        step_id = step['id']
        output = step['output']
        if step_id in step_by_id:
            raise BehaviorPlanError('duplicate step id in behavior plan: ' + step_id,
                                    code='BEHAVIOR_PLAN_DUPLICATE_STEP',
                                    field=f'$.steps[{index}].id', actual=step_id)
        step_by_id[step_id] = index
        if output in output_owner:
            raise BehaviorPlanError('duplicate output ID in behavior plan: ' + output,
                                    code='BEHAVIOR_PLAN_DUPLICATE_OUTPUT',
                                    field=f'$.steps[{index}].output', actual=output)
        if has_projection and (output in external_ids or output in external_names):
            raise BehaviorPlanError('local output ID shadows an external symbol: ' + output,
                                    code='BEHAVIOR_PLAN_OUTPUT_SHADOWS_EXTERNAL',
                                    field=f'$.steps[{index}].output', actual=output)
        output_owner[output] = index

    def classify_ref(ref, step_index, *, field):
        if ref in output_owner:
            return ('local', output_owner[ref])
        if ref in step_by_id:
            subject = (f'step {steps[step_index]["id"]}'
                       if step_index is not None else field + ' reference')
            raise BehaviorPlanError(
                f'{subject} {field} references step id {ref!r}, not an output ID',
                code='BEHAVIOR_PLAN_STEP_ID_REF', field=field, actual=ref)
        if not has_projection:
            return ('external', None)
        if ref in external_ids or ref in external_names:
            return ('external', None)
        raise BehaviorPlanError(
            f'external reference {ref!r} has no BCS/signature evidence in the projection',
            code='BEHAVIOR_PLAN_EXTERNAL_SOURCE', field=field, reference=ref)

    edges = []
    for index, step in enumerate(steps):
        for ref in step.get('inputs') or []:
            kind, producer = classify_ref(ref, index, field=f'$.steps[{index}].inputs')
            if kind == 'local':
                edges.append((producer, index))
                if producer == index:
                    raise BehaviorPlanError(
                        'behavior plan has a dependency cycle: ' + step['id'] + ' -> ' + step['id'],
                        code='BEHAVIOR_PLAN_CYCLE', cycle=[step['id'], step['id']])
        for dep in step.get('depends_on') or []:
            if dep not in step_by_id:
                raise BehaviorPlanError(
                    f'step {step["id"]} depends on unknown step id {dep!r}',
                    code='BEHAVIOR_PLAN_UNKNOWN_DEPENDENCY',
                    field=f'$.steps[{index}].depends_on', actual=dep)
            edges.append((step_by_id[dep], index))

    _assert_acyclic([step['id'] for step in steps], edges)

    # Array order expresses sequential behavior order; after cycle detection,
    # reject any remaining forward reference explicitly.
    for index, step in enumerate(steps):
        for ref in step.get('inputs') or []:
            if ref in output_owner and output_owner[ref] > index:
                raise BehaviorPlanError(
                    f'step {step["id"]} uses output {ref!r} before its producer step',
                    code='BEHAVIOR_PLAN_FORWARD_REFERENCE',
                    field=f'$.steps[{index}].inputs', actual=ref)
        for dep in step.get('depends_on') or []:
            if step_by_id[dep] > index:
                raise BehaviorPlanError(
                    f'step {step["id"]} depends on a later step {dep!r}',
                    code='BEHAVIOR_PLAN_FORWARD_DEPENDENCY',
                    field=f'$.steps[{index}].depends_on', actual=dep)

    return_ref = value['return']
    classify_ref(return_ref, None, field='$.return')

    candidates_by_id = {}
    for row in _projection_candidates(projection):
        candidates_by_id.setdefault(row['id'], []).append(row)

    for index, step in enumerate(steps):
        if step['kind'] == 'primitive_ref':
            primitive_id = step['primitive_id']
            field = f'$.steps[{index}].primitive_id'
            if has_projection and primitive_id not in set(allowed_primitives):
                raise BehaviorPlanError(
                    'primitive_ref is not in the operator-authorized primitives list: ' + primitive_id,
                    code='BEHAVIOR_PLAN_PRIMITIVE_NOT_AUTHORIZED', field=field,
                    error_class='AUTHORIZATION',
                    expected=sorted(allowed_primitives), actual=primitive_id)
            matched = candidates_by_id.get(primitive_id) or []
            matched_permissions = [candidate_permission(row) for row in matched]
            if any(permission.get('conflict') for permission in matched_permissions):
                raise BehaviorPlanError(
                    'primitive_ref points at a candidate with conflicting permission flags: '
                    + primitive_id,
                    code='BEHAVIOR_PLAN_PRIMITIVE_PERMISSION_CONFLICT', field=field,
                    error_class='AUTHORIZATION', actual=primitive_id)
            if matched and all(permission.get('reference_only') for permission in matched_permissions):
                raise BehaviorPlanError(
                    'primitive_ref points at a reference-only candidate (not authorized for plan binding): '
                    + primitive_id,
                    code='BEHAVIOR_PLAN_PRIMITIVE_REFERENCE_ONLY', field=field,
                    error_class='AUTHORIZATION',
                    expected=sorted(permissions.get('authorized_set') or []), actual=primitive_id)
            if matched:
                revisions = [row.get('revision') for row in matched
                             if row.get('revision') is not None]
                if revisions and step['revision'] not in revisions:
                    raise BehaviorPlanError(
                        'primitive_ref revision does not match the projected candidate: ' + primitive_id,
                        code='BEHAVIOR_PLAN_PRIMITIVE_REVISION',
                        field=f'$.steps[{index}].revision', expected=revisions,
                        actual=step['revision'])
                variant_id = ((step.get('variant') or {}).get('variant_id')
                              if isinstance(step.get('variant'), Mapping) else None)
                projected_variants = [
                    ((row.get('variant') or {}).get('id')
                     if isinstance(row.get('variant'), Mapping) else None)
                    for row in matched
                ]
                projected_variants = [item for item in projected_variants if item is not None]
                if variant_id and projected_variants and variant_id not in projected_variants:
                    raise BehaviorPlanError(
                        'primitive_ref variant does not match the projected candidate: ' + primitive_id,
                        code='BEHAVIOR_PLAN_PRIMITIVE_VARIANT',
                        field=f'$.steps[{index}].variant.variant_id',
                        expected=projected_variants, actual=variant_id)
                if all(((row.get('compatibility') or {}).get('status') == 'FAIL')
                       for row in matched):
                    raise BehaviorPlanError(
                        'primitive_ref points at a candidate with a failed contract check: ' + primitive_id,
                        code='BEHAVIOR_PLAN_PRIMITIVE_INCOMPATIBLE', field=field,
                        actual=primitive_id)
        elif step['kind'] == 'implementation_obligation':
            if _resolve_proposal_ref(step['proposal_ref'], proposals_by_name) is None:
                raise BehaviorPlanError(
                    'implementation_obligation proposal_ref is not declared in proposals: '
                    + step['proposal_ref'], code='BEHAVIOR_PLAN_PROPOSAL_MISSING',
                    field=f'$.steps[{index}].proposal_ref',
                    expected=sorted(proposals_by_name), actual=step['proposal_ref'])

    upstream = projection.get('upstream') if isinstance(projection, Mapping) else None
    if isinstance(upstream, Mapping):
        message = upstream.get('message')
        if isinstance(message, Mapping) and message.get('kind') == 'l1_formal_goal_contract':
            if message.get('target') != value['target']:
                raise BehaviorPlanError('behavior plan target differs from upstream L1 target',
                                        code='BEHAVIOR_PLAN_UPSTREAM_TARGET',
                                        field='$.target', expected=message.get('target'),
                                        actual=value['target'])
            blocking = [row for row in message.get('holes') or []
                        if isinstance(row, Mapping) and row.get('blocking') is True]
            if blocking:
                raise BehaviorPlanError(
                    'upstream L1 contains blocking holes; use l2_need_context instead of planning',
                    code='BEHAVIOR_PLAN_UPSTREAM_BLOCKING_HOLE')
            if not value['goal_ref'].upper().startswith('L1:'):
                raise BehaviorPlanError(
                    'goal_ref must reference the upstream L1 goal', code='BEHAVIOR_PLAN_GOAL_REF',
                    field='$.goal_ref', actual=value.get('goal_ref'))
            if isinstance(message.get('contract'), Mapping):
                contract_ref = value.get('contract_ref')
                if not isinstance(contract_ref, str) or not contract_ref.upper().startswith('L1:'):
                    raise BehaviorPlanError(
                        'contract_ref must reference the upstream L1 contract',
                        code='BEHAVIOR_PLAN_CONTRACT_REF', field='$.contract_ref',
                        actual=contract_ref)
    return value


def behavior_plan_validation_report(value, *, projection=None, limits=None):
    """Return a truthful validation-scope summary for a lightweight plan.

    Lightweight plans are structurally and referentially checked only; they can
    never claim a formal proof or execution success.
    """
    validate_behavior_plan(value, projection=projection, limits=limits)
    return {
        'schema': BEHAVIOR_PLAN_SCHEMA,
        'plan_digest': digest(value),
        'structural_validation': 'PASS',
        'reference_validation': 'PASS',
        'semantic_validation': 'STRUCTURAL_AND_REFERENTIAL_ONLY',
        'formal_proof': 'NOT_APPLIED',
        'formal_pass': False,
        'execution_verified': False,
        'binding_authorized': False,
        'available_for_bind': False,
        'training_eligible': False,
        'step_count': len(value['steps']),
        'proposal_count': len(value.get('proposals') or []),
    }


def _capability_id(suggestion):
    """Compute the same content capability digest used by stage_suggestion."""
    capability = {key: copy.deepcopy(value) for key, value in suggestion.items()
                  if key not in {'kind', 'related_task', 'related_failures', 'use_case'}}
    return digest(capability)


def _stage_compact_plan_proposals(store, plan, *, projection, scope, occurrence_id,
                                   visible, failure_ids, trajectory_id):
    """Stage only complete primitive_suggestion records for a lw/0.1 Plan."""
    from . import lightweight
    if not isinstance(projection, Mapping):
        raise ValueError('a compact projection/snapshot is required for lw/0.1 staging')
    snapshot = lightweight._projection_snapshot(projection)
    lightweight.validate_links(plan, snapshot)
    target = projection.get('node_id') or snapshot.get('node_id') or snapshot.get('target')
    if not isinstance(target, str) or not target:
        raise ValueError('compact projection lacks a node_id target')
    raw_proposals = projection.get('proposals') if isinstance(projection, Mapping) else None
    provided = {}
    if isinstance(raw_proposals, Mapping):
        for key, row in raw_proposals.items():
            if isinstance(row, Mapping):
                provided[str(key)] = copy.deepcopy(dict(row))
                if isinstance(row.get('name'), str):
                    provided[row['name']] = copy.deepcopy(dict(row))
    elif isinstance(raw_proposals, list):
        for row in raw_proposals:
            if isinstance(row, Mapping) and isinstance(row.get('name'), str):
                provided[row['name']] = copy.deepcopy(dict(row))
    visible_obj = {'nodes': {target: {}}} if visible is None else copy.deepcopy(dict(visible))
    outcomes = []
    for step in plan.get('steps') or []:
        if not isinstance(step, Mapping) or not step.get('do'):
            continue
        suggestion_name = step.get('suggest')
        if not isinstance(suggestion_name, str) or suggestion_name not in provided:
            continue
        proposal = provided[suggestion_name]
        try:
            validate('primitive_suggestion_v012', proposal)
        except SchemaError:
            continue
        if proposal.get('related_task') != target:
            continue
        staged = stage_suggestion(
            store, copy.deepcopy(proposal), scope=scope,
            occurrence_id=occurrence_id + ':' + suggestion_name,
            visible=visible_obj, failure_ids=failure_ids)
        prior = store.get('raw', 'teacher-suggestion:' + staged['capability_id']) or {}
        ingest_outcome = prior.get('ingest') if isinstance(prior.get('ingest'), Mapping) else {}
        stop = ':' + suggestion_name
        outcome = {
            'kind': PLAN_SUGGESTION_LINK_KIND,
            'schema_version': lightweight.PLAN_KIND,
            'view': lightweight.LIGHTWEIGHT_VIEW,
            'plan_kind': lightweight.PLAN_KIND,
            'task_id': target,
            'trajectory_id': trajectory_id,
            'scope': scope,
            'occurrence_id': occurrence_id + stop,
            'plan_ref': store.artifact(plan),
            'plan_digest': digest(plan),
            'proposal_ref': 'proposal:' + suggestion_name,
            'proposal_name': suggestion_name,
            'proposal_digest': digest(proposal),
            'normalized_proposal_digest': digest(proposal),
            'suggestion_ref': store.artifact(proposal),
            'capability_id': staged['capability_id'],
            'state': staged['state'],
            'stored': ingest_outcome.get('stored'),
            'ingest_state': ingest_outcome.get('state'),
            'candidate_id': staged['candidate_id'],
            'approval': 'pending',
            'available_for_bind': False,
            'installed': False,
            'formal_verification': False,
            'training_eligible': False,
            'binding_authorized': False,
            'validation_level': 'structural_and_referential_only',
            'formal_pass': False,
        }
        if ingest_outcome.get('diagnostic') is not None:
            outcome['ingest_diagnostic'] = copy.deepcopy(ingest_outcome['diagnostic'])
        public(outcome)
        safe(outcome)
        record_id = 'l2-behavior-plan-suggestion:' + digest(
            [scope, occurrence_id, target, suggestion_name, digest(plan), trajectory_id])
        store.append('raw', record_id, outcome)
        outcomes.append(copy.deepcopy(outcome))
    return outcomes


def stage_plan_proposals(store, plan, *, projection=None, scope, occurrence_id,
                         visible=None, failure_ids=(), trajectory_id=None):
    """Stage proposals from one behavior plan through the existing suggestion lane.

    This never binds, installs, promotes or writes a trusted catalog entry.
    Legacy v1 plans keep their existing normalization lane.  Compact lw/0.1
    plans stage only complete primitive_suggestion records, never boilerplate.
    """
    if isinstance(plan, Mapping) and plan.get('kind') == 'l2_behavior_plan_v2':
        if store is None:
            raise ValueError('a Store is required to stage behavior-plan proposals')
        if not isinstance(scope, str) or not scope:
            raise ValueError('scope must be a nonempty string')
        if not isinstance(occurrence_id, str) or not occurrence_id:
            raise ValueError('occurrence_id must be a nonempty string')
        return _stage_compact_plan_proposals(
            store, plan, projection=projection, scope=scope,
            occurrence_id=occurrence_id, visible=visible,
            failure_ids=failure_ids, trajectory_id=trajectory_id)
    validate_behavior_plan(plan, projection=projection)
    if store is None:
        raise ValueError('a Store is required to stage behavior-plan proposals')
    target = plan['target']
    if not isinstance(scope, str) or not scope:
        raise ValueError('scope must be a nonempty string')
    if not isinstance(occurrence_id, str) or not occurrence_id:
        raise ValueError('occurrence_id must be a nonempty string')
    if visible is None:
        visible_obj = {'nodes': {target: {}}}
    else:
        if not isinstance(visible, Mapping):
            raise TypeError('visible must be a mapping with nodes')
        visible_obj = copy.deepcopy(dict(visible))
    plan_ref = store.artifact(plan)
    plan_digest = digest(plan)
    report = behavior_plan_validation_report(plan, projection=projection)
    outcomes = []
    for index, proposal in enumerate(plan.get('proposals') or []):
        proposal_name = proposal.get('name') if isinstance(proposal, Mapping) else None
        step = _step_for_proposal(plan, proposal_name) if proposal_name else None
        normalized, normalization = normalize_plan_proposal(
            proposal, target=target, step=step, index=index)
        name = normalized['name']
        proposal_ref = 'proposal:' + name
        proposal_occurrence = occurrence_id + ':' + name
        staged = stage_suggestion(
            store, copy.deepcopy(normalized), scope=scope,
            occurrence_id=proposal_occurrence, visible=visible_obj,
            failure_ids=failure_ids)
        prior = store.get('raw', 'teacher-suggestion:' + staged['capability_id']) or {}
        ingest_outcome = prior.get('ingest') if isinstance(prior.get('ingest'), Mapping) else {}
        outcome = {
            'kind': PLAN_SUGGESTION_LINK_KIND,
            'schema_version': BEHAVIOR_PLAN_SCHEMA,
            'task_id': target,
            'trajectory_id': trajectory_id,
            'scope': scope,
            'occurrence_id': proposal_occurrence,
            'plan_ref': plan_ref,
            'plan_digest': plan_digest,
            'proposal_ref': proposal_ref,
            'proposal_name': name,
            'proposal_digest': digest(proposal),
            'normalized_proposal_digest': digest(normalized),
            'suggestion_ref': store.artifact(normalized),
            'capability_id': staged['capability_id'],
            'state': staged['state'],
            'stored': ingest_outcome.get('stored'),
            'ingest_state': ingest_outcome.get('state'),
            'candidate_id': staged['candidate_id'],
            'approval': 'pending',
            'available_for_bind': False,
            'installed': False,
            'formal_verification': False,
            'training_eligible': False,
            'binding_authorized': False,
            'validation_level': 'structural_and_referential_only',
            'formal_pass': False,
        }
        if ingest_outcome.get('diagnostic') is not None:
            outcome['ingest_diagnostic'] = copy.deepcopy(ingest_outcome['diagnostic'])
        if normalization:
            outcome['harness_normalization'] = copy.deepcopy(normalization)
        public(outcome)
        safe(outcome)
        record_id = 'l2-behavior-plan-suggestion:' + digest(
            [scope, occurrence_id, target, name, plan_digest, trajectory_id])
        store.append('raw', record_id, outcome)
        outcomes.append(copy.deepcopy(outcome))
    return outcomes


def _normalize_suggestion_outcomes(suggestion_outcomes):
    if suggestion_outcomes is None:
        return {}
    if isinstance(suggestion_outcomes, Mapping):
        result = {}
        for key, row in suggestion_outcomes.items():
            if isinstance(row, Mapping):
                result[key] = row
                if isinstance(row.get('proposal_name'), str):
                    result[row['proposal_name']] = row
                if isinstance(row.get('proposal_ref'), str):
                    result[row['proposal_ref']] = row
        return result
    result = {}
    for row in suggestion_outcomes:
        if not isinstance(row, Mapping):
            continue
        if isinstance(row.get('proposal_name'), str):
            result[row['proposal_name']] = row
        if isinstance(row.get('proposal_ref'), str):
            result[row['proposal_ref']] = row
    return result


_HEX_GIT = re.compile(r'^[0-9a-f]{40}(?:[0-9a-f]{24})?$')
_HEX_SHA256 = re.compile(r'^[0-9a-f]{64}$')


def _source_refs_intact(source):
    """Return source_refs verbatim; never drop fields or rows."""
    if not isinstance(source, Mapping):
        return []
    refs = source.get('source_refs')
    if not isinstance(refs, list):
        return []
    return copy.deepcopy(refs)


def _source_ref_status(row):
    if not isinstance(row, Mapping):
        return 'PENDING_REVIEW', ['source_ref_shape']
    commit = row.get('commit')
    if (row.get('experiment_source') is True
            or row.get('source_kind') in {'synthetic_experiment', 'experiment_fixture'}
            or (isinstance(commit, str) and commit.startswith(('sha256:', 'synthetic:')))):
        return 'EXPERIMENT_ONLY', []
    missing = []
    if not (isinstance(row.get('repo'), str) and row['repo'].strip()):
        missing.append('repo')
    if not (isinstance(commit, str) and _HEX_GIT.fullmatch(commit)):
        missing.append('commit')
    if not (isinstance(row.get('path'), str) and row['path'].strip()):
        missing.append('path')
    blob = row.get('git_blob') if row.get('git_blob') is not None else row.get('blob')
    if not (isinstance(blob, str) and _HEX_GIT.fullmatch(blob)):
        missing.append('git_blob')
    start_line = row.get('start_line') if row.get('start_line') is not None else row.get('line')
    end_line = row.get('end_line')
    if (type(start_line) is not int or type(end_line) is not int
            or start_line < 0 or end_line < start_line):
        missing.append('source_range')
    if not any(isinstance(row.get(key), str) and _HEX_SHA256.fullmatch(row[key])
               for key in ('sha256', 'file_sha256', 'function_sha256')):
        missing.append('content_sha256')
    if missing:
        return 'PENDING_REVIEW', missing
    return 'COMPLETE_CP', []


def source_provenance_summary(source_refs):
    """Classify provenance without altering or discarding source_refs."""
    per_ref = []
    statuses = []
    missing_fields = []
    for index, row in enumerate(source_refs):
        status, missing = _source_ref_status(row)
        per_ref.append({'index': index, 'status': status, 'missing_fields': list(missing)})
        statuses.append(status)
        for field in missing:
            if field not in missing_fields:
                missing_fields.append(field)
    if not source_refs:
        status = 'PENDING_REVIEW'
        missing_fields = ['source_refs']
    elif all(item == 'COMPLETE_CP' for item in statuses):
        status = 'COMPLETE_CP'
        missing_fields = []
    elif any(item == 'EXPERIMENT_ONLY' for item in statuses):
        status = 'EXPERIMENT_ONLY'
    else:
        status = 'PENDING_REVIEW'
    return {
        'status': status,
        'promotion_eligible': status == 'COMPLETE_CP',
        'review_required': status != 'COMPLETE_CP',
        'missing_fields': missing_fields,
        'source_refs_digest': digest(source_refs),
        'per_ref': per_ref,
    }


def _verification_summary(verification):
    test_result = verification.get('test_result')
    cases = test_result.get('cases') if isinstance(test_result, Mapping) else None
    if isinstance(cases, list):
        total = len(cases)
        passed = sum(1 for row in cases
                     if isinstance(row, Mapping) and row.get('status') == 'PASS')
    else:
        total = verification.get('total_count')
        passed = verification.get('passed_count')
    return {
        'status': verification.get('status'),
        'accepted': verification.get('accepted'),
        'stage': verification.get('stage'),
        'error_code': verification.get('error_code'),
        'attempt_id': verification.get('attempt_id'),
        'trajectory_id': verification.get('trajectory_id'),
        'test_cases_total': total,
        'test_cases_passed': passed,
        'verification_digest': digest(verification),
        'formal_primitive_certification': 'NOT_APPLIED',
        'training_eligible': False,
    }


def _l3_edit_from(message):
    if isinstance(message, Mapping) and message.get('kind') == 'layered_role_message':
        if message.get('role') != 'L3':
            raise ValueError('local implementation must be an L3 role message')
        edit = message.get('content')
    else:
        edit = message
    if not isinstance(edit, Mapping) or edit.get('kind') != 'l3_local_edit':
        raise ValueError('an l3_local_edit is required for local implementation evidence')
    if edit.get('mode') not in {'patch', 'fim'}:
        raise ValueError('L3 local edit mode must be patch or fim')
    return edit


def _normalize_reuse_value(value):
    if not isinstance(value, Mapping):
        return None, 'reuse_value_assessment_required'
    if value.get('assessed') is not True:
        return None, 'reuse_value_assessment_required'
    if type(value.get('has_reuse_value')) is not bool:
        return None, 'reuse_value_assessment_required'
    if not isinstance(value.get('scope'), str) or not value['scope'].strip():
        return None, 'reuse_value_assessment_required'
    if not isinstance(value.get('rationale'), str) or not value['rationale'].strip():
        return None, 'reuse_value_assessment_required'
    normalized = copy.deepcopy(dict(value))
    normalized.setdefault('generic_candidate', normalized['scope'] == 'generic')
    normalized['training_eligible'] = False
    normalized['available_for_bind'] = False
    return normalized, None


def _behavior_entry_for(behavior_evidence, *keys):
    if not isinstance(behavior_evidence, Mapping):
        return {}
    for key in keys:
        if isinstance(key, str) and isinstance(behavior_evidence.get(key), Mapping):
            return behavior_evidence[key]
    return {}


def _independent_test_declared(entry):
    test = entry.get('independent_test') if isinstance(entry, Mapping) else None
    if not isinstance(test, Mapping) or test.get('status') != 'PASS':
        return False
    evidence_ref = test.get('evidence_ref')
    has_ref = isinstance(evidence_ref, str) and bool(_HEX_SHA256.fullmatch(evidence_ref))
    return test.get('independent') is True or has_ref


def record_verified_local_implementation(store, plan, *, l3_message, verification, source,
                                         suggestion_outcomes=None, task_id=None,
                                         trajectory_id=None, reuse_value=None,
                                         behavior_evidence=None, projection=None):
    """Record post-verification local implementation evidence for review.

    ``reuse_value`` is an explicit assessment:
    ``{assessed: True, has_reuse_value: bool, scope: str, rationale: str,
    generic_candidate?: bool}``.  A whole-task PASS is context, not independent
    per-behavior test evidence.  ``behavior_evidence`` may map a proposal name
    or ref to an independent behavior test and optional sub-region/family data.

    This helper never binds, installs, promotes or modifies the frozen catalog.
    """
    validate_behavior_plan(plan, projection=projection)
    if store is None:
        raise ValueError('a Store is required to record a local implementation candidate')
    if not isinstance(verification, Mapping):
        raise ValueError('verification result must be a mapping')
    if verification.get('training_eligible') is True:
        raise ValueError('training_eligible must remain False')
    if verification.get('status') != 'PASS':
        return {
            'recorded': False,
            'reason': 'verification_not_pass',
            'status': verification.get('status'),
            'candidate_records': [],
            'training_eligible': False,
            'available_for_bind': False,
        }
    reuse_assessment, reuse_error = _normalize_reuse_value(reuse_value)
    if reuse_error is not None:
        return {
            'recorded': False,
            'reason': reuse_error,
            'status': verification.get('status'),
            'candidate_records': [],
            'training_eligible': False,
            'available_for_bind': False,
        }
    if reuse_assessment['has_reuse_value'] is not True:
        return {
            'recorded': False,
            'reason': 'no_reuse_value',
            'status': verification.get('status'),
            'reuse_value_assessment': copy.deepcopy(reuse_assessment),
            'candidate_records': [],
            'training_eligible': False,
            'available_for_bind': False,
        }

    edit = _l3_edit_from(l3_message)
    target = plan['target']
    plan_digest = digest(plan)
    original_proposals = {row['name']: row for row in plan.get('proposals') or []
                          if isinstance(row, Mapping) and isinstance(row.get('name'), str)}
    normalized_proposals = {}
    for index, (name, proposal) in enumerate(original_proposals.items()):
        step = _step_for_proposal(plan, name)
        normalized, _normalization = normalize_plan_proposal(
            proposal, target=target, step=step, index=index)
        normalized_proposals[name] = normalized
    outcome_index = _normalize_suggestion_outcomes(suggestion_outcomes)
    verification_info = _verification_summary(verification)
    source_info = copy.deepcopy(dict(source)) if isinstance(source, Mapping) else {
        'path': edit.get('path')}
    source_refs = _source_refs_intact(source)
    source_provenance = source_provenance_summary(source_refs)
    behavior_map = behavior_evidence if isinstance(behavior_evidence, Mapping) else {}

    implementation = {
        'mode': edit.get('mode'),
        'path': edit.get('path'),
        'start_line': edit.get('start_line'),
        'end_line': edit.get('end_line'),
        'base_hash': edit.get('base_hash'),
        'replacement': edit.get('replacement'),
        'original': edit.get('original'),
        'prefix': edit.get('prefix'),
        'suffix': edit.get('suffix'),
    }
    fim_diff = {
        'mode': edit.get('mode'),
        'path': edit.get('path'),
        'start_line': edit.get('start_line'),
        'end_line': edit.get('end_line'),
        'base_hash': edit.get('base_hash'),
        'replacement_digest': digest(edit.get('replacement') or ''),
        'edit_digest': digest(implementation),
    }
    if edit.get('mode') == 'patch':
        fim_diff['original_digest'] = digest(edit.get('original') or '')
    else:
        fim_diff['prefix_digest'] = digest(edit.get('prefix') or '')
        fim_diff['suffix_digest'] = digest(edit.get('suffix') or '')
    patch_digest = digest(fim_diff)

    obligation_names = []
    for step in plan['steps']:
        if step['kind'] != 'implementation_obligation':
            continue
        proposal = _resolve_proposal_ref(step['proposal_ref'], original_proposals)
        if proposal is None:
            raise ValueError('implementation obligation references an undeclared proposal')
        if proposal['name'] not in obligation_names:
            obligation_names.append(proposal['name'])

    records = []
    seen_proposals = set()
    for step in plan['steps']:
        if step['kind'] != 'implementation_obligation':
            continue
        original_proposal = _resolve_proposal_ref(step['proposal_ref'], original_proposals)
        if original_proposal is None:
            raise ValueError('implementation obligation references an undeclared proposal')
        name = original_proposal['name']
        if name in seen_proposals:
            continue
        seen_proposals.add(name)
        proposal = normalized_proposals[name]
        proposal_ref = 'proposal:' + name
        outcome = outcome_index.get(name) or outcome_index.get(proposal_ref) or {}
        capability_id = outcome.get('capability_id') or _capability_id(proposal)
        suggestion_ref = outcome.get('suggestion_ref') or store.artifact(proposal)
        suggestion_state = outcome.get('state')
        suggestion_candidate_id = outcome.get('candidate_id')

        entry = _behavior_entry_for(behavior_map, name, proposal_ref, step.get('id'))
        independent_evidence = _independent_test_declared(entry)
        declared_test = copy.deepcopy(entry.get('independent_test')) if isinstance(
            entry.get('independent_test'), Mapping) else None
        source_region = entry.get('source_region') if isinstance(entry.get('source_region'), Mapping) else None
        if source_region is not None:
            subregion = {
                'path': source_region.get('path', edit.get('path')),
                'start_line': source_region.get('start_line'),
                'end_line': source_region.get('end_line'),
                'granularity': 'behavior_sub_region',
            }
        else:
            subregion = {
                'path': edit.get('path'),
                'start_line': edit.get('start_line'),
                'end_line': edit.get('end_line'),
                'granularity': 'whole_task_edit_context',
            }
        verification_scope = ('independent_behavior_test' if independent_evidence
                              else 'whole_task_patch_context_only')
        evidence_status = ('INDEPENDENT_BEHAVIOR_TEST_DECLARED' if independent_evidence
                           else 'PENDING_INDEPENDENT_BEHAVIOR_TESTS')
        parent_primitive_id = entry.get('parent_primitive_id')
        parent_revision = entry.get('parent_revision')
        variant_id = entry.get('variant_id')
        family_id = entry.get('family_id')
        promotion_blockers = []
        if not source_provenance['promotion_eligible']:
            promotion_blockers.append('SOURCE_PROVENANCE_' + source_provenance['status'])
        if not independent_evidence:
            promotion_blockers.append('INDEPENDENT_BEHAVIOR_EVIDENCE_MISSING')
        if not reuse_assessment.get('generic_candidate'):
            promotion_blockers.append('TASK_LOCAL_OR_REVIEW_SCOPE_ONLY')

        evidence = {
            'schema_version': LOCAL_IMPLEMENTATION_EVIDENCE_SCHEMA,
            'kind': 'l2-local-implementation-evidence',
            'task_id': task_id or target,
            'trajectory_id': trajectory_id,
            'plan_digest': plan_digest,
            'proposal_ref': proposal_ref,
            'proposal_name': name,
            'proposal_digest': digest(original_proposal),
            'normalized_proposal_digest': digest(proposal),
            'suggestion_ref': suggestion_ref,
            'suggestion_capability_id': capability_id,
            'suggestion_state': suggestion_state,
            'suggestion_candidate_id': suggestion_candidate_id,
            'implementation': copy.deepcopy(implementation),
            'implementation_scope': 'whole_task_patch_context',
            'behavior_subregion': copy.deepcopy(subregion),
            'fim_diff': copy.deepcopy(fim_diff),
            'patch_digest': patch_digest,
            'verification': copy.deepcopy(verification_info),
            'verification_scope': verification_scope,
            'independent_evidence': bool(independent_evidence),
            'declared_independent_test': copy.deepcopy(declared_test),
            'whole_task_verification_context_only': not independent_evidence,
            'shared_patch_context': not independent_evidence,
            'shared_patch_behavior_count': len(obligation_names),
            'evidence_status': evidence_status,
            'source': copy.deepcopy(source_info),
            'source_refs': copy.deepcopy(source_refs),
            'source_provenance': copy.deepcopy(source_provenance),
            'reuse_value': copy.deepcopy(reuse_assessment),
            'candidate_scope': reuse_assessment.get('scope'),
            'generic_candidate': bool(reuse_assessment.get('generic_candidate')),
            'parent_primitive_id': parent_primitive_id,
            'parent_revision': parent_revision,
            'variant_id': variant_id,
            'family_id': family_id,
            'promotion_blockers': promotion_blockers,
            'promotion_eligible': False,
            'attribution': 'l3_local_implementation_pending_review',
            'approval': 'pending',
            'available_for_bind': False,
            'installed': False,
            'formal_verification': False,
            'binding_authorized': False,
            'training_eligible': False,
        }
        public(evidence)
        safe(evidence)
        evidence_ref = store.artifact(evidence)

        semantic_record = {
            'id': proposal['name'],
            'revision': 0,
            'description': proposal['needed_function'],
            'inputs': copy.deepcopy(proposal['inputs']),
            'output': copy.deepcopy(proposal['output']),
            'tags': [],
            'errors': [],
            'effects': copy.deepcopy(proposal['effects']),
            'contracts': {
                'requires': copy.deepcopy(proposal['requires']),
                'ensures': copy.deepcopy(proposal['ensures']),
            },
            'obligations': [proposal['validation_plan']],
            'expandable': False,
            'provenance': {
                'source': 'l2-local-implementation:' + digest(
                    [plan_digest, name, evidence_ref, evidence_status]),
                'license': 'UNKNOWN',
            },
        }
        assumptions = [
            'Local implementation from an L3 task edit; not a bound, installed or promoted Primitive.',
            'Original suggestion ref: ' + suggestion_ref + '; implementation/test evidence ref: ' + evidence_ref + '.',
            'Source path: ' + str(edit.get('path')) + '; FIM mode: ' + str(edit.get('mode')) + '.',
            'Reuse remains pending independent review, tests, license and contamination checks.',
            'Reuse value assessment: scope=' + str(reuse_assessment.get('scope'))
            + '; generic_candidate=' + str(bool(reuse_assessment.get('generic_candidate')))
            + '; rationale=' + str(reuse_assessment.get('rationale')),
            'Source provenance: status=' + str(source_provenance['status'])
            + '; promotion_eligible=' + str(source_provenance['promotion_eligible'])
            + '; missing_fields=' + ','.join(source_provenance.get('missing_fields') or []),
            'Evidence scope: ' + verification_scope
            + '; independent_evidence=' + str(bool(independent_evidence))
            + '; whole_task_verification_is_context_only=' + str(not independent_evidence),
        ]
        if parent_primitive_id or family_id or variant_id:
            assumptions.append(
                'Behavior relation: parent_primitive_id=' + str(parent_primitive_id)
                + '; parent_revision=' + str(parent_revision)
                + '; family_id=' + str(family_id) + '; variant_id=' + str(variant_id))
        proposal_record = {
            'candidate_ref': 'l2-local-implementation:' + digest(
                [plan_digest, name, evidence_ref, capability_id]),
            'operation': 'needs_review',
            'target_ref': None,
            'semantic_record': semantic_record,
            'provider_proposal': None,
            'optional_body_ref': evidence_ref,
            'source_refs': copy.deepcopy(source_refs),
            'source_provenance': copy.deepcopy(source_provenance),
            'assumptions': assumptions,
            'obligations': ['independent tests', 'human review', 'license review', 'contamination review'],
            'unknowns': ['No standalone reusable provider or formal certification is claimed.']
            + (['Independent behavior-level test evidence missing.'] if not independent_evidence else []),
            'rationale': ('Post-verification local implementation recorded for review; '
                          + ('whole-task patch is context only, not independent behavior evidence.'
                             if not independent_evidence else
                             'independent behavior-level test evidence was explicitly supplied.')),
        }
        validate('primitive_proposal', proposal_record)
        try:
            ingest_outcome = ingest(proposal_record, store)
        except (ValueError, KeyError, TypeError, OSError) as error:
            # Unsupported prospective signatures remain reviewable suggestions;
            # never narrow or forge types to force admission.
            ingest_outcome = {
                'state': 'Suggestion',
                'stored': False,
                'diagnostic': failure(error, 'l2_behavior_plan.cold_start_ingest',
                                      'CONFIGURATION_BLOCKED'),
            }
        sidecar_outcome = None
        if (ingest_outcome.get('state') == 'Candidate' and ingest_outcome.get('stored')
                and (family_id or parent_primitive_id or variant_id or isinstance(entry.get('derivation'), Mapping))):
            try:
                from .primitive_variants import attach_candidate_sidecar, build_family_sidecar
                sidecar_subject = copy.deepcopy(semantic_record)
                for key in ('implementation', 'environment'):
                    if isinstance(entry.get(key), Mapping):
                        sidecar_subject[key] = copy.deepcopy(entry[key])
                sidecar_subject['source_refs'] = copy.deepcopy(source_refs)
                if isinstance(family_id, str):
                    sidecar_subject['family_id'] = family_id
                if isinstance(parent_primitive_id, str):
                    sidecar_subject['parent_primitive_id'] = parent_primitive_id
                if parent_revision is not None:
                    sidecar_subject['parent_revision'] = parent_revision
                sidecar = build_family_sidecar(
                    sidecar_subject, family_id=family_id if isinstance(family_id, str) else None,
                    variant_id=variant_id if isinstance(variant_id, str) else None,
                    relation_review_status='PENDING_REVIEW',
                    derivation=entry.get('derivation') if isinstance(entry.get('derivation'), Mapping) else None,
                )
                attached = attach_candidate_sidecar(store, ingest_outcome['candidate_id'], sidecar)
                sidecar_outcome = {
                    'attached': True,
                    'sidecar': copy.deepcopy(sidecar),
                    'result': copy.deepcopy(attached),
                }
            except Exception as error:
                sidecar_outcome = {
                    'attached': False,
                    'error_type': type(error).__name__,
                    'error_code': getattr(error, 'code', None),
                    'training_eligible': False,
                }
        link_record = {
            'schema_version': LOCAL_IMPLEMENTATION_CANDIDATE_SCHEMA,
            'kind': 'l2-local-implementation-candidate',
            'task_id': task_id or target,
            'trajectory_id': trajectory_id,
            'plan_digest': plan_digest,
            'proposal_ref': proposal_ref,
            'proposal_name': name,
            'proposal_digest': digest(original_proposal),
            'normalized_proposal_digest': digest(proposal),
            'suggestion_ref': suggestion_ref,
            'suggestion_capability_id': capability_id,
            'evidence_ref': evidence_ref,
            'fim_diff_digest': patch_digest,
            'verification_status': verification.get('status'),
            'verification_scope': verification_scope,
            'independent_evidence': bool(independent_evidence),
            'evidence_status': evidence_status,
            'shared_patch_context': not independent_evidence,
            'shared_patch_behavior_count': len(obligation_names),
            'behavior_subregion': copy.deepcopy(subregion),
            'source_refs': copy.deepcopy(source_refs),
            'source_provenance': copy.deepcopy(source_provenance),
            'reuse_value': copy.deepcopy(reuse_assessment),
            'candidate_scope': reuse_assessment.get('scope'),
            'generic_candidate': bool(reuse_assessment.get('generic_candidate')),
            'parent_primitive_id': parent_primitive_id,
            'parent_revision': parent_revision,
            'variant_id': variant_id,
            'family_id': family_id,
            'promotion_blockers': promotion_blockers,
            'promotion_eligible': False,
            'candidate_ref': proposal_record['candidate_ref'],
            'candidate_id': ingest_outcome.get('candidate_id'),
            'ingest_state': ingest_outcome.get('state'),
            'stored': ingest_outcome.get('stored'),
            'excluded': ingest_outcome.get('state') == 'Excluded',
            'approval': 'pending',
            'available_for_bind': False,
            'installed': False,
            'formal_verification': False,
            'binding_authorized': False,
            'training_eligible': False,
        }
        if ingest_outcome.get('diagnostic') is not None:
            link_record['ingest_diagnostic'] = copy.deepcopy(ingest_outcome['diagnostic'])
        if sidecar_outcome is not None:
            link_record['family_sidecar'] = copy.deepcopy(sidecar_outcome)
        public(link_record)
        safe(link_record)
        record_id = 'l2-local-implementation-candidate:' + digest(
            [plan_digest, name, evidence_ref])
        store.append('raw', record_id, link_record)

        records.append({
            'proposal_ref': proposal_ref,
            'proposal_name': name,
            'suggestion_ref': suggestion_ref,
            'suggestion_capability_id': capability_id,
            'evidence_ref': evidence_ref,
            'candidate_ref': proposal_record['candidate_ref'],
            'candidate_id': ingest_outcome.get('candidate_id'),
            'state': ingest_outcome.get('state'),
            'stored': ingest_outcome.get('stored'),
            'independent_evidence': bool(independent_evidence),
            'verification_scope': verification_scope,
            'evidence_status': evidence_status,
            'source_provenance_status': source_provenance['status'],
            'shared_patch_context': not independent_evidence,
            'generic_candidate': bool(reuse_assessment.get('generic_candidate')),
            'candidate_scope': reuse_assessment.get('scope'),
            'promotion_eligible': False,
            'promotion_blockers': list(promotion_blockers),
            'approval': 'pending',
            'available_for_bind': False,
            'installed': False,
            'formal_verification': False,
            'training_eligible': False,
        })

    if not records:
        return {
            'recorded': False,
            'reason': 'no_implementation_obligation',
            'status': verification.get('status'),
            'reuse_value_assessment': copy.deepcopy(reuse_assessment),
            'candidate_records': [],
            'training_eligible': False,
            'available_for_bind': False,
        }
    return {
        'recorded': True,
        'task_id': task_id or target,
        'trajectory_id': trajectory_id,
        'plan_digest': plan_digest,
        'verification_status': verification.get('status'),
        'reuse_value_assessment': copy.deepcopy(reuse_assessment),
        'source_provenance': copy.deepcopy(source_provenance),
        'candidate_records': records,
        'independent_evidence_count': sum(1 for row in records if row['independent_evidence']),
        'promoted': False,
        'installed': False,
        'binding_authorized': False,
        'available_for_bind': False,
        'training_eligible': False,
    }
