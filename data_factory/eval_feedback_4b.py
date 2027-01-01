"""Opt-in, offline-safe role candidate evaluation and feedback records.

Soft ratings are supervision evidence, never an admission decision. Callers
provide an independent verifier and an explicit producer for revisions.
"""
from __future__ import annotations

import copy
import json

from .candidate_history import extract_candidate_history
from .common.schema import digest
from .common.storage import safe
from .teacher_tools import public

SCORING_FAILED = 'SCORING_FAILED'
SCORING_UNKNOWN = 'UNKNOWN'

DIMENSIONS = ('feasibility', 'complexity', 'memory', 'engineering', 'safety')
QUALITY = ('feasibility', 'complexity', 'memory', 'engineering', 'safety')
ALIGNMENT = ('contract', 'constraints', 'intent')
ALLOWED_INPUT = ('role', 'projection', 'role_definition', 'session_policy')
BLOCKED = frozenset((
    'hidden_tests', 'hidden_cases', 'hidden_obligations',
    'oracle', 'oracle_answer', 'oracle_cases', 'oracle_ref',
    'expected_results', 'expected_semantics',
    'reference', 'full_reference', 'reference_implementation',
    'answer_leak_terms', 'private_canary',
    'future_verification', 'verification', 'validation', 'validator_result',
    'recovery_sources_before_recovery',
    'admission', 'training_eligible',
))


def _reject_hidden(value):
    if isinstance(value, dict):
        if any(str(key).lower() in BLOCKED for key in value):
            raise ValueError('private or future evidence in evaluator input')
        for child in value.values():
            _reject_hidden(child)
    elif isinstance(value, list):
        for child in value:
            _reject_hidden(child)


def public_evaluation_input(call_input, candidate):
    """Allowlist the call input; reject hidden content even when nested."""
    if isinstance(candidate, str):
        try:
            candidate = json.loads(candidate)
        except ValueError as error:
            raise ValueError('candidate must contain JSON output') from error
    if not isinstance(call_input, dict) or not isinstance(candidate, dict):
        raise ValueError('call input and candidate required')
    projected = {key: copy.deepcopy(call_input[key]) for key in ALLOWED_INPUT
                 if key in call_input}
    if 'role' not in projected or 'projection' not in projected:
        raise ValueError('role and public projection required')
    _reject_hidden(projected)
    _reject_hidden(candidate)
    public(projected)
    public(candidate)
    safe(dict(input=projected, candidate=candidate))
    return dict(input=projected, candidate=copy.deepcopy(candidate))


def _ratings(values, names):
    if not isinstance(values, dict) or set(values) != set(names):
        raise ValueError('complete dimension ratings required')
    result = {}
    for name in names:
        row = values[name]
        if not isinstance(row, dict) or not (row.get('score') is None or
                type(row.get('score')) is int and 0 <= row['score'] <= 4):
            raise ValueError('rating must be UNKNOWN or integer 0..4')
        if row.get('score') is not None and (not row.get('evidence') or not row.get('reason')):
            raise ValueError('scored dimension requires public evidence and reason')
        if row.get('score') is not None and not str(row['evidence']).startswith('public:'):
            raise ValueError('rating evidence must be public')
        _reject_hidden(row)
        safe(row)
        result[name] = copy.deepcopy(row)
    return result


def _aggregate(ratings):
    known = [row['score'] for row in ratings.values() if row['score'] is not None]
    return dict(mean=(sum(known) / len(known) if known else None),
                known=len(known), total=len(ratings), rule='arithmetic_mean_known_0_to_4')


def _unknown_ratings(detail):
    text = str(detail or 'scoring failed')[:300]
    row = {'score': None, 'evidence': '', 'reason': 'scoring failed: ' + text}
    return ({name: copy.deepcopy(row) for name in QUALITY},
            {name: copy.deepcopy(row) for name in ALIGNMENT})


