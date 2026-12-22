"""Offline acceptance for df-l2-gap-compensation.

Covers P0-4 six-way gap classification and bounded compensation, P0-6 L3
plan-faithful structured handoff/consumption audit, and the C1/C2/NL
experiment runner (all model interactions use httpx.MockTransport, zero real
network or paid calls, no frozen protocol changes, training_eligible=False).
"""
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from behavior_proto.primitive import CATALOG, PROVIDERS
from data_factory import gap_compensation as gaps
from data_factory import l2_ablation as ablation
from data_factory import l2_behavior_plan as bp
from data_factory import l2_gap_experiment as exp
from data_factory import l3_plan_handoff as handoff_mod
from data_factory import layered_contrast as base
from data_factory import layered_harness as layered
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.retrieval_v012 import PrimitiveCandidateProjector
from data_factory.trace_ledger import TraceLedger

NODE = 'node-1'
INT = {'builtin': 'int'}
LIST_INT = {'list': INT}
SYMBOLS = ['fn:demo/sym:items', 'fn:demo/sym:target']


def _l1_message(target=NODE, *, holes=None, statement=None):
    return {
        'kind': 'l1_formal_goal_contract', 'target': target,
        'goal': {'statement': statement or 'Remove target from items preserving order.',
                 'obligations': ['preserve order']},
        'contract': {
            'inputs': [{'name': 'items', 'type': LIST_INT},
                       {'name': 'target', 'type': INT}],
            'output': LIST_INT,
            'requires': [{'predicate': 'items is a list of ints'}],
            'ensures': [{'predicate': 'target removed'}, {'predicate': 'order preserved'}],
            'effects': [],
        },
        'holes': list(holes or []),
    }


def _proposal(name='demo.remove', **changes):
    value = {
        'kind': 'primitive_suggestion', 'name': name,
        'needed_function': 'Remove target from an integer list preserving order',
        'use_case': 'Reusable local removal behavior',
        'inputs': [LIST_INT, INT], 'output': LIST_INT,
        'requires': ['target occurs at most once'], 'ensures': ['target absent', 'order preserved'],
        'effects': [], 'applicability': 'flat integer list',
        'gap_reason': 'No authorized primitive satisfies this behavior',
        'possible_providers': ['local L3 implementation'],
        'validation_plan': 'Unit and boundary tests',
        'related_task': NODE, 'related_failures': [],
    }
    value.update(changes)
    return value


def _obligation_step(step_id='remove', proposal_name='demo.remove', **changes):
    value = {
        'id': step_id, 'kind': 'implementation_obligation',
        'proposal_ref': 'proposal:' + proposal_name,
        'inputs': [SYMBOLS[0], SYMBOLS[1]], 'output': 'result',
        'constraints': ['preserve item order'], 'allowed_effects': [],
        'verification_obligations': ['filtered contains all items except target in order'],
    }
    value.update(changes)
    return value


def _primitive_step(step_id='clean', primitive_id='demo.clean', revision=1,
                    output='result', inputs=('filtered',)):
    return {
        'id': step_id, 'kind': 'primitive_ref', 'primitive_id': primitive_id,
        'revision': revision, 'inputs': list(inputs), 'output': output,
        'constraints': ['follow exact primitive contract'],
        'verification_obligations': ['primitive output compatible'],
    }


def _plan(*, steps=None, proposals=None, **changes):
    resolved_steps = steps if steps is not None else [_obligation_step()]
    value = {
        'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
        'target': NODE, 'goal_ref': 'L1:goal', 'contract_ref': 'L1:contract',
        'steps': resolved_steps,
        'proposals': proposals if proposals is not None else [_proposal()],
        'return': resolved_steps[-1]['output'],
    }
    value.update(changes)
    return value


class StubExecutor:
    name = 'stub-gap'

    def __init__(self, catalog, providers, contracts):
        self.catalog = copy.deepcopy(catalog)
        self.providers = copy.deepcopy(providers)
        self.contracts = copy.deepcopy(contracts)
        self.snapshot = {'fixture': True}

    def bind(self, node, identifier):
        contract = self.contracts.get(node)
        if not isinstance(contract, dict):
            return dict(status='UNKNOWN',
                        reason='operator input contract/exact domain is unavailable')
        if identifier not in contract.get('allowed_primitives', []):
            return dict(status='UNKNOWN', reason='semantic compatibility has no operator evidence')
        return dict(status='PASS', reason='stub contract allows candidate')


def _catalog_clean(variant_id='preserve_order'):
    return {
        'demo.clean': {
            'id': 'demo.clean', 'revision': 1, 'description': 'Clean an integer list',
            'tags': ['list', 'clean'], 'inputs': [LIST_INT], 'output': LIST_INT,
            'errors': [], 'effects': [],
            'contracts': {'requires': ['exact_input_domain'], 'ensures': ['clean']},
            'obligations': [], 'variant_id': variant_id,
            'provenance': {'source': 'fixture', 'license': 'UNKNOWN'},
        }
    }


def _provider_clean():
    return {'demo.clean': {
        'id': 'fixture:demo.clean', 'implementation': 'demo.clean', 'python': '3.12',
        'dependencies': [], 'revision': 1, 'semantic_revision': 1,
    }}


def _contract_clean():
    return {NODE: {
        'inputs': [LIST_INT], 'output': LIST_INT, 'exact_domain': True,
        'allowed_primitives': ['demo.clean'], 'satisfied_requires': ['exact_input_domain'],
    }}


def _projection(*, primitives=(), primitive_projection=None, local_policy=True,
                target=NODE, task='Remove target from items while preserving order.'):
    value = {
        'node_id': target, 'task': task,
        'bcs': {'function': 'demo', 'symbols': list(SYMBOLS)},
        'primitives': list(primitives),
        'symbol_scope': layered.external_symbol_scope(SYMBOLS, evidence='task_signature'),
    }
    if not local_policy:
        value['symbol_scope']['local_policy'] = {
            'behavior_output_ids': 'forbidden', 'strict_bir': 'bcs_external_only',
            'l3_implementation_locals': 'l3_owned',
        }
    if primitive_projection is not None:
        value['primitive_projection'] = primitive_projection
    return value


def _empty_projection():
    return dict(
        schema='primitive_projection_v1', formal_candidates=[], reference_candidates=[],
        suggestions=[], evidence=dict(
            schema='primitive_projection_evidence_v1',
            catalog={'digest': '0' * 64, 'count': 0, 'expected_digest': None,
                     'snapshot_matches_expected': None},
            providers={'digest': '0' * 64, 'count': 0, 'expected_digest': None,
                       'snapshot_matches_expected': None},
            injection={'requested_top_n': 10, 'injected_ids': [], 'formal_ids': [],
                       'reference_ids': [], 'suggestions': 0, 'returned_count': 0,
                       'truncated': False, 'truncation_reason': None,
                       'top_n_omitted_count': 0, 'context_omitted_count': 0,
                       'omitted_count': 0, 'omitted_ids': [], 'abstained': True,
                       'abstain_reason_code': 'EMPTY_CATALOG',
                       'abstain_reason': 'visible catalog has no entries'},
            binding_authorized=False, execution_eligible=False,
            training_eligible=False, score_is_evidence=False,
        ),
    )


def _gap(category='INFORMATION', description='无法完成', missing=None, status='NEED_CONTEXT'):
    return {
        'kind': 'l2_need_context', 'target': NODE, 'status': status,
        'gap': {'category': category, 'description': description,
                'missing': list(missing or []), 'needed_from': 'L1'},
    }


def _l3_patch(*, plan_fidelity=None, replacement='    return x + 1',
              original='    raise NotImplementedError', base_hash=None):
    value = {
        'kind': 'l3_local_edit', 'target': NODE, 'path': 'src/demo.py', 'mode': 'patch',
        'start_line': 2, 'end_line': 2, 'original': original, 'replacement': replacement,
    }
    if base_hash is not None:
        value['base_hash'] = base_hash
    if plan_fidelity is not None:
        value['plan_fidelity'] = plan_fidelity
    return value


