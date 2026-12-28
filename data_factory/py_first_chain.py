"""P0-05b Python first-chain integration for completion and repair (offline).

Two explicit first-link chains, ``completion`` and ``repair``, reuse only
existing read-only interfaces: P0-02 profile identity binding
(``language_adapters.python``, ``profile_registry``, ``profile_binding``);
PY1-PY6 acceptance (``py1_6_acceptance.assess``/``check_acceptance``);
local repository verification (``real_repo_fim.fim_from_function`` and
``verify_fim_sample`` over a temporary Git repository built solely from the
caller's in-memory fixture source); leakage/isolation
(``contamination.structured_identities``, ``ExclusionTable`` and
``real_repo_fim.assign_groups``); and production policy
(``production_policy.decide`` with formal export forced closed).

No network, model/teacher call, ``.env``/secret read, or access to
``reports/data_factory/runs/`` occurs here. Unknown chain names and unknown
evidence are rejected explicitly, never guessed.
"""
from __future__ import annotations

import copy
import os
import subprocess
import tempfile
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import cp_minimal as cp
from . import py1_6_acceptance as p16
from . import real_repo_fim as rr
from .contamination import ExclusionTable, structured_identities
from .language_adapters.python import (
    LANGUAGE,
    python_profile_description,
    register_python_profile,
    select_python,
)
from .profile_binding import bind_row, validate_row_binding
from .profile_registry import ProfileRegistryError, Registry, Selection
from .production_policy import decide as policy_decide

VERSION = "py-first-chain-0.1"
PROPOSAL_PATH = "docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md"
P0_05_ROW = (
    "P0-05 Python 实现首批 | 02、03；有计划时加 04 | 先接已有独立测试的 "
    "completion 和 repair，PY1–6、真实仓库验证、泄漏和隔离通过。续写缺判据只关续写"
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
    "py1_6_acceptance",
    "real_repo_validation",
    "leakage_isolation",
    "production_policy",
)
TRAINING_ELIGIBLE = False
FORMAL_EXPORT_ENABLED = False
_ALLOWED_SPLITS = ("train", "validation", "test")
_POLICY_FLIP_KEYS = ("production_enabled", "formal_export_enabled")
_BINDING_KEYS = (
    "repo", "commit", "path", "symbol", "source_group_id", "supervision_key",
    "target_sha256", "candidate_ref", "target_ref",
)


class FirstChainError(ValueError):
    """Deterministic first-chain rejection (unknown chain/evidence or bad input)."""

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
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path:
        raise FirstChainError("INVALID_REPO_FRAGMENT", "path must be repo-relative",
                              {"path": path})
    if any(part in {"", ".", ".."} for part in path.split("/")):
        raise FirstChainError("INVALID_REPO_FRAGMENT", "path contains unsafe component",
                              {"path": path})
    return path


