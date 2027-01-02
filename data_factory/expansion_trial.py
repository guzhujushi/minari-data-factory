"""EXP-10 five-language small-batch expansion runner (offline build).

This is an isolated trial runner only.  Every record stays at
``training_eligible=False``, ``production_enabled=False`` and formal export
closed.  It reuses the RD-09 node-level orchestration and counted school
client, generalizes target masking/validation/oracles for Go, Java, Python,
Rust and TypeScript, and builds exactly the first two approved targets from
each P1-05 target manifest.  It never changes frozen BIR/BCS/Primitive
contracts, validators, certification evidence or export gates.
"""

from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .common.schema import ROOT, canonical, digest, parse
from .common.storage import Store, safe
from .l0_recovery import L0RecoveryError
from .l1_decomposer import DecompositionRejected, L1Decomposer
from .l2_reasoner import L2Rejected
from .l3_composition import (
    CompositionConflict,
    L3Authorization,
    L3Composition,
    L3CompositionError,
)
from .node_graph import Atomicity, Node, NodeEvidence, Obligation, Port, Scope
from .node_rounds import RoundBudget
from . import rd09_trial as rd09

# Re-export the RD-09 orchestration surface under the expansion namespace.
SchoolNodeClient = rd09.SchoolNodeClient
SchoolBudgetExhausted = rd09.SchoolBudgetExhausted
SchoolCallError = rd09.SchoolCallError
SchoolConfigurationError = rd09.SchoolConfigurationError
SchoolModelGuardError = rd09.SchoolModelGuardError
SchoolNetworkBlocked = rd09.SchoolNetworkBlocked
AnalysisSpec = rd09.AnalysisSpec
Rd09Error = rd09.Rd09Error

EXPECTED_SCHOOL_MODEL = rd09.EXPECTED_SCHOOL_MODEL
DEFAULT_CONFIG_PATH = rd09.DEFAULT_CONFIG_PATH
ROLE_SYSTEM_PROMPTS = dict(rd09.ROLE_SYSTEM_PROMPTS)
L1_SCHEMA = rd09.L1_SCHEMA
L2_RESPONSE_SCHEMA = rd09.L2_RESPONSE_SCHEMA
L3_RESPONSE_SCHEMA = rd09.L3_RESPONSE_SCHEMA
COMMON_CONSTRAINTS = rd09.COMMON_CONSTRAINTS
ROOT_DUTY = rd09.ROOT_DUTY
ROOT_CHECK = rd09.ROOT_CHECK

BOUNDARY = {
    "training_eligible": False,
    "production_enabled": False,
    "source_kind": "fixed_template_control",
    "formal_export_allowed": False,
}
DB_BOUNDARY = {
    "training_eligible": False,
    "production_enabled": False,
    "source_kind": "fixed_template_control",
}

TARGET_MANIFESTS = {
    "GO": ROOT / "reports" / "data_factory" / "P1_05_GO_TARGETS_20261229.json",
    "JA": ROOT / "reports" / "data_factory" / "P1_05_JA_TARGETS_20261229.json",
    "PY": ROOT / "reports" / "data_factory" / "P1_05_PY_TARGETS_20261229.json",
    "RS": ROOT / "reports" / "data_factory" / "P1_05_RS_TARGETS_20261229.json",
    "TS": ROOT / "reports" / "data_factory" / "P1_05_TS_TARGETS_20261229.json",
}
TARGET_LANGUAGE_ORDER = ("GO", "JA", "PY", "RS", "TS")
LANGUAGE_PROFILE_KEYS = {
    "GO": "go", "JA": "java", "PY": "python", "RS": "rust", "TS": "typescript",
}
APPROVED_SOURCES_PATH = ROOT / "docs" / "REAL_REPO_APPROVED_SOURCES.md"

PER_TASK_SCHOOL_CALL_LIMIT = 12
DEFAULT_RUN_ID = "exp10-expansion-20261230"
DEFAULT_STORE_ROOT = ROOT / "reports" / "data_factory" / "runs" / DEFAULT_RUN_ID
MAX_CANDIDATE_CHARS = 262_144
DEFAULT_COMMAND_TIMEOUT = 60.0
TOOLCHAIN_TIMEOUT = 12.0

_ATOMICITY_FIELDS = (
    "local_responsibility", "bounded_context",
    "separable_contract", "independently_verifiable",
)
_ATOMICITY_NULL_FIX = (
    "set the analysis child's atomicity.local_responsibility, "
    "atomicity.bounded_context, atomicity.separable_contract, and "
    "atomicity.independently_verifiable to null (JSON null)"
)
_ATOMICITY_FILL_FIX = (
    "fill all four atomicity fields (local_responsibility, bounded_context, "
    "separable_contract, independently_verifiable) with non-empty JSON strings"
)
_ACCEPTANCE_FIX = (
    "give every child exactly one acceptance check with a unique check_id equal to "
    "'check-' + its primary output port; acceptance[].input_ports must be an array "
    "of declared input names (use [] when inputs is []); every dependency edge's "
    "acceptance_check must name the consuming child's own check_id and that check's "
    "input_ports must include the edge's input_port"
)
_FEEDBACK_FIX = (
    "every validator/precheck issue and every revision_feedback finding must name "
    "the exact JSON field and include an executable 'fix:' instruction; do not merely "
    "repeat the raw rejection text"
)
_CONSTRAINT_SET_FIX = (
    "set the child constraints array to exactly the parent constraints: copy every "
    "constraint string verbatim with no additions, deletions, edits, or duplicate entries"
)

FIELD_JSON_TYPES = {
    "proposal": {
        "type": "JSON object",
        "exact_keys": ["children", "assignments"],
        "children": "JSON array of child objects (non-empty)",
        "assignments": "JSON array of assignment objects (non-empty)",
    },
    "child": {
        "type": "JSON object",
        "exact_keys": [
            "node_id", "goal", "scope", "constraints", "inputs", "outputs",
            "dependencies", "obligations", "acceptance", "atomicity",
        ],
        "node_id": "non-empty JSON string",
        "goal": "non-empty JSON string (self-contained local contract, >=20 characters)",
        "scope": "JSON object with exact keys reads: JSON array of JSON strings, writes: JSON array of JSON strings",
        "constraints": "JSON array of JSON strings copied exactly from the parent",
        "inputs": "JSON array of JSON objects {name: non-empty JSON string, kind: non-empty JSON string}",
        "outputs": "JSON array of JSON objects {name: non-empty JSON string, kind: non-empty JSON string} (non-empty)",
        "dependencies": "JSON array of dependency JSON objects; use [] when none",
        "obligations": "JSON array of obligation JSON objects; non-empty",
        "acceptance": "JSON array of acceptance JSON objects; non-empty",
        "atomicity": "JSON object with four fields; each field is a non-empty JSON string "
                     "or JSON null (role=analysis at root MUST use four JSON nulls; "
                     "implement, identity and all analysis leaves MUST use non-empty JSON strings)",
    },
    "port": {"type": "JSON object", "exact_keys": ["name", "kind"],
             "name": "JSON string", "kind": "JSON string"},
    "dependency": {
        "type": "JSON object",
        "exact_keys": [
            "producer_id", "output_port", "input_port", "obligation_id",
            "acceptance_check", "purpose",
        ],
        "producer_id": "non-empty JSON string (child node_id)",
        "output_port": "non-empty JSON string (producer output name)",
        "input_port": "non-empty JSON string (consumer declared input name)",
        "obligation_id": "non-empty JSON string (assigned parent obligation, root: root-duty)",
        "acceptance_check": "non-empty JSON string (the consumer child's own check_id)",
        "purpose": "non-empty JSON string",
    },
    "obligation": {
        "type": "JSON object",
        "exact_keys": ["obligation_id", "requirement", "checks"],
        "obligation_id": "non-empty JSON string",
        "requirement": "non-empty JSON string",
        "checks": "JSON array of non-empty JSON strings, subset of that child's acceptance check_ids",
    },
    "acceptance": {
        "type": "JSON object",
        "exact_keys": ["check_id", "method", "input_ports"],
        "check_id": "non-empty JSON string, unique per child, exactly 'check-' + primary output port",
        "method": "non-empty JSON string",
        "input_ports": "JSON array of JSON strings; ONLY names declared in that child's inputs[]; "
                       "use [] when inputs is [] and never put output port names here",
    },
    "assignment": {
        "type": "JSON object",
        "exact_keys": ["obligation_id", "mode", "children"],
        "obligation_id": "non-empty JSON string matching a parent obligation",
        "mode": "JSON string enum 'AND' or 'OR', copied exactly from the parent obligation",
        "children": "JSON array of JSON strings containing every child node_id",
    },
    "atomicity": {
        "type": "JSON object",
        "exact_keys": list(_ATOMICITY_FIELDS),
        "local_responsibility": "non-empty JSON string or JSON null",
        "bounded_context": "non-empty JSON string or JSON null",
        "separable_contract": "non-empty JSON string or JSON null",
        "independently_verifiable": "non-empty JSON string or JSON null",
        "rule": "role=analysis at root: all four JSON null; role=implement, role=identity "
                "and analysis leaves: all four non-empty JSON strings",
    },
}

ACCEPTANCE_COVERAGE_RULE = (
    "Acceptance coverage: each child has exactly one acceptance check whose unique check_id is "
    "'check-' + its primary output port; the child's local obligations[].checks must be subsets "
    "of those check IDs and must cover every local obligation; acceptance[].input_ports must be "
    "a subset of that same child's declared inputs[] (use [] when inputs is []); every dependency "
    "edge must name the consuming child's own acceptance check and include the edge input_port "
    "in that check's input_ports. " + _ACCEPTANCE_FIX
)
FEEDBACK_FIX_RULE = (
    "Field-level feedback: every precheck issue, validator rejection and revision_feedback "
    "finding must name the exact field path and include a concrete 'fix:' instruction. "
    + _FEEDBACK_FIX
)
ATOMICITY_RULE = (
    "Atomicity JSON types: role=analysis at root is non-atomic and MUST set all four "
    "atomicity fields (local_responsibility, bounded_context, separable_contract, "
    "independently_verifiable) to JSON null; role=implement, role=identity and every "
    "recursive analysis leaf MUST set all four fields to non-empty JSON strings. "
    + _ATOMICITY_NULL_FIX + ". " + _ATOMICITY_FILL_FIX + "."
)

_L1_SYSTEM_SUFFIX = (
    " Field-filling contract (mandatory): "
    + ATOMICITY_RULE + " "
    + ACCEPTANCE_COVERAGE_RULE + " "
    + " JSON types are exact: children and assignments are JSON arrays; scope, inputs, "
    "outputs, constraints, dependencies, obligations and acceptance are JSON arrays; "
    "every port, dependency, obligation, acceptance and assignment is a JSON object "
    "with the exact keys and value types listed in required_structure.field_json_types. "
    "Never send a scalar where an object/array is required, never omit required keys, "
    "and never add extra keys. "
    + FEEDBACK_FIX_RULE
)
ROLE_SYSTEM_PROMPTS["L1"] = ROLE_SYSTEM_PROMPTS["L1"] + _L1_SYSTEM_SUFFIX


class ExpansionError(Rd09Error):
    """Base error for EXP-10 isolated runner failures."""


class ExpansionConfigurationError(ExpansionError):
    """Missing or invalid local configuration/toolchain."""


class ExpansionToolchainError(ExpansionError):
    """A required language toolchain is unavailable or has the wrong version."""


class ExpansionCallBudgetExhausted(ExpansionError):
    """A per-task or run-level school call budget was exhausted."""


@dataclass(frozen=True)
class TargetRecord:
    target_id: str
    language_key: str
    language: str
    repo: str
    commit: str
    paths: tuple[str, ...]
    symbols: tuple[str, ...]
    priority: int
    raw: Mapping[str, Any]
    manifest_path: str

    def summary(self) -> dict:
        return {
            "target_id": self.target_id,
            "language": self.language,
            "repo": self.repo,
            "commit": self.commit,
            "paths": list(self.paths),
            "symbols": list(self.symbols),
            "priority": self.priority,
            "manifest": self.manifest_path,
            "manifest_entry_digest": digest(self.raw),
            "training_eligible": False,
            "production_enabled": False,
        }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_approved_sources_text() -> str:
    try:
        return APPROVED_SOURCES_PATH.read_text(encoding="utf-8")
    except OSError as error:
        raise ExpansionConfigurationError(f"cannot read approved sources file: {error}") from None


def _first_paths(entry: Mapping[str, Any]) -> tuple[str, ...]:
    values: list[str] = []
    for key in ("file", "path"):
        value = entry.get(key)
        if isinstance(value, str) and value and value not in values:
            values.append(value)
    for location in entry.get("source_locations") or ():
        if isinstance(location, Mapping):
            path = location.get("path")
            if isinstance(path, str) and path and path not in values:
                values.append(path)
    return tuple(values)


def _first_symbols(entry: Mapping[str, Any]) -> tuple[str, ...]:
    values: list[str] = []
    for key in ("symbol", "function", "name", "class_symbol", "locator"):
        value = entry.get(key)
        if isinstance(value, str) and value and value not in values:
            values.append(value)
    for location in entry.get("source_locations") or ():
        if isinstance(location, Mapping):
            symbol = location.get("symbol")
            if isinstance(symbol, str) and symbol and symbol not in values:
                values.append(symbol)
    return tuple(values)


def load_target_records() -> list[TargetRecord]:
    """Read the first two targets per language from the five P1-05 manifests."""
    approved_text = load_approved_sources_text()
    records: list[TargetRecord] = []
    for language_key in TARGET_LANGUAGE_ORDER:
        manifest = TARGET_MANIFESTS[language_key]
        data = _read_json(manifest)
        if not isinstance(data, Mapping):
            raise ExpansionConfigurationError(f"target manifest is not an object: {manifest}")
        targets = data.get("targets")
        if not isinstance(targets, list) or len(targets) < 2:
            raise ExpansionConfigurationError(f"target manifest needs at least two targets: {manifest}")
        language = str(data.get("language") or language_key)
        for priority, entry in enumerate(targets[:2], 1):
            if not isinstance(entry, Mapping):
                raise ExpansionConfigurationError(f"invalid target entry in {manifest}")
            target_id = entry.get("id")
            repo = entry.get("repo")
            commit = entry.get("commit") or entry.get("snapshot_commit")
            if not all(isinstance(value, str) and value for value in (target_id, repo, commit)):
                raise ExpansionConfigurationError(f"target missing id/repo/commit in {manifest}")
            if entry.get("training_eligible") is True or data.get("training_eligible") is True:
                raise ExpansionConfigurationError(
                    f"target manifest marks training eligibility true: {target_id}"
                )
            if repo not in approved_text:
                raise ExpansionConfigurationError(f"repo not found in approved sources: {repo}")
            records.append(TargetRecord(
                target_id=target_id,
                language_key=language_key,
                language=language,
                repo=repo,
                commit=commit,
                paths=_first_paths(entry),
                symbols=_first_symbols(entry),
                priority=priority,
                raw=copy.deepcopy(dict(entry)),
                manifest_path=str(manifest.relative_to(ROOT)),
            ))
    if len(records) != 10:
        raise ExpansionConfigurationError(f"expected 10 targets, got {len(records)}")
    return records


# ---------------------------------------------------------------------------
# Toolchain discovery and isolation
# ---------------------------------------------------------------------------

