"""Single-worker queue adapter for the existing LW-D role projections.

This adapter stores candidate evidence only.  It grants no training, source
admission, or semantic verification status beyond the existing LW-D gates.
"""
from __future__ import annotations

import copy

from .common.schema import digest
from .role_queue import RoleQueue
from .teacher_tools import public
from .trace_capture import record_view as record_view_record
from .candidate_history import extract_candidate_history

CANDIDATE_VERSION = 'lw-role-candidate-0.1'


def _find_invocation_view(store, *, invocation_id, role=None, run_id=None):
    """Find the persisted lw-view-record for one role invocation, if any."""
    if not invocation_id:
        return None
    matches = []
    for row in store.records('raw'):
        if not isinstance(row, dict) or row.get('kind') != 'lw-view-record':
            continue
        if row.get('purpose') == 'candidate_training':
            continue
        if str(row.get('invocation')) != str(invocation_id):
            continue
        if role is not None and row.get('role') not in (None, role):
            continue
        if run_id is not None and row.get('run') not in (None, str(run_id)):
            continue
        matches.append(row)
    return matches[-1] if matches else None


def _decision_kind(role, content):
    if not isinstance(content, dict):
        return 'non_object_role_output'
    if role == 'L1':
        holes = content.get('holes') or []
        blocking = [row for row in holes
                    if isinstance(row, dict) and row.get('blocking') is True]
        return 'l1_gap_request' if blocking else 'l1_goal_contract'
    if role == 'L2':
        return 'l2_gap_request' if content.get('kind') == 'l2_need_context' else 'l2_behavior_plan'
    if role == 'L3':
        return 'l3_gap_request' if content.get('kind') == 'l3_need_context' else 'l3_local_edit'
    return str(content.get('kind') or 'role_output')