class GapClassificationTests(unittest.TestCase):
    def test_six_categories_runtime_confirmation_and_model_distinction(self):
        self.assertEqual(gaps.GAP_CATEGORIES_SIX, (
            'MISSING_REQUIREMENT', 'MISSING_FACT', 'CAPABILITY_GAP',
            'LOCAL_SYMBOL_GAP', 'VERIFICATION_GAP', 'INFRA_FAILURE'))
        proj = _projection(primitives=[], primitive_projection=_empty_projection())

        # MISSING_REQUIREMENT: runtime-confirmed only by blocking hole / incomplete task.
        blocking_l1 = _l1_message(holes=[{
            'id': 'H1', 'kind': 'contract', 'description': '需求缺失',
            'question': 'Which spec?', 'blocking': True,
        }])
        c = gaps.classify_gap(_gap('CONTRACT', '需求缺失', ['spec']),
                              role_id='L2', projection=proj, l1_content=blocking_l1,
                              task_meta={'specified': True})
        self.assertEqual(c['category'], gaps.GAP_MISSING_REQUIREMENT)
        self.assertTrue(c['confirmed_by_runtime'])
        self.assertEqual(c['action'], gaps.ACTION_UPWARD_ASK_USER)
        self.assertFalse(c['training_eligible'])

        # MISSING_FACT: runtime-confirmed by missing projection fact/symbol.
        c = gaps.classify_gap(_gap('INFORMATION', '缺少项目事实', ['事实']),
                              role_id='L2', projection=proj,
                              task_meta={'specified': True,
                                         'required_external_symbols': ['fn:demo/sym:missing']})
        self.assertEqual(c['category'], gaps.GAP_MISSING_FACT)
        self.assertTrue(c['confirmed_by_runtime'])
        self.assertEqual(c['action'], gaps.ACTION_FETCH_FACT)

        # CAPABILITY_GAP: empty catalog is runtime-confirmed; compatible candidates
        # make a bare model claim unconfirmed.
        c = gaps.classify_gap(_gap('INFORMATION', '没有可用 Primitive，无法表达', ['能力']),
                              role_id='L2', projection=proj, task_meta={'specified': True})
        self.assertEqual(c['category'], gaps.GAP_CAPABILITY_GAP)
        self.assertTrue(c['confirmed_by_runtime'])
        self.assertEqual(c['action'], gaps.ACTION_PROPOSE_LOCAL_IMPLEMENTATION)

        # LOCAL_SYMBOL_GAP: runtime policy allows local logical IDs.
        c = gaps.classify_gap(_gap('INFORMATION', '无法引用局部变量 result', ['局部变量']),
                              role_id='L2', projection=proj, task_meta={'specified': True})
        self.assertEqual(c['category'], gaps.GAP_LOCAL_SYMBOL_GAP)
        self.assertTrue(c['confirmed_by_runtime'])
        self.assertEqual(c['action'], gaps.ACTION_RETURN_ORIGINAL_NODE)
        self.assertEqual(c['feedback'][0]['code'], 'ALLOW_LOCAL_LOGIC_IDS')

        # VERIFICATION_GAP: runtime verification evidence confirms it.
        failed = {'status': 'FAIL', 'stage': 'test', 'error_code': 'TEST_FAILED',
                  'test_result': {'cases': [{'name': 'c1', 'status': 'FAIL'}]},
                  'training_eligible': False}
        c = gaps.classify_gap(None, role_id='L3', projection=proj, verification=failed,
                              task_meta={'specified': True})
        self.assertEqual(c['category'], gaps.GAP_VERIFICATION_GAP)
        self.assertTrue(c['confirmed_by_runtime'])
        self.assertTrue(c['counts_as_reasoning_error'])
        unknown = dict(failed, status='UNKNOWN')
        c = gaps.classify_gap(None, role_id='L3', projection=proj, verification=unknown,
                              task_meta={'specified': True})
        self.assertEqual(c['category'], gaps.GAP_VERIFICATION_GAP)
        self.assertFalse(c['counts_as_reasoning_error'])

        # INFRA_FAILURE: only from runtime errors, never model prose; not reasoning error.
        c = gaps.classify_gap(None, role_id='L2', projection=proj,
                              runtime_error=RuntimeError('provider transport failed'),
                              task_meta={'specified': True})
        self.assertEqual(c['category'], gaps.GAP_INFRA_FAILURE)
        self.assertTrue(c['confirmed_by_runtime'])
        self.assertFalse(c['counts_as_reasoning_error'])
        self.assertEqual(c['error_attribution'], 'infrastructure')
        c = gaps.classify_gap(_gap('INFORMATION', '429 timeout 网络错误', ['infra']),
                              role_id='L2', projection=proj, task_meta={'specified': True})
        self.assertNotEqual(c['category'], gaps.GAP_INFRA_FAILURE)

    def test_sufficiently_specified_task_rejects_evasion_and_never_trains_it(self):
        proj = _projection(primitives=[], primitive_projection=_empty_projection())
        gap = _gap('CONTRACT', '需求不清楚，需要询问用户确认规格', ['需求'])
        decision = gaps.classify_gap(gap, role_id='L2', projection=proj,
                                     task_meta={'specified': True})
        self.assertTrue(decision['model_claim_rejected'])
        self.assertFalse(decision['model_claim_accepted'])
        self.assertTrue(decision['model_claim_rejected'])
        self.assertTrue(decision['counts_as_reasoning_error'])
        self.assertEqual(decision['error_attribution'], 'model_evasion')
        self.assertEqual(decision['supervision_label'], 'evasion_not_training_positive')
        self.assertFalse(decision['training_eligible'])
        self.assertNotEqual(decision['action'], gaps.ACTION_UPWARD_ASK_USER)
        self.assertEqual(decision['feedback'][0]['code'], 'TASK_FULLY_SPECIFIED')
        self.assertEqual(decision['runtime_evidence']['task_specified'], True)

        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            controller = gaps.GapCompensationController(
                store=store, run_id='run-evade', node_id=NODE,
                max_compensations=1, max_total_compensations=1,
            )
            first = controller.observe(gap, role_id='L2', projection=proj,
                                       task_meta={'specified': True})
            self.assertEqual(first['action'], gaps.ACTION_RETURN_ORIGINAL_NODE)
            self.assertEqual(first['terminal_state'], gaps.TERMINAL_CONTINUE)
            self.assertFalse(first['training_eligible'])
            second = controller.observe(gap, role_id='L2', projection=proj,
                                        task_meta={'specified': True})
            self.assertEqual(second['terminal_state'], gaps.TERMINAL_STOPPED_DUPLICATE_GAP)
            records = [row for row in store.records('raw')
                       if row.get('kind') == gaps.DECISION_KIND]
            self.assertEqual(len(records), 2)
            for row in records:
                self.assertIs(row.get('training_eligible'), False)
                self.assertEqual(row.get('supervision_label'), 'evasion_not_training_positive')
                self.assertTrue(row.get('model_claim_rejected'))

    def test_bounded_compensation_duplicates_budgets_and_infra_retries(self):
        proj = _projection(primitives=[], primitive_projection=_empty_projection())
        local_gap = _gap('INFORMATION', '无法引用局部变量 result', ['局部变量'])
        cap_gap = _gap('INFORMATION', '没有可用 Primitive，无法表达', ['能力'])

        ctrl = gaps.GapCompensationController(max_compensations=1, max_total_compensations=1)
        d1 = ctrl.observe(local_gap, role_id='L2', projection=proj,
                          task_meta={'specified': True})
        self.assertEqual(d1['terminal_state'], gaps.TERMINAL_CONTINUE)
        d2 = ctrl.observe(cap_gap, role_id='L2', projection=proj,
                          task_meta={'specified': True})
        self.assertEqual(d2['terminal_state'], gaps.TERMINAL_STOPPED_MAX_COMPENSATIONS)
        self.assertEqual(ctrl.compensation_count, 1)

        dup = gaps.GapCompensationController(max_compensations=2,
                                             duplicate_threshold=2)
        dup.observe(local_gap, role_id='L2', projection=proj,
                    task_meta={'specified': True})
        dup2 = dup.observe(local_gap, role_id='L2', projection=proj,
                           task_meta={'specified': True})
        self.assertEqual(dup2['terminal_state'], gaps.TERMINAL_STOPPED_DUPLICATE_GAP)
        self.assertTrue(dup2['duplicate_detected'])

        call_cap = gaps.GapCompensationController(max_calls=0)
        d = call_cap.observe(local_gap, role_id='L2', projection=proj,
                             task_meta={'specified': True})
        self.assertEqual(d['terminal_state'], gaps.TERMINAL_STOPPED_CALL_BUDGET)
        call_cap.note_usage(calls=0)
        token_cap = gaps.GapCompensationController(max_tokens=0)
        d = token_cap.observe(local_gap, role_id='L2', projection=proj,
                              task_meta={'specified': True})
        self.assertEqual(d['terminal_state'], gaps.TERMINAL_STOPPED_TOKEN_BUDGET)

        infra = gaps.GapCompensationController(max_infra_retries=2)
        err = RuntimeError('provider transport failed')
        r1 = infra.observe(runtime_error=err, role_id='L2', projection=proj)
        r2 = infra.observe(runtime_error=err, role_id='L2', projection=proj)
        r3 = infra.observe(runtime_error=err, role_id='L2', projection=proj)
        self.assertEqual([r['terminal_state'] for r in (r1, r2, r3)], [
            gaps.TERMINAL_RETRY_INFRA_FAILURE,
            gaps.TERMINAL_RETRY_INFRA_FAILURE,
            gaps.TERMINAL_STOPPED_INFRA_FAILURE,
        ])
        for row in (r1, r2, r3):
            self.assertEqual(row['category'], gaps.GAP_INFRA_FAILURE)
            self.assertFalse(row['counts_as_reasoning_error'])
            self.assertFalse(row['training_eligible'])

        # Confirmed missing requirement/fact stop upward without compensation loops.
        ctrl = gaps.GapCompensationController(max_compensations=2)
        blocking_l1 = _l1_message(holes=[{
            'id': 'H1', 'kind': 'contract', 'description': 'missing',
            'question': 'which?', 'blocking': True,
        }])
        d = ctrl.observe(_gap('CONTRACT', 'missing requirement', ['spec']),
                         role_id='L2', projection=proj, l1_content=blocking_l1)
        self.assertEqual(d['terminal_state'], gaps.TERMINAL_STOPPED_MISSING_REQUIREMENT)
        d = ctrl.observe(_gap('INFORMATION', 'missing fact', ['fact']),
                         role_id='L2', projection=proj,
                         task_meta={'specified': True, 'missing_facts': ['env config']})
        self.assertEqual(d['terminal_state'], gaps.TERMINAL_STOPPED_MISSING_FACT)
        self.assertEqual(ctrl.compensation_count, 0)


