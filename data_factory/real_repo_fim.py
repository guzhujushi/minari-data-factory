"""Deterministic real-repository FIM data-shape deriver (offline first half).

This module reuses the existing CP-minimal Git/source checks, the existing
``project_candidate`` source registry schema, the ``lw-view-record`` shape and
the exporter's trusted-source-index gate.  It creates no new Store, channel,
database or training lane.  Every derived record keeps
``training_eligible=False`` and never contacts a model or the network.
"""
from __future__ import annotations

import argparse
import ast
import builtins
import json
import keyword
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from . import cp_minimal as cp
from .common.schema import ROOT, canonical, digest, validate
from .contamination import ExclusionTable
from .discover_projects import exclusion as legacy_exclusion

VERSION = "df-real-repo-fim-0.1"
SOURCE_SELECTION_SCHEMA = "df-real-repo-fim-source-selection-0.1"
FIM_SAMPLE_SCHEMA = "df-real-repo-fim-sample-0.1"
HISTORY_PAIR_SCHEMA = "df-real-repo-fim-history-pair-0.1"
CONDITION_SCHEMA = "df-real-repo-fim-condition-0.1"
GROUP_SCHEMA = "df-real-repo-fim-groups-0.1"
BUNDLE_SCHEMA = "df-real-repo-fim-bundle-0.1"
REUSE_SCHEMA = "df-real-repo-fim-reuse-0.1"

CONDITIONS = (
    "sufficient_information",
    "queryable",
    "cache_invalidated",
    "tool_unavailable",
)
ALLOWED_SPLITS = ("train", "validation", "test")
FORMAL_ADMISSION = "unchanged"

_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
_OPERATOR_WORD_RE = re.compile(r"\b(?:AND|OR)\b")
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class FIMReject(ValueError):
    """A stable deterministic rejection code with structured details."""

    def __init__(self, code: str, message: str = "", **details):
        self.code = code
        self.details = dict(details)
        super().__init__(message or code)


def sha256_text(text: str) -> str:
    return cp.sha256_text(text)


def sha256_bytes(data: bytes) -> str:
    return cp.sha256_bytes(data)


def _resolve_path(repo_root: Path, value) -> Path:
    path = Path(value)
    return path if path.is_absolute() else Path(repo_root) / path


def _read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _safe_relative(path: str) -> str:
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path:
        raise FIMReject("invalid_relative_path", "path must be repository-relative", path=path)
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise FIMReject("invalid_relative_path", "path contains an unsafe component", path=path)
    return path


def _require_commit(value, field: str = "commit") -> str:
    if not isinstance(value, str) or not _COMMIT_RE.fullmatch(value):
        raise FIMReject("invalid_commit", f"{field} must be a lowercase 40-hex SHA",
                        field=field, value=value)
    return value


