"""Eight-view layered admission for offline training-data validation.

The module reuses the existing view-lineage gate (``training_admission.admit_view``)
for lineage, purpose, eligibility, license/contamination evidence, versions and
parent checks.  It adds the missing layer-specific gates and an explicit state
machine.  Every record keeps ``training_eligible=False`` and formal export
remains closed; ``ADMITTED`` here means admitted for the offline validation
export only.
"""
from __future__ import annotations

import copy
import json
from collections.abc import Mapping

from .common.schema import canonical, digest
from .trace_capture import VIEW_REQUIRED_FIELDS, view_record_digest
from .training_admission import admit_view, build_view_source_index

VERSION = "df-layered-admission-0.1"

VIEW_TYPES = (
    "INTERACTION",
    "GROUNDING",
    "REASONING",
    "IMPLEMENTATION-FIM",
    "REVERSE_TRANSLATION",
    "RECOVERY",
    "DELIVERY",
    "REVIEW-PREFERENCE",
)

ADMISSION_STATES = (
    "NOT_RUN",
    "PENDING",
    "UNKNOWN",
    "FAILED",
    "VERIFIED",
    "ADMITTED",
    "REJECTED",
)

ADMISSION_TRANSITIONS = {
    "NOT_RUN": ("PENDING",),
    "PENDING": ("UNKNOWN", "FAILED", "VERIFIED", "REJECTED"),
    "VERIFIED": ("ADMITTED", "REJECTED"),
    "UNKNOWN": (),
    "FAILED": (),
    "ADMITTED": (),
    "REJECTED": (),
}

DEFAULT_LAYER_POLICIES = {
    "L0": {
        "views": ("INTERACTION", "DELIVERY", "REVIEW-PREFERENCE"),
        "required_role": "L0",
        "model_generated_required": True,
        "allowed_authorities": ("independent_validator",),
        "allowed_scopes": ("candidate_output",),
        "required_any_checks": ("role_output_valid", "target_binding", "delivery_target_bound"),
        "required_true_checks": (),
        "reject_on_false_checks": True,
        "require_runtime_assembly_filter": True,
    },
    "L1": {
        "views": ("GROUNDING", "RECOVERY", "REVIEW-PREFERENCE"),
        "required_role": "L1",
        "model_generated_required": True,
        "allowed_authorities": ("independent_validator",),
        "allowed_scopes": ("candidate_output",),
        "required_any_checks": ("role_output_valid", "target_binding", "public_only"),
        "required_true_checks": ("target_binding",),
        "reject_on_false_checks": True,
        "require_runtime_assembly_filter": True,
    },
    "L2": {
        "views": ("REASONING", "REVERSE_TRANSLATION", "REVIEW-PREFERENCE", "RECOVERY"),
        "required_role": "L2",
        "model_generated_required": True,
        "allowed_authorities": ("independent_validator",),
        "allowed_scopes": ("candidate_output",),
        "required_any_checks": ("role_output_valid", "target_binding", "plan_valid", "bir_candidate"),
        "required_true_checks": ("target_binding",),
        "reject_on_false_checks": True,
        "require_runtime_assembly_filter": True,
    },
    "L3": {
        "views": ("IMPLEMENTATION-FIM", "RECOVERY", "REVIEW-PREFERENCE"),
        "required_role": "L3",
        "model_generated_required": False,
        "allowed_authorities": (
            "independent_validator",
            "runtime_independent_verifier",
            "fixed_git_snapshot",
        ),
        "allowed_scopes": ("candidate_output", "fixed_source_integrity"),
        "required_any_checks": ("test_pass", "patch_match", "snapshot_match"),
        "required_true_checks": ("test_pass",),
        "reject_on_false_checks": True,
        "require_runtime_assembly_filter": True,
    },
}

