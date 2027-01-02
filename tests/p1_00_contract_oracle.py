"""P1-00 executable contract-vector oracle (development evidence only).

This module interprets the frozen B.1-B.6 vectors and evaluates their accepted
/rejected branches.  It is intentionally kept under ``tests/`` and is **not**
the production A6 verifier or consumer: P5-01 owns ``build_a6``/``verify_a6``/
``consume_a6`` and the real Runtime/Store/Lineage integration.  No network,
model, credential, or persistent production store is touched here.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import re
from typing import Any, Mapping

from data_factory import node_export
from data_factory.common.schema import canonical, digest
from data_factory.lineage_registry import EDGE_KINDS as LINEAGE_EDGE_KINDS
from data_factory.lineage_registry import ANCHOR_KINDS as LINEAGE_ANCHOR_KINDS
from data_factory.lineage_registry import GROUP_BASIS_VERSION


HEX64 = re.compile(r"^[a-f0-9]{64}$")
SPLITS = ("train", "validation", "test")
ORIGINS = ("autonomous_model", "deterministic_runtime", "fixed_template_control",
           "scripted_or_mock", "human_filled", "unknown")
TARGETS = ("autonomous_decomposition", "requirement_recognition",
           "formalization", "contract_construction")
EVIDENCE_KINDS = (
    "request", "raw_response", "adapted_output", "state_event", "check",
    "admission", "diff", "cache_event", "attribution", "eligibility",
    "measurement",
)
DERIVED_EVIDENCE_KINDS = (
    "adapted_output", "state_event", "admission", "diff", "attribution",
    "eligibility", "measurement",
)
PRODUCER_KINDS = ("runtime", "export_adapter", "verifier", "lineage_registry",
                  "store", "teacher_harness", "external_adapter")
USAGE_CLASSES = ("internal", "benchmark_only", "reserved", "quarantine", "unknown")
ADMISSION_SCOPES = ("runtime_use", "isolated_audit", "review_only", "formal_training")
ADMISSION_STATUSES = ("accepted", "isolated", "rejected", "insufficient", "not_admitted")
FAILURE_STATUSES = ("STARTED", "RETURNED", "UNSETTLED", "PASS", "FAIL", "UNKNOWN",
                    "NOT_RUN", "STOPPED", "INTERRUPTED")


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


def _commit_ref_errors(refs: list[str], context: Mapping[str, Any] | None, *,
                       causal: bool = False) -> list[str]:
    context = context or {}
    committed = context.get("committed") or {}
    if not committed:
        return []
    errors: list[str] = []
    current_seq = context.get("current_seq")
    envelope_ref = context.get("envelope_ref")
    for ref in refs:
        if causal and envelope_ref is not None and ref == envelope_ref:
            _branch(errors, f"self_reference:{ref}")
            continue
        if ref not in committed:
            _branch(errors, f"future_or_unknown_reference:{ref}")
            continue
        seq = committed[ref]
        if current_seq is not None and isinstance(seq, int) and seq > current_seq:
            _branch(errors, f"future_reference:{ref}")
    if causal and envelope_ref in committed:
        edges = {key: list(value) for key, value in (context.get("causal_edges") or {}).items()}
        edges[envelope_ref] = list(refs)
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(node: str) -> bool:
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
            _branch(errors, "causal_cycle")
    return errors


# ---------------------------------------------------------------------------
# B.1 evidence envelope / failure audit
# ---------------------------------------------------------------------------

def validate_evidence(envelope: Mapping[str, Any], context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(envelope, (
        "schema_version", "kind", "binding", "producer", "source", "lineage",
        "payload", "evidence_refs", "causal_refs", "training_use", "admission",
        "measurement", "training_eligible", "production_enabled", "formal_export",
    ))
    if errors:
        return sorted(set(errors))
    if envelope["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS["evidence"]:
        _branch(errors, "unsupported_evidence_version")
    if envelope["kind"] not in EVIDENCE_KINDS:
        _branch(errors, "unknown_evidence_kind")
    for flag in ("training_eligible", "production_enabled", "formal_export"):
        if envelope.get(flag) is not False:
            _branch(errors, f"boundary_violation:{flag}")
    if not isinstance(envelope["payload"], Mapping) or not envelope["payload"]:
        _branch(errors, "payload_must_be_nonempty_object")
    if not _string_list(envelope["evidence_refs"], sorted_unique=True):
        _branch(errors, "invalid_evidence_refs")
    if not _string_list(envelope["causal_refs"]):
        _branch(errors, "invalid_causal_refs")
    elif len(set(envelope["causal_refs"])) != len(envelope["causal_refs"]):
        _branch(errors, "duplicate_causal_ref")

    binding = envelope["binding"]
    errors.extend(_closed(binding, ("identity_status",), (
        "source_store_id", "run_id", "task_id", "node_id", "graph_revision",
        "node_version", "work_item_id", "request_id", "round", "attempt",
        "invocation_id", "candidate_id", "action_ref", "session_id",
        "session_turn_id", "repository_snapshot_ref", "session_absence_reason",
        "missing_identity_reasons",
    )))
    if isinstance(binding, Mapping):
        status = binding.get("identity_status")
        if status not in ("assigned", "unstarted", "external_candidate"):
            _branch(errors, "invalid_identity_status")
        assigned_fields = ("source_store_id", "run_id", "task_id", "node_id",
                           "graph_revision", "node_version")
        production_fields = ("node_id", "graph_revision", "node_version", "work_item_id",
                             "request_id", "round", "attempt", "invocation_id",
                             "candidate_id", "action_ref")
        if status == "assigned":
            for key in assigned_fields[:3]:
                if not _nonempty(binding.get(key)):
                    _branch(errors, f"missing_identity:{key}")
            if not _nonempty(binding.get("node_id")):
                _branch(errors, "missing_identity:node_id")
            for key in ("graph_revision", "node_version"):
                if not _nonneg_int(binding.get(key)):
                    _branch(errors, f"missing_identity:{key}")
            if binding.get("missing_identity_reasons") not in (None, []):
                _branch(errors, "assigned_identity_has_missing_reasons")
        else:
            if not _string_list(binding.get("missing_identity_reasons"), nonempty=True):
                _branch(errors, "missing_identity_reasons_required")
            for key in production_fields:
                if binding.get(key) is not None:
                    _branch(errors, f"unproduced_identity_forbidden:{key}")
            present_task = [key for key in ("source_store_id", "run_id", "task_id")
                            if binding.get(key) is not None]
            if present_task and len(present_task) != 3:
                _branch(errors, "partial_task_identity_forbidden")
        for key in ("source_store_id", "run_id", "task_id", "node_id", "work_item_id",
                    "request_id", "invocation_id", "candidate_id", "action_ref",
                    "session_id", "session_turn_id", "repository_snapshot_ref"):
            if binding.get(key) is not None and not _nonempty(binding.get(key)):
                _branch(errors, f"invalid_binding_field:{key}")
        for key in ("round", "attempt"):
            if binding.get(key) is not None and not _pos_int(binding.get(key)):
                _branch(errors, f"invalid_binding_field:{key}")
        session_keys = ("session_id", "session_turn_id", "repository_snapshot_ref")
        session_present = [key for key in session_keys if binding.get(key) is not None]
        if session_present and len(session_present) != 3:
            _branch(errors, "partial_session_identity_forbidden")
        if len(session_present) == 3:
            if binding.get("session_absence_reason") is not None:
                _branch(errors, "session_absence_reason_with_session")
        else:
            if not _nonempty(binding.get("session_absence_reason")):
                _branch(errors, "session_absence_reason_required")

    producer = envelope["producer"]
    errors.extend(_closed(producer, ("kind", "id", "version", "authority_ref")))
    if isinstance(producer, Mapping):
        if producer.get("kind") not in PRODUCER_KINDS:
            _branch(errors, "invalid_producer_kind")
        for key in ("id", "version", "authority_ref"):
            if not _nonempty(producer.get(key)):
                _branch(errors, f"invalid_producer_field:{key}")

    source = envelope["source"]
    errors.extend(_closed(source, (
        "source_refs", "source_snapshot_refs", "permission_ref", "as_of_ref",
    ), ("inheritance_ref", "input_refs")))
    if isinstance(source, Mapping):
        if not _string_list(source.get("source_refs"), nonempty=True, sorted_unique=True):
            _branch(errors, "invalid_source_refs")
        if not _string_list(source.get("source_snapshot_refs"), nonempty=True,
                            sorted_unique=True):
            _branch(errors, "invalid_source_snapshot_refs")
        for key in ("permission_ref", "as_of_ref"):
            if not _nonempty(source.get(key)):
                _branch(errors, f"invalid_source_field:{key}")
        if "input_refs" in source and not _string_list(
                source.get("input_refs"), nonempty=True, sorted_unique=True):
            _branch(errors, "invalid_input_refs")
        if envelope.get("kind") in DERIVED_EVIDENCE_KINDS:
            if not _nonempty(source.get("inheritance_ref")):
                _branch(errors, "derived_requires_inheritance_ref")
            if not _string_list(source.get("input_refs"), nonempty=True,
                                sorted_unique=True):
                _branch(errors, "derived_requires_input_refs")
    if (isinstance(envelope.get("binding"), Mapping)
            and envelope["binding"].get("identity_status") in ("unstarted", "external_candidate")):
        accepted_task = all(_nonempty(envelope["binding"].get(key))
                            for key in ("source_store_id", "run_id", "task_id"))
        registered_source = isinstance(source, Mapping) and _string_list(
            source.get("source_refs"), nonempty=True)
        if not accepted_task and not registered_source:
            _branch(errors, "unstarted_requires_registered_source_or_task")

    lineage = envelope["lineage"]
    errors.extend(_closed(lineage, ("status", "usage_class", "reason_codes"), (
        "registry_snapshot_ref", "component_id", "group_id", "group_basis_ref",
        "split_policy_ref", "group_split",
    )))
    if isinstance(lineage, Mapping):
        if lineage.get("status") not in ("verified", "unverified", "conflict"):
            _branch(errors, "invalid_lineage_status")
        if lineage.get("usage_class") not in USAGE_CLASSES:
            _branch(errors, "invalid_usage_class")
        if not _string_list(lineage.get("reason_codes"), sorted_unique=True):
            _branch(errors, "invalid_lineage_reason_codes")
        elif lineage.get("status") != "verified" and not lineage["reason_codes"]:
            _branch(errors, "unverified_lineage_requires_reason")
        split = lineage.get("group_split")
        if split is not None and split not in SPLITS:
            _branch(errors, "invalid_group_split")
        if lineage.get("usage_class") != "internal" and split == "train":
            _branch(errors, "non_internal_usage_train_forbidden")
        if split in ("validation", "test") and lineage.get("status") != "verified":
            _branch(errors, "unverified_evaluation_group")

    errors.extend(_commit_ref_errors(list(envelope["evidence_refs"]), context))
    errors.extend(_commit_ref_errors(list(envelope["causal_refs"]), context, causal=True))

    training_use = envelope["training_use"]
    errors.extend(_closed(training_use, (
        "origin_class", "target_ids", "eligibility_refs", "reason_codes",
    )))
    if isinstance(training_use, Mapping):
        if training_use.get("origin_class") not in ORIGINS:
            _branch(errors, "invalid_origin_class")
        for key in ("target_ids", "eligibility_refs", "reason_codes"):
            if not _string_list(training_use.get(key), sorted_unique=True):
                _branch(errors, f"invalid_training_use:{key}")
        targets = training_use.get("target_ids") or []
        elig = training_use.get("eligibility_refs") or []
        if bool(targets) != bool(elig):
            _branch(errors, "training_targets_and_eligibility_mismatch")
        if training_use.get("origin_class") != "autonomous_model" and targets:
            _branch(errors, "ineligible_origin_training_use")

    admission = envelope["admission"]
    errors.extend(_closed(admission, ("scope", "status", "reason_codes"), ("decision_ref",)))
    if isinstance(admission, Mapping):
        if admission.get("scope") not in ADMISSION_SCOPES:
            _branch(errors, "invalid_admission_scope")
        if admission.get("status") not in ADMISSION_STATUSES:
            _branch(errors, "invalid_admission_status")
        if not _string_list(admission.get("reason_codes"), sorted_unique=True):
            _branch(errors, "invalid_admission_reason_codes")
        if admission.get("scope") == "formal_training":
            if admission.get("status") != "not_admitted":
                _branch(errors, "formal_training_not_admitted")
            if not admission.get("reason_codes"):
                _branch(errors, "formal_denial_requires_reason")
        if admission.get("status") == "accepted" and not _nonempty(
                admission.get("decision_ref")):
            _branch(errors, "accepted_requires_decision_ref")

    measurement = envelope["measurement"]
    errors.extend(_closed(measurement, ("status", "measurement_refs"), ("missing_reason",)))
    if isinstance(measurement, Mapping):
        if measurement.get("status") not in ("MEASURED", "UNKNOWN", "NOT_RUN",
                                             "NOT_APPLICABLE"):
            _branch(errors, "invalid_measurement_status")
        refs = measurement.get("measurement_refs")
        if not _string_list(refs, sorted_unique=True):
            _branch(errors, "invalid_measurement_refs")
        elif refs:
            if measurement.get("missing_reason") is not None:
                _branch(errors, "missing_reason_with_measurement_refs")
        else:
            if not _nonempty(measurement.get("missing_reason")):
                _branch(errors, "empty_measurement_requires_missing_reason")
        if measurement.get("status") == "MEASURED" and not refs:
            _branch(errors, "measured_requires_measurement_ref")
    return sorted(set(errors))


def validate_failure_event(event: Mapping[str, Any],
                           context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(event, (
        "schema_version", "subject_ref", "event_seq", "stage", "status", "category",
        "reason_code",
    ), ("predecessor_ref", "execution_ref", "diagnostic_ref", "attribution_ref"))
    if errors:
        return sorted(set(errors))
    if event["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS["failure_event"]:
        _branch(errors, "unsupported_failure_event_version")
    for key in ("subject_ref", "stage", "category", "reason_code"):
        if not _nonempty(event.get(key)):
            _branch(errors, f"invalid_failure_field:{key}")
    if not _pos_int(event.get("event_seq")):
        _branch(errors, "invalid_event_seq")
    if event.get("status") not in FAILURE_STATUSES:
        _branch(errors, "invalid_failure_status")
    pred = event.get("predecessor_ref")
    if pred is not None:
        if not _nonempty(pred):
            _branch(errors, "invalid_predecessor_ref")
        elif context and "events" in context:
            prior = (context["events"] or {}).get(pred)
            if not isinstance(prior, Mapping):
                _branch(errors, "unknown_predecessor_ref")
            elif prior.get("subject_ref") != event.get("subject_ref"):
                _branch(errors, "predecessor_subject_mismatch")
            elif not (_pos_int(prior.get("event_seq"))
                      and prior["event_seq"] < event.get("event_seq")):
                _branch(errors, "predecessor_not_earlier")
    return sorted(set(errors))


def validate_failure_pair(pair: Mapping[str, Any],
                          context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(pair, (
        "schema_version", "pass_ref", "fail_ref", "task_id", "node_or_duty_ref",
        "component_id", "comparison_basis_ref", "temporal_relation", "review_ref",
        "training_eligible",
    ))
    if errors:
        return sorted(set(errors))
    if pair["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS["failure_pair"]:
        _branch(errors, "unsupported_failure_pair_version")
    for key in ("pass_ref", "fail_ref", "task_id", "node_or_duty_ref", "component_id",
                "comparison_basis_ref", "temporal_relation", "review_ref"):
        if not _nonempty(pair.get(key)):
            _branch(errors, f"invalid_pair_field:{key}")
    if pair.get("pass_ref") == pair.get("fail_ref"):
        _branch(errors, "pair_refs_must_differ")
    if pair.get("training_eligible") is not False:
        _branch(errors, "pair_training_eligible_must_be_false")
    if context and "events" in context:
        events = context["events"]
        passed = events.get(pair.get("pass_ref"))
        failed = events.get(pair.get("fail_ref"))
        if not isinstance(passed, Mapping) or passed.get("status") != "PASS":
            _branch(errors, "pair_pass_ref_not_pass")
        if not isinstance(failed, Mapping) or failed.get("status") != "FAIL":
            _branch(errors, "pair_fail_ref_not_fail")
    for flag in ("same_task", "same_family", "same_visibility", "same_checker",
                 "same_budget_permissions"):
        if context and context.get(flag) is False:
            _branch(errors, f"pair_comparison_mismatch:{flag}")
    return sorted(set(errors))


def replay_business_index(entries: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Minimal in-memory model of the stable business-key readback contract."""
    seen: dict[str, Any] = {}
    order: list[str] = []
    for entry in entries:
        if not isinstance(entry, Mapping) or not _nonempty(entry.get("key")):
            return {"accepted": False, "error": "invalid_business_key", "readback": None}
        if "payload" not in entry:
            return {"accepted": False, "error": "missing_payload", "readback": None}
        key = entry["key"]
        payload = entry["payload"]
        if key in seen:
            if digest(seen[key]) != digest(payload):
                return {"accepted": False, "error": "IDEMPOTENCY_CONFLICT", "readback": None}
        else:
            seen[key] = deepcopy(payload)
            order.append(key)
    last_key = order[-1] if order else None
    return {
        "accepted": True,
        "keys": order,
        "readback": deepcopy(seen.get(last_key)) if last_key is not None else None,
        "readback_digest": digest(seen[last_key]) if last_key is not None else None,
        "error": None,
    }


