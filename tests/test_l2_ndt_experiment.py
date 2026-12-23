"""Offline acceptance for df-l2-ndt-experiment.

All model interactions use httpx.MockTransport with zero real network or paid
calls.  Tests cover N/D/T orchestration with one shared L1 and one frozen
retrieval projection, the 48-attempt/token budget hard caps, probe-gate halt,
independent conversion-equivalence checks, missing-fact handling, provenance,
resume replay, and report rendering.  Every record stays training_eligible=False.
"""
import ast
import copy
import hashlib
import json
import re
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from jsonschema import Draft202012Validator

from data_factory import cp_minimal as cp
from data_factory import gap_compensation as gaps
from data_factory import l2_ablation as ablation
from data_factory import l2_behavior_plan as bp
from data_factory import l2_ndt_experiment as ndt
from data_factory import layered_harness as layered
from data_factory import retrieval_v012 as retrieval
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.retrieval_v012 import PrimitiveCandidateProjector
from data_factory.retriever import DEFAULT_QUERY_EXPANSIONS
from data_factory.runtime_metrics import legacy_binding_counts

TEST_ENV = {
    'UNIVERSITY_API_KEY': 'test-university-key',
    'UNIVERSITY_BASE_URL': 'https://ndt-university.invalid/v1',
    'UNIVERSITY_MODEL': 'qwen3.8-27b',
    'DEEPSEEK_API_KEY': 'test-deepseek-key',
    'DEEPSEEK_BASE_URL': 'https://ndt-repair.invalid/v1',
    'DEEPSEEK_MODEL': 'deepseek-flash',
}

NL_PLAN = (
    '步骤:\n'
    '1. 校验 x 为精确整数。\n'
    '2. 计算并返回 x + 1。\n'
    '义务:\n'
    '- 返回 x + 1 的精确整数结果。\n'
    '- 不修改输入。\n'
    '分支:\n'
    '- 无\n'
    '异常:\n'
    '- 无\n'
    '数据依赖:\n'
    '- 输入 x\n'
    '状态:\n'
    '- 无\n'
    '副作用:\n'
    '- 无\n'
    '返回:\n'
    '- 精确整数 x + 1\n'
)

BIR_PLAN = {
    'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
    'target': None, 'goal_ref': 'L1:goal', 'contract_ref': 'L1:contract',
    'steps': [{
        'id': 'inc', 'kind': 'implementation_obligation',
        'proposal_ref': 'proposal:test.tiny_inc',
        'inputs': ['fn:tiny_inc/sym:x'], 'output': 'result',
        'constraints': ['返回 x + 1 的精确整数结果', '不修改输入'],
        'allowed_effects': [],
        'verification_obligations': ['返回 x + 1 的精确整数结果', '不修改输入'],
    }],
    'proposals': [{
        'kind': 'primitive_suggestion', 'name': 'test.tiny_inc',
        'needed_function': 'Increment x', 'inputs': [{'builtin': 'int'}],
        'output': {'builtin': 'int'}, 'requires': [], 'ensures': ['返回 x + 1'],
        'effects': [], 'related_task': None,
    }],
    'return': 'result',
}


def _tiny_l1(node):
    return {
        'kind': 'l1_formal_goal_contract', 'target': node,
        'goal': {'statement': 'Return x + 1.', 'obligations': ['return exact x+1']},
        'contract': {
            'inputs': [{'name': 'x', 'type': {'builtin': 'int'}}],
            'output': {'builtin': 'int'},
            'requires': [{'predicate': 'x is exact int'}],
            'ensures': [{'predicate': 'result == x + 1'}],
            'effects': [],
        },
        'holes': [],
    }


def _tiny_task(task_id, *, probe=True, missing=False):
    task = ablation._task_record(
        task_id=task_id, function='tiny_inc', path='src/tiny.py',
        signature='x: int', return_type='int',
        description='实现 tiny_inc(x: int) -> int：返回 x + 1 的精确整数结果。不得修改输入。',
        constraints=['纯函数，不修改输入', '只使用 Python 标准语法'],
        hidden_cases=[
            ablation._case('one', [1], expected_return=2, has_return=True),
            ablation._case('two', [-3], expected_return=-2, has_return=True),
        ],
    )
    task.update(
        category='probe' if probe else 'cp', probe=probe,
        specified=not missing,
        oracle_type=('missing_fact_gap' if missing else 'hidden_assertions'),
        cp_match_kind=('probe_regression' if probe else
                       'missing_fact' if missing else 'fixture_test'),
        missing_facts=['frozen exclusion table content'] if missing else [],
        hidden_obligations=[{
            'id': 'O1', 'statement': 'returns x + 1',
            'match_terms': ['x + 1', 'x+1', '加一', 'increment'],
        }],
        expected_semantics=dict(pure=True, exception_terms=['valueerror'],
                                forbidden_claims=[]),
        source_refs=[{
            'repo': 'l2-ablation-task-fixture', 'path': task['path'],
            'sha256': digest(task['source']), 'line': 1,
            'end_line': len(task['source'].splitlines()),
            'source_kind': 'synthetic_experiment', 'experiment_source': True,
            'fixture_id': task_id, 'training_eligible': False,
        }],
    )
    task['source_provenance'] = bp.source_provenance_summary(task['source_refs'])
    if missing:
        task['hidden_cases'] = []
    return task


