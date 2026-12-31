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
import hashlib
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .common.schema import ROOT, canonical, digest, parse
from .l3_composition import contains_private_failure_value, public_failure_observation

SCHEMA_VERSION = "rd10-node-view-0.1"
EXPORT_SCHEMA_VERSION = "rd10-node-export-0.1"
LAYERS = ("L0", "L1", "L2", "L3")
ROW_LABELS = (
    "positive_candidate",
    "negative_task_failure",
    "negative_local_failure",
    "diagnostic_gap",
    "quarantine",
)
BOUNDARY = {
    "training_eligible": False,
    "production_enabled": False,
    "formal_export": False,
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


def group_id_for(root_task_id: str) -> str:
    """Same root task (across runs) shares one opaque group for split isolation."""
    return "rd10-group:" + digest(["rd10-root-group-0.1", root_task_id])


def split_for_group(group_id: str) -> str:
    selector = int(digest(["rd10-split-0.1", group_id])[:8], 16) % 10
    if selector == 0:
        return "test"
    if selector == 1:
        return "validation"
    return "train"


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
        if request_row.get("status") != "WOKEN":
            issues.append("l0_not_woken")
        if not steps:
            issues.append("missing_l0_steps")
        if response is None:
            issues.append("missing_l0_response")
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
            "PASS" if request_row.get("status") == "WOKEN"
            and response is not None and bool(steps) else "UNKNOWN"
        )
        validator_refs = ["l0_rec_steps:" + str(step["step_id"]) for step in steps]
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
            "invocation_id": request_row.get("request_invocation_id"),
            "call_id": None,
            "feedback_ref": None,
            "feedback_evidence": None,
            "change_kind": None,
            "change_ref": None,
            "input_refs": [],
            "output_refs": [response_output["response_id"]] if response_output else [],
            "validator_refs": validator_refs,
            "request_ref": None,
            "response_ref": None,
            "input": {"request": request_input, "steps": step_payloads},
            "output": response_output,
            "validator": {
                "kind": "l0_recovery_steps",
                "verdict": verdict,
                "status": request_row.get("status"),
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
                "triggered_by_l2": gap_triggers.get((task_id, node_id, request_row.get("gap_key"))),
            },
            "outcome": {
                "task_outcome": reader.task_outcomes.get(task_id, "UNKNOWN"),
                "label": "pending",
                "positive_candidate": False,
                "business_status": request_row.get("status"),
                "node_closed": None,
                "validator_verdict": verdict,
                "quarantine_reasons": sorted(set(issues)),
            },
            **BOUNDARY,
        }
        _finalize_row(row)
        rows.append(row)
    return rows


def _finalize_row(row: dict) -> dict:
    outcome = row["outcome"]
    reasons = list(outcome.get("quarantine_reasons") or [])
    task_outcome = outcome.get("task_outcome")
    verdict = row["validator"].get("verdict")
    is_gap = row.get("row_kind") == "diagnostic_gap" or row.get("output_kind") == "gap"
    if reasons:
        label, positive = "quarantine", False
    elif task_outcome != "PASS":
        label, positive = "negative_task_failure", False
    elif is_gap:
        label, positive = "diagnostic_gap", False
    elif verdict != "PASS":
        label, positive = "negative_local_failure", False
    else:
        label, positive = "positive_candidate", True
    outcome["label"] = label
    outcome["positive_candidate"] = positive
    outcome["validator_verdict"] = verdict
    return row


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
        if root in root_to_group and root_to_group[root] != gid:
            raise ValueError("same root task has conflicting group ids")
        root_to_group[root] = gid
        entry = groups.setdefault(gid, {
            "group_id": gid,
            "root_task_id": root,
            "split": row["group_split"],
            "run_ids": set(),
            "row_ids": [],
            "layers": {},
            "labels": {},
            "task_outcomes": set(),
        })
        if entry["root_task_id"] != root or entry["split"] != row["group_split"]:
            raise ValueError("same group has conflicting root or split")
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
    return {
        "ok": ok,
        "exported_rows": len(rows),
        "school_call_backed_rows": total_school_rows,
        "school_call_denominator": total_school_calls,
        "run_ids": sorted(denominators),
        "denominators_by_run": denominators,
        "checks": checks,
        "extra_run_ids_in_export": sorted(set(exported) - set(denominators)),
    }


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
        text = canonical(scrubbed)
        for token in tokens:
            if token in text:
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
                for ref in row.get("validator_refs") or []:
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
    "formal_export",
)