@contextmanager
def _offline_git_env(root):
    keys = (
        "HOME", "XDG_CONFIG_HOME", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL",
        "GIT_TERMINAL_PROMPT", "GIT_ALLOW_PROTOCOL", "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
        "GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE",
    )
    previous = {key: os.environ.get(key) for key in keys}
    try:
        os.environ.update({
            "HOME": str(root), "XDG_CONFIG_HOME": str(root),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "",
            "GIT_AUTHOR_NAME": "P0-05b Fixture",
            "GIT_AUTHOR_EMAIL": "p0-05b@example.invalid",
            "GIT_COMMITTER_NAME": "P0-05b Fixture",
            "GIT_COMMITTER_EMAIL": "p0-05b@example.invalid",
            "GIT_AUTHOR_DATE": "2000-01-01T00:00:00+0000",
            "GIT_COMMITTER_DATE": "2000-01-01T00:00:00+0000",
        })
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _run_git(root, *args):
    process = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", *args],
        cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if process.returncode != 0:
        raise FirstChainError(
            "REAL_REPO_GIT_FAILED", "local fixture git operation failed",
            {"args": list(args),
             "stderr": process.stderr.decode("utf-8", "replace")[:300]},
        )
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
        description = python_profile_description()
        registry = Registry()
        register_python_profile(registry)
        selection = select_python(registry, snapshot, target_path, build_target,
                                  requested_language=LANGUAGE)
        if not isinstance(selection, Selection) or selection.language != LANGUAGE:
            raise FirstChainError("NON_PYTHON_PROFILE",
                                  "selected profile is not Python",
                                  {"language": getattr(selection, "language", None)})
        if (selection.profile_id != description.profile_id
                or selection.revision != description.revision
                or selection.rules_digest != description.rules_digest):
            raise FirstChainError("PROFILE_MISMATCH",
                                  "selection differs from registered Python profile")
        supplied = profile_input.get("selection")
        if supplied is not None:
            if not isinstance(supplied, Selection):
                raise FirstChainError("INVALID_SELECTION",
                                      "profile.selection must be a Selection object")
            if supplied != selection:
                raise FirstChainError("PROFILE_BINDING_MISMATCH",
                                      "supplied selection differs from registry selection")
        bound_row = bind_row(dict(raw_row), selection)
        validate_row_binding(bound_row, selection)
        if bound_row.get("training_eligible") is not False:
            raise FirstChainError("TRAINING_ELIGIBLE_FLIP",
                                  "bound row must keep training_eligible=false")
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
    return (_gate(gate_name, PASS, "PROFILE_BOUND",
                  "Python profile identity and row binding verified",
                  {"profile_id": selection.profile_id, "revision": selection.revision,
                   "profile_ref": selection.profile_ref, "language": selection.language,
                   "selection_digest": selection.selection_digest}),
            identity, selection, bound_row)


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
        code_missing, code_present = ("CONTINUATION_CRITERION_MISSING",
                                      "CONTINUATION_CRITERION_PRESENT")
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
        code_missing, code_present = ("REPAIR_CRITERION_MISSING",
                                      "REPAIR_CRITERION_PRESENT")
        reason = "repair criterion"
    if not _criterion_present(value):
        return _gate(gate_name, PENDING, code_missing, reason + " is missing",
                     {"chain": chain, "criterion_source": source, "present": False})
    return _gate(gate_name, PASS, code_present, reason + " present",
                 {"chain": chain, "criterion_source": source, "present": True})


