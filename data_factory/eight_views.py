"""Eight-view training-data generator, offline export adapter and audit.

The generator is read-only: it reuses existing Store raw records/artifacts,
role projections, candidate records, independent verification records, 4b
evaluation samples and 5a FIM samples, then returns self-contained derived
view rows in memory.  It does not create a parallel Store, table or JSONL
store.  Export reuses ``dataset_export.export`` and its closed task_record
schema, with an explicit offline-only layered admission path.
"""
from __future__ import annotations

import copy
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from .common.schema import ROOT, canonical, digest, parse
from .layered_admission import (
    DEFAULT_LAYER_POLICIES,
    VIEW_TYPES,
    LayeredAdmission,
    admit_layered_views,
    layer_policies,
    scan_training_input,
)
from .trace_capture import VIEW_REQUIRED_FIELDS

VERSION = "df-eight-view-generator-0.1"
VIEW_SCHEMA_VERSION = "lw-eight-view-0.1"
EXPORT_SCHEMA_VERSION = "df-offline-layered-export-0.1"
DEFAULT_ARM = "eight-views"

LAYER_FOR_VIEW = {
    "INTERACTION": ("L0",),
    "GROUNDING": ("L1",),
    "REASONING": ("L2",),
    "IMPLEMENTATION-FIM": ("L3",),
    "REVERSE_TRANSLATION": ("L2",),
    "RECOVERY": ("L1", "L2", "L3"),
    "DELIVERY": ("L0",),
    "REVIEW-PREFERENCE": ("L0", "L1", "L2", "L3"),
}

TASK_TYPE_FOR_VIEW = {
    "INTERACTION": "reasoning_action",
    "GROUNDING": "semantic",
    "REASONING": "reasoning_action",
    "IMPLEMENTATION-FIM": "reasoning_action",
    "REVERSE_TRANSLATION": "semantic",
    "RECOVERY": "recovery",
    "DELIVERY": "structural",
    "REVIEW-PREFERENCE": "preference",
}

DEFAULT_TASK_VERSIONS = {
    "profile": "eight-views/0.1",
    "validator": "offline-independent-validation/0.1",
    "catalog": "eight-view-catalog/0.1",
    "provider": "offline-eight-view",
    "prompt": "eight-view-template/0.1",
    "schema": VIEW_SCHEMA_VERSION,
    "scorer": "offline-layered-admission/0.1",
}

_FIM_ALLOWED_VISIBLE_KEYS = (
    "task", "instruction", "prefix", "suffix", "source_metadata", "edit_region",
    "masker", "masked_source", "dependencies", "public_contract", "query_catalog",
    "query_protocol", "cache", "tool_availability", "fallback", "output_contract",
    "condition",
)


def _code_digest():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def _source_versions(source_view=None):
    versions = copy.deepcopy((source_view or {}).get("versions")) if isinstance(source_view, dict) else None
    required = ("mode", "profile", "template", "policy", "catalog", "code")
    if isinstance(versions, dict) and all(
            isinstance(versions.get(key), str) and versions[key].strip() for key in required):
        versions.setdefault("code_digest", versions["code"])
        return versions
    code = _code_digest()
    return {
        "mode": "eight-views/0.1",
        "profile": "python-3.12:r3",
        "template": "eight-view-chat-template/0.1",
        "policy": "layered-offline-admission/0.1",
        "catalog": "eight-view-catalog/0.1",
        "code": code,
        "code_digest": code,
    }


def _raw_rows_with_ids(store):
    if store is None:
        return []
    try:
        connection = store.connect()
        try:
            rows = connection.execute(
                "SELECT id, payload FROM records WHERE channel=? ORDER BY id", ("raw",)
            ).fetchall()
        finally:
            connection.close()
        result = []
        for record_id, payload in rows:
            value = parse(payload) if isinstance(payload, str) else payload
            if isinstance(value, dict):
                result.append((str(record_id), value))
        return result
    except Exception:
        try:
            return [(row.get("record_id") or row.get("id") or "raw:" + digest(row), row)
                    for row in store.records("raw") if isinstance(row, dict)]
        except Exception:
            return []


def _role_work_index(store):
    index = {}
    if store is None:
        return index
    try:
        connection = store.connect()
        try:
            rows = connection.execute(
                "SELECT run_id, work_item_id, task_id, role, node_id, invocation_id, revision "
                "FROM role_work").fetchall()
        finally:
            connection.close()
        for run_id, work_id, task_id, role, node_id, invocation_id, revision in rows:
            value = {"work_item_id": work_id, "revision": revision, "node_id": node_id}
            index[("invocation", str(invocation_id))] = value
            index[("task_role", str(run_id), str(task_id), str(role))] = value
            index[("task_role_inv", str(run_id), str(task_id), str(role), str(invocation_id))] = value
    except Exception:
        pass
    return index


def _work_item_identity(view, index):
    run = str(view.get("run") or view.get("run_id") or "unknown")
    task = str(view.get("task_id") or view.get("node") or "unknown")
    role = str(view.get("source_role") or view.get("role") or view.get("layer") or "unknown")
    invocation = str(view.get("invocation_id") or view.get("invocation") or "unknown")
    for key in (("task_role_inv", run, task, role, invocation),
                ("task_role", run, task, role),
                ("invocation", invocation)):
        found = index.get(key)
        if found:
            return found["work_item_id"], found.get("revision") or "initial", "store.role_work"
    return ("eight-work:" + digest([run, task, role, invocation]), "initial",
            "derived_invocation_identity")


def _read_ref(store, ref):
    if store is None or not isinstance(ref, str) or len(ref) != 64:
        return None
    try:
        return store.read(ref)
    except Exception:
        return None


def _canonical_text(value):
    return value if isinstance(value, str) else canonical(value)


def _projection_from_ref(store, ref):
    value = _read_ref(store, ref)
    if not isinstance(value, dict):
        return None, None
    if isinstance(value.get("projection"), dict):
        return copy.deepcopy(value["projection"]), value
    visible = value.get("visible")
    if isinstance(visible, dict):
        projection = visible.get("projection") if isinstance(visible.get("projection"), dict) else visible
        return copy.deepcopy(projection), value
    return copy.deepcopy(value), value


def _license_and_contamination(source, sample=None):
    if isinstance(sample, dict):
        license_row = sample.get("license") if isinstance(sample.get("license"), dict) else {}
        contamination_row = sample.get("contamination") if isinstance(sample.get("contamination"), dict) else {}
    else:
        license_row = source.get("license") if isinstance(source.get("license"), dict) else {}
        contamination_row = source.get("contamination") if isinstance(source.get("contamination"), dict) else {}
        if isinstance(license_row, str):
            license_row = {"decision": license_row}
        if isinstance(contamination_row, str):
            contamination_row = {"status": contamination_row}
    decision = str(license_row.get("decision") or source.get("license") or "").lower()
    hard_block = bool(license_row.get("hard_block"))
    if hard_block or decision in {"blocked", "rejected", "denied"}:
        license_value = "denied"
    elif decision in {"allowed", "local_authored_offline_only"}:
        license_value = "allowed" if decision == "allowed" else "offline_only"
    else:
        license_value = "offline_only"
    license_evidence = {
        "authority": "eight-view-generation",
        "source_decision": decision or "UNSPECIFIED",
        "formal_training_allowed": False,
        "source_evidence_refs": list(license_row.get("evidence_refs") or []),
        "hard_block": hard_block,
    }
    if source.get("license_evidence"):
        license_evidence["source_license_evidence"] = copy.deepcopy(source.get("license_evidence"))
    contamination_status = str(contamination_row.get("status") or source.get("contamination") or "").lower()
    if contamination_status in {"excluded", "dirty", "contaminated", "blocked", "excluded_by_exclusion_v0_1"}:
        contamination_value = "excluded"
    elif contamination_status == "clean":
        contamination_value = "clean"
    else:
        contamination_value = "UNKNOWN"
    contamination_evidence = {
        "authority": "eight-view-generation",
        "source_status": contamination_status or "UNSPECIFIED",
        "formal_clearance": False,
        "matches": copy.deepcopy(contamination_row.get("matches") or []),
        "exclusion_table_sha256": contamination_row.get("exclusion_table_sha256"),
    }
    if source.get("contamination_evidence"):
        contamination_evidence["source_contamination_evidence"] = copy.deepcopy(
            source.get("contamination_evidence"))
    return license_value, license_evidence, contamination_value, contamination_evidence


def _source_lineage(source, *, source_ref=None, source_group_id=None,
                    supervision_key=None, task_id=None, trajectory_id=None,
                    extra_refs=()):
    refs = list(source.get("source_refs") or []) if isinstance(source, dict) else []
    all_refs = []
    for ref in [*refs, *list(extra_refs or ())]:
        if isinstance(ref, (dict, str)):
            all_refs.append(copy.deepcopy(ref))
    repo_value = commit_value = path_value = symbol_value = None
    for ref in all_refs:
        if isinstance(ref, dict):
            repo_value = ref.get("repo") or repo_value
            commit_value = ref.get("commit") or commit_value
            path_value = ref.get("path") or path_value
            symbol_value = ref.get("symbol") or symbol_value
            source_group_id = source_group_id or ref.get("source_group_id")
            supervision_key = supervision_key or ref.get("supervision_key")
    task_id = str(task_id or source.get("task_id") or source.get("task") or "task")
    source_group_id = source_group_id or source.get("source_group_id")
    family = (source_group_id
              or (":".join(item for item in (repo_value, path_value, symbol_value) if item)
                  if repo_value or path_value else None)
              or ("family:" + task_id))
    lineage_values = []
    if repo_value:
        lineage_values.append(repo_value.strip().lower().rstrip("/").removesuffix(".git"))
    else:
        lineage_values.append("source:" + str(family))
    clone_hashes = list(source.get("clone_hashes") or []) if isinstance(source, dict) else []
    if not clone_hashes:
        if source_group_id:
            clone_hashes = [str(source_group_id)]
        elif repo_value or commit_value or path_value:
            clone_hashes = [digest([repo_value, commit_value, path_value, symbol_value])]
        else:
            clone_hashes = [digest([task_id, family])]
    trajectory = str(trajectory_id or source.get("trajectory_id") or task_id)
    supervision_key = supervision_key or digest([
        task_id, str(source.get("candidate_id") or ""),
        source.get("invocation") or source.get("invocation_id") or ""])
    return {
        "source_refs": all_refs,
        "lineage": lineage_values,
        "clone_hashes": clone_hashes,
        "task_family": str(family),
        "source_group_id": source_group_id,
        "supervision_key": str(supervision_key),
        "trajectory_id": trajectory,
    }


