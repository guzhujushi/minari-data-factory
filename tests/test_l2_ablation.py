"""Offline judgment tests for the L2 semantic ablation A/B/C.

All model interactions use httpx.MockTransport.  Hidden business assertions
run in isolated temporary directories through the same runner as production,
but candidate implementations are trusted test fixtures.  No real model,
credential, network call, Workspace mutation or training export is created.
"""
import copy
import json
import inspect
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from data_factory import l2_ablation as ablation
from data_factory import layered_contrast as contrast
from data_factory import layered_contrast_expand as expand
from data_factory import layered_harness as layered
from data_factory.common.schema import canonical
from data_factory.common.storage import Store
from data_factory.trace_ledger import TraceLedger

TEST_ENV = {
    'UNIVERSITY_API_KEY': 'sk-ABLATION_UNIV_SENTINEL_1234567890',
    'UNIVERSITY_BASE_URL': 'https://ablation-university.invalid/v1',
    'UNIVERSITY_MODEL': 'qwen3.8-27b',
    'DEEPSEEK_API_KEY': 'sk-ABLATION_REPAIR_SENTINEL_1234567890',
    'DEEPSEEK_BASE_URL': 'https://ablation-repair.invalid/v1',
    'DEEPSEEK_MODEL': 'deepseek-flash',
}
TASKS = {task['id']: task for task in ablation.tasks()}


def decode_uvarint_cursor(data, offset):
    if (type(data) is not list
            or any(type(byte) is not int or not 0 <= byte <= 255 for byte in data)
            or type(offset) is not int or offset < 0 or offset >= len(data)):
        raise ValueError
    value = 0
    shift = 0
    consumed = 0
    length = 0
    while offset + consumed < len(data):
        byte = data[offset + consumed]
        consumed += 1
        length += 1
        value |= (byte & 0x7f) << shift
        if byte & 0x80 == 0:
            if length > 1 and byte == 0:
                raise ValueError
            if value > 0xffffffff:
                raise ValueError
            return [value, offset + consumed]
        if length >= 5:
            raise ValueError
        shift += 7
    raise ValueError


def build_canonical_csv_row(fields, quote_all):
    if type(fields) is not list or type(quote_all) is not bool:
        raise ValueError
    rendered = []
    for field in fields:
        if type(field) is not str:
            raise ValueError
        if any(char in field for char in ('\r', '\n', '\x00')):
            raise ValueError
        quote = (quote_all or field == '' or field.startswith(' ')
                 or field.endswith(' ') or ',' in field or '"' in field)
        if quote:
            rendered.append('"' + field.replace('"', '""') + '"')
        else:
            rendered.append(field)
    return ','.join(rendered)


def fnv1a_shard(key, shard_count):
    if (type(key) is not str or not key or type(shard_count) is not int
            or not 1 <= shard_count <= 65536):
        raise ValueError
    try:
        raw = key.encode('utf-8')
    except UnicodeEncodeError:
        raise ValueError
    value = 2166136261
    for byte in raw:
        value ^= byte
        value = (value * 16777619) & 0xffffffff
    return value % shard_count


def acl_decision(principal, action, resource, rules):
    for value in (principal, action, resource):
        if type(value) is not str or not value:
            raise ValueError
    if type(rules) is not list:
        raise ValueError
    allowed_keys = {'principal', 'action', 'resource', 'effect', 'enabled'}
    required_keys = {'principal', 'action', 'resource', 'effect'}
    matched_allow = False
    matched_deny = False
    for rule in rules:
        if type(rule) is not dict:
            raise ValueError
        keys = set(rule)
        if not required_keys <= keys or not keys <= allowed_keys:
            raise ValueError
        for key in ('principal', 'action', 'resource'):
            if type(rule[key]) is not str or not rule[key]:
                raise ValueError
        if rule['effect'] not in {'allow', 'deny'}:
            raise ValueError
        if 'enabled' in rule and type(rule['enabled']) is not bool:
            raise ValueError
        if not rule.get('enabled', True):
            continue
        match = all(
            rule[key] == '*' or rule[key] == value
            for key, value in (('principal', principal), ('action', action), ('resource', resource))
        )
        if match:
            if rule['effect'] == 'deny':
                matched_deny = True
            else:
                matched_allow = True
    return bool(matched_allow and not matched_deny)


def bump_semver_core(version, part):
    if type(version) is not str or type(part) is not str or part not in {'major', 'minor', 'patch'}:
        raise ValueError
    segments = version.split('.')
    if len(segments) != 3:
        raise ValueError
    numbers = []
    for segment in segments:
        if not segment or not all('0' <= char <= '9' for char in segment):
            raise ValueError
        if len(segment) > 1 and segment[0] == '0':
            raise ValueError
        number = int(segment)
        if number > 2147483647:
            raise ValueError
        numbers.append(number)
    major, minor, patch = numbers
    if part == 'major':
        major, minor, patch = major + 1, 0, 0
    elif part == 'minor':
        minor, patch = minor + 1, 0
    else:
        patch += 1
    if any(value > 2147483647 for value in (major, minor, patch)):
        raise ValueError
    return f'{major}.{minor}.{patch}'