def _py_acceptance_gate(candidate):
    gate_name = "py1_6_acceptance"
    py_input = candidate.get("py", {})
    if py_input is None:
        py_input = {}
    if not isinstance(py_input, Mapping):
        return _gate(gate_name, REJECT, "INVALID_PY_INPUT",
                     "candidate.py must be a mapping")
    removed_map = py_input.get("removed_evidence", {})
    observations = py_input.get("observations", {})
    candidate_keys = py_input.get("candidate_keys", {})
    for label, value in (("removed_evidence", removed_map),
                         ("observations", observations),
                         ("candidate_keys", candidate_keys)):
        if value is None:
            value = {}
        if not isinstance(value, Mapping):
            return _gate(gate_name, REJECT, "INVALID_PY_INPUT",
                         f"candidate.py.{label} must be a mapping")
        unknown_cases = sorted(set(value) - set(p16.CASE_ORDER))
        if unknown_cases:
            return _gate(gate_name, REJECT, "UNKNOWN_CASE",
                         "unknown PY acceptance case id",
                         {"mapping": label, "unknown_cases": unknown_cases})
        if label == "removed_evidence":
            removed_map = value
        elif label == "observations":
            observations = value
        else:
            candidate_keys = value
    for case_id, names in removed_map.items():
        if isinstance(names, str):
            names = [names]
        if (not isinstance(names, (list, tuple, set, frozenset))
                or any(not isinstance(item, str) for item in names)):
            return _gate(gate_name, REJECT, "INVALID_EVIDENCE",
                         f"{case_id}: removed_evidence must contain text names")
        spec = p16.case_spec(case_id)
        unknown = sorted(set(names) - {spec.evidence.name})
        if unknown:
            return _gate(gate_name, REJECT, "UNKNOWN_EVIDENCE",
                         f"{case_id}: unknown evidence {unknown}",
                         {"case_id": case_id, "unknown_evidence": unknown})
    summaries = {}
    pending_cases = []
    obligations = []
    for case_id in p16.CASE_ORDER:
        names = removed_map.get(case_id, ())
        if isinstance(names, str):
            names = [names]
        try:
            result = p16.check_acceptance(case_id, frozenset(names))
        except p16.AcceptanceError as exc:
            return _gate(gate_name, REJECT, "PY1_6_ACCEPTANCE_ERROR",
                         str(exc), {"case_id": case_id})
        summaries[case_id] = {
            "status": result.status,
            "removed_evidence": sorted(result.removed_evidence),
            "positive_violations": list(result.positive_violations),
            "variant_violations": [[key, list(value)]
                                   for key, value in result.variant_violations],
            "handoff_obligations": list(result.handoff_obligations),
        }
        if result.status == p16.PENDING:
            pending_cases.append(case_id)
            for item in result.handoff_obligations:
                if item not in obligations:
                    obligations.append(item)
        elif result.status == p16.FAIL:
            return _gate(gate_name, REJECT, "PY1_6_ACCEPTANCE_FAIL",
                         f"{case_id}: acceptance suite failed",
                         {"case_results": summaries})
    for case_id, observation in observations.items():
        try:
            violations = p16.assess(case_id, observation)
        except (p16.AcceptanceError, TypeError) as exc:
            return _gate(gate_name, REJECT, "PY1_6_ACCEPTANCE_ERROR",
                         str(exc), {"case_id": case_id})
        if violations:
            return _gate(gate_name, REJECT, "PY1_6_VARIANT_REJECTED",
                         f"{case_id}: candidate observation violates expected probes",
                         {"case_id": case_id, "violations": list(violations),
                          "source": "observation"})
    for case_id, key in candidate_keys.items():
        if not isinstance(key, str):
            return _gate(gate_name, REJECT, "INVALID_PY_CANDIDATE",
                         f"{case_id}: candidate key must be text")
        try:
            observation = p16.observe(case_id, key)
            violations = p16.assess(case_id, observation)
        except (p16.AcceptanceError, TypeError) as exc:
            return _gate(gate_name, REJECT, "UNKNOWN_PY_CANDIDATE",
                         str(exc), {"case_id": case_id, "candidate_key": key})
        if violations:
            return _gate(gate_name, REJECT, "PY1_6_VARIANT_REJECTED",
                         f"{case_id}: candidate variant violates expected probes",
                         {"case_id": case_id, "candidate_key": key,
                          "violations": list(violations), "source": "candidate_key"})
    if pending_cases:
        return _gate(gate_name, PENDING, "PY_EVIDENCE_REMOVED",
                     "designated PY evidence removed; explicit PENDING",
                     {"pending_cases": pending_cases,
                      "removed_evidence": {cid: summaries[cid]["removed_evidence"]
                                           for cid in pending_cases},
                      "handoff_obligations": obligations,
                      "case_results": summaries})
    return _gate(gate_name, PASS, "PY1_6_ACCEPTED",
                 "PY1-PY6 acceptance gate passed",
                 {"case_results": summaries})


