"""Offline acceptance tests for df-l2-attribution-retrieval.

No network or model client is created.  P0-1 retrieval is verified with the
real BM25 catalog and deterministic mock/offline contracts; the attribution
extractor is verified on a tiny synthetic Store, never on cloud calls.
"""
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from behavior_proto.primitive import CATALOG

from data_factory import l2_ablation as ablation
from data_factory import layered_contrast as contrast
from data_factory import layered_contrast_expand as expand
from data_factory import layered_harness as layered
from data_factory.adapters.execution_v012 import PureExecution
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.l2_attribution import (
    classify_l2_gap,
    extract_l2_attribution,
    write_l2_attribution,
)
from data_factory.retrieval_v012 import PrimitiveCandidateProjector
from data_factory.retriever import BM25Retriever, expand_query, tokenize

INT = {'builtin': 'int'}
STR = {'builtin': 'str'}
LIST_INT = {'list': INT}


def contract(inputs, output, allowed):
    return dict(inputs=list(inputs), output=output, exact_domain=True,
                allowed_primitives=list(allowed), satisfied_requires=['exact_input_domain'])


class StubExecutor:
    """Small deterministic executor for empty/custom catalog edge cases."""

    name = 'stub-retrieval-executor'

    def __init__(self, catalog, providers=None, contracts=None, checks=None):
        self.catalog = copy.deepcopy(catalog)
        self.providers = copy.deepcopy(providers or {})
        self.contracts = copy.deepcopy(contracts or {})
        self.checks = copy.deepcopy(checks or {})
        self.snapshot = {'fixture': True}

    def bind(self, node, identifier):
        check = self.checks.get((node, identifier)) or self.checks.get(identifier)
        if check:
            return copy.deepcopy(check)
        if node not in self.contracts:
            return dict(status='UNKNOWN', reason='operator input contract/exact domain is unavailable')
        if identifier not in self.contracts[node].get('allowed_primitives', []):
            return dict(status='UNKNOWN', reason='semantic compatibility has no operator evidence')
        return dict(status='PASS', reason='stub contract allows candidate')


def _search_executor():
    return PureExecution(None, {
        'root': contract([LIST_INT], INT, ['list.int_sum']),
        'sum': contract([LIST_INT], INT, ['list.int_sum']),
        'clamp': contract([INT], INT, ['int.clamp_nonnegative']),
        'conflict': contract([INT], STR, ['int.clamp_nonnegative']),
    }, {})


class ChineseRetrievalTests(unittest.TestCase):
    def test_cjk_tokenization_and_chinese_keyword_retrieval(self):
        tokens = tokenize('计算 list_int 列表求和')
        self.assertIn('list', tokens)
        self.assertIn('求和', tokens)
        self.assertIn('计算', tokens)

        rows = BM25Retriever().retrieve('整数列表求和并钳制非负', limit=5)
        self.assertEqual({row['id'] for row in rows[:2]},
                         {'list.int_sum', 'int.clamp_nonnegative'})

        # Direct CJK matching works even with expansion disabled.
        catalog = {'demo.求和': {
            'id': 'demo.求和', 'revision': 1, 'description': '对整数列表求和',
            'tags': ['计算'], 'inputs': [], 'output': {}, 'errors': [],
            'effects': [], 'contracts': {}, 'obligations': [],
        }}
        direct = BM25Retriever(catalog, query_expansions={}).retrieve('整数求和')
        self.assertEqual([row['id'] for row in direct], ['demo.求和'])

    def test_query_expansion_preserves_original_and_records_applied_terms(self):
        expanded, applied = expand_query('求和并钳制非负')
        self.assertTrue(expanded.startswith('求和并钳制非负'))
        for term in ('sum', 'clamp', 'nonnegative'):
            self.assertIn(term, expanded)
        self.assertEqual({row['phrase'] for row in applied}, {'求和', '钳制', '非负'})

        original, none = BM25Retriever(query_expansions={}).expand('求和')
        self.assertEqual(original, '求和')
        self.assertEqual(none, [])


