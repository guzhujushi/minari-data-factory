"""Disabled-by-default paid repair staging, outside Runtime and normal search.

No Client or credential is required to inspect configuration. Only stage() may
construct a Client, after every explicit budget/permission check. Interrupted
reservations stay spent and are not automatically retried.

The failure-path bridge (``repair_wiring.py``) feeds queued repairable failures
here. A repair is considered successful only after deterministic mechanical
JSON adaptation and re-validation through the caller's original schema /
validator. Repair attempts and results are persisted as redacted TRACE records;
ledger rows are tagged original/repair so callers can separate the two.
"""
import copy
from decimal import Decimal
import fcntl
import os
from pathlib import Path

from jsonschema import Draft202012Validator

from .common.client import Client, ClientError
from .common.feedback import ConstraintError, failure, public_feedback
from .common.schema import ROOT, SchemaError, canonical, digest, parse, validate
from .common.repair_json import adapt_mechanical_json
from .common.storage import safe
from .repair_queue import RepairQueue
from .teacher_schema import exploration_schema
from .teacher_tools import public
from .trace_capture import REDACTION_RULES_VERSION, TraceScanError, redact_payload

DEFAULT_CONFIG_PATH = ROOT / 'configs/repair_teacher_v013.json'
DEFAULT_CONFIG_ENV = 'DF_REPAIR_CONFIG'
DEFAULT_ONE_CLICK_ENV = 'DF_REPAIR_ENABLED'


class PaidRepairBlocked(RuntimeError):
    pass


def load_repair_config():
    """Load the disabled-by-default config, or an operator-selected path.

    ``DF_REPAIR_CONFIG`` is only a path selector; it never contains secrets.
    The environment is read here, not from ``configs/.env``.
    """
    selected = os.environ.get(DEFAULT_CONFIG_ENV)
    path = Path(selected) if selected else DEFAULT_CONFIG_PATH
    return parse(path.read_text())


def _env_truthy(name):
    # Presence only: environment values for provider credentials are never
    # copied into status, traces or reports.
    value = os.environ.get(name, '')
    return value.strip().lower() in {'1', 'true', 'yes', 'on'}


def effective_config(raw):
    """Apply the one-click gate switch without bypassing budget checks."""
    config = copy.deepcopy(raw)
    env_name = config.get('one_click_env') or DEFAULT_ONE_CLICK_ENV
    config_click = config.get('one_click_enabled') is True
    env_click = _env_truthy(env_name)
    if config_click or env_click:
        for key in ('enabled', 'network_enabled', 'paid_provider_enabled'):
            config[key] = True
    if config_click:
        source = 'config_one_click'
    elif env_click:
        source = 'env_one_click:' + env_name
    elif any(config.get(key) is True for key in ('enabled', 'network_enabled', 'paid_provider_enabled')):
        source = 'explicit'
    else:
        source = 'default_off'
    return config, dict(one_click=config_click or env_click, source=source)


def normalize_repair_mode(mode):
    """Map producer provenance onto the closed repair_item_v013 mode enum."""
    if mode in {'real', 'mock', 'synthetic-fixture', 'operator-replay', 'unknown'}:
        return mode
    if mode in {'school-live'}:
        return 'real'
    if mode in {'http-fixture', 'offline-fixture', 'injected-teacher'}:
        return 'synthetic-fixture'
    return 'unknown'


def is_repairable_failure(error):
    """Only model-output protocol/schema failures are eligible for repair.

    Network/timeout/credential/budget/deadline/permission failures are not
    silently retried or repaired. Layered classes are recognized by their
    closed names so this helper never imports a harness back into the adapter.
    """
    if isinstance(error, (SchemaError, ConstraintError)):
        return True
    if type(error).__name__ in {'LayeredSchemaError', 'LayeredAdaptationError', 'JSONDecodeError'}:
        return True
    if isinstance(error, ClientError):
        return (getattr(error, 'feedback', {}) or {}).get('category') == 'PROTOCOL_ERROR'
    if getattr(error, 'repair_category', None) in {'PROTOCOL_ERROR', 'MODEL_ERROR'}:
        return True
    return False


def redact_trace(value):
    """Deep-copy and redact before persistence; failures are fail-closed."""
    redacted, redactions, replay_exact = redact_payload(value)
    return redacted, dict(redactions=redactions, replay_exact=replay_exact,
                          redaction_rules_version=REDACTION_RULES_VERSION)


