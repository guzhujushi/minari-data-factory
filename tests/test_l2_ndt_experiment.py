"""Offline acceptance for df-l2-ndt-experiment.

All model interactions use httpx.MockTransport with zero real network or paid
calls.  Tests cover N/D/T orchestration with one shared L1 and one frozen
retrieval projection, the 48-attempt/token budget hard caps, probe-gate halt,
independent conversion-equivalence checks, missing-fact handling, provenance,
resume replay, and report rendering.  Every record stays training_eligible=False.
"""
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from data_factory import l2_ablation as ablation
from data_factory import l2_behavior_plan as bp
from data_factory import l2_ndt_experiment as ndt
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store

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
            if node in set(opts.get('l1_gap_nodes') or []):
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
                replacement = ('    return x + 1'
                               if not (node in set(opts.get('wrong_l3_nodes') or [])
                                       and call_kind != 'repair')
                               else '    return x + 2')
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


if __name__ == '__main__':
    unittest.main()
