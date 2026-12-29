"""P1-02e Rust first-chain integration and dry-run pre-release rehearsal.

Two explicit first-link chains, ``completion`` and ``repair``, reuse existing
read-only interfaces: P0-02 profile identity binding (``language_adapters.rust``
with ``profile_registry``/``profile_binding``); RS1-RS6 offline acceptance
(``rs1_6_acceptance``); real rustc/cargo verification on a temporary crate
assembled from a pinned local Git fixture (``language_adapters.rust.verify_rust_crate``); leakage and
isolation checks (``contamination`` and ``real_repo_fim.assign_groups``); and
the closed production-policy boundary (``production_policy.decide``).

The rehearsal layer delegates to P0-06 ``pre_release_rehearsal`` only after
requiring a Rust ``Selection``: read-only five-bucket migration, row-by-row
dry-run export/consumption, retraction and rollback, cost reconciliation, and
rehearsal-only human review. ``training_eligible`` is always false, production
and formal export stay closed, and no network, teacher/model API, ``.env`` or
secret read, or ``reports/data_factory/runs/`` access occurs here. Unknown
chain names, RS evidence, buckets, and malformed manifests are rejected
explicitly, never guessed.
"""
from __future__ import annotations

import copy
import os
import re
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import pre_release_rehearsal as rehearsal
from . import real_repo_fim as rr
from . import rs1_6_acceptance as rs
from .contamination import ExclusionTable, structured_identities
from .language_adapters import rust as rust_adapter
from .common.schema import digest, parse
from .profile_registry import ProfileRegistryError, Registry, Selection
from .production_policy import decide as policy_decide

VERSION = "p1-02e-rust-first-chain-0.1"
REHEARSAL_SCOPE = "rust-first-chain-rehearsal"
PROPOSAL_PATH = "docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md"
P1_02_ROW = (
    "P1-02 Rust 安全 crate | 共用 02–04 | 先在有 rustc 的受控环境重跑 C.1，"
    "再接真实 crate，RS1–6 与双配置后走 06"
)

COMPLETION = "completion"
REPAIR = "repair"
CHAINS = (COMPLETION, REPAIR)
PASS = "PASS"
PENDING = "PENDING"
REJECT = "REJECT"
NOT_RUN = "NOT_RUN"
GATE_ORDER = (
    "profile_binding",
    "chain_criterion",
    "rs1_6_acceptance",
    "toolchain_repo_validation",
    "leakage_isolation",
    "production_policy",
)

TRAINING_ELIGIBLE = False
PRODUCTION_ENABLED = False
FORMAL_EXPORT_ENABLED = False
DRY_RUN = True

RS_CASE_ORDER = ("RS1", "RS2", "RS3", "RS4", "RS5", "RS6")
RS_CANDIDATE_KEYS = ("reference", "alternative", "variant")
_ALLOWED_SPLITS = rr.ALLOWED_SPLITS
_POLICY_FLIP_KEYS = ("production_enabled", "formal_export_enabled", "formal_export")
_CRATE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_SAFE_FEATURE = re.compile(r"[A-Za-z0-9_-]+\Z")
_TARGET_TRIPLE = re.compile(r"[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)+\Z")
_GIT_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_SAFE_RELATIVE = re.compile(r"[A-Za-z0-9_./-]+\Z")
_MAX_TEXT = 2000

LEGACY_USABLE = rehearsal.LEGACY_USABLE
REPROJECTION_ONLY = rehearsal.REPROJECTION_ONLY
REVERIFY_REQUIRED = rehearsal.REVERIFY_REQUIRED
RESAMPLE_REQUIRED = rehearsal.RESAMPLE_REQUIRED
QUARANTINED = rehearsal.QUARANTINED
BUCKET_ORDER = rehearsal.BUCKET_ORDER
BUCKET_LABELS = dict(rehearsal.BUCKET_LABELS)
PENDING_HUMAN_REVIEW = rehearsal.PENDING_HUMAN_REVIEW
REHEARSAL_APPROVED = rehearsal.REHEARSAL_APPROVED


class FirstChainError(ValueError):
    """Deterministic first-chain rejection for unknown chain or invalid input."""

    def __init__(self, code, message, details=None):
        self.code = code
        self.message = message
        self.details = dict(details or {})
        super().__init__(message)


def _plain(value):
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_plain(item) for item in value)
    return value


def _gate(gate, status, code, reason, details=None):
    return GateResult(gate, status, code, reason, _plain(details or {}))


def _clip(value, limit=_MAX_TEXT):
    if value is None:
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    elif not isinstance(value, str):
        value = str(value)
    return value if len(value) <= limit else value[:limit] + "...[truncated]"


@dataclass(frozen=True)
class GateResult:
    gate: str
    status: str
    code: str
    reason: str
    details: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self):
        return {
            "gate": self.gate,
            "status": self.status,
            "code": self.code,
            "reason": self.reason,
            "details": _plain(self.details),
        }


