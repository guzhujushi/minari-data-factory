"""Failure-path bridge: RepairQueue -> DeepSeekFlashRepair -> original validation.

Used by the demonstration-model invoker and teacher harness only after a
repairable model-output failure (schema/protocol). It never executes a candidate,
never grants independent evidence, never bypasses a disabled switch or budget,
and never stores unredacted model text.
"""
import copy
import inspect

from .common.client import ClientError
from .common.feedback import ConstraintError, failure, public_feedback
from .common.schema import SchemaError
from .repair_queue import RepairQueue
from .repair_teacher import (
    DeepSeekFlashRepair,
    PaidRepairBlocked,
    normalize_repair_mode,
    redact_trace,
)
from .teacher_tools import public
from .trace_capture import TraceScanError


def repairable_category(error):
    """Return the queue-attributable category for repairable model failures."""
    if isinstance(error, ClientError):
        category = (getattr(error, 'feedback', {}) or {}).get('category')
        return 'PROTOCOL_ERROR' if category == 'PROTOCOL_ERROR' else None
    if isinstance(error, (SchemaError, ConstraintError)):
        return 'PROTOCOL_ERROR'
    if type(error).__name__ in {'LayeredSchemaError', 'LayeredAdaptationError', 'JSONDecodeError'}:
        return 'PROTOCOL_ERROR'
    # Validator/static semantics failures may be supplied by a caller that
    # re-runs the original Validator; keep the queue's MODEL_ERROR attribution.
    if getattr(error, 'repair_category', None) in {'MODEL_ERROR', 'PROTOCOL_ERROR'}:
        return error.repair_category
    return None


def failure_for_repair(error, stage):
    """Build a public, redaction-ready failure envelope for a repair item."""
    category = repairable_category(error)
    if category is None:
        return None
    try:
        detail = failure(error, stage, category)
        detail = public(public_feedback(detail))
        detail['category'] = category
        detail['repairable'] = True
        return copy.deepcopy(detail)
    except (ValueError, TypeError, RecursionError):
        return dict(stage=stage, category=category, error_type=type(error).__name__,
                    reason='sensitive or unreadable diagnostic withheld', repairable=True)


class RepairBridge:
    """Resolve one failure into a queue item and optionally consume it."""

    def __init__(self, store, adapter=None, *, queue=None):
        self.store = store
        self.queue = queue or RepairQueue(store)
        self.adapter = adapter if adapter is not None else DeepSeekFlashRepair(store)

    def status(self):
        return self.adapter.status()

    def enqueue_failure(self, *, run_id, task_id, target, failure_id, failure,
                        before, after, context, candidate=None, mode='unknown',
                        source_record_id=None, verification_mode=None,
                        observation_refs=(), validator_refs=()):
        """Redact evidence and append one idempotent repair-queue item."""
        try:
            failure_redacted, _ = redact_trace(failure)
            context_redacted, _ = redact_trace(context)
            before_redacted, _ = redact_trace(before if before is not None else context)
            after_redacted, _ = redact_trace(after if after is not None else context)
            candidate_redacted = redact_trace(candidate)[0] if candidate is not None else None
        except TraceScanError as error:
            raise ValueError('repair trace redaction scan failed') from error
        before_ref = self.store.artifact(before_redacted)
        after_ref = self.store.artifact(after_redacted)
        context_ref = self.store.artifact(context_redacted)
        candidate_ref = self.store.artifact(candidate_redacted) if candidate_redacted is not None else None
        public(context_redacted)
        if candidate_redacted is not None:
            public(candidate_redacted)
        return self.queue.enqueue(
            run_id=run_id or 'unknown', task_id=task_id or 'unknown', target=target or 'unknown',
            failure_id=failure_id, failure=failure_redacted, before_ref=before_ref,
            after_ref=after_ref, context_ref=context_ref, candidate_ref=candidate_ref,
            observation_refs=list(observation_refs), validator_refs=list(validator_refs),
            source_record_id=source_record_id, mode=normalize_repair_mode(mode),
            verification_mode=verification_mode)

    def maybe_repair(self, item, *, operation_id, response_schema, validate, validate_label=None,
                     ledger_context=None):
        """Consume using the original validator callback; never silently retry.

        Returns a structured summary. When the configuration is explicitly off,
        no Client is constructed and the result is DISABLED (zero paid calls).
        When enabled but blocked by budget/configuration, a BLOCKED record is
        persisted and returned; the original failure remains the caller's error.
        """
        if ledger_context is not None:
            replay = getattr(self.adapter, 'replay_cached', None)
            if callable(replay):
                cached = replay(ledger_context)
                if cached is not None:
                    return cached
        status = self.adapter.status()
        gates_on = all(status.get(key) is True for key in
                       ('enabled', 'network_enabled', 'paid_provider_enabled'))
        if not gates_on:
            return dict(status='DISABLED', verified=False, item_id=item['item_id'],
                        operation_id=operation_id, reasons=list(status.get('reasons', [])),
                        automatic_fallback=False, training_eligible=False)
        if status.get('status') != 'READY':
            try:
                blocked = self.adapter.block_item(item['item_id'], operation_id=operation_id,
                                                  reason='; '.join(status.get('reasons', [])) or 'repair configuration blocked')
            except Exception as error:
                return dict(status='BLOCKED', verified=False, item_id=item['item_id'],
                            operation_id=operation_id, reason=str(error), training_eligible=False)
            return dict(blocked, training_eligible=False)
        try:
            stage_kwargs = dict(
                operation_id=operation_id, operator_enabled=True, execution_ready=True,
                response_schema=response_schema, validate=validate,
                validate_label=validate_label,
            )
            if ledger_context is not None:
                try:
                    parameters = inspect.signature(self.adapter.stage).parameters
                except (TypeError, ValueError):
                    parameters = {}
                if 'ledger_context' in parameters:
                    stage_kwargs['ledger_context'] = ledger_context
            return self.adapter.stage(item['item_id'], **stage_kwargs)
        except PaidRepairBlocked as error:
            return dict(status='BLOCKED', verified=False, item_id=item['item_id'],
                        operation_id=operation_id, reason=str(error), training_eligible=False)
        except Exception as error:
            return dict(status='PROVIDER_ERROR', verified=False, item_id=item['item_id'],
                        operation_id=operation_id, reason=type(error).__name__,
                        error_type=type(error).__name__, training_eligible=False)