# Keys that must never be visible to the trained model.  The mapping preserves
# a stable, auditable reason for every negative control.
_FORBIDDEN_INPUT_KEYS = {
    "runtime_assembly": "runtime_assembly_leak",
    "runtime_assembled": "runtime_assembly_leak",
    "role_definition": "runtime_assembly_leak",
    "session_policy": "runtime_assembly_leak",
    "projection_ref": "runtime_assembly_leak",
    "raw_ref": "runtime_assembly_leak",
    "check_refs": "runtime_assembly_leak",
    "admission": "runtime_assembly_leak",
    "training_eligible": "runtime_assembly_leak",
    "future_verification": "future_information_leak",
    "future_info": "future_information_leak",
    "hidden_tests": "future_information_leak",
    "hidden_cases": "future_information_leak",
    "hidden_obligations": "future_information_leak",
    "oracle": "future_information_leak",
    "oracle_answer": "future_information_leak",
    "oracle_cases": "future_information_leak",
    "oracle_ref": "future_information_leak",
    "private_oracle": "future_information_leak",
    "private_canary": "future_information_leak",
    "answer_leak_terms": "future_information_leak",
    "verification": "verification_answer_leak",
    "verification_answer": "verification_answer_leak",
    "verification_answers": "verification_answer_leak",
    "validation": "verification_answer_leak",
    "validator_result": "verification_answer_leak",
    "expected_results": "verification_answer_leak",
    "expected_semantics": "verification_answer_leak",
    "reference": "verification_answer_leak",
    "full_reference": "verification_answer_leak",
    "reference_implementation": "verification_answer_leak",
    "target_text": "target_leak",
    "private_target": "target_leak",
    "soft_evaluation": "evaluation_text_leak",
    "evaluation": "evaluation_text_leak",
    "evaluation_text": "evaluation_text_leak",
    "evaluation_reason": "evaluation_text_leak",
    "independent_verification": "verification_answer_leak",
}

_GROUP_POISON_REASONS = frozenset({
    "cross_layer_mismatch",
    "forged_admission",
    "forged_training_eligible",
    "invalid_layer_or_view",
    "runtime_assembly_leak",
    "future_information_leak",
    "verification_answer_leak",
    "evaluation_text_leak",
    "target_leak",
    "source_index_digest_mismatch",
    "record_digest_mismatch",
    "view_digest_mismatch",
    "source_index_untrusted",
    "forged_view_digest",
})


def layer_policies(overrides=None):
    """Return an explicit layer-policy mapping, with optional overrides."""
    policies = copy.deepcopy(DEFAULT_LAYER_POLICIES)
    if isinstance(overrides, Mapping):
        for layer, patch in overrides.items():
            if layer not in policies or not isinstance(patch, Mapping):
                raise ValueError("invalid layer policy override")
            policies[layer].update(copy.deepcopy(dict(patch)))
    return policies


def view_types_for_layer(layer, policies=None):
    policies = policies or DEFAULT_LAYER_POLICIES
    if layer not in policies:
        raise ValueError("unknown layer: " + str(layer))
    return tuple(policies[layer]["views"])


def _transition(current, target):
    if target not in ADMISSION_TRANSITIONS:
        raise ValueError("unknown admission state: " + str(target))
    if current == target:
        return target
    if target not in ADMISSION_TRANSITIONS[current]:
        raise ValueError("illegal admission transition: %s -> %s" % (current, target))
    return target


def transition_state(current, target):
    """Public explicit state-machine transition check."""
    return _transition(current, target)