@dataclass(frozen=True)
class ChainDecision:
    chain: str
    profile: Mapping[str, Any]
    gates: tuple[GateResult, ...]
    terminal: str
    reasons: tuple[str, ...]
    handoff_obligations: tuple[str, ...] = ()
    training_eligible: bool = TRAINING_ELIGIBLE
    formal_export_enabled: bool = FORMAL_EXPORT_ENABLED

    def __post_init__(self):
        if self.chain not in CHAINS:
            raise FirstChainError("UNKNOWN_CHAIN", f"unknown chain: {self.chain!r}")
        if self.terminal not in (PASS, PENDING, REJECT):
            raise FirstChainError("INVALID_TERMINAL", f"invalid terminal: {self.terminal!r}")
        if self.training_eligible is not False:
            raise FirstChainError("TRAINING_ELIGIBLE_FLIP", "training_eligible must stay false")
        if self.formal_export_enabled is not False:
            raise FirstChainError("FORMAL_EXPORT_FORBIDDEN", "formal export must stay closed")

    def to_dict(self):
        return {
            "schema_version": VERSION,
            "chain": self.chain,
            "profile": _plain(self.profile),
            "gates": [gate.to_dict() for gate in self.gates],
            "terminal": self.terminal,
            "reasons": list(self.reasons),
            "handoff_obligations": list(self.handoff_obligations),
            "training_eligible": self.training_eligible,
            "formal_export_enabled": self.formal_export_enabled,
            "production_enabled": PRODUCTION_ENABLED,
        }


def _criterion_present(value):
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        if value.get("present") is False or value.get("missing") is True:
            return False
        if "criterion" in value and value.get("criterion") in (None, "", False):
            return False
        return bool(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        return bool(value)
    return True


def _attempted_profile(candidate):
    if not isinstance(candidate, Mapping):
        return {}
    profile_input = candidate.get("profile")
    if not isinstance(profile_input, Mapping):
        return {}
    snapshot = profile_input.get("snapshot")
    target = profile_input.get("build_target")
    if not isinstance(snapshot, Mapping) or not isinstance(target, str):
        return {}
    targets = snapshot.get("build_targets")
    row = targets.get(target) if isinstance(targets, Mapping) else None
    if not isinstance(row, Mapping):
        return {}
    fields = ("profile_id", "revision", "language", "language_version", "rules_digest")
    return {field: copy.deepcopy(row[field]) for field in fields if field in row}


def _safe_relative(path):
    if (not isinstance(path, str) or not path or path.startswith("/")
            or "\\" in path or not _SAFE_RELATIVE.fullmatch(path)
            or any(part in {"", ".", ".."} for part in path.split("/"))):
        raise FirstChainError("INVALID_REPO_FRAGMENT", "path must be a safe repo-relative path",
                              {"path": path})
    if not path.endswith(".rs"):
        raise FirstChainError("INVALID_REPO_FRAGMENT", "Rust fixture path must end with .rs",
                              {"path": path})
    return path


def _offline_git_env(root):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update({
        "HOME": str(root),
        "XDG_CONFIG_HOME": str(root),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_NO_REPLACE_OBJECTS": "1",
    })
    return env


def _run_git(root, *args, binary=False):
    try:
        process = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", *args],
            cwd=str(root), env=_offline_git_env(root), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, check=False, timeout=60,
        )
    except FileNotFoundError as exc:
        raise FirstChainError("REPO_GIT_UNAVAILABLE", "local git executable is unavailable",
                              {"error_type": type(exc).__name__}) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise FirstChainError("REAL_REPO_GIT_FAILED", "local fixture git operation failed",
                              {"args": list(args), "error_type": type(exc).__name__}) from exc
    if process.returncode != 0:
        raise FirstChainError(
            "REAL_REPO_GIT_FAILED", "local fixture git operation failed",
            {"args": list(args),
             "stderr": _clip(process.stderr.decode("utf-8", "replace"), 300)},
        )
    if binary:
        return process.stdout
    return process.stdout.decode("utf-8", "replace").strip()


def _profile_identity(selection, bound_row):
    return {
        "profile_id": selection.profile_id,
        "revision": selection.revision,
        "profile_ref": selection.profile_ref,
        "language": selection.language,
        "language_version": selection.language_version,
        "toolchain_version": selection.toolchain_version,
        "rules_digest": selection.rules_digest,
        "build_digest": selection.build_digest,
        "selection_digest": selection.selection_digest,
        "binding": copy.deepcopy(bound_row.get("profile_binding")),
        "training_eligible": False,
    }


