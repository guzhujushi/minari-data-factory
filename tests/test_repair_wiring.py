"""Offline acceptance for the DeepSeek repair wiring.

No real provider, paid API, network transport or candidate execution is used.
Every HTTP response below comes from httpx.MockTransport. The repair path is
exercised with real-mode fixture items so the paid-mode guard is not weakened;
the transport recorded in TRACE is http_fixture, never http.
"""
import copy
import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from data_factory import layered_harness as layered
from data_factory.common.client import Client, ClientError
from data_factory.common.feedback import ProposalError
from data_factory.common.schema import ROOT, SchemaError, canonical, digest, parse, validate
from data_factory.common.storage import Store
from data_factory.repair_queue import RepairQueue
from data_factory.repair_teacher import (
    DeepSeekFlashRepair,
    PaidRepairBlocked,
    ledger_summary,
    mechanical_adapt_json,
)
from data_factory.repair_wiring import RepairBridge
from data_factory.teacher_harness import TeacherHarness
from data_factory.trace_capture import verify_trace_completeness
from tests import test_protocol_direction_v012 as protocol_fixtures


class _ProviderEnv:
    """Install only placeholder provider env names; never a real credential."""

    def __init__(self, config):
        self.values = {
            config['provider']['model_env']: 'fixture-repair-model',
            config['provider']['base_url_env']: 'https://fixture.invalid/v1',
            config['provider']['api_key_env']: 'fixture-placeholder-not-a-real-key',
        }

    def __enter__(self):
        self.patch = patch.dict(os.environ, self.values, clear=True)
        self.patch.start()
        return self

    def __exit__(self, *args):
        self.patch.stop()


def repair_config(**changes):
    config = parse((ROOT / 'configs/repair_teacher_v013.json').read_text())
    config.update(enabled=True, network_enabled=True, paid_provider_enabled=True,
                  max_repair_calls=1, max_paid_budget=1, reservation_per_call=1,
                  currency='CNY', global_max_total_calls=10, global_max_paid_budget=1)
    config.update(changes)
    return config


def l2_projection():
    return dict(node_id='node-1', task='Return the provided value',
                bcs=dict(function='demo', symbols=['fn:demo/sym:value']),
                primitives=['str.strip'])


def l2_bir(target='node-1', body=None):
    return dict(kind='bir_body', candidate_id='cand-1', target=target, function='demo',
                body=copy.deepcopy(body if body is not None else [
                    dict(op='return', value=dict(ref='fn:demo/sym:value'))]))


