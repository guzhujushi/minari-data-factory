"""Offline L2 sidecar audit. Imports are read-only: common.schema.digest,
profile_registry.Selection, layered_harness.role_definition/validate_role_output,
and lightweight.validate_links. No repository snapshot is constructed here.
"""
from dataclasses import dataclass
from collections.abc import Mapping
import re

from .common.schema import digest
from .profile_registry import Selection
from .layered_harness import role_definition
from . import lightweight as lw


class L2AuditError(ValueError):
    def __init__(self, code, field, basis):
        self.code, self.field, self.basis = code, field, basis
        super().__init__(f'{code}: {field}: {basis}')


def _deny(code, field, basis):
    raise L2AuditError(code, field, basis)


@dataclass(frozen=True)
class L2AuditRecord:
    role: str
    field: str
    decision: str
    code: str | None
    basis: str
    input_digest: str
    record_digest: str
    training_eligible: bool = False

    def to_dict(self):
        return dict(vars(self))


def _record(field, decision, code, basis, input_digest):
    payload = dict(role='L2', field=field, decision=decision, code=code,
                   basis=basis, input_digest=input_digest, training_eligible=False)
    return L2AuditRecord(**payload, record_digest=digest(payload))


def verify_audit_record(record):
    required = {'role', 'field', 'decision', 'code', 'basis', 'input_digest',
                'record_digest', 'training_eligible'}
    row = record.to_dict() if isinstance(record, L2AuditRecord) else record
    if not isinstance(row, Mapping) or set(row) != required or row.get('training_eligible') is not False:
        _deny('L2_RECORD_INVALID', 'record', 'required fields or training flag invalid')
    if row['role'] != 'L2' or digest({k: row[k] for k in required - {'record_digest'}}) != row['record_digest']:
        _deny('L2_RECORD_TAMPERED', 'record', 'canonical digest mismatch')
    return True


def _verified_snapshot(snapshot, selection):
    if snapshot is None:
        _deny('L2_SNAPSHOT_MISSING', 'snapshot', 'explicit verified snapshot required')
    if not isinstance(snapshot, Mapping) or snapshot.get('verified') is not True:
        _deny('L2_SNAPSHOT_UNVERIFIED', 'snapshot.verified', 'verified marker required')
    data = snapshot.get('data')
    if not isinstance(data, Mapping) or not isinstance(snapshot.get('digest'), str) or digest(data) != snapshot['digest']:
        _deny('L2_SNAPSHOT_DIGEST', 'snapshot.digest', 'snapshot content digest mismatch')
    if not isinstance(selection, Selection):
        _deny('L2_SELECTION_INVALID', 'selection', 'Registry Selection required')
    if data.get('language') != selection.language or data.get('profile_id') != selection.profile_id:
        _deny('L2_PROFILE_MISMATCH', 'snapshot.profile', 'snapshot differs from Selection language/profile')
    if data.get('selection_digest') != selection.selection_digest:
        _deny('L2_SELECTION_MISMATCH', 'snapshot.selection_digest', 'Selection binding differs')
    return data


def _type_table(data, selection):
    profiles = data.get('profiles')
    row = profiles.get(selection.profile_id) if isinstance(profiles, Mapping) else None
    if not isinstance(row, Mapping) or row.get('language') != selection.language:
        _deny('L2_TYPE_TABLE_MISSING', 'profiles', 'bound language profile type table missing')
    table = row.get('types')
    if not isinstance(table, Mapping) or not table:
        _deny('L2_TYPE_TABLE_MISSING', 'profiles.types', 'bound language profile type table missing')
    return table


def _type(ref, table, field):
    if not isinstance(ref, str) or ref not in table or not isinstance(table[ref], Mapping):
        _deny('L2_TYPE_UNKNOWN', field, 'type absent from bound language profile table')
    return table[ref]


def _role_guard():
    row = role_definition('L2')
    if (row.get('allowed_tools') != () or row.get('can_edit') is not False
            or row.get('can_execute') is not False):
        _deny('L2_ROLE_DEFINITION_RELAXED', 'ROLE_DEFINITIONS.L2',
              'allowed_tools must be empty; can_edit/can_execute must be false')