def _profile_gate(candidate):
    gate_name = "profile_binding"
    attempted = _attempted_profile(candidate)
    profile_input = candidate.get("profile")
    if not isinstance(profile_input, Mapping):
        return (_gate(gate_name, REJECT, "INVALID_PROFILE_INPUT",
                      "candidate.profile must be a mapping"), attempted, None, None)
    snapshot = profile_input.get("snapshot")
    target_path = profile_input.get("target_path")
    build_target = profile_input.get("build_target")
    raw_row = profile_input.get("row", {})
    if not isinstance(raw_row, Mapping):
        return (_gate(gate_name, REJECT, "INVALID_ROW", "profile.row must be a mapping",
                      {"attempted_profile": attempted}), attempted, None, None)
    try:
        description = rust_adapter.rust_profile_description()
        registry = Registry()
        rust_adapter.register_rust_profile(registry)
        selection = rust_adapter.select_rust(
            registry, snapshot, target_path, build_target,
            requested_language=rust_adapter.LANGUAGE,
        )
        if not isinstance(selection, Selection) or selection.language != rust_adapter.LANGUAGE:
            raise FirstChainError(
                "NON_RUST_PROFILE", "selected profile is not Rust",
                {"language": getattr(selection, "language", None)},
            )
        if (selection.profile_id != description.profile_id
                or selection.revision != description.revision
                or selection.rules_digest != description.rules_digest):
            raise FirstChainError(
                "PROFILE_MISMATCH",
                "selection differs from registered Rust profile",
            )
        supplied = profile_input.get("selection")
        if supplied is not None:
            if not isinstance(supplied, Selection):
                raise FirstChainError(
                    "INVALID_SELECTION", "profile.selection must be a Selection object",
                )
            if supplied != selection:
                raise FirstChainError(
                    "PROFILE_BINDING_MISMATCH",
                    "supplied selection differs from registry selection",
                )
        if raw_row.get("training_eligible", False) is not False:
            raise FirstChainError("TRAINING_ELIGIBLE_FLIP", "profile row must stay ineligible")
        bound_row = rust_adapter.bind_rust_row(dict(raw_row), selection)
        rust_adapter.validate_rust_row(bound_row, selection)
    except ProfileRegistryError as exc:
        details = dict(exc.details)
        details["attempted_profile"] = attempted
        return (_gate(gate_name, REJECT, exc.code, exc.message, details),
                attempted, None, None)
    except FirstChainError as exc:
        details = dict(exc.details)
        details["attempted_profile"] = attempted
        return (_gate(gate_name, REJECT, exc.code, exc.message, details),
                attempted, None, None)
    identity = _profile_identity(selection, bound_row)
    return (_gate(
        gate_name, PASS, "PROFILE_BOUND",
        "Rust profile identity and row binding verified",
        {"profile_id": selection.profile_id, "revision": selection.revision,
         "profile_ref": selection.profile_ref, "language": selection.language,
         "language_version": selection.language_version,
         "toolchain_version": selection.toolchain_version,
         "selection_digest": selection.selection_digest,
         "training_eligible": False},
    ), identity, selection, bound_row)


def _chain_criterion_gate(chain, candidate):
    gate_name = "chain_criterion"
    criteria = candidate.get("criteria")
    if criteria is not None and not isinstance(criteria, Mapping):
        return _gate(gate_name, REJECT, "INVALID_CRITERIA",
                     "candidate.criteria must be a mapping")
    if chain == COMPLETION:
        if "continuation_criterion" in candidate:
            value = candidate.get("continuation_criterion")
            source = "continuation_criterion"
        elif isinstance(criteria, Mapping) and "continuation" in criteria:
            value = criteria.get("continuation")
            source = "criteria.continuation"
        else:
            value, source = None, "continuation_criterion"
        missing_code, present_code = (
            "CONTINUATION_CRITERION_MISSING", "CONTINUATION_CRITERION_PRESENT")
        reason = "completion continuation criterion"
    else:
        if "repair_criterion" in candidate:
            value = candidate.get("repair_criterion")
            source = "repair_criterion"
        elif isinstance(criteria, Mapping) and "repair" in criteria:
            value = criteria.get("repair")
            source = "criteria.repair"
        else:
            value, source = None, "repair_criterion"
        missing_code, present_code = ("REPAIR_CRITERION_MISSING", "REPAIR_CRITERION_PRESENT")
        reason = "repair criterion"
    if not _criterion_present(value):
        return _gate(gate_name, PENDING, missing_code, reason + " is missing",
                     {"chain": chain, "criterion_source": source, "present": False})
    return _gate(gate_name, PASS, present_code, reason + " present",
                 {"chain": chain, "criterion_source": source, "present": True})


def _rs_summary(result):
    return {
        "status": result.status,
        "missing_evidence": result.missing.name if result.missing else None,
        "positive_violations": [
            [key, list(value)] for key, value in result.positive_violations
        ],
        "variant_violations": list(result.variant_violations),
        "handoff_obligations": list(result.obligations),
    }


def _rs_toolchain_unknown(exc, case_id=None, candidate_key=None):
    probe = rust_adapter.probe_rust_tooling(require_cargo=True)
    if probe.get("status") != rust_adapter.STATUS_OK:
        return _gate(
            "rs1_6_acceptance", PENDING, "RS_TOOLCHAIN_UNAVAILABLE",
            "RS1-RS6 acceptance cannot execute without rustc/cargo",
            {"case_id": case_id, "candidate_key": candidate_key,
             "reason": probe.get("reason"), "toolchain": probe,
             "error_type": type(exc).__name__},
        )
    return _gate(
        "rs1_6_acceptance", REJECT, "RS1_6_ACCEPTANCE_ERROR",
        "RS1-RS6 acceptance execution failed",
        {"case_id": case_id, "candidate_key": candidate_key,
         "error_type": type(exc).__name__, "error": _clip(str(exc), 300)},
    )


