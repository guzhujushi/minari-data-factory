"""Offline §11 S1-S6 path, compiler and handwritten behavior receipts."""
import copy
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from data_factory import l3_plan_handoff as handoffs
from data_factory import lightweight as lw

ROOT = Path(__file__).resolve().parent
SPEC = json.loads((ROOT / 'structure_cases.json').read_text())
CASES = {row['id']: row for row in SPEC['cases']}


def check_path(plan: dict, case: dict, path: str) -> list[str]:
    """Compare enumerated plan events with the independent event/outcome table."""
    if path not in case['paths']:
        raise ValueError('unreviewed path')
    case_id = case['id']
    events = []
    live = {'x', 'buf', 'req', 'flag', 'a', 'b'}
    borrowed = False
    owner = 'local'
    differences = []
    for step in plan['steps']:
        key = step['use']
        guard = step.get('when')
        active = guard is None or {
            'b': path == 'true' if case_id == 'S3' else path != 'open_fail',
            'c': path == 'success', 'f': path == 'write_fail',
            't': path == 'transfer', 'k': path not in {'open_fail', 'transfer'},
        }.get(guard, False)
        if not active:
            continue
        for ref in step.get('in', []):
            if case_id in {'S1', 'S2'} and ref not in live:
                differences.append('invalid-input:' + ref)
        if case_id == 'S1' and key == 'take':
            live.discard('x')
        if case_id == 'S2':
            if key == 'view':
                borrowed = True
            if key == 'release' and borrowed and 'read' not in events:
                differences.append('borrow-before-read')
            if key == 'release':
                live.discard('buf')
        if case_id == 'S5':
            if key == 'transfer':
                owner = 'other'
            if key == 'finish' and owner == 'other' and step.get('in') == ['h']:
                differences.append('old-owner-release')
        if key not in {'ready', 'ok', 'failed', 'opened',
                       'choose_transfer', 'choose_held'}:
            events.append(key + ':' + step['state'] if case_id == 'S6' and key == 'add' else key)
        if 'out' in step:
            live.add(step['out'])
    expected = case['paths'][path]['events']
    if events != expected:
        differences.append(f'events:{events!r}!={expected!r}')
    if case_id == 'S6':
        state = plan['steps'][0]['state']
        outcome = {'checked': 'Overflow', 'wrapping': 'Value:-2147483648',
                   'saturating': 'Value:2147483647'}.get(state)
        if outcome != case['paths'][path]['outcome']:
            differences.append('outcome:' + str(outcome))
    return differences


def python_events(case_id, path, fault=''):
    """Independent Python behavior stub; neither plan nor event table is input."""
    if case_id == 'S3':
        events = ['predicate']
        if path == 'true' or fault == 'eager':
            events.append('write')
        events.append('merge')
        return events, 'Value'
    if case_id == 'S4':
        events = ['open']
        if path == 'open_fail':
            return events + ['finish'], 'OpenError'
        events.append('write')
        if path == 'success' or fault == 'unguarded':
            events.append('publish')
        if path == 'write_fail' and fault != 'missing_diagnostic':
            events.append('diagnose')
        events.append('finish')
        return events, 'WriteError' if path == 'write_fail' else 'Value'
    if case_id == 'S5':
        events = ['open']
        if path == 'open_fail':
            return events, 'OpenError'
        events.append('use')
        if fault == 'early_release':
            events.append('finish')
        if path == 'transfer':
            events.append('transfer')
        if fault != 'missing_release':
            events.append('finish')
        if fault == 'double_release':
            events.append('finish')
        if fault == 'use_after_release':
            events.append('use')
        return events, {'use_fail': 'UseError', 'early_exit': 'Early'}.get(path, 'Value')
    if case_id == 'S6':
        outcome = {'checked': 'Overflow', 'wrapping': 'Value:-2147483648',
                   'saturating': 'Value:2147483647'}[path]
        return ['add:' + path, 'classify'], outcome
    raise ValueError('no behavior stub for compiler-only case')