def _actions_guard(actions):
    if not isinstance(actions, (list, tuple)):
        _deny('L2_ACTION_INVALID', 'actions', 'explicit action list required')
    for index, action in enumerate(actions):
        if not isinstance(action, Mapping) or action.get('kind') not in {
                'bir_body', 'l2_primitive_bind', 'l2_primitive_plan',
                'l2_behavior_plan', 'l2_behavior_plan_v2', 'UNKNOWN', 'NEED_CONTEXT'}:
            _deny('L2_ACTION_UNAUTHORIZED', f'actions[{index}]', 'only L2 output kinds authorized')
        if any(key in action for key in ('edit', 'execute', 'command', 'bcs_update', 'tool', 'file_write')):
            _deny('L2_ACTION_UNAUTHORIZED', f'actions[{index}]', 'edit/execute/BCS/tool action forbidden')


def _direction_guard(plan, annotations, data, table, emit):
    signatures = data.get('step_signatures')
    if not isinstance(signatures, Mapping) or not isinstance(annotations, Mapping):
        _deny('L2_DIRECTION_MISSING', 'step_signatures', 'verified signatures and annotations required')
    for index, step in enumerate(plan.get('steps', [])):
        if not isinstance(step, Mapping):
            _deny('L2_STEP_INVALID', f'steps[{index}]', 'step must be mapping')
        out = step.get('out')
        signature = signatures.get(out)
        mark = annotations.get(out)
        if not isinstance(signature, Mapping) or not isinstance(mark, Mapping):
            _deny('L2_DIRECTION_MISSING', f'steps[{index}]', 'step signature/annotation missing')
        sources = step.get('in')
        expected = signature.get('inputs')
        marked = mark.get('inputs')
        if not isinstance(sources, list) or not isinstance(expected, list) or not isinstance(marked, list) or len(sources) != len(expected) or len(marked) != len(expected):
            _deny('L2_DIRECTION_MISSING', f'steps[{index}].in', 'input positions and marks required')
        for pos, (source, spec, note) in enumerate(zip(sources, expected, marked)):
            field = f'steps[{index}].in[{pos}]'
            if not isinstance(spec, Mapping) or not isinstance(note, Mapping):
                _deny('L2_DIRECTION_INVALID', field, 'direction evidence must be mapping')
            if spec.get('source') != source or note.get('source') != source:
                _deny('L2_INPUT_SWAPPED', field, 'input source differs from bound position')
            if spec.get('direction') != 'input' or note.get('direction') != 'input':
                _deny('L2_DIRECTION_INVALID', field, 'parameter position requires input direction')
            expected_type = spec.get('type')
            _type(expected_type, table, field)
            _type(note.get('type'), table, field)
            if note['type'] != expected_type:
                _deny('L2_DIRECTION_TYPE', field, 'annotation differs from position type')
            emit(field, 'PASS', None, f'bound input position {pos}; type={expected_type}; Relations=UNKNOWN')
        output = signature.get('output')
        note = mark.get('output')
        field = f'steps[{index}].out'
        if not isinstance(output, Mapping) or not isinstance(note, Mapping):
            _deny('L2_DIRECTION_MISSING', field, 'output direction evidence missing')
        if output.get('source') != out or note.get('source') != out:
            _deny('L2_DIRECTION_INVALID', field, 'return must be step output, not read-only input')
        if output.get('direction') != 'output' or note.get('direction') != 'output':
            _deny('L2_DIRECTION_INVALID', field, 'return position requires output direction')
        expected_type = output.get('type')
        _type(expected_type, table, field)
        _type(note.get('type'), table, field)
        if note['type'] != expected_type:
            _deny('L2_DIRECTION_TYPE', field, 'output annotation differs from bound type')
        emit(field, 'PASS', None, f'bound output; type={expected_type}; Relations=UNKNOWN')


def _state_guard(plan, annotations, data, emit):
    states = data.get('states')
    if not isinstance(states, Mapping):
        _deny('L2_STATE_AUTH_MISSING', 'states', 'verified state authorization list required')
    for index, step in enumerate(plan.get('steps', [])):
        marks = annotations.get(step.get('out'), {})
        reads = marks.get('state_reads', []) if isinstance(marks, Mapping) else []
        if not isinstance(reads, list):
            _deny('L2_STATE_AUTH_MISSING', f'steps[{index}].state_reads', 'state reads must be listed')
        for source in step.get('in', []):
            if source in states and source not in reads:
                _deny('L2_STATE_AUTH_MISSING', f'steps[{index}].in', 'state input requires declared read')
        for state, mode in ([(x, 'read') for x in reads]
                            + ([(step['state'], 'write')] if 'state' in step else [])):
            field = f'steps[{index}].state.{mode}'
            row = states.get(state)
            if not isinstance(row, Mapping) or row.get('owner') not in ('L2', 'shared'):
                _deny('L2_STATE_UNAUTHORIZED', field, f'state {state!r} absent or private to other role')
            roles = row.get(mode + '_roles')
            if not isinstance(roles, (list, tuple)) or 'L2' not in roles:
                _deny('L2_STATE_PERMISSION', field, f'L2 {mode} permission missing for {state!r}')
            emit(field, 'PASS', None, f'verified state {state}; {mode}_roles includes L2')