def sliding_window_max(values, window):
    if type(values) is not list or type(window) is not int or window < 1:
        raise ValueError
    if any(type(value) is not int for value in values):
        raise ValueError
    if window > len(values):
        return []
    return [max(values[start:start + window])
            for start in range(len(values) - window + 1)]


REFERENCE_FUNCTIONS = {
    'decode_uvarint_cursor': decode_uvarint_cursor,
    'build_canonical_csv_row': build_canonical_csv_row,
    'fnv1a_shard': fnv1a_shard,
    'acl_decision': acl_decision,
    'bump_semver_core': bump_semver_core,
    'sliding_window_max': sliding_window_max,
}


def _reference_body(function_name):
    lines = inspect.getsource(REFERENCE_FUNCTIONS[function_name]).splitlines()
    return '\n'.join(lines[1:])


def _l1_valid(projection):
    return {
        'kind': 'l1_formal_goal_contract', 'target': projection['node_id'],
        'goal': {'statement': 'Implement the requested backend helper exactly.',
                 'obligations': ['satisfy the declared inputs, outputs and errors']},
        'contract': {
            'inputs': [], 'output': {'builtin': 'int'},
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
                   'description': 'External contract is missing.',
                   'question': 'Which contract applies?', 'blocking': True}],
    }


def _l2_valid(projection):
    return {
        'kind': 'bir_body', 'candidate_id': 'candidate-1',
        'target': projection['node_id'],
        'function': projection['bcs']['function'],
        'body': [{'op': 'return', 'value': {'const': 0}}],
    }


def _l2_gap(projection):
    return {
        'kind': 'l2_need_context', 'target': projection['node_id'], 'status': 'UNKNOWN',
        'gap': {'category': 'CONTRACT', 'description': 'The contract is incomplete.',
                'missing': ['consistent contract'], 'needed_from': 'L1'},
    }


def _l3_valid(projection, *, body=None):
    task = TASKS[projection['node_id']]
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
        'gap': {'category': 'CONTEXT', 'description': 'Required context is missing.',
                'missing': ['additional context'], 'needed_from': 'L1'},
    }


def _decode(request):
    body = json.loads(request.content)
    visible = json.loads(body['messages'][1]['content'])
    return body, visible


def _response(content, *, model='qwen3.8-27b', usage='default'):
    if not isinstance(content, str):
        content = canonical(content)
    payload = {
        'model': model,
        'choices': [{'finish_reason': 'stop', 'message': {'content': content}}],
    }
    if usage == 'default':
        payload['usage'] = {'prompt_tokens': 11, 'completion_tokens': 13, 'total_tokens': 24}
    elif usage is not None:
        payload['usage'] = copy.deepcopy(usage)
    return httpx.Response(200, json=payload)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class Script:
    def __init__(self, *, l1_gaps=(), l2_gaps=(), l3_gaps=(), invalid=(), wrong_l3=(),
                 env_fail=(), missing_usage_once=False, first_429=False,
                 always_500_nodes=(), example_gap_nodes=(),
                 repair_wrong_l3=False, clock=None):
        self.l1_gaps = set(l1_gaps)
        self.example_gap_nodes = set(example_gap_nodes)
        self.l2_gaps = set(l2_gaps)
        self.l3_gaps = set(l3_gaps)
        if isinstance(invalid, dict):
            self.invalid_counts = {key: int(count) for key, count in invalid.items()}
        else:
            self.invalid_counts = {key: 1 for key in invalid}
        self.wrong_l3 = set(wrong_l3)
        self.env_fail = set(env_fail)
        self.missing_usage_once = missing_usage_once
        self.first_429 = first_429
        self.always_500_nodes = set(always_500_nodes)
        self.repair_wrong_l3 = repair_wrong_l3
        self.clock = clock
        self.calls = []
        self.timestamps = []
        self._seen_bad = {}
        self._did_429 = False
        self._missing_usage_done = False

    def handler(self, request):
        body, visible = _decode(request)
        role = visible['role']['id'] if isinstance(visible['role'], dict) else visible['role']
        projection = visible['projection']
        node = projection['node_id']
        kind = visible.get('call_kind', 'initial')
        model = body['model']
        self.calls.append(dict(node=node, role=role, kind=kind, model=model,
                               body=copy.deepcopy(body), projection=copy.deepcopy(projection)))
        if self.clock is not None:
            self.timestamps.append(self.clock.now)

        if node in self.always_500_nodes:
            return httpx.Response(500, json={'error': 'fixture persistent 500'})
        if self.first_429 and not self._did_429 and model == 'qwen3.8-27b' and kind == 'initial':
            self._did_429 = True
            return httpx.Response(429, json={'error': 'fixture 429'})

        def model_reply(content, provider_model):
            usage = 'default'
            if self.missing_usage_once and not self._missing_usage_done:
                self._missing_usage_done = True
                usage = None
            return _response(content, model=provider_model, usage=usage)

        if kind == 'repair':
            if role == 'L1':
                return model_reply(_l1_valid(projection), model)
            if role == 'L2':
                return model_reply(_l2_valid(projection), model)
            if role == 'L3':
                body_value = '    return 0' if self.repair_wrong_l3 else None
                return model_reply(_l3_valid(projection, body=body_value), model)
            raise AssertionError('unexpected repair role')

        if node in self.env_fail and role == 'L3':
            return httpx.Response(500, json={'error': 'fixture environment error'})
        if self.invalid_counts.get((node, role), 0) > 0:
            self.invalid_counts[(node, role)] -= 1
            if role == 'L1':
                return model_reply(dict(_l1_valid(projection), target='wrong-node'), model)
            if role == 'L2':
                return model_reply(dict(_l2_valid(projection), target='wrong-node'), model)
            return model_reply(dict(_l3_valid(projection), target='wrong-node'), model)
        if node in self.example_gap_nodes and role == 'L1':
            self._example_seen = getattr(self, '_example_seen', {})
            self._example_seen[node] = self._example_seen.get(node, 0) + 1
            if self._example_seen[node] % 2 == 1:
                gap = _l1_gap(projection)
                gap['holes'][0]['description'] = '缺少 rows 示例'
                gap['holes'][0]['question'] = '请提供 rows 示例'
                return model_reply(gap, model)
            return model_reply(_l1_valid(projection), model)
        if node in self.l1_gaps and role == 'L1':
            return model_reply(_l1_gap(projection), model)
        if node in self.l2_gaps and role == 'L2':
            return model_reply(_l2_gap(projection), model)
        if node in self.l3_gaps and role == 'L3':
            return model_reply(_l3_gap(projection), model)
        if role == 'L1':
            return model_reply(_l1_valid(projection), model)
        if role == 'L2':
            return model_reply(_l2_valid(projection), model)
        if role == 'L3':
            body_value = '    return 0' if node in self.wrong_l3 else None
            return model_reply(_l3_valid(projection, body=body_value), model)
        raise AssertionError('unexpected role')


