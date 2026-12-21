"""Offline acceptance for persistent TRACE calls, token ledger and four-way routing.

Every provider interaction is a local fixture or httpx.MockTransport.  No real
model, credential, network request, Workspace mutation or training export is
created here.
"""
import copy
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from data_factory import layered_contrast as contrast
from data_factory import layered_contrast_expand as expand
from data_factory import layered_harness as layered
from data_factory.common.client import provider_model
from data_factory.common.schema import ROOT, SchemaError, canonical
from data_factory.common.storage import Store
from data_factory.repair_wiring import RepairBridge
from data_factory.trace_ledger import (
    FAILURE_BUSINESS_SEMANTIC,
    FAILURE_ENVIRONMENT_INFRASTRUCTURE,
    FAILURE_SCHEMA_FORMAT,
    FAILURE_UNKNOWN_INSUFFICIENT_INFO,
    ROUTE_ENVIRONMENT_REPORT_ONLY,
    ROUTE_REPAIR_BUSINESS,
    ROUTE_REPAIR_FORMAT,
    ROUTE_UPWARD_NO_REPAIR,
    TraceLedger,
    classify_failure,
    normalize_token_usage,
)

ENV = {
    'UNIVERSITY_API_KEY': 'sk-UNIV_TRACE_FIXTURE_KEY_1234567890',
    'UNIVERSITY_BASE_URL': 'https://university-fixture.invalid/v1',
    'DEEPSEEK_API_KEY': 'sk-DEEPSEEK_TRACE_FIXTURE_KEY_1234567890',
    'DEEPSEEK_BASE_URL': 'https://deepseek-fixture.invalid/v1',
    'DEEPSEEK_MODEL': 'deepseek-fixture-repair',
}
FULL_USAGE = {'prompt_tokens': 11, 'completion_tokens': 7, 'total_tokens': 18}
_MISSING = object()


def _response(content, usage=_MISSING):
    if not isinstance(content, str):
        content = canonical(content)
    payload = {
        'model': 'fixture-model',
        'choices': [{'finish_reason': 'stop', 'message': {'content': content}}],
    }
    if usage is not _MISSING:
        payload['usage'] = copy.deepcopy(usage)
    return httpx.Response(200, json=payload)


def _decode(request):
    body = json.loads(request.content)
    visible = json.loads(body['messages'][1]['content'])
    return body, visible


def _l1_valid(projection):
    return {
        'kind': 'l1_formal_goal_contract', 'target': projection['node_id'],
        'goal': {'statement': 'Return the value unchanged', 'obligations': ['root']},
        'contract': {
            'inputs': [{'name': 'value', 'type': {'builtin': 'str'}}],
            'output': {'builtin': 'str'},
            'requires': [{'predicate': 'value is a valid string'}],
            'ensures': [{'predicate': 'result equals value'}],
            'effects': [],
        },
        'holes': [],
    }


def _l2_valid(projection):
    return {
        'kind': 'bir_body', 'candidate_id': 'candidate-1',
        'target': projection['node_id'], 'function': projection['bcs']['function'],
        'body': [{'op': 'return', 'value': {'const': 0}}],
    }


def _l2_gap(projection):
    return {
        'kind': 'l2_need_context', 'target': projection['node_id'], 'status': 'UNKNOWN',
        'gap': {'category': 'CONTRACT', 'description': 'The output contract is missing.',
                'missing': ['output semantics'], 'needed_from': 'L1'},
    }


def _l1_projection(node_id='node-1'):
    return dict(node_id=node_id, task='Return the value', constraints=['no mutation'],
                context='fixture context')


def _l2_projection(node_id='node-1'):
    return dict(node_id=node_id, task='Return the value',
                bcs=dict(function='demo', symbols=['fn:demo/sym:value']),
                primitives=['str.strip'])


def _route_rows(store, run_id):
    return [row for row in store.records('raw')
            if row.get('kind') == 'layered-failure-route' and row.get('run_id') == run_id]


