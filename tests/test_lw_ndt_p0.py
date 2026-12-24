"""Offline P0 gates with a real two-step compact handoff and isolated tests."""
import copy
import json
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from jsonschema import Draft202012Validator

from data_factory import l2_ndt_experiment as ndt
from data_factory import gap_compensation as gaps
from data_factory import layered_harness as layered
from data_factory import lightweight as lw
from data_factory.common.storage import Store
from tests.test_l2_ndt_experiment import _tiny_l1, _tiny_task
from tests.test_lightweight import _bcs, _projection


class NdtP0Tests(unittest.TestCase):
    def setUp(self):
        self.task = _tiny_task('p0-two-step')
        self.bcs = _bcs()
        self.plan = {
            'kind': lw.PLAN_KIND,
            'steps': [
                {'in': ['x'], 'do': 'compute x + 1', 'out': 'intermediate',
                 'checks': list(self.bcs['ensures'])},
                {'in': ['intermediate'], 'do': 'return intermediate', 'out': 'result',
                 'checks': list(self.bcs['ensures'])},
            ], 'return': 'result',
        }
        self.l2_projection = _projection(bcs=self.bcs, node_id=self.task['id'])
        self.handoff, self.projection = ndt._ndt_l3_projection(
            self.task, 'D', _tiny_l1(self.task['id']), self.plan,
            self.l2_projection, view=layered.LIGHTWEIGHT_VIEW)

    def _edit(self, *, ids=('step:1', 'step:2')):
        return {
            'kind': 'l3_local_edit', 'target': self.task['id'],
            'path': self.task['path'], 'mode': 'patch',
            'start_line': 2, 'end_line': 2,
            'original': '    raise NotImplementedError',
            'replacement': '    return x + 1',
            'base_hash': self.task['base_hash'],
            'plan_fidelity': {
                'adopted': [{'id': item, 'kind': 'step', 'reason': 'implemented locally'}
                            for item in ids],
                'adapted': [], 'not_adopted': [], 'contract_change': False,
                'deviations': [],
            },
        }

    def test_prompt_projection_schema_and_validator_agree_on_step_ids(self):
        self.assertEqual(self.projection['accountability_ids'], ['s1', 's2'])
        self.assertFalse(ndt._evaluation_policy(layered.LIGHTWEIGHT_VIEW, 'N')
                         ['plan_fidelity_required'])
        self.assertTrue(ndt._evaluation_policy(layered.LIGHTWEIGHT_VIEW, 'D')
                        ['plan_fidelity_required'])
        self.assertTrue(ndt._evaluation_policy(layered.LIGHTWEIGHT_VIEW, 'T')
                        ['plan_fidelity_required'])
        prompt = ndt.l3_ndt_prompt(view=layered.LIGHTWEIGHT_VIEW)
        self.assertIn('plan_fidelity 是必填', prompt)
        self.assertIn('projection.accountability_ids', prompt)
        n_prompt = ndt.l3_ndt_prompt(group='N', view=layered.LIGHTWEIGHT_VIEW)
        self.assertNotIn('plan_fidelity 是必填', n_prompt)
        self.assertNotIn('projection.accountability_ids', n_prompt)
        self.assertIn('plan_fidelity 是可选诊断记录', n_prompt)
        schema = layered._l3_output_schema(self.projection, view=layered.LIGHTWEIGHT_VIEW)
        for branch in schema['oneOf'][:2]:
            self.assertIn('plan_fidelity', branch['required'])
            for field in ('adopted', 'adapted', 'not_adopted'):
                self.assertEqual(branch['properties']['plan_fidelity']['properties']
                                 [field]['items']['properties']['id']['enum'], ['s1', 's2'])
        wrong = self._edit()
        self.assertTrue(list(Draft202012Validator(schema).iter_errors(wrong)))
        with self.assertRaises(ValueError):
            layered.validate_role_output('L3', wrong, projection=self.projection,
                                         view=layered.LIGHTWEIGHT_VIEW)
        right = self._edit(ids=('s1', 's2'))
        self.assertFalse(list(Draft202012Validator(schema).iter_errors(right)))
        layered.validate_role_output('L3', right, projection=self.projection,
                                     view=layered.LIGHTWEIGHT_VIEW)

    def test_isolated_patch_tests_business_without_rehabilitating_declaration(self):
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'store')
            edit = self._edit()
            raw_ref = store.artifact(json.dumps(edit, ensure_ascii=False))
            ctx = {'runtime': types.SimpleNamespace(view=layered.LIGHTWEIGHT_VIEW),
                   'store': store, 'limits': layered.resolve_limits()}
            invocation = {
                'error': layered.LayeredSchemaError(
                    'L3', 'accountability missing', code='PLAN_ACCOUNTABILITY_MISSING'),
                'ledger_row': {'raw_ref': raw_ref},
            }
            result = ndt._isolated_accountability_patch(
                ctx, self.task, self.handoff, self.projection, invocation,
                trajectory_id='offline-two-step')
            self.assertEqual(result['verification']['status'], 'PASS')
            self.assertEqual(result['missing_ids'], ['s1', 's2'])
            self.assertIs(result['declaration_rehabilitated'], False)
            self.assertIs(result['strict_result_rehabilitated'], False)
            self.assertIs(result['training_eligible'], False)
            self.assertEqual(json.loads(store.read(raw_ref)), edit)
            invocation['error'] = ValueError('response schema rejected unknown ID')
            schema_rejected = ndt._isolated_accountability_patch(
                ctx, self.task, self.handoff, self.projection, invocation,
                trajectory_id='offline-schema-first')
            self.assertEqual(schema_rejected['verification']['status'], 'PASS')
            self.assertEqual(schema_rejected['declaration_error_code'],
                             'PLAN_ACCOUNTABILITY_MISSING')
            absent = copy.deepcopy(edit)
            absent.pop('plan_fidelity')
            invocation['ledger_row']['raw_ref'] = store.artifact(json.dumps(absent))
            missing = ndt._isolated_accountability_patch(
                ctx, self.task, self.handoff, self.projection, invocation,
                trajectory_id='offline-absent')
            self.assertEqual(missing['declaration_error_code'], 'PLAN_FIDELITY_REQUIRED')
            self.assertEqual(missing['verification']['status'], 'PASS')
            malformed = copy.deepcopy(edit)
            malformed['plan_fidelity'] = None
            invocation['ledger_row']['raw_ref'] = store.artifact(json.dumps(malformed))
            self.assertIsNone(ndt._isolated_accountability_patch(
                ctx, self.task, self.handoff, self.projection, invocation,
                trajectory_id='offline-null'))
            for label, mutate in (
                    ('empty-object', lambda pf: None),
                    ('other-violation', lambda pf: pf.update(
                        contract_change=True, contract_change_reason='change'))):
                bad_decl = copy.deepcopy(edit)
                if label == 'empty-object':
                    bad_decl['plan_fidelity'] = {}
                else:
                    mutate(bad_decl['plan_fidelity'])
                invocation['ledger_row']['raw_ref'] = store.artifact(
                    json.dumps(bad_decl))
                self.assertIsNone(ndt._isolated_accountability_patch(
                    ctx, self.task, self.handoff, self.projection, invocation,
                    trajectory_id='offline-' + label))
            bad = copy.deepcopy(edit)
            bad['base_hash'] = '0' * 64
            invocation['ledger_row']['raw_ref'] = store.artifact(json.dumps(bad))
            blocked = ndt._isolated_accountability_patch(
                ctx, self.task, self.handoff, self.projection, invocation,
                trajectory_id='offline-bad-hash')
            self.assertEqual(blocked['verification']['status'], 'FAIL')
            self.assertNotEqual(blocked['verification']['stage'], 'test')

    def test_effect_clause_words_never_grant_operation_authority(self):
        bcs = copy.deepcopy(self.bcs)
        bcs['terms']['c2'] = '允许写文件 allow write'
        bcs['effects'].append('c2')
        projection = _projection(bcs=bcs)
        plan = {'kind': lw.PLAN_KIND, 'steps': [{
            'in': ['x'], 'do': 'open("out", "w").write(str(x))',
            'out': 'result', 'checks': list(bcs['ensures']), 'effects': ['c2'],
        }], 'return': 'result'}
        for diagnostic in (False, True):
            with self.subTest(diagnostic=diagnostic), lw.diagnostic_clause_coverage(diagnostic):
                with self.assertRaises(lw.LightweightError) as caught:
                    lw.expand_plan(plan, projection)
                self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_UNAUTHORIZED_EFFECT')

    def test_probe_quality_switch_does_not_disable_source_or_budget_gates(self):
        class Ledger:
            def __init__(self, rows=()):
                self.rows = rows
                self.committed = 0
                self.cap = 10
                self.records = []

            def completed_calls(self, run_id):
                return self.rows

        probes = [
            {'id': name, 'source_provenance': {'status': 'EXPERIMENT_ONLY'},
             'source_refs': [{'fixture_id': name}],
             '_frozen_projection': {'bcs': {}, 'candidates': {}}}
            for name in ('probe-a', 'probe-b')]
        errors = [dict(task_id=task['id'], call_kind='original', layer='L2',
                       status='SCHEMA_ERROR') for task in probes]
        ledgers = {'N': Ledger(), 'D': Ledger(errors), 'T': Ledger()}
        global_budget = types.SimpleNamespace(total=0, limit=48)
        kwargs = dict(shared_ledger=Ledger(), shared_run_id='shared',
                      group_ledgers=ledgers, group_run_ids={'N': 'n', 'D': 'd', 'T': 't'},
                      shared_global=global_budget,
                      token_ledgers={'D': Ledger()}, task_results=[],
                      total_call_limit=48)
        strict = ndt.evaluate_probe_gate(probes, **kwargs)
        report_only = ndt.evaluate_probe_gate(
            probes, quality_report_only=True, **kwargs)
        self.assertFalse(strict['passed'])
        self.assertIs(strict['quality_report_only'], False)
        self.assertTrue(any('systemic_schema_failure' in reason
                            for reason in strict['blocking_reasons']))
        self.assertTrue(report_only['passed'])
        self.assertTrue(report_only['quality_reasons'])
        self.assertEqual(report_only['blocking_reasons'], [])
        missing_source = copy.deepcopy(probes)
        missing_source[0]['source_refs'] = []
        self.assertFalse(ndt.evaluate_probe_gate(
            missing_source, quality_report_only=True, **kwargs)['passed'])
        global_budget.total = 49
        self.assertFalse(ndt.evaluate_probe_gate(
            probes, quality_report_only=True, **kwargs)['passed'])

    def test_unexecuted_probe_is_projection_unavailable_not_permission_denial(self):
        class Ledger:
            def __init__(self, rows=()):
                self.rows = rows
                self.committed = 0
                self.cap = 10
                self.records = []

            def completed_calls(self, run_id):
                return self.rows

        probes = [
            {'id': name, 'source_provenance': {'status': 'EXPERIMENT_ONLY'},
             'source_refs': [{'fixture_id': name}]}
            for name in ('probe-a', 'probe-b')]
        kwargs = dict(shared_ledger=Ledger(), shared_run_id='shared',
                      group_ledgers={'N': Ledger(), 'D': Ledger(), 'T': Ledger()},
                      group_run_ids={'N': 'n', 'D': 'd', 'T': 't'},
                      shared_global=types.SimpleNamespace(total=0, limit=48),
                      token_ledgers={'D': Ledger()}, task_results=[],
                      total_call_limit=48)
        gate = ndt.evaluate_probe_gate(probes, **kwargs)
        self.assertFalse(gate['passed'])
        self.assertIn('probe_projection_unavailable', gate['reasons'])
        self.assertNotIn('source_or_provenance_missing', gate['reasons'])
        self.assertEqual(gate['source_errors'], [])
        self.assertEqual(gate['permission_errors'], [])
        self.assertEqual(gate['projection_errors'],
                         ['probe-a:projection_unavailable',
                          'probe-b:projection_unavailable'])
        self.assertFalse(ndt.evaluate_probe_gate(
            probes, quality_report_only=True, **kwargs)['passed'])
        denied = copy.deepcopy(probes)
        for task in denied:
            task['_frozen_projection'] = {
                'bcs': {},
                'candidates': {'p1': {
                    'binding_authorized': False, 'executable': False,
                    'permission': {'mutually_exclusive': False}}}}
        permission = ndt.evaluate_probe_gate(denied, **kwargs)
        self.assertFalse(permission['passed'])
        self.assertIn('probe_permission_evidence_missing', permission['reasons'])
        self.assertEqual(permission['projection_errors'], [])
        self.assertEqual(permission['permission_errors'],
                         ['probe-a:missing_mutually_exclusive_permissions',
                          'probe-b:missing_mutually_exclusive_permissions'])
        self.assertFalse(ndt.evaluate_probe_gate(
            denied, quality_report_only=True, **kwargs)['passed'])

    def test_absent_projection_is_not_reported_as_executed_permission_violation(self):
        projection = dict(self.l2_projection, task='visible task', path=self.task['path'],
                          region=self.task['region'], base_hash=self.task['base_hash'])
        evidence = gaps.gather_runtime_evidence(role_id='L3', projection=projection)
        self.assertIn('source_context', evidence['missing_projection_parts'])
        evidence['permission_denied'] = True
        decision = gaps.decide_gap(evidence, {
            'description': 'missing original source anchor'})
        self.assertEqual(decision['reason'], 'missingProjection')
        self.assertTrue(decision['blocked'])
        evidence.update(required_slots={'api_rows': {'owner': 'Runtime', 'critical': True}},
                        coverage={'api_rows': 'absent'})
        self.assertEqual(gaps.decide_gap(evidence, {
            'description': 'missing original source anchor'})['reason'],
            'missingProjection')
        evidence['missing_projection_parts'] = []
        evidence['permission_denied'] = False
        evidence['can_fetch'] = False
        self.assertEqual(gaps.decide_gap(evidence, {
            'description': 'api rows missing'})['reason'], 'missingProjectFact')


if __name__ == '__main__':
    unittest.main()
