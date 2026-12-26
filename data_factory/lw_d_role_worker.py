"""Single-worker queue adapter for the existing LW-D role projections.

This adapter stores candidate evidence only.  It grants no training, source
admission, or semantic verification status beyond the existing LW-D gates.
"""
from __future__ import annotations

from .common.schema import digest
from .role_queue import RoleQueue


class LwDRoleWorker:
    def __init__(self, store, *, run_id, job, max_claims):
        if (job.get('source_kind') not in {'local_authored_smoke',
                                           'local_authored_trial10'}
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
        self.source_evidence = dict(source_ref=source_ref, review_ref=review_ref,
                                    authority='validated-private-lw-d-manifest')

    def _work_id(self, role):
        return 'lw-d-role:' + digest([self.run_id, self.job['id'], role])

    def waits_for_feedback(self):
        return any((self.queue.get(self._work_id(role)) or {}).get('status') == 'WAITING'
                   for role in ('L1', 'L2', 'L3'))

    def _candidate(self, *, verification='UNKNOWN', runtime_assembly=None):
        return dict(
            teacher_content=dict(raw_model_refs=list(self.raw_model_refs),
                                 model_generated=bool(self.raw_model_refs)),
            runtime_assembly=runtime_assembly or dict(
                projection_ref=self.projection_ref,
                message_ref=(self.store.artifact(self.message)
                             if self.message is not None else None),
                model_generated=False,
                injected_ids_are_semantic_judgment=False),
            tool_observations=list(self.request_refs),
            verification=dict(status=verification),
            soft_evaluation=dict(status='UNSCORED'),
            admission=dict(status='NOT_ADMITTED', training_eligible=False))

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

    def _remember_raw(self, task_id, role, attempt, call_kind):
        call = self.queue.ledger.get(self.queue.ledger.idempotency_key(
            self.run_id, task_id, role, attempt, call_kind))
        raw_ref = (call or {}).get('raw_ref')
        if raw_ref and raw_ref not in self.raw_model_refs:
            self.raw_model_refs.append(raw_ref)

    def invoke(self, runtime, role, projection, *, trajectory_id, invocation_id,
               task_id, attempt, call_kind, response_schema, validator,
               system_prompt):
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
            validator=validator, system_prompt=system_prompt)
        self._remember_raw(task_id, role, attempt, call_kind)
        self.after_invoke(message)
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
        result = runtime.resume_information(recovery, projection, **details)
        self._remember_raw(recovery['task_id'], recovery['role'],
                           details['attempt'], 'compensation')
        self.after_invoke(result)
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
        l0_result = self.queue.complete(
            l0_id, message_id='complete:' + l0_id,
            candidate_record=dict(
                teacher_content=dict(model_generated=False),
                runtime_assembly=dict(request_id=request_id,
                                      evidence_ref=evidence.get('evidence_ref'),
                                      model_generated=False),
                tool_observations=[evidence.get('evidence_ref')]
                if evidence.get('evidence_ref') else [],
                verification=dict(status=outcome.get('status') or 'UNKNOWN'),
                soft_evaluation=dict(status='UNSCORED'),
                admission=dict(status='NOT_ADMITTED', training_eligible=False)))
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
            done = self.queue.complete(
                work_id, message_id='complete:' + work_id,
                candidate_record=self._candidate(
                    verification='DETERMINISTIC_DELIVERY',
                    runtime_assembly=dict(delivery_ref=result.get('delivery_ref'),
                                          model_generated=False)))
            self.completed.append(done['result_ref'])
        return dict(queue_version='role-queue-0.1',
                    candidate_refs=list(self.completed),
                    queue_states={role: self.queue.counts(role)
                                  for role in ('L0', 'L1', 'L2', 'L3')},
                    training_eligible=False)
