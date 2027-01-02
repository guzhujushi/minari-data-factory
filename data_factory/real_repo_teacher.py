"""Offline teacher-side wiring for the real-repository FIM task shapes.

This module connects the deterministic first-half FIM samples
(``data_factory/real_repo_fim.py``) to the existing teacher-side production
surfaces:

* ``layered_harness.StatelessRoleInvoker`` for the four layer projections,
  response schemas, call-input artifacts, TraceLedger claims and 4a
  multi-candidate ``lw-decision-candidate`` records;
* ``role_queue.RoleQueue`` for claimed work, dedup, retry budget and
  interrupt/recovery;
* ``eval_feedback_4b`` for independent soft evaluation and samples;
* ``trace_capture.record_view`` for self-contained input/output/supervision
  evidence.

No live model client, network call, secret read or formal training admission
exists here.  Callers inject an explicit offline producer (fixture/mock in
tests) and, when needed, an independent fixture test runner.  Every derived
record keeps ``training_eligible=False`` and ``formal_admission="unchanged"``.
"""
from __future__ import annotations

import argparse
import ast
import copy
import json
import tempfile
from pathlib import Path

from . import cp_minimal as cp
from . import eval_feedback_4b as feedback4b
from . import layered_harness as layered
from . import real_repo_fim as fim
from .common.schema import ROOT, canonical, digest
from .common.storage import safe
from .role_queue import RoleQueue
from .teacher_tools import public
from .trace_capture import record_view as record_view_record
from .trace_capture import VIEW_REQUIRED_FIELDS
from .trace_ledger import is_unknown_outcome

VERSION = "df-real-repo-teacher-0.1"
TASK_BUNDLE_SCHEMA = "df-real-repo-teacher-tasks-0.1"
TASK_SCHEMA = "df-real-repo-teacher-task-0.1"
VERIFICATION_SCHEMA = "df-real-repo-independent-verification-0.1"
RUN_SCHEMA = "df-real-repo-teacher-run-0.1"
SOURCE_EXPANSION_SCHEMA = "df-real-repo-source-expansion-0.1"
FORMAL_ADMISSION = "unchanged"

TASK_KINDS = ("completion", "repair", "refactor", "continuation")
ROLES = ("L1", "L2", "L3")

ROLE_MAPPING = {
    "L1": {
        "role": "translation",
        "projection": "goal/contract formalization from public context only; no target or private oracle",
        "output": "l1_formal_goal_contract or explicit blocking-hole contract",
        "verification": "deterministic target/schema/public-leak check; semantic proof not claimed",
    },
    "L2": {
        "role": "reasoning",
        "projection": "behavior plan over public BCS symbols; no code edits and no primitive approval",
        "output": "l2_behavior_plan, frozen BIR body, or explicit l2_need_context gap",
        "verification": "deterministic plan/BIR schema and public symbol-reference check",
    },
    "L3": {
        "role": "implementation",
        "projection": "one bounded local edit against the public masked/visible snapshot base_hash",
        "output": "l3_local_edit patch or explicit l3_need_context gap",
        "verification": "snapshot match, atomic temporary-copy apply, syntax check and independent fixture tests",
    },
}

_DEFAULT_MARKER = "DF_FIM_MASK teacher"
_FORBIDDEN_REF_KEYS = frozenset(feedback4b.BLOCKED) | frozenset({
    "oracle_cases", "hidden_tests", "reference_implementation", "expected_results",
})
_TEACHER_FORBIDDEN_CLAIM_KEYS = frozenset({"claim_query_success", "fabricate_observation"})


class TeacherBudgetExceeded(RuntimeError):
    """Raised before a new producer call would exceed the explicit budget."""


class SnapshotTamperError(ValueError):
    """Raised when task oracle/snapshot evidence no longer matches its pin."""


def sha256_text(text: str) -> str:
    return cp.sha256_text(text)


def _line_terminator(line: str) -> str:
    if line.endswith("\r\n"):
        return "\r\n"
    if line.endswith("\n"):
        return "\n"
    if line.endswith("\r"):
        return "\r"
    return ""


def _fit_replacement(target_text: str, terminator: str) -> str:
    """Return the text that, with one line terminator added back, equals target."""
    if terminator and target_text.endswith(terminator):
        return target_text[:-len(terminator)]
    return target_text


def _patch_span(text: str, start_line: int, end_line: int) -> tuple[str, str]:
    """Return (body_without_trailing_terminator, terminator) for one line span."""
    lines = text.splitlines(keepends=True)
    if start_line < 1 or end_line < start_line or end_line > len(lines):
        raise fim.FIMReject("invalid_span", "line span outside snapshot",
                            start_line=start_line, end_line=end_line, lines=len(lines))
    raw = "".join(lines[start_line - 1:end_line])
    terminator = _line_terminator(raw)
    body = raw[:-len(terminator)] if terminator else raw
    return body, terminator


def _span_text(text: str, start_line: int, end_line: int) -> str:
    lines = text.splitlines(keepends=True)
    return "".join(lines[start_line - 1:end_line])


def _chunks(text: str, width: int) -> list[str]:
    if type(width) is not int or width < 256:
        raise ValueError("chunk width must be an integer >= 256")
    return [text[i:i + width] for i in range(0, len(text), width)] or [""]


def _context_constraints(public_context: dict, *, chunk_chars: int,
                         max_chunks: int) -> list[str]:
    serialized = canonical(public_context)
    parts = _chunks(serialized, chunk_chars)
    if len(parts) > max_chunks:
        raise ValueError("public context exceeds configured max_context_chunks")
    result = []
    for index, part in enumerate(parts, 1):
        result.append("public_context[%d/%d]: %s" % (index, len(parts), part))
    return result


def _short_context(task_kind: str, condition: str, path: str, symbol: str | None,
                   commit: str, public_context_sha256: str, output_contract: dict) -> str:
    text = canonical({
        "task_kind": task_kind,
        "condition": condition,
        "path": path,
        "symbol": symbol,
        "commit": commit,
        "public_context_sha256": public_context_sha256,
        "output_contract": output_contract,
        "private_oracle_visible": False,
    })
    if len(text) > 8000:
        text = text[:8000]
    return text


def _task_text(task_kind: str, condition: str, path: str, symbol: str | None,
               commit: str, note: str) -> str:
    note = (note or "").strip()
    text = ("Real repository %s task (%s) for %s%s at commit %s. "
            "Use only the public context in constraints; the hidden target and "
            "private oracle are not available. Return one JSON object matching "
            "this role's output schema. %s" % (
                task_kind, condition, path,
                ("::" + symbol) if symbol else "", commit, note))
    return text[:8000]


def _symbol_ref(path: str, symbol: str | None) -> str:
    name = symbol or "region"
    return "fn:%s/sym:%s" % (path, name)


def _build_role_projections(*, task_id: str, task_kind: str, condition: str,
                            path: str, symbol: str | None, commit: str,
                            note: str, public_context: dict,
                            l3_path: str, l3_region: dict, l3_base_hash: str,
                            chunk_chars: int, max_context_chunks: int,
                            limits=None) -> dict:
    limits = layered.resolve_limits(limits)
    context_sha = digest(public_context)
    output_contract = {
        "format": "json_object",
        "target": task_id,
        "l3_mode": "patch",
        "l3_required_fields": [
            "kind", "target", "path", "mode", "start_line", "end_line",
            "original", "replacement", "base_hash",
        ],
        "gap_kind": "l3_need_context",
        "no_private_oracle": True,
    }
    constraints = _context_constraints(
        public_context, chunk_chars=min(chunk_chars, limits["max_text_chars"]),
        max_chunks=max_context_chunks)
    constraints.extend([
        "target_hidden=true: do not assume access to the hidden target or private oracle.",
        "output_contract: %s" % canonical(output_contract),
        "bounded_region: replace only the projected region; do not rewrite prefix or suffix.",
    ])
    task_line = _task_text(task_kind, condition, path, symbol, commit, note)
    short_context = _short_context(
        task_kind, condition, path, symbol, commit, context_sha, output_contract)
    projections = {
        "L1": {
            "node_id": task_id,
            "task": task_line,
            "constraints": list(constraints),
            "context": short_context,
        },
        "L2": {
            "node_id": task_id,
            "task": task_line,
            "constraints": list(constraints),
            "bcs": {"function": symbol or Path(path).stem,
                    "symbols": [_symbol_ref(path, symbol)]},
            "primitives": [],
        },
        "L3": {
            "node_id": task_id,
            "task": task_line,
            "constraints": list(constraints),
            "path": l3_path,
            "region": {"start_line": l3_region["start_line"],
                       "end_line": l3_region["end_line"]},
            "base_hash": l3_base_hash,
        },
    }
    for role, projection in projections.items():
        public(projection)
        layered.validate_role_projection(role, projection, limits=limits)
    return projections


def _ensure_no_forbidden_keys(value, where: str):
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in _FORBIDDEN_REF_KEYS:
                raise fim.FIMReject("private_key_in_public",
                                    "forbidden key in public payload", where=where, key=str(key))
            _ensure_no_forbidden_keys(child, where)
    elif isinstance(value, list):
        for child in value:
            _ensure_no_forbidden_keys(child, where)


def _contains_text(value, needle: str) -> bool:
    """Search raw strings and JSON-escaped string content for one text needle."""
    if not isinstance(needle, str) or not needle:
        return False
    escaped = canonical(needle)
    escaped = escaped[1:-1] if len(escaped) >= 2 else escaped

    def inspect(item):
        if isinstance(item, str):
            return needle in item or (len(escaped) > 1 and escaped in item)
        if isinstance(item, dict):
            return any(inspect(key) or inspect(child) for key, child in item.items())
        if isinstance(item, list):
            return any(inspect(child) for child in item)
        return False

    return inspect(value)


def guard_public_projection(projection, task: dict, oracle: dict):
    """Reject a projection that leaks private keys or the hidden target."""
    public(projection)
    _ensure_no_forbidden_keys(projection, "projection")
    if task["task_kind"] != "refactor":
        target = oracle.get("target_text")
        if isinstance(target, str) and target and _contains_text(projection, target):
            raise fim.FIMReject("target_leak",
                                "hidden target text appears in public projection",
                                task_id=task["task_id"])
    source_snapshot = oracle.get("source_snapshot")
    if isinstance(source_snapshot, dict):
        raw_source = source_snapshot.get("source_text")
        if isinstance(raw_source, str) and raw_source and _contains_text(projection, raw_source):
            raise fim.FIMReject("oracle_leak",
                                "private source snapshot appears in public projection",
                                task_id=task["task_id"])
    return True


def _public_context_for_completion(sample: dict, condition: str,
                                   notes: dict | None = None) -> dict:
    visible = copy.deepcopy(sample["model_visible"])
    context = {
        "task_kind": "completion",
        "condition": condition,
        "repo": sample.get("repo"),
        "commit": sample.get("commit"),
        "path": sample.get("path"),
        "symbol": sample.get("symbol"),
        "source_metadata": visible.get("source_metadata"),
        "prefix": visible.get("prefix"),
        "suffix": visible.get("suffix"),
        "edit_region": visible.get("edit_region"),
        "instruction": visible.get("instruction"),
        "task": visible.get("task"),
    }
    for key in ("masker", "masked_source", "dependencies", "public_contract",
                "query_catalog", "query_protocol", "cache", "tool_availability",
                "fallback", "output_contract", "condition", "visibility"):
        if key in visible:
            context[key] = copy.deepcopy(visible[key])
    if isinstance(sample.get("visibility"), dict):
        context["visibility"] = copy.deepcopy(sample["visibility"])
    if notes:
        context["task_note"] = notes
    return context


