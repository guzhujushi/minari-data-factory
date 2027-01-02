"""Offline/MockTransport rehearsal entry for the comprehensive trial-7 manifest.

The runner composes existing entries only:

* ``teacher_batch.run_batch`` -> lw/0.1-D lane (baseline + trial10 + multi-candidate);
* ``layered_harness.LayeredRuntime`` -> independent L0--L3 role tasks;
* ``real_repo_teacher.run_real_repo_teacher`` -> real-repo completion + FIM four conditions;
* ``eval_feedback_4b`` -> soft scoring and preference/optimization samples;
* ``eight_views`` + ``layered_admission`` + ``training_consumption`` -> closed loop.

It accepts an injected producer (real school client later, after digest approval,
or an ``httpx.MockTransport`` client in rehearsal) and never creates a live
client itself.  All records stay ``training_eligible=False``.
"""
from __future__ import annotations

import copy
import json
import tempfile
import time
from pathlib import Path

from . import eval_feedback_4b as feedback4b
from . import eight_views
from . import layered_admission
from . import layered_harness as layered
from . import lightweight as lw
from . import l2_ablation as ablation
from . import l2_ndt_experiment as ndt
from . import lw_d_batch as lwb
from . import real_repo_fim as fim
from . import real_repo_teacher as real_teacher
from . import teacher_batch
from . import training_consumption
from . import trial7_manifest as t7
from .common.schema import ROOT, canonical, digest
from .common.storage import Store, safe
from .lw_d_role_worker import record_role_decision_candidate
from .trace_ledger import TraceLedger
from .teacher_tools import public


