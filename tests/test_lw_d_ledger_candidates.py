"""Offline acceptance for ticket 3: call ledger, full retrieval, lineage, candidates.

Every provider interaction is an in-memory httpx.MockTransport or an offline
fixture transcript.  No real API, network, secret value or formal training
admission is created here.
"""
import json
import tempfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from data_factory import l2_ablation as ablation
from data_factory import lightweight as lw
from data_factory import lw_d_batch as lwb
from data_factory import l2_ndt_experiment as ndt
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.teacher_batch import run_batch
from data_factory.trace_capture import (
    VIEW_REQUIRED_FIELDS,
    verify_trace_completeness,
)
from data_factory.training_admission import admit_view, build_view_source_index
from tests.test_lw_d_trial10_prep import (
    TEST_ENV,
    _l1_contract,
    _l1_gap,
    _l2_gap,
    _l2_plan,
    _l3_edit,
    _l3_gap,
    _single_manifest,
    _trial_jobs,
    _trial_scripts,
)


def _all_raw(store):
    return [row for row in store.records('raw') if isinstance(row, dict)]


def _views(store, run_id=None, purpose=None):
    rows = [row for row in store.records('raw')
            if isinstance(row, dict) and row.get('kind') == 'lw-view-record']
    if run_id is not None:
        rows = [row for row in rows if row.get('run') == run_id]
    if purpose is not None:
        rows = [row for row in rows if row.get('purpose') == purpose]
    return rows


def _artifact(store, ref):
    if not isinstance(ref, str) or len(ref) != 64:
        return None
    try:
        return store.read(ref)
    except Exception:
        return None


