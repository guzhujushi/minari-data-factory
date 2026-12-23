"""Offline acceptance for df-l2-lightweight-plan.

Covers the three scoped deliverables without network/real model calls:
1. closed ``l2_behavior_plan_v1`` schema + local ID / external source checks;
2. capability cold-start through ``primitive_suggestion``/``stage_suggestion``
   and ``ingest`` with L3 local implementation and post-verification feedback;
3. behavior-family/variant sidecar without changing the frozen Primitive wire
   schema, catalog or promotion gates.
"""
import copy
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from jsonschema import Draft202012Validator

from behavior_proto.primitive import CATALOG
from data_factory import l2_behavior_plan as bp
from data_factory import layered_harness as layered
from data_factory import lightweight as lw
from data_factory.common.schema import digest
from data_factory.common.storage import Store
from data_factory.contamination import ExclusionTable
from data_factory.primitive_ingest import TrustedProgram, ingest, promote
from data_factory.primitive_variants import (
    SIDECAR_SCHEMA,
    attach_candidate_sidecar,
    build_family_sidecar,
    family_sidecars,
    sidecar_schema,
    stage_variant_candidate,
    validate_sidecar,
)
from data_factory.retrieval_v012 import PrimitiveCandidateProjector
from data_factory.teacher_schema import bir_body

NODE = 'node-1'
INT = {'builtin': 'int'}
LIST_INT = {'list': INT}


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


def _proposal(name='collection.remove_preserve_order', **changes):
    value = {
        'kind': 'primitive_suggestion',
        'name': name,
        'needed_function': 'Remove target from an integer list preserving order',
        'use_case': 'Reusable local removal behavior',
        'inputs': [LIST_INT, INT],
        'output': LIST_INT,
        'requires': ['target occurs at most once'],
        'ensures': ['target absent', 'order preserved'],
        'effects': [],
        'applicability': 'flat integer list',
        'gap_reason': 'No authorized primitive satisfies this behavior',
        'possible_providers': ['local L3 implementation'],
        'validation_plan': 'Unit and boundary tests for removal and order',
        'related_task': NODE,
        'related_failures': [],
    }
    value.update(changes)
    return value


def _obligation_step(proposal_name='collection.remove_preserve_order', **changes):
    value = {
        'id': 'remove',
        'kind': 'implementation_obligation',
        'proposal_ref': 'proposal:' + proposal_name,
        'inputs': ['fn:demo/sym:items', 'fn:demo/sym:target'],
        'output': 'result',
        'constraints': ['preserve item order'],
        'allowed_effects': [],
        'verification_obligations': ['result contains all original items except target in order'],
    }
    value.update(changes)
    return value


def _plan(proposal=None, *, steps=None, **changes):
    proposal = proposal or _proposal()
    value = {
        'kind': 'l2_behavior_plan',
        'schema_version': 'l2_behavior_plan_v1',
        'target': NODE,
        'goal_ref': 'L1:goal',
        'contract_ref': 'L1:contract',
        'steps': steps if steps is not None else [_obligation_step(proposal['name'])],
        'proposals': [proposal],
        'return': 'result',
    }
    value.update(changes)
    return value


def _l2_projection(*, primitives=(), l1=None, primitive_projection=None, target=NODE):
    symbols = ['fn:demo/sym:items', 'fn:demo/sym:target']
    value = {
        'node_id': target,
        'task': 'Remove target from items while preserving order.',
        'bcs': {'function': 'demo', 'symbols': symbols},
        'primitives': list(primitives),
        'symbol_scope': layered.external_symbol_scope(symbols, evidence='task_signature'),
    }
    if l1 is not None:
        value['upstream'] = {'from_role': 'L1', 'message': l1}
    if primitive_projection is not None:
        value['primitive_projection'] = primitive_projection
    return value


class StubExecutor:
    name = 'stub-lightweight'

    def __init__(self, catalog, providers, contracts):
        self.catalog = copy.deepcopy(catalog)
        self.providers = copy.deepcopy(providers)
        self.contracts = copy.deepcopy(contracts)
        self.snapshot = {'fixture': True}

    def bind(self, node, identifier):
        contract = self.contracts.get(node)
        if not isinstance(contract, dict):
            return dict(status='UNKNOWN', reason='operator input contract/exact domain is unavailable')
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


def _projection_with_candidate(*, variant_id='preserve_order'):
    executor = StubExecutor(_catalog_clean(variant_id), _provider_clean(), _contract_clean())
    projected = PrimitiveCandidateProjector(executor, top_k=5, max_chars=32000).project(
        task_node=NODE, query='clean integer list', task={'description': 'clean integer list'})
    return _l2_projection(primitives=['demo.clean'], l1=_l1_message(),
                          primitive_projection=projected)