def _run_command(
    argv: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float = TOOLCHAIN_TIMEOUT,
    input_text: str | None = None,
) -> dict:
    try:
        completed = subprocess.run(
            list(argv),
            cwd=str(cwd) if cwd is not None else None,
            env=dict(env) if env is not None else None,
            input=input_text,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return {
            "exit_code": None,
            "stdout": "",
            "stderr": f"{type(error).__name__}: {error}",
            "error": type(error).__name__,
        }
    return {
        "exit_code": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "error": None,
    }


def _unique_paths(values: Sequence[str | Path | None]) -> list[str]:
    result: list[str] = []
    for value in values:
        if not value:
            continue
        text = str(value)
        if text not in result:
            result.append(text)
    return result


def _executable(path_like: str | Path | None) -> str | None:
    if not path_like:
        return None
    path = Path(path_like).expanduser()
    if path.is_file() and os.access(path, os.X_OK):
        return str(path)
    found = shutil.which(str(path_like))
    return found


def _home_bin_candidates(name: str) -> list[str | None]:
    home = Path.home()
    values: list[str | None] = []
    env_homes = [os.environ.get("NVM_BIN"), os.environ.get("NODE_HOME")]
    for value in env_homes:
        if value:
            values.append(str(Path(value) / name))
    nvm_dir = os.environ.get("NVM_DIR")
    roots = []
    if nvm_dir:
        roots.append(Path(nvm_dir) / "versions" / "node")
    roots.append(home / ".nvm" / "versions" / "node")
    for root in roots:
        try:
            versions = sorted(root.glob("*/bin"), reverse=True)
        except OSError:
            versions = []
        for directory in versions:
            values.append(str(directory / name))
    return values


def _probe_version_output(binary: str, args: Sequence[str], *, env: Mapping[str, str] | None = None) -> dict:
    result = _run_command([binary, *args], env=env, timeout=TOOLCHAIN_TIMEOUT)
    text = (result.get("stdout") or "") + "\n" + (result.get("stderr") or "")
    return {"result": result, "text": text.strip()}


@dataclass(frozen=True)
class ToolchainInfo:
    language: str
    requirement: str
    status: str
    binary: str | None
    version: str | None
    reasons: tuple[str, ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        value = {
            "language": self.language,
            "requirement": self.requirement,
            "status": self.status,
            "binary": self.binary,
            "version": self.version,
            "reasons": list(self.reasons),
            "training_eligible": False,
            "production_enabled": False,
        }
        value.update(dict(self.extra))
        return value


@dataclass
class ToolchainConfig:
    go_binary: str | None = None
    javac_binary: str | None = None
    java_binary: str | None = None
    node_binary: str | None = None
    tsc_binary: str | None = None
    rustc_binary: str | None = None
    python_binary: str | None = None


class ToolchainRegistry:
    """Version-checked local toolchain discovery for the five target languages."""

    def __init__(self, config: ToolchainConfig | None = None):
        self.config = config or ToolchainConfig()
        self._cache: dict[str, ToolchainInfo] = {}

    def _probe_go(self) -> ToolchainInfo:
        candidates = _unique_paths([
            _executable(self.config.go_binary),
            _executable(shutil.which("go")),
            _executable(Path.home() / ".local" / "go" / "bin" / "go"),
            _executable(Path.home() / "go" / "bin" / "go"),
            _executable("/usr/local/go/bin/go"),
            _executable("/usr/bin/go"),
        ])
        tried = []
        for binary in candidates:
            probe = _probe_version_output(binary, ("version",))
            text = probe["text"]
            match = re.search(r"go version go(\d+)\.(\d+)(?:\.(\d+))?", text)
            version = match.group(0).split("go version ")[-1] if match else None
            tried.append({"binary": binary, "version": version, "exit_code": probe["result"]["exit_code"]})
            if match and match.group(1) == "1" and match.group(2) == "26":
                return ToolchainInfo(
                    "go", "go1.26", "READY", binary, version,
                    extra={"provenance": tried},
                )
        return ToolchainInfo(
            "go", "go1.26", "BLOCKED", None, None,
            reasons=("no go1.26 binary found",), extra={"provenance": tried},
        )

    def _probe_java(self) -> ToolchainInfo:
        javac_candidates = _unique_paths([
            _executable(self.config.javac_binary),
            _executable(shutil.which("javac")),
            _executable(Path(os.environ.get("JAVA_HOME", "")) / "bin" / "javac") if os.environ.get("JAVA_HOME") else None,
            _executable("/usr/bin/javac"),
            _executable("/usr/local/bin/javac"),
        ])
        java_explicit = _executable(self.config.java_binary)
        tried = []
        for javac in javac_candidates:
            probe = _probe_version_output(javac, ("-version",))
            match = re.search(r"javac\s+(\d+)(?:\.(\d+))?", probe["text"])
            full_match = re.search(r"javac\s+(\d+(?:\.\d+)+)", probe["text"])
            if not match or match.group(1) != "21":
                tried.append({"binary": javac, "version": probe["text"], "exit_code": probe["result"]["exit_code"]})
                continue
            siblings = [str(Path(javac).with_name("java"))]
            java_candidates = _unique_paths([
                java_explicit,
                *siblings,
                _executable(shutil.which("java")),
                _executable("/usr/bin/java"),
                _executable("/usr/local/bin/java"),
            ])
            for java in java_candidates:
                jprobe = _probe_version_output(java, ("-version",))
                jmatch = re.search(r'version\s+"?(\d+)(?:\.(\d+))?', jprobe["text"])
                jfull = re.search(r'version\s+"?(\d+(?:\.\d+)+)', jprobe["text"])
                tried.append({"binary": java, "version": jprobe["text"], "exit_code": jprobe["result"]["exit_code"]})
                if jmatch and jmatch.group(1) == "21":
                    version = "javac " + (full_match.group(1) if full_match else match.group(0).split()[-1])
                    java_version = "java " + (jfull.group(1) if jfull else jmatch.group(0).split()[-1])
                    return ToolchainInfo(
                        "java", "javac21", "READY", javac, version,
                        extra={"java_binary": java, "java_version": java_version, "provenance": tried},
                    )
        return ToolchainInfo(
            "java", "javac21", "BLOCKED", None, None,
            reasons=("no javac21 + java21 pair found",), extra={"provenance": tried},
        )

    def _probe_typescript(self) -> ToolchainInfo:
        node_candidates = _unique_paths([
            _executable(self.config.node_binary),
            _executable(shutil.which("node")),
            *_home_bin_candidates("node"),
            _executable("/usr/local/bin/node"),
            _executable("/usr/bin/node"),
        ])
        node_22: list[tuple[str, str]] = []
        node_tried = []
        for node in node_candidates:
            probe = _probe_version_output(node, ("--version",))
            match = re.search(r"v(\d+)\.(\d+)\.(\d+)", probe["text"])
            version = match.group(0) if match else None
            node_tried.append({"binary": node, "version": version, "exit_code": probe["result"]["exit_code"]})
            if match and match.group(1) == "22":
                node_22.append((node, version))
        if not node_22:
            return ToolchainInfo(
                "typescript", "node22+tsc5.9", "BLOCKED", None, None,
                reasons=("no node22 binary found",), extra={"node_provenance": node_tried},
            )
        tsc_candidates: list[str | None] = [
            _executable(self.config.tsc_binary),
            _executable(shutil.which("tsc")),
        ]
        for node, _ in node_22:
            node_path = Path(node)
            tsc_candidates.extend([
                node_path.with_name("tsc"),
                node_path.parents[1] / "lib" / "node_modules" / "typescript" / "bin" / "tsc",
            ])
        tsc_tried = []
        for node, node_version in node_22:
            for candidate in _unique_paths(tsc_candidates):
                # The candidate may be a symlink/JS entry; execute through the node22 binary.
                tsc_script = Path(candidate).resolve()
                if not tsc_script.is_file():
                    continue
                probe = _run_command([node, str(tsc_script), "--version"], timeout=TOOLCHAIN_TIMEOUT)
                text = ((probe.get("stdout") or "") + "\n" + (probe.get("stderr") or "")).strip()
                match = re.search(r"Version\s+(\d+)\.(\d+)\.(\d+)", text)
                version = match.group(0) if match else None
                tsc_tried.append({
                    "node": node, "node_version": node_version, "tsc": str(tsc_script),
                    "version": version, "exit_code": probe.get("exit_code"),
                })
                if match and match.group(1) == "5" and match.group(2) == "9" and probe.get("exit_code") == 0:
                    return ToolchainInfo(
                        "typescript", "node22+tsc5.9", "READY", node, node_version,
                        extra={
                            "tsc_binary": str(tsc_script),
                            "tsc_version": version,
                            "provenance": {"node": node_tried, "tsc": tsc_tried},
                        },
                    )
        return ToolchainInfo(
            "typescript", "node22+tsc5.9", "BLOCKED", None, None,
            reasons=("no tsc5.9 executable found for node22",),
            extra={"node_provenance": node_tried, "tsc_provenance": tsc_tried},
        )

    def _probe_rust(self) -> ToolchainInfo:
        candidates = _unique_paths([
            _executable(self.config.rustc_binary),
            _executable(shutil.which("rustc")),
            _executable(Path.home() / ".cargo" / "bin" / "rustc"),
            _executable("/usr/bin/rustc"),
            _executable("/usr/local/bin/rustc"),
        ])
        tried = []
        for binary in candidates:
            probe = _probe_version_output(binary, ("--version",))
            match = re.search(r"rustc\s+(\d+)\.(\d+)(?:\.(\d+))?", probe["text"])
            version = match.group(0).replace("rustc ", "") if match else None
            tried.append({"binary": binary, "version": version, "exit_code": probe["result"]["exit_code"]})
            if match and match.group(1) == "1" and match.group(2) == "75":
                return ToolchainInfo("rust", "rustc1.75", "READY", binary, version, extra={"provenance": tried})
        return ToolchainInfo(
            "rust", "rustc1.75", "BLOCKED", None, None,
            reasons=("no rustc1.75 binary found",), extra={"provenance": tried},
        )

    def _probe_python(self) -> ToolchainInfo:
        candidates = _unique_paths([
            _executable(self.config.python_binary),
            _executable(sys.executable),
            _executable(shutil.which("python3")),
        ])
        tried = []
        for binary in candidates:
            probe = _probe_version_output(
                binary, ("-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"),
            )
            match = re.search(r"(\d+)\.(\d+)\.(\d+)", probe["text"])
            version = match.group(0) if match else None
            tried.append({"binary": binary, "version": version, "exit_code": probe["result"]["exit_code"]})
            if match and int(match.group(1)) == 3:
                return ToolchainInfo("python", "python3", "READY", binary, version, extra={"provenance": tried})
        return ToolchainInfo(
            "python", "python3", "BLOCKED", None, None,
            reasons=("no python3 binary found",), extra={"provenance": tried},
        )

    def get(self, language: str) -> ToolchainInfo:
        key = language.lower()
        if key not in self._cache:
            probes = {
                "go": self._probe_go,
                "java": self._probe_java,
                "typescript": self._probe_typescript,
                "rust": self._probe_rust,
                "python": self._probe_python,
            }
            if key not in probes:
                raise ExpansionConfigurationError(f"unknown language toolchain: {language}")
            self._cache[key] = probes[key]()
        return self._cache[key]

    def require(self, language: str) -> ToolchainInfo:
        info = self.get(language)
        if info.status != "READY":
            raise ExpansionToolchainError(
                f"{info.requirement} unavailable: {'; '.join(info.reasons)}",
                detail=info.to_dict(),
            )
        return info

    def probe_all(self) -> dict:
        keys = ("go", "java", "typescript", "rust", "python")
        items = {key: self.get(key).to_dict() for key in keys}
        return {
            "status": "READY" if all(item["status"] == "READY" for item in items.values()) else "BLOCKED",
            "toolchains": items,
            **BOUNDARY,
        }


# ---------------------------------------------------------------------------
# Candidate handling shared by language validators
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(
    r"^\s*```[A-Za-z0-9_+.-]*[ \t]*\r?\n(.*?)\r?\n?[ \t]*```\s*$",
    re.S,
)
_TS_SEGMENT_START = re.compile(r"^===SEGMENT ([A-Za-z0-9_$.-]+)===$")
_TS_SEGMENT_END = re.compile(r"^===END_SEGMENT ([A-Za-z0-9_$.-]+)===$")


def _strip_fence(text: str) -> str:
    value = text.strip("\r\n")
    match = _FENCE_RE.match(value)
    return match.group(1).strip("\r\n") if match else value


def _parse_segments(content: str, expected: Sequence[str]) -> tuple[dict[str, str] | None, str | None]:
    text = _strip_fence(content)
    lines = text.splitlines()
    segments: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for index, line in enumerate(lines, 1):
        stripped = line.strip()
        start = _TS_SEGMENT_START.match(stripped)
        if start:
            if current is not None:
                return None, f"nested segment at line {index}"
            name = start.group(1)
            if name not in expected:
                return None, f"unexpected segment {name!r}"
            if name in segments:
                return None, f"duplicate segment {name!r}"
            current = name
            buffer = []
            continue
        end = _TS_SEGMENT_END.match(stripped)
        if end:
            if current is None:
                return None, f"unexpected END_SEGMENT at line {index}"
            if end.group(1) != current:
                return None, f"END_SEGMENT {end.group(1)!r} does not close {current!r}"
            body = "\n".join(buffer).strip("\r\n")
            if not body.strip():
                return None, f"segment {current!r} is empty"
            segments[current] = body
            current = None
            buffer = []
            continue
        if stripped == "===END===":
            return None, f"unexpected ===END=== at line {index}; close each segment with ===END_SEGMENT <name>==="
        if current is None:
            if stripped:
                return None, f"text outside segment blocks at line {index}"
        else:
            buffer.append(line)
    if current is not None:
        return None, f"segment {current!r} is not closed"
    missing = [name for name in expected if name not in segments]
    if missing:
        return None, f"missing segments: {missing}"
    return segments, None


def _candidate_limit(content: str) -> str | None:
    if not isinstance(content, str) or not content.strip():
        return "candidate content is empty"
    if len(content) > MAX_CANDIDATE_CHARS:
        return f"candidate content exceeds {MAX_CANDIDATE_CHARS} characters"
    try:
        content.encode("utf-8")
    except UnicodeEncodeError:
        return "candidate content contains a surrogate that cannot be written as UTF-8 source"
    return None


def _validation_result(
    *,
    passed: int,
    total: int,
    failures: Sequence[Mapping[str, Any]],
    checks: Mapping[str, bool],
    toolchain: Mapping[str, Any],
    compile_result: Mapping[str, Any],
    extra: Mapping[str, Any] | None = None,
) -> dict:
    ok = total > 0 and passed == total and not failures and compile_result.get("status") == "PASS"
    result = {
        "verdict": "PASS" if ok else "FAIL",
        "passed": int(passed),
        "total": int(total),
        "checks": {str(name): bool(ok_value) for name, ok_value in checks.items()},
        "failures": [dict(item) for item in failures],
        "toolchain": dict(toolchain),
        "compile": dict(compile_result),
        **BOUNDARY,
    }
    if extra:
        result.update(dict(extra))
    return result


def _short_output(text: str, limit: int = 2000) -> str:
    value = (text or "").strip()
    return value if len(value) <= limit else value[:limit] + "…"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# Language validators (each compiles/runs the candidate with the real local
# language toolchain in an isolated temporary directory).
# ---------------------------------------------------------------------------

_GO_STUB = r'''package cobra

type PositionalArgs func(cmd *Command, args []string) error

type Command struct {
	Use       string
	Args      PositionalArgs
	ValidArgs []string
}

func (c *Command) HasSubCommands() bool { return false }
func (c *Command) HasParent() bool      { return false }
func (c *Command) CommandPath() string  { return c.Use }
func (c *Command) findSuggestions(string) string { return "" }
func stringInSlice(a string, list []string) bool {
	for _, b := range list {
		if b == a {
			return true
		}
	}
	return false
}
'''


def _go_import_block(code: str) -> str:
    packages = []
    for package in ("fmt", "errors", "strings", "strconv", "math"):
        if re.search(rf"\b{re.escape(package)}\.", code):
            packages.append(package)
    if not packages:
        return ""
    if len(packages) == 1:
        return f'import "{packages[0]}"\n\n'
    return "import (\n" + "".join(f'\t"{item}"\n' for item in packages) + ")\n\n"


class _LanguageValidator:
    language_key = ""

    def __init__(self, toolchains: ToolchainRegistry):
        self.toolchains = toolchains

    def validate(self, spec: "ExpansionTaskSpec", content: str, *, public_only: bool) -> dict:
        raise NotImplementedError


class GoValidator(_LanguageValidator):
    language_key = "go"

    @staticmethod
    def _go_string(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)

    @staticmethod
    def _go_list(values: Sequence[str]) -> str:
        return "[]string{" + ", ".join(json.dumps(v, ensure_ascii=False) for v in values) + "}"

    @staticmethod
    def _test_name(name: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name)
        return "TestCase_" + cleaned

    def validate(self, spec: "ExpansionTaskSpec", content: str, *, public_only: bool) -> dict:
        toolchain = self.toolchains.require("go")
        limit_error = _candidate_limit(content)
        cases = list(spec.public_cases) + ([] if public_only else list(spec.hidden_cases))
        if limit_error:
            return _validation_result(
                passed=0, total=len(cases), failures=[{"name": "candidate", "detail": limit_error}],
                checks={}, toolchain=toolchain.to_dict(),
                compile_result={"status": "FAIL", "reason": limit_error},
            )
        code = _strip_fence(content)
        fn = spec.code_function_name
        with tempfile.TemporaryDirectory(prefix="exp10-go-") as directory:
            root = Path(directory)
            _write_text(root / "go.mod", "module exp10target\n\ngo 1.26.0\n")
            _write_text(root / "stub.go", _GO_STUB)
            target_source = "package cobra\n\n" + _go_import_block(code) + code.strip() + "\n"
            _write_text(root / "target.go", target_source)
            test_lines = [
                'package cobra\n\nimport (\n\t"strings"\n\t"testing"\n)\n',
                "func runArgs(fn PositionalArgs, args ...string) error { return fn(&Command{Use: \"c\"}, args) }\n",
            ]
            case_names: dict[str, str] = {}
            for index, case in enumerate(cases):
                test_name = self._test_name(f"{index}_{case['name']}")
                case_names[test_name] = str(case["name"])
                n = int(case["n"])
                args = self._go_list(case["args"])
                expect_error = bool(case.get("expect_error"))
                test_lines.append(f"func {test_name}(t *testing.T) {{")
                test_lines.append(f"\terr := runArgs({fn}({n}), {args}...)")
                if expect_error:
                    test_lines.append('\tif err == nil { t.Fatal("expected an error, got nil") }')
                    for number in case.get("error_numbers", ()):  # numeric substrings in error text
                        test_lines.append(
                            f'\tif !strings.Contains(err.Error(), {json.dumps(str(number))}) {{ '
                            f't.Fatalf("error %q does not contain %s", err.Error(), {json.dumps(str(number))}) }}'
                        )
                    if case.get("error_nonempty"):
                        test_lines.append('\tif strings.TrimSpace(err.Error()) == "" { t.Fatal("error message is empty") }')
                else:
                    test_lines.append('\tif err != nil { t.Fatalf("expected nil, got %v", err) }')
                test_lines.append("}\n")
            _write_text(root / "target_test.go", "\n".join(test_lines))
            env = dict(os.environ)
            env.update({
                "GOENV": "off",
                "GOTOOLCHAIN": "local",
                "GOPROXY": "off",
                "GOSUMDB": "off",
                "CGO_ENABLED": "0",
                "GOCACHE": str(Path(tempfile.gettempdir()) / "exp10-go-build-cache"),
                "GOPATH": str(root / "gopath"),
                "GOMODCACHE": str(root / "gomodcache"),
                "HOME": str(root),
            })
            command = [toolchain.binary, "test", "-json", "-count=1", "./..."]
            run = _run_command(command, cwd=root, env=env, timeout=DEFAULT_COMMAND_TIMEOUT)
            test_results: dict[str, str] = {}
            test_output: list[str] = []
            for line in (run.get("stdout") or "").splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    test_output.append(line)
                    continue
                if isinstance(event, dict) and event.get("Test"):
                    action = event.get("Action")
                    if action in ("pass", "fail"):
                        test_results[str(event["Test"])] = "PASS" if action == "pass" else "FAIL"
                if isinstance(event, dict) and event.get("Output"):
                    test_output.append(str(event["Output"]))
            compile_ok = run.get("exit_code") == 0 or bool(test_results)
            checks: dict[str, bool] = {}
            failures: list[dict] = []
            passed = 0
            for test_name, case_name in case_names.items():
                ok = test_results.get(test_name) == "PASS"
                checks[case_name] = ok
                if ok:
                    passed += 1
                else:
                    detail = test_results.get(test_name, "test did not run")
                    failures.append({"name": case_name, "detail": detail})
            compile_result = {
                "status": "PASS" if compile_ok else "FAIL",
                "exit_code": run.get("exit_code"),
                "stderr": _short_output(run.get("stderr") or ""),
                "stdout": _short_output("\n".join(test_output)),
            }
            toolchain_data = toolchain.to_dict()
            toolchain_data["command"] = [toolchain.binary, "test", "-json", "-count=1", "./..."]
            return _validation_result(
                passed=passed, total=len(cases), failures=failures, checks=checks,
                toolchain=toolchain_data, compile_result=compile_result,
            )


def _java_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def _java_checks_for_case(case: Mapping[str, Any]) -> str:
    """Render one structured Java check as a self-contained block of Java code."""
    name = str(case["name"])
    kind = str(case["kind"])
    label = _java_string(name)
    lines: list[str] = ["{"]
    if kind == "numeric":
        value = _java_string(case["value"])
        lines += [
            f"LazilyParsedNumber n = new LazilyParsedNumber({value});",
            f"check({label} + \":int\", n.intValue() == {int(case['int'])}, \"intValue=\" + n.intValue());",
            f"check({label} + \":long\", n.longValue() == {int(case['long'])}L, \"longValue=\" + n.longValue());",
            f"check({label} + \":double\", n.doubleValue() == {float(case['double'])!r}d, \"doubleValue=\" + n.doubleValue());",
            f"check({label} + \":text\", {value}.equals(n.toString()), \"toString=\" + n.toString());",
        ]
    elif kind == "equals":
        left, right = _java_string(case["left"]), _java_string(case["right"])
        expected = "true" if case["expected"] else "false"
        lines += [
            f"LazilyParsedNumber a = new LazilyParsedNumber({left});",
            f"LazilyParsedNumber b = new LazilyParsedNumber({right});",
            f"check({label}, a.equals(b) == {expected}, \"equals mismatch\");",
            f"check({label} + \":hash\", (a.hashCode() == b.hashCode()) == {expected}, \"hash mismatch\");",
            f"check({label} + \":other\", !a.equals({left}), \"equals other type\");",
        ]
    elif kind == "order":
        values = ", ".join(f"new LazilyParsedNumber({_java_string(v)})" for v in case["values"])
        expected_text = "[" + ", ".join(str(v) for v in case["expected"]) + "]"
        lines += [
            f"java.util.List<LazilyParsedNumber> xs = new java.util.ArrayList<>(java.util.Arrays.asList({values}));",
            "java.util.Collections.sort(xs);",
            f"check({label}, xs.toString().equals({_java_string(expected_text)}), \"order=\" + xs);",
        ]
    elif kind == "serialization":
        value = _java_string(case["value"])
        expected = _java_string(case["expected"])
        lines += [
            "java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();",
            f"try (java.io.ObjectOutputStream oos = new java.io.ObjectOutputStream(out)) {{ oos.writeObject(new LazilyParsedNumber({value})); }}",
            "try (java.io.ObjectInputStream ois = new java.io.ObjectInputStream(new java.io.ByteArrayInputStream(out.toByteArray()))) {",
            f"  Object obj = ois.readObject(); check({label}, new java.math.BigDecimal({expected}).equals(obj), \"deserialized=\" + obj);",
            "}",
        ]
    elif kind == "int_value":
        value = _java_string(case["value"])
        lines += [
            f"LazilyParsedNumber n = new LazilyParsedNumber({value});",
            f"check({label}, n.intValue() == {int(case['expected'])}, \"intValue=\" + n.intValue());",
        ]
    elif kind == "long_value":
        value = _java_string(case["value"])
        lines += [
            f"LazilyParsedNumber n = new LazilyParsedNumber({value});",
            f"check({label}, n.longValue() == {int(case['expected'])}L, \"longValue=\" + n.longValue());",
        ]
    elif kind == "big_decimal_fallback":
        digits = int(case["digits"])
        scale_value = _java_string(case["scale_value"])
        lines += [
            f"String digits = ones({digits});",
            f"check({label} + \":digits\", new LazilyParsedNumber(digits).intValue() == new java.math.BigDecimal(digits).intValue(), \"digits fallback\");",
            f"check({label} + \":scale\", new LazilyParsedNumber({scale_value}).intValue() == new java.math.BigDecimal({scale_value}).intValue(), \"scale fallback\");",
        ]
    elif kind == "throws_int" or kind == "throws_long":
        method = "intValue" if kind == "throws_int" else "longValue"
        if "digits" in case:
            value_expr = f"ones({int(case['digits'])})"
        else:
            value_expr = _java_string(case["value"])
        lines += [
            f"expectThrows({label}, NumberFormatException.class, () -> new LazilyParsedNumber({value_expr}).{method}());",
        ]
    elif kind == "flag":
        lines += [
            "LazilyParsedNumber plain = new LazilyParsedNumber(\"42\");",
            "LazilyParsedNumber flagged = new LazilyParsedNumber(\"42\", true);",
            f"check({label} + \":default\", !plain.isGuaranteedValidJsonNumber(), \"default flag\");",
            f"check({label} + \":true\", flagged.isGuaranteedValidJsonNumber(), \"true flag\");",
        ]
    elif kind == "float_double":
        value = _java_string(case["value"])
        lines += [
            f"LazilyParsedNumber n = new LazilyParsedNumber({value});",
            f"check({label} + \":float\", n.floatValue() == {float(case['float'])!r}f, \"float=\" + n.floatValue());",
            f"check({label} + \":double\", n.doubleValue() == {float(case['double'])!r}d, \"double=\" + n.doubleValue());",
        ]
    elif kind == "decimal":
        value = _java_string(case["value"])
        lines += [
            f"check({label}, NumberLimits.parseBigDecimal({value}).equals(new java.math.BigDecimal({value})), \"parseBigDecimal\");",
        ]
    elif kind == "bigint":
        value = _java_string(case["value"])
        lines += [
            f"check({label}, NumberLimits.parseBigInteger({value}).equals(new java.math.BigInteger({value})), \"parseBigInteger\");",
        ]
    elif kind == "decimal_digits_scale":
        digits = int(case["digits"])
        lines += [
            f"String s = ones({digits});",
            f"check({label}, NumberLimits.parseBigDecimal(s).scale() == {int(case['expected_scale'])}, \"scale\");",
        ]
    elif kind == "bigint_digits":
        digits = int(case["digits"])
        lines += [
            f"String s = ones({digits});",
            f"check({label}, NumberLimits.parseBigInteger(s).bitLength() > 0, \"bitLength\");",
        ]
    elif kind == "decimal_scale":
        values = [case["value"]] if "value" in case else list(case["values"])
        for index, value in enumerate(values):
            expected_scale = int(case["expected_scales"][index]) if "expected_scales" in case else int(case["expected_scale"])
            lines.append(
                f"check({label} + \":{index}\", NumberLimits.parseBigDecimal({_java_string(value)}).scale() == {expected_scale}, \"scale\");"
            )
    elif kind in ("throws_decimal_digits", "throws_bigint_digits"):
        digits = int(case["digits"])
        method = "parseBigDecimal" if kind == "throws_decimal_digits" else "parseBigInteger"
        lines += [
            f"String s = ones({digits});",
            f"expectThrows({label}, NumberFormatException.class, () -> NumberLimits.{method}(s));",
        ]
    elif kind == "throws_decimal_message":
        values = [case["value"]] if "value" in case else list(case["values"])
        for index, value in enumerate(values):
            prefix = case.get("message_prefix")
            exact = case.get("expected_messages", [case.get("message")] * len(values))[index]
            lines.append("try {")
            lines.append(f"  NumberLimits.parseBigDecimal({_java_string(value)});")
            lines.append(f"  check({label} + \":{index}\", false, \"expected NumberFormatException\");")
            lines.append("} catch (NumberFormatException e) {")
            if exact is not None:
                lines.append(f"  check({label} + \":{index}\", {_java_string(exact)}.equals(e.getMessage()), \"message=\" + e.getMessage());")
            else:
                lines.append(f"  check({label} + \":{index}\", e.getMessage() != null && e.getMessage().startsWith({_java_string(prefix)}), \"prefix=\" + e.getMessage());")
            lines.append("}")
    elif kind in ("throws_decimal", "throws_bigint"):
        method = "parseBigDecimal" if kind == "throws_decimal" else "parseBigInteger"
        lines += [
            f"expectThrows({label}, NumberFormatException.class, () -> NumberLimits.{method}({_java_string(case['value'])}));",
        ]
    else:
        lines.append(f"check({label}, false, \"unsupported Java case kind\");")
    lines.append("}")
    return "\n".join(lines)


_JAVA_SUPPORT_NUMBER_LIMITS = r'''package com.google.gson.internal;

import java.math.BigDecimal;
import java.math.BigInteger;

public final class NumberLimits {
  private NumberLimits() {}

  private static final int MAX_NUMBER_STRING_LENGTH = 10_000;

  private static void checkNumberStringLength(String s) {
    if (s.length() > MAX_NUMBER_STRING_LENGTH) {
      throw new NumberFormatException("Number string too large: " + s.substring(0, 30) + "...");
    }
  }

  public static BigDecimal parseBigDecimal(String s) throws NumberFormatException {
    checkNumberStringLength(s);
    BigDecimal decimal = new BigDecimal(s);
    if (Math.abs((long) decimal.scale()) >= 10_000) {
      throw new NumberFormatException("Number has unsupported scale: " + s);
    }
    return decimal;
  }

  public static BigInteger parseBigInteger(String s) throws NumberFormatException {
    checkNumberStringLength(s);
    return new BigInteger(s);
  }
}
'''

_JAVA_HARNESS = r'''package com.google.gson.internal;

public final class ExpansionHarness {
  static int passed = 0;
  static int failed = 0;

  interface ThrowingRunnable { void run() throws Exception; }

  static void check(String name, boolean ok, String detail) {
    if (ok) { passed++; System.out.println("PASS " + name); }
    else { failed++; System.out.println("FAIL " + name + " " + detail.replace('\n', ' ')); }
  }

  static String ones(int count) {
    StringBuilder builder = new StringBuilder(count);
    for (int i = 0; i < count; i++) builder.append('1');
    return builder.toString();
  }

  static <T extends Throwable> void expectThrows(String name, Class<T> type, ThrowingRunnable runnable) {
    try {
      runnable.run();
      check(name, false, "expected " + type.getName());
    } catch (Throwable error) {
      check(name, type.isInstance(error), "got " + error.getClass().getName());
    }
  }

  public static void main(String[] args) throws Exception {
    boolean all = args.length > 0 && args[0].equals("all");
    // PUBLIC_CASES
    if (all) {
      // HIDDEN_CASES
    }
    System.out.println("SUMMARY " + passed + " " + failed);
    if (failed != 0) System.exit(1);
  }
}
'''


class JavaValidator(_LanguageValidator):
    language_key = "java"

    def validate(self, spec: "ExpansionTaskSpec", content: str, *, public_only: bool) -> dict:
        toolchain = self.toolchains.require("java")
        limit_error = _candidate_limit(content)
        cases = list(spec.public_cases) + ([] if public_only else list(spec.hidden_cases))
        if limit_error:
            return _validation_result(
                passed=0, total=len(cases), failures=[{"name": "candidate", "detail": limit_error}],
                checks={}, toolchain=toolchain.to_dict(),
                compile_result={"status": "FAIL", "reason": limit_error},
            )
        code = _strip_fence(content)
        class_name = spec.code_function_name
        with tempfile.TemporaryDirectory(prefix="exp10-java-") as directory:
            root = Path(directory)
            source_root = root / "src"
            classes = root / "classes"
            classes.mkdir(parents=True, exist_ok=True)
            # Candidate is the complete public class source.
            _write_text(source_root / "com" / "google" / "gson" / "internal" / f"{class_name}.java", code + "\n")
            if spec.target_id == "JA01":
                _write_text(
                    source_root / "com" / "google" / "gson" / "internal" / "NumberLimits.java",
                    _JAVA_SUPPORT_NUMBER_LIMITS,
                )
            public_src = "\n".join(_java_checks_for_case(case) for case in spec.public_cases)
            hidden_src = "\n".join(_java_checks_for_case(case) for case in spec.hidden_cases)
            harness = _JAVA_HARNESS.replace("// PUBLIC_CASES", public_src).replace("// HIDDEN_CASES", hidden_src)
            _write_text(source_root / "com" / "google" / "gson" / "internal" / "ExpansionHarness.java", harness)
            java_files = sorted(str(path) for path in source_root.rglob("*.java"))
            javac = toolchain.binary
            compile_command = [javac, "--release", "8", "-encoding", "UTF-8", "-proc:none", "-d", str(classes), *java_files]
            compile_run = _run_command(compile_command, cwd=root, timeout=DEFAULT_COMMAND_TIMEOUT)
            if compile_run.get("exit_code") != 0:
                return _validation_result(
                    passed=0, total=len(cases),
                    failures=[{"name": "compile", "detail": _short_output(compile_run.get("stderr") or compile_run.get("stdout") or "")}],
                    checks={}, toolchain={**toolchain.to_dict(), "command": [javac, "--release", "8", "-encoding", "UTF-8", "-proc:none"]},
                    compile_result={
                        "status": "FAIL", "exit_code": compile_run.get("exit_code"),
                        "stderr": _short_output(compile_run.get("stderr") or ""),
                    },
                )
            java_command = [toolchain.extra["java_binary"], "-cp", str(classes), "com.google.gson.internal.ExpansionHarness", "public" if public_only else "all"]
            run = _run_command(java_command, cwd=root, timeout=DEFAULT_COMMAND_TIMEOUT)
            checks: dict[str, bool] = {}
            failures: list[dict] = []
            for line in (run.get("stdout") or "").splitlines():
                if line.startswith("PASS "):
                    checks[line[5:].strip()] = True
                elif line.startswith("FAIL "):
                    rest = line[5:].strip()
                    name, _, detail = rest.partition(" ")
                    checks[name] = False
                    failures.append({"name": name, "detail": detail})
            passed = sum(1 for ok in checks.values() if ok)
            # A case name may emit sub-check names; count top-level cases as passed only if all
            # sub-checks for that case passed.
            case_ok: dict[str, bool] = {}
            for case in cases:
                prefix = str(case["name"])
                relevant = [ok for key, ok in checks.items() if key == prefix or key.startswith(prefix + ":")]
                ok = bool(relevant) and all(relevant)
                case_ok[prefix] = ok
            passed = sum(1 for ok in case_ok.values() if ok)
            failures = [item for item in failures if not case_ok.get(str(item["name"]).split(":", 1)[0], False)]
            compile_result = {
                "status": "PASS", "exit_code": compile_run.get("exit_code"),
                "stderr": _short_output(compile_run.get("stderr") or ""),
            }
            toolchain_data = {
                **toolchain.to_dict(),
                "command": [javac, "--release", "8", "-encoding", "UTF-8", "-proc:none"],
                "execution": [java_command[0], "-cp", ".", "com.google.gson.internal.ExpansionHarness", "public" if public_only else "all"],
            }
            if run.get("exit_code") not in (0, 1) and not checks:
                failures.append({"name": "runtime", "detail": _short_output(run.get("stderr") or run.get("stdout") or "")})
            return _validation_result(
                passed=passed, total=len(cases), failures=failures, checks=case_ok,
                toolchain=toolchain_data, compile_result=compile_result,
            )


_PY_TEXTWRAP_SUPPORT = r'''from __future__ import annotations

import collections.abc as cabc
import textwrap
from contextlib import contextmanager

from ._compat import term_len


class TextWrapper(textwrap.TextWrapper):
    def _wrap_chunks(self, chunks: list[str]) -> list[str]:
        lines: list[str] = []
        if self.width <= 0:
            raise ValueError(f"invalid width {self.width!r} (must be > 0)")
        chunks.reverse()
        while chunks:
            cur_line: list[str] = []
            cur_len = 0
            indent = self.subsequent_indent if lines else self.initial_indent
            width = self.width - term_len(indent)
            if self.drop_whitespace and chunks[-1].strip() == "" and lines:
                del chunks[-1]
            while chunks:
                n = term_len(chunks[-1])
                if cur_len + n <= width:
                    cur_line.append(chunks.pop())
                    cur_len += n
                else:
                    break
            if chunks and term_len(chunks[-1]) > width:
                self._handle_long_word(chunks, cur_line, cur_len, width)
            if self.drop_whitespace and cur_line and cur_line[-1].strip() == "":
                del cur_line[-1]
            if cur_line:
                lines.append(indent + "".join(cur_line))
        return lines

    @contextmanager
    def extra_indent(self, indent: str) -> cabc.Iterator[None]:
        old_initial = self.initial_indent
        old_subsequent = self.subsequent_indent
        self.initial_indent += indent
        self.subsequent_indent += indent
        try:
            yield
        finally:
            self.initial_indent = old_initial
            self.subsequent_indent = old_subsequent

    def indent_only(self, text: str) -> str:
        rv = []
        for idx, line in enumerate(text.splitlines()):
            indent = self.initial_indent if idx == 0 else self.subsequent_indent
            rv.append(f"{indent}{line}")
        return "\n".join(rv)
'''


_PY_ECHO_PRELUDE = r'''from __future__ import annotations

import collections.abc as cabc
import io
import os
import re
import sys
import typing as t

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_default_stdout_factory = lambda: sys.stdout
_default_stderr_factory = lambda: sys.stderr


def _default_text_stdout():
    return _default_stdout_factory()


def _default_text_stderr():
    return _default_stderr_factory()


def _find_binary_writer(stream):
    if isinstance(stream, (io.BufferedIOBase, io.RawIOBase)):
        return stream
    buffer = getattr(stream, "buffer", None)
    if isinstance(buffer, (io.BufferedIOBase, io.RawIOBase)):
        return buffer
    return None


def strip_ansi(value):
    return _ANSI_RE.sub("", value)


def should_strip_ansi(stream=None, color=None):
    if color is None:
        try:
            return not bool(stream.isatty())
        except Exception:
            return True
    return not color


def resolve_color_default(color=None):
    return color

'''


_PY_FORMATTING_PRELUDE = r'''from __future__ import annotations

import collections.abc as cabc
from contextlib import contextmanager

from ._compat import strip_ansi, term_len

FORCED_WIDTH = None

'''


_PY_COMPAT_SUPPORT = r'''from __future__ import annotations

import re

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def strip_ansi(value: str) -> str:
    return _ANSI_RE.sub("", value)


def term_len(value: str) -> int:
    return len(strip_ansi(value))
'''


_PY_RUNNER = r'''import io
import json
import sys

MODE = sys.argv[1]
CASES = json.loads(sys.argv[2])

if MODE == "echo":
    from exp_click import utils as target
else:
    from exp_click import formatting as target

passed = 0
failed = 0
for case in CASES:
    name = case["name"]
    kind = case["kind"]
    try:
        if kind == "echo_text":
            f = io.StringIO()
            target.echo(case["message"], file=f, **case.get("kwargs", {}))
            ok = f.getvalue() == case["expected"]
            detail = f"got={f.getvalue()!r} expected={case['expected']!r}"
        elif kind == "echo_object":
            f = io.StringIO()
            target.echo(case["message"], file=f, **case.get("kwargs", {}))
            ok = f.getvalue() == case["expected"]
            detail = f"got={f.getvalue()!r} expected={case['expected']!r}"
        elif kind == "echo_bytes":
            raw_message = bytes.fromhex(case["message_hex"]) if "message_hex" in case else str(case["message"]).encode("utf-8")
            message = bytearray(raw_message) if case.get("message_kind") == "bytearray" else raw_message
            b = io.BytesIO()
            target.echo(message, file=b, **case.get("kwargs", {}))
            ok = b.getvalue() == bytes.fromhex(case["expected_hex"])
            detail = f"got={b.getvalue()!r} expected_hex={case['expected_hex']}"
        elif kind == "echo_err":
            out, err = io.StringIO(), io.StringIO()
            old_out, old_err = target._default_text_stdout, target._default_text_stderr
            target._default_text_stdout = lambda: out
            target._default_text_stderr = lambda: err
            try:
                target.echo(case["message"], err=True, **case.get("kwargs", {}))
            finally:
                target._default_text_stdout, target._default_text_stderr = old_out, old_err
            ok = err.getvalue() == case["expected"] and out.getvalue() == ""
            detail = f"out={out.getvalue()!r} err={err.getvalue()!r}"
        elif kind == "echo_no_streams":
            old_out, old_err = target._default_text_stdout, target._default_text_stderr
            target._default_text_stdout = lambda: None
            target._default_text_stderr = lambda: None
            try:
                target.echo(case["message"], err=case.get("err", False))
            finally:
                target._default_text_stdout, target._default_text_stderr = old_out, old_err
            ok = True
            detail = ""
        elif kind == "echo_binary_buffer":
            raw_message = bytes.fromhex(case["message_hex"]) if "message_hex" in case else str(case["message"]).encode("utf-8")
            raw = io.BytesIO()
            wrapper = io.TextIOWrapper(raw, encoding="utf-8")
            target.echo(raw_message, file=wrapper, **case.get("kwargs", {}))
            wrapper.flush()
            value = raw.getvalue()
            wrapper.detach()
            ok = value == bytes.fromhex(case["expected_hex"])
            detail = f"got={value!r}"
        elif kind == "echo_flush":
            class FlushCounter(io.StringIO):
                flushes = 0
                def flush(self):
                    self.flushes += 1
                    return super().flush()
            f = FlushCounter()
            target.echo(case["message"], file=f, **case.get("kwargs", {}))
            ok = f.flushes >= 1 and f.getvalue() == case["expected"]
            detail = f"flushes={f.flushes} value={f.getvalue()!r}"
        elif kind == "wrap":
            value = target.wrap_text(
                case["text"], case["width"],
                initial_indent=case.get("initial_indent", ""),
                subsequent_indent=case.get("subsequent_indent", ""),
                preserve_paragraphs=case.get("preserve_paragraphs", False),
            )
            ok = value == case["expected"]
            detail = f"got={value!r} expected={case['expected']!r}"
        elif kind == "wrap_raises":
            try:
                target.wrap_text(case["text"], case["width"])
                ok = False
                detail = "expected ValueError"
            except ValueError:
                ok = True
                detail = ""
        else:
            ok = False
            detail = f"unknown kind {kind}"
    except BaseException as error:
        ok = False
        detail = f"{type(error).__name__}: {error}"
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else " " + detail.replace("\n", " ")))
    if ok:
        passed += 1
    else:
        failed += 1
print(f"SUMMARY {passed} {failed}")
if failed:
    sys.exit(1)
'''


class PythonValidator(_LanguageValidator):
    language_key = "python"

    def validate(self, spec: "ExpansionTaskSpec", content: str, *, public_only: bool) -> dict:
        toolchain = self.toolchains.require("python")
        limit_error = _candidate_limit(content)
        cases = list(spec.public_cases) + ([] if public_only else list(spec.hidden_cases))
        if limit_error:
            return _validation_result(
                passed=0, total=len(cases), failures=[{"name": "candidate", "detail": limit_error}],
                checks={}, toolchain=toolchain.to_dict(),
                compile_result={"status": "FAIL", "reason": limit_error},
            )
        code = _strip_fence(content)
        if spec.code_function_name == "echo":
            prelude = _PY_ECHO_PRELUDE
            package_file = "utils.py"
            mode = "echo"
        elif spec.code_function_name == "wrap_text":
            prelude = _PY_FORMATTING_PRELUDE
            package_file = "formatting.py"
            mode = "wrap"
        else:
            return _validation_result(
                passed=0, total=len(cases),
                failures=[{"name": "candidate", "detail": "unknown Python target function"}],
                checks={}, toolchain=toolchain.to_dict(),
                compile_result={"status": "FAIL", "reason": "unknown target"},
            )
        try:
            ast.parse(prelude + "\n" + code)
        except SyntaxError as error:
            return _validation_result(
                passed=0, total=len(cases),
                failures=[{"name": "syntax", "detail": f"SyntaxError: {error.msg}"}],
                checks={}, toolchain=toolchain.to_dict(),
                compile_result={"status": "FAIL", "reason": f"SyntaxError: {error.msg}"},
            )
        with tempfile.TemporaryDirectory(prefix="exp10-py-") as directory:
            root = Path(directory)
            package = root / "exp_click"
            _write_text(package / "__init__.py", "")
            _write_text(package / "_compat.py", _PY_COMPAT_SUPPORT)
            _write_text(package / "_textwrap.py", _PY_TEXTWRAP_SUPPORT)
            _write_text(package / package_file, prelude + "\n" + code + "\n")
            _write_text(root / "runner.py", _PY_RUNNER)
            env = dict(os.environ)
            env["PYTHONPATH"] = str(root)
            env["PYTHONNOUSERSITE"] = "1"
            command = [toolchain.binary, "-B", "-I", str(root / "runner.py"), mode, json.dumps(cases, ensure_ascii=False)]
            # -I ignores PYTHONPATH; insert the temp root explicitly in runner's sys.path.
            runner_text = _PY_RUNNER.replace(
                "MODE = sys.argv[1]",
                "sys.path.insert(0, " + repr(str(root)) + ")\nMODE = sys.argv[1]",
                1,
            )
            _write_text(root / "runner.py", runner_text)
            run = _run_command(command, cwd=root, env=env, timeout=DEFAULT_COMMAND_TIMEOUT)
            checks: dict[str, bool] = {}
            failures: list[dict] = []
            for line in (run.get("stdout") or "").splitlines():
                if line.startswith("PASS "):
                    checks[line[5:].strip()] = True
                elif line.startswith("FAIL "):
                    rest = line[5:].strip()
                    name, _, detail = rest.partition(" ")
                    checks[name] = False
                    failures.append({"name": name, "detail": detail})
            passed = sum(1 for case in cases if checks.get(str(case["name"])) is True)
            compile_ok = run.get("exit_code") in (0, 1) and bool(checks)
            toolchain_data = {**toolchain.to_dict(), "command": [toolchain.binary, "-B", "runner.py", mode]}
            return _validation_result(
                passed=passed, total=len(cases), failures=failures,
                checks={str(case["name"]): checks.get(str(case["name"]), False) for case in cases},
                toolchain=toolchain_data,
                compile_result={
                    "status": "PASS" if compile_ok else "FAIL",
                    "exit_code": run.get("exit_code"),
                    "stderr": _short_output(run.get("stderr") or ""),
                },
            )


_RUST_SANITIZE_SUPPORT = r'''use std::fmt::{Display, Formatter, Write};

#[inline]
fn needs_escape(c: char) -> bool {
    if c == '\t' {
        return false;
    }
    c.is_control()
        || matches!(c,
            '\u{00AD}'
            | '\u{180E}'
            | '\u{200B}'..='\u{200F}'
            | '\u{2028}'..='\u{2029}'
            | '\u{202A}'..='\u{202E}'
            | '\u{2060}'..='\u{206F}'
            | '\u{FEFF}'
            | '\u{FFF9}'..='\u{FFFB}'
            | '\u{E0000}'..='\u{E007F}'
        )
}
'''

_RUST_SANITIZE_WRAPPER = r'''
struct Sanitized<'a>(&'a str);

impl<'a> Display for Sanitized<'a> {
    fn fmt(&self, f: &mut Formatter<'_>) -> std::fmt::Result {
        write_sanitized(f, self.0)
    }
}

fn render(raw: &str) -> String {
    Sanitized(raw).to_string()
}
'''

_RUST_BASENAME_SUPPORT = r'''use std::ffi::OsStr;
use std::path::Path;
'''

_RUST_TEST_HARNESS = r'''#[cfg(test)]
mod tests {
    use super::*;

    // CASES
}
'''


def _rust_string(value: str) -> str:
    pieces = ['"']
    for char in value:
        code = ord(char)
        if char == "\\":
            pieces.append("\\\\")
        elif char == '"':
            pieces.append('\\"')
        elif char == "\n":
            pieces.append("\\n")
        elif char == "\r":
            pieces.append("\\r")
        elif char == "\t":
            pieces.append("\\t")
        elif 0x20 <= code <= 0x7E:
            pieces.append(char)
        else:
            pieces.append(f"\\u{{{code:X}}}")
    pieces.append('"')
    return "".join(pieces)


def _rust_test_name(name: str) -> str:
    return "case_" + re.sub(r"[^A-Za-z0-9_]", "_", name)


def _rust_cases_source(spec: "ExpansionTaskSpec", cases: Sequence[Mapping[str, Any]]) -> str:
    lines: list[str] = []
    for case in cases:
        fn = _rust_test_name(str(case["name"]))
        if spec.target_id == "RS-FD-01":
            lines.append("#[test]")
            lines.append(f"fn {fn}() {{")
            for input_value, expected in case["pairs"]:
                lines.append(
                    f"    assert_eq!(render({_rust_string(str(input_value))}), {_rust_string(str(expected))});"
                )
            lines.append("}")
        else:
            lines.append("#[test]")
            lines.append(f"fn {fn}() {{")
            for input_value, expected in case["pairs"]:
                lines.append(
                    f"    assert_eq!(basename(Path::new({_rust_string(str(input_value))})), OsStr::new({_rust_string(str(expected))}));"
                )
            lines.append("}")
        lines.append("")
    return "\n".join(lines)


class RustValidator(_LanguageValidator):
    language_key = "rust"

    def validate(self, spec: "ExpansionTaskSpec", content: str, *, public_only: bool) -> dict:
        toolchain = self.toolchains.require("rust")
        limit_error = _candidate_limit(content)
        cases = list(spec.public_cases) + ([] if public_only else list(spec.hidden_cases))
        if limit_error:
            return _validation_result(
                passed=0, total=len(cases), failures=[{"name": "candidate", "detail": limit_error}],
                checks={}, toolchain=toolchain.to_dict(),
                compile_result={"status": "FAIL", "reason": limit_error},
            )
        code = _strip_fence(content)
        with tempfile.TemporaryDirectory(prefix="exp10-rust-") as directory:
            root = Path(directory)
            if spec.target_id == "RS-FD-01":
                harness = _RUST_SANITIZE_SUPPORT + "\n" + code + "\n" + _RUST_SANITIZE_WRAPPER + "\n" + _RUST_TEST_HARNESS.replace(
                    "// CASES", _rust_cases_source(spec, cases),
                )
            else:
                harness = _RUST_BASENAME_SUPPORT + "\n" + code + "\n" + _RUST_TEST_HARNESS.replace(
                    "// CASES", _rust_cases_source(spec, cases),
                )
            source_path = root / "harness.rs"
            binary_path = root / "harness_bin"
            _write_text(source_path, harness)
            compile_command = [toolchain.binary, "--edition", "2021", "--test", str(source_path), "-o", str(binary_path)]
            compile_run = _run_command(compile_command, cwd=root, timeout=DEFAULT_COMMAND_TIMEOUT)
            if compile_run.get("exit_code") != 0:
                return _validation_result(
                    passed=0, total=len(cases),
                    failures=[{"name": "compile", "detail": _short_output(compile_run.get("stderr") or compile_run.get("stdout") or "")}],
                    checks={}, toolchain={**toolchain.to_dict(), "command": [toolchain.binary, "--edition", "2021", "--test"]},
                    compile_result={
                        "status": "FAIL", "exit_code": compile_run.get("exit_code"),
                        "stderr": _short_output(compile_run.get("stderr") or ""),
                    },
                )
            run = _run_command([str(binary_path), "--test-threads=1"], cwd=root, timeout=DEFAULT_COMMAND_TIMEOUT)
            observed: dict[str, bool] = {}
            for line in (run.get("stdout") or "").splitlines():
                match = re.match(r"test tests::(\S+) \.\.\. (ok|FAILED)", line.strip())
                if match:
                    observed[match.group(1)] = match.group(2) == "ok"
            checks = {str(case["name"]): observed.get(_rust_test_name(str(case["name"])), False) for case in cases}
            failures = [
                {"name": str(case["name"]), "detail": "test failed or did not run"}
                for case in cases if not checks[str(case["name"])]
            ]
            passed = sum(1 for ok in checks.values() if ok)
            toolchain_data = {
                **toolchain.to_dict(),
                "command": [toolchain.binary, "--edition", "2021", "--test"],
                "execution": ["harness_bin", "--test-threads=1"],
            }
            return _validation_result(
                passed=passed, total=len(cases), failures=failures, checks=checks,
                toolchain=toolchain_data,
                compile_result={
                    "status": "PASS", "exit_code": compile_run.get("exit_code"),
                    "stderr": _short_output(compile_run.get("stderr") or ""),
                },
            )


_TS_CORE = r'''export interface $constructor<T, D = any> {
  new (def: D): T;
  init(inst: T, def: D): void;
}

export function $constructor<T, D = any>(
  _name: string,
  initializer: (inst: T, def: D) => void,
): $constructor<T, D> {
  function Ctor(this: any, def: D): void {
    initializer(this as T, def);
  }
  (Ctor as any).init = (inst: T, def: D): void => {
    initializer(inst, def);
  };
  return Ctor as any as $constructor<T, D>;
}
'''

_TS_ZOD01_REGEXES_PRELUDE = r'''export const nanoid: RegExp = /^[a-zA-Z0-9_-]{21}$/;

'''

_TS_ZOD01_SCHEMAS_PRELUDE = r'''import * as core from "./core.js";
import * as regexes from "./regexes.js";

export const $ZodStringFormat = {
  init(inst: any, def: any): void {
    def.__initialized = true;
    return;
  },
};

export interface $ZodNanoID {
  _zod?: any;
}
'''

_TS_ZOD02_UTIL_PRELUDE = r'''export const highSurrogate = /[\uD800-\uDBFF]/;

export function getLengthableOrigin(input: any): "array" | "string" | "unknown" {
  if (Array.isArray(input)) return "array";
  if (typeof input === "string") return "string";
  return "unknown";
}

'''

_TS_ZOD02_CHECKS_PRELUDE = r'''import * as core from "./core.js";
import * as util from "./util.js";

export const $ZodCheck = {
  init(inst: any, def: any): void {
    inst._zod = { def, check: null };
  },
};

export const _whenHasLength = (payload: { value: any }): boolean =>
  typeof payload.value === "string" || Array.isArray(payload.value);

export interface $ZodCheckMinLength {
  _zod: {
    def: { minimum: number; abort?: boolean; when?: any; [key: string]: any };
    check: ((payload: { value: any; issues: any[]; [key: string]: any }) => void) | null;
    [key: string]: any;
  };
}
'''

_TS_RUNNER_ZOD01 = r'''import * as core from "./core.js";

const cases = CASES_JSON;

let passed = 0;
let failed = 0;

function record(name: string, ok: boolean, detail: string): void {
  if (ok) {
    passed += 1;
    console.log("PASS " + name);
  } else {
    failed += 1;
    console.log("FAIL " + name + " " + detail.replace(/\n/g, " "));
  }
}

async function main(): Promise<void> {
  const regexes = await import("./regexes.js");
  const schemas = await import("./schemas.js");
  for (const item of cases as any[]) {
    const name = String(item.name);
    try {
      if (item.kind === "regex") {
        const re: RegExp = regexes.nanoidOfLength(Number(item.length));
        const matched = re.test(String(item.sample));
        record(name, matched === Boolean(item.match), `matched=${matched}`);
      } else if (item.kind === "nano_id") {
        const inst: any = {};
        const def: any = {};
        if (item.length !== null && item.length !== undefined) def.length = item.length;
        schemas.$ZodNanoID.init(inst, def);
        const source = def.pattern instanceof RegExp ? def.pattern.source : String(def.pattern);
        let ok = source === String(item.pattern) && def.__initialized === true;
        if (item.sample !== undefined) {
          ok = ok && def.pattern.test(String(item.sample)) === Boolean(item.accept);
        }
        record(name, ok, `pattern=${source} initialized=${def.__initialized}`);
      } else if (item.kind === "nano_id_throws") {
        let message = "";
        try {
          schemas.$ZodNanoID.init({}, { length: item.length });
        } catch (error) {
          message = error instanceof Error ? error.message : String(error);
        }
        record(name, message === String(item.message), `message=${message}`);
      } else if (item.kind === "nano_id_existing_pattern") {
        const existing = new RegExp(String(item.pattern));
        const def: any = { length: item.length, pattern: existing };
        schemas.$ZodNanoID.init({}, def);
        record(name, def.pattern === existing, `pattern=${String(def.pattern)}`);
      } else {
        record(name, false, "unknown case kind");
      }
    } catch (error) {
      record(name, false, error instanceof Error ? error.message : String(error));
    }
  }
  console.log(`SUMMARY ${passed} ${failed}`);
  if (failed > 0) throw new Error("validation failed");
}

main().catch((error: unknown) => {
  console.log("FATAL " + (error instanceof Error ? error.message : String(error)));
  throw error;
});
'''

_TS_RUNNER_ZOD02 = r'''import { $ZodCheckMinLength } from "./checks.js";
import { codePointLength } from "./util.js";

const cases = CASES_JSON;

let passed = 0;
let failed = 0;

function record(name: string, ok: boolean, detail: string): void {
  if (ok) {
    passed += 1;
    console.log("PASS " + name);
  } else {
    failed += 1;
    console.log("FAIL " + name + " " + detail.replace(/\n/g, " "));
  }
}

for (const item of cases as any[]) {
  const name = String(item.name);
  try {
    if (item.kind === "codepoint") {
      const value = codePointLength(String(item.text));
      record(name, value === Number(item.expected), `value=${value}`);
    } else if (item.kind === "min_check") {
      const inst: any = {};
      const def: any = { minimum: item.minimum, abort: Boolean(item.abort) };
      $ZodCheckMinLength.init(inst, def);
      const payload: any = { value: item.value, issues: [] };
      inst._zod.check(payload);
      let ok = payload.issues.length === Number(item.expect_issues);
      if (item.expect_issues > 0) {
        const issue = payload.issues[0];
        ok = ok && issue.code === "too_small" && issue.minimum === item.minimum;
        ok = ok && issue.inclusive === true;
        if (item.expected_origin !== undefined) ok = ok && issue.origin === item.expected_origin;
        if (item.expected_continue !== undefined) ok = ok && issue.continue === Boolean(item.expected_continue);
      }
      record(name, ok, `issues=${JSON.stringify(payload.issues)}`);
    } else {
      record(name, false, "unknown case kind");
    }
  } catch (error) {
    record(name, false, error instanceof Error ? error.message : String(error));
  }
}

console.log(`SUMMARY ${passed} ${failed}`);
if (failed > 0) throw new Error("validation failed");
'''


def _ts_candidate_locations(
    diagnostics: str, sources: Mapping[str, tuple[str, str]], segments: Mapping[str, str],
) -> list[dict]:
    locations = []
    for diagnostic in diagnostics.splitlines():
        match = re.match(r"^([^/]+\.ts)\((\d+),(\d+)\): (.+)$", diagnostic)
        if match is None:
            continue
        filename, line, column, message = match.groups()
        if filename not in sources:
            continue
        name, prelude = sources[filename]
        segment_line = int(line) - prelude.count("\n")
        lines = segments[name].split("\n")
        if 1 <= segment_line <= len(lines):
            locations.append({
                "file": filename, "line": int(line), "column": int(column),
                "segment": name, "segment_line": segment_line,
                "source_line": _short_output(lines[segment_line - 1]),
                "message": _short_output(message),
            })
    return locations


class TypeScriptValidator(_LanguageValidator):
    language_key = "typescript"

    def validate(self, spec: "ExpansionTaskSpec", content: str, *, public_only: bool) -> dict:
        toolchain = self.toolchains.require("typescript")
        limit_error = _candidate_limit(content)
        cases = list(spec.public_cases) + ([] if public_only else list(spec.hidden_cases))
        if limit_error:
            return _validation_result(
                passed=0, total=len(cases), failures=[{"name": "candidate", "detail": limit_error}],
                checks={}, toolchain=toolchain.to_dict(),
                compile_result={"status": "FAIL", "reason": limit_error},
            )
        segments, segment_error = _parse_segments(content, spec.segment_names)
        if segment_error or segments is None:
            return _validation_result(
                passed=0, total=len(cases),
                failures=[{"name": "segments", "detail": segment_error or "invalid segments"}],
                checks={}, toolchain=toolchain.to_dict(),
                compile_result={"status": "FAIL", "reason": segment_error},
            )
        node = toolchain.binary
        tsc = toolchain.extra["tsc_binary"]
        with tempfile.TemporaryDirectory(prefix="exp10-ts-") as directory:
            root = Path(directory)
            _write_text(root / "package.json", json.dumps({"type": "module"}))
            _write_text(root / "core.ts", _TS_CORE)
            if spec.target_id == "TS-ZOD-01":
                sources = {
                    "regexes.ts": ("nanoidOfLength", _TS_ZOD01_REGEXES_PRELUDE),
                    "schemas.ts": ("$ZodNanoID", _TS_ZOD01_SCHEMAS_PRELUDE + "\n"),
                }
                runner = _TS_RUNNER_ZOD01.replace("CASES_JSON", json.dumps(cases, ensure_ascii=True))
            else:
                sources = {
                    "util.ts": ("codePointLength", _TS_ZOD02_UTIL_PRELUDE),
                    "checks.ts": ("$ZodCheckMinLength", _TS_ZOD02_CHECKS_PRELUDE + "\n"),
                }
                runner = _TS_RUNNER_ZOD02.replace("CASES_JSON", json.dumps(cases, ensure_ascii=True))
            for filename, (name, prelude) in sources.items():
                _write_text(root / filename, prelude + segments[name] + "\n")
            _write_text(root / "run.ts", runner)
            out_dir = root / "out"
            compile_command = [
                node, tsc,
                "--target", "ES2022",
                "--module", "NodeNext",
                "--moduleResolution", "NodeNext",
                "--strict", "true",
                "--skipLibCheck",
                "--outDir", str(out_dir),
                "--rootDir", str(root),
                str(root / "run.ts"),
            ]
            compile_run = _run_command(compile_command, cwd=root, timeout=DEFAULT_COMMAND_TIMEOUT)
            if compile_run.get("exit_code") != 0:
                diagnostics = (compile_run.get("stdout") or "") + "\n" + (compile_run.get("stderr") or "")
                locations = _ts_candidate_locations(_short_output(diagnostics), sources, segments) if public_only else []
                return _validation_result(
                    passed=0, total=len(cases),
                    failures=[{"name": "compile", "detail": _short_output(diagnostics)}],
                    checks={}, toolchain={
                        **toolchain.to_dict(),
                        "command": ["tsc", "--target", "ES2022", "--module", "NodeNext", "--strict", "true"],
                    },
                    compile_result={
                        "status": "FAIL", "exit_code": compile_run.get("exit_code"),
                        "stderr": _short_output(compile_run.get("stderr") or ""),
                        "stdout": _short_output(compile_run.get("stdout") or ""),
                    },
                    extra={"candidate_locations": locations} if locations else None,
                )
            run_command = [node, str(out_dir / "run.js")]
            run = _run_command(run_command, cwd=root, timeout=DEFAULT_COMMAND_TIMEOUT)
            checks: dict[str, bool] = {}
            failures: list[dict] = []
            for line in (run.get("stdout") or "").splitlines():
                if line.startswith("PASS "):
                    checks[line[5:].strip()] = True
                elif line.startswith("FAIL "):
                    rest = line[5:].strip()
                    name, _, detail = rest.partition(" ")
                    checks[name] = False
                    failures.append({"name": name, "detail": detail})
            passed = sum(1 for case in cases if checks.get(str(case["name"])) is True)
            compile_result = {
                "status": "PASS",
                "exit_code": compile_run.get("exit_code"),
                "stderr": _short_output(compile_run.get("stderr") or ""),
            }
            if run.get("exit_code") not in (0, 1) and not checks:
                failures.append({"name": "runtime", "detail": _short_output((run.get("stdout") or "") + "\n" + (run.get("stderr") or ""))})
            toolchain_data = {
                **toolchain.to_dict(),
                "command": ["tsc", "--target", "ES2022", "--module", "NodeNext", "--strict", "true"],
                "execution": ["node", "out/run.js"],
            }
            return _validation_result(
                passed=passed, total=len(cases), failures=failures,
                checks={str(case["name"]): checks.get(str(case["name"]), False) for case in cases},
                toolchain=toolchain_data, compile_result=compile_result,
            )


# ---------------------------------------------------------------------------
# Target catalog: first two approved targets per language
# ---------------------------------------------------------------------------

def _catalog_entry(
    *,
    target_id: str,
    language_key: str,
    title: str,
    code_function_name: str,
    code_artifact_kind: str,
    masked_skeleton: str,
    behavior_contract: str,
    code_contract: str,
    l3_instruction: str,
    analysis: Sequence[AnalysisSpec],
    public_cases: Sequence[Mapping[str, Any]],
    hidden_cases: Sequence[Mapping[str, Any]],
    hidden_tokens: Sequence[str],
    segment_names: Sequence[str] = (),
) -> dict:
    return {
        "target_id": target_id,
        "language_key": language_key,
        "title": title,
        "code_function_name": code_function_name,
        "code_artifact_kind": code_artifact_kind,
        "masked_skeleton": masked_skeleton,
        "behavior_contract": behavior_contract,
        "code_contract": code_contract,
        "l3_instruction": l3_instruction,
        "analysis": tuple(analysis),
        "public_cases": tuple(copy.deepcopy(dict(case)) for case in public_cases),
        "hidden_cases": tuple(copy.deepcopy(dict(case)) for case in hidden_cases),
        "hidden_tokens": tuple(str(token) for token in hidden_tokens),
        "segment_names": tuple(segment_names),
    }


TARGET_CATALOG: dict[str, dict] = {
    "GO-01": _catalog_entry(
        target_id="GO-01",
        language_key="go",
        title="Go 1.26 遮蔽目标：ExactArgs",
        code_function_name="ExactArgs",
        code_artifact_kind="go_function",
        masked_skeleton=(
            "func ExactArgs(n int) PositionalArgs {\n"
            "    // MASKED TARGET BODY: reconstruct this function from the contract below.\n"
            "}"
        ),
        behavior_contract=(
            "ExactArgs(n) returns a PositionalArgs closure. The closure returns nil when "
            "len(args) equals n; otherwise it returns a non-nil error whose text includes "
            "both the expected count n and the actual count len(args). It must not mutate args."
        ),
        code_contract=(
            "Implement the complete top-level Go function `func ExactArgs(n int) PositionalArgs`. "
            "Return nil when len(args) == n; otherwise return an error whose message includes n "
            "and len(args). Do not mutate args. The validator supplies package cobra, Command "
            "stubs, and an auto-imported fmt package when referenced. Return only the Go "
            "function source, with no package declaration, no imports, and no markdown fences."
        ),
        l3_instruction=(
            "Return artifact_kind='go_function' and content as the complete Go function "
            "`func ExactArgs(n int) PositionalArgs { ... }` only."
        ),
        analysis=(
            AnalysisSpec(
                "exact_acceptance_facts",
                "Determine whether ExactArgs(2) accepts exactly two arguments.",
                "For `ExactArgs(2)` called with args [\"a\", \"b\"], should the returned closure "
                "return nil? Return JSON keys accepted (boolean) and error_present (boolean).",
                ("accepted", "error_present"),
                {"accepted": True, "error_present": False},
            ),
            AnalysisSpec(
                "exact_mismatch_facts",
                "Determine whether ExactArgs(2) rejects three arguments and reports both counts.",
                "For `ExactArgs(2)` called with args [\"a\", \"b\", \"c\"], should it return an "
                "error, and should the error text contain both 2 and 3? Return JSON keys "
                "error_present (boolean), includes_expected (boolean), includes_actual (boolean).",
                ("error_present", "includes_expected", "includes_actual"),
                {"error_present": True, "includes_expected": True, "includes_actual": True},
            ),
        ),
        public_cases=(
            {"name": "exact_accept_three", "n": 3, "args": ["a", "b", "c"], "expect_error": False},
            {"name": "exact_reject_two", "n": 3, "args": ["a", "b"], "expect_error": True, "error_numbers": [3, 2]},
            {"name": "exact_reject_zero", "n": 2, "args": [], "expect_error": True, "error_numbers": [2, 0]},
        ),
        hidden_cases=(
            {"name": "exact_accept_zero", "n": 0, "args": [], "expect_error": False},
            {"name": "exact_reject_one_n0", "n": 0, "args": ["x"], "expect_error": True, "error_numbers": [0, 1]},
            {"name": "exact_accept_two", "n": 2, "args": ["a", "b"], "expect_error": False},
            {"name": "exact_reject_many", "n": 1, "args": ["a", "b", "c", "d"], "expect_error": True, "error_numbers": [1, 4]},
            {"name": "exact_negative_always_rejects", "n": -1, "args": [], "expect_error": True, "error_numbers": [-1, 0]},
            {"name": "exact_error_nonempty", "n": 5, "args": [], "expect_error": True, "error_nonempty": True},
        ),
        hidden_tokens=(
            'return fmt.Errorf("accepts %d arg(s), received %d", n, len(args))',
            "if len(args) != n {",
        ),
    ),
    "GO-02": _catalog_entry(
        target_id="GO-02",
        language_key="go",
        title="Go 1.26 遮蔽目标：MaximumNArgs",
        code_function_name="MaximumNArgs",
        code_artifact_kind="go_function",
        masked_skeleton=(
            "func MaximumNArgs(n int) PositionalArgs {\n"
            "    // MASKED TARGET BODY: reconstruct this function from the contract below.\n"
            "}"
        ),
        behavior_contract=(
            "MaximumNArgs(n) returns a PositionalArgs closure. The closure returns nil when "
            "len(args) <= n, including the exact upper bound; when len(args) > n it returns "
            "a non-nil error whose text includes both n and len(args). It must not mutate args."
        ),
        code_contract=(
            "Implement the complete top-level Go function `func MaximumNArgs(n int) PositionalArgs`. "
            "Return nil when len(args) <= n; otherwise return an error whose message includes n "
            "and len(args). Do not mutate args. The validator supplies package cobra, Command "
            "stubs, and an auto-imported fmt package when referenced. Return only the Go "
            "function source, with no package declaration, no imports, and no markdown fences."
        ),
        l3_instruction=(
            "Return artifact_kind='go_function' and content as the complete Go function "
            "`func MaximumNArgs(n int) PositionalArgs { ... }` only."
        ),
        analysis=(
            AnalysisSpec(
                "max_boundary_facts",
                "Determine whether MaximumNArgs(2) accepts its exact upper bound of two arguments.",
                "For `MaximumNArgs(2)` called with args [\"a\", \"b\"], should the returned closure "
                "return nil? Return JSON keys accepted (boolean) and error_present (boolean).",
                ("accepted", "error_present"),
                {"accepted": True, "error_present": False},
            ),
            AnalysisSpec(
                "max_overflow_facts",
                "Determine whether MaximumNArgs(2) rejects three arguments and reports both counts.",
                "For `MaximumNArgs(2)` called with args [\"a\", \"b\", \"c\"], should it return an "
                "error, and should the error text contain both 2 and 3? Return JSON keys "
                "error_present (boolean), includes_expected (boolean), includes_actual (boolean).",
                ("error_present", "includes_expected", "includes_actual"),
                {"error_present": True, "includes_expected": True, "includes_actual": True},
            ),
        ),
        public_cases=(
            {"name": "max_accept_boundary", "n": 2, "args": ["a", "b"], "expect_error": False},
            {"name": "max_reject_overflow", "n": 2, "args": ["a", "b", "c"], "expect_error": True, "error_numbers": [2, 3]},
            {"name": "max_accept_zero", "n": 0, "args": [], "expect_error": False},
        ),
        hidden_cases=(
            {"name": "max_accept_one", "n": 1, "args": ["a"], "expect_error": False},
            {"name": "max_reject_one_n0", "n": 0, "args": ["a"], "expect_error": True, "error_numbers": [0, 1]},
            {"name": "max_accept_below_bound", "n": 5, "args": ["a", "b"], "expect_error": False},
            {"name": "max_accept_large_bound", "n": 5, "args": ["a", "b", "c", "d", "e"], "expect_error": False},
            {"name": "max_negative_rejects_empty", "n": -1, "args": [], "expect_error": True, "error_numbers": [-1, 0]},
            {"name": "max_error_nonempty", "n": 0, "args": ["a", "b"], "expect_error": True, "error_nonempty": True},
        ),
        hidden_tokens=(
            'return fmt.Errorf("accepts at most %d arg(s), received %d", n, len(args))',
            "if len(args) > n {",
        ),
    ),
    "JA01": _catalog_entry(
        target_id="JA01",
        language_key="java",
        title="javac21 遮蔽目标：LazilyParsedNumber",
        code_function_name="LazilyParsedNumber",
        code_artifact_kind="java_class",
        masked_skeleton=(
            "package com.google.gson.internal;\n\n"
            "import java.io.IOException;\n"
            "import java.io.InvalidObjectException;\n"
            "import java.io.ObjectInputStream;\n"
            "import java.math.BigDecimal;\n"
            "import java.math.BigInteger;\n\n"
            "public final class LazilyParsedNumber extends Number implements Comparable<LazilyParsedNumber> {\n"
            "    // MASKED TARGET CLASS BODY: implement fields, constructors and methods from the contract below.\n"
            "}"
        ),
        behavior_contract=(
            "LazilyParsedNumber stores a string value and a guaranteedValidJsonNumber flag. It has "
            "constructors (String value, boolean guaranteedValidJsonNumber) and (String value) with "
            "the flag defaulting to false, plus isGuaranteedValidJsonNumber(). intValue tries "
            "Integer.parseInt(value), then casts Long.parseLong(value) to int, then falls back to "
            "NumberLimits.parseBigDecimal(value).intValue(). longValue tries Long.parseLong(value), "
            "then NumberLimits.parseBigDecimal(value).longValue(). floatValue and doubleValue use "
            "Float/Double.parseFloat/parseDouble. toString returns value. writeReplace returns "
            "NumberLimits.parseBigDecimal(value), so Java serialization writes a BigDecimal; "
            "readObject throws InvalidObjectException('Deserialization is unsupported'). compareTo "
            "uses raw string lexical order; hashCode uses the raw string hash; equals is true for "
            "the same instance or another LazilyParsedNumber with the same raw value, and false "
            "otherwise. NumberLimits is an available sibling class in this package; it enforces "
            "length and scale limits."
        ),
        code_contract=(
            "Implement the complete public Java class `com.google.gson.internal.LazilyParsedNumber` "
            "(extends Number, implements Comparable<LazilyParsedNumber>) with package declaration, "
            "imports, public constructors (String value) and (String value, boolean "
            "guaranteedValidJsonNumber), isGuaranteedValidJsonNumber(), intValue(), longValue(), "
            "floatValue(), doubleValue(), toString(), private writeReplace(), private readObject("
            "ObjectInputStream) throwing InvalidObjectException('Deserialization is unsupported'), "
            "compareTo(), hashCode() and equals(Object). Constructors store the raw string and "
            "the flag without eager validation, with false as the default flag. The sibling "
            "NumberLimits exposes parseBigDecimal(String) and parseBigInteger(String) only. For "
            "intValue first parse int, then narrow a parsed long, then use the BigDecimal fallback. "
            "For longValue first parse long, then use the BigDecimal fallback. Use "
            "NumberLimits.parseBigDecimal for both fallbacks and the writeReplace result. Comparison, "
            "equality and hashing are based on the raw string. Return only the complete class "
            "source; no markdown fences. "
            "The validator compiles with javac21 using --release 8."
        ),
        l3_instruction=(
            "Return artifact_kind='java_class' and content as the complete Java class source "
            "`package com.google.gson.internal; ... public final class LazilyParsedNumber ...`."
        ),
        analysis=(
            AnalysisSpec(
                "normal_number_facts",
                "Compute the public numeric and text facts for new LazilyParsedNumber(\"42\").",
                "For `new LazilyParsedNumber(\"42\")`, report int_value, long_value, "
                "double_value_is_42 (whether doubleValue() == 42.0) and text. Return JSON keys "
                "int_value (integer), long_value (integer), double_value_is_42 (boolean), "
                "text (string).",
                ("int_value", "long_value", "double_value_is_42", "text"),
                {"int_value": 42, "long_value": 42, "double_value_is_42": True, "text": "42"},
            ),
            AnalysisSpec(
                "lexical_facts",
                "Compute lexical order and equality facts for LazilyParsedNumber.",
                "`LazilyParsedNumber.compareTo` compares raw value strings lexicographically. Sort "
                "[\"2\", \"1e6\", \"1.0\", \"1\"] into lexical order and report whether two instances "
                "with the same text \"42\" are equal. Return JSON keys sorted (array of strings), "
                "equals_same_text (boolean).",
                ("sorted", "equals_same_text"),
                {"sorted": ["1", "1.0", "1e6", "2"], "equals_same_text": True},
            ),
        ),
        public_cases=(
            {"name": "numeric_42", "kind": "numeric", "value": "42", "int": 42, "long": 42, "double": 42.0},
            {"name": "equals_hash", "kind": "equals", "left": "42", "right": "42", "expected": True},
            {"name": "lexical_order", "kind": "order", "values": ["2", "1e6", "1.0", "1"], "expected": ["1", "1.0", "1e6", "2"]},
            {"name": "serialization_big_decimal", "kind": "serialization", "value": "123", "expected": "123"},
        ),
        hidden_cases=(
            {"name": "int_width_cast", "kind": "int_value", "value": "2147483648", "expected": -2147483648},
            {"name": "long_width_cast", "kind": "long_value", "value": "9223372036854775808", "expected": -9223372036854775808},
            {"name": "big_decimal_fallback", "kind": "big_decimal_fallback", "digits": 10000, "scale_value": "1e9999"},
            {"name": "invalid_int_throws", "kind": "throws_int", "value": "not-a-number"},
            {"name": "scale_error_throws", "kind": "throws_int", "value": "1e10000"},
            {"name": "length_error_throws", "kind": "throws_long", "digits": 10001},
            {"name": "constructor_flag", "kind": "flag"},
            {"name": "float_double_values", "kind": "float_double", "value": "3.5", "float": 3.5, "double": 3.5},
        ),
        hidden_tokens=(
            "return (int) Long.parseLong(value);",
            "return value.compareTo(other.value);",
            "return asBigDecimal().longValue();",
        ),
    ),
    "JA02": _catalog_entry(
        target_id="JA02",
        language_key="java",
        title="javac21 遮蔽目标：NumberLimits",
        code_function_name="NumberLimits",
        code_artifact_kind="java_class",
        masked_skeleton=(
            "package com.google.gson.internal;\n\n"
            "import java.math.BigDecimal;\n"
            "import java.math.BigInteger;\n\n"
            "public final class NumberLimits {\n"
            "    // MASKED TARGET CLASS BODY: implement the private constructor and public parse helpers.\n"
            "}"
        ),
        behavior_contract=(
            "NumberLimits is a final class in com.google.gson.internal with a private constructor. "
            "It rejects number strings longer than 10,000 characters with NumberFormatException "
            "whose message starts with 'Number string too large: ', followed by the first 30 "
            "characters and '...'. parseBigDecimal first checks length, constructs BigDecimal from "
            "the string, rejects a scale whose absolute value is at least 10,000 with "
            "NumberFormatException('Number has unsupported scale: ' + s), and returns the decimal. "
            "parseBigInteger first checks length and returns new BigInteger(s). Invalid decimal or "
            "integer text raises NumberFormatException from the JDK constructors."
        ),
        code_contract=(
            "Implement the complete public final Java class `com.google.gson.internal.NumberLimits` "
            "with package declaration, imports, private constructor, length check at 10,000 "
            "characters, public static parseBigDecimal(String) and parseBigInteger(String). "
            "Boundary 10,000-character strings are accepted; 10,001 reject. Decimal scale -9,999..9,999 "
            "is accepted; absolute scale >= 10,000 rejects with NumberFormatException whose "
            "message is 'Number has unsupported scale: ' followed by the original input text. "
            "For length rejection the message starts with 'Number string too large: ' followed "
            "by the first 30 characters and '...'. Return only the complete class source; no "
            "markdown fences. The validator compiles with javac21 using --release 8."
        ),
        l3_instruction=(
            "Return artifact_kind='java_class' and content as the complete Java class source "
            "`package com.google.gson.internal; ... public final class NumberLimits ...`."
        ),
        analysis=(
            AnalysisSpec(
                "parse_facts",
                "Compute decimal parsing and scale facts for NumberLimits.",
                "What are the scales of `parseBigDecimal(\"1.25\")` and "
                "`parseBigDecimal(\"1e9999\")`? Return JSON keys decimal_1_25_scale (integer), exp_1e9999_scale "
                "(integer).",
                ("decimal_1_25_scale", "exp_1e9999_scale"),
                {"decimal_1_25_scale": 2, "exp_1e9999_scale": -9999},
            ),
            AnalysisSpec(
                "limit_facts",
                "Determine the inclusive length boundary for NumberLimits.",
                "For `NumberLimits.parseBigDecimal`, are 10,000-character and 10,001-character "
                "strings respectively accepted and rejected? Return JSON keys length_10000_accepted "
                "(boolean), length_10001_rejected (boolean).",
                ("length_10000_accepted", "length_10001_rejected"),
                {"length_10000_accepted": True, "length_10001_rejected": True},
            ),
        ),
        public_cases=(
            {"name": "parse_decimal", "kind": "decimal", "value": "1.25"},
            {"name": "parse_bigint", "kind": "bigint", "value": "123456789012345678901234567890"},
            {"name": "length_10000_accepted", "kind": "decimal_digits_scale", "digits": 10000, "expected_scale": 0},
            {"name": "scale_9999_boundary", "kind": "decimal_scale", "values": ["1e9999", "1e-9999"], "expected_scales": [-9999, 9999]},
            {"name": "length_10001_rejected", "kind": "throws_decimal_digits", "digits": 10001, "message_prefix": "Number string too large: "},
        ),
        hidden_cases=(
            {"name": "bigint_10000_accepted", "kind": "bigint_digits", "digits": 10000},
            {"name": "bigint_10001_rejected", "kind": "throws_bigint_digits", "digits": 10001},
            {"name": "scale_10000_rejected", "kind": "throws_decimal_message", "values": ["1e10000", "1e-10000"], "expected_messages": ["Number has unsupported scale: 1e10000", "Number has unsupported scale: 1e-10000"]},
            {"name": "invalid_decimal_rejected", "kind": "throws_decimal", "value": "abc"},
            {"name": "fractional_bigint_rejected", "kind": "throws_bigint", "value": "1.2"},
        ),
        hidden_tokens=(
            "private static final int MAX_NUMBER_STRING_LENGTH = 10_000;",
            'throw new NumberFormatException("Number string too large: " + s.substring(0, 30) + "...");',
            "if (Math.abs((long) decimal.scale()) >= 10_000) {",
        ),
    ),
    "PY-01": _catalog_entry(
        target_id="PY-01",
        language_key="python",
        title="Python 3.12 遮蔽目标：click.utils.echo",
        code_function_name="echo",
        code_artifact_kind="python_function",
        masked_skeleton=(
            "def echo(\n"
            "    message: object = None,\n"
            "    file: t.IO[t.Any] | None = None,\n"
            "    nl: bool = True,\n"
            "    err: bool = False,\n"
            "    color: bool | None = None,\n"
            ") -> None:\n"
            "    # MASKED TARGET BODY: reconstruct click.utils.echo from the contract below.\n"
            "    ..."
        ),
        behavior_contract=(
            "echo writes message to file or the default text stdout/stderr, handles str, bytes, "
            "bytearray, None and other objects, appends a newline when nl is true, strips ANSI "
            "styles when should_strip_ansi indicates a non-terminal or color=False, preserves "
            "ANSI when color=True, writes bytes/bytearray through _find_binary_writer when a "
            "binary stream is attached, writes text otherwise, and always flushes. If no standard "
            "stream is attached, it returns without raising. It returns None."
        ),
        code_contract=(
            "Implement the complete Python function `def echo(message=None, file=None, nl=True, "
            "err=False, color=None) -> None` for click.utils. The validator module pre-imports "
            "typing as t and provides _default_text_stdout(), _default_text_stderr(), "
            "_find_binary_writer(file), should_strip_ansi(file, color), strip_ansi(text) and "
            "resolve_color_default(color). If file is None, select the default text stream "
            "according to err. If that helper returns None, return immediately without writing "
            "or flushing. Normalize message (str/bytes/bytearray unchanged; "
            "None -> empty str; other -> str); append '\\n' or b'\\n' when nl is true; if empty, "
            "flush and return; for bytes/bytearray use the binary writer if available (flush text "
            "stream, write, flush binary stream) and return; for text strip ANSI when requested, "
            "then write and flush. Return only the function source; no markdown fences."
        ),
        l3_instruction=(
            "Return artifact_kind='python_function' and content as the complete Python function "
            "`def echo(...): ...` only."
        ),
        analysis=(
            AnalysisSpec(
                "text_echo_facts",
                "Compute text output for echo(\"hi\") with and without a newline.",
                "For `echo(\"hi\")` to a StringIO, what string is written with nl=True and with "
                "nl=False? Return JSON keys with_newline (string), without_newline (string).",
                ("with_newline", "without_newline"),
                {"with_newline": "hi\n", "without_newline": "hi"},
            ),
            AnalysisSpec(
                "binary_echo_facts",
                "Compute lowercase hex output for bytes echo.",
                "For `echo(b\"DD\")` to a BytesIO and `echo(bytearray(b\"x\"), nl=False)` to a "
                "BytesIO, return the lowercase hex encoding of each result. Return JSON keys "
                "bytes_hex (string), bytearray_hex (string).",
                ("bytes_hex", "bytearray_hex"),
                {"bytes_hex": "44440a", "bytearray_hex": "78"},
            ),
        ),
        public_cases=(
            {"name": "text_default", "kind": "echo_text", "message": "hi", "kwargs": {}, "expected": "hi\n"},
            {"name": "text_nl_false", "kind": "echo_text", "message": "hi", "kwargs": {"nl": False}, "expected": "hi"},
            {"name": "none_message", "kind": "echo_text", "message": None, "kwargs": {}, "expected": "\n"},
            {"name": "object_int", "kind": "echo_object", "message": 42, "kwargs": {}, "expected": "42\n"},
            {"name": "ansi_strip_default", "kind": "echo_text", "message": "\u001b[31mx\u001b[39m", "kwargs": {}, "expected": "x\n"},
            {"name": "ansi_color_true", "kind": "echo_text", "message": "\u001b[31mx\u001b[39m", "kwargs": {"color": True}, "expected": "\u001b[31mx\u001b[39m\n"},
        ),
        hidden_cases=(
            {"name": "bytes_default", "kind": "echo_bytes", "message_hex": "4444", "kwargs": {}, "expected_hex": "44440a", "message_kind": "bytes"},
            {"name": "bytes_empty", "kind": "echo_bytes", "message_hex": "", "kwargs": {}, "expected_hex": "0a", "message_kind": "bytes"},
            {"name": "bytearray_nl_false", "kind": "echo_bytes", "message_hex": "78", "kwargs": {"nl": False}, "expected_hex": "78", "message_kind": "bytearray"},
            {"name": "err_stream", "kind": "echo_err", "message": "err", "kwargs": {}, "expected": "err\n"},
            {"name": "no_standard_streams", "kind": "echo_no_streams", "message": "x", "err": False},
            {"name": "flush_called", "kind": "echo_flush", "message": "x", "kwargs": {}, "expected": "x\n"},
            {"name": "binary_buffer_path", "kind": "echo_binary_buffer", "message_hex": "4444", "kwargs": {}, "expected_hex": "44440a", "message_kind": "bytes"},
        ),
        hidden_tokens=(
            "binary_file = _find_binary_writer(file)",
            "out = strip_ansi(out)",
            "case str() | bytes() | bytearray():",
        ),
    ),
    "PY-02": _catalog_entry(
        target_id="PY-02",
        language_key="python",
        title="Python 3.12 遮蔽目标：click.formatting.wrap_text",
        code_function_name="wrap_text",
        code_artifact_kind="python_function",
        masked_skeleton=(
            "def wrap_text(\n"
            "    text: str,\n"
            "    width: int = 78,\n"
            "    initial_indent: str = \"\",\n"
            "    subsequent_indent: str = \"\",\n"
            "    preserve_paragraphs: bool = False,\n"
            ") -> str:\n"
            "    # MASKED TARGET BODY: reconstruct click.formatting.wrap_text from the contract below.\n"
            "    ..."
        ),
        behavior_contract=(
            "wrap_text expands tabs, wraps text using the package TextWrapper (from ._textwrap), "
            "measures widths by visible characters via term_len so ANSI escapes do not count, "
            "never breaks after hyphens or inside a long word, and respects initial_indent and "
            "subsequent_indent. With preserve_paragraphs=False it returns wrapper.fill(text). "
            "With preserve_paragraphs=True it splits paragraphs on blank lines; a paragraph can "
            "start with a line containing the backspace marker to keep raw line breaks; paragraph "
            "indent is preserved and paragraphs are rejoined with two newlines (an empty string "
            "when there are no paragraphs). Width <= 0 raises ValueError through TextWrapper."
        ),
        code_contract=(
            "Implement the complete Python function `def wrap_text(text, width=78, "
            "initial_indent='', subsequent_indent='', preserve_paragraphs=False) -> str` for "
            "click.formatting. The validator package provides TextWrapper via ._textwrap and "
            "term_len plus strip_ansi via ._compat. Expand tabs; construct TextWrapper with "
            "width, both indents, replace_whitespace=False, break_on_hyphens=False and "
            "break_long_words=False. Handle preserve_paragraphs exactly as described (blank lines "
            "separate paragraphs, leading whitespace determines indent, a first stripped line of "
            "backspace marks a raw paragraph, raw paragraphs use wrapper.indent_only, wrapped "
            "paragraphs use wrapper.fill with wrapper.extra_indent, and output joins paragraphs "
            "with two newlines). Return only the function source; no markdown fences."
        ),
        l3_instruction=(
            "Return artifact_kind='python_function' and content as the complete Python function "
            "`def wrap_text(...): ...` only."
        ),
        analysis=(
            AnalysisSpec(
                "simple_wrap_facts",
                "Compute wrapped lines for wrap_text(\"one two three\", width=7).",
                "For `wrap_text(\"one two three\", width=7)`, return splitlines() as an array of "
                "strings. Return JSON key lines (array of strings).",
                ("lines",),
                {"lines": ["one two", "three"]},
            ),
            AnalysisSpec(
                "ansi_wrap_facts",
                "Determine whether ANSI styling is preserved and visible width is used.",
                "For `wrap_text(\"\\x1b[31mabcdef\\x1b[0m\", width=4)`, the visible word exceeds the "
            "width. Determine the line count and whether ANSI escapes remain. Return JSON keys line_count "
                "(integer), preserved_ansi (boolean).",
                ("line_count", "preserved_ansi"),
                {"line_count": 1, "preserved_ansi": True},
            ),
        ),
        public_cases=(
            {"name": "wrap_basic", "kind": "wrap", "text": "hello world", "width": 5, "expected": "hello\nworld"},
            {"name": "wrap_hyphenated_word", "kind": "wrap", "text": "Add --avoid-motorways to stay on country roads.", "width": 20, "expected": "Add\n--avoid-motorways to\nstay on country\nroads."},
            {"name": "wrap_indents", "kind": "wrap", "text": "hi there", "width": 20, "initial_indent": "-> ", "subsequent_indent": "   ", "expected": "-> hi there"},
            {"name": "wrap_ansi_long_word", "kind": "wrap", "text": "\u001b[31mabcdef\u001b[0m", "width": 4, "expected": "\u001b[31mabcdef\u001b[0m"},
            {"name": "wrap_preserve_paragraphs", "kind": "wrap", "text": "a b\n\nc d", "width": 3, "preserve_paragraphs": True, "expected": "a b\n\nc d"},
        ),
        hidden_cases=(
            {"name": "wrap_one_two_three", "kind": "wrap", "text": "one two three", "width": 7, "expected": "one two\nthree"},
            {"name": "wrap_long_word", "kind": "wrap", "text": "Visit Llanfairpwllgwyngyll in Wales.", "width": 10, "expected": "Visit\nLlanfairpwllgwyngyll\nin Wales."},
            {"name": "wrap_subsequent_indent", "kind": "wrap", "text": "one two three four", "width": 12, "subsequent_indent": "  ", "expected": "one two\n  three four"},
            {"name": "wrap_two_paragraphs", "kind": "wrap", "text": "first para\nstill first\n\nsecond para here", "width": 10, "preserve_paragraphs": True, "expected": "first para\nstill\nfirst\n\nsecond\npara here"},
            {"name": "wrap_width_zero_raises", "kind": "wrap_raises", "text": "x", "width": 0},
        ),
        hidden_tokens=(
            "break_on_hyphens=False,",
            "break_long_words=False,",
            'with wrapper.extra_indent(" " * indent):',
        ),
    ),
    "RS-FD-01": _catalog_entry(
        target_id="RS-FD-01",
        language_key="rust",
        title="rustc1.75 遮蔽目标：write_sanitized",
        code_function_name="write_sanitized",
        code_artifact_kind="rust_function",
        masked_skeleton=(
            "pub fn write_sanitized(f: &mut std::fmt::Formatter<'_>, raw: &str) -> std::fmt::Result {\n"
            "    // MASKED TARGET BODY: reconstruct this function from the contract below.\n"
            "    todo!()\n"
            "}"
        ),
        behavior_contract=(
            "write_sanitized iterates raw chars and writes a sanitized representation to the "
            "formatter. The support harness supplies needs_escape(c): it preserves horizontal tab "
            "and normal Unicode, and marks control/format/bidi/zero-width/line-separator/BOM/"
            "interlinear/tag characters for escaping. Escaped values <= 0xFF are written as "
            "uppercase two-digit hex prefixed by a literal backslash-x; values > 0xFF are written "
            "as uppercase four-digit hex inside literal backslash-u-braces. All other chars are "
            "written unchanged via Formatter::write_char. The function returns Ok(()) on success."
        ),
        code_contract=(
            "Implement `pub fn write_sanitized(f: &mut std::fmt::Formatter<'_>, raw: &str) -> "
            "std::fmt::Result` as a complete Rust function. Iterate raw.chars(); when "
            "needs_escape(c) is true, cast c as u32 and write \\xXX uppercase for values <= 0xFF, "
            "otherwise write \\u{XXXX} uppercase; for other chars call f.write_char(c). The "
            "validator harness supplies needs_escape and imports std::fmt::{Display, Formatter, "
            "Write}. Return only the function source; no markdown fences."
        ),
        l3_instruction=(
            "Return artifact_kind='rust_function' and content as the complete Rust function "
            "`pub fn write_sanitized(...) -> std::fmt::Result { ... }` only."
        ),
        analysis=(
            AnalysisSpec(
                "safe_unicode_facts",
                "Compute write_sanitized output for safe Unicode and tab inputs.",
                "For `write_sanitized` applied to \"résumé.pdf\" and \"a\\tb\", report the exact "
                "rendered strings. Return JSON keys resume (string), tab (string).",
                ("resume", "tab"),
                {"resume": "résumé.pdf", "tab": "a\tb"},
            ),
            AnalysisSpec(
                "escape_facts",
                "Compute write_sanitized escape spelling for ESC, RLO, and DEL.",
                "For input U+001B, U+202E and U+007F, report the exact escaped text using uppercase "
                "hex and literal backslashes. Return JSON keys esc (string), bidi (string), del (string).",
                ("esc", "bidi", "del"),
                {"esc": "\\x1B", "bidi": "\\u{202E}", "del": "\\x7F"},
            ),
        ),
        public_cases=(
            {"name": "safe_content", "pairs": [["hello.txt", "hello.txt"], ["résumé.pdf", "résumé.pdf"], ["文档.txt", "文档.txt"], ["🦀.rs", "🦀.rs"], ["a\tb", "a\tb"], ["a\uFFFDb", "a\uFFFDb"]]},
            {"name": "control_escapes", "pairs": [["\u009b31m", "\\x9B31m"], ["a\u007fb", "a\\x7Fb"], ["a\u0000b", "a\\x00b"], ["a\u0007b", "a\\x07b"], ["A\rFAKE", "A\\x0DFAKE"]]},
            {"name": "bidi_zero_width", "pairs": [["safe\u202efil\u202dgnp.exe", "safe\\u{202E}fil\\u{202D}gnp.exe"], ["a\u200bb", "a\\u{200B}b"], ["\ufeffname", "\\u{FEFF}name"], ["A\u2028B", "A\\u{2028}B"]]},
            {"name": "terminal_injection", "pairs": [["innocent\u001b]52;c;cHduZWQ=\u001b\\.txt", "innocent\\x1B]52;c;cHduZWQ=\\x1B\\.txt"], ["phish\u001b]8;;https:evil.example\u001b\\phony.txt", "phish\\x1B]8;;https:evil.example\\x1B\\phony.txt"]]},
        ),
        hidden_cases=(
            {"name": "c1_csi_osc", "pairs": [["\u009d0;pwned\u009c", "\\x9D0;pwned\\x9C"]]},
            {"name": "soft_hyphen_and_mongolian", "pairs": [["a\u00adb", "a\\xADb"], ["a\u180eb", "a\\u{180E}b"]]},
            {"name": "interlinear_and_tags", "pairs": [["a\ufff9b", "a\\u{FFF9}b"], ["a\U000e0001b", "a\\u{E0001}b"]]},
            {"name": "line_paragraph_separators", "pairs": [["A\u2029B", "A\\u{2029}B"]]},
            {"name": "escape_preserves_information", "pairs": [["name\u001bX\u0007Y.txt", "name\\x1BX\\x07Y.txt"]]},
        ),
        hidden_tokens=(
            'write!(f, "\\\\x{v:02X}")?;',
            'write!(f, "\\\\u{{{v:04X}}}")?;',
            "f.write_char(c)?;",
        ),
    ),
    "RS-FD-02": _catalog_entry(
        target_id="RS-FD-02",
        language_key="rust",
        title="rustc1.75 遮蔽目标：basename",
        code_function_name="basename",
        code_artifact_kind="rust_function",
        masked_skeleton=(
            "pub fn basename(path: &Path) -> &OsStr {\n"
            "    // MASKED TARGET BODY: reconstruct this function from the contract below.\n"
            "    todo!()\n"
            "}"
        ),
        behavior_contract=(
            "basename returns the final component of path when one exists, otherwise returns the "
            "whole path as an OsStr. It borrows without allocating, preserves Unicode, trailing "
            "dot names such as .b., and returns .. and the empty path unchanged when Path has no "
            "file_name component."
        ),
        code_contract=(
            "Implement `pub fn basename(path: &Path) -> &OsStr` as a complete Rust function. "
            "Return the path's final component when present; otherwise return the path as an "
            "OsStr. Do not allocate or change the path. The validator harness imports "
            "std::ffi::OsStr and std::path::Path. Return only the function source; no markdown fences."
        ),
        l3_instruction=(
            "Return artifact_kind='rust_function' and content as the complete Rust function "
            "`pub fn basename(path: &Path) -> &OsStr { ... }` only."
        ),
        analysis=(
            AnalysisSpec(
                "normal_path_facts",
                "Compute basename for ordinary relative paths.",
                "For `basename(\"dir/foo.txt\")` and `basename(\"foo.txt\")`, report the returned "
                "strings. Return JSON keys nested (string), simple (string).",
                ("nested", "simple"),
                {"nested": "foo.txt", "simple": "foo.txt"},
            ),
            AnalysisSpec(
                "boundary_path_facts",
                "Compute basename for empty, parent-dir, and Unicode paths.",
                "For `basename(\"\")`, `basename(\"..\")` and `basename(\"dir/💖.txt\")`, report the "
                "returned strings. Return JSON keys empty (string), parent (string), unicode (string).",
                ("empty", "parent", "unicode"),
                {"empty": "", "parent": "..", "unicode": "💖.txt"},
            ),
        ),
        public_cases=(
            {"name": "normal_paths", "pairs": [["foo.txt", "foo.txt"], ["dir/foo.txt", "foo.txt"]]},
            {"name": "empty_and_parent", "pairs": [["", ""], ["..", ".."]]},
            {"name": "unicode_and_trailing_dot", "pairs": [["dir/💖.txt", "💖.txt"], ["a/.b.", ".b."]]},
        ),
        hidden_cases=(
            {"name": "trailing_slash", "pairs": [["foo/bar/", "bar"]]},
            {"name": "root_path", "pairs": [["/", "/"]]},
            {"name": "dot_path", "pairs": [[".", "."]]},
            {"name": "dot_prefix", "pairs": [["./foo.txt", "foo.txt"]]},
            {"name": "parent_component", "pairs": [["a/b/..", "a/b/.."]]},
            {"name": "hidden_name", "pairs": [[".hidden", ".hidden"]]},
        ),
        hidden_tokens=(
            "path.file_name().unwrap_or(path.as_os_str())",
        ),
    ),
    "TS-ZOD-01": _catalog_entry(
        target_id="TS-ZOD-01",
        language_key="typescript",
        title="Node22+tsc5.9 遮蔽目标：nanoidOfLength / $ZodNanoID",
        code_function_name="nanoidOfLength",
        code_artifact_kind="typescript_segments",
        segment_names=("nanoidOfLength", "$ZodNanoID"),
        masked_skeleton=(
            "===SEGMENT nanoidOfLength===\n"
            "export function nanoidOfLength(length: number): RegExp {\n"
            "  // MASKED TARGET BODY\n"
            "  throw new Error(\"masked\");\n"
            "}\n"
            "===END_SEGMENT nanoidOfLength===\n"
            "===SEGMENT $ZodNanoID===\n"
            "export const $ZodNanoID: core.$constructor<$ZodNanoID> = /*@__PURE__*/ core.$constructor(\n"
            "  \"$ZodNanoID\",\n"
            "  (inst, def): void => {\n"
            "    // MASKED TARGET BODY\n"
            "  }\n"
            ");\n"
            "===END_SEGMENT $ZodNanoID==="
        ),
        behavior_contract=(
            "nanoidOfLength(length) returns an anchored RegExp matching exactly `length` characters "
            "from the alphabet A-Z, a-z, 0-9, underscore and hyphen. $ZodNanoID is a Zod constructor "
            "named '$ZodNanoID'. When def.length is defined it must be a positive integer; otherwise "
            "it throws Error('Invalid nanoid length: ' + value). If def.pattern is absent, it is set "
            "to the default 21-character nanoid regex when def.length is undefined, or to "
            "regexes.nanoidOfLength(def.length) otherwise. The constructor finally calls "
            "$ZodStringFormat.init(inst, def). An existing def.pattern is preserved."
        ),
        code_contract=(
            "Return exactly two TypeScript segment blocks using the exact markers shown in the "
            "masked skeleton. Segment `nanoidOfLength` must be a complete `export function "
            "nanoidOfLength(length: number): RegExp` returning the anchored alphabet regex. "
            "Segment `$ZodNanoID` must be a complete `export const $ZodNanoID: "
            "core.$constructor<$ZodNanoID> = /*@__PURE__*/ core.$constructor(\"$ZodNanoID\", "
            "(inst, def): void => { ... });` implementing the length validation, default/custom "
            "pattern assignment, preservation of an existing pattern, and $ZodStringFormat.init. "
            "The segments compile in separate modules: nanoidOfLength in regexes.ts and "
            "$ZodNanoID in schemas.ts. In schemas.ts, core and regexes are namespace imports, "
            "while $ZodStringFormat.init(inst, def) is a local helper. Read the custom regex "
            "factory through regexes.nanoidOfLength and the default through regexes.nanoid. "
            "A defined length must be a positive integer. Otherwise throw Error with the prefix "
            "'Invalid nanoid length: ' followed by the supplied length. "
            "Assign the pattern on the original def and pass that same object to init. "
            "RegExp.source is observable: use the default regex's alphabet ordering and spelling "
            "(lowercase range, uppercase range, digit range, underscore, hyphen) with the requested "
            "length. Output only the two segment blocks; no fences."
        ),
        l3_instruction=(
            "Return artifact_kind='typescript_segments' and content containing exactly two blocks "
            "marked ===SEGMENT nanoidOfLength=== ... ===END_SEGMENT nanoidOfLength=== and "
            "===SEGMENT $ZodNanoID=== ... ===END_SEGMENT $ZodNanoID===."
        ),
        analysis=(
            AnalysisSpec(
                "length_facts",
                "Compute nanoid length matching facts for the public regex.",
                "For `nanoidOfLength(64)`, does a 64-character alphabet string match and does it "
                "reject a 21-character alphabet string? Is the default length 21? Return JSON keys "
                "matches_64 (boolean), rejects_short_64 (boolean), default_21 (boolean).",
                ("matches_64", "rejects_short_64", "default_21"),
                {"matches_64": True, "rejects_short_64": True, "default_21": True},
            ),
            AnalysisSpec(
                "validation_facts",
                "Determine accepted and rejected nanoid length values.",
                "Evaluate `z.nanoid` for lengths 0, -1, 1.5, and positive integers. "
                "Return JSON keys rejects_zero (boolean), rejects_negative (boolean), "
                "rejects_fraction (boolean), accepts_positive_integer (boolean).",
                ("rejects_zero", "rejects_negative", "rejects_fraction", "accepts_positive_integer"),
                {"rejects_zero": True, "rejects_negative": True, "rejects_fraction": True, "accepts_positive_integer": True},
            ),
        ),
        public_cases=(
            {"name": "regex_64_match", "kind": "regex", "length": 64, "sample": "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_", "match": True},
            {"name": "regex_64_reject_short", "kind": "regex", "length": 64, "sample": "lfNZluvAxMkf7Q8C5H-QS", "match": False},
            {"name": "regex_64_reject_bad_char", "kind": "regex", "length": 64, "sample": "A" * 63 + "!", "match": False},
            {"name": "zod_default_21", "kind": "nano_id", "length": None, "pattern": "^[a-zA-Z0-9_-]{21}$", "sample": "lfNZluvAxMkf7Q8C5H-QS", "accept": True},
            {"name": "zod_custom_10", "kind": "nano_id", "length": 10, "pattern": "^[a-zA-Z0-9_-]{10}$", "sample": "IRFa-VaY2b", "accept": True},
            {"name": "zod_custom_64", "kind": "nano_id", "length": 64, "pattern": "^[a-zA-Z0-9_-]{64}$", "sample": "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_", "accept": True},
        ),
        hidden_cases=(
            {"name": "zod_throws_zero", "kind": "nano_id_throws", "length": 0, "message": "Invalid nanoid length: 0"},
            {"name": "zod_throws_negative", "kind": "nano_id_throws", "length": -1, "message": "Invalid nanoid length: -1"},
            {"name": "zod_throws_fraction", "kind": "nano_id_throws", "length": 1.5, "message": "Invalid nanoid length: 1.5"},
            {"name": "zod_preserves_existing_pattern", "kind": "nano_id_existing_pattern", "length": 10, "pattern": "^fixed$"},
            {"name": "zod_mismatch_length_rejected", "kind": "nano_id", "length": 10, "pattern": "^[a-zA-Z0-9_-]{10}$", "sample": "too-short", "accept": False},
        ),
        hidden_tokens=(
            "return new RegExp(`^[a-zA-Z0-9_-]{${length}}$`);",
            "!Number.isInteger(def.length) || def.length < 1",
            "throw new Error(`Invalid nanoid length: ${def.length}`);",
            "def.pattern ??= def.length === undefined ? regexes.nanoid : regexes.nanoidOfLength(def.length);",
        ),
    ),
    "TS-ZOD-02": _catalog_entry(
        target_id="TS-ZOD-02",
        language_key="typescript",
        title="Node22+tsc5.9 遮蔽目标：$ZodCheckMinLength / codePointLength",
        code_function_name="$ZodCheckMinLength",
        code_artifact_kind="typescript_segments",
        segment_names=("$ZodCheckMinLength", "codePointLength"),
        masked_skeleton=(
            "===SEGMENT $ZodCheckMinLength===\n"
            "export const $ZodCheckMinLength: core.$constructor<$ZodCheckMinLength> = /*@__PURE__*/ core.$constructor(\n"
            "  \"$ZodCheckMinLength\",\n"
            "  (inst, def) => {\n"
            "    // MASKED TARGET BODY\n"
            "  }\n"
            ");\n"
            "===END_SEGMENT $ZodCheckMinLength===\n"
            "===SEGMENT codePointLength===\n"
            "export function codePointLength(str: string): number {\n"
            "  // MASKED TARGET BODY\n"
            "  return 0;\n"
            "}\n"
            "===END_SEGMENT codePointLength==="
        ),
        behavior_contract=(
            "codePointLength(str) returns the number of Unicode code points in str: a surrogate "
            "pair counts once, a lone surrogate counts once, and a fast path returns UTF-16 length "
            "when no high surrogate is present. $ZodCheckMinLength is a Zod constructor named "
            "'$ZodCheckMinLength'. It calls $ZodCheck.init(inst, def), sets the default "
            "inst._zod.def.when via _whenHasLength when absent, and installs inst._zod.check. For "
            "a string input whose UTF-16 length is between def.minimum and def.minimum*2 exclusive, "
            "the check uses util.codePointLength(input) to count; otherwise it uses input.length. "
            "If the count is at least def.minimum it returns; otherwise it computes origin with "
            "util.getLengthableOrigin(input) and pushes an issue with code 'too_small', minimum, "
            "inclusive true, input, inst, and continue = !def.abort."
        ),
        code_contract=(
            "Return exactly two TypeScript segment blocks using the exact markers shown in the "
            "masked skeleton. Segment `$ZodCheckMinLength` must be a complete `export const "
            "$ZodCheckMinLength: core.$constructor<$ZodCheckMinLength> = /*@__PURE__*/ "
            "core.$constructor(\"$ZodCheckMinLength\", (inst, def) => { ... });`. Segment "
            "`codePointLength` must be a complete `export function codePointLength(str: string): "
            "number { ... }`. The segments compile separately in checks.ts and util.ts. In "
            "checks.ts the constructor initializer receives (inst, def). The local helper "
            "$ZodCheck.init(inst, def) initializes inst._zod.def and inst._zod.check. The local "
            "_whenHasLength(payload: { value: any }): boolean is a predicate to use as the "
            "default inst._zod.def.when. Install the check on inst._zod.check. Its payload "
            "contains value and issues. For strings, use util.codePointLength when UTF-16 "
            "length is at least the minimum and below twice the minimum. Otherwise use the "
            "input length, including for arrays. Below the minimum append a too_small issue with "
            "minimum, inclusive set to true, input, inst, origin from util.getLengthableOrigin(input), and "
            "continue true unless def.abort is truthy. In util.ts, highSurrogate is a local "
            "RegExp, and a surrogate pair or lone surrogate each counts as one code point. "
            "Output only the two segment blocks; no fences."
        ),
        l3_instruction=(
            "Return artifact_kind='typescript_segments' and content containing exactly two blocks "
            "marked ===SEGMENT $ZodCheckMinLength=== ... ===END_SEGMENT $ZodCheckMinLength=== and "
            "===SEGMENT codePointLength=== ... ===END_SEGMENT codePointLength===."
        ),
        analysis=(
            AnalysisSpec(
                "codepoint_facts",
                "Compute codePointLength for emoji, lone surrogate, and combining mark.",
                "For `codePointLength(\"😀😀😀😀😀\")`, `codePointLength(\"\\uD83D\")`, and "
                "`codePointLength(\"e\\u0301\")`, report the integer counts. Return JSON keys five_emoji "
                "(integer), lone_surrogate (integer), combining (integer).",
                ("five_emoji", "lone_surrogate", "combining"),
                {"five_emoji": 5, "lone_surrogate": 1, "combining": 2},
            ),
            AnalysisSpec(
                "min_length_facts",
                "Compute string min-length acceptance for code-point counting.",
                "For `z.string().min(5)`, is a string of five emoji accepted and is a string of "
                "four emoji rejected? For `z.string().min(0)`, is the empty string accepted? "
                "Return JSON keys five_accepted "
                "(boolean), four_rejected (boolean), empty_min0_accepted (boolean).",
                ("five_accepted", "four_rejected", "empty_min0_accepted"),
                {"five_accepted": True, "four_rejected": True, "empty_min0_accepted": True},
            ),
        ),
        public_cases=(
            {"name": "codepoint_ascii", "kind": "codepoint", "text": "abcdef", "expected": 6},
            {"name": "codepoint_five_emoji", "kind": "codepoint", "text": "😀😀😀😀😀", "expected": 5},
            {"name": "codepoint_lone_surrogate", "kind": "codepoint", "text": "\uD83D", "expected": 1},
            {"name": "min_accept_five_emoji", "kind": "min_check", "minimum": 5, "value": "😀😀😀😀😀", "expect_issues": 0},
            {"name": "min_reject_four_emoji", "kind": "min_check", "minimum": 5, "value": "😀😀😀😀", "expect_issues": 1, "expected_origin": "string"},
            {"name": "min_accept_empty_zero", "kind": "min_check", "minimum": 0, "value": "", "expect_issues": 0},
            {"name": "min_reject_short_ascii", "kind": "min_check", "minimum": 5, "value": "abcd", "expect_issues": 1, "expected_origin": "string"},
        ),
        hidden_cases=(
            {"name": "codepoint_empty", "kind": "codepoint", "text": "", "expected": 0},
            {"name": "codepoint_combining", "kind": "codepoint", "text": "e\u0301", "expected": 2},
            {"name": "codepoint_zwj_family", "kind": "codepoint", "text": "👩\u200D🍼", "expected": 3},
            {"name": "min_accept_exact_ascii", "kind": "min_check", "minimum": 5, "value": "abcde", "expect_issues": 0},
            {"name": "min_array_units", "kind": "min_check", "minimum": 3, "value": [1, 2, 3], "expect_issues": 0},
            {"name": "min_abort_continue_false", "kind": "min_check", "minimum": 2, "value": "a", "expect_issues": 1, "abort": True, "expected_origin": "string", "expected_continue": False},
        ),
        hidden_tokens=(
            "if (length >= def.minimum) return;",
            "units >= def.minimum && units < def.minimum * 2",
            "(str.charCodeAt(i) & 0xfc00) === 0xd800 && (str.charCodeAt(i + 1) & 0xfc00) === 0xdc00",
            "payload.issues.push(",
        ),
    ),
}


# ---------------------------------------------------------------------------
# Expansion task specification and guide builders
# ---------------------------------------------------------------------------

@dataclass
class ExpansionTaskSpec:
    task_id: str
    kind: str
    title: str
    language_key: str
    language: str
    target_id: str
    root_contract: str
    root_requirement: str
    root_constraints: tuple[str, ...]
    root_reads: tuple[str, ...]
    root_writes: tuple[str, ...]
    root_inputs: tuple[Port, ...]
    analysis: tuple[AnalysisSpec, ...]
    has_identity: bool
    identity_contract: str
    identity_expected_fact: str | None
    code_contract: str
    code_artifact_kind: str
    code_function_name: str
    public_cases: tuple[dict, ...]
    hidden_cases: tuple[dict, ...]
    oracle: Callable[[str, Mapping[str, Any]], dict] | None
    oracle_context: Mapping[str, Any]
    local_git_region: bool
    source_refs: tuple[str, ...]
    hidden_tokens: tuple[str, ...]
    l0_project_fact: str | None
    l0_artifact_value: Mapping[str, Any] | None
    l3_instruction: str
    segment_names: tuple[str, ...]
    validator: _LanguageValidator
    provenance: Mapping[str, Any]
    toolchain_requirement: str
    masked_skeleton: str

    @property
    def analysis_ports(self) -> tuple[str, ...]:
        return tuple(item.port for item in self.analysis)

    @property
    def analysis_by_port(self) -> dict[str, AnalysisSpec]:
        return {item.port: item for item in self.analysis}


def build_validators(toolchains: ToolchainRegistry) -> dict[str, _LanguageValidator]:
    return {
        "go": GoValidator(toolchains),
        "java": JavaValidator(toolchains),
        "python": PythonValidator(toolchains),
        "rust": RustValidator(toolchains),
        "typescript": TypeScriptValidator(toolchains),
    }


def _root_analysis_text(spec: ExpansionTaskSpec) -> str:
    lines = []
    for index, item in enumerate(spec.analysis, 1):
        types = json.dumps(item.json_field_types(), ensure_ascii=False, sort_keys=True)
        lines.append(
            f"{index}) Port `{item.port}`: {item.question} "
            f"Required JSON keys/types: {types}."
        )
    return "\n".join(lines)


def build_expansion_specs(
    records: Sequence[TargetRecord] | None = None,
    *,
    toolchains: ToolchainRegistry | None = None,
    target_ids: Sequence[str] | None = None,
) -> list[ExpansionTaskSpec]:
    records = list(load_target_records() if records is None else records)
    if target_ids is not None:
        wanted = set(target_ids)
        unknown = wanted - {record.target_id for record in records}
        if unknown:
            raise ExpansionConfigurationError(f"unknown target IDs: {sorted(unknown)}")
        records = [record for record in records if record.target_id in wanted]
    registry = toolchains or ToolchainRegistry()
    validators = build_validators(registry)
    specs: list[ExpansionTaskSpec] = []
    for record in records:
        entry = TARGET_CATALOG.get(record.target_id)
        if entry is None:
            raise ExpansionConfigurationError(f"no catalog profile for target {record.target_id}")
        profile_key = LANGUAGE_PROFILE_KEYS[record.language_key]
        if entry["language_key"] != profile_key:
            raise ExpansionConfigurationError(
                f"catalog language mismatch for {record.target_id}: "
                f"{entry['language_key']} != {profile_key}"
            )
        language = registry.get(profile_key)
        paths = ", ".join(record.paths) if record.paths else "(manifest path)"
        symbols = ", ".join(record.symbols) if record.symbols else "(manifest symbol)"
        root_constraints = COMMON_CONSTRAINTS + (
            f"Approved source repository: {record.repo} at pinned commit {record.commit}.",
            "The masked target body must never appear in any L1 or L2 teacher projection.",
            f"Validator toolchain requirement: {language.requirement}; target language {record.language}.",
        )
        root_contract = (
            f"EXP-10 target {record.target_id}: reconstruct the masked real repository "
            f"target from the approved source `{record.repo}` (pinned commit in metadata).\n"
            f"Source path(s): {paths}. Source symbol(s): {symbols}.\n\n"
            "Behavior requirements:\n"
            + entry["behavior_contract"] + "\n\n"
            "Masked target segment (the original target body is hidden and must be reconstructed):\n"
            f"```{entry['language_key']}\n{entry['masked_skeleton']}\n```\n\n"
            "Public analysis questions (answer in L2 binding JSON; expected answers are not shown):\n"
            + _root_analysis_text_for_entry(entry) + "\n\n"
            "The implement child must implement the code contract supplied in "
            "required_children[implement].contract_requirement; the code node output is validated "
            "with an independent target-level harness using the real local toolchain. "
            "The identity child must retrieve the exact commit_id fact through an L0 gap because "
            "the value is intentionally absent from every L2 projection."
        )
        analysis = tuple(entry["analysis"])
        code_contract = entry["code_contract"]
        masked_skeleton = entry["masked_skeleton"]
        target_id = record.target_id
        task_id = f"exp10:{target_id}"
        validator = validators[profile_key]
        spec = ExpansionTaskSpec(
            task_id=task_id,
            kind=f"exp10_{profile_key}_masked_target",
            title=f"EXP10/{target_id} {entry['title']}",
            language_key=profile_key,
            language=record.language,
            target_id=target_id,
            root_contract=root_contract,
            root_requirement=(
                f"Reconstruct and independently verify the masked real target {target_id} "
                f"from {record.repo} through the node-level expansion pipeline."
            ),
            root_constraints=root_constraints,
            root_reads=("task-input", "masked-source", "approved-source-metadata"),
            root_writes=("code-artifact",),
            root_inputs=(Port("commit_id", "string"),),
            analysis=analysis,  # type: ignore[arg-type]
            has_identity=True,
            identity_contract=(
                "Provide the exact full 40-hex commit id for the source target described by the "
                "task. The `commit_id` input value is not present in this projection. If it is "
                "absent, do not guess: return kind='gap' with input_port='commit_id'. After an "
                "exact L0 fact arrives, bind `identity_facts` to a JSON string containing that "
                "commit_id."
            ),
            identity_expected_fact=record.commit,
            code_contract=code_contract,
            code_artifact_kind=entry["code_artifact_kind"],
            code_function_name=entry["code_function_name"],
            public_cases=entry["public_cases"],
            hidden_cases=entry["hidden_cases"],
            oracle=None,
            oracle_context={"target_id": target_id, "language": record.language},
            local_git_region=False,
            source_refs=(
                f"repo:{record.repo}@{record.commit}",
                *[f"path:{path}" for path in record.paths],
                f"manifest:{record.manifest_path}",
            ),
            hidden_tokens=entry["hidden_tokens"],
            l0_project_fact="commit_id",
            l0_artifact_value={"commit_id": record.commit},
            l3_instruction=entry["l3_instruction"],
            segment_names=tuple(entry.get("segment_names") or ()),
            validator=validator,
            provenance=record.summary(),
            toolchain_requirement=language.requirement,
            masked_skeleton=masked_skeleton,
        )
        spec.oracle = _make_oracle(spec)
        specs.append(spec)
    return specs


def _root_analysis_text_for_entry(entry: Mapping[str, Any]) -> str:
    lines = []
    for index, item in enumerate(entry["analysis"], 1):
        types = json.dumps(item.json_field_types(), ensure_ascii=False, sort_keys=True)
        lines.append(
            f"{index}) Port `{item.port}`: {item.question} "
            f"Required JSON keys/types: {types}."
        )
    return "\n".join(lines)


def _make_oracle(spec: ExpansionTaskSpec) -> Callable[[str, Mapping[str, Any]], dict]:
    def oracle(content: str, context: Mapping[str, Any]) -> dict:
        result = spec.validator.validate(spec, content, public_only=False)
        result["status"] = "PASS" if result.get("verdict") == "PASS" else "FAIL"
        result["target_id"] = spec.target_id
        result["oracle_scope"] = "independent target-level hidden cases"
        result["training_eligible"] = False
        result["production_enabled"] = False
        return result

    return oracle


def _add_expansion_guide_fields(guide: dict) -> dict:
    value = copy.deepcopy(guide)
    value["field_json_types"] = copy.deepcopy(FIELD_JSON_TYPES)
    value["json_type_rule"] = (
        "Use the exact JSON types in field_json_types: objects are JSON objects with exactly the "
        "listed keys, arrays are JSON arrays, strings are non-empty JSON strings, and only the "
        "four root analysis atomicity fields may be JSON null."
    )
    value["acceptance_coverage_rule"] = ACCEPTANCE_COVERAGE_RULE
    value["check_rule"] = str(value.get("check_rule", "")) + " " + ACCEPTANCE_COVERAGE_RULE
    value["feedback_fix_rule"] = FEEDBACK_FIX_RULE
    value["atomicity_rule"] = str(value.get("atomicity_rule", "")) + " " + ATOMICITY_RULE
    return value


def _expansion_guide_root(spec: ExpansionTaskSpec) -> dict:
    return _add_expansion_guide_fields(rd09._guide_root(spec))


def _expansion_guide_recursive(spec: ExpansionTaskSpec, parent: Node) -> dict:
    guide = _add_expansion_guide_fields(rd09._guide_recursive(spec, parent))
    guide["feedback_contract"] = (
        "Read previous_rejection or revision_feedback item by item. Each item names one exact "
        "JSON field and its fix. Apply every fix, retain existing node_id and obligations "
        "unchanged, and keep the exact JSON types in field_json_types."
    )
    return guide



# Input fields only. The local validators still receive the original cases.
_PUBLIC_CASE_INPUTS = frozenset({
    "name", "kind", "args", "n", "value", "values", "left", "right", "digits",
    "kwargs", "text", "width", "initial_indent", "subsequent_indent",
    "preserve_paragraphs", "length", "sample", "minimum",
})


def _public_case_inputs(case: Mapping[str, Any]) -> dict:
    value = {key: copy.deepcopy(item) for key, item in case.items() if key in _PUBLIC_CASE_INPUTS}
    if str(case.get("kind", "")).startswith("echo_") and "message" in case:
        value["message"] = case["message"]
    if "pairs" in case:
        value["inputs"] = [item for item, _ in case["pairs"]]
    return value


def _public_check_evidence(spec: ExpansionTaskSpec, result: Mapping[str, Any]) -> dict:
    """Project observations for L2/L3 without compiler dumps of generated checks."""
    def visible_text(text: str) -> str:
        for token in spec.hidden_tokens:
            if token:
                text = text.replace(token, "[omitted]")
        return text

    failures = []
    for failure in result["failures"]:
        detail = failure["detail"]
        if spec.language_key == "java" and failure["name"] == "compile":
            # Even javac's public-mode compile sees the full Java harness.
            detail = re.sub(
                r"^[^\n]*\bExpansionHarness\.java:\d+:[\s\S]*?(?=^[^\n]*\.java:\d+:|\Z)",
                "Generated Java harness could not compile against the candidate API. "
                "Check the declared visibility and parameter types.\n",
                detail, flags=re.MULTILINE,
            )
        if spec.language_key == "python" and detail.startswith("got="):
            # The Python harness logs both sides of its comparison for internal review.
            detail = detail.partition(" expected")[0]
        failures.append({"name": failure["name"], "detail": visible_text(detail)})
    evidence = {
        key: result[key] for key in (
            "verdict", "passed", "total", "checks", "artifact_kind", "artifact_kind_matches",
        )
    }
    evidence["compile"] = {"status": result["compile"]["status"]}
    evidence["failures"] = failures
    if result.get("candidate_locations"):
        evidence["candidate_locations"] = [
            {key: visible_text(value) if isinstance(value, str) else value for key, value in location.items()}
            for location in result["candidate_locations"]
        ]
    return evidence


def _ensure_field_fix(issue: str, *, stage: str) -> str:
    """Guarantee every L1 precheck finding carries an executable field fix."""
    text = str(issue).strip()
    if "fix:" in text.lower():
        return text
    if "analysis stage must be non-atomic" in text:
        return (
            text
            + "; fix: set atomicity.local_responsibility, atomicity.bounded_context, "
              "atomicity.separable_contract and atomicity.independently_verifiable to JSON null "
              "(role=analysis at root is non-atomic; keep all four fields present with JSON null values)"
        )
    return (
        text
        + "; fix: correct the exact JSON field named in this finding to the required JSON "
          "type/value in required_structure.field_json_types (stage=" + stage + ")"
    )


def _root_node(spec: ExpansionTaskSpec) -> Node:
    return rd09._root_node(spec)


# ---------------------------------------------------------------------------
# Budget reservation (rolling, strict per-task cap)
# ---------------------------------------------------------------------------

def plan_task_allocation(
    remaining_budget: int,
    pending_tasks: int,
    used_for_current: int = 0,
    *,
    per_task_cap: int = PER_TASK_SCHOOL_CALL_LIMIT,
) -> int:
    """Reserve a fair rolling allowance for the next task.

    Every pending task keeps at least its fair share (capped at 12), while unused
    calls from completed tasks roll into the common remaining pool.  A task never
    receives more than ``per_task_cap`` total calls (including prior attempts).
    """
    if pending_tasks <= 0 or remaining_budget <= 0 or per_task_cap <= 0:
        return 0
    room = max(0, per_task_cap - max(0, int(used_for_current)))
    if room == 0:
        return 0
    fair_share = remaining_budget // pending_tasks
    if fair_share <= 0:
        return min(room, 1)
    reserve_per_remaining = min(per_task_cap, fair_share)
    reserved_for_rest = reserve_per_remaining * (pending_tasks - 1)
    available_for_current = max(0, remaining_budget - reserved_for_rest)
    return min(room, available_for_current)


def _teacher_usage(teacher: Any) -> dict:
    usage = teacher.usage() if hasattr(teacher, "usage") else {}
    if not isinstance(usage, Mapping):
        return {"attempts": 0, "by_role_task": [], "remaining": 0}
    return dict(usage)


def _teacher_task_used(usage: Mapping[str, Any], task_id: str) -> int:
    total = 0
    for row in usage.get("by_role_task", ()) or ():
        if isinstance(row, Mapping) and row.get("task_id") == task_id:
            try:
                total += int(row.get("attempts", 0))
            except (TypeError, ValueError):
                pass
    return total


# ---------------------------------------------------------------------------
# Expansion runner (reuses RD-09 L1/L2/L0/L3/queue mechanics)
# ---------------------------------------------------------------------------

class ExpansionRunner(rd09.TrialRunner):
    """Drive the approved five-language expansion batch through RD-09 interfaces."""

    def __init__(
        self,
        store: Store,
        *,
        run_id: str = DEFAULT_RUN_ID,
        teacher: Any,
        round_budget: RoundBudget | None = None,
        toolchains: ToolchainRegistry | None = None,
        per_task_call_limit: int = PER_TASK_SCHOOL_CALL_LIMIT,
    ):
        if type(per_task_call_limit) is not int or per_task_call_limit < 1:
            raise ExpansionConfigurationError("per-task school call limit must be a positive integer")
        if per_task_call_limit > PER_TASK_SCHOOL_CALL_LIMIT:
            raise ExpansionConfigurationError(
                f"per-task school call limit cannot exceed {PER_TASK_SCHOOL_CALL_LIMIT}"
            )
        super().__init__(store, run_id=run_id, teacher=teacher, round_budget=round_budget)
        self.toolchains = toolchains or ToolchainRegistry()
        self.per_task_call_limit = per_task_call_limit
        self.role_prompts = dict(ROLE_SYSTEM_PROMPTS)
        self.validators = build_validators(self.toolchains)

    def _l1_visible_root(self, spec: ExpansionTaskSpec, graph, *, feedback_ref: str | None = None) -> dict:
        root = next(node for node in graph.nodes if node.node_id == graph.root_id)
        visible = {
            "role": "L1",
            "stage": "root",
            "task_id": spec.task_id,
            "language": spec.language,
            "target": rd09._node_brief(root),
            "required_structure": _expansion_guide_root(spec),
            "limits": {
                "max_children": self.l1.max_children,
                "max_depth": self.l1.max_depth,
                "max_nodes": self.l1.max_nodes,
            },
            "field_json_types": copy.deepcopy(FIELD_JSON_TYPES),
            "feedback_fix_rule": FEEDBACK_FIX_RULE,
        }
        if feedback_ref is not None:
            visible["revision_feedback_ref"] = feedback_ref
            visible["revision_feedback"] = self.store.read(feedback_ref)
            visible["revision_hint"] = (
                "Apply every fix in revision_feedback findings. Each finding names an exact JSON "
                "field and a 'fix:' instruction. Retain every existing child node_id and copy its "
                "existing obligations array (obligation_id, requirement, checks) unchanged; update "
                "only the named goal/contract fields and keep the required ports, node_ids and "
                "exact JSON types unchanged."
            )
            visible["current_children"] = [
                rd09._node_brief(next(node for node in graph.nodes if node.node_id == child_id))
                for child_id in graph.children_of(root.node_id)
            ]
        return visible

    def _l1_visible_recursive(
        self, spec: ExpansionTaskSpec, graph, parent: Node, *, feedback_ref: str | None = None,
    ) -> dict:
        visible = {
            "role": "L1",
            "stage": "analysis",
            "task_id": spec.task_id,
            "language": spec.language,
            "target_revision": graph.revision,
            "target": rd09._node_brief(parent),
            "required_structure": _expansion_guide_recursive(spec, parent),
            "limits": {
                "max_children": self.l1.max_children,
                "max_depth": self.l1.max_depth,
                "max_nodes": self.l1.max_nodes,
            },
            "field_json_types": copy.deepcopy(FIELD_JSON_TYPES),
            "feedback_fix_rule": FEEDBACK_FIX_RULE,
        }
        if feedback_ref is not None:
            visible["revision_feedback_ref"] = feedback_ref
            visible["revision_feedback"] = self.store.read(feedback_ref)
            visible["revision_hint"] = (
                "Apply every fix in revision_feedback findings. Each finding names an exact JSON "
                "field and a 'fix:' instruction. Retain every existing leaf node_id and copy its "
                "existing obligations array (obligation_id, requirement, checks) unchanged; update "
                "only the named goal/contract fields and keep the required ports, node_ids and "
                "exact JSON types unchanged."
            )
            visible["current_children"] = [
                rd09._node_brief(next(node for node in graph.nodes if node.node_id == child_id))
                for child_id in graph.children_of(parent.node_id)
            ]
        return visible

    def _call_l1(
        self, spec: ExpansionTaskSpec, graph, parent: Node, *, stage: str,
        feedback_ref: str | None = None,
    ) -> tuple[dict, object]:
        visible = (
            self._l1_visible_root(spec, graph, feedback_ref=feedback_ref)
            if stage == "root" else
            self._l1_visible_recursive(spec, graph, parent, feedback_ref=feedback_ref)
        )
        last_error = None
        for attempt in range(1, 3):
            call_id = (
                f"{spec.task_id}:L1:{stage}:{parent.node_id}:r{graph.revision}"
                f":f{1 if feedback_ref else 0}:a{attempt}"
            )
            try:
                response = self.teacher.call(
                    call_id=call_id, role="L1", task_id=spec.task_id,
                    node_id=parent.node_id, invocation_id=call_id,
                    system=self.role_prompts["L1"], visible=visible, output_schema=L1_SCHEMA,
                )
            except rd09.SchoolNetworkBlocked:
                raise
            except rd09.SchoolCallError as error:
                if "budget exhausted" in str(error).lower():
                    raise
                last_error = (
                    f"L1 response invalid: {error}; fix: return exactly one JSON object with "
                    "children (JSON array) and assignments (JSON array), obeying "
                    "required_structure.field_json_types"
                )
                self._event(spec.task_id, "L1_RESPONSE_INVALID", {
                    "stage": stage, "node_id": parent.node_id, "attempt": attempt,
                    "reason": str(error), "fix": last_error,
                }, node_id=parent.node_id)
                visible = {**visible, "previous_rejection": last_error}
                continue
            proposal = response["data"]
            raw_issues = (
                rd09._precheck_root(proposal, spec, parent)
                if stage == "root" else
                rd09._precheck_analysis(proposal, spec, parent)
            )
            issues = [_ensure_field_fix(item, stage=stage) for item in raw_issues]
            if issues:
                last_error = "L1 decomposition rejected: " + "; ".join(issues)
                self._event(spec.task_id, "L1_PROPOSAL_REJECTED", {
                    "stage": stage, "node_id": parent.node_id, "attempt": attempt,
                    "issues": issues,
                }, node_id=parent.node_id)
                visible = {**visible, "previous_rejection": last_error}
                continue
            invitation = f"{spec.task_id}:L1:{stage}:{parent.node_id}:r{graph.revision}:a{attempt}"
            try:
                receipt = self.l1.submit(
                    task_id=spec.task_id, node_id=parent.node_id,
                    expected_revision=graph.revision, invocation_id=invitation,
                    candidate_id=f"candidate-{invitation}", proposal=proposal,
                    feedback_ref=feedback_ref,
                )
                self.queue.sync(spec.task_id)
                self._event(spec.task_id, "L1_ACCEPTED", {
                    "stage": stage, "node_id": parent.node_id,
                    "revision": receipt["output_revision"],
                    "work_item_id": receipt["work_item_id"],
                    "artifact_ref": receipt["artifact_ref"],
                }, node_id=parent.node_id)
                return receipt, proposal
            except (DecompositionRejected, ValueError) as error:
                raw_error = str(error)
                correction = rd09._validator_correction(raw_error, stage)
                message = f"{raw_error}; {correction}"
                last_error = f"L1 validator rejected: {message}"
                self._event(spec.task_id, "L1_PROPOSAL_REJECTED", {
                    "stage": stage, "node_id": parent.node_id, "attempt": attempt,
                    "issues": [message],
                }, node_id=parent.node_id)
                visible = {**visible, "previous_rejection": last_error}
        raise rd09.TaskBlocked(last_error or "L1 decomposition failed")

    def _check_l2(self, visible: Mapping[str, Any], output: Mapping[str, Any]) -> dict:
        checks = super()._check_l2(visible, output)
        for check in checks.values():
            if not check["observation"].startswith((
                "Public binding differences:", "value must be a serialized JSON object.",
            )):
                continue
            spec = self.specs[visible["target"]["task_id"]]
            port = next(iter(visible["goal"]["outputs"]))
            expected = spec.analysis_by_port[port].expected
            observed = output["payload"]["outputs"][port].get("value")
            try:
                parsed = json.loads(observed)
            except (TypeError, ValueError):
                parsed = None
            if not isinstance(parsed, dict):
                check["observation"] = "fix: serialize a JSON object with the required keys and types."
                continue
            missing = sorted(expected.keys() - parsed.keys())
            extra = sorted(parsed.keys() - expected.keys())
            mismatched = sorted(key for key in expected.keys() & parsed.keys() if parsed[key] != expected[key])
            check["observation"] = (
                f"fix: supply missing fields {missing}, remove unexpected fields {extra}, "
                f"and recalculate incorrect fields {mismatched} from the public question."
            )
        return checks

    def _call_l2_once(
        self, spec: ExpansionTaskSpec, node_id: str, projected: Mapping[str, Any],
        *, round_number: int, attempt: int = 1, repair_note: str | None = None,
    ) -> dict:
        call_id = (
            f"{spec.task_id}:L2:{node_id}:r{round_number}"
            + (f":a{attempt}" if attempt > 1 else "")
        )
        system = self.role_prompts["L2"]
        visible = projected["input"]
        ports = visible["goal"]["outputs"]
        checks = visible["goal"]["checks"]
        feedback = visible.get("feedback") or {}
        if "code" in ports:
            system += (
                " For this code-planning node return kind='local_plan' and payload exactly "
                '{"steps":[{"action":"...", "check":"<one of goal.checks>"}]}. '
                "The dependency values in the projection are verified artifact references. "
                "Their contents are supplied to L3. Plan from the node requirements and the "
                "trial implementation contract below. Do not request a gap for a bound input "
                "or output code in L2. If feedback.independent_failure is present, revise the "
                "plan using its public check evidence. The L3 artifact kind is "
                f"{spec.code_artifact_kind!r}; {spec.l3_instruction}\n"
                "Trial implementation contract: " + spec.code_contract
            )
        elif (
            spec.l0_project_fact
            and spec.l0_project_fact in visible["goal"]["inputs"]
            and not feedback.get("gap_response")
        ):
            system += (
                " This node has an unbound required input port "
                f"{spec.l0_project_fact!r}; it is not present in the projection. Return kind='gap' "
                'and payload exactly {"question":"...", "input_port":"'
                + spec.l0_project_fact + '"} instead of guessing.'
            )
        else:
            first_port = next(iter(ports)) if ports else "output"
            system += (
                " For this local analysis node return kind='binding' and payload exactly "
                '{"outputs":{"' + first_port + '":{"kind":"' + str(ports.get(first_port, "string"))
                + '","value":"<JSON object serialized as a string>"}}}. '
                "The JSON value must include exactly the required keys named in the node contract, "
                "with no markdown fences. If feedback.checks has FAIL, read the concrete observation "
                "and revise."
            )
            if feedback.get("gap_response"):
                system += " Use the exact facts in feedback.gap_response rather than guessing."
            leaf = spec.analysis_by_port.get(first_port)
            if leaf is not None:
                system += (
                    "\nPublic question: " + leaf.question
                    + "\nExact JSON fields and types (must match exactly): "
                    + canonical(leaf.json_field_types())
                    + "\nField-level fix rule: if feedback names a field, change that exact JSON "
                    "field and preserve every other expected key/type."
                )
        if repair_note:
            system += (
                "\nRepair note from the local interface: " + repair_note
                + "\nfix: obey the node goal JSON types and return the exact output kind required "
                "above; do not use a forbidden whole-task or sibling field."
            )
        response = self.teacher.call(
            call_id=call_id, role="L2", task_id=spec.task_id, node_id=node_id,
            invocation_id=call_id, system=system,
            visible=self._l2_visible_for_call(projected),
            output_schema=L2_RESPONSE_SCHEMA,
        )
        data = response["data"]
        kind = data["kind"]
        payload = data["payload"]
        if "code" in ports and kind != "local_plan":
            raise rd09.SchoolCallError(
                f"code-planning node requires kind=local_plan; received {kind!r}. "
                "Projected dependency references are already bound; plan from the contract. "
                "L3 receives the referenced contents."
            )
        requires_gap_fact = (
            spec.l0_project_fact
            and spec.l0_project_fact in visible["goal"]["inputs"]
            and not (visible.get("feedback") or {}).get("gap_response")
        )
        if requires_gap_fact and kind != "gap":
            raise rd09.SchoolCallError(
                "missing required input fact was ignored; L2 must emit kind=gap"
            )
        output = {
            "target": copy.deepcopy(visible["target"]),
            "kind": kind,
            "dependencies": copy.deepcopy(visible["dependencies"]),
            "payload": payload,
        }
        graph = self.queue.graphs.load(spec.task_id)
        node = next(item for item in graph.nodes if item.node_id == node_id)
        preview = self._check_l2(visible, output)
        all_pass = bool(preview) and all(item["verdict"] == "PASS" for item in preview.values())
        can_close = (
            node.atomicity.is_atomic
            and kind in ("binding", "intermediate_behavior")
            and not any(port.name == "code" for port in node.outputs)
            and all_pass
        )
        tokens = response.get("usage", {}).get("total_tokens", 0)
        tokens = int(tokens) if isinstance(tokens, int) and tokens >= 0 else 0
        try:
            receipt = self.l2.submit(
                spec.task_id, node_id,
                projection_ref=projected["projection_ref"],
                invocation_id=call_id,
                candidate_id=f"candidate-{call_id}",
                output=output, close=can_close, tokens_used=tokens,
            )
        except L2Rejected as error:
            raise rd09.SchoolCallError(f"L2 local admission rejected output: {error}") from None
        self._event(spec.task_id, "L2_ROUND_ACCEPTED", {
            "node_id": node_id, "call_id": call_id,
            "round": receipt["round"]["round"],
            "work_item_id": receipt["round"]["work_item_id"],
            "business_status": receipt["business_status"],
            "output_refs": receipt["round"]["output_refs"],
            "validator_refs": receipt["round"]["validator_refs"],
        }, node_id=node_id)
        return receipt

    def _run_l3(
        self, spec: ExpansionTaskSpec, node_id: str, l2_receipt: Mapping[str, Any],
        queue_work_id: str, *, attempt_no: int, public_failure_ref: str | None = None,
    ) -> str:
        graph = self.queue.graphs.load(spec.task_id)
        node = next(item for item in graph.nodes if item.node_id == node_id)
        behavior_ref = l2_receipt["round"]["output_refs"][0]
        l2_validator_ref = l2_receipt["round"]["validator_refs"][0]
        l3_invocation = f"{spec.task_id}:{node_id}:L3:attempt-{attempt_no}"
        work = self.l3.claim_implementation(
            worker="exp10-l3", task_id=spec.task_id, node_id=node_id,
            invocation_id=l3_invocation, behavior_ref=behavior_ref,
            behavior_verified=True, behavior_evidence_refs=(l2_validator_ref,),
            authorization=L3Authorization(
                f"exp10-auth:{spec.task_id}:{node_id}",
                reads=node.scope.reads, writes=node.scope.writes,
            ),
            expected_graph_revision=l2_receipt["round"]["graph_revision"],
        )
        dependency_artifacts = {
            port: self._read_ref_content(ref)
            for port, ref in sorted(work["dependency_bindings"].items())
        }
        visible = {
            "role": "L3",
            "task_id": spec.task_id,
            "language": spec.language,
            "node": rd09._node_brief(node),
            "verified_behavior": self.l2.read_artifact(behavior_ref),
            "verified_checks": self.l2.read_artifact(l2_validator_ref)["checks"],
            "dependency_artifacts": dependency_artifacts,
            "public_local_cases": [_public_case_inputs(case) for case in spec.public_cases],
            "artifact_kind_required": spec.code_artifact_kind,
            "trial_implementation_contract": spec.code_contract,
            "toolchain_requirement": spec.toolchain_requirement,
            "candidate_format": spec.l3_instruction,
        }
        if public_failure_ref is not None:
            failure = self.store.read(public_failure_ref)
            if (failure.get("public_check") is True
                    and (failure.get("task_id"), failure.get("node_id")) == (spec.task_id, node_id)):
                visible["previous_public_check"] = failure["result"]
        call_id = f"{spec.task_id}:L3:{node_id}:attempt-{attempt_no}"
        system = self.role_prompts["L3"]
        system += (
            "\n" + spec.l3_instruction
            + "\nFollow trial_implementation_contract and public_local_cases exactly if the L2 "
              "plan paraphrases them incompletely. Public cases list inputs only. When "
              "previous_public_check is present, use its failed cases and observed diagnostics. "
              "For candidate_locations, segment_line is one-based inside the named prior segment, "
              "excluding segment markers and prelude. Correct the indicated behavior, preserve "
              "the other public behaviors and return the complete artifact."
        )
        try:
            response = self.teacher.call(
                call_id=call_id, role="L3", task_id=spec.task_id, node_id=node_id,
                invocation_id=call_id, system=system,
                visible=visible, output_schema=L3_RESPONSE_SCHEMA,
            )
        except rd09.SchoolNetworkBlocked:
            raise
        except rd09.SchoolCallError as first_error:
            if "budget exhausted" in str(first_error).lower():
                raise
            self._event(spec.task_id, "L3_PARSE_RETRY", {
                "node_id": node_id, "reason": str(first_error),
            }, node_id=node_id)
            retry_call_id = call_id + ":retry"
            response = self.teacher.call(
                call_id=retry_call_id, role="L3", task_id=spec.task_id, node_id=node_id,
                invocation_id=retry_call_id,
                system=system + " Your previous response was not valid JSON/schema: " + str(first_error)
                + ". fix: return exactly {artifact_kind: string, content: string, notes: string}.",
                visible=visible, output_schema=L3_RESPONSE_SCHEMA,
            )
        data = response["data"]
        candidate = {
            "kind": "exp10-l3-candidate",
            "task_id": spec.task_id,
            "node_id": node_id,
            "artifact_kind": data["artifact_kind"],
            "content": data["content"],
            "notes": data["notes"],
            "call_id": call_id,
            "training_attempt": attempt_no,
            **DB_BOUNDARY,
        }
        candidate_ref = self.store.artifact(candidate)
        local_result = spec.validator.validate(spec, data["content"], public_only=True)
        local_result["artifact_kind"] = data["artifact_kind"]
        local_result["artifact_kind_matches"] = data["artifact_kind"] == spec.code_artifact_kind
        if not local_result["artifact_kind_matches"]:
            local_result["verdict"] = "FAIL"
            local_result.setdefault("failures", []).append({
                "name": "artifact_kind",
                "detail": f"expected {spec.code_artifact_kind!r}; received {data['artifact_kind']!r}",
            })
        local_passed = local_result.get("verdict") == "PASS"
        check_refs: dict[str, str] = {}
        required_checks = self._required_checks(node)
        public_evidence = _public_check_evidence(spec, local_result)
        for check_id in required_checks:
            check_refs[check_id] = self.store.artifact({
                "kind": "exp10-public-local-check",
                "task_id": spec.task_id,
                "node_id": node_id,
                "language": spec.language,
                "check_id": check_id,
                "candidate_ref": candidate_ref,
                "attempt": attempt_no,
                "result": public_evidence,
                "public_check": True,
                **DB_BOUNDARY,
            })
        primary_check_ref = check_refs[required_checks[0]]
        tokens = response.get("usage", {}).get("total_tokens", 0)
        tokens = int(tokens) if isinstance(tokens, int) and tokens >= 0 else 0
        if local_passed:
            implementation = {
                "writes": tuple(node.scope.writes),
                "patch_refs": (candidate_ref,),
                "artifact_refs": (),
                "local_checks": check_refs,
                "local_passed": True,
                "reason": "target-level public toolchain check passed",
                "tokens_used": tokens,
                "candidate_id": f"candidate-{call_id}",
            }
            self.l3.submit_implementation(
                work["work_item_id"], implementation,
                change_kind="feedback", change_ref=l2_validator_ref,
                feedback_ref=l2_validator_ref,
            )
            graph = self.queue.graphs.load(spec.task_id)
            node = next(item for item in graph.nodes if item.node_id == node_id)
            evidence = NodeEvidence(
                spec.task_id, node_id, graph.revision,
                tuple((port.name, candidate_ref) for port in node.outputs),
                tuple((check_id, check_refs[check_id]) for check_id in required_checks),
            )
            self.queue.complete(queue_work_id, result_ref=candidate_ref, evidence=evidence)
            self._event(spec.task_id, "NODE_VERIFIED_BY_L3", {
                "node_id": node_id, "candidate_ref": candidate_ref,
                "local_check_ref": primary_check_ref,
                "passed": local_result.get("passed"),
                "total": local_result.get("total"),
                "toolchain": local_result.get("toolchain", {}).get("version"),
            }, node_id=node_id)
            return "DONE"
        implementation = {
            "writes": tuple(node.scope.writes),
            "patch_refs": (candidate_ref,),
            "artifact_refs": (),
            "local_checks": check_refs,
            "local_passed": False,
            "failure_class": "behavior",
            "failure_evidence_refs": (primary_check_ref,),
            "responsible_node_id": node_id,
            "reason": "target-level public toolchain check failed",
            "tokens_used": tokens,
            "candidate_id": f"candidate-{call_id}",
        }
        failed = self.l3.submit_implementation(
            work["work_item_id"], implementation,
            change_kind="feedback", change_ref=l2_validator_ref,
            feedback_ref=l2_validator_ref,
        )
        self._event(spec.task_id, "L3_LOCAL_FAILURE_FLOWBACK", {
            "node_id": node_id, "work_item_id": failed["work_item_id"],
            "flowback_id": failed["flowback_id"],
            "check_ref": primary_check_ref,
            "result": local_result,
        }, node_id=node_id)
        return "L3_FAILED"

    def _finalize_root_and_compose(self, spec: ExpansionTaskSpec) -> tuple[str, dict | None, dict]:
        graph = self.queue.graphs.load(spec.task_id)
        code_id = self._code_node_id(graph)
        if code_id is None:
            raise rd09.TaskBlocked("no code node for final oracle")
        code_evidence = graph.evidence_for(code_id)
        if code_evidence is None:
            raise rd09.TaskBlocked("code node has no verified output")
        code_ref = dict(code_evidence.outputs)["code"]
        code_artifact = self.store.read(code_ref)
        oracle = spec.oracle(code_artifact["content"], spec.oracle_context)  # type: ignore[misc]
        oracle_ref = self.store.artifact({
            "kind": "exp10-independent-hidden-oracle",
            "task_id": spec.task_id,
            "target_id": spec.target_id,
            "language": spec.language,
            "oracle": oracle,
            "code_ref": code_ref,
            **DB_BOUNDARY,
        })
        root_info = self.queue.get_node(spec.task_id, graph.root_id)
        if root_info is None or root_info["status"] != "READY":
            raise rd09.TaskBlocked("root is not READY after all children verified")
        root_work = self.queue.claim(worker="exp10-root", task_id=spec.task_id, node_id=graph.root_id)
        root = next(node for node in graph.nodes if node.node_id == graph.root_id)
        if oracle["status"] == "PASS":
            checks = self._required_checks(root)
            evidence = NodeEvidence(
                spec.task_id, graph.root_id, graph.revision, (),
                tuple((check_id, oracle_ref) for check_id in checks),
            )
            self.queue.complete(root_work["work_item_id"], result_ref=oracle_ref, evidence=evidence)
            final_state = "PASS"
        else:
            self.queue.fail(
                root_work["work_item_id"],
                error=f"independent hidden oracle failed: {oracle.get('passed', 0)}/{oracle.get('total', 0)}",
                retryable=False,
            )
            final_state = "FAIL"
        graph = self.queue.graphs.load(spec.task_id)
        artifacts = self._artifacts(graph)
        order = None
        try:
            order = self.l3.create_composition_order(
                task_id=spec.task_id,
                invocation_id=f"{spec.task_id}:composition:r{graph.revision}",
                artifacts=artifacts,
                graph_revision=graph.revision,
                original_obligations=(spec.root_requirement,),
                global_verification={
                    "passed": oracle["status"] == "PASS",
                    "check_refs": (oracle_ref,),
                    "responsible_node_id": graph.root_id,
                },
            )
            self._event(spec.task_id, "COMPOSITION_RECORDED", {
                "order_id": order["order_id"], "status": order["status"],
                "oracle_status": oracle["status"],
            })
        except (CompositionConflict, L3CompositionError) as error:
            self._event(spec.task_id, "COMPOSITION_REJECTED", {
                "error": str(error), "oracle_status": oracle["status"],
            })
            if isinstance(error, CompositionConflict):
                order = {
                    "status": "FAIL",
                    "conflict_type": error.conflict_type,
                    "responsible_node_id": error.responsible_node_id,
                    "error": str(error),
                    **DB_BOUNDARY,
                }
            else:
                order = {"status": "FAIL", "error": str(error), **DB_BOUNDARY}
            final_state = "FAIL"
        return final_state, order, {"oracle": oracle, "oracle_ref": oracle_ref, "code_ref": code_ref}

    def run_all(self, specs: list[ExpansionTaskSpec]) -> dict:
        if hasattr(self.teacher, "max_calls") and getattr(self.teacher, "max_calls") is not None:
            total_max = int(getattr(self.teacher, "max_calls"))
        else:
            usage = _teacher_usage(self.teacher)
            total_max = int(usage.get("max_calls", self.per_task_call_limit * len(specs)) or 0)
        results = []
        infrastructure_blocked = False
        for index, spec in enumerate(specs):
            if infrastructure_blocked:
                results.append({
                    "task_id": spec.task_id, "target_id": spec.target_id,
                    "language": spec.language, "kind": spec.kind, "title": spec.title,
                    "final_state": "BLOCKED_INFRASTRUCTURE",
                    "error": "school endpoint unreachable; remaining tasks not started",
                    "school_call_allocation": 0,
                    **BOUNDARY,
                })
                continue
            usage = _teacher_usage(self.teacher)
            used_total = int(usage.get("attempts", 0) or 0)
            remaining_total = max(0, total_max - used_total)
            used_for_task = _teacher_task_used(usage, spec.task_id)
            pending_tasks = len(specs) - index
            allocation = plan_task_allocation(
                remaining_total, pending_tasks, used_for_task,
                per_task_cap=self.per_task_call_limit,
            )
            if allocation <= 0:
                results.append({
                    "task_id": spec.task_id, "target_id": spec.target_id,
                    "language": spec.language, "kind": spec.kind, "title": spec.title,
                    "final_state": "NOT_RUN_BUDGET",
                    "error": (
                        f"school call budget gives no calls for this task "
                        f"(remaining={remaining_total}, used_for_task={used_for_task}, "
                        f"per_task_cap={self.per_task_call_limit})"
                    ),
                    "school_call_allocation": 0,
                    **BOUNDARY,
                })
                continue
            task_limit = used_for_task + allocation
            if hasattr(self.teacher, "task_call_limits"):
                self.teacher.task_call_limits[spec.task_id] = task_limit
            try:
                result = self.run_task(spec)
            finally:
                if hasattr(self.teacher, "task_call_limits"):
                    self.teacher.task_call_limits.pop(spec.task_id, None)
            result["target_id"] = spec.target_id
            result["language"] = spec.language
            result["kind"] = spec.kind
            result["title"] = spec.title
            result["school_call_allocation"] = allocation
            result["per_task_call_limit"] = self.per_task_call_limit
            result["task_call_limit"] = task_limit
            results.append(result)
            if result.get("final_state") == "BLOCKED_INFRASTRUCTURE":
                infrastructure_blocked = True
        final_usage = _teacher_usage(self.teacher)
        return {
            "run_id": self.run_id,
            "store_root": str(self.store.root),
            "teacher_mode": getattr(self.teacher, "mode", "unknown"),
            "model": getattr(self.teacher, "model", None),
            "expected_model": getattr(self.teacher, "expected_model", None),
            "school_usage": final_usage,
            "max_school_calls": total_max,
            "per_task_school_call_limit": self.per_task_call_limit,
            "budget_policy": {
                "per_task_cap": self.per_task_call_limit,
                "rolling_reserve": True,
                "unused_calls_roll_forward": True,
            },
            "tasks": results,
            **BOUNDARY,
        }


# ---------------------------------------------------------------------------
# Public entry point and CLI
# ---------------------------------------------------------------------------

def run_trial(
    *,
    store_root: Path | str = DEFAULT_STORE_ROOT,
    run_id: str = DEFAULT_RUN_ID,
    config_path: Path | str = DEFAULT_CONFIG_PATH,
    environ: Mapping[str, str] | None = None,
    expected_model: str = EXPECTED_SCHOOL_MODEL,
    max_school_calls: int | None = None,
    timeout_seconds: float | None = None,
    max_output_tokens: int = 8192,
    min_interval_seconds: float = 6.8,
    transport: Any = None,
    verbose: bool = False,
    preflight_only: bool = False,
    production: bool = False,
    target_ids: Sequence[str] | None = None,
    toolchain_config: ToolchainConfig | None = None,
) -> dict:
    """Run (or preflight) the EXP-10 five-language expansion batch.

    ``training_eligible``, ``production_enabled`` and formal export stay closed.
    The default total call budget is 12 calls per selected target, with rolling
    per-task reservation and a hard per-task cap of 12.
    """
    if production:
        from .recursive_production import reject_legacy_production
        reject_legacy_production(Store(store_root), "expansion_trial")
    config = rd09._default_config(config_path)
    timeout = float(
        timeout_seconds if timeout_seconds is not None
        else config.get("timeout_seconds", 360.0)
    )
    toolchains = ToolchainRegistry(toolchain_config)
    toolchain_probe = toolchains.probe_all()
    records = load_target_records()
    if target_ids is not None:
        wanted = set(target_ids)
        unknown = wanted - {record.target_id for record in records}
        if unknown:
            raise ExpansionConfigurationError(f"unknown target IDs: {sorted(unknown)}")
        records = [record for record in records if record.target_id in wanted]
    specs = build_expansion_specs(records, toolchains=toolchains)
    if max_school_calls is None:
        total_max = PER_TASK_SCHOOL_CALL_LIMIT * len(specs)
    else:
        if type(max_school_calls) is not int or max_school_calls < 0:
            raise ExpansionConfigurationError("max_school_calls must be a nonnegative integer")
        total_max = max_school_calls
    store = Store(store_root)
    teacher = SchoolNodeClient(
        store, run_id=run_id, environ=environ, expected_model=expected_model,
        max_calls=max(1, total_max),
        timeout_seconds=timeout, max_output_tokens=max_output_tokens,
        min_interval_seconds=min_interval_seconds, transport=transport,
        config_path=config_path, verbose=verbose,
    )
    teacher.max_calls = total_max
    school_preflight = teacher.preflight()
    if preflight_only:
        return {
            "run_id": run_id,
            "store_root": str(store.root),
            "preflight": school_preflight,
            "toolchains": toolchain_probe,
            "targets": [record.summary() for record in records],
            "max_school_calls": total_max,
            "per_task_school_call_limit": PER_TASK_SCHOOL_CALL_LIMIT,
            **BOUNDARY,
        }
    if school_preflight["status"] != "READY":
        raise SchoolConfigurationError(
            "preflight blocked: " + "; ".join(school_preflight["reasons"]),
            detail=school_preflight,
        )
    if toolchain_probe["status"] != "READY":
        blocked = {
            key: value.get("reasons")
            for key, value in toolchain_probe["toolchains"].items()
            if value.get("status") != "READY"
        }
        raise ExpansionConfigurationError(
            f"required language toolchains are not ready: {blocked}",
            detail=toolchain_probe,
        )
    runner = ExpansionRunner(
        store, run_id=run_id, teacher=teacher, toolchains=toolchains,
        per_task_call_limit=PER_TASK_SCHOOL_CALL_LIMIT,
    )
    summary = runner.run_all(specs)
    summary["preflight"] = school_preflight
    summary["toolchains"] = toolchain_probe
    summary["targets"] = [record.summary() for record in records]
    summary["run_id"] = run_id
    summary["store_root"] = str(store.root)
    summary["training_eligible"] = False
    summary["production_enabled"] = False
    summary["formal_export_allowed"] = False
    return summary


def main(argv: list[str] | None = None) -> int:
    from .legacy_entries import ensure_not_production
    ensure_not_production("expansion_trial", argv)
    parser = argparse.ArgumentParser(
        description=(
            "EXP-10 five-language expansion trial "
            "(training_eligible=false, production/export closed)"
        )
    )
    parser.add_argument("--store-root", type=Path, default=DEFAULT_STORE_ROOT)
    parser.add_argument("--run-id", default=DEFAULT_RUN_ID)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--expected-school-model", default=EXPECTED_SCHOOL_MODEL)
    parser.add_argument("--max-school-calls", type=int, default=None)
    parser.add_argument("--timeout-seconds", type=float, default=None)
    parser.add_argument("--max-output-tokens", type=int, default=8192)
    parser.add_argument("--min-interval-seconds", type=float, default=6.8)
    parser.add_argument("--summary-out", type=Path, default=None)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--list-targets", action="store_true")
    parser.add_argument("--target", action="append", default=None,
                        help="optional target ID (repeatable), e.g. GO-01")
    parser.add_argument("--go-binary", default=None)
    parser.add_argument("--javac-binary", default=None)
    parser.add_argument("--java-binary", default=None)
    parser.add_argument("--node-binary", default=None)
    parser.add_argument("--tsc-binary", default=None)
    parser.add_argument("--rustc-binary", default=None)
    parser.add_argument("--python-binary", default=None)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    if args.list_targets:
        records = load_target_records()
        payload = {
            "targets": [record.summary() for record in records],
            "count": len(records),
            "per_task_school_call_limit": PER_TASK_SCHOOL_CALL_LIMIT,
            **BOUNDARY,
        }
        print(canonical(payload))
        return 0

    toolchain_config = ToolchainConfig(
        go_binary=args.go_binary,
        javac_binary=args.javac_binary,
        java_binary=args.java_binary,
        node_binary=args.node_binary,
        tsc_binary=args.tsc_binary,
        rustc_binary=args.rustc_binary,
        python_binary=args.python_binary,
    )
    summary = run_trial(
        store_root=args.store_root,
        run_id=args.run_id,
        config_path=args.config,
        expected_model=args.expected_school_model,
        max_school_calls=args.max_school_calls,
        timeout_seconds=args.timeout_seconds,
        max_output_tokens=args.max_output_tokens,
        min_interval_seconds=args.min_interval_seconds,
        verbose=args.verbose,
        preflight_only=args.preflight_only,
        target_ids=args.target,
        toolchain_config=toolchain_config,
    )
    if args.summary_out is not None:
        summary_path = args.summary_out
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(
            json.dumps(summary, ensure_ascii=True, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    compact = {
        "run_id": summary.get("run_id"),
        "status": summary.get("preflight", {}).get("status", "COMPLETED"),
        "model": summary.get("model"),
        "school_attempts": summary.get("school_usage", {}).get("attempts", 0),
        "max_calls": summary.get("max_school_calls", summary.get("school_usage", {}).get("max_calls")),
        "per_task_call_limit": summary.get("per_task_school_call_limit", PER_TASK_SCHOOL_CALL_LIMIT),
        "toolchain_status": summary.get("toolchains", {}).get("status", "UNKNOWN"),
        "tasks": [
            {
                "task_id": task.get("task_id"),
                "target_id": task.get("target_id"),
                "language": task.get("language"),
                "final_state": task.get("final_state"),
                "nodes": task.get("node_count"),
                "max_depth": task.get("max_depth"),
                "l2_multi_round_nodes": len(task.get("l2_multi_round_nodes") or []),
                "l0_requests": len(task.get("l0_requests") or []),
                "oracle": {
                    "status": (task.get("oracle") or {}).get("status"),
                    "passed": (task.get("oracle") or {}).get("passed"),
                    "total": (task.get("oracle") or {}).get("total"),
                } if task.get("oracle") else None,
                "school_call_allocation": task.get("school_call_allocation"),
                "error": task.get("error"),
            }
            for task in summary.get("tasks", [])
        ],
        "training_eligible": False,
        "production_enabled": False,
        "formal_export_allowed": False,
    }
    print(canonical(compact))
    return 0 if all(
        task.get("final_state") in ("PASS", "FAIL")
        for task in summary.get("tasks", [])
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
