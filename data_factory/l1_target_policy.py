"""P1-03 per-target L1 eligibility policy and recomputable contract vectors.

The frozen B.6 interface is ``evaluate_l1_eligibility(subject_ref, target_id,
evidence_context, policy_version)`` and produces the closed
``minari.l1-target-eligibility/1`` receipt.  The policy is intentionally pure:
it never writes a Store, never synthesizes an A6 role row, never grants formal
training and never changes the frozen BIR/BCS/Primitive/Validator contracts.

Targets are one of the four initially registered purposes:

* ``autonomous_decomposition`` -- actual L1 split/assignment/structural
  revision supervision is always ``ISOLATE`` (even autonomous + independent
  PASS).
* ``requirement_recognition`` -- needs a recorded actual action, the original
  visible input, independent per-target and omission judgments and independent
  role evidence.
* ``formalization`` -- needs the actual formalization output, an authorized
  validator, semantic coverage and independent evidence; post-hoc BIR
  translation is never model supervision.
* ``contract_construction`` -- needs independent obligations/scope/ports/
  constraints alignment whose evidence is locatable independently of a split or
  revision action.

Only ``REVIEW_CANDIDATE`` has ``review_only=true`` and it never grants training:
``training_eligible`` is a constant false and formal consumption always returns
zero rows.  Current API visibility is checked by the contract consumer and is
not implied by an eligibility receipt.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
import re
from types import MappingProxyType
from typing import Any

from .common.schema import canonical, digest
from . import node_export
from .lineage_registry import group_id_from_basis

SCHEMA_VERSION = "minari.l1-target-eligibility/1"
POLICY_VERSION = "l1-target-policy/1"
SUPPORTED_POLICY_VERSIONS = (POLICY_VERSION,)
CONSUMER_CONTRACT_SCHEMA = "minari.l1-target-eligibility-consumption/1"
VIEW_SCHEMA = "minari.l1-target-eligibility-view/1"

DECISIONS = ("ISOLATE", "INSUFFICIENT", "REVIEW_CANDIDATE")
TARGETS = (
    "autonomous_decomposition",
    "requirement_recognition",
    "formalization",
    "contract_construction",
)
ORIGINS = (
    "autonomous_model",
    "deterministic_runtime",
    "fixed_template_control",
    "scripted_or_mock",
    "human_filled",
    "unknown",
)
BOUNDARY = {
    "training_eligible": False,
    "production_enabled": False,
    "formal_export": False,
}
RECEIPT_FIELDS = (
    "schema_version",
    "row_or_subject_ref",
    "target_id",
    "policy_version",
    "origin_class",
    "source_inheritance_ref",
    "role_evidence_refs",
    "objective_evidence_refs",
    "decision",
    "reason_codes",
    "review_only",
    "training_eligible",
)
NON_TARGET_EVIDENCE_PREFIXES = ("root:", "audit:", "oracle:", "holdout:")
_HEX64 = re.compile(r"^[a-f0-9]{64}$")

# Mirrors node_export._origin_for_source / build_guarded_role_view provenance
# semantics.  The source kind is authoritative; a row's self-reported
# origin_class can never upgrade a template/script/external translation.
_SOURCE_KIND_ORIGINS = MappingProxyType({
    "autonomous_model": "autonomous_model",
    "offline_scripted": "scripted_or_mock",
    "offline_http_fixture": "scripted_or_mock",
    "fixed_template_control": "fixed_template_control",
})

_TARGET_SPEC_DATA = {
    "autonomous_decomposition": {
        "purpose": "autonomous_l1_decomposition",
        "a6_actions": ("l1_split", "l1_revision"),
        "policy": "always_isolate",
        "required_evidence": (),
    },
    "requirement_recognition": {
        "purpose": "specialized_requirement_recognition",
        "a6_actions": ("l1_direct",),
        "policy": "per_target_review_candidate",
        "required_evidence": (
            "recorded", "original_visible", "per_target_judgment",
            "omission_judgment",
        ),
    },
    "formalization": {
        "purpose": "specialized_formalization",
        "a6_actions": ("l2_behavior",),
        "policy": "per_target_review_candidate",
        "required_evidence": (
            "actual_output", "validator_authorized", "semantic_coverage",
            "independent_evidence",
        ),
    },
    "contract_construction": {
        "purpose": "specialized_contract_construction",
        "a6_actions": ("l1_direct",),
        "policy": "per_target_review_candidate",
        "required_evidence": (
            "independent_alignment", "independent_location",
        ),
    },
}
TARGET_SPECS = MappingProxyType({
    name: MappingProxyType({
        "purpose": spec["purpose"],
        "a6_actions": tuple(spec["a6_actions"]),
        "policy": spec["policy"],
        "required_evidence": tuple(spec["required_evidence"]),
    })
    for name, spec in _TARGET_SPEC_DATA.items()
})
REGISTERED_TARGETS = tuple(TARGETS)
_ALL_A6_ACTIONS = frozenset(
    action for actions in node_export.A6_ROLE_ACTIONS.values() for action in actions
)
_SPLIT_ACTION_MARKERS = frozenset({
    "l1_split", "l1_revision", "split", "revision", "decomposition",
    "decomposition_root", "decomposition_recursive", "decomposition_revision",
    "structural_revision", "structure_revision", "assignment", "allocation",
    "decompose",
})
_DECOMPOSITION_PAYLOAD_KEYS = (
    "split_parts", "parts", "children", "graph_delta", "child_assignments",
    "assignments", "obligation_assignments", "added_children", "removed_children",
    "replaced_children", "retained_children", "duties", "decomposition_output",
    "contract_revision", "structure_revision",
)
_ROOT_OR_PRIOR_ONLY_KEYS = (
    "root_pass_only", "only_root_pass", "prior_round_only",
    "only_prior_round_pass", "only_prior_or_root_pass",
)


class L1EligibilityError(ValueError):
    """Fail-closed policy/contract rejection with a stable reason code."""

    def __init__(self, reason_code: str, detail: str = ""):
        self.reason_code = reason_code
        self.detail = detail
        super().__init__(reason_code + (f": {detail}" if detail else ""))


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else MappingProxyType({})


def _string_list(value: Any, *, sort_unique: bool = False) -> list[str] | None:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        return None
    result: list[str] = []
    for item in value:
        if not _nonempty(item):
            return None
        result.append(item)
    return sorted(set(result)) if sort_unique else list(result)


def _normalize_refs(value: Any, field: str) -> list[str]:
    result = _string_list(value, sort_unique=True)
    if result is None:
        raise L1EligibilityError(f"invalid_{field}")
    return result


def _origin_from_source_kind(source_kind: Any) -> str:
    if not isinstance(source_kind, str):
        return "unknown"
    return _SOURCE_KIND_ORIGINS.get(source_kind, "unknown")


def _target_spec(target_id: str) -> Mapping[str, Any]:
    if target_id not in TARGET_SPECS:
        raise L1EligibilityError("unregistered_target", str(target_id))
    return TARGET_SPECS[target_id]


def registered_targets() -> tuple[str, ...]:
    """Return the closed initial target registration in frozen order."""
    return REGISTERED_TARGETS


def policy_descriptor() -> dict[str, Any]:
    """Return a JSON-safe descriptor of the frozen policy and target registry."""
    return {
        "schema_version": SCHEMA_VERSION,
        "policy_version": POLICY_VERSION,
        "supported_policy_versions": list(SUPPORTED_POLICY_VERSIONS),
        "registered_targets": list(REGISTERED_TARGETS),
        "decisions": list(DECISIONS),
        "origins": list(ORIGINS),
        "targets": {
            name: {
                "purpose": spec["purpose"],
                "a6_actions": list(spec["a6_actions"]),
                "policy": spec["policy"],
                "required_evidence": list(spec["required_evidence"]),
            }
            for name, spec in TARGET_SPECS.items()
        },
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
    }


def _validate_policy_version(policy_version: str) -> None:
    if policy_version not in SUPPORTED_POLICY_VERSIONS:
        raise L1EligibilityError("unsupported_policy_version", str(policy_version))


def _forbidden_evidence_refs(refs: Sequence[str]) -> list[str]:
    return sorted({
        ref for ref in refs
        if isinstance(ref, str) and ref.startswith(NON_TARGET_EVIDENCE_PREFIXES)
    })


def _root_or_prior_only(*mappings: Mapping[str, Any]) -> bool:
    for mapping in mappings:
        for key in _ROOT_OR_PRIOR_ONLY_KEYS:
            if mapping.get(key) is True:
                return True
        if mapping.get("evidence_scope") in ("root_task", "root", "prior_round"):
            return True
    return False


def _subject_for(evidence_context: Mapping[str, Any]) -> dict[str, Any]:
    raw = evidence_context.get("subject")
    if isinstance(raw, Mapping):
        return deepcopy(dict(raw))
    # Contract callers may place the subject fields directly on the context;
    # copy only known subject keys so context-level evidence never becomes an
    # implicit target assertion.
    keys = (
        "role", "row_kind", "action", "action_ref", "origin_class",
        "native_action", "visible_input", "license_allowed", "no_train",
        "contamination_clear", "scope_match", "independent_role_conclusion",
        "derived_from_split", "same_split_output", "split_or_revision_only",
        "a6_representation", "group_basis", "component_id", "group_id",
        "source_kind", "provenance", "candidate_digest", "subject_digest",
        "record", "output_kind", "source_output_kind", "target_judgments",
        "visible_targets", "judged_targets",
    )
    return {key: deepcopy(evidence_context[key]) for key in keys
            if key in evidence_context}


def _resolve_origin(
    evidence_context: Mapping[str, Any], subject: Mapping[str, Any],
) -> tuple[str, set[str], set[str]]:
    isolate: set[str] = set()
    insufficient: set[str] = set()
    source_kind = evidence_context.get("source_kind")
    if source_kind is None and isinstance(subject.get("provenance"), Mapping):
        source_kind = subject["provenance"].get("source_kind")
    if source_kind is None:
        source_kind = subject.get("source_kind")
    actual = (
        evidence_context.get("actual_origin")
        if evidence_context.get("actual_origin") is not None
        else evidence_context.get("origin_class")
        if evidence_context.get("origin_class") is not None
        else subject.get("origin_class")
        if subject.get("origin_class") is not None
        else None
    )
    if source_kind is not None:
        derived = _origin_from_source_kind(source_kind)
        if actual is not None and actual not in ORIGINS:
            actual = "unknown"
        if actual is not None and actual != derived:
            isolate.add("origin_mismatch")
        # The provenance source kind is authoritative: an unrecognized source
        # kind cannot inherit a previously claimed autonomous origin.
        actual = derived
    if actual is None:
        actual = "unknown"
    if actual not in ORIGINS:
        actual = "unknown"
        insufficient.add("invalid_origin_class")
    external = (
        evidence_context.get("external_source") is True
        or subject.get("external_source") is True
        or evidence_context.get("provenance_class") in (
            "external_translation", "external_candidate", "template",
        )
        or subject.get("provenance_class") in (
            "external_translation", "external_candidate", "template",
        )
    )
    if external and actual == "autonomous_model":
        actual = "unknown"
        isolate.add("external_source_cannot_claim_native_origin")
    claimed = (
        evidence_context.get("claimed_origin_class")
        if evidence_context.get("claimed_origin_class") is not None
        else evidence_context.get("claimed_origin")
        if evidence_context.get("claimed_origin") is not None
        else subject.get("claimed_origin_class")
        if subject.get("claimed_origin_class") is not None
        else subject.get("claimed_origin")
    )
    if claimed is not None and claimed != actual:
        isolate.add("origin_mismatch")
    if subject.get("origin_claim") in ("native", "autonomous_model", "actual_model_output") \
            and actual != "autonomous_model":
        isolate.add("origin_mismatch")
    return actual, isolate, insufficient


def _snapshot_component(
    snapshot: Mapping[str, Any], context: Mapping[str, Any],
    source_inheritance: Mapping[str, Any], subject: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, set[str]]:
    reasons: set[str] = set()
    if snapshot.get("schema") != "minari.lineage-registry/1" or snapshot.get("ok") is not True:
        reasons.add("lineage_snapshot_unverified")
        return None, reasons
    for flag in BOUNDARY:
        if snapshot.get(flag) is not False:
            reasons.add("lineage_snapshot_boundary_violation")
    state_digest = snapshot.get("state_digest")
    if not isinstance(state_digest, str) or not _HEX64.fullmatch(state_digest):
        reasons.add("lineage_snapshot_unverified")
    expected_ref = "lineage-registry:" + str(state_digest)
    if snapshot.get("registry_snapshot_ref") != expected_ref:
        reasons.add("lineage_snapshot_unverified")
    snapshot_block = _mapping(snapshot.get("snapshot"))
    if (snapshot_block.get("registry_digest") != state_digest
            or snapshot_block.get("state_digest") != state_digest):
        reasons.add("lineage_snapshot_unverified")
    expected = (
        context.get("expected_registry_snapshot_ref")
        or context.get("expected_snapshot_ref")
    )
    if expected is not None and expected != snapshot.get("registry_snapshot_ref"):
        reasons.add("lineage_snapshot_stale")
    components = snapshot.get("components")
    if not isinstance(components, list):
        reasons.add("lineage_snapshot_unverified")
        return None, reasons
    component_id = (
        context.get("component_id")
        or source_inheritance.get("component_id")
        or subject.get("component_id")
    )
    group_id = (
        context.get("group_id")
        or source_inheritance.get("group_id")
        or subject.get("group_id")
    )
    candidates: list[dict[str, Any]] = []
    if component_id is not None:
        candidates = [item for item in components
                      if isinstance(item, Mapping)
                      and item.get("component_id") == component_id]
    elif group_id is not None:
        candidates = [item for item in components
                      if isinstance(item, Mapping) and item.get("group_id") == group_id]
    elif len(components) == 1:
        candidates = [components[0]] if isinstance(components[0], Mapping) else []
    else:
        reasons.add("lineage_component_unbound")
        return None, reasons
    if not candidates:
        reasons.add("lineage_component_missing")
        return None, reasons
    if len(candidates) > 1:
        reasons.add("lineage_component_ambiguous")
        return None, reasons
    component = deepcopy(dict(candidates[0]))
    basis = _mapping(component.get("group_basis"))
    try:
        derived_group = group_id_from_basis(basis)
    except Exception:
        derived_group = None
    if (not basis or component.get("group_id") != basis.get("group_id")
            or derived_group != component.get("group_id")):
        reasons.add("lineage_snapshot_unverified")
        return component, reasons
    if component.get("status") == "conflict":
        reasons.add("lineage_component_conflict")
    elif component.get("status") != "verified":
        reasons.add("lineage_status_" + str(component.get("status") or "unverified"))
    if component.get("basis_complete") is not True:
        reasons.add("lineage_basis_incomplete")
    if component.get("rights_verified") is not True:
        reasons.add("source_rights_unverified")
    if component.get("contamination_status") != "clear":
        reasons.add("source_contamination_unverified")
    if component.get("usage_class") != "internal":
        reasons.add("usage_class_not_internal")
    if component.get("effective_internal_group") is not True:
        reasons.add("not_effective_internal_group")
    if component.get("controlled_standin") is True:
        reasons.add("controlled_standin_training_prohibited")
    if component.get("quarantined") is True:
        reasons.add("lineage_component_quarantined")
    if component.get("conflict_ids"):
        reasons.add("lineage_component_conflict")
    if component.get("component_id") in (snapshot.get("locked_components") or []):
        reasons.add("lineage_component_locked")
    return component, reasons


def _inspect_source(
    evidence_context: Mapping[str, Any], subject: Mapping[str, Any], *,
    subject_ref: str, target_id: str,
) -> dict[str, Any]:
    isolate: set[str] = set()
    insufficient: set[str] = set()
    facts: dict[str, bool | None] = {
        "license_allowed": None,
        "no_train": None,
        "contamination_clear": None,
    }
    snapshot = evidence_context.get("lineage_snapshot")
    if snapshot is None and subject.get("lineage_snapshot") is not None:
        snapshot = subject.get("lineage_snapshot")
    source_inheritance = evidence_context.get("source_inheritance")
    if source_inheritance is None and subject.get("source_inheritance") is not None:
        source_inheritance = subject.get("source_inheritance")
    if source_inheritance is not None and not isinstance(source_inheritance, Mapping):
        isolate.add("source_inheritance_unverified")
        source_inheritance = None
    source_inheritance = dict(source_inheritance) if source_inheritance is not None else {}
    component: dict[str, Any] | None = None
    snapshot_ref: str | None = None

    if snapshot is not None:
        if not isinstance(snapshot, Mapping):
            isolate.add("lineage_snapshot_unverified")
        else:
            snapshot = dict(snapshot)
            component, reasons = _snapshot_component(
                snapshot, evidence_context, source_inheritance, subject,
            )
            isolate.update(reasons)
            snapshot_ref = snapshot.get("registry_snapshot_ref")
            if component is not None:
                internal = (
                    component.get("status") == "verified"
                    and component.get("rights_verified") is True
                    and component.get("effective_internal_group") is True
                    and component.get("usage_class") == "internal"
                    and component.get("controlled_standin") is not True
                )
                facts["license_allowed"] = internal
                facts["no_train"] = not internal
                facts["contamination_clear"] = (
                    component.get("contamination_status") == "clear"
                )

    registry = evidence_context.get("lineage_registry")
    if registry is not None and snapshot is not None and isinstance(snapshot, Mapping):
        try:
            current = registry.readback(
                expected_snapshot_ref=snapshot.get("registry_snapshot_ref")
                if evidence_context.get("expected_registry_snapshot_ref") is not None
                else None,
            )
            if current.get("state_digest") != snapshot.get("state_digest"):
                isolate.add("lineage_snapshot_mismatch")
            if component is not None:
                current_components = {
                    item.get("component_id"): item
                    for item in current.get("components") or []
                    if isinstance(item, Mapping)
                }
                current_component = current_components.get(component.get("component_id"))
                if canonical(current_component) != canonical(component):
                    isolate.add("lineage_snapshot_mismatch")
        except Exception as error:  # fail closed without leaking exception detail
            code = "lineage_snapshot_stale" if "stale" in str(error) else "lineage_snapshot_unverified"
            isolate.add(code)

    if source_inheritance:
        status = source_inheritance.get("status")
        if status != "verified":
            isolate.add("source_inheritance_unverified")
            facts.update(license_allowed=False, no_train=True, contamination_clear=False)
        else:
            gate = source_inheritance.get("effective_gate")
            if isinstance(gate, Mapping):
                if gate.get("formal_training_allowed") is not False:
                    isolate.add("formal_training_gate_must_be_false")
                if gate.get("audit_read_allowed") is False:
                    isolate.add("audit_read_not_allowed")
            if source_inheritance.get("reserved_set_refs"):
                isolate.add("reserved_set_training_prohibited")
                facts["no_train"] = True
            if source_inheritance.get("training_prohibited") is True:
                isolate.add("source_training_prohibited")
                facts["no_train"] = True
            elif source_inheritance.get("training_prohibited") is False:
                facts["no_train"] = False
            if source_inheritance.get("usage_class") not in (None, "internal"):
                isolate.add("usage_class_not_internal")
                facts["license_allowed"] = False
            if source_inheritance.get("basis_complete") is False:
                isolate.add("lineage_basis_incomplete")
            if source_inheritance.get("rights_verified") is False:
                isolate.add("source_rights_unverified")
                facts["license_allowed"] = False
            if source_inheritance.get("contamination_status") in ("restricted", "unknown"):
                isolate.add("source_contamination_unverified")
                facts["contamination_clear"] = False
            if source_inheritance.get("controlled_standin") is True:
                isolate.add("controlled_standin_training_prohibited")
                facts["no_train"] = True
            if source_inheritance.get("provenance_classes"):
                provenance_classes = set(source_inheritance.get("provenance_classes") or [])
                if provenance_classes & {
                    "controlled_standin", "fixture", "mock", "synthetic_standin",
                    "controlled_substitute",
                }:
                    isolate.add("controlled_standin_training_prohibited")
                    facts["no_train"] = True
            if source_inheritance.get("reason_codes"):
                isolate.add("source_inheritance_unverified")
            metadata = source_inheritance.get("source_metadata")
            if metadata is not None:
                if not isinstance(metadata, list) or not metadata:
                    isolate.add("source_inheritance_unverified")
                    facts.update(license_allowed=False, no_train=True,
                                 contamination_clear=False)
                else:
                    verified_metadata = True
                    for item in metadata:
                        if not isinstance(item, Mapping):
                            verified_metadata = False
                            continue
                        if item.get("license_status") != "recorded" or not _nonempty(item.get("license")):
                            isolate.add("license_denied")
                            verified_metadata = False
                        permissions = item.get("permissions")
                        if not isinstance(permissions, list) or not permissions:
                            isolate.add("permission_denied")
                            verified_metadata = False
                        if item.get("contamination_status") != "clear":
                            isolate.add("source_contamination_unverified")
                            verified_metadata = False
                        if item.get("training_prohibited") is not False:
                            isolate.add("source_training_prohibited")
                            verified_metadata = False
                        if item.get("reserved_set_refs"):
                            isolate.add("reserved_set_training_prohibited")
                            verified_metadata = False
                    facts["license_allowed"] = verified_metadata
                    facts["no_train"] = not verified_metadata
                    facts["contamination_clear"] = verified_metadata
            elif (source_inheritance.get("training_prohibited") is False
                  and source_inheritance.get("usage_class", "internal") == "internal"
                  and not source_inheritance.get("reserved_set_refs")
                  and not source_inheritance.get("reason_codes")):
                # P1-02 LineageRegistry.source_inheritance() verified branch:
                # status == verified and training_prohibited == false.
                facts["license_allowed"] = True
                facts["no_train"] = False
                facts["contamination_clear"] = True

    if snapshot_ref is not None and source_inheritance.get("registry_snapshot_ref") is not None:
        if source_inheritance["registry_snapshot_ref"] != snapshot_ref:
            isolate.add("lineage_snapshot_mismatch")
    if component is not None:
        if (source_inheritance.get("component_id") is not None
                and source_inheritance["component_id"] != component.get("component_id")):
            isolate.add("lineage_snapshot_mismatch")
        if (source_inheritance.get("group_id") is not None
                and source_inheritance["group_id"] != component.get("group_id")):
            isolate.add("lineage_snapshot_mismatch")

    explicit_ref = evidence_context.get("source_inheritance_ref")
    if not _nonempty(explicit_ref):
        explicit_ref = subject.get("source_inheritance_ref")
    if not _nonempty(explicit_ref):
        explicit_ref = source_inheritance.get("inheritance_ref")
    if not _nonempty(explicit_ref):
        if source_inheritance:
            material = {
                "status": source_inheritance.get("status"),
                "registry_snapshot_ref": source_inheritance.get("registry_snapshot_ref"),
                "component_id": source_inheritance.get("component_id"),
                "group_id": source_inheritance.get("group_id"),
                "group_basis_ref": source_inheritance.get("group_basis_ref"),
                "source_refs": source_inheritance.get("source_refs") or [],
                "source_snapshot_refs": source_inheritance.get("source_snapshot_refs") or [],
                "permission_ref": source_inheritance.get("permission_ref"),
                "evidence_refs": source_inheritance.get("evidence_refs") or [],
            }
            explicit_ref = "source-inheritance:" + digest(material)
        elif snapshot_ref is not None:
            explicit_ref = snapshot_ref
        else:
            explicit_ref = "source-inheritance:unverified:" + digest({
                "subject_ref": subject_ref,
                "target_id": target_id,
                "source_kind": evidence_context.get("source_kind"),
                "actual_origin": evidence_context.get("actual_origin"),
            })
            insufficient.add("missing_source_inheritance")
    return {
        "ref": str(explicit_ref),
        "isolate": isolate,
        "insufficient": insufficient,
        "facts": facts,
        "component": component,
        "snapshot_ref": snapshot_ref,
    }


def _decomposition_action(
    evidence_context: Mapping[str, Any], subject: Mapping[str, Any],
) -> tuple[bool, bool]:
    """Return ``(is_decomposition_or_revision, is_split_derived)``.

    Detection is based on actual registered actions and real payload fields,
    never on the target name a caller wishes to use.
    """
    row_kind = subject.get("row_kind") or subject.get("action")
    markers: set[str] = set()
    for key in ("row_kind", "action", "actual_action", "source_action"):
        value = subject.get(key)
        if isinstance(value, str) and value.strip():
            markers.add(value.strip().lower())
    for key in ("actual_actions", "action_semantics"):
        value = subject.get(key) if subject.get(key) is not None else evidence_context.get(key)
        if isinstance(value, str):
            markers.add(value.strip().lower())
        elif isinstance(value, (list, tuple)):
            markers.update(str(item).strip().lower() for item in value if isinstance(item, str))
    rep = _mapping(subject.get("a6_representation") or evidence_context.get("a6_representation"))
    if isinstance(rep.get("action"), str):
        markers.add(rep["action"].strip().lower())
    action_ref = subject.get("action_ref") or evidence_context.get("action_ref")
    if isinstance(action_ref, str):
        lowered = action_ref.lower()
        if "l1_split" in lowered or "l1_revision" in lowered or ":split" in lowered \
                or ":revision" in lowered:
            markers.add("split" if "split" in lowered else "revision")
    split_derived = any(
        subject.get(key) is True or evidence_context.get(key) is True
        for key in ("derived_from_split", "from_split_output", "same_split_output",
                    "split_only", "revision_only", "cropped_from_split")
    )
    if row_kind in ("l1_split", "l1_revision"):
        split_derived = True
    if subject.get("output_kind") in ("l1_split", "l1_revision", "split", "revision") \
            or subject.get("source_output_kind") in (
                "l1_split", "l1_revision", "split", "revision"):
        split_derived = True
    payload = any(
        subject.get(key) not in (None, False, "", [], {})
        or evidence_context.get(key) not in (None, False, "", [], {})
        for key in _DECOMPOSITION_PAYLOAD_KEYS
    )
    is_decomposition = bool(markers & _SPLIT_ACTION_MARKERS) or payload or split_derived
    return is_decomposition, split_derived


def _inspect_representation(
    evidence_context: Mapping[str, Any], subject: Mapping[str, Any], *,
    target_id: str, actual_origin: str,
) -> dict[str, Any]:
    raw = evidence_context.get("a6_representation")
    if raw is None:
        raw = subject.get("a6_representation")
    isolate: set[str] = set()
    insufficient: set[str] = set()
    role = subject.get("role")
    action = subject.get("row_kind")
    action_ref = subject.get("action_ref") or evidence_context.get("action_ref")
    if raw is None:
        declared = subject.get("a6_action_registered", evidence_context.get("a6_action_registered"))
        if declared is True:
            raw = {
                "registered": True, "role": role, "action": action,
                "action_ref": action_ref, "target_id": target_id,
            }
        else:
            return {
                "registered": False, "role": role, "action": action,
                "action_ref": action_ref, "target_id": target_id,
                "isolate": isolate, "insufficient": insufficient,
            }
    if isinstance(raw, bool):
        raw = {"registered": raw, "role": role, "action": action,
               "action_ref": action_ref, "target_id": target_id}
    if not isinstance(raw, Mapping):
        isolate.add("invalid_a6_representation")
        return {
            "registered": False, "role": role, "action": action,
            "action_ref": action_ref, "target_id": target_id,
            "isolate": isolate, "insufficient": insufficient,
        }
    representation = deepcopy(dict(raw))
    registered = representation.get("registered") is True and not representation.get(
        "diagnostic_only", False)
    rep_role = representation.get("role") or role
    rep_action = representation.get("action") or representation.get("row_kind") or action
    rep_action_ref = representation.get("action_ref") or action_ref
    rep_target = representation.get("target_id")
    representation.update(
        registered=registered, role=rep_role, action=rep_action,
        action_ref=rep_action_ref, target_id=rep_target or target_id,
    )
    if rep_target is not None and rep_target != target_id:
        isolate.add("a6_target_scope_mismatch")
    if not registered:
        return {
            **representation, "isolate": isolate, "insufficient": insufficient,
        }
    if rep_role not in node_export.A6_ROLE_ACTIONS:
        isolate.add("a6_action_unregistered")
    elif rep_action not in node_export.A6_ROLE_ACTIONS[rep_role]:
        isolate.add("a6_action_unregistered")
    else:
        expected_actions = _TARGET_SPEC_DATA[target_id]["a6_actions"]
        if rep_action not in expected_actions:
            isolate.add("a6_target_scope_mismatch")
    if not _nonempty(rep_action_ref):
        insufficient.add("a6_action_identity_missing")
    elif _nonempty(action_ref) and action_ref != rep_action_ref:
        isolate.add("action_identity_mismatch")
    rep_source = representation.get("source_kind")
    if rep_source is not None:
        rep_origin = _origin_from_source_kind(rep_source)
        if rep_origin != actual_origin:
            isolate.add("origin_mismatch")
    return {
        **representation, "isolate": isolate, "insufficient": insufficient,
    }


def _inspect_verifications(
    evidence_context: Mapping[str, Any], subject: Mapping[str, Any], *,
    target_id: str,
) -> tuple[set[str], set[str], bool, list[str]]:
    isolate: set[str] = set()
    insufficient: set[str] = set()
    ok = False
    refs: list[str] = []
    raw = evidence_context.get("independent_verifications")
    if raw is None:
        raw = evidence_context.get("independent_verification")
    required = (
        evidence_context.get("require_independent_verification") is True
        or subject.get("require_independent_verification") is True
    )
    records: list[Any] = []
    if raw is not None:
        records = list(raw) if isinstance(raw, (list, tuple)) else [raw]
    if required and not records:
        insufficient.add("independent_verification_missing")
    for record in records:
        if not isinstance(record, Mapping):
            insufficient.add("independent_verification_invalid")
            continue
        scope = record.get("scope") or record.get("evidence_scope")
        if scope in ("root_task", "root", "prior_round") \
                or record.get("prior_round_only") is True \
                or record.get("root_pass_only") is True \
                or record.get("evidence_kind") in ("root_pass", "root:pass"):
            insufficient.add("non_target_evidence_ref")
            continue
        ver_target = record.get("target_id") or record.get("evaluated_target")
        if ver_target is not None and ver_target != target_id:
            insufficient.add("verification_target_mismatch")
            continue
        schema = record.get("schema_version")
        if schema is not None and schema != node_export.SHARED_INTERFACE_VERSIONS[
                "independent_verification"]:
            insufficient.add("unsupported_verification_version")
            continue
        if (record.get("generator_id") is not None
                and record.get("checker_id") is not None
                and record.get("generator_id") == record.get("checker_id")):
            insufficient.add("generator_cannot_verify_own_candidate")
            continue
        execution_status = record.get("execution_status")
        if execution_status is not None and execution_status != "EXECUTED":
            insufficient.add("independent_verification_not_executed")
            continue
        if record.get("verdict") != "PASS":
            insufficient.add("independent_verification_not_pass")
            continue
        if record.get("binding_verified") is False:
            insufficient.add("verification_binding_unverified")
            continue
        execution_ref = next(
            (record.get(key) for key in (
                "execution_ref", "execution_receipt_ref", "settled_event_ref",
            ) if _nonempty(record.get(key))),
            None,
        )
        if execution_ref is None:
            insufficient.add("verification_execution_missing")
            continue
        if execution_status == "EXECUTED":
            if not _string_list(record.get("executed_case_refs"), sort_unique=True) \
                    or not _string_list(record.get("observation_refs"), sort_unique=True):
                insufficient.add("pass_fail_requires_cases_and_observations")
                continue
        expected_digests = {
            value for value in (
                subject.get("candidate_digest"), subject.get("subject_digest"),
                evidence_context.get("candidate_digest"),
                evidence_context.get("subject_digest"),
            ) if _nonempty(value)
        }
        digest_mismatch = False
        for key in ("subject_digest", "candidate_digest"):
            value = record.get(key)
            if _nonempty(value) and expected_digests and value not in expected_digests:
                digest_mismatch = True
                break
        if digest_mismatch:
            insufficient.add("verification_subject_mismatch")
            continue
        ok = True
        refs.append(execution_ref)
    if required and records and not ok and not insufficient:
        insufficient.add("independent_verification_missing")
    return isolate, insufficient, ok, sorted(set(refs))


def _detail_block(
    evidence_context: Mapping[str, Any], subject: Mapping[str, Any], target_id: str,
) -> Mapping[str, Any]:
    raw = subject.get(target_id)
    if raw is None:
        raw = evidence_context.get(target_id)
    if raw is None and isinstance(subject.get("target_evidence"), Mapping):
        raw = subject["target_evidence"].get(target_id)
    if raw is None and isinstance(evidence_context.get("target_evidence"), Mapping):
        raw = evidence_context["target_evidence"].get(target_id)
    return _mapping(raw)


def _target_checks(
    target_id: str,
    evidence_context: Mapping[str, Any],
    subject: Mapping[str, Any],
    role_refs: Sequence[str],
    objective_refs: Sequence[str],
    *,
    decomposition_action: bool,
    split_derived: bool,
    verifications_ok: bool,
) -> tuple[set[str], set[str], list[str]]:
    isolate: set[str] = set()
    insufficient: set[str] = set()
    diagnostic_reasons: list[str] = []
    details = _detail_block(evidence_context, subject, target_id)
    row_kind = subject.get("row_kind") or subject.get("action")
    allowed_actions = _TARGET_SPEC_DATA[target_id]["a6_actions"]

    if _root_or_prior_only(evidence_context, subject, details):
        insufficient.add("non_target_evidence_ref")
    if details.get("only_prior_or_root_pass") is True or details.get(
            "prior_round_only") is True:
        insufficient.add("non_target_evidence_ref")
    if details.get("root_pass_only") is True or details.get("root_pass_ref"):
        insufficient.add("non_target_evidence_ref")
    if details.get("audit_note_only") is True:
        insufficient.add("non_target_evidence_ref")

    # A registered A6 action from another target scope is a real scope
    # mismatch.  Specialized raw outputs without a registered action remain
    # diagnostic-only rather than being synthesized into A6 rows.
    if isinstance(row_kind, str) and row_kind in _ALL_A6_ACTIONS \
            and row_kind not in allowed_actions \
            and row_kind not in ("l1_split", "l1_revision"):
        isolate.add("target_subject_mismatch")

    if subject.get("independent_role_conclusion") is not True:
        insufficient.add("independent_role_conclusion_missing")
    if not role_refs:
        insufficient.add("role_evidence_missing")
    if not objective_refs and not verifications_ok:
        insufficient.add(f"{target_id}_evidence_missing")

    if target_id == "requirement_recognition":
        if split_derived or row_kind in ("l1_split", "l1_revision"):
            isolate.add("renamed_split_not_requirement_recognition")
        elif decomposition_action or subject.get("same_split_output") is True:
            isolate.add("autonomous_decomposition_isolated")
        required = ("recorded", "original_visible", "per_target_judgment",
                    "omission_judgment")
        if not all(details.get(key) is True for key in required) \
                or subject.get("independent_role_conclusion") is not True:
            insufficient.add("requirement_recognition_evidence_missing")
        visible_targets = details.get("visible_targets")
        judged_targets = details.get("judged_targets")
        if visible_targets is not None or judged_targets is not None:
            visible = _string_list(visible_targets, sort_unique=True)
            judged = _string_list(judged_targets, sort_unique=True)
            if (visible is None or judged is None or not visible or not judged
                    or set(visible) - set(judged)):
                insufficient.add("requirement_recognition_target_judgment_incomplete")
        for key in ("target_judgments", "omission_judgments"):
            entries = details.get(key)
            if entries is None:
                continue
            if not isinstance(entries, list) or not entries:
                insufficient.add("requirement_recognition_target_judgment_incomplete")
                continue
            for entry in entries:
                if not isinstance(entry, Mapping) or entry.get("independent") is not True \
                        or not any(entry.get(field) is not None for field in (
                            "judgment", "verdict", "decision", "result", "status",
                        )):
                    insufficient.add("requirement_recognition_target_judgment_incomplete")
                    break
        visible_omissions = details.get("visible_omissions")
        judged_omissions = details.get("judged_omissions")
        if visible_omissions is not None or judged_omissions is not None:
            visible = _string_list(visible_omissions, sort_unique=True)
            judged = _string_list(judged_omissions, sort_unique=True)
            if visible is None or judged is None or set(visible) - set(judged):
                insufficient.add("requirement_recognition_target_judgment_incomplete")

    elif target_id == "formalization":
        if details.get("post_hoc_translation") is True \
                or details.get("post_hoc_bir") is True \
                or details.get("reconstructed_bir") is True \
                or evidence_context.get("post_hoc_bir_ref") is not None \
                or subject.get("provenance_class") in (
                    "post_hoc_translation", "reconstructed_bir",
                ):
            isolate.add("post_hoc_translation_not_model_supervision")
        if split_derived or decomposition_action or subject.get("same_split_output") is True:
            isolate.add("decomposition_output_not_formalization")
        required = ("actual_output", "validator_authorized", "semantic_coverage",
                    "independent_evidence")
        if not all(details.get(key) is True for key in required):
            insufficient.add("formalization_evidence_missing")
        for key in ("validator_refs", "semantic_refs"):
            if key in details and not _string_list(details.get(key), sort_unique=True):
                insufficient.add("formalization_evidence_missing")
        actual_ref = (
            details.get("actual_output_ref")
            or subject.get("actual_output_ref")
            or evidence_context.get("actual_output_ref")
        )
        produced_ref = subject.get("output_raw_ref") or evidence_context.get("output_raw_ref")
        if _nonempty(actual_ref) and _nonempty(produced_ref) and actual_ref != produced_ref:
            insufficient.add("formalization_output_not_actual")

    elif target_id == "contract_construction":
        if details.get("split_or_revision_only") is True \
                or split_derived or decomposition_action \
                or subject.get("same_split_output") is True:
            isolate.add("split_evidence_not_contract_construction")
        required = ("independent_alignment", "independent_location")
        if not all(details.get(key) is True for key in required):
            insufficient.add("contract_construction_evidence_missing")
        detailed_keys = (
            "obligations_verified", "scope_verified", "ports_verified",
            "constraints_verified",
        )
        if any(key in details for key in detailed_keys):
            if not all(details.get(key) is True for key in detailed_keys):
                insufficient.add("contract_construction_evidence_missing")
        split_refs_raw = (
            details.get("split_evidence_refs")
            if details.get("split_evidence_refs") is not None
            else evidence_context.get("split_evidence_refs")
        )
        split_refs = set(_string_list(split_refs_raw, sort_unique=True) or [])
        if split_refs and objective_refs and set(objective_refs) <= split_refs:
            insufficient.add("contract_evidence_not_independent_of_split")
        location = details.get("location_ref") or subject.get("location_ref")
        if _nonempty(location) and location in split_refs:
            insufficient.add("contract_evidence_not_independent_of_split")

    return isolate, insufficient, diagnostic_reasons


def _evidence_refs_for(
    evidence_context: Mapping[str, Any], subject: Mapping[str, Any],
    *, field: str,
) -> list[str]:
    raw = evidence_context.get(field)
    if raw is None:
        raw = subject.get(field)
    if raw is None and field == "objective_evidence_refs":
        raw = evidence_context.get("target_evidence_refs")
        if raw is None and isinstance(evidence_context.get("target_evidence"), Mapping):
            target_evidence = evidence_context["target_evidence"].get(
                evidence_context.get("evaluated_target"))
            if isinstance(target_evidence, Mapping):
                raw = target_evidence.get("evidence_refs")
        if raw is None and isinstance(subject.get("target_evidence"), Mapping):
            target_evidence = subject["target_evidence"].get(
                evidence_context.get("evaluated_target"))
            if isinstance(target_evidence, Mapping):
                raw = target_evidence.get("evidence_refs")
    if raw is None and field == "role_evidence_refs":
        raw = evidence_context.get("independent_role_evidence_refs")
    return _normalize_refs(raw, field)


def _permission_isolates(
    evidence_context: Mapping[str, Any], subject: Mapping[str, Any],
) -> set[str]:
    reasons: set[str] = set()
    raw = evidence_context.get("permission")
    if raw is None:
        raw = subject.get("permission")
    permission = _mapping(raw)
    if permission:
        if permission.get("authorized") is False \
                or permission.get("visible") is False \
                or permission.get("status") in ("denied", "revoked", "expired"):
            reasons.add("permission_denied")
        if permission.get("scope") == "formal_training" \
                and permission.get("review_authorized") is not True:
            reasons.add("review_read_not_authorized")
    authorization = _mapping(evidence_context.get("authorization"))
    if authorization:
        if authorization.get("authorized") is False \
                or authorization.get("status") in ("denied", "revoked"):
            reasons.add("permission_denied")
    return reasons


def _evaluate(
    subject_ref: str,
    target_id: str,
    evidence_context: Mapping[str, Any],
    policy_version: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not _nonempty(subject_ref):
        raise L1EligibilityError("invalid_subject_ref")
    _validate_policy_version(policy_version)
    _target_spec(target_id)
    if not isinstance(evidence_context, Mapping):
        raise L1EligibilityError("invalid_evidence_context")
    if evidence_context.get("policy_version") is not None \
            and evidence_context.get("policy_version") != policy_version:
        raise L1EligibilityError("policy_version_mismatch")
    if evidence_context.get("evaluated_target") is not None \
            and evidence_context.get("evaluated_target") != target_id:
        raise L1EligibilityError("target_mismatch")
    bound_subject = (
        evidence_context.get("row_or_subject_ref")
        if evidence_context.get("row_or_subject_ref") is not None
        else evidence_context.get("subject_ref")
    )
    if bound_subject is not None and bound_subject != subject_ref:
        raise L1EligibilityError("subject_ref_mismatch")

    subject = _subject_for(evidence_context)
    actual_origin, isolate, insufficient = _resolve_origin(evidence_context, subject)
    source = _inspect_source(
        evidence_context, subject, subject_ref=subject_ref, target_id=target_id,
    )
    isolate.update(source["isolate"])
    insufficient.update(source["insufficient"])
    facts = source["facts"]

    # Actual action / then-visible input / permission / no-train /
    # contamination / scope are checked before target-specific evidence.
    native = subject.get("native_action")
    if native is False:
        isolate.add("non_native_action")
    elif native is not True:
        insufficient.add("missing_actual_action_evidence")
    visible = subject.get("visible_input")
    if visible is False:
        isolate.add("input_not_visible")
    elif visible is not True:
        insufficient.add("missing_visible_input_evidence")
    license_allowed = subject.get("license_allowed")
    if license_allowed is None:
        license_allowed = facts.get("license_allowed")
    if license_allowed is False:
        isolate.add("license_denied")
    elif license_allowed is not True and not isolate:
        insufficient.add("missing_license_evidence")
    no_train = subject.get("no_train")
    if no_train is None:
        no_train = facts.get("no_train")
    if no_train is True:
        isolate.add("training_prohibited")
    elif no_train is not False and not isolate:
        insufficient.add("missing_training_prohibition_evidence")
    contamination = subject.get("contamination_clear")
    if contamination is None:
        contamination = facts.get("contamination_clear")
    if contamination is False:
        isolate.add("contamination_not_clear")
    elif contamination is not True and not isolate:
        insufficient.add("missing_contamination_evidence")
    scope_match = subject.get("scope_match")
    if scope_match is False:
        isolate.add("scope_mismatch")
    elif scope_match is not True:
        insufficient.add("missing_scope_evidence")
    isolate.update(_permission_isolates(evidence_context, subject))

    representation = _inspect_representation(
        evidence_context, subject, target_id=target_id, actual_origin=actual_origin,
    )
    isolate.update(representation["isolate"])
    insufficient.update(representation["insufficient"])

    decomposition_action, split_derived = _decomposition_action(evidence_context, subject)
    role_refs = _evidence_refs_for(evidence_context, subject, field="role_evidence_refs")
    objective_refs = _evidence_refs_for(
        evidence_context, subject, field="objective_evidence_refs",
    )
    forbidden = _forbidden_evidence_refs([*role_refs, *objective_refs])
    if forbidden:
        insufficient.add("non_target_evidence_ref")
        # Root/audit/oracle/holdout references are diagnostic only; they must
        # never be bound into the closed receipt as target evidence.
        role_refs = [ref for ref in role_refs if ref not in forbidden]
        objective_refs = [ref for ref in objective_refs if ref not in forbidden]

    ver_iso, ver_ins, verifications_ok, verification_refs = _inspect_verifications(
        evidence_context, subject, target_id=target_id,
    )
    isolate.update(ver_iso)
    insufficient.update(ver_ins)
    if verification_refs:
        objective_refs = sorted(set([*objective_refs, *verification_refs]))

    if target_id == "autonomous_decomposition":
        reasons = set(isolate)
        role = subject.get("role")
        row_kind = subject.get("row_kind")
        if role != "L1" or row_kind not in ("l1_split", "l1_revision"):
            reasons.add("target_subject_mismatch")
        else:
            reasons.add("autonomous_decomposition_isolated")
        if decomposition_action or split_derived:
            reasons.add("autonomous_decomposition_isolated")
        decision = "ISOLATE"
        final_reasons = sorted(reasons)
    else:
        if actual_origin != "autonomous_model":
            isolate.add("non_autonomous_origin")
        target_iso, target_ins, _ = _target_checks(
            target_id, evidence_context, subject, role_refs, objective_refs,
            decomposition_action=decomposition_action, split_derived=split_derived,
            verifications_ok=verifications_ok,
        )
        isolate.update(target_iso)
        insufficient.update(target_ins)
        if isolate:
            decision = "ISOLATE"
            final_reasons = sorted(isolate)
        elif insufficient:
            decision = "INSUFFICIENT"
            final_reasons = sorted(insufficient)
        else:
            decision = "REVIEW_CANDIDATE"
            final_reasons = []

    receipt = {
        "schema_version": SCHEMA_VERSION,
        "row_or_subject_ref": subject_ref,
        "target_id": target_id,
        "policy_version": policy_version,
        "origin_class": actual_origin,
        "source_inheritance_ref": source["ref"],
        "role_evidence_refs": sorted(set(role_refs)),
        "objective_evidence_refs": sorted(set(objective_refs)),
        "decision": decision,
        "reason_codes": final_reasons,
        "review_only": decision == "REVIEW_CANDIDATE",
        "training_eligible": False,
    }
    meta = {
        "subject": subject,
        "source_component": source.get("component"),
        "a6_registered": bool(representation.get("registered")),
        "a6_representation": representation,
        "decomposition_action": decomposition_action,
        "split_derived": split_derived,
        "verifications_ok": verifications_ok,
        "target_scope_matched": (
            subject.get("row_kind") in _TARGET_SPEC_DATA[target_id]["a6_actions"]
            if subject.get("row_kind") in _ALL_A6_ACTIONS
            else None
        ),
    }
    return receipt, meta


def evaluate_l1_eligibility(
    subject_ref: str,
    target_id: str,
    evidence_context: Mapping[str, Any],
    policy_version: str = POLICY_VERSION,
) -> dict[str, Any]:
    """Evaluate one target against the frozen B.6 policy.

    Returns the closed ``minari.l1-target-eligibility/1`` receipt.  The
    deterministic reference for B.1 ``eligibility_refs`` is
    :func:`eligibility_ref`.  Unknown policy versions/targets and conflicting
    context version/target assertions are rejected rather than guessed.
    """
    receipt, _ = _evaluate(subject_ref, target_id, evidence_context, policy_version)
    return receipt


def _eligibility_ref_unchecked(receipt: Mapping[str, Any]) -> str:
    return "eligibility:" + digest({
        "domain": SCHEMA_VERSION,
        "receipt": dict(receipt),
    })


def eligibility_ref(receipt: Mapping[str, Any]) -> str:
    """Return the stable B.1 reference for one closed eligibility receipt."""
    errors = validate_eligibility_receipt(receipt)
    if errors:
        raise L1EligibilityError("invalid_eligibility_receipt", ",".join(errors))
    return _eligibility_ref_unchecked(receipt)


def validate_eligibility_receipt(
    receipt: Any,
    context: Mapping[str, Any] | None = None,
    *,
    recompute: bool = False,
) -> list[str]:
    """Validate closure, enums, references and optional recomputation."""
    errors: list[str] = []
    if not isinstance(receipt, Mapping):
        return ["not_object"]
    for key in RECEIPT_FIELDS:
        if key not in receipt:
            errors.append(f"missing_field:{key}")
    for key in receipt:
        if key not in RECEIPT_FIELDS:
            errors.append(f"unexpected_field:{key}")
    if errors:
        return sorted(set(errors))
    if receipt.get("schema_version") != SCHEMA_VERSION:
        errors.append("unsupported_eligibility_version")
    for key in ("row_or_subject_ref", "target_id", "policy_version",
                "source_inheritance_ref"):
        if not _nonempty(receipt.get(key)):
            errors.append(f"invalid_eligibility_field:{key}")
    target = receipt.get("target_id")
    if target not in TARGET_SPECS:
        errors.append("unregistered_target")
    policy = receipt.get("policy_version")
    if policy not in SUPPORTED_POLICY_VERSIONS:
        errors.append("unsupported_policy_version")
    if receipt.get("origin_class") not in ORIGINS:
        errors.append("invalid_origin_class")
    decision = receipt.get("decision")
    if decision not in DECISIONS:
        errors.append("invalid_eligibility_decision")
    if type(receipt.get("review_only")) is not bool \
            or receipt.get("review_only") != (decision == "REVIEW_CANDIDATE"):
        errors.append("review_only_decision_mismatch")
    if receipt.get("training_eligible") is not False:
        errors.append("eligibility_training_eligible_must_be_false")
    for key in ("role_evidence_refs", "objective_evidence_refs"):
        refs = receipt.get(key)
        if _string_list(refs, sort_unique=True) is None or list(refs) != sorted(set(refs)):
            errors.append(f"invalid_eligibility_refs:{key}")
    reasons = receipt.get("reason_codes")
    if _string_list(reasons, sort_unique=True) is None or list(reasons) != sorted(set(reasons)):
        errors.append("invalid_eligibility_reason_codes")
    if decision in ("ISOLATE", "INSUFFICIENT") and not receipt.get("reason_codes"):
        errors.append("non_candidate_requires_reason")
    all_evidence = list(receipt.get("role_evidence_refs") or []) + list(
        receipt.get("objective_evidence_refs") or [])
    if _forbidden_evidence_refs(all_evidence):
        errors.append("non_target_evidence_ref")
    if decision == "REVIEW_CANDIDATE":
        if not receipt.get("role_evidence_refs"):
            errors.append("review_candidate_requires_role_evidence")
        if not receipt.get("objective_evidence_refs"):
            errors.append("review_candidate_requires_objective_evidence")
    if context is not None:
        if not isinstance(context, Mapping):
            errors.append("invalid_evidence_context")
        else:
            if context.get("policy_version") is not None \
                    and context["policy_version"] != receipt.get("policy_version"):
                errors.append("policy_version_mismatch")
            if context.get("evaluated_target") is not None \
                    and context["evaluated_target"] != target:
                errors.append("target_mismatch")
            bound_subject = (
                context.get("row_or_subject_ref")
                if context.get("row_or_subject_ref") is not None
                else context.get("subject_ref")
            )
            if bound_subject is not None \
                    and bound_subject != receipt.get("row_or_subject_ref"):
                errors.append("subject_ref_mismatch")
            if context.get("actual_origin") is not None \
                    and context["actual_origin"] != receipt.get("origin_class"):
                errors.append("origin_mismatch")
            if context.get("external_source") is True \
                    and receipt.get("origin_class") == "autonomous_model":
                errors.append("external_candidate_cannot_claim_native_origin")
    if recompute and context is not None and not errors:
        try:
            fresh = evaluate_l1_eligibility(
                receipt["row_or_subject_ref"], receipt["target_id"], context,
                receipt["policy_version"],
            )
        except L1EligibilityError as error:
            errors.append(error.reason_code)
        else:
            for key in RECEIPT_FIELDS:
                if receipt.get(key) != fresh.get(key):
                    errors.append("eligibility_receipt_mismatch:" + key)
    return sorted(set(errors))


# Alias names kept intentionally narrow for P5-01 and reference consumers.
validate_l1_eligibility_receipt = validate_eligibility_receipt


def _authorization_errors(
    authorization: Mapping[str, Any] | None,
    receipt: Mapping[str, Any],
    subject_ref: str,
) -> list[str]:
    if authorization is None:
        return ["read_not_authorized"]
    if not isinstance(authorization, Mapping):
        return ["invalid_authorization"]
    errors: set[str] = set()
    scope = authorization.get("scope")
    if scope == "formal_training":
        errors.add("FORMAL_TRAINING_NOT_ADMITTED")
    elif scope is not None and scope not in (
            "isolated_preview", "isolated_audit", "review_only"):
        errors.add("review_read_not_authorized")
    authorized = (
        authorization.get("authorized") is True
        or authorization.get("reader") in ("authorized", "authorized-reviewer")
        or authorization.get("reviewer") in ("authorized", "authorized-reviewer")
    )
    if authorization.get("authorized") is False \
            or authorization.get("status") in ("denied", "revoked") \
            or authorization.get("reader") in ("denied", "unauthorized") \
            or authorization.get("reviewer") in ("denied", "unauthorized"):
        errors.add("read_not_authorized")
    if not authorized:
        errors.add("read_not_authorized")
    if authorization.get("permission_status") in ("denied", "revoked"):
        errors.add("read_not_authorized")
    allowed_targets = authorization.get("allowed_targets")
    if allowed_targets is not None:
        allowed = _string_list(allowed_targets, sort_unique=True)
        if allowed is None or receipt["target_id"] not in allowed:
            errors.add("target_not_authorized")
    allowed_subjects = authorization.get("allowed_subjects")
    if allowed_subjects is None:
        allowed_subjects = authorization.get("allowed_subject_refs")
    if allowed_subjects is not None:
        allowed = _string_list(allowed_subjects, sort_unique=True)
        if allowed is None or subject_ref not in allowed:
            errors.add("subject_not_authorized")
    allowed_decisions = authorization.get("allowed_decisions")
    if allowed_decisions is not None:
        allowed = _string_list(allowed_decisions, sort_unique=True)
        if allowed is None or receipt["decision"] not in allowed:
            errors.add("decision_not_authorized")
    return sorted(errors)


def _claimed_row_errors(
    claimed_row: Any,
    fresh: Mapping[str, Any],
    meta: Mapping[str, Any],
    *,
    subject_ref: str,
    target_id: str,
) -> list[str]:
    if not isinstance(claimed_row, Mapping):
        return ["claimed_row_not_object"]
    errors: set[str] = set()
    embedded = claimed_row.get("eligibility")
    if not isinstance(embedded, Mapping):
        embedded = claimed_row.get("eligibility_receipt")
    embedded = _mapping(embedded)
    row_target = claimed_row.get("target_id", embedded.get("target_id"))
    if row_target is not None and row_target != target_id:
        errors.add("target_mismatch")
    row_subject = claimed_row.get(
        "row_or_subject_ref", claimed_row.get("subject_ref", embedded.get("row_or_subject_ref"))
    )
    if row_subject is not None and row_subject != subject_ref:
        errors.add("subject_ref_mismatch")
    row_policy = claimed_row.get("policy_version", embedded.get("policy_version"))
    if row_policy is not None and row_policy != fresh["policy_version"]:
        errors.add("policy_version_mismatch")
    row_origin = claimed_row.get("origin_class", embedded.get("origin_class"))
    if row_origin is not None and row_origin != fresh["origin_class"]:
        errors.add("origin_mismatch")
    fresh_ref = _eligibility_ref_unchecked(fresh)
    row_ref = claimed_row.get("eligibility_ref", embedded.get("eligibility_ref"))
    if row_ref is not None and row_ref != fresh_ref:
        errors.add("eligibility_ref_mismatch")
    embedded_decision = embedded.get("decision")
    if embedded_decision is not None and embedded_decision != fresh["decision"]:
        errors.add("eligibility_decision_mismatch")
    row_decision = claimed_row.get("decision")
    if row_decision is not None and row_decision != fresh["decision"]:
        errors.add("eligibility_decision_mismatch")
    if claimed_row.get("training_eligible") not in (None, False) \
            or embedded.get("training_eligible") not in (None, False):
        errors.add("eligibility_training_eligible_must_be_false")
    for flag in ("production_enabled", "formal_export"):
        if claimed_row.get(flag) is True:
            errors.add(f"boundary_violation:{flag}")
    claimed_positive = False
    positive_values = [
        claimed_row.get("positive_candidate"),
        claimed_row.get("eligibility_positive_candidate"),
        embedded.get("positive_candidate"),
        _mapping(claimed_row.get("outcome")).get("positive_candidate"),
    ]
    if any(value is True for value in positive_values):
        claimed_positive = True
    supervision = _mapping(claimed_row.get("supervision"))
    if claimed_positive or supervision.get("eligible") is True:
        if fresh["decision"] != "REVIEW_CANDIDATE":
            errors.add("eligibility_positive_candidate_conflict")
        if target_id == "autonomous_decomposition" or meta.get("decomposition_action") \
                or meta.get("split_derived") \
                or claimed_row.get("row_kind") in ("l1_split", "l1_revision"):
            errors.add("autonomous_decomposition_positive_forbidden")
        if not meta.get("a6_registered"):
            errors.add("no_registered_a6_action_cannot_synthesize_role_row")
        if supervision.get("eligible") is True and not meta.get("a6_registered"):
            errors.add("supervision_eligible_requires_registered_action")
    if (claimed_row.get("review_only") is True
            or embedded.get("review_only") is True) \
            and fresh["decision"] != "REVIEW_CANDIDATE":
        errors.add("review_only_decision_mismatch")
    loss = _mapping(claimed_row.get("loss_policy"))
    if loss.get("loss_applicable") is True or loss.get("supervised_segments"):
        errors.add("formal_loss_not_admitted")
    row_kind = claimed_row.get("row_kind")
    action_ref = claimed_row.get("action_ref")
    expected_action_ref = meta["a6_representation"].get("action_ref")
    if action_ref is not None and expected_action_ref is not None \
            and action_ref != expected_action_ref:
        errors.add("action_identity_mismatch")
    if fresh["decision"] == "REVIEW_CANDIDATE" and meta.get("a6_registered"):
        allowed = _TARGET_SPEC_DATA[target_id]["a6_actions"]
        if row_kind in ("l1_split", "l1_revision") and target_id != "autonomous_decomposition":
            errors.add("renamed_split_row_rejected")
        elif row_kind is not None and row_kind not in allowed:
            errors.add("target_subject_mismatch")
    return sorted(errors)


def _contract_view(
    fresh: Mapping[str, Any], meta: Mapping[str, Any], subject_ref: str,
    *, candidate: bool,
) -> dict[str, Any]:
    representation = deepcopy(meta["a6_representation"])
    subject = meta.get("subject") or {}
    if candidate:
        outcome = {
            "label": "positive_candidate", "positive_candidate": True,
            "scope": "role_action", "reason_codes": [],
        }
        supervision = {"eligible": True, "target": "output.raw"}
    elif fresh["decision"] == "ISOLATE":
        outcome = {
            "label": "quarantine", "positive_candidate": False,
            "scope": "role_action", "reason_codes": list(fresh["reason_codes"]),
        }
        supervision = {"eligible": False}
    else:
        outcome = {
            "label": "unverified", "positive_candidate": False,
            "scope": "role_action", "reason_codes": list(fresh["reason_codes"]),
        }
        supervision = {"eligible": False}
    return {
        "schema_version": VIEW_SCHEMA,
        "contract_only": True,
        "eligibility_ref": _eligibility_ref_unchecked(fresh),
        "row_or_subject_ref": subject_ref,
        "target_id": fresh["target_id"],
        "policy_version": fresh["policy_version"],
        "origin_class": fresh["origin_class"],
        "source_inheritance_ref": fresh["source_inheritance_ref"],
        "role": representation.get("role") or subject.get("role"),
        "row_kind": representation.get("action") or subject.get("row_kind"),
        "action_ref": representation.get("action_ref") or subject.get("action_ref"),
        "role_evidence_refs": list(fresh["role_evidence_refs"]),
        "objective_evidence_refs": list(fresh["objective_evidence_refs"]),
        "decision": fresh["decision"],
        "reason_codes": list(fresh["reason_codes"]),
        "review_only": bool(candidate),
        "positive_candidate": bool(candidate),
        "outcome": outcome,
        "a6_representation": representation,
        "audit_readable": True,
        "supervision": supervision,
        "loss_policy": {"loss_applicable": False, "supervised_segments": []},
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
    }


def verify_l1_eligibility(
    subject_ref: str,
    target_id: str,
    evidence_context: Mapping[str, Any],
    policy_version: str,
    claimed_receipt: Mapping[str, Any] | None = None,
    *,
    authorization: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Recompute from the raw subject/context and reject a mismatched receipt."""
    try:
        fresh, _meta = _evaluate(subject_ref, target_id, evidence_context, policy_version)
    except L1EligibilityError as error:
        return {
            "accepted": False,
            "errors": [error.reason_code],
            "recomputed": None,
            "eligibility_ref": None,
            "authorized": False,
            "visible_receipt": None,
            "review_only": False,
            **BOUNDARY,
        }
    errors: set[str] = set()
    if claimed_receipt is not None:
        if not isinstance(claimed_receipt, Mapping):
            errors.add("claimed_receipt_not_object")
        else:
            receipt_errors = validate_eligibility_receipt(claimed_receipt)
            errors.update(receipt_errors)
            if not receipt_errors:
                for key in RECEIPT_FIELDS:
                    if claimed_receipt.get(key) != fresh.get(key):
                        errors.add("eligibility_receipt_mismatch:" + key)
    fresh_ref = _eligibility_ref_unchecked(fresh)
    auth_errors = _authorization_errors(authorization, fresh, subject_ref)
    if claimed_receipt is not None and isinstance(claimed_receipt, Mapping):
        if claimed_receipt.get("training_eligible") is not False:
            errors.add("eligibility_training_eligible_must_be_false")
    errors.update(auth_errors)
    accepted = not errors
    visible = fresh if accepted else None
    return {
        "accepted": accepted,
        "errors": sorted(errors),
        "recomputed": fresh,
        "eligibility_ref": fresh_ref,
        "authorized": accepted,
        "visible_receipt": visible,
        "review_only": bool(fresh["review_only"]) if accepted else False,
        **BOUNDARY,
    }


