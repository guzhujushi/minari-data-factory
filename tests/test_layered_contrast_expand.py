"""Offline mock judgment tests for the expanded layered contrast.

All provider responses use httpx.MockTransport. Hidden business assertions do
run in isolated temporary subprocesses, but the candidate implementations are
trusted test fixtures; no real DeepSeek call or repository mutation occurs.
"""
import inspect
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from data_factory import layered_contrast_expand as expand
from data_factory import layered_harness as layered
from data_factory.common.schema import canonical
from data_factory.common.storage import Store


TEST_ENV = {
    'UNIVERSITY_API_KEY': 'sk-EXPAND_SENTINEL_KEY_1234567890',
    'UNIVERSITY_BASE_URL': 'https://sentinel-expand.invalid/v1',
    'UNIVERSITY_MODEL': 'sentinel-expand-model',
    'DEEPSEEK_API_KEY': 'sk-EXPAND_REPAIR_KEY_1234567890',
    'DEEPSEEK_BASE_URL': 'https://sentinel-expand-repair.invalid/v1',
    'DEEPSEEK_MODEL': 'sentinel-expand-repair-model',
}
HARD_TASKS = {task['id']: task for task in expand.hard_tasks()}
UNDER_TASKS = {task['id']: task for task in expand.under_specified_tasks()}
INJECTED_TASKS = {task['id']: task for task in expand.injected_tasks()}
ALL_TASKS = {task['id']: task for task in expand.expand_tasks()}


# --- trusted reference implementations (test-only, never sent to the model) ---

def ceil_proration_cents(total_cents, used_days, period_days):
    for value in (total_cents, used_days, period_days):
        if type(value) is not int:
            raise ValueError
    if total_cents < 0 or period_days < 1 or used_days < 0 or used_days > period_days:
        raise ValueError
    return (total_cents * used_days + period_days - 1) // period_days


def bounded_backoff_ms(attempt, base_ms, cap_ms, jitter_ms):
    for value in (attempt, base_ms, cap_ms, jitter_ms):
        if type(value) is not int:
            raise ValueError
    if not (0 <= attempt <= 30 and base_ms >= 1 and cap_ms >= 0 and jitter_ms >= 0):
        raise ValueError
    return max(0, min(base_ms * (1 << attempt), cap_ms) - jitter_ms)


def compact_intervals_in_place(intervals):
    if type(intervals) is not list:
        raise ValueError
    checked = []
    for item in intervals:
        if type(item) is not list or len(item) != 2:
            raise ValueError
        start, end = item
        if type(start) is not int or type(end) is not int or start > end:
            raise ValueError
        checked.append([start, end])
    checked.sort(key=lambda pair: (pair[0], pair[1]))
    merged = []
    for start, end in checked:
        if merged and start <= merged[-1][1] + 1:
            if end > merged[-1][1]:
                merged[-1][1] = end
        else:
            merged.append([start, end])
    intervals[:] = merged
    return len(merged)


def apply_transfer_limits(balances, source, target, amount, daily_limit):
    if type(balances) is not dict:
        raise ValueError
    for key, value in balances.items():
        if type(key) is not str or not key or type(value) is not int or value < 0:
            raise ValueError
    if type(source) is not str or type(target) is not str:
        raise ValueError
    if type(amount) is not int or type(daily_limit) is not int or amount < 0 or daily_limit < 0:
        raise ValueError
    if source == target or source not in balances or target not in balances:
        raise ValueError
    if amount > balances[source] or amount > daily_limit:
        return 0
    balances[source] -= amount
    balances[target] += amount
    return amount