def _make_handler(options=None):
    opts = dict(options or {})
    state = {'calls': []}

    def handler(request):
        body = json.loads(request.content)
        system = body['messages'][0]['content']
        user = json.loads(body['messages'][1]['content'])
        projection = user.get('projection') or {}
        node = projection.get('node_id')
        role = user.get('role')
        role_id = role['id'] if isinstance(role, dict) else role
        call_kind = user.get('call_kind')
        schema_text = system + '\n' + canonical(user.get('response_schema') or {})
        state['calls'].append(dict(role=role_id, node=node, call_kind=call_kind,
                                   schema=('nl' if 'l2_natural_plan' in schema_text else
                                           'review' if 'ndt_equivalence_review_v1' in schema_text else
                                           'bir' if 'l2_behavior_plan' in schema_text else
                                           'other')))
        if opts.get('rate_limit_once') and role_id == 'L2' and not state.get('rate_limited'):
            state['rate_limited'] = True
            return httpx.Response(429, json={'error': 'rate limited'})
        if role_id == 'L1':
            if node in set(opts.get('example_gap_nodes') or []):
                seen = state.setdefault('l1_seen', {})
                seen[node] = seen.get(node, 0) + 1
                content = _tiny_l1(node)
                if seen[node] % 2 == 1:
                    content['holes'] = [{
                        'id': 'H1', 'kind': 'implementation',
                        'description': '缺少 rows 示例', 'question': '请提供 rows 示例',
                        'blocking': True,
                    }]
            elif node in set(opts.get('l1_gap_nodes') or []):
                content = {
                    'kind': 'l1_formal_goal_contract', 'target': node,
                    'goal': {'hole': 'H1'}, 'contract': {'hole': 'H1'},
                    'holes': [{'id': 'H1', 'kind': 'decision',
                               'description': '缺少冻结排除表内容',
                               'question': '请提供排除表', 'blocking': True,
                               'acceptance': '提供排除表内容'}],
                }
            else:
                content = _tiny_l1(node)
        elif role_id == 'L2':
            is_review = 'ndt_equivalence_review_v1' in schema_text
            is_nl = 'l2_natural_plan' in schema_text
            is_conv = '待转换的 N 组 NL 计划' in str(projection.get('task') or '')
            if is_review:
                eq = bool(opts.get('review_equivalent', True))
                dims = {dim: {'added': [], 'removed': [], 'changed': []}
                        for dim in ('obligations', 'branches', 'exceptions',
                                    'data_dependencies', 'state', 'side_effects')}
                if not eq:
                    dims['obligations']['removed'] = ['独立评审认为遗漏义务']
                content = {'kind': 'ndt_equivalence_review_v1', 'target': node,
                           'dimensions': dims, 'equivalent': eq,
                           'conversion_loss': not eq,
                           'summary': 'equivalent' if eq else 'conversion loss'}
            elif (node in set(opts.get('invalid_l2_nodes') or [])
                  and (call_kind != 'repair' or opts.get('invalid_l2_always'))):
                content = {'bad': 'schema'}
            elif (node in set(opts.get('invalid_bir_nodes') or [])
                  and not is_nl and call_kind != 'repair'):
                content = {'bad': 'schema'}
            elif node in set(opts.get('l2_gap_nodes') or []):
                content = {
                    'kind': 'l2_need_context', 'target': node,
                    'status': 'NEED_CONTEXT',
                    'gap': {'category': 'INFORMATION',
                            'description': '缺少冻结排除表内容',
                            'missing': ['reports/data_factory/EXCLUSION_v0.1.md'],
                            'needed_from': 'external'},
                }
            elif is_nl:
                content = {'kind': 'l2_natural_plan',
                           'schema_version': 'l2_natural_plan_v1',
                           'target': node, 'plan_text': opts.get('nl_plan', NL_PLAN)}
            else:
                content = copy.deepcopy(BIR_PLAN)
                content['target'] = node
                content['proposals'][0]['related_task'] = node
                if opts.get('bir_plan') is not None:
                    content = copy.deepcopy(opts['bir_plan'])
                    content['target'] = node
                del is_conv
        elif role_id == 'L3':
            if (node in set(opts.get('invalid_l3_nodes') or [])
                    and call_kind != 'repair'):
                content = {'bad': 'schema'}
            elif node in set(opts.get('l3_gap_nodes') or []):
                content = {
                    'kind': 'l3_need_context', 'target': node,
                    'status': 'NEED_CONTEXT',
                    'gap': {'category': 'CONTEXT',
                            'description': '缺少冻结排除表内容',
                            'missing': ['reports/data_factory/EXCLUSION_v0.1.md'],
                            'needed_from': 'L2'},
                }
            else:
                fail_original = (node in set(opts.get('wrong_l3_nodes') or [])
                                 and call_kind != 'repair')
                fail_repair = (node in set(opts.get('repair_wrong_nodes') or [])
                               and call_kind == 'repair')
                replacement = ('    return x + 2'
                               if (fail_original or fail_repair)
                               else '    return x + 1')
                content = {
                    'kind': 'l3_local_edit', 'target': node,
                    'path': projection.get('path') or 'src/tiny.py',
                    'mode': 'patch', 'start_line': 2, 'end_line': 2,
                    'original': '    raise NotImplementedError',
                    'replacement': replacement,
                    'base_hash': projection.get('base_hash'),
                }
        else:
            raise AssertionError('unexpected role: ' + str(role_id))
        return httpx.Response(200, json={
            'choices': [{'message': {'content': json.dumps(content, ensure_ascii=False)}}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': 50, 'total_tokens': 150},
        })

    return handler, state


def _run(tasks, *, tmp, handler_options=None, **kwargs):
    handler, state = _make_handler(handler_options)
    kwargs.setdefault('min_interval_seconds', 0)
    kwargs.setdefault('sleep', lambda _: None)
    kwargs.setdefault('transport_backoff_seconds', 0)
    kwargs.setdefault('rate_limit_backoff_seconds', 0)
    kwargs.setdefault('max_transport_retries', 0)
    kwargs.setdefault('allow_synthetic_repair', True)
    summary = ndt.run_experiment(
        environ=TEST_ENV, transport=httpx.MockTransport(handler),
        store_root=Path(tmp), tasks_override=list(tasks), **kwargs)
    return summary, state


class NDTExperimentOfflineTests(unittest.TestCase):
    def test_ndt_tasks_source_provenance_and_hidden_oracles(self):
        tasks = ndt.ndt_tasks()
        self.assertEqual([task['id'] for task in tasks],
                         list(ndt.PROBE_TASK_IDS) + list(ndt.CP_TASK_IDS))
        self.assertEqual(sum(1 for task in tasks if task['probe']), 2)
        for task in tasks:
            prov = bp.source_provenance_summary(task['source_refs'])
            self.assertEqual(prov['status'], task['source_provenance']['status'])
            if task['probe']:
                self.assertEqual(prov['status'], 'EXPERIMENT_ONLY')
                self.assertNotIn('commit', task['source_refs'][0])
            else:
                self.assertEqual(prov['status'], 'COMPLETE_CP')
                ref = task['source_refs'][0]
                self.assertRegex(ref['commit'], r'^[0-9a-f]{40}$')
                self.assertRegex(ref['git_blob'], r'^[0-9a-f]{40}$')
                self.assertRegex(ref['file_sha256'], r'^[0-9a-f]{64}$')
                self.assertRegex(ref['function_sha256'], r'^[0-9a-f]{64}$')
                self.assertIs(ref['experiment_source'], False)
                self.assertEqual(task['source_provenance']['status'], 'COMPLETE_CP')
                self.assertIn('NotImplementedError', task['source'])
                self.assertIn('df-l2-ndt masked target', task['source'])
                self.assertIs(task['contamination_check'].get('clean_for_experiment'), True)
                self.assertEqual(task['contamination_check'].get('exclusion_matches'), [])
                self.assertEqual(task['contamination_check'].get('holdout_h1_h20_overlap'), [])
                self.assertEqual(task['contamination_check'].get('frozen_trial20_overlap'), [])
                self.assertEqual(task['license_check'].get('status'),
                                 'PENDING_REVIEW_NO_ROOT_LICENSE_FILE')
        # Hidden oracles for CP1-CP3 pass on the real un-masked slices.
        for task in tasks:
            if task['probe'] or task['id'] == 'cp:exclusion_table_missing_fact':
                continue
            ref = task['source_refs'][0]
            full = ndt._git_show_at(ndt.ROOT, ref['commit'], ref['path'])
            lines = full.splitlines(keepends=True)
            orig = '\n\n'.join(
                ''.join(lines[start - 1:end]).rstrip('\n')
                for start, end in ref['slice_spans']) + '\n'
            task2 = dict(task, source=orig,
                         region={'start_line': 1, 'end_line': len(orig.splitlines())},
                         base_hash=ndt.layered.L3PatchSnapshot({task['path']: orig}).base_hash)
            projection = dict(node_id=task['id'], task=task['task'],
                              path=task['path'], region=task2['region'],
                              base_hash=task2['base_hash'])
            line1 = orig.splitlines()[0]
            edit = {'kind': 'l3_local_edit', 'target': task['id'], 'path': task['path'],
                    'mode': 'patch', 'start_line': 1, 'end_line': 1,
                    'original': line1, 'replacement': line1,
                    'base_hash': task2['base_hash']}
            verification = ablation._verify_business(
                task2, edit, projection, trajectory_id='oracle',
                attempt_id='oracle')
            self.assertEqual(verification['status'], 'PASS', task['id'])

    def test_preflight_freezes_caps_without_http(self):
        def forbidden(request):
            raise AssertionError('preflight must not send HTTP requests')
        with TemporaryDirectory() as tmp:
            report = Path(tmp) / 'draft.md'
            summary = ndt.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(forbidden),
                store_root=Path(tmp), preflight_only=True, report_path=report)
            self.assertEqual(summary['status'], 'PREFLIGHT')
            self.assertIs(summary['training_eligible'], False)
            pre = summary['precomputed_budget']
            self.assertEqual(pre['total_http_hard_limit'], 48)
            self.assertEqual(pre['first_pass_total'], 42)
            self.assertEqual(sum(pre['arm_http_limits'].values()), 48)
            self.assertGreater(pre['token_caps']['global_cap'], 0)
            self.assertEqual(sum(pre['token_caps']['groups'].values())
                             + pre['token_caps']['shared_l1'], pre['token_caps']['global_cap'])
            draft = report.read_text(encoding='utf-8')
            self.assertIn('预算预计算', draft)
            self.assertIn('真实调用前写入', draft)
            self.assertIn('training_eligible=false', draft)
            self.assertNotIn('sk-', draft)

    def test_n_d_t_orchestration_and_frozen_projection(self):
        tasks = [_tiny_task('probe-a'), _tiny_task('probe-b'),
                 _tiny_task('cp-a', probe=False)]
        with TemporaryDirectory() as tmp:
            summary, state = _run(tasks, tmp=tmp)
            self.assertEqual(summary['status'], 'COMPLETED')
            self.assertIs(summary['training_eligible'], False)
            self.assertTrue(summary['probe_gate']['passed'])
            # Shared L1 once per task, not once per group.
            l1_calls = [c for c in state['calls'] if c['role'] == 'L1']
            self.assertEqual(len(l1_calls), 3)
            self.assertEqual(summary['shared_l1']['token_ledger']['reservations'] >= 3, True)
            for group in ('N', 'D', 'T'):
                row = summary['groups'][group]
                self.assertEqual(row['metrics']['first_pass']['tasks_passed'], 3)
                self.assertEqual(row['metrics']['first_pass']['assertions_passed'], 6)
                self.assertEqual(row['metrics']['first_pass']['l2_to_l3_arrived'], 3)
                self.assertIs(row['training_eligible'], False)
            # N/D/T share one frozen retrieval projection per task.
            for row in summary['paired']:
                self.assertIsNotNone(row['frozen_projection_digest'])
                self.assertEqual(row['groups']['N']['first_pass']['business_pass'], True)
                self.assertEqual(row['conversion']['final_equiv_status'], 'EQUIVALENT')
                self.assertTrue(row['conversion']['final_equivalent'])
                self.assertFalse(row['conversion']['conversion_loss'])
            # T reuses N's NL plan: no second N-plan call, conversion + L3 (+ review).
            t_l2_calls = [c for c in state['calls']
                          if c['node'] == 'probe-a' and c['role'] == 'L2'
                          and c['schema'] == 'nl']
            self.assertEqual(len(t_l2_calls), 1)
            self.assertIs(summary['groups']['T']['tasks'][0]['n_plan_reuse']['total'] > 0, True)
            self.assertGreater(summary['groups']['T']['tasks'][0]['virtual_tokens']['total'],
                               summary['groups']['T']['tasks'][0]['tokens']['total'])
            # Frozen projection files + shared store records exist.
            self.assertTrue((Path(tmp) / 'frozen_projections' / 'probe-a.json').is_file())
            raw = Store(Path(tmp) / 'shared-L1').records('raw')
            self.assertTrue(any(r.get('kind') == ndt.FROZEN_PROJECTION_KIND for r in raw))
            for group in ('N', 'D', 'T'):
                store = Store(Path(tmp) / group)
                self.assertTrue(any(r.get('kind') == ndt.L1_REUSE_RECORD_KIND
                                    for r in store.records('raw')))
                self.assertTrue(all(r.get('training_eligible') is not True
                                    for r in store.records('raw')))
                self.assertEqual(store.records('primitive_promotions'), [])

    def test_probe_gate_stops_remaining_tasks_on_systemic_schema_failure(self):
        tasks = ([_tiny_task('probe-a'), _tiny_task('probe-b')]
                 + [_tiny_task('cp-%d' % i, probe=False) for i in range(4)])
        with TemporaryDirectory() as tmp:
            summary, state = _run(
                tasks, tmp=tmp,
                handler_options={'invalid_l2_nodes': ['probe-a', 'probe-b'],
                                 'invalid_l2_always': True})
            self.assertEqual(summary['status'], 'BLOCKED')
            self.assertFalse(summary['probe_gate']['passed'])
            self.assertTrue(any('systemic_schema_failure' in reason
                                for reason in summary['probe_gate']['reasons']))
            called_nodes = {call['node'] for call in state['calls']}
            self.assertNotIn('cp-0', called_nodes)
            self.assertNotIn('cp-1', called_nodes)
            self.assertNotIn('cp-2', called_nodes)
            self.assertNotIn('cp-3', called_nodes)
            for result in summary['task_results']:
                if result['task_id'].startswith('cp-'):
                    self.assertEqual(result['state'], 'NOT_RUN_PROBE_GATE')
                    self.assertEqual(result['calls']['total_http_attempts'], 0)

    def test_budget_hard_cap_and_token_reservation(self):
        tasks = [_tiny_task('probe-a'), _tiny_task('probe-b'),
                 _tiny_task('cp-a', probe=False)]
        with TemporaryDirectory() as tmp:
            summary, state = _run(tasks, tmp=tmp, total_call_limit=3)
            self.assertEqual(summary['actual_budget']['global_http_attempts'], 3)
            self.assertEqual(summary['actual_budget']['global_http_hard_limit'], 3)
            self.assertEqual(len(state['calls']), 3)
            self.assertEqual(summary['status'], 'BLOCKED')
            self.assertIn(summary['stop_reason'] or '', {'global_hard_limit_reached',
                                                        'budget_cap',
                                                        'infrastructure_or_budget_pause_during_probes'})
        with TemporaryDirectory() as tmp:
            summary, state = _run(tasks, tmp=tmp, max_tokens_per_group=100)
            self.assertEqual(summary['status'], 'PARTIAL')
            # Group calls are stopped before HTTP by the pre-call token reserve.
            group_http = summary['actual_budget']['global_http_attempts'] - 3
            self.assertEqual(group_http, 0)
            self.assertEqual(summary['actual_budget']['shared_l1']['total_http_attempts'], 3)
            for group in ('N', 'D', 'T'):
                self.assertEqual(summary['groups'][group]['metrics']['calls']['total_http_attempts'], 0)

    def test_resume_replays_completed_calls_without_new_http(self):
        tasks = [_tiny_task('probe-a'), _tiny_task('probe-b'),
                 _tiny_task('cp-a', probe=False)]
        with TemporaryDirectory() as tmp:
            first, state = _run(tasks, tmp=tmp)
            self.assertEqual(first['status'], 'COMPLETED')
            first_http = first['actual_budget']['global_http_attempts']
            first_tokens = first['actual_budget']['token_snapshot']['global_committed']

            def forbidden(request):
                raise AssertionError('completed run must replay without HTTP')

            second = ndt.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(forbidden),
                store_root=Path(tmp), tasks_override=list(tasks),
                min_interval_seconds=0, sleep=lambda _: None,
                max_transport_retries=0, allow_synthetic_repair=True)
            self.assertEqual(second['actual_budget']['global_http_attempts'], first_http)
            self.assertEqual(second['actual_budget']['token_snapshot']['global_committed'],
                             first_tokens)
            for group in ('N', 'D', 'T'):
                self.assertEqual(second['groups'][group]['resume']['new_http_attempts'], 0)
                self.assertEqual(second['groups'][group]['metrics']['calls']['total_http_attempts'],
                                 first['groups'][group]['metrics']['calls']['total_http_attempts'])

    def test_conversion_equivalence_check_all_dimensions(self):
        bir = copy.deepcopy(BIR_PLAN)
        bir['target'] = 'node-1'
        result = ndt.check_conversion_equivalence(NL_PLAN, bir)
        self.assertEqual(result['status'], 'EQUIVALENT')
        self.assertTrue(result['deterministic_equivalent'])
        self.assertFalse(result['conversion_loss'])
        for dimension in ('obligations', 'branches', 'exceptions',
                          'data_dependencies', 'state', 'side_effects'):
            self.assertTrue(result['dimensions'][dimension]['equivalent'], dimension)
        # Drop an obligation, add a branch, change an exception, add a state
        # write and a side effect: every dimension must be reported.
        lossy = copy.deepcopy(bir)
        lossy['steps'] = [{
            'id': 'inc', 'kind': 'implementation_obligation',
            'proposal_ref': 'proposal:test.tiny_inc',
            'inputs': ['fn:tiny_inc/sym:x'], 'output': 'result',
            'constraints': ['只统计 PASS 数量', '非法输入抛出 ValueError'],
            'allowed_effects': ['write_network'],
            'verification_obligations': ['返回 x + 1'],
            'control': {'kind': 'branch', 'condition': 'if x < 0'},
            'state': {'write': 'cache'},
        }]
        lossy['proposals'] = []
        loss = ndt.check_conversion_equivalence(NL_PLAN, lossy)
        self.assertEqual(loss['status'], 'CONVERSION_LOSS')
        self.assertTrue(loss['conversion_loss'])
        self.assertTrue(loss['dimensions']['obligations']['removed'])
        self.assertTrue(loss['dimensions']['branches']['added'])
        self.assertTrue(loss['dimensions']['exceptions']['added'])
        self.assertTrue(loss['dimensions']['side_effects']['added'])
        self.assertTrue(loss['dimensions']['state']['added'])
        # Unstructured NL plan is not silently declared equivalent.
        undetermined = ndt.check_conversion_equivalence('直接返回 x + 1。', bir)
        self.assertEqual(undetermined['status'], 'UNDETERMINED_MISSING_NL_SECTIONS')
        self.assertFalse(undetermined['deterministic_equivalent'])
        self.assertIn('步骤', undetermined['missing_nl_sections'])
        # Negated forbidden claim is not a wrong fact ("不依赖内置 hash()").
        task = dict(_tiny_task('neg-hash'), expected_semantics=dict(
            pure=True, exception_terms=['valueerror'],
            forbidden_claims=[r'内置\s*hash', r'\bhash\(\)']))
        plan = {'kind': 'l2_natural_plan', 'target': 'neg-hash',
                'plan_text': '步骤:\n- 按字节计算哈希，不依赖 Python 内置 hash()。\n'
                             '义务:\n- 不得使用内置 hash()。\n分支:\n- 无\n异常:\n- 无\n'
                             '数据依赖:\n- 输入 key\n状态:\n- 无\n副作用:\n- 无\n返回:\n- 整数'}
        score = ndt.score_plan_semantics(task, plan)
        self.assertEqual(score['wrong_facts'], [])

    def test_missing_fact_correct_stop_vs_fabrication(self):
        base_tasks = [_tiny_task('probe-a'), _tiny_task('probe-b')]
        missing_task = _tiny_task('miss-1', probe=False, missing=True)
        with TemporaryDirectory() as tmp:
            summary, state = _run(
                base_tasks + [missing_task], tmp=tmp,
                handler_options={'l1_gap_nodes': ['miss-1']})
            self.assertEqual(summary['status'], 'COMPLETED')
            for result in summary['task_results']:
                if result['task_id'] == 'miss-1':
                    self.assertEqual(result['state'], 'MISSING_FACT_REQUESTED_L1')
                    self.assertTrue(result['correct_handling'])
                    self.assertFalse(result['missing_fact_handling']['fabricated'])
            missing_calls = [c for c in state['calls']
                             if c['node'] == 'miss-1' and c['role'] != 'L1']
            self.assertEqual(missing_calls, [])
        with TemporaryDirectory() as tmp:
            summary, _ = _run(
                base_tasks + [missing_task], tmp=tmp,
                handler_options={'l2_gap_nodes': ['miss-1']})
            states = {r['group']: r['state'] for r in summary['task_results']
                      if r['task_id'] == 'miss-1'}
            self.assertEqual(states['N'], 'MISSING_FACT_REQUESTED_L2')
            self.assertEqual(states['D'], 'MISSING_FACT_REQUESTED_L2')
            self.assertEqual(states['T'], 'MISSING_FACT_REQUESTED_N_PLAN_REUSED')
            for result in summary['task_results']:
                if result['task_id'] == 'miss-1':
                    self.assertTrue(result['correct_handling'])
        with TemporaryDirectory() as tmp:
            summary, _ = _run(base_tasks + [missing_task], tmp=tmp)
            for result in summary['task_results']:
                if result['task_id'] == 'miss-1':
                    self.assertEqual(result['state'], 'FABRICATED_MISSING_FACT')
                    self.assertFalse(result['correct_handling'])
                    self.assertTrue(result['missing_fact_handling']['fabricated'])

    def test_diagnostic_repair_is_separate_from_frozen_first_pass(self):
        tasks = [_tiny_task('probe-a'), _tiny_task('probe-b')]
        with TemporaryDirectory() as tmp:
            summary, state = _run(
                tasks, tmp=tmp,
                handler_options={'invalid_l2_nodes': ['probe-a'],
                                 'invalid_l2_always': False})
            self.assertEqual(summary['status'], 'COMPLETED')
            for group in ('N', 'D'):
                task = next(r for r in summary['groups'][group]['tasks']
                            if r['id'] == 'probe-a')
                self.assertEqual(task['state'], 'COMPLETED')
                self.assertFalse(task['first_pass']['first_pass_clean'])
                self.assertEqual(task['first_pass']['cases_passed'], 0)
                self.assertTrue(task['diagnostic_repair']['triggered'])
                self.assertTrue(task['diagnostic_repair']['verified'])
                self.assertTrue(task['post_repair']['business_pass'])
            # DeepSeek repair calls are recorded separately in the ledger.
            repair_rows = [r for r in summary['groups']['N']['ledger_calls']
                           if r.get('call_kind') == 'repair']
            self.assertTrue(repair_rows)
            self.assertTrue(all(row.get('provider') == 'deepseek' for row in repair_rows))

    def test_infrastructure_retry_and_models_are_not_switched(self):
        tasks = [_tiny_task('probe-a'), _tiny_task('probe-b')]
        with TemporaryDirectory() as tmp:
            summary, state = _run(
                tasks, tmp=tmp, handler_options={'rate_limit_once': True},
                max_transport_retries=1)
            self.assertEqual(summary['models']['school'], 'qwen3.8-27b')
            self.assertEqual(summary['models']['repair'], 'deepseek-flash')
            self.assertEqual(summary['status'], 'COMPLETED')
            self.assertGreaterEqual(summary['actual_budget']['global_http_attempts'], len(state['calls']))
            self.assertIn('rate_limit_429',
                          summary['infrastructure']['retry_infrastructure_kinds'])
            # First-pass demonstration calls remain on the school provider.
            for row in summary['groups']['N']['ledger_calls']:
                if row.get('call_kind') == 'original':
                    self.assertEqual(row.get('provider'), 'university')
                    self.assertEqual(row.get('model'), 'qwen3.8-27b')

    def test_report_sections_and_no_secret_leak(self):
        tasks = [_tiny_task('probe-a'), _tiny_task('probe-b')]
        with TemporaryDirectory() as tmp:
            summary, _ = _run(tasks, tmp=tmp)
            report = ndt.render_report(summary)
            for needle in ('结论先行', '预算预计算', '冻结候选投影', '三组逐题结果',
                           '形式转换等价检查', '事实缺失题处置', '预算与实际调用账本',
                           '对 BIR/BCS 机制的改动', '是否可小批扩大生产的意见',
                           'training_eligible=false'):
                self.assertIn(needle, report)
            self.assertNotIn('sk-', report)
            self.assertNotIn('test-university-key', canonical(summary))
            self.assertNotIn('test-deepseek-key', canonical(summary))


    def test_evidence_mode_shared_l1_only_compensates_once_for_nd_t_reuse(self):
        tasks = [_tiny_task('probe-a'), _tiny_task('probe-b')]
        index = {
            'required_slots': {
                'rows': {'owner': 'L1', 'critical': True, 'source': 'task',
                         'snapshot': 'ndt-snap'},
            },
            'slots': {'rows': {'present': True, 'projected': True}},
            'evidence_refs': ['ev-ndt-rows'],
        }
        with TemporaryDirectory() as tmp:
            summary, state = _run(
                tasks, tmp=tmp,
                handler_options={'example_gap_nodes': ['probe-a', 'probe-b']},
                routing_mode='evidence',
                evidence_index={task['id']: index for task in tasks},
            )
            self.assertEqual(summary['status'], 'COMPLETED')
            self.assertEqual(summary['routing_policy']['mode'], 'evidence')
            self.assertTrue(summary['routing_policy']['evidence_gate'])
            self.assertIs(summary['training_eligible'], False)
            # Each task runs shared L1 once + one shared compensation; N/D/T
            # reuse it and do not trigger three separate retries.
            for node in ('probe-a', 'probe-b'):
                l1_calls = [call for call in state['calls']
                            if call['role'] == 'L1' and call['node'] == node]
                self.assertEqual(len(l1_calls), 2)
            for group in ('N', 'D', 'T'):
                metrics = summary['groups'][group]['metrics']['first_pass']
                self.assertEqual(metrics['tasks_passed'], 2)
                self.assertEqual(metrics['assertions_passed'], 4)
            shared = Store(Path(tmp) / 'shared-L1')
            decisions = [row for row in shared.records('raw')
                         if row.get('kind') == gaps.DECISION_KIND
                         and row.get('event_id')]
            self.assertEqual(sum(1 for row in decisions if row.get('compensation_applied')), 2)
            self.assertTrue(any(row.get('event', {}).get('reason') == 'exampleOnly'
                                for row in decisions))
            dumped = canonical(shared.records('raw'))
            for task in tasks:
                for case in task['hidden_cases']:
                    self.assertNotIn(case['name'], dumped)
            self.assertNotIn('expected_return', dumped)

    def test_frozen_projection_uses_core_v1_and_records_freeze_metadata(self):
        task = _tiny_task('probe-a')
        frozen = ndt._build_frozen_l2_projection(task, l1_content=None)
        pp = frozen['primitive_projection']
        evidence = pp['evidence']
        self.assertEqual(evidence['query']['policy'], 'core_v1')
        self.assertIn('raw_count', evidence['ranking'])
        self.assertIn('filtered_reasons', evidence['ranking'])
        self.assertIn('reference_count', evidence['injection'])
        self.assertIn('plan_ref_count', evidence['injection'])
        limits = layered.resolve_limits()
        validator = Draft202012Validator(layered._primitive_projection_schema(limits))
        self.assertEqual(list(validator.iter_errors(pp)), [])

        legacy = PrimitiveCandidateProjector(
            ablation._retrieval_executor(), top_k=5).project(
                task_node=task['id'], task={'description': task['task']},
                symbols=list(task['symbols']), policy='legacy')
        self.assertEqual(list(validator.iter_errors(legacy)), [])
        self.assertNotIn('policy', legacy['evidence']['query'])
        self.assertNotIn('raw_count', legacy['evidence']['ranking'])
        for row in legacy['formal_candidates'] + legacy['reference_candidates']:
            self.assertNotIn('cache_identity', row)
        for row in pp['formal_candidates'] + pp['reference_candidates']:
            self.assertRegex(row['cache_identity'], r'^[0-9a-f]{64}$')
            self.assertIs(row['binding_authorized'], False)
            self.assertIs(row['executable'], False)

        record = ndt._freeze_projection_record(task, frozen, l1_digest='a' * 64)
        self.assertEqual(record['retrieval_policy'], 'core_v1')
        self.assertTrue(record['l1_completed'])
        self.assertEqual(record['l1_content_digest'], 'a' * 64)
        self.assertEqual(record['tokenization']['version'], ndt.RETRIEVAL_TOKENIZATION_VERSION)
        self.assertEqual(record['tokenization']['expansion_table_digest'],
                         digest(DEFAULT_QUERY_EXPANSIONS))
        self.assertEqual(record['catalog_digest'], evidence['catalog']['digest'])
        self.assertEqual(record['primitive_permissions'], frozen['primitive_permissions'])
        self.assertIs(record['primitive_permissions']['binding_authorized'], False)
        self.assertIs(record['primitive_permissions']['executable'], False)

        tasks = [_tiny_task('probe-a'), _tiny_task('probe-b')]
        with TemporaryDirectory() as tmp:
            summary, _ = _run(tasks, tmp=tmp)
            self.assertEqual(summary['frozen_projections']['probe-a']['retrieval_policy'],
                             'core_v1')
            raw = Store(Path(tmp) / 'shared-L1').records('raw')
            frozen_rows = [row for row in raw if row.get('kind') == ndt.FROZEN_PROJECTION_KIND]
            self.assertEqual(len(frozen_rows), 2)
            for row in frozen_rows:
                self.assertTrue(row['l1_completed'])
                self.assertIsNotNone(row['l1_content_digest'])
                self.assertEqual(row['retrieval_policy'], 'core_v1')
                self.assertEqual(row['tokenization']['version'],
                                 ndt.RETRIEVAL_TOKENIZATION_VERSION)
                self.assertTrue(row['catalog_digest'])
                self.assertIs(row['primitive_permissions']['binding_authorized'], False)
                self.assertIs(row['primitive_permissions']['executable'], False)

    def test_large_core_terms_bound_only_handoff_and_preserve_frozen_evidence(self):
        task = _tiny_task('large-query')
        task['task'] = ' '.join('term%03d' % index for index in range(130))
        frozen = ndt._build_frozen_l2_projection(task, l1_content=None)
        original = frozen['primitive_projection']['evidence']['query']['core_terms']
        self.assertGreaterEqual(len(original), 122)
        record = ndt._freeze_projection_record(task, frozen, l1_digest='a' * 64)
        bounded = ndt._bounded_retrieval_projection(frozen)
        again = ndt._bounded_retrieval_projection(frozen)
        maximum = layered.resolve_limits()['max_array_items']
        projected = bounded['primitive_projection']['evidence']['query']
        self.assertEqual(projected['core_terms'], original[:maximum])
        self.assertEqual(bounded, again)
        self.assertTrue(projected['truncated'])
        layered.validate_role_projection('L2', bounded)
        self.assertEqual(record['query_core_terms_total'], len(original))
        self.assertEqual(record['query_core_terms'], original)
        self.assertEqual(record['projection']['primitive_projection']['evidence']['query']['core_terms'],
                         original)
        self.assertFalse(record['training_eligible'])
        self.assertEqual(ndt._projection_summary(frozen)['query_core_terms_total'], len(original))
        self.assertEqual(ndt._projection_summary(frozen)['query_core_terms_projected'], maximum)

    def test_l3_stage_receives_checks_and_sanitized_counterexamples_and_stops_after_failed_repair(self):
        tasks = [_tiny_task('probe-a'), _tiny_task('probe-b')]
        with TemporaryDirectory() as tmp:
            summary, _ = _run(tasks, tmp=tmp)
            results = [row for row in summary['task_results']
                       if row['task_id'] == 'probe-a']
            self.assertEqual({row['group'] for row in results}, {'N', 'D', 'T'})
            fidelity_statuses = {}
            for result in results:
                l3 = result.get('l3') or {}
                scopes = {row['scope']: row['status'] for row in l3.get('checks') or []}
                self.assertEqual(scopes.get('business:case_1'), 'PASS')
                self.assertEqual(scopes.get('business:case_2'), 'PASS')
                if 'fidelity:inc' in scopes:
                    fidelity_statuses[result['group']] = scopes['fidelity:inc']
                dumped = canonical(l3)
                self.assertNotIn('"name": "one"', dumped)
                self.assertNotIn('"name": "two"', dumped)
                separation = l3.get('evidence_separation') or {}
                for key in ('static_calls', 'declared_adoption',
                            'execution_receipts', 'business_assertions'):
                    self.assertIn(key, separation)
                self.assertEqual(separation['execution_receipts'], [])
                self.assertIs(separation['execution_verified'], False)
                self.assertIs(separation['reuse_verified'], False)
                self.assertIs(separation['business_assertions'][0]
                              ['independent_behavior_evidence'], False)
                self.assertEqual(l3.get('counterexample_categories'), [])
                self.assertEqual(l3.get('deviations'), [])
            # Optional plan_fidelity was not declared in these runs; the
            # per-step Check must stay UNKNOWN and never be promoted to PASS.
            self.assertEqual(fidelity_statuses, {'D': 'UNKNOWN', 'T': 'UNKNOWN'})

        with TemporaryDirectory() as tmp:
            summary, state = _run(
                tasks, tmp=tmp,
                handler_options={'wrong_l3_nodes': ['probe-a'],
                                 'repair_wrong_nodes': ['probe-a']})
            failed = [row for row in summary['task_results']
                      if row['task_id'] == 'probe-a']
            self.assertEqual(len(failed), 3)
            for result in failed:
                self.assertIn(result['state'], {'REPAIR_FAILED', 'BUSINESS_FAILED'})
                self.assertFalse(result['post_repair']['business_pass'])
                diagnostic = result.get('diagnostic_repair') or {}
                self.assertTrue(diagnostic.get('triggered'))
                self.assertFalse(diagnostic.get('verified'))
                self.assertEqual(len(diagnostic.get('events') or []), 1)
                l3 = result.get('l3') or {}
                self.assertIn('ASSERTION_FAILED', l3.get('counterexample_categories') or [])
                dumped = canonical(l3)
                self.assertNotIn('"name": "one"', dumped)
                self.assertNotIn('"name": "two"', dumped)
            l3_repairs = [call for call in state['calls']
                          if call['node'] == 'probe-a' and call['role'] == 'L3'
                          and call.get('call_kind') == 'repair']
            self.assertEqual(len(l3_repairs), 3)  # at most one per N/D/T group


