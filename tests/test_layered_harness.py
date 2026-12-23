"""Offline acceptance for the four-layer stateless demonstration-model harness.

All producers are local fixtures. No network client, real model call, Workspace
mutation or training export is created by these tests.
"""
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from jsonschema import Draft202012Validator

from behavior_proto.primitive import CATALOG
from data_factory import gap_compensation as gaps
from data_factory import l3_plan_handoff as handoffs
from data_factory import l2_ablation as ablation
from data_factory import layered_harness as layered
from data_factory import lightweight as lw
from data_factory import l2_ndt_experiment as ndt
from data_factory.retrieval_v012 import PrimitiveCandidateProjector
from data_factory.common.schema import SchemaError, canonical, digest
from data_factory.common.storage import Store
from data_factory.teacher_schema import bir_body


class ScriptedDemoModel:
    mode = 'offline-fixture'

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.requests = []

    def propose(self, request):
        self.requests.append(copy.deepcopy(request))
        if not self.outputs:
            raise AssertionError('scripted demo model ran out of outputs')
        item = self.outputs.pop(0)
        if isinstance(item, BaseException):
            raise item
        return dict(data=copy.deepcopy(item), transport='offline-fixture', usage={'total_tokens': 0})


class MutatingDemoModel:
    mode = 'offline-fixture'

    def __init__(self, output):
        self.output = output
        self.seen_requests = []

    def propose(self, request):
        self.seen_requests.append(request)
        request['projection']['task'] = 'MUTATED-BY-FIXTURE'
        request['system_prompt'] = 'MUTATED-BY-FIXTURE'
        return dict(data=copy.deepcopy(self.output), transport='offline-fixture', usage={'total_tokens': 0})


