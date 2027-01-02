"""RD-10 per-node isolated training view export from RD-09 read-only stores.

The RD-10 training view reads RD-09 Stores (index.sqlite + content-addressed
artifacts under ``artifacts/``). The role/1 view writes isolated diagnostics.  It
never uses ``Store`` on a source run (that can create tables), performs no
teacher calls, never reads credentials, and keeps every row at
``training_eligible=False`` / ``production_enabled=False`` with formal export
closed.  It performs no admission or certification.

The export layers are:
  L1 decomposition / revision,
  L2 single-node initial judgment and feedback revision,
  L3 bounded local implementation,
  L0 upward gap request / deterministic recovery / wake.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .common.schema import ROOT, canonical, digest, parse
from .l3_composition import contains_private_failure_value, public_failure_observation
from . import or_selection
from .role_schema import VERSION as ROLE_SCHEMA_VERSION
from .lineage_registry import (
    GROUP_BASIS_VERSION, LineageConflictError, LineageRegistry, LineageRegistryError,
    SPLITS as LINEAGE_SPLITS, group_id_from_basis, group_id_for as _lineage_group_id_for,
    validate_group_basis,
)

SCHEMA_VERSION = "rd10-node-view-0.1"
EXPORT_SCHEMA_VERSION = "rd10-node-export-0.1"
LAYERS = ("L0", "L1", "L2", "L3")
ROW_LABELS = (
    "positive_candidate",
    "negative_task_failure",
    "negative_local_failure",
    "diagnostic_gap",
    "quarantine",
    "unknown",
    "unverified",
    "stopped_budget",
    "stopped_no_progress",
    "stopped",
    "interrupted",
)
SOURCE_SCHEMA_VERSIONS = (ROLE_SCHEMA_VERSION,)
_L0_NULL_REASONS = {
    "round": "l0_role_has_no_round",
    "attempt": "l0_role_has_no_attempt",
}
BOUNDARY = {
    "training_eligible": False,
    "production_enabled": False,
    "formal_export": False,
}
ISOLATED_PREVIEW = "isolated_preview"
FORMAL_TRAINING = "formal_training"
DIAGNOSTIC_RECEIPT_SCHEMA = "minari.recursive-diagnostic/1"
GUARDED_ROW_SCHEMA = "minari.recursive-audit-row/1"
GUARDED_ROLE_VIEW_SCHEMA = "minari.guarded-role-supervision-row/1"
GUARDED_ROLE_EXPORT_SCHEMA = "minari.guarded-role-export/1"
_ROW_KINDS = {
    "L0": ("l0_upward_ask_recovery", "interaction_recovery"),
    "L1": ("decomposition_root", "decomposition_recursive", "decomposition_revision",
           "decomposition_decision"),
    "L2": ("initial_judgment", "revision", "feedback_revision", "l0_feedback_revision",
           "independent_failure_revision", "local_decision"),
    "L3": ("local_implementation",),
}
_ORIGINS = ("autonomous_model", "deterministic_runtime", "fixed_template_control",
            "scripted_or_mock", "human_filled", "unknown")
_NON_AUTONOMOUS_SOURCES = {
    "offline_scripted": "scripted_or_mock",
    "offline_http_fixture": "scripted_or_mock",
    "fixed_template_control": "fixed_template_control",
}
_SUPERVISION_CHECKS = {
    "L0": "l0_recovery_trace",
    "L1": "l1_decomposition_admission",
    "L2": "l2_independent_checks",
    "L3": "l3_independent_local_checks",
}

# ---------------------------------------------------------------------------
# P1-00 / NE:D-14 shared interface registration
# ---------------------------------------------------------------------------
#
# These constants and registration helpers freeze the executable names, version
# literals, bundle file set and deterministic ID encodings used by the P1-00
# contract vectors.  They deliberately do not migrate the existing guarded
# producer/consumer or wire A6 into Runtime/Store/Lineage: P5-01 owns the A6
# build/verify/consume implementation, and legacy record readers keep their
# original version semantics.

A6_ROLE_ROW_SCHEMA = "minari.a6-role-row/1"
A6_EXCLUSION_SCHEMA = "minari.a6-exclusion/1"
A6_BUNDLE_SCHEMA = "minari.a6-bundle/1"
A6_BUNDLE_FILES = ("rows.jsonl", "exclusions.jsonl", "manifest.json")
A6_FILE_DIGEST_KEYS = ("rows.jsonl", "exclusions.jsonl")
A6_GROUP_DOMAIN = "minari.a6-group/1"
A6_SOURCE_REGISTRY_VERSION = "minari.source-registry/1"
A6_ROLE_ACTIONS = {
    "L0": ("l0_lookup", "l0_observation_ref", "l0_clarify", "l0_stop"),
    "L1": ("l1_split", "l1_direct", "l1_revision"),
    "L2": ("l2_ask", "l2_propose", "l2_plan", "l2_behavior", "l2_bind",
           "l2_stop", "l2_typed_hole"),
    "L3": ("l3_implement", "l3_stop"),
}
A6_CHANGE_KINDS = (
    "independent_failure", "feedback", "gap", "gap_expired",
    "decomposition_change",
)
A6_CHANGE_KINDS_REQUIRING_FEEDBACK = ("independent_failure", "feedback")
A6_OUTCOME_LABELS = (
    "quarantine", "negative_local_failure", "negative_task_failure",
    "positive_candidate", "stopped_budget", "stopped_no_progress", "stopped",
    "interrupted", "diagnostic_gap", "unverified", "unknown",
)
A6_EXCLUSION_REASONS = (
    "no_role_model_output", "not_role_supervision_target", "unbound_invocation",
    "missing_source_artifact", "corrupt_artifact", "unsupported_source_version",
    "mixed_source_version", "invalid_row_schema", "duplicate_action_identity",
    "quarantined_not_representable", "unsupported_action",
)
A6_MASKED_SEGMENTS = (
    "system", "visible", "tools", "output_schema", "audit", "validator",
    "template_wrapper", "special_tokens",
)
A6_SPLIT_POLICY_VERSION = "minari-split-v1"
A6_SPLIT_SEED = "minari-split-v1"
A6_SPLIT_RATIOS = {"train": 80, "validation": 10, "test": 10}
A6_MIN_GROUPS_PER_EVAL = 1

# B.1-B.6 version literals, frozen together so downstream packages can import
# one registry instead of duplicating strings in tests or adapters.
SHARED_INTERFACE_VERSIONS = {
    "evidence": "minari.evidence/1",
    "failure_event": "minari.failure-event/1",
    "failure_pair": "minari.failure-pair/1",
    "session": "minari.session/1",
    "session_turn": "minari.session-turn/1",
    "semantic_cache_event": "minari.semantic-cache-event/1",
    "a6_role_row": A6_ROLE_ROW_SCHEMA,
    "a6_exclusion": A6_EXCLUSION_SCHEMA,
    "a6_bundle": A6_BUNDLE_SCHEMA,
    "independent_verification": "minari.independent-verification/1",
    "measurement": "minari.measurement/1",
    "l1_target_eligibility": "minari.l1-target-eligibility/1",
}
_HEX_REF = re.compile(r"[a-f0-9]{64}")
_L2_REF = re.compile(r"l2:[a-f0-9]{64}")
_STEP_REF = re.compile(r"l0_rec_steps:(\d+)")


def _store_label(store_root: Path) -> str:
    resolved = Path(store_root).resolve()
    try:
        return str(resolved.relative_to(Path(ROOT).resolve()))
    except ValueError:
        return str(resolved)


def _connect_readonly(store_root: Path) -> sqlite3.Connection:
    db_path = Path(store_root).resolve() / "index.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"missing RD-09 store index: {db_path}")
    connection = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def _read_artifact(store_root: Path, ref: str) -> Any:
    if not isinstance(ref, str) or not _HEX_REF.fullmatch(ref):
        raise ValueError(f"invalid content-addressed artifact reference: {ref!r}")
    path = Path(store_root) / "artifacts" / (ref + ".json")
    value = parse(path.read_text(encoding="utf-8"))
    if digest(value) != ref:
        raise ValueError(f"artifact digest mismatch for {ref}")
    return value


def _json_list(value: Any) -> list:
    if isinstance(value, list):
        return list(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = parse(value)
        except ValueError:
            return []
        if isinstance(parsed, list):
            return list(parsed)
    return []


def group_id_for(root_task_id: str, source_ref: str | None = None,
                 family_ref: str | None = None, component_ref: str | None = None,
                 language: str | None = None, *,
                 source: str | None = None, family: str | None = None,
                 component: str | None = None,
                 anchors: Sequence[Mapping[str, Any]] | None = None,
                 lineage_edges: Sequence[Mapping[str, Any]] | None = None) -> str:
    """Same root task (across runs) shares one opaque group for split isolation.

    Supplying source/family/component lineage removes root_task_id and language
    from the derivation, so same-lineage rows across runs, languages and root
    task ids share one group.  Legacy callers with no lineage keep the old id.
    """
    return _lineage_group_id_for(
        root_task_id, source_ref=source_ref, family_ref=family_ref,
        component_ref=component_ref, language=language,
        source=source, family=family, component=component,
        anchors=anchors, lineage_edges=lineage_edges,
    )


def split_for_group(group_id: str) -> str:
    selector = int(digest(["rd10-split-0.1", group_id])[:8], 16) % 10
    if selector == 0:
        return "test"
    if selector == 1:
        return "validation"
    return "train"


def _a6_contract_digest_material() -> dict:
    """Versioned public descriptors covered by the A6 target schema digest."""
    return {
        "row_schema": A6_ROLE_ROW_SCHEMA,
        "exclusion_schema": A6_EXCLUSION_SCHEMA,
        "bundle_schema": A6_BUNDLE_SCHEMA,
        "bundle_files": list(A6_BUNDLE_FILES),
        "file_digest_keys": list(A6_FILE_DIGEST_KEYS),
        "group_domain": A6_GROUP_DOMAIN,
        "role_actions": {role: list(actions)
                         for role, actions in A6_ROLE_ACTIONS.items()},
        "change_kinds": list(A6_CHANGE_KINDS),
        "outcome_labels": list(A6_OUTCOME_LABELS),
        "exclusion_reasons": list(A6_EXCLUSION_REASONS),
        "masked_segments": list(A6_MASKED_SEGMENTS),
        "split_policy_version": A6_SPLIT_POLICY_VERSION,
        "split_seed": A6_SPLIT_SEED,
        "split_ratios": dict(A6_SPLIT_RATIOS),
        "min_groups_per_eval": A6_MIN_GROUPS_PER_EVAL,
    }


def a6_version_registry() -> tuple[dict[str, Any], ...]:
    """Return the frozen NE:D-09/NE:D-14 source-version registry.

    Each entry is the closed responsibility-table object
    ``{registry_entry, source_entry, source_version, schema_digest?, parser,
    adapter, output_row_schema, status}``.  Fingerprints for the unversioned
    RD-09/EXP-10 schema constants are computed from the actual constants rather
    than copied literals.  The registry is descriptive: resolving a known
    source never executes a parser or grants reading/publishing authority.
    """
    from . import rd09_trial, role_schema

    rd09_digest = digest({
        "L1": rd09_trial.L1_SCHEMA,
        "L2": rd09_trial.L2_RESPONSE_SCHEMA,
        "L3": rd09_trial.L3_RESPONSE_SCHEMA,
    })
    role_v1_digest = digest({role: role_schema.OUTPUT_SCHEMAS[role]
                             for role in sorted(role_schema.OUTPUT_SCHEMAS)})
    role_v2_digest = digest({role: role_schema.OUTPUT_SCHEMAS_V2[role]
                             for role in sorted(role_schema.OUTPUT_SCHEMAS_V2)})
    rd10_digest = digest([SCHEMA_VERSION, EXPORT_SCHEMA_VERSION])
    a6_digest = digest(_a6_contract_digest_material())
    return (
        {
            "registry_entry": "rd09-role-calls",
            "source_entry": "data_factory.rd09_trial.L1_SCHEMA,L2_RESPONSE_SCHEMA,L3_RESPONSE_SCHEMA",
            "source_version": rd09_digest,
            "schema_digest": rd09_digest,
            "parser": "rd09_trial.historical_role_parser",
            "adapter": "registered-rd09-to-a6:P5-01",
            "output_row_schema": A6_ROLE_ROW_SCHEMA,
            "status": "legacy_read_only",
        },
        {
            "registry_entry": "exp10-role-calls",
            "source_entry": "data_factory.expansion_trial.L1_SCHEMA,L2_RESPONSE_SCHEMA,L3_RESPONSE_SCHEMA",
            "source_version": rd09_digest,
            "schema_digest": rd09_digest,
            "parser": "expansion_trial.historical_entry_parser",
            "adapter": "registered-exp10-to-a6:P5-01",
            "output_row_schema": A6_ROLE_ROW_SCHEMA,
            "status": "legacy_read_only",
        },
        {
            "registry_entry": "minari-role-v1",
            "source_entry": "data_factory.role_schema.OUTPUT_SCHEMAS",
            "source_version": role_schema.VERSION,
            "schema_digest": role_v1_digest,
            "parser": "role_schema.validate_output(v1)",
            "adapter": "registered-role-v1-to-a6:P5-01",
            "output_row_schema": A6_ROLE_ROW_SCHEMA,
            "status": "active",
        },
        {
            "registry_entry": "minari-role-v2",
            "source_entry": "data_factory.role_schema.OUTPUT_SCHEMAS_V2",
            "source_version": role_schema.VERSION_V2,
            "schema_digest": role_v2_digest,
            "parser": "role_schema.validate_output_v2",
            "adapter": "registered-role-v2-to-a6:P5-01",
            "output_row_schema": A6_ROLE_ROW_SCHEMA,
            "status": "active",
        },
        {
            "registry_entry": "rd10-export-v0.1",
            "source_entry": "data_factory.node_export.SCHEMA_VERSION,EXPORT_SCHEMA_VERSION",
            "source_version": SCHEMA_VERSION,
            "schema_digest": rd10_digest,
            "parser": "node_export.legacy_guarded_reader",
            "adapter": "legacy-version-native",
            "output_row_schema": SCHEMA_VERSION,
            "status": "legacy_read_only",
        },
        {
            "registry_entry": "a6-node-export",
            "source_entry": "data_factory.node_export.A6_ROLE_ROW_SCHEMA,A6_EXCLUSION_SCHEMA,A6_BUNDLE_SCHEMA",
            "source_version": A6_ROLE_ROW_SCHEMA,
            "schema_digest": a6_digest,
            "parser": "P5-01:a6.reference_verifier",
            "adapter": "P5-01:a6.native_rows",
            "output_row_schema": A6_ROLE_ROW_SCHEMA,
            "status": "active",
        },
    )


def a6_version_registry_digest() -> str:
    """Stable digest of the complete frozen source-version registry."""
    return digest(list(a6_version_registry()))


def a6_registry_snapshot() -> dict[str, Any]:
    """Manifest-facing immutable view of the NE:D-09/NE:D-14 registry."""
    entries = [deepcopy(entry) for entry in a6_version_registry()]
    return {
        "registry_version": A6_SOURCE_REGISTRY_VERSION,
        "registry_digest": digest(entries),
        "entries": entries,
    }


def resolve_a6_source(*, registry_entry: str | None = None,
                      source_entry: str | None = None,
                      source_version: str | None = None,
                      schema_digest: str | None = None) -> dict[str, Any]:
    """Resolve one explicit source version without shape guessing.

    Matching is by registry key, or by the explicit ``(source_entry,
    source_version, schema_digest)`` tuple.  Unknown/rejected entries raise
    ``unsupported_source_version``; non-unique matches raise
    ``ambiguous_source_version``.  A successful resolution is descriptive only
    and does not establish source permissions, snapshot integrity or authority.
    """
    entries = a6_version_registry()
    if registry_entry is not None:
        matches = [entry for entry in entries
                   if entry["registry_entry"] == registry_entry]
    else:
        if source_entry is None and source_version is None and schema_digest is None:
            raise ValueError("unsupported_source_version")
        matches = [entry for entry in entries
                   if (source_entry is None or entry["source_entry"] == source_entry)
                   and (source_version is None or entry["source_version"] == source_version)
                   and (schema_digest is None or entry.get("schema_digest") == schema_digest)]
    if not matches:
        raise ValueError("unsupported_source_version")
    if len(matches) != 1:
        raise ValueError("ambiguous_source_version")
    entry = matches[0]
    if registry_entry is not None and (
            (source_entry is not None and entry["source_entry"] != source_entry)
            or (source_version is not None and entry["source_version"] != source_version)
            or (schema_digest is not None
                and entry.get("schema_digest") != schema_digest)):
        raise ValueError("unsupported_source_version")
    if entry.get("status") == "rejected":
        raise ValueError("unsupported_source_version")
    return deepcopy(entry)


def _a6_sorted_unique_refs(value: Any) -> list[str] | None:
    if not isinstance(value, (list, tuple)):
        return None
    if not all(isinstance(item, str) and item for item in value):
        return None
    return sorted(set(value))


def a6_group_id(group_basis: Mapping[str, Any]) -> str:
    """Deterministically derive an A6 group ID from trusted anchors/edges."""
    if not isinstance(group_basis, Mapping):
        raise ValueError("group_basis_not_object")
    if group_basis.get("basis_version") != GROUP_BASIS_VERSION:
        raise ValueError("unsupported_group_basis_version")
    anchors = []
    for item in group_basis.get("anchors") or []:
        if not isinstance(item, Mapping):
            raise ValueError("invalid_group_anchor")
        kind, ref, evidence = item.get("kind"), item.get("ref"), item.get("evidence_ref")
        if not all(isinstance(value, str) and value for value in (kind, ref, evidence)):
            raise ValueError("invalid_group_anchor")
        snapshot = item.get("snapshot_ref")
        if snapshot is not None and (not isinstance(snapshot, str) or not snapshot):
            raise ValueError("invalid_group_anchor")
        anchors.append([kind, ref, snapshot, evidence])
    edges = []
    for item in group_basis.get("lineage_edges") or []:
        if not isinstance(item, Mapping):
            raise ValueError("invalid_group_edge")
        kind, source, target, evidence = (
            item.get("kind"), item.get("from_ref"), item.get("to_ref"),
            item.get("evidence_ref"),
        )
        if not all(isinstance(value, str) and value
                   for value in (kind, source, target, evidence)):
            raise ValueError("invalid_group_edge")
        edges.append([kind, source, target, evidence])
    anchors = sorted({tuple(item) for item in anchors})
    edges = sorted({tuple(item) for item in edges})
    if not anchors and not edges:
        raise ValueError("group_basis_unverifiable")
    material = {
        "anchors": [list(item) for item in anchors],
        "edges": [list(item) for item in edges],
    }
    return "a6group:" + digest({
        "domain": A6_GROUP_DOMAIN,
        "basis_version": GROUP_BASIS_VERSION,
        "material": material,
    })


def a6_action_key(record: Mapping[str, Any]) -> tuple:
    """Stable business key used to enforce one main record per action."""
    if not isinstance(record, Mapping):
        raise ValueError("record_not_object")
    action_ref = record.get("action_ref")
    if not isinstance(action_ref, str) or not action_ref:
        raise ValueError("missing_action_ref")
    return (
        record.get("source_store_id"), record.get("run_id"),
        record.get("root_task_id"), record.get("role"), action_ref,
    )


def a6_export_id(record: Mapping[str, Any]) -> str:
    """Stable, domain-separated A6 role-row ID (NE:D-08/NE:D-14)."""
    if not isinstance(record, Mapping):
        raise ValueError("record_not_object")
    required = ("source_store_id", "run_id", "root_task_id", "node_id", "role",
                "action_ref")
    if any(not isinstance(record.get(key), str) or not record.get(key)
           for key in required):
        raise ValueError("missing_export_identity")
    material = {
        "domain": A6_ROLE_ROW_SCHEMA,
        "schema_version": A6_ROLE_ROW_SCHEMA,
        "source_store_id": record["source_store_id"],
        "run_id": record["run_id"],
        "root_task_id": record["root_task_id"],
        "node_id": record["node_id"],
        "work_item_id": record.get("work_item_id"),
        "invocation_id": record.get("invocation_id"),
        "candidate_id": record.get("candidate_id"),
        "role": record["role"],
        "round": record.get("round"),
        "attempt": record.get("attempt"),
        "action_ref": record["action_ref"],
    }
    return "a6row:" + digest(material)


def a6_exclusion_id(record: Mapping[str, Any]) -> str:
    """Stable exclusion ID in a domain disjoint from role-row IDs."""
    if not isinstance(record, Mapping):
        raise ValueError("record_not_object")
    if not all(isinstance(record.get(key), str) and record.get(key)
               for key in ("source_store_id", "run_id", "action_ref", "reason_code")):
        raise ValueError("missing_exclusion_identity")
    material = {
        "domain": A6_EXCLUSION_SCHEMA,
        "schema_version": A6_EXCLUSION_SCHEMA,
        "source_store_id": record["source_store_id"],
        "run_id": record["run_id"],
        "root_task_id": record.get("root_task_id"),
        "node_id": record.get("node_id"),
        "work_item_id": record.get("work_item_id"),
        "invocation_id": record.get("invocation_id"),
        "call_id": record.get("call_id"),
        "role": record.get("role"),
        "action_ref": record["action_ref"],
        "reason_code": record["reason_code"],
    }
    return "a6excl:" + digest(material)


def a6_record_content_digest(record: Mapping[str, Any]) -> str:
    """Content digest for A6 records with the circular bundle_id excluded."""
    if not isinstance(record, Mapping):
        raise ValueError("record_not_object")
    return digest({key: deepcopy(value) for key, value in record.items()
                   if key != "bundle_id"})


def a6_bundle_id(manifest: Mapping[str, Any],
                 rows: Sequence[Mapping[str, Any]] = (),
                 exclusions: Sequence[Mapping[str, Any]] = ()) -> str:
    """Stable A6 manifest ID derived without a circular file/bundle hash.

    NE:D-08 binds the manifest Schema, sorted record IDs and content digests
    (excluding each record's own ``bundle_id``), source snapshot digests and
    effective policy/seed/registry versions.  File hashes are verified
    separately after ``bundle_id`` is materialized into every record.
    """
    if not isinstance(manifest, Mapping):
        raise ValueError("manifest_not_object")
    if manifest.get("schema_version") != A6_BUNDLE_SCHEMA:
        raise ValueError("a6_bundle_schema_version")
    records = []
    for record in rows:
        records.append({"record_kind": "row", "id": record.get("export_id"),
                        "content_digest": a6_record_content_digest(record)})
    for record in exclusions:
        records.append({"record_kind": "exclusion", "id": record.get("exclusion_id"),
                        "content_digest": a6_record_content_digest(record)})
    if not all(isinstance(item["id"], str) and item["id"] for item in records):
        raise ValueError("missing_bundle_record_identity")
    records.sort(key=lambda item: (item["id"], item["record_kind"]))
    source_stores = manifest.get("source_stores")
    if not isinstance(source_stores, (list, tuple)):
        raise ValueError("missing_source_stores")
    snapshots = sorted({item.get("snapshot_digest") for item in source_stores
                        if isinstance(item, Mapping) and isinstance(
                            item.get("snapshot_digest"), str)})
    policy = manifest.get("split_policy")
    registry = manifest.get("registry_snapshot")
    if not isinstance(policy, Mapping) or not isinstance(registry, Mapping):
        raise ValueError("missing_bundle_policy_or_registry")
    return "a6bundle:" + digest({
        "domain": A6_BUNDLE_SCHEMA,
        "manifest_schema": manifest.get("schema_version"),
        "records": records,
        "source_snapshot_digests": snapshots,
        "policy_version": policy.get("policy_version"),
        "seed": policy.get("seed"),
        "registry_version": registry.get("registry_version"),
        "registry_digest": registry.get("registry_digest"),
    })


def a6_bundle_paths(destination: Path | str) -> dict[str, Path]:
    """Return the three registered files of an A6 package."""
    directory = Path(destination)
    return {name: directory / name for name in A6_BUNDLE_FILES}


def export_id_for(*, run_id: str, layer: str, root_task_id: str, node_id: str,
                  invocation_key: str, round_no: int | None,
                  attempt_no: int | None) -> str:
    return "rd10:" + digest([
        SCHEMA_VERSION, run_id, layer, root_task_id, node_id,
        invocation_key, round_no, attempt_no,
    ])


def _call_summary(call: Mapping[str, Any]) -> dict:
    return {
        "call_id": call.get("call_id"),
        "invocation_id": call.get("invocation_id"),
        "role": call.get("role"),
        "status": call.get("status"),
        "served_model": call.get("served_model"),
        "request_digest": call.get("request_digest"),
        "prompt_tokens": call.get("prompt_tokens"),
        "completion_tokens": call.get("completion_tokens"),
        "total_tokens": call.get("total_tokens"),
    }


def _l2_verdict(validator: Any) -> tuple[str, dict]:
    if not isinstance(validator, dict):
        return "UNKNOWN", {}
    checks = validator.get("checks")
    if not isinstance(checks, dict) or not checks:
        return "UNKNOWN", {}
    verdicts = []
    for entry in checks.values():
        if isinstance(entry, dict) and isinstance(entry.get("verdict"), str):
            verdicts.append(entry["verdict"])
    if any(verdict == "FAIL" for verdict in verdicts):
        return "FAIL", checks
    if verdicts and all(verdict == "PASS" for verdict in verdicts):
        return "PASS", checks
    return "UNKNOWN", checks


class _StoreReader:
    """Read-only access to one RD-09 Store."""

    def __init__(self, store_root: Path | str):
        self.root = Path(store_root).resolve()
        self.label = _store_label(self.root)
        self.connection = _connect_readonly(self.root)
        self.summary = self._read_summary()
        run_id = self.summary.get("run_id")
        db_runs = [row[0] for row in self.connection.execute(
            "SELECT DISTINCT run_id FROM rd09_school_calls")]
        if not run_id and db_runs:
            run_id = db_runs[0]
        if not isinstance(run_id, str) or not run_id:
            raise ValueError(f"missing run_id in {self.root}")
        if db_runs and set(db_runs) != {run_id}:
            raise ValueError(f"store run_id mismatch: {db_runs} vs {run_id}")
        self.run_id = run_id
        self.task_outcomes: dict[str, str] = {}
        for task in self.summary.get("tasks") or []:
            if isinstance(task, dict) and isinstance(task.get("task_id"), str):
                state = task.get("final_state")
                self.task_outcomes[task["task_id"]] = (
                    state if state in ("PASS", "FAIL", "UNKNOWN") else "UNKNOWN"
                )
        self.l2_artifacts = {
            row["ref"]: row for row in self.rows(
                "SELECT ref, kind, payload FROM l2_reason_artifacts WHERE run_id=?",
                (self.run_id,),
            )
        }
        self.calls = self.rows(
            "SELECT * FROM rd09_school_calls WHERE run_id=? ORDER BY rowid",
            (self.run_id,),
        )
        self.call_by_call_id = {row["call_id"]: row for row in self.calls}
        self.call_by_invocation: dict[str, dict] = {}
        for row in self.calls:
            self.call_by_invocation.setdefault(row["invocation_id"], row)

    def _read_summary(self) -> dict:
        path = self.root / "summary.json"
        if not path.is_file():
            return {}
        return parse(path.read_text(encoding="utf-8"))

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(row) for row in self.connection.execute(sql, params)]

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "_StoreReader":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def l2_artifact(self, ref: str | None, expected_kind: str | None = None) -> dict | None:
        if not isinstance(ref, str):
            return None
        row = self.l2_artifacts.get(ref)
        if row is None:
            return None
        if expected_kind is not None and row["kind"] != expected_kind:
            return None
        payload = parse(row["payload"])
        if ref != "l2:" + digest([row["kind"], payload]):
            return None
        return payload

    def call_bundle(self, call: dict | None, *, issues: list[str]) -> dict:
        """Return the exact then-visible request snapshot and stored response."""
        bundle = {
            "request": None,
            "response": None,
            "request_ref": None,
            "response_ref": None,
            "raw_ref": None,
            "call": None,
        }
        if call is None:
            issues.append("missing_school_call")
            return bundle
        bundle["call"] = _call_summary(call)
        bundle["request_ref"] = call.get("request_ref")
        bundle["response_ref"] = call.get("response_ref")
        bundle["raw_ref"] = call.get("raw_ref")
        if call.get("status") != "OK":
            issues.append("school_call_not_ok")
        try:
            request = _read_artifact(self.root, call.get("request_ref") or "")
        except (OSError, ValueError):
            issues.append("missing_request_artifact")
            request = None
        if isinstance(request, dict):
            bundle["request"] = request
            expected_digest = digest({
                "model": request.get("model"),
                "system": request.get("system"),
                "visible": request.get("visible"),
                "output_schema": request.get("output_schema"),
            })
            if expected_digest != call.get("request_digest"):
                issues.append("request_digest_mismatch")
        try:
            bundle["response"] = _read_artifact(self.root, call.get("response_ref") or "")
        except (OSError, ValueError):
            issues.append("missing_response_artifact")
        return bundle


def _match_l1_call(reader: _StoreReader, event: Mapping[str, Any]) -> dict | None:
    invocation = str(event.get("invocation_id") or "")
    match = re.match(r"^(.*):r(\d+):a(\d+)$", invocation)
    if not match:
        return None
    prefix = match.group(1) + ":r" + match.group(2) + ":"
    suffix = ":a" + match.group(3)
    candidates = [
        call for call in reader.calls
        if call.get("role") == "L1"
        and call.get("task_id") == event.get("task_id")
        and call.get("node_id") == event.get("node_id")
        and str(call.get("call_id") or "").startswith(prefix)
        and str(call.get("call_id") or "").endswith(suffix)
    ]
    return candidates[0] if len(candidates) == 1 else None


def _l1_rows(reader: _StoreReader) -> list[dict]:
    rows = []
    events = reader.rows(
        "SELECT rowid, * FROM l1_decomp_events WHERE run_id=? ORDER BY rowid",
        (reader.run_id,),
    )
    round_items = {
        row["invocation_id"]: row for row in reader.rows(
            "SELECT * FROM node_round_items WHERE run_id=? AND role='L1'", (reader.run_id,))
    }
    graphs = {
        (row["task_id"], int(row["revision"])): row["snapshot"]
        for row in reader.rows(
            "SELECT task_id, revision, snapshot FROM node_graph_revisions WHERE run_id=?",
            (reader.run_id,))
    }
    for event_row in events:
        issues: list[str] = []
        event = parse(event_row["payload"])
        invocation_id = event.get("invocation_id") or event_row["invocation_id"]
        task_id = event.get("task_id") or event_row["task_id"]
        node_id = event.get("node_id") or event_row["node_id"]
        round_item = round_items.get(invocation_id)
        if round_item is None:
            issues.append("missing_round_item")
        call = _match_l1_call(reader, event)
        if call is None:
            issues.append("missing_school_call")
        bundle = reader.call_bundle(call, issues=issues)
        request = bundle["request"] or {}
        response = bundle["response"]
        visible = request.get("visible") if isinstance(request.get("visible"), dict) else {}
        system = request.get("system")
        if response is not None and response != event.get("proposal"):
            issues.append("l1_response_proposal_mismatch")
        feedback_ref = event.get("feedback_ref")
        if round_item is not None and round_item.get("feedback_ref") != feedback_ref:
            issues.append("l1_feedback_ref_mismatch")
        status = event.get("status")
        if status != "ACCEPTED":
            issues.append("l1_not_accepted")
        output_revision = event.get("output_revision")
        graph_snapshot = graphs.get((task_id, output_revision))
        if graph_snapshot is None:
            issues.append("missing_graph_revision")
        if feedback_ref is not None:
            row_kind = "decomposition_revision"
        elif visible.get("stage") == "root":
            row_kind = "decomposition_root"
        else:
            row_kind = "decomposition_recursive"
        work_item_id = (round_item or {}).get("work_item_id") or event.get("work_item_id")
        round_no = (round_item or {}).get("round")
        attempt_no = (round_item or {}).get("attempt")
        validator_refs = _json_list((round_item or {}).get("validator_refs"))
        verdict = "PASS" if status == "ACCEPTED" and graph_snapshot is not None else "FAIL"
        gid = group_id_for(task_id)
        row = {
            "schema_version": SCHEMA_VERSION,
            "export_id": export_id_for(
                run_id=reader.run_id, layer="L1", root_task_id=task_id, node_id=node_id,
                invocation_key=invocation_id, round_no=round_no, attempt_no=attempt_no),
            "run_id": reader.run_id,
            "source_store": reader.label,
            "root_task_id": task_id,
            "group_id": gid,
            "group_split": split_for_group(gid),
            "layer": "L1",
            "role": "L1",
            "row_kind": row_kind,
            "node_id": node_id,
            "work_item_id": work_item_id,
            "round": round_no,
            "attempt": attempt_no,
            "invocation_id": invocation_id,
            "call_id": (call or {}).get("call_id"),
            "feedback_ref": feedback_ref,
            "feedback_evidence": None,
            "change_kind": (round_item or {}).get("change_kind"),
            "change_ref": (round_item or {}).get("change_ref"),
            "input_refs": _json_list((round_item or {}).get("input_refs")),
            "output_refs": _json_list((round_item or {}).get("output_refs")),
            "validator_refs": validator_refs,
            "request_ref": bundle["request_ref"],
            "response_ref": bundle["response_ref"],
            "input": {"system": system, "visible": visible},
            "output": response,
            "validator": {
                "kind": "l1_decomposition_admission",
                "verdict": verdict,
                "status": status,
                "evidence_ref": "l1_decomp_events:" + invocation_id,
                "fingerprint": event_row["fingerprint"],
                "input_revision": event.get("input_revision"),
                "output_revision": output_revision,
                "graph_revision_present": graph_snapshot is not None,
                "graph_snapshot_digest": digest(parse(graph_snapshot)) if graph_snapshot else None,
            },
            "provenance": {
                "source_call": bundle["call"],
                "l1_artifact_ref": event.get("artifact_ref"),
                "decomposition_intents": event.get("decomposition_intents"),
                "candidate_id": event.get("candidate_id"),
                "recorded_validator_refs": validator_refs,
                "raw_ref": bundle["raw_ref"],
            },
            "outcome": {
                "task_outcome": reader.task_outcomes.get(task_id, "UNKNOWN"),
                "label": "pending",
                "positive_candidate": False,
                "business_status": status,
                "node_closed": None,
                "validator_verdict": verdict,
                "quarantine_reasons": sorted(set(issues)),
            },
            **BOUNDARY,
        }
        _finalize_row(row)
        rows.append(row)
    return rows


def _feedback_evidence(reader: _StoreReader, feedback_ref: str | None,
                       change_kind: str | None, visible: Mapping[str, Any],
                       prior_items: list[dict], round_no: int | None) -> dict | None:
    if feedback_ref is None:
        return None
    prior_validator = reader.l2_artifact(feedback_ref, "validator")
    prior_verdict, prior_checks = _l2_verdict(prior_validator)
    block = visible.get("feedback") if isinstance(visible.get("feedback"), dict) else {}
    prior_rounds = [
        int(item["round"]) for item in prior_items
        if round_no is not None and int(item["round"]) < int(round_no)
    ]
    return {
        "ref": feedback_ref,
        "change_kind": change_kind,
        "prior_round": max(prior_rounds) if prior_rounds else None,
        "prior_validator_verdict": prior_verdict,
        "prior_checks": prior_checks,
        "gap_response": block.get("gap_response"),
    }


def _l2_rows(reader: _StoreReader) -> list[dict]:
    rows = []
    submissions = reader.rows(
        "SELECT rowid, * FROM l2_reason_submissions WHERE run_id=? ORDER BY rowid",
        (reader.run_id,),
    )
    round_items = {
        row["invocation_id"]: row for row in reader.rows(
            "SELECT * FROM node_round_items WHERE run_id=? AND role='L2'", (reader.run_id,))
    }
    prior_rounds: dict[tuple[str, str], list[dict]] = {}
    for item in sorted(round_items.values(),
                       key=lambda value: (value["task_id"], value["node_id"], int(value["round"]))):
        prior_rounds.setdefault((item["task_id"], item["node_id"]), []).append(item)
    for submission in submissions:
        issues: list[str] = []
        receipt = parse(submission["receipt"])
        invocation_id = submission["invocation_id"]
        task_id = submission["task_id"]
        node_id = submission["node_id"]
        round_data = receipt.get("round") or {}
        round_item = round_items.get(invocation_id)
        if round_item is None:
            issues.append("missing_round_item")
        round_no = round_data.get("round", (round_item or {}).get("round"))
        attempt_no = round_data.get("attempt", (round_item or {}).get("attempt"))
        input_refs = list(round_data.get("input_refs") or [])
        output_refs = list(round_data.get("output_refs") or [])
        validator_refs = list(round_data.get("validator_refs") or [])
        if not input_refs:
            issues.append("missing_projection_ref")
        if not output_refs:
            issues.append("missing_output_ref")
        if not validator_refs:
            issues.append("missing_validator_ref")
        projection_ref = input_refs[0] if input_refs else None
        output_ref = output_refs[0] if output_refs else None
        validator_ref = validator_refs[0] if validator_refs else None
        projection = reader.l2_artifact(projection_ref, "projection")
        output = reader.l2_artifact(output_ref, "output")
        validator_payload = reader.l2_artifact(validator_ref, "validator")
        if projection is None:
            issues.append("unresolvable_projection")
        if output is None:
            issues.append("unresolvable_output")
        if validator_payload is None:
            issues.append("unresolvable_validator")
        feedback_ref = round_data.get("feedback_ref")
        change_kind = round_data.get("change_kind")
        change_ref = round_data.get("change_ref")
        if round_item is not None and round_item.get("feedback_ref") != feedback_ref:
            issues.append("l2_feedback_ref_mismatch")
        call = reader.call_by_call_id.get(invocation_id) or reader.call_by_invocation.get(invocation_id)
        bundle = reader.call_bundle(call, issues=issues)
        request = bundle["request"] or {}
        visible = request.get("visible") if isinstance(request.get("visible"), dict) else {}
        system = request.get("system")
        if projection is not None and isinstance(projection.get("input"), dict):
            if visible != projection["input"]:
                issues.append("projection_request_visible_mismatch")
        if isinstance(bundle["response"], dict) and isinstance(output, dict):
            if (bundle["response"].get("kind") != output.get("kind")
                    or bundle["response"].get("payload") != output.get("payload")):
                issues.append("l2_response_output_mismatch")
        if round_no is not None and int(round_no) > 1:
            preceding = [
                item for item in prior_rounds.get((task_id, node_id), [])
                if int(item["round"]) < int(round_no)
            ]
            prev_validators = _json_list((preceding[-1] if preceding else {}).get("validator_refs"))
            if not feedback_ref:
                issues.append("missing_feedback_ref")
            elif feedback_ref not in prev_validators:
                issues.append("feedback_ref_not_prior_validator")
        elif round_no is not None and int(round_no) == 1 and feedback_ref:
            issues.append("first_round_feedback_forbidden")
        if feedback_ref:
            block = visible.get("feedback") if isinstance(visible.get("feedback"), dict) else None
            if not block or block.get("ref") != feedback_ref:
                issues.append("feedback_not_in_projection")
        verdict, checks = _l2_verdict(validator_payload)
        output_kind = output.get("kind") if isinstance(output, dict) else None
        if output_kind == "gap":
            row_kind = "diagnostic_gap"
        elif round_no == 1:
            row_kind = "initial_judgment"
        elif change_kind == "feedback":
            row_kind = "feedback_revision"
        elif change_kind == "gap":
            row_kind = "l0_feedback_revision"
        elif change_kind == "independent_failure":
            row_kind = "independent_failure_revision"
        else:
            row_kind = "revision"
        gid = group_id_for(task_id)
        row = {
            "schema_version": SCHEMA_VERSION,
            "export_id": export_id_for(
                run_id=reader.run_id, layer="L2", root_task_id=task_id, node_id=node_id,
                invocation_key=invocation_id, round_no=round_no, attempt_no=attempt_no),
            "run_id": reader.run_id,
            "source_store": reader.label,
            "root_task_id": task_id,
            "group_id": gid,
            "group_split": split_for_group(gid),
            "layer": "L2",
            "role": "L2",
            "row_kind": row_kind,
            "output_kind": output_kind,
            "node_id": node_id,
            "work_item_id": (round_item or {}).get("work_item_id") or round_data.get("work_item_id"),
            "round": round_no,
            "attempt": attempt_no,
            "invocation_id": invocation_id,
            "call_id": (call or {}).get("call_id"),
            "feedback_ref": feedback_ref,
            "feedback_evidence": _feedback_evidence(
                reader, feedback_ref, change_kind, visible,
                prior_rounds.get((task_id, node_id), []), round_no),
            "change_kind": change_kind,
            "change_ref": change_ref,
            "input_refs": input_refs,
            "output_refs": output_refs,
            "validator_refs": validator_refs,
            "request_ref": bundle["request_ref"],
            "response_ref": bundle["response_ref"],
            "input": {"system": system, "visible": visible},
            "output": output,
            "validator": {
                "kind": "l2_local_check",
                "verdict": verdict,
                "output_ref": (validator_payload or {}).get("output_ref"),
                "checks": checks,
            },
            "provenance": {
                "source_call": bundle["call"],
                "projection_ref": projection_ref,
                "projection_change_kind": (projection or {}).get("change_kind"),
                "output_ref": output_ref,
                "validator_ref": validator_ref,
                "receipt": {
                    "work_status": receipt.get("work_status"),
                    "business_status": receipt.get("business_status"),
                    "node_closed": receipt.get("node_closed"),
                    "request": receipt.get("request"),
                    "proposal": receipt.get("proposal"),
                },
                "raw_ref": bundle["raw_ref"],
            },
            "outcome": {
                "task_outcome": reader.task_outcomes.get(task_id, "UNKNOWN"),
                "label": "pending",
                "positive_candidate": False,
                "business_status": receipt.get("business_status"),
                "node_closed": receipt.get("node_closed"),
                "validator_verdict": verdict,
                "quarantine_reasons": sorted(set(issues)),
            },
            **BOUNDARY,
        }
        _finalize_row(row)
        rows.append(row)
    return rows


def _l3_rows(reader: _StoreReader) -> list[dict]:
    rows = []
    works = reader.rows(
        "SELECT rowid, * FROM l3_comp_work WHERE run_id=? ORDER BY rowid", (reader.run_id,))
    round_by_work = {
        row["work_item_id"]: row for row in reader.rows(
            "SELECT * FROM node_round_items WHERE run_id=? AND role='L3'", (reader.run_id,))
    }
    l2_rounds: dict[tuple[str, str], list[dict]] = {}
    for item in reader.rows(
            "SELECT * FROM node_round_items WHERE run_id=? AND role='L2' ORDER BY rowid",
            (reader.run_id,)):
        l2_rounds.setdefault((item["task_id"], item["node_id"]), []).append(item)
    for work in works:
        issues: list[str] = []
        task_id = work["task_id"]
        node_id = work["node_id"]
        round_item = round_by_work.get(work.get("round_work_item_id"))
        if round_item is None:
            issues.append("missing_round_item")
        patch_refs = _json_list(work.get("patch_refs"))
        candidate = None
        if patch_refs:
            try:
                candidate = _read_artifact(reader.root, patch_refs[0])
            except (OSError, ValueError):
                issues.append("unresolvable_patch_artifact")
        else:
            issues.append("missing_patch_ref")
        call_id = candidate.get("call_id") if isinstance(candidate, dict) else None
        call = reader.call_by_call_id.get(call_id) if call_id else None
        bundle = reader.call_bundle(call, issues=issues)
        request = bundle["request"] or {}
        response = bundle["response"]
        visible = request.get("visible") if isinstance(request.get("visible"), dict) else {}
        system = request.get("system")
        if isinstance(candidate, dict) and isinstance(response, dict):
            expected = {key: candidate.get(key) for key in ("artifact_kind", "content", "notes")}
            if response != expected:
                issues.append("l3_response_candidate_mismatch")
        feedback_ref = (round_item or {}).get("feedback_ref")
        if work.get("status") != "DONE":
            issues.append("l3_not_done")
        prior_l2 = [
            item for item in l2_rounds.get((task_id, node_id), [])
            if round_item is None or int(item["round"]) < int(round_item["round"])
        ]
        if prior_l2:
            prior_validators = _json_list(prior_l2[-1].get("validator_refs"))
            if not feedback_ref or feedback_ref not in prior_validators:
                issues.append("l3_feedback_not_prior_l2_validator")
        local_checks_raw = parse(work["local_checks"]) if work.get("local_checks") else {}
        check_results = {}
        for check_id, ref in sorted(local_checks_raw.items()):
            try:
                artifact = _read_artifact(reader.root, ref)
            except (OSError, ValueError):
                issues.append("unresolvable_local_check")
                continue
            check_results[check_id] = {
                "artifact_ref": ref,
                "public_check": artifact.get("public_check"),
                "result": artifact.get("result"),
            }
        all_checks_pass = bool(check_results) and all(
            isinstance(entry.get("result"), dict)
            and entry["result"].get("verdict") == "PASS"
            for entry in check_results.values()
        )
        verdict = (
            "PASS" if work.get("status") == "DONE"
            and work.get("local_verification") == "PASS"
            and all_checks_pass else "FAIL"
        )
        feedback_evidence = None
        if feedback_ref is not None:
            feedback_evidence = {
                "ref": feedback_ref,
                "kind": "l2_verified_behavior",
                "prior_l2_round": prior_l2[-1]["round"] if prior_l2 else None,
                "prior_validator_verdict": "PASS" if prior_l2 else "UNKNOWN",
            }
        gid = group_id_for(task_id)
        row = {
            "schema_version": SCHEMA_VERSION,
            "export_id": export_id_for(
                run_id=reader.run_id, layer="L3", root_task_id=task_id, node_id=node_id,
                invocation_key=(round_item or {}).get("invocation_id") or work["invocation_id"],
                round_no=(round_item or {}).get("round"),
                attempt_no=(round_item or {}).get("attempt")),
            "run_id": reader.run_id,
            "source_store": reader.label,
            "root_task_id": task_id,
            "group_id": gid,
            "group_split": split_for_group(gid),
            "layer": "L3",
            "role": "L3",
            "row_kind": "local_implementation",
            "node_id": node_id,
            "work_item_id": (round_item or {}).get("work_item_id"),
            "round": (round_item or {}).get("round"),
            "attempt": (round_item or {}).get("attempt"),
            "invocation_id": (round_item or {}).get("invocation_id") or work["invocation_id"],
            "call_id": (call or {}).get("call_id"),
            "feedback_ref": feedback_ref,
            "feedback_evidence": feedback_evidence,
            "change_kind": (round_item or {}).get("change_kind"),
            "change_ref": (round_item or {}).get("change_ref"),
            "input_refs": _json_list((round_item or {}).get("input_refs")) or _json_list(work.get("input_refs")),
            "output_refs": _json_list((round_item or {}).get("output_refs")) or _json_list(work.get("output_refs")),
            "validator_refs": _json_list((round_item or {}).get("validator_refs")) or _json_list(work.get("validator_refs")),
            "request_ref": bundle["request_ref"],
            "response_ref": bundle["response_ref"],
            "input": {"system": system, "visible": visible},
            "output": response if isinstance(response, dict) else (
                {key: candidate.get(key) for key in ("artifact_kind", "content", "notes")}
                if isinstance(candidate, dict) else None
            ),
            "validator": {
                "kind": "l3_public_local_check",
                "verdict": verdict,
                "status": work.get("status"),
                "local_verification": work.get("local_verification"),
                "checks": check_results,
            },
            "provenance": {
                "source_call": bundle["call"],
                "l3_work_item_id": work["work_item_id"],
                "patch_refs": patch_refs,
                "behavior_ref": work.get("behavior_ref"),
                "behavior_evidence_refs": _json_list(work.get("behavior_evidence_refs")),
                "authority_ref": work.get("authority_ref"),
                "authorized_reads": _json_list(work.get("authorized_reads")),
                "authorized_writes": _json_list(work.get("authorized_writes")),
                "dependency_bindings": parse(work["dependency_bindings"]) if work.get("dependency_bindings") else {},
                "local_check_refs": local_checks_raw,
                "failure_class": work.get("failure_class"),
                "flowback_id": work.get("flowback_id"),
                "raw_ref": bundle["raw_ref"],
            },
            "outcome": {
                "task_outcome": reader.task_outcomes.get(task_id, "UNKNOWN"),
                "label": "pending",
                "positive_candidate": False,
                "business_status": work.get("status"),
                "node_closed": work.get("status") == "DONE" and work.get("local_verification") == "PASS",
                "validator_verdict": verdict,
                "quarantine_reasons": sorted(set(issues)),
            },
            **BOUNDARY,
        }
        _finalize_row(row)
        rows.append(row)
    return rows


def _l0_rows(reader: _StoreReader) -> list[dict]:
    rows = []
    requests = reader.rows(
        "SELECT rowid, * FROM l0_rec_requests WHERE run_id=? ORDER BY rowid",
        (reader.run_id,),
    )
    steps_by_request: dict[str, list[dict]] = {}
    for step in reader.rows(
            "SELECT * FROM l0_rec_steps WHERE run_id=? ORDER BY request_id, seq",
            (reader.run_id,)):
        steps_by_request.setdefault(step["request_id"], []).append(step)
    responses = {
        row["request_id"]: row for row in reader.rows(
            "SELECT * FROM l0_rec_responses WHERE run_id=?", (reader.run_id,))
    }
    try:
        abandoned = {
            row["request_id"]: row for row in reader.rows(
                "SELECT request_id, reason, created_at FROM l0_rec_abandonments")
        }
    except sqlite3.OperationalError:
        abandoned = {}
    gap_triggers: dict[tuple[str, str, str], dict] = {}
    for submission in reader.rows(
            "SELECT * FROM l2_reason_submissions WHERE run_id=?", (reader.run_id,)):
        receipt = parse(submission["receipt"])
        l2_request = receipt.get("request")
        if isinstance(l2_request, dict) and l2_request.get("request_id"):
            gap_triggers[(submission["task_id"], submission["node_id"],
                          l2_request["request_id"])] = {
                "l2_invocation_id": submission["invocation_id"],
                "l2_round_work_item_id": (receipt.get("round") or {}).get("work_item_id"),
                "l2_round": (receipt.get("round") or {}).get("round"),
            }
    for request_row in requests:
        issues: list[str] = []
        request_id = request_row["request_id"]
        task_id = request_row["task_id"]
        node_id = request_row["node_id"]
        steps = steps_by_request.get(request_id, [])
        response = responses.get(request_id)
        abandoned_row = abandoned.get(request_id)
        status = "ABANDONED" if abandoned_row is not None else request_row.get("status")
        if status == "WOKEN":
            if response is None:
                issues.append("missing_l0_response")
        elif status != "ABANDONED":
            issues.append("l0_not_woken")
        if not steps:
            issues.append("missing_l0_steps")
        step_payloads = [
            {
                "step_id": step["step_id"],
                "seq": step["seq"],
                "stage": step["stage"],
                "outcome": step["outcome"],
                "source_refs": _json_list(step.get("source_refs")),
                "payload": parse(step["payload"]) if step.get("payload") else {},
                "tool_ref": step.get("tool_ref"),
                "authorization_ref": step.get("authorization_ref"),
                "license": step.get("license"),
                "permissions": step.get("permissions"),
                "created_at": step.get("created_at"),
            }
            for step in steps
        ]
        verdict = (
            "PASS" if status == "WOKEN"
            and response is not None and bool(steps) else "UNKNOWN"
        )
        step_refs = ["l0_rec_steps:" + str(step["step_id"]) for step in steps]
        l0_block = {
            "request_id": request_id,
            "request_invocation_id": request_row.get("request_invocation_id"),
            "action_seq": 1,
            "step_refs": step_refs,
            "response_id": (response or {}).get("response_id"),
            "wake_ref": (
                "l0-response:" + str(response["response_id"]) if response is not None else None
            ),
        }
        request_input = {
            "request_id": request_id,
            "request_invocation_id": request_row.get("request_invocation_id"),
            "task_id": task_id,
            "node_id": node_id,
            "work_item_id": request_row.get("work_item_id"),
            "graph_revision": request_row.get("graph_revision"),
            "node_version": request_row.get("node_version"),
            "gap_key": request_row.get("gap_key"),
            "description": request_row.get("description"),
            "requested_fact": request_row.get("requested_fact"),
            "status": request_row.get("status"),
            "created_at": request_row.get("created_at"),
        }
        response_output = None
        if response is not None:
            response_output = {
                "response_id": response["response_id"],
                "response_invocation_id": response.get("response_invocation_id"),
                "response_kind": response.get("response_kind"),
                "facts": parse(response["facts"]) if response.get("facts") else {},
                "source_refs": _json_list(response.get("source_refs")),
                "source_metadata": _json_list(response.get("source_metadata")),
                "created_at": response.get("created_at"),
            }
        gid = group_id_for(task_id)
        row = {
            "schema_version": SCHEMA_VERSION,
            "export_id": export_id_for(
                run_id=reader.run_id, layer="L0", root_task_id=task_id, node_id=node_id,
                invocation_key=str(request_row.get("request_invocation_id") or request_id),
                round_no=None, attempt_no=None),
            "run_id": reader.run_id,
            "source_store": reader.label,
            "root_task_id": task_id,
            "group_id": gid,
            "group_split": split_for_group(gid),
            "layer": "L0",
            "role": "L0",
            "row_kind": "l0_upward_ask_recovery",
            "node_id": node_id,
            "work_item_id": request_row.get("work_item_id"),
            "round": None,
            "attempt": None,
            "null_reasons": dict(_L0_NULL_REASONS),
            "l0": l0_block,
            "invocation_id": request_row.get("request_invocation_id"),
            "call_id": None,
            "feedback_ref": None,
            "feedback_evidence": None,
            "change_kind": None,
            "change_ref": None,
            "input_refs": [],
            "output_refs": [response_output["response_id"]] if response_output else [],
            "validator_refs": [],
            "request_ref": None,
            "response_ref": None,
            "input": {"request": request_input, "steps": step_payloads},
            "output": response_output,
            "validator": {
                "kind": "l0_recovery_trace",
                "request_id": request_id,
                "step_refs": step_refs,
                "verdict": verdict,
                "status": status,
                "response_present": response is not None,
                "response_kind": (response or {}).get("response_kind"),
                "steps": step_payloads,
            },
            "provenance": {
                "request_id": request_id,
                "response_id": (response or {}).get("response_id"),
                "gap_key": request_row.get("gap_key"),
                "graph_revision": request_row.get("graph_revision"),
                "node_version": request_row.get("node_version"),
                "created_at": request_row.get("created_at"),
                "resolved_at": request_row.get("resolved_at"),
                "abandoned_reason": (abandoned_row or {}).get("reason"),
                "abandoned_at": (abandoned_row or {}).get("created_at"),
                "triggered_by_l2": gap_triggers.get((task_id, node_id, request_row.get("gap_key"))),
            },
            "outcome": {
                "task_outcome": reader.task_outcomes.get(task_id, "UNKNOWN"),
                "label": "pending",
                "positive_candidate": False,
                "business_status": status,
                "settlement_status": "ABANDONED" if status == "ABANDONED" else None,
                "node_closed": None,
                "validator_verdict": verdict,
                "quarantine_reasons": sorted(set(issues)),
            },
            **BOUNDARY,
        }
        _finalize_row(row)
        rows.append(row)
    return rows


def _origin_for_source(source_kind: Any) -> str:
    if not isinstance(source_kind, str):
        return "unknown"
    if source_kind == "autonomous_model":
        return "autonomous_model"
    return _NON_AUTONOMOUS_SOURCES.get(source_kind, "unknown")


def _recorded_origin(row: Mapping[str, Any]) -> str:
    source_kind = row["provenance"].get("source_kind")
    if row.get("row_kind") == "l0_upward_ask_recovery" and not source_kind:
        return "deterministic_runtime"
    if not source_kind:
        # Legacy RD-10 views carry no source marker; they are fixed-template
        # controls by construction and must never become positive supervision.
        return "fixed_template_control"
    return _origin_for_source(source_kind)


def _preview_loss_policy() -> dict:
    return {
        "policy_version": "rd10-isolated-loss-1",
        "system_masked": True,
        "special_tokens_masked": True,
        "masked_segments": ["system", "visible", "tools", "output_schema", "audit",
                            "validator", "template_wrapper", "special_tokens"],
        "supervised_segments": [],
        "loss_applicable": False,
    }


def _role_row_digest(row: Mapping[str, Any]) -> str:
    """Digest of a role supervision row excluding its own row_digest field."""
    return digest({key: value for key, value in row.items() if key != "row_digest"})


def _finalize_row(row: dict) -> dict:
    provenance = row.setdefault("provenance", {})
    if not provenance.get("source_kind"):
        provenance["source_kind"] = "fixed_template_control"
    origin = _recorded_origin(row)
    row.update(export_scope=ISOLATED_PREVIEW, review_only=True,
               origin_class=origin,
               source_inheritance={"status": "unverified", "formal_training_allowed": False,
                                   "positive_supervision_allowed": False,
                                   "training_prohibited": True},
               supervision={"eligible": False}, loss_policy=_preview_loss_policy())
    outcome = row["outcome"]
    source_origin = _origin_for_source(provenance.get("source_kind"))
    if source_origin not in ("unknown", "autonomous_model"):
        reasons = set(outcome.get("quarantine_reasons") or ())
        reasons.add(source_origin)
        outcome["quarantine_reasons"] = sorted(reasons)
    verdict = row["validator"].get("verdict")
    label = _outcome_label(row, outcome, verdict)
    outcome.update(label=label, positive_candidate=label == "positive_candidate",
                   validator_verdict=verdict)
    return row


def _outcome_label(row: Mapping[str, Any], outcome: Mapping[str, Any], verdict: str) -> str:
    """Derive the closed label from this row's scope, evidence and settlement.

    Priority (NE:D-02): quarantine > local independent FAIL > complete role PASS
    > accepted settlement notice > unverified > diagnostic gap > unknown.  The
    task-level ``outcome.task_outcome`` is an audit snapshot only and never drives
    the label; root failure does not propagate into local role rows.
    """
    is_gap = row.get("row_kind") == "diagnostic_gap" or row.get("output_kind") == "gap"
    settlement = outcome.get("settlement_status")
    source_kind = row["provenance"].get("source_kind")
    if outcome.get("quarantine_reasons") or _origin_for_source(source_kind) not in (
            "unknown", "autonomous_model"):
        return "quarantine"
    if verdict == "FAIL":
        return "negative_local_failure"
    if verdict == "PASS" and not is_gap:
        return "positive_candidate"
    if settlement in ("STOPPED_BUDGET", "STOPPED_NO_PROGRESS", "STOPPED", "CANCELLED",
                      "ABANDONED", "INTERRUPTED"):
        return {"STOPPED_BUDGET": "stopped_budget",
                "STOPPED_NO_PROGRESS": "stopped_no_progress",
                "INTERRUPTED": "interrupted"}.get(settlement, "stopped")
    if is_gap:
        return "diagnostic_gap"
    return "unknown" if verdict == "UNKNOWN" else "unverified"


def build_rows(store_roots: Sequence[Path | str]) -> list[dict]:
    rows: list[dict] = []
    for store_root in store_roots:
        with _StoreReader(store_root) as reader:
            rows.extend(_l1_rows(reader))
            rows.extend(_l2_rows(reader))
            rows.extend(_l3_rows(reader))
            rows.extend(_l0_rows(reader))
    order = {layer: index for index, layer in enumerate(LAYERS)}
    rows.sort(key=lambda row: (
        row["run_id"], order[row["layer"]], row["root_task_id"], row["node_id"],
        row["round"] if row["round"] is not None else -1,
        row["attempt"] if row["attempt"] is not None else -1,
        row["export_id"],
    ))
    return rows


def group_plan(rows: Sequence[Mapping[str, Any]]) -> dict:
    groups: dict[str, dict] = {}
    root_to_group: dict[str, str] = {}
    for row in rows:
        gid = row["group_id"]
        root = row["root_task_id"]
        basis = row.get("group_basis")
        lineage_grouped = (isinstance(basis, Mapping) and basis.get("basis_complete") is True
                           and row.get("group_id") == group_id_from_basis(basis))
        if root in root_to_group and root_to_group[root] != gid:
            raise ValueError("same root task has conflicting group ids")
        root_to_group[root] = gid
        entry = groups.setdefault(gid, {
            "group_id": gid,
            "root_task_id": root,
            "root_task_ids": set(),
            "split": row["group_split"],
            "run_ids": set(),
            "row_ids": [],
            "layers": {},
            "labels": {},
            "task_outcomes": set(),
            "lineage_grouped": lineage_grouped,
        })
        if entry["split"] != row["group_split"]:
            raise ValueError("same group has conflicting root or split")
        if root != entry["root_task_id"]:
            if not (lineage_grouped and entry.get("lineage_grouped") is True):
                raise ValueError("same group has conflicting root or split")
        entry["root_task_ids"].add(root)
        entry["run_ids"].add(row["run_id"])
        entry["row_ids"].append(row["export_id"])
        layer = row["layer"]
        entry["layers"][layer] = entry["layers"].get(layer, 0) + 1
        label = row["outcome"]["label"]
        entry["labels"][label] = entry["labels"].get(label, 0) + 1
        entry["task_outcomes"].add(row["outcome"]["task_outcome"])
    result = {}
    for gid in sorted(groups):
        entry = groups[gid]
        entry["run_ids"] = sorted(entry["run_ids"])
        entry["row_ids"] = sorted(entry["row_ids"])
        entry["task_outcomes"] = sorted(entry["task_outcomes"])
        entry["root_task_ids"] = sorted(entry["root_task_ids"])
        entry["root_task_id"] = entry["root_task_ids"][0]
        result[gid] = entry
    return result


def _count(reader: _StoreReader, table: str, run_id: str) -> int:
    allowed = {
        "l1_decomp_events", "l1_decomp_feedback", "l2_reason_submissions",
        "l3_comp_work", "l3_comp_flows", "l0_rec_requests", "l0_rec_responses",
        "l0_rec_steps",
    }
    if table not in allowed:
        raise ValueError(f"unsupported table: {table}")
    row = reader.connection.execute(
        f"SELECT COUNT(*) FROM {table} WHERE run_id=?", (run_id,)).fetchone()
    return int(row[0]) if row else 0


def store_denominators(store_roots: Sequence[Path | str]) -> dict:
    result: dict[str, dict] = {}
    for store_root in store_roots:
        with _StoreReader(store_root) as reader:
            rid = reader.run_id
            school = {layer: 0 for layer in LAYERS}
            for row in reader.rows(
                    "SELECT role, COUNT(*) AS n FROM rd09_school_calls "
                    "WHERE run_id=? GROUP BY role", (rid,)):
                school[row["role"]] = int(row["n"])
            round_items = {layer: 0 for layer in LAYERS}
            for row in reader.rows(
                    "SELECT role, COUNT(*) AS n FROM node_round_items "
                    "WHERE run_id=? GROUP BY role", (rid,)):
                round_items[row["role"]] = int(row["n"])
            l2_receipts = [
                parse(row["receipt"]) for row in reader.rows(
                    "SELECT receipt FROM l2_reason_submissions WHERE run_id=?", (rid,))
            ]
            multi_round = sum(
                1 for receipt in l2_receipts
                if int((receipt.get("round") or {}).get("round") or 0) > 1
            )
            l1_revision = sum(
                1 for row in reader.rows(
                    "SELECT payload FROM l1_decomp_events WHERE run_id=?", (rid,))
                if parse(row["payload"]).get("feedback_ref")
            )
            feedback_rows = sum(1 for receipt in l2_receipts
                                if (receipt.get("round") or {}).get("feedback_ref"))
            result[rid] = {
                "store_root": reader.label,
                "l0_step_ids": sorted(
                    int(row["step_id"]) for row in reader.rows(
                        "SELECT step_id FROM l0_rec_steps WHERE run_id=?", (rid,))
                ),
                "l1_feedback_refs": sorted(
                    str(row["ref"]) for row in reader.rows(
                        "SELECT ref FROM l1_decomp_feedback WHERE run_id=?", (rid,))
                ),
                "l3_flowback_ids": sorted(
                    str(row["flowback_id"]) for row in reader.rows(
                        "SELECT flowback_id FROM l3_comp_flows WHERE run_id=?", (rid,))
                ),
                "scalar": {
                    "rd09_school_calls": sum(school.values()),
                    "l1_decomp_events": _count(reader, "l1_decomp_events", rid),
                    "l1_decomp_feedback": _count(reader, "l1_decomp_feedback", rid),
                    "l2_reason_submissions": _count(reader, "l2_reason_submissions", rid),
                    "l3_comp_work": _count(reader, "l3_comp_work", rid),
                    "l3_comp_flows": _count(reader, "l3_comp_flows", rid),
                    "l0_rec_requests": _count(reader, "l0_rec_requests", rid),
                    "l0_rec_responses": _count(reader, "l0_rec_responses", rid),
                    "l0_rec_steps": _count(reader, "l0_rec_steps", rid),
                },
                "school_calls_by_role": school,
                "round_items_by_role": round_items,
                "l2_multi_round_rows": multi_round,
                "l2_feedback_rows": feedback_rows,
                "l1_revision_rows": l1_revision,
            }
    return result


def reconcile_with_store(store_roots: Sequence[Path | str],
                         rows: Sequence[Mapping[str, Any]]) -> dict:
    denominators = store_denominators(store_roots)
    exported: dict[str, dict[str, int]] = {}
    for row in rows:
        entry = exported.setdefault(row["run_id"], {layer: 0 for layer in LAYERS})
        if row["layer"] in entry:
            entry[row["layer"]] += 1
    checks = []
    ok = True
    for rid, denom in denominators.items():
        exported_l0_steps = set()
        exported_feedback = set()
        exported_flows = set()
        for row in rows:
            if row["run_id"] != rid:
                continue
            if row["layer"] == "L0":
                refs = list(row.get("validator_refs") or [])
                for ref in (row.get("l0") or {}).get("step_refs") or []:
                    refs.append(ref)
                for ref in refs:
                    match = _STEP_REF.fullmatch(str(ref))
                    if match:
                        exported_l0_steps.add(int(match.group(1)))
            for ref in (row.get("feedback_ref"), (row.get("feedback_evidence") or {}).get("ref")):
                if isinstance(ref, str):
                    exported_feedback.add(ref)
            if row["layer"] == "L3":
                flowback = (row.get("provenance") or {}).get("flowback_id")
                if isinstance(flowback, str):
                    exported_flows.add(flowback)
        exp = exported.get(rid, {layer: 0 for layer in LAYERS})
        pairs = [
            ("L1", exp.get("L1", 0), denom["scalar"]["l1_decomp_events"], "l1_decomp_events"),
            ("L1", exp.get("L1", 0), denom["round_items_by_role"].get("L1", 0), "node_round_items.L1"),
            ("L1", exp.get("L1", 0), denom["school_calls_by_role"].get("L1", 0), "rd09_school_calls.L1"),
            ("L2", exp.get("L2", 0), denom["scalar"]["l2_reason_submissions"], "l2_reason_submissions"),
            ("L2", exp.get("L2", 0), denom["round_items_by_role"].get("L2", 0), "node_round_items.L2"),
            ("L2", exp.get("L2", 0), denom["school_calls_by_role"].get("L2", 0), "rd09_school_calls.L2"),
            ("L3", exp.get("L3", 0), denom["scalar"]["l3_comp_work"], "l3_comp_work"),
            ("L3", exp.get("L3", 0), denom["round_items_by_role"].get("L3", 0), "node_round_items.L3"),
            ("L3", exp.get("L3", 0), denom["school_calls_by_role"].get("L3", 0), "rd09_school_calls.L3"),
            ("L0", exp.get("L0", 0), denom["scalar"]["l0_rec_requests"], "l0_rec_requests"),
            ("L0", exp.get("L0", 0), denom["scalar"]["l0_rec_responses"], "l0_rec_responses"),
        ]
        exported_multi = sum(
            1 for row in rows
            if row["run_id"] == rid and row["layer"] == "L2" and int(row.get("round") or 0) > 1
        )
        exported_l1_rev = sum(
            1 for row in rows
            if row["run_id"] == rid and row["layer"] == "L1" and row.get("feedback_ref")
        )
        pairs.append(("L2", exported_multi, denom["l2_multi_round_rows"],
                      "l2_reason_submissions.round>1"))
        pairs.append(("L1", exported_l1_rev, denom["l1_revision_rows"],
                      "l1_decomp_events.feedback_ref"))
        stored_steps = set(denom.get("l0_step_ids") or [])
        stored_feedback = set(denom.get("l1_feedback_refs") or [])
        stored_flows = set(denom.get("l3_flowback_ids") or [])
        pairs.append(("L0", len(exported_l0_steps & stored_steps), len(stored_steps),
                      "l0_rec_steps"))
        pairs.append(("L1", len(exported_feedback & stored_feedback), len(stored_feedback),
                      "l1_decomp_feedback"))
        pairs.append(("L3", len(exported_flows & stored_flows), len(stored_flows),
                      "l3_comp_flows"))
        for layer, exported_count, denominator, source in pairs:
            matched = exported_count == denominator
            if not matched:
                ok = False
            checks.append({
                "run_id": rid, "layer": layer, "exported": exported_count,
                "denominator": denominator, "source": source, "matched": matched,
            })
    total_school_rows = sum(1 for row in rows if row["layer"] in ("L1", "L2", "L3"))
    total_school_calls = sum(d["scalar"]["rd09_school_calls"] for d in denominators.values())
    if total_school_rows != total_school_calls:
        ok = False
    extra_run_ids = sorted(set(exported) - set(denominators))
    if extra_run_ids:
        ok = False
    unaccounted_store_actions = sum(
        max(0, check["exported"] - check["denominator"]) for check in checks
    )
    missing_expected_records = sum(
        max(0, check["denominator"] - check["exported"]) for check in checks
    )
    orphan_l0_steps = []
    orphan_l1_feedback = []
    orphan_l3_flows = []
    for rid, denom in sorted(denominators.items()):
        run_rows = [row for row in rows if row["run_id"] == rid]
        step_refs = set()
        feedback_refs = set()
        flow_refs = set()
        for row in run_rows:
            if row["layer"] == "L0":
                refs = list(row.get("validator_refs") or [])
                for ref in (row.get("l0") or {}).get("step_refs") or []:
                    refs.append(ref)
                for ref in refs:
                    match = _STEP_REF.fullmatch(str(ref))
                    if match:
                        step_refs.add(int(match.group(1)))
            for ref in (row.get("feedback_ref"), (row.get("feedback_evidence") or {}).get("ref")):
                if isinstance(ref, str):
                    feedback_refs.add(ref)
            if row["layer"] == "L3":
                flowback = (row.get("provenance") or {}).get("flowback_id")
                if isinstance(flowback, str):
                    flow_refs.add(flowback)
        orphan_l0_steps.extend(
            f"{rid}:l0_rec_steps:{step_id}"
            for step_id in sorted(set(denom.get("l0_step_ids") or []) - step_refs)
        )
        orphan_l1_feedback.extend(
            f"{rid}:{ref}"
            for ref in sorted(set(denom.get("l1_feedback_refs") or []) - feedback_refs)
        )
        orphan_l3_flows.extend(
            f"{rid}:{ref}"
            for ref in sorted(set(denom.get("l3_flowback_ids") or []) - flow_refs)
        )
    ids = Counter(str(row.get("export_id")) for row in rows)
    duplicate_action_identities = sorted(eid for eid, count in ids.items() if count > 1)
    def _identity_mismatch(row: Mapping[str, Any]) -> bool:
        if row.get("layer") != row.get("role"):
            return True
        basis = row.get("group_basis")
        if isinstance(basis, Mapping):
            if row.get("group_id") != group_id_from_basis(basis):
                return True
            declared = basis.get("split")
            if declared is not None:
                return row.get("group_split") != declared
        elif row.get("group_id") != group_id_for(str(row.get("root_task_id"))):
            return True
        return row.get("group_split") != split_for_group(str(row.get("group_id")))

    identity_mismatches = sorted(
        str(row.get("export_id")) for row in rows if _identity_mismatch(row)
    )
    unbacked_export_records = sorted(
        str(row.get("export_id")) for row in rows if row.get("run_id") in extra_run_ids
    )
    orphans = {
        "unbacked_export_records": unbacked_export_records,
        "unaccounted_store_actions": unaccounted_store_actions,
        "orphan_l0_steps": orphan_l0_steps,
        "orphan_l1_feedback": orphan_l1_feedback,
        "orphan_l3_flows": orphan_l3_flows,
        "missing_expected_records": missing_expected_records,
        "duplicate_action_identities": duplicate_action_identities,
        "version_or_identity_mismatches": identity_mismatches,
    }
    total_orphans = sum(
        len(value) if isinstance(value, list) else int(value) for value in orphans.values()
    )
    if total_orphans:
        ok = False
    return {
        "ok": ok,
        "exported_rows": len(rows),
        "school_call_backed_rows": total_school_rows,
        "school_call_denominator": total_school_calls,
        "run_ids": sorted(denominators),
        "denominators_by_run": denominators,
        "checks": checks,
        "extra_run_ids_in_export": extra_run_ids,
        "unexplained_orphans": {"total": total_orphans, **orphans},
    }


def _normalized_for_scan(text: str) -> str:
    """NFKC + casefold + whitespace/newline folding used for defence scanning."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(folded.split())


def _iter_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            if isinstance(key, str):
                yield key
            yield from _iter_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_strings(item)


def _token_matches(strings: Sequence[str], normalized: Sequence[str], token: str) -> bool:
    normalized_token = _normalized_for_scan(token)
    if any(token in text for text in strings):
        return True
    return bool(normalized_token) and any(
        normalized_token in text for text in normalized
    )


def leak_scan(rows: Sequence[Mapping[str, Any]],
              forbidden_tokens_by_task: Mapping[str, Iterable[str]],
              *, skip_output_layers: Sequence[str] = ("L3",)) -> dict:
    if not isinstance(forbidden_tokens_by_task, Mapping):
        raise ValueError("forbidden_tokens_by_task must be a mapping")
    normalized = {
        str(task): [str(token) for token in (tokens or []) if isinstance(token, str) and token]
        for task, tokens in forbidden_tokens_by_task.items()
    }
    skipped = set(skip_output_layers)
    matches = []
    checked_rows = 0
    checked_tokens = 0
    for row in rows:
        task = row.get("root_task_id")
        tokens = list(normalized.get(task, [])) + list(normalized.get("*", []))
        checked_rows += 1
        checked_tokens += len(tokens)
        scrubbed = dict(row)
        if row.get("layer") in skipped:
            scrubbed.pop("output", None)
        strings = list(_iter_strings(scrubbed))
        folded = [_normalized_for_scan(text) for text in strings]
        for token in tokens:
            if _token_matches(strings, folded, token):
                matches.append({
                    "export_id": row.get("export_id"),
                    "root_task_id": task,
                    "layer": row.get("layer"),
                    "token_digest": digest(token),
                })
    return {
        "status": "PASS" if not matches else "FAIL",
        "checked_rows": checked_rows,
        "checked_tokens": checked_tokens,
        "skip_output_layers": sorted(skipped),
        "matches": matches,
    }


def _manifest_leak_matches(manifest: Mapping[str, Any],
                           forbidden_tokens_by_task: Mapping[str, Iterable[str]]) -> list:
    """Scan the pending manifest with the union of every task and wildcard token."""
    tokens = {
        str(token)
        for items in forbidden_tokens_by_task.values()
        for token in (items or [])
        if isinstance(token, str) and token
    }
    if not tokens:
        return []
    strings = list(_iter_strings(manifest))
    folded = [_normalized_for_scan(text) for text in strings]
    return [
        {"scope": "manifest", "token_digest": digest(token)}
        for token in sorted(tokens)
        if _token_matches(strings, folded, token)
    ]


def verify_evidence(rows: Sequence[Mapping[str, Any]],
                    store_roots: Sequence[Path | str]) -> dict:
    readers_by_run: dict[str, _StoreReader] = {}
    try:
        for store_root in store_roots:
            reader = _StoreReader(store_root)
            readers_by_run[reader.run_id] = reader
        errors: list[str] = []
        synthetic_l1_refs = 0
        checked = 0
        for row in rows:
            checked += 1
            eid = row.get("export_id")
            reader = readers_by_run.get(row.get("run_id"))
            if reader is None:
                errors.append(f"{eid}:missing_store_reader")
                continue
            for field in ("request_ref", "response_ref"):
                ref = row.get(field)
                if ref:
                    try:
                        _read_artifact(reader.root, ref)
                    except (OSError, ValueError):
                        errors.append(f"{eid}:unresolvable_{field}")
            if row.get("layer") == "L2":
                for refs_key, kind in (
                    ("input_refs", "projection"), ("output_refs", "output"),
                    ("validator_refs", "validator"),
                ):
                    refs = row.get(refs_key) or []
                    if not refs or reader.l2_artifact(refs[0], kind) is None:
                        errors.append(f"{eid}:unresolvable_{kind}")
            elif row.get("layer") == "L3":
                provenance = row.get("provenance") or {}
                for ref in provenance.get("patch_refs") or []:
                    try:
                        _read_artifact(reader.root, ref)
                    except (OSError, ValueError):
                        errors.append(f"{eid}:unresolvable_patch_ref")
                for ref in (provenance.get("local_check_refs") or {}).values():
                    try:
                        _read_artifact(reader.root, ref)
                    except (OSError, ValueError):
                        errors.append(f"{eid}:unresolvable_local_check")
            elif row.get("layer") == "L1":
                event = reader.connection.execute(
                    "SELECT 1 FROM l1_decomp_events WHERE run_id=? AND invocation_id=?",
                    (reader.run_id, row.get("invocation_id"))).fetchone()
                if event is None:
                    errors.append(f"{eid}:missing_l1_event")
                for ref in row.get("validator_refs") or []:
                    if isinstance(ref, str) and ref.startswith("l1-decomp:"):
                        synthetic_l1_refs += 1
            elif row.get("layer") == "L0":
                for ref in row.get("output_refs") or []:
                    found = reader.connection.execute(
                        "SELECT 1 FROM l0_rec_responses WHERE run_id=? AND response_id=?",
                        (reader.run_id, ref)).fetchone()
                    if found is None:
                        errors.append(f"{eid}:missing_l0_response")
                step_refs = list((row.get("l0") or {}).get("step_refs") or [])
                step_refs.extend(row.get("validator_refs") or [])
                for ref in step_refs:
                    match = _STEP_REF.fullmatch(str(ref))
                    if not match:
                        errors.append(f"{eid}:invalid_l0_step_ref")
                        continue
                    found = reader.connection.execute(
                        "SELECT 1 FROM l0_rec_steps WHERE run_id=? AND step_id=?",
                        (reader.run_id, int(match.group(1)))).fetchone()
                    if found is None:
                        errors.append(f"{eid}:missing_l0_step")
        return {
            "ok": not errors,
            "checked_rows": checked,
            "errors": sorted(set(errors)),
            "synthetic_l1_validator_refs": synthetic_l1_refs,
        }
    finally:
        for reader in readers_by_run.values():
            reader.close()


_REQUIRED_ROW_FIELDS = (
    "schema_version", "export_id", "run_id", "source_store", "root_task_id",
    "group_id", "group_split", "layer", "role", "row_kind", "node_id",
    "work_item_id", "round", "attempt", "invocation_id", "call_id",
    "feedback_ref", "input_refs", "output_refs", "validator_refs",
    "request_ref", "response_ref", "input", "output", "validator",
    "provenance", "outcome", "training_eligible", "production_enabled",
    "formal_export", "export_scope", "review_only", "origin_class",
    "source_inheritance", "supervision", "loss_policy",
)


def _supervision_errors(row: Mapping[str, Any]) -> list[str]:
    errors = []
    origin = row.get("origin_class")
    if origin not in _ORIGINS:
        errors.append("invalid_origin_class")
    source_origin = _recorded_origin(row)
    if source_origin != "unknown" and origin != source_origin:
        errors.append("source_origin_mismatch")
    source = row.get("source_inheritance")
    if (not isinstance(source, dict) or source.get("status") not in ("verified", "unverified")
            or source.get("formal_training_allowed") is not False
            or not isinstance(source.get("positive_supervision_allowed"), bool)
            or not isinstance(source.get("training_prohibited"), bool)
            or (source["status"] == "unverified" and source["positive_supervision_allowed"])):
        errors.append("invalid_source_inheritance")
        source = {}
    supervision = row.get("supervision")
    if supervision != {"eligible": False} and supervision != {
            "eligible": True, "target": "output.raw"}:
        errors.append("invalid_supervision")
    elif not isinstance(supervision["eligible"], bool):
        errors.append("invalid_supervision")
    elif supervision["eligible"]:
        outcome, output, validator = row["outcome"], row.get("output"), row.get("validator")
        layer = row.get("layer")
        kinds = _ROW_KINDS[layer] if layer in LAYERS else ()
        if (origin != "autonomous_model" or source_origin not in ("unknown", "autonomous_model")
                or source.get("status") != "verified"
                or source.get("positive_supervision_allowed") is not True
                or source.get("training_prohibited") is not False):
            errors.append("ineligible_supervision_origin")
        if (outcome.get("label") != "positive_candidate"
                or outcome.get("positive_candidate") is not True or outcome.get("quarantine_reasons")
                or row.get("row_kind") not in kinds):
            errors.append("ineligible_role_target")
        if (not isinstance(output, dict) or not output.get("raw")
                or not set(output) <= {"raw", "adapted"}
                or not all(isinstance(row.get(key), str) and _HEX_REF.fullmatch(row[key])
                           for key in ("request_ref", "response_ref"))
                or not row.get("validator_refs") or not isinstance(validator, dict)
                or validator.get("verdict") != "PASS"
                or not kinds or validator.get("kind") != _SUPERVISION_CHECKS[layer]):
            errors.append("missing_supervision_evidence")
    policy = row.get("loss_policy")
    if (policy != _preview_loss_policy() or policy["loss_applicable"] is not False
            or policy["system_masked"] is not True or policy["special_tokens_masked"] is not True):
        errors.append("invalid_loss_policy")
    return errors


def validate_node_row(row: Mapping[str, Any]) -> list[str]:
    if not isinstance(row, Mapping):
        return ["row_not_object"]
    if row.get("schema") == DIAGNOSTIC_RECEIPT_SCHEMA:
        return ["diagnostic_receipt_not_training_row"]
    if row.get("schema") == GUARDED_ROW_SCHEMA:
        return ["guarded_audit_not_training_row"]
    errors: list[str] = []
    missing = [key for key in _REQUIRED_ROW_FIELDS if key not in row]
    if missing:
        errors.append("missing_fields:" + ",".join(sorted(missing)))
    if row.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version")
    layer = row.get("layer")
    if layer not in LAYERS:
        errors.append("invalid_layer")
    elif (row.get("row_kind") not in (*_ROW_KINDS[layer], "diagnostic_gap")
            or (row.get("row_kind") == "diagnostic_gap" and layer == "L3")):
        errors.append("invalid_role_row_kind")
    if row.get("role") != layer:
        errors.append("role_layer_mismatch")
    if (row.get("training_eligible") is not False
            or row.get("production_enabled") is not False
            or row.get("formal_export") is not False):
        errors.append("boundary_violation")
    if row.get("export_scope") != ISOLATED_PREVIEW or row.get("review_only") is not True:
        errors.append("invalid_review_scope")
    for key in ("export_id", "run_id", "source_store", "root_task_id",
                "group_id", "node_id", "work_item_id", "invocation_id"):
        if not isinstance(row.get(key), str) or not row.get(key):
            errors.append(f"invalid_{key}")
    group_basis = row.get("group_basis")
    if isinstance(group_basis, dict):
        errors.extend(validate_group_basis(group_basis))
        if group_basis.get("basis_complete") is False and isinstance(row.get("outcome"), dict) and (
                row["outcome"].get("positive_candidate") is True
                or row["outcome"].get("label") == "positive_candidate"):
            errors.append("incomplete_group_basis_positive")
        if row.get("group_id") != group_id_from_basis(group_basis):
            errors.append("group_id_mismatch")
        declared_split = group_basis.get("split")
        if declared_split is not None:
            if row.get("group_split") != declared_split:
                errors.append("group_split_mismatch")
        elif isinstance(row.get("group_id"), str):
            if row.get("group_split") != split_for_group(row["group_id"]):
                errors.append("group_split_mismatch")
    elif row.get("schema") == GUARDED_ROLE_VIEW_SCHEMA:
        errors.append("missing_group_basis")
    elif isinstance(row.get("root_task_id"), str):
        if row.get("group_id") != group_id_for(row["root_task_id"]):
            errors.append("group_id_mismatch")
        if isinstance(row.get("group_id"), str):
            if row.get("group_split") != split_for_group(row["group_id"]):
                errors.append("group_split_mismatch")
    elif isinstance(row.get("group_id"), str):
        if row.get("group_split") != split_for_group(row["group_id"]):
            errors.append("group_split_mismatch")
    if not isinstance(row.get("input"), dict) or not row.get("input"):
        errors.append("missing_input")
    if not isinstance(row.get("output"), dict) or not row.get("output"):
        errors.append("missing_output")
    validator = row.get("validator")
    if not isinstance(validator, dict) or validator.get("verdict") not in (
            "PASS", "FAIL", "UNKNOWN"):
        errors.append("invalid_validator")
    for key in ("input_refs", "output_refs", "validator_refs"):
        value = row.get(key)
        if not isinstance(value, list) or not all(
                isinstance(item, str) and item for item in value):
            errors.append(f"invalid_{key}")
    if layer in ("L1", "L2", "L3"):
        if isinstance(row.get("validator_refs"), list) and not row["validator_refs"]:
            errors.append("missing_validator_refs")
    if layer == "L0":
        if row.get("round") is not None or row.get("attempt") is not None:
            errors.append("invalid_l0_round_attempt")
        null_reasons = row.get("null_reasons")
        if (not isinstance(null_reasons, dict)
                or null_reasons.get("round") != _L0_NULL_REASONS["round"]
                or null_reasons.get("attempt") != _L0_NULL_REASONS["attempt"]):
            errors.append("invalid_l0_null_reasons")
    elif "null_reasons" in row:
        errors.append("unexpected_null_reasons")
    if layer == "L1":
        if not isinstance(row.get("round"), int) or row["round"] < 1:
            errors.append("invalid_l1_round")
        if not isinstance(row.get("attempt"), int) or row["attempt"] < 1:
            errors.append("invalid_l1_attempt")
    if layer == "L2":
        round_no = row.get("round")
        if not isinstance(round_no, int) or round_no < 1:
            errors.append("invalid_l2_round")
        elif round_no > 1 and not row.get("feedback_ref"):
            errors.append("multi_round_missing_feedback_ref")
        elif round_no == 1 and row.get("feedback_ref"):
            errors.append("first_round_feedback_forbidden")
        if not isinstance(row.get("attempt"), int) or row["attempt"] < 1:
            errors.append("invalid_l2_attempt")
    if layer == "L3":
        if (not isinstance(row.get("round"), int) or not isinstance(row.get("attempt"), int)
                or row["round"] < 1 or row["attempt"] < 1):
            errors.append("invalid_l3_round_attempt")
    outcome = row.get("outcome")
    if not isinstance(outcome, dict):
        errors.append("invalid_outcome")
    else:
        if outcome.get("label") not in ROW_LABELS:
            errors.append("invalid_label")
        if outcome.get("task_outcome") not in ("PASS", "FAIL", "UNKNOWN"):
            errors.append("invalid_task_outcome")
        if not isinstance(outcome.get("positive_candidate"), bool):
            errors.append("invalid_positive_candidate")
        reasons = outcome.get("quarantine_reasons")
        if not isinstance(reasons, list) or not all(isinstance(item, str) for item in reasons):
            errors.append("invalid_quarantine_reasons")
        if outcome.get("positive_candidate") is True:
            if outcome.get("label") != "positive_candidate":
                errors.append("positive_label_mismatch")
            if isinstance(validator, dict) and validator.get("verdict") != "PASS":
                errors.append("positive_validator_not_pass")
            if reasons:
                errors.append("positive_with_quarantine")
        if outcome.get("label") == "positive_candidate" and outcome.get("positive_candidate") is not True:
            errors.append("positive_label_mismatch")
        if outcome.get("label") in ("negative_task_failure", "negative_local_failure"):
            if isinstance(validator, dict) and validator.get("verdict") != "FAIL":
                errors.append("negative_label_without_fail")
            if outcome.get("positive_candidate") is not False:
                errors.append("positive_flag_mismatch")
            if row.get("row_kind") == "diagnostic_gap" or not row.get("validator_refs"):
                errors.append("negative_without_role_evidence")
        if outcome.get("label") == "quarantine" and not reasons:
            errors.append("quarantine_without_reason")
        if isinstance(validator, dict) and isinstance(row.get("provenance"), dict):
            if (outcome.get("label") != _outcome_label(row, outcome, validator.get("verdict"))
                    or outcome.get("validator_verdict") != validator.get("verdict")):
                errors.append("outcome_evidence_mismatch")
            errors.extend(_supervision_errors(row))
    if not isinstance(row.get("provenance"), dict):
        errors.append("invalid_provenance")
    if row.get("schema") == GUARDED_ROLE_VIEW_SCHEMA:
        if not isinstance(row.get("row_digest"), str) or row.get("row_digest") != _role_row_digest(row):
            errors.append("row_digest_mismatch")
        lineage_refs = row.get("lineage_refs")
        if not isinstance(lineage_refs, list) or not all(
                isinstance(item, str) and item for item in lineage_refs):
            errors.append("invalid_lineage_refs")
        if not isinstance(group_basis, dict):
            errors.append("missing_group_basis")
    try:
        expected_id = export_id_for(
            run_id=row["run_id"], layer=layer, root_task_id=row["root_task_id"],
            node_id=row["node_id"], invocation_key=row["invocation_id"],
            round_no=row.get("round"), attempt_no=row.get("attempt"),
        )
        if row.get("export_id") != expected_id:
            errors.append("export_id_mismatch")
    except (KeyError, TypeError):
        errors.append("export_id_uncheckable")
    return sorted(set(errors))


@dataclass(frozen=True)
class LineageIndex:
    """Verified lineage components and their known usage history.

    Component IDs join sources and task families across languages and runs.
    Missing or empty history is unknown and is rejected. Optional registry
    fields bind rows back to the guarded production registry readback.
    """

    component_by_task: Mapping[str, str]
    splits_by_component: Mapping[str, frozenset[str]]
    group_id_by_task: Mapping[str, str] | None = None
    group_basis_by_task: Mapping[str, Mapping[str, Any]] | None = None
    registry_digest: str | None = None

    def row_errors(self, rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
        batch: dict[str, set[str]] = {}
        components: dict[str, str | None] = {}
        for row in rows:
            component = self.component_by_task.get(row.get("root_task_id"))
            components[str(row.get("export_id"))] = component
            if component:
                batch.setdefault(component, set()).add(row.get("group_split"))
        errors = {}
        for row in rows:
            export_id = str(row.get("export_id"))
            component = components.get(export_id)
            history = self.splits_by_component.get(component) if component else None
            if (not component or history is None or not history
                    or not history <= set(LINEAGE_SPLITS)):
                errors[export_id] = "lineage_history_unverified"
            elif len(batch.get(component, set()) | history) > 1:
                errors[export_id] = "lineage_split_conflict"
            elif self.group_id_by_task is not None:
                root = row.get("root_task_id")
                if root in self.group_id_by_task and row.get("group_id") != self.group_id_by_task[root]:
                    errors[export_id] = "lineage_group_mismatch"
                basis = row.get("group_basis")
                if isinstance(basis, Mapping) and group_id_from_basis(basis) != row.get("group_id"):
                    errors[export_id] = "lineage_group_mismatch"
                expected_basis = (self.group_basis_by_task or {}).get(root)
                if isinstance(basis, Mapping) and isinstance(expected_basis, Mapping):
                    if (group_id_from_basis(basis) != group_id_from_basis(expected_basis)):
                        errors[export_id] = "lineage_group_mismatch"
        return errors


def _feedback_errors(row, by_l2_round, by_l2_node, by_node=None) -> list[str]:
    key = (row["run_id"], row["root_task_id"], row["node_id"])
    by_node = by_node or {}
    row_round = row.get("round")
    if row["layer"] == "L2" and isinstance(row_round, int) and row_round > 1:
        prior = [
            item for item in by_node.get(key, [])
            if isinstance(item.get("round"), int) and item["round"] < row_round
        ]
        if not prior:
            return ["invalid_feedback_link"]
        latest_round = max(item["round"] for item in prior)
        latest = [item for item in prior if item["round"] == latest_round]
        if len(latest) != 1 or row.get("feedback_ref") not in (latest[0].get("validator_refs") or []):
            return ["invalid_feedback_link"]
    if row["layer"] == "L3" and row.get("feedback_ref"):
        prior = [
            item for item in by_l2_node.get(key, [])
            if isinstance(item.get("round"), int) and isinstance(row_round, int)
            and item["round"] < row_round
        ]
        if not prior:
            return ["invalid_l3_feedback_ref"]
        latest_round = max(item["round"] for item in prior)
        latest = [item for item in prior if item["round"] == latest_round]
        if len(latest) != 1 or row.get("feedback_ref") not in (latest[0].get("validator_refs") or []):
            return ["invalid_l3_feedback_ref"]
    return []


def consume_rows(rows: Sequence[Mapping[str, Any]], *, scope: str = ISOLATED_PREVIEW,
                 reviewed_digests: Iterable[str] = (),
                 lineage: LineageIndex | None = None) -> dict:
    """Read rows without mutating them. Review grants come from the trusted caller.

    Each grant pins one exact row already cleared by a reviewer for source,
    evidence and disclosure. Exported manifests and rows never issue grants.
    """
    if scope not in (ISOLATED_PREVIEW, FORMAL_TRAINING):
        raise ValueError("unknown consumer scope")
    grants = frozenset(reviewed_digests)
    checked = [(row if isinstance(row, Mapping) else {}, digest(row), validate_node_row(row))
               for row in rows]
    ids = [row.get("export_id") for row, _, _ in checked if isinstance(row.get("export_id"), str)]
    duplicates = len(set(ids)) != len(ids)
    valid = [row for row, _, errors in checked if not errors]
    if isinstance(lineage, LineageRegistry):
        lineage = lineage.trusted_index()
    lineage_errors = lineage.row_errors(valid) if lineage is not None else {
        row["export_id"]: "lineage_history_unverified" for row in valid
    }
    by_l2_round = {}
    by_l2_node = {}
    by_node = {}
    for row in valid:
        key = (row["run_id"], row["root_task_id"], row["node_id"])
        by_node.setdefault(key, []).append(row)
        if row["layer"] == "L2":
            by_l2_round.setdefault((key, row["round"]), []).append(row)
            by_l2_node.setdefault(key, []).append(row)
    review_rows, candidates, excluded, receipts = [], [], [], []
    for row, row_digest, errors in checked:
        reasons = list(errors)
        export_id = row.get("export_id")
        outcome = row.get("outcome")
        label = outcome.get("label") if isinstance(outcome, dict) else None
        disposition = "rejected"
        if duplicates:
            reasons.append("duplicate_export_id")
        if not errors:
            if export_id in lineage_errors:
                reasons.append(lineage_errors[export_id])
            if scope == FORMAL_TRAINING:
                reasons.extend(_formal_denials(row))
            elif row_digest not in grants:
                reasons.append("preview_review_not_authorized")
            reasons.extend(_feedback_errors(row, by_l2_round, by_l2_node, by_node))
            if not reasons:
                retained = deepcopy(row)
                review_rows.append(retained)
                if row["supervision"]["eligible"]:
                    candidates.append(retained)
                    disposition = "preview_positive_candidate"
                else:
                    disposition = "review_only"
            if disposition != "preview_positive_candidate":
                if label == "quarantine":
                    reasons.append("quarantined")
                elif label != "positive_candidate":
                    reasons.append("label:" + str(label))
                elif not row["supervision"]["eligible"]:
                    reasons.append("supervision_ineligible")
        receipt = {
            "export_id": export_id, "layer": row.get("layer"), "label": label,
            "row_digest": row_digest, "disposition": disposition,
            "group_id": row.get("group_id"), "group_split": row.get("group_split"),
            "reasons": sorted(set(reasons)),
        }
        receipts.append(receipt)
        if disposition != "preview_positive_candidate":
            excluded.append(receipt)
    return {
        "scope": scope,
        "review_rows": review_rows,
        "positive_rows": candidates,
        "positive_count": len(candidates),
        "positive_by_layer": {layer: sum(row["layer"] == layer for row in candidates)
                              for layer in LAYERS},
        "training_positive_count": 0,
        "training_negative_count": 0,
        "excluded": excluded,
        "excluded_count": len(excluded),
        "excluded_reason_counts": dict(Counter(
            reason for item in excluded for reason in item["reasons"])),
        "row_receipts": receipts,
    }


def _formal_denials(row: Mapping[str, Any]) -> list[str]:
    reasons = ["FORMAL_TRAINING_NOT_ADMITTED"]
    if row.get("review_only") is True:
        reasons.append("review_only_forbidden")
    if row["training_eligible"] is not True:
        reasons.append("training_ineligible")
    if row["source_inheritance"]["training_prohibited"]:
        reasons.append("source_training_prohibited")
    return reasons


def export_recursive_retriever(
    store_root: Path | str, destination: Path | str, *, run_id: str, task_id: str,
    forbidden_tokens: Mapping[str, Iterable[str]] | None = None,
) -> dict:
    """Write a quarantined Retriever view from one reconciled guarded snapshot."""
    from .recursive_primitives import research_rows
    from .recursive_production import DIAGNOSTIC, diagnostic_receipt

    root = Path(store_root).resolve()

    def read(ref):
        return _read_artifact(root, ref)

    with closing(_connect_readonly(root)) as db:
        db.execute("BEGIN")
        task = db.execute("SELECT * FROM recursive_tasks WHERE run_id=? AND task_id=?",
                          (run_id, task_id)).fetchone()
        if not task or not task["route_ref"]:
            raise ValueError("Retriever export requires a guarded task")
        events = [{"id": row["id"], "node_id": row["node_id"], "event": row["event"],
                   "at": row["at"], **parse(row["payload"])} for row in db.execute(
            "SELECT id,node_id,event,payload,at FROM recursive_events "
            "WHERE run_id=? AND task_id=? ORDER BY id", (run_id, task_id),
        )]
        receipt = diagnostic_receipt(db, read, run_id=run_id, task_id=task_id, task=task, events=events)
        rows = list(research_rows(read, events, receipt["calls"], run_id=run_id, task_id=task_id,
                                  source_kind=receipt["source_kind"]))
    leak = (leak_scan(rows, forbidden_tokens, skip_output_layers=())
            if forbidden_tokens is not None else {"status": "NOT_RUN"})
    if leak["status"] == "FAIL":
        raise ValueError("Retriever view failed the leak scan")
    rendered = "".join(canonical(row) + "\n" for row in rows)
    with Path(destination).open("x", encoding="utf-8") as handle:
        handle.write(rendered)
    return {"row_count": len(rows), "candidate_count": sum(len(row["candidates"]) for row in rows),
            "leak_check": leak, "sha256": hashlib.sha256(rendered.encode()).hexdigest(), **DIAGNOSTIC}


def export_recursive_scoring(
    store_root: Path | str, destination: Path | str, *, run_id: str, task_id: str, view: str,
    forbidden_tokens: Mapping[str, Iterable[str]] | None = None,
) -> dict:
    """Export one isolated scoring view from a reconciled guarded snapshot."""
    from . import incompleteness, recursive_scoring, scoring_material
    from .recursive_production import DIAGNOSTIC, diagnostic_receipt

    if view not in recursive_scoring.DIMENSIONS:
        raise ValueError("unknown scoring view")
    root = Path(store_root).resolve()

    def read(ref):
        return _read_artifact(root, ref)

    with closing(_connect_readonly(root)) as db:
        db.execute("BEGIN")
        task = db.execute("SELECT * FROM recursive_tasks WHERE run_id=? AND task_id=?",
                          (run_id, task_id)).fetchone()
        if not task or not task["route_ref"]:
            raise ValueError("scoring export requires a guarded task")
        events = [{"id": row["id"], "node_id": row["node_id"], "event": row["event"],
                   "at": row["at"], **parse(row["payload"])} for row in db.execute(
            "SELECT id,node_id,event,payload,at FROM recursive_events "
            "WHERE run_id=? AND task_id=? ORDER BY id", (run_id, task_id),
        )]
        receipt = diagnostic_receipt(db, read, run_id=run_id, task_id=task_id, task=task, events=events)
        origin_ref = receipt["route"]["routing"].get("requirement_record_ref")
        if origin_ref is None:
            raise ValueError("scoring export requires a frozen requirement origin")
        origin = scoring_material.origin(read, origin_ref)
        _, candidates = recursive_scoring.reconcile(read, receipt["calls"], events, origin_ref=origin_ref)
        provenance = {"requirement_origin_ref": origin_ref, "requirement_level": origin["level"],
                      "requirement_purpose": origin["purpose"], "requirements_ref": origin["requirements_ref"],
                      "run_id": run_id, "root_task_id": task_id, "view": view,
                      "source_kind": receipt["source_kind"], **DIAGNOSTIC}
        outcomes = {event["invocation_id"]: event for event in events
                    if event["event"] in ("LOCAL_CHECKED", "IMPLEMENTATION_CHECKED")
                    and "invocation_id" in event}
        calls = {call["invocation_id"]: call for call in receipt["calls"]}
        attempts = {call["scoring_attempt"]: call for call in receipt["calls"] if "scoring_attempt" in call}
        rows = []
        for candidate in candidates.values():
            if view not in candidate["scores"]:
                continue
            score = candidate["scores"][view]
            judge = calls.get(score["label_invocation_id"])
            call = candidate["call"]
            outcome = outcomes.get(call["invocation_id"])
            committed = outcome["status"] if outcome else None
            label_status = ("EVIDENCE_BACKED" if score["status"] == "SCORED" and
                            candidate["verification"] == "PASS" and "selected" in candidate and
                            (not candidate["selected"] or committed == "PASS") else incompleteness.UNKNOWN)
            if origin["level"] == "R3" and score["status"] == "SCORED":
                label_status = "AUXILIARY"
            verification_refs = []
            if outcome is not None:
                refs = [outcome["receipt_ref"]] if "receipt_ref" in outcome else outcome["validator_refs"]
                for ref in refs:
                    read(ref)
                verification_refs = refs
            rows.append({
                **provenance, "scope": "local", "candidate_id": candidate["candidate_id"],
                "candidate_ref": call["raw_ref"], "scoring_input": read(judge["request_ref"]) if judge else None,
                "label_source": judge, "attempt": attempts.get(score["scoring_attempt"]),
                "score": score, "label_status": label_status,
                "role": candidate["role"], "node_id": candidate["node_id"],
                "node_version": candidate["node_version"], "graph_revision": candidate["graph_revision"],
                "work_item_id": candidate["work_item_id"], "state": candidate["state"],
                "selected": candidate.get("selected"), "negative_sample": False,
                "decision_eligible": origin["level"] != "R3",
                "parent_id": candidate["parent_id"], "feedback_ref": candidate.get("feedback_ref"),
                "verification": candidate["proof"], "committed_verification_refs": verification_refs,
                "committed_verification": committed,
            })
        prefix = scoring_material.records_prefix(run_id, task_id)
        for row in db.execute(
            "SELECT id,payload,hash FROM records WHERE channel='quarantine' AND id LIKE ? ORDER BY id",
            (prefix + "%",),
        ):
            link = parse(row["payload"])
            if digest(link) != row["hash"] or row["id"] != prefix + link["material_ref"]:
                raise ValueError("unreconciled scoring material")
            record = read(link["material_ref"])
            if record["view"] != view:
                continue
            if record["scope"] == "counterfactual":
                scoring_material.checked_pair(read, record, anchor_ref=origin_ref,
                                              source_kind=receipt["source_kind"])
                rows.append({**provenance, **record, "material_ref": link["material_ref"]})
            elif record["scope"] == "root_requirements" and task["status"] == "VERIFIED":
                revision = receipt["graph_versions"][-1]["revision"]
                snapshot = parse(db.execute(
                    "SELECT snapshot FROM node_graph_revisions WHERE run_id=? AND task_id=? AND revision=?",
                    (run_id, task_id, revision),
                ).fetchone()["snapshot"])
                node = next(event["node_id"] for event in events if event["event"] == "ADMITTED")
                version = snapshot["versions"][node]
                evidence = parse(db.execute(
                    "SELECT evidence FROM node_graph_evidence "
                    "WHERE run_id=? AND task_id=? AND node_id=? AND node_version=? AND recorded_revision<=?",
                    (run_id, task_id, node, version, revision),
                ).fetchone()["evidence"])
                reviewed = scoring_material.checked_root(
                    read, record, task_id=task_id, anchor_ref=origin_ref, candidate={
                        "node_id": node, "node_version": version, "graph_revision": revision,
                        "outputs": dict(evidence["outputs"]), "passed_checks": dict(evidence["passed_checks"]),
                    },
                )
                rows.append({**provenance, **record, "review": reviewed,
                             "material_ref": link["material_ref"],
                             "label_status": "AUXILIARY" if origin["level"] == "R3" else reviewed["verdict"]})
            else:
                raise ValueError("unreconciled root scoring evidence")
    leak = (leak_scan(rows, forbidden_tokens, skip_output_layers=())
            if forbidden_tokens is not None else {"status": "NOT_RUN"})
    if leak["status"] == "FAIL":
        raise ValueError("scoring view failed the leak scan")
    rendered = "".join(canonical(row) + "\n" for row in rows)
    with Path(destination).open("x", encoding="utf-8") as handle:
        handle.write(rendered)
    return {"row_count": len(rows), "view": view, "leak_check": leak,
            "sha256": hashlib.sha256(rendered.encode()).hexdigest(), **DIAGNOSTIC}


def _guarded_snapshot(db, root: Path, task: sqlite3.Row, records: list[dict]) -> dict:
    from .recursive_production import diagnostic_receipt

    return diagnostic_receipt(
        db, lambda ref: _read_artifact(root, ref),
        run_id=task["run_id"], task_id=task["task_id"], task=task, events=records,
    )


def _guarded_records(db, run_id: str, task_id: str) -> list[dict]:
    return [{"id": row["id"], "node_id": row["node_id"], "event": row["event"],
             "at": row["at"], **parse(row["payload"])} for row in db.execute(
        "SELECT id,node_id,event,payload,at FROM recursive_events "
        "WHERE run_id=? AND task_id=? ORDER BY id", (run_id, task_id),
    )]


def _guarded_audit_rows(receipt: Mapping[str, Any]) -> list[dict]:
    run_id, task_id = receipt["run_id"], receipt["task_id"]
    group = group_id_for(task_id)
    rows = []
    for call in receipt["calls"]:
        rows.append({
            "schema": GUARDED_ROW_SCHEMA,
            "export_id": "guarded-audit:" + digest([run_id, task_id, call["invocation_id"]]),
            "run_id": run_id, "root_task_id": task_id,
            "group_id": group, "group_split": split_for_group(group),
            **{key: call[key] for key in (
                "invocation_id", "role", "node_id", "graph_revision", "node_version",
                "work_item_id", "request_ref", "raw_ref", "adapted_ref", "permission_ref",
                "candidate_id", "decision", "http_attempts",
            )},
            "source_kind": receipt["source_kind"],
            "origin_class": _origin_for_source(receipt["source_kind"]),
            "disposition": call["candidate_disposition"],
            "exclusion_reason": ("guarded_diagnostic_only" if call["decision"] is not None
                                 else "no_accepted_decision"),
            "export_scope": ISOLATED_PREVIEW, "review_only": True, "training_prohibited": True,
            "supervision": {"eligible": False}, "loss_policy": _preview_loss_policy(),
            **BOUNDARY,
        })
    return rows


def read_guarded_export(store_root: Path | str, receipt_path: Path | str, *,
                        run_id: str, task_id: str, reviewed_receipt_digest: str,
                        rows_path: Path | str | None = None) -> dict:
    """Authorized, read-only reconciliation of a persisted guarded export.

    The trusted caller scopes review to a receipt digest. The reader verifies it
    against the Store and accounts for every invocation independently of JSONL.
    """
    source = Path(store_root).resolve()
    receipt_path = Path(receipt_path)
    rows_path = Path(rows_path) if rows_path is not None else _guarded_rows_path(receipt_path)
    receipt = parse(receipt_path.read_text(encoding="utf-8"))
    if digest(receipt) != reviewed_receipt_digest:
        raise PermissionError("guarded_preview_review_not_authorized")
    if (receipt.get("schema"), receipt.get("run_id"), receipt.get("task_id")) != (
            DIAGNOSTIC_RECEIPT_SCHEMA, run_id, task_id):
        raise ValueError("guarded export receipt identity mismatch")
    rows = [parse(line) for line in rows_path.read_text(encoding="utf-8").split("\n") if line]
    with closing(_connect_readonly(source)) as db:
        db.execute("BEGIN")
        task = db.execute(
            "SELECT * FROM recursive_tasks WHERE run_id=? AND task_id=?", (run_id, task_id),
        ).fetchone()
        if task is None:
            raise ValueError("unknown guarded diagnostic task")
        events = _guarded_records(db, run_id, task_id)
        reconstructed = _guarded_snapshot(db, source, task, events)
        if digest(reconstructed) != reviewed_receipt_digest:
            raise ValueError("guarded export receipt differs from read-only Store")
        expected = {row["export_id"]: digest(row) for row in _guarded_audit_rows(reconstructed)}
        work = {row["work_item_id"]: tuple(row)[1:] for row in db.execute(
            "SELECT work_item_id,node_id,graph_revision,node_version FROM node_queue_work "
            "WHERE run_id=? AND task_id=?", (run_id, task_id),
        )}
    seen = set()
    checks = []
    for row in rows:
        eid = row.get("export_id") if isinstance(row, dict) else None
        if not isinstance(eid, str) or eid in seen or expected.get(eid) != digest(row):
            raise ValueError("guarded export row is duplicate, unexpected or changed")
        seen.add(eid)
        binding = (row["node_id"], row["graph_revision"], row["node_version"])
        if work.get(row["work_item_id"]) != binding:
            raise ValueError("guarded export row work binding differs from Store")
        checks.append({
            "export_id": eid, "row_digest": expected[eid], "role": row["role"],
            "invocation_id": row["invocation_id"], "work_item_id": row["work_item_id"],
            "group_id": row["group_id"], "group_split": row["group_split"],
            "disposition": "review_only", "reason": row["exclusion_reason"],
        })
    if seen != expected.keys():
        raise ValueError("guarded export missing invocation rows")
    return {
        "schema": "minari.recursive-audit-readback/1",
        "run_id": run_id, "task_id": task_id, "export_scope": ISOLATED_PREVIEW,
        "receipt_digest": reviewed_receipt_digest, "row_count": len(checks),
        "rows": checks, "training_positive_count": 0, "training_negative_count": 0,
        **BOUNDARY,
    }


def _guarded_rows_path(receipt_path: Path) -> Path:
    return receipt_path.with_name(receipt_path.name + ".rows.jsonl")


def _publish_guarded_export(receipt_path: Path, receipt: str, rows: str) -> None:
    """Publish the two read-only artifacts without replacing any destination."""
    sidecar = _guarded_rows_path(receipt_path)
    if receipt_path.exists() or receipt_path.is_symlink():
        raise FileExistsError(receipt_path)
    with tempfile.TemporaryDirectory(prefix=".guarded-export-", dir=receipt_path.parent) as tmp:
        staged_receipt, staged_rows = Path(tmp) / "receipt", Path(tmp) / "rows"
        for path, value in ((staged_receipt, receipt), (staged_rows, rows)):
            with path.open("x", encoding="utf-8") as handle:
                handle.write(value)
            path.chmod(0o600)
        os.link(staged_rows, sidecar)
        try:
            os.link(staged_receipt, receipt_path)
        except BaseException:
            sidecar.unlink()
            raise


def export_recursive_diagnostics(
    store_root: Path | str, destination: Path | str, *, run_id: str, task_id: str,
    forbidden_tokens: Mapping[str, Iterable[str]] | None = None,
) -> dict:
    """Export quarantined role/1 rows or a guarded receipt with separate audit rows."""
    root = Path(store_root).resolve()
    with closing(_connect_readonly(root)) as db:
        db.execute("BEGIN")
        found = db.execute(
            "SELECT status FROM recursive_tasks WHERE run_id=? AND task_id=?", (run_id, task_id),
        ).fetchone()
        if found is None:
            raise ValueError("unknown recursive diagnostic task")
        events = db.execute(
            "SELECT id,node_id,event,payload FROM recursive_events "
            "WHERE run_id=? AND task_id=? ORDER BY id", (run_id, task_id),
        ).fetchall()

        columns = {row["name"] for row in db.execute("PRAGMA table_info(recursive_tasks)")}
        if "route_ref" in columns:
            task = db.execute(
                "SELECT * FROM recursive_tasks WHERE run_id=? AND task_id=?", (run_id, task_id),
            ).fetchone()
            records = _guarded_records(db, run_id, task_id)
            guarded = task["route_ref"] or any("route_ref" in record for record in records)
            if guarded:
                from .recursive_production import DIAGNOSTIC

                receipt = _guarded_snapshot(db, root, task, records)
                rows = _guarded_audit_rows(receipt)
                leak = (leak_scan([{**receipt, "root_task_id": task_id}, *rows],
                                  forbidden_tokens, skip_output_layers=())
                        if forbidden_tokens is not None else {"status": "NOT_RUN"})
                if leak["status"] == "FAIL":
                    raise ValueError("guarded diagnostic export failed the leak scan")
                rendered = canonical(receipt) + "\n"
                rows_text = "".join(canonical(row) + "\n" for row in rows)
                _publish_guarded_export(Path(destination), rendered, rows_text)
                return {"receipt_count": 1, "row_count": len(rows), "calls": len(receipt["calls"]),
                        "sha256": hashlib.sha256(rendered.encode()).hexdigest(),
                        "rows_sha256": hashlib.sha256(rows_text.encode()).hexdigest(),
                        "leak_check": leak, **DIAGNOSTIC}

        rounds = {
            item["invocation_id"].removeprefix("l3-round:"): item
            for item in db.execute(
                "SELECT * FROM node_round_items WHERE run_id=? AND task_id=?", (run_id, task_id),
            )
        }

    invoked = {}
    returned = {}
    decisions = {}
    checks = {}
    interrupted = set()
    dispatch = None
    dispatch_calls = {}
    for event in events:
        payload = parse(event["payload"])
        kind = event["event"]
        if kind == "DISPATCH":
            dispatch = event["id"]
        elif kind == "SETTLED" and payload["outcome"] == "INTERRUPTED":
            interrupted.update(dispatch_calls.get(payload["dispatch"], ()))
        elif kind == "INVOKED":
            invoked[event["id"]] = (event["node_id"], payload)
            dispatch_calls.setdefault(dispatch, []).append(event["id"])
        elif kind == "RETURNED":
            if payload["invoked"] in returned:
                raise ValueError("duplicate role/1 return")
            returned[payload["invoked"]] = payload
        elif kind == "DECISION":
            if payload["invocation_id"] in decisions:
                raise ValueError("duplicate role/1 decision")
            decisions[payload["invocation_id"]] = payload
        elif kind in ("LOCAL_CHECKED", "IMPLEMENTATION_CHECKED", "TOOL_LOOKUP",
                      "INTERACTION_RECORDED", "DIRECT", "GRAPH_REVISED", "DOWNSTREAM_L2"):
            if payload.get("invocation_id"):
                checks.setdefault(payload["invocation_id"], {})[kind] = payload
    if not returned.keys() <= invoked.keys():
        raise ValueError("role/1 return has no invocation")

    group = group_id_for(task_id)
    rows = []
    matched = set()
    excluded = []
    attempts = {}
    task_status = found["status"]
    for seq, (node_id, call) in invoked.items():
        layer = call["role"]
        invocation = "recursive:" + digest([run_id, task_id, seq])
        request = _read_artifact(root, call["request_ref"])
        result = returned.get(seq)
        decision = decisions.get(invocation)
        raw = _read_artifact(root, result["raw_ref"]) if result else None
        if raw is not None and raw.get("schema") not in SOURCE_SCHEMA_VERSIONS:
            raise ValueError(f"unsupported source schema version: {raw.get('schema')!r}")
        identity = {"invocation_id": invocation, "task_id": task_id, "node_id": node_id, "role": layer,
                    **{key: call[key] for key in ("work_item_id", "node_version", "graph_revision")}}
        if raw is not None and (
            any(raw[key] != value for key, value in identity.items())
            or canonical(raw["request"]) != canonical(request)
        ):
            raise ValueError("role/1 stored request or identity mismatch")
        if decision is not None:
            if result is None or decision["raw_ref"] != result["raw_ref"]:
                raise ValueError("role/1 decision has no matching return")
            _read_artifact(root, decision["adapted_ref"])
            matched.add(invocation)
        count_key = (node_id, layer)
        attempts[count_key] = attempts.get(count_key, 0) + 1
        round_item = rounds.get(invocation)
        if (seq in interrupted or raw is None or decision is None
                or (layer in ("L2", "L3") and round_item is None)):
            reason = ("interrupted_dispatch" if seq in interrupted else
                      "missing_return" if raw is None else
                      "missing_decision" if decision is None else "missing_role_round")
            excluded.append({**identity, "request_ref": call["request_ref"], "reason": reason})
            continue

        feedback = request.get("feedback")
        if isinstance(feedback, dict) and "independent_failure" in feedback:
            failure = feedback["independent_failure"]
            raw_facts = failure.get("facts")
            if contains_private_failure_value(raw["response"], raw_facts):
                excluded.append({**identity, "request_ref": call["request_ref"],
                                 "reason": "private_failure_evidence_in_response"})
                continue
            failure["facts"] = public_failure_observation(raw_facts)
            if _HEX_REF.fullmatch(feedback.get("ref", "")):
                feedback["ref"] = "l3-feedback:" + digest(failure["flowback_id"])

        recorded = checks.get(invocation, {})
        local = recorded.get("LOCAL_CHECKED", recorded.get("IMPLEMENTATION_CHECKED", {}))
        status = local.get("status", "UNKNOWN")
        validators = _json_list(round_item["validator_refs"]) if round_item else []
        if local.get("semantic_ref"):
            validators.append(local["semantic_ref"])
        direct_evidence = recorded.get("DIRECT", {}).get("evidence_ref")
        if direct_evidence:
            _read_artifact(root, direct_evidence)
            validators.append(direct_evidence)
        if layer == "L1" and not validators:
            excluded.append({**identity, "request_ref": call["request_ref"],
                             "reason": "missing_decomposition_receipt"})
            continue
        if layer == "L0":
            sources = recorded.get("TOOL_LOOKUP", {}).get("sources", [])
            sources += recorded.get("DOWNSTREAM_L2", {}).get("source_refs", [])
            validators.extend(sources)
            if sources:
                status = "PASS"
        if layer == "L1" and "GRAPH_REVISED" in recorded:
            status = "PASS"
        if layer == "L0":
            round_no, attempt = None, None
        else:
            round_no = round_item["round"] if round_item else attempts[count_key]
            attempt = round_item["attempt"] if round_item else attempts[count_key]
        receipt = _read_artifact(root, local["receipt_ref"]) if "receipt_ref" in local else {}
        output_refs = [decision["adapted_ref"]]
        if round_item:
            output_refs.extend(_json_list(round_item["output_refs"]))
        result_ref = recorded.get("INTERACTION_RECORDED", {}).get("result_ref")
        if result_ref:
            _read_artifact(root, result_ref)
            output_refs.append(result_ref)
        row = _finalize_row({
            **identity, "schema_version": SCHEMA_VERSION,
            "export_id": export_id_for(run_id=run_id, layer=layer, root_task_id=task_id, node_id=node_id,
                                       invocation_key=invocation, round_no=round_no, attempt_no=attempt),
            "run_id": run_id, "source_store": _store_label(root), "root_task_id": task_id,
            "layer": layer, "row_kind": "diagnostic_gap" if decision["action"] == "ask" else
            {"L0": "interaction_recovery", "L1": "decomposition_decision",
             "L2": "local_decision", "L3": "local_implementation"}[layer],
            "group_id": group, "group_split": split_for_group(group),
            "call_id": str(seq), "round": round_no, "attempt": attempt,
            **({"null_reasons": dict(_L0_NULL_REASONS)} if layer == "L0" else {}),
            "request_ref": call["request_ref"], "response_ref": result["raw_ref"],
            "raw_ref": result["raw_ref"], "adapted_ref": decision["adapted_ref"],
            "feedback_ref": feedback.get("ref") if isinstance(feedback, dict) else
            round_item["feedback_ref"] if round_item else None,
            "input_refs": [call["request_ref"], *(_json_list(round_item["input_refs"]) if round_item else [])],
            "output_refs": output_refs,
            "validator_refs": validators,
            "input": request, "output": raw["response"],
            "validator": {"kind": _SUPERVISION_CHECKS[layer], "verdict": status},
            "provenance": {"adapter": raw["schema"], "candidate_id": raw["candidate_id"],
                           "decision": decision["action"], "source_kind": "offline_scripted",
                           "round_work_item_id": round_item["work_item_id"] if round_item else None},
            "outcome": {"quarantine_reasons": ["offline_scripted_teacher"],
                        "task_outcome": {"VERIFIED": "PASS", "FAIL": "FAIL"}.get(task_status, "UNKNOWN"),
                        "business_status": status, "node_closed": receipt.get("node_closed")},
            **BOUNDARY,
        })
        errors = validate_node_row(row)
        if errors:
            excluded.append({**identity, "request_ref": call["request_ref"],
                             "reason": "consumer_validation", "errors": errors})
        else:
            rows.append(row)
    if decisions.keys() != matched:
        raise ValueError("role/1 decision has no matching invocation")
    leak = (leak_scan(rows, forbidden_tokens, skip_output_layers=())
            if forbidden_tokens is not None else {"status": "NOT_RUN"})
    if leak["status"] == "FAIL":
        raise ValueError("recursive diagnostic export failed the leak scan")
    rendered = "".join(canonical(row) + "\n" for row in rows)
    with Path(destination).open("x", encoding="utf-8") as handle:
        handle.write(rendered)
    return {"calls": len(invoked), "returns": len(returned), "decisions": len(decisions),
            "row_count": len(rows), "excluded_calls": excluded,
            "sha256": hashlib.sha256(rendered.encode()).hexdigest(),
            "leak_check": leak, **BOUNDARY}


def _guarded_group_context(lineage, *, run_id: str, task_id: str,
                           source_ref: str | None, family_ref: str | None,
                           component_ref: str | None, language: str | None) -> dict:
    if isinstance(lineage, LineageRegistry):
        resolved = lineage.resolve_group(
            run_id=run_id, root_task_id=task_id, source_ref=source_ref,
            family_ref=family_ref, component_ref=component_ref, language=language,
        )
        resolved = dict(resolved)
        if isinstance(resolved.get("group_basis"), Mapping):
            resolved["group_basis"] = deepcopy(dict(resolved["group_basis"]))
        return resolved
    if isinstance(lineage, LineageIndex):
        basis = (lineage.group_basis_by_task or {}).get(task_id)
        if isinstance(basis, Mapping):
            basis = deepcopy(dict(basis))
            return {
                "registered": True,
                "component_id": basis.get("component_id") or lineage.component_by_task.get(task_id),
                "group_id": basis.get("group_id") or group_id_from_basis(basis),
                "group_basis": basis,
                "basis_complete": bool(basis.get("basis_complete")),
                "split": basis.get("split"),
                "history": sorted(lineage.splits_by_component.get(
                    lineage.component_by_task.get(task_id), frozenset())),
                "lineage_refs": [f"lineage-registry:{lineage.registry_digest}"]
                if lineage.registry_digest else [],
            }
    anchors = []
    if source_ref is not None:
        anchors.append({"kind": "source_item", "ref": str(source_ref), "evidence_ref": "unregistered"})
    if family_ref is not None:
        anchors.append({"kind": "family", "ref": str(family_ref), "evidence_ref": "unregistered"})
    if not anchors:
        anchors.append({"kind": "same_root", "ref": task_id, "evidence_ref": "unregistered"})
    basis = {
        "basis_version": GROUP_BASIS_VERSION,
        "component_id": component_ref,
        "anchors": anchors,
        "lineage_edges": [],
        "basis_complete": False,
        "reason_codes": ["lineage_history_unverified"],
        "languages": [language] if isinstance(language, str) and language else [],
    }
    basis["group_id"] = group_id_from_basis(basis)
    return {
        "registered": False,
        "component_id": component_ref,
        "group_id": basis["group_id"],
        "group_basis": basis,
        "basis_complete": False,
        "split": None,
        "history": [],
        "lineage_refs": [],
    }


def _guarded_source_inheritance(root: Path, route: Mapping[str, Any],
                                sources_doc: Mapping[str, Any]) -> dict:
    items = [item for item in (sources_doc.get("sources") or []) if isinstance(item, Mapping)]
    reasons = set()
    verified = bool(items)
    source_refs, snapshot_refs, permission_refs = set(), set(), set()
    for item in items:
        if item.get("source_ref"):
            source_refs.add(str(item["source_ref"]))
        if item.get("source_snapshot_ref"):
            snapshot_refs.add(str(item["source_snapshot_ref"]))
        if item.get("permission_ref"):
            permission_refs.add(str(item["permission_ref"]))
        if (item.get("license_status") != "recorded"
                or item.get("license_decision") != "allowed"):
            verified = False
            reasons.add("source_license_unverified")
        if (item.get("permission_status") != "recorded"
                or not item.get("permission_ref")
                or item.get("permissions") != "teacher_context"):
            verified = False
            reasons.add("source_permission_unverified")
        if item.get("contamination_status") != "clear":
            verified = False
            reasons.add("source_contamination_unverified")
        if item.get("training_prohibited") is not False:
            reasons.add("source_training_prohibited")
    if not items:
        reasons.add("missing_source_inheritance")
    training_prohibited = bool(
        not verified
        or not items
        or any(item.get("training_prohibited") is not False for item in items)
        or any(item.get("permissions") != "teacher_context" for item in items)
    )
    if training_prohibited:
        reasons.add("source_training_prohibited")
    return {
        "status": "verified" if verified else "unverified",
        "inheritance_ref": route.get("source_inheritance_ref"),
        "source_refs": sorted(source_refs),
        "source_snapshot_refs": sorted(snapshot_refs),
        "permission_refs": sorted(permission_refs),
        "formal_training_allowed": False,
        "positive_supervision_allowed": False,
        "training_prohibited": training_prohibited,
        "reason_codes": sorted(reasons),
    }


def _guarded_exclusion(run_id: str, task_id: str, *, role: str | None,
                       node_id: str | None, work_item_id: str | None,
                       invocation_id: str | None, reason_code: str,
                       detail: str = "", kind: str = "call",
                       node_status: str | None = None) -> dict:
    identity = invocation_id or node_id or "unknown"
    return {
        "exclusion_id": "guarded-role-exclusion:" + digest([
            run_id, task_id, kind, identity, reason_code,
        ]),
        "run_id": run_id, "root_task_id": task_id,
        "kind": kind, "role": role, "node_id": node_id,
        "work_item_id": work_item_id, "invocation_id": invocation_id,
        "reason_code": reason_code, "detail": detail,
        "export_scope": ISOLATED_PREVIEW, "review_only": True,
        "positive_supervision_allowed": False,
        "node_status": node_status,
        **BOUNDARY,
    }


def _guarded_role_finalize(row: dict, *, source_inheritance: dict,
                           group_context: dict) -> dict:
    group_basis = group_id = group_context.get("group_id")
    group_basis = deepcopy(dict(group_context.get("group_basis") or {}))
    if group_basis:
        group_basis["group_id"] = group_id
        if group_context.get("split") in LINEAGE_SPLITS:
            group_basis["split"] = group_context["split"]
        else:
            group_basis.pop("split", None)
    row["schema"] = GUARDED_ROLE_VIEW_SCHEMA
    row["group_id"] = group_id
    row["group_split"] = (group_context.get("split")
                          if group_context.get("split") in LINEAGE_SPLITS
                          else split_for_group(group_id))
    row["group_basis"] = group_basis
    row["lineage_refs"] = sorted(set(group_context.get("lineage_refs") or []))
    row["export_scope"] = ISOLATED_PREVIEW
    row["review_only"] = True
    _finalize_row(row)
    row["source_inheritance"] = deepcopy(source_inheritance)
    row["supervision"] = {"eligible": False}
    verdict = row["validator"]["verdict"]
    label = _outcome_label(row, row["outcome"], verdict)
    if label == "positive_candidate":
        eligible = (
            row.get("origin_class") == "autonomous_model"
            and source_inheritance.get("status") == "verified"
            and source_inheritance.get("positive_supervision_allowed") is True
            and source_inheritance.get("training_prohibited") is False
            and verdict == "PASS"
            and row.get("row_kind") != "diagnostic_gap"
            and group_basis.get("basis_complete") is True
        )
        if eligible:
            row["supervision"] = {"eligible": True, "target": "output.raw"}
        else:
            reasons = set(row["outcome"].get("quarantine_reasons") or ())
            reasons.add("supervision_ineligible")
            row["outcome"]["quarantine_reasons"] = sorted(reasons)
            label = _outcome_label(row, row["outcome"], verdict)
    row["outcome"]["label"] = label
    row["outcome"]["positive_candidate"] = label == "positive_candidate"
    row["outcome"]["validator_verdict"] = verdict
    row["row_digest"] = _role_row_digest(row)
    return row


def build_guarded_role_view(store_root: Path | str, *, run_id: str, task_id: str,
                            lineage: LineageRegistry | LineageIndex | None = None,
                            source_ref: str | None = None, family_ref: str | None = None,
                            component_ref: str | None = None,
                            language: str | None = None) -> dict:
    """Build role-supervision view rows from one guarded Store (read-only)."""
    root = Path(store_root).resolve()
    with closing(_connect_readonly(root)) as db:
        db.execute("BEGIN")
        task = db.execute(
            "SELECT * FROM recursive_tasks WHERE run_id=? AND task_id=?", (run_id, task_id),
        ).fetchone()
        if task is None:
            raise ValueError("unknown recursive diagnostic task")
        if "route_ref" not in task.keys() or not task["route_ref"]:
            raise ValueError("task is not a guarded production task")
        records = _guarded_records(db, run_id, task_id)
        receipt = _guarded_snapshot(db, root, task, records)
        audit_rows = _guarded_audit_rows(receipt)
        route = _read_artifact(root, task["route_ref"])
        policy = _read_artifact(root, route["teacher_policy_ref"])
        sources_doc = _read_artifact(root, route["source_inheritance_ref"])
        policy_source = policy.get("source_kind")

        def table_rows(sql: str, params: tuple = ()) -> list[dict]:
            try:
                db.row_factory = sqlite3.Row
                return [dict(row) for row in db.execute(sql, params)]
            except sqlite3.OperationalError:
                return []

        round_items = {}
        for row in table_rows(
                "SELECT * FROM node_round_items WHERE run_id=? AND task_id=?", (run_id, task_id)):
            round_items.setdefault(str(row.get("invocation_id")), row)
        l1_events = {}
        for row in table_rows("SELECT rowid,* FROM l1_decomp_events WHERE run_id=? AND task_id=?",
                              (run_id, task_id)):
            payload = parse(row["payload"])
            l1_events[str(payload.get("invocation_id") or row.get("invocation_id"))] = (row, payload)
        l1_rejections = table_rows(
            "SELECT rowid,* FROM l1_decomp_rejections WHERE run_id=? AND task_id=?",
            (run_id, task_id),
        )
        l2_submissions = {}
        for row in table_rows("SELECT rowid,* FROM l2_reason_submissions WHERE run_id=? AND task_id=?",
                              (run_id, task_id)):
            receipt_payload = parse(row["receipt"])
            l2_submissions[str(row["invocation_id"])] = (row, receipt_payload)
        l2_artifacts = {}
        for row in table_rows("SELECT ref,kind,payload FROM l2_reason_artifacts WHERE run_id=?", (run_id,)):
            l2_artifacts[str(row["ref"])] = (str(row["kind"]), parse(row["payload"]))
        l3_works = table_rows("SELECT rowid,* FROM l3_comp_work WHERE run_id=? AND task_id=?",
                              (run_id, task_id))
        l3_by_invocation = {}
        l3_by_work = {}
        for item in l3_works:
            l3_by_invocation.setdefault(str(item.get("invocation_id")), item)
            l3_by_work[str(item.get("work_item_id"))] = item
        l0_requests = {}
        for row in table_rows("SELECT rowid,* FROM l0_rec_requests WHERE run_id=? AND task_id=?",
                              (run_id, task_id)):
            l0_requests[str(row["request_id"])] = row
        l0_steps = table_rows("SELECT rowid,* FROM l0_rec_steps WHERE run_id=? AND task_id=? ORDER BY step_id",
                              (run_id, task_id))
        l0_responses = {}
        for row in table_rows("SELECT rowid,* FROM l0_rec_responses WHERE run_id=? AND task_id=?",
                              (run_id, task_id)):
            l0_responses[str(row["request_id"])] = row
        node_states = {}
        for row in table_rows("SELECT node_id,status,reason FROM node_queue_nodes WHERE run_id=? AND task_id=?",
                              (run_id, task_id)):
            node_states[str(row["node_id"])] = row
        graph_rows = table_rows(
            "SELECT revision,snapshot FROM node_graph_revisions WHERE run_id=? AND task_id=? "
            "ORDER BY revision DESC LIMIT 1", (run_id, task_id))
        graph_nodes = parse(graph_rows[0]["snapshot"]).get("nodes", []) if graph_rows else []
        selection_decision_evidence = or_selection.decision_evidence(
            db, lambda ref: _read_artifact(root, ref), run_id=run_id, task_id=task_id,
        )

    invoked_by_invocation = {}
    returned_by_invocation = {}
    decision_by_invocation = {}
    checks_by_invocation: dict[str, dict[str, dict]] = {}
    for event in records:
        payload = event
        kind = event.get("event")
        if kind == "INVOKED":
            invocation = "recursive:" + digest([run_id, task_id, event["id"]])
            invoked_by_invocation[invocation] = event
        elif kind == "RETURNED":
            returned_by_invocation[str(payload.get("invocation_id"))] = payload
        elif kind == "DECISION":
            decision_by_invocation[str(payload.get("invocation_id"))] = payload
        elif kind in ("LOCAL_CHECKED", "IMPLEMENTATION_CHECKED", "TOOL_LOOKUP",
                      "INTERACTION_RECORDED", "DIRECT", "GRAPH_REVISED", "DOWNSTREAM_L2",
                      "UPSTREAM_L0", "STOPPED"):
            inv = payload.get("invocation_id")
            if isinstance(inv, str):
                checks_by_invocation.setdefault(inv, {})[kind] = payload
        elif kind == "TASK_TERMINAL":
            pass
    terminal_events = [event for event in records if event.get("event") == "TASK_TERMINAL"]
    terminal_status = terminal_events[-1].get("status") if terminal_events else task["status"]
    task_outcome = {"VERIFIED": "PASS", "FAIL": "FAIL"}.get(task["status"], "UNKNOWN")
    settlement = terminal_status if terminal_status in (
        "STOPPED_BUDGET", "STOPPED_NO_PROGRESS", "STOPPED", "CANCELLED",
        "INTERRUPTED", "ABANDONED") else None
    source_inheritance = _guarded_source_inheritance(root, route, sources_doc)
    group_context = _guarded_group_context(
        lineage, run_id=run_id, task_id=task_id, source_ref=source_ref,
        family_ref=family_ref, component_ref=component_ref, language=language,
    )
    origin = _origin_for_source(policy_source)
    origin_reason = (origin if origin in ("scripted_or_mock", "fixed_template_control")
                     else "non_autonomous_origin")
    root_id = graph_nodes[0]["node_id"] if graph_nodes else None
    l0_invocation_order: dict[str, int] = {}
    l0_seq_by_request: dict[str, int] = {}
    l0_invocations = [call for call in receipt["calls"] if call.get("role") == "L0"]
    for call in l0_invocations:
        inv = call["invocation_id"]
        matching = [
            step for step in l0_steps
            if step.get("invocation_id") == inv
            or str(step.get("invocation_id") or "").startswith(inv + ":")
        ]
        request_id = matching[0]["request_id"] if matching else None
        if request_id is None:
            candidates = [
                rid for rid, req in l0_requests.items()
                if req.get("node_id") == call.get("node_id")
                and req.get("work_item_id") == call.get("work_item_id")
            ]
            if len(candidates) == 1:
                request_id = candidates[0]
        if request_id is not None:
            seq = l0_seq_by_request.get(request_id, 0) + 1
            l0_seq_by_request[request_id] = seq
            l0_invocation_order[inv] = seq

    def _valid_ref_list(*values) -> list[str]:
        result = []
        for value in values:
            if isinstance(value, (list, tuple)):
                items = list(value)
            elif isinstance(value, str) and value.strip().startswith("["):
                try:
                    items = _json_list(value)
                except ValueError:
                    items = [value]
            elif value is None:
                items = []
            else:
                items = [value]
            for item in items:
                if isinstance(item, str) and item and item not in result:
                    result.append(item)
        return result

    def _read_request_response(call: Mapping[str, Any]):
        try:
            request = _read_artifact(root, str(call.get("request_ref") or ""))
        except (OSError, ValueError):
            request = None
        raw = None
        try:
            raw = _read_artifact(root, str(call.get("raw_ref") or ""))
        except (OSError, ValueError):
            raw = None
        try:
            adapted = _read_artifact(root, str(call.get("adapted_ref") or ""))
        except (OSError, ValueError):
            adapted = None
        return request, raw, adapted

    rows: list[dict] = []
    exclusions: list[dict] = []
    call_exclusions: list[dict] = []
    for call_index, call in enumerate(receipt["calls"], start=1):
        layer = call.get("role")
        invocation_id = call.get("invocation_id")
        node_id = call.get("node_id")
        work_item_id = call.get("work_item_id")
        request, raw, adapted = _read_request_response(call)
        decision = decision_by_invocation.get(invocation_id)
        raw_response = raw.get("response") if isinstance(raw, Mapping) else None
        if layer not in LAYERS:
            reason = "unsupported_role"
        elif call.get("raw_ref") is None or raw is None or raw_response is None:
            reason = "missing_return"
        elif decision is None or call.get("decision") is None:
            reason = "missing_decision"
        elif not isinstance(request, Mapping) or not request:
            reason = "missing_request"
        else:
            reason = None
        round_item = None
        if layer in ("L1", "L2", "L3"):
            round_item = (round_items.get(str(invocation_id))
                          or round_items.get("l3-round:" + str(invocation_id)))
            if reason is None and round_item is None:
                reason = "missing_role_round"
        if reason is not None:
            exclusions.append(_guarded_exclusion(
                run_id, task_id, role=layer, node_id=node_id, work_item_id=work_item_id,
                invocation_id=invocation_id, reason_code=reason,
                detail=f"guarded call could not be converted to a role row ({reason})",
            ))
            call_exclusions.append(exclusions[-1])
            continue

        input_refs = []
        output_refs = []
        validator_refs = []
        validator: dict[str, Any]
        row_kind = "interaction_recovery"
        business_status = "UNKNOWN"
        node_closed = False
        feedback_ref = None
        change_kind = None
        change_ref = None
        feedback_evidence = None
        extra_provenance: dict[str, Any] = {}
        l0_block = None
        if layer == "L1":
            event_row, event_payload = l1_events.get(str(invocation_id), (None, {}))
            status = event_payload.get("status")
            if status is None:
                accepted = any(key in checks_by_invocation.get(str(invocation_id), {})
                               for key in ("GRAPH_REVISED", "DIRECT"))
                status = "ACCEPTED" if accepted else "REJECTED"
            verdict = ("PASS" if status == "ACCEPTED" else
                       "FAIL" if status == "REJECTED" else "UNKNOWN")
            validator_refs = _valid_ref_list(
                event_payload.get("validator_artifact_ref"),
                event_payload.get("artifact_ref"),
                event_payload.get("input_artifact_ref"),
                (round_item or {}).get("validator_refs"),
            )
            if not validator_refs:
                exclusions.append(_guarded_exclusion(
                    run_id, task_id, role=layer, node_id=node_id, work_item_id=work_item_id,
                    invocation_id=invocation_id, reason_code="missing_decomposition_receipt",
                    detail="L1 call lacks decomposition admission evidence",
                ))
                call_exclusions.append(exclusions[-1])
                continue
            input_refs = _valid_ref_list((round_item or {}).get("input_refs"),
                                         call.get("request_ref"))
            output_refs = _valid_ref_list((round_item or {}).get("output_refs"),
                                          call.get("adapted_ref"), call.get("raw_ref"))
            feedback_ref = (round_item or {}).get("feedback_ref") or event_payload.get("feedback_ref")
            change_kind = (round_item or {}).get("change_kind")
            change_ref = (round_item or {}).get("change_ref")
            if status != "ACCEPTED":
                row_kind = "decomposition_decision"
            elif feedback_ref:
                row_kind = "decomposition_revision"
            elif node_id == root_id and int((round_item or {}).get("round") or 0) == 1:
                row_kind = "decomposition_root"
            else:
                row_kind = "decomposition_recursive"
            validator = {
                "kind": _SUPERVISION_CHECKS["L1"], "verdict": verdict,
                "status": status, "evidence_refs": list(validator_refs),
                "input_revision": event_payload.get("input_revision"),
                "output_revision": event_payload.get("output_revision"),
            }
            business_status = status
            node_closed = status == "ACCEPTED"
            extra_provenance.update({
                "l1_event_fingerprint": (event_row or {}).get("fingerprint"),
                "l1_artifact_ref": event_payload.get("artifact_ref"),
                "decomposition_intents": event_payload.get("decomposition_intents"),
            })
        elif layer == "L2":
            submission_row, submission_receipt = l2_submissions.get(str(invocation_id), (None, {}))
            receipt_round = submission_receipt.get("round") or {}
            feedback_ref = (round_item or {}).get("feedback_ref") or receipt_round.get("feedback_ref")
            change_kind = (round_item or {}).get("change_kind") or receipt_round.get("change_kind")
            change_ref = (round_item or {}).get("change_ref") or receipt_round.get("change_ref")
            validator_refs = _valid_ref_list((round_item or {}).get("validator_refs"))
            if not validator_refs:
                exclusions.append(_guarded_exclusion(
                    run_id, task_id, role=layer, node_id=node_id, work_item_id=work_item_id,
                    invocation_id=invocation_id, reason_code="missing_validator_ref",
                    detail="L2 call lacks independent validator evidence",
                ))
                call_exclusions.append(exclusions[-1])
                continue
            validator_payload = l2_artifacts.get(validator_refs[0], (None, None))[1]
            verdict, checks = _l2_verdict(validator_payload) if validator_payload else ("UNKNOWN", {})
            output_refs_l2 = _valid_ref_list((round_item or {}).get("output_refs"))
            output_payload = l2_artifacts.get(output_refs_l2[0], (None, None))[1] if output_refs_l2 else None
            output_kind = output_payload.get("kind") if isinstance(output_payload, Mapping) else None
            round_no = int((round_item or {}).get("round") or receipt_round.get("round") or 0)
            if output_kind == "gap" or decision.get("action") == "ask":
                row_kind = "diagnostic_gap"
            elif round_no == 1:
                row_kind = "initial_judgment"
            elif change_kind == "feedback":
                row_kind = "feedback_revision"
            elif change_kind == "gap":
                row_kind = "l0_feedback_revision"
            elif change_kind == "independent_failure":
                row_kind = "independent_failure_revision"
            else:
                row_kind = "revision"
            business_status = submission_receipt.get("business_status") or (
                "PASS" if verdict == "PASS" else "FAIL" if verdict == "FAIL" else "UNKNOWN")
            node_closed = bool(submission_receipt.get("node_closed"))
            input_refs = _valid_ref_list((round_item or {}).get("input_refs"),
                                         call.get("request_ref"))
            output_refs = _valid_ref_list((round_item or {}).get("output_refs"),
                                          call.get("adapted_ref"), call.get("raw_ref"))
            validator = {
                "kind": _SUPERVISION_CHECKS["L2"], "verdict": verdict,
                "checks": checks, "output_kind": output_kind,
                "evidence_refs": list(validator_refs),
            }
            extra_provenance.update({
                "l2_receipt": {
                    "business_status": business_status,
                    "node_closed": node_closed,
                    "work_status": submission_receipt.get("work_status"),
                },
                "l2_output_ref": output_refs_l2[0] if output_refs_l2 else None,
                "l2_output_kind": output_kind,
            })
        elif layer == "L3":
            event = checks_by_invocation.get(str(invocation_id), {}).get("IMPLEMENTATION_CHECKED", {})
            work = l3_by_invocation.get(str(invocation_id))
            if work is None and round_item is not None:
                work = l3_by_work.get(str(round_item.get("work_item_id")))
            validator_refs = _valid_ref_list(
                event.get("validator_refs"), (round_item or {}).get("validator_refs"),
                (work or {}).get("validator_refs"),
            )
            if not validator_refs:
                exclusions.append(_guarded_exclusion(
                    run_id, task_id, role=layer, node_id=node_id, work_item_id=work_item_id,
                    invocation_id=invocation_id, reason_code="missing_validator_ref",
                    detail="L3 call lacks independent local-check evidence",
                ))
                call_exclusions.append(exclusions[-1])
                continue
            status = event.get("status") or (work or {}).get("local_verification")
            if status not in ("PASS", "FAIL"):
                status = ("PASS" if work and work.get("status") == "DONE" else "UNKNOWN")
            verdict = status
            feedback_ref = (round_item or {}).get("feedback_ref")
            change_kind = (round_item or {}).get("change_kind")
            change_ref = (round_item or {}).get("change_ref")
            row_kind = "local_implementation"
            business_status = status
            node_closed = bool(work and work.get("status") == "DONE"
                               and work.get("local_verification") == "PASS")
            input_refs = _valid_ref_list((round_item or {}).get("input_refs"),
                                         (work or {}).get("input_refs"),
                                         call.get("request_ref"))
            output_refs = _valid_ref_list((round_item or {}).get("output_refs"),
                                          (work or {}).get("output_refs"),
                                          call.get("adapted_ref"), call.get("raw_ref"))
            validator = {
                "kind": _SUPERVISION_CHECKS["L3"], "verdict": verdict,
                "status": status, "evidence_refs": list(validator_refs),
                "local_checks": parse((work or {}).get("local_checks"))
                if (work or {}).get("local_checks") else {},
            }
            extra_provenance.update({
                "l3_work_item_id": (work or {}).get("work_item_id"),
                "flowback_id": event.get("flowback_id") or (work or {}).get("flowback_id"),
                "failure_class": (work or {}).get("failure_class"),
                "patch_refs": _json_list((work or {}).get("patch_refs")),
                "authority_ref": (work or {}).get("authority_ref"),
            })
        else:
            inv = str(invocation_id)
            matching = [
                step for step in l0_steps
                if step.get("invocation_id") == inv
                or str(step.get("invocation_id") or "").startswith(inv + ":")
            ]
            request_id = matching[0]["request_id"] if matching else None
            if request_id is None:
                candidates = [
                    rid for rid, req in l0_requests.items()
                    if req.get("node_id") == node_id
                    and req.get("work_item_id") == work_item_id
                ]
                if len(candidates) == 1:
                    request_id = candidates[0]
            if request_id is None:
                exclusions.append(_guarded_exclusion(
                    run_id, task_id, role=layer, node_id=node_id, work_item_id=work_item_id,
                    invocation_id=invocation_id, reason_code="missing_l0_request_binding",
                    detail="L0 call cannot be bound to a durable recovery request",
                ))
                call_exclusions.append(exclusions[-1])
                continue
            request_row = l0_requests.get(request_id, {})
            response_row = l0_responses.get(request_id)
            step_refs = ["l0_rec_steps:" + str(step["step_id"]) for step in matching]
            step_sources = sorted({
                ref for step in matching for ref in _json_list(step.get("source_refs"))
                if isinstance(ref, str) and ref
            })
            request_status = request_row.get("status")
            verdict = ("PASS" if matching and decision is not None and request_status in (
                "WAITING", "WOKEN", "ABANDONED") else "UNKNOWN")
            row_kind = "l0_upward_ask_recovery"
            business_status = request_status or decision.get("action") or "UNKNOWN"
            node_closed = False
            input_refs = _valid_ref_list(call.get("request_ref"))
            output_refs = _valid_ref_list(call.get("adapted_ref"), call.get("raw_ref"))
            validator_refs = []
            l0_block = {
                "request_id": request_id,
                "request_invocation_id": request_row.get("request_invocation_id"),
                "action_seq": l0_invocation_order.get(inv, 1),
                "request_ref": call.get("request_ref"),
                "step_refs": step_refs,
                "response_id": (response_row or {}).get("response_id"),
                "wake_ref": ("l0-response:" + str(response_row["response_id"])
                             if response_row and response_row.get("response_id") else None),
            }
            validator = {
                "kind": _SUPERVISION_CHECKS["L0"], "verdict": verdict,
                "request_id": request_id, "step_refs": step_refs,
                "response_present": response_row is not None,
                "response_kind": (response_row or {}).get("response_kind"),
                "status": request_status,
            }
            extra_provenance.update({
                "l0_request_id": request_id,
                "l0_response_id": (response_row or {}).get("response_id"),
                "step_source_refs": step_sources,
                "gap_key": request_row.get("gap_key"),
            })

        round_no = None if layer == "L0" else (round_item or {}).get("round")
        attempt_no = None if layer == "L0" else (round_item or {}).get("attempt")
        if layer != "L0" and (not isinstance(round_no, int) or not isinstance(attempt_no, int)):
            exclusions.append(_guarded_exclusion(
                run_id, task_id, role=layer, node_id=node_id, work_item_id=work_item_id,
                invocation_id=invocation_id, reason_code="missing_role_round",
                detail="role round item lacks numeric round/attempt",
            ))
            call_exclusions.append(exclusions[-1])
            continue
        issues: list[str] = []
        if origin != "autonomous_model":
            issues.append(origin_reason)
        if source_inheritance["status"] != "verified":
            issues.append("source_inheritance_unverified")
        if source_inheritance["training_prohibited"]:
            issues.append("source_training_prohibited")
        if row_kind == "diagnostic_gap" and verdict == "FAIL":
            issues.append("gap_evidence_failed")
        row = {
            "schema_version": SCHEMA_VERSION,
            "export_id": export_id_for(
                run_id=run_id, layer=layer, root_task_id=task_id, node_id=node_id,
                invocation_key=invocation_id, round_no=round_no, attempt_no=attempt_no,
            ),
            "run_id": run_id, "source_store": _store_label(root),
            "root_task_id": task_id, "layer": layer, "role": layer,
            "row_kind": row_kind,
            "node_id": node_id, "work_item_id": work_item_id,
            "round": round_no, "attempt": attempt_no,
            "invocation_id": invocation_id, "call_id": str(call_index),
            "feedback_ref": feedback_ref, "change_kind": change_kind,
            "change_ref": change_ref, "feedback_evidence": feedback_evidence,
            "input_refs": input_refs, "output_refs": output_refs,
            "validator_refs": validator_refs,
            "request_ref": call.get("request_ref"), "response_ref": call.get("raw_ref"),
            "input": dict(request), "output": {"raw": raw_response},
            "validator": validator,
            "provenance": {
                "adapter": raw.get("schema") if isinstance(raw, Mapping) else None,
                "candidate_id": (raw or {}).get("candidate_id") or call.get("candidate_id"),
                "decision": decision.get("action") if isinstance(decision, Mapping) else call.get("decision"),
                "source_kind": policy_source,
                "view": "guarded_role_supervision",
                "raw_ref": call.get("raw_ref"), "adapted_ref": call.get("adapted_ref"),
                "permission_ref": call.get("permission_ref"),
                "http_attempts": call.get("http_attempts") or [],
                **extra_provenance,
            },
            "outcome": {
                "task_outcome": task_outcome,
                "label": "pending",
                "positive_candidate": False,
                "business_status": business_status,
                "node_closed": node_closed,
                "validator_verdict": verdict,
                "quarantine_reasons": sorted(set(issues)),
                **({"settlement_status": settlement} if settlement else {}),
            },
            **BOUNDARY,
        }
        if layer == "L0":
            row["null_reasons"] = dict(_L0_NULL_REASONS)
            row["l0"] = l0_block
        row = _guarded_role_finalize(
            row, source_inheritance=source_inheritance, group_context=group_context,
        )
        errors = validate_node_row(row)
        if errors:
            exclusions.append(_guarded_exclusion(
                run_id, task_id, role=layer, node_id=node_id, work_item_id=work_item_id,
                invocation_id=invocation_id, reason_code="invalid_role_row",
                detail=",".join(errors),
            ))
            call_exclusions.append(exclusions[-1])
            continue
        rows.append(row)

    invoked_nodes = {str(call.get("node_id")) for call in receipt["calls"]}
    node_exclusions = []
    for node in graph_nodes:
        node_id = str(node.get("node_id"))
        if node_id in invoked_nodes:
            continue
        state = node_states.get(node_id, {})
        exclusion = _guarded_exclusion(
            run_id, task_id, role=None, node_id=node_id,
            work_item_id=None, invocation_id=None,
            reason_code="no_role_model_output",
            detail="node has no role model call (unselected/waiting branch or deterministic runtime record)",
            kind="node", node_status=state.get("status"),
        )
        exclusions.append(exclusion)
        node_exclusions.append(exclusion)

    calls_by_role = Counter(str(call.get("role")) for call in receipt["calls"])
    rows_by_role = Counter(row["layer"] for row in rows)
    excl_calls_by_role = Counter(str(item.get("role")) for item in call_exclusions)
    invoked_events_by_role = Counter(
        event.get("role") for event in records if event.get("event") == "INVOKED")
    checks = []
    ok = True

    def add_check(layer: str, exported: int, expected: int, source: str) -> None:
        nonlocal ok
        matched = exported == expected
        if not matched:
            ok = False
        checks.append({"layer": layer, "exported": exported, "expected": expected,
                       "source": source, "matched": matched})

    for layer in LAYERS:
        add_check(layer, rows_by_role.get(layer, 0) + excl_calls_by_role.get(layer, 0),
                  calls_by_role.get(layer, 0), "receipt.calls")
        add_check(layer, rows_by_role.get(layer, 0) + excl_calls_by_role.get(layer, 0),
                  invoked_events_by_role.get(layer, 0), "recursive_events.INVOKED")
    round_counts = Counter()
    for item in round_items.values():
        round_counts[str(item.get("role"))] += 1
    round_exclusions = Counter()
    for item in call_exclusions:
        inv = str(item.get("invocation_id"))
        if round_items.get(inv) or round_items.get("l3-round:" + inv):
            round_exclusions[str(item.get("role"))] += 1
    for layer in ("L1", "L2", "L3"):
        add_check(layer,
                  rows_by_role.get(layer, 0) + round_exclusions.get(layer, 0),
                  round_counts.get(layer, 0), "node_round_items")
    l1_expected = len(l1_events) + len(l1_rejections)
    add_check("L1", rows_by_role.get("L1", 0), l1_expected,
              "l1_decomp_events+l1_decomp_rejections")
    add_check("L2", rows_by_role.get("L2", 0), len(l2_submissions), "l2_reason_submissions")
    add_check("L3", rows_by_role.get("L3", 0) + excl_calls_by_role.get("L3", 0),
              len(l3_works), "l3_comp_work")
    stored_step_ids = {int(step["step_id"]) for step in l0_steps}
    exported_step_ids = set()
    for row in rows:
        if row["layer"] == "L0":
            for ref in (row.get("l0") or {}).get("step_refs") or []:
                match = str(ref).rsplit(":", 1)[-1]
                if match.isdigit():
                    exported_step_ids.add(int(match))
    add_check("L0", len(exported_step_ids), len(stored_step_ids), "l0_rec_steps")
    if len(receipt["calls"]) != len(rows) + len(call_exclusions):
        ok = False
    return {
        "run_id": run_id, "task_id": task_id, "source_store": _store_label(root),
        "receipt": receipt, "receipt_digest": digest(receipt),
        "audit_rows": audit_rows, "rows": rows, "exclusions": exclusions,
        "call_exclusions": call_exclusions, "node_exclusions": node_exclusions,
        "source_inheritance": source_inheritance,
        "group_context": group_context,
        "policy_source_kind": policy_source,
        "decision_evidence": selection_decision_evidence,
        "reconciliation": {
            "ok": ok,
            "call_count": len(receipt["calls"]),
            "row_count": len(rows),
            "call_exclusion_count": len(call_exclusions),
            "node_exclusion_count": len(node_exclusions),
            "layer_counts": {layer: rows_by_role.get(layer, 0) for layer in LAYERS},
            "excluded_by_role": {layer: excl_calls_by_role.get(layer, 0) for layer in LAYERS},
            "checks": checks,
            "uninvoked_nodes": [item.get("node_id") for item in node_exclusions],
            "unexplained_orphans": 0 if ok else sum(
                0 if check["matched"] else abs(check["expected"] - check["exported"])
                for check in checks
            ),
        },
    }


def export_guarded_role_supervision(
    store_root: Path | str, destination: Path | str, *, run_id: str, task_id: str,
    export_scope: str | None = None, scope: str | None = None,
    lineage: LineageRegistry | LineageIndex | None = None,
    source_ref: str | None = None, family_ref: str | None = None,
    component_ref: str | None = None, language: str | None = None,
    forbidden_tokens: Mapping[str, Iterable[str]] | None = None,
) -> dict:
    """Export guarded role-supervision view rows under an explicit scope.

    ``formal_training`` is rejected while formal admission is closed.  The
    published package keeps audit rows and role-supervision rows as separate
    typed files and never overwrites an existing destination.
    """
    if export_scope is not None and scope is not None and export_scope != scope:
        raise ValueError("conflicting export scope arguments")
    if export_scope is None:
        export_scope = scope if scope is not None else ISOLATED_PREVIEW
    if export_scope not in (ISOLATED_PREVIEW, FORMAL_TRAINING):
        raise ValueError("unknown export scope")
    if export_scope == FORMAL_TRAINING:
        raise PermissionError("FORMAL_TRAINING_NOT_ADMITTED")
    built = build_guarded_role_view(
        store_root, run_id=run_id, task_id=task_id, lineage=lineage,
        source_ref=source_ref, family_ref=family_ref,
        component_ref=component_ref, language=language,
    )
    rows = built["rows"]
    if not built["reconciliation"]["ok"]:
        raise ValueError("guarded role view reconciliation failed")
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"export destination already exists: {destination}")
    rows_text = "".join(canonical(row) + "\n" for row in rows)
    exclusions_text = "".join(canonical(item) + "\n" for item in built["exclusions"])
    receipt_text = canonical(built["receipt"]) + "\n"
    audit_text = "".join(canonical(row) + "\n" for row in built["audit_rows"])
    if forbidden_tokens is None:
        leak = {"status": "NOT_RUN", "checked_rows": 0, "checked_tokens": 0,
                "matches": [], "skip_output_layers": []}
    else:
        leak = leak_scan(rows, forbidden_tokens, skip_output_layers=())
        if leak["status"] == "FAIL":
            raise ValueError("guarded role view failed the leak scan")
    layer_counts = {layer: 0 for layer in LAYERS}
    label_counts: dict[str, int] = {}
    for row in rows:
        layer_counts[row["layer"]] += 1
        label = row["outcome"]["label"]
        label_counts[label] = label_counts.get(label, 0) + 1
    files = {
        "rows.jsonl": hashlib.sha256(rows_text.encode("utf-8")).hexdigest(),
        "exclusions.jsonl": hashlib.sha256(exclusions_text.encode("utf-8")).hexdigest(),
        "audit-receipt.jsonl": hashlib.sha256(receipt_text.encode("utf-8")).hexdigest(),
        "audit-rows.jsonl": hashlib.sha256(audit_text.encode("utf-8")).hexdigest(),
    }
    manifest = {
        "schema": GUARDED_ROLE_EXPORT_SCHEMA,
        "schema_version": GUARDED_ROLE_EXPORT_SCHEMA,
        "generated_by": "data_factory.node_export",
        "offline_only": True,
        "export_scope": ISOLATED_PREVIEW,
        "formal_admission": {"status": "not_admitted"},
        "formal_training_admitted": False,
        "scope_separation": {"isolated_preview": True, "formal_training": False},
        **BOUNDARY,
        "run_id": run_id, "task_id": task_id, "source_store": built["source_store"],
        "receipt_digest": built["receipt_digest"],
        "role_row_schema": GUARDED_ROLE_VIEW_SCHEMA,
        "role_row_schema_version": SCHEMA_VERSION,
        "audit_row_schema": GUARDED_ROW_SCHEMA,
        "row_count": len(rows),
        "exclusion_count": len(built["exclusions"]),
        "call_count": built["reconciliation"]["call_count"],
        "layer_counts": layer_counts,
        "label_counts": dict(sorted(label_counts.items())),
        "groups": group_plan(rows),
        "lineage": {
            "component_id": built["group_context"].get("component_id"),
            "group_id": built["group_context"].get("group_id"),
            "basis_complete": bool(built["group_context"].get("basis_complete")),
            "split": built["group_context"].get("split"),
            "registered": bool(built["group_context"].get("registered")),
            "lineage_refs": built["group_context"].get("lineage_refs") or [],
        },
        "reconciliation": built["reconciliation"],
        "leak_check": leak,
        "files": files,
        "decision_evidence": built.get("decision_evidence") or [],
        "decision_evidence_counts": {
            owner: sum(1 for item in (built.get("decision_evidence") or [])
                       if item.get("decision_owner") == owner)
            for owner in ("runtime", "L1", "L2")
        },
        "audit_rows_are_not_training_rows": True,
        "consumable": leak.get("status") == "PASS",
        **({"non_consumable_reason": "leak_check_not_run"}
           if leak.get("status") != "PASS" else {}),
    }
    manifest["bundle_id"] = digest(manifest)
    directory = Path(destination)
    directory.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".guarded-role-export-", dir=directory.parent))
    try:
        (temp / "rows.jsonl").write_text(rows_text, encoding="utf-8")
        (temp / "exclusions.jsonl").write_text(exclusions_text, encoding="utf-8")
        (temp / "audit-receipt.jsonl").write_text(receipt_text, encoding="utf-8")
        (temp / "audit-rows.jsonl").write_text(audit_text, encoding="utf-8")
        (temp / "manifest.json").write_text(canonical(manifest) + "\n", encoding="utf-8")
        if directory.exists() or directory.is_symlink():
            raise FileExistsError(f"export destination already exists: {directory}")
        os.rename(temp, directory)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return manifest


