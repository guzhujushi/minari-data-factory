"""L3 plan-faithful handoff and consumption audit (P0-6).

The handoff is a structured object attached to the L3 projection.  It carries
everything L3 needs without relying on an unconstrained upstream prose blob:

* original L1 target, goal/contract and non-droppable constraints;
* the L2 plan (lightweight behavior plan, strict plan or natural-language plan);
* exact selected Primitive revisions and contracts (when the plan references them);
* pending implementation obligations and their linked proposals;
* CP edit region, base hash and the real repository context;
* an explicit mapping from non-droppable constraints to verification items.

L3 records what it actually adopted, adapted and did not adopt, with reasons.
The runtime audits the record, classifies plan deviations into
``implementation_adaptation`` / ``plan_correction`` / ``error_ignoring``, and
forces any contract change to travel upward instead of silently changing the
request.  Interface verification is only reported when an L3 arrival record
exists; without it the report explicitly says ``l3_arrived=False``.
"""
from __future__ import annotations

import ast
import copy
import re
import textwrap
from collections import Counter
from collections.abc import Mapping

from jsonschema import Draft202012Validator

from .common.schema import digest
from .teacher_tools import public

HANDOFF_SCHEMA = 'l3_plan_handoff_v1'
CONSUMPTION_SCHEMA = 'l3_plan_consumption_v1'
PLAN_FIDELITY_SCHEMA = 'l3_plan_fidelity_v1'
CONSUMPTION_KIND = 'l3-plan-consumption'
ARRIVAL_KIND = 'l3-plan-arrival'

DEVIATION_IMPLEMENTATION_ADAPTATION = 'implementation_adaptation'
DEVIATION_PLAN_CORRECTION = 'plan_correction'
DEVIATION_ERROR_IGNORING = 'error_ignoring'
DEVIATION_KINDS = (
    DEVIATION_IMPLEMENTATION_ADAPTATION,
    DEVIATION_PLAN_CORRECTION,
    DEVIATION_ERROR_IGNORING,
)

DEFAULT_HANDOFF_LIMITS = {
    'max_text_chars': 8000,
    'max_array_items': 64,
    'max_properties': 64,
    'max_code_chars': 65536,
}


class PlanFidelityError(ValueError):
    """Closed plan-fidelity shape or accountability violation."""

    def __init__(self, reason, *, code='PLAN_FIDELITY_INVALID', **details):
        self.code = code
        self.details = dict(details, code=code)
        super().__init__(reason)


def _limits(limits=None):
    resolved = dict(DEFAULT_HANDOFF_LIMITS)
    if isinstance(limits, dict):
        for key in resolved:
            value = limits.get(key)
            if type(value) is int and value > 0:
                resolved[key] = value
    return resolved


def _clip_text(value, limit):
    if not isinstance(value, str):
        return ''
    return value[:limit]


def _obj(properties, required=None):
    return dict(type='object', additionalProperties=False, properties=properties,
                required=list(properties) if required is None else list(required))


def _arr(items, limit):
    return dict(type='array', items=items, maxItems=limit)


def _text(limits, *, min_length=0, max_chars=None):
    return {'type': 'string', 'minLength': min_length,
            'maxLength': limits['max_text_chars'] if max_chars is None else max_chars}


def _nullable_text(limits):
    return {'type': ['string', 'null'], 'maxLength': limits['max_text_chars']}


def _any_object(limits):
    return {'type': 'object', 'additionalProperties': True,
            'maxProperties': limits['max_properties']}


def _nullable(value):
    result = copy.deepcopy(value)
    if isinstance(result.get('type'), str):
        result['type'] = [result['type'], 'null']
    return result


def _source_context(source, limit=8000):
    if not isinstance(source, str):
        return ''
    lines = ['%d: %s' % (number, line) for number, line in enumerate(source.splitlines(), 1)]
    return _clip_text('\n'.join(lines), limit)


def _obligation_text(item):
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for key in ('predicate', 'statement', 'description', 'text'):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return digest(item)
    if item is None:
        return ''
    return str(item)


def _candidate_index(l2_projection):
    index = {}
    projection = l2_projection if isinstance(l2_projection, dict) else {}
    primitive_projection = projection.get('primitive_projection')
    if not isinstance(primitive_projection, dict):
        return index
    for key in ('formal_candidates', 'reference_candidates', 'suggestions'):
        for row in primitive_projection.get(key) or []:
            if isinstance(row, dict) and isinstance(row.get('id'), str):
                index.setdefault(row['id'], []).append(row)
    return index


def _candidate_for_step(candidates, step):
    rows = candidates.get(step.get('primitive_id')) or []
    revision = step.get('revision')
    for row in rows:
        if row.get('revision') == revision:
            return row
    return rows[0] if rows else None


def _selected_primitive(step, candidate):
    contract = {}
    if isinstance(candidate, dict):
        contract = dict(
            inputs=copy.deepcopy(candidate.get('inputs') or []),
            output=copy.deepcopy(candidate.get('output') or {}),
            preconditions=copy.deepcopy(candidate.get('preconditions') or []),
            postconditions=copy.deepcopy(candidate.get('postconditions') or []),
            contracts=copy.deepcopy(candidate.get('contracts') or {}),
            effects=copy.deepcopy(candidate.get('effects') or []),
            obligations=copy.deepcopy(candidate.get('obligations') or []),
        )
    contract_digest = digest(contract) if contract else None
    candidate_class = candidate.get('candidate_class') if isinstance(candidate, dict) else None
    permission = candidate.get('permission') if isinstance(candidate, dict) else None
    if not isinstance(permission, Mapping):
        permission = {
            'formal_candidate': candidate_class == 'formal_candidate',
            'reference_only': candidate_class != 'formal_candidate',
            'plan_reference_allowed': False,
            'binding_authorized': False,
            'executable': False,
            'mutually_exclusive': True,
        }
    environment = candidate.get('environment') if isinstance(candidate, dict) else None
    implementation = environment.get('implementation') if isinstance(environment, Mapping) else None
    if implementation is None and isinstance(candidate, dict):
        implementation = candidate.get('implementation')
    return dict(
        id=step['id'],
        primitive_id=step['primitive_id'],
        revision=copy.deepcopy(step.get('revision')),
        projected_revision=(candidate.get('revision') if isinstance(candidate, dict) else None),
        variant=copy.deepcopy(step.get('variant') or {}),
        state=copy.deepcopy(step.get('state') or {}),
        inputs=copy.deepcopy(step.get('inputs') or []),
        output=step.get('output'),
        depends_on=copy.deepcopy(step.get('depends_on') or []),
        contract=contract,
        contract_digest=contract_digest,
        contract_source=('primitive_projection' if isinstance(candidate, dict) else 'unavailable'),
        candidate_class=candidate_class,
        permission=copy.deepcopy(permission),
        implementation=implementation,
        reference_only=bool(permission.get('reference_only')),
        plan_reference_allowed=bool(permission.get('plan_reference_allowed')),
        compatibility=copy.deepcopy(candidate.get('compatibility') if isinstance(candidate, dict) else None),
        binding_authorized=False,
        executable=False,
        revalidation_required=True,
    )