class LayeredHarnessCases(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'store')

    # -- fixture builders -------------------------------------------------

    def l0_projection(self, **changes):
        value = dict(node_id='node-1', request='Explain helper in src/demo.py',
                     constraints=['read-only'])
        value.update(changes)
        return value

    def l0_handoff(self, **changes):
        value = dict(kind='l0_handoff', target='node-1', summary='The helper increments its input.',
                     findings=[dict(path='src/demo.py', line=1, symbol='helper', note='defines helper')])
        value.update(changes)
        return value

    def l1_projection(self, **changes):
        value = dict(node_id='node-1', task='Return the provided value', constraints=['no mutation'],
                     context='local node context')
        value.update(changes)
        return value

    def l1_message(self, **changes):
        value = dict(
            kind='l1_formal_goal_contract', target='node-1',
            goal=dict(statement='Return the provided value unchanged', obligations=['root']),
            contract=dict(
                inputs=[dict(name='value', type=dict(builtin='str'))],
                output=dict(builtin='str'),
                requires=[dict(predicate='value is a valid string')],
                ensures=[dict(predicate='result equals value')],
                effects=[],
            ),
            holes=[],
        )
        value.update(changes)
        return value

    def l1_hole_message(self):
        return dict(
            kind='l1_formal_goal_contract', target='node-1',
            goal=dict(statement='Compute the node result'),
            contract=dict(
                inputs=[dict(name='value', type=dict(hole='H1'))],
                output=dict(hole='H2'),
                requires=[dict(hole='H3')],
                ensures=[dict(hole='H4')],
                effects=[dict(hole='H5')],
            ),
            holes=[
                dict(id='H1', kind='input', description='Exact input type', question='Which input type?', blocking=True),
                dict(id='H2', kind='output', description='Exact output type', question='Which output type?', blocking=True),
                dict(id='H3', kind='precondition', description='Exact precondition', blocking=False),
                dict(id='H4', kind='postcondition', description='Exact postcondition', blocking=True),
                dict(id='H5', kind='effect', description='Effect declaration', acceptance='Must be explicit', blocking=False),
            ],
        )

    def l2_projection(self, **changes):
        value = dict(
            node_id='node-1', task='Return the provided value',
            bcs=dict(function='demo', symbols=['fn:demo/sym:value']),
            primitives=['str.strip'],
        )
        value.update(changes)
        return value

    def l2_bir(self, **changes):
        value = dict(
            kind='bir_body', candidate_id='cand-1', target='node-1', function='demo',
            body=[dict(op='return', value=dict(ref='fn:demo/sym:value'))],
        )
        value.update(changes)
        return value

    def l2_bind(self, **changes):
        value = dict(kind='l2_primitive_bind', target='node-1', primitive='str.strip')
        value.update(changes)
        return value

    def l2_plan(self, **changes):
        value = dict(
            kind='l2_primitive_plan', candidate_id='cand-plan', target='node-1',
            plan=dict(kind='primitives',
                      steps=[dict(id='clean', primitive='str.strip', args=[dict(input=0)])],
                      output=dict(step='clean')),
        )
        value.update(changes)
        return value

    def l3_projection(self, **changes):
        value = dict(node_id='node-1', task='Apply the local implementation patch',
                     path='src/demo.py', region=dict(start_line=1, end_line=20))
        value.update(changes)
        return value

    def l3_patch(self, **changes):
        value = dict(
            kind='l3_local_edit', target='node-1', path='src/demo.py', mode='patch',
            start_line=3, end_line=4, original='return value', replacement='return value + 1',
        )
        value.update(changes)
        return value

    def l3_fim(self, **changes):
        value = dict(
            kind='l3_local_edit', target='node-1', path='src/demo.py', mode='fim',
            start_line=3, end_line=3, prefix='def helper(value):\n    ', suffix='\n',
            replacement='return value + 1',
        )
        value.update(changes)
        return value

    def l2_need(self, **changes):
        value = dict(
            kind='l2_need_context', target='node-1', status='UNKNOWN',
            gap=dict(category='CONTRACT', description='Output contract is missing',
                     missing=['output type'], needed_from='L1'),
        )
        value.update(changes)
        return value

    def l3_need(self, **changes):
        value = dict(
            kind='l3_need_context', target='node-1', status='NEED_CONTEXT',
            gap=dict(category='IMPLEMENTATION', description='Required source context is unavailable',
                     missing=['source lines 1-2'], needed_from='L2'),
        )
        value.update(changes)
        return value

    def l0_reply(self, **changes):
        value = dict(kind='l0_reply', target='node-1', reply='Hello from L0.')
        value.update(changes)
        return value

    def l0_triage(self, **changes):
        value = dict(
            kind='l0_triage', target='node-1', request_class='NON_PROGRAMMING',
            route='ANSWER_IN_L0', reason='General question, not a programming task',
            response='Answered without entering L1-L3.',
        )
        value.update(changes)
        return value

    def l0_delivery(self, **changes):
        value = dict(
            kind='l0_final_delivery', target='node-1', status='DELIVERED',
            summary='The requested result is ready.',
            result='The value is returned unchanged.', limitations=[],
        )
        value.update(changes)
        return value

    def snapshot_files(self):
        return {
            'src/demo.py': 'def helper(value):\n    return value\n',
            'tests/fixture_case.py': '# independent fixture file\n',
        }

    def snapshot_patch(self, snapshot, **changes):
        value = dict(
            kind='l3_local_edit', target='node-1', path='src/demo.py', mode='patch',
            start_line=2, end_line=2, original='    return value',
            replacement='    return value + 1', base_hash=snapshot.base_hash,
        )
        value.update(changes)
        return value

    # -- roles and templates ---------------------------------------------

    def test_roles_and_injectable_templates_are_four_distinct(self):
        self.assertEqual(layered.ROLE_IDS, ('L0', 'L1', 'L2', 'L3'))
        self.assertEqual([layered.role_definition(role)['layer_index'] for role in layered.ROLE_IDS], [0, 1, 2, 3])
        self.assertEqual(layered.role_definition('L0')['allowed_tools'], layered.L0_TOOL_NAMES)
        for role in ('L1', 'L2', 'L3'):
            self.assertEqual(layered.role_definition(role)['allowed_tools'], ())
            self.assertFalse(layered.role_definition(role)['can_execute'])
        templates = {role: layered.load_role_template(role) for role in layered.ROLE_IDS}
        self.assertEqual(len(set(templates.values())), 4)
        for role, text in templates.items():
            # The user-supplied GPT prompt v0.1 replaced the old placeholders;
            # the harness must load these files verbatim without rewriting them.
            self.assertIn('Minari', text)
            self.assertIn(role, text)

        template_dir = Path(self.temp.name) / 'templates'
        template_dir.mkdir()
        for role in layered.ROLE_IDS:
            (template_dir / (role + '.md')).write_text('INJECTED ' + role, encoding='utf-8')
        self.assertEqual(layered.load_role_template('L1', template_dir=template_dir), 'INJECTED L1')
        self.assertEqual(layered.load_role_template('L2', template_dir=template_dir, templates={'L2': 'OVERRIDE'}), 'OVERRIDE')
        producer = ScriptedDemoModel([])
        with self.assertRaises(ValueError):
            layered.StatelessRoleInvoker(producer, role_templates={'L9': 'bad'})

    # -- L0 -----------------------------------------------------------------

    def test_l0_schema_and_read_only_tool_surface(self):
        positives = [
            dict(kind='l0_tool_call', call_id='c1', tool='repo_overview', arguments={}),
            dict(kind='l0_tool_call', call_id='c2', tool='find_symbol', arguments={'symbol': 'helper'}),
            dict(kind='l0_tool_call', call_id='c3', tool='read_region',
                 arguments={'path': 'src/demo.py', 'start_line': 1, 'end_line': 2}),
            dict(kind='l0_tool_call', call_id='c4', tool='find_references', arguments={'symbol': 'helper', 'limit': 5}),
            dict(kind='l0_tool_call', call_id='c5', tool='ask_user',
                 arguments={'question': 'Which file?', 'options': ['a', 'b']}),
            self.l0_handoff(),
        ]
        for value in positives:
            self.assertEqual(layered.validate_role_output('L0', value), value)

        for forbidden in ('edit_file', 'execute', 'shell', 'write_file'):
            with self.assertRaises(ValueError):
                layered.validate_role_output('L0', dict(
                    kind='l0_tool_call', call_id='bad', tool=forbidden, arguments={}))
        with self.assertRaises(ValueError):
            layered.validate_role_output('L0', dict(self.l0_handoff(), extra='no'))
        with self.assertRaises(ValueError):
            layered.validate_role_output('L0', dict(
                kind='l0_tool_call', call_id='bad', tool='read_region',
                arguments={'path': 'src/demo.py', 'start_line': 3, 'end_line': 2}))
        with self.assertRaises(ValueError):
            layered.validate_role_output('L0', dict(
                kind='l0_tool_call', call_id='bad', tool='read_region',
                arguments={'path': 'src/demo.py', 'start_line': 1, 'end_line': 3}), limits={'max_tool_region_lines': 2})
        with self.assertRaises(PermissionError):
            layered.validate_role_output('L0', dict(
                kind='l0_tool_call', call_id='bad', tool='read_region',
                arguments={'path': '.env', 'start_line': 1, 'end_line': 1}))

        repo = {
            'src/demo.py': 'def helper(value):\n    return value + 1\n\nresult = helper(2)\n',
            'README.md': 'helper docs\n',
            '.env': 'FAKE_SETTING_FOR_FIXTURE\n',
            '.git/config': '[core]\n',
        }
        tools = layered.L0ReadOnlyTools(repo)
        definitions = tools.definitions()
        self.assertEqual([row['function']['name'] for row in definitions], list(layered.L0_TOOL_NAMES))
        for row in definitions:
            self.assertTrue(row['policy']['read_only'])
            self.assertFalse(row['policy']['mutates'])
            self.assertFalse(row['policy']['executes'])
        for forbidden in ('edit_file', 'execute', 'shell', 'write_file'):
            self.assertFalse(hasattr(tools, forbidden))
            with self.assertRaises(PermissionError):
                tools.call(forbidden, {})

        overview = tools.call('repo_overview', {})
        paths = {row['path'] for row in overview['data']['files']}
        self.assertIn('src/demo.py', paths)
        self.assertNotIn('.env', paths)
        self.assertNotIn('.git/config', paths)
        found = tools.call('find_symbol', {'symbol': 'helper', 'kind': 'function'})
        self.assertEqual(found['data']['matches'][0]['path'], 'src/demo.py')
        region = tools.call('read_region', {'path': 'src/demo.py', 'start_line': 1, 'end_line': 2})
        self.assertIn('def helper', region['data']['text'])
        refs = tools.call('find_references', {'symbol': 'helper'})
        self.assertGreaterEqual(len(refs['data']['references']), 2)
        asked = tools.call('ask_user', {'question': 'Which behavior?', 'options': ['A', 'B']})
        self.assertEqual(asked['data']['status'], 'AWAITING_USER')
        self.assertEqual(asked['data']['options'], ['A', 'B'])
        self.assertTrue(asked['read_only'])
        self.assertFalse(asked['training_eligible'])

        with self.assertRaises(PermissionError):
            tools.call('read_region', {'path': '.env', 'start_line': 1, 'end_line': 1})
        with self.assertRaises(ValueError):
            tools.call('read_region', {'path': '../escape.py', 'start_line': 1, 'end_line': 1})
        with self.assertRaises(ValueError):
            tools.call('repo_overview', {'oracle_cases': ['private']})
        with self.assertRaises(ValueError):
            tools.call('find_symbol', {'symbol': 'helper', 'api_key': 'fixture'})

    def test_l0_repo_snapshot_skips_sensitive_files_and_never_mutates(self):
        root = Path(self.temp.name) / 'repo'
        (root / 'src').mkdir(parents=True)
        (root / '.git').mkdir()
        demo = root / 'src' / 'demo.py'
        demo.write_text('def helper(value):\n    return value\n', encoding='utf-8')
        (root / '.env').write_text('FAKE_SETTING_FOR_FIXTURE\n', encoding='utf-8')
        (root / '.git' / 'config').write_text('[core]\n', encoding='utf-8')
        before = demo.read_bytes()
        tools = layered.L0ReadOnlyTools(root)
        overview = tools.call('repo_overview', {})
        paths = {row['path'] for row in overview['data']['files']}
        self.assertIn('src/demo.py', paths)
        self.assertNotIn('.env', paths)
        self.assertNotIn('.git/config', paths)
        tools.call('read_region', {'path': 'src/demo.py', 'start_line': 1, 'end_line': 2})
        self.assertEqual(demo.read_bytes(), before)

    # -- L1 -----------------------------------------------------------------

    def test_l1_formal_contract_and_large_structured_holes(self):
        value = self.l1_hole_message()
        self.assertEqual(layered.validate_role_output('L1', value), value)
        large = dict(
            kind='l1_formal_goal_contract', target='node-1',
            goal=dict(hole='H1'), contract=dict(hole='H2'),
            holes=[
                dict(id='H1', kind='goal', description='Unresolved goal', blocking=True),
                dict(id='H2', kind='contract', description='Unresolved whole contract', blocking=False),
            ],
            assumptions=['The user will answer both holes before L2 runs.'],
        )
        self.assertEqual(layered.validate_role_output('L1', large), large)

    def test_l1_hole_negative_cases_and_no_string_hole_fallback(self):
        value = self.l1_hole_message()
        missing = copy.deepcopy(value)
        missing['holes'] = [row for row in missing['holes'] if row['id'] != 'H5']
        with self.assertRaises(layered.LayeredSchemaError) as caught:
            layered.validate_role_output('L1', missing)
        self.assertIn('H5', caught.exception.details['missing'])

        duplicate = copy.deepcopy(value)
        duplicate['holes'].append(copy.deepcopy(duplicate['holes'][0]))
        with self.assertRaises(layered.LayeredSchemaError):
            layered.validate_role_output('L1', duplicate)

        raw_string_hole = copy.deepcopy(self.l1_message())
        raw_string_hole['contract']['output'] = 'H1'
        with self.assertRaises(SchemaError):
            layered.validate_role_output('L1', raw_string_hole)

        no_blocking = copy.deepcopy(value)
        del no_blocking['holes'][0]['blocking']
        with self.assertRaises(SchemaError):
            layered.validate_role_output('L1', no_blocking)

        bad_id = copy.deepcopy(value)
        bad_id['holes'][0]['id'] = '1bad'
        with self.assertRaises(SchemaError):
            layered.validate_role_output('L1', bad_id)

        extra = copy.deepcopy(value)
        extra['approved'] = True
        with self.assertRaises(SchemaError):
            layered.validate_role_output('L1', extra)

    # -- L2 -----------------------------------------------------------------

    def test_l2_strict_bir_bcs_primitive_schema_positive_and_narrowed(self):
        projection = self.l2_projection()
        frozen_before = digest(bir_body(['fn:demo/sym:value']))
        catalog_before = digest(CATALOG)
        for value in (self.l2_bir(), self.l2_bind(), self.l2_plan()):
            self.assertEqual(layered.validate_role_output('L2', value, projection=projection), value)
        self.assertEqual(digest(bir_body(['fn:demo/sym:value'])), frozen_before)
        self.assertEqual(digest(CATALOG), catalog_before)

        document = layered.role_output_schema('L2', projection=projection)
        bir_branch = document['oneOf'][0]
        self.assertEqual(bir_branch['properties']['target'], {'const': 'node-1'})
        self.assertEqual(bir_branch['properties']['function'], {'const': 'demo'})
        self.assertEqual(bir_branch['properties']['body'], {'$ref': '#/$defs/body'})
        self.assertIn({'enum': ['fn:demo/sym:value']},
                      [row.get('properties', {}).get('ref') for row in document['$defs']['expression']['oneOf']
                       if row.get('properties', {}).get('ref')])
        # No projection means the frozen BIR/plan grammar remains broad but closed.
        self.assertEqual(layered.validate_role_output('L2', self.l2_bir()), self.l2_bir())

    def test_l2_negative_schema_and_strict_action_set(self):
        projection = self.l2_projection()
        bad_values = [
            self.l2_bir(body=[dict(op='return', value=dict(ref='fn:other/sym:value'))]),
            self.l2_bir(function='other'),
            self.l2_bir(target='other-node'),
            self.l2_bir(body=[dict(op='return', value=dict(expr='add', args=[dict(const=1)]))]),
            self.l2_bir(body=[dict(op='return', value=dict(const=1))], bcs={'functions': {}}),
            self.l2_bind(primitive='int.increment'),
            self.l2_plan(plan=dict(kind='primitives',
                                   steps=[dict(id='clean', primitive='int.increment', args=[dict(input=0)])],
                                   output=dict(step='clean'))),
            dict(kind='l2_python', source='return 1'),
            dict(kind='l2_bcs_patch', target='node-1', bcs={'functions': {}}),
            dict(kind='l3_local_edit', target='node-1'),
        ]
        for value in bad_values:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    layered.validate_role_output('L2', value, projection=projection)

    # -- L3 -----------------------------------------------------------------

    def test_l3_local_patch_and_fim_positive_and_bounded(self):
        projection = self.l3_projection()
        for value in (self.l3_patch(), self.l3_fim()):
            self.assertEqual(layered.validate_role_output('L3', value, projection=projection), value)
        self.assertEqual(layered.validate_role_output('L3', self.l3_patch()), self.l3_patch())

        bad_values = [
            self.l3_patch(path='src/other.py'),
            self.l3_patch(start_line=0),
            self.l3_patch(end_line=21),
            self.l3_patch(start_line=5, end_line=4),
            self.l3_patch(original=''),
            self.l3_fim(prefix=''),
            self.l3_patch(execute=True),
            self.l3_patch(mode='whole_file'),
            self.l3_patch(path='../demo.py'),
            self.l3_patch(path='/etc/passwd'),
            self.l3_patch(path='.env'),
        ]
        for value in bad_values:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    layered.validate_role_output('L3', value, projection=projection)
        with self.assertRaises(ValueError):
            layered.validate_role_output('L3', self.l3_patch(), projection=projection,
                                         limits={'max_edit_region_lines': 1})
        with self.assertRaises(ValueError):
            layered.validate_role_output('L3', self.l3_patch(replacement='123456'), projection=projection,
                                         limits={'max_code_chars': 5})

    # -- deterministic adaptation ------------------------------------------

    def test_deterministic_adapter_repairs_format_only(self):
        text = ('{"kind":"l3_local_edit","target":"node-1","path":"src/demo.py",'
                '"mode":"patch","start_line":1,"end_line":2,"original":"a, }","replacement":"b",}')
        raw = '\ufeff```JSON\n' + text + '\n```  \n'
        adapted = layered.adapt_role_output(raw)
        self.assertIn('strip_bom', adapted['report']['applied'])
        self.assertIn('strip_markdown_fence', adapted['report']['applied'])
        self.assertIn('remove_trailing_commas', adapted['report']['applied'])
        self.assertFalse(adapted['report']['semantic_repairs'])
        self.assertEqual(adapted['value']['original'], 'a, }')
        layered.validate_role_output('L3', adapted['value'], projection=self.l3_projection())

        original = self.l3_patch()
        snapshot = copy.deepcopy(original)
        digest_before = digest(original)
        self.assertEqual(layered.adapt_role_output(original)['value'], snapshot)
        self.assertEqual(original, snapshot)
        self.assertEqual(digest(original), digest_before)

        for bad in ('Here is the JSON: {"kind":"x"}', '{malformed json', [1, 2], b'{}'):
            with self.subTest(bad=bad):
                with self.assertRaises(layered.LayeredAdaptationError):
                    layered.adapt_role_output(bad)

    def test_adapter_does_not_fix_semantic_errors(self):
        bad_bir = self.l2_bir(body=[dict(op='return', value=dict(ref='fn:missing/sym:x'))])
        raw = '```json\n' + json.dumps(bad_bir) + '\n```'
        adapted = layered.adapt_role_output(raw)
        self.assertFalse(adapted['report']['semantic_repairs'])
        self.assertEqual(adapted['value'], bad_bir)
        with self.assertRaises(SchemaError):
            layered.validate_role_output('L2', adapted['value'], projection=self.l2_projection())

        bad_l1 = self.l1_message()
        bad_l1['contract']['output'] = {'hole': 'H9'}
        adapted_l1 = layered.adapt_role_output(json.dumps(bad_l1))
        self.assertEqual(adapted_l1['value'], bad_l1)
        self.assertFalse(adapted_l1['report']['semantic_repairs'])
        with self.assertRaises(layered.LayeredSchemaError):
            layered.validate_role_output('L1', adapted_l1['value'])

        bad_l3 = self.l3_patch(execute=True)
        adapted_l3 = layered.adapt_role_output(json.dumps(bad_l3))
        self.assertEqual(adapted_l3['value'], bad_l3)
        self.assertIn('execute', adapted_l3['value'])
        with self.assertRaises(SchemaError):
            layered.validate_role_output('L3', adapted_l3['value'], projection=self.l3_projection())

        producer = ScriptedDemoModel([raw])
        invoker = layered.StatelessRoleInvoker(producer, trajectory=layered.LayeredTrajectory(self.store))
        with self.assertRaises(SchemaError):
            invoker.invoke('L2', self.l2_projection(), trajectory_id='bad-traj', invocation_id='bad-inv')
        record = next(row for row in invoker.trajectory.records if row['invocation_id'] == 'bad-inv')
        self.assertEqual(record['status'], 'REJECTED')
        self.assertEqual(record['role'], 'L2')
        self.assertFalse(record['training_eligible'])
        self.assertFalse(record['adaptation']['semantic_repairs'])
        self.assertEqual(self.store.read(record['adapted_ref']), bad_bir)

    # -- stateless isolation and Runtime handoff ---------------------------

    def test_stateless_invocation_has_no_previous_context_or_cross_role_prompt(self):
        prompts = {role: role + '_PROMPT_SENTINEL' for role in layered.ROLE_IDS}
        producer = ScriptedDemoModel([
            self.l1_message(),
            self.l1_message(goal=dict(statement='Second independent invocation')),
        ])
        invoker = layered.StatelessRoleInvoker(producer, role_templates=prompts)
        first = invoker.invoke('L1', self.l1_projection(context='FIRST_LOCAL_CONTEXT_SENTINEL'),
                               trajectory_id='stateless', invocation_id='i1')
        second = invoker.invoke('L1', self.l1_projection(context='SECOND_LOCAL_CONTEXT_SENTINEL'),
                                trajectory_id='stateless', invocation_id='i2')
        self.assertEqual(set(producer.requests[0]),
                         {'version', 'role', 'system_prompt', 'response_schema', 'projection', 'session_policy'})
        self.assertEqual(producer.requests[0]['role']['id'], 'L1')
        self.assertEqual(producer.requests[0]['system_prompt'], 'L1_PROMPT_SENTINEL')
        self.assertTrue(producer.requests[0]['session_policy']['stateless'])
        self.assertFalse(producer.requests[0]['session_policy']['conversation_history'])
        rendered_first = canonical(producer.requests[0])
        self.assertNotIn('L0_PROMPT_SENTINEL', rendered_first)
        self.assertNotIn('L2_PROMPT_SENTINEL', rendered_first)
        self.assertNotIn('L3_PROMPT_SENTINEL', rendered_first)
        for forbidden in ('history', 'messages', 'conversation', 'conversation_history', 'previous_response'):
            self.assertNotIn(forbidden, producer.requests[0])
            self.assertNotIn(forbidden, producer.requests[1])
        self.assertNotIn('FIRST_LOCAL_CONTEXT_SENTINEL', canonical(producer.requests[1]))
        self.assertNotIn('SECOND_LOCAL_CONTEXT_SENTINEL', canonical(producer.requests[0]))
        self.assertEqual(first['role'], 'L1')
        self.assertFalse(first['training_eligible'])
        self.assertFalse(second['training_eligible'])

        with self.assertRaises(ValueError):
            invoker.invoke('L1', dict(self.l1_projection(), history=[{'role': 'L0'}]))
        with self.assertRaises(ValueError):
            invoker.invoke('L1', dict(self.l1_projection(), system_prompt='LEAK'))
        self.assertEqual(len(producer.requests), 2)

        mutating = MutatingDemoModel(self.l1_message())
        mutating_invoker = layered.StatelessRoleInvoker(mutating)
        projection = self.l1_projection()
        snapshot = copy.deepcopy(projection)
        mutating_invoker.invoke('L1', projection)
        self.assertEqual(projection, snapshot)
        self.assertEqual(mutating.seen_requests[0]['projection']['task'], 'MUTATED-BY-FIXTURE')

    def test_runtime_handoff_passes_only_validated_structured_message(self):
        prompts = {role: role + '_ONLY_PROMPT_SENTINEL' for role in layered.ROLE_IDS}
        producer = ScriptedDemoModel([
            self.l0_handoff(), self.l1_hole_message(), self.l2_bir(), self.l3_patch(),
        ])
        runtime = layered.LayeredRuntime(producer, store=self.store, role_templates=prompts,
                                         repo={'src/demo.py': 'def helper(value):\n    return value\n'})
        l0 = runtime.invoke('L0', self.l0_projection(), trajectory_id='run-1', invocation_id='i0')
        l1_projection = runtime.handoff(
            l0, 'L1', trajectory_id='run-1',
            local_projection=dict(node_id='node-1', task='Return the value',
                                  context='L1_LOCAL_ONLY_SENTINEL'))
        l1 = runtime.invoke('L1', l1_projection, trajectory_id='run-1', invocation_id='i1')
        l2_projection = runtime.handoff(
            l1, 'L2', trajectory_id='run-1',
            local_projection=dict(node_id='node-1', task='Return the value',
                                  bcs=dict(function='demo', symbols=['fn:demo/sym:value']),
                                  primitives=['str.strip']))
        l2 = runtime.invoke('L2', l2_projection, trajectory_id='run-1', invocation_id='i2')
        l3_projection = runtime.handoff(
            l2, 'L3', trajectory_id='run-1',
            local_projection=dict(node_id='node-1', task='Apply the local patch',
                                  path='src/demo.py', region=dict(start_line=1, end_line=20)))
        l3 = runtime.invoke('L3', l3_projection, trajectory_id='run-1', invocation_id='i3')

        l2_request = producer.requests[2]
        self.assertEqual(l2_request['role']['id'], 'L2')
        self.assertEqual(l2_request['system_prompt'], 'L2_ONLY_PROMPT_SENTINEL')
        rendered = canonical(l2_request)
        for leaked in ('L0_ONLY_PROMPT_SENTINEL', 'L1_ONLY_PROMPT_SENTINEL', 'L3_ONLY_PROMPT_SENTINEL',
                       'L1_LOCAL_ONLY_SENTINEL'):
            self.assertNotIn(leaked, rendered)
        self.assertEqual(set(l2_request['projection']['upstream']), {'from_role', 'message'})
        self.assertEqual(l2_request['projection']['upstream']['from_role'], 'L1')
        self.assertEqual(l2_request['projection']['upstream']['message'], l1['content'])
        self.assertNotIn('system_prompt', l2_request['projection']['upstream'])
        self.assertNotIn('projection', l3_projection['upstream'])
        self.assertEqual(l3['role'], 'L3')
        self.assertFalse(l0['training_eligible'] or l1['training_eligible'] or l2['training_eligible'] or l3['training_eligible'])

        with self.assertRaises(PermissionError):
            runtime.handoff(l0, 'L2', local_projection={'node_id': 'node-1', 'task': 'skip a layer'})
        with self.assertRaises(ValueError):
            runtime.handoff(l0, 'L1', local_projection={'node_id': 'node-1', 'task': 'x', 'upstream': {}})
        with self.assertRaises(ValueError):
            runtime.handoff(l0, 'L1', local_projection={'node_id': 'node-1', 'task': 'x',
                                                        'conversation_history': [{'role': 'L0'}]})
        forged = copy.deepcopy(l0)
        forged['content'] = dict(kind='l0_tool_call', call_id='bad', tool='edit_file', arguments={})
        with self.assertRaises(ValueError):
            runtime.handoff(forged, 'L1', local_projection={'node_id': 'node-1', 'task': 'x'})

        handoffs = [row for row in self.store.records('raw') if row.get('kind') == 'layered-handoff']
        self.assertEqual(len(handoffs), 3)
        self.assertEqual({(row['from_role'], row['to_role']) for row in handoffs},
                         {('L0', 'L1'), ('L1', 'L2'), ('L2', 'L3')})
        for row in handoffs:
            self.assertFalse(row['training_eligible'])
            self.assertEqual(row['session_policy'], 'runtime-structured-message')

    def test_runtime_l0_tool_gate_rejects_non_l0_roles(self):
        producer = ScriptedDemoModel([
            dict(kind='l0_tool_call', call_id='c1', tool='repo_overview', arguments={}),
            self.l1_message(),
        ])
        runtime = layered.LayeredRuntime(producer, repo={'src/demo.py': 'def helper(value):\n    return value\n'})
        l0 = runtime.invoke('L0', self.l0_projection())
        observation = runtime.call_l0_tool(l0)
        self.assertEqual(observation['tool'], 'repo_overview')
        self.assertTrue(observation['read_only'])
        self.assertFalse(observation['training_eligible'])
        l1 = runtime.invoke('L1', self.l1_projection())
        with self.assertRaises(PermissionError):
            runtime.call_l0_tool(l1)

    # -- trajectory role annotations and training gate ---------------------

    def test_trajectory_records_role_annotations_for_accepted_and_rejected_calls(self):
        producer = ScriptedDemoModel([
            self.l0_handoff(), self.l1_message(), self.l2_bir(), self.l3_patch(),
            self.l2_bir(body=[dict(op='return', value=dict(ref='fn:missing/sym:x'))]),
        ])
        trajectory = layered.LayeredTrajectory(self.store)
        invoker = layered.StatelessRoleInvoker(producer, trajectory=trajectory)
        invoker.invoke('L0', self.l0_projection(), trajectory_id='tr', invocation_id='inv-l0')
        invoker.invoke('L1', self.l1_projection(), trajectory_id='tr', invocation_id='inv-l1')
        invoker.invoke('L2', self.l2_projection(), trajectory_id='tr', invocation_id='inv-l2')
        invoker.invoke('L3', self.l3_projection(), trajectory_id='tr', invocation_id='inv-l3')
        with self.assertRaises(SchemaError):
            invoker.invoke('L2', self.l2_projection(), trajectory_id='tr', invocation_id='inv-l2-bad')

        records = [row for row in self.store.records('raw') if row.get('kind') == 'layered-role-trajectory']
        self.assertEqual(len(records), 5)
        by_id = {row['invocation_id']: row for row in records}
        for invocation_id, role in (('inv-l0', 'L0'), ('inv-l1', 'L1'), ('inv-l2', 'L2'), ('inv-l3', 'L3')):
            row = by_id[invocation_id]
            self.assertEqual(row['role'], role)
            self.assertEqual(row['role_name'], layered.role_definition(role)['name'])
            self.assertEqual(row['layer_index'], layered.ROLE_IDS.index(role))
            self.assertEqual(row['trajectory_id'], 'tr')
            self.assertEqual(row['status'], 'ACCEPTED')
            self.assertEqual(row['session_policy'], 'stateless-single-role')
            self.assertFalse(row['training_eligible'])
            self.assertTrue(row['projection_ref'])
            self.assertTrue(row['raw_ref'])
            self.assertTrue(row['message_ref'])
            self.assertTrue(row['template_digest'])
            self.assertTrue(row['schema_digest'])
            self.assertEqual(row['adaptation']['semantic_repairs'], False)
        rejected = by_id['inv-l2-bad']
        self.assertEqual(rejected['role'], 'L2')
        self.assertEqual(rejected['status'], 'REJECTED')
        self.assertFalse(rejected['training_eligible'])
        self.assertTrue(rejected['raw_ref'])
        self.assertTrue(rejected['adapted_ref'])
        self.assertIn('error', rejected)
        self.assertEqual(rejected['error']['category'], 'SCHEMA_ERROR')

        with self.assertRaises(ValueError):
            trajectory.record(dict(kind='layered-role-trajectory', role='L1', training_eligible=True))
        for row in self.store.records('raw'):
            self.assertIs(row.get('training_eligible'), False)


    # -- df-layered-bidirectional: gap schema, upward routing and L0 interaction

    def test_bidirectional_handoffs_and_need_context_gap_schema(self):
        self.assertEqual(set(layered.UPWARD_HANDOFFS),
                         {('L3', 'L2'), ('L2', 'L1'), ('L1', 'L0')})
        self.assertEqual(set(layered.ALLOWED_HANDOFFS),
                         set(layered.DOWNWARD_HANDOFFS) | set(layered.UPWARD_HANDOFFS))
        self.assertEqual(len(layered.ALLOWED_HANDOFFS), 6)

        for status in ('UNKNOWN', 'NEED_CONTEXT'):
            l2 = self.l2_need(status=status)
            l3 = self.l3_need(status=status)
            self.assertEqual(layered.validate_role_output('L2', l2, projection=self.l2_projection()), l2)
            self.assertEqual(layered.validate_role_output('L3', l3, projection=self.l3_projection()), l3)
            self.assertTrue(layered.is_gap_output('L2', l2))
            self.assertTrue(layered.is_gap_output('L3', l3))

        bad_gap_cases = [
            ('L2', self.l2_need(status='DEFER')),
            ('L2', self.l2_need(gap=dict(category='CONTRACT', description='', needed_from='L1'))),
            ('L2', dict(self.l2_need(), body=[dict(op='return', value=dict(const=1))])),
            ('L2', self.l2_need(gap=dict(category='IMPLEMENTATION', description='bad category', needed_from='L1'))),
            ('L3', self.l3_need(status='BLOCKED')),
            ('L3', self.l3_need(gap=dict(category='CONTRACT', description='bad category', needed_from='L2'))),
            ('L3', self.l3_need(gap=dict(description='missing category', needed_from='L2'))),
        ]
        for role, value in bad_gap_cases:
            with self.subTest(role=role, value=value):
                with self.assertRaises(ValueError):
                    layered.validate_role_output(role, value)
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', self.l2_need(target='node-2'), projection=self.l2_projection())
        with self.assertRaises(ValueError):
            layered.validate_role_output('L3', self.l3_need(target='node-2'), projection=self.l3_projection())

        prompts = {role: role + '_ONLY_PROMPT_SENTINEL' for role in layered.ROLE_IDS}
        producer = ScriptedDemoModel([
            self.l3_need(),
            self.l2_need(status='NEED_CONTEXT',
                         gap=dict(category='CONTRACT', description='L1 contract lacks output type',
                                  needed_from='L1')),
            self.l1_hole_message(),
            self.l0_handoff(summary='External schema confirmed.'),
        ])
        runtime = layered.LayeredRuntime(
            producer, store=self.store, role_templates=prompts,
            repo={'src/demo.py': 'def helper(value):\n    return value\n'})
        l3 = runtime.invoke('L3', self.l3_projection(), trajectory_id='upward-run', invocation_id='i3')
        l2_projection = runtime.route_upward(l3, trajectory_id='upward-run')
        self.assertEqual(l2_projection['upstream']['from_role'], 'L3')
        self.assertEqual(l2_projection['upstream']['message'], l3['content'])

        l2 = runtime.invoke('L2', l2_projection, trajectory_id='upward-run', invocation_id='i2-gap')
        l1_projection = runtime.route_upward(
            l2, trajectory_id='upward-run',
            local_projection=dict(node_id='node-1', task='Revise the formal contract'))
        self.assertEqual(l1_projection['upstream']['from_role'], 'L2')
        self.assertEqual(l1_projection['upstream']['message'], l2['content'])

        l1 = runtime.invoke('L1', l1_projection, trajectory_id='upward-run', invocation_id='i1')
        l0_projection = runtime.route_upward(l1, trajectory_id='upward-run')
        self.assertEqual(l0_projection['upstream']['from_role'], 'L1')
        self.assertIn('Which output type?', l0_projection['request'])
        l0 = runtime.invoke('L0', l0_projection, trajectory_id='upward-run', invocation_id='i0')
        self.assertEqual(l0['content']['kind'], 'l0_handoff')
        self.assertFalse(l0['training_eligible'])

        upward = [row for row in runtime.trajectory.handoffs if row['direction'] == 'upward']
        self.assertEqual([(row['from_role'], row['to_role']) for row in upward],
                         [('L3', 'L2'), ('L2', 'L1'), ('L1', 'L0')])
        for row in upward:
            self.assertEqual(row['handoff_kind'], 'gap')
            self.assertFalse(row['training_eligible'])
            self.assertIn('gap', row)
        self.assertEqual(upward[0]['gap']['category'], 'IMPLEMENTATION')
        self.assertEqual(upward[1]['gap']['category'], 'CONTRACT')
        self.assertEqual(upward[2]['gap']['category'], 'EXTERNAL_INFORMATION')

        l2_request = producer.requests[1]
        self.assertEqual(l2_request['system_prompt'], 'L2_ONLY_PROMPT_SENTINEL')
        self.assertNotIn('L0_ONLY_PROMPT_SENTINEL', canonical(l2_request))
        self.assertNotIn('conversation_history', l2_request['projection'])
        handoffs = [row for row in self.store.records('raw') if row.get('kind') == 'layered-handoff']
        self.assertEqual(sum(row.get('direction') == 'upward' for row in handoffs), 3)
        for row in self.store.records('raw'):
            self.assertIs(row.get('training_eligible'), False)

    def test_need_context_cannot_be_forced_downward_or_routed_without_gap(self):
        runtime = layered.LayeredRuntime(
            ScriptedDemoModel([
                self.l2_need(), self.l2_bir(), self.l3_patch(), self.l1_message(), self.l1_hole_message(),
            ]),
            role_templates={role: role for role in layered.ROLE_IDS})
        l2_gap = runtime.invoke('L2', self.l2_projection(), trajectory_id='guard', invocation_id='l2-gap')
        with self.assertRaises(ValueError):
            runtime.handoff(
                l2_gap, 'L3',
                local_projection=dict(node_id='node-1', task='patch', path='src/demo.py',
                                      region=dict(start_line=1, end_line=20)))
        l1_projection = runtime.route_upward(l2_gap, trajectory_id='guard')
        self.assertEqual(l1_projection['upstream']['from_role'], 'L2')

        l2_impl = runtime.invoke('L2', self.l2_projection(), trajectory_id='guard', invocation_id='l2-impl')
        with self.assertRaises(ValueError):
            runtime.route_upward(l2_impl, trajectory_id='guard')
        with self.assertRaises(PermissionError):
            runtime.handoff(l2_impl, 'L0', local_projection=dict(node_id='node-1', request='x'))

        l3_impl = runtime.invoke('L3', self.l3_projection(), trajectory_id='guard', invocation_id='l3-impl')
        with self.assertRaises(ValueError):
            runtime.route_upward(l3_impl, trajectory_id='guard')
        with self.assertRaises(PermissionError):
            runtime.handoff(l3_impl, 'L1', local_projection=dict(node_id='node-1', task='x'))

        l1_no_blocking = runtime.invoke('L1', self.l1_projection(), trajectory_id='guard',
                                        invocation_id='l1-no-block')
        with self.assertRaises(ValueError):
            runtime.route_upward(l1_no_blocking, trajectory_id='guard')
        l1_blocking = runtime.invoke('L1', self.l1_projection(), trajectory_id='guard',
                                     invocation_id='l1-block')
        l0_projection = runtime.route_upward(l1_blocking, trajectory_id='guard')
        self.assertEqual(l0_projection['upstream']['from_role'], 'L1')

        forged = copy.deepcopy(l2_gap)
        forged['role'] = 'L3'
        with self.assertRaises(ValueError):
            runtime.route_upward(forged, trajectory_id='guard')

    def test_l0_three_lightweight_interaction_outputs_keep_five_tools(self):
        self.assertEqual(layered.L0_TOOL_NAMES,
                         ('repo_overview', 'find_symbol', 'read_region', 'find_references', 'ask_user'))
        self.assertEqual(layered.L0_TERMINAL_KINDS,
                         ('l0_reply', 'l0_triage', 'l0_final_delivery'))
        projection = self.l0_projection()
        for value in (self.l0_reply(), self.l0_triage(), self.l0_delivery()):
            self.assertEqual(layered.validate_role_output('L0', value, projection=projection), value)
            self.assertTrue(layered.l0_is_terminal(value))

        document = layered.role_output_schema('L0')
        self.assertEqual(
            sum(branch['properties']['kind']['const'] == 'l0_tool_call' for branch in document['oneOf']), 5)
        self.assertEqual(len(document['oneOf']), 5 + 1 + 3)
        kinds = {branch['properties']['kind']['const'] for branch in document['oneOf']}
        self.assertTrue(set(layered.L0_INTERACTION_KINDS) <= kinds)

        producer = ScriptedDemoModel([self.l0_reply(), self.l0_triage(), self.l0_delivery()])
        runtime = layered.LayeredRuntime(producer, role_templates={role: role for role in layered.ROLE_IDS})
        outputs = [runtime.invoke('L0', projection, trajectory_id='l0-light', invocation_id='l0-' + str(index))
                   for index in range(3)]
        self.assertEqual([row['content']['kind'] for row in outputs], list(layered.L0_INTERACTION_KINDS))
        for row in outputs:
            self.assertTrue(layered.l0_is_terminal(row['content']))
            self.assertFalse(row['training_eligible'])
            self.assertEqual(row['role'], 'L0')
        with self.assertRaises(ValueError):
            runtime.handoff(outputs[0], 'L1', local_projection=dict(node_id='node-1', task='x'))
        with self.assertRaises(ValueError):
            runtime.call_l0_tool(outputs[1])
        self.assertEqual([row['function']['name'] for row in runtime.l0_tools.definitions()],
                         list(layered.L0_TOOL_NAMES))

        bad = [
            self.l0_reply(reply=''),
            self.l0_reply(target='other-node'),
            self.l0_triage(request_class='PROGRAMMING'),
            self.l0_triage(route='DISPATCH_PROFESSIONAL'),
            self.l0_delivery(status='UNKNOWN'),
            dict(self.l0_delivery(), extra='no'),
            dict(self.l0_triage(), execute=True),
        ]
        for value in bad:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    layered.validate_role_output('L0', value, projection=projection)

    # -- df-layered-bidirectional: L3 snapshot matching and verification loop

    def test_l3_patch_snapshot_base_hash_and_original_mismatch_are_rejected(self):
        files = self.snapshot_files()
        before = copy.deepcopy(files)
        snapshot = layered.L3PatchSnapshot(files)
        self.assertEqual(snapshot.base_hash, digest(files))
        verifier = layered.L3PatchVerifier(snapshot)
        calls = []
        runner = layered.FixtureTestRunner(
            {'should_not_run': lambda root, context: calls.append(root) or True})

        result = verifier.verify(
            self.snapshot_patch(snapshot, original='    return other'), test_runner=runner)
        self.assertEqual(result['status'], 'FAIL')
        self.assertTrue(result['rejected'])
        self.assertEqual(result['error_code'], 'ORIGINAL_MISMATCH')
        self.assertEqual(result['stage'], 'patch-match')
        self.assertEqual(calls, [])
        self.assertEqual(result['feedback'][0]['code'], 'ORIGINAL_MISMATCH')
        self.assertEqual(result['upward_message']['content']['kind'], 'l3_need_context')
        self.assertEqual(result['upward_message']['content']['gap']['category'], 'IMPLEMENTATION')
        self.assertFalse(result['training_eligible'])

        wrong_hash = '0' * 64
        result_hash = verifier.verify(
            self.snapshot_patch(snapshot, base_hash=wrong_hash), test_runner=runner)
        self.assertEqual(result_hash['error_code'], 'BASE_HASH_MISMATCH')
        self.assertTrue(result_hash['rejected'])
        result_expected = verifier.verify(
            self.snapshot_patch(snapshot), base_hash=wrong_hash, test_runner=runner)
        self.assertEqual(result_expected['error_code'], 'BASE_HASH_MISMATCH')
        self.assertEqual(calls, [])

        result_missing = verifier.verify(
            self.snapshot_patch(snapshot, path='src/missing.py'), test_runner=runner)
        self.assertEqual(result_missing['error_code'], 'FILE_NOT_IN_SNAPSHOT')
        result_bounds = verifier.verify(
            self.snapshot_patch(snapshot, start_line=4, end_line=4), test_runner=runner)
        self.assertEqual(result_bounds['error_code'], 'LINE_RANGE_OUT_OF_BOUNDS')
        self.assertEqual(calls, [])

        bad_fim = self.snapshot_patch(
            snapshot, mode='fim', start_line=2, end_line=2,
            prefix='    return ', suffix='missing', replacement='value + 1')
        bad_fim.pop('original')
        result_fim = verifier.verify(bad_fim, test_runner=runner)
        self.assertEqual(result_fim['error_code'], 'FIM_CONTEXT_MISMATCH')

        result_gap = verifier.verify(self.l3_need())
        self.assertEqual(result_gap['status'], 'UNKNOWN')
        self.assertTrue(result_gap['rejected'])
        self.assertEqual(result_gap['error_code'], 'L3_GAP_NOT_IMPLEMENTATION')

        projection = dict(self.l3_projection(), base_hash=snapshot.base_hash)
        without_hash = self.snapshot_patch(snapshot)
        without_hash.pop('base_hash')
        with self.assertRaises(SchemaError):
            layered.validate_role_output('L3', without_hash, projection=projection)
        self.assertEqual(
            layered.validate_role_output('L3', self.snapshot_patch(snapshot), projection=projection),
            self.snapshot_patch(snapshot))
        self.assertEqual(files, before)
        self.assertEqual(snapshot.as_dict(), before)

    def test_l3_temp_copy_atomic_apply_and_independent_fixture_runner(self):
        files = self.snapshot_files()
        before = copy.deepcopy(files)
        snapshot = layered.L3PatchSnapshot(files)
        seen = {}

        def check_patch(root, context):
            seen['root'] = root
            seen['context'] = copy.deepcopy(context)
            seen['patched'] = (root / 'src/demo.py').read_text(encoding='utf-8')
            seen['other'] = (root / 'tests/fixture_case.py').read_text(encoding='utf-8')
            return seen['patched'] == 'def helper(value):\n    return value + 1\n'

        def check_context(root, context):
            return {'status': 'PASS' if context['base_hash'] == snapshot.base_hash else 'FAIL',
                    'reason': 'base hash propagated'}

        def raises(root, context):
            raise RuntimeError('fixture boom')

        runner = layered.FixtureTestRunner({'patched_file': check_patch, 'context': check_context})
        self.assertIsInstance(runner, layered.IndependentTestRunner)
        self.assertEqual(runner.mode, 'offline-fixture')
        self.assertFalse(runner.network_enabled)
        self.assertFalse(runner.os_sandbox)
        self.assertIn('temporary-copy-only', runner.isolation_boundary)

        verifier = layered.L3PatchVerifier(snapshot)
        result = verifier.verify(
            self.snapshot_patch(snapshot), test_runner=runner,
            base_hash=snapshot.base_hash, trajectory_id='verify-pass', attempt_id='attempt-pass')
        self.assertEqual(result['status'], 'PASS')
        self.assertTrue(result['accepted'])
        self.assertFalse(result['rejected'])
        self.assertIsNone(result['upward_message'])
        self.assertEqual(result['feedback'], [])
        self.assertEqual(result['snapshot_digest'], snapshot.base_hash)
        self.assertEqual(result['test_result']['status'], 'PASS')
        self.assertEqual(len(result['test_result']['cases']), 2)
        self.assertFalse(result['isolation']['original_workspace_mutated'])
        self.assertFalse(result['isolation']['network_enabled'])
        self.assertFalse(result['isolation']['os_sandbox'])
        self.assertFalse(result['isolation']['formal_evidence'])
        self.assertFalse(result['training_eligible'])
        self.assertEqual(seen['patched'], 'def helper(value):\n    return value + 1\n')
        self.assertEqual(seen['other'], files['tests/fixture_case.py'])
        self.assertEqual(seen['context']['base_hash'], snapshot.base_hash)

        fim_files = {
            'src/demo.py': 'def helper(value):\n    return value  # keep\n',
            'tests/fixture_case.py': '# independent fixture file\n',
        }
        fim_snapshot = layered.L3PatchSnapshot(fim_files)
        fim_seen = {}

        def check_fim(root, context):
            fim_seen['root'] = root
            fim_seen['text'] = (root / 'src/demo.py').read_text(encoding='utf-8')
            return fim_seen['text'] == 'def helper(value):\n    return value + 1  # keep\n'

        fim_runner = layered.FixtureTestRunner({'fim_anchor_match': check_fim})
        fim = dict(
            kind='l3_local_edit', target='node-1', path='src/demo.py', mode='fim',
            start_line=2, end_line=2, prefix='    return ', suffix='  # keep',
            replacement='value + 1', base_hash=fim_snapshot.base_hash)
        fim_result = layered.L3PatchVerifier(fim_snapshot).verify(fim, test_runner=fim_runner)
        self.assertEqual(fim_result['status'], 'PASS')
        self.assertEqual(fim_seen['text'], 'def helper(value):\n    return value + 1  # keep\n')
        self.assertFalse(Path(seen['root']).exists())
        self.assertFalse(Path(fim_seen['root']).exists())
        self.assertEqual(files, before)
        self.assertEqual(snapshot.as_dict(), before)

        no_runner = verifier.verify(self.snapshot_patch(snapshot))
        self.assertEqual(no_runner['status'], 'UNKNOWN')
        self.assertTrue(no_runner['rejected'])
        self.assertEqual(no_runner['error_code'], 'NO_TEST_RUNNER')
        self.assertEqual(no_runner['upward_message']['content']['status'], 'UNKNOWN')

        invalid_runner = layered.FixtureTestRunner({'invalid': lambda root, context: 'not a result'})
        invalid_result = verifier.verify(self.snapshot_patch(snapshot), test_runner=invalid_runner)
        self.assertEqual(invalid_result['status'], 'UNKNOWN')
        self.assertFalse(invalid_result['accepted'])
        self.assertEqual(invalid_result['error_code'], 'TEST_UNKNOWN')

        broken_runner = layered.FixtureTestRunner({'raises': raises})
        broken_result = verifier.verify(self.snapshot_patch(snapshot), test_runner=broken_runner)
        self.assertEqual(broken_result['status'], 'FAIL')
        self.assertEqual(broken_result['error_code'], 'TEST_FAILED')

    def test_l3_verification_failure_returns_gap_and_feedback_to_l2(self):
        snapshot = layered.L3PatchSnapshot(self.snapshot_files())
        projection = dict(self.l3_projection(), base_hash=snapshot.base_hash)
        patch = self.snapshot_patch(snapshot)
        l2_after = self.l2_bir()
        producer = ScriptedDemoModel([patch, l2_after])
        prompts = {role: role + '_ONLY_PROMPT_SENTINEL' for role in layered.ROLE_IDS}
        runtime = layered.LayeredRuntime(producer, store=self.store, role_templates=prompts)

        l3 = runtime.invoke('L3', projection, trajectory_id='verify-flow', invocation_id='l3-attempt')
        failing_runner = layered.FixtureTestRunner({
            'increment_contract': lambda root, context: {
                'status': 'FAIL', 'reason': 'expected value + 1'},
        })
        l2_local = dict(
            node_id='node-1', task='Return value + 1',
            bcs=dict(function='demo', symbols=['fn:demo/sym:value']),
            primitives=['str.strip'])
        flow = runtime.verify_and_return_l3(
            l3, snapshot, test_runner=failing_runner, projection=projection,
            local_projection=l2_local, trajectory_id='verify-flow')
        verification = flow['verification']
        self.assertEqual(verification['status'], 'FAIL')
        self.assertEqual(verification['error_code'], 'TEST_FAILED')
        self.assertTrue(verification['rejected'])
        self.assertFalse(verification['training_eligible'])
        self.assertEqual(
            verification['feedback'],
            [dict(code='TEST_FAILED',
                  message='independent fixture tests failed: increment_contract')])
        self.assertEqual(verification['upward_message']['content']['kind'], 'l3_need_context')
        self.assertEqual(verification['upward_message']['content']['gap']['category'], 'VERIFICATION')

        l2_projection = flow['l2_projection']
        self.assertEqual(l2_projection['upstream']['from_role'], 'L3')
        self.assertEqual(l2_projection['upstream']['message']['kind'], 'l3_need_context')
        self.assertEqual(l2_projection['feedback'], verification['feedback'])
        self.assertNotIn('feedback', l2_local)
        self.assertNotIn('upstream', l2_local)

        handoffs = [row for row in runtime.trajectory.handoffs if row['direction'] == 'upward']
        self.assertEqual(len(handoffs), 1)
        self.assertEqual((handoffs[0]['from_role'], handoffs[0]['to_role']), ('L3', 'L2'))
        self.assertEqual(handoffs[0]['handoff_kind'], 'gap')
        self.assertEqual(handoffs[0]['gap']['category'], 'VERIFICATION')
        self.assertFalse(handoffs[0]['training_eligible'])
        verifications = runtime.trajectory.verifications
        self.assertEqual(len(verifications), 1)
        self.assertEqual(verifications[0]['kind'], 'layered-verification-result')
        self.assertFalse(verifications[0]['training_eligible'])

        l2 = runtime.invoke('L2', l2_projection, trajectory_id='verify-flow', invocation_id='l2-repair')
        self.assertEqual(l2['content'], l2_after)
        l2_request = producer.requests[-1]
        self.assertEqual(l2_request['projection']['feedback'], verification['feedback'])
        self.assertEqual(l2_request['projection']['upstream']['from_role'], 'L3')
        self.assertEqual(l2_request['system_prompt'], 'L2_ONLY_PROMPT_SENTINEL')
        self.assertNotIn('L3_ONLY_PROMPT_SENTINEL', canonical(l2_request))

        wrong = self.snapshot_patch(snapshot, original='    return nope')
        runtime_mismatch = layered.LayeredRuntime(
            ScriptedDemoModel([wrong]), store=self.store, role_templates=prompts)
        l3_wrong = runtime_mismatch.invoke(
            'L3', projection, trajectory_id='mismatch-flow', invocation_id='l3-wrong')
        mismatch_flow = runtime_mismatch.verify_and_return_l3(
            l3_wrong, snapshot, test_runner=failing_runner, projection=projection,
            trajectory_id='mismatch-flow')
        self.assertEqual(mismatch_flow['verification']['error_code'], 'ORIGINAL_MISMATCH')
        self.assertEqual(
            mismatch_flow['l2_projection']['upstream']['message']['gap']['category'],
            'IMPLEMENTATION')
        self.assertEqual(
            mismatch_flow['l2_projection']['feedback'][0]['code'], 'ORIGINAL_MISMATCH')

        runtime_pass = layered.LayeredRuntime(
            ScriptedDemoModel([patch]), store=self.store, role_templates=prompts)
        l3_pass = runtime_pass.invoke(
            'L3', projection, trajectory_id='pass-flow', invocation_id='l3-pass')
        passing_runner = layered.FixtureTestRunner({'ok': lambda root, context: True})
        pass_flow = runtime_pass.verify_and_return_l3(
            l3_pass, snapshot, test_runner=passing_runner, projection=projection,
            trajectory_id='pass-flow')
        self.assertEqual(pass_flow['verification']['status'], 'PASS')
        self.assertIsNone(pass_flow['l2_projection'])
        self.assertEqual(runtime_pass.trajectory.handoffs, [])
        for row in self.store.records('raw'):
            self.assertIs(row.get('training_eligible'), False)


