"""Bounded teacher exploration as an AssemblyPolicy producer, outside Runtime.

Nothing here advances Workspace, executes business candidates or grants evidence.
Model/HTTP access exists only through an explicitly injected producer.
"""
import copy
import fcntl
import time
import traceback
from pathlib import Path

from .common.schema import ROOT, canonical, digest, parse, schema, validate
from .common.feedback import ConstraintError, failure, ProposalError
from .common.storage import safe
from .teacher_tools import TeacherTools, TOOL_POLICY, public
from .teacher_deadline import deadline, DeadlineUnavailable
from .teacher_suggestions import stage_suggestion
from .teacher_budget import ModelBudget, commit_reserve
from .teacher_actions import PrimitiveActionSequence
from .teacher_candidates import candidate_key, normalized_candidate, resolve_candidate, available_candidate_ids
from .teacher_schema import validate_exploration
from .repair_teacher import is_repairable_failure
from .repair_wiring import RepairBridge, failure_for_repair

DEFAULT_LIMITS = dict(max_model_calls=8, max_tool_calls=16, max_tokens=32768,
    token_reservation=4096, max_seconds=120, model_timeout_seconds=30,
    max_candidates=6, max_suggestions=3, max_tool_cost=32, max_transcript_bytes=524288, max_global_model_calls=12)


