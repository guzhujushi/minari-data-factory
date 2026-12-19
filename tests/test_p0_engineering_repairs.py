"""P0 regression cases, written only. No tests were run for this change."""
import copy
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from behavior_proto.shape import ShapeError, expression
from data_factory.common.client import Client, ClientError
from data_factory.common.schema import ROOT, canonical, parse, validate, SchemaError
from data_factory.common.storage import Store
from data_factory.protocol_assembly import AssemblyPolicy
from data_factory.protocol_coldstart import candidates, main
from data_factory.runner_v012 import SearchRunner, ScriptedPolicy, audit_checkpoint
from tests import test_protocol_direction_v012 as protocol_fixtures
from tests.test_workspace_v012 import MockExecutor, task


class IdentityCases(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)

    def runner(self, run_id, policy=None, **config):
        return SearchRunner(self.store, task(), 'base', policy or ScriptedPolicy([
            dict(action='BIND', params={'primitive': 'str.strip'})]), executor=MockExecutor(),
            config=dict(beam_width=1, candidates_per_state=1, rollout_depth=2,
                        max_total_calls=2, **config), run_id=run_id)

    def test_identical_policy_in_distinct_runs_keeps_distinct_records(self):
        first, second = self.runner('arm-a:model-a'), self.runner('arm-b:model-a')
        first.run()
        second.run()
        a = {r['id'] for r in first.data['records']}
        b = {r['id'] for r in second.data['records']}
        self.assertFalse(a & b)
        self.assertEqual(len(self.store.records('workspace_events')), len(a | b))
        resumed = self.runner('arm-a:model-a')
        with patch.object(resumed.policy, 'propose', side_effect=AssertionError('no resample')):
            self.assertTrue(resumed.run()['replay'])
        audit_checkpoint(self.store, resumed.data)

    def test_immutable_conflicts_still_rejected_and_original_retained(self):
        self.assertEqual(self.store.append('raw', 'same', {'v': 1}), 'saved')
        self.assertEqual(self.store.append('raw', 'same', {'v': 1}), 'duplicate')
        with self.assertRaisesRegex(ValueError, 'conflicting immutable record ID'):
            self.store.append('raw', 'same', {'v': 2})
        self.assertEqual(self.store.get('raw', 'same'), {'v': 1})

    def test_schema_failure_reaches_the_next_teacher_decision(self):
        views = []
        class Policy:
            mode, name, fingerprint = 'mock', 'repair-test', 'repair-v1'
            def propose(inner, visible, **kwargs):
                views.append(copy.deepcopy(visible))
                if kwargs['call_index'] == 0:
                    return dict(data={'action': 'INVALID'})
                return ScriptedPolicy([dict(action='BIND', params={'primitive': 'str.strip'})]).propose(
                    visible, **dict(kwargs, call_index=0))
        runner = self.runner('repair', Policy())
        runner.run()
        self.assertEqual(len(views), 2)
        failed = views[1]['context_slice']['last_failed_candidate']
        self.assertEqual(failed['action'], {'action': 'INVALID'})
        self.assertEqual(failed['feedback']['category'], 'PROTOCOL_ERROR')
        self.assertIn('details', failed['feedback'])

    def test_event_append_before_checkpoint_is_recovered_without_reproposal(self):
        runner = self.runner('crash')
        original = runner._save
        def crash_after_append():
            if self.store.records('workspace_events'):
                raise OSError('simulated crash after event append')
            return original()
        with patch.object(runner, '_save', side_effect=crash_after_append):
            with self.assertRaises(OSError):
                runner.run()
        recovered = self.runner('crash')
        recovered.run()
        self.assertEqual(len({r['id'] for r in recovered.data['records']}), len(recovered.data['records']))
        self.assertEqual(recovered.data['actions'], len([r for r in recovered.data['records'] if 'gate' in r]))
        audit_checkpoint(self.store, recovered.data)
        self.assertAlmostEqual(recovered.data['actual_seconds'],
            sum(r['features']['cost']['seconds'] for r in recovered.data['records'] if 'gate' in r))
        self.assertEqual(recovered.data['known_tokens'],
            sum(r['features']['cost']['tokens'] or 0 for r in recovered.data['records'] if 'gate' in r))


