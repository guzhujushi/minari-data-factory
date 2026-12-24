"""Offline acceptance for the lw/0.1 compact view (proposal §3/§4/§6/§7-C).

All fixtures are local; no network, real model, Store mutation of frozen data,
or training export is created.  Every asserted decision record is explicitly
training_eligible=False where it carries such a field.
"""
import copy
import json
import unittest

from jsonschema import Draft202012Validator

from behavior_proto import profile as python_profile
from data_factory import l2_behavior_plan as bp
from data_factory import language_view as lv
from data_factory import layered_harness as layered
from data_factory import lightweight as lw
from data_factory.common.schema import digest


SCOPE = 'projectA'
PROFILE = 'py312r3'


def _l1(**changes):
    value = {
        'kind': 'l1_formal_goal_contract',
        'target': 'node1',
        'goal': {'statement': 'Return x', 'obligations': []},
        'contract': {
            'inputs': [{'name': 'x', 'type': {'builtin': 'int'}}],
            'output': {'builtin': 'int'},
            'requires': [],
            'ensures': [{'predicate': 'result equals x'}],
            'effects': [],
        },
        'holes': [],
    }
    value.update(changes)
    return value


def _snapshot(**changes):
    value = {'scope': SCOPE, 'profile': PROFILE}
    value.update(changes)
    return value


def _bcs(l1=None, snapshot=None):
    return lw.project_bcs(l1 or _l1(), snapshot or _snapshot())


def _candidate(alias_id='demo.clean', *, formal=True, reference=False,
               allowed=True, revision=1, effects=None, outputs=None):
    permission = {
        'formal_candidate': bool(formal and not reference),
        'reference_only': bool(reference or not formal),
        'plan_reference_allowed': bool(allowed and formal and not reference),
        'binding_authorized': False,
        'executable': False,
        'mutually_exclusive': True,
    }
    value = {
        'id': alias_id,
        'revision': revision,
        'candidate_class': ('formal_candidate' if formal and not reference else
                            'reference_candidate'),
        'permission': permission,
        'binding_authorized': False,
        'executable': False,
        'runtime_revalidation_required': True,
        'description': 'Fixture candidate',
        'effects': list(effects or []),
        'compatibility': {
            'status': 'PASS', 'scope': 'whole_task', 'whole_task': {
                'scope': 'whole_task', 'status': 'PASS',
                'reason_code': 'fixture', 'reason': 'fixture',
                'contract_available': True, 'authority': 'executor_contract',
                'binding_authorized': False, 'executable': False,
            }, 'sub_behaviors': [], 'hard_blockers': [],
        },
    }
    if outputs is not None:
        value['output'] = copy.deepcopy(outputs)
    return value


def _projection(*, bcs=None, candidates=None, node_id='node1', **changes):
    value = {
        'node_id': node_id,
        'bcs': bcs or _bcs(),
        'symbol_scope': layered.external_symbol_scope([], evidence='task_signature'),
        'candidates': candidates if candidates is not None else {},
    }
    value.update(changes)
    return value


def _plan(steps, return_ref=None):
    if return_ref is None:
        return_ref = steps[-1]['out']
    return {'kind': lw.PLAN_KIND, 'steps': copy.deepcopy(steps), 'return': return_ref}


def _complete_proposal(name='demo_local', target='node1'):
    return {
        'kind': 'primitive_suggestion',
        'name': name,
        'needed_function': 'Return the input unchanged',
        'use_case': 'Local bounded behavior acceptance',
        'inputs': [{'builtin': 'int'}],
        'output': {'builtin': 'int'},
        'requires': [],
        'ensures': ['result equals x'],
        'effects': [],
        'applicability': 'Fixture integer identity',
        'gap_reason': 'No authorized primitive',
        'possible_providers': ['L3 local implementation'],
        'validation_plan': 'Independent fixture test',
        'related_task': target,
        'related_failures': [],
    }