def _verification_from_record(record, store=None):
    if not isinstance(record, dict):
        return None
    kind = str(record.get("kind") or "")
    if kind == "real-repo-independent-verification":
        return {
            "status": str(record.get("status") or "UNKNOWN").upper(),
            "executed": bool(record.get("executed")),
            "authority": record.get("authority") or "independent_validator",
            "scope": "candidate_output",
            "verifier": record.get("version") or "real_repo_teacher.verify_candidate",
            "task_id": record.get("task_id"),
            "role": record.get("role"),
            "candidate_id": record.get("candidate_id"),
            "evidence_refs": [record["evidence_ref"]] if record.get("evidence_ref") else [],
            "checks": copy.deepcopy(record.get("checks") or {}),
            "reason": record.get("reason"),
            "test_result": copy.deepcopy(record.get("test_result")),
        }
    if kind == "layered-verification-result":
        test_result = record.get("test_result") if isinstance(record.get("test_result"), dict) else {}
        accepted = record.get("accepted") is True and str(record.get("status") or "").upper() == "PASS"
        checks = {
            "test_pass": bool(accepted and str(test_result.get("status") or "").upper() == "PASS"),
            "stage": record.get("stage"),
            "error_code": record.get("error_code"),
            "snapshot_digest": record.get("snapshot_digest"),
            "patch_digest": record.get("patch_digest"),
        }
        return {
            "status": str(record.get("status") or "UNKNOWN").upper(),
            "executed": bool(test_result or record.get("status") in {"PASS", "FAIL"}),
            "authority": "runtime_independent_verifier",
            "scope": "candidate_output",
            "verifier": "runtime.L3PatchVerifier",
            "task_id": record.get("target") or record.get("task_id"),
            "role": record.get("role") or "L3",
            "candidate_id": record.get("attempt_id"),
            "evidence_refs": [record["evidence_ref"]] if record.get("evidence_ref") else [],
            "checks": checks,
            "reason": record.get("reason"),
            "test_result": copy.deepcopy(test_result),
        }
    if kind == "bidirectional-independent-verification":
        stage = str(record.get("stage") or "")
        test_result = record.get("test_result") if isinstance(record.get("test_result"), dict) else {}
        executed = bool(record.get("executed"))
        authority = record.get("authority")
        if stage == "L3" and str(test_result.get("status") or "").upper() == "PASS" and test_result.get("cases"):
            executed = executed or record.get("executed") is not False
            authority = authority or "runtime_independent_verifier"
        if not authority:
            verifier = str(record.get("verifier") or "")
            authority = verifier if "independent" in verifier.lower() else None
        checks = {}
        if str(test_result.get("status") or "").upper() == "PASS":
            checks["test_pass"] = True
        return {
            "status": str(record.get("status") or "UNKNOWN").upper(),
            "executed": executed,
            "authority": authority,
            "scope": "candidate_output",
            "verifier": record.get("verifier"),
            "task_id": record.get("task_id"),
            "role": record.get("role") or ("L3" if stage == "L3" else None),
            "candidate_id": record.get("candidate_id"),
            "evidence_refs": [record["evidence_ref"]] if record.get("evidence_ref") else [],
            "checks": checks,
            "reason": record.get("reason"),
            "test_result": copy.deepcopy(test_result),
        }
    if ("status" in record and "executed" in record
            and record.get("authority") == "independent_validator"):
        return {
            "status": str(record.get("status") or "UNKNOWN").upper(),
            "executed": record.get("executed") is True,
            "authority": "independent_validator",
            "scope": record.get("scope") or "candidate_output",
            "verifier": record.get("verifier") or "fixture-independent-validator",
            "task_id": record.get("task_id"),
            "role": record.get("role"),
            "candidate_id": record.get("candidate_id"),
            "evidence_refs": [record["evidence_ref"]] if record.get("evidence_ref") else [],
            "checks": copy.deepcopy(record.get("checks") or {}),
            "reason": record.get("reason"),
        }
    return None


def _verification_for_candidate(view, candidate_rows, verification_rows, store):
    candidate_ids = set()
    for value in (view.get("candidate_id"), view.get("selected_candidate_id")):
        if isinstance(value, str) and value:
            candidate_ids.add(value)
    for value in view.get("candidate_ids") or []:
        if isinstance(value, str) and value:
            candidate_ids.add(value)
    for row in candidate_rows or []:
        if isinstance(row, dict) and isinstance(row.get("candidate_id"), str):
            candidate_ids.add(row["candidate_id"])
    task_id = str(view.get("task_id") or view.get("node") or "")
    role = str(view.get("role") or view.get("source_role") or "")
    ordered = []
    for _record_id, record in verification_rows:
        normalized = _verification_from_record(record, store)
        if normalized is None:
            continue
        if normalized.get("candidate_id") and candidate_ids and normalized["candidate_id"] not in candidate_ids:
            continue
        if normalized.get("task_id") and task_id and str(normalized["task_id"]) != task_id:
            continue
        if normalized.get("role") and role and str(normalized["role"]) != role:
            continue
        if normalized.get("candidate_id") in candidate_ids:
            ordered.append(normalized)
    if not ordered:
        for _record_id, record in verification_rows:
            normalized = _verification_from_record(record, store)
            if normalized is None:
                continue
            if normalized.get("task_id") and task_id and str(normalized["task_id"]) != task_id:
                continue
            if normalized.get("role") and role and str(normalized["role"]) != role:
                continue
            if normalized.get("candidate_id") and candidate_ids and normalized["candidate_id"] not in candidate_ids:
                continue
            ordered.append(normalized)
    preferred = view.get("candidate_id") or view.get("selected_candidate_id")
    ordered.sort(key=lambda row: (
        bool(preferred) and row.get("candidate_id") != preferred,
        row.get("status") != "PASS", not row.get("executed"), row.get("status") or ""))
    return ordered[0] if ordered else {
        "status": "MISSING", "executed": False, "authority": None,
        "scope": "candidate_output", "evidence_refs": [], "checks": {},
    }


def _soft_evaluation_summary(view, candidate_ids, raw_rows):
    reported = view.get("soft_evaluation")
    refs = []
    summaries = []
    for record_id, record in raw_rows:
        if record.get("kind") != "role-soft-evaluation-4b":
            continue
        cid = record.get("candidate_id")
        if candidate_ids and cid not in candidate_ids:
            continue
        refs.append(record_id)
        summaries.append({
            "evaluation_ref": record_id,
            "candidate_id": cid,
            "quality_aggregate": copy.deepcopy(record.get("quality_aggregate")),
            "alignment_aggregate": copy.deepcopy(record.get("alignment_aggregate")),
            "admission_status": (record.get("admission") or {}).get("status"),
            "training_eligible": False,
        })
    if isinstance(reported, dict):
        status = reported.get("status") or ("SCORED" if summaries else "UNSCORED")
        for row in reported.get("evaluations") or []:
            if isinstance(row, dict):
                summaries.append({
                    "evaluation_ref": row.get("record_ref") or row.get("evaluation_id"),
                    "candidate_id": row.get("candidate_id"),
                    "quality_aggregate": copy.deepcopy(row.get("quality_aggregate")),
                    "alignment_aggregate": copy.deepcopy(row.get("alignment_aggregate")),
                    "admission_status": (row.get("admission") or {}).get("status"),
                    "training_eligible": False,
                })
                if row.get("record_ref"):
                    refs.append(row["record_ref"])
        return {
            "status": status,
            "gate": False,
            "does_not_change_admission": True,
            "evaluation_refs": list(dict.fromkeys(item for item in refs if item)),
            "evaluations": summaries,
        }
    return {
        "status": "SCORED" if summaries else "UNSCORED",
        "gate": False,
        "does_not_change_admission": True,
        "evaluation_refs": list(dict.fromkeys(refs)),
        "evaluations": summaries,
    }


def _source_view_is_model_generated(view, trajectory):
    if isinstance(view.get("model_generated"), bool):
        return view["model_generated"]
    if isinstance(trajectory, dict) and isinstance(trajectory.get("model_generated"), bool):
        return trajectory["model_generated"]
    if isinstance(view.get("teacher_generation"), dict) and isinstance(
            view["teacher_generation"].get("model_generated"), bool):
        return view["teacher_generation"]["model_generated"]
    separation = view.get("separation") if isinstance(view.get("separation"), dict) else {}
    teacher = separation.get("teacher_generation") if isinstance(separation.get("teacher_generation"), dict) else {}
    if isinstance(teacher.get("model_generated"), bool):
        return teacher["model_generated"]
    if view.get("runtime_assembled") is True:
        return False
    return bool(view.get("raw_ref") or view.get("expanded_ref") or trajectory)


def _is_deterministic_delivery(view, trajectory):
    text = canonical(view) + canonical(trajectory or {})
    lowered = text.casefold()
    return ("deterministic_delivery" in lowered or "deterministic-delivery" in lowered
            or "operator-verified-projection" in lowered or "runtime-tool" in lowered)


def _content_kind(view, store):
    for ref in (view.get("expanded_ref"), view.get("raw_ref")):
        value = _read_ref(store, ref)
        if isinstance(value, dict):
            if isinstance(value.get("kind"), str):
                return value["kind"]
            content = value.get("content")
            if isinstance(content, dict) and isinstance(content.get("kind"), str):
                return content["kind"]
        elif isinstance(value, str):
            try:
                parsed = json.loads(value)
            except ValueError:
                continue
            if isinstance(parsed, dict) and isinstance(parsed.get("kind"), str):
                return parsed["kind"]
    return ""


def _infer_view_type(view, trajectory, store, projection):
    explicit = view.get("view_type") or view.get("view_family")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().upper()
    role = str(view.get("role") or (trajectory or {}).get("role") or "")
    call_kind = str(view.get("call_kind") or (trajectory or {}).get("call_kind") or "")
    transport = str(view.get("transport") or (trajectory or {}).get("transport") or "")
    label_scope = str(view.get("label_scope") or "")
    content_kind = _content_kind(view, store)
    recovery = (call_kind in {"repair", "compensation"} or transport == "repair"
                or label_scope == "verified_repair_output"
                or view.get("recovery") is not None)
    if role == "L0":
        if _is_deterministic_delivery(view, trajectory):
            return None
        if content_kind in {"l0_final_delivery"} or call_kind in {"final_delivery", "delivery"}:
            return "DELIVERY"
        return "INTERACTION"
    if role == "L1":
        return "RECOVERY" if recovery else "GROUNDING"
    if role == "L2":
        return "RECOVERY" if recovery else "REASONING"
    if role == "L3":
        if recovery:
            return "RECOVERY"
        if isinstance(projection, dict):
            text = canonical(projection).casefold()
            if "fim" in text or ("prefix" in text and "suffix" in text):
                return "IMPLEMENTATION-FIM"
        return None
    return None


def _visible_input_for_plan(projection, role, call_input=None):
    visible = {"role": role, "projection": copy.deepcopy(projection)}
    if isinstance(call_input, dict):
        visible_repair = call_input.get("visible") if isinstance(call_input.get("visible"), dict) else {}
        if isinstance(visible_repair.get("failure"), (dict, str)):
            visible["failure"] = copy.deepcopy(visible_repair["failure"])
        if isinstance(visible_repair.get("last_failed_candidate"), (dict, str)):
            visible["last_failed_candidate"] = copy.deepcopy(visible_repair["last_failed_candidate"])
    return visible