# ---------------------------------------------------------------------------
# B.2 Session, turn and semantic cache
# ---------------------------------------------------------------------------

def _validate_repository_snapshot(snapshot: Any, *, repository_id: str | None = None) -> list[str]:
    errors = _closed(snapshot, (
        "repository_id", "revision_id", "tree_digest", "parents", "authority_ref",
    ), ("worktree_overlay_ref",))
    if errors:
        return sorted(set(errors))
    for key in ("repository_id", "revision_id", "tree_digest", "authority_ref"):
        if not _nonempty(snapshot.get(key)):
            _branch(errors, f"invalid_snapshot_field:{key}")
    if repository_id is not None and snapshot.get("repository_id") != repository_id:
        _branch(errors, "snapshot_repository_mismatch")
    if not _string_list(snapshot.get("parents")):
        _branch(errors, "invalid_snapshot_parents")
    if "worktree_overlay_ref" in snapshot and not _nonempty(
            snapshot.get("worktree_overlay_ref")):
        _branch(errors, "invalid_worktree_overlay_ref")
    return sorted(set(errors))


def validate_session(session: Mapping[str, Any],
                     context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(session, (
        "schema_version", "session_id", "repository_id", "workspace_binding_ref",
        "initial_snapshot_ref", "created_event_ref",
    ))
    if errors:
        return sorted(set(errors))
    if session["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS["session"]:
        _branch(errors, "unsupported_session_version")
    for key in ("session_id", "repository_id", "workspace_binding_ref",
                "initial_snapshot_ref", "created_event_ref"):
        if not _nonempty(session.get(key)):
            _branch(errors, f"invalid_session_field:{key}")
    if context is not None:
        if context.get("runtime_issuer") != "runtime":
            _branch(errors, "session_not_issued_by_runtime")
        if session.get("session_id") not in set(context.get("issued_session_ids") or []):
            _branch(errors, "unissued_session_id")
        snapshot = context.get("initial_snapshot")
        if snapshot is not None:
            errors.extend(_validate_repository_snapshot(
                snapshot, repository_id=session.get("repository_id")))
            if digest(snapshot) != session.get("initial_snapshot_ref"):
                _branch(errors, "initial_snapshot_ref_mismatch")
    return sorted(set(errors))


def validate_session_turn(turn: Mapping[str, Any],
                          context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(turn, (
        "schema_version", "session_id", "turn_id", "turn_seq", "expected_head_ref",
        "request_ref", "task_binding", "repository_input_snapshot_ref",
        "inheritance_ref", "accepted_event_ref",
    ), ("previous_turn_ref",))
    if errors:
        return sorted(set(errors))
    if turn["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS["session_turn"]:
        _branch(errors, "unsupported_session_turn_version")
    for key in ("session_id", "turn_id", "expected_head_ref", "request_ref",
                "repository_input_snapshot_ref", "inheritance_ref",
                "accepted_event_ref"):
        if not _nonempty(turn.get(key)):
            _branch(errors, f"invalid_turn_field:{key}")
    if not _pos_int(turn.get("turn_seq")):
        _branch(errors, "invalid_turn_seq")
    binding = turn.get("task_binding")
    errors.extend(_closed(binding, ("source_store_id", "run_id", "task_id")))
    if isinstance(binding, Mapping):
        for key in ("source_store_id", "run_id", "task_id"):
            if not _nonempty(binding.get(key)):
                _branch(errors, f"invalid_task_binding:{key}")
    prev = turn.get("previous_turn_ref")
    if turn.get("turn_seq") == 1:
        if prev is not None:
            _branch(errors, "first_turn_predecessor_forbidden")
    else:
        if not _nonempty(prev):
            _branch(errors, "subsequent_turn_requires_predecessor")
    if context is not None:
        if context.get("current_head_ref") != turn.get("expected_head_ref"):
            _branch(errors, "expected_head_ref_mismatch")
        if context.get("repository_id") is not None and isinstance(context.get("snapshot"), Mapping):
            errors.extend(_validate_repository_snapshot(
                context["snapshot"], repository_id=context["repository_id"]))
            if digest(context["snapshot"]) != turn.get("repository_input_snapshot_ref"):
                _branch(errors, "turn_snapshot_ref_mismatch")
        previous = context.get("previous_turn")
        if previous is not None:
            if prev != previous.get("turn_id"):
                _branch(errors, "turn_predecessor_mismatch")
            if turn.get("turn_seq") != previous.get("turn_seq", 0) + 1:
                _branch(errors, "turn_seq_not_contiguous")
            if turn.get("expected_head_ref") != previous.get("accepted_event_ref"):
                _branch(errors, "turn_head_not_previous_acceptance")
        elif prev is not None:
            _branch(errors, "unknown_previous_turn")
        if context.get("accepted_task_binding") is not None and binding != context["accepted_task_binding"]:
            _branch(errors, "turn_task_binding_mismatch")
    return sorted(set(errors))


def validate_cache_event(event: Mapping[str, Any],
                         context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(event, (
        "schema_version", "session_id", "turn_id", "task_binding", "node_binding",
        "kind", "key_basis_ref", "event_seq", "validation_refs", "authority_ref",
        "reason_codes",
    ), ("previous_entry_ref", "entry_ref"))
    if errors:
        return sorted(set(errors))
    if event["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS["semantic_cache_event"]:
        _branch(errors, "unsupported_cache_event_version")
    for key in ("session_id", "turn_id", "key_basis_ref", "authority_ref"):
        if not _nonempty(event.get(key)):
            _branch(errors, f"invalid_cache_field:{key}")
    if not _pos_int(event.get("event_seq")):
        _branch(errors, "invalid_cache_event_seq")
    errors.extend(_closed(event.get("task_binding"),
                          ("source_store_id", "run_id", "task_id")))
    if not isinstance(event.get("node_binding"), Mapping) or not event["node_binding"]:
        _branch(errors, "invalid_node_binding")
    if event.get("kind") not in ("HIT", "MISS", "INVALIDATE", "UPDATE"):
        _branch(errors, "invalid_cache_kind")
    if not _string_list(event.get("validation_refs"), sorted_unique=True):
        _branch(errors, "invalid_cache_validation_refs")
    if not _string_list(event.get("reason_codes"), sorted_unique=True):
        _branch(errors, "invalid_cache_reason_codes")
    kind = event.get("kind")
    if kind == "HIT":
        if not _nonempty(event.get("entry_ref")):
            _branch(errors, "cache_hit_requires_entry_ref")
        if not event.get("validation_refs"):
            _branch(errors, "cache_hit_requires_validation")
    elif kind == "MISS":
        if event.get("entry_ref") is not None:
            _branch(errors, "cache_miss_entry_ref_forbidden")
    elif kind == "INVALIDATE":
        if not _nonempty(event.get("previous_entry_ref")):
            _branch(errors, "cache_invalidate_requires_previous_entry")
        if event.get("entry_ref") is not None:
            _branch(errors, "cache_invalidate_entry_ref_forbidden")
        if not event.get("reason_codes"):
            _branch(errors, "cache_invalidate_requires_reason")
    elif kind == "UPDATE":
        if not _nonempty(event.get("entry_ref")) or not _nonempty(
                event.get("previous_entry_ref")):
            _branch(errors, "cache_update_requires_entry_and_previous")
        if not event.get("validation_refs"):
            _branch(errors, "cache_update_requires_validation")
        if not event.get("reason_codes"):
            _branch(errors, "cache_update_requires_reason")
    if context is not None:
        if event.get("session_id") != context.get("session_id"):
            _branch(errors, "cache_session_mismatch")
        if event.get("turn_id") != context.get("turn_id"):
            _branch(errors, "cache_turn_mismatch")
        if context.get("current_authority_ref") != event.get("authority_ref"):
            _branch(errors, "cache_authority_mismatch")
        if event.get("authority_ref") in set(context.get("revoked_authority_refs") or []):
            _branch(errors, "cache_authority_revoked")
        if context.get("previous_seq") is not None and not (
                isinstance(context["previous_seq"], int)
                and event.get("event_seq") > context["previous_seq"]):
            _branch(errors, "cache_event_seq_not_increasing")
        if kind == "HIT":
            if context.get("snapshot_matches") is False:
                _branch(errors, "cache_hit_stale_snapshot")
            if context.get("bcs_version_matches") is False:
                _branch(errors, "cache_hit_stale_bcs")
    return sorted(set(errors))


# ---------------------------------------------------------------------------
# B.3 A6 target rows, exclusions, bundle and scoped readback
# ---------------------------------------------------------------------------

_LEAK_KEYS = {
    "oracle", "oracle_ref", "holdout", "holdout_ref", "mutation_plan",
    "mutation_plan_ref", "license", "license_ref", "audit", "audit_ref",
    "validator", "validator_ref", "permission", "permission_ref", "expected",
    "expected_answer", "hidden_oracle", "reference_answer", "answer_key",
}


def _leak_errors(value: Any, forbidden_tokens: list[str] | tuple[str, ...] = ()) -> list[str]:
    errors: list[str] = []

    def walk(item: Any) -> None:
        if isinstance(item, Mapping):
            for key, child in item.items():
                if str(key).lower() in _LEAK_KEYS:
                    _branch(errors, f"model_visible_leak:{key}")
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)
        elif isinstance(item, str):
            for token in forbidden_tokens:
                if token and token in item:
                    _branch(errors, "model_visible_forbidden_token")

    walk(value)
    return errors


def _validate_group_basis(basis: Any, *, require_anchor: bool) -> list[str]:
    errors = _closed(basis, (
        "basis_version", "anchors", "lineage_edges", "basis_complete", "languages",
    ), ("reason_codes",))
    if errors:
        return sorted(set(errors))
    if basis.get("basis_version") != GROUP_BASIS_VERSION:
        _branch(errors, "unsupported_group_basis_version")
    anchors = basis.get("anchors")
    edges = basis.get("lineage_edges")
    if not isinstance(anchors, list):
        _branch(errors, "invalid_group_anchors")
        anchors = []
    if not isinstance(edges, list):
        _branch(errors, "invalid_group_edges")
        edges = []
    anchor_keys = set()
    for anchor in anchors:
        errs = _closed(anchor, ("kind", "ref", "evidence_ref"), ("snapshot_ref",))
        if errs:
            errors.extend(errs)
            continue
        if anchor.get("kind") not in LINEAGE_ANCHOR_KINDS:
            _branch(errors, "invalid_group_anchor_kind")
        for key in ("ref", "evidence_ref"):
            if not _nonempty(anchor.get(key)):
                _branch(errors, f"invalid_group_anchor:{key}")
        if "snapshot_ref" in anchor and not _nonempty(anchor.get("snapshot_ref")):
            _branch(errors, "invalid_group_anchor:snapshot_ref")
        anchor_keys.add(canonical(anchor))
    if len(anchor_keys) != len(anchors):
        _branch(errors, "duplicate_group_anchor")
    edge_keys = set()
    for edge in edges:
        errs = _closed(edge, ("kind", "from_ref", "to_ref", "evidence_ref"))
        if errs:
            errors.extend(errs)
            continue
        if edge.get("kind") not in LINEAGE_EDGE_KINDS:
            _branch(errors, "invalid_group_edge_kind")
        for key in ("from_ref", "to_ref", "evidence_ref"):
            if not _nonempty(edge.get(key)):
                _branch(errors, f"invalid_group_edge:{key}")
        edge_keys.add(canonical(edge))
    if len(edge_keys) != len(edges):
        _branch(errors, "duplicate_group_edge")
    if type(basis.get("basis_complete")) is not bool:
        _branch(errors, "invalid_basis_complete")
    if basis.get("basis_complete") is False:
        if not _string_list(basis.get("reason_codes"), nonempty=True, sorted_unique=True):
            _branch(errors, "incomplete_basis_requires_reason")
    elif "reason_codes" in basis and not _string_list(
            basis.get("reason_codes"), sorted_unique=True):
        _branch(errors, "invalid_group_basis_reason_codes")
    if not _string_list(basis.get("languages"), sorted_unique=True):
        _branch(errors, "invalid_group_languages")
    if require_anchor and not anchors and not edges:
        _branch(errors, "row_requires_trusted_group_anchor")
    return sorted(set(errors))


def _validate_source_inheritance(inh: Any) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    facts = {"restricted": False, "verified": False, "bitmap_reason": []}
    if not isinstance(inh, Mapping):
        return ["source_inheritance_not_object"], facts
    status = inh.get("status")
    if status == "verified":
        errors.extend(_closed(inh, (
            "status", "inheritance_ref", "source_refs", "permission_ref",
            "source_metadata", "reserved_set_refs", "effective_gate",
        )))
        if errors:
            return sorted(set(errors)), facts
        facts["verified"] = True
        for key in ("inheritance_ref", "permission_ref"):
            if not _nonempty(inh.get(key)):
                _branch(errors, f"invalid_source_inheritance:{key}")
        source_refs = inh.get("source_refs")
        if not _string_list(source_refs, nonempty=True, sorted_unique=True):
            _branch(errors, "invalid_source_refs")
            source_refs = []
        metadata = inh.get("source_metadata")
        if not isinstance(metadata, list) or not metadata:
            _branch(errors, "missing_source_metadata")
            metadata = []
        seen_sources = []
        reserved_union: set[str] = set()
        for item in metadata:
            item_errors = _closed(item, (
                "source_ref", "source_kind", "source_snapshot_ref", "license_status",
                "license", "permissions", "contamination_status", "contamination_ref",
                "training_prohibited", "reserved_set_refs",
            ))
            if item_errors:
                errors.extend(item_errors)
                continue
            for key in ("source_ref", "source_kind", "source_snapshot_ref"):
                if not _nonempty(item.get(key)):
                    _branch(errors, f"invalid_source_metadata:{key}")
            seen_sources.append(item.get("source_ref"))
            license_status = item.get("license_status")
            if license_status not in ("recorded", "missing", "unknown"):
                _branch(errors, "invalid_license_status")
            if license_status == "recorded":
                if not _nonempty(item.get("license")):
                    _branch(errors, "recorded_license_requires_value")
            else:
                if item.get("license") is not None:
                    _branch(errors, "unrecorded_license_value_forbidden")
                facts["restricted"] = True
                facts["bitmap_reason"].append(f"license_{license_status}")
            permissions = item.get("permissions")
            if not _string_list(permissions, nonempty=True, sorted_unique=True):
                _branch(errors, "invalid_source_permissions")
                facts["restricted"] = True
            contam = item.get("contamination_status")
            if contam not in ("clear", "restricted", "unknown"):
                _branch(errors, "invalid_contamination_status")
            if contam in ("clear", "restricted"):
                if not _nonempty(item.get("contamination_ref")):
                    _branch(errors, "contamination_requires_ref")
            else:
                if item.get("contamination_ref") is not None:
                    _branch(errors, "unknown_contamination_ref_forbidden")
                facts["restricted"] = True
                facts["bitmap_reason"].append("contamination_unknown")
            if contam == "restricted":
                facts["restricted"] = True
                facts["bitmap_reason"].append("contamination_restricted")
            if type(item.get("training_prohibited")) is not bool:
                _branch(errors, "invalid_training_prohibited")
            if item.get("training_prohibited"):
                facts["restricted"] = True
                facts["bitmap_reason"].append("training_prohibited")
            item_reserved = item.get("reserved_set_refs")
            if not _string_list(item_reserved, sorted_unique=True):
                _branch(errors, "invalid_reserved_set_refs")
            else:
                reserved_union.update(item_reserved)
                if item_reserved:
                    facts["restricted"] = True
                    facts["bitmap_reason"].append("reserved_set")
        if sorted(set(seen_sources)) != sorted(set(source_refs)):
            _branch(errors, "source_metadata_coverage_mismatch")
        top_reserved = inh.get("reserved_set_refs")
        if not _string_list(top_reserved, sorted_unique=True):
            _branch(errors, "invalid_reserved_set_refs")
        elif set(top_reserved) != reserved_union:
            _branch(errors, "reserved_set_union_mismatch")
        gate = inh.get("effective_gate")
        errors.extend(_closed(gate, (
            "audit_read_allowed", "formal_training_allowed", "reason_codes",
        )))
        if isinstance(gate, Mapping):
            if type(gate.get("audit_read_allowed")) is not bool:
                _branch(errors, "invalid_audit_read_allowed")
            if gate.get("formal_training_allowed") is not False:
                _branch(errors, "formal_training_gate_must_be_false")
            if not _string_list(gate.get("reason_codes"), sorted_unique=True):
                _branch(errors, "invalid_effective_gate_reasons")
            elif facts["restricted"] and not gate.get("reason_codes"):
                _branch(errors, "restricted_source_requires_gate_reason")
    elif status == "denied_or_unverified":
        errors.extend(_closed(inh, ("status", "reason_codes", "receipt_ref")))
        if errors:
            return sorted(set(errors)), facts
        if not _string_list(inh.get("reason_codes"), nonempty=True, sorted_unique=True):
            _branch(errors, "denied_source_requires_reason")
        if not _nonempty(inh.get("receipt_ref")):
            _branch(errors, "denied_source_requires_receipt")
        facts["restricted"] = True
    else:
        _branch(errors, "invalid_source_inheritance_status")
    return sorted(set(errors)), facts


def _validate_validator_block(validator: Any, role: str) -> list[str]:
    errors = _closed(validator, ("kind", "verdict"), (
        "evidence_refs", "reason_code", "execution_ref", "diagnostic_refs",
        "request_id", "step_refs",
    ))
    if errors:
        return sorted(set(errors))
    expected_kind = node_export._SUPERVISION_CHECKS[role]
    if validator.get("kind") != expected_kind:
        _branch(errors, "validator_kind_mismatch")
    verdict = validator.get("verdict")
    if verdict not in ("PASS", "FAIL", "UNKNOWN", "NOT_RUN"):
        _branch(errors, "invalid_validator_verdict")
    evidence_refs = validator.get("evidence_refs")
    if verdict in ("PASS", "FAIL"):
        if not _string_list(evidence_refs, nonempty=True, sorted_unique=True):
            _branch(errors, "pass_fail_requires_evidence_refs")
        if validator.get("reason_code") is not None or validator.get("execution_ref") is not None:
            _branch(errors, "pass_fail_has_unexecuted_fields")
    elif verdict == "UNKNOWN":
        if not _nonempty(validator.get("reason_code")):
            _branch(errors, "unknown_requires_reason_code")
        if not _nonempty(validator.get("execution_ref")):
            _branch(errors, "unknown_requires_execution_ref")
        if evidence_refs not in (None, []):
            _branch(errors, "unknown_forbids_pass_fail_evidence_refs")
    elif verdict == "NOT_RUN":
        if not _nonempty(validator.get("reason_code")):
            _branch(errors, "not_run_requires_reason_code")
        if evidence_refs not in (None, []):
            _branch(errors, "not_run_forbids_check_evidence")
        if validator.get("execution_ref") is not None:
            _branch(errors, "not_run_forbids_execution_ref")
    if "diagnostic_refs" in validator and not _string_list(
            validator.get("diagnostic_refs"), sorted_unique=True):
        _branch(errors, "invalid_diagnostic_refs")
    if role == "L0":
        if not _nonempty(validator.get("request_id")):
            _branch(errors, "l0_validator_requires_request_id")
        if not _string_list(validator.get("step_refs"), sorted_unique=True):
            _branch(errors, "l0_validator_requires_step_refs")
    else:
        if validator.get("request_id") is not None or validator.get("step_refs") is not None:
            _branch(errors, "non_l0_validator_l0_fields_forbidden")
    return sorted(set(errors))


def _validate_loss_policy(policy: Any) -> list[str]:
    errors = _closed(policy, (
        "policy_version", "system_masked", "special_tokens_masked",
        "masked_segments", "supervised_segments", "loss_applicable",
    ))
    if errors:
        return sorted(set(errors))
    if not _nonempty(policy.get("policy_version")):
        _branch(errors, "invalid_loss_policy_version")
    if policy.get("system_masked") is not True or policy.get("special_tokens_masked") is not True:
        _branch(errors, "loss_policy_mask_flags")
    masked = policy.get("masked_segments")
    if not isinstance(masked, list) or set(masked) != set(node_export.A6_MASKED_SEGMENTS):
        _branch(errors, "invalid_masked_segments")
    if policy.get("supervised_segments") != []:
        _branch(errors, "supervised_segments_must_be_empty")
    if policy.get("loss_applicable") is not False:
        _branch(errors, "formal_loss_not_admitted")
    return sorted(set(errors))


def _validate_outcome(outcome: Any, row: Mapping[str, Any], *,
                      source_restricted: bool) -> list[str]:
    errors = _closed(outcome, ("label", "positive_candidate", "reason_codes", "scope"), (
        "task_outcome", "stop_reason_code", "stop_evidence_ref",
    ))
    if errors:
        return sorted(set(errors))
    label = outcome.get("label")
    if label not in node_export.A6_OUTCOME_LABELS:
        _branch(errors, "invalid_outcome_label")
    if type(outcome.get("positive_candidate")) is not bool:
        _branch(errors, "invalid_positive_candidate_flag")
    if not _string_list(outcome.get("reason_codes"), sorted_unique=True):
        _branch(errors, "invalid_outcome_reason_codes")
    if outcome.get("scope") not in ("role_action", "root_task"):
        _branch(errors, "invalid_outcome_scope")
    if "task_outcome" in outcome and outcome.get("task_outcome") not in (
            "PASS", "FAIL", "UNKNOWN", "NOT_APPLICABLE"):
        _branch(errors, "invalid_task_outcome_snapshot")

    validator = row.get("validator") if isinstance(row.get("validator"), Mapping) else {}
    verdict = validator.get("verdict")
    supervision = row.get("supervision") if isinstance(row.get("supervision"), Mapping) else {}
    eligible = supervision.get("eligible")
    origin = row.get("origin_class")
    group_basis = row.get("group_basis") if isinstance(row.get("group_basis"), Mapping) else {}
    role = row.get("role")
    row_kind = row.get("row_kind")
    positive = label == "positive_candidate"
    if positive != (outcome.get("positive_candidate") is True):
        _branch(errors, "positive_label_flag_mismatch")
    if positive != (eligible is True):
        _branch(errors, "positive_supervision_mismatch")
    if positive:
        reasons = []
        if outcome.get("scope") != "role_action":
            reasons.append("positive_scope")
        if outcome.get("reason_codes") != []:
            reasons.append("positive_reason_codes")
        if verdict != "PASS":
            reasons.append("positive_without_validator_pass")
        if origin != "autonomous_model":
            reasons.append("positive_non_autonomous_origin")
        if source_restricted:
            reasons.append("positive_source_restricted")
        if group_basis.get("basis_complete") is not True:
            reasons.append("positive_incomplete_group_basis")
        if role == "L1" and row_kind in ("l1_split", "l1_revision"):
            reasons.append("autonomous_decomposition_positive_forbidden")
        if supervision.get("target") != "output.raw":
            reasons.append("positive_supervision_target")
        for reason in reasons:
            _branch(errors, reason)
    else:
        if supervision and supervision.get("target") is not None:
            _branch(errors, "non_positive_supervision_target")
        if label == "negative_local_failure":
            if outcome.get("scope") != "role_action":
                _branch(errors, "negative_local_scope")
            if verdict != "FAIL":
                _branch(errors, "negative_local_without_fail")
            if not validator.get("evidence_refs"):
                _branch(errors, "negative_local_without_evidence")
            if not outcome.get("reason_codes"):
                _branch(errors, "negative_local_without_reason")
        elif label == "negative_task_failure":
            if outcome.get("scope") != "root_task":
                _branch(errors, "negative_task_scope")
            if verdict != "FAIL":
                _branch(errors, "negative_task_without_fail")
            if not validator.get("evidence_refs"):
                _branch(errors, "negative_task_without_evidence")
            if not outcome.get("reason_codes"):
                _branch(errors, "negative_task_without_reason")
        elif label == "quarantine":
            if not outcome.get("reason_codes"):
                _branch(errors, "quarantine_without_reason")
        elif label in ("stopped_budget", "stopped_no_progress", "stopped", "interrupted"):
            if verdict == "FAIL":
                _branch(errors, "stop_label_with_business_fail")
            if not _nonempty(outcome.get("stop_reason_code")):
                _branch(errors, "stop_label_requires_reason")
            if not _nonempty(outcome.get("stop_evidence_ref")):
                _branch(errors, "stop_label_requires_evidence")
        elif label == "unverified":
            if verdict == "FAIL":
                _branch(errors, "unverified_with_fail")
            if not outcome.get("reason_codes") and verdict != "NOT_RUN":
                _branch(errors, "unverified_requires_reason_or_not_run")
        elif label == "diagnostic_gap":
            if verdict == "FAIL":
                _branch(errors, "diagnostic_gap_with_fail")
            if not outcome.get("reason_codes"):
                _branch(errors, "diagnostic_gap_requires_reason")
        elif label == "unknown":
            if verdict == "FAIL":
                _branch(errors, "unknown_with_fail")
            if verdict != "UNKNOWN" and not outcome.get("reason_codes"):
                _branch(errors, "unknown_requires_unknown_or_reason")
    return sorted(set(errors))


def _validate_role_visible(row: Mapping[str, Any], context: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    visible = row["input"].get("visible")
    if not isinstance(visible, Mapping):
        return ["input_visible_not_object"]
    role = row.get("role")
    row_kind = row.get("row_kind")
    if role == "L1":
        allowed = {"requirements", "constraints", "scope", "inputs", "outputs",
                   "obligations", "contract", "feedback", "previous_refs",
                   "rollback_refs"}
        if not set(visible) <= allowed:
            _branch(errors, "l1_visible_unexpected_field")
        if row_kind in ("l1_split", "l1_direct"):
            required = {"requirements", "constraints", "scope", "inputs",
                        "outputs", "obligations"}
        else:
            required = {"contract", "feedback", "rollback_refs"}
        if not required <= set(visible):
            _branch(errors, "l1_visible_missing_field")
    elif role == "L2":
        allowed = {"goal", "applicable_obligations", "boundary", "dependencies",
                   "primitive_refs", "feedback", "local_results"}
        required = {"goal", "applicable_obligations", "boundary", "dependencies",
                    "primitive_refs"}
        if not set(visible) <= allowed or not required <= set(visible):
            _branch(errors, "l2_visible_contract_violation")
        mode = (row.get("l2") or {}).get("projection_mode")
        if mode == "recursive" and "local_results" not in visible:
            _branch(errors, "recursive_requires_local_results")
        if mode == "non_recursive" and "local_results" in visible:
            _branch(errors, "non_recursive_forbids_local_results")
    elif role == "L3":
        allowed = {"goal", "behavior", "boundary", "artifact_kind", "dependencies",
                   "local_checks", "implementation_contract", "feedback"}
        required = {"goal", "behavior", "boundary", "artifact_kind",
                    "dependencies", "local_checks"}
        if not set(visible) <= allowed or not required <= set(visible):
            _branch(errors, "l3_visible_contract_violation")
    elif role == "L0":
        allowed = {"question", "requested_fact", "lookup_status", "observation"}
        required = {"question", "requested_fact", "lookup_status"}
        if not set(visible) <= allowed or not required <= set(visible):
            _branch(errors, "l0_visible_contract_violation")
        lookup = visible.get("lookup_status")
        if lookup == "found":
            if "observation" not in visible:
                _branch(errors, "l0_found_requires_observation")
            if row["input"].get("tools"):
                _branch(errors, "l0_found_forbids_tools")
        else:
            if "observation" in visible:
                _branch(errors, "l0_nonfound_forbids_observation")
            if context.get("available_tools"):
                tools = row["input"].get("tools")
                if not isinstance(tools, list) or not tools or len(
                        {canonical(item) for item in tools}) != len(tools):
                    _branch(errors, "l0_pending_requires_unique_tools")
    return sorted(set(errors))


def _validate_role_object(row: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    role = row.get("role")
    row_kind = row.get("row_kind")
    present = [key for key in ("l0", "l1", "l2", "l3") if key in row]
    expected = role.lower() if isinstance(role, str) else None
    if present != [expected]:
        _branch(errors, "role_object_mismatch")
        return errors
    obj = row[expected]
    if role == "L0":
        errs = _closed(obj, (
            "request_id", "request_invocation_id", "action_seq", "request_ref",
            "step_refs", "response_id", "response_ref",
        ), ("wake_ref",))
        errors.extend(errs)
        if errs:
            return sorted(set(errors))
        for key in ("request_id", "request_invocation_id", "request_ref",
                    "response_id", "response_ref"):
            if not _nonempty(obj.get(key)):
                _branch(errors, f"invalid_l0_field:{key}")
        if not _pos_int(obj.get("action_seq")):
            _branch(errors, "invalid_l0_action_seq")
        if not _string_list(obj.get("step_refs"), sorted_unique=True):
            _branch(errors, "invalid_l0_step_refs")
        if obj.get("wake_ref") is not None and not _nonempty(obj.get("wake_ref")):
            _branch(errors, "invalid_l0_wake_ref")
        if obj.get("request_id") != (row.get("validator") or {}).get("request_id"):
            _branch(errors, "l0_validator_request_mismatch")
        if obj.get("step_refs") != (row.get("validator") or {}).get("step_refs"):
            _branch(errors, "l0_validator_steps_mismatch")
    elif role == "L1":
        errs = _closed(obj, (
            "entry", "projection_ref", "raw_decision_ref", "decision_receipt_ref",
            "decision_status",
        ), ("adapted_ref", "trigger_ref", "graph_before_ref", "graph_after_ref",
            "graph_diff_ref", "atomicity_ref"))
        errors.extend(errs)
        if errs:
            return sorted(set(errors))
        if obj.get("entry") not in ("initial_root", "revision"):
            _branch(errors, "invalid_l1_entry")
        for key in ("projection_ref", "raw_decision_ref", "decision_receipt_ref"):
            if not _nonempty(obj.get(key)):
                _branch(errors, f"invalid_l1_field:{key}")
        if obj.get("decision_status") not in ("accepted", "rejected", "waiting"):
            _branch(errors, "invalid_l1_decision_status")
        if row_kind in ("l1_split", "l1_direct"):
            if obj.get("entry") != "initial_root":
                _branch(errors, "l1_initial_entry_mismatch")
        elif row_kind == "l1_revision":
            if obj.get("entry") != "revision" or not _nonempty(obj.get("trigger_ref")):
                _branch(errors, "l1_revision_trigger_required")
        if obj.get("decision_status") == "accepted":
            if row_kind in ("l1_split", "l1_revision"):
                for key in ("graph_before_ref", "graph_after_ref", "graph_diff_ref"):
                    if not _nonempty(obj.get(key)):
                        _branch(errors, f"accepted_l1_requires:{key}")
                if obj.get("atomicity_ref") is not None:
                    _branch(errors, "l1_atomicity_ref_only_for_direct")
            elif row_kind == "l1_direct":
                if not _nonempty(obj.get("atomicity_ref")):
                    _branch(errors, "l1_direct_requires_atomicity_ref")
                for key in ("graph_before_ref", "graph_after_ref", "graph_diff_ref"):
                    if obj.get(key) is not None:
                        _branch(errors, f"l1_direct_forbids_success_field:{key}")
        else:
            for key in ("graph_before_ref", "graph_after_ref", "graph_diff_ref",
                        "atomicity_ref"):
                if obj.get(key) is not None:
                    _branch(errors, f"nonaccepted_l1_forbids_success_field:{key}")
    elif role == "L2":
        errors.extend(_closed(obj, (
            "projection_ref", "contract_ref", "projection_digest", "projection_mode",
        )))
        if any(code.startswith(("missing_field:", "unexpected_field:")) for code in errors):
            return sorted(set(errors))
        for key in ("projection_ref", "contract_ref"):
            if not _nonempty(obj.get(key)):
                _branch(errors, f"invalid_l2_field:{key}")
        if not _nonempty(obj.get("projection_digest")):
            _branch(errors, "invalid_l2_projection_digest")
        if obj.get("projection_mode") not in ("recursive", "non_recursive"):
            _branch(errors, "invalid_l2_projection_mode")
    elif role == "L3":
        errors.extend(_closed(obj, (
            "implementation_order_ref", "behavior_ref", "artifact_kind", "authority_ref",
            "read_scope", "write_scope",
        ), ("candidate_ref", "patch_refs", "artifact_refs", "revised_l2_ref")))
        if any(code.startswith(("missing_field:", "unexpected_field:")) for code in errors):
            return sorted(set(errors))
        for key in ("implementation_order_ref", "behavior_ref", "artifact_kind",
                    "authority_ref"):
            if not _nonempty(obj.get(key)):
                _branch(errors, f"invalid_l3_field:{key}")
        for key in ("read_scope", "write_scope"):
            if not _string_list(obj.get(key), sorted_unique=True):
                _branch(errors, f"invalid_l3_scope:{key}")
        if row_kind == "l3_implement":
            if not _nonempty(obj.get("candidate_ref")):
                _branch(errors, "l3_implement_requires_candidate_ref")
            patches = obj.get("patch_refs")
            artifacts = obj.get("artifact_refs")
            has_patch = _string_list(patches, nonempty=True, sorted_unique=True)
            has_artifact = _string_list(artifacts, nonempty=True, sorted_unique=True)
            if not has_patch and not has_artifact:
                _branch(errors, "l3_implement_requires_patch_or_artifact")
        elif row_kind == "l3_stop":
            if obj.get("candidate_ref") is not None:
                _branch(errors, "l3_stop_candidate_ref_forbidden")
            if obj.get("patch_refs") not in (None, []) or obj.get("artifact_refs") not in (None, []):
                _branch(errors, "l3_stop_outputs_forbidden")
        if "revised_l2_ref" in obj and row_kind == "l3_implement" and not _nonempty(
                obj.get("revised_l2_ref")):
            _branch(errors, "invalid_revised_l2_ref")
    return sorted(set(errors))


def _validate_audit(audit: Any) -> list[str]:
    errors = _closed(audit, (
        "request_ref", "response_ref", "source_registry_entry", "schema_digest",
        "permission_ref",
    ), (
        "request_digest", "response_digest", "source_registry_version", "model",
        "backend", "template", "template_version", "tokenizer", "tokenizer_version",
        "time", "release_receipt_ref", "license_ref", "oracle_ref", "audit_ref",
        "validator_ref", "notes",
    ))
    if errors:
        return sorted(set(errors))
    for key in ("request_ref", "response_ref", "source_registry_entry",
                "schema_digest", "permission_ref"):
        if not _nonempty(audit.get(key)):
            _branch(errors, f"invalid_audit_field:{key}")
    for key in ("request_digest", "response_digest"):
        if audit.get(key) is not None and not (isinstance(audit[key], str)
                                               and HEX64.fullmatch(audit[key])):
            _branch(errors, f"invalid_audit_digest:{key}")
    return sorted(set(errors))


def _history_for_node(row: Mapping[str, Any], context: Mapping[str, Any]) -> list[dict]:
    history = []
    for entry in context.get("history") or []:
        if not isinstance(entry, Mapping):
            continue
        if entry.get("node_id") not in (None, row.get("node_id")):
            continue
        if entry.get("run_id") not in (None, row.get("run_id")):
            continue
        if entry.get("root_task_id") not in (None, row.get("root_task_id")):
            continue
        history.append(dict(entry))
    return history


def _validate_feedback(row: Mapping[str, Any], context: Mapping[str, Any],
                       source_restricted: bool) -> list[str]:
    errors: list[str] = []
    role = row.get("role")
    row_kind = row.get("row_kind")
    feedback = row.get("feedback")
    history = _history_for_node(row, context)
    prior_l3 = [item for item in history if item.get("role") == "L3"]
    if role == "L0":
        if feedback is not None:
            _branch(errors, "l0_feedback_forbidden")
        return errors
    if role == "L1":
        required = row_kind == "l1_revision"
        forbidden = row_kind in ("l1_split", "l1_direct")
    elif role == "L2":
        round_no = row.get("round")
        required = isinstance(round_no, int) and round_no > 1
        forbidden = round_no == 1
    else:
        required = (feedback is not None or bool(prior_l3)
                    or context.get("prior_l3_candidate_ref") is not None)
        forbidden = not required
    if forbidden and feedback is not None:
        _branch(errors, "first_round_feedback_forbidden" if role != "L3"
               else "l3_direct_feedback_forbidden")
    if required and feedback is None:
        _branch(errors, "later_round_feedback_required")
    if feedback is None:
        return sorted(set(errors))
    errors.extend(_closed(feedback, ("predecessor_ref", "change_kind", "change_ref"),
                          ("feedback_ref",)))
    if any(code.startswith(("missing_field:", "unexpected_field:")) for code in errors):
        return sorted(set(errors))
    for key in ("predecessor_ref", "change_ref"):
        if not _nonempty(feedback.get(key)):
            _branch(errors, f"invalid_feedback_field:{key}")
    change_kind = feedback.get("change_kind")
    if change_kind not in node_export.A6_CHANGE_KINDS:
        _branch(errors, "feedback_kind_mismatch")
    if change_kind in node_export.A6_CHANGE_KINDS_REQUIRING_FEEDBACK:
        if not _nonempty(feedback.get("feedback_ref")):
            _branch(errors, "feedback_ref_required")
    elif feedback.get("feedback_ref") is not None:
        _branch(errors, "feedback_ref_forbidden_for_kind")
    if role == "L2" and isinstance(row.get("round"), int) and row["round"] > 1:
        prior = [item for item in history if item.get("role") == "L2"
                 and item.get("round") == row["round"] - 1]
        if context.get("history") is not None:
            if len(prior) != 1 or feedback.get("predecessor_ref") != prior[0].get("action_ref"):
                _branch(errors, "feedback_not_immediate_predecessor")
            elif prior[0].get("outcome") in ("rejected", "quarantined"):
                _branch(errors, "feedback_predecessor_not_accepted")
            elif change_kind in node_export.A6_CHANGE_KINDS_REQUIRING_FEEDBACK and (
                    feedback.get("feedback_ref") not in set(prior[0].get("validator_refs") or [])):
                _branch(errors, "feedback_ref_not_bound_to_predecessor")
    if role == "L1" and row_kind == "l1_revision" and context.get("history") is not None:
        prior = [item for item in history if item.get("role") == "L1"]
        if not prior or feedback.get("predecessor_ref") not in {
                item.get("action_ref") for item in prior}:
            _branch(errors, "l1_revision_predecessor_not_found")
    if role == "L3" and feedback is not None:
        prior_ref = context.get("prior_l3_candidate_ref")
        if prior_ref is None and prior_l3:
            prior_ref = prior_l3[-1].get("action_ref")
        if prior_ref is not None and feedback.get("predecessor_ref") != prior_ref:
            _branch(errors, "l3_feedback_predecessor_mismatch")
        revised = (row.get("l3") or {}).get("revised_l2_ref")
        if not _nonempty(revised):
            _branch(errors, "l3_reimplementation_requires_revised_l2_ref")
        latest = context.get("latest_l2_revision_ref")
        if latest is None and history:
            l2 = [item for item in history if item.get("role") == "L2"]
            if l2:
                latest = l2[-1].get("revision_ref") or l2[-1].get("validator_refs", [None])[0]
        if latest is not None and revised != latest:
            _branch(errors, "l3_feedback_not_latest_predecessor_l2")
        if not source_restricted and change_kind == "independent_failure" and context.get(
                "prior_l3_failed") is False:
            _branch(errors, "l3_independent_failure_without_prior_fail")
    return sorted(set(errors))


def validate_a6_row(row: Mapping[str, Any],
                    context: Mapping[str, Any] | None = None) -> list[str]:
    context = context or {}
    generic_required = (
        "schema_version", "record_kind", "export_id", "bundle_id", "run_id",
        "source_store_id", "root_task_id", "node_id", "graph_revision",
        "node_version", "work_item_id", "role", "row_kind", "round", "attempt",
        "invocation_id", "call_id", "candidate_id", "action_ref", "group_id",
        "group_split", "group_basis", "source_inheritance", "input", "output",
        "validator", "validator_refs", "evidence_refs", "origin_class",
        "supervision", "loss_policy", "outcome", "audit", "training_eligible",
        "production_enabled", "formal_export",
    )
    errors = _closed(row, generic_required, (
        "feedback", "null_reasons", "l0", "l1", "l2", "l3",
    ))
    if errors:
        return sorted(set(errors))
    if row.get("schema_version") != node_export.A6_ROLE_ROW_SCHEMA:
        _branch(errors, "a6_row_version_mismatch")
    if row.get("record_kind") != "row":
        _branch(errors, "row_record_kind_mismatch")
    for flag in ("training_eligible", "production_enabled", "formal_export"):
        if row.get(flag) is not False:
            _branch(errors, f"boundary_violation:{flag}")
    for key in ("bundle_id", "run_id", "source_store_id", "root_task_id", "node_id",
                "work_item_id", "invocation_id", "call_id", "action_ref", "group_id"):
        if not _nonempty(row.get(key)):
            _branch(errors, f"invalid_row_field:{key}")
    if context.get("bundle_id") is not None and row.get("bundle_id") != context["bundle_id"]:
        _branch(errors, "row_bundle_id_mismatch")
    for key in ("graph_revision", "node_version"):
        if not _nonneg_int(row.get(key)):
            _branch(errors, f"invalid_row_field:{key}")
    role = row.get("role")
    row_kind = row.get("row_kind")
    if role not in node_export.A6_ROLE_ACTIONS:
        _branch(errors, "invalid_role")
    elif row_kind not in node_export.A6_ROLE_ACTIONS[role]:
        _branch(errors, "invalid_role_row_kind")

    if role == "L0":
        if row.get("round") is not None or row.get("attempt") is not None:
            _branch(errors, "l0_round_attempt_must_be_null")
        expected_null = {
            "round": "l0_role_has_no_round", "attempt": "l0_role_has_no_attempt",
        }
        null_reasons = row.get("null_reasons")
        if not isinstance(null_reasons, Mapping):
            _branch(errors, "l0_null_reasons_required")
            null_reasons = {}
        elif (null_reasons.get("round") != expected_null["round"]
              or null_reasons.get("attempt") != expected_null["attempt"]):
            _branch(errors, "l0_null_reasons_mismatch")
        extra_null = set(null_reasons) - {"round", "attempt", "candidate_id"}
        if extra_null:
            _branch(errors, "unexpected_null_reason_field")
        if row.get("candidate_id") is None:
            if null_reasons.get("candidate_id") != "not_recorded":
                _branch(errors, "l0_missing_candidate_reason")
        elif not _nonempty(row.get("candidate_id")):
            _branch(errors, "invalid_candidate_id")
        elif "candidate_id" in null_reasons:
            _branch(errors, "candidate_reason_with_candidate")
    else:
        if "null_reasons" in row:
            _branch(errors, "non_l0_null_reasons_forbidden")
        if not _pos_int(row.get("round")) or not _pos_int(row.get("attempt")):
            _branch(errors, "role_round_attempt_must_be_positive")
        if not _nonempty(row.get("candidate_id")):
            _branch(errors, "model_action_requires_candidate_id")

    try:
        expected_id = node_export.a6_export_id(row)
        if row.get("export_id") != expected_id:
            _branch(errors, "export_id_mismatch")
    except ValueError:
        _branch(errors, "export_identity_unverifiable")

    group_split = row.get("group_split")
    if group_split not in SPLITS:
        _branch(errors, "invalid_group_split")
    group_errors = _validate_group_basis(row.get("group_basis"), require_anchor=True)
    errors.extend(group_errors)
    if not group_errors:
        try:
            if row.get("group_id") != node_export.a6_group_id(row["group_basis"]):
                _branch(errors, "group_id_mismatch")
        except ValueError:
            _branch(errors, "group_id_unverifiable")

    source_errors, source_facts = _validate_source_inheritance(row.get("source_inheritance"))
    errors.extend(source_errors)
    if isinstance(row.get("source_inheritance"), Mapping) and row["source_inheritance"].get(
            "status") == "verified" and not (
                row["source_inheritance"].get("effective_gate") or {}).get(
                    "audit_read_allowed"):
        _branch(errors, "row_requires_authorized_audit_readback")

    if not _string_list(row.get("validator_refs"), sorted_unique=True):
        _branch(errors, "invalid_validator_refs")
    if not _string_list(row.get("evidence_refs"), nonempty=True, sorted_unique=True):
        _branch(errors, "invalid_row_evidence_refs")

    input_block = row.get("input")
    input_errors = _closed(input_block, ("system", "visible", "tools"))
    errors.extend(input_errors)
    if not input_errors:
        if not isinstance(input_block.get("system"), str):
            _branch(errors, "input_system_not_string")
        if not isinstance(input_block.get("visible"), Mapping) or not input_block.get("visible"):
            _branch(errors, "input_visible_not_object")
        if not isinstance(input_block.get("tools"), list):
            _branch(errors, "input_tools_not_list")
        else:
            tool_keys = [canonical(item) for item in input_block["tools"]]
            if len(set(tool_keys)) != len(tool_keys):
                _branch(errors, "duplicate_tool_definition")
        leak_errors = _leak_errors(input_block, context.get("forbidden_tokens") or ())
        errors.extend(leak_errors)
        if not input_errors and not leak_errors:
            errors.extend(_validate_role_visible(row, context))

    output_block = row.get("output")
    output_errors = _closed(output_block, ("raw",), ("adapted",))
    errors.extend(output_errors)
    if not output_errors:
        raw = output_block.get("raw")
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            _branch(errors, "missing_output_raw")
        if "adapted" in output_block and output_block.get("adapted") is None:
            _branch(errors, "null_output_adapted")
        if "actual_raw" in context and canonical(output_block.get("raw")) != canonical(
                context["actual_raw"]):
            _branch(errors, "output_raw_mismatch")

    errors.extend(_validate_validator_block(row.get("validator"), role))
    if isinstance(row.get("validator"), Mapping):
        verdict = row["validator"].get("verdict")
        if role != "L0" and verdict in ("PASS", "FAIL") and not row.get("validator_refs"):
            _branch(errors, "pass_fail_requires_validator_refs")
    errors.extend(_validate_role_object(row))
    if role == "L2" and isinstance(row.get("l2"), Mapping):
        expected_digest = context.get("projection_digest")
        if expected_digest is None and isinstance((row.get("input") or {}).get("visible"), Mapping):
            expected_digest = digest(row["input"]["visible"])
        if row["l2"].get("projection_digest") != expected_digest:
            _branch(errors, "projection_digest_mismatch")

    origin = row.get("origin_class")
    if origin not in ORIGINS:
        _branch(errors, "invalid_origin_class")
    if context.get("actual_origin") is not None and context["actual_origin"] != origin:
        _branch(errors, "origin_mismatch")
    if context.get("external_source") is True and origin == "autonomous_model":
        _branch(errors, "external_source_cannot_claim_native_origin")

    supervision = row.get("supervision")
    sup_errors = _closed(supervision, ("eligible",), ("target",))
    errors.extend(sup_errors)
    if not sup_errors:
        if type(supervision.get("eligible")) is not bool:
            _branch(errors, "invalid_supervision_eligible")
        elif supervision["eligible"]:
            if supervision.get("target") != "output.raw":
                _branch(errors, "supervision_target_mismatch")
        elif supervision.get("target") is not None:
            _branch(errors, "ineligible_supervision_target_forbidden")

    errors.extend(_validate_loss_policy(row.get("loss_policy")))
    errors.extend(_validate_outcome(row.get("outcome"), row,
                                    source_restricted=source_facts["restricted"]))
    errors.extend(_validate_audit(row.get("audit")))
    errors.extend(_validate_feedback(row, context, source_facts["restricted"]))
    if context.get("registry_entries") is not None:
        reg = (row.get("audit") or {}).get("source_registry_entry")
        resolved = {entry["registry_entry"] for entry in context["registry_entries"]}
        if reg not in resolved:
            _branch(errors, "source_registry_entry_unregistered")
    return sorted(set(errors))


def validate_a6_exclusion(record: Mapping[str, Any],
                          context: Mapping[str, Any] | None = None) -> list[str]:
    context = context or {}
    errors = _closed(record, (
        "schema_version", "record_kind", "exclusion_id", "bundle_id", "run_id",
        "source_store_id", "root_task_id", "role", "action_ref", "group_basis",
        "source_inheritance", "evidence_refs", "reason_code", "action_origin",
        "detail", "missing_identity_reasons", "training_eligible",
        "production_enabled", "formal_export",
    ), (
        "node_id", "graph_revision", "node_version", "work_item_id",
        "invocation_id", "call_id", "candidate_id", "round", "attempt",
        "group_id", "group_split",
    ))
    if errors:
        return sorted(set(errors))
    if record.get("schema_version") != node_export.A6_EXCLUSION_SCHEMA:
        _branch(errors, "a6_exclusion_version_mismatch")
    if record.get("record_kind") != "exclusion":
        _branch(errors, "exclusion_record_kind_mismatch")
    for flag in ("training_eligible", "production_enabled", "formal_export"):
        if record.get(flag) is not False:
            _branch(errors, f"boundary_violation:{flag}")
    for key in ("bundle_id", "run_id", "source_store_id", "action_ref", "detail"):
        if not _nonempty(record.get(key)):
            _branch(errors, f"invalid_exclusion_field:{key}")
    if record.get("reason_code") not in node_export.A6_EXCLUSION_REASONS:
        _branch(errors, "invalid_exclusion_reason")
    if record.get("action_origin") not in ORIGINS:
        _branch(errors, "invalid_action_origin")
    if context.get("bundle_id") is not None and record.get("bundle_id") != context["bundle_id"]:
        _branch(errors, "exclusion_bundle_id_mismatch")
    try:
        expected = node_export.a6_exclusion_id(record)
        if record.get("exclusion_id") != expected:
            _branch(errors, "exclusion_id_mismatch")
    except ValueError:
        _branch(errors, "exclusion_identity_unverifiable")

    reasons = record.get("missing_identity_reasons")
    if not isinstance(reasons, Mapping) or not all(
            _nonempty(key) and _nonempty(value) for key, value in reasons.items()):
        _branch(errors, "invalid_missing_identity_reasons")
        reasons = {}
    identity_fields = ("root_task_id", "role", "node_id", "graph_revision",
                       "node_version", "work_item_id", "invocation_id", "call_id",
                       "candidate_id", "round", "attempt")
    for key in identity_fields:
        present = record.get(key) is not None
        if not present and key not in reasons:
            _branch(errors, f"missing_identity_reasons_absent:{key}")
        if present and key in reasons:
            _branch(errors, f"missing_identity_reason_for_present:{key}")
    if not _nonempty(record.get("root_task_id")) and "root_task_id" not in reasons:
        _branch(errors, "unlocatable_root_task")
    for key in ("node_id", "work_item_id", "invocation_id", "call_id", "candidate_id"):
        if record.get(key) is not None and not _nonempty(record.get(key)):
            _branch(errors, f"invalid_exclusion_identity:{key}")
    for key in ("graph_revision", "node_version", "round", "attempt"):
        if record.get(key) is not None and not _nonneg_int(record.get(key)):
            _branch(errors, f"invalid_exclusion_identity:{key}")
    group_basis = record.get("group_basis")
    group_errors = _validate_group_basis(group_basis, require_anchor=False)
    errors.extend(group_errors)
    if not group_errors:
        has_anchor = bool(group_basis.get("anchors") or group_basis.get("lineage_edges"))
        if has_anchor:
            try:
                if record.get("group_id") != node_export.a6_group_id(group_basis):
                    _branch(errors, "group_id_mismatch")
            except ValueError:
                _branch(errors, "group_id_unverifiable")
            if record.get("group_split") not in SPLITS:
                _branch(errors, "invalid_group_split")
        else:
            if record.get("group_id") is not None or record.get("group_split") is not None:
                _branch(errors, "ungrouped_exclusion_has_group_fields")
    if not _string_list(record.get("evidence_refs"), nonempty=True, sorted_unique=True):
        _branch(errors, "invalid_exclusion_evidence_refs")
    source_errors, _ = _validate_source_inheritance(record.get("source_inheritance"))
    errors.extend(source_errors)
    return sorted(set(errors))


def a6_group_basis_digest(group_id: str,
                          records: list[Mapping[str, Any]]) -> str:
    """Deterministic digest used in a manifest group entry."""
    bases = sorted(canonical(record.get("group_basis")) for record in records)
    return digest({"group_id": group_id, "group_bases": bases})


def expected_a6_groups(rows: list[Mapping[str, Any]],
                       exclusions: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Build the manifest group summaries required by the A6 contract."""
    records_by_group: dict[str, list[Mapping[str, Any]]] = {}
    for record in list(rows) + list(exclusions):
        gid = record.get("group_id")
        if isinstance(gid, str) and gid:
            records_by_group.setdefault(gid, []).append(record)
    groups = []
    for gid in sorted(records_by_group):
        group_records = records_by_group[gid]
        splits = {record.get("group_split") for record in group_records}
        split = next(iter(splits)) if len(splits) == 1 else "CONFLICT"
        anchors: dict[str, Mapping[str, Any]] = {}
        edges: dict[str, Mapping[str, Any]] = {}
        languages = set()
        source_refs = set()
        family_refs = set()
        roots = set()
        runs = set()
        basis_complete = True
        for record in group_records:
            basis = record.get("group_basis") or {}
            basis_complete = basis_complete and basis.get("basis_complete") is True
            roots.add(record.get("root_task_id"))
            runs.add(record.get("run_id"))
            languages.update(basis.get("languages") or [])
            for anchor in basis.get("anchors") or []:
                anchors[canonical(anchor)] = anchor
                if anchor.get("kind") == "source_item":
                    source_refs.add(anchor.get("ref"))
                elif anchor.get("kind") == "family":
                    family_refs.add(anchor.get("ref"))
            for edge in basis.get("lineage_edges") or []:
                edges[canonical(edge)] = edge
        groups.append({
            "group_id": gid,
            "group_split": split,
            "basis_digest": a6_group_basis_digest(gid, group_records),
            "roots": sorted(item for item in roots if isinstance(item, str)),
            "runs": sorted(item for item in runs if isinstance(item, str)),
            "languages": sorted(languages),
            "source_refs": sorted(item for item in source_refs if isinstance(item, str)),
            "family_refs": sorted(item for item in family_refs if isinstance(item, str)),
            "anchors": [anchors[key] for key in sorted(anchors)],
            "lineage_edges": [edges[key] for key in sorted(edges)],
            "basis_complete": basis_complete,
            "row_ids": sorted(record["export_id"] for record in group_records
                              if record.get("record_kind") == "row"),
            "exclusion_ids": sorted(record["exclusion_id"] for record in group_records
                                    if record.get("record_kind") == "exclusion"),
        })
    return groups


def _validate_split_policy(policy: Any) -> list[str]:
    errors = _closed(policy, (
        "policy_version", "seed", "ratios", "min_groups_per_eval",
        "assignment_method", "registry_version", "status", "conflicts",
    ))
    if errors:
        return sorted(set(errors))
    if not _nonempty(policy.get("policy_version")) or not _nonempty(policy.get("seed")):
        _branch(errors, "invalid_split_policy_version_or_seed")
    ratios = policy.get("ratios")
    if not isinstance(ratios, Mapping) or set(ratios) != set(SPLITS):
        _branch(errors, "invalid_split_ratios")
    else:
        if any(not _nonneg_int(ratios.get(split)) for split in SPLITS):
            _branch(errors, "invalid_split_ratio_value")
        elif sum(ratios.values()) != 100:
            _branch(errors, "split_ratios_must_sum_to_100")
    if not _pos_int(policy.get("min_groups_per_eval")):
        _branch(errors, "invalid_min_groups_per_eval")
    for key in ("assignment_method", "registry_version"):
        if not _nonempty(policy.get(key)):
            _branch(errors, f"invalid_split_policy:{key}")
    if policy.get("status") not in ("complete", "insufficient_groups",
                                    "insufficient_groups_train_only"):
        _branch(errors, "invalid_split_policy_status")
    conflicts = policy.get("conflicts")
    if not isinstance(conflicts, list):
        _branch(errors, "invalid_split_conflicts")
    else:
        for conflict in conflicts:
            conflict_errors = _closed(conflict, (
                "merged_group_id", "former_groups", "trigger_edge_ref",
                "proposed_split", "historical_use_refs", "policy_version", "audit_ref",
            ))
            if conflict_errors:
                errors.extend(conflict_errors)
                continue
            former = conflict.get("former_groups")
            if not isinstance(former, list) or len(former) < 2:
                _branch(errors, "conflict_former_groups_requires_two")
            else:
                for item in former:
                    item_errors = _closed(item, ("group_id", "split"))
                    if item_errors:
                        errors.extend(item_errors)
            if conflict.get("proposed_split") not in SPLITS:
                _branch(errors, "conflict_invalid_proposed_split")
            for key in ("merged_group_id", "trigger_edge_ref", "policy_version", "audit_ref"):
                if not _nonempty(conflict.get(key)):
                    _branch(errors, f"invalid_conflict_field:{key}")
            if not _string_list(conflict.get("historical_use_refs"), sorted_unique=True):
                _branch(errors, "invalid_conflict_historical_use_refs")
    return sorted(set(errors))


def _validate_reconciliation(recon: Any, *, expected_leak: str) -> list[str]:
    orphan_fields = (
        "total", "unbacked_export_records", "unaccounted_store_actions",
        "orphan_l0_steps", "orphan_l1_feedback", "orphan_l3_flows",
        "missing_expected_records", "duplicate_action_identities",
        "version_or_identity_mismatches",
    )
    errors = _closed(recon, (
        "ok", "denominators_by_run", "checks", "unexplained_orphans",
        "extra_run_ids_in_export", "unverified_links", "leak_check",
    ))
    if errors:
        return sorted(set(errors))
    if type(recon.get("ok")) is not bool:
        _branch(errors, "invalid_reconciliation_ok")
    denoms = recon.get("denominators_by_run")
    if not isinstance(denoms, Mapping) or not denoms:
        _branch(errors, "invalid_denominators_by_run")
    else:
        for run_id, tables in denoms.items():
            if not _nonempty(run_id) or not isinstance(tables, Mapping) or not tables:
                _branch(errors, "invalid_denominator_run")
                continue
            for table, count in tables.items():
                if not _nonempty(table) or not _nonneg_int(count):
                    _branch(errors, "invalid_denominator_count")
    checks = recon.get("checks")
    all_matched = True
    if not isinstance(checks, list) or not checks:
        _branch(errors, "missing_reconciliation_checks")
    else:
        for check in checks:
            check_errors = _closed(check, (
                "run", "table", "expected", "retained", "exclusion",
                "matched", "missing_refs", "extra_refs",
            ))
            if check_errors:
                errors.extend(check_errors)
                all_matched = False
                continue
            for key in ("run", "table"):
                if not _nonempty(check.get(key)):
                    _branch(errors, f"invalid_reconciliation_check:{key}")
            for key in ("expected", "retained", "exclusion"):
                if not _nonneg_int(check.get(key)):
                    _branch(errors, f"invalid_reconciliation_check:{key}")
            for key in ("missing_refs", "extra_refs"):
                if not _string_list(check.get(key), sorted_unique=True):
                    _branch(errors, f"invalid_reconciliation_check:{key}")
            calculated = (
                check.get("retained", -1) + check.get("exclusion", -1)
                == check.get("expected", -2)
                and not check.get("missing_refs")
                and not check.get("extra_refs")
            )
            if type(check.get("matched")) is not bool or check.get("matched") != calculated:
                _branch(errors, "reconciliation_check_matched_mismatch")
            if check.get("matched") is not True:
                all_matched = False
    orphans = recon.get("unexplained_orphans")
    orphan_errors = _closed(orphans, orphan_fields)
    errors.extend(orphan_errors)
    orphan_total = 0
    if not orphan_errors:
        for key in orphan_fields:
            if not _nonneg_int(orphans.get(key)):
                _branch(errors, f"invalid_orphan_count:{key}")
        if all(_nonneg_int(orphans.get(key)) for key in orphan_fields):
            category_sum = sum(orphans[key] for key in orphan_fields if key != "total")
            orphan_total = orphans["total"]
            if orphan_total != category_sum:
                _branch(errors, "orphan_total_mismatch")
    extra_runs = recon.get("extra_run_ids_in_export")
    if not _string_list(extra_runs, sorted_unique=True):
        _branch(errors, "invalid_extra_run_ids")
    if not _nonneg_int(recon.get("unverified_links")):
        _branch(errors, "invalid_unverified_links")
    if recon.get("leak_check") != expected_leak:
        _branch(errors, "reconciliation_leak_status_mismatch")
    expected_ok = (
        orphan_total == 0
        and all_matched
        and extra_runs == []
        and recon.get("unverified_links") == 0
        and recon.get("leak_check") == "PASS"
    )
    if recon.get("ok") is not expected_ok:
        _branch(errors, "reconciliation_ok_mismatch")
    return sorted(set(errors))


def _validate_manifest_group_entry(entry: Any) -> list[str]:
    return _closed(entry, (
        "group_id", "group_split", "basis_digest", "roots", "runs", "languages",
        "source_refs", "family_refs", "anchors", "lineage_edges", "basis_complete",
        "row_ids", "exclusion_ids",
    ))


def validate_a6_bundle(manifest: Mapping[str, Any],
                       rows: list[Mapping[str, Any]],
                       exclusions: list[Mapping[str, Any]]) -> list[str]:
    """Validate the three-file A6 package contract and its record coverage."""
    errors = _closed(manifest, (
        "schema_version", "bundle_id", "generated_by", "generator_version",
        "export_scope", "formal_admission", "source_stores", "row_count",
        "exclusion_count", "layer_counts", "label_counts", "groups",
        "split_policy", "reconciliation", "leak_check", "files",
        "registry_snapshot", "training_eligible", "production_enabled",
        "formal_export",
    ))
    if errors:
        return sorted(set(errors))
    if manifest.get("schema_version") != node_export.A6_BUNDLE_SCHEMA:
        _branch(errors, "a6_bundle_version_mismatch")
    for key in ("bundle_id", "generated_by", "generator_version"):
        if not _nonempty(manifest.get(key)):
            _branch(errors, f"invalid_manifest_field:{key}")
    if manifest.get("export_scope") != "isolated_preview":
        _branch(errors, "invalid_export_scope")
    if manifest.get("formal_admission") != {"status": "not_admitted"}:
        _branch(errors, "formal_admission_not_closed")
    for flag in ("training_eligible", "production_enabled", "formal_export"):
        if manifest.get(flag) is not False:
            _branch(errors, f"boundary_violation:{flag}")

    source_stores = manifest.get("source_stores")
    run_ids = set()
    store_ids = set()
    if not isinstance(source_stores, list) or not source_stores:
        _branch(errors, "source_stores_required")
        source_stores = []
    for source in source_stores:
        src_errors = _closed(source, (
            "run_id", "store_id", "snapshot_digest", "read_only",
            "source_schema_version", "registry_entry",
        ))
        if src_errors:
            errors.extend(src_errors)
            continue
        for key in ("run_id", "store_id", "source_schema_version", "registry_entry"):
            if not _nonempty(source.get(key)):
                _branch(errors, f"invalid_source_store:{key}")
        if not isinstance(source.get("snapshot_digest"), str) or not HEX64.fullmatch(
                source["snapshot_digest"]):
            _branch(errors, "invalid_source_snapshot_digest")
        if source.get("read_only") is not True:
            _branch(errors, "source_store_not_read_only")
        try:
            resolved = node_export.resolve_a6_source(registry_entry=source.get("registry_entry"))
            if source.get("source_schema_version") != resolved.get("source_version"):
                _branch(errors, "source_registry_version_mismatch")
            if source.get("registry_entry") in ("rd10-export-v0.1", "rd09-role-calls",
                                                "exp10-role-calls") and resolved.get(
                                                    "status") != "legacy_read_only":
                _branch(errors, "legacy_source_status_mismatch")
        except ValueError:
            _branch(errors, "source_registry_entry_unregistered")
        run_ids.add(source.get("run_id"))
        store_ids.add(source.get("store_id"))
    if len(run_ids) != len(source_stores) or len(store_ids) != len(source_stores):
        _branch(errors, "duplicate_source_store_identity")

    registry = manifest.get("registry_snapshot")
    reg_errors = _closed(registry, ("registry_version", "registry_digest"))
    errors.extend(reg_errors)
    if not reg_errors:
        if registry.get("registry_version") != node_export.A6_SOURCE_REGISTRY_VERSION:
            _branch(errors, "registry_snapshot_version_mismatch")
        if registry.get("registry_digest") != node_export.a6_version_registry_digest():
            _branch(errors, "registry_snapshot_digest_mismatch")

    errors.extend(_validate_split_policy(manifest.get("split_policy")))
    leak = manifest.get("leak_check")
    leak_errors = _closed(leak, ("status", "checked_records", "evidence_digest", "matches"))
    errors.extend(leak_errors)
    if not leak_errors:
        if leak.get("status") != "PASS":
            _branch(errors, "leak_check_not_pass")
        if not _nonneg_int(leak.get("checked_records")):
            _branch(errors, "invalid_leak_check_count")
        elif leak.get("status") == "PASS" and leak["checked_records"] != len(rows) + len(exclusions):
            _branch(errors, "leak_check_count_mismatch")
        if not isinstance(leak.get("evidence_digest"), str) or not HEX64.fullmatch(
                leak["evidence_digest"]):
            _branch(errors, "invalid_leak_check_digest")
        if leak.get("matches") != []:
            _branch(errors, "leak_check_matches_not_empty")
    errors.extend(_validate_reconciliation(
        manifest.get("reconciliation"), expected_leak=leak.get("status")
        if isinstance(leak, Mapping) else "NOT_RUN"))
    if isinstance(manifest.get("reconciliation"), Mapping) and manifest["reconciliation"].get(
            "ok") is not True:
        _branch(errors, "bundle_reconciliation_not_ok")

    if not isinstance(rows, list) or not isinstance(exclusions, list):
        _branch(errors, "records_not_lists")
        return sorted(set(errors))
    if [row.get("export_id") for row in rows] != sorted(
            row.get("export_id") for row in rows):
        _branch(errors, "rows_not_sorted_by_export_id")
    if [item.get("exclusion_id") for item in exclusions] != sorted(
            item.get("exclusion_id") for item in exclusions):
        _branch(errors, "exclusions_not_sorted_by_exclusion_id")

    bundle_id = manifest.get("bundle_id")
    for index, row in enumerate(rows):
        row_errors = validate_a6_row(row, {"bundle_id": bundle_id,
                                           "registry_entries": list(node_export.a6_version_registry())})
        if row_errors:
            _branch(errors, f"row[{index}]:{','.join(row_errors)}")
    for index, exclusion in enumerate(exclusions):
        exclusion_errors = validate_a6_exclusion(exclusion, {"bundle_id": bundle_id})
        if exclusion_errors:
            _branch(errors, f"exclusion[{index}]:{','.join(exclusion_errors)}")

    export_ids = [row.get("export_id") for row in rows]
    exclusion_ids = [item.get("exclusion_id") for item in exclusions]
    if len(set(export_ids)) != len(export_ids):
        _branch(errors, "duplicate_export_id")
    if len(set(exclusion_ids)) != len(exclusion_ids):
        _branch(errors, "duplicate_exclusion_id")
    try:
        action_keys = [node_export.a6_action_key(record) for record in list(rows) + list(exclusions)]
        if len(set(action_keys)) != len(action_keys):
            _branch(errors, "duplicate_action_identity")
    except ValueError:
        _branch(errors, "action_identity_unverifiable")

    if manifest.get("row_count") != len(rows):
        _branch(errors, "row_count_mismatch")
    if manifest.get("exclusion_count") != len(exclusions):
        _branch(errors, "exclusion_count_mismatch")
    expected_layers = {layer: sum(row.get("role") == layer for row in rows)
                       for layer in ("L0", "L1", "L2", "L3")}
    if manifest.get("layer_counts") != expected_layers:
        _branch(errors, "layer_counts_mismatch")
    expected_labels: dict[str, int] = {}
    for row in rows:
        label = (row.get("outcome") or {}).get("label")
        expected_labels[label] = expected_labels.get(label, 0) + 1
    expected_labels = dict(sorted(expected_labels.items()))
    if manifest.get("label_counts") != expected_labels:
        _branch(errors, "label_counts_mismatch")

    expected_groups = expected_a6_groups(rows, exclusions)
    if manifest.get("groups") != expected_groups:
        _branch(errors, "manifest_groups_mismatch")
    for group in expected_groups:
        if group["group_split"] == "CONFLICT":
            _branch(errors, "group_split_conflict")

    expected_rows_text = "".join(canonical(row) + "\n" for row in rows)
    expected_exclusions_text = "".join(canonical(item) + "\n" for item in exclusions)
    expected_files = {
        "rows.jsonl": {
            "sha256": hashlib.sha256(expected_rows_text.encode("utf-8")).hexdigest(),
            "bytes": len(expected_rows_text.encode("utf-8")),
        },
        "exclusions.jsonl": {
            "sha256": hashlib.sha256(expected_exclusions_text.encode("utf-8")).hexdigest(),
            "bytes": len(expected_exclusions_text.encode("utf-8")),
        },
    }
    files = manifest.get("files")
    files_errors = _closed(files, ("rows.jsonl", "exclusions.jsonl"))
    errors.extend(files_errors)
    if not files_errors:
        for name in ("rows.jsonl", "exclusions.jsonl"):
            entry = files.get(name)
            entry_errors = _closed(entry, ("sha256", "bytes"))
            if entry_errors:
                errors.extend(entry_errors)
                continue
            if entry.get("sha256") != expected_files[name]["sha256"]:
                _branch(errors, f"file_digest_mismatch:{name}")
            if entry.get("bytes") != expected_files[name]["bytes"]:
                _branch(errors, f"file_size_mismatch:{name}")
    try:
        if manifest.get("bundle_id") != node_export.a6_bundle_id(manifest, rows, exclusions):
            _branch(errors, "bundle_id_mismatch")
    except ValueError:
        _branch(errors, "bundle_id_unverifiable")
    return sorted(set(errors))


def consume_a6_contract(manifest: Mapping[str, Any],
                        rows: list[Mapping[str, Any]],
                        exclusions: list[Mapping[str, Any]], *,
                        scope: str, authority: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Reference scoped readback for P1-00 vectors; never a production API."""
    integrity = validate_a6_bundle(manifest, rows, exclusions)
    if integrity:
        return {
            "accepted": False, "scope": scope, "rows": [], "candidate_rows": [],
            "training_rows": [], "errors": integrity,
        }
    authority = authority or {}
    if scope == "formal_training":
        return {
            "accepted": False, "scope": scope, "rows": [], "candidate_rows": [],
            "training_rows": [], "errors": ["FORMAL_TRAINING_NOT_ADMITTED"],
        }
    if scope == "isolated_audit":
        if authority.get("audit_reader") != "authorized-reviewer":
            return {
                "accepted": False, "scope": scope, "rows": [], "candidate_rows": [],
                "training_rows": [], "errors": ["audit_read_not_authorized"],
            }
        grants = set(authority.get("reviewed_digests") or [])
        expected = {digest(row) for row in rows}
        if not expected <= grants:
            return {
                "accepted": False, "scope": scope, "rows": [], "candidate_rows": [],
                "training_rows": [], "errors": ["audit_read_digest_not_authorized"],
            }
        audit_rows = []
        for row in rows:
            view = deepcopy(row)
            view["review_only"] = True
            view["training_eligible"] = False
            audit_rows.append(view)
        return {
            "accepted": True, "scope": scope, "rows": audit_rows,
            "candidate_rows": [], "training_rows": [], "errors": [],
            "review_only": True, "training_eligible": False,
        }
    if scope == "review_only":
        return {
            "accepted": False, "scope": scope, "rows": [], "candidate_rows": [],
            "training_rows": [], "errors": ["E02_REVIEW_ONLY_AUTHORITY_UNVERIFIED"],
            "status": "UNVERIFIED_E02",
        }
    return {
        "accepted": False, "scope": scope, "rows": [], "candidate_rows": [],
        "training_rows": [], "errors": ["unknown_consumer_scope"],
    }


# ---------------------------------------------------------------------------
# B.4 independent verification
# ---------------------------------------------------------------------------

def validate_verification_freeze(record: Mapping[str, Any],
                                 context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(record, (
        "schema_version", "evaluation_id", "subject_binding", "family_and_split_ref",
        "repository_snapshot_ref", "public_input_ref", "visible_permission_ref",
        "validator_and_profile_ref", "environment_ref", "rubric_ref",
        "execution_budget_ref", "fixture_kind", "frozen_event_ref",
    ), ("catalog_snapshot_ref", "legal_set_rule_ref", "query_family_ref",
        "perturbation_policy_ref"))
    if errors:
        return sorted(set(errors))
    if record["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS[
            "independent_verification"]:
        _branch(errors, "unsupported_verification_version")
    for key in (
            "evaluation_id", "family_and_split_ref", "repository_snapshot_ref",
            "public_input_ref", "visible_permission_ref", "validator_and_profile_ref",
            "environment_ref", "rubric_ref", "execution_budget_ref", "fixture_kind",
            "frozen_event_ref"):
        if not _nonempty(record.get(key)):
            _branch(errors, f"invalid_verification_freeze:{key}")
    if not isinstance(record.get("subject_binding"), Mapping) or not record["subject_binding"]:
        _branch(errors, "invalid_subject_binding")
    for key in ("catalog_snapshot_ref", "legal_set_rule_ref", "query_family_ref",
                "perturbation_policy_ref"):
        if key in record and not _nonempty(record.get(key)):
            _branch(errors, f"invalid_verification_freeze:{key}")
    if context and context.get("review_domain") is not None:
        review_errors = _closed(context["review_domain"],
                                ("oracle_ref", "holdout_ref", "mutation_plan_ref"))
        errors.extend(review_errors)
        if not review_errors:
            for key in ("oracle_ref", "holdout_ref", "mutation_plan_ref"):
                if not _nonempty(context["review_domain"].get(key)):
                    _branch(errors, f"invalid_review_domain:{key}")
    return sorted(set(errors))


def validate_verification_submit(record: Mapping[str, Any],
                                 context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(record, (
        "schema_version", "evaluation_id", "submission_id", "candidate_digest",
        "candidate_ref", "visible_input_digest", "generator_id",
        "invocation_binding", "submitted_event_ref",
    ))
    if errors:
        return sorted(set(errors))
    if record["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS[
            "independent_verification"]:
        _branch(errors, "unsupported_verification_version")
    for key in ("evaluation_id", "submission_id", "candidate_ref", "generator_id",
                "submitted_event_ref"):
        if not _nonempty(record.get(key)):
            _branch(errors, f"invalid_verification_submit:{key}")
    for key in ("candidate_digest", "visible_input_digest"):
        if not isinstance(record.get(key), str) or not HEX64.fullmatch(record[key]):
            _branch(errors, f"invalid_verification_submit:{key}")
    invocation = record.get("invocation_binding")
    invocation_errors = _closed(invocation, (
        "source_store_id", "run_id", "task_id", "invocation_id",
    ))
    errors.extend(invocation_errors)
    if not invocation_errors:
        for key in ("source_store_id", "run_id", "task_id", "invocation_id"):
            if not _nonempty(invocation.get(key)):
                _branch(errors, f"invalid_invocation_binding:{key}")
    context = context or {}
    if context.get("freeze") is not None:
        freeze = context["freeze"]
        if record.get("evaluation_id") != freeze.get("evaluation_id"):
            _branch(errors, "submission_evaluation_mismatch")
        if context.get("generator_id") is not None and record.get("generator_id") != context["generator_id"]:
            _branch(errors, "submission_generator_mismatch")
        if context.get("checker_id") == record.get("generator_id"):
            _branch(errors, "generator_cannot_be_checker")
    if context.get("public_input_digest") is not None and record.get(
            "visible_input_digest") != context["public_input_digest"]:
        _branch(errors, "submission_visible_input_mismatch")
    if context.get("freeze_seq") is not None and context.get("submission_seq") is not None:
        if context["submission_seq"] <= context["freeze_seq"]:
            _branch(errors, "submission_before_freeze")
    return sorted(set(errors))


def validate_verification_execute(record: Mapping[str, Any],
                                  context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(record, (
        "schema_version", "evaluation_id", "submission_id", "execution_id",
        "checker_id", "checker_version", "execution_status", "verdict",
        "executed_case_refs", "observation_refs", "settled_event_ref",
        "reason_codes",
    ), ("started_event_ref",))
    if errors:
        return sorted(set(errors))
    if record["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS[
            "independent_verification"]:
        _branch(errors, "unsupported_verification_version")
    for key in ("evaluation_id", "submission_id", "execution_id", "checker_id",
                "checker_version", "settled_event_ref"):
        if not _nonempty(record.get(key)):
            _branch(errors, f"invalid_verification_execute:{key}")
    if record.get("execution_status") not in ("EXECUTED", "NOT_RUN", "INFRA_FAILED"):
        _branch(errors, "invalid_execution_status")
    if record.get("verdict") not in ("PASS", "FAIL", "UNKNOWN", "NOT_RUN"):
        _branch(errors, "invalid_execution_verdict")
    if not _string_list(record.get("executed_case_refs"), sorted_unique=True):
        _branch(errors, "invalid_executed_case_refs")
    if not _string_list(record.get("observation_refs"), sorted_unique=True):
        _branch(errors, "invalid_observation_refs")
    if not _string_list(record.get("reason_codes"), sorted_unique=True):
        _branch(errors, "invalid_execution_reason_codes")
    status = record.get("execution_status")
    verdict = record.get("verdict")
    if status == "EXECUTED":
        if verdict not in ("PASS", "FAIL", "UNKNOWN"):
            _branch(errors, "executed_requires_pass_fail_or_unknown")
        if verdict in ("PASS", "FAIL"):
            if not record.get("executed_case_refs") or not record.get("observation_refs"):
                _branch(errors, "pass_fail_requires_cases_and_observations")
        elif verdict == "UNKNOWN" and not record.get("reason_codes"):
            _branch(errors, "unknown_execution_requires_reason")
    elif status == "NOT_RUN":
        if verdict != "NOT_RUN":
            _branch(errors, "not_run_cannot_claim_verdict")
        if record.get("executed_case_refs") or record.get("observation_refs"):
            _branch(errors, "not_run_forbids_executed_evidence")
        if not record.get("reason_codes"):
            _branch(errors, "not_run_requires_reason")
        if record.get("started_event_ref") is not None:
            _branch(errors, "not_run_forbids_started_event")
    else:  # INFRA_FAILED
        if verdict != "UNKNOWN":
            _branch(errors, "infra_failure_must_be_unknown")
        if not record.get("reason_codes"):
            _branch(errors, "infra_failure_requires_reason")
        if verdict in ("PASS", "FAIL"):
            _branch(errors, "infra_failure_cannot_claim_pass_fail")
    context = context or {}
    if context.get("freeze") is not None and record.get("evaluation_id") != context["freeze"].get(
            "evaluation_id"):
        _branch(errors, "execution_evaluation_mismatch")
    if context.get("submission") is not None:
        submission = context["submission"]
        if record.get("submission_id") != submission.get("submission_id"):
            _branch(errors, "execution_submission_mismatch")
        if context.get("generator_id") == record.get("checker_id"):
            _branch(errors, "generator_cannot_verify_own_candidate")
    if "generator_id" in context and context.get("generator_id") == record.get("checker_id"):
        _branch(errors, "generator_cannot_verify_own_candidate")
    grant = context.get("verifier_grant") or {}
    if context.get("grant_required", True) and grant.get("checker_id") != record.get("checker_id"):
        _branch(errors, "verifier_grant_not_authorized")
    if context.get("freeze_seq") is not None and context.get("submission_seq") is not None:
        if context["submission_seq"] <= context["freeze_seq"]:
            _branch(errors, "submission_before_freeze")
    if status == "EXECUTED" and context.get("submission_seq") is not None and context.get(
            "execution_seq") is not None:
        if context["execution_seq"] <= context["submission_seq"]:
            _branch(errors, "execution_before_submission")
    if status == "NOT_RUN" and context.get("force_claim_pass") is True and verdict == "PASS":
        _branch(errors, "not_run_cannot_claim_verdict")
    return sorted(set(errors))


def validate_verification_persist(record: Mapping[str, Any],
                                  context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(record, (
        "schema_version", "evaluation_id", "submission_id", "execution_id",
        "frozen_ref", "submission_ref", "execution_ref", "subject_digest",
        "permission_snapshot_ref", "verdict", "receipt_ref",
    ), ("public_feedback_ref", "private_evidence_refs"))
    if errors:
        return sorted(set(errors))
    if record["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS[
            "independent_verification"]:
        _branch(errors, "unsupported_verification_version")
    for key in ("evaluation_id", "submission_id", "execution_id", "frozen_ref",
                "submission_ref", "execution_ref", "permission_snapshot_ref",
                "receipt_ref"):
        if not _nonempty(record.get(key)):
            _branch(errors, f"invalid_persist_field:{key}")
    if not isinstance(record.get("subject_digest"), str) or not HEX64.fullmatch(
            record["subject_digest"]):
        _branch(errors, "invalid_subject_digest")
    if record.get("verdict") not in ("PASS", "FAIL", "UNKNOWN", "NOT_RUN"):
        _branch(errors, "invalid_persist_verdict")
    if "public_feedback_ref" in record and not _nonempty(record.get("public_feedback_ref")):
        _branch(errors, "invalid_public_feedback_ref")
    if "private_evidence_refs" in record and not _string_list(
            record.get("private_evidence_refs"), sorted_unique=True):
        _branch(errors, "invalid_private_evidence_refs")
    context = context or {}
    execution = context.get("execution")
    if isinstance(execution, Mapping):
        if record.get("execution_id") != execution.get("execution_id"):
            _branch(errors, "persist_execution_mismatch")
        if record.get("verdict") != execution.get("verdict"):
            _branch(errors, "persist_verdict_mismatch")
        if record.get("verdict") in ("PASS", "FAIL") and execution.get(
                "execution_status") != "EXECUTED":
            _branch(errors, "persist_pass_fail_without_execution")
    submission = context.get("submission")
    if isinstance(submission, Mapping) and record.get("subject_digest") != submission.get(
            "candidate_digest"):
        _branch(errors, "persist_subject_digest_mismatch")
    if record.get("public_feedback_ref") is not None and record.get("public_feedback_ref") in set(
            context.get("private_review_refs") or []):
        _branch(errors, "private_review_ref_leaked_to_public_feedback")
    return sorted(set(errors))


def validate_verification_read(record: Mapping[str, Any],
                               context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(record, (
        "schema_version", "evaluation_id", "submission_id", "verdict",
        "execution_receipt_ref", "binding_verified", "permission_ref",
    ), ("public_feedback_ref",))
    if errors:
        return sorted(set(errors))
    if record["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS[
            "independent_verification"]:
        _branch(errors, "unsupported_verification_version")
    for key in ("evaluation_id", "submission_id", "execution_receipt_ref",
                "permission_ref"):
        if not _nonempty(record.get(key)):
            _branch(errors, f"invalid_read_field:{key}")
    if record.get("verdict") not in ("PASS", "FAIL", "UNKNOWN", "NOT_RUN"):
        _branch(errors, "invalid_read_verdict")
    if record.get("binding_verified") is not True:
        _branch(errors, "read_binding_not_verified")
    if "public_feedback_ref" in record and not _nonempty(record.get("public_feedback_ref")):
        _branch(errors, "invalid_public_feedback_ref")
    context = context or {}
    authority = context.get("authority") or {}
    if authority.get("reader") != "authorized":
        _branch(errors, "read_not_authorized")
    if record.get("permission_ref") != authority.get("permission_ref"):
        _branch(errors, "read_permission_mismatch")
    if record.get("evaluation_id") not in set(authority.get("allowed_evaluations") or []):
        _branch(errors, "read_evaluation_not_authorized")
    execution = context.get("execution")
    if isinstance(execution, Mapping) and record.get("verdict") != execution.get("verdict"):
        _branch(errors, "read_verdict_mismatch")
    if record.get("public_feedback_ref") is not None and record.get("public_feedback_ref") in set(
            context.get("private_review_refs") or []):
        _branch(errors, "private_review_ref_leaked_to_reader")
    return sorted(set(errors))


# ---------------------------------------------------------------------------
# B.5 measurement ingestion
# ---------------------------------------------------------------------------

def _validate_usage(usage: Any) -> list[str]:
    errors = _closed(usage, (
        "input_tokens", "output_tokens", "total_tokens", "basis_version",
    ))
    if errors:
        return sorted(set(errors))
    if not _nonempty(usage.get("basis_version")):
        _branch(errors, "invalid_usage_basis_version")
    counts = {}
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        entry = usage.get(key)
        entry_errors = _closed(entry, ("status", "count"))
        if entry_errors:
            errors.extend(entry_errors)
            continue
        status = entry.get("status")
        if status not in ("reported", "estimated", "unavailable"):
            _branch(errors, f"invalid_usage_status:{key}")
        count = entry.get("count")
        if status == "unavailable":
            if count is not None:
                _branch(errors, f"unavailable_usage_not_null:{key}")
            counts[key] = None
        else:
            if not _nonneg_int(count):
                _branch(errors, f"invalid_usage_count:{key}")
            counts[key] = count
    if all(isinstance(counts.get(key), int)
           for key in ("input_tokens", "output_tokens", "total_tokens")):
        if counts["input_tokens"] + counts["output_tokens"] != counts["total_tokens"]:
            _branch(errors, "usage_total_mismatch")
    if usage.get("input_tokens", {}).get("status") == "unavailable" and counts.get(
            "input_tokens") == 0:
        _branch(errors, "unknown_usage_written_as_zero")
    return sorted(set(errors))


def validate_measurement(record: Mapping[str, Any],
                         context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(record, (
        "schema_version", "measurement_key", "kind", "subject_ref", "environment_ref",
        "rubric_ref", "observer_ref", "cohort_ref", "status", "executed", "attempts",
        "attempt_refs", "execution_refs", "evidence_refs", "reason_codes",
        "actor_class", "policy_ref", "workload_class",
    ), ("previous_ref", "model_ref", "adapter_version", "tokenizer_ref", "time_ms",
        "usage", "value", "comparison_ref"))
    if errors:
        return sorted(set(errors))
    if record["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS["measurement"]:
        _branch(errors, "unsupported_measurement_version")
    for key in ("measurement_key", "subject_ref", "environment_ref", "rubric_ref",
                "observer_ref", "cohort_ref", "policy_ref", "workload_class"):
        if not _nonempty(record.get(key)):
            _branch(errors, f"invalid_measurement_field:{key}")
    if record.get("kind") not in ("difficulty", "training_value", "validity"):
        _branch(errors, "invalid_measurement_kind")
    status = record.get("status")
    if status not in ("MEASURED", "UNKNOWN", "NOT_RUN"):
        _branch(errors, "invalid_measurement_status")
    if type(record.get("executed")) is not bool:
        _branch(errors, "invalid_measurement_executed")
    attempts = record.get("attempts")
    attempt_refs = record.get("attempt_refs")
    if not _nonneg_int(attempts):
        _branch(errors, "invalid_measurement_attempts")
    if not _string_list(attempt_refs, sorted_unique=True):
        _branch(errors, "invalid_attempt_refs")
    elif isinstance(attempts, int) and attempts != len(attempt_refs):
        _branch(errors, "attempt_ref_count_mismatch")
    for key in ("execution_refs", "evidence_refs", "reason_codes"):
        if not _string_list(record.get(key), sorted_unique=True):
            _branch(errors, f"invalid_measurement_refs:{key}")
    if record.get("actor_class") not in ("teacher", "student", "tool", "fixture"):
        _branch(errors, "invalid_actor_class")
    if status == "MEASURED":
        if record.get("executed") is not True:
            _branch(errors, "measured_requires_executed")
        if not _pos_int(attempts) or not attempt_refs:
            _branch(errors, "measured_requires_attempt")
        if not record.get("execution_refs") or not record.get("evidence_refs"):
            _branch(errors, "measured_requires_execution_and_evidence")
        if "value" not in record or record.get("value") is None:
            _branch(errors, "measured_requires_value")
        if record.get("actor_class") == "fixture":
            _branch(errors, "fixture_not_measured")
        if record.get("reason_codes"):
            _branch(errors, "measured_forbids_failure_reason_codes")
    else:
        if "value" in record and record.get("value") is not None:
            _branch(errors, "value_only_allowed_when_measured")
        if not record.get("reason_codes"):
            _branch(errors, "unmeasured_requires_reason")
    if status == "NOT_RUN":
        if record.get("executed") is not False:
            _branch(errors, "not_run_executed_must_be_false")
        if attempts != 0 or attempt_refs or record.get("execution_refs"):
            _branch(errors, "not_run_must_not_claim_attempts_or_execution")
    if status == "UNKNOWN" and not record.get("reason_codes"):
        _branch(errors, "unknown_requires_reason")
    if "time_ms" in record:
        time_ms = record.get("time_ms")
        if type(time_ms) not in (int, float) or time_ms < 0:
            _branch(errors, "invalid_time_ms")
    if "usage" in record:
        errors.extend(_validate_usage(record.get("usage")))
    if record.get("kind") == "training_value" and status == "MEASURED":
        comparison = record.get("comparison_ref")
        if not isinstance(comparison, Mapping):
            _branch(errors, "measured_training_value_requires_comparison_ref")
            return sorted(set(errors))
        comp_errors = _closed(comparison, (
            "control_ref", "target_metric", "eval_family_ref",
            "task_budget_permission_alignment_ref", "effect_denominator_ref",
        ))
        errors.extend(comp_errors)
        if not comp_errors:
            for key in ("control_ref", "target_metric", "eval_family_ref",
                        "task_budget_permission_alignment_ref", "effect_denominator_ref"):
                if not _nonempty(comparison.get(key)):
                    _branch(errors, f"invalid_comparison_ref:{key}")
    context = context or {}
    if context.get("authentic_execution") is False and status == "MEASURED":
        _branch(errors, "unverified_execution_not_measured")
    if context.get("rubric_valid") is False and status == "MEASURED":
        _branch(errors, "invalid_rubric")
    if context.get("actor_authenticated") is False and status == "MEASURED":
        _branch(errors, "actor_not_authenticated")
    if context.get("independence_claim") is True and context.get(
            "same_family_cross_split") is True:
        _branch(errors, "cross_split_independence_invalid")
    previous_ref = record.get("previous_ref")
    if previous_ref is not None:
        if not _nonempty(previous_ref):
            _branch(errors, "invalid_previous_ref")
        elif context.get("previous_measurement") is not None:
            prev = context["previous_measurement"]
            if prev.get("measurement_key") == record.get("measurement_key"):
                _branch(errors, "reevaluation_requires_new_measurement_key")
            if prev.get("kind") != record.get("kind") or prev.get("subject_ref") != record.get(
                    "subject_ref"):
                _branch(errors, "previous_measurement_subject_mismatch")
        elif context.get("require_previous") is True:
            _branch(errors, "previous_measurement_missing")
    return sorted(set(errors))


# ---------------------------------------------------------------------------
# B.6 per-target L1 eligibility
# ---------------------------------------------------------------------------

def validate_eligibility(record: Mapping[str, Any],
                         context: Mapping[str, Any] | None = None) -> list[str]:
    errors = _closed(record, (
        "schema_version", "row_or_subject_ref", "target_id", "policy_version",
        "origin_class", "source_inheritance_ref", "role_evidence_refs",
        "objective_evidence_refs", "decision", "reason_codes", "review_only",
        "training_eligible",
    ))
    if errors:
        return sorted(set(errors))
    if record["schema_version"] != node_export.SHARED_INTERFACE_VERSIONS[
            "l1_target_eligibility"]:
        _branch(errors, "unsupported_eligibility_version")
    for key in ("row_or_subject_ref", "target_id", "policy_version", "source_inheritance_ref"):
        if not _nonempty(record.get(key)):
            _branch(errors, f"invalid_eligibility_field:{key}")
    target = record.get("target_id")
    if target not in TARGETS:
        _branch(errors, "unregistered_target")
    if record.get("origin_class") not in ORIGINS:
        _branch(errors, "invalid_origin_class")
    decision = record.get("decision")
    if decision not in ("ISOLATE", "INSUFFICIENT", "REVIEW_CANDIDATE"):
        _branch(errors, "invalid_eligibility_decision")
    if type(record.get("review_only")) is not bool or record.get("review_only") != (
            decision == "REVIEW_CANDIDATE"):
        _branch(errors, "review_only_decision_mismatch")
    if record.get("training_eligible") is not False:
        _branch(errors, "eligibility_training_eligible_must_be_false")
    for key in ("role_evidence_refs", "objective_evidence_refs"):
        if not _string_list(record.get(key), sorted_unique=True):
            _branch(errors, f"invalid_eligibility_refs:{key}")
    if not _string_list(record.get("reason_codes"), sorted_unique=True):
        _branch(errors, "invalid_eligibility_reason_codes")
    if decision in ("ISOLATE", "INSUFFICIENT") and not record.get("reason_codes"):
        _branch(errors, "non_candidate_requires_reason")
    all_evidence = list(record.get("role_evidence_refs") or []) + list(
        record.get("objective_evidence_refs") or [])
    if any(ref.startswith(("root:", "audit:", "oracle:", "holdout:")) for ref in all_evidence):
        _branch(errors, "non_target_evidence_ref")
    if decision == "REVIEW_CANDIDATE":
        if not record.get("role_evidence_refs") or not record.get("objective_evidence_refs"):
            _branch(errors, "review_candidate_requires_role_and_objective_evidence")
    context = context or {}
    subject = context.get("subject") or {}
    if context.get("policy_version") is not None and context["policy_version"] != record.get(
            "policy_version"):
        _branch(errors, "policy_version_mismatch")
    if context.get("evaluated_target") is not None and context["evaluated_target"] != target:
        _branch(errors, "target_mismatch")
    if context.get("actual_origin") is not None and context["actual_origin"] != record.get(
            "origin_class"):
        _branch(errors, "origin_mismatch")
    if context.get("external_source") is True and record.get("origin_class") == "autonomous_model":
        _branch(errors, "external_candidate_cannot_claim_native_origin")
    if context.get("subject") is None:
        return sorted(set(errors))  # structure-only vector

    role = subject.get("role")
    row_kind = subject.get("row_kind")
    expected: str | None = None
    reason: str | None = None
    if target == "autonomous_decomposition":
        if role != "L1" or row_kind not in ("l1_split", "l1_revision"):
            expected, reason = "ISOLATE", "target_subject_mismatch"
        else:
            expected, reason = "ISOLATE", "autonomous_decomposition_isolated"
    else:
        hard_isolate = (
            record.get("origin_class") != "autonomous_model"
            or subject.get("native_action") is False
            or subject.get("visible_input") is False
            or subject.get("license_allowed") is False
            or subject.get("no_train") is True
            or subject.get("contamination_clear") is False
            or subject.get("scope_match") is False
        )
        if hard_isolate:
            expected, reason = "ISOLATE", "general_hard_gate"
        elif target == "requirement_recognition":
            if subject.get("derived_from_split") is True or row_kind in (
                    "l1_split", "l1_revision"):
                expected, reason = "ISOLATE", "renamed_split_not_requirement_recognition"
            else:
                details = subject.get("requirement_recognition") or {}
                required = ("recorded", "original_visible", "per_target_judgment",
                            "omission_judgment")
                if subject.get("independent_role_conclusion") is not True or not all(
                        details.get(key) is True for key in required):
                    expected, reason = "INSUFFICIENT", "requirement_recognition_evidence_missing"
                else:
                    expected = "REVIEW_CANDIDATE"
        elif target == "formalization":
            details = subject.get("formalization") or {}
            if details.get("post_hoc_translation") is True:
                expected, reason = "ISOLATE", "post_hoc_translation_not_model_supervision"
            elif subject.get("independent_role_conclusion") is not True or not all(
                    details.get(key) is True for key in (
                        "actual_output", "validator_authorized", "semantic_coverage",
                        "independent_evidence")):
                expected, reason = "INSUFFICIENT", "formalization_evidence_missing"
            else:
                expected = "REVIEW_CANDIDATE"
        elif target == "contract_construction":
            details = subject.get("contract_construction") or {}
            if details.get("split_or_revision_only") is True:
                expected, reason = "ISOLATE", "split_evidence_not_contract_construction"
            elif subject.get("independent_role_conclusion") is not True or not all(
                    details.get(key) is True for key in (
                        "independent_alignment", "independent_location")):
                expected, reason = "INSUFFICIENT", "contract_construction_evidence_missing"
            else:
                expected = "REVIEW_CANDIDATE"
    if reason == "target_subject_mismatch":
        _branch(errors, reason)
    if expected is not None and decision != expected:
        _branch(errors, f"decision_mismatch:{expected}")
        if reason and reason != "target_subject_mismatch":
            _branch(errors, reason)
    if expected == "REVIEW_CANDIDATE" and decision == "REVIEW_CANDIDATE":
        if record.get("origin_class") != "autonomous_model":
            _branch(errors, "review_candidate_non_autonomous_origin")
        if record.get("training_eligible") is not False:
            _branch(errors, "review_candidate_must_remain_training_ineligible")
    return sorted(set(errors))