def _state_path(*, source_present, terminal):
    """Build a legal path from NOT_RUN to the terminal state."""
    if not source_present:
        if terminal != "NOT_RUN":
            raise ValueError("missing source must remain NOT_RUN")
        return ["NOT_RUN"]
    path = ["NOT_RUN"]
    current = "NOT_RUN"
    steps = ["PENDING"]
    if terminal == "PENDING":
        steps = ["PENDING"]
    elif terminal == "UNKNOWN":
        steps = ["PENDING", "UNKNOWN"]
    elif terminal == "FAILED":
        steps = ["PENDING", "FAILED"]
    elif terminal == "REJECTED":
        steps = ["PENDING", "REJECTED"]
    elif terminal == "VERIFIED":
        steps = ["PENDING", "VERIFIED"]
    elif terminal == "ADMITTED":
        steps = ["PENDING", "VERIFIED", "ADMITTED"]
    elif terminal == "NOT_RUN":
        steps = []
    for step in steps:
        current = _transition(current, step)
        path.append(current)
    if path[-1] != terminal:
        raise ValueError("state path does not end at " + terminal)
    return path


def _string_leaves(node, output, depth=0):
    if depth > 6:
        return
    if isinstance(node, Mapping):
        for child in node.values():
            _string_leaves(child, output, depth + 1)
    elif isinstance(node, list):
        for child in node:
            _string_leaves(child, output, depth + 1)
    elif isinstance(node, str):
        output.append(node)


def scan_training_input(value, *, forbidden_texts=()):
    """Return leak reasons for a model-visible training input.

    The scan is deny-by-name for Runtime assembly, future information,
    verification answers, evaluation text and explicit target fields.  JSON
    strings embedded in a message content field are decoded and scanned too.
    """
    reasons = []

    def walk(node, depth=0):
        if depth > 8:
            return
        if isinstance(node, Mapping):
            for key, child in node.items():
                normalized = str(key).strip().lower()
                reason = _FORBIDDEN_INPUT_KEYS.get(normalized)
                if reason:
                    reasons.append(reason)
                walk(child, depth + 1)
        elif isinstance(node, list):
            for child in node:
                walk(child, depth + 1)
        elif isinstance(node, str):
            stripped = node.lstrip()
            if stripped.startswith("{") or stripped.startswith("["):
                try:
                    parsed = json.loads(node)
                except ValueError:
                    parsed = None
                if parsed is not None:
                    walk(parsed, depth + 1)

    walk(value)
    leaves = []
    _string_leaves(value, leaves)
    rendered_parts = [canonical(value) if isinstance(value, (Mapping, list)) else str(value), *leaves]
    for text in forbidden_texts or ():
        if isinstance(text, str) and len(text.strip()) >= 12:
            folded = text.casefold()
            if any(folded in part.casefold() for part in rendered_parts):
                reasons.append("target_leak")
    return list(dict.fromkeys(reasons))


def _verification_from_store(check_refs, store):
    results = []
    if store is None:
        return results
    for ref in check_refs or ():
        if not isinstance(ref, str):
            continue
        try:
            value = store.read(ref)
        except Exception:
            continue
        if isinstance(value, Mapping) and (
                value.get("kind") in {
                    "independent-verification",
                    "real-repo-independent-verification",
                    "layered-verification-result",
                    "bidirectional-independent-verification",
                }
                or value.get("status") in {"PASS", "FAIL", "UNKNOWN"}):
            results.append(copy.deepcopy(dict(value)))
    return results