class Python312ViewTests(unittest.TestCase):
    def test_describe_uses_only_frozen_profile_and_distinguishes_domains(self):
        view = lv.Python312View()
        before = (copy.deepcopy(python_profile.PROFILE),
                  set(python_profile.BUILTINS), set(python_profile.OPS))
        self.assertIsInstance(view, lv.LanguageView)
        int_desc = view.describe('int', {})
        bool_desc = view.describe('bool', {})
        str_desc = view.describe('str', {})
        none_desc = view.describe('None', {})
        list_desc = view.describe('list[int]', {})
        optional_desc = view.describe('int | None', {})
        self.assertEqual(int_desc['domain'], 'python-3.12:r3:int')
        self.assertEqual(int_desc['match'], 'exact')
        self.assertFalse(int_desc['nullable'])
        self.assertEqual(bool_desc['domain'], 'python-3.12:r3:bool')
        self.assertNotEqual(int_desc['domain'], bool_desc['domain'])
        self.assertEqual(bool_desc['match'], 'exact')
        self.assertFalse(bool_desc['nullable'])
        self.assertEqual(str_desc['domain'], 'python-3.12:r3:str')
        self.assertFalse(str_desc['nullable'])
        self.assertTrue(none_desc['nullable'])
        self.assertEqual(none_desc['domain'], 'python-3.12:r3:none')
        self.assertEqual(list_desc['match'], 'exact')
        self.assertIn('sequence_exact', list_desc['traits'])
        self.assertTrue(optional_desc['nullable'])
        self.assertIn('optional', optional_desc['domain'])
        # Core BUILTINS/OPS alone do not make dict/set/custom protocols exact.
        for dynamic_ref in ('dict[str, int]', 'set[int]', 'CustomType', 'Awaitable[int]'):
            self.assertEqual(view.describe(dynamic_ref, {})['match'], 'dynamic')
        # Project evidence confirms applicability; it cannot add a new core type.
        scope = {'type_descriptions': {
            'MyInt': {'type': {'builtin': 'int'}, 'domain': 'python-3.12:r3:int'},
            'SubInt': {'type': {'builtin': 'int'}, 'match': 'subtype',
                       'project_evidence': ['declaration:SubInt']},
        }}
        self.assertEqual(view.describe('MyInt', scope)['domain'], 'python-3.12:r3:int')
        self.assertEqual(view.describe('SubInt', scope)['match'], 'subtype')
        after = (python_profile.PROFILE, set(python_profile.BUILTINS), set(python_profile.OPS))
        self.assertEqual(before, after)

    def test_supports_strict_local_unknown_boundaries(self):
        view = lv.Python312View()
        scope = {
            'input_types': {'x': {'builtin': 'int'}},
            'allowed_effects': [],
            'candidates': {
                'p1': dict(_candidate(outputs={'builtin': 'int'}), strict_eligible=True,
                           template='trusted formal template'),
                'p2': _candidate('demo.ref', formal=False, reference=True,
                                 allowed=False),
            },
        }
        strict_step = {'in': ['x'], 'use': 'p1', 'out': 'y', 'checks': ['c1'], 'effects': []}
        self.assertEqual(view.supports(strict_step, scope), 'strict')
        local_step = {'in': ['x'], 'do': 'return x', 'out': 'y', 'checks': ['c1']}
        self.assertEqual(view.supports(local_step, scope), 'local')
        # Missing strict template or reference-only candidate cannot be strict.
        no_template = copy.deepcopy(scope)
        no_template['candidates']['p1'].pop('strict_eligible')
        no_template['candidates']['p1'].pop('template')
        self.assertEqual(view.supports(strict_step, no_template), 'unknown')
        self.assertEqual(view.supports({**strict_step, 'use': 'p2'}, scope), 'unknown')
        # Asynchronous/dynamic/custom protocol defaults to unknown.
        self.assertEqual(view.supports({**local_step, 'async': True}, scope), 'unknown')
        self.assertEqual(view.supports(local_step, {**scope, 'dynamic_binding': True}), 'unknown')
        self.assertEqual(view.supports(
            {'in': ['obj'], 'do': 'custom(obj)', 'out': 'y', 'checks': ['c1']}, scope), 'unknown')
        self.assertEqual(view.supports({**strict_step, 'when': 'w', 'otherwise': 'x'}, scope), 'unknown')

    def test_to_body_requires_complete_mapping_and_never_returns_half_body(self):
        view = lv.Python312View()
        plan = _plan([{'in': ['x'], 'use': 'p1', 'out': 'y', 'checks': ['c1']}])
        approved = {'p1': {'body': [{'op': 'return', 'value': {'ref': '$in0'}}]}}
        body = view.to_body(plan, approved)
        self.assertEqual(body, [{'op': 'return', 'value': {'ref': 'x'}}])
        self.assertEqual(plan['steps'][0]['in'], ['x'])
        # Missing template, unknown placeholder, local do, or multi-step without
        # symbol map returns None rather than submitting a partial body.
        self.assertIsNone(view.to_body(plan, {}))
        self.assertIsNone(view.to_body(plan, {'p1': {'body': [{'op': 'return', 'value': {'ref': '$missing'}}]}}))
        self.assertIsNone(view.to_body(_plan([{'in': ['x'], 'do': 'x', 'out': 'y', 'checks': ['c1']}]), approved))
        two = _plan([
            {'in': ['x'], 'use': 'p1', 'out': 'a', 'checks': ['c1']},
            {'in': ['a'], 'use': 'p1', 'out': 'y', 'checks': ['c1']},
        ])
        self.assertIsNone(view.to_body(two, approved))
        failing = {'p1': {'body': [{'op': 'return', 'value': {'ref': '$in0'}}],
                          'validate': lambda _body: False}}
        self.assertIsNone(view.to_body(plan, failing))


