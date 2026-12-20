"""Independent append-only repair work, never a Runtime or training label gate."""
import copy
import fcntl
from .common.schema import canonical, digest, validate
from .common.feedback import public_feedback
from .teacher_tools import public

VERSION = 'teacher-harness-0.1.3'


def attribution(feedback, *, verification_mode=None):
    verification = feedback.get('verification') or {}
    if verification.get('executed') and verification.get('status') == 'FAIL':
        return 'MODEL_ERROR', ('independent-finite-counterexample' if verification_mode == 'independent-local-cases' else 'synthetic-counterexample-only')
    category = feedback.get('category')
    if category in {'STATIC_SEMANTIC_ERROR', 'MODEL_ERROR'}:
        return 'MODEL_ERROR', 'candidate-static-defect; no general model-quality claim'
    if category in {'PROTOCOL_ERROR', 'PERMISSION', 'PERMISSION_DENIED'}:
        return 'PROTOCOL_ERROR', 'observed-protocol-or-permission-rejection'
    if category in {'CONFIGURATION_BLOCKED', 'INFRASTRUCTURE_ERROR'}:
        return category, 'tool-or-operator-block; not a business counterexample'
    preparation = feedback.get('preparation') or {}
    if preparation.get('category') in {'CONFIGURATION_BLOCKED', 'INFRASTRUCTURE_ERROR'}:
        return preparation['category'], 'preparation blocked; no model counterexample'
    if preparation.get('status') == 'FAIL' and preparation.get('category') == 'STATIC_SEMANTIC_ERROR':
        return 'MODEL_ERROR', 'candidate-link-defect'
    validation = feedback.get('validation') or preparation.get('validation')
    if validation and validation['gates']['enter_behavior'] == 'FAIL':
        return 'MODEL_ERROR', 'candidate-static-defect'
    if feedback.get('gate') == 'UNKNOWN' or category in {'REASONABLE_UNKNOWN', 'VALIDATION_UNKNOWN'}:
        return 'REASONABLE_UNKNOWN', 'insufficient-evidence; not an error label'
    return 'UNATTRIBUTED', 'no reliable evidence for blame'


def _without_ids(value):
    if isinstance(value, list):
        return [_without_ids(row) for row in value]
    if isinstance(value, dict):
        return {k: _without_ids(v) for k, v in value.items() if k != 'id'}
    return value


