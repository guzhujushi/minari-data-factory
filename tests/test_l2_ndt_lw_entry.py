"""Offline lw/0.1 experiment entry acceptance; all HTTP is MockTransport."""
import copy
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from data_factory import l2_ndt_experiment as ndt
from data_factory import gap_compensation as gaps
from data_factory import layered_harness as layered
from data_factory import lightweight as lw
from data_factory.common.schema import canonical
from data_factory.common.storage import Store
from data_factory.trace_capture import (
    VIEW_RECORD_KIND,
    VIEW_REQUIRED_FIELDS,
    view_record_digest,
)
from data_factory.training_admission import admit_view, build_view_source_index
from tests.test_l2_ndt_experiment import TEST_ENV, _make_handler, _tiny_task
from tests.test_lightweight import _bcs, _projection


LW = layered.LIGHTWEIGHT_VIEW
HANDOFF_SCHEMA = 'lw_handoff_01'


def _schema_kinds(schema):
    if not isinstance(schema, dict):
        return []
    kinds = []
    for branch in schema.get('oneOf') or []:
        if isinstance(branch, dict):
            kinds.append(((branch.get('properties') or {}).get('kind') or {}).get('const'))
    return kinds


def _schema_from_wire(body, visible):
    if isinstance(visible.get('response_schema'), dict):
        return copy.deepcopy(visible['response_schema'])
    system = body['messages'][0]['content']
    marker = '必须严格满足以下 response_schema：\n'
    if marker not in system:
        return None
    return json.loads(system.rsplit(marker, 1)[1])


def _lw_plan(projection):
    bcs = projection['bcs']
    return {'kind': lw.PLAN_KIND,
            'steps': [{'in': list(bcs['inputs']), 'do': 'return x + 1',
                       'out': 'result', 'checks': list(bcs['ensures'])}],
            'return': 'result'}


def _l3_edit(projection):
    return {'kind': 'l3_local_edit', 'target': projection['node_id'],
            'path': projection['path'], 'mode': 'patch',
            'start_line': 2, 'end_line': 2,
            'original': '    raise NotImplementedError',
            'replacement': '    return x + 1',
            'base_hash': projection['base_hash'],
            'plan_fidelity': {
                'adopted': [{'id': 's1', 'kind': 'step',
                             'reason': 'implemented locally'}],
                'adapted': [], 'not_adopted': [], 'deviations': [],
                'contract_change': False}}