def _base_completion_task(*, task_id: str, sample: dict, public_sample: dict,
                          condition: str, notes: str | None,
                          chunk_chars: int, max_context_chunks: int,
                          limits=None) -> tuple[dict, dict]:
    visible = public_sample["model_visible"]
    base_visible = sample["model_visible"]
    private = sample["private"]
    source = private["source_snapshot"]["source_text"]
    target = private["target_text"]
    masked = base_visible["masked_source"]
    marker = base_visible["masker"]
    path = sample["path"]
    if base_visible["prefix"] + target + base_visible["suffix"] != source:
        raise fim.FIMReject("fim_sample_inconsistent",
                            "prefix/target/suffix do not reconstruct snapshot", sample_id=sample.get("sample_id"))
    masked_region = base_visible["edit_region"]["masked"]
    start_line = masked_region["start_line"]
    end_line = masked_region["end_line"]
    masked_lines = masked.splitlines(keepends=True)
    if start_line < 1 or start_line > len(masked_lines):
        raise fim.FIMReject("invalid_masked_region", "masked region outside snapshot")
    first_line_raw = masked_lines[start_line - 1]
    first_line_body = first_line_raw.rstrip("\r\n")
    terminator = _line_terminator(first_line_raw)
    replacement = _fit_replacement(target, terminator)
    marker_body = marker.rstrip("\r\n")
    if first_line_body != marker_body:
        raise fim.FIMReject("masked_line_mismatch", "masked snapshot line differs from marker")
    patched = ("".join(masked_lines[:start_line - 1]) + replacement + terminator
               + "".join(masked_lines[end_line:]))
    if patched != source:
        raise fim.FIMReject("replacement_anchor_mismatch",
                            "fixture replacement does not reconstruct source", task_id=task_id)
    base_hash = digest({path: masked})
    public_context = _public_context_for_completion(public_sample, condition, notes)
    public_context["operational_anchor"] = {
        "region": {"start_line": start_line, "end_line": end_line},
        "current_masked_line": first_line_body,
        "note": "replace this masked line with the bounded replacement text",
    }
    public_context["output_contract"] = {
        "type": "l3_local_edit",
        "mode": "patch",
        "region": {"start_line": start_line, "end_line": end_line},
        "base_hash_required": base_hash,
        "gap_allowed": "l3_need_context",
    }
    public_context["schema_version"] = fim.FIM_SAMPLE_SCHEMA
    projections = _build_role_projections(
        task_id=task_id, task_kind="completion", condition=condition,
        path=path, symbol=sample.get("symbol"), commit=sample.get("commit"),
        note=notes or "Complete the masked region from public context only.",
        public_context=public_context, l3_path=path,
        l3_region={"start_line": start_line, "end_line": end_line},
        l3_base_hash=base_hash, chunk_chars=chunk_chars,
        max_context_chunks=max_context_chunks, limits=limits)
    visibility = copy.deepcopy(public_sample.get("visibility") or {
        "initial_visible": ["prefix", "suffix", "source_metadata", "edit_region"],
        "tool_queryable": [],
        "hidden_target": ["target_text"],
        "private_oracle": ["source_snapshot"],
    })
    task = {
        "schema_version": TASK_SCHEMA,
        "version": VERSION,
        "task_id": task_id,
        "task_kind": "completion",
        "condition": condition,
        "sample_id": sample.get("sample_id"),
        "variant_id": public_sample.get("variant_id"),
        "repo": sample.get("repo"),
        "commit": sample.get("commit"),
        "path": path,
        "symbol": sample.get("symbol"),
        "source_group_id": sample.get("source_group_id"),
        "group_id": sample.get("group_id"),
        "supervision_key": sample.get("supervision_key"),
        "split": sample.get("split"),
        "independent_supervision": sample.get("independent_supervision"),
        "duplicate_supervision": sample.get("duplicate_supervision"),
        "visibility": visibility,
        "public_context": public_context,
        "public_context_sha256": digest(public_context),
        "hidden_target_sha256": sha256_text(target),
        "output_contract": public_context["output_contract"],
        "role_projections": projections,
        "role_mapping": copy.deepcopy(ROLE_MAPPING),
        "verification_plan": {
            "kind": "l3_bounded_patch_verification",
            "method": "base_hash_match + snapshot_match + atomic_temp_apply + ast_parse",
            "checks": ["base_hash_match", "patch_match_and_apply", "snapshot_match", "ast_parse"],
            "base_hash": base_hash,
            "path": path,
            "region": {"start_line": start_line, "end_line": end_line},
            "requires_external_runner": False,
            "unknown_is_not_negative": True,
        },
        "license": copy.deepcopy(sample.get("license")),
        "contamination": copy.deepcopy(sample.get("contamination")),
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
        "network_calls": 0,
        "teacher_calls": 0,
    }
    oracle = {
        "task_id": task_id,
        "task_kind": "completion",
        "condition": condition,
        "path": path,
        "base_snapshot_text": masked,
        "base_snapshot_sha256": sha256_text(masked),
        "base_hash": base_hash,
        "expected_source_text": source,
        "expected_source_sha256": sha256_text(source),
        "expected_replacement_text": replacement,
        "target_text": target,
        "target_sha256": sha256_text(target),
        "marker": marker,
        "region": {"start_line": start_line, "end_line": end_line},
        "source_snapshot": copy.deepcopy(private["source_snapshot"]),
        "fim_sample": copy.deepcopy(sample),
        "runtime_fixtures": copy.deepcopy(public_sample.get("runtime_fixtures") or {}),
        "target_must_be_hidden": True,
        "refactor_original_public": False,
    }
    return task, oracle


def _base_repair_task(*, task_id: str, sample: dict, repo_root: Path,
                      notes: str | None, chunk_chars: int,
                      max_context_chunks: int, limits=None) -> tuple[dict, dict]:
    history = sample.get("history") or {}
    if history.get("status") != "paired" or history.get("symbol") is None:
        raise fim.FIMReject("repair_requires_history_pair", "repair task needs a paired function history")
    path = sample["path"]
    symbol = sample["symbol"]
    parent_commit = history["parent_commit"]
    child_commit = history["child_commit"]
    if fim._direct_parent(Path(repo_root), child_commit) != parent_commit:
        raise fim.FIMReject("not_direct_parent", "history pair is not a direct parent/child")
    parent_source = cp.git_show(Path(repo_root), parent_commit, path)
    child_source = cp.git_show(Path(repo_root), child_commit, path)
    if sha256_text(parent_source) != history.get("old_file_sha256"):
        raise fim.FIMReject("history_old_file_mismatch", "parent file hash differs from history")
    if sha256_text(child_source) != history.get("new_file_sha256"):
        raise fim.FIMReject("history_new_file_mismatch", "child file hash differs from history")
    old_span = history["old_span"]
    new_span = history["new_span"]
    old_region_text = history["old_region_text"]
    new_region_text = history["new_region_text"]
    if _span_text(parent_source, old_span[0], old_span[1]) != old_region_text:
        raise fim.FIMReject("history_old_region_mismatch", "parent region differs from recorded history")
    if _span_text(child_source, new_span[0], new_span[1]) != new_region_text:
        raise fim.FIMReject("history_new_region_mismatch", "child region differs from recorded history")
    if new_span[0] < 1 or new_span[1] < new_span[0]:
        raise fim.FIMReject("invalid_history_span", "child history span is invalid")
    child_lines = child_source.splitlines(keepends=True)
    if new_span[1] > len(child_lines):
        raise fim.FIMReject("invalid_history_span", "child history span exceeds child file")
    child_terminator = _line_terminator(_span_text(child_source, new_span[0], new_span[1]))
    old_terminator = _line_terminator(old_region_text)
    buggy_region_text = old_region_text
    if old_terminator and old_terminator != child_terminator:
        buggy_region_text = old_region_text[:-len(old_terminator)] + child_terminator
    buggy_lines = (child_lines[:new_span[0] - 1] + [buggy_region_text]
                   + child_lines[new_span[1]:])
    buggy_source = "".join(buggy_lines)
    try:
        ast.parse(buggy_source)
    except SyntaxError as error:
        raise fim.FIMReject("repair_regression_unparseable",
                            "buggy regression snapshot does not parse") from error
    buggy_start = new_span[0]
    buggy_end = new_span[0] + len(buggy_region_text.splitlines()) - 1
    original_body, terminator = _patch_span(buggy_source, buggy_start, buggy_end)
    expected_replacement = _fit_replacement(new_region_text, terminator)
    patched_lines = buggy_source.splitlines(keepends=True)
    patched = ("".join(patched_lines[:buggy_start - 1]) + expected_replacement + terminator
               + "".join(patched_lines[buggy_end:]))
    if patched != child_source:
        raise fim.FIMReject("repair_replacement_does_not_restore_child",
                            "repaired target does not restore the child snapshot")
    base_hash = digest({path: buggy_source})
    current_node = cp.find_definition(buggy_source, symbol)[1]
    function_source = cp.function_source(buggy_source, current_node)
    target_function_source = cp.function_source(
        child_source, cp.find_definition(child_source, symbol)[1])
    public_context = {
        "task_kind": "repair",
        "condition": "history_repair",
        "repo": sample.get("repo"),
        "path": path,
        "symbol": symbol,
        "revision_context": {
            "history_parent_commit": parent_commit,
            "history_child_commit": child_commit,
            "snapshot_kind": "child_file_with_parent_target_body_regression",
            "snapshot_file_sha256": sha256_text(buggy_source),
            "git_blob": cp.git_blob(Path(repo_root), child_commit, path),
        },
        "buggy_region": {
            "start_line": buggy_start,
            "end_line": buggy_end,
            "text": buggy_region_text,
        },
        "function_source": function_source,
        "dependencies": copy.deepcopy(sample["model_visible"].get("dependencies")),
        "public_contract": copy.deepcopy(sample["model_visible"].get("public_contract")),
        "repair_goal": notes or "Repair the implementation so it satisfies the public contract and expected behavior.",
        "output_contract": {
            "type": "l3_local_edit",
            "mode": "patch",
            "region": {"start_line": buggy_start, "end_line": buggy_end},
            "base_hash_required": base_hash,
            "gap_allowed": "l3_need_context",
        },
    }
    projections = _build_role_projections(
        task_id=task_id, task_kind="repair", condition="history_repair",
        path=path, symbol=symbol, commit=child_commit,
        note=public_context["repair_goal"], public_context=public_context,
        l3_path=path, l3_region={"start_line": buggy_start, "end_line": buggy_end},
        l3_base_hash=base_hash, chunk_chars=chunk_chars,
        max_context_chunks=max_context_chunks, limits=limits)
    task = {
        "schema_version": TASK_SCHEMA,
        "version": VERSION,
        "task_id": task_id,
        "task_kind": "repair",
        "condition": "history_repair",
        "sample_id": sample.get("sample_id"),
        "variant_id": None,
        "repo": sample.get("repo"),
        "commit": child_commit,
        "path": path,
        "symbol": symbol,
        "history_parent_commit": parent_commit,
        "history_child_commit": child_commit,
        "source_group_id": sample.get("source_group_id"),
        "group_id": sample.get("group_id"),
        "supervision_key": sample.get("supervision_key"),
        "split": sample.get("split"),
        "independent_supervision": sample.get("independent_supervision"),
        "duplicate_supervision": sample.get("duplicate_supervision"),
        "visibility": {
            "initial_visible": ["path", "symbol", "revision_context", "buggy_region",
                                "function_source", "dependencies", "public_contract"],
            "hidden_target": ["target_text"],
            "private_oracle": ["source_snapshot", "child_source"],
        },
        "public_context": public_context,
        "public_context_sha256": digest(public_context),
        "hidden_target_sha256": sha256_text(new_region_text),
        "output_contract": public_context["output_contract"],
        "role_projections": projections,
        "role_mapping": copy.deepcopy(ROLE_MAPPING),
        "verification_plan": {
            "kind": "l3_bounded_patch_verification",
            "method": "base_hash_match + patch_apply + ast_parse + target_function_match_or_independent_tests",
            "checks": ["base_hash_match", "patch_match_and_apply", "ast_parse",
                       "target_function_match_or_independent_tests"],
            "base_hash": base_hash,
            "path": path,
            "region": {"start_line": buggy_start, "end_line": buggy_end},
            "requires_external_runner": False,
            "unknown_is_not_negative": True,
        },
        "license": copy.deepcopy(sample.get("license")),
        "contamination": copy.deepcopy(sample.get("contamination")),
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
        "network_calls": 0,
        "teacher_calls": 0,
    }
    oracle = {
        "task_id": task_id,
        "task_kind": "repair",
        "condition": "history_repair",
        "path": path,
        "symbol": symbol,
        "base_snapshot_text": buggy_source,
        "base_snapshot_sha256": sha256_text(buggy_source),
        "base_hash": base_hash,
        "expected_source_text": child_source,
        "expected_source_sha256": sha256_text(child_source),
        "expected_replacement_text": expected_replacement,
        "original_region_text": buggy_region_text,
        "original_body_text": original_body,
        "original_function_source": function_source,
        "target_function_source": target_function_source,
        "target_text": new_region_text,
        "target_sha256": sha256_text(new_region_text),
        "region": {"start_line": buggy_start, "end_line": buggy_end},
        "history": copy.deepcopy(history),
        "source_snapshot": copy.deepcopy(sample["private"]["source_snapshot"]),
        "fim_sample": copy.deepcopy(sample),
        "child_source_text": child_source,
        "parent_commit": parent_commit,
        "child_commit": child_commit,
        "target_must_be_hidden": True,
        "refactor_original_public": False,
    }
    return task, oracle