def _resolved_proposal(step, proposals_by_name):
    reference = str(step.get('proposal_ref') or '')
    name = reference[9:] if reference.startswith('proposal:') else reference
    proposal = proposals_by_name.get(name)
    return name, proposal


def _unique_strings(items):
    result, seen = [], set()
    for item in items or []:
        if not isinstance(item, str):
            continue
        value = item.strip()
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _obligation_key(text):
    value = re.sub(r'\s+', ' ', str(text)).strip().lower()
    value = re.sub(
        r'^(?:l1\.(?:contract|goal)[^:]*|task\.constraints\[\d+\]|plan\.[^:]+):\s*',
        '', value)
    return value


def _compact_pending_proposal(proposal):
    if not isinstance(proposal, Mapping):
        return None
    keys = ('name', 'needed_function', 'inputs', 'output', 'requires', 'ensures',
            'effects', 'validation_plan')
    return {key: copy.deepcopy(proposal[key]) for key in keys if key in proposal}


def _compact_step(step):
    if not isinstance(step, Mapping):
        return {}
    keys = ['id', 'kind', 'primitive_id', 'proposal_ref', 'inputs', 'output',
            'depends_on', 'control', 'state', 'variant']
    if step.get('kind') == 'primitive_ref':
        # Pending obligations carry these for implementation steps; primitive
        # steps keep their own compact contract here.
        keys += ['revision', 'constraints', 'verification_obligations']
    return {key: copy.deepcopy(step[key]) for key in keys if key in step}


def _compact_l2_plan(l2_content, plan_steps):
    compact = {}
    for key in ('kind', 'schema_version', 'target', 'goal_ref', 'contract_ref', 'return'):
        if key in l2_content:
            compact[key] = copy.deepcopy(l2_content[key])
    compact['steps'] = [_compact_step(step) for step in plan_steps]
    if l2_content.get('gaps'):
        compact['gaps'] = copy.deepcopy(l2_content['gaps'])
    if l2_content.get('assumptions'):
        compact['assumptions'] = copy.deepcopy(l2_content['assumptions'])
    return compact