class RepairSwitchAndConfigCases(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)

    def test_default_remains_disabled_and_status_is_truthful(self):
        with patch.dict(os.environ, {}, clear=True), patch('data_factory.repair_teacher.Client') as client:
            adapter = DeepSeekFlashRepair(self.store)
            status = adapter.status()
            self.assertEqual(status['status'], 'BLOCKED')
            self.assertFalse(status['enabled'])
            self.assertFalse(status['network_enabled'])
            self.assertFalse(status['paid_provider_enabled'])
            self.assertFalse(status['one_click'])
            self.assertFalse(status['automatic_fallback'])
            self.assertIn('enabled is disabled', status['reasons'])
            client.assert_not_called()

    def test_one_click_config_profile_is_ready_with_budget_reservation(self):
        config = parse((ROOT / 'configs/repair_teacher_oneclick_v013.json').read_text())
        validate('repair_teacher_v013', config)
        with _ProviderEnv(config), patch('data_factory.repair_teacher.Client') as client:
            adapter = DeepSeekFlashRepair(self.store, config)
            status = adapter.status()
            self.assertEqual(status['status'], 'READY')
            self.assertTrue(status['one_click'])
            self.assertEqual(status['activation'], 'config_one_click')
            self.assertTrue(status['enabled'] and status['network_enabled'] and status['paid_provider_enabled'])
            self.assertEqual(status['currency'], 'CNY')
            self.assertEqual(status['max_paid_budget'], 20)
            self.assertGreaterEqual(status['max_repair_calls'], 1)
            self.assertFalse(status['training_eligible'])
            client.assert_not_called()

    def test_env_one_click_flips_all_three_gates_only_when_explicitly_set(self):
        config = repair_config(enabled=False, network_enabled=False, paid_provider_enabled=False,
                               one_click_enabled=False)
        with _ProviderEnv(config), patch.dict(os.environ, {'DF_REPAIR_ENABLED': '1'}), \
                patch('data_factory.repair_teacher.Client') as client:
            adapter = DeepSeekFlashRepair(self.store, config)
            status = adapter.status()
            self.assertEqual(status['status'], 'READY')
            self.assertTrue(status['one_click'])
            self.assertEqual(status['activation'], 'env_one_click:DF_REPAIR_ENABLED')
            client.assert_not_called()
        with _ProviderEnv(config), patch.dict(os.environ, {}, clear=False):
            os.environ.pop('DF_REPAIR_ENABLED', None)
            adapter = DeepSeekFlashRepair(self.store, config)
            self.assertEqual(adapter.status()['status'], 'BLOCKED')

    def test_env_config_selector_loads_one_click_profile_without_constructor_config(self):
        profile = ROOT / 'configs/repair_teacher_oneclick_v013.json'
        base = parse(profile.read_text())
        env = {base['provider']['model_env']: 'fixture-repair-model',
               base['provider']['base_url_env']: 'https://fixture.invalid/v1',
               base['provider']['api_key_env']: 'fixture-placeholder-not-a-real-key',
               'DF_REPAIR_CONFIG': str(profile)}
        with patch.dict(os.environ, env, clear=True), patch('data_factory.repair_teacher.Client') as client:
            adapter = DeepSeekFlashRepair(self.store)
            status = adapter.status()
            self.assertEqual(status['status'], 'READY')
            self.assertTrue(status['one_click'])
            self.assertEqual(status['activation'], 'config_one_click')
            client.assert_not_called()

    def test_disabled_switch_makes_zero_provider_calls(self):
        item_queue = RepairQueue(self.store)
        context = self.store.artifact({'visible': 'fixture'})
        state = self.store.artifact({'root': 'r', 'nodes': {}, 'history': []})
        item = item_queue.enqueue(run_id='run', task_id='task', target='r', failure_id='bad',
                                  failure={'category': 'PROTOCOL_ERROR', 'reason': 'bad schema'},
                                  before_ref=state, after_ref=state, context_ref=context,
                                  mode='real')
        with patch.dict(os.environ, {}, clear=True), patch('data_factory.repair_teacher.Client') as client:
            adapter = DeepSeekFlashRepair(self.store)
            bridge = RepairBridge(self.store, adapter)
            outcome = bridge.maybe_repair(item, operation_id='disabled-op',
                                          response_schema={'type': 'object'}, validate=lambda _: True)
            self.assertEqual(outcome['status'], 'DISABLED')
            self.assertFalse(outcome['verified'])
            self.assertFalse(outcome['training_eligible'])
            client.assert_not_called()
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ledger').fetchone()[0], 0)
        self.assertFalse(any(row.get('kind') == 'paid-repair-reservation' for row in self.store.records('raw')))

    def test_mechanical_adapter_repairs_format_only_not_semantics(self):
        fenced = '\ufeff  ```json\n{"kind":"workspace_action","action":{"bad":"semantic"},}\n```  '
        adapted = mechanical_adapt_json(fenced)
        self.assertEqual(adapted['value'], {'kind': 'workspace_action', 'action': {'bad': 'semantic'}})
        self.assertIs(adapted['report']['semantic_repairs'], False)
        self.assertIn('remove_trailing_commas', adapted['report']['applied'])
        self.assertIn('strip_markdown_fence', adapted['report']['applied'])
        # A semantic error is preserved and rejected by the original schema.
        from data_factory.teacher_schema import exploration_schema, validate_exploration
        with self.assertRaises(SchemaError):
            validate_exploration(adapted['value'], exploration_schema([], allow_suggestions=False))