def validate_node_row(row: Mapping[str, Any]) -> list[str]:
    if not isinstance(row, Mapping):
        return ["row_not_object"]
    errors: list[str] = []
    missing = [key for key in _REQUIRED_ROW_FIELDS if key not in row]
    if missing:
        errors.append("missing_fields:" + ",".join(sorted(missing)))
    if row.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version")
    layer = row.get("layer")
    if layer not in LAYERS:
        errors.append("invalid_layer")
    if row.get("role") != layer:
        errors.append("role_layer_mismatch")
    if (row.get("training_eligible") is not False
            or row.get("production_enabled") is not False
            or row.get("formal_export") is not False):
        errors.append("boundary_violation")
    for key in ("export_id", "run_id", "source_store", "root_task_id",
                "group_id", "node_id", "work_item_id", "invocation_id"):
        if not isinstance(row.get(key), str) or not row.get(key):
            errors.append(f"invalid_{key}")
    if isinstance(row.get("root_task_id"), str):
        if row.get("group_id") != group_id_for(row["root_task_id"]):
            errors.append("group_id_mismatch")
    if isinstance(row.get("group_id"), str):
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
    if layer == "L2":
        round_no = row.get("round")
        if not isinstance(round_no, int) or round_no < 1:
            errors.append("invalid_l2_round")
        elif round_no > 1 and not row.get("feedback_ref"):
            errors.append("multi_round_missing_feedback_ref")
    if layer == "L3":
        if not isinstance(row.get("round"), int) or not isinstance(row.get("attempt"), int):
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
            if outcome.get("task_outcome") != "PASS":
                errors.append("positive_task_not_pass")
            if isinstance(validator, dict) and validator.get("verdict") != "PASS":
                errors.append("positive_validator_not_pass")
            if reasons:
                errors.append("positive_with_quarantine")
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