class PrimitiveProjectionTests(unittest.TestCase):
    def test_core_policy_counts_permissions_and_language_state_identity(self):
        projector = PrimitiveCandidateProjector(_search_executor(), top_k=5)
        result = projector.project(task_node='root', policy='core_v1',
                                   task={'description': 'sum integer list'},
                                   language='python-3.12', catalog_version='catalog-v1')
        evidence = result['evidence']
        self.assertGreater(evidence['ranking']['raw_count'], 0)
        self.assertLessEqual(evidence['injection']['returned_count'], 5)
        self.assertEqual(evidence['injection']['plan_ref_count'],
                         len(result['formal_candidates']))
        for row in result['formal_candidates']:
            self.assertTrue(row['permission']['plan_reference_allowed'])
            self.assertFalse(row['binding_authorized'])
            self.assertFalse(row['executable'])
        for row in result['reference_candidates']:
            self.assertFalse(row['permission']['plan_reference_allowed'])
        drift = projector.project(task_node='root', policy='core_v1',
                                  task={'description': 'sum integer list'},
                                  language='python-3.12', expected_language='rust-1')
        self.assertTrue(drift['evidence']['injection']['abstained'])
        self.assertIn('LANGUAGE_DRIFT', drift['evidence']['ranking']['filtered_reasons'])

        other_language = projector.project(task_node='root', policy='core_v1',
                                           task={'description': 'sum integer list'},
                                           language='rust-1', catalog_version='catalog-v1')
        self.assertNotEqual(result['formal_candidates'][0]['cache_identity'],
                            other_language['formal_candidates'][0]['cache_identity'])

    def test_core_policy_empty_zero_overlap_reference_only_and_generic(self):
        empty = PrimitiveCandidateProjector(StubExecutor({})).project(
            policy='core_v1', task='sum')
        self.assertEqual(empty['evidence']['injection']['abstain_reason_code'], 'EMPTY_CATALOG')
        zero = PrimitiveCandidateProjector(_search_executor()).project(
            policy='core_v1', task='zzzznonexistenttoken')
        self.assertEqual(zero['evidence']['ranking']['raw_count'], 0)
        self.assertEqual(zero['evidence']['injection']['abstain_reason_code'], 'NO_LEXICAL_MATCH')
        generic = PrimitiveCandidateProjector(_search_executor()).project(
            policy='core_v1', task='implement function')
        self.assertEqual(generic['evidence']['ranking']['raw_count'], 0)
        reference = PrimitiveCandidateProjector(PureExecution(None, {}, {})).project(
            policy='core_v1', task='sum integer list')
        self.assertFalse(reference['evidence']['injection']['abstained'])
        self.assertGreater(reference['evidence']['injection']['reference_count'], 0)
        self.assertEqual(reference['evidence']['injection']['plan_ref_count'], 0)

    def test_s6_state_difference_changes_cache_identity(self):
        base = copy.deepcopy(CATALOG['list.int_sum'])
        first = copy.deepcopy(base)
        second = copy.deepcopy(base)
        first['state'] = {'mode': 'ordered'}
        second['state'] = {'mode': 'unordered'}
        contracts = {'root': contract([LIST_INT], INT, ['list.int_sum'])}
        provider = {'list.int_sum': {'id': 'test-provider', 'python': '3.12'}}
        rows = []
        for item in (first, second):
            executor = StubExecutor({'list.int_sum': item}, providers=provider,
                                    contracts=contracts)
            result = PrimitiveCandidateProjector(executor).project(
                task_node='root', policy='core_v1', task='sum', language='python-3.12')
            rows.append(result['formal_candidates'][0])
        self.assertNotEqual(rows[0]['cache_identity'], rows[1]['cache_identity'])

    def _project(self, executor=None, *, top_k=10, max_chars=32000, **kwargs):
        projector = PrimitiveCandidateProjector(
            executor or _search_executor(), top_k=top_k, max_chars=max_chars)
        return projector.project(
            task_node='root',
            query='整数列表求和并钳制非负计数',
            sub_behaviors=[
                dict(id='sum', node='sum', description='对整数列表求和'),
                dict(id='clamp', node='clamp', description='把负数钳制为零'),
                dict(id='conflict', node='conflict', description='输出字符串'),
            ],
            **kwargs,
        )

    def test_whole_task_and_sub_behavior_compatibility_and_evidence(self):
        projection = self._project()
        evidence = projection['evidence']
        self.assertEqual(projection['schema'], 'primitive_projection_v1')
        self.assertEqual(evidence['schema'], 'primitive_projection_evidence_v1')
        self.assertIs(evidence['binding_authorized'], False)
        self.assertIs(evidence['execution_eligible'], False)
        self.assertIs(evidence['training_eligible'], False)
        self.assertIs(evidence['score_is_evidence'], False)
        self.assertEqual(evidence['top_n'], 10)
        self.assertTrue(evidence['catalog']['digest'])
        self.assertTrue(evidence['providers']['digest'])
        self.assertTrue(evidence['executor']['snapshot_digest'])
        self.assertEqual({row['phrase'] for row in evidence['query']['expansions']},
                         {'字符串', '列表', '求和', '钳制', '非负', '计数'})
        self.assertTrue(evidence['ranking']['ranked_ids'])
        self.assertTrue(evidence['injection']['injected_ids'])
        self.assertEqual(evidence['injection']['formal_ids'],
                         [row['id'] for row in projection['formal_candidates']])

        formal = {row['id']: row for row in projection['formal_candidates']}
        reference = {row['id']: row for row in projection['reference_candidates']}
        self.assertIn('list.int_sum', formal)
        self.assertEqual(formal['list.int_sum']['compatibility']['whole_task']['status'], 'PASS')
        self.assertEqual(formal['list.int_sum']['compatibility']['scope'], 'whole_task')

        # int.clamp_nonnegative cannot solve the whole task, but its explicit
        # sub-behavior contract PASSes and it remains a formal candidate.
        clamp = formal['int.clamp_nonnegative']
        self.assertEqual(clamp['compatibility']['whole_task']['status'], 'UNKNOWN')
        self.assertEqual(clamp['compatibility']['scope'], 'sub_behavior')
        sub = {row['behavior_id']: row for row in clamp['compatibility']['sub_behaviors']}
        self.assertEqual(sub['clamp']['status'], 'PASS')
        self.assertEqual(sub['conflict']['status'], 'FAIL')
        self.assertEqual(sub['conflict']['reason_code'], 'OUTPUT_CONTRACT_MISMATCH')
        self.assertIs(clamp['binding_authorized'], False)
        self.assertIs(clamp['executable'], False)
        self.assertIs(clamp['runtime_revalidation_required'], True)

        for field in ('id', 'revision', 'description', 'inputs', 'output', 'preconditions',
                      'postconditions', 'effects', 'environment', 'state', 'variant',
                      'compatibility', 'candidate_class', 'score', 'matched_terms', 'retriever', 'rank'):
            self.assertIn(field, clamp, field)

        unbindable = reference['list.int_count']
        self.assertEqual(unbindable['candidate_class'], 'reference_candidate')
        self.assertIs(unbindable['binding_authorized'], False)
        self.assertIs(unbindable['executable'], False)
        for row in list(formal.values()) + list(reference.values()):
            self.assertFalse(row['binding_authorized'])
            self.assertFalse(row['executable'])

    def test_empty_no_match_hard_incompatibility_and_unbindable_candidates(self):
        empty = StubExecutor(catalog={}, providers={}, contracts={})
        result = PrimitiveCandidateProjector(empty, top_k=3).project(
            task_node='root', query='求和')
        self.assertTrue(result['evidence']['injection']['abstained'])
        self.assertEqual(result['evidence']['injection']['abstain_reason_code'], 'EMPTY_CATALOG')
        self.assertEqual(result['formal_candidates'], [])
        self.assertEqual(result['reference_candidates'], [])

        no_match = PrimitiveCandidateProjector(_search_executor(), top_k=3).project(
            task_node='root', query='zzzz nonexistent capability')
        self.assertEqual(no_match['evidence']['injection']['abstain_reason_code'], 'NO_LEXICAL_MATCH')

        blocked_catalog = {'db.lookup': copy.deepcopy(CATALOG['db.lookup'])}
        blocked = StubExecutor(catalog=blocked_catalog, providers={}, contracts={})
        result = PrimitiveCandidateProjector(blocked, top_k=3).project(
            task_node='root', query='database lookup')
        self.assertTrue(result['evidence']['injection']['abstained'])
        self.assertEqual(result['evidence']['injection']['abstain_reason_code'], 'ALL_CANDIDATES_FILTERED')
        filtered = result['evidence']['ranking']['filtered']
        self.assertEqual(filtered[0]['id'], 'db.lookup')
        self.assertEqual(set(filtered[0]['reasons']),
                         {'NO_REGISTERED_PROVIDER', 'EFFECT_NOT_ALLOWED'})

        # No operator contract: candidates are observations only and cannot bind.
        unbound_executor = PureExecution(None, {}, {})
        unbound = PrimitiveCandidateProjector(unbound_executor, top_k=5).project(
            task_node='root', query='整数列表求和')
        self.assertEqual(unbound['formal_candidates'], [])
        self.assertTrue(unbound['reference_candidates'])
        for row in unbound['reference_candidates']:
            self.assertEqual(row['candidate_class'], 'reference_candidate')
            self.assertFalse(row['binding_authorized'])
            self.assertFalse(row['executable'])
            self.assertTrue(row['runtime_revalidation_required'])

    def test_version_drift_and_context_budget_are_recorded(self):
        drift = self._project(expected_revisions={'list.int_sum': 999})
        filtered = {row['id']: row for row in drift['evidence']['ranking']['filtered']}
        self.assertIn('list.int_sum', filtered)
        self.assertIn('REVISION_DRIFT', filtered['list.int_sum']['reasons'])
        injected = drift['evidence']['injection']['injected_ids']
        self.assertNotIn('list.int_sum', injected)

        catalog_drift = self._project(expected_catalog_digest='0' * 64)
        self.assertTrue(catalog_drift['evidence']['injection']['abstained'])
        self.assertEqual(catalog_drift['evidence']['injection']['abstain_reason_code'],
                         'CATALOG_SNAPSHOT_DRIFT')
        self.assertFalse(catalog_drift['evidence']['catalog']['snapshot_matches_expected'])
        self.assertEqual(catalog_drift['formal_candidates'], [])

        provider_drift = self._project(expected_provider_digest='0' * 64)
        self.assertEqual(provider_drift['evidence']['injection']['abstain_reason_code'],
                         'PROVIDER_SNAPSHOT_DRIFT')

        full = self._project(top_k=10, max_chars=32000)
        limited = self._project(top_k=10, max_chars=4000)
        self.assertLessEqual(len(canonical(limited).encode('utf-8')), 4000)
        self.assertLess(len(limited['evidence']['injection']['injected_ids']),
                        len(full['evidence']['injection']['injected_ids']))
        self.assertTrue(limited['evidence']['injection']['truncated'])
        self.assertEqual(limited['evidence']['injection']['truncation_reason'], 'context_budget')
        self.assertGreater(limited['evidence']['injection']['context_omitted_count'], 0)

        with self.assertRaises(ValueError):
            PrimitiveCandidateProjector(_search_executor(), top_k=0)
        with self.assertRaises(ValueError):
            PrimitiveCandidateProjector(_search_executor(), max_chars=512)


