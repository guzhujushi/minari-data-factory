"""Offline multi-candidate retention and single-candidate counterexample."""
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from data_factory import layered_harness as layered
from data_factory import l2_ndt_experiment as ndt
from data_factory import l2_ablation as ablation
from data_factory import lightweight as lw
from data_factory import lw_d_batch as lwb
from data_factory.candidate_history import extract_candidate_history
from data_factory.common.schema import canonical
from data_factory.common.storage import Store
from data_factory.trace_ledger import TraceLedger
from data_factory.teacher_batch import run_batch
from tests.test_lw_d_trial10_prep import (
    TEST_ENV, _l1_contract, _l1_gap, _l2_plan, _l3_edit,
    _single_manifest, _trial_jobs,
)


def _projection(node):
    return dict(node_id=node, task='Return the provided value',
                constraints=['no mutation'], context='local node context')


def _message(node, statement='Return the provided value unchanged'):
    return dict(
        kind='l1_formal_goal_contract', target=node,
        goal=dict(statement=statement, obligations=['root']),
        contract=dict(
            inputs=[dict(name='value', type=dict(builtin='str'))],
            output=dict(builtin='str'),
            requires=[dict(predicate='value is a valid string')],
            ensures=[dict(predicate='result equals value')],
            effects=[]), holes=[])


def _unknown_message(node):
    return dict(
        kind='l1_formal_goal_contract', target=node,
        goal=dict(statement='Compute the node result'),
        contract=dict(
            inputs=[dict(name='value', type=dict(hole='H1'))],
            output=dict(hole='H2'), requires=[dict(hole='H3')],
            ensures=[dict(hole='H4')], effects=[dict(hole='H5')]),
        holes=[
            dict(id='H1', kind='input', description='Exact input type',
                 question='Which input type?', blocking=True),
            dict(id='H2', kind='output', description='Exact output type',
                 question='Which output type?', blocking=True),
            dict(id='H3', kind='precondition', description='Exact precondition',
                 blocking=False),
            dict(id='H4', kind='postcondition', description='Exact postcondition',
                 blocking=True),
            dict(id='H5', kind='effect', description='Effect declaration',
                 acceptance='Must be explicit', blocking=False)])


class FixtureProducer:
    provider = 'fixture'
    model = 'fixture-model'
    mode = 'offline-fixture'

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def propose(self, _request):
        self.calls += 1
        return copy.deepcopy(self.responses.pop(0))