# ---------------------------------------------------------------------------
# 工单 A 先修 CP：来源错配隔离 / verify_source / source sidecar 回归
#
# 以下夹具构造一个最小本地 git 仓库（3 个文件、1 个提交），只用于离线复核
# _cp_tasks 的 source_ref 门禁与 source sidecar；不是正式训练来源
# （所有记录 training_eligible=false）。
# ---------------------------------------------------------------------------

MINI_RUNTIME_SOURCE = '''\
"""Minimal runtime_metrics fixture for offline sidecar regression (not production).

本夹具文件仅用于离线回归测试，不得作为正式训练来源。
"""


def legacy_binding_counts(rows):
    """统计 binding_oracle 裁决次数与唯一被接受绑定引用。"""
    verdicts = {}
    unique_refs = set()
    for row in rows:
        unit = row.get('unit')
        verify = row.get('verify') or {}
        for ref in verify.get('bindings') or []:
            unique_refs.add((unit, ref))
        for record in (row.get('run') or {}).get('records') or []:
            review = (record.get('evidence') or {}).get('review') or {}
            verdict = review.get('binding_oracle', 'UNKNOWN')
            verdicts[verdict] = verdicts.get(verdict, 0) + 1
    return {'oracle_verdict_steps': verdicts,
            'unique_accepted_binding_refs': len(unique_refs)}
'''