def _reachable_guard(plan, bcs):
    steps = plan.get('steps', [])
    owners = {step.get('out'): step for step in steps}
    seen = set()
    def visit(out):
        if out in seen or out not in owners:
            return
        seen.add(out)
        step = owners[out]
        for ref in (step.get('in') or []) + (step.get('after') or []):
            visit(ref)
    visit(plan.get('return'))
    linked_effects = {effect for step in steps if step.get('out') in seen
                      for effect in step.get('effects', [])}
    if set(bcs.get('effects', [])) - linked_effects:
        _deny('L2_EFFECT_DROPPED', 'steps.effects', 'declared effect absent from linked Steps')
    if any(step.get('out') not in seen for step in steps):
        _deny('L2_STEP_UNLINKED', 'steps', 'step is not linked to returned output')


_OPERATOR_ACTION = re.compile(
    r'\b(?:edit|write|delete|modify)\s+(?:a\s+)?(?:file|source|bcs)\b|'
    r'\b(?:run|execute)\s+(?:a\s+)?(?:command|shell|test)\b|'
    r'\b(?:call|invoke)\s+(?:a\s+)?(?:tool|l0_tool)\b', re.I)


def _plan_action_guard(plan):
    for index, step in enumerate(plan.get('steps', [])):
        if isinstance(step, Mapping) and isinstance(step.get('do'), str) and _OPERATOR_ACTION.search(step['do']):
            _deny('L2_ACTION_UNAUTHORIZED', f'steps[{index}].do',
                  'L2 behavior text requests operator edit/execute/BCS/tool action')


def audit_l2(plan, *, snapshot, selection, annotations, actions, relations=None):
    """Return detached audit result; never certify Relations or training admission."""
    input_digest = digest(dict(plan=plan, snapshot=snapshot, selection=selection.to_dict()
                               if isinstance(selection, Selection) else None,
                               annotations=annotations, actions=actions))
    records = []
    def emit(field, decision, code, basis):
        records.append(_record(field, decision, code, basis, input_digest))
    try:
        data = _verified_snapshot(snapshot, selection)
        _role_guard()
        _actions_guard(actions)
        if not isinstance(plan, Mapping) or plan.get('kind') != lw.PLAN_KIND:
            _deny('L2_PLAN_INVALID', 'plan', 'compact L2 Plan required')
        if actions != [{'kind': lw.PLAN_KIND}]:
            _deny('L2_ACTION_UNAUTHORIZED', 'actions', 'action must match audited Plan')
        _plan_action_guard(plan)
        table = _type_table(data, selection)
        bcs = data.get('bcs')
        if not isinstance(bcs, Mapping):
            _deny('L2_BCS_MISSING', 'snapshot.bcs', 'verified BCS required')
        for name, ref in (bcs.get('inputs') or {}).items():
            _type(ref, table, f'bcs.inputs.{name}')
        _type(bcs.get('result'), table, 'bcs.result')
        for key in ('out_types', 'outputs', 'output_types'):
            rows = data.get(key)
            if isinstance(rows, Mapping):
                for name, ref in rows.items():
                    _type(ref, table, f'{key}.{name}')
        _direction_guard(plan, annotations, data, table, emit)
        _state_guard(plan, annotations, data, emit)
        _reachable_guard(plan, bcs)
        try:
            lw.validate_links(plan, data)
        except lw.LightweightError as error:
            _deny(error.code, getattr(error, 'field', 'plan') or 'plan', str(error))
        emit('plan', 'PASS', None, 'lightweight.validate_links; closed Step/link/coverage')
        # Relations is an external decision surface; no compatibility PASS is inferred here.
        compatibility = 'UNKNOWN' if relations is None else 'EXTERNAL_RELATIONS_UNVERIFIED'
        emit('compatibility', 'UNKNOWN', None, 'Relations decides compatibility separately')
        return dict(status='PASS', code=None, records=tuple(records),
                    compatibility=compatibility, training_eligible=False)
    except L2AuditError as error:
        emit(error.field, 'REJECTED', error.code, error.basis)
        return dict(status='REJECTED', code=error.code, records=tuple(records),
                    compatibility='UNKNOWN', training_eligible=False)