class _ScriptedProducer:
    provider = 'university'
    model = 'qwen3.8-27b'
    mode = 'offline-fixture'

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def propose(self, request):
        self.requests.append(copy.deepcopy(request))
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class TracePersistenceTests(unittest.TestCase):
    def test_trace_and_ledger_survive_subprocess_exit_and_reopen_store(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            store_path = root / 'persistent-store'
            worker = root / 'worker.py'
            worker.write_text(
                "import sys\n"
                "from data_factory import layered_harness as layered\n"
                "class Producer:\n"
                "    provider = 'university'\n"
                "    model = 'qwen3.8-27b'\n"
                "    mode = 'offline-fixture'\n"
                "    def propose(self, request):\n"
                "        return {'data': {\n"
                "            'kind': 'l1_formal_goal_contract', 'target': 'node-1',\n"
                "            'goal': {'statement': 'Return the value', 'obligations': ['root']},\n"
                "            'contract': {'inputs': [], 'output': {'builtin': 'int'},\n"
                "                'requires': [{'predicate': 'true'}], 'ensures': [{'predicate': 'true'}],\n"
                "                'effects': []}, 'holes': []},\n"
                "            'transport': 'offline-fixture',\n"
                "            'usage': {'prompt_tokens': 13, 'completion_tokens': 7, 'total_tokens': 20}}\n"
                "runtime = layered.LayeredRuntime(\n"
                "    Producer(), store_path=sys.argv[1], run_id='cross-process-run',\n"
                "    role_templates={'L0': 'L0', 'L1': 'L1', 'L2': 'L2', 'L3': 'L3'})\n"
                "runtime.invoke('L1', dict(node_id='node-1', task='Return value',\n"
                "                          constraints=['no mutation'], context='fixture'),\n"
                "               trajectory_id='cross-process-run:L1', invocation_id='inv-1',\n"
                "               task_id='task-cross', attempt=1)\n",
                encoding='utf-8',
            )
            process = subprocess.run(
                [sys.executable, str(worker), str(store_path)],
                cwd=str(ROOT), env={'PATH': os.environ.get('PATH', ''), 'PYTHONPATH': str(ROOT)},
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
            )
            self.assertEqual(process.returncode, 0, process.stderr.decode('utf-8', 'replace'))

            reopened = Store(store_path)
            raw = reopened.records('raw')
            trajectories = [row for row in raw if row.get('kind') == 'layered-role-trajectory']
            self.assertEqual(len(trajectories), 1)
            trajectory = trajectories[0]
            self.assertEqual(trajectory['run_id'], 'cross-process-run')
            self.assertEqual(trajectory['status'], 'ACCEPTED')
            self.assertIs(trajectory['training_eligible'], False)
            self.assertEqual(reopened.read(trajectory['raw_ref'])['kind'], 'l1_formal_goal_contract')

            ledger = TraceLedger(reopened)
            aggregate = ledger.aggregate('cross-process-run')
            self.assertEqual(aggregate['total_calls'], 1)
            self.assertEqual(aggregate['prompt_tokens'], 13)
            self.assertEqual(aggregate['completion_tokens'], 7)
            self.assertEqual(aggregate['total_tokens'], 20)
            self.assertEqual(aggregate['by_layer']['L1']['calls'], 1)
            self.assertEqual(aggregate['by_model']['university/qwen3.8-27b']['calls'], 1)
            key = ledger.idempotency_key('cross-process-run', 'task-cross', 'L1', 1, 'original')
            call = ledger.get(key)
            self.assertEqual(call['status'], 'ACCEPTED')
            self.assertIs(call['completed'], True)
            self.assertIs(call['estimated'], False)
            self.assertEqual(call['token_source'], 'response')
            self.assertEqual(call['provider'], 'university')
            self.assertEqual(call['model'], 'qwen3.8-27b')
            self.assertEqual(call['idempotency_fields'],
                             {'run_id': 'cross-process-run', 'task_id': 'task-cross',
                              'layer': 'L1', 'attempt': 1, 'call_kind': 'original'})


class ResumeAndLedgerTests(unittest.TestCase):
    def test_resume_by_run_id_uses_ledger_and_never_repeats_completed_calls(self):
        with TemporaryDirectory() as directory:
            store_path = Path(directory) / 'resume-store'
            calls = []

            def handler(request):
                calls.append(request)
                _, visible = _decode(request)
                role = visible['role']['id']
                projection = visible['projection']
                if role == 'L1':
                    return _response(_l1_valid(projection), FULL_USAGE)
                if role == 'L2':
                    return _response(_l2_valid(projection), FULL_USAGE)
                task = next(row for row in contrast.contrast_tasks()
                            if row['id'] == projection['node_id'])
                original = task['source'].splitlines()[1]
                return _response({
                    'kind': 'l3_local_edit', 'target': projection['node_id'],
                    'path': projection['path'], 'mode': 'patch',
                    'start_line': 2, 'end_line': 2, 'original': original,
                    'replacement': '    return 0', 'base_hash': projection['base_hash'],
                }, FULL_USAGE)

            first = contrast.run_contrast(
                environ=ENV, transport=httpx.MockTransport(handler), store_path=store_path,
                run_id='resume-run', max_calls=2, allow_synthetic_repair=False,
            )
            self.assertEqual(first['status'], 'PARTIAL')
            self.assertEqual(len(calls), 2)
            self.assertEqual(first['token_ledger']['total_calls'], 2)
            self.assertTrue(any(row['state'] == 'BLOCKED' for row in first['tasks']))

            second_calls = []

            def handler_two(request):
                second_calls.append(request)
                return handler(request)

            reopened = Store(store_path)
            second = contrast.run_contrast(
                environ=ENV, transport=httpx.MockTransport(handler_two), store=reopened,
                run_id='resume-run', max_calls=contrast.MAX_REAL_CALLS,
                allow_synthetic_repair=False,
            )
            self.assertEqual(second['status'], 'COMPLETED')
            self.assertEqual(len(second_calls), 13)
            self.assertEqual(second['resume'], {'prior_calls': 2, 'new_calls': 13, 'total_calls': 15})
            self.assertEqual(second['token_ledger']['total_calls'], 15)
            self.assertEqual(second['token_ledger']['total_tokens'], 15 * 18)
            self.assertEqual(second['token_ledger']['by_layer']['L1']['calls'], 5)
            self.assertEqual(second['token_ledger']['by_layer']['L2']['calls'], 5)
            self.assertEqual(second['token_ledger']['by_layer']['L3']['calls'], 5)
            self.assertEqual(second['token_ledger']['by_model']['university/qwen3.8-27b']['calls'], 15)
            self.assertEqual(second['metrics']['call_budget']['total'], 15)

            third_calls = []
            third = contrast.run_contrast(
                environ=ENV,
                transport=httpx.MockTransport(lambda request: third_calls.append(request)),
                store=Store(store_path), run_id='resume-run',
                max_calls=contrast.MAX_REAL_CALLS, allow_synthetic_repair=False,
            )
            self.assertEqual(third_calls, [])
            self.assertEqual(third['status'], 'COMPLETED')
            self.assertEqual(third['resume'], {'prior_calls': 15, 'new_calls': 0, 'total_calls': 15})
            self.assertEqual(third['token_ledger']['total_calls'], 15)

            ledger = TraceLedger(Store(store_path))
            rows = ledger.completed_calls('resume-run')
            self.assertEqual(len(rows), 15)
            self.assertEqual(len({row['idempotency_key'] for row in rows}), 15)
            for row in rows:
                fields = row['idempotency_fields']
                self.assertEqual(fields['run_id'], 'resume-run')
                self.assertTrue(fields['task_id'])
                self.assertIn(fields['layer'], {'L1', 'L2', 'L3'})
                self.assertEqual(fields['attempt'], 1)

    def test_resume_replays_completed_repair_without_second_repair_call(self):
        with TemporaryDirectory() as directory:
            store_path = Path(directory) / 'repair-resume-store'
            store = Store(store_path)
            ledger = TraceLedger(store)
            run_id = 'resume-repair'
            invalid = dict(_l2_valid(_l2_projection()), target='wrong-node')
            valid = _l2_valid(_l2_projection())
            calls = []

            def first_handler(request):
                body, visible = _decode(request)
                calls.append((visible.get('call_kind'), body['model']))
                if visible.get('call_kind') == 'repair':
                    return _response(valid, FULL_USAGE)
                return _response(invalid, FULL_USAGE)

            def make_runtime(transport, *, limit=10, restore_budget=False):
                budget = contrast.CallBudget(limit)
                if restore_budget:
                    budget.restore(TraceLedger(store).budget_counts(run_id))
                producer = contrast.UniversityRoleProducer(
                    environ=ENV, transport=transport, budget=budget,
                )
                repair_producer = contrast.DeepSeekRepairProducer(
                    environ=ENV, transport=transport, budget=budget,
                )
                adapter = contrast.RoleRepairAdapter(
                    store, producer, repair_producer=repair_producer,
                    allow_synthetic=True, ledger=TraceLedger(store),
                )
                return layered.LayeredRuntime(
                    producer, store=store, repair_adapter=adapter,
                    run_id=run_id, ledger=TraceLedger(store),
                    role_templates={role: role for role in layered.ROLE_IDS},
                )

            runtime = make_runtime(httpx.MockTransport(first_handler))
            first = runtime.invoke(
                'L2', _l2_projection(), trajectory_id=run_id + ':L2',
                invocation_id=run_id + ':L2:inv', run_id=run_id,
                task_id='task-repair-resume', attempt=1,
            )
            self.assertEqual(first['content'], valid)
            self.assertEqual(calls, [('initial', 'qwen3.8-27b'),
                                     ('repair', 'deepseek-fixture-repair')])

            def fail_handler(request):
                raise AssertionError('resume must not issue a second provider call')

            reopened = Store(store_path)
            store = reopened
            replay_runtime = make_runtime(
                httpx.MockTransport(fail_handler), limit=2, restore_budget=True,
            )
            second = replay_runtime.invoke(
                'L2', _l2_projection(), trajectory_id=run_id + ':L2',
                invocation_id=run_id + ':L2:inv', run_id=run_id,
                task_id='task-repair-resume', attempt=1,
            )
            self.assertEqual(second['content'], valid)
            self.assertEqual(second['transport'], 'repair')
            aggregate = TraceLedger(reopened).aggregate(run_id)
            self.assertEqual(aggregate['total_calls'], 2)
            self.assertEqual(aggregate['by_call_kind']['original']['calls'], 1)
            self.assertEqual(aggregate['by_call_kind']['repair']['calls'], 1)
            self.assertEqual(aggregate['by_model']['university/qwen3.8-27b']['calls'], 1)
            self.assertEqual(aggregate['by_model']['deepseek/deepseek-fixture-repair']['calls'], 1)

    def test_token_ledger_prefers_usage_and_marks_missing_usage_estimated(self):
        exact = normalize_token_usage(FULL_USAGE, prompt_text='ignored', completion_text='ignored')
        self.assertEqual((exact['prompt_tokens'], exact['completion_tokens'], exact['total_tokens']), (11, 7, 18))
        self.assertIs(exact['estimated'], False)
        self.assertEqual(exact['token_source'], 'response')

        total_only = normalize_token_usage({'total_tokens': 5}, prompt_text='p' * 40, completion_text='c' * 10)
        self.assertEqual(total_only['total_tokens'], 5)
        self.assertEqual(total_only['prompt_tokens'] + total_only['completion_tokens'], 5)
        self.assertIs(total_only['estimated'], True)

        estimated = normalize_token_usage(None, prompt_text='prompt ' * 50, completion_text='completion ' * 30)
        self.assertGreater(estimated['prompt_tokens'], 0)
        self.assertGreater(estimated['completion_tokens'], 0)
        self.assertEqual(estimated['total_tokens'], estimated['prompt_tokens'] + estimated['completion_tokens'])
        self.assertIs(estimated['estimated'], True)
        self.assertEqual(estimated['token_source'], 'estimated')

        with TemporaryDirectory() as directory:
            store_path = Path(directory) / 'token-store'
            producer = _ScriptedProducer([
                {'data': _l1_valid(_l1_projection()), 'transport': 'offline-fixture', 'usage': FULL_USAGE},
                {'data': _l2_valid(_l2_projection()), 'transport': 'offline-fixture'},
            ])
            runtime = layered.LayeredRuntime(
                producer, store_path=store_path, run_id='token-run',
                role_templates={role: role for role in layered.ROLE_IDS},
            )
            l1 = runtime.invoke('L1', _l1_projection(), trajectory_id='token-run:L1',
                                invocation_id='token-run:L1:inv', task_id='task-token', attempt=1)
            projection = runtime.handoff(l1, 'L2', local_projection=_l2_projection(),
                                         trajectory_id='token-run')
            runtime.invoke('L2', projection, trajectory_id='token-run:L2',
                           invocation_id='token-run:L2:inv', task_id='task-token', attempt=1)

            reopened = Store(store_path)
            ledger = TraceLedger(reopened)
            rows = {row['layer']: row for row in ledger.completed_calls('token-run')}
            first, second = rows['L1'], rows['L2']
            for row in (first, second):
                self.assertEqual(row['provider'], 'university')
                self.assertEqual(row['model'], 'qwen3.8-27b')
                self.assertEqual(row['run_id'], 'token-run')
                self.assertEqual(row['task_id'], 'task-token')
                self.assertTrue(row['started_at'])
                self.assertTrue(row['finished_at'])
                self.assertGreaterEqual(row['duration_ms'], 0)
                self.assertIs(row['training_eligible'], False)
            self.assertEqual((first['prompt_tokens'], first['completion_tokens'], first['total_tokens']),
                             (11, 7, 18))
            self.assertIs(first['estimated'], False)
            self.assertEqual(first['token_source'], 'response')
            self.assertIs(second['estimated'], True)
            self.assertEqual(second['token_source'], 'estimated')
            self.assertGreater(second['prompt_tokens'], 0)
            self.assertGreater(second['completion_tokens'], 0)
            self.assertEqual(second['total_tokens'],
                             second['prompt_tokens'] + second['completion_tokens'])

            aggregate = ledger.aggregate('token-run')
            self.assertEqual(aggregate['total_calls'], 2)
            self.assertEqual(aggregate['estimated_calls'], 1)
            self.assertEqual(aggregate['prompt_tokens'], first['prompt_tokens'] + second['prompt_tokens'])
            self.assertEqual(aggregate['completion_tokens'], first['completion_tokens'] + second['completion_tokens'])
            self.assertEqual(aggregate['total_tokens'], first['total_tokens'] + second['total_tokens'])
            self.assertEqual(aggregate['by_layer']['L1']['total_tokens'], first['total_tokens'])
            self.assertEqual(aggregate['by_layer']['L2']['total_tokens'], second['total_tokens'])
            self.assertEqual(aggregate['by_model']['university/qwen3.8-27b']['calls'], 2)


class FourWayRoutingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / 'store')
        self.ledger = TraceLedger(self.store)

    def test_schema_format_failure_routes_to_deepseek_repair_then_original_validator(self):
        run_id = 'route-schema'
        models = []
        invalid = dict(_l2_valid(_l2_projection()), target='wrong-node')
        valid = _l2_valid(_l2_projection())

        def handler(request):
            body, visible = _decode(request)
            models.append(body['model'])
            if visible.get('call_kind') == 'repair':
                return _response(valid, {'prompt_tokens': 5, 'completion_tokens': 4, 'total_tokens': 9})
            return _response(invalid, {'prompt_tokens': 6, 'completion_tokens': 2, 'total_tokens': 8})

        budget = contrast.CallBudget(10)
        producer = contrast.UniversityRoleProducer(
            environ=ENV, transport=httpx.MockTransport(handler), budget=budget,
        )
        repair_producer = contrast.DeepSeekRepairProducer(
            environ=ENV, transport=httpx.MockTransport(handler), budget=budget,
        )
        adapter = contrast.RoleRepairAdapter(
            self.store, producer, repair_producer=repair_producer,
            allow_synthetic=True, ledger=self.ledger,
        )
        runtime = layered.LayeredRuntime(
            producer, store=self.store, repair_adapter=adapter, run_id=run_id, ledger=self.ledger,
            role_templates={role: role for role in layered.ROLE_IDS},
        )
        with patch.object(layered, 'validate_role_output', wraps=layered.validate_role_output) as spy:
            message = runtime.invoke(
                'L2', _l2_projection(), trajectory_id=run_id + ':L2',
                invocation_id=run_id + ':L2:inv', run_id=run_id, task_id='task-schema', attempt=1,
            )
        self.assertEqual(message['content'], valid)
        self.assertEqual(message['transport'], 'repair')
        self.assertGreaterEqual(spy.call_count, 2)  # first-pass check + repair revalidation
        self.assertEqual(models, ['qwen3.8-27b', 'deepseek-fixture-repair'])

        aggregate = self.ledger.aggregate(run_id)
        self.assertEqual(aggregate['total_calls'], 2)
        self.assertEqual(aggregate['by_call_kind']['original']['calls'], 1)
        self.assertEqual(aggregate['by_call_kind']['repair']['calls'], 1)
        self.assertEqual(aggregate['by_model']['university/qwen3.8-27b']['calls'], 1)
        self.assertEqual(aggregate['by_model']['deepseek/deepseek-fixture-repair']['calls'], 1)

        original = self.ledger.get(
            self.ledger.idempotency_key(run_id, 'task-schema', 'L2', 1, 'original')
        )
        repair = self.ledger.get(
            self.ledger.idempotency_key(run_id, 'task-schema', 'L2', 2, 'repair')
        )
        self.assertEqual(original['status'], 'SCHEMA_ERROR')
        self.assertEqual(original['provider'], 'university')
        self.assertEqual(repair['status'], 'VERIFIED')
        self.assertEqual(repair['call_kind'], 'repair')
        self.assertEqual(repair['provider'], 'deepseek')

        routes = _route_rows(self.store, run_id)
        self.assertEqual(len(routes), 1)
        route = routes[0]
        self.assertEqual(route['category'], FAILURE_SCHEMA_FORMAT)
        self.assertEqual(route['route'], ROUTE_REPAIR_FORMAT)
        self.assertIs(route['repair_allowed'], True)
        self.assertIs(route['repair_attempted'], True)
        self.assertIs(route['revalidated'], True)
        self.assertEqual(route['original_call_key'], original['idempotency_key'])
        self.assertEqual(route['repair_call_key'], repair['idempotency_key'])

    def test_business_semantic_failure_is_routed_separately_and_revalidated(self):
        run_id = 'route-business'
        task = next(row for row in expand.hard_tasks() if row['id'] == 'expand:strict_parse_port')
        task_map = {task['id']: task}
        projection = expand._l3_projection(task)
        bad_edit = {
            'kind': 'l3_local_edit', 'target': projection['node_id'],
            'path': projection['path'], 'mode': 'patch',
            'start_line': 2, 'end_line': 2,
            'original': task['source'].splitlines()[1],
            'replacement': '    return 0',
            'base_hash': projection['base_hash'],
        }
        # Generate the indented reference replacement from the trusted test fixture.
        from tests.test_layered_contrast_expand import _reference_body
        replacement = _reference_body(task['function'])

        original_producer = _ScriptedProducer([
            {'data': bad_edit, 'transport': 'offline-fixture',
             'usage': {'prompt_tokens': 8, 'completion_tokens': 6, 'total_tokens': 14}},
        ])
        repair_models = []

        def repair_handler(request):
            body, visible = _decode(request)
            repair_models.append(body['model'])
            node = visible['projection']['node_id']
            task_row = task_map[node]
            return _response({
                'kind': 'l3_local_edit', 'target': node,
                'path': visible['projection']['path'], 'mode': 'patch',
                'start_line': 2, 'end_line': 2,
                'original': task_row['source'].splitlines()[1],
                'replacement': replacement,
                'base_hash': visible['projection']['base_hash'],
            }, {'prompt_tokens': 9, 'completion_tokens': 10, 'total_tokens': 19})

        budget = contrast.CallBudget(10)
        repair_producer = contrast.DeepSeekRepairProducer(
            environ=ENV, transport=httpx.MockTransport(repair_handler), budget=budget,
        )
        adapter = contrast.RoleRepairAdapter(
            self.store, original_producer, repair_producer=repair_producer,
            allow_synthetic=True, ledger=self.ledger,
        )
        bridge = RepairBridge(self.store, adapter)
        runtime = layered.LayeredRuntime(
            original_producer, store=self.store, repair_adapter=adapter,
            run_id=run_id, ledger=self.ledger,
            role_templates={role: role for role in layered.ROLE_IDS},
        )
        message = runtime.invoke(
            'L3', projection, trajectory_id=run_id + ':L3',
            invocation_id=run_id + ':L3:inv', run_id=run_id, task_id=task['id'], attempt=1,
        )
        verification = expand._verify_business(
            task, message['content'], projection,
            trajectory_id=run_id, attempt_id=run_id + ':verify-before', limits=runtime.limits,
        )
        self.assertEqual(verification['status'], 'FAIL')
        outcome = expand._trigger_business_repair(
            store=self.store, bridge=bridge, producer=original_producer, adapter=adapter,
            stats=expand._new_stats(), task=task, group='hard', task_events=[],
            l3_projection=projection, l3_schema=runtime.invoker.build_request('L3', projection)['response_schema'],
            bad_edit=message['content'], verification=verification,
            trajectory_id=run_id, invocation_id=run_id + ':L3',
            limits=runtime.limits, run_id=run_id, ledger=self.ledger,
        )
        self.assertEqual(outcome['status'], 'VERIFIED')
        self.assertIs(outcome['verified'], True)
        self.assertEqual(repair_models, ['deepseek-fixture-repair'])
        final = expand._verify_business(
            task, outcome['output'], projection,
            trajectory_id=run_id, attempt_id=run_id + ':verify-after', limits=runtime.limits,
        )
        self.assertEqual(final['status'], 'PASS')

        aggregate = self.ledger.aggregate(run_id)
        self.assertEqual(aggregate['by_call_kind']['original']['calls'], 1)
        self.assertEqual(aggregate['by_call_kind']['repair']['calls'], 1)
        self.assertEqual(aggregate['by_model']['university/qwen3.8-27b']['calls'], 1)
        self.assertEqual(aggregate['by_model']['deepseek/deepseek-fixture-repair']['calls'], 1)
        original = self.ledger.get(
            self.ledger.idempotency_key(run_id, task['id'], 'L3', 1, 'original')
        )
        repair = self.ledger.get(
            self.ledger.idempotency_key(run_id, task['id'], 'L3', 3, 'repair')
        )
        self.assertEqual(original['status'], 'ACCEPTED')
        self.assertEqual(repair['status'], 'VERIFIED')
        self.assertEqual(repair['call_kind'], 'repair')
        routes = _route_rows(self.store, run_id)
        business_routes = [row for row in routes if row['category'] == FAILURE_BUSINESS_SEMANTIC]
        self.assertEqual(len(business_routes), 1)
        route = business_routes[0]
        self.assertEqual(route['route'], ROUTE_REPAIR_BUSINESS)
        self.assertNotEqual(route['route'], ROUTE_REPAIR_FORMAT)
        self.assertIs(route['repair_allowed'], True)
        self.assertIs(route['repair_attempted'], True)
        self.assertIs(route['revalidated'], True)
        self.assertEqual(route['original_call_key'], original['idempotency_key'])
        self.assertEqual(route['repair_call_key'], repair['idempotency_key'])

    def test_unknown_insufficient_information_routes_upward_without_repair(self):
        run_id = 'route-unknown'
        calls = []

        def handler(request):
            body, visible = _decode(request)
            calls.append((visible.get('call_kind'), body['model']))
            if visible.get('call_kind') == 'repair':
                raise AssertionError('UNKNOWN/insufficient-information gap must not call repair')
            return _response(_l2_gap(visible['projection']), FULL_USAGE)

        budget = contrast.CallBudget(10)
        producer = contrast.UniversityRoleProducer(
            environ=ENV, transport=httpx.MockTransport(handler), budget=budget,
        )
        repair_producer = contrast.DeepSeekRepairProducer(
            environ=ENV, transport=httpx.MockTransport(handler), budget=budget,
        )
        adapter = contrast.RoleRepairAdapter(
            self.store, producer, repair_producer=repair_producer,
            allow_synthetic=True, ledger=self.ledger,
        )
        runtime = layered.LayeredRuntime(
            producer, store=self.store, repair_adapter=adapter, run_id=run_id, ledger=self.ledger,
            role_templates={role: role for role in layered.ROLE_IDS},
        )
        message = runtime.invoke(
            'L2', _l2_projection(), trajectory_id=run_id + ':L2',
            invocation_id=run_id + ':L2:inv', run_id=run_id, task_id='task-unknown', attempt=1,
        )
        routed = runtime.route_upward(message, trajectory_id=run_id)
        self.assertEqual(routed['upstream']['from_role'], 'L2')
        self.assertEqual(calls, [('initial', 'qwen3.8-27b')])
        aggregate = self.ledger.aggregate(run_id)
        self.assertEqual(aggregate['total_calls'], 1)
        self.assertEqual(aggregate['by_call_kind'].get('repair', {}).get('calls', 0), 0)
        routes = _route_rows(self.store, run_id)
        self.assertEqual(len(routes), 1)
        route = routes[0]
        self.assertEqual(route['category'], FAILURE_UNKNOWN_INSUFFICIENT_INFO)
        self.assertEqual(route['route'], ROUTE_UPWARD_NO_REPAIR)
        self.assertIs(route['repair_allowed'], False)
        self.assertIs(route['repair_attempted'], False)
        handoffs = [row for row in self.store.records('raw')
                    if row.get('kind') == 'layered-handoff' and row.get('direction') == 'upward']
        self.assertEqual(len(handoffs), 1)

    def test_environment_infrastructure_failure_is_reported_not_model_repaired(self):
        run_id = 'route-environment'
        models = []

        def handler(request):
            body, visible = _decode(request)
            models.append(body['model'])
            if visible.get('call_kind') == 'repair':
                raise AssertionError('infrastructure failures must not call repair')
            raise httpx.ConnectError('fixture transport failure')

        budget = contrast.CallBudget(10)
        producer = contrast.UniversityRoleProducer(
            environ=ENV, transport=httpx.MockTransport(handler), budget=budget,
        )
        repair_producer = contrast.DeepSeekRepairProducer(
            environ=ENV, transport=httpx.MockTransport(handler), budget=budget,
        )
        adapter = contrast.RoleRepairAdapter(
            self.store, producer, repair_producer=repair_producer,
            allow_synthetic=True, ledger=self.ledger,
        )
        runtime = layered.LayeredRuntime(
            producer, store=self.store, repair_adapter=adapter, run_id=run_id, ledger=self.ledger,
            role_templates={role: role for role in layered.ROLE_IDS},
        )
        with self.assertRaises(contrast.ProviderCallError):
            runtime.invoke(
                'L2', _l2_projection(), trajectory_id=run_id + ':L2',
                invocation_id=run_id + ':L2:inv', run_id=run_id, task_id='task-env', attempt=1,
            )
        self.assertEqual(models, ['qwen3.8-27b'])
        aggregate = self.ledger.aggregate(run_id)
        self.assertEqual(aggregate['total_calls'], 1)
        self.assertEqual(aggregate['by_call_kind'].get('repair', {}).get('calls', 0), 0)
        call = self.ledger.completed_calls(run_id)[0]
        self.assertEqual(call['status'], 'INFRASTRUCTURE_ERROR')
        self.assertIs(call['estimated'], True)
        routes = _route_rows(self.store, run_id)
        self.assertEqual(len(routes), 1)
        route = routes[0]
        self.assertEqual(route['category'], FAILURE_ENVIRONMENT_INFRASTRUCTURE)
        self.assertEqual(route['route'], ROUTE_ENVIRONMENT_REPORT_ONLY)
        self.assertIs(route['repair_allowed'], False)
        self.assertIs(route['repair_attempted'], False)
        terminal = contrast._error_terminal(
            'task-env', 'L2', contrast.ProviderCallError('provider transport failed'), {},
        )
        self.assertEqual(terminal['state'], 'ENVIRONMENT_ERROR')
        self.assertEqual(terminal['failure_category'], FAILURE_ENVIRONMENT_INFRASTRUCTURE)
        self.assertEqual(terminal['failure_route'], ROUTE_ENVIRONMENT_REPORT_ONLY)


