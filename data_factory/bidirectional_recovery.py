"""Deterministic information recovery for the existing layered Runtime.

This module owns no model, tool or protocol. It records causal links while
LayeredRuntime keeps the only role invoker, L0 tools and output validators.
"""
from __future__ import annotations

import copy

from .common.schema import digest
from .teacher_tools import public

CATEGORIES = frozenset({
    'REPOSITORY_FACT', 'INTERFACE_CONTRACT', 'PRIMITIVE', 'ENVIRONMENT',
    'USER_BUSINESS_DECISION', 'EVIDENCE_CONFLICT', 'CAPABILITY_PERMISSION',
})
STATES = frozenset({'TEMPORARILY_MISSING', 'RECOVERABLE', 'ASK_USER', 'UNAVAILABLE'})


def _record(runtime, request_id, step, **fields):
    row = dict(kind='layered-information-recovery', run_id=runtime.run_id,
               request_id=request_id, step=step, training_eligible=False, **fields)
    public(row)
    if runtime.store is not None:
        runtime.store.append('raw', 'layered-information-recovery:' + digest([request_id, step, fields]), row)
    return row


def _cache_record_id(key):
    return 'layered-information-cache:' + digest(key)


def _trajectory_origin(runtime, message, *, content_ref=None):
    """Recover the original trajectory/invocation IDs without trusting model text."""
    trajectory_id = message.get('trajectory_id')
    invocation_id = message.get('invocation_id')
    if isinstance(trajectory_id, str) and trajectory_id and isinstance(invocation_id, str) and invocation_id:
        return trajectory_id, invocation_id
    if runtime.store is not None:
        node = message.get('node_id')
        role = message.get('role')
        for row in reversed(runtime.store.records('raw')):
            if (row.get('kind') == 'layered-role-trajectory'
                    and row.get('run_id') == runtime.run_id
                    and row.get('node_id') == node
                    and row.get('role') == role
                    and row.get('call_kind') in {None, 'original'}
                    and (content_ref is None or row.get('message_ref') == content_ref)):
                return row.get('trajectory_id'), row.get('invocation_id')
    return None, None


def put_cache(runtime, key, value, *, source, revision, verified,
              verify_source=None, expires_at=None):
    """Persist an operator-validated observation, never a reasoning conclusion."""
    if not verified or not isinstance(source, str) or not source:
        raise ValueError('cache evidence requires verified status and source')
    if not isinstance(revision, str) or not revision:
        raise ValueError('cache evidence requires a source revision')
    if not isinstance(key, str) or not key.strip():
        raise ValueError('cache evidence requires a nonempty key')
    if verify_source is None or verify_source(value, source, revision) is not True:
        raise ValueError('cache evidence requires independent source verification')
    if runtime.store is None:
        raise ValueError('a Store is required for trusted project cache')
    public(value)
    evidence_ref = runtime.store.artifact(value)
    row = dict(kind='layered-information-cache', key=key, evidence_ref=evidence_ref,
               source=source, revision=revision, verified=True,
               expires_at=expires_at, training_eligible=False)
    # Immutable records preserve conflicts; a new revision gets a new key.
    runtime.store.append('raw', _cache_record_id([key, revision]), row)
    return row


def read_cache(runtime, key, *, revision, now=None):
    if runtime.store is None:
        return None, 'MISS'
    row = runtime.store.get('raw', _cache_record_id([key, revision]))
    if row is None:
        return None, 'MISS'
    if row.get('verified') is not True or row.get('revision') != revision:
        return None, 'UNTRUSTED'
    if row.get('expires_at') is not None:
        if now is None or now >= row['expires_at']:
            return None, 'EXPIRED'
    try:
        value = runtime.store.read(row['evidence_ref'])
    except (ValueError, OSError):
        return None, 'INVALID'
    return dict(value=value, evidence_ref=row['evidence_ref'], source=row['source'],
                revision=revision, verified=True), 'HIT'


