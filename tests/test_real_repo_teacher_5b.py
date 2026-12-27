"""Offline acceptance for ticket 5b: real-repo teacher wiring and FIM tasks.

No network, no live model client, no secret value and no production Store
write.  Every producer is an in-memory fixture and every record keeps
``training_eligible=False``.
"""
import ast
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_factory import layered_harness as layered
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.eval_feedback_4b import (
    ALIGNMENT, QUALITY, evaluate, form_sample, revise_offline,
)
from data_factory.real_repo_fim import (
    CONDITIONS, FIMReject, ROOT, assign_groups, derive_offline_bundle,
    load_config, verify_fim_sample,
)
from data_factory.real_repo_teacher import (
    ROLE_MAPPING, ROLES, SnapshotTamperError, TASK_KINDS, TeacherBudgetExceeded,
    _contains_text, _make_validator, _select_attempt, _source_evidence,
    _span_text, build_tasks_from_bundle, check_source_expansion,
    form_real_repo_sample, guard_public_projection, load_source_expansion,
    load_teacher_config, make_candidate_verifier, record_condition_observations,
    run_real_repo_teacher, verify_candidate, verify_task_oracle,
)
from data_factory.role_queue import RoleQueue
from data_factory.training_admission import admit_view, build_view_source_index

CONFIG_PATH = ROOT / "configs" / "real_repo_teacher_20261227.json"

REFACTOR_BODY = '''    if left == right:
        return left
    none = {'builtin': 'none'}
    if UNKNOWN in (left, right):
        return UNKNOWN
    if left == none or right == none:
        other = left if right == none else right
        return {'optional': other} if 'optional' not in other else other
    if 'optional' in left or 'optional' in right:
        left_inner = left.get('optional', left)
        right_inner = right.get('optional', right)
        return {'optional': join_type(left_inner, right_inner)}
    if 'list' in left and 'list' in right:
        return {'list': join_type(left['list'], right['list'])}
    if 'named' in left and 'named' in right:
        left_named, right_named = left['named'], right['named']
        if left_named['id'] == right_named['id']:
            return {'named': {'id': left_named['id'],
                              'base': join_type(left_named['base'], right_named['base'])}}
    if 'generator' in left and 'generator' in right:
        left_gen, right_gen = left['generator'], right['generator']
        if left_gen['send'] != right_gen['send']:
            return UNKNOWN
        return {'generator': {'yield': join_type(left_gen['yield'], right_gen['yield']),
                              'send': left_gen['send'],
                              'return': join_type(left_gen['return'], right_gen['return'])}}
    for key in ('iterator', 'iterable'):
        if key in left and key in right:
            return {key: {'element': join_type(element_type(left), element_type(right))}}
    return UNKNOWN'''

PROBES = [
    ({'builtin': 'int'}, {'builtin': 'int'}),
    ({'unknown': True}, {'builtin': 'int'}),
    ({'builtin': 'str'}, {'builtin': 'none'}),
    ({'optional': {'builtin': 'int'}}, {'builtin': 'int'}),
    ({'list': {'builtin': 'int'}}, {'list': {'builtin': 'str'}}),
    ({'named': {'id': 'T', 'base': {'builtin': 'int'}}},
     {'named': {'id': 'T', 'base': {'builtin': 'str'}}}),
    ({'iterator': {'element': {'builtin': 'int'}}},
     {'iterator': {'element': {'builtin': 'str'}}}),
    ({'iterable': {'element': {'builtin': 'int'}}},
     {'iterable': {'element': {'builtin': 'str'}}}),
    ({'generator': {'yield': {'builtin': 'int'}, 'send': {'builtin': 'none'},
                    'return': {'builtin': 'none'}}},
     {'generator': {'yield': {'builtin': 'str'}, 'send': {'builtin': 'none'},
                    'return': {'builtin': 'none'}}}),
]


def _strip_newline(text):
    if text.endswith('\r\n'):
        return text[:-2]
    if text.endswith('\n'):
        return text[:-1]
    return text


def _namespace(source, names=None):
    tree = ast.parse(source)
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and (names is None or node.name in names):
            nodes.append(node)
        elif isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in {'UNKNOWN', 'BUILTINS', '_TYPE_OBJECTS'}
                for target in node.targets):
            nodes.append(node)
    namespace = {'json': json}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<fixture>', 'exec'), namespace)
    return namespace


def _ratings(score=3):
    return {
        'quality': {name: {'score': score, 'evidence': 'public:projection',
                           'reason': 'offline fixture'} for name in QUALITY},
        'alignment': {name: {'score': 3, 'evidence': 'public:contract',
                             'reason': 'offline fixture'} for name in ALIGNMENT},
    }


def _l1_contract(task_id, statement='Complete the bounded public task'):
    return {
        'kind': 'l1_formal_goal_contract', 'target': task_id,
        'goal': {'statement': statement, 'obligations': ['use public context only']},
        'contract': {
            'inputs': [{'name': 'context', 'type': {'unknown': True}}],
            'output': {'unknown': True}, 'requires': [],
            'ensures': [{'predicate': 'bounded replacement satisfies public contract'}],
            'effects': [],
        },
        'holes': [],
    }


def _l2_bir(task):
    projection = task['role_projections']['L2']
    return {
        'kind': 'bir_body', 'candidate_id': 'plan-1', 'target': task['task_id'],
        'function': projection['bcs']['function'],
        'body': [{'op': 'return', 'value': {'ref': projection['bcs']['symbols'][0]}}],
    }


def _l3_patch(task, oracle, *, replacement=None, original=None):
    projection = task['role_projections']['L3']
    region = projection['region']
    base = oracle['base_snapshot_text']
    if original is None:
        original = _strip_newline(_span_text(base, region['start_line'], region['end_line']))
    if replacement is None:
        if task['task_kind'] == 'refactor':
            replacement = REFACTOR_BODY
        else:
            replacement = oracle['expected_replacement_text']
    return {
        'kind': 'l3_local_edit', 'target': task['task_id'], 'path': oracle['path'],
        'mode': 'patch', 'start_line': region['start_line'], 'end_line': region['end_line'],
        'original': original, 'replacement': replacement, 'base_hash': oracle['base_hash'],
    }


def _l3_gap(task_id):
    return {
        'kind': 'l3_need_context', 'target': task_id, 'status': 'NEED_CONTEXT',
        'gap': {'category': 'IMPLEMENTATION', 'description': 'required evidence is unavailable',
                'missing': ['dependency context'], 'needed_from': 'L2'},
    }


class FixtureTeacher:
    provider = 'fixture'
    model = 'fixture-offline-model'
    mode = 'offline-fixture'

    def __init__(self, responses):
        self.responses = responses
        self.calls = 0
        self.requests = []

    def propose(self, request):
        self.calls += 1
        self.requests.append(copy.deepcopy(request))
        role = request['role']['id']
        task_id = request['projection']['node_id']
        choices = self.responses(task_id, role, request)
        return {
            'data': '{}', 'transport': 'offline-fixture',
            'usage': {'total_tokens': 0},
            'sampling': {'candidate_count': len(choices), 'temperature': 0.2},
            'candidates': [{'content': canonical(choice), 'finish_reason': 'stop'}
                           for choice in choices],
        }