class LayeredRetrievalAndSymbolTests(unittest.TestCase):
    def test_l2_projection_validates_and_retrieval_does_not_expand_bind_enum(self):
        task = next(task for task in ablation.tasks() if task['id'] == 'ablation:canonical_csv_row')
        l1_content = {
            'kind': 'l1_formal_goal_contract', 'target': task['id'],
            'goal': {'statement': 'Build a canonical CSV row for a string list.',
                     'obligations': ['preserve strings and quote fields when needed']},
            'contract': {'inputs': [], 'output': {'builtin': 'str'},
                         'requires': [{'predicate': 'fields is a list'}],
                         'ensures': [{'predicate': 'result is canonical CSV'}], 'effects': []},
            'holes': [],
        }
        projection = ablation._l2_projection(task, l1_content=l1_content)
        layered.validate_role_projection('L2', projection)
        retrieved = projection['primitive_projection']
        self.assertTrue(retrieved['evidence']['injection']['injected_ids'])
        self.assertIn('l1:goal.statement',
                      [row['kind'] for row in retrieved['evidence']['query']['sources']])
        self.assertEqual(projection['primitives'], [])
        self.assertEqual(layered.validate_role_output(
            'L2', {
                'kind': 'l2_need_context', 'target': task['id'], 'status': 'NEED_CONTEXT',
                'gap': {'category': 'INFORMATION', 'description': 'still missing',
                        'missing': ['a capability'], 'needed_from': 'L1'},
            }, projection=projection)['kind'], 'l2_need_context')

        document = layered.role_output_schema('L2', projection=projection)
        bind = next(branch for branch in document['oneOf']
                    if branch['properties']['kind'].get('const') == 'l2_primitive_bind')
        self.assertEqual(bind['properties']['primitive']['enum'], [])
        plan = next(branch for branch in document['oneOf']
                    if branch['properties']['kind'].get('const') == 'l2_primitive_plan')
        step = plan['properties']['plan']['properties']['steps']['items']
        self.assertEqual(step['properties']['primitive']['enum'], [])

        # Strict BIR remains limited to declared external BCS symbols.
        symbols = projection['bcs']['symbols']
        ref_rows = [row for row in document['$defs']['expression']['oneOf']
                    if 'ref' in row.get('properties', {})]
        self.assertEqual(ref_rows[0]['properties']['ref']['enum'], symbols)
        self.assertNotIn('fn:build_canonical_csv_row/sym:result', symbols)

    def test_p0_5_removes_result_only_and_distinguishes_external_symbols(self):
        groups = [
            (ablation.tasks(), ablation._l2_projection),
            (contrast.contrast_tasks(), contrast._l2_projection),
            (expand.hard_tasks(), expand._l2_projection),
        ]
        for tasks, projector in groups:
            for task in tasks:
                with self.subTest(task=task['id']):
                    first = task['source'].splitlines()[0]
                    signature = first[first.index('(') + 1:first.rindex(')')]
                    expected = [f"fn:{task['function']}/sym:{name}"
                                for name in layered.signature_parameters(signature)]
                    self.assertEqual(task['symbols'], expected)
                    self.assertNotIn('local_symbol', task)
                    self.assertNotIn('fn:' + task['function'] + '/sym:result', task['symbols'])
                    projection = projector(task)
                    layered.validate_role_projection('L2', projection)
                    self.assertNotIn('只使用', projection['task'])
                    scope = projection['symbol_scope']
                    self.assertEqual([row['id'] for row in scope['external']], task['symbols'])
                    self.assertEqual(scope['local_policy'], {
                        'behavior_output_ids': 'l2_may_introduce',
                        'strict_bir': 'bcs_external_only',
                        'l3_implementation_locals': 'l3_owned',
                    })

    def test_strict_bir_still_enforces_bcs_symbols_and_scope_schema(self):
        symbols = ['fn:demo/sym:value']
        projection = dict(
            node_id='node-1', task='Return the provided value',
            bcs=dict(function='demo', symbols=symbols), primitives=[],
            symbol_scope=layered.external_symbol_scope(symbols, evidence='task_signature'),
        )
        layered.validate_role_projection('L2', projection)
        valid = {'kind': 'bir_body', 'candidate_id': 'c1', 'target': 'node-1',
                 'function': 'demo', 'body': [{'op': 'return', 'value': {'ref': 'fn:demo/sym:value'}}]}
        self.assertEqual(layered.validate_role_output('L2', valid, projection=projection), valid)
        local = copy.deepcopy(valid)
        local['body'] = [{'op': 'return', 'value': {'ref': 'local:scratch'}}]
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', local, projection=projection)