def _task_source_refs(source_refs):
    normalized = []
    for ref in source_refs or []:
        if not isinstance(ref, dict):
            continue
        candidate = {key: ref.get(key) for key in
                     ("repo", "commit", "path", "sha256", "line", "end_line")}
        if all(isinstance(candidate[key], str) and candidate[key]
               for key in ("repo", "commit", "path", "sha256")):
            if not isinstance(candidate["line"], int):
                candidate["line"] = 0
            if not isinstance(candidate["end_line"], int):
                candidate["end_line"] = 0
            normalized.append(candidate)
    return normalized


def _make_provenance(*, view, source_view, trajectory, verification, soft_eval,
                     model_generated, tool_refs, runtime_summary):
    teacher = view.get("teacher_generation") if isinstance(view.get("teacher_generation"), dict) else None
    if teacher is None:
        separation = view.get("separation") if isinstance(view.get("separation"), dict) else {}
        teacher = separation.get("teacher_generation") if isinstance(separation.get("teacher_generation"), dict) else {}
    teacher = copy.deepcopy(teacher)
    teacher["model_generated"] = bool(model_generated)
    teacher.setdefault("raw_refs", [])
    teacher.setdefault("provider", view.get("provider"))
    teacher.setdefault("model", view.get("model"))
    teacher.setdefault("sampling", copy.deepcopy(view.get("sampling") or view.get("sampling_snapshot")))
    teacher.setdefault("teacher_generation_is_not_runtime_assembly", True)
    runtime = copy.deepcopy(runtime_summary or {})
    runtime["model_generated"] = False
    runtime["runtime_assembled"] = bool(
        runtime.get("runtime_assembled", view.get("runtime_assembled", True)))
    runtime["contains_supervision"] = False
    tool = {
        "refs": list(dict.fromkeys(tool_refs or ())),
        "teacher_generated": False,
        "runtime_observed": bool(tool_refs),
    }
    return {
        "teacher_generation": teacher,
        "runtime_assembly": runtime,
        "tool_observation": tool,
        "independent_verification": copy.deepcopy(verification or {}),
        "soft_evaluation": copy.deepcopy(soft_eval or {
            "status": "UNSCORED", "gate": False, "does_not_change_admission": True,
            "evaluation_refs": [], "evaluations": [],
        }),
        "admission": {
            "state": "PENDING", "status": "NOT_ADMITTED", "training_eligible": False,
            "formal_export_allowed": False, "formal_admission": "unchanged", "reasons": [],
        },
    }


def _make_view(*, view_type, layer, source_view, source_view_ref, task_id, node,
               invocation_id, candidate_id, candidate_ids, work_item_id, revision,
               projection_ref, raw_ref, expanded_ref, check_refs, input_data,
               output_text, versions, lineage_info, tool_observation_refs,
               verification, soft_eval, license_value, license_evidence,
               contamination_value, contamination_evidence, model_generated,
               label_scope, mode="synthetic-fixture", condition=None,
               parent_view_ref=None, source_parent_ref=None, request_id=None,
               recovery=None, preference=None, fim=None, work_item_source="derived"):
    run = str(source_view.get("run") or source_view.get("run_id") or "offline-eight-view")
    origin = str(source_view.get("origin") or node)
    input_digest = digest(input_data)
    output_digest = digest(output_text)
    record_id = "lw-eight-view:" + digest([
        view_type, layer, str(task_id), str(invocation_id), str(candidate_id),
        output_digest, condition or "", source_view_ref or "",
    ])
    visible_prompt = {"role": layer, "input": copy.deepcopy(input_data)}
    prompt_reasons = scan_training_input(visible_prompt, forbidden_texts=(
        [output_text] if view_type == "IMPLEMENTATION-FIM" and isinstance(output_text, str) else []
    ))
    assignment = {
        "target_absent_from_input": not prompt_reasons,
        "visible_fields": sorted(input_data.keys()) if isinstance(input_data, dict) else [],
        "input_digest": input_digest,
        "output_digest": output_digest,
        "loss_scope": "target_only" if view_type == "IMPLEMENTATION-FIM" else "completion_only",
        "leak_scan_reasons": prompt_reasons,
    }
    association = {
        "run_id": run,
        "task_id": str(task_id),
        "work_item_id": str(work_item_id),
        "work_item_source": work_item_source,
        "node": str(node),
        "invocation_id": str(invocation_id),
        "candidate_id": str(candidate_id),
        "candidate_refs": list(dict.fromkeys(candidate_ids or [candidate_id])),
        "parent_view_ref": parent_view_ref,
        "source_parent_ref": source_parent_ref,
        "request_id": request_id,
        "revision": str(revision),
        "source_view_ref": source_view_ref,
    }
    null_reasons = {}
    if parent_view_ref is None:
        null_reasons["parent"] = "root_for_offline_training_view"
    if request_id is None:
        null_reasons["request_id"] = "no_request_bound_to_source"
    if projection_ref is None:
        null_reasons["projection_ref"] = "source_has_no_projection_ref"
    if raw_ref is None:
        null_reasons["raw_ref"] = "source_has_no_raw_model_ref"
    if expanded_ref is None:
        null_reasons["expanded_ref"] = "source_has_no_expanded_ref"
    if not check_refs:
        null_reasons["check_refs"] = (
            "missing_independent_verification"
            if verification.get("status") in (None, "MISSING")
            else "verification_ref_not_available")
    provenance = _make_provenance(
        view=source_view, source_view=source_view, trajectory=None,
        verification=verification, soft_eval=soft_eval,
        model_generated=model_generated, tool_refs=tool_observation_refs,
        runtime_summary={
            "projection_ref": projection_ref,
            "runtime_assembled": bool(source_view.get("runtime_assembled", True)),
            "session_policy_excluded_from_input": True,
        })
    view = {
        "schema_version": VIEW_SCHEMA_VERSION,
        "kind": "lw-view-record",
        "version": "lw-view-01",
        "record_id": record_id,
        "view_type": view_type,
        "layer": layer,
        "purpose": "training",
        "training_eligible": False,
        "arm": DEFAULT_ARM,
        "source_arm": source_view.get("arm"),
        "run": run,
        "run_id": run,
        "node": str(node),
        "origin": origin,
        "parent": None,
        "parent_refs": [parent_view_ref] if parent_view_ref else [],
        "parent_view_ref": parent_view_ref,
        "source_parent_ref": source_parent_ref,
        "invocation": str(invocation_id),
        "invocation_id": str(invocation_id),
        "projection_ref": projection_ref,
        "raw_ref": raw_ref,
        "expanded_ref": expanded_ref,
        "event_ref": source_view.get("event_ref"),
        "check_refs": list(dict.fromkeys(check_refs or ())),
        "source_refs": copy.deepcopy(lineage_info.get("source_refs") or []),
        "versions": copy.deepcopy(versions),
        "null_reasons": null_reasons,
        "task_id": str(task_id),
        "node_id": str(node),
        "trajectory_id": str(lineage_info.get("trajectory_id") or task_id),
        "lineage": list(lineage_info.get("lineage") or []),
        "clone_hashes": list(lineage_info.get("clone_hashes") or []),
        "task_family": str(lineage_info.get("task_family") or task_id),
        "source_group_id": lineage_info.get("source_group_id"),
        "supervision_key": str(lineage_info.get("supervision_key") or record_id),
        "split": source_view.get("split") if source_view.get("split") in {"train", "validation", "test"} else None,
        "independent_supervision": bool(source_view.get("independent_supervision", True)),
        "duplicate_supervision": bool(source_view.get("duplicate_supervision", False)),
        "work_item_id": str(work_item_id),
        "work_item_source": work_item_source,
        "candidate_id": str(candidate_id),
        "candidate_refs": list(dict.fromkeys(candidate_ids or [candidate_id])),
        "request_id": request_id,
        "revision": str(revision),
        "source_view_ref": source_view_ref,
        "source_role": layer,
        "model_generated": bool(model_generated),
        "label_scope": label_scope,
        "mode": mode,
        "condition": condition,
        "input_data": copy.deepcopy(input_data),
        "output_text": output_text,
        "input_ref": projection_ref or input_digest,
        "output_ref": raw_ref or expanded_ref or output_digest,
        "input_digest": input_digest,
        "output_digest": output_digest,
        "supervision": {
            "input_ref": projection_ref or input_digest,
            "output_ref": raw_ref or expanded_ref or output_digest,
            "input_digest": input_digest,
            "output_digest": output_digest,
            "loss_scope": assignment["loss_scope"],
            "visible_fields": assignment["visible_fields"],
            "self_contained": True,
            "training_eligible": False,
            "formal_export_allowed": False,
        },
        "assignment": assignment,
        "association": association,
        "provenance": provenance,
        "teacher_generation": copy.deepcopy(provenance["teacher_generation"]),
        "runtime_assembly": copy.deepcopy(provenance["runtime_assembly"]),
        "tool_observation": copy.deepcopy(provenance["tool_observation"]),
        "independent_verification": copy.deepcopy(verification),
        "soft_evaluation": copy.deepcopy(provenance["soft_evaluation"]),
        "admission": copy.deepcopy(provenance["admission"]),
        "license": license_value,
        "license_evidence": license_evidence,
        "contamination": contamination_value,
        "contamination_evidence": contamination_evidence,
        "formal_export": False,
        "offline_only": True,
    }
    if recovery is not None:
        view["recovery"] = copy.deepcopy(recovery)
    if preference is not None:
        view["preference"] = copy.deepcopy(preference)
    if fim is not None:
        view["fim"] = copy.deepcopy(fim)
    for field in VIEW_REQUIRED_FIELDS:
        if field not in view:
            raise ValueError("derived view missing required field: " + field)
    return view


def _source_is_fixture(view, raw_rows):
    provider = str(view.get("provider") or "").lower()
    if provider and ("fixture" in provider or provider in {"offline", "offline-fixture", "mock"}):
        return True
    separation = view.get("separation") if isinstance(view.get("separation"), dict) else {}
    teacher = view.get("teacher_generation") if isinstance(view.get("teacher_generation"), dict) else {}
    teacher_provider = str(teacher.get("provider") or
                           (separation.get("teacher_generation") or {}).get("provider") or "").lower()
    if teacher_provider and ("fixture" in teacher_provider or teacher_provider in {"offline", "offline-fixture", "mock"}):
        return True
    text = canonical(view).casefold()
    if "fixture-model" in text or '"provider":"fixture"' in text.replace(" ", ""):
        return True
    run_id = str(view.get("run") or view.get("run_id") or "")
    task_id = str(view.get("task_id") or view.get("node") or "")
    for _rid, row in raw_rows:
        if row.get("kind") == "trace-ledger-call" and str(row.get("run_id")) == run_id and str(row.get("task_id")) == task_id:
            call_provider = str(row.get("provider") or "").lower()
            if "fixture" in call_provider:
                return True
    return False


