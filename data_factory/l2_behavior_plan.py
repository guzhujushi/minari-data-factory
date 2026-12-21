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


class BehaviorPlanError(ValueError):
    """Structural or referential failure in a lightweight L2 behavior plan."""

    def __init__(self, reason, *, code='BEHAVIOR_PLAN_INVALID', **details):
        self.code = code
        self.details = dict(details, code=code)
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
    return _pop_defs(primitive_suggestion())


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
    document['$defs'] = core_defs()
    return document


def _validate_jsonschema(document, value):
    errors = sorted(Draft202012Validator(document).iter_errors(value),
                    key=lambda error: (str(error.path), error.message))
    if errors:
        first = errors[0]
        raise BehaviorPlanError(
            f'{BEHAVIOR_PLAN_SCHEMA}: {first.json_path}: {first.message}',
            code='BEHAVIOR_PLAN_SCHEMA', field=first.json_path,
            constraint=first.validator, expected=first.validator_value,
            actual=first.instance)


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
    proposal linkage, and blocking-gap separation.
    """
    limits = _limits(limits)
    public(value)
    if not isinstance(value, Mapping) or value.get('kind') != BEHAVIOR_PLAN_KIND:
        raise BehaviorPlanError('value is not a lightweight behavior plan',
                                code='BEHAVIOR_PLAN_KIND')
    node_id = projection.get('node_id') if isinstance(projection, Mapping) else None
    allowed_primitives = None
    if isinstance(projection, Mapping):
        # Only operator-authorized IDs are adoptable.  A projection without an
        # explicit primitives list authorizes none (retrieval candidates never
        # become bindable merely by being retrieved).
        allowed_primitives = list(projection.get('primitives') or [])
    document = behavior_plan_schema(
        target=node_id if isinstance(node_id, str) and node_id else None,
        allowed_primitives=allowed_primitives, limits=limits)
    _validate_jsonschema(document, value)

    target = value['target']
    if isinstance(node_id, str) and node_id and target != node_id:
        raise BehaviorPlanError('behavior plan target differs from projected node_id',
                                code='BEHAVIOR_PLAN_TARGET')
    steps = value['steps']
    proposals = list(value.get('proposals') or [])
    gaps = list(value.get('gaps') or [])

    if any(gap.get('blocking') is True for gap in gaps):
        raise BehaviorPlanError(
            'blocking gaps must use l2_need_context instead of a behavior plan',
            code='BEHAVIOR_PLAN_BLOCKING_GAP')

    # Validate proposals against the exact existing primitive_suggestion schema.
    proposals_by_name = {}
    for proposal in proposals:
        try:
            validate('primitive_suggestion_v012', proposal)
        except SchemaError as error:
            raise BehaviorPlanError(
                'behavior plan proposal is not a valid primitive_suggestion: ' + str(error),
                code='BEHAVIOR_PLAN_PROPOSAL_SCHEMA') from error
        name = proposal['name']
        if name in proposals_by_name:
            raise BehaviorPlanError('duplicate proposal name in behavior plan: ' + name,
                                    code='BEHAVIOR_PLAN_DUPLICATE_PROPOSAL')
        proposals_by_name[name] = proposal
        if proposal.get('related_task') != target:
            raise BehaviorPlanError(
                'proposal related_task differs from behavior plan target: ' + name,
                code='BEHAVIOR_PLAN_PROPOSAL_TASK')

    external_ids, external_names = _projection_external_refs(projection)
    has_projection = isinstance(projection, Mapping)
    step_by_id = {}
    output_owner = {}
    for index, step in enumerate(steps):
        step_id = step['id']
        output = step['output']
        if step_id in step_by_id:
            raise BehaviorPlanError('duplicate step id in behavior plan: ' + step_id,
                                    code='BEHAVIOR_PLAN_DUPLICATE_STEP')
        step_by_id[step_id] = index
        if output in output_owner:
            raise BehaviorPlanError('duplicate output ID in behavior plan: ' + output,
                                    code='BEHAVIOR_PLAN_DUPLICATE_OUTPUT')
        if has_projection and (output in external_ids or output in external_names):
            raise BehaviorPlanError('local output ID shadows an external symbol: ' + output,
                                    code='BEHAVIOR_PLAN_OUTPUT_SHADOWS_EXTERNAL')
        output_owner[output] = index

    def classify_ref(ref, step_index, *, field):
        if ref in output_owner:
            return ('local', output_owner[ref])
        if ref in step_by_id:
            subject = (f'step {steps[step_index]["id"]}'
                       if step_index is not None else field + ' reference')
            raise BehaviorPlanError(
                f'{subject} {field} references step id {ref!r}, not an output ID',
                code='BEHAVIOR_PLAN_STEP_ID_REF')
        if not has_projection:
            return ('external', None)
        if ref in external_ids or ref in external_names:
            return ('external', None)
        raise BehaviorPlanError(
            f'external reference {ref!r} has no BCS/signature evidence in the projection',
            code='BEHAVIOR_PLAN_EXTERNAL_SOURCE', reference=ref)

    edges = []
    for index, step in enumerate(steps):
        for ref in step.get('inputs') or []:
            kind, producer = classify_ref(ref, index, field='input')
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
                    code='BEHAVIOR_PLAN_UNKNOWN_DEPENDENCY')
            edges.append((step_by_id[dep], index))

    _assert_acyclic([step['id'] for step in steps], edges)

    # Array order expresses sequential behavior order; after cycle detection,
    # reject any remaining forward reference explicitly.
    for index, step in enumerate(steps):
        for ref in step.get('inputs') or []:
            if ref in output_owner and output_owner[ref] > index:
                raise BehaviorPlanError(
                    f'step {step["id"]} uses output {ref!r} before its producer step',
                    code='BEHAVIOR_PLAN_FORWARD_REFERENCE')
        for dep in step.get('depends_on') or []:
            if step_by_id[dep] > index:
                raise BehaviorPlanError(
                    f'step {step["id"]} depends on a later step {dep!r}',
                    code='BEHAVIOR_PLAN_FORWARD_DEPENDENCY')

    return_ref = value['return']
    classify_ref(return_ref, None, field='return')

    candidates_by_id = {}
    for row in _projection_candidates(projection):
        candidates_by_id.setdefault(row['id'], []).append(row)

    for step in steps:
        if step['kind'] == 'primitive_ref':
            primitive_id = step['primitive_id']
            if has_projection and primitive_id not in set(allowed_primitives):
                raise BehaviorPlanError(
                    'primitive_ref is not in the operator-authorized primitives list: ' + primitive_id,
                    code='BEHAVIOR_PLAN_PRIMITIVE_NOT_AUTHORIZED')
            matched = candidates_by_id.get(primitive_id) or []
            if matched:
                revisions = [row.get('revision') for row in matched
                             if row.get('revision') is not None]
                if revisions and step['revision'] not in revisions:
                    raise BehaviorPlanError(
                        'primitive_ref revision does not match the projected candidate: ' + primitive_id,
                        code='BEHAVIOR_PLAN_PRIMITIVE_REVISION', expected=revisions,
                        actual=step['revision'])
                variant_id = ((step.get('variant') or {}).get('variant_id')
                              if isinstance(step.get('variant'), Mapping) else None)
                projected_variants = [
                    ((row.get('variant') or {}).get('id')
                     if isinstance(row.get('variant'), Mapping) else None)
                    for row in matched
                ]
                projected_variants = [value for value in projected_variants if value is not None]
                if variant_id and projected_variants and variant_id not in projected_variants:
                    raise BehaviorPlanError(
                        'primitive_ref variant does not match the projected candidate: ' + primitive_id,
                        code='BEHAVIOR_PLAN_PRIMITIVE_VARIANT',
                        expected=projected_variants, actual=variant_id)
                if all(((row.get('compatibility') or {}).get('status') == 'FAIL')
                       for row in matched):
                    raise BehaviorPlanError(
                        'primitive_ref points at a candidate with a failed contract check: ' + primitive_id,
                        code='BEHAVIOR_PLAN_PRIMITIVE_INCOMPATIBLE')
        elif step['kind'] == 'implementation_obligation':
            if _resolve_proposal_ref(step['proposal_ref'], proposals_by_name) is None:
                raise BehaviorPlanError(
                    'implementation_obligation proposal_ref is not declared in proposals: '
                    + step['proposal_ref'], code='BEHAVIOR_PLAN_PROPOSAL_MISSING')

    upstream = projection.get('upstream') if isinstance(projection, Mapping) else None
    if isinstance(upstream, Mapping):
        message = upstream.get('message')
        if isinstance(message, Mapping) and message.get('kind') == 'l1_formal_goal_contract':
            if message.get('target') != value['target']:
                raise BehaviorPlanError('behavior plan target differs from upstream L1 target',
                                        code='BEHAVIOR_PLAN_UPSTREAM_TARGET')
            blocking = [row for row in message.get('holes') or []
                        if isinstance(row, Mapping) and row.get('blocking') is True]
            if blocking:
                raise BehaviorPlanError(
                    'upstream L1 contains blocking holes; use l2_need_context instead of planning',
                    code='BEHAVIOR_PLAN_UPSTREAM_BLOCKING_HOLE')
            if not value['goal_ref'].upper().startswith('L1:'):
                raise BehaviorPlanError(
                    'goal_ref must reference the upstream L1 goal', code='BEHAVIOR_PLAN_GOAL_REF')
            if isinstance(message.get('contract'), Mapping):
                contract_ref = value.get('contract_ref')
                if not isinstance(contract_ref, str) or not contract_ref.upper().startswith('L1:'):
                    raise BehaviorPlanError(
                        'contract_ref must reference the upstream L1 contract',
                        code='BEHAVIOR_PLAN_CONTRACT_REF')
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


def stage_plan_proposals(store, plan, *, projection=None, scope, occurrence_id,
                         visible=None, failure_ids=(), trajectory_id=None):
    """Stage proposals from one behavior plan through the existing suggestion lane.

    This never binds, installs, promotes or writes a trusted catalog entry.
    Unsupported signatures remain pending suggestions via stage_suggestion.
    """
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
    for proposal in plan.get('proposals') or []:
        name = proposal['name']
        proposal_ref = 'proposal:' + name
        proposal_occurrence = occurrence_id + ':' + name
        staged = stage_suggestion(
            store, copy.deepcopy(proposal), scope=scope,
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


def _source_refs_from(source):
    if not isinstance(source, Mapping):
        return []
    refs = source.get('source_refs')
    if not isinstance(refs, list):
        return []
    required = {'repo', 'commit', 'path', 'sha256', 'line', 'end_line'}
    valid = []
    for row in refs:
        if not isinstance(row, Mapping):
            continue
        if set(row) != required:
            continue
        if not all(isinstance(row[key], str) and row[key] for key in ('repo', 'commit', 'path', 'sha256')):
            continue
        if len(row['sha256']) != 64 or any(ch not in '0123456789abcdef' for ch in row['sha256']):
            continue
        if type(row['line']) is not int or type(row['end_line']) is not int:
            continue
        if row['line'] < 0 or row['end_line'] < row['line']:
            continue
        valid.append(copy.deepcopy(dict(row)))
    return valid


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


def record_verified_local_implementation(store, plan, *, l3_message, verification, source,
                                         suggestion_outcomes=None, task_id=None,
                                         trajectory_id=None, reuse_value=True,
                                         projection=None):
    """Record post-verification local implementation candidates for reuse review.

    L3 can implement an obligation locally without waiting for Primitive
    promotion.  After a PASS task verification, this helper creates independent
    audit evidence and feeds it to the existing ``ingest`` Candidate lane.
    It never binds, installs, promotes or modifies the frozen catalog.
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
    if reuse_value is not True:
        return {
            'recorded': False,
            'reason': 'no_reuse_value_assessment',
            'status': verification.get('status'),
            'candidate_records': [],
            'training_eligible': False,
            'available_for_bind': False,
        }

    edit = _l3_edit_from(l3_message)
    target = plan['target']
    plan_digest = digest(plan)
    proposals_by_name = {row['name']: row for row in plan.get('proposals') or []}
    outcome_index = _normalize_suggestion_outcomes(suggestion_outcomes)
    verification_info = _verification_summary(verification)
    source_info = copy.deepcopy(dict(source)) if isinstance(source, Mapping) else {
        'path': edit.get('path')}
    source_refs = _source_refs_from(source)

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
    }
    if edit.get('mode') == 'patch':
        fim_diff['original_digest'] = digest(edit.get('original') or '')
    else:
        fim_diff['prefix_digest'] = digest(edit.get('prefix') or '')
        fim_diff['suffix_digest'] = digest(edit.get('suffix') or '')

    records = []
    seen_proposals = set()
    for step in plan['steps']:
        if step['kind'] != 'implementation_obligation':
            continue
        proposal = _resolve_proposal_ref(step['proposal_ref'], proposals_by_name)
        if proposal is None:
            raise ValueError('implementation obligation references an undeclared proposal')
        name = proposal['name']
        if name in seen_proposals:
            continue
        seen_proposals.add(name)
        proposal_ref = 'proposal:' + name
        outcome = outcome_index.get(name) or outcome_index.get(proposal_ref) or {}
        capability_id = outcome.get('capability_id') or _capability_id(proposal)
        suggestion_ref = outcome.get('suggestion_ref') or store.artifact(proposal)
        suggestion_state = outcome.get('state')
        suggestion_candidate_id = outcome.get('candidate_id')

        evidence = {
            'schema_version': LOCAL_IMPLEMENTATION_EVIDENCE_SCHEMA,
            'kind': 'l2-local-implementation-evidence',
            'task_id': task_id or target,
            'trajectory_id': trajectory_id,
            'plan_digest': plan_digest,
            'proposal_ref': proposal_ref,
            'proposal_name': name,
            'proposal_digest': digest(proposal),
            'suggestion_ref': suggestion_ref,
            'suggestion_capability_id': capability_id,
            'suggestion_state': suggestion_state,
            'suggestion_candidate_id': suggestion_candidate_id,
            'implementation': copy.deepcopy(implementation),
            'fim_diff': copy.deepcopy(fim_diff),
            'verification': copy.deepcopy(verification_info),
            'source': copy.deepcopy(source_info),
            'source_refs': copy.deepcopy(source_refs),
            'reuse_value': True,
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
                'source': 'l2-local-implementation:' + digest([plan_digest, name, evidence_ref]),
                'license': 'UNKNOWN',
            },
        }
        proposal_record = {
            'candidate_ref': 'l2-local-implementation:' + digest(
                [plan_digest, name, evidence_ref, capability_id]),
            'operation': 'needs_review',
            'target_ref': None,
            'semantic_record': semantic_record,
            'provider_proposal': None,
            'optional_body_ref': evidence_ref,
            'source_refs': copy.deepcopy(source_refs),
            'assumptions': [
                'Local implementation from an L3 task edit; not a bound, installed or promoted Primitive.',
                'Original suggestion ref: ' + suggestion_ref + '; implementation/test evidence ref: ' + evidence_ref + '.',
                'Source path: ' + str(edit.get('path')) + '; FIM mode: ' + str(edit.get('mode')) + '.',
                'Reuse remains pending independent review, tests, license and contamination checks.',
            ],
            'obligations': ['independent tests', 'human review', 'license review', 'contamination review'],
            'unknowns': ['No standalone reusable provider or formal certification is claimed.'],
            'rationale': 'Post-verification reuse candidate recorded from a local L3 implementation for review.',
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
        link_record = {
            'schema_version': LOCAL_IMPLEMENTATION_CANDIDATE_SCHEMA,
            'kind': 'l2-local-implementation-candidate',
            'task_id': task_id or target,
            'trajectory_id': trajectory_id,
            'plan_digest': plan_digest,
            'proposal_ref': proposal_ref,
            'proposal_name': name,
            'proposal_digest': digest(proposal),
            'suggestion_ref': suggestion_ref,
            'suggestion_capability_id': capability_id,
            'evidence_ref': evidence_ref,
            'fim_diff_digest': digest(fim_diff),
            'verification_status': verification.get('status'),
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
        'candidate_records': records,
        'promoted': False,
        'installed': False,
        'binding_authorized': False,
        'available_for_bind': False,
        'training_eligible': False,
    }