def build_l3_plan_handoff(*, node_id, l1_content=None, l2_content=None,
                          l2_projection=None, task=None, constraints=None,
                          path=None, region=None, base_hash=None, source=None,
                          repo_files=None, require_fidelity=None, limits=None):
    """Build deterministic structured L3 handoff from validated L1/L2 content."""
    resolved = _limits(limits)
    task = task if isinstance(task, dict) else {}
    l1_content = l1_content if isinstance(l1_content, dict) else None
    l2_content = l2_content if isinstance(l2_content, dict) else None
    raw_constraints = [str(item) for item in (constraints or task.get('constraints') or [])
                       if isinstance(item, str) and item.strip()]
    constraints = _unique_strings(raw_constraints)
    constraint_duplicates = len(raw_constraints) - len(constraints)

    l1_block = None
    if l1_content is not None:
        l1_block = dict(
            target=l1_content.get('target'),
            goal=copy.deepcopy(l1_content.get('goal')),
            contract=copy.deepcopy(l1_content.get('contract')),
            holes=copy.deepcopy(l1_content.get('holes') or []),
            constraints=constraints[:resolved['max_array_items']],
            digest=digest(l1_content),
        )

    candidates = _candidate_index(l2_projection)
    selected_primitives = []
    pending_behaviors = []
    accountability = []
    proposals_by_name = {}
    plan_steps = []
    l2_kind = None
    l2_schema_version = None
    l2_plan_block = None
    if isinstance(l2_content, dict):
        l2_kind = l2_content.get('kind')
        l2_schema_version = l2_content.get('schema_version')
        if l2_kind == 'l2_behavior_plan':
            plan_steps = [row for row in (l2_content.get('steps') or []) if isinstance(row, dict)]
            for proposal in l2_content.get('proposals') or []:
                if isinstance(proposal, dict) and isinstance(proposal.get('name'), str):
                    proposals_by_name[proposal['name']] = proposal
            for step in plan_steps:
                step_id = step.get('id')
                if not isinstance(step_id, str):
                    continue
                if step.get('kind') == 'primitive_ref':
                    candidate = _candidate_for_step(candidates, step)
                    selected_primitives.append(_selected_primitive(step, candidate))
                    accountability.append(dict(
                        id=step_id, kind='primitive_ref',
                        primitive_id=step.get('primitive_id'),
                    ))
                elif step.get('kind') == 'implementation_obligation':
                    proposal_name, proposal = _resolved_proposal(step, proposals_by_name)
                    pending_behaviors.append(dict(
                        id=step_id,
                        kind='implementation_obligation',
                        proposal_ref=step.get('proposal_ref'),
                        proposal_name=proposal_name,
                        proposal_digest=(digest(proposal) if isinstance(proposal, dict) else None),
                        proposal=_compact_pending_proposal(proposal),
                        inputs=copy.deepcopy(step.get('inputs') or []),
                        output=step.get('output'),
                        constraints=copy.deepcopy(step.get('constraints') or []),
                        allowed_effects=copy.deepcopy(step.get('allowed_effects') or []),
                        verification_obligations=copy.deepcopy(step.get('verification_obligations') or []),
                        state=copy.deepcopy(step.get('state') or {}),
                        variant=copy.deepcopy(step.get('variant') or {}),
                        depends_on=copy.deepcopy(step.get('depends_on') or []),
                        control=copy.deepcopy(step.get('control') or {}),
                        status='PENDING_L3_LOCAL_IMPLEMENTATION',
                        binding_authorized=False,
                        formal_verification=False,
                    ))
                    accountability.append(dict(
                        id=step_id, kind='implementation_obligation',
                        primitive_id=None,
                    ))
            l2_plan_block = dict(
                kind=l2_kind,
                schema_version=l2_schema_version,
                plan_digest=digest(l2_content),
                goal_ref=l2_content.get('goal_ref'),
                contract_ref=l2_content.get('contract_ref'),
                plan=_compact_l2_plan(l2_content, plan_steps),
                step_count=len(plan_steps),
                proposal_count=len(l2_content.get('proposals') or []),
            )
        elif l2_kind == 'l2_natural_plan':
            text = l2_content.get('plan_text')
            l2_plan_block = dict(
                kind=l2_kind,
                schema_version=l2_schema_version,
                plan_digest=digest(l2_content),
                goal_ref=None,
                contract_ref=None,
                plan_text=_clip_text(text if isinstance(text, str) else '', resolved['max_text_chars']),
                step_count=0,
                proposal_count=0,
            )
        elif isinstance(l2_kind, str):
            l2_plan_block = dict(
                kind=l2_kind,
                schema_version=l2_schema_version,
                plan_digest=digest(l2_content),
                goal_ref=None,
                contract_ref=None,
                plan=copy.deepcopy(l2_content),
                step_count=int(l2_content.get('step_count') or 0),
                proposal_count=int(l2_content.get('proposal_count') or 0),
            )
    if l2_plan_block is None:
        l2_plan_block = dict(
            kind=None, schema_version=None, plan_digest=None, goal_ref=None,
            contract_ref=None, step_count=0, proposal_count=0,
        )

    if require_fidelity is None:
        require_fidelity = bool(selected_primitives or pending_behaviors)

    source_text = source if isinstance(source, str) else task.get('source')
    source_text = source_text if isinstance(source_text, str) else ''
    region = copy.deepcopy(region or task.get('region') or {})
    base_hash = base_hash if isinstance(base_hash, str) else task.get('base_hash')
    path = path if isinstance(path, str) else task.get('path')
    line_count = len(source_text.splitlines())
    source_digest = digest(source_text) if source_text else None

    if repo_files is None and path and source_text:
        repo_files = {path: source_text}
    files = []
    if isinstance(repo_files, dict):
        for file_path in sorted(repo_files)[:resolved['max_array_items']]:
            file_text = repo_files[file_path]
            if not isinstance(file_text, str):
                continue
            files.append(dict(
                path=str(file_path),
                digest=digest(file_text),
                line_count=len(file_text.splitlines()),
            ))

    verification_mapping = []
    non_droppable = []
    seen_obligations = set()
    duplicate_obligations = 0

    def add_obligation(obligation_id, source, text):
        nonlocal duplicate_obligations
        value = _obligation_text(text)
        if not value:
            return
        key = _obligation_key(value)
        if key in seen_obligations:
            duplicate_obligations += 1
            return
        seen_obligations.add(key)
        verification_mapping.append(dict(
            id=obligation_id, source=source,
            obligation=_clip_text(value, resolved['max_text_chars']),
            mapped_to='independent_fixture_verification',
        ))
        non_droppable.append(f'{obligation_id}: {_clip_text(value, 512)}')

    if isinstance(l1_content, dict):
        contract = l1_content.get('contract') if isinstance(l1_content.get('contract'), dict) else {}
        for field in ('requires', 'ensures', 'effects'):
            items = contract.get(field) if isinstance(contract.get(field), list) else []
            for index, item in enumerate(items):
                add_obligation(f'L1.contract.{field}[{index}]', 'L1.contract', item)
        goal = l1_content.get('goal') if isinstance(l1_content.get('goal'), dict) else {}
        for index, item in enumerate(goal.get('obligations') or []):
            add_obligation(f'L1.goal.obligations[{index}]', 'L1.goal', item)
    for index, text_item in enumerate(constraints):
        add_obligation(f'task.constraints[{index}]', 'task.constraints', text_item)
    for step in pending_behaviors:
        for index, text_item in enumerate(step.get('verification_obligations') or []):
            add_obligation(
                f'plan.{step["id"]}.verification_obligations[{index}]',
                'l2_behavior_plan', text_item)
        proposal = step.get('proposal') if isinstance(step.get('proposal'), dict) else {}
        for index, item in enumerate(proposal.get('ensures') or []):
            add_obligation(
                f'plan.{step["id"]}.proposal.ensures[{index}]',
                'l2_behavior_plan.proposal', item)

    handoff = dict(
        schema=HANDOFF_SCHEMA,
        node_id=node_id,
        require_fidelity=bool(require_fidelity),
        l1=l1_block,
        l2_plan=l2_plan_block,
        selected_primitives=selected_primitives[:resolved['max_array_items']],
        pending_behaviors=pending_behaviors[:resolved['max_array_items']],
        accountability=accountability[:resolved['max_array_items']],
        edit_boundary=dict(
            path=path,
            region=region,
            base_hash=base_hash,
            source_context=_source_context(source_text, resolved['max_text_chars']),
            source_digest=source_digest,
            line_count=line_count,
        ),
        real_context=dict(
            path=path,
            base_hash=base_hash,
            source_digest=source_digest,
            files=files,
        ),
        verification_mapping=verification_mapping[:resolved['max_array_items']],
        non_droppable_constraints=non_droppable[:resolved['max_array_items']],
        deduplication=dict(
            duplicate_constraints_removed=constraint_duplicates,
            duplicate_obligations_removed=duplicate_obligations,
            plan_compacted=bool(l2_kind == 'l2_behavior_plan'),
            proposal_descriptions_compacted=bool(l2_kind == 'l2_behavior_plan'),
        ),
        contract_policy=dict(
            contract_change_requires_upward=True,
            silent_change_allowed=False,
            binding_authorized=False,
            executable=False,
            training_eligible=False,
        ),
        binding_authorized=False,
        executable=False,
        training_eligible=False,
    )
    handoff['handoff_digest'] = digest(handoff)
    public(handoff)
    return handoff