class BehaviorPlanSchemaTests(unittest.TestCase):
    def test_schema_is_closed_coexists_with_frozen_bir_and_reports_no_formal_pass(self):
        before_bir = digest(bir_body(['fn:demo/sym:items', 'fn:demo/sym:target']))
        before_catalog = digest(CATALOG)
        projection = _l2_projection(l1=_l1_message())
        Draft202012Validator.check_schema(bp.behavior_plan_schema())
        document = layered.role_output_schema('L2', projection=projection)
        Draft202012Validator.check_schema(document)
        kinds = [branch['properties']['kind'].get('const') for branch in document['oneOf']]
        self.assertEqual(kinds, ['bir_body', 'l2_primitive_bind', 'l2_primitive_plan',
                                 'l2_behavior_plan', 'l2_need_context'])

        plan = _plan()
        self.assertEqual(layered.validate_role_output('L2', plan, projection=projection), plan)
        self.assertEqual(layered.validate_role_output('L2', plan), plan)
        report = bp.behavior_plan_validation_report(plan, projection=projection)
        self.assertEqual(report['structural_validation'], 'PASS')
        self.assertEqual(report['reference_validation'], 'PASS')
        self.assertEqual(report['formal_proof'], 'NOT_APPLIED')
        self.assertIs(report['formal_pass'], False)
        self.assertIs(report['execution_verified'], False)
        self.assertIs(report['binding_authorized'], False)
        self.assertIs(report['training_eligible'], False)

        # Closed boundary: extra field is rejected; frozen BIR/catalog are unchanged.
        extra = copy.deepcopy(plan)
        extra['approved'] = True
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', extra, projection=projection)
        self.assertEqual(digest(bir_body(['fn:demo/sym:items', 'fn:demo/sym:target'])), before_bir)
        self.assertEqual(digest(CATALOG), before_catalog)

        # Existing strict BIR branch still validates over the same projection.
        bir = {
            'kind': 'bir_body', 'candidate_id': 'c1', 'target': NODE, 'function': 'demo',
            'body': [{'op': 'return', 'value': {'ref': 'fn:demo/sym:items'}}],
        }
        self.assertEqual(layered.validate_role_output('L2', bir, projection=projection), bir)

    def test_local_ids_and_external_symbol_evidence(self):
        projection = _l2_projection(l1=_l1_message())
        plan = _plan(steps=[
            {'id': 'scan', 'kind': 'implementation_obligation',
             'proposal_ref': 'proposal:collection.remove_preserve_order',
             'inputs': ['fn:demo/sym:items', 'target'], 'output': 'kept',
             'constraints': ['keep order'], 'allowed_effects': [],
             'verification_obligations': ['no target remains']},
            {'id': 'merge', 'kind': 'implementation_obligation',
             'proposal_ref': 'proposal:collection.remove_preserve_order',
             'inputs': ['kept', 'fn:demo/sym:target'], 'output': 'result',
             'constraints': ['preserve order'], 'allowed_effects': [],
             'verification_obligations': ['result equals kept'],
             'depends_on': ['scan'], 'control': {'kind': 'sequence'}},
        ])
        self.assertEqual(layered.validate_role_output('L2', plan, projection=projection), plan)

        # Unknown external ref with no BCS/signature evidence is rejected.
        bad_external = copy.deepcopy(plan)
        bad_external['steps'][0]['inputs'] = ['fn:demo/sym:ghost']
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', bad_external, projection=projection)

        # Local output cannot shadow an external symbol.
        shadow = copy.deepcopy(plan)
        shadow['steps'][1]['output'] = 'fn:demo/sym:target'
        shadow['return'] = 'fn:demo/sym:target'
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', shadow, projection=projection)

        # Forward reference, duplicate output and step-id-as-input are rejected.
        forward = copy.deepcopy(plan)
        forward['steps'][0]['inputs'] = ['kept']
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', forward, projection=projection)
        duplicate_output = copy.deepcopy(plan)
        duplicate_output['steps'][1]['output'] = 'kept'
        duplicate_output['return'] = 'result'
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', duplicate_output, projection=projection)
        step_ref = copy.deepcopy(plan)
        step_ref['steps'][1]['inputs'] = ['scan']
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', step_ref, projection=projection)

        # Dependency cycle is rejected as a cycle, not silently ordered away.
        cyclic = copy.deepcopy(plan)
        cyclic['steps'][0]['inputs'] = ['result']
        cyclic['steps'][1]['inputs'] = ['kept']
        with self.assertRaisesRegex(ValueError, 'cycle'):
            layered.validate_role_output('L2', cyclic, projection=projection)

    def test_primitive_authorization_revision_variant_and_contract_checks(self):
        projection = _projection_with_candidate(variant_id='preserve_order')
        layered.validate_role_projection('L2', projection)
        clean_step = {
            'id': 'clean', 'kind': 'primitive_ref', 'primitive_id': 'demo.clean',
            'revision': 1, 'inputs': ['fn:demo/sym:items'], 'output': 'cleaned',
            'state': {'dedupe': True}, 'variant': {'variant_id': 'preserve_order'},
        }
        obligation = _obligation_step(inputs=['cleaned', 'fn:demo/sym:target'])
        plan = _plan(steps=[clean_step, obligation])
        self.assertEqual(layered.validate_role_output('L2', plan, projection=projection), plan)

        # Wrong revision against the projected candidate is rejected (version/state drift).
        wrong_revision = copy.deepcopy(plan)
        wrong_revision['steps'][0]['revision'] = 2
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', wrong_revision, projection=projection)

        # Wrong variant against the projected candidate is rejected.
        wrong_variant = copy.deepcopy(plan)
        wrong_variant['steps'][0]['variant']['variant_id'] = 'unordered'
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', wrong_variant, projection=projection)

        # A primitive absent from the authorized list (even if some projection
        # data mentions it) cannot be adopted.
        unauthorized = copy.deepcopy(plan)
        unauthorized['steps'][0]['primitive_id'] = 'demo.not_authorized'
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', unauthorized, projection=projection)

        # Strict BIR still rejects locally introduced symbols.
        local_bir = {
            'kind': 'bir_body', 'candidate_id': 'c1', 'target': NODE, 'function': 'demo',
            'body': [{'op': 'return', 'value': {'ref': 'local:scratch'}}],
        }
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', local_bir, projection=projection)

    def test_goal_contract_fidelity_and_blocking_requirements_stop(self):
        blocked_l1 = _l1_message(holes=[{
            'id': 'H1', 'kind': 'decision',
            'description': 'Ordering requirement is missing',
            'question': 'Must removal preserve order?', 'blocking': True,
        }])
        projection = _l2_projection(l1=blocked_l1)
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', _plan(), projection=projection)

        # A blocking gap belongs to l2_need_context, not to a continuing plan.
        blocking_gap_plan = _plan(gaps=[{
            'id': 'g1', 'description': 'Missing user requirement', 'blocking': True,
        }])
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', blocking_gap_plan,
                                         projection=_l2_projection(l1=_l1_message()))

        # Missing or non-L1 goal/contract references are rejected when upstream exists.
        missing_goal = _plan(goal_ref='unknown')
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', missing_goal,
                                         projection=_l2_projection(l1=_l1_message()))
        missing_contract = _plan(contract_ref='other')
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', missing_contract,
                                         projection=_l2_projection(l1=_l1_message()))

        # The existing explicit gap branch still validates and remains a gap.
        valid_gap = {
            'kind': 'l2_need_context', 'target': NODE, 'status': 'NEED_CONTEXT',
            'gap': {'category': 'CONTRACT', 'description': 'Ordering requirement is missing',
                    'missing': ['order requirement'], 'needed_from': 'L1'},
        }
        layered.validate_role_output(
            'L2', valid_gap, projection=_l2_projection(l1=_l1_message()))
        self.assertTrue(layered.is_gap_output('L2', valid_gap))

    def test_proposal_links_and_closed_primitive_suggestion_shape(self):
        projection = _l2_projection(l1=_l1_message())
        plan = _plan()
        self.assertEqual(layered.validate_role_output('L2', plan, projection=projection), plan)

        # Unknown proposal reference is rejected.
        missing_proposal = _plan(steps=[_obligation_step('missing')])
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', missing_proposal, projection=projection)

        # Proposal must target the current plan target and remain a closed suggestion.
        wrong_task = copy.deepcopy(plan)
        wrong_task['proposals'][0]['related_task'] = 'other-node'
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', wrong_task, projection=projection)
        extra = copy.deepcopy(plan)
        extra['proposals'][0]['installed'] = True
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', extra, projection=projection)


class CapabilityColdStartTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'store')
        self.before_catalog = copy.deepcopy(CATALOG)

    def tearDown(self):
        self.assertEqual(CATALOG, self.before_catalog)

    def test_empty_library_plan_stages_suggestions_without_binding_or_promotion(self):
        projection = _l2_projection(primitives=(), l1=_l1_message())
        plan = _plan()
        self.assertEqual(layered.validate_role_output('L2', plan, projection=projection), plan)
        outcomes = bp.stage_plan_proposals(
            self.store, plan, projection=projection, scope='run-empty',
            occurrence_id='attempt-1', visible={'nodes': {NODE: {}}},
            trajectory_id='traj-empty')
        self.assertEqual(len(outcomes), 1)
        outcome = outcomes[0]
        self.assertEqual(outcome['state'], 'Candidate')
        self.assertIs(outcome['stored'], True)
        self.assertEqual(outcome['approval'], 'pending')
        self.assertIs(outcome['available_for_bind'], False)
        self.assertIs(outcome['installed'], False)
        self.assertIs(outcome['formal_pass'], False)
        self.assertIs(outcome['training_eligible'], False)
        self.assertEqual(outcome['task_id'], NODE)
        self.assertEqual(outcome['proposal_ref'],
                         'proposal:collection.remove_preserve_order')
        self.assertEqual(outcome['suggestion_ref'], self.store.artifact(plan['proposals'][0]))
        self.assertEqual(len(self.store.records('primitives')), 1)
        self.assertEqual(self.store.records('primitive_promotions'), [])

        links = [row for row in self.store.records('raw')
                 if row.get('kind') == bp.PLAN_SUGGESTION_LINK_KIND]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]['plan_digest'], digest(plan))
        self.assertEqual(links[0]['proposal_ref'], 'proposal:collection.remove_preserve_order')
        self.assertIs(links[0]['available_for_bind'], False)
        self.assertIs(links[0]['training_eligible'], False)

        # Same occurrence is idempotent: no duplicate candidate or link.
        again = bp.stage_plan_proposals(
            self.store, plan, projection=projection, scope='run-empty',
            occurrence_id='attempt-1', visible={'nodes': {NODE: {}}},
            trajectory_id='traj-empty')
        self.assertEqual(again[0]['candidate_id'], outcome['candidate_id'])
        self.assertEqual(len(self.store.records('primitives')), 1)
        self.assertEqual(len([row for row in self.store.records('raw')
                              if row.get('kind') == bp.PLAN_SUGGESTION_LINK_KIND]), 1)

        # A visible scope other than the plan target cannot stage this proposal.
        with self.assertRaises(PermissionError):
            bp.stage_plan_proposals(
                self.store, plan, projection=projection, scope='run-other',
                occurrence_id='attempt-other', visible={'nodes': {'other-node': {}}})

    def test_unsupported_proposal_signature_stays_pending_suggestion(self):
        proposal = _proposal(
            name='collection.money_remove',
            needed_function='Remove money value preserving precision',
            inputs=[{'proposed_type': 'list[Decimal]'}],
            output={'proposed_type': 'Decimal money'})
        projection = _l2_projection(primitives=(), l1=_l1_message())
        plan = _plan(proposal)
        outcomes = bp.stage_plan_proposals(
            self.store, plan, projection=projection, scope='run-unsupported',
            occurrence_id='attempt-1', visible={'nodes': {NODE: {}}})
        outcome = outcomes[0]
        self.assertEqual(outcome['state'], 'Suggestion')
        self.assertIs(outcome['stored'], False)
        self.assertIsNone(outcome['candidate_id'])
        self.assertIs(outcome['available_for_bind'], False)
        self.assertIs(outcome['training_eligible'], False)
        # No type narrowing or forged formal success.
        self.assertEqual(outcome['proposal_digest'], digest(plan['proposals'][0]))
        self.assertEqual(plan['proposals'][0]['output'], {'proposed_type': 'Decimal money'})
        self.assertEqual(self.store.records('primitives'), [])
        prior = self.store.get('raw', 'teacher-suggestion:' + outcome['capability_id'])
        self.assertEqual(prior['ingest']['state'], 'Suggestion')
        self.assertIs(prior['ingest']['stored'], False)

        # Post-verification ingestion of an unsupported prospective signature
        # likewise stays a suggestion instead of narrowing or forging a type.
        edit = {
            'kind': 'l3_local_edit', 'target': NODE, 'path': 'src/demo.py', 'mode': 'patch',
            'start_line': 2, 'end_line': 2, 'original': '    return x',
            'replacement': '    return x',
        }
        passed = {'status': 'PASS', 'stage': 'business', 'test_result': {'cases': [
            {'name': 'smoke', 'status': 'PASS'}]}, 'training_eligible': False}
        recorded = bp.record_verified_local_implementation(
            self.store, plan, l3_message=edit, verification=passed,
            suggestion_outcomes=outcomes, source={'path': 'src/demo.py'},
            reuse_value={'assessed': True, 'has_reuse_value': True,
                         'scope': 'task_local_pending_review',
                         'rationale': 'Unsupported proposal still needs review evidence.'},
            task_id=NODE, trajectory_id='traj-unsupported')
        self.assertIs(recorded['recorded'], True)
        self.assertEqual(recorded['candidate_records'][0]['state'], 'Suggestion')
        self.assertIs(recorded['candidate_records'][0]['stored'], False)
        self.assertEqual(plan['proposals'][0]['output'], {'proposed_type': 'Decimal money'})
        # The diagnostic is preserved and no formal success is claimed.
        self.assertIn('diagnostic', self.store.get(
            'raw', 'teacher-suggestion:' + outcome['capability_id'])['ingest'])

    def test_plan_reaches_l3_local_implementation_then_records_candidate_feedback(self):
        source = 'def remove_item(items, target):\n    return items  # TODO\n'
        snapshot = layered.L3PatchSnapshot({'src/demo.py': source})
        l3_edit = {
            'kind': 'l3_local_edit', 'target': NODE, 'path': 'src/demo.py', 'mode': 'fim',
            'start_line': 2, 'end_line': 2, 'prefix': '    return ',
            'suffix': '  # TODO',
            'replacement': '[item for item in items if item != target]',
            'base_hash': snapshot.base_hash,
        }
        expected_text = ('def remove_item(items, target):\n'
                         '    return [item for item in items if item != target]  # TODO\n')
        seen = {}

        def check_fim(root, context):
            seen['text'] = (root / 'src/demo.py').read_text(encoding='utf-8')
            return seen['text'] == expected_text

        producer = ScriptedDemoModel([_l1_message(), _plan(), l3_edit])
        runtime = layered.LayeredRuntime(producer, store=self.store)
        l1_message = runtime.invoke(
            'L1', dict(node_id=NODE, task='Implement remove_item',
                       constraints=['bounded local edit'], context=source),
            trajectory_id='traj-cold', invocation_id='inv-l1')
        l2_projection = runtime.handoff(
            l1_message, 'L2', local_projection=_l2_projection(),
            trajectory_id='traj-cold')
        l2_message = runtime.invoke(
            'L2', l2_projection, trajectory_id='traj-cold', invocation_id='inv-l2')
        self.assertEqual(l2_message['content']['kind'], 'l2_behavior_plan')

        staged = runtime.stage_behavior_plan_proposals(
            l2_message, trajectory_id='traj-cold')
        self.assertEqual(len(staged), 1)
        self.assertFalse(staged[0]['available_for_bind'])
        self.assertEqual(self.store.records('primitive_promotions'), [])

        l3_projection = runtime.handoff(
            l2_message, 'L3',
            local_projection=dict(node_id=NODE, task='Apply bounded local patch',
                                  path='src/demo.py', region={'start_line': 1, 'end_line': 2},
                                  base_hash=snapshot.base_hash),
            trajectory_id='traj-cold')
        self.assertEqual(l3_projection['upstream']['message']['kind'], 'l2_behavior_plan')
        l3_message = runtime.invoke(
            'L3', l3_projection, trajectory_id='traj-cold', invocation_id='inv-l3')
        runner = layered.FixtureTestRunner({'fim_removes_target': check_fim})
        verification = runtime.verify_l3(
            l3_message, snapshot, test_runner=runner, projection=l3_projection,
            trajectory_id='traj-cold', attempt_id='verify-cold')
        self.assertEqual(verification['status'], 'PASS')
        self.assertEqual(seen['text'], expected_text)

        source_ref = {
            'repo': 'local/demo', 'commit': 'a' * 40, 'path': 'src/demo.py',
            'sha256': digest(source), 'line': 1, 'end_line': 2,
            'git_blob': 'c' * 40,
        }
        recorded = bp.record_verified_local_implementation(
            self.store, l2_message['content'], l3_message=l3_message,
            verification=verification, suggestion_outcomes=staged,
            source={'path': 'src/demo.py', 'base_hash': snapshot.base_hash,
                    'source_refs': [source_ref]},
            reuse_value={'assessed': True, 'has_reuse_value': True,
                         'scope': 'task_local_pending_review',
                         'rationale': 'Post-verification local edit for review only.'},
            task_id=NODE, trajectory_id='traj-cold')
        self.assertIs(recorded['recorded'], True)
        self.assertIs(recorded['promoted'], False)
        self.assertIs(recorded['installed'], False)
        self.assertIs(recorded['binding_authorized'], False)
        self.assertEqual(len(recorded['candidate_records']), 1)
        record = recorded['candidate_records'][0]
        self.assertEqual(record['state'], 'Candidate')
        self.assertIs(record['stored'], True)
        self.assertIs(record['available_for_bind'], False)
        self.assertIs(record['formal_verification'], False)

        evidence = self.store.read(record['evidence_ref'])
        self.assertEqual(evidence['kind'], 'l2-local-implementation-evidence')
        self.assertEqual(evidence['proposal_ref'], 'proposal:collection.remove_preserve_order')
        self.assertEqual(evidence['suggestion_ref'], staged[0]['suggestion_ref'])
        self.assertEqual(evidence['fim_diff']['mode'], 'fim')
        self.assertEqual(evidence['implementation']['mode'], 'fim')
        self.assertEqual(evidence['verification']['status'], 'PASS')
        self.assertEqual(evidence['verification']['formal_primitive_certification'], 'NOT_APPLIED')
        self.assertEqual(evidence['source_refs'], [source_ref])
        self.assertEqual(evidence['source_provenance']['status'], 'COMPLETE_CP')
        self.assertIs(evidence['independent_evidence'], False)
        self.assertEqual(evidence['verification_scope'], 'whole_task_patch_context_only')
        self.assertIs(evidence['promotion_eligible'], False)
        self.assertIs(record['promotion_eligible'], False)
        self.assertIs(evidence['training_eligible'], False)
        self.assertIs(evidence['available_for_bind'], False)
        self.assertIs(evidence['formal_verification'], False)

        links = [row for row in self.store.records('raw')
                 if row.get('kind') == 'l2-local-implementation-candidate']
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]['evidence_ref'], record['evidence_ref'])
        self.assertEqual(links[0]['suggestion_ref'], staged[0]['suggestion_ref'])
        self.assertEqual(links[0]['candidate_id'], record['candidate_id'])
        self.assertEqual(self.store.records('primitive_promotions'), [])

    def test_non_pass_or_missing_requirement_does_not_create_candidate(self):
        projection = _l2_projection(primitives=(), l1=_l1_message())
        plan = _plan()
        outcomes = bp.stage_plan_proposals(
            self.store, plan, projection=projection, scope='run-fail',
            occurrence_id='attempt-1', visible={'nodes': {NODE: {}}})
        edit = {
            'kind': 'l3_local_edit', 'target': NODE, 'path': 'src/demo.py', 'mode': 'patch',
            'start_line': 2, 'end_line': 2, 'original': '    return items',
            'replacement': '    return items[:]',
        }
        failed = {'status': 'FAIL', 'stage': 'business', 'test_result': {'cases': [
            {'name': 'order', 'status': 'FAIL'}]}, 'training_eligible': False}
        result = bp.record_verified_local_implementation(
            self.store, plan, l3_message=edit, verification=failed,
            suggestion_outcomes=outcomes, source={'path': 'src/demo.py'})
        self.assertIs(result['recorded'], False)
        self.assertEqual(result['reason'], 'verification_not_pass')
        self.assertEqual([row['candidate_id'] for row in self.store.records('primitives')],
                         [outcomes[0]['candidate_id']])
        # Suggestion Candidate already existed once; no second post-verification candidate.
        self.assertEqual([row for row in self.store.records('raw')
                          if row.get('kind') == 'l2-local-implementation-candidate'], [])

        # Upstream blocking requirement still stops before a plan can be emitted.
        blocked = _l2_projection(l1=_l1_message(holes=[{
            'id': 'H1', 'kind': 'decision', 'description': 'Missing requirement',
            'question': 'Is order required?', 'blocking': True,
        }]))
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', plan, projection=blocked)
        # The explicit gap branch remains the proper stop route.
        gap = {'kind': 'l2_need_context', 'target': NODE, 'status': 'NEED_CONTEXT',
               'gap': {'category': 'CONTRACT', 'description': 'Is order required?',
                       'missing': ['order requirement'], 'needed_from': 'L1'}}
        self.assertEqual(layered.validate_role_output('L2', gap, projection=blocked), gap)


class ExpressionFixRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'store')

    def _full_proposal(self, name='collection.remove_preserve_order', **changes):
        value = _proposal(name, **changes)
        return value

    def _two_behavior_plan(self):
        first = self._full_proposal('demo.first', needed_function='First behavior')
        second = self._full_proposal('demo.second', needed_function='Second behavior')
        steps = [
            _obligation_step('demo.first', id='first', output='first_out'),
            _obligation_step('demo.second', id='second', inputs=['first_out'],
                             output='result', depends_on=['first']),
        ]
        return _plan(proposal=first, steps=steps, proposals=[first, second])

    def _recording_inputs(self, plan, *, source_refs=None):
        edit = {
            'kind': 'l3_local_edit', 'target': NODE, 'path': 'src/demo.py',
            'mode': 'patch', 'start_line': 2, 'end_line': 2,
            'original': '    return items',
            'replacement': '    return [item for item in items if item != target]',
        }
        verification = {
            'status': 'PASS', 'stage': 'business',
            'test_result': {'cases': [{'name': 'order', 'status': 'PASS'}]},
            'training_eligible': False,
        }
        source = {'path': 'src/demo.py', 'source_refs': copy.deepcopy(source_refs or [])}
        return edit, verification, source

    def _cp_source_ref(self, path='src/demo.py', source='def demo(items, target):\n    return items\n'):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'src').mkdir()
            (root / 'src' / 'demo.py').write_text(source, encoding='utf-8')
            subprocess.run(['git', 'init', '-q'], cwd=root, check=True,
                           capture_output=True, text=True)
            subprocess.run(['git', 'add', 'src/demo.py'], cwd=root, check=True,
                           capture_output=True, text=True)
            subprocess.run(
                ['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '-q', '-m', 'fixture'], cwd=root, check=True,
                capture_output=True, text=True)
            commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, check=True,
                                    capture_output=True, text=True).stdout.strip()
            blob = subprocess.run(['git', 'rev-parse', 'HEAD:src/demo.py'], cwd=root,
                                  check=True, capture_output=True, text=True).stdout.strip()
        digest_value = digest(source)
        return {
            'repo': 'local/cp-fixture', 'commit': commit, 'path': path,
            'symbol': 'demo', 'start_line': 1, 'end_line': 2,
            'git_blob': blob, 'file_sha256': digest_value,
            'function_sha256': digest_value, 'function_ast_sha256': digest_value,
            'docstring_sha256': None, 'fixed_source': True,
        }

    def test_harness_fills_context_defaults_and_records_conflicts_without_repairing_semantics(self):
        projection = _projection_with_candidate()
        plan = _plan()
        del plan['schema_version']
        plan['target'] = 'wrong-node'
        plan['proposals'][0]['related_task'] = 'wrong-task'
        filled, fills = layered.fill_role_context_defaults('L2', plan, projection)
        self.assertEqual(filled['schema_version'], 'l2_behavior_plan_v1')
        self.assertEqual(filled['target'], NODE)
        self.assertEqual(filled['proposals'][0]['related_task'], NODE)
        fields = {(row['field'], row['action']) for row in fills}
        self.assertIn(('$.schema_version', 'filled_missing'), fields)
        self.assertIn(('$.target', 'replaced_context_owned_conflict'), fields)
        self.assertIn(('$.proposals[0].related_task', 'replaced_context_owned_conflict'), fields)
        self.assertEqual(layered.validate_role_output('L2', filled, projection=projection), filled)

        # A semantically invalid return is never "repaired" by the harness.
        bad_return = copy.deepcopy(filled)
        bad_return['return'] = 'fn:demo/sym:items,fn:demo/sym:target'
        with self.assertRaises(layered.LayeredSchemaError) as caught:
            layered.validate_role_output('L2', bad_return, projection=projection)
        self.assertEqual(caught.exception.code, 'BEHAVIOR_PLAN_SCHEMA')
        self.assertEqual(caught.exception.field, '$.return')
        self.assertEqual(caught.exception.error_class, 'FORMAT')
        self.assertIn('hint', caught.exception.details)

        missing_proposal = copy.deepcopy(filled)
        missing_proposal['steps'][0]['proposal_ref'] = 'proposal:missing'
        with self.assertRaises(layered.LayeredSchemaError) as caught:
            layered.validate_role_output('L2', missing_proposal, projection=projection)
        self.assertEqual(caught.exception.code, 'BEHAVIOR_PLAN_PROPOSAL_MISSING')
        self.assertEqual(caught.exception.field, '$.steps[0].proposal_ref')
        self.assertEqual(caught.exception.error_class, 'REFERENCE')

    def test_harness_fills_unique_primitive_revision_before_validation(self):
        projection = _projection_with_candidate()
        projection['primitives'] = ['demo.clean']
        projection = bp.apply_candidate_permissions(projection)
        step = {
            'id': 'clean', 'kind': 'primitive_ref', 'primitive_id': 'demo.clean',
            'inputs': ['fn:demo/sym:items'], 'output': 'cleaned',
        }
        plan = _plan(steps=[step, _obligation_step(id='remove', inputs=['cleaned'])])
        filled, fills = layered.fill_role_context_defaults('L2', plan, projection)
        self.assertEqual(filled['steps'][0]['revision'], 1)
        self.assertTrue(any(row['field'] == '$.steps[0].revision' for row in fills))
        self.assertEqual(layered.validate_role_output('L2', filled, projection=projection), filled)

    def test_harness_fill_is_traceable_and_raw_model_output_stays_untouched(self):
        projection = _l2_projection(l1=_l1_message())
        plan = _plan()
        del plan['schema_version']
        plan['target'] = 'wrong-node'
        runtime = layered.LayeredRuntime(ScriptedDemoModel([plan]), store=self.store)
        message = runtime.invoke('L2', projection, trajectory_id='traj-fill',
                                 invocation_id='inv-fill')
        self.assertEqual(message['content']['schema_version'], 'l2_behavior_plan_v1')
        self.assertEqual(message['content']['target'], NODE)
        self.assertEqual(message['harness_context_fill']['count'], 2)
        record = next(row for row in self.store.records('raw')
                      if row.get('kind') == 'layered-role-trajectory'
                      and row.get('invocation_id') == 'inv-fill')
        self.assertEqual(record['harness_context_fill']['count'], 2)
        raw = self.store.read(record['raw_ref'])
        self.assertNotIn('schema_version', raw)
        self.assertEqual(raw['target'], 'wrong-node')

    def test_reference_candidates_have_exclusive_non_bindable_permissions(self):
        reference = {
            'id': 'demo.reference', 'revision': 1,
            'candidate_class': 'reference_candidate',
            'compatibility': {'status': 'UNKNOWN', 'hard_blockers': []},
            'binding_authorized': False, 'executable': False,
        }
        projection = _l2_projection(
            primitives=[], l1=_l1_message(),
            primitive_projection={
                'schema': 'primitive_projection_v1',
                'formal_candidates': [],
                'reference_candidates': [reference],
                'suggestions': [],
                'evidence': {},
            },
        )
        projection = bp.apply_candidate_permissions(projection)
        permission = projection['primitive_projection']['reference_candidates'][0]['permission']
        self.assertIs(permission['formal_candidate'], False)
        self.assertIs(permission['reference_only'], True)
        self.assertIs(permission['plan_reference_allowed'], False)
        self.assertIs(permission['binding_authorized'], False)
        self.assertIs(permission['executable'], False)
        self.assertEqual(projection['primitive_permissions']['authorized_plan_refs'], [])
        self.assertIn('demo.reference', projection['primitive_permissions']['reference_only_ids'])
        plan = _plan(steps=[{
            'id': 'ref', 'kind': 'primitive_ref', 'primitive_id': 'demo.reference',
            'revision': 1, 'inputs': ['fn:demo/sym:items'], 'output': 'result',
        }])
        with self.assertRaises(bp.BehaviorPlanError) as caught:
            bp.validate_behavior_plan(plan, projection=projection)
        self.assertEqual(caught.exception.code, 'BEHAVIOR_PLAN_PRIMITIVE_REFERENCE_ONLY')
        self.assertEqual(caught.exception.field, '$.steps[0].primitive_id')
        # Even a mistaken projection list cannot turn a reference candidate into a formal one.
        projection['primitives'] = ['demo.reference']
        projection = bp.apply_candidate_permissions(projection)
        with self.assertRaises(bp.BehaviorPlanError) as caught:
            bp.validate_behavior_plan(plan, projection=projection)
        self.assertEqual(caught.exception.code, 'BEHAVIOR_PLAN_PRIMITIVE_REFERENCE_ONLY')

    def test_compact_proposal_boilerplate_is_optional_and_staged_as_full_suggestion(self):
        proposal = {
            'kind': 'primitive_suggestion', 'name': 'collection.remove_preserve_order',
            'needed_function': 'Remove target preserving order',
            'inputs': [LIST_INT, INT], 'output': LIST_INT,
            'requires': ['target occurs at most once'],
            'ensures': ['target absent', 'order preserved'], 'effects': [],
        }
        projection = _l2_projection(primitives=(), l1=_l1_message())
        plan = _plan(proposal=proposal)
        self.assertEqual(bp.validate_behavior_plan(plan, projection=projection), plan)
        outcomes = bp.stage_plan_proposals(
            self.store, plan, projection=projection, scope='run-compact',
            occurrence_id='attempt-1', visible={'nodes': {NODE: {}}})
        self.assertEqual(len(outcomes), 1)
        self.assertIs(outcomes[0]['stored'], True)
        self.assertTrue(outcomes[0]['harness_normalization'])
        staged = self.store.read(outcomes[0]['suggestion_ref'])
        for field in ('use_case', 'applicability', 'gap_reason', 'possible_providers',
                      'validation_plan', 'related_task', 'related_failures'):
            self.assertIn(field, staged)
        self.assertEqual(staged['related_task'], NODE)
        self.assertIn('result contains all original items', staged['validation_plan'])

    def test_reuse_value_must_be_explicit_and_real_cp_source_refs_are_intact(self):
        projection = _l2_projection(primitives=(), l1=_l1_message())
        plan = _plan()
        edit, verification, source = self._recording_inputs(plan)
        source['source_refs'] = [self._cp_source_ref()]
        missing = bp.record_verified_local_implementation(
            self.store, plan, l3_message=edit, verification=verification,
            source=source, projection=projection)
        self.assertIs(missing['recorded'], False)
        self.assertEqual(missing['reason'], 'reuse_value_assessment_required')
        no_value = bp.record_verified_local_implementation(
            self.store, plan, l3_message=edit, verification=verification,
            source=source, projection=projection,
            reuse_value={'assessed': True, 'has_reuse_value': False,
                         'scope': 'task_local_only', 'rationale': 'No reusable behavior.'})
        self.assertIs(no_value['recorded'], False)
        self.assertEqual(no_value['reason'], 'no_reuse_value')
        recorded = bp.record_verified_local_implementation(
            self.store, plan, l3_message=edit, verification=verification,
            source=source, projection=projection,
            reuse_value={'assessed': True, 'has_reuse_value': True,
                         'scope': 'generic', 'rationale': 'Reusable behavior candidate.'})
        self.assertIs(recorded['recorded'], True)
        self.assertEqual(recorded['source_provenance']['status'], 'COMPLETE_CP')
        self.assertIs(recorded['source_provenance']['promotion_eligible'], True)
        source_ref = source['source_refs'][0]
        evidence = self.store.read(recorded['candidate_records'][0]['evidence_ref'])
        self.assertEqual(evidence['source_refs'], [source_ref])
        candidate = self.store.get('primitives', recorded['candidate_records'][0]['candidate_id'])
        self.assertEqual(candidate['proposal']['source_refs'], [source_ref])
        self.assertEqual(candidate['proposal']['source_provenance']['status'], 'COMPLETE_CP')

    def test_synthetic_source_is_explicit_and_promotion_is_blocked(self):
        projection = _l2_projection(primitives=(), l1=_l1_message())
        plan = _plan()
        edit, verification, source = self._recording_inputs(plan)
        source['source_refs'] = [{
            'repo': 'l2-ablation-task-fixture', 'path': 'src/demo.py',
            'sha256': digest('fixture-source'), 'line': 1, 'end_line': 2,
            'source_kind': 'synthetic_experiment', 'experiment_source': True,
            'fixture_id': NODE,
        }]
        recorded = bp.record_verified_local_implementation(
            self.store, plan, l3_message=edit, verification=verification,
            source=source, projection=projection,
            reuse_value={'assessed': True, 'has_reuse_value': True,
                         'scope': 'task_local_pending_review',
                         'rationale': 'Fixture candidate for review.'})
        self.assertIs(recorded['recorded'], True)
        self.assertEqual(recorded['source_provenance']['status'], 'EXPERIMENT_ONLY')
        self.assertIs(recorded['source_provenance']['promotion_eligible'], False)
        evidence = self.store.read(recorded['candidate_records'][0]['evidence_ref'])
        self.assertEqual(evidence['source_refs'], source['source_refs'])
        self.assertNotIn('commit', evidence['source_refs'][0])
        with self.assertRaisesRegex(ValueError, 'source provenance'):
            promote(self.store, recorded['candidate_records'][0]['candidate_id'], 'Verified',
                    authority=TrustedProgram('test'), evidence=[], reason='test')

    def test_one_patch_for_two_behaviors_is_whole_task_context_not_independent_evidence(self):
        projection = _l2_projection(primitives=(), l1=_l1_message())
        plan = self._two_behavior_plan()
        edit, verification, source = self._recording_inputs(plan)
        source['source_refs'] = [self._cp_source_ref()]
        recorded = bp.record_verified_local_implementation(
            self.store, plan, l3_message=edit, verification=verification,
            source=source, projection=projection,
            reuse_value={'assessed': True, 'has_reuse_value': True,
                         'scope': 'generic', 'rationale': 'Review candidate.'})
        self.assertEqual(len(recorded['candidate_records']), 2)
        patch_digests = set()
        for record in recorded['candidate_records']:
            self.assertIs(record['independent_evidence'], False)
            self.assertEqual(record['verification_scope'], 'whole_task_patch_context_only')
            self.assertIs(record['shared_patch_context'], True)
            self.assertEqual(record['evidence_status'], 'PENDING_INDEPENDENT_BEHAVIOR_TESTS')
            self.assertIs(record['promotion_eligible'], False)
            self.assertIn('INDEPENDENT_BEHAVIOR_EVIDENCE_MISSING',
                          record['promotion_blockers'])
            evidence = self.store.read(record['evidence_ref'])
            patch_digests.add(evidence['patch_digest'])
            self.assertIs(evidence['whole_task_verification_context_only'], True)
            self.assertEqual(evidence['shared_patch_behavior_count'], 2)
            self.assertIsNone(evidence['declared_independent_test'])
        self.assertEqual(len(patch_digests), 1)

    def test_behavior_subregion_and_family_variant_evidence_are_supported(self):
        projection = _l2_projection(primitives=(), l1=_l1_message())
        plan = self._two_behavior_plan()
        edit, verification, source = self._recording_inputs(plan)
        source['source_refs'] = [self._cp_source_ref()]
        behavior_evidence = {
            'demo.first': {
                'source_region': {'path': 'src/demo.py', 'start_line': 2, 'end_line': 2},
                'independent_test': {'status': 'PASS', 'independent': True,
                                     'name': 'first_behavior'},
                'parent_primitive_id': 'demo.parent', 'parent_revision': 1,
                'family_id': 'demo.family', 'variant_id': 'v1',
                'implementation': {'source': 'def first(): return 1', 'lang': 'python3.12'},
                'environment': {'python': '3.12', 'runtime': 'local'},
            },
        }
        recorded = bp.record_verified_local_implementation(
            self.store, plan, l3_message=edit, verification=verification,
            source=source, projection=projection,
            reuse_value={'assessed': True, 'has_reuse_value': True,
                         'scope': 'generic', 'rationale': 'Review candidate.'},
            behavior_evidence=behavior_evidence)
        by_name = {row['proposal_name']: row for row in recorded['candidate_records']}
        self.assertIs(by_name['demo.first']['independent_evidence'], True)
        self.assertEqual(by_name['demo.first']['verification_scope'], 'independent_behavior_test')
        self.assertIs(by_name['demo.second']['independent_evidence'], False)
        evidence = self.store.read(by_name['demo.first']['evidence_ref'])
        self.assertEqual(evidence['behavior_subregion']['granularity'], 'behavior_sub_region')
        self.assertEqual(evidence['family_id'], 'demo.family')
        self.assertEqual(evidence['variant_id'], 'v1')
        self.assertEqual(evidence['parent_primitive_id'], 'demo.parent')
        link = next(row for row in self.store.records('raw')
                    if row.get('kind') == 'l2-local-implementation-candidate'
                    and row.get('proposal_name') == 'demo.first')
        self.assertTrue(link['family_sidecar']['attached'])