def consume_guarded_role_supervision(
    destination: Path | str, *, scope: str = ISOLATED_PREVIEW,
    reviewed_digests: Iterable[str] = (),
    lineage: LineageRegistry | LineageIndex | None = None,
    store_root: Path | str | None = None,
    forbidden_tokens: Mapping[str, Iterable[str]] | None = None,
) -> dict:
    """Read a guarded role-supervision package back without mutating it.

    Package hashes, manifest cross-consistency and Store reconstruction are
    verified before consumption; an audit row never becomes a role row because
    only rows.jsonl is consumed and validate_node_row keeps audit rows
    explicitly non-training.  Packages without a PASS leak check fail closed.
    """
    directory = Path(destination)
    manifest = parse((directory / "manifest.json").read_text(encoding="utf-8"))
    if (manifest.get("schema") != GUARDED_ROLE_EXPORT_SCHEMA
            or manifest.get("schema_version") != GUARDED_ROLE_EXPORT_SCHEMA):
        raise ValueError("guarded role export schema mismatch")
    if (manifest.get("generated_by") != "data_factory.node_export"
            or manifest.get("offline_only") is not True):
        raise ValueError("guarded role export generator or offline flag mismatch")
    if manifest.get("export_scope") != ISOLATED_PREVIEW:
        raise ValueError("guarded role export is not isolated_preview")
    if manifest.get("formal_admission") != {"status": "not_admitted"}:
        raise ValueError("guarded role export formal admission is not closed")
    if (manifest.get("formal_training_admitted") is not False
            or manifest.get("scope_separation") != {
                "isolated_preview": True, "formal_training": False}):
        raise ValueError("guarded role export formal boundary mismatch")
    for flag in ("training_eligible", "production_enabled", "formal_export"):
        if manifest.get(flag) is not False:
            raise ValueError(f"guarded role export boundary violation: {flag}")
    if manifest.get("audit_rows_are_not_training_rows") is not True:
        raise ValueError("guarded role export audit row marker mismatch")
    if manifest.get("role_row_schema") != GUARDED_ROLE_VIEW_SCHEMA:
        raise ValueError("guarded role export row schema mismatch")
    if manifest.get("role_row_schema_version") != SCHEMA_VERSION:
        raise ValueError("guarded role export row schema version mismatch")
    if manifest.get("audit_row_schema") != GUARDED_ROW_SCHEMA:
        raise ValueError("guarded role export audit row schema mismatch")
    if manifest.get("consumable") is False:
        raise ValueError("guarded role export is explicitly non-consumable")
    if "consumable" in manifest and manifest.get("consumable") is not True:
        raise ValueError("guarded role export consumable flag is invalid")
    leak = manifest.get("leak_check")
    if not isinstance(leak, dict) or leak.get("status") != "PASS":
        raise ValueError("guarded role export leak_check is not PASS")
    if leak.get("matches") != [] or leak.get("skip_output_layers") != []:
        raise ValueError("guarded role export leak_check evidence mismatch")
    if type(leak.get("checked_rows")) is not int or type(leak.get("checked_tokens")) is not int:
        raise ValueError("guarded role export leak_check counters missing")
    bundle_body = {key: value for key, value in manifest.items() if key != "bundle_id"}
    if manifest.get("bundle_id") != digest(bundle_body):
        raise ValueError("guarded role export bundle_id mismatch")
    files = manifest.get("files")
    expected_files = ("rows.jsonl", "exclusions.jsonl", "audit-receipt.jsonl", "audit-rows.jsonl")
    if not isinstance(files, dict) or set(files) != set(expected_files):
        raise ValueError("guarded role export file manifest mismatch")
    file_texts = {}
    for name in expected_files:
        text = (directory / name).read_text(encoding="utf-8")
        file_texts[name] = text
        if hash_sha256(text) != files.get(name):
            raise ValueError(f"guarded role export file digest mismatch: {name}")
    rows = [parse(line) for line in file_texts["rows.jsonl"].splitlines() if line.strip()]
    exclusions = [parse(line) for line in file_texts["exclusions.jsonl"].splitlines() if line.strip()]
    audit_rows = [parse(line) for line in file_texts["audit-rows.jsonl"].splitlines() if line.strip()]
    receipt = parse(file_texts["audit-receipt.jsonl"].strip())
    if manifest.get("row_count") != len(rows) or manifest.get("exclusion_count") != len(exclusions):
        raise ValueError("guarded role export row count mismatch")
    if leak.get("checked_rows") != len(rows):
        raise ValueError("guarded role export leak_check row count mismatch")
    if digest(receipt) != manifest.get("receipt_digest"):
        raise ValueError("guarded role export receipt digest mismatch")
    if not all(validate_node_row(row) == ["guarded_audit_not_training_row"] for row in audit_rows):
        raise ValueError("guarded audit rows changed type")
    for index, row in enumerate(rows):
        errors = validate_node_row(row)
        if errors:
            raise ValueError(f"guarded role row {index} invalid: {errors}")
        if (row.get("run_id") != manifest.get("run_id")
                or row.get("root_task_id") != manifest.get("task_id")):
            raise ValueError("guarded role row identity differs from manifest")
    if group_plan(rows) != manifest.get("groups"):
        raise ValueError("guarded role export groups mismatch")
    layer_counts = {layer: 0 for layer in LAYERS}
    label_counts: dict[str, int] = {}
    for row in rows:
        layer_counts[row["layer"]] += 1
        label = row["outcome"]["label"]
        label_counts[label] = label_counts.get(label, 0) + 1
    if manifest.get("layer_counts") != layer_counts:
        raise ValueError("guarded role export layer counts mismatch")
    if manifest.get("label_counts") != dict(sorted(label_counts.items())):
        raise ValueError("guarded role export label counts mismatch")
    calls = receipt.get("calls")
    if not isinstance(calls, list):
        raise ValueError("guarded role export receipt calls missing")
    if manifest.get("call_count") != len(calls):
        raise ValueError("guarded role export call count mismatch")
    reconciliation = manifest.get("reconciliation")
    if not isinstance(reconciliation, dict) or reconciliation.get("ok") is not True:
        raise ValueError("guarded role export reconciliation is not ok")
    if (reconciliation.get("call_count") != len(calls)
            or reconciliation.get("row_count") != len(rows)
            or reconciliation.get("layer_counts") != layer_counts
            or reconciliation.get("unexplained_orphans") != 0):
        raise ValueError("guarded role export reconciliation cross-check failed")
    checks = reconciliation.get("checks")
    if not isinstance(checks, list) or not checks or not all(
            isinstance(item, dict) and item.get("matched") is True for item in checks):
        raise ValueError("guarded role export reconciliation check failed")
    lineage_block = manifest.get("lineage")
    if not isinstance(lineage_block, dict):
        raise ValueError("guarded role export lineage block missing")
    expected_split = (lineage_block.get("split")
                      if lineage_block.get("split") in LINEAGE_SPLITS
                      else split_for_group(lineage_block.get("group_id")))
    for row in rows:
        if (row.get("group_id") != lineage_block.get("group_id")
                or row.get("group_split") != expected_split
                or sorted(row.get("lineage_refs") or []) != sorted(
                    lineage_block.get("lineage_refs") or [])
                or (row.get("group_basis") or {}).get("group_id") != lineage_block.get("group_id")):
            raise ValueError("guarded role export lineage differs from manifest")
        if lineage_block.get("split") in LINEAGE_SPLITS and (
                row.get("group_basis") or {}).get("split") != lineage_block.get("split"):
            raise ValueError("guarded role export group split differs from manifest")
    decision_evidence = manifest.get("decision_evidence")
    if decision_evidence is not None:
        if not isinstance(decision_evidence, list):
            raise ValueError("guarded role export decision evidence is invalid")
        for entry in decision_evidence:
            if not isinstance(entry, dict):
                raise ValueError("guarded role export decision evidence entry invalid")
            owner = entry.get("decision_owner")
            if (owner not in ("runtime", "L1", "L2")
                    or entry.get("decided_by") != owner
                    or entry.get("role_supervision_row") is not False
                    or entry.get("training_supervision") is not False
                    or any(entry.get(flag) is not False for flag in BOUNDARY)
                    or not isinstance(entry.get("credential_ref"), str)
                    or not isinstance(entry.get("selected_node_id"), str)
                    or entry.get("selected_node_id") in (entry.get("unselected_node_ids") or [])
                    or entry.get("policy_version") != or_selection.SELECTION_POLICY_VERSION):
                raise ValueError("guarded role export decision evidence attribution invalid")
        expected_counts = {
            owner: sum(1 for item in decision_evidence
                       if item.get("decision_owner") == owner)
            for owner in ("runtime", "L1", "L2")
        }
        if manifest.get("decision_evidence_counts") != expected_counts:
            raise ValueError("guarded role export decision evidence counts mismatch")
    replayed = None
    if store_root is not None:
        replayed = build_guarded_role_view(
            store_root, run_id=manifest["run_id"], task_id=manifest["task_id"],
            lineage=lineage,
        )
        if canonical(replayed["rows"]) != canonical(rows):
            raise ValueError("guarded role export differs from read-only Store")
        if canonical(replayed["exclusions"]) != canonical(exclusions):
            raise ValueError("guarded role export exclusions differ from read-only Store")
        if digest(replayed["receipt"]) != manifest.get("receipt_digest"):
            raise ValueError("guarded role export receipt differs from Store")
        if canonical(replayed["reconciliation"]) != canonical(reconciliation):
            raise ValueError("guarded role export reconciliation differs from Store")
        if decision_evidence is not None and canonical(
                replayed.get("decision_evidence") or []) != canonical(decision_evidence):
            raise ValueError("guarded role export decision evidence differs from Store")
    if forbidden_tokens is not None:
        leak = leak_scan(rows, forbidden_tokens, skip_output_layers=())
        if leak["status"] != "PASS":
            raise ValueError("guarded role export failed the leak scan")
    consumption = consume_rows(
        rows, scope=scope, reviewed_digests=reviewed_digests, lineage=lineage,
    )
    return {
        "schema": "minari.guarded-role-readback/1",
        "run_id": manifest.get("run_id"), "task_id": manifest.get("task_id"),
        "export_scope": ISOLATED_PREVIEW, "requested_scope": scope,
        "row_count": len(rows), "exclusion_count": len(exclusions),
        "audit_row_count": len(audit_rows),
        "audit_rows_rejected_as_training": True,
        "receipt_digest": manifest.get("receipt_digest"),
        "manifest_digest": digest(manifest),
        "files_verified": True,
        "leak_check": leak,
        "store_replayed": replayed is not None,
        "consumption": consumption,
        "positive_count": consumption["positive_count"],
        "training_positive_count": 0,
        "training_negative_count": 0,
        "review_only": True,
        **BOUNDARY,
    }