def _public_context_from_projection(projection):
    constraints = projection.get("constraints") if isinstance(projection.get("constraints"), list) else []
    chunks = []
    for constraint in constraints:
        if not isinstance(constraint, str):
            continue
        if constraint.startswith("public_context[") and ": " in constraint:
            chunks.append(constraint.split(": ", 1)[1])
    if chunks:
        try:
            value = json.loads("".join(chunks))
            if isinstance(value, dict):
                return value
        except ValueError:
            pass
    if isinstance(projection.get("public_context"), dict):
        return copy.deepcopy(projection["public_context"])
    return {}


def _fim_visible_from_projection(projection):
    if not isinstance(projection, dict):
        return None
    visible = {}
    public_context = _public_context_from_projection(projection)
    for key in _FIM_ALLOWED_VISIBLE_KEYS:
        if key in public_context:
            visible[key] = copy.deepcopy(public_context[key])
    source_context = projection.get("source_context")
    region = projection.get("region") if isinstance(projection.get("region"), dict) else {}
    if isinstance(source_context, str) and source_context:
        lines = []
        for row in source_context.splitlines():
            if ": " in row:
                number, text = row.split(": ", 1)
                try:
                    lines.append((int(number), text))
                except ValueError:
                    continue
        if lines:
            start = region.get("start_line")
            end = region.get("end_line")
            visible.update({
                "prefix": "\n".join(text for number, text in lines
                                     if isinstance(start, int) and number < start),
                "suffix": "\n".join(text for number, text in lines
                                     if isinstance(end, int) and number > end),
                "edit_region": copy.deepcopy(region),
                "path": projection.get("path"),
                "node_id": projection.get("node_id"),
            })
    for key in ("prefix", "suffix", "masker", "masked_source", "edit_region", "path", "symbol"):
        if key in projection and key not in visible:
            visible[key] = copy.deepcopy(projection[key])
    if "prefix" not in visible and "suffix" not in visible:
        return None
    visible["kind"] = "fim_visible_input"
    return visible


def _fim_info_from_visible(visible, target, output_value=None):
    prefix = visible.get("prefix") if isinstance(visible, dict) else None
    suffix = visible.get("suffix") if isinstance(visible, dict) else None
    masker = visible.get("masker") if isinstance(visible, dict) else None
    return {
        "prefix_digest": digest(prefix) if isinstance(prefix, str) else None,
        "suffix_digest": digest(suffix) if isinstance(suffix, str) else None,
        "masker": masker,
        "target_sha256": hashlib.sha256(target.encode("utf-8")).hexdigest() if isinstance(target, str) else None,
        "target_absent_from_input": (
            not isinstance(target, str) or not isinstance(visible, dict)
            or target not in canonical(visible)),
        "visible_keys": sorted(visible.keys()) if isinstance(visible, dict) else [],
    }


def _fim_view_from_sample(sample, *, sample_kind, base_sample=None, parent_view_ref=None,
                          base_view_ref=None):
    if not isinstance(sample, dict):
        return None, "invalid_fim_sample"
    if sample_kind not in {"fim_sample", "fim_condition_variant"}:
        return None, "invalid_fim_sample"
    visible_raw = sample.get("model_visible") if isinstance(sample.get("model_visible"), dict) else {}
    private = sample.get("private") if isinstance(sample.get("private"), dict) else {}
    target = private.get("target_text")
    if not isinstance(target, str):
        return None, "missing_fim_target"
    visible = {key: copy.deepcopy(visible_raw[key])
               for key in _FIM_ALLOWED_VISIBLE_KEYS if key in visible_raw}
    visible["kind"] = "fim_visible_input"
    prefix = visible_raw.get("prefix")
    suffix = visible_raw.get("suffix")
    masker = visible_raw.get("masker") or "# DF_FIM_MASK"
    visible.setdefault("prefix", prefix)
    visible.setdefault("suffix", suffix)
    visible.setdefault("masker", masker)
    leak = scan_training_input(visible, forbidden_texts=[target])
    snapshot = private.get("source_snapshot") if isinstance(private.get("source_snapshot"), dict) else {}
    checks = {
        "target_absent_from_visible": not leak,
        "prefix_suffix_target_reconstruct": (
            isinstance(prefix, str) and isinstance(suffix, str)
            and prefix + target + suffix == snapshot.get("source_text")),
        "target_sha256_matches": (
            private.get("target_sha256") == hashlib.sha256(target.encode("utf-8")).hexdigest()),
    }
    if sample_kind == "fim_sample":
        try:
            from .real_repo_fim import verify_fim_sample
            verified = verify_fim_sample(sample, repo_root=ROOT)
            checks["fixed_git_snapshot_consistent"] = bool(verified.get("consistent"))
            if verified.get("reasons"):
                checks["fixed_git_reasons"] = list(verified["reasons"])
        except Exception as error:
            checks["fixed_git_snapshot_consistent"] = False
            checks["verify_error_type"] = type(error).__name__
    else:
        checks["fixed_git_snapshot_consistent"] = bool(base_sample is not None)
    status = "PASS" if all(checks.get(key) is True for key in (
        "target_absent_from_visible", "prefix_suffix_target_reconstruct",
        "target_sha256_matches", "fixed_git_snapshot_consistent")) else "FAIL"
    checks["test_pass"] = status == "PASS"
    verification = {
        "status": status,
        "executed": True,
        "authority": "fixed_git_snapshot",
        "scope": "fixed_source_integrity",
        "verifier": ("real_repo_fim.verify_fim_sample"
                     if sample_kind == "fim_sample" else "fim_condition_invariant_check"),
        "task_id": sample.get("sample_id") or sample.get("variant_id"),
        "role": "L3",
        "candidate_id": "fim-target:" + hashlib.sha256(target.encode("utf-8")).hexdigest(),
        "evidence_refs": [digest({"sample_kind": sample_kind, "checks": checks,
                                  "target_sha256": hashlib.sha256(target.encode("utf-8")).hexdigest()})],
        "checks": checks,
        "test_result": {"status": status,
                        "cases": [{"name": "fim_source_integrity", "status": status}]},
        "reason": ("fixed commit FIM source integrity verified"
                   if status == "PASS" else "FIM source integrity failed"),
    }
    sample_id = sample.get("sample_id") or sample.get("variant_id")
    base_id = sample.get("base_sample_id") or (base_sample or {}).get("sample_id") or sample_id
    verification["task_id"] = str(base_id)
    repo, commit, path = sample.get("repo"), sample.get("commit"), sample.get("path")
    source_group = sample.get("source_group_id") or digest([repo, commit, path, sample.get("symbol")])
    lineage_info = {
        "source_refs": [{
            "repo": repo, "commit": commit, "path": path, "symbol": sample.get("symbol"),
            "sha256": snapshot.get("file_text_sha256"),
            "source_group_id": source_group,
            "supervision_key": sample.get("supervision_key"),
            "training_eligible": False,
        }],
        "lineage": [str(repo).strip().lower().rstrip("/").removesuffix(".git") if repo else "source:" + str(source_group)],
        "clone_hashes": [str(source_group)],
        "task_family": str(source_group),
        "source_group_id": source_group,
        "supervision_key": str(sample.get("supervision_key") or digest([repo, commit, path, sample.get("symbol")])),
        "trajectory_id": str(base_id),
    }
    license_value, license_evidence, contamination_value, contamination_evidence = (
        _license_and_contamination({}, sample))
    fim_info = _fim_info_from_visible(visible, target)
    view = _make_view(
        view_type="IMPLEMENTATION-FIM", layer="L3", source_view={},
        source_view_ref=str(sample.get("variant_id") or sample_id),
        task_id=str(base_id), node=str(base_id),
        invocation_id=str(sample.get("variant_id") or sample_id),
        candidate_id=verification["candidate_id"], candidate_ids=[verification["candidate_id"]],
        work_item_id="fim-work:" + digest([repo, commit, path, base_id]), revision="v1",
        projection_ref=None, raw_ref=None, expanded_ref=None, check_refs=[],
        input_data=visible, output_text=target, versions=_source_versions({}),
        lineage_info=lineage_info, tool_observation_refs=[],
        verification=verification,
        soft_eval={"status": "UNSCORED", "gate": False,
                   "does_not_change_admission": True,
                   "evaluation_refs": [], "evaluations": []},
        license_value=license_value, license_evidence=license_evidence,
        contamination_value=contamination_value,
        contamination_evidence=contamination_evidence,
        model_generated=False, label_scope="fixed_source_fim_target",
        mode=("real" if repo and commit else "synthetic-fixture"),
        condition=sample.get("condition"), parent_view_ref=parent_view_ref,
        source_parent_ref=base_view_ref, request_id=None,
        fim=fim_info, work_item_source="fixed_repository_source",
    )
    view["fim"]["sample_id"] = sample_id
    view["fim"]["base_sample_id"] = base_id
    return view, None