def _evaluation_record(*, row, visible, quality, alignment, work_item_id=None,
                       node_id=None, revision='initial', source_refs=(),
                       soft_evaluation_status='SCORED', scoring_failure=None):
    return dict(kind='role-soft-evaluation-4b', version='0.1',
                candidate_id=row.get('candidate_id'), run_id=row.get('run_id'),
                task_id=row.get('task_id'), role=row.get('role'),
                work_item_id=work_item_id,
                node_id=node_id, invocation_id=row.get('invocation_id'),
                parent_refs=copy.deepcopy(row.get('parent_refs') or []),
                revision=revision, source_refs=list(source_refs),
                public_input=visible['input'], candidate=visible['candidate'],
                quality=quality, alignment=alignment,
                quality_aggregate=_aggregate(quality),
                alignment_aggregate=_aggregate(alignment),
                teacher_generation=dict(candidate_ref=row.get('candidate_id'),
                                        raw_ref=row.get('raw_ref')),
                runtime_assembly=None, tool_observation=None,
                independent_verification=None,
                soft_evaluation_status=soft_evaluation_status,
                scoring_failure=copy.deepcopy(scoring_failure),
                admission=dict(status='NOT_ADMITTED', training_eligible=False),
                training_eligible=False)


def evaluate(store, candidate_id, assessor, *, work_item_id=None, node_id=None,
             revision='initial', source_refs=()):
    """Assessor receives only public call input and candidate output.

    A soft scorer can fail without invalidating the batch: an explicit
    ``UNKNOWN``/``SCORING_FAILED`` response is persisted with null scores and
    never forms a preference/optimization sample or changes admission.
    """
    row = store.get('raw', candidate_id)
    if not row or row.get('kind') != 'lw-decision-candidate':
        raise ValueError('4a candidate required')
    if row.get('raw_withheld') or not row.get('input_ref') or not row.get('raw_ref'):
        raise ValueError('candidate lacks public input or output')
    visible = public_evaluation_input(store.read(row['input_ref']),
                                      store.read(row['raw_ref']))
    if visible['input'].get('role') != row.get('role'):
        raise ValueError('candidate role does not match public input')
    rated = assessor(copy.deepcopy(visible))
    scoring_failure = None
    if (isinstance(rated, dict)
            and str(rated.get('status') or '').upper() == SCORING_UNKNOWN
            and str(rated.get('code') or '').upper() == SCORING_FAILED):
        scoring_failure = dict(
            code=SCORING_FAILED,
            detail=str(rated.get('detail') or 'scoring failed')[:300],
            attempts=copy.deepcopy(rated.get('attempts') or []))
        quality, alignment = _unknown_ratings(scoring_failure['detail'])
        soft_status = SCORING_UNKNOWN
    else:
        if not isinstance(rated, dict) or not {'quality', 'alignment'} <= set(rated):
            raise ValueError('quality and alignment required separately')
        quality = _ratings(rated['quality'], QUALITY)
        alignment = _ratings(rated['alignment'], ALIGNMENT)
        soft_status = ('SCORED' if any(
            rating['score'] is not None for rating in (*quality.values(), *alignment.values())
        ) else SCORING_UNKNOWN)
    evaluation = _evaluation_record(
        row=row, visible=visible, quality=quality, alignment=alignment,
        work_item_id=work_item_id, node_id=node_id, revision=revision,
        source_refs=source_refs, soft_evaluation_status=soft_status,
        scoring_failure=scoring_failure)
    record_id = 'role-evaluation:' + digest([candidate_id, revision, work_item_id])
    store.append('raw', record_id, evaluation)
    return evaluation