def l3_plan_handoff_schema(limits=None):
    """Closed JSON Schema for the optional L3 projection ``plan_handoff`` object."""
    resolved = _limits(limits)
    n = resolved['max_array_items']
    text = _text(resolved)
    hash_text = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    revision = {'oneOf': [
        {'type': 'integer', 'minimum': 0},
        {'type': 'string', 'minLength': 1, 'maxLength': 64},
    ]}
    primitive = _obj({
        'id': text,
        'primitive_id': text,
        'revision': revision,
        'projected_revision': _nullable(revision),
        'variant': _any_object(resolved),
        'state': _any_object(resolved),
        'inputs': _arr(text, n),
        'output': _nullable_text(resolved),
        'depends_on': _arr(text, n),
        'contract': _any_object(resolved),
        'contract_digest': _nullable({'type': 'string', 'pattern': '^[a-f0-9]{64}$'}),
        'contract_source': text,
        'candidate_class': _nullable_text(resolved),
        'permission': _any_object(resolved),
        'implementation': _nullable_text(resolved),
        'reference_only': {'type': 'boolean'},
        'plan_reference_allowed': {'type': 'boolean'},
        'compatibility': {'type': ['object', 'null'], 'additionalProperties': True},
        'binding_authorized': {'const': False},
        'executable': {'const': False},
        'revalidation_required': {'const': True},
    }, ['id', 'primitive_id', 'revision', 'contract', 'binding_authorized', 'executable'])
    pending = _obj({
        'id': text,
        'kind': {'const': 'implementation_obligation'},
        'proposal_ref': text,
        'proposal_name': _nullable_text(resolved),
        'proposal_digest': _nullable({'type': 'string', 'pattern': '^[a-f0-9]{64}$'}),
        'proposal': {'type': ['object', 'null'], 'additionalProperties': True},
        'inputs': _arr(text, n),
        'output': _nullable_text(resolved),
        'constraints': _arr(text, n),
        'allowed_effects': _arr(text, n),
        'verification_obligations': _arr(text, n),
        'state': _any_object(resolved),
        'variant': _any_object(resolved),
        'depends_on': _arr(text, n),
        'control': _any_object(resolved),
        'status': {'const': 'PENDING_L3_LOCAL_IMPLEMENTATION'},
        'binding_authorized': {'const': False},
        'formal_verification': {'const': False},
    }, ['id', 'kind', 'proposal_ref', 'constraints', 'verification_obligations',
        'status', 'binding_authorized', 'formal_verification'])
    return _obj({
        'schema': {'const': HANDOFF_SCHEMA},
        'handoff_digest': hash_text,
        'node_id': text,
        'require_fidelity': {'type': 'boolean'},
        'l1': {'type': ['object', 'null'], 'additionalProperties': True,
               'maxProperties': resolved['max_properties']},
        'l2_plan': _obj({
            'kind': _nullable_text(resolved),
            'schema_version': _nullable_text(resolved),
            'plan_digest': _nullable({'type': 'string', 'pattern': '^[a-f0-9]{64}$'}),
            'goal_ref': _nullable_text(resolved),
            'contract_ref': _nullable_text(resolved),
            'plan': {'type': 'object', 'additionalProperties': True,
                     'maxProperties': resolved['max_properties']},
            'plan_text': text,
            'step_count': {'type': 'integer', 'minimum': 0},
            'proposal_count': {'type': 'integer', 'minimum': 0},
        }, ['kind', 'step_count', 'proposal_count']),
        'selected_primitives': _arr(primitive, n),
        'pending_behaviors': _arr(pending, n),
        'accountability': _arr(_obj({
            'id': text,
            'kind': {'enum': ['primitive_ref', 'implementation_obligation']},
            'primitive_id': _nullable_text(resolved),
        }, ['id', 'kind']), n),
        'edit_boundary': _obj({
            'path': _nullable_text(resolved),
            'region': _any_object(resolved),
            'base_hash': _nullable({'type': 'string', 'pattern': '^[a-f0-9]{64}$'}),
            'source_context': text,
            'source_digest': _nullable({'type': 'string', 'pattern': '^[a-f0-9]{64}$'}),
            'line_count': {'type': 'integer', 'minimum': 0},
        }, ['path', 'region', 'base_hash', 'source_context']),
        'real_context': _obj({
            'path': _nullable_text(resolved),
            'base_hash': _nullable({'type': 'string', 'pattern': '^[a-f0-9]{64}$'}),
            'source_digest': _nullable({'type': 'string', 'pattern': '^[a-f0-9]{64}$'}),
            'files': _arr(_obj({
                'path': text,
                'digest': hash_text,
                'line_count': {'type': 'integer', 'minimum': 0},
            }, ['path', 'digest', 'line_count']), n),
        }, ['path', 'files']),
        'verification_mapping': _arr(_obj({
            'id': text,
            'source': text,
            'obligation': text,
            'mapped_to': text,
        }, ['id', 'source', 'obligation', 'mapped_to']), n),
        'non_droppable_constraints': _arr(text, n),
        'deduplication': _obj({
            'duplicate_constraints_removed': {'type': 'integer', 'minimum': 0},
            'duplicate_obligations_removed': {'type': 'integer', 'minimum': 0},
            'plan_compacted': {'type': 'boolean'},
            'proposal_descriptions_compacted': {'type': 'boolean'},
        }, ['duplicate_constraints_removed', 'duplicate_obligations_removed',
            'plan_compacted', 'proposal_descriptions_compacted']),
        'contract_policy': _obj({
            'contract_change_requires_upward': {'const': True},
            'silent_change_allowed': {'const': False},
            'binding_authorized': {'const': False},
            'executable': {'const': False},
            'training_eligible': {'const': False},
        }, ['contract_change_requires_upward', 'silent_change_allowed',
            'binding_authorized', 'executable', 'training_eligible']),
        'binding_authorized': {'const': False},
        'executable': {'const': False},
        'training_eligible': {'const': False},
    }, ['schema', 'handoff_digest', 'node_id', 'require_fidelity', 'l1', 'l2_plan',
        'selected_primitives', 'pending_behaviors', 'accountability',
        'edit_boundary', 'real_context', 'verification_mapping',
        'non_droppable_constraints', 'contract_policy', 'binding_authorized',
        'executable', 'training_eligible'])