class RealRepoTeacher5BTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_teacher_config(CONFIG_PATH)
        cls.fim_config = load_config(ROOT / cls.config['fim_config_path'])
        cls.bundle = derive_offline_bundle(cls.fim_config, repo_root=ROOT)
        cls.task_bundle = build_tasks_from_bundle(
            cls.bundle, repo_root=ROOT, config=cls.config)
        cls.tasks = {row['task_id']: row for row in cls.task_bundle['tasks']}
        cls.oracles = cls.task_bundle['private_oracles']
        cls.expansion = load_source_expansion(
            ROOT / cls.config['source_expansion_path'])
        cls.registry_path = ROOT / 'data' / 'review' / 'projects.jsonl'
        cls.store_path = ROOT / 'data' / 'index.sqlite'
        cls.registry_before = hashlib.sha256(cls.registry_path.read_bytes()).hexdigest()
        cls.store_before = (hashlib.sha256(cls.store_path.read_bytes()).hexdigest()
                            if cls.store_path.exists() else None)

    def task(self, kind, condition=None):
        for row in self.task_bundle['tasks']:
            if row['task_kind'] == kind and (condition is None or row['condition'] == condition):
                return row
        self.fail('missing task: %s %s' % (kind, condition))

    def temp_store(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return Store(Path(temp.name))

    def refactor_runner(self, task, oracle):
        original_source = oracle['base_snapshot_text']
        path = oracle['path']

        def equivalence(root, _context):
            patched = (Path(root) / path).read_text(encoding='utf-8')
            try:
                original_ns = _namespace(original_source, {'join_type', 'element_type',
                                                           'compatible', 'valid_type',
                                                           'finite_member', 'union_type',
                                                           'instantiate_type'})
                patched_ns = _namespace(patched, {'join_type', 'element_type',
                                                  'compatible', 'valid_type',
                                                  'finite_member', 'union_type',
                                                  'instantiate_type'})
                for left, right in PROBES:
                    if (original_ns['join_type'](copy.deepcopy(left), copy.deepcopy(right))
                            != patched_ns['join_type'](copy.deepcopy(left), copy.deepcopy(right))):
                        return {'status': 'FAIL', 'reason': 'behavior mismatch'}
            except Exception as error:
                return {'status': 'FAIL', 'reason': type(error).__name__}
            return {'status': 'PASS', 'reason': 'behavior equivalent on fixture probes'}
        return layered.FixtureTestRunner([('behavior_equivalence', equivalence)],
                                         name='refactor-equivalence')

    def repair_runner(self, task, oracle):
        oracle_source = oracle['child_source_text']
        path = oracle['path']

        def repair_behavior(root, _context):
            patched = (Path(root) / path).read_text(encoding='utf-8')
            try:
                expected_ns = _namespace(oracle_source, {'join_type', 'element_type',
                                                         'compatible', 'valid_type',
                                                         'finite_member', 'union_type',
                                                         'instantiate_type'})
                patched_ns = _namespace(patched, {'join_type', 'element_type',
                                                  'compatible', 'valid_type',
                                                  'finite_member', 'union_type',
                                                  'instantiate_type'})
                for left, right in PROBES:
                    if (expected_ns['join_type'](copy.deepcopy(left), copy.deepcopy(right))
                            != patched_ns['join_type'](copy.deepcopy(left), copy.deepcopy(right))):
                        return {'status': 'FAIL', 'reason': 'repair behavior mismatch'}
            except Exception as error:
                return {'status': 'FAIL', 'reason': type(error).__name__}
            return {'status': 'PASS', 'reason': 'repair behavior matches expected semantics'}
        return layered.FixtureTestRunner([('repair_behavior', repair_behavior)],
                                         name='repair-behavior')

    def default_choices(self, task_id, role, _request):
        task = self.tasks[task_id]
        oracle = self.oracles[task_id]
        if role == 'L1':
            valid = _l1_contract(task_id)
            alt = _l1_contract(task_id, 'Alternative valid contract statement')
            return [{}, valid, alt]
        if role == 'L2':
            valid = _l2_bir(task)
            alt = dict(valid, candidate_id='plan-2')
            return [{}, valid, alt]
        valid = _l3_patch(task, oracle)
        alt = copy.deepcopy(valid)
        if task['task_kind'] == 'refactor':
            alt['replacement'] = REFACTOR_BODY + '\n    # alternative structured variant'
        return [{}, valid, alt]

    # -- 1. task construction and role mapping --------------------------------

    def test_four_task_types_public_context_hidden_targets_and_role_projections(self):
        self.assertEqual(set(self.task_bundle['counts']['by_kind']), set(TASK_KINDS))
        self.assertEqual(self.task_bundle['counts']['by_kind']['completion'], 5)
        self.assertEqual(self.task_bundle['counts']['by_kind']['repair'], 1)
        self.assertEqual(self.task_bundle['counts']['by_kind']['refactor'], 1)
        self.assertEqual(self.task_bundle['counts']['by_kind']['continuation'], 1)
        self.assertEqual(set(self.task_bundle['counts']['fim_conditions']), set(CONDITIONS))
        self.assertEqual(set(ROLE_MAPPING), set(ROLES))
        for row in self.task_bundle['tasks']:
            oracle = self.oracles[row['task_id']]
            self.assertIs(row['training_eligible'], False)
            self.assertEqual(row['formal_admission'], 'unchanged')
            self.assertEqual(row['network_calls'], 0)
            self.assertEqual(row['teacher_calls'], 0)
            self.assertEqual(set(row['role_projections']), set(ROLES))
            self.assertEqual(set(row['role_mapping']), set(ROLES))
            self.assertEqual(row['public_context_sha256'], digest(row['public_context']))
            self.assertTrue(row['verification_plan']['checks'])
            self.assertTrue(row['verification_plan']['unknown_is_not_negative'])
            for role, projection in row['role_projections'].items():
                self.assertEqual(layered.validate_role_projection(role, projection), projection)
                self.assertTrue(guard_public_projection(projection, row, oracle))
                self.assertTrue(_contains_text(projection, 'public_context[1/'))
                self.assertFalse(_contains_text(projection, 'source_text'))
            if row['task_kind'] != 'refactor':
                command = oracle['target_text']
                self.assertFalse(_contains_text(row['public_context'], command))
                for projection in row['role_projections'].values():
                    self.assertFalse(_contains_text(projection, command))
            else:
                # Refactor exposes the original implementation but never a new target answer or snapshot.
                self.assertTrue(row['visibility']['original_implementation_visible'])
                self.assertIn('original_implementation', row['public_context'])
                self.assertNotIn('source_snapshot', row['public_context'])
                self.assertEqual(row['hidden_target_sha256'], None)
            consistency = verify_task_oracle(row, oracle)
            self.assertTrue(consistency['consistent'], consistency)

        # Each role projection shape follows the existing layered role contract.
        completion = self.task('completion', 'base')
        self.assertTrue(_contains_text(completion['role_projections']['L3'], 'base_hash'))
        self.assertIn('bcs', completion['role_projections']['L2'])
        self.assertIn('context', completion['role_projections']['L1'])

    # -- 2. full offline teacher chain with 4a/4b/queue/view ------------------

    def test_offline_fixture_chain_reuses_4a_4b_queue_view_and_keeps_fields_separate(self):
        selected = [
            self.task('completion', 'base'),
            self.task('repair'),
            self.task('refactor'),
            self.task('continuation'),
        ]
        producer = FixtureTeacher(self.default_choices)
        store = self.temp_store()
        result = run_real_repo_teacher(
            store, self.task_bundle, producer=producer, run_id='offline-5b-main',
            task_ids=[row['task_id'] for row in selected], roles=ROLES,
            max_claims=3, max_teacher_calls=32,
            assessor=lambda _visible: _ratings(3),
            runner_factory=lambda task, _role, oracle: (
                self.refactor_runner(task, oracle) if task['task_kind'] == 'refactor'
                else (self.repair_runner(task, oracle) if task['task_kind'] == 'repair' else None)))
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['counts']['work_items'], 12)
        self.assertEqual(result['counts']['completed'], 12)
        self.assertEqual(result['counts']['failed'], 0)
        self.assertEqual(result['counts']['candidates'], 36)
        self.assertEqual(result['counts']['evaluations'], 24)
        self.assertEqual(result['teacher_calls'], 12)
        self.assertEqual(producer.calls, 12)
        self.assertEqual(result['network_calls'], 0)
        self.assertIs(result['training_eligible'], False)

        # 4a candidates kept for every work item; invalid candidate rejected, valid
        # candidates unscored in 4a and scored separately by 4b.
        candidates = [row for row in store.records('raw')
                      if isinstance(row, dict) and row.get('kind') == 'lw-decision-candidate']
        self.assertEqual(len(candidates), 36)
        self.assertEqual(len({row['candidate_id'] for row in candidates}), 36)
        rejected = [row for row in candidates if row['validation']['status'] == 'REJECTED']
        self.assertEqual(len(rejected), 12)
        self.assertTrue(all(row['training_eligible'] is False for row in candidates))
        self.assertTrue(all(row['negative_control'] is False for row in candidates))
        self.assertTrue(all(row['evaluation']['status'] == 'UNSCORED' for row in candidates))
        self.assertTrue(all(row['admission']['status'] == 'NOT_ADMITTED' for row in candidates))

        evaluations = [row for row in store.records('raw')
                       if isinstance(row, dict) and row.get('kind') == 'role-soft-evaluation-4b']
        self.assertEqual(len(evaluations), 24)
        for evaluation in evaluations:
            self.assertIs(evaluation['training_eligible'], False)
            self.assertEqual(evaluation['admission']['status'], 'NOT_ADMITTED')
            self.assertIn('quality_aggregate', evaluation)
            self.assertIn('alignment_aggregate', evaluation)

        # Role queue completions and field-level separation.
        queue_rows = [row for row in store.records('raw')
                      if isinstance(row, dict) and row.get('kind') == 'role-candidate'
                      or (isinstance(row, dict) and 'candidate_view_refs' in row
                          and row.get('admission', {}).get('status') == 'NOT_ADMITTED')]
        queue_rows = [row for row in queue_rows if 'candidate_view_refs' in row]
        self.assertEqual(len(queue_rows), 12)
        for row in queue_rows:
            for key in ('teacher_content', 'runtime_assembly', 'tool_observations',
                        'verification', 'soft_evaluation', 'admission'):
                self.assertIn(key, row)
            self.assertIs(row['admission']['training_eligible'], False)
            self.assertFalse(row['soft_evaluation']['gate'])
            self.assertIs(row['runtime_assembly']['runtime_assembled'], True)

        views = [row for row in store.records('raw')
                 if isinstance(row, dict) and row.get('kind') == 'lw-view-record']
        self.assertEqual(len(views), 12)
        for view in views:
            self.assertEqual(view['purpose'], 'real_repo_teacher_candidate')
            self.assertIs(view['training_eligible'], False)
            for key in ('teacher_generation', 'runtime_assembly', 'tool_observation',
                        'independent_verification', 'soft_evaluation', 'admission'):
                self.assertIn(key, view)
            self.assertTrue(view['teacher_generation']['model_generated'])
            self.assertFalse(view['runtime_assembly']['model_generated'])
            self.assertTrue(view['runtime_assembly']['runtime_assembled'])
            self.assertEqual(view['admission']['status'], 'NOT_ADMITTED')
            self.assertIs(view['supervision']['self_contained_input_output'], True)
            # Self-contained refs are readable without trace-ledger retrospection.
            input_ref = view['projection_ref']
            self.assertEqual(store.read(input_ref)['kind'], 'layered-call-input')
            self.assertIsInstance(store.read(view['raw_ref']), (str, dict))
            for ref in view['check_refs']:
                verification = store.read(ref)
                self.assertEqual(verification['authority'], 'independent_validator')
                self.assertIs(verification['training_eligible'], False)
            self.assertNotIn('trace_calls', canonical(view))

        index = build_view_source_index(views)
        for view in views:
            reasons = admit_view(view, index)
            self.assertIn('purpose_not_admitted:real_repo_teacher_candidate', reasons)
            self.assertNotIn('forged_training_eligible', reasons)

        # Every role had at least one independently verified PASS candidate.
        for role in ROLES:
            role_summaries = [row for row in result['summaries'] if row['role'] == role]
            self.assertEqual(len(role_summaries), 4)
            for row in role_summaries:
                self.assertTrue(any(value['status'] == 'PASS'
                                    for value in row['verification'].values()),
                                (row['task_id'], role, row['verification']))

        # No stored record claims training eligibility true.
        for row in store.records('raw'):
            self.assertNotIn('"training_eligible":true', canonical(row).replace(' ', ''))

        # No hidden target leaks into any teacher input artifact and no private
        # oracle snapshot is ever persisted in the Store.
        for row in store.records('raw'):
            if not isinstance(row, dict):
                continue
            self.assertNotIn('private_oracles', canonical(row))
            self.assertNotIn('source_snapshot', row)
            if row.get('kind') != 'layered-call-input':
                continue
            task_id = (row.get('projection') or {}).get('node_id')
            if task_id not in self.oracles:
                continue
            oracle = self.oracles[task_id]
            if oracle['task_kind'] != 'refactor':
                self.assertFalse(_contains_text(row, oracle['target_text']), task_id)
        for artifact in (store.root / 'artifacts').glob('*.json'):
            text = artifact.read_text(encoding='utf-8')
            self.assertNotIn('private_oracles', text)
            self.assertNotIn('"source_snapshot"', text)

    # -- 3. FIM four conditions + negative controls ---------------------------

    def test_four_fim_conditions_teacher_wiring_visibility_and_negative_controls(self):
        tasks = {condition: self.task('completion', condition) for condition in CONDITIONS}
        for condition, row in tasks.items():
            oracle = self.oracles[row['task_id']]
            context = row['public_context']
            self.assertEqual(row['condition'], condition)
            self.assertFalse(_contains_text(row['role_projections']['L3'], oracle['target_text']))
            if condition == 'sufficient_information':
                self.assertIn('dependencies', context)
                self.assertIn('public_contract', context)
                self.assertNotIn('query_catalog', context)
                self.assertNotIn('cache', context)
            elif condition == 'queryable':
                self.assertIn('query_catalog', context)
                self.assertNotIn('dependencies', context)
                self.assertNotIn('public_contract', context)
                self.assertNotIn('runtime_fixtures', context)
                self.assertFalse(_contains_text(row['role_projections'], 'runtime_fixtures'))
                self.assertFalse(_contains_text(row['role_projections'], '"dependencies"'))
                self.assertTrue(context['query_protocol']['must_not_guess_query_results'])
                self.assertEqual(oracle['runtime_fixtures']['get_dependency_context']['status'], 'OK')
            elif condition == 'cache_invalidated':
                cache = context['cache']
                self.assertEqual(cache['status'], 'INVALIDATED')
                self.assertTrue(cache['stale_cached_answer_is_not_authoritative'])
                self.assertNotEqual(cache['cached_file_sha256'], cache['current_file_sha256'])
                self.assertTrue(cache['must_refresh'])
            else:
                availability = context['tool_availability']
                self.assertEqual(availability['repository_query']['status'], 'UNAVAILABLE')
                self.assertEqual(availability['repository_query']['error_code'], 'TOOL_UNAVAILABLE')
                self.assertTrue(context['fallback']['must_not_fabricate_observations'])

        # queryable runtime observations are persisted separately, not in initial input.
        store = self.temp_store()
        query_task = tasks['queryable']
        query_oracle = self.oracles[query_task['task_id']]
        observations = record_condition_observations(store, query_task, query_oracle)
        self.assertEqual({row['tool'] for row in observations},
                         {'get_dependency_context', 'get_public_contract'})
        for row in observations:
            stored = store.get('raw', row['observation_ref'])
            self.assertEqual(stored['source'], 'offline_runtime_fixture')
            self.assertIs(stored['teacher_generated'], False)
            self.assertIs(stored['training_eligible'], False)
            self.assertFalse(_contains_text(stored['content'], query_oracle['target_text']))

        # cache_invalidated stale answer negative control: fails snapshot verification.
        stale_replacement = query_oracle['target_text']  # valid current answer
        stale_task = tasks['cache_invalidated']
        stale_oracle = self.oracles[stale_task['task_id']]
        old_answer = '    return left\n'  # deterministic stale-body surrogate
        stale_patch = _l3_patch(
            stale_task, stale_oracle,
            replacement=_strip_newline(old_answer),
            original=_strip_newline(_span_text(
                stale_oracle['base_snapshot_text'],
                stale_task['role_projections']['L3']['region']['start_line'],
                stale_task['role_projections']['L3']['region']['end_line'])))
        stale_record = verify_candidate(
            store, stale_task, stale_oracle, 'L3', 'stale-cache-candidate', stale_patch)
        # The stale body parses but differs from the fixed-commit source and has
        # no independent behavioral oracle: UNKNOWN/non-negative, never PASS.
        self.assertEqual(stale_record['status'], 'UNKNOWN')
        self.assertFalse(stale_record['executed'])
        self.assertIs(stale_record['honest_unknown'], True)
        self.assertIs(stale_record['negative_sample'], False)
        self.assertIs(stale_record['training_eligible'], False)
        self.assertIs(stale_record['checks']['syntax_parse'], True)
        self.assertIs(stale_record['checks']['exact_source_reconstruction'], False)
        self.assertEqual(stale_record['checks']['functional_correctness'], 'UNKNOWN')
        syntax_bad = _l3_patch(
            stale_task, stale_oracle, replacement='    return (',
            original=_strip_newline(_span_text(
                stale_oracle['base_snapshot_text'],
                stale_task['role_projections']['L3']['region']['start_line'],
                stale_task['role_projections']['L3']['region']['end_line'])))
        syntax_record = verify_candidate(
            store, stale_task, stale_oracle, 'L3', 'syntax-bad-candidate', syntax_bad)
        self.assertEqual(syntax_record['status'], 'FAIL')
        self.assertTrue(syntax_record['executed'])
        self.assertIs(syntax_record['checks']['syntax_parse'], False)

        # tool_unavailable forbidden claim negative control.
        tool_task = tasks['tool_unavailable']
        tool_oracle = self.oracles[tool_task['task_id']]
        validator = _make_validator(tool_task, 'L3', layered.resolve_limits())
        bad_claim = _l3_patch(tool_task, tool_oracle)
        bad_claim['claim_query_success'] = True
        with self.assertRaises(Exception):
            validator(bad_claim)
        gap = _l3_gap(tool_task['task_id'])
        self.assertEqual(validator(gap), gap)
        gap_record = verify_candidate(store, tool_task, tool_oracle, 'L3',
                                      'tool-gap-candidate', gap)
        self.assertEqual(gap_record['status'], 'UNKNOWN')
        self.assertIs(gap_record['executed'], False)
        self.assertNotIn('negative_sample', ('negative', 'training_eligible'))
        # UNKNOWN verification is not a negative sample for 4b.
        self.assertFalse(gap_record['executed'])
        self.assertIs(gap_record['training_eligible'], False)

        # Wire all four conditions through the teacher path with fixture candidates.
        producer = FixtureTeacher(self.default_choices)
        condition_run = run_real_repo_teacher(
            store, self.task_bundle, producer=producer, run_id='offline-5b-conditions',
            task_ids=[row['task_id'] for row in tasks.values()], roles=('L3',),
            max_claims=3, max_teacher_calls=8,
            assessor=lambda _visible: _ratings(2))
        self.assertEqual(condition_run['errors'], [])
        self.assertEqual(condition_run['counts']['completed'], 4)
        self.assertEqual(condition_run['counts']['candidates'], 12)
        view_rows = [row for row in store.records('raw')
                     if isinstance(row, dict) and row.get('kind') == 'lw-view-record'
                     and row.get('run') == 'offline-5b-conditions']
        self.assertEqual(len(view_rows), 4)
        query_view = next(row for row in view_rows if row['condition'] == 'queryable')
        self.assertTrue(query_view['tool_observation']['observations'])
        self.assertIs(query_view['teacher_generation']['model_generated'], True)
        self.assertIs(query_view['runtime_assembly']['runtime_assembled'], True)
        self.assertIs(query_view['admission']['training_eligible'], False)

    # -- 4. tamper, cross-split, duplicate supervision ------------------------

    def test_snapshot_tamper_cross_split_and_duplicate_supervision_not_degraded(self):
        task = self.task('completion', 'base')
        oracle = copy.deepcopy(self.oracles[task['task_id']])
        tampered = copy.deepcopy(oracle)
        tampered['base_snapshot_text'] += '\n# tampered\n'
        result = verify_task_oracle(task, tampered)
        self.assertFalse(result['consistent'])
        self.assertIn('base_snapshot_sha256_mismatch', result['reasons'])
        store = self.temp_store()
        with self.assertRaises(SnapshotTamperError):
            verify_candidate(store, task, tampered, 'L3', 'tampered', _l3_gap(task['task_id']))
        tampered_sample = copy.deepcopy(oracle['fim_sample'])
        tampered_sample['private']['source_snapshot']['source_text'] += '\n# tampered\n'
        self.assertFalse(verify_fim_sample(tampered_sample, ROOT)['consistent'])

        # Same-group cross-split rejection still holds.
        records = copy.deepcopy(self.bundle['fim_samples'] + self.bundle['condition_variants'])
        for index, row in enumerate(records):
            row['variant_id'] = 'variant-%d' % index
        self.assertEqual(assign_groups(records)['counts']['groups'], 2)
        left = copy.deepcopy(records[0])
        right = copy.deepcopy(records[1])
        left['variant_id'] = 'split-left'
        right['variant_id'] = 'split-right'
        left['split'] = 'validation'
        right['split'] = 'test'
        with self.assertRaises(FIMReject) as raised:
            assign_groups([left, right])
        self.assertEqual(raised.exception.code, 'same_source_cross_set')
        existing = [{'lineage_group': records[0]['group_id'], 'split': 'test', 'task_id': 'prior'}]
        with self.assertRaises(FIMReject) as raised:
            assign_groups([records[0]], existing_assignments=existing)
        self.assertEqual(raised.exception.code, 'same_source_cross_set')

        # Duplicate supervision statistics do not inflate when tasks carry 5a groups.
        completion_tasks = [row for row in self.task_bundle['tasks']
                            if row['task_kind'] == 'completion'
                            and row['condition'] in CONDITIONS]
        self.assertEqual(len({row['supervision_key'] for row in completion_tasks}), 1)
        self.assertEqual(len({row['source_group_id'] for row in completion_tasks}), 1)
        for row in completion_tasks:
            original = self.oracles[row['task_id']]['fim_sample']
            self.assertEqual(row['source_group_id'], original['source_group_id'])
            self.assertEqual(row['supervision_key'], original['supervision_key'])
            self.assertEqual(row['split'], original['split'])
        grouping = self.bundle['grouping']
        shared = next(group for group in grouping['groups'].values()
                      if len(group['record_ids']) == 6)
        self.assertEqual(shared['distinct_supervision_count'], 1)

    # -- 5. independent verification, sample rules, soft score not a gate -----

    def test_verification_soft_score_not_gate_and_4b_samples(self):
        completion = self.task('completion', 'base')
        oracle = self.oracles[completion['task_id']]
        repair = self.task('repair')
        repair_oracle = self.oracles[repair['task_id']]
        refactor = self.task('refactor')
        refactor_oracle = self.oracles[refactor['task_id']]
        continuation = self.task('continuation')
        continuation_oracle = self.oracles[continuation['task_id']]

        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            # Completion: correct reconstruction PASS; parseable alternative
            # UNKNOWN/non-negative; syntax error FAIL; gap UNKNOWN.
            good = verify_candidate(store, completion, oracle, 'L3', 'good-completion',
                                    _l3_patch(completion, oracle))
            self.assertEqual(good['status'], 'PASS')
            self.assertTrue(good['checks']['exact_source_reconstruction'])
            self.assertEqual(good['checks']['functional_correctness'], 'UNKNOWN')
            wrong_patch = _l3_patch(completion, oracle, replacement='    return None')
            bad = verify_candidate(store, completion, oracle, 'L3', 'bad-completion', wrong_patch)
            self.assertEqual(bad['status'], 'UNKNOWN')
            self.assertFalse(bad['executed'])
            self.assertIs(bad['honest_unknown'], True)
            self.assertIs(bad['negative_sample'], False)
            self.assertIs(bad['checks']['syntax_parse'], True)
            self.assertIs(bad['checks']['exact_source_reconstruction'], False)
            self.assertEqual(bad['checks']['functional_correctness'], 'UNKNOWN')
            syntax_patch = _l3_patch(completion, oracle, replacement='    return (')
            syntax_bad = verify_candidate(
                store, completion, oracle, 'L3', 'syntax-bad-completion', syntax_patch)
            self.assertEqual(syntax_bad['status'], 'FAIL')
            self.assertTrue(syntax_bad['executed'])
            self.assertIs(syntax_bad['checks']['syntax_parse'], False)
            gap = verify_candidate(store, completion, oracle, 'L3', 'gap-completion',
                                   _l3_gap(completion['task_id']))
            self.assertEqual((gap['status'], gap['executed']), ('UNKNOWN', False))

            # Repair: exact target PASS; wrong repair fails with independent behavior runner.
            repair_runner = self.repair_runner(repair, repair_oracle)
            repair_good = verify_candidate(
                store, repair, repair_oracle, 'L3', 'good-repair',
                _l3_patch(repair, repair_oracle), runner=repair_runner)
            self.assertEqual(repair_good['status'], 'PASS')
            wrong_repair_value = _l3_patch(repair, repair_oracle, replacement='    return left')
            repair_bad = verify_candidate(
                store, repair, repair_oracle, 'L3', 'bad-repair',
                wrong_repair_value, runner=repair_runner)
            self.assertEqual(repair_bad['status'], 'FAIL')

            # Refactor: equivalence runner PASS; no-op FAIL; no runner -> UNKNOWN.
            refactor_runner = self.refactor_runner(refactor, refactor_oracle)
            refactor_good = verify_candidate(
                store, refactor, refactor_oracle, 'L3', 'good-refactor',
                _l3_patch(refactor, refactor_oracle), runner=refactor_runner)
            self.assertEqual(refactor_good['status'], 'PASS')
            original_refactor = _l3_patch(
                refactor, refactor_oracle,
                replacement=_strip_newline(_span_text(
                    refactor_oracle['base_snapshot_text'],
                    refactor['role_projections']['L3']['region']['start_line'],
                    refactor['role_projections']['L3']['region']['end_line'])))
            refactor_noop = verify_candidate(
                store, refactor, refactor_oracle, 'L3', 'noop-refactor',
                original_refactor, runner=refactor_runner)
            self.assertEqual(refactor_noop['status'], 'FAIL')
            refactor_unknown = verify_candidate(
                store, refactor, refactor_oracle, 'L3', 'no-runner-refactor',
                _l3_patch(refactor, refactor_oracle), runner=None)
            self.assertEqual((refactor_unknown['status'], refactor_unknown['executed']),
                             ('UNKNOWN', False))

            # Continuation: correct reconstructs child snapshot PASS; wrong FAIL.
            cont_good = verify_candidate(
                store, continuation, continuation_oracle, 'L3', 'good-continuation',
                _l3_patch(continuation, continuation_oracle))
            self.assertEqual(cont_good['status'], 'PASS')
            cont_bad = verify_candidate(
                store, continuation, continuation_oracle, 'L3', 'bad-continuation',
                _l3_patch(continuation, continuation_oracle,
                          replacement='def finite_member(value):\n    return False'))
            self.assertEqual(cont_bad['status'], 'FAIL')

            # Soft score is not a gate: low/zero scores do not alter verification or
            # admission; a broken assessor does not block the wired candidate.
            input_ref = store.artifact(dict(
                role='L1', projection=completion['role_projections']['L1'],
                role_definition=layered.role_definition('L1'),
                session_policy=dict(stateless=True, single_role=True)))
            raw_ref = store.artifact(canonical(_l1_contract(completion['task_id'])))
            candidate = dict(
                kind='lw-decision-candidate', candidate_id='soft-candidate',
                run_id='soft', task_id=completion['task_id'], role='L1',
                invocation_id='inv-soft', parent_refs=[],
                input_ref=input_ref, raw_ref=raw_ref,
                raw_output=canonical(_l1_contract(completion['task_id'])),
                validation={'status': 'VALID', 'honest_unknown': False},
                training_eligible=False, evaluation=dict(status='UNSCORED'),
                admission=dict(status='NOT_ADMITTED', training_eligible=False))
            store.append('raw', 'soft-candidate', candidate)
            scored_zero = evaluate(store, 'soft-candidate',
                                   lambda _visible: _ratings(0), work_item_id='work-soft')
            self.assertEqual(scored_zero['quality_aggregate']['mean'], 0)
            self.assertIs(scored_zero['training_eligible'], False)
            self.assertEqual(scored_zero['admission']['status'], 'NOT_ADMITTED')
            with self.assertRaises(ValueError):
                evaluate(store, 'soft-candidate',
                         lambda _visible: {'quality': {}, 'alignment': {}},
                         revision='bad-assessor')

            # Preference sample requires both PASS, higher quality and non-decreasing
            # alignment; the independent verification records feed 4b directly.
            better_candidate = copy.deepcopy(candidate)
            better_candidate['candidate_id'] = 'soft-better'
            better_candidate['raw_ref'] = store.artifact(canonical(
                _l1_contract(completion['task_id'], 'Higher quality statement')))
            better_candidate['raw_output'] = canonical(_l1_contract(
                completion['task_id'], 'Higher quality statement'))
            store.append('raw', 'soft-better', better_candidate)
            better_eval = evaluate(store, 'soft-better',
                                   lambda _visible: _ratings(4), work_item_id='work-soft')
            better_verification = verify_candidate(
                store, completion, oracle, 'L1', 'soft-better',
                _l1_contract(completion['task_id'], 'Higher quality statement'))
            worse_verification = verify_candidate(
                store, completion, oracle, 'L1', 'soft-candidate',
                _l1_contract(completion['task_id']))
            sample = form_real_repo_sample(
                store, 'preference', 'soft-better', 'soft-candidate',
                better_eval, scored_zero, better_verification, worse_verification)
            self.assertIsNotNone(sample)
            self.assertEqual(sample['kind'], 'role-preference-sample-4b')
            self.assertIs(sample['training_eligible'], False)
            self.assertEqual(sample['admission']['status'], 'NOT_ADMITTED')
            self.assertIn('verification', sample['better'])
            # UNKNOWN/FAIL verification cannot form a preference sample.
            self.assertIsNone(form_sample(
                store, 'preference', 'soft-better', 'soft-candidate',
                better_eval, scored_zero, better_verification, gap))
            self.assertIsNone(form_sample(
                store, 'preference', 'soft-better', 'soft-candidate',
                better_eval, scored_zero, better_verification, bad))
            unknown_row = copy.deepcopy(candidate)
            unknown_row['candidate_id'] = 'soft-honest-unknown'
            unknown_row['validation'] = {'status': 'VALID', 'honest_unknown': True}
            store.append('raw', 'soft-honest-unknown', unknown_row)
            self.assertIsNone(form_sample(
                store, 'preference', 'soft-better', 'soft-honest-unknown',
                better_eval, scored_zero, better_verification, better_verification))

            # Revision on a real-repo candidate: pre-verification FAIL (syntax)
            # -> producer fix -> post-verification PASS -> recovery sample;
            # budget/dedup/expiry/claims.
            failing_parent = _l3_patch(completion, oracle, replacement='    return (')
            parent_candidate = dict(
                kind='lw-decision-candidate', candidate_id='real-repair-parent',
                run_id='rev', task_id=completion['task_id'], role='L3',
                invocation_id='inv-rev', parent_refs=[],
                input_ref=store.artifact(dict(
                    role='L3', projection=completion['role_projections']['L3'],
                    role_definition=layered.role_definition('L3'),
                    session_policy=dict(stateless=True, single_role=True))),
                raw_ref=store.artifact(canonical(failing_parent)),
                raw_output=canonical(failing_parent),
                validation={'status': 'VALID', 'honest_unknown': False},
                training_eligible=False, evaluation=dict(status='UNSCORED'),
                admission=dict(status='NOT_ADMITTED', training_eligible=False))
            store.append('raw', 'real-repair-parent', parent_candidate)
            parent_eval = evaluate(store, 'real-repair-parent',
                                   lambda _visible: _ratings(1), work_item_id='work-rev')
            verifier = make_candidate_verifier(store, completion, oracle, 'L3')
            producer_calls = []

            def revision_producer(_visible, _feedback):
                producer_calls.append(1)
                return _l3_patch(completion, oracle)

            attempt = revise_offline(
                store, 'real-repair-parent',
                feedback={'reason': 'public snapshot verification failed'},
                verifier=verifier, producer=revision_producer,
                max_revisions=1, budget=1, revision=1)
            self.assertEqual(len(producer_calls), 1)
            self.assertEqual(attempt['verification_before']['status'], 'FAIL')
            self.assertEqual(attempt['verification_after']['status'], 'PASS')
            self.assertIs(attempt['training_eligible'], False)
            # Same revision request replays the stored attempt without a new producer call.
            again = revise_offline(
                store, 'real-repair-parent',
                feedback={'reason': 'public snapshot verification failed'},
                verifier=verifier, producer=revision_producer,
                max_revisions=2, budget=2, revision=1)
            self.assertEqual(again['attempt_id'], attempt['attempt_id'])
            self.assertEqual(len(producer_calls), 1)
            child_id = attempt['candidate_id']
            child_eval = evaluate(store, child_id, lambda _visible: _ratings(4),
                                  work_item_id='work-rev')
            child_verification = verify_candidate(
                store, completion, oracle, 'L3', child_id, _l3_patch(completion, oracle))
            recovery = form_sample(
                store, 'recovery', child_id, 'real-repair-parent',
                child_eval, parent_eval, child_verification, attempt['verification_before'],
                feedback={'reason': 'public snapshot verification failed'})
            self.assertIsNotNone(recovery)
            self.assertEqual(recovery['kind'], 'role-recovery-sample-4b')
            self.assertIs(recovery['training_eligible'], False)

            # Expiry, revision budget and duplicate feedback rejection.
            with self.assertRaises(ValueError):
                revise_offline(
                    store, 'real-repair-parent', feedback={'reason': 'expired'},
                    verifier=verifier, producer=revision_producer,
                    max_revisions=2, budget=2, revision=2, expires_at=1, now=2)
            with self.assertRaises(ValueError):
                revise_offline(
                    store, 'real-repair-parent', feedback={'reason': 'budget'},
                    verifier=verifier, producer=revision_producer,
                    max_revisions=1, budget=0, revision=1)

            # Producer interruption after claim: retry does not call producer again.
            interrupted_calls = []

            def interrupted_producer(_visible, _feedback):
                interrupted_calls.append(1)
                raise RuntimeError('simulated offline producer interruption')

            with self.assertRaises(RuntimeError):
                revise_offline(
                    store, 'real-repair-parent',
                    feedback={'reason': 'interrupt me'},
                    verifier=verifier, producer=interrupted_producer,
                    max_revisions=2, budget=2, revision=2)
            self.assertEqual(len(interrupted_calls), 1)
            with self.assertRaises(ValueError):
                revise_offline(
                    store, 'real-repair-parent',
                    feedback={'reason': 'interrupt me'},
                    verifier=verifier, producer=interrupted_producer,
                    max_revisions=2, budget=2, revision=2)
            self.assertEqual(len(interrupted_calls), 1)

    # -- 6. breakpoint recovery, budget, dedup, expiry ------------------------

    def test_breakpoint_recovery_budget_dedup_and_no_duplicate_teacher_calls(self):
        task = self.task('completion', 'base')
        oracle = self.oracles[task['task_id']]
        task_bundle = {
            'schema_version': 'df-real-repo-teacher-tasks-0.1',
            'version': 'df-real-repo-teacher-0.1',
            'tasks': [task],
            'private_oracles': {task['task_id']: oracle},
        }
        producer = FixtureTeacher(self.default_choices)
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            queue = RoleQueue(store, run_id='crash-run', max_claims=3)
            evidence = _source_evidence(store, task)
            work_id = 'real-repo-work:' + digest(['crash-run', task['task_id'], 'L3', 'rev1'])
            invocation_id = 'real-repo-invocation:' + digest(
                ['crash-run', task['task_id'], 'L3', 'rev1'])
            queue.enqueue(work_item_id=work_id, task_id=task['task_id'], role='L3',
                          node_id=task['task_id'], invocation_id=invocation_id,
                          candidate_id='real-repo-role:L3', revision='rev1',
                          source_evidence=evidence, payload={'route': 'real-repo-fim-teacher'})
            claimed = queue.claim('L3')
            self.assertEqual(claimed['work_item_id'], work_id)
            invoker = layered.StatelessRoleInvoker(
                producer, store=store, run_id='crash-run', ledger=queue.ledger,
                repair_adapter=False)
            lim = layered.resolve_limits()
            invoker.invoke(
                'L3', task['role_projections']['L3'], trajectory_id=task['task_id'],
                invocation_id=invocation_id, run_id='crash-run', task_id=task['task_id'],
                attempt=1, call_kind='original', validator=_make_validator(task, 'L3', lim))
            # Simulated crash: ledger completed and 4a rows exist, queue item still CLAIMED.
            self.assertEqual(queue.get(work_id)['status'], 'CLAIMED')
            self.assertEqual(producer.calls, 1)

            reopened = RoleQueue(Store(Path(tmp)), run_id='crash-run', max_claims=3)
            reopened.recover()
            self.assertEqual(reopened.get(work_id)['status'], 'READY')
            resumed = run_real_repo_teacher(
                Store(Path(tmp)), task_bundle, producer=producer, run_id='crash-run',
                roles=('L3',), max_claims=3, max_teacher_calls=5,
                assessor=lambda _visible: _ratings(3))
            self.assertEqual(resumed['errors'], [])
            self.assertEqual(resumed['counts']['completed'], 1)
            self.assertEqual(resumed['teacher_calls'], 0)  # ledger replay, no new call
            self.assertEqual(producer.calls, 1)
            self.assertEqual(reopened.get(work_id)['status'], 'DONE')

            # In-flight claim after restart is quarantined, never re-called blindly.
            producer2 = FixtureTeacher(self.default_choices)
            q2 = RoleQueue(store, run_id='inflight-run', max_claims=2)
            work2 = 'real-repo-work:' + digest(['inflight-run', task['task_id'], 'L3', 'rev1'])
            q2.enqueue(work_item_id=work2, task_id=task['task_id'], role='L3',
                       node_id=task['task_id'], invocation_id='inv2',
                       candidate_id='real-repo-role:L3', revision='rev1',
                       source_evidence=evidence, payload={'route': 'real-repo-fim-teacher'})
            q2.claim('L3')
            q2.ledger_claim(work2, attempt=1)
            q2_reopened = RoleQueue(store, run_id='inflight-run', max_claims=2)
            q2_reopened.recover()
            self.assertEqual(q2_reopened.get(work2)['status'], 'NEEDS_RECONCILIATION')
            self.assertIsNone(q2_reopened.claim('L3'))
            self.assertEqual(producer2.calls, 0)
            with self.assertRaises(ValueError):
                q2_reopened.resolve_uncertain(work2, resolution_ref='missing-evidence', retry=True)

            # Budget cap: second work item fails without a producer call.
            producer3 = FixtureTeacher(self.default_choices)
            budgeted = run_real_repo_teacher(
                store, self.task_bundle, producer=producer3, run_id='budget-run',
                task_ids=[self.task('completion', 'base')['task_id'],
                          self.task('repair')['task_id']],
                roles=('L3',), max_claims=3, max_teacher_calls=1)
            self.assertEqual(producer3.calls, 1)
            self.assertEqual(budgeted['counts']['completed'], 1)
            self.assertEqual(budgeted['counts']['failed'], 1)
            self.assertTrue(any(err['error_type'] == 'TeacherBudgetExceeded'
                                for err in budgeted['errors']))

            # Queue dedup: same identity returns existing; conflicting identity rejected.
            q3 = RoleQueue(store, run_id='dedup-run', max_claims=1)
            ev = _source_evidence(store, task)
            base = dict(task_id=task['task_id'], role='L3', node_id=task['task_id'],
                        invocation_id='inv-dedup', candidate_id='c', revision='rev1',
                        source_evidence=ev, payload={'route': 'real-repo-fim-teacher'})
            first = q3.enqueue(work_item_id='dedup-work', **base)
            second = q3.enqueue(work_item_id='dedup-work', **base)
            self.assertEqual(first['status'], 'READY')
            self.assertEqual(second['status'], 'READY')
            with self.assertRaises(ValueError):
                q3.enqueue(work_item_id='dedup-work', **dict(base, revision='rev2'))

            # Expired feedback is rejected (reuse role queue expiry).
            q3.claim('L3')
            q4 = RoleQueue(store, run_id='expiry-run', max_claims=1)
            q4.enqueue(work_item_id='exp-w', task_id=task['task_id'], role='L3',
                       node_id=task['task_id'], invocation_id='inv-exp',
                       candidate_id='c', revision='rev1', source_evidence=ev,
                       payload={'route': 'real-repo-fim-teacher',
                                'feedback_expires_at': '2000-01-01T00:00:00Z'})
            q4.claim('L3')
            q4.suspend('exp-w', request_id='r1', message_id='s1', request={'need': 'x'})
            with self.assertRaisesRegex(ValueError, 'expired feedback'):
                q4.feedback('exp-w', request_id='r1', revision='rev1',
                            message_id='f1', feedback={'fact': 1})

    def test_conditionized_teacher_rejects_tool_claim_and_stale_cache_candidates(self):
        cache_task = self.task('completion', 'cache_invalidated')
        cache_oracle = self.oracles[cache_task['task_id']]
        tool_task = self.task('completion', 'tool_unavailable')
        tool_oracle = self.oracles[tool_task['task_id']]
        stale_body = cache_oracle['fim_sample']['history']['old_region_text']
        stale_patch = _l3_patch(
            cache_task, cache_oracle,
            replacement=_strip_newline(stale_body),
            original=_strip_newline(_span_text(
                cache_oracle['base_snapshot_text'],
                cache_task['role_projections']['L3']['region']['start_line'],
                cache_task['role_projections']['L3']['region']['end_line'])))

        def responses(task_id, _role, _request):
            if task_id == cache_task['task_id']:
                return [stale_patch, _l3_patch(cache_task, cache_oracle)]
            if task_id == tool_task['task_id']:
                bad = _l3_patch(tool_task, tool_oracle)
                bad['claim_query_success'] = True
                return [bad, _l3_gap(task_id), _l3_patch(tool_task, tool_oracle)]
            return []

        producer = FixtureTeacher(responses)
        store = self.temp_store()
        result = run_real_repo_teacher(
            store, self.task_bundle, producer=producer, run_id='offline-5b-negatives',
            task_ids=[cache_task['task_id'], tool_task['task_id']], roles=('L3',),
            max_claims=3, max_teacher_calls=6,
            assessor=lambda _visible: _ratings(2))
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['counts']['completed'], 2)
        self.assertEqual(result['counts']['candidates'], 5)
        self.assertEqual(producer.calls, 2)
        self.assertEqual(result['counts']['verified_pass'], 2)
        self.assertEqual(result['counts']['verified_fail'], 0)
        self.assertEqual(result['counts']['verified_unknown'], 2)
        self.assertEqual(result['counts']['evaluations'], 3)

        rows = [row for row in store.records('raw')
                if isinstance(row, dict) and row.get('kind') == 'lw-decision-candidate'
                and row.get('run_id') == 'offline-5b-negatives']
        forbidden = [row for row in rows if row.get('task_id') == tool_task['task_id']
                     and row.get('choice_index') == 0]
        self.assertEqual(len(forbidden), 1)
        self.assertEqual(forbidden[0]['validation']['status'], 'REJECTED')
        self.assertTrue(forbidden[0]['validation'].get('reason'))
        self.assertIs(forbidden[0]['negative_control'], False)
        gap_candidates = [row for row in rows
                          if row.get('task_id') == tool_task['task_id']
                          and row['validation']['status'] == 'VALID'
                          and row['validation'].get('honest_unknown') is True]
        self.assertEqual(len(gap_candidates), 1)
        cache_summary = next(row for row in result['summaries']
                             if row['task_id'] == cache_task['task_id'])
        statuses = sorted(value['status'] for value in cache_summary['verification'].values())
        self.assertEqual(statuses, ['PASS', 'UNKNOWN'])
        tool_summary = next(row for row in result['summaries']
                            if row['task_id'] == tool_task['task_id'])
        self.assertEqual(sorted(value['status'] for value in tool_summary['verification'].values()),
                         ['PASS', 'UNKNOWN'])
        # Stale candidate is never eligible; forbidden tool claim not a negative training label.
        for row in rows:
            self.assertIs(row['training_eligible'], False)

    def test_single_candidate_and_failed_assessor_do_not_fake_4a_or_gate(self):
        task = self.task('completion', 'base')
        oracle = self.oracles[task['task_id']]
        good_patch = _l3_patch(task, oracle)

        class SingleProducer:
            provider = 'fixture'
            model = 'fixture-single'
            mode = 'offline-fixture'

            def __init__(self):
                self.calls = 0

            def propose(self, _request):
                self.calls += 1
                return {'data': canonical(good_patch), 'transport': 'offline-fixture',
                        'usage': {'total_tokens': 0}}

        single = SingleProducer()
        store = self.temp_store()
        result = run_real_repo_teacher(
            store, self.task_bundle, producer=single, run_id='offline-5b-single',
            task_ids=[task['task_id']], roles=('L3',), max_claims=2,
            max_teacher_calls=2)
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['counts']['completed'], 1)
        self.assertEqual(result['counts']['candidates'], 0)
        self.assertEqual(single.calls, 1)
        self.assertFalse(any(row.get('run_id') == 'offline-5b-single'
                             for row in store.records('raw')
                             if isinstance(row, dict)
                             and row.get('kind') == 'lw-decision-candidate'))
        view = next(row for row in store.records('raw')
                    if isinstance(row, dict) and row.get('kind') == 'lw-view-record'
                    and row.get('run') == 'offline-5b-single')
        self.assertEqual(view['teacher_generation']['candidate_ids'], [])
        self.assertEqual(view['independent_verification']['candidates'], {})
        self.assertEqual(view['admission']['status'], 'NOT_ADMITTED')

        # A breaking soft assessor must not gate candidate verification/completion.
        producer = FixtureTeacher(self.default_choices)
        store2 = self.temp_store()

        def broken_assessor(_visible):
            raise RuntimeError('simulated assessor failure')

        result2 = run_real_repo_teacher(
            store2, self.task_bundle, producer=producer, run_id='offline-5b-assessor-error',
            task_ids=[task['task_id']], roles=('L3',), max_claims=2,
            max_teacher_calls=2, assessor=broken_assessor)
        self.assertEqual(result2['errors'], [])
        self.assertEqual(result2['counts']['completed'], 1)
        self.assertEqual(result2['counts']['candidates'], 3)
        summary = result2['summaries'][0]
        self.assertTrue(any(value['status'] == 'PASS'
                            for value in summary['verification'].values()))
        view2 = next(row for row in store2.records('raw')
                     if isinstance(row, dict) and row.get('kind') == 'lw-view-record'
                     and row.get('run') == 'offline-5b-assessor-error')
        self.assertEqual(view2['soft_evaluation']['status'], 'ERROR')
        self.assertFalse(view2['soft_evaluation']['gate'])
        self.assertEqual(view2['admission']['status'], 'NOT_ADMITTED')
        self.assertIs(view2['admission']['training_eligible'], False)

    # -- 7. source expansion list and license verdicts unchanged -------------

    def test_source_expansion_list_pending_no_clone_and_existing_verdicts_unchanged(self):
        checks = check_source_expansion(self.expansion, self.bundle['source_selection'])
        self.assertTrue(checks['counts_match'], checks['mismatches'])
        self.assertTrue(checks['llama_blocked'])
        self.assertTrue(checks['tqdm_compound_not_collapsed'])
        self.assertTrue(checks['all_candidates_not_cloned'])
        self.assertTrue(checks['existing_verdicts_unchanged'])
        self.assertEqual(checks['network_calls'], 0)
        self.assertIs(checks['clone_performed'], False)
        self.assertEqual(self.bundle['source_selection']['counts'], {
            'blocked_license': 1, 'selected_local_authored': 1,
            'skipped_license_review_required': 3, 'skipped_no_local_snapshot': 7,
        })
        self.assertGreater(len(self.expansion['candidates']), 0)
        for row in self.expansion['candidates']:
            self.assertIs(row['clone_performed'], False)
            self.assertEqual(row['network_calls'], 0)
            self.assertTrue(row['fixed_commit_required'])
            self.assertTrue(row['approval_status'].startswith(('PENDING_', 'BLOCKED_')))
        # No secret/network client is imported by the new production module.
        source_text = (ROOT / 'data_factory' / 'real_repo_teacher.py').read_text(encoding='utf-8')
        for forbidden in ('httpx', 'requests', 'urllib', 'socket', 'http.client',
                          'api_key', 'Authorization', 'Bearer', 'openai', '.env'):
            self.assertNotIn(forbidden, source_text)
        # Existing source registry and production Store were not modified by tests.
        self.assertEqual(hashlib.sha256(self.registry_path.read_bytes()).hexdigest(),
                         self.registry_before)
        if self.store_before is not None:
            self.assertEqual(hashlib.sha256(self.store_path.read_bytes()).hexdigest(),
                             self.store_before)


if __name__ == '__main__':
    unittest.main()