def consume_rows(rows: Sequence[Mapping[str, Any]]) -> dict:
    rows = list(rows)
    by_l2_round: dict[tuple, Mapping[str, Any]] = {}
    by_l2_node: dict[tuple, list[Mapping[str, Any]]] = {}
    for row in rows:
        if row.get("layer") == "L2" and isinstance(row.get("round"), int):
            key = (row.get("run_id"), row.get("root_task_id"), row.get("node_id"))
            by_l2_round[(key, row["round"])] = row
            by_l2_node.setdefault(key, []).append(row)
    positive = []
    excluded = []
    for row in rows:
        errors = validate_node_row(row)
        reasons = list(errors)
        outcome = row.get("outcome") if isinstance(row.get("outcome"), dict) else {}
        label = outcome.get("label")
        if not errors:
            if outcome.get("quarantine_reasons"):
                reasons.append("quarantined")
            elif label != "positive_candidate" or outcome.get("positive_candidate") is not True:
                reasons.append("label:" + str(label))
            elif outcome.get("task_outcome") != "PASS":
                reasons.append("task_not_pass")
            elif not isinstance(row.get("validator"), dict) or row["validator"].get("verdict") != "PASS":
                reasons.append("validator_not_pass")
            elif not row.get("input") or not row.get("output") or not row.get("validator_refs"):
                reasons.append("missing_evidence")
            else:
                if (row.get("layer") == "L2"
                        and isinstance(row.get("round"), int) and row["round"] > 1):
                    key = (row["run_id"], row["root_task_id"], row["node_id"])
                    previous = by_l2_round.get((key, row["round"] - 1))
                    previous_validators = (previous or {}).get("validator_refs") or []
                    if not row.get("feedback_ref") or row["feedback_ref"] not in previous_validators:
                        reasons.append("invalid_feedback_link")
                if row.get("layer") == "L3" and row.get("feedback_ref"):
                    key = (row["run_id"], row["root_task_id"], row["node_id"])
                    l2_validators = [
                        ref for item in by_l2_node.get(key, [])
                        for ref in (item.get("validator_refs") or [])
                    ]
                    if row["feedback_ref"] not in l2_validators:
                        reasons.append("invalid_l3_feedback_ref")
        if reasons:
            excluded.append({
                "export_id": row.get("export_id"),
                "layer": row.get("layer"),
                "label": label,
                "reasons": sorted(set(reasons)),
            })
            continue
        positive.append({
            "export_id": row["export_id"],
            "layer": row["layer"],
            "role": row["role"],
            "run_id": row["run_id"],
            "root_task_id": row["root_task_id"],
            "group_id": row["group_id"],
            "group_split": row["group_split"],
            "node_id": row["node_id"],
            "work_item_id": row["work_item_id"],
            "round": row.get("round"),
            "attempt": row.get("attempt"),
            "feedback_ref": row.get("feedback_ref"),
            "validator_refs": list(row["validator_refs"]),
            "input": row["input"],
            "output": row["output"],
            "task_outcome": outcome.get("task_outcome"),
            "business_status": outcome.get("business_status"),
            "node_closed": outcome.get("node_closed"),
        })
    layer_counts = {layer: sum(1 for item in positive if item["layer"] == layer)
                    for layer in LAYERS}
    excluded_counts: dict[str, int] = {}
    for item in excluded:
        for reason in item["reasons"]:
            excluded_counts[reason] = excluded_counts.get(reason, 0) + 1
    return {
        "positive_rows": positive,
        "positive_count": len(positive),
        "positive_by_layer": layer_counts,
        "excluded": excluded,
        "excluded_count": len(excluded),
        "excluded_reason_counts": excluded_counts,
    }


def export_recursive_diagnostics(
    store_root: Path | str, destination: Path | str, *, run_id: str, task_id: str,
    forbidden_tokens: Mapping[str, Iterable[str]] | None = None,
) -> dict:
    """Export one offline role/1 dispatch trace as quarantined audit rows."""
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
            "request_ref": call["request_ref"], "response_ref": result["raw_ref"],
            "raw_ref": result["raw_ref"], "adapted_ref": decision["adapted_ref"],
            "feedback_ref": feedback.get("ref") if isinstance(feedback, dict) else
            round_item["feedback_ref"] if round_item else None,
            "input_refs": [call["request_ref"], *(_json_list(round_item["input_refs"]) if round_item else [])],
            "output_refs": output_refs,
            "validator_refs": validators,
            "input": request, "output": raw["response"],
            "validator": {"verdict": status},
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


def export_node_views(store_roots: Sequence[Path | str], destination: Path | str,
                      *, forbidden_tokens: Mapping[str, Iterable[str]] | None = None) -> dict:
    if not store_roots:
        raise ValueError("at least one store root is required")
    rows = build_rows(store_roots)
    directory = Path(destination)
    directory.mkdir(parents=True, exist_ok=False)
    nodes_text = "".join(canonical(row) + "\n" for row in rows)
    (directory / "nodes.jsonl").write_text(nodes_text, encoding="utf-8")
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
    manifest = {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "generated_by": "data_factory.node_export",
        "offline_only": True,
        "isolation": "rd10_per_node_isolated_export",
        "formal_admission": "not_performed",
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
        "source_stores": source_stores,
        "row_count": len(rows),
        "layer_counts": layer_counts,
        "label_counts": dict(sorted(label_counts.items())),
        "groups": group_plan(rows),
        "reconciliation": reconcile_with_store(store_roots, rows),
        "leak_check": leak,
        "files": files,
    }
    (directory / "manifest.json").write_text(canonical(manifest) + "\n", encoding="utf-8")
    return manifest