def request(runtime, message, *, task_id, category, missing, why, expected_evidence,
            blocked, cache_key, revision, tool=None, arguments=None,
            user_answer=None, user_answer_source=None, now=None, max_requests=3,
            validate_observation=None):
    """Resolve one layer gap from trusted cache, L0 read-only tool or user input.

    ``validate_observation`` is a deterministic independent fact check supplied
    by the caller. An unchecked or irrelevant observation cannot resume a node.
    A live user answer must be passed by the operator, never model output.
    """
    from .layered_harness import validate_role_output
    from . import gap_compensation as gaps

    if category not in CATEGORIES or not isinstance(task_id, str) or not task_id:
        raise ValueError('invalid recovery category or task id')
    if not isinstance(message, dict) or message.get('kind') != 'layered_role_message':
        raise ValueError('recovery requires a layered role message')
    role = message.get('role')
    if role not in ('L1', 'L2', 'L3'):
        raise ValueError('only lower layers can request information')
    content = validate_role_output(role, message.get('content'), limits=runtime.limits,
                                   view=runtime.view)
    if role in ('L2', 'L3') and not content['kind'].endswith('_need_context'):
        raise ValueError('recovery requires an explicit information gap')
    if role == 'L1' and not any(row.get('blocking') is True for row in content['holes']):
        raise ValueError('L1 recovery requires a blocking hole')
    node = message.get('node_id')
    if node != content.get('target') or not isinstance(node, str):
        raise ValueError('recovery node does not match the gap target')
    if runtime.routing_mode == gaps.ROUTING_MODE_EVIDENCE:
        event, _ = runtime._event_for_message(message)
        if event is None or event.get('route') not in {'FETCH', 'ASK'}:
            raise PermissionError('information recovery requires a trusted FETCH/ASK Event')
    for value in (missing, why, expected_evidence, blocked, cache_key, revision):
        if not isinstance(value, str) or not value.strip():
            raise ValueError('recovery details must be nonempty strings')
    if type(max_requests) is not int or max_requests < 1:
        raise ValueError('max_requests must be positive')
    public([missing, why, expected_evidence, blocked, cache_key, revision])
    request_id = digest([runtime.run_id, task_id, role, node, content,
                         category, missing, cache_key, revision])
    history = runtime.store.records('raw') if runtime.store else []
    if any(row.get('kind') == 'layered-information-recovery'
           and row.get('request_id') == request_id
           and row.get('step') == 'RESUME_RESULT' for row in history):
        _record(runtime, request_id, 'CYCLE_STOP', task_id=task_id, node_id=node)
        return dict(status='UNAVAILABLE', reason='REPEATED_AFTER_RESUME',
                    request_id=request_id, training_eligible=False)
    prior = [row for row in history
             if row.get('kind') == 'layered-information-recovery'
             and row.get('run_id') == runtime.run_id and row.get('task_id') == task_id
             and row.get('step') == 'REQUEST']
    if len({row['request_id'] for row in prior}) >= max_requests and not any(
            row['request_id'] == request_id for row in prior):
        _record(runtime, request_id, 'BUDGET_STOP', task_id=task_id, node_id=node)
        return dict(status='UNAVAILABLE', reason='REQUEST_BUDGET_EXHAUSTED',
                    request_id=request_id, training_eligible=False)
    original_ref = runtime._artifact_ref(message)
    original_content_ref = runtime._artifact_ref(message.get('content'))
    original_trajectory_id, original_invocation_id = _trajectory_origin(
        runtime, message, content_ref=original_content_ref)
    _record(runtime, request_id, 'REQUEST', task_id=task_id, node_id=node,
            role=role, category=category, missing=missing, why=why,
            expected_evidence=expected_evidence, blocked=blocked,
            cache_key=cache_key, revision=revision, original_ref=original_ref,
            original_content_ref=original_content_ref,
            original_trajectory_id=original_trajectory_id,
            original_invocation_id=original_invocation_id)
    evidence, cache_state = read_cache(runtime, cache_key, revision=revision, now=now)
    _record(runtime, request_id, 'CACHE_LOOKUP', task_id=task_id,
            node_id=node, cache_state=cache_state)
    if evidence is not None and (validate_observation is None
                                 or validate_observation(evidence['value']) is not True):
        _record(runtime, request_id, 'EVIDENCE_REJECTED', task_id=task_id,
                node_id=node, source=evidence['source'],
                reason='CACHED_EVIDENCE_NOT_RELEVANT', status='UNAVAILABLE')
        evidence = None
    if evidence is not None:
        _record(runtime, request_id, 'EVIDENCE_ACCEPTED', task_id=task_id,
                node_id=node, source=evidence['source'],
                evidence_ref=evidence['evidence_ref'], verification='VERIFIED',
                via='cache', status='RECOVERABLE')
        return dict(status='RECOVERABLE', request_id=request_id,
                    task_id=task_id, node_id=node, role=role, evidence=evidence,
                    source='cache', original_ref=original_ref,
                    original_content_ref=original_content_ref,
                    original_trajectory_id=original_trajectory_id,
                    original_invocation_id=original_invocation_id,
                    training_eligible=False)
    if category == 'USER_BUSINESS_DECISION' or user_answer is not None or tool is None:
        if user_answer is None:
            ask_arguments = dict(question=missing, options=[])
            ask_id = digest([request_id, 'ask_user', ask_arguments])
            ask_record = (runtime.store.get('raw', 'layered-information-tool:' + ask_id)
                          if runtime.store else None)
            if ask_record is None:
                ask_message = dict(kind='layered_role_message', role='L0', node_id=node,
                                   content=dict(kind='l0_tool_call', call_id=ask_id,
                                                tool='ask_user', arguments=ask_arguments),
                                   training_eligible=False)
                try:
                    ask_observation = runtime.call_l0_tool(ask_message)
                except (TimeoutError, ConnectionError, OSError) as error:
                    _record(runtime, request_id, 'ASK_USER_FAILED', task_id=task_id,
                            node_id=node, error_type=type(error).__name__,
                            temporary=True, status='TEMPORARILY_MISSING')
                    return dict(status='TEMPORARILY_MISSING', reason='ASK_USER_FAILED',
                                request_id=request_id, training_eligible=False)
                except (PermissionError, ValueError, KeyError, TypeError) as error:
                    _record(runtime, request_id, 'ASK_USER_FAILED', task_id=task_id,
                            node_id=node, error_type=type(error).__name__,
                            temporary=False, status='UNAVAILABLE')
                    return dict(status='UNAVAILABLE', reason='ASK_USER_FAILED',
                                request_id=request_id, training_eligible=False)
                if runtime.store is not None:
                    ask_ref = runtime.store.artifact(ask_observation)
                    runtime.store.append('raw', 'layered-information-tool:' + ask_id,
                                         dict(kind='layered-information-tool', call_id=ask_id,
                                              request_id=request_id, observation_ref=ask_ref,
                                              training_eligible=False))
            else:
                ask_ref = ask_record['observation_ref']
            _record(runtime, request_id, 'ASK_USER', task_id=task_id, node_id=node,
                    question=missing, observation_ref=ask_ref if runtime.store else None,
                    status='ASK_USER')
            return dict(status='ASK_USER', reason='USER_INPUT_REQUIRED',
                        question=missing, request_id=request_id,
                        original_ref=original_ref,
                        original_content_ref=original_content_ref,
                        original_trajectory_id=original_trajectory_id,
                        original_invocation_id=original_invocation_id,
                        training_eligible=False)
        if not user_answer_source:
            raise ValueError('user answer needs operator-owned source')
        public(user_answer)
        value = copy.deepcopy(user_answer)
        source = user_answer_source
        via = 'user'
    else:
        if tool is None:
            _record(runtime, request_id, 'UNAVAILABLE', task_id=task_id,
                    node_id=node, reason='NO_AUTHORIZED_TOOL')
            return dict(status='UNAVAILABLE', reason='NO_AUTHORIZED_TOOL',
                        request_id=request_id, training_eligible=False)
        call_id = digest([request_id, tool, arguments])
        previous = (runtime.store.get('raw', 'layered-information-tool:' + call_id)
                    if runtime.store else None)
        if previous is not None:
            observation = runtime.store.read(previous['observation_ref'])
        else:
            envelope = dict(kind='layered_role_message', role='L0', node_id=node,
                            content=dict(kind='l0_tool_call', call_id=call_id,
                                         tool=tool, arguments=arguments),
                            training_eligible=False)
            try:
                observation = runtime.call_l0_tool(envelope)
            except (PermissionError, ValueError, KeyError, TypeError,
                    TimeoutError, ConnectionError, OSError) as error:
                temporary = isinstance(error, (TimeoutError, ConnectionError, OSError))
                _record(runtime, request_id, 'TOOL_FAILED', task_id=task_id,
                        node_id=node, tool=tool, error_type=type(error).__name__,
                        temporary=temporary,
                        status='TEMPORARILY_MISSING' if temporary else 'UNAVAILABLE')
                return dict(status='TEMPORARILY_MISSING' if temporary else 'UNAVAILABLE',
                            reason='TOOL_FAILED',
                            request_id=request_id,
                            original_ref=original_ref,
                            original_content_ref=original_content_ref,
                            original_trajectory_id=original_trajectory_id,
                            original_invocation_id=original_invocation_id,
                            training_eligible=False)
            if runtime.store is not None:
                ref = runtime.store.artifact(observation)
                runtime.store.append('raw', 'layered-information-tool:' + call_id,
                                     dict(kind='layered-information-tool', call_id=call_id,
                                          request_id=request_id, observation_ref=ref,
                                          training_eligible=False))
        _record(runtime, request_id, 'TOOL_OBSERVATION', task_id=task_id,
                node_id=node, tool=tool,
                observation_ref=runtime._artifact_ref(observation))
        value = observation['data']
        source = 'l0-tool:' + tool
        via = 'tool'
    if validate_observation is None or validate_observation(value) is not True:
        _record(runtime, request_id, 'EVIDENCE_REJECTED', task_id=task_id,
                node_id=node, source=source, reason='UNVERIFIED_OR_IRRELEVANT',
                status='UNAVAILABLE')
        return dict(status='UNAVAILABLE', reason='UNVERIFIED_OR_IRRELEVANT',
                    request_id=request_id, original_ref=original_ref,
                    original_content_ref=original_content_ref,
                    original_trajectory_id=original_trajectory_id,
                    original_invocation_id=original_invocation_id,
                    training_eligible=False)
    ref = runtime._artifact_ref(value)
    evidence = dict(value=value, evidence_ref=ref, source=source,
                    revision=revision, verified=True)
    if via == 'tool' and cache_state == 'MISS' and runtime.store is not None:
        try:
            put_cache(runtime, cache_key, value, source=source,
                      revision=revision, verified=True,
                      verify_source=lambda item, origin, rev: item == observation['data'])
        except ValueError:
            _record(runtime, request_id, 'EVIDENCE_REJECTED', task_id=task_id,
                    node_id=node, source=source, reason='CACHE_REVISION_CONFLICT',
                    status='UNAVAILABLE')
            return dict(status='UNAVAILABLE', reason='CACHE_REVISION_CONFLICT',
                        request_id=request_id, original_ref=original_ref,
                        original_content_ref=original_content_ref,
                        original_trajectory_id=original_trajectory_id,
                        original_invocation_id=original_invocation_id,
                        training_eligible=False)
    _record(runtime, request_id, 'EVIDENCE_ACCEPTED', task_id=task_id,
            node_id=node, source=source, evidence_ref=ref,
            verification='VERIFIED', via=via, status='RECOVERABLE')
    return dict(status='RECOVERABLE', request_id=request_id, task_id=task_id,
                node_id=node, role=role, evidence=evidence, source=via,
                original_ref=original_ref,
                original_content_ref=original_content_ref,
                original_trajectory_id=original_trajectory_id,
                original_invocation_id=original_invocation_id,
                training_eligible=False)