class ScriptedDemoModel:
    mode = 'offline-fixture'

    def __init__(self, outputs):
        self.outputs = copy.deepcopy(outputs)
        self.requests = []

    def propose(self, request):
        self.requests.append(copy.deepcopy(request))
        if not self.outputs:
            raise AssertionError('scripted demo model ran out of outputs')
        return {'data': copy.deepcopy(self.outputs.pop(0)),
                'transport': 'offline-fixture', 'usage': {'total_tokens': 0}}


def _source_ref(path):
    return {'repo': 'local/demo', 'commit': 'a' * 40, 'path': path,
            'sha256': 'b' * 64, 'line': 1, 'end_line': 2}


def _candidate_proposal(name, *, ensures, effects=None):
    return {
        'candidate_ref': 'fixture:' + name,
        'operation': 'needs_review',
        'target_ref': None,
        'semantic_record': {
            'id': name, 'revision': 1,
            'description': 'Remove an element from an integer list',
            'inputs': [LIST_INT, INT], 'output': LIST_INT,
            'tags': ['list'], 'errors': [], 'effects': list(effects or []),
            'contracts': {'requires': ['exact_input_domain'], 'ensures': [ensures]},
            'obligations': [], 'expandable': False,
            'provenance': {'source': 'fixture:' + name, 'license': 'UNKNOWN'},
        },
        'provider_proposal': None,
        'optional_body_ref': None,
        'source_refs': [],
        'assumptions': ['fixture candidate'],
        'obligations': ['independent tests'],
        'unknowns': ['fixture only'],
        'rationale': 'fixture variant candidate',
    }