class TeacherRepairWiringCases(unittest.TestCase):
    setUp = protocol_fixtures.ProtocolCases.setUp
    visible = protocol_fixtures.ProtocolCases.visible

    def final(self):
        visible = self.visible()
        return dict(kind='workspace_action', action=dict(version='workspace-0.1.2', action='DEFER',
            target=self.target, base_revision=visible['base_revision'], obligations=['root'],
            params={}, rationale='offline repaired final action'))

    def producer(self, output, mode='real'):
        class Producer:
            name = 'teacher-offline-failure-fixture'
            fingerprint = digest(output)
            def propose(inner, visible, **kwargs):
                return dict(data=copy.deepcopy(output), transport='mock', usage={'total_tokens': 0})
        Producer.mode = mode
        return Producer()

    def test_schema_failure_enqueues_and_repaired_output_revalidates_then_finalizes(self):
        invalid = {'kind': 'workspace_action', 'action': {'bad': 'shape'}}
        final = self.final()
        calls = []
        def respond(request):
            calls.append(parse(request.content.decode()))
            content = canonical(final)
            # Exercise deterministic mechanism only: fenced JSON transport.
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 5},
                'choices': [{'finish_reason': 'stop', 'message': {'content': '```json\n' + content + '\n```'}}]})
        config = repair_config()
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            harness = TeacherHarness(self.store, self.producer(invalid), self.job['trusted_contracts'],
                                     run_id='teacher-repair-run', repair_adapter=adapter)
            result = harness.propose(self.visible(), sample_id='teacher-repair-pass', candidate_index=0, call_index=0)
        self.assertEqual(result['transport'], 'repair')
        self.assertEqual(result['data']['action'], 'DEFER')
        self.assertTrue(result['repair']['verified'])
        self.assertIs(result['training_eligible'], False)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['messages'][0]['role'], 'system')
        raw = self.store.records('raw')
        self.assertTrue(any(row.get('kind') == 'repair-attempt' for row in raw))
        results = [row for row in raw if row.get('kind') == 'repair-result']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['status'], 'VERIFIED')
        self.assertTrue(results[0]['verified'])
        self.assertIs(results[0]['training_eligible'], False)
        items = RepairQueue(self.store).pending()
        self.assertEqual(len(items), 1)
        events = RepairQueue(self.store).events(items[0]['item_id'])
        self.assertIn('REPAIR_ATTEMPT', [event['event_type'] for event in events])
        self.assertIn('REPAIR_RESULT', [event['event_type'] for event in events])
        self.assertEqual(ledger_summary(self.store)['repair']['calls'], 1)
        self.assertNotIn('original', ledger_summary(self.store))
        self.assertTrue(all(row.get('training_eligible') is False for row in raw))
        self.assertEqual(adapter.status()['network_calls'], 1)
        trace = verify_trace_completeness(self.store, run_id='teacher-repair-run')
        self.assertEqual(trace['counts']['repair-attempt'], 1)
        self.assertEqual(trace['counts']['repair-result'], 1)
        self.assertIs(trace['training_eligible'], False)

    def test_stale_implement_repair_finalizes_without_protocol_pass_record_conflict(self):
        visible = self.visible()
        stale = dict(kind='workspace_action', action=dict(
            version='workspace-0.1.2', action='IMPLEMENT', target=self.target,
            base_revision=visible['base_revision'] + '-stale', obligations=['root'],
            params={'plan': {'kind': 'primitives',
                             'steps': [{'id': 'step-1', 'primitive': 'str.strip', 'args': []}],
                             'output': {'const': 'value'}}},
            rationale='stale implementation plan'))
        final = self.final()
        calls = []
        def respond(request):
            calls.append(parse(request.content.decode()))
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 5},
                'choices': [{'finish_reason': 'stop', 'message': {'content': canonical(final)}}]})
        config = repair_config()
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            harness = TeacherHarness(self.store, self.producer(stale), self.job['trusted_contracts'],
                                     run_id='teacher-stale-repair', repair_adapter=adapter)
            result = harness.propose(self.visible(), sample_id='teacher-stale-repair-pass',
                                     candidate_index=0, call_index=0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['transport'], 'repair')
        self.assertEqual(result['data']['action'], 'DEFER')
        self.assertTrue(result['repair']['verified'])
        self.assertIs(result['training_eligible'], False)
        raw = self.store.records('raw')
        passes = [row for row in raw if row.get('kind') == 'teacher-protocol-pass']
        self.assertEqual(sorted(row['mode'] for row in passes), ['real', 'repair'])
        with self.store.connect() as db:
            rows = db.execute("SELECT id, payload FROM records WHERE channel='raw' ORDER BY id").fetchall()
        pass_ids = [record_id for record_id, payload in rows
                    if parse(payload).get('kind') == 'teacher-protocol-pass']
        self.assertEqual(len(pass_ids), 2)
        self.assertEqual(len(set(pass_ids)), 2)
        errors = [row for row in raw if row.get('kind') == 'teacher-model-error']
        self.assertTrue(errors)
        self.assertTrue(errors[-1]['recovered'])
        self.assertEqual(errors[-1]['repair']['status'], 'VERIFIED')
        results = [row for row in raw if row.get('kind') == 'repair-result']
        self.assertEqual(results[-1]['status'], 'VERIFIED')
        self.assertTrue(results[-1]['verified'])

    def test_repair_that_fails_original_schema_is_rejected_not_silently_accepted(self):
        invalid = {'kind': 'workspace_action', 'action': {'bad': 'shape'}}
        wrong = dict(kind='workspace_action', action=dict(version='workspace-0.1.2', action='DEFER',
            target='wrong-target', base_revision='wrong-revision', obligations=['root'], params={}, rationale='bad'))
        calls = []
        def respond(request):
            calls.append(request)
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 5},
                'choices': [{'finish_reason': 'stop', 'message': {'content': canonical(wrong)}}]})
        config = repair_config()
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            harness = TeacherHarness(self.store, self.producer(invalid), self.job['trusted_contracts'],
                                     limits={'max_model_calls': 1}, run_id='teacher-repair-fail',
                                     repair_adapter=adapter)
            with self.assertRaises(ProposalError):
                harness.propose(self.visible(), sample_id='teacher-repair-reject', candidate_index=0, call_index=0)
        self.assertEqual(len(calls), 1)
        raw = self.store.records('raw')
        results = [row for row in raw if row.get('kind') == 'repair-result']
        self.assertTrue(results)
        self.assertEqual(results[-1]['status'], 'REJECTED')
        self.assertFalse(results[-1]['verified'])
        self.assertIs(results[-1]['training_eligible'], False)
        errors = [row for row in raw if row.get('kind') == 'teacher-model-error']
        self.assertTrue(errors)
        self.assertFalse(errors[-1]['recovered'])
        self.assertEqual(errors[-1]['repair']['status'], 'REJECTED')
        self.assertFalse(any(row.get('kind') == 'teacher-protocol-pass' and row.get('mode') == 'repair' for row in raw))

    def test_client_error_protocol_failure_is_repaired_offline(self):
        class ClientFailureProducer:
            mode, name = 'real', 'teacher-client-error-fixture'
            fingerprint = 'teacher-client-error-v1'
            def propose(inner, visible, **kwargs):
                error = ClientError('invalid structured response: fixture schema mismatch')
                error.feedback = dict(stage='client.response', category='PROTOCOL_ERROR',
                                      reason='invalid structured response: fixture schema mismatch',
                                      error_type='ClientError', details={'reason': 'fixture schema mismatch'})
                raise error
        final = self.final()
        calls = []
        def respond(request):
            calls.append(request)
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 3},
                'choices': [{'finish_reason': 'stop', 'message': {'content': canonical(final)}}]})
        config = repair_config()
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            harness = TeacherHarness(self.store, ClientFailureProducer(), self.job['trusted_contracts'],
                                     run_id='teacher-client-error-run', repair_adapter=adapter)
            result = harness.propose(self.visible(), sample_id='teacher-client-error', candidate_index=0, call_index=0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['data']['action'], 'DEFER')
        self.assertTrue(result['repair']['verified'])
        errors = [row for row in self.store.records('raw') if row.get('kind') == 'teacher-model-error']
        self.assertTrue(errors and errors[0]['recovered'] is True)
        self.assertEqual(errors[0]['error']['category'], 'PROTOCOL_ERROR')

    def test_disabled_switch_leaves_original_failure_and_zero_ledger(self):
        invalid = {'kind': 'workspace_action', 'action': {'bad': 'shape'}}
        with patch.dict(os.environ, {}, clear=True), patch('data_factory.repair_teacher.Client') as client:
            harness = TeacherHarness(self.store, self.producer(invalid), self.job['trusted_contracts'],
                                     limits={'max_model_calls': 1})
            with self.assertRaises(ProposalError):
                harness.propose(self.visible(), sample_id='teacher-repair-disabled', candidate_index=0, call_index=0)
            client.assert_not_called()
        items = RepairQueue(self.store).pending()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['mode'], 'real')
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ledger').fetchone()[0], 0)
        self.assertFalse(any(row.get('kind') == 'paid-repair-reservation' for row in self.store.records('raw')))

    def test_repair_trace_redacts_secret_shaped_text_before_persistence(self):
        sentinel = 'SENTINEL_REPAIR_BEARER_999'
        invalid = {'kind': 'workspace_action', 'action': {'bad': 'shape'}}
        final = self.final()
        final['action']['rationale'] = 'Authorization: Bearer ' + sentinel
        def respond(request):
            # The repair request packet itself must contain no secret sentinel.
            wire = parse(request.content.decode())
            self.assertNotIn(sentinel, canonical(wire))
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 5},
                'choices': [{'finish_reason': 'stop', 'message': {'content': canonical(final)}}]})
        config = repair_config()
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            harness = TeacherHarness(self.store, self.producer(invalid), self.job['trusted_contracts'],
                                     run_id='teacher-repair-redact', repair_adapter=adapter)
            result = harness.propose(self.visible(), sample_id='teacher-repair-redaction', candidate_index=0, call_index=0)
        self.assertTrue(result['repair']['verified'])
        self.assertEqual(result['data']['rationale'], '[REDACTED:bearer_token]')
        raw_text = canonical(self.store.records('raw'))
        self.assertNotIn(sentinel, raw_text)
        surface = b'\n'.join(path.read_bytes() for path in self.store.root.rglob('*') if path.is_file())
        self.assertNotIn(sentinel.encode(), surface)
        attempts = [row for row in self.store.records('raw') if row.get('kind') == 'repair-attempt']
        results = [row for row in self.store.records('raw') if row.get('kind') == 'repair-result']
        self.assertTrue(attempts and results)
        self.assertTrue(results[-1]['redactions'])
        self.assertIs(results[-1]['training_eligible'], False)
        self.assertNotIn(sentinel, canonical(results[-1]))

    def test_enqueue_redacts_failure_context_and_candidate_evidence(self):
        config = repair_config()
        with _ProviderEnv(config):
            bridge = RepairBridge(self.store, DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(
                lambda request: httpx.Response(500))))
            item = bridge.enqueue_failure(
                run_id='redact-run', task_id='task', target='root', failure_id='secret-failure',
                failure={'category': 'PROTOCOL_ERROR', 'reason': 'bad',
                         'details': {'actual': 'sk-SENTINEL_ENQUEUE_SECRET_1234567890'}},
                before={'note': 'Authorization: Bearer SENTINEL_ENQUEUE_BEARER_1'},
                after={'note': 'Authorization: Bearer SENTINEL_ENQUEUE_BEARER_1'},
                context={'note': 'api_key=SENTINEL_ENQUEUE_KEY_1'},
                candidate={'note': 'sk-SENTINEL_ENQUEUE_CANDIDATE_1234567890'}, mode='real')
        raw_text = canonical(self.store.records('raw'))
        for sentinel in ('SENTINEL_ENQUEUE_SECRET_1234567890', 'SENTINEL_ENQUEUE_BEARER_1',
                         'SENTINEL_ENQUEUE_KEY_1', 'SENTINEL_ENQUEUE_CANDIDATE_1234567890'):
            self.assertNotIn(sentinel, raw_text)
        self.assertEqual(item['mode'], 'real')
        self.assertTrue(RepairQueue(self.store).public_packet(item['item_id']))


