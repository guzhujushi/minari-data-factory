"""Offline causal recovery checks; no model or network calls."""
import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.workspace_v012 import QueryRegistry, Workspace
from data_factory import bidirectional_recovery as recovery_mod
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



class LocalWorkspaceExecutor:
    """Minimal state-machine executor for partial invalidation fixtures."""

    name = 'local-workspace-fixture'
    mode = 'mock'

    def __init__(self):
        self.contracts = {key: {'inputs': [{'builtin': 'str'}], 'output': {'builtin': 'str'}}
                          for key in ('root', 'left', 'right')}
        self.versions = {}

    def fingerprint(self, key):
        return digest([key, self.versions.get(key, 0), self.contracts.get(key)])

    def bind(self, node, identifier):
        if identifier != 'str.strip':
            return dict(status='FAIL', reason='unknown fixture primitive')
        return dict(status='PASS', primitive=identifier,
                    dependency=self.fingerprint(node), reason='fixture compatibility')

    def prepare(self, node, proposed, nodes):
        used = [[step.get('binding_node', node), step['primitive']]
                for step in proposed['steps']]
        if any(identifier not in nodes[owner]['bindings']
               for owner, identifier in used):
            return dict(status='UNKNOWN', reason='fixture binding missing')
        return dict(status='PASS', payload=copy.deepcopy(proposed),
                    used_bindings=used, dependency=self.fingerprint(node),
                    reason='fixture staged implementation')

    def verify(self, node, implementation, obligations, facts=None):
        return dict(status='PASS', executed=True, obligations=list(obligations),
                    dependency=self.fingerprint(node), reason='fixture independent check',
                    cases=[])