def _l1_message(target):
    return {
        'kind': 'l1_formal_goal_contract', 'target': target,
        'goal': {'statement': 'Implement the requested helper.',
                 'obligations': ['satisfy declared inputs and outputs']},
        'contract': {'inputs': [], 'output': {'builtin': 'int'},
                     'requires': [{'predicate': 'inputs are valid'}],
                     'ensures': [{'predicate': 'result is exact'}], 'effects': []},
        'holes': [],
    }


def _append_trajectory(store, identifier, *, node_id, role, projection, message=None,
                       status='ACCEPTED', transport='http', attempt=1, call_kind='original'):
    projection_ref = store.artifact(projection)
    row = dict(
        kind='layered-role-trajectory', node_id=node_id, role=role,
        layer_index={'L1': 1, 'L2': 2, 'L3': 3}.get(role, 0),
        attempt=attempt, call_kind=call_kind, status=status, transport=transport,
        adaptation=None, training_eligible=False,
        invocation_id=identifier + ':invocation',
        projection_ref=projection_ref, projection_digest=digest(projection),
        schema_digest=digest({'schema': role, 'node': node_id}),
    )
    if message is not None:
        row['message_ref'] = store.artifact(message)
    store.append('raw', 'layered-trajectory:' + identifier, row)
    return row