def normalize_verification(view, *, store=None):
    """Return a canonical verification summary without trusting self-reports."""
    provenance = view.get("provenance") if isinstance(view.get("provenance"), Mapping) else {}
    raw = (provenance.get("independent_verification")
           if isinstance(provenance.get("independent_verification"), Mapping)
           else view.get("independent_verification"))
    candidates = []
    if isinstance(raw, Mapping):
        candidates.append(copy.deepcopy(dict(raw)))
    candidates.extend(_verification_from_store(view.get("check_refs"), store))
    chosen = next((row for row in candidates if row.get("status") not in (None, "MISSING")), None)
    if chosen is None:
        chosen = candidates[0] if candidates else {}
    status = str(chosen.get("status") or "MISSING").upper()
    executed = chosen.get("executed")
    if not isinstance(executed, bool):
        executed = False
    authority = chosen.get("authority")
    checks = chosen.get("checks") if isinstance(chosen.get("checks"), Mapping) else {}
    checks = {str(key): value for key, value in checks.items()}
    test_result = chosen.get("test_result") if isinstance(chosen.get("test_result"), Mapping) else {}
    if str(test_result.get("status") or "").upper() == "PASS":
        checks.setdefault("test_pass", True)
    if str(checks.get("test_status") or "").upper() == "PASS":
        checks.setdefault("test_pass", True)
    if chosen.get("accepted") is True:
        checks.setdefault("test_pass", True)
    evidence_refs = []
    for source in (chosen, raw if isinstance(raw, Mapping) else {}):
        for field in ("evidence_refs", "evidence_ref"):
            value = source.get(field) if isinstance(source, Mapping) else None
            if isinstance(value, list):
                evidence_refs.extend(item for item in value if isinstance(item, str) and item)
            elif isinstance(value, str) and value:
                evidence_refs.append(value)
    for ref in view.get("check_refs") or ():
        if isinstance(ref, str) and ref:
            evidence_refs.append(ref)
    return {
        "status": status,
        "executed": executed,
        "authority": authority,
        "scope": chosen.get("scope") or "candidate_output",
        "verifier": chosen.get("verifier"),
        "task_id": chosen.get("task_id") or view.get("task_id"),
        "role": chosen.get("role") or view.get("source_role"),
        "candidate_id": chosen.get("candidate_id") or view.get("candidate_id"),
        "evidence_refs": list(dict.fromkeys(evidence_refs)),
        "checks": checks,
        "reason": chosen.get("reason") if isinstance(chosen.get("reason"), str) else None,
        "better": copy.deepcopy(chosen.get("better")),
        "worse": copy.deepcopy(chosen.get("worse")),
    }


def _has_source_payload(view):
    if view.get("input_data") not in (None, {}, []):
        return True
    if view.get("output_text") not in (None, ""):
        return True
    if any(view.get(field) for field in (
            "source_view_ref", "projection_ref", "raw_ref", "expanded_ref")):
        return True
    return False


def _claimed_admission(view):
    admission = view.get("admission") if isinstance(view.get("admission"), Mapping) else {}
    state = str(admission.get("state") or "").upper()
    status = str(admission.get("status") or "").upper()
    claimed = (state in {"ADMITTED", "OFFLINE_ADMITTED"}
               or status in {"ADMITTED", "OFFLINE_ADMITTED"}
               or admission.get("admitted") is True
               or admission.get("training_eligible") is True)
    return claimed, state or status


def _strip_training_eligibility(value):
    """Never mutate input; return whether any nested claim is true."""
    claims = False

    def inspect(node):
        nonlocal claims
        if isinstance(node, Mapping):
            if node.get("training_eligible") is True:
                claims = True
            for child in node.values():
                inspect(child)
        elif isinstance(node, list):
            for child in node:
                inspect(child)

    inspect(value)
    return claims


def _role_matches(view, layer):
    source_role = view.get("source_role") or view.get("role")
    if source_role is not None and str(source_role) != str(layer):
        return False
    return True


def _verification_matches(view, verification):
    task_id = view.get("task_id")
    if verification.get("task_id") and task_id and str(verification["task_id"]) != str(task_id):
        return False
    role = verification.get("role")
    if role is not None and str(role) != str(view.get("layer")):
        return False
    candidate_id = view.get("candidate_id")
    if (verification.get("candidate_id") and candidate_id
            and str(verification["candidate_id"]) != str(candidate_id)):
        return False
    return True