def _rs_acceptance_gate(candidate, selection):
    gate = "rs1_6_acceptance"
    config = candidate.get("rs_acceptance", {})
    if not isinstance(config, Mapping) or set(config) - {"removed_evidence", "candidates"}:
        return _gate(gate, REJECT, "UNKNOWN_RS_EVIDENCE",
                     "RS acceptance accepts only removed_evidence and candidates")
    removed = config.get("removed_evidence", {})
    candidates = config.get("candidates", {})
    if (not isinstance(removed, Mapping) or set(removed) - set(RS_CASE_ORDER)
            or not isinstance(candidates, Mapping) or set(candidates) - set(RS_CASE_ORDER)):
        return _gate(gate, REJECT, "UNKNOWN_RS_CASE", "unrecognized RS case selection")
    summaries = {}
    obligations = []
    for case_id in RS_CASE_ORDER:
        names = removed.get(case_id, ())
        known = rs.CASES[case_id].evidence.name
        if (not isinstance(names, (list, tuple)) or len(names) > 1
                or any(name != known for name in names)):
            return _gate(gate, REJECT, "UNKNOWN_RS_EVIDENCE",
                         "unrecognized RS evidence removal", {"case_id": case_id})
        if candidates.get(case_id, "reference") not in RS_CANDIDATE_KEYS:
            return _gate(gate, REJECT, "UNKNOWN_RS_CANDIDATE",
                         "unrecognized RS fixture choice", {"case_id": case_id})
        if names:
            result = rs.check_acceptance(case_id, removed_evidence=names)
            summaries[case_id] = _rs_summary(result)
            obligations.extend(result.obligations)
    if summaries:
        return _gate(gate, PENDING, "RS_EVIDENCE_MISSING",
                     "required acceptance evidence was removed",
                     {"cases": summaries, "handoff_obligations": obligations})

    probe = rust_adapter.probe_rust_tooling(require_cargo=True)
    version = rust_adapter.check_rust_version(selection.toolchain_version, probe=probe)
    if version["status"] != rust_adapter.STATUS_OK:
        code = ("RS_TOOLCHAIN_UNAVAILABLE" if probe["status"] != rust_adapter.STATUS_OK
                else "RS_TOOLCHAIN_VERSION_MISMATCH")
        return _gate(gate, PENDING, code, "locked RS acceptance toolchain unavailable",
                     {"reason": version["reason"], "expected": version["expected"],
                      "actual": version["actual"]})
    failed = []
    for case_id in RS_CASE_ORDER:
        key = candidates.get(case_id, "reference")
        try:
            result = rs.check_acceptance(case_id)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            return _rs_toolchain_unknown(exc, case_id, key)
        summary = _rs_summary(result)
        violations = (result.variant_violations if key == "variant"
                      else dict(result.positive_violations).get(key, ()))
        summary.update(candidate=key, candidate_violations=list(violations))
        summaries[case_id] = summary
        obligations.extend(result.obligations)
        if result.status != rs.PASS or violations:
            failed.append(case_id)
    details = {"cases": summaries, "handoff_obligations": list(dict.fromkeys(obligations)),
               "failed_cases": failed}
    if failed:
        return _gate(gate, REJECT, "RS_ACCEPTANCE_FAILED",
                     "selected RS fixtures failed acceptance", details)
    return _gate(gate, PASS, "RS_ACCEPTANCE_PASSED",
                 "RS1–RS6 positive, variant and handoff checks passed", details)


def _fixture_manifest(package, features, panic, overflow):
    lines = [
        "[package]", f'name = "{package}"', 'version = "0.0.0"',
        'edition = "2021"', "build = false", "[features]", "default = []",
        *(f"{name} = []" for name in sorted(features)),
        "[profile.dev]", f'panic = "{panic}"',
        f'overflow-checks = {str(overflow).lower()}',
    ]
    return "\n".join(lines) + "\n"


def _fixture_lock(package):
    return f'version = 3\n\n[[package]]\nname = "{package}"\nversion = "0.0.0"\n'


def _build_digest(manifest, cargo_version, target, features, independent_tests):
    return digest({
        "manifest": manifest, "cargo_version": cargo_version, "target": target,
        "features": list(features), "independent_tests": rr.sha256_text(independent_tests),
    })


def _fixture_build(repo, build, selection):
    required = ("edition", "features", "panic", "overflow_checks", "target",
                "cargo_lock", "cargo_version")
    missing = [key for key in required if build.get(key) is None]
    if missing:
        raise FirstChainError("BUILD_EVIDENCE_MISSING", "locked build facts are missing",
                              {"missing": missing})
    package, tests = repo.get("package"), repo.get("independent_tests")
    features, target = build["features"], build["target"]
    if (not isinstance(package, str) or not _CRATE_NAME.fullmatch(package)
            or not isinstance(tests, str) or not tests.strip()
            or not _TARGET_TRIPLE.fullmatch(target)
            or any(name == "default" or not _SAFE_FEATURE.fullmatch(name) for name in features)
            or not isinstance(build["cargo_version"], str) or not build["cargo_version"].strip()):
        raise FirstChainError("INVALID_REPO_FRAGMENT", "invalid local crate fixture or build lock")
    manifest = _fixture_manifest(package, features, build["panic"], build["overflow_checks"])
    lock = _fixture_lock(package)
    if (build["cargo_lock"] != rr.sha256_text(lock)
            or selection.dependency_digest != rr.sha256_text(lock)
            or selection.build_digest != _build_digest(
                manifest, build["cargo_version"], target, features, tests)):
        raise FirstChainError("BUILD_BINDING_MISMATCH",
                              "crate fixture differs from locked build identity")
    return manifest, lock