def recompute_l1_eligibility(
    subject_ref: str,
    target_id: str,
    evidence_context: Mapping[str, Any],
    policy_version: str = POLICY_VERSION,
    claimed_receipt: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return recomputed receipt plus any mismatch against a claimed receipt."""
    fresh = evaluate_l1_eligibility(subject_ref, target_id, evidence_context, policy_version)
    errors: list[str] = []
    if claimed_receipt is not None:
        if not isinstance(claimed_receipt, Mapping):
            errors.append("claimed_receipt_not_object")
        else:
            errors.extend(validate_eligibility_receipt(claimed_receipt))
            if not validate_eligibility_receipt(claimed_receipt):
                for key in RECEIPT_FIELDS:
                    if claimed_receipt.get(key) != fresh.get(key):
                        errors.append("eligibility_receipt_mismatch:" + key)
    return {
        "receipt": fresh,
        "eligibility_ref": _eligibility_ref_unchecked(fresh),
        "matches": not errors,
        "errors": sorted(set(errors)),
        **BOUNDARY,
    }


def consume_l1_eligibility_contract(
    subject_ref: str,
    target_id: str,
    evidence_context: Mapping[str, Any],
    policy_version: str,
    *,
    claimed_receipt: Mapping[str, Any] | None = None,
    claimed_row: Mapping[str, Any] | None = None,
    authorization: Mapping[str, Any] | None = None,
    target_set: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Reference consumer contract for P1-03 vectors (not production A6).

    The fresh policy decision is recomputed from the subject/context on every
    read.  Claimed receipts/rows are checked against it and fail closed when a
    field was bypassed or tampered with.  Formal training always returns zero
    rows.  Unregistered specialization outputs remain diagnostic receipts and
    never synthesize an A6 role row.
    """
    result: dict[str, Any] = {
        "schema": CONSUMER_CONTRACT_SCHEMA,
        "subject_ref": subject_ref,
        "target_id": target_id,
        "policy_version": policy_version,
        "accepted": False,
        "decision": None,
        "reason_codes": [],
        "eligibility_ref": None,
        "recomputed": None,
        "rows": [],
        "audit_rows": [],
        "diagnostic_receipts": [],
        "diagnostic_reason_codes": [],
        "candidate_rows": [],
        "training_rows": [],
        "diagnostic_only": False,
        "review_only": False,
        "errors": [],
        **BOUNDARY,
    }
    errors: set[str] = set()
    try:
        fresh, meta = _evaluate(subject_ref, target_id, evidence_context, policy_version)
    except L1EligibilityError as error:
        result["errors"] = [error.reason_code]
        return result
    fresh_ref = _eligibility_ref_unchecked(fresh)
    result.update(
        decision=fresh["decision"],
        reason_codes=list(fresh["reason_codes"]),
        eligibility_ref=fresh_ref,
        recomputed=fresh,
    )

    if claimed_receipt is not None:
        if not isinstance(claimed_receipt, Mapping):
            errors.add("claimed_receipt_not_object")
        else:
            receipt_errors = validate_eligibility_receipt(claimed_receipt)
            errors.update(receipt_errors)
            if not receipt_errors:
                for key in RECEIPT_FIELDS:
                    if claimed_receipt.get(key) != fresh.get(key):
                        errors.add("eligibility_receipt_mismatch:" + key)
            if claimed_receipt.get("training_eligible") is not False:
                errors.add("eligibility_training_eligible_must_be_false")

    if target_set is not None:
        normalized_set = _string_list(target_set, sort_unique=True)
        if normalized_set is None:
            errors.add("invalid_target_set")
        elif target_id not in normalized_set:
            if "autonomous_decomposition" in normalized_set \
                    and target_id != "autonomous_decomposition":
                errors.add("specialization_candidate_in_autonomous_decomposition_set")
            else:
                errors.add("target_set_mismatch")

    errors.update(_authorization_errors(authorization, fresh, subject_ref))
    if claimed_row is not None:
        errors.update(_claimed_row_errors(
            claimed_row, fresh, meta, subject_ref=subject_ref, target_id=target_id,
        ))
    if errors:
        result["errors"] = sorted(errors)
        return result

    result["accepted"] = True
    result["review_only"] = bool(fresh["review_only"])
    if fresh["decision"] == "REVIEW_CANDIDATE":
        if not meta.get("a6_registered"):
            result["diagnostic_only"] = True
            result["diagnostic_receipts"] = [deepcopy(fresh)]
            result["diagnostic_reason_codes"] = [
                "a6_representation_unregistered_diagnostic_only",
            ]
            return result
        view = _contract_view(fresh, meta, subject_ref, candidate=True)
        result["rows"] = [view]
        result["candidate_rows"] = [view]
        return result

    audit = _contract_view(fresh, meta, subject_ref, candidate=False)
    result["rows"] = [audit]
    result["audit_rows"] = [audit]
    return result


def training_use_from_eligibility(
    receipts: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build a closed B.1 ``training_use`` block only from evaluated receipts.

    Each evaluated target is linked one-to-one to its eligibility reference.
    Non-autonomous origins never attach a training target (the block reports
    ``ineligible_origin_training_use`` with empty target/ref lists).  This
    helper does not grant training; formal admission remains closed.
    """
    if not isinstance(receipts, (list, tuple)) or not receipts:
        raise L1EligibilityError("eligibility_receipts_required")
    origins: set[str] = set()
    targets: list[str] = []
    refs: list[str] = []
    reasons: set[str] = set()
    for receipt in receipts:
        errors = validate_eligibility_receipt(receipt)
        if errors:
            raise L1EligibilityError("invalid_eligibility_receipt", ",".join(errors))
        origins.add(receipt["origin_class"])
        if receipt["target_id"] in targets:
            raise L1EligibilityError("duplicate_eligibility_target", receipt["target_id"])
        targets.append(receipt["target_id"])
        refs.append(_eligibility_ref_unchecked(receipt))
        reasons.update(receipt["reason_codes"])
    if len(origins) != 1:
        raise L1EligibilityError("origin_class_mismatch")
    origin = next(iter(origins))
    if origin != "autonomous_model":
        return {
            "origin_class": origin,
            "target_ids": [],
            "eligibility_refs": [],
            "reason_codes": ["ineligible_origin_training_use"],
        }
    return {
        "origin_class": origin,
        "target_ids": sorted(set(targets)),
        "eligibility_refs": sorted(set(refs)),
        "reason_codes": sorted(reasons),
    }


def evidence_context_from_guarded_row(
    row: Mapping[str, Any],
    target_id: str,
    *,
    source_inheritance: Mapping[str, Any] | None = None,
    lineage_snapshot: Mapping[str, Any] | None = None,
    role_evidence_refs: Sequence[str] | None = None,
    objective_evidence_refs: Sequence[str] | None = None,
    target_evidence: Mapping[str, Any] | None = None,
    independent_verifications: Sequence[Mapping[str, Any]] | None = None,
    permission: Mapping[str, Any] | None = None,
    a6_representation: Mapping[str, Any] | None = None,
    require_independent_verification: bool = False,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Adapt one guarded role-view row to a policy evidence context.

    Origin comes from ``provenance.source_kind`` using the same classification
    as ``node_export.build_guarded_role_view``; a row's self-reported
    ``origin_class`` is never trusted to upgrade a script/template/external
    source.  The caller supplies trusted P1-02 lineage and B.4 verification
    evidence explicitly.  No role row or identity is synthesized here.
    """
    if not isinstance(row, Mapping):
        raise L1EligibilityError("invalid_guarded_row")
    provenance = _mapping(row.get("provenance"))
    source_kind = provenance.get("source_kind")
    if source_kind is None:
        # Mirrors guarded legacy semantics: a missing source marker is a fixed
        # template control, never native/autonomous.
        actual_origin = "fixed_template_control"
    else:
        actual_origin = _origin_from_source_kind(source_kind)
    role = row.get("role", row.get("layer"))
    row_kind = row.get("row_kind")
    action_ref = row.get("action_ref") or provenance.get("action_ref")
    validator = _mapping(row.get("validator"))
    input_block = _mapping(row.get("input"))
    target_ev = deepcopy(dict(target_evidence or {}))
    role_refs = list(role_evidence_refs or [])
    if not role_refs:
        evidence = validator.get("evidence_refs")
        if isinstance(evidence, (list, tuple)):
            role_refs = [item for item in evidence if _nonempty(item)]
        if not role_refs and isinstance(row.get("validator_refs"), (list, tuple)):
            role_refs = [item for item in row["validator_refs"] if _nonempty(item)]
        if not role_refs and isinstance(row.get("evidence_refs"), (list, tuple)):
            role_refs = [item for item in row["evidence_refs"] if _nonempty(item)]
    objective_refs = list(objective_evidence_refs or [])
    if not objective_refs:
        evidence = target_ev.get("evidence_refs")
        if isinstance(evidence, (list, tuple)):
            objective_refs = [item for item in evidence if _nonempty(item)]
    representation = _mapping(a6_representation)
    rep_matches_target = (
        representation.get("registered") is True
        and representation.get("target_id") == target_id
    )
    subject: dict[str, Any] = {
        "role": role,
        "row_kind": row_kind,
        "action_ref": action_ref,
        "native_action": actual_origin == "autonomous_model" and bool(action_ref),
        "visible_input": bool(input_block),
        "scope_match": (
            row.get("scope_match")
            if isinstance(row.get("scope_match"), bool)
            else (True if rep_matches_target else None)
        ),
        "independent_role_conclusion": validator.get("verdict") == "PASS",
        target_id: target_ev,
    }
    if "origin_class" in row and row.get("origin_class") != actual_origin:
        subject["claimed_origin_class"] = row.get("origin_class")
    inherited = source_inheritance if source_inheritance is not None else row.get("source_inheritance")
    if inherited is not None:
        subject["license_allowed"] = (
            isinstance(inherited, Mapping)
            and inherited.get("status") == "verified"
            and inherited.get("training_prohibited") is not True
        )
        subject["no_train"] = (
            isinstance(inherited, Mapping)
            and inherited.get("training_prohibited") is True
        )
        subject["contamination_clear"] = (
            isinstance(inherited, Mapping)
            and inherited.get("status") == "verified"
            and inherited.get("contamination_status") in (None, "clear")
        )
    context: dict[str, Any] = {
        "actual_origin": actual_origin,
        "evaluated_target": target_id,
        "policy_version": POLICY_VERSION,
        "subject": subject,
        "role_evidence_refs": sorted(set(role_refs)),
        "objective_evidence_refs": sorted(set(objective_refs)),
        "require_independent_verification": bool(require_independent_verification),
    }
    if inherited is not None:
        context["source_inheritance"] = deepcopy(dict(inherited))
        if isinstance(inherited, Mapping) and _nonempty(inherited.get("inheritance_ref")):
            context["source_inheritance_ref"] = inherited["inheritance_ref"]
    if lineage_snapshot is not None:
        context["lineage_snapshot"] = deepcopy(dict(lineage_snapshot))
        if evidence_context_ref := lineage_snapshot.get("registry_snapshot_ref"):
            context.setdefault("source_inheritance_ref", evidence_context_ref)
    if target_evidence is not None:
        context["target_evidence"] = {target_id: deepcopy(dict(target_evidence))}
    if independent_verifications is not None:
        context["independent_verifications"] = deepcopy(list(independent_verifications))
    if permission is not None:
        context["permission"] = deepcopy(dict(permission))
    if a6_representation is not None:
        context["a6_representation"] = deepcopy(dict(a6_representation))
    if extra:
        for key, value in extra.items():
            if key not in context:
                context[key] = deepcopy(value)
    return context