class L3PlanHandoffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.source = 'def clean(items):\n    return items  # TODO\n'
        self.snapshot = layered.L3PatchSnapshot({'src/demo.py': self.source})
        executor = StubExecutor(_catalog_clean(), _provider_clean(), _contract_clean())
        projected = PrimitiveCandidateProjector(executor, top_k=5, max_chars=32000).project(
            task_node=NODE, query='clean integer list',
            task={'description': 'clean integer list'})
        self.projection = _projection(primitives=['demo.clean'],
                                      primitive_projection=projected)
        self.l1 = _l1_message()
        self.plan = _plan(
            steps=[
                _obligation_step(step_id='remove', output='filtered'),
                _primitive_step(step_id='clean', inputs=['filtered'], output='result'),
            ],
            proposals=[_proposal()],
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _handoff(self):
        return handoff_mod.build_l3_plan_handoff(
            node_id=NODE, l1_content=self.l1, l2_content=self.plan,
            l2_projection=self.projection, task={
                'id': NODE, 'task': 'Remove target preserving order',
                'constraints': ['pure function', 'bounded local edit'],
                'path': 'src/demo.py', 'region': {'start_line': 1, 'end_line': 2},
                'base_hash': self.snapshot.base_hash, 'source': self.source,
            }, source=self.source, path='src/demo.py',
            region={'start_line': 1, 'end_line': 2},
            base_hash=self.snapshot.base_hash, require_fidelity=True,
        )

    def _l3_projection(self, handoff):
        return dict(
            node_id=NODE, task='Apply bounded local edit', constraints=['pure function'],
            path='src/demo.py', region={'start_line': 1, 'end_line': 2},
            base_hash=self.snapshot.base_hash, plan_handoff=handoff,
        )

    def _fidelity(self, handoff, *, mode='adopted'):
        items = [dict(id=row['id'], kind='behavior', reason='implemented as ordered filter')
                 for row in handoff['accountability']]
        return {
            'adopted': items if mode == 'adopted' else [],
            'adapted': items if mode == 'adapted' else [],
            'not_adopted': items if mode == 'not_adopted' else [],
            'deviations': [], 'contract_change': False,
        }

    def test_handoff_carries_l1_l2_exact_primitive_pending_behavior_region_and_context(self):
        handoff = self._handoff()
        self.assertEqual(handoff['schema'], handoff_mod.HANDOFF_SCHEMA)
        self.assertEqual(handoff['l1']['target'], NODE)
        self.assertEqual(handoff['l1']['goal']['statement'],
                         'Remove target from items preserving order.')
        self.assertEqual(handoff['l1']['contract']['output'], LIST_INT)
        self.assertEqual(handoff['l2_plan']['kind'], 'l2_behavior_plan')
        self.assertEqual(handoff['l2_plan']['plan_digest'], digest(self.plan))
        self.assertEqual(len(handoff['selected_primitives']), 1)
        primitive = handoff['selected_primitives'][0]
        self.assertEqual(primitive['primitive_id'], 'demo.clean')
        self.assertEqual(primitive['revision'], 1)
        self.assertEqual(primitive['projected_revision'], 1)
        self.assertEqual(primitive['contract']['inputs'], [LIST_INT])
        self.assertEqual(primitive['contract']['output'], LIST_INT)
        self.assertIsNotNone(primitive['contract_digest'])
        self.assertIs(primitive['binding_authorized'], False)
        self.assertIs(primitive['executable'], False)
        self.assertEqual(len(handoff['pending_behaviors']), 1)
        pending = handoff['pending_behaviors'][0]
        self.assertEqual(pending['status'], 'PENDING_L3_LOCAL_IMPLEMENTATION')
        self.assertIs(pending['binding_authorized'], False)
        self.assertIs(pending['formal_verification'], False)
        self.assertEqual(pending['proposal_name'], 'demo.remove')
        self.assertEqual(pending['proposal_digest'], digest(_proposal()))
        self.assertEqual([row['id'] for row in handoff['accountability']],
                         ['remove', 'clean'])
        boundary = handoff['edit_boundary']
        self.assertEqual(boundary['path'], 'src/demo.py')
        self.assertEqual(boundary['base_hash'], self.snapshot.base_hash)
        self.assertIn('1: def clean(items):', boundary['source_context'])
        self.assertEqual(boundary['source_digest'], digest(self.source))
        self.assertEqual(handoff['real_context']['files'][0]['path'], 'src/demo.py')
        obligations = {row['id'] for row in handoff['verification_mapping']}
        self.assertIn('L1.contract.requires[0]', obligations)
        self.assertIn('L1.contract.ensures[0]', obligations)
        self.assertIn('task.constraints[0]', obligations)
        self.assertTrue(any('verification_obligations' in oid for oid in obligations))
        self.assertTrue(handoff['non_droppable_constraints'])
        self.assertEqual(handoff['contract_policy'], {
            'contract_change_requires_upward': True,
            'silent_change_allowed': False,
            'binding_authorized': False,
            'executable': False,
            'training_eligible': False,
        })
        self.assertIs(handoff['training_eligible'], False)
        self.assertEqual(handoff['handoff_digest'], self._handoff()['handoff_digest'])

    def test_l3_projection_schema_and_plan_fidelity_enforcement(self):
        handoff = self._handoff()
        projection = self._l3_projection(handoff)
        layered.validate_role_projection('L3', projection)
        schema = layered._l3_output_schema(projection)
        for branch in schema['oneOf']:
            if (branch.get('properties') or {}).get('kind', {}).get('const') == 'l3_local_edit':
                self.assertIn('plan_fidelity', branch['required'])
        valid = _l3_patch(plan_fidelity=self._fidelity(handoff), base_hash=self.snapshot.base_hash)
        self.assertEqual(layered.validate_role_output('L3', valid, projection=projection), valid)

        # Missing plan_fidelity is rejected when the handoff requires fidelity.
        with self.assertRaises(ValueError):
            layered.validate_role_output(
                'L3', _l3_patch(base_hash=self.snapshot.base_hash), projection=projection)

        # Missing accountability item is rejected.
        partial = self._fidelity(handoff)
        partial['adopted'] = partial['adopted'][:1]
        with self.assertRaises(ValueError):
            layered.validate_role_output(
                'L3', _l3_patch(plan_fidelity=partial, base_hash=self.snapshot.base_hash),
                projection=projection)

        # Reasons are required for not_adopted/dropped items.
        empty_reason = self._fidelity(handoff, mode='not_adopted')
        empty_reason['not_adopted'][0]['reason'] = ''
        with self.assertRaises(ValueError):
            layered.validate_role_output(
                'L3', _l3_patch(plan_fidelity=empty_reason, base_hash=self.snapshot.base_hash),
                projection=projection)

        # Contract change must travel upward, never be silently applied.
        changed = self._fidelity(handoff)
        changed['contract_change'] = True
        changed['contract_change_reason'] = 'change output contract'
        with self.assertRaises(ValueError):
            layered.validate_role_output(
                'L3', _l3_patch(plan_fidelity=changed, base_hash=self.snapshot.base_hash),
                projection=projection)

        # Declared error_ignoring is rejected.
        ignoring = self._fidelity(handoff)
        ignoring['deviations'] = [{'kind': 'error_ignoring',
                                   'description': 'skip step'}]
        with self.assertRaises(ValueError):
            layered.validate_role_output(
                'L3', _l3_patch(plan_fidelity=ignoring, base_hash=self.snapshot.base_hash),
                projection=projection)

        # A bounded plan_correction without contract change is recorded and accepted.
        corrected = self._fidelity(handoff, mode='adapted')
        corrected['deviations'] = [{
            'kind': 'plan_correction',
            'description': 'merged two steps into one local comprehension',
        }]
        accepted = _l3_patch(plan_fidelity=corrected, base_hash=self.snapshot.base_hash)
        self.assertEqual(layered.validate_role_output('L3', accepted, projection=projection),
                         accepted)

        # Backward compatibility: no plan_handoff -> plan_fidelity not required.
        legacy = dict(node_id=NODE, task='Apply bounded local edit', path='src/demo.py',
                      region={'start_line': 1, 'end_line': 2},
                      base_hash=self.snapshot.base_hash)
        self.assertEqual(
            layered.validate_role_output('L3', _l3_patch(base_hash=self.snapshot.base_hash),
                                         projection=legacy),
            _l3_patch(base_hash=self.snapshot.base_hash))

    def test_consumption_audit_classifies_deviations_and_no_arrival_is_not_verified(self):
        handoff = self._handoff()
        self.assertEqual(
            handoff_mod.plan_handoff_report(handoff),
            {'handoff_digest': handoff['handoff_digest'], 'l3_arrived': False,
             'interface_verified': False, 'reason': 'NO_L3_ARRIVAL_RECORD',
             'training_eligible': False},
        )
        self.assertEqual(
            handoff_mod.plan_handoff_report(handoff, None)['interface_verified'], False)

        faithful = _l3_patch(plan_fidelity=self._fidelity(handoff))
        c = handoff_mod.audit_l3_plan_fidelity(handoff, faithful)
        self.assertEqual(c['consumption_classification'], 'faithful_adoption')
        self.assertTrue(c['faithful'])
        self.assertTrue(c['interface_verified'])
        self.assertTrue(c['l3_arrived'])
        self.assertIs(c['training_eligible'], False)
        self.assertEqual(
            handoff_mod.plan_handoff_report(handoff, c)['interface_verified'], True)

        adapted = self._fidelity(handoff, mode='adapted')
        adapted['deviations'] = [{'kind': 'implementation_adaptation',
                                  'description': 'iterative filter instead of helper'}]
        c = handoff_mod.audit_l3_plan_fidelity(
            handoff, _l3_patch(plan_fidelity=adapted))
        self.assertEqual(c['consumption_classification'], 'implementation_adaptation')
        self.assertTrue(c['faithful'])
        self.assertTrue(c['deviation_classification']['implementation_adaptation'])

        corrected = self._fidelity(handoff, mode='adapted')
        corrected['deviations'] = [{'kind': 'plan_correction',
                                    'description': 'merged validation into filter'}]
        c = handoff_mod.audit_l3_plan_fidelity(
            handoff, _l3_patch(plan_fidelity=corrected))
        self.assertEqual(c['consumption_classification'], 'plan_correction_recorded')
        self.assertTrue(c['faithful'])
        self.assertTrue(c['deviation_classification']['plan_correction'])

        # Missing accountability -> error_ignoring.
        partial = self._fidelity(handoff)
        partial['adopted'] = partial['adopted'][:1]
        c = handoff_mod.audit_l3_plan_fidelity(
            handoff, _l3_patch(plan_fidelity=partial))
        self.assertEqual(c['consumption_classification'], 'error_ignoring')
        self.assertFalse(c['faithful'])
        self.assertFalse(c['interface_verified'])
        self.assertTrue(c['deviation_classification']['error_ignoring'])

        # Contract change -> requires upward.
        changed = self._fidelity(handoff)
        changed['contract_change'] = True
        changed['contract_change_reason'] = 'contract adjustment'
        c = handoff_mod.audit_l3_plan_fidelity(
            handoff, _l3_patch(plan_fidelity=changed))
        self.assertEqual(c['consumption_classification'], 'contract_change_requires_upward')
        self.assertTrue(c['requires_upward'])
        self.assertFalse(c['faithful'])

        # L3 gap is an upward path, not an executable adoption.
        gap_msg = {'kind': 'l3_need_context', 'target': NODE, 'status': 'NEED_CONTEXT',
                   'gap': {'category': 'CONTEXT', 'description': 'contract change',
                           'missing': ['contract'], 'needed_from': 'L2'}}
        c = handoff_mod.audit_l3_plan_fidelity(handoff, gap_msg)
        self.assertFalse(c['faithful'])
        self.assertEqual(c['consumption_classification'], 'upward_gap')

    def test_runtime_records_arrival_consumption_and_keeps_edit_gates(self):
        handoff = self._handoff()
        projection = self._l3_projection(handoff)
        edit = _l3_patch(plan_fidelity=self._fidelity(handoff, mode='adapted'),
                         base_hash=self.snapshot.base_hash,
                         original='    return items  # TODO',
                         replacement='    return [item for item in items if item != target]')
        edit['plan_fidelity']['deviations'] = [{
            'kind': 'implementation_adaptation',
            'description': 'written as one local expression',
        }]

        class Scripted:
            provider = 'university'
            model = 'qwen3.8-27b'
            mode = 'synthetic-fixture'

            def __init__(self, payload):
                self.payload = payload

            def propose(self, request):
                return {'data': json.dumps(self.payload, ensure_ascii=False),
                        'transport': 'http_fixture',
                        'usage': {'prompt_tokens': 10, 'completion_tokens': 5,
                                  'total_tokens': 15}}

        catalog_before = digest(CATALOG)
        providers_before = digest(PROVIDERS)
        runtime = layered.LayeredRuntime(Scripted(edit), store=self.store)
        message = runtime.invoke('L3', projection, trajectory_id='traj-handoff',
                                 invocation_id='inv-l3', run_id='run-handoff',
                                 task_id=NODE)
        before_consumption = runtime.plan_handoff_status(handoff, trajectory_id='traj-handoff')
        self.assertFalse(before_consumption['l3_arrived'])
        self.assertFalse(before_consumption['interface_verified'])

        runner = layered.FixtureTestRunner({
            'ordered_filter': lambda root, context: {
                'status': 'PASS', 'reason': 'ok'}})
        verification = runtime.verify_l3(
            message, self.snapshot, test_runner=runner, projection=projection,
            trajectory_id='traj-handoff', attempt_id='verify-handoff')
        self.assertEqual(verification['status'], 'PASS')
        consumption = runtime.record_l3_plan_consumption(
            message, handoff=handoff, verification=verification,
            trajectory_id='traj-handoff', invocation_id='inv-l3')
        self.assertTrue(consumption['faithful'])
        self.assertTrue(consumption['interface_verified'])
        self.assertEqual(consumption['consumption_classification'],
                         'implementation_adaptation')
        status_report = runtime.plan_handoff_status(handoff, trajectory_id='traj-handoff')
        self.assertTrue(status_report['l3_arrived'])
        self.assertTrue(status_report['interface_verified'])
        self.assertIs(status_report['training_eligible'], False)

        records = self.store.records('raw')
        self.assertTrue(any(r.get('kind') == 'l3-plan-arrival' for r in records))
        consumptions = [r for r in records if r.get('kind') == 'l3-plan-consumption']
        self.assertEqual(len(consumptions), 1)
        self.assertIs(consumptions[0]['training_eligible'], False)
        self.assertEqual(self.store.records('primitive_promotions'), [])
        self.assertEqual(digest(CATALOG), catalog_before)
        self.assertEqual(digest(PROVIDERS), providers_before)

        # Edit gates remain in force even with a valid plan_fidelity.
        bad = _l3_patch(plan_fidelity=self._fidelity(handoff), base_hash=self.snapshot.base_hash)
        bad['start_line'] = 3
        bad['end_line'] = 3
        bad['original'] = '    return x'
        with self.assertRaises(ValueError):
            layered.validate_role_output('L3', bad, projection=projection)
        mismatch = _l3_patch(plan_fidelity=self._fidelity(handoff),
                             base_hash=self.snapshot.base_hash)
        mismatch['original'] = '    return x + 1'
        mismatch_result = layered.L3PatchVerifier(
            {'src/demo.py': self.source}).verify(
            mismatch, projection=projection,
            test_runner=layered.FixtureTestRunner({'ok': lambda root, context: True}))
        self.assertEqual(mismatch_result['error_code'], 'ORIGINAL_MISMATCH')
        self.assertFalse(mismatch_result['accepted'])
        wrong_hash = _l3_patch(plan_fidelity=self._fidelity(handoff), base_hash='0' * 64)
        projection_no_base = copy.deepcopy(projection)
        projection_no_base.pop('base_hash', None)
        result = layered.L3PatchVerifier(
            {'src/demo.py': self.source}).verify(
            wrong_hash, projection=projection_no_base,
            test_runner=layered.FixtureTestRunner({'ok': lambda root, context: True}))
        self.assertEqual(result['error_code'], 'BASE_HASH_MISMATCH')
        self.assertFalse(result['accepted'])


    def test_l3_reuse_evidence_does_not_trust_self_report(self):
        handoff = self._handoff()
        # Self-reported adoption without a concrete call is unknown, not verified reuse.
        no_call = _l3_patch(plan_fidelity=self._fidelity(handoff),
                            replacement='    return filtered')
        c = handoff_mod.audit_l3_plan_fidelity(
            handoff, no_call, verification={'status': 'PASS'})
        summary = c['reuse_summary']
        self.assertGreaterEqual(summary['declared_adopted'], 1)
        self.assertEqual(summary['execution_verified'], 0)
        self.assertEqual(summary['verified_reuse'], 0)
        primitive_row = next(row for row in c['reuse_evidence']['rows']
                             if row['kind'] == 'primitive_ref')
        self.assertIs(primitive_row['self_reported_adopted'], True)
        self.assertEqual(primitive_row['reuse_status'], 'unknown')
        self.assertIs(primitive_row['reuse_verified'], False)

        # A concrete static call site is identifiable, but execution is still not claimed.
        with_call = _l3_patch(plan_fidelity=self._fidelity(handoff),
                              replacement='    demo.clean(filtered)')
        c2 = handoff_mod.audit_l3_plan_fidelity(
            handoff, with_call, verification={'status': 'PASS'})
        primitive_row = next(row for row in c2['reuse_evidence']['rows']
                             if row['kind'] == 'primitive_ref')
        self.assertEqual(primitive_row['reuse_status'], 'static_call_evidence')
        self.assertIs(primitive_row['code_call_evidence'], True)
        self.assertIs(primitive_row['reuse_verified'], False)
        self.assertIs(primitive_row['execution_verified'], False)
        self.assertIs(c2['reuse_evidence']['code_change']['changed'], True)

    def test_optional_plan_fidelity_is_not_required_and_not_faked(self):
        handoff = self._handoff()
        handoff['require_fidelity'] = False
        content = _l3_patch(replacement='    return filtered')
        c = handoff_mod.audit_l3_plan_fidelity(
            handoff, content, verification={'status': 'PASS'})
        self.assertIsNone(c['faithful'])
        self.assertIs(c['plan_fidelity_observed'], False)
        self.assertIs(c['plan_consumption_verified'], False)
        self.assertIs(c['interface_verified'], True)
        self.assertEqual(c['consumption_classification'], 'not_observed')
        self.assertEqual(c['reuse_summary']['execution_verified'], 0)


def _tiny_task():
    return ablation._task_record(
        task_id='test:tiny_inc', function='tiny_inc', path='src/tiny.py',
        signature='x: int', return_type='int',
        description='实现 tiny_inc(x: int) -> int：返回 x + 1 的精确整数结果。不得修改输入。',
        constraints=['纯函数，不修改输入', '只使用 Python 标准语法'],
        hidden_cases=[
            ablation._case('one', [1], expected_return=2, has_return=True),
            ablation._case('two', [-3], expected_return=-2, has_return=True),
        ],
    )


TEST_ENV = {
    'UNIVERSITY_API_KEY': 'sk-GAP_UNIV_SENTINEL_1234567890',
    'UNIVERSITY_BASE_URL': 'https://gap-university.invalid/v1',
    'UNIVERSITY_MODEL': 'qwen3.8-27b',
    'DEEPSEEK_API_KEY': 'sk-GAP_REPAIR_SENTINEL_1234567890',
    'DEEPSEEK_BASE_URL': 'https://gap-repair.invalid/v1',
    'DEEPSEEK_MODEL': 'deepseek-flash',
}


def _tiny_l1(node_id):
    return {
        'kind': 'l1_formal_goal_contract', 'target': node_id,
        'goal': {'statement': 'Return x + 1.', 'obligations': ['return exact x+1']},
        'contract': {
            'inputs': [{'name': 'x', 'type': INT}], 'output': INT,
            'requires': [{'predicate': 'x is an exact int'}],
            'ensures': [{'predicate': 'result == x + 1'}], 'effects': [],
        },
        'holes': [],
    }


def _structured_plan_for(proj):
    node = proj['node_id']
    symbols = list((proj.get('bcs') or {}).get('symbols') or [])
    candidates = []
    pp = proj.get('primitive_projection') or {}
    for key in ('formal_candidates', 'reference_candidates'):
        for row in pp.get(key) or []:
            if isinstance(row, dict) and isinstance(row.get('id'), str):
                candidates.append(row)
    if candidates and proj.get('primitives'):
        row = candidates[0]
        return {
            'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
            'target': node, 'goal_ref': 'L1:goal', 'contract_ref': 'L1:contract',
            'steps': [{
                'id': 'ref_step', 'kind': 'primitive_ref',
                'primitive_id': row['id'], 'revision': row.get('revision', 1),
                'inputs': [symbols[0]], 'output': 'result',
                'description': 'reference visible catalog candidate',
            }],
            'proposals': [], 'return': 'result',
        }
    return {
        'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
        'target': node, 'goal_ref': 'L1:goal', 'contract_ref': 'L1:contract',
        'steps': [{
            'id': 'impl_step', 'kind': 'implementation_obligation',
            'proposal_ref': 'proposal:test.tiny_inc',
            'inputs': [symbols[0] if symbols else 'x'], 'output': 'result',
            'constraints': ['return x + 1'], 'allowed_effects': [],
            'verification_obligations': ['hidden tests pass'],
        }],
        'proposals': [{
            'kind': 'primitive_suggestion', 'name': 'test.tiny_inc',
            'needed_function': 'Increment an exact integer', 'use_case': 'local test',
            'inputs': [{'unknown': True}], 'output': {'unknown': True},
            'requires': [], 'ensures': ['returns x + 1'], 'effects': [],
            'applicability': 'exact int', 'gap_reason': 'not in catalog',
            'possible_providers': ['local L3 implementation'],
            'validation_plan': 'unit tests', 'related_task': node,
            'related_failures': [],
        }],
        'return': 'result',
    }


def _l3_edit_for(proj):
    handoff = proj.get('plan_handoff') or {}
    boundary = handoff.get('edit_boundary') or {}
    body = {
        'kind': 'l3_local_edit', 'target': proj['node_id'], 'path': 'src/tiny.py',
        'mode': 'patch', 'start_line': 2, 'end_line': 2,
        'original': '    raise NotImplementedError', 'replacement': '    return x + 1',
        'base_hash': boundary.get('base_hash') or proj.get('base_hash'),
    }
    if handoff.get('require_fidelity'):
        adapted = []
        for row in handoff.get('accountability') or []:
            adapted.append({
                'id': row['id'],
                'kind': 'primitive' if row.get('kind') == 'primitive_ref' else 'behavior',
                'reason': 'implemented locally in x + 1 without binding a Primitive',
            })
        body['plan_fidelity'] = {
            'adopted': [], 'adapted': adapted, 'not_adopted': [],
            'deviations': [{
                'kind': 'implementation_adaptation',
                'description': 'local implementation satisfies the plan contract',
            }],
            'contract_change': False,
        }
    return body


def _make_handler(*, gap_first_for_empty=True, rate_limit_times=0, always_429=False,
                   l1_example_gap=False):
    state = {'calls': [], 'rate_limited': 0}

    def handler(request):
        body = json.loads(request.content)
        system = body['messages'][0]['content']
        user = json.loads(body['messages'][1]['content'])
        role = user['role']['id'] if isinstance(user.get('role'), dict) else user['role']
        proj = user['projection']
        state['calls'].append((role, proj.get('node_id'),
                               bool(proj.get('feedback')),
                               user.get('call_kind')))
        if role == 'L2' and (always_429 or state['rate_limited'] < rate_limit_times):
            state['rate_limited'] += 1
            return httpx.Response(429, json={'error': 'rate limited'})
        if role == 'L1':
            content = _tiny_l1(proj['node_id'])
            if l1_example_gap:
                node = proj['node_id']
                seen = state.setdefault('l1_seen', {})
                seen[node] = seen.get(node, 0) + 1
                if seen[node] % 2 == 1:
                    content['holes'] = [{
                        'id': 'H1', 'kind': 'implementation',
                        'description': '缺少 rows 示例', 'question': '请提供 rows 示例',
                        'blocking': True,
                    }]
        elif role == 'L2':
            is_nl = 'l2_natural_plan' in system
            if is_nl:
                if gap_first_for_empty and not proj.get('feedback'):
                    content = {
                        'kind': 'l2_need_context', 'target': proj['node_id'],
                        'status': 'NEED_CONTEXT',
                        'gap': {'category': 'INFORMATION',
                                'description': '无法引用局部变量 result 的中间结果',
                                'missing': ['局部变量 result'], 'needed_from': 'L1'},
                    }
                else:
                    content = {
                        'kind': 'l2_natural_plan', 'schema_version': 'l2_natural_plan_v1',
                        'target': proj['node_id'],
                        'plan_text': 'Compute x + 1 and return the exact integer result.',
                    }
            else:
                retrieval_refs = ((proj.get('primitive_projection') or {})
                                  .get('reference_candidates') or [])
                if (gap_first_for_empty and not proj.get('feedback')
                        and not proj.get('primitives') and not retrieval_refs):
                    content = {
                        'kind': 'l2_need_context', 'target': proj['node_id'],
                        'status': 'NEED_CONTEXT',
                        'gap': {'category': 'INFORMATION',
                                'description': '无法引用局部变量 result 的中间结果',
                                'missing': ['局部变量 result'], 'needed_from': 'L1'},
                    }
                else:
                    content = _structured_plan_for(proj)
        elif role == 'L3':
            content = _l3_edit_for(proj)
        else:
            raise AssertionError(role)
        return httpx.Response(200, json={
            'choices': [{'message': {'content': json.dumps(content, ensure_ascii=False)}}],
            'usage': {'prompt_tokens': 120, 'completion_tokens': 60, 'total_tokens': 180},
        })

    return handler, state


class GapExperimentOfflineTests(unittest.TestCase):
    def test_lightweight_narrow_schema_and_nl_control_schema(self):
        proj = _projection(primitives=[], primitive_projection=_empty_projection())
        schema = exp.lightweight_l2_output_schema(proj)
        kinds = [(branch.get('properties') or {}).get('kind', {}).get('const')
                 for branch in schema['oneOf']]
        self.assertEqual(kinds, ['l2_behavior_plan', 'l2_need_context'])
        validator = exp.lightweight_l2_validator(proj)
        valid = _plan()
        self.assertEqual(validator(valid), valid)
        with self.assertRaises(ValueError):
            validator({'kind': 'bir_body', 'candidate_id': 'c', 'target': NODE,
                       'function': 'demo', 'body': []})
        with self.assertRaises(ValueError):
            validator({'kind': 'l2_primitive_bind', 'target': NODE,
                       'primitive': 'demo.clean'})

        nl_schema = exp.nl_plan_output_schema(proj)
        nl_kinds = [(branch.get('properties') or {}).get('kind', {}).get('const')
                    for branch in nl_schema['oneOf']]
        self.assertEqual(nl_kinds, ['l2_natural_plan', 'l2_need_context'])
        nl_validator = exp.nl_plan_validator(proj)
        nl_value = {'kind': 'l2_natural_plan', 'schema_version': 'l2_natural_plan_v1',
                    'target': NODE, 'plan_text': 'Remove target and preserve order.'}
        self.assertEqual(nl_validator(nl_value), nl_value)
        with self.assertRaises(ValueError):
            nl_validator(dict(nl_value, target='other-node'))
        with self.assertRaises(ValueError):
            nl_validator(_plan())

    def test_c2_real_topn_projection_is_reference_only_and_handoff_carries_exact_contract(self):
        task = _tiny_task()
        ctx = dict(empty_executor=exp.EmptyCatalogExecutor(),
                   retrieval_executor=ablation._retrieval_executor(),
                   retrieval_top_n=10, retrieval_max_chars=32000)
        projection = exp._prepare_l2_projection(task, 'C2', _tiny_l1(task['id']), ctx)
        # Retrieval candidates are reference-only unless explicitly authorized;
        # the tiny task has no explicit primitives, so none are bindable.
        self.assertEqual(projection['primitives'], [])
        self.assertEqual(projection['primitive_permissions']['authorized_plan_refs'], [])
        pp = projection['primitive_projection']
        self.assertGreater(pp['evidence']['injection']['returned_count'], 0)
        self.assertTrue(pp['evidence']['injection']['abstained'] is False)
        self.assertTrue(all(row['binding_authorized'] is False for row in
                            pp['reference_candidates'] + pp['formal_candidates']))
        self.assertTrue(all(row['executable'] is False for row in
                            pp['reference_candidates'] + pp['formal_candidates']))
        for row in pp['reference_candidates']:
            self.assertIs(row['permission']['reference_only'], True)
            self.assertIs(row['permission']['plan_reference_allowed'], False)
        plan = _structured_plan_for(projection)
        self.assertEqual(plan['steps'][0]['kind'], 'implementation_obligation')
        validator = exp.lightweight_l2_validator(projection)
        self.assertEqual(validator(plan), plan)
        handoff = handoff_mod.build_l3_plan_handoff(
            node_id=task['id'], l1_content=_tiny_l1(task['id']), l2_content=plan,
            l2_projection=projection, task=task, path=task['path'],
            region=task['region'], base_hash=task['base_hash'], source=task['source'],
            require_fidelity=False,
        )
        self.assertEqual(handoff['selected_primitives'], [])
        self.assertEqual(len(handoff['pending_behaviors']), 1)
        pending = handoff['pending_behaviors'][0]
        self.assertEqual(pending['status'], 'PENDING_L3_LOCAL_IMPLEMENTATION')
        self.assertIs(pending['binding_authorized'], False)
        self.assertIs(pending['formal_verification'], False)
        self.assertFalse(handoff['require_fidelity'])

    def test_c1_c2_nl_run_shared_l1_compensation_handoff_and_ledgers(self):
        handler, state = _make_handler(gap_first_for_empty=True)
        catalog_before = digest(CATALOG)
        providers_before = digest(PROVIDERS)
        with TemporaryDirectory() as tmp:
            summary = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=Path(tmp), tasks_override=[_tiny_task()],
                min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=0,
            )
            self.assertEqual(summary['status'], 'COMPLETED')
            self.assertIs(summary['training_eligible'], False)
            # Shared L1 executed once across all groups.
            l1_calls = [c for c in state['calls'] if c[0] == 'L1']
            self.assertEqual(len(l1_calls), 1)
            self.assertEqual(summary['shared_l1']['token_ledger']['total_calls'], 1)
            for group in ('C1', 'C2', 'NL'):
                row = summary['groups'][group]
                self.assertEqual(row['metrics']['first_pass']['business_passed'], 1)
                self.assertEqual(row['metrics']['first_pass']['assertions_passed'], 2)
                self.assertEqual(row['metrics']['first_pass']['l2_to_l3_arrived'], 1)
                self.assertEqual(row['metrics']['first_pass']['plan_fidelity_observed'], 0)
                self.assertIs(row['tasks'][0]['first_pass']['plan_faithful'], None)
                self.assertTrue(row['metrics']['first_pass']['interface_verified'])
                self.assertIs(row['training_eligible'], False)
                self.assertTrue(row['ledger_calls'])
                self.assertTrue(all(c['training_eligible'] is False
                                    for c in row['token_ledger'].values()
                                    if isinstance(c, dict) and 'training_eligible' in c))
                # Each group store has L1 reuse, handoff, arrival and consumption records.
                store = Store(Path(tmp) / group)
                raw = store.records('raw')
                self.assertTrue(any(r.get('kind') == 'l1-gap-l1-reuse'
                                    or r.get('kind') == exp.L1_REUSE_RECORD_KIND for r in raw))
                self.assertTrue(any(r.get('kind') == exp.HANDOFF_RECORD_KIND for r in raw))
                self.assertTrue(any(r.get('kind') == 'l3-plan-arrival' for r in raw))
                self.assertTrue(any(r.get('kind') == 'l3-plan-consumption' for r in raw))
                self.assertTrue(all(r.get('training_eligible') is not True for r in raw))
                self.assertEqual(store.records('primitive_promotions'), [])
                task = row['tasks'][0]
                self.assertIn('virtual_tokens', task)
                self.assertGreater(task['virtual_tokens']['total'], task['tokens']['total'])
            # C1 and NL exercised the bounded local-symbol compensation path.
            for group in ('C1', 'NL'):
                decisions = summary['groups'][group]['tasks'][0]['compensation']['decisions']
                self.assertEqual(decisions[0]['category'], gaps.GAP_LOCAL_SYMBOL_GAP)
                self.assertEqual(decisions[0]['action'], gaps.ACTION_RETURN_ORIGINAL_NODE)
                self.assertEqual(decisions[0]['terminal_state'], gaps.TERMINAL_CONTINUE)
                self.assertFalse(decisions[0]['training_eligible'])
            # C2 retrieved real catalog Top-N, but reference candidates are listed
            # as reference-only and were not copied into the authorized primitives list.
            c2_task = summary['groups']['C2']['tasks'][0]
            self.assertEqual(c2_task['l2']['primitives_listed'], [])
            self.assertTrue(c2_task['l2']['reference_candidates_listed'])
            self.assertEqual(c2_task['l2']['primitive_permissions']['authorized_plan_refs'], [])
            self.assertGreater(c2_task['l2']['retrieval']['returned_count'], 0)
            self.assertFalse(c2_task['l2']['retrieval']['abstained'])
            self.assertEqual(c2_task['l3']['local_candidate_feedback']['recorded'], False)
            self.assertEqual(c2_task['l3']['local_candidate_feedback']['reason'], 'no_reuse_value')
            self.assertEqual(summary['evaluation_policy']['plan_fidelity_required'], False)
            # No binding/installation/promotion or catalog mutation.
            self.assertEqual(digest(CATALOG), catalog_before)
            self.assertEqual(digest(PROVIDERS), providers_before)
            for group in ('C1', 'C2', 'NL'):
                self.assertEqual(
                    Store(Path(tmp) / group).records('primitive_promotions'), [])
            report = exp.render_report(summary)
            self.assertIn('预算预计算', report)
            self.assertIn('缺口六分类', report)
            self.assertIn('L3 计划保真交接', report)
            self.assertIn('C1', report)
            self.assertIn('C2', report)
            self.assertIn('NL', report)
            self.assertNotIn('sk-GAP', report)
            self.assertNotIn('sk-GAP', canonical(summary))

    def test_first_pass_frozen_when_l2_repair_succeeds_and_diagnostic_reported(self):
        calls = []

        def handler(request):
            body = json.loads(request.content)
            system = body['messages'][0]['content']
            user = json.loads(body['messages'][1]['content'])
            role = user['role']['id'] if isinstance(user.get('role'), dict) else user['role']
            proj = user['projection']
            call_kind = user.get('call_kind')
            calls.append((role, proj.get('node_id'), call_kind))
            if role == 'L1':
                content = _tiny_l1(proj['node_id'])
            elif role == 'L2':
                if 'l2_natural_plan' in system:
                    content = {
                        'kind': 'l2_natural_plan', 'schema_version': 'l2_natural_plan_v1',
                        'target': proj['node_id'], 'plan_text': 'return x + 1',
                    }
                elif call_kind == 'repair':
                    content = _structured_plan_for(proj)
                else:
                    content = copy.deepcopy(_structured_plan_for(proj))
                    content['return'] = 'one,two'
            elif role == 'L3':
                content = _l3_edit_for(proj)
            else:
                raise AssertionError(role)
            return httpx.Response(200, json={
                'choices': [{'message': {'content': json.dumps(content, ensure_ascii=False)}}],
                'usage': {'prompt_tokens': 100, 'completion_tokens': 50, 'total_tokens': 150},
            })

        with TemporaryDirectory() as tmp:
            summary = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=Path(tmp), tasks_override=[_tiny_task()],
                min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=0, allow_synthetic_repair=True,
            )
            self.assertEqual(summary['status'], 'COMPLETED')
            for group in ('C1', 'C2'):
                task = summary['groups'][group]['tasks'][0]
                self.assertEqual(task['state'], 'COMPLETED')
                self.assertIn('修复后复验通过', task['detail'])
                self.assertIs(task['first_pass']['business_pass'], False)
                self.assertEqual(task['first_pass']['cases_passed'], 0)
                self.assertIs(task['first_pass']['l2_to_l3_arrived'], False)
                self.assertIs(task['first_pass']['frozen'], True)
                self.assertIs(task['post_repair']['business_pass'], True)
                self.assertIs(task['diagnostic_repair']['triggered'], True)
                self.assertIs(task['diagnostic_repair']['policy']['excluded_from_first_pass'], True)
                self.assertEqual(
                    summary['groups'][group]['metrics']['first_pass']['business_passed'], 0)
                self.assertEqual(
                    summary['groups'][group]['metrics']['post_repair']['business_passed'], 1)
            nl_task = summary['groups']['NL']['tasks'][0]
            self.assertIs(nl_task['first_pass']['business_pass'], True)
            self.assertIs(nl_task['diagnostic_repair']['triggered'], False)

    def test_infrastructure_errors_are_separated_and_model_mismatch_fallback_is_refused(self):
        self.assertEqual(
            exp.classify_infrastructure_error(
                base.ProviderCallError('provider HTTP 402', status_code=402,
                                       kind='payment_required')),
            'insufficient_balance_402')
        self.assertEqual(
            exp.classify_infrastructure_error(
                base.ProviderCallError('provider HTTP 429', status_code=429,
                                       kind='rate_limit')),
            'rate_limit_429')
        self.assertEqual(
            exp.classify_infrastructure_error(
                base.ProviderCallError('provider transport failed', kind='transport')),
            'transport')
        self.assertEqual(
            exp.classify_infrastructure_error(
                base.ProviderCallError('provider HTTP 503', status_code=503)),
            'provider_5xx')
        breakdown = exp._infra_breakdown(
            [{'status': 'INFRASTRUCTURE_ERROR',
              'error': {'reason': 'provider HTTP 429'}},
             {'status': 'PROVIDER_ERROR',
              'error': {'reason': 'provider HTTP 402'}}],
            [{'retry_reason': 'rate_limit'}, {'retry_reason': 'transport'}],
        )
        self.assertEqual(breakdown['by_kind'],
                         {'insufficient_balance_402': 1, 'rate_limit_429': 1})
        self.assertEqual(breakdown['retries_by_reason'],
                         {'rate_limit': 1, 'transport': 1})

        class Primary:
            provider = 'university'
            model = 'qwen3.8-27b'
            mode = 'real'
            configured = True
            env_status = {'status': 'READY'}
            budget = None
            retry_tracker = None
            retry_events = []
            provider_retries = 0
            rate_limit_retries = 0
            transport_retries = 0

            def propose(self, request):
                raise base.ProviderCallError('provider transport failed', kind='transport')

        class Fallback:
            provider = 'free-router'
            model = 'another-model'
            configured = True

            def __init__(self):
                self.calls = 0

            def propose(self, request):
                self.calls += 1
                return {'data': '{}'}

        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            fallback = Fallback()
            wrapper = exp.RouteFallbackProducer(
                Primary(), fallback, store=store, run_id='run-mismatch')
            with self.assertRaises(base.ProviderCallError):
                wrapper.propose({'role': {'id': 'L2'},
                                 'projection': {'node_id': NODE}})
            self.assertEqual(fallback.calls, 0)
            self.assertEqual(wrapper.fallback_blocked_model_mismatch, 1)
            self.assertIs(wrapper.route_switched, False)
            self.assertTrue(any(row.get('kind') == 'l2-gap-route-fallback-blocked'
                                for row in store.records('raw')))

    def test_resume_replays_completed_calls_with_zero_new_http(self):
        handler, state = _make_handler(gap_first_for_empty=True)
        with TemporaryDirectory() as tmp:
            first = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=Path(tmp), tasks_override=[_tiny_task()],
                min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=0,
            )
            calls_after_first = len(state['calls'])
            first_ledger = {
                g: first['groups'][g]['token_ledger']['total_calls'] for g in exp.GROUPS
            }
            second = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=Path(tmp), tasks_override=[_tiny_task()],
                min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=0,
            )
            self.assertEqual(len(state['calls']), calls_after_first)
            self.assertEqual(second['status'], 'COMPLETED')
            self.assertEqual(second['actual_budget']['global_http_attempts'],
                             first['actual_budget']['global_http_attempts'])
            self.assertEqual(second['actual_budget']['global_http_attempts'],
                             second['actual_budget']['shared_l1_http_attempts']
                             + sum(second['actual_budget']['groups'][group]['total_http_attempts']
                                   for group in exp.GROUPS))
            for group in exp.GROUPS:
                self.assertEqual(
                    second['groups'][group]['token_ledger']['total_calls'],
                    first_ledger[group])
                self.assertEqual(
                    second['groups'][group]['metrics']['first_pass']['business_passed'], 1)
                self.assertEqual(
                    second['groups'][group]['resume']['prior_ledger_calls'],
                    first_ledger[group])

    def test_resume_replays_schema_failure_after_interrupted_attempt(self):
        class Ledger:
            def completed_calls(self, run_id):
                return [
                    dict(task_id='task', layer='L2', attempt=1,
                         status='INFRASTRUCTURE_ERROR'),
                    dict(task_id='task', layer='L2', attempt=2,
                         status='SCHEMA_ERROR'),
                    dict(task_id='task', layer='L2', attempt=3,
                         call_kind='repair', status='VERIFIED'),
                ]

        self.assertEqual(
            exp._resolve_layer_attempt(Ledger(), 'run', 'task', 'L2', 1,
                                       max_extra_infra_attempts=2), 2)

    def test_token_budget_blocks_http_reservation(self):
        budget = exp.ExperimentBudget(3, arm='C1', token_check=lambda: False)
        with self.assertRaises(base.CallCapReached):
            budget.consume(kind='initial', role_id='L2')
        self.assertEqual(budget.total, 0)

    def test_429_retry_is_counted_and_persistent_429_is_infra_not_reasoning_error(self):
        # One 429 then success: retry counted, task still completes.
        handler, state = _make_handler(gap_first_for_empty=True, rate_limit_times=1)
        with TemporaryDirectory() as tmp:
            summary = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=Path(tmp), tasks_override=[_tiny_task()],
                min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=1,
            )
            self.assertEqual(summary['status'], 'COMPLETED')
            self.assertGreaterEqual(
                sum(g['total_transport_retries'] for g in summary['groups'].values()), 1)
            self.assertEqual(sum(1 for c in state['calls'] if c[1] == 'test:tiny_inc'), len(state['calls']))
            self.assertTrue(any(
                e.get('retry_reason') == 'rate_limit'
                for g in summary['groups'].values() for e in g.get('retry_events', [])))

        # Persistent 429: bounded retry then INFRA_FAILURE (not reasoning error).
        handler2, state2 = _make_handler(always_429=True)
        with TemporaryDirectory() as tmp2:
            summary2 = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler2),
                store_root=Path(tmp2), tasks_override=[_tiny_task()],
                min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=1,
            )
            self.assertEqual(summary2['status'], 'PARTIAL')
            c1 = summary2['groups']['C1']['tasks'][0]
            self.assertEqual(c1['state'], 'STOPPED_INFRA_FAILURE')
            self.assertIs(c1['counts_as_reasoning_error'], False)
            self.assertEqual(c1['failure_category'], 'ENVIRONMENT_INFRASTRUCTURE')
            self.assertEqual(
                summary2['groups']['C1']['infrastructure']['by_kind'].get('rate_limit_429'), 1)
            self.assertTrue(any(
                r.get('status') == 'INFRASTRUCTURE_ERROR'
                for r in summary2['groups']['C1']['ledger_calls']))
            # 1 shared L1 + 2 C1 L2 attempts (original + retry) before stopping.
            self.assertEqual(summary2['groups']['C1']['total_transport_retries'], 1)

    def test_global_call_cap_stops_without_exceeding_limit(self):
        handler, state = _make_handler(gap_first_for_empty=True)
        with TemporaryDirectory() as tmp:
            summary = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=Path(tmp), tasks_override=[_tiny_task()],
                total_call_limit=1, min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=0,
            )
            self.assertEqual(len(state['calls']), 1)
            self.assertEqual(summary['status'], 'PARTIAL')
            self.assertEqual(summary['global_budget']['total'], 1)
            for group in exp.GROUPS:
                self.assertEqual(summary['groups'][group]['tasks'][0]['state'], 'BLOCKED')

    def test_verification_failure_records_verification_gap_and_repair_once(self):
        # Make the mock return a wrong implementation first, then correct via DeepSeek repair.
        calls = {'L3_original': 0, 'repair': 0}

        def handler(request):
            body = json.loads(request.content)
            system = body['messages'][0]['content']
            user = json.loads(body['messages'][1]['content'])
            call_kind = user.get('call_kind')
            role = user['role']['id'] if isinstance(user.get('role'), dict) else user['role']
            proj = user['projection']
            if role == 'L1':
                content = _tiny_l1(proj['node_id'])
            elif role == 'L2':
                is_nl = 'l2_natural_plan' in system
                content = (_structured_plan_for(proj) if not is_nl else {
                    'kind': 'l2_natural_plan', 'schema_version': 'l2_natural_plan_v1',
                    'target': proj['node_id'], 'plan_text': 'return x + 1'})
            elif role == 'L3':
                edit = _l3_edit_for(proj)
                if call_kind == 'repair':
                    calls['repair'] += 1
                    edit['replacement'] = '    return x + 1'
                else:
                    calls['L3_original'] += 1
                    edit['replacement'] = '    return x + 2'  # wrong first pass
                content = edit
            else:
                raise AssertionError(role)
            return httpx.Response(200, json={
                'choices': [{'message': {'content': json.dumps(content, ensure_ascii=False)}}],
                'usage': {'prompt_tokens': 100, 'completion_tokens': 40, 'total_tokens': 140},
            })

        with TemporaryDirectory() as tmp:
            summary = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=Path(tmp), tasks_override=[_tiny_task()],
                min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=0, allow_synthetic_repair=True,
            )
            # Repair is allowed only as synthetic fixture here; in real runs producer.mode='real'.
            c1 = summary['groups']['C1']['tasks'][0]
            self.assertIn(c1['state'], {'COMPLETED', 'BUSINESS_FAILED', 'REPAIR_FAILED'})
            self.assertGreater(summary['groups']['C1']['metrics']['repair']['triggered'], 0)
            self.assertIs(c1['training_eligible'], False)
            if c1['post_repair']['business_pass']:
                self.assertEqual(c1['state'], 'COMPLETED')
            # Verification gap classification is always recorded on failure.
            if not c1['first_pass']['business_pass']:
                classification = c1['l3'].get('verification_gap_classification') or {}
                self.assertEqual(classification.get('category'), gaps.GAP_VERIFICATION_GAP)
                self.assertTrue(classification.get('confirmed_by_runtime'))


    def test_evidence_mode_shared_l1_compensates_once_across_all_groups(self):
        handler, state = _make_handler(gap_first_for_empty=False, l1_example_gap=True)
        task = _tiny_task()
        index = {
            'required_slots': {
                'rows': {'owner': 'L1', 'critical': True, 'source': 'task',
                         'snapshot': 'shared-snap'},
            },
            'slots': {'rows': {'present': True, 'projected': True}},
            'evidence_refs': ['ev-shared-rows'],
        }
        with TemporaryDirectory() as tmp:
            summary = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=Path(tmp), tasks_override=[task],
                min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=0, routing_mode='evidence',
                evidence_index={task['id']: index},
            )
            self.assertEqual(summary['status'], 'COMPLETED')
            self.assertEqual(summary['routing_policy']['mode'], 'evidence')
            self.assertIs(summary['training_eligible'], False)
            l1_calls = [call for call in state['calls'] if call[0] == 'L1']
            # One shared L1 + exactly one shared compensation, reused by C1/C2/NL.
            self.assertEqual(len(l1_calls), 2)
            for group in ('C1', 'C2', 'NL'):
                self.assertEqual(summary['groups'][group]['tasks'][0]['state'], 'COMPLETED')
                self.assertEqual(
                    summary['groups'][group]['metrics']['first_pass']['business_passed'], 1)
            shared_store = Store(Path(tmp) / 'shared-L1')
            decisions = [row for row in shared_store.records('raw')
                         if row.get('kind') == gaps.DECISION_KIND
                         and row.get('event_id')]
            self.assertEqual(
                sum(1 for row in decisions if row.get('compensation_applied')), 1)
            self.assertTrue(any(row.get('event', {}).get('reason') == 'exampleOnly'
                                for row in decisions))
            dumped = canonical(shared_store.records('raw'))
            for case in task['hidden_cases']:
                self.assertNotIn(case['name'], dumped)
            self.assertNotIn('expected_return', dumped)