def resume_attempt(runtime, task_id, role):
    """Pick a ledger attempt that cannot collide with original/repair rows."""
    ledger = getattr(getattr(runtime, 'invoker', None), 'ledger', None)
    used = set()
    if ledger is not None and runtime.run_id:
        for row in ledger.completed_calls(runtime.run_id):
            if (str(row.get('task_id')) == str(task_id)
                    and row.get('layer') == role):
                used.add(int(row.get('attempt') or 0))
    return max(2, max(used, default=1) + 1)


def resume(runtime, recovery, projection, *, invocation_id=None, verify_result=None,
           attempt=None, response_schema=None, system_prompt=None, validator=None,
           parent=None, parent_refs=None):
    """Resume exactly the original role/node with a caller-built closed projection.

    Optional ``response_schema``/``system_prompt``/``validator`` let a caller
    keep the route's exact closed wire (for example lw/0.1 D) on the resumed
    call; when omitted, the historical role defaults are unchanged.
    """
    from .layered_harness import validate_role_projection

    if recovery.get('status') != 'RECOVERABLE':
        raise ValueError('only verified evidence can resume')
    role, node = recovery['role'], recovery['node_id']
    if projection.get('node_id') != node:
        raise ValueError('resume must use the original node')
    validate_role_projection(role, projection, limits=runtime.limits, view=runtime.view)
    request_id = recovery['request_id']
    attempt = resume_attempt(runtime, recovery['task_id'], role) if attempt is None else int(attempt)
    _record(runtime, request_id, 'RESUME', task_id=recovery['task_id'],
            node_id=node, role=role, original_ref=recovery['original_ref'],
            original_trajectory_id=recovery.get('original_trajectory_id'),
            original_invocation_id=recovery.get('original_invocation_id'),
            evidence_ref=recovery['evidence']['evidence_ref'],
            attempt=attempt,
            projection_ref=runtime._artifact_ref(projection))
    try:
        result = runtime.invoke(role, projection,
                                trajectory_id='recovery:' + request_id,
                                invocation_id=invocation_id or 'resume:' + request_id,
                                task_id=recovery['task_id'], attempt=attempt,
                                call_kind='compensation',
                                response_schema=response_schema,
                                system_prompt=system_prompt,
                                validator=validator,
                                parent=parent, parent_refs=parent_refs)
    except Exception as error:
        _record(runtime, request_id, 'RESUME_FAILED', task_id=recovery['task_id'],
                node_id=node, role=role, error_type=type(error).__name__)
        raise
    verification_error = None
    if verify_result is None:
        verification_status = 'UNKNOWN'
    else:
        try:
            verification_status = 'PASS' if verify_result(result) is True else 'FAIL'
        except Exception as error:
            verification_status = 'FAIL'
            verification_error = type(error).__name__
    _record(runtime, request_id, 'RESUME_RESULT', task_id=recovery['task_id'],
            node_id=node, role=role,
            message_ref=runtime._artifact_ref(result),
            message_content_ref=runtime._artifact_ref(result.get('content')),
            resume_trajectory_id=result.get('trajectory_id'),
            resume_invocation_id=result.get('invocation_id'),
            attempt=attempt, view=result.get('view'),
            original_ref=recovery['original_ref'],
            original_trajectory_id=recovery.get('original_trajectory_id'),
            original_invocation_id=recovery.get('original_invocation_id'),
            evidence_ref=recovery['evidence']['evidence_ref'],
            verification_status=verification_status,
            verification_error=verification_error)
    result['recovery_verification'] = verification_status
    result['recovery_request_id'] = request_id
    result['recovery_status'] = verification_status
    result['recovery_attempt'] = attempt
    return result