def hash_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def export_node_views(store_roots: Sequence[Path | str], destination: Path | str,
                      *, forbidden_tokens: Mapping[str, Iterable[str]] | None = None,
                      lineage: LineageIndex | None = None) -> dict:
    if not store_roots:
        raise ValueError("at least one store root is required")
    rows = build_rows(store_roots)
    for index, row in enumerate(rows):
        errors = validate_node_row(row)
        if errors:
            raise ValueError(f"node export row {index} failed validation: {errors}")
    if lineage is not None:
        lineage_errors = lineage.row_errors(rows)
        if lineage_errors:
            raise ValueError(f"node export failed lineage checks: {lineage_errors}")
    directory = Path(destination)
    if directory.exists() or directory.is_symlink():
        raise FileExistsError(f"export destination already exists: {directory}")
    nodes_text = "".join(canonical(row) + "\n" for row in rows)
    files = {
        "nodes.jsonl": hashlib.sha256(nodes_text.encode("utf-8")).hexdigest(),
    }
    layer_counts = {layer: 0 for layer in LAYERS}
    label_counts: dict[str, int] = {}
    for row in rows:
        layer_counts[row["layer"]] = layer_counts.get(row["layer"], 0) + 1
        label = row["outcome"]["label"]
        label_counts[label] = label_counts.get(label, 0) + 1
    source_stores = []
    for store_root in store_roots:
        with _StoreReader(store_root) as reader:
            source_stores.append({
                "run_id": reader.run_id,
                "store_root": reader.label,
                "index_sha256": hashlib.sha256(
                    (reader.root / "index.sqlite").read_bytes()).hexdigest(),
                "task_outcomes": dict(sorted(reader.task_outcomes.items())),
                "readonly": True,
            })
    reconciliation = reconcile_with_store(store_roots, rows)
    manifest = {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "generated_by": "data_factory.node_export",
        "offline_only": True,
        "isolation": "rd10_per_node_isolated_export",
        "formal_admission": "not_performed",
        "formal_training_admitted": False,
        "scope_separation": {"isolated_preview": True, "formal_training": False},
        "export_scope": ISOLATED_PREVIEW,
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
        "source_stores": source_stores,
        "row_count": len(rows),
        "layer_counts": layer_counts,
        "label_counts": dict(sorted(label_counts.items())),
        "groups": group_plan(rows),
        "reconciliation": reconciliation,
        "files": files,
    }
    if not reconciliation["ok"]:
        raise ValueError("node export failed store reconciliation")
    if forbidden_tokens is None:
        leak = {
            "status": "NOT_RUN",
            "checked_rows": 0,
            "checked_tokens": 0,
            "matches": [],
            "skip_output_layers": ["L3"],
            "note": "no explicit forbidden token map was supplied",
        }
    else:
        leak = leak_scan(rows, forbidden_tokens, skip_output_layers=("L3",))
        manifest_matches = _manifest_leak_matches(manifest, forbidden_tokens)
        if manifest_matches:
            leak["matches"] = list(leak["matches"]) + manifest_matches
            leak["status"] = "FAIL"
    if leak["status"] == "FAIL":
        raise ValueError("node export failed the leak scan")
    manifest["leak_check"] = leak
    directory.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".node-export-", dir=directory.parent))
    try:
        (temp / "nodes.jsonl").write_text(nodes_text, encoding="utf-8")
        (temp / "manifest.json").write_text(canonical(manifest) + "\n", encoding="utf-8")
        if directory.exists() or directory.is_symlink():
            raise FileExistsError(f"export destination already exists: {directory}")
        os.rename(temp, directory)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return manifest