class InfraResumeTests(unittest.TestCase):
    def test_paused_infra_retries_only_failed_call_on_same_run_id(self):
        state = {'mode': 'fail', 'calls': []}

        def handler(request):
            body = json.loads(request.content)
            system = body['messages'][0]['content']
            user = json.loads(body['messages'][1]['content'])
            role = user['role']['id'] if isinstance(user.get('role'), dict) else user['role']
            proj = user['projection']
            state['calls'].append((role, proj.get('node_id')))
            if role == 'L2' and state['mode'] == 'fail':
                return httpx.Response(429, json={'error': 'rate limited'})
            if role == 'L1':
                content = _tiny_l1(proj['node_id'])
            elif role == 'L2':
                if 'l2_natural_plan' in system:
                    content = {
                        'kind': 'l2_natural_plan', 'schema_version': 'l2_natural_plan_v1',
                        'target': proj['node_id'], 'plan_text': 'return x + 1',
                    }
                else:
                    content = _structured_plan_for(proj)
            elif role == 'L3':
                content = _l3_edit_for(proj)
            else:
                raise AssertionError(role)
            return httpx.Response(200, json={
                'choices': [{'message': {'content': json.dumps(content, ensure_ascii=False)}}],
                'usage': {'prompt_tokens': 100, 'completion_tokens': 40, 'total_tokens': 140},
            })

        with TemporaryDirectory() as tmp:
            first = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=Path(tmp), tasks_override=[_tiny_task()],
                min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=0,
            )
            self.assertEqual(first['status'], 'PARTIAL')
            self.assertEqual(first['stop_reason'], 'infra_pause')
            self.assertEqual(first['groups']['C1']['tasks'][0]['state'],
                             'STOPPED_INFRA_FAILURE')
            # C2/NL were paused before any L2/L3 call.
            self.assertEqual(
                len([c for c in state['calls'] if c[0] in {'L2', 'L3'}]),
                1)
            l1_first = len([c for c in state['calls'] if c[0] == 'L1'])
            self.assertEqual(l1_first, 1)

            # Resume with the school channel recovered, same run_ids/Store.
            state['mode'] = 'ok'
            state['calls'].clear()
            second = exp.run_experiment(
                environ=TEST_ENV, transport=httpx.MockTransport(handler),
                store_root=Path(tmp), tasks_override=[_tiny_task()],
                min_interval_seconds=0, sleep=lambda _: None,
                transport_backoff_seconds=0, rate_limit_backoff_seconds=0,
                max_transport_retries=0,
            )
            self.assertEqual(second['status'], 'COMPLETED')
            # Shared L1 replays (zero HTTP); only the failed C1 L2 call is retried.
            self.assertEqual([c for c in state['calls'] if c[0] == 'L1'], [])
            c1_l2_calls = [c for c in state['calls'] if c[0] == 'L2'
                           and c[1] == 'test:tiny_inc']
            self.assertEqual(len(c1_l2_calls), 3)  # C1 retry + C2 + NL
            self.assertEqual(second['groups']['C1']['metrics']['first_pass']['business_passed'], 1)
            self.assertEqual(second['groups']['C2']['metrics']['first_pass']['business_passed'], 1)
            self.assertEqual(second['groups']['NL']['metrics']['first_pass']['business_passed'], 1)
            self.assertEqual(second['groups']['C1']['tasks'][0]['state'], 'COMPLETED')
            # Ledger keeps both the failed attempt 1 and the targeted attempt 2.
            l2_rows = [r for r in second['groups']['C1']['ledger_calls'] if r['layer'] == 'L2']
            self.assertEqual(sorted(r['attempt'] for r in l2_rows), [1, 2])
            self.assertEqual(
                sorted(r['status'] for r in l2_rows), ['ACCEPTED', 'INFRASTRUCTURE_ERROR'])