def _layer_checks(layer, verification, policy):
    reasons = []
    comparison = verification.get("better") if isinstance(verification.get("better"), Mapping) else None
    if isinstance(comparison, Mapping) and comparison.get("status") == "PASS" and comparison.get("executed") is True:
        # 4b preference/recovery records carry explicit better/worse independent
        # verification instead of a per-role checks map; the comparison gate is
        # enforced by _view_specific_reasons.
        return []
    if layer == "L3":
        test_pass = bool(verification.get("checks", {}).get("test_pass"))
        if not test_pass:
            reasons.append("layer_check_failed:test_pass")
        return reasons
    checks = verification.get("checks") or {}
    if policy.get("reject_on_false_checks"):
        for key, value in checks.items():
            if value is False and not key.startswith("negative_"):
                reasons.append("layer_check_failed:" + key)
    required_any = tuple(policy.get("required_any_checks") or ())
    if required_any and not any(checks.get(key) is True for key in required_any):
        reasons.append("layer_checks_missing:" + ",".join(required_any))
    for key in policy.get("required_true_checks") or ():
        if checks.get(key) is not True:
            reasons.append("layer_check_failed:" + key)
    return reasons


def _common_view_reasons(view):
    """Reuse training_admission.admit_view for the common view-lineage gate."""
    reasons = []
    try:
        index = build_view_source_index([copy.deepcopy(view)])
        reasons.extend(admit_view(view, index))
    except Exception as error:  # defensive: malformed view must not pass
        reasons.append("admission_validation_error:" + type(error).__name__)
    return list(dict.fromkeys(reasons))


def _view_specific_reasons(view, verification, layer):
    reasons = []
    view_type = str(view.get("view_type") or "")
    if view_type == "GROUNDING":
        tool = view.get("tool_observation") if isinstance(view.get("tool_observation"), Mapping) else {}
        refs = tool.get("refs") or []
        if not refs and not view.get("source_refs"):
            reasons.append("missing_grounding_evidence")
    if view_type == "IMPLEMENTATION-FIM":
        assignment = view.get("assignment") if isinstance(view.get("assignment"), Mapping) else {}
        if assignment.get("target_absent_from_input") is not True:
            reasons.append("target_leak")
        if view.get("layer") != "L3":
            reasons.append("view_type_not_allowed_for_layer")
    if view_type in {"REVIEW-PREFERENCE", "RECOVERY"}:
        better = verification.get("better")
        worse = verification.get("worse")
        if isinstance(better, Mapping):
            if better.get("status") != "PASS" or better.get("executed") is not True:
                reasons.append("missing_preference_comparison")
        if isinstance(worse, Mapping):
            if worse.get("executed") is not True:
                reasons.append("missing_preference_comparison")
            if view_type == "RECOVERY":
                if worse.get("status") != "FAIL":
                    reasons.append("missing_recovery_evidence")
                recovery = view.get("recovery") if isinstance(view.get("recovery"), Mapping) else {}
                if not (recovery.get("feedback_ref") or view.get("source_parent_ref")
                        or recovery.get("parent_candidate_ref")):
                    reasons.append("missing_recovery_evidence")
            elif worse.get("status") not in {"PASS", "FAIL"}:
                reasons.append("missing_preference_comparison")
        else:
            # Non-comparison recovery views must still carry an explicit prior
            # state/parent reference, so a bare PASS is never called recovery.
            if view_type == "RECOVERY":
                recovery = view.get("recovery") if isinstance(view.get("recovery"), Mapping) else {}
                if not (recovery.get("feedback_ref") or view.get("source_parent_ref")
                        or recovery.get("parent_candidate_ref")):
                    reasons.append("missing_recovery_evidence")
    if view_type == "DELIVERY":
        teacher = view.get("teacher_generation") if isinstance(view.get("teacher_generation"), Mapping) else {}
        if teacher.get("model_generated") is not True:
            reasons.append("runtime_assembly_not_model_supervision")
    return reasons


def _group_keys(view):
    keys = set()
    for field in ("lineage", "clone_hashes"):
        value = view.get(field) or []
        if isinstance(value, str):
            value = [value]
        for item in value:
            if isinstance(item, str) and item:
                keys.add((field, item))
    for field in ("task_family", "task_id", "trajectory_id", "source_group_id", "group"):
        value = view.get(field)
        if isinstance(value, str) and value:
            keys.add((field, value))
    return keys


