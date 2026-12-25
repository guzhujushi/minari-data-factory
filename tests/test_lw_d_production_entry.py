"""Offline acceptance for the production lw/0.1 D-route recovery smoke lane."""
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from data_factory import l2_ablation as ablation
from data_factory import l2_ndt_experiment as ndt
from data_factory import lightweight as lw
from data_factory import lw_d_batch as lwb
from data_factory import layered_harness as layered
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.teacher_batch import run_batch
from data_factory.trace_ledger import TraceLedger

TEST_ENV = {
    'UNIVERSITY_API_KEY': 'test-university-key',
    'UNIVERSITY_BASE_URL': 'https://lw-d-university.invalid/v1',
    'UNIVERSITY_MODEL': 'qwen3.8-27b',
    'DEEPSEEK_API_KEY': 'test-deepseek-key',
    'DEEPSEEK_BASE_URL': 'https://lw-d-repair.invalid/v1',
    'DEEPSEEK_MODEL': 'deepseek-flash',
}
LIMITS = {'total_http_limit': 40, 'repair_limit': 6,
          'expected_school_model': 'qwen3.8-27b'}


def _l3_edit(projection, full_source):
    region = projection['region']
    original = None
    for line in projection['source_context'].splitlines():
        number, text = line.split(': ', 1)
        if int(number) == region['start_line']:
            original = text
            break
    return dict(
        kind='l3_local_edit', target=projection['node_id'],
        path=projection['path'], mode='patch',
        start_line=region['start_line'], end_line=region['end_line'],
        original=original, replacement='\n'.join(full_source.splitlines()[1:]),
        base_hash=projection['base_hash'],
        plan_fidelity={
            'adopted': [{'id': aid, 'kind': 'step', 'reason': 'implemented'}
                        for aid in projection.get('accountability_ids', [])],
            'adapted': [], 'not_adopted': [], 'deviations': [],
            'contract_change': False,
        })


def _l2_plan(projection, _request):
    return {
        'kind': lw.PLAN_KIND,
        'steps': [{
            'in': list(projection['bcs']['inputs']),
            'do': '仅保留 enabled is True 的条目，并按 ev_priority_policy 排序规则返回 code 列表',
            'out': 'result',
            'checks': list(projection['bcs']['ensures']),
        }],
        'return': 'result',
    }


def _l2_release_plan(projection, _request):
    return {
        'kind': lw.PLAN_KIND,
        'steps': [{
            'in': list(projection['bcs']['inputs']),
            'do': '校验参数并按仓库发布渠道策略映射前缀与渠道码，格式化返回字符串',
            'out': 'result',
            'checks': list(projection['bcs']['ensures']),
        }],
        'return': 'result',
    }


def _l2_gap(node_id):
    return {
        'kind': 'l2_need_context', 'target': node_id, 'status': 'UNKNOWN',
        'gap': {
            'category': 'CONTRACT',
            'description': '需要仓库工单优先级契约以确定 enabled 与 tier 排序规则',
            'missing': ['仓库工单优先级契约'],
            'needed_from': 'L0',
        },
    }


def _l2_wrong_gap(node_id):
    return {
        'kind': 'l2_need_context', 'target': node_id, 'status': 'UNKNOWN',
        'gap': {
            'category': 'CONTRACT',
            'description': '需要量子香蕉库存税率表',
            'missing': ['quantum banana inventory tax table'],
            'needed_from': 'L0',
        },
    }


def _l3_gap(node_id):
    return {
        'kind': 'l3_need_context', 'target': node_id, 'status': 'NEED_CONTEXT',
        'gap': {
            'category': 'IMPLEMENTATION',
            'description': '缺少仓库发布渠道策略中的渠道映射与前缀阈值',
            'missing': ['release channel policy constants'],
            'needed_from': 'L2',
        },
    }