class LightweightSchemaTests(unittest.TestCase):
    def test_five_root_schemas_validate_proposal_examples_and_are_closed(self):
        for name in ('Fact', 'BCS', 'Plan', 'Check', 'Event', 'root'):
            Draft202012Validator.check_schema(lw.schema_for_view(name))
        fact = {'value': '输入为字符串列表', 'knowledge': 'KNOWN',
                'refs': ['e'], 'critical': True}
        bcs = {
            'goal': '求最长公共连续段长度',
            'inputs': {'left': 'Strings', 'right': 'Strings'},
            'result': 'Int',
            'terms': {'c': '返回最长公共连续段长度，空输入为零'},
            'requires': [], 'ensures': ['c'], 'effects': [],
            'facts': {'domain': copy.deepcopy(fact)},
            'scope': SCOPE, 'profile': PROFILE,
        }
        plan = {
            'kind': 'l2_behavior_plan_v2',
            'steps': [{'in': ['left', 'right'],
                       'do': '比较连续相等区间并返回最大长度',
                       'out': 'length', 'checks': ['c']}],
            'return': 'length',
        }
        check = {'scope': 'businessRunA', 'status': 'PASS', 'refs': ['receiptA']}
        event = {
            'origin': 'L2', 'node': 'node1', 'resume': 'node1', 'to': 'L3',
            'category': 'CAPABILITY_GAP', 'reason': 'noBinding', 'blocked': False,
            'refs': ['c'], 'rules': ['c'], 'route': 'SUGGEST',
        }
        for root, value in (('Fact', fact), ('BCS', bcs), ('Plan', plan),
                            ('Check', check), ('Event', event)):
            Draft202012Validator(lw.schema_for_view(root)).validate(value)
        # Unknown field and structural exclusions are closed.
        for root, value in (('Fact', fact), ('BCS', bcs), ('Plan', plan),
                            ('Check', check), ('Event', event)):
            bad = copy.deepcopy(value)
            bad['unexpected'] = True
            with self.subTest(root=root):
                with self.assertRaises(Exception):
                    Draft202012Validator(lw.schema_for_view(root)).validate(bad)
        both = copy.deepcopy(plan)
        both['steps'][0]['use'] = 'p1'
        with self.assertRaises(Exception):
            Draft202012Validator(lw.schema_for_view('Plan')).validate(both)
        no_fallback = copy.deepcopy(plan)
        no_fallback['steps'][0]['when'] = 'flag'
        with self.assertRaises(Exception):
            Draft202012Validator(lw.schema_for_view('Plan')).validate(no_fallback)
        empty_checks = copy.deepcopy(plan)
        empty_checks['steps'][0]['checks'] = []
        with self.assertRaises(Exception):
            Draft202012Validator(lw.schema_for_view('Plan')).validate(empty_checks)
        with self.assertRaises(ValueError):
            lw.schema_for_view('NotARoot')

    def test_text_id_array_and_limited_json_boundaries(self):
        plan = _plan([{'in': [], 'do': 'x', 'out': 'r', 'checks': ['c']}])
        Draft202012Validator(lw.schema_for_view('Plan')).validate(plan)
        too_long_id = _plan([{ 'in': [], 'do': 'x', 'out': 'A' * 49, 'checks': ['c']}])
        with self.assertRaises(Exception):
            Draft202012Validator(lw.schema_for_view('Plan')).validate(too_long_id)
        too_long_text = _plan([{ 'in': [], 'do': 'x' * 513, 'out': 'r', 'checks': ['c']}])
        with self.assertRaises(Exception):
            Draft202012Validator(lw.schema_for_view('Plan')).validate(too_long_text)
        too_many_steps = _plan([{'in': [], 'do': 'x', 'out': f'r{i}', 'checks': ['c']}
                                for i in range(33)])
        with self.assertRaises(Exception):
            Draft202012Validator(lw.schema_for_view('Plan')).validate(too_many_steps)
        # JSON limits are enforced before decode and duplicate/nonfinite rejected.
        self.assertEqual(lw.parse_json('{"a":1}'), {'a': 1})
        for text in ('{"a":1,"a":2}', '{"a":NaN}', '{"a":Infinity}',
                     '[' * 40 + '0' + ']' * 40, '{"a":1}' + ' ' * 200):
            kwargs = {'max_bytes': 100} if ' ' in text else {}
            with self.subTest(text=text[:30]):
                with self.assertRaises(ValueError):
                    lw.parse_json(text, **kwargs)
        self.assertEqual(lw.validate_json_limits({'a': [1, 2]}, max_depth=3), {'a': [1, 2]})