def _base_refactor_task(*, task_id: str, sample: dict, notes: str | None,
                        chunk_chars: int, max_context_chunks: int,
                        limits=None) -> tuple[dict, dict]:
    private = sample["private"]
    source = private["source_snapshot"]["source_text"]
    original_region = private["original_region"]
    start_line = original_region["start_line"]
    end_line = original_region["end_line"]
    original_text = private["target_text"]
    if _span_text(source, start_line, end_line) != original_text:
        raise fim.FIMReject("refactor_region_mismatch", "original region differs from snapshot")
    original_body, terminator = _patch_span(source, start_line, end_line)
    path = sample["path"]
    node = cp.find_definition(source, sample["symbol"])[1]
    function_source = cp.function_source(source, node)
    base_hash = digest({path: source})
    public_context = {
        "task_kind": "refactor",
        "condition": "behavior_preserving_refactor",
        "repo": sample.get("repo"),
        "commit": sample.get("commit"),
        "path": path,
        "symbol": sample.get("symbol"),
        "source_metadata": copy.deepcopy(sample["model_visible"].get("source_metadata")),
        "original_implementation": {
            "start_line": start_line,
            "end_line": end_line,
            "text": original_text,
        },
        "function_source": function_source,
        "dependencies": copy.deepcopy(sample["model_visible"].get("dependencies")),
        "public_contract": copy.deepcopy(sample["model_visible"].get("public_contract")),
        "refactor_goal": notes or "Refactor the visible implementation while preserving observable behavior and public contract.",
        "constraints": [
            "preserve_observable_behavior",
            "preserve_signature_and_docstring",
            "do_not_add_unproven_dependencies",
            "return_one_bounded_replacement_region",
        ],
        "output_contract": {
            "type": "l3_local_edit",
            "mode": "patch",
            "region": {"start_line": start_line, "end_line": end_line},
            "base_hash_required": base_hash,
            "gap_allowed": "l3_need_context",
        },
    }
    projections = _build_role_projections(
        task_id=task_id, task_kind="refactor", condition="behavior_preserving_refactor",
        path=path, symbol=sample.get("symbol"), commit=sample.get("commit"),
        note=public_context["refactor_goal"], public_context=public_context,
        l3_path=path, l3_region={"start_line": start_line, "end_line": end_line},
        l3_base_hash=base_hash, chunk_chars=chunk_chars,
        max_context_chunks=max_context_chunks, limits=limits)
    task = {
        "schema_version": TASK_SCHEMA,
        "version": VERSION,
        "task_id": task_id,
        "task_kind": "refactor",
        "condition": "behavior_preserving_refactor",
        "sample_id": sample.get("sample_id"),
        "variant_id": None,
        "repo": sample.get("repo"),
        "commit": sample.get("commit"),
        "path": path,
        "symbol": sample.get("symbol"),
        "source_group_id": sample.get("source_group_id"),
        "group_id": sample.get("group_id"),
        "supervision_key": sample.get("supervision_key"),
        "split": sample.get("split"),
        "independent_supervision": sample.get("independent_supervision"),
        "duplicate_supervision": sample.get("duplicate_supervision"),
        "visibility": {
            "initial_visible": ["path", "symbol", "original_implementation",
                                "function_source", "dependencies", "public_contract"],
            "hidden_target": ["new_refactored_implementation_absent_from_public_context"],
            "private_oracle": ["source_snapshot"],
            "original_implementation_visible": True,
        },
        "public_context": public_context,
        "public_context_sha256": digest(public_context),
        "hidden_target_sha256": None,
        "output_contract": public_context["output_contract"],
        "role_projections": projections,
        "role_mapping": copy.deepcopy(ROLE_MAPPING),
        "verification_plan": {
            "kind": "l3_bounded_patch_verification",
            "method": "base_hash_match + patch_apply + ast_parse + implementation_changed + behavior_equivalence_runner",
            "checks": ["base_hash_match", "patch_match_and_apply", "ast_parse",
                       "implementation_changed", "behavior_equivalence_runner"],
            "base_hash": base_hash,
            "path": path,
            "region": {"start_line": start_line, "end_line": end_line},
            "requires_external_runner": True,
            "unknown_is_not_negative": True,
        },
        "license": copy.deepcopy(sample.get("license")),
        "contamination": copy.deepcopy(sample.get("contamination")),
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
        "network_calls": 0,
        "teacher_calls": 0,
    }
    oracle = {
        "task_id": task_id,
        "task_kind": "refactor",
        "condition": "behavior_preserving_refactor",
        "path": path,
        "symbol": sample.get("symbol"),
        "base_snapshot_text": source,
        "base_snapshot_sha256": sha256_text(source),
        "base_hash": base_hash,
        "expected_source_text": source,
        "expected_source_sha256": sha256_text(source),
        "expected_replacement_text": None,
        "original_region_text": original_text,
        "original_body_text": original_body,
        "original_function_source": function_source,
        "target_text": None,
        "target_sha256": None,
        "region": {"start_line": start_line, "end_line": end_line},
        "original_snapshot": copy.deepcopy(source),
        "source_snapshot": copy.deepcopy(private["source_snapshot"]),
        "fim_sample": copy.deepcopy(sample),
        "target_must_be_hidden": False,
        "refactor_original_public": True,
    }
    return task, oracle


def _required_signatures(source: str) -> list[dict]:
    tree = ast.parse(source)
    result = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            result.append({
                "name": node.name,
                "args": [arg.arg for arg in node.args.args],
                "vararg": node.args.vararg.arg if node.args.vararg else None,
                "kwarg": node.args.kwarg.arg if node.args.kwarg else None,
            })
    return result


def _base_continuation_task(*, task_id: str, sample: dict, repo_root: Path,
                            notes: str | None, chunk_chars: int,
                            max_context_chunks: int, limits=None) -> tuple[dict, dict]:
    history = sample.get("history") or {}
    if history.get("status") != "paired" or not history.get("new_span"):
        raise fim.FIMReject("continuation_requires_history", "continuation needs paired inserted region")
    path = sample["path"]
    parent_commit = history["parent_commit"]
    child_commit = history["child_commit"]
    if fim._direct_parent(Path(repo_root), child_commit) != parent_commit:
        raise fim.FIMReject("not_direct_parent", "history pair is not a direct parent/child")
    parent_source = cp.git_show(Path(repo_root), parent_commit, path)
    child_source = cp.git_show(Path(repo_root), child_commit, path)
    if sha256_text(parent_source) != history.get("old_file_sha256"):
        raise fim.FIMReject("history_old_file_mismatch", "parent file hash differs from history")
    if sha256_text(child_source) != history.get("new_file_sha256"):
        raise fim.FIMReject("history_new_file_mismatch", "child file hash differs from history")
    new_span = history["new_span"]
    child_lines = child_source.splitlines(keepends=True)
    prefix = "".join(child_lines[:new_span[0] - 1])
    target = "".join(child_lines[new_span[0] - 1:new_span[1]])
    suffix = "".join(child_lines[new_span[1]:])
    if target != history["new_region_text"]:
        raise fim.FIMReject("history_new_region_mismatch", "child inserted span differs from history")
    if prefix + target + suffix != child_source:
        raise fim.FIMReject("continuation_split_inconsistent", "prefix/target/suffix do not reconstruct child")
    marker = "# " + _DEFAULT_MARKER + " " + digest([task_id])[:12] + "\n"
    base_snapshot = prefix + marker
    start_line = prefix.count("\n") + 1
    replacement = _fit_replacement(target, "\n")
    patched = prefix + replacement + "\n"
    if patched != prefix + target:
        raise fim.FIMReject("continuation_replacement_mismatch",
                            "replacement does not reconstruct inserted region")
    base_hash = digest({path: base_snapshot})
    signatures = _required_signatures(target)
    public_context = {
        "task_kind": "continuation",
        "condition": "history_continuation",
        "repo": sample.get("repo"),
        "path": path,
        "parent_commit": parent_commit,
        "prefix": prefix,
        "prefix_line_count": len(prefix.splitlines()),
        "required_signatures": signatures,
        "dependencies": copy.deepcopy(sample["model_visible"].get("dependencies")),
        "continuation_goal": notes or "Continue the file after the visible prefix with the required declarations and behavior.",
        "suffix_hidden": True,
        "output_contract": {
            "type": "l3_local_edit",
            "mode": "patch",
            "region": {"start_line": start_line, "end_line": start_line},
            "base_hash_required": base_hash,
            "gap_allowed": "l3_need_context",
        },
    }
    projections = _build_role_projections(
        task_id=task_id, task_kind="continuation", condition="history_continuation",
        path=path, symbol=None, commit=child_commit,
        note=public_context["continuation_goal"], public_context=public_context,
        l3_path=path, l3_region={"start_line": start_line, "end_line": start_line},
        l3_base_hash=base_hash, chunk_chars=chunk_chars,
        max_context_chunks=max_context_chunks, limits=limits)
    task = {
        "schema_version": TASK_SCHEMA,
        "version": VERSION,
        "task_id": task_id,
        "task_kind": "continuation",
        "condition": "history_continuation",
        "sample_id": sample.get("sample_id"),
        "variant_id": None,
        "repo": sample.get("repo"),
        "commit": child_commit,
        "path": path,
        "symbol": None,
        "parent_commit": parent_commit,
        "child_commit": child_commit,
        "source_group_id": sample.get("source_group_id"),
        "group_id": sample.get("group_id"),
        "supervision_key": sample.get("supervision_key"),
        "split": sample.get("split"),
        "independent_supervision": sample.get("independent_supervision"),
        "duplicate_supervision": sample.get("duplicate_supervision"),
        "visibility": {
            "initial_visible": ["path", "parent_commit", "prefix", "prefix_line_count",
                                "required_signatures", "dependencies"],
            "hidden_target": ["target_text", "continuation_suffix"],
            "private_oracle": ["source_snapshot", "child_source"],
        },
        "public_context": public_context,
        "public_context_sha256": digest(public_context),
        "hidden_target_sha256": sha256_text(target),
        "output_contract": public_context["output_contract"],
        "role_projections": projections,
        "role_mapping": copy.deepcopy(ROLE_MAPPING),
        "verification_plan": {
            "kind": "l3_bounded_patch_verification",
            "method": "base_hash_match + patch_apply + ast_parse + required_signatures + snapshot_match",
            "checks": ["base_hash_match", "patch_match_and_apply", "ast_parse",
                       "required_signatures_present", "continuation_snapshot_match"],
            "base_hash": base_hash,
            "path": path,
            "region": {"start_line": start_line, "end_line": start_line},
            "requires_external_runner": False,
            "unknown_is_not_negative": True,
        },
        "license": copy.deepcopy(sample.get("license")),
        "contamination": copy.deepcopy(sample.get("contamination")),
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
        "network_calls": 0,
        "teacher_calls": 0,
    }
    oracle = {
        "task_id": task_id,
        "task_kind": "continuation",
        "condition": "history_continuation",
        "path": path,
        "base_snapshot_text": base_snapshot,
        "base_snapshot_sha256": sha256_text(base_snapshot),
        "base_hash": base_hash,
        "expected_source_text": child_source,
        "expected_source_sha256": sha256_text(child_source),
        "expected_replacement_text": replacement,
        "marker_line": marker,
        "prefix": prefix,
        "suffix": suffix,
        "target_text": target,
        "target_sha256": sha256_text(target),
        "required_signatures": signatures,
        "region": {"start_line": start_line, "end_line": start_line},
        "history": copy.deepcopy(history),
        "source_snapshot": copy.deepcopy(sample["private"]["source_snapshot"]),
        "fim_sample": copy.deepcopy(sample),
        "child_source_text": child_source,
        "parent_commit": parent_commit,
        "child_commit": child_commit,
        "target_must_be_hidden": True,
        "refactor_original_public": False,
    }
    return task, oracle