def _fidelity_item(limits, *, require_difference=False):
    properties = {
        'id': _text(limits, min_length=1, max_chars=512),
        'kind': {'enum': ['primitive', 'behavior', 'step', 'natural_language']},
        'reason': _text(limits, min_length=1, max_chars=2000),
    }
    required = ['id', 'reason']
    if require_difference:
        properties['difference'] = _text(limits, min_length=0, max_chars=2000)
    return _obj(properties, required)


def plan_fidelity_schema(limits=None):
    """Closed JSON Schema for the optional/required L3 ``plan_fidelity`` record."""
    resolved = _limits(limits)
    n = resolved['max_array_items']
    return _obj({
        'adopted': _arr(_fidelity_item(resolved), n),
        'adapted': _arr(_fidelity_item(resolved, require_difference=False), n),
        'not_adopted': _arr(_fidelity_item(resolved), n),
        'deviations': _arr(_obj({
            'kind': {'enum': list(DEVIATION_KINDS)},
            'description': _text(resolved, min_length=1, max_chars=2000),
            'requires_upward': {'type': 'boolean'},
        }, ['kind', 'description']), n),
        'contract_change': {'type': 'boolean'},
        'contract_change_reason': _text(resolved, min_length=0, max_chars=2000),
    }, ['adopted', 'adapted', 'not_adopted', 'contract_change'])


def _jsonschema_errors(document, value):
    validator = Draft202012Validator(document)
    return sorted(validator.iter_errors(value), key=lambda error: (str(error.path), error.message))


def _validation_lines(value):
    value = copy.deepcopy(value)
    value.pop('_audit', None)
    return [value]


def _accountability_index(handoff):
    rows = []
    if not isinstance(handoff, dict):
        return rows
    for row in handoff.get('accountability') or []:
        if isinstance(row, dict) and isinstance(row.get('id'), str):
            rows.append(row)
    if not rows:
        for row in handoff.get('selected_primitives') or []:
            if isinstance(row, dict) and isinstance(row.get('id'), str):
                rows.append(dict(id=row['id'], kind='primitive_ref',
                                 primitive_id=row.get('primitive_id')))
        for row in handoff.get('pending_behaviors') or []:
            if isinstance(row, dict) and isinstance(row.get('id'), str):
                rows.append(dict(id=row['id'], kind='implementation_obligation',
                                 primitive_id=None))
    return rows


def _collect_declared(value):
    adopted = [row for row in (value.get('adopted') or []) if isinstance(row, dict)]
    adapted = [row for row in (value.get('adapted') or []) if isinstance(row, dict)]
    not_adopted = [row for row in (value.get('not_adopted') or []) if isinstance(row, dict)]
    deviations = [row for row in (value.get('deviations') or []) if isinstance(row, dict)]
    return adopted, adapted, not_adopted, deviations


def _ids_for_match(row):
    ids = set()
    for key in ('id', 'primitive_id'):
        if isinstance(row.get(key), str) and row[key]:
            ids.add(row[key])
    return ids