class StructureTests(unittest.TestCase):
    def test_s1_s6_real_e_handoff(self):
        for case in CASES.values():
            for path in case['paths'] if case['id'] == 'S6' else ('default',):
                with self.subTest(case=case['id'], path=path):
                    steps = copy.deepcopy(case['plan']['steps'])
                    if case['id'] == 'S6':
                        steps[0]['state'] = path
                    for step in steps:
                        step['checks'] = list(case['signatures'][step['use']]['terms'])
                    outputs = {step['out'] for step in steps}
                    inputs = {ref: 'Value' for step in steps for ref in step['in']
                              if ref not in outputs}
                    bcs = {'goal': case['id'] + ' reviewed structure',
                           'inputs': inputs, 'result': 'Value',
                           'terms': case['terms'], 'requires': [],
                           'ensures': list(case['terms']), 'effects': [],
                           'facts': {}, 'scope': 'probeStructure',
                           'profile': 'rustProbe'}
                    plan = {'kind': lw.PLAN_KIND, 'steps': steps,
                            'return': case['plan']['return']}
                    handoff = handoffs.build_view_handoff(plan, bcs)
                    self.assertEqual(handoff['steps'], steps)
                    self.assertEqual(handoff['terms'], case['terms'])
                    receipt = handoffs.accountability(handoff, plan=plan, bcs=bcs)
                    self.assertTrue(receipt['valid'], receipt['violations'])
                    self.assertTrue(receipt['input_order']['preserved'])
                    self.assertTrue(receipt['clause_closure']['complete'])

    def test_structure_paths_and_single_faults(self):
        self.assertEqual(set(CASES), {f'S{i}' for i in range(1, 7)})
        self.assertEqual(SPEC['purpose'], 'cross_language_probe')
        self.assertIs(SPEC['training_eligible'], False)
        for case in CASES.values():
            self.assertGreaterEqual(len(case['plan']['steps']), 2)
            self.assertTrue(case['signatures'])
            for path in case['paths']:
                plan = copy.deepcopy(case['plan'])
                if case['id'] == 'S6':
                    plan['steps'][0]['state'] = path
                with self.subTest(case=case['id'], path=path):
                    self.assertEqual(check_path(plan, case, path), [])
            bad = copy.deepcopy(case['plan'])
            mutation = case['negative']
            if 'order' in mutation:
                bad['steps'] = [bad['steps'][n] for n in mutation['order']]
            else:
                step = bad['steps'][mutation['step']]
                if 'remove' in mutation:
                    step.pop(mutation['remove'])
                for key in ('in', 'state'):
                    if key in mutation:
                        step[key] = mutation[key]
            target = {'S1': 'default', 'S2': 'default', 'S3': 'false',
                      'S4': 'write_fail', 'S5': 'open_fail', 'S6': 'checked'}[case['id']]
            with self.subTest(case=case['id'], negative=target):
                self.assertTrue(check_path(bad, case, target))

    def test_s1_s2_rust_compiler_contrasts(self):
        probes = [('s1_positive', True, None), ('s1_negative', False, 'E0382'),
                  ('s1_conditional_positive', True, None),
                  ('s1_conditional_negative', False, 'E0382'),
                  ('s2_positive', True, None), ('s2_negative', False, 'E0505'),
                  ('s2_owned_positive', True, None)]
        with tempfile.TemporaryDirectory() as temp:
            for name, success, code in probes:
                with self.subTest(probe=name):
                    result = subprocess.run([
                        'rustc', '--edition=2021', '--emit=metadata', '--crate-type=lib',
                        str(ROOT / 'fixtures/rust/compile' / (name + '.rs')),
                        '-o', str(Path(temp) / (name + '.rmeta'))],
                        text=True, capture_output=True, timeout=30)
                    self.assertEqual(result.returncode == 0, success, result.stderr)
                    if code:
                        self.assertRegex(result.stderr, r'error\[' + code + r'\]')
                        self.assertRegex(result.stderr, re.escape(name + '.rs') + r':\d+:\d+')
                        self.assertNotIn('unresolved import', result.stderr)

    def test_s3_s6_handwritten_python_events(self):
        for case_id in ('S3', 'S4', 'S5', 'S6'):
            case = CASES[case_id]
            for path, expected in case['paths'].items():
                with self.subTest(case=case_id, path=path):
                    self.assertEqual(python_events(case_id, path),
                                     (expected['events'], expected['outcome']))
        for case_id, path, fault in [('S3', 'false', 'eager'),
                                      ('S4', 'write_fail', 'unguarded'),
                                      ('S4', 'write_fail', 'missing_diagnostic'),
                                      *[('S5', 'normal', fault) for fault in
                                        ('early_release', 'missing_release',
                                         'double_release', 'use_after_release')]]:
            with self.subTest(case=case_id, fault=fault):
                self.assertNotEqual(python_events(case_id, path, fault),
                                    python_events(case_id, path))

    def test_s3_s6_handwritten_rust_events(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / 'behavior'
            compiled = subprocess.run([
                'rustc', '--edition=2021', '--test',
                str(ROOT / 'fixtures/rust/structure_behavior.rs'), '-o', str(binary)],
                text=True, capture_output=True, timeout=30)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            result = subprocess.run([str(binary), '--test-threads=1'],
                                    text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(len(re.findall(r'test s[3-6]_\w+ \.\.\. ok', result.stdout)), 4)


if __name__ == '__main__':
    unittest.main()