def _real_repo_gate(candidate):
    gate_name = "real_repo_validation"
    repo_input = candidate.get("repo")
    if not isinstance(repo_input, Mapping):
        return (_gate(gate_name, REJECT, "REAL_REPO_EVIDENCE_MISSING",
                      "candidate.repo fixture is required"), None)
    repo = repo_input.get("repo")
    path = repo_input.get("path")
    symbol = repo_input.get("symbol")
    source = repo_input.get("source")
    for field, value in (("repo", repo), ("path", path),
                         ("symbol", symbol), ("source", source)):
        if not isinstance(value, str) or not value.strip():
            return (_gate(gate_name, REJECT, "INVALID_REPO_FRAGMENT",
                          f"repo.{field} must be nonempty text", {"field": field}), None)
    try:
        path = _safe_relative(path)
    except FirstChainError as exc:
        return _gate(gate_name, REJECT, exc.code, exc.message, exc.details), None
    marker = repo_input.get("marker")
    if marker is None:
        marker = "DF_P0_05B_MASK_" + rr.sha256_text(source)[:12]
    if not isinstance(marker, str) or not marker.strip():
        return (_gate(gate_name, REJECT, "INVALID_REPO_FRAGMENT",
                      "repo.marker must be nonempty text"), None)
    split = repo_input.get("split")
    if split is not None and split not in rr.ALLOWED_SPLITS:
        return (_gate(gate_name, REJECT, "INVALID_SPLIT",
                      "repo.split must be train/validation/test", {"split": split}), None)
    if "source_license" in repo_input:
        source_license = repo_input.get("source_license")
    else:
        source_license = {"decision": "local_fixture",
                          "formal_training_allowed": False,
                          "training_eligible": False}
    if "contamination" in repo_input:
        contamination = repo_input.get("contamination")
    else:
        contamination = {"status": "fixture_clear", "matches": [],
                         "training_eligible": False}
    try:
        with tempfile.TemporaryDirectory(prefix="p0_05b_repo_") as temp:
            root = Path(temp)
            with _offline_git_env(root):
                _run_git(root, "init", "-q")
                destination = root / path
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(source.encode("utf-8"))
                _run_git(root, "add", "--", path)
                _run_git(root, "commit", "-q", "-m", "P0-05b local fixture")
                commit = _run_git(root, "rev-parse", "HEAD")
                sample = rr.fim_from_function(
                    repo_root=root, repo=repo, commit=commit, path=path, symbol=symbol,
                    marker=marker, source_license=copy.deepcopy(source_license),
                    contamination=copy.deepcopy(contamination), split=split)
                verified = rr.verify_fim_sample(sample, repo_root=root)
    except (rr.FIMReject, cp.CPReject, FirstChainError, OSError, ValueError) as exc:
        return (_gate(gate_name, REJECT, "REAL_REPO_VALIDATION_FAILED",
                      "local fixture failed real_repo_fim validation",
                      {"error_type": type(exc).__name__, "error": str(exc)[:300]}), None)
    if verified.get("consistent") is not True:
        return (_gate(gate_name, REJECT, "REAL_REPO_INCONSISTENT",
                      "real_repo_fim.verify_fim_sample rejected the fixture",
                      {"reasons": list(verified.get("reasons", []))}), None)
    if sample.get("training_eligible") is not False:
        return (_gate(gate_name, REJECT, "TRAINING_ELIGIBLE_FLIP",
                      "real_repo_fim sample must keep training_eligible=false"), None)
    if sample.get("formal_admission") != "unchanged":
        return (_gate(gate_name, REJECT, "FORMAL_EXPORT_FORBIDDEN",
                      "real_repo_fim formal_admission must stay unchanged"), None)
    file_check = (verified.get("checks") or {}).get("file_source_check") or {}
    if file_check.get("raw_bytes_match_text") is not True:
        return (_gate(gate_name, REJECT, "REAL_REPO_INCONSISTENT",
                      "Git raw bytes do not match fixture source text"), None)
    reversibility = (sample.get("private") or {}).get("reversibility") or {}
    if reversibility.get("restored_matches_source") is not True:
        return (_gate(gate_name, REJECT, "REAL_REPO_MASK_INVALID",
                      "masked fixture is not reversible"), None)
    target_text = (sample.get("private") or {}).get("target_text") or ""
    target_sha = rr.sha256_text(target_text)
    details = {
        "repo": repo, "commit": commit, "path": path, "symbol": symbol,
        "sample_id": sample.get("sample_id"), "consistent": True,
        "raw_bytes_match_text": True,
        "masked_source_parses": bool(reversibility.get("masked_source_parses")),
        "target_sha256": target_sha, "training_eligible": False,
        "formal_admission": "unchanged",
    }
    info = {"sample": sample, "repo": repo, "commit": commit, "path": path,
            "symbol": symbol, "target": target_text, "target_sha256": target_sha,
            "contamination": contamination}
    return _gate(gate_name, PASS, "REAL_REPO_VERIFIED",
                 "local repository fragment verified via real_repo_fim", details), info