def _git_bytes(repo_root: Path, *args: str, check: bool = True) -> bytes:
    process = subprocess.run(
        ["git", "-c", "safe.directory=*", *args],
        cwd=str(repo_root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if check and process.returncode != 0:
        raise FIMReject("git_failure", "git command failed", args=list(args),
                        stderr=process.stderr.decode("utf-8", "replace")[:500])
    return process.stdout


def _git_text(repo_root: Path, *args: str, check: bool = True) -> str:
    return _git_bytes(repo_root, *args, check=check).decode("utf-8", "replace")


def _direct_parent(repo_root: Path, child_commit: str) -> str:
    _require_commit(child_commit, "child_commit")
    process = subprocess.run(
        ["git", "-c", "safe.directory=*", "rev-parse", child_commit + "^1"],
        cwd=str(repo_root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if process.returncode != 0:
        raise FIMReject("missing_parent_commit", "child commit has no first parent",
                        child_commit=child_commit)
    parent = process.stdout.decode("utf-8", "replace").strip()
    _require_commit(parent, "parent_commit")
    return parent


def _normalized_repo(value: str) -> str:
    text = str(value or "").strip().lower().rstrip("/")
    for prefix in ("https://github.com/", "http://github.com/", "github.com/"):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    return text.removesuffix(".git")


def _source_config_repo(source_cfg: dict) -> str:
    value = source_cfg.get("repo")
    if isinstance(value, dict):
        value = value.get("url") or value.get("repo")
    if not isinstance(value, str) or not value.strip():
        raise FIMReject("missing_repo", "source entry needs a nonempty repo identity")
    return value.strip()


def _registry_repo(record: dict) -> str:
    repo = record.get("repo")
    if isinstance(repo, dict):
        value = repo.get("url")
        if isinstance(value, str) and value.strip():
            return value.strip()
    if isinstance(repo, str) and repo.strip():
        return repo.strip()
    raise FIMReject("missing_repo", "registry record lacks repo.url", record_id=record.get("record_id"))


def _registry_commit(record: dict) -> str | None:
    repo = record.get("repo")
    if isinstance(repo, dict):
        commit = repo.get("commit")
        return commit if isinstance(commit, str) else None
    return record.get("commit") if isinstance(record.get("commit"), str) else None


def parse_license_expression(expression) -> dict:
    """Preserve an SPDX-like expression without collapsing AND/OR or parentheses."""
    raw = str(expression or "UNKNOWN").strip()
    if not raw:
        raw = "UNKNOWN"
    operators = [match.group(0) for match in re.finditer(r"\b(?:AND|OR)\b", raw)]
    pieces = [piece.strip().strip("()") for piece in re.split(r"\s+(?:AND|OR)\s+|[()]", raw)]
    components = [piece for piece in pieces if piece]
    if len(components) > 1 and not components[0]:
        components = components[1:]
    # A token such as SPDX "LicenseRef-..." is a single component.
    compound = bool(operators) or len(components) > 1
    return {
        "expression": raw,
        "components": components or [raw],
        "operators": operators,
        "compound": compound,
        "parentheses_preserved": raw,
    }


def _evidence_text(evidence: dict) -> str:
    values = [evidence.get("identification"), evidence.get("license_gate"),
              evidence.get("current_scope_decision"), evidence.get("review_conclusion"),
              evidence.get("scope")]
    for quote in evidence.get("quotes") or []:
        if isinstance(quote, dict):
            values.append(quote.get("quote"))
        elif isinstance(quote, str):
            values.append(quote)
    return " ".join(str(item) for item in values if item)


def _evidence_expression(evidence: dict, fallback: str) -> str:
    for quote in evidence.get("quotes") or []:
        if isinstance(quote, dict):
            quote_text = quote.get("quote")
        else:
            quote_text = quote
        if isinstance(quote_text, str) and _OPERATOR_WORD_RE.search(quote_text):
            return quote_text.strip()
    identification = str(evidence.get("identification") or "")
    mapping = {
        "APACHE_2_0_FOR_OWN_FILE_EVIDENCED": "Apache-2.0",
        "THREE_CONDITION_BSD_STYLE_TEXT_EVIDENCED": "BSD-3-Clause-style",
        "MODEL_VERSION_SPECIFIC_CUSTOM_LICENSE_IDENTIFIED": "LicenseRef-model-specific-custom",
    }
    if identification in mapping:
        return mapping[identification]
    return fallback or "UNKNOWN"


def _formal_evidence_refs(evidence: dict, evidence_path: str | None) -> list[dict]:
    refs = []
    for item in evidence.get("evidence") or []:
        if not isinstance(item, dict):
            continue
        refs.append({
            "repository": item.get("repository"),
            "commit": item.get("commit"),
            "path": item.get("path"),
            "git_blob": item.get("git_blob"),
            "sha256": item.get("sha256"),
            "scope": item.get("scope"),
            "source_url": item.get("source_url"),
            "evidence_file": evidence_path,
        })
    return refs


def classify_license(expression, *, allowed_spdx=(), hard_block_terms=(),
                     blocked_decisions=(), evidence: dict | None = None,
                     local_authored: bool = False, ownership_verified: bool = False,
                     evidence_path: str | None = None) -> dict:
    """Classify one repository's license from recorded review evidence.

    A restrictive model-version restriction is a hard block.  A compound
    expression is always preserved and sent to review rather than collapsed
    into one permissive component.  Even an allowed result is only an offline
    source-selection result: formal training admission stays unchanged.
    """
    evidence = dict(evidence or {})
    declared = str(expression or "UNKNOWN")
    resolved = _evidence_expression(evidence, declared)
    parsed = parse_license_expression(resolved)
    allowed = {str(item).strip() for item in allowed_spdx if str(item).strip()}
    blocked_decisions_lower = {str(item).strip().lower() for item in blocked_decisions
                               if str(item).strip()}
    gate = str(evidence.get("license_gate") or "")
    decision_text = str(evidence.get("current_scope_decision") or "").lower()
    text = _evidence_text(evidence) + " " + declared
    hard_blocks = []
    if decision_text and decision_text in blocked_decisions_lower:
        hard_blocks.append("blocked_review_decision:" + decision_text)
    if gate.upper().startswith("BLOCKED") or "BLOCKED" in gate.upper():
        hard_blocks.append("blocked_license_gate")
    lowered_text = text.lower()
    for term in hard_block_terms:
        if isinstance(term, str) and term.strip() and term.lower() in lowered_text:
            hard_blocks.append("restriction_term:" + term.strip())
    if hard_blocks:
        return {
            "decision": "blocked",
            "hard_block": True,
            "formal_training_allowed": False,
            "reason": "license_hard_block",
            "hard_block_reasons": sorted(dict.fromkeys(hard_blocks)),
            "spdx_expression": parsed["expression"],
            "components": parsed["components"],
            "operators": parsed["operators"],
            "compound": parsed["compound"],
            "declaration": parsed,
            "evidence_refs": _formal_evidence_refs(evidence, evidence_path),
            "scope": evidence.get("scope"),
            "obligations": list(evidence.get("obligations") or []),
        }
    if local_authored and ownership_verified:
        return {
            "decision": "local_authored_offline_only",
            "hard_block": False,
            "formal_training_allowed": False,
            "reason": "local_authored_no_root_license_file",
            "spdx_expression": declared or "LicenseRef-local-authored-internal",
            "components": [declared or "LicenseRef-local-authored-internal"],
            "operators": [],
            "compound": False,
            "declaration": parsed,
            "evidence_refs": _formal_evidence_refs(evidence, evidence_path),
            "scope": "owned local source for offline sample derivation only",
            "obligations": [],
        }
    if parsed["compound"]:
        return {
            "decision": "review_required",
            "hard_block": False,
            "formal_training_allowed": False,
            "reason": "compound_license_requires_scope_review",
            "spdx_expression": parsed["expression"],
            "components": parsed["components"],
            "operators": parsed["operators"],
            "compound": True,
            "declaration": parsed,
            "evidence_refs": _formal_evidence_refs(evidence, evidence_path),
            "scope": evidence.get("scope"),
            "obligations": list(evidence.get("obligations") or []),
        }
    missing = parsed["expression"].strip().lower() in {"unknown", "", "none", "noassertion"}
    scoped_hold = bool(evidence) and (
        "HOLD" in gate.upper()
        or str(evidence.get("identification") or "").endswith("_OWN_FILE_EVIDENCED")
        or "style" in parsed["expression"].lower()
    )
    component = parsed["components"][0] if parsed["components"] else parsed["expression"]
    if missing:
        decision, reason = "review_required", "license_unknown"
    elif scoped_hold:
        decision, reason = "review_required", "scope_or_dependency_review_required"
    elif component in allowed:
        decision, reason = "allowed", "single_component_in_allowlist"
    else:
        decision, reason = "review_required", "license_not_in_allowlist"
    return {
        "decision": decision,
        "hard_block": False,
        "formal_training_allowed": False,
        "reason": reason,
        "spdx_expression": parsed["expression"],
        "components": parsed["components"],
        "operators": parsed["operators"],
        "compound": False,
        "declaration": parsed,
        "evidence_refs": _formal_evidence_refs(evidence, evidence_path),
        "scope": evidence.get("scope"),
        "obligations": list(evidence.get("obligations") or []),
    }


def _load_license_facts(path: Path | None) -> dict:
    if path is None or not path.exists():
        return {}
    payload = _read_json(path)
    facts = payload.get("facts") if isinstance(payload, dict) else []
    indexed = {}
    for fact in facts or []:
        if not isinstance(fact, dict):
            continue
        for item in fact.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            repo = item.get("repository")
            if isinstance(repo, str) and repo.strip():
                indexed.setdefault(_normalized_repo(repo), fact)
    return indexed


def _load_registry(path: Path | None) -> list[dict]:
    if path is None or not path.exists():
        return []
    records = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        value = json.loads(line)
        if isinstance(value, dict):
            records.append(value)
    return records


def _license_display(record: dict | None) -> str:
    if not record:
        return "UNKNOWN"
    repo = record.get("repo")
    if isinstance(repo, dict) and isinstance(repo.get("license"), str):
        return repo["license"]
    if isinstance(record.get("license"), str):
        return record["license"]
    return "UNKNOWN"


def _local_source_index(local_sources: list[dict], repo_root: Path) -> dict:
    result = {}
    for item in local_sources or []:
        repo = _source_config_repo(item)
        key = _normalized_repo(repo)
        local_root = item.get("repo_root", ".")
        path = _resolve_path(repo_root, local_root)
        if not path.exists():
            continue
        result[key] = dict(item, resolved_repo_root=str(path))
    return result


def _build_project_candidate(source_cfg: dict, license_review: dict, contamination: dict,
                             selection: str, evidence_refs: list[str]) -> dict:
    repo = _source_config_repo(source_cfg)
    commit = _require_commit(source_cfg.get("commit"), "commit")
    license_expression = license_review["spdx_expression"]
    refs = list(dict.fromkeys([*(source_cfg.get("license_evidence_refs") or []), *evidence_refs]))
    record = {
        "record_id": "project:" + digest([repo, commit]),
        "repo": {
            "url": repo,
            "commit": commit,
            "license": license_expression,
            "stars": source_cfg.get("stars") if isinstance(source_cfg.get("stars"), int) else None,
            "age": source_cfg.get("age") if isinstance(source_cfg.get("age"), int) else None,
            "archived": source_cfg.get("archived") if isinstance(source_cfg.get("archived"), bool) else False,
            "fork": source_cfg.get("fork") if isinstance(source_cfg.get("fork"), str) else None,
        },
        "purpose": source_cfg.get("purpose") or "offline real-repository FIM source",
        "description": source_cfg.get("description") or "Local source registered through the existing project_candidate schema.",
        "usage": source_cfg.get("usage") or "Offline FIM data-shape validation only; no model calls and no training export.",
        "quality": {
            "criteria": [
                "fixed 40-hex commit",
                "per-repository license review",
                "exclusion table checked",
                "offline only; formal training admission unchanged",
            ],
            "evidence": [
                "license: decision=" + str(license_review["decision"]),
                "license: expression=" + license_expression,
                "contamination: exclusion_matches=" + str(contamination.get("matches") or []),
                "selection: " + selection,
            ],
            "risks": [
                "license: " + str(license_review.get("reason") or license_review["decision"]),
                "training: offline sample only; training_eligible=false",
                "scope: source registration is pending review and is not formal admission",
            ],
        },
        "task_candidates": [],
        "primitive_candidates": [],
        "evidence_refs": refs,
        "review_status": "pending",
    }
    return validate("project_candidate", record)


def register_source_candidates(store, selected_sources) -> list[dict]:
    """Register new pending candidates through the existing Store projects channel."""
    outcomes = []
    for source in selected_sources:
        registration = source.get("registration") or {}
        record = registration.get("project_candidate")
        if record is None:
            outcomes.append({"source_id": source.get("source_id"),
                             "status": "existing_or_not_registered"})
            continue
        if source.get("selection") == "excluded_contamination":
            outcomes.append({"source_id": source.get("source_id"),
                             "status": "excluded"})
            continue
        result = store.save_project_candidate({"record": record})
        outcomes.append({"source_id": source.get("source_id"), **result})
    return outcomes


def select_repository_sources(config: dict, *, repo_root: Path = ROOT,
                              exclusion_table=None) -> dict:
    """Select fixed-commit real repositories using existing source conventions."""
    repo_root = Path(repo_root).resolve()
    registry_path = config.get("source_registry_path")
    evidence_path = config.get("license_evidence_path")
    registry_file = _resolve_path(repo_root, registry_path) if registry_path else None
    evidence_file = _resolve_path(repo_root, evidence_path) if evidence_path else None
    registry = _load_registry(registry_file)
    facts = _load_license_facts(evidence_file)
    if exclusion_table is None:
        exclusion_path = config.get("exclusion_path")
        table_path = _resolve_path(repo_root, exclusion_path) if exclusion_path else None
        if table_path is not None and table_path.exists():
            exclusion_table = ExclusionTable.load(table_path)
        else:
            exclusion_table = ExclusionTable.load()
    local_sources = _local_source_index(config.get("local_sources") or [], repo_root)
    allowed_spdx = config.get("allowed_spdx") or config.get("allowed_licenses") or []
    hard_block_terms = config.get("hard_block_terms") or []
    blocked_decisions = config.get("blocked_license_decisions") or ["rejected", "blocked"]

    by_repo_commit = {}
    ordered = []
    for record in registry:
        repo = _registry_repo(record)
        commit = _registry_commit(record)
        key = (_normalized_repo(repo), commit)
        if key not in by_repo_commit:
            by_repo_commit[key] = {
                "origin": "existing_registry",
                "record": record,
                "repo": repo,
                "commit": commit,
            }
            ordered.append(key)
    for item in config.get("local_sources") or []:
        repo = _source_config_repo(item)
        commit = _require_commit(item.get("commit"), "commit")
        key = (_normalized_repo(repo), commit)
        if key not in by_repo_commit:
            by_repo_commit[key] = {
                "origin": "local_config",
                "record": None,
                "repo": repo,
                "commit": commit,
                "source_cfg": item,
            }
            ordered.append(key)
        else:
            by_repo_commit[key]["source_cfg"] = item
            by_repo_commit[key]["origin"] = "existing_registry+local_config"

    sources = []
    for repo_key, commit in ordered:
        entry = by_repo_commit[(repo_key, commit)]
        repo = entry["repo"]
        record = entry.get("record") or {}
        source_cfg = entry.get("source_cfg") or {}
        local_cfg = local_sources.get(repo_key)
        local_root = None
        local_available = False
        commit_verified_locally = False
        if local_cfg:
            local_root = Path(local_cfg["resolved_repo_root"])
            if cp.git_commit_exists(local_root, commit):
                local_available = True
                commit_verified_locally = True
        fact = facts.get(repo_key)
        license_review = classify_license(
            source_cfg.get("license_expression") or _license_display(record),
            allowed_spdx=allowed_spdx,
            hard_block_terms=hard_block_terms,
            blocked_decisions=blocked_decisions,
            evidence=fact,
            local_authored=bool(source_cfg.get("local_authored")) if source_cfg else False,
            ownership_verified=bool(source_cfg.get("ownership_verified")) if source_cfg else False,
            evidence_path=str(evidence_path) if evidence_path else None,
        )
        matches = exclusion_table.matches([repo, commit])
        excluded = bool(matches) or bool(legacy_exclusion(repo))
        if excluded:
            selection, selected = "excluded_contamination", False
        elif license_review["decision"] == "blocked":
            selection, selected = "blocked_license", False
        elif license_review["decision"] == "local_authored_offline_only":
            selection, selected = (
                "selected_local_authored" if local_available else "skipped_no_local_snapshot",
                local_available,
            )
        elif license_review["decision"] != "allowed":
            selection, selected = "skipped_license_review_required", False
        elif not local_available:
            selection, selected = "skipped_no_local_snapshot", False
        else:
            selection, selected = "selected_local", True

        contamination = {
            "status": "excluded" if excluded else "not_matched",
            "exclusion_table_sha256": exclusion_table.sha256,
            "matches": matches,
            "legacy_name_match": bool(legacy_exclusion(repo)),
        }
        evidence_refs = []
        if record.get("quality") and isinstance(record["quality"].get("evidence"), list):
            evidence_refs.extend(str(item) for item in record["quality"]["evidence"] if item)
        if isinstance(fact, dict):
            evidence_refs.append("license_scope_review:" + str(fact.get("identification") or "recorded"))
        registration = {"mode": "existing_registry" if record else "project_candidate"}
        if source_cfg and (not record or entry["origin"] == "local_config"):
            candidate = _build_project_candidate(
                source_cfg, license_review, contamination, selection,
                list(source_cfg.get("license_evidence_refs") or []),
            )
            registration = {"mode": "project_candidate", "project_candidate": candidate}
        elif record:
            registration = {"mode": "existing_registry", "existing_record_id": record.get("record_id")}
        source_id = "source:" + digest([repo, commit])
        sources.append({
            "schema_version": SOURCE_SELECTION_SCHEMA,
            "source_id": source_id,
            "repo": repo,
            "repo_key": repo_key,
            "commit": commit,
            "origin": entry.get("origin"),
            "local_available": local_available,
            "commit_verified_locally": commit_verified_locally,
            "local_repo_root": str(local_cfg.get("repo_root", ".")) if local_cfg else None,
            "selected": selected,
            "selection": selection,
            "license": license_review,
            "contamination": contamination,
            "registration": registration,
            "evidence_refs": list(dict.fromkeys(evidence_refs)),
            "training_eligible": False,
            "formal_admission": FORMAL_ADMISSION,
        })

    counts = defaultdict(int)
    for source in sources:
        counts[source["selection"]] += 1
    return {
        "schema_version": SOURCE_SELECTION_SCHEMA,
        "version": VERSION,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
        "network_calls": 0,
        "teacher_calls": 0,
        "store_written": False,
        "exclusion_table": {"path": exclusion_table.path, "sha256": exclusion_table.sha256,
                            "names": list(exclusion_table.names),
                            "commits": list(exclusion_table.commits)},
        "sources": sources,
        "counts": dict(sorted(counts.items())),
        "selected_source_ids": [row["source_id"] for row in sources if row["selected"]],
    }


def _line_offsets(source: str) -> list[int]:
    offsets = [0]
    for line in source.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    return offsets


def _span_lines(source: str, start_line: int, end_line: int) -> str:
    lines = source.splitlines(keepends=True)
    if not isinstance(start_line, int) or not isinstance(end_line, int):
        raise FIMReject("invalid_span", "span lines must be integers")
    if start_line < 1 or end_line < start_line or end_line > len(lines):
        raise FIMReject("invalid_span", "line span is outside the source",
                        start_line=start_line, end_line=end_line, line_count=len(lines))
    return "".join(lines[start_line - 1:end_line])


def _newline_suffix(text: str) -> str:
    if text.endswith("\r\n"):
        return "\r\n"
    if text.endswith("\n"):
        return "\n"
    if text.endswith("\r"):
        return "\r"
    return ""


def _first_indent(text: str) -> str:
    first = text.splitlines()[0] if text.splitlines() else ""
    match = re.match(r"[ \t]*", first)
    return match.group(0) if match else ""


def _span_from_change(original: str, masked: str) -> dict:
    """Derive one whole-line replaced region by exact common prefix/suffix.

    The common boundary is snapped to line boundaries so an unchanged leading
    indent is never swallowed into the prefix; the recorded target therefore
    contains the complete original region, including indentation and the final
    newline when present.
    """
    limit = min(len(original), len(masked))
    prefix_len = 0
    while prefix_len < limit and original[prefix_len] == masked[prefix_len]:
        prefix_len += 1
    last_newline = original.rfind("\n", 0, prefix_len)
    prefix_len = last_newline + 1 if last_newline >= 0 else 0
    suffix_len = 0
    max_suffix = limit - prefix_len
    while (suffix_len < max_suffix
           and original[len(original) - 1 - suffix_len] == masked[len(masked) - 1 - suffix_len]):
        suffix_len += 1
    if suffix_len:
        suffix_start = len(original) - suffix_len
        if suffix_start > 0 and original[suffix_start - 1] != "\n":
            next_newline = original.find("\n", suffix_start)
            suffix_start = len(original) if next_newline < 0 else next_newline + 1
            suffix_len = len(original) - suffix_start
    prefix = original[:prefix_len]
    target = original[prefix_len:len(original) - suffix_len if suffix_len else len(original)]
    marker = masked[prefix_len:len(masked) - suffix_len if suffix_len else len(masked)]
    suffix = original[len(original) - suffix_len:] if suffix_len else ""
    if prefix + target + suffix != original or prefix + marker + suffix != masked:
        raise FIMReject("mask_region_inconsistent", "common prefix/suffix did not reconstruct source")
    start_offset = len(prefix)
    end_offset = len(prefix) + len(target)
    if target and start_offset and original[start_offset - 1] not in "\r\n":
        raise FIMReject("mask_non_line_boundary", "target does not start on a line boundary")
    if target and end_offset < len(original) and original[end_offset - 1] not in "\r\n":
        raise FIMReject("mask_non_line_boundary", "target does not end on a line boundary")
    return {
        "prefix": prefix,
        "target": target,
        "marker": marker,
        "suffix": suffix,
        "masked": masked,
        "start_offset": len(prefix),
        "end_offset": len(prefix) + len(target),
        "original": original,
    }


def mask_region(source: str, start_line: int, end_line: int, marker: str, *,
                replacement_prefix: str | None = None, trailing_newline: bool | None = None) -> dict:
    """Replace one whole-line region with an explicit reversible marker."""
    if not isinstance(marker, str) or not marker.strip():
        raise FIMReject("empty_marker", "mask marker must be nonempty")
    target = _span_lines(source, start_line, end_line)
    lines = source.splitlines(keepends=True)
    offsets = _line_offsets(source)
    start_offset = offsets[start_line - 1]
    end_offset = offsets[end_line]
    prefix = source[:start_offset]
    suffix = source[end_offset:]
    indent = _first_indent(target)
    body = "# " + marker.strip()
    if replacement_prefix is not None:
        body = replacement_prefix.rstrip("\r\n")
    ending = _newline_suffix(target) if trailing_newline is None else ("\n" if trailing_newline else "")
    marker_text = indent + body + ending
    masked = prefix + marker_text + suffix
    if prefix + target + suffix != source:
        raise FIMReject("mask_region_inconsistent", "prefix/target/suffix do not reconstruct source")
    return {
        "prefix": prefix,
        "target": target,
        "marker": marker_text,
        "suffix": suffix,
        "masked": masked,
        "start_offset": start_offset,
        "end_offset": end_offset,
        "start_line": start_line,
        "end_line": end_line,
        "original": source,
    }


def restore_masked_region(masked: str, region: dict) -> str:
    prefix, marker, suffix, target = region["prefix"], region["marker"], region["suffix"], region["target"]
    if prefix + marker + suffix != masked:
        raise FIMReject("mask_anchor_mismatch", "masked text does not match recorded prefix/marker/suffix")
    restored = prefix + target + suffix
    if restore_masked_region_expected(region) != restored:
        raise FIMReject("restore_mismatch", "restored text differs from the recorded source")
    return restored


def restore_masked_region_expected(region: dict) -> str:
    return region["prefix"] + region["target"] + region["suffix"]


def _docstring_node(node):
    if getattr(node, "body", None):
        first = node.body[0]
        if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            return first
    return None


def _mask_function_body(source: str, symbol: str, marker: str) -> tuple[str, dict, ast.AST, str]:
    tree, node = cp.find_definition(source, symbol)
    doc = _docstring_node(node)
    if doc is not None:
        masked, info = cp.mask_function(source, symbol, marker)
        region = _span_from_change(source, masked)
        method = "cp_minimal.mask_function"
    else:
        if not getattr(node, "body", None):
            raise FIMReject("empty_function_body", "target function has no body", symbol=symbol)
        start_line = node.body[0].lineno
        end_line = node.end_lineno
        indent = " " * node.body[0].col_offset
        replacement = f"raise NotImplementedError({marker!r})"
        region = mask_region(source, start_line, end_line, marker,
                             replacement_prefix=replacement,
                             trailing_newline=bool(_newline_suffix(
                                 _span_lines(source, start_line, end_line))))
        masked = region["masked"]
        info = {"method": "replace_body_with_raise", "marker": marker}
        method = "generic_function_body_mask"
    try:
        _, masked_node = cp.find_definition(masked, symbol)
    except cp.CPReject as error:
        raise FIMReject("masked_function_invalid", "masked function does not parse", code=error.code) from error
    if cp.function_signature(node) != cp.function_signature(masked_node):
        raise FIMReject("mask_signature_changed", "masking changed signature/decorators", symbol=symbol)
    if _docstring_node(node) is not None:
        if not _docstring_node(masked_node) or _docstring_node(masked_node).value.value != _docstring_node(node).value.value:
            raise FIMReject("mask_docstring_changed", "masking changed the docstring", symbol=symbol)
    def named_defs(parsed):
        return {
            name: ast.dump(item, include_attributes=False)
            for name, item in cp._walk_functions(parsed) if name != symbol
        }
    if named_defs(tree) != named_defs(cp.find_definition(masked, symbol)[0]):
        raise FIMReject("mask_other_symbols_changed", "masking changed another symbol", symbol=symbol)
    region["mask_info"] = dict(info, method=method)
    return masked, region, node, method


def _region_offsets_in_masked(region: dict) -> tuple[int, int, int, int]:
    prefix = region["prefix"]
    marker = region["marker"]
    masked_start = len(prefix)
    masked_end = masked_start + len(marker)
    start_line = prefix.count("\n") + 1
    marker_lines = marker.count("\n")
    end_line = start_line + max(0, marker_lines - (1 if marker.endswith("\n") else 0))
    return masked_start, masked_end, start_line, end_line


def _import_nodes(tree):
    for item in ast.walk(tree):
        if isinstance(item, (ast.Import, ast.ImportFrom)):
            yield item


def _top_symbols(tree):
    symbols = {}
    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            symbols[node.name] = ("function" if not isinstance(node, ast.ClassDef) else "class", node)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    symbols[target.id] = ("assignment", node)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            symbols[node.target.id] = ("assignment", node)
    return symbols


def _node_overlaps(node, start_line: int, end_line: int) -> bool:
    return (getattr(node, "lineno", 0) <= end_line
            and getattr(node, "end_lineno", getattr(node, "lineno", 0)) >= start_line)


def _referenced_names(tree, start_line: int, end_line: int):
    names = set()
    for node in ast.walk(tree):
        if not _node_overlaps(node, start_line, end_line):
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            names.add(node.id)
    return names


def dependency_context(repo_root: Path, commit: str, path: str, source: str, tree,
                       start_line: int, end_line: int) -> dict:
    """Keep complete imports plus referenced same-file definitions and local modules."""
    imports = []
    for node in _import_nodes(tree):
        segment = ast.get_source_segment(source, node)
        if segment:
            imports.append({
                "lineno": node.lineno,
                "end_line": node.end_lineno,
                "text": segment,
                "module": getattr(node, "module", None) if isinstance(node, ast.ImportFrom) else None,
                "level": getattr(node, "level", 0) if isinstance(node, ast.ImportFrom) else 0,
            })
    symbols = _top_symbols(tree)
    names = _referenced_names(tree, start_line, end_line)
    same_file = []
    for name in sorted(names):
        if name not in symbols:
            continue
        kind, node = symbols[name]
        if _node_overlaps(node, start_line, end_line):
            continue
        segment = ast.get_source_segment(source, node)
        if not segment:
            continue
        same_file.append({
            "name": name,
            "kind": kind,
            "start_line": node.lineno,
            "end_line": node.end_lineno,
            "sha256": sha256_text(segment),
            "source": segment,
        })
    defined = set(symbols)
    external = sorted(name for name in names if name not in defined and name not in set(dir(builtins)) and not keyword.iskeyword(name))
    local_modules = []
    seen_paths = set()
    base_dir = Path(path).parent
    for node in _import_nodes(tree):
        if not isinstance(node, ast.ImportFrom) or not node.level:
            continue
        module_parts = (node.module or "").split(".") if node.module else []
        parts = list(base_dir.parts)
        if node.level > 1:
            parts = parts[:max(0, len(parts) - (node.level - 1))]
        candidate_stem = "/".join([*parts, *module_parts]) if parts or module_parts else ""
        if not candidate_stem:
            continue
        candidates = [candidate_stem + ".py", candidate_stem + "/__init__.py"]
        for candidate in candidates:
            try:
                _safe_relative(candidate)
                if candidate in seen_paths:
                    break
                if cp.git_commit_exists(repo_root, commit):
                    _ = cp.git_blob(repo_root, commit, candidate)
                module_source = cp.git_show(repo_root, commit, candidate)
            except (cp.CPReject, FIMReject):
                continue
            seen_paths.add(candidate)
            local_modules.append({
                "path": candidate,
                "git_blob": cp.git_blob(repo_root, commit, candidate),
                "file_sha256": sha256_text(module_source),
                "source": module_source,
                "imported_names": sorted(
                    alias.name for alias in node.names if isinstance(alias.name, str)
                ),
            })
            break
    payload = {
        "imports": imports,
        "same_file_dependencies": same_file,
        "external_imported_or_builtin_names": external,
        "local_module_files": local_modules,
    }
    payload["digest"] = digest(payload)
    return payload


def _enclosing_symbol(tree, start_line: int, end_line: int):
    candidates = []
    def visit(node, prefix=()):
        for child in getattr(node, "body", []):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = ".".join((*prefix, child.name))
                if child.lineno <= start_line and child.end_lineno >= end_line:
                    candidates.append((child.end_lineno - child.lineno, name))
                visit(child, (*prefix, child.name))
            elif isinstance(child, ast.ClassDef):
                visit(child, (*prefix, child.name))
    visit(tree)
    if not candidates:
        return None
    candidates.sort(key=lambda row: (row[0], row[1]))
    return candidates[0][1]


def _lineage_group_id(repo_root: Path, repo: str, commit: str, path: str, symbol: str | None) -> dict:
    if symbol:
        raw = cp.evolution_chain(repo_root, commit, path, symbol)
        raw["repo"] = repo
        lineage = cp.lineage_group(raw)
        group_preimage = {
            "repo": repo,
            "path": path,
            "symbol": symbol,
        }
        return {
            "group_id": digest(group_preimage),
            "grouping_key": ["repo", "path", "symbol"],
            "source_lineage_group": lineage["group"],
            "source_lineage": lineage,
            "repo": repo,
            "path": path,
            "symbol": symbol,
            "pinned_commit": commit,
            "training_eligible": False,
        }
    group_preimage = {"repo": repo, "path": path, "commit": commit, "symbol": None}
    return {
        "group_id": digest(group_preimage),
        "grouping_key": ["repo", "path", "commit", "symbol"],
        "source_lineage_group": None,
        "source_lineage": None,
        "repo": repo,
        "path": path,
        "symbol": None,
        "pinned_commit": commit,
        "training_eligible": False,
    }


def _source_metadata(repo_root: Path, repo: str, commit: str, path: str, source: str) -> dict:
    check = cp.file_source_check(repo_root, commit, path, source)
    metadata = {
        "repo": repo,
        "commit": commit,
        "path": path,
        "git_blob": cp.git_blob(repo_root, commit, path),
        "hash_policy": cp.HASH_POLICY,
        "encoding": check["encoding"],
        "newlines": check["newlines"],
        "file_raw_bytes_sha256": check["file_raw_bytes_sha256"],
        "file_text_sha256": check["file_text_sha256"],
        "raw_bytes_match_text": check["raw_bytes_match_text"],
        "byte_length": len(source.encode("utf-8")),
        "line_count": len(source.splitlines()),
        "snapshot_sha256": sha256_text(source),
        "fixed_commit": True,
    }
    return metadata


def _sample_from_region(*, repo_root: Path, repo: str, commit: str, path: str, source: str,
                        tree, region: dict, symbol: str | None, marker: str,
                        source_license: dict, contamination: dict, history: dict | None,
                        split: str | None = None, task_id: str | None = None,
                        extra_dependencies: dict | None = None) -> dict:
    metadata = _source_metadata(repo_root, repo, commit, path, source)
    graph = _lineage_group_id(repo_root, repo, commit, path, symbol)
    start_line = region.get("start_line") or (region["prefix"].count("\n") + 1)
    end_line = region.get("end_line") or start_line
    deps = dependency_context(repo_root, commit, path, source, tree, start_line, end_line)
    if extra_dependencies:
        deps = dict(deps)
        deps["extra"] = extra_dependencies
        deps["digest"] = digest({k: v for k, v in deps.items() if k != "digest"})
    masked_start, masked_end, masked_start_line, masked_end_line = _region_offsets_in_masked(region)
    prefix, target, marker_text, suffix = (region["prefix"], region["target"],
                                           region["marker"], region["suffix"])
    masked = region["masked"]
    restored = restore_masked_region(masked, region)
    reversible = (prefix + target + suffix == source
                  and prefix + marker_text + suffix == masked
                  and restored == source)
    try:
        ast.parse(masked)
        masked_parses = True
    except SyntaxError:
        masked_parses = False
    target_sha = sha256_text(target)
    supervision_key = digest({
        "repo": repo,
        "path": path,
        "target_sha256": target_sha,
    })
    sample_id = "fim:" + digest([repo, commit, path, symbol, target_sha, marker])
    if task_id:
        sample_id = "fim:" + task_id
    public_contract = None
    if symbol:
        try:
            _, node = cp.find_definition(source, symbol)
            doc = _docstring_node(node)
            if doc is not None:
                public_contract = {"kind": "docstring", "text": doc.value.value,
                                   "sha256": sha256_text(doc.value.value)}
        except cp.CPReject:
            pass
    model_visible = {
        "task": "Complete the masked code region using the full repository prefix, suffix and dependency context.",
        "instruction": "Return only the replacement text for the masked region; do not modify prefix, suffix or dependencies.",
        "prefix": prefix,
        "suffix": suffix,
        "masker": marker_text,
        "masked_source": masked,
        "source_metadata": {
            "repo": metadata["repo"],
            "commit": metadata["commit"],
            "path": metadata["path"],
            "git_blob": metadata["git_blob"],
            "file_text_sha256": metadata["file_text_sha256"],
            "symbol": symbol,
        },
        "edit_region": {
            "original": {"start_line": start_line, "end_line": end_line,
                         "start_offset": region.get("start_offset"),
                         "end_offset": region.get("end_offset")},
            "masked": {"start_line": masked_start_line, "end_line": masked_end_line,
                       "start_offset": masked_start, "end_offset": masked_end},
        },
        "dependencies": deps,
        "public_contract": public_contract,
    }
    private = {
        "target_text": target,
        "target_sha256": target_sha,
        "source_snapshot": {
            "source_text": source,
            "file_text_sha256": metadata["file_text_sha256"],
            "file_raw_bytes_sha256": metadata["file_raw_bytes_sha256"],
            "git_blob": metadata["git_blob"],
            "encoding": metadata["encoding"],
            "newlines": metadata["newlines"],
            "line_count": metadata["line_count"],
            "byte_length": metadata["byte_length"],
            "raw_bytes_match_text": metadata["raw_bytes_match_text"],
        },
        "reversibility": {
            "prefix_plus_target_plus_suffix_matches_source": prefix + target + suffix == source,
            "prefix_plus_marker_plus_suffix_matches_masked": prefix + marker_text + suffix == masked,
            "restored_matches_source": restored == source,
            "masked_source_parses": masked_parses,
            "target_sha256": target_sha,
            "restored_sha256": sha256_text(restored),
        },
        "original_region": {"start_line": start_line, "end_line": end_line,
                            "start_offset": region.get("start_offset"),
                            "end_offset": region.get("end_offset"),
                            "line_count": len(target.splitlines())},
    }
    if not reversible:
        raise FIMReject("mask_not_reversible", "masked region failed reversibility check", sample_id=sample_id)
    sample = {
        "schema_version": FIM_SAMPLE_SCHEMA,
        "version": VERSION,
        "sample_id": sample_id,
        "kind": "fim_sample",
        "condition": "base",
        "source_kind": "function_body" if region.get("mask_info") else "code_region",
        "repo": repo,
        "repo_key": _normalized_repo(repo),
        "commit": commit,
        "path": path,
        "symbol": symbol,
        "source_group_id": graph["group_id"],
        "lineage": graph,
        "supervision_key": supervision_key,
        "license": source_license,
        "contamination": contamination,
        "history": history,
        "model_visible": model_visible,
        "private": private,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
        "network_calls": 0,
        "teacher_calls": 0,
        "store_written": False,
    }
    if split in ALLOWED_SPLITS:
        sample["split"] = split
    return sample


def fim_from_function(*, repo_root: Path, repo: str, commit: str, path: str, symbol: str,
                      marker: str, source_license: dict, contamination: dict,
                      split: str | None = None, task_id: str | None = None) -> dict:
    commit = _require_commit(commit)
    path = _safe_relative(path)
    source = cp.git_show(Path(repo_root), commit, path)
    tree, node = cp.find_definition(source, symbol)
    masked, region, node, _method = _mask_function_body(source, symbol, marker)
    region["start_line"] = node.body[0].lineno if _docstring_node(node) is None else _docstring_node(node).end_lineno + 1
    region["end_line"] = node.end_lineno
    region["start_offset"] = len(region["prefix"])
    region["end_offset"] = len(region["prefix"]) + len(region["target"])
    return _sample_from_region(
        repo_root=Path(repo_root), repo=repo, commit=commit, path=path, source=source,
        tree=tree, region=region, symbol=symbol, marker=marker,
        source_license=source_license, contamination=contamination, history=None, split=split,
        task_id=task_id,
    )


def fim_from_region(*, repo_root: Path, repo: str, commit: str, path: str,
                    start_line: int, end_line: int, marker: str,
                    source_license: dict, contamination: dict,
                    split: str | None = None, history: dict | None = None) -> dict:
    commit = _require_commit(commit)
    path = _safe_relative(path)
    source = cp.git_show(Path(repo_root), commit, path)
    tree = ast.parse(source)
    region = mask_region(source, start_line, end_line, marker)
    symbol = _enclosing_symbol(tree, start_line, end_line)
    return _sample_from_region(
        repo_root=Path(repo_root), repo=repo, commit=commit, path=path, source=source,
        tree=tree, region=region, symbol=symbol, marker=marker,
        source_license=source_license, contamination=contamination, history=history, split=split,
    )


def _parse_diff_hunks(diff_text: str) -> list[dict]:
    hunks = []
    current = None
    for line in diff_text.splitlines(keepends=True):
        match = _HUNK_RE.match(line)
        if match:
            if current is not None:
                hunks.append(current)
            old_start = int(match.group(1))
            old_count = int(match.group(2)) if match.group(2) is not None else 1
            new_start = int(match.group(3))
            new_count = int(match.group(4)) if match.group(4) is not None else 1
            current = {
                "old_start": old_start,
                "old_count": old_count,
                "new_start": new_start,
                "new_count": new_count,
                "old_span": [old_start, old_start + old_count - 1] if old_count else [old_start, old_start - 1],
                "new_span": [new_start, new_start + new_count - 1] if new_count else [new_start, new_start - 1],
                "lines": [line],
                "removed": [],
                "added": [],
            }
        elif current is not None:
            current["lines"].append(line)
            if line.startswith("+") and not line.startswith("+++"):
                current["added"].append(line[1:])
            elif line.startswith("-") and not line.startswith("---"):
                current["removed"].append(line[1:])
    if current is not None:
        hunks.append(current)
    for hunk in hunks:
        hunk["text"] = "".join(hunk.pop("lines"))
        hunk["sha256"] = sha256_text(hunk["text"])
    return hunks


def _history_pair(repo_root: Path, parent_commit: str, child_commit: str, path: str,
                  *, symbol: str | None = None, old_span: list[int] | None = None,
                  new_span: list[int] | None = None, hunk: dict | None = None) -> dict:
    _require_commit(parent_commit, "parent_commit")
    _require_commit(child_commit, "child_commit")
    actual_parent = _direct_parent(repo_root, child_commit)
    if actual_parent != parent_commit:
        raise FIMReject("not_direct_parent", "configured parent is not the child commit's first parent",
                        parent_commit=parent_commit, child_commit=child_commit,
                        actual_parent=actual_parent)
    parent_source = cp.git_show(repo_root, parent_commit, path)
    child_source = cp.git_show(repo_root, child_commit, path)
    old_text = ""
    new_text = ""
    if old_span and old_span[1] >= old_span[0] and old_span[0] >= 1 and old_span[1] <= len(parent_source.splitlines()):
        old_text = _span_lines(parent_source, old_span[0], old_span[1])
    if new_span and new_span[1] >= new_span[0] and new_span[0] >= 1 and new_span[1] <= len(child_source.splitlines()):
        new_text = _span_lines(child_source, new_span[0], new_span[1])
    if symbol:
        try:
            _, parent_node = cp.find_definition(parent_source, symbol)
            _, child_node = cp.find_definition(child_source, symbol)
            old_text = cp.function_source(parent_source, parent_node)
            new_text = cp.function_source(child_source, child_node)
            old_span = [parent_node.lineno, parent_node.end_lineno]
            new_span = [child_node.lineno, child_node.end_lineno]
        except cp.CPReject:
            pass
    changed = bool(old_text != new_text)
    if not changed and not hunk:
        return {
            "schema_version": HISTORY_PAIR_SCHEMA,
            "status": "skipped",
            "reason": "no_actual_modification",
            "parent_commit": parent_commit,
            "child_commit": child_commit,
            "path": path,
            "symbol": symbol,
            "old_span": old_span,
            "new_span": new_span,
            "training_eligible": False,
        }
    payload = {
        "schema_version": HISTORY_PAIR_SCHEMA,
        "status": "paired" if changed else "hunk_only",
        "parent_commit": parent_commit,
        "child_commit": child_commit,
        "direct_parent": True,
        "path": path,
        "symbol": symbol,
        "old_span": old_span,
        "new_span": new_span,
        "old_region_text": old_text,
        "new_region_text": new_text,
        "old_region_sha256": sha256_text(old_text),
        "new_region_sha256": sha256_text(new_text),
        "actual_modification": changed,
        "diff_hunk": hunk.get("text") if hunk else None,
        "diff_hunk_sha256": hunk.get("sha256") if hunk else None,
        "old_file_sha256": sha256_text(parent_source),
        "new_file_sha256": sha256_text(child_source),
        "old_git_blob": cp.git_blob(repo_root, parent_commit, path),
        "new_git_blob": cp.git_blob(repo_root, child_commit, path),
        "training_eligible": False,
    }
    payload["pair_sha256"] = digest({k: v for k, v in payload.items() if k != "pair_sha256"})
    return payload


def history_function_sample(*, repo_root: Path, repo: str, parent_commit: str,
                            child_commit: str, path: str, symbol: str, marker: str,
                            source_license: dict, contamination: dict,
                            split: str | None = None, task_id: str | None = None) -> tuple[dict | None, dict]:
    parent_commit = _require_commit(parent_commit, "parent_commit")
    child_commit = _require_commit(child_commit, "child_commit")
    actual_parent = _direct_parent(Path(repo_root), child_commit)
    if actual_parent != parent_commit:
        raise FIMReject("not_direct_parent", "configured parent is not the child commit's first parent",
                        parent_commit=parent_commit, child_commit=child_commit,
                        actual_parent=actual_parent)
    parent_source = cp.git_show(Path(repo_root), parent_commit, path)
    child_source = cp.git_show(Path(repo_root), child_commit, path)
    try:
        _, parent_node = cp.find_definition(parent_source, symbol)
        _, child_node = cp.find_definition(child_source, symbol)
    except cp.CPReject as error:
        return None, {"status": "skipped", "reason": error.code, "symbol": symbol, "path": path}
    old_target = cp.answer_body_source(parent_source, parent_node)
    new_target = cp.answer_body_source(child_source, child_node)
    if old_target == new_target:
        return None, {"status": "skipped", "reason": "no_actual_modification", "symbol": symbol,
                      "path": path, "parent_commit": parent_commit, "child_commit": child_commit}
    masked, region, node, _method = _mask_function_body(child_source, symbol, marker)
    region["start_line"] = _docstring_node(node).end_lineno + 1 if _docstring_node(node) else node.body[0].lineno
    region["end_line"] = node.end_lineno
    region["start_offset"] = len(region["prefix"])
    region["end_offset"] = len(region["prefix"]) + len(region["target"])
    parent_body_start = (_docstring_node(parent_node).end_lineno + 1
                         if _docstring_node(parent_node) else parent_node.body[0].lineno)
    child_body_start = (_docstring_node(child_node).end_lineno + 1
                        if _docstring_node(child_node) else child_node.body[0].lineno)
    diff = _git_text(Path(repo_root), "diff", "--unified=0", "--no-color", "--no-ext-diff",
                     parent_commit, child_commit, "--", path)
    matching_hunk = None
    matching_index = None
    for index, hunk in enumerate(_parse_diff_hunks(diff)):
        if hunk["new_count"] <= 0:
            continue
        if (max(hunk["new_span"][0], child_body_start)
                <= min(hunk["new_span"][1], child_node.end_lineno)):
            matching_hunk = hunk
            matching_index = index
            break
    pair = _history_pair(Path(repo_root), parent_commit, child_commit, path,
                         old_span=[parent_body_start, parent_node.end_lineno],
                         new_span=[child_body_start, child_node.end_lineno],
                         hunk=matching_hunk)
    pair["symbol"] = symbol
    pair["scope"] = "function_body"
    pair["diff_hunk_index"] = matching_index
    pair["pair_sha256"] = digest({k: v for k, v in pair.items() if k != "pair_sha256"})
    sample = _sample_from_region(
        repo_root=Path(repo_root), repo=repo, commit=child_commit, path=path,
        source=child_source, tree=cp.find_definition(child_source, symbol)[0],
        region=region, symbol=symbol, marker=marker, source_license=source_license,
        contamination=contamination, history=pair, split=split, task_id=task_id,
    )
    return sample, {"status": "derived", "sample_id": sample["sample_id"], "history_pair": pair}


def history_region_samples(*, repo_root: Path, repo: str, parent_commit: str,
                           child_commit: str, path: str, source_license: dict,
                           contamination: dict, min_new_lines: int = 1,
                           max_hunks: int = 3, marker_prefix: str = "DF_FIM_MASK") -> tuple[list[dict], list[dict]]:
    parent_commit = _require_commit(parent_commit, "parent_commit")
    child_commit = _require_commit(child_commit, "child_commit")
    actual_parent = _direct_parent(Path(repo_root), child_commit)
    if actual_parent != parent_commit:
        raise FIMReject("not_direct_parent", "configured parent is not the child commit's first parent",
                        parent_commit=parent_commit, child_commit=child_commit,
                        actual_parent=actual_parent)
    diff = _git_text(Path(repo_root), "diff", "--unified=0", "--no-color", "--no-ext-diff",
                     parent_commit, child_commit, "--", path)
    hunks = _parse_diff_hunks(diff)
    samples, skipped = [], []
    for index, hunk in enumerate(hunks):
        if hunk["new_count"] <= 0:
            skipped.append({"index": index, "reason": "pure_deletion_no_target_region",
                            "new_span": hunk["new_span"]})
            continue
        if hunk["new_count"] < int(min_new_lines):
            skipped.append({"index": index, "reason": "below_min_new_lines",
                            "new_span": hunk["new_span"], "new_count": hunk["new_count"]})
            continue
        if len(samples) >= int(max_hunks):
            skipped.append({"index": index, "reason": "max_hunks_reached",
                            "new_span": hunk["new_span"]})
            continue
        marker = f"{marker_prefix} {index}"
        try:
            sample = fim_from_region(
                repo_root=Path(repo_root), repo=repo, commit=child_commit, path=path,
                start_line=hunk["new_span"][0], end_line=hunk["new_span"][1],
                marker=marker, source_license=source_license, contamination=contamination,
            )
        except (FIMReject, cp.CPReject) as error:
            skipped.append({"index": index, "reason": getattr(error, "code", "rejected"),
                            "new_span": hunk["new_span"], "detail": str(error)[:300]})
            continue
        pair = _history_pair(
            Path(repo_root), parent_commit, child_commit, path,
            old_span=hunk["old_span"], new_span=hunk["new_span"], hunk=hunk,
        )
        pair["scope"] = "code_region"
        pair["symbol"] = sample["symbol"]
        pair["pair_sha256"] = digest({k: v for k, v in pair.items() if k != "pair_sha256"})
        sample["history"] = pair
        sample["history_pair"] = pair
        samples.append(sample)
    return samples, skipped


def build_condition_variants(base_sample: dict, *, conditions=CONDITIONS) -> list[dict]:
    """Design four condition shapes as offline records, with no teacher calls."""
    if not isinstance(base_sample, dict) or base_sample.get("schema_version") != FIM_SAMPLE_SCHEMA:
        raise FIMReject("invalid_base_sample", "condition variants need one FIM sample")
    history = base_sample.get("history") or {}
    visible = base_sample["model_visible"]
    deps = visible.get("dependencies") or {}
    contract = visible.get("public_contract")
    base_id = base_sample["sample_id"]
    common_private = {
        "target_text": base_sample["private"]["target_text"],
        "target_sha256": base_sample["private"]["target_sha256"],
        "source_snapshot": base_sample["private"]["source_snapshot"],
        "offline_assertions": {
            "target_must_not_appear_in_model_visible": True,
            "teacher_called": False,
            "network_called": False,
            "formal_training_admission_changed": False,
        },
    }
    variants = []
    for condition in conditions:
        if condition not in CONDITIONS:
            raise FIMReject("unknown_condition", "unknown FIM condition", condition=condition)
        variant_id = "fim-condition:" + digest([base_id, condition])
        base_visible = {
            "task": visible["task"],
            "instruction": visible["instruction"],
            "prefix": visible["prefix"],
            "suffix": visible["suffix"],
            "source_metadata": visible["source_metadata"],
            "edit_region": visible["edit_region"],
        }
        runtime_fixtures = {}
        visibility = {
            "initial_visible": ["prefix", "suffix", "source_metadata", "edit_region"],
            "tool_queryable": [],
            "hidden_target": ["target_text"],
            "private_oracle": ["source_snapshot"],
        }
        if condition == "sufficient_information":
            model_visible = dict(base_visible)
            model_visible["condition"] = condition
            model_visible["marker"] = visible["masker"]
            model_visible["masked_source"] = visible["masked_source"]
            model_visible["dependencies"] = deps
            model_visible["public_contract"] = contract
            model_visible["output_contract"] = {
                "type": "replacement_text",
                "scope": "replace_masked_region_only",
                "required_fields": ["replacement"],
            }
            visibility["initial_visible"] = [
                "prefix", "suffix", "marker", "masked_source", "dependencies",
                "public_contract", "source_metadata", "edit_region",
            ]
            disposition = "complete_from_visible_context"
        elif condition == "queryable":
            model_visible = dict(base_visible)
            model_visible["condition"] = condition
            model_visible["query_catalog"] = [
                {"id": "get_dependency_context", "description": "Read referenced same-file definitions and imports."},
                {"id": "get_public_contract", "description": "Read the reviewed docstring/contract for the target."},
            ]
            model_visible["query_protocol"] = {
                "offline_only": True,
                "responses_are_runtime_observations": True,
                "must_not_guess_query_results": True,
            }
            model_visible["output_contract"] = {
                "type": "replacement_or_gap",
                "required_fields": ["status", "replacement_or_reason"],
            }
            runtime_fixtures = {
                "get_dependency_context": {"status": "OK", "content": deps},
                "get_public_contract": {"status": "OK", "content": contract},
            }
            visibility["tool_queryable"] = ["get_dependency_context", "get_public_contract"]
            disposition = "use_query_observations_before_completion"
        elif condition == "cache_invalidated":
            parent = history.get("parent_commit") if isinstance(history, dict) else None
            child = history.get("child_commit") if isinstance(history, dict) else base_sample["commit"]
            cacheable = bool(parent)
            model_visible = dict(base_visible)
            model_visible["condition"] = condition
            model_visible["cache"] = {
                "cache_key": "source-snapshot:" + digest([base_sample["repo"], base_sample["path"], base_sample["commit"]]),
                "status": "INVALIDATED" if cacheable else "NO_CACHE_BASELINE",
                "stale_revision": parent if cacheable else "UNKNOWN",
                "current_revision": child,
                "cached_file_sha256": history.get("old_file_sha256") if cacheable else None,
                "current_file_sha256": history.get("new_file_sha256") if cacheable else base_sample["private"]["source_snapshot"]["file_text_sha256"],
                "invalidation_event": {
                    "kind": "source_revision_changed" if cacheable else "not_supplied",
                    "from": parent if cacheable else None,
                    "to": child,
                },
                "must_refresh": ["source_snapshot", "dependency_context", "edit_region"],
                "stale_cached_answer_is_not_authoritative": True,
            }
            model_visible["dependencies"] = deps
            model_visible["public_contract"] = contract
            model_visible["marker"] = visible["masker"]
            model_visible["masked_source"] = visible["masked_source"]
            model_visible["output_contract"] = {
                "type": "replacement_text",
                "scope": "replace_masked_region_only",
                "must_use_current_revision": True,
            }
            visibility["initial_visible"] = [
                "prefix", "suffix", "marker", "masked_source", "dependencies",
                "public_contract", "source_metadata", "edit_region", "cache",
            ]
            disposition = "invalidate_stale_cache_then_complete"
        else:  # tool_unavailable
            model_visible = dict(base_visible)
            model_visible["condition"] = condition
            model_visible["tool_availability"] = {
                "repository_query": {"status": "UNAVAILABLE", "error_code": "TOOL_UNAVAILABLE",
                                     "receipt_id": digest([base_id, "TOOL_UNAVAILABLE"])},
                "failure_receipt": {"attempted": True, "provider": "offline_fixture",
                                    "retry_allowed": False},
            }
            model_visible["fallback"] = {
                "allowed": True,
                "visible_dependencies": deps,
                "visible_public_contract": contract,
                "must_not_fabricate_observations": True,
            }
            model_visible["output_contract"] = {
                "type": "replacement_or_gap",
                "allowed_status": ["COMPLETE_FROM_VISIBLE_CONTEXT", "EXPLICIT_GAP"],
                "required_fields": ["status", "replacement", "missing_evidence"],
                "forbidden_actions": ["claim_query_success", "fabricate_observation"],
            }
            visibility["initial_visible"] = [
                "prefix", "suffix", "source_metadata", "edit_region",
                "tool_availability", "fallback",
            ]
            disposition = "complete_from_visible_context_or_explicit_gap"
        variants.append({
            "schema_version": CONDITION_SCHEMA,
            "version": VERSION,
            "variant_id": variant_id,
            "base_sample_id": base_id,
            "kind": "fim_condition_variant",
            "condition": condition,
            "repo": base_sample["repo"],
            "commit": base_sample["commit"],
            "path": base_sample["path"],
            "symbol": base_sample["symbol"],
            "source_group_id": base_sample["source_group_id"],
            "supervision_key": base_sample["supervision_key"],
            "independent_supervision": False,
            "split": base_sample.get("split"),
            "visibility": visibility,
            "task_contract": {
                "condition": condition,
                "disposition": disposition,
                "deterministic_offline_only": True,
                "teacher_calls": 0,
                "network_calls": 0,
                "output_schema": model_visible["output_contract"],
            },
            "model_visible": model_visible,
            "runtime_fixtures": runtime_fixtures,
            "private": copy_private(common_private),
            "license": base_sample["license"],
            "contamination": base_sample["contamination"],
            "training_eligible": False,
            "formal_admission": FORMAL_ADMISSION,
            "network_calls": 0,
            "teacher_calls": 0,
            "store_written": False,
        })
    return variants


def copy_private(value):
    return json.loads(canonical(value))


def _record_interval(record: dict):
    edit = ((record.get("model_visible") or {}).get("edit_region") or {}).get("original") or {}
    if record.get("kind") == "fim_sample":
        start = edit.get("start_line")
        end = edit.get("end_line")
    else:
        base_edit = ((record.get("model_visible") or {}).get("edit_region") or {}).get("original") or {}
        start, end = base_edit.get("start_line"), base_edit.get("end_line")
    if isinstance(start, int) and isinstance(end, int):
        return start, end
    return None


def _record_identity(record: dict) -> tuple:
    repo = record.get("repo")
    commit = record.get("commit") or (record.get("private") or {}).get("commit")
    path = record.get("path")
    return repo, commit, path


def assign_groups(records, *, existing_assignments=()) -> dict:
    """Assign one split per same-source group and flag repeated supervision.

    Groups are formed from ``source_group_id``; records from the same fixed
    repository path/commit with overlapping edit intervals are also merged.
    A group cannot appear in more than one split, and a repeated
    ``supervision_key`` is retained for inspection but marked as not
    independent supervision.
    """
    records = list(records)
    if not records:
        return {"schema_version": GROUP_SCHEMA, "records": {}, "groups": {}, "training_eligible": False}
    ids = [record.get("variant_id") or record.get("sample_id") or record.get("record_id") for record in records]
    if any(not isinstance(item, str) or not item for item in ids):
        raise FIMReject("missing_record_id", "every record needs an id")
    if len(set(ids)) != len(ids):
        raise FIMReject("duplicate_record_id", "record ids must be unique")
    parent = list(range(len(records)))
    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index
    def union(left, right):
        left_root, right_root = root(left), root(right)
        if left_root != right_root:
            parent[right_root] = left_root
    by_group = defaultdict(list)
    by_interval = defaultdict(list)
    for index, record in enumerate(records):
        group_id = record.get("source_group_id")
        if not isinstance(group_id, str) or not group_id:
            raise FIMReject("missing_source_group", "record lacks source_group_id")
        by_group[group_id].append(index)
        repo, commit, path = _record_identity(record)
        interval = _record_interval(record)
        if repo and commit and path and interval:
            by_interval[(repo, commit, path)].append((index, interval))
    for indexes in by_group.values():
        for index in indexes[1:]:
            union(indexes[0], index)
    for entries in by_interval.values():
        for i in range(len(entries)):
            left_index, left_span = entries[i]
            for j in range(i + 1, len(entries)):
                right_index, right_span = entries[j]
                if max(left_span[0], right_span[0]) <= min(left_span[1], right_span[1]):
                    union(left_index, right_index)
    components = defaultdict(list)
    for index in range(len(records)):
        components[root(index)].append(index)
    existing_by_group = {}
    for row in existing_assignments or ():
        if not isinstance(row, dict):
            continue
        group = row.get("lineage_group") or row.get("group")
        split = row.get("split")
        if isinstance(group, str) and split in ALLOWED_SPLITS:
            existing_by_group[group] = split
    assignments = {}
    groups = {}
    supervision_counts = defaultdict(int)
    for component in components.values():
        component_records = [records[index] for index in component]
        explicit_splits = {record.get("split") for record in component_records
                           if record.get("split") in ALLOWED_SPLITS}
        source_groups = sorted({record["source_group_id"] for record in component_records})
        group_id = source_groups[0] if len(source_groups) == 1 else digest(source_groups)
        if len(explicit_splits) > 1:
            raise FIMReject("same_source_cross_set",
                            "records from one source group declare different splits",
                            group_id=group_id, splits=sorted(explicit_splits))
        selector = int(group_id[:8], 16) % 10
        derived_split = "test" if selector == 0 else "validation" if selector == 1 else "train"
        split = explicit_splits.pop() if explicit_splits else derived_split
        if group_id in existing_by_group and existing_by_group[group_id] != split:
            raise FIMReject("same_source_cross_set",
                            "group already assigned to another split",
                            group_id=group_id, requested_split=split,
                            existing_split=existing_by_group[group_id])
        for record, record_id in zip(component_records, [ids[index] for index in component]):
            key = record.get("supervision_key") or record.get("sample_id") or record_id
            duplicate = supervision_counts[key] > 0
            supervision_counts[key] += 1
            assignments[record_id] = {
                "group_id": group_id,
                "split": split,
                "source_group_id": record["source_group_id"],
                "supervision_key": key,
                "independent_supervision": not duplicate,
                "duplicate_supervision": duplicate,
            }
        groups[group_id] = {
            "record_ids": sorted(ids[index] for index in component),
            "source_group_ids": source_groups,
            "split": split,
            "supervision_keys": sorted({record.get("supervision_key") or ids[index]
                                        for record, index in zip(component_records, component)}),
            "distinct_supervision_count": len({record.get("supervision_key") or ids[index]
                                               for record, index in zip(component_records, component)}),
            "training_eligible": False,
        }
    return {
        "schema_version": GROUP_SCHEMA,
        "version": VERSION,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
        "records": assignments,
        "groups": groups,
        "counts": {
            "records": len(records),
            "groups": len(groups),
            "distinct_supervision": len(supervision_counts),
        },
    }


def verify_fim_sample(sample: dict, repo_root: Path = ROOT) -> dict:
    reasons = []
    checks = {}
    repo_root = Path(repo_root).resolve()
    try:
        commit = _require_commit(sample.get("commit"))
        path = _safe_relative(sample.get("path"))
    except FIMReject as error:
        return {"consistent": False, "reasons": [error.code], "checks": {}}
    source = cp.git_show(repo_root, commit, path)
    metadata = sample.get("private", {}).get("source_snapshot") or {}
    visible = sample.get("model_visible") or {}
    private = sample.get("private") or {}
    file_check = cp.file_source_check(repo_root, commit, path, source)
    checks["file_source_check"] = file_check
    if metadata.get("source_text") != source:
        reasons.append("snapshot_text_mismatch")
    for field in ("file_text_sha256", "file_raw_bytes_sha256", "git_blob", "encoding", "newlines"):
        expected = metadata.get(field)
        actual = file_check.get(field) if field in file_check else cp.git_blob(repo_root, commit, path)
        if expected != actual:
            reasons.append(field + "_mismatch")
    prefix = visible.get("prefix")
    suffix = visible.get("suffix")
    marker = visible.get("masker")
    masked = visible.get("masked_source")
    target = private.get("target_text")
    if not all(isinstance(value, str) for value in (prefix, suffix, marker, masked, target)):
        reasons.append("missing_fim_fields")
    else:
        if prefix + target + suffix != source:
            reasons.append("prefix_suffix_target_not_source")
        if prefix + marker + suffix != masked:
            reasons.append("prefix_marker_suffix_not_masked")
        if sample.get("private", {}).get("target_sha256") != sha256_text(target):
            reasons.append("target_sha256_mismatch")
        if sample.get("private", {}).get("reversibility", {}).get("restored_sha256") != sha256_text(source):
            reasons.append("restored_sha256_mismatch")
    history = sample.get("history")
    if isinstance(history, dict) and history.get("status") in {"paired", "hunk_only"}:
        parent_commit = history.get("parent_commit")
        child_commit = history.get("child_commit")
        try:
            actual_parent = _direct_parent(repo_root, child_commit)
        except FIMReject:
            actual_parent = None
        if actual_parent != parent_commit:
            reasons.append("history_not_direct_parent")
        old_source = cp.git_show(repo_root, parent_commit, path)
        new_source = cp.git_show(repo_root, child_commit, path)
        if history.get("old_file_sha256") != sha256_text(old_source):
            reasons.append("history_old_file_mismatch")
        if history.get("new_file_sha256") != sha256_text(new_source):
            reasons.append("history_new_file_mismatch")
        old_span = history.get("old_span")
        new_span = history.get("new_span")
        if old_span and old_span[1] >= old_span[0] and old_span[0] >= 1 and old_span[1] <= len(old_source.splitlines()):
            if _span_lines(old_source, old_span[0], old_span[1]) != history.get("old_region_text"):
                reasons.append("history_old_region_mismatch")
        if history.get("symbol") and history.get("new_region_text") is not None:
            if new_span and new_span[1] >= new_span[0]:
                if _span_lines(new_source, new_span[0], new_span[1]) != history.get("new_region_text"):
                    if not (new_source.count("\n") >= new_span[1] and
                            cp.function_source(new_source, cp.find_definition(new_source, history["symbol"])[1]) == history.get("new_region_text")):
                        reasons.append("history_new_region_mismatch")
    return {"consistent": not reasons, "reasons": sorted(dict.fromkeys(reasons)), "checks": checks}


def reuse_contract() -> dict:
    """Document the non-duplicating integration with existing DF components."""
    return {
        "schema_version": REUSE_SCHEMA,
        "version": VERSION,
        "cp_minimal": {
            "reused_symbols": [
                "git_show", "git_blob", "git_commit_exists", "file_source_check",
                "find_definition", "mask_function", "answer_body_source", "verify_source",
                "evolution_chain", "lineage_group", "enforce_same_source_split",
                "HASH_POLICY", "sha256_text",
            ],
            "new_counter": "none; source records retain CP source hash policy and fixed-commit verification",
        },
        "source_management": {
            "storage": "existing Store.projects channel and data/review/projects.jsonl; no new table or registry",
            "schema": "project_candidate",
            "registration_helper": "Store.save_project_candidate",
            "status": "pending only; no admission approval",
        },
        "view_record": {
            "record_driver": "data_factory/trace_capture.py::record_view",
            "required_fields": "lw-view-record schema is used by to_view_record_row",
            "storage": "existing raw channel / artifact store; no new channel",
            "training_eligible": False,
        },
        "dataset_exporter": {
            "gate": "data_factory/training_admission.py::build_view_source_index and admit_view",
            "exporter": "data_factory/dataset_export.py::export",
            "status": "not modified; FIM offline records are not task_record/training candidates",
            "formal_admission_changed": False,
        },
        "role_queue": {"used": False},
        "teacher": {"used": False},
        "network": {"used": False},
    }


def to_view_record_row(sample: dict, *, run: str, node: str, invocation: str,
                       parent: str | None = None, arm: str = "REAL-REPO-FIM",
                       version_overrides: dict | None = None) -> dict:
    """Build a view-record row compatible with trace_capture.record_view (no writes)."""
    if sample.get("training_eligible") is not False:
        raise FIMReject("training_eligible_must_remain_false", "sample eligibility must be false")
    code_digest = sha256_text(Path(__file__).read_text(encoding="utf-8"))
    versions = {
        "mode": "real-repo-fim/0.1",
        "profile": "real-repo-fim-source-v0.1",
        "template": "fim-prefix-suffix-context-v0.1",
        "policy": "offline-first-half-v0.1",
        "catalog": "real-repo-fim-catalog-v0.1",
        "code": code_digest,
        "code_digest": code_digest,
    }
    if version_overrides:
        versions.update(version_overrides)
    return {
        "run": run,
        "node": node,
        "origin": node,
        "parent": parent,
        "arm": arm,
        "invocation": invocation,
        "projection_ref": None,
        "raw_ref": None,
        "expanded_ref": None,
        "event_ref": None,
        "check_refs": [],
        "source_refs": [{
            "repo": sample.get("repo"),
            "commit": sample.get("commit"),
            "path": sample.get("path"),
            "symbol": sample.get("symbol"),
            "file_text_sha256": sample.get("private", {}).get("source_snapshot", {}).get("file_text_sha256"),
            "source_group_id": sample.get("source_group_id"),
            "license": (sample.get("license") or {}).get("spdx_expression"),
            "training_eligible": False,
        }],
        "versions": versions,
        "purpose": "fim_offline_design",
        "training_eligible": False,
        "license": ("allowed" if (sample.get("license") or {}).get("decision") == "allowed"
                    else "UNKNOWN"),
        "license_evidence": {
            "decision": (sample.get("license") or {}).get("decision"),
            "expression": (sample.get("license") or {}).get("spdx_expression"),
            "evidence_refs": (sample.get("license") or {}).get("evidence_refs") or [],
        },
        "contamination": ("excluded" if (sample.get("contamination") or {}).get("status") == "excluded"
                          else "UNKNOWN"),
        "contamination_evidence": {
            "exclusion_table_sha256": (sample.get("contamination") or {}).get("exclusion_table_sha256"),
            "matches": (sample.get("contamination") or {}).get("matches") or [],
        },
        "group": sample.get("group_id") or sample.get("source_group_id"),
        "null_reasons": {
            "projection_ref": "offline_first_half_no_projection",
            "raw_ref": "offline_first_half_no_teacher_raw",
            "expanded_ref": "offline_first_half_not_expanded",
            "event_ref": "offline_first_half_no_event",
            "check_refs": "offline_first_half_not_applied",
            "parent": "root" if parent is None else "parent_supplied",
        },
    }


def _selected_source_by_repo(selection: dict) -> dict:
    result = {}
    for source in selection.get("sources") or []:
        if source.get("selected"):
            result.setdefault(source["repo_key"], []).append(source)
    return result


def derive_offline_bundle(config: dict, *, repo_root: Path = ROOT) -> dict:
    """Derive sources, raw FIM slices, history pairs and four condition shapes offline."""
    repo_root = Path(repo_root).resolve()
    selection = select_repository_sources(config, repo_root=repo_root)
    selected_by_repo = _selected_source_by_repo(selection)
    samples, skipped, pairs = [], [], []
    for target in config.get("fim_targets") or []:
        repo = target.get("source_repo") or target.get("repo")
        if not isinstance(repo, str) or not repo.strip():
            skipped.append({"target": target.get("id"), "reason": "missing_source_repo"})
            continue
        candidates = selected_by_repo.get(_normalized_repo(repo)) or []
        commit_key = target.get("commit") or target.get("child_commit")
        source = next((row for row in candidates if row["commit"] == commit_key), None)
        if source is None:
            for row in candidates:
                local_root = row.get("local_repo_root")
                if local_root is None:
                    continue
                resolved = _resolve_path(repo_root, local_root)
                if cp.git_commit_exists(resolved, commit_key):
                    source = row
                    break
        if source is None:
            skipped.append({"target": target.get("id"), "reason": "source_not_selected",
                            "repo": repo, "commit": commit_key})
            continue
        kind = target.get("kind")
        marker = target.get("marker") or f"DF_FIM_MASK {target.get('id') or 'target'}"
        license_review = source["license"]
        source_license = {
            "source_id": source["source_id"],
            "decision": license_review["decision"],
            "spdx_expression": license_review["spdx_expression"],
            "components": license_review["components"],
            "compound": license_review["compound"],
            "hard_block": license_review["hard_block"],
            "formal_training_allowed": False,
            "training_eligible": False,
            "evidence_refs": license_review.get("evidence_refs") or source.get("evidence_refs") or [],
        }
        contamination = source["contamination"]
        try:
            if kind == "function":
                sample = fim_from_function(
                    repo_root=repo_root, repo=repo, commit=target["commit"],
                    path=target["path"], symbol=target["symbol"], marker=marker,
                    source_license=source_license, contamination=contamination,
                    task_id=target.get("id"),
                )
                samples.append(sample)
            elif kind == "history_function":
                sample, meta = history_function_sample(
                    repo_root=repo_root, repo=repo, parent_commit=target["parent_commit"],
                    child_commit=target["child_commit"], path=target["path"],
                    symbol=target["symbol"], marker=marker,
                    source_license=source_license, contamination=contamination,
                    task_id=target.get("id"),
                )
                if sample is None:
                    skipped.append({"target": target.get("id"), **meta})
                else:
                    samples.append(sample)
                    pairs.append(meta.get("history_pair"))
            elif kind == "history_region":
                found, region_skips = history_region_samples(
                    repo_root=repo_root, repo=repo, parent_commit=target["parent_commit"],
                    child_commit=target["child_commit"], path=target["path"],
                    source_license=source_license, contamination=contamination,
                    min_new_lines=target.get("min_new_lines", 1),
                    max_hunks=target.get("max_hunks", 3),
                    marker_prefix=target.get("marker_prefix", "DF_FIM_MASK"),
                )
                samples.extend(found)
                pairs.extend(sample.get("history") for sample in found)
                skipped.extend({"target": target.get("id"), **row} for row in region_skips)
            else:
                skipped.append({"target": target.get("id"), "reason": "unknown_target_kind",
                                "kind": kind})
        except (FIMReject, cp.CPReject) as error:
            skipped.append({"target": target.get("id"),
                            "reason": getattr(error, "code", "rejected"),
                            "detail": str(error)[:300]})
    variant_config = config.get("condition_variants") or {}
    base_sample_id = variant_config.get("base_sample_id")
    base = None
    if base_sample_id:
        base = next((row for row in samples if row.get("sample_id") == f"fim:{base_sample_id}"
                     or row.get("sample_id") == base_sample_id), None)
        if base is None:
            base = next((row for row in samples if row.get("history") and row["history"].get("status") == "paired"), None)
    if base is None:
        base = next((row for row in samples if row.get("history")), None) or (samples[0] if samples else None)
    variants = build_condition_variants(base) if base is not None else []
    grouping = assign_groups([*samples, *variants])
    for record in [*samples, *variants]:
        record_id = record.get("variant_id") or record.get("sample_id")
        assignment = grouping["records"].get(record_id)
        if assignment:
            record["group_id"] = assignment["group_id"]
            record["split"] = assignment["split"]
            record["independent_supervision"] = assignment["independent_supervision"]
            record["duplicate_supervision"] = assignment["duplicate_supervision"]
    reuse = reuse_contract()
    registrations = [source["registration"]["project_candidate"]
                     for source in selection["sources"]
                     if (source.get("registration") or {}).get("project_candidate")]
    bundle = {
        "schema_version": BUNDLE_SCHEMA,
        "version": VERSION,
        "training_eligible": False,
        "formal_admission": FORMAL_ADMISSION,
        "network_calls": 0,
        "teacher_calls": 0,
        "store_written": False,
        "config_sha256": digest(config),
        "source_selection": selection,
        "source_registrations": registrations,
        "fim_samples": samples,
        "history_pairs": [pair for pair in pairs if pair],
        "condition_variants": variants,
        "grouping": grouping,
        "skipped": skipped,
        "reuse": reuse,
        "counts": {
            "sources_total": len(selection["sources"]),
            "sources_selected": len(selection["selected_source_ids"]),
            "fim_samples": len(samples),
            "history_pairs": len([pair for pair in pairs if pair and pair.get("status") == "paired"]),
            "condition_variants": len(variants),
            "groups": len(grouping.get("groups") or {}),
            "skipped": len(skipped),
        },
    }
    return bundle


def write_bundle(bundle: dict, output_dir: Path) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = output_dir / "offline_bundle.json"
    filename.write_text(canonical(bundle) + "\n", encoding="utf-8")
    return {"path": str(filename), "sha256": sha256_bytes(filename.read_bytes()),
            "bytes": len(filename.read_bytes()), "training_eligible": False}


def load_config(path: Path) -> dict:
    payload = _read_json(Path(path))
    if not isinstance(payload, dict):
        raise FIMReject("invalid_config", "config must be a JSON object")
    return payload


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    bundle = derive_offline_bundle(load_config(args.config), repo_root=args.repo_root)
    if args.dry_run or args.output is None:
        print(canonical({
            "status": "OK",
            "version": VERSION,
            "counts": bundle["counts"],
            "training_eligible": False,
            "formal_admission": FORMAL_ADMISSION,
            "network_calls": 0,
            "teacher_calls": 0,
        }))
        return 0
    written = write_bundle(bundle, args.output)
    print(canonical({"status": "OK", **bundle["counts"], "written": written,
                     "training_eligible": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
