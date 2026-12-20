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
from data_factory import layered_harness as layered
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

    # -- roles and templates ---------------------------------------------

    def test_roles_and_injectable_templates_are_four_distinct_placeholders(self):
        self.assertEqual(layered.ROLE_IDS, ('L0', 'L1', 'L2', 'L3'))
        self.assertEqual([layered.role_definition(role)['layer_index'] for role in layered.ROLE_IDS], [0, 1, 2, 3])
        self.assertEqual(layered.role_definition('L0')['allowed_tools'], layered.L0_TOOL_NAMES)
        for role in ('L1', 'L2', 'L3'):
            self.assertEqual(layered.role_definition(role)['allowed_tools'], ())
            self.assertFalse(layered.role_definition(role)['can_execute'])
        templates = {role: layered.load_role_template(role) for role in layered.ROLE_IDS}
        self.assertEqual(len(set(templates.values())), 4)
        for role, text in templates.items():
            self.assertIn('占位模板', text)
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


if __name__ == '__main__':
    unittest.main()