def _checked_fragment(repo, selection):
    root = repo.get("root")
    if not isinstance(root, (str, Path)) or not Path(root).is_dir():
        raise FirstChainError("INVALID_REPO_FRAGMENT", "a local Git fixture root is required")
    path = _safe_relative(selection.target_path)
    commit = selection.commit
    if not _GIT_COMMIT.fullmatch(commit):
        raise FirstChainError("INVALID_REPO_FRAGMENT", "a full Git commit ID is required")
    root = Path(root).resolve()
    if _run_git(root, "rev-parse", "--show-toplevel") != str(root):
        raise FirstChainError("INVALID_REPO_FRAGMENT", "root must be the Git worktree root")
    if _run_git(root, "cat-file", "-t", commit) != "commit":
        raise FirstChainError("INVALID_REPO_FRAGMENT", "pinned object must be a Git commit")
    ref = f"{commit}:{path}"
    blob = _run_git(root, "rev-parse", "--verify", ref)
    raw = _run_git(root, "cat-file", "blob", ref, binary=True)
    if selection.blob != rr.sha256_bytes(raw):
        raise FirstChainError("REPO_BINDING_MISMATCH", "Git blob differs from the selected blob")
    span = repo.get("target_span")
    symbol = repo.get("symbol")
    replacement = repo.get("replacement")
    if (not isinstance(span, (list, tuple)) or len(span) != 2
            or any(type(offset) is not int for offset in span)
            or not 0 <= span[0] < span[1] <= len(raw)
            or not isinstance(symbol, str) or not _CRATE_NAME.fullmatch(symbol)
            or not isinstance(replacement, str) or not replacement.strip()):
        raise FirstChainError("INVALID_REPO_FRAGMENT", "explicit Rust symbol, byte span and replacement required")
    start, end = span
    prefix, answer, suffix = (part.decode("utf-8") for part in (raw[:start], raw[start:end], raw[end:]))
    # The local fixture has one outer function, and the edit is inside its body.
    signature = re.match(r"\A\s*(?:pub\s+)?fn\s+" + re.escape(symbol) + r"\s*\([^{}]*\)[^{]*\{",
                         prefix)
    if (signature is None or not suffix.rstrip().endswith("}") or not answer.strip()):
        raise FirstChainError("INVALID_REPO_FRAGMENT", "span must preserve the fixture signature and closing brace")
    target_sha = rr.sha256_text(answer)
    info = {"repo": selection.repo, "commit": commit, "path": path, "blob": blob,
            "symbol": symbol, "target_sha256": target_sha, "target_span": list(span)}
    return info, answer, (prefix, suffix), prefix + replacement + suffix, raw


def _verify_fixture(crate, repo, build, selection, configs):
    receipt = rust_adapter.verify_rust_crate(
        crate, expected_version=selection.toolchain_version, package=repo["package"],
        features=build["features"], target=build["target"], overflow_checks=configs,
    )
    rust_adapter.validate_rust_receipt(receipt, selection=selection)
    return receipt


