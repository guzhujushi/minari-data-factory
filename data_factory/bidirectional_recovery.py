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


def put_cache(runtime, key, value, *, source, revision, verified,
              verify_source=None, expires_at=None):
    """Persist an operator-validated observation, never a reasoning conclusion."""
    if not verified or not isinstance(source, str) or not source:
        raise ValueError('cache evidence requires verified status and source')
    if not isinstance(revision, str) or not revision:
        raise ValueError('cache evidence requires a source revision')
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
    _record(runtime, request_id, 'REQUEST', task_id=task_id, node_id=node,
            role=role, category=category, missing=missing, why=why,
            expected_evidence=expected_evidence, blocked=blocked,
            cache_key=cache_key, revision=revision, original_ref=original_ref)
    evidence, cache_state = read_cache(runtime, cache_key, revision=revision, now=now)
    _record(runtime, request_id, 'CACHE_LOOKUP', task_id=task_id,
            node_id=node, cache_state=cache_state)
    if evidence is not None and (validate_observation is None
                                 or validate_observation(evidence['value']) is not True):
        _record(runtime, request_id, 'EVIDENCE_REJECTED', task_id=task_id,
                node_id=node, source=evidence['source'], reason='CACHED_EVIDENCE_NOT_RELEVANT')
        evidence = None
    if evidence is not None:
        _record(runtime, request_id, 'EVIDENCE_ACCEPTED', task_id=task_id,
                node_id=node, source=evidence['source'],
                evidence_ref=evidence['evidence_ref'], verification='VERIFIED', via='cache')
        return dict(status='RECOVERABLE', request_id=request_id,
                    task_id=task_id, node_id=node, role=role, evidence=evidence,
                    source='cache', original_ref=original_ref, training_eligible=False)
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
                ask_observation = runtime.call_l0_tool(ask_message)
                if runtime.store is not None:
                    ask_ref = runtime.store.artifact(ask_observation)
                    runtime.store.append('raw', 'layered-information-tool:' + ask_id,
                                         dict(kind='layered-information-tool', call_id=ask_id,
                                              request_id=request_id, observation_ref=ask_ref,
                                              training_eligible=False))
            else:
                ask_ref = ask_record['observation_ref']
            _record(runtime, request_id, 'ASK_USER', task_id=task_id, node_id=node,
                    question=missing, observation_ref=ask_ref if runtime.store else None)
            return dict(status='ASK_USER', reason='USER_INPUT_REQUIRED',
                        question=missing, request_id=request_id, training_eligible=False)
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
                _record(runtime, request_id, 'TOOL_FAILED', task_id=task_id,
                        node_id=node, tool=tool, error_type=type(error).__name__)
                temporary = isinstance(error, (TimeoutError, ConnectionError, OSError))
                return dict(status='TEMPORARILY_MISSING' if temporary else 'UNAVAILABLE',
                            reason='TOOL_FAILED',
                            request_id=request_id, training_eligible=False)
            if runtime.store is not None:
                ref = runtime.store.artifact(observation)
                runtime.store.append('raw', 'layered-information-tool:' + call_id,
                                     dict(kind='layered-information-tool', call_id=call_id,
                                          request_id=request_id, observation_ref=ref,
                                          training_eligible=False))
        _record(runtime, request_id, 'TOOL_OBSERVATION', task_id=task_id,
                node_id=node, tool=tool, observation_ref=runtime._artifact_ref(observation))
        value = observation['data']
        source = 'l0-tool:' + tool
        via = 'tool'
    if validate_observation is None or validate_observation(value) is not True:
        _record(runtime, request_id, 'EVIDENCE_REJECTED', task_id=task_id,
                node_id=node, source=source, reason='UNVERIFIED_OR_IRRELEVANT')
        return dict(status='UNAVAILABLE', reason='UNVERIFIED_OR_IRRELEVANT',
                    request_id=request_id, training_eligible=False)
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
                    node_id=node, source=source, reason='CACHE_REVISION_CONFLICT')
            return dict(status='UNAVAILABLE', reason='CACHE_REVISION_CONFLICT',
                        request_id=request_id, training_eligible=False)
    _record(runtime, request_id, 'EVIDENCE_ACCEPTED', task_id=task_id,
            node_id=node, source=source, evidence_ref=ref,
            verification='VERIFIED', via=via)
    return dict(status='RECOVERABLE', request_id=request_id, task_id=task_id,
                node_id=node, role=role, evidence=evidence, source=via,
                original_ref=original_ref, training_eligible=False)


def resume(runtime, recovery, projection, *, invocation_id=None, verify_result=None):
    """Resume exactly the original role/node with a caller-built closed projection."""
    from .layered_harness import validate_role_projection

    if recovery.get('status') != 'RECOVERABLE':
        raise ValueError('only verified evidence can resume')
    role, node = recovery['role'], recovery['node_id']
    if projection.get('node_id') != node:
        raise ValueError('resume must use the original node')
    validate_role_projection(role, projection, limits=runtime.limits, view=runtime.view)
    request_id = recovery['request_id']
    _record(runtime, request_id, 'RESUME', task_id=recovery['task_id'],
            node_id=node, role=role, original_ref=recovery['original_ref'],
            evidence_ref=recovery['evidence']['evidence_ref'],
            projection_ref=runtime._artifact_ref(projection))
    try:
        result = runtime.invoke(role, projection,
                                trajectory_id='recovery:' + request_id,
                                invocation_id=invocation_id or 'resume:' + request_id,
                                task_id=recovery['task_id'], attempt=2,
                                call_kind='compensation')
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
            original_ref=recovery['original_ref'],
            verification_status=verification_status,
            verification_error=verification_error)
    result['recovery_verification'] = verification_status
    return result