class LightweightNDTEntryTests(unittest.TestCase):
    def test_expected_school_model_rejects_mismatch_before_http_or_store(self):
        requests = []

        def forbidden(request):
            requests.append(request)
            raise AssertionError('model mismatch must not send HTTP')

        env = dict(TEST_ENV, UNIVERSITY_MODEL='deepseek-chat')
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'mismatch'
            with self.assertRaisesRegex(ValueError, 'school model mismatch') as error:
                ndt.run_experiment(
                    environ=env, transport=httpx.MockTransport(forbidden),
                    store_root=root, tasks_override=[_tiny_task('model-guard')],
                    view=LW, routing_mode='evidence',
                    retrieval_policy='core_v1', task_version='fixture-v1',
                    expected_school_model='qwen3.8-27b',
                    diagnostic_clause_coverage=True,
                    allow_paid_repair=False, min_interval_seconds=0,
                    sleep=lambda _: None)
            self.assertIn('deepseek-chat', str(error.exception))
            self.assertEqual(requests, [])
            self.assertFalse(root.exists())

    def test_expected_school_model_matching_preflight_and_cli(self):
        def forbidden(request):
            raise AssertionError('preflight must not send HTTP')

        with TemporaryDirectory() as tmp:
            summary = ndt.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(forbidden),
                store_root=Path(tmp) / 'matching',
                tasks_override=[_tiny_task('model-guard')],
                view=LW, task_version='fixture-v1', preflight_only=True,
                expected_school_model='qwen3.8-27b',
                allow_paid_repair=False)
            self.assertEqual(summary['status'], 'PREFLIGHT')
            self.assertEqual(summary['models']['school'], 'qwen3.8-27b')
            self.assertIs(summary['training_eligible'], False)

            with patch.dict('os.environ', dict(TEST_ENV, UNIVERSITY_MODEL='deepseek-chat'),
                            clear=True):
                with self.assertRaisesRegex(ValueError, 'school model mismatch'):
                    ndt.main([
                        '--preflight', '--view', LW,
                        '--task-version', 'fixture-v1',
                        '--expected-school-model', 'qwen3.8-27b',
                        '--store-root', str(Path(tmp) / 'cli-mismatch'),
                    ])
            self.assertFalse((Path(tmp) / 'cli-mismatch').exists())

    def test_mock_transport_diagnostic_records_both_clause_errors(self):
        task = _tiny_task('probe-diagnostic')
        with lw.diagnostic_clause_coverage():
            t_prompt = ndt.t_conversion_prompt(view=LW)
        self.assertIn('不得为凑引用补写 N 未提供的语义', t_prompt)
        self.assertIn('内部转换失败不得冒充外部事实', t_prompt)
        self.assertIn('bcs.effects', t_prompt)
        self.assertIn('when/otherwise', t_prompt)
        with lw.diagnostic_clause_coverage():
            self.assertIn('replacement 可长于 region', ndt.l3_ndt_prompt(view=LW))
        base, _ = _make_handler()
        l3_projections = []
        n_l3_projections = []

        def handler(request):
            body = json.loads(request.content)
            visible = json.loads(body['messages'][1]['content'])
            projection = visible.get('projection') or {}
            role = visible.get('role') or {}
            schema = _schema_from_wire(body, visible)
            if role.get('id') == 'L2' and lw.PLAN_KIND in _schema_kinds(schema):
                plan = _lw_plan(projection)
                plan['steps'][0]['checks'] = list(projection['bcs']['requires'])
                return httpx.Response(200, json={
                    'choices': [{'message': {'content': canonical(plan)}}],
                    'usage': {'prompt_tokens': 100, 'completion_tokens': 50,
                              'total_tokens': 150}})
            if role.get('id') == 'L3' and 'plan' in projection:
                l3_projections.append(copy.deepcopy(projection))
                return httpx.Response(200, json={
                    'choices': [{'message': {'content': canonical(_l3_edit(projection))}}],
                    'usage': {'prompt_tokens': 100, 'completion_tokens': 50,
                              'total_tokens': 150}})
            if role.get('id') == 'L3':
                n_l3_projections.append(copy.deepcopy(projection))
            return base(request)

        def run(root, diagnostic):
            return ndt.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=root, tasks_override=[task], view=LW,
                routing_mode='evidence', retrieval_policy='core_v1',
                run_id='lw-diagnostic-test', task_version='fixture-v1',
                diagnostic_clause_coverage=diagnostic,
                allow_paid_repair=False, min_interval_seconds=0,
                sleep=lambda _: None, max_transport_retries=0,
                review_enabled=False)

        with TemporaryDirectory() as strict_tmp, TemporaryDirectory() as diag_tmp:
            strict = run(Path(strict_tmp), False)
            diagnostic = run(Path(diag_tmp), True)
        strict_rows = {row['group']: row for row in strict['task_results']}
        diag_rows = {row['group']: row for row in diagnostic['task_results']}
        for group in ('D', 'T'):
            self.assertNotEqual(strict_rows[group]['state'], 'COMPLETED')
            self.assertFalse(strict_rows[group]['l2_original_strict_validation']['passed'])
            original = diag_rows[group]['l2_original_clause_coverage']
            self.assertFalse(original['strict_validation']['passed'])
            self.assertEqual(original['strict_validation']['error_code'],
                             'LIGHTWEIGHT_DO_ACCEPTANCE')
            self.assertTrue(original['reference_coverage']['missing_ensures'])
            self.assertEqual(original['reference_coverage']['do_without_acceptance'], [0])
            self.assertIs(diag_rows[group]['training_eligible'], False)
            self.assertTrue(diag_rows[group]['l3_compensation_outcome']['reached'])
        self.assertFalse(strict['diagnostic_clause_coverage'])
        self.assertTrue(diagnostic['diagnostic_clause_coverage'])
        self.assertEqual(strict['prompt_version'], 'baseline')
        self.assertEqual(diagnostic['prompt_version'],
                         'lw-ndt-handoff-parity-20261224-v2')
        self.assertEqual(len(l3_projections), 2)
        n_source = n_l3_projections[-1]['plan_handoff']['edit_boundary']['source_context']
        for projection in l3_projections:
            self.assertEqual(projection['plan_handoff']['schema'], HANDOFF_SCHEMA)
            self.assertTrue(projection['bcs']['ensures'])
            self.assertEqual(projection['source_context'],
                             ndt.base._source_context(task['source']))
            self.assertEqual(projection['source_context'], n_source)
            self.assertIn(projection['source_context'], projection['task'])
            self.assertNotIn('return x + 1', projection['source_context'])

    def test_lw_gap_slots_and_three_coverage_scopes(self):
        bcs = {'terms': {'c1': 'must keep input read only',
                         'c2': 'must avoid network calls'},
               'inputs': {'x': {'builtin': 'int'}},
               'ensures': ['c1'], 'effects': ['c2']}
        projection = {'node_id': 'n', 'bcs': bcs, 'symbol_scope': {},
                      'candidates': {}}
        evidence = gaps.gather_runtime_evidence(role_id='L2', projection=projection)
        self.assertEqual(evidence['missing_projection_parts'], [])
        self.assertTrue(gaps.gather_runtime_evidence(
            role_id='L2', projection=projection,
            task_meta={'specified': True})['task_specified'])
        l3 = dict(projection, task='visible task', path='p.py',
                  region={'start_line': 1, 'end_line': 2}, base_hash='a' * 64)
        source_gap = gaps.gather_runtime_evidence(role_id='L3', projection=l3)
        self.assertEqual(source_gap['missing_projection_parts'], ['source_context'])
        self.assertEqual(gaps.decide_gap(source_gap, {
            'description': 'missing original source anchor'})['reason'], 'missingProjection')
        self.assertEqual(gaps.decide_gap(source_gap, {
            'description': 'missing task field'})['reason'], 'unconfirmedModelClaim')
        plan = {'kind': lw.PLAN_KIND,
                'steps': [{'in': ['x'], 'do': 'return x', 'out': 'result',
                           'checks': ['c1']}], 'return': 'result'}
        task = {'hidden_obligations': [
            {'id': 'read', 'match_terms': ['read only']},
            {'id': 'network', 'match_terms': ['network calls']}]}
        score = ndt.score_plan_semantics(task, plan, bcs=bcs)
        self.assertEqual(score['coverage_scopes']['behavior'], [])
        self.assertEqual(score['coverage_scopes']['behavior_and_referenced'], ['read'])
        self.assertEqual(score['coverage_scopes']['all_inherited'], ['read', 'network'])

    def test_diagnostic_effect_reference_is_not_effect_authorization(self):
        bcs = copy.deepcopy(_bcs())
        bcs['terms']['c2'] = 'do not access network'
        bcs['effects'].append('c2')
        projection = _projection(bcs=bcs)
        plan = {'kind': lw.PLAN_KIND,
                'steps': [{'in': ['x'], 'do': 'return x', 'out': 'result',
                           'checks': ['c1']}], 'return': 'result'}
        with self.assertRaises(lw.LightweightError) as strict:
            lw.expand_plan(plan, projection)
        self.assertEqual(strict.exception.code, 'LIGHTWEIGHT_UNCOVERED_EFFECT')
        with lw.diagnostic_clause_coverage():
            lw.expand_plan(plan, projection)
            bad = copy.deepcopy(plan)
            bad['steps'][0]['do'] = 'requests.post("https://example.test", data=x)'
            with self.assertRaises(lw.LightweightError) as unauthorized:
                lw.expand_plan(bad, projection)
        self.assertEqual(unauthorized.exception.code, 'LIGHTWEIGHT_UNAUTHORIZED_EFFECT')

    def test_conversion_compares_referenced_terms_only(self):
        bcs = {'terms': {'c1': 'return the result',
                         'c2': 'must never make network calls'}}
        plan = {'kind': lw.PLAN_KIND,
                'steps': [{'in': ['x'], 'do': 'return x', 'out': 'result',
                           'checks': ['c1']}], 'return': 'result'}
        compared = ndt._referenced_plan(dict(plan, bcs=bcs), bcs)
        self.assertNotIn('must never make network calls', ndt._collect_plan_text(compared))
        self.assertIn('return the result', ndt._collect_plan_text(compared))

    def _run(self, tasks, *, handler_options=None, evidence_index=None,
             allow_paid_repair=False, invalid_d_nodes=()):
        base, state = _make_handler(handler_options)
        requests = []
        invalid_d_nodes = set(invalid_d_nodes)
        l2_gap_nodes = set((handler_options or {}).get('l2_gap_nodes') or [])

        def handler(request):
            body = json.loads(request.content)
            system = body['messages'][0]['content']
            visible = json.loads(body['messages'][1]['content'])
            role_obj = visible.get('role')
            role = role_obj['id'] if isinstance(role_obj, dict) else role_obj
            projection = visible.get('projection') or {}
            schema = _schema_from_wire(body, visible)
            requests.append(dict(
                role=role, projection=projection, system=system,
                visible=visible, schema=schema, model=body.get('model'),
                call_kind=visible.get('call_kind'),
            ))
            kinds = set(_schema_kinds(schema))
            if role == 'L2' and lw.PLAN_KIND in kinds:
                node_id = projection.get('node_id')
                is_d = system.startswith(ndt.d_l2_prompt(view=LW))
                if (is_d and node_id in invalid_d_nodes
                        and visible.get('call_kind') != 'repair'):
                    content = {
                        'kind': 'l2_behavior_plan',
                        'schema_version': 'l2_behavior_plan_v1',
                        'target': node_id,
                        'steps': [{'id': 's1', 'kind': 'implementation_obligation',
                                   'inputs': [], 'output': 'result'}],
                        'return': 'result',
                    }
                elif node_id in l2_gap_nodes:
                    content = {
                        'kind': 'l2_need_context', 'target': node_id,
                        'status': 'NEED_CONTEXT',
                        'gap': {'category': 'INFORMATION',
                                'description': '缺少外部排除表',
                                'missing': ['frozen exclusion table content'],
                                'needed_from': 'external'},
                    }
                else:
                    content = _lw_plan(projection)
            elif role == 'L3' and 'plan' in projection:
                content = _l3_edit(projection)
            else:
                return base(request)
            return httpx.Response(200, json={
                'choices': [{'message': {'content': canonical(content)}}],
                'usage': {'prompt_tokens': 100, 'completion_tokens': 50,
                          'total_tokens': 150}})

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            summary = ndt.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=root, tasks_override=tasks,
                view=LW, routing_mode='evidence',
                retrieval_policy='core_v1', run_id='lw-entry-test',
                task_version='fixture-v1',
                allow_paid_repair=allow_paid_repair,
                allow_synthetic_repair=bool(allow_paid_repair),
                min_interval_seconds=0, sleep=lambda _: None,
                max_transport_retries=0, review_enabled=False,
                evidence_index=evidence_index)
            stores = {arm: Store(root / arm).records('raw') for arm in ('N', 'D', 'T')}
            shared = Store(root / 'shared-L1').records('raw')
            return summary, requests, stores, state, shared

    def test_d_t_deliver_compact_wire_l3_edit_and_f_lineage(self):
        task = _tiny_task('probe-a')
        summary, requests, stores, state, shared = self._run([task])
        by_group = {row['group']: row for row in summary['task_results']}
        self.assertEqual(summary['status'], 'COMPLETED',
                         (summary.get('stop_reason'), summary.get('probe_gate'),
                          [(row['group'], row['state'], row.get('detail'))
                           for row in summary['task_results']]))
        self.assertEqual([by_group[group]['state'] for group in ('N', 'D', 'T')],
                         ['COMPLETED'] * 3)
        self.assertIs(summary['training_eligible'], False)
        self.assertEqual(summary['view'], LW)
        self.assertEqual(summary['routing_mode'], 'evidence')
        self.assertEqual(summary['retrieval_policy'], 'core_v1')
        self.assertEqual(summary['task_version'], 'fixture-v1')
        self.assertEqual(summary['run_ids'],
                         {group: 'lw-entry-test-' + group for group in ('N', 'D', 'T')})
        self.assertEqual(summary['shared_l1_run_id'], 'lw-entry-test-shared-L1')
        self.assertFalse(summary['repair_policy']['optional_diagnostic_repair'])
        self.assertEqual(summary['models']['repair'], 'DISABLED')
        self.assertFalse(summary['data_pairing']['tiered_training_eligibility']
                         ['formal_export_allowed'])
        self.assertTrue(summary['data_pairing']['tiered_training_eligibility']
                        ['all_training_eligible_false'])

        expected_l2_schema = ndt._ndt_l2_schema({'node_id': 'probe-a'}, view=LW)
        self.assertEqual(_schema_kinds(expected_l2_schema),
                         ['l2_behavior_plan_v2', 'l2_need_context'])
        d_l2 = [row for row in requests if row['role'] == 'L2' and
                row['system'].startswith(ndt.d_l2_prompt(view=LW))]
        t_l2 = [row for row in requests if row['role'] == 'L2' and
                row['system'].startswith(ndt.t_conversion_prompt(view=LW))]
        l3_compact = [row for row in requests if row['role'] == 'L3' and
                      row['projection'].get('plan', {}).get('kind') == lw.PLAN_KIND]
        self.assertEqual(len(d_l2), 1)
        self.assertEqual(len(t_l2), 1)
        self.assertEqual(len(l3_compact), 2)
        for row in d_l2 + t_l2:
            self.assertEqual(row['schema'], expected_l2_schema)
            self.assertEqual(set(row['projection']),
                             {'node_id', 'bcs', 'symbol_scope', 'candidates'})
            self.assertEqual(row['visible']['version'], layered.LAYERED_VERSION)
            self.assertEqual(row['visible']['call_kind'], 'initial')
            self.assertEqual(row['model'], TEST_ENV['UNIVERSITY_MODEL'])
            self.assertNotIn('l2_behavior_plan_v1', row['system'])
            self.assertNotRegex(row['system'], r'"const":\s*"l2_behavior_plan"')
        self.assertTrue(d_l2[0]['system'].startswith(ndt.d_l2_prompt(view=LW)))
        self.assertTrue(t_l2[0]['system'].startswith(
            ndt.t_conversion_prompt(view=LW) + '\n\n[N 组自然语言计划]\n'))
        for row in l3_compact:
            self.assertEqual(row['projection']['plan_handoff']['schema'], HANDOFF_SCHEMA)
            self.assertTrue(row['system'].startswith(ndt.l3_ndt_prompt(view=LW)))
            kinds = _schema_kinds(row['schema'])
            self.assertIn('l3_local_edit', kinds)
            self.assertIn('l3_need_context', kinds)
            self.assertIn('plan_fidelity', canonical(row['schema']))
            self.assertEqual(row['visible']['version'], layered.LAYERED_VERSION)

        pre = ndt.precompute_budget([task], view=LW, retrieval_policy='core_v1')
        self.assertEqual(pre['per_task']['probe-a']['d_l2']['call_type'], 'd_bir_plan')
        self.assertEqual(pre['per_task']['probe-a']['t_conversion']['layer'], 'L2')

        wire_by_arm = {'D': [], 'T': []}
        active_arm = None
        for row in requests:
            if row['role'] == 'L2' and row['system'].startswith(ndt.d_l2_prompt(view=LW)):
                active_arm = 'D'
            elif row['role'] == 'L2' and row['system'].startswith(
                    ndt.t_conversion_prompt(view=LW)):
                active_arm = 'T'
            if active_arm and (
                    (row['role'] == 'L2' and lw.PLAN_KIND in _schema_kinds(row['schema']))
                    or (row['role'] == 'L3' and
                        row['projection'].get('plan', {}).get('kind') == lw.PLAN_KIND)):
                wire_by_arm[active_arm].append(row)
        frozen_meta = summary['frozen_projections']['probe-a']
        self.assertEqual(frozen_meta['view'], LW)
        self.assertEqual(frozen_meta['retrieval_policy'], 'core_v1')
        self.assertEqual(summary['paired'][0]['frozen_projection_digest'],
                         frozen_meta['projection_digest'])
        self.assertEqual(summary['paired'][0]['model_projection_digest'],
                         frozen_meta['model_projection_digest'])
        self.assertNotEqual(frozen_meta['projection_digest'],
                            frozen_meta['model_projection_digest'])
        for group in ('D', 'T'):
            task_result = next(row for row in summary['task_results']
                               if row['task_id'] == 'probe-a' and row['group'] == group)
            self.assertEqual(task_result['l2']['kind'], lw.PLAN_KIND)
            self.assertEqual(task_result['l2']['frozen_projection_digest'],
                             frozen_meta['model_projection_digest'])
            self.assertEqual(task_result['l2']['projection']['retrieval_policy'], 'core_v1')
            raw = stores[group]
            self.assertTrue(any(row.get('kind') == ndt.HANDOFF_RECORD_KIND
                                and row.get('handoff_schema') == HANDOFF_SCHEMA
                                and row.get('l2_plan_kind') == lw.PLAN_KIND
                                and row.get('l2_plan_digest')
                                for row in raw))
            views = [row for row in raw if row.get('kind') == VIEW_RECORD_KIND]
            self.assertGreaterEqual(len(views), 4)
            view_ids = {row['record_id'] for row in views}
            self.assertTrue(any(row.get('parent') in view_ids for row in views))
            for view in views:
                for field in VIEW_REQUIRED_FIELDS:
                    self.assertIn(field, view)
                self.assertEqual(view['arm'], group)
                self.assertTrue(view['run'].startswith(summary['run_ids'][group]))
                self.assertEqual(view['versions']['mode'], LW)
                self.assertEqual(view['versions']['task_version'], 'fixture-v1')
                self.assertIs(view['training_eligible'], False)
                self.assertEqual(view['view_digest'], view_record_digest(view))
            manifest = build_view_source_index(views)
            for view in views:
                self.assertIn('arm_not_admitted:' + group, admit_view(view, manifest))
            self.assertTrue(all(row.get('training_eligible') is not True for row in raw))
            self.assertFalse(any(row.get('kind') == 'training-export' for row in raw))

            reservations = sorted(
                (row for row in raw
                 if row.get('kind') == ndt.TOKEN_RESERVATION_KIND
                 and row.get('event') == 'reserve'),
                key=lambda row: row['seq'])
            arm_requests = wire_by_arm[group]
            self.assertEqual(len(reservations), len(arm_requests))
            for reservation, request_row in zip(reservations, arm_requests):
                self.assertEqual(
                    reservation['prompt_estimate'],
                    ndt.conservative_token_estimate(
                        request_row['system'] + '\n' + canonical(request_row['visible'])))
                self.assertEqual(
                    reservation['reserved_tokens'],
                    reservation['prompt_estimate'] + reservation['completion_max']
                    + ndt.TOKEN_OVERHEAD)
        self.assertTrue(all(row.get('training_eligible') is not True for row in shared))
        self.assertFalse(any(row.get('kind') == 'training-export' for row in shared))

    def test_evidence_compensation_and_real_missing_fact_stop(self):
        evidence = {'required_slots': {'rows': {
            'owner': 'L1', 'critical': True, 'source': 'task', 'snapshot': 'ndt-snap'}},
            'slots': {'rows': {'present': True, 'projected': True}},
            'evidence_refs': ['ev-ndt-rows']}
        summary, requests, _, _, _ = self._run(
            [_tiny_task('probe-a')], handler_options={'example_gap_nodes': ['probe-a']},
            evidence_index={'probe-a': evidence})
        self.assertEqual(summary['status'], 'COMPLETED',
                         [(row['group'], row['state'], row.get('detail'))
                          for row in summary['task_results']])
        self.assertEqual(sum(row['role'] == 'L1' for row in requests), 2)
        missing, missing_requests, _, _, _ = self._run(
            [_tiny_task('missing-a', missing=True)],
            handler_options={'l2_gap_nodes': ['missing-a']})
        self.assertTrue(all(row['state'].startswith(('MISSING_FACT', 'T_INHERITS'))
                            for row in missing['task_results']))
        self.assertFalse(any(row['role'] == 'L3' for row in missing_requests))

    def test_l1_missing_fact_does_not_stop_next_task(self):
        first = _tiny_task('missing-first', missing=True)
        second = _tiny_task('normal-second')
        summary, requests, stores, _, shared = self._run(
            [first, second], handler_options={'l1_gap_nodes': [first['id']]})
        results = {(row['task_id'], row['group']): row
                   for row in summary['task_results']}
        for group in ('N', 'D', 'T'):
            missing = results[(first['id'], group)]
            self.assertEqual(missing['state'], 'MISSING_FACT_REQUESTED_L1')
            self.assertTrue(missing['correct_handling'])
            self.assertTrue(missing['gap_decisions'])
            self.assertIs(missing['training_eligible'], False)
            self.assertEqual(results[(second['id'], group)]['state'], 'COMPLETED')
            self.assertIs(results[(second['id'], group)]['training_eligible'], False)
        self.assertIsNone(summary['stop_reason'])
        self.assertTrue(summary['probe_gate']['passed'])
        self.assertIsNone(summary['frozen_projections'][first['id']]['model_projection_digest'])
        self.assertIsNotNone(summary['frozen_projections'][second['id']]['model_projection_digest'])
        self.assertFalse(any(row['role'] != 'L1' and
                             row['projection'].get('node_id') == first['id']
                             for row in requests))
        self.assertTrue(any(row['role'] == 'L3' and
                            row['projection'].get('node_id') == second['id']
                            for row in requests))
        resolution = [row for row in shared
                      if row.get('kind') == 'layered-l1-resolution'
                      and row.get('node_id') == first['id']]
        self.assertTrue(resolution)
        self.assertIsNone(resolution[-1]['accepted_content_ref'])
        frozen = [row for row in shared
                  if row.get('kind') == ndt.FROZEN_PROJECTION_KIND
                  and row.get('task_id') == first['id']]
        self.assertEqual(len(frozen), 1)
        self.assertEqual(frozen[0]['retrieval_policy'], 'core_v1')
        self.assertIs(frozen[0]['training_eligible'], False)
        for rows in stores.values():
            self.assertFalse(any(row.get('kind') == 'training-export' for row in rows))

    def test_lightweight_preflight_zero_http_and_explicit_three_variables(self):
        def forbidden(request):
            raise AssertionError('preflight must not send HTTP requests')
        task = _tiny_task('probe-a')
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'evidence'
            summary = ndt.run_experiment(
                environ={}, transport=httpx.MockTransport(forbidden),
                store_root=root, tasks_override=[task],
                view=LW, routing_mode='evidence', retrieval_policy='core_v1',
                task_version='fixture-v1', preflight_only=True,
                allow_paid_repair=False, min_interval_seconds=0,
                sleep=lambda _: None)
            self.assertEqual(summary['status'], 'PREFLIGHT')
            self.assertIs(summary['training_eligible'], False)
            run_id = summary['shared_l1_run_id'].removesuffix('-shared-L1')
            self.assertTrue(run_id.startswith('l2-ndt-lw-'))
            self.assertNotEqual(run_id, 'df-l2-ndt-20261222')
            self.assertEqual(summary['shared_l1_run_id'], run_id + '-shared-L1')
            self.assertEqual(summary['run_ids'],
                             {group: run_id + '-' + group for group in ('N', 'D', 'T')})
            self.assertEqual(summary['view'], LW)
            self.assertEqual(summary['routing_mode'], 'evidence')
            self.assertEqual(summary['retrieval_policy'], 'core_v1')
            self.assertEqual(summary['task_version'], 'fixture-v1')
            self.assertEqual(summary['models']['repair'], 'DISABLED')
            self.assertFalse(summary['repair_policy']['optional_diagnostic_repair'])
            self.assertEqual(summary['report_path'], str(root / 'preflight_report.md'))
            self.assertTrue((root / 'preflight_report.md').is_file())
            self.assertTrue((root / 'preflight_budget.json').is_file())
            report = (root / 'preflight_report.md').read_text(encoding='utf-8')
            for needle in ('零真实 API 调用', LW, 'evidence', 'core_v1',
                           '付费修复：`DISABLED`', 'training_eligible：`false`',
                           run_id):
                self.assertIn(needle, report)
            self.assertNotIn('sk-', report)
            self.assertNotIn('test-university-key', canonical(summary))

            alt = ndt.run_experiment(
                environ={}, transport=httpx.MockTransport(forbidden),
                store_root=Path(tmp) / 'legacy-controls', tasks_override=[task],
                view=LW, routing_mode='legacy', retrieval_policy='legacy',
                task_version='fixture-v1', preflight_only=True,
                allow_paid_repair=False, min_interval_seconds=0,
                sleep=lambda _: None)
            self.assertEqual(alt['view'], LW)
            self.assertEqual(alt['routing_mode'], 'legacy')
            self.assertEqual(alt['retrieval_policy'], 'legacy')
            self.assertNotIn('routing_policy', alt)

            with self.assertRaises(ValueError):
                ndt.run_experiment(
                    environ={}, transport=httpx.MockTransport(forbidden),
                    store_root=Path(tmp) / 'missing-version', tasks_override=[task],
                    view=LW, preflight_only=True, allow_paid_repair=False,
                    min_interval_seconds=0, sleep=lambda _: None)

            legacy = ndt.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(forbidden),
                store_root=Path(tmp) / 'legacy-defaults', tasks_override=[task],
                preflight_only=True)
            self.assertEqual(legacy['view'], 'legacy')
            self.assertEqual(legacy['routing_mode'], 'legacy')
            self.assertEqual(legacy['retrieval_policy'], ndt.RETRIEVAL_POLICY)
            self.assertEqual(legacy['run_ids'], ndt.GROUP_RUN_IDS)
            self.assertEqual(legacy['shared_l1_run_id'], ndt.SHARED_L1_RUN_ID)
            self.assertEqual(legacy['models']['repair'], TEST_ENV['DEEPSEEK_MODEL'])
            self.assertTrue(legacy['repair_policy']['optional_diagnostic_repair'])

    def test_cli_preflight_defaults_lw_report_inside_isolated_store(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'cli-run'
            out = io.StringIO()
            with redirect_stdout(out):
                rc = ndt.main([
                    '--preflight', '--view', LW, '--routing-mode', 'evidence',
                    '--retrieval-policy', 'core_v1', '--run-id', 'cli-lw-run',
                    '--task-version', 'cli-fixture', '--disable-paid-repair',
                    '--store-root', str(root),
                ])
            self.assertEqual(rc, 0)
            result = json.loads(out.getvalue())
            self.assertEqual(result['status'], 'PREFLIGHT')
            self.assertIs(result['training_eligible'], False)
            self.assertTrue((root / 'preflight_budget.json').is_file())
            report = (root / 'preflight_report.md').read_text(encoding='utf-8')
            self.assertIn('cli-lw-run', report)
            self.assertIn('付费修复：`DISABLED`', report)
            self.assertIn(LW, report)

    def test_lw_repair_uses_compact_prompt_schema_and_paid_override(self):
        task = _tiny_task('repair-a')
        summary, requests, stores, _, _ = self._run(
            [task], allow_paid_repair=True, invalid_d_nodes=['repair-a'])
        by_group = {row['group']: row for row in summary['task_results']}
        self.assertEqual(summary['status'], 'COMPLETED',
                         (summary.get('stop_reason'), summary.get('probe_gate'),
                          [(row['group'], row['state'], row.get('detail'))
                           for row in summary['task_results']]))
        drow = by_group['D']
        self.assertEqual(drow['state'], 'COMPLETED')
        self.assertFalse(drow['first_pass']['first_pass_clean'])
        self.assertTrue(drow['diagnostic_repair']['triggered'])
        self.assertTrue(drow['post_repair']['business_pass'])
        self.assertEqual(summary['models']['repair'], TEST_ENV['DEEPSEEK_MODEL'])
        d_wire = []
        active_arm = None
        for row in requests:
            if row['role'] == 'L2' and row['system'].startswith(ndt.d_l2_prompt(view=LW)):
                active_arm = 'D'
            elif row['role'] == 'L2' and row['system'].startswith(
                    ndt.t_conversion_prompt(view=LW)):
                active_arm = 'T'
            if active_arm == 'D' and (
                    (row['role'] == 'L2' and lw.PLAN_KIND in _schema_kinds(row['schema']))
                    or (row['role'] == 'L3' and
                        row['projection'].get('plan', {}).get('kind') == lw.PLAN_KIND)):
                d_wire.append(row)
        self.assertEqual([row['call_kind'] for row in d_wire],
                         ['initial', 'repair', 'initial'])
        repairs = [row for row in d_wire if row['call_kind'] == 'repair']
        self.assertEqual(len(repairs), 1)
        expected_schema = ndt._ndt_l2_schema({'node_id': 'repair-a'}, view=LW)
        repair = repairs[0]
        self.assertEqual(repair['role'], 'L2')
        self.assertEqual(repair['model'], TEST_ENV['DEEPSEEK_MODEL'])
        self.assertEqual(repair['schema'], expected_schema)
        self.assertEqual(set(repair['projection']),
                         {'node_id', 'bcs', 'symbol_scope', 'candidates'})
        self.assertTrue(repair['system'].startswith(ndt.d_l2_prompt(view=LW)))
        self.assertIn('这是一次单次修复', repair['system'])
        self.assertNotIn('l2_behavior_plan_v1', repair['system'])
        self.assertNotRegex(repair['system'], r'"const":\s*"l2_behavior_plan"')
        reservations = sorted(
            (row for row in stores['D']
             if row.get('kind') == ndt.TOKEN_RESERVATION_KIND
             and row.get('event') == 'reserve'),
            key=lambda row: row['seq'])
        self.assertEqual(len(reservations), len(d_wire))
        for reservation, request_row in zip(reservations, d_wire):
            self.assertEqual(
                reservation['prompt_estimate'],
                ndt.conservative_token_estimate(
                    request_row['system'] + '\n' + canonical(request_row['visible'])))

    def test_compact_l2_validator_matches_sent_closed_branches(self):
        task = _tiny_task('probe-a')
        projection = ndt._build_frozen_l2_projection(
            task, l1_content=ndt._placeholder_l1_content(task), view=LW)
        validate = ndt._ndt_l2_validator(projection, view=LW)
        plan = _lw_plan(projection)
        self.assertEqual(validate(plan), plan)
        gap = {'kind': 'l2_need_context', 'target': 'probe-a',
               'status': 'NEED_CONTEXT',
               'gap': {'category': 'INFORMATION', 'description': '缺少事实',
                       'missing': ['frozen exclusion table'],
                       'needed_from': 'external'}}
        self.assertEqual(validate(gap), gap)
        legacy = {'kind': 'l2_behavior_plan',
                  'schema_version': 'l2_behavior_plan_v1',
                  'target': 'probe-a', 'goal_ref': 'L1:goal',
                  'contract_ref': 'L1:contract', 'steps': [],
                  'return': 'result', 'proposals': []}
        with self.assertRaises(Exception):
            validate(legacy)
        bir = {'kind': 'bir_body', 'candidate_id': 'c1', 'target': 'probe-a',
               'function': 'tiny_inc',
               'body': [{'op': 'return', 'value': {'const': 1}}]}
        # The layered view still allows the strict BIR branch; the experiment's
        # narrow D/T validator must reject it because the wire schema does not
        # offer that branch.
        self.assertEqual(layered.validate_role_output(
            'L2', bir, projection=projection, view=LW), bir)
        with self.assertRaises(Exception):
            validate(bir)


if __name__ == '__main__':
    unittest.main()