def _variant_subject(name, *, ensures, implementation, environment, variant_id, family_id):
    result = _candidate_proposal(name, ensures=ensures)['semantic_record']
    result.update({
        'implementation': implementation,
        'environment': environment,
        'variant_id': variant_id,
        'family_id': family_id,
        'source_refs': [_source_ref('src/' + name + '.py')],
    })
    return result


class BehaviorFamilySidecarTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'store')
        self.before_catalog = copy.deepcopy(CATALOG)

    def tearDown(self):
        self.assertEqual(CATALOG, self.before_catalog)

    def test_sidecar_schema_is_closed_and_disallows_bind_or_training_claims(self):
        Draft202012Validator.check_schema(sidecar_schema())
        base = _variant_subject(
            'collection.remove_preserve', ensures='preserves_order',
            implementation={'source': 'def remove_preserve(xs, t): ...', 'lang': 'python3.12'},
            environment={'python': '3.12', 'runtime': 'local'},
            variant_id='preserve-order', family_id='collection.remove')
        sidecar = build_family_sidecar(base)
        self.assertEqual(sidecar['schema_version'], SIDECAR_SCHEMA)
        self.assertEqual(sidecar['relation'], 'ungrouped')
        self.assertEqual(sidecar['relation_review_status'], 'PENDING_REVIEW')
        self.assertIs(sidecar['training_eligible'], False)
        self.assertIs(sidecar['available_for_bind'], False)
        self.assertEqual(sidecar['approval'], 'pending')
        for field in ('family_id', 'variant_id', 'parent_primitive_id', 'parent_revision',
                      'semantic_difference', 'environment_difference',
                      'implementation_difference', 'source_refs', 'relation_review_status'):
            self.assertIn(field, sidecar)

        extra = copy.deepcopy(sidecar)
        extra['installed'] = True
        with self.assertRaises(ValueError):
            validate_sidecar(extra)
        bad_training = copy.deepcopy(sidecar)
        bad_training['training_eligible'] = True
        with self.assertRaises(ValueError):
            validate_sidecar(bad_training)
        bad_bind = copy.deepcopy(sidecar)
        bad_bind['available_for_bind'] = True
        with self.assertRaises(ValueError):
            validate_sidecar(bad_bind)

    def test_contract_difference_is_independent_variant_not_hard_rejected(self):
        preserve_subject = _variant_subject(
            'collection.remove_preserve', ensures='preserves_order',
            implementation={'source': 'def remove_preserve(xs, target): ...', 'lang': 'python3.12'},
            environment={'python': '3.12', 'runtime': 'local'},
            variant_id='preserve-order', family_id='collection.remove')
        unordered_subject = _variant_subject(
            'collection.remove_unordered', ensures='order_not_preserved',
            implementation={'source': 'def remove_unordered(xs, target): ...', 'lang': 'python3.12'},
            environment={'python': '3.12', 'runtime': 'local'},
            variant_id='unordered', family_id='collection.remove')
        first = stage_variant_candidate(
            self.store, _candidate_proposal('collection.remove_preserve', ensures='preserves_order'),
            preserve_subject)
        second = stage_variant_candidate(
            self.store, _candidate_proposal('collection.remove_unordered', ensures='order_not_preserved'),
            unordered_subject, existing=preserve_subject)
        chained = build_family_sidecar(unordered_subject, first['sidecar'])
        self.assertEqual(chained['relation'], 'semantic_variant')
        self.assertTrue(chained['semantic_difference'].strip())
        self.assertEqual(first['ingest']['state'], 'Candidate')
        self.assertEqual(second['ingest']['state'], 'Candidate')
        self.assertIs(first['hard_gate_preserved'], False)
        self.assertIs(second['hard_gate_preserved'], False)
        self.assertNotEqual(first['sidecar']['variant_id'], second['sidecar']['variant_id'])
        self.assertEqual(first['sidecar']['family_id'], 'collection.remove')
        self.assertEqual(second['sidecar']['family_id'], 'collection.remove')
        self.assertEqual(second['sidecar']['relation'], 'semantic_variant')
        self.assertIn('ensures', second['sidecar']['semantic_difference'])
        self.assertNotEqual(first['sidecar']['contract_digest'],
                            second['sidecar']['contract_digest'])
        self.assertEqual(second['sidecar']['relation_review_status'], 'PENDING_REVIEW')
        self.assertEqual(len(self.store.records('primitives')), 2)
        self.assertEqual(self.store.records('primitive_promotions'), [])

        family = family_sidecars(self.store, 'collection.remove')
        self.assertEqual(len(family), 2)
        self.assertEqual({row['variant_id'] for row in family},
                         {'preserve-order', 'unordered'})

        # Both variants remain retrievable/selectable as separate contracts, and
        # an operator contract allowing one cannot silently bind the other.
        catalog = {name: {
            'id': name, 'revision': 1, 'description': 'Remove an element preserving order',
            'tags': ['remove', 'list'], 'inputs': [LIST_INT, INT], 'output': LIST_INT,
            'errors': [], 'effects': [],
            'contracts': {'requires': ['exact_input_domain'],
                          'ensures': [subject['contracts']['ensures'][0]]},
            'obligations': [], 'variant_id': subject['variant_id'],
            'provenance': {'source': 'fixture:' + name, 'license': 'UNKNOWN'},
        } for name, subject in (
            ('collection.remove_preserve', preserve_subject),
            ('collection.remove_unordered', unordered_subject))}
        providers = {name: {
            'id': 'fixture:' + name, 'implementation': name, 'python': '3.12',
            'dependencies': [], 'revision': 1, 'semantic_revision': 1,
        } for name in catalog}
        contracts = {'remove-preserve-node': {
            'inputs': [LIST_INT, INT], 'output': LIST_INT, 'exact_domain': True,
            'allowed_primitives': ['collection.remove_preserve'],
            'satisfied_requires': ['exact_input_domain'],
        }}
        executor = StubExecutor(catalog, providers, contracts)
        projected = PrimitiveCandidateProjector(executor, top_k=5, max_chars=32000).project(
            task_node='remove-preserve-node',
            query='remove element from integer list',
            task={'description': 'remove element from integer list'})
        ids = {row['id'] for row in projected['formal_candidates']}
        self.assertIn('collection.remove_preserve', ids)
        self.assertEqual(projected['formal_candidates'][0]['variant']['id'], 'preserve-order')
        self.assertEqual(executor.bind('remove-preserve-node', 'collection.remove_preserve')['status'], 'PASS')
        self.assertEqual(executor.bind('remove-preserve-node', 'collection.remove_unordered')['status'], 'UNKNOWN')

    def test_duplicate_merges_sources_while_implementation_and_environment_variants_stay_separate(self):
        base = _variant_subject(
            'collection.remove_preserve', ensures='preserves_order',
            implementation={'source': 'def remove(xs, target): ...', 'lang': 'python3.12'},
            environment={'python': '3.12', 'runtime': 'local'},
            variant_id='preserve-order', family_id='collection.remove')
        duplicate_subject = copy.deepcopy(base)
        duplicate_subject['source_refs'] = [_source_ref('src/other_copy.py')]
        duplicate = build_family_sidecar(duplicate_subject, base)
        self.assertEqual(duplicate['relation'], 'duplicate')
        self.assertEqual(duplicate['variant_id'], 'preserve-order')
        paths = {row.get('path') for row in duplicate['source_refs'] if isinstance(row, dict)}
        self.assertEqual(paths, {'src/collection.remove_preserve.py', 'src/other_copy.py'})
        self.assertEqual(duplicate['relation_review_status'], 'PENDING_REVIEW')

        impl_subject = _variant_subject(
            'collection.remove_preserve_fast', ensures='preserves_order',
            implementation={'source': 'def remove_fast(xs, target): ...', 'lang': 'python3.12',
                            'dependencies': ['numpy']},
            environment={'python': '3.12', 'runtime': 'local'},
            variant_id='fast', family_id='collection.remove')
        impl = build_family_sidecar(impl_subject, base)
        self.assertEqual(impl['relation'], 'implementation_variant')
        self.assertTrue(impl['implementation_difference'].strip())
        self.assertNotEqual(impl['variant_id'], base['variant_id'])

        env_subject = _variant_subject(
            'collection.remove_preserve_py313', ensures='preserves_order',
            implementation={'source': 'def remove(xs, target): ...', 'lang': 'python3.12'},
            environment={'python': '3.13', 'runtime': 'local'},
            variant_id='py313', family_id='collection.remove')
        env = build_family_sidecar(env_subject, base)
        self.assertEqual(env['relation'], 'environment_variant')
        self.assertIn('python', env['environment_difference'])
        self.assertNotEqual(env['variant_id'], base['variant_id'])

    def test_unknown_relation_stays_ungrouped_and_fim_holds_parent_diff_tests_sources(self):
        unknown = build_family_sidecar(
            {'id': 'mystery.remove', 'revision': 1, 'family_id': None,
             'contracts': {'requires': [], 'ensures': ['same']},
             'inputs': [LIST_INT], 'output': LIST_INT})
        self.assertEqual(unknown['relation'], 'ungrouped')
        self.assertIsNone(unknown['family_id'])
        self.assertEqual(unknown['relation_review_status'], 'UNGROUPED')

        base = _variant_subject(
            'collection.remove_preserve', ensures='preserves_order',
            implementation={'source': 'def remove(xs, target): ...', 'lang': 'python3.12'},
            environment={'python': '3.12', 'runtime': 'local'},
            variant_id='preserve-order', family_id='collection.remove')
        derivation = {
            'kind': 'fim', 'parent_primitive_id': 'collection.remove_preserve',
            'parent_revision': 1, 'changed_region': 'line 3 of provider',
            'diff': '- return items\n+ return [x for x in items if x != target]',
            'applicability': 'ordered integer list', 'test_refs': ['test:preserve-order'],
            'source_refs': ['src/patch.diff'],
        }
        fim_subject = copy.deepcopy(base)
        fim_subject['id'] = 'collection.remove_preserve_fim'
        fim_subject['revision'] = 2
        fim = build_family_sidecar(fim_subject, base, derivation=derivation)
        self.assertEqual(fim['relation'], 'fim_adaptation')
        self.assertEqual(fim['derivation']['patch_digest'], digest(derivation['diff']))
        self.assertEqual(fim['parent_primitive_id'], 'collection.remove_preserve')
        self.assertEqual(fim['parent_revision'], 1)
        self.assertEqual(fim['derivation']['changed_region'], 'line 3 of provider')
        self.assertEqual(fim['derivation']['test_refs'], ['test:preserve-order'])
        self.assertIn('src/patch.diff', [row if isinstance(row, str) else row.get('path')
                                         for row in fim['source_refs']])
        self.assertTrue(fim['implementation_difference'].strip())

        incomplete = copy.deepcopy(derivation)
        incomplete['test_refs'] = []
        with self.assertRaises(ValueError):
            build_family_sidecar(fim_subject, base, derivation=incomplete)
        altered = copy.deepcopy(fim_subject)
        altered['contracts']['ensures'] = ['changed_contract']
        with self.assertRaises(ValueError):
            build_family_sidecar(altered, base, derivation=derivation)

    def test_hard_exclusion_gate_is_preserved_for_renamed_or_grouped_candidate(self):
        table = ExclusionTable.load()
        forbidden = next(iter(table.names))
        proposal = _candidate_proposal('collection.remove_preserve', ensures='preserves_order')
        proposal['candidate_ref'] = 'renamed-source/' + forbidden
        subject = _variant_subject(
            'collection.remove_preserve', ensures='preserves_order',
            implementation={'source': 'def remove(xs, target): ...', 'lang': 'python3.12'},
            environment={'python': '3.12', 'runtime': 'local'},
            variant_id='preserve-order', family_id='collection.remove')
        result = stage_variant_candidate(self.store, proposal, subject)
        self.assertEqual(result['ingest']['state'], 'Excluded')
        self.assertIs(result['ingest']['stored'], False)
        self.assertIs(result['hard_gate_preserved'], True)
        self.assertIsNone(result['sidecar'])
        self.assertEqual(self.store.records('primitives'), [])
        self.assertEqual(self.store.records('primitive_promotions'), [])
        self.assertTrue(self.store.records('quarantine'))
        self.assertEqual(family_sidecars(self.store), [])

    def test_attach_rejects_candidate_id_mismatch_without_changing_catalog(self):
        proposal = _candidate_proposal('collection.remove_preserve', ensures='preserves_order')
        outcome = ingest(proposal, self.store)
        self.assertEqual(outcome['state'], 'Candidate')
        sidecar = build_family_sidecar(
            dict(proposal['semantic_record'], implementation={'source': 'x'},
                 environment={'python': '3.12'}, variant_id='v1', family_id='collection.remove'))
        with self.assertRaises(ValueError):
            attach_candidate_sidecar(self.store, outcome['candidate_id'],
                                     dict(sidecar, primitive_id='other.capability'))
        self.assertEqual(self.store.records('primitive_promotions'), [])