def _real_repo_gate(chain, candidate, selection):
    gate = "toolchain_repo_validation"
    repo = candidate.get("repo")
    if not isinstance(repo, Mapping):
        return _gate(gate, REJECT, "REAL_REPO_EVIDENCE_MISSING", "local fixture is required"), None
    build = candidate["profile"]["snapshot"]["build_targets"][selection.build_target]
    try:
        info, answer, visible, source, original = _checked_fragment(repo, selection)
        manifest, lock = _fixture_build(repo, build, selection)
        probe = rust_adapter.probe_rust_tooling(require_cargo=True)
        if probe["status"] != rust_adapter.STATUS_OK:
            return _gate(gate, PENDING, "RUST_TOOLCHAIN_UNKNOWN",
                         "Rust crate tooling unavailable", {"reason": probe["reason"]}), None
        cargo_version = probe["cargo"]["numeric_version"]
        if build["cargo_version"] != cargo_version:
            return _gate(gate, PENDING, "CARGO_VERSION_MISMATCH", "locked Cargo version unavailable",
                         {"expected": build["cargo_version"], "actual": cargo_version}), None
        overrides = ("CARGO_ENCODED_RUSTFLAGS", "RUSTC", "RUSTC_WRAPPER",
                     "RUSTC_WORKSPACE_WRAPPER", "CARGO_BUILD_RUSTC",
                     "CARGO_PROFILE_TEST_PANIC", "CARGO_PROFILE_DEV_PANIC")
        if any(os.environ.get(name) for name in overrides) or build["panic"] != "unwind":
            return _gate(gate, PENDING, "CARGO_BUILD_UNSUPPORTED",
                         "local Cargo test configuration cannot enforce the build lock"), None
        with tempfile.TemporaryDirectory(prefix="p1_02e_crate_") as temp:
            crate = Path(temp)
            (crate / "src").mkdir()
            (crate / "tests").mkdir()
            (crate / "Cargo.toml").write_text(manifest, encoding="utf-8")
            (crate / "Cargo.lock").write_text(lock, encoding="utf-8")
            (crate / "tests/independent.rs").write_text(repo["independent_tests"], encoding="utf-8")
            source_path = crate / "src/lib.rs"
            source_path.write_bytes(original)
            configs = ((True, False),) if chain == COMPLETION else ((True,), (False,))
            baselines = [_verify_fixture(crate, repo, build, selection, flags) for flags in configs]
            baseline = [{"status": run["status"], "reason": run["reason"],
                         "overflow_checks": run["overflow_checks"]} for run in baselines]
            if any(run["status"] == rust_adapter.STATUS_UNKNOWN for run in baselines):
                return _gate(gate, PENDING, "RUST_BASELINE_UNKNOWN",
                             "original fixture could not be evaluated", {"baseline": baseline}), None
            if chain == COMPLETION:
                sound = baselines[0]["status"] == rust_adapter.STATUS_PASS
            else:
                sound = all(run["reason"] == "CARGO_TEST_FAILED"
                            and "test result: FAILED" in run["results"][-1]["stdout"]
                            for run in baselines)
            if not sound:
                return _gate(gate, REJECT, "RUST_BASELINE_MISMATCH",
                             "original fixture did not establish the requested baseline",
                             {"baseline": baseline}), None
            source_path.write_text(source, encoding="utf-8")
            receipt = _verify_fixture(crate, repo, build, selection, (True, False))
    except (FirstChainError, ProfileRegistryError) as exc:
        status = PENDING if exc.code in {"BUILD_EVIDENCE_MISSING", "REPO_GIT_UNAVAILABLE"} else REJECT
        return _gate(gate, status, exc.code, exc.message, exc.details), None
    except (OSError, ValueError) as exc:
        return _gate(gate, REJECT, "REAL_REPO_VALIDATION_FAILED", "fixture could not be verified",
                     {"error_type": type(exc).__name__}), None

    if receipt["status"] == rust_adapter.STATUS_UNKNOWN:
        return _gate(gate, PENDING, "RUST_TOOLCHAIN_UNKNOWN",
                     "Rust crate verification could not execute", {"reason": receipt["reason"]}), None
    cargo_version = receipt["tooling"]["cargo"]["numeric_version"]
    if build["cargo_version"] != cargo_version:
        return _gate(gate, PENDING, "CARGO_VERSION_MISMATCH", "locked Cargo version unavailable",
                     {"expected": build["cargo_version"], "actual": cargo_version}), None
    results = [{key: entry[key] for key in ("stage", "returncode", "overflow_checks", "test_passed")
                if key in entry} for entry in receipt["results"]]
    details = {**info, "cargo_version": cargo_version, "target": build["target"],
               "features": list(build["features"]), "panic": build["panic"],
               "baseline": baseline, "results": results,
               "test_passed": receipt.get("test_passed", 0)}
    if receipt["status"] != rust_adapter.STATUS_PASS:
        return _gate(gate, REJECT, receipt["reason"], "locked offline crate verification failed",
                     details), None
    if [item["overflow_checks"] for item in results if item["stage"] == "test"] != [True, False]:
        return _gate(gate, REJECT, "INCOMPLETE_RUST_VERIFICATION", "both overflow configurations must run",
                     details), None
    info.update(answer=answer, visible=visible, split=repo.get("split"))
    return _gate(gate, PASS, "RUST_CRATE_VERIFIED",
                 "pinned fixture passed locked offline Cargo verification", details), info


def _context_strings(context):
    if isinstance(context, str):
        yield context
    elif isinstance(context, Mapping):
        for item in context.values():
            yield from _context_strings(item)
    elif isinstance(context, (list, tuple)):
        for item in context:
            yield from _context_strings(item)
    else:
        raise FirstChainError("INVALID_LEAKAGE_INPUT", "visible context must contain only text")


def _isolation_records(leak, info):
    group = digest([info[key] for key in ("repo", "commit", "path")])
    identity = {key: info[key] for key in ("repo", "commit", "path", "target_sha256")}
    split = info["split"]
    if split not in _ALLOWED_SPLITS:
        raise FirstChainError("INVALID_SPLIT", "fixture must declare train/validation/test")
    base = dict(identity, source_group_id=group, split=split,
                record_id="local-rust-fixture", supervision_key=info["target_sha256"])
    records = leak.get("records", ())
    if not isinstance(records, (list, tuple)):
        raise FirstChainError("INVALID_ISOLATION_RECORDS", "isolation records must be a sequence")
    for item in records:
        if not isinstance(item, Mapping) or item.get("split") not in _ALLOWED_SPLITS:
            raise FirstChainError("INVALID_ISOLATION_RECORDS", "each isolation record must declare a split")
        if item["split"] != split and all(item.get(key) == info[key]
                                          for key in ("repo", "commit", "path")):
            raise FirstChainError("ISOLATION_CONFLICT", "pinned fixture file occurs in different splits")
    split_by_key = {}
    for item in [base, *records]:
        binding = item.get("binding", {})
        if not isinstance(binding, Mapping):
            raise FirstChainError("INVALID_ISOLATION_RECORDS", "record binding must be a mapping")
        for key in ("supervision_key", "target_sha256", "candidate_ref", "target_ref"):
            if key in item and key in binding and item[key] != binding[key]:
                raise FirstChainError("EVIDENCE_BINDING_MISMATCH", "record and binding disagree",
                                      {"field": key})
            value = item.get(key, binding.get(key))
            if value is None:
                continue
            if not isinstance(value, str) or not value:
                raise FirstChainError("INVALID_ISOLATION_RECORDS", "isolation reference must be text")
            if split_by_key.setdefault((key, value), item["split"]) != item["split"]:
                raise FirstChainError("ISOLATION_CONFLICT", "evidence occurs in different splits",
                                      {"field": key})
    return [base, *records]