def verify_l2_plan(result, *, projection, evidence, required_terms=(),
                   required_any=(), forbidden_terms=(), view=None):
    """Independent deterministic check that a recovered L2 plan consumes evidence.

    The Runtime has already validated the role output.  This helper separately
    checks: target identity, frozen plan-link validation, the recovered
    evidence artifact digest, and explicit contract terms that must appear in
    the plan (derived from the recovered observation, not model text).
    """
    from .common.schema import canonical
    from .layered_harness import normalize_view, validate_role_output
    from . import lightweight as lw

    content = (result.get('content') if isinstance(result, dict)
               and result.get('kind') == 'layered_role_message' else result)
    if not isinstance(content, dict) or content.get('kind') == 'l2_need_context':
        return False
    active_view = normalize_view(view or 'legacy')
    try:
        validate_role_output('L2', content, projection=projection,
                             view=active_view)
    except Exception:
        return False
    if 'target' in content and content.get('target') != projection.get('node_id'):
        return False
    if active_view == lw.LIGHTWEIGHT_VIEW and content.get('kind') == lw.PLAN_KIND:
        try:
            lw.expand_plan(content, projection)
        except Exception:
            return False
    if isinstance(evidence, dict):
        ref = evidence.get('evidence_ref')
        if isinstance(ref, str) and len(ref) == 64:
            if digest(evidence.get('value')) != ref:
                return False
    text = canonical(content).casefold()
    for term in required_terms or ():
        if not isinstance(term, str) or term.casefold() not in text:
            return False
    for group in required_any or ():
        terms = [term for term in (group or ()) if isinstance(term, str) and term]
        if not terms or not any(term.casefold() in text for term in terms):
            return False
    for term in forbidden_terms or ():
        if isinstance(term, str) and term.casefold() in text:
            return False
    return True