def _group_membership(views):
    """Use existing exporter grouping semantics, including union-find."""
    from .dataset_export import groups as exporter_groups
    rows = []
    for view in views:
        rows.append({
            "record_id": view["record_id"],
            "lineage": list(view.get("lineage") or []),
            "clone_hashes": list(view.get("clone_hashes") or []),
            "task_family": str(view.get("task_family") or view.get("task_id") or view["record_id"]),
            "task_id": str(view.get("task_id") or view["record_id"]),
            "trajectory_id": str(view.get("trajectory_id") or view.get("task_id") or view["record_id"]),
        })
    return exporter_groups(rows)


def _recompute_digest(view):
    view = copy.deepcopy(view)
    for field in ("view_ref", "view_digest", "record_digest"):
        view.pop(field, None)
    digest_value = view_record_digest(view)
    view["view_ref"] = digest_value
    view["view_digest"] = digest_value
    view["record_digest"] = digest_value
    return view


def admit_layered_view(view, *, store=None, policies=None):
    """Evaluate one derived view; return a copy with deterministic admission metadata."""
    policies = policies or DEFAULT_LAYER_POLICIES
    if not isinstance(view, Mapping):
        raise TypeError("layered view must be a mapping")
    policies = layer_policies(policies)
    original = copy.deepcopy(dict(view))
    claimed_digest = original.get("view_digest")
    prior_digest_mismatch = False
    if isinstance(claimed_digest, str):
        try:
            prior_digest_mismatch = view_record_digest(original) != claimed_digest
        except Exception:
            prior_digest_mismatch = True

    claimed_admitted, claimed_state = _claimed_admission(original)
    layer = str(original.get("layer") or "").upper()
    view_type = str(original.get("view_type") or "").upper()
    reasons = []
    if original.get("training_eligible") is True or _strip_training_eligibility(original):
        reasons.append("forged_training_eligible")
    if prior_digest_mismatch:
        reasons.append("forged_view_digest")
    if layer not in policies:
        reasons.append("invalid_layer_or_view")
    elif view_type not in policies[layer]["views"]:
        reasons.append("view_type_not_allowed_for_layer")
    if not _role_matches(original, layer):
        reasons.append("cross_layer_mismatch")
    common_reasons = _common_view_reasons(original)
    reasons.extend(common_reasons)

    verification = normalize_verification(original, store=store)
    if not _verification_matches(original, verification):
        reasons.append("cross_layer_mismatch")
    if verification.get("role") is not None and layer and str(verification["role"]) != layer:
        reasons.append("cross_layer_mismatch")

    source_present = _has_source_payload(original)
    if not source_present:
        reasons.append("missing_source_payload")

    input_data = original.get("input_data")
    forbidden_texts = []
    if view_type == "IMPLEMENTATION-FIM" and isinstance(original.get("output_text"), str):
        forbidden_texts.append(original["output_text"])
    if isinstance(original.get("forbidden_visible_texts"), list):
        forbidden_texts.extend(item for item in original["forbidden_visible_texts"] if isinstance(item, str))
    leak_reasons = scan_training_input(input_data, forbidden_texts=forbidden_texts)
    reasons.extend(leak_reasons)
    if isinstance(original.get("prompt_text"), str):
        prompt_reasons = scan_training_input(original["prompt_text"], forbidden_texts=forbidden_texts)
        reasons.extend(prompt_reasons)

    policy = policies.get(layer, DEFAULT_LAYER_POLICIES.get(layer, {}))
    verification_status = verification.get("status", "MISSING")
    executed = verification.get("executed") is True
    authority = verification.get("authority")
    scope = verification.get("scope") or "candidate_output"
    state = "PENDING"

    if source_present and not any(
            reason not in {"missing_independent_verification"} for reason in reasons):
        if verification_status == "MISSING":
            reasons.append("missing_independent_verification")
            state = "PENDING"
        elif verification_status in {"UNKNOWN", "NOT_RUN", "PENDING"} or not executed:
            reasons.append("verification_not_executed" if not executed else "verification_unknown")
            state = "UNKNOWN"
        elif verification_status == "FAIL":
            reasons.append("verification_failed")
            state = "FAILED"
        elif verification_status == "PASS":
            if not verification.get("evidence_refs"):
                reasons.append("missing_independent_verification_evidence")
                state = "REJECTED"
            elif authority not in tuple(policy.get("allowed_authorities") or ()):
                reasons.append("verification_authority_not_independent")
                state = "REJECTED"
            elif scope not in tuple(policy.get("allowed_scopes") or ("candidate_output",)):
                reasons.append("verification_scope_not_allowed")
                state = "REJECTED"
            else:
                checks = _layer_checks(layer, verification, policy)
                reasons.extend(checks)
                if policy.get("model_generated_required") and layer != "L3":
                    teacher = original.get("teacher_generation")
                    if not isinstance(teacher, Mapping) or teacher.get("model_generated") is not True:
                        reasons.append("runtime_assembly_not_model_supervision")
                if layer == "L3" and view_type == "IMPLEMENTATION-FIM":
                    teacher = original.get("teacher_generation") if isinstance(original.get("teacher_generation"), Mapping) else {}
                    if (teacher.get("model_generated") is not True
                            and scope != "fixed_source_integrity"):
                        reasons.append("runtime_assembly_not_model_supervision")
                reasons.extend(_view_specific_reasons(original, verification, layer))
                if not reasons:
                    state = "VERIFIED"
                else:
                    state = "REJECTED"
        else:
            reasons.append("verification_unknown")
            state = "UNKNOWN"

    if not source_present:
        state = "NOT_RUN"
    elif state == "VERIFIED" and reasons:
        state = "REJECTED"
    elif state == "PENDING" and any(
            reason != "missing_independent_verification" for reason in reasons):
        state = "REJECTED"

    if claimed_admitted and state != "ADMITTED":
        if state != "VERIFIED":
            reasons.append("forged_admission")
            state = "REJECTED"
    if state == "VERIFIED":
        state = "ADMITTED"
    if state == "ADMITTED" and any(reason in _GROUP_POISON_REASONS for reason in reasons):
        state = "REJECTED"

    # Forged eligibility or explicit malformed fields always reject, even if a
    # later branch thought the evidence was complete.
    fatal = [reason for reason in reasons if reason in {
        "forged_training_eligible", "forged_admission", "cross_layer_mismatch",
        "invalid_layer_or_view", "view_type_not_allowed_for_layer",
        "runtime_assembly_leak", "future_information_leak", "verification_answer_leak",
        "evaluation_text_leak", "target_leak", "source_index_digest_mismatch",
        "record_digest_mismatch", "forged_view_digest", "missing_license",
        "missing_contamination_evidence", "license_denied", "contamination_excluded",
    }]
    if fatal and state in {"PENDING", "VERIFIED", "ADMITTED"}:
        state = "REJECTED"
    if claimed_admitted and state != "ADMITTED":
        if "forged_admission" not in reasons:
            reasons.append("forged_admission")
        state = "REJECTED"

    reasons = list(dict.fromkeys(reasons))
    state_path = _state_path(source_present=source_present, terminal=state)
    admitted = state == "ADMITTED"
    admission = {
        "state": state,
        "status": "OFFLINE_ADMITTED" if admitted else "NOT_ADMITTED",
        "state_path": state_path,
        "layer": layer,
        "view_type": view_type,
        "training_eligible": False,
        "formal_export_allowed": False,
        "formal_admission": "unchanged",
        "requires_independent_verification": True,
        "soft_evaluation_gate": False,
        "unknown_is_negative": False,
        "negative_sample": bool(verification_status == "FAIL" and executed),
        "runtime_assembly_filtered": True,
        "independent_verification": {
            "status": verification_status,
            "executed": executed,
            "authority": authority,
            "scope": scope,
            "evidence_refs": list(verification.get("evidence_refs") or []),
            "checks": copy.deepcopy(verification.get("checks") or {}),
        },
        "reasons": reasons,
        "source_present": source_present,
        "offline_only": True,
    }
    result = copy.deepcopy(original)
    result["training_eligible"] = False
    result["admission"] = admission
    result = _recompute_digest(result)
    return result