class LayeredRepairWiringCases(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)

    def producer(self, output, mode='real'):
        class Producer:
            name = 'layered-offline-failure-fixture'
            fingerprint = digest(output)
            def propose(inner, request):
                return dict(data=copy.deepcopy(output), transport='offline-fixture', usage={'total_tokens': 0})
        Producer.mode = mode
        return Producer()

    def invoke(self, output, respond, *, config=None, mode='real', envelope=True):
        config = config or repair_config()
        calls = []
        def handler(request):
            calls.append(request)
            return respond(request)
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(handler))
            trajectory = layered.LayeredTrajectory(self.store)
            invoker = layered.StatelessRoleInvoker(self.producer(output, mode=mode), trajectory=trajectory,
                                                   repair_adapter=adapter)
            result = invoker.invoke('L2', l2_projection(), trajectory_id='layered-repair', invocation_id='inv-1')
            return result, calls, trajectory

    def test_demo_schema_failure_repair_pass_revalidates_original_role_schema(self):
        bad = l2_bir(body=[dict(op='return', value=dict(ref='fn:missing/sym:x'))])
        good = l2_bir()
        def respond(request):
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 4},
                'choices': [{'finish_reason': 'stop', 'message': {'content': canonical(good)}}]})
        result, calls, trajectory = self.invoke(bad, respond)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['content'], good)
        self.assertEqual(result['transport'], 'repair')
        self.assertTrue(result['repair']['verified'])
        self.assertIs(result['training_eligible'], False)
        records = [row for row in self.store.records('raw') if row.get('kind') == 'layered-role-trajectory']
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['status'], 'ACCEPTED')
        self.assertEqual(records[0]['repair']['status'], 'VERIFIED')
        self.assertEqual(ledger_summary(self.store)['repair']['calls'], 1)
        self.assertFalse(any(row.get('kind') == 'teacher-protocol-pass' for row in self.store.records('raw')))

    def test_demo_repair_accepts_valid_unknown_gap_output(self):
        bad = l2_bir(body=[dict(op='return', value=dict(ref='fn:missing/sym:x'))])
        gap = dict(kind='l2_need_context', target='node-1', status='UNKNOWN',
                   gap=dict(category='CONTRACT', description='Output contract is missing',
                            missing=['output type'], needed_from='L1'))
        def respond(request):
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 4},
                'choices': [{'finish_reason': 'stop', 'message': {'content': canonical(gap)}}]})
        result, calls, trajectory = self.invoke(bad, respond)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['content'], gap)
        self.assertEqual(result['transport'], 'repair')
        self.assertEqual(result['repair']['status'], 'VERIFIED')
        self.assertTrue(result['repair']['verified'])
        self.assertIs(result['training_eligible'], False)
        results = [row for row in self.store.records('raw') if row.get('kind') == 'repair-result']
        self.assertEqual(results[-1]['status'], 'VERIFIED')
        self.assertTrue(results[-1]['verified'])
        records = [row for row in self.store.records('raw') if row.get('kind') == 'layered-role-trajectory']
        self.assertEqual(records[-1]['status'], 'ACCEPTED')
        self.assertEqual(records[-1]['repair']['status'], 'VERIFIED')

    def test_demo_schema_failure_repair_that_still_fails_role_schema_is_rejected(self):
        bad = l2_bir(body=[dict(op='return', value=dict(ref='fn:missing/sym:x'))])
        wrong = l2_bir(target='other-node')
        def respond(request):
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 4},
                'choices': [{'finish_reason': 'stop', 'message': {'content': canonical(wrong)}}]})
        with self.assertRaises((SchemaError, layered.LayeredSchemaError)):
            self.invoke(bad, respond)
        results = [row for row in self.store.records('raw') if row.get('kind') == 'repair-result']
        self.assertTrue(results)
        self.assertEqual(results[-1]['status'], 'REJECTED')
        self.assertFalse(results[-1]['verified'])
        records = [row for row in self.store.records('raw') if row.get('kind') == 'layered-role-trajectory']
        self.assertEqual(records[-1]['status'], 'REJECTED')
        self.assertEqual(records[-1]['repair']['status'], 'REJECTED')
        self.assertEqual(ledger_summary(self.store)['repair']['calls'], 1)

    def test_demo_disabled_switch_makes_zero_provider_calls(self):
        bad = l2_bir(body=[dict(op='return', value=dict(ref='fn:missing/sym:x'))])
        with patch.dict(os.environ, {}, clear=True), patch('data_factory.repair_teacher.Client') as client:
            trajectory = layered.LayeredTrajectory(self.store)
            invoker = layered.StatelessRoleInvoker(self.producer(bad, mode='real'), trajectory=trajectory)
            with self.assertRaises(SchemaError):
                invoker.invoke('L2', l2_projection(), trajectory_id='disabled', invocation_id='inv-disabled')
            client.assert_not_called()
        self.assertEqual(len(RepairQueue(self.store).pending()), 1)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ledger').fetchone()[0], 0)