def validate_plan_fidelity(value, *, handoff=None, limits=None, enforce=True):
    """Validate and audit one L3 ``plan_fidelity`` object.

    When ``enforce`` is true (used by role-output validation), a contract
    change, an explicit ``error_ignoring`` deviation, missing accountability,
    or a missing reason for a dropped/adapted item raises ``PlanFidelityError``.
    When ``enforce`` is false, returns the audit classification for recording.
    """
    resolved = _limits(limits)
    if value is None:
        if enforce and isinstance(handoff, dict) and handoff.get('require_fidelity'):
            raise PlanFidelityError('plan_fidelity is required by plan_handoff',
                                    code='PLAN_FIDELITY_REQUIRED')
        return dict(
            valid=not (isinstance(handoff, dict) and handoff.get('require_fidelity')),
            present=False,
            violations=[], adopted=[], adapted=[], not_adopted=[],
            deviation_classification={
                DEVIATION_IMPLEMENTATION_ADAPTATION: [],
                DEVIATION_PLAN_CORRECTION: [],
                DEVIATION_ERROR_IGNORING: [],
            },
            requires_upward=False, contract_change=False,
        )
    if not isinstance(value, dict):
        raise PlanFidelityError('plan_fidelity must be an object', code='PLAN_FIDELITY_SHAPE')
    document = plan_fidelity_schema(resolved)
    errors = _jsonschema_errors(document, value)
    if errors:
        first = errors[0]
        if enforce:
            raise PlanFidelityError(
                f'{PLAN_FIDELITY_SCHEMA}: {first.json_path}: {first.message}',
                code='PLAN_FIDELITY_SCHEMA', field=first.json_path,
            )
    adopted, adapted, not_adopted, deviations = _collect_declared(value)
    violations = []
    deviation_map = {
        DEVIATION_IMPLEMENTATION_ADAPTATION: [],
        DEVIATION_PLAN_CORRECTION: [],
        DEVIATION_ERROR_IGNORING: [],
    }
    for row in adapted:
        reason = str(row.get('reason') or '').strip()
        deviation_map[DEVIATION_IMPLEMENTATION_ADAPTATION].append(dict(
            id=row.get('id'), kind=row.get('kind'), reason=reason,
            difference=row.get('difference'),
            source='declared_adapted',
        ))
        if not reason:
            violations.append(dict(code='ADAPTED_REASON_MISSING', id=row.get('id')))
    for row in not_adopted:
        reason = str(row.get('reason') or '').strip()
        if not reason:
            violations.append(dict(code='NOT_ADOPTED_REASON_MISSING', id=row.get('id')))
            deviation_map[DEVIATION_ERROR_IGNORING].append(dict(
                id=row.get('id'), reason='missing reason for not_adopted',
                source='runtime_inferred_missing_reason',
            ))
    for row in deviations:
        kind = row.get('kind')
        if kind in deviation_map:
            deviation_map[kind].append(dict(
                description=row.get('description'), requires_upward=bool(row.get('requires_upward')),
                source='declared_deviation',
            ))
        else:
            violations.append(dict(code='DEVIATION_KIND_INVALID', kind=kind))
    contract_change = value.get('contract_change') is True
    requires_upward = contract_change
    if contract_change:
        if not str(value.get('contract_change_reason') or '').strip():
            violations.append(dict(code='CONTRACT_CHANGE_REASON_MISSING'))
        deviation_map[DEVIATION_PLAN_CORRECTION].append(dict(
            description=value.get('contract_change_reason') or 'contract change requested',
            requires_upward=True, source='contract_change',
        ))
        violations.append(dict(code='CONTRACT_CHANGE_REQUIRES_UPWARD'))
    if any(row.get('kind') == DEVIATION_ERROR_IGNORING for row in deviations):
        violations.append(dict(code='ERROR_IGNORING_DEVIATION'))

    handoff = handoff if isinstance(handoff, dict) else {}
    require_fidelity = bool(handoff.get('require_fidelity'))
    accountability = _accountability_index(handoff)
    if require_fidelity and accountability:
        covered = set()
        for row in adopted + adapted + not_adopted:
            covered |= _ids_for_match(row)
        missing = []
        for row in accountability:
            expected = {row['id']}
            if row.get('primitive_id'):
                expected.add(row['primitive_id'])
            if not (expected & covered):
                missing.append(row['id'])
        if missing:
            violations.append(dict(code='PLAN_ACCOUNTABILITY_MISSING', missing=missing))
            for missing_id in missing:
                deviation_map[DEVIATION_ERROR_IGNORING].append(dict(
                    id=missing_id, reason='plan item was not accounted for by L3',
                    source='runtime_inferred_unaccounted',
                ))
    # A plan correction with requires_upward must not be silently applied.
    for row in deviations:
        if row.get('kind') == DEVIATION_PLAN_CORRECTION and row.get('requires_upward') is True:
            requires_upward = True
            violations.append(dict(code='PLAN_CORRECTION_REQUIRES_UPWARD'))

    if enforce:
        fatal = [
            row for row in violations
            if row.get('code') in {
                'CONTRACT_CHANGE_REQUIRES_UPWARD', 'CONTRACT_CHANGE_REASON_MISSING',
                'ERROR_IGNORING_DEVIATION', 'PLAN_ACCOUNTABILITY_MISSING',
                'PLAN_CORRECTION_REQUIRES_UPWARD', 'NOT_ADOPTED_REASON_MISSING',
                'ADAPTED_REASON_MISSING',
            }
        ]
        if fatal:
            first = fatal[0]
            raise PlanFidelityError(
                'plan fidelity violation: ' + str(first.get('code')),
                code=first.get('code'), details=fatal,
            )
    return dict(
        valid=not violations,
        present=True,
        violations=violations,
        adopted=copy.deepcopy(adopted),
        adapted=copy.deepcopy(adapted),
        not_adopted=copy.deepcopy(not_adopted),
        deviation_classification=deviation_map,
        requires_upward=requires_upward,
        contract_change=contract_change,
        accountability_count=len(accountability),
    )


def _declared_consumption_status(fidelity):
    statuses = {}
    if not isinstance(fidelity, Mapping):
        return statuses
    for field in ('not_adopted', 'adapted', 'adopted'):
        for row in fidelity.get(field) or []:
            if not isinstance(row, Mapping):
                continue
            for key in ('id', 'primitive_id'):
                value = row.get(key)
                if isinstance(value, str) and value:
                    statuses[value] = field
    return statuses