def _find_sample(samples: list[dict], *, kind: str | None = None,
                 sample_id: str | None = None) -> dict | None:
    if sample_id:
        for row in samples:
            if row.get("sample_id") == sample_id:
                return row
    for row in samples:
        if kind is not None and row.get("source_kind") != kind:
            continue
        return row
    return None


def build_tasks_from_bundle(bundle: dict, *, repo_root: Path = ROOT,
                            config: dict | None = None) -> dict:
    """Derive completion/repair/refactor/continuation tasks from the 5a bundle."""
    if not isinstance(bundle, dict) or bundle.get("schema_version") != fim.BUNDLE_SCHEMA:
        raise fim.FIMReject("invalid_bundle", "teacher tasks require the 5a offline bundle")
    config = dict(config or {})
    notes_cfg = config.get("task_notes") or {}
    chunk_chars = int(config.get("chunk_chars", 4000))
    max_context_chunks = int(config.get("max_context_chunks", 48))
    limits = config.get("limits")
    samples = list(bundle.get("fim_samples") or [])
    variants = list(bundle.get("condition_variants") or [])
    tasks, oracles = [], {}

    def add(task, oracle):
        guard_public_projection(task["role_projections"]["L1"], task, oracle)
        guard_public_projection(task["role_projections"]["L2"], task, oracle)
        guard_public_projection(task["role_projections"]["L3"], task, oracle)
        _ensure_no_forbidden_keys(task["public_context"], "public_context")
        public(task["public_context"])
        tasks.append(task)
        oracles[task["task_id"]] = oracle

    primary = config.get("primary_samples") or {}
    base_completion = _find_sample(
        samples, sample_id=primary.get("completion"), kind="function_body")
    if base_completion is None:
        base_completion = _find_sample(samples, kind="function_body")
    if base_completion is None:
        raise fim.FIMReject("missing_completion_sample", "bundle lacks a function body sample")
    completion_id = "real-repo:completion:" + (base_completion.get("sample_id") or "sample")
    task, oracle = _base_completion_task(
        task_id=completion_id, sample=base_completion, public_sample=base_completion,
        condition="base",
        notes=(notes_cfg.get(base_completion.get("sample_id")) or {}).get("completion"),
        chunk_chars=chunk_chars, max_context_chunks=max_context_chunks, limits=limits)
    add(task, oracle)

    history_sample = _find_sample(samples, sample_id=primary.get("history"))
    if history_sample is None:
        history_sample = next((row for row in samples
                               if (row.get("history") or {}).get("status") == "paired"
                               and row.get("source_kind") == "function_body"), None)
    if history_sample is not None:
        for variant in variants:
            condition = variant.get("condition")
            base_sample_id = variant.get("base_sample_id")
            base = next((row for row in samples if row.get("sample_id") == base_sample_id),
                        history_sample)
            condition_id = "real-repo:completion:%s:%s" % (
                base_sample_id and base_sample_id.replace("fim:", "") or "history",
                condition)
            task, oracle = _base_completion_task(
                task_id=condition_id, sample=base, public_sample=variant,
                condition=condition,
                notes=(notes_cfg.get(base_sample_id) or {}).get("completion"),
                chunk_chars=chunk_chars, max_context_chunks=max_context_chunks,
                limits=limits)
            add(task, oracle)
        repair_id = "real-repo:repair:" + (history_sample.get("sample_id") or "history")
        task, oracle = _base_repair_task(
            task_id=repair_id, sample=history_sample, repo_root=Path(repo_root),
            notes=(notes_cfg.get(history_sample.get("sample_id")) or {}).get("repair"),
            chunk_chars=chunk_chars, max_context_chunks=max_context_chunks, limits=limits)
        add(task, oracle)

    refactor_sample = _find_sample(samples, sample_id=primary.get("refactor")) or base_completion
    refactor_id = "real-repo:refactor:" + (refactor_sample.get("sample_id") or "sample")
    task, oracle = _base_refactor_task(
        task_id=refactor_id, sample=refactor_sample,
        notes=(notes_cfg.get(refactor_sample.get("sample_id")) or {}).get("refactor"),
        chunk_chars=chunk_chars, max_context_chunks=max_context_chunks, limits=limits)
    add(task, oracle)

    region_sample = _find_sample(samples, sample_id=primary.get("continuation"))
    if region_sample is None:
        region_sample = _find_sample(samples, kind="code_region")
    if region_sample is None:
        region_sample = next((row for row in samples
                              if row.get("source_kind") == "code_region"), None)
    if region_sample is not None:
        continuation_id = "real-repo:continuation:" + (
            region_sample.get("sample_id") or "region").replace("fim:", "")
        task, oracle = _base_continuation_task(
            task_id=continuation_id, sample=region_sample, repo_root=Path(repo_root),
            notes=(notes_cfg.get(region_sample.get("sample_id")) or {}).get("continuation"),
            chunk_chars=chunk_chars, max_context_chunks=max_context_chunks, limits=limits)
        add(task, oracle)

    counts = {
        "tasks": len(tasks),
        "by_kind": {kind: sum(1 for row in tasks if row["task_kind"] == kind)
                    for kind in TASK_KINDS},
        "conditions": sorted({row["condition"] for row in tasks}),
        "fim_conditions": sorted({row["condition"] for row in tasks
                                  if row["condition"] in fim.CONDITIONS}),
        "role_projections": sum(len(row["role_projections"]) for row in tasks),
    }
    return {
        "schema_version": TASK_BUNDLE_SCHEMA,
        "version": VERSION,
        "tasks": tasks,
        "private_oracles": oracles,
        "role_mapping": copy.deepcopy(ROLE_MAPPING),
        "counts": counts,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
        "network_calls": 0,
        "teacher_calls": 0,
    }


# ---------------------------------------------------------------------------
# Independent verification


def _window_text(text: str) -> dict:
    return {
        "sha256": sha256_text(text),
        "length": len(text),
    }


def verify_task_oracle(task: dict, oracle: dict, *, repo_root: Path = ROOT) -> dict:
    """Re-check pinned history/snapshot evidence before any verdict is issued."""
    reasons = []
    path = oracle.get("path") or task.get("path")
    base_text = oracle.get("base_snapshot_text")
    expected_source = oracle.get("expected_source_text")
    if not isinstance(base_text, str) or not isinstance(expected_source, str):
        return {"consistent": False, "reasons": ["missing_snapshot_text"]}
    if sha256_text(base_text) != oracle.get("base_snapshot_sha256"):
        reasons.append("base_snapshot_sha256_mismatch")
    if sha256_text(expected_source) != oracle.get("expected_source_sha256"):
        reasons.append("expected_source_sha256_mismatch")
    if oracle.get("base_hash") != digest({path: base_text}):
        reasons.append("base_hash_mismatch")
    fim_sample = oracle.get("fim_sample")
    if isinstance(fim_sample, dict):
        check = fim.verify_fim_sample(fim_sample, Path(repo_root))
        if not check.get("consistent"):
            reasons.extend("fim_sample:" + reason for reason in check.get("reasons") or [])
    kind = oracle.get("task_kind")
    if kind == "completion":
        source_snapshot = oracle.get("source_snapshot") or {}
        source = source_snapshot.get("source_text")
        target = oracle.get("target_text")
        marker = oracle.get("marker")
        visible = (fim_sample or {}).get("model_visible") or {}
        if source != expected_source:
            reasons.append("completion_source_mismatch")
        if isinstance(target, str) and isinstance(marker, str):
            if marker and target in marker:
                reasons.append("target_inside_marker")
        if isinstance(source, str) and isinstance(target, str) and isinstance(marker, str):
            prefix = visible.get("prefix")
            suffix = visible.get("suffix")
            if isinstance(prefix, str) and isinstance(suffix, str):
                if prefix + target + suffix != source:
                    reasons.append("completion_reversibility_mismatch")
                if prefix + marker + suffix != base_text:
                    reasons.append("completion_masked_snapshot_mismatch")
        if oracle.get("target_must_be_hidden"):
            if isinstance(target, str) and target and _contains_text(base_text, target):
                reasons.append("target_in_base_snapshot")
    elif kind in ("repair", "continuation"):
        history = oracle.get("history") or {}
        parent_commit = oracle.get("parent_commit") or history.get("parent_commit")
        child_commit = oracle.get("child_commit") or history.get("child_commit")
        try:
            if fim._direct_parent(Path(repo_root), child_commit) != parent_commit:
                reasons.append("history_not_direct_parent")
            parent_source = cp.git_show(Path(repo_root), parent_commit, path)
            child_source = cp.git_show(Path(repo_root), child_commit, path)
        except Exception:
            parent_source = child_source = None
            reasons.append("history_git_unreadable")
        if parent_source is not None:
            if sha256_text(parent_source) != history.get("old_file_sha256"):
                reasons.append("history_old_file_mismatch")
            if sha256_text(child_source) != history.get("new_file_sha256"):
                reasons.append("history_new_file_mismatch")
            if kind == "repair":
                if child_source != expected_source:
                    reasons.append("repair_expected_source_not_child")
                old_span = history.get("old_span") or []
                if len(old_span) == 2:
                    if _span_text(parent_source, old_span[0], old_span[1]) != history.get("old_region_text"):
                        reasons.append("repair_parent_region_mismatch")
                new_span = history.get("new_span") or []
                if len(new_span) == 2 and child_source is not None:
                    if _span_text(child_source, new_span[0], new_span[1]) != history.get("new_region_text"):
                        reasons.append("repair_child_region_mismatch")
                    child_lines = child_source.splitlines(keepends=True)
                    old_region_text = history.get("old_region_text") or ""
                    child_terminator = _line_terminator(
                        _span_text(child_source, new_span[0], new_span[1]))
                    old_terminator = _line_terminator(old_region_text)
                    buggy_region_text = old_region_text
                    if old_terminator and old_terminator != child_terminator:
                        buggy_region_text = old_region_text[:-len(old_terminator)] + child_terminator
                    buggy_source = "".join(
                        child_lines[:new_span[0] - 1] + [buggy_region_text]
                        + child_lines[new_span[1]:])
                    if buggy_source != base_text:
                        reasons.append("repair_base_snapshot_mismatch")
                    region = oracle.get("region") or {}
                    if oracle.get("original_region_text") != _span_text(
                            base_text, region.get("start_line", 1),
                            region.get("end_line", 1)):
                        reasons.append("repair_regression_region_mismatch")
                    if oracle.get("target_function_source") != cp.function_source(
                            child_source, cp.find_definition(child_source, oracle.get("symbol"))[1]):
                        reasons.append("repair_target_function_mismatch")
            if kind == "continuation":
                if oracle.get("prefix", "") + oracle.get("target_text", "") + oracle.get("suffix", "") != child_source:
                    reasons.append("continuation_split_mismatch")
                if base_text != oracle.get("prefix", "") + oracle.get("marker_line", ""):
                    reasons.append("continuation_base_snapshot_mismatch")
                target = oracle.get("target_text")
                marker_line = oracle.get("marker_line")
                if isinstance(target, str) and isinstance(marker_line, str) and target and target in marker_line:
                    reasons.append("target_inside_marker")
    elif kind == "refactor":
        source_snapshot = oracle.get("source_snapshot") or {}
        if source_snapshot.get("source_text") != base_text:
            reasons.append("refactor_source_snapshot_mismatch")
        region = oracle.get("region") or {}
        if oracle.get("original_region_text") != _span_text(
                base_text, region.get("start_line", 1), region.get("end_line", 1)):
            reasons.append("refactor_original_region_mismatch")
    if oracle.get("target_must_be_hidden"):
        target = oracle.get("target_text")
        if isinstance(target, str) and target:
            for role, projection in (task.get("role_projections") or {}).items():
                if _contains_text(projection, target):
                    reasons.append("target_leak_in_projection_" + role)
            if _contains_text(task.get("public_context") or {}, target):
                reasons.append("target_leak_in_public_context")
    return {"consistent": not reasons, "reasons": sorted(set(reasons))}


