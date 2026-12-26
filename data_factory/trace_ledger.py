"""Persistent TRACE call ledger and failure-category routing.

This module stores one immutable ledger record for every model call that was
actually issued.  The idempotency identity is ``(run_id, task_id, layer,
attempt)`` plus a closed ``call_kind`` (``original`` or ``repair``), so a
resumed run can find completed calls before constructing a producer request.

The existing ``Store.ledger`` table remains the HTTP budget/reservation ledger;
this module uses a dedicated ``trace_calls`` table plus immutable ``raw``
records.  Nothing here changes BIR/BCS/Primitive/Validator semantics or marks a
record training-eligible.

Failure routing is deliberately four-way:

* ``SCHEMA_FORMAT`` -> repair model, then original Validator revalidation;
* ``BUSINESS_SEMANTIC`` -> business repair/regeneration path, recorded
  separately from format repair;
* ``UNKNOWN_INSUFFICIENT_INFO`` -> upward handoff, never model repair;
* ``ENVIRONMENT_INFRASTRUCTURE`` -> report only, never model repair.
"""
from __future__ import annotations

import copy
import json
import math
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Mapping

from .common.feedback import ConstraintError
from .common.schema import SchemaError, canonical, digest
from .teacher_tools import public
from .trace_capture import record_view  # re-exported trace/export gate entry point

TRACE_LEDGER_VERSION = "trace-ledger-0.1"
CALL_RECORD_KIND = "trace-ledger-call"
ROUTE_RECORD_KIND = "layered-failure-route"
IN_FLIGHT_RECONCILIATION_KIND = "trace-in-flight-reconciliation"
IN_FLIGHT_TERMINAL_STATUS = "INFRASTRUCTURE_ERROR"
IN_FLIGHT_ISOLATION = "INTERRUPTED_UNKNOWN_OUTCOME"

FAILURE_SCHEMA_FORMAT = "SCHEMA_FORMAT"
FAILURE_BUSINESS_SEMANTIC = "BUSINESS_SEMANTIC"
FAILURE_UNKNOWN_INSUFFICIENT_INFO = "UNKNOWN_INSUFFICIENT_INFO"
FAILURE_ENVIRONMENT_INFRASTRUCTURE = "ENVIRONMENT_INFRASTRUCTURE"

ROUTE_REPAIR_FORMAT = "REPAIR_FORMAT"
ROUTE_REPAIR_BUSINESS = "REPAIR_BUSINESS"
ROUTE_UPWARD_NO_REPAIR = "UPWARD_NO_REPAIR"
ROUTE_ENVIRONMENT_REPORT_ONLY = "ENVIRONMENT_REPORT_ONLY"

_ROUTE_BY_CATEGORY = {
    FAILURE_SCHEMA_FORMAT: ROUTE_REPAIR_FORMAT,
    FAILURE_BUSINESS_SEMANTIC: ROUTE_REPAIR_BUSINESS,
    FAILURE_UNKNOWN_INSUFFICIENT_INFO: ROUTE_UPWARD_NO_REPAIR,
    FAILURE_ENVIRONMENT_INFRASTRUCTURE: ROUTE_ENVIRONMENT_REPORT_ONLY,
}
_REPAIRABLE_CATEGORIES = frozenset({FAILURE_SCHEMA_FORMAT, FAILURE_BUSINESS_SEMANTIC})

_SCHEMA_TYPES = frozenset({
    "SchemaError", "LayeredSchemaError", "LayeredAdaptationError",
    "JSONDecodeError", "AdaptationError",
})
_BUSINESS_TYPES = frozenset({
    "BusinessVerificationError", "BusinessSemanticError", "SemanticValidationError",
    "SemanticError",
})
_ENV_TYPES = frozenset({
    "ProviderCallError", "HTTPError", "ConnectError", "ReadTimeout", "WriteTimeout",
    "TimeoutException", "TimeoutError", "ConnectionError", "CallCapReached",
    "ContrastBlocked", "PaidRepairBlocked", "PermissionError",
})
_SCHEMA_CATEGORIES = frozenset({
    "SCHEMA_ERROR", "PROTOCOL_ERROR", "ADAPTATION_ERROR", "FORMAT_ERROR",
    "SCHEMA_FORMAT",
})
_BUSINESS_CATEGORIES = frozenset({
    "MODEL_ERROR", "STATIC_SEMANTIC_ERROR", "BUSINESS_ERROR",
    "BUSINESS_SEMANTIC_ERROR", "SEMANTIC_ERROR", "BUSINESS_SEMANTIC",
})
_ENV_CATEGORIES = frozenset({
    "CONFIGURATION_BLOCKED", "INFRASTRUCTURE_ERROR", "PERMISSION_DENIED",
    "PERMISSION", "RATE_LIMIT", "TIMEOUT", "BUDGET_EXHAUSTED",
    "ENVIRONMENT_INFRASTRUCTURE",
})
_UNKNOWN_CATEGORIES = frozenset({
    "REASONABLE_UNKNOWN", "VALIDATION_UNKNOWN", "UNKNOWN",
    "UNKNOWN_INSUFFICIENT_INFO", "NEED_CONTEXT",
})