def _view_from_candidate_source(view, source_view_ref, trajectory, store, raw_rows,
                                verification_rows, role_work_index, view_type, layer):
    role = str(view.get("role") or (trajectory or {}).get("role") or layer)
    task_id = str(view.get("task_id") or view.get("node")
                  or (trajectory or {}).get("node_id") or "task")
    node = str(view.get("node") or view.get("task_id")
               or (trajectory or {}).get("node_id") or task_id)
    invocation_id = str(view.get("invocation_id") or view.get("invocation")
                        or (trajectory or {}).get("invocation_id") or "invocation")
    projection_ref = view.get("projection_ref") or (trajectory or {}).get("projection_ref")
    projection, call_input = _projection_from_ref(store, projection_ref)
    if projection is None:
        projection_ref = (trajectory or {}).get("projection_ref")
        projection, call_input = _projection_from_ref(store, projection_ref)
    raw_ref = view.get("raw_ref") or (trajectory or {}).get("raw_ref")
    expanded_ref = view.get("expanded_ref") or (trajectory or {}).get("expanded_ref")
    if expanded_ref is None and view.get("message_ref"):
        expanded_ref = view.get("message_ref")
    if raw_ref is None and isinstance(view.get("teacher_generation"), dict):
        model_refs = view["teacher_generation"].get("raw_model_refs") or []
        if model_refs:
            raw_ref = model_refs[0]
    raw_value = _read_ref(store, raw_ref)
    expanded_value = _read_ref(store, expanded_ref)
    if raw_value is None and expanded_value is not None:
        raw_value = expanded_value
    if expanded_value is None and raw_value is not None:
        expanded_value = raw_value
    output_value = expanded_value if expanded_value is not None else raw_value
    if isinstance(output_value, dict) and output_value.get("kind") == "layered_role_message":
        output_value = output_value.get("content")
    output_text = _canonical_text(output_value) if output_value is not None else ""
    if not output_text:
        output_text = "{}"
    if view_type == "IMPLEMENTATION-FIM" and isinstance(output_value, dict):
        candidate_text = output_value.get("replacement") or output_value.get("target_text")
        if isinstance(candidate_text, str):
            output_text = candidate_text

    candidate_rows = [
        row for _rid, row in raw_rows
        if row.get("kind") == "lw-decision-candidate"
        and str(row.get("task_id")) == task_id
        and str(row.get("role")) == role
        and (not row.get("invocation_id") or str(row.get("invocation_id")) == invocation_id)
    ]
    selected_id = view.get("selected_candidate_id")
    if selected_id is None:
        selected_id = next((row.get("candidate_id") for row in candidate_rows
                            if row.get("selected") is True), None)
    candidate_ids = [cid for cid in (view.get("candidate_ids") or []) if isinstance(cid, str)]
    candidate_ids.extend(row.get("candidate_id") for row in candidate_rows
                         if isinstance(row.get("candidate_id"), str))
    if selected_id:
        candidate_ids.insert(0, selected_id)
    candidate_id = selected_id or view.get("candidate_id") or (candidate_ids[0] if candidate_ids else None)
    if not candidate_id:
        candidate_id = "role-output:" + digest([source_view_ref, invocation_id, output_text])
    candidate_ids = list(dict.fromkeys([candidate_id] + candidate_ids))

    verification = _verification_for_candidate(
        dict(view, task_id=task_id, role=role, candidate_ids=candidate_ids,
             candidate_id=candidate_id), candidate_rows, verification_rows, store)
    for ref in view.get("check_refs") or []:
        evidence = _read_ref(store, ref)
        if not isinstance(evidence, dict):
            continue
        normalized = _verification_from_record(evidence, store)
        if not normalized or normalized.get("status") in (None, "MISSING"):
            continue
        if normalized.get("task_id") and str(normalized["task_id"]) != task_id:
            continue
        if normalized.get("role") and str(normalized["role"]) != role:
            continue
        if normalized.get("candidate_id") and normalized["candidate_id"] != candidate_id:
            continue
        existing_refs = list(verification.get("evidence_refs") or [])
        normalized["evidence_refs"] = list(dict.fromkeys(
            existing_refs + [ref] + list(normalized.get("evidence_refs") or [])))
        verification = normalized
        break
    soft_eval = _soft_evaluation_summary(view, candidate_ids, raw_rows)
    tool_refs = []
    if isinstance(view.get("tool_observation"), dict):
        tool_refs.extend(view["tool_observation"].get("observations") or [])
        tool_refs.extend(view["tool_observation"].get("refs") or [])
    if isinstance(view.get("tool_observations"), list):
        tool_refs.extend(view["tool_observations"])
    if isinstance(view.get("separation"), dict):
        tool_refs.extend((view["separation"].get("tool_observation") or {}).get("refs") or [])
    tool_refs = [item.get("observation_ref") or item.get("artifact_ref") or item.get("ref")
                 if isinstance(item, dict) else item for item in tool_refs]
    tool_refs = [item for item in tool_refs if isinstance(item, str) and item]

    lineage_info = _source_lineage(
        view, source_ref=source_view_ref, source_group_id=view.get("source_group_id"),
        supervision_key=view.get("supervision_key"), task_id=task_id,
        trajectory_id=(trajectory or {}).get("trajectory_id") or view.get("trajectory_id"),
        extra_refs=view.get("source_refs") or [],
    )
    work_item_id, work_revision, work_source = _work_item_identity(
        dict(view, task_id=task_id, source_role=role), role_work_index)
    revision = str(view.get("revision") or work_revision or "initial")
    request_id = view.get("request_id")
    source_parent = view.get("parent") or (trajectory or {}).get("parent")
    model_generated = _source_view_is_model_generated(view, trajectory)
    if layer == "L0" and not model_generated:
        return None, "runtime_assembly_not_model_supervision"
    if view_type == "DELIVERY" and not model_generated:
        return None, "runtime_delivery_excluded_not_model_generated"
    visible_input = _visible_input_for_plan(
        projection if isinstance(projection, dict) else {}, role, call_input)
    if view_type == "IMPLEMENTATION-FIM":
        fim_visible = _fim_visible_from_projection(projection or {})
        visible_input = fim_visible or {"role": role, "projection": projection or {}}
    license_value, license_evidence, contamination_value, contamination_evidence = (
        _license_and_contamination(view))
    mode = "synthetic-fixture" if _source_is_fixture(view, raw_rows) else str(view.get("mode") or "real")
    check_refs = list(verification.get("evidence_refs") or [])
    fim_info = (_fim_info_from_visible(visible_input, output_text)
                if view_type == "IMPLEMENTATION-FIM" else None)
    recovery = None
    if view_type == "RECOVERY":
        recovery = {
            "feedback_ref": view.get("feedback_ref") or (
                "feedback:" + digest(view["feedback"])
                if isinstance(view.get("feedback"), (dict, list, str)) else None),
            "parent_candidate_ref": view.get("parent_candidate_id") or source_parent,
            "source_parent_ref": source_parent,
        }
    return _make_view(
        view_type=view_type, layer=layer, source_view=view,
        source_view_ref=source_view_ref, task_id=task_id, node=node,
        invocation_id=invocation_id, candidate_id=candidate_id,
        candidate_ids=candidate_ids, work_item_id=work_item_id,
        revision=revision, projection_ref=projection_ref, raw_ref=raw_ref,
        expanded_ref=expanded_ref, check_refs=check_refs,
        input_data=visible_input, output_text=output_text,
        versions=_source_versions(view), lineage_info=lineage_info,
        tool_observation_refs=tool_refs, verification=verification,
        soft_eval=soft_eval, license_value=license_value,
        license_evidence=license_evidence, contamination_value=contamination_value,
        contamination_evidence=contamination_evidence, model_generated=model_generated,
        label_scope=view.get("label_scope") or ("eight_view_" + view_type.lower()),
        mode=mode, condition=view.get("condition"),
        parent_view_ref=None, source_parent_ref=source_parent,
        request_id=request_id, recovery=recovery, fim=fim_info,
        work_item_source=work_source,
    ), None


def _candidate_value(store, row):
    raw_ref = row.get("raw_ref")
    value = _read_ref(store, raw_ref)
    if value is None:
        value = row.get("raw_output")
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, (dict, list)) else value
        except ValueError:
            return value
    return copy.deepcopy(value)


def _view_from_4b_sample_full(store, sample, record_id, raw_rows, verification_rows,
                               role_work_index, *, view_type):
    better = sample.get("better") if isinstance(sample, dict) else None
    worse = sample.get("worse") if isinstance(sample, dict) else None
    if not isinstance(better, dict) or not isinstance(worse, dict):
        return None, "invalid_4b_sample"
    better_candidate = better.get("candidate") if isinstance(better.get("candidate"), dict) else {}
    worse_candidate = worse.get("candidate") if isinstance(worse.get("candidate"), dict) else {}
    better_id = better_candidate.get("candidate_id")
    worse_id = worse_candidate.get("candidate_id")
    if not better_id or not worse_id:
        return None, "missing_4b_candidate_ids"
    better_row = next((row for _rid, row in raw_rows
                       if row.get("kind") == "lw-decision-candidate"
                       and row.get("candidate_id") == better_id), better_candidate)
    worse_row = next((row for _rid, row in raw_rows
                      if row.get("kind") == "lw-decision-candidate"
                      and row.get("candidate_id") == worse_id), worse_candidate)
    role = str(better_row.get("role") or better_candidate.get("role") or sample.get("role") or "L2")
    layer = role if role in {"L0", "L1", "L2", "L3"} else "L2"
    task_id = str(sample.get("task_id") or better_row.get("task_id")
                  or worse_row.get("task_id") or "task")
    invocation_id = str(better_row.get("invocation_id") or sample.get("invocation_id") or "invocation")
    input_ref = sample.get("input_ref") or better_row.get("input_ref") or worse_row.get("input_ref")
    projection, call_input = _projection_from_ref(store, input_ref)
    visible_input = _visible_input_for_plan(projection if isinstance(projection, dict) else {}, role, call_input)
    if isinstance(sample.get("feedback"), (dict, list, str)) and not scan_training_input(sample["feedback"]):
        visible_input["feedback"] = copy.deepcopy(sample["feedback"])
    better_value = _candidate_value(store, better_row)
    output_text = _canonical_text(better_value) if better_value is not None else "{}"
    better_verification = better.get("verification") if isinstance(better.get("verification"), dict) else {}
    worse_verification = worse.get("verification") if isinstance(worse.get("verification"), dict) else {}
    better_v = _verification_from_record(better_verification, store)
    worse_v = _verification_from_record(worse_verification, store)
    if better_v is None:
        better_v = {
            "status": str(better_verification.get("status") or "UNKNOWN").upper(),
            "executed": better_verification.get("executed") is True,
            "authority": better_verification.get("authority"),
            "scope": "candidate_output",
            "evidence_refs": [better_verification["evidence_ref"]]
            if better_verification.get("evidence_ref") else [],
            "checks": {},
        }
    if worse_v is None:
        worse_v = {
            "status": str(worse_verification.get("status") or "UNKNOWN").upper(),
            "executed": worse_verification.get("executed") is True,
            "authority": worse_verification.get("authority"),
            "scope": "candidate_output",
            "evidence_refs": [worse_verification["evidence_ref"]]
            if worse_verification.get("evidence_ref") else [],
            "checks": {},
        }
    better_v.update({"role": role, "task_id": task_id, "candidate_id": better_id,
                     "scope": "candidate_output"})
    worse_v.update({"role": role, "task_id": task_id, "candidate_id": worse_id,
                    "scope": "candidate_output"})
    verification = {
        "status": better_v.get("status"),
        "executed": better_v.get("executed") is True,
        "authority": better_v.get("authority"),
        "scope": "candidate_output",
        "verifier": "4b_independent_comparison",
        "task_id": task_id,
        "role": role,
        "candidate_id": better_id,
        "evidence_refs": list(dict.fromkeys(
            [*(better_v.get("evidence_refs") or []), *(worse_v.get("evidence_refs") or [])])),
        "checks": {},
        "better": better_v,
        "worse": worse_v,
        "reason": None,
    }
    soft_eval = {
        "status": "SCORED",
        "gate": False,
        "does_not_change_admission": True,
        "evaluation_refs": list(dict.fromkeys(
            ref for ref in ((better.get("evaluation") or {}).get("record_ref"),
                            (worse.get("evaluation") or {}).get("record_ref")) if ref)),
        "evaluations": [
            {
                "candidate_id": better_id,
                "quality_aggregate": copy.deepcopy((better.get("evaluation") or {}).get("quality_aggregate")),
                "alignment_aggregate": copy.deepcopy((better.get("evaluation") or {}).get("alignment_aggregate")),
                "admission_status": ((better.get("evaluation") or {}).get("admission") or {}).get("status"),
                "training_eligible": False,
            },
            {
                "candidate_id": worse_id,
                "quality_aggregate": copy.deepcopy((worse.get("evaluation") or {}).get("quality_aggregate")),
                "alignment_aggregate": copy.deepcopy((worse.get("evaluation") or {}).get("alignment_aggregate")),
                "admission_status": ((worse.get("evaluation") or {}).get("admission") or {}).get("status"),
                "training_eligible": False,
            },
        ],
    }
    lineage_info = _source_lineage(
        {"source_refs": [], "task_id": task_id, "trajectory_id": task_id},
        source_ref=record_id, task_id=task_id, trajectory_id=task_id,
    )
    work_item_id, revision, work_source = _work_item_identity(
        {"run": (better_row.get("run_id") or "offline-eight-view"), "task_id": task_id,
         "source_role": role, "invocation_id": invocation_id}, role_work_index)
    candidate_ids = [better_id, worse_id]
    license_value, license_evidence, contamination_value, contamination_evidence = (
        _license_and_contamination({}, {}))
    recovery = preference = None
    if view_type == "RECOVERY":
        recovery = {
            "feedback_ref": "feedback:" + digest(sample.get("feedback")),
            "feedback_digest": digest(sample.get("feedback")),
            "parent_candidate_ref": worse_id,
            "better_candidate_ref": better_id,
            "worse_verification_status": worse_v.get("status"),
            "before_verification_refs": list(worse_v.get("evidence_refs") or []),
            "after_verification_refs": list(better_v.get("evidence_refs") or []),
            "source_parent_ref": worse_id,
        }
    else:
        preference = {
            "better_candidate_ref": better_id,
            "worse_candidate_ref": worse_id,
            "better_status": better_v.get("status"),
            "worse_status": worse_v.get("status"),
            "soft_scores_gate": False,
        }
    return _make_view(
        view_type=view_type, layer=layer, source_view={"task_id": task_id},
        source_view_ref=record_id, task_id=task_id, node=task_id,
        invocation_id=invocation_id, candidate_id=better_id,
        candidate_ids=candidate_ids, work_item_id=work_item_id,
        revision=revision, projection_ref=input_ref if isinstance(input_ref, str) else None,
        raw_ref=better_row.get("raw_ref"), expanded_ref=better_row.get("raw_ref"),
        check_refs=verification["evidence_refs"], input_data=visible_input,
        output_text=output_text, versions=_source_versions({}),
        lineage_info=lineage_info, tool_observation_refs=[],
        verification=verification, soft_eval=soft_eval,
        license_value=license_value, license_evidence=license_evidence,
        contamination_value=contamination_value,
        contamination_evidence=contamination_evidence,
        model_generated=True,
        label_scope=("eight_view_recovery_pair" if view_type == "RECOVERY"
                     else "eight_view_preference_pair"),
        mode="synthetic-fixture", condition=None, parent_view_ref=None,
        source_parent_ref=(worse_id if view_type == "RECOVERY" else None),
        request_id=sample.get("request_id"), recovery=recovery,
        preference=preference, work_item_source=work_source,
    ), None