class _CompletionReconstructionRunner(layered.IndependentTestRunner):
    """Separate exact-source reconstruction from unverified functionality.

    Completion oracles in this offline bundle have no independent behavioral
    fixture.  A parseable alternative implementation is therefore recorded as
    UNKNOWN (not a negative sample); only a syntax error is an executed FAIL,
    and an exact fixed-commit reconstruction plus syntax check is accepted as
    PASS while functional correctness remains explicitly UNKNOWN.
    """

    isolation_boundary = (
        'temporary-copy-only; exact fixed-source reconstruction and AST syntax '
        'check; no independent behavioral oracle'
    )

    def __init__(self, path: str, expected_source: str, *, name: str = 'real-repo-completion',
                 limits=None):
        self.limits = layered.resolve_limits(limits)
        self.path = path
        self.expected_source = expected_source
        self.name = name

    def run(self, root, *, context=None):
        patched_file = Path(root) / self.path
        patched = patched_file.read_text(encoding='utf-8')
        cases = []
        try:
            ast.parse(patched)
            syntax_ok = True
            cases.append({'name': 'syntax_parse', 'status': 'PASS'})
        except SyntaxError as error:
            syntax_ok = False
            cases.append({'name': 'syntax_parse', 'status': 'FAIL',
                          'reason': 'patched source does not parse: ' + type(error).__name__})
        exact = patched == self.expected_source
        cases.append({
            'name': 'exact_source_reconstruction',
            'status': 'PASS' if exact else 'UNKNOWN',
            'reason': None if exact else
            'text differs from fixed-commit source; exact reconstruction not achieved',
        })
        cases.append({
            'name': 'functional_correctness',
            'status': 'UNKNOWN',
            'reason': 'no independent behavioral oracle supplied for completion reconstruction',
        })
        if not syntax_ok:
            status = 'FAIL'
        elif exact:
            status = 'PASS'
        else:
            status = 'UNKNOWN'
        payload = dict(
            kind='l3_fixture_test_result', mode=self.mode, name=self.name,
            status=status, cases=cases,
            isolation_boundary=self.isolation_boundary,
            network_enabled=False, os_sandbox=False, training_eligible=False,
        )
        public(payload)
        return copy.deepcopy(payload)


def _auto_runner(task: dict, oracle: dict, *, limits=None) -> layered.IndependentTestRunner:
    """Build the deterministic non-network fallback test runner for one task."""
    limits = layered.resolve_limits(limits)
    kind = oracle.get("task_kind")
    path = oracle["path"]
    expected_source = oracle.get("expected_source_text")
    base_text = oracle.get("base_snapshot_text")

    def read_patched(root):
        destination = Path(root) / path
        return destination.read_text(encoding="utf-8")

    if kind == "completion":
        if not isinstance(expected_source, str) or not expected_source:
            raise ValueError("completion oracle lacks expected_source_text")
        return _CompletionReconstructionRunner(
            path, expected_source, name="real-repo-completion", limits=limits)

    if kind == "continuation":
        def continuation_match(root, _context):
            patched = read_patched(root)
            suffix = oracle.get("suffix", "")
            if patched + suffix != expected_source:
                return {"status": "FAIL", "reason": "patched prefix plus hidden suffix differs from child source"}
            try:
                tree = ast.parse(patched)
            except SyntaxError as error:
                return {"status": "FAIL", "reason": "patched continuation does not parse: " + type(error).__name__}
            present = {}
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    present[node.name] = {
                        "args": [arg.arg for arg in node.args.args],
                        "vararg": node.args.vararg.arg if node.args.vararg else None,
                        "kwarg": node.args.kwarg.arg if node.args.kwarg else None,
                    }
            missing = [row["name"] for row in oracle.get("required_signatures") or []
                       if present.get(row["name"]) != {
                           "args": row.get("args"), "vararg": row.get("vararg"),
                           "kwarg": row.get("kwarg")}]
            if missing:
                return {"status": "FAIL", "reason": "required signatures missing: " + ",".join(missing)}
            return {"status": "PASS", "reason": "continuation reconstructs child snapshot and required signatures"}
        return layered.FixtureTestRunner(
            [("continuation_snapshot_and_signatures", continuation_match)],
            name="real-repo-continuation", limits=limits)

    if kind == "repair":
        def compile_parse(root, _context):
            patched = read_patched(root)
            try:
                ast.parse(patched)
            except SyntaxError as error:
                return {"status": "FAIL", "reason": "patched repair does not parse: " + type(error).__name__}
            return {"status": "PASS", "reason": "patched repair parses"}

        def target_region_match(root, _context):
            patched = read_patched(root)
            symbol = oracle.get("symbol")
            try:
                patched_node = cp.find_definition(patched, symbol)[1]
                patched_function = cp.function_source(patched, patched_node)
            except Exception:
                return {"status": "UNKNOWN",
                        "reason": "candidate repair does not define the target symbol; an independent behavior runner is required"}
            if patched_function == oracle.get("target_function_source"):
                return {"status": "PASS", "reason": "patched repair matches target function"}
            return {"status": "UNKNOWN",
                    "reason": "patched repair differs from target function; an independent behavior runner is required"}
        return layered.FixtureTestRunner(
            [("repair_parse", compile_parse), ("target_region_match", target_region_match)],
            name="real-repo-repair", limits=limits)

    # refactor
    def refactor_parse(root, _context):
        patched = read_patched(root)
        try:
            ast.parse(patched)
        except SyntaxError as error:
            return {"status": "FAIL", "reason": "patched refactor does not parse: " + type(error).__name__}
        return {"status": "PASS", "reason": "patched refactor parses"}

    def implementation_changed(root, _context):
        patched = read_patched(root)
        symbol = oracle.get("symbol")
        try:
            patched_node = cp.find_definition(patched, symbol)[1]
            patched_function = cp.function_source(patched, patched_node)
        except Exception:
            return {"status": "FAIL", "reason": "candidate does not define the target symbol"}
        if patched_function == oracle.get("original_function_source"):
            return {"status": "FAIL", "reason": "candidate is identical to the original implementation"}
        return {"status": "PASS", "reason": "candidate changed the bounded implementation region"}

    def behavior_equivalence(root, _context):
        return {"status": "UNKNOWN",
                "reason": "independent behavior-equivalence runner is required for refactor verification"}

    return layered.FixtureTestRunner(
        [("refactor_parse", refactor_parse),
         ("implementation_changed", implementation_changed),
         ("behavior_equivalence", behavior_equivalence)],
        name="real-repo-refactor", limits=limits)


def _verification_core(*, task: dict, role: str, candidate_id: str,
                       candidate_value, status: str, executed: bool,
                       reason: str, checks: dict, test_result=None,
                       snapshot_digest=None, patch_digest=None,
                       tamper=None, honest_unknown=False) -> dict:
    core = {
        "schema_version": VERIFICATION_SCHEMA,
        "version": VERSION,
        "kind": "real-repo-independent-verification",
        "task_id": task["task_id"],
        "task_kind": task["task_kind"],
        "condition": task["condition"],
        "role": role,
        "candidate_id": candidate_id,
        "status": status,
        "executed": bool(executed),
        "authority": "independent_validator",
        "reason": reason,
        "checks": copy.deepcopy(checks),
        "test_result": copy.deepcopy(test_result),
        "snapshot_digest": snapshot_digest,
        "patch_digest": patch_digest,
        "tamper_detected": bool(tamper),
        "honest_unknown": bool(honest_unknown),
        "negative_sample": False if not executed or status == "UNKNOWN" else None,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
        "network_calls": 0,
        "teacher_calls": 0,
    }
    try:
        public(core["reason"])
    except Exception:
        core["reason"] = "sensitive verification detail withheld"
    return core


def _persist_verification(store, core: dict) -> dict:
    artifact_ref = store.artifact(core)
    record = dict(core, evidence_ref=artifact_ref)
    raw_id = "real-repo-verification:" + digest([
        core["task_id"], core["role"], core["candidate_id"], core["status"], artifact_ref])
    record["verification_ref"] = raw_id
    store.append("raw", raw_id, record)
    return record


def _candidate_value_from_row(store, candidate_row: dict):
    raw_ref = candidate_row.get("raw_ref")
    raw = store.read(raw_ref) if isinstance(raw_ref, str) and raw_ref else candidate_row.get("raw_output")
    if isinstance(raw, str):
        return layered.adapt_role_output(raw)["value"]
    if isinstance(raw, dict):
        return copy.deepcopy(raw)
    raise ValueError("candidate output must be JSON object or JSON text")


def _candidate_value(candidate_value):
    if isinstance(candidate_value, str):
        try:
            return json.loads(candidate_value)
        except ValueError:
            return copy.deepcopy(candidate_value)
    return copy.deepcopy(candidate_value)


