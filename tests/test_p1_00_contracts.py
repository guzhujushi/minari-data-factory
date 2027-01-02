"""P1-00 shared interface freeze and consumption-contract vectors.

The tests replay the frozen B.1-B.6 legal inputs and adjacent negative branches,
exercise the NE:D-14 source registry and verifier mutation controls, and keep
all evidence at development scope.  P5-01 still owns production A6
build/verify/consume and Runtime/Store/Lineage integration.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from data_factory import node_export
from data_factory import rd09_trial, role_schema
from data_factory.common.schema import canonical, digest, parse
from data_factory.common.storage import Store
from data_factory.lineage_registry import GROUP_BASIS_VERSION
from jsonschema import Draft202012Validator, ValidationError

from tests import p1_00_contract_oracle as oracle


ROOT = Path(__file__).resolve().parents[1]
VECTOR_PATH = ROOT / "docs" / "research" / "P1_00_CONTRACT_VECTORS_20270102.json"


def _masked_segments():
    return list(node_export.A6_MASKED_SEGMENTS)


def _loss_policy():
    return {
        "policy_version": "rd10-isolated-loss-1",
        "system_masked": True,
        "special_tokens_masked": True,
        "masked_segments": _masked_segments(),
        "supervised_segments": [],
        "loss_applicable": False,
    }


def _group_basis():
    return {
        "basis_version": GROUP_BASIS_VERSION,
        "anchors": [
            {"kind": "task_origin", "ref": "task-origin:1", "snapshot_ref": "snap:1",
             "evidence_ref": "evidence:origin:1"},
            {"kind": "source_item", "ref": "repo:demo@abc", "evidence_ref": "evidence:source:1"},
            {"kind": "family", "ref": "family:1", "evidence_ref": "evidence:family:1"},
        ],
        "lineage_edges": [],
        "basis_complete": True,
        "languages": ["Python"],
    }


def _source_inheritance():
    return {
        "status": "verified",
        "inheritance_ref": "inheritance:1",
        "source_refs": ["src:repo:demo@abc"],
        "permission_ref": "permission:audit-read:1",
        "source_metadata": [{
            "source_ref": "src:repo:demo@abc",
            "source_kind": "repository",
            "source_snapshot_ref": "snap:repo:abc",
            "license_status": "recorded",
            "license": "MIT",
            "permissions": ["analysis", "audit_read"],
            "contamination_status": "clear",
            "contamination_ref": "contamination:clear:1",
            "training_prohibited": False,
            "reserved_set_refs": [],
        }],
        "reserved_set_refs": [],
        "effective_gate": {
            "audit_read_allowed": True,
            "formal_training_allowed": False,
            "reason_codes": ["formal_training_closed"],
        },
    }


def _audit(input_value, output_value):
    entry = next(item for item in node_export.a6_version_registry()
                 if item["registry_entry"] == "a6-node-export")
    return {
        "request_ref": "request:artifact:1",
        "response_ref": "response:artifact:1",
        "request_digest": digest(input_value),
        "response_digest": digest(output_value),
        "source_registry_entry": "a6-node-export",
        "source_registry_version": node_export.A6_SOURCE_REGISTRY_VERSION,
        "schema_digest": entry["schema_digest"],
        "permission_ref": "permission:audit-read:1",
        "release_receipt_ref": "release:audit-only:1",
        "license_ref": "license:MIT",
        "oracle_ref": "audit-only:oracle:1",
        "audit_ref": "audit:p1-00:1",
    }


def _base_row(*, role="L2", row_kind="l2_bind", round_no=1, attempt=1,
              action_ref="action:l2:1", candidate_id="candidate:l2:1"):
    basis = _group_basis()
    visible_l2 = {
        "goal": "compute a bounded value",
        "applicable_obligations": ["duty:1"],
        "boundary": {"reads": ["x"], "writes": []},
        "dependencies": {},
        "primitive_refs": [],
    }
    input_block = {
        "system": "synthetic system contract",
        "visible": copy.deepcopy(visible_l2),
        "tools": [],
    }
    output_block = {"raw": {"bind": {"value": 7}}}
    row = {
        "schema_version": node_export.A6_ROLE_ROW_SCHEMA,
        "record_kind": "row",
        "export_id": "a6row:placeholder",
        "bundle_id": "a6bundle:unbound",
        "run_id": "run:1",
        "source_store_id": "store:1",
        "root_task_id": "task:1",
        "node_id": "node:1",
        "graph_revision": 1,
        "node_version": 1,
        "work_item_id": "work:1",
        "role": role,
        "row_kind": row_kind,
        "round": round_no,
        "attempt": attempt,
        "invocation_id": "invocation:1",
        "call_id": "call:1",
        "candidate_id": candidate_id,
        "action_ref": action_ref,
        "group_id": node_export.a6_group_id(basis),
        "group_split": "train",
        "group_basis": basis,
        "source_inheritance": _source_inheritance(),
        "input": input_block,
        "output": output_block,
        "validator": {
            "kind": "l2_independent_checks",
            "verdict": "PASS",
            "evidence_refs": ["check:l2:1"],
        },
        "validator_refs": ["validator:l2:1"],
        "evidence_refs": ["evidence:l2:1"],
        "origin_class": "autonomous_model",
        "supervision": {"eligible": True, "target": "output.raw"},
        "loss_policy": _loss_policy(),
        "outcome": {
            "label": "positive_candidate",
            "positive_candidate": True,
            "reason_codes": [],
            "scope": "role_action",
            "task_outcome": "PASS",
        },
        "audit": _audit(input_block, output_block["raw"]),
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
        "l2": {
            "projection_ref": "projection:1",
            "contract_ref": "contract:1",
            "projection_digest": digest(visible_l2),
            "projection_mode": "non_recursive",
        },
    }
    row["export_id"] = node_export.a6_export_id(row)
    return row


def _l2_row():
    return _base_row()


def _l2_round_two_row():
    row = _base_row(round_no=2, action_ref="action:l2:2", candidate_id="candidate:l2:2")
    row["feedback"] = {
        "predecessor_ref": "action:l2:1",
        "change_kind": "independent_failure",
        "change_ref": "check:l2:1",
        "feedback_ref": "check:l2:1",
    }
    row["validator_refs"] = ["validator:l2:2"]
    row["validator"]["evidence_refs"] = ["check:l2:2"]
    row["evidence_refs"] = ["evidence:l2:2"]
    row["audit"] = _audit(row["input"], row["output"]["raw"])
    row["export_id"] = node_export.a6_export_id(row)
    return row


def _l3_row(*, reimplementation=False):
    row = _base_row(role="L3", row_kind="l3_implement", action_ref="action:l3:1",
                    candidate_id="candidate:l3:1")
    del row["l2"]
    visible = {
        "goal": "implement the local function",
        "behavior": {"kind": "pure_transform", "value": 7},
        "boundary": {"reads": ["x"], "writes": ["y"]},
        "artifact_kind": "python_function",
        "dependencies": {},
        "local_checks": [{"name": "public_case", "check_ref": "check:public:1"}],
    }
    row["input"] = {
        "system": "synthetic implementation contract",
        "visible": visible,
        "tools": [],
    }
    row["output"] = {"raw": {"implement": "def f(x):\\n    return x + 1"}}
    row["validator"] = {
        "kind": "l3_independent_local_checks",
        "verdict": "PASS",
        "evidence_refs": ["check:l3:1"],
    }
    row["validator_refs"] = ["validator:l3:1"]
    row["evidence_refs"] = ["evidence:l3:1"]
    row["l3"] = {
        "implementation_order_ref": "order:1",
        "behavior_ref": "behavior:1",
        "artifact_kind": "python_function",
        "authority_ref": "authority:l3:1",
        "read_scope": ["x"],
        "write_scope": ["y"],
        "candidate_ref": "candidate:l3:1",
        "patch_refs": ["patch:1"],
    }
    if reimplementation:
        row["round"] = 2
        row["action_ref"] = "action:l3:2"
        row["candidate_id"] = "candidate:l3:2"
        row["feedback"] = {
            "predecessor_ref": "action:l3:1",
            "change_kind": "independent_failure",
            "change_ref": "validator:l3:failed",
            "feedback_ref": "validator:l3:failed",
        }
        row["l3"]["candidate_ref"] = "candidate:l3:2"
        row["l3"]["patch_refs"] = ["patch:2"]
        row["l3"]["revised_l2_ref"] = "validator:l2:latest"
        row["validator"]["evidence_refs"] = ["check:l3:2"]
        row["validator_refs"] = ["validator:l3:2"]
        row["evidence_refs"] = ["evidence:l3:2"]
    row["audit"] = _audit(row["input"], row["output"]["raw"])
    row["export_id"] = node_export.a6_export_id(row)
    return row


def _l1_row(*, direct=False, revision=False):
    row = _base_row(role="L1", row_kind="l1_direct" if direct else "l1_split",
                    round_no=2 if revision else 1,
                    action_ref="action:l1:2" if revision else "action:l1:1",
                    candidate_id="candidate:l1:2" if revision else "candidate:l1:1")
    del row["l2"]
    visible = {
        "requirements": "compute a bounded value",
        "constraints": ["stay in scope"],
        "scope": {"reads": ["x"], "writes": ["y"]},
        "inputs": {"x": "int"},
        "outputs": {"y": "int"},
        "obligations": {"duty:1": {"requirement": "return x+1", "mode": "AND"}},
    }
    if revision:
        visible = {
            "contract": {"goal": "revised local contract"},
            "feedback": {"predecessor_ref": "action:l1:1", "change_kind": "feedback"},
            "rollback_refs": ["action:l1:1"],
        }
        row["row_kind"] = "l1_revision"
        row["feedback"] = {
            "predecessor_ref": "action:l1:1",
            "change_kind": "feedback",
            "change_ref": "feedback:l1:1",
            "feedback_ref": "feedback:l1:1",
        }
    row["input"] = {
        "system": "synthetic decomposition contract",
        "visible": visible,
        "tools": [],
    }
    row["output"] = {"raw": {"split": {"child-a": {"goal": "bounded child"}}}}
    row["validator"] = {
        "kind": "l1_decomposition_admission",
        "verdict": "PASS",
        "evidence_refs": ["check:l1:1"],
    }
    row["validator_refs"] = ["validator:l1:1"]
    row["evidence_refs"] = ["evidence:l1:1"]
    row["l1"] = {
        "entry": "revision" if revision else "initial_root",
        "projection_ref": "projection:l1:1",
        "raw_decision_ref": "raw:l1:1",
        "decision_receipt_ref": "receipt:l1:1",
        "decision_status": "accepted",
    }
    if revision:
        row["l1"].update({
            "trigger_ref": "trigger:l1:revision",
            "graph_before_ref": "graph:rev1",
            "graph_after_ref": "graph:rev2",
            "graph_diff_ref": "diff:l1:1",
        })
    elif direct:
        row["l1"]["atomicity_ref"] = "atomicity:1"
    else:
        row["l1"].update({
            "graph_before_ref": "graph:rev1",
            "graph_after_ref": "graph:rev2",
            "graph_diff_ref": "diff:l1:1",
        })
    if not direct:
        row["supervision"] = {"eligible": False}
        row["outcome"] = {
            "label": "quarantine",
            "positive_candidate": False,
            "reason_codes": ["autonomous_decomposition_isolated"],
            "scope": "role_action",
            "task_outcome": "PASS",
        }
    row["audit"] = _audit(row["input"], row["output"]["raw"])
    row["export_id"] = node_export.a6_export_id(row)
    return row


def _l0_row():
    row = _base_row(role="L0", row_kind="l0_lookup", round_no=None, attempt=None,
                    action_ref="action:l0:1", candidate_id="candidate:l0:1")
    del row["l2"]
    row["null_reasons"] = {
        "round": "l0_role_has_no_round",
        "attempt": "l0_role_has_no_attempt",
    }
    visible = {
        "question": "Which value is declared by the project?",
        "requested_fact": "value",
        "lookup_status": "found",
        "observation": "value=7",
    }
    row["input"] = {
        "system": "synthetic L0 recovery contract",
        "visible": visible,
        "tools": [],
    }
    row["output"] = {"raw": {"lookup": {"tool": "repo_search", "query": {"fact": "value"}}}}
    row["validator"] = {
        "kind": "l0_recovery_trace",
        "verdict": "PASS",
        "evidence_refs": ["l0_rec_steps:1", "response:l0:1"],
        "request_id": "l0-request:1",
        "step_refs": ["l0_rec_steps:1"],
    }
    row["validator_refs"] = []
    row["evidence_refs"] = ["l0_rec_steps:1", "response:l0:1"]
    row["l0"] = {
        "request_id": "l0-request:1",
        "request_invocation_id": "invocation:l0:request:1",
        "action_seq": 1,
        "request_ref": "request:l0:1",
        "step_refs": ["l0_rec_steps:1"],
        "response_id": "l0-response:1",
        "response_ref": "response:l0:1",
        "wake_ref": "l0-wake:1",
    }
    row["audit"] = _audit(row["input"], row["output"]["raw"])
    row["export_id"] = node_export.a6_export_id(row)
    return row


def _exclusion(*, action_ref="action:excluded:1", reason_code="no_role_model_output"):
    basis = _group_basis()
    record = {
        "schema_version": node_export.A6_EXCLUSION_SCHEMA,
        "record_kind": "exclusion",
        "exclusion_id": "a6excl:placeholder",
        "bundle_id": "a6bundle:unbound",
        "run_id": "run:1",
        "source_store_id": "store:1",
        "root_task_id": "task:1",
        "role": "L2",
        "action_ref": action_ref,
        "group_basis": basis,
        "group_id": node_export.a6_group_id(basis),
        "group_split": "train",
        "source_inheritance": _source_inheritance(),
        "evidence_refs": ["evidence:exclusion:1"],
        "reason_code": reason_code,
        "action_origin": "deterministic_runtime",
        "detail": "no role model output was produced for this action",
        "missing_identity_reasons": {
            "node_id": "not_recorded", "graph_revision": "not_recorded",
            "node_version": "not_recorded", "work_item_id": "not_recorded",
            "invocation_id": "not_recorded", "call_id": "not_recorded",
            "candidate_id": "no_role_model_output", "round": "not_recorded",
            "attempt": "not_recorded",
        },
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
    }
    record["exclusion_id"] = node_export.a6_exclusion_id(record)
    return record


def _split_policy():
    return {
        "policy_version": node_export.A6_SPLIT_POLICY_VERSION,
        "seed": node_export.A6_SPLIT_SEED,
        "ratios": dict(node_export.A6_SPLIT_RATIOS),
        "min_groups_per_eval": node_export.A6_MIN_GROUPS_PER_EVAL,
        "assignment_method": "sticky_connected_component_hash_v1",
        "registry_version": "minari.lineage-registry/1",
        "status": "complete",
        "conflicts": [],
    }


def _make_bundle(rows, exclusions=(), *, leak_status="PASS", reconciliation_ok=True):
    rows = copy.deepcopy(list(rows))
    exclusions = copy.deepcopy(list(exclusions))
    rows.sort(key=lambda row: row["export_id"])
    exclusions.sort(key=lambda record: record["exclusion_id"])
    registry_entry = next(item for item in node_export.a6_version_registry()
                          if item["registry_entry"] == "a6-node-export")
    manifest = {
        "schema_version": node_export.A6_BUNDLE_SCHEMA,
        "bundle_id": "a6bundle:placeholder",
        "generated_by": "tests.p1_00_contracts",
        "generator_version": "1.0",
        "export_scope": "isolated_preview",
        "formal_admission": {"status": "not_admitted"},
        "source_stores": [{
            "run_id": "run:1",
            "store_id": "store:1",
            "snapshot_digest": digest({"repository": "demo", "commit": "abc"}),
            "read_only": True,
            "source_schema_version": registry_entry["source_version"],
            "registry_entry": "a6-node-export",
        }],
        "row_count": len(rows),
        "exclusion_count": len(exclusions),
        "layer_counts": {layer: sum(row["role"] == layer for row in rows)
                         for layer in ("L0", "L1", "L2", "L3")},
        "label_counts": {},
        "groups": [],
        "split_policy": _split_policy(),
        "reconciliation": {},
        "leak_check": {},
        "files": {},
        "registry_snapshot": {
            "registry_version": node_export.A6_SOURCE_REGISTRY_VERSION,
            "registry_digest": node_export.a6_version_registry_digest(),
        },
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
    }
    bundle_id = node_export.a6_bundle_id(manifest, rows, exclusions)
    manifest["bundle_id"] = bundle_id
    for row in rows:
        row["bundle_id"] = bundle_id
        row["export_id"] = node_export.a6_export_id(row)
    for record in exclusions:
        record["bundle_id"] = bundle_id
        record["exclusion_id"] = node_export.a6_exclusion_id(record)
    rows.sort(key=lambda row: row["export_id"])
    exclusions.sort(key=lambda record: record["exclusion_id"])

    labels = {}
    for row in rows:
        label = row["outcome"]["label"]
        labels[label] = labels.get(label, 0) + 1
    manifest["label_counts"] = dict(sorted(labels.items()))
    manifest["layer_counts"] = {layer: sum(row["role"] == layer for row in rows)
                                for layer in ("L0", "L1", "L2", "L3")}
    manifest["groups"] = oracle.expected_a6_groups(rows, exclusions)
    total = len(rows) + len(exclusions)
    rows_text = "".join(canonical(row) + "\n" for row in rows)
    exclusions_text = "".join(canonical(item) + "\n" for item in exclusions)
    manifest["files"] = {
        "rows.jsonl": {
            "sha256": hashlib.sha256(rows_text.encode("utf-8")).hexdigest(),
            "bytes": len(rows_text.encode("utf-8")),
        },
        "exclusions.jsonl": {
            "sha256": hashlib.sha256(exclusions_text.encode("utf-8")).hexdigest(),
            "bytes": len(exclusions_text.encode("utf-8")),
        },
    }
    leak = {
        "status": leak_status,
        "checked_records": total if leak_status == "PASS" else 0,
        "evidence_digest": digest({"leak_scan": leak_status, "records": total}),
        "matches": [],
    }
    manifest["leak_check"] = leak
    checks = [
        {"run": "run:1", "table": "role_calls", "expected": total,
         "retained": len(rows), "exclusion": len(exclusions), "matched": True,
         "missing_refs": [], "extra_refs": []},
        {"run": "run:1", "table": "rows.jsonl", "expected": len(rows),
         "retained": len(rows), "exclusion": 0, "matched": True,
         "missing_refs": [], "extra_refs": []},
    ]
    orphans = {
        "total": 0,
        "unbacked_export_records": 0,
        "unaccounted_store_actions": 0,
        "orphan_l0_steps": 0,
        "orphan_l1_feedback": 0,
        "orphan_l3_flows": 0,
        "missing_expected_records": 0,
        "duplicate_action_identities": 0,
        "version_or_identity_mismatches": 0,
    }
    if not reconciliation_ok:
        orphans["total"] = 1
        orphans["unaccounted_store_actions"] = 1
    recon_ok = (
        leak_status == "PASS" and reconciliation_ok and orphans["total"] == 0
    )
    manifest["reconciliation"] = {
        "ok": recon_ok,
        "denominators_by_run": {
            "run:1": {"role_calls": total, "rows.jsonl": len(rows)},
        },
        "checks": checks,
        "unexplained_orphans": orphans,
        "extra_run_ids_in_export": [],
        "unverified_links": 0,
        "leak_check": leak_status,
    }
    return manifest, rows, exclusions


def _snapshot(revision="rev1"):
    return {
        "repository_id": "repo:1",
        "revision_id": revision,
        "tree_digest": digest({"tree": revision}),
        "parents": ["rev0"] if revision != "rev0" else [],
        "authority_ref": "authority:repo:1",
    }


def _session_fixture():
    snapshot = _snapshot("rev0")
    session = {
        "schema_version": node_export.SHARED_INTERFACE_VERSIONS["session"],
        "session_id": "session:issued:1",
        "repository_id": "repo:1",
        "workspace_binding_ref": "workspace:1",
        "initial_snapshot_ref": digest(snapshot),
        "created_event_ref": "event:session-created:1",
    }
    context = {
        "runtime_issuer": "runtime",
        "issued_session_ids": ["session:issued:1"],
        "initial_snapshot": snapshot,
    }
    turn1 = {
        "schema_version": node_export.SHARED_INTERFACE_VERSIONS["session_turn"],
        "session_id": session["session_id"],
        "turn_id": "turn:1",
        "turn_seq": 1,
        "expected_head_ref": "head:initial",
        "request_ref": "request:1",
        "task_binding": {"source_store_id": "store:1", "run_id": "run:1", "task_id": "task:1"},
        "repository_input_snapshot_ref": digest(snapshot),
        "inheritance_ref": "inheritance:initial",
        "accepted_event_ref": "head:turn1",
    }
    return session, context, turn1


def _turn_context(snapshot, *, previous_turn=None, head="head:initial"):
    return {
        "current_head_ref": head,
        "repository_id": "repo:1",
        "snapshot": snapshot,
        "previous_turn": previous_turn,
        "accepted_task_binding": {
            "source_store_id": "store:1", "run_id": "run:1", "task_id": "task:1",
        },
    }


def _task_binding():
    return {"source_store_id": "store:1", "run_id": "run:1", "task_id": "task:1"}


def _cache_event(kind, seq, *, entry_ref=None, previous_entry_ref=None,
                 validation_refs=None, reason_codes=None):
    event = {
        "schema_version": node_export.SHARED_INTERFACE_VERSIONS["semantic_cache_event"],
        "session_id": "session:issued:1",
        "turn_id": "turn:1",
        "task_binding": _task_binding(),
        "node_binding": {"node_id": "node:1", "graph_revision": 1, "node_version": 1},
        "kind": kind,
        "key_basis_ref": "cache-key:domain:1",
        "event_seq": seq,
        "validation_refs": list(validation_refs or []),
        "authority_ref": "authority:current:1",
        "reason_codes": list(reason_codes or []),
    }
    if entry_ref is not None:
        event["entry_ref"] = entry_ref
    if previous_entry_ref is not None:
        event["previous_entry_ref"] = previous_entry_ref
    return event


def _cache_context(previous_seq=0, **overrides):
    context = {
        "session_id": "session:issued:1",
        "turn_id": "turn:1",
        "current_authority_ref": "authority:current:1",
        "revoked_authority_refs": [],
        "previous_seq": previous_seq,
        "snapshot_matches": True,
        "bcs_version_matches": True,
    }
    context.update(overrides)
    return context


def _evidence_fixture(*, derived=True):
    source = {
        "source_refs": ["source:1"],
        "source_snapshot_refs": ["snapshot:1"],
        "permission_ref": "permission:1",
        "as_of_ref": "as-of:1",
    }
    if derived:
        source.update({"inheritance_ref": "inheritance:1", "input_refs": ["input:1"]})
    return {
        "schema_version": node_export.SHARED_INTERFACE_VERSIONS["evidence"],
        "kind": "state_event" if derived else "request",
        "binding": {
            "identity_status": "assigned",
            "source_store_id": "store:1",
            "run_id": "run:1",
            "task_id": "task:1",
            "node_id": "node:1",
            "graph_revision": 1,
            "node_version": 1,
            "work_item_id": "work:1",
            "request_id": "request:1",
            "round": 1,
            "attempt": 1,
            "invocation_id": "invocation:1",
            "candidate_id": "candidate:1",
            "action_ref": "action:1",
            "session_id": "session:issued:1",
            "session_turn_id": "turn:1",
            "repository_snapshot_ref": digest(_snapshot("rev0")),
        },
        "producer": {
            "kind": "runtime",
            "id": "runtime:main",
            "version": "1",
            "authority_ref": "authority:runtime:1",
        },
        "source": source,
        "lineage": {
            "status": "verified",
            "usage_class": "internal",
            "reason_codes": [],
            "group_id": "group:1",
            "group_split": "train",
        },
        "payload": {"event_seq": 2, "state": "accepted"},
        "evidence_refs": ["ref:previous"],
        "causal_refs": ["ref:previous"],
        "training_use": {
            "origin_class": "autonomous_model",
            "target_ids": ["formalization"],
            "eligibility_refs": ["eligibility:1"],
            "reason_codes": [],
        },
        "admission": {
            "scope": "isolated_audit",
            "status": "isolated",
            "reason_codes": ["isolated_audit_only"],
        },
        "measurement": {
            "status": "NOT_APPLICABLE",
            "measurement_refs": [],
            "missing_reason": "not_applicable",
        },
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
    }


def _evidence_context():
    return {
        "committed": {"ref:previous": 1, "ref:new": 2},
        "current_seq": 2,
        "envelope_ref": "ref:new",
        "causal_edges": {},
    }


def _verification_fixture():
    version = node_export.SHARED_INTERFACE_VERSIONS["independent_verification"]
    freeze = {
        "schema_version": version,
        "evaluation_id": "evaluation:1",
        "subject_binding": {"run_id": "run:1", "task_id": "task:1", "node_id": "node:1"},
        "family_and_split_ref": "family:1/split:test",
        "repository_snapshot_ref": "snapshot:repo:1",
        "public_input_ref": "public-input:1",
        "visible_permission_ref": "permission:visible:1",
        "validator_and_profile_ref": "validator:profile:1",
        "environment_ref": "environment:1",
        "rubric_ref": "rubric:1",
        "execution_budget_ref": "budget:1",
        "fixture_kind": "offline_fixture",
        "frozen_event_ref": "event:freeze:1",
    }
    candidate = {"bind": {"value": 7}}
    public_input = {"goal": "compute a bounded value"}
    submission = {
        "schema_version": version,
        "evaluation_id": "evaluation:1",
        "submission_id": "submission:1",
        "candidate_digest": digest(candidate),
        "candidate_ref": "candidate:1",
        "visible_input_digest": digest(public_input),
        "generator_id": "generator:1",
        "invocation_binding": {
            "source_store_id": "store:1", "run_id": "run:1", "task_id": "task:1",
            "invocation_id": "invocation:1",
        },
        "submitted_event_ref": "event:submit:1",
    }
    execution = {
        "schema_version": version,
        "evaluation_id": "evaluation:1",
        "submission_id": "submission:1",
        "execution_id": "execution:1",
        "checker_id": "checker:1",
        "checker_version": "1",
        "execution_status": "EXECUTED",
        "verdict": "PASS",
        "executed_case_refs": ["case:1"],
        "observation_refs": ["observation:1"],
        "started_event_ref": "event:execute-start:3",
        "settled_event_ref": "event:execute-settled:4",
        "reason_codes": [],
    }
    persist = {
        "schema_version": version,
        "evaluation_id": "evaluation:1",
        "submission_id": "submission:1",
        "execution_id": "execution:1",
        "frozen_ref": "event:freeze:1",
        "submission_ref": "event:submit:1",
        "execution_ref": "event:execute-settled:4",
        "subject_digest": submission["candidate_digest"],
        "permission_snapshot_ref": "permission:snapshot:1",
        "verdict": "PASS",
        "public_feedback_ref": "feedback:public:1",
        "private_evidence_refs": ["private:observation:1"],
        "receipt_ref": "receipt:persist:1",
    }
    read = {
        "schema_version": version,
        "evaluation_id": "evaluation:1",
        "submission_id": "submission:1",
        "verdict": "PASS",
        "execution_receipt_ref": "receipt:persist:1",
        "binding_verified": True,
        "permission_ref": "permission:read:1",
        "public_feedback_ref": "feedback:public:1",
    }
    return {
        "freeze": freeze,
        "submission": submission,
        "execution": execution,
        "persist": persist,
        "read": read,
        "review_domain": {
            "oracle_ref": "review-only:oracle:1",
            "holdout_ref": "review-only:holdout:1",
            "mutation_plan_ref": "review-only:mutation-plan:1",
        },
        "public_input": public_input,
        "candidate": candidate,
    }


def _verification_contexts(fixture):
    freeze = fixture["freeze"]
    submission = fixture["submission"]
    execution = fixture["execution"]
    return {
        "freeze": {
            "review_domain": fixture["review_domain"],
        },
        "submit": {
            "freeze": freeze,
            "generator_id": submission["generator_id"],
            "checker_id": execution["checker_id"],
            "public_input_digest": digest(fixture["public_input"]),
            "freeze_seq": 1,
            "submission_seq": 2,
        },
        "execute": {
            "freeze": freeze,
            "submission": submission,
            "generator_id": submission["generator_id"],
            "checker_id": execution["checker_id"],
            "verifier_grant": {"checker_id": execution["checker_id"]},
            "freeze_seq": 1,
            "submission_seq": 2,
            "execution_seq": 3,
        },
        "persist": {
            "execution": execution,
            "submission": submission,
            "private_review_refs": [fixture["review_domain"]["oracle_ref"]],
        },
        "read": {
            "execution": execution,
            "private_review_refs": [fixture["review_domain"]["oracle_ref"]],
            "authority": {
                "reader": "authorized",
                "permission_ref": "permission:read:1",
                "allowed_evaluations": ["evaluation:1"],
            },
        },
    }


def _usage(prompt=10, completion=20):
    return {
        "input_tokens": {"status": "reported", "count": prompt},
        "output_tokens": {"status": "reported", "count": completion},
        "total_tokens": {"status": "reported", "count": prompt + completion},
        "basis_version": "tokenizer:1",
    }


def _measurement_fixture(*, kind="difficulty", key="measurement:1",
                         status="MEASURED", executed=True, attempts=1):
    record = {
        "schema_version": node_export.SHARED_INTERFACE_VERSIONS["measurement"],
        "measurement_key": key,
        "kind": kind,
        "subject_ref": "subject:1",
        "environment_ref": "environment:1",
        "rubric_ref": "rubric:1",
        "observer_ref": "observer:1",
        "cohort_ref": "cohort:real:1",
        "status": status,
        "executed": executed,
        "attempts": attempts,
        "attempt_refs": [f"attempt:{index}" for index in range(1, attempts + 1)],
        "execution_refs": [f"execution:{index}" for index in range(1, attempts + 1)]
        if attempts else [],
        "evidence_refs": ["evidence:1"] if status == "MEASURED" else [],
        "reason_codes": [] if status == "MEASURED" else ["evidence_missing"],
        "actor_class": "teacher",
        "model_ref": "model:1",
        "adapter_version": "1",
        "policy_ref": "policy:1",
        "tokenizer_ref": "tokenizer:1",
        "workload_class": "single_turn",
    }
    if status == "MEASURED":
        record["time_ms"] = 123.5
        record["usage"] = _usage()
    if status == "NOT_RUN":
        record["attempts"] = 0
        record["attempt_refs"] = []
        record["execution_refs"] = []
        record["executed"] = False
        record["reason_codes"] = ["no_authorization"]
    context = {
        "authentic_execution": True,
        "actor_authenticated": True,
        "rubric_valid": True,
    }
    if status == "MEASURED":
        record["value"] = {"score": 0.75, "unit": "pass_rate"}
        if kind == "training_value":
            record["comparison_ref"] = {
                "control_ref": "control:baseline:1",
                "target_metric": "heldout_pass_rate",
                "eval_family_ref": "family:heldout:1",
                "task_budget_permission_alignment_ref": "alignment:1",
                "effect_denominator_ref": "denominator:1",
            }
    else:
        context["authentic_execution"] = False
    return record, context


def _eligibility_fixture(*, target, decision, origin="autonomous_model",
                         review_only=None, role_refs=None, objective_refs=None,
                         reason_codes=None):
    record = {
        "schema_version": node_export.SHARED_INTERFACE_VERSIONS["l1_target_eligibility"],
        "row_or_subject_ref": "row:subject:1",
        "target_id": target,
        "policy_version": "l1-target-policy/1",
        "origin_class": origin,
        "source_inheritance_ref": "inheritance:1",
        "role_evidence_refs": list(role_refs or []),
        "objective_evidence_refs": list(objective_refs or []),
        "decision": decision,
        "reason_codes": list(reason_codes or []),
        "review_only": decision == "REVIEW_CANDIDATE" if review_only is None else review_only,
        "training_eligible": False,
    }
    subject = {
        "role": "L1",
        "row_kind": "l1_split",
        "native_action": True,
        "visible_input": True,
        "license_allowed": True,
        "no_train": False,
        "contamination_clear": True,
        "scope_match": True,
        "independent_role_conclusion": True,
    }
    context = {
        "policy_version": "l1-target-policy/1",
        "evaluated_target": target,
        "actual_origin": origin,
        "subject": subject,
    }
    if target == "requirement_recognition":
        subject.update({
            "row_kind": "l1_direct",
            "requirement_recognition": {
                "recorded": True,
                "original_visible": True,
                "per_target_judgment": True,
                "omission_judgment": True,
            },
        })
    elif target == "formalization":
        subject.update({
            "row_kind": "l2_behavior",
            "formalization": {
                "actual_output": True,
                "validator_authorized": True,
                "semantic_coverage": True,
                "independent_evidence": True,
                "post_hoc_translation": False,
            },
        })
    elif target == "contract_construction":
        subject.update({
            "row_kind": "l1_direct",
            "contract_construction": {
                "independent_alignment": True,
                "independent_location": True,
                "split_or_revision_only": False,
            },
        })
    return record, context


def _dispatch_vector(vector):
    operation = vector["operation"]
    value = vector["input"]
    context = vector.get("context")
    if operation == "evidence":
        return {"errors": oracle.validate_evidence(value, context)}
    if operation == "failure_event":
        return {"errors": oracle.validate_failure_event(value, context)}
    if operation == "failure_pair":
        return {"errors": oracle.validate_failure_pair(value, context)}
    if operation == "business_index":
        return oracle.replay_business_index(value["entries"])
    if operation == "session":
        return {"errors": oracle.validate_session(value, context)}
    if operation == "session_turn":
        return {"errors": oracle.validate_session_turn(value, context)}
    if operation == "cache_event":
        return {"errors": oracle.validate_cache_event(value, context)}
    if operation == "a6_row":
        return {"errors": oracle.validate_a6_row(value, context)}
    if operation == "a6_exclusion":
        return {"errors": oracle.validate_a6_exclusion(value, context)}
    if operation == "a6_bundle":
        return {"errors": oracle.validate_a6_bundle(
            value["manifest"], value["rows"], value["exclusions"])}
    if operation == "a6_consume":
        return oracle.consume_a6_contract(
            value["manifest"], value["rows"], value["exclusions"],
            scope=value["scope"], authority=value.get("authority"))
    if operation == "registry_resolve":
        try:
            resolved = node_export.resolve_a6_source(**value)
            return {"accepted": True, "error": None,
                    "resolved_entry": resolved["registry_entry"],
                    "output_row_schema": resolved["output_row_schema"],
                    "status": resolved["status"]}
        except ValueError as error:
            return {"accepted": False, "error": str(error)}
    if operation == "verification_freeze":
        return {"errors": oracle.validate_verification_freeze(value, context)}
    if operation == "verification_submit":
        return {"errors": oracle.validate_verification_submit(value, context)}
    if operation == "verification_execute":
        return {"errors": oracle.validate_verification_execute(value, context)}
    if operation == "verification_persist":
        return {"errors": oracle.validate_verification_persist(value, context)}
    if operation == "verification_read":
        return {"errors": oracle.validate_verification_read(value, context)}
    if operation == "measurement":
        return {"errors": oracle.validate_measurement(value, context)}
    if operation == "eligibility":
        return {"errors": oracle.validate_eligibility(value, context)}
    raise AssertionError(f"unknown vector operation: {operation}")


def _vector_matches(vector, result):
    expected = vector["expected"]
    if "errors" in result:
        errors = result["errors"]
        if bool(errors) == expected["accepted"]:
            return False
        if not expected["accepted"] and expected.get("reason"):
            return any(expected["reason"] in error for error in errors)
        return True
    if result.get("accepted") != expected["accepted"]:
        return False
    if expected.get("error") is not None and result.get("error") != expected["error"]:
        return False
    for key in ("status", "resolved_entry", "output_row_schema", "review_only"):
        if key in expected and result.get(key) != expected[key]:
            return False
    if "row_count" in expected and len(result.get("rows", [])) != expected["row_count"]:
        return False
    if "candidate_count" in expected and len(result.get("candidate_rows", [])) != expected[
            "candidate_count"]:
        return False
    if "training_count" in expected and len(result.get("training_rows", [])) != expected[
            "training_count"]:
        return False
    if expected.get("reason"):
        return any(expected["reason"] in error for error in result.get("errors", []))
    return True


class P100ContractVectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vector_doc = parse(VECTOR_PATH.read_text(encoding="utf-8"))
        cls.vectors = cls.vector_doc["vectors"]
        cls.by_id = {item["id"]: item for item in cls.vectors}

    def _assert_vector(self, vector_id, *, accepted=None, reason=None):
        vector = self.by_id[vector_id]
        result = _dispatch_vector(vector)
        self.assertTrue(_vector_matches(vector, result), (vector_id, vector["expected"], result))
        if accepted is not None:
            if "errors" in result:
                self.assertEqual(not result["errors"], accepted)
            else:
                self.assertEqual(result.get("accepted"), accepted)
        if reason is not None:
            errors = result.get("errors") or ([result["error"]] if result.get("error") else [])
            self.assertTrue(any(reason in error for error in errors), errors)
        return result

    def test_01_vector_file_and_all_179_vectors_replay(self):
        self.assertEqual(self.vector_doc["schema_version"], "minari.p1-00-contract-vectors/1")
        self.assertEqual(self.vector_doc["e02_candidate_visibility"]["status"],
                         "UNVERIFIED_E02")
        ids = [item["id"] for item in self.vectors]
        self.assertEqual(len(ids), len(set(ids)))
        groups = {group: [item for item in self.vectors if item["group"] == group]
                  for group in ("B.1", "B.2", "B.3", "B.4", "B.5", "B.6")}
        self.assertEqual(sum(len(items) for items in groups.values()), len(self.vectors))
        for group, items in groups.items():
            self.assertGreaterEqual(len(items), 10, group)
            self.assertTrue(any(item["expected"]["accepted"] for item in items), group)
            self.assertTrue(any(not item["expected"]["accepted"] for item in items), group)
        for vector in self.vectors:
            with self.subTest(vector=vector["id"]):
                result = _dispatch_vector(vector)
                self.assertTrue(_vector_matches(vector, result),
                                (vector["id"], vector["expected"], result))

    def test_02_ne_d14_version_registry_and_shared_version_literals(self):
        expected_versions = {
            "evidence": "minari.evidence/1",
            "failure_event": "minari.failure-event/1",
            "failure_pair": "minari.failure-pair/1",
            "session": "minari.session/1",
            "session_turn": "minari.session-turn/1",
            "semantic_cache_event": "minari.semantic-cache-event/1",
            "a6_role_row": "minari.a6-role-row/1",
            "a6_exclusion": "minari.a6-exclusion/1",
            "a6_bundle": "minari.a6-bundle/1",
            "independent_verification": "minari.independent-verification/1",
            "measurement": "minari.measurement/1",
            "l1_target_eligibility": "minari.l1-target-eligibility/1",
        }
        self.assertEqual(node_export.SHARED_INTERFACE_VERSIONS, expected_versions)
        self.assertEqual(node_export.A6_BUNDLE_FILES,
                         ("rows.jsonl", "exclusions.jsonl", "manifest.json"))
        self.assertEqual(node_export.SCHEMA_VERSION, "rd10-node-view-0.1")
        self.assertEqual(node_export.EXPORT_SCHEMA_VERSION, "rd10-node-export-0.1")
        entries = node_export.a6_version_registry()
        self.assertEqual({entry["registry_entry"] for entry in entries}, {
            "rd09-role-calls", "exp10-role-calls", "minari-role-v1",
            "minari-role-v2", "rd10-export-v0.1", "a6-node-export",
        })
        closed_fields = {
            "registry_entry", "source_entry", "source_version", "schema_digest",
            "parser", "adapter", "output_row_schema", "status",
        }
        for entry in entries:
            self.assertEqual(set(entry), closed_fields)
            self.assertIn(entry["status"], ("active", "legacy_read_only", "rejected"))
        rd09 = node_export.resolve_a6_source(registry_entry="rd09-role-calls")
        exp10 = node_export.resolve_a6_source(registry_entry="exp10-role-calls")
        self.assertEqual(rd09["schema_digest"], exp10["schema_digest"])
        self.assertEqual(rd09["status"], "legacy_read_only")
        v1 = node_export.resolve_a6_source(source_version="minari.role/1")
        v2 = node_export.resolve_a6_source(source_version="minari.role/2")
        self.assertEqual(v1["registry_entry"], "minari-role-v1")
        self.assertEqual(v2["registry_entry"], "minari-role-v2")
        self.assertNotEqual(v1["schema_digest"], v2["schema_digest"])
        legacy = node_export.resolve_a6_source(registry_entry="rd10-export-v0.1")
        self.assertEqual(legacy["output_row_schema"], node_export.SCHEMA_VERSION)
        self.assertEqual(legacy["status"], "legacy_read_only")
        a6 = node_export.resolve_a6_source(registry_entry="a6-node-export")
        self.assertEqual(a6["output_row_schema"], node_export.A6_ROLE_ROW_SCHEMA)
        self.assertEqual(a6["status"], "active")
        with self.assertRaisesRegex(ValueError, "unsupported_source_version"):
            node_export.resolve_a6_source(source_version="minari.role/99")
        with self.assertRaisesRegex(ValueError, "ambiguous_source_version"):
            node_export.resolve_a6_source(schema_digest=rd09["schema_digest"])
        snapshot = node_export.a6_registry_snapshot()
        self.assertEqual(snapshot["registry_digest"], node_export.a6_version_registry_digest())
        # Resolution returns a copy; callers cannot mutate the frozen registry.
        resolved = node_export.resolve_a6_source(registry_entry="a6-node-export")
        resolved["status"] = "rejected"
        self.assertEqual(node_export.resolve_a6_source(
            registry_entry="a6-node-export")["status"], "active")

    def test_03_a6_ids_are_stable_domain_separated_and_bundle_is_three_files(self):
        row = _l2_row()
        self.assertEqual(node_export.a6_export_id(row), node_export.a6_export_id(copy.deepcopy(row)))
        self.assertTrue(node_export.a6_export_id(row).startswith("a6row:"))
        changed_scope = copy.deepcopy(row)
        changed_scope["bundle_id"] = "a6bundle:other"
        changed_scope["export_time"] = "2027-01-02T00:00:00Z"
        self.assertEqual(node_export.a6_export_id(row), node_export.a6_export_id(changed_scope))
        changed_action = copy.deepcopy(row)
        changed_action["action_ref"] = "action:other"
        self.assertNotEqual(node_export.a6_export_id(row), node_export.a6_export_id(changed_action))
        exclusion = _exclusion(action_ref=row["action_ref"])
        self.assertTrue(node_export.a6_exclusion_id(exclusion).startswith("a6excl:"))
        self.assertNotEqual(node_export.a6_export_id(row), node_export.a6_exclusion_id(exclusion))
        self.assertEqual(node_export.a6_exclusion_id(exclusion),
                         node_export.a6_exclusion_id(copy.deepcopy(exclusion)))
        self.assertEqual(node_export.a6_action_key(row), node_export.a6_action_key(exclusion))

        manifest, rows, exclusions = _make_bundle([row, _l0_row(), _l3_row()], [exclusion])
        bundle_id = manifest["bundle_id"]
        self.assertTrue(bundle_id.startswith("a6bundle:"))
        self.assertEqual(bundle_id, node_export.a6_bundle_id(manifest, rows, exclusions))
        self.assertEqual(bundle_id, node_export.a6_bundle_id(
            manifest, list(reversed(rows)), list(reversed(exclusions))))
        changed = copy.deepcopy(manifest)
        changed["bundle_id"] = "a6bundle:ignored"
        self.assertEqual(bundle_id, node_export.a6_bundle_id(changed, rows, exclusions))
        changed_source = copy.deepcopy(manifest)
        changed_source["source_stores"][0]["snapshot_digest"] = "0" * 64
        self.assertNotEqual(bundle_id, node_export.a6_bundle_id(changed_source, rows, exclusions))
        changed_policy = copy.deepcopy(manifest)
        changed_policy["split_policy"]["seed"] = "another-seed"
        self.assertNotEqual(bundle_id, node_export.a6_bundle_id(changed_policy, rows, exclusions))
        changed_row = copy.deepcopy(rows)
        changed_row[0]["output"]["raw"] = {"bind": {"value": 99}}
        self.assertNotEqual(bundle_id, node_export.a6_bundle_id(manifest, changed_row, exclusions))

        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "a6-bundle"
            destination.mkdir()
            paths = node_export.a6_bundle_paths(destination)
            self.assertEqual(set(paths), set(node_export.A6_BUNDLE_FILES))
            rows_text = "".join(canonical(item) + "\n" for item in rows)
            exclusions_text = "".join(canonical(item) + "\n" for item in exclusions)
            paths["rows.jsonl"].write_text(rows_text, encoding="utf-8")
            paths["exclusions.jsonl"].write_text(exclusions_text, encoding="utf-8")
            paths["manifest.json"].write_text(canonical(manifest) + "\n", encoding="utf-8")
            self.assertEqual({item.name for item in destination.iterdir()},
                             set(node_export.A6_BUNDLE_FILES))
            self.assertEqual(hashlib.sha256(paths["rows.jsonl"].read_bytes()).hexdigest(),
                             manifest["files"]["rows.jsonl"]["sha256"])
            self.assertEqual(hashlib.sha256(paths["exclusions.jsonl"].read_bytes()).hexdigest(),
                             manifest["files"]["exclusions.jsonl"]["sha256"])

    def test_03b_store_artifact_readback_reuses_shared_encoding(self):
        envelope = _evidence_fixture()
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            first = store.artifact(envelope)
            second = store.artifact(copy.deepcopy(envelope))
            self.assertEqual(first, second)
            self.assertEqual(first, digest(envelope))
            self.assertEqual(store.read(first), envelope)
            # A different payload at the same logical key is a different
            # content address and cannot overwrite or masquerade as readback.
            other = _evidence_fixture(derived=False)
            other_ref = store.artifact(other)
            self.assertNotEqual(first, other_ref)
            self.assertEqual(store.read(first), envelope)
            self.assertEqual(store.read(other_ref), other)

    def test_04_b1_idempotent_business_index_and_failure_boundaries(self):
        envelope = _evidence_fixture()
        first = oracle.replay_business_index([
            {"key": "business-key:1", "payload": envelope},
            {"key": "business-key:1", "payload": copy.deepcopy(envelope)},
        ])
        self.assertTrue(first["accepted"])
        self.assertEqual(first["readback"], envelope)
        second = oracle.replay_business_index([
            {"key": "business-key:1", "payload": envelope},
        ])
        self.assertEqual(first["readback_digest"], second["readback_digest"])
        conflict = oracle.replay_business_index([
            {"key": "business-key:1", "payload": envelope},
            {"key": "business-key:1", "payload": _evidence_fixture(derived=False)},
        ])
        self.assertFalse(conflict["accepted"])
        self.assertEqual(conflict["error"], "IDEMPOTENCY_CONFLICT")
        self.assertEqual(conflict["readback"], None)
        self._assert_vector("B.1.evidence.valid.derived", accepted=True)
        self._assert_vector("B.1.evidence.valid.legal_omission", accepted=True)
        self._assert_vector("B.1.evidence.reject.explicit_missing_reason", accepted=False,
                            reason="empty_measurement_requires_missing_reason")
        self._assert_vector("B.1.failure_pair.reject.unknown_as_fail", accepted=False)

    def test_05_b2_two_turns_restart_and_cache_authorization(self):
        session, session_context, turn1 = _session_fixture()
        self.assertEqual(oracle.validate_session(session, session_context), [])
        snapshot1 = _snapshot("rev1")
        turn2 = {
            "schema_version": node_export.SHARED_INTERFACE_VERSIONS["session_turn"],
            "session_id": session["session_id"], "turn_id": "turn:2", "turn_seq": 2,
            "previous_turn_ref": "turn:1", "expected_head_ref": "head:turn1",
            "request_ref": "request:2",
            "task_binding": {
                "source_store_id": "store:1", "run_id": "run:2", "task_id": "task:2",
            },
            "repository_input_snapshot_ref": digest(snapshot1),
            "inheritance_ref": "inheritance:2", "accepted_event_ref": "head:turn2",
        }
        context2 = _turn_context(snapshot1, previous_turn=turn1, head="head:turn1")
        context2["accepted_task_binding"] = turn2["task_binding"]
        self.assertEqual(oracle.validate_session_turn(turn1, _turn_context(_snapshot("rev0"))), [])
        self.assertEqual(oracle.validate_session_turn(turn2, context2), [])
        turn1_before = copy.deepcopy(turn1)
        # Restart readback is the canonical stored copy; the first turn is immutable.
        stored = {turn1["turn_id"]: parse(canonical(turn1)), turn2["turn_id"]: parse(canonical(turn2))}
        self.assertEqual(stored["turn:1"], turn1_before)
        self.assertEqual(stored["turn:2"], turn2)

        miss = _cache_event("MISS", 1)
        update = _cache_event("UPDATE", 2, entry_ref="cache:2", previous_entry_ref="cache:1",
                              validation_refs=["validator:new"], reason_codes=["changed"])
        hit = _cache_event("HIT", 3, entry_ref="cache:2", validation_refs=["validator:new"])
        invalidate = _cache_event("INVALIDATE", 4, previous_entry_ref="cache:2",
                                  reason_codes=["permission_revoked"])
        for event, previous in ((miss, 0), (update, 1), (hit, 2), (invalidate, 3)):
            self.assertEqual(oracle.validate_cache_event(event, _cache_context(previous)), [])
        self.assertIn("cache_hit_stale_snapshot", oracle.validate_cache_event(
            hit, _cache_context(2, snapshot_matches=False)))
        self.assertIn("cache_hit_stale_bcs", oracle.validate_cache_event(
            hit, _cache_context(2, bcs_version_matches=False)))
        self.assertIn("cache_authority_revoked", oracle.validate_cache_event(
            hit, _cache_context(2, revoked_authority_refs=["authority:current:1"])))
        self.assertIn("unexpected_field:role", oracle.validate_cache_event(
            {**hit, "role": "L2"}, _cache_context(2)))

    def test_06_b3_role_actions_feedback_l0_and_legacy_versions(self):
        expected_actions = {
            "L0": ("l0_lookup", "l0_observation_ref", "l0_clarify", "l0_stop"),
            "L1": ("l1_split", "l1_direct", "l1_revision"),
            "L2": ("l2_ask", "l2_propose", "l2_plan", "l2_behavior", "l2_bind",
                   "l2_stop", "l2_typed_hole"),
            "L3": ("l3_implement", "l3_stop"),
        }
        self.assertEqual(node_export.A6_ROLE_ACTIONS, expected_actions)
        for fixture in (_l0_row(), _l1_row(), _l1_row(direct=True), _l2_row(), _l3_row()):
            self.assertEqual(oracle.validate_a6_row(fixture), [], fixture["row_kind"])
        self.assertEqual(oracle.validate_a6_exclusion(_exclusion()), [])

        first_feedback = copy.deepcopy(_l2_row())
        first_feedback["feedback"] = {
            "predecessor_ref": "action:l2:0", "change_kind": "feedback",
            "change_ref": "feedback:0", "feedback_ref": "feedback:0",
        }
        self.assertIn("first_round_feedback_forbidden", oracle.validate_a6_row(first_feedback))
        history = [{
            "node_id": "node:1", "run_id": "run:1", "root_task_id": "task:1",
            "role": "L2", "round": 1, "action_ref": "action:l2:1",
            "validator_refs": ["check:l2:1"], "outcome": "accepted",
        }]
        round2 = _l2_round_two_row()
        self.assertEqual(oracle.validate_a6_row(round2, {"history": history}), [])
        skipped = copy.deepcopy(round2)
        skipped["feedback"]["predecessor_ref"] = "action:wrong"
        self.assertIn("feedback_not_immediate_predecessor",
                      oracle.validate_a6_row(skipped, {"history": history}))
        l3_context = {
            "prior_l3_candidate_ref": "action:l3:1",
            "latest_l2_revision_ref": "validator:l2:latest",
            "prior_l3_failed": True,
            "history": [{
                "node_id": "node:1", "run_id": "run:1", "root_task_id": "task:1",
                "role": "L3", "action_ref": "action:l3:1", "outcome": "failed",
            }],
        }
        reimplementation = _l3_row(reimplementation=True)
        self.assertEqual(oracle.validate_a6_row(reimplementation, l3_context), [])
        stale = copy.deepcopy(reimplementation)
        stale["l3"]["revised_l2_ref"] = "validator:l2:stale"
        self.assertIn("l3_feedback_not_latest_predecessor_l2",
                      oracle.validate_a6_row(stale, l3_context))
        missing_ref = copy.deepcopy(reimplementation)
        missing_ref["l3"].pop("revised_l2_ref")
        self.assertIn("l3_reimplementation_requires_revised_l2_ref",
                      oracle.validate_a6_row(missing_ref, l3_context))
        l0_missing_response = copy.deepcopy(_l0_row())
        l0_missing_response["l0"].pop("response_ref")
        self.assertIn("missing_field:response_ref",
                      oracle.validate_a6_row(l0_missing_response))
        # Old guarded rows stay in their original version domain.
        legacy = node_export.resolve_a6_source(registry_entry="rd10-export-v0.1")
        self.assertEqual(legacy["output_row_schema"], node_export.SCHEMA_VERSION)
        v1 = node_export.resolve_a6_source(source_version="minari.role/1")
        v2 = node_export.resolve_a6_source(source_version="minari.role/2")
        self.assertEqual(v1["parser"], "role_schema.validate_output(v1)")
        self.assertEqual(v2["parser"], "role_schema.validate_output_v2")
        # Existing historical decoders remain the only readers of their own
        # source versions: RD-09's kind/payload shape is not a role/1 action.
        rd09 = next(item for item in node_export.a6_version_registry()
                    if item["registry_entry"] == "rd09-role-calls")
        self.assertEqual(rd09["schema_digest"], digest({
            "L1": rd09_trial.L1_SCHEMA,
            "L2": rd09_trial.L2_RESPONSE_SCHEMA,
            "L3": rd09_trial.L3_RESPONSE_SCHEMA,
        }))
        Draft202012Validator(rd09_trial.L2_RESPONSE_SCHEMA).validate(
            {"kind": "binding", "payload": {"value": 7}})
        role_schema.validate_output("L2", {"bind": {"value": 7}},
                                    version=role_schema.VERSION)
        with self.assertRaises(ValidationError):
            role_schema.validate_output(
                "L2", {"kind": "binding", "payload": {"value": 7}},
                version=role_schema.VERSION)

    def test_07_b3_bundle_integrity_zero_candidates_and_e02(self):
        manifest, rows, exclusions = _make_bundle(
            [_l2_row(), _l0_row(), _l3_row()], [_exclusion()])
        self.assertEqual(oracle.validate_a6_bundle(manifest, rows, exclusions), [])
        formal = oracle.consume_a6_contract(
            manifest, rows, exclusions, scope="formal_training",
            authority={"audit_reader": "authorized-reviewer"})
        self.assertFalse(formal["accepted"])
        self.assertIn("FORMAL_TRAINING_NOT_ADMITTED", formal["errors"])
        self.assertEqual((len(formal["rows"]), len(formal["candidate_rows"]),
                          len(formal["training_rows"])), (0, 0, 0))
        unauthorized = oracle.consume_a6_contract(
            manifest, rows, exclusions, scope="isolated_audit", authority={})
        self.assertFalse(unauthorized["accepted"])
        self.assertEqual(unauthorized["errors"], ["audit_read_not_authorized"])
        authorized = oracle.consume_a6_contract(
            manifest, rows, exclusions, scope="isolated_audit",
            authority={"audit_reader": "authorized-reviewer",
                       "reviewed_digests": [digest(row) for row in rows]})
        self.assertTrue(authorized["accepted"])
        self.assertEqual(len(authorized["rows"]), len(rows))
        self.assertTrue(authorized["review_only"])
        self.assertFalse(authorized["training_eligible"])
        self.assertEqual(authorized["candidate_rows"], [])
        self.assertEqual(authorized["training_rows"], [])
        review = oracle.consume_a6_contract(
            manifest, rows, exclusions, scope="review_only",
            authority={"reader": "candidate-reviewer"})
        self.assertFalse(review["accepted"])
        self.assertEqual(review["errors"], ["E02_REVIEW_ONLY_AUTHORITY_UNVERIFIED"])
        self.assertEqual(review["status"], "UNVERIFIED_E02")
        self.assertEqual(review["candidate_rows"], [])

        tampered = copy.deepcopy(manifest)
        tampered["files"]["rows.jsonl"]["sha256"] = "0" * 64
        self.assertIn("file_digest_mismatch:rows.jsonl",
                      oracle.validate_a6_bundle(tampered, rows, exclusions))
        leaked = oracle.consume_a6_contract(
            tampered, rows, exclusions, scope="isolated_audit",
            authority={"audit_reader": "authorized-reviewer",
                       "reviewed_digests": [digest(row) for row in rows]})
        self.assertFalse(leaked["accepted"])
        self.assertEqual(leaked["rows"], [])
        self.assertEqual(leaked["candidate_rows"], [])
        scan_manifest, scan_rows, scan_exclusions = _make_bundle(
            [_l2_row()], leak_status="NOT_RUN")
        self.assertIn("leak_check_not_pass",
                      oracle.validate_a6_bundle(scan_manifest, scan_rows, scan_exclusions))
        scan_consumed = oracle.consume_a6_contract(
            scan_manifest, scan_rows, scan_exclusions, scope="isolated_audit",
            authority={"audit_reader": "authorized-reviewer",
                       "reviewed_digests": [digest(row) for row in scan_rows]})
        self.assertFalse(scan_consumed["accepted"])
        self.assertEqual(scan_consumed["rows"], [])

    def test_08_b4_freezing_submission_execution_and_private_domain(self):
        fixture = _verification_fixture()
        contexts = _verification_contexts(fixture)
        self.assertEqual(oracle.validate_verification_freeze(
            fixture["freeze"], contexts["freeze"]), [])
        self.assertEqual(oracle.validate_verification_submit(
            fixture["submission"], contexts["submit"]), [])
        self.assertEqual(oracle.validate_verification_execute(
            fixture["execution"], contexts["execute"]), [])
        self.assertEqual(oracle.validate_verification_persist(
            fixture["persist"], contexts["persist"]), [])
        self.assertEqual(oracle.validate_verification_read(
            fixture["read"], contexts["read"]), [])
        bad_context = copy.deepcopy(contexts["execute"])
        bad_context["execution_seq"] = bad_context["submission_seq"]
        self.assertIn("execution_before_submission",
                      oracle.validate_verification_execute(fixture["execution"], bad_context))
        not_run = copy.deepcopy(fixture["execution"])
        not_run.update({"execution_status": "NOT_RUN", "verdict": "PASS",
                        "executed_case_refs": [], "observation_refs": [],
                        "reason_codes": ["not_executed"]})
        not_run.pop("started_event_ref", None)
        self.assertIn("not_run_cannot_claim_verdict",
                      oracle.validate_verification_execute(not_run, contexts["execute"]))
        public_read = canonical(fixture["read"])
        self.assertNotIn(fixture["review_domain"]["oracle_ref"], public_read)
        self.assertNotIn(fixture["review_domain"]["holdout_ref"], public_read)
        leaked_read = copy.deepcopy(fixture["read"])
        leaked_read["public_feedback_ref"] = fixture["review_domain"]["oracle_ref"]
        self.assertIn("private_review_ref_leaked_to_reader",
                      oracle.validate_verification_read(leaked_read, contexts["read"]))

    def test_09_b5_three_measurements_missing_evidence_and_reevaluation(self):
        for kind in ("difficulty", "training_value", "validity"):
            record, context = _measurement_fixture(kind=kind, key=f"measure:{kind}")
            self.assertEqual(oracle.validate_measurement(record, context), [], kind)
        not_run, not_run_context = _measurement_fixture(status="NOT_RUN", key="measure:nr")
        self.assertEqual(oracle.validate_measurement(not_run, not_run_context), [])
        unknown, unknown_context = _measurement_fixture(status="UNKNOWN", key="measure:u")
        self.assertEqual(oracle.validate_measurement(unknown, unknown_context), [])
        measured, measured_context = _measurement_fixture(key="measure:old")
        previous_snapshot = copy.deepcopy(measured)
        reevaluation, reevaluation_context = _measurement_fixture(key="measure:new")
        reevaluation["previous_ref"] = measured["measurement_key"]
        reevaluation_context["previous_measurement"] = measured
        self.assertEqual(oracle.validate_measurement(reevaluation, reevaluation_context), [])
        self.assertEqual(measured, previous_snapshot)
        fixture_measured = copy.deepcopy(measured)
        fixture_measured["actor_class"] = "fixture"
        self.assertIn("fixture_not_measured",
                      oracle.validate_measurement(fixture_measured, measured_context))
        bad_attempts = copy.deepcopy(measured)
        bad_attempts["attempts"] = 2
        self.assertIn("attempt_ref_count_mismatch",
                      oracle.validate_measurement(bad_attempts, measured_context))
        unknown_usage = copy.deepcopy(measured)
        unknown_usage["usage"]["input_tokens"] = {"status": "unavailable", "count": 0}
        self.assertTrue(any("unavailable_usage_not_null" in error
                            for error in oracle.validate_measurement(
                                unknown_usage, measured_context)))
        no_comparison = copy.deepcopy(measured)
        no_comparison["kind"] = "training_value"
        self.assertIn("measured_training_value_requires_comparison_ref",
                      oracle.validate_measurement(no_comparison, measured_context))
        not_run_value = copy.deepcopy(not_run)
        not_run_value["value"] = 0.9
        self.assertIn("value_only_allowed_when_measured",
                      oracle.validate_measurement(not_run_value, not_run_context))
        estimated = copy.deepcopy(measured)
        estimated_context = copy.deepcopy(measured_context)
        estimated_context["authentic_execution"] = False
        self.assertIn("unverified_execution_not_measured",
                      oracle.validate_measurement(estimated, estimated_context))

    def test_10_b6_per_target_eligibility_and_autonomous_decomposition_isolation(self):
        refs = {"role_refs": ["role:evidence:1"],
                "objective_refs": ["objective:evidence:1"]}
        isolate, isolate_context = _eligibility_fixture(
            target="autonomous_decomposition", decision="ISOLATE",
            reason_codes=["autonomous_decomposition_isolated"], **refs)
        self.assertEqual(oracle.validate_eligibility(isolate, isolate_context), [])
        for target in ("requirement_recognition", "formalization", "contract_construction"):
            record, context = _eligibility_fixture(
                target=target, decision="REVIEW_CANDIDATE", **refs)
            self.assertEqual(oracle.validate_eligibility(record, context), [], target)
            self.assertFalse(record["training_eligible"])
            self.assertTrue(record["review_only"])
        promoted, promoted_context = _eligibility_fixture(
            target="autonomous_decomposition", decision="REVIEW_CANDIDATE", **refs)
        self.assertIn("decision_mismatch:ISOLATE",
                      oracle.validate_eligibility(promoted, promoted_context))
        scripted, scripted_context = _eligibility_fixture(
            target="requirement_recognition", decision="REVIEW_CANDIDATE", **refs)
        scripted_context["actual_origin"] = "scripted_or_mock"
        scripted_context["subject"]["native_action"] = False
        self.assertIn("origin_mismatch",
                      oracle.validate_eligibility(scripted, scripted_context))
        self.assertEqual(scripted["origin_class"], "autonomous_model")
        renamed, renamed_context = _eligibility_fixture(
            target="requirement_recognition", decision="REVIEW_CANDIDATE", **refs)
        renamed_context["subject"]["row_kind"] = "l1_split"
        renamed_context["subject"]["derived_from_split"] = True
        self.assertIn("renamed_split_not_requirement_recognition",
                      oracle.validate_eligibility(renamed, renamed_context))
        root_evidence, root_context = _eligibility_fixture(
            target="requirement_recognition", decision="REVIEW_CANDIDATE",
            role_refs=["role:evidence:1"], objective_refs=["root:pass"])
        self.assertIn("non_target_evidence_ref",
                      oracle.validate_eligibility(root_evidence, root_context))
        training_on, training_context = _eligibility_fixture(
            target="requirement_recognition", decision="REVIEW_CANDIDATE", **refs)
        training_on["training_eligible"] = True
        self.assertIn("eligibility_training_eligible_must_be_false",
                      oracle.validate_eligibility(training_on, training_context))

    def test_11_required_mutants_red_and_no_training_candidates(self):
        red_ids = [
            "B.3.V04.l1_autonomous_pass_positive",
            "B.3.V01.quarantine_marked_eligible",
            "B.3.V03.not_run_as_negative",
            "B.3.V01.not_run_as_positive",
            "B.3.V03.pass_as_negative",
            "B.3.V03.local_fail_as_positive",
            "B.3.V10.oracle_license_in_visible_input",
            "B.3.a6_row.reject.old_enum_new_version",
            "B.3.a6_bundle.reject.duplicate_action_identity",
            "B.3.a6_row.reject.l2_skip_predecessor",
            "B.3.a6_row.reject.l3_stale_l2_revision",
            "B.3.a6_bundle.reject.file_digest_mismatch",
            "B.3.a6_bundle.reject.scan_not_run",
            "B.4.verification.reject.not_run_as_pass",
            "B.5.measurement.reject.fixture_as_measured",
            "B.5.measurement.reject.estimated_as_measured",
            "B.6.V04.autonomous_decomposition_positive",
            "B.6.V06.scripted_claims_native",
        ]
        for vector_id in red_ids:
            with self.subTest(vector=vector_id):
                vector = self.by_id[vector_id]
                self.assertFalse(vector["expected"]["accepted"])
                result = _dispatch_vector(vector)
                self.assertTrue(_vector_matches(vector, result), (vector_id, result))
                if "errors" in result:
                    self.assertTrue(result["errors"])
        for vector_id in (
                "B.3.a6_consume.reject.formal_scope",
                "B.3.a6_consume.reject.scan_not_run_zero_candidates"):
            result = _dispatch_vector(self.by_id[vector_id])
            self.assertFalse(result["accepted"])
            self.assertEqual(result["rows"], [])
            self.assertEqual(result["candidate_rows"], [])
            self.assertEqual(result["training_rows"], [])
        # New rows/packages keep the explicit three-false boundary.
        for record in (_l0_row(), _l1_row(), _l2_row(), _l3_row(), _exclusion()):
            self.assertIs(record["training_eligible"], False)
            self.assertIs(record["production_enabled"], False)
            self.assertIs(record["formal_export"], False)
        manifest, _, _ = _make_bundle([_l2_row()])
        for flag in ("training_eligible", "production_enabled", "formal_export"):
            self.assertIs(manifest[flag], False)
        self.assertEqual(manifest["formal_admission"], {"status": "not_admitted"})


if __name__ == "__main__":
    unittest.main()
