"""Offline formal-policy decision boundary for P0-03b.

The caller supplies trusted Selection, receipts, authorization and row data.
This module checks their consistency; it cannot authenticate their origin or
grant production permission. It performs no I/O and never exports training
records. Read-only imports: common.schema.digest, profile_binding,
profile_registry.Selection, and verification_receipts.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .common.schema import digest
from .profile_binding import validate_row_binding
from .profile_registry import ProfileRegistryError, Selection
from .verification_receipts import (
    BUSINESS, COMPILE_TYPE, DOMAINS, FIDELITY, FIXED_SOURCE_SCOPE,
    PROVENANCE, SOURCE_INTEGRITY, SYNTAX, STATUS_NOT_APPLICABLE, STATUS_PASS,
    VerificationReceipt, VerificationReceiptError, profile_build_from_selection,
    receipt_from_dict, validate_comparison, derive_comparison_result,
    validate_receipt,
)

POLICY_VERSION = "minari-production-policy-0.1"
CLOSED = "closed"
RAW_ONLY = "raw_only"
OFFLINE_REVERIFY = "offline_reverify"
SMALL_BATCH_APPROVED = "small_batch_approved"
EXPANDED_APPROVED = "expanded_approved"
STATES = (CLOSED, RAW_ONLY, OFFLINE_REVERIFY,
          SMALL_BATCH_APPROVED, EXPANDED_APPROVED)
APPROVED_STATES = (SMALL_BATCH_APPROVED, EXPANDED_APPROVED)


@dataclass(frozen=True)
class ViewPolicy:
    scope: str
    clause: str
    required_domains: tuple[str, ...]

    @property
    def na_policies(self):
        return {domain: f"{POLICY_VERSION}:{self.clause}:na:{domain}"
                for domain in DOMAINS if domain not in self.required_domains}


_BASIC = (SOURCE_INTEGRITY, FIDELITY, BUSINESS, PROVENANCE)
_STRUCTURED = (SOURCE_INTEGRITY, SYNTAX, FIDELITY, BUSINESS, PROVENANCE)
VIEW_POLICIES = {
    "INTERACTION": ViewPolicy("role_output", "target_route_and_permission", _BASIC),
    "GROUNDING": ViewPolicy("role_output", "authorized_facts_and_obligations", _STRUCTURED),
    "REASONING": ViewPolicy("role_output", "independent_behavior_plan", _STRUCTURED),
    "IMPLEMENTATION-FIM": ViewPolicy("candidate_output", "independent_candidate_business", DOMAINS),
    "REVERSE_TRANSLATION": ViewPolicy("role_output", "independent_behavior_correspondence", _STRUCTURED),
    "RECOVERY": ViewPolicy("candidate_output", "attributable_parent_child", DOMAINS),
    "DELIVERY": ViewPolicy("role_output", "visible_evidence_and_model_output", _BASIC),
    "REVIEW-PREFERENCE": ViewPolicy("candidate_output", "reproducible_pairwise_preference", DOMAINS),
}


def _reject(code, *, view=None, domain=None, clause=None, **details):
    return {"accepted": False, "code": code, "view": view, "domain": domain,
            "clause": clause, "details": details, "manifest": None,
            "training_eligible": False}


def _receipt(value):
    if isinstance(value, VerificationReceipt):
        validate_receipt(value)
        return value
    return receipt_from_dict(value)


def permission_key(selection, build_config_family, task_kind, view):
    """A permission cell; exact build digest remains on every receipt."""
    return (selection.rules_digest, build_config_family, task_kind, view,
            POLICY_VERSION)


def _check_index(row, receipt, policy):
    index = row.get("evidence_index")
    if not isinstance(index, Mapping) or set(index) != set(policy.required_domains):
        return _reject("EVIDENCE_INDEX_MISSING", view=row["view"],
                       clause=policy.clause)
    for domain in policy.required_domains:
        entry = index[domain]
        if not isinstance(entry, Mapping) or set(entry) != {
                "receipt_digest", "scope", "clause_id"}:
            return _reject("EVIDENCE_INDEX_INVALID", view=row["view"],
                           domain=domain, clause=policy.clause)
        if (entry["receipt_digest"] != receipt.receipt_digest
                or entry["scope"] != receipt.scope
                or entry["clause_id"] != policy.clause):
            return _reject("EVIDENCE_INDEX_MISMATCH", view=row["view"],
                           domain=domain, clause=policy.clause)
    return None


def _check_one(row, selection, receipt, policy):
    view = row["view"]
    try:
        validate_row_binding(row, selection)
    except ProfileRegistryError as exc:
        return _reject(exc.code, view=view, clause=policy.clause, **exc.details)
    if receipt.subject.to_dict() != row.get("subject"):
        return _reject("SUBJECT_MISMATCH", view=view, clause=policy.clause)
    try:
        expected_profile = profile_build_from_selection(selection)
    except VerificationReceiptError as exc:
        return _reject(exc.code, view=view, clause=policy.clause, **exc.details)
    if receipt.profile_build != expected_profile:
        return _reject("PROFILE_BUILD_MISMATCH", view=view, clause=policy.clause)
    if receipt.scope == FIXED_SOURCE_SCOPE:
        return _reject("FIXED_SOURCE_ONLY", view=view, domain=BUSINESS,
                       clause=policy.clause)
    if receipt.scope != policy.scope or row.get("scope") != policy.scope:
        return _reject("SCOPE_MISMATCH", view=view, clause=policy.clause)
    if policy.clause not in receipt.clause_ids:
        return _reject("CLAUSE_MISSING", view=view, clause=policy.clause)
    for domain in DOMAINS:
        status = receipt.domains[domain]
        if domain in policy.required_domains:
            if status != STATUS_PASS:
                return _reject("DOMAIN_NOT_PASS", view=view, domain=domain,
                               clause=policy.clause, status=status)
        elif (status != STATUS_NOT_APPLICABLE
              or receipt.not_applicable_policies.get(domain)
              != policy.na_policies[domain]):
            return _reject("POLICY_NOT_DECLARED", view=view, domain=domain,
                           clause=policy.clause)
    if receipt.result != "PASS":
        return _reject("RECEIPT_NOT_PASS", view=view, clause=policy.clause,
                       result=receipt.result)
    return _check_index(row, receipt, policy)


def decide(row, selection, receipt, *, authorization=None, production_enabled=False,
           control_receipt=None, comparison_evidence=None, parent_receipt=None):
    """Decide one formal-policy candidate, without granting export permission.

    ``authorization`` is a caller supplied record with key/state/approval_ref/
    split_group. The caller must source it from a trusted authority. An absent
    switch or permission cell is closed. Every path uses the same row/receipt
    checks before view-specific pair or parent checks.
    """
    view = row.get("view") if isinstance(row, Mapping) else None
    if production_enabled is not True:
        return _reject("PRODUCTION_CLOSED", view=view)
    policy = VIEW_POLICIES.get(view) if isinstance(view, str) else None
    if policy is None:
        return _reject("UNKNOWN_VIEW", view=view)
    if not isinstance(selection, Selection):
        return _reject("INVALID_SELECTION", view=view, clause=policy.clause)
    if not isinstance(row, Mapping) or not all(
            isinstance(row.get(field), str) and row[field]
            for field in ("record_id", "build_config_family", "task_kind",
                          "split_group", "scope")):
        return _reject("INVALID_ROW", view=view, clause=policy.clause)
    expected_key = permission_key(selection, row["build_config_family"],
                                  row["task_kind"], view)
    if not isinstance(authorization, Mapping):
        return _reject("AUTHORIZATION_MISSING", view=view, clause=policy.clause)
    if authorization.get("key") != expected_key:
        return _reject("AUTHORIZATION_KEY_MISMATCH", view=view,
                       clause=policy.clause)
    state = authorization.get("state", CLOSED)
    if state not in STATES:
        return _reject("AUTHORIZATION_STATE_INVALID", view=view,
                       clause=policy.clause)
    if state not in APPROVED_STATES:
        return _reject("PERMISSION_NOT_APPROVED", view=view,
                       clause=policy.clause, state=state)
    if not isinstance(authorization.get("approval_ref"), str) or not authorization["approval_ref"]:
        return _reject("AUTHORIZATION_MISSING", view=view, clause=policy.clause)
    if authorization.get("split_group") != row["split_group"]:
        return _reject("GROUP_CONFLICT", view=view, clause=policy.clause)
    try:
        main = _receipt(receipt)
    except VerificationReceiptError as exc:
        return _reject(exc.code, view=view, clause=policy.clause, **exc.details)
    checked = _check_one(row, selection, main, policy)
    if checked is not None:
        return checked

    evidence_digests = {"candidate": main.receipt_digest}
    if view == "REVIEW-PREFERENCE":
        if control_receipt is None or comparison_evidence is None:
            return _reject("COMPARISON_EVIDENCE_MISSING", view=view,
                           clause=policy.clause)
        try:
            control = _receipt(control_receipt)
            if row.get("control_subject") != control.subject.to_dict():
                return _reject("WRONG_SIDE_SUBJECT", view=view,
                               clause=policy.clause)
            control_row = dict(row, subject=control.subject.to_dict(),
                               evidence_index=row.get("control_evidence_index"))
            checked = _check_one(control_row, selection, control, policy)
            if checked is not None:
                return checked
            validate_comparison(control, main, comparison_evidence)
            if (control.subject.task != main.subject.task
                    or control.case_selection != main.case_selection):
                return _reject("COMPARISON_INPUT_MISMATCH", view=view,
                               clause=policy.clause)
            if derive_comparison_result(control, main, comparison_evidence) != "PASS":
                return _reject("COMPARISON_NOT_PASS", view=view,
                               clause=policy.clause)
        except VerificationReceiptError as exc:
            return _reject(exc.code, view=view, clause=policy.clause, **exc.details)
        evidence_digests["control"] = control.receipt_digest
    elif view == "RECOVERY":
        if parent_receipt is None:
            return _reject("PARENT_EVIDENCE_MISSING", view=view,
                           clause=policy.clause)
        try:
            parent = _receipt(parent_receipt)
        except VerificationReceiptError as exc:
            return _reject(exc.code, view=view, clause=policy.clause, **exc.details)
        if (parent.result != "FAIL" or parent.domains[BUSINESS] != "FAIL"
                or parent.execution_status != "COMPLETED"
                or parent.subject.candidate != main.subject.parent_version
                or parent.subject.task != main.subject.task
                or parent.scope != main.scope
                or parent.clause_ids != main.clause_ids
                or parent.profile_build != main.profile_build
                or parent.environment != main.environment):
            return _reject("PARENT_CHILD_CHAIN_INVALID", view=view,
                           domain=BUSINESS, clause=policy.clause)
        evidence_digests["parent"] = parent.receipt_digest

    try:
        record_digest = digest(dict(row))
    except (TypeError, ValueError):
        return _reject("INVALID_ROW", view=view, clause=policy.clause)
    content = {
        "schema_version": "minari-production-manifest-candidate-0.1",
        "record_id": row["record_id"], "record_digest": record_digest,
        "receipt_digests": evidence_digests,
        "profile_build_digest": main.profile_build_digest,
        "selection_digest": selection.selection_digest,
        "permission_key": list(expected_key), "approval_ref": authorization["approval_ref"],
        "permission_state": state, "split_group": row["split_group"],
        "policy_version": POLICY_VERSION, "view": view,
        "training_eligible": False,
    }
    manifest = dict(content, manifest_digest=digest(content))
    return {"accepted": True, "code": "POLICY_CANDIDATE_PASS", "view": view,
            "domain": None, "clause": policy.clause,
            "details": {"receipt_digest": main.receipt_digest,
                        "policy_version": POLICY_VERSION},
            "manifest": manifest, "training_eligible": False}


def validate_manifest_row(row, manifest, *, policy_version=POLICY_VERSION):
    """Validate an indexed row at consumption time; still no training grant."""
    if not isinstance(manifest, Mapping):
        return _reject("MANIFEST_MISSING")
    expected_fields = {"schema_version", "record_id", "record_digest",
                       "receipt_digests", "profile_build_digest",
                       "selection_digest", "permission_key", "approval_ref",
                       "permission_state", "split_group", "policy_version",
                       "view", "training_eligible", "manifest_digest"}
    if set(manifest) != expected_fields or manifest.get("training_eligible") is not False:
        return _reject("MANIFEST_INVALID")
    content = {key: value for key, value in manifest.items()
               if key != "manifest_digest"}
    try:
        if digest(content) != manifest["manifest_digest"]:
            return _reject("MANIFEST_DIGEST_MISMATCH")
        if (not isinstance(row, Mapping) or row.get("training_eligible") is not False
                or manifest["record_id"] != row.get("record_id")
                or manifest["record_digest"] != digest(dict(row))):
            return _reject("RECORD_DIGEST_MISMATCH")
    except (TypeError, ValueError):
        return _reject("MANIFEST_INVALID")
    if (manifest["policy_version"] != policy_version
            or manifest["policy_version"] != POLICY_VERSION):
        return _reject("MANIFEST_STALE")
    if (manifest["view"] != row.get("view")
            or manifest["split_group"] != row.get("split_group")):
        return _reject("MANIFEST_ROW_MISMATCH")
    index = row.get("evidence_index")
    binding = row.get("profile_binding")
    if (not isinstance(index, Mapping) or not isinstance(binding, Mapping)
            or not isinstance(manifest["receipt_digests"], Mapping)
            or not index or any(not isinstance(entry, Mapping) for entry in index.values())
            or any(entry.get("receipt_digest") != manifest["receipt_digests"].get("candidate")
                   for entry in index.values())
            or manifest["selection_digest"] != binding.get("selection_digest")):
        return _reject("MANIFEST_EVIDENCE_MISMATCH")
    if manifest["view"] == "REVIEW-PREFERENCE":
        control_index = row.get("control_evidence_index")
        if (not isinstance(control_index, Mapping) or not control_index
                or any(not isinstance(entry, Mapping)
                       or entry.get("receipt_digest") != manifest["receipt_digests"].get("control")
                       for entry in control_index.values())):
            return _reject("MANIFEST_EVIDENCE_MISMATCH")
    return {"accepted": True, "code": "MANIFEST_ROW_VALID",
            "training_eligible": False}
