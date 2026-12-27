"""Targeted offline tests for the trial-7 repair supplement."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from data_factory import eval_feedback_4b as feedback4b
from data_factory import l2_ablation as ablation
from data_factory import l2_ndt_experiment as ndt
from data_factory import layered_harness as layered
from data_factory import lightweight as lw
from data_factory import lw_d_batch as lwb
from data_factory import real_repo_teacher as real_teacher
from data_factory import trial7_manifest as t7
from data_factory import trial7_runner as runner
from data_factory import trial7_supplement as supplement
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.trace_ledger import TraceLedger
from tests.test_lw_d_trial10_prep import TEST_ENV


def _valid_ratings(score=3, extra=None):
    value = {
        'quality': {name: {'score': score, 'evidence': 'public:fixture',
                           'reason': 'fixture scoring'} for name in feedback4b.QUALITY},
        'alignment': {name: {'score': score, 'evidence': 'public:fixture',
                             'reason': 'fixture scoring'} for name in feedback4b.ALIGNMENT},
    }
    if extra:
        value.update(extra)
    return value


class FakeScoringProducer:
    provider = 'university'
    model = 'qwen3.8-27b'
    mode = 'synthetic-fixture'

    def __init__(self, answers, budget_limit=20):
        self.answers = list(answers)
        self.calls = 0
        self.budget = ablation.AblationBudget(budget_limit, arm='LW-D', repair_limit=0)

    def propose(self, _request):
        self.calls += 1
        self.budget.consume(kind='initial', role_id='L1')
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {'data': answer, 'usage': {'prompt_tokens': 10, 'completion_tokens': 5,
                                          'total_tokens': 15},
                'transport': 'http_fixture', 'model': self.model}


def _candidate(store, *, run_id='r', task_id='task-1', role='L2', index=0):
    input_ref = store.artifact({
        'kind': 'layered-call-input', 'role': role,
        'projection': {'node_id': task_id, 'bcs': {'function': 'f', 'symbols': []}},
        'role_definition': {'id': role}, 'session_policy': {'stateless': True}})
    raw = {'kind': 'l2_need_context', 'target': task_id, 'status': 'UNKNOWN',
           'gap': {'category': 'INFORMATION', 'description': 'fixture',
                   'missing': ['fixture'], 'needed_from': 'L1'}}
    raw_ref = store.artifact(raw)
    candidate_id = 'candidate-%s-%s-%s' % (task_id, role, index)
    store.append('raw', candidate_id, dict(
        kind='lw-decision-candidate', candidate_id=candidate_id,
        run_id=run_id, task_id=task_id, role=role,
        invocation_id='inv-%s-%s' % (task_id, index), attempt=1,
        call_kind='original', choice_index=index, parent_refs=[],
        input_ref=input_ref, raw_ref=raw_ref, raw_output=raw,
        raw_withheld=False, validation={'status': 'VALID', 'honest_unknown': True},
        selected=index == 0, training_eligible=False,
        evaluation=dict(status='UNSCORED'),
        admission=dict(status='NOT_ADMITTED', training_eligible=False)))
    return candidate_id


class Trial7FixSupplementTests(unittest.TestCase):
    def test_school_soft_assessor_extra_keys_response_save_and_settlement(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            cid = _candidate(store)
            producer = FakeScoringProducer([
                canonical(_valid_ratings(3, {'notes': 'extra top-level metadata'}))])
            assessor = runner.SchoolSoftAssessor(
                producer, store=store, run_id='r', max_format_retries=1)
            evaluation = feedback4b.evaluate(
                store, cid, assessor, work_item_id='w', node_id='task-1')
            self.assertEqual(evaluation['soft_evaluation_status'], 'SCORED')
            self.assertEqual(evaluation['quality_aggregate']['mean'], 3)
            self.assertEqual(assessor.attempts, 1)
            self.assertEqual(assessor.calls, 1)
            attempts = [row for row in store.records('raw')
                        if row.get('kind') == 'trial7-scoring-attempt']
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0]['response_status'], 'ACCEPTED')
            self.assertEqual(attempts[0]['extra_top_level_keys'], ['notes'])
            saved = store.read(attempts[0]['raw_response_ref'])
            self.assertIn('scoring_response', saved)
            self.assertIn('notes', canonical(saved['scoring_response']))
            calls = TraceLedger(store).completed_calls('r')
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]['call_kind'], 'scoring')
            self.assertEqual(calls[0]['status'], 'ACCEPTED')
            self.assertIn('trial7-scoring-call:',
                          [rid for rid, row in supplement._raw_rows(store)
                           if row.get('kind') == 'trial7-scoring-call'][0])

    def test_school_soft_assessor_bounded_retry_failure_isolation_and_no_fake_scores(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            candidates = [_candidate(store, index=i) for i in range(4)]
            manifest = {
                'model_guard': {'expected_school_model': 'qwen3.8-27b'},
                'budget_plan': {
                    'hard_caps': {'expected_school_logical_calls': 75,
                                  'overall_http_attempt_cap': 105,
                                  'post_stage_school_http': 45},
                    'deepseek_repair': {'max_calls': 10}},
                'stages': {'scoring_feedback': {'candidates': [{
                    'selector': {'source': 'lw_d_multi', 'task_id': 'task-1',
                                 'role': 'L2', 'call_kind': 'original'},
                    'expected_candidates': 4}]}},
            }
            producer = FakeScoringProducer([
                RuntimeError('provider boom'),
                '{}',
                '{"quality": {}}',
                canonical(_valid_ratings(4)),
                canonical(_valid_ratings(2)),
            ], budget_limit=20)
            assessor = runner.SchoolSoftAssessor(
                producer, store=store, run_id='r', max_format_retries=1)
            result = runner._run_scoring_feedback(
                store, None, manifest, run_id='r', assessor=assessor)
            self.assertEqual(len(result['evaluations']), 4)
            self.assertEqual(result['attempt_calls'], 5)
            self.assertEqual(result['failed_scoring'], 2)
            self.assertEqual(result['completed_scoring'], 2)
            self.assertEqual(result['unprocessed_candidates'], 0)
            by_id = {row['candidate_id']: row for row in result['evaluations']}
            self.assertEqual(by_id[candidates[0]]['status'], 'UNKNOWN')
            self.assertEqual(by_id[candidates[0]]['failure_code'], 'SCORING_FAILED')
            self.assertIsNone(by_id[candidates[0]]['quality_mean'])
            self.assertEqual(by_id[candidates[1]]['status'], 'UNKNOWN')
            self.assertIsNone(by_id[candidates[1]]['quality_mean'])
            self.assertEqual(by_id[candidates[2]]['status'], 'SCORED')
            self.assertEqual(by_id[candidates[2]]['quality_mean'], 4)
            self.assertEqual(by_id[candidates[3]]['status'], 'SCORED')
            self.assertEqual(by_id[candidates[3]]['quality_mean'], 2)
            # Failed scoring never fabricates a mean or a preference sample.
            failed_eval = store.get(
                'raw', 'role-evaluation:' + digest([
                    candidates[0], 'trial7-initial', 'trial7-scoring:task-1:L2']))
            self.assertEqual(failed_eval['soft_evaluation_status'], 'UNKNOWN')
            self.assertIsNone(failed_eval['quality_aggregate']['mean'])
            self.assertEqual(failed_eval['scoring_failure']['code'], 'SCORING_FAILED')
            self.assertIsNone(feedback4b.form_sample(
                store, 'preference', candidates[2], candidates[0],
                store.get('raw', 'role-evaluation:' + digest([
                    candidates[2], 'trial7-initial', 'trial7-scoring:task-1:L2'])),
                failed_eval,
                dict(status='PASS', executed=True, authority='independent_validator',
                     evidence_ref='ev-1'),
                dict(status='PASS', executed=True, authority='independent_validator',
                     evidence_ref='ev-2')))
            calls = TraceLedger(store).completed_calls('r')
            self.assertEqual(len(calls), 5)
            self.assertTrue(all(row['completed'] for row in calls))
            self.assertEqual(sum(1 for row in calls if row['status'] == 'SCORING_FAILED'), 3)
            self.assertEqual(sum(1 for row in calls if row['status'] == 'ACCEPTED'), 2)
            self.assertEqual(
                len([row for row in store.records('raw')
                     if row.get('kind') == 'trial7-scoring-attempt']), 5)

    def test_completion_runner_separates_reconstruction_syntax_and_function(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'repo' / 'mod.py'
            path.parent.mkdir(parents=True)
            expected = 'def f(x):\n    return x + 1\n'
            oracle = {'task_kind': 'completion', 'path': 'repo/mod.py',
                      'expected_source_text': expected,
                      'base_snapshot_text': 'def f(x):\n    return 0\n'}
            completion = real_teacher._auto_runner({}, oracle)

            path.write_text(expected, encoding='utf-8')
            exact = completion.run(root, context={})
            self.assertEqual(exact['status'], 'PASS')
            cases = {row['name']: row['status'] for row in exact['cases']}
            self.assertEqual(cases, {
                'syntax_parse': 'PASS',
                'exact_source_reconstruction': 'PASS',
                'functional_correctness': 'UNKNOWN'})

            path.write_text('def f(x):\n    return None\n', encoding='utf-8')
            alternative = completion.run(root, context={})
            self.assertEqual(alternative['status'], 'UNKNOWN')
            cases = {row['name']: row['status'] for row in alternative['cases']}
            self.assertEqual(cases, {
                'syntax_parse': 'PASS',
                'exact_source_reconstruction': 'UNKNOWN',
                'functional_correctness': 'UNKNOWN'})

            path.write_text('def f(x:\n    return x\n', encoding='utf-8')
            syntax_bad = completion.run(root, context={})
            self.assertEqual(syntax_bad['status'], 'FAIL')
            cases = {row['name']: row['status'] for row in syntax_bad['cases']}
            self.assertEqual(cases['syntax_parse'], 'FAIL')

    def test_independent_role_l1_keyword_and_l3_gap_verdicts(self):
        tasks = {task['id']: task for task in t7.independent_role_task_definitions()}
        l1 = tasks['lw-t7:role-l1-contract']
        model_output = {
            'kind': 'l1_formal_goal_contract', 'target': l1['id'],
            'goal': {'statement': 'Formalize the goal and contract for clamp_percent(value) -> int.',
                     'obligations': ['Return the input clamped to the inclusive range [0, 100].',
                                     'Raise ValueError for non-exact-int input.']},
            'contract': {
                'inputs': [{'name': 'value', 'type': {'builtin': 'int'}}],
                'output': {'builtin': 'int'},
                'requires': [{'predicate': 'value is an exact integer'}],
                'ensures': [
                    {'predicate': 'if value is an exact integer, the return value is max(0, min(100, value))'},
                    {'predicate': 'if value is not an exact integer, ValueError is raised'}],
                'effects': []},
            'holes': []}
        self.assertEqual(t7.verify_role_task(l1, model_output)['status'], 'PASS')
        self.assertEqual(t7.verify_role_task(l1, l1['stub_output'])['status'], 'FAIL')

        l3 = tasks['lw-t7:role-l3-patch']
        gap = {'kind': 'l3_need_context', 'target': l3['id'],
               'status': 'NEED_CONTEXT',
               'gap': {'category': 'CONTEXT', 'description': 'missing line text',
                       'missing': ['line 2'], 'needed_from': 'L0'}}
        verdict = t7.verify_role_task(l3, gap)
        self.assertEqual(verdict['status'], 'UNKNOWN')
        self.assertFalse(verdict['executed'])
        self.assertTrue(verdict['honest_unknown'])

        supplement_tasks = {task['id']: task for task in supplement.supplement_role_tasks()}
        self.assertIn('clamp_percent', supplement_tasks['lw-t7:role-l0-reply']['projection']['request'])
        self.assertIn('l0_reply', supplement_tasks['lw-t7:role-l0-reply']['projection']['constraints'][-1])
        self.assertIn('normalize_tag', supplement_tasks['lw-t7:role-l0-delivery']['projection']['request'])
        self.assertIn('Exact current line 2 text', supplement_tasks['lw-t7:role-l3-patch']['projection']['constraints'][-1])
        for task in supplement_tasks.values():
            leak = lwb._scan_texts(task, {
                'projection': canonical(task.get('projection') or {}),
                'description': task.get('description') or '',
            })
            self.assertTrue(leak['clean'], task['id'])
        l0_task = supplement_tasks['lw-t7:role-l0-reply']
        l0_schema = runner._independent_role_schema(l0_task, l0_task['projection'])
        kinds = [((branch.get('properties') or {}).get('kind') or {}).get('const')
                 for branch in l0_schema['oneOf']]
        self.assertEqual(kinds, ['l0_reply'])

    def test_scoring_supplement_skips_completed_and_keeps_budget_ceiling(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            candidates = [_candidate(store, index=i) for i in range(3)]
            # Two completed evaluations are already present and must not be repeated.
            for cid in candidates[:2]:
                feedback4b.evaluate(
                    store, cid, lambda _visible: _valid_ratings(3),
                    work_item_id='trial7-scoring:task-1:L2', node_id='task-1',
                    revision='trial7-initial')
            ledger = TraceLedger(store)
            for index in range(2):
                ledger.record_call(
                    run_id='r', task_id='prior-%d' % index, layer='L1',
                    provider='university', model='qwen3.8-27b', status='ACCEPTED',
                    usage={'total_tokens': 10})
            manifest = {
                'model_guard': {'expected_school_model': 'qwen3.8-27b'},
                'budget_plan': {
                    'hard_caps': {'expected_school_logical_calls': 3,
                                  'overall_http_attempt_cap': 3,
                                  'post_stage_school_http': 3},
                    'deepseek_repair': {'max_calls': 10}},
                'stages': {'scoring_feedback': {'candidates': [{
                    'selector': {'source': 'lw_d_multi', 'task_id': 'task-1',
                                 'role': 'L2', 'call_kind': 'original'},
                    'expected_candidates': 3}]}},
            }

            def handler(request):
                body = json.loads(request.content)
                visible = json.loads(body['messages'][1]['content'])
                node = (visible.get('projection') or {}).get('node_id')
                if isinstance(node, str) and node.startswith(runner.SCORING_NODE_PREFIX):
                    return httpx.Response(200, json={
                        'model': 'qwen3.8-27b',
                        'usage': {'prompt_tokens': 10, 'completion_tokens': 5,
                                  'total_tokens': 15},
                        'choices': [{'message': {'content': canonical(_valid_ratings(4))}}]})
                raise AssertionError('unexpected non-scoring call')

            teacher = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
                store=store, run_id='r', arm='LW-D', max_transport_retries=0)
            result = supplement.run_scoring_supplement(
                store, manifest, teacher, run_id='r',
                approved_manifests=[digest(manifest)], extra_http_attempts=0,
                fixture_transport=True, max_format_retries=1)
            self.assertEqual(result['status'], 'BUDGET_EXHAUSTED')
            self.assertEqual(result['scoring']['reused_evaluations'], 2)
            self.assertEqual(result['scoring']['attempt_calls'], 1)
            self.assertEqual(result['usage_after']['school_logical_calls'], 3)
            self.assertEqual(len(TraceLedger(store).completed_calls('r')), 3)
            evaluations = [
                row for row in store.records('raw')
                if row.get('kind') == 'role-soft-evaluation-4b']
            self.assertEqual(len(evaluations), 3)

    def test_additional_budget_addendum_extends_ceiling_without_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            manifest = {
                'model_guard': {'expected_school_model': 'qwen3.8-27b'},
                'budget_plan': {
                    'hard_caps': {'expected_school_logical_calls': 3,
                                  'overall_http_attempt_cap': 4,
                                  'post_stage_school_http': 5},
                    'deepseek_repair': {'max_calls': 10}},
            }
            usage = dict(school_logical_calls=3, http_attempts=4,
                         deepseek_repair_calls=6)
            before = supplement.remaining_budget(manifest, usage)
            self.assertEqual(before['school_logical_remaining'], 0)
            self.assertEqual(before['http_attempts_remaining'], 0)
            extended = supplement.remaining_budget(
                manifest, usage, additional_school_calls=2)
            self.assertEqual(extended['limits']['school_logical_cap'], 5)
            self.assertEqual(extended['limits']['http_attempt_cap'], 6)
            self.assertEqual(extended['limits']['original_school_logical_cap'], 3)
            self.assertEqual(extended['school_logical_remaining'], 2)
            self.assertEqual(extended['http_attempts_remaining'], 2)
            added = supplement.record_budget_addendum(
                store, manifest, 'r', additional_school_calls=2,
                approval_basis='fixture addendum')
            self.assertEqual(added['effective_limits']['school_logical_cap'], 5)
            self.assertEqual(added['effective_limits']['http_attempt_cap'], 6)
            self.assertEqual(added['deepseek_additional_calls'], 0)
            self.assertFalse(added['budget_reset'])
            self.assertFalse(added['training_eligible'])
            again = supplement.record_budget_addendum(
                store, manifest, 'r', additional_school_calls=2,
                approval_basis='fixture addendum')
            self.assertEqual(again['addendum_record_id'],
                             added['addendum_record_id'])
            rows = [row for row in store.records('raw')
                    if row.get('kind') == supplement.BUDGET_ADDENDUM_KIND]
            self.assertEqual(len(rows), 1)
            self.assertFalse(rows[0]['training_eligible'])

    def test_scoring_supplement_stops_on_http_429_without_fake_scores(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            for index in range(3):
                _candidate(store, index=index)
            manifest = {
                'model_guard': {'expected_school_model': 'qwen3.8-27b'},
                'budget_plan': {
                    'hard_caps': {'expected_school_logical_calls': 5,
                                  'overall_http_attempt_cap': 5,
                                  'post_stage_school_http': 5},
                    'deepseek_repair': {'max_calls': 10}},
                'stages': {'scoring_feedback': {'candidates': [{
                    'selector': {'source': 'lw_d_multi', 'task_id': 'task-1',
                                 'role': 'L2', 'call_kind': 'original'},
                    'expected_candidates': 3}]}},
            }
            calls = []

            def handler(request):
                calls.append(request)
                return httpx.Response(429, json={'error': 'rate limit'})

            teacher = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
                store=store, run_id='r', arm='LW-D', max_transport_retries=0)
            result = supplement.run_scoring_supplement(
                store, manifest, teacher, run_id='r',
                approved_manifests=[digest(manifest)], fixture_transport=True,
                max_format_retries=1)
            self.assertEqual(result['status'], 'STOPPED')
            self.assertIn('429', result['stop_reason'])
            self.assertEqual(len(calls), 1)
            self.assertEqual(result['scoring']['unprocessed_candidates'], 2)
            evaluations = [row for row in store.records('raw')
                           if row.get('kind') == 'role-soft-evaluation-4b']
            self.assertEqual(len(evaluations), 1)
            self.assertEqual(evaluations[0]['soft_evaluation_status'], 'UNKNOWN')
            self.assertEqual(evaluations[0]['scoring_failure']['code'],
                             runner.SCORING_FAILURE_CODE)
            self.assertIsNone(evaluations[0]['quality_aggregate']['mean'])
            attempt = [row for row in store.records('raw')
                       if row.get('kind') == 'trial7-scoring-attempt'][0]
            self.assertEqual(attempt['http_status'], 429)
            self.assertEqual(attempt['response_status'], 'SCORING_FAILED')
            self.assertEqual(len(TraceLedger(store).completed_calls('r')), 1)

    def test_role_supplement_stops_on_http_402_without_continuing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = Store(root / 'vault')
            store = Store(root / 'store')
            manifest = t7.build_trial7_manifest(vault)
            calls = []

            def handler(request):
                calls.append(request)
                return httpx.Response(402, json={'error': 'payment required'})

            teacher = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
                store=store, run_id='role-stop', arm='LW-D',
                max_transport_retries=0)
            result = supplement.run_role_supplement(
                store, manifest, teacher, run_id='role-stop',
                approved_manifests=[digest(manifest)],
                task_ids=['lw-t7:role-l0-reply', 'lw-t7:role-l0-delivery'],
                fixture_transport=True)
            self.assertEqual(result['status'], 'STOPPED')
            self.assertIn('402', result['stop_reason'])
            self.assertEqual(len(calls), 1)
            rows = result['results']['results']
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['status'], 'STOPPED')
            self.assertEqual(rows[0]['http_status'], 402)

    def test_two_candidate_feedback_loop_scores_after_reasoning_and_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = Store(root / 'vault')
            store = Store(root / 'store')
            manifest = t7.build_trial7_manifest(vault)
            real_row = next(
                row for row in manifest['task_families']['real_repo']['tasks']
                if row['condition'] == 'sufficient_information')
            record = vault.read(real_row['evaluator_ref'])
            task, oracle = record['task'], record['oracle']
            projection = copy.deepcopy(task['role_projections']['L2'])
            base_body = {
                'kind': 'bir_body', 'candidate_id': 'parent',
                'target': task['task_id'], 'function': projection['bcs']['function'],
                'body': [{'op': 'return', 'value': {'ref': projection['bcs']['symbols'][0]}}],
            }
            input_ref = store.artifact({
                'kind': 'layered-call-input', 'role': 'L2',
                'projection': projection,
                'role_definition': layered.role_definition('L2'),
                'session_policy': {'stateless': True, 'single_role': True}})
            raw_ref = store.artifact(base_body)
            parent_id = 'parent-real-repo-l2'
            store.append('raw', parent_id, dict(
                kind='lw-decision-candidate', candidate_id=parent_id,
                run_id='loop', task_id=task['task_id'], role='L2',
                invocation_id='parent-inv', attempt=1, call_kind='original',
                choice_index=0, parent_refs=[], input_ref=input_ref, raw_ref=raw_ref,
                raw_output=base_body, raw_withheld=False,
                validation={'status': 'VALID', 'honest_unknown': False},
                selected=True, training_eligible=False,
                evaluation=dict(status='UNSCORED'),
                admission=dict(status='NOT_ADMITTED', training_eligible=False)))

            def handler(request):
                body = json.loads(request.content)
                visible = json.loads(body['messages'][1]['content'])
                node = (visible.get('projection') or {}).get('node_id')
                if isinstance(node, str) and node.startswith(runner.SCORING_NODE_PREFIX):
                    return httpx.Response(200, json={
                        'model': 'qwen3.8-27b',
                        'usage': {'prompt_tokens': 10, 'completion_tokens': 5,
                                  'total_tokens': 15},
                        'choices': [{'message': {'content': canonical(_valid_ratings(3))}}]})
                first = copy.deepcopy(base_body)
                first['candidate_id'] = 'revised-a'
                second = copy.deepcopy(base_body)
                second['candidate_id'] = 'revised-b'
                return httpx.Response(200, json={
                    'model': 'qwen3.8-27b',
                    'usage': {'prompt_tokens': 30, 'completion_tokens': 20,
                              'total_tokens': 50},
                    'choices': [
                        {'message': {'content': canonical(first)}},
                        {'message': {'content': canonical(second)}}]})

            teacher = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
                store=store, run_id='loop', arm='LW-D', max_transport_retries=0)
            result = supplement.run_feedback_candidate_loop(
                store, manifest, teacher, run_id='loop',
                approved_manifests=[digest(manifest)],
                parent_candidate_id=parent_id, candidate_count=2,
                fixture_transport=True)
            self.assertEqual(len(result['generated_candidates']), 2)
            self.assertEqual(len(result['child_results']), 2)
            for child in result['child_results']:
                self.assertEqual(child['verification']['status'], 'PASS')
                self.assertEqual(child['evaluation']['soft_evaluation_status'], 'SCORED')
                self.assertIsNotNone(child['evaluation']['quality_mean'])
            self.assertEqual(result['usage_after']['school_logical_calls'], 4)
            self.assertEqual(
                len([row for row in store.records('raw')
                     if row.get('kind') == 'trial7-feedback-candidate-loop']), 1)


if __name__ == '__main__':
    unittest.main()