class RepairQueue:
    def __init__(self, store):
        self.store = store

    def enqueue(self, *, run_id, task_id, target, failure_id, failure, before_ref, after_ref,
                context_ref, candidate_ref=None, observation_refs=(), validator_refs=(),
                source_record_id=None, mode='unknown', verification_mode=None):
        public(self.store.read(context_ref))
        for ref in [before_ref, after_ref, candidate_ref, *observation_refs, *validator_refs]:
            if ref:
                self.store.read(ref)
        category, scope = attribution(failure, verification_mode=verification_mode)
        item_id = 'repair:' + digest([run_id, task_id, failure_id])
        row = dict(kind='teacher-repair-item', version=VERSION, item_id=item_id, run_id=run_id,
            task_id=task_id, target=target, failure_id=failure_id, category=category, attribution_scope=scope,
            failure=copy.deepcopy(failure), before_ref=before_ref, after_ref=after_ref, context_ref=context_ref,
            candidate_ref=candidate_ref, observation_refs=list(observation_refs), validator_refs=list(validator_refs),
            source_record_id=source_record_id, mode=mode,
            initial_status='READY' if category in {'MODEL_ERROR', 'PROTOCOL_ERROR'} else
                           'BLOCKED' if category in {'CONFIGURATION_BLOCKED', 'INFRASTRUCTURE_ERROR'} else 'DEFERRED',
            training_eligible=False, automatic_negative=False)
        validate('repair_item_v013', row)
        self.store.append('raw', item_id, row)
        return row

    def item(self, item_id):
        row = self.store.get('raw', item_id)
        if not row or row.get('kind') != 'teacher-repair-item':
            raise KeyError('unknown repair item')
        validate('repair_item_v013', row)
        return row

    def events(self, item_id):
        self.item(item_id)
        rows = [row for row in self.store.records('raw')
                if row.get('kind') == 'teacher-repair-event' and row.get('item_id') == item_id]
        rows.sort(key=lambda row: row['sequence'])
        previous = None
        for index, row in enumerate(rows):
            value = {k: v for k, v in row.items() if k != 'event_id'}
            if row['sequence'] != index or row['previous'] != previous or row['event_id'] != 'repair-event:' + digest(value):
                raise ValueError('repair queue event chain is inconsistent')
            previous = row['event_id']
        return rows

    def _append(self, item_id, event_type, operation_id, payload):
        lock = self.store.root / ('repair-queue-' + digest(item_id) + '.lock')
        with lock.open('a+') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            history = self.events(item_id)
            previous = next((row for row in history if row['operation_id'] == operation_id), None)
            if previous is not None:
                if previous['event_type'] != event_type or previous['payload'] != payload:
                    raise ValueError('repair operation ID reused with different immutable evidence')
                return previous
            event = dict(kind='teacher-repair-event', item_id=item_id, sequence=len(history),
                previous=history[-1]['event_id'] if history else None, event_type=event_type,
                operation_id=operation_id, payload=payload, training_eligible=False, automatic_negative=False)
            event['event_id'] = 'repair-event:' + digest(event)
            self.store.append('raw', event['event_id'], event)
            return event

    def add_candidate(self, item_id, candidate, *, operation_id, origin='operator'):
        self.item(item_id)
        public(candidate)
        return self._append(item_id, 'CANDIDATE', operation_id,
            dict(candidate_ref=self.store.artifact(candidate), origin=origin, submitted=False, verified=False))

    def add_static_observation(self, item_id, observation, *, operation_id):
        public(observation)
        return self._append(item_id, 'STATIC_OBSERVATION', operation_id,
                            dict(observation_ref=self.store.artifact(observation), independent_evidence=False))

    def add_repair_event(self, item_id, event_type, *, operation_id, payload):
        """Append an immutable attempt/result/blocked event to one queued item.

        These events are audit-only: they never submit a Workspace action,
        create independent verification evidence, or resolve the queue item.
        """
        if event_type not in {'REPAIR_ATTEMPT', 'REPAIR_RESULT', 'BLOCKED'}:
            raise ValueError('unknown repair event type')
        if not isinstance(payload, dict):
            raise ValueError('repair event payload must be an object')
        self.item(item_id)
        public(payload)
        return self._append(item_id, event_type, operation_id, copy.deepcopy(payload))

    def _record(self, record_id):
        record = self.store.get('workspace_events', record_id)
        if record is None or record.get('sha256') != digest({k: v for k, v in record.items() if k != 'sha256'}):
            raise ValueError('followup requires an intact stored Workspace event')
        before, after = self.store.read(record['before_ref']), self.store.read(record['after_ref'])
        snapshot = self.store.read(record['snapshot_ref'])
        if snapshot['state'] != after or before['root'] != after['root']:
            raise ValueError('followup snapshot continuity is invalid')
        return record, before, after

    def _run_member(self, item, record_id):
        head = 'workspace-v012:' + digest(item['run_id'])
        with self.store.connect() as db:
            saved = db.execute('SELECT revision FROM heads WHERE name=?', (head,)).fetchone()
        checkpoint = self.store.read(saved[0]) if saved else {}
        if checkpoint.get('run_id') != item['run_id'] or not any(
                row.get('id') == record_id for row in checkpoint.get('records', [])):
            raise ValueError('repair evidence is not a committed event of the original run')

    def attach_formal_candidate(self, item_id, candidate_event_id, record_id):
        item = self.item(item_id)
        event = next((row for row in self.events(item_id) if row['event_id'] == candidate_event_id and row['event_type'] == 'CANDIDATE'), None)
        if event is None:
            raise ValueError('candidate must already belong to this repair item')
        self._run_member(item, record_id)
        record, before, after = self._record(record_id)
        action = record.get('action') or {}
        if action.get('action') != 'IMPLEMENT' or action.get('target') != item['target'] or record['gate'] != 'PASS':
            raise ValueError('repair candidate requires a successful formal IMPLEMENT')
        failed_after = self.store.read(item['after_ref'])
        prefix = failed_after['history']
        if before['history'][:len(prefix)] != prefix:
            raise ValueError('repair implementation is not a continuation of the failed branch')
        candidate = self.store.read(event['payload']['candidate_ref'])
        if not isinstance(candidate, dict):
            raise ValueError('formal repair candidate must be a structured proposal')
        if candidate.get('kind') == 'workspace_action':
            candidate = candidate['action']
        if candidate.get('target', item['target']) != item['target']:
            raise ValueError('repair candidate belongs to a different target')
        plan = action.get('params', {}).get('plan')
        candidate_plan = candidate.get('plan') or candidate.get('params', {}).get('plan')
        if plan and plan.get('kind') == 'bir':
            bundle = plan.get('bundle') or self.store.read(plan['bundle_ref'])
            body = next(iter(bundle['bir'].values()))
            proposed = candidate.get('body') or candidate.get('params', {}).get('body')
            function = candidate.get('function') or candidate.get('params', {}).get('function')
            matches = candidate_plan == plan or (proposed is not None and function == plan['function']
                and _without_ids(body) == _without_ids(proposed))
        else:
            proposed = candidate.get('plan') or candidate.get('params', {}).get('plan')
            matches = proposed == plan and plan is not None
        if not matches:
            raise ValueError('formal implementation does not match the recorded repair candidate')
        return self._append(item_id, 'FORMAL_CANDIDATE', 'formal:' + record_id,
                            dict(candidate_event_id=candidate_event_id, record_id=record_id))

    def followup(self, item_id, record_id):
        item = self.item(item_id)
        self._run_member(item, record_id)
        record, before, after = self._record(record_id)
        original = self.store.read(item['before_ref'])
        if before['root'] != original['root']:
            raise ValueError('verification belongs to a different task root')
        candidates = [event for event in self.events(item_id) if event['event_type'] == 'FORMAL_CANDIDATE']
        related = False
        for event in candidates:
            _, _, installed = self._record(event['payload']['record_id'])
            prefix = installed['history']
            installed_node = installed['nodes'].get(item['target'], {})
            current_node = after['nodes'].get(item['target'], {})
            if (before['history'][:len(prefix)] == prefix and
                    installed_node.get('implementation') == current_node.get('implementation')):
                related = True
        root = after['nodes'].get(item['target'], {})
        resolved = bool(related and record.get('terminal') == 'PASS'
            and record.get('verification_mode') == 'independent-local-cases'
            and (root.get('verification') or {}).get('status') == 'PASS'
            and root['verification'].get('executed') and root['status'] == 'CLOSED')
        return self._append(item_id, 'RESOLVED' if resolved else 'FOLLOWUP', 'followup:' + record_id,
                            dict(record_id=record_id, independent=record.get('verification_mode') == 'independent-local-cases',
                                 executed=bool((root.get('verification') or {}).get('executed')), related_candidate=related))

    def pending(self):
        result = []
        for row in self.store.records('raw'):
            if row.get('kind') != 'teacher-repair-item':
                continue
            events = self.events(row['item_id'])
            if not any(event['event_type'] == 'RESOLVED' for event in events):
                result.append(dict(row, queue_status=events[-1]['event_type'] if events else row['initial_status'], event_count=len(events)))
        return result

    def public_packet(self, item_id):
        item = self.item(item_id)
        # Never expose before/after snapshots, evaluator cases, run signatures or
        # arbitrary queue refs as a new source-reading permission.
        context = public(self.store.read(item['context_ref']))
        candidate = self.store.read(item['candidate_ref']) if item['candidate_ref'] else None
        try:
            public(candidate)
        except ValueError:
            candidate = None
        reports = []
        for ref in item['validator_refs']:
            report = self.store.read(ref)
            reports.append({key: report[key] for key in ('gates', 'diagnostics', 'versions', 'environment') if key in report})
        packet = dict(item_id=item_id, category=item['category'], attribution_scope=item['attribution_scope'],
            target=item['target'], visible=context, last_failed_candidate=candidate,
            failure=public_feedback({key: value for key, value in item['failure'].items()
                if key in {'stage', 'category', 'reason', 'error_type', 'details', 'gate', 'validation', 'preparation', 'verification', 'blockers', 'recovery'}}),
            observations=[public(self.store.read(ref)) for ref in item['observation_refs']],
            validation=reports, approval='pending', independent_verification_required=True)
        return public(packet)


    def capture_runner(self, runner, task_id):
        """Idempotently index failed formal events without new Runtime behavior.

        Internal exploration observations remain linked through checkpoint refs;
        an operator may enqueue individual observations with enqueue().
        """
        items = []
        for record in runner.data['records']:
            if record.get('gate') not in {'FAIL', 'UNKNOWN'} or 'before_ref' not in record:
                continue
            proposal = self.store.get('raw', 'protocol-proposal:' + record['id']) or {}
            context_ref = proposal.get('context_ref')
            if not context_ref:
                continue  # no approved public context: never substitute a private snapshot
            feedback = copy.deepcopy(record.get('feedback') or {})
            feedback.setdefault('gate', record['gate'])
            if proposal.get('category'):
                feedback['category'] = proposal['category']
            after = self.store.read(record['after_ref'])
            action = record.get('action') or {}
            verification = after['nodes'].get(action.get('target'), {}).get('verification')
            if verification:
                feedback['verification'] = verification
            reports = []
            for node in after['nodes'].values():
                validation = (node.get('implementation') or {}).get('validation')
                if validation and validation.get('report_ref'):
                    reports.append(validation['report_ref'])
            if (proposal.get('validation') or {}).get('report_ref'):
                reports.append(proposal['validation']['report_ref'])
            checkpoint = proposal.get('wire_receipt', {}).get('checkpoint_ref')
            observations = []
            if checkpoint:
                state = self.store.read(checkpoint)
                for turn in state.get('history', []):
                    if turn.get('observation'):
                        observations.append(self.store.artifact(public(turn['observation'])))
            items.append(self.enqueue(run_id=runner.run_id, task_id=task_id,
                target=action.get('target') or after['root'], failure_id=record['id'], failure=feedback,
                before_ref=record['before_ref'], after_ref=record['after_ref'], context_ref=context_ref,
                candidate_ref=proposal.get('proposal_ref'), observation_refs=observations,
                validator_refs=sorted(set(reports)), source_record_id=record['id'],
                mode=record.get('mode', 'unknown'), verification_mode=record.get('verification_mode')))
        return items


    def capture_exploration(self, runner, task_id):
        """Index internal failures even when the final formal action succeeds."""
        items = []
        for record in runner.data['records']:
            proposal = self.store.get('raw', 'protocol-proposal:' + record['id']) or {}
            receipt = proposal.get('wire_receipt') or {}
            if not receipt.get('checkpoint_ref') or not proposal.get('context_ref'):
                continue
            state = self.store.read(receipt['checkpoint_ref'])
            observed = []
            for turn_index, turn in enumerate(state.get('history', [])):
                observation = turn.get('observation')
                if observation:
                    observed.append(self.store.artifact(public(observation)))
                if not turn.get('error') and (not observation or observation.get('status') not in {'FAIL', 'UNKNOWN'}):
                    continue
                data = (observation or {}).get('data') or {}
                failure = copy.deepcopy(turn.get('error') or (observation or {}).get('error')
                    or data.get('observation') or data.get('preparation') or {})
                failure.update({key: data[key] for key in ('validation', 'preparation') if key in data})
                failure.setdefault('gate', (observation or {}).get('status', 'FAIL'))
                output = turn.get('output')
                args = output.get('arguments', {}) if isinstance(output, dict) else {}
                args = args if isinstance(args, dict) else {}
                candidate = args.get('candidate')
                candidate = candidate if isinstance(candidate, dict) else None
                if not candidate and args.get('candidate_id'):
                    owned = next((row for row in self.store.records('raw')
                        if row.get('scope') == receipt.get('scope') and row.get('candidate_id') == args['candidate_id']
                        and row.get('candidate_ref') is not None), None)
                    if owned and owned.get('candidate_ref'):
                        candidate = self.store.read(owned['candidate_ref'])
                        candidate = candidate if isinstance(candidate, dict) else None
                target = (candidate or {}).get('target') or args.get('target') or runner.workspace.state['root']
                validation = data.get('validation') or (data.get('preparation') or {}).get('validation') or {}
                items.append(self.enqueue(run_id=runner.run_id, task_id=task_id, target=target,
                    failure_id=turn['attempt_id'], failure=failure, before_ref=record['before_ref'],
                    after_ref=record['before_ref'], context_ref=proposal['context_ref'],
                    candidate_ref=self.store.artifact(candidate if candidate else output) if output is not None else turn.get('proposal_ref'),
                    observation_refs=observed[:], validator_refs=[validation['report_ref']] if validation.get('report_ref') else [],
                    source_record_id=record['id'], mode=record.get('mode', 'unknown')))
                item = items[-1]
                failed_id = (candidate or {}).get('candidate_id')
                for later in state.get('history', [])[turn_index + 1:]:
                    replacement = later.get('output')
                    replacement = replacement if isinstance(replacement, dict) else {}
                    if (replacement.get('kind') == 'bir_body' and replacement.get('target') == target
                            and failed_id and replacement.get('repair_of') == failed_id):
                        self.add_candidate(item['item_id'], replacement,
                            operation_id='exploration-repair:' + later['attempt_id'], origin='teacher-exploration-unverified')
                    if later.get('observation'):
                        self.add_static_observation(item['item_id'], later['observation'],
                            operation_id='exploration-observation:' + later['attempt_id'])
        return items

    def reconcile(self, items, records):
        """Record subsequent candidates and actual followups; never infer recovery
        from a static pass, unrelated beam or merely generated replacement."""
        for item in items:
            for record in records:
                action = record.get('action') or {}
                failed = self.store.read(item['after_ref'])
                before = self.store.read(record['before_ref']) if record.get('before_ref') else None
                if before is None or before['history'][:len(failed['history'])] != failed['history']:
                    continue
                if action.get('action') == 'IMPLEMENT' and action.get('target') == item['target'] and record.get('gate') == 'PASS':
                    proposal = self.store.get('raw', 'protocol-proposal:' + record['id']) or {}
                    if not proposal.get('proposal_ref'):
                        continue
                    candidate = self.store.read(proposal['proposal_ref'])
                    event = self.add_candidate(item['item_id'], candidate,
                        operation_id='observed-formal:' + record['id'], origin='formal-continuation-unverified')
                    try:
                        self.attach_formal_candidate(item['item_id'], event['event_id'], record['id'])
                    except ValueError:
                        # Candidate stays available for audit, but cannot count as recovery.
                        continue
                if record.get('terminal') == 'PASS':
                    try:
                        self.followup(item['item_id'], record['id'])
                    except ValueError:
                        continue
