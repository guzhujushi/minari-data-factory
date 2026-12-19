import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from data_factory.common.schema import ROOT, digest
from data_factory.trial_readiness import assess_readiness, main

CONFIG_PATH = ROOT / 'configs' / 'data_factory.json'
MANIFEST_PATH = ROOT / 'configs' / 'c1_first_batch_manifest.json'
RESULT_KEYS = {'verdict', 'items', 'manifest_digest', 'job_count', 'training_eligible'}


def _load(path):
    return json.loads(Path(path).read_text())


def _status(result):
    return {item['id']: item['status'] for item in result['items']}


class TrialReadinessTest(unittest.TestCase):
    def setUp(self):
        self.config = _load(CONFIG_PATH)
        self.manifest = _load(MANIFEST_PATH)

    def test_current_config_is_no_go_with_expected_items(self):
        result = assess_readiness(self.config, self.manifest)
        self.assertEqual(result['verdict'], 'NO_GO')
        self.assertFalse(result['training_eligible'])
        self.assertEqual(result['manifest_digest'], digest(self.manifest))
        self.assertEqual(result['job_count'], 10)
        self.assertEqual(set(result), RESULT_KEYS)
        for item in result['items']:
            self.assertEqual(set(item), {'id', 'status', 'detail'})
            self.assertIn(item['status'], {'PASS', 'BLOCKED', 'PENDING_USER'})
            self.assertIsInstance(item['detail'], str)
            self.assertTrue(item['detail'])
        status = _status(result)
        self.assertEqual(status['manifest-valid'], 'PASS')
        self.assertEqual(status['manifest-approved'], 'PENDING_USER')
        self.assertEqual(status['network-enabled'], 'BLOCKED')
        self.assertEqual(status['paid-closed'], 'PASS')
        self.assertEqual(status['routing-free'], 'PASS')
        self.assertEqual(status['batch-budget'], 'PASS')
        self.assertEqual(status['search-money'], 'PASS')

    def test_all_green_config_is_go(self):
        green = copy.deepcopy(self.config)
        green['network_enabled'] = True
        result = assess_readiness(green, self.manifest, approved_manifests=(digest(self.manifest),))
        self.assertEqual(result['verdict'], 'GO')
        self.assertTrue(all(item['status'] == 'PASS' for item in result['items']))

    def test_paid_provider_routed_is_no_go(self):
        config = copy.deepcopy(self.config)
        config['network_enabled'] = True
        config['routing']['high_level_decomposition'] = 'precision'
        result = assess_readiness(config, self.manifest, approved_manifests=(digest(self.manifest),))
        self.assertEqual(result['verdict'], 'NO_GO')
        self.assertEqual(_status(result)['routing-free'], 'BLOCKED')

    def test_positive_paid_budget_is_no_go(self):
        config = copy.deepcopy(self.config)
        config['network_enabled'] = True
        config['max_paid_budget'] = 10
        result = assess_readiness(config, self.manifest, approved_manifests=(digest(self.manifest),))
        self.assertEqual(result['verdict'], 'NO_GO')
        self.assertEqual(_status(result)['paid-closed'], 'BLOCKED')

    def test_wrong_manifest_version_is_no_go(self):
        manifest = copy.deepcopy(self.manifest)
        manifest['version'] = 'c1-batch-v2'
        config = copy.deepcopy(self.config)
        config['network_enabled'] = True
        result = assess_readiness(config, manifest, approved_manifests=(digest(manifest),))
        self.assertEqual(result['verdict'], 'NO_GO')
        self.assertEqual(_status(result)['manifest-valid'], 'BLOCKED')

    def test_duplicate_job_ids_are_no_go(self):
        manifest = copy.deepcopy(self.manifest)
        manifest['jobs'].append(copy.deepcopy(manifest['jobs'][0]))
        result = assess_readiness(self.config, manifest)
        self.assertEqual(result['verdict'], 'NO_GO')
        self.assertEqual(_status(result)['manifest-valid'], 'BLOCKED')
        self.assertEqual(result['job_count'], 11)

    def test_over_budget_is_blocked(self):
        config = copy.deepcopy(self.config)
        config['network_enabled'] = True
        config['max_total_calls'] = 5
        result = assess_readiness(config, self.manifest, approved_manifests=(digest(self.manifest),))
        self.assertEqual(result['verdict'], 'NO_GO')
        self.assertEqual(_status(result)['batch-budget'], 'BLOCKED')
        detail = {item['id']: item['detail'] for item in result['items']}['batch-budget']
        self.assertIn('上界 10 超过 max_total_calls=5', detail)

    def test_extra_top_level_manifest_key_is_no_go(self):
        manifest = copy.deepcopy(self.manifest)
        manifest['unexpected'] = 1
        config = copy.deepcopy(self.config)
        config['network_enabled'] = True
        result = assess_readiness(config, manifest, approved_manifests=(digest(manifest),))
        self.assertEqual(result['verdict'], 'NO_GO')
        self.assertEqual(_status(result)['manifest-valid'], 'BLOCKED')

    def test_non_object_task_is_no_go(self):
        manifest = copy.deepcopy(self.manifest)
        manifest['jobs'][0]['task'] = 'not-an-object'
        config = copy.deepcopy(self.config)
        config['network_enabled'] = True
        result = assess_readiness(config, manifest, approved_manifests=(digest(manifest),))
        self.assertEqual(result['verdict'], 'NO_GO')
        self.assertEqual(_status(result)['manifest-valid'], 'BLOCKED')

    def test_private_field_in_task_is_no_go(self):
        manifest = copy.deepcopy(self.manifest)
        manifest['jobs'][0]['task']['oracle_cases'] = dict(cases=[])
        config = copy.deepcopy(self.config)
        config['network_enabled'] = True
        result = assess_readiness(config, manifest, approved_manifests=(digest(manifest),))
        self.assertEqual(result['verdict'], 'NO_GO')
        self.assertEqual(_status(result)['manifest-valid'], 'BLOCKED')

    def test_batch_budget_detail_states_forced_zero_retries_and_upper_10(self):
        result = assess_readiness(self.config, self.manifest)
        items = {item['id']: item for item in result['items']}
        self.assertEqual(items['batch-budget']['status'], 'PASS')
        detail = items['batch-budget']['detail']
        self.assertIn('× (有效传输重试 0 + 1) = 10', detail)
        self.assertIn('对照 max_total_calls=100，余量 90', detail)
        self.assertIn('max_retries=2 被 ExplorationClient.__init__ 强制覆盖为 0，不计入上界', detail)

    def test_inputs_are_not_mutated(self):
        config = copy.deepcopy(self.config)
        manifest = copy.deepcopy(self.manifest)
        config_snapshot = copy.deepcopy(config)
        manifest_snapshot = copy.deepcopy(manifest)
        assess_readiness(config, manifest, approved_manifests=(digest(manifest),))
        self.assertEqual(config, config_snapshot)
        self.assertEqual(manifest, manifest_snapshot)

    def test_main_current_config_returns_1(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            exit_code = main(['--config', str(CONFIG_PATH), '--manifest', str(MANIFEST_PATH)])
        output = buffer.getvalue()
        self.assertEqual(exit_code, 1)
        payload = json.loads(output)
        self.assertEqual(set(payload), RESULT_KEYS)
        self.assertEqual(payload['verdict'], 'NO_GO')
        self.assertEqual(payload['manifest_digest'], digest(self.manifest))
        self.assertEqual(payload['job_count'], 10)
        self.assertFalse(payload['training_eligible'])
        self.assertEqual(_status(payload)['network-enabled'], 'BLOCKED')
        self.assertEqual(_status(payload)['manifest-approved'], 'PENDING_USER')

    def test_main_output_omits_secret_like_values(self):
        probe = 'PROBE_SECRET_VALUE_DO_NOT_LEAK_918273'
        tampered = copy.deepcopy(self.config)
        for provider in tampered['providers'].values():
            provider['api_key_env'] = probe
            provider['model_env'] = probe
        with tempfile.TemporaryDirectory() as tmp_dir:
            config_path = Path(tmp_dir) / 'config.json'
            config_path.write_text(json.dumps(tampered))
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                exit_code = main(['--config', str(config_path), '--manifest', str(MANIFEST_PATH)])
        output = buffer.getvalue()
        self.assertEqual(exit_code, 1)
        self.assertNotIn(probe, output)
        self.assertNotIn('.env', output)

    def test_main_never_reports_go_with_default_approval(self):
        green = copy.deepcopy(self.config)
        green['network_enabled'] = True
        with tempfile.TemporaryDirectory() as tmp_dir:
            config_path = Path(tmp_dir) / 'green.json'
            config_path.write_text(json.dumps(green))
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                exit_code = main(['--config', str(config_path), '--manifest', str(MANIFEST_PATH)])
        self.assertEqual(exit_code, 1)
        self.assertEqual(json.loads(buffer.getvalue())['verdict'], 'NO_GO')
    def test_main_reports_go_when_user_injects_approved_digest(self):
        green = copy.deepcopy(self.config)
        green['network_enabled'] = True
        with tempfile.TemporaryDirectory() as tmp_dir:
            config_path = Path(tmp_dir) / 'green.json'
            config_path.write_text(json.dumps(green))
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                exit_code = main(['--config', str(config_path), '--manifest', str(MANIFEST_PATH),
                                  '--approved-digest', digest(self.manifest)])
        self.assertEqual(exit_code, 0)
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload['verdict'], 'GO')
        self.assertTrue(all(item['status'] == 'PASS' for item in payload['items']))


if __name__ == '__main__':
    unittest.main()
