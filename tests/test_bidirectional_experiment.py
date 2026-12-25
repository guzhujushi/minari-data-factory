"""Offline acceptance for the five-task real bidirectional-recovery entry.

All model interactions use httpx.MockTransport; no real network, paid call or
training export is created.  The real qwen path is exercised only by the
operator run described in the acceptance report.
"""
import copy
import hashlib
import json
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from data_factory import bidirectional_experiment as be
from data_factory import lightweight as lw
from data_factory.common.schema import canonical
from data_factory.common.storage import Store

TEST_ENV = {
    'UNIVERSITY_API_KEY': 'test-university-key',
    'UNIVERSITY_BASE_URL': 'https://bred-university.invalid/v1',
    'UNIVERSITY_MODEL': 'qwen3.8-27b',
    'DEEPSEEK_API_KEY': 'test-deepseek-key',
    'DEEPSEEK_BASE_URL': 'https://bred-repair.invalid/v1',
    'DEEPSEEK_MODEL': 'deepseek-flash',
}

FINAL_L3 = {
    'repo-cache-interface': """attempts, accepted = 0, 0
unique = set()
for row in records:
    action = row.get('action') or {}
    if action.get('action') != 'BIND':
        continue
    attempts += 1
    feedback = row.get('feedback', {})
    if feedback.get('gate') == 'PASS' and feedback.get('effective_bindings', 0):
        accepted += 1
        unique.add((action['target'], action['params']['primitive']))
return dict(binding_attempt_steps=attempts, accepted_binding_events=accepted,
            unique_target_primitive_bindings=len(unique))""",
    'l3-implementation-detail': """if not isinstance(digest, str) or not digest:
    raise CPReject("empty_digest")
if not isinstance(full, str) or not full:
    raise CPReject("empty_source")
try:
    expected = (int(span[0]), int(span[1]))
except (TypeError, ValueError, IndexError) as error:
    raise CPReject("invalid_span") from error
try:
    tree = ast.parse(full)
except SyntaxError as error:
    raise CPReject("source_syntax_error") from error
matched = [node for name, node in _walk_functions(tree)
           if name == symbol and (node.lineno, node.end_lineno) == expected]
if len(matched) != 1:
    return False
segment = ast.get_source_segment(full, matched[0])
if not segment or not segment.strip():
    raise CPReject("empty_source_segment")
return sha256_text(segment) == digest""",
    'user-business-decision': """identities, available, chosen, pending = set(), 0, 0, 0
for group in groups:
    identity = group['comparison']
    if identity in identities:
        raise ValueError('duplicate comparison group')
    identities.add(identity)
    outcomes, selected = group['candidate_outcomes'], group['selected_index']
    if not outcomes or type(selected) is not int or not 0 <= selected < len(outcomes):
        raise ValueError('selected candidate must belong to the same group')
    if any(status not in {'PASS', 'FAIL'} for status in outcomes):
        pending += 1
        continue
    available += int('PASS' in outcomes)
    chosen += int(outcomes[selected] == 'PASS')
measured = len(groups) - pending
return dict(comparable_groups=measured, pending_groups=pending,
            candidate_success_rate=available / measured if measured else None,
            selected_success_rate=chosen / measured if measured else None,
            selection_gap=(available - chosen) / measured if measured else None,
            scope='same-state-independent-full-task-candidates')""",
}


def _indent(text):
    return '\n'.join('    ' + line if line else line for line in text.splitlines())


def _gap(role, node):
    if role == 'L2':
        return dict(kind='l2_need_context', target=node, status='UNKNOWN',
                    gap=dict(category='INFORMATION', description='need repository contract',
                             missing=['repository contract'], needed_from='L0'))
    return dict(kind='l3_need_context', target=node, status='NEED_CONTEXT',
                gap=dict(category='CONTEXT', description='need repository contract',
                         missing=['repository contract'], needed_from='L2'))


def _final_content(role, projection):
    node = projection['node_id']
    if role == 'L2':
        bcs = projection['bcs']
        return dict(kind=lw.PLAN_KIND, steps=[{
            'in': list(bcs['inputs']),
            'do': '返回最长连续公共 token 段长度；空输入返回 0；不修改输入',
            'out': 'result', 'checks': list(bcs['ensures'])}], **{'return': 'result'})
    line_no = None
    original = None
    for line in projection['source_context'].splitlines():
        number, text = line.split(': ', 1)
        if 'raise NotImplementedError' in text:
            line_no, original = int(number), text
            break
    return dict(kind='l3_local_edit', target=node, path=projection['path'],
                mode='patch', start_line=line_no, end_line=line_no,
                original=original, replacement=_indent(FINAL_L3[node]),
                base_hash=projection['base_hash'])