class NodeTrainingConsumer:
    """Reference offline training consumer for the RD-10 per-node JSONL export."""

    def __init__(self, directory: Path | str, *,
                 forbidden_tokens: Mapping[str, Iterable[str]] | None = None,
                 store_roots: Sequence[Path | str] | None = None):
        self.directory = Path(directory)
        self.manifest = parse((self.directory / "manifest.json").read_text(encoding="utf-8"))
        self.raw_text = (self.directory / "nodes.jsonl").read_text(encoding="utf-8")
        self.file_digest = hashlib.sha256(self.raw_text.encode("utf-8")).hexdigest()
        self.rows = [parse(line) for line in self.raw_text.splitlines() if line.strip()]
        self.evidence = verify_evidence(self.rows, store_roots) if store_roots else None
        self.reconciliation = (
            reconcile_with_store(store_roots, self.rows) if store_roots else None
        )
        self.leak = (
            leak_scan(self.rows, forbidden_tokens) if forbidden_tokens is not None else None
        )
        self.groups = group_plan(self.rows)
        self.consumption = consume_rows(self.rows)
        self.errors = self._validate()
        if self.evidence is not None and not self.evidence["ok"]:
            self.errors.append("evidence_verification_failed")
        if self.reconciliation is not None and not self.reconciliation["ok"]:
            self.errors.append("reconciliation_failed")
        if self.leak is not None and self.leak["status"] != "PASS":
            self.errors.append("leak_check_failed")
        self.errors = sorted(set(self.errors))
        self.validation = {
            "ok": not self.errors,
            "errors": self.errors,
            "row_count": len(self.rows),
            "layer_counts": self._layer_counts(),
            "duplicate_export_ids": self._duplicate_ids(),
        }

    def _layer_counts(self) -> dict:
        counts = {layer: 0 for layer in LAYERS}
        for row in self.rows:
            if row.get("layer") in counts:
                counts[row["layer"]] += 1
        return counts

    def _duplicate_ids(self) -> list:
        seen, duplicates = set(), set()
        for row in self.rows:
            eid = row.get("export_id")
            if eid in seen:
                duplicates.add(eid)
            seen.add(eid)
        return sorted(duplicates)

    def _validate(self) -> list:
        errors: list[str] = []
        if self.manifest.get("schema_version") != EXPORT_SCHEMA_VERSION:
            errors.append("manifest_schema_version")
        if self.manifest.get("offline_only") is not True:
            errors.append("manifest_not_offline_only")
        for flag in ("training_eligible", "production_enabled", "formal_export"):
            if self.manifest.get(flag) is not False:
                errors.append(f"manifest_boundary:{flag}")
        expected_digest = (self.manifest.get("files") or {}).get("nodes.jsonl")
        if expected_digest != self.file_digest:
            errors.append("nodes_jsonl_digest_mismatch")
        if self.manifest.get("row_count") != len(self.rows):
            errors.append("row_count_mismatch")
        if self.manifest.get("layer_counts") != self._layer_counts():
            errors.append("layer_counts_mismatch")
        if self.manifest.get("groups") != self.groups:
            errors.append("manifest_groups_mismatch")
        if self._duplicate_ids():
            errors.append("duplicate_export_id")
        for index, row in enumerate(self.rows):
            row_errors = validate_node_row(row)
            if row_errors:
                errors.append(f"row[{index}]:{','.join(row_errors)}")
        return errors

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
        rows = list(self.consumption["positive_rows"])
        if split is not None:
            rows = [row for row in rows if row["group_split"] == split]
        return rows

    def report(self) -> dict:
        return {
            "row_count": len(self.rows),
            "layer_counts": self._layer_counts(),
            "schema_valid": not self.errors,
            "schema_errors": list(self.errors),
            "positive_count": self.consumption["positive_count"],
            "positive_by_layer": self.consumption["positive_by_layer"],
            "excluded_count": self.consumption["excluded_count"],
            "excluded_reason_counts": self.consumption["excluded_reason_counts"],
            "group_count": len(self.groups),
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
