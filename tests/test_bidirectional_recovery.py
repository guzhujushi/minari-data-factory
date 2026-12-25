"""Offline causal recovery checks; no model or network calls."""
import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_factory.common.storage import Store
from data_factory import layered_harness as layered
from data_factory import lightweight as lw


class Producer:
    mode = 'offline-fixture'

    def __init__(self, output):
        self.output = output
        self.requests = []

    def propose(self, request):
        self.requests.append(copy.deepcopy(request))
        return dict(data=copy.deepcopy(self.output), transport='offline-fixture')


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'store')
        self.repo = {'src/demo.py': 'def answer(value):\n    return value\n'}
        self.l2_projection = dict(node_id='n1', task='Return value',
                                  bcs=dict(function='answer', symbols=['fn:answer/sym:value']))
        self.l2_result = dict(kind='bir_body', candidate_id='c1', target='n1',
                              function='answer', body=[dict(op='return',
                              value=dict(ref='fn:answer/sym:value'))])
        self.producer = Producer(self.l2_result)
        self.runtime = layered.LayeredRuntime(self.producer, store=self.store,
                                               run_id='run-1', repo=self.repo)

    def gap(self, role='L2'):
        content = dict(kind=role.lower() + '_need_context', target='n1',
                       status='UNKNOWN', gap=dict(
                           category='INFORMATION' if role == 'L2' else 'CONTEXT',
                           description='Need repository definition',
                           missing=['src/demo.py definition'], needed_from='L0'))
        return dict(kind='layered_role_message', role=role, node_id='n1',
                    content=content, training_eligible=False)

    def request(self, **changes):
        details = dict(task_id='task-1', category='REPOSITORY_FACT',
                       missing='definition of answer', why='return semantics unresolved',
                       expected_evidence='repository source lines',
                       blocked='n1 implementation', cache_key='answer-definition',
                       revision='rev-1', tool='read_region',
                       arguments=dict(path='src/demo.py', start_line=1, end_line=2),
                       validate_observation=lambda value: value.get('path') == 'src/demo.py'
                           and 'def answer' in value.get('text', ''))
        details.update(changes)
        return self.runtime.request_information(self.gap(), **details)

    def test_cache_hit_and_original_node_resume(self):
        self.runtime.cache_information('answer-definition',
            dict(path='src/demo.py', text='def answer(value):'),
            source='repo:rev-1', revision='rev-1', verified=True,
            verify_source=lambda value, source, rev: value['text'] == 'def answer(value):'
                and source == 'repo:rev-1' and rev == 'rev-1')
        recovery = self.request(tool=None)
        self.assertEqual(recovery['source'], 'cache')
        result = self.runtime.resume_information(recovery, self.l2_projection)
        self.assertEqual(result['content']['kind'], 'bir_body')
        self.assertEqual(result['node_id'], 'n1')
        self.assertIs(result['training_eligible'], False)
        steps = [r['step'] for r in self.store.records('raw')
                 if r.get('kind') == 'layered-information-recovery']
        self.assertTrue({'REQUEST', 'CACHE_LOOKUP', 'EVIDENCE_ACCEPTED',
                         'RESUME', 'RESUME_RESULT'} <= set(steps))
        self.assertEqual(len(self.producer.requests), 1)

    def test_cache_miss_uses_real_l0_tool_observation(self):
        recovery = self.request()
        self.assertEqual(recovery['source'], 'tool')
        self.assertIn('def answer', recovery['evidence']['value']['text'])
        self.assertEqual(self.store.read(recovery['evidence']['evidence_ref']),
                         recovery['evidence']['value'])
        self.runtime.resume_information(recovery, self.l2_projection)
        self.assertEqual(len(self.producer.requests), 1)

    def test_missing_tool_asks_user_and_answer_resumes(self):
        pending = self.request(tool=None)
        self.assertEqual(pending['status'], 'ASK_USER')
        asks = [row for row in self.store.records('raw')
                if row.get('kind') == 'layered-information-tool'
                and self.store.read(row['observation_ref']).get('tool') == 'ask_user']
        self.assertEqual(len(asks), 1)
        self.assertEqual(len(self.producer.requests), 0)
        recovered = self.request(tool=None, user_answer={'choice': 'return value'},
                                 user_answer_source='operator-fixture',
                                 validate_observation=lambda value: value == {'choice': 'return value'})
        self.assertEqual(recovered['source'], 'user')
        self.runtime.resume_information(recovered, self.l2_projection)
        self.assertEqual(len(self.producer.requests), 1)

    def test_user_decision_requires_answer(self):
        pending = self.request(category='USER_BUSINESS_DECISION', tool='read_region')
        self.assertEqual(pending['status'], 'ASK_USER')

    def test_l3_can_request_and_resume_original_node(self):
        message = self.gap('L3')
        recovery = self.runtime.request_information(message, task_id='t-l3',
            category='INTERFACE_CONTRACT', missing='answer signature', why='patch needs signature',
            expected_evidence='repository source', blocked='n1 edit',
            cache_key='signature', revision='rev-1', tool='read_region',
            arguments=dict(path='src/demo.py', start_line=1, end_line=1),
            validate_observation=lambda value: 'def answer(value)' in value.get('text', ''))
        self.assertEqual(recovery['status'], 'RECOVERABLE')
        self.producer.output = dict(kind='l3_local_edit', target='n1',
            path='src/demo.py', mode='patch', start_line=2, end_line=2,
            original='    return value', replacement='    return value')
        projection = dict(node_id='n1', task='Return value', path='src/demo.py',
                          region=dict(start_line=2, end_line=2))
        result = self.runtime.resume_information(recovery, projection)
        self.assertEqual(result['content']['kind'], 'l3_local_edit')

    def test_cache_expiry_revision_and_conflict_do_not_resume(self):
        self.runtime.cache_information('answer-definition', {'text': 'old'},
            source='repo:rev-1', revision='rev-1', verified=True, expires_at=10,
            verify_source=lambda value, source, rev: value == {'text': 'old'})
        recovery = self.request(now=10)
        self.assertEqual(recovery['source'], 'tool')
        self.assertEqual(self.request(revision='rev-2')['source'], 'tool')
        with self.assertRaises(ValueError):
            self.runtime.cache_information('answer-definition', {'text': 'conflict'},
                source='repo:rev-1', revision='rev-1', verified=True, expires_at=10,
                verify_source=lambda value, source, rev: value == {'text': 'conflict'})

    def test_bad_tool_permission_irrelevance_and_budget(self):
        self.assertEqual(self.request(tool='write_file')['status'], 'UNAVAILABLE')
        self.assertEqual(self.request(validate_observation=lambda value: False)['reason'],
                         'UNVERIFIED_OR_IRRELEVANT')
        for index in range(2):
            self.request(cache_key='other-' + str(index), tool=None, max_requests=3)
        stopped = self.request(cache_key='fourth', tool=None, max_requests=3)
        self.assertEqual(stopped['reason'], 'REQUEST_BUDGET_EXHAUSTED')
        self.assertEqual(len(self.producer.requests), 0)

    def test_temporary_tool_failure_is_unknown_and_not_resumed(self):
        def timeout(_name, _arguments):
            raise TimeoutError('offline fixture timeout')
        self.runtime.l0_tools.call = timeout
        outcome = self.request()
        self.assertEqual(outcome['status'], 'TEMPORARILY_MISSING')
        self.assertEqual(outcome['reason'], 'TOOL_FAILED')
        self.assertEqual(len(self.producer.requests), 0)

    def test_independent_resume_failure_is_recorded(self):
        recovery = self.request()
        result = self.runtime.resume_information(recovery, self.l2_projection,
            verify_result=lambda output: False)
        self.assertEqual(result['recovery_verification'], 'FAIL')
        entries = [row for row in self.store.records('raw')
                   if row.get('kind') == 'layered-information-recovery'
                   and row.get('step') == 'RESUME_RESULT']
        self.assertEqual(entries[0]['verification_status'], 'FAIL')

    def test_repeated_tool_request_reuses_observation(self):
        first = self.request()
        second = self.request()
        self.assertEqual(first['evidence']['evidence_ref'], second['evidence']['evidence_ref'])
        self.assertEqual(second['source'], 'cache')
        tool_rows = [r for r in self.store.records('raw')
                     if r.get('kind') == 'layered-information-tool']
        self.assertEqual(len(tool_rows), 1)

    def test_unverified_cache_and_wrong_resume_node_rejected(self):
        with self.assertRaises(ValueError):
            self.runtime.cache_information('key', {'value': 1}, source='fixture',
                                           revision='rev-1', verified=False)
        with self.assertRaises(ValueError):
            self.runtime.cache_information('key', {'value': 1}, source='fixture',
                                           revision='rev-1', verified=True)
        recovery = self.request()
        with self.assertRaises(ValueError):
            self.runtime.resume_information(recovery, dict(self.l2_projection, node_id='other'))

    def test_original_and_recovery_calls_have_separate_trace_and_cycle_stop(self):
        self.producer.output = self.gap()['content']
        original = self.runtime.invoke('L2', self.l2_projection,
                                       trajectory_id='original-t1',
                                       invocation_id='original-call-t1',
                                       task_id='task-1')
        self.producer.output = self.l2_result
        recovered = self.runtime.request_information(original,
            task_id='task-1', category='REPOSITORY_FACT',
            missing='definition of answer', why='return semantics unresolved',
            expected_evidence='repository source lines', blocked='n1 implementation',
            cache_key='answer-definition', revision='rev-1', tool='read_region',
            arguments=dict(path='src/demo.py', start_line=1, end_line=2),
            validate_observation=lambda value: 'def answer' in value.get('text', ''))
        result = self.runtime.resume_information(recovered, self.l2_projection,
            verify_result=lambda output: output['content'] == self.l2_result)
        self.assertEqual(result['recovery_verification'], 'PASS')
        self.assertEqual(self.request()['status'], 'UNAVAILABLE')
        traces = [row for row in self.store.records('raw')
                  if row.get('kind') == 'layered-role-trajectory'
                  and row.get('invocation_id') in {'original-call-t1',
                                                   'resume:' + recovered['request_id']}]
        self.assertEqual(len(traces), 2)
        self.assertEqual({row['call_kind'] for row in traces}, {'original', 'compensation'})
        self.assertEqual(self.request()['reason'], 'REPEATED_AFTER_RESUME')

    def test_cached_irrelevant_evidence_is_rejected(self):
        self.runtime.cache_information('answer-definition', {'text': 'unrelated'},
            source='repo:rev-1', revision='rev-1', verified=True,
            verify_source=lambda value, source, rev: value == {'text': 'unrelated'})
        outcome = self.request(tool=None)
        self.assertEqual(outcome['status'], 'ASK_USER')

    def test_final_delivery_uses_existing_l0_schema(self):
        projection = dict(node_id='n1', request='Deliver verified result')
        self.producer.output = dict(kind='l0_final_delivery', target='n1',
            status='DELIVERED', summary='Verified result', result='Return value',
            limitations=[])
        result = self.runtime.invoke('L0', projection, task_id='task-1')
        self.assertEqual(result['content']['kind'], 'l0_final_delivery')
        self.assertIs(result['training_eligible'], False)

    def test_lw01_l2_gap_uses_frozen_projection_and_recovers(self):
        l1 = dict(kind='l1_formal_goal_contract', target='n1',
                  goal={'statement': 'Return value'},
                  contract=dict(inputs=[dict(name='value', type={'builtin': 'int'})],
                                output={'builtin': 'int'}, requires=[],
                                ensures=[dict(predicate='result equals value')], effects=[]),
                  holes=[])
        projection = dict(node_id='n1',
                          bcs=lw.project_bcs(l1, {'scope': 'fixture', 'profile': 'py312r3'}),
                          symbol_scope=layered.external_symbol_scope([], evidence='task_signature'),
                          candidates={})
        runtime = layered.LayeredRuntime(self.producer, store=self.store,
                                         run_id='lw-run', repo=self.repo, view='lw/0.1')
        self.producer.output = self.gap()['content']
        original = runtime.invoke('L2', projection, trajectory_id='lw-original',
                                  invocation_id='lw-original-call', task_id='lw-task')
        recovery = runtime.request_information(original, task_id='lw-task',
            category='REPOSITORY_FACT', missing='answer definition',
            why='plan depends on return semantics', expected_evidence='source lines',
            blocked='n1 plan', cache_key='lw-answer', revision='rev-1',
            tool='read_region', arguments=dict(path='src/demo.py',
                                               start_line=1, end_line=2),
            validate_observation=lambda value: 'def answer' in value.get('text', ''))
        self.assertEqual(recovery['status'], 'RECOVERABLE')
        self.producer.output = dict(kind='bir_body', candidate_id='lw-c1',
            target='n1', function='answer', body=[dict(op='return', value=dict(const=1))])
        resumed = runtime.resume_information(recovery, projection,
            verify_result=lambda result: result['content']['kind'] == 'bir_body')
        self.assertEqual(resumed['view'], 'lw/0.1')
        self.assertEqual(resumed['recovery_verification'], 'PASS')

    def test_evidence_mode_requires_registered_runtime_event(self):
        runtime = layered.LayeredRuntime(self.producer, store=self.store,
            run_id='evidence-run', repo=self.repo, routing_mode='evidence')
        message = self.gap()
        details = dict(task_id='evidence-task', category='REPOSITORY_FACT',
            missing='answer definition', why='semantics unknown',
            expected_evidence='source lines', blocked='n1 plan',
            cache_key='evidence-answer', revision='rev-1', tool='read_region',
            arguments=dict(path='src/demo.py', start_line=1, end_line=2),
            validate_observation=lambda value: 'def answer' in value.get('text', ''))
        with self.assertRaises(PermissionError):
            runtime.request_information(message, **details)
        event = dict(origin='n1', node='n1', resume='n1', to='L1',
            category='MISSING_FACT', reason='missingFact', blocked=True,
            refs=['fixture:src/demo.py'], rules=[], route='FETCH')
        message['trusted_event_id'] = runtime.register_trusted_event(
            event, message['content'], context={'node_id': 'n1'})
        recovery = runtime.request_information(message, **details)
        self.assertEqual(recovery['status'], 'RECOVERABLE')


if __name__ == '__main__':
    unittest.main()