def _leakage_isolation_gate(candidate, info, exclusion_table):
    gate = "leakage_isolation"
    leak = candidate.get("leakage", {})
    try:
        if not isinstance(leak, Mapping):
            raise FirstChainError("INVALID_LEAKAGE_INPUT", "leakage input must be a mapping")
        for key, value in (("target", info["answer"]), ("target_sha256", info["target_sha256"])):
            if key in leak and leak[key] != value:
                raise FirstChainError("EVIDENCE_BINDING_MISMATCH", "leakage target differs from pinned span",
                                      {"field": key})
        if "context" not in leak:
            raise FirstChainError("LEAKAGE_EVIDENCE_MISSING", "visible prompt/context evidence is required")
        contexts = tuple(_context_strings(leak["context"]))
        if not any(item.strip() for item in contexts):
            raise FirstChainError("LEAKAGE_EVIDENCE_MISSING", "visible prompt/context evidence is empty")
        targets = (info["answer"].strip(), candidate["repo"]["replacement"].strip())
        if any(answer in text for text in (*info["visible"], *contexts) for answer in targets):
            raise FirstChainError("ANSWER_LEAK", "private answer appears in visible context")
        provenance = leak.get("provenance", {})
        values = leak.get("exclusion_values", ())
        if (not isinstance(provenance, Mapping) or not isinstance(values, (tuple, list))
                or any(not isinstance(item, str) for item in values)):
            raise FirstChainError("INVALID_PROVENANCE", "invalid exclusion evidence")
        for key in ("repo", "commit", "path", "symbol"):
            if key in provenance and provenance[key] != info[key]:
                raise FirstChainError("EVIDENCE_BINDING_MISMATCH", "provenance differs from pinned fixture",
                                      {"field": key})
        table = exclusion_table if exclusion_table is not None else ExclusionTable.load()
        if not isinstance(table, ExclusionTable):
            raise FirstChainError("INVALID_PROVENANCE", "exclusion table has invalid type")
        matches = table.matches(structured_identities(info, dict(provenance), values))
        if matches:
            raise FirstChainError("EXCLUSION_MATCH", "fixture matches contamination exclusions",
                                  {"matches": matches, "exclusion_sha256": table.sha256})
        grouping = rr.assign_groups(_isolation_records(leak, info))
    except FirstChainError as exc:
        return _gate(gate, REJECT, exc.code, exc.message, exc.details)
    except (rr.FIMReject, TypeError, ValueError, AttributeError) as exc:
        return _gate(gate, REJECT, "ISOLATION_CONFLICT", "source group isolation failed",
                     {"isolation_code": getattr(exc, "code", type(exc).__name__)})
    except OSError:
        return _gate(gate, REJECT, "EXCLUSION_TABLE_UNAVAILABLE", "exclusion table could not be read")
    return _gate(gate, PASS, "LEAKAGE_ISOLATION_CLEAR", "context and source groups passed isolation",
                 {"target_sha256": info["target_sha256"], "counts": grouping["counts"],
                  "exclusion_sha256": table.sha256, "training_eligible": False})


def _policy_flip(value):
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key in ("training_eligible", *_POLICY_FLIP_KEYS) and item is not False:
                return key
            nested = _policy_flip(item)
            if nested:
                return nested
    elif isinstance(value, (list, tuple)):
        for item in value:
            nested = _policy_flip(item)
            if nested:
                return nested
    return None


def _production_gate(candidate, selection, bound_row):
    gate = "production_policy"
    flip = _policy_flip(candidate)
    if flip:
        code = "TRAINING_ELIGIBLE_FLIP" if flip == "training_eligible" else "FORMAL_SWITCH_FORBIDDEN"
        return _gate(gate, REJECT, code, "candidate requests a forbidden policy switch", {"field": flip})
    result = policy_decide(bound_row, selection, None, production_enabled=PRODUCTION_ENABLED)
    if (result["code"] != "PRODUCTION_CLOSED" or result["accepted"] is not False
            or result["manifest"] is not None or result["training_eligible"] is not False):
        return _gate(gate, REJECT, "POLICY_NOT_CLOSED", "policy boundary returned an unexpected result")
    return _gate(gate, PASS, "PRODUCTION_CLOSED", "production policy confirmed closure",
                 {"accepted": False, "manifest": None, "training_eligible": False,
                  "production_enabled": False, "formal_export_enabled": False})


def run_chain(chain, candidate, *, exclusion_table=None):
    """Judge a trusted local fixture on one independently controlled chain."""
    if chain not in CHAINS:
        raise FirstChainError("UNKNOWN_CHAIN", "unknown first chain", {"chain": chain})
    if not isinstance(candidate, Mapping):
        raise FirstChainError("INVALID_CANDIDATE", "candidate must be a mapping")
    profile_gate, identity, selection, bound = _profile_gate(candidate)
    repo_info = None

    def repo_gate():
        nonlocal repo_info
        result, repo_info = _real_repo_gate(chain, candidate, selection)
        return result

    gates = [profile_gate]
    steps = (
        lambda: _chain_criterion_gate(chain, candidate),
        lambda: _rs_acceptance_gate(candidate, selection),
        repo_gate,
        lambda: _leakage_isolation_gate(candidate, repo_info, exclusion_table),
        lambda: _production_gate(candidate, selection, bound),
    )
    for step in steps:
        if gates[-1].status != PASS:
            break
        gates.append(step())
    terminal = gates[-1].status
    reasons = (f"{gates[-1].gate}:{gates[-1].code}:{gates[-1].reason}",) if terminal != PASS else ()
    obligations = tuple(gates[2].details.get("handoff_obligations", ())) if len(gates) > 2 else ()
    gates.extend(_gate(name, NOT_RUN, "NOT_RUN", "earlier gate did not pass")
                 for name in GATE_ORDER[len(gates):])
    return ChainDecision(chain, identity, tuple(gates), terminal, reasons, obligations)