class ProjectionAndLinksTests(unittest.TestCase):
    def test_project_bcs_preserves_terms_assumptions_and_type_refs(self):
        l1 = _l1(assumptions=['x is an int'])
        snapshot = _snapshot(types={'Int': {'type': {'builtin': 'int'},
                                           'domain': 'python-3.12:r3:int'}})
        bcs = lw.project_bcs(l1, snapshot)
        self.assertEqual(bcs['goal'], 'Return x')
        self.assertEqual(bcs['inputs'], {'x': 'Int'})
        self.assertEqual(bcs['result'], 'Int')
        self.assertEqual(bcs['ensures'], ['c1'])
        self.assertEqual(bcs['terms'], {'c1': 'result equals x'})
        self.assertEqual(bcs['facts']['a1']['knowledge'], 'ASSUMED')
        self.assertIs(bcs['facts']['a1']['critical'], False)
        self.assertEqual(bcs['scope'], SCOPE)
        self.assertEqual(bcs['profile'], PROFILE)
        Draft202012Validator(lw.schema_for_view('BCS')).validate(bcs)
        self.assertIsNone(lw.validate_links(bcs, snapshot))
        # No mutation of caller values.
        self.assertNotIn('assumptions', bcs)
        self.assertEqual(l1['assumptions'], ['x is an int'])

    def test_goal_obligations_and_type_refs_are_preserved(self):
        l1 = _l1()
        l1['goal']['obligations'] = ['keep order']
        l1['contract']['inputs'][0]['type'] = {'type_ref': 'Int'}
        l1['contract']['output'] = {'type_ref': 'Int'}
        snapshot = _snapshot(types={'Int': {'type': {'builtin': 'int'},
                                           'domain': 'python-3.12:r3:int'}})
        bcs = lw.project_bcs(l1, snapshot)
        self.assertEqual(bcs['inputs'], {'x': 'Int'})
        self.assertEqual(bcs['result'], 'Int')
        self.assertIn('keep order', bcs['terms'].values())
        self.assertEqual(len(bcs['ensures']), 2)
        self.assertIsNone(lw.validate_links(bcs, snapshot))

    def test_oversized_clause_is_sharded_without_truncation(self):
        long_text = ('keep order; ' * 60).strip()
        self.assertGreater(len(long_text), 512)
        l1 = _l1(contract={
            'inputs': [{'name': 'x', 'type': {'builtin': 'int'}}],
            'output': {'builtin': 'int'}, 'requires': [],
            'ensures': [{'predicate': long_text}], 'effects': [],
        })
        bcs = lw.project_bcs(l1, _snapshot())
        refs = bcs['ensures']
        self.assertGreaterEqual(len(refs), 2)
        self.assertTrue(all(len(bcs['terms'][ref]) <= 512 for ref in refs))
        self.assertEqual(''.join(bcs['terms'][ref] for ref in refs), long_text)
        self.assertIsNone(lw.validate_links(bcs, _snapshot()))

    def test_project_bcs_blocks_unresolved_critical_hole_and_effect_hole(self):
        l1 = _l1(contract={'inputs': [{'name': 'x', 'type': {'hole': 'H1'}}],
                           'output': {'builtin': 'int'}, 'requires': [],
                           'ensures': [{'predicate': 'result equals x'}], 'effects': []},
                 holes=[{'id': 'H1', 'kind': 'input', 'description': 'type',
                         'blocking': True}])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.project_bcs(l1, _snapshot())
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_UNRESOLVED_CRITICAL_HOLE')
        # A Runtime-supplied resolved hole may materialize.
        resolved = lw.project_bcs(l1, _snapshot(resolved_holes={'H1': {'builtin': 'int'}}))
        self.assertEqual(resolved['inputs'], {'x': 'ty_int'})
        effect_hole = _l1(holes=[{'id': 'H2', 'kind': 'effect',
                                  'description': 'effect status', 'blocking': False}])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.project_bcs(effect_hole, _snapshot())
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_UNRESOLVED_EFFECT')

    def test_bcs_fact_term_and_type_links_fail_closed(self):
        snapshot = _snapshot(
            types={'Strings': {'description': 'string list'}, 'Int': {'description': 'integer'}},
            evidence_refs=['e'])
        bcs = {
            'goal': 'goal', 'inputs': {'left': 'Strings'}, 'result': 'Int',
            'terms': {'c': 'clause'}, 'requires': [], 'ensures': ['c'], 'effects': [],
            'facts': {'domain': {'value': 'input is a list', 'knowledge': 'KNOWN',
                                 'refs': ['e'], 'critical': True}},
            'scope': SCOPE, 'profile': PROFILE,
        }
        self.assertIsNone(lw.validate_links(bcs, snapshot))
        # KNOWN without source.
        no_source = copy.deepcopy(bcs)
        no_source['facts']['domain']['refs'] = []
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(no_source, snapshot)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_KNOWN_WITHOUT_SOURCE')
        # Bare digest is not a term.
        bare = copy.deepcopy(bcs)
        bare['terms']['c'] = 'a' * 64
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(bare, snapshot)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_BARE_HASH')
        # Uncovered term and overlapping groups.
        uncovered = copy.deepcopy(bcs)
        uncovered['terms']['x'] = 'extra'
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(uncovered, snapshot)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_TERM_COVERAGE')
        overlap = copy.deepcopy(bcs)
        overlap['requires'] = ['c']
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(overlap, snapshot)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_TERM_GROUP_OVERLAP')
        # Dangling type ref and unresolved profile.
        dangling = copy.deepcopy(bcs)
        dangling['inputs']['left'] = 'MissingType'
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(dangling, snapshot)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_TYPE_UNRESOLVED')
        wrong_profile = copy.deepcopy(bcs)
        wrong_profile['profile'] = 'missing'
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(wrong_profile, snapshot)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_PROFILE_UNRESOLVED')

    def test_plan_links_reject_duplicate_shadow_unprojected_and_reference_only_use(self):
        bcs = _bcs()
        proj = _projection(bcs=bcs, candidates={
            'p1': _candidate(),
            'p2': _candidate('demo.ref', formal=False, reference=True, allowed=False),
        })
        good = _plan([{'in': ['x'], 'do': 'return x', 'out': 'result', 'checks': ['c1']}])
        self.assertIsNone(lw.validate_links(good, proj))
        duplicate = _plan([
            {'in': ['x'], 'do': 'a', 'out': 'result', 'checks': ['c1']},
            {'in': ['x'], 'do': 'b', 'out': 'result', 'checks': ['c1']},
        ])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(duplicate, proj)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_DUPLICATE_OUT')
        shadow = _plan([{'in': ['x'], 'do': 'a', 'out': 'x', 'checks': ['c1']}])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(shadow, proj)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_OUTPUT_SHADOWS_EXTERNAL')
        unprojected = _plan([{'in': ['x'], 'use': 'nope', 'out': 'result', 'checks': ['c1']}])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(unprojected, proj)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_USE_UNPROJECTED')
        reference = _plan([{'in': ['x'], 'use': 'p2', 'out': 'result', 'checks': ['c1']}])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(reference, proj)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_REFERENCE_ONLY')

    def test_plan_links_reject_cycles_fallback_undefined_and_conditional_write_conflict(self):
        proj = _projection()
        cyclic = _plan([
            {'in': ['result'], 'do': 'a', 'out': 'step', 'checks': ['c1']},
            {'in': ['step'], 'do': 'b', 'out': 'result', 'checks': ['c1']},
        ])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(cyclic, proj)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_PLAN_CYCLE')
        fallback = _plan([
            {'in': ['x'], 'do': 'flag', 'out': 'flag', 'checks': ['c1']},
            {'in': ['x'], 'do': 'b', 'out': 'result', 'checks': ['c1'],
             'when': 'flag', 'otherwise': 'missing'},
        ])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(fallback, proj)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_OTHERWISE_UNDEFINED')
        state_conflict = _plan([
            {'in': ['x'], 'do': 'a', 'out': 'a', 'checks': ['c1'], 'state': 's0'},
            {'in': ['a'], 'do': 'b', 'out': 'result', 'checks': ['c1'], 'state': 's0'},
        ])
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(state_conflict, proj)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_STATE_WRITE_CONFLICT')
        # A simple do step without checks/ensures acceptance is rejected.
        no_acceptance = _plan([{'in': ['x'], 'do': 'a', 'out': 'result',
                                 'checks': ['c1']}])
        bcs_two_ensures = copy.deepcopy(_bcs())
        bcs_two_ensures['terms']['c2'] = 'result is int'
        bcs_two_ensures['ensures'].append('c2')
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(no_acceptance, _projection(bcs=bcs_two_ensures))
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_UNCOVERED_ENSURE')

    def test_isolated_clause_diagnostic_keeps_later_hard_gates(self):
        bcs = copy.deepcopy(_bcs())
        bcs['terms'].update(c2='another result obligation', c3='input rule')
        bcs['ensures'].append('c2')
        bcs['requires'].append('c3')
        proj = _projection(bcs=bcs)
        plan = _plan([
            {'in': ['x'], 'do': 'read x', 'out': 'a', 'checks': ['c3']},
            {'in': ['a'], 'do': 'return x', 'out': 'result', 'checks': ['c1']},
        ])
        with self.assertRaises(lw.LightweightError) as strict:
            lw.expand_plan(plan, proj)
        self.assertEqual(strict.exception.code, 'LIGHTWEIGHT_DO_ACCEPTANCE')
        coverage = lw.clause_coverage_diagnostics(plan, bcs)
        self.assertEqual(coverage['do_without_acceptance'], [0])
        self.assertEqual(coverage['missing_ensures'], ['c2'])
        with lw.diagnostic_clause_coverage():
            expanded = lw.expand_plan(plan, proj)
            self.assertFalse(expanded['training_eligible'])
            self.assertIsNone(lw.validate_links(plan, proj))
            bad_when = copy.deepcopy(plan)
            bad_when['steps'][1]['when'] = 'not_a_prior_out'
            bad_when['steps'][1]['otherwise'] = 'a'
            with self.assertRaises(lw.LightweightError) as caught:
                lw.expand_plan(bad_when, proj)
            self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_WHEN_UNDEFINED')
            bad_effect = copy.deepcopy(plan)
            bcs_effect = copy.deepcopy(bcs)
            bcs_effect['terms']['c4'] = 'must write'
            bcs_effect['effects'].append('c4')
            with self.assertRaises(lw.LightweightError) as caught:
                lw.expand_plan(bad_effect, _projection(bcs=bcs_effect))
            self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_UNCOVERED_EFFECT')
            with self.assertRaises(lw.LightweightError) as caught:
                lw.expand_plan(plan, _projection(bcs=bcs, facts={
                    'f1': {'critical': True, 'knowledge': 'UNKNOWN'}}))
            self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_UNRESOLVED_CRITICAL_FACT')
        with self.assertRaises(lw.LightweightError) as strict_again:
            lw.expand_plan(plan, proj)
        self.assertEqual(strict_again.exception.code, 'LIGHTWEIGHT_DO_ACCEPTANCE')

    def test_check_pass_receipt_ask_model_hole_and_next_critical_fact(self):
        self.assertIsNone(lw.validate_links(
            {'scope': 'businessRunA', 'status': 'PASS', 'refs': ['receiptA']},
            {'receipts': ['receiptA'], 'scope': 'projectA'}))
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links({'scope': 'businessRunA', 'status': 'PASS', 'refs': ['missing']},
                              {'receipts': ['receiptA'], 'scope': 'projectA'})
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_PASS_WITHOUT_RECEIPT')
        ask = {'origin': 'L1', 'node': 'node1', 'resume': 'node1', 'to': 'User',
               'category': 'MISSING_REQUIREMENT', 'reason': 'missingChoice',
               'blocked': True, 'refs': ['H1'], 'rules': [], 'route': 'ASK'}
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(ask, {'model_holes': ['H1']})
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_ASK_MODEL_HOLE_ONLY')
        good_ask = copy.deepcopy(ask)
        good_ask['refs'] = ['H1', 'trustedChoice']
        self.assertIsNone(lw.validate_links(good_ask, {'model_holes': ['H1'],
                                                       'refs': ['trustedChoice']}))
        nxt = {'origin': 'L2', 'node': 'node1', 'resume': 'node1', 'to': 'L3',
               'category': None, 'reason': 'ready', 'blocked': False,
               'refs': ['c1'], 'rules': [], 'route': 'NEXT'}
        with self.assertRaises(lw.LightweightError) as caught:
            lw.validate_links(nxt, {'facts': {'f1': {'critical': True,
                                                     'knowledge': 'UNKNOWN'}}})
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_NEXT_WITH_CRITICAL_FACT')
        self.assertIsNone(lw.validate_links(nxt, {
            'terms': {'c1': 'result equals x'},
            'facts': {'f1': {'critical': True, 'knowledge': 'KNOWN', 'refs': ['e']}},
            'refs': ['e'],
        }))