class DiagnosticCases(unittest.TestCase):
    def test_shape_preserves_operator_arity_actual_and_expected(self):
        with self.assertRaises(ShapeError) as caught:
            expression({'expr': 'add', 'args': [{'const': 1}]})
        self.assertEqual(caught.exception.details['operator'], 'add')
        self.assertEqual(caught.exception.details['actual'], 1)
        self.assertEqual(caught.exception.details['expected'], 2)

    def test_schema_preserves_field_and_constraint(self):
        with self.assertRaises(SchemaError) as caught:
            validate('workspace_action_v012', {'action': 'INVALID'})
        self.assertIn('field', caught.exception.details)
        self.assertIn('constraint', caught.exception.details)

    def test_client_retains_truncated_public_output_and_explicit_reasoning(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            config = dict(network_enabled=True, fixture_transport=True, max_retries=0,
                max_total_calls=1, max_paid_budget=0, versions={}, routing={'route': 'a'},
                providers={'a': dict(base_url='https://fixture.invalid/v1', model='fixture', response_mode='json')})
            response = dict(model='fixture', choices=[dict(finish_reason='length', message={
                'content': '{"version":', 'reasoning_content': 'PRIVATE_SENTINEL'})])
            client = Client(config, store, transport=httpx.MockTransport(lambda request: httpx.Response(200, json=response)))
            with self.assertRaises(ClientError) as caught:
                client.request('route', 'protocol_action_v012', {}, sample_id='truncated')
            public = store.get('raw', caught.exception.feedback['public_response_id'])
            self.assertEqual(public['content'], '{"version":')
            self.assertEqual(public['reasoning'], 'PRIVATE_SENTINEL')
            self.assertEqual(caught.exception.feedback['category'], 'PROTOCOL_ERROR')


class ProtocolRepairCases(unittest.TestCase):
    setUp = protocol_fixtures.ProtocolCases.setUp
    proposal = protocol_fixtures.ProtocolCases.proposal
    visible = protocol_fixtures.ProtocolCases.visible

    def test_assembly_repeat_reuses_first_validator_evidence(self):
        proposal = self.proposal()
        class Producer:
            mode, fingerprint = 'mock', 'one'
            def propose(inner, *args, **kwargs):
                return dict(data=proposal, transport='mock')
        producer = Producer()
        policy = AssemblyPolicy(self.store, producer, self.job['trusted_contracts'], exact_fixture_domain=True)
        first = policy.propose(self.visible(), sample_id='repeat', candidate_index=0, call_index=0)
        with patch.object(producer, 'propose', side_effect=AssertionError('must reuse evidence')):
            second = policy.propose(self.visible(), sample_id='repeat', candidate_index=0, call_index=0)
        self.assertEqual(first['data'], second['data'])
        self.assertTrue(second['replay'])

    @unittest.skipUnless(sys.implementation.name == 'cpython' and sys.version_info[:2] == (3, 12), 'validator profile')
    def test_structural_repair_has_expected_defect_and_preserves_acceptance_gate(self):
        rows = list(candidates(self.catalog, self.store, ['error_repair']))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['status'], 'GENERATED')
        self.assertEqual(row['payload']['before_validation']['gates']['enter_behavior'], 'FAIL')
        self.assertEqual(row['payload']['after_validation']['gates']['enter_behavior'], 'PASS')
        self.assertNotEqual(row['payload']['after_validation']['gates']['final_acceptance'], 'PASS')
        self.assertEqual(row['semantic'], 'NOT_RUN')
        self.assertFalse(row['training_eligible'])
        self.assertEqual(row['review'], 'pending')

    def test_failed_repair_is_isolated_from_later_case(self):
        manifest = {'repairs': [{'interface': 'bad'}, {'interface': 'good'}]}
        def generate(*args, repair_manifest=None, **kwargs):
            if repair_manifest['repairs'][0]['interface'] == 'bad':
                raise ValueError('specific fixture defect')
            yield dict(kind='error_repair', payload={}, training_eligible=False)
        with patch('data_factory.protocol_coldstart._candidates', side_effect=generate):
            rows = list(candidates(self.catalog, self.store, ['error_repair'], repair_manifest=manifest))
        self.assertEqual([r['status'] for r in rows], ['FAILED', 'GENERATED'])
        self.assertEqual(rows[0]['failure']['reason'], 'specific fixture defect')

    def test_generation_resume_preserves_rows_and_reports_actual_counts(self):
        config = parse((ROOT / 'configs/protocol_direction_v012.json').read_text())
        config['coldstart_generation_enabled'] = True
        config_path = Path(self.temp.name) / 'config.json'
        config_path.write_text(canonical(config))
        output_path = Path(self.temp.name) / 'rows.jsonl'
        args = ['--generate', '--config', str(config_path), '--root', self.temp.name,
                '--output', str(output_path), '--kinds', 'primitive_composition']
        def generate(*args, completed=(), **kwargs):
            if 'one' not in completed:
                yield dict(kind='primitive_composition', unit='one', status='FAILED', failure={'reason': 'fixture'})
        with patch('data_factory.protocol_coldstart.candidates', side_effect=generate):
            with redirect_stdout(io.StringIO()):
                main(args)
            original = output_path.read_bytes()
            with redirect_stdout(io.StringIO()) as captured:
                main(args + ['--resume'])
        self.assertEqual(output_path.read_bytes(), original)
        self.assertEqual(parse(captured.getvalue())['failed_rows'], 1)
        self.assertEqual(parse(captured.getvalue())['generated_rows'], 0)