def verify_candidate(store, task: dict, oracle: dict, role: str, candidate_id: str,
                     candidate_value, *, runner=None, repo_root: Path = ROOT,
                     limits=None) -> dict:
    """Independently verify one role candidate; persist the verification record.

    Returns a dict with status ``PASS``/``FAIL``/``UNKNOWN``, ``executed`` and
    ``evidence_ref``.  UNKNOWN/not-executed verdicts are never negative samples.
    """
    if role not in ROLES:
        raise ValueError("unknown role: " + str(role))
    limits = layered.resolve_limits(limits)
    consistency = verify_task_oracle(task, oracle, repo_root=repo_root)
    if not consistency["consistent"]:
        raise SnapshotTamperError(
            "task oracle/snapshot evidence failed integrity check: "
            + ", ".join(consistency["reasons"]))
    value = _candidate_value(candidate_value)
    projection = task["role_projections"][role]
    role_validator = _make_validator(task, role, limits)
    try:
        public(value)
        role_validator(value)
    except Exception as error:
        core = _verification_core(
            task=task, role=role, candidate_id=candidate_id, candidate_value=value,
            status="FAIL", executed=True, reason="role output validation failed: " + str(error)[:300],
            checks={"role_output_valid": False})
        return _persist_verification(store, core)

    if layered.is_gap_output(role, value) or is_unknown_outcome(value):
        core = _verification_core(
            task=task, role=role, candidate_id=candidate_id, candidate_value=value,
            status="UNKNOWN", executed=False,
            reason="explicit gap/UNKNOWN output is not a negative sample",
            checks={"role_output_valid": True, "gap": True},
            honest_unknown=True)
        return _persist_verification(store, core)

    if role in ("L1", "L2"):
        checks = {
            "role_output_valid": True,
            "target_binding": value.get("target") == task["task_id"],
            "public_only": True,
        }
        if role == "L2" and value.get("kind") == "bir_body":
            checks["bir_candidate"] = True
            checks["function_matches_projection"] = value.get("function") == projection["bcs"]["function"]
        status = "PASS" if all(v is True for v in checks.values()) else "FAIL"
        reason = ("deterministic %s output/target/public-leak check passed" % role
                  if status == "PASS" else "deterministic %s binding check failed" % role)
        core = _verification_core(
            task=task, role=role, candidate_id=candidate_id, candidate_value=value,
            status=status, executed=True, reason=reason, checks=checks)
        return _persist_verification(store, core)

    # L3: bounded patch against the pinned base snapshot.
    if not isinstance(value, dict):
        core = _verification_core(
            task=task, role=role, candidate_id=candidate_id, candidate_value=value,
            status="FAIL", executed=True, reason="L3 candidate is not a JSON object",
            checks={"role_output_valid": True, "object": False})
        return _persist_verification(store, core)
    snapshot = layered.L3PatchSnapshot({oracle["path"]: oracle["base_snapshot_text"]},
                                       limits=limits)
    if snapshot.base_hash != oracle["base_hash"]:
        raise SnapshotTamperError("L3 snapshot base hash does not match oracle base_hash")
    effective_runner = runner if runner is not None else _auto_runner(task, oracle, limits=limits)
    verifier = layered.L3PatchVerifier(snapshot, limits=limits)
    result = verifier.verify(
        value, projection=projection, base_hash=oracle["base_hash"],
        test_runner=effective_runner, trajectory_id=task["task_id"], attempt_id=candidate_id)
    raw_status = str(result.get("status") or "UNKNOWN").upper()
    if raw_status == "PASS":
        status, executed, reason = "PASS", True, "L3 patch matched, applied and passed independent checks"
    elif raw_status == "FAIL":
        status, executed, reason = "FAIL", True, "L3 patch/independent checks failed: " + str(result.get("reason"))[:300]
    else:
        status, executed, reason = "UNKNOWN", False, "independent verification inconclusive: " + str(result.get("reason"))[:300]
    if (task["task_kind"] == "refactor" and status == "PASS" and isinstance(value, dict)
            and value.get("replacement") == oracle.get("original_body_text")):
        status, executed = "FAIL", True
        reason = "refactor candidate is identical to the original implementation"
    checks = {
        "stage": result.get("stage"),
        "error_code": result.get("error_code"),
        "snapshot_digest": result.get("snapshot_digest"),
        "patch_digest": result.get("patch_digest"),
        "test_status": (result.get("test_result") or {}).get("status"),
        "counterexample_categories": copy.deepcopy(result.get("counterexample_categories") or []),
    }
    if task["task_kind"] == "completion":
        case_status = {
            row.get("name"): row.get("status")
            for row in ((result.get("test_result") or {}).get("cases") or [])
            if isinstance(row, dict)
        }
        checks["syntax_parse"] = case_status.get("syntax_parse") == "PASS"
        checks["exact_source_reconstruction"] = (
            case_status.get("exact_source_reconstruction") == "PASS")
        checks["functional_correctness"] = case_status.get(
            "functional_correctness", "UNKNOWN")
    core = _verification_core(
        task=task, role=role, candidate_id=candidate_id, candidate_value=value,
        status=status, executed=executed, reason=reason, checks=checks,
        test_result=result.get("test_result"),
        snapshot_digest=result.get("snapshot_digest"),
        patch_digest=result.get("patch_digest"),
        honest_unknown=(raw_status == "UNKNOWN"))
    return _persist_verification(store, core)


# ---------------------------------------------------------------------------
# Teacher-side production wiring (offline producer injected by caller)


def _append_once(store, channel: str, record_id: str, payload) -> str:
    safe(payload)
    existing = store.get(channel, record_id)
    if existing is not None:
        if digest(existing) != digest(payload):
            raise ValueError("conflicting immutable record ID: channel=%s, id=%s"
                             % (channel, record_id))
        return "duplicate"
    return store.append(channel, record_id, payload)


class BudgetedProducer:
    """Bound the number of new producer calls; ledger replay never consumes budget."""

    def __init__(self, producer, *, max_calls):
        if max_calls is not None and (type(max_calls) is not int or max_calls < 0):
            raise ValueError("max_teacher_calls must be a non-negative integer or None")
        if not (callable(getattr(producer, "propose", None)) or callable(producer)):
            raise TypeError("producer must provide propose(request) or be callable")
        self._producer = producer
        self.max_calls = max_calls
        self.calls = 0

    def propose(self, request):
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise TeacherBudgetExceeded("teacher call budget exhausted at %d call(s)" % self.max_calls)
        method = getattr(self._producer, "propose", None)
        if not callable(method):
            method = self._producer
        self.calls += 1
        return method(copy.deepcopy(request))

    def __getattr__(self, name):
        return getattr(self.__dict__["_producer"], name)


def _reject_forbidden_claims(value, role: str):
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in _TEACHER_FORBIDDEN_CLAIM_KEYS and child:
                raise layered.LayeredSchemaError(
                    role, "forbidden tool claim under tool_unavailable: " + str(key),
                    code="FORBIDDEN_TOOL_CLAIM", error_class="FORMAT")
            _reject_forbidden_claims(child, role)
    elif isinstance(value, list):
        for child in value:
            _reject_forbidden_claims(child, role)


def _make_validator(task: dict, role: str, limits):
    projection = task["role_projections"][role]
    condition = task.get("condition")

    def validator(value):
        result = layered.validate_role_output(role, value, projection=projection, limits=limits)
        if condition == "tool_unavailable":
            _reject_forbidden_claims(value, role)
        return result

    return validator


def record_condition_observations(store, task: dict, oracle: dict) -> list[dict]:
    """For queryable condition, persist runtime query observations separately.

    The initial projection contains only the query catalog; fixture responses
    are recorded as runtime observations, never as teacher generation.
    """
    if task.get("condition") != "queryable":
        return []
    fixtures = oracle.get("runtime_fixtures") or {}
    recorded = []
    for tool in sorted(fixtures):
        fixture = fixtures[tool]
        if not isinstance(fixture, dict):
            continue
        content = copy.deepcopy(fixture.get("content"))
        payload = {
            "kind": "real-repo-tool-observation",
            "version": VERSION,
            "task_id": task["task_id"],
            "condition": "queryable",
            "tool": tool,
            "status": fixture.get("status"),
            "content": content,
            "source": "offline_runtime_fixture",
            "runtime_observed": True,
            "teacher_generated": False,
            "training_eligible": False,
            "formal_admission": FORMAL_ADMISSION,
            "network_calls": 0,
        }
        public(payload)
        artifact_ref = store.artifact(payload)
        raw_id = "real-repo-tool-observation:" + digest([task["task_id"], tool, artifact_ref])
        _append_once(store, "raw", raw_id,
                     dict(payload, observation_ref=artifact_ref, raw_id=raw_id))
        recorded.append({"tool": tool, "observation_ref": raw_id,
                         "artifact_ref": artifact_ref, "status": fixture.get("status")})
    return recorded


def _source_evidence(store, task: dict, *, authority: str = "offline-real-repo-teacher") -> dict:
    license_row = task.get("license") or {}
    if license_row.get("decision") in {"blocked", "rejected"} or license_row.get("hard_block"):
        raise fim.FIMReject("blocked_source", "blocked source cannot enter teacher tasks",
                            task_id=task["task_id"], decision=license_row.get("decision"))
    contamination_row = task.get("contamination") or {}
    source_ref = "real-repo-source:" + digest([
        task["task_id"], task.get("repo"), task.get("commit"), task.get("path"),
        task.get("condition"), task["public_context_sha256"]])
    license_ref = "real-repo-license:" + digest([source_ref, license_row])
    contamination_ref = "real-repo-contamination:" + digest([source_ref, contamination_row])
    review_ref = "real-repo-review:" + digest([source_ref, "role_task", "ACCEPTED"])
    _append_once(store, "raw", license_ref, {
        "kind": "license-evidence",
        "source_ref": source_ref,
        "license": copy.deepcopy(license_row),
        "formal_training_allowed": False,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
    })
    _append_once(store, "raw", contamination_ref, {
        "kind": "contamination-evidence",
        "source_ref": source_ref,
        "contamination": copy.deepcopy(contamination_row),
        "status": contamination_row.get("status") or "UNKNOWN",
        "formal_clearance": False,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
    })
    _append_once(store, "raw", source_ref, {
        "kind": "real-repo-fim-source",
        "version": VERSION,
        "task_id": task["task_id"],
        "task_kind": task["task_kind"],
        "condition": task["condition"],
        "repo": task.get("repo"),
        "commit": task.get("commit"),
        "path": task.get("path"),
        "symbol": task.get("symbol"),
        "source_group_id": task.get("source_group_id"),
        "group_id": task.get("group_id"),
        "supervision_key": task.get("supervision_key"),
        "split": task.get("split"),
        "public_context_sha256": task["public_context_sha256"],
        "hidden_target_sha256": task.get("hidden_target_sha256"),
        "license_ref": license_ref,
        "contamination_ref": contamination_ref,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
    })
    _append_once(store, "raw", review_ref, {
        "kind": "role-task-review",
        "source_ref": source_ref,
        "decision": "ACCEPTED",
        "scope": "role_task",
        "review_kind": "queue_root_evidence_only",
        "authority": authority,
        "license_ref": license_ref,
        "contamination_ref": contamination_ref,
        "formal_admission": False,
        "formal_admission_changed": False,
        "training_eligible": False,
    })
    return {
        "source_ref": source_ref,
        "review_ref": review_ref,
        "authority": authority,
        "license_ref": license_ref,
        "contamination_ref": contamination_ref,
    }


def _view_source_refs(task: dict) -> list[dict]:
    license_row = task.get("license") or {}
    return [{
        "repo": task.get("repo"),
        "commit": task.get("commit"),
        "path": task.get("path"),
        "symbol": task.get("symbol"),
        "source_group_id": task.get("source_group_id"),
        "supervision_key": task.get("supervision_key"),
        "license": license_row.get("spdx_expression"),
        "license_decision": license_row.get("decision"),
        "training_eligible": False,
        "sha256": task.get("public_context_sha256"),
        "public_context_sha256": task.get("public_context_sha256"),
    }]