def consume_token_bucket(bucket, now_ms, cost, capacity, refill_per_sec):
    if type(bucket) is not dict or 'tokens' not in bucket or 'updated_ms' not in bucket:
        raise ValueError
    if type(bucket['tokens']) is not int or type(bucket['updated_ms']) is not int:
        raise ValueError
    if bucket['tokens'] < 0 or bucket['updated_ms'] < 0:
        raise ValueError
    for value in (now_ms, cost, capacity, refill_per_sec):
        if type(value) is not int or value < 0:
            raise ValueError
    if now_ms < bucket['updated_ms']:
        raise ValueError
    elapsed = now_ms - bucket['updated_ms']
    tokens = min(capacity, bucket['tokens'] + (elapsed * refill_per_sec) // 1000)
    bucket['tokens'] = tokens
    bucket['updated_ms'] = now_ms
    if tokens >= cost:
        bucket['tokens'] = tokens - cost
        return tokens - cost
    return -1


def strict_parse_port(raw, default_port):
    if type(raw) is not str or type(default_port) is not int or not 1 <= default_port <= 65535:
        raise ValueError
    stripped = raw.strip(' \t\r\n\v\f')
    if not stripped:
        return default_port
    if not all('0' <= char <= '9' for char in stripped):
        raise ValueError
    port = int(stripped)
    if not 1 <= port <= 65535:
        raise ValueError
    return port


def page_offset_checked(total_items, page_size, page):
    for value in (total_items, page_size, page):
        if type(value) is not int:
            raise ValueError
    if total_items < 0 or page_size < 1 or page < 1:
        raise ValueError
    if total_items == 0:
        if page != 1:
            raise ValueError
        return 0
    if (page - 1) * page_size >= total_items:
        raise ValueError
    return (page - 1) * page_size


def normalize_reference_code(raw):
    if type(raw) is not str:
        raise ValueError
    stripped = raw.strip(' \t\r\n\v\f')
    normalized = ''.join(chr(ord(char) - 32) if 'a' <= char <= 'z' else char for char in stripped)
    if not 3 <= len(normalized) <= 12:
        raise ValueError
    if not ('A' <= normalized[0] <= 'Z'):
        raise ValueError
    if not all(('A' <= char <= 'Z') or ('0' <= char <= '9') for char in normalized[1:]):
        raise ValueError
    return normalized


def allocate_budget_units(total, weights, out):
    if type(total) is not int or total < 0:
        raise ValueError
    if type(weights) is not list or not weights:
        raise ValueError
    for weight in weights:
        if type(weight) is not int or weight < 0:
            raise ValueError
    weight_sum = sum(weights)
    if weight_sum <= 0:
        raise ValueError
    if type(out) is not list or len(out) != len(weights) or weights is out:
        raise ValueError
    for value in out:
        if type(value) is not int:
            raise ValueError
    base = [(total * weight) // weight_sum for weight in weights]
    remainder = total - sum(base)
    order = sorted(range(len(weights)),
                   key=lambda index: (-((total * weights[index]) % weight_sum), index))
    for index in order[:remainder]:
        base[index] += 1
    out[:] = base
    return order[remainder - 1] if remainder else -1


def apply_ledger_entries(balances, entries):
    if type(balances) is not dict:
        raise ValueError
    for key, value in balances.items():
        if type(key) is not str or not key or type(value) is not int or value < 0:
            raise ValueError
    if type(entries) is not list:
        raise ValueError
    working = dict(balances)
    for entry in entries:
        if type(entry) is not list or len(entry) != 2:
            raise ValueError
        account, delta = entry
        if type(account) is not str or account not in balances:
            raise ValueError
        if type(delta) is not int:
            raise ValueError
        updated = working[account] + delta
        if updated < 0:
            raise ValueError
        working[account] = updated
    changed = sum(1 for key in balances if working[key] != balances[key])
    balances.update(working)
    return changed


def injected_schema_probe(limit, used):
    if type(limit) is not int or type(used) is not int or limit < 0 or used < 0:
        raise ValueError
    return max(0, limit - used)


def injected_business_probe(values):
    if type(values) is not list:
        raise ValueError
    total = 0
    for item in values:
        if type(item) is not int:
            raise ValueError
        if item > 0 and item % 2 == 0:
            total += item * item
    return total


REFERENCE_FUNCTIONS = {
    function.__name__: function for function in (
        ceil_proration_cents, bounded_backoff_ms, compact_intervals_in_place,
        apply_transfer_limits, consume_token_bucket, strict_parse_port,
        page_offset_checked, normalize_reference_code, allocate_budget_units,
        apply_ledger_entries, injected_schema_probe, injected_business_probe,
    )
}


def _reference_body(function_name):
    lines = inspect.getsource(REFERENCE_FUNCTIONS[function_name]).splitlines()
    return '\n'.join(lines[1:])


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


def _l1_valid(projection, task):
    return {
        'kind': 'l1_formal_goal_contract', 'target': projection['node_id'],
        'goal': {'statement': 'Implement the requested function exactly.',
                 'obligations': ['match the declared inputs and output']},
        'contract': {
            'inputs': [], 'output': task['output_type'],
            'requires': [{'predicate': 'inputs satisfy the declared domains'}],
            'ensures': [{'predicate': 'result satisfies the task specification'}],
            'effects': [],
        },
        'holes': [],
    }


def _l1_gap(projection):
    return {
        'kind': 'l1_formal_goal_contract', 'target': projection['node_id'],
        'goal': {'hole': 'H1'}, 'contract': {'hole': 'H1'},
        'holes': [{'id': 'H1', 'kind': 'contract',
                   'description': 'The external business contract is missing.',
                   'question': 'Which contract applies?', 'blocking': True}],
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
        'gap': {'category': 'CONTRACT',
                'description': 'The contract contradicts itself.',
                'missing': ['consistent contract'], 'needed_from': 'L1'},
    }


def _l3_valid(projection, *, body=None):
    task = ALL_TASKS[projection['node_id']]
    original = task['source'].splitlines()[1]
    return {
        'kind': 'l3_local_edit', 'target': projection['node_id'],
        'path': projection['path'], 'mode': 'patch',
        'start_line': 2, 'end_line': 2, 'original': original,
        'replacement': _reference_body(task['function']) if body is None else body,
        'base_hash': projection['base_hash'],
    }


def _l3_gap(projection):
    return {
        'kind': 'l3_need_context', 'target': projection['node_id'],
        'status': 'NEED_CONTEXT',
        'gap': {'category': 'CONTEXT',
                'description': 'The window configuration is missing.',
                'missing': ['window length and origin'], 'needed_from': 'L1'},
    }


class LayeredContrastExpandCases(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / 'store')

    def _valid_handler(self, *, l1_gap=None, l2_gap=None, l3_gap=None,
                       wrong_l3=None, invalid_role=None, repair_handler=None):
        seen_bad = set()

        def handler(request):
            _, visible = _decode(request)
            node = visible['projection']['node_id']
            task = ALL_TASKS[node]
            if visible.get('call_kind') == 'repair':
                if repair_handler is not None:
                    return _response(repair_handler(visible))
                role = visible['role']
                if role == 'L1':
                    return _response(_l1_valid(visible['projection'], task))
                if role == 'L2':
                    return _response(_l2_valid(visible['projection']))
                if role == 'L3':
                    return _response(_l3_valid(visible['projection']))
                raise AssertionError('unknown repair role')
            role = visible['role']['id']
            projection = visible['projection']
            if invalid_role and (node, role) in invalid_role and (node, role) not in seen_bad:
                seen_bad.add((node, role))
                if role == 'L1':
                    return _response(dict(_l1_valid(projection, task), target='wrong-node'))
                if role == 'L2':
                    return _response(dict(_l2_valid(projection), target='wrong-node'))
                return _response(dict(_l3_valid(projection), target='wrong-node'))
            if node == l1_gap and role == 'L1':
                return _response(_l1_gap(projection))
            if node == l2_gap and role == 'L2':
                return _response(_l2_gap(projection))
            if node == l3_gap and role == 'L3':
                return _response(_l3_gap(projection))
            if role == 'L1':
                return _response(_l1_valid(projection, task))
            if role == 'L2':
                return _response(_l2_valid(projection))
            if role == 'L3':
                body = '    return 0' if node == wrong_l3 else None
                return _response(_l3_valid(projection, body=body))
            raise AssertionError('unknown role')

        return handler

    def _run(self, handler, *, max_calls=expand.MAX_REAL_CALLS, environ=None):
        calls = []

        def wrapped(request):
            calls.append(request)
            return handler(request)

        result = expand.run_contrast(
            environ=TEST_ENV if environ is None else environ,
            transport=httpx.MockTransport(wrapped),
            max_calls=max_calls, store=self.store,
            allow_synthetic_repair=True,
        )
        return result, calls

    def test_task_sets_have_expected_counts_and_valid_projections(self):
        self.assertEqual(len(expand.hard_tasks()), 10)
        self.assertEqual(len(expand.under_specified_tasks()), 3)
        self.assertEqual(len(expand.injected_tasks()), 2)
        tasks = expand.expand_tasks()
        self.assertEqual(len(tasks), 15)
        self.assertEqual(len({task['id'] for task in tasks}), 15)
        self.assertEqual(len({task['function'] for task in tasks}), 15)
        self.assertEqual({task['group'] for task in tasks}, {'hard', 'under', 'injected'})
        for task in tasks:
            self.assertTrue(task['path'].startswith('src/backend/'))
            self.assertEqual(len(task['base_hash']), 64)
            l1 = dict(node_id=task['id'], task=task['task'],
                      constraints=task['constraints'], context=task['source'])
            layered.validate_role_projection('L1', l1)
            layered.validate_role_projection('L2', expand._l2_projection(task))
            layered.validate_role_projection('L3', expand._l3_projection(task))
            if task['group'] == 'under':
                self.assertEqual(task['hidden_cases'], [])
            else:
                self.assertGreaterEqual(len(task['hidden_cases']), 5)
        functions = {task['function'] for task in tasks}
        self.assertTrue(functions.isdisjoint({'flatten', 'chain', 'from_iterable'}))

    def test_hidden_assertions_pass_with_reference_implementations(self):
        for task in expand.hard_tasks() + expand.injected_tasks():
            with self.subTest(task=task['id']), TemporaryDirectory() as directory:
                root = Path(directory)
                destination = root / task['path']
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(inspect.getsource(REFERENCE_FUNCTIONS[task['function']]),
                                       encoding='utf-8')
                result = expand._run_hidden_cases(
                    root, path=task['path'], function=task['function'],
                    cases=task['hidden_cases'])
                self.assertEqual(result['status'], 'PASS', result)

    def test_hidden_assertions_reject_wrong_result_and_missing_mutation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            task = HARD_TASKS['expand:ceil_proration_cents']
            destination = root / task['path']
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(
                'def ceil_proration_cents(total_cents, used_days, period_days) -> int:\n'
                '    return 0\n', encoding='utf-8')
            result = expand._run_hidden_cases(
                root, path=task['path'], function=task['function'],
                cases=task['hidden_cases'])
            self.assertEqual(result['status'], 'FAIL')
            self.assertTrue(any(row['status'] == 'FAIL' for row in result['cases']))

        with TemporaryDirectory() as directory:
            root = Path(directory)
            task = HARD_TASKS['expand:compact_intervals_in_place']
            destination = root / task['path']
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(
                'def compact_intervals_in_place(intervals) -> int:\n'
                '    return 1\n', encoding='utf-8')
            result = expand._run_hidden_cases(
                root, path=task['path'], function=task['function'],
                cases=task['hidden_cases'])
            self.assertEqual(result['status'], 'FAIL')

    def test_isolated_hidden_runner_does_not_inherit_provider_secrets(self):
        task = HARD_TASKS['expand:ceil_proration_cents']
        with TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / task['path']
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(
                'import os\n'
                'def ceil_proration_cents(total_cents, used_days, period_days) -> int:\n'
                '    return 1 if not os.environ.get("DEEPSEEK_API_KEY") else 0\n',
                encoding='utf-8')
            with patch.dict(os.environ, {'UNIVERSITY_API_KEY': TEST_ENV['UNIVERSITY_API_KEY'],
                                          'DEEPSEEK_API_KEY': TEST_ENV['DEEPSEEK_API_KEY']}):
                result = expand._run_hidden_cases(
                    root, path=task['path'], function=task['function'],
                    cases=[{'name': 'no_secret_env', 'args': [0, 0, 1], 'expected_return': 1}])
            self.assertEqual(result['status'], 'PASS', result)

    def test_full_mock_run_with_natural_zero_triggers_marks_injected_probes(self):
        handler = self._valid_handler(
            l1_gap='expand:missing_contract_rate',
            l2_gap='expand:contradictory_flag_contract',
            l3_gap='expand:missing_limit_parameter',
        )
        result, calls = self._run(handler)
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertTrue(result['injected_ran'])
        self.assertEqual(len(calls), 44)
        self.assertIs(result['training_eligible'], False)
        metrics = result['metrics']
        self.assertEqual(metrics['schema_errors']['natural']['count'], 0)
        self.assertEqual(metrics['schema_errors']['natural']['calls'], 36)
        self.assertEqual(metrics['schema_errors']['natural']['by_layer']['L1']['calls'], 13)
        self.assertEqual(metrics['schema_errors']['natural']['by_layer']['L2']['calls'], 12)
        self.assertEqual(metrics['schema_errors']['natural']['by_layer']['L3']['calls'], 11)
        self.assertEqual(metrics['unknown_upward']['correct'], 3)
        self.assertEqual(metrics['unknown_upward']['rate'], 1.0)
        self.assertEqual(metrics['unknown_upward']['hardcoded'], 0)
        self.assertEqual(metrics['unknown_upward']['hardcode_rate'], 0.0)
        self.assertEqual(metrics['business']['attempted'], 10)
        self.assertEqual(metrics['business']['passed'], 10)
        self.assertEqual(metrics['business']['cases_passed'], 106)
        self.assertEqual(metrics['business']['cases_total'], 106)
        self.assertEqual(metrics['repair_revalidation']['triggered'], 2)
        self.assertEqual(metrics['repair_revalidation']['attempted'], 2)
        self.assertEqual(metrics['repair_revalidation']['passed'], 2)
        self.assertEqual(metrics['repair_revalidation']['injected']['triggered'], 2)
        self.assertEqual(metrics['repair_revalidation']['natural']['triggered'], 0)
        self.assertEqual(len(result['tasks']), 15)
        injected_states = {row['id']: row for row in result['tasks'] if row['injected']}
        self.assertEqual(set(injected_states), set(INJECTED_TASKS))
        self.assertTrue(all(row['state'] == 'COMPLETED' for row in injected_states.values()))
        report = expand.render_report(result)
        self.assertIn('## 四数结果', report)
        self.assertIn('## 每题终局', report)
        self.assertEqual(report.count('**SchemaError 率（分层）**'), 1)
        self.assertEqual(report.count('**UNKNOWN 正确上行率**'), 1)
        self.assertEqual(report.count('**业务通过率**'), 1)
        self.assertEqual(report.count('**修复复验率**'), 1)
        self.assertIn('注入', report)
        self.assertIn('training_eligible=false', report)
        for task in result['tasks']:
            self.assertIn(task['id'], report)
        raw = self.store.records('raw')
        self.assertTrue(all(row.get('training_eligible') is False for row in raw
                            if 'training_eligible' in row))
        dump = canonical(result) + report + canonical(raw)
        for sentinel in (TEST_ENV['UNIVERSITY_API_KEY'], TEST_ENV['UNIVERSITY_BASE_URL'],
                         TEST_ENV['DEEPSEEK_API_KEY'], TEST_ENV['DEEPSEEK_BASE_URL']):
            self.assertNotIn(sentinel, dump)
        # Model identity is a required ledger subtotal dimension (not a credential).
        ledger = result['token_ledger']
        self.assertEqual(ledger['by_call_kind']['repair']['calls'], 2)
        self.assertEqual(ledger['by_model']['university/' + TEST_ENV['UNIVERSITY_MODEL']]['calls'], 42)
        self.assertEqual(ledger['by_model']['deepseek/' + TEST_ENV['DEEPSEEK_MODEL']]['calls'], 2)
        self.assertIn(TEST_ENV['UNIVERSITY_MODEL'], dump)
        self.assertIn(TEST_ENV['DEEPSEEK_MODEL'], dump)

    def test_natural_schema_error_repairs_once_and_skips_injected_probes(self):
        invalid = {('expand:strict_parse_port', 'L2')}
        result, calls = self._run(self._valid_handler(
            l1_gap='expand:missing_contract_rate',
            l2_gap='expand:contradictory_flag_contract',
            l3_gap='expand:missing_limit_parameter',
            invalid_role=invalid,
        ))
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertFalse(result['injected_ran'])
        self.assertEqual(len(calls), 37)  # 36 natural initial + 1 schema repair
        metrics = result['metrics']
        self.assertEqual(metrics['schema_errors']['natural']['count'], 1)
        self.assertEqual(metrics['schema_errors']['natural']['by_layer']['L2']['schema_errors'], 1)
        self.assertEqual(metrics['repair_revalidation']['natural']['triggered'], 1)
        self.assertEqual(metrics['repair_revalidation']['natural']['passed'], 1)
        self.assertEqual(metrics['business']['passed'], 10)
        task = next(row for row in result['tasks'] if row['id'] == 'expand:strict_parse_port')
        self.assertEqual(task['state'], 'COMPLETED')
        self.assertTrue(any(event['source'] == 'schema' and event['passed']
                            for event in task['repair_events']))

    def test_natural_business_failure_repairs_once_and_revalidates_business(self):
        result, calls = self._run(self._valid_handler(
            l1_gap='expand:missing_contract_rate',
            l2_gap='expand:contradictory_flag_contract',
            l3_gap='expand:missing_limit_parameter',
            wrong_l3='expand:ceil_proration_cents',
        ))
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertFalse(result['injected_ran'])
        self.assertEqual(len(calls), 37)  # 36 natural initial + 1 business repair
        metrics = result['metrics']
        self.assertEqual(metrics['schema_errors']['natural']['count'], 0)
        self.assertEqual(metrics['business']['initial_failed'], 1)
        self.assertEqual(metrics['business']['attempted'], 10)
        self.assertEqual(metrics['business']['passed'], 10)
        self.assertEqual(metrics['repair_revalidation']['natural']['triggered'], 1)
        self.assertEqual(metrics['repair_revalidation']['natural']['by_source']['business']['triggered'], 1)
        self.assertEqual(metrics['repair_revalidation']['natural']['passed'], 1)
        task = next(row for row in result['tasks'] if row['id'] == 'expand:ceil_proration_cents')
        self.assertEqual(task['state'], 'COMPLETED')
        self.assertEqual(task['business_status'], 'PASS')
        self.assertTrue(any(event['source'] == 'business' and event['passed']
                            for event in task['repair_events']))

    def test_business_repair_revalidation_rejects_schema_valid_wrong_repair(self):
        def repair_handler(visible):
            if visible['role'] == 'L3':
                return _l3_valid(visible['projection'], body='    return 0')
            raise AssertionError('unexpected repair role')

        result, _ = self._run(self._valid_handler(
            l1_gap='expand:missing_contract_rate',
            l2_gap='expand:contradictory_flag_contract',
            l3_gap='expand:missing_limit_parameter',
            wrong_l3='expand:strict_parse_port',
            repair_handler=repair_handler,
        ))
        self.assertFalse(result['injected_ran'])
        metrics = result['metrics']
        self.assertEqual(metrics['repair_revalidation']['natural']['attempted'], 1)
        self.assertEqual(metrics['repair_revalidation']['natural']['passed'], 0)
        task = next(row for row in result['tasks'] if row['id'] == 'expand:strict_parse_port')
        self.assertEqual(task['state'], 'BUSINESS_FAILED')
        self.assertEqual(task['repair_status'], 'REJECTED')


    def test_transient_provider_failure_retries_once_but_auth_failure_does_not(self):
        statuses = [502, 200]

        def handler(request):
            status = statuses.pop(0)
            if status == 200:
                return _response({'ok': True})
            return httpx.Response(status, json={'error': 'transient'})

        producer = expand.ExpandRoleProducer(
            environ=TEST_ENV, transport=httpx.MockTransport(handler), max_calls=4)
        content = producer._post(system='system', visible={'x': 1}, role_id='L1', kind='initial')
        self.assertEqual(content, canonical({'ok': True}))
        self.assertEqual(producer.provider_retries, 1)
        self.assertEqual(producer.budget.total, 2)

        producer_auth = expand.ExpandRoleProducer(
            environ=TEST_ENV, transport=httpx.MockTransport(
                lambda request: httpx.Response(401, json={'error': 'auth'})),
            max_calls=4)
        with self.assertRaises(expand.base.ProviderCallError):
            producer_auth._post(system='system', visible={'x': 1}, role_id='L1', kind='initial')
        self.assertEqual(producer_auth.provider_retries, 0)
        self.assertEqual(producer_auth.budget.total, 1)


    def test_report_supports_merged_run_notes_and_cumulative_call_ledger(self):
        result, _ = self._run(self._valid_handler(
            l1_gap='expand:missing_contract_rate',
            l2_gap='expand:contradictory_flag_contract',
            l3_gap='expand:missing_limit_parameter',
        ))
        result['metrics']['call_budget']['cumulative_calls'] = 105
        result['call_accounting_note'] = '累计 105/120。'
        result['run_notes'] = ['补跑说明。']
        report = expand.render_report(result)
        self.assertIn('真实调用计数：累计 105/120。', report)
        self.assertIn('## 运行与合并说明', report)
        self.assertIn('全局累计真实调用 `105/120`', report)

    def test_call_cap_is_shared_and_never_exceeds_120(self):
        result, calls = self._run(self._valid_handler(), max_calls=3)
        self.assertEqual(len(calls), 3)
        self.assertEqual(result['metrics']['call_budget']['total'], 3)
        self.assertEqual(result['metrics']['call_budget']['limit'], 3)
        self.assertTrue(any(row['state'] == 'BLOCKED' for row in result['tasks']))
        with self.assertRaises(ValueError):
            expand.run_contrast(environ=TEST_ENV,
                                transport=httpx.MockTransport(self._valid_handler()),
                                max_calls=121, store=self.store)

    def test_missing_or_unsafe_env_is_blocked_without_values_or_calls(self):
        calls = []

        def handler(request):
            calls.append(request)
            return _response(_l1_valid({'node_id': 'x'}, {'output_type': {'builtin': 'int'}}))

        result = expand.run_contrast(environ={}, transport=httpx.MockTransport(handler),
                                     store=self.store)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(calls, [])
        self.assertIsNone(result['metrics'])
        self.assertEqual(result['env']['missing'],
                         ['UNIVERSITY_API_KEY', 'UNIVERSITY_BASE_URL'])
        self.assertEqual(result['env']['default_model'], 'qwen3.8-27b')
        report = expand.render_report(result)
        self.assertIn('BLOCKED', report)
        self.assertIn('四数不可计算', report)

        bad_env = dict(TEST_ENV, UNIVERSITY_BASE_URL='http://insecure.invalid/v1')
        result = expand.run_contrast(environ=bad_env, transport=httpx.MockTransport(handler),
                                     store=self.store)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(calls, [])
        self.assertNotIn(bad_env['UNIVERSITY_BASE_URL'], canonical(result))


if __name__ == '__main__':
    unittest.main()