def _walk_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _walk_strings(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _walk_strings(item)


def _answer_leaks(targets, contexts):
    needles = []
    for target in targets:
        if not isinstance(target, str) or not target:
            continue
        if target not in needles:
            needles.append(target)
        stripped = target.strip()
        if stripped and stripped not in needles:
            needles.append(stripped)
    for index, context in enumerate(contexts):
        for text in _walk_strings(context):
            for needle in needles:
                if needle and needle in text:
                    return {"context_index": index,
                            "target_sha256": rr.sha256_text(needle)}
    return None


def _prepare_isolation_records(records, leak_input, repo_info, target_sha):
    if records is None:
        provenance = leak_input.get("provenance")
        if not isinstance(provenance, Mapping):
            provenance = {}
        source_group = (leak_input.get("source_group_id")
                        or rr.sha256_text(str(provenance.get("path") or target_sha)))
        records = [{
            "record_id": "current",
            "split": leak_input.get("split", "train"),
            "source_group_id": source_group,
            "supervision_key": (leak_input.get("supervision_key")
                                or ("target:" + target_sha)),
            "target_sha256": target_sha,
            "current": True,
        }]
    if not isinstance(records, (list, tuple)) or not records:
        raise FirstChainError("ISOLATION_EVIDENCE_MISSING",
                              "isolation records must be a nonempty sequence")
    normalized = []
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise FirstChainError("ISOLATION_EVIDENCE_MISSING",
                                  "isolation record must be a mapping",
                                  {"index": index})
        item = copy.deepcopy(dict(record))
        split = item.get("split")
        if split not in _ALLOWED_SPLITS:
            raise FirstChainError("INVALID_SPLIT",
                                  "isolation record has invalid split",
                                  {"index": index, "split": split})
        record_id = (item.get("record_id") or item.get("sample_id")
                     or item.get("variant_id"))
        if not isinstance(record_id, str) or not record_id.strip():
            raise FirstChainError("ISOLATION_EVIDENCE_MISSING",
                                  "isolation record needs a nonempty id",
                                  {"index": index})
        item["record_id"] = record_id
        group_id = item.get("source_group_id")
        if not isinstance(group_id, str) or not group_id.strip():
            raise FirstChainError("ISOLATION_EVIDENCE_MISSING",
                                  "isolation record needs source_group_id",
                                  {"index": index, "record_id": record_id})
        current = item.get("current") is True or record_id == "current"
        actual = {}
        if current and repo_info is not None:
            actual = {
                "repo": repo_info["repo"], "commit": repo_info["commit"],
                "path": repo_info["path"], "symbol": repo_info["symbol"],
                "target_sha256": target_sha,
            }
            for key, value in actual.items():
                if key in item and item[key] != value:
                    raise FirstChainError(
                        "EVIDENCE_BINDING_MISMATCH",
                        "current isolation record evidence disagrees with fixture",
                        {"index": index, "field": key})
                item.setdefault(key, value)
        binding = item.get("binding")
        if binding is not None:
            if not isinstance(binding, Mapping):
                raise FirstChainError("EVIDENCE_BINDING_MISMATCH",
                                      "isolation binding must be a mapping",
                                      {"index": index})
            for key in _BINDING_KEYS:
                if key in binding:
                    if key in item and binding[key] != item[key]:
                        raise FirstChainError(
                            "EVIDENCE_BINDING_MISMATCH",
                            "isolation record binding disagrees with record",
                            {"index": index, "field": key})
                    if current and key in actual and binding[key] != actual[key]:
                        raise FirstChainError(
                            "EVIDENCE_BINDING_MISMATCH",
                            "isolation binding disagrees with current evidence",
                            {"index": index, "field": key})
        normalized.append(item)
    return normalized


def _leakage_isolation_gate(candidate, repo_info, selection, exclusion_table=None):
    gate_name = "leakage_isolation"
    leak_input = candidate.get("leakage", {})
    if leak_input is None:
        leak_input = {}
    if not isinstance(leak_input, Mapping):
        return _gate(gate_name, REJECT, "INVALID_LEAKAGE_INPUT",
                     "candidate.leakage must be a mapping")
    repo_sample = repo_info.get("sample") if repo_info else None
    sample_target = ((repo_sample.get("private") or {}).get("target_text")
                     if repo_sample else None)
    provided_target = leak_input.get("target")
    if provided_target is not None and (not isinstance(provided_target, str)
                                        or not provided_target):
        return _gate(gate_name, REJECT, "INVALID_LEAKAGE_INPUT",
                     "leakage.target must be nonempty text")
    if (provided_target is not None and sample_target is not None
            and provided_target != sample_target):
        return _gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                     "leakage target differs from verified repository target")
    targets = [item for item in (provided_target, sample_target)
               if isinstance(item, str) and item]
    if not targets:
        return _gate(gate_name, REJECT, "LEAKAGE_EVIDENCE_MISSING",
                     "private target answer is required for leak checking")
    target_shas = [rr.sha256_text(item) for item in targets]
    expected_sha = leak_input.get("target_sha256")
    if expected_sha is not None and (not isinstance(expected_sha, str)
                                     or any(item != expected_sha for item in target_shas)):
        return _gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                     "leakage.target_sha256 does not match target",
                     {"expected": expected_sha, "actual": target_shas})
    if repo_info and repo_info.get("target_sha256"):
        if any(item != repo_info["target_sha256"] for item in target_shas):
            return _gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                         "target differs from verified repository target digest")
    explicit_context = leak_input.get("context")
    sample_visible = repo_sample.get("model_visible") if repo_sample else None
    contexts = [value for value in (explicit_context, sample_visible)
                if value is not None]
    if not contexts:
        return _gate(gate_name, REJECT, "LEAKAGE_EVIDENCE_MISSING",
                     "prompt/context is required for leak checking")
    leak = _answer_leaks(targets, contexts)
    if leak is not None:
        return _gate(gate_name, REJECT, "ANSWER_LEAK",
                     "private answer appears in visible prompt/context", leak)
    contamination = repo_info.get("contamination") if repo_info else None
    if isinstance(contamination, Mapping):
        if (contamination.get("matches") or contamination.get("blocked") is True
                or contamination.get("contaminated") is True):
            return _gate(gate_name, REJECT, "CONTAMINATION_MATCH",
                         "repository fixture declares contamination",
                         {"matches": contamination.get("matches", []),
                          "status": contamination.get("status")})
    provenance = leak_input.get("provenance", {})
    if provenance is None:
        provenance = {}
    if not isinstance(provenance, Mapping):
        return _gate(gate_name, REJECT, "INVALID_PROVENANCE",
                     "leakage.provenance must be a mapping")
    merged_provenance = dict(provenance)
    if repo_info:
        for key in ("repo", "commit", "path", "symbol"):
            if key in repo_info:
                merged_provenance.setdefault(key, repo_info[key])
    exclusion_values = leak_input.get("exclusion_values", [])
    if exclusion_values is None:
        exclusion_values = []
    if isinstance(exclusion_values, str):
        exclusion_values = [exclusion_values]
    if (not isinstance(exclusion_values, (list, tuple, set, frozenset))
            or any(not isinstance(item, str) for item in exclusion_values)):
        return _gate(gate_name, REJECT, "INVALID_PROVENANCE",
                     "leakage.exclusion_values must be text items")
    identities = (structured_identities(merged_provenance)
                  + structured_identities(list(exclusion_values)))
    try:
        table = exclusion_table if exclusion_table is not None else ExclusionTable.load()
        matches = table.matches(identities)
    except OSError as exc:
        return _gate(gate_name, REJECT, "EXCLUSION_TABLE_UNAVAILABLE",
                     "contamination exclusion table unavailable",
                     {"error_type": type(exc).__name__})
    if matches:
        return _gate(gate_name, REJECT, "EXCLUSION_MATCH",
                     "provenance matches contamination exclusion table",
                     {"matches": matches, "exclusion_sha256": table.sha256})
    try:
        records = _prepare_isolation_records(
            leak_input.get("records"), leak_input, repo_info, target_shas[0])
    except FirstChainError as exc:
        return _gate(gate_name, REJECT, exc.code, exc.message, exc.details)
    seen = {}
    for item in records:
        split = item["split"]
        binding = item.get("binding") if isinstance(item.get("binding"), Mapping) else {}
        for key in ("supervision_key", "target_sha256",
                    "candidate_ref", "target_ref"):
            value = item.get(key)
            if value is None:
                value = binding.get(key)
            if isinstance(value, str) and value:
                seen.setdefault((key, value), set()).add(split)
    conflicts = [
        {"field": key, "value": value, "splits": sorted(splits)}
        for (key, value), splits in seen.items() if len(splits) > 1
    ]
    if conflicts:
        return _gate(gate_name, REJECT, "ISOLATION_CONFLICT",
                     "train/validation objects share evidence binding",
                     {"conflicts": conflicts})
    try:
        grouping = rr.assign_groups(records)
    except (rr.FIMReject, TypeError, ValueError) as exc:
        return _gate(gate_name, REJECT, "ISOLATION_CONFLICT",
                     "train/validation source-group isolation failed",
                     {"isolation_code": getattr(exc, "code", "assign_groups_invalid"),
                      **getattr(exc, "details", {})})
    return _gate(gate_name, PASS, "LEAKAGE_ISOLATION_CLEAR",
                 "no answer leak and train/validation isolation is consistent",
                 {"answer_leak": False, "exclusion_matches": [],
                  "isolation_records": len(records),
                  "isolation_counts": grouping.get("counts"),
                  "splits": sorted({item["split"] for item in records}),
                  "profile_ref": selection.profile_ref,
                  "training_eligible": False})