def record_role_decision_candidate(store, *, run_id, task_id, role, invocation_id,
                                   call_kind, attempt, projection=None,
                                   projection_ref=None, template_digest=None,
                                   schema_digest=None, system_prompt=None,
                                   response_schema=None, message=None,
                                   raw_ref=None, ledger_row=None, parent=None,
                                   parent_refs=(), source_refs=(), check_refs=(),
                                   versions=None, model_generated=True,
                                   transport=None, provider=None, model=None,
                                   model_version=None, model_version_source=None,
                                   sampling=None, label_scope='accepted_role_output',
                                   purpose='candidate_training',
                                   runtime_assembled=False, negative_control=False,
                                   extra=None):
    """Persist one lw-view-record carrying self-contained input/output evidence.

    Reuses the existing Store raw channel and ``trace_capture.record_view``
    format; no new table, file or parallel candidate store is created.
    ``training_eligible`` stays false and Runtime assembly is labelled
    separately from model-generated decisions.
    """
    ledger_row = ledger_row if isinstance(ledger_row, dict) else {}
    if raw_ref is None:
        raw_ref = ledger_row.get('raw_ref')
    if provider is None:
        provider = ledger_row.get('provider')
    if model is None:
        model = ledger_row.get('model')
    if model_version is None:
        model_version = ledger_row.get('model_version')
    if model_version_source is None:
        model_version_source = ledger_row.get('model_version_source')
    if sampling is None:
        sampling = ledger_row.get('sampling')
    if transport is None:
        transport = ledger_row.get('transport')
    if projection_ref is None:
        ref = ledger_row.get('input_ref')
        if ref is not None:
            projection_ref = ref
    if projection is not None and projection_ref is None:
        public(projection)
        projection_ref = store.artifact(projection)
    if template_digest is None and isinstance(system_prompt, str):
        template_digest = digest(system_prompt)
    if template_digest is None:
        template_digest = ledger_row.get('template_digest')
    if schema_digest is None and isinstance(response_schema, dict):
        schema_digest = digest(response_schema)
    if schema_digest is None:
        schema_digest = ledger_row.get('schema_digest')
    if projection is None and projection_ref is not None:
        try:
            projection = store.read(projection_ref)
        except Exception:
            projection = None
    projection_digest = digest(projection) if projection is not None else projection_ref
    content = message.get('content') if isinstance(message, dict) and 'content' in message else message
    if content is not None:
        public(content)
        output_ref = store.artifact(content)
        output_digest = digest(content)
    else:
        output_ref = None
        output_digest = None
    call_input = dict(
        kind='lw-role-decision-input', version=CANDIDATE_VERSION,
        run_id=str(run_id), task_id=str(task_id), role=role,
        invocation_id=str(invocation_id), call_kind=str(call_kind),
        attempt=attempt, projection=copy.deepcopy(projection),
        projection_ref=projection_ref, projection_digest=projection_digest,
        response_schema=copy.deepcopy(response_schema),
        schema_digest=schema_digest, template_digest=template_digest,
        system_prompt_digest=(digest(system_prompt) if isinstance(system_prompt, str) else None),
        provider=provider, model=model, model_version=model_version,
        sampling=copy.deepcopy(sampling), transport=transport,
        training_eligible=False,
    )
    try:
        public(call_input)
        input_ref = store.artifact(call_input)
        input_digest = digest(call_input)
    except (ValueError, TypeError):
        call_input = dict(
            kind='lw-role-decision-input-digest-only', version=CANDIDATE_VERSION,
            run_id=str(run_id), task_id=str(task_id), role=role,
            invocation_id=str(invocation_id), call_kind=str(call_kind),
            attempt=attempt, projection_ref=projection_ref,
            projection_digest=projection_digest, schema_digest=schema_digest,
            template_digest=template_digest, training_eligible=False)
        public(call_input)
        input_ref = store.artifact(call_input)
        input_digest = digest(call_input)

    view = _find_invocation_view(store, invocation_id=invocation_id,
                                 role=role, run_id=run_id)
    resolved_parent = parent
    if resolved_parent is None and view is not None:
        resolved_parent = view.get('record_id')
    refs = []
    if resolved_parent is not None:
        refs.append(resolved_parent)
    for ref in parent_refs or ():
        if isinstance(ref, str) and ref and ref not in refs:
            refs.append(ref)
    if view is not None:
        for ref in view.get('parent_refs') or ():
            if isinstance(ref, str) and ref and ref not in refs:
                refs.append(ref)
        view_parent = view.get('parent')
        if isinstance(view_parent, str) and view_parent not in refs:
            refs.append(view_parent)
    if not isinstance(versions, dict):
        raise ValueError('candidate view requires version fields')
    decision = _decision_kind(role, content)
    supervision = dict(
        schema='lw-role-decision-supervision-0.1',
        role=role, task_id=str(task_id), invocation_id=str(invocation_id),
        candidate_id=ledger_row.get('selected_candidate_id'),
        candidate_batch_ref=ledger_row.get('candidate_batch_ref'),
        candidate_count=ledger_row.get('candidate_count'),
        call_kind=str(call_kind), attempt=attempt, decision_kind=decision,
        label_scope=label_scope, model_generated=bool(model_generated),
        runtime_assembled=bool(runtime_assembled),
        negative_control=bool(negative_control), training_eligible=False,
        input=dict(
            call_input_ref=input_ref, call_input_digest=input_digest,
            projection_ref=projection_ref, projection_digest=projection_digest,
            template_digest=template_digest, schema_digest=schema_digest,
            system_prompt_digest=(digest(system_prompt)
                                  if isinstance(system_prompt, str) else None),
            sampling=copy.deepcopy(sampling), transport=transport,
        ),
        output=dict(
            content_ref=output_ref, content_digest=output_digest,
            raw_ref=raw_ref, raw_digest=raw_ref, status='ACCEPTED',
        ),
    )
    separation = dict(
        teacher_generation=dict(
            model_generated=bool(model_generated),
            raw_refs=[raw_ref] if raw_ref else [],
            provider=provider, model=model, model_version=model_version,
            model_version_source=model_version_source,
            sampling=copy.deepcopy(sampling),
        ),
        runtime_assembly=dict(model_generated=False,
                              applied=bool(runtime_assembled)),
        tool_observation=dict(model_generated=False,
                              refs=[ref for ref in refs]),
        verification=dict(status='ROLE_OUTPUT_ACCEPTED',
                          check_refs=list(check_refs)),
        soft_evaluation=dict(status='UNSCORED'),
        admission=dict(status='NOT_ADMITTED', training_eligible=False),
    )
    null_reasons = dict(event_ref='not_event_routed')
    if output_ref is None:
        null_reasons['expanded_ref'] = 'no_role_output'
    if raw_ref is None:
        null_reasons['raw_ref'] = 'no_raw_model_output'
    if resolved_parent is None:
        null_reasons['parent'] = 'root'
    if not check_refs:
        null_reasons['check_refs'] = 'not_applicable'
    if not source_refs:
        null_reasons['source_refs'] = 'not_applicable'
    row = dict(
        run=str(run_id), node=str(task_id), origin=str(task_id),
        parent=resolved_parent, parent_refs=refs, arm='lw/0.1-D',
        invocation='candidate:%s:%s' % (role, invocation_id),
        projection_ref=input_ref, raw_ref=raw_ref, expanded_ref=output_ref,
        event_ref=None, check_refs=list(check_refs),
        source_refs=list(source_refs), versions=copy.deepcopy(versions),
        purpose=purpose, training_eligible=False,
        role=role, task_id=str(task_id), invocation_id=str(invocation_id),
        call_kind=str(call_kind), attempt=attempt, decision_kind=decision,
        candidate_id=ledger_row.get('selected_candidate_id'),
        candidate_batch_ref=ledger_row.get('candidate_batch_ref'),
        candidate_count=ledger_row.get('candidate_count'),
        model_generated=bool(model_generated),
        runtime_assembled=bool(runtime_assembled),
        negative_control=bool(negative_control),
        label_scope=label_scope,
        candidate_schema_version=CANDIDATE_VERSION,
        supervision=supervision, separation=separation,
        decision_history=extract_candidate_history(role, content),
        evaluation_input=dict(public_input_ref=input_ref,
                              candidate_output_ref=output_ref,
                              validator_result=separation['verification'],
                              private_evidence_included=False),
        null_reasons=null_reasons,
    )
    if extra:
        row.update(copy.deepcopy(extra))
    record_id = record_view_record(store, row)
    return record_id, dict(
        view_ref=record_id, input_ref=input_ref, input_digest=input_digest,
        output_ref=output_ref, output_digest=output_digest,
        raw_ref=raw_ref, decision_kind=decision,
        parent=resolved_parent, parent_refs=refs,
    )