def record_scoring_failure(store, candidate_id, failure, *, work_item_id=None,
                           node_id=None, revision='initial', source_refs=()):
    """Persist an UNKNOWN/SCORING_FAILED evaluation for an isolated failure."""
    row = store.get('raw', candidate_id)
    if not row or row.get('kind') != 'lw-decision-candidate':
        raise ValueError('4a candidate required')
    if row.get('raw_withheld') or not row.get('input_ref') or not row.get('raw_ref'):
        raise ValueError('candidate lacks public input or output')
    visible = public_evaluation_input(store.read(row['input_ref']),
                                      store.read(row['raw_ref']))
    if visible['input'].get('role') != row.get('role'):
        raise ValueError('candidate role does not match public input')
    if isinstance(failure, dict):
        detail = str(failure.get('reason') or failure.get('detail') or failure)[:300]
        code = str(failure.get('code') or SCORING_FAILED)
    else:
        detail = str(failure)[:300]
        code = SCORING_FAILED
    scoring_failure = dict(code=code, detail=detail, attempts=[])
    quality, alignment = _unknown_ratings(detail)
    evaluation = _evaluation_record(
        row=row, visible=visible, quality=quality, alignment=alignment,
        work_item_id=work_item_id, node_id=node_id, revision=revision,
        source_refs=source_refs, soft_evaluation_status=SCORING_UNKNOWN,
        scoring_failure=scoring_failure)
    record_id = 'role-evaluation:' + digest([candidate_id, revision, work_item_id])
    store.append('raw', record_id, evaluation)
    return evaluation


