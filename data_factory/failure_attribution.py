"""Trusted failure attribution, durable failure audit and diagnostics.

Attribution is derived from durable Runtime artifacts, never from model prose
or advisory AI Review.  Unknown or speculative sources stay in an independent
diagnostic record and are never defaulted to L1.  The same SQLite Store also
holds append-only ``minari.failure-event/1`` and ``minari.failure-pair/1``
indexes plus four independent execution denominators (task, work item,
invocation and round).  No BIR/BCS/Primitive/Validator semantic is changed.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any, Mapping

from .common.schema import canonical, digest
from .common.storage import SECRET, safe, utc_now

VERSION = "minari.failure-attribution/1"
FAILURE_EVENT_VERSION = "minari.failure-event/1"
FAILURE_PAIR_VERSION = "minari.failure-pair/1"
DIAGNOSTIC_VERSION = "minari.diagnostic/1"
RECEIPT_VERSION = "minari.failure-receipt/1"

ROLES = ("L3", "L2", "L1", "L0", "Runtime")
TRUSTED_SOURCES = {
    "l3_output_contract", "local_check", "global_verification",
    "composition_conflict", "composition_original_obligation",
    "runtime_infrastructure", "l1_validation", "l0_recovery",
    "l3_implementation",
}
FAILURE_TARGETS = {"behavior": "L2", "requirement": "L1", "context": "L0"}

FAILURE_STATUSES = (
    "STARTED", "RETURNED", "UNSETTLED", "PASS", "FAIL", "UNKNOWN",
    "NOT_RUN", "STOPPED", "INTERRUPTED",
)
TERMINAL_STATUSES = frozenset({"PASS", "FAIL", "UNKNOWN", "NOT_RUN", "STOPPED", "INTERRUPTED"})
DENOMINATORS = ("task", "work_item", "invocation", "round")
EXECUTION_STATUSES = ("PASS", "FAIL", "UNKNOWN", "NOT_RUN")
PAIR_SCOPE = "isolated_audit"

_PROTOCOL_MARKERS = (
    "PROTOCOL", "SCHEMA", "FORMAT", "ADAPTATION", "INVALID_STRUCTURED",
    "ROLE_RESPONSE_SCHEMA", "JSON",
)
_INFRA_MARKERS = (
    "INFRASTRUCTURE", "ENVIRONMENT", "TIMEOUT", "CONFIGURATION", "PERMISSION",
    "RATE_LIMIT", "BUDGET", "NETWORK", "TRANSPORT", "HTTP",
)
_ADVISORY_MARKERS = ("AI_REVIEW", "ADVISORY", "SPECULATION", "GUESS")
_PRIVATE_KEYS = frozenset({
    "oracle", "oracle_ref", "hidden_tests", "hidden_oracle", "reference_answer",
    "reference_implementation", "expected_results", "expected_answer", "answer_key",
    "oracle_cases", "mutation_plan", "mutation_plan_ref", "holdout", "holdout_ref",
    "api_key", "password", "authorization", "access_token", "private_key",
})
_REDACT_KEYS = frozenset({
    "api_key", "password", "authorization", "access_token", "refresh_token",
    "private_key", "secret", "credential", "token",
})


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _nonneg_int(value: Any) -> bool:
    return type(value) is int and value >= 0


def _pos_int(value: Any) -> bool:
    return type(value) is int and value > 0


def _string_list(value: Any, *, nonempty: bool = False, sorted_unique: bool = False) -> bool:
    if not isinstance(value, list) or not all(_nonempty(item) for item in value):
        return False
    if nonempty and not value:
        return False
    if sorted_unique and value != sorted(set(value)):
        return False
    return True


def _closed(value: Any, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> list[str]:
    errors: list[str] = []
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


def _branch(errors: list[str], code: str) -> None:
    if code not in errors:
        errors.append(code)


def _redact_text(text: Any) -> str:
    value = str(text)
    value = SECRET.sub("[REDACTED]", value)
    value = re.sub(r"(?i)(bearer\s+)\S+", r"\1[REDACTED]", value)
    return value[:4096]


def _mask_value(value: Any) -> Any:
    """Redact secrets and private evaluator material before diagnostic storage."""
    if isinstance(value, Mapping):
        result = {}
        for key, child in value.items():
            lowered = str(key).lower()
            if lowered in _PRIVATE_KEYS or lowered in _REDACT_KEYS or any(
                    part in lowered for part in ("secret", "password", "token", "authorization")):
                # Persisted diagnostics omit sensitive keys entirely so the
                # Store sensitive-field quarantine never sees the original value.
                continue
            result[str(key)] = _mask_value(child)
        return result
    if isinstance(value, list):
        return [_mask_value(item) for item in value]
    if isinstance(value, tuple):
        return [_mask_value(item) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _redact_text(value)


def _safe_failure(value):
    if value is None:
        return None
    if isinstance(value, Mapping):
        allowed = ("stage", "category", "error_type", "reason", "details", "repairable")
        candidate = {key: copy.deepcopy(value[key]) for key in allowed if key in value}
    else:
        candidate = {"error_type": type(value).__name__, "reason": str(value)}
    return _mask_value(candidate)


def validate_failure_event(event: Mapping[str, Any],
                           context: Mapping[str, Any] | None = None) -> list[str]:
    """Validate the closed ``minari.failure-event/1`` object."""
    errors = _closed(event, (
        "schema_version", "subject_ref", "event_seq", "stage", "status", "category",
        "reason_code",
    ), ("predecessor_ref", "execution_ref", "diagnostic_ref", "attribution_ref"))
    if errors:
        return sorted(set(errors))
    if event.get("schema_version") != FAILURE_EVENT_VERSION:
        _branch(errors, "unsupported_failure_event_version")
    for key in ("subject_ref", "stage", "category", "reason_code"):
        if not _nonempty(event.get(key)):
            _branch(errors, f"invalid_failure_field:{key}")
    if not _pos_int(event.get("event_seq")):
        _branch(errors, "invalid_event_seq")
    if event.get("status") not in FAILURE_STATUSES:
        _branch(errors, "invalid_failure_status")
    pred = event.get("predecessor_ref")
    if pred is not None and not _nonempty(pred):
        _branch(errors, "invalid_predecessor_ref")
    if pred is not None and context is not None:
        prior = context.get("events") if "events" in context else context
        if isinstance(prior, Mapping):
            previous = prior.get(pred)
            if not isinstance(previous, Mapping):
                _branch(errors, "unknown_predecessor_ref")
            elif previous.get("subject_ref") != event.get("subject_ref"):
                _branch(errors, "predecessor_subject_mismatch")
            elif not (_pos_int(previous.get("event_seq"))
                      and previous["event_seq"] < event.get("event_seq")):
                _branch(errors, "predecessor_not_earlier")
    return sorted(set(errors))


def validate_failure_pair(pair: Mapping[str, Any],
                          context: Mapping[str, Any] | None = None) -> list[str]:
    """Validate the closed ``minari.failure-pair/1`` object and opt-in context flags."""
    errors = _closed(pair, (
        "schema_version", "pass_ref", "fail_ref", "task_id", "node_or_duty_ref",
        "component_id", "comparison_basis_ref", "temporal_relation", "review_ref",
        "training_eligible",
    ))
    if errors:
        return sorted(set(errors))
    if pair.get("schema_version") != FAILURE_PAIR_VERSION:
        _branch(errors, "unsupported_failure_pair_version")
    for key in ("pass_ref", "fail_ref", "task_id", "node_or_duty_ref", "component_id",
                "comparison_basis_ref", "temporal_relation", "review_ref"):
        if not _nonempty(pair.get(key)):
            _branch(errors, f"invalid_pair_field:{key}")
    if pair.get("pass_ref") == pair.get("fail_ref"):
        _branch(errors, "pair_refs_must_differ")
    if pair.get("training_eligible") is not False:
        _branch(errors, "pair_training_eligible_must_be_false")
    context = context or {}
    events = context.get("events")
    if isinstance(events, Mapping):
        passed = events.get(pair.get("pass_ref"))
        failed = events.get(pair.get("fail_ref"))
        if not isinstance(passed, Mapping) or passed.get("status") != "PASS":
            _branch(errors, "pair_pass_ref_not_pass")
        if not isinstance(failed, Mapping) or failed.get("status") != "FAIL":
            _branch(errors, "pair_fail_ref_not_fail")
    for flag in ("same_task", "same_family", "same_visibility", "same_checker",
                 "same_budget_permissions"):
        if context.get(flag) is False:
            _branch(errors, f"pair_comparison_mismatch:{flag}")
    return sorted(set(errors))


def build_failure_event(*, subject_ref, event_seq, stage, status, category, reason_code,
                        predecessor_ref=None, execution_ref=None, diagnostic_ref=None,
                        attribution_ref=None):
    event = {
        "schema_version": FAILURE_EVENT_VERSION,
        "subject_ref": subject_ref,
        "event_seq": event_seq,
        "stage": stage,
        "status": status,
        "category": category,
        "reason_code": reason_code,
    }
    for key, value in (("predecessor_ref", predecessor_ref),
                       ("execution_ref", execution_ref),
                       ("diagnostic_ref", diagnostic_ref),
                       ("attribution_ref", attribution_ref)):
        if value is not None:
            event[key] = value
    return event


def build_failure_pair(*, pass_ref, fail_ref, task_id, node_or_duty_ref, component_id,
                       comparison_basis_ref, temporal_relation, review_ref):
    return {
        "schema_version": FAILURE_PAIR_VERSION,
        "pass_ref": pass_ref,
        "fail_ref": fail_ref,
        "task_id": task_id,
        "node_or_duty_ref": node_or_duty_ref,
        "component_id": component_id,
        "comparison_basis_ref": comparison_basis_ref,
        "temporal_relation": temporal_relation,
        "review_ref": review_ref,
        "training_eligible": False,
    }


def _uppercase(*values) -> str:
    return " ".join(str(value or "") for value in values).upper()


def attribute_failure(read, *, graph, source_kind, failure_class=None,
                      responsible_node_id=None, evidence_refs=(), advisory_only=False):
    """Return a deterministic attribution record.

    Unreadable or non-trusted evidence, unknown source classes and AI Review
    speculation are recorded as DIAGNOSTIC with ``role=None``; callers must not
    dispatch them to L1 by default.  Protocol/schema and infrastructure failures
    are Runtime-owned or diagnostic, never L1/L2 business responsibility.  A
    true root counterproof remains in root scope and is not converted into L1
    business supervision.
    """
    evidence_refs = list(dict.fromkeys(evidence_refs or ()))
    trust_reasons = []
    read_values = []
    if advisory_only or source_kind == "ai_review":
        trust_reasons.append("ai_review_advisory_not_verification")
    if source_kind not in TRUSTED_SOURCES:
        trust_reasons.append("untrusted_or_unknown_attribution_source")
    if not evidence_refs:
        trust_reasons.append("missing_attribution_evidence")
    for ref in evidence_refs:
        if not isinstance(ref, str) or not ref:
            trust_reasons.append("invalid_attribution_evidence_ref")
            continue
        try:
            value = read(ref)
            read_values.append(value)
        except (KeyError, OSError, TypeError, ValueError):
            # Structured locator refs used by deterministic composition are
            # allowed only when the source class itself is trusted.
            if source_kind not in ("composition_original_obligation", "composition_conflict"):
                trust_reasons.append("unreadable_attribution_evidence")
            continue
        if isinstance(value, Mapping):
            kind = str(value.get("kind") or value.get("schema_version") or "").lower()
            if (value.get("advisory_only") is True
                    or any(marker.lower() in kind for marker in _ADVISORY_MARKERS)):
                trust_reasons.append("advisory_evidence_not_verification")
                break
    nodes = {node.node_id for node in graph.nodes}
    if responsible_node_id is not None and responsible_node_id not in nodes:
        trust_reasons.append("responsible_node_not_in_graph")

    marker = _uppercase(failure_class, source_kind)
    protocol_or_infra = any(token in marker for token in _PROTOCOL_MARKERS + _INFRA_MARKERS)
    advisory = advisory_only or source_kind == "ai_review" or any(
        token in marker for token in _ADVISORY_MARKERS
    )
    root_id = getattr(graph, "root_id", None)
    if callable(root_id):
        root_id = root_id()
    root_counterproof = (
        source_kind in ("global_verification", "composition_original_obligation")
        and responsible_node_id is not None and responsible_node_id == root_id
    )

    if trust_reasons:
        role = None
        status = "DIAGNOSTIC"
        source = "independent_attribution_diagnostic"
    elif advisory:
        role = None
        status = "DIAGNOSTIC"
        source = "independent_attribution_diagnostic"
        trust_reasons.append("advisory_not_business_attribution")
    elif root_counterproof:
        role = None
        status = "DIAGNOSTIC"
        source = "root_counterproof_only"
        trust_reasons.append("root_counterproof_stays_root_scope")
    elif protocol_or_infra:
        role = "Runtime"
        status = "ATTRIBUTED" if source_kind == "runtime_infrastructure" else "DIAGNOSTIC"
        source = "runtime_infrastructure" if status == "ATTRIBUTED" else "runtime_protocol_diagnostic"
        trust_reasons.append("protocol_or_infrastructure_not_business_role")
    else:
        if source_kind == "l3_output_contract" or source_kind == "l3_implementation":
            role = "L3"
        elif source_kind == "l1_validation":
            role = "L1"
        elif source_kind == "l0_recovery":
            role = "L0"
        elif source_kind == "runtime_infrastructure" or source_kind == "composition_conflict":
            role = "Runtime"
        else:
            role = FAILURE_TARGETS.get(failure_class)
        status = "ATTRIBUTED" if role in ROLES else "DIAGNOSTIC"
        if role not in ROLES:
            trust_reasons.append("failure_class_has_no_trusted_role")
            source = "independent_attribution_diagnostic"
        else:
            source = source_kind
    scope = "root" if root_counterproof else "node"
    dispatch_allowed = bool(
        status == "ATTRIBUTED" and role in ("L1", "L2", "L3", "L0")
        and not protocol_or_infra and not advisory and not root_counterproof
    )
    return {
        "schema": VERSION,
        "status": status,
        "role": role,
        "source_kind": source,
        "failure_class": failure_class,
        "responsible_node_id": responsible_node_id,
        "scope": scope,
        "dispatch_allowed": dispatch_allowed,
        "evidence_refs": evidence_refs,
        "reasons": sorted(set(trust_reasons)),
        "advisory_ai_review_dispatched": False,
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
    }


_META_FIELDS = (
    "task_id", "run_id", "family_ref", "node_or_duty_ref", "component_id",
    "visibility_ref", "checker_ref", "independent", "node_version",
    "graph_revision", "budget_permission_ref",
)
_EXECUTION_ALIASES = {
    "family_ref": ("family_ref", "family_id", "family"),
    "node_or_duty_ref": ("node_or_duty_ref", "duty_ref"),
    "component_id": ("component_id", "component"),
    "visibility_ref": ("visibility_ref", "visible_conditions_ref", "visibility"),
    "checker_ref": ("checker_ref", "checker_id", "checker"),
    "budget_permission_ref": ("budget_permission_ref", "permission_ref", "budget_ref"),
}


def _merge_context_metadata(context, execution, fallback_binding=None):
    meta = {key: None for key in _META_FIELDS}
    context = dict(context or {})
    if isinstance(context.get("metadata"), Mapping):
        merged = dict(context)
        merged.update(context["metadata"])
        context = merged
    for key in _META_FIELDS:
        if key in context and context[key] is not None:
            meta[key] = context[key]
    if isinstance(fallback_binding, Mapping):
        for key in ("task_id", "run_id"):
            if fallback_binding.get(key) is not None:
                meta[key] = fallback_binding[key]
    # The persisted independent execution artifact is authoritative for the
    # comparison scope it actually ran under; stale caller defaults cannot
    # mask a checker, visibility, budget or version change.
    if isinstance(execution, Mapping):
        for key in ("task_id", "run_id", "node_version", "graph_revision", "independent"):
            if execution.get(key) is not None:
                meta[key] = execution[key]
        for key, aliases in _EXECUTION_ALIASES.items():
            for alias in aliases:
                if execution.get(alias) is not None:
                    meta[key] = execution[alias]
                    break
    binding = context.get("binding")
    if isinstance(binding, Mapping):
        for key in ("task_id", "run_id"):
            if meta[key] is None and binding.get(key) is not None:
                meta[key] = binding[key]
    if isinstance(meta.get("independent"), bool) is False and meta.get("independent") is not None:
        meta["independent"] = bool(meta["independent"])
    for int_key in ("node_version", "graph_revision"):
        if meta.get(int_key) is not None and type(meta[int_key]) is not int:
            try:
                meta[int_key] = int(meta[int_key])
            except (TypeError, ValueError):
                meta[int_key] = None
    return meta


class FailureAudit:
    """Append-only failure events, controlled PASS/FAIL pairs and diagnostics."""

    training_eligible = False
    production_enabled = False
    formal_export = False

    def __init__(self, store):
        self.store = store
        self._ensure_schema()

    def _ensure_schema(self):
        with self.store.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS failure_events (
                    commit_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    artifact_ref TEXT NOT NULL UNIQUE,
                    business_key TEXT NOT NULL UNIQUE,
                    receipt_ref TEXT NOT NULL,
                    subject_ref TEXT NOT NULL,
                    event_seq INTEGER NOT NULL,
                    predecessor_ref TEXT,
                    stage TEXT NOT NULL,
                    status TEXT NOT NULL,
                    category TEXT NOT NULL,
                    reason_code TEXT NOT NULL,
                    task_id TEXT,
                    run_id TEXT,
                    work_item_id TEXT,
                    invocation_id TEXT,
                    round INTEGER,
                    family_ref TEXT,
                    node_or_duty_ref TEXT,
                    component_id TEXT,
                    visibility_ref TEXT,
                    checker_ref TEXT,
                    budget_permission_ref TEXT,
                    independent INTEGER,
                    node_version INTEGER,
                    graph_revision INTEGER,
                    denominator TEXT,
                    execution_ref TEXT,
                    diagnostic_ref TEXT,
                    attribution_ref TEXT,
                    occurred_at TEXT NOT NULL,
                    committed_at TEXT NOT NULL,
                    global_seq INTEGER,
                    UNIQUE(subject_ref, event_seq)
                );
                CREATE INDEX IF NOT EXISTS failure_events_subject
                    ON failure_events(subject_ref, event_seq);
                CREATE TABLE IF NOT EXISTS failure_pairs (
                    pair_ref TEXT PRIMARY KEY,
                    business_key TEXT NOT NULL UNIQUE,
                    receipt_ref TEXT NOT NULL,
                    pass_ref TEXT NOT NULL,
                    fail_ref TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    family_ref TEXT,
                    node_or_duty_ref TEXT NOT NULL,
                    component_id TEXT NOT NULL,
                    visibility_ref TEXT,
                    checker_ref TEXT,
                    comparison_basis_ref TEXT NOT NULL,
                    temporal_relation TEXT NOT NULL,
                    actual_temporal_relation TEXT NOT NULL,
                    review_ref TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    pass_event_seq INTEGER NOT NULL,
                    fail_event_seq INTEGER NOT NULL,
                    pass_committed_seq INTEGER NOT NULL,
                    fail_committed_seq INTEGER NOT NULL,
                    pass_committed_at TEXT NOT NULL,
                    fail_committed_at TEXT NOT NULL,
                    committed_at TEXT NOT NULL,
                    training_eligible INTEGER NOT NULL CHECK(training_eligible=0)
                );
                CREATE TABLE IF NOT EXISTS failure_diagnostics (
                    diagnostic_ref TEXT PRIMARY KEY,
                    business_key TEXT NOT NULL UNIQUE,
                    receipt_ref TEXT NOT NULL,
                    store_id TEXT NOT NULL,
                    run_id TEXT,
                    task_id TEXT,
                    node_id TEXT,
                    work_item_id TEXT,
                    invocation_id TEXT,
                    round INTEGER,
                    attempt INTEGER,
                    stage TEXT NOT NULL,
                    category TEXT NOT NULL,
                    status TEXT NOT NULL,
                    role TEXT,
                    reason_code TEXT NOT NULL,
                    attribution_ref TEXT,
                    scope TEXT NOT NULL,
                    artifact_ref TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    committed_at TEXT NOT NULL
                );
            """)
            cols = {row[1] for row in db.execute("PRAGMA table_info(failure_events)")}
            for column, kind in (("global_seq", "INTEGER"), ("work_item_id", "TEXT"),
                                 ("invocation_id", "TEXT"), ("round", "INTEGER")):
                if column not in cols:
                    db.execute(f"ALTER TABLE failure_events ADD COLUMN {column} {kind}")

    @staticmethod
    def _receipt(artifact_ref, business_key, commit_seq, prefix, extra=None):
        receipt = {
            "schema_version": RECEIPT_VERSION,
            "status": "committed",
            "artifact_ref": artifact_ref,
            "business_key": business_key,
            "commit_seq": int(commit_seq),
            "receipt_ref": f"{prefix}:" + digest({
                "schema": RECEIPT_VERSION, "artifact_ref": artifact_ref,
                "business_key": business_key,
            }),
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }
        if extra:
            receipt.update(extra)
        return receipt

    def _row(self, db, artifact_ref):
        row = db.execute(
            "SELECT commit_seq,artifact_ref,business_key,receipt_ref,subject_ref,event_seq,"
            "predecessor_ref,stage,status,category,reason_code,task_id,run_id,family_ref,"
            "node_or_duty_ref,component_id,visibility_ref,checker_ref,budget_permission_ref,"
            "independent,node_version,graph_revision,denominator,execution_ref,diagnostic_ref,"
            "attribution_ref,occurred_at,committed_at,global_seq FROM failure_events WHERE artifact_ref=?",
            (artifact_ref,),
        ).fetchone()
        if row is None:
            return None
        keys = (
            "commit_seq", "artifact_ref", "business_key", "receipt_ref", "subject_ref",
            "event_seq", "predecessor_ref", "stage", "status", "category", "reason_code",
            "task_id", "run_id", "family_ref", "node_or_duty_ref", "component_id",
            "visibility_ref", "checker_ref", "budget_permission_ref", "independent",
            "node_version", "graph_revision", "denominator", "execution_ref",
            "diagnostic_ref", "attribution_ref", "occurred_at", "committed_at",
            "global_seq",
        )
        return dict(zip(keys, row))

    def _event_receipt_from_row(self, row):
        return self._receipt(
            row["artifact_ref"], row["business_key"], row["commit_seq"], "freceipt",
            {"failure_status": row["status"], "subject_ref": row["subject_ref"],
             "event_seq": row["event_seq"]},
        )

    @staticmethod
    def _infer_denominator(explicit, subject_ref, meta):
        if explicit is not None:
            if explicit not in DENOMINATORS:
                raise ValueError("invalid denominator")
            return explicit
        subject = str(subject_ref or "")
        if subject.startswith("round:"):
            return "round"
        if subject.startswith(("work:", "work_item:")):
            return "work_item"
        if subject.startswith(("invocation:", "recursive:")):
            return "invocation"
        if subject.startswith("task:"):
            return "task"
        if meta.get("invocation_id"):
            return "invocation"
        if meta.get("round") is not None:
            return "round"
        if meta.get("work_item_id"):
            return "work_item"
        if meta.get("task_id"):
            return "task"
        return None

    def _verify_artifact_ref(self, ref, *, role):
        if ref is None:
            return None
        try:
            return self.store.read(ref)
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError(f"missing {role} artifact") from error

    def record_failure_event(self, event=None, *, context=None, denominator=None,
                             occurred_at=None, **fields):
        """Persist one immutable failure event before publishing its index row."""
        if event is None:
            event = build_failure_event(**fields)
        else:
            event = copy.deepcopy(event)
            if fields:
                raise ValueError("pass either event or keyword fields")
        if not isinstance(event, Mapping):
            raise ValueError("failure event must be an object")
        errors = validate_failure_event(event)
        if errors:
            raise ValueError("invalid failure event: " + ",".join(errors))
        execution_value = self._verify_artifact_ref(event.get("execution_ref"), role="execution")
        self._verify_artifact_ref(event.get("diagnostic_ref"), role="diagnostic")
        self._verify_artifact_ref(event.get("attribution_ref"), role="attribution")
        if isinstance(execution_value, Mapping):
            exec_status = execution_value.get("status")
            if event["status"] == "PASS" and exec_status is not None and str(exec_status).upper() != "PASS":
                raise ValueError("execution_ref status does not match PASS event")
            if event["status"] == "FAIL" and exec_status is not None and str(exec_status).upper() != "FAIL":
                raise ValueError("execution_ref status does not match FAIL event")
            if execution_value.get("executed") is False:
                raise ValueError("execution_ref was not executed")
        ctx = dict(context or {})
        meta = _merge_context_metadata(ctx, execution_value, ctx.get("binding"))
        for key in ("work_item_id", "invocation_id", "round"):
            if ctx.get(key) is not None:
                meta[key] = ctx[key]
        denom = self._infer_denominator(denominator if denominator is not None else ctx.get("denominator"),
                                       event["subject_ref"], meta)
        business_key = ctx.get("business_key")
        if business_key is None:
            business_key = f"{event['subject_ref']}#{event['event_seq']}"
        if not _nonempty(business_key):
            raise ValueError("failure event business key required")
        stamp = occurred_at or ctx.get("occurred_at") or (
            execution_value.get("occurred_at") if isinstance(execution_value, Mapping) else None
        ) or utc_now()
        ref = digest(event)
        self.store.artifact(event)
        receipt_ref = self._receipt(ref, business_key, 0, "freceipt")["receipt_ref"]
        with self.store.transaction() as db:
            existing = db.execute(
                "SELECT commit_seq,artifact_ref,business_key,status,subject_ref,event_seq "
                "FROM failure_events WHERE business_key=? OR (subject_ref=? AND event_seq=?)",
                (business_key, event["subject_ref"], event["event_seq"]),
            ).fetchone()
            if existing is not None:
                if existing[1] != ref:
                    raise ValueError("IDEMPOTENCY_CONFLICT: failure event identity already committed")
                row = self._row(db, ref)
                return self._event_receipt_from_row(row)
            pred = event.get("predecessor_ref")
            if pred is not None:
                prior = self._row(db, pred)
                if prior is None:
                    raise ValueError("predecessor failure event is not committed")
                if prior["subject_ref"] != event["subject_ref"]:
                    raise ValueError("predecessor subject mismatch")
                if not (prior["event_seq"] < event["event_seq"]):
                    raise ValueError("predecessor is not earlier than current event")
            cursor = db.execute(
                "INSERT INTO failure_events(artifact_ref,business_key,receipt_ref,subject_ref,"
                "event_seq,predecessor_ref,stage,status,category,reason_code,task_id,run_id,"
                "work_item_id,invocation_id,round,family_ref,node_or_duty_ref,component_id,"
                "visibility_ref,checker_ref,budget_permission_ref,independent,node_version,"
                "graph_revision,denominator,execution_ref,diagnostic_ref,attribution_ref,"
                "occurred_at,committed_at,global_seq) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ref, business_key, receipt_ref, event["subject_ref"], event["event_seq"],
                 pred, event["stage"], event["status"], event["category"],
                 event["reason_code"], meta.get("task_id"), meta.get("run_id"),
                 meta.get("work_item_id"), meta.get("invocation_id"), meta.get("round"),
                 meta.get("family_ref"), meta.get("node_or_duty_ref"),
                 meta.get("component_id"), meta.get("visibility_ref"),
                 meta.get("checker_ref"), meta.get("budget_permission_ref"),
                 None if meta.get("independent") is None else int(bool(meta["independent"])),
                 meta.get("node_version"), meta.get("graph_revision"), denom,
                 event.get("execution_ref"), event.get("diagnostic_ref"),
                 event.get("attribution_ref"), stamp, utc_now(),
                 self.store.next_sequence(db, "commit")),
            )
            row = self._row(db, ref)
            receipt = self._event_receipt_from_row(row)
            db.execute("UPDATE failure_events SET receipt_ref=? WHERE artifact_ref=?",
                       (receipt["receipt_ref"], ref))
            return receipt

    def read_failure_event(self, artifact_ref):
        with self.store.connect() as db:
            row = self._row(db, artifact_ref)
        if row is None:
            raise ValueError("failure event is not committed")
        try:
            event = self.store.read(artifact_ref)
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError("failure event artifact missing or corrupt") from error
        errors = validate_failure_event(event)
        if errors:
            raise ValueError("stored failure event invalid: " + ",".join(errors))
        for key in ("subject_ref", "event_seq", "stage", "status", "category", "reason_code"):
            if row[key] != event.get(key):
                raise ValueError("failure event index differs from artifact")
        pred = event.get("predecessor_ref")
        if pred is not None:
            with self.store.connect() as db:
                prior = self._row(db, pred)
            if prior is None or prior["subject_ref"] != event["subject_ref"] or not (
                    prior["event_seq"] < event["event_seq"]):
                raise ValueError("predecessor failure event is missing or invalid")
        execution = self._verify_artifact_ref(event.get("execution_ref"), role="execution")
        if isinstance(execution, Mapping):
            expected_meta = _merge_context_metadata({}, execution, None)
            for field in _META_FIELDS:
                expected = expected_meta.get(field)
                if expected is None:
                    continue
                actual = row.get(field)
                if field == "independent":
                    if (actual is None) or bool(actual) != bool(expected):
                        raise ValueError("failure event execution metadata mismatch:independent")
                elif actual != expected:
                    raise ValueError(f"failure event execution metadata mismatch:{field}")
        for key in ("diagnostic_ref", "attribution_ref"):
            if event.get(key) is not None:
                self._verify_artifact_ref(event[key], role=key)
        return copy.deepcopy(event)

    def event_metadata(self, artifact_ref):
        with self.store.connect() as db:
            row = self._row(db, artifact_ref)
        if row is None:
            raise ValueError("failure event is not committed")
        return copy.deepcopy(row)

    def events(self, *, subject_ref=None, run_id=None, status=None):
        query = "SELECT artifact_ref FROM failure_events WHERE 1=1"
        params = []
        if subject_ref is not None:
            query += " AND subject_ref=?"
            params.append(subject_ref)
        if run_id is not None:
            query += " AND run_id=?"
            params.append(run_id)
        if status is not None:
            query += " AND status=?"
            params.append(status)
        query += " ORDER BY commit_seq"
        with self.store.connect() as db:
            refs = [row[0] for row in db.execute(query, params)]
        return [self.read_failure_event(ref) for ref in refs]

    def _event_row_with_artifact(self, ref):
        with self.store.connect() as db:
            row = self._row(db, ref)
        if row is None:
            raise ValueError(f"pair event is not committed: {ref}")
        artifact = self.read_failure_event(ref)
        return row, artifact

    @staticmethod
    def _effective(meta_value, execution, basis, aliases=()):
        if meta_value is not None:
            return meta_value
        if isinstance(execution, Mapping):
            for alias in aliases:
                if execution.get(alias) is not None:
                    return execution[alias]
        if isinstance(basis, Mapping):
            for alias in aliases:
                if basis.get(alias) is not None:
                    return basis[alias]
        return None

    def _check_temporal_relation(self, requested, pass_row, fail_row):
        pass_run = pass_row.get("run_id")
        fail_run = fail_row.get("run_id")
        if pass_run is not None and fail_run is not None and pass_run != fail_run:
            actual = "cross_run"
        elif fail_row["commit_seq"] > pass_row["commit_seq"]:
            actual = "same_run_later_fail"
        else:
            actual = "same_run_later_pass"
        mapping = {
            "same_run_later_fail": "same_run_later_fail",
            "pass_before_fail": "same_run_later_fail",
            "same_run_later_pass": "same_run_later_pass",
            "fail_before_pass": "same_run_later_pass",
            "cross_run": "cross_run",
        }
        if requested in mapping and mapping[requested] != actual:
            raise ValueError("temporal_relation_mismatch")
        if requested not in mapping:
            lowered = str(requested).lower()
            if "later_fail" in lowered or "fail_after" in lowered:
                if actual != "same_run_later_fail":
                    raise ValueError("temporal_relation_mismatch")
            elif "later_pass" in lowered or "pass_after" in lowered:
                if actual != "same_run_later_pass":
                    raise ValueError("temporal_relation_mismatch")
            elif "cross_run" in lowered and actual != "cross_run":
                raise ValueError("temporal_relation_mismatch")
        return actual

    def record_failure_pair(self, pair=None, *, context=None, **fields):
        """Publish a controlled PASS/FAIL pair limited to isolated audit scope."""
        if pair is None:
            pair = build_failure_pair(**fields)
        else:
            pair = copy.deepcopy(pair)
            if fields:
                raise ValueError("pass either pair or keyword fields")
        if not isinstance(pair, Mapping):
            raise ValueError("failure pair must be an object")
        errors = validate_failure_pair(pair)
        if errors:
            raise ValueError("invalid failure pair: " + ",".join(errors))
        if pair["pass_ref"] == pair["fail_ref"]:
            raise ValueError("pair refs must differ")
        pass_row, pass_event = self._event_row_with_artifact(pair["pass_ref"])
        fail_row, fail_event = self._event_row_with_artifact(pair["fail_ref"])
        if pass_row["status"] != "PASS":
            raise ValueError(f"pair pass_ref is not a real PASS: {pass_row['status']}")
        if fail_row["status"] != "FAIL":
            raise ValueError(f"pair fail_ref is not a real FAIL: {fail_row['status']}")
        for label, row, event in (("pass", pass_row, pass_event), ("fail", fail_row, fail_event)):
            if row.get("independent") != 1 or not _nonempty(row.get("checker_ref")):
                raise ValueError(f"pair {label} lacks an independent checker")
            if not _nonempty(row.get("task_id")):
                raise ValueError(f"pair {label} task identity missing")
            if not _nonempty(event.get("execution_ref")):
                raise ValueError(f"pair {label} lacks a real execution_ref")
            execution_value = self.store.read(event["execution_ref"])
            if isinstance(execution_value, Mapping):
                if execution_value.get("independent") is False:
                    raise ValueError(f"pair {label} execution disclaims independence")
                exec_status = execution_value.get("status")
                expected_status = "PASS" if label == "pass" else "FAIL"
                if exec_status is not None and str(exec_status).upper() != expected_status:
                    raise ValueError(f"pair {label} execution status mismatch")
                exec_meta = _merge_context_metadata({}, execution_value, None)
                for field in ("family_ref", "visibility_ref", "checker_ref",
                              "component_id", "node_or_duty_ref"):
                    if exec_meta.get(field) is not None and exec_meta[field] != row.get(field):
                        raise ValueError(f"pair {label} execution {field} mismatch")
        if pair["task_id"] != pass_row["task_id"] or pair["task_id"] != fail_row["task_id"]:
            raise ValueError("pair task identity mismatch")
        if pass_row["task_id"] != fail_row["task_id"]:
            raise ValueError("pair events belong to different tasks")
        if pass_row.get("node_or_duty_ref") != pair["node_or_duty_ref"]:
            raise ValueError("pair responsibility mismatch")
        if fail_row.get("node_or_duty_ref") != pair["node_or_duty_ref"]:
            raise ValueError("pair responsibility mismatch")
        for field in ("family_ref", "visibility_ref", "checker_ref", "component_id"):
            pvalue, fvalue = pass_row.get(field), fail_row.get(field)
            if pvalue is None or fvalue is None:
                raise ValueError(f"pair {field} missing from event scope")
            if pvalue != fvalue:
                raise ValueError(f"pair {field} mismatch")
        if pass_row.get("component_id") != pair["component_id"] or fail_row.get("component_id") != pair["component_id"]:
            raise ValueError("pair component mismatch")
        pass_budget = pass_row.get("budget_permission_ref")
        fail_budget = fail_row.get("budget_permission_ref")
        if (pass_budget is None) != (fail_budget is None):
            raise ValueError("pair budget/permission metadata mismatch")
        if pass_budget is not None and pass_budget != fail_budget:
            raise ValueError("pair budget/permission mismatch")

        basis = None
        if pair.get("comparison_basis_ref"):
            try:
                basis = self.store.read(pair["comparison_basis_ref"])
            except (KeyError, OSError, TypeError, ValueError) as error:
                raise ValueError("comparison basis artifact missing") from error
        if not isinstance(basis, Mapping):
            raise ValueError("comparison basis must be an object")
        for field, pair_value in (("task_id", pair["task_id"]),
                                  ("node_or_duty_ref", pair["node_or_duty_ref"]),
                                  ("component_id", pair["component_id"])):
            if basis.get(field) is not None and basis[field] != pair_value:
                raise ValueError(f"comparison basis {field} mismatch")
        effective = {
            "family_ref": pass_row.get("family_ref"),
            "visibility_ref": pass_row.get("visibility_ref"),
            "checker_ref": pass_row.get("checker_ref"),
        }
        for field, value in effective.items():
            for alias in (field, field.replace("_ref", ""), field.replace("_ref", "_id")):
                if basis.get(alias) is not None and basis[alias] != value:
                    raise ValueError(f"comparison basis {field} mismatch")
        basis_budget = (basis.get("budget_permission_ref") or basis.get("permission_ref")
                        or basis.get("budget_ref"))
        if basis_budget is not None:
            if pass_budget is None or fail_budget is None:
                raise ValueError("pair budget/permission metadata missing")
            if basis_budget != pass_budget:
                raise ValueError("comparison basis budget_permission_ref mismatch")

        # A version difference requires an explicit, readable proof artifact.
        pass_versions = (pass_row.get("graph_revision"), pass_row.get("node_version"))
        fail_versions = (fail_row.get("graph_revision"), fail_row.get("node_version"))
        version_changed = (
            (pass_versions[0] is not None and fail_versions[0] is not None and pass_versions[0] != fail_versions[0])
            or (pass_versions[1] is not None and fail_versions[1] is not None and pass_versions[1] != fail_versions[1])
        )
        proof_ref = basis.get("version_change_proof_ref") or (context or {}).get("version_change_proof_ref")
        if version_changed:
            if not _nonempty(proof_ref):
                raise ValueError("version_change_proof_required")
            try:
                proof = self.store.read(proof_ref)
            except (KeyError, OSError, TypeError, ValueError) as error:
                raise ValueError("version change proof missing") from error
            if not isinstance(proof, Mapping):
                raise ValueError("version change proof must be an object")
            if (proof.get("approved") is False
                    or str(proof.get("status") or "").upper() in {"REJECTED", "DENIED", "FAILED"}):
                raise ValueError("version change proof rejected")
            for key in ("from_node_version", "to_node_version", "from_graph_revision", "to_graph_revision"):
                if proof.get(key) is not None and proof[key] not in (
                        pass_versions[1], fail_versions[1], pass_versions[0], fail_versions[0]):
                    raise ValueError("version change proof does not match pair versions")
        elif proof_ref is not None:
            try:
                self.store.read(proof_ref)
            except (KeyError, OSError, TypeError, ValueError) as error:
                raise ValueError("version change proof missing") from error

        try:
            review = self.store.read(pair["review_ref"])
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError("pair review_ref artifact missing") from error
        if pair["review_ref"] in {pass_event.get("execution_ref"), fail_event.get("execution_ref")}:
            raise ValueError("pair review cannot be its own execution evidence")
        if isinstance(review, Mapping):
            if review.get("independent") is False:
                raise ValueError("pair review is not independent")
            if str(review.get("decision") or review.get("status") or "").upper() in {
                    "REJECTED", "DENIED", "FAILED"}:
                raise ValueError("pair review rejected")
        actual_relation = self._check_temporal_relation(pair["temporal_relation"], pass_row, fail_row)
        business_key = (context or {}).get("business_key") or (
            "failure-pair:" + digest({
                "pass_ref": pair["pass_ref"], "fail_ref": pair["fail_ref"],
                "task_id": pair["task_id"], "node_or_duty_ref": pair["node_or_duty_ref"],
                "component_id": pair["component_id"],
                "comparison_basis_ref": pair["comparison_basis_ref"],
                "temporal_relation": pair["temporal_relation"],
                "review_ref": pair["review_ref"],
            })
        )
        pair_ref = self.store.artifact(pair)
        with self.store.transaction() as db:
            existing = db.execute(
                "SELECT pair_ref,receipt_ref,business_key FROM failure_pairs "
                "WHERE pair_ref=? OR business_key=?", (pair_ref, business_key),
            ).fetchone()
            if existing is not None:
                if existing[0] != pair_ref:
                    raise ValueError("IDEMPOTENCY_CONFLICT: failure pair key already committed")
                return {
                    "schema_version": RECEIPT_VERSION, "status": "committed",
                    "artifact_ref": pair_ref, "pair_ref": pair_ref,
                    "business_key": business_key, "receipt_ref": existing[1],
                    "scope": PAIR_SCOPE, "training_eligible": False,
                    "production_enabled": False, "formal_export": False,
                }
            receipt_ref = "fpair:" + digest({
                "schema": RECEIPT_VERSION, "pair_ref": pair_ref, "business_key": business_key,
            })
            db.execute(
                "INSERT INTO failure_pairs(pair_ref,business_key,receipt_ref,pass_ref,fail_ref,"
                "task_id,family_ref,node_or_duty_ref,component_id,visibility_ref,checker_ref,"
                "comparison_basis_ref,temporal_relation,actual_temporal_relation,review_ref,"
                "scope,pass_event_seq,fail_event_seq,pass_committed_seq,fail_committed_seq,"
                "pass_committed_at,fail_committed_at,committed_at,training_eligible) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                (pair_ref, business_key, receipt_ref, pair["pass_ref"], pair["fail_ref"],
                 pair["task_id"], pass_row.get("family_ref"), pair["node_or_duty_ref"],
                 pair["component_id"], pass_row.get("visibility_ref"),
                 pass_row.get("checker_ref"), pair["comparison_basis_ref"],
                 pair["temporal_relation"], actual_relation, pair["review_ref"],
                 PAIR_SCOPE, pass_row["event_seq"], fail_row["event_seq"],
                 pass_row["commit_seq"], fail_row["commit_seq"],
                 pass_row["committed_at"], fail_row["committed_at"], utc_now()),
            )
        return {
            "schema_version": RECEIPT_VERSION, "status": "committed",
            "artifact_ref": pair_ref, "pair_ref": pair_ref,
            "business_key": business_key, "receipt_ref": receipt_ref,
            "scope": PAIR_SCOPE, "training_eligible": False,
            "production_enabled": False, "formal_export": False,
        }

    def read_failure_pair(self, pair_ref, *, authority_ref, required_scope=PAIR_SCOPE):
        """Read a controlled pair only with a current isolated-audit grant."""
        if required_scope != PAIR_SCOPE:
            raise ValueError("failure pair scope is limited to isolated_audit")
        if not _nonempty(authority_ref):
            raise ValueError("audit authority required to read failure pair")
        self.store.require_authority(authority_ref, PAIR_SCOPE)
        with self.store.connect() as db:
            row = db.execute(
                "SELECT pair_ref,business_key,receipt_ref,pass_ref,fail_ref,task_id,family_ref,"
                "node_or_duty_ref,component_id,visibility_ref,checker_ref,comparison_basis_ref,"
                "temporal_relation,actual_temporal_relation,review_ref,scope,pass_event_seq,"
                "fail_event_seq,pass_committed_seq,fail_committed_seq,pass_committed_at,"
                "fail_committed_at,committed_at,training_eligible FROM failure_pairs WHERE pair_ref=?",
                (pair_ref,),
            ).fetchone()
        if row is None:
            raise ValueError("failure pair is not committed")
        keys = (
            "pair_ref", "business_key", "receipt_ref", "pass_ref", "fail_ref", "task_id",
            "family_ref", "node_or_duty_ref", "component_id", "visibility_ref", "checker_ref",
            "comparison_basis_ref", "temporal_relation", "actual_temporal_relation",
            "review_ref", "scope", "pass_event_seq", "fail_event_seq",
            "pass_committed_seq", "fail_committed_seq", "pass_committed_at",
            "fail_committed_at", "committed_at", "training_eligible",
        )
        record = dict(zip(keys, row))
        if record["training_eligible"] != 0 or record["scope"] != PAIR_SCOPE:
            raise ValueError("failure pair boundary violation")
        try:
            pair = self.store.read(pair_ref)
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError("failure pair artifact missing or corrupt") from error
        errors = validate_failure_pair(pair)
        if errors:
            raise ValueError("stored failure pair invalid: " + ",".join(errors))
        for key in ("pass_ref", "fail_ref", "task_id", "node_or_duty_ref", "component_id",
                    "comparison_basis_ref", "temporal_relation", "review_ref"):
            if pair.get(key) != record[key]:
                raise ValueError("failure pair index differs from artifact")
        pass_row, pass_event = self._event_row_with_artifact(pair["pass_ref"])
        fail_row, fail_event = self._event_row_with_artifact(pair["fail_ref"])
        if pass_row["status"] != "PASS" or fail_row["status"] != "FAIL":
            raise ValueError("failure pair no longer binds real PASS/FAIL")
        for row in (pass_row, fail_row):
            if row["task_id"] != record["task_id"]:
                raise ValueError("failure pair task metadata changed")
            if row.get("node_or_duty_ref") not in (None, record["node_or_duty_ref"]):
                raise ValueError("failure pair responsibility metadata changed")
            if row.get("component_id") != record["component_id"]:
                raise ValueError("failure pair component metadata changed")
            for field in ("family_ref", "visibility_ref", "checker_ref", "budget_permission_ref"):
                if record.get(field) is not None and row.get(field) != record[field]:
                    raise ValueError(f"failure pair {field} metadata changed")
        if (pass_row.get("family_ref") != fail_row.get("family_ref")
                or pass_row.get("visibility_ref") != fail_row.get("visibility_ref")
                or pass_row.get("checker_ref") != fail_row.get("checker_ref")):
            raise ValueError("failure pair comparison scope changed")
        if (pass_row["commit_seq"], fail_row["commit_seq"], pass_row["committed_at"],
                fail_row["committed_at"]) != (
                record["pass_committed_seq"], record["fail_committed_seq"],
                record["pass_committed_at"], record["fail_committed_at"]):
            raise ValueError("failure pair original timing changed")
        actual_relation = self._check_temporal_relation(
            record["temporal_relation"], pass_row, fail_row)
        if actual_relation != record["actual_temporal_relation"]:
            raise ValueError("failure pair temporal relation changed")
        self._verify_artifact_ref(pair["comparison_basis_ref"], role="comparison_basis")
        self._verify_artifact_ref(pair["review_ref"], role="review")
        result = copy.deepcopy(pair)
        result.update({
            "pair_ref": pair_ref,
            "scope": PAIR_SCOPE,
            "admission_scope": PAIR_SCOPE,
            "dispatch_allowed": False,
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
            "comparison": {
                "task_id": record["task_id"], "family_ref": record["family_ref"],
                "node_or_duty_ref": record["node_or_duty_ref"],
                "component_id": record["component_id"],
                "visibility_ref": record["visibility_ref"], "checker_ref": record["checker_ref"],
            },
            "temporal": {
                "relation": record["actual_temporal_relation"],
                "requested_relation": record["temporal_relation"],
                "pass_event_seq": record["pass_event_seq"],
                "fail_event_seq": record["fail_event_seq"],
                "pass_committed_seq": record["pass_committed_seq"],
                "fail_committed_seq": record["fail_committed_seq"],
                "pass_committed_at": record["pass_committed_at"],
                "fail_committed_at": record["fail_committed_at"],
            },
            "source_events": {"pass": pass_event, "fail": fail_event},
        })
        return result

    def _require_diagnostic_authority(self, authority_ref):
        if not _nonempty(authority_ref):
            raise ValueError("audit authority required to read diagnostic")
        try:
            self.store.require_authority(authority_ref, PAIR_SCOPE)
        except ValueError:
            self.store.require_authority(authority_ref, "diagnostic_read")

    def record_diagnostic(self, *, run_id, task_id, stage, category, reason_code,
                          status="DIAGNOSTIC", node_id=None, work_item_id=None,
                          invocation_id=None, round=None, attempt=None, error=None,
                          details=None, source_refs=(), attribution_ref=None,
                          binding=None, business_key=None, occurred_at=None):
        """Persist a masked isolated-audit diagnostic without business dispatch."""
        for name, value in (("run_id", run_id), ("task_id", task_id), ("stage", stage),
                            ("category", category), ("reason_code", reason_code)):
            if not _nonempty(value):
                raise ValueError(f"diagnostic {name} required")
        if not isinstance(source_refs, (list, tuple)) or any(
                not _nonempty(ref) for ref in source_refs):
            raise ValueError("invalid diagnostic source_refs")
        for ref in source_refs:
            self._verify_artifact_ref(ref, role="diagnostic source")
        requested_attribution = None
        if attribution_ref is not None:
            requested_attribution = self._verify_artifact_ref(attribution_ref, role="attribution")
        marker = _uppercase(category, reason_code)
        protocol_or_infra = any(token in marker for token in _PROTOCOL_MARKERS + _INFRA_MARKERS)
        advisory = any(token in marker for token in _ADVISORY_MARKERS)
        role = None
        if isinstance(requested_attribution, Mapping):
            role = requested_attribution.get("role")
            if protocol_or_infra and role in ("L1", "L2"):
                raise ValueError("protocol/infrastructure diagnostic cannot dispatch L1/L2")
            if advisory and role is not None:
                raise ValueError("advisory diagnostic cannot carry business role")
            if requested_attribution.get("dispatch_allowed") is True:
                raise ValueError("diagnostic attribution cannot dispatch business work")
        elif protocol_or_infra and not advisory:
            role = "Runtime"
        store_id = self.store.store_id
        if isinstance(binding, Mapping):
            bound_store = binding.get("source_store_id")
            if bound_store is not None and bound_store != store_id:
                raise ValueError("diagnostic binding source_store_id mismatch")
            run_id = binding.get("run_id") or run_id
            task_id = binding.get("task_id") or task_id
            node_id = binding.get("node_id", node_id)
            work_item_id = binding.get("work_item_id", work_item_id)
            invocation_id = binding.get("invocation_id", invocation_id)
            round = binding.get("round", round)
            attempt = binding.get("attempt", attempt)
        diagnostic_value = {
            "schema_version": DIAGNOSTIC_VERSION,
            "kind": "diagnostic",
            "store_id": store_id,
            "run_id": run_id,
            "task_id": task_id,
            "node_id": node_id,
            "work_item_id": work_item_id,
            "invocation_id": invocation_id,
            "round": round,
            "attempt": attempt,
            "stage": stage,
            "category": category,
            "status": status,
            "reason_code": reason_code,
            "role": role,
            "dispatch_allowed": False,
            "scope": PAIR_SCOPE,
            "source_refs": sorted(set(source_refs)),
            "attribution_ref": attribution_ref,
            "error": _safe_failure(error),
            "details": _mask_value(details or {}),
            "occurred_at": occurred_at or utc_now(),
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }
        safe(diagnostic_value)
        diagnostic_ref = self.store.artifact(diagnostic_value)
        key = business_key or ("diagnostic:" + diagnostic_ref)
        receipt_ref = "diag:" + digest({
            "schema": RECEIPT_VERSION, "diagnostic_ref": diagnostic_ref, "business_key": key,
        })
        with self.store.transaction() as db:
            existing = db.execute(
                "SELECT diagnostic_ref,receipt_ref FROM failure_diagnostics WHERE business_key=?",
                (key,),
            ).fetchone()
            if existing is not None:
                if existing[0] != diagnostic_ref:
                    raise ValueError("IDEMPOTENCY_CONFLICT: diagnostic business key already committed")
                return {
                    "schema_version": RECEIPT_VERSION, "status": "committed",
                    "artifact_ref": diagnostic_ref, "diagnostic_ref": diagnostic_ref,
                    "business_key": key, "receipt_ref": existing[1],
                    "scope": PAIR_SCOPE, "dispatch_allowed": False,
                    "training_eligible": False, "production_enabled": False,
                    "formal_export": False,
                }
            db.execute(
                "INSERT INTO failure_diagnostics(diagnostic_ref,business_key,receipt_ref,store_id,"
                "run_id,task_id,node_id,work_item_id,invocation_id,round,attempt,stage,category,"
                "status,role,reason_code,attribution_ref,scope,artifact_ref,occurred_at,committed_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (diagnostic_ref, key, receipt_ref, store_id, run_id, task_id, node_id,
                 work_item_id, invocation_id, round, attempt, stage, category, status, role,
                 reason_code, attribution_ref, PAIR_SCOPE, diagnostic_ref,
                 occurred_at or utc_now(), utc_now()),
            )
        return {
            "schema_version": RECEIPT_VERSION, "status": "committed",
            "artifact_ref": diagnostic_ref, "diagnostic_ref": diagnostic_ref,
            "business_key": key, "receipt_ref": receipt_ref,
            "scope": PAIR_SCOPE, "dispatch_allowed": False,
            "training_eligible": False, "production_enabled": False,
            "formal_export": False,
        }

    def read_diagnostic(self, diagnostic_ref, *, authority_ref):
        self._require_diagnostic_authority(authority_ref)
        with self.store.connect() as db:
            row = db.execute(
                "SELECT diagnostic_ref,artifact_ref,scope,role FROM "
                "failure_diagnostics WHERE diagnostic_ref=?", (diagnostic_ref,),
            ).fetchone()
        if row is None:
            raise ValueError("diagnostic is not committed")
        try:
            value = self.store.read(row[1])
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise ValueError("diagnostic artifact missing or corrupt") from error
        if not isinstance(value, Mapping) or value.get("schema_version") != DIAGNOSTIC_VERSION:
            raise ValueError("diagnostic artifact version mismatch")
        if value.get("scope") != PAIR_SCOPE or value.get("dispatch_allowed") is not False:
            raise ValueError("diagnostic scope/dispatch boundary violation")
        if value.get("role") in ("L1", "L2"):
            raise ValueError("diagnostic cannot carry business dispatch role")
        for flag in ("training_eligible", "production_enabled", "formal_export"):
            if value.get(flag) is not False:
                raise ValueError(f"diagnostic boundary violation:{flag}")
        for ref in value.get("source_refs") or []:
            self._verify_artifact_ref(ref, role="diagnostic source")
        result = copy.deepcopy(value)
        result["diagnostic_ref"] = diagnostic_ref
        return result

    def reconcile_denominators(self, run_id=None):
        """Reconcile task, work-item, invocation and round denominators separately."""
        with self.store.connect() as db:
            has_state = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence_state_events'"
            ).fetchone() is not None
            has_evidence = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence_index'"
            ).fetchone() is not None
            state_rows = []
            if has_state:
                state_rows = db.execute(
                    "SELECT seq,artifact_ref,denominator,subject_ref,status,task_id,work_item_id,"
                    "invocation_id,round,run_id,event_seq,committed_at,global_seq "
                    "FROM evidence_state_events ORDER BY global_seq"
                ).fetchall()
            event_rows = db.execute(
                "SELECT artifact_ref,denominator,subject_ref,status,task_id,work_item_id,"
                "invocation_id,round,run_id,event_seq,commit_seq,occurred_at,receipt_ref,"
                "stage,category,reason_code,predecessor_ref,global_seq "
                "FROM failure_events ORDER BY commit_seq"
            ).fetchall()
        events = []
        for (seq, ref, denom, subject, status, task_id, work_id, inv_id, rnd, rid,
             event_seq, committed, global_seq) in state_rows:
            if run_id is not None and rid != run_id:
                continue
            if not has_evidence:
                raise ValueError("state event evidence index missing")
            with self.store.connect() as db:
                indexed = db.execute(
                    "SELECT 1 FROM evidence_index WHERE artifact_ref=?", (ref,)
                ).fetchone()
            if indexed is None:
                raise ValueError("state event is not committed")
            try:
                artifact = self.store.read(ref)
            except (KeyError, OSError, TypeError, ValueError) as error:
                raise ValueError("state event origin artifact missing") from error
            if not isinstance(artifact, Mapping) or artifact.get("kind") != "state_event":
                raise ValueError("state event artifact invalid")
            events.append({
                "origin": "evidence_state_event", "artifact_ref": ref,
                "denominator": denom, "subject_ref": subject, "status": status,
                "task_id": task_id, "work_item_id": work_id, "invocation_id": inv_id,
                "round": rnd, "run_id": rid, "event_seq": event_seq or 0,
                "commit_seq": seq, "global_seq": global_seq, "occurred_at": committed,
                "receipt_ref": None, "stage": artifact.get("payload", {}).get("event"),
                "category": artifact.get("payload", {}).get("event"),
                "reason_code": artifact.get("payload", {}).get("event"),
                "predecessor_ref": None,
            })
        for row in event_rows:
            (ref, denom, subject, status, task_id, work_id, inv_id, rnd, rid, event_seq,
             commit_seq, occurred_at, receipt_ref, stage, category, reason_code, pred,
             global_seq) = row
            if run_id is not None and rid != run_id:
                continue
            self.read_failure_event(ref)
            if denom not in DENOMINATORS:
                continue
            events.append({
                "origin": "failure_event", "artifact_ref": ref, "denominator": denom,
                "subject_ref": subject, "status": status, "task_id": task_id,
                "work_item_id": work_id, "invocation_id": inv_id, "round": rnd,
                "run_id": rid, "event_seq": event_seq, "commit_seq": commit_seq,
                "global_seq": global_seq, "occurred_at": occurred_at,
                "receipt_ref": receipt_ref, "stage": stage,
                "category": category, "reason_code": reason_code,
                "predecessor_ref": pred,
            })

        def build_summary(denom):
            subset = [item for item in events if item["denominator"] == denom]
            subset.sort(key=lambda item: (
                item.get("global_seq") if item.get("global_seq") is not None else item["commit_seq"],
                item["event_seq"], item["artifact_ref"],
            ))
            subjects = {}
            for item in subset:
                subject = subjects.setdefault(item["subject_ref"], {
                    "subject_ref": item["subject_ref"],
                    "task_id": item["task_id"],
                    "work_item_id": item["work_item_id"],
                    "invocation_id": item["invocation_id"],
                    "round": item["round"],
                    "run_id": item["run_id"],
                    "statuses": [],
                    "events": [],
                    "origin_refs": [],
                })
                subject["statuses"].append(item["status"])
                subject["events"].append({
                    "artifact_ref": item["artifact_ref"],
                    "origin": item["origin"],
                    "status": item["status"],
                    "event_seq": item["event_seq"],
                    "stage": item.get("stage"),
                    "occurred_at": item["occurred_at"],
                    "predecessor_ref": item.get("predecessor_ref"),
                    "receipt_ref": item.get("receipt_ref"),
                    "commit_seq": item["commit_seq"],
                    "global_seq": item.get("global_seq"),
                })
                subject["origin_refs"].append(item["artifact_ref"])
                for attr in ("task_id", "work_item_id", "invocation_id", "round", "run_id"):
                    if subject.get(attr) is None and item.get(attr) is not None:
                        subject[attr] = item[attr]
            subject_list = list(subjects.values())
            status_counts = {}
            for item in subset:
                status_counts[item["status"]] = status_counts.get(item["status"], 0) + 1
            execution = {
                code: sum(1 for item in subset if item["status"] == code)
                for code in EXECUTION_STATUSES
            }
            for subject in subject_list:
                subject["execution_statuses"] = [
                    status for status in subject["statuses"] if status in EXECUTION_STATUSES
                ]

            def subjects_with(*codes):
                return [s["subject_ref"] for s in subject_list
                        if any(code in s["statuses"] for code in codes)]

            summary = {
                "denominator": denom,
                "total_subjects": len(subject_list),
                "total_events": len(subset),
                "status_counts": dict(sorted(status_counts.items())),
                "execution": execution,
                "subjects": subject_list,
                "origin_refs": sorted({item["artifact_ref"] for item in subset}),
                "receipt_refs": sorted({item["receipt_ref"] for item in subset
                                        if item.get("receipt_ref")}),
                "started_subjects": subjects_with("STARTED"),
                "returned_subjects": subjects_with("RETURNED"),
                "started_returned_subjects": [
                    s["subject_ref"] for s in subject_list
                    if "STARTED" in s["statuses"] and "RETURNED" in s["statuses"]
                ],
                "unsettled_subjects": [
                    s["subject_ref"] for s in subject_list
                    if "UNSETTLED" in s["statuses"]
                    or ("STARTED" in s["statuses"]
                        and not any(code in s["statuses"] for code in TERMINAL_STATUSES))
                ],
                "stopped_subjects": subjects_with("STOPPED"),
                "interrupted_subjects": subjects_with("INTERRUPTED"),
            }
            return summary

        tasks = build_summary("task")
        work_items = build_summary("work_item")
        invocations = build_summary("invocation")
        rounds = build_summary("round")

        # Task acceptance comes from explicit state events; a task is not
        # considered started until a task/work/invocation/round STARTED or real
        # invocation event exists for its task identity.
        started_task_ids = {
            item["task_id"] for item in events
            if item.get("task_id") and (
                item["status"] in ("STARTED", "RETURNED")
                or item["denominator"] in ("invocation", "round")
            )
        }
        accepted_task_ids = [
            subject["subject_ref"] for subject in tasks["subjects"]
            if "ACCEPTED" in subject["statuses"]
        ]
        tasks["accepted_subjects"] = accepted_task_ids
        tasks["accepted"] = len(accepted_task_ids)
        tasks["accepted_not_started"] = sorted(
            subject["subject_ref"] for subject in tasks["subjects"]
            if "ACCEPTED" in subject["statuses"]
            and (subject.get("task_id") or subject["subject_ref"]) not in started_task_ids
        )

        invoked_work_ids = {
            item["work_item_id"] for item in invocations["subjects"]
            if item.get("work_item_id")
        }
        invoked_work_subjects = {item["subject_ref"] for item in invocations["subjects"]}
        planned_work_ids = [
            subject["subject_ref"] for subject in work_items["subjects"]
            if "PLANNED" in subject["statuses"]
        ]
        work_items["planned_subjects"] = planned_work_ids
        work_items["planned"] = len(planned_work_ids)
        work_items["planned_not_started"] = sorted(
            subject["subject_ref"] for subject in work_items["subjects"]
            if "PLANNED" in subject["statuses"]
            and subject["subject_ref"] not in invoked_work_subjects
            and not any("STARTED" in s["statuses"] and s["subject_ref"] == subject["subject_ref"]
                        for s in work_items["subjects"])
            and (subject.get("work_item_id") or subject["subject_ref"]) not in invoked_work_ids
        )
        invocations["unstarted_invocation_subjects"] = [
            subject["subject_ref"] for subject in invocations["subjects"]
            if not any(code in subject["statuses"]
                       for code in ("STARTED", "RETURNED", "UNSETTLED", *TERMINAL_STATUSES))
        ]
        invocations["no_invocation_for_unstarted"] = not invocations["unstarted_invocation_subjects"]

        result = {
            "schema_version": "minari.failure-denominators/1",
            "run_id": run_id,
            "store_id": self.store.store_id,
            "tasks": tasks,
            "work_items": work_items,
            "invocations": invocations,
            "rounds": rounds,
            "denominators": {
                "task": tasks, "work_item": work_items,
                "invocation": invocations, "round": rounds,
            },
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }
        return result