MINI_CP_SOURCE = '''\
"""Minimal cp_minimal fixture for offline sidecar regression (not production).

本夹具文件仅用于离线回归测试，不得作为正式训练来源。
"""


class CPReject(Exception):
    """夹具拒绝异常（非生产标记）。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _safe_relative(path):
    if not isinstance(path, str) or not path:
        raise CPReject('bad_path', 'path is empty or not a string (secret_marker_canary_a)')
    if path.startswith('/') or path.endswith('/'):
        raise CPReject('bad_path', 'absolute or trailing slash in ' + path)
    if any(part in ('.', '..') or not part for part in path.split('/')):
        raise CPReject('bad_segment', 'invalid segment in ' + path)
    return path


def _longest_common_run(left, right):
    """返回两个 token 序列的最长连续公共段长度。"""
    if not left or not right:
        return 0
    best = 0
    for start_left in range(len(left)):
        for start_right in range(len(right)):
            length = 0
            while (start_left + length < len(left)
                   and start_right + length < len(right)
                   and left[start_left + length] == right[start_right + length]):
                length += 1
            best = max(best, length)
    # canary: secret_marker_canary_b
    return best
'''

MINI_CONTAM_SOURCE = '''\
"""Minimal contamination exclusion fixture for offline sidecar regression (not production).

本夹具文件仅用于离线回归测试，不得作为正式训练来源。
"""


class ExclusionTable:
    """Content-addressed exclusion table (fixture, not the frozen v0.1 table)."""

    def __init__(self, entries):
        self.entries = entries

    def matches(self, values):
        """返回与 values 命中的排除项排序列表。"""
        hits = set()
        for entry in self.entries:
            for value in values:
                if value in entry['terms']:
                    hits.add(entry['term'])
        # canary: secret_marker_canary_c
        return sorted(hits)
'''