def admit_layered_views(views, *, store=None, policies=None):
    """Evaluate a set of views, including cross-view group isolation."""
    policies = layer_policies(policies)
    materialized = [copy.deepcopy(dict(row)) for row in views]
    admitted = [admit_layered_view(row, store=store, policies=policies)
                for row in materialized]
    if not admitted:
        return []
    mapping = _group_membership(admitted)
    by_group = {}
    for row in admitted:
        by_group.setdefault(mapping[row["record_id"]], []).append(row)

    for group_rows in by_group.values():
        # Explicit split declarations may not cross a shared lineage group.
        declared = {str(row.get("split")) for row in group_rows
                    if isinstance(row.get("split"), str) and row.get("split")}
        if len(declared) > 1:
            for row in group_rows:
                reasons = list(row["admission"].get("reasons") or [])
                reasons.append("same_group_cross_split")
                row["admission"]["state"] = "REJECTED"
                row["admission"]["status"] = "NOT_ADMITTED"
                row["admission"]["reasons"] = list(dict.fromkeys(reasons))
                row["admission"]["state_path"] = _state_path(
                    source_present=row["admission"].get("source_present", True),
                    terminal="REJECTED")
        poisoned = [row for row in group_rows if any(
            reason in _GROUP_POISON_REASONS
            for reason in row["admission"].get("reasons") or [])]
        if poisoned:
            for row in group_rows:
                if row in poisoned:
                    continue
                reasons = list(row["admission"].get("reasons") or [])
                reasons.append("cross_layer_same_group")
                row["admission"]["state"] = "REJECTED"
                row["admission"]["status"] = "NOT_ADMITTED"
                row["admission"]["reasons"] = list(dict.fromkeys(reasons))
                row["admission"]["state_path"] = _state_path(
                    source_present=row["admission"].get("source_present", True),
                    terminal="REJECTED")

    finalized = []
    for row in admitted:
        if row["admission"].get("state") != "ADMITTED":
            row["admission"]["status"] = "NOT_ADMITTED"
        finalized.append(_recompute_digest(row))
    return finalized


