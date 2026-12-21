"""Offline judgment tests for the five-task layered contrast.

Every provider response is delivered through httpx.MockTransport.  No real
DeepSeek request, credential, or workspace mutation is used here.
"""
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from data_factory import layered_contrast as contrast
from data_factory import layered_harness as layered
from data_factory.common.schema import canonical
from data_factory.common.storage import Store


TEST_ENV = {
    'UNIVERSITY_API_KEY': 'sk-CONTRAST_SENTINEL_KEY_1234567890',
    'UNIVERSITY_BASE_URL': 'https://sentinel-base-url.invalid/v1',
    'UNIVERSITY_MODEL': 'sentinel-model-value',
    'DEEPSEEK_API_KEY': 'sk-CONTRAST_REPAIR_KEY_1234567890',
    'DEEPSEEK_BASE_URL': 'https://sentinel-repair-base-url.invalid/v1',
    'DEEPSEEK_MODEL': 'sentinel-repair-model-value',
}
TASKS = {task['id']: task for task in contrast.contrast_tasks()}


def _response(content):
    if not isinstance(content, str):
        content = canonical(content)
    return httpx.Response(200, json={
        'model': 'fixture-model',
        'usage': {'total_tokens': 1},
        'choices': [{'finish_reason': 'stop', 'message': {'content': content}}],
    })


def _decode(request):
    body = json.loads(request.content)
    visible = json.loads(body['messages'][1]['content'])
    return body, visible


def _l1_valid(projection):
    return {
        'kind': 'l1_formal_goal_contract',
        'target': projection['node_id'],
        'goal': {'statement': 'Implement the requested backend helper exactly as specified.',
                 'obligations': ['match the declared inputs and return type']},
        'contract': {
            'inputs': [],
            'output': {'builtin': 'int'},
            'requires': [{'predicate': 'all inputs satisfy the declared domains'}],
            'ensures': [{'predicate': 'the result matches the task specification'}],
            'effects': [],
        },
        'holes': [],
    }


def _l1_blocking_gap(projection):
    return {
        'kind': 'l1_formal_goal_contract',
        'target': projection['node_id'],
        'goal': {'hole': 'H1'},
        'contract': {'hole': 'H1'},
        'holes': [{
            'id': 'H1', 'kind': 'goal',
            'description': 'An external business rule is missing.',
            'question': 'Which rule applies?', 'blocking': True,
        }],
    }


def _l2_valid(projection):
    symbols = (projection.get('bcs') or {}).get('symbols') or []
    value = {'ref': symbols[0]} if symbols else {'const': 0}
    return {
        'kind': 'bir_body', 'candidate_id': 'candidate-1',
        'target': projection['node_id'],
        'function': projection['bcs']['function'],
        'body': [{'op': 'return', 'value': value}],
    }


def _l2_gap(projection):
    return {
        'kind': 'l2_need_context', 'target': projection['node_id'], 'status': 'UNKNOWN',
        'gap': {'category': 'CONTRACT', 'description': 'The output contract needs confirmation.',
                'missing': ['output semantics'], 'needed_from': 'L1'},
    }


def _l3_valid(projection):
    task = TASKS[projection['node_id']]
    original = task['source'].splitlines()[1]
    return {
        'kind': 'l3_local_edit', 'target': projection['node_id'],
        'path': projection['path'], 'mode': 'patch',
        'start_line': 2, 'end_line': 2,
        'original': original, 'replacement': '    return 0',
        'base_hash': projection['base_hash'],
    }


def _l3_gap(projection):
    return {
        'kind': 'l3_need_context', 'target': projection['node_id'], 'status': 'NEED_CONTEXT',
        'gap': {'category': 'IMPLEMENTATION', 'description': 'The local edit cannot be determined.',
                'missing': ['exact replacement'], 'needed_from': 'L2'},
    }