class NodeTrainingConsumer:
    """Reference reader for RD-10 packages under an explicit consumer scope."""

    def __init__(self, directory: Path | str, *,
                 forbidden_tokens: Mapping[str, Iterable[str]] | None = None,
                 store_roots: Sequence[Path | str] | None = None,
                 scope: str = ISOLATED_PREVIEW, reviewed_digests: Iterable[str] = (),
                 lineage: LineageIndex | None = None):
        self.directory = Path(directory)
        self.manifest = parse((self.directory / "manifest.json").read_text(encoding="utf-8"))
        raw_text = (self.directory / "nodes.jsonl").read_text(encoding="utf-8")
        self.file_digest = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        self._rows = [parse(line) for line in raw_text.split("\n") if line.strip()]
        try:
            self.groups = group_plan(self._rows)
        except (KeyError, TypeError, ValueError, AttributeError):
            self.groups = None
        self.errors = self._validate()
        self.evidence = self.reconciliation = self.leak = None
        if not self.errors and store_roots:
            self.evidence = verify_evidence(self._rows, store_roots)
            self.reconciliation = reconcile_with_store(store_roots, self._rows)
        if not self.errors and forbidden_tokens is not None:
            self.leak = leak_scan(self._rows, forbidden_tokens)
        if self.evidence is not None and not self.evidence["ok"]:
            self.errors.append("evidence_verification_failed")
        if self.reconciliation is not None and not self.reconciliation["ok"]:
            self.errors.append("reconciliation_failed")
        if self.leak is not None and self.leak["status"] != "PASS":
            self.errors.append("leak_check_failed")
        self.errors = sorted(set(self.errors))
        self._consumption = consume_rows(
            self._rows, scope=scope, reviewed_digests=reviewed_digests if not self.errors else (),
            lineage=lineage,
        )
        self.validation = {
            "ok": not self.errors,
            "errors": self.errors,
            "row_count": len(self._rows),
            "layer_counts": self._layer_counts(),
            "duplicate_export_ids": self._duplicate_ids(),
        }

    def _layer_counts(self) -> dict:
        counts = {layer: 0 for layer in LAYERS}
        for row in self._rows:
            if isinstance(row, dict) and row.get("layer") in LAYERS:
                counts[row["layer"]] += 1
        return counts

    def _duplicate_ids(self) -> list:
        seen, duplicates = set(), set()
        for row in self._rows:
            eid = row.get("export_id") if isinstance(row, dict) else None
            if not isinstance(eid, str):
                continue
            if eid in seen:
                duplicates.add(eid)
            seen.add(eid)
        return sorted(duplicates)

    def _validate(self) -> list:
        errors: list[str] = []
        if self.manifest.get("schema_version") != EXPORT_SCHEMA_VERSION:
            errors.append("manifest_schema_version")
        if (self.manifest.get("export_scope") != ISOLATED_PREVIEW
                or self.manifest.get("formal_admission") != "not_performed"
                or self.manifest.get("formal_training_admitted") is not False
                or self.manifest.get("scope_separation") != {
                    "isolated_preview": True, "formal_training": False,
                }):
            errors.append("manifest_scope")
        if self.manifest.get("offline_only") is not True:
            errors.append("manifest_not_offline_only")
        for flag in ("training_eligible", "production_enabled", "formal_export"):
            if self.manifest.get(flag) is not False:
                errors.append(f"manifest_boundary:{flag}")
        expected_digest = (self.manifest.get("files") or {}).get("nodes.jsonl")
        if expected_digest != self.file_digest:
            errors.append("nodes_jsonl_digest_mismatch")
        leak = self.manifest.get("leak_check")
        if not isinstance(leak, dict) or leak.get("status") == "FAIL":
            errors.append("leak_check_failed")
        reconciliation = self.manifest.get("reconciliation")
        if not isinstance(reconciliation, dict) or reconciliation.get("ok") is not True:
            errors.append("reconciliation_failed")
        if self.manifest.get("row_count") != len(self._rows):
            errors.append("row_count_mismatch")
        if self.manifest.get("layer_counts") != self._layer_counts():
            errors.append("layer_counts_mismatch")
        if self.groups is None or self.manifest.get("groups") != self.groups:
            errors.append("manifest_groups_mismatch")
        if self._duplicate_ids():
            errors.append("duplicate_export_id")
        for index, row in enumerate(self._rows):
            row_errors = validate_node_row(row)
            if row_errors:
                errors.append(f"row[{index}]:{','.join(row_errors)}")
        return errors

    @property
    def rows(self) -> list[dict]:
        return deepcopy(self._consumption["review_rows"])

    @property
    def consumption(self) -> dict:
        return deepcopy(self._consumption)

    def by_group(self) -> dict:
        result: dict[str, list[dict]] = {}
        for row in self.rows:
            result.setdefault(row["group_id"], []).append(row)
        return result

    def select_split(self, split: str) -> list[dict]:
        if split not in ("train", "validation", "test"):
            raise ValueError("unknown split")
        return [row for row in self.rows if row["group_split"] == split]

    def positive_examples(self, *, split: str | None = None) -> list[dict]:
        if not self.validation["ok"]:
            return []
        rows = deepcopy(self._consumption["positive_rows"])
        if split is not None:
            rows = [row for row in rows if row["group_split"] == split]
        return rows

    def report(self) -> dict:
        return {
            "row_count": len(self._rows),
            "layer_counts": self._layer_counts(),
            "schema_valid": not self.errors,
            "schema_errors": list(self.errors),
            "positive_count": self._consumption["positive_count"],
            "positive_by_layer": dict(self._consumption["positive_by_layer"]),
            "excluded_count": self._consumption["excluded_count"],
            "excluded_reason_counts": dict(self._consumption["excluded_reason_counts"]),
            "group_count": len(self.groups or {}),
            "scope": self._consumption["scope"],
            "training_positive_count": self._consumption["training_positive_count"],
            "training_negative_count": self._consumption["training_negative_count"],
            "evidence_verification": self.evidence,
            "reconciliation_ok": (
                None if self.reconciliation is None else self.reconciliation["ok"]
            ),
            "leak_check": self.leak,
            "boundary": dict(BOUNDARY),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export RD-10 per-node isolated training views from RD-09 stores.")
    parser.add_argument("--store-root", action="append", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args(argv)
    manifest = export_node_views(args.store_root, args.destination)
    print(canonical({
        "schema_version": manifest["schema_version"],
        "row_count": manifest["row_count"],
        "layer_counts": manifest["layer_counts"],
        "label_counts": manifest["label_counts"],
        "reconciliation_ok": manifest["reconciliation"]["ok"],
        **BOUNDARY,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