def _view_from_revision_attempt(store, attempt, record_id, raw_rows, role_work_index):
    child_id = attempt.get("candidate_id")
    parent_id = attempt.get("parent_candidate_id")
    child = next((row for _rid, row in raw_rows
                  if row.get("kind") == "lw-decision-candidate"
                  and row.get("candidate_id") == child_id), None)
    if not isinstance(child, dict):
        return None, "revision_child_candidate_missing"
    role = str(child.get("role") or attempt.get("role") or "L3")
    layer = role if role in {"L0", "L1", "L2", "L3"} else "L2"
    task_id = str(child.get("task_id") or attempt.get("task_id") or "task")
    invocation_id = str(child.get("invocation_id") or attempt.get("invocation_id") or "invocation")
    input_ref = child.get("input_ref")
    projection, call_input = _projection_from_ref(store, input_ref)
    visible_input = _visible_input_for_plan(
        projection if isinstance(projection, dict) else {}, role, call_input)
    feedback = copy.deepcopy(attempt.get("feedback"))
    if feedback and not scan_training_input(feedback):
        visible_input["feedback"] = feedback
    value = _candidate_value(store, child)
    output_text = _canonical_text(value) if value is not None else "{}"
    after = copy.deepcopy(attempt.get("verification_after") or {})
    before = copy.deepcopy(attempt.get("verification_before") or {})
    verification = {
        "status": str(after.get("status") or "UNKNOWN").upper(),
        "executed": after.get("executed") is True,
        "authority": after.get("authority"),
        "scope": "candidate_output",
        "verifier": "4b_revision_independent_verifier",
        "task_id": task_id,
        "role": role,
        "candidate_id": child_id,
        "evidence_refs": [after["evidence_ref"]] if after.get("evidence_ref") else [],
        "checks": {},
        "better": {
            "status": str(after.get("status") or "UNKNOWN").upper(),
            "executed": after.get("executed") is True,
            "authority": after.get("authority"),
            "evidence_refs": [after["evidence_ref"]] if after.get("evidence_ref") else [],
        },
        "worse": {
            "status": str(before.get("status") or "UNKNOWN").upper(),
            "executed": before.get("executed") is True,
            "authority": before.get("authority"),
            "evidence_refs": [before["evidence_ref"]] if before.get("evidence_ref") else [],
        },
        "reason": None,
    }
    lineage_info = _source_lineage(
        {"task_id": task_id, "trajectory_id": task_id},
        source_ref=record_id, task_id=task_id, trajectory_id=task_id,
    )
    work_item_id, revision, work_source = _work_item_identity(
        {"run": (child.get("run_id") or "offline-eight-view"), "task_id": task_id,
         "source_role": role, "invocation_id": invocation_id}, role_work_index)
    license_value, license_evidence, contamination_value, contamination_evidence = (
        _license_and_contamination({}, {}))
    recovery = {
        "feedback_ref": "feedback:" + digest(feedback),
        "feedback_digest": digest(feedback),
        "parent_candidate_ref": parent_id,
        "better_candidate_ref": child_id,
        "source_parent_ref": parent_id,
        "before_verification_refs": [before["evidence_ref"]] if before.get("evidence_ref") else [],
        "after_verification_refs": [after["evidence_ref"]] if after.get("evidence_ref") else [],
    }
    return _make_view(
        view_type="RECOVERY", layer=layer, source_view={"task_id": task_id},
        source_view_ref=record_id, task_id=task_id, node=task_id,
        invocation_id=invocation_id, candidate_id=child_id,
        candidate_ids=[child_id, parent_id], work_item_id=work_item_id,
        revision=str(attempt.get("revision") or revision), projection_ref=input_ref,
        raw_ref=child.get("raw_ref"), expanded_ref=child.get("raw_ref"),
        check_refs=verification["evidence_refs"], input_data=visible_input,
        output_text=output_text, versions=_source_versions({}),
        lineage_info=lineage_info, tool_observation_refs=[],
        verification=verification,
        soft_eval={"status": "UNSCORED", "gate": False,
                   "does_not_change_admission": True,
                   "evaluation_refs": [], "evaluations": []},
        license_value=license_value, license_evidence=license_evidence,
        contamination_value=contamination_value,
        contamination_evidence=contamination_evidence,
        model_generated=True, label_scope="eight_view_revision_recovery",
        mode="synthetic-fixture", condition=None, parent_view_ref=None,
        source_parent_ref=parent_id, request_id=None, recovery=recovery,
        work_item_source=work_source,
    ), None