# Preserve the public helper name used by existing repair tests/importers.
mechanical_adapt_json = adapt_mechanical_json


def _schema_from_packet(packet):
    visible = packet.get('visible') if isinstance(packet, dict) else None
    if isinstance(visible, dict):
        if isinstance(visible.get('response_schema'), dict):
            return copy.deepcopy(visible['response_schema'])
        exploration = visible.get('exploration')
        if isinstance(exploration, dict) and isinstance(exploration.get('response_schema'), dict):
            return copy.deepcopy(exploration['response_schema'])
    return None


def _safe_error(error, stage='repair.validation', category='PROTOCOL_ERROR'):
    try:
        detail = parse(canonical(public(public_feedback(failure(error, stage, category)))))
        redacted, _ = redact_trace(detail)
        return redacted
    except (ValueError, TypeError, TraceScanError):
        return dict(stage=stage, category=category, error_type=type(error).__name__,
                    reason='sensitive or unreadable diagnostic withheld')


_FAILURE_REPORT_STATUSES = {'REJECTED', 'FAIL', 'FAILED', 'BLOCKED', 'UNKNOWN'}


def _is_validated_role_message(outcome):
    """Recognize layered role messages whose own ``status`` field is payload.

    ``validate_role_output`` returns the already validated message itself, not
    a validation report. Gap messages legitimately carry ``status='UNKNOWN'``
    (or ``NEED_CONTEXT``), and an L0 final delivery may carry ``BLOCKED``.
    Require the schema-shaped fields so a genuine validation report with a
    failure status is never mistaken for a validated role message.
    """
    if not isinstance(outcome.get('target'), str) or not outcome['target']:
        return False
    kind = outcome.get('kind')
    status = outcome.get('status')
    if kind in {'l2_need_context', 'l3_need_context'}:
        gap = outcome.get('gap')
        return (status in {'UNKNOWN', 'NEED_CONTEXT'}
                and isinstance(gap, dict)
                and isinstance(gap.get('category'), str)
                and isinstance(gap.get('description'), str))
    if kind == 'l0_final_delivery':
        return (status in {'DELIVERED', 'PARTIAL', 'BLOCKED'}
                and isinstance(outcome.get('summary'), str)
                and isinstance(outcome.get('result'), str))
    return False


def _validator_failed(outcome, validated_message=None):
    """Recognize failure shapes returned by original validators/callbacks.

    A callback can return a boolean, a validation report dict, or the already
    validated message itself (as ``validate_role_output`` does). Explicit
    failure markers always reject. The message's own status is accepted only
    when it is the validated message returned unchanged or a schema-shaped
    role message; genuine REJECTED/FAIL/UNKNOWN reports still reject.
    """
    if outcome is False:
        return True
    if not isinstance(outcome, dict):
        return False
    if outcome.get('verified') is False:
        return True
    gates = outcome.get('gates')
    if isinstance(gates, dict) and gates.get('enter_behavior') in {'FAIL', 'UNKNOWN'}:
        return True
    status = outcome.get('status')
    if not isinstance(status, str) or status not in _FAILURE_REPORT_STATUSES:
        return False
    if validated_message is not None and outcome == validated_message:
        return False
    if _is_validated_role_message(outcome):
        return False
    return True


def ledger_summary(store):
    """Read-only ledger breakdown by call kind (original vs repair)."""
    with store.connect() as db:
        rows = db.execute(
            "SELECT COALESCE(kind,'original'), COUNT(*), COALESCE(SUM(cost),0) FROM ledger GROUP BY COALESCE(kind,'original')"
        ).fetchall()
    return {str(kind): dict(calls=int(calls), cost=float(cost)) for kind, calls, cost in rows}