def _recovery_records(runtime):
    if runtime.store is None:
        return []
    return [row for row in runtime.store.records('raw')
            if row.get('kind') == 'layered-information-recovery'
            and row.get('run_id') == runtime.run_id]


def record_delivery(runtime, message, *, task_id, node_id, request_id=None,
                    verify_delivery=None):
    """Link one L0 final delivery to its verified recovery lineage.

    This records an association only; it never fabricates a delivery, a
    verification verdict, or a source.
    """
    from .layered_harness import validate_role_output

    if (not isinstance(message, dict)
            or message.get('kind') != 'layered_role_message'
            or message.get('role') != 'L0'):
        raise ValueError('delivery must be a layered L0 message')
    if message.get('training_eligible') is not False:
        raise ValueError('delivery must keep training_eligible=false')
    if message.get('node_id') != node_id or not isinstance(node_id, str):
        raise ValueError('delivery node does not match the recovered node')
    content = validate_role_output('L0', message.get('content'),
                                   limits=runtime.limits, view=runtime.view)
    if content.get('kind') != 'l0_final_delivery':
        raise ValueError('delivery requires the existing l0_final_delivery schema')
    records = _recovery_records(runtime)
    if request_id is None:
        candidates = [row for row in records
                      if row.get('step') == 'RESUME_RESULT'
                      and row.get('task_id') == task_id
                      and row.get('node_id') == node_id]
        if not candidates:
            raise ValueError('no verified recovery result exists for delivery')
        request_id = candidates[-1]['request_id']
    request_rows = [row for row in records
                    if row.get('step') == 'REQUEST'
                    and row.get('request_id') == request_id]
    resume_rows = [row for row in records
                   if row.get('step') == 'RESUME_RESULT'
                   and row.get('request_id') == request_id]
    if not request_rows or not resume_rows:
        raise ValueError('delivery requires a completed recovery lineage')
    request_row, resume_row = request_rows[-1], resume_rows[-1]
    if (request_row.get('task_id') != task_id
            or request_row.get('node_id') != node_id):
        raise ValueError('delivery task/node differs from the recovery request')
    if resume_row.get('verification_status') != 'PASS':
        raise ValueError('delivery requires an independently verified recovery result')
    delivery_verification = 'UNKNOWN'
    if verify_delivery is not None:
        try:
            delivery_verification = ('PASS' if verify_delivery(message) is True
                                     else 'FAIL')
        except Exception:
            delivery_verification = 'FAIL'
    delivery_ref = runtime._artifact_ref(message)
    return _record(runtime, request_id, 'DELIVERY', task_id=task_id,
                   node_id=node_id, role='L0', delivery_ref=delivery_ref,
                   resume_message_ref=resume_row.get('message_ref'),
                   evidence_ref=resume_row.get('evidence_ref'),
                   original_ref=request_row.get('original_ref'),
                   delivery_verification=delivery_verification)