def derive_training_views(store, *, run_id=None, fim_samples=None,
                           include_fim_variants=True, policies=None):
    """Read existing Store records and derive all eight training-view families."""
    policies = layer_policies(policies)
    raw_rows = _raw_rows_with_ids(store)
    role_work_index = _role_work_index(store)
    trajectory_by_invocation = {}
    for _rid, row in raw_rows:
        if row.get("kind") != "layered-role-trajectory":
            continue
        key = str(row.get("invocation_id") or "")
        if key:
            trajectory_by_invocation[key] = row
            trajectory_by_invocation[(str(row.get("run_id") or ""), key)] = row
    verification_rows = []
    for rid, row in raw_rows:
        kind = row.get("kind")
        if kind in {"real-repo-independent-verification", "layered-verification-result",
                    "bidirectional-independent-verification"}:
            verification_rows.append((rid, row))
        elif (row.get("authority") == "independent_validator"
              and row.get("status") and "executed" in row):
            verification_rows.append((rid, row))
        elif (kind == "lw-view-record" and row.get("stage")
              and row.get("status") in {"PASS", "FAIL", "UNKNOWN"} and row.get("role")):
            verification_rows.append((rid, row))

    source_views = [(rid, row) for rid, row in raw_rows
                    if row.get("kind") == "lw-view-record"
                    and row.get("purpose") != "training"
                    and (run_id is None or str(row.get("run")) == str(run_id))]
    derived, seen = [], set()
    gap_reasons = defaultdict(list)
    deterministic_delivery_seen = False
    for source_view_ref, view in source_views:
        if view.get("from_role") or view.get("to_role"):
            continue
        invocation = str(view.get("invocation") or "")
        trajectory = (trajectory_by_invocation.get((str(view.get("run") or ""), invocation))
                      or trajectory_by_invocation.get(invocation))
        role = view.get("role") or (trajectory or {}).get("role")
        if role not in {"L0", "L1", "L2", "L3"}:
            continue
        proj_ref = view.get("projection_ref") or (trajectory or {}).get("projection_ref")
        projection, _call_input = _projection_from_ref(store, proj_ref)
        view_type = _infer_view_type(dict(view, role=role), trajectory, store, projection)
        if view_type is None:
            if role == "L0" and _is_deterministic_delivery(view, trajectory):
                deterministic_delivery_seen = True
                gap_reasons["DELIVERY"].append("runtime_delivery_excluded_not_model_generated")
            elif role == "L3":
                gap_reasons["IMPLEMENTATION-FIM"].append("l3_output_without_fim_context")
            continue
        if view_type not in VIEW_TYPES:
            gap_reasons["REVERSE_TRANSLATION"].append("unsupported_explicit_view_type")
            continue
        if role not in policies or view_type not in policies[role]["views"]:
            gap_reasons[view_type].append("view_type_layer_mismatch")
            continue
        derived_view, reason = _view_from_candidate_source(
            dict(view, role=role), source_view_ref, trajectory, store, raw_rows,
            verification_rows, role_work_index, view_type, role)
        if derived_view is None:
            gap_reasons[view_type].append(reason or "source_not_derivable")
            continue
        key = (derived_view["view_type"], derived_view["layer"], derived_view["input_digest"],
               derived_view["output_digest"], derived_view["task_id"])
        if key in seen:
            continue
        seen.add(key)
        derived.append(derived_view)

    fim_bundle_samples, fim_bundle_variants = [], []
    if isinstance(fim_samples, dict):
        fim_bundle_samples = list(fim_samples.get("fim_samples") or [])
        fim_bundle_variants = list(fim_samples.get("condition_variants") or [])
    elif isinstance(fim_samples, (list, tuple)):
        for row in fim_samples:
            if isinstance(row, dict) and row.get("kind") == "fim_condition_variant":
                fim_bundle_variants.append(row)
            elif isinstance(row, dict):
                fim_bundle_samples.append(row)
    base_by_id = {row.get("sample_id"): row for row in fim_bundle_samples if isinstance(row, dict)}
    base_view_ids = {}
    for sample in fim_bundle_samples:
        derived_view, reason = _fim_view_from_sample(sample, sample_kind="fim_sample")
        if derived_view is None:
            gap_reasons["IMPLEMENTATION-FIM"].append(reason)
            continue
        base_view_ids[sample.get("sample_id")] = derived_view["record_id"]
        key = (derived_view["view_type"], derived_view["layer"], derived_view["input_digest"],
               derived_view["output_digest"], derived_view["task_id"])
        if key not in seen:
            seen.add(key)
            derived.append(derived_view)
    if include_fim_variants:
        for variant in fim_bundle_variants:
            base = base_by_id.get(variant.get("base_sample_id"))
            derived_view, reason = _fim_view_from_sample(
                variant, sample_kind="fim_condition_variant", base_sample=base,
                base_view_ref=base_view_ids.get(variant.get("base_sample_id")))
            if derived_view is None:
                gap_reasons["IMPLEMENTATION-FIM"].append(reason)
                continue
            derived_view["independent_supervision"] = False
            key = (derived_view["view_type"], derived_view["layer"], derived_view["input_digest"],
                   derived_view["output_digest"], derived_view["task_id"])
            if key not in seen:
                seen.add(key)
                derived.append(derived_view)

    sample_rows = [(rid, row) for rid, row in raw_rows
                   if row.get("kind") in {"role-preference-sample-4b",
                                          "role-optimization-sample-4b",
                                          "role-recovery-sample-4b"}]
    revision_rows = [(rid, row) for rid, row in raw_rows
                     if row.get("kind") == "role-revision-attempt-4b"]
    for record_id, record in [*sample_rows, *revision_rows]:
        kind = record.get("kind")
        if kind in {"role-preference-sample-4b", "role-optimization-sample-4b"}:
            view, reason = _view_from_4b_sample_full(
                store, record, record_id, raw_rows, verification_rows, role_work_index,
                view_type="REVIEW-PREFERENCE")
        elif kind == "role-recovery-sample-4b":
            view, reason = _view_from_4b_sample_full(
                store, record, record_id, raw_rows, verification_rows, role_work_index,
                view_type="RECOVERY")
        else:
            view, reason = _view_from_revision_attempt(
                store, record, record_id, raw_rows, role_work_index)
        if view is None:
            label = ("RECOVERY" if kind == "role-recovery-sample-4b" else
                     "REVIEW-PREFERENCE")
            gap_reasons[label].append(reason or "sample_not_derivable")
            continue
        key = (view["view_type"], view["layer"], view["input_digest"],
               view["output_digest"], view["task_id"])
        if key in seen:
            continue
        seen.add(key)
        derived.append(view)

    derived.sort(key=lambda row: (row["view_type"], row["layer"], row["record_id"]))
    counts_by_type = {view_type: 0 for view_type in VIEW_TYPES}
    counts_by_layer = {layer: 0 for layer in policies}
    for row in derived:
        counts_by_type[row["view_type"]] = counts_by_type.get(row["view_type"], 0) + 1
        counts_by_layer[row["layer"]] = counts_by_layer.get(row["layer"], 0) + 1
    coverage = {}
    for view_type in VIEW_TYPES:
        count = counts_by_type.get(view_type, 0)
        reasons = list(dict.fromkeys(gap_reasons.get(view_type) or []))
        if count:
            coverage[view_type] = {"status": "READY", "count": count, "reasons": []}
        else:
            if not reasons:
                fallback = {
                    "DELIVERY": ("runtime_delivery_excluded_not_model_generated"
                                 if deterministic_delivery_seen else "no_model_generated_l0_delivery"),
                    "INTERACTION": "no_model_generated_l0_interaction",
                    "GROUNDING": "no_grounded_model_candidate",
                    "REASONING": "no_verified_l2_candidate",
                    "IMPLEMENTATION-FIM": "no_fim_source",
                    "REVERSE_TRANSLATION": "no_reverse_translation_source",
                    "RECOVERY": "no_recovery_source",
                    "REVIEW-PREFERENCE": "no_verified_preference_source",
                }
                reasons = [fallback[view_type]]
            coverage[view_type] = {"status": "NOT_RUN", "count": 0, "reasons": reasons}
    return {
        "schema_version": "df-eight-view-derivation-0.1",
        "version": VERSION,
        "views": derived,
        "coverage": coverage,
        "counts": {"views": len(derived), "by_type": counts_by_type,
                   "by_layer": counts_by_layer},
        "training_eligible": False,
        "formal_export": False,
        "offline_only": True,
        "fim_variants_expanded": (len(fim_bundle_variants) if include_fim_variants else 0),
    }


def sample_views(views, *, view_types=None, layers=None, limit=None, per_layer_limit=None,
                 seed=0, max_per_group=None):
    """Deterministically sample views independently by layer/type/group."""
    allowed_types = set(view_types or [])
    allowed_layers = set(layers or [])
    by_layer = defaultdict(list)
    for row in views:
        if allowed_types and row.get("view_type") not in allowed_types:
            continue
        if allowed_layers and row.get("layer") not in allowed_layers:
            continue
        by_layer[row.get("layer")].append(copy.deepcopy(dict(row)))
    selected = []
    for layer in sorted(by_layer):
        rows = sorted(by_layer[layer], key=lambda row: (
            str(row.get("task_family") or ""), str(row.get("view_type") or ""),
            digest([seed, row.get("record_id")]), str(row.get("record_id") or "")))
        group_counts = defaultdict(int)
        layer_selected = []
        for row in rows:
            group_key = row.get("group") or row.get("task_family") or row.get("task_id")
            if max_per_group is not None and group_counts[group_key] >= max_per_group:
                continue
            group_counts[group_key] += 1
            layer_selected.append(row)
            if per_layer_limit is not None and len(layer_selected) >= per_layer_limit:
                break
        selected.extend(layer_selected)
    if limit is not None:
        selected = selected[:int(limit)]
    return selected


def expand_views(views, *, fim_samples=None, include_fim_variants=True):
    """Expand FIM views with existing deterministic condition variants only."""
    if fim_samples is None:
        return {"views": list(views), "expanded": 0, "formal_export": False,
                "training_eligible": False, "reason": "no_fim_samples_supplied"}
    bundle = fim_samples if isinstance(fim_samples, dict) else {
        "fim_samples": [row for row in fim_samples if isinstance(row, dict)
                        and row.get("kind") != "fim_condition_variant"],
        "condition_variants": [row for row in fim_samples if isinstance(row, dict)
                               and row.get("kind") == "fim_condition_variant"],
    }
    if not include_fim_variants:
        return {"views": list(views), "expanded": 0, "formal_export": False,
                "training_eligible": False, "reason": "variant_expansion_disabled"}
    base_by_id = {row.get("sample_id"): row for row in bundle.get("fim_samples") or []}
    additions = []
    existing_keys = {(row.get("view_type"), row.get("layer"), row.get("input_digest"),
                      row.get("output_digest"), row.get("task_id")) for row in views}
    for variant in bundle.get("condition_variants") or []:
        view, _reason = _fim_view_from_sample(
            variant, sample_kind="fim_condition_variant",
            base_sample=base_by_id.get(variant.get("base_sample_id")))
        if view is None:
            continue
        view["independent_supervision"] = False
        key = (view.get("view_type"), view.get("layer"), view.get("input_digest"),
               view.get("output_digest"), view.get("task_id"))
        if key not in existing_keys:
            existing_keys.add(key)
            additions.append(view)
    return {"views": list(views) + additions, "expanded": len(additions),
            "formal_export": False, "training_eligible": False,
            "reason": "fim_condition_variants"}


def view_to_task_record(view, *, current_versions=None, task_versions=None):
    """Adapt one derived view to the closed existing task_record schema."""
    current_versions = dict(task_versions or current_versions or DEFAULT_TASK_VERSIONS)
    view = copy.deepcopy(dict(view))
    view_type = view.get("view_type")
    layer = view.get("layer")
    task_id = str(view.get("task_id") or "task")
    record_id = view["record_id"]
    output_text = view.get("output_text") if isinstance(view.get("output_text"), str) else canonical(view.get("output_text"))
    if not output_text:
        output_text = "{}"
    input_data = view.get("input_data")
    if view_type == "IMPLEMENTATION-FIM" and isinstance(input_data, dict):
        fim_visible = {key: copy.deepcopy(input_data[key]) for key in
                       ("prefix", "suffix", "masker", "masked_source", "edit_region",
                        "path", "symbol", "condition") if key in input_data}
        prompt = [
            {"role": "system", "content": "Complete the masked code region from the visible prefix and suffix."},
            {"role": "user", "content": canonical(fim_visible)},
        ]
    else:
        prompt = [
            {"role": "system", "content": "You are the %s role. Return only the required JSON object." % layer},
            {"role": "user", "content": canonical(input_data if input_data is not None else {})},
        ]
    lineage = list(view.get("lineage") or []) or ["source:" + task_id]
    family = str(view.get("task_family") or task_id)
    clone_hashes = list(view.get("clone_hashes") or [])
    mode = view.get("mode") if view.get("mode") in {"real", "mock", "synthetic-fixture"} else "synthetic-fixture"
    admission = view.get("admission") if isinstance(view.get("admission"), dict) else {}
    admitted = admission.get("state") == "ADMITTED"
    verification = view.get("independent_verification") if isinstance(view.get("independent_verification"), dict) else {}
    semantic = "PASS" if verification.get("status") == "PASS" and verification.get("executed") is True else "UNKNOWN"
    license_value = view.get("license") if view.get("license") in {"UNKNOWN", "allowed", "denied"} else "UNKNOWN"
    contamination_value = view.get("contamination") if view.get("contamination") in {"UNKNOWN", "clean", "excluded"} else "UNKNOWN"
    return {
        "schema_version": "df-0.1",
        "record_id": record_id,
        "job_id": str(view.get("run_id") or view.get("run") or "offline-eight-view"),
        "task_id": task_id,
        "source_refs": _task_source_refs(view.get("source_refs")),
        "lineage": lineage,
        "task_family": family,
        "clone_hashes": clone_hashes,
        "mode": mode,
        "versions": copy.deepcopy(current_versions),
        "created_at": "1970-01-01T00:00:00Z",
        "input_ref": str(view.get("input_ref") or view.get("input_digest") or digest(input_data)),
        "output_ref": str(view.get("output_ref") or view.get("output_digest") or digest(output_text)),
        "quality": {
            "structural": "PASS" if admitted else "FAIL",
            "semantic": semantic,
            "review": "pending",
            "license": license_value,
            "contamination": contamination_value,
            "sensitive": False,
        },
        "usage": {"calls": 1 if view.get("model_generated") is True else 0,
                  "tokens": None, "seconds": 0, "money": None},
        "task_type": TASK_TYPE_FOR_VIEW[view_type],
        "trajectory_id": str(view.get("trajectory_id") or task_id),
        "step": 0,
        "prompt": prompt,
        "completion": [{"role": "assistant", "content": output_text}],
        "terminal": "PASS" if admitted else "UNKNOWN",
        "label_scope": str(view.get("label_scope") or ("eight_view_" + str(view_type).lower())),
        "error_category": None,
    }