class RouteFallbackTests(unittest.TestCase):
    class _Primary:
        provider = 'university'
        model = 'qwen3.8-27b'
        mode = 'real'
        configured = True
        env_status = {'status': 'READY'}
        budget = None
        retry_tracker = None
        retry_events = []
        provider_retries = 0
        rate_limit_retries = 0
        transport_retries = 0

        def __init__(self):
            self.calls = 0

        def propose(self, request):
            self.calls += 1
            raise base.ProviderCallError('provider transport failed')

        def repair(self, *, role_id, response_schema, packet):
            self.calls += 1
            raise base.ProviderCallError('provider HTTP 429')

    class _Fallback:
        provider = 'free-router'
        model = 'qwen3.8-27b'
        configured = True

        def __init__(self):
            self.calls = 0

        def propose(self, request):
            self.calls += 1
            return {'data': '{}', 'transport': 'http', 'usage': None}

        def repair(self, *, role_id, response_schema, packet):
            self.calls += 1
            return {'data': '{}', 'transport': 'http', 'usage': None}

    def test_same_model_free_route_fallback_is_bounded_and_logged(self):
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            primary = self._Primary()
            fallback = self._Fallback()
            wrapper = exp.RouteFallbackProducer(
                primary, fallback, store=store, run_id='run-fallback')
            request = {'role': {'id': 'L2'}, 'projection': {'node_id': NODE}}
            out = wrapper.propose(request)
            self.assertEqual(out['data'], '{}')
            self.assertEqual(primary.calls, 1)
            self.assertEqual(fallback.calls, 1)
            self.assertTrue(wrapper.route_switched)
            self.assertTrue(wrapper.prefer_fallback)
            # Subsequent calls go directly to the free route; primary is not retried.
            wrapper.propose(request)
            self.assertEqual(primary.calls, 1)
            self.assertEqual(fallback.calls, 2)
            wrapper.repair(role_id='L3', response_schema={}, packet={'visible': {
                'projection': {'node_id': NODE}}})
            self.assertEqual(primary.calls, 1)
            self.assertEqual(fallback.calls, 3)
            raw = store.records('raw')
            self.assertTrue(any(r.get('kind') == 'l2-gap-route-switch' for r in raw))
            fallback_records = [r for r in raw if r.get('kind') == 'l2-gap-route-fallback']
            self.assertEqual(len(fallback_records), 3)
            for row in raw:
                if str(row.get('kind', '')).startswith('l2-gap-route-'):
                    self.assertIs(row.get('training_eligible'), False)
                    self.assertNotIn('FREE_LLM_API_KEY', canonical(row))
                    self.assertNotIn('sk-', canonical(row))

    def test_free_route_producer_configuration_uses_same_model_without_secret_leak(self):
        env = dict(TEST_ENV)
        env.update({
            'FREE_LLM_API_KEY': 'sk-FREE_ROUTE_SENTINEL_1234567890',
            'FREE_LLM_BASE_URL': 'http://127.0.0.1:3001/v1',
        })
        producer = exp.FreeRouteRoleProducer(
            environ=env, model='qwen3.8-27b', budget=ablation.AblationBudget(10, arm='C1'))
        self.assertTrue(producer.configured)
        self.assertEqual(producer.provider, 'free-router')
        self.assertEqual(producer.model, 'qwen3.8-27b')
        self.assertEqual(producer._endpoint, 'http://127.0.0.1:3001/v1/chat/completions')
        self.assertNotIn('sk-FREE_ROUTE', canonical(producer.env_status))
        unconfigured = exp.FreeRouteRoleProducer(
            environ=TEST_ENV, model='qwen3.8-27b',
            budget=ablation.AblationBudget(10, arm='C1'))
        self.assertFalse(unconfigured.configured)
        self.assertEqual(unconfigured.env_status['status'], 'BLOCKED')