def _record_candidate_view(store, *, task: dict, oracle: dict, role: str, run_id: str,
                           work_id: str, invocation_id: str, projection_ref: str,
                           raw_ref: str | None, candidate_rows: list[dict],
                           selected_candidate_id: str | None,
                           verification_records: dict, evaluations: list[dict],
                           soft_errors: list[dict], observation_refs: list[dict],
                           call_row: dict) -> str:
    code_digest = sha256_text(Path(__file__).read_text(encoding="utf-8"))
    versions = {
        "mode": "real-repo-teacher/0.1",
        "profile": "real-repo-fim-teacher-v0.1",
        "template": (call_row.get("template_digest") or "real-repo-role-template-v0.1"),
        "policy": "offline-fixture-first-v0.1",
        "catalog": "real-repo-fim-catalog-v0.1",
        "code": code_digest,
        "code_digest": code_digest,
    }
    check_refs = sorted({row["evidence_ref"] for row in verification_records.values()
                         if isinstance(row, dict) and row.get("evidence_ref")})
    candidate_ids = [row["candidate_id"] for row in candidate_rows]
    candidate_raw_refs = [row.get("raw_ref") for row in candidate_rows if row.get("raw_ref")]
    raw_model_refs = [ref for ref in [call_row.get("raw_ref")] + candidate_raw_refs if ref]
    if raw_ref is None:
        raw_ref = raw_model_refs[0] if raw_model_refs else None
    if raw_ref is None:
        raw_ref = store.artifact({"task_id": task["task_id"], "role": role,
                                  "note": "single_candidate_no_4a_batch"})
    verification_summary = {
        candidate_id: {
            "status": record.get("status"),
            "executed": record.get("executed"),
            "evidence_ref": record.get("evidence_ref"),
            "reason": record.get("reason"),
        }
        for candidate_id, record in verification_records.items()
    }
    evaluation_summary = [
        {
            "candidate_id": row.get("candidate_id"),
            "evaluation_id": row.get("evaluation_id"),
            "quality_aggregate": copy.deepcopy(row.get("quality_aggregate")),
            "alignment_aggregate": copy.deepcopy(row.get("alignment_aggregate")),
            "admission": copy.deepcopy(row.get("admission")),
        }
        for row in evaluations
    ]
    soft_status = ("SCORED" if evaluations else ("ERROR" if soft_errors else "UNSCORED"))
    row = {
        "run": run_id,
        "node": task["task_id"],
        "origin": task["task_id"],
        "parent": None,
        "arm": "REAL-REPO-FIM-TEACHER",
        "invocation": invocation_id,
        "projection_ref": projection_ref,
        "raw_ref": raw_ref,
        "expanded_ref": None,
        "event_ref": None,
        "check_refs": check_refs,
        "source_refs": _view_source_refs(task),
        "versions": versions,
        "purpose": "real_repo_teacher_candidate",
        "training_eligible": False,
        "null_reasons": {
            "expanded_ref": "offline_fixture_no_expansion",
            "event_ref": "offline_fixture_no_event",
            "parent": "root_role_work_item",
        },
        "role": role,
        "task_id": task["task_id"],
        "task_kind": task["task_kind"],
        "condition": task["condition"],
        "candidate_ids": candidate_ids,
        "selected_candidate_id": selected_candidate_id,
        "candidate_batch_ref": call_row.get("candidate_batch_ref"),
        "source_group_id": task.get("source_group_id"),
        "supervision_key": task.get("supervision_key"),
        "split": task.get("split"),
        "independent_supervision": task.get("independent_supervision"),
        "duplicate_supervision": task.get("duplicate_supervision"),
        "teacher_generation": {
            "model_generated": bool(candidate_rows or call_row.get("raw_ref")),
            "raw_model_refs": raw_model_refs,
            "candidate_ids": candidate_ids,
            "candidate_raw_refs": candidate_raw_refs,
            "selected_candidate_id": selected_candidate_id,
            "candidate_batch_ref": call_row.get("candidate_batch_ref"),
            "call_kind": call_row.get("call_kind"),
            "attempt": call_row.get("attempt"),
            "provider": call_row.get("provider"),
            "model": call_row.get("model"),
            "transport": call_row.get("transport"),
        },
        "runtime_assembly": {
            "projection_ref": projection_ref,
            "response_schema_digest": call_row.get("schema_digest"),
            "template_digest": call_row.get("template_digest"),
            "role_definition": layered.role_definition(role),
            "session_policy": {
                "stateless": True, "single_role": True,
                "conversation_history": False,
                "cross_layer_transport": "runtime-structured-message",
            },
            "runtime_assembled": True,
            "model_generated": False,
        },
        "tool_observation": {
            "observations": copy.deepcopy(observation_refs),
            "teacher_generated": False,
            "runtime_observed": bool(observation_refs),
        },
        "independent_verification": {
            "authority": "independent_validator",
            "candidates": verification_summary,
            "evidence_refs": check_refs,
            "executed": any(record.get("executed") for record in verification_records.values()),
        },
        "soft_evaluation": {
            "status": soft_status,
            "gate": False,
            "evaluations": evaluation_summary,
            "errors": copy.deepcopy(soft_errors),
            "does_not_change_admission": True,
        },
        "admission": {"status": "NOT_ADMITTED", "training_eligible": False,
                      "formal_admission": FORMAL_ADMISSION},
        "supervision": {
            "kind": "real-repo-role-supervision-0.1",
            "self_contained_input_output": True,
            "input_ref": projection_ref,
            "output_ref": raw_ref,
            "candidate_refs": candidate_ids,
            "verification_evidence_refs": check_refs,
            "soft_evaluation_refs": [row.get("evaluation_id") for row in evaluations],
            "label_scope": "teacher_generated_candidate_with_independent_verification",
            "training_eligible": False,
        },
    }
    for field in VIEW_REQUIRED_FIELDS:
        if field not in row:
            raise ValueError("view row missing required field: " + field)
    record_id = record_view_record(store, row)
    if not record_id.startswith("lw-view:"):
        raise ValueError("view record was quarantined: " + record_id)
    return record_id


def _select_attempt(queue, run_id: str, task_id: str, role: str, claim_count: int) -> int:
    """Reuse a settled ledger attempt on crash recovery instead of re-calling."""
    for attempt in range(1, claim_count + 1):
        key = queue.ledger.idempotency_key(run_id, task_id, role, attempt, "original")
        row = queue.ledger.get(key)
        if row is not None and row.get("completed"):
            return attempt
    return claim_count


def run_real_repo_teacher(store, task_bundle: dict, *, producer, run_id: str,
                          task_ids=None, task_kinds=None, roles=ROLES,
                          max_claims: int = 3, max_teacher_calls: int | None = None,
                          assessor=None, runner_factory=None,
                          revision: str = "rev1", repo_root: Path = ROOT,
                          limits=None,
                          source_evidence_authority: str = "offline-real-repo-teacher",
                          production: bool = False) -> dict:
    """Run offline teacher invocations for real-repo tasks and persist candidates.

    The producer is injected by the caller (offline fixture/mock in tests).
    This function never builds a live model client or touches the network.
    """
    from .legacy_entries import ensure_not_production
    ensure_not_production("real_repo_teacher", production=production)
    if not run_id or not isinstance(run_id, str):
        raise ValueError("run_id required")
    if task_bundle.get("schema_version") != TASK_BUNDLE_SCHEMA:
        raise ValueError("teacher task bundle required")
    if type(max_claims) is not int or max_claims < 1:
        raise ValueError("max_claims must be a positive integer")
    roles = tuple(roles)
    if any(role not in ROLES for role in roles):
        raise ValueError("invalid role selection")
    limits = layered.resolve_limits(limits) if limits is not None else layered.resolve_limits()
    tasks = list(task_bundle.get("tasks") or [])
    oracles = task_bundle.get("private_oracles") or {}
    if task_ids is not None:
        wanted = set(task_ids)
        tasks = [row for row in tasks if row["task_id"] in wanted]
    if task_kinds is not None:
        wanted_kinds = set(task_kinds)
        tasks = [row for row in tasks if row["task_kind"] in wanted_kinds]
    queue = RoleQueue(store, run_id=run_id, max_claims=max_claims)
    budgeted = BudgetedProducer(producer, max_calls=max_teacher_calls)
    invoker = layered.StatelessRoleInvoker(
        budgeted, store=store, run_id=run_id, ledger=queue.ledger,
        repair_adapter=False, limits=limits)

    work_index = {}
    for task in tasks:
        oracle = oracles.get(task["task_id"])
        if oracle is None:
            raise ValueError("private oracle missing for task: " + task["task_id"])
        evidence = _source_evidence(store, task, authority=source_evidence_authority)
        for role in roles:
            work_id = "real-repo-work:" + digest([run_id, task["task_id"], role, revision])
            invocation_id = "real-repo-invocation:" + digest(
                [run_id, task["task_id"], role, revision])
            work_index[work_id] = {
                "task": task, "oracle": oracle, "role": role,
                "invocation_id": invocation_id, "evidence": evidence,
            }
            if queue.get(work_id) is None:
                queue.enqueue(
                    work_item_id=work_id, task_id=task["task_id"], role=role,
                    node_id=task["task_id"], invocation_id=invocation_id,
                    candidate_id="real-repo-role:" + role, revision=revision,
                    source_evidence=evidence,
                    payload={
                        "route": "real-repo-fim-teacher",
                        "task_kind": task["task_kind"],
                        "condition": task["condition"],
                        "training_eligible": False,
                    })

    summaries = []
    errors = []
    for role in roles:
        while True:
            item = queue.claim(role)
            if item is None:
                break
            work_id = item["work_item_id"]
            index = work_index.get(work_id)
            if index is None:
                error = ValueError("work item is not part of the requested task set")
                try:
                    queue.fail(work_id, error=error)
                except Exception:
                    pass
                errors.append({"work_item_id": work_id, "role": role,
                               "error_type": type(error).__name__, "reason": str(error)})
                continue
            task, oracle, expected_role = index["task"], index["oracle"], index["role"]
            invocation_id = index["invocation_id"]
            try:
                projection = task["role_projections"][role]
                guard_public_projection(projection, task, oracle)
                observations = record_condition_observations(store, task, oracle)
                attempt = _select_attempt(queue, run_id, task["task_id"], role,
                                          item["claim_count"])
                validator = _make_validator(task, role, limits)
                envelope = invoker.invoke(
                    role, projection, trajectory_id=task["task_id"],
                    invocation_id=invocation_id, run_id=run_id,
                    task_id=task["task_id"], attempt=attempt, call_kind="original",
                    validator=validator)
                ledger_key = queue.ledger.idempotency_key(
                    run_id, task["task_id"], role, attempt, "original")
                call_row = queue.ledger.get(ledger_key) or {}
                candidate_rows = sorted(
                    [row for row in store.records("raw")
                     if isinstance(row, dict)
                     and row.get("kind") == "lw-decision-candidate"
                     and row.get("run_id") == run_id
                     and row.get("task_id") == task["task_id"]
                     and row.get("role") == role
                     and row.get("invocation_id") == invocation_id
                     and int(row.get("attempt") or 0) == int(attempt)
                     and row.get("call_kind") == "original"],
                    key=lambda row: (int(row.get("choice_index") or 0),
                                     str(row.get("candidate_id") or "")))
                verification_records = {}
                evaluations = []
                soft_errors = []
                for row in candidate_rows:
                    validation = row.get("validation") or {}
                    if validation.get("status") != "VALID":
                        continue
                    value = _candidate_value_from_row(store, row)
                    if validation.get("honest_unknown") is True or layered.is_gap_output(role, value):
                        core = _verification_core(
                            task=task, role=role, candidate_id=row["candidate_id"],
                            candidate_value=value, status="UNKNOWN", executed=False,
                            reason="honest gap/UNKNOWN output is not a negative sample",
                            checks={"role_output_valid": True, "gap": True},
                            honest_unknown=True)
                        verification_records[row["candidate_id"]] = _persist_verification(store, core)
                        continue
                    runner = (runner_factory(task, role, oracle)
                              if callable(runner_factory) else None)
                    verification = verify_candidate(
                        store, task, oracle, role, row["candidate_id"], value,
                        runner=runner, repo_root=Path(repo_root), limits=limits)
                    verification_records[row["candidate_id"]] = verification
                    if assessor is not None:
                        try:
                            evaluation = feedback4b.evaluate(
                                store, row["candidate_id"], assessor,
                                work_item_id=work_id, node_id=task["task_id"],
                                revision="initial")
                            evaluations.append({
                                "candidate_id": row["candidate_id"],
                                "evaluation_id": "role-evaluation:" + digest([
                                    row["candidate_id"], "initial", work_id]),
                                "quality_aggregate": copy.deepcopy(
                                    evaluation.get("quality_aggregate")),
                                "alignment_aggregate": copy.deepcopy(
                                    evaluation.get("alignment_aggregate")),
                                "admission": copy.deepcopy(evaluation.get("admission")),
                                "record_ref": store.artifact(evaluation),
                            })
                        except Exception as error:
                            soft_errors.append({
                                "candidate_id": row["candidate_id"],
                                "error_type": type(error).__name__,
                                "reason": str(error)[:200],
                            })
                selected_row = next((row for row in candidate_rows
                                     if row.get("selected") is True), None)
                selected_candidate_id = (selected_row or {}).get("candidate_id")
                selected_raw_ref = (selected_row or {}).get("raw_ref")
                projection_ref = (call_row.get("input_ref")
                                  or store.artifact(projection))
                view_ref = _record_candidate_view(
                    store, task=task, oracle=oracle, role=role, run_id=run_id,
                    work_id=work_id, invocation_id=invocation_id,
                    projection_ref=projection_ref, raw_ref=selected_raw_ref,
                    candidate_rows=candidate_rows,
                    selected_candidate_id=selected_candidate_id,
                    verification_records=verification_records,
                    evaluations=evaluations, soft_errors=soft_errors,
                    observation_refs=observations, call_row=call_row)
                statuses = [record.get("status") for record in verification_records.values()]
                if not verification_records:
                    overall_verification = "NO_4A_CANDIDATE_BATCH"
                elif statuses and all(status == "PASS" for status in statuses):
                    overall_verification = "PASS"
                elif any(status == "FAIL" for status in statuses):
                    overall_verification = "FAIL"
                else:
                    overall_verification = "UNKNOWN"
                candidate_record = {
                    "teacher_content": {
                        "raw_model_refs": list(dict.fromkeys(
                            [ref for ref in [call_row.get("raw_ref")] if ref]
                            + [row.get("raw_ref") for row in candidate_rows if row.get("raw_ref")])),
                        "model_generated": True,
                        "candidate_ids": [row["candidate_id"] for row in candidate_rows],
                        "selected_candidate_id": selected_candidate_id,
                        "candidate_batch_ref": call_row.get("candidate_batch_ref"),
                        "call_ref": call_row.get("idempotency_key"),
                        "calls": [{
                            "attempt": call_row.get("attempt"),
                            "call_kind": call_row.get("call_kind"),
                            "provider": call_row.get("provider"),
                            "model": call_row.get("model"),
                            "status": call_row.get("status"),
                            "raw_ref": call_row.get("raw_ref"),
                        }],
                    },
                    "runtime_assembly": {
                        "projection_ref": projection_ref,
                        "role_definition": layered.role_definition(role),
                        "response_schema_digest": call_row.get("schema_digest"),
                        "template_digest": call_row.get("template_digest"),
                        "session_policy": {
                            "stateless": True, "single_role": True,
                            "conversation_history": False,
                            "cross_layer_transport": "runtime-structured-message",
                        },
                        "runtime_assembled": True,
                        "model_generated": False,
                    },
                    "tool_observations": copy.deepcopy(observations),
                    "verification": {
                        "status": overall_verification,
                        "independent": True,
                        "executed": any(record.get("executed")
                                        for record in verification_records.values()),
                        "candidates": {
                            candidate_id: {
                                "status": record.get("status"),
                                "executed": record.get("executed"),
                                "evidence_ref": record.get("evidence_ref"),
                                "verification_ref": record.get("verification_ref"),
                            }
                            for candidate_id, record in verification_records.items()
                        },
                        "training_eligible": False,
                    },
                    "soft_evaluation": {
                        "status": ("SCORED" if evaluations
                                   else ("ERROR" if soft_errors else "UNSCORED")),
                        "gate": False,
                        "evaluations": copy.deepcopy(evaluations),
                        "errors": copy.deepcopy(soft_errors),
                        "training_eligible": False,
                    },
                    "admission": {"status": "NOT_ADMITTED", "training_eligible": False,
                                  "formal_admission": FORMAL_ADMISSION},
                    "candidate_view_refs": [view_ref],
                    "supervision": {
                        "kind": "real-repo-role-supervision-0.1",
                        "self_contained_input_output": True,
                        "view_refs": [view_ref],
                        "label_scope": "teacher_generated_candidate_with_independent_verification",
                        "model_generated": True,
                        "runtime_assembled": True,
                        "negative_control": False,
                        "training_eligible": False,
                    },
                }
                completed = queue.complete(
                    work_id, message_id="complete:" + work_id,
                    candidate_record=candidate_record)
                summaries.append({
                    "work_item_id": work_id,
                    "task_id": task["task_id"],
                    "task_kind": task["task_kind"],
                    "condition": task["condition"],
                    "role": role,
                    "status": completed["status"],
                    "attempt": attempt,
                    "claim_count": completed["claim_count"],
                    "candidate_ids": [row["candidate_id"] for row in candidate_rows],
                    "selected_candidate_id": selected_candidate_id,
                    "verification": {
                        candidate_id: {
                            "status": record.get("status"),
                            "executed": record.get("executed"),
                            "evidence_ref": record.get("evidence_ref"),
                        }
                        for candidate_id, record in verification_records.items()
                    },
                    "evaluations": [row["candidate_id"] for row in evaluations],
                    "view_ref": view_ref,
                    "result_ref": completed["result_ref"],
                })
            except Exception as error:
                try:
                    if (queue.get(work_id) or {}).get("status") == "CLAIMED":
                        queue.fail(work_id, error=error)
                except Exception:
                    pass
                entry = {
                    "work_item_id": work_id,
                    "task_id": task["task_id"],
                    "role": role,
                    "status": "FAILED",
                    "error_type": type(error).__name__,
                    "reason": str(error)[:300],
                }
                errors.append(entry)
                summaries.append(entry)

    completed_calls = queue.ledger.completed_calls(run_id)
    work_statuses = []
    for work_id, index in sorted(work_index.items()):
        row = queue.get(work_id)
        work_statuses.append({
            "work_item_id": work_id,
            "task_id": index["task"]["task_id"],
            "role": index["role"],
            "status": (row or {}).get("status"),
            "claim_count": (row or {}).get("claim_count"),
            "result_ref": (row or {}).get("result_ref"),
        })
    counts = {
        "tasks": len(tasks),
        "work_items": len(work_index),
        "completed": sum(1 for row in work_statuses if row["status"] == "DONE"),
        "failed": sum(1 for row in work_statuses if row["status"] == "FAILED"),
        "candidates": sum(len(row.get("candidate_ids") or []) for row in summaries),
        "verified_pass": sum(1 for row in summaries
                             for value in (row.get("verification") or {}).values()
                             if value.get("status") == "PASS"),
        "verified_fail": sum(1 for row in summaries
                             for value in (row.get("verification") or {}).values()
                             if value.get("status") == "FAIL"),
        "verified_unknown": sum(1 for row in summaries
                                for value in (row.get("verification") or {}).values()
                                if value.get("status") == "UNKNOWN"),
        "evaluations": sum(len(row.get("evaluations") or []) for row in summaries),
    }
    return {
        "schema_version": RUN_SCHEMA,
        "version": VERSION,
        "run_id": run_id,
        "counts": counts,
        "work_items": work_statuses,
        "summaries": summaries,
        "errors": errors,
        "teacher_calls": budgeted.calls,
        "ledger_completed_calls": len(completed_calls),
        "network_calls": 0,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
    }


