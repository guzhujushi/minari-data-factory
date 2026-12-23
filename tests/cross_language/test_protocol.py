"""Offline C.1 projection and handwritten handoff obligations."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator
from data_factory import lightweight as lw
from data_factory import l3_plan_handoff as handoffs

_DIR = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location('cross_language_views', _DIR / 'views.py')
_VIEWS = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_VIEWS)
CASES = json.loads((_DIR / 'cases.json').read_text())['cases']


class ProtocolTests(unittest.TestCase):
    def test_six_paired_projections_and_obligations(self):
        self.assertEqual(len(CASES), 6)
        view = _VIEWS.RustProbeView()
        for case in CASES:
            pair = []
            for language in ('python', 'rust'):
                with self.subTest(case=case['id'], language=language):
                    bcs, plan, scope = _VIEWS.materialize(case, language)
                    projection = {'bcs': bcs, 'snapshot': scope, 'candidates': {}}
                    Draft202012Validator(lw.schema_for_view('BCS')).validate(bcs)
                    Draft202012Validator(lw.schema_for_view('Plan')).validate(plan)
                    lw.validate_links(bcs, scope)
                    lw.validate_links(plan, projection)
                    expanded = lw.expand_plan(plan, projection)
                    self.assertFalse(expanded['training_eligible'])
                    self.assertFalse(expanded['binding_authorized'])
                    self.assertIsNone(expanded['legacy_v1'])
                    self.assertEqual(expanded['steps'][0]['verification_obligations'],
                                     [case['terms'][key] for key in plan['steps'][0]['checks']])
                    # Real E handoff: all public obligations must survive, not a
                    # handwritten C.1 substitute.
                    handoff = handoffs.build_view_handoff(plan, bcs)
                    self.assertEqual(handoff['schema'], 'lw_handoff_01')
                    self.assertEqual(handoff['steps'], plan['steps'])
                    self.assertEqual(handoff['return'], plan['return'])
                    self.assertIs(handoff['require_fidelity'], True)
                    expected_keys = [key for group in
                                     ('requires', 'ensures', 'effects') for key in case[group]]
                    self.assertEqual(list(handoff['terms']), expected_keys)
                    report = handoffs.accountability(handoff, plan=plan, bcs=bcs)
                    self.assertTrue(report['valid'], report.get('violations'))
                    self.assertTrue(report['input_order']['preserved'])
                    expected = [bcs['terms'][key] for key in expected_keys]
                    self.assertEqual([bcs['terms'][key] for group in
                                      ('requires', 'ensures', 'effects') for key in bcs[group]], expected)
                    if language == 'rust':
                        self.assertEqual(view.supports(plan['steps'][0], scope), 'local')
                        self.assertIsNone(view.to_body(plan, {}))
                    pair.append((bcs, plan))
            left, right = pair
            def canonical_digest(value):
                encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode('utf-8')
                return hashlib.sha256(encoded).hexdigest()
            for key in ('goal', 'inputs', 'result', 'terms', 'requires', 'ensures', 'effects', 'facts'):
                self.assertEqual(left[0][key], right[0][key])
            self.assertEqual(left[1], right[1])
            common_keys = ('goal', 'inputs', 'result', 'terms', 'requires', 'ensures', 'effects', 'facts')
            self.assertEqual(canonical_digest({key: left[0][key] for key in common_keys}),
                             canonical_digest({key: right[0][key] for key in common_keys}))
            self.assertNotEqual(canonical_digest({'scope': left[0]['scope'],
                                                  'profile': left[0]['profile']}),
                                canonical_digest({'scope': right[0]['scope'],
                                                  'profile': right[0]['profile']}))

    def test_single_fault_variants_rejected(self):
        for case in CASES:
            bcs, plan, scope = _VIEWS.materialize(case, 'rust')
            projection = {'bcs': bcs, 'snapshot': scope, 'candidates': {}}
            bad = copy.deepcopy(plan)
            bad['steps'][0]['checks'] = []
            with self.subTest(case=case['id'] + ':empty_checks'):
                with self.assertRaises(lw.LightweightError):
                    lw.validate_links(bad, projection)
            bad = copy.deepcopy(plan)
            bad['steps'][0]['use'] = 'unregistered'
            with self.subTest(case=case['id'] + ':unauthorized_use'):
                with self.assertRaises(lw.LightweightError):
                    lw.validate_links(bad, projection)

    def test_scope_and_observation_are_bounded(self):
        case = CASES[0]
        _, plan, scope = _VIEWS.materialize(case, 'rust')
        view = _VIEWS.RustProbeView()
        self.assertEqual(view.supports(plan['steps'][0], scope), 'local')
        scope['signature'] = 'unreviewed'
        self.assertEqual(view.supports(plan['steps'][0], scope), 'unknown')
        self.assertEqual(view.describe('unreviewed', scope)['match'], 'dynamic')
        self.assertEqual(_VIEWS.observe('add', {'outcome': 'Overflow', 'secret': 'x'}),
                         {'outcome': 'Overflow'})

    def test_global_requires_survives_local_rule_omission(self):
        case = next(row for row in CASES if row['id'] == 'remove')
        bcs, plan, scope = _VIEWS.materialize(case, 'rust')
        plan['steps'][0].pop('rules')
        projection = {'bcs': bcs, 'snapshot': scope, 'candidates': {}}
        lw.validate_links(plan, projection)
        expanded = lw.expand_plan(plan, projection)
        self.assertEqual(expanded['steps'][0]['constraints'], [])
        # Real E handoff retains global BCS requires even when the step's local
        # rules list was omitted.
        handoff = handoffs.build_view_handoff(plan, bcs)
        self.assertIn('domain', handoff['terms'])
        self.assertEqual(handoff['terms']['domain'], case['terms']['domain'])
        self.assertTrue(handoffs.accountability(
            handoff, plan=plan, bcs=bcs)['clause_closure']['complete'])

    def test_session_path_and_guard_counterexample(self):
        # §11.1 seven reviewed calls, synthetic plan reference permission only.
        bcs = {'goal': '成功写入后提交，并在出口释放资源',
               'inputs': {'req': 'Request'}, 'result': 'Outcome',
               'terms': {'a': '记录打开尝试', 'w': '打开成功才写入',
                         'p': '写入成功才提交', 'r': '资源恰好释放一次',
                         'e': '保留首错及先前写入', 'v': '返回提交结果或原错误'},
               'requires': [], 'ensures': ['e', 'v'],
               'effects': ['a', 'w', 'p', 'r'], 'facts': {},
               'scope': 'probeSession', 'profile': 'rustProbe'}
        rows = [
            dict(**{'in': ['req'], 'use': 'open', 'out': 's', 'effects': ['a'], 'checks': ['a']}),
            dict(**{'in': ['s'], 'use': 'ready', 'out': 'b', 'checks': ['e']}),
            dict(**{'in': ['s'], 'use': 'seed', 'out': 'base', 'checks': ['e']}),
            dict(**{'in': ['s'], 'use': 'write', 'out': 'x', 'when': 'b',
                    'otherwise': 'base', 'rules': ['w'], 'effects': ['w'], 'checks': ['w', 'e']}),
            dict(**{'in': ['x'], 'use': 'ok', 'out': 'c', 'checks': ['e']}),
            dict(**{'in': ['s', 'x'], 'use': 'publish', 'out': 'y', 'when': 'c',
                    'otherwise': 'x', 'rules': ['p'], 'effects': ['p'], 'checks': ['p', 'e']}),
            dict(**{'in': ['s', 'y'], 'use': 'finish', 'out': 'z', 'after': ['y'],
                    'rules': ['r'], 'effects': ['r'], 'checks': ['r', 'e', 'v']}),
        ]
        plan = {'kind': lw.PLAN_KIND, 'steps': rows, 'return': 'z'}
        permission = {'formal_candidate': True, 'reference_only': False,
                      'plan_reference_allowed': True}
        candidates = {key: {'id': 'synthetic.' + key, 'revision': 1,
                            'permission': permission, 'binding_authorized': False,
                            'executable': False}
                      for key in ('open', 'ready', 'seed', 'write', 'ok', 'publish', 'finish')}
        scope = {'scope': 'probeSession', 'profile': 'rustProbe', 'case_id': 'session',
                 'types': {key: {'domain': 'rustProbe:2021:' + key}
                           for key in ('Request', 'Outcome')},
                 'symbols': {'req': 'Request', 's': 'Session', 'b': 'Bool',
                             'base': 'Outcome', 'x': 'Outcome', 'c': 'Bool',
                             'y': 'Outcome', 'z': 'Outcome'},
                 'signatures': {
                     'open': {'inputs': ['Request'], 'result': 'Session', 'effects': ['a']},
                     'ready': {'inputs': ['Session'], 'result': 'Bool', 'effects': []},
                     'seed': {'inputs': ['Session'], 'result': 'Outcome', 'effects': []},
                     'write': {'inputs': ['Session'], 'result': 'Outcome', 'effects': ['w']},
                     'ok': {'inputs': ['Outcome'], 'result': 'Bool', 'effects': []},
                     'publish': {'inputs': ['Session', 'Outcome'], 'result': 'Outcome', 'effects': ['p']},
                     'finish': {'inputs': ['Session', 'Outcome'], 'result': 'Outcome', 'effects': ['r']},
                 },
                 'output_types': {'b': {'builtin': 'bool'}, 'c': {'builtin': 'bool'}},
                 'purpose': 'cross_language_probe', 'training_eligible': False}
        projection = {'bcs': bcs, 'snapshot': scope, 'candidates': candidates}
        Draft202012Validator(lw.schema_for_view('BCS')).validate(bcs)
        Draft202012Validator(lw.schema_for_view('Plan')).validate(plan)
        lw.validate_links(plan, projection)
        expanded = lw.expand_plan(plan, projection)
        self.assertFalse(expanded['training_eligible'])
        self.assertFalse(expanded['binding_authorized'])
        for row in rows:
            self.assertEqual(_VIEWS.RustProbeView().supports(row, scope), 'local')
            self.assertEqual(_VIEWS.resolve_signature(row['use'], scope)['effects'],
                             row.get('effects', []))
        bad = copy.deepcopy(plan)
        bad['steps'][5].pop('when')
        bad['steps'][5].pop('otherwise')
        # Schema permits an unconditional call; independent path expectation
        # catches the changed effect sequence, which E/runner must recheck.
        lw.validate_links(bad, projection)
        structure = {'id': 'session', 'events': {
            'open_fail': ['open'],
            'write_fail': ['open', 'write', 'release'],
            'publish_fail': ['open', 'write', 'publish', 'release'],
            'success': ['open', 'write', 'publish', 'release']}}
        for path in structure['events']:
            self.assertEqual(_VIEWS.check_path(plan, structure, path), [])
        self.assertTrue(_VIEWS.check_path(bad, structure, 'write_fail'))


if __name__ == '__main__':
    unittest.main()