class RepairBudgetAndLedgerCases(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)

    def item(self, failure_id, mode='real'):
        queue = RepairQueue(self.store)
        state = self.store.artifact({'root': 'root', 'nodes': {}, 'history': []})
        context = self.store.artifact({'response_schema': {'type': 'object'}, 'visible': 'fixture'})
        return queue.enqueue(run_id='run', task_id='task', target='root', failure_id=failure_id,
            failure={'category': 'PROTOCOL_ERROR', 'reason': 'schema failure'},
            before_ref=state, after_ref=state, context_ref=context, mode=mode)

    def test_budget_exhaustion_blocks_honestly_and_does_not_call_again(self):
        config = repair_config(max_repair_calls=1, max_paid_budget=1, reservation_per_call=1,
                               global_max_total_calls=10, global_max_paid_budget=1)
        item_one, item_two = self.item('one'), self.item('two')
        calls = []
        def respond(request):
            calls.append(request)
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 2},
                'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]})
        schema = {'type': 'object', 'required': ['ok'], 'properties': {'ok': {'type': 'boolean'}}, 'additionalProperties': False}
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            first = adapter.stage(item_one['item_id'], operation_id='op-one', operator_enabled=True,
                                  execution_ready=True, response_schema=schema, validate=lambda _: True)
            self.assertTrue(first['verified'])
            with self.assertRaisesRegex(PaidRepairBlocked, 'budget exhausted'):
                adapter.stage(item_two['item_id'], operation_id='op-two', operator_enabled=True,
                              execution_ready=True, response_schema=schema, validate=lambda _: True)
            via_bridge = RepairBridge(self.store, adapter).maybe_repair(
                item_two, operation_id='op-two-bridge', response_schema=schema, validate=lambda _: True)
            self.assertEqual(via_bridge['status'], 'BLOCKED')
            self.assertFalse(via_bridge['verified'])
            status = adapter.status()
        self.assertEqual(len(calls), 1)
        self.assertEqual(status['reserved_calls'], 1)
        self.assertEqual(status['remaining_calls'], 0)
        self.assertEqual(ledger_summary(self.store)['repair']['calls'], 1)
        blocked = [row for row in self.store.records('raw')
                   if row.get('kind') == 'repair-result' and row.get('status') == 'BLOCKED']
        self.assertTrue(blocked)
        self.assertEqual(blocked[-1]['reason'], 'repair-specific paid budget exhausted')
        self.assertIs(blocked[-1]['training_eligible'], False)

    def test_enabled_but_zero_budget_returns_blocked_not_silent(self):
        config = repair_config(max_repair_calls=0, max_paid_budget=0, reservation_per_call=0,
                               global_max_total_calls=10, global_max_paid_budget=0)
        item = self.item('zero-budget')
        schema = {'type': 'object'}
        with _ProviderEnv(config), patch('data_factory.repair_teacher.Client') as client:
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(
                lambda request: httpx.Response(500)))
            bridge = RepairBridge(self.store, adapter)
            outcome = bridge.maybe_repair(item, operation_id='op-zero', response_schema=schema,
                                          validate=lambda _: True)
            client.assert_not_called()
        self.assertEqual(outcome['status'], 'BLOCKED')
        self.assertFalse(outcome['verified'])
        self.assertFalse(outcome['training_eligible'])
        blocked = [row for row in self.store.records('raw')
                   if row.get('kind') == 'repair-result' and row.get('status') == 'BLOCKED']
        self.assertTrue(blocked)
        self.assertIn('positive call and conservative paid budgets are required', blocked[-1]['reason'])

    def test_interrupted_reservation_is_not_automatically_retried(self):
        config = repair_config(max_repair_calls=2, max_paid_budget=2, reservation_per_call=1,
                               global_max_total_calls=10, global_max_paid_budget=2)
        item = self.item('interrupted')
        calls = []
        def respond(request):
            calls.append(request)
            raise httpx.ConnectError('fixture transport down', request=request)
        schema = {'type': 'object', 'required': ['ok'], 'properties': {'ok': {'type': 'boolean'}}, 'additionalProperties': False}
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            with self.assertRaises(ClientError):
                adapter.stage(item['item_id'], operation_id='op-interrupted', operator_enabled=True,
                              execution_ready=True, response_schema=schema, validate=lambda _: True)
            before = len(calls)
            with self.assertRaisesRegex(PaidRepairBlocked, 'reserved/interrupted'):
                adapter.stage(item['item_id'], operation_id='op-interrupted', operator_enabled=True,
                              execution_ready=True, response_schema=schema, validate=lambda _: True)
            self.assertEqual(len(calls), before)
        reservations = [row for row in self.store.records('raw') if row.get('kind') == 'paid-repair-reservation']
        self.assertEqual(len(reservations), 1)
        self.assertEqual(ledger_summary(self.store)['repair']['calls'], 1)

    def test_shared_global_budget_exhaustion_returns_blocked_with_zero_http(self):
        with self.store.connect() as db:
            db.execute("INSERT INTO ledger(endpoint,cost,kind) VALUES(?,?,?)",
                       ('original-fixture', 0.0, 'original'))
        config = repair_config(max_repair_calls=2, max_paid_budget=2, reservation_per_call=1,
                               global_max_total_calls=1, global_max_paid_budget=2)
        item = self.item('global-budget')
        calls = []
        def respond(request):
            calls.append(request)
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 2},
                'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]})
        schema = {'type': 'object', 'required': ['ok'],
                  'properties': {'ok': {'type': 'boolean'}}, 'additionalProperties': False}
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            outcome = RepairBridge(self.store, adapter).maybe_repair(
                item, operation_id='op-global-budget', response_schema=schema, validate=lambda _: True)
            status = adapter.status()
        self.assertEqual(outcome['status'], 'BLOCKED')
        self.assertFalse(outcome['verified'])
        self.assertIs(outcome['training_eligible'], False)
        self.assertEqual(calls, [])
        self.assertEqual(status['network_calls'], 0)
        with self.store.connect() as db:
            rows = db.execute("SELECT kind, COUNT(*) FROM ledger GROUP BY kind").fetchall()
        self.assertEqual(rows, [('original', 1)])
        traces = [row for row in self.store.records('raw') if row.get('kind') == 'repair-result']
        self.assertEqual(len(traces), 1)
        self.assertEqual(traces[0]['status'], 'BLOCKED')
        self.assertEqual(traces[0]['reason'], 'call budget exhausted')
        self.assertIs(traces[0]['training_eligible'], False)

    def test_provider_transport_failure_remains_provider_error(self):
        config = repair_config()
        item = self.item('provider-error')
        calls = []
        def respond(request):
            calls.append(request)
            raise httpx.ConnectError('fixture transport down', request=request)
        schema = {'type': 'object', 'required': ['ok'],
                  'properties': {'ok': {'type': 'boolean'}}, 'additionalProperties': False}
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            outcome = RepairBridge(self.store, adapter).maybe_repair(
                item, operation_id='op-provider-error', response_schema=schema, validate=lambda _: True)
        self.assertEqual(outcome['status'], 'PROVIDER_ERROR')
        self.assertFalse(outcome['verified'])
        self.assertEqual(len(calls), 1)
        traces = [row for row in self.store.records('raw') if row.get('kind') == 'repair-result']
        self.assertEqual(traces[-1]['status'], 'PROVIDER_ERROR')
        self.assertFalse(traces[-1]['verified'])
        self.assertIs(traces[-1]['training_eligible'], False)

    def test_rejected_and_fail_validation_reports_still_reject_repair(self):
        config = repair_config(max_repair_calls=2, max_paid_budget=2, reservation_per_call=1,
                               global_max_total_calls=10, global_max_paid_budget=2)
        items = [self.item('validator-report-rejected'), self.item('validator-report-fail')]
        calls = []
        def respond(request):
            calls.append(request)
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 2},
                'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]})
        schema = {'type': 'object', 'required': ['ok'],
                  'properties': {'ok': {'type': 'boolean'}}, 'additionalProperties': False}
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            for item, report_status in zip(items, ('REJECTED', 'FAIL')):
                with self.subTest(report_status=report_status):
                    result = adapter.stage(
                        item['item_id'], operation_id='op-validator-report-' + report_status.lower(),
                        operator_enabled=True, execution_ready=True, response_schema=schema,
                        validate=lambda _, status=report_status: {'status': status})
                    self.assertFalse(result['verified'])
                    self.assertEqual(result['status'], 'REJECTED')
                    self.assertEqual(result['validation']['error']['stage'], 'repair.validation')
        self.assertEqual(len(calls), 2)

    def test_validator_callback_failure_shape_rejects_repair(self):
        config = repair_config()
        item = self.item('validator-fail')
        calls = []
        def respond(request):
            calls.append(request)
            return httpx.Response(200, json={'model': 'fixture-repair', 'usage': {'total_tokens': 2},
                'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]})
        schema = {'type': 'object', 'required': ['ok'], 'properties': {'ok': {'type': 'boolean'}}, 'additionalProperties': False}
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            result = adapter.stage(item['item_id'], operation_id='op-validator-fail', operator_enabled=True,
                                   execution_ready=True, response_schema=schema,
                                   validate=lambda _: {'gates': {'enter_behavior': 'FAIL'}})
        self.assertEqual(len(calls), 1)
        self.assertFalse(result['verified'])
        self.assertEqual(result['status'], 'REJECTED')
        self.assertEqual(result['validation']['error']['stage'], 'repair.validation')

    def test_old_ledger_schema_migrates_existing_rows_as_original(self):
        import sqlite3
        root = self.store.root / 'legacy'
        root.mkdir()
        with sqlite3.connect(root / 'index.sqlite') as db:
            db.execute('CREATE TABLE ledger(id INTEGER PRIMARY KEY, endpoint TEXT, cost REAL)')
            db.execute('INSERT INTO ledger(endpoint,cost) VALUES(?,?)', ('legacy-endpoint', 0.5))
        legacy = Store(root)
        legacy_record = Client(dict(network_enabled=False, versions={}, max_total_calls=1, max_paid_budget=0,
            routing={'high_level_decomposition': 'fixture'}, providers={'fixture': dict(model='fixture')}), legacy)
        with legacy.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ledger WHERE kind=\'original\'').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ledger WHERE kind=\'repair\'').fetchone()[0], 0)
        self.assertEqual(legacy_record.ledger_kind, 'original')

    def test_ledger_distinguishes_original_and_repair_calls(self):
        original_config = dict(network_enabled=True, fixture_transport=True, max_retries=0,
            max_total_calls=10, max_paid_budget=0, versions={},
            routing={'high_level_decomposition': 'fixture'},
            providers={'fixture': dict(base_url='https://fixture.invalid/v1', model='fixture')})
        schema = {'type': 'object', 'required': ['ok'], 'properties': {'ok': {'type': 'boolean'}}, 'additionalProperties': False}
        def respond(request):
            return httpx.Response(200, json={'model': 'fixture', 'usage': {'total_tokens': 1},
                'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]})
        original = Client(original_config, self.store, transport=httpx.MockTransport(respond))
        original.request('high_level_decomposition', 'repair_candidate_v013', {'fixture': True},
                         sample_id='original-call', response_schema=schema)
        config = repair_config()
        item = self.item('ledger')
        with _ProviderEnv(config):
            adapter = DeepSeekFlashRepair(self.store, config, transport=httpx.MockTransport(respond))
            adapter.stage(item['item_id'], operation_id='repair-call', operator_enabled=True,
                          execution_ready=True, response_schema=schema, validate=lambda _: True)
        summary = ledger_summary(self.store)
        self.assertEqual(summary['original']['calls'], 1)
        self.assertEqual(summary['repair']['calls'], 1)
        with self.store.connect() as db:
            rows = dict(db.execute('SELECT kind, COUNT(*) FROM ledger GROUP BY kind').fetchall())
        self.assertEqual(rows, {'original': 1, 'repair': 1})


if __name__ == '__main__':
    unittest.main()