class LwDLedgerCandidateLiveTests(unittest.TestCase):
    def test_manifest_trace_and_ledger_keep_actual_sampling_model_and_scope(self):
        job_id = 'lw-t10:status_rank-l1-gap'
        job = _trial_jobs()[job_id]['private']
        source = job['recovery_sources'][0]
        term, clause = source['evidence_term'], source['evidence_clause']
        requests = []

        def handler(request):
            body = json.loads(request.content)
            requests.append(body)
            visible = json.loads(body['messages'][1]['content'])
            role_id = visible['role']['id']
            projection = visible['projection']
            if role_id == 'L1':
                if job['gap_stage'] == 'L1' and term not in canonical(projection):
                    content = _l1_gap(job, '缺少仓库策略契约 status rank policy')
                elif job['gap_stage'] == 'L1':
                    content = _l1_contract(job, clause, term)
                else:
                    content = _l1_contract(job)
            elif role_id == 'L2':
                content = _l2_plan(projection, None)
            else:
                content = _l3_edit(projection, job['full_reference'])
            return httpx.Response(200, json={
                'model': 'qwen3.8-27b-served-20261226',
                'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15},
                'choices': [{'message': {'content': canonical(content)}}],
            })

        with TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, job_id)
            budget = ablation.AblationBudget(
                40, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(40), repair_limit=6)
            school = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=httpx.MockTransport(handler), budget=budget,
                provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
                timeout_seconds=10, max_output_tokens=2048,
                max_transport_retries=0, store=store,
                run_id='lw-t10-ledger-live', arm=lwb.ARM,
                temperature=0.25, top_p=0.9, seed=11, candidate_count=1)
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-ledger-live',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                teacher=school, approved_manifests=[digest(manifest)],
                fixture_transport=True)
            self.assertEqual(result['jobs'][0]['status'], 'PASS')
            self.assertTrue(result['trace_completeness']['complete'])
            self.assertEqual(result['trace_completeness']['gaps'], [])
            self.assertEqual(len(requests), 4)
            for body in requests:
                self.assertEqual(body['temperature'], 0.25)
                self.assertEqual(body['top_p'], 0.9)
                self.assertEqual(body['seed'], 11)
                self.assertEqual(body['max_tokens'], 2048)
                self.assertFalse(body['stream'])
                self.assertEqual(body['response_format'], {'type': 'json_object'})
                self.assertNotIn('n', body)

            raw = _all_raw(store)
            manifest_row = next(row for row in raw
                                if row.get('kind') == 'ara-trace-run-manifest')
            self.assertNotEqual(manifest_row['repo_commit'], 'UNKNOWN')
            self.assertEqual(manifest_row['repo_commit'], lwb._repo_commit())
            self.assertNotEqual(manifest_row['tool_definitions'], 'UNKNOWN')
            self.assertEqual(manifest_row['tool_definitions_digest'],
                             digest(manifest_row['tool_definitions']))
            self.assertNotEqual(manifest_row['visible_scope'], 'UNKNOWN')
            self.assertEqual(manifest_row['visible_scope_digest'],
                             digest(manifest_row['visible_scope']))
            self.assertNotEqual(manifest_row['config_digest'], 'UNKNOWN')
            self.assertEqual(manifest_row['provider_id'], 'university')
            self.assertEqual(manifest_row['model_id'], 'qwen3.8-27b')
            self.assertEqual(manifest_row['model_version'], 'qwen3.8-27b')
            self.assertEqual(manifest_row['model_version_source'], 'configured')
            sampling = manifest_row['sampling']
            self.assertNotEqual(sampling, 'UNKNOWN')
            self.assertEqual(manifest_row['sampling_digest'], digest(sampling))
            teacher_sampling = sampling['teacher']
            self.assertEqual(teacher_sampling['temperature'], 0.25)
            self.assertEqual(teacher_sampling['top_p'], 0.9)
            self.assertEqual(teacher_sampling['seed'], 11)
            self.assertEqual(teacher_sampling['candidate_count'], 1)
            for key, expected in (('temperature', 0.25), ('top_p', 0.9),
                                  ('seed', 11), ('candidate_count', 1)):
                self.assertEqual(sampling[key], expected)
            self.assertIn('temperature', sampling['supported_parameters'])
            self.assertIn('temperature', teacher_sampling['sent_parameters'])
            self.assertIn('top_p', teacher_sampling['sent_parameters'])
            self.assertIn('seed', teacher_sampling['sent_parameters'])
            self.assertEqual(teacher_sampling['not_sent']['n'], 'single_candidate')
            self.assertRegex(teacher_sampling['request_fields_digest'], r'^[0-9a-f]{64}$')
            self.assertEqual(manifest_row['unknown_reasons'], {})
            self.assertIn('l0_read_only_tools', manifest_row['tool_definitions'])
            self.assertFalse(manifest_row['visible_scope']
                             ['private_evaluator_refs_visible_to_teacher'])

            ledger = lwb.TraceLedger(store)
            calls = [row for row in ledger.completed_calls('lw-t10-ledger-live')
                     if row.get('task_id') == job_id]
            self.assertEqual(len(calls), 4)
            for row in calls:
                self.assertEqual(row['provider'], 'university')
                self.assertEqual(row['model'], 'qwen3.8-27b')
                self.assertEqual(row['model_version'], 'qwen3.8-27b-served-20261226')
                self.assertEqual(row['model_version_source'], 'provider_response')
                self.assertEqual(row['sampling']['temperature'], 0.25)
                self.assertEqual(row['sampling']['top_p'], 0.9)
                self.assertEqual(row['sampling']['seed'], 11)
                self.assertEqual(row['sampling']['candidate_count'], 1)
                self.assertRegex(row['input_ref'], r'^[0-9a-f]{64}$')
                call_input = store.read(row['input_ref'])
                self.assertEqual(call_input['kind'], 'layered-call-input')
                self.assertIn('projection', call_input)
                self.assertIn('response_schema', call_input)
                self.assertTrue(call_input['template_digest'])
                self.assertTrue(call_input['schema_digest'])

            settlements = [row for row in raw
                           if row.get('kind') == 'teacher-model-settlement']
            self.assertEqual(len(settlements), 4)
            for row in settlements:
                self.assertEqual(row['model_version'], 'qwen3.8-27b-served-20261226')
                self.assertEqual(row['sampling']['temperature'], 0.25)
                self.assertTrue(row['input_ref'])

    def test_schema_repair_keeps_raw_input_output_and_repair_candidate(self):
        job_id = 'lw-t10:currency_code-l3-gap'
        job = _trial_jobs()[job_id]['private']
        source = job['recovery_sources'][0]
        calls = []

        def handler(request):
            body = json.loads(request.content)
            model_name = body['model']
            visible = json.loads(body['messages'][1]['content'])
            role = visible.get('role')
            role_id = role.get('id') if isinstance(role, dict) else role
            projection = visible.get('projection') or {}
            calls.append((model_name, role_id))
            if model_name == 'deepseek-flash':
                content = _l1_contract(job)
            elif role_id == 'L1':
                content = {'kind': 'wrong_branch'}
            elif role_id == 'L2':
                content = _l2_plan(projection, None)
            else:
                if source['evidence_term'] in canonical(projection):
                    content = _l3_edit(projection, job['full_reference'])
                else:
                    content = _l3_gap(job['id'], '缺少仓库策略 currency policy',
                                      [source['missing']])
            return httpx.Response(200, json={
                'model': model_name,
                'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15},
                'choices': [{'message': {'content': canonical(content)}}],
            })

        with TemporaryDirectory() as tmp:
            vault, store = Store(Path(tmp) / 'private'), Store(Path(tmp) / 'store')
            manifest = _single_manifest(vault, job_id)
            budget = ablation.AblationBudget(
                40, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(40), repair_limit=6)
            school = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=httpx.MockTransport(handler), budget=budget,
                provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
                timeout_seconds=10, max_output_tokens=2048,
                max_transport_retries=0, store=store,
                run_id='lw-t10-ledger-repair', arm=lwb.ARM)
            repair = ndt.NDTRoleProducer(
                environ=TEST_ENV, transport=httpx.MockTransport(handler), budget=budget,
                provider_name='deepseek', view=lw.LIGHTWEIGHT_VIEW,
                timeout_seconds=10, max_output_tokens=2048,
                max_transport_retries=0, store=store,
                run_id='lw-t10-ledger-repair', arm=lwb.ARM)
            result = run_batch(
                store, vault, manifest, run_id='lw-t10-ledger-repair',
                search={'max_money': 0},
                harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                                'expected_school_model': 'qwen3.8-27b'},
                teacher=school, repair_teacher=repair,
                approved_manifests=[digest(manifest)], fixture_transport=True)
            self.assertEqual(result['jobs'][0]['status'], 'PASS')
            self.assertIn(('deepseek-flash', 'L1'), calls)
            raw = _all_raw(store)
            ledger = lwb.TraceLedger(store)
            repair_calls = [row for row in ledger.completed_calls('lw-t10-ledger-repair')
                            if row.get('task_id') == job_id
                            and row.get('call_kind') == 'repair']
            self.assertEqual(len(repair_calls), 1)
            repair_call = repair_calls[0]
            self.assertEqual(repair_call['provider'], 'deepseek')
            self.assertEqual(repair_call['model'], 'deepseek-flash')
            self.assertRegex(repair_call['input_ref'], r'^[0-9a-f]{64}$')
            self.assertRegex(repair_call['raw_ref'], r'^[0-9a-f]{64}$')
            repair_input = store.read(repair_call['input_ref'])
            self.assertEqual(repair_input['kind'], 'repair-call-input')
            self.assertEqual(repair_input['role'], 'L1')
            self.assertIn('projection', repair_input['visible'])
            self.assertIn('response_schema', repair_input['visible'])
            self.assertIn('failure', repair_input['visible'])
            self.assertIn('last_failed_candidate', repair_input['visible'])
            self.assertTrue(repair_input['system_prompt_digest'])
            repaired_raw = store.read(repair_call['raw_ref'])
            if isinstance(repaired_raw, str):
                repaired_raw = json.loads(repaired_raw)
            self.assertEqual(repaired_raw['kind'], 'l1_formal_goal_contract')
            self.assertEqual(repair_call['model_version'], 'deepseek-flash')
            self.assertEqual(repair_call['sampling']['temperature'], 0)

            repair_results = [row for row in raw
                              if row.get('kind') == 'layered-contrast-repair-result']
            self.assertTrue(repair_results)
            self.assertEqual(repair_results[-1]['input_ref'], repair_call['input_ref'])
            self.assertEqual(repair_results[-1]['raw_ref'], repair_call['raw_ref'])
            self.assertEqual(repair_results[-1]['model'], 'deepseek-flash')
            self.assertEqual(repair_results[-1]['provider'], 'deepseek')
            self.assertIn('sampling', repair_results[-1])

            repair_trace = [row for row in raw
                            if row.get('kind') == 'teacher-repair-call-io']
            self.assertEqual(len(repair_trace), 1)
            self.assertEqual(repair_trace[0]['input_ref'], repair_call['input_ref'])
            self.assertEqual(repair_trace[0]['raw_ref'], repair_call['raw_ref'])
            self.assertIs(repair_trace[0]['training_eligible'], False)
            repair_visible = [row for row in raw
                              if row.get('kind') == 'teacher-visible-input'
                              and row.get('call_kind') == 'repair']
            self.assertEqual(len(repair_visible), 1)
            self.assertEqual(repair_visible[0]['projection_ref'],
                             repair_call['input_ref'])
            self.assertEqual(repair_visible[0]['model_version'], 'deepseek-flash')

            repair_candidates = [row for row in _views(
                store, run_id='lw-t10-ledger-repair', purpose='candidate_training')
                if row.get('raw_ref') == repair_call['raw_ref']]
            self.assertEqual(len(repair_candidates), 1)
            candidate = repair_candidates[0]
            self.assertEqual(candidate['role'], 'L1')
            self.assertEqual(candidate['label_scope'], 'verified_repair_output')
            self.assertIs(candidate['model_generated'], True)
            self.assertIs(candidate['negative_control'], False)
            self.assertTrue(candidate['parent_refs'])
            self.assertIs(candidate['training_eligible'], False)
            self.assertIn('teacher_generation', candidate['separation'])
            self.assertIs(candidate['separation']['runtime_assembly']['model_generated'],
                          False)

            completeness = verify_trace_completeness(
                store, run_id='lw-t10-ledger-repair')
            self.assertTrue(completeness['manifest_present'])
            self.assertEqual(completeness['gaps'], [])


class LwDLedgerCandidateOfflineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.job_id = 'lw-t10:bucket_for-l2-gap'
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        vault, cls.store = Store(root / 'private'), Store(root / 'store')
        cls.manifest = _single_manifest(vault, cls.job_id)
        scripts = {cls.job_id: _trial_scripts()[cls.job_id]}
        cls.result = run_batch(
            cls.store, vault, cls.manifest, run_id='lw-t10-ledger-offline',
            search={'max_money': 0},
            harness_limits={'total_http_limit': 40, 'repair_limit': 6,
                            'expected_school_model': 'qwen3.8-27b'},
            transcripts=scripts)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_retrieval_evidence_and_formal_catalog_snapshot_are_persisted(self):
        self.assertEqual(self.result['jobs'][0]['status'], 'PASS')
        raw = _all_raw(self.store)
        manifest_row = next(row for row in raw
                            if row.get('kind') == 'ara-trace-run-manifest')
        self.assertEqual(manifest_row['repo_commit'], lwb._repo_commit())
        self.assertEqual(manifest_row['model_version'], 'offline-fixture')
        self.assertEqual(manifest_row['sampling']['teacher']['applies'], False)
        self.assertEqual(manifest_row['sampling']['teacher']['candidate_count'], 1)
        retrieval_rows = [row for row in raw
                          if row.get('kind') == 'lw-d-primitive-projection'
                          and row.get('task_id') == self.job_id]
        self.assertEqual(len(retrieval_rows), 1)
        row = retrieval_rows[0]
        executor = ablation._retrieval_executor()
        self.assertEqual(row['catalog_digest'], digest(executor.catalog))
        self.assertEqual(row['provider_digest'], digest(executor.providers))
        self.assertEqual(row['executor_snapshot_digest'], digest(executor.snapshot))
        self.assertRegex(row['catalog_snapshot_version'], r'^[0-9a-f]{64}$')
        self.assertNotEqual(row['catalog_snapshot_version'], row['catalog_digest'])
        self.assertGreaterEqual(row['top_n'], 1)
        self.assertGreaterEqual(row['raw_count'], row['returned_count'])
        self.assertTrue(row['ranked_ids'])
        self.assertTrue(row['filtered'])
        self.assertEqual(sum(row['filtered_reasons'].values()),
                         sum(len(item['reasons']) for item in row['filtered']))
        self.assertTrue(row['omitted_ids'])
        self.assertEqual(row['omitted_count'], len(row['omitted_ids']))
        self.assertTrue(row['injected_ids'])
        self.assertTrue(row['cache_identities'])
        self.assertIs(row['primitive_permissions']['binding_authorized'], False)
        self.assertIs(row['primitive_permissions']['executable'], False)
        self.assertIs(row['training_eligible'], False)

        frozen = _artifact(self.store, row['frozen_projection_ref'])
        self.assertIsNotNone(frozen)
        frozen_records = [r for r in raw
                          if r.get('kind') == ndt.FROZEN_PROJECTION_KIND
                          and r.get('task_id') == self.job_id]
        self.assertEqual(len(frozen_records), 1)
        self.assertEqual(frozen_records[0]['projection_ref'],
                         row['frozen_projection_ref'])
        self.assertEqual(frozen_records[0]['catalog_snapshot_version'],
                         row['catalog_snapshot_version'])
        self.assertEqual(frozen_records[0]['omitted_ids'], row['omitted_ids'])
        self.assertIs(frozen_records[0]['training_eligible'], False)
        self.assertEqual(frozen['catalog_digest'], row['catalog_digest'])
        self.assertEqual(frozen['catalog_snapshot_version'],
                         row['catalog_snapshot_version'])
        self.assertEqual(frozen['ranked_ids'], row['ranked_ids'])
        self.assertEqual(frozen['filtered'], row['filtered'])
        self.assertEqual(frozen['omitted_ids'], row['omitted_ids'])
        self.assertEqual(frozen['cache_identities'], row['cache_identities'])
        self.assertIs(frozen['training_eligible'], False)
        evidence = frozen['projection']['primitive_projection']['evidence']
        self.assertEqual(evidence['catalog']['digest'], row['catalog_digest'])
        self.assertEqual(evidence['ranking']['ranked_ids'], row['ranked_ids'])
        self.assertEqual(evidence['ranking']['filtered'], row['filtered'])
        self.assertEqual(evidence['injection']['omitted_ids'], row['omitted_ids'])
        primitive = _artifact(self.store, row['primitive_projection_ref'])
        self.assertIsNotNone(primitive)
        self.assertEqual(primitive['evidence']['ranking']['raw_count'],
                         row['raw_count'])

        # The model still sees only the closed compact projection, while the
        # complete retrieval evidence remains queryable in the frozen record.
        l2_visible = [r for r in raw
                      if r.get('kind') == 'teacher-visible-input'
                      and r.get('role') == 'L2'
                      and r.get('call_kind') == 'original']
        self.assertEqual(len(l2_visible), 1)
        compact = self.store.read(l2_visible[0]['projection_ref'])
        self.assertTrue({'node_id', 'bcs', 'symbol_scope', 'candidates'} <= set(compact))
        self.assertTrue(set(compact) <= {'node_id', 'bcs', 'symbol_scope',
                                         'candidates', 'feedback'})
        self.assertNotIn('primitive_projection', compact)
        self.assertEqual(len(compact['candidates']), row['returned_count'])
        self.assertNotEqual(l2_visible[0]['projection_digest'],
                            frozen['projection_digest'])
        self.assertEqual(l2_visible[0]['projection_digest'], digest(compact))
        self.assertRegex(row['compact_projection_digest'], r'^[0-9a-f]{64}$')
        self.assertNotEqual(row['compact_projection_digest'],
                            frozen['projection_digest'])

        views = _views(self.store, run_id='lw-t10-ledger-offline')
        self.assertTrue(views)
        for view in views:
            self.assertEqual(view['versions']['catalog'], row['catalog_digest'])
            self.assertEqual(view['versions']['catalog_snapshot'],
                             row['catalog_snapshot_version'])

    def test_cross_layer_lineage_and_causal_chain_are_reconstructable(self):
        raw = _all_raw(self.store)
        self.assertFalse(any(row.get('kind') == 'lw-d-lineage-recording-fallback'
                             for row in raw))
        views = {row['record_id']: row for row in _views(
            self.store, run_id='lw-t10-ledger-offline')}
        handoffs = [row for row in views.values()
                    if row.get('from_role') and row.get('to_role')]
        self.assertTrue(any(row['from_role'] == 'L1' and row['to_role'] == 'L2'
                            for row in handoffs))
        self.assertTrue(any(row['from_role'] == 'L2' and row['to_role'] == 'L3'
                            for row in handoffs))
        for handoff in handoffs:
            self.assertIsNotNone(handoff['parent'])
            self.assertIn(handoff['parent'], views)
            self.assertIn(handoff['parent'], handoff['parent_refs'])
            self.assertIs(handoff['runtime_assembled'], True)
            self.assertIs(handoff['model_generated'], False)
            self.assertIs(handoff['training_eligible'], False)

        invocation_views = [
            row for row in views.values()
            if row.get('purpose') == 'layered_trace'
            and row.get('role') in {'L1', 'L2', 'L3'}
            and not row.get('from_role')
            and not row.get('supervision')]
        self.assertTrue(invocation_views)
        self.assertTrue(any(row.get('parent') for row in invocation_views))
        l2_handoff = next(row for row in handoffs
                          if row['from_role'] == 'L1' and row['to_role'] == 'L2')
        l2_child = [row for row in invocation_views
                    if row.get('role') == 'L2'
                    and row.get('parent') == l2_handoff['record_id']]
        self.assertTrue(l2_child)
        self.assertIn(l2_handoff['record_id'], l2_child[0]['parent_refs'])

        verifications = [row for row in views.values()
                         if row.get('stage') and row.get('status') in {'PASS', 'FAIL', 'UNKNOWN'}
                         and row.get('role') == 'L3'
                         and row.get('purpose') == 'layered_trace']
        self.assertTrue(verifications)
        for verification in verifications:
            self.assertEqual(verification['run'], 'lw-t10-ledger-offline')
            self.assertIsNotNone(verification['parent'])
            self.assertIn(verification['parent'], views)
            self.assertTrue(verification['check_refs'])
            self.assertIsNotNone(_artifact(self.store, verification['check_refs'][0]))

        candidates = _views(self.store, run_id='lw-t10-ledger-offline',
                            purpose='candidate_training')
        self.assertTrue(candidates)
        l3_candidates = [row for row in candidates if row.get('role') == 'L3']
        self.assertTrue(l3_candidates)
        chain = []
        cursor = l3_candidates[-1]
        seen = set()
        while cursor is not None:
            self.assertNotIn(cursor['record_id'], seen)
            seen.add(cursor['record_id'])
            self.assertIs(cursor['training_eligible'], False)
            chain.append(cursor)
            parent = cursor.get('parent')
            cursor = views.get(parent) if parent else None
        roles = [row.get('role') or row.get('from_role') for row in chain]
        self.assertIn('L3', roles)
        self.assertIn('L2', roles)
        self.assertIn('L1', roles)
        self.assertTrue(any(row.get('from_role') for row in chain))

    def test_every_valid_role_decision_forms_candidate_evidence_and_not_negative(self):
        raw = _all_raw(self.store)
        trajectories = [row for row in raw
                        if row.get('kind') == 'layered-role-trajectory'
                        and row.get('run_id') == 'lw-t10-ledger-offline'
                        and row.get('role') in {'L1', 'L2', 'L3'}
                        and row.get('status') == 'ACCEPTED']
        candidates = _views(self.store, run_id='lw-t10-ledger-offline',
                            purpose='candidate_training')
        self.assertEqual(len(candidates), len(trajectories))
        by_invocation = {row['invocation']: row for row in candidates}
        for trajectory in trajectories:
            invocation = 'candidate:%s:%s' % (
                trajectory['role'], trajectory['invocation_id'])
            self.assertIn(invocation, by_invocation)
            candidate = by_invocation[invocation]
            for field in VIEW_REQUIRED_FIELDS:
                self.assertIn(field, candidate)
            self.assertIs(candidate['training_eligible'], False)
            self.assertIs(candidate['model_generated'], True)
            self.assertIs(candidate['negative_control'], False)
            self.assertEqual(candidate['label_scope'],
                             'accepted_role_output')
            input_payload = _artifact(self.store, candidate['projection_ref'])
            self.assertIsNotNone(input_payload)
            self.assertEqual(input_payload['kind'], 'lw-role-decision-input')
            self.assertIn('projection', input_payload)
            self.assertTrue(input_payload['schema_digest'])
            self.assertTrue(input_payload['template_digest'])
            raw_payload = _artifact(self.store, candidate['raw_ref'])
            self.assertIsNotNone(raw_payload)
            output_payload = _artifact(self.store, candidate['expanded_ref'])
            self.assertIsNotNone(output_payload)
            supervision = candidate['supervision']
            self.assertEqual(supervision['input']['call_input_ref'],
                             candidate['projection_ref'])
            self.assertEqual(supervision['output']['raw_ref'], candidate['raw_ref'])
            self.assertEqual(supervision['output']['content_ref'],
                             candidate['expanded_ref'])
            self.assertIs(supervision['negative_control'], False)
            self.assertFalse(supervision['runtime_assembled'])
            separation = candidate['separation']
            self.assertEqual(set(separation), {
                'teacher_generation', 'runtime_assembly', 'tool_observation',
                'verification', 'soft_evaluation', 'admission'})
            self.assertIs(separation['teacher_generation']['model_generated'], True)
            self.assertEqual(separation['teacher_generation']['provider'],
                             'offline-fixture')
            self.assertEqual(separation['teacher_generation']['model_version'],
                             'offline-fixture')
            self.assertIs(separation['runtime_assembly']['model_generated'], False)
            self.assertEqual(separation['verification']['status'],
                             'ROLE_OUTPUT_ACCEPTED')
            self.assertEqual(separation['soft_evaluation']['status'], 'UNSCORED')
            self.assertEqual(separation['admission']['status'], 'NOT_ADMITTED')
            self.assertIs(separation['admission']['training_eligible'], False)

        # Queue candidate records reference the view records and keep assembly
        # fields separate from teacher supervision and negative controls.
        queue_candidates = [row for row in raw
                            if row.get('run_id') == 'lw-t10-ledger-offline'
                            and row.get('version') == 'role-queue-0.1'
                            and row.get('role') in {'L0', 'L1', 'L2', 'L3'}
                            and 'admission' in row
                            and 'teacher_content' in row]
        self.assertTrue(queue_candidates)
        self.assertTrue(any(row['role'] == 'L0' for row in queue_candidates))
        for row in queue_candidates:
            self.assertIs(row['admission']['training_eligible'], False)
            self.assertIs(row['runtime_assembly']['model_generated'], False)
            self.assertIs(row['supervision']['negative_control'], False)
            self.assertTrue(row['candidate_view_refs'])
            if row['role'] == 'L0':
                self.assertIs(row['teacher_content']['model_generated'], False)
                self.assertIn(row['supervision']['label_scope'],
                              {'runtime_assembly_only', 'runtime_tool_observation'})
            else:
                self.assertTrue(row['teacher_content']['model_generated'])
                self.assertTrue(row['teacher_content']['raw_model_refs'])
                self.assertTrue(row['supervision']['self_contained_input_output'])

        # Existing exporter-side view admission sees candidate records as
        # view records, but rejects them because they are not admitted training.
        source_index = build_view_source_index(list(_views(
            self.store, run_id='lw-t10-ledger-offline')))
        reasons = admit_view(candidates[0], source_index)
        self.assertIn('purpose_not_admitted:candidate_training', reasons)


if __name__ == '__main__':
    unittest.main()