class L2AblationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def _run(self, script, *, limit=60, max_retries=0, min_interval=0.0, clock=None,
             sleep=None, allow_synthetic=True, tasks_override=None, store_root=None,
             rate_backoff=0.0, transport_backoff=0.0, retrieval_top_n=10,
             retrieval_max_chars=32000, routing_mode='legacy', evidence_index=None):
        transport = httpx.MockTransport(script.handler)
        kwargs = dict(
            environ=TEST_ENV, transport=transport,
            store_root=store_root or (self.root / 'stores'),
            max_output_tokens=8192, timeout_seconds=360,
            min_interval_seconds=min_interval, total_call_limit=limit,
            retry_reserve_per_arm=2, max_transport_retries=max_retries,
            transport_backoff_seconds=transport_backoff,
            rate_limit_backoff_seconds=rate_backoff,
            allow_synthetic_repair=allow_synthetic,
            tasks_override=tasks_override,
            retrieval_top_n=retrieval_top_n,
            retrieval_max_chars=retrieval_max_chars,
            routing_mode=routing_mode, evidence_index=evidence_index,
        )
        if clock is not None:
            kwargs['clock'] = clock.clock
        if sleep is not None:
            kwargs['sleep'] = sleep
        return ablation.run_ablation(**kwargs)

    def test_task_set_is_six_fresh_and_reference_implementations_pass_hidden_assertions(self):
        tasks = ablation.tasks()
        self.assertEqual(len(tasks), 6)
        self.assertEqual(len({row['id'] for row in tasks}), 6)
        self.assertEqual(len({row['function'] for row in tasks}), 6)
        old_functions = {row['function'] for row in contrast.contrast_tasks()}
        old_functions.update(row['function'] for row in expand.expand_tasks())
        functions = {row['function'] for row in tasks}
        self.assertTrue(functions.isdisjoint(old_functions))
        self.assertTrue(functions.isdisjoint({'flatten', 'chain', 'from_iterable'}))
        holdout = json.loads((Path(__file__).resolve().parents[1] / 'reports' / 'data_factory'
                              / 'holdout-20' / 'inputs.json').read_text(encoding='utf-8'))
        holdout_targets = {row['task']['target'].removeprefix('holdout-') for row in holdout}
        self.assertTrue(functions.isdisjoint(holdout_targets))

        for task in tasks:
            with self.subTest(task=task['id']):
                self.assertGreaterEqual(len(task['hidden_cases']), 9)
                layered.validate_role_projection('L1', ablation._l1_projection(task))
                layered.validate_role_projection('L2', ablation._l2_projection(task))
                layered.validate_role_projection('L3', ablation._l3_projection(task, arm='A'))
                layered.validate_role_projection('L3', ablation._l3_projection(task, arm='B', l1_content={'x': 1}))
                projection_dump = canonical([
                    ablation._l1_projection(task),
                    ablation._l2_projection(task),
                    ablation._l3_projection(task, arm='A'),
                    ablation._l3_projection(task, arm='B', l1_content={'x': 1}),
                ])
                self.assertNotIn('hidden_cases', projection_dump)
                self.assertNotIn('expected_return', projection_dump)
                for case in task['hidden_cases']:
                    self.assertNotIn(canonical(case), projection_dump)
                with TemporaryDirectory() as directory:
                    root = Path(directory)
                    destination = root / task['path']
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_text(inspect.getsource(REFERENCE_FUNCTIONS[task['function']]),
                                           encoding='utf-8')
                    result = expand._run_hidden_cases(
                        root, path=task['path'], function=task['function'],
                        cases=task['hidden_cases'],
                    )
                    self.assertEqual(result['status'], 'PASS', result)

        # A wrong implementation must be rejected by the hidden assertions.
        with TemporaryDirectory() as directory:
            root = Path(directory)
            task = TASKS['ablation:semver_bump']
            destination = root / task['path']
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(
                'def bump_semver_core(version, part) -> str:\n    return "0.0.0"\n',
                encoding='utf-8',
            )
            result = expand._run_hidden_cases(
                root, path=task['path'], function=task['function'], cases=task['hidden_cases'])
            self.assertEqual(result['status'], 'FAIL')

    def test_arm_c_l2_projection_uses_real_retrieval_without_binding(self):
        task = TASKS['ablation:canonical_csv_row']
        script = Script()
        result = self._run(script, tasks_override=[task], retrieval_top_n=3,
                           retrieval_max_chars=12000)
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertEqual(result['retrieval']['top_n'], 3)
        self.assertEqual(result['retrieval']['max_chars'], 12000)
        self.assertIs(result['retrieval']['binding_authorized'], False)
        self.assertIs(result['retrieval']['training_eligible'], False)

        l2_calls = [call for call in script.calls
                    if call['node'] == task['id'] and call['role'] == 'L2']
        self.assertEqual(len(l2_calls), 1)
        projection = l2_calls[0]['projection']
        self.assertEqual(projection['primitives'], [])
        self.assertEqual([row['id'] for row in projection['symbol_scope']['external']],
                         task['symbols'])
        self.assertNotIn('只使用', projection['task'])
        self.assertFalse(any(row.endswith('/sym:result') for row in projection['bcs']['symbols']))
        retrieved = projection['primitive_projection']
        self.assertEqual(retrieved['evidence']['top_n'], 3)
        self.assertEqual(retrieved['evidence']['max_chars'], 12000)
        self.assertTrue(retrieved['evidence']['injection']['injected_ids'])
        self.assertLessEqual(retrieved['evidence']['injection']['returned_count'], 3)
        self.assertFalse(retrieved['evidence']['binding_authorized'])
        self.assertFalse(retrieved['evidence']['execution_eligible'])
        self.assertTrue(retrieved['evidence']['catalog']['digest'])
        self.assertTrue(retrieved['evidence']['providers']['digest'])
        self.assertEqual(retrieved['evidence']['injection']['formal_ids'], [])
        self.assertTrue(all(row['candidate_class'] == 'reference_candidate'
                            for row in retrieved['reference_candidates']))

    def test_three_arm_sequences_rotation_budget_and_decoding_params(self):
        script = Script()
        result = self._run(script)
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertIs(result['training_eligible'], False)
        self.assertEqual(result['precomputed_budget']['first_pass_by_arm'],
                         {'A': 6, 'B': 12, 'C': 18})
        self.assertEqual(result['precomputed_budget']['first_pass_total'], 36)
        self.assertEqual(result['precomputed_budget']['repair_cap_total'], 18)
        self.assertEqual(result['precomputed_budget']['total_call_hard_limit'], 60)
        self.assertEqual(result['precomputed_budget']['per_arm_hard_limit'],
                         {'A': 14, 'B': 20, 'C': 26})
        self.assertEqual(result['actual_budget']['global_http_attempts'], 36)

        # Exact rotated arm order: task block order is A,B,C / B,C,A / C,A,B ...
        blocks = []
        current = None
        for call in script.calls:
            if current is None or current[0] != call['node']:
                current = (call['node'], [])
                blocks.append(current)
            current[1].append(call)
        self.assertEqual(len(blocks), 6)
        sequences = {'A': ['L3'], 'B': ['L1', 'L3'], 'C': ['L1', 'L2', 'L3']}
        for index, (node, calls) in enumerate(blocks):
            order = list(ablation.ARMS[index % 3:] + ablation.ARMS[:index % 3])
            cursor = 0
            for arm in order:
                expected = sequences[arm]
                got = [row['role'] for row in calls[cursor:cursor + len(expected)]]
                self.assertEqual(got, expected, (node, arm, calls))
                cursor += len(expected)
            self.assertEqual(cursor, len(calls))

        for call in script.calls:
            body = call['body']
            self.assertEqual(body['model'], 'qwen3.8-27b')
            self.assertEqual(body['temperature'], 0)
            self.assertIs(body['stream'], False)
            self.assertEqual(body['response_format'], {'type': 'json_object'})
            self.assertEqual(body['max_tokens'], 8192)

        # A gets the full task; B embeds L1; C receives L2 as structured upstream.
        first = TASKS['ablation:uvarint_cursor']
        a_l3 = next(call for call in script.calls
                    if call['node'] == first['id'] and call['role'] == 'L3'
                    and call['kind'] == 'initial')
        self.assertNotIn('upstream', a_l3['projection'])
        self.assertIn('decode_uvarint_cursor', a_l3['projection']['task'])
        b_l3 = next(call for call in script.calls
                    if call['node'] == first['id'] and call['role'] == 'L3'
                    and 'L1 上游正式化输出' in canonical(call['projection'].get('constraints')))
        self.assertIn('上游 L1 目标/契约', canonical(b_l3['projection']['constraints']))
        self.assertNotIn('upstream', b_l3['projection'])
        c_l3 = next(call for call in script.calls
                    if call['node'] == first['id'] and call['role'] == 'L3'
                    and call['projection'].get('upstream'))
        self.assertEqual(c_l3['projection']['upstream']['from_role'], 'L2')
        self.assertEqual(result['arms']['A']['metrics']['first_pass']['business_passed'], 6)
        self.assertEqual(result['arms']['B']['metrics']['first_pass']['business_passed'], 6)
        self.assertEqual(result['arms']['C']['metrics']['first_pass']['business_passed'], 6)
        self.assertEqual(result['arms']['A']['token_ledger']['total_calls'], 6)
        self.assertEqual(result['arms']['B']['token_ledger']['total_calls'], 12)
        self.assertEqual(result['arms']['C']['token_ledger']['total_calls'], 18)
        self.assertEqual(result['arms']['A']['token_ledger']['by_model']['university/qwen3.8-27b']['calls'], 6)

    def test_business_repair_is_identical_and_one_shot_for_all_three_arms(self):
        bad_task = list(TASKS)[0]
        script = Script(wrong_l3={bad_task})
        result = self._run(script, tasks_override=[TASKS[bad_task]])
        self.assertEqual(result['status'], 'COMPLETED')
        # One-task smoke: A 1, B 2, C 3 Qwen originals = 6; all three fail
        # business once and each gets exactly one DeepSeek repair = 3.
        self.assertEqual(len(script.calls), 9)
        repair_calls = [call for call in script.calls if call['kind'] == 'repair']
        self.assertEqual(len(repair_calls), 3)
        self.assertTrue(all(call['model'] == 'deepseek-flash' for call in repair_calls))
        self.assertTrue(all(call['role'] == 'L3' for call in repair_calls))
        for arm in ablation.ARMS:
            metrics = result['arms'][arm]['metrics']
            self.assertEqual(metrics['first_pass']['business_passed'], 0)
            self.assertEqual(metrics['post_repair']['business_passed'], 1)
            self.assertEqual(metrics['repair']['attempted'], 1)
            self.assertEqual(metrics['repair']['passed'], 1)
            self.assertEqual(metrics['repair']['by_source']['business']['attempted'], 1)
            self.assertEqual(result['arms'][arm]['token_ledger']['by_model']['deepseek/deepseek-flash']['calls'], 1)
            task = result['arms'][arm]['tasks'][0]
            self.assertEqual(len(task['repair_events']), 1)
            self.assertEqual(task['repair_events'][0]['source'], 'business')
            self.assertTrue(task['repair_events'][0]['passed'])
        self.assertEqual(result['arms']['A']['failure_routing']['by_route'].get('REPAIR_BUSINESS'), 1)
        self.assertEqual(result['arms']['B']['failure_routing']['by_route'].get('REPAIR_BUSINESS'), 1)
        self.assertEqual(result['arms']['C']['failure_routing']['by_route'].get('REPAIR_BUSINESS'), 1)

    def test_one_repair_cap_spans_l1_schema_and_l3_business_for_same_task(self):
        task_id = list(TASKS)[2]
        script = Script(invalid={(task_id, 'L1'): 2}, wrong_l3={task_id})
        result = self._run(script, tasks_override=[TASKS[task_id]])
        # B and C use L1: schema repair consumes the one repair slot, then L3 is
        # allowed to run with the repaired L1, fails business, and gets no second repair.
        # A skips L1: its first L3 business failure gets one repair and passes.
        repair_calls = [call for call in script.calls if call['kind'] == 'repair']
        models = [call['model'] for call in repair_calls]
        self.assertEqual(models.count('deepseek-flash'), 3)
        for arm in ('B', 'C'):
            arm_row = result['arms'][arm]
            task = arm_row['tasks'][0]
            self.assertEqual(task['state'], 'BUSINESS_FAILED')
            events = task['repair_events']
            self.assertTrue(any(event['source'] == 'schema' and event['passed'] for event in events))
            self.assertFalse(any(event['source'] == 'business' and event['attempted'] for event in events))
            self.assertEqual(arm_row['token_ledger']['by_call_kind']['repair']['calls'], 1)
            self.assertEqual(arm_row['metrics']['first_pass']['schema_errors'], 1)
            self.assertEqual(arm_row['metrics']['post_repair']['business_passed'], 0)
        a_task = result['arms']['A']['tasks'][0]
        self.assertEqual(a_task['state'], 'COMPLETED')
        self.assertEqual(a_task['repair_events'][0]['source'], 'business')
        self.assertEqual(result['arms']['A']['metrics']['first_pass']['business_passed'], 0)
        self.assertEqual(result['arms']['A']['metrics']['post_repair']['business_passed'], 1)

    def test_unknown_and_environment_errors_never_call_deepseek(self):
        task_ids = list(TASKS)
        script = Script(l1_gaps={task_ids[0]}, l2_gaps={task_ids[1]},
                        env_fail={task_ids[2]})
        result = self._run(script, tasks_override=[TASKS[task_id] for task_id in task_ids[:3]])
        repair_calls = [call for call in script.calls if call['kind'] == 'repair']
        self.assertEqual(repair_calls, [])
        # A does not call L1/L2; B sees L1 gap; C sees L1 gap and then L2 gap.
        self.assertEqual(result['arms']['A']['tasks'][0]['state'], 'COMPLETED')
        self.assertEqual(result['arms']['B']['tasks'][0]['state'], 'UPWARD_GAP')
        self.assertEqual(result['arms']['C']['tasks'][0]['state'], 'UPWARD_GAP')
        self.assertEqual(result['arms']['A']['tasks'][1]['state'], 'COMPLETED')
        self.assertEqual(result['arms']['B']['tasks'][1]['state'], 'COMPLETED')
        self.assertEqual(result['arms']['C']['tasks'][1]['state'], 'UPWARD_GAP')
        for arm in ablation.ARMS:
            self.assertEqual(result['arms'][arm]['tasks'][2]['state'], 'ENVIRONMENT_ERROR')
            self.assertEqual(result['arms'][arm]['metrics']['repair']['attempted'], 0)
            self.assertEqual(result['arms'][arm]['metrics']['first_pass']['environment_errors'], 1)
        self.assertEqual(result['status'], 'PARTIAL')
        self.assertEqual(result['arms']['C']['failure_routing']['by_route'].get('UPWARD_NO_REPAIR'), 2)
        self.assertEqual(result['arms']['A']['failure_routing']['by_route'].get('ENVIRONMENT_REPORT_ONLY'), 1)

    def test_global_call_cap_stops_immediately_and_never_exceeds_limit(self):
        script = Script()
        result = self._run(script, limit=4)
        self.assertEqual(len(script.calls), 4)
        self.assertEqual(result['actual_budget']['global_http_attempts'], 4)
        self.assertEqual(result['global_budget']['total'], 4)
        self.assertEqual(result['global_budget']['limit'], 4)
        self.assertEqual(result['status'], 'PARTIAL')
        self.assertEqual(result['stop_reason'], 'global_hard_limit_reached')
        self.assertTrue(any(task['state'] == 'BLOCKED'
                            for arm in ablation.ARMS for task in result['arms'][arm]['tasks']))
        self.assertLessEqual(result['global_budget']['total'], 4)

    def test_resume_replays_completed_calls_and_rerun_issues_zero_http(self):
        task_list = ablation.tasks()
        shared_root = self.root / 'resume-stores'
        first_script = Script()
        first = self._run(first_script, limit=4, tasks_override=task_list, store_root=shared_root)
        self.assertEqual(len(first_script.calls), 4)
        self.assertEqual(first['status'], 'PARTIAL')
        # First run completes A (1), B (2), and C's L1 (1): 4 logical calls.
        self.assertEqual(first['arms']['A']['token_ledger']['total_calls'], 1)
        self.assertEqual(first['arms']['B']['token_ledger']['total_calls'], 2)
        self.assertEqual(first['arms']['C']['token_ledger']['total_calls'], 1)

        second_script = Script()
        second = self._run(second_script, limit=60, tasks_override=task_list, store_root=shared_root)
        self.assertEqual(len(second_script.calls), 32)
        self.assertEqual(second['status'], 'COMPLETED')
        self.assertEqual(sum(second['arms'][arm]['resume']['new_http_attempts']
                             for arm in ablation.ARMS), 32)
        self.assertEqual(sum(second['arms'][arm]['resume']['new_ledger_calls']
                             for arm in ablation.ARMS), 32)
        total_ledger_calls = sum(second['arms'][arm]['token_ledger']['total_calls']
                                 for arm in ablation.ARMS)
        self.assertEqual(total_ledger_calls, 36)
        self.assertEqual(second['actual_budget']['global_http_attempts'], 36)
        self.assertEqual(second['arms']['A']['resume']['prior_ledger_calls'], 1)
        self.assertEqual(second['arms']['B']['resume']['prior_ledger_calls'], 2)
        self.assertEqual(second['arms']['C']['resume']['prior_ledger_calls'], 1)

        third_script = Script()
        third = self._run(third_script, limit=60, tasks_override=task_list, store_root=shared_root)
        self.assertEqual(third_script.calls, [])
        self.assertEqual(third['status'], 'COMPLETED')
        self.assertEqual(sum(third['arms'][arm]['token_ledger']['total_calls']
                             for arm in ablation.ARMS), 36)

    def test_429_backoff_rate_limit_and_transport_retry_are_counted(self):
        clock = FakeClock()
        task_list = [ablation.tasks()[0]]
        script = Script(first_429=True, clock=clock)
        result = self._run(script, limit=20, max_retries=2, min_interval=6.8,
                           clock=clock, sleep=clock.sleep, tasks_override=task_list,
                           rate_backoff=15.0)
        self.assertEqual(result['status'], 'COMPLETED')
        qwen_calls = [call for call in script.calls if call['model'] == 'qwen3.8-27b']
        self.assertEqual(len(qwen_calls), 7)  # 6 logical + 1 rate-limit retry
        self.assertEqual(result['actual_budget']['global_http_attempts'], 7)
        self.assertEqual(result['arms']['A']['call_budget']['total'], 2)  # 1 logical + 1 retry
        # Per-arm logical calls are unchanged by the internal retry.
        self.assertEqual(result['arms']['A']['token_ledger']['total_calls'], 1)
        self.assertEqual(result['arms']['B']['token_ledger']['total_calls'], 2)
        self.assertEqual(result['arms']['C']['token_ledger']['total_calls'], 3)
        a_retries = result['arms']['A']['retry_events']
        self.assertEqual(len(a_retries), 1)
        self.assertEqual(a_retries[0]['retry_reason'], 'rate_limit')
        self.assertEqual(a_retries[0]['backoff_seconds'], 15.0)
        self.assertGreaterEqual(len(clock.sleeps), 1)
        self.assertIn(15.0, clock.sleeps)
        # Every actual Qwen request start is separated by at least the limiter interval.
        for left, right in zip(script.timestamps, script.timestamps[1:]):
            self.assertGreaterEqual(right - left + 1e-9, 6.8)

        # A persistent 500 with max_retries=1 consumes exactly two budgeted attempts.
        transport_script = Script(always_500_nodes={task_list[0]['id']})
        clock2 = FakeClock()
        result2 = self._run(transport_script, limit=60, max_retries=1, min_interval=0.0,
                            clock=clock2, sleep=clock2.sleep, tasks_override=task_list,
                            store_root=self.root / 'transport-stores')
        # The first arm A attempts the L3 call twice (500 + retry 500), then is
        # classified as ENVIRONMENT_ERROR; no DeepSeek repair is attempted.
        self.assertEqual(len(transport_script.calls), 6)  # each arm: first attempt 500 + one counted retry

        self.assertEqual(result2['arms']['A']['metrics']['first_pass']['environment_errors'], 1)
        self.assertEqual(result2['arms']['A']['metrics']['repair']['attempted'], 0)
        self.assertEqual(result2['arms']['A']['total_transport_retries'], 1)
        self.assertTrue(any(event['retry_reason'] == 'transport'
                            for event in result2['arms']['A']['retry_events']))

    def test_retry_cap_includes_retries_and_stops_at_global_limit(self):
        task_list = [ablation.tasks()[0]]
        script = Script(always_500_nodes={task_list[0]['id']})
        result = self._run(script, limit=2, max_retries=5, min_interval=0.0,
                           tasks_override=task_list)
        self.assertEqual(len(script.calls), 2)
        self.assertEqual(result['actual_budget']['global_http_attempts'], 2)
        self.assertEqual(result['global_budget']['total'], 2)
        self.assertEqual(result['stop_reason'], 'global_hard_limit_reached')
        self.assertEqual(result['arms']['A']['total_transport_retries'], 1)

    def test_ledger_aggregation_repair_trace_report_and_no_secret_leak(self):
        bad_task = list(TASKS)[0]
        script = Script(wrong_l3={bad_task}, missing_usage_once=True)
        result = self._run(script)
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertEqual(len([call for call in script.calls if call['kind'] == 'repair']), 3)
        for arm in ablation.ARMS:
            ledger = result['arms'][arm]['token_ledger']
            self.assertEqual(ledger['by_model']['university/qwen3.8-27b']['calls'],
                             {'A': 6, 'B': 12, 'C': 18}[arm])
            self.assertEqual(ledger['by_model']['deepseek/deepseek-flash']['calls'], 1)
            self.assertEqual(ledger['by_call_kind']['repair']['calls'], 1)
            if arm == 'A':
                self.assertGreaterEqual(ledger['estimated_calls'], 1)
            self.assertEqual(result['arms'][arm]['metrics']['first_pass']['business_passed'], 5)
            self.assertEqual(result['arms'][arm]['metrics']['post_repair']['business_passed'], 6)
            self.assertEqual(result['arms'][arm]['metrics']['repair']['passed'], 1)
            self.assertEqual(result['arms'][arm]['metrics']['repair']['attempted'], 1)
            self.assertEqual(result['arms'][arm]['failure_routing']['by_category'].get('BUSINESS_SEMANTIC'), 1)
            self.assertEqual(result['arms'][arm]['failure_routing']['by_route'].get('REPAIR_BUSINESS'), 1)
        report = ablation.render_report(result)
        for needle in ('预算预计算与实际账本', '主/次指标', '逐题配对表',
                       'L2 增益与代价', '调用与 Token 账本', '失败类别与修复路由',
                       'training_eligible=false', 'qwen3.8-27b', 'deepseek-flash'):
            self.assertIn(needle, report)
        for task_id in TASKS:
            self.assertIn(task_id, report)
        self.assertNotIn('hidden_cases', canonical(result))
        self.assertNotIn('expected_return', report)
        for task in TASKS.values():
            for case in task['hidden_cases']:
                self.assertNotIn(case['name'], report)
        store_dump = canonical([row for arm in ablation.ARMS
                                for row in Store(self.root / 'stores' / arm).records('raw')])
        dump = canonical(result) + report + store_dump
        for secret in (TEST_ENV['UNIVERSITY_API_KEY'], TEST_ENV['UNIVERSITY_BASE_URL'],
                       TEST_ENV['DEEPSEEK_API_KEY'], TEST_ENV['DEEPSEEK_BASE_URL']):
            self.assertNotIn(secret, dump)

    def test_preflight_and_blocked_paths_make_zero_calls_and_render_budget(self):
        calls = []

        def handler(request):
            calls.append(request)
            return _response(_l3_valid({'node_id': list(TASKS)[0], 'path': TASKS[list(TASKS)[0]]['path'],
                                        'base_hash': TASKS[list(TASKS)[0]]['base_hash']}))

        preflight = ablation.run_ablation(
            environ=TEST_ENV, transport=httpx.MockTransport(handler),
            store_root=self.root / 'preflight', preflight_only=True,
        )
        self.assertEqual(preflight['status'], 'PREFLIGHT')
        self.assertEqual(calls, [])
        self.assertEqual(preflight['precomputed_budget']['planned_logical_total'], 54)
        report = ablation.render_report(preflight)
        self.assertIn('真实调用前预检账本', report)
        self.assertIn('真实调用 0', report)

        blocked = ablation.run_ablation(
            environ={}, transport=httpx.MockTransport(handler),
            store_root=self.root / 'blocked',
        )
        self.assertEqual(blocked['status'], 'BLOCKED')
        self.assertEqual(calls, [])
        self.assertEqual(blocked['env']['missing'],
                         ['UNIVERSITY_API_KEY', 'UNIVERSITY_BASE_URL'])
        self.assertIn('BLOCKED', ablation.render_report(blocked))


    def test_evidence_routing_new_mode_uses_resolve_l1_and_compensates_once_per_arm(self):
        task = TASKS['ablation:canonical_csv_row']
        index = {
            'required_slots': {
                'rows': {'owner': 'L1', 'critical': True, 'source': 'task',
                         'snapshot': 'ablation-snap'},
            },
            'slots': {'rows': {'present': True, 'projected': True}},
            'evidence_refs': ['ev-ablation-rows'],
        }
        script = Script(example_gap_nodes={task['id']})
        result = self._run(
            script, tasks_override=[task], routing_mode='evidence',
            evidence_index={task['id']: index},
        )
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertEqual(result['routing_policy']['mode'], 'evidence')
        self.assertTrue(result['routing_policy']['evidence_gate'])
        self.assertFalse(result['routing_policy']['scoring_truth_in_decisions'])
        self.assertIs(result['training_eligible'], False)
        # B and C each resolve L1 once, compensate exactly once, then continue.
        for arm in ('B', 'C'):
            self.assertEqual(result['arms'][arm]['metrics']['first_pass']['business_passed'], 1)
            self.assertEqual(result['arms'][arm]['tasks'][0]['state'], 'COMPLETED')
        l1_calls = [call for call in script.calls if call['role'] == 'L1']
        self.assertEqual(len(l1_calls), 4)  # B: 2, C: 2
        for arm in ('B', 'C'):
            ledger = TraceLedger(Store(self.root / 'stores' / arm))
            calls = ledger.completed_calls(result['arms'][arm]['run_id'])
            self.assertEqual(sum(1 for row in calls
                                 if row.get('layer') == 'L1'
                                 and row.get('call_kind') == 'compensation'), 1)
        resolved = [row for row in Store(self.root / 'stores' / 'B').records('raw')
                    if row.get('kind') == 'layered-l1-resolution']
        self.assertTrue(resolved)
        for row in resolved:
            self.assertEqual(row['event']['category'], None)
            self.assertIn(row['event']['reason'], {'exampleOnly', 'ready'})
            dumped = canonical(row)
            for hidden in task['hidden_cases']:
                self.assertNotIn(hidden['name'], dumped)
            self.assertNotIn('expected_return', dumped)
            self.assertIs(row['training_eligible'], False)


if __name__ == '__main__':
    unittest.main()