def _write_synthetic_attribution_store(root):
    sentinel = 'RAW_FREE_TEXT_SENTINEL_123'
    root = Path(root)
    a, b, c = Store(root / 'A'), Store(root / 'B'), Store(root / 'C')

    # Arm A: one accepted L3-only trajectory/call.
    node_a = 'ablation:arm_a_demo'
    proj_a = dict(node_id=node_a, task='Implement demo', constraints=['pure'],
                  path='src/demo.py', region={'start_line': 1, 'end_line': 3},
                  base_hash='a' * 64)
    _append_trajectory(a, 'a-l3', node_id=node_a, role='L3', projection=proj_a)
    a.append('raw', 'trace-ledger-call:a-l3', dict(
        kind='trace-ledger-call', task_id=node_a, layer='L3', attempt=1,
        call_kind='original', status='ACCEPTED', outcome='VALID', completed=True,
        error=None, prompt_tokens=10, completion_tokens=10, total_tokens=20,
        duration_ms=5, training_eligible=False))

    # Arm B: the unique business failure plus rejected repair and one L1 retry.
    node_b = 'ablation:acl_decision'
    l1_b = _l1_message(node_b)
    proj_b_l1 = dict(node_id=node_b, task='Implement ACL', constraints=['pure'], context='def acl(): ...')
    _append_trajectory(b, 'b-l1', node_id=node_b, role='L1', projection=proj_b_l1, message=l1_b)
    _append_trajectory(b, 'b-l3', node_id=node_b, role='L3', projection=dict(
        node_id=node_b, task='Patch ACL', constraints=['pure'], path='src/acl.py',
        region={'start_line': 1, 'end_line': 3}, base_hash='b' * 64))
    b.append('raw', 'trace-ledger-call:b-l3-repair', dict(
        kind='trace-ledger-call', task_id=node_b, layer='L3', attempt=3,
        call_kind='repair', status='REJECTED', outcome=None, completed=True,
        error={'error_type': 'BusinessVerificationError', 'reason': sentinel},
        prompt_tokens=20, completion_tokens=10, total_tokens=30,
        duration_ms=7, training_eligible=False))
    b.append('raw', 'l2-ablation-retry:1', dict(
        kind='l2-ablation-retry-attempt', task_id=node_b, layer='L1', retry_index=1,
        error_type='ProviderCallError', retry_reason='transport', backoff_seconds=2.0,
        error={'error_type': 'ProviderCallError', 'reason': 'transport error ' + sentinel},
        training_eligible=False))
    b.append('raw', 'layered-failure-route:1', dict(
        kind='layered-failure-route', task_id=node_b, layer='L3',
        category='BUSINESS_SEMANTIC', outcome_status='REJECTED', route='REPAIR_BUSINESS',
        repair_attempted=True, repair_status='REJECTED', repair_allowed=True,
        revalidated=True, training_eligible=False))
    b.append('raw', 'repair:item', dict(
        kind='teacher-repair-item', task_id=node_b + ':business', mode='real',
        initial_status='READY', category='MODEL_ERROR',
        failure=dict(category='MODEL_ERROR', error_type='BusinessVerificationError',
                     stage='l2_ablation.business_verification',
                     details=dict(passed_count=3, failed_count=9, total_count=12),
                     verification=dict(status='FAIL', executed=True,
                                       error_type='BusinessVerificationError')),
    ))
    b.append('raw', 'repair:result', dict(
        kind='layered-contrast-repair-result', item_id='repair:item', role='L3',
        status='REJECTED', verified=False, training_eligible=False,
        failure=dict(category='PROTOCOL_ERROR', error_type='BusinessVerificationError',
                     reason=sentinel)))

    # Arm C: one L2 gap and one transport-only L2 infrastructure failure.
    node_gap = 'ablation:gap_demo'
    l1_gap = _l1_message(node_gap)
    proj_gap_l1 = dict(node_id=node_gap, task='Implement gap demo', constraints=['pure'], context='def demo(): ...')
    _append_trajectory(c, 'c-l1-gap', node_id=node_gap, role='L1', projection=proj_gap_l1, message=l1_gap)
    proj_gap_l2 = dict(
        node_id=node_gap, task='Use BCS symbols. 若需要局部变量，只使用 fn:demo/sym:result。',
        constraints=['pure'], bcs=dict(function='demo', symbols=['fn:demo/sym:data', 'fn:demo/sym:result']),
        primitives=[], upstream=dict(from_role='L1', message=l1_gap))
    gap_message = dict(
        kind='l2_need_context', target=node_gap, status='NEED_CONTEXT',
        gap=dict(category='INFORMATION', needed_from='L1',
                 description=sentinel + ' 无法表达，局部变量只能使用 result，且没有可用 primitive 能力',
                 missing=[sentinel + ' 缺少操作', sentinel + ' 缺少表达'],
                 evidence=[sentinel + ' BIR 语句限制']))
    _append_trajectory(c, 'c-l2-gap', node_id=node_gap, role='L2',
                       projection=proj_gap_l2, message=gap_message)
    c.append('raw', 'trace-ledger-call:c-l2-gap', dict(
        kind='trace-ledger-call', task_id=node_gap, layer='L2', attempt=1,
        call_kind='original', status='ACCEPTED', outcome='UNKNOWN_INSUFFICIENT_INFO',
        completed=True, error=None, prompt_tokens=30, completion_tokens=10,
        total_tokens=40, duration_ms=8, training_eligible=False))
    c.append('raw', 'layered-failure-route:c-gap', dict(
        kind='layered-failure-route', task_id=node_gap, layer='L2',
        category='UNKNOWN_INSUFFICIENT_INFO', outcome_status='NEED_CONTEXT',
        route='UPWARD_NO_REPAIR', repair_attempted=False, repair_status=None,
        repair_allowed=False, revalidated=False, training_eligible=False))

    node_infra = 'ablation:transport_demo'
    proj_infra = dict(node_id=node_infra, task='Implement transport demo', constraints=['pure'],
                      bcs=dict(function='transport_demo', symbols=['fn:transport_demo/sym:value']),
                      primitives=[])
    _append_trajectory(c, 'c-l2-infra', node_id=node_infra, role='L2',
                       projection=proj_infra, status='REJECTED', transport='unspecified')
    c.append('raw', 'trace-ledger-call:c-l2-infra', dict(
        kind='trace-ledger-call', task_id=node_infra, layer='L2', attempt=1,
        call_kind='original', status='INFRASTRUCTURE_ERROR', outcome='ENVIRONMENT_INFRASTRUCTURE',
        completed=True,
        error={'error_type': 'ProviderCallError', 'reason': 'transport error ' + sentinel},
        prompt_tokens=12, completion_tokens=0, total_tokens=12, duration_ms=9,
        training_eligible=False))
    for index, backoff in ((1, 2.0), (2, 4.0)):
        c.append('raw', 'l2-ablation-retry:c-' + str(index), dict(
            kind='l2-ablation-retry-attempt', task_id=node_infra, layer='L2',
            retry_index=index, error_type='ProviderCallError', retry_reason='transport',
            backoff_seconds=backoff,
            error={'error_type': 'ProviderCallError', 'reason': 'transport error ' + sentinel},
            training_eligible=False))
    c.append('raw', 'layered-failure-route:c-infra', dict(
        kind='layered-failure-route', task_id=node_infra, layer='L2',
        category='ENVIRONMENT_INFRASTRUCTURE', outcome_status='INFRASTRUCTURE_ERROR',
        route='ENVIRONMENT_REPORT_ONLY', repair_attempted=False, repair_status=None,
        repair_allowed=False, revalidated=False, training_eligible=False))
    return sentinel