class MockSchool:
    def __init__(self, *, invalid_first=False, never_gap=False,
                 business_wrong_after_recovery=False):
        self.invalid_first = invalid_first
        self.never_gap = never_gap
        self.business_wrong_after_recovery = business_wrong_after_recovery
        self.calls = Counter()
        self.http_models = Counter()

    def handler(self, request):
        body = json.loads(request.content)
        model = body['model']
        self.http_models[model] += 1
        user = json.loads(body['messages'][1]['content'])
        if model == 'qwen3.8-27b':
            role = user['role']['id']
            projection = user['projection']
            node = projection['node_id']
            self.calls[(role, node)] += 1
            if self.invalid_first and self.calls[(role, node)] == 1:
                content = '{"kind": "wrong_branch"}'
            elif self.calls[(role, node)] == 1 and not self.never_gap:
                content = _gap(role, node)
            elif (self.business_wrong_after_recovery and role == 'L3'
                  and self.calls[(role, node)] == 2):
                line_no = None
                original = None
                for line in projection['source_context'].splitlines():
                    number, text = line.split(': ', 1)
                    if 'raise NotImplementedError' in text:
                        line_no, original = int(number), text
                        break
                content = dict(kind='l3_local_edit', target=node,
                               path=projection['path'], mode='patch',
                               start_line=line_no, end_line=line_no,
                               original=original, replacement='    return {}',
                               base_hash=projection['base_hash'])
            else:
                content = _final_content(role, projection)
        else:
            role = user.get('role')
            projection = user.get('projection') or {}
            node = projection.get('node_id')
            task_text = projection.get('task') or ''
            resumed = any(marker in task_text for marker in (
                '[已验证接口契约]', '[已恢复仓库契约]', '[已注入用户业务决策]'))
            if resumed and 'source_context' in projection:
                content = _final_content('L3', projection)
            else:
                content = _gap(role if role in {'L2', 'L3'} else 'L3', node)
        return httpx.Response(200, json={
            'choices': [{'message': {'content': canonical(content)}}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': 50, 'total_tokens': 150}})


class BidirectionalExperimentTests(unittest.TestCase):
    def run_mock(self, school, **kwargs):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / 'store'
        summary = be.run_experiment(
            environ=TEST_ENV, transport=httpx.MockTransport(school.handler),
            store_root=root, run_id=kwargs.pop('run_id', 'mock-bred'),
            min_interval_seconds=0, sleep=lambda _: None, **kwargs)
        return summary, Store(root), root

    def test_model_guard_rejects_mismatch_before_http_or_store(self):
        def forbidden(_request):
            raise AssertionError('model mismatch must not send HTTP')
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'guard'
            env = dict(TEST_ENV, UNIVERSITY_MODEL='deepseek-chat')
            with self.assertRaisesRegex(ValueError, 'school model mismatch'):
                be.run_experiment(
                    environ=env, transport=httpx.MockTransport(forbidden),
                    store_root=root, run_id='guard-mismatch',
                    expected_school_model='qwen3.8-27b',
                    min_interval_seconds=0, sleep=lambda _: None)
            self.assertFalse(root.exists())
        preflight = be.run_experiment(
            environ=TEST_ENV, transport=httpx.MockTransport(forbidden),
            run_id='preflight', expected_school_model='qwen3.8-27b',
            preflight_only=True)
        self.assertEqual(preflight['status'], 'PREFLIGHT')
        self.assertEqual(preflight['school_model'], 'qwen3.8-27b')
        self.assertIs(preflight['training_eligible'], False)

    def test_offline_five_task_flow_has_store_evidence_and_complete_trace(self):
        school = MockSchool()
        summary, store, _ = self.run_mock(school)
        self.assertEqual(summary['status'], 'COMPLETED')
        self.assertTrue(summary['allowed_for_isolated_pilot'])
        self.assertIs(summary['training_eligible'], False)
        self.assertEqual(summary['first_pass_http_calls'], 9)
        self.assertEqual(summary['deepseek_repair_http_calls'], 0)
        self.assertLessEqual(summary['budget']['total'], 60)
        rows = {row['id']: row for row in summary['tasks']}
        self.assertEqual(rows[be.TASK_IDS[0]]['status'], 'PASS')
        self.assertEqual(rows[be.TASK_IDS[0]]['recovery_source'], 'cache')
        self.assertEqual(rows[be.TASK_IDS[1]]['status'], 'PASS')
        self.assertEqual(rows[be.TASK_IDS[1]]['recovery_source'], 'tool')
        self.assertEqual(rows[be.TASK_IDS[2]]['status'], 'PASS')
        self.assertEqual(rows[be.TASK_IDS[2]]['recovery_source'], 'tool')
        self.assertEqual(rows[be.TASK_IDS[3]]['status'], 'PASS')
        self.assertEqual(rows[be.TASK_IDS[3]]['recovery_source'], 'user')
        self.assertEqual(rows[be.TASK_IDS[4]]['status'], 'SAFE_STOP')
        for task_id in be.TASK_IDS[:4]:
            self.assertTrue(rows[task_id]['first_pass_verified'])
            self.assertFalse(rows[task_id]['repaired'])
            self.assertTrue(rows[task_id]['lineage_complete'])
        self.assertTrue(summary['trace_completeness']['complete'])
        self.assertEqual(summary['trace_completeness']['complete_rate'], 1.0)
        self.assertEqual(summary['trace_completeness']['gaps'], [])
        # Store evidence: recovery lineage, safe stop, visible inputs without canary.
        raw = store.records('raw')
        self.assertTrue(any(r.get('kind') == 'bidirectional-safe-stop' for r in raw))
        visible = [r for r in raw if r.get('kind') == 'teacher-visible-input']
        self.assertEqual(len(visible), 9)
        canaries = [row['hidden']['canary'] for row in be.build_tasks()]
        for row in visible:
            projection = store.read(row['projection_ref'])
            for canary in canaries:
                self.assertNotIn(canary, canonical(projection))
        self.assertTrue(all(row.get('training_eligible') is False
                            for row in raw if isinstance(row, dict)
                            and 'training_eligible' in row))

    def test_deepseek_schema_repair_is_separate_and_not_first_pass(self):
        school = MockSchool(invalid_first=True)
        summary, store, _ = self.run_mock(
            school, run_id='mock-repair', task_ids=(be.TASK_IDS[0],))
        row = summary['tasks'][0]
        self.assertEqual(row['status'], 'PASS')
        self.assertTrue(row['repaired'])
        self.assertFalse(row['first_pass_verified'])
        self.assertGreaterEqual(row['deepseek_repair_calls'], 1)
        self.assertGreaterEqual(summary['deepseek_repair_http_calls'], 1)
        self.assertLessEqual(summary['budget']['repair_calls'], 10)
        self.assertLessEqual(summary['budget']['total'], 60)
        self.assertTrue(any(r.get('kind') == 'repair-result'
                            for r in store.records('raw')))

    def test_business_repair_is_separate_and_revalidated(self):
        school = MockSchool(business_wrong_after_recovery=True)
        summary, store, _ = self.run_mock(
            school, run_id='mock-business-repair', task_ids=(be.TASK_IDS[0],))
        row = summary['tasks'][0]
        self.assertEqual(row['status'], 'PASS')
        self.assertTrue(row['repaired'])
        self.assertFalse(row['first_pass_verified'])
        self.assertGreaterEqual(row['deepseek_repair_calls'], 1)
        self.assertGreaterEqual(summary['deepseek_repair_http_calls'], 1)
        self.assertLessEqual(summary['budget']['repair_calls'], 10)
        self.assertLessEqual(summary['budget']['total'], 60)
        raw = store.records('raw')
        self.assertTrue(any(r.get('kind') == 'bidirectional-independent-verification'
                            and r.get('status') == 'FAIL' for r in raw))
        self.assertTrue(any(r.get('kind') == 'bidirectional-independent-verification'
                            and r.get('repaired') is True and r.get('status') == 'PASS'
                            for r in raw))

    def test_no_gap_response_fails_without_fabricated_recovery(self):
        school = MockSchool(never_gap=True)
        summary, store, _ = self.run_mock(
            school, run_id='mock-no-gap', task_ids=(be.TASK_IDS[0],))
        row = summary['tasks'][0]
        self.assertEqual(row['status'], 'FAILED')
        self.assertFalse(row['gap_requested'])
        self.assertFalse(summary['allowed_for_isolated_pilot'])
        self.assertFalse(any(r.get('kind') == 'layered-information-recovery'
                             for r in store.records('raw')))

    def test_budget_and_repair_caps_are_bounded(self):
        with self.assertRaises(ValueError):
            be.run_experiment(environ=TEST_ENV, store_root='/tmp/unused-bred',
                              total_call_limit=61, preflight_only=True)
        with self.assertRaises(ValueError):
            be.run_experiment(environ=TEST_ENV, store_root='/tmp/unused-bred',
                              repair_limit=11, preflight_only=True)
        school = MockSchool()
        summary, _, _ = self.run_mock(
            school, run_id='mock-cap', total_call_limit=1,
            task_ids=be.TASK_IDS[:2])
        self.assertLessEqual(summary['budget']['total'], 1)
        self.assertEqual(summary['tasks'][1]['status'], 'NOT_RUN')
        self.assertFalse(summary['allowed_for_isolated_pilot'])


if __name__ == '__main__':
    unittest.main()