def utc_now():
    """UTC ISO-8601 wall-clock timestamp used as a ledger road sign."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def estimate_tokens(text: Any) -> int:
    """Deterministic rough token estimate for a missing provider usage block.

    The estimate is deliberately marked as estimated in the ledger; it is a
    conservative character/UTF-8-byte heuristic (about four bytes per token),
    never presented as provider-reported billing data.
    """
    if text is None:
        return 0
    if not isinstance(text, str):
        try:
            text = canonical(text)
        except (TypeError, ValueError):
            text = str(text)
    if not text:
        return 0
    return max(1, math.ceil(len(text.encode("utf-8")) / 4))


def _nonnegative_int(value):
    return value if type(value) is int and value >= 0 else None


def normalize_token_usage(usage, *, prompt_text: Any = "", completion_text: Any = ""):
    """Prefer response usage; estimate missing fields and mark them explicitly.

    Accepted response keys are the OpenAI-compatible ``prompt_tokens`` /
    ``completion_tokens`` / ``total_tokens`` names (with input/output aliases).
    A total-only response is split proportionally to the estimated prompt and
    completion sizes and marked estimated, so ``prompt + completion`` remains
    consistent with the reported total.  A zero total is preserved exactly.
    """
    source = usage if isinstance(usage, Mapping) else {}
    prompt = _nonnegative_int(source.get("prompt_tokens"))
    if prompt is None:
        prompt = _nonnegative_int(source.get("input_tokens"))
    completion = _nonnegative_int(source.get("completion_tokens"))
    if completion is None:
        completion = _nonnegative_int(source.get("output_tokens"))
    total = _nonnegative_int(source.get("total_tokens"))

    estimated_fields = []
    reported_fields = [name for name, value in
                       (("prompt_tokens", prompt), ("completion_tokens", completion),
                        ("total_tokens", total)) if value is not None]

    estimated_prompt = estimate_tokens(prompt_text) if prompt_text else 0
    estimated_completion = estimate_tokens(completion_text) if completion_text else 0

    if total == 0 and prompt is None and completion is None:
        prompt, completion = 0, 0
        token_source = "response"
        estimated = False
        estimated_fields = []
    else:
        if prompt is None and completion is None and total is not None and total > 0:
            denom = estimated_prompt + estimated_completion
            if denom > 0:
                prompt = min(total, int(round(total * estimated_prompt / denom)))
                completion = total - prompt
            else:
                prompt, completion = total, 0
            estimated_fields.extend(["prompt_tokens", "completion_tokens"])
        else:
            if prompt is None and total is not None and completion is not None:
                prompt = max(0, total - completion)
            elif completion is None and total is not None and prompt is not None:
                completion = max(0, total - prompt)
            if prompt is None:
                prompt = estimated_prompt
                estimated_fields.append("prompt_tokens")
            if completion is None:
                completion = estimated_completion
                estimated_fields.append("completion_tokens")
        if total is None:
            total = prompt + completion
            if "prompt_tokens" in estimated_fields or "completion_tokens" in estimated_fields:
                estimated_fields.append("total_tokens")
        if estimated_fields:
            token_source = "estimated" if not reported_fields else "mixed"
            estimated = True
        else:
            token_source = "response" if reported_fields else "estimated"
            estimated = not reported_fields

    return {
        "prompt_tokens": int(prompt),
        "completion_tokens": int(completion),
        "total_tokens": int(total),
        "token_source": token_source,
        "estimated": bool(estimated),
        "estimated_fields": sorted(set(estimated_fields)),
        "usage_reported": bool(reported_fields),
    }


def is_unknown_outcome(value) -> bool:
    """Recognize a validated UNKNOWN/NEED_CONTEXT gap (not an error)."""
    if not isinstance(value, Mapping):
        return False
    kind = value.get("kind")
    status = value.get("status")
    if kind in {"l2_need_context", "l3_need_context"} and status in {"UNKNOWN", "NEED_CONTEXT"}:
        return True
    if kind == "l1_formal_goal_contract":
        holes = value.get("holes")
        return isinstance(holes, list) and any(
            isinstance(row, Mapping) and row.get("blocking") is True for row in holes
        )
    return status in {"UNKNOWN", "NEED_CONTEXT"} and kind in {"unknown", "need_context"}


def _decision(category, reason):
    route = _ROUTE_BY_CATEGORY[category]
    return {
        "category": category,
        "route": route,
        "repair_allowed": category in _REPAIRABLE_CATEGORIES,
        "reason": reason,
        "training_eligible": False,
    }


def classify_failure(error=None, *, outcome=None):
    """Map an exception, failure envelope or validated gap to one of four routes."""
    if outcome is not None and is_unknown_outcome(outcome):
        return _decision(FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                         "validated UNKNOWN/NEED_CONTEXT gap routes upward without repair")

    envelope = error if isinstance(error, Mapping) else None
    if envelope is not None:
        category = str(envelope.get("category") or "").upper()
        verification = envelope.get("verification") or {}
        if (isinstance(verification, Mapping)
                and verification.get("executed")
                and str(verification.get("status") or "").upper() in {"FAIL", "FAILED"}):
            return _decision(FAILURE_BUSINESS_SEMANTIC,
                             "executed business/semantic verification failed")
        if category in _BUSINESS_CATEGORIES:
            return _decision(FAILURE_BUSINESS_SEMANTIC,
                             "failure envelope category is business/semantic")
        if category in _SCHEMA_CATEGORIES:
            return _decision(FAILURE_SCHEMA_FORMAT,
                             "failure envelope category is schema/format")
        if category in _UNKNOWN_CATEGORIES:
            return _decision(FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                             "failure envelope reports insufficient information")
        if category in _ENV_CATEGORIES:
            return _decision(FAILURE_ENVIRONMENT_INFRASTRUCTURE,
                             "failure envelope category is environment/infrastructure")
        error_type = str(envelope.get("error_type") or "")
        if envelope.get("repairable") is True and error_type in _BUSINESS_TYPES:
            return _decision(FAILURE_BUSINESS_SEMANTIC,
                             "business/semantic error type in failure envelope")
        if error_type in _ENV_TYPES:
            return _decision(FAILURE_ENVIRONMENT_INFRASTRUCTURE,
                             "environment/infrastructure error type in failure envelope")
        if error_type in _SCHEMA_TYPES:
            return _decision(FAILURE_SCHEMA_FORMAT,
                             "schema/format error type in failure envelope")
        return _decision(FAILURE_ENVIRONMENT_INFRASTRUCTURE,
                         "unclassified failure envelope is reported, not model-repaired")

    error_type = type(error).__name__ if error is not None else "NoneType"
    feedback = getattr(error, "feedback", None) if error is not None else None
    category = str((feedback or {}).get("category") if isinstance(feedback, Mapping) else "").upper()
    repair_category = str(getattr(error, "repair_category", "") or "").upper()

    if error_type in _ENV_TYPES or category in _ENV_CATEGORIES:
        return _decision(FAILURE_ENVIRONMENT_INFRASTRUCTURE,
                         f"{error_type} is an environment/infrastructure failure")
    if error_type in _BUSINESS_TYPES or repair_category == "MODEL_ERROR" or category in _BUSINESS_CATEGORIES:
        return _decision(FAILURE_BUSINESS_SEMANTIC,
                         f"{error_type} is a business/semantic failure")
    if (isinstance(error, (SchemaError, ConstraintError)) or error_type in _SCHEMA_TYPES
            or repair_category == "PROTOCOL_ERROR" or category in _SCHEMA_CATEGORIES):
        return _decision(FAILURE_SCHEMA_FORMAT,
                         f"{error_type} is a schema/format failure")
    if error_type in {"UnknownInsufficientInfo", "GapOutput"} or category in _UNKNOWN_CATEGORIES:
        return _decision(FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                         f"{error_type} reports insufficient information")
    return _decision(FAILURE_ENVIRONMENT_INFRASTRUCTURE,
                     f"unclassified {error_type} is reported as environment/infrastructure")


def _safe_failure(value):
    if value is None:
        return None
    if isinstance(value, Mapping):
        allowed = ("stage", "category", "error_type", "reason", "details", "repairable")
        candidate = {key: copy.deepcopy(value[key]) for key in allowed if key in value}
    else:
        candidate = {"error_type": type(value).__name__, "reason": str(value)}
    try:
        return public(candidate)
    except (ValueError, TypeError):
        return {"error_type": candidate.get("error_type") or "Unknown",
                "reason": "sensitive diagnostic withheld"}


class TraceLedger:
    """SQLite-backed per-call token/ledger store attached to a persistent Store."""

    def __init__(self, store):
        self.store = store
        self._ensure_schema()

    def _ensure_schema(self):
        with self.store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS trace_calls (
                    idempotency_key TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    layer TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    call_kind TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    status TEXT NOT NULL,
                    completed INTEGER NOT NULL DEFAULT 0,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    token_source TEXT NOT NULL DEFAULT 'estimated',
                    estimated INTEGER NOT NULL DEFAULT 1,
                    started_at TEXT,
                    finished_at TEXT,
                    duration_ms INTEGER,
                    transport TEXT,
                    raw_ref TEXT,
                    result_ref TEXT,
                    record_id TEXT,
                    payload TEXT,
                    UNIQUE(run_id, task_id, layer, attempt)
                );
                CREATE INDEX IF NOT EXISTS idx_trace_calls_run ON trace_calls(run_id);
            """)

    @staticmethod
    def idempotency_fields(run_id, task_id, layer, attempt=1, call_kind="original"):
        return {
            "run_id": str(run_id),
            "task_id": str(task_id),
            "layer": str(layer),
            "attempt": int(attempt),
            "call_kind": str(call_kind),
        }

    @classmethod
    def idempotency_key(cls, run_id, task_id, layer, attempt=1, call_kind="original"):
        fields = cls.idempotency_fields(run_id, task_id, layer, attempt, call_kind)
        return "trace-call:" + digest(fields)

    def _row_dict(self, row):
        if row is None:
            return None
        if isinstance(row, sqlite3.Row):
            value = dict(row)
        elif isinstance(row, Mapping):
            value = dict(row)
        else:
            value = {
                "idempotency_key": row[0], "run_id": row[1], "task_id": row[2],
                "layer": row[3], "attempt": row[4], "call_kind": row[5],
                "provider": row[6], "model": row[7], "status": row[8],
                "completed": row[9], "prompt_tokens": row[10],
                "completion_tokens": row[11], "total_tokens": row[12],
                "token_source": row[13], "estimated": row[14], "started_at": row[15],
                "finished_at": row[16], "duration_ms": row[17], "transport": row[18],
                "raw_ref": row[19], "result_ref": row[20], "record_id": row[21],
                "payload": row[22],
            }
        payload = value.get("payload")
        if isinstance(payload, str) and payload:
            try:
                value = json.loads(payload)
            except ValueError:
                pass
        value["completed"] = bool(value.get("completed"))
        value["estimated"] = bool(value.get("estimated"))
        return value

    def get(self, idempotency_key):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT idempotency_key,run_id,task_id,layer,attempt,call_kind,provider,model,status,"
                "completed,prompt_tokens,completion_tokens,total_tokens,token_source,estimated,"
                "started_at,finished_at,duration_ms,transport,raw_ref,result_ref,record_id,payload "
                "FROM trace_calls WHERE idempotency_key=?", (idempotency_key,)
            ).fetchone()
        return self._row_dict(row)

    def claim(self, *, run_id, task_id, layer, attempt=1, call_kind="original",
              provider="UNKNOWN", model="UNKNOWN", transport=None, started_at=None):
        """Atomically claim an idempotency key before issuing a model call."""
        fields = self.idempotency_fields(run_id, task_id, layer, attempt, call_kind)
        key = self.idempotency_key(**fields)
        started_at = started_at or utc_now()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT idempotency_key,run_id,task_id,layer,attempt,call_kind,provider,model,status,"
                "completed,prompt_tokens,completion_tokens,total_tokens,token_source,estimated,"
                "started_at,finished_at,duration_ms,transport,raw_ref,result_ref,record_id,payload "
                "FROM trace_calls WHERE idempotency_key=?", (key,)
            ).fetchone()
            if existing is not None:
                record = self._row_dict(existing)
                if record["completed"]:
                    return {"state": "completed", "key": key, "call": record}
                return {"state": "in_flight", "key": key, "call": record}
            try:
                db.execute(
                    "INSERT INTO trace_calls(idempotency_key,run_id,task_id,layer,attempt,call_kind,"
                    "provider,model,status,completed,started_at,transport) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (key, fields["run_id"], fields["task_id"], fields["layer"],
                     fields["attempt"], fields["call_kind"], str(provider), str(model),
                     "IN_FLIGHT", 0, started_at, transport),
                )
            except sqlite3.IntegrityError:
                existing = db.execute(
                    "SELECT idempotency_key,run_id,task_id,layer,attempt,call_kind,provider,model,status,"
                    "completed,prompt_tokens,completion_tokens,total_tokens,token_source,estimated,"
                    "started_at,finished_at,duration_ms,transport,raw_ref,result_ref,record_id,payload "
                    "FROM trace_calls WHERE run_id=? AND task_id=? AND layer=? AND attempt=?",
                    (fields["run_id"], fields["task_id"], fields["layer"], fields["attempt"]),
                ).fetchone()
                if existing is not None:
                    record = self._row_dict(existing)
                    if record.get("call_kind") != fields["call_kind"]:
                        raise ValueError(
                            "idempotency attempt already belongs to a different call_kind"
                        ) from None
                    return {"state": "completed" if record.get("completed") else "in_flight",
                            "key": record.get("idempotency_key", key), "call": record}
                raise
        pending = self.get(key) or {
            "idempotency_key": key, "idempotency_fields": fields, "run_id": fields["run_id"],
            "task_id": fields["task_id"], "layer": fields["layer"], "attempt": fields["attempt"],
            "call_kind": fields["call_kind"], "provider": str(provider), "model": str(model),
            "status": "IN_FLIGHT", "completed": False, "started_at": started_at,
        }
        return {"state": "claimed", "key": key, "call": pending}

    def abandon(self, idempotency_key):
        """Remove an uncompleted claim when no model call was actually issued."""
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                "DELETE FROM trace_calls WHERE idempotency_key=? AND completed=0",
                (idempotency_key,),
            )
            return cursor.rowcount > 0

    def _artifact(self, value):
        if value is None:
            return None
        try:
            public(value)
            return self.store.artifact(value)
        except (ValueError, TypeError):
            return None

    def finish(self, key, *, status, completed=True, provider=None, model=None,
               usage=None, prompt_text="", completion_text="", transport=None,
               raw=None, result=None, error=None, outcome=None, started_at=None,
               finished_at=None, duration_ms=None, sampling=None,
               model_version=None, model_version_source=None, input_ref=None,
               input_digest=None, template_digest=None, schema_digest=None,
               candidate_batch_ref=None, candidate_count=None,
               selected_candidate_id=None):
        """Persist the immutable call result and update its lookup row."""
        existing = self.get(key) or {}
        if existing.get("completed"):
            return existing
        fields = existing.get("idempotency_fields") or {
            "run_id": existing.get("run_id"), "task_id": existing.get("task_id"),
            "layer": existing.get("layer"), "attempt": existing.get("attempt", 1),
            "call_kind": existing.get("call_kind", "original"),
        }
        provider = provider or existing.get("provider") or "UNKNOWN"
        model = model or existing.get("model") or "UNKNOWN"
        started_at = started_at or existing.get("started_at") or utc_now()
        finished_at = finished_at or utc_now()
        if duration_ms is None:
            duration_ms = 0
        token_usage = normalize_token_usage(
            usage, prompt_text=prompt_text, completion_text=completion_text
        )
        raw_ref = existing.get("raw_ref") or self._artifact(raw)
        result_ref = existing.get("result_ref") or self._artifact(result)
        record = {
            "version": TRACE_LEDGER_VERSION,
            "kind": CALL_RECORD_KIND,
            "idempotency_key": key,
            "idempotency_fields": fields,
            "run_id": fields.get("run_id"),
            "task_id": fields.get("task_id"),
            "layer": fields.get("layer"),
            "attempt": fields.get("attempt"),
            "call_kind": fields.get("call_kind"),
            "provider": str(provider),
            "model": str(model),
            "status": str(status),
            "completed": bool(completed),
            "outcome": outcome,
            "prompt_tokens": token_usage["prompt_tokens"],
            "completion_tokens": token_usage["completion_tokens"],
            "total_tokens": token_usage["total_tokens"],
            "token_source": token_usage["token_source"],
            "estimated": token_usage["estimated"],
            "estimated_fields": token_usage["estimated_fields"],
            "usage_reported": token_usage["usage_reported"],
            "started_at": started_at,
            "finished_at": finished_at,
            "duration_ms": int(duration_ms),
            "transport": transport,
            "raw_ref": raw_ref,
            "result_ref": result_ref,
            "error": _safe_failure(error),
            "training_eligible": False,
        }
        optional = {
            "sampling": sampling,
            "model_version": model_version,
            "model_version_source": model_version_source,
            "input_ref": input_ref,
            "input_digest": input_digest,
            "template_digest": template_digest,
            "schema_digest": schema_digest,
            "candidate_batch_ref": candidate_batch_ref,
            "candidate_count": candidate_count,
            "selected_candidate_id": selected_candidate_id,
        }
        for key_name, value in optional.items():
            if value is not None:
                record[key_name] = copy.deepcopy(value)
        public(record)
        record_id = "trace-ledger-call:" + key
        record["record_id"] = record_id
        self.store.append("raw", record_id, record)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO trace_calls(idempotency_key,run_id,task_id,layer,attempt,call_kind,"
                "provider,model,status,completed,prompt_tokens,completion_tokens,total_tokens,"
                "token_source,estimated,started_at,finished_at,duration_ms,transport,raw_ref,"
                "result_ref,record_id,payload) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(idempotency_key) DO UPDATE SET "
                "provider=excluded.provider, model=excluded.model, status=excluded.status, "
                "completed=excluded.completed, prompt_tokens=excluded.prompt_tokens, "
                "completion_tokens=excluded.completion_tokens, total_tokens=excluded.total_tokens, "
                "token_source=excluded.token_source, estimated=excluded.estimated, "
                "started_at=excluded.started_at, finished_at=excluded.finished_at, "
                "duration_ms=excluded.duration_ms, transport=excluded.transport, "
                "raw_ref=excluded.raw_ref, result_ref=excluded.result_ref, "
                "record_id=excluded.record_id, payload=excluded.payload",
                (key, fields.get("run_id"), fields.get("task_id"), fields.get("layer"),
                 fields.get("attempt"), fields.get("call_kind"), record["provider"],
                 record["model"], record["status"], 1 if record["completed"] else 0,
                 record["prompt_tokens"], record["completion_tokens"],
                 record["total_tokens"], record["token_source"],
                 1 if record["estimated"] else 0, record["started_at"],
                 record["finished_at"], record["duration_ms"], record["transport"],
                 record["raw_ref"], record["result_ref"], record_id, canonical(record)),
            )
        return record

    def record_call(self, *, run_id, task_id, layer, attempt=1, call_kind="original",
                    provider="UNKNOWN", model="UNKNOWN", status="ACCEPTED",
                    completed=True, usage=None, prompt_text="", completion_text="",
                    transport=None, raw=None, result=None, error=None, outcome=None,
                    started_at=None, finished_at=None, duration_ms=None,
                    sampling=None, model_version=None, model_version_source=None,
                    input_ref=None, input_digest=None, template_digest=None,
                    schema_digest=None):
        """Convenience wrapper used by fixtures to record one settled call."""
        key = self.idempotency_key(run_id, task_id, layer, attempt, call_kind)
        existing = self.get(key)
        if existing and existing.get("completed"):
            return existing
        claimed = self.claim(run_id=run_id, task_id=task_id, layer=layer,
                             attempt=attempt, call_kind=call_kind,
                             provider=provider, model=model, transport=transport,
                             started_at=started_at)
        if claimed["state"] == "completed":
            return claimed["call"]
        if claimed["state"] == "in_flight" and claimed["call"].get("completed") is False:
            # A convenience fixture may overwrite a prior in-flight placeholder.
            pass
        return self.finish(claimed["key"], status=status, completed=completed,
                           provider=provider, model=model, usage=usage,
                           prompt_text=prompt_text, completion_text=completion_text,
                           transport=transport, raw=raw, result=result, error=error,
                           outcome=outcome, started_at=started_at,
                           finished_at=finished_at, duration_ms=duration_ms,
                           sampling=sampling, model_version=model_version,
                           model_version_source=model_version_source,
                           input_ref=input_ref, input_digest=input_digest,
                           template_digest=template_digest,
                           schema_digest=schema_digest)

    def completed_calls(self, run_id=None):
        query = ("SELECT idempotency_key,run_id,task_id,layer,attempt,call_kind,provider,model,status,"
                 "completed,prompt_tokens,completion_tokens,total_tokens,token_source,estimated,"
                 "started_at,finished_at,duration_ms,transport,raw_ref,result_ref,record_id,payload "
                 "FROM trace_calls WHERE completed=1")
        params = ()
        if run_id is not None:
            query += " AND run_id=?"
            params = (str(run_id),)
        query += " ORDER BY idempotency_key"
        with self.store.connect() as db:
            rows = db.execute(query, params).fetchall()
        return [self._row_dict(row) for row in rows]

    def in_flight_calls(self, run_id=None):
        """Read unresolved IN_FLIGHT claims without modifying the ledger history."""
        query = ("SELECT idempotency_key,run_id,task_id,layer,attempt,call_kind,provider,model,status,"
                 "completed,prompt_tokens,completion_tokens,total_tokens,token_source,estimated,"
                 "started_at,finished_at,duration_ms,transport,raw_ref,result_ref,record_id,payload "
                 "FROM trace_calls WHERE completed=0")
        params = ()
        if run_id is not None:
            query += " AND run_id=?"
            params = (str(run_id),)
        query += " ORDER BY idempotency_key"
        with self.store.connect() as db:
            rows = db.execute(query, params).fetchall()
        return [self._row_dict(row) for row in rows]

    @staticmethod
    def reconciliation_record_id(idempotency_key):
        return "trace-in-flight-reconciliation:" + digest([str(idempotency_key)])

    def reconciliation(self, idempotency_key):
        """Return the append-only reconciliation record for one call, if any."""
        return self.store.get("raw", self.reconciliation_record_id(idempotency_key))

    def reconcile_in_flight(self, run_id, *, reason="startup interrupted IN_FLIGHT",
                            reconciled_at=None):
        """Mark stale IN_FLIGHT claims terminal by appending reconciliation records.

        Historical ``trace_calls`` rows are never updated or deleted.  Each
        reconciliation is an immutable raw record keyed by the original call's
        idempotency key; repeated calls are idempotent.
        """
        created = []
        reconciled_at = reconciled_at or utc_now()
        for row in self.in_flight_calls(run_id):
            key = row.get("idempotency_key")
            if not key:
                continue
            record_id = self.reconciliation_record_id(key)
            existing = self.store.get("raw", record_id)
            if existing is not None:
                created.append(existing)
                continue
            record = {
                "version": TRACE_LEDGER_VERSION,
                "kind": IN_FLIGHT_RECONCILIATION_KIND,
                "run_id": row.get("run_id"),
                "task_id": row.get("task_id"),
                "layer": row.get("layer"),
                "attempt": row.get("attempt"),
                "call_kind": row.get("call_kind"),
                "idempotency_key": key,
                "trace_record_call_key": digest([
                    row.get("run_id"), row.get("task_id"), row.get("layer"),
                    row.get("attempt"), row.get("call_kind"),
                ]),
                "provider": row.get("provider"),
                "model": row.get("model"),
                "original_status": "IN_FLIGHT",
                "original_completed": False,
                "original_started_at": row.get("started_at"),
                "terminal_status": IN_FLIGHT_TERMINAL_STATUS,
                "isolation": IN_FLIGHT_ISOLATION,
                "classification": FAILURE_ENVIRONMENT_INFRASTRUCTURE,
                "counts_as_completed_call": False,
                "counts_as_model_trace": False,
                "http_attempt": "UNKNOWN_BOUNDED_BY_ONE",
                "token_usage": "UNKNOWN",
                "history_policy": "append_only_no_rewrite",
                "reason": str(reason),
                "reconciled_at": reconciled_at,
                "training_eligible": False,
            }
            public(record)
            self.store.append("raw", record_id, record)
            created.append(record)
        return created

    def aggregate(self, run_id=None):
        """Return total calls/tokens and per-layer/per-model subtotals."""
        calls = self.completed_calls(run_id)
        result = {
            "version": TRACE_LEDGER_VERSION,
            "run_id": run_id,
            "total_calls": len(calls),
            "completed_calls": sum(1 for row in calls if row.get("completed")),
            "estimated_calls": sum(1 for row in calls if row.get("estimated")),
            "prompt_tokens": sum(int(row.get("prompt_tokens") or 0) for row in calls),
            "completion_tokens": sum(int(row.get("completion_tokens") or 0) for row in calls),
            "total_tokens": sum(int(row.get("total_tokens") or 0) for row in calls),
            "by_layer": {},
            "by_model": {},
            "by_provider": {},
            "by_call_kind": {},
            "by_status": {},
            "training_eligible": False,
        }

        def bucket(container, name):
            return container.setdefault(name, {
                "calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
                "total_tokens": 0, "estimated_calls": 0,
            })

        for row in calls:
            for container, name in (
                (result["by_layer"], str(row.get("layer") or "UNKNOWN")),
                (result["by_model"], f"{row.get('provider', 'UNKNOWN')}/{row.get('model', 'UNKNOWN')}"),
                (result["by_provider"], str(row.get("provider") or "UNKNOWN")),
                (result["by_call_kind"], str(row.get("call_kind") or "original")),
                (result["by_status"], str(row.get("status") or "UNKNOWN")),
            ):
                item = bucket(container, name)
                item["calls"] += 1
                item["prompt_tokens"] += int(row.get("prompt_tokens") or 0)
                item["completion_tokens"] += int(row.get("completion_tokens") or 0)
                item["total_tokens"] += int(row.get("total_tokens") or 0)
                item["estimated_calls"] += 1 if row.get("estimated") else 0
                if container is result["by_model"]:
                    item["provider"] = row.get("provider")
                    item["model"] = row.get("model")
        return result

    def budget_counts(self, run_id, roles=("L1", "L2", "L3")):
        """Readable per-run call counts used to seed resume budgets."""
        calls = self.completed_calls(run_id)
        initial_by_role = {role: 0 for role in roles}
        initial_calls = 0
        repair_calls = 0
        for row in calls:
            if row.get("call_kind") == "repair":
                repair_calls += 1
            else:
                initial_calls += 1
                if row.get("layer") in initial_by_role:
                    initial_by_role[row["layer"]] += 1
        return {
            "total": len(calls),
            "initial_calls": initial_calls,
            "initial_by_role": initial_by_role,
            "repair_calls": repair_calls,
        }

    def record_route(self, *, run_id, task_id, layer, attempt=1,
                     category, route=None, repair_allowed=None,
                     repair_attempted=False, repair_status=None, revalidated=False,
                     original_call_key=None, repair_call_key=None,
                     outcome_status=None, failure=None, provider=None, model=None):
        """Append a deterministic, immutable failure-routing trace record."""
        if not run_id or not task_id or not layer:
            return None
        route = route or _ROUTE_BY_CATEGORY.get(category, ROUTE_ENVIRONMENT_REPORT_ONLY)
        if repair_allowed is None:
            repair_allowed = category in _REPAIRABLE_CATEGORIES
        payload = {
            "version": TRACE_LEDGER_VERSION,
            "kind": ROUTE_RECORD_KIND,
            "run_id": str(run_id),
            "task_id": str(task_id),
            "layer": str(layer),
            "attempt": int(attempt),
            "category": str(category),
            "route": str(route),
            "repair_allowed": bool(repair_allowed),
            "repair_attempted": bool(repair_attempted),
            "repair_status": repair_status,
            "revalidated": bool(revalidated),
            "original_call_key": original_call_key,
            "repair_call_key": repair_call_key,
            "outcome_status": outcome_status,
            "failure": _safe_failure(failure),
            "provider": provider,
            "model": model,
            "training_eligible": False,
        }
        public(payload)
        record_id = "layered-failure-route:" + digest([
            payload["run_id"], payload["task_id"], payload["layer"],
            payload["attempt"], payload["category"], payload["route"],
            payload["outcome_status"], payload["repair_status"],
        ])
        self.store.append("raw", record_id, payload)
        return payload

    def route_summary(self, run_id=None):
        rows = [row for row in self.store.records("raw")
                if row.get("kind") == ROUTE_RECORD_KIND
                and (run_id is None or row.get("run_id") == run_id)]
        return {
            "total": len(rows),
            "by_category": dict(sorted(Counter(row.get("category") for row in rows).items())),
            "by_route": dict(sorted(Counter(row.get("route") for row in rows).items())),
            "repair_attempts": sum(1 for row in rows if row.get("repair_attempted")),
            "repair_not_allowed": sum(1 for row in rows if not row.get("repair_allowed")),
            "training_eligible": False,
        }