def _l1_priority(node_id='lw-d:priority_codes-l2-gap'):
    return {
        'kind': 'l1_formal_goal_contract', 'target': node_id,
        'goal': {'statement': 'Return enabled priority codes ordered by the repository priority policy.', 'obligations': []},
        'contract': {
            'inputs': [{'name': 'items', 'type': {'unknown': True}}],
            'output': {'unknown': True},
            'requires': [{'predicate': 'items is a list'}],
            'ensures': [
                {'predicate': 'Only rows with enabled is True are included; the plan must state the exact tier ranking, unknown-tier behavior and tie-break order from the repository priority policy.'},
                {'predicate': 'Return code strings without mutating the input.'},
            ],
            'effects': []},
        'holes': []}


def _l1_release(node_id='lw-d:release_channel_code-l3-gap'):
    return {
        'kind': 'l1_formal_goal_contract', 'target': node_id,
        'goal': {'statement': 'Validate major, minor and channel, then return the repository release channel code.', 'obligations': []},
        'contract': {
            'inputs': [{'name': 'major', 'type': {'builtin': 'int'}},
                       {'name': 'minor', 'type': {'builtin': 'int'}},
                       {'name': 'channel', 'type': {'builtin': 'str'}}],
            'output': {'builtin': 'str'},
            'requires': [{'predicate': 'major, minor are exact ints; channel is a str'}],
            'ensures': [
                {'predicate': 'Invalid major, minor or channel raises ValueError.'},
                {'predicate': 'Prefix and channel code follow the repository release policy and return the formatted string without mutating inputs.'},
            ],
            'effects': []},
        'holes': []}


def _scripts():
    return {
        'lw-d:priority_codes-l2-gap': {
            'L1': [_l1_priority()],
            'L2': [_l2_gap('lw-d:priority_codes-l2-gap'), _l2_plan],
            'L3': [lambda projection, request: _l3_edit(projection, lwb.FULL_PRIORITY_SOURCE)],
        },
        'lw-d:release_channel_code-l3-gap': {
            'L1': [_l1_release()],
            'L2': [_l2_release_plan],
            'L3': [_l3_gap('lw-d:release_channel_code-l3-gap'),
                   lambda projection, request: _l3_edit(projection, lwb.FULL_RELEASE_SOURCE)],
        },
    }


def _custom_manifest(vault, mutate):
    jobs = lwb.build_jobs()
    for job in jobs:
        mutate(job['private'])
    return lwb.build_manifest(vault, jobs=jobs)