def _candidate_value(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return copy.deepcopy(value)
    return copy.deepcopy(value)


def _verified(verdict, *, status):
    return (isinstance(verdict, dict) and verdict.get('status') == status
            and verdict.get('executed') is True
            and verdict.get('authority') == 'independent_validator'
            and bool(verdict.get('evidence_ref')))


def _evaluation_parts(evaluation, candidate_id):
    if not isinstance(evaluation, dict):
        raise ValueError('4b soft evaluation required')
    admission = evaluation.get('admission')
    if (evaluation.get('kind') != 'role-soft-evaluation-4b'
            or evaluation.get('candidate_id') != candidate_id
            or evaluation.get('training_eligible') is not False
            or not isinstance(admission, dict)
            or admission.get('status') != 'NOT_ADMITTED'
            or admission.get('training_eligible') is not False):
        raise ValueError('4b soft evaluation required')
    quality = _ratings(evaluation.get('quality'), QUALITY)
    alignment = _ratings(evaluation.get('alignment'), ALIGNMENT)
    q_aggregate, a_aggregate = _aggregate(quality), _aggregate(alignment)
    for name, expected in (('quality_aggregate', q_aggregate),
                           ('alignment_aggregate', a_aggregate)):
        actual = evaluation.get(name)
        if (not isinstance(actual, dict)
                or any(actual.get(key) != expected[key]
                       for key in ('mean', 'known', 'total', 'rule'))):
            raise ValueError(name + ' does not match dimension ratings')
    return quality, alignment, q_aggregate['mean'], a_aggregate['mean']


def _stored_evaluation(store, evaluation, candidate_id):
    parts = _evaluation_parts(evaluation, candidate_id)
    record_id = 'role-evaluation:' + digest([
        candidate_id, evaluation.get('revision'), evaluation.get('work_item_id')])
    if store.get('raw', record_id) != evaluation:
        raise ValueError('evaluation does not match stored 4b record')
    return parts


def _candidate_unresolved(row):
    validation = row.get('validation') if isinstance(row.get('validation'), dict) else {}
    return (row.get('kind') != 'lw-decision-candidate'
            or bool(row.get('raw_withheld'))
            or not row.get('input_ref') or not row.get('raw_ref')
            or validation.get('status') not in ('VALID', 'REJECTED')
            or validation.get('honest_unknown') is True)


def _sample(store, kind, better, worse, better_eval, worse_eval,
            better_verification, worse_verification, *, feedback=None):
    if (not isinstance(better_eval, dict)
            or better_eval.get('candidate_id') != better.get('candidate_id')):
        raise ValueError('better evaluation mismatch')
    if (not isinstance(worse_eval, dict)
            or worse_eval.get('candidate_id') != worse.get('candidate_id')):
        raise ValueError('worse evaluation mismatch')
    if (better.get('task_id') != worse.get('task_id')
            or better.get('role') != worse.get('role')
            or better.get('input_ref') != worse.get('input_ref')):
        raise ValueError('candidate context mismatch')
    bq_ratings, ba_ratings, bq, ba = _stored_evaluation(
        store, better_eval, better['candidate_id'])
    wq_ratings, wa_ratings, wq, wa = _stored_evaluation(
        store, worse_eval, worse['candidate_id'])
    if (better_eval.get('soft_evaluation_status', 'SCORED') != 'SCORED'
            or worse_eval.get('soft_evaluation_status', 'SCORED') != 'SCORED'):
        return None
    if (better_eval.get('task_id') != better.get('task_id')
            or worse_eval.get('task_id') != worse.get('task_id')):
        raise ValueError('evaluation task mismatch')
    if not _verified(better_verification, status='PASS'):
        return None
    if kind == 'recovery':
        if (bq is None and ba is None) or (wq is None and wa is None):
            return None
        if not _verified(worse_verification, status='FAIL') or not feedback:
            return None
        if worse['candidate_id'] not in better.get('parent_refs', []):
            return None
    elif kind in ('preference', 'optimization'):
        if not _verified(worse_verification, status='PASS'):
            return None
        if None in (bq, wq, ba, wa) or ba < wa or bq <= wq:
            return None
        if kind == 'optimization' and (any(
                ba_ratings[name]['score'] is None
                or wa_ratings[name]['score'] is None
                or ba_ratings[name]['score'] < wa_ratings[name]['score']
                for name in ALIGNMENT)
                or any(bq_ratings[name]['score'] is None
                       or wq_ratings[name]['score'] is None
                       or bq_ratings[name]['score'] < wq_ratings[name]['score']
                       for name in ('feasibility', 'safety'))):
            return None
        if kind == 'optimization' and not any(
                bq_ratings[name]['score'] is not None
                and wq_ratings[name]['score'] is not None
                and bq_ratings[name]['score'] > wq_ratings[name]['score']
                for name in ('complexity', 'memory', 'engineering')):
            return None
    else:
        raise ValueError('unknown sample kind')
    return dict(kind='role-' + kind + '-sample-4b',
                task_id=better['task_id'], role=better['role'],
                input_ref=better.get('input_ref'),
                better=dict(candidate=copy.deepcopy(better), evaluation=copy.deepcopy(better_eval),
                            verification=copy.deepcopy(better_verification)),
                worse=dict(candidate=copy.deepcopy(worse), evaluation=copy.deepcopy(worse_eval),
                           verification=copy.deepcopy(worse_verification)),
                feedback=copy.deepcopy(feedback),
                source_refs=[better['candidate_id'], worse['candidate_id']],
                admission=dict(status='NOT_ADMITTED', training_eligible=False),
                training_eligible=False)


def form_sample(store, kind, better_id, worse_id, better_eval, worse_eval,
                better_verification, worse_verification, *, feedback=None):
    better = store.get('raw', better_id)
    worse = store.get('raw', worse_id)
    if not better or not worse:
        return None
    if _candidate_unresolved(better) or _candidate_unresolved(worse):
        return None
    if feedback is not None:
        _reject_hidden(feedback)
        public(feedback)
    sample = _sample(store, kind, better, worse, better_eval, worse_eval,
                     better_verification, worse_verification, feedback=feedback)
    if sample is not None:
        safe(sample)
        store.append('raw', 'role-sample:' + digest([kind, better_id, worse_id]), sample)
    return sample


def revise_offline(store, candidate_id, *, feedback, verifier, producer,
                   max_revisions, budget, revision, expires_at=None, now=None):
    """One bounded revision from public feedback.

    A low soft score or an independent failure may trigger revision. Both
    pre- and post-revision independent verification are mandatory, and
    immutable attempt IDs make restart idempotent.
    """
    if type(max_revisions) is not int or not 0 < max_revisions <= 3:
        raise ValueError('max_revisions must be 1..3')
    if (type(budget) is not int or budget < 0
            or type(revision) is not int or not 1 <= revision <= max_revisions):
        raise ValueError('revision budget exhausted')
    if expires_at is not None and (now is None or now >= expires_at):
        raise ValueError('feedback expired')
    if not feedback:
        raise ValueError('public feedback required')
    _reject_hidden(feedback)
    public(feedback)
    parent = store.get('raw', candidate_id)
    if (not parent or parent.get('kind') != 'lw-decision-candidate'
            or parent.get('raw_withheld')
            or not parent.get('input_ref') or not parent.get('raw_ref')):
        raise ValueError('public 4a parent candidate required')
    attempt_id = 'role-revision:' + digest([candidate_id, revision, feedback])
    previous = store.get('raw', attempt_id)
    if previous:
        return previous
    claims = [row for row in store.records('raw')
              if row.get('kind') == 'role-revision-claim-4b'
              and row.get('parent_candidate_id') == candidate_id]
    if any(row['feedback_digest'] == digest(feedback) for row in claims):
        raise ValueError('duplicate feedback at another revision')
    if budget < 1 or len(claims) >= budget or revision != len(claims) + 1:
        raise ValueError('revision budget exhausted')
    visible = public_evaluation_input(store.read(parent['input_ref']),
                                      store.read(parent['raw_ref']))
    if visible['input'].get('role') != parent.get('role'):
        raise ValueError('parent role does not match public input')
    before = verifier(copy.deepcopy(visible['candidate']))
    if not (_verified(before, status='PASS') or _verified(before, status='FAIL')):
        raise ValueError('independent pre-verification required before revision')
    store.append('raw', attempt_id + ':claim', dict(
        kind='role-revision-claim-4b', parent_candidate_id=candidate_id,
        revision=revision, feedback_digest=digest(feedback),
        state='IN_FLIGHT', training_eligible=False))
    replacement = producer(copy.deepcopy(visible), copy.deepcopy(feedback))
    _reject_hidden(replacement)
    public(replacement)
    after = verifier(_candidate_value(replacement))
    if not (_verified(after, status='PASS') or _verified(after, status='FAIL')):
        raise ValueError('independent post-verification required')
    child_id = attempt_id + ':candidate'
    raw_ref = store.artifact(replacement)
    parsed = _candidate_value(replacement)
    if not isinstance(parsed, dict):
        parsed = None
    passed = after['status'] == 'PASS'
    verdict_after = dict(status='VALID' if passed else 'REJECTED',
                         independent_evidence_ref=after['evidence_ref'])
    role = parent.get('role')
    child = dict(parent, candidate_id=child_id, parent_refs=[candidate_id],
                 raw_ref=raw_ref, raw_output=copy.deepcopy(replacement),
                 validation=verdict_after,
                 evaluation_input=dict(
                     public_input_ref=parent['input_ref'],
                     candidate_raw_ref=raw_ref,
                     validator_result=copy.deepcopy(verdict_after),
                     private_evidence_included=False),
                 decision_history=(extract_candidate_history(role, parsed)
                                   if passed and parsed is not None else None),
                 primitive_decisions=(copy.deepcopy(parsed)
                                      if passed and role == 'L2' and parsed is not None else None),
                 local_implementation=(copy.deepcopy(parsed)
                                       if passed and role == 'L3' and parsed is not None else None),
                 selected=False, negative_control=False, revision=revision,
                 training_eligible=False,
                 evaluation=dict(status='UNSCORED'),
                 admission=dict(status='NOT_ADMITTED', training_eligible=False))
    store.append('raw', child_id, child)
    record = dict(kind='role-revision-attempt-4b', attempt_id=attempt_id,
                  parent_candidate_id=candidate_id, candidate_id=child_id,
                  task_id=parent['task_id'], role=role,
                  invocation_id=parent['invocation_id'],
                  revision=revision, feedback=copy.deepcopy(feedback),
                  public_input=visible['input'], teacher_generation=copy.deepcopy(replacement),
                  runtime_assembly=None, tool_observation=None,
                  verification_before=before, verification_after=after,
                  soft_evaluation=None, admission=dict(status='NOT_ADMITTED',
                                                       training_eligible=False),
                  budget_spent=1, training_eligible=False)
    store.append('raw', attempt_id, record)
    return record