class Trial7PostBudget(ablation.AblationBudget):
    """Post-stage budget that also accounts the independent L0 role call."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.l0_initial = 0

    def consume(self, *, kind, role_id=None):
        if kind == 'initial' and role_id == 'L0':
            if self.remaining() <= 0:
                raise ablation.base.CallCapReached()
            self.l0_initial += 1
            self.total += 1
            if self.shared is not None:
                self.shared.consume(self.arm)
            return
        return super().consume(kind=kind, role_id=role_id)

    def snapshot(self):
        snapshot = super().snapshot()
        snapshot['initial_by_role']['L0'] = self.l0_initial
        snapshot['initial_calls'] = sum(snapshot['initial_by_role'].values())
        return snapshot

SCORING_NODE_PREFIX = 'trial7-scoring:'
SCORING_FAILURE_CODE = 'SCORING_FAILED'
SCORING_MAX_FORMAT_RETRIES = 1
SCORING_SYSTEM_PROMPT = (
    'You are an independent soft evaluator. Read only the public task input and '
    'one candidate output. Return one JSON object with quality and alignment '
    'ratings; scores are 0..4 (4 best) or null when evidence is insufficient. '
    'Every non-null score must cite public evidence with a "public:" prefix. '
    'Do not use hidden tests, oracle answers or prior verification results.')


def _ratings_schema():
    rating = {
        'type': 'object',
        'additionalProperties': False,
        'required': ['score', 'evidence', 'reason'],
        'properties': {
            'score': {'type': ['integer', 'null'], 'minimum': 0, 'maximum': 4},
            'evidence': {'type': 'string'},
            'reason': {'type': 'string'},
        },
    }
    def group(names):
        return {
            'type': 'object',
            'additionalProperties': False,
            'required': list(names),
            'properties': {name: copy.deepcopy(rating) for name in names},
        }
    return {
        'type': 'object',
        'additionalProperties': False,
        'required': ['quality', 'alignment'],
        'properties': {
            'quality': group(feedback4b.QUALITY),
            'alignment': group(feedback4b.ALIGNMENT),
        },
    }


def _safe_scoring_detail(value, limit=300):
    text = str(value or 'scoring failed')
    try:
        public(text)
        safe(text)
    except Exception:
        return 'sensitive diagnostic withheld'
    return text[:limit]


def _save_scoring_response(store, raw_content):
    if store is None:
        return None
    try:
        return store.artifact({'scoring_response': raw_content})
    except Exception:
        try:
            return store.artifact({
                'scoring_response_saved': False,
                'scoring_response_digest': digest(raw_content)
                if isinstance(raw_content, (dict, list, str)) else None,
            })
        except Exception:
            return None


def _validate_scoring_response(payload):
    """Decode one model response and validate only the two soft-score groups."""
    if isinstance(payload, dict):
        raw_content = payload.get('data')
        if raw_content is None and 'content' in payload:
            raw_content = payload['content']
    else:
        raw_content = payload
    if isinstance(raw_content, str):
        try:
            parsed = json.loads(raw_content)
        except ValueError as error:
            raise ValueError('scoring response is not valid JSON: ' + type(error).__name__) from None
    elif isinstance(raw_content, dict):
        parsed = copy.deepcopy(raw_content)
    else:
        raise ValueError('scoring response must be a JSON object')
    if not isinstance(parsed, dict):
        raise ValueError('scoring response must be a JSON object')
    missing = [name for name in ('quality', 'alignment') if name not in parsed]
    if missing:
        raise ValueError('scoring response missing top-level field(s): ' + ','.join(missing))
    extra = sorted(set(parsed) - {'quality', 'alignment'})
    quality = feedback4b._ratings(parsed['quality'], feedback4b.QUALITY)
    alignment = feedback4b._ratings(parsed['alignment'], feedback4b.ALIGNMENT)
    return {'quality': quality, 'alignment': alignment}, raw_content, extra


class SchoolSoftAssessor:
    """Assessor adapter that reuses the school NDTRoleProducer HTTP path.

    It sends the public evaluation input and one candidate after the existing
    4b public projection.  A malformed scoring response is retried within a
    bounded format-retry budget; each attempt is saved and settled in the trace
    ledger.  Exhausted/failed scoring returns an explicit UNKNOWN/SCORING_FAILED
    value instead of raising into the surrounding batch.
    """

    def __init__(self, producer, *, store=None, run_id='trial7',
                 max_format_retries=SCORING_MAX_FORMAT_RETRIES,
                 starting_call_index=0):
        if (type(max_format_retries) is not int or max_format_retries < 0
                or max_format_retries > 2):
            raise ValueError('max_format_retries must be an integer in 0..2')
        if type(starting_call_index) is not int or starting_call_index < 0:
            raise ValueError('starting_call_index must be a nonnegative integer')
        self.producer = producer
        self.store = store
        self.run_id = str(run_id)
        self.max_format_retries = max_format_retries
        self.calls = 0
        self.completed_calls = 0
        self.failed_candidates = 0
        self.attempts = 0
        self.replayed_attempts = 0
        self.failures = []
        self.records = []
        self.attempt_records = []
        self.budget_exhausted = False
        self.stop_reason = None
        self._next_call_index = starting_call_index
        self.ledger = TraceLedger(store) if store is not None else None

    def _budget_remaining(self):
        budget = getattr(self.producer, 'budget', None)
        if budget is None or not hasattr(budget, 'remaining'):
            return None
        try:
            return int(budget.remaining())
        except Exception:
            return None

    def _append_attempt(self, record):
        self.attempt_records.append(copy.deepcopy(record))
        if self.store is None:
            return None
        record_id = 'trial7-scoring-attempt:' + digest([
            self.run_id, record.get('node_id'), record.get('attempt'),
            record.get('response_status'), record.get('raw_response_ref'),
            record.get('validation_reason'), record.get('trace_call_key'),
        ])
        self.store.append('raw', record_id, record)
        return record_id

    def _failure(self, detail, attempt_levels):
        return {
            'status': 'UNKNOWN',
            'code': SCORING_FAILURE_CODE,
            'detail': _safe_scoring_detail(detail),
            'attempts': copy.deepcopy(attempt_levels),
        }

    def __call__(self, visible):
        attempt_levels = []
        try:
            public_visible = feedback4b.public_evaluation_input(
                visible.get('input') or {}, visible.get('candidate'))
        except Exception as error:
            self.failed_candidates += 1
            detail = _safe_scoring_detail(error)
            self.failures.append({'candidate_digest': None, 'detail': detail})
            return self._failure(detail, attempt_levels)

        call_index = self._next_call_index
        node_id = SCORING_NODE_PREFIX + digest(
            [self.run_id, call_index, public_visible])
        candidate_digest = digest(public_visible.get('candidate'))
        input_digest = digest(public_visible.get('input'))
        issued = False
        last_detail = 'scoring failed'
        max_attempts = 1 + self.max_format_retries

        for attempt_number in range(1, max_attempts + 1):
            if self._budget_remaining() == 0:
                self.budget_exhausted = True
                last_detail = 'budget exhausted before scoring call'
                break
            retry_note = None
            if attempt_number > 1:
                retry_note = (
                    'The previous scoring response was rejected by the local '
                    'format validator: ' + last_detail + '. Return one JSON object '
                    'with quality and alignment objects only.')
            prompt = SCORING_SYSTEM_PROMPT
            if retry_note:
                prompt += '\n' + retry_note
            request = dict(
                version=layered.LAYERED_VERSION,
                role=layered.role_definition('L1'),
                projection=dict(
                    node_id=node_id,
                    task=('Score one public candidate on quality and alignment. '
                          'Return JSON only; use public evidence citations.'),
                    constraints=['public input and candidate only',
                                 'scores 0..4 or null',
                                 'never use hidden tests or oracles'],
                    context=canonical(public_visible),
                ),
                session_policy=dict(stateless=True, single_role=False,
                                    conversation_history=False,
                                    cross_layer_transport='runtime-structured-message'),
                response_schema=_ratings_schema(),
                system_prompt=prompt,
            )
            provider = getattr(self.producer, 'provider', None)
            model = getattr(self.producer, 'model', None)
            started_at = None
            started_monotonic = time.monotonic()
            ledger_key = None
            replayed = False
            claimed_call = None
            if self.ledger is not None:
                from .trace_ledger import utc_now
                started_at = utc_now()
                claimed = self.ledger.claim(
                    run_id=self.run_id, task_id=node_id, layer='L1',
                    attempt=attempt_number, call_kind='scoring',
                    provider=provider or 'UNKNOWN', model=model or 'UNKNOWN',
                    transport=('http' if getattr(self.producer, 'mode', None) == 'real'
                               else 'http_fixture'),
                    started_at=started_at)
                ledger_key = claimed['key']
                if claimed['state'] == 'completed':
                    replayed = True
                    claimed_call = claimed['call']
                elif claimed['state'] == 'in_flight':
                    detail = 'in-flight scoring trace claim blocks duplicate call'
                    self.budget_exhausted = True
                    last_detail = detail
                    break

            payload = None
            error = None
            raw_content = None
            try:
                if replayed:
                    raw_ref = (claimed_call or {}).get('raw_ref')
                    existing = self.store.read(raw_ref) if raw_ref and self.store else None
                    response_ref = (existing or {}).get('raw_response_ref')
                    saved = (self.store.read(response_ref)
                             if response_ref and self.store else None)
                    if (not isinstance(existing, dict)
                            or (isinstance(saved, dict) and 'scoring_response' not in saved
                                and 'raw_response' not in existing)):
                        raise ValueError('replayed scoring trace lacks saved raw response')
                    raw_content = (saved.get('scoring_response')
                                   if isinstance(saved, dict)
                                   and 'scoring_response' in saved
                                   else existing.get('raw_response'))
                    payload = {
                        'data': raw_content,
                        'usage': copy.deepcopy(existing.get('usage')),
                        'transport': existing.get('transport'),
                        'model': existing.get('model'),
                        'model_version': existing.get('model_version'),
                        'sampling': copy.deepcopy(existing.get('sampling')),
                        'provider': existing.get('provider') or provider,
                    }
                    self.replayed_attempts += 1
                else:
                    payload = self.producer.propose(request)
                    if isinstance(payload, dict):
                        raw_content = payload.get('data')
                        if raw_content is None and 'content' in payload:
                            raw_content = payload.get('content')
                    else:
                        raw_content = payload
                    self.attempts += 1
                    issued = True
            except Exception as caught:
                error = caught
                if type(caught).__name__ == 'CallCapReached':
                    self.budget_exhausted = True
                    if self.ledger is not None and ledger_key is not None:
                        try:
                            self.ledger.abandon(ledger_key)
                        except Exception:
                            pass
                    last_detail = 'budget exhausted before scoring call'
                    break
                self.attempts += 1
                issued = True
                detail = _safe_scoring_detail(caught)
                last_detail = detail
                http_status = getattr(caught, 'status_code', None)
                if (http_status in (402, 429)
                        or getattr(caught, 'kind', None) in {
                            'payment_required', 'rate_limit'}):
                    self.budget_exhausted = True
                    self.stop_reason = ('provider HTTP ' + str(http_status)
                                        if http_status in (402, 429)
                                        else str(getattr(caught, 'kind', None)))
                response_ref = _save_scoring_response(self.store, detail)
                attempt_record = dict(
                    kind='trial7-scoring-attempt', version=t7.VERSION,
                    run_id=self.run_id, call_index=call_index,
                    attempt=attempt_number, node_id=node_id,
                    provider=provider, model=model,
                    candidate_digest=candidate_digest, input_digest=input_digest,
                    response_status='SCORING_FAILED',
                    failure_code=SCORING_FAILURE_CODE,
                    http_status=http_status,
                    validation_reason=detail,
                    raw_response_ref=response_ref,
                    trace_call_key=ledger_key,
                    training_eligible=False,
                )
                attempt_ref = self._append_attempt(attempt_record)
                attempt_levels.append(dict(
                    attempt=attempt_number, status='SCORING_FAILED',
                    failure_code=SCORING_FAILURE_CODE, reason=detail,
                    http_status=http_status,
                    attempt_ref=attempt_ref, trace_call_key=ledger_key))
                if self.ledger is not None and ledger_key is not None:
                    try:
                        self.ledger.finish(
                            ledger_key, status='SCORING_FAILED', completed=True,
                            provider=provider or 'UNKNOWN', model=model or 'UNKNOWN',
                            usage=None, prompt_text=canonical(request.get('projection')),
                            completion_text='', transport='scoring-error',
                            raw=attempt_record, error=caught, outcome='UNKNOWN',
                            started_at=started_at,
                            duration_ms=int((time.monotonic() - started_monotonic) * 1000))
                    except Exception:
                        pass
                break

            response_ref = _save_scoring_response(self.store, raw_content)
            payload_model = (payload.get('model') if isinstance(payload, dict) else None)
            payload_provider = (payload.get('provider') if isinstance(payload, dict) else None)
            usage = copy.deepcopy(payload.get('usage') if isinstance(payload, dict) else None)
            transport = (payload.get('transport') if isinstance(payload, dict) else None)
            model_version = (payload.get('model_version') if isinstance(payload, dict) else None)
            sampling = copy.deepcopy(payload.get('sampling') if isinstance(payload, dict) else None)
            try:
                normalized, decoded, extra = _validate_scoring_response(payload)
                detail = None
            except Exception as caught:
                normalized = None
                decoded = raw_content
                extra = []
                detail = _safe_scoring_detail(caught)
                last_detail = detail

            attempt_record = dict(
                kind='trial7-scoring-attempt', version=t7.VERSION,
                run_id=self.run_id, call_index=call_index,
                attempt=attempt_number, node_id=node_id,
                provider=payload_provider or provider,
                model=payload_model or model,
                model_version=model_version,
                sampling=copy.deepcopy(sampling),
                usage=copy.deepcopy(usage),
                transport=transport,
                candidate_digest=candidate_digest, input_digest=input_digest,
                response_status='ACCEPTED' if normalized is not None else 'SCORING_FAILED',
                failure_code=None if normalized is not None else SCORING_FAILURE_CODE,
                validation_reason=detail,
                raw_response_ref=response_ref,
                raw_response=copy.deepcopy(decoded) if normalized is not None
                and self.store is None else None,
                extra_top_level_keys=extra,
                trace_call_key=ledger_key,
                replayed=replayed,
                training_eligible=False,
            )
            attempt_ref = self._append_attempt(attempt_record)
            attempt_levels.append(dict(
                attempt=attempt_number,
                status='ACCEPTED' if normalized is not None else 'SCORING_FAILED',
                attempt_ref=attempt_ref, trace_call_key=ledger_key,
                reason=detail))

            if normalized is not None:
                if self.ledger is not None and ledger_key is not None and not replayed:
                    try:
                        self.ledger.finish(
                            ledger_key, status='ACCEPTED', completed=True,
                            provider=payload_provider or provider or 'UNKNOWN',
                            model=payload_model or model or 'UNKNOWN',
                            usage=usage, prompt_text=canonical(request.get('projection')),
                            completion_text=canonical(decoded),
                            transport=transport or 'http', raw=attempt_record,
                            result=normalized, outcome='SCORED',
                            started_at=started_at,
                            duration_ms=int((time.monotonic() - started_monotonic) * 1000),
                            sampling=sampling, model_version=model_version,
                            model_version_source=('provider_response' if model_version else None))
                    except Exception:
                        pass
                self.calls += 1
                self.completed_calls += 1
                self._next_call_index = call_index + 1
                record = dict(
                    kind='trial7-scoring-call', version=t7.VERSION,
                    run_id=self.run_id, call_index=call_index + 1,
                    node_id=node_id, attempts=attempt_number,
                    attempt_refs=[row.get('attempt_ref') for row in attempt_levels],
                    raw_response_ref=response_ref,
                    provider=payload_provider or provider,
                    model=payload_model or model,
                    model_version=model_version,
                    sampling=sampling,
                    usage=usage,
                    transport=transport,
                    candidate_digest=candidate_digest,
                    input_digest=input_digest,
                    training_eligible=False,
                )
                self.records.append(record)
                if self.store is not None:
                    record_id = 'trial7-scoring-call:' + digest(
                        [self.run_id, self.calls, node_id])
                    self.store.append('raw', record_id, record)
                return normalized

            if self.ledger is not None and ledger_key is not None and not replayed:
                try:
                    self.ledger.finish(
                        ledger_key, status='SCORING_FAILED', completed=True,
                        provider=payload_provider or provider or 'UNKNOWN',
                        model=payload_model or model or 'UNKNOWN',
                        usage=usage, prompt_text=canonical(request.get('projection')),
                        completion_text=canonical(decoded) if isinstance(decoded, (dict, list, str)) else '',
                        transport=transport or 'http', raw=attempt_record,
                        error=ValueError(detail or 'scoring format failed'),
                        outcome='UNKNOWN', started_at=started_at,
                        duration_ms=int((time.monotonic() - started_monotonic) * 1000),
                        sampling=sampling, model_version=model_version,
                        model_version_source=('provider_response' if model_version else None))
                except Exception:
                    pass
            self.failures.append(dict(
                candidate_digest=candidate_digest, attempt=attempt_number,
                detail=detail, attempt_ref=attempt_ref,
                trace_call_key=ledger_key))
            if attempt_number >= max_attempts:
                break

        if issued:
            self._next_call_index = call_index + 1
        self.failed_candidates += 1
        return self._failure(last_detail, attempt_levels)


def _read_role_tasks(vault, manifest):
    rows = {row['id']: row for row in
            manifest['task_families']['independent_roles']['tasks']}
    tasks = []
    for task_id in manifest['stages']['independent_roles']['task_ids']:
        row = rows[task_id]
        task = vault.read(row['evaluator_ref'])
        public_digest = digest({k: task[k] for k in
                                ('id', 'role', 'view', 'description', 'projection')})
        if public_digest != row['task_digest']:
            raise ValueError('role task digest mismatch: ' + task_id)
        tasks.append(task)
    return tasks


def _read_real_repo_bundle(vault, manifest):
    rows = manifest['task_families']['real_repo']['tasks']
    tasks = []
    oracles = {}
    for row in sorted(rows, key=lambda item: item['id']):
        record = vault.read(row['evaluator_ref'])
        if (not isinstance(record, dict)
                or record.get('training_eligible') is not False
                or (record.get('task') or {}).get('task_id') != row['id']):
            raise ValueError('invalid private real-repo evaluator record: ' + row['id'])
        task = copy.deepcopy(record['task'])
        if digest(task) != row['task_digest']:
            raise ValueError('real-repo task digest mismatch: ' + row['id'])
        tasks.append(task)
        oracles[task['task_id']] = copy.deepcopy(record['oracle'])
    public_bundle = dict(
        schema_version=real_teacher.TASK_BUNDLE_SCHEMA,
        tasks=sorted(copy.deepcopy(tasks), key=lambda item: item['task_id']),
        training_eligible=False,
    )
    if digest(public_bundle) != manifest['task_families']['real_repo']['bundle_digest']:
        raise ValueError('real-repo task bundle digest mismatch')
    return dict(
        schema_version=real_teacher.TASK_BUNDLE_SCHEMA,
        tasks=tasks,
        private_oracles=oracles,
        training_eligible=False,
        formal_admission='unchanged',
    )


def _validate_manifest_structure(manifest):
    if not isinstance(manifest, dict) or manifest.get('version') != t7.MANIFEST_VERSION:
        raise ValueError('unsupported trial7 manifest')
    if manifest.get('training_eligible') is not False:
        raise ValueError('trial7 manifest must keep training_eligible=false')
    if manifest.get('formal_export_allowed') is not False:
        raise ValueError('trial7 manifest must keep formal export closed')
    lw_manifest = manifest['task_families']['lw_d']['manifest']
    if digest(lw_manifest) != manifest['stages']['lw_d']['manifest_digest']:
        raise ValueError('embedded lw-d manifest digest mismatch')
    if digest(manifest['task_families']['independent_roles']['tasks']) != \
            manifest['task_families']['independent_roles']['digest']:
        raise ValueError('independent-role task digest mismatch')
    return lw_manifest


def _guard_teacher(teacher, repair_teacher, *, store, manifest, approved_manifests,
                   fixture_transport, transcripts):
    manifest_digest = digest(manifest)
    if manifest_digest not in tuple(approved_manifests):
        raise ValueError(
            'trial7 manifest digest is not approved; no model call is allowed')
    expected = manifest['model_guard']['expected_school_model']
    if type(teacher) is not ndt.NDTRoleProducer:
        raise ValueError('trial7 requires an NDTRoleProducer school client')
    if (teacher.provider != 'university'
            or teacher.view != lw.LIGHTWEIGHT_VIEW
            or teacher.configured is not True
            or teacher.model != expected
            or teacher.store is None
            or teacher.store.root != store.root
            or transcripts is not None):
        raise ValueError('school client identity or store guard failed')
    mode = getattr(teacher, 'mode', None)
    if mode == 'real':
        if getattr(teacher, 'env_status', {}).get('status') != 'READY':
            raise ValueError('school provider environment is not READY')
        if repair_teacher is not None:
            if (type(repair_teacher) is not ndt.NDTRoleProducer
                    or repair_teacher.provider != 'deepseek'
                    or repair_teacher.view != lw.LIGHTWEIGHT_VIEW
                    or repair_teacher.mode != 'real'
                    or repair_teacher.store is None
                    or repair_teacher.store.root != store.root):
                raise ValueError('repair teacher must be a same-Store real DeepSeek client')
        return 'school-live'
    if mode == 'synthetic-fixture':
        if not fixture_transport:
            raise ValueError('synthetic school client requires fixture_transport=True')
        if repair_teacher is not None:
            if (type(repair_teacher) is not ndt.NDTRoleProducer
                    or repair_teacher.provider != 'deepseek'
                    or repair_teacher.view != lw.LIGHTWEIGHT_VIEW
                    or repair_teacher.mode != 'synthetic-fixture'
                    or repair_teacher.store is None
                    or repair_teacher.store.root != store.root):
                raise ValueError('fixture repair teacher must be a same-Store mock DeepSeek client')
        return 'offline-mocktransport'
    raise ValueError('unsupported school client mode')


def _scan_all_records_for_eligible_true(store):
    hits = []
    for row in store.records('raw'):
        if isinstance(row, dict) and row.get('training_eligible') is True:
            hits.append(row.get('kind'))
    return hits


def _independent_role_schema(task, projection):
    """Return the role schema narrowed to the expected terminal kind for L0 tasks."""
    role = task['role']
    view = task['view']
    schema = layered.role_output_schema(role, projection=projection, view=view)
    if role == 'L0':
        expected = {
            'l0_reply_check': 'l0_reply',
            'l0_delivery_check': 'l0_final_delivery',
        }.get((task.get('verification') or {}).get('kind'))
        if expected:
            branches = [
                branch for branch in schema.get('oneOf') or []
                if ((branch.get('properties') or {}).get('kind') or {}).get('const') == expected
            ]
            if branches:
                schema = copy.deepcopy(schema)
                schema['oneOf'] = branches
    return schema


def _run_independent_roles(store, teacher, manifest, tasks, *, run_id, invocation_suffix='a1', attempt=1):
    results = []
    primitive_outcomes = []
    versions, _ = lwb._current_view_versions()
    teacher.configure_decision_sampling({})
    for task in tasks:
        task_id, role = task['id'], task['role']
        view = task['view']
        projection = copy.deepcopy(task['projection'])
        leak = lwb._scan_texts(task, {
            'projection': canonical(projection),
            'description': task['description'],
        })
        if not leak['clean']:
            results.append(dict(task_id=task_id, role=role, status='ISOLATED',
                                leak=leak, training_eligible=False))
            continue
        runtime = layered.LayeredRuntime(
            teacher, store=store, run_id=run_id, view=view,
            routing_mode='evidence', repair_adapter=False, versions=versions)
        schema = _independent_role_schema(task, projection)
        expected_l0_kind = ({
            'l0_reply_check': 'l0_reply',
            'l0_delivery_check': 'l0_final_delivery',
        }.get((task.get('verification') or {}).get('kind'))
            if role == 'L0' else None)

        def validator(value, _role=role, _proj=projection, _view=view,
                      _expected_l0_kind=expected_l0_kind):
            output = layered.validate_role_output(
                _role, value, projection=_proj, view=_view)
            if (_role == 'L0' and _expected_l0_kind is not None
                    and isinstance(output, dict)
                    and output.get('kind') != _expected_l0_kind):
                raise layered.LayeredSchemaError(
                    'L0', 'single-turn independent task requires ' + _expected_l0_kind)
            return output

        invocation_id = 'trial7-role:%s:%s:%s' % (task_id, role, invocation_suffix)
        try:
            message = runtime.invoke(
                role, projection, trajectory_id='trial7-role:' + task_id,
                invocation_id=invocation_id, run_id=run_id, task_id=task_id,
                attempt=attempt, call_kind='original', response_schema=schema,
                validator=validator)
            value = message.get('content')
            verification = t7.verify_role_task(task, value, store=store)
        except Exception as error:
            http_status = getattr(error, 'status_code', None)
            error_kind = getattr(error, 'kind', None)
            provider_stop = (
                http_status in (402, 429)
                or error_kind in {'payment_required', 'rate_limit'})
            stop_reason = None
            if provider_stop:
                stop_reason = ('provider HTTP ' + str(http_status)
                               if http_status in (402, 429) else str(error_kind))
            results.append(dict(
                task_id=task_id, role=role,
                status='STOPPED' if provider_stop else 'FAILED',
                error_type=type(error).__name__,
                http_status=http_status,
                stop_reason=stop_reason,
                reason=str(error)[:300], leak_clean=True,
                training_eligible=False))
            if provider_stop:
                break
            continue
        ledger_key = runtime.ledger.idempotency_key(
            run_id, task_id, role, attempt, 'original')
        ledger_row = runtime.ledger.get(ledger_key) or {}
        candidate_id = 'trial7-role-candidate:' + digest([run_id, task_id, role, invocation_suffix])
        view_ref, _summary = record_role_decision_candidate(
            store, run_id=run_id, task_id=task_id, role=role,
            invocation_id=invocation_id, call_kind='original', attempt=attempt,
            projection=projection, projection_ref=store.artifact(projection),
            message=message,
            raw_ref=(ledger_row.get('raw_ref') or store.artifact(value)),
            ledger_row=dict(ledger_row, selected_candidate_id=candidate_id,
                            candidate_count=1),
            source_refs=task.get('source_refs') or [],
            check_refs=[verification.get('verification_ref')
                        or verification.get('evidence_ref')],
            versions=runtime.trajectory.view_versions({}),
            model_generated=True,
            transport=message.get('transport'),
            provider=ledger_row.get('provider') or getattr(teacher, 'provider', None),
            model=ledger_row.get('model') or getattr(teacher, 'model', None),
            purpose='candidate_training')
        staged = []
        if verification.get('status') == 'PASS' and task.get('role') == 'L2' \
                and task.get('verification', {}).get('kind') == 'l2_primitive_plan_check':
            staged = t7.stage_primitive_proposal(
                store, task, value, scope=run_id,
                occurrence_id=task_id + ':a1',
                trajectory_id='trial7-role:' + task_id)
            for outcome in staged:
                if (outcome.get('available_for_bind') is not False
                        or outcome.get('installed') is not False
                        or outcome.get('approval') != 'pending'):
                    raise ValueError('primitive proposal must stay pending/unbound')
                primitive_outcomes.append(copy.deepcopy(outcome))
        results.append(dict(
            task_id=task_id,
            role=role,
            status=verification.get('status'),
            checks=copy.deepcopy(verification.get('checks') or {}),
            verification_ref=verification.get('verification_ref'),
            candidate_id=candidate_id,
            view_ref=view_ref,
            primitive_outcomes=copy.deepcopy(staged),
            leak_clean=True,
            training_eligible=False,
        ))
    return dict(results=results, primitive_outcomes=primitive_outcomes)


def _find_candidate_rows(store, *, run_id, task_id, role, call_kind=None):
    rows = []
    for row in store.records('raw'):
        if not isinstance(row, dict) or row.get('kind') != 'lw-decision-candidate':
            continue
        if (str(row.get('run_id')) != str(run_id)
                or row.get('task_id') != task_id
                or row.get('role') != role):
            continue
        if call_kind is not None and row.get('call_kind') != call_kind:
            continue
        if (row.get('validation') or {}).get('status') != 'VALID':
            continue
        rows.append(row)
    rows.sort(key=lambda row: (int(row.get('choice_index') or 0),
                               str(row.get('candidate_id') or '')))
    return rows


def _real_repo_verification(store, candidate_id):
    for row in store.records('raw'):
        if (isinstance(row, dict)
                and row.get('kind') == 'real-repo-independent-verification'
                and row.get('candidate_id') == candidate_id):
            return dict(
                status=row.get('status'), executed=row.get('executed'),
                authority=row.get('authority'),
                evidence_ref=row.get('evidence_ref'),
                task_id=row.get('task_id'), role=row.get('role'),
                candidate_id=row.get('candidate_id'),
                checks=copy.deepcopy(row.get('checks') or {}),
            )
    return None


def _evaluation_summary(row, evaluation, *, reused=False):
    status = evaluation.get('soft_evaluation_status') or 'SCORED'
    failure = evaluation.get('scoring_failure') or {}
    return dict(
        candidate_id=row['candidate_id'],
        task_id=row['task_id'],
        role=row.get('role'),
        status=status,
        failure_code=(failure.get('code') if status == 'UNKNOWN' else None),
        failure_reason=(failure.get('detail') if status == 'UNKNOWN' else None),
        quality_mean=(evaluation.get('quality_aggregate') or {}).get('mean'),
        alignment_mean=(evaluation.get('alignment_aggregate') or {}).get('mean'),
        evaluation_ref='role-evaluation:' + digest([
            row['candidate_id'], 'trial7-initial',
            'trial7-scoring:%s:%s' % (row['task_id'], row.get('role'))]),
        reused=bool(reused),
        training_eligible=False,
    )


def _run_scoring_feedback(store, teacher, manifest, *, run_id, assessor=None,
                          skip_existing=False, selected_candidate_ids=None,
                          max_candidates=None):
    assessor = assessor or SchoolSoftAssessor(teacher, store=store, run_id=run_id)
    selected = (set(selected_candidate_ids)
                if selected_candidate_ids is not None else None)
    if max_candidates is not None and (type(max_candidates) is not int or max_candidates < 0):
        raise ValueError('max_candidates must be a nonnegative integer')
    evaluations = []
    samples = []
    processed = 0
    reused_evaluations = 0
    unprocessed = 0
    stopped = False
    for entry in manifest['stages']['scoring_feedback']['candidates']:
        selector = entry['selector']
        source = selector.get('source')
        if source == 'lw_d_multi':
            rows = _find_candidate_rows(
                store, run_id=run_id, task_id=selector['task_id'],
                role=selector['role'], call_kind=selector.get('call_kind'))
        elif source == 'real_repo':
            rows = _find_candidate_rows(
                store, run_id=run_id, task_id=selector['task_id'],
                role=selector.get('role'), call_kind='original')
        else:
            raise ValueError('unknown scoring selector source: ' + str(source))
        if selected is not None:
            rows = [row for row in rows if row['candidate_id'] in selected]
        candidate_evals = []
        for row in rows[:int(entry.get('expected_candidates') or len(rows))]:
            work_item_id = 'trial7-scoring:%s:%s' % (
                selector['task_id'], selector.get('role'))
            evaluation_id = 'role-evaluation:' + digest([
                row['candidate_id'], 'trial7-initial', work_item_id])
            existing = store.get('raw', evaluation_id)
            if existing is not None:
                evaluations.append(_evaluation_summary(row, existing, reused=True))
                reused_evaluations += 1
                if (existing.get('soft_evaluation_status') or 'SCORED') == 'SCORED':
                    candidate_evals.append((row, existing))
                continue
            if (stopped or getattr(assessor, 'budget_exhausted', False)
                    or (max_candidates is not None and processed >= max_candidates)):
                unprocessed += 1
                stopped = True
                continue
            try:
                evaluation = feedback4b.evaluate(
                    store, row['candidate_id'], assessor,
                    work_item_id=work_item_id,
                    node_id=selector['task_id'], revision='trial7-initial')
            except Exception as error:
                if type(error).__name__ == 'CallCapReached':
                    stopped = True
                    unprocessed += 1
                    continue
                try:
                    evaluation = feedback4b.record_scoring_failure(
                        store, row['candidate_id'], error,
                        work_item_id=work_item_id,
                        node_id=selector['task_id'], revision='trial7-initial')
                except Exception as record_error:
                    unprocessed += 1
                    evaluations.append(dict(
                        candidate_id=row['candidate_id'], task_id=row['task_id'],
                        role=row.get('role'), status='UNKNOWN',
                        failure_code=SCORING_FAILURE_CODE,
                        failure_reason=_safe_scoring_detail(record_error),
                        quality_mean=None, alignment_mean=None,
                        evaluation_ref=evaluation_id, used=False,
                        training_eligible=False))
                    continue
            processed += 1
            evaluations.append(_evaluation_summary(row, evaluation))
            if (evaluation.get('soft_evaluation_status') or 'SCORED') == 'SCORED':
                candidate_evals.append((row, evaluation))
            if getattr(assessor, 'budget_exhausted', False):
                stopped = True
        if source == 'real_repo' and len(candidate_evals) >= 2 and not stopped:
            verifications = {}
            for row, _ev in candidate_evals:
                verdict = _real_repo_verification(store, row['candidate_id'])
                if verdict is not None:
                    verifications[row['candidate_id']] = verdict
            ranked = sorted(
                candidate_evals,
                key=lambda item: ((item[1].get('quality_aggregate') or {}).get('mean')
                                  if (item[1].get('quality_aggregate') or {}).get('mean')
                                  is not None else -1,
                                  item[0]['candidate_id']))
            best_row, best_eval = ranked[-1]
            worst_row, worst_eval = ranked[0]
            best_v = verifications.get(best_row['candidate_id'])
            worst_v = verifications.get(worst_row['candidate_id'])
            best_q = (best_eval.get('quality_aggregate') or {}).get('mean')
            worst_q = (worst_eval.get('quality_aggregate') or {}).get('mean')
            if (best_v and worst_v and best_v.get('status') == 'PASS'
                    and worst_v.get('status') == 'PASS'
                    and best_q is not None and worst_q is not None
                    and best_q > worst_q):
                for kind in ('preference', 'optimization'):
                    sample = real_teacher.form_real_repo_sample(
                        store, kind, best_row['candidate_id'],
                        worst_row['candidate_id'], best_eval, worst_eval,
                        best_v, worst_v)
                    if sample is not None:
                        samples.append(dict(
                            kind=kind,
                            task_id=selector['task_id'],
                            better=best_row['candidate_id'],
                            worse=worst_row['candidate_id'],
                            sample_digest=digest(sample),
                            training_eligible=False,
                        ))
    scoring_calls = getattr(assessor, 'attempts', None)
    if scoring_calls is None:
        scoring_calls = len(evaluations)
    return dict(
        evaluations=evaluations,
        samples=samples,
        scoring_calls=scoring_calls,
        attempt_calls=scoring_calls,
        completed_scoring=getattr(assessor, 'completed_calls', None),
        failed_scoring=getattr(assessor, 'failed_candidates', None),
        replayed_scoring=getattr(assessor, 'replayed_attempts', 0),
        reused_evaluations=reused_evaluations,
        unprocessed_candidates=unprocessed,
        budget_exhausted=bool(getattr(assessor, 'budget_exhausted', False)),
        training_eligible=False,
    )


def _run_data_consumption(store, manifest, *, run_id, repo_root, export_dir=None):
    real_cfg = manifest['task_families']['real_repo']
    fim_config = fim.load_config(Path(repo_root) / real_cfg['fim_config_path'])
    fim_bundle = fim.derive_offline_bundle(fim_config, repo_root=Path(repo_root))
    if digest(fim_bundle) != real_cfg['fim_bundle_digest']:
        raise ValueError('FIM bundle digest mismatch')
    derived = eight_views.derive_training_views(
        store, run_id=run_id, fim_samples=fim_bundle, include_fim_variants=True)
    temp_ctx = None
    if export_dir is None:
        temp_ctx = tempfile.TemporaryDirectory(prefix='trial7-export-')
        destination = Path(temp_ctx.name) / 'export'
    else:
        destination = Path(export_dir)
        if destination.exists():
            raise ValueError('offline export destination must not exist: ' + str(destination))
    try:
        exported = eight_views.export_layered_views(
            derived['views'], destination, store=store)
        audit = eight_views.audit_offline_export(destination)
        consumption = training_consumption.consume_export_directory(
            destination, epochs=5, lr=0.1, seed=1234,
            max_train_examples=4, max_supervised_tokens=16)
        summary = dict(
            derivation_counts=copy.deepcopy(derived.get('counts')),
            coverage=copy.deepcopy(derived.get('coverage')),
            admitted_count=exported.get('admitted_count'),
            blocked_count=exported.get('blocked_count'),
            audit=copy.deepcopy(audit),
            consumption=dict(
                rows=consumption.get('rows'),
                splits=copy.deepcopy(consumption.get('splits')),
                fim_rows=consumption.get('fim_rows'),
                chat_rows=consumption.get('chat_rows'),
                total_tokens=consumption.get('total_tokens'),
                total_supervised_tokens=consumption.get('total_supervised_tokens'),
                smoke_examples=consumption.get('smoke_examples'),
                smoke_formats=copy.deepcopy(consumption.get('smoke_formats')),
                steps_accepted=consumption.get('steps_accepted'),
                initial_loss=consumption.get('initial_loss'),
                final_loss=consumption.get('final_loss'),
                parameters_updated=consumption.get('parameters_updated'),
                loss_decreased=consumption.get('loss_decreased'),
                formal_export=consumption.get('formal_export'),
                training_eligible=consumption.get('training_eligible'),
            ),
            formal_export=False,
            training_eligible=False,
        )
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()
    return summary


def _mode_accounting(store, run_id, *, scoring_calls=None, lw_budget=None,
                     post_budget=None):
    ledger = TraceLedger(store)
    calls = ledger.completed_calls(run_id)
    modes = dict(single_candidate=0, multi_candidate=0, recovery=0, other=0)
    deepseek = 0
    for call in calls:
        provider = call.get('provider')
        call_kind = call.get('call_kind')
        if provider == 'deepseek' or call_kind == 'repair':
            deepseek += 1
            continue
        if provider != 'university':
            continue
        if call_kind == 'compensation':
            modes['recovery'] += 1
            continue
        if call_kind == 'scoring':
            continue
        if call_kind == 'original':
            sampling = call.get('sampling') or {}
            count = sampling.get('candidate_count') or 1
            if isinstance(count, int) and count > 1:
                modes['multi_candidate'] += 1
            else:
                modes['single_candidate'] += 1
            continue
        modes['other'] += 1
    scoring = int(scoring_calls or 0)
    school_total = (modes['single_candidate'] + modes['multi_candidate']
                    + modes['recovery'] + scoring)
    return dict(
        school_http_logical_by_mode=dict(
            single_candidate=modes['single_candidate'],
            multi_candidate=modes['multi_candidate'],
            recovery=modes['recovery'],
            scoring=scoring,
            total=school_total,
        ),
        other_model_kinds=modes['other'],
        deepseek_repair_calls=deepseek,
        lw_d_budget=copy.deepcopy(lw_budget),
        post_stage_budget=copy.deepcopy(post_budget),
        training_eligible=False,
    )


def run_trial7(store, vault, manifest, *, run_id, teacher,
               repair_teacher=None, approved_manifests=(), fixture_transport=False,
               assessor=None, export_dir=None, repo_root=ROOT,
               max_claims=4, transcripts=None):
    """Run the comprehensive trial-7 rehearsal through existing entries.

    ``teacher`` must be an ``NDTRoleProducer`` (live school client after the
    top-level manifest digest is approved, or an explicit MockTransport client
    with ``fixture_transport=True``).  No live client is constructed here.
    """
    if not run_id or store.root.resolve() == vault.root.resolve():
        raise ValueError('run ID and separate evaluator Store are required')
    lw_manifest = _validate_manifest_structure(manifest)
    manifest_digest = digest(manifest)
    provenance = _guard_teacher(
        teacher, repair_teacher, store=store, manifest=manifest,
        approved_manifests=approved_manifests,
        fixture_transport=fixture_transport, transcripts=transcripts)

    # Stage 1: lw/0.1-D batch (baseline + trial10 end-to-end + multi-candidate).
    result = teacher_batch.run_batch(
        store, vault, lw_manifest, run_id=run_id,
        search={'max_money': 0},
        harness_limits={
            'total_http_limit': manifest['stages']['lw_d']['total_http_limit'],
            'repair_limit': manifest['stages']['lw_d']['repair_limit'],
            'expected_school_model': manifest['model_guard']['expected_school_model'],
            'decision_sampling': manifest['stages']['lw_d']['decision_sampling'],
        },
        transcripts=transcripts, teacher=teacher, repair_teacher=repair_teacher,
        approved_manifests=[digest(lw_manifest)],
        fixture_transport=fixture_transport)
    lw_result = {
        'mode': result.get('mode'),
        'jobs': copy.deepcopy(result.get('jobs')),
        'evaluation_statistics': copy.deepcopy(result.get('evaluation_statistics')),
        'model_calls_by_sampling_mode': copy.deepcopy(
            result.get('model_calls_by_sampling_mode')),
        'budget': copy.deepcopy(result.get('budget')),
        'trace_completeness': copy.deepcopy(result.get('trace_completeness')),
        'training_eligible': False,
    }

    # Stage 2-4 share the post-stage school budget (role + real repo + scoring).
    post_cap = int(manifest['budget_plan']['hard_caps']['post_stage_school_http'])
    post_budget = Trial7PostBudget(
        post_cap, arm=lwb.ARM, shared=ablation.GlobalAttemptBudget(post_cap),
        repair_limit=0)
    teacher.budget = post_budget
    teacher.retry_tracker = ablation.RetryTracker(store, run_id, lwb.ARM)
    teacher.retry_events = teacher.retry_tracker.events
    teacher.run_id = run_id
    teacher.arm = lwb.ARM
    if repair_teacher is not None:
        repair_teacher.budget = post_budget
        repair_teacher.retry_tracker = teacher.retry_tracker
        repair_teacher.retry_events = teacher.retry_tracker.events
        repair_teacher.run_id = run_id
        repair_teacher.arm = lwb.ARM

    role_tasks = _read_role_tasks(vault, manifest)
    role_result = _run_independent_roles(
        store, teacher, manifest, role_tasks, run_id=run_id)

    real_bundle = _read_real_repo_bundle(vault, manifest)
    teacher.configure_decision_sampling(
        manifest['stages']['real_repo']['decision_sampling'])
    real_result = real_teacher.run_real_repo_teacher(
        store, real_bundle, producer=teacher, run_id=run_id,
        task_ids=manifest['stages']['real_repo']['task_ids'],
        roles=tuple(manifest['stages']['real_repo']['roles']),
        max_claims=max_claims,
        max_teacher_calls=(len(manifest['stages']['real_repo']['task_ids'])
                           * len(manifest['stages']['real_repo']['roles'])),
        assessor=None, repo_root=Path(repo_root))
    teacher.configure_decision_sampling({})

    scoring_result = _run_scoring_feedback(
        store, teacher, manifest, run_id=run_id, assessor=assessor)
    consumption_result = _run_data_consumption(
        store, manifest, run_id=run_id, repo_root=repo_root, export_dir=export_dir)

    mode_accounting = _mode_accounting(
        store, run_id, scoring_calls=scoring_result.get('scoring_calls'),
        lw_budget=result.get('budget'), post_budget=post_budget.snapshot())
    eligible_true = _scan_all_records_for_eligible_true(store)
    lw_terminal = all(row.get('status') in {'PASS', 'FAILED', 'SAFE_STOP'}
                      for row in lw_result['jobs'])
    role_terminal = all(
        row.get('status') in {'PASS', 'FAIL', 'FAILED', 'SAFE_STOP'}
        and row.get('status') != 'ISOLATED'
        for row in role_result['results'])
    real_counts = real_result.get('counts') or {}
    real_terminal = (
        int(real_counts.get('completed') or 0) + int(real_counts.get('failed') or 0)
        == int(real_counts.get('work_items') or 0))
    lw_leak_clean = all(
        (row.get('leak_clean') is True and row.get('leak_isolated') is False)
        for row in lw_result['jobs'])
    role_leak_clean = all(row.get('leak_clean') is True
                          for row in role_result['results'])
    primitive_ok = all(
        row.get('approval') == 'pending'
        and row.get('available_for_bind') is False
        and row.get('installed') is False
        for row in role_result['primitive_outcomes'])
    lw_budget = result.get('budget') or {}
    post_snapshot = post_budget.snapshot()
    caps = manifest['budget_plan']['hard_caps']
    budget_ok = (
        int(lw_budget.get('total') or 0) <= int(caps['lw_d_stage_total_http'])
        and int(post_snapshot.get('total') or 0) <= int(caps['post_stage_school_http'])
        and int(mode_accounting.get('deepseek_repair_calls') or 0)
        <= int(manifest['budget_plan']['deepseek_repair']['max_calls']))
    hard_gates = dict(
        terminal_rate=bool(lw_terminal and role_terminal and real_terminal),
        trace_completeness=bool(
            (lw_result['trace_completeness'] or {}).get('complete')),
        zero_leak=bool(lw_leak_clean and role_leak_clean),
        training_eligible_false=not eligible_true,
        model_guard=bool(teacher.model == manifest['model_guard']['expected_school_model']),
        digest_match=bool(manifest_digest in tuple(approved_manifests)),
        budget=bool(budget_ok),
        no_primitive_side_effect=bool(primitive_ok),
        offline_consumption=bool(
            consumption_result['audit'].get('ok')
            and consumption_result['admitted_count'] > 0
            and consumption_result['consumption'].get('rows', 0) > 0),
    )
    return dict(
        version=t7.VERSION,
        run_id=run_id,
        mode=provenance,
        manifest_digest=manifest_digest,
        training_eligible=False,
        formal_export=False,
        stages=dict(
            lw_d=lw_result,
            independent_roles=role_result,
            real_repo=dict(
                schema_version=real_result.get('schema_version'),
                counts=copy.deepcopy(real_result.get('counts')),
                teacher_calls=real_result.get('teacher_calls'),
                network_calls=real_result.get('network_calls'),
                errors=copy.deepcopy(real_result.get('errors')),
                training_eligible=False,
            ),
            scoring_feedback=scoring_result,
            data_consumption=consumption_result,
        ),
        mode_accounting=mode_accounting,
        hard_gates=hard_gates,
    )


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("trial7_runner", argv)
    """Live entry for the approved trial-7 manifest (digest approval is mandatory)."""
    import argparse
    import os
    parser = argparse.ArgumentParser(
        description='Run the comprehensive trial-7 manifest with a school client')
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--store-root', type=Path, required=True)
    parser.add_argument('--approved-digest', action='append', default=[])
    parser.add_argument('--expected-school-model', default=t7.EXPECTED_SCHOOL_MODEL)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--export-dir', type=Path, default=None)
    parser.add_argument('--timeout-seconds', type=float, default=360)
    parser.add_argument('--max-output-tokens', type=int, default=8192)
    parser.add_argument('--min-interval-seconds', type=float, default=7.5)
    parser.add_argument('--temperature', type=float, default=0)
    parser.add_argument('--top-p', type=float, default=None)
    parser.add_argument('--seed', type=int, default=None)
    args = parser.parse_args(argv)
    # Compute the deterministic digest in a throwaway vault before creating
    # any run Store or client.  Unapproved manifests stop before HTTP/Store.
    expected_digest = t7.trial7_manifest_digest()
    if expected_digest not in args.approved_digest:
        print(canonical(dict(status='BLOCKED', reason='manifest digest not approved',
                             manifest_digest=expected_digest,
                             training_eligible=False)))
        return 1
    preflight_result = t7.preflight(expected_school_model=args.expected_school_model)
    if preflight_result.get('status') != 'PREFLIGHT':
        print(canonical(preflight_result))
        return 1
    if not args.live:
        parser.error('live runs require --live; offline rehearsal is exercised by tests')
    root = Path(args.store_root)
    vault = Store(root / 'private')
    store = Store(root / 'store')
    manifest = t7.build_trial7_manifest(vault)
    if digest(manifest) != expected_digest:
        print(canonical(dict(status='BLOCKED', reason='manifest digest changed',
                             manifest_digest=digest(manifest),
                             training_eligible=False)))
        return 1
    school, repair = lwb._make_live_producers(
        store, run_id=args.run_id, environ=os.environ,
        total_http_limit=manifest['budget_plan']['hard_caps']['lw_d_stage_total_http'],
        repair_limit=manifest['budget_plan']['deepseek_repair']['max_calls'],
        timeout_seconds=args.timeout_seconds,
        max_output_tokens=args.max_output_tokens,
        min_interval_seconds=args.min_interval_seconds,
        temperature=args.temperature, top_p=args.top_p, seed=args.seed)
    export_dir = args.export_dir or (root / 'offline-export')
    result = run_trial7(
        store, vault, manifest, run_id=args.run_id, teacher=school,
        repair_teacher=repair, approved_manifests=args.approved_digest,
        fixture_transport=False, export_dir=export_dir)
    root.mkdir(parents=True, exist_ok=True)
    (root / 'trial7_summary.json').write_text(
        canonical(result) + '\n', encoding='utf-8')
    print(canonical(dict(
        status='PASS' if all(result['hard_gates'].values()) else 'FAILED',
        run_id=args.run_id, mode=result['mode'],
        manifest_digest=result['manifest_digest'],
        hard_gates=result['hard_gates'],
        mode_accounting=result['mode_accounting'],
        training_eligible=False)))
    return 0 if all(result['hard_gates'].values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("trial7_runner")