class MultiCandidate4ATests(unittest.TestCase):
    def test_all_choices_survive_validation_selection_and_ledger_replay(self):
        node = 'state-a'
        good = _message(node)
        alternative = _message(node, 'Return a distinct valid value')
        producer = FixtureProducer([dict(
            data='{}', transport='offline-fixture', usage={'total_tokens': 9},
            sampling={'candidate_count': 3, 'temperature': 0.7},
            candidates=[dict(content='{}', finish_reason='stop'),
                        dict(content=canonical(good), finish_reason='stop'),
                        dict(content=canonical(alternative), finish_reason='stop')])])
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            ledger = TraceLedger(store)
            invoker = layered.StatelessRoleInvoker(
                producer, store=store, run_id='multi-test', ledger=ledger,
                repair_adapter=False)
            kwargs = dict(run_id='multi-test', task_id=node, attempt=1,
                          invocation_id='decision-a')
            output = invoker.invoke('L1', _projection(node), **kwargs)
            self.assertEqual(output['content']['goal']['statement'],
                             good['goal']['statement'])
            candidates = sorted((r for r in store.records('raw')
                                 if isinstance(r, dict) and r.get('kind') == 'lw-decision-candidate'),
                                key=lambda row: row['choice_index'])
            self.assertEqual(len(candidates), 3)
            self.assertEqual([r['validation']['status'] for r in candidates],
                             ['REJECTED', 'VALID', 'VALID'])
            self.assertEqual(sum(r['selected'] for r in candidates), 1)
            self.assertEqual(candidates[2]['raw_output'], canonical(alternative))
            self.assertTrue(all(r['training_eligible'] is False and
                                r['negative_control'] is False and
                                r['evaluation']['status'] == 'UNSCORED'
                                for r in candidates))
            call = ledger.completed_calls('multi-test')[0]
            self.assertEqual(call['candidate_count'], 3)
            self.assertEqual(call['selected_candidate_id'], candidates[1]['candidate_id'])
            self.assertEqual(store.read(call['candidate_batch_ref'])['model_request_count'], 1)
            replay = invoker.invoke('L1', _projection(node), **kwargs)
            self.assertEqual(replay['content'], output['content'])
            self.assertEqual(producer.calls, 1)

    def test_single_candidate_keeps_existing_path(self):
        node = 'state-b'
        producer = FixtureProducer([dict(data=_message(node), transport='offline-fixture',
                                         usage={'total_tokens': 0})])
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            invoker = layered.StatelessRoleInvoker(
                producer, store=store, run_id='single-test',
                ledger=TraceLedger(store), repair_adapter=False)
            output = invoker.invoke('L1', _projection(node), task_id=node,
                                    invocation_id='decision-b')
            self.assertEqual(output['content']['target'], node)
            self.assertFalse(any(r.get('kind') == 'lw-decision-candidate'
                                 for r in store.records('raw') if isinstance(r, dict)))

    def test_honest_unknown_stays_unscored_and_not_negative(self):
        node = 'node-1'
        unknown = _unknown_message(node)
        producer = FixtureProducer([dict(
            data=canonical(unknown), transport='offline-fixture',
            sampling={'candidate_count': 2},
            candidates=[dict(content=canonical(unknown)),
                        dict(content=canonical(_message(node)))])])
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            invoker = layered.StatelessRoleInvoker(
                producer, store=store, run_id='unknown-test',
                ledger=TraceLedger(store), repair_adapter=False)
            result = invoker.invoke('L1', _projection(node), task_id=node,
                                    invocation_id='unknown-decision')
            self.assertEqual(result['content']['kind'], 'l1_formal_goal_contract')
            rows = [row for row in store.records('raw')
                    if isinstance(row, dict) and row.get('kind') == 'lw-decision-candidate']
            self.assertEqual(len(rows), 2)
            self.assertTrue(any(row['validation'].get('honest_unknown') is True
                                for row in rows))
            self.assertFalse(any(row['negative_control'] for row in rows))
            self.assertTrue(all(row['evaluation']['status'] == 'UNSCORED'
                                for row in rows))

    def test_exact_state_policy_sends_n_only_for_named_state(self):
        bodies = []

        def handler(request):
            body = json.loads(request.content)
            bodies.append(body)
            node = json.loads(body['messages'][1]['content'])['projection']['node_id']
            return httpx.Response(200, json={
                'choices': [{'message': {'content': canonical(_message(node))}}
                            for _ in range(body.get('n', 1))],
                'usage': {'total_tokens': 10}})

        with TemporaryDirectory() as tmp:
            producer = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                provider_name='university', store=Store(Path(tmp)),
                max_transport_retries=0)
            producer.configure_decision_sampling({
                'state-a:L1:initial': dict(candidate_count=2, temperature=0.6,
                                           top_p=0.8, seed=13)})
            invoker = layered.StatelessRoleInvoker(producer, repair_adapter=False)
            first = producer.propose(invoker.build_request('L1', _projection('state-a')))
            second = producer.propose(invoker.build_request('L1', _projection('state-b')))
            self.assertEqual(len(first['candidates']), 2)
            self.assertNotIn('candidates', second)
            self.assertEqual(bodies[0]['n'], 2)
            self.assertEqual(bodies[0]['temperature'], 0.6)
            self.assertEqual(bodies[0]['top_p'], 0.8)
            self.assertEqual(bodies[0]['seed'], 13)
            self.assertNotIn('n', bodies[1])
            self.assertEqual(bodies[1]['temperature'], 0)

    def test_failed_multi_request_keeps_mode_in_ledger(self):
        def handler(_request):
            return httpx.Response(503)

        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            producer = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                provider_name='university', store=store,
                max_transport_retries=0)
            producer.configure_decision_sampling({
                'state-a:L1:initial': dict(candidate_count=2, temperature=0.5)})
            ledger = TraceLedger(store)
            invoker = layered.StatelessRoleInvoker(
                producer, store=store, run_id='failed-multi', ledger=ledger,
                repair_adapter=False)
            with self.assertRaises(Exception):
                invoker.invoke('L1', _projection('state-a'), task_id='state-a',
                               invocation_id='failed-decision')
            call = ledger.completed_calls('failed-multi')[0]
            self.assertEqual(call['sampling']['candidate_count'], 2)
            self.assertEqual(call['sampling']['temperature'], 0.5)
            self.assertEqual(call['status'], 'INFRASTRUCTURE_ERROR')

    def test_proposals_and_distinct_state_variants_remain_separate(self):
        content = dict(kind='l2_behavior_plan',
                       steps=[dict(kind='primitive_ref', state='ready', variant='v1',
                                   when='input > 0', effects=['read']),
                              dict(kind='primitive_ref', state='paused', variant='v2',
                                   when='input <= 0', effects=['write'])],
                       proposals=[dict(name='new_capability', effect='read')])
        history = extract_candidate_history('L2', content)
        self.assertEqual(len(history['primitive_steps']), 2)
        self.assertEqual(history['primitive_steps'][0]['variant'], 'v1')
        self.assertEqual(history['primitive_steps'][1]['variant'], 'v2')
        self.assertEqual(history['primitive_proposals'][0]['review_status'],
                         'PROPOSED_UNREVIEWED')
        self.assertFalse(history['primitive_proposals'][0]['installation_authorized'])

    def test_batch_policy_and_call_counts_with_unselected_outputs(self):
        job_id = 'lw-t10:status_rank-l1-gap'
        job = _trial_jobs()[job_id]['private']
        source = job['recovery_sources'][0]
        requests = []

        def handler(request):
            body = json.loads(request.content)
            requests.append(body)
            visible = json.loads(body['messages'][1]['content'])
            role = visible['role']['id']
            projection = visible['projection']
            if role == 'L1':
                if source['evidence_term'] not in canonical(projection):
                    content = _l1_gap(job, '缺少仓库策略契约 status rank policy')
                else:
                    content = _l1_contract(job, source['evidence_clause'],
                                           source['evidence_term'])
            elif role == 'L2':
                content = _l2_plan(projection, None)
            else:
                content = _l3_edit(projection, job['full_reference'])
            choices = [{'message': {'content': canonical(content)}}]
            if role == 'L2':
                self.assertEqual(body['n'], 3)
                alternative = copy.deepcopy(content)
                alternative['steps'][0]['do'] += ' Keep the same constraints.'
                choices = [{'message': {'content': '{}'}},
                           {'message': {'content': canonical(content)}},
                           {'message': {'content': canonical(alternative)}}]
            return httpx.Response(200, json={
                'choices': choices,
                'usage': {'prompt_tokens': 10, 'completion_tokens': 12,
                          'total_tokens': 22}})

        with TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, job_id)
            budget = ablation.AblationBudget(
                40, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(40),
                repair_limit=0)
            school = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                budget=budget, provider_name='university',
                view=lw.LIGHTWEIGHT_VIEW, max_transport_retries=0,
                store=store, run_id='multi-batch', arm=lwb.ARM)
            result = run_batch(
                store, vault, manifest, run_id='multi-batch',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 0,
                                'expected_school_model': 'qwen3.8-27b',
                                'decision_sampling': {
                                    '%s:L2:initial' % job_id:
                                        {'candidate_count': 3, 'temperature': 0.65}}},
                teacher=school, approved_manifests=[lwb.digest(manifest)],
                fixture_transport=True)
            self.assertEqual(result['jobs'][0]['status'], 'PASS',
                             store.read(result['jobs'][0]['result_ref']))
            self.assertEqual(result['model_calls_by_sampling_mode']['best_of_n'],
                             {'logical_calls': 1, 'returned_candidates': 3})
            self.assertGreaterEqual(
                result['model_calls_by_sampling_mode']['single_candidate']['logical_calls'], 3)
            self.assertEqual(sum(body.get('n') == 3 for body in requests), 1)
            candidates = sorted((row for row in store.records('raw')
                                 if isinstance(row, dict) and row.get('kind') == 'lw-decision-candidate'),
                                key=lambda row: row['choice_index'])
            self.assertEqual(len(candidates), 3)
            self.assertFalse(candidates[2]['selected'])
            self.assertEqual(candidates[2]['validation']['status'], 'VALID',
                             candidates[2]['validation'])
            self.assertIs(candidates[2]['admission']['training_eligible'], False)