class LayeredAdmission:
    """Export-time view admission facade used by dataset_export.export."""

    def __init__(self, views, *, store=None, policies=None):
        self.views = {row["record_id"]: row
                      for row in admit_layered_views(views, store=store, policies=policies)}
        self.offline_only = True

    def view_for(self, record_id):
        return self.views.get(record_id)

    def reject_export_row(self, row):
        if not self.offline_only:
            return "formal_export_still_closed"
        record_id = row.get("record_id")
        view = self.views.get(record_id)
        if view is None:
            return "missing_layered_admission"
        admission = view.get("admission") or {}
        if admission.get("state") != "ADMITTED":
            reasons = admission.get("reasons") or []
            return "layered_not_admitted:" + (reasons[0] if reasons else admission.get("state", "UNKNOWN"))
        if admission.get("training_eligible") is not False or view.get("training_eligible") is not False:
            return "forged_training_eligible"
        if admission.get("formal_export_allowed") is not False:
            return "formal_export_still_closed"
        if str(row.get("terminal") or "").upper() != "PASS":
            return "layered_terminal_not_pass"
        prompt = row.get("prompt")
        prompt_reasons = scan_training_input(prompt)
        target = view.get("output_text")
        if isinstance(target, str) and len(target.strip()) >= 12:
            prompt_reasons.extend(scan_training_input(prompt, forbidden_texts=[target]))
        if prompt_reasons:
            return prompt_reasons[0]
        return None
