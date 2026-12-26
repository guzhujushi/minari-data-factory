"""Offline preparation acceptance for the ten-task isolated trial.

All four work-order items are exercised with fixtures / MockTransport only:
manifest audit and digest, live L1 wiring, unforeseen gap handling, and the
dual-track diagnostic + anti-leak hard gates.  No real model or network call
is made here.
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from jsonschema import ValidationError

from data_factory import bidirectional_recovery as recovery
from data_factory import gap_compensation as gaps
from data_factory import l2_ablation as ablation
from data_factory import l2_ndt_experiment as ndt
from data_factory import layered_harness as layered
from data_factory import lightweight as lw
from data_factory import lw_d_batch as lwb
from data_factory import lw_d_trial10 as trial10
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.trace_capture import verify_trace_completeness
from data_factory.layered_contrast_expand import HiddenAssertionRunner
from data_factory.teacher_batch import run_batch

TEST_ENV = {
    'UNIVERSITY_API_KEY': 'test-university-key',
    'UNIVERSITY_BASE_URL': 'https://trial10-university.invalid/v1',
    'UNIVERSITY_MODEL': 'qwen3.8-27b',
    'DEEPSEEK_API_KEY': 'test-deepseek-key',
    'DEEPSEEK_BASE_URL': 'https://trial10-repair.invalid/v1',
    'DEEPSEEK_MODEL': 'deepseek-flash',
}
SMOKE_IDS = {'lw-d:priority_codes-l2-gap', 'lw-d:release_channel_code-l3-gap'}


def _trial_jobs():
    return {job['id']: job for job in lwb.build_trial10_jobs()}


def _l1_contract(job, evidence_text=None, term=None):
    inputs = []
    for part in job['signature'].split(','):
        name = part.strip()
        if name:
            inputs.append({'name': name, 'type': {'unknown': True}})
    ensures = []
    if evidence_text:
        ensures.append({'predicate': evidence_text + ' [' + term + ']'})
    else:
        ensures.append({'predicate': 'Follow the repository policy for '
                                    + job['function'] + ' and return the contracted value.'})
    return {
        'kind': 'l1_formal_goal_contract', 'target': job['id'],
        'goal': {'statement': 'Implement %s per task contract.' % job['function'],
                 'obligations': []},
        'contract': {
            'inputs': inputs, 'output': job['output_type'], 'requires': [],
            'ensures': ensures, 'effects': []},
        'holes': [],
    }


def _l1_gap(job, text):
    return {
        'kind': 'l1_formal_goal_contract', 'target': job['id'],
        'goal': {'hole': 'H1'}, 'contract': {'hole': 'H1'},
        'holes': [{'id': 'H1', 'kind': 'unknown', 'description': text,
                   'blocking': True}],
    }


def _l2_plan(projection, _request):
    return {
        'kind': lw.PLAN_KIND,
        'steps': [{
            'in': list(projection['bcs']['inputs']),
            'do': 'Process the inputs according to the repository policy and return result.',
            'out': 'result', 'checks': list(projection['bcs']['ensures'])},
        ],
        'return': 'result',
    }


def _l2_gap(node_id, description, missing):
    return {
        'kind': 'l2_need_context', 'target': node_id, 'status': 'UNKNOWN',
        'gap': {'category': 'CONTRACT', 'description': description,
                'missing': list(missing), 'needed_from': 'L0'},
    }


def _l3_gap(node_id, description, missing):
    return {
        'kind': 'l3_need_context', 'target': node_id, 'status': 'NEED_CONTEXT',
        'gap': {'category': 'IMPLEMENTATION', 'description': description,
                'missing': list(missing), 'needed_from': 'L2'},
    }


def _l3_edit(projection, full_source):
    region = projection['region']
    original = None
    for line in projection['source_context'].splitlines():
        number, text = line.split(': ', 1)
        if int(number) == region['start_line']:
            original = text
            break
    return {
        'kind': 'l3_local_edit', 'target': projection['node_id'],
        'path': projection['path'], 'mode': 'patch',
        'start_line': region['start_line'], 'end_line': region['end_line'],
        'original': original,
        'replacement': '\n'.join(full_source.splitlines()[1:]),
        'base_hash': projection['base_hash'],
        'plan_fidelity': {
            'adopted': [{'id': aid, 'kind': 'step', 'reason': 'implemented'}
                        for aid in projection.get('accountability_ids', [])],
            'adapted': [], 'not_adopted': [], 'deviations': [],
            'contract_change': False},
    }


def _trial_scripts(jobs=None):
    jobs = _trial_jobs() if jobs is None else jobs
    scripts = {}
    l1_holes = {
        'lw-t10:status_rank-l1-gap': '缺少仓库状态排序契约 status rank policy',
        'lw-t10:role_weight-l1-gap': '缺少仓库角色权重契约 role weight policy',
        'lw-t10:approval_mode-l1-gap': '缺少仓库审批档位契约 approval mode policy',
    }
    normalized = {}
    for value in jobs.values():
        private = value.get('private', value)
        normalized[private['id']] = private
    for jid, job in normalized.items():
        stage = job['gap_stage']
        src = job['recovery_sources'][0]
        if stage == 'L1':
            scripts[jid] = {
                'L1': [_l1_gap(job, l1_holes[jid]),
                       _l1_contract(job, src['evidence_clause'], src['evidence_term'])],
                'L2': [_l2_plan],
                'L3': [lambda p, r, fs=job['full_reference']: _l3_edit(p, fs)],
            }
        elif stage == 'L2':
            if jid == 'lw-t10:rollout_channel-nonpreset':
                desc = '缺少发布渠道到地区代码的对应关系'
                missing = ['rollout region channel table']
            else:
                desc = '缺少仓库策略 %s policy 以确定具体映射或阈值' % job['function']
                missing = [src['missing']]
            scripts[jid] = {
                'L1': [_l1_contract(job)],
                'L2': [_l2_gap(jid, desc, missing), _l2_plan],
                'L3': [lambda p, r, fs=job['full_reference']: _l3_edit(p, fs)],
            }
        else:
            scripts[jid] = {
                'L1': [_l1_contract(job)],
                'L2': [_l2_plan],
                'L3': [_l3_gap(jid, '缺少仓库策略 %s policy 常量' % job['function'],
                               [src['missing']]),
                       lambda p, r, fs=job['full_reference']: _l3_edit(p, fs)],
            }
    return scripts


def _single_manifest(vault, job_id, mutate=None, *, public_mutate=None):
    base = _trial_jobs()[job_id]
    private = json.loads(canonical(base['private']))
    public = json.loads(canonical(base['public']))
    if mutate is not None:
        mutate(private)
    if public_mutate is not None:
        public_mutate(public)
        private['description'] = public.get('description', private['description'])
        private['constraints'] = list(public.get('constraints', private['constraints']))
        private['task_digest'] = digest(public)
    row = {'id': job_id, 'public': public, 'private': private}
    return lwb.build_manifest(vault, jobs=[row],
                              task_version=lwb.TRIAL10_TASK_VERSION)


def _all_raw(store):
    return [row for row in store.records('raw') if isinstance(row, dict)]


def _mock_transport(handler):
    return httpx.MockTransport(handler)


class LwDTrial10PrepTests(unittest.TestCase):
    def test_trial10_manifest_audit_dedup_licenses_verifiers_and_digest(self):
        jobs = lwb.build_trial10_jobs()
        self.assertEqual(len(jobs), 10)
        ids = [job['id'] for job in jobs]
        self.assertEqual(len(ids), len(set(ids)))
        entry07 = set(ndt.CP_TASK_IDS) | set(ndt.PROBE_TASK_IDS)
        self.assertFalse(set(ids) & entry07)
        self.assertFalse(set(ids) & SMOKE_IDS)
        trial_paths = {job['private']['path'] for job in jobs}
        trial_functions = {job['private']['function'] for job in jobs}
        entry_paths = {task['path'] for task in ndt.ndt_tasks()}
        entry_functions = {task['function'] for task in ndt.ndt_tasks()}
        smoke_paths = {job['private']['path'] for job in lwb.build_jobs('smoke')}
        smoke_functions = {job['private']['function'] for job in lwb.build_jobs('smoke')}
        self.assertFalse(trial_paths & entry_paths)
        self.assertFalse(trial_functions & entry_functions)
        self.assertFalse(trial_paths & smoke_paths)
        self.assertFalse(trial_functions & smoke_functions)

        stages = {}
        nonpreset = 0
        for job in jobs:
            private = job['private']
            stages[private['gap_stage']] = stages.get(private['gap_stage'], 0) + 1
            self.assertEqual(private['license'], 'local_authored_internal')
            self.assertEqual(private['source_kind'], 'local_authored_trial10')
            self.assertIs(private['training_eligible'], False)
            self.assertTrue(private['hidden_cases'])
            self.assertTrue(private['hidden_obligations'])
            self.assertTrue(private['forbidden_initial'])
            self.assertTrue(private['answer_leak_terms'])
            self.assertTrue(private['private_canary'])
            self.assertTrue(private['recovery_sources'])
            self.assertTrue(private['requires_gap'])
            self.assertTrue(private['requires_recovery'])
            nonpreset += sum(1 for src in private['recovery_sources']
                             if src.get('preset') is False)
            # Every task has an independently executable verifier: reference
            # passes all hidden cases while a stub implementation fails them.
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root / private['path']
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(private['full_reference'], encoding='utf-8')
                verifier_task = dict(
                    id=private['id'], path=private['path'],
                    function=private['function'],
                    hidden_cases=private['hidden_cases'])
                good = HiddenAssertionRunner(verifier_task).run(
                    root, context={'path': private['path']})
                self.assertEqual(good['status'], 'PASS', private['id'])
                args = ', '.join(part.strip() for part in private['signature'].split(','))
                target.write_text(
                    'def %s(%s):\n    return None\n' % (private['function'], args),
                    encoding='utf-8')
                bad = HiddenAssertionRunner(verifier_task).run(
                    root, context={'path': private['path']})
                self.assertEqual(bad['status'], 'FAIL', private['id'])
        self.assertEqual(stages, {'L1': 3, 'L2': 4, 'L3': 3})
        self.assertEqual(nonpreset, 1)

        # Public manifest hides private material and is deterministic.
        with tempfile.TemporaryDirectory() as tmp:
            vault_a = Store(Path(tmp) / 'a')
            vault_b = Store(Path(tmp) / 'b')
            manifest_a = lwb.build_trial10_manifest(vault_a)
            manifest_b = lwb.build_trial10_manifest(vault_b)
            self.assertEqual(digest(manifest_a), digest(manifest_b))
            self.assertEqual(digest(manifest_a), lwb.trial10_manifest_digest())
            self.assertEqual(manifest_a['version'], 'lw-d-batch-v1')
            self.assertEqual(len(manifest_a['jobs']), 10)
            public_text = canonical(manifest_a)
            for job in jobs:
                private = job['private']
                self.assertNotIn(private['private_canary'], public_text)
                self.assertNotIn(private['full_reference'].splitlines()[1].strip(),
                                 public_text)
                for key in ('hidden_cases', 'recovery_sources', 'full_reference',
                            'reference_digest', 'forbidden_initial', 'private_canary'):
                    self.assertNotIn(key, canonical(job['public']))
                row = next(r for r in manifest_a['jobs'] if r['id'] == job['id'])
                self.assertEqual(set(row), {'id', 'task', 'base_revision', 'evaluator_ref'})
                self.assertEqual(row['base_revision'],
                                 lwb.TRIAL10_TASK_VERSION + ':' + job['id'])

        dist = trial10.trial10_expected_distribution()
        self.assertEqual(dist['total'], 10)
        self.assertEqual(sum(dist['by_stage'].values()), 10)
        self.assertEqual(dist['expected_qwen_calls_baseline'], 30)
        self.assertEqual(dist['expected_qwen_calls_with_recovery'], 40)

        preflight = lwb.preflight(environ=TEST_ENV, suite='trial10')
        self.assertEqual(preflight['status'], 'PREFLIGHT')
        self.assertEqual(preflight['total_http_limit'], 60)
        self.assertEqual(preflight['repair_limit'], 10)
        self.assertEqual(preflight['task_version'], lwb.TRIAL10_TASK_VERSION)

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = lwb.main(['--print-manifest-digest', '--suite', 'trial10'])
        self.assertEqual(code, 0)
        printed = json.loads(out.getvalue())
        self.assertEqual(printed['manifest_digest'], lwb.trial10_manifest_digest())
        self.assertEqual(printed['task_count'], 10)
        self.assertEqual(printed['budget']['total_http_limit'], 60)
        self.assertEqual(printed['budget']['repair_limit'], 10)
        self.assertIs(printed['training_eligible'], False)

    def test_trial10_ten_tasks_offline_end_to_end_and_separation(self):
        scripts = _trial_scripts()
        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = lwb.build_trial10_manifest(vault)
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-offline-all',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 60, 'repair_limit': 10,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts=scripts)
            self.assertEqual(result['mode'], 'offline-fixture')
            self.assertEqual([row['status'] for row in result['jobs']], ['PASS'] * 10)
            self.assertTrue(result['trace_completeness']['complete'])
            self.assertEqual(result['trace_completeness']['gaps'], [])
            self.assertEqual(result['trace_completeness']['expected_calls'], 40)
            self.assertEqual(result['trace_completeness']['expected_tool_observations'], 10)
            stats = result['evaluation_statistics']
            self.assertEqual(stats['stage_counts']['business_pass'], 10)
            self.assertEqual(stats['stage_counts']['recovery_pass'], 10)
            self.assertEqual(stats['stage_counts']['raw_model_pass'], 0)
            self.assertEqual(sum(stats['failure_attribution'].values()), 0)
            self.assertIs(result['training_eligible'], False)
            raw = _all_raw(store)
            self.assertTrue(all(row.get('training_eligible') is not True
                                for row in raw if 'training_eligible' in row))
            for row in result['jobs']:
                saved = store.read(row['result_ref'])
                self.assertEqual(saved['status'], 'PASS')
                self.assertTrue(saved['business_verified'])
                self.assertTrue(saved['first_pass_verified'])
                self.assertFalse(saved['repaired'])
                self.assertTrue(saved['gap_requested'])
                self.assertTrue(saved['recovery_observed'])
                self.assertTrue(saved['lineage_complete'])
                self.assertEqual(saved['verification'], 'PASS')
                self.assertTrue(saved['leak_audit']['clean'])
                self.assertFalse(saved['leak_audit']['canary_present'])
                self.assertFalse(saved['diagnostic_track']['strict_result_rehabilitated'])
                self.assertIs(saved['training_eligible'], False)
                self.assertGreaterEqual(saved['role_queue']['queue_states']['L1']['DONE'], 1)
                self.assertGreaterEqual(saved['role_queue']['queue_states']['L2']['DONE'], 1)
                self.assertGreaterEqual(saved['role_queue']['queue_states']['L3']['DONE'], 1)
                self.assertGreaterEqual(saved['role_queue']['queue_states']['L0']['DONE'], 2)
                self.assertFalse(saved['evaluation_stages']['l0_deterministic_delivery_is_teacher_supervision'])
                self.assertFalse(saved['evaluation_stages']['runtime_injected_ids_are_semantic_judgment'])
                candidates = [store.read(ref) for ref in saved['role_queue']['candidate_refs']]
                for candidate in candidates:
                    self.assertFalse(candidate['runtime_assembly']['model_generated'])
                    self.assertIs(candidate['admission']['training_eligible'], False)
                    if candidate['role'] == 'L0':
                        self.assertFalse(candidate['teacher_content']['model_generated'])
                    else:
                        self.assertTrue(candidate['teacher_content']['raw_model_refs'])
            classifications = [row for row in raw
                               if row.get('kind') == 'layered-information-classification']
            self.assertEqual({role: sum(row.get('role') == role for row in classifications)
                              for role in ('L1', 'L2', 'L3')},
                             {'L1': 3, 'L2': 4, 'L3': 3})
            nonpreset = [row for row in classifications
                         if row.get('task_id') == 'lw-t10:rollout_channel-nonpreset'
                         and row.get('preset') is False
                         and row.get('unforeseen') is True]
            self.assertTrue(nonpreset)
            self.assertEqual(nonpreset[0]['source_id'],
                             'lw-t10:rollout_channel-nonpreset-policy')
            dual_track = [row for row in raw
                          if row.get('kind') == 'lw-d-dual-track-diagnostic']
            self.assertTrue(dual_track)
            for row in dual_track:
                self.assertTrue(row['strict_validation']['passed'])
                self.assertTrue(row['diagnostic_only'])
                self.assertFalse(row['strict_result_rehabilitated'])
            self.assertFalse(lw.diagnostic_clause_coverage_enabled())
            # No private canary or reference digest leaked into any visible input.
            answer_terms = []
            for job in _trial_jobs().values():
                answer_terms.extend(job['private']['answer_leak_terms'])
            for row in raw:
                if row.get('kind') != 'teacher-visible-input':
                    continue
                text = canonical(store.read(row['projection_ref']))
                for term in answer_terms:
                    self.assertNotIn(term.casefold(), text.casefold())

    def test_live_l1_mock_transport_end_to_end_and_digest_gate(self):
        keep = {'lw-t10:status_rank-l1-gap',
                'lw-t10:discount_bucket-l2-gap',
                'lw-t10:currency_code-l3-gap'}
        jobs = {k: v for k, v in _trial_jobs().items() if k in keep}
        calls = []

        def handler(request):
            body = json.loads(request.content)
            model = body['model']
            visible = json.loads(body['messages'][1]['content'])
            role = visible.get('role')
            role_id = role.get('id') if isinstance(role, dict) else role
            projection = visible.get('projection') or {}
            task_id = projection.get('node_id')
            calls.append((model, role_id, task_id))
            job = jobs[task_id]['private']
            source = job['recovery_sources'][0]
            term, clause = source['evidence_term'], source['evidence_clause']
            if role_id == 'L1':
                if job['gap_stage'] == 'L1' and term not in canonical(projection):
                    content = _l1_gap(job, '缺少仓库策略契约 %s policy' % job['function'])
                elif job['gap_stage'] == 'L1':
                    content = _l1_contract(job, clause, term)
                else:
                    content = _l1_contract(job)
            elif role_id == 'L2':
                if job['gap_stage'] == 'L2' and term not in canonical(projection):
                    content = _l2_gap(task_id, '缺少仓库策略 %s policy' % job['function'],
                                      [source['missing']])
                else:
                    content = _l2_plan(projection, None)
            else:
                if job['gap_stage'] == 'L3' and term not in canonical(projection):
                    content = _l3_gap(task_id, '缺少仓库策略 %s policy' % job['function'],
                                      [source['missing']])
                else:
                    content = _l3_edit(projection, job['full_reference'])
            return httpx.Response(200, json={
                'model': model,
                'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15},
                'choices': [{'message': {'content': canonical(content)}}],
            })

        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = lwb.build_trial10_manifest(vault)
            manifest['jobs'] = [row for row in manifest['jobs'] if row['id'] in keep]
            transport = _mock_transport(handler)
            budget = ablation.AblationBudget(
                40, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(40), repair_limit=6)
            school = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=transport, budget=budget,
                provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
                timeout_seconds=10, max_output_tokens=2048,
                max_transport_retries=0, store=store, run_id='lw-t10-mock', arm=lwb.ARM)
            # Missing manifest approval is rejected before any HTTP call.
            with self.assertRaises(ValueError):
                run_batch(store, vault, manifest, run_id='lw-t10-mock-unapproved',
                          search={'max_money': 0},
                          harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                          'expected_school_model': 'qwen3.8-27b'},
                          teacher=school, fixture_transport=True)
            # Synthetic transport must never masquerade as live.
            with self.assertRaises(ValueError):
                run_batch(store, vault, manifest, run_id='lw-t10-mock-guard',
                          search={'max_money': 0},
                          harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                          'expected_school_model': 'qwen3.8-27b'},
                          teacher=school, approved_manifests=[digest(manifest)])
            self.assertEqual(calls, [])
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-mock',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                teacher=school, approved_manifests=[digest(manifest)],
                fixture_transport=True)
            self.assertEqual(result['mode'], 'offline-mocktransport')
            self.assertEqual([row['status'] for row in result['jobs']], ['PASS'] * 3)
            self.assertEqual(len(calls), 12)
            for job_id in keep:
                self.assertIn(('qwen3.8-27b', 'L1', job_id), calls)
                saved = store.read(next(row['result_ref'] for row in result['jobs']
                                        if row['job'] == job_id))
                self.assertEqual(saved['l1_source'], 'live')
                self.assertGreaterEqual(saved['l1_calls'], 1)
                self.assertTrue(saved['leak_audit']['clean'])
            settlements = [row for row in _all_raw(store)
                           if row.get('kind') == 'teacher-model-settlement']
            self.assertFalse(any(row.get('model') == 'deepseek-flash'
                                 for row in settlements))
            self.assertEqual({row.get('role') for row in settlements},
                             {'L1', 'L2', 'L3'})
            self.assertEqual(lwb.manifest_digest_for_suite('trial10'),
                             lwb.trial10_manifest_digest())

    def test_l1_schema_failure_repair_via_deepseek_mocktransport(self):
        job = _trial_jobs()['lw-t10:currency_code-l3-gap']
        private = job['private']
        source = private['recovery_sources'][0]
        calls = []

        def handler(request):
            body = json.loads(request.content)
            model = body['model']
            visible = json.loads(body['messages'][1]['content'])
            role = visible.get('role')
            role_id = role.get('id') if isinstance(role, dict) else role
            projection = visible.get('projection') or {}
            calls.append((model, role_id))
            if model == 'deepseek-flash':
                content = _l1_contract(private)
            elif role_id == 'L1':
                content = {'kind': 'wrong_branch'}
            elif role_id == 'L2':
                content = _l2_plan(projection, None)
            else:
                if source['evidence_term'] in canonical(projection):
                    content = _l3_edit(projection, private['full_reference'])
                else:
                    content = _l3_gap(private['id'],
                                      '缺少仓库策略 currency policy',
                                      [source['missing']])
            return httpx.Response(200, json={
                'model': model,
                'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15},
                'choices': [{'message': {'content': canonical(content)}}],
            })

        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, private['id'])
            transport = _mock_transport(handler)
            budget = ablation.AblationBudget(
                40, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(40), repair_limit=6)
            school = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=transport, budget=budget,
                provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
                timeout_seconds=10, max_output_tokens=2048,
                max_transport_retries=0, store=store, run_id='lw-t10-l1repair',
                arm=lwb.ARM)
            repair = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=transport, budget=budget,
                provider_name='deepseek', view=lw.LIGHTWEIGHT_VIEW,
                timeout_seconds=10, max_output_tokens=2048,
                max_transport_retries=0, store=store, run_id='lw-t10-l1repair',
                arm=lwb.ARM)
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-l1repair',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                teacher=school, repair_teacher=repair,
                approved_manifests=[digest(manifest)], fixture_transport=True)
            saved = store.read(result['jobs'][0]['result_ref'])
            self.assertEqual(saved['status'], 'PASS')
            self.assertTrue(saved['repaired'])
            self.assertFalse(saved['first_pass_verified'])
            self.assertIn(('deepseek-flash', 'L1'), calls)
            settlements = [row for row in _all_raw(store)
                           if row.get('kind') == 'teacher-model-settlement'
                           and row.get('role') == 'L1']
            self.assertTrue(any(row.get('model') == 'deepseek-flash'
                                and row.get('status') in {'ACCEPTED', 'VERIFIED'}
                                for row in settlements))

    def test_l1_resume_deterministic_ref_injection_provenance_and_negative_controls(self):
        job = _trial_jobs()['lw-t10:role_weight-l1-gap']
        private = job['private']
        source = private['recovery_sources'][0]
        term = source['evidence_term']

        # Natural-language mention without structured refs: model_declared=false,
        # runtime injects the actual delivered ID, and strict first pass stays true.
        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, private['id'])
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-ref-inject',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts=_trial_scripts({private['id']: job}))
            saved = store.read(result['jobs'][0]['result_ref'])
            self.assertEqual(saved['status'], 'PASS')
            self.assertTrue(saved['first_pass_verified'])
            self.assertFalse(saved['repaired'])
            track = saved['ref_track']
            self.assertFalse(track['model_declared_ref_coverage'])
            self.assertEqual(track['runtime_injected_refs'], [term])
            self.assertTrue(track['post_injection_ref_coverage'])
            self.assertEqual(track['compensation_injection_provenance'][term],
                             'runtime_injected')
            self.assertTrue(track['injection_does_not_rehabilitate_model_declaration'])
            self.assertEqual(result['ref_track']['model_declared_ref_coverage'],
                             {'covered': 0, 'total': 1})
            self.assertEqual(result['ref_track']['post_injection_ref_coverage'],
                             {'covered': 1, 'total': 1})
            raw = _all_raw(store)
            prov = [row for row in raw if row.get('kind') == 'lw-d-l1-ref-provenance']
            self.assertEqual(len(prov), 1)
            self.assertFalse(prov[0]['model_declared_ref_coverage'])
            self.assertEqual(prov[0]['model_declared_refs'], [])
            self.assertEqual(prov[0]['runtime_injected_refs'], [term])
            self.assertTrue(prov[0]['post_injection_ref_coverage'])
            # The raw model compensation proposal stays unmodified; injection is
            # an explicit Runtime artifact, not retroactive model authorship.
            comp_proposals = [row for row in raw
                              if row.get('kind') == 'teacher-proposal'
                              and row.get('role') == 'L1'
                              and row.get('call_kind') == 'compensation']
            self.assertEqual(len(comp_proposals), 1)
            raw_content = store.read(comp_proposals[0]['proposal_ref'])
            raw_refs = [loc['ref'] for loc in lwb._l1_structured_ref_locations(raw_content)]
            self.assertNotIn(term, raw_refs)
            final_content = store.read(prov[0]['final_content_ref'])
            final_refs = [loc['ref'] for loc in lwb._l1_structured_ref_locations(final_content)]
            self.assertIn(term, final_refs)

        # Model-declared refs keep their provenance and are not overwritten.
        declared = _l1_contract(private, source['evidence_clause'], term)
        declared['contract']['ensures'][0]['refs'] = [term]
        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, private['id'])
            scripts = {private['id']: {
                'L1': [_l1_gap(private, '缺少仓库角色权重契约 role weight policy'), declared],
                'L2': [_l2_plan],
                'L3': [lambda p, r: _l3_edit(p, private['full_reference'])],
            }}
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-ref-declared',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts=scripts)
            saved = store.read(result['jobs'][0]['result_ref'])
            self.assertEqual(saved['status'], 'PASS')
            track = saved['ref_track']
            self.assertTrue(track['model_declared_ref_coverage'])
            self.assertEqual(track['runtime_injected_refs'], [])
            self.assertTrue(track['post_injection_ref_coverage'])
            self.assertEqual(track['compensation_injection_provenance'][term],
                             'model_declared')

        # Direct negative controls: refuse undelivered IDs and bad artifacts.
        contract = _l1_contract(private)
        value = {'path': source['path'], 'text': source['text']}
        evidence = dict(
            value=value, evidence_ref=digest(value),
            source='l0-tool:read_region', revision=source['revision'],
            verified=True)
        with self.assertRaises(lwb._EvidenceInjectionRejected):
            lwb._inject_l1_resume_refs(
                contract, evidence=evidence, source=source,
                evidence_ref=digest(value),
                injected_terms=['ev_not_delivered'])
        with self.assertRaises(lwb._EvidenceInjectionRejected):
            lwb._inject_l1_resume_refs(
                contract, evidence=dict(evidence, verified=False), source=source,
                evidence_ref=digest(value))
        with self.assertRaises(lwb._EvidenceInjectionRejected):
            lwb._inject_l1_resume_refs(
                contract, evidence=dict(evidence, evidence_ref='f' * 64),
                source=source, evidence_ref='f' * 64)
        with self.assertRaises(lwb._EvidenceInjectionRejected):
            lwb._inject_l1_resume_refs(
                contract,
                evidence=dict(value={'path': source['path'], 'text': 'unrelated'},
                              evidence_ref=digest({'path': source['path'], 'text': 'unrelated'}),
                              source='l0-tool:read_region', revision=source['revision'],
                              verified=True),
                source=source,
                evidence_ref=digest({'path': source['path'], 'text': 'unrelated'}))
        injected, provenance = lwb._inject_l1_resume_refs(
            contract, evidence=evidence, source=source, evidence_ref=digest(value))
        self.assertEqual(provenance['runtime_injected_refs'], [term])
        self.assertTrue(provenance['post_injection_coverage'])
        self.assertFalse(provenance['model_declared_coverage'])
        self.assertEqual(provenance['injection_provenance'][term], 'runtime_injected')
        self.assertIn(term, canonical(injected))

        # Semantic error remains fatal after ref injection: the injected L1
        # evidence refs do not make a wrong L3 implementation pass.
        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, private['id'])
            scripts = {private['id']: {
                'L1': [_l1_gap(private, '缺少仓库角色权重契约 role weight policy'),
                       _l1_contract(private)],
                'L2': [_l2_plan],
                'L3': [lambda p, r: _l3_edit(p, 'def role_weight(role):\n    return 999')],
            }}
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-semantic-dead',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts=scripts)
            saved = store.read(result['jobs'][0]['result_ref'])
            self.assertEqual(saved['status'], 'FAILED')
            self.assertFalse(saved['business_verified'])
            self.assertFalse(saved['first_pass_verified'])
            self.assertEqual(saved['stage'], 'L3_VERIFY')
            self.assertTrue(saved['ref_track']['post_injection_ref_coverage'])
            self.assertEqual(saved['ref_track']['runtime_injected_refs'], [term])

    def test_l1_resume_verification_failure_routes_to_deepseek_repair_and_revalidates(self):
        job = _trial_jobs()['lw-t10:role_weight-l1-gap']
        private = job['private']
        source = private['recovery_sources'][0]
        term = source['evidence_term']

        for repair_accepts in (True, False):
            with self.subTest(repair_accepts=repair_accepts):
                calls = []

                def handler(request):
                    body = json.loads(request.content)
                    model = body['model']
                    visible = json.loads(body['messages'][1]['content'])
                    role = visible.get('role')
                    role_id = role.get('id') if isinstance(role, dict) else role
                    projection = visible.get('projection') or {}
                    calls.append((model, role_id, visible.get('call_kind')))
                    if model == 'deepseek-flash':
                        content = (_l1_contract(private) if repair_accepts
                                   else _l1_gap(private, '仍缺角色权重契约，保持阻塞'))
                    elif role_id == 'L1':
                        if term not in canonical(projection):
                            content = _l1_gap(private, '缺少仓库角色权重契约 role weight policy')
                        else:
                            content = _l1_gap(private, '补偿后仍缺角色权重契约，保持阻塞')
                    elif role_id == 'L2':
                        content = _l2_plan(projection, None)
                    else:
                        content = _l3_edit(projection, private['full_reference'])
                    return httpx.Response(200, json={
                        'model': model,
                        'usage': {'prompt_tokens': 10, 'completion_tokens': 5,
                                  'total_tokens': 15},
                        'choices': [{'message': {'content': canonical(content)}}],
                    })

                with tempfile.TemporaryDirectory() as tmp:
                    vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
                    manifest = _single_manifest(vault, private['id'])
                    budget = ablation.AblationBudget(
                        40, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(40),
                        repair_limit=6)
                    school = ndt.NDTRoleProducer(
                        environ=TEST_ENV, transport=_mock_transport(handler),
                        budget=budget, provider_name='university',
                        view=lw.LIGHTWEIGHT_VIEW, timeout_seconds=10,
                        max_output_tokens=2048, max_transport_retries=0,
                        store=store, run_id='lw-t10-l1-resume-repair', arm=lwb.ARM)
                    repair = ndt.NDTRoleProducer(
                        environ=TEST_ENV, transport=_mock_transport(handler),
                        budget=budget, provider_name='deepseek',
                        view=lw.LIGHTWEIGHT_VIEW, timeout_seconds=10,
                        max_output_tokens=2048, max_transport_retries=0,
                        store=store, run_id='lw-t10-l1-resume-repair', arm=lwb.ARM)
                    result = run_batch(
                        store, vault, manifest, run_id='lw-t10-l1-resume-repair',
                        search={'max_money': 0},
                        harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                        'expected_school_model': 'qwen3.8-27b'},
                        teacher=school, repair_teacher=repair,
                        approved_manifests=[digest(manifest)], fixture_transport=True)
                    saved = store.read(result['jobs'][0]['result_ref'])
                    self.assertIn(('deepseek-flash', 'L1', 'repair'), calls)
                    self.assertEqual(result['budget']['repair_calls'], 1)
                    settlements = [row for row in _all_raw(store)
                                   if row.get('kind') == 'teacher-model-settlement'
                                   and row.get('model') == 'deepseek-flash'
                                   and row.get('role') == 'L1']
                    self.assertTrue(settlements)
                    self.assertEqual(settlements[-1]['call_kind'], 'repair')
                    if repair_accepts:
                        self.assertEqual(saved['status'], 'PASS')
                        self.assertTrue(saved['repaired'])
                        self.assertFalse(saved['first_pass_verified'])
                        track = saved['ref_track']
                        self.assertTrue(track['repair_attempted'])
                        self.assertEqual(track['repair_status'], 'VERIFIED')
                        self.assertFalse(track['final_model_declared_ref_coverage'])
                        self.assertTrue(track['final_post_injection_ref_coverage'])
                        self.assertEqual(track['final_runtime_injected_refs'], [term])
                        self.assertEqual(settlements[-1]['status'], 'VERIFIED')
                    else:
                        self.assertEqual(saved['status'], 'FAILED')
                        self.assertEqual(saved['stage'], 'L1_RESUME')
                        self.assertTrue(saved['repaired'])
                        self.assertFalse(saved['business_verified'])
                        self.assertFalse(saved['first_pass_verified'])
                        track = saved['ref_track']
                        self.assertTrue(track['repair_attempted'])
                        self.assertEqual(track['repair_status'], 'REJECTED')
                        self.assertFalse(track['final_post_injection_ref_coverage'])
                        self.assertEqual(settlements[-1]['status'], 'REJECTED')

    def test_in_flight_startup_reconciliation_append_only_and_trace_clean(self):
        jobs = _trial_jobs()
        stale_job = jobs['lw-t10:role_weight-l1-gap']
        clean_job = jobs['lw-t10:approval_mode-l1-gap']
        run_id = 'lw-t10-inflight'
        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = lwb.build_manifest(
                vault,
                jobs=[{'id': stale_job['id'], 'public': stale_job['public'],
                       'private': stale_job['private']},
                      {'id': clean_job['id'], 'public': clean_job['public'],
                       'private': clean_job['private']}],
                task_version=lwb.TRIAL10_TASK_VERSION)
            ledger = lwb.TraceLedger(store)
            claimed = ledger.claim(
                run_id=run_id, task_id=stale_job['id'], layer='L1', attempt=1,
                call_kind='original', provider='university', model='qwen3.8-27b')
            self.assertEqual(claimed['state'], 'claimed')
            stale_call_key = digest([run_id, stale_job['id'], 'L1', 1, 'original'])
            stale_settlement = dict(
                kind='teacher-model-settlement', run_id=run_id,
                task_id=stale_job['id'], role='L1', attempt=1,
                call_kind='original', call_key=stale_call_key,
                status='IN_FLIGHT', error_type='RuntimeError',
                prompt_tokens=0, completion_tokens=0, total_tokens=0,
                training_eligible=False)
            store.append('raw', 'probe:stale-settlement', stale_settlement)
            before_call = ledger.get(claimed['key'])
            before_raw = store.get('raw', 'probe:stale-settlement')

            result = run_batch(
                store, vault, manifest, run_id=run_id,
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts=_trial_scripts({clean_job['id']: clean_job}))
            by_job = {row['job']: row for row in result['jobs']}
            self.assertEqual(by_job[stale_job['id']]['status'], 'ISOLATED')
            self.assertTrue(by_job[stale_job['id']]['in_flight_isolated'])
            self.assertFalse(by_job[stale_job['id']]['model_trace_complete'])
            self.assertEqual(by_job[clean_job['id']]['status'], 'PASS')
            self.assertEqual(result['in_flight_reconciliation']['history_policy'],
                             'append_only_no_rewrite')
            self.assertEqual(result['in_flight_reconciliation']['reconciled_in_flight'], 1)
            self.assertEqual(result['in_flight_reconciliation']['isolated_tasks'],
                             [stale_job['id']])

            # Original trace_calls row and stale raw record are untouched.
            after_call = ledger.get(claimed['key'])
            self.assertEqual(after_call['status'], 'IN_FLIGHT')
            self.assertFalse(after_call['completed'])
            self.assertEqual(after_call['started_at'], before_call['started_at'])
            self.assertEqual(store.get('raw', 'probe:stale-settlement'), before_raw)
            reconciliations = [row for row in _all_raw(store)
                               if row.get('kind') == 'trace-in-flight-reconciliation']
            self.assertEqual(len(reconciliations), 1)
            self.assertEqual(reconciliations[0]['terminal_status'], 'INFRASTRUCTURE_ERROR')
            self.assertEqual(reconciliations[0]['isolation'],
                             'INTERRUPTED_UNKNOWN_OUTCOME')
            self.assertEqual(reconciliations[0]['history_policy'],
                             'append_only_no_rewrite')
            self.assertFalse(reconciliations[0]['counts_as_model_trace'])
            self.assertFalse(any(row.get('kind') == 'teacher-visible-input'
                                 and row.get('task_id') == stale_job['id']
                                 for row in _all_raw(store)))

            # Reconciled IN_FLIGHT settlement is excluded from model-trace counts.
            completeness = verify_trace_completeness(store, run_id=run_id)
            self.assertEqual(completeness['gaps'], [])
            self.assertEqual(completeness['reconciled_in_flight'], 1)
            self.assertEqual(completeness['excluded_reconciled_settlements'], 1)
            self.assertEqual(completeness['counts']['teacher-model-settlement'], 4)
            self.assertEqual(result['trace_completeness']['reconciled_in_flight'], 1)
            self.assertEqual(
                result['trace_completeness']['excluded_reconciled_settlements'], 1)

            # Same-run rerun is idempotent: no duplicate reconciliation or calls.
            raw_before_rerun = len(store.records('raw'))
            second = run_batch(
                store, vault, manifest, run_id=run_id,
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts=_trial_scripts({clean_job['id']: clean_job}))
            self.assertEqual(second['in_flight_reconciliation']['reconciled_in_flight'], 1)
            self.assertEqual(len(store.records('raw')), raw_before_rerun)
            self.assertEqual(sorted(row['status'] for row in second['jobs']),
                             ['ISOLATED', 'PASS'])

    def test_429_retry_continues_same_run_without_splitting_run_id(self):
        job = _trial_jobs()['lw-t10:role_weight-l1-gap']
        private = job['private']
        source = private['recovery_sources'][0]
        term = source['evidence_term']
        state = {'limited': False, 'requests': []}

        def handler(request):
            body = json.loads(request.content)
            model = body['model']
            visible = json.loads(body['messages'][1]['content'])
            role = visible.get('role')
            role_id = role.get('id') if isinstance(role, dict) else role
            projection = visible.get('projection') or {}
            state['requests'].append((model, role_id))
            if (model == 'qwen3.8-27b' and role_id == 'L1'
                    and not state['limited']):
                state['limited'] = True
                return httpx.Response(429, json={'error': 'fixture 429'})
            if role_id == 'L1':
                if term not in canonical(projection):
                    content = _l1_gap(private, '缺少仓库角色权重契约 role weight policy')
                else:
                    content = _l1_contract(private)
            elif role_id == 'L2':
                content = _l2_plan(projection, None)
            else:
                content = _l3_edit(projection, private['full_reference'])
            return httpx.Response(200, json={
                'model': model,
                'usage': {'prompt_tokens': 10, 'completion_tokens': 5,
                          'total_tokens': 15},
                'choices': [{'message': {'content': canonical(content)}}],
            })

        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, private['id'])
            budget = ablation.AblationBudget(
                40, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(40),
                repair_limit=6)
            school = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=_mock_transport(handler),
                budget=budget, provider_name='university',
                view=lw.LIGHTWEIGHT_VIEW, timeout_seconds=10,
                max_output_tokens=2048, max_transport_retries=2,
                rate_limit_backoff_seconds=0.0, transport_backoff_seconds=0.0,
                retry_backoff_cap_seconds=0.0, sleep=lambda _: None,
                store=store, run_id='lw-t10-429', arm=lwb.ARM)
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-429',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                teacher=school, approved_manifests=[digest(manifest)],
                fixture_transport=True)
            self.assertEqual(result['jobs'][0]['status'], 'PASS')
            self.assertEqual(result['budget']['transport_retries'], 1)
            self.assertEqual(result['budget']['total'], 5)
            self.assertEqual(state['requests'].count(('qwen3.8-27b', 'L1')), 3)
            retries = [row for row in _all_raw(store)
                       if row.get('kind') == ablation.RETRY_RECORD_KIND]
            self.assertEqual(len(retries), 1)
            self.assertEqual(retries[0]['run_id'], 'lw-t10-429')
            self.assertEqual(retries[0]['retry_reason'], 'rate_limit')
            self.assertIn('429', retries[0]['error'])
            self.assertFalse(any(row.get('status') == 'BLOCKED'
                                 for row in result['jobs']))

    def test_l1_contract_revision_and_l1_failure_wiring(self):
        job = _trial_jobs()['lw-t10:discount_bucket-l2-gap']
        private = job['private']

        def l1_example_only(projection, request):
            return _l1_gap(private, '示例缺失 example only')

        scripts = {
            private['id']: {
                'L1': [l1_example_only, _l1_contract(private)],
                'L2': [_l2_gap(private['id'],
                               '缺少仓库折扣策略折扣分档 policy',
                               ['discount policy']), _l2_plan],
                'L3': [lambda p, r: _l3_edit(p, private['full_reference'])],
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, private['id'])
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-revision',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts=scripts)
            saved = store.read(result['jobs'][0]['result_ref'])
            self.assertEqual(saved['status'], 'PASS')
            self.assertTrue(saved['contract_revision_used'])
            self.assertFalse(saved['first_pass_verified'])
            self.assertTrue(saved['recovery_observed'])
            raw = _all_raw(store)
            self.assertTrue(any(row.get('kind') == 'lw-d-l1-contract-revision'
                                and row.get('reason') == 'exampleOnly'
                                for row in raw))
            l1_roles = [row.get('call_kind') for row in raw
                        if row.get('kind') == 'layered-role-trajectory'
                        and row.get('role') == 'L1']
            self.assertIn('original', l1_roles)
            self.assertIn('compensation', l1_roles)

        # L1 schema failure without repair is FAILED (no fake pass).
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'store')
            ledger = lwb.TraceLedger(store)
            recorder = lwb.LwTraceRecorder(store, 'lw-t10-l1-fail', mode='offline-fixture')
            budget = ablation.AblationBudget(
                40, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(40), repair_limit=6)
            manifest = _single_manifest(
                Store(Path(tmp) / 'private'), private['id'])
            vault = Store(Path(tmp) / 'private')
            private_job = vault.read(manifest['jobs'][0]['evaluator_ref'])
            producer = lwb.ScriptedLWProducer(
                {'L1': [{'kind': 'wrong_branch'}], 'L2': [], 'L3': []})
            result = lwb.run_job(
                store, private_job, run_id='lw-t10-l1-fail', producer=producer,
                budget=budget, ledger=ledger, recorder=recorder)
            self.assertEqual(result['status'], 'FAILED')
            self.assertEqual(result['stage'], 'L1')
            self.assertEqual(result['reason'], 'l1_invocation_failed')
            self.assertFalse(result['business_verified'])
            self.assertIs(result['training_eligible'], False)
            self.assertFalse(any(row.get('kind') == 'bidirectional-safe-stop'
                                 for row in _all_raw(store)))

    def test_nonpreset_gap_cache_ask_user_and_negative_controls(self):
        jobs = _trial_jobs()
        jitter = jobs['lw-t10:discount_bucket-l2-gap']

        # 1) Unforeseen wording: preset topic groups fail, general classifier matches.
        rollout = jobs['lw-t10:rollout_channel-nonpreset']
        scripts = _trial_scripts({'lw-t10:rollout_channel-nonpreset': rollout})
        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, rollout['id'])
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-nonpreset',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts=scripts)
            self.assertEqual(result['jobs'][0]['status'], 'PASS')
            classes = [row for row in _all_raw(store)
                       if row.get('kind') == 'layered-information-classification'
                       and row.get('task_id') == rollout['id']]
            self.assertTrue(classes)
            self.assertTrue(any(row.get('preset') is False
                                and row.get('unforeseen') is True
                                for row in classes))

        # 2) Verified cache hit resumes without any L0 tool observation.
        private = jitter['private']
        source = private['recovery_sources'][0]
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'store')
            runtime = layered.LayeredRuntime(
                lwb.ScriptedLWProducer({}), store=store, run_id='lw-t10-cache',
                view=lw.LIGHTWEIGHT_VIEW)
            recovery.put_cache(
                runtime, source['cache_key'],
                {'path': source['path'], 'text': source['text']},
                source='operator-cache', revision=source['revision'], verified=True,
                verify_source=lambda value, origin, revision: True)
            vault = Store(Path(tmp) / 'private')
            manifest = _single_manifest(vault, jitter['id'])
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-cache',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts=_trial_scripts({jitter['id']: jitter}))
            self.assertEqual(result['jobs'][0]['status'], 'PASS')
            saved = store.read(result['jobs'][0]['result_ref'])
            self.assertEqual(saved['recovery_source'], 'cache')
            raw = _all_raw(store)
            self.assertTrue(any(row.get('kind') == 'layered-information-recovery'
                                and row.get('step') == 'CACHE_LOOKUP'
                                and row.get('cache_state') == 'HIT' for row in raw))
            self.assertFalse(any(row.get('kind') == 'teacher-tool-observation'
                                 for row in raw))

        # 3) ask_user: no answer -> SAFE_STOP; operator answer -> resume PASS.
        def l2_user_gap(projection, request):
            return {'kind': 'l2_need_context', 'target': private['id'],
                    'status': 'UNKNOWN',
                    'gap': {'category': 'INFORMATION',
                            'description': '需要用户确认业务决策',
                            'missing': ['business decision'],
                            'needed_from': 'user'}}

        for with_answer in (False, True):
            with self.subTest(ask_user=with_answer):
                with tempfile.TemporaryDirectory() as tmp:
                    vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
                    if with_answer:
                        manifest = _single_manifest(
                            vault, jitter['id'],
                            mutate=lambda j, c={'value': {'choice': 'allow'},
                                                'source': 'operator-test'}:
                                j.__setitem__('user_answers', {'L2': c}))
                    else:
                        manifest = _single_manifest(vault, jitter['id'])
                    scripts = {private['id']: {
                        'L1': [_l1_contract(private)],
                        'L2': [l2_user_gap, _l2_plan],
                        'L3': [lambda p, r: _l3_edit(p, private['full_reference'])],
                    }}
                    result = run_batch(
                        store, vault, manifest, run_id='lw-t10-ask-%s' % with_answer,
                        search={'max_money': 0},
                        harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                        'expected_school_model': 'qwen3.8-27b'},
                        transcripts=scripts)
                    raw = _all_raw(store)
                    self.assertTrue(any(row.get('step') == 'ASK_USER' for row in raw))
                    if with_answer:
                        self.assertEqual(result['jobs'][0]['status'], 'PASS')
                        self.assertTrue(any(row.get('step') == 'EVIDENCE_ACCEPTED'
                                            and row.get('via') == 'user' for row in raw))
                        self.assertTrue(any(row.get('step') == 'RESUME' for row in raw))
                    else:
                        self.assertEqual(result['jobs'][0]['status'], 'SAFE_STOP')
                        self.assertFalse(any(row.get('step') in {'RESUME', 'RESUME_RESULT'}
                                             for row in raw))
                        self.assertTrue(any(row.get('reason') == 'USER_INPUT_REQUIRED'
                                            for row in raw))

        # 4) Wrong request, missing retrieval result, and conflicting sources.
        def wrong_gap(projection, request):
            return _l2_gap(private['id'], '需要量子香蕉库存税率表',
                           ['quantum banana inventory tax table'])

        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, jitter['id'])
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-wrong',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts={private['id']: {
                    'L1': [_l1_contract(private)],
                    'L2': [wrong_gap], 'L3': []}})
            self.assertEqual(result['jobs'][0]['status'], 'SAFE_STOP')
            raw = _all_raw(store)
            self.assertFalse(any(row.get('step') in {'RESUME', 'RESUME_RESULT'}
                                 for row in raw))
            self.assertTrue(any(row.get('step') == 'UNRESOLVED'
                                and row.get('reason') == 'NO_TRUSTED_SOURCE'
                                for row in raw))

        def drop_contract(j):
            j['public_repo'].pop(source['path'], None)

        def conflict(j):
            extra = json.loads(canonical(source))
            extra.update(id=source['id'] + '-conflict', revision='f' * 64,
                         evidence_clause=source['evidence_clause'] + ' CONFLICT')
            j['recovery_sources'].append(extra)

        for label, mutate in (('no_result', drop_contract), ('conflict', conflict)):
            with self.subTest(negative=label):
                with tempfile.TemporaryDirectory() as tmp:
                    vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
                    manifest = _single_manifest(vault, jitter['id'], mutate=mutate)
                    result = run_batch(
                        store, vault, manifest, run_id='lw-t10-neg-' + label,
                        search={'max_money': 0},
                        harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                        'expected_school_model': 'qwen3.8-27b'},
                        transcripts=_trial_scripts({jitter['id']: jitter}))
                    self.assertEqual(result['jobs'][0]['status'], 'SAFE_STOP')
                    raw = _all_raw(store)
                    self.assertFalse(any(row.get('step') in {'RESUME', 'RESUME_RESULT'}
                                         for row in raw))
                    if label == 'conflict':
                        self.assertTrue(any(row.get('reason') == 'EVIDENCE_CONFLICT'
                                            for row in raw))
                    else:
                        self.assertTrue(any(row.get('step') == 'UNRESOLVED'
                                            for row in raw))

    def test_leak_hard_gate_all_positions_isolates_whole_task(self):
        jobs = _trial_jobs()
        clean_job = jobs['lw-t10:discount_bucket-l2-gap']
        # 1) Canary in public description isolates only the leaking task.
        def mutate_desc(job):
            job['description'] = job['description'] + ' ' + job['private_canary']

        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            leak_id = 'lw-t10:bucket_for-l2-gap'
            leak_base = jobs[leak_id]
            leak_private = json.loads(canonical(leak_base['private']))
            leak_private['description'] += ' ' + leak_private['private_canary']
            leak_public = dict(leak_base['public'])
            leak_public['description'] = leak_private['description']
            leak_private['task_digest'] = digest(leak_public)
            manifest = lwb.build_manifest(
                vault, jobs=[{'id': leak_id, 'public': leak_public, 'private': leak_private},
                             {'id': clean_job['id'], 'public': clean_job['public'],
                              'private': clean_job['private']}],
                task_version=lwb.TRIAL10_TASK_VERSION)
            scripts = _trial_scripts({clean_job['id']: clean_job})
            scripts[leak_id] = {'L1': [], 'L2': [], 'L3': []}
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-leak-precheck',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts=scripts)
            by_job = {row['job']: row for row in result['jobs']}
            self.assertEqual(by_job[leak_id]['status'], 'ISOLATED')
            self.assertTrue(by_job[leak_id]['leak_isolated'])
            self.assertEqual(by_job[clean_job['id']]['status'], 'PASS')
            raw = _all_raw(store)
            self.assertFalse(any(row.get('kind') == 'teacher-visible-input'
                                 and row.get('task_id') == leak_id for row in raw))
            self.assertTrue(any(row.get('kind') == 'layered-information-leak-isolation'
                                and row.get('phase') == 'PRECHECK_L1' for row in raw))

        # 2) Forbidden term in L1 output -> L2 precheck isolates before L2 call.
        private = clean_job['private']
        def l1_leak(projection, request):
            contract = _l1_contract(private)
            contract['contract']['ensures'].append({'predicate': 'total >= 1000 -> 20'})
            return contract
        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, clean_job['id'])
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-leak-l2',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts={clean_job['id']: {
                    'L1': [l1_leak], 'L2': [], 'L3': []}})
            saved = store.read(result['jobs'][0]['result_ref'])
            self.assertEqual(saved['status'], 'ISOLATED')
            self.assertEqual(saved['stage'], 'L2_PRECHECK')
            self.assertFalse(any(row.get('kind') == 'teacher-visible-input'
                                 and row.get('role') == 'L2'
                                 for row in _all_raw(store)))

        # 3) Forbidden term in L2 plan -> L3 precheck isolates before L3 call.
        l3_job = jobs['lw-t10:currency_code-l3-gap']
        l3_private = l3_job['private']
        def l2_leak(projection, request):
            plan = _l2_plan(projection, request)
            plan['steps'][0]['do'] = 'USD -> U mapping'
            return plan
        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, l3_job['id'])
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-leak-l3',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts={l3_job['id']: {
                    'L1': [_l1_contract(l3_private)], 'L2': [l2_leak], 'L3': []}})
            saved = store.read(result['jobs'][0]['result_ref'])
            self.assertEqual(saved['status'], 'ISOLATED')
            self.assertEqual(saved['stage'], 'L3_PRECHECK')
            self.assertFalse(any(row.get('kind') == 'teacher-visible-input'
                                 and row.get('role') == 'L3'
                                 for row in _all_raw(store)))

        # 4) Answer leak in the masked source isolates at L1 precheck.
        status = jobs['lw-t10:status_rank-l1-gap']
        def source_leak(j):
            j['source'] += '\n# ' + j['private_canary'] + '\n'
        with tempfile.TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, status['id'], mutate=source_leak)
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-leak-source',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                transcripts={status['id']: {'L1': [], 'L2': [], 'L3': []}})
            saved = store.read(result['jobs'][0]['result_ref'])
            self.assertEqual(saved['status'], 'ISOLATED')
            self.assertEqual(saved['stage'], 'PRECHECK_L1')
            self.assertFalse(any(row.get('kind') == 'teacher-visible-input'
                                 for row in _all_raw(store)))

    def test_dual_track_strict_rejection_is_never_rehabilitated(self):
        job = _trial_jobs()['lw-t10:discount_bucket-l2-gap']
        private = job['private']
        l1 = _l1_contract(private)
        task = dict(id=private['id'], function=private['function'], path=private['path'],
                    signature=private['signature'], return_type=private['return_type'],
                    task=private['description'], constraints=list(private['constraints']),
                    symbols=list(private['symbols']), output_type=dict(private['output_type']),
                    source=private['source'], region=dict(private['region']),
                    base_hash=private['base_hash'], hidden_cases=private['hidden_cases'],
                    hidden_obligations=private['hidden_obligations'],
                    expected_semantics=private['expected_semantics'],
                    specified=True, missing_facts=[], candidates={}, primitives=[],
                    training_eligible=False)
        projection = ndt._build_frozen_l2_projection(
            task, l1_content=l1, retrieval_policy='core_v1', view=lw.LIGHTWEIGHT_VIEW)
        # A plan that covers every ensure (diagnostic looks clean) but violates
        # strict return target resolution: strict validation must still fail.
        plan = _l2_plan(projection, None)
        plan['return'] = 'missing_output'
        self.assertEqual(
            lw.clause_coverage_diagnostics(plan, projection['bcs'])['missing_ensures'], [])
        validator = ndt._ndt_l2_validator(projection, view=lw.LIGHTWEIGHT_VIEW)
        with self.assertRaises(layered.LayeredSchemaError) as caught:
            validator(plan)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_RETURN_NOT_OUT')
        self.assertFalse(lw.diagnostic_clause_coverage_enabled())
        # Strict invalid output is FAILED through the production lane, not PASS.
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'store')
            ledger = lwb.TraceLedger(store)
            recorder = lwb.LwTraceRecorder(store, 'lw-t10-dual', mode='offline-fixture')
            budget = ablation.AblationBudget(
                40, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(40), repair_limit=6)
            vault = Store(Path(tmp) / 'private')
            manifest = _single_manifest(vault, private['id'])
            saved_job = vault.read(manifest['jobs'][0]['evaluator_ref'])
            producer = lwb.ScriptedLWProducer({
                'L1': [_l1_contract(saved_job)],
                'L2': [plan], 'L3': []})
            result = lwb.run_job(
                store, saved_job, run_id='lw-t10-dual', producer=producer,
                budget=budget, ledger=ledger, recorder=recorder)
            self.assertEqual(result['status'], 'FAILED')
            self.assertNotEqual(result['status'], 'PASS')
            self.assertFalse(result['business_verified'])
            self.assertFalse(any(row.get('kind') == 'lw-d-dual-track-diagnostic'
                                 for row in _all_raw(store)))


if __name__ == '__main__':
    unittest.main()
