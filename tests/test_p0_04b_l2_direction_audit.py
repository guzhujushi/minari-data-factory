"""Deterministic in-memory P0-04b checks; no teacher, network, or Store."""
import copy
import unittest
from unittest.mock import patch

from data_factory.common.schema import digest
from data_factory.profile_registry import Selection
from data_factory import lightweight as lw
from data_factory import layered_harness as layered
from data_factory.l2_direction_audit import audit_l2, verify_audit_record, L2AuditError


def fixture(language='java'):
    fields = dict(repo='repo', commit='commit', blob='a' * 64, build_target='build',
                  target_path='Main.java', profile_id='profile', revision=1,
                  profile_ref='pref', language=language, language_version='1',
                  toolchain_version='1', dependency_digest='b' * 64,
                  build_digest='c' * 64, rules_digest='d' * 64,
                  capabilities=('types',), scope_ref='scope', build_ref='buildref',
                  evidence_refs=('e1',))
    selection = Selection(**fields, selection_digest=digest(fields))
    bcs = dict(goal='compute', inputs={'left': 'Number', 'right': 'Text'},
               result='Number', terms={'e': 'result returned', 'fx': 'state updated'},
               requires=[], ensures=['e'], effects=['fx'], facts={},
               scope='scope', profile='profile')
    types = {'Number': {'domain': language + ':number', 'description': 'number'},
             'Text': {'domain': language + ':text', 'description': 'text'}}
    data = dict(language=language, profile_id='profile',
                selection_digest=selection.selection_digest,
                profiles={'profile': {'language': language, 'types': types}},
                types=types, scope='scope', profile='profile', bcs=bcs,
                states={'shared': {'owner': 'shared', 'read_roles': ['L2'],
                                   'write_roles': ['L2']},
                        'readonly': {'owner': 'shared', 'read_roles': ['L2'],
                                     'write_roles': []},
                        'private': {'owner': 'L3', 'read_roles': ['L3'],
                                    'write_roles': ['L3']}},
                step_signatures={'result': {
                    'inputs': [{'source': 'left', 'direction': 'input', 'type': 'Number'},
                               {'source': 'right', 'direction': 'input', 'type': 'Text'}],
                    'output': {'source': 'result', 'direction': 'output', 'type': 'Number'}}})
    snapshot = {'verified': True, 'data': data, 'digest': digest(data)}
    annotations = {'result': copy.deepcopy(data['step_signatures']['result'])}
    plan = {'kind': lw.PLAN_KIND,
            'steps': [{'in': ['left', 'right'], 'do': 'compute value', 'out': 'result',
                       'checks': ['e'], 'effects': ['fx']}], 'return': 'result'}
    return selection, snapshot, annotations, plan


def run_case(selection, snapshot, annotations, plan, actions=None):
    return audit_l2(plan, snapshot=snapshot, selection=selection,
                    annotations=annotations,
                    actions=[{'kind': lw.PLAN_KIND}] if actions is None else actions)


def reseal(snapshot):
    snapshot['digest'] = digest(snapshot['data'])


