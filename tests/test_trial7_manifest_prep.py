"""Offline preparation acceptance for the comprehensive trial-7 manifest.

No real API, no network, no credential value and no production Store write.
All model calls in the rehearsal go through ``httpx.MockTransport`` and every
record keeps ``training_eligible=False``.
"""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from data_factory import l2_ablation as ablation
from data_factory import l2_ndt_experiment as ndt
from data_factory import lightweight as lw
from data_factory import real_repo_teacher as real_teacher
from data_factory import trial7_manifest as t7
from data_factory import trial7_runner as runner
from data_factory.common.schema import ROOT, canonical, digest
from data_factory.common.storage import Store
from data_factory.layered_contrast_expand import HiddenAssertionRunner
from data_factory.real_repo_teacher import (
    guard_public_projection, verify_candidate, verify_task_oracle,
)
from data_factory.trace_ledger import TraceLedger
from tests.test_lw_d_trial10_prep import TEST_ENV

C1_MANIFEST = ROOT / 'configs' / 'c1_first_batch_manifest.json'


def _strip_newline(text):
    if text.endswith('\r\n'):
        return text[:-2]
    if text.endswith('\n'):
        return text[:-1]
    return text


# -- lw-d MockTransport helpers --------------------------------------------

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
        ensures.append({'predicate': 'Follow the public contract for '
                                    + job['function'] + '.'})
    return {
        'kind': 'l1_formal_goal_contract', 'target': job['id'],
        'goal': {'statement': 'Implement %s per task contract.' % job['function'],
                 'obligations': []},
        'contract': {'inputs': inputs, 'output': job['output_type'],
                     'requires': [], 'ensures': ensures, 'effects': []},
        'holes': [],
    }


def _l1_gap(job, text):
    return {
        'kind': 'l1_formal_goal_contract', 'target': job['id'],
        'goal': {'hole': 'H1'}, 'contract': {'hole': 'H1'},
        'holes': [{'id': 'H1', 'kind': 'unknown', 'description': text,
                   'blocking': True}],
    }


def _l2_plan(projection):
    return {
        'kind': lw.PLAN_KIND,
        'steps': [{
            'in': list(projection['bcs']['inputs']),
            'do': 'Process inputs according to the public contract and return result.',
            'out': 'result', 'checks': list(projection['bcs']['ensures']),
        }],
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
            'contract_change': False,
        },
    }


# -- real-repo helpers -----------------------------------------------------

def _real_l1(task_id, statement='Complete the real-repo task'):
    return {
        'kind': 'l1_formal_goal_contract', 'target': task_id,
        'goal': {'statement': statement, 'obligations': ['use public context only']},
        'contract': {
            'inputs': [{'name': 'context', 'type': {'unknown': True}}],
            'output': {'unknown': True}, 'requires': [],
            'ensures': [{'predicate': 'bounded replacement satisfies public contract'}],
            'effects': [],
        }, 'holes': [],
    }


def _real_l2(projection, candidate_id):
    return {
        'kind': 'bir_body', 'candidate_id': candidate_id,
        'target': projection['node_id'],
        'function': projection['bcs']['function'],
        'body': [{'op': 'return', 'value': {'ref': projection['bcs']['symbols'][0]}}],
    }


def _real_l3_patch(task, oracle):
    projection = task['role_projections']['L3']
    region = projection['region']
    original = _strip_newline(real_teacher._span_text(
        oracle['base_snapshot_text'], region['start_line'], region['end_line']))
    return {
        'kind': 'l3_local_edit', 'target': task['task_id'],
        'path': oracle['path'], 'mode': 'patch',
        'start_line': region['start_line'], 'end_line': region['end_line'],
        'original': original, 'replacement': oracle['expected_replacement_text'],
        'base_hash': oracle['base_hash'],
    }


def _ratings(candidate, score):
    text = canonical(candidate)
    if 'plan_high' in text:
        quality = {name: 4 for name in
                   ('feasibility', 'complexity', 'memory', 'engineering', 'safety')}
    elif 'plan_low' in text:
        quality = {'feasibility': 4, 'complexity': 2, 'memory': 2,
                   'engineering': 2, 'safety': 4}
    else:
        quality = {name: score for name in
                   ('feasibility', 'complexity', 'memory', 'engineering', 'safety')}
    alignment = {name: 3 for name in ('contract', 'constraints', 'intent')}

    def row(value):
        return {'score': value, 'evidence': 'public:candidate',
                'reason': 'offline mock scoring'}

    return {'quality': {k: row(v) for k, v in quality.items()},
            'alignment': {k: row(v) for k, v in alignment.items()}}


