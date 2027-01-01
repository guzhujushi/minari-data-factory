"""Offline positive cases and negative controls for 4b supervision."""
import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_factory.common.storage import Store
from data_factory.eval_feedback_4b import (
    ALIGNMENT, QUALITY, evaluate, form_sample, public_evaluation_input,
    revise_offline,
)


def ratings(value):
    return dict(quality={name: dict(score=value, evidence='public:source-1', reason='fixture review')
                         for name in QUALITY},
                alignment={name: dict(score=3, evidence='public:contract-1', reason='fixture contract')
                           for name in ALIGNMENT})


def verdict(status):
    return dict(status=status, executed=True, authority='independent_validator',
                evidence_ref='fixture-verification:' + status)


class EvalFeedback4BTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name))
        self.input_ref = self.store.artifact(dict(role='L1', projection=dict(
            node_id='node-1', task='return value', constraints=['no mutation'])))

    def candidate(self, name, *, unknown=False, parent_refs=(), status='VALID',
                  raw_withheld=False, extra=None):
        raw_ref = self.store.artifact(dict(answer=name))
        validation = dict(status=status, honest_unknown=unknown)
        row = dict(kind='lw-decision-candidate', candidate_id=name,
                   run_id='fixture', task_id='task-1', role='L1',
                   invocation_id='inv-1', parent_refs=list(parent_refs),
                   input_ref=self.input_ref, raw_ref=raw_ref,
                   raw_output=dict(answer=name), raw_withheld=raw_withheld,
                   validation=validation,
                   evaluation_input=dict(
                       public_input_ref=self.input_ref,
                       candidate_raw_ref=raw_ref,
                       validator_result=copy.deepcopy(validation),
                       private_evidence_included=False),
                   training_eligible=False,
                   evaluation=dict(status='UNSCORED'),
                   admission=dict(status='NOT_ADMITTED', training_eligible=False))
        if extra:
            row.update(extra)
        self.store.append('raw', name, row)
        return row

    def score(self, name, value):
        return evaluate(self.store, name, lambda visible: ratings(value),
                        work_item_id='work-1', node_id='node-1')

    def test_dimensions_and_separate_aggregates(self):
        self.candidate('high')
        result = self.score('high', 4)
        self.assertEqual(result['quality_aggregate']['mean'], 4)
        self.assertEqual(result['alignment_aggregate']['mean'], 3)
        self.assertEqual(result['quality_aggregate']['known'], 5)
        self.assertFalse(result['training_eligible'])
        self.assertEqual(result['admission']['status'], 'NOT_ADMITTED')
        missing = ratings(2)
        missing['quality']['memory'] = dict(score=None, reason='no public measurement')
        second = evaluate(self.store, 'high', lambda _: missing, revision='unknown-memory')
        self.assertEqual(second['quality_aggregate']['known'], 4)
        self.assertIsNone(second['quality']['memory']['score'])
        all_unknown = ratings(2)
        for group in ('quality', 'alignment'):
            for row in all_unknown[group].values():
                row['score'] = None
        third = evaluate(self.store, 'high', lambda _: all_unknown, revision='all-unknown')
        self.assertIsNone(third['quality_aggregate']['mean'])
        self.assertEqual(third['alignment_aggregate']['known'], 0)
        self.assertEqual(third['soft_evaluation_status'], 'UNKNOWN')
        with self.assertRaises(ValueError):
            bad = ratings(2)
            bad['quality']['memory']['evidence'] = 'oracle:secret'
            evaluate(self.store, 'high', lambda _: bad, revision='bad-evidence')
        with self.assertRaises(ValueError):
            bad = ratings(2)
            bad['quality']['memory']['score'] = 5
            evaluate(self.store, 'high', lambda _: bad, revision='bad-range')
        with self.assertRaises(ValueError):
            bad = ratings(2)
            del bad['quality']['safety']
            evaluate(self.store, 'high', lambda _: bad, revision='missing-dimension')

    def test_4a_json_candidate_output_is_projected(self):
        row = self.candidate('json-output')
        self.store.append('raw', 'realistic', dict(row, candidate_id='realistic',
                                                  raw_ref=self.store.artifact('{"answer":"ok"}')))
        result = self.score('realistic', 2)
        self.assertEqual(result['candidate'], {'answer': 'ok'})

    def test_revision_verifier_sees_parsed_4a_json_outputs(self):
        row = self.candidate('json-failed')
        raw_ref = self.store.artifact('{"answer":"failed"}')
        self.store.append('raw', 'real-json-failed', dict(
            row, candidate_id='real-json-failed', raw_ref=raw_ref,
            raw_output='{"answer":"failed"}'))
        seen = []

        def verifier(output):
            seen.append((type(output).__name__, output.get('answer')))
            return verdict('FAIL' if output.get('answer') == 'failed' else 'PASS')

        attempt = revise_offline(
            self.store, 'real-json-failed',
            feedback={'reason': 'public structural failure'},
            verifier=verifier, producer=lambda visible, fb: '{"answer":"fixed"}',
            max_revisions=1, budget=1, revision=1)
        self.assertEqual(seen, [('dict', 'failed'), ('dict', 'fixed')])
        self.assertEqual(self.store.get('raw', attempt['candidate_id'])['validation']['status'],
                         'VALID')

    def test_oracle_and_future_fields_never_reach_assessor(self):
        self.candidate('one')
        seen = []
        evaluate(self.store, 'one', lambda visible: (seen.append(visible), ratings(2))[1])
        self.assertNotIn('training_eligible', str(seen))
        self.assertNotIn('admission', str(seen))
        self.assertNotIn('validation', str(seen))
        for key in ('reference', 'Reference', 'full_reference', 'hidden_cases',
                    'hidden_obligations', 'expected_semantics', 'future_verification',
                    'verification', 'validation', 'validator_result', 'private_canary'):
            with self.assertRaises(ValueError, msg=key):
                public_evaluation_input(dict(role='L1', projection={key: 'secret'}),
                                        dict(answer='one'))
        with self.assertRaises(ValueError):
            public_evaluation_input(dict(role='L1', projection={}),
                                    dict(oracle_answer='secret'))
        with self.assertRaises(ValueError):
            public_evaluation_input(dict(role='L1', projection={}),
                                    dict(reference='secret'))

    def test_high_low_soft_scores_do_not_gate(self):
        self.candidate('high')
        self.candidate('low')
        high, low = self.score('high', 4), self.score('low', 0)
        self.assertFalse(high['admission']['training_eligible'])
        self.assertFalse(low['admission']['training_eligible'])
        self.assertEqual(self.store.get('raw', 'high')['validation']['status'], 'VALID')
        self.assertEqual(self.store.get('raw', 'low')['validation']['status'], 'VALID')

    def test_preference_and_optimization_need_independent_pass_and_gain(self):
        self.candidate('high')
        self.candidate('low')
        high, low = self.score('high', 4), self.score('low', 2)
        for kind in ('preference', 'optimization'):
            sample = form_sample(self.store, kind, 'high', 'low', high, low,
                                 verdict('PASS'), verdict('PASS'))
            self.assertIsNotNone(sample)
            self.assertFalse(sample['training_eligible'])
            self.assertIsNone(form_sample(self.store, kind, 'low', 'high', low, high,
                                          verdict('PASS'), verdict('PASS')))
            self.assertIsNone(form_sample(self.store, kind, 'high', 'low', high, low,
                                          verdict('PASS'), dict(status='UNKNOWN')))

    def test_optimization_requires_alignment_and_target_dimensions(self):
        self.candidate('base')
        base = evaluate(self.store, 'base', lambda _: ratings(3), work_item_id='work-1')

        def custom(name, quality=None, alignment=None):
            self.candidate(name)
            value = ratings(3)
            for key, score in (quality or {}).items():
                value['quality'][key]['score'] = score
            for key, score in (alignment or {}).items():
                value['alignment'][key]['score'] = score
            return evaluate(self.store, name, lambda _: value, work_item_id='work-1')

        align_drop = custom('align-drop', quality={'complexity': 4},
                            alignment={'contract': 4, 'constraints': 4, 'intent': 1})
        self.assertIsNone(form_sample(self.store, 'optimization', 'align-drop', 'base',
                                      align_drop, base, verdict('PASS'), verdict('PASS')))
        feasibility_drop = custom(
            'feasibility-drop',
            quality={'feasibility': 2, 'complexity': 4, 'memory': 4, 'engineering': 4})
        self.assertIsNone(form_sample(self.store, 'optimization', 'feasibility-drop', 'base',
                                      feasibility_drop, base, verdict('PASS'), verdict('PASS')))
        feasibility_only = custom('feasibility-only',
                                  quality={'feasibility': 4, 'safety': 4})
        self.assertIsNone(form_sample(self.store, 'optimization', 'feasibility-only', 'base',
                                      feasibility_only, base, verdict('PASS'), verdict('PASS')))
        self.assertIsNotNone(form_sample(self.store, 'preference', 'feasibility-only', 'base',
                                         feasibility_only, base, verdict('PASS'), verdict('PASS')))

    def test_unexecuted_unknown_and_safe_stop_are_unresolved(self):
        self.candidate('high')
        self.candidate('low')
        high, low = self.score('high', 4), self.score('low', 2)
        for status in ('UNKNOWN', 'SAFE_STOP'):
            self.candidate('status-' + status.lower(), status=status)
            unresolved = self.score('status-' + status.lower(), 0)
            self.assertIsNone(form_sample(self.store, 'preference', 'high',
                                          'status-' + status.lower(), high, unresolved,
                                          verdict('PASS'), verdict('PASS')))
        self.candidate('unknown', unknown=True)
        unknown = self.score('unknown', 0)
        self.assertIsNone(form_sample(self.store, 'preference', 'high', 'unknown',
                                      high, unknown, verdict('PASS'), verdict('PASS')))
        self.candidate('withheld', raw_withheld=True)
        self.assertIsNone(form_sample(self.store, 'preference', 'high', 'withheld',
                                      high, high, verdict('PASS'), verdict('PASS')))
        for unexecuted in (
                dict(status='FAIL', executed=False, authority='independent_validator',
                     evidence_ref='fixture-verification:not-executed'),
                dict(status='PASS', executed=False, authority='independent_validator',
                     evidence_ref='fixture-verification:pass-not-executed'),
                dict(status='FAIL', executed=True, authority='role-assessor',
                     evidence_ref='fixture-verification:self')):
            self.assertIsNone(form_sample(self.store, 'preference', 'high', 'low',
                                          high, low, verdict('PASS'), unexecuted))

    def test_bounded_revision_replay_and_recovery(self):
        self.candidate('failed', extra=dict(
            decision_history={'primitive_steps': ['stale']},
            primitive_decisions={'stale': True},
            local_implementation={'stale': True},
            evaluation_input={'candidate_raw_ref': 'stale'}))
        calls = []

        def producer(visible, feedback):
            calls.append(visible)
            return dict(answer='fixed')
        def verifier(output):
            return verdict('FAIL' if output['answer'] == 'failed' else 'PASS')
        args = dict(feedback=dict(reason='public contract mismatch'), verifier=verifier,
                    producer=producer, max_revisions=1, budget=1, revision=1)
        attempt = revise_offline(self.store, 'failed', **args)
        self.assertEqual(revise_offline(self.store, 'failed', **args), attempt)
        self.assertEqual(len(calls), 1)
        fixed = attempt['candidate_id']
        child = self.store.get('raw', fixed)
        self.assertEqual(child['evaluation_input']['candidate_raw_ref'], child['raw_ref'])
        self.assertEqual(child['validation']['status'], 'VALID')
        self.assertIsNone(child['primitive_decisions'])
        self.assertIsNone(child['local_implementation'])
        self.assertNotEqual(child['decision_history'], {'primitive_steps': ['stale']})
        with self.assertRaises(ValueError):
            revise_offline(self.store, 'failed', **dict(args, revision=2))
        with self.assertRaises(ValueError):
            revise_offline(self.store, 'failed', **dict(args, feedback={'reason': 'other'}, budget=0))
        with self.assertRaises(ValueError):
            revise_offline(self.store, 'failed', **dict(args, max_revisions=4))
        with self.assertRaises(ValueError):
            revise_offline(self.store, 'failed', **dict(args, expires_at=10, now=10))
        with self.assertRaises(ValueError):
            revise_offline(self.store, 'failed', **dict(args, max_revisions=3,
                                                         budget=3, revision=2))
        sample = form_sample(self.store, 'recovery', fixed, 'failed',
                             self.score(fixed, 3), self.score('failed', 1),
                             verdict('PASS'), verdict('FAIL'), feedback=args['feedback'])
        self.assertIsNotNone(sample)
        self.assertFalse(sample['training_eligible'])
        self.assertEqual(sample['better']['candidate']['parent_refs'], ['failed'])

    def test_low_score_revision_claim_and_restart_controls(self):
        self.candidate('low')
        claim_counts = []

        def producer(visible, feedback):
            claim_counts.append(sum(
                row.get('kind') == 'role-revision-claim-4b'
                for row in self.store.records('raw')))
            return dict(answer='better')

        feedback = dict(reason='public low quality score')
        attempt = revise_offline(self.store, 'low', feedback=feedback,
                                 verifier=lambda output: verdict('PASS'),
                                 producer=producer, max_revisions=1,
                                 budget=1, revision=1)
        self.assertEqual(claim_counts, [1])
        self.assertEqual(attempt['verification_before']['status'], 'PASS')
        self.assertTrue(attempt['soft_evaluation'] is None)
        self.assertFalse(attempt['training_eligible'])
        with self.assertRaises(ValueError):
            revise_offline(self.store, 'low', feedback={}, verifier=lambda output: verdict('PASS'),
                           producer=producer, max_revisions=1, budget=1, revision=1)
        with self.assertRaises(ValueError):
            revise_offline(self.store, 'low', feedback=feedback,
                           verifier=lambda output: verdict('PASS'), producer=producer,
                           max_revisions=3, budget=3, revision=2)
        self.assertEqual(len(claim_counts), 1)

        self.candidate('self-verified')
        producer_calls = []

        def self_verifier(output):
            return dict(status='FAIL', executed=True, authority='role-assessor',
                        evidence_ref='self-report')

        with self.assertRaises(ValueError):
            revise_offline(self.store, 'self-verified', feedback=feedback,
                           verifier=self_verifier,
                           producer=lambda visible, fb: producer_calls.append(1) or dict(answer='x'),
                           max_revisions=1, budget=1, revision=1)
        self.assertEqual(producer_calls, [])

        self.candidate('crash')
        def broken_producer(visible, fb):
            producer_calls.append(1)
            raise RuntimeError('offline interruption')
        with self.assertRaises(RuntimeError):
            revise_offline(self.store, 'crash', feedback=feedback,
                           verifier=lambda output: verdict('FAIL'),
                           producer=broken_producer, max_revisions=1,
                           budget=1, revision=1)
        with self.assertRaises(ValueError):
            revise_offline(self.store, 'crash', feedback=feedback,
                           verifier=lambda output: verdict('FAIL'),
                           producer=broken_producer, max_revisions=1,
                           budget=1, revision=1)
        self.assertEqual(len(producer_calls), 1)
        claims = [row for row in self.store.records('raw')
                  if row.get('kind') == 'role-revision-claim-4b'
                  and row.get('parent_candidate_id') == 'crash']
        self.assertEqual([row['state'] for row in claims], ['IN_FLIGHT'])

        self.candidate('expired')
        with self.assertRaises(ValueError):
            revise_offline(self.store, 'expired', feedback=feedback,
                           verifier=lambda output: verdict('FAIL'),
                           producer=lambda visible, fb: dict(answer='x'),
                           max_revisions=1, budget=1, revision=1,
                           expires_at=100, now=100)

    def test_sample_requires_stored_candidate_evaluations_and_public_feedback(self):
        self.candidate('high')
        self.candidate('low')
        high, low = self.score('high', 4), self.score('low', 2)
        tampered = copy.deepcopy(high)
        tampered['quality_aggregate']['mean'] = 9
        with self.assertRaises(ValueError):
            form_sample(self.store, 'preference', 'high', 'low', tampered, low,
                        verdict('PASS'), verdict('PASS'))
        raw = self.candidate('raw-target')
        self.store.append('raw', 'not-a-candidate',
                          dict(raw, kind='not-a-candidate', candidate_id='not-a-candidate'))
        self.assertIsNone(form_sample(self.store, 'preference', 'high', 'not-a-candidate',
                                      high, low, verdict('PASS'), verdict('PASS')))
        with self.assertRaises(ValueError):
            form_sample(self.store, 'preference', 'high', 'low', high, low,
                        verdict('PASS'), verdict('PASS'),
                        feedback={'hidden_tests': ['secret']})


if __name__ == '__main__':
    unittest.main()
