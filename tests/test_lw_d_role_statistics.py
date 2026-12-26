"""Offline attribution controls for LW-D role queue output."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_factory import lw_d_batch as lane
from data_factory.common.storage import Store
from data_factory.lw_d_role_worker import LwDRoleWorker


class LwDRoleStatisticsTests(unittest.TestCase):
    def test_stage_counts_keep_runtime_ids_out_of_raw_supervision(self):
        rows = [
            dict(status='PASS', business_verified=True, gap_requested=False,
                 recovery_observed=False, repaired=False),
            dict(status='PASS', business_verified=True, gap_requested=True,
                 recovery_observed=True, repaired=False,
                 ref_track={'runtime_injected_refs': ['ev:1']}),
            dict(status='PASS', business_verified=True, gap_requested=False,
                 recovery_observed=False, repaired=True),
        ]
        counts = lane._evaluation_statistics(rows)['stage_counts']
        self.assertEqual(counts['raw_model_pass'], 1)
        self.assertEqual(counts['runtime_assembly_pass'], 1)
        self.assertEqual(counts['recovery_pass'], 1)
        self.assertEqual(counts['repair_pass'], 1)
        self.assertEqual(counts['business_pass'], 3)
        self.assertFalse(lane._evaluation_stages(rows[1])['runtime_injected_ids_are_semantic_judgment'])
        self.assertFalse(lane._evaluation_stages(rows[0])['l0_deterministic_delivery_is_teacher_supervision'])

    def test_failure_categories_do_not_merge_unknown_and_real_failure(self):
        rows = [
            dict(status='SAFE_STOP', reason='USER_INPUT_REQUIRED'),
            dict(status='FAILED', verification='FAIL'),
            dict(status='FAILED', failure_category='SCHEMA_FORMAT'),
            dict(status='FAILED', reason='TOOL_UNAVAILABLE'),
            dict(status='FAILED', reason='PERMISSION_DENIED'),
            dict(status='FAILED', failure_category='ENVIRONMENT_INFRASTRUCTURE'),
        ]
        self.assertEqual(lane._evaluation_statistics(rows)['failure_attribution'], {
            'UNKNOWN_INSUFFICIENT_INFO': 1, 'REAL_FAILURE': 1,
            'FORMAT_ERROR': 1, 'TOOL_FAILURE': 1,
            'PERMISSION_DENIED': 1, 'INFRASTRUCTURE': 1})

    def test_operator_feedback_reclaims_original_role_after_restart(self):
        job = lane.build_jobs()[0]['private']
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            worker = LwDRoleWorker(store, run_id='restart', job=job, max_claims=4)
            projection = {'node_id': job['id']}
            worker.before_invoke('L1', projection, 'invoke:l1')
            worker.on_request({'request_id': 'ask', 'status': 'ASK_USER',
                               'category': 'USER_BUSINESS_DECISION'})
            self.assertTrue(worker.waits_for_feedback())
            reopened = LwDRoleWorker(store, run_id='restart', job=job, max_claims=4)
            self.assertTrue(reopened.waits_for_feedback())
            store.append('raw', 'operator-answer', {
                'kind': 'role-operator-answer', 'decision': 'ACCEPTED',
                'run_id': 'restart', 'task_id': job['id'],
                'work_item_id': reopened._work_id('L1'),
                'request_id': 'ask', 'source': 'operator', 'value': 'known fact',
                'training_eligible': False})
            reopened.queue.feedback_from_operator(
                reopened._work_id('L1'), request_id='ask',
                revision=job['base_revision'], message_id='answer',
                answer_ref='operator-answer')
            resumed = LwDRoleWorker(store, run_id='restart', job=job, max_claims=4)
            self.assertFalse(resumed.waits_for_feedback())
            resumed.before_invoke('L1', projection, 'invoke:l1')
            self.assertEqual(resumed.operator_answer('ask'),
                             {'value': 'known fact', 'source': 'operator'})
            resumed.on_request({'request_id': 'ask', 'status': 'RECOVERABLE',
                                'evidence': {'evidence_ref': 'saved-evidence'}})
            self.assertEqual(resumed.queue.get(resumed._work_id('L1'))['status'],
                             'CLAIMED')


if __name__ == '__main__':
    unittest.main()