class LightweightPlanV2Tests(unittest.TestCase):
    """Compact Plan v2 acceptance added by the lw/0.1 C work order."""

    def _projection(self, *, candidates=None):
        snapshot = {'scope': 'projectA', 'profile': 'py312r3'}
        bcs = lw.project_bcs(_l1_message(), snapshot)
        if candidates is None:
            candidates = {
                'p1': {
                    'id': 'demo.clean', 'revision': 1,
                    'candidate_class': 'formal_candidate',
                    'permission': {
                        'formal_candidate': True, 'reference_only': False,
                        'plan_reference_allowed': True, 'binding_authorized': False,
                        'executable': False, 'mutually_exclusive': True,
                    },
                    'binding_authorized': False, 'executable': False,
                },
            }
        return {
            'node_id': NODE, 'bcs': bcs,
            'symbol_scope': layered.external_symbol_scope(
                ['fn:demo/sym:items', 'fn:demo/sym:target'], evidence='task_signature'),
            'candidates': candidates,
        }

    def _plan(self, steps, return_ref=None):
        return {
            'kind': lw.PLAN_KIND,
            'steps': copy.deepcopy(steps),
            'return': return_ref or steps[-1]['out'],
        }

    def test_single_block_contiguous_segment_is_accepted(self):
        projection = self._projection()
        plan = self._plan([{
            'in': ['items', 'target'], 'do': 'remove target preserving order',
            'out': 'result', 'checks': ['c2', 'c3', 'c4'],
        }])
        self.assertEqual(layered.validate_role_output(
            'L2', plan, projection=projection, view='lw/0.1'), plan)
        expanded = lw.expand_plan(plan, projection)
        self.assertEqual(expanded['kind'], lw.PLAN_KIND)
        self.assertEqual(expanded['steps'][0]['id'], 's1')
        self.assertEqual(expanded['steps'][0]['kind'], 'implementation_obligation')
        self.assertEqual(expanded['steps'][0]['verification_obligations'],
                         ['target removed', 'order preserved', 'preserve order'])
        self.assertIs(expanded['training_eligible'], False)
        self.assertIs(expanded['formal_pass'], False)

    def test_same_name_output_is_rejected_without_renaming(self):
        projection = self._projection()
        plan = self._plan([
            {'in': ['items'], 'do': 'first block', 'out': 'result',
             'checks': ['c2', 'c3', 'c4']},
            {'in': ['items'], 'do': 'second block', 'out': 'result',
             'checks': ['c2', 'c3', 'c4']},
        ])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(plan, projection)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_DUPLICATE_OUT')
        # No silent renaming happened in the caller's object.
        self.assertEqual([step['out'] for step in plan['steps']],
                         ['result', 'result'])

    def test_undefined_fallback_is_rejected(self):
        projection = self._projection()
        undefined_when = self._plan([
            {'in': ['items'], 'do': 'compute flag', 'out': 'flag',
             'checks': ['c2', 'c3', 'c4']},
            {'in': ['items'], 'do': 'finish', 'out': 'result',
             'checks': ['c2', 'c3', 'c4'], 'when': 'missing', 'otherwise': 'items'},
        ])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(undefined_when, projection)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_WHEN_UNDEFINED')
        undefined_otherwise = self._plan([
            {'in': ['items'], 'do': 'compute flag', 'out': 'flag',
             'checks': ['c2', 'c3', 'c4']},
            {'in': ['items'], 'do': 'finish', 'out': 'result',
             'checks': ['c2', 'c3', 'c4'], 'when': 'flag', 'otherwise': 'missing'},
        ])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(undefined_otherwise, projection)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_OTHERWISE_UNDEFINED')

    def test_no_suggestion_local_obligation_needs_no_fabricated_proposal(self):
        projection = self._projection(candidates={})
        plan = self._plan([{
            'in': ['items', 'target'], 'do': 'remove target preserving order',
            'out': 'result', 'checks': ['c2', 'c3', 'c4'],
        }])
        self.assertEqual(lw.validate_links(plan, projection), None)
        expanded = lw.expand_plan(plan, projection)
        self.assertIs(expanded['lossless_v1'], False)
        self.assertIsNone(expanded['legacy_v1'])
        self.assertIn('local_obligation_without_complete_proposal',
                      expanded['non_lossless_reasons'])
        self.assertNotIn('proposals', plan)

    def test_forged_version_and_cross_view_switch_are_rejected(self):
        projection = self._projection()
        plan = self._plan([{
            'in': ['items', 'target'], 'do': 'work',
            'out': 'result', 'checks': ['c2', 'c3', 'c4'],
        }])
        self.assertEqual(layered.validate_role_output(
            'L2', plan, projection=projection, view='lw/0.1'), plan)
        forged_schema = dict(plan, schema_version='l2_behavior_plan_v1')
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', forged_schema,
                                         projection=projection, view='lw/0.1')
        forged_kind = dict(plan, kind='l2_behavior_plan')
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', forged_kind,
                                         projection=projection, view='lw/0.1')
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', plan, view='legacy')
        with self.assertRaises(bp.BehaviorPlanError):
            bp.validate_behavior_plan(plan)
        self.assertEqual(bp.plan_branch('lw/0.1')['properties']['kind'],
                         {'const': 'l2_behavior_plan_v2'})
        self.assertEqual(bp.plan_branch('legacy')['properties']['kind'],
                         {'const': 'l2_behavior_plan'})
        with self.assertRaises(ValueError):
            bp.plan_branch('lw/9.9')

    def test_conditional_write_conflict_is_rejected(self):
        projection = self._projection()
        conflict = self._plan([
            {'in': ['items'], 'do': 'flag block', 'out': 'flag',
             'checks': ['c2', 'c3', 'c4'], 'state': 's0'},
            {'in': ['items'], 'do': 'result block', 'out': 'result',
             'checks': ['c2', 'c3', 'c4'], 'state': 's0'},
        ])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(conflict, projection)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_STATE_WRITE_CONFLICT')

    def test_compact_staging_accepts_only_complete_suggestions(self):
        proposal = {
            'kind': 'primitive_suggestion', 'name': 'demo_local',
            'needed_function': 'Return the input unchanged',
            'use_case': 'Completion fixture', 'inputs': [LIST_INT],
            'output': LIST_INT, 'requires': [], 'ensures': ['target removed'],
            'effects': [], 'applicability': 'fixture',
            'gap_reason': 'No authorized primitive',
            'possible_providers': ['L3 local implementation'],
            'validation_plan': 'independent fixture test',
            'related_task': NODE, 'related_failures': [],
        }
        projection = self._projection()
        projection['proposals'] = [proposal]
        plan = self._plan([{
            'in': ['items', 'target'], 'do': 'remove target preserving order',
            'out': 'result', 'checks': ['c2', 'c3', 'c4'], 'suggest': 'demo_local',
        }])
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'store')
            outcomes = bp.stage_plan_proposals(
                store, plan, projection=projection, scope='lw-stage',
                occurrence_id='occ-1', visible={'nodes': {NODE: {}}},
                trajectory_id='traj-lw')
            self.assertEqual(len(outcomes), 1)
            outcome = outcomes[0]
            self.assertEqual(outcome['schema_version'], lw.PLAN_KIND)
            self.assertEqual(outcome['proposal_name'], 'demo_local')
            self.assertIs(outcome['available_for_bind'], False)
            self.assertIs(outcome['installed'], False)
            self.assertIs(outcome['training_eligible'], False)
            self.assertEqual(store.records('primitive_promotions'), [])
            # A partial suggestion is never normalized or staged in lw/0.1.
            partial = copy.deepcopy(proposal)
            partial.pop('validation_plan')
            projection2 = self._projection()
            projection2['proposals'] = [partial]
            self.assertEqual(bp.stage_plan_proposals(
                store, plan, projection=projection2, scope='lw-stage',
                occurrence_id='occ-2', visible={'nodes': {NODE: {}}}), [])


if __name__ == '__main__':
    unittest.main()