class Trial7ManifestPrepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='trial7-class-')
        cls.vault = Store(Path(cls.tmp.name) / 'vault')
        cls.manifest = t7.build_trial7_manifest(cls.vault)
        cls.lw_manifest = cls.manifest['task_families']['lw_d']['manifest']
        cls.lw_privates = {
            row['id']: cls.vault.read(row['evaluator_ref'])
            for row in cls.lw_manifest['jobs']
        }
        cls.role_tasks = {
            row['id']: cls.vault.read(row['evaluator_ref'])
            for row in cls.manifest['task_families']['independent_roles']['tasks']
        }
        cls.real_records = {
            row['id']: cls.vault.read(row['evaluator_ref'])
            for row in cls.manifest['task_families']['real_repo']['tasks']
        }

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def temp_store(self, prefix='trial7-store-'):
        temp = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(temp.cleanup)
        return Store(Path(temp.name) / 'store')

    # -- 1. manifest coverage, sources, digest, budget, gates, public bound --

    def test_manifest_coverage_sources_digest_and_public_boundary(self):
        # Determinism across independent vaults.
        with tempfile.TemporaryDirectory(prefix='trial7-det-') as tmp:
            other = Store(Path(tmp) / 'vault')
            second = t7.build_trial7_manifest(other)
            self.assertEqual(digest(self.manifest), digest(second))
            self.assertEqual(canonical(self.manifest), canonical(second))
            self.assertEqual(digest(self.manifest), t7.trial7_manifest_digest())

        self.assertEqual(self.manifest['version'], 'trial7-comprehensive-v1')
        self.assertEqual(self.manifest['trial_id'], 'trial7-comprehensive-20261227')
        self.assertIs(self.manifest['training_eligible'], False)
        self.assertIs(self.manifest['formal_export_allowed'], False)

        lw_rows = self.manifest['task_families']['lw_d']['tasks']
        role_rows = self.manifest['task_families']['independent_roles']['tasks']
        real_rows = self.manifest['task_families']['real_repo']['tasks']
        self.assertEqual(len(lw_rows), 12)
        self.assertEqual(len(role_rows), 5)
        self.assertEqual(len(real_rows), 5)

        # Every required coverage axis is present.
        cov = self.manifest['coverage']
        for role in ('L0', 'L1', 'L2', 'L3'):
            self.assertGreaterEqual(len(cov['independent_role'][role]), 1)
        self.assertEqual(len(cov['baseline_no_gap']), 2)
        self.assertEqual(len(cov['end_to_end']), 10)
        self.assertEqual(len(cov['bidirectional_recovery']), 10)
        self.assertEqual(len(cov['real_repo_completion']), 1)
        self.assertEqual(set(cov['fim_four_conditions']), set(t7.FIM_CONDITIONS))
        self.assertEqual(cov['primitive_use_proposal'],
                         ['lw-t7:role-l2-primitive-plan'])
        self.assertTrue(cov['scoring_feedback'])
        self.assertIs(cov['data_consumption']['training_eligible'], False)

        # Multi-candidate comparison has both N=2 and N=3 high-value states.
        counts = {row['candidate_count'] for row in cov['multi_candidate_comparison']}
        self.assertTrue({2, 3} <= counts)
        lw_policy = self.manifest['task_families']['lw_d']['decision_sampling']
        self.assertEqual(len(lw_policy), 2)
        for key, spec in lw_policy.items():
            self.assertNotIn('reason', spec)
            task_id, role, call_kind = key.rsplit(':', 2)
            self.assertEqual(call_kind, 'initial')
            descriptor = next(row for row in lw_rows if row['id'] == task_id)
            if descriptor['requires_gap']:
                self.assertNotEqual(descriptor['gap_stage'], role)
        real_policy = self.manifest['task_families']['real_repo']['decision_sampling']
        self.assertEqual(len(real_policy),
                         len(real_rows) * len(t7.REAL_REPO_ROLES))
        self.assertTrue(all(spec['candidate_count'] == 2
                            for spec in real_policy.values()))

        # Task sources are legal, distinct and do not touch reserved sets.
        all_ids = ([row['id'] for row in lw_rows]
                   + [row['id'] for row in role_rows]
                   + [row['id'] for row in real_rows])
        self.assertEqual(len(all_ids), len(set(all_ids)))
        for row in lw_rows:
            self.assertEqual(row['license'], 'local_authored_internal')
            self.assertFalse(row['source_kind'].startswith('frozen'))
            self.assertIs(row['training_eligible'], False)
        for row in role_rows:
            self.assertEqual(row['license'], 'local_authored_internal')
            self.assertEqual(row['source_kind'], 'local_authored_trial7')
            self.assertIs(row['training_eligible'], False)
        for row in real_rows:
            self.assertEqual(row['source_kind'], 'fixed_local_git_repo')
            self.assertEqual(row['repo'], 'local:behavior-prototype')
            self.assertEqual(len(row['commit']), 40)
            self.assertIs(row['training_eligible'], False)
            self.assertIs(row['license']['formal_training_allowed'], False)
            self.assertNotEqual(row['license']['decision'], 'blocked')
            self.assertEqual(row['contamination']['status'], 'not_matched')
        c1 = json.loads(C1_MANIFEST.read_text(encoding='utf-8'))
        reserved = {row['id'] for row in c1['jobs']}
        reserved |= {row['task']['target'] for row in c1['jobs']}
        reserved |= {'H%d' % index for index in range(1, 21)}
        self.assertFalse(set(all_ids) & reserved)
        self.assertFalse({row['id'] for row in role_rows} & set(self.lw_privates))
        # No path/function collision between new locally authored tasks and trial10.
        trial10_functions = {row['function'] for row in
                             t7.trial10.trial10_task_definitions()}
        new_functions = {row['function'] for row in self.lw_privates.values()
                         if row['source_kind'] == 'local_authored_trial7'}
        self.assertFalse(new_functions & trial10_functions)

        # Public manifest does not leak private material.
        public_text = canonical(self.manifest)
        for canary in t7.CANARIES.values():
            self.assertNotIn(canary, public_text)
        for forbidden_key in ('hidden_cases', 'full_reference', 'private_oracle',
                              'reference_output', 'stub_output', 'private_canary',
                              'answer_leak_terms', 'forbidden_initial'):
            self.assertNotIn('"%s"' % forbidden_key, public_text)
        for record in self.real_records.values():
            self.assertNotIn(record['oracle']['target_text'], public_text)
        for row in lw_rows:
            self.assertNotIn(self.lw_privates[row['id']]['full_reference'],
                             public_text)
        # JSON round-trip preserves the digest.
        with tempfile.TemporaryDirectory(prefix='trial7-json-') as tmp:
            path = Path(tmp) / 'manifest.json'
            written = t7.write_manifest(path)
            self.assertEqual(written, digest(self.manifest))
            parsed = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(digest(parsed), digest(self.manifest))

        # Budget accounting and 429 / repair policy.
        budget = self.manifest['budget_plan']
        self.assertEqual(budget['school_http_logical_by_mode'], {
            'single_candidate': 39,
            'multi_candidate': 17,
            'recovery': 10,
            'scoring': 9,
            'total': 75,
        })
        self.assertEqual(budget['deepseek_repair']['expected_calls'], 0)
        self.assertEqual(budget['deepseek_repair']['max_calls'], 10)
        self.assertEqual(budget['http_429_policy']['max_transport_retries'], 2)
        self.assertEqual(budget['http_429_policy']['min_interval_seconds'], 7.5)
        self.assertGreater(budget['token_estimate']['school_expected_tokens'], 0)
        self.assertEqual(budget['paid_routes'],
                         {'paid_provider_enabled': False,
                          'max_paid_budget': 0, 'search_max_money': 0})

        # Hard/quality gates draft.
        hard = self.manifest['gates']['hard_gates']
        for key in ('terminal_rate', 'trace_completeness', 'zero_leak',
                    'training_eligible_false', 'model_guard', 'digest_match',
                    'budget', 'no_primitive_side_effect', 'offline_consumption'):
            self.assertIn(key, hard)
        self.assertEqual(hard['model_guard']['expected_school_model'],
                         'qwen3.8-27b')
        quality = self.manifest['gates']['quality_gates_draft']
        self.assertIn('strict_first_pass', quality)
        self.assertIn('stratified_statistics', quality)
        self.assertIn('candidate_comparison', quality)
        self.assertIn('scoring_feedback', quality)
        self.assertTrue(quality['rollback_triggers'])

        # Preflight guard and digest CLI.
        preflight = t7.preflight(environ=TEST_ENV)
        self.assertEqual(preflight['status'], 'PREFLIGHT')
        self.assertEqual(preflight['school_model'], 'qwen3.8-27b')
        blocked = t7.preflight(environ=TEST_ENV, expected_school_model='other-model')
        self.assertEqual(blocked['status'], 'BLOCKED')
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = t7.main(['--print-manifest-digest'])
        self.assertEqual(code, 0)
        printed = json.loads(out.getvalue())
        self.assertEqual(printed['manifest_digest'], digest(self.manifest))
        self.assertIs(printed['training_eligible'], False)

    # -- 2. hidden cases + reference pass / stub rejected --------------------

    def test_hidden_cases_reference_pass_and_stubs_rejected(self):
        # lw-d tasks: every reference passes hidden assertions and every stub fails.
        for task_id, job in sorted(self.lw_privates.items()):
            self.assertTrue(job['hidden_cases'], task_id)
            self.assertTrue(job['hidden_obligations'], task_id)
            self.assertIs(job['training_eligible'], False)
            with tempfile.TemporaryDirectory(prefix='trial7-ver-') as tmp:
                root = Path(tmp)
                target = root / job['path']
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(job['full_reference'], encoding='utf-8')
                verifier_task = dict(id=job['id'], path=job['path'],
                                     function=job['function'],
                                     hidden_cases=job['hidden_cases'])
                good = HiddenAssertionRunner(verifier_task).run(
                    root, context={'path': job['path']})
                self.assertEqual(good['status'], 'PASS', task_id)
                args = ', '.join(part.strip()
                                 for part in job['signature'].split(',') if part.strip())
                target.write_text(
                    'def %s(%s):\n    return None\n' % (job['function'], args),
                    encoding='utf-8')
                bad = HiddenAssertionRunner(verifier_task).run(
                    root, context={'path': job['path']})
                self.assertEqual(bad['status'], 'FAIL', task_id)
                if not job['requires_gap']:
                    self.assertEqual(job['gap_stage'], 'none')
                    self.assertEqual(job['recovery_sources'], [])

        # Independent role tasks: reference PASS, stub FAIL, Primitive pending.
        store = self.temp_store()
        for task_id, task in sorted(self.role_tasks.items()):
            ref = t7.verify_role_task(task, task['reference_output'], store=store)
            stub = t7.verify_role_task(task, task['stub_output'], store=store)
            self.assertEqual(ref['status'], 'PASS', task_id)
            self.assertEqual(stub['status'], 'FAIL', task_id)
            self.assertEqual(task['source_kind'], 'local_authored_trial7')
            self.assertEqual(task['license'], 'local_authored_internal')
            if task_id == 'lw-t7:role-l2-primitive-plan':
                outcomes = t7.stage_primitive_proposal(
                    store, task, task['reference_output'], scope='role-check',
                    occurrence_id=task_id + ':ref')
                self.assertTrue(outcomes)
                for outcome in outcomes:
                    self.assertEqual(outcome['approval'], 'pending')
                    self.assertIs(outcome['available_for_bind'], False)
                    self.assertIs(outcome['installed'], False)
                    self.assertIs(outcome['training_eligible'], False)
                self.assertEqual(store.records('primitive_promotions'), [])

        # Real-repo tasks: oracle consistency, hidden target boundary, reference
        # PASS and stub rejected through the independent verifier.
        condition_tasks = {}
        for task_id, record in sorted(self.real_records.items()):
            task, oracle = record['task'], record['oracle']
            consistency = verify_task_oracle(task, oracle, repo_root=ROOT)
            self.assertTrue(consistency['consistent'], consistency)
            condition_tasks[task['condition']] = (task, oracle)
            for role, projection in task['role_projections'].items():
                self.assertTrue(guard_public_projection(projection, task, oracle))
                self.assertNotIn(oracle['target_text'], canonical(projection))
            self.assertFalse(canonical(task['public_context']).find(
                oracle['target_text']) >= 0)
            if task['condition'] == 'queryable':
                from data_factory.real_repo_teacher import record_condition_observations
                observations = record_condition_observations(store, task, oracle)
                self.assertEqual({row['tool'] for row in observations},
                                 {'get_dependency_context', 'get_public_contract'})
                for row in observations:
                    self.assertFalse(
                        canonical(store.get('raw', row['observation_ref'])).find(
                            oracle['target_text']) >= 0)
            if task['condition'] == 'cache_invalidated':
                cache = task['public_context']['cache']
                self.assertEqual(cache['status'], 'INVALIDATED')
                self.assertTrue(cache['must_refresh'])
                self.assertTrue(cache['stale_cached_answer_is_not_authoritative'])
                self.assertNotEqual(cache['cached_file_sha256'],
                                    cache['current_file_sha256'])
            if task['condition'] == 'tool_unavailable':
                availability = task['public_context']['tool_availability']
                self.assertEqual(availability['repository_query']['status'],
                                 'UNAVAILABLE')
                self.assertEqual(availability['repository_query']['error_code'],
                                 'TOOL_UNAVAILABLE')
                self.assertTrue(task['public_context']['fallback'][
                    'must_not_fabricate_observations'])
            if task['condition'] == 'sufficient_information':
                self.assertIn('dependencies', task['public_context'])
                self.assertIn('public_contract', task['public_context'])
            if task['condition'] == 'queryable':
                self.assertIn('query_catalog', task['public_context'])
                self.assertNotIn('dependencies', task['public_context'])
                self.assertNotIn('public_contract', task['public_context'])
            if task['condition'] == 'base':
                self.assertEqual(task['task_kind'], 'completion')

        self.assertEqual(set(condition_tasks),
                         {'base'} | set(t7.FIM_CONDITIONS))

        # Reference patch passes independent verification; stub patch fails.
        sample_task_id, sample_record = next(
            (task_id, record) for task_id, record in sorted(self.real_records.items())
            if record['task']['condition'] == 'sufficient_information')
        task, oracle = sample_record['task'], sample_record['oracle']
        reference = verify_candidate(store, task, oracle, 'L3', 't7-ref',
                                     _real_l3_patch(task, oracle))
        self.assertEqual(reference['status'], 'PASS')
        self.assertIs(reference['training_eligible'], False)
        wrong = _real_l3_patch(task, oracle)
        wrong['replacement'] = '    return None'
        stub = verify_candidate(store, task, oracle, 'L3', 't7-stub', wrong)
        # Parseable alternative without behavioral evidence is UNKNOWN, not a
        # negative sample; the original reference patch remains exact PASS.
        self.assertEqual(stub['status'], 'UNKNOWN')
        self.assertIs(stub['executed'], False)
        self.assertIs(stub['negative_sample'], False)
        self.assertIs(stub['checks']['syntax_parse'], True)
        self.assertIs(stub['checks']['exact_source_reconstruction'], False)
        syntax_wrong = _real_l3_patch(task, oracle)
        syntax_wrong['replacement'] = '    return ('
        syntax_bad = verify_candidate(store, task, oracle, 'L3', 't7-syntax-bad', syntax_wrong)
        self.assertEqual(syntax_bad['status'], 'FAIL')
        self.assertIs(syntax_bad['executed'], True)
        self.assertIs(syntax_bad['checks']['syntax_parse'], False)

    # -- 3. offline MockTransport full-chain rehearsal -----------------------

    def test_mocktransport_full_chain_rehearsal_no_real_api(self):
        with tempfile.TemporaryDirectory(prefix='trial7-full-') as tmp:
            root = Path(tmp)
            vault = Store(root / 'vault')
            store = Store(root / 'store')
            manifest = t7.build_trial7_manifest(vault)
            manifest_digest = digest(manifest)
            lw_privates = {
                row['id']: vault.read(row['evaluator_ref'])
                for row in manifest['task_families']['lw_d']['manifest']['jobs']
            }
            role_tasks = {
                row['id']: vault.read(row['evaluator_ref'])
                for row in manifest['task_families']['independent_roles']['tasks']
            }
            real_records = {
                row['id']: vault.read(row['evaluator_ref'])
                for row in manifest['task_families']['real_repo']['tasks']
            }
            calls = []

            def choices_response(model, content_list, n):
                choices = [{'message': {'content': canonical(content)}}
                           for content in content_list[:n]]
                return httpx.Response(200, json={
                    'model': model,
                    'usage': {'prompt_tokens': 100, 'completion_tokens': 50,
                              'total_tokens': 150},
                    'choices': choices,
                })

            def handler(request):
                body = json.loads(request.content)
                model = body.get('model')
                visible = json.loads(body['messages'][1]['content'])
                role_obj = visible.get('role')
                role_id = role_obj.get('id') if isinstance(role_obj, dict) else role_obj
                projection = visible.get('projection') or {}
                node_id = projection.get('node_id')
                n = int(body.get('n', 1))
                calls.append((model, role_id, node_id, n))
                if isinstance(node_id, str) and node_id.startswith(
                        runner.SCORING_NODE_PREFIX):
                    context = json.loads(projection['context'])
                    content = _ratings(context.get('candidate'), 3)
                    return choices_response(model, [content], 1)
                if node_id in role_tasks:
                    task = role_tasks[node_id]
                    return choices_response(model, [task['reference_output']], 1)
                if node_id in real_records:
                    record = real_records[node_id]
                    task, oracle = record['task'], record['oracle']
                    if role_id == 'L1':
                        contents = [
                            _real_l1(node_id, 'Complete the real-repo task'),
                            _real_l1(node_id, 'Complete the task using public context'),
                        ]
                    elif role_id == 'L2':
                        contents = [
                            _real_l2(projection, 'plan_high'),
                            _real_l2(projection, 'plan_low'),
                        ]
                    else:
                        patch = _real_l3_patch(task, oracle)
                        contents = [patch, copy.deepcopy(patch)]
                    return choices_response(model, contents, max(n, 1))
                if node_id in lw_privates:
                    job = lw_privates[node_id]
                    src = (job.get('recovery_sources') or [None])[0]
                    term = src.get('evidence_term') if src else None
                    stage = job.get('gap_stage')
                    if role_id == 'L1':
                        if stage == 'L1' and term not in canonical(projection):
                            content = _l1_gap(
                                job, '缺少仓库策略契约 %s policy' % job['function'])
                        elif stage == 'L1':
                            content = _l1_contract(
                                job, src['evidence_clause'], term)
                        else:
                            content = _l1_contract(job)
                    elif role_id == 'L2':
                        if stage == 'L2' and term not in canonical(projection):
                            content = _l2_gap(
                                node_id, '缺少仓库策略 %s policy' % job['function'],
                                [src['missing']])
                        else:
                            content = _l2_plan(projection)
                    else:
                        if stage == 'L3' and term not in canonical(projection):
                            content = _l3_gap(
                                node_id, '缺少仓库策略 %s policy' % job['function'],
                                [src['missing']])
                        else:
                            content = _l3_edit(projection, job['full_reference'])
                    if n > 1:
                        contents = []
                        for index in range(n):
                            candidate = copy.deepcopy(content)
                            if role_id == 'L2' and candidate.get('steps'):
                                candidate['steps'][0]['do'] = (
                                    str(candidate['steps'][0].get('do', ''))
                                    + ' variant %d' % index)
                            elif role_id == 'L3' and candidate.get('replacement'):
                                candidate['replacement'] += (
                                    '\n    # variant %d' % index if index else '')
                            contents.append(candidate)
                        return choices_response(model, contents, n)
                    return choices_response(model, [content], 1)
                raise AssertionError('unknown mock request: %r %r' % (node_id, role_id))

            def build_teacher(run_id, budget_limit=90):
                budget = ablation.AblationBudget(
                    budget_limit, arm='LW-D',
                    shared=ablation.GlobalAttemptBudget(budget_limit),
                    repair_limit=10)
                return ndt.NDTRoleProducer(
                    environ=TEST_ENV, transport=httpx.MockTransport(handler),
                    budget=budget, provider_name='university',
                    view=lw.LIGHTWEIGHT_VIEW, timeout_seconds=10,
                    max_output_tokens=2048, max_transport_retries=0,
                    store=store, run_id=run_id, arm='LW-D')

            # Digest gate: no approved digest -> rejected before any HTTP call.
            teacher = build_teacher('trial7-mock-gate')
            with self.assertRaises(ValueError):
                runner.run_trial7(
                    store, vault, manifest, run_id='trial7-mock-gate',
                    teacher=teacher, approved_manifests=[],
                    fixture_transport=True)
            self.assertEqual(calls, [])
            # Synthetic client without fixture_transport is rejected before HTTP.
            with self.assertRaises(ValueError):
                runner.run_trial7(
                    store, vault, manifest, run_id='trial7-mock-gate',
                    teacher=teacher, approved_manifests=[manifest_digest],
                    fixture_transport=False)
            self.assertEqual(calls, [])
            # CLI live entry without approved digest exits BLOCKED and creates no Store.
            import contextlib
            import io
            cli_root = root / 'cli-unapproved'
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = runner.main([
                    '--run-id', 'trial7-cli-gate',
                    '--store-root', str(cli_root), '--live'])
            self.assertEqual(code, 1)
            self.assertIn('manifest digest not approved', out.getvalue())
            self.assertFalse(cli_root.exists())

            # Full MockTransport rehearsal.
            teacher = build_teacher('trial7-mock')
            result = runner.run_trial7(
                store, vault, manifest, run_id='trial7-mock', teacher=teacher,
                approved_manifests=[manifest_digest], fixture_transport=True,
                max_claims=4)

            self.assertEqual(result['mode'], 'offline-mocktransport')
            self.assertEqual(result['manifest_digest'], manifest_digest)
            self.assertIs(result['training_eligible'], False)
            self.assertTrue(all(result['hard_gates'].values()),
                            result['hard_gates'])

            # lw-d: 2 no-gap baselines + 10 end-to-end recoveries all PASS.
            lw_jobs = result['stages']['lw_d']['jobs']
            self.assertEqual(len(lw_jobs), 12)
            self.assertTrue(all(row['status'] == 'PASS' for row in lw_jobs))
            by_id = {row['job']: row for row in lw_jobs}
            for baseline in ('lw-t7:clamp_percent-baseline',
                             'lw-t7:normalize_tag-baseline'):
                self.assertIs(by_id[baseline]['first_pass_verified'], True)
                self.assertIs(by_id[baseline]['gap_requested'], False)
                self.assertIs(by_id[baseline]['recovery_observed'], False)
                self.assertIs(by_id[baseline]['leak_clean'], True)
            for task_id, descriptor in [
                (row['id'], row) for row in
                manifest['task_families']['lw_d']['tasks']
                if row['category'] == 'end_to_end_recovery']:
                self.assertIs(by_id[task_id]['gap_requested'], True)
                self.assertIs(by_id[task_id]['recovery_observed'], True)
                self.assertIs(by_id[task_id]['first_pass_verified'], True)
            tc = result['stages']['lw_d']['trace_completeness']
            self.assertIs(tc['complete'], True)
            self.assertEqual(tc['gaps'], [])
            modes = result['stages']['lw_d']['model_calls_by_sampling_mode']
            self.assertEqual(modes['best_of_n'],
                             {'logical_calls': 2, 'returned_candidates': 5})
            self.assertEqual(modes['single_candidate']['logical_calls'], 44)

            # Multi-candidate records preserve all choices and never gate.
            lw_candidates = [
                row for row in store.records('raw')
                if isinstance(row, dict)
                and row.get('kind') == 'lw-decision-candidate'
                and row.get('run_id') == 'trial7-mock'
                and row.get('task_id') in lw_privates
            ]
            self.assertEqual(len(lw_candidates), 5)
            self.assertEqual({row['validation']['status'] for row in lw_candidates},
                             {'VALID'})
            self.assertTrue(all(row['training_eligible'] is False
                                for row in lw_candidates))
            self.assertTrue(any(row['selected'] for row in lw_candidates))

            # Independent L0-L3 role tasks, including Primitive staging boundary.
            role_results = result['stages']['independent_roles']['results']
            self.assertEqual(len(role_results), 5)
            self.assertTrue(all(row['status'] == 'PASS' for row in role_results))
            self.assertEqual({row['role'] for row in role_results},
                             {'L0', 'L1', 'L2', 'L3'})
            primitive = result['stages']['independent_roles']['primitive_outcomes']
            self.assertTrue(primitive)
            for outcome in primitive:
                self.assertEqual(outcome['approval'], 'pending')
                self.assertIs(outcome['available_for_bind'], False)
                self.assertIs(outcome['installed'], False)
                self.assertIs(outcome['training_eligible'], False)
            self.assertEqual(store.records('primitive_promotions'), [])
            l2_role = next(row for row in role_results if row['role'] == 'L2')
            self.assertEqual(
                l2_role['task_id'], 'lw-t7:role-l2-primitive-plan')

            # Real-repo completion + FIM four conditions with independent PASS.
            real = result['stages']['real_repo']
            self.assertEqual(real['counts']['tasks'], 5)
            self.assertEqual(real['counts']['work_items'], 15)
            self.assertEqual(real['counts']['completed'], 15)
            self.assertEqual(real['counts']['failed'], 0)
            self.assertEqual(real['counts']['candidates'], 30)
            self.assertEqual(real['counts']['verified_pass'], 30)
            self.assertEqual(real['counts']['verified_fail'], 0)
            self.assertEqual(real['errors'], [])
            self.assertEqual(real['network_calls'], 0)
            real_tasks = {record['task']['condition'] for record in real_records.values()}
            self.assertEqual(real_tasks, {'base'} | set(t7.FIM_CONDITIONS))
            conditions = {
                row['condition'] for row in manifest['task_families']['real_repo']['tasks']
                if row['category'] == 'fim_four_conditions'
            }
            self.assertEqual(conditions, set(t7.FIM_CONDITIONS))

            # Scoring feedback: 9 evaluations and preference/optimization samples.
            scoring = result['stages']['scoring_feedback']
            self.assertEqual(len(scoring['evaluations']), 9)
            self.assertEqual({row['kind'] for row in scoring['samples']},
                             {'preference', 'optimization'})
            self.assertEqual(len(scoring['samples']), 4)
            all_soft = [
                row for row in store.records('raw')
                if isinstance(row, dict) and row.get('kind') == 'role-soft-evaluation-4b'
            ]
            self.assertEqual(len(all_soft), 9)
            for evaluation in all_soft:
                self.assertIs(evaluation['training_eligible'], False)
                self.assertEqual(evaluation['admission']['status'], 'NOT_ADMITTED')
            sample_rows = [
                row for row in store.records('raw')
                if isinstance(row, dict) and str(row.get('kind', '')).startswith('role-')
                and str(row.get('kind', '')).endswith('-sample-4b')
            ]
            self.assertEqual(len(sample_rows), 4)
            self.assertTrue(all(row['training_eligible'] is False
                                for row in sample_rows))

            # Data consumption closed loop: derive, offline export, audit, consume.
            consumption = result['stages']['data_consumption']
            self.assertGreater(consumption['derivation_counts']['views'], 0)
            coverage = consumption['coverage']
            ready = {name for name, row in coverage.items()
                     if row['status'] == 'READY'}
            self.assertEqual(ready, {
                'INTERACTION', 'GROUNDING', 'REASONING', 'IMPLEMENTATION-FIM',
                'RECOVERY', 'DELIVERY', 'REVIEW-PREFERENCE',
            })
            self.assertEqual(coverage['REVERSE_TRANSLATION']['status'], 'NOT_RUN')
            self.assertTrue(consumption['audit']['ok'], consumption['audit'])
            self.assertEqual(consumption['audit']['issues'], [])
            self.assertGreater(consumption['admitted_count'], 0)
            self.assertGreater(consumption['blocked_count'], 0)
            body = consumption['consumption']
            self.assertGreater(body['rows'], 0)
            self.assertGreater(body['fim_rows'], 0)
            self.assertGreater(body['chat_rows'], 0)
            self.assertIs(body['formal_export'], False)
            self.assertIs(body['training_eligible'], False)
            self.assertGreater(body['steps_accepted'], 0)
            self.assertIs(body['parameters_updated'], True)

            # Mode accounting matches the approved budget plan exactly.
            accounting = result['mode_accounting']
            self.assertEqual(accounting['school_http_logical_by_mode'],
                             manifest['budget_plan']['school_http_logical_by_mode'])
            self.assertEqual(accounting['deepseek_repair_calls'], 0)
            self.assertEqual(len(calls), 75)
            self.assertTrue(all(call[0] == 'qwen3.8-27b' for call in calls))
            self.assertEqual(sum(1 for call in calls if call[3] > 1), 17)

            # No training_eligible=true and no private canary in any stored record.
            raw_rows = [row for row in store.records('raw') if isinstance(row, dict)]
            for row in raw_rows:
                text = canonical(row)
                self.assertNotIn('"training_eligible":true', text.replace(' ', ''))
            # Scan only model/training-visible inputs; private audit records may
            # legitimately list the canary terms they checked.
            visible_rows = [
                row for row in store.records('raw')
                if isinstance(row, dict)
                and row.get('kind') in {'teacher-visible-input', 'layered-call-input'}
            ]
            self.assertTrue(visible_rows)
            for row in visible_rows:
                ref = row.get('projection_ref') or row.get('input_ref')
                if isinstance(ref, str) and len(ref) == 64:
                    visible_text = canonical(store.read(ref))
                    for canary in t7.CANARIES.values():
                        self.assertNotIn(canary, visible_text)
            for row in store.records('raw'):
                if isinstance(row, dict) and row.get('kind') == 'lw-decision-candidate':
                    visible_text = canonical(row)
                    for canary in t7.CANARIES.values():
                        self.assertNotIn(canary, visible_text)


if __name__ == '__main__':
    unittest.main()