class EvidenceRoutingHarnessTests(unittest.TestCase):
    """Work-order B: trusted Event gating for metadata/handoff/route_upward."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'store')

    def _l1_projection(self):
        return dict(node_id='node-1', task='Return the provided value', constraints=['no mutation'],
                    context='public context')

    def _l1_hole(self, description='缺少 binding 来源'):
        return dict(
            kind='l1_formal_goal_contract', target='node-1',
            goal=dict(statement='Return the provided value unchanged'),
            contract=dict(
                inputs=[dict(name='value', type=dict(builtin='str'))],
                output=dict(builtin='str'),
                requires=[dict(predicate='value is a valid string')],
                ensures=[dict(predicate='result equals value')],
                effects=[],
            ),
            holes=[dict(id='H1', kind='implementation', description=description,
                        question='please provide it', blocking=True)],
        )

    def _l1_ready(self):
        return dict(
            kind='l1_formal_goal_contract', target='node-1',
            goal=dict(statement='Return the provided value unchanged'),
            contract=dict(
                inputs=[dict(name='value', type=dict(builtin='str'))],
                output=dict(builtin='str'),
                requires=[dict(predicate='value is a valid string')],
                ensures=[dict(predicate='result equals value')],
                effects=[],
            ),
            holes=[],
        )

    def test_resolve_l1_trusted_event_gates_upward_and_handoff(self):
        producer = ScriptedDemoModel([self._l1_hole('缺少 binding 来源')])
        runtime = layered.LayeredRuntime(
            producer, store=self.store, run_id='evidence-run',
            role_templates={role: role for role in layered.ROLE_IDS},
            routing_mode='evidence')
        l1 = runtime.invoke('L1', self._l1_projection(), trajectory_id='ev-1',
                            invocation_id='ev-l1')
        # Model-authored blocking hole is not a route by itself.
        with self.assertRaises(PermissionError):
            runtime.route_upward(l1, trajectory_id='ev-1')
        with self.assertRaises(PermissionError):
            runtime.handoff(l1, 'L2', local_projection=dict(
                node_id='node-1', task='x', bcs=dict(function='demo', symbols=[])),
                trajectory_id='ev-1')
        forged = copy.deepcopy(l1)
        forged['trusted_event_id'] = 'forged-by-model'
        with self.assertRaises(PermissionError):
            runtime.route_upward(forged, trajectory_id='ev-1')
        routed_meta = copy.deepcopy(l1)
        routed_meta['route'] = 'FETCH'
        with self.assertRaises(PermissionError):
            runtime.route_upward(routed_meta, trajectory_id='ev-1')

        context = dict(
            node_id='node-1', origin='node-1', projection=self._l1_projection(),
            task_meta=dict(specified=True),
            evidence_index=dict(
                required_slots={'binding_source': dict(
                    owner='project', critical=True, source='binding_source', snapshot='snap-1')},
                slots={'binding_source': dict(present=False, searched=True)},
                evidence_refs=['ev-binding'],
                can_fetch=True,
            ),
        )
        resolution = runtime.resolve_l1(l1['content'], context)
        self.assertEqual(set(resolution), {'event', 'accepted_content_ref'})
        event = resolution['event']
        self.assertIsNone(resolution['accepted_content_ref'])
        self.assertEqual((event['to'], event['category'], event['reason'], event['route']),
                         ('L0', 'MISSING_FACT', 'bindingSource', 'FETCH'))

        projection = runtime.route_upward(
            l1, trajectory_id='ev-1', trusted_event=event)
        self.assertEqual(projection['upstream']['from_role'], 'L1')
        self.assertIn('bindingSource', projection['request'])
        record = runtime.trajectory.handoffs[-1]
        self.assertEqual(record['handoff_kind'], 'gap')
        self.assertEqual(record['gap']['category'], 'MISSING_FACT')
        self.assertEqual(record['gap']['needed_from'], 'L0')
        self.assertIn('trusted_event', record)
        self.assertFalse(record['training_eligible'])
        self.assertTrue(any(row.get('kind') == 'layered-trusted-event'
                            for row in self.store.records('raw')))

        # A trusted NEXT Event accepts the content and allows L1 -> L2 handoff.
        producer2 = ScriptedDemoModel([self._l1_ready()])
        runtime2 = layered.LayeredRuntime(
            producer2, store=self.store, run_id='evidence-ready',
            role_templates={role: role for role in layered.ROLE_IDS},
            routing_mode='evidence')
        l1_ready = runtime2.invoke('L1', self._l1_projection(), trajectory_id='ev-ready',
                                   invocation_id='ev-ready-l1')
        ready = runtime2.resolve_l1(
            l1_ready['content'],
            dict(node_id='node-1', projection=self._l1_projection(),
                 task_meta=dict(specified=True)))
        self.assertEqual(ready['event']['reason'], 'ready')
        self.assertTrue(ready['accepted_content_ref'])
        l2_projection = runtime2.handoff(
            l1_ready, 'L2',
            local_projection=dict(node_id='node-1', task='Return value',
                                  bcs=dict(function='demo', symbols=[])),
            trajectory_id='ev-ready', trusted_event=ready['event'])
        self.assertEqual(l2_projection['upstream']['from_role'], 'L1')
        self.assertEqual(runtime2.trajectory.handoffs[-1]['handoff_kind'], 'forward')
        self.assertFalse(runtime2.trajectory.handoffs[-1]['training_eligible'])

    def test_evidence_mode_l1_overblocking_example_is_compensated_but_never_user_ask(self):
        producer = ScriptedDemoModel([self._l1_hole('缺少 rows 示例')])
        runtime = layered.LayeredRuntime(
            producer, store=self.store, run_id='evidence-example',
            role_templates={role: role for role in layered.ROLE_IDS},
            routing_mode='evidence')
        l1 = runtime.invoke('L1', self._l1_projection(), trajectory_id='ev-example',
                            invocation_id='ev-example-l1')
        context = dict(
            node_id='node-1', projection=self._l1_projection(),
            task_meta=dict(specified=True),
            evidence_index=dict(
                required_slots={'rows': dict(owner='L1', critical=True,
                                             source='task', snapshot='snap-1')},
                slots={'rows': dict(present=True, projected=True)},
                evidence_refs=['ev-rows'],
            ),
        )
        first = runtime.resolve_l1(l1['content'], context)
        self.assertIsNone(first['event']['category'])
        self.assertEqual(first['event']['reason'], 'exampleOnly')
        self.assertNotEqual(first['event']['category'], gaps.GAP_MISSING_REQUIREMENT)
        self.assertIsNone(first['accepted_content_ref'])
        # The bounded correction asks the model to remove its own overblocking
        # hole; the corrected L1 content is then accepted.  Runtime never erases
        # the referenced hole from model output itself.
        retry_context = dict(context, model_correction_attempted=True)
        second = runtime.resolve_l1(self._l1_ready(), retry_context)
        self.assertEqual(second['event']['reason'], 'ready')
        self.assertTrue(second['accepted_content_ref'])
        self.assertEqual(second['event']['category'], None)

    def test_l0_read_only_tool_path_is_unchanged_in_evidence_mode(self):
        tool_content = dict(kind='l0_tool_call', call_id='c1', tool='read_region',
                            arguments=dict(path='src/demo.py', start_line=1, end_line=1))
        producer = ScriptedDemoModel([tool_content])
        runtime = layered.LayeredRuntime(
            producer, store=self.store,
            role_templates={role: role for role in layered.ROLE_IDS},
            routing_mode='evidence',
            repo={'src/demo.py': 'def helper(value):\n    return value\n'})
        message = runtime.invoke('L0', dict(node_id='node-1', request='Read helper'),
                                 trajectory_id='l0-ev', invocation_id='l0-tool')
        self.assertEqual(message['content']['kind'], 'l0_tool_call')
        observation = runtime.call_l0_tool(message)
        self.assertEqual(observation['status'], 'OK')
        self.assertEqual(observation['tool'], 'read_region')
        self.assertTrue(observation['read_only'])
        self.assertEqual(layered.L0_TOOL_NAMES,
                         ('repo_overview', 'find_symbol', 'read_region',
                          'find_references', 'ask_user'))


class LightweightHarnessTests(unittest.TestCase):
    """lw/0.1 view selection, closed branches and unchanged legacy defaults."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'store')

    def _l1(self):
        return {
            'kind': 'l1_formal_goal_contract', 'target': 'node-1',
            'goal': {'statement': 'Return x'}, 'contract': {
                'inputs': [{'name': 'x', 'type': {'builtin': 'int'}}],
                'output': {'builtin': 'int'}, 'requires': [],
                'ensures': [{'predicate': 'result equals x'}], 'effects': [],
            }, 'holes': [],
        }

    def _candidate(self, permission=True, **changes):
        value = {
            'id': 'demo.clean', 'revision': 1,
            'candidate_class': 'formal_candidate' if permission else 'reference_candidate',
            'permission': {
                'formal_candidate': bool(permission), 'reference_only': not permission,
                'plan_reference_allowed': bool(permission), 'binding_authorized': False,
                'executable': False, 'mutually_exclusive': True,
            },
            'binding_authorized': False, 'executable': False,
        }
        value.update(changes)
        return value

    def _l2_projection(self, **changes):
        snapshot = {'scope': 'projectA', 'profile': 'py312r3'}
        value = {
            'node_id': 'node-1',
            'bcs': lw.project_bcs(self._l1(), snapshot),
            'symbol_scope': layered.external_symbol_scope([], evidence='task_signature'),
            'candidates': {'p1': self._candidate()},
        }
        value.update(changes)
        return value

    def _plan(self, **changes):
        value = {
            'kind': lw.PLAN_KIND,
            'steps': [{'in': ['x'], 'do': 'return x', 'out': 'result', 'checks': ['c1']}],
            'return': 'result',
        }
        value.update(changes)
        return value

    def _l3_projection(self, *, base_hash=None, **changes):
        value = {
            'node_id': 'node-1', 'bcs': self._l2_projection()['bcs'],
            'plan': self._plan(), 'symbol_scope': self._l2_projection()['symbol_scope'],
            'candidates': self._l2_projection()['candidates'],
            'path': 'src/demo.py', 'region': {'start_line': 1, 'end_line': 20},
        }
        if base_hash is not None:
            value['base_hash'] = base_hash
        value.update(changes)
        return value

    def test_lightweight_projection_and_output_branches_are_independent(self):
        projection = self._l2_projection()
        projection_schema = layered.role_projection_schema('L2', view='lw/0.1')
        self.assertEqual(set(projection_schema['properties']),
                         {'node_id', 'bcs', 'symbol_scope', 'candidates', 'feedback'})
        self.assertEqual(set(projection_schema['required']),
                         {'node_id', 'bcs', 'symbol_scope', 'candidates'})
        self.assertEqual(layered.validate_role_projection('L2', projection, view='lw/0.1'),
                         projection)

        output = layered.role_output_schema('L2', projection=projection, view='lw/0.1')
        kinds = [branch['properties']['kind'].get('const') for branch in output['oneOf']]
        self.assertEqual(kinds, ['bir_body', 'l2_primitive_bind', 'l2_primitive_plan',
                                 'l2_behavior_plan_v2', 'l2_need_context'])
        # Strict BIR branch remains available and unchanged in the compact view.
        bir = dict(kind='bir_body', candidate_id='c1', target='node-1', function='demo',
                   body=[dict(op='return', value=dict(const=1))])
        self.assertEqual(layered.validate_role_output('L2', bir, projection=projection,
                                                      view='lw/0.1'), bir)
        legacy = layered.role_output_schema('L2', projection=None, view='legacy')
        legacy_kinds = [branch['properties']['kind'].get('const') for branch in legacy['oneOf']]
        self.assertIn('l2_behavior_plan', legacy_kinds)
        self.assertNotIn('l2_behavior_plan_v2', legacy_kinds)
        # L0/L1 inputs and outputs are identical in both views.
        for role in ('L0', 'L1'):
            self.assertEqual(digest(layered.role_projection_schema(role, view='legacy')),
                             digest(layered.role_projection_schema(role, view='lw/0.1')))
            self.assertEqual(digest(layered.role_output_schema(role, view='legacy')),
                             digest(layered.role_output_schema(role, view='lw/0.1')))

    def test_runtime_selects_view_before_request_and_keeps_original_and_expanded_digests(self):
        plan = self._plan()
        producer = ScriptedDemoModel([plan])
        runtime = layered.LayeredRuntime(producer, store=self.store, view='lw/0.1')
        projection = self._l2_projection()
        message = runtime.invoke('L2', projection, trajectory_id='lw-run',
                                 invocation_id='lw-invoke')
        request = producer.requests[0]
        self.assertIn('轻量通道 lw/0.1', request['system_prompt'])
        request_kinds = [branch['properties']['kind'].get('const')
                         for branch in request['response_schema']['oneOf']]
        self.assertIn('l2_behavior_plan_v2', request_kinds)
        self.assertNotIn('l2_behavior_plan', request_kinds)
        self.assertEqual(message['view'], 'lw/0.1')
        summary = message['expanded_summary']
        self.assertEqual(summary['original_digest'], digest(plan))
        self.assertEqual(summary['view'], 'lw/0.1')
        self.assertIs(summary['training_eligible'], False)
        self.assertIs(summary['formal_pass'], False)
        record = next(row for row in self.store.records('raw')
                      if row.get('kind') == 'layered-role-trajectory'
                      and row.get('invocation_id') == 'lw-invoke')
        self.assertEqual(record['view'], 'lw/0.1')
        self.assertEqual(record['original_digest'], digest(plan))
        self.assertTrue(record['expanded_digest'])
        self.assertIs(record['training_eligible'], False)
        raw = self.store.read(record['raw_ref'])
        self.assertEqual(raw, plan)
        self.assertNotIn('lossless_v1', raw)
        # Legacy runtime default remains byte-for-byte on the old channel.
        legacy_producer = ScriptedDemoModel([{
            'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
            'target': 'node-1', 'goal_ref': 'L1:goal',
            'steps': [{'id': 's1', 'kind': 'implementation_obligation',
                       'proposal_ref': 'proposal:x', 'inputs': ['x'], 'output': 'r',
                       'constraints': ['c'], 'allowed_effects': [],
                       'verification_obligations': ['v']}],
            'proposals': [{'kind': 'primitive_suggestion', 'name': 'x',
                           'needed_function': 'x', 'inputs': [{'unknown': True}],
                           'output': {'unknown': True}, 'requires': [], 'ensures': ['v'],
                           'effects': [], 'related_task': 'node-1'}],
            'return': 'r',
        }])
        legacy_runtime = layered.LayeredRuntime(legacy_producer, store=self.store)
        legacy_runtime.invoke('L2', dict(
            node_id='node-1', task='legacy task',
            bcs={'function': 'demo', 'symbols': ['fn:demo/sym:x']}, primitives=[]),
            trajectory_id='legacy-run', invocation_id='legacy-invoke')
        legacy_request = legacy_producer.requests[0]
        self.assertEqual(legacy_runtime.view, 'legacy')
        self.assertNotIn('轻量通道 lw/0.1', legacy_request['system_prompt'])
        legacy_kinds = [branch['properties']['kind'].get('const')
                        for branch in legacy_request['response_schema']['oneOf']]
        self.assertIn('l2_behavior_plan', legacy_kinds)
        self.assertNotIn('l2_behavior_plan_v2', legacy_kinds)

    def test_wrong_version_echo_drift_and_unauthorized_fields_are_rejected(self):
        projection = self._l2_projection()
        v2 = self._plan()
        v1 = {
            'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
            'target': 'node-1', 'goal_ref': 'L1:goal',
            'steps': [{'id': 's1', 'kind': 'implementation_obligation',
                       'proposal_ref': 'proposal:x', 'inputs': ['x'], 'output': 'r',
                       'constraints': ['c'], 'allowed_effects': [],
                       'verification_obligations': ['v']}],
            'proposals': [{'kind': 'primitive_suggestion', 'name': 'x',
                           'needed_function': 'x', 'inputs': [{'unknown': True}],
                           'output': {'unknown': True}, 'requires': [], 'ensures': ['v'],
                           'effects': [], 'related_task': 'node-1'}], 'return': 'r',
        }
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', v1, projection=projection, view='lw/0.1')
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', v2, view='legacy')
        # Echo drift is rejected, not silently rewritten, in the compact view.
        l3 = self._l3_projection()
        l3_edit = dict(kind='l3_local_edit', target='wrong-node', path='src/demo.py',
                       mode='patch', start_line=1, end_line=1, original='x',
                       replacement='y')
        with self.assertRaises(layered.LayeredSchemaError) as caught:
            layered.fill_role_context_defaults('L3', l3_edit, l3, view='lw/0.1')
        self.assertEqual(caught.exception.code, 'LAYERED_ECHO_CONFLICT')
        gap = dict(kind='l2_need_context', target='wrong-node', status='NEED_CONTEXT',
                   gap={'category': 'CONTRACT', 'description': 'need'})
        with self.assertRaises(layered.LayeredSchemaError):
            layered.fill_role_context_defaults('L2', gap, projection, view='lw/0.1')
        # Missing echo fields are still filled deterministically.
        missing_target = copy.deepcopy(l3_edit)
        del missing_target['target']
        filled, fills = layered.fill_role_context_defaults(
            'L3', missing_target, l3, view='lw/0.1')
        self.assertEqual(filled['target'], 'node-1')
        self.assertTrue(any(row['field'] == '$.target' for row in fills))
        # Unauthorized legacy/extra fields are rejected by closed lw schemas.
        for bad_projection in (
                dict(projection, task='legacy-only'),
                dict(projection, primitives=[]),
                dict(projection, upstream={'from_role': 'L1', 'message': self._l1()}),
                dict(projection, candidates={'p1': dict(self._candidate(), extra=True)})):
            with self.subTest(keys=sorted(bad_projection)):
                with self.assertRaises(ValueError):
                    layered.validate_role_projection('L2', bad_projection, view='lw/0.1')
        with_extra = dict(v2, target='node-1')
        with self.assertRaises(ValueError):
            layered.validate_role_output('L2', with_extra, projection=projection, view='lw/0.1')

    def test_l3_patch_and_fim_boundaries_and_original_anchors_remain(self):
        l3_projection = self._l3_projection()
        schema = layered.role_output_schema('L3', projection=l3_projection, view='lw/0.1')
        kinds = [branch['properties']['kind'].get('const') for branch in schema['oneOf']]
        self.assertEqual(kinds, ['l3_local_edit', 'l3_local_edit', 'l3_need_context'])
        for branch in schema['oneOf'][:2]:
            self.assertIn('plan_fidelity', branch['properties'])
            self.assertIn('base_hash', branch['properties'])
        patch = dict(kind='l3_local_edit', target='node-1', path='src/demo.py',
                     mode='patch', start_line=3, end_line=3, original='    return x',
                     replacement='    return x + 1')
        fim = dict(kind='l3_local_edit', target='node-1', path='src/demo.py',
                   mode='fim', start_line=3, end_line=3, prefix='    return ',
                   suffix='', replacement='x + 1')
        # FIM suffix schema requires nonempty suffix, matching legacy boundary.
        with self.assertRaises(ValueError):
            layered.validate_role_output('L3', fim, projection=l3_projection, view='lw/0.1')
        fim['suffix'] = '  # note'
        self.assertEqual(layered.validate_role_output('L3', patch, projection=l3_projection,
                                                      view='lw/0.1'), patch)
        self.assertEqual(layered.validate_role_output('L3', fim, projection=l3_projection,
                                                      view='lw/0.1'), fim)
        out_of_region = dict(patch, start_line=21, end_line=21)
        with self.assertRaises(ValueError):
            layered.validate_role_output('L3', out_of_region, projection=l3_projection,
                                         view='lw/0.1')
        wrong_path = dict(patch, path='src/other.py')
        with self.assertRaises(ValueError):
            layered.validate_role_output('L3', wrong_path, projection=l3_projection,
                                         view='lw/0.1')
        # The existing atomic verifier still enforces exact original/FIM anchors.
        source = 'def demo(x):\n    return x  # note\n'
        snapshot = layered.L3PatchSnapshot({'src/demo.py': source})
        exact = dict(patch, start_line=2, end_line=2, original='    return x  # note',
                     replacement='    return x + 1  # note', base_hash=snapshot.base_hash)
        runner = layered.FixtureTestRunner({'ok': lambda root, context: True})
        verification = layered.L3PatchVerifier(snapshot).verify(
            exact, projection=l3_projection, test_runner=runner, view='lw/0.1')
        self.assertEqual(verification['status'], 'PASS')
        self.assertIs(verification['training_eligible'], False)
        mismatch = dict(exact, original='    return x')
        rejected = layered.L3PatchVerifier(snapshot).verify(
            mismatch, projection=l3_projection, test_runner=runner, view='lw/0.1')
        self.assertEqual(rejected['error_code'], 'ORIGINAL_MISMATCH')
        # FIM anchor mismatch is also not normalized away.
        fim_exact = dict(kind='l3_local_edit', target='node-1', path='src/demo.py',
                         mode='fim', start_line=2, end_line=2, prefix='    return ',
                         suffix='  # note', replacement='x + 1', base_hash=snapshot.base_hash)
        self.assertEqual(layered.L3PatchVerifier(snapshot).verify(
            fim_exact, projection=l3_projection, test_runner=runner,
            view='lw/0.1')['status'], 'PASS')
        fim_bad = dict(fim_exact, prefix='    return  ')
        self.assertEqual(layered.L3PatchVerifier(snapshot).verify(
            fim_bad, projection=l3_projection, test_runner=runner,
            view='lw/0.1')['error_code'], 'FIM_CONTEXT_MISMATCH')

    def test_versioned_prompts_keep_legacy_digests_and_do_not_leak_answers(self):
        expected_legacy = {
            'L0': '736265665eba6814ad85c45488903b6eb31b1a0e2d765300a9d156e5b8912a50',
            'L1': '2b6a1552fec997975a601c89e100ddc6e356e2e0015b4f4cd6843e08b70c92b3',
            'L2': '8ec3f895e7b9716ae281961224887c747654a79691b91a83bc8534ef13cc0ed4',
            'L3': '28f28eeee30e5a820c9bb0889e634af8d08da71d0ec94907fb384e812309e320',
        }
        for role in layered.ROLE_IDS:
            legacy = layered.load_role_template(role, view='legacy')
            compact = layered.load_role_template(role, view='lw/0.1')
            self.assertEqual(digest(legacy), expected_legacy[role])
            self.assertNotIn('轻量通道 lw/0.1', legacy)
            self.assertIn('轻量通道 lw/0.1', compact)
            self.assertNotIn('lightweight.py', compact)
            self.assertEqual(compact.count('response_schema'), legacy.count('response_schema'))
            self.assertNotIn('"$schema"', compact)
            self.assertNotIn('hidden_cases', compact)
            self.assertNotIn('expected_return', compact)
        with self.assertRaises(ValueError):
            layered.load_role_template('L2', view='lw/0.2')
        # NDT prompt helpers select the same version explicitly and keep legacy digests.
        legacy_hashes = {
            'n_l2_prompt': '5d649ea87fd12b32f30a0ec158505bbf45f0f964c56cfe359aae3becf3afc163',
            'd_l2_prompt': '0de784dfebd5782c42eb74dfff3bbe10158c726a3b98c1deeabf325be0639b7f',
            't_conversion_prompt': '95d61f2a40d77e7f7281734a68c4ba9a3188e2ac6cbffebaf9f4d6feb241d42f',
            'l3_ndt_prompt': '79e01fcc8fe31b883f419f47c7bc3e63577741ce2c64142d8f00c568ed71bb76',
        }
        for name, expected in legacy_hashes.items():
            fn = getattr(ndt, name)
            self.assertEqual(digest(fn()), expected)
            self.assertNotIn('轻量通道 lw/0.1', fn())
            selected = fn(view='lw/0.1')
            self.assertIn('轻量通道 lw/0.1', selected)
            self.assertIn('轻量通道 lw/0.1', fn(layered.load_role_template(
                'L3' if name == 'l3_ndt_prompt' else 'L2', view='lw/0.1')))
        self.assertIn('不得自行补写', ndt.t_conversion_prompt(view='lw/0.1'))