def run_completion_chain(candidate, *, exclusion_table=None):
    return run_chain(COMPLETION, candidate, exclusion_table=exclusion_table)


def run_repair_chain(candidate, *, exclusion_table=None):
    return run_chain(REPAIR, candidate, exclusion_table=exclusion_table)


def _require_rehearsal_selection(selection):
    if not isinstance(selection, Selection):
        raise rehearsal.RehearsalError("INVALID_SELECTION", "a Rust registry Selection is required")
    if selection.language != rust_adapter.LANGUAGE:
        raise rehearsal.RehearsalError("LANGUAGE_CONFLICT", "rehearsal selection must be Rust")
    description = rust_adapter.rust_profile_description()
    fields = ("profile_id", "revision", "language_version", "rules_digest", "capabilities")
    if any(getattr(selection, key) != getattr(description, key) for key in fields):
        raise rehearsal.RehearsalError("PROFILE_MISMATCH", "selection differs from registered Rust profile")
    try:
        rust_adapter.bind_rust_row({}, selection)
    except ProfileRegistryError as exc:
        raise rehearsal.RehearsalError(exc.code, exc.message, exc.details) from exc


def migrate_legacy_rows(legacy_rows, *, selection):
    _require_rehearsal_selection(selection)
    return rehearsal.migrate_legacy_rows(legacy_rows, selection=selection)


def build_dry_run_manifest(rows, *, selection, release_id, previous_release_id=None,
                           evidence_valid=True):
    _require_rehearsal_selection(selection)
    release = rehearsal.build_dry_run_manifest(
        rows, selection=selection, release_id=release_id,
        previous_release_id=previous_release_id, evidence_valid=evidence_valid,
    )
    for entry in release["rows"]:
        if entry["row"].get("bucket") not in BUCKET_ORDER:
            raise rehearsal.RehearsalError("UNKNOWN_BUCKET", "derived row requires a known bucket")
    return release


def _check_consumed_entries(result, entries):
    updated = False
    for verdict, entry in zip(result["results"], entries):
        if verdict["status"] != PASS:
            continue
        if set(entry) != {"manifest", "row"}:
            code, reason = "MANIFEST_INVALID", "manifest line contains unknown fields"
        elif entry["row"].get("bucket") not in BUCKET_ORDER:
            code, reason = "UNKNOWN_BUCKET", "manifest row requires a known bucket"
        else:
            continue
        verdict.update(status=REJECT, code=code, reason=reason, details={})
        updated = True
    if not updated:
        return result
    return rehearsal._summarize_consumption(
        result["results"], release_id=result["release_id"], release_digest=result["release_digest"],
    )


def consume_dry_run_manifest(manifest, *, selection):
    _require_rehearsal_selection(selection)
    result = rehearsal.consume_dry_run_manifest(manifest, selection=selection)
    entries = manifest.get("rows") if isinstance(manifest, Mapping) else None
    return _check_consumed_entries(result, entries) if isinstance(entries, list) else result


def consume_dry_run_jsonl(jsonl_text, *, selection):
    _require_rehearsal_selection(selection)
    result = rehearsal.consume_dry_run_jsonl(jsonl_text, selection=selection)
    if not isinstance(jsonl_text, str):
        return result
    entries = []
    for line in jsonl_text.splitlines():
        if line.strip():
            try:
                entries.append(parse(line))
            except (TypeError, ValueError):
                entries.append(None)
    return _check_consumed_entries(result, entries)


def run_rehearsal(legacy_rows, *, selection, release_id, cost_items, declared_cost_totals=None,
                  human_review=None, previous_release=None, retraction=None, evidence_valid=True):
    """Run the P0-06 lifecycle using a Rust selection and an optional valid fallback."""
    _require_rehearsal_selection(selection)
    if previous_release is not None:
        previous = consume_dry_run_manifest(previous_release, selection=selection)
        if previous["status"] != PASS:
            raise rehearsal.RehearsalError("INVALID_PREVIOUS_RELEASE",
                                           "previous release failed dry-run consumption",
                                           {"cause": previous["code"]})
    result = rehearsal.run_rehearsal(
        legacy_rows, selection=selection, release_id=release_id, cost_items=cost_items,
        declared_cost_totals=declared_cost_totals, human_review=human_review,
        previous_release=previous_release, retraction=retraction, evidence_valid=evidence_valid,
    )
    return {**result, "ticket": "P1-02e", "scope": REHEARSAL_SCOPE,
            "profile_ref": selection.profile_ref, "selection_digest": selection.selection_digest}


serialize_dry_run_manifest = rehearsal.serialize_dry_run_manifest
reconcile_cost_ledger = rehearsal.reconcile_cost_ledger
evaluate_human_review = rehearsal.evaluate_human_review