class ModelPolicyAndCliTests(unittest.TestCase):
    def test_university_qwen_is_default_and_deepseek_is_repair_only(self):
        empty = contrast.provider_env_status({})
        self.assertEqual(empty['missing'], ['UNIVERSITY_API_KEY', 'UNIVERSITY_BASE_URL'])
        self.assertEqual(empty['default_model'], 'qwen3.8-27b')
        self.assertEqual(empty['repair']['missing'],
                         ['DEEPSEEK_API_KEY', 'DEEPSEEK_BASE_URL', 'DEEPSEEK_MODEL'])
        self.assertNotIn('DEEPSEEK_API_KEY', empty['missing'])

        university_only = contrast.provider_env_status({
            'UNIVERSITY_API_KEY': ENV['UNIVERSITY_API_KEY'],
            'UNIVERSITY_BASE_URL': ENV['UNIVERSITY_BASE_URL'],
        })
        self.assertEqual(university_only['status'], 'READY')
        self.assertEqual(university_only['model_source'], 'default')
        self.assertEqual(university_only['default_model'], 'qwen3.8-27b')
        self.assertEqual(university_only['repair']['status'], 'BLOCKED')

        models = []

        def handler(request):
            body, visible = _decode(request)
            models.append((visible.get('call_kind'), body['model']))
            return _response(_l2_valid(visible['projection']), FULL_USAGE)

        producer = contrast.UniversityRoleProducer(
            environ={
                'UNIVERSITY_API_KEY': ENV['UNIVERSITY_API_KEY'],
                'UNIVERSITY_BASE_URL': ENV['UNIVERSITY_BASE_URL'],
            },
            transport=httpx.MockTransport(handler), max_calls=4,
        )
        self.assertEqual(producer.provider, 'university')
        self.assertEqual(producer.model, 'qwen3.8-27b')
        producer.propose(dict(
            version=layered.LAYERED_VERSION,
            role=layered.role_definition('L2'),
            system_prompt='L2',
            response_schema={'type': 'object'},
            projection=_l2_projection(),
            session_policy={'stateless': True},
        ))
        self.assertEqual(models, [('initial', 'qwen3.8-27b')])

        repair = contrast.DeepSeekRepairProducer(
            environ=ENV, transport=httpx.MockTransport(handler), optional=False,
        )
        self.assertEqual(repair.provider, 'deepseek')
        self.assertEqual(repair.model, 'deepseek-fixture-repair')

        defaults = contrast.load_trace_defaults()
        self.assertEqual(defaults['demo_model'], 'qwen3.8-27b')
        self.assertEqual(defaults['store_path'], ROOT / 'reports/data_factory/runs/trace-store')

        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                provider_model({'model_env': 'UNIVERSITY_MODEL', 'default_model': 'qwen3.8-27b'}),
                'qwen3.8-27b',
            )

    def test_contrast_cli_passes_persistent_store_and_run_id(self):
        with TemporaryDirectory() as directory:
            store_path = str(Path(directory) / 'cli-store')
            summary = {
                'version': contrast.VERSION, 'status': 'COMPLETED', 'training_eligible': False,
                'run_id': 'cli-run', 'tasks': [],
            }
            with patch.object(contrast, 'run_contrast', return_value=summary) as mocked:
                code = contrast.main([
                    '--live', '--max-calls', '5', '--store', store_path, '--run-id', 'cli-run',
                ])
            self.assertEqual(code, 0)
            mocked.assert_called_once_with(
                max_calls=5, store_path=store_path, run_id='cli-run', config_path=None,
            )

    def test_four_way_classifier_has_distinct_closed_routes(self):
        cases = [
            (SchemaError('fixture', _FakeSchemaError()), FAILURE_SCHEMA_FORMAT),
            (expand.BusinessVerificationError('business mismatch'), FAILURE_BUSINESS_SEMANTIC),
            (UnknownInsufficientInfo('missing information'), FAILURE_UNKNOWN_INSUFFICIENT_INFO),
            (contrast.ProviderCallError('provider transport failed'), FAILURE_ENVIRONMENT_INFRASTRUCTURE),
        ]
        for error, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(classify_failure(error)['category'], expected)
        unknown = classify_failure(outcome=_l2_gap(_l2_projection()))
        self.assertEqual(unknown['category'], FAILURE_UNKNOWN_INSUFFICIENT_INFO)
        self.assertFalse(unknown['repair_allowed'])


class _FakeSchemaError:
    json_path = '$.target'
    instance = 'wrong'
    validator = 'const'
    validator_value = 'node-1'
    message = 'does not match'


class UnknownInsufficientInfo(ValueError):
    pass


if __name__ == '__main__':
    unittest.main()