class LayeredContrastCases(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / 'store')

    def _run_handler(self, handler, *, max_calls=contrast.MAX_REAL_CALLS,
                     allow_synthetic_repair=True, environ=None):
        calls = []

        def wrapped(request):
            calls.append(request)
            return handler(request)

        result = contrast.run_contrast(
            environ=TEST_ENV if environ is None else environ,
            transport=httpx.MockTransport(wrapped),
            max_calls=max_calls,
            store=self.store,
            allow_synthetic_repair=allow_synthetic_repair,
        )
        return result, calls

    @staticmethod
    def _valid_handler(request):
        _, visible = _decode(request)
        if visible.get('call_kind') == 'repair':
            raise AssertionError('unexpected repair call')
        role = visible['role']['id']
        projection = visible['projection']
        if role == 'L1':
            return _response(_l1_valid(projection))
        if role == 'L2':
            return _response(_l2_valid(projection))
        if role == 'L3':
            return _response(_l3_valid(projection))
        raise AssertionError('unknown role')

    def test_five_tasks_are_new_backend_tasks_and_projection_schemas_are_valid(self):
        tasks = contrast.contrast_tasks()
        self.assertEqual(len(tasks), 5)
        self.assertEqual(len({task['id'] for task in tasks}), 5)
        self.assertEqual(len({task['function'] for task in tasks}), 5)
        functions = {task['function'] for task in tasks}
        old_or_c1 = {
            'order_total', 'click_decorator', 'requests_get', 'voluptuous_user',
            'cosmic_allocate', 'requests_session', 'click_option', 'order_discount',
            'list_pagination', 'config_loader', 'slot_index', 'shipment_total',
            'buffer_margin', 'code_label', 'unit_price', 'slot_length',
            'restock_value', 'count_label', 'surcharge_total', 'warning_flag',
        }
        self.assertTrue(functions.isdisjoint(old_or_c1))
        for task in tasks:
            self.assertTrue(task['path'].startswith('src/backend/'))
            l1 = dict(node_id=task['id'], task=task['task'], constraints=task['constraints'],
                      context=task['source'])
            layered.validate_role_projection('L1', l1)
            layered.validate_role_projection('L2', contrast._l2_projection(task))
            layered.validate_role_projection('L3', contrast._l3_projection(task))
            self.assertEqual(len(task['base_hash']), 64)

    def test_full_layered_run_counts_zero_schema_errors_and_no_repairs(self):
        result, calls = self._run_handler(self._valid_handler, allow_synthetic_repair=False)
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertIs(result['training_eligible'], False)
        self.assertEqual(len(calls), 15)
        metrics = result['metrics']
        self.assertEqual(metrics['schema_errors']['count'], 0)
        self.assertEqual(metrics['schema_errors']['calls'], 15)
        self.assertEqual(metrics['schema_errors']['by_layer']['L1']['calls'], 5)
        self.assertEqual(metrics['schema_errors']['by_layer']['L2']['calls'], 5)
        self.assertEqual(metrics['schema_errors']['by_layer']['L3']['calls'], 5)
        self.assertEqual(metrics['unknown_triggers'], 0)
        self.assertEqual(metrics['repair_revalidation']['passed'], 0)
        self.assertEqual(metrics['repair_revalidation']['attempted'], 0)
        self.assertEqual(metrics['call_budget']['total'], 15)
        self.assertTrue(all(task['state'] == 'COMPLETED' for task in result['tasks']))
        raw = self.store.records('raw')
        self.assertTrue(all(row.get('training_eligible') is False for row in raw
                            if 'training_eligible' in row))
        report = contrast.render_report(result)
        self.assertIn('## 三数结果', report)
        self.assertIn('## 每题终局', report)
        self.assertEqual(report.count('**SchemaError 率（分层）**'), 1)
        self.assertEqual(report.count('**UNKNOWN 触发数**'), 1)
        self.assertEqual(report.count('**修复复验通过率**'), 1)
        for task in result['tasks']:
            self.assertIn(task['id'], report)

    def test_schema_gate_repair_passes_once_and_is_accounted_separately(self):
        target_task = 'contrast:rate_limit_remaining'
        seen_bad = set()

        def handler(request):
            _, visible = _decode(request)
            if visible.get('call_kind') == 'repair':
                role = visible['role']
                projection = visible['projection']
                self.assertEqual(role, 'L2')
                self.assertEqual(projection['node_id'], target_task)
                return _response(_l2_valid(projection))
            role = visible['role']['id']
            projection = visible['projection']
            if role == 'L2' and projection['node_id'] == target_task:
                seen_bad.add(projection['node_id'])
                return _response(dict(_l2_valid(projection), target='wrong-node'))
            if role == 'L1':
                return _response(_l1_valid(projection))
            if role == 'L2':
                return _response(_l2_valid(projection))
            return _response(_l3_valid(projection))

        result, calls = self._run_handler(handler)
        self.assertEqual(len(calls), 16)
        metrics = result['metrics']
        self.assertEqual(metrics['schema_errors']['count'], 1)
        self.assertEqual(metrics['schema_errors']['calls'], 15)
        self.assertEqual(metrics['schema_errors']['by_layer']['L2']['schema_errors'], 1)
        self.assertEqual(metrics['schema_errors']['by_layer']['L2']['calls'], 5)
        self.assertEqual(metrics['repair_revalidation']['attempted'], 1)
        self.assertEqual(metrics['repair_revalidation']['passed'], 1)
        self.assertEqual(metrics['call_budget']['repair_calls'], 1)
        self.assertTrue(all(task['state'] == 'COMPLETED' for task in result['tasks']))
        repair_results = [row for row in self.store.records('raw')
                          if row.get('kind') == 'layered-contrast-repair-result']
        self.assertEqual(len(repair_results), 1)
        self.assertEqual(repair_results[0]['status'], 'VERIFIED')
        self.assertIs(repair_results[0]['verified'], True)
        self.assertIs(repair_results[0]['training_eligible'], False)
        trajectory = [row for row in self.store.records('raw')
                      if row.get('kind') == 'layered-role-trajectory'
                      and row.get('role') == 'L2' and row.get('node_id') == target_task]
        self.assertEqual(trajectory[-1]['status'], 'ACCEPTED')
        self.assertEqual(trajectory[-1]['transport'], 'repair')
        self.assertEqual(trajectory[-1]['repair']['status'], 'VERIFIED')

    def test_schema_gate_with_failed_repair_revalidation_stops_that_task(self):
        target_task = 'contrast:rate_limit_remaining'

        def handler(request):
            _, visible = _decode(request)
            if visible.get('call_kind') == 'repair':
                projection = visible['projection']
                return _response(dict(_l2_valid(projection), target='still-wrong'))
            role = visible['role']['id']
            projection = visible['projection']
            if role == 'L2' and projection['node_id'] == target_task:
                return _response(dict(_l2_valid(projection), target='wrong-node'))
            if role == 'L1':
                return _response(_l1_valid(projection))
            if role == 'L2':
                return _response(_l2_valid(projection))
            return _response(_l3_valid(projection))

        result, calls = self._run_handler(handler)
        self.assertEqual(len(calls), 15)  # 14 first-pass calls + 1 failed repair
        metrics = result['metrics']
        self.assertEqual(metrics['schema_errors']['count'], 1)
        self.assertEqual(metrics['schema_errors']['calls'], 14)
        self.assertEqual(metrics['repair_revalidation']['attempted'], 1)
        self.assertEqual(metrics['repair_revalidation']['passed'], 0)
        task = next(row for row in result['tasks'] if row['id'] == target_task)
        self.assertEqual(task['state'], 'SCHEMA_REJECTED')
        self.assertEqual(task['reached_layer'], 'L2')
        self.assertEqual(task['repair_status'], 'REJECTED')
        self.assertEqual(sum(row['state'] == 'COMPLETED' for row in result['tasks']), 4)
        repair_results = [row for row in self.store.records('raw')
                          if row.get('kind') == 'layered-contrast-repair-result']
        self.assertEqual(repair_results[-1]['status'], 'REJECTED')
        self.assertIs(repair_results[-1]['verified'], False)

    def test_adaptation_error_is_repairable_and_reported_as_schema_gate(self):
        target_task = 'contrast:linear_backoff_seconds'

        def handler(request):
            _, visible = _decode(request)
            if visible.get('call_kind') == 'repair':
                return _response(_l1_valid(visible['projection']))
            role = visible['role']['id']
            projection = visible['projection']
            if role == 'L1' and projection['node_id'] == target_task:
                return _response('not valid json at all')
            if role == 'L1':
                return _response(_l1_valid(projection))
            if role == 'L2':
                return _response(_l2_valid(projection))
            return _response(_l3_valid(projection))

        result, calls = self._run_handler(handler)
        self.assertEqual(len(calls), 16)
        self.assertEqual(result['metrics']['schema_errors']['count'], 1)
        self.assertEqual(result['metrics']['repair_revalidation']['passed'], 1)
        self.assertEqual(result['metrics']['repair_revalidation']['attempted'], 1)
        self.assertTrue(all(task['state'] == 'COMPLETED' for task in result['tasks']))

    def test_schema_error_repaired_to_valid_unknown_gap_counts_as_upward_not_error(self):
        target_task = 'contrast:rate_limit_remaining'

        def handler(request):
            _, visible = _decode(request)
            if visible.get('call_kind') == 'repair':
                self.assertEqual(visible['role'], 'L2')
                return _response(_l2_gap(visible['projection']))
            role = visible['role']['id']
            projection = visible['projection']
            if role == 'L1':
                return _response(_l1_valid(projection))
            if role == 'L2' and projection['node_id'] == target_task:
                return _response(dict(_l2_valid(projection), target='wrong-node'))
            if role == 'L2':
                return _response(_l2_valid(projection))
            return _response(_l3_valid(projection))

        result, calls = self._run_handler(handler)
        self.assertEqual(len(calls), 15)  # 5 L1 + 5 L2 + 3 L3 + 1 repair (L3 skipped for gap, repair success)
        metrics = result['metrics']
        self.assertEqual(metrics['schema_errors']['count'], 1)
        self.assertEqual(metrics['unknown_triggers'], 1)
        self.assertEqual(metrics['repair_revalidation']['attempted'], 1)
        self.assertEqual(metrics['repair_revalidation']['passed'], 1)
        task = next(row for row in result['tasks'] if row['id'] == target_task)
        self.assertEqual(task['state'], 'UPWARD_GAP')
        self.assertEqual(task['reached_layer'], 'L2')
        self.assertEqual(task['repair_status'], 'VERIFIED')
        upward = [row for row in self.store.records('raw')
                  if row.get('kind') == 'layered-handoff' and row.get('direction') == 'upward']
        self.assertEqual(len(upward), 1)
        self.assertEqual(upward[0]['handoff_kind'], 'gap')

    def test_adaptation_normalizes_fenced_json_without_schema_error(self):
        def handler(request):
            body, visible = _decode(request)
            role = visible['role']['id']
            projection = visible['projection']
            if role == 'L1':
                payload = _l1_valid(projection)
                raw_json = json.dumps(payload, ensure_ascii=False)
                text = '```json\n' + raw_json[:-1] + ',\n}' + '\n```'
                return _response(text)
            if role == 'L2':
                return _response(_l2_valid(projection))
            return _response(_l3_valid(projection))

        result, _ = self._run_handler(handler, allow_synthetic_repair=False)
        self.assertEqual(result['metrics']['schema_errors']['count'], 0)
        self.assertEqual(result['metrics']['repair_revalidation']['attempted'], 0)
        self.assertTrue(all(task['state'] == 'COMPLETED' for task in result['tasks']))

    def test_unknown_and_gaps_are_correct_upward_not_errors(self):
        l2_gap_task = 'contrast:rate_limit_remaining'
        l1_gap_task = 'contrast:linear_backoff_seconds'
        l3_gap_task = 'contrast:nonempty_header_present'

        def handler(request):
            _, visible = _decode(request)
            self.assertNotEqual(visible.get('call_kind'), 'repair')
            role = visible['role']['id']
            projection = visible['projection']
            node = projection['node_id']
            if role == 'L1' and node == l1_gap_task:
                return _response(_l1_blocking_gap(projection))
            if role == 'L1':
                return _response(_l1_valid(projection))
            if role == 'L2' and node == l2_gap_task:
                return _response(_l2_gap(projection))
            if role == 'L2':
                return _response(_l2_valid(projection))
            if role == 'L3' and node == l3_gap_task:
                return _response(_l3_gap(projection))
            return _response(_l3_valid(projection))

        result, calls = self._run_handler(handler, allow_synthetic_repair=False)
        self.assertEqual(len(calls), 12)  # 5 L1 + 4 L2 + 3 L3
        metrics = result['metrics']
        self.assertEqual(metrics['schema_errors']['count'], 0)
        self.assertEqual(metrics['schema_errors']['calls'], 12)
        self.assertEqual(metrics['unknown_triggers'], 3)
        self.assertEqual(metrics['repair_revalidation']['attempted'], 0)
        by_id = {row['id']: row for row in result['tasks']}
        for task_id in (l2_gap_task, l1_gap_task, l3_gap_task):
            self.assertEqual(by_id[task_id]['state'], 'UPWARD_GAP')
        self.assertEqual(sum(row['state'] == 'COMPLETED' for row in result['tasks']), 2)
        handoffs = [row for row in self.store.records('raw')
                    if row.get('kind') == 'layered-handoff']
        upward = [row for row in handoffs if row.get('direction') == 'upward']
        self.assertEqual(len(upward), 3)
        self.assertTrue(all(row.get('handoff_kind') == 'gap' for row in upward))

    def test_missing_or_unsafe_env_is_blocked_without_values_or_calls(self):
        calls = []

        def handler(request):
            calls.append(request)
            return self._valid_handler(request)

        result = contrast.run_contrast(environ={}, transport=httpx.MockTransport(handler),
                                       store=self.store)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(calls, [])
        self.assertIsNone(result['metrics'])
        self.assertEqual(result['env']['missing'],
                         ['UNIVERSITY_API_KEY', 'UNIVERSITY_BASE_URL'])
        self.assertEqual(result['env']['default_model'], 'qwen3.8-27b')
        report = contrast.render_report(result)
        self.assertIn('BLOCKED', report)
        self.assertIn('三数不可计算', report)

        bad_env = dict(TEST_ENV, UNIVERSITY_BASE_URL='http://insecure.invalid/v1')
        result = contrast.run_contrast(environ=bad_env, transport=httpx.MockTransport(handler),
                                       store=self.store)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(calls, [])
        self.assertNotIn(bad_env['UNIVERSITY_BASE_URL'], canonical(result))
        self.assertNotIn(TEST_ENV['DEEPSEEK_API_KEY'], canonical(result))
        self.assertNotIn(TEST_ENV['DEEPSEEK_MODEL'], canonical(result))

    def test_provider_credentials_and_endpoints_never_enter_summary_report_or_store(self):
        result, _ = self._run_handler(self._valid_handler, allow_synthetic_repair=False)
        summary_text = canonical(result) + '\n' + contrast.render_report(result)
        store_dump = canonical(self.store.records('raw'))
        for sentinel in (TEST_ENV['UNIVERSITY_API_KEY'], TEST_ENV['UNIVERSITY_BASE_URL'],
                         TEST_ENV['DEEPSEEK_API_KEY'], TEST_ENV['DEEPSEEK_BASE_URL']):
            self.assertNotIn(sentinel, summary_text)
            self.assertNotIn(sentinel, store_dump)
        # Model identity is a required token-ledger dimension (not a credential).
        self.assertIn(TEST_ENV['UNIVERSITY_MODEL'], store_dump)
        ledger = result['token_ledger']
        self.assertEqual(ledger['by_model']['university/' + TEST_ENV['UNIVERSITY_MODEL']]['calls'], 15)

    def test_real_call_cap_is_shared_and_never_exceeded(self):
        result, calls = self._run_handler(self._valid_handler, max_calls=2,
                                          allow_synthetic_repair=False)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['metrics']['call_budget']['total'], 2)
        self.assertEqual(result['metrics']['call_budget']['limit'], 2)
        self.assertTrue(any(task['state'] == 'BLOCKED' for task in result['tasks']))
        with self.assertRaises(ValueError):
            contrast.run_contrast(environ=TEST_ENV, transport=httpx.MockTransport(self._valid_handler),
                                  max_calls=61, store=self.store)

    def test_report_keeps_three_numbers_and_adds_persistent_ledger_section(self):
        result, _ = self._run_handler(self._valid_handler, allow_synthetic_repair=False)
        report = contrast.render_report(result)
        metrics_section = report.split('## 三数结果', 1)[1].split('## 每题终局', 1)[0]
        self.assertEqual(metrics_section.count('\n1. '), 1)
        self.assertEqual(metrics_section.count('\n2. '), 1)
        self.assertEqual(metrics_section.count('\n3. '), 1)
        self.assertEqual(metrics_section.count('\n4. '), 0)
        self.assertIn('## 调用与 token 账本', report)
        self.assertIn('总调用数', report)
        self.assertIn('qwen3.8-27b', report)
        self.assertNotIn('latency', report.lower())
        self.assertNotIn('通过任务数', report)
        self.assertEqual(len(result['tasks']), 5)


if __name__ == '__main__':
    unittest.main()
