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
import secrets
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Mapping

from .common.feedback import ConstraintError
from .common.schema import SchemaError, canonical, digest, parse
from .common.storage import safe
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


# ---------------------------------------------------------------------------
# P1-01: B.1 evidence envelopes, four-denominator state events, boundary
# scan and B.2 Session identity/binding (same Store index).
# ---------------------------------------------------------------------------

EVIDENCE_VERSION = "minari.evidence/1"
SESSION_VERSION = "minari.session/1"
SESSION_TURN_VERSION = "minari.session-turn/1"
SEMANTIC_CACHE_EVENT_VERSION = "minari.semantic-cache-event/1"
MEASUREMENT_VERSION = "minari.measurement/1"
FAILURE_EVENT_VERSION = "minari.failure-event/1"
FAILURE_PAIR_VERSION = "minari.failure-pair/1"
DIAGNOSTIC_VERSION = "minari.diagnostic/1"
BOUNDARY_FLAGS = ("training_eligible", "production_enabled", "formal_export")

_EVIDENCE_KINDS = (
    "request", "raw_response", "adapted_output", "state_event", "check",
    "admission", "diff", "cache_event", "attribution", "eligibility", "measurement",
)
_DERIVED_EVIDENCE_KINDS = (
    "adapted_output", "state_event", "admission", "diff", "attribution",
    "eligibility", "measurement",
)
_PRODUCER_KINDS = (
    "runtime", "export_adapter", "verifier", "lineage_registry", "store",
    "teacher_harness", "external_adapter",
)
_USAGE_CLASSES = ("internal", "benchmark_only", "reserved", "quarantine", "unknown")
_ADMISSION_SCOPES = ("runtime_use", "isolated_audit", "review_only", "formal_training")
_ADMISSION_STATUSES = ("accepted", "isolated", "rejected", "insufficient", "not_admitted")
_TRAINING_ORIGINS = (
    "autonomous_model", "deterministic_runtime", "fixed_template_control",
    "scripted_or_mock", "human_filled", "unknown",
)
_SESSION_KEYS = ("session_id", "session_turn_id", "repository_snapshot_ref")


def _p1_nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _p1_nonneg_int(value):
    return type(value) is int and value >= 0


def _p1_pos_int(value):
    return type(value) is int and value > 0


def _p1_string_list(value, *, nonempty=False, sorted_unique=False):
    if not isinstance(value, list) or not all(_p1_nonempty(item) for item in value):
        return False
    if nonempty and not value:
        return False
    if sorted_unique and value != sorted(set(value)):
        return False
    return True


def _p1_closed(value, required, optional=()):
    errors = []
    if not isinstance(value, Mapping):
        return ["not_object"]
    for key in required:
        if key not in value:
            errors.append(f"missing_field:{key}")
    allowed = set(required) | set(optional)
    for key in value:
        if key not in allowed:
            errors.append(f"unexpected_field:{key}")
    return errors


def _p1_branch(errors, code):
    if code not in errors:
        errors.append(code)


def _p1_commit_ref_errors(refs, context, *, causal=False):
    context = context or {}
    committed = context.get("committed") or {}
    if not committed:
        return []
    errors = []
    current_seq = context.get("current_seq")
    envelope_ref = context.get("envelope_ref")
    for ref in refs:
        if causal and envelope_ref is not None and ref == envelope_ref:
            _p1_branch(errors, f"self_reference:{ref}")
            continue
        if ref not in committed:
            _p1_branch(errors, f"future_or_unknown_reference:{ref}")
            continue
        sequence = committed[ref]
        if current_seq is not None and isinstance(sequence, int) and sequence > current_seq:
            _p1_branch(errors, f"future_reference:{ref}")
    if causal and envelope_ref in committed:
        edges = {key: list(value) for key, value in (context.get("causal_edges") or {}).items()}
        edges[envelope_ref] = list(refs)
        visiting, visited = set(), set()

        def visit(node):
            if node in visiting:
                return True
            if node in visited:
                return False
            visiting.add(node)
            for nxt in edges.get(node, []):
                if visit(nxt):
                    return True
            visiting.remove(node)
            visited.add(node)
            return False

        if visit(envelope_ref):
            _p1_branch(errors, "causal_cycle")
    return errors


def validate_evidence(envelope, context=None):
    """Validate the closed B.1 ``minari.evidence/1`` envelope."""
    errors = _p1_closed(envelope, (
        "schema_version", "kind", "binding", "producer", "source", "lineage",
        "payload", "evidence_refs", "causal_refs", "training_use", "admission",
        "measurement", "training_eligible", "production_enabled", "formal_export",
    ))
    if errors:
        return sorted(set(errors))
    if envelope["schema_version"] != EVIDENCE_VERSION:
        _p1_branch(errors, "unsupported_evidence_version")
    if envelope["kind"] not in _EVIDENCE_KINDS:
        _p1_branch(errors, "unknown_evidence_kind")
    for flag in BOUNDARY_FLAGS:
        if envelope.get(flag) is not False:
            _p1_branch(errors, f"boundary_violation:{flag}")
    if not isinstance(envelope["payload"], Mapping) or not envelope["payload"]:
        _p1_branch(errors, "payload_must_be_nonempty_object")
    if not _p1_string_list(envelope["evidence_refs"], sorted_unique=True):
        _p1_branch(errors, "invalid_evidence_refs")
    if not _p1_string_list(envelope["causal_refs"]):
        _p1_branch(errors, "invalid_causal_refs")
    elif len(set(envelope["causal_refs"])) != len(envelope["causal_refs"]):
        _p1_branch(errors, "duplicate_causal_ref")

    binding = envelope["binding"]
    errors.extend(_p1_closed(binding, ("identity_status",), (
        "source_store_id", "run_id", "task_id", "node_id", "graph_revision",
        "node_version", "work_item_id", "request_id", "round", "attempt",
        "invocation_id", "candidate_id", "action_ref", "session_id",
        "session_turn_id", "repository_snapshot_ref", "session_absence_reason",
        "missing_identity_reasons",
    )))
    if isinstance(binding, Mapping):
        status = binding.get("identity_status")
        if status not in ("assigned", "unstarted", "external_candidate"):
            _p1_branch(errors, "invalid_identity_status")
        assigned_fields = ("source_store_id", "run_id", "task_id", "node_id",
                           "graph_revision", "node_version")
        production_fields = ("node_id", "graph_revision", "node_version", "work_item_id",
                             "request_id", "round", "attempt", "invocation_id",
                             "candidate_id", "action_ref")
        if status == "assigned":
            for key in assigned_fields[:3]:
                if not _p1_nonempty(binding.get(key)):
                    _p1_branch(errors, f"missing_identity:{key}")
            if not _p1_nonempty(binding.get("node_id")):
                _p1_branch(errors, "missing_identity:node_id")
            for key in ("graph_revision", "node_version"):
                if not _p1_nonneg_int(binding.get(key)):
                    _p1_branch(errors, f"missing_identity:{key}")
            if binding.get("missing_identity_reasons") not in (None, []):
                _p1_branch(errors, "assigned_identity_has_missing_reasons")
        else:
            if not _p1_string_list(binding.get("missing_identity_reasons"), nonempty=True):
                _p1_branch(errors, "missing_identity_reasons_required")
            for key in production_fields:
                if binding.get(key) is not None:
                    _p1_branch(errors, f"unproduced_identity_forbidden:{key}")
            present_task = [key for key in ("source_store_id", "run_id", "task_id")
                            if binding.get(key) is not None]
            if present_task and len(present_task) != 3:
                _p1_branch(errors, "partial_task_identity_forbidden")
        for key in ("source_store_id", "run_id", "task_id", "node_id", "work_item_id",
                    "request_id", "invocation_id", "candidate_id", "action_ref",
                    "session_id", "session_turn_id", "repository_snapshot_ref"):
            if binding.get(key) is not None and not _p1_nonempty(binding.get(key)):
                _p1_branch(errors, f"invalid_binding_field:{key}")
        for key in ("round", "attempt"):
            if binding.get(key) is not None and not _p1_pos_int(binding.get(key)):
                _p1_branch(errors, f"invalid_binding_field:{key}")
        session_present = [key for key in _SESSION_KEYS if binding.get(key) is not None]
        if session_present and len(session_present) != 3:
            _p1_branch(errors, "partial_session_identity_forbidden")
        if len(session_present) == 3:
            if binding.get("session_absence_reason") is not None:
                _p1_branch(errors, "session_absence_reason_with_session")
        else:
            if not _p1_nonempty(binding.get("session_absence_reason")):
                _p1_branch(errors, "session_absence_reason_required")

    producer = envelope["producer"]
    errors.extend(_p1_closed(producer, ("kind", "id", "version", "authority_ref")))
    if isinstance(producer, Mapping):
        if producer.get("kind") not in _PRODUCER_KINDS:
            _p1_branch(errors, "invalid_producer_kind")
        for key in ("id", "version", "authority_ref"):
            if not _p1_nonempty(producer.get(key)):
                _p1_branch(errors, f"invalid_producer_field:{key}")

    source = envelope["source"]
    errors.extend(_p1_closed(source, (
        "source_refs", "source_snapshot_refs", "permission_ref", "as_of_ref",
    ), ("inheritance_ref", "input_refs")))
    if isinstance(source, Mapping):
        if not _p1_string_list(source.get("source_refs"), nonempty=True, sorted_unique=True):
            _p1_branch(errors, "invalid_source_refs")
        if not _p1_string_list(source.get("source_snapshot_refs"), nonempty=True,
                               sorted_unique=True):
            _p1_branch(errors, "invalid_source_snapshot_refs")
        for key in ("permission_ref", "as_of_ref"):
            if not _p1_nonempty(source.get(key)):
                _p1_branch(errors, f"invalid_source_field:{key}")
        if "input_refs" in source and not _p1_string_list(
                source.get("input_refs"), nonempty=True, sorted_unique=True):
            _p1_branch(errors, "invalid_input_refs")
        if envelope.get("kind") in _DERIVED_EVIDENCE_KINDS:
            if not _p1_nonempty(source.get("inheritance_ref")):
                _p1_branch(errors, "derived_requires_inheritance_ref")
            if not _p1_string_list(source.get("input_refs"), nonempty=True,
                                   sorted_unique=True):
                _p1_branch(errors, "derived_requires_input_refs")
    if (isinstance(envelope.get("binding"), Mapping)
            and envelope["binding"].get("identity_status") in ("unstarted", "external_candidate")):
        accepted_task = all(_p1_nonempty(envelope["binding"].get(key))
                            for key in ("source_store_id", "run_id", "task_id"))
        registered_source = isinstance(source, Mapping) and _p1_string_list(
            source.get("source_refs"), nonempty=True)
        if not accepted_task and not registered_source:
            _p1_branch(errors, "unstarted_requires_registered_source_or_task")

    lineage = envelope["lineage"]
    errors.extend(_p1_closed(lineage, ("status", "usage_class", "reason_codes"), (
        "registry_snapshot_ref", "component_id", "group_id", "group_basis_ref",
        "split_policy_ref", "group_split",
    )))
    if isinstance(lineage, Mapping):
        if lineage.get("status") not in ("verified", "unverified", "conflict"):
            _p1_branch(errors, "invalid_lineage_status")
        if lineage.get("usage_class") not in _USAGE_CLASSES:
            _p1_branch(errors, "invalid_usage_class")
        if not _p1_string_list(lineage.get("reason_codes"), sorted_unique=True):
            _p1_branch(errors, "invalid_lineage_reason_codes")
        elif lineage.get("status") != "verified" and not lineage["reason_codes"]:
            _p1_branch(errors, "unverified_lineage_requires_reason")
        split = lineage.get("group_split")
        if split is not None and split not in ("train", "validation", "test"):
            _p1_branch(errors, "invalid_group_split")
        if lineage.get("usage_class") != "internal" and split == "train":
            _p1_branch(errors, "non_internal_usage_train_forbidden")
        if split in ("validation", "test") and lineage.get("status") != "verified":
            _p1_branch(errors, "unverified_evaluation_group")

    errors.extend(_p1_commit_ref_errors(list(envelope["evidence_refs"]), context))
    errors.extend(_p1_commit_ref_errors(list(envelope["causal_refs"]), context, causal=True))

    training_use = envelope["training_use"]
    errors.extend(_p1_closed(training_use, (
        "origin_class", "target_ids", "eligibility_refs", "reason_codes",
    )))
    if isinstance(training_use, Mapping):
        if training_use.get("origin_class") not in _TRAINING_ORIGINS:
            _p1_branch(errors, "invalid_origin_class")
        for key in ("target_ids", "eligibility_refs", "reason_codes"):
            if not _p1_string_list(training_use.get(key), sorted_unique=True):
                _p1_branch(errors, f"invalid_training_use:{key}")
        targets = training_use.get("target_ids") or []
        eligibility = training_use.get("eligibility_refs") or []
        if bool(targets) != bool(eligibility):
            _p1_branch(errors, "training_targets_and_eligibility_mismatch")
        if training_use.get("origin_class") != "autonomous_model" and targets:
            _p1_branch(errors, "ineligible_origin_training_use")

    admission = envelope["admission"]
    errors.extend(_p1_closed(admission, ("scope", "status", "reason_codes"), ("decision_ref",)))
    if isinstance(admission, Mapping):
        if admission.get("scope") not in _ADMISSION_SCOPES:
            _p1_branch(errors, "invalid_admission_scope")
        if admission.get("status") not in _ADMISSION_STATUSES:
            _p1_branch(errors, "invalid_admission_status")
        if not _p1_string_list(admission.get("reason_codes"), sorted_unique=True):
            _p1_branch(errors, "invalid_admission_reason_codes")
        if admission.get("scope") == "formal_training":
            if admission.get("status") != "not_admitted":
                _p1_branch(errors, "formal_training_not_admitted")
            if not admission.get("reason_codes"):
                _p1_branch(errors, "formal_denial_requires_reason")
        if admission.get("status") == "accepted" and not _p1_nonempty(
                admission.get("decision_ref")):
            _p1_branch(errors, "accepted_requires_decision_ref")

    measurement = envelope["measurement"]
    errors.extend(_p1_closed(measurement, ("status", "measurement_refs"), ("missing_reason",)))
    if isinstance(measurement, Mapping):
        if measurement.get("status") not in ("MEASURED", "UNKNOWN", "NOT_RUN", "NOT_APPLICABLE"):
            _p1_branch(errors, "invalid_measurement_status")
        refs = measurement.get("measurement_refs")
        if not _p1_string_list(refs, sorted_unique=True):
            _p1_branch(errors, "invalid_measurement_refs")
        elif refs:
            if measurement.get("missing_reason") is not None:
                _p1_branch(errors, "missing_reason_with_measurement_refs")
        else:
            if not _p1_nonempty(measurement.get("missing_reason")):
                _p1_branch(errors, "empty_measurement_requires_missing_reason")
        if measurement.get("status") == "MEASURED" and not refs:
            _p1_branch(errors, "measured_requires_measurement_ref")
    return sorted(set(errors))