def _scan_policy_flips(value, path="candidate"):
    findings = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key == "training_eligible" and item is not False:
                findings.append({"path": f"{path}.{key}",
                                 "forbidden": "training_eligible", "value": item})
            if key in (*_POLICY_FLIP_KEYS, "formal_export") and item is not False:
                findings.append({"path": f"{path}.{key}",
                                 "forbidden": key, "value": item})
            findings.extend(_scan_policy_flips(item, f"{path}.{key}"))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            findings.extend(_scan_policy_flips(item, f"{path}[{index}]"))
    return findings


def _production_gate(candidate, selection, bound_row):
    gate_name = "production_policy"
    findings = _scan_policy_flips(candidate)
    if findings:
        code = ("TRAINING_ELIGIBLE_FLIP"
                if any(item["forbidden"] == "training_eligible" for item in findings)
                else "FORMAL_EXPORT_FORBIDDEN")
        return _gate(gate_name, REJECT, code,
                     "candidate attempts to flip training_eligible or open formal export",
                     {"findings": findings})
    production_input = candidate.get("production", {})
    if production_input is None:
        production_input = {}
    if not isinstance(production_input, Mapping):
        return _gate(gate_name, REJECT, "INVALID_PRODUCTION_INPUT",
                     "candidate.production must be a mapping")
    row = production_input.get("row", bound_row)
    if not isinstance(row, Mapping):
        return _gate(gate_name, REJECT, "INVALID_ROW",
                     "production.row must be a mapping")
    receipt = production_input.get("receipt")
    authorization = production_input.get("authorization")
    try:
        result = policy_decide(row, selection, receipt,
                               authorization=authorization,
                               production_enabled=False)
    except (ProfileRegistryError, ValueError, TypeError) as exc:
        return _gate(gate_name, REJECT, "POLICY_ERROR",
                     "production_policy.decide raised an error",
                     {"error_type": type(exc).__name__})
    if not isinstance(result, Mapping):
        return _gate(gate_name, REJECT, "POLICY_RESULT_INVALID",
                     "production_policy.decide returned a non-mapping")
    if (result.get("accepted") is not False
            or result.get("training_eligible") is not False
            or result.get("manifest") is not None
            or result.get("code") != "PRODUCTION_CLOSED"):
        return _gate(gate_name, REJECT, "POLICY_NOT_CLOSED",
                     "production policy did not stay closed",
                     {"accepted": result.get("accepted"),
                      "code": result.get("code"),
                      "manifest_present": result.get("manifest") is not None,
                      "training_eligible": result.get("training_eligible")})
    if bound_row.get("training_eligible") is not False:
        return _gate(gate_name, REJECT, "TRAINING_ELIGIBLE_FLIP",
                     "bound row must keep training_eligible=false")
    try:
        validate_row_binding(bound_row, selection)
    except ProfileRegistryError as exc:
        return _gate(gate_name, REJECT, exc.code, exc.message, exc.details)
    return _gate(gate_name, PASS, "PRODUCTION_CLOSED",
                 "formal export closed; training_eligible=false",
                 {"policy_code": "PRODUCTION_CLOSED", "accepted": False,
                  "manifest": None, "training_eligible": False,
                  "formal_export_enabled": False})