def inspect_delivery_lineage(runtime, *, request_id=None, task_id=None, node_id=None,
                         delivery_ref=None):
    """Reconstruct a delivery -> request -> evidence -> resume lineage from Store."""
    records = _recovery_records(runtime)
    requests = [row for row in records if row.get('step') == 'REQUEST']
    if request_id is not None:
        requests = [row for row in requests if row.get('request_id') == request_id]
    if task_id is not None:
        requests = [row for row in requests if row.get('task_id') == task_id]
    if node_id is not None:
        requests = [row for row in requests if row.get('node_id') == node_id]
    if not requests:
        return dict(complete=False, missing=['REQUEST'], request_id=request_id,
                    task_id=task_id, node_id=node_id, training_eligible=False)
    resumed_ids = {row.get('request_id') for row in records
                   if row.get('step') == 'RESUME_RESULT'}
    chosen = next((row for row in reversed(requests)
                   if row.get('request_id') in resumed_ids), requests[-1])
    rid = chosen['request_id']
    related = [row for row in records if row.get('request_id') == rid]
    by_step = {}
    for row in related:
        by_step.setdefault(row.get('step'), []).append(row)
    missing = []
    for required in ('REQUEST', 'EVIDENCE_ACCEPTED', 'RESUME', 'RESUME_RESULT',
                     'DELIVERY'):
        if required not in by_step:
            missing.append(required)
    request_row = by_step['REQUEST'][-1]
    accepted_row = (by_step.get('EVIDENCE_ACCEPTED') or [None])[-1]
    resume_row = (by_step.get('RESUME') or [None])[-1]
    result_row = (by_step.get('RESUME_RESULT') or [None])[-1]
    delivery_row = (by_step.get('DELIVERY') or [None])[-1]
    if delivery_ref is not None:
        if delivery_row is not None and delivery_row.get('delivery_ref') != delivery_ref:
            missing.append('DELIVERY_REF_MISMATCH')
        elif delivery_row is None:
            missing.append('DELIVERY')
    lineage_task = request_row.get('task_id')
    lineage_node = request_row.get('node_id')
    if task_id is not None and lineage_task != task_id:
        missing.append('TASK_MISMATCH')
    if node_id is not None and lineage_node != node_id:
        missing.append('NODE_MISMATCH')
    if delivery_row is not None:
        if delivery_row.get('task_id') != lineage_task or delivery_row.get('node_id') != lineage_node:
            missing.append('DELIVERY_TASK_NODE_MISMATCH')
        if delivery_row.get('delivery_verification') != 'PASS':
            missing.append('DELIVERY_VERIFICATION_NOT_PASS')
    if result_row is not None:
        if result_row.get('task_id') != lineage_task or result_row.get('node_id') != lineage_node:
            missing.append('RESUME_TASK_NODE_MISMATCH')
        if result_row.get('verification_status') != 'PASS':
            missing.append('RESUME_VERIFICATION_NOT_PASS')
    original_ref = request_row.get('original_ref')
    evidence_ref = (accepted_row or {}).get('evidence_ref') or (result_row or {}).get('evidence_ref')
    storage_ok = True
    if runtime.store is not None:
        for label, ref in (('ORIGINAL_REF', original_ref),
                           ('EVIDENCE_REF', evidence_ref),
                           ('RESUME_MESSAGE_REF', (result_row or {}).get('message_ref')),
                           ('DELIVERY_REF', (delivery_row or {}).get('delivery_ref'))):
            if not isinstance(ref, str) or len(ref) != 64:
                missing.append(label)
                storage_ok = False
                continue
            try:
                value = runtime.store.read(ref)
            except Exception:
                missing.append(label)
                storage_ok = False
                continue
            if label == 'EVIDENCE_REF' and digest(value) != ref:
                missing.append('EVIDENCE_DIGEST_MISMATCH')
                storage_ok = False
            if label == 'DELIVERY_REF' and (not isinstance(value, dict)
                    or value.get('role') != 'L0'
                    or (value.get('content') or {}).get('kind') != 'l0_final_delivery'):
                missing.append('DELIVERY_SCHEMA')
                storage_ok = False
    trajectories = []
    original_trajectory = None
    recovery_trajectory = None
    if runtime.store is not None:
        trajectories = [row for row in runtime.store.records('raw')
                        if row.get('kind') == 'layered-role-trajectory'
                        and row.get('run_id') == runtime.run_id]
    original_inv = request_row.get('original_invocation_id')
    original_traj = request_row.get('original_trajectory_id')
    original_content = request_row.get('original_content_ref')
    resume_inv = (result_row or {}).get('resume_invocation_id')
    resume_traj = (result_row or {}).get('resume_trajectory_id')
    for row in trajectories:
        if row.get('call_kind') == 'original' and row.get('node_id') == lineage_node:
            if ((original_inv and row.get('invocation_id') == original_inv)
                    or (original_traj and row.get('trajectory_id') == original_traj)
                    or (original_content and row.get('message_ref') == original_content)
                    or not (original_inv or original_traj or original_content)):
                original_trajectory = row
        if row.get('call_kind') == 'compensation' and row.get('node_id') == lineage_node:
            if ((resume_inv and row.get('invocation_id') == resume_inv)
                    or (resume_traj and row.get('trajectory_id') == resume_traj)
                    or row.get('trajectory_id') == 'recovery:' + rid
                    or row.get('invocation_id') == 'resume:' + rid):
                recovery_trajectory = row
    if original_trajectory is None:
        missing.append('ORIGINAL_TRAJECTORY')
    if recovery_trajectory is None:
        missing.append('RECOVERY_TRAJECTORY')
    if (original_trajectory is not None and recovery_trajectory is not None
            and original_trajectory.get('invocation_id') == recovery_trajectory.get('invocation_id')):
        missing.append('TRAJECTORY_ALIASED')
    return dict(
        complete=not missing, missing=sorted(set(missing)),
        request_id=rid, task_id=lineage_task, node_id=lineage_node,
        steps=[row.get('step') for row in related],
        original_ref=original_ref, evidence_ref=evidence_ref,
        resume_message_ref=(result_row or {}).get('message_ref'),
        delivery_ref=(delivery_row or {}).get('delivery_ref'),
        original_trajectory=original_trajectory,
        recovery_trajectory=recovery_trajectory,
        storage_ok=storage_ok,
        training_eligible=False,
    )