validate_evidence_envelope = validate_evidence


def validate_repository_snapshot(snapshot, *, repository_id=None):
    errors = _p1_closed(snapshot, (
        "repository_id", "revision_id", "tree_digest", "parents", "authority_ref",
    ), ("worktree_overlay_ref",))
    if errors:
        return sorted(set(errors))
    for key in ("repository_id", "revision_id", "tree_digest", "authority_ref"):
        if not _p1_nonempty(snapshot.get(key)):
            _p1_branch(errors, f"invalid_snapshot_field:{key}")
    if repository_id is not None and snapshot.get("repository_id") != repository_id:
        _p1_branch(errors, "snapshot_repository_mismatch")
    if not _p1_string_list(snapshot.get("parents")):
        _p1_branch(errors, "invalid_snapshot_parents")
    if "worktree_overlay_ref" in snapshot and not _p1_nonempty(snapshot.get("worktree_overlay_ref")):
        _p1_branch(errors, "invalid_worktree_overlay_ref")
    return sorted(set(errors))


def validate_session(session, context=None):
    errors = _p1_closed(session, (
        "schema_version", "session_id", "repository_id", "workspace_binding_ref",
        "initial_snapshot_ref", "created_event_ref",
    ))
    if errors:
        return sorted(set(errors))
    if session["schema_version"] != SESSION_VERSION:
        _p1_branch(errors, "unsupported_session_version")
    for key in ("session_id", "repository_id", "workspace_binding_ref",
                "initial_snapshot_ref", "created_event_ref"):
        if not _p1_nonempty(session.get(key)):
            _p1_branch(errors, f"invalid_session_field:{key}")
    if context is not None:
        if context.get("runtime_issuer") != "runtime":
            _p1_branch(errors, "session_not_issued_by_runtime")
        if session.get("session_id") not in set(context.get("issued_session_ids") or []):
            _p1_branch(errors, "unissued_session_id")
        snapshot = context.get("initial_snapshot")
        if snapshot is not None:
            errors.extend(validate_repository_snapshot(
                snapshot, repository_id=session.get("repository_id")))
            if digest(snapshot) != session.get("initial_snapshot_ref"):
                _p1_branch(errors, "initial_snapshot_ref_mismatch")
    return sorted(set(errors))


def validate_session_turn(turn, context=None):
    errors = _p1_closed(turn, (
        "schema_version", "session_id", "turn_id", "turn_seq", "expected_head_ref",
        "request_ref", "task_binding", "repository_input_snapshot_ref",
        "inheritance_ref", "accepted_event_ref",
    ), ("previous_turn_ref",))
    if errors:
        return sorted(set(errors))
    if turn["schema_version"] != SESSION_TURN_VERSION:
        _p1_branch(errors, "unsupported_session_turn_version")
    for key in ("session_id", "turn_id", "expected_head_ref", "request_ref",
                "repository_input_snapshot_ref", "inheritance_ref", "accepted_event_ref"):
        if not _p1_nonempty(turn.get(key)):
            _p1_branch(errors, f"invalid_turn_field:{key}")
    if not _p1_pos_int(turn.get("turn_seq")):
        _p1_branch(errors, "invalid_turn_seq")
    binding = turn.get("task_binding")
    errors.extend(_p1_closed(binding, ("source_store_id", "run_id", "task_id")))
    if isinstance(binding, Mapping):
        for key in ("source_store_id", "run_id", "task_id"):
            if not _p1_nonempty(binding.get(key)):
                _p1_branch(errors, f"invalid_task_binding:{key}")
    previous = turn.get("previous_turn_ref")
    if turn.get("turn_seq") == 1:
        if previous is not None:
            _p1_branch(errors, "first_turn_predecessor_forbidden")
    elif not _p1_nonempty(previous):
        _p1_branch(errors, "subsequent_turn_requires_predecessor")
    if context is not None:
        if context.get("current_head_ref") != turn.get("expected_head_ref"):
            _p1_branch(errors, "expected_head_ref_mismatch")
        if context.get("repository_id") is not None and isinstance(context.get("snapshot"), Mapping):
            errors.extend(validate_repository_snapshot(
                context["snapshot"], repository_id=context["repository_id"]))
            if digest(context["snapshot"]) != turn.get("repository_input_snapshot_ref"):
                _p1_branch(errors, "turn_snapshot_ref_mismatch")
        prior = context.get("previous_turn")
        if prior is not None:
            if previous != prior.get("turn_id"):
                _p1_branch(errors, "turn_predecessor_mismatch")
            if turn.get("turn_seq") != prior.get("turn_seq", 0) + 1:
                _p1_branch(errors, "turn_seq_not_contiguous")
            if turn.get("expected_head_ref") != prior.get("accepted_event_ref"):
                _p1_branch(errors, "turn_head_not_previous_acceptance")
        elif previous is not None:
            _p1_branch(errors, "unknown_previous_turn")
        accepted = context.get("accepted_task_binding")
        if accepted is not None and binding != accepted:
            _p1_branch(errors, "turn_task_binding_mismatch")
    return sorted(set(errors))


def validate_semantic_cache_event(event, context=None):
    errors = _p1_closed(event, (
        "schema_version", "session_id", "turn_id", "task_binding", "node_binding",
        "kind", "key_basis_ref", "event_seq", "validation_refs", "authority_ref",
        "reason_codes",
    ), ("previous_entry_ref", "entry_ref"))
    if errors:
        return sorted(set(errors))
    if event["schema_version"] != SEMANTIC_CACHE_EVENT_VERSION:
        _p1_branch(errors, "unsupported_cache_event_version")
    for key in ("session_id", "turn_id", "key_basis_ref", "authority_ref"):
        if not _p1_nonempty(event.get(key)):
            _p1_branch(errors, f"invalid_cache_field:{key}")
    if not _p1_pos_int(event.get("event_seq")):
        _p1_branch(errors, "invalid_cache_event_seq")
    errors.extend(_p1_closed(event.get("task_binding"),
                             ("source_store_id", "run_id", "task_id")))
    if not isinstance(event.get("node_binding"), Mapping) or not event["node_binding"]:
        _p1_branch(errors, "invalid_node_binding")
    if event.get("kind") not in ("HIT", "MISS", "INVALIDATE", "UPDATE"):
        _p1_branch(errors, "invalid_cache_kind")
    if not _p1_string_list(event.get("validation_refs"), sorted_unique=True):
        _p1_branch(errors, "invalid_cache_validation_refs")
    if not _p1_string_list(event.get("reason_codes"), sorted_unique=True):
        _p1_branch(errors, "invalid_cache_reason_codes")
    kind = event.get("kind")
    if kind == "HIT":
        if not _p1_nonempty(event.get("entry_ref")):
            _p1_branch(errors, "cache_hit_requires_entry_ref")
        if not event.get("validation_refs"):
            _p1_branch(errors, "cache_hit_requires_validation")
    elif kind == "MISS":
        if event.get("entry_ref") is not None:
            _p1_branch(errors, "cache_miss_entry_ref_forbidden")
    elif kind == "INVALIDATE":
        if not _p1_nonempty(event.get("previous_entry_ref")):
            _p1_branch(errors, "cache_invalidate_requires_previous_entry")
        if event.get("entry_ref") is not None:
            _p1_branch(errors, "cache_invalidate_entry_ref_forbidden")
        if not event.get("reason_codes"):
            _p1_branch(errors, "cache_invalidate_requires_reason")
    elif kind == "UPDATE":
        if not _p1_nonempty(event.get("entry_ref")) or not _p1_nonempty(event.get("previous_entry_ref")):
            _p1_branch(errors, "cache_update_requires_entry_and_previous")
        if not event.get("validation_refs"):
            _p1_branch(errors, "cache_update_requires_validation")
        if not event.get("reason_codes"):
            _p1_branch(errors, "cache_update_requires_reason")
    if context is not None:
        if event.get("session_id") != context.get("session_id"):
            _p1_branch(errors, "cache_session_mismatch")
        if event.get("turn_id") != context.get("turn_id"):
            _p1_branch(errors, "cache_turn_mismatch")
        if context.get("current_authority_ref") != event.get("authority_ref"):
            _p1_branch(errors, "cache_authority_mismatch")
        if event.get("authority_ref") in set(context.get("revoked_authority_refs") or []):
            _p1_branch(errors, "cache_authority_revoked")
        if context.get("previous_seq") is not None and not (
                isinstance(context["previous_seq"], int)
                and event.get("event_seq") > context["previous_seq"]):
            _p1_branch(errors, "cache_event_seq_not_increasing")
        if kind == "HIT":
            if context.get("snapshot_matches") is False:
                _p1_branch(errors, "cache_hit_stale_snapshot")
            if context.get("bcs_version_matches") is False:
                _p1_branch(errors, "cache_hit_stale_bcs")
    return sorted(set(errors))


_EVIDENCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence_index (
    global_seq INTEGER NOT NULL,
    commit_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    artifact_ref TEXT NOT NULL UNIQUE,
    business_key TEXT NOT NULL UNIQUE,
    receipt_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    kind TEXT NOT NULL,
    source_store_id TEXT,
    run_id TEXT,
    task_id TEXT,
    identity_status TEXT NOT NULL,
    producer_kind TEXT NOT NULL,
    producer_id TEXT NOT NULL,
    producer_version TEXT NOT NULL,
    producer_authority_ref TEXT NOT NULL,
    admission_scope TEXT NOT NULL,
    admission_status TEXT NOT NULL,
    session_id TEXT,
    session_turn_id TEXT,
    repository_snapshot_ref TEXT,
    committed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS evidence_index_run ON evidence_index(run_id, commit_seq);
CREATE TABLE IF NOT EXISTS evidence_refs (
    artifact_ref TEXT NOT NULL,
    role TEXT NOT NULL,
    ref TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    PRIMARY KEY(artifact_ref, role, ordinal)
);
CREATE TABLE IF NOT EXISTS evidence_producers (
    kind TEXT NOT NULL,
    producer_id TEXT NOT NULL,
    version TEXT NOT NULL,
    authority_ref TEXT NOT NULL,
    status TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    PRIMARY KEY(kind, producer_id)
);
CREATE TABLE IF NOT EXISTS evidence_state_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    artifact_ref TEXT NOT NULL UNIQUE,
    denominator TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    status TEXT NOT NULL,
    task_id TEXT,
    work_item_id TEXT,
    invocation_id TEXT,
    round INTEGER,
    run_id TEXT,
    event_seq INTEGER,
    committed_at TEXT NOT NULL,
    global_seq INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS evidence_state_events_run
    ON evidence_state_events(run_id, global_seq);
"""


class EvidenceLedger:
    """Same-Store B.1 evidence index with explicit boundary and authorization."""

    training_eligible = False
    production_enabled = False
    formal_export = False

    def __init__(self, store, *, trusted_producers=None):
        self.store = store
        self._ensure_schema()
        for producer in trusted_producers or ():
            self.register_producer(**producer)

    def _ensure_schema(self):
        with self.store.transaction() as db:
            db.executescript(_EVIDENCE_SCHEMA)

    def register_producer(self, *, kind, id, version, authority_ref, status="active"):
        for name, value in (("kind", kind), ("id", id), ("version", version),
                            ("authority_ref", authority_ref)):
            if not _p1_nonempty(value):
                raise ValueError(f"producer {name} required")
        if kind not in _PRODUCER_KINDS:
            raise ValueError("invalid producer kind")
        if status not in ("active", "revoked"):
            raise ValueError("invalid producer status")
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT version,authority_ref,status FROM evidence_producers "
                "WHERE kind=? AND producer_id=?", (kind, id),
            ).fetchone()
            if row is not None:
                if (row[0], row[1], row[2]) == (version, authority_ref, status):
                    return {"status": "duplicate", "kind": kind, "id": id,
                            "version": version, "authority_ref": authority_ref}
                raise ValueError("conflicting producer registration")
            db.execute(
                "INSERT INTO evidence_producers VALUES(?,?,?,?,?,?)",
                (kind, id, version, authority_ref, status, utc_now()),
            )
        return {"status": "saved", "kind": kind, "id": id, "version": version,
                "authority_ref": authority_ref}

    def _producer_row(self, producer):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT version,authority_ref,status FROM evidence_producers "
                "WHERE kind=? AND producer_id=?", (producer["kind"], producer["id"]),
            ).fetchone()
        return row

    def _producer_write_check(self, producer):
        row = self._producer_row(producer)
        if row is None:
            return
        if row[2] != "active":
            raise ValueError("producer is revoked or inactive")
        if row[0] != producer["version"] or row[1] != producer["authority_ref"]:
            raise ValueError("producer identity/version/authority mismatch")

    def _verify_permission(self, value, ref, scope):
        if isinstance(value, Mapping):
            status = str(value.get("status") or "").lower()
            if value.get("revoked") is True or status in ("revoked", "denied", "expired", "inactive"):
                raise ValueError("source permission is revoked or denied")
            if value.get("authorized") is False:
                raise ValueError("source permission denies access")
            scopes = value.get("scopes")
            if isinstance(scopes, list) and scopes and scope not in scopes and "all" not in scopes:
                raise ValueError("source permission does not grant admission scope")
        with self.store.connect() as db:
            row = db.execute(
                "SELECT scopes,status FROM store_authorities WHERE authority_ref=?", (ref,)
            ).fetchone()
        if row is not None:
            if row[1] != "active":
                raise ValueError("source authority is revoked")
            if scope not in json.loads(row[0]):
                raise ValueError("source authority does not grant admission scope")

    def _verify_measurement(self, value):
        if not isinstance(value, Mapping):
            raise ValueError("measurement reference is not a receipt")
        version = value.get("schema_version") or value.get("version")
        kind = value.get("kind")
        if version != MEASUREMENT_VERSION and kind not in ("measurement", MEASUREMENT_VERSION):
            raise ValueError("measurement_ref is not a minari.measurement/1 receipt")

    def _read_original(self, ref, label):
        if not _p1_nonempty(ref):
            raise ValueError(f"{label} reference required")
        try:
            return self.store.read(ref)
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError(f"{label} original is missing or corrupt") from error

    def _verify_original_refs(self, envelope, *, self_ref=None):
        for ref in envelope["evidence_refs"]:
            if self_ref is not None and ref == self_ref:
                raise ValueError("evidence envelope cannot reference itself")
            self._read_original(ref, "evidence")
        for ref in envelope["causal_refs"]:
            if self_ref is not None and ref == self_ref:
                raise ValueError("evidence causal reference cannot reference itself")
        source = envelope["source"]
        for ref in source["source_refs"]:
            self._read_original(ref, "source")
        for ref in source["source_snapshot_refs"]:
            self._read_original(ref, "source snapshot")
        permission = self._read_original(source["permission_ref"], "permission")
        self._verify_permission(permission, source["permission_ref"], envelope["admission"]["scope"])
        self._read_original(source["as_of_ref"], "as_of")
        if source.get("inheritance_ref") is not None:
            self._read_original(source["inheritance_ref"], "source inheritance")
        if source.get("input_refs"):
            for ref in source["input_refs"]:
                self._read_original(ref, "source input")
        lineage = envelope["lineage"]
        for key in ("registry_snapshot_ref", "group_basis_ref", "split_policy_ref"):
            if lineage.get(key) is not None:
                self._read_original(lineage[key], f"lineage {key}")
        for ref in envelope["training_use"].get("eligibility_refs") or []:
            self._read_original(ref, "eligibility")
        decision_ref = envelope["admission"].get("decision_ref")
        if decision_ref is not None:
            self._read_original(decision_ref, "admission decision")
        for ref in envelope["measurement"].get("measurement_refs") or []:
            value = self._read_original(ref, "measurement")
            self._verify_measurement(value)

    def _causal_cycle(self, db, new_ref, new_refs, *, include_new=True):
        edges = {}
        for artifact_ref, ref in db.execute(
                "SELECT artifact_ref,ref FROM evidence_refs WHERE role='causal' ORDER BY artifact_ref,ordinal"):
            edges.setdefault(artifact_ref, []).append(ref)
        if include_new:
            edges[new_ref] = list(new_refs)
        visiting, visited = set(), set()

        def visit(node):
            if node in visiting:
                return True
            if node in visited:
                return False
            visiting.add(node)
            for nxt in edges.get(node, ()):
                if visit(nxt):
                    return True
            visiting.remove(node)
            visited.add(node)
            return False

        return visit(new_ref)

    def build_envelope(self, *, kind, payload, binding, producer, source, lineage,
                       admission, evidence_refs=(), causal_refs=(), training_use=None,
                       measurement=None):
        binding = copy.deepcopy(dict(binding))
        if binding.get("source_store_id") is None and binding.get("identity_status") != "external_candidate":
            binding["source_store_id"] = self.store.store_id
        if training_use is None:
            training_use = {
                "origin_class": "unknown", "target_ids": [],
                "eligibility_refs": [], "reason_codes": [],
            }
        if measurement is None:
            measurement = {
                "status": "NOT_APPLICABLE", "measurement_refs": [],
                "missing_reason": "not_applicable",
            }
        return {
            "schema_version": EVIDENCE_VERSION,
            "kind": kind,
            "binding": binding,
            "producer": copy.deepcopy(dict(producer)),
            "source": copy.deepcopy(dict(source)),
            "lineage": copy.deepcopy(dict(lineage)),
            "payload": copy.deepcopy(dict(payload)),
            "evidence_refs": sorted(set(evidence_refs)),
            "causal_refs": list(causal_refs),
            "training_use": copy.deepcopy(dict(training_use)),
            "admission": copy.deepcopy(dict(admission)),
            "measurement": copy.deepcopy(dict(measurement)),
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }

    def _receipt_from_row(self, row):
        keys = (
            "global_seq", "commit_seq", "artifact_ref", "business_key", "receipt_ref",
            "schema_version", "kind", "source_store_id", "run_id", "task_id",
            "identity_status", "producer_kind", "producer_id", "producer_version",
            "producer_authority_ref", "admission_scope", "admission_status",
            "session_id", "session_turn_id", "repository_snapshot_ref", "committed_at",
        )
        record = dict(zip(keys, row))
        return {
            "schema_version": "minari.evidence-receipt/1",
            "status": "committed",
            "artifact_ref": record["artifact_ref"],
            "business_key": record["business_key"],
            "receipt_ref": record["receipt_ref"],
            "commit_seq": record["commit_seq"],
            "global_seq": record["global_seq"],
            "evidence_schema_version": record["schema_version"],
            "kind": record["kind"],
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }

    def _select_row(self, db, artifact_ref):
        return db.execute(
            "SELECT global_seq,commit_seq,artifact_ref,business_key,receipt_ref,schema_version,"
            "kind,source_store_id,run_id,task_id,identity_status,producer_kind,producer_id,"
            "producer_version,producer_authority_ref,admission_scope,admission_status,"
            "session_id,session_turn_id,repository_snapshot_ref,committed_at "
            "FROM evidence_index WHERE artifact_ref=?", (artifact_ref,),
        ).fetchone()

    def record_evidence(self, envelope, *, business_key=None, state=None):
        if not isinstance(envelope, Mapping):
            raise ValueError("evidence envelope must be an object")
        envelope = copy.deepcopy(envelope)
        errors = validate_evidence(envelope)
        if errors:
            raise ValueError("invalid evidence envelope: " + ",".join(errors))
        binding = envelope["binding"]
        bound_store = binding.get("source_store_id")
        if bound_store is not None and bound_store != self.store.store_id:
            raise ValueError("source_store_id does not match this Store")
        if binding.get("identity_status") == "assigned" and bound_store != self.store.store_id:
            raise ValueError("assigned evidence must bind this Store")
        producer = envelope["producer"]
        self._producer_write_check(producer)
        ref = digest(envelope)
        self._verify_original_refs(envelope, self_ref=ref)
        business_key = business_key or ("evidence:" + ref)
        if not _p1_nonempty(business_key):
            raise ValueError("evidence business key required")
        receipt_ref = "evreceipt:" + digest({
            "schema": "minari.evidence-receipt/1",
            "artifact_ref": ref, "business_key": business_key,
        })
        # Persist the original before the state transaction publishes its index.
        self.store.artifact(envelope)
        with self.store.transaction() as db:
            existing = db.execute(
                "SELECT artifact_ref FROM evidence_index WHERE business_key=? OR artifact_ref=?",
                (business_key, ref),
            ).fetchone()
            if existing is not None:
                if existing[0] != ref:
                    raise ValueError("IDEMPOTENCY_CONFLICT: evidence business key already committed")
                row = self._select_row(db, ref)
                return self._receipt_from_row(row)
            committed_causal = {}
            for causal_ref in envelope["causal_refs"]:
                found = self._select_row(db, causal_ref)
                if found is None:
                    raise ValueError("causal_ref is not committed evidence")
                committed_causal[causal_ref] = found[1]
            if self._causal_cycle(db, ref, envelope["causal_refs"]):
                raise ValueError("causal_cycle")
            producer_row = db.execute(
                "SELECT version,authority_ref,status FROM evidence_producers "
                "WHERE kind=? AND producer_id=?", (producer["kind"], producer["id"]),
            ).fetchone()
            if producer_row is None:
                db.execute(
                    "INSERT INTO evidence_producers VALUES(?,?,?,?,?,?)",
                    (producer["kind"], producer["id"], producer["version"],
                     producer["authority_ref"], "active", utc_now()),
                )
            elif (producer_row[0] != producer["version"]
                  or producer_row[1] != producer["authority_ref"]
                  or producer_row[2] != "active"):
                raise ValueError("producer identity/version/authority mismatch")
            global_seq = self.store.next_sequence(db, "commit")
            cursor = db.execute(
                "INSERT INTO evidence_index(global_seq,artifact_ref,business_key,receipt_ref,"
                "schema_version,kind,source_store_id,run_id,task_id,identity_status,"
                "producer_kind,producer_id,producer_version,producer_authority_ref,"
                "admission_scope,admission_status,session_id,session_turn_id,"
                "repository_snapshot_ref,committed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (global_seq, ref, business_key, receipt_ref, envelope["schema_version"],
                 envelope["kind"], binding.get("source_store_id") or self.store.store_id,
                 binding.get("run_id"),
                 binding.get("task_id"), binding["identity_status"], producer["kind"],
                 producer["id"], producer["version"], producer["authority_ref"],
                 envelope["admission"]["scope"], envelope["admission"]["status"],
                 binding.get("session_id"), binding.get("session_turn_id"),
                 binding.get("repository_snapshot_ref"), utc_now()),
            )
            for ordinal, evidence_ref in enumerate(envelope["evidence_refs"]):
                db.execute(
                    "INSERT INTO evidence_refs VALUES(?,?,?,?)",
                    (ref, "evidence", evidence_ref, ordinal),
                )
            for ordinal, causal_ref in enumerate(envelope["causal_refs"]):
                db.execute(
                    "INSERT INTO evidence_refs VALUES(?,?,?,?)",
                    (ref, "causal", causal_ref, ordinal),
                )
            if state is not None:
                if not isinstance(state, Mapping):
                    raise ValueError("state event metadata must be an object")
                denominator = state.get("denominator")
                if denominator not in ("task", "work_item", "invocation", "round"):
                    raise ValueError("invalid denominator")
                subject_ref = state.get("subject_ref")
                status = state.get("status")
                if not _p1_nonempty(subject_ref) or not _p1_nonempty(status):
                    raise ValueError("state event subject_ref and status required")
                db.execute(
                    "INSERT INTO evidence_state_events(artifact_ref,denominator,subject_ref,status,"
                    "task_id,work_item_id,invocation_id,round,run_id,event_seq,committed_at,global_seq) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (ref, denominator, subject_ref, status, state.get("task_id"),
                     state.get("work_item_id"), state.get("invocation_id"),
                     state.get("round"), state.get("run_id"), int(state.get("event_seq") or 0),
                     utc_now(), global_seq),
                )
            row = self._select_row(db, ref)
            return self._receipt_from_row(row)

    def read_evidence(self, artifact_ref, *, expected_store_id=None, expected_version=None,
                      authority_ref=None, scope=None):
        with self.store.connect() as db:
            row = self._select_row(db, artifact_ref)
        if row is None:
            raise ValueError("evidence is not committed in this Store")
        receipt_row = self._receipt_from_row(row)
        try:
            envelope = self.store.read(artifact_ref)
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError("evidence artifact missing or corrupt") from error
        errors = validate_evidence(envelope)
        if errors:
            raise ValueError("stored evidence invalid: " + ",".join(errors))
        if row[5] != envelope.get("schema_version") or row[6] != envelope.get("kind"):
            raise ValueError("evidence index version/kind differs from artifact")
        if expected_version is not None and envelope.get("schema_version") != expected_version:
            raise ValueError("evidence version mismatch")
        expected_store = expected_store_id or self.store.store_id
        if row[7] != expected_store:
            raise ValueError("evidence source_store_id mismatch")
        binding = envelope["binding"]
        if binding.get("source_store_id") is not None and binding["source_store_id"] != expected_store:
            raise ValueError("evidence binding Store mismatch")
        producer = envelope["producer"]
        if (row[11], row[12], row[13], row[14]) != (
                producer["kind"], producer["id"], producer["version"], producer["authority_ref"]):
            raise ValueError("evidence producer index mismatch")
        producer_row = self._producer_row(producer)
        if producer_row is None or producer_row[2] != "active" or producer_row[:2] != (
                producer["version"], producer["authority_ref"]):
            raise ValueError("evidence producer is not currently trusted")
        self._verify_original_refs(envelope, self_ref=artifact_ref)
        with self.store.connect() as db:
            for causal_ref in envelope["causal_refs"]:
                causal_row = self._select_row(db, causal_ref)
                if causal_row is None:
                    raise ValueError("causal_ref is not committed evidence")
                if causal_row[1] >= row[1] or causal_row[0] >= row[0]:
                    raise ValueError("future or non-causal reference")
            if self._causal_cycle(db, artifact_ref, envelope["causal_refs"], include_new=False):
                raise ValueError("stored causal cycle")
        admission = envelope["admission"]
        if scope is not None:
            if scope not in _ADMISSION_SCOPES:
                raise ValueError("invalid requested admission scope")
            if scope == "formal_training":
                raise ValueError("formal_training is not admitted")
            if admission["scope"] != scope:
                raise ValueError("admission scope mismatch")
            if admission["status"] not in ("accepted", "isolated"):
                raise ValueError("evidence mode is not admitted for scope")
            if not _p1_nonempty(authority_ref):
                raise ValueError("authority_ref required for scoped evidence read")
            self.store.require_authority(authority_ref, scope)
        elif authority_ref is not None:
            if admission["scope"] == "formal_training":
                raise ValueError("formal_training is not admitted")
            self.store.require_authority(authority_ref, admission["scope"])
        # Preserve the original receipt road signs for replay.
        _ = receipt_row
        return copy.deepcopy(envelope)

    def read_for_scope(self, artifact_ref, *, scope, authority_ref):
        return self.read_evidence(artifact_ref, scope=scope, authority_ref=authority_ref)

    def receipt(self, artifact_ref):
        with self.store.connect() as db:
            row = self._select_row(db, artifact_ref)
        if row is None:
            raise ValueError("evidence is not committed in this Store")
        return self._receipt_from_row(row)

    def envelopes(self, *, run_id=None, kind=None, scope=None):
        query = "SELECT artifact_ref FROM evidence_index WHERE 1=1"
        params = []
        if run_id is not None:
            query += " AND run_id=?"
            params.append(run_id)
        if kind is not None:
            query += " AND kind=?"
            params.append(kind)
        if scope is not None:
            query += " AND admission_scope=?"
            params.append(scope)
        query += " ORDER BY commit_seq"
        with self.store.connect() as db:
            refs = [row[0] for row in db.execute(query, params)]
        return [self.read_evidence(ref) for ref in refs]

    def record_state_event(self, *, denominator, subject_ref, status, binding, payload,
                           producer, source, lineage, admission, evidence_refs=(),
                           causal_refs=(), business_key=None, task_id=None,
                           work_item_id=None, invocation_id=None, round=None,
                           run_id=None, event_seq=0):
        envelope = self.build_envelope(
            kind="state_event", payload=payload, binding=binding, producer=producer,
            source=source, lineage=lineage, admission=admission,
            evidence_refs=evidence_refs, causal_refs=causal_refs,
        )
        state = {
            "denominator": denominator, "subject_ref": subject_ref, "status": status,
            "task_id": task_id, "work_item_id": work_item_id,
            "invocation_id": invocation_id, "round": round,
            "run_id": run_id, "event_seq": event_seq,
        }
        return self.record_evidence(envelope, business_key=business_key, state=state)

    def record_task_accepted(self, *, task_binding, request_ref, producer, source, lineage,
                             admission, evidence_refs=(), causal_refs=(),
                             session_id=None, session_turn_id=None,
                             repository_snapshot_ref=None, session_absence_reason=None,
                             missing_identity_reasons=None, business_key=None):
        if not isinstance(task_binding, Mapping):
            raise ValueError("task_binding must be an object")
        binding_errors = _p1_closed(task_binding, ("source_store_id", "run_id", "task_id"))
        if binding_errors:
            raise ValueError("invalid task_binding: " + ",".join(binding_errors))
        if task_binding["source_store_id"] != self.store.store_id:
            raise ValueError("task binding source_store_id mismatch")
        self._read_original(request_ref, "request")
        binding = {
            "identity_status": "unstarted",
            "source_store_id": task_binding["source_store_id"],
            "run_id": task_binding["run_id"],
            "task_id": task_binding["task_id"],
            "missing_identity_reasons": list(missing_identity_reasons or (
                "node_not_produced", "invocation_not_started",
            )),
        }
        session_values = (session_id, session_turn_id, repository_snapshot_ref)
        if any(value is not None for value in session_values):
            if not all(_p1_nonempty(value) for value in session_values):
                raise ValueError("partial session identity forbidden")
            binding.update({
                "session_id": session_id, "session_turn_id": session_turn_id,
                "repository_snapshot_ref": repository_snapshot_ref,
            })
        else:
            binding["session_absence_reason"] = (
                session_absence_reason or "no_session_identity_for_accepted_task"
            )
        refs = sorted(set(list(evidence_refs) + [request_ref]))
        return self.record_state_event(
            denominator="task", subject_ref=task_binding["task_id"], status="ACCEPTED",
            binding=binding, payload={"event": "TASK_ACCEPTED", "status": "ACCEPTED",
                                      "request_ref": request_ref},
            producer=producer, source=source, lineage=lineage, admission=admission,
            evidence_refs=refs, causal_refs=causal_refs, business_key=business_key,
            task_id=task_binding["task_id"], run_id=task_binding["run_id"],
        )

    def record_work_item_planned(self, *, task_binding, work_item_id, node_id,
                                 graph_revision, node_version, producer, source, lineage,
                                 admission, evidence_refs=(), causal_refs=(),
                                 request_ref=None, session_id=None, session_turn_id=None,
                                 repository_snapshot_ref=None,
                                 session_absence_reason=None, business_key=None):
        if not isinstance(task_binding, Mapping):
            raise ValueError("task_binding must be an object")
        binding_errors = _p1_closed(task_binding, ("source_store_id", "run_id", "task_id"))
        if binding_errors:
            raise ValueError("invalid task_binding: " + ",".join(binding_errors))
        if task_binding["source_store_id"] != self.store.store_id:
            raise ValueError("task binding source_store_id mismatch")
        for name, value in (("work_item_id", work_item_id), ("node_id", node_id)):
            if not _p1_nonempty(value):
                raise ValueError(f"{name} required")
        if not _p1_nonneg_int(graph_revision) or not _p1_nonneg_int(node_version):
            raise ValueError("graph_revision and node_version must be nonnegative integers")
        binding = {
            "identity_status": "assigned",
            "source_store_id": task_binding["source_store_id"],
            "run_id": task_binding["run_id"],
            "task_id": task_binding["task_id"],
            "node_id": node_id,
            "graph_revision": graph_revision,
            "node_version": node_version,
            "work_item_id": work_item_id,
        }
        session_values = (session_id, session_turn_id, repository_snapshot_ref)
        if any(value is not None for value in session_values):
            if not all(_p1_nonempty(value) for value in session_values):
                raise ValueError("partial session identity forbidden")
            binding.update({
                "session_id": session_id, "session_turn_id": session_turn_id,
                "repository_snapshot_ref": repository_snapshot_ref,
            })
        else:
            binding["session_absence_reason"] = (
                session_absence_reason or "no_session_identity_for_planned_work"
            )
        refs = list(evidence_refs)
        if request_ref is not None:
            self._read_original(request_ref, "request")
            refs.append(request_ref)
        return self.record_state_event(
            denominator="work_item", subject_ref=work_item_id, status="PLANNED",
            binding=binding,
            payload={"event": "WORK_ITEM_PLANNED", "status": "PLANNED",
                     "work_item_id": work_item_id},
            producer=producer, source=source, lineage=lineage, admission=admission,
            evidence_refs=refs, causal_refs=causal_refs, business_key=business_key,
            task_id=task_binding["task_id"], work_item_id=work_item_id,
            run_id=task_binding["run_id"],
        )

    def _scan_record_flags(self, value, *, new_schema, expected_flags, source, ident,
                           true_counts, new_missing, legacy_missing, violations,
                           isolation_negatives, isolated_counter, legacy_missing_entries):
        if not isinstance(value, Mapping):
            return
        present_any_true = False
        for flag in BOUNDARY_FLAGS:
            if flag in value and value[flag] is True:
                true_counts[flag] = true_counts.get(flag, 0) + 1
                present_any_true = True
                violations.append({
                    "type": "boundary_true", "flag": flag, "channel": source,
                    "id": ident, "new_schema": bool(new_schema),
                })
            elif flag in value and value[flag] is not False:
                violations.append({
                    "type": "boundary_non_boolean", "flag": flag, "channel": source,
                    "id": ident,
                })
        isolated = (
            str((value.get("admission") or {}).get("scope") if isinstance(value.get("admission"), Mapping) else value.get("scope") or "")
            in ("isolated_audit", "review_only")
            or value.get("export_scope") == "quarantine"
            or str(value.get("kind") or "") in ("diagnostic", "minari.diagnostic/1")
        )
        if isolated:
            isolated_counter["count"] += 1
            if present_any_true:
                isolation_negatives.append({
                    "source": source, "id": ident,
                    "reason": "isolated_record_has_true_boundary_flag",
                })
        missing = [flag for flag in expected_flags if flag not in value]
        if missing:
            if new_schema:
                for flag in missing:
                    new_missing[flag] = new_missing.get(flag, 0) + 1
                violations.append({
                    "type": "new_record_missing_boundary", "channel": source,
                    "id": ident, "missing": missing,
                })
            elif source == "raw":
                for flag in missing:
                    legacy_missing[flag] = legacy_missing.get(flag, 0) + 1
                legacy_missing_entries.append({
                    "channel": source, "id": ident, "missing": missing,
                    "legacy_version": value.get("version") or value.get("schema")
                    or value.get("schema_version") or "unversioned",
                    "historical_version_assumption": True,
                    "backfilled": False,
                    "export_allowed": False,
                })

    def boundary_scan(self):
        """Scan new indexes and legacy raw without backfilling old values."""
        true_counts = {}
        new_missing = {}
        legacy_missing = {}
        legacy_missing_entries = []
        violations = []
        isolation_negatives = []
        isolated_counter = {"count": 0}
        new_checked = 0
        published_checked = 0
        legacy_raw_checked = 0
        with self.store.connect() as db:
            evidence_refs = [row[0] for row in db.execute(
                "SELECT artifact_ref FROM evidence_index ORDER BY commit_seq"
            )]
            pairs = []
            diagnostics = []
            failure_events = []
            has_pairs = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='failure_pairs'"
            ).fetchone() is not None
            has_diag = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='failure_diagnostics'"
            ).fetchone() is not None
            has_events = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='failure_events'"
            ).fetchone() is not None
            if has_pairs:
                pairs = [row[0] for row in db.execute("SELECT pair_ref FROM failure_pairs")]
            if has_diag:
                diagnostics = [row[0] for row in db.execute(
                    "SELECT diagnostic_ref FROM failure_diagnostics")]
            if has_events:
                failure_events = [row[0] for row in db.execute(
                    "SELECT artifact_ref FROM failure_events")]
            has_session_events = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_events'"
            ).fetchone() is not None
            session_events = []
            if has_session_events:
                session_events = [row[0] for row in db.execute(
                    "SELECT artifact_ref FROM session_events")]
            raw_rows = db.execute(
                "SELECT id,payload FROM records WHERE channel='raw' ORDER BY id"
            ).fetchall()
        for ref in evidence_refs:
            new_checked += 1
            try:
                value = self.store.read(ref)
            except (KeyError, OSError, TypeError, ValueError):
                violations.append({"type": "new_artifact_missing_or_corrupt",
                                   "channel": "evidence_index", "id": ref})
                continue
            self._scan_record_flags(
                value, new_schema=True, expected_flags=BOUNDARY_FLAGS,
                source="evidence_index", ident=ref, true_counts=true_counts,
                new_missing=new_missing, legacy_missing=legacy_missing,
                violations=violations, isolation_negatives=isolation_negatives,
                isolated_counter=isolated_counter,
                legacy_missing_entries=legacy_missing_entries,
            )
        for ref in pairs:
            published_checked += 1
            try:
                value = self.store.read(ref)
            except (KeyError, OSError, TypeError, ValueError):
                violations.append({"type": "new_artifact_missing_or_corrupt",
                                   "channel": "failure_pairs", "id": ref})
                continue
            self._scan_record_flags(
                value, new_schema=True, expected_flags=("training_eligible",),
                source="failure_pairs", ident=ref, true_counts=true_counts,
                new_missing=new_missing, legacy_missing=legacy_missing,
                violations=violations, isolation_negatives=isolation_negatives,
                isolated_counter=isolated_counter,
                legacy_missing_entries=legacy_missing_entries,
            )
        for ref in diagnostics:
            published_checked += 1
            try:
                value = self.store.read(ref)
            except (KeyError, OSError, TypeError, ValueError):
                violations.append({"type": "new_artifact_missing_or_corrupt",
                                   "channel": "failure_diagnostics", "id": ref})
                continue
            self._scan_record_flags(
                value, new_schema=True, expected_flags=BOUNDARY_FLAGS,
                source="failure_diagnostics", ident=ref, true_counts=true_counts,
                new_missing=new_missing, legacy_missing=legacy_missing,
                violations=violations, isolation_negatives=isolation_negatives,
                isolated_counter=isolated_counter,
                legacy_missing_entries=legacy_missing_entries,
            )
        for ref in failure_events:
            published_checked += 1
            try:
                value = self.store.read(ref)
            except (KeyError, OSError, TypeError, ValueError):
                violations.append({"type": "new_artifact_missing_or_corrupt",
                                   "channel": "failure_events", "id": ref})
                continue
            self._scan_record_flags(
                value, new_schema=True, expected_flags=(),
                source="failure_events", ident=ref, true_counts=true_counts,
                new_missing=new_missing, legacy_missing=legacy_missing,
                violations=violations, isolation_negatives=isolation_negatives,
                isolated_counter=isolated_counter,
                legacy_missing_entries=legacy_missing_entries,
            )
        for ref in session_events:
            published_checked += 1
            try:
                value = self.store.read(ref)
            except (KeyError, OSError, TypeError, ValueError):
                violations.append({"type": "new_artifact_missing_or_corrupt",
                                   "channel": "session_events", "id": ref})
                continue
            self._scan_record_flags(
                value, new_schema=True, expected_flags=BOUNDARY_FLAGS,
                source="session_events", ident=ref, true_counts=true_counts,
                new_missing=new_missing, legacy_missing=legacy_missing,
                violations=violations, isolation_negatives=isolation_negatives,
                isolated_counter=isolated_counter,
                legacy_missing_entries=legacy_missing_entries,
            )
        for record_id, payload in raw_rows:
            legacy_raw_checked += 1
            try:
                value = parse(payload)
            except (TypeError, ValueError):
                violations.append({"type": "corrupt_raw_record", "channel": "raw",
                                   "id": record_id})
                continue
            version = value.get("schema_version") or value.get("schema") or value.get("version")
            new_schema = version in (
                EVIDENCE_VERSION, SESSION_VERSION, SESSION_TURN_VERSION,
                SEMANTIC_CACHE_EVENT_VERSION, FAILURE_EVENT_VERSION,
                FAILURE_PAIR_VERSION, DIAGNOSTIC_VERSION, "minari.recursive-diagnostic/1",
            )
            if new_schema and version in (EVIDENCE_VERSION, DIAGNOSTIC_VERSION,
                                           "minari.recursive-diagnostic/1"):
                expected = BOUNDARY_FLAGS
            elif new_schema and version == FAILURE_PAIR_VERSION:
                expected = ("training_eligible",)
            elif new_schema:
                expected = ()
            else:
                expected = BOUNDARY_FLAGS
            self._scan_record_flags(
                value, new_schema=new_schema, expected_flags=expected,
                source="raw", ident=record_id, true_counts=true_counts,
                new_missing=new_missing, legacy_missing=legacy_missing,
                violations=violations, isolation_negatives=isolation_negatives,
                isolated_counter=isolated_counter,
                legacy_missing_entries=legacy_missing_entries,
            )
        return {
            "schema_version": "minari.boundary-audit/1",
            "store_id": self.store.store_id,
            "ok": not violations,
            "new_envelopes_checked": new_checked,
            "published_artifacts_checked": published_checked,
            "legacy_raw_checked": legacy_raw_checked,
            "true_counts": dict(sorted(true_counts.items())),
            "new_missing_counts": dict(sorted(new_missing.items())),
            "legacy_missing_counts": dict(sorted(legacy_missing.items())),
            "legacy_missing": legacy_missing_entries,
            "isolated_records_count": isolated_counter["count"],
            "isolation_negatives": isolation_negatives,
            "violations": violations,
        }

    def audit_legacy_raw(self):
        return self.boundary_scan()

    def assert_boundary_clean(self):
        report = self.boundary_scan()
        if not report["ok"]:
            raise ValueError("boundary audit failed: " + ",".join(
                sorted({item.get("type", "violation") for item in report["violations"]})
            ))
        return report

    def revalidate_legacy_raw(self, record_id, *, binding, producer, source, lineage,
                              admission, kind="state_event", payload=None,
                              business_key=None, channel="raw"):
        """Persist a new three-false envelope referencing a legacy internal raw."""
        legacy = self.store.get(channel, record_id)
        if legacy is None:
            raise ValueError("legacy raw record not found")
        legacy_ref = self.store.artifact(legacy)
        new_source = copy.deepcopy(dict(source))
        new_source["source_refs"] = sorted(set(list(new_source["source_refs"]) + [legacy_ref]))
        if payload is None:
            payload = {
                "event": "BOUNDARY_REVALIDATION", "status": "REVALIDATED",
                "legacy_record_id": record_id, "legacy_digest": legacy_ref,
                "legacy_version": legacy.get("schema_version") or legacy.get("version")
                or legacy.get("schema") or "unversioned",
            }
        envelope = self.build_envelope(
            kind=kind, payload=payload, binding=binding, producer=producer,
            source=new_source, lineage=lineage, admission=admission,
            evidence_refs=list(dict.fromkeys(list(payload.get("evidence_refs") or [])
                                             if isinstance(payload, Mapping) else [])) + [legacy_ref],
        )
        return self.record_evidence(envelope, business_key=business_key)


_SESSION_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_repositories (
    repository_id TEXT PRIMARY KEY,
    repository_ref TEXT NOT NULL,
    authority_ref TEXT NOT NULL,
    metadata TEXT NOT NULL,
    registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS repository_snapshots (
    snapshot_ref TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    tree_digest TEXT NOT NULL,
    parents TEXT NOT NULL,
    overlay_ref TEXT,
    authority_ref TEXT NOT NULL,
    registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session_workspaces (
    workspace_binding_ref TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL,
    authority_ref TEXT NOT NULL,
    scopes TEXT NOT NULL,
    status TEXT NOT NULL,
    artifact_ref TEXT NOT NULL,
    committed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL,
    workspace_binding_ref TEXT NOT NULL,
    initial_snapshot_ref TEXT NOT NULL,
    created_event_ref TEXT NOT NULL,
    head_ref TEXT NOT NULL,
    next_turn_seq INTEGER NOT NULL,
    current_snapshot_ref TEXT NOT NULL,
    artifact_ref TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_repository ON sessions(repository_id);
CREATE TABLE IF NOT EXISTS session_turns (
    turn_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    turn_seq INTEGER NOT NULL,
    previous_turn_ref TEXT,
    expected_head_ref TEXT NOT NULL,
    accepted_event_ref TEXT NOT NULL,
    request_ref TEXT NOT NULL,
    task_binding TEXT NOT NULL,
    task_binding_digest TEXT NOT NULL,
    repository_input_snapshot_ref TEXT NOT NULL,
    inheritance_ref TEXT NOT NULL,
    artifact_ref TEXT NOT NULL,
    accepted_event_artifact_ref TEXT NOT NULL,
    committed_at TEXT NOT NULL,
    UNIQUE(session_id, turn_seq),
    UNIQUE(session_id, expected_head_ref),
    UNIQUE(session_id, request_ref)
);
CREATE INDEX IF NOT EXISTS session_turns_session
    ON session_turns(session_id, turn_seq);
CREATE TABLE IF NOT EXISTS session_events (
    event_ref TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    turn_id TEXT,
    event_kind TEXT NOT NULL,
    artifact_ref TEXT NOT NULL,
    committed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session_turn_settlements (
    turn_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    repository_output_snapshot_ref TEXT,
    contract_state_ref TEXT,
    business_snapshot_ref TEXT,
    settlement_ref TEXT NOT NULL,
    committed_at TEXT NOT NULL
);
"""

_TURN_KEYS = (
    "turn_id", "session_id", "turn_seq", "previous_turn_ref", "expected_head_ref",
    "accepted_event_ref", "request_ref", "task_binding", "task_binding_digest",
    "repository_input_snapshot_ref", "inheritance_ref", "artifact_ref",
    "accepted_event_artifact_ref", "committed_at",
)
_SESSION_ROW_KEYS = (
    "session_id", "repository_id", "workspace_binding_ref", "initial_snapshot_ref",
    "created_event_ref", "head_ref", "next_turn_seq", "current_snapshot_ref",
    "artifact_ref", "created_at",
)


class SessionRegistry:
    """Durable B.2 Session/Turn identity and binding in the same Store."""

    training_eligible = False
    production_enabled = False
    formal_export = False

    def __init__(self, store, *, issuer="runtime"):
        self.store = store
        self.issuer = issuer
        self._ensure_schema()

    def _ensure_schema(self):
        with self.store.transaction() as db:
            db.executescript(_SESSION_SCHEMA)

    def _authority_available(self, authority_ref):
        if not _p1_nonempty(authority_ref):
            raise ValueError("authority_ref required")
        with self.store.connect() as db:
            row = db.execute(
                "SELECT status FROM store_authorities WHERE authority_ref=?", (authority_ref,)
            ).fetchone()
        if row is not None and row[0] != "active":
            raise ValueError("authority is revoked or inactive")
        try:
            value = self.store.read(authority_ref)
        except (KeyError, OSError, TypeError, ValueError):
            return
        if isinstance(value, Mapping) and (
                value.get("revoked") is True
                or str(value.get("status") or "").lower() in ("revoked", "denied", "inactive")):
            raise ValueError("authority artifact is revoked or denied")

    def register_repository(self, repository_id, *, authority_ref, metadata=None):
        if not _p1_nonempty(repository_id):
            raise ValueError("repository_id required")
        self._authority_available(authority_ref)
        meta = dict(metadata or {})
        safe(meta)
        repo_value = {
            "schema_version": "minari.repository/1",
            "kind": "repository_registration",
            "repository_id": repository_id,
            "authority_ref": authority_ref,
            "metadata": meta,
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }
        repo_ref = self.store.artifact(repo_value)
        with self.store.transaction() as db:
            existing = db.execute(
                "SELECT repository_ref,authority_ref,metadata FROM session_repositories "
                "WHERE repository_id=?", (repository_id,),
            ).fetchone()
            if existing is not None:
                if existing[0] == repo_ref and existing[1] == authority_ref:
                    return {"status": "duplicate", "repository_id": repository_id,
                            "repository_ref": existing[0]}
                raise ValueError("conflicting repository registration")
            db.execute(
                "INSERT INTO session_repositories VALUES(?,?,?,?,?)",
                (repository_id, repo_ref, authority_ref,
                 canonical(meta), utc_now()),
            )
        return {"status": "saved", "repository_id": repository_id,
                "repository_ref": repo_ref, "authority_ref": authority_ref}

    def _snapshot_value(self, snapshot_ref):
        if not _p1_nonempty(snapshot_ref):
            raise ValueError("snapshot_ref required")
        try:
            snapshot = self.store.read(snapshot_ref)
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError("repository snapshot artifact missing or corrupt") from error
        errors = validate_repository_snapshot(snapshot)
        if errors:
            raise ValueError("invalid repository snapshot: " + ",".join(errors))
        return snapshot

    def _validate_snapshot_links(self, snapshot_ref, snapshot, *, repository_id, db=None):
        def query(sql, params):
            if db is not None:
                return db.execute(sql, params).fetchall()
            with self.store.connect() as conn:
                return conn.execute(sql, params).fetchall()

        rows = query(
            "SELECT snapshot_ref,repository_id,revision_id,authority_ref "
            "FROM repository_snapshots", ()
        )
        by_ref = {row[0]: row for row in rows}
        by_revision = {}
        for row in rows:
            by_revision.setdefault(row[2], set()).add(row[1])
        for parent in snapshot.get("parents") or []:
            if parent in by_ref:
                if by_ref[parent][1] != repository_id:
                    raise ValueError("snapshot parent belongs to another repository")
            else:
                repos = by_revision.get(parent)
                if repos and repository_id not in repos:
                    raise ValueError("snapshot parent revision belongs to another repository")
        overlay_ref = snapshot.get("worktree_overlay_ref")
        if overlay_ref is None:
            return
        try:
            overlay = self.store.read(overlay_ref)
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError("worktree overlay artifact missing or corrupt") from error
        if not isinstance(overlay, Mapping):
            raise ValueError("worktree overlay must be an object")
        if overlay.get("repository_id") != repository_id:
            raise ValueError("worktree overlay repository mismatch")
        base_ref = overlay.get("base_snapshot_ref")
        if not _p1_nonempty(overlay.get("overlay_digest")):
            raise ValueError("worktree overlay digest missing")
        if not _p1_nonempty(base_ref):
            raise ValueError("worktree overlay base snapshot missing")
        base_row = by_ref.get(base_ref)
        if base_row is None:
            raise ValueError("worktree overlay base snapshot is not registered")
        if base_row[1] != repository_id:
            raise ValueError("worktree overlay base belongs to another repository")
        if overlay.get("authority_ref") is not None and overlay["authority_ref"] != snapshot["authority_ref"]:
            raise ValueError("worktree overlay authority mismatch")
        parents = list(snapshot.get("parents") or [])
        if not parents or (base_ref not in parents and base_row[2] not in parents):
            raise ValueError("worktree overlay base is not linked to snapshot parents")

    def register_snapshot(self, snapshot, *, expected_repository_id=None):
        errors = validate_repository_snapshot(snapshot)
        if errors:
            raise ValueError("invalid repository snapshot: " + ",".join(errors))
        repository_id = snapshot["repository_id"]
        if expected_repository_id is not None and expected_repository_id != repository_id:
            raise ValueError("snapshot repository mismatch")
        with self.store.connect() as db:
            repo = db.execute(
                "SELECT authority_ref FROM session_repositories WHERE repository_id=?",
                (repository_id,),
            ).fetchone()
        if repo is None:
            raise ValueError("repository is not registered")
        self._authority_available(snapshot["authority_ref"])
        self._validate_snapshot_links(digest(snapshot), snapshot, repository_id=repository_id)
        snapshot_ref = self.store.artifact(snapshot)
        with self.store.transaction() as db:
            existing = db.execute(
                "SELECT repository_id,revision_id,tree_digest,parents,overlay_ref,authority_ref "
                "FROM repository_snapshots WHERE snapshot_ref=?", (snapshot_ref,),
            ).fetchone()
            if existing is not None:
                expected = (
                    repository_id, snapshot["revision_id"], snapshot["tree_digest"],
                    canonical(snapshot["parents"]), snapshot.get("worktree_overlay_ref"),
                    snapshot["authority_ref"],
                )
                if existing != expected:
                    raise ValueError("conflicting snapshot registration")
                return {"status": "duplicate", "snapshot_ref": snapshot_ref,
                        "repository_id": repository_id}
            db.execute(
                "INSERT INTO repository_snapshots VALUES(?,?,?,?,?,?,?,?)",
                (snapshot_ref, repository_id, snapshot["revision_id"],
                 snapshot["tree_digest"], canonical(snapshot["parents"]),
                 snapshot.get("worktree_overlay_ref"), snapshot["authority_ref"], utc_now()),
            )
        return {"status": "saved", "snapshot_ref": snapshot_ref,
                "repository_id": repository_id}

    def register_workspace_authorization(self, repository_id, workspace_binding_ref,
                                         authority_ref, *, scopes=("session",)):
        if not _p1_nonempty(repository_id) or not _p1_nonempty(workspace_binding_ref):
            raise ValueError("repository_id and workspace_binding_ref required")
        self._authority_available(authority_ref)
        normalized_scopes = sorted(set(scopes or ()))
        if not normalized_scopes or any(not _p1_nonempty(scope) for scope in normalized_scopes):
            raise ValueError("workspace scopes required")
        with self.store.connect() as db:
            repo = db.execute(
                "SELECT 1 FROM session_repositories WHERE repository_id=?", (repository_id,)
            ).fetchone()
        if repo is None:
            raise ValueError("repository is not registered")
        workspace_value = {
            "schema_version": "minari.workspace-authorization/1",
            "kind": "workspace_authorization",
            "repository_id": repository_id,
            "workspace_binding_ref": workspace_binding_ref,
            "authority_ref": authority_ref,
            "scopes": normalized_scopes,
            "status": "active",
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }
        artifact_ref = self.store.artifact(workspace_value)
        with self.store.transaction() as db:
            existing = db.execute(
                "SELECT repository_id,authority_ref,scopes,status FROM session_workspaces "
                "WHERE workspace_binding_ref=?", (workspace_binding_ref,),
            ).fetchone()
            if existing is not None:
                if (existing[0], existing[1], sorted(json.loads(existing[2])), existing[3]) == (
                        repository_id, authority_ref, normalized_scopes, "active"):
                    return {"status": "duplicate",
                            "workspace_binding_ref": workspace_binding_ref,
                            "artifact_ref": artifact_ref}
                raise ValueError("conflicting workspace authorization")
            db.execute(
                "INSERT INTO session_workspaces VALUES(?,?,?,?,?,?,?)",
                (workspace_binding_ref, repository_id, authority_ref,
                 json.dumps(normalized_scopes), "active", artifact_ref, utc_now()),
            )
        return {"status": "saved", "workspace_binding_ref": workspace_binding_ref,
                "artifact_ref": artifact_ref, "repository_id": repository_id}

    def revoke_workspace_authorization(self, workspace_binding_ref, *, reason="revoked"):
        with self.store.transaction() as db:
            cursor = db.execute(
                "UPDATE session_workspaces SET status='revoked' "
                "WHERE workspace_binding_ref=? AND status='active'",
                (workspace_binding_ref,),
            )
        return cursor.rowcount > 0

    @staticmethod
    def _session_row(row):
        return dict(zip(_SESSION_ROW_KEYS, row)) if row is not None else None

    @staticmethod
    def _turn_row(row):
        return dict(zip(_TURN_KEYS, row)) if row is not None else None

    def _select_session(self, db, session_id):
        row = db.execute(
            "SELECT session_id,repository_id,workspace_binding_ref,initial_snapshot_ref,"
            "created_event_ref,head_ref,next_turn_seq,current_snapshot_ref,artifact_ref,"
            "created_at FROM sessions WHERE session_id=?", (session_id,),
        ).fetchone()
        return self._session_row(row)

    def _select_turn_by_id(self, db, turn_id):
        row = db.execute(
            "SELECT turn_id,session_id,turn_seq,previous_turn_ref,expected_head_ref,"
            "accepted_event_ref,request_ref,task_binding,task_binding_digest,"
            "repository_input_snapshot_ref,inheritance_ref,artifact_ref,"
            "accepted_event_artifact_ref,committed_at FROM session_turns WHERE turn_id=?",
            (turn_id,),
        ).fetchone()
        return self._turn_row(row)

    def _select_turn_by_head(self, db, session_id, expected_head_ref):
        row = db.execute(
            "SELECT turn_id,session_id,turn_seq,previous_turn_ref,expected_head_ref,"
            "accepted_event_ref,request_ref,task_binding,task_binding_digest,"
            "repository_input_snapshot_ref,inheritance_ref,artifact_ref,"
            "accepted_event_artifact_ref,committed_at FROM session_turns "
            "WHERE session_id=? AND expected_head_ref=?",
            (session_id, expected_head_ref),
        ).fetchone()
        return self._turn_row(row)

    def _workspace(self, db, binding_ref):
        row = db.execute(
            "SELECT workspace_binding_ref,repository_id,authority_ref,scopes,status,"
            "artifact_ref,committed_at FROM session_workspaces WHERE workspace_binding_ref=?",
            (binding_ref,),
        ).fetchone()
        if row is None:
            return None
        return {
            "workspace_binding_ref": row[0], "repository_id": row[1],
            "authority_ref": row[2], "scopes": json.loads(row[3]),
            "status": row[4], "artifact_ref": row[5], "committed_at": row[6],
        }

    def _ensure_session_write_context(self, db, repository_id, workspace_binding_ref,
                                      snapshot_ref, snapshot, *, authority_ref=None):
        repo = db.execute(
            "SELECT 1 FROM session_repositories WHERE repository_id=?", (repository_id,)
        ).fetchone()
        if repo is None:
            raise ValueError("repository is not registered")
        workspace = self._workspace(db, workspace_binding_ref)
        if workspace is None or workspace["status"] != "active":
            raise ValueError("workspace authorization is missing or revoked")
        if workspace["repository_id"] != repository_id:
            raise ValueError("workspace repository mismatch")
        if "session" not in workspace["scopes"] and "all" not in workspace["scopes"]:
            raise ValueError("workspace authorization does not grant session scope")
        if authority_ref is not None and authority_ref != workspace["authority_ref"]:
            raise ValueError("workspace authority mismatch")
        self._authority_available(workspace["authority_ref"])
        if snapshot["repository_id"] != repository_id:
            raise ValueError("initial/input snapshot repository mismatch")
        if snapshot["authority_ref"] != workspace["authority_ref"]:
            raise ValueError("snapshot authority does not match workspace authorization")
        self._validate_snapshot_links(snapshot_ref, snapshot, repository_id=repository_id, db=db)
        return workspace

    def create_session(self, repository_id, workspace_binding_ref, initial_snapshot_ref, *,
                       authority_ref=None):
        if self.issuer != "runtime":
            raise ValueError("session_not_issued_by_runtime")
        if not _p1_nonempty(repository_id) or not _p1_nonempty(workspace_binding_ref):
            raise ValueError("repository_id and workspace_binding_ref required")
        snapshot = self._snapshot_value(initial_snapshot_ref)
        with self.store.connect() as db:
            self._ensure_session_write_context(
                db, repository_id, workspace_binding_ref, initial_snapshot_ref, snapshot,
                authority_ref=authority_ref,
            )
            workspace = self._workspace(db, workspace_binding_ref)
        # Runtime issues an opaque session ID; directory names or task/title
        # strings never derive Session identity.
        session_id = "session:" + secrets.token_hex(16)
        created_event = {
            "schema_version": "minari.session-event/1",
            "kind": "SESSION_CREATED",
            "event": "SESSION_CREATED",
            "session_id": session_id,
            "repository_id": repository_id,
            "workspace_binding_ref": workspace_binding_ref,
            "initial_snapshot_ref": initial_snapshot_ref,
            "authority_ref": workspace["authority_ref"],
            "occurred_at": utc_now(),
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }
        created_event_ref = self.store.artifact(created_event)
        session = {
            "schema_version": SESSION_VERSION,
            "session_id": session_id,
            "repository_id": repository_id,
            "workspace_binding_ref": workspace_binding_ref,
            "initial_snapshot_ref": initial_snapshot_ref,
            "created_event_ref": created_event_ref,
        }
        errors = validate_session(session)
        if errors:
            raise ValueError("invalid session: " + ",".join(errors))
        session_ref = self.store.artifact(session)
        with self.store.transaction() as db:
            self._ensure_session_write_context(
                db, repository_id, workspace_binding_ref, initial_snapshot_ref, snapshot,
                authority_ref=authority_ref,
            )
            if db.execute(
                    "SELECT 1 FROM repository_snapshots WHERE snapshot_ref=?",
                    (initial_snapshot_ref,)).fetchone() is None:
                db.execute(
                    "INSERT INTO repository_snapshots VALUES(?,?,?,?,?,?,?,?)",
                    (initial_snapshot_ref, repository_id, snapshot["revision_id"],
                     snapshot["tree_digest"], canonical(snapshot["parents"]),
                     snapshot.get("worktree_overlay_ref"), snapshot["authority_ref"], utc_now()),
                )
            db.execute(
                "INSERT INTO session_events VALUES(?,?,?,?,?,?)",
                (created_event_ref, session_id, None, "SESSION_CREATED",
                 created_event_ref, utc_now()),
            )
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?,?)",
                (session_id, repository_id, workspace_binding_ref, initial_snapshot_ref,
                 created_event_ref, created_event_ref, 1, initial_snapshot_ref,
                 session_ref, utc_now()),
            )
        return copy.deepcopy(session)

    @staticmethod
    def _resolve_task_binding(task_binding, request_value, store_id):
        if task_binding is None and isinstance(request_value, Mapping):
            if isinstance(request_value.get("task_binding"), Mapping):
                task_binding = request_value["task_binding"]
            elif all(request_value.get(key) is not None for key in ("source_store_id", "run_id", "task_id")):
                task_binding = {key: request_value[key]
                                for key in ("source_store_id", "run_id", "task_id")}
            elif request_value.get("run_id") is not None and request_value.get("task_id") is not None:
                task_binding = {
                    "source_store_id": store_id,
                    "run_id": request_value["run_id"],
                    "task_id": request_value["task_id"],
                }
        if not isinstance(task_binding, Mapping):
            raise ValueError("turn requires a real task_binding")
        errors = _p1_closed(task_binding, ("source_store_id", "run_id", "task_id"))
        if errors:
            raise ValueError("invalid task_binding: " + ",".join(errors))
        if not all(_p1_nonempty(task_binding[key]) for key in ("source_store_id", "run_id", "task_id")):
            raise ValueError("task_binding fields must be nonempty")
        if task_binding["source_store_id"] != store_id:
            raise ValueError("task_binding source_store_id does not match Store")
        return {key: task_binding[key] for key in ("source_store_id", "run_id", "task_id")}

    def _read_request(self, request_ref, request_value=None):
        if not _p1_nonempty(request_ref):
            raise ValueError("request_ref required")
        try:
            stored = self.store.read(request_ref)
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError("turn request original missing or corrupt") from error
        if request_value is not None:
            return request_value
        return stored

    def _previous_settlement(self, db, turn_id):
        row = db.execute(
            "SELECT repository_output_snapshot_ref,contract_state_ref,business_snapshot_ref,"
            "settlement_ref FROM session_turn_settlements WHERE turn_id=?", (turn_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "repository_output_snapshot_ref": row[0], "contract_state_ref": row[1],
            "business_snapshot_ref": row[2], "settlement_ref": row[3],
        }

    def _validate_inheritance(self, inheritance_ref, value, *, previous_turn,
                              snapshot_ref, workspace_authority, db):
        self._read_original_for_session(inheritance_ref, "inheritance")
        if not isinstance(value, Mapping):
            raise ValueError("inheritance artifact must be an object")
        required = (
            "previous_contract_state_ref", "repository_snapshot_ref", "retained_refs",
            "expired_refs", "changed_refs", "dependency_diff_ref", "authority_ref",
            "validation_refs", "reason_codes",
        )
        missing = [key for key in required if key not in value]
        if missing:
            raise ValueError("inheritance missing fields: " + ",".join(missing))
        previous_ref = value.get("previous_turn_ref")
        if previous_turn is None:
            if previous_ref not in (None, ""):
                raise ValueError("first turn inheritance must not name a predecessor")
        else:
            if previous_ref != previous_turn["turn_id"]:
                raise ValueError("inheritance predecessor does not match previous turn")
        if value["repository_snapshot_ref"] != snapshot_ref:
            raise ValueError("inheritance snapshot does not match current input snapshot")
        if value["authority_ref"] != workspace_authority:
            raise ValueError("inheritance authority does not match workspace authorization")
        if not _p1_nonempty(value["previous_contract_state_ref"]):
            raise ValueError("inheritance previous_contract_state_ref required")
        self._read_original_for_session(value["previous_contract_state_ref"],
                                        "inheritance contract state")
        if previous_turn is not None:
            if db is None:
                with self.store.connect() as conn:
                    settlement = self._previous_settlement(conn, previous_turn["turn_id"])
            else:
                settlement = self._previous_settlement(db, previous_turn["turn_id"])
            contract_state = settlement.get("contract_state_ref") if settlement else None
            if contract_state is not None and value["previous_contract_state_ref"] != contract_state:
                raise ValueError("inheritance contract state does not match previous settlement")
        ref_sets = {}
        for key in ("retained_refs", "expired_refs", "changed_refs"):
            refs = value[key]
            if not _p1_string_list(refs, sorted_unique=True):
                raise ValueError(f"invalid inheritance {key}")
            for ref in refs:
                self._read_original_for_session(ref, f"inheritance {key}")
            ref_sets[key] = set(refs)
        names = list(ref_sets)
        for left_idx, left in enumerate(names):
            for right in names[left_idx + 1:]:
                if ref_sets[left] & ref_sets[right]:
                    raise ValueError("inheritance retained/expired/changed overlap")
        self._read_original_for_session(value["dependency_diff_ref"], "dependency diff")
        if not _p1_string_list(value["validation_refs"], sorted_unique=True):
            raise ValueError("invalid inheritance validation_refs")
        for ref in value["validation_refs"]:
            self._read_original_for_session(ref, "inheritance validation")
        if not _p1_string_list(value["reason_codes"], sorted_unique=True):
            raise ValueError("invalid inheritance reason_codes")
        return value

    def _read_original_for_session(self, ref, label):
        if not _p1_nonempty(ref):
            raise ValueError(f"{label} reference required")
        try:
            return self.store.read(ref)
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError(f"{label} original missing or corrupt") from error

    def _resolve_inheritance(self, inheritance_ref, request_value, *, previous_turn,
                             snapshot_ref, workspace_authority, request_ref, db):
        value = None
        if inheritance_ref is None and isinstance(request_value, Mapping):
            inheritance_ref = request_value.get("inheritance_ref")
            if inheritance_ref is None and isinstance(request_value.get("inheritance"), Mapping):
                value = self.store.artifact(request_value["inheritance"])
                inheritance_ref = value
        if inheritance_ref is not None:
            value = self._read_original_for_session(inheritance_ref, "inheritance")
        elif previous_turn is None:
            baseline = {
                "schema_version": "minari.contract-inheritance/1",
                "kind": "contract_inheritance",
                "previous_turn_ref": None,
                "previous_contract_state_ref": request_ref,
                "repository_snapshot_ref": snapshot_ref,
                "retained_refs": [],
                "expired_refs": [],
                "changed_refs": [],
                "dependency_diff_ref": request_ref,
                "authority_ref": workspace_authority,
                "validation_refs": [],
                "reason_codes": ["initial_turn_baseline"],
                "training_eligible": False,
                "production_enabled": False,
                "formal_export": False,
            }
            inheritance_ref = self.store.artifact(baseline)
            value = baseline
        else:
            raise ValueError("inheritance_ref_required_for_subsequent_turn")
        self._validate_inheritance(
            inheritance_ref, value, previous_turn=previous_turn, snapshot_ref=snapshot_ref,
            workspace_authority=workspace_authority, db=db,
        )
        return inheritance_ref

    def _same_turn_payload(self, existing, *, request_ref, snapshot_ref, task_binding,
                           inheritance_ref):
        if existing["request_ref"] != request_ref:
            return False
        if existing["repository_input_snapshot_ref"] != snapshot_ref:
            return False
        if task_binding is not None:
            normalized = self._resolve_task_binding(task_binding, None, self.store.store_id)
            if json.loads(existing["task_binding"]) != normalized:
                return False
        if inheritance_ref is not None and existing["inheritance_ref"] != inheritance_ref:
            return False
        return True

    def advance_session(self, session_id, expected_head_ref, request_ref,
                        repository_snapshot_ref, *, task_binding=None, inheritance_ref=None,
                        request_value=None):
        for name, value in (("session_id", session_id), ("expected_head_ref", expected_head_ref),
                            ("request_ref", request_ref),
                            ("repository_snapshot_ref", repository_snapshot_ref)):
            if not _p1_nonempty(value):
                raise ValueError(f"{name} required")
        with self.store.connect() as db:
            session = self._select_session(db, session_id)
            if session is None:
                raise ValueError("session_not_found")
            existing = self._select_turn_by_head(db, session_id, expected_head_ref)
            if existing is not None:
                if not self._same_turn_payload(
                        existing, request_ref=request_ref,
                        snapshot_ref=repository_snapshot_ref,
                        task_binding=task_binding, inheritance_ref=inheritance_ref):
                    raise ValueError("IDEMPOTENCY_CONFLICT: turn head already accepted a different payload")
                return self.read_turn(existing["turn_id"])
            if session["head_ref"] != expected_head_ref:
                raise ValueError("stale_session_head")
            turn_seq = session["next_turn_seq"]
            previous_turn = None
            if turn_seq > 1:
                row = db.execute(
                    "SELECT turn_id,session_id,turn_seq,previous_turn_ref,expected_head_ref,"
                    "accepted_event_ref,request_ref,task_binding,task_binding_digest,"
                    "repository_input_snapshot_ref,inheritance_ref,artifact_ref,"
                    "accepted_event_artifact_ref,committed_at FROM session_turns "
                    "WHERE session_id=? AND turn_seq=?", (session_id, turn_seq - 1),
                ).fetchone()
                previous_turn = self._turn_row(row)
                if previous_turn is None:
                    raise ValueError("session_history_predecessor_missing")
                if previous_turn["accepted_event_ref"] != expected_head_ref:
                    raise ValueError("session_head_not_previous_acceptance")
            elif expected_head_ref != session["created_event_ref"]:
                raise ValueError("first_turn_expected_head_mismatch")
            workspace = self._workspace(db, session["workspace_binding_ref"])
            if workspace is None or workspace["status"] != "active":
                raise ValueError("session workspace authorization is missing or revoked")
        request_value = self._read_request(request_ref, request_value)
        resolved_binding = self._resolve_task_binding(
            task_binding, request_value, self.store.store_id
        )
        snapshot = self._snapshot_value(repository_snapshot_ref)
        if snapshot["repository_id"] != session["repository_id"]:
            raise ValueError("turn repository snapshot belongs to another repository")
        if snapshot["authority_ref"] != workspace["authority_ref"]:
            raise ValueError("turn snapshot authority mismatch")
        self._validate_snapshot_links(
            repository_snapshot_ref, snapshot, repository_id=session["repository_id"]
        )
        with self.store.connect() as db:
            inheritance_ref = self._resolve_inheritance(
                inheritance_ref, request_value, previous_turn=previous_turn,
                snapshot_ref=repository_snapshot_ref,
                workspace_authority=workspace["authority_ref"], request_ref=request_ref,
                db=db,
            )
        turn_id = "turn:" + digest({
            "session_id": session_id, "turn_seq": turn_seq,
            "expected_head_ref": expected_head_ref, "request_ref": request_ref,
            "repository_input_snapshot_ref": repository_snapshot_ref,
            "task_binding": resolved_binding, "inheritance_ref": inheritance_ref,
        })
        accepted_event = {
            "schema_version": "minari.session-event/1",
            "kind": "SESSION_TURN_ACCEPTED",
            "event": "SESSION_TURN_ACCEPTED",
            "session_id": session_id,
            "turn_id": turn_id,
            "turn_seq": turn_seq,
            "previous_turn_ref": previous_turn["turn_id"] if previous_turn else None,
            "expected_head_ref": expected_head_ref,
            "request_ref": request_ref,
            "task_binding": resolved_binding,
            "repository_input_snapshot_ref": repository_snapshot_ref,
            "inheritance_ref": inheritance_ref,
            "occurred_at": utc_now(),
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }
        accepted_event_ref = self.store.artifact(accepted_event)
        turn = {
            "schema_version": SESSION_TURN_VERSION,
            "session_id": session_id,
            "turn_id": turn_id,
            "turn_seq": turn_seq,
            "expected_head_ref": expected_head_ref,
            "request_ref": request_ref,
            "task_binding": resolved_binding,
            "repository_input_snapshot_ref": repository_snapshot_ref,
            "inheritance_ref": inheritance_ref,
            "accepted_event_ref": accepted_event_ref,
        }
        if previous_turn is not None:
            turn["previous_turn_ref"] = previous_turn["turn_id"]
        errors = validate_session_turn(turn)
        if errors:
            raise ValueError("invalid session turn: " + ",".join(errors))
        turn_ref = self.store.artifact(turn)
        binding_text = canonical(resolved_binding)
        with self.store.transaction() as db:
            current = self._select_session(db, session_id)
            if current is None:
                raise ValueError("session_not_found")
            duplicate = self._select_turn_by_head(db, session_id, expected_head_ref)
            if duplicate is not None:
                if not self._same_turn_payload(
                        duplicate, request_ref=request_ref,
                        snapshot_ref=repository_snapshot_ref,
                        task_binding=resolved_binding, inheritance_ref=inheritance_ref):
                    raise ValueError("IDEMPOTENCY_CONFLICT: competing turn commit for this head")
                return self.read_turn(duplicate["turn_id"])
            if (current["head_ref"] != expected_head_ref
                    or current["next_turn_seq"] != turn_seq):
                raise ValueError("stale_session_head")
            workspace = self._workspace(db, current["workspace_binding_ref"])
            if workspace is None or workspace["status"] != "active":
                raise ValueError("session workspace authorization is missing or revoked")
            if workspace["authority_ref"] != snapshot["authority_ref"]:
                raise ValueError("turn snapshot authority mismatch")
            if db.execute(
                    "SELECT 1 FROM session_turns WHERE session_id=? AND request_ref=?",
                    (session_id, request_ref)).fetchone() is not None:
                raise ValueError("duplicate requirement for session")
            if db.execute(
                    "SELECT 1 FROM repository_snapshots WHERE snapshot_ref=?",
                    (repository_snapshot_ref,)).fetchone() is None:
                self._validate_snapshot_links(
                    repository_snapshot_ref, snapshot,
                    repository_id=current["repository_id"], db=db,
                )
                db.execute(
                    "INSERT INTO repository_snapshots VALUES(?,?,?,?,?,?,?,?)",
                    (repository_snapshot_ref, current["repository_id"],
                     snapshot["revision_id"], snapshot["tree_digest"],
                     canonical(snapshot["parents"]), snapshot.get("worktree_overlay_ref"),
                     snapshot["authority_ref"], utc_now()),
                )
            db.execute(
                "INSERT INTO session_events VALUES(?,?,?,?,?,?)",
                (accepted_event_ref, session_id, turn_id, "SESSION_TURN_ACCEPTED",
                 accepted_event_ref, utc_now()),
            )
            db.execute(
                "INSERT INTO session_turns VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (turn_id, session_id, turn_seq,
                 previous_turn["turn_id"] if previous_turn else None,
                 expected_head_ref, accepted_event_ref, request_ref, binding_text,
                 digest(resolved_binding), repository_snapshot_ref, inheritance_ref,
                 turn_ref, accepted_event_ref, utc_now()),
            )
            cursor = db.execute(
                "UPDATE sessions SET head_ref=?,next_turn_seq=?,current_snapshot_ref=? "
                "WHERE session_id=? AND head_ref=? AND next_turn_seq=?",
                (accepted_event_ref, turn_seq + 1, repository_snapshot_ref,
                 session_id, expected_head_ref, turn_seq),
            )
            if cursor.rowcount != 1:
                raise ValueError("stale_session_head")
        return copy.deepcopy(turn)

    def read_session(self, session_id):
        with self.store.connect() as db:
            row = self._select_session(db, session_id)
            if row is None:
                raise ValueError("session_not_found")
            repo = db.execute(
                "SELECT repository_ref,authority_ref FROM session_repositories "
                "WHERE repository_id=?", (row["repository_id"],),
            ).fetchone()
            workspace = self._workspace(db, row["workspace_binding_ref"])
        if repo is None:
            raise ValueError("session repository registration missing")
        if workspace is None or workspace["repository_id"] != row["repository_id"]:
            raise ValueError("session workspace binding mismatch")
        try:
            session = self.store.read(row["artifact_ref"])
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError("session artifact missing or corrupt") from error
        errors = validate_session(session)
        if errors:
            raise ValueError("stored session invalid: " + ",".join(errors))
        for key in ("session_id", "repository_id", "workspace_binding_ref",
                    "initial_snapshot_ref", "created_event_ref"):
            if session[key] != row[key]:
                raise ValueError("session index differs from artifact")
        created = self._read_original_for_session(row["created_event_ref"], "session created event")
        if not isinstance(created, Mapping) or created.get("event") != "SESSION_CREATED":
            raise ValueError("session created event invalid")
        if (created.get("session_id") != session_id
                or created.get("repository_id") != session["repository_id"]
                or created.get("workspace_binding_ref") != session["workspace_binding_ref"]
                or created.get("initial_snapshot_ref") != session["initial_snapshot_ref"]):
            raise ValueError("session created event binding mismatch")
        snapshot = self._snapshot_value(session["initial_snapshot_ref"])
        if snapshot["repository_id"] != session["repository_id"]:
            raise ValueError("initial snapshot repository mismatch")
        return copy.deepcopy(session)

    def read_turn(self, turn_id, *, session_id=None):
        with self.store.connect() as db:
            row = self._select_turn_by_id(db, turn_id)
            if row is None:
                raise ValueError("session_turn_not_found")
            if session_id is not None and row["session_id"] != session_id:
                raise ValueError("session_turn_session_mismatch")
            session = self._select_session(db, row["session_id"])
            if session is None:
                raise ValueError("session_not_found")
            previous = None
            if row["turn_seq"] > 1:
                prev_row = db.execute(
                    "SELECT turn_id,session_id,turn_seq,previous_turn_ref,expected_head_ref,"
                    "accepted_event_ref,request_ref,task_binding,task_binding_digest,"
                    "repository_input_snapshot_ref,inheritance_ref,artifact_ref,"
                    "accepted_event_artifact_ref,committed_at FROM session_turns "
                    "WHERE session_id=? AND turn_seq=?",
                    (row["session_id"], row["turn_seq"] - 1),
                ).fetchone()
                previous = self._turn_row(prev_row)
            next_row = db.execute(
                "SELECT turn_id,previous_turn_ref,expected_head_ref FROM session_turns "
                "WHERE session_id=? AND turn_seq=?", (row["session_id"], row["turn_seq"] + 1),
            ).fetchone()
            settlement = self._previous_settlement(db, turn_id)
        try:
            turn = self.store.read(row["artifact_ref"])
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError("session turn artifact missing or corrupt") from error
        errors = validate_session_turn(turn)
        if errors:
            raise ValueError("stored session turn invalid: " + ",".join(errors))
        for key in ("turn_id", "session_id", "turn_seq", "expected_head_ref",
                    "accepted_event_ref", "request_ref",
                    "repository_input_snapshot_ref", "inheritance_ref"):
            if turn[key] != row[key]:
                raise ValueError("session turn index differs from artifact")
        if json.loads(row["task_binding"]) != turn["task_binding"]:
            raise ValueError("session turn task binding index mismatch")
        if digest(turn["task_binding"]) != row["task_binding_digest"]:
            raise ValueError("session turn task binding digest mismatch")
        if row["turn_seq"] == 1:
            if row["previous_turn_ref"] is not None:
                raise ValueError("first turn predecessor forbidden")
            if row["expected_head_ref"] != session["created_event_ref"]:
                raise ValueError("first turn expected head is not session creation")
        else:
            if previous is None:
                raise ValueError("session turn predecessor missing")
            if row["previous_turn_ref"] != previous["turn_id"]:
                raise ValueError("session turn predecessor mismatch")
            if row["expected_head_ref"] != previous["accepted_event_ref"]:
                raise ValueError("session turn expected head does not link predecessor")
        if next_row is not None:
            if next_row[1] != row["turn_id"] or next_row[2] != row["accepted_event_ref"]:
                raise ValueError("session turn history order changed")
        accepted = self._read_original_for_session(
            row["accepted_event_artifact_ref"], "turn accepted event")
        if not isinstance(accepted, Mapping) or accepted.get("event") != "SESSION_TURN_ACCEPTED":
            raise ValueError("turn accepted event invalid")
        if (accepted.get("session_id") != row["session_id"]
                or accepted.get("turn_id") != row["turn_id"]
                or accepted.get("turn_seq") != row["turn_seq"]
                or accepted.get("request_ref") != row["request_ref"]
                or accepted.get("task_binding") != turn["task_binding"]
                or accepted.get("repository_input_snapshot_ref") != row["repository_input_snapshot_ref"]):
            raise ValueError("turn accepted event binding mismatch")
        snapshot = self._snapshot_value(row["repository_input_snapshot_ref"])
        if snapshot["repository_id"] != session["repository_id"]:
            raise ValueError("turn snapshot repository mismatch")
        self._read_original_for_session(row["request_ref"], "turn request")
        inheritance = self._read_original_for_session(row["inheritance_ref"], "inheritance")
        workspace = None
        with self.store.connect() as db:
            workspace = self._workspace(db, session["workspace_binding_ref"])
        if workspace is None:
            raise ValueError("session workspace binding missing")
        self._validate_inheritance(
            row["inheritance_ref"], inheritance,
            previous_turn=previous, snapshot_ref=row["repository_input_snapshot_ref"],
            workspace_authority=workspace["authority_ref"], db=None,
        )
        if settlement is not None:
            for key in ("repository_output_snapshot_ref", "contract_state_ref",
                        "business_snapshot_ref", "settlement_ref"):
                if settlement.get(key) is not None:
                    self._read_original_for_session(settlement[key], f"turn settlement {key}")
        return copy.deepcopy(turn)

    def session_state(self, session_id):
        session = self.read_session(session_id)
        with self.store.connect() as db:
            row = self._select_session(db, session_id)
            turns = db.execute(
                "SELECT turn_id FROM session_turns WHERE session_id=? ORDER BY turn_seq",
                (session_id,),
            ).fetchall()
            settlements = {
                item[0]: self._previous_settlement(db, item[0])
                for item in turns
            }
        turn_objects = [self.read_turn(item[0]) for item in turns]
        return {
            "session": session,
            "session_ref": row["artifact_ref"],
            "head_ref": row["head_ref"],
            "current_snapshot_ref": row["current_snapshot_ref"],
            "next_turn_seq": row["next_turn_seq"],
            "turns": turn_objects,
            "turn_refs": [self.turn_ref(turn["turn_id"]) for turn in turn_objects],
            "settlements": settlements,
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }

    def replay_session(self, session_id):
        return self.session_state(session_id)

    def head_ref(self, session_id):
        with self.store.connect() as db:
            row = self._select_session(db, session_id)
        if row is None:
            raise ValueError("session_not_found")
        return row["head_ref"]

    def turn_ref(self, turn_id):
        with self.store.connect() as db:
            row = self._select_turn_by_id(db, turn_id)
        if row is None:
            raise ValueError("session_turn_not_found")
        return row["artifact_ref"]

    def receipt_for_turn(self, turn_id):
        with self.store.connect() as db:
            row = self._select_turn_by_id(db, turn_id)
        if row is None:
            raise ValueError("session_turn_not_found")
        return {
            "schema_version": "minari.session-turn-receipt/1",
            "status": "committed",
            "turn_id": row["turn_id"],
            "turn_ref": row["artifact_ref"],
            "accepted_event_ref": row["accepted_event_ref"],
            "receipt_ref": "turnreceipt:" + digest({
                "turn_id": row["turn_id"], "turn_ref": row["artifact_ref"],
                "accepted_event_ref": row["accepted_event_ref"],
            }),
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }

    def settle_turn(self, turn_id, *, repository_output_snapshot_ref=None,
                    contract_state_ref=None, business_snapshot_ref=None, settlement_ref):
        if not _p1_nonempty(settlement_ref):
            raise ValueError("settlement_ref required")
        with self.store.connect() as db:
            row = self._select_turn_by_id(db, turn_id)
        if row is None:
            raise ValueError("session_turn_not_found")
        for label, ref in (("output snapshot", repository_output_snapshot_ref),
                           ("contract state", contract_state_ref),
                           ("business snapshot", business_snapshot_ref),
                           ("settlement", settlement_ref)):
            if ref is not None:
                self._read_original_for_session(ref, f"turn {label}")
        with self.store.transaction() as db:
            existing = self._previous_settlement(db, turn_id)
            values = {
                "repository_output_snapshot_ref": repository_output_snapshot_ref,
                "contract_state_ref": contract_state_ref,
                "business_snapshot_ref": business_snapshot_ref,
                "settlement_ref": settlement_ref,
            }
            if existing is not None:
                if existing == values:
                    return {"status": "duplicate", "turn_id": turn_id,
                            "settlement_ref": settlement_ref}
                raise ValueError("conflicting turn settlement")
            db.execute(
                "INSERT INTO session_turn_settlements VALUES(?,?,?,?,?,?,?)",
                (turn_id, row["session_id"], repository_output_snapshot_ref,
                 contract_state_ref, business_snapshot_ref, settlement_ref, utc_now()),
            )
        return {"status": "saved", "turn_id": turn_id, "settlement_ref": settlement_ref}


def advance_session(session_id, expected_head_ref, request_ref, repository_snapshot_ref,
                    *, store=None, registry=None, **kwargs):
    """Frozen B.2 ``advance_session(...)`` entry point.

    The first four positional arguments match the frozen interface.  Callers
    supply either the existing Store or a SessionRegistry; P2-04 uses this to
    bind real cross-turn requirements while same-head replay returns the
    original turn and competing commits preserve the old head.
    """
    if registry is None:
        if store is None:
            raise ValueError("advance_session requires store= or registry=")
        registry = SessionRegistry(store)
    if not isinstance(registry, SessionRegistry):
        raise ValueError("registry must be a SessionRegistry")
    return registry.advance_session(
        session_id, expected_head_ref, request_ref, repository_snapshot_ref, **kwargs
    )


def session_absence(reason, *, historical_ref=None):
    """Explicit absence descriptor for records without Session evidence."""
    if not _p1_nonempty(reason):
        raise ValueError("session absence reason required")
    return {
        "status": "ABSENT",
        "session_absence_reason": reason,
        "historical_ref": historical_ref,
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
    }