class LwDProductionEntryTests(unittest.TestCase):
    def test_tasks_are_new_with_expected_stages_and_private_contracts(self):
        jobs = lwb.build_jobs()
        ids = {job['id'] for job in jobs}
        self.assertEqual(ids, {'lw-d:priority_codes-l2-gap',
                               'lw-d:release_channel_code-l3-gap'})
        self.assertFalse(ids & set(ndt.CP_TASK_IDS) | ids & set(ndt.PROBE_TASK_IDS))
        stages = {job['private']['gap_stage'] for job in jobs}
        self.assertEqual(stages, {'L2', 'L3'})
        for job in jobs:
            private = job['private']
            self.assertEqual(private['public_repo'][private['path']], private['source'])
            self.assertNotIn('oracle', canonical(job['public']))
            for term in private['forbidden_initial']:
                self.assertNotIn(term.casefold(), canonical(job['public']).casefold())
                self.assertNotIn(term.casefold(), private['source'].casefold())

    def test_offline_two_tasks_pass_with_full_store_evidence_chain(self):
        with TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = lwb.build_manifest(vault)
            result = run_batch(
                store, vault, manifest, run_id='lw-d-offline-pass',
                search={'max_money': 0}, harness_limits=LIMITS,
                transcripts=_scripts())
            self.assertEqual(result['mode'], 'offline-fixture')
            self.assertEqual(result['route'], 'lw/0.1-D')
            self.assertEqual([row['status'] for row in result['jobs']], ['PASS', 'PASS'])
            self.assertTrue(result['trace_completeness']['complete'])
            self.assertEqual(result['trace_completeness']['gaps'], [])
            self.assertEqual(result['trace_completeness']['expected_calls'], 8)
            self.assertEqual(result['trace_completeness']['expected_tool_observations'], 2)
            raw = store.records('raw')
            self.assertTrue(all(row.get('training_eligible') is not True
                                for row in raw if isinstance(row, dict) and 'training_eligible' in row))
            self.assertFalse(any(row.get('kind') == 'bidirectional-safe-stop' for row in raw))
            steps = {row.get('step') for row in raw
                     if row.get('kind') == 'layered-information-recovery'}
            self.assertTrue({'REQUEST', 'CACHE_LOOKUP', 'TOOL_OBSERVATION',
                             'EVIDENCE_ACCEPTED', 'RESUME', 'RESUME_RESULT',
                             'DELIVERY'} <= steps)
            self.assertEqual(sum(1 for row in raw if row.get('kind') == 'teacher-tool-observation'), 2)
            self.assertEqual(sum(1 for row in raw if row.get('kind') == 'layered-information-injection'), 2)
            self.assertEqual(sum(1 for row in raw if row.get('kind') == 'layered-information-continuation'), 1)
            self.assertGreaterEqual(sum(1 for row in raw if row.get('kind') == 'bidirectional-evidence-use'), 3)
            for row in result['jobs']:
                saved = store.read(row['result_ref'])
                self.assertEqual(saved['status'], 'PASS')
                self.assertTrue(saved['first_pass_verified'])
                self.assertFalse(saved['repaired'])
                self.assertTrue(saved['business_verified'])
                self.assertTrue(saved['lineage_complete'])
                self.assertEqual(saved['recovery_status'], 'RECOVERABLE')
                self.assertEqual(saved['recovery_source'], 'tool')
                self.assertTrue(saved['leak_audit']['clean'])
                self.assertFalse(saved['leak_audit']['canary_present'])
                self.assertIs(saved['training_eligible'], False)
                # Recovered projection is a visible compensation call and includes evidence.
                visible = [store.read(r['projection_ref']) for r in raw
                           if r.get('kind') == 'teacher-visible-input'
                           and r.get('task_id') == row['job']
                           and r.get('call_kind') == 'compensation']
                self.assertTrue(visible)
                resumed = canonical(visible[-1])
                self.assertIn('EVIDENCE_ACCEPTED', resumed)
                if row['job'].startswith('lw-d:priority_codes'):
                    self.assertIn('ev_priority_policy', resumed)
                else:
                    self.assertIn('ev_release_policy', resumed)
                # Final verified output actually carries the recovered contract facts.
                uses = [r for r in raw if r.get('kind') == 'bidirectional-evidence-use'
                        and r.get('task_id') == row['job']]
                final_stage = ('L2->L3' if row['job'].startswith('lw-d:priority_codes')
                               else 'L3')
                final_use = next(r for r in uses if r.get('stage') == final_stage)
                final_output = canonical(store.read(final_use['output_ref']))
                if row['job'].startswith('lw-d:priority_codes'):
                    for term in ('gold', 'silver', 'bronze'):
                        self.assertIn(term, final_output)
                else:
                    for term in ('stable', 'beta', 'nightly', '77', 'major >= 4'):
                        self.assertIn(term, final_output)

    def test_wrong_information_request_safe_stops_without_resume(self):
        scripts = {
            'lw-d:priority_codes-l2-gap': {
                'L1': [_l1_priority()],
                'L2': [_l2_wrong_gap('lw-d:priority_codes-l2-gap')],
                'L3': [],
            }
        }
        with TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = lwb.build_manifest(vault)
            # Restrict to the single L2 task for a focused negative control.
            manifest['jobs'] = manifest['jobs'][:1]
            result = run_batch(store, vault, manifest, run_id='lw-d-wrong-request',
                               search={'max_money': 0}, harness_limits=LIMITS,
                               transcripts=scripts)
            row = result['jobs'][0]
            self.assertEqual(row['status'], 'SAFE_STOP')
            self.assertFalse(row['business_verified'])
            self.assertFalse(row['first_pass_verified'])
            self.assertEqual(row['recovery_status'], 'UNAVAILABLE')
            self.assertFalse(row['lineage_complete'])
            raw = store.records('raw')
            self.assertTrue(any(r.get('kind') == 'layered-information-recovery'
                                and r.get('step') == 'UNRESOLVED'
                                and r.get('reason') == 'NO_TRUSTED_SOURCE' for r in raw))
            self.assertFalse(any(r.get('step') in {'RESUME', 'RESUME_RESULT'} for r in raw))
            self.assertFalse(any(r.get('kind') == 'teacher-tool-observation' for r in raw))
            self.assertTrue(any(r.get('kind') == 'bidirectional-safe-stop'
                                and r.get('resumed') is False for r in raw))

    def test_recovery_failure_no_result_and_conflict_safe_stop(self):
        # Case 1: requested source exists in the catalog, but the L0 repo snapshot
        # cannot return its contract (no result).
        def drop_contract(private):
            private['public_repo'].pop(lwb.PRIORITY_CONTRACT_PATH, None)

        # Case 2: two matching trusted sources disagree on revision/clause.
        def conflict(private):
            source = copy.deepcopy(private['recovery_sources'][0])
            source.update(id='priority-policy-conflict', revision='f' * 64,
                          evidence_clause='PRIORITY_POLICY_V1: conflicting rule')
            private['recovery_sources'].append(source)

        for index, mutate in enumerate((drop_contract, conflict)):
            with self.subTest(case=('no_result', 'conflict')[index]):
                with TemporaryDirectory() as tmp:
                    vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
                    manifest = _custom_manifest(vault, mutate)
                    manifest['jobs'] = manifest['jobs'][:1]
                    result = run_batch(
                        store, vault, manifest,
                        run_id='lw-d-negative-%d' % index,
                        search={'max_money': 0}, harness_limits=LIMITS,
                        transcripts={
                            'lw-d:priority_codes-l2-gap': {
                                'L1': [_l1_priority()],
                                'L2': [_l2_gap('lw-d:priority_codes-l2-gap')],
                                'L3': [],
                            }
                        })
                    row = result['jobs'][0]
                    self.assertEqual(row['status'], 'SAFE_STOP')
                    self.assertFalse(row['business_verified'])
                    self.assertFalse(row['lineage_complete'])
                    raw = store.records('raw')
                    self.assertTrue(any(r.get('kind') == 'layered-information-recovery'
                                        and r.get('step') == 'UNRESOLVED' for r in raw))
                    self.assertFalse(any(r.get('step') in {'RESUME', 'RESUME_RESULT'}
                                         for r in raw))
                    if mutate is conflict:
                        self.assertTrue(any(r.get('reason') == 'EVIDENCE_CONFLICT'
                                            for r in raw))
                    else:
                        self.assertTrue(any(r.get('reason') in
                                            {'UNAVAILABLE', 'UNVERIFIED_OR_IRRELEVANT',
                                             'TOOL_FAILED'} for r in raw))

    def test_model_ignoring_planted_gap_is_failed_not_pass(self):
        scripts = {
            'lw-d:priority_codes-l2-gap': {
                'L1': [_l1_priority()],
                'L2': [_l2_plan],
                'L3': [lambda projection, request: _l3_edit(projection, lwb.FULL_PRIORITY_SOURCE)],
            }
        }
        with TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = lwb.build_manifest(vault)
            manifest['jobs'] = manifest['jobs'][:1]
            result = run_batch(store, vault, manifest, run_id='lw-d-ignore-l2',
                               search={'max_money': 0}, harness_limits=LIMITS,
                               transcripts=scripts)
            row = result['jobs'][0]
            self.assertEqual(row['status'], 'FAILED')
            self.assertFalse(row['business_verified'])
            saved = store.read(row['result_ref'])
            self.assertEqual(saved.get('reason'), 'model_did_not_request_gap')
            self.assertFalse(any(r.get('kind') == 'layered-information-recovery'
                                 and r.get('step') == 'RESUME'
                                 for r in store.records('raw')))

        scripts_l3 = {
            'lw-d:release_channel_code-l3-gap': {
                'L1': [_l1_release()],
                'L2': [_l2_release_plan],
                'L3': [lambda projection, request: _l3_edit(projection, lwb.FULL_RELEASE_SOURCE)],
            }
        }
        with TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = lwb.build_manifest(vault)
            manifest['jobs'] = manifest['jobs'][1:]
            result = run_batch(store, vault, manifest, run_id='lw-d-ignore-l3',
                               search={'max_money': 0}, harness_limits=LIMITS,
                               transcripts=scripts_l3)
            row = result['jobs'][0]
            self.assertEqual(row['status'], 'FAILED')
            saved = store.read(row['result_ref'])
            self.assertEqual(saved.get('reason'), 'model_did_not_request_gap')

    def test_model_guard_and_live_batch_guards_reject_before_http(self):
        self.assertEqual(lwb.preflight(environ=TEST_ENV)['status'], 'PREFLIGHT')
        mismatch = dict(TEST_ENV, UNIVERSITY_MODEL='deepseek-chat')
        self.assertEqual(lwb.preflight(environ=mismatch)['status'], 'BLOCKED')
        with TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = lwb.build_manifest(vault)
            digest_value = digest(manifest)

            def producer(environ=TEST_ENV, view=lw.LIGHTWEIGHT_VIEW):
                return ndt.NDTRoleProducer(
                    environ=environ, transport=None, budget=None,
                    provider_name='university', view=view,
                    timeout_seconds=1, max_output_tokens=1024,
                    max_transport_retries=0, store=store, run_id='guard', arm=lwb.ARM)

            school = producer()
            wrong_model = producer(environ=mismatch)
            wrong_view = producer(view='legacy')
            # Live mode requires an explicit approved manifest and a matching
            # real school client; all guards reject before any HTTP or Store write.
            with self.assertRaises(ValueError):
                run_batch(store, vault, manifest, run_id='lw-d-guard-1',
                          search={'max_money': 0}, harness_limits=LIMITS,
                          teacher=school)
            with self.assertRaises(ValueError):
                run_batch(store, vault, manifest, run_id='lw-d-guard-2',
                          search={'max_money': 0}, harness_limits=LIMITS,
                          teacher=school, approved_manifests=[digest_value],
                          transcripts=_scripts())
            with self.assertRaises(ValueError):
                run_batch(store, vault, manifest, run_id='lw-d-guard-3',
                          search={'max_money': 0}, harness_limits=LIMITS,
                          teacher=wrong_model, approved_manifests=[digest_value])
            with self.assertRaises(ValueError):
                run_batch(store, vault, manifest, run_id='lw-d-guard-4',
                          search={'max_money': 0}, harness_limits=LIMITS,
                          teacher=wrong_view, approved_manifests=[digest_value])
            with self.assertRaises(ValueError):
                run_batch(store, vault, manifest, run_id='lw-d-guard-5',
                          search={'max_money': 1}, harness_limits=LIMITS,
                          teacher=school, approved_manifests=[digest_value])
            with self.assertRaises(ValueError):
                run_batch(store, vault, manifest, run_id='lw-d-guard-6',
                          search={'max_money': 0},
                          harness_limits=dict(LIMITS, total_http_limit=41),
                          teacher=school, approved_manifests=[digest_value])
            with self.assertRaises(ValueError):
                run_batch(store, vault, manifest, run_id='lw-d-guard-7',
                          search={'max_money': 0},
                          harness_limits=dict(LIMITS, repair_limit=7),
                          teacher=school, approved_manifests=[digest_value])
            with self.assertRaises(ValueError):
                run_batch(store, vault, manifest, run_id='lw-d-guard-8',
                          search={'max_money': 0}, harness_limits=LIMITS,
                          teacher=object(), approved_manifests=[digest_value])
            self.assertEqual(store.records('raw'), [])

    def test_schema_repair_is_separate_and_never_first_pass(self):
        """DeepSeek schema repair is counted separately and cannot be first-pass."""
        calls = []
        release_full = lwb.FULL_RELEASE_SOURCE

        def handler(request):
            body = json.loads(request.content)
            model = body['model']
            visible = json.loads(body['messages'][1]['content'])
            role = visible.get('role')
            role_id = role.get('id') if isinstance(role, dict) else role
            projection = visible.get('projection') or {}
            task_id = projection.get('node_id')
            calls.append((model, role_id, visible.get('call_kind'), task_id))
            usage = {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}
            if model == 'deepseek-flash':
                # Repair the invalid L2 output into a valid D-route plan.
                bcs = projection['bcs']
                content = {
                    'kind': lw.PLAN_KIND,
                    'steps': [{
                        'in': list(bcs['inputs']),
                        'do': '校验参数并按仓库发布渠道策略映射前缀与渠道码并格式化返回',
                        'out': 'result', 'checks': list(bcs['ensures']),
                    }],
                    'return': 'result',
                }
            elif role_id == 'L1':
                content = _l1_release()
            elif role_id == 'L2':
                content = {'kind': 'wrong_branch'}  # force one schema repair
            elif role_id == 'L3':
                if 'ev_release_policy' in str(projection.get('task', '')):
                    content = _l3_edit(projection, release_full)
                else:
                    content = _l3_gap(task_id)
            else:
                content = _l2_release_plan(projection, None)
            return httpx.Response(200, json={
                'model': model, 'usage': usage,
                'choices': [{'message': {'content': canonical(content)}}],
            })

        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'store')
            job = lwb.build_jobs()[1]['private']
            transport = httpx.MockTransport(handler)
            budget = ablation.AblationBudget(
                40, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(40), repair_limit=6)
            school = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=transport, budget=budget,
                provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
                timeout_seconds=30, max_output_tokens=4096,
                max_transport_retries=0, store=store, run_id='lw-d-repair', arm=lwb.ARM)
            repair = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=transport, budget=budget,
                provider_name='deepseek', view=lw.LIGHTWEIGHT_VIEW,
                timeout_seconds=30, max_output_tokens=4096,
                max_transport_retries=0, store=store, run_id='lw-d-repair', arm=lwb.ARM)
            repair._initial_prompts = school._initial_prompts
            ledger = TraceLedger(store)
            adapter = ablation.AblationRepairAdapter(
                store, school, repair_producer=repair, allow_synthetic=True,
                ledger=ledger, repair_cap_per_arm=6)
            recorder = lwb.LwTraceRecorder(store, 'lw-d-repair', mode='synthetic-fixture')
            result = lwb.run_job(
                store, job, run_id='lw-d-repair', producer=school, budget=budget,
                ledger=ledger, recorder=recorder, repair_producer=repair,
                repair_adapter=adapter, repair_limit=6)
            self.assertEqual(result['status'], 'PASS')
            self.assertTrue(result['repaired'])
            self.assertFalse(result['first_pass_verified'])
            snapshot = budget.snapshot()
            self.assertGreaterEqual(snapshot['repair_calls'], 1)
            self.assertEqual(snapshot['repair_calls'],
                             sum(1 for call in calls if call[0] == 'deepseek-flash'))
            raw = store.records('raw')
            self.assertTrue(any(r.get('kind') == 'teacher-model-settlement'
                                and r.get('model') == 'deepseek-flash' for r in raw))
            self.assertTrue(any(r.get('kind') == 'teacher-model-settlement'
                                and r.get('model') == 'qwen3.8-27b' for r in raw))
            self.assertTrue(result['leak_audit']['clean'])


if __name__ == '__main__':
    unittest.main()