class L2DirectionAuditTests(unittest.TestCase):
    def setUp(self):
        self.selection, self.snapshot, self.annotations, self.plan = fixture()

    def check_code(self, code, *, selection=None, snapshot=None, annotations=None,
                   plan=None, actions=None):
        result = run_case(selection if selection is not None else self.selection,
                          snapshot if snapshot is not None else self.snapshot,
                          annotations if annotations is not None else self.annotations,
                          plan if plan is not None else self.plan, actions)
        self.assertEqual(result['status'], 'REJECTED')
        self.assertEqual(result['code'], code)
        self.assertFalse(result['training_eligible'])
        self.assertTrue(verify_audit_record(result['records'][-1]))

    def test_valid_direction_and_relations_unknown(self):
        result = run_case(self.selection, self.snapshot, self.annotations, self.plan)
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(result['compatibility'], 'UNKNOWN')
        self.assertFalse(result['training_eligible'])
        self.assertTrue(all(verify_audit_record(row) for row in result['records']))
        self.assertTrue(any('bound input position 0' in row.basis for row in result['records']))
        self.assertFalse(any(row.field == 'compatibility' and row.decision == 'PASS'
                             for row in result['records']))

    def test_snapshot_required_and_bound(self):
        self.assertEqual(audit_l2(self.plan, snapshot=None, selection=self.selection,
                                  annotations=self.annotations,
                                  actions=[{'kind': lw.PLAN_KIND}])['code'], 'L2_SNAPSHOT_MISSING')
        broken = copy.deepcopy(self.snapshot)
        broken['verified'] = False
        self.check_code('L2_SNAPSHOT_UNVERIFIED', snapshot=broken)
        broken = copy.deepcopy(self.snapshot)
        broken['data']['language'] = 'python'
        self.check_code('L2_SNAPSHOT_DIGEST', snapshot=broken)
        reseal(broken)
        self.check_code('L2_PROFILE_MISMATCH', snapshot=broken)
        broken = copy.deepcopy(self.snapshot)
        broken['data']['selection_digest'] = 'wrong'
        reseal(broken)
        self.check_code('L2_SELECTION_MISMATCH', snapshot=broken)

    def test_language_type_table_never_falls_back_to_python(self):
        broken = copy.deepcopy(self.snapshot)
        del broken['data']['profiles']['profile']['types']
        reseal(broken)
        self.check_code('L2_TYPE_TABLE_MISSING', snapshot=broken)
        broken = copy.deepcopy(self.snapshot)
        broken['data']['bcs']['inputs']['left'] = 'int'
        reseal(broken)
        self.assertIsNone(lw.resolve_type_ref('int', broken['data']))
        self.check_code('L2_TYPE_UNKNOWN', snapshot=broken)

    def test_swapped_and_missing_directions(self):
        plan = copy.deepcopy(self.plan)
        plan['steps'][0]['in'] = ['right', 'left']
        self.check_code('L2_INPUT_SWAPPED', plan=plan)
        annotations = copy.deepcopy(self.annotations)
        annotations['result']['inputs'][0].pop('direction')
        self.check_code('L2_DIRECTION_INVALID', annotations=annotations)
        annotations = copy.deepcopy(self.annotations)
        annotations['result']['output']['source'] = 'left'
        self.check_code('L2_DIRECTION_INVALID', annotations=annotations)
        annotations = copy.deepcopy(self.annotations)
        annotations['result']['inputs'][0]['type'] = 'Text'
        self.check_code('L2_DIRECTION_TYPE', annotations=annotations)

    def test_state_read_write_and_private_state(self):
        plan = copy.deepcopy(self.plan)
        plan['steps'][0]['state'] = 'shared'
        self.assertEqual(run_case(self.selection, self.snapshot, self.annotations, plan)['status'], 'PASS')
        plan['steps'][0]['state'] = 'readonly'
        self.check_code('L2_STATE_PERMISSION', plan=plan)
        plan['steps'][0]['state'] = 'private'
        self.check_code('L2_STATE_UNAUTHORIZED', plan=plan)
        plan['steps'][0]['state'] = 'undeclared'
        self.check_code('L2_STATE_UNAUTHORIZED', plan=plan)
        annotations = copy.deepcopy(self.annotations)
        annotations['result']['state_reads'] = ['private']
        self.check_code('L2_STATE_UNAUTHORIZED', annotations=annotations)
        annotations['result']['state_reads'] = ['readonly']
        self.assertEqual(run_case(self.selection, self.snapshot, annotations, self.plan)['status'], 'PASS')

    def test_effect_and_step_link_fail_closed(self):
        plan = copy.deepcopy(self.plan)
        plan['steps'][0]['effects'] = []
        self.check_code('L2_EFFECT_DROPPED', plan=plan)
        plan = copy.deepcopy(self.plan)
        plan['steps'].append({'in': ['left'], 'do': 'orphan', 'out': 'orphan',
                              'checks': ['e'], 'effects': ['fx']})
        annotations = copy.deepcopy(self.annotations)
        annotations['orphan'] = {'inputs': [{'source': 'left', 'direction': 'input',
                                             'type': 'Number'}],
                                  'output': {'source': 'orphan', 'direction': 'output',
                                             'type': 'Number'}}
        snapshot = copy.deepcopy(self.snapshot)
        snapshot['data']['step_signatures']['orphan'] = copy.deepcopy(annotations['orphan'])
        reseal(snapshot)
        plan['steps'][0]['effects'] = []
        self.check_code('L2_EFFECT_DROPPED', plan=plan, annotations=annotations,
                        snapshot=snapshot)
        plan['steps'][0]['effects'] = ['fx']
        self.check_code('L2_STEP_UNLINKED', plan=plan, annotations=annotations,
                        snapshot=snapshot)
        plan = copy.deepcopy(self.plan)
        plan['steps'][0]['in'] = ['missing', 'right']
        annotations = copy.deepcopy(self.annotations)
        annotations['result']['inputs'][0]['source'] = 'missing'
        snapshot = copy.deepcopy(self.snapshot)
        snapshot['data']['step_signatures']['result']['inputs'][0]['source'] = 'missing'
        reseal(snapshot)
        self.check_code('LIGHTWEIGHT_INPUT_SOURCE', plan=plan, annotations=annotations,
                        snapshot=snapshot)
        plan = copy.deepcopy(self.plan)
        plan['steps'][0]['checks'] = ['bad']
        self.check_code('LIGHTWEIGHT_UNKNOWN_TERM', plan=plan)

    def test_role_guard_and_actions(self):
        self.check_code('L2_ACTION_UNAUTHORIZED', actions=[{'kind': 'l3_local_edit'}])
        for action in ({'kind': lw.PLAN_KIND, 'edit': 'x'},
                       {'kind': lw.PLAN_KIND, 'command': 'run'},
                       {'kind': lw.PLAN_KIND, 'bcs_update': {}}):
            self.check_code('L2_ACTION_UNAUTHORIZED', actions=[action])
        for text in ('edit file', 'run command', 'write BCS', 'call tool'):
            plan = copy.deepcopy(self.plan)
            plan['steps'][0]['do'] = text
            self.check_code('L2_ACTION_UNAUTHORIZED', plan=plan)
        with patch.dict(layered.ROLE_DEFINITIONS['L2'], {'allowed_tools': ('read_region',)}):
            self.check_code('L2_ROLE_DEFINITION_RELAXED')
        with patch.dict(layered.ROLE_DEFINITIONS['L2'], {'can_edit': True}):
            self.check_code('L2_ROLE_DEFINITION_RELAXED')
        with patch.dict(layered.ROLE_DEFINITIONS['L2'], {'can_execute': True}):
            self.check_code('L2_ROLE_DEFINITION_RELAXED')

    def test_audit_record_tampering(self):
        record = run_case(self.selection, self.snapshot, self.annotations, self.plan)['records'][0]
        changed = record.to_dict()
        changed['basis'] = 'forged'
        with self.assertRaises(L2AuditError) as caught:
            verify_audit_record(changed)
        self.assertEqual(caught.exception.code, 'L2_RECORD_TAMPERED')
        changed = record.to_dict()
        changed['training_eligible'] = True
        with self.assertRaises(L2AuditError) as caught:
            verify_audit_record(changed)
        self.assertEqual(caught.exception.code, 'L2_RECORD_INVALID')

    def test_existing_raw_non_python_builtin_fallback_is_boundary_failure(self):
        # The raw resolver must preserve the non-Python boundary too.
        self.assertIsNone(lw.resolve_type_ref('int', self.snapshot['data']))