# ---------------------------------------------------------------------------
# Configuration, expansion list and 4b sample helper


def load_teacher_config(path: Path) -> dict:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("version") != VERSION:
        raise ValueError("invalid real-repo teacher config")
    return payload


def load_source_expansion(path: Path) -> dict:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema_version") != SOURCE_EXPANSION_SCHEMA:
        raise ValueError("invalid source expansion list")
    policy = payload.get("policy") or {}
    if policy.get("clone_allowed") is not False or policy.get("network_calls_allowed") is not False:
        raise ValueError("source expansion list must forbid cloning and network calls")
    if policy.get("fixed_commit_required") is not True or policy.get("user_approval_required") is not True:
        raise ValueError("source expansion list must require fixed commits and user approval")
    for row in payload.get("candidates") or []:
        if row.get("clone_performed") is not False or row.get("network_calls") != 0:
            raise ValueError("expansion candidate must not be cloned or fetched")
        if row.get("fixed_commit_required") is not True:
            raise ValueError("expansion candidate must require a fixed commit")
        if not str(row.get("approval_status") or "").startswith(("PENDING_", "BLOCKED_")):
            raise ValueError("expansion candidate must remain pending or blocked")
    return payload


def check_source_expansion(payload: dict, selection: dict) -> dict:
    """Verify the expansion list did not change existing source verdicts."""
    counts = dict((selection or {}).get("counts") or {})
    if "sources_total" not in counts:
        counts["sources_total"] = len((selection or {}).get("sources") or [])
    expected = payload.get("existing_pool_verdicts_expected") or {}
    mismatches = {key: {"expected": value, "actual": counts.get(key)}
                  for key, value in expected.items() if counts.get(key) != value}
    by_repo = {}
    for row in (selection or {}).get("sources") or []:
        by_repo[row.get("repo_key")] = row
    llama = by_repo.get("meta-llama/llama-models") or {}
    tqdm = by_repo.get("tqdm/tqdm") or {}
    checks = {
        "counts_match": not mismatches,
        "mismatches": mismatches,
        "llama_blocked": (llama.get("selection") == "blocked_license"
                          and (llama.get("license") or {}).get("hard_block") is True),
        "tqdm_compound_not_collapsed": (
            (tqdm.get("license") or {}).get("spdx_expression") == "MPL-2.0 AND MIT"
            and (tqdm.get("license") or {}).get("compound") is True
            and (tqdm.get("license") or {}).get("decision") == "review_required"),
        "all_candidates_not_cloned": all(
            row.get("clone_performed") is False and row.get("network_calls") == 0
            for row in payload.get("candidates") or []),
        "network_calls": 0,
        "clone_performed": False,
        "existing_verdicts_unchanged": not mismatches
        and (llama.get("selection") == "blocked_license")
        and (tqdm.get("license") or {}).get("decision") == "review_required",
    }
    return checks


def form_real_repo_sample(store, kind: str, better_id: str, worse_id: str,
                          better_eval: dict, worse_eval: dict,
                          better_verification: dict, worse_verification: dict,
                          *, feedback=None):
    """Reuse 4b form_sample with independent verification records."""
    return feedback4b.form_sample(
        store, kind, better_id, worse_id, better_eval, worse_eval,
        better_verification, worse_verification, feedback=feedback)


def _configuration_paths(config: dict, base_dir: Path | None = None) -> dict:
    base = Path(base_dir) if base_dir else Path(ROOT)
    fim_path = Path(config.get("fim_config_path") or "configs/real_repo_fim_20261226.json")
    expansion_path = Path(config.get("source_expansion_path")
                          or "configs/real_repo_source_expansion_20261227.json")
    return {
        "fim": fim_path if fim_path.is_absolute() else base / fim_path,
        "expansion": expansion_path if expansion_path.is_absolute() else base / expansion_path,
    }


def main(argv=None) -> int:
    from .legacy_entries import ensure_not_production
    ensure_not_production("real_repo_teacher", argv)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path,
                        default=Path("configs/real_repo_teacher_20261227.json"))
    parser.add_argument("--repo-root", type=Path, default=Path(ROOT))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    config = load_teacher_config(args.config)
    paths = _configuration_paths(config, Path(args.config).resolve().parent.parent)
    fim_config = fim.load_config(paths["fim"])
    bundle = fim.derive_offline_bundle(fim_config, repo_root=args.repo_root)
    tasks = build_tasks_from_bundle(bundle, repo_root=args.repo_root, config=config)
    expansion = load_source_expansion(paths["expansion"])
    expansion_checks = check_source_expansion(expansion, bundle["source_selection"])
    print(canonical({
        "status": "OK" if expansion_checks["existing_verdicts_unchanged"] else "BLOCKED",
        "version": VERSION,
        "task_counts": tasks["counts"],
        "source_expansion": expansion_checks,
        "network_calls": 0,
        "teacher_calls": 0,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
    }))
    return 0 if expansion_checks["existing_verdicts_unchanged"] else 1


if __name__ == "__main__":
    raise SystemExit(main())


def verification_verdict(record: dict) -> dict:
    """Map a persisted independent verification record to a 4b verifier verdict."""
    return {
        "status": record.get("status"),
        "executed": bool(record.get("executed")),
        "authority": "independent_validator",
        "evidence_ref": record.get("evidence_ref"),
        "reason": record.get("reason"),
    }


def make_candidate_verifier(store, task: dict, oracle: dict, role: str = "L3",
                            *, runner=None, repo_root: Path = ROOT,
                            limits=None):
    """Return a 4b-compatible verifier backed by real-repo independent checks."""
    def verifier(value):
        candidate_id = "real-repo-revision-check:" + digest(value)
        record = verify_candidate(
            store, task, oracle, role, candidate_id, value,
            runner=runner, repo_root=repo_root, limits=limits)
        return verification_verdict(record)
    return verifier

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("real_repo_teacher")