class DeepSeekFlashRepair:
    def __init__(self, store, config=None, *, transport=None):
        self.store = store
        self.transport = transport
        raw = copy.deepcopy(config if config is not None else load_repair_config())
        validate('repair_teacher_v013', raw)
        self.raw_config = raw
        self.config, self.activation = effective_config(raw)
        validate('repair_teacher_v013', self.config)
        self.fingerprint = digest(self.config)

    def status(self):
        c = self.config
        reasons = []
        for key in ('enabled', 'network_enabled', 'paid_provider_enabled'):
            if c[key] is not True:
                reasons.append(key + ' is disabled')
        if c['max_repair_calls'] <= 0 or c['reservation_per_call'] <= 0 or c['max_paid_budget'] < c['reservation_per_call']:
            reasons.append('positive call and conservative paid budgets are required')
        if c['global_max_total_calls'] <= 0 or c['global_max_paid_budget'] < c['reservation_per_call']:
            reasons.append('explicit shared-ledger call and paid caps are required')
        if not c['currency']:
            reasons.append('operator must specify reservation currency')
        for key in ('model_env', 'base_url_env', 'api_key_env'):
            # Only presence is reported. Environment values never enter status or Store.
            if not os.environ.get(c['provider'][key]):
                reasons.append(key + ' is not configured')
        reservations = [row for row in self.store.records('raw')
                        if row.get('kind') == 'paid-repair-reservation']
        reserved_amount = sum((Decimal(str(row['reserved'])) for row in reservations), Decimal(0))
        ledger = ledger_summary(self.store)
        ready = not reasons
        return dict(status='READY' if ready else 'BLOCKED', reasons=reasons,
                    network_calls=ledger.get('repair', {}).get('calls', 0),
                    network_calls_scope='repair ledger reservations; not confirmed HTTP or billing',
                    automatic_fallback=ready,
                    enabled=c['enabled'], network_enabled=c['network_enabled'],
                    paid_provider_enabled=c['paid_provider_enabled'],
                    one_click=self.activation['one_click'], activation=self.activation['source'],
                    currency=c['currency'], max_repair_calls=c['max_repair_calls'],
                    max_paid_budget=c['max_paid_budget'], reservation_per_call=c['reservation_per_call'],
                    reserved_calls=len(reservations), reserved_amount=float(reserved_amount),
                    remaining_calls=max(0, c['max_repair_calls'] - len(reservations)),
                    remaining_budget=float(max(Decimal(0), Decimal(str(c['max_paid_budget'])) - reserved_amount)),
                    ledger_by_kind=ledger, training_eligible=False)

    def _event(self, queue, item_id, event_type, operation_id, payload):
        return queue.add_repair_event(item_id, event_type, operation_id=operation_id,
                                      payload=dict(payload, training_eligible=False))

    def block_item(self, item_id, *, operation_id, reason):
        """Persist an honest BLOCKED result for a queued item without a call."""
        queue = RepairQueue(self.store)
        item = queue.item(item_id)
        resolved = {key: os.environ.get(self.config['provider'][key + '_env'], '') for key in ('model', 'base_url')}
        scope = digest([self.fingerprint, resolved, item_id, operation_id])
        transport_kind = 'http' if self.transport is None else 'http_fixture'
        trace_ref = self._record_blocked(queue, item, scope, operation_id, str(reason), transport_kind)
        return dict(status='BLOCKED', verified=False, item_id=item_id, operation_id=operation_id,
                    reason=str(reason), repair_trace_ref=trace_ref, training_eligible=False)

    def _record_blocked(self, queue, item, scope, operation_id, reason, transport=None):
        trace = dict(kind='repair-result', run_id=item.get('run_id') or 'repair',
                     item_id=item['item_id'], scope=scope, operation_id=operation_id,
                     status='BLOCKED', reason=reason, verified=False, submitted=False,
                     mode=item.get('mode'), transport=transport, output_ref=None,
                     training_eligible=False)
        trace_id = 'repair-trace:' + digest([scope, 'blocked', reason])
        trace_ref = self.store.artifact(trace)
        self.store.append('raw', trace_id, dict(trace, trace_ref=trace_ref))
        self._event(queue, item['item_id'], 'BLOCKED', 'blocked:' + scope,
                    dict(status='BLOCKED', reason=reason, trace_ref=trace_ref,
                         operation_id=operation_id, submitted=False, verified=False))
        return trace_ref

    def _record_attempt(self, queue, item, scope, operation_id, transport_kind,
                        visible_redacted, visible_ref, redaction):
        attempt = dict(kind='repair-attempt', run_id=item.get('run_id') or 'repair',
                       item_id=item['item_id'], scope=scope, operation_id=operation_id,
                       mode='real', transport=transport_kind, provider=self.config['provider']['name'],
                       request_ref=visible_ref, request_redacted=visible_redacted,
                       redactions=redaction['redactions'], replay_exact=redaction['replay_exact'],
                       redaction_rules_version=redaction['redaction_rules_version'],
                       training_eligible=False)
        attempt_ref = self.store.artifact(attempt)
        self.store.append('raw', 'repair-trace:' + scope + ':attempt', dict(attempt, trace_ref=attempt_ref))
        self._event(queue, item['item_id'], 'REPAIR_ATTEMPT', 'attempt:' + scope,
                    dict(status='ATTEMPTED', trace_ref=attempt_ref, transport=transport_kind,
                         operation_id=operation_id))
        return attempt_ref

    def _record_result(self, queue, item, scope, operation_id, status, verified,
                       transport_kind, response_redacted, redactions, replay_exact,
                       adaptation, validation, candidate_ref, output_ref, reason=None,
                       submitted=False):
        trace = dict(kind='repair-result', run_id=item.get('run_id') or 'repair',
                     item_id=item['item_id'], scope=scope, operation_id=operation_id,
                     status=status, verified=bool(verified), submitted=bool(submitted),
                     mode='real', transport=transport_kind,
                     response_redacted=response_redacted, redactions=redactions,
                     replay_exact=replay_exact, redaction_rules_version=REDACTION_RULES_VERSION,
                     adaptation=adaptation, validation=validation, candidate_ref=candidate_ref,
                     output_ref=output_ref, reason=reason, training_eligible=False)
        trace_ref = self.store.artifact(trace)
        self.store.append('raw', 'repair-trace:' + scope + ':result', dict(trace, trace_ref=trace_ref))
        self._event(queue, item['item_id'], 'REPAIR_RESULT', 'result:' + scope,
                    dict(status=status, verified=bool(verified), candidate_ref=candidate_ref,
                         trace_ref=trace_ref, operation_id=operation_id, submitted=False,
                         automatic_negative=False))
        return trace_ref

    def stage(self, item_id, *, operation_id, operator_enabled=False, execution_ready=False,
              response_schema=None, validate=None, validate_label=None, production=False):
        """Consume one queued repair item; return an immutable verified/rejected result.

        Success requires both the supplied/original schema and the caller's
        original validation callback to pass. Mechanical JSON adaptation runs
        first and never changes semantics. Disabled configuration, exhausted
        budgets and interrupted reservations raise PaidRepairBlocked (and are
        recorded as BLOCKED when an item has been resolved).
        """
        from .legacy_entries import ensure_not_production
        ensure_not_production("repair_teacher", production=production)
        if not isinstance(operation_id, str) or not operation_id or len(operation_id) > 256:
            raise PaidRepairBlocked('nonempty bounded repair operation ID required')
        if not operator_enabled:
            raise PaidRepairBlocked('explicit operator repair opt-in required')
        status = self.status()
        if status['status'] != 'READY':
            raise PaidRepairBlocked('; '.join(status['reasons']))
        if not execution_ready:
            raise PaidRepairBlocked('operator must confirm task execution prerequisites before paid repair')
        queue = RepairQueue(self.store)
        item = queue.item(item_id)
        if item['category'] not in {'MODEL_ERROR', 'PROTOCOL_ERROR'}:
            raise PaidRepairBlocked('configuration/infra/UNKNOWN items do not trigger paid model repair')
        if item['mode'] != 'real':
            raise PaidRepairBlocked('mock/synthetic/operator replay failures do not trigger paid repair')
        packet = queue.public_packet(item_id)
        resolved = {key: os.environ.get(self.config['provider'][key + '_env'], '') for key in ('model', 'base_url')}
        scope = digest([self.fingerprint, resolved, item_id, operation_id])
        record_id = 'paid-repair:' + scope
        lock = self.store.root / 'paid-repair.lock'
        transport_kind = 'http' if self.transport is None else 'http_fixture'
        with lock.open('a+') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            done = self.store.get('raw', record_id + ':result')
            if done:
                return done
            if self.store.get('raw', record_id + ':reservation'):
                reason = 'repair was reserved/interrupted; inspect evidence, do not automatically resample'
                self._record_blocked(queue, item, scope, operation_id, reason, transport_kind)
                raise PaidRepairBlocked(reason)
            reservations = [row for row in self.store.records('raw') if row.get('kind') == 'paid-repair-reservation']
            c = self.config
            if any(row['currency'] != c['currency'] for row in reservations):
                reason = 'reservation currencies cannot be mixed'
                self._record_blocked(queue, item, scope, operation_id, reason, transport_kind)
                raise PaidRepairBlocked(reason)
            planned = sum((Decimal(str(row['reserved'])) for row in reservations), Decimal(0)) + Decimal(str(c['reservation_per_call']))
            if len(reservations) >= c['max_repair_calls'] or planned > Decimal(str(c['max_paid_budget'])):
                reason = 'repair-specific paid budget exhausted'
                self._record_blocked(queue, item, scope, operation_id, reason, transport_kind)
                raise PaidRepairBlocked(reason)
            schema = copy.deepcopy(response_schema) if response_schema is not None else _schema_from_packet(packet)
            if schema is None:
                schema = exploration_schema([], allow_suggestions=True)
            if not isinstance(schema, dict):
                raise PaidRepairBlocked('repair response schema must be an object')
            visible = dict(
                repair=packet,
                exploration=dict(version='teacher-repair-0.1.0', tools=[], enabled_tools=[], history=[],
                                 mode='EXPLORE',
                                 instruction='Return only the corrected structured JSON matching the required schema; do not change unrelated semantics or add credentials.'),
            )
            try:
                visible_redacted, redaction = redact_trace(visible)
            except TraceScanError:
                reason = 'trace redaction scan failed'
                self._record_blocked(queue, item, scope, operation_id, reason, transport_kind)
                raise PaidRepairBlocked(reason) from None
            visible_ref = self.store.artifact(visible_redacted)
            self.store.append('raw', record_id + ':reservation', dict(kind='paid-repair-reservation',
                scope=scope, item_id=item_id, reserved=c['reservation_per_call'], currency=c['currency'],
                actual_cost=None, execution_readiness='operator-attested; not execution evidence',
                input_ref=visible_ref, call_kind='repair', training_eligible=False))
            self._record_attempt(queue, item, scope, operation_id, transport_kind,
                                 visible_redacted, visible_ref, redaction)
            provider = dict(c['provider'], **resolved, paid=True, response_mode='json', temperature=0,
                            max_output_tokens=c['max_output_tokens'], max_cost_per_call=c['reservation_per_call'])
            client_config = dict(providers={'repair': provider}, routing={'high_level_decomposition': 'repair'},
                network_enabled=True, paid_provider_enabled=True, max_retries=0,
                max_total_calls=c['global_max_total_calls'], max_paid_budget=c['global_max_paid_budget'],
                timeout_seconds=c['timeout_seconds'], versions={'repair_adapter': self.fingerprint})
            try:
                client = Client(client_config, self.store, transport=self.transport, ledger_kind='repair')
                response = client.request('high_level_decomposition', 'repair_candidate_v013', visible_redacted,
                                          sample_id=scope, response_schema=schema)
            except Exception as error:
                provider_reason = str(error)
                budget_blocked = provider_reason in {'call budget exhausted', 'paid budget exhausted'}
                detail = _safe_error(error, 'repair.provider',
                                     'CONFIGURATION_BLOCKED' if budget_blocked else 'INFRASTRUCTURE_ERROR')
                reason = detail.get('reason') if isinstance(detail, dict) else None
                self._record_result(queue, item, scope, operation_id,
                    'BLOCKED' if budget_blocked else 'PROVIDER_ERROR', False, transport_kind,
                    None, [], True, None, dict(validator=validate_label or 'provider', verified=False, error=detail),
                    None, None, reason=str(reason or 'provider call failed'))
                # Keep the reservation (never resample automatically) and do
                # not publish a :result record on provider failure.
                if budget_blocked:
                    raise PaidRepairBlocked(provider_reason) from None
                raise
            raw_content = response.get('data')
            adapted = None
            output = None
            adaptation_error = None
            try:
                adapted = mechanical_adapt_json(raw_content)
                # Redact the parsed structure (never corrupt JSON syntax),
                # then validate exactly that redacted value.
                output, response_redaction = redact_trace(adapted['value'])
                response_redacted = canonical(output)
            except (ValueError, TypeError):
                try:
                    response_redacted, response_redaction = redact_trace(raw_content)
                except TraceScanError:
                    reason = 'trace redaction scan failed'
                    self._record_result(queue, item, scope, operation_id, 'REJECTED', False, transport_kind,
                        None, [], False, None, dict(validator=validate_label or 'caller', verified=False,
                        error=dict(stage='repair.trace', reason=reason)), None, None, reason=reason)
                    raise PaidRepairBlocked(reason) from None
                adaptation_error = 'mechanical JSON adaptation failed'
            except TraceScanError:
                reason = 'trace redaction scan failed'
                self._record_result(queue, item, scope, operation_id, 'REJECTED', False, transport_kind,
                    None, [], False, None, dict(validator=validate_label or 'caller', verified=False,
                    error=dict(stage='repair.trace', reason=reason)), None, None, reason=reason)
                raise PaidRepairBlocked(reason) from None
            wire_redactions = response.get('content_redactions') if isinstance(response, dict) else None
            if isinstance(wire_redactions, list):
                response_redaction['redactions'] = copy.deepcopy(wire_redactions) + list(response_redaction['redactions'])
                response_redaction['replay_exact'] = bool(
                    response_redaction['replay_exact'] and response.get('content_replay_exact', False))
            response_ref = self.store.artifact(dict(kind='repair-response-redacted',
                content=response_redacted, redactions=response_redaction['redactions'],
                replay_exact=response_redaction['replay_exact'],
                redaction_rules_version=response_redaction['redaction_rules_version']))
            self.store.append('raw', record_id + ':response',
                              dict(response_ref=response_ref, training_eligible=False))
            validation = dict(validator=validate_label or ('caller' if validate else 'json-schema'),
                              schema_checked=False, verified=False, error=None)
            if output is not None:
                errors = sorted(Draft202012Validator(schema).iter_errors(output), key=lambda e: str(e.path))
                if errors:
                    validation['error'] = dict(stage='repair.validation', schema=validate_label or 'repair_response_schema',
                                                path=errors[0].json_path, reason=errors[0].message,
                                                constraint=errors[0].validator)
                else:
                    validation['schema_checked'] = True
                    if validate is not None:
                        try:
                            outcome = validate(output)
                            if _validator_failed(outcome, output):
                                reason = outcome.get('reason') if isinstance(outcome, dict) else None
                                validation['error'] = dict(stage='repair.validation',
                                    reason=str(reason or 'original validator rejected repair output'))
                            else:
                                validation['verified'] = True
                        except Exception as error:
                            validation['error'] = _safe_error(error, 'repair.validation')
                    else:
                        validation['verified'] = True
            else:
                validation['error'] = dict(stage='repair.adaptation', reason=adaptation_error or 'mechanical adaptation failed')
            verified = bool(validation['verified'])
            output_ref = None
            safe_output = None
            if output is not None:
                try:
                    safe_output = public(output)
                    output_ref = self.store.artifact(safe_output)
                except (ValueError, TypeError) as error:
                    validation['staging_error'] = _safe_error(error, 'repair.staging')
                    verified = False
                    validation['verified'] = False
            candidate_event_id = None
            candidate_ref = None
            if safe_output is not None:
                try:
                    if verified and isinstance(safe_output, dict) and safe_output.get('kind') == 'primitive_suggestion':
                        from .teacher_suggestions import stage_suggestion
                        staged = stage_suggestion(self.store, safe_output, scope=scope, occurrence_id=scope,
                            visible=packet['visible'], failure_ids=[item['failure_id']])
                        candidate = queue.add_static_observation(item_id, staged, operation_id='paid-suggestion:' + scope)
                        candidate_event_id = candidate['event_id']
                    else:
                        candidate = queue.add_candidate(item_id, safe_output, operation_id='paid:' + scope,
                            origin=('deepseek-flash-paid-verified' if verified else 'deepseek-flash-paid-unverified'))
                        candidate_event_id = candidate['event_id']
                        candidate_ref = candidate['payload']['candidate_ref']
                except Exception as error:
                    validation['staging_error'] = _safe_error(error, 'repair.staging')
                    verified = False
                    validation['verified'] = False
            adaptation = adapted['report'] if adapted else None
            result = dict(kind='paid-repair-result', status='VERIFIED' if verified else 'REJECTED',
                item_id=item_id, scope=scope, response_ref=response_ref,
                candidate_event_id=candidate_event_id, candidate_ref=candidate_ref,
                submitted=False, verified=verified, actual_cost=None, mode='real',
                transport=transport_kind, adaptation=adaptation, validation=validation,
                output_ref=output_ref, output=(safe_output if verified else None),
                staging_error=validation.get('staging_error'), operation_id=operation_id,
                training_eligible=False, automatic_negative=False)
            trace_ref = self._record_result(queue, item, scope, operation_id,
                result['status'], verified, transport_kind, response_redacted,
                response_redaction['redactions'], response_redaction['replay_exact'],
                adaptation, validation, candidate_ref, output_ref,
                reason=(validation.get('error') or {}).get('reason') if not verified else None)
            result['repair_trace_ref'] = trace_ref
            self.store.append('raw', record_id + ':result', result)
            return result

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("repair_teacher")