def metadata_for_view(view, *, group, split, formal_export=False):
    """Build safe metadata_json fields; raw evaluation/verification text is omitted."""
    metadata = {
        "view_id": view.get("record_id"),
        "view_type": view.get("view_type"),
        "layer": view.get("layer"),
        "group": group,
        "split": split,
        "formal_export": bool(formal_export),
        "offline_only": True,
        "training_eligible": False,
        "formal_admission": "unchanged",
        "loss_mask": {
            "scope": ("target_only" if view.get("view_type") == "IMPLEMENTATION-FIM"
                      else "completion_only"),
            "special_tokens_masked": True,
            "runtime_assembly_excluded": True,
            "method": "offline-byte-tokenizer-0.1",
        },
        "association": copy.deepcopy(view.get("association") or {}),
        "lineage": copy.deepcopy(view.get("lineage") or []),
        "clone_hashes": copy.deepcopy(view.get("clone_hashes") or []),
        "task_family": view.get("task_family"),
        "source_group_id": view.get("source_group_id"),
        "supervision_key": view.get("supervision_key"),
        "independent_supervision": view.get("independent_supervision"),
        "duplicate_supervision": view.get("duplicate_supervision"),
        "versions": copy.deepcopy(view.get("versions") or {}),
        "provenance": copy.deepcopy(view.get("provenance") or {}),
        "admission": copy.deepcopy(view.get("admission") or {}),
        "supervision": copy.deepcopy(view.get("supervision") or {}),
        "source_refs": copy.deepcopy(view.get("source_refs") or []),
        "source_view_ref": view.get("source_view_ref"),
        "assignment": copy.deepcopy(view.get("assignment") or {}),
    }
    for field in ("fim", "preference", "recovery"):
        if isinstance(view.get(field), dict):
            metadata[field] = copy.deepcopy(view[field])
    return metadata


def _group_split_plan(views, task_records):
    from .dataset_export import groups as exporter_groups
    mapping = exporter_groups(task_records)
    by_group = defaultdict(list)
    for view, record in zip(views, task_records):
        by_group[mapping[record["record_id"]]].append(view)
    for _group, rows in by_group.items():
        declared = {row.get("split") for row in rows
                    if row.get("split") in {"train", "validation", "test"}}
        if len(declared) > 1:
            raise ValueError("same_group_cross_split")
    return mapping


def export_layered_views(views, destination, *, store=None, task_versions=None,
                         offline_metadata=None):
    """Admit and export derived views to a non-formal offline JSONL directory."""
    input_views = [copy.deepcopy(dict(row)) for row in views]
    admitted_views = admit_layered_views(input_views, store=store)
    from .dataset_export import export as dataset_export
    from .training_admission import build_view_source_index

    task_versions = dict(task_versions or DEFAULT_TASK_VERSIONS)
    admitted = [row for row in admitted_views
                if row.get("admission", {}).get("state") == "ADMITTED"]
    task_records = [view_to_task_record(row, current_versions=task_versions)
                    for row in admitted]
    mapping = _group_split_plan(admitted, task_records)
    view_index = build_view_source_index(admitted)
    by_group = defaultdict(list)
    for row in admitted:
        by_group[mapping[row["record_id"]]].append(row)
    split_for_group = {}
    for group in by_group:
        selector = int(group[:8], 16) % 10
        split_for_group[group] = ("test" if selector == 0 else
                                  "validation" if selector == 1 else "train")
    metadata_by_record = {}
    for row in admitted:
        group = mapping[row["record_id"]]
        metadata_by_record[row["record_id"]] = metadata_for_view(
            row, group=group, split=split_for_group[group], formal_export=False)
    offline_meta = {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "version": VERSION,
        "formal_export": False,
        "training_eligible": False,
        "offline_only": True,
        "formal_admission": "unchanged",
        "tokenizer_method": "offline-byte-tokenizer-0.1",
        "loss_mask_method": "completion_or_fim_target_only",
        "runtime_filter": {
            "applied": True,
            "forbidden_input_keys": [
                "runtime_assembly", "role_definition", "session_policy",
                "future_verification", "verification", "evaluation",
                "target_text", "training_eligible",
            ],
        },
        "admitted": {
            row["record_id"]: {
                "view_type": row.get("view_type"),
                "layer": row.get("layer"),
                "state": row.get("admission", {}).get("state"),
                "reasons": row.get("admission", {}).get("reasons") or [],
                "group": mapping[row["record_id"]],
                "split": split_for_group[mapping[row["record_id"]]],
            } for row in admitted
        },
        "not_exported": {
            row["record_id"]: {
                "view_type": row.get("view_type"),
                "layer": row.get("layer"),
                "state": row.get("admission", {}).get("state"),
                "reasons": row.get("admission", {}).get("reasons") or [],
            } for row in admitted_views
            if row.get("admission", {}).get("state") != "ADMITTED"
        },
        "groups": {
            group: {
                "split": split_for_group[group],
                "record_ids": sorted(row["record_id"] for row in rows),
                "layers": sorted({row.get("layer") for row in rows}),
                "view_types": sorted({row.get("view_type") for row in rows}),
            } for group, rows in by_group.items()
        },
        "associations": {
            row["record_id"]: copy.deepcopy(row.get("association") or {})
            for row in admitted
        },
        "passed": {
            row["record_id"]: {
                "view_type": row.get("view_type"),
                "layer": row.get("layer"),
                "task_id": row.get("task_id"),
            } for row in admitted
        },
    }
    if isinstance(offline_metadata, dict):
        offline_meta.update(copy.deepcopy(offline_metadata))
    layered = LayeredAdmission(admitted_views, store=store)
    manifest = dataset_export(
        task_records, destination,
        current_versions=task_versions,
        exclusions_verified=False,
        admission=None,
        source_index=view_index,
        layered_admission=layered,
        offline_only=True,
        metadata_by_record=metadata_by_record,
        offline_metadata=offline_meta,
    )
    return {
        "manifest": manifest,
        "views": admitted_views,
        "admitted_count": len(admitted),
        "blocked_count": len(admitted_views) - len(admitted),
        "formal_export": False,
        "training_eligible": False,
        "offline_only": True,
    }


def audit_offline_export(directory):
    """Read an offline export and verify lineage, provenance and visibility invariants."""
    directory = Path(directory)
    manifest = parse((directory / "manifest.json").read_text(encoding="utf-8"))
    offline_path = directory / "offline_manifest.json"
    offline = parse(offline_path.read_text(encoding="utf-8")) if offline_path.exists() else {}
    issues = []
    rows = []
    by_split = {}
    for split in ("train", "validation", "test"):
        path = directory / (split + ".jsonl")
        split_rows = []
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = parse(line)
                    row["_split"] = split
                    split_rows.append(row)
                    rows.append(row)
        by_split[split] = split_rows
    seen_ids = set()
    group_splits = defaultdict(set)
    for row in rows:
        sample_id = row.get("sample_id")
        if sample_id in seen_ids:
            issues.append("duplicate_sample_id:" + str(sample_id))
        seen_ids.add(sample_id)
        metadata = parse(row.get("metadata_json") or "{}")
        if metadata.get("formal_export") is not False:
            issues.append("formal_export_not_false:" + str(sample_id))
        if metadata.get("training_eligible") is not False:
            issues.append("training_eligible_not_false:" + str(sample_id))
        group = metadata.get("group") or manifest.get("group_mapping", {}).get(sample_id)
        if group:
            group_splits[group].add(row["_split"])
        provenance = metadata.get("provenance") or {}
        for key in ("teacher_generation", "runtime_assembly", "tool_observation",
                    "independent_verification", "soft_evaluation", "admission"):
            if key not in provenance:
                issues.append("missing_provenance:%s:%s" % (key, sample_id))
        admission = metadata.get("admission") or {}
        if admission.get("state") != "ADMITTED" or admission.get("training_eligible") is not False:
            issues.append("row_not_offline_admitted:" + str(sample_id))
        association = metadata.get("association") or {}
        for field in ("run_id", "task_id", "work_item_id", "node", "invocation_id",
                      "candidate_id", "parent_view_ref", "source_parent_ref",
                      "request_id", "revision"):
            if field not in association:
                issues.append("missing_association_field:%s:%s" % (field, sample_id))
        if metadata.get("view_type") == "IMPLEMENTATION-FIM":
            fim = metadata.get("fim") or {}
            if fim.get("target_absent_from_input") is not True:
                issues.append("fim_target_visible:" + str(sample_id))
            prompt_text = canonical(row.get("prompt") or [])
            completion = row.get("completion") or []
            target = completion[0].get("content") if completion and isinstance(completion[0], dict) else None
            if isinstance(target, str) and len(target.strip()) >= 12 and target in prompt_text:
                issues.append("fim_target_in_prompt:" + str(sample_id))
        prompt_reasons = scan_training_input(row.get("prompt"))
        if prompt_reasons:
            issues.append("prompt_leak:%s:%s" % (sample_id, ",".join(prompt_reasons)))
    for group, splits in group_splits.items():
        if len(splits) > 1:
            issues.append("group_cross_split:" + group)
    if offline:
        if offline.get("formal_export") is not False:
            issues.append("offline_manifest_formal_export_not_false")
        if offline.get("training_eligible") is not False:
            issues.append("offline_manifest_training_eligible_not_false")
        for sample_id, entry in (offline.get("admitted") or {}).items():
            if entry.get("state") != "ADMITTED":
                issues.append("offline_manifest_not_admitted:" + sample_id)
            if sample_id not in seen_ids:
                issues.append("offline_manifest_sample_missing:" + sample_id)
        for sample_id in seen_ids:
            if sample_id not in (offline.get("passed") or {}):
                issues.append("jsonl_sample_missing_from_offline_manifest:" + str(sample_id))
    return {
        "ok": not issues,
        "issues": sorted(dict.fromkeys(issues)),
        "rows": len(rows),
        "splits": {split: len(rows) for split, rows in by_split.items()},
        "groups": {group: sorted(splits) for group, splits in group_splits.items()},
        "formal_export": False,
        "training_eligible": False,
    }