class RoundTripTests(unittest.TestCase):
    def _projection_with_candidate(self, *, proposals=None):
        bcs = _bcs()
        proj = _projection(bcs=bcs, candidates={'p1': _candidate()})
        if proposals is not None:
            proj['proposals'] = copy.deepcopy(proposals)
        return proj

    def test_legacy_v1_wire_roundtrip_keeps_exact_digest(self):
        proposal = _complete_proposal()
        proposal.pop('use_case')
        proposal.pop('applicability')
        proposal.pop('gap_reason')
        proposal.pop('possible_providers')
        proposal.pop('validation_plan')
        proposal.pop('related_failures')
        legacy = {
            'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
            'target': 'node1', 'goal_ref': 'L1:goal',
            'steps': [{'id': 'step1', 'kind': 'implementation_obligation',
                       'proposal_ref': 'proposal:demo_local', 'inputs': ['x'],
                       'output': 'result', 'constraints': ['result equals x'],
                       'allowed_effects': [],
                       'verification_obligations': ['result equals x']}],
            'proposals': [proposal], 'return': 'result',
        }
        roundtrip = json.loads(json.dumps(legacy))
        self.assertEqual(digest(roundtrip), digest(legacy))
        self.assertEqual(layered.validate_role_output('L2', legacy, view='legacy'), legacy)
        self.assertEqual(bp.validate_behavior_plan(legacy), legacy)
        self.assertEqual(bp.plan_branch('legacy'), bp.behavior_plan_branch())

    def test_compact_plan_expands_but_never_downgrades_without_complete_support(self):
        bcs = _bcs()
        proj = _projection(bcs=bcs, candidates={'p1': _candidate()})
        local = _plan([{'in': ['x'], 'do': 'local work', 'out': 'result', 'checks': ['c1']}])
        expanded = lw.expand_plan(local, proj)
        self.assertEqual(expanded['kind'], lw.PLAN_KIND)
        self.assertEqual(expanded['schema_version'], lw.PLAN_KIND)
        self.assertEqual(expanded['steps'][0]['id'], 's1')
        self.assertEqual(expanded['steps'][0]['kind'], 'implementation_obligation')
        self.assertIs(expanded['lossless_v1'], False)
        self.assertIsNone(expanded['legacy_v1'])
        self.assertIn('local_obligation_without_complete_proposal',
                      expanded['non_lossless_reasons'])
        self.assertIs(expanded['training_eligible'], False)
        self.assertIs(expanded['formal_pass'], False)
        # Fallback/control-bearing compact plans stay v2 too.
        fallback = _plan([
            {'in': ['x'], 'do': 'flag', 'out': 'flag', 'checks': ['c1']},
            {'in': ['x'], 'do': 'result', 'out': 'result', 'checks': ['c1'],
             'when': 'flag', 'otherwise': 'x'},
        ])
        expanded_fallback = lw.expand_plan(fallback, proj)
        self.assertFalse(expanded_fallback['lossless_v1'])
        self.assertIn('fallback_control_not_expressible_in_v1',
                      expanded_fallback['non_lossless_reasons'])
        state_plan = _plan([{'in': ['x'], 'do': 'work', 'out': 'result',
                             'checks': ['c1'], 'state': 's0'}])
        expanded_state = lw.expand_plan(state_plan, proj)
        self.assertFalse(expanded_state['lossless_v1'])
        self.assertIn('state_or_variant_selection_not_losslessly_mappable',
                      expanded_state['non_lossless_reasons'])
        # The wire projection is validated before expansion; forged version is rejected.
        forged = dict(local, schema_version='l2_behavior_plan_v1')
        with self.assertRaises(lw.LightweightError) as caught:
            lw.expand_plan(forged, proj)
        self.assertEqual(caught.exception.code, 'LIGHTWEIGHT_VERSION')

    def test_lossless_v1_compact_v1_and_reverse_roundtrip(self):
        proj = self._projection_with_candidate()
        legacy = {
            'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
            'target': 'node1', 'goal_ref': 'L1:goal', 'contract_ref': 'L1:contract',
            'steps': [{'id': 's1', 'kind': 'primitive_ref',
                       'primitive_id': 'demo.clean', 'revision': 1,
                       'inputs': ['x'], 'output': 'result',
                       'constraints': ['result equals x'], 'effects': [],
                       'verification_obligations': ['result equals x']}],
            'return': 'result',
        }
        compact = lw.project_plan(legacy, proj)
        self.assertEqual(compact['kind'], lw.PLAN_KIND)
        self.assertIsNone(lw.validate_links(compact, proj))
        expanded = lw.expand_plan(compact, proj)
        self.assertTrue(expanded['lossless_v1'])
        self.assertEqual(expanded['legacy_v1'], legacy)
        self.assertEqual(expanded['legacy_digest'], digest(legacy))
        # Reverse: compact -> lossless v1 -> compact must return the same view.
        again = lw.project_plan(expanded['legacy_v1'], proj)
        self.assertEqual(again, compact)
        # A complete proposal permits a lossless implementation obligation roundtrip.
        proposal = _complete_proposal()
        proj2 = _projection(bcs=_bcs(), candidates={'p1': _candidate()},
                            proposals=[proposal])
        legacy2 = {
            'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
            'target': 'node1', 'goal_ref': 'L1:goal', 'contract_ref': 'L1:contract',
            'steps': [{'id': 's1', 'kind': 'implementation_obligation',
                       'proposal_ref': 'proposal:demo_local', 'inputs': ['x'],
                       'output': 'result', 'constraints': ['result equals x'],
                       'allowed_effects': [],
                       'verification_obligations': ['result equals x'],
                       'description': 'local work'}],
            'proposals': [proposal], 'return': 'result',
        }
        compact2 = lw.project_plan(legacy2, proj2)
        expanded2 = lw.expand_plan(compact2, proj2)
        self.assertTrue(expanded2['lossless_v1'])
        self.assertEqual(expanded2['legacy_v1'], legacy2)


if __name__ == '__main__':
    unittest.main()