def _workspace_plan():
    return dict(kind='primitives', steps=[
        dict(id='clean', primitive='str.strip', args=[{'input': 0}])],
        output={'step': 'clean'})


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


    # -- stage 1 complete matrix, independent L2 verification, workspace link,
    # -- delivery causal lineage, and negative controls -------------------------

    def _matrix_case(self, category, state):
        gap = self.gap()
        details = dict(task_id='matrix-' + category + '-' + state,
                       category=category,
                       missing='missing ' + category.lower(),
                       why='locked by ' + category.lower(),
                       expected_evidence='verified ' + category.lower() + ' evidence',
                       blocked='matrix node implementation',
                       cache_key='matrix-' + category + '-' + state,
                       revision='rev-1',
                       now=5)
        if category == 'USER_BUSINESS_DECISION':
            details.update(tool=None,
                           validate_observation=lambda value: value.get('decision') == 'smaller_first')
        else:
            details.update(tool='read_region',
                           arguments=dict(path='src/demo.py', start_line=1, end_line=2),
                           validate_observation=lambda value: value.get('marker') == category)
        if state == 'TEMPORARILY_MISSING':
            def timeout(_name, _arguments):
                raise TimeoutError('offline matrix timeout')
            self.runtime.l0_tools.call = timeout
        elif state == 'RECOVERABLE':
            if category == 'USER_BUSINESS_DECISION':
                details.update(user_answer={'decision': 'smaller_first'},
                               user_answer_source='operator-matrix')
            else:
                value = {'marker': category, 'category': category}
                self.runtime.cache_information(
                    details['cache_key'], value,
                    source='repo:matrix', revision='rev-1', verified=True,
                    verify_source=lambda item, source, revision, expected=value:
                        item == expected and source == 'repo:matrix' and revision == 'rev-1')
                details.update(tool=None)
        elif state == 'UNAVAILABLE':
            if category == 'USER_BUSINESS_DECISION':
                details.update(user_answer={'decision': 'other'},
                               user_answer_source='operator-matrix',
                               validate_observation=lambda value: value.get('decision') == 'smaller_first')
            else:
                details.update(tool='write_file', arguments={})
        elif state == 'ASK_USER':
            details.update(tool=None)
        else:  # pragma: no cover - guard
            raise AssertionError('unknown matrix state')
        if state == 'ASK_USER':
            details.update(tool=None)
        return self.runtime.request_information(gap, **details)

    def test_seven_categories_four_states_matrix_with_negative_controls(self):
        self.assertEqual(recovery_mod.CATEGORIES, frozenset({
            'REPOSITORY_FACT', 'INTERFACE_CONTRACT', 'PRIMITIVE', 'ENVIRONMENT',
            'USER_BUSINESS_DECISION', 'EVIDENCE_CONFLICT', 'CAPABILITY_PERMISSION'}))
        self.assertEqual(recovery_mod.STATES, frozenset({
            'TEMPORARILY_MISSING', 'RECOVERABLE', 'ASK_USER', 'UNAVAILABLE'}))
        seen = set()
        for category in sorted(recovery_mod.CATEGORIES):
            for state in sorted(recovery_mod.STATES):
                self.runtime = layered.LayeredRuntime(
                    self.producer, store=self.store,
                    run_id='matrix-' + category + '-' + state,
                    repo=self.repo, view='lw/0.1')
                outcome = self._matrix_case(category, state)
                self.assertIn(outcome['status'], recovery_mod.STATES)
                self.assertEqual(outcome['status'], state, (category, state, outcome))
                self.assertIs(outcome['training_eligible'], False)
                seen.add((category, outcome['status']))
                steps = [row.get('step') for row in self.store.records('raw')
                         if row.get('kind') == 'layered-information-recovery'
                         and row.get('run_id') == self.runtime.run_id]
                if state == 'RECOVERABLE':
                    self.assertIn('EVIDENCE_ACCEPTED', steps)
                    self.assertEqual(outcome['source'],
                                     'user' if category == 'USER_BUSINESS_DECISION' else 'cache')
                elif state == 'ASK_USER':
                    self.assertIn('ASK_USER', steps)
                elif state == 'TEMPORARILY_MISSING':
                    self.assertTrue({'TOOL_FAILED', 'ASK_USER_FAILED'} & set(steps), steps)
                elif state == 'UNAVAILABLE':
                    self.assertTrue({'TOOL_FAILED', 'EVIDENCE_REJECTED'} & set(steps), steps)
                # Negative control: a non-RECOVERABLE outcome never resumes a role.
                if outcome['status'] != 'RECOVERABLE':
                    with self.assertRaises(ValueError):
                        self.runtime.resume_information(outcome, self.l2_projection)
        self.assertEqual(seen, {(category, state) for category in recovery_mod.CATEGORIES
                                for state in recovery_mod.STATES})
        # Negative controls for public input boundaries.
        with self.assertRaises(ValueError):
            self.runtime.request_information(self.gap(), task_id='bad-cat', category='NOT_A_CATEGORY',
                missing='x', why='y', expected_evidence='z', blocked='b',
                cache_key='k', revision='r', tool=None)
        with self.assertRaises(ValueError):
            self.runtime.request_information(dict(self.gap(), kind='wrong'), task_id='bad-msg',
                category='REPOSITORY_FACT', missing='x', why='y', expected_evidence='z',
                blocked='b', cache_key='k', revision='r', tool=None)
        with self.assertRaises(ValueError):
            self.runtime.request_information(self.gap(), task_id='bad-max', category='REPOSITORY_FACT',
                missing='x', why='y', expected_evidence='z', blocked='b',
                cache_key='k', revision='r', tool=None, max_requests=0)

    def test_l2_new_evidence_independent_validation_and_negative_control(self):
        l1_initial = dict(kind='l1_formal_goal_contract', target='n1',
            goal={'statement': 'Increment an exact int', 'obligations': []},
            contract=dict(inputs=[dict(name='x', type={'builtin': 'int'})],
                          output={'builtin': 'int'},
                          requires=[dict(predicate='x is an exact int')],
                          ensures=[dict(predicate='result equals x + 1')],
                          effects=[]), holes=[])
        initial_bcs = lw.project_bcs(l1_initial, {'scope': 'fixture', 'profile': 'py312r3'})
        initial_projection = dict(
            node_id='n1', bcs=initial_bcs,
            symbol_scope=layered.external_symbol_scope([], evidence='task_signature'),
            candidates={})
        self.assertNotIn('ValueError', canonical(initial_projection))
        self.assertNotIn('bool', canonical(initial_projection))
        repo = {'src/contract.py': (
            'def increment(x):\n'
            '    """Return x + 1; reject bool x with ValueError."""\n'
            '    raise NotImplementedError("masked")\n')}
        runtime = layered.LayeredRuntime(self.producer, store=self.store,
                                         run_id='l2-recovery-run', repo=repo, view='lw/0.1')
        self.producer.output = self.gap('L2')['content']
        original = runtime.invoke('L2', initial_projection,
            trajectory_id='l2-original-traj', invocation_id='l2-original-call',
            task_id='l2-recovery-task')
        recovery = runtime.request_information(original, task_id='l2-recovery-task',
            category='REPOSITORY_FACT',
            missing='increment contract including bool rejection',
            why='L2 plan cannot know the exact validation contract',
            expected_evidence='repository contract lines',
            blocked='n1 L2 plan', cache_key='increment-contract', revision='rev-1',
            tool='read_region',
            arguments=dict(path='src/contract.py', start_line=1, end_line=3),
            validate_observation=lambda value: 'ValueError' in value.get('text', ''))
        self.assertEqual(recovery['status'], 'RECOVERABLE')
        self.assertEqual(recovery['source'], 'tool')
        l1_recovered = copy.deepcopy(l1_initial)
        l1_recovered['contract']['ensures'] = [
            dict(predicate='result equals x + 1'),
            dict(predicate='bool input raises ValueError')]
        recovered_bcs = lw.project_bcs(l1_recovered, {'scope': 'fixture', 'profile': 'py312r3'})
        recovered_projection = dict(
            node_id='n1', bcs=recovered_bcs,
            symbol_scope=layered.external_symbol_scope([], evidence='task_signature'),
            candidates={})
        self.assertIn('ValueError', canonical(recovered_projection))
        self.assertIn('bool', canonical(recovered_projection))
        self.producer.output = {
            'kind': lw.PLAN_KIND,
            'steps': [{
                'in': list(recovered_bcs['inputs']),
                'do': 'validate exact int, reject bool with ValueError, return x + 1',
                'out': 'result',
                'checks': list(recovered_bcs['ensures']),
            }],
            'return': 'result',
        }
        resumed = runtime.resume_information(recovery, recovered_projection,
            verify_result=lambda result: recovery_mod.verify_l2_plan(
                result, projection=recovered_projection,
                evidence=recovery['evidence'],
                required_terms=['ValueError', 'x + 1'], view='lw/0.1'))
        self.assertEqual(resumed['recovery_verification'], 'PASS')
        self.assertEqual(resumed['content']['kind'], lw.PLAN_KIND)
        # Negative control: a schema-valid plan that ignores the recovered
        # contract fails independent verification and is never reported PASS.
        runtime2 = layered.LayeredRuntime(self.producer, store=self.store,
                                          run_id='l2-negative-run', repo=repo, view='lw/0.1')
        self.producer.output = self.gap('L2')['content']
        original2 = runtime2.invoke('L2', initial_projection,
            trajectory_id='l2-neg-traj', invocation_id='l2-neg-call',
            task_id='l2-neg-task')
        recovery2 = runtime2.request_information(original2, task_id='l2-neg-task',
            category='REPOSITORY_FACT', missing='increment contract',
            why='plan needs contract', expected_evidence='repository contract lines',
            blocked='n1 plan', cache_key='increment-contract-neg', revision='rev-1',
            tool='read_region',
            arguments=dict(path='src/contract.py', start_line=1, end_line=3),
            validate_observation=lambda value: 'ValueError' in value.get('text', ''))
        self.assertEqual(recovery2['status'], 'RECOVERABLE')
        self.producer.output = {
            'kind': lw.PLAN_KIND,
            'steps': [{
                'in': list(recovered_bcs['inputs']),
                'do': 'return x + 1',
                'out': 'result',
                'checks': list(recovered_bcs['ensures']),
            }],
            'return': 'result',
        }
        failed = runtime2.resume_information(recovery2, recovered_projection,
            verify_result=lambda result: recovery_mod.verify_l2_plan(
                result, projection=recovered_projection,
                evidence=recovery2['evidence'],
                required_terms=['ValueError'], view='lw/0.1'))
        self.assertEqual(failed['recovery_verification'], 'FAIL')
        rows = [row for row in self.store.records('raw')
                if row.get('kind') == 'layered-information-recovery'
                and row.get('step') == 'RESUME_RESULT'
                and row.get('request_id') == recovery2['request_id']]
        self.assertEqual(rows[-1]['verification_status'], 'FAIL')

    def test_workspace_partial_invalidation_linked_to_recovery(self):
        executor = LocalWorkspaceExecutor()
        queries = QueryRegistry({
            'left-interface': dict(value={'limit': 10}, source='operator', revision='r1', status='PASS'),
            'right-interface': dict(value={'limit': 20}, source='operator', revision='r1', status='PASS'),
        })
        task = dict(target='root', description='Integrate two independent parts',
                    obligations=['root-rule'], unknowns=[], permissions=['left-interface', 'right-interface'],
                    catalog=[{'id': 'str.strip'}])
        w = Workspace(self.store, task, 'base-0', context={'used': 'full'},
                      executor=executor, queries=queries)

        def act(kind, params=None, target='root'):
            return w.apply(dict(version='workspace-0.1.2', action=kind, target=target,
                base_revision=w.state['revision'], params=params or {},
                obligations=w.state['nodes'][target]['obligations'], rationale='stage1 fixture'))

        self.assertEqual(act('DECOMPOSE', {'children': [
            dict(id='left', description='Left independent part', obligations=['root-rule']),
            dict(id='right', description='Right independent part', obligations=['root-rule'])]})['gate'], 'PASS')
        for name in ('left', 'right'):
            self.assertEqual(act('REQUIRE', {'query': name + '-interface'}, name)['gate'], 'PASS')
            self.assertEqual(act('BIND', {'primitive': 'str.strip'}, name)['gate'], 'PASS')
            self.assertEqual(act('IMPLEMENT', {'plan': _workspace_plan()}, name)['gate'], 'PASS')
            self.assertEqual(act('VERIFY', target=name)['gate'], 'PASS')
            self.assertEqual(act('CLOSE', target=name)['gate'], 'PASS')
        self.assertEqual(act('BIND', {'primitive': 'str.strip'})['gate'], 'PASS')
        self.assertEqual(act('IMPLEMENT', {'plan': _workspace_plan()})['gate'], 'PASS')
        self.assertEqual(act('VERIFY')['gate'], 'PASS')
        self.assertEqual(act('CLOSE')['terminal'], 'PASS')
        self.assertEqual(w.state['nodes']['right']['status'], 'CLOSED')
        # Recovery acquires a new verified left interface contract.
        runtime = layered.LayeredRuntime(self.producer, store=self.store,
                                         run_id='workspace-link-run', repo=self.repo)
        recovery = runtime.request_information(self.gap('L2'), task_id='workspace-task',
            category='INTERFACE_CONTRACT', missing='updated left interface',
            why='left contract revision changed', expected_evidence='operator contract',
            blocked='left integration', cache_key='left-interface-r2', revision='r2',
            tool=None, user_answer={'limit': 11}, user_answer_source='operator-workspace',
            validate_observation=lambda value: value.get('limit') == 11)
        self.assertEqual(recovery['status'], 'RECOVERABLE')
        new_value = copy.deepcopy(recovery['evidence']['value'])
        queries.sources['left-interface'] = dict(
            value=new_value, source='operator:recovered', revision='r2', status='PASS')
        w.refresh()
        self.assertEqual(w.state['nodes']['left']['verification']['status'], 'STALE')
        self.assertNotEqual(w.state['nodes']['left']['status'], 'CLOSED')
        self.assertEqual(w.state['nodes']['root']['verification']['status'], 'STALE')
        self.assertEqual(w.state['nodes']['right']['status'], 'CLOSED')
        self.assertEqual(w.state['nodes']['right']['verification']['status'], 'PASS')
        self.assertEqual(w.state['phase'], 'open')
        left_facts = [fact for fact in w.state['facts'].values()
                      if fact['query'] == 'left-interface']
        self.assertEqual(left_facts[-1]['value'], new_value)
        self.assertEqual(left_facts[-1]['revision'], 'r2')

    def test_end_to_end_delivery_causal_lineage_and_trace_association(self):
        self.producer.output = self.gap()['content']
        original = self.runtime.invoke('L2', self.l2_projection,
            trajectory_id='orig-e2e-traj', invocation_id='orig-e2e-call',
            task_id='task-e2e')
        recovery = self.runtime.request_information(original, task_id='task-e2e',
            category='REPOSITORY_FACT', missing='answer definition',
            why='return semantics unresolved', expected_evidence='repository source lines',
            blocked='n1 implementation', cache_key='e2e-answer', revision='rev-1',
            tool='read_region', arguments=dict(path='src/demo.py', start_line=1, end_line=2),
            validate_observation=lambda value: 'def answer' in value.get('text', ''))
        self.assertEqual(recovery['status'], 'RECOVERABLE')
        self.assertEqual(recovery['original_trajectory_id'], 'orig-e2e-traj')
        self.assertEqual(recovery['original_invocation_id'], 'orig-e2e-call')
        self.producer.output = self.l2_result
        resumed = self.runtime.resume_information(recovery, self.l2_projection,
            verify_result=lambda result: result['content'] == self.l2_result)
        self.assertEqual(resumed['recovery_verification'], 'PASS')
        l0_projection = dict(node_id='n1', request='Deliver the independently verified result',
                             constraints=['report verified result only'])
        self.producer.output = dict(kind='l0_final_delivery', target='n1',
            status='DELIVERED', summary='Verified L2 result',
            result='answer returns value unchanged', limitations=[])
        delivery = self.runtime.invoke('L0', l0_projection,
            trajectory_id='deliver-e2e-traj', invocation_id='deliver-e2e-call',
            task_id='task-e2e')
        delivery_record = self.runtime.record_information_delivery(
            delivery, task_id='task-e2e', node_id='n1', request_id=recovery['request_id'],
            verify_delivery=lambda message: message['content']['status'] == 'DELIVERED')
        self.assertEqual(delivery_record['delivery_verification'], 'PASS')
        lineage = self.runtime.inspect_information_lineage(
            request_id=recovery['request_id'], task_id='task-e2e', node_id='n1',
            delivery_ref=delivery_record['delivery_ref'])
        self.assertTrue(lineage['complete'], lineage)
        self.assertEqual(lineage['missing'], [])
        self.assertEqual(lineage['task_id'], 'task-e2e')
        self.assertEqual(lineage['node_id'], 'n1')
        self.assertEqual(lineage['evidence_ref'], recovery['evidence']['evidence_ref'])
        self.assertEqual(lineage['delivery_ref'], delivery_record['delivery_ref'])
        self.assertEqual(lineage['original_trajectory']['call_kind'], 'original')
        self.assertEqual(lineage['original_trajectory']['invocation_id'], 'orig-e2e-call')
        self.assertEqual(lineage['recovery_trajectory']['call_kind'], 'compensation')
        self.assertNotEqual(lineage['original_trajectory']['invocation_id'],
                            lineage['recovery_trajectory']['invocation_id'])
        self.assertIs(lineage['training_eligible'], False)
        # Negative controls: wrong task/node/request or unverified delivery.
        with self.assertRaises(ValueError):
            self.runtime.record_information_delivery(
                delivery, task_id='wrong-task', node_id='n1', request_id=recovery['request_id'])
        with self.assertRaises(ValueError):
            self.runtime.record_information_delivery(
                delivery, task_id='task-e2e', node_id='wrong-node', request_id=recovery['request_id'])
        self.assertFalse(self.runtime.inspect_information_lineage(
            request_id=recovery['request_id'], task_id='wrong-task')['complete'])
        # A recovered request without DELIVERY is not complete.
        recovery2 = self.runtime.request_information(self.gap(), task_id='task-no-delivery',
            category='REPOSITORY_FACT', missing='again', why='again', expected_evidence='again',
            blocked='n1', cache_key='e2e-second', revision='rev-1', tool='read_region',
            arguments=dict(path='src/demo.py', start_line=1, end_line=2),
            validate_observation=lambda value: 'def answer' in value.get('text', ''))
        self.producer.output = self.l2_result
        self.runtime.resume_information(recovery2, self.l2_projection,
            verify_result=lambda result: result['content'] == self.l2_result)
        partial = self.runtime.inspect_information_lineage(request_id=recovery2['request_id'])
        self.assertFalse(partial['complete'])
        self.assertIn('DELIVERY', partial['missing'])

    def test_l3_recovery_implementation_passes_independent_hidden_cases(self):
        source = 'def answer(value):\n    raise NotImplementedError\n'
        repo = {'src/demo.py': source,
                'src/spec.md': 'answer(value) returns value + 1 for exact int input.\n'}
        runtime = layered.LayeredRuntime(self.producer, store=self.store,
                                         run_id='l3-independent-run', repo=repo)
        initial_projection = dict(node_id='n1', task='Implement answer(value)',
                                  path='src/demo.py', region=dict(start_line=1, end_line=2))
        self.producer.output = self.gap('L3')['content']
        original = runtime.invoke('L3', initial_projection,
            trajectory_id='l3-orig-traj', invocation_id='l3-orig-call',
            task_id='l3-independent-task')
        recovery = runtime.request_information(original, task_id='l3-independent-task',
            category='REPOSITORY_FACT', missing='answer implementation detail',
            why='spec line absent from initial projection', expected_evidence='repository spec',
            blocked='n1 edit', cache_key='answer-spec', revision='rev-1',
            tool='read_region', arguments=dict(path='src/spec.md', start_line=1, end_line=1),
            validate_observation=lambda value: 'value + 1' in value.get('text', ''))
        self.assertEqual(recovery['status'], 'RECOVERABLE')
        resumed_projection = dict(initial_projection,
            task='Implement answer(value) per src/spec.md: returns value + 1 for exact int input.')
        self.producer.output = dict(kind='l3_local_edit', target='n1', path='src/demo.py',
            mode='patch', start_line=2, end_line=2,
            original='    raise NotImplementedError', replacement='    return value + 1')
        def run_hidden(root, context):
            namespace = {}
            exec(compile((root / 'src/demo.py').read_text(), 'src/demo.py', 'exec'), namespace)
            return namespace['answer'](1) == 2 and namespace['answer'](-3) == -2
        runner = layered.FixtureTestRunner([('increments', run_hidden)])

        def verify(result):
            checked = runtime.verify_l3(result, {'src/demo.py': source},
                test_runner=runner, projection=resumed_projection,
                trajectory_id='l3-verify-traj', attempt_id='l3-verify-1')
            return checked['status'] == 'PASS'

        resumed = runtime.resume_information(recovery, resumed_projection,
                                             verify_result=verify)
        self.assertEqual(resumed['recovery_verification'], 'PASS')
        verifications = [row for row in self.store.records('raw')
                         if row.get('kind') == 'layered-verification-result'
                         and row.get('target') == 'n1']
        self.assertTrue(verifications)
        self.assertEqual(verifications[-1]['status'], 'PASS')
        self.assertEqual(repo['src/demo.py'], source)  # original snapshot unchanged
        # Negative control: wrong implementation is rejected by hidden cases.
        runtime2 = layered.LayeredRuntime(self.producer, store=self.store,
                                          run_id='l3-negative-run', repo=repo)
        self.producer.output = self.gap('L3')['content']
        original2 = runtime2.invoke('L3', initial_projection,
            trajectory_id='l3-neg-traj', invocation_id='l3-neg-call',
            task_id='l3-negative-task')
        recovery2 = runtime2.request_information(original2, task_id='l3-negative-task',
            category='REPOSITORY_FACT', missing='answer spec', why='missing', expected_evidence='spec',
            blocked='n1', cache_key='answer-spec-neg', revision='rev-1', tool='read_region',
            arguments=dict(path='src/spec.md', start_line=1, end_line=1),
            validate_observation=lambda value: 'value + 1' in value.get('text', ''))
        self.producer.output = dict(kind='l3_local_edit', target='n1', path='src/demo.py',
            mode='patch', start_line=2, end_line=2,
            original='    raise NotImplementedError', replacement='    return value')
        failed = runtime2.resume_information(recovery2, resumed_projection,
            verify_result=lambda result: runtime2.verify_l3(result, {'src/demo.py': source},
                test_runner=runner, projection=resumed_projection,
                trajectory_id='l3-neg-verify', attempt_id='l3-neg-1')['status'] == 'PASS')
        self.assertEqual(failed['recovery_verification'], 'FAIL')

    def test_negative_controls_reject_untrusted_or_incomplete_recovery(self):
        # Untrusted cache record (generic verified=false) cannot be used.
        self.store.append('raw', recovery_mod._cache_record_id(['untrusted', 'rev-1']),
            dict(kind='layered-information-cache', key='untrusted', evidence_ref='0' * 64,
                 source='repo:bad', revision='rev-1', verified=False, expires_at=None,
                 training_eligible=False))
        outcome = self.request(cache_key='untrusted', tool=None)
        self.assertEqual(outcome['status'], 'ASK_USER')
        # Missing source, revision or verification on cache write is rejected.
        with self.assertRaises(ValueError):
            self.runtime.cache_information('key', {'v': 1}, source='', revision='r',
                                           verified=True, verify_source=lambda *a: True)
        with self.assertRaises(ValueError):
            self.runtime.cache_information('key', {'v': 1}, source='s', revision='',
                                           verified=True, verify_source=lambda *a: True)
        with self.assertRaises(ValueError):
            self.runtime.cache_information('key', {'v': 1}, source='s', revision='r',
                                           verified=True, verify_source=lambda *a: False)
        with self.assertRaises(ValueError):
            self.runtime.request_information(self.gap(), task_id='t', category='REPOSITORY_FACT',
                missing='x', why='y', expected_evidence='z', blocked='b',
                cache_key='k', revision='r', user_answer={'a': 1}, validate_observation=lambda v: True)
        unchecked = self.runtime.request_information(self.gap(), task_id='unchecked',
            category='REPOSITORY_FACT', missing='x', why='y', expected_evidence='z',
            blocked='b', cache_key='unchecked', revision='r', tool='read_region',
            arguments=dict(path='src/demo.py', start_line=1, end_line=2),
            validate_observation=None)
        self.assertEqual(unchecked['status'], 'UNAVAILABLE')
        self.assertEqual(unchecked['reason'], 'UNVERIFIED_OR_IRRELEVANT')
        # A non-gap L2 output cannot enter recovery.
        message = dict(self.gap())
        message['content'] = copy.deepcopy(self.l2_result)
        with self.assertRaises(ValueError):
            self.runtime.request_information(message, task_id='t', category='REPOSITORY_FACT',
                missing='x', why='y', expected_evidence='z', blocked='b',
                cache_key='k', revision='r', tool=None)
        # A wrong-node resume is rejected after verified recovery.
        recovery = self.request()
        with self.assertRaises(ValueError):
            self.runtime.resume_information(recovery, dict(self.l2_projection, node_id='other'))
        # Tool timeout/unknown and unrelated/untrusted observations never resume.
        def timeout(_name, _args):
            raise TimeoutError('offline timeout')
        self.runtime.l0_tools.call = timeout
        missing = self.request(cache_key='timeout-again')
        self.assertEqual(missing['status'], 'TEMPORARILY_MISSING')


if __name__ == '__main__':
    unittest.main()