def _code_call_evidence(code, names):
    names = {name for name in names if isinstance(name, str) and name}
    if not isinstance(code, str) or not code.strip() or not names:
        return set(), set(), 'none'
    try:
        tree = ast.parse(textwrap.dedent(code).strip())
    except SyntaxError:
        calls = set(re.findall(r'\b([A-Za-z_][A-Za-z0-9_]*)\s*\(', code))
        defs = set(re.findall(r'\bdef\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(', code))
        return calls, defs, 'regex'
    calls, defs = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            function = node.func
            if isinstance(function, ast.Name):
                calls.add(function.id)
            elif isinstance(function, ast.Attribute):
                calls.add(function.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.add(node.name)
    return calls, defs, 'ast'


def _candidate_call_names(row):
    names = set()
    implementation = row.get('implementation')
    if isinstance(implementation, str) and implementation:
        names.add(implementation)
        names.add(implementation.rsplit('.', 1)[-1])
    primitive_id = row.get('primitive_id')
    if isinstance(primitive_id, str) and primitive_id:
        names.add(primitive_id.rsplit('.', 1)[-1])
        names.add(primitive_id.replace('.', '_'))
    return {name for name in names if name}


def audit_l3_reuse_evidence(handoff, l3_content, *, verification=None):
    """Deterministically audit call/edit evidence without trusting self-report.

    L3 self-reported ``adopted`` is recorded as declared intent.  A static call
    site may be identified deterministically, but primitive binding/execution
    is never claimed; unconfirmed reuse is marked ``unknown``.
    """
    if not isinstance(handoff, dict) or handoff.get('schema') != HANDOFF_SCHEMA:
        raise ValueError('requires an l3_plan_handoff_v1 object')
    if not isinstance(l3_content, dict):
        raise ValueError('requires L3 output content')
    is_gap = l3_content.get('kind') == 'l3_need_context'
    fidelity = None if is_gap else l3_content.get('plan_fidelity')
    declared = _declared_consumption_status(fidelity)
    replacement = l3_content.get('replacement') if isinstance(l3_content.get('replacement'), str) else ''
    original = l3_content.get('original') if isinstance(l3_content.get('original'), str) else ''
    mode = l3_content.get('mode')
    if mode == 'patch':
        code_changed = replacement != original
    elif mode == 'fim':
        code_changed = bool(replacement)
    else:
        code_changed = False
    code_change = dict(
        mode=mode,
        changed=bool(code_changed),
        path=l3_content.get('path'),
        start_line=l3_content.get('start_line'),
        end_line=l3_content.get('end_line'),
        original_digest=(digest(original) if original else None),
        replacement_digest=digest(replacement) if isinstance(replacement, str) else None,
    )
    rows = []
    for selected in handoff.get('selected_primitives') or []:
        if not isinstance(selected, Mapping):
            continue
        names = _candidate_call_names(selected)
        calls, defs, parse_mode = _code_call_evidence(replacement, names)
        matched_calls = sorted(names & calls)
        local_defs = sorted(names & defs)
        declared_status = (declared.get(selected.get('primitive_id'))
                           or declared.get(selected.get('id')))
        if is_gap:
            reuse_status = 'not_applicable_gap'
        elif matched_calls and not local_defs:
            reuse_status = 'static_call_evidence'
        elif local_defs:
            reuse_status = 'local_implementation_shadow'
        elif declared_status == 'adopted':
            reuse_status = 'unknown'
        elif declared_status == 'adapted':
            reuse_status = 'local_adaptation'
        elif declared_status == 'not_adopted':
            reuse_status = 'not_adopted'
        else:
            reuse_status = 'unknown'
        rows.append(dict(
            id=selected.get('id'),
            kind='primitive_ref',
            primitive_id=selected.get('primitive_id'),
            implementation=selected.get('implementation'),
            declared_status=declared_status,
            self_reported_adopted=declared_status == 'adopted',
            reuse_status=reuse_status,
            code_call_evidence=bool(matched_calls and not local_defs),
            matched_calls=matched_calls,
            local_definitions=local_defs,
            parse_mode=parse_mode,
            code_changed=bool(code_changed),
            reuse_verified=False,
            execution_verified=False,
            binding_authorized=False,
            executable=False,
        ))
    for pending in handoff.get('pending_behaviors') or []:
        if not isinstance(pending, Mapping):
            continue
        declared_status = (declared.get(pending.get('id'))
                           or declared.get(pending.get('proposal_name'))
                           or declared.get(pending.get('proposal_ref')))
        if is_gap:
            reuse_status = 'not_applicable_gap'
        elif declared_status == 'not_adopted':
            reuse_status = 'not_adopted'
        elif replacement.strip():
            reuse_status = 'local_implementation'
        else:
            reuse_status = 'unknown'
        rows.append(dict(
            id=pending.get('id'),
            kind='implementation_obligation',
            proposal_name=pending.get('proposal_name'),
            declared_status=declared_status,
            self_reported_adopted=declared_status == 'adopted',
            reuse_status=reuse_status,
            code_changed=bool(code_changed),
            reuse_verified=False,
            execution_verified=False,
            binding_authorized=False,
            executable=False,
        ))
    status_counts = Counter(row['reuse_status'] for row in rows)
    verification_status = verification.get('status') if isinstance(verification, Mapping) else None
    cases = ((verification.get('test_result') or {}).get('cases')
             if isinstance(verification, Mapping) else None)
    if isinstance(cases, list):
        cases_total = len(cases)
        cases_passed = sum(1 for row in cases
                           if isinstance(row, Mapping) and row.get('status') == 'PASS')
    else:
        cases_total = verification.get('total_count') if isinstance(verification, Mapping) else None
        cases_passed = verification.get('passed_count') if isinstance(verification, Mapping) else None
    summary = dict(
        selected_primitives_total=sum(1 for row in rows if row['kind'] == 'primitive_ref'),
        pending_behaviors_total=sum(1 for row in rows if row['kind'] == 'implementation_obligation'),
        declared_adopted=sum(1 for row in rows if row['self_reported_adopted']),
        static_call_evidence=status_counts.get('static_call_evidence', 0),
        local_implementation=(status_counts.get('local_implementation', 0)
                              + status_counts.get('local_adaptation', 0)),
        unknown=status_counts.get('unknown', 0),
        verified_reuse=0,
        execution_verified=0,
        status_counts=dict(sorted(status_counts.items())),
        whole_task_verification_is_independent=False,
        training_eligible=False,
    )
    return dict(
        code_change=code_change,
        rows=rows,
        summary=summary,
        behavior_contract=dict(
            verification_status=verification_status,
            cases_passed=cases_passed,
            cases_total=cases_total,
            independent_behavior_evidence=False,
            note='task-level hidden verification; not per-primitive execution evidence',
        ),
        state_evidence='plan_declared_only_not_execution_verified',
        binding_authorized=False,
        executable=False,
        training_eligible=False,
    )


def audit_l3_plan_fidelity(handoff, l3_content, *, verification=None,
                           trajectory_id=None, invocation_id=None):
    """Classify L3 plan consumption, deviations and evidence-backed reuse."""
    if not isinstance(handoff, dict) or handoff.get('schema') != HANDOFF_SCHEMA:
        raise ValueError('requires an l3_plan_handoff_v1 object')
    if not isinstance(l3_content, dict):
        raise ValueError('requires L3 output content')
    is_gap = l3_content.get('kind') == 'l3_need_context'
    fidelity = None if is_gap else l3_content.get('plan_fidelity')
    audit = validate_plan_fidelity(fidelity, handoff=handoff, enforce=False)
    verification_status = verification.get('status') if isinstance(verification, dict) else None
    error_code = verification.get('error_code') if isinstance(verification, dict) else None
    requires_upward = bool(audit.get('requires_upward')) or bool(audit.get('contract_change'))
    fidelity_required = bool(handoff.get('require_fidelity'))
    plan_fidelity_observed = bool(audit.get('present'))
    error_ignoring = bool(audit['deviation_classification'][DEVIATION_ERROR_IGNORING])
    if is_gap:
        faithful = False
    elif requires_upward or error_ignoring or not audit.get('valid'):
        faithful = False
    elif plan_fidelity_observed:
        faithful = True
    elif fidelity_required:
        faithful = False
    else:
        # No self-report was required.  Do not call plan adherence verified;
        # task-level correctness is judged by the shared hidden verification.
        faithful = None
    if is_gap:
        classification = 'upward_gap'
        reason = 'L3 returned l3_need_context instead of an executable edit'
    elif requires_upward:
        classification = 'contract_change_requires_upward'
        reason = 'L3 requested a contract change; it must travel upward'
    elif error_ignoring:
        classification = 'error_ignoring'
        reason = 'L3 ignored or failed to account for part of the plan'
    elif not plan_fidelity_observed:
        classification = 'not_observed'
        reason = ('plan_fidelity was optional and not supplied; '
                  'task-level verification is evaluated independently')
    elif audit.get('deviation_classification', {}).get(DEVIATION_PLAN_CORRECTION):
        classification = 'plan_correction_recorded'
        reason = 'L3 recorded a bounded plan correction without changing the contract'
    elif audit.get('deviation_classification', {}).get(DEVIATION_IMPLEMENTATION_ADAPTATION):
        classification = 'implementation_adaptation'
        reason = 'L3 adapted the implementation within the contract'
    else:
        classification = 'faithful_adoption'
        reason = 'L3 accounted for the plan with no plan-changing deviation'
    interface_verified = bool(
        not is_gap and not requires_upward and not error_ignoring
        and verification_status != 'SCHEMA_ERROR'
    )
    reuse_evidence = audit_l3_reuse_evidence(
        handoff, l3_content, verification=verification)
    consumption = dict(
        version='l3-plan-handoff-v1',
        kind=CONSUMPTION_KIND,
        schema=CONSUMPTION_SCHEMA,
        trajectory_id=trajectory_id,
        invocation_id=invocation_id,
        node_id=handoff.get('node_id'),
        handoff_digest=handoff.get('handoff_digest'),
        plan_digest=((handoff.get('l2_plan') or {}).get('plan_digest')
                     if isinstance(handoff.get('l2_plan'), dict) else None),
        l3_arrived=True,
        l3_output_kind=l3_content.get('kind'),
        l3_message_digest=digest(l3_content),
        plan_fidelity_present=plan_fidelity_observed,
        plan_fidelity_observed=plan_fidelity_observed,
        fidelity_required=fidelity_required,
        adopted=copy.deepcopy(audit.get('adopted') or []),
        adapted=copy.deepcopy(audit.get('adapted') or []),
        not_adopted=copy.deepcopy(audit.get('not_adopted') or []),
        deviation_classification=copy.deepcopy(audit.get('deviation_classification') or {}),
        deviations=copy.deepcopy((fidelity or {}).get('deviations') or []),
        contract_change=bool(audit.get('contract_change')),
        requires_upward=requires_upward,
        consumption_classification=classification,
        reason=reason,
        faithful=faithful,
        plan_consumption_verified=bool(plan_fidelity_observed and faithful is True),
        interface_verified=interface_verified,
        reuse_evidence=reuse_evidence,
        reuse_summary=copy.deepcopy(reuse_evidence['summary']),
        verification_status=verification_status,
        verification_error_code=error_code,
        support=dict(
            binding_authorized=False,
            installed=False,
            formal_pass=False,
            execution_verified=False,
            reuse_verified=False,
            training_eligible=False,
        ),
        binding_authorized=False,
        installed=False,
        formal_pass=False,
        training_eligible=False,
    )
    public(consumption)
    return consumption


def plan_handoff_report(handoff, consumption=None):
    """Truthful interface status: never verified without an L3 arrival record."""
    if not isinstance(handoff, dict) or handoff.get('schema') != HANDOFF_SCHEMA:
        return dict(
            l3_arrived=False, interface_verified=False,
            reason='NO_VALID_HANDOFF', training_eligible=False,
        )
    if not isinstance(consumption, dict) or not consumption.get('l3_arrived'):
        return dict(
            handoff_digest=handoff.get('handoff_digest'),
            l3_arrived=False,
            interface_verified=False,
            reason='NO_L3_ARRIVAL_RECORD',
            training_eligible=False,
        )
    return dict(
        handoff_digest=handoff.get('handoff_digest'),
        l3_arrived=True,
        interface_verified=bool(consumption.get('interface_verified')),
        faithful=consumption.get('faithful'),
        plan_fidelity_observed=bool(consumption.get('plan_fidelity_observed')),
        plan_consumption_verified=bool(consumption.get('plan_consumption_verified')),
        requires_upward=bool(consumption.get('requires_upward')),
        consumption_classification=consumption.get('consumption_classification'),
        reuse_summary=copy.deepcopy(consumption.get('reuse_summary')),
        reason=consumption.get('reason'),
        training_eligible=False,
    )


__all__ = [
    'HANDOFF_SCHEMA', 'CONSUMPTION_SCHEMA', 'PLAN_FIDELITY_SCHEMA',
    'CONSUMPTION_KIND', 'ARRIVAL_KIND',
    'DEVIATION_IMPLEMENTATION_ADAPTATION', 'DEVIATION_PLAN_CORRECTION',
    'DEVIATION_ERROR_IGNORING', 'DEVIATION_KINDS',
    'PlanFidelityError', 'build_l3_plan_handoff', 'l3_plan_handoff_schema',
    'plan_fidelity_schema', 'validate_plan_fidelity',
    'audit_l3_reuse_evidence', 'audit_l3_plan_fidelity', 'plan_handoff_report',
]