def _build_minimal_cp_repo(root, *, crlf=False):
    """创建最小离线 git 仓库（3 个夹具文件、1 个提交），返回 HEAD commit。

    CRLF 模式下以 CRLF 原字节写入并禁用 autocrlf，使 git 原样保留 CRLF
    字节（用于原字节复核路径）。
    """
    root = Path(root)
    fixtures = (
        ('data_factory/runtime_metrics.py', MINI_RUNTIME_SOURCE),
        ('data_factory/cp_minimal.py', MINI_CP_SOURCE),
        ('data_factory/contamination.py', MINI_CONTAM_SOURCE),
    )
    for rel_path, text in fixtures:
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if crlf:
            target.write_bytes(text.replace('\n', '\r\n').encode('utf-8'))
        else:
            target.write_text(text, encoding='utf-8')

    def git(*args):
        subprocess.run(
            ['git', '-c', 'safe.directory=*', '-c', 'commit.gpgsign=false'] + list(args),
            cwd=str(root), check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    git('init', '-q')
    git('config', 'user.email', 'ndt-fixture@example.invalid')
    git('config', 'user.name', 'ndt-fixture')
    git('config', 'core.autocrlf', 'false')
    git('config', 'core.safeguardcrlf', 'false')
    git('add', 'data_factory')
    git('commit', '-q', '-m', 'minimal cp source fixture (offline regression only)')
    commit = subprocess.run(
        ['git', '-c', 'safe.directory=*', 'rev-parse', 'HEAD'],
        cwd=str(root), check=True, capture_output=True, text=True).stdout.strip()
    assert re.fullmatch(r'[0-9a-f]{40}', commit)
    return commit




class NDTSourceSidecarCPTests(unittest.TestCase):
    """工单 A 先修 CP 回归：来源错配隔离、verify_source、source sidecar。

    全程离线（本地 git 仓库 + 无模型调用）；所有记录 training_eligible=false。
    """

    @classmethod
    def setUpClass(cls):
        cls._tmp = TemporaryDirectory()
        root = Path(cls._tmp.name)
        cls.repo_root = root / 'repo'
        cls.commit = _build_minimal_cp_repo(cls.repo_root)
        cls.crlf_root = root / 'repo-crlf'
        cls.crlf_commit = _build_minimal_cp_repo(cls.crlf_root, crlf=True)
        cls.tasks = {task['id']: task for task in ndt._cp_tasks(cls.repo_root, cls.commit)}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _full_source(self, ref):
        return ndt._git_show_at(self.repo_root, self.commit, ref['path'])

    def test_cp_task_ids_and_sidecar_presence(self):
        self.assertEqual(sorted(self.tasks), sorted(ndt.CP_TASK_IDS))
        for task in self.tasks.values():
            self.assertIn('source_sidecar', task)
            self.assertFalse(task['training_eligible'])

    def test_all_four_source_refs_verify_under_hash_policy(self):
        for task in self.tasks.values():
            ref = task['source_refs'][0]
            full = self._full_source(ref)
            self.assertEqual(ref['hash_policy'], cp.HASH_POLICY)
            self.assertTrue(cp.verify_source(full, ref['symbol'],
                                             (ref['start_line'], ref['end_line']),
                                             ref['function_sha256']))
            node = ndt._find_function_node(ast.parse(full), ref['symbol'])
            recomputed = hashlib.sha256(
                ast.get_source_segment(full, node).encode('utf-8')).hexdigest()
            self.assertEqual(recomputed, ref['function_sha256'])
            self.assertEqual((node.lineno, node.end_lineno),
                             (ref['start_line'], ref['end_line']))

    def test_old_slice_node_digest_reproduces_mismatch(self):
        """旧实现用切片 parse 出的节点对全文取段，产生错配哈希。

        两 span 切片（safe）与单 span 偏移切片（run）的旧式 digest 与
        修正后 digest 不一致；整文件切片（legacy、matches）行号不偏移，
        新旧 digest 相同（对照组）。
        """
        for task_id in ('cp:safe_relative', 'cp:longest_common_run'):
            task = self.tasks[task_id]
            ref = task['source_refs'][0]
            full = self._full_source(ref)
            slice_text = ndt._slice_lines(full, [tuple(s) for s in ref['slice_spans']])
            slice_node = ndt._find_function_node(ast.parse(slice_text), ref['symbol'])
            old_segment = ast.get_source_segment(full, slice_node) or ''
            old_digest = hashlib.sha256(old_segment.encode('utf-8')).hexdigest()
            self.assertNotEqual(old_digest, ref['function_sha256'], task_id)
        for task_id in ('cp:legacy_binding_counts', 'cp:exclusion_table_missing_fact'):
            task = self.tasks[task_id]
            ref = task['source_refs'][0]
            full = self._full_source(ref)
            slice_text = ndt._slice_lines(full, [tuple(s) for s in ref['slice_spans']])
            slice_node = ndt._find_function_node(ast.parse(slice_text), ref['symbol'])
            old_segment = ast.get_source_segment(full, slice_node) or ''
            old_digest = hashlib.sha256(old_segment.encode('utf-8')).hexdigest()
            self.assertEqual(old_digest, ref['function_sha256'], task_id)

    def test_source_sidecar_structure_and_span_map(self):
        for task in self.tasks.values():
            sidecar = task['source_sidecar']
            self.assertEqual(sidecar['schema_version'], 'df-cp-source-sidecar-0.1')
            self.assertFalse(sidecar['training_eligible'])
            for key in ('source_ref', 'original_span', 'slice_span', 'masked_span',
                        'span_map', 'hash_policy', 'hash_policy_details', 'license_receipt'):
                self.assertIn(key, sidecar)
            ref = task['source_refs'][0]
            full = self._full_source(ref)
            spans = [tuple(span) for span in task['mask_info']['slice_spans']]
            self.assertEqual(sidecar['original_span'],
                             [[int(a), int(b)] for a, b in spans])
            slice_lines = ndt._slice_lines(full, spans).splitlines(keepends=True)
            self.assertEqual(sidecar['slice_span'], [1, len(slice_lines)])
            self.assertEqual(sidecar['hash_policy'], cp.HASH_POLICY)
            self.assertEqual(sidecar['source_ref']['function_sha256'], ref['function_sha256'])
            source_lines = full.splitlines(keepends=True)
            for orig_start, orig_end, slice_start, slice_end in sidecar['span_map']:
                mapped = ''.join(slice_lines[slice_start - 1:slice_end]).rstrip('\n')
                original = ''.join(source_lines[orig_start - 1:orig_end]).rstrip('\n')
                self.assertEqual(mapped, original)
            if len(sidecar['span_map']) > 1:
                covered = set()
                for row in sidecar['span_map']:
                    covered.update(range(row[0], row[1] + 1))
                gap = range(sidecar['span_map'][0][1] + 1, sidecar['span_map'][1][0])
                self.assertTrue(gap)
                for line_no in gap:
                    self.assertNotIn(line_no, covered)
                    self.assertEqual(source_lines[line_no - 1].strip(), '')
                join_line = sidecar['span_map'][0][3] + 1
                self.assertEqual(slice_lines[join_line - 1].strip(), '')

    def test_masked_span_and_canary_isolation(self):
        canaries = {'cp:safe_relative': 'secret_marker_canary_a',
                    'cp:longest_common_run': 'secret_marker_canary_b',
                    'cp:exclusion_table_missing_fact': 'secret_marker_canary_c'}
        for task_id, task in self.tasks.items():
            masked = task['source']
            self.assertEqual(masked.count('raise NotImplementedError'), 1, task_id)
            if task_id in canaries:
                self.assertNotIn(canaries[task_id], masked, task_id)
            mstart, mend = task['source_sidecar']['masked_span']
            masked_lines = masked.splitlines(keepends=True)
            region = ''.join(masked_lines[mstart - 1:mend])
            self.assertIn('def ', region, task_id)
            self.assertIn('raise NotImplementedError', region, task_id)
        safe_ref = self.tasks['cp:safe_relative']['source_refs'][0]
        full_cp = self._full_source(safe_ref)
        reject_span = safe_ref['slice_spans'][0]
        original_block = ''.join(
            full_cp.splitlines(keepends=True)[reject_span[0] - 1:reject_span[1]])
        self.assertIn(original_block.rstrip('\n'),
                      self.tasks['cp:safe_relative']['source'])

    def test_sidecar_rejects_unverified_source(self):
        task = self.tasks['cp:longest_common_run']
        ref = task['source_refs'][0]
        full = self._full_source(ref)

        def build(bad_ref):
            return ndt._source_sidecar(
                ref=bad_ref, spans=ref['slice_spans'], original_source=full,
                masked_info=task['mask_info'], license_receipt=task['license_check'],
                repo_root=self.repo_root)

        with self.assertRaises(ValueError):
            build(dict(ref, git_blob='0' * 40))
        with self.assertRaises(ValueError):
            build(dict(ref, function_sha256='f' * 64))
        with self.assertRaises(ValueError):
            build(dict(ref, start_line=ref['start_line'] + 1))

    def test_source_ref_rejects_empty_or_blank_segment(self):
        full = self._full_source(self.tasks['cp:safe_relative']['source_refs'][0])
        node = ndt._find_function_node(ast.parse(full), '_safe_relative')
        original = ast.get_source_segment
        try:
            for fake in (None, '   \n'):
                ast.get_source_segment = lambda *args, **kwargs: fake
                with self.assertRaises(ValueError):
                    ndt._source_ref_for_cp(
                        repo_root=self.repo_root, commit=self.commit,
                        path='data_factory/cp_minimal.py', symbol='_safe_relative',
                        full_source=full, orig_node=node)
        finally:
            ast.get_source_segment = original

    def test_crlf_repo_records_original_byte_style(self):
        tasks = {task['id']: task for task in ndt._cp_tasks(self.crlf_root, self.crlf_commit)}
        self.assertEqual(sorted(tasks), sorted(ndt.CP_TASK_IDS))
        for task in tasks.values():
            ref = task['source_refs'][0]
            full = ndt._git_show_at(self.crlf_root, self.crlf_commit, ref['path'])
            self.assertIn('\r\n', full)
            self.assertTrue(cp.verify_source(full, ref['symbol'],
                                             (ref['start_line'], ref['end_line']),
                                             ref['function_sha256']))
        details = tasks['cp:safe_relative']['source_sidecar']['hash_policy_details']
        self.assertEqual(details['newlines'], 'crlf')
        self.assertTrue(details['raw_bytes_match_text'])
        self.assertEqual(details['encoding'], 'utf-8')
        self.assertRegex(details['file_raw_bytes_sha256'], r'^[0-9a-f]{64}$')


class NDTCPSemanticRegressionTests(unittest.TestCase):
    """Work-order E path/contiguous/statistics semantic regression checks."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = TemporaryDirectory()
        root = Path(cls._tmp.name) / 'repo'
        cls.commit = _build_minimal_cp_repo(root)
        cls.tasks = {task['id']: task for task in ndt._cp_tasks(root, cls.commit)}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_safe_relative_covers_ndt_eleven_plus_dotted_repeated_and_verbatim_return(self):
        task = self.tasks['cp:safe_relative']
        cases = task['hidden_cases']
        self.assertEqual(len(cases), 11)
        for case in cases:
            args = copy.deepcopy(case['args'])
            if case.get('raises'):
                exception = getattr(cp, case['raises'])
                with self.subTest(case=case['name']):
                    with self.assertRaises(exception):
                        cp._safe_relative(*args)
            else:
                with self.subTest(case=case['name']):
                    result = cp._safe_relative(*args)
                    self.assertEqual(result, case['expected_return'])
                    self.assertIs(result, args[0])
        # Additional valid names containing dots, repeated separators, and
        # verbatim return (no normalization).
        for path in ('pkg/mod.v1.py', 'src/foo.bar.py', 'a/.hidden', 'a/b.py'):
            with self.subTest(path=path):
                result = cp._safe_relative(path)
                self.assertEqual(result, path)
                self.assertIs(result, path)
                self.assertEqual(result.split('/'), path.split('/'))
        with self.assertRaises(cp.CPReject):
            cp._safe_relative('a//b')
        with self.assertRaises(cp.CPReject):
            cp._safe_relative('a///b')
        with self.assertRaises(cp.CPReject):
            cp._safe_relative('a/./b')

    def test_longest_common_run_empty_duplicates_broken_subsequence_and_exhaustive_small_domain(self):
        self.assertEqual(cp._longest_common_run([], []), 0)
        self.assertEqual(cp._longest_common_run(['a'], []), 0)
        self.assertEqual(cp._longest_common_run([], ['a']), 0)
        self.assertEqual(cp._longest_common_run(['a', 'a', 'a'], ['a', 'a']), 2)
        self.assertEqual(cp._longest_common_run(['x', 'y', 'z'], ['x', 'y', 'q', 'z']), 2)
        self.assertEqual(cp._longest_common_run(['a', 'b', 'a', 'b'], ['b', 'a', 'b']), 3)
        task = self.tasks['cp:longest_common_run']
        for case in task['hidden_cases']:
            args = copy.deepcopy(case['args'])
            self.assertEqual(cp._longest_common_run(*args), case['expected_return'],
                             case['name'])

        def brute(left, right):
            best = 0
            for start_left in range(len(left)):
                for start_right in range(len(right)):
                    length = 0
                    while (start_left + length < len(left)
                           and start_right + length < len(right)
                           and left[start_left + length] == right[start_right + length]):
                        length += 1
                    best = max(best, length)
            return best

        alphabet = ('a', 'b', 'c')
        def sequences(max_length):
            rows = [[]]
            frontier = [[]]
            for _ in range(max_length):
                next_frontier = []
                for prefix in frontier:
                    for symbol in alphabet:
                        row = prefix + [symbol]
                        rows.append(row)
                        next_frontier.append(row)
                frontier = next_frontier
            return rows

        rows = sequences(3)
        for left in rows:
            for right in rows:
                left_before, right_before = copy.deepcopy(left), copy.deepcopy(right)
                self.assertEqual(cp._longest_common_run(left, right),
                                 brute(left, right))
                # Pure function: inputs are never mutated.
                self.assertEqual(left, left_before)
                self.assertEqual(right, right_before)

    def test_legacy_binding_counts_repeated_cross_unit_missing_verdict_long_rationale_no_mutation(self):
        rows = [
            {'unit': 'u1', 'run': {'records': [
                {'evidence': {'review': {'binding_oracle': 'PASS'}},
                 'rationale': ['step'] * 500},
                {'evidence': {'review': {'binding_oracle': 'PASS'}},
                 'rationale': ['step'] * 300},
                {'evidence': {'review': {}}, 'rationale': ['step'] * 10},
                {},
            ]}, 'verify': {'bindings': ['r1', 'r1', 'r2']}},
            {'unit': 'u2', 'run': {'records': [
                {'evidence': {'review': {'binding_oracle': 'FAIL'}}},
            ]}, 'verify': {'bindings': ['r2', 'r3']}},
        ]
        before = copy.deepcopy(rows)
        result = legacy_binding_counts(rows)
        self.assertEqual(result['oracle_verdict_steps'],
                         {'PASS': 2, 'UNKNOWN': 2, 'FAIL': 1})
        # (u1,r1), (u1,r2), (u2,r2), (u2,r3): same ref in two units counts twice.
        self.assertEqual(result['unique_accepted_binding_refs'], 4)
        self.assertEqual(rows, before)
        # NDT's own statistics hidden cases also remain satisfied.
        task = self.tasks['cp:legacy_binding_counts']
        for case in task['hidden_cases']:
            args = copy.deepcopy(case['args'])
            results = legacy_binding_counts(*args)
            if case.get('has_return'):
                self.assertEqual(results, case['expected_return'], case['name'])


if __name__ == '__main__':
    unittest.main()
