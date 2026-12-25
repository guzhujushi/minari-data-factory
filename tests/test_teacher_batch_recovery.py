"""C2a/C3 real-manifest consumption plus bidirectional-recovery hook check."""
import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_factory import layered_harness as layered
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.protocol_suite import build_jobs, load_catalog
from data_factory.teacher_batch import run_batch


class RecoveryProducer:
    mode = 'offline-fixture'

    def __init__(self, gap_first=True):
        self.calls = 0
        self.gap_first = gap_first

    def propose(self, request):
        self.calls += 1
        projection = request.get('projection') or {}
        node = projection.get('node_id') or 'node'
        if self.gap_first and self.calls == 1:
            content = dict(kind='l2_need_context', target=node, status='UNKNOWN',
                           gap=dict(category='INFORMATION', description='need manifest context',
                                    missing=['manifest context'], needed_from='L0'))
        else:
            content = dict(kind='bir_body', candidate_id='c1', target=node,
                           function='fixture', body=[dict(op='return', value=dict(const=1))])
        return dict(data=content, transport='offline-fixture')


class TeacherBatchRecoveryTests(unittest.TestCase):
    def setUp(self):
        jobs, _ = build_jobs(load_catalog())
        self.job = next(job for job in jobs if job['id'] == 'T1')
        self.target = self.job['task']['target']
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'out')
        self.vault = Store(Path(tmp.name) / 'vault')
        self.search = dict(beam_width=1, candidates_per_state=1, rollout_depth=8,
                           max_total_calls=8, max_actions=8, max_money=0)

    def private(self):
        return dict(id=self.job['id'], base_revision=self.job['base_revision'],
                    task_digest=digest(self.job['task']),
                    trusted_contracts=copy.deepcopy(self.job['trusted_contracts']),
                    oracle_cases=copy.deepcopy(self.job['oracle_cases']))

    def manifest(self):
        ref = self.vault.artifact(self.private())
        return dict(version='c1-batch-v1', jobs=[dict(
            id=self.job['id'], task=copy.deepcopy(self.job['task']),
            base_revision=self.job['base_revision'], evaluator_ref=ref)])

    def action(self, kind, params=None):
        return dict(kind='workspace_action', action=dict(
            version='workspace-0.1.2', action=kind, target=self.target,
            base_revision=self.job['base_revision'], obligations=['root'],
            params=params or {}, rationale='offline fixture'))

    def transcript(self):
        plan = dict(kind='primitives', steps=[
            dict(id='sum', primitive='list.int_sum', args=[{'input': 0}]),
            dict(id='clamp', primitive='int.clamp_nonnegative', args=[{'step': 'sum'}])],
            output={'step': 'clamp'})
        return [self.action('IMPLEMENT', {'plan': plan}),
                self.action('VERIFY'), self.action('CLOSE')]

    def test_real_manifest_consumes_recovery_hook_and_records_link(self):
        seen = []

        def recovery_handler(*, store, vault, run_id, job, row):
            target = row['task']['target']
            seen.append((run_id, job['id'], row['id'], target))
            producer = RecoveryProducer(gap_first=True)
            runtime = layered.LayeredRuntime(
                producer, store=store, run_id=run_id, repo={})
            projection = dict(node_id=target,
                              task='Recovered manifest context',
                              bcs=dict(function='fixture', symbols=[]))
            original = runtime.invoke(
                'L2', projection, trajectory_id='c2a-original:' + job['id'],
                invocation_id='c2a-original:' + job['id'],
                task_id=row['id'])
            runtime.cache_information(
                'manifest-context', {'target': target},
                source='manifest:' + job['id'], revision='rev-manifest-1',
                verified=True,
                verify_source=lambda value, source, revision: (
                    value.get('target') == target
                    and revision == 'rev-manifest-1'))
            recovery = runtime.request_information(
                original, task_id=row['id'], category='REPOSITORY_FACT',
                missing='manifest context', why='needed for real manifest job',
                expected_evidence='verified manifest context', blocked='manifest node',
                cache_key='manifest-context', revision='rev-manifest-1', tool=None,
                validate_observation=lambda value: value.get('target') == target)
            resumed = runtime.resume_information(
                recovery, projection,
                verify_result=lambda result: result['content']['kind'] == 'bir_body')
            delivery = dict(
                version=layered.LAYERED_VERSION, kind='layered_role_message',
                role='L0', node_id=target,
                content=dict(kind='l0_final_delivery', target=target,
                             status='DELIVERED', summary='delivery',
                             result='recovered manifest context', limitations=[]),
                training_eligible=False)
            runtime.record_information_delivery(
                delivery, task_id=row['id'], node_id=target,
                request_id=recovery['request_id'],
                verify_delivery=lambda message: (
                    (message.get('content') or {}).get('status') == 'DELIVERED'))
            lineage = runtime.inspect_information_lineage(request_id=recovery['request_id'])
            return dict(status=recovery['status'], task_id=row['id'],
                        node_id=target, request_id=recovery['request_id'],
                        lineage_complete=bool(lineage['complete']),
                        training_eligible=False)

        result = run_batch(
            self.store, self.vault, self.manifest(), run_id='c2a-recovery-1',
            search=self.search, harness_limits={},
            transcripts={self.job['id']: self.transcript()},
            allow_execution=True, recovery_handler=recovery_handler)
        self.assertEqual(result['mode'], 'offline-fixture')
        row = result['jobs'][0]
        self.assertEqual(row['status'], 'PASS')
        self.assertEqual(row['recovery_status'], 'RECOVERABLE')
        self.assertTrue(row['recovery_ref'])
        self.assertEqual(seen, [('c2a-recovery-1', self.job['id'], self.job['id'],
                                 self.target)])
        raw = self.store.records('raw')
        link = [r for r in raw if r.get('kind') == 'teacher-batch-recovery']
        self.assertEqual(len(link), 1)
        self.assertEqual(link[0]['job_id'], self.job['id'])
        receipt = self.store.read(link[0]['receipt_ref'])
        self.assertTrue(receipt['lineage_complete'])
        self.assertIs(receipt['training_eligible'], False)
        self.assertTrue(any(r.get('kind') == 'layered-information-recovery'
                            and r.get('task_id') == self.job['id']
                            and r.get('node_id') == self.target for r in raw))
        self.assertTrue(any(r.get('kind') == 'teacher-batch-input'
                            and r.get('signature') for r in raw))

    def test_recovery_hook_failure_blocks_job_without_silent_skip(self):
        def broken_handler(**_kwargs):
            raise ValueError('recovery hook blocked')

        result = run_batch(
            self.store, self.vault, self.manifest(), run_id='c2a-recovery-blocked',
            search=self.search, harness_limits={},
            transcripts={self.job['id']: self.transcript()},
            allow_execution=True, recovery_handler=broken_handler)
        row = result['jobs'][0]
        self.assertEqual(row['status'], 'BLOCKED')
        self.assertFalse(row['business_verified'])
        self.assertEqual(row['category'], 'CONFIGURATION_BLOCKED')
        self.assertNotIn('recovery_ref', row)


if __name__ == '__main__':
    unittest.main()