class L2AttributionTests(unittest.TestCase):
    def test_extract_and_sanitize_store_attribution_without_model_calls(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / 'stores'
            sentinel = _write_synthetic_attribution_store(root)
            output = Path(directory) / 'attribution.json'
            result = write_l2_attribution(root, output)
            text = output.read_text(encoding='utf-8')
            self.assertNotIn(sentinel, text)
            self.assertNotIn('"description":', text)
            self.assertNotIn('"missing":', text)
            self.assertNotIn('"evidence":', text)
            self.assertEqual(result['status'], 'AVAILABLE')
            self.assertEqual(result['api_calls_made'], 0)
            self.assertIs(result['training_eligible'], False)

            counts_c = result['arms']['C']['counts']
            self.assertEqual(counts_c['l2_gaps'], 1)
            self.assertEqual(counts_c['transport_failures'], 1)
            self.assertEqual(result['arms']['B']['counts']['business_failures'], 1)
            self.assertEqual(result['arms']['B']['counts']['retries'], 1)
            # claimed and confirmed are reported separately, never conflated.
            summary = result['classification_summary']
            self.assertIn('claimed', summary)
            self.assertIn('confirmed', summary)
            claimed_counts = {row['category']: row['count'] for row in summary['claimed']}
            confirmed_counts = {row['category']: row['count'] for row in summary['confirmed']}
            self.assertGreaterEqual(claimed_counts.get('EXPRESSION_LIMITATION', 0), 1)
            self.assertEqual(confirmed_counts.get('TRANSPORT_TIMEOUT', 0), 1)
            self.assertGreaterEqual(summary['claimed_tasks'], 1)
            self.assertEqual(summary['claimed_tasks'] + 0 >= 1, True)

            c_tasks = {row['task_id']: row for row in result['arms']['C']['observed_tasks']}
            gap_row = c_tasks['ablation:gap_demo']
            classification = gap_row['classification']
            self.assertEqual(classification['primary_category'], 'SYMBOL_LIMITATION')
            self.assertIn('EXPRESSION_LIMITATION', classification['categories'])
            self.assertIn('CANDIDATE_INSUFFICIENCY', classification['categories'])
            self.assertNotIn('REAL_MISSING', classification['categories'])
            self.assertEqual(gap_row['gap_summary']['category'], 'INFORMATION')
            self.assertEqual(gap_row['gap_summary']['needed_from'], 'L1')
            self.assertEqual(gap_row['gap_summary']['missing_count'], 2)
            self.assertTrue(classification['claimed']['categories'])
            self.assertFalse(classification['confirmed']['confirmed_by_runtime'])
            self.assertEqual(classification['confirmed']['categories'], [])
            l2_projection = next(row for row in gap_row['trajectories']
                                 if row['role'] == 'L2')['projection']
            self.assertEqual(l2_projection['primitives'], [])
            self.assertTrue(l2_projection['schema_summary']['available'])
            self.assertEqual(l2_projection['schema_summary']['primitive_bind_enum'], [])
            self.assertEqual(l2_projection['schema_summary']['bir_symbol_count'], 2)

            transport_row = c_tasks['ablation:transport_demo']
            transport = transport_row['classification']
            self.assertEqual(transport['primary_category'], 'TRANSPORT_TIMEOUT')
            self.assertTrue(transport['signals']['transport_observed'])
            self.assertIn('STORE_CONFIRMS_TRANSPORT_ONLY', transport['evidence_codes'])

            b_tasks = {row['task_id']: row for row in result['arms']['B']['observed_tasks']}
            failure = b_tasks['ablation:acl_decision']['b_unique_failure']
            self.assertEqual(failure['failure_category'], 'MODEL_ERROR')
            self.assertEqual((failure['passed_count'], failure['failed_count'],
                              failure['total_count']), (3, 9, 12))
            self.assertEqual(failure['repair_candidate']['status'], 'REJECTED')
            self.assertIs(failure['repair_candidate']['verified'], False)
            self.assertIs(failure['repair_candidate']['training_eligible'], False)

    def test_classify_gap_distinguishes_runtime_real_missing_and_abstains_cleanly(self):
        projection = dict(node_id='n', task='task', bcs={'function': 'f', 'symbols': []},
                          primitives=[])
        gap = dict(category='INFORMATION', needed_from='L1',
                   description='无法表达，缺少操作和 primitive 能力',
                   missing=['操作'], evidence=['BIR 语句限制'])
        classified = classify_l2_gap(gap, projection=projection, l1={'holes': []})
        self.assertNotIn('REAL_MISSING', classified['categories'])
        self.assertIn('EXPRESSION_LIMITATION', classified['categories'])
        self.assertIn('CANDIDATE_INSUFFICIENCY', classified['categories'])

        blocking_l1 = {'holes': [{'id': 'H1', 'blocking': True}]}
        real = classify_l2_gap(gap, projection=projection, l1=blocking_l1)
        self.assertIn('REAL_MISSING', real['categories'])
        self.assertEqual(real['primary_category'], 'REAL_MISSING')
        self.assertIn('L1_BLOCKING_HOLES_OBSERVED', real['evidence_codes'])
        # A model blocking hole alone is a claim, not runtime confirmation.
        self.assertFalse(real['confirmed']['confirmed_by_runtime'])
        self.assertEqual(real['confirmed']['categories'], [])

        trusted_l1 = {
            'holes': [],
            'evidence_index': {
                'required_slots': {
                    'exclusion_table': {'owner': 'project', 'critical': True,
                                        'source': 'frozen_table', 'snapshot': 'snap-1'},
                },
                'slots': {'exclusion_table': {'present': False, 'searched': True}},
                'evidence_refs': ['ev-exclusion'],
                'can_fetch': True,
            },
        }
        confirmed = classify_l2_gap(gap, projection=projection, l1=trusted_l1)
        self.assertTrue(confirmed['confirmed']['confirmed_by_runtime'])
        self.assertIn('REAL_MISSING', confirmed['confirmed']['categories'])
        self.assertEqual(confirmed['confirmed']['event_category'], 'MISSING_FACT')
        self.assertEqual(confirmed['confirmed']['event_route'], 'FETCH')

    def test_missing_store_is_reported_without_exception(self):
        with TemporaryDirectory() as directory:
            result = extract_l2_attribution(Path(directory) / 'does-not-exist')
            self.assertEqual(result['status'], 'PARTIAL_OR_MISSING')
            self.assertEqual(result['api_calls_made'], 0)
            self.assertFalse(any(result['arms'][arm]['available'] for arm in ('A', 'B', 'C')))


if __name__ == '__main__':
    unittest.main()