class LwDRoleWorker:
    def __init__(self, store, *, run_id, job, max_claims):
        if (job.get('source_kind') not in {'local_authored_smoke',
                                           'local_authored_trial10',
                                           'local_authored_trial7'}
                or job.get('training_eligible') is not False
                or job.get('license') != 'local_authored_internal'):
            raise ValueError('LW-D queue ingress requires validated local-authored experiment source')
        self.store = store
        self.run_id = run_id
        self.job = job
        self.queue = RoleQueue(store, run_id=run_id, max_claims=max_claims)
        self.queue.recover()
        self.current = None
        self.parent = None
        self.message = None
        self.projection_ref = None
        self.raw_model_refs = []
        self.request_refs = []
        self.completed = []
        self.decision_view_refs = []
        self.observation_view_refs = []
        self.call_records = []
        self.all_view_refs = []
        self.runtime = None
        source_ref = 'lw-d-role-source:' + digest([run_id, job['id'], job['task_digest']])
        license_ref = 'lw-d-role-license:' + digest([run_id, job['id'], job['license']])
        contamination_ref = 'lw-d-role-contamination:' + digest([run_id, job['id'], 'experiment-only'])
        review_ref = 'lw-d-role-review:' + digest([run_id, job['id'], source_ref])
        store.append('raw', source_ref, dict(kind='lw-d-validated-source',
                                             task_id=job['id'], source_kind=job['source_kind'],
                                             public_task_digest=job['task_digest'],
                                             training_eligible=False))
        store.append('raw', license_ref, dict(kind='license-evidence',
                                              license=job['license'], training_eligible=False))
        store.append('raw', contamination_ref, dict(kind='contamination-evidence',
                                                    status='EXPERIMENT_ONLY_NOT_FORMAL_CLEARANCE',
                                                    training_eligible=False))
        store.append('raw', review_ref, dict(kind='role-task-review',
                                             source_ref=source_ref, decision='ACCEPTED',
                                             scope='role_task', license_ref=license_ref,
                                             contamination_ref=contamination_ref,
                                             formal_admission=False,
                                             training_eligible=False))
        self.license_ref = license_ref
        self.contamination_ref = contamination_ref
        self.source_evidence = dict(source_ref=source_ref, review_ref=review_ref,
                                    authority='validated-private-lw-d-manifest')

    def _source_refs(self):
        return [
            dict(ref=self.source_evidence['source_ref'], kind='validated_source',
                 source_kind=self.job.get('source_kind'),
                 public_task_digest=self.job.get('task_digest'),
                 training_eligible=False),
            dict(ref=self.source_evidence['review_ref'], kind='role_task_review',
                 decision='ACCEPTED', scope='role_task',
                 formal_admission=False, training_eligible=False),
            dict(ref=self.license_ref, kind='license_evidence',
                 license=self.job.get('license'), training_eligible=False),
            dict(ref=self.contamination_ref, kind='contamination_evidence',
                 status='EXPERIMENT_ONLY_NOT_FORMAL_CLEARANCE',
                 training_eligible=False),
        ]

    def _record_decision_view(self, runtime, *, role, projection, invocation_id,
                              attempt, call_kind, message, system_prompt=None,
                              response_schema=None, parent=None, parent_refs=(),
                              model_generated=True,
                              label_scope='accepted_role_output',
                              purpose='candidate_training'):
        if runtime is None or not invocation_id or message is None:
            return None
        self.runtime = runtime
        ledger_key = self.queue.ledger.idempotency_key(
            self.run_id, self.job['id'], role, attempt, call_kind)
        ledger_row = self.queue.ledger.get(ledger_key) or {}
        effective_label_scope = label_scope
        if isinstance(message, dict) and message.get('transport') == 'repair':
            repairs = [
                row for row in self.queue.ledger.completed_calls(self.run_id)
                if str(row.get('task_id')) == str(self.job['id'])
                and row.get('layer') == role
                and row.get('call_kind') == 'repair'
                and row.get('completed')]
            if repairs:
                ledger_row = sorted(
                    repairs, key=lambda row: int(row.get('attempt') or 0))[-1]
                effective_label_scope = 'verified_repair_output'
        versions = runtime.trajectory.view_versions({})
        projection = copy.deepcopy(projection) if projection is not None else None
        view, summary = record_role_decision_candidate(
            self.store, run_id=self.run_id, task_id=self.job['id'], role=role,
            invocation_id=invocation_id, call_kind=call_kind, attempt=attempt,
            projection=projection,
            projection_ref=(self.store.artifact(projection)
                            if projection is not None else None),
            template_digest=(ledger_row.get('template_digest')
                             or (digest(system_prompt)
                                 if isinstance(system_prompt, str) else None)),
            schema_digest=(ledger_row.get('schema_digest')
                           or (digest(response_schema)
                               if isinstance(response_schema, dict) else None)),
            system_prompt=system_prompt, response_schema=response_schema,
            message=message, raw_ref=ledger_row.get('raw_ref'),
            ledger_row=ledger_row, parent=parent, parent_refs=parent_refs,
            source_refs=self._source_refs(), versions=versions,
            model_generated=model_generated,
            transport=ledger_row.get('transport'),
            provider=ledger_row.get('provider'), model=ledger_row.get('model'),
            model_version=ledger_row.get('model_version'),
            model_version_source=ledger_row.get('model_version_source'),
            sampling=ledger_row.get('sampling'),
            label_scope=effective_label_scope, purpose=purpose,
            runtime_assembled=not bool(model_generated))
        self.decision_view_refs.append(view)
        self.all_view_refs.append(view)
        self.call_records.append(dict(
            view_ref=view, invocation_id=invocation_id, call_kind=call_kind,
            attempt=attempt, raw_ref=ledger_row.get('raw_ref'),
            input_ref=summary.get('input_ref'),
            input_digest=summary.get('input_digest'),
            output_ref=summary.get('output_ref'),
            output_digest=summary.get('output_digest'),
            decision_kind=summary.get('decision_kind'),
            candidate_id=ledger_row.get('selected_candidate_id'),
            candidate_batch_ref=ledger_row.get('candidate_batch_ref'),
            status=ledger_row.get('status'),
            transport=ledger_row.get('transport'),
            provider=ledger_row.get('provider'), model=ledger_row.get('model'),
            model_version=ledger_row.get('model_version'),
            sampling=copy.deepcopy(ledger_row.get('sampling')),
            model_generated=bool(model_generated)))
        return summary

    def _work_id(self, role):
        return 'lw-d-role:' + digest([self.run_id, self.job['id'], role])

    def waits_for_feedback(self):
        return any((self.queue.get(self._work_id(role)) or {}).get('status') == 'WAITING'
                   for role in ('L1', 'L2', 'L3'))

    def _candidate(self, *, verification='UNKNOWN', runtime_assembly=None):
        content = (self.message.get('content')
                   if isinstance(self.message, dict) and 'content' in self.message
                   else self.message)
        message_ref = None
        if self.message is not None:
            try:
                public(self.message.get('content', self.message))
                message_ref = self.store.artifact(self.message.get('content', self.message))
            except (ValueError, TypeError):
                message_ref = None
        decision_refs = list(self.decision_view_refs)
        assembly = copy.deepcopy(runtime_assembly) if runtime_assembly else dict(
            projection_ref=self.projection_ref,
            message_ref=message_ref,
            model_generated=False,
            injected_ids_are_semantic_judgment=False)
        assembly.setdefault('model_generated', False)
        assembly.setdefault('injected_ids_are_semantic_judgment', False)
        assembly.setdefault('runtime_assembled', True)
        extra_view_refs = []
        for key in ('delivery_view_ref', 'observation_view_ref'):
            if isinstance(assembly.get(key), str) and assembly[key]:
                extra_view_refs.append(assembly[key])
        all_view_refs = list(dict.fromkeys(decision_refs + extra_view_refs))
        accepted_ref = None
        accepted_digest = None
        if content is not None:
            try:
                public(content)
                accepted_ref = self.store.artifact(content)
                accepted_digest = digest(content)
            except (ValueError, TypeError):
                accepted_ref = None
        tool_refs = list(self.request_refs) + list(self.observation_view_refs)
        return dict(
            teacher_content=dict(
                raw_model_refs=list(self.raw_model_refs),
                model_generated=bool(self.raw_model_refs),
                decision_view_refs=decision_refs,
                accepted_content_ref=accepted_ref,
                accepted_content_digest=accepted_digest,
                calls=copy.deepcopy(self.call_records)),
            runtime_assembly=assembly,
            tool_observations=tool_refs,
            verification=dict(status=verification),
            soft_evaluation=dict(status='UNSCORED'),
            admission=dict(status='NOT_ADMITTED', training_eligible=False),
            candidate_view_refs=all_view_refs,
            supervision=dict(
                kind='lw-role-decision-supervision-0.1',
                view_refs=all_view_refs,
                self_contained_input_output=bool(decision_refs),
                label_scope=('accepted_role_output' if decision_refs
                             else 'runtime_assembly_only'),
                model_generated=bool(self.raw_model_refs and decision_refs),
                runtime_assembled=not bool(decision_refs),
                negative_control=False, training_eligible=False))

    def _finish_current(self, *, verification='UNKNOWN'):
        if self.current is None:
            return
        item = self.queue.get(self.current)
        if item['status'] == 'CLAIMED':
            result = self.queue.complete(
                self.current, message_id='complete:' + self.current,
                candidate_record=self._candidate(verification=verification))
            self.completed.append(result['result_ref'])
            self.parent = self.current
        elif item['status'] == 'WAITING':
            raise ValueError('cannot submit a downstream role while upstream feedback is pending')
        elif item['status'] != 'DONE':
            raise ValueError('upstream role did not complete')
        else:
            if item['result_ref'] not in self.completed:
                self.completed.append(item['result_ref'])
            self.parent = self.current
        self.current = None
        self.message = None
        self.projection_ref = None
        self.raw_model_refs = []
        self.request_refs = []
        self.decision_view_refs = []
        self.call_records = []
        self.observation_view_refs = []

    def before_invoke(self, role, projection, invocation_id):
        if self.current is not None and self.queue.get(self.current)['role'] == role:
            if self.queue.get(self.current)['status'] not in {'CLAIMED', 'DONE'}:
                raise ValueError('role is not claimable after recovery')
            self.projection_ref = self.store.artifact(projection)
            return
        self._finish_current(verification='ROLE_OUTPUT_ACCEPTED')
        work_id = self._work_id(role)
        child = dict(work_item_id=work_id, task_id=self.job['id'], role=role,
                     node_id=self.job['id'], invocation_id=invocation_id,
                     candidate_id='single:' + role,
                     revision=self.job['base_revision'],
                     payload=dict(route='lw/0.1-D', training_eligible=False))
        if self.parent is None:
            self.queue.enqueue(**child, source_evidence=self.source_evidence)
        else:
            self.queue.submit_downstream(
                self.parent, message_id='downstream:' + work_id, **child)
        existing = self.queue.get(work_id)
        if existing['status'] != 'DONE':
            claimed = self.queue.claim(role)
            if claimed is None or claimed['work_item_id'] != work_id:
                raise ValueError('role queue claim did not match submitted work')
        self.current = work_id
        self.projection_ref = self.store.artifact(projection)

    def after_invoke(self, message):
        self.message = message

    def _remember_raw(self, task_id, role, attempt, call_kind, message=None):
        call = self.queue.ledger.get(self.queue.ledger.idempotency_key(
            self.run_id, task_id, role, attempt, call_kind))
        raw_ref = (call or {}).get('raw_ref')
        if raw_ref and raw_ref not in self.raw_model_refs:
            self.raw_model_refs.append(raw_ref)
        if isinstance(message, dict) and message.get('transport') == 'repair':
            for row in self.queue.ledger.completed_calls(self.run_id):
                if (str(row.get('task_id')) == str(task_id)
                        and row.get('layer') == role
                        and row.get('call_kind') == 'repair'
                        and row.get('completed')
                        and row.get('raw_ref')
                        and row.get('raw_ref') not in self.raw_model_refs):
                    self.raw_model_refs.append(row.get('raw_ref'))

    def invoke(self, runtime, role, projection, *, trajectory_id, invocation_id,
               task_id, attempt, call_kind, response_schema, validator,
               system_prompt, parent=None, parent_refs=None):
        self.runtime = runtime
        self.before_invoke(role, projection, invocation_id)
        current = self.queue.get(self.current)
        if current['status'] not in {'CLAIMED', 'DONE'}:
            raise ValueError('role queue call requires a claimed work item')
        if current['status'] == 'DONE':
            call = self.queue.ledger.get(self.queue.ledger.idempotency_key(
                self.run_id, task_id, role, attempt, call_kind))
            if not call or not call.get('completed'):
                raise ValueError('completed role can only replay a settled call')
        message = runtime.invoke(
            role, projection, trajectory_id=trajectory_id,
            invocation_id=invocation_id, task_id=task_id, attempt=attempt,
            call_kind=call_kind, response_schema=response_schema,
            validator=validator, system_prompt=system_prompt,
            parent=parent, parent_refs=parent_refs)
        self._remember_raw(task_id, role, attempt, call_kind, message=message)
        self.after_invoke(message)
        self._record_decision_view(
            runtime, role=role, projection=projection,
            invocation_id=invocation_id, attempt=attempt, call_kind=call_kind,
            message=message, system_prompt=system_prompt,
            response_schema=response_schema, parent=parent,
            parent_refs=parent_refs)
        return message

    def resume_information(self, runtime, recovery, projection, **details):
        if self.current is None or self.queue.get(self.current)['status'] not in {'CLAIMED', 'DONE'}:
            raise ValueError('resume requires upstream feedback and a reclaimed role')
        if self.queue.get(self.current)['status'] == 'DONE':
            call = self.queue.ledger.get(self.queue.ledger.idempotency_key(
                self.run_id, recovery['task_id'], recovery['role'],
                details['attempt'], 'compensation'))
            if not call or not call.get('completed'):
                raise ValueError('completed role can only replay settled recovery')
        self.runtime = runtime
        result = runtime.resume_information(recovery, projection, **details)
        self._remember_raw(recovery['task_id'], recovery['role'],
                           details['attempt'], 'compensation', message=result)
        self.after_invoke(result)
        invocation_id = details.get('invocation_id') or result.get('invocation_id')
        self._record_decision_view(
            runtime, role=recovery['role'], projection=projection,
            invocation_id=invocation_id, attempt=details.get('attempt', 2),
            call_kind='compensation', message=result,
            system_prompt=details.get('system_prompt'),
            response_schema=details.get('response_schema'),
            parent=details.get('parent'), parent_refs=details.get('parent_refs') or ())
        return result

    def on_request(self, outcome):
        request_id = outcome.get('request_id')
        if not request_id or self.current is None:
            return
        current = self.queue.get(self.current)
        if current['status'] == 'DONE':
            return
        prior_feedback = current.get('feedback') or {}
        if (prior_feedback.get('request_id') == request_id
                and prior_feedback.get('status') in {'RECOVERABLE', 'OPERATOR_ANSWER'}
                and outcome.get('status') == 'RECOVERABLE'):
            return
        if current['status'] != 'CLAIMED':
            raise ValueError('information request requires a claimed role')
        self.queue.suspend(
            self.current, request_id=request_id,
            message_id='suspend:' + self.current + ':' + request_id,
            request=dict(category=outcome.get('category'),
                         status=outcome.get('status'), training_eligible=False))
        l0_id = 'lw-d-upstream:' + digest([self.run_id, request_id])
        self.queue.submit_upstream(
            self.current, request_id=request_id, message_id='upstream:' + l0_id,
            work_item_id=l0_id, task_id=self.job['id'], role='L0',
            node_id=self.job['id'], invocation_id='lw-d-upstream:' + request_id,
            candidate_id='information:' + request_id,
            revision=self.job['base_revision'],
            payload=dict(request_id=request_id, training_eligible=False))
        claimed = self.queue.claim('L0')
        if claimed is None or claimed['work_item_id'] != l0_id:
            raise ValueError('L0 information work was not claimable')
        evidence = outcome.get('evidence') or {}
        observation_view_ref = None
        if self.runtime is not None:
            parent = self.all_view_refs[-1] if self.all_view_refs else None
            try:
                observation_view_ref, _ = record_role_decision_candidate(
                    self.store, run_id=self.run_id, task_id=self.job['id'],
                    role='L0', invocation_id='lw-d-tool:%s:%s' % (request_id, l0_id),
                    call_kind='tool_observation', attempt=1, projection=None,
                    projection_ref=None, message={'content': dict(
                        kind='l0_tool_observation', request_id=request_id,
                        status=outcome.get('status'),
                        evidence_ref=evidence.get('evidence_ref'),
                        tool_source=outcome.get('source'))},
                    raw_ref=evidence.get('evidence_ref'), parent=parent,
                    parent_refs=[parent] if parent else (),
                    source_refs=self._source_refs(),
                    versions=self.runtime.trajectory.view_versions({}),
                    model_generated=False, transport='runtime-tool',
                    label_scope='runtime_tool_observation',
                    purpose='layered_trace', runtime_assembled=True,
                    negative_control=False)
                self.observation_view_refs.append(observation_view_ref)
                self.all_view_refs.append(observation_view_ref)
            except Exception:
                observation_view_ref = None
        l0_result = self.queue.complete(
            l0_id, message_id='complete:' + l0_id,
            candidate_record=dict(
                teacher_content=dict(model_generated=False,
                                     raw_model_refs=[]),
                runtime_assembly=dict(request_id=request_id,
                                      evidence_ref=evidence.get('evidence_ref'),
                                      observation_view_ref=observation_view_ref,
                                      model_generated=False,
                                      runtime_assembled=True),
                tool_observations=([x for x in (observation_view_ref,
                                                 evidence.get('evidence_ref')) if x]),
                verification=dict(status=outcome.get('status') or 'UNKNOWN'),
                soft_evaluation=dict(status='UNSCORED'),
                admission=dict(status='NOT_ADMITTED', training_eligible=False),
                candidate_view_refs=([observation_view_ref]
                                     if observation_view_ref else []),
                supervision=dict(
                    kind='lw-role-decision-supervision-0.1',
                    view_refs=([observation_view_ref]
                               if observation_view_ref else []),
                    self_contained_input_output=bool(observation_view_ref),
                    label_scope='runtime_tool_observation',
                    model_generated=False, runtime_assembled=True,
                    negative_control=False, training_eligible=False)))
        self.request_refs.append(l0_result['result_ref'])
        if outcome.get('status') == 'RECOVERABLE':
            self.queue.feedback_from_upstream(
                self.current, request_id=request_id,
                revision=current['revision'],
                message_id='feedback:' + self.current + ':' + request_id,
                upstream_work_item_id=l0_id,
                feedback=dict(request_id=request_id,
                              evidence_ref=evidence.get('evidence_ref'),
                              status='RECOVERABLE', training_eligible=False))
            resumed = self.queue.claim(current['role'])
            if resumed is None or resumed['work_item_id'] != self.current:
                raise ValueError('suspended role was not resumed')

    def operator_answer(self, request_id):
        if self.current is None:
            return None
        item = self.queue.get(self.current)
        feedback = item.get('feedback') or {}
        if (feedback.get('request_id') != request_id
                or feedback.get('status') != 'OPERATOR_ANSWER'):
            return None
        answer = self.store.get('raw', feedback.get('answer_ref'))
        if (not isinstance(answer, dict)
                or answer.get('kind') != 'role-operator-answer'
                or answer.get('decision') != 'ACCEPTED'
                or answer.get('run_id') != self.run_id
                or answer.get('task_id') != self.job['id']
                or answer.get('work_item_id') != self.current
                or answer.get('request_id') != request_id
                or answer.get('training_eligible') is not False
                or not answer.get('source') or 'value' not in answer):
            raise ValueError('operator answer provenance is invalid')
        return dict(value=answer['value'], source=answer['source'])

    def finish(self, result):
        status = result.get('status')
        if self.current is not None:
            current = self.queue.get(self.current)
            if current['status'] == 'CLAIMED' and status == 'PASS':
                self._finish_current(verification=result.get('verification') or 'PASS')
            elif current['status'] == 'CLAIMED':
                self.queue.fail(self.current, error=ValueError(status or 'FAILED'))
        if status == 'PASS' and self.parent is not None:
            work_id = self._work_id('L0')
            child = dict(work_item_id=work_id, task_id=self.job['id'], role='L0',
                         node_id=self.job['id'], invocation_id='lw-d-delivery:' + self.job['id'],
                         candidate_id='delivery', revision=self.job['base_revision'])
            self.queue.submit_downstream(self.parent,
                                         message_id='downstream:' + work_id, **child)
            claimed = self.queue.claim('L0')
            if claimed is None or claimed['work_item_id'] != work_id:
                raise ValueError('L0 delivery work was not claimable')
            delivery_view_ref = None
            if self.runtime is not None:
                parent = self.all_view_refs[-1] if self.all_view_refs else None
                try:
                    delivery_view_ref, _ = record_role_decision_candidate(
                        self.store, run_id=self.run_id, task_id=self.job['id'],
                        role='L0', invocation_id='lw-d-delivery:' + self.job['id'],
                        call_kind='deterministic_delivery', attempt=1,
                        projection=None, projection_ref=None,
                        message={'content': dict(
                            kind='l0_final_delivery', status='DELIVERED',
                            delivery_ref=result.get('delivery_ref'),
                            target=self.job['id'])},
                        raw_ref=None, parent=parent,
                        parent_refs=[parent] if parent else (),
                        source_refs=self._source_refs(),
                        versions=self.runtime.trajectory.view_versions({}),
                        model_generated=False, transport='deterministic-delivery',
                        label_scope='runtime_assembly_only',
                        purpose='layered_trace', runtime_assembled=True,
                        negative_control=False)
                    self.all_view_refs.append(delivery_view_ref)
                except Exception:
                    delivery_view_ref = None
            done = self.queue.complete(
                work_id, message_id='complete:' + work_id,
                candidate_record=self._candidate(
                    verification='DETERMINISTIC_DELIVERY',
                    runtime_assembly=dict(delivery_ref=result.get('delivery_ref'),
                                          delivery_view_ref=delivery_view_ref,
                                          model_generated=False,
                                          runtime_assembled=True,
                                          not_teacher_supervision=True,
                                          injected_ids_are_semantic_judgment=False)))
            self.completed.append(done['result_ref'])
        return dict(queue_version='role-queue-0.1',
                    candidate_refs=list(self.completed),
                    queue_states={role: self.queue.counts(role)
                                  for role in ('L0', 'L1', 'L2', 'L3')},
                    training_eligible=False)