def _decision(chain, profile_identity, gates):
    if any(gate.status == REJECT for gate in gates):
        terminal = REJECT
    elif any(gate.status == PENDING for gate in gates):
        terminal = PENDING
    elif any(gate.status == NOT_RUN for gate in gates):
        terminal = REJECT
    else:
        terminal = PASS
    reasons = tuple(
        f"{gate.gate}:{gate.code}:{gate.reason}"
        for gate in gates if gate.status in (REJECT, PENDING)
    )
    obligations = []
    for gate in gates:
        details = gate.details if isinstance(gate.details, Mapping) else {}
        for item in details.get("handoff_obligations", []):
            if item not in obligations:
                obligations.append(item)
    return ChainDecision(
        chain=chain, profile=_plain(profile_identity), gates=tuple(gates),
        terminal=terminal, reasons=reasons,
        handoff_obligations=tuple(obligations),
        training_eligible=TRAINING_ELIGIBLE,
        formal_export_enabled=FORMAL_EXPORT_ENABLED,
    )


def _append_not_run(gates, start_index, reason):
    for name in GATE_ORDER[start_index:]:
        gates.append(_gate(name, NOT_RUN, "NOT_RUN", reason))


def run_chain(chain, candidate, *, exclusion_table=None):
    """Run one explicit first-link chain and return a structured decision."""
    if chain not in CHAINS:
        raise FirstChainError("UNKNOWN_CHAIN", f"unknown chain: {chain!r}",
                              {"chain": chain, "known_chains": list(CHAINS)})
    if not isinstance(candidate, Mapping):
        raise FirstChainError("INVALID_CANDIDATE",
                              "candidate must be a mapping")
    gates = []
    profile_gate, profile_identity, selection, bound_row = _profile_gate(candidate)
    gates.append(profile_gate)
    if profile_gate.status != PASS:
        _append_not_run(gates, 1, f"profile gate {profile_gate.code}")
        return _decision(chain, profile_identity, gates)
    criterion_gate = _chain_criterion_gate(chain, candidate)
    gates.append(criterion_gate)
    if criterion_gate.status != PASS:
        _append_not_run(gates, 2, f"criterion gate {criterion_gate.code}")
        return _decision(chain, profile_identity, gates)
    py_gate = _py_acceptance_gate(candidate)
    gates.append(py_gate)
    if py_gate.status != PASS:
        _append_not_run(gates, 3, f"PY gate {py_gate.code}")
        return _decision(chain, profile_identity, gates)
    repo_gate, repo_info = _real_repo_gate(candidate)
    gates.append(repo_gate)
    if repo_gate.status != PASS:
        _append_not_run(gates, 4, f"real repo gate {repo_gate.code}")
        return _decision(chain, profile_identity, gates)
    leak_gate = _leakage_isolation_gate(
        candidate, repo_info, selection, exclusion_table=exclusion_table)
    gates.append(leak_gate)
    if leak_gate.status != PASS:
        _append_not_run(gates, 5, f"leakage/isolation gate {leak_gate.code}")
        return _decision(chain, profile_identity, gates)
    prod_gate = _production_gate(candidate, selection, bound_row)
    gates.append(prod_gate)
    return _decision(chain, profile_identity, gates)


def run_completion_chain(candidate, *, exclusion_table=None):
    """Entry point for the Python completion first chain."""
    return run_chain(COMPLETION, candidate, exclusion_table=exclusion_table)


def run_repair_chain(candidate, *, exclusion_table=None):
    """Entry point for the Python repair first chain."""
    return run_chain(REPAIR, candidate, exclusion_table=exclusion_table)


__all__ = [
    "VERSION", "PROPOSAL_PATH", "P0_05_ROW", "COMPLETION", "REPAIR", "CHAINS",
    "PASS", "PENDING", "REJECT", "NOT_RUN", "GATE_ORDER",
    "TRAINING_ELIGIBLE", "FORMAL_EXPORT_ENABLED", "FirstChainError",
    "GateResult", "ChainDecision", "run_chain",
    "run_completion_chain", "run_repair_chain",
]