class TeacherHarness:
    """Implements producer.propose; wrap in AssemblyPolicy before SearchRunner."""
    name = 'bounded-exploring-teacher-v012'

    def __init__(self, store, producer, contracts, *, queries=None, limits=None,
                 tool_permissions=None, exact_fixture_domain=False, allow_suggestions=True,
                 run_id=None, repair_adapter=None):
        # Legacy Workspace/Protocol adapters validate a different input envelope
        # and return bare actions. They were already explicitly authorized by
        # their constructors; reuse their Client configuration/transport through
        # the exploration adapter without enabling its network configuration.
        from .runner_v012 import WorkspacePolicy
        from .protocol_teacher import ProtocolTeacher
        self.adapted_from = None
        if type(producer) in {WorkspacePolicy, ProtocolTeacher}:
            from .teacher_client import ExplorationClient
            self.adapted_from = type(producer).__name__
            producer = ExplorationClient(producer.client, allow_network=True)
        self.store, self.producer = store, producer
        self.contracts = copy.deepcopy(contracts)
        self.queries = queries
        self.allow_suggestions = bool(allow_suggestions)
        self.tool_permissions = tuple(tool_permissions) if tool_permissions is not None else None
        self.exact_fixture_domain = exact_fixture_domain
        self.limits = dict(DEFAULT_LIMITS, **(limits or {}))
        if set(self.limits) != set(DEFAULT_LIMITS):
            raise ValueError('unknown exploration budget')
        for key, value in self.limits.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError('positive exploration budget required: ' + key)
            if key not in {'max_seconds', 'model_timeout_seconds'} and type(value) is not int:
                raise ValueError('integer exploration budget required: ' + key)
        client = getattr(producer, 'client', None)
        if client is not None and client.store.root != store.root:
            raise ValueError('exploration producer and search must share the budget/evidence Store')
        self.mode = getattr(producer, 'mode', 'mock')
        self.run_id = run_id
        self.repair_adapter = repair_adapter
        self._repair_bridge = None
        self.fingerprint = digest(dict(producer=getattr(producer, 'fingerprint', None),
            adapted_from=self.adapted_from, contracts=contracts, limits=self.limits, allow_suggestions=self.allow_suggestions, permissions=sorted(self.tool_permissions) if self.tool_permissions is not None else None,
            fixture_domain=exact_fixture_domain, queries=queries.fingerprint if queries else None,
            sources={name: (ROOT / 'data_factory' / name).read_text() for name in
                     ('teacher_harness.py', 'teacher_tools.py', 'teacher_schema.py', 'teacher_suggestions.py', 'teacher_deadline.py', 'teacher_budget.py', 'teacher_actions.py', 'teacher_candidates.py')},
            schema=schema('teacher_exploration_v012'), prompt=(ROOT / 'prompts/teacher_exploration_v012.md').read_text()))
        self.receipts = {}
        self.model_budget = ModelBudget(store, self.limits['max_global_model_calls'], client)
        self.actions = PrimitiveActionSequence(store, self.fingerprint)

    def receipt(self, sample_id):
        return copy.deepcopy(self.receipts.get(sample_id, {}))

    def _get_repair_bridge(self):
        if self.repair_adapter is False:
            return None
        if self._repair_bridge is None:
            self._repair_bridge = RepairBridge(self.store, self.repair_adapter)
        return self._repair_bridge

    @staticmethod
    def _repair_summary(outcome, item):
        keys = ('status', 'verified', 'reason', 'reasons', 'item_id', 'operation_id',
                'repair_trace_ref', 'candidate_ref', 'candidate_event_id', 'transport', 'error_type')
        summary = {key: copy.deepcopy(outcome[key]) for key in keys if key in outcome}
        summary.setdefault('item_id', item['item_id'])
        summary['training_eligible'] = False
        return summary

    def propose(self, visible, *, sample_id, candidate_index, call_index):
        public(visible)
        identity = digest([sample_id, self.fingerprint, visible])
        head = 'teacher-exploration:' + digest(sample_id)
        tools = TeacherTools(self.store, visible, self.contracts, scope=identity, queries=self.queries,
                             permissions=self.tool_permissions, exact_fixture_domain=self.exact_fixture_domain)
        lock = self.store.root / ('teacher-exploration-' + digest(sample_id) + '.lock')
        with lock.open('a+') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            with self.store.connect() as db:
                saved = db.execute('SELECT revision FROM heads WHERE name=?', (head,)).fetchone()
            pointer = saved[0] if saved else None
            state = self.store.read(pointer) if pointer else dict(identity=identity, status='OPEN',
                model_calls=0, tool_calls=0, tokens=0, known_tokens=0, missing_usage=0,
                seconds=0.0, tool_cost=0, candidate_keys=[], suggestions=0, history=[], pending=None,
                failure_ids=[], mode='EXPLORE', stagnant=0, seen_outputs=[], network_calls=0, training_eligible=False)
            if state['identity'] != identity:
                raise ValueError('exploration resume context/producer/config changed; use a new sample ID')
            if state.get('producer_state') is not None and hasattr(self.producer, 'restore_runtime_state'):
                self.producer.restore_runtime_state(state['producer_state'])
            def save():
                nonlocal pointer
                if hasattr(self.producer, 'runtime_state'):
                    state['producer_state'] = self.producer.runtime_state()
                pointer = self.store.commit(head, pointer, state)
                self.receipts[sample_id] = dict(scope=identity, checkpoint_ref=pointer,
                    exploration_counts=dict({key: state[key] for key in ('model_calls', 'network_calls', 'tool_calls', 'tokens', 'known_tokens', 'missing_usage', 'seconds', 'tool_cost', 'suggestions')}, candidates=len(state['candidate_keys'])),
                    candidates=len(state['candidate_keys']))
            if state['pending'] is not None:
                # Never repeat a possibly consumed model call. Raw turn evidence is
                # retained even if interruption preceded the checkpoint update.
                pending = state['pending']
                recovered = self.store.get('raw', tools._key('tool', pending['call_id'])) if pending['kind'] == 'tool' else None
                if recovered is not None:
                    state['history'].append(dict(attempt_id=pending['attempt_id'], output=recovered['call'], observation=recovered['result']))
                    if recovered['result']['status'] != 'OK':
                        state['failure_ids'].append(pending['call_id'])
                else:
                    interrupted = dict(kind='interrupted', attempt_id=pending['attempt_id'],
                                       reason='reserved exploration operation interrupted; budget retained')
                    state['history'].append(interrupted)
                    state['failure_ids'].append(pending['attempt_id'])
                raw_turn = self.store.get('raw', pending['attempt_id'])
                recovered_response = self.store.read(raw_turn['response_ref']) if raw_turn and raw_turn.get('response_ref') else {}
                settlement = self.store.get('raw', pending['attempt_id'] + ':settlement')
                error_record = self.store.get('raw', pending['attempt_id'] + ':error') or {}
                if not recovered_response.get('usage') and error_record.get('usage'):
                    recovered_response['usage'] = error_record['usage']
                usage = recovered_response.get('usage') or {}
                tokens = settlement['known_tokens'] if settlement else usage.get('total_tokens')
                if recovered_response.get('replay'):
                    tokens = 0
                if type(tokens) is not int or tokens < 0:
                    tokens = None
                if tokens is not None:
                    state['known_tokens'] += tokens
                    state['tokens'] += tokens - self.limits['token_reservation']
                else:
                    state['missing_usage'] += 1
                receipt = (raw_turn or {}).get('wire_receipt') or {}
                request_hash = receipt.get('request_hash')
                state['network_calls'] += 0 if recovered_response.get('replay') else sum(row.get('kind') == 'teacher-http-attempt' and row.get('transport') == 'http' and (row.get('sample_id') == pending['attempt_id'] or bool(request_hash) and row.get('request_hash') == request_hash) for row in self.store.records('raw'))
                if settlement:
                    if settlement.get('producer_state') is not None and hasattr(self.producer, 'restore_runtime_state'):
                        self.producer.restore_runtime_state(settlement['producer_state'])
                    state['seconds'] += settlement['seconds'] - pending.get('seconds_reserved', 0)
                else:
                    self.store.append('raw', pending['attempt_id'] + ':recovery', dict(
                        kind='teacher-model-recovery', attempt_id=pending['attempt_id'], known_tokens=tokens,
                        unknown_reserved_tokens=self.limits['token_reservation'] if tokens is None else 0,
                        time_reservation_retained=True, training_eligible=False))
                recovered_output = recovered_response.get('data')
                if isinstance(recovered_output, str):
                    recovered_output = parse(recovered_output)
                if isinstance(recovered_output, dict) and recovered_output.get('kind') == 'workspace_action' and not error_record and state['tokens'] <= min(self.limits['max_tokens'], visible.get('budget', {}).get('remaining_tokens', self.limits['max_tokens'])) and state['seconds'] <= min(self.limits['max_seconds'], visible.get('budget', {}).get('remaining_seconds', self.limits['max_seconds'])):
                    from .teacher_schema import exploration_schema
                    validate_exploration(recovered_output, exploration_schema(commit=True, candidate_ids=available_candidate_ids(tools.candidate_index(), visible.get('active_target') or visible['root'])))
                    resolved = resolve_candidate(recovered_output['action'], tools, visible)
                    action = self.actions.submit(resolved, visible, sample_id=sample_id)
                    state['final_response'] = dict(data=action, transport=recovered_response.get('transport', 'mock'),
                        generated_by='teacher' if action == resolved else 'harness-prerequisite',
                        sample_id=sample_id, usage={'total_tokens': state['known_tokens'] if not state['missing_usage'] else None},
                        exploration_counts=dict({key: state[key] for key in ('model_calls', 'network_calls', 'tool_calls', 'tokens', 'known_tokens', 'missing_usage', 'seconds', 'tool_cost')}, candidates=len(state['candidate_keys'])))
                    state['status'] = 'FINAL'
                recovered_error = error_record.get('error') or {}
                if recovered_error.get('reason') in {'call budget exhausted', 'paid budget exhausted'}:
                    state.update(status='BUDGET', reason=recovered_error['reason'])
                elif recovered_error.get('category') == 'CONFIGURATION_BLOCKED':
                    state.update(status='BLOCKED', reason=recovered_error['reason'])
                state['pending'] = None
                save()
            def local_response(action, reason=None):
                counts = {key: state[key] for key in ('model_calls', 'network_calls', 'tool_calls', 'tokens', 'known_tokens', 'missing_usage', 'seconds', 'tool_cost')}
                state['final_response'] = dict(data=action, transport='harness-local', sample_id=sample_id,
                    generated_by='harness', usage={'total_tokens': state['known_tokens'] if not state['missing_usage'] else None},
                    exploration_counts=dict(counts, candidates=len(state['candidate_keys'])))
                if reason is not None:
                    state['final_response']['budget_stop'] = dict(reason, category='HARNESS_BUDGET', generated_by='harness')
                state['status'] = 'FINAL'
                save()
                return state['final_response']
            def defer(reason):
                target = visible.get('active_target') or visible['root']
                return local_response(dict(version='workspace-0.1.2', action='DEFER', target=target,
                    base_revision=visible['base_revision'], obligations=visible['nodes'][target]['obligations'],
                    params={}, rationale=reason['reason']), reason)
            if state['status'] == 'FINAL':
                save()
                return dict(state['final_response'], replay=True)
            if state['status'] in {'BUDGET', 'BLOCKED'}:
                save()
                raise ProposalError(dict(stage='teacher.exploration', category='HARNESS_BUDGET' if state['status'] == 'BUDGET' else 'CONFIGURATION_BLOCKED',
                    reason=state['reason'], context_ref=self.store.artifact(visible),
                    exploration_counts=self.receipts[sample_id]['exploration_counts']))
            save()
            continuation = self.actions.continuation(visible)
            if continuation is not None:
                return local_response(continuation)
            while state['status'] == 'OPEN':
                remaining = min(self.limits['max_seconds'], visible.get('budget', {}).get('remaining_seconds', self.limits['max_seconds'])) - state['seconds']
                if (state['model_calls'] >= self.limits['max_model_calls'] or
                        state['tokens'] + self.limits['token_reservation'] > min(self.limits['max_tokens'], visible.get('budget', {}).get('remaining_tokens', self.limits['max_tokens'])) or remaining <= 0):
                    state.update(status='BUDGET', reason='teacher exploration model/token/time budget exhausted')
                    break
                if len(canonical(state['history']).encode()) > self.limits['max_transcript_bytes']:
                    state.update(status='BUDGET', reason='teacher exploration transcript budget exhausted')
                    break
                reserve = commit_reserve(visible)
                slots = min(self.model_budget.remaining(), self.limits['max_model_calls'] - state['model_calls'])
                shared = visible.get('budget', {})
                slots = min(slots, shared.get('remaining_calls', slots))
                estimated_tokens = max(self.limits['token_reservation'], state['known_tokens'] // max(1, state['model_calls']))
                available_tokens = min(self.limits['max_tokens'] - state['tokens'], shared.get('remaining_tokens', self.limits['max_tokens']) - state['tokens'])
                token_slots = available_tokens // estimated_tokens
                if min(slots, token_slots) <= reserve or remaining <= reserve * max(1, state['seconds'] / max(1, state['model_calls'])) or state['stagnant'] >= reserve:
                    state['mode'] = 'COMMIT'
                turn = state['model_calls']
                attempt_id = 'teacher-model:' + digest([identity, turn])
                reservation = self.model_budget.reserve(attempt_id)
                if not reservation['allowed']:
                    return defer(reservation)
                turn_seconds = min(remaining, self.limits['model_timeout_seconds'])
                state['model_calls'] += 1
                state['tokens'] += self.limits['token_reservation']
                state['seconds'] += turn_seconds
                state['pending'] = dict(attempt_id=attempt_id, kind='model', seconds_reserved=turn_seconds, tool_calls_before=state['tool_calls'])
                save()  # reserve before an injected producer could use a model
                started = time.monotonic()
                prompt_view = copy.deepcopy(visible)
                from .teacher_schema import exploration_schema
                menu = tools.definitions() if state['mode'] == 'EXPLORE' else []
                response_schema = exploration_schema([row['function']['name'] for row in menu],
                    allow_suggestions=self.allow_suggestions, commit=state['mode'] == 'COMMIT',
                    candidate_ids=available_candidate_ids(tools.candidate_index(), visible.get('active_target') or visible['root']))
                if self.actions.feedback is not None:
                    prompt_view['workflow_feedback'] = copy.deepcopy(self.actions.feedback)
                prompt_view['exploration'] = dict(version='teacher-exploration-0.1.2',
                    tools=menu, enabled_tools=[row['function']['name'] for row in menu], response_schema=response_schema, mode=state['mode'],
                    instruction='预算将尽，请提交正式动作' if state['mode'] == 'COMMIT' else 'Explore or submit a formal action',
                    candidates=[dict(row, validation_status=row['status']) for row in tools.candidate_index()],
                    history_index=[dict(attempt_id=row.get('attempt_id'), kind=(row.get('output') or {}).get('kind') if isinstance(row.get('output'), dict) else None) for row in state['history']],
                    history=copy.deepcopy(state['history'][-2:]), limits=copy.deepcopy(self.limits),
                    consumed={key: state[key] for key in ('model_calls', 'tool_calls', 'tokens', 'seconds', 'tool_cost')})
                response, output, raw_ref = None, None, None
                tool_reservation = 0

                def accept_output(candidate, transport_kind='mock', repair_meta=None):
                    nonlocal tool_reservation
                    candidate = parse(candidate) if isinstance(candidate, str) else candidate
                    public(candidate)
                    if state['mode'] == 'COMMIT' and candidate.get('kind') != 'workspace_action':
                        raise ValueError('预算将尽，请提交正式动作 (kind=workspace_action)')
                    validate_exploration(candidate, response_schema, name='teacher_exploration_v012:enabled-tools')
                    # A failed original attempt may already have written :protocol-pass
                    # before a downstream constraint error; the repaired acceptance is a
                    # separate immutable record and must not collide with it.
                    protocol_record_id = attempt_id + (':repair-protocol-pass' if repair_meta is not None else ':protocol-pass')
                    self.store.append('raw', protocol_record_id, dict(kind='teacher-protocol-pass',
                        scope=identity, attempt_id=attempt_id, mode=(self.mode if repair_meta is None else 'repair'),
                        training_eligible=False))
                    entry = dict(attempt_id=attempt_id, output=copy.deepcopy(candidate))
                    if repair_meta is not None:
                        entry['repair'] = copy.deepcopy(repair_meta)
                    kind = candidate['kind']
                    if kind == 'workspace_action':
                        resolved = resolve_candidate(candidate['action'], tools, visible)
                        state['final_response'] = dict(data=self.actions.submit(resolved, visible, sample_id=sample_id), transport=transport_kind,
                            usage=(response or {}).get('usage'), generated_by='teacher', sample_id=sample_id, exploration_ref=pointer)
                        if state['final_response']['data'] != resolved:
                            state['final_response'].update(generated_by='harness-prerequisite',
                                teacher_intent_ref=self.store.artifact(candidate['action']))
                        if repair_meta is not None:
                            state['final_response']['repair'] = copy.deepcopy(repair_meta)
                            state['final_response']['training_eligible'] = False
                        state['status'] = 'FINAL'
                    elif kind == 'bir_body':
                        key = candidate_key(candidate)
                        if key not in state['candidate_keys']:
                            if len(state['candidate_keys']) >= self.limits['max_candidates']:
                                raise ValueError('candidate budget exhausted')
                            state['candidate_keys'].append(key)
                        entry['candidate_ref'] = tools.register_candidate(candidate)
                        entry['observation'] = dict(status='STAGED', submitted=False, independent_evidence=False)
                    elif kind == 'primitive_suggestion':
                        if state['suggestions'] >= self.limits['max_suggestions']:
                            raise ValueError('Primitive suggestion budget exhausted')
                        state['suggestions'] += 1
                        entry['observation'] = stage_suggestion(self.store, candidate, scope=identity,
                            occurrence_id=attempt_id, visible=visible, failure_ids=state['failure_ids'])
                    elif kind == 'tool_call':
                        cached_tool = tools.cached(candidate)
                        if not cached_tool and state['tool_calls'] >= self.limits['max_tool_calls']:
                            raise ValueError('tool call budget exhausted')
                        units = 0 if cached_tool else TOOL_POLICY[candidate['tool']]['cost_units']
                        if state['tool_cost'] + units > self.limits['max_tool_cost']:
                            raise ValueError('tool cost budget exhausted')
                        args = candidate['arguments']
                        content_key = None
                        if candidate['tool'] in {'validate_body', 'validate_primitive_plan', 'translate_python_candidate'}:
                            checked = args.get('candidate') or (tools.candidate(args['candidate_id'])
                                if candidate['tool'] == 'validate_body' else args)
                            try:
                                content_key = candidate_key(checked)
                            except ValueError:
                                if candidate['tool'] != 'validate_primitive_plan':
                                    raise
                                # Preserve invalid-DAG structured preflight feedback.
                                content_key = digest(['invalid-plan', checked['target'], checked['plan']])
                            if content_key not in state['candidate_keys']:
                                if len(state['candidate_keys']) >= self.limits['max_candidates']:
                                    raise ValueError('candidate budget exhausted')
                                state['candidate_keys'].append(content_key)
                        state['tool_calls'] += int(not cached_tool)
                        state['tool_cost'] += units
                        available = self.limits['max_seconds'] - state['seconds'] + turn_seconds - (time.monotonic() - started)
                        tool_reservation = max(0, min(TOOL_POLICY[candidate['tool']]['timeout_seconds'], available))
                        state['seconds'] += tool_reservation
                        state['pending'] = dict(attempt_id=attempt_id, kind='tool', call_id=candidate['call_id'], seconds_reserved=turn_seconds + tool_reservation, tool_calls_before=state['tool_calls'] - int(not cached_tool))
                        save()
                        entry['observation'] = tools.call(candidate, seconds_remaining=tool_reservation)
                        if entry['observation']['status'] != 'OK':
                            state['failure_ids'].append(candidate['call_id'])
                    novelty = copy.deepcopy(candidate)
                    novelty.pop('call_id', None)
                    if kind == 'bir_body':
                        novelty = normalized_candidate(candidate)
                    elif kind == 'tool_call' and content_key is not None:
                        novelty = dict(tool=candidate['tool'], content_key=content_key)
                    key = digest(novelty)
                    state['stagnant'] = state['stagnant'] + 1 if key in state['seen_outputs'] else 0
                    if key not in state['seen_outputs']:
                        state['seen_outputs'].append(key)
                    state['history'].append(entry)

                try:
                    public(prompt_view)
                    self.store.append('raw', attempt_id + ':input', dict(kind='teacher-visible-input',
                        scope=identity, visible_ref=self.store.artifact(prompt_view),
                        mode=self.mode, producer_fingerprint=getattr(self.producer, 'fingerprint', None),
                        training_eligible=False))
                    with deadline(turn_seconds):
                        response = self.producer.propose(prompt_view, sample_id=attempt_id,
                            candidate_index=candidate_index, call_index=turn)
                    # Preserve the public proposal before parsing or schema checks.
                    output = response['data']
                    safe(output)
                    raw_ref = self.store.artifact(output)
                    self.store.append('raw', attempt_id, dict(scope=identity, turn=turn,
                        proposal_ref=raw_ref,
                        response_ref=self.store.artifact({key: response[key] for key in
                            ('data', 'request_hash', 'sample_id', 'provider', 'model', 'usage', 'attempts', 'transport', 'visible_ref', 'prompt_sha256', 'replay') if key in response}),
                        wire_receipt=self.producer.receipt(attempt_id) if hasattr(self.producer, 'receipt') else {},
                        training_eligible=False))
                    accept_output(output, response.get('transport', 'mock'))
                except (ValueError, KeyError, TypeError, IndexError, OSError, RuntimeError) as error:
                    # ValidationError.instance can point at prompt_view. Never
                    # put a live input/exception object back into its own history.
                    if response is None and isinstance(getattr(error, 'usage', None), dict):
                        response = {'usage': copy.deepcopy(error.usage)}
                    category = ('PROTOCOL_ERROR' if isinstance(error, PermissionError) else
                        'INFRASTRUCTURE_ERROR' if isinstance(error, (OSError, RecursionError)) else
                        'CONFIGURATION_BLOCKED' if isinstance(error, DeadlineUnavailable) else 'PROTOCOL_ERROR')
                    try:
                        detail = parse(canonical(public(failure(error, 'teacher.exploration', category))))
                        if isinstance(error, PermissionError) or 'target/revision is not current' in str(error):
                            detail.setdefault('details', {}).update(
                                hint='Use the current visible revision and target. If no staged candidate exists, submit full BIR body or Primitive plan.',
                                current_base_revision=visible['base_revision'],
                                active_target=visible.get('active_target') or visible['root'],
                                available_candidate_ids=available_candidate_ids(tools.candidate_index(), visible.get('active_target') or visible['root']))
                    except (ValueError, RecursionError):
                        detail = dict(stage='teacher.exploration', category='INFRASTRUCTURE_ERROR',
                            error_type=type(error).__name__, reason='cyclic, over-deep or private error diagnostics withheld')
                    # Forensic traceback: all frames, no locals, source lines,
                    # exception repr or credentials. Kept outside teacher input.
                    frames = []
                    for frame, lineno in traceback.walk_tb(error.__traceback__):
                        path = Path(frame.f_code.co_filename)
                        try:
                            filename = str(path.resolve().relative_to(ROOT))
                        except ValueError:
                            filename = path.name
                        frames.append(dict(file=filename, line=lineno, function=frame.f_code.co_name))

                    repaired = False
                    repair_summary = None
                    if is_repairable_failure(error):
                        bridge = self._get_repair_bridge()
                        if bridge is not None:
                            try:
                                failure_payload = failure_for_repair(error, 'teacher.exploration')
                                candidate_for_queue = None
                                if output is not None:
                                    try:
                                        candidate_for_queue = parse(canonical(public(output)))
                                    except (ValueError, TypeError, RecursionError):
                                        candidate_for_queue = None
                                item = bridge.enqueue_failure(
                                    run_id=self.run_id or sample_id, task_id=sample_id,
                                    target=visible.get('active_target') or visible['root'],
                                    failure_id=attempt_id, failure=failure_payload,
                                    before=prompt_view, after=prompt_view, context=prompt_view,
                                    candidate=candidate_for_queue, mode=self.mode,
                                    source_record_id=attempt_id)
                                def validate_repaired(candidate):
                                    public(candidate)
                                    if state['mode'] == 'COMMIT' and candidate.get('kind') != 'workspace_action':
                                        raise ValueError('预算将尽，请提交正式动作 (kind=workspace_action)')
                                    validate_exploration(candidate, response_schema, name='teacher_exploration_v012:enabled-tools')
                                    kind = candidate.get('kind')
                                    if kind == 'workspace_action':
                                        resolved = resolve_candidate(candidate['action'], tools, visible)
                                        target = resolved.get('target')
                                        if target not in visible['nodes']:
                                            raise ConstraintError('unknown target', field='target', actual=target,
                                                                  expected=list(visible['nodes']))
                                        if resolved.get('base_revision') != visible['base_revision']:
                                            raise ConstraintError('proposal differs from current context', field='base_revision',
                                                actual=resolved.get('base_revision'), expected=visible['base_revision'])
                                        expected = visible['nodes'][target]['obligations']
                                        if not isinstance(resolved.get('obligations'), list) or set(resolved['obligations']) != set(expected):
                                            raise ConstraintError('proposal differs from current context', field='obligations',
                                                actual=resolved.get('obligations'), expected=expected)
                                    elif kind == 'bir_body':
                                        if candidate.get('target') not in visible['nodes']:
                                            raise PermissionError('target is outside this decision context')
                                        validate('bir_body_v012', candidate)
                                    return candidate
                                outcome = bridge.maybe_repair(item, operation_id='teacher-repair:' + attempt_id,
                                    response_schema=response_schema, validate=validate_repaired,
                                    validate_label='teacher_exploration_v012:enabled-tools')
                                repair_summary = self._repair_summary(outcome, item)
                                if outcome.get('verified') and outcome.get('output') is not None:
                                    try:
                                        accept_output(outcome['output'], 'repair', repair_summary)
                                        repaired = True
                                    except (ValueError, KeyError, TypeError, IndexError, OSError, RuntimeError) as accept_error:
                                        repair_summary = dict(repair_summary, status='NOT_ACCEPTED',
                                            accept_error_type=type(accept_error).__name__)
                            except Exception as repair_error:
                                repair_summary = dict(status='REPAIR_ERROR', verified=False,
                                    reason='sensitive or unreadable repair failure withheld',
                                    error_type=type(repair_error).__name__, training_eligible=False)
                    error_record = dict(kind='teacher-model-error',
                        scope=identity, error=detail, usage=(response or {}).get('usage'), traceback_ref=self.store.artifact(dict(
                            error_type=type(error).__name__, frames=frames)), training_eligible=False)
                    if repair_summary is not None:
                        error_record['repair'] = copy.deepcopy(repair_summary)
                        error_record['recovered'] = bool(repaired)
                    self.store.append('raw', attempt_id + ':error', error_record)
                    if not repaired:
                        try:
                            failed_output = parse(canonical(public(output)))
                        except (ValueError, RecursionError):
                            failed_output = None
                        history_error = dict(attempt_id=attempt_id, output=failed_output, proposal_ref=raw_ref, error=detail)
                        if repair_summary is not None:
                            history_error['repair'] = copy.deepcopy(repair_summary)
                        state['history'].append(history_error)
                        state['failure_ids'].append(attempt_id)
                        if detail.get('reason') in {'call budget exhausted', 'paid budget exhausted'}:
                            state.update(status='BUDGET', reason=detail['reason'])
                        elif isinstance(error, DeadlineUnavailable) or detail.get('category') == 'CONFIGURATION_BLOCKED':
                            state.update(status='BLOCKED', reason=detail['reason'])
                elapsed = time.monotonic() - started
                # Reserve conservatively across crashes; settle time only after a durable result.
                state['seconds'] += elapsed - turn_seconds - tool_reservation
                receipt = self.producer.receipt(attempt_id) if hasattr(self.producer, 'receipt') else {}
                request_hash = receipt.get('request_hash')
                starts = [row for row in self.store.records('raw') if row.get('kind') == 'teacher-http-attempt' and (row.get('sample_id') == attempt_id or request_hash and row.get('request_hash') == request_hash)]
                usage = response.get('usage') if isinstance(response, dict) else None
                tokens = usage.get('total_tokens') if isinstance(usage, dict) else None
                if isinstance(response, dict) and response.get('replay'):
                    tokens = 0
                if type(tokens) is not int or tokens < 0:
                    tokens = None
                # A fully instrumented Client invocation that never entered HTTP
                # has no token consumption, even if it reserved a ledger slot.
                if tokens is None and request_hash and hasattr(self.producer, 'client') and not starts:
                    tokens = 0
                if tokens is not None:
                    state['known_tokens'] += tokens
                    state['tokens'] += tokens - self.limits['token_reservation']
                else:
                    state['missing_usage'] += 1
                state['network_calls'] += 0 if response and response.get('replay') else sum(row.get('transport') == 'http' for row in starts)
                self.store.append('raw', attempt_id + ':settlement', dict(kind='teacher-model-settlement',
                    attempt_id=attempt_id, reservation=reservation['reservation'], request_hash=request_hash,
                    http_starts=len(starts), http_reservations=[row.get('http_reservation') for row in self.store.records('raw') if row.get('kind') == 'teacher-wire-input' and row.get('sample_id') == attempt_id],
                    producer_state=self.producer.runtime_state() if hasattr(self.producer, 'runtime_state') else None,
                    producer_invocations=1, seconds=elapsed, tool_calls=state['tool_calls'] - state['pending']['tool_calls_before'], public_records=receipt.get('public_records', []),
                    cache_hit=bool(response and response.get('replay')), known_tokens=tokens,
                    unknown_reserved_tokens=self.limits['token_reservation'] if tokens is None else 0,
                    training_eligible=False))
                state['pending'] = None
                if state['status'] != 'BLOCKED' and (state['tokens'] > min(self.limits['max_tokens'], visible.get('budget', {}).get('remaining_tokens', self.limits['max_tokens'])) or state['seconds'] > min(self.limits['max_seconds'], visible.get('budget', {}).get('remaining_seconds', self.limits['max_seconds']))):
                    state.update(status='BUDGET', reason='actual exploration usage exceeded its remaining budget')
                if state['status'] == 'FINAL':
                    counts = {key: state[key] for key in ('model_calls', 'network_calls', 'tool_calls', 'tokens', 'known_tokens', 'missing_usage', 'seconds', 'tool_cost')}
                    state['final_response']['exploration_counts'] = dict(counts, candidates=len(state['candidate_keys']))
                    state['final_response']['usage'] = {'total_tokens': state['known_tokens'] if not state['missing_usage'] else None}
                save()
            save()
            if state['status'] == 'FINAL':
                return state['final_response']
            raise ProposalError(dict(stage='teacher.exploration', category='HARNESS_BUDGET' if state['status'] == 'BUDGET' else 'CONFIGURATION_BLOCKED',
                reason=state['reason'], checkpoint_ref=pointer, exploration_counts=self.receipts[sample_id]['exploration_counts']))