class EvidenceRoutingEventTests(unittest.TestCase):
    """Work-order B: six-category Event routing, evidence coverage and controller resume."""

    @staticmethod
    def _slot(slot, *, owner='L1', critical=True, source='task', snapshot='snap-1'):
        return {slot: dict(owner=owner, critical=critical, source=source, snapshot=snapshot)}

    def _evidence(self, **changes):
        value = dict(role_id='L1', origin=NODE, node=NODE, resume=NODE,
                     task_specified=True, evidence_refs=['ev-1'])
        value.update(changes)
        return value

    def test_seven_transition_graphs_use_closed_event_payload(self):
        # 1) L1 -> L2 -> L3 -> verify -> END
        ev = gaps.decide_gap(self._evidence(), {'description': 'ready'})
        self.assertEqual(set(ev), set(gaps.EVENT_FIELDS))
        self.assertEqual((ev['to'], ev['category'], ev['reason'], ev['route'], ev['blocked']),
                         ('L2', None, 'ready', 'NEXT', False))
        self.assertEqual(gaps.gap_fingerprint(ev), gaps.gap_fingerprint(copy.deepcopy(ev)))
        changed = copy.deepcopy(ev)
        changed['refs'] = ['ev-other']
        self.assertNotEqual(gaps.gap_fingerprint(ev), gaps.gap_fingerprint(changed))

        # 2) L1 -> L0 cache/read-only tool -> L1 -> L2 (missing binding fact)
        ev = gaps.decide_gap(self._evidence(
            required_slots=self._slot('binding_source', owner='project', source='binding_source'),
            coverage={'binding_source': 'absent'}, can_fetch=True,
        ), {'category': 'INFORMATION', 'description': '缺少 binding 来源'})
        self.assertEqual((ev['to'], ev['category'], ev['reason'], ev['route'], ev['blocked']),
                         ('L0', 'MISSING_FACT', 'bindingSource', 'FETCH', True))

        # 3) L2 -> staged suggestion -> L3 local implementation -> verify
        ev = gaps.decide_gap(self._evidence(
            role_id='L2', no_reusable_primitive=True, catalog_count=0,
            abstain_reason_code='EMPTY_CATALOG', evidence_refs=['ev-2'],
        ), {'category': 'INFORMATION', 'description': '没有可用 Primitive，无法表达'})
        self.assertEqual((ev['to'], ev['category'], ev['reason'], ev['route'], ev['blocked']),
                         ('L3', 'CAPABILITY_GAP', 'noBinding', 'SUGGEST', False))

        # 4) L3 -> L2 replan on contract mismatch
        ev = gaps.decide_gap(self._evidence(
            role_id='L3', verification_status='FAIL', verification_insufficient=True,
            contract_mismatch=True,
        ), {'description': 'contract mismatch'})
        self.assertEqual((ev['to'], ev['category'], ev['reason'], ev['route'], ev['blocked']),
                         ('L2', 'VERIFICATION_GAP', 'contractMismatch', 'REPLAN', True))

        # 5) verification FAIL -> L3 repair
        ev = gaps.decide_gap(self._evidence(
            role_id='L3', verification_status='FAIL', verification_insufficient=True,
        ), {'description': 'counterexample'})
        self.assertEqual((ev['to'], ev['category'], ev['reason'], ev['route'], ev['blocked']),
                         ('L3', 'VERIFICATION_GAP', 'counterexample', 'REPAIR', True))

        # 6) L1 -> L0 -> user decision -> L1; no project authority can answer
        ev = gaps.decide_gap(self._evidence(
            required_slots=self._slot('deletePolicy', owner='user', source='user_decision'),
            coverage={'deletePolicy': 'absent'}, can_fetch=False,
        ), {'category': 'CONTRACT', 'description': '删除策略需用户决定'})
        self.assertEqual((ev['to'], ev['category'], ev['reason'], ev['route'], ev['blocked']),
                         ('L0', 'MISSING_REQUIREMENT', 'missingRequirement', 'ASK', True))

        # 7) timeout -> Runtime idempotent lookup -> retry or STOP
        ev = gaps.decide_gap(self._evidence(runtime_error=dict(
            kind='infra_transport', error_type='TimeoutError', message='timeout', transient=True,
        ), evidence_refs=['ev-timeout']), {'description': 'timeout'})
        self.assertEqual((ev['to'], ev['category'], ev['reason'], ev['route'], ev['blocked']),
                         ('Runtime', 'INFRA_FAILURE', 'timeout', 'RETRY', True))
        self.assertIn(ev['category'], (None,) + gaps.GAP_CATEGORIES_SIX)
        self.assertTrue(ev['refs'])

    def test_field_without_example_binding_projection_frozen_table_permission_and_three_splits(self):
        gathered = gaps.gather_runtime_evidence(
            role_id='L1', projection=_projection(), l1_content=_l1_message(holes=[{
                'id': 'H1', 'kind': 'implementation', 'description': 'rows 示例缺失',
                'question': '请提供 rows 示例', 'blocking': True,
            }]),
            evidence_index=dict(
                required_slots=self._slot('rows'),
                slots={'rows': dict(present=True, projected=True)},
                evidence_refs=['ev-rows'],
            ),
        )
        self.assertTrue(gathered['task_specified'])
        self.assertEqual(gathered['claimed_holes'][0]['id'], 'H1')
        self.assertEqual(gathered['coverage'], {'rows': 'present'})
        self.assertEqual(gathered['required_slots']['rows']['owner'], 'L1')
        self.assertEqual(gathered['required_slots']['rows']['snapshot'], 'snap-1')

        # Field present, only example absent: model correction, never MISSING_REQUIREMENT.
        ev = gaps.decide_gap(gathered, {'category': 'CONTRACT', 'description': '缺少 rows 示例'})
        self.assertIsNone(ev['category'])
        self.assertEqual(ev['reason'], 'exampleOnly')
        self.assertNotIn(ev['route'], {'ASK', 'STOP'})
        self.assertNotEqual(ev['category'], gaps.GAP_MISSING_REQUIREMENT)

        # No trusted evidence of absence: blocking hole must not infer requirement missing.
        no_evidence = gaps.gather_runtime_evidence(
            projection=_projection(), l1_content=_l1_message(holes=[{
                'id': 'H1', 'kind': 'contract', 'description': '缺少需求', 'blocking': True,
            }]),
        )
        ev = gaps.decide_gap(no_evidence, {'category': 'CONTRACT', 'description': '缺少需求'})
        self.assertNotEqual(ev['category'], gaps.GAP_MISSING_REQUIREMENT)
        self.assertIsNone(ev['category'])

        # Missing binding source -> MISSING_FACT/FETCH.
        ev = gaps.decide_gap(self._evidence(
            required_slots=self._slot('binding_source', owner='project', source='binding_source'),
            coverage={'binding_source': 'absent'}, can_fetch=True,
        ), {'description': '缺少 binding 来源'})
        self.assertEqual((ev['category'], ev['reason'], ev['route']),
                         ('MISSING_FACT', 'bindingSource', 'FETCH'))

        # Complete source exists but projection omitted it -> re-project, not user ask.
        ev = gaps.decide_gap(self._evidence(
            required_slots=self._slot('rows'), coverage={'rows': 'omitted'},
        ), {'description': '缺少 rows'})
        self.assertIsNone(ev['category'])
        self.assertEqual(ev['reason'], 'projectionOmitted')
        self.assertEqual(ev['route'], 'NEXT')

        # Frozen exclusion table absent -> MISSING_FACT/FETCH.
        ev = gaps.decide_gap(self._evidence(
            required_slots=self._slot('exclusion_table', owner='project', source='frozen_table'),
            coverage={'exclusion_table': 'absent'}, can_fetch=True,
        ), {'description': '缺少冻结表'})
        self.assertEqual((ev['category'], ev['reason'], ev['route']),
                         ('MISSING_FACT', 'frozenTable', 'FETCH'))

        # Permission conflict freezes the branch and uses an existing category only.
        ev = gaps.decide_gap(self._evidence(conflicts=[dict(
            kind='permission', slot='tool', sources=['allow', 'deny'], evidence_refs=['ev-conflict'],
        )], evidence_refs=['ev-conflict']), {'description': '继续'})
        self.assertIn(ev['category'], gaps.GAP_CATEGORIES_SIX)
        self.assertEqual(ev['route'], 'STOP')
        self.assertTrue(ev['blocked'])
        self.assertEqual(ev['reason'], 'permissionConflict')

        # §12.2 three-way split: missing tool vs missing fact vs mapping out of domain.
        tool_gap = gaps.decide_gap(self._evidence(
            required_slots=self._slot('api_field', owner='project'),
            coverage={'api_field': 'absent'}, tool_required=True, tool_available=False,
        ), {'description': '缺少工具获取字段'})
        self.assertEqual(tool_gap['category'], gaps.GAP_CAPABILITY_GAP)
        self.assertEqual(tool_gap['reason'], 'missingTool')
        self.assertNotEqual(tool_gap['category'], gaps.GAP_MISSING_REQUIREMENT)

        fact_gap = gaps.decide_gap(self._evidence(
            required_slots=self._slot('api_field', owner='project'),
            coverage={'api_field': 'absent'}, can_fetch=True,
        ), {'description': '缺少项目事实'})
        self.assertEqual(fact_gap['category'], gaps.GAP_MISSING_FACT)

        mapping_gap = gaps.decide_gap(self._evidence(
            role_id='L2', mapping_out_of_domain=True,
        ), {'description': '映射超域'})
        self.assertEqual(mapping_gap['category'], gaps.GAP_CAPABILITY_GAP)
        self.assertEqual(mapping_gap['reason'], 'mappingOutOfDomain')
        self.assertNotEqual(mapping_gap['category'], gaps.GAP_MISSING_REQUIREMENT)

    def test_controller_restart_resume_budget_and_late_timeout_response(self):
        correction = gaps.decide_gap(self._evidence(
            required_slots=self._slot('rows'), coverage={'rows': 'present'},
            evidence_refs=['ev-restart'],
        ), {'description': '缺少 rows 示例'})
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            first = gaps.GapCompensationController(
                store=store, run_id='run-restart', node_id=NODE,
                max_compensations=1, max_total_compensations=1, duplicate_threshold=99)
            observed = first.observe(decision=correction, ledger=store, slot='rows')
            self.assertEqual(observed['terminal_state'], gaps.TERMINAL_CONTINUE)
            self.assertEqual(first.compensation_count, 1)
            event_id = observed['event_id']

            second = gaps.GapCompensationController(
                store=store, run_id='run-restart', node_id=NODE,
                max_compensations=1, max_total_compensations=1, duplicate_threshold=2)
            self.assertEqual(second.compensation_count, 1)
            self.assertGreaterEqual(second.summary()['restored_event_decisions'], 1)
            resumed = second.resume(event_id, ['ev-restart'])
            self.assertTrue(resumed['resumed_from_persisted'])
            self.assertFalse(resumed['budget_charged'])
            self.assertEqual(resumed['compensations_used'], 1)
            self.assertEqual(second.compensation_count, 1)
            again = second.observe(decision=correction, ledger=store, slot='rows')
            self.assertEqual(again['terminal_state'], gaps.TERMINAL_STOPPED_DUPLICATE_GAP)
            self.assertEqual(second.compensation_count, 1)

            # Budget boundaries are exact.
            empty_call = gaps.GapCompensationController(max_calls=0, max_compensations=1)
            self.assertEqual(empty_call.observe(decision=correction)['terminal_state'],
                             gaps.TERMINAL_STOPPED_CALL_BUDGET)
            empty_token = gaps.GapCompensationController(max_tokens=0, max_compensations=1)
            self.assertEqual(empty_token.observe(decision=correction)['terminal_state'],
                             gaps.TERMINAL_STOPPED_TOKEN_BUDGET)
            no_comp = gaps.GapCompensationController(max_compensations=0,
                                                      max_total_compensations=0)
            self.assertEqual(no_comp.observe(decision=correction)['terminal_state'],
                             gaps.TERMINAL_STOPPED_MAX_COMPENSATIONS)
            one_comp = gaps.GapCompensationController(max_compensations=1,
                                                      max_total_compensations=1,
                                                      duplicate_threshold=99)
            self.assertEqual(one_comp.observe(decision=correction)['terminal_state'],
                             gaps.TERMINAL_CONTINUE)
            second_event = gaps.decide_gap(self._evidence(
                required_slots=self._slot('rows'), coverage={'rows': 'present'},
                evidence_refs=['ev-second'],
            ), {'description': '缺少 rows 示例'})
            self.assertEqual(one_comp.observe(decision=second_event)['terminal_state'],
                             gaps.TERMINAL_STOPPED_MAX_COMPENSATIONS)
            self.assertEqual(one_comp.compensation_count, 1)

        # Timeout first, then a late persisted response arrives: resume returns it
        # without another retry or budget unit.
        timeout = gaps.decide_gap(self._evidence(runtime_error=dict(
            kind='infra_transport', error_type='TimeoutError', message='timeout', transient=True,
        ), evidence_refs=['ev-timeout-2']), {'description': 'timeout'})
        ledger = {'results': {}}
        ctrl = gaps.GapCompensationController(max_infra_retries=2, ledger=ledger)
        timed_out = ctrl.observe(decision=timeout, ledger=ledger)
        self.assertEqual(timed_out['terminal_state'], gaps.TERMINAL_RETRY_INFRA_FAILURE)
        self.assertEqual(ctrl.infra_retries, 1)
        ledger['results'][timed_out['event_id']] = dict(
            event_id=timed_out['event_id'], status='COMPLETED', late_response=True,
            result={'ok': True}, training_eligible=False,
        )
        late = ctrl.resume(timed_out['event_id'], ['ev-timeout-2'])
        self.assertTrue(late['late_response'])
        self.assertFalse(late['budget_charged'])
        self.assertEqual(ctrl.infra_retries, 1)