class LightweightHandoffTests(unittest.TestCase):
    """Work-order E: real H/E view handoff, accountability and D schema wiring."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'store')
        self.source = 'def demo(x):\n    return x\n'
        self.snapshot = layered.L3PatchSnapshot({'src/demo.py': self.source})

    def _bcs(self, *, terms, requires=(), ensures=('c1',), effects=(),
             inputs=None, result='int'):
        return {
            'goal': 'Return the bounded result', 'inputs': inputs or {'x': 'int'},
            'result': result, 'terms': dict(terms), 'requires': list(requires),
            'ensures': list(ensures), 'effects': list(effects), 'facts': {},
            'scope': 'projectA', 'profile': 'py312r3',
        }

    def _plan(self, steps, return_ref=None):
        return {
            'kind': lw.PLAN_KIND, 'steps': copy.deepcopy(steps),
            'return': return_ref or steps[-1]['out'],
        }

    def _projection(self, bcs, plan, *, handoff=None, candidates=None,
                    path='src/demo.py', region=None, base_hash=None):
        value = {
            'node_id': 'node-1', 'bcs': bcs, 'plan': plan,
            'symbol_scope': layered.external_symbol_scope([], evidence='task_signature'),
            'path': path, 'region': region or {'start_line': 1, 'end_line': 20},
        }
        if handoff is not None:
            value['plan_handoff'] = handoff
            value['require_fidelity'] = True
        if candidates is not None:
            value['candidates'] = candidates
        if base_hash is not None:
            value['base_hash'] = base_hash
        return value

    def _fidelity(self, handoff, *, adopted=None, omitted=()):
        items = [{'id': 's' + str(index), 'kind': 'step',
                  'reason': 'implemented as declared'}
                 for index in range(1, len(handoff.get('steps') or []) + 1)
                 if 's' + str(index) not in set(omitted)]
        return {'adopted': adopted if adopted is not None else items,
                'adapted': [], 'not_adopted': [], 'deviations': [],
                'contract_change': False}

    def _patch(self, handoff, *, replacement='    return x', original='    return x',
               base_hash=None, fidelity=None, start_line=2, end_line=2,
               path='src/demo.py'):
        value = {
            'kind': 'l3_local_edit', 'target': 'node-1', 'path': path,
            'mode': 'patch', 'start_line': start_line, 'end_line': end_line,
            'original': original, 'replacement': replacement,
        }
        if base_hash is not None:
            value['base_hash'] = base_hash
        if fidelity is not None:
            value['plan_fidelity'] = fidelity
        return value

    def test_view_handoff_closure_input_order_and_version_guard(self):
        terms = {'c1': 'x is an exact integer', 'c2': 'result equals x',
                 'c3': 'input is not modified', 'c_unreachable': 'never referenced'}
        bcs = self._bcs(terms=terms, requires=['c1'], ensures=['c2', 'c3'])
        bcs['terms']['c_unreachable'] = 'unreachable clause must not enter handoff'
        plan = self._plan([
            {'in': ['x', 'x'], 'do': 'copy input', 'out': 'y',
             'rules': ['c1'], 'checks': ['c2']},
            {'in': ['y', 'x'], 'do': 'return result', 'out': 'result',
             'checks': ['c2', 'c3']},
        ])
        handoff = handoffs.build_view_handoff(plan, bcs)
        self.assertEqual(set(handoff), {
            'schema', 'steps', 'terms', 'return', 'require_fidelity'})
        self.assertEqual(handoff['schema'], 'lw_handoff_01')
        self.assertEqual(handoff['steps'], plan['steps'])
        self.assertEqual(handoff['return'], 'result')
        self.assertIs(handoff['require_fidelity'], True)
        self.assertEqual(list(handoff['terms']), ['c1', 'c2', 'c3'])
        self.assertNotIn('c_unreachable', handoff['terms'])
        report = handoffs.accountability(handoff, plan=plan, bcs=bcs)
        self.assertTrue(report['valid'], report['violations'])
        self.assertEqual(list(report['index']), ['s1', 's2'])
        self.assertTrue(report['input_order']['preserved'])
        self.assertEqual(report['input_order']['steps']['s1'], ['x', 'x'])
        self.assertEqual(report['input_order']['steps']['s2'], ['y', 'x'])
        self.assertTrue(report['clause_closure']['complete'])
        for bucket in handoffs.EVIDENCE_BUCKETS:
            self.assertIn(bucket, report['evidence_separation'])

        # Reordering original inputs is rejected even though every name still
        # resolves in the generic Plan language.
        tampered = copy.deepcopy(handoff)
        tampered['steps'][1]['in'] = ['x', 'y']
        valid_bcs = copy.deepcopy(bcs)
        valid_bcs['terms'].pop('c_unreachable')
        tamper_report = handoffs.accountability(tampered, plan=plan, bcs=valid_bcs)
        self.assertFalse(tamper_report['valid'])
        self.assertIn('INPUT_ORDER_MISMATCH',
                      {row.get('code') for row in tamper_report['violations']})
        tampered_projection = self._projection(
            valid_bcs, plan, handoff=tampered, base_hash=self.snapshot.base_hash)
        with self.assertRaises(layered.LayeredSchemaError):
            layered.validate_role_projection('L3', tampered_projection, view='lw/0.1')

        # A v2 handoff wearing the v1 label (or v1 wearing v2) is not coerced.
        masquerading = copy.deepcopy(handoff)
        masquerading['schema'] = handoffs.HANDOFF_SCHEMA
        masquerade_report = handoffs.accountability(masquerading)
        self.assertFalse(masquerade_report['valid'])
        self.assertIn('HANDOFF_VERSION_MISMATCH',
                      {row.get('code') for row in masquerade_report['violations']})
        with self.assertRaises(handoffs.PlanFidelityError):
            handoffs.accountability(dict(handoff, schema='lw_handoff_99'))

        # Missing reachable clause refuses to emit instead of dropping it.
        broken_bcs = copy.deepcopy(bcs)
        broken_bcs['terms'].pop('c2')
        with self.assertRaises(handoffs.PlanFidelityError) as caught:
            handoffs.build_view_handoff(plan, broken_bcs)
        self.assertEqual(caught.exception.code, 'VIEW_HANDOFF_CLAUSE_MISSING')

    def test_fake_adoption_omitted_step_ignored_exception_and_contract_upward(self):
        terms = {'c1': 'x is an exact integer', 'c2': 'result equals x'}
        bcs = self._bcs(terms=terms, requires=['c1'], ensures=['c2'])
        candidate = {
            'id': 'demo.clean', 'revision': 1,
            'candidate_class': 'formal_candidate',
            'permission': {'formal_candidate': True, 'reference_only': False,
                           'plan_reference_allowed': True, 'binding_authorized': False,
                           'executable': False, 'mutually_exclusive': True},
            'binding_authorized': False, 'executable': False,
        }
        plan = self._plan([
            {'in': ['x'], 'use': 'p1', 'out': 'cleaned', 'checks': ['c2']},
            {'in': ['cleaned'], 'do': 'return cleaned', 'out': 'result',
             'checks': ['c1', 'c2']},
        ])
        handoff = handoffs.build_view_handoff(plan, bcs)
        projection = self._projection(
            bcs, plan, handoff=handoff, candidates={'p1': candidate},
            base_hash=self.snapshot.base_hash)
        laid = layered.validate_role_projection('L3', projection, view='lw/0.1')
        self.assertEqual(laid['plan_handoff']['schema'], 'lw_handoff_01')
        valid = self._patch(
            handoff, base_hash=self.snapshot.base_hash,
            fidelity=self._fidelity(handoff))
        self.assertEqual(layered.validate_role_output(
            'L3', valid, projection=projection, view='lw/0.1'), valid)

        # Missing a step responsibility is an omitted check, not a PASS.
        partial = copy.deepcopy(valid)
        partial['plan_fidelity'] = self._fidelity(handoff, omitted=('s2',))
        with self.assertRaises(layered.LayeredSchemaError) as caught:
            layered.validate_role_output('L3', partial, projection=projection, view='lw/0.1')
        self.assertEqual(caught.exception.code, 'PLAN_ACCOUNTABILITY_MISSING')

        # Claiming adopted while never calling the primitive is only declared
        # adoption; it never becomes verified reuse or execution.
        fake = self._patch(
            handoff, replacement='    return x  # no primitive call',
            base_hash=self.snapshot.base_hash,
            fidelity=self._fidelity(handoff))
        consumption = handoffs.audit_l3_plan_fidelity(handoff, fake)
        row = next(row for row in consumption['reuse_evidence']['rows'] if row['id'] == 's1')
        self.assertEqual(row['declared_status'], 'adopted')
        self.assertTrue(row['self_reported_adopted'])
        self.assertEqual(row['reuse_status'], 'unknown')
        self.assertFalse(row['reuse_verified'])
        self.assertFalse(row['execution_verified'])
        self.assertEqual(consumption['reuse_summary']['declared_adopted'], 2)
        self.assertEqual(consumption['reuse_summary']['static_call_evidence'], 0)
        self.assertEqual(consumption['reuse_summary']['verified_reuse'], 0)
        self.assertEqual(consumption['reuse_summary']['execution_verified'], 0)
        self.assertEqual(consumption['evidence_separation']['static_calls'], [])
        self.assertTrue(consumption['evidence_separation']['declared_adoption'])
        self.assertEqual(consumption['evidence_separation']['execution_receipts'], [])
        self.assertEqual(consumption['evidence_separation']['business_assertions'], [])

        # A static call is observed, but still not execution or verified reuse.
        called = self._patch(
            handoff, replacement='    return p1(x)',
            base_hash=self.snapshot.base_hash,
            fidelity=self._fidelity(handoff))
        called_consumption = handoffs.audit_l3_plan_fidelity(
            handoff, called, verification={'status': 'PASS',
                                           'test_result': {'cases': [{'status': 'PASS'}]}})
        called_row = next(row for row in called_consumption['reuse_evidence']['rows']
                          if row['id'] == 's1')
        self.assertEqual(called_row['reuse_status'], 'static_call_evidence')
        self.assertTrue(called_row['code_call_evidence'])
        self.assertFalse(called_row['reuse_verified'])
        self.assertFalse(called_row['execution_verified'])
        self.assertTrue(called_consumption['evidence_separation']['static_calls'])
        self.assertEqual(called_consumption['evidence_separation']['execution_receipts'], [])
        self.assertIs(called_consumption['evidence_separation']['business_assertions'][0]
                      ['independent_behavior_evidence'], False)

        # Empty checks and explicit error_ignoring are rejected.
        bad_plan = copy.deepcopy(plan)
        bad_plan['steps'][1]['checks'] = []
        with self.assertRaises(ValueError):
            lw.validate_links(bad_plan, {'bcs': bcs, 'candidates': {'p1': candidate}})
        ignoring = copy.deepcopy(valid)
        ignoring['plan_fidelity']['deviations'] = [
            {'kind': 'error_ignoring', 'description': 'ignored exception edge'}]
        with self.assertRaises(layered.LayeredSchemaError) as caught:
            layered.validate_role_output('L3', ignoring, projection=projection, view='lw/0.1')
        self.assertEqual(caught.exception.code, 'ERROR_IGNORING_DEVIATION')

        # Contract changes must travel upward, never be silently accepted.
        changed = copy.deepcopy(valid)
        changed['plan_fidelity']['contract_change'] = True
        changed['plan_fidelity']['contract_change_reason'] = 'change result domain'
        with self.assertRaises(layered.LayeredSchemaError) as caught:
            layered.validate_role_output('L3', changed, projection=projection, view='lw/0.1')
        self.assertEqual(caught.exception.code, 'CONTRACT_CHANGE_REQUIRES_UPWARD')
        self.assertTrue(handoffs.validate_plan_fidelity(
            changed['plan_fidelity'], handoff=handoff, enforce=False)['requires_upward'])

    def test_bounds_stale_base_and_sanitized_counterexample_feedback(self):
        terms = {'c1': 'result equals x', 'c2': 'input is not modified'}
        bcs = self._bcs(terms=terms, requires=[], ensures=['c1', 'c2'])
        plan = self._plan([
            {'in': ['x'], 'do': 'return x', 'out': 'result', 'checks': ['c1', 'c2']},
        ])
        handoff = handoffs.build_view_handoff(plan, bcs)
        projection = self._projection(
            bcs, plan, handoff=handoff, region={'start_line': 2, 'end_line': 2},
            base_hash=self.snapshot.base_hash)

        # Out-of-bounds edit is rejected before the runner.
        out_of_bounds = self._patch(
            handoff, base_hash=self.snapshot.base_hash,
            fidelity=self._fidelity(handoff), start_line=3, end_line=3)
        with self.assertRaises(ValueError):
            layered.validate_role_output(
                'L3', out_of_bounds, projection=projection, view='lw/0.1')

        # Stale base is rejected at schema and by the atomic verifier.
        stale = self._patch(
            handoff, base_hash='0' * 64, original='    return x',
            replacement='    return x + 1', fidelity=self._fidelity(handoff))
        with self.assertRaises(ValueError):
            layered.validate_role_output('L3', stale, projection=projection, view='lw/0.1')
        good = self._patch(
            handoff, base_hash=self.snapshot.base_hash,
            original='    return x', replacement='    return x + 1',
            fidelity=self._fidelity(handoff))
        verifier = layered.L3PatchVerifier(self.snapshot)
        mismatch = verifier.verify(
            good, projection=None, base_hash='0' * 64, test_runner=None, view='lw/0.1')
        self.assertEqual(mismatch['error_code'], 'BASE_HASH_MISMATCH')
        self.assertFalse(mismatch['accepted'])

        # Counterexample feedback in lw/0.1 discloses only sanitized categories.
        def failing(root, context):
            return {'status': 'FAIL',
                    'cases': [{'name': 'secret_hidden_case_payload',
                               'status': 'FAIL', 'reason': 'expected_secret_value'}]}
        runner = layered.FixtureTestRunner({'boom': failing})
        result = verifier.verify(
            good, projection=projection, test_runner=runner, view='lw/0.1')
        self.assertEqual(result['error_code'], 'TEST_FAILED')
        self.assertIn('ASSERTION_FAILED', result['counterexample_categories'])
        self.assertNotIn('secret_hidden_case_payload', canonical(result))
        self.assertNotIn('expected_secret_value', canonical(result))
        self.assertNotIn('secret_hidden_case_payload', canonical(result['feedback']))

    def test_s1_to_s6_real_handoff_reverification(self):
        states = {
            'states': {'checked': {'id': 'checked'}, 'wrapping': {'id': 'wrapping'},
                       'saturating': {'id': 'saturating'}},
            'variants': {'checked': {'id': 'checked'}, 'wrapping': {'id': 'wrapping'},
                         'saturating': {'id': 'saturating'}},
        }
        cases = []
        cases.append(('S1', self._bcs(
            terms={'c1': 'take consumes x by value', 'c2': 'inspect uses y',
                   'c3': 'bounded result'},
            requires=['c1'], ensures=['c2', 'c3']), self._plan([
                {'in': ['x'], 'do': 'take x by value', 'out': 'y',
                 'rules': ['c1'], 'checks': ['c1', 'c3']},
                {'in': ['y'], 'do': 'inspect moved value', 'out': 'z',
                 'checks': ['c2', 'c3']},
            ])))
        cases.append(('S2', self._bcs(
            terms={'c1': 'view borrows buf', 'c2': 'read while buf valid',
                   'c3': 'release after read', 'c4': 'return result'},
            requires=['c1'], ensures=['c2', 'c3', 'c4'],
            inputs={'buf': 'int'}), self._plan([
                {'in': ['buf'], 'do': 'view buf', 'out': 'v', 'checks': ['c1', 'c4']},
                {'in': ['v'], 'do': 'read view', 'out': 'r', 'checks': ['c2', 'c4']},
                {'in': ['buf', 'r'], 'do': 'release buf then finish', 'out': 'z',
                 'after': ['r'], 'checks': ['c3', 'c4']},
            ])))
        cases.append(('S3', self._bcs(
            terms={'c1': 'predicate decides branch', 'c2': 'only selected write',
                   'c3': 'fallback keeps existing value', 'c4': 'merge selected value',
                   'ce': 'controlled write effect'},
            requires=['c1'], ensures=['c2', 'c3', 'c4'], effects=['ce'],
            inputs={'pred': 'bool', 'x': 'int'}), self._plan([
                {'in': ['pred'], 'do': 'evaluate predicate', 'out': 'take',
                 'checks': ['c1', 'c3']},
                {'in': ['x'], 'when': 'take', 'otherwise': 'x',
                 'do': 'controlled effectful write', 'out': 'y',
                 'rules': ['c2'], 'effects': ['ce'], 'checks': ['c2', 'c3']},
                {'in': ['y', 'x'], 'do': 'merge selected value', 'out': 'z',
                 'checks': ['c4']},
            ])))
        cases.append(('S4', self._bcs(
            terms={'a': 'open attempt', 'w': 'write after open', 'p': 'publish after write',
                   'r': 'release once on exit', 'e': 'preserve first error and writes',
                   'v': 'return commit result or original error'},
            requires=[], ensures=['e', 'v'], effects=['a', 'w', 'p', 'r'],
            inputs={'req': 'int'}, result='int'), self._plan([
                {'in': ['req'], 'do': 'open request', 'out': 's',
                 'effects': ['a'], 'checks': ['a', 'e']},
                {'in': ['s'], 'do': 'ready check', 'out': 'b', 'checks': ['e']},
                {'in': ['s'], 'do': 'seed fallback', 'out': 'base', 'checks': ['e']},
                {'in': ['s'], 'when': 'b', 'otherwise': 'base',
                 'do': 'write result', 'out': 'x', 'rules': ['w'],
                 'effects': ['w'], 'checks': ['w', 'e']},
                {'in': ['x'], 'do': 'check write outcome', 'out': 'c', 'checks': ['e']},
                {'in': ['s', 'x'], 'when': 'c', 'otherwise': 'x',
                 'do': 'publish result', 'out': 'y', 'rules': ['p'],
                 'effects': ['p'], 'checks': ['p', 'e']},
                {'in': ['s', 'y'], 'after': ['y'], 'do': 'finish and release',
                 'out': 'z', 'rules': ['r'], 'effects': ['r'],
                 'checks': ['r', 'e', 'v']},
            ])))
        cases.append(('S5', self._bcs(
            terms={'a': 'open acquires resource', 'b': 'use while held',
                   'c': 'finish releases exactly once', 'd': 'open failure has no release'},
            requires=['d'], ensures=['c'], effects=['a', 'b'],
            result='int'), self._plan([
                {'in': ['x'], 'do': 'open resource', 'out': 's',
                 'effects': ['a'], 'checks': ['a', 'c']},
                {'in': ['s'], 'do': 'use resource', 'out': 'r',
                 'effects': ['b'], 'checks': ['b', 'c']},
                {'in': ['s', 'r'], 'after': ['r'], 'do': 'finish and release',
                 'out': 'z', 'checks': ['c']},
            ])))
        for mode in ('checked', 'wrapping', 'saturating'):
            cases.append(('S6:' + mode, self._bcs(
                terms={'c1': 'add combines operands', 'c2': 'classify observes outcome'},
                requires=['c1'], ensures=['c2'], inputs={'a': 'int', 'b': 'int'},
                result='int'), self._plan([
                    {'in': ['a', 'b'], 'do': 'add operands', 'out': 'sum',
                     'state': mode, 'variant': mode, 'checks': ['c1', 'c2']},
                    {'in': ['sum'], 'do': 'classify numeric outcome', 'out': 'z',
                     'checks': ['c2']},
                ])))
        digests = {}
        for name, bcs, plan in cases:
            with self.subTest(case=name):
                handoff = handoffs.build_view_handoff(plan, bcs)
                self.assertEqual(set(handoff), {
                    'schema', 'steps', 'terms', 'return', 'require_fidelity'})
                self.assertEqual(handoff['schema'], 'lw_handoff_01')
                self.assertEqual(handoff['steps'], plan['steps'])
                self.assertEqual(handoff['return'], plan['return'])
                self.assertIs(handoff['require_fidelity'], True)
                report = handoffs.accountability(handoff, plan=plan, bcs=bcs)
                self.assertTrue(report['valid'], report['violations'])
                self.assertTrue(report['input_order']['preserved'])
                self.assertTrue(report['clause_closure']['complete'])
                projection = self._projection(
                    bcs, plan, handoff=handoff, base_hash=self.snapshot.base_hash)
                layered.validate_role_projection('L3', projection, view='lw/0.1')
                patch = self._patch(
                    handoff, base_hash=self.snapshot.base_hash,
                    fidelity=self._fidelity(handoff))
                self.assertEqual(layered.validate_role_output(
                    'L3', patch, projection=projection, view='lw/0.1'), patch)
                digests[name] = digest(handoff)
                if name == 'S6:checked':
                    self.assertEqual(handoff['steps'][0]['state'], 'checked')
                    self.assertEqual(handoff['steps'][0]['variant'], 'checked')
                # Omitted responsibility is rejected for every S case.
                omitted = self._patch(
                    handoff, base_hash=self.snapshot.base_hash,
                    fidelity=self._fidelity(handoff, omitted=('s1',)))
                with self.assertRaises(layered.LayeredSchemaError):
                    layered.validate_role_output(
                        'L3', omitted, projection=projection, view='lw/0.1')
        self.assertEqual(len({digests['S6:' + mode] for mode in
                              ('checked', 'wrapping', 'saturating')}), 3)
        # Reordering a real S4 input list is caught against the original Plan.
        s4_plan = next(plan for name, _, plan in cases if name == 'S4')
        s4_bcs = next(bcs for name, bcs, _ in cases if name == 'S4')
        s4_handoff = handoffs.build_view_handoff(s4_plan, s4_bcs)
        reordered = copy.deepcopy(s4_handoff)
        reordered['steps'][6]['in'] = ['y', 's']
        report = handoffs.accountability(reordered, plan=s4_plan, bcs=s4_bcs)
        self.assertFalse(report['valid'])
        self.assertIn('INPUT_ORDER_MISMATCH',
                      {row.get('code') for row in report['violations']})

    def test_runtime_builds_view_handoff_and_records_step_indexed_consumption(self):
        terms = {'c1': 'x is an exact integer', 'c2': 'result equals x'}
        bcs = self._bcs(terms=terms, requires=['c1'], ensures=['c2'])
        plan = self._plan([
            {'in': ['x'], 'do': 'return x', 'out': 'result', 'checks': ['c2']},
        ])
        l2_projection = {
            'node_id': 'node-1', 'bcs': bcs,
            'symbol_scope': layered.external_symbol_scope([], evidence='task_signature'),
            'candidates': {},
        }
        producer = ScriptedDemoModel([plan, self._patch(
            handoffs.build_view_handoff(plan, bcs),
            base_hash=self.snapshot.base_hash,
            fidelity=self._fidelity(handoffs.build_view_handoff(plan, bcs)))])
        runtime = layered.LayeredRuntime(producer, store=self.store, view='lw/0.1')
        l2_message = runtime.invoke(
            'L2', l2_projection, trajectory_id='lw-handoff', invocation_id='lw-l2')
        l3_local = dict(
            l2_projection, path='src/demo.py', plan=plan,
            region={'start_line': 1, 'end_line': 20},
            base_hash=self.snapshot.base_hash)
        l3_projection = runtime.handoff(
            l2_message, 'L3', local_projection=l3_local, trajectory_id='lw-handoff')
        handoff = l3_projection['plan_handoff']
        self.assertEqual(handoff['schema'], 'lw_handoff_01')
        self.assertEqual(handoff['steps'], plan['steps'])
        self.assertIs(handoff['require_fidelity'], True)
        self.assertTrue(handoffs.accountability(
            handoff, plan=plan, bcs=bcs)['valid'])
        l3_message = runtime.invoke(
            'L3', l3_projection, trajectory_id='lw-handoff', invocation_id='lw-l3')
        consumption = runtime.record_l3_plan_consumption(
            l3_message, handoff=handoff, trajectory_id='lw-handoff',
            invocation_id='lw-l3')
        self.assertEqual(consumption['handoff_schema'], 'lw_handoff_01')
        self.assertEqual(consumption['version'], 'lw-handoff-0.1')
        self.assertTrue(consumption['plan_consumption_verified'])
        self.assertEqual([row['id'] for row in consumption['adopted']], ['s1'])
        self.assertEqual(consumption['accountability']['index']['s1']['id'], 's1')
        status = runtime.plan_handoff_status(handoff, trajectory_id='lw-handoff')
        self.assertTrue(status['l3_arrived'])
        self.assertTrue(status['interface_verified'])
        self.assertIs(status['training_eligible'], False)

    def test_core_v1_projection_validates_under_closed_schema_and_legacy_has_no_drift(self):
        projector = PrimitiveCandidateProjector(ablation._retrieval_executor(), top_k=5)
        core = projector.project(task_node='root', policy='core_v1',
                                 task={'description': 'sum integer list'},
                                 language='python-3.12')
        legacy = projector.project(task_node='root', task={'description': 'sum integer list'},
                                   symbols=[])
        limits = layered.resolve_limits()
        document = layered._primitive_projection_schema(limits)
        self.assertEqual(list(Draft202012Validator(document).iter_errors(core)), [])
        self.assertEqual(list(Draft202012Validator(document).iter_errors(legacy)), [])
        self.assertEqual(core['evidence']['query']['policy'], 'core_v1')
        self.assertIn('raw_count', core['evidence']['ranking'])
        self.assertIn('filtered_reasons', core['evidence']['ranking'])
        self.assertIn('reference_count', core['evidence']['injection'])
        self.assertIn('plan_ref_count', core['evidence']['injection'])
        self.assertNotIn('policy', legacy['evidence']['query'])
        self.assertNotIn('raw_count', legacy['evidence']['ranking'])
        for row in legacy['formal_candidates'] + legacy['reference_candidates']:
            self.assertNotIn('cache_identity', row)
        for row in core['formal_candidates'] + core['reference_candidates']:
            self.assertRegex(row['cache_identity'], r'^[0-9a-f]{64}$')
            self.assertIs(row['binding_authorized'], False)
            self.assertIs(row['executable'], False)


if __name__ == '__main__':
    unittest.main()
