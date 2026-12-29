"""P1-01e Go first-chain integration and pre-release rehearsal layer (offline).

Two explicit first-link chains, ``completion`` and ``repair``, reuse only
existing read-only interfaces: Go profile identity binding
(``language_adapters.go``, ``profile_registry``, ``profile_binding``);
GO1-GO6 acceptance (``go1_6_acceptance``); local offline Go toolchain and
package verification (``language_adapters.go.verify_go_package``); leakage and
isolation checks (``contamination``, ``real_repo_fim.assign_groups``); and the
production policy boundary (``production_policy.decide`` with production
forced closed).  Pre-release rehearsal delegates to
``pre_release_rehearsal`` while requiring a verified Go ``Selection``.

No network, teacher/model call, ``.env``/secret read, or access to
``reports/data_factory/runs/`` occurs here.  Unknown chain names, evidence,
buckets, or manifest targets are rejected explicitly, never guessed.
"""
from __future__ import annotations

import copy
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from . import go1_6_acceptance as g16
from . import pre_release_rehearsal as p06
from . import real_repo_fim as rr
from .contamination import ExclusionTable, structured_identities
from .language_adapters.go import (
    GO_EVIDENCE_FIELD,
    LANGUAGE,
    bind_go_row,
    go_profile_description,
    probe_go_toolchain,
    register_go_profile,
    select_go,
    validate_go_row_binding,
    verify_go_package,
)
from .profile_binding import bind_row
from .profile_registry import ProfileRegistryError, Registry, Selection
from .production_policy import decide as policy_decide

VERSION = "go-first-chain-0.1"
PROPOSAL_PATH = "docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md"
P1_01_ROW = (
    "P1-01 Go 单包 | 共用 02–04 | 寄存 Go 选择结果、包加载、slice 与 nil "
    "反例、离线测试；GO1–6 后走 06"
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
    "go1_6_acceptance",
    "real_repo_validation",
    "leakage_isolation",
    "production_policy",
)
TRAINING_ELIGIBLE = False
PRODUCTION_ENABLED = False
FORMAL_EXPORT_ENABLED = False
DRY_RUN = True

BUCKET_ORDER = p06.BUCKET_ORDER
BUCKET_LABELS = p06.BUCKET_LABELS
PENDING_HUMAN_REVIEW = p06.PENDING_HUMAN_REVIEW
REHEARSAL_APPROVED = p06.REHEARSAL_APPROVED
RehearsalError = p06.RehearsalError

_ALLOWED_SPLITS = ("train", "validation", "test")
_POLICY_FLIP_KEYS = ("production_enabled", "formal_export_enabled", "formal_export")
_BINDING_KEYS = (
    "repo", "commit", "path", "package", "test_name", "source_group_id",
    "supervision_key", "target_sha256", "candidate_ref", "target_ref",
)


class FirstChainError(ValueError):
    """Deterministic rejection for unknown chains, evidence, or invalid input."""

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
            "production_enabled": PRODUCTION_ENABLED,
            "network_calls": 0,
            "teacher_calls": 0,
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
    fields = (
        "profile_id", "revision", "language", "language_version",
        "rules_digest", "toolchain_version", "goos", "goarch",
        "build_tags", "cgo_enabled", "replace_locked",
    )
    return {field: copy.deepcopy(row[field]) for field in fields if field in row}


def _safe_relative(path):
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path:
        raise FirstChainError(
            "INVALID_REPO_FRAGMENT", "path must be repo-relative", {"path": path},
        )
    if any(part in {"", ".", ".."} for part in path.split("/")):
        raise FirstChainError(
            "INVALID_REPO_FRAGMENT", "path contains unsafe component", {"path": path},
        )
    return path


def _require_go_selection(selection):
    if not isinstance(selection, Selection):
        raise FirstChainError(
            "INVALID_SELECTION", "selection must be a verified Selection object",
            {"actual_type": type(selection).__name__},
        )
    if selection.language != LANGUAGE:
        raise FirstChainError(
            "NON_GO_PROFILE", "selection is not a Go profile",
            {"language": selection.language, "expected": LANGUAGE},
        )
    description = go_profile_description()
    for field in ("profile_id", "revision", "language_version", "rules_digest", "capabilities"):
        if getattr(selection, field) != getattr(description, field):
            raise FirstChainError(
                "PROFILE_MISMATCH", "selection differs from the Go profile", {"field": field},
            )
    try:
        bind_row({}, selection)
    except ProfileRegistryError as exc:
        raise FirstChainError(exc.code, exc.message, exc.details) from exc
    return selection


def _profile_summary(selection):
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
        "training_eligible": False,
    }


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
        "go_evidence": copy.deepcopy(bound_row.get(GO_EVIDENCE_FIELD)),
        "training_eligible": False,
    }


def _profile_gate(candidate):
    gate_name = "profile_binding"
    attempted = _attempted_profile(candidate)
    profile_input = candidate.get("profile")
    if not isinstance(profile_input, Mapping):
        return (_gate(gate_name, REJECT, "INVALID_PROFILE_INPUT",
                      "candidate.profile must be a mapping"), attempted, None, None, None)
    snapshot = profile_input.get("snapshot")
    target_path = profile_input.get("target_path")
    build_target = profile_input.get("build_target")
    raw_row = profile_input.get("row", {})
    if not isinstance(raw_row, Mapping):
        return (_gate(gate_name, REJECT, "INVALID_ROW", "profile.row must be a mapping",
                      {"attempted_profile": attempted}), attempted, None, None, None)
    try:
        description = go_profile_description()
        registry = Registry()
        register_go_profile(registry)
        selection = select_go(registry, snapshot, target_path, build_target)
        if not isinstance(selection, Selection) or selection.language != LANGUAGE:
            raise FirstChainError(
                "NON_GO_PROFILE", "selected profile is not Go",
                {"language": getattr(selection, "language", None)},
            )
        if (selection.profile_id != description.profile_id
                or selection.revision != description.revision
                or selection.language_version != description.language_version
                or selection.rules_digest != description.rules_digest):
            raise FirstChainError(
                "PROFILE_MISMATCH", "selection differs from registered Go profile",
            )
        supplied = profile_input.get("selection")
        if supplied is not None:
            if not isinstance(supplied, Selection):
                raise FirstChainError(
                    "INVALID_SELECTION", "profile.selection must be a Selection object",
                )
            if supplied.language != LANGUAGE:
                raise FirstChainError(
                    "NON_GO_PROFILE", "supplied selection is not Go",
                    {"language": supplied.language, "expected": LANGUAGE},
                )
            if supplied != selection:
                raise FirstChainError(
                    "PROFILE_BINDING_MISMATCH",
                    "supplied selection differs from registry selection",
                )
        bound_row = bind_go_row(dict(raw_row), selection, snapshot)
        validate_go_row_binding(bound_row, selection, snapshot)
        if bound_row.get("training_eligible") is not False:
            raise FirstChainError(
                "TRAINING_ELIGIBLE_FLIP", "bound row must keep training_eligible=false",
            )
    except (ProfileRegistryError, FirstChainError) as exc:
        details = dict(getattr(exc, "details", {}))
        details["attempted_profile"] = attempted
        return (_gate(gate_name, REJECT, exc.code, exc.message, details),
                attempted, None, None, None)
    identity = _profile_identity(selection, bound_row)
    gate = _gate(
        gate_name, PASS, "PROFILE_BOUND",
        "Go profile identity and row binding verified",
        {"profile_id": selection.profile_id, "revision": selection.revision,
         "profile_ref": selection.profile_ref, "language": selection.language,
         "go_evidence": bound_row.get(GO_EVIDENCE_FIELD),
         "selection_digest": selection.selection_digest},
    )
    return gate, identity, selection, bound_row, snapshot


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
        code_missing, code_present = (
            "CONTINUATION_CRITERION_MISSING",
            "CONTINUATION_CRITERION_PRESENT",
        )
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
        code_missing, code_present = (
            "REPAIR_CRITERION_MISSING",
            "REPAIR_CRITERION_PRESENT",
        )
        reason = "repair criterion"
    if not _criterion_present(value):
        return _gate(gate_name, PENDING, code_missing, reason + " is missing",
                     {"chain": chain, "criterion_source": source, "present": False})
    return _gate(gate_name, PASS, code_present, reason + " present",
                 {"chain": chain, "criterion_source": source, "present": True})


def _go_acceptance_inputs(candidate):
    go_input = candidate.get("go", {})
    if go_input is None:
        go_input = {}
    if not isinstance(go_input, Mapping):
        return None, _gate(
            "go1_6_acceptance", REJECT, "INVALID_GO_INPUT",
            "candidate.go must be a mapping",
        )
    unknown_fields = set(go_input) - {"removed_evidence", "observations", "candidate_keys"}
    if unknown_fields:
        return None, _gate("go1_6_acceptance", REJECT, "UNKNOWN_EVIDENCE",
                           "candidate.go contains unknown evidence fields",
                           {"fields": sorted(map(str, unknown_fields))})
    parsed = {}
    for label in ("removed_evidence", "observations", "candidate_keys"):
        value = go_input.get(label, {})
        if value is None:
            value = {}
        if not isinstance(value, Mapping):
            return None, _gate(
                "go1_6_acceptance", REJECT, "INVALID_GO_INPUT",
                f"candidate.go.{label} must be a mapping",
            )
        unknown = sorted(map(str, set(value) - set(g16.CASE_ORDER)))
        if unknown:
            return None, _gate(
                "go1_6_acceptance", REJECT, "UNKNOWN_CASE",
                "unknown GO acceptance case id",
                {"mapping": label, "unknown_cases": unknown},
            )
        parsed[label] = value
    for case_id, names in parsed["removed_evidence"].items():
        if isinstance(names, str):
            names = [names]
        if (not isinstance(names, (list, tuple, set, frozenset))
                or any(not isinstance(item, str) for item in names)):
            return None, _gate(
                "go1_6_acceptance", REJECT, "INVALID_EVIDENCE",
                f"{case_id}: removed_evidence must contain text names",
            )
        spec = g16.case_spec(case_id)
        unknown = sorted(set(names) - {spec.evidence.name})
        if unknown:
            return None, _gate(
                "go1_6_acceptance", REJECT, "UNKNOWN_EVIDENCE",
                f"{case_id}: unknown evidence {unknown}",
                {"case_id": case_id, "unknown_evidence": unknown},
            )
    return parsed, None


def _evaluate_go_acceptance(parsed, runner):
    gate_name = "go1_6_acceptance"
    removed_map = parsed["removed_evidence"]
    observations = parsed["observations"]
    candidate_keys = parsed["candidate_keys"]
    summaries = {}
    pending_cases = []
    obligations = []
    handoffs = {}
    for case_id in g16.CASE_ORDER:
        names = removed_map.get(case_id, ())
        if isinstance(names, str):
            names = [names]
        try:
            result = g16.check_acceptance(
                runner, case_id, removed_evidence=frozenset(names),
            )
        except (ValueError, TypeError) as exc:
            return _gate(gate_name, REJECT, "GO1_6_ACCEPTANCE_ERROR",
                         str(exc), {"case_id": case_id})
        summaries[case_id] = {
            "status": result.status,
            "removed_evidence": sorted(result.removed_evidence),
            "positive_violations": [
                [key, list(value)] for key, value in result.positive_violations
            ],
            "variant_violations": [
                [key, list(value)] for key, value in result.variant_violations
            ],
            "handoff_obligations": list(result.handoff_obligations),
        }
        if result.status == g16.PENDING:
            pending_cases.append(case_id)
            for item in result.handoff_obligations:
                if item not in obligations:
                    obligations.append(item)
        elif result.status == g16.FAIL:
            return _gate(gate_name, REJECT, "GO1_6_ACCEPTANCE_FAIL",
                         f"{case_id}: acceptance suite failed",
                         {"case_results": summaries})
        else:
            handoffs[case_id] = result.handoff
    for case_id, observation in observations.items():
        if not isinstance(observation, Mapping):
            return _gate(gate_name, REJECT, "INVALID_GO_OBSERVATION",
                         f"{case_id}: observation must be a mapping",
                         {"case_id": case_id})
        unknown = set(observation) - set(g16.case_spec(case_id).expected)
        if unknown:
            return _gate(gate_name, REJECT, "UNKNOWN_EVIDENCE",
                         f"{case_id}: observation contains unknown probes",
                         {"fields": sorted(map(str, unknown))})
        if case_id in pending_cases:
            continue
        try:
            violations = g16.assess(case_id, dict(observation))
        except (TypeError, ValueError):
            return _gate(gate_name, REJECT, "INVALID_GO_OBSERVATION",
                         f"{case_id}: observation must be JSON serializable")
        if violations:
            return _gate(gate_name, REJECT, "GO1_6_VARIANT_REJECTED",
                         f"{case_id}: candidate observation violates expected probes",
                         {"case_id": case_id, "violations": list(violations),
                          "source": "observation"})
    for case_id, key in candidate_keys.items():
        if not isinstance(key, str):
            return _gate(gate_name, REJECT, "INVALID_GO_CANDIDATE",
                         f"{case_id}: candidate key must be text")
        spec = g16.case_spec(case_id)
        allowed = ("reference", "alternative", *spec.variants)
        if key not in allowed:
            return _gate(gate_name, REJECT, "UNKNOWN_GO_CANDIDATE",
                         f"{case_id}: unknown Go candidate key",
                         {"case_id": case_id, "candidate_key": key})
        if case_id in pending_cases:
            continue
        try:
            observation = runner.observe(case_id, key, handoffs[case_id])
            violations = g16.assess(case_id, observation)
        except (ValueError, TypeError) as exc:
            return _gate(gate_name, REJECT, "UNKNOWN_GO_CANDIDATE",
                         str(exc), {"case_id": case_id, "candidate_key": key})
        if violations:
            return _gate(gate_name, REJECT, "GO1_6_VARIANT_REJECTED",
                         f"{case_id}: candidate variant violates expected probes",
                         {"case_id": case_id, "candidate_key": key,
                          "violations": list(violations), "source": "candidate_key"})
    if pending_cases:
        return _gate(gate_name, PENDING, "GO_EVIDENCE_REMOVED",
                     "designated GO evidence removed; explicit PENDING",
                     {"pending_cases": pending_cases,
                      "removed_evidence": {
                          cid: summaries[cid]["removed_evidence"]
                          for cid in pending_cases
                      },
                      "handoff_obligations": obligations,
                      "case_results": summaries})
    return _gate(gate_name, PASS, "GO1_6_ACCEPTED",
                 "GO1-GO6 acceptance gate passed",
                 {"case_results": summaries})


class _PinnedGoAcceptance(g16.GoAcceptance):
    """Enter the Go1-GO6 fixture with a pre-discovered Go binary."""

    def __init__(self, binary):
        self._preferred_go = binary

    def __enter__(self):
        original = g16.which
        g16.which = (
            lambda name: self._preferred_go if name == "go" else original(name)
        )
        try:
            return super().__enter__()
        finally:
            g16.which = original


def _acceptance_runner(candidate, selection):
    expected = (selection.toolchain_version if selection is not None
                else _attempted_profile(candidate).get("toolchain_version"))
    if (isinstance(expected, str) and expected
            and expected == expected.strip()):
        try:
            discovered = probe_go_toolchain(expected)
        except ProfileRegistryError:
            discovered = None
        if discovered is not None and discovered.verified and discovered.binary:
            return _PinnedGoAcceptance(discovered.binary)
    return g16.GoAcceptance()


def _go_acceptance_gate(candidate, *, runner=None, selection=None):
    parsed, problem = _go_acceptance_inputs(candidate)
    if problem is not None:
        return problem
    try:
        if runner is None:
            with _acceptance_runner(candidate, selection) as active:
                return _evaluate_go_acceptance(parsed, active)
        return _evaluate_go_acceptance(parsed, runner)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        code = ("GO_TOOLCHAIN_MISSING"
                if isinstance(exc, RuntimeError)
                and str(exc) == "GO1–GO6 acceptance requires a local Go toolchain"
                else "GO_ACCEPTANCE_UNAVAILABLE")
        return _gate(
            "go1_6_acceptance", PENDING, code,
            "local Go acceptance could not run; no PASS is fabricated",
            {"error_type": type(exc).__name__, "error": str(exc)[:300]},
        )


def _build_facts_from_snapshot(selection, snapshot):
    if not isinstance(snapshot, Mapping):
        raise FirstChainError("INVALID_SNAPSHOT", "snapshot must be a mapping")
    targets = snapshot.get("build_targets")
    row = targets.get(selection.build_target) if isinstance(targets, Mapping) else None
    if not isinstance(row, Mapping):
        raise FirstChainError(
            "TARGET_NOT_FOUND", "selected build target is missing from snapshot",
            {"build_target": selection.build_target},
        )
    return {
        "goos": copy.deepcopy(row.get("goos")),
        "goarch": copy.deepcopy(row.get("goarch")),
        "build_tags": copy.deepcopy(row.get("build_tags")),
        "cgo_enabled": copy.deepcopy(row.get("cgo_enabled")),
        "replace_locked": copy.deepcopy(row.get("replace_locked")),
        "toolchain_version": copy.deepcopy(row.get("toolchain_version")),
        "language_version": copy.deepcopy(
            row.get("language_version", selection.language_version)),
    }


def _real_repo_gate(candidate, selection, snapshot, *, go_binary=None,
                    env_path=None, timeout=None):
    gate_name = "real_repo_validation"
    repo_input = candidate.get("repo")
    if not isinstance(repo_input, Mapping):
        return (_gate(gate_name, REJECT, "REAL_REPO_EVIDENCE_MISSING",
                      "candidate.repo fixture is required"), None)
    repo = repo_input.get("repo", selection.repo)
    commit = repo_input.get("commit", selection.commit)
    path = repo_input.get("path", selection.target_path)
    package = repo_input.get("package")
    test_name = repo_input.get("test_name")
    files = repo_input.get("files")
    for field, value in (
        ("repo", repo), ("commit", commit), ("path", path),
        ("package", package), ("test_name", test_name),
    ):
        if not isinstance(value, str) or not value.strip():
            return (_gate(gate_name, REJECT, "INVALID_REPO_FRAGMENT",
                          f"repo.{field} must be nonempty text", {"field": field}), None)
    try:
        path = _safe_relative(path)
    except FirstChainError as exc:
        return _gate(gate_name, REJECT, exc.code, exc.message, exc.details), None
    if repo != selection.repo:
        return (_gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                      "repo.repo differs from selected snapshot",
                      {"field": "repo", "expected": selection.repo, "actual": repo}), None)
    if commit != selection.commit:
        return (_gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                      "repo.commit differs from selected snapshot",
                      {"field": "commit", "expected": selection.commit, "actual": commit}), None)
    if path != selection.target_path:
        return (_gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                      "repo.path differs from selected target path",
                      {"field": "path", "expected": selection.target_path, "actual": path}), None)
    if not isinstance(files, Mapping) or not files:
        return (_gate(gate_name, REJECT, "INVALID_REPO_FRAGMENT",
                      "repo.files must be a nonempty mapping"), None)
    leaf = path.rsplit("/", 1)[-1]
    if leaf not in files:
        return (_gate(gate_name, REJECT, "REPO_TARGET_FILE_MISSING",
                      "repo.files must contain the selected target file",
                      {"expected_file": leaf}), None)
    source_text = files[leaf]
    if not isinstance(source_text, str) or not leaf.endswith(".go") or leaf.endswith("_test.go"):
        return (_gate(gate_name, REJECT, "REPO_TARGET_FILE_MISSING",
                      "selected target must be a non-test Go source file"), None)
    try:
        source_digest = rr.sha256_text(source_text)
    except UnicodeError:
        return (_gate(gate_name, REJECT, "INVALID_REPO_FRAGMENT",
                      "selected source must encode as UTF-8"), None)
    if source_digest != selection.blob:
        return (_gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                      "selected source does not match the snapshot blob",
                      {"field": "blob"}), None)
    explicit_target = repo_input.get("target")
    if explicit_target is not None:
        if not isinstance(explicit_target, str) or not explicit_target:
            return (_gate(gate_name, REJECT, "INVALID_REPO_FRAGMENT",
                          "repo.target must be nonempty text"), None)
        target = explicit_target
        if target not in source_text:
            return (_gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                          "repo.target does not occur in the selected source"), None)
    else:
        target = source_text
    visible = repo_input.get("visible_context", repo_input.get("model_visible"))
    source_license = repo_input.get(
        "source_license",
        {"decision": "local_fixture", "formal_training_allowed": False,
         "training_eligible": False},
    )
    contamination = repo_input.get(
        "contamination",
        {"status": "fixture_clear", "matches": [], "training_eligible": False},
    )
    try:
        build_facts = _build_facts_from_snapshot(selection, snapshot)
        kwargs = {
            "package": package, "test_name": test_name,
            "build_facts": build_facts,
            "go_binary": go_binary, "env_path": env_path,
        }
        if timeout is not None:
            kwargs["timeout"] = timeout
        verification = verify_go_package(files, **kwargs)
    except (ProfileRegistryError, FirstChainError) as exc:
        details = dict(getattr(exc, "details", {}))
        return _gate(gate_name, REJECT, exc.code, exc.message, details), None
    except (OSError, TypeError, ValueError) as exc:
        return (_gate(gate_name, REJECT, "REAL_REPO_VALIDATION_FAILED",
                      "local Go fixture verification raised an error",
                      {"error_type": type(exc).__name__, "error": str(exc)[:300]}), None)
    verification_dict = verification.to_dict()
    if verification.status == "UNKNOWN":
        return (_gate(gate_name, PENDING, verification.code, verification.reason,
                      {"verification": verification_dict}), None)
    if verification.status == "FAIL":
        return (_gate(gate_name, REJECT, verification.code, verification.reason,
                      {"verification": verification_dict}), None)
    if verification.status != "PASS" or verification.passed is not True:
        return (_gate(gate_name, REJECT, "REAL_REPO_INCONSISTENT",
                      "Go verification returned an unexpected status",
                      {"verification": verification_dict}), None)
    target_sha = rr.sha256_text(target)
    details = {
        "repo": repo, "commit": commit, "path": path, "package": package,
        "test_name": test_name, "consistent": True,
        "target_sha256": target_sha,
        "verification": verification_dict,
        "event_count": verification.event_count,
        "training_eligible": False, "production_enabled": False,
        "formal_export_enabled": False,
    }
    info = {
        "repo": repo, "commit": commit, "path": path, "package": package,
        "test_name": test_name, "target": target, "target_sha256": target_sha,
        "visible_context": visible, "contamination": contamination,
        "source_license": source_license,
    }
    return (_gate(gate_name, PASS, "GO_REPO_VERIFIED",
                  "local Go package verified with the pinned offline toolchain",
                  details), info)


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
        if repo_info:
            source_group = rr.sha256_text(
                f"{repo_info['repo']}:{repo_info['commit']}:{repo_info['path']}")
        else:
            source_group = target_sha
        records = [{
            "record_id": "current",
            "split": leak_input.get("split", "train"),
            "source_group_id": leak_input.get("source_group_id") or source_group,
            "supervision_key": (leak_input.get("supervision_key")
                                or ("target:" + target_sha)),
            "target_sha256": target_sha,
            "current": True,
        }]
    if not isinstance(records, (list, tuple)) or not records:
        raise FirstChainError("ISOLATION_EVIDENCE_MISSING",
                              "isolation records must be a nonempty sequence")
    normalized = []
    current_count = 0
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise FirstChainError(
                "ISOLATION_EVIDENCE_MISSING",
                "isolation record must be a mapping", {"index": index},
            )
        item = copy.deepcopy(dict(record))
        split = item.get("split")
        if split not in _ALLOWED_SPLITS:
            raise FirstChainError(
                "INVALID_SPLIT", "isolation record has invalid split",
                {"index": index, "split": split},
            )
        record_id = (item.get("record_id") or item.get("sample_id")
                     or item.get("variant_id"))
        if not isinstance(record_id, str) or not record_id.strip():
            raise FirstChainError(
                "ISOLATION_EVIDENCE_MISSING",
                "isolation record needs a nonempty id", {"index": index},
            )
        item["record_id"] = record_id
        group_id = item.get("source_group_id")
        if not isinstance(group_id, str) or not group_id.strip():
            raise FirstChainError(
                "ISOLATION_EVIDENCE_MISSING",
                "isolation record needs source_group_id",
                {"index": index, "record_id": record_id},
            )
        current = item.get("current") is True or record_id == "current"
        current_count += int(current)
        actual = {}
        if current and repo_info is not None:
            actual = {
                "repo": repo_info["repo"], "commit": repo_info["commit"],
                "path": repo_info["path"], "package": repo_info["package"],
                "test_name": repo_info["test_name"], "target_sha256": target_sha,
            }
            for key, value in actual.items():
                if key in item and item[key] != value:
                    raise FirstChainError(
                        "EVIDENCE_BINDING_MISMATCH",
                        "current isolation record disagrees with fixture",
                        {"index": index, "field": key},
                    )
                item.setdefault(key, value)
        binding = item.get("binding")
        if binding is not None:
            if not isinstance(binding, Mapping):
                raise FirstChainError(
                    "EVIDENCE_BINDING_MISMATCH",
                    "isolation binding must be a mapping", {"index": index},
                )
            for key in _BINDING_KEYS:
                if key in binding:
                    if key in item and binding[key] != item[key]:
                        raise FirstChainError(
                            "EVIDENCE_BINDING_MISMATCH",
                            "isolation record binding disagrees with record",
                            {"index": index, "field": key},
                        )
                    if current and key in actual and binding[key] != actual[key]:
                        raise FirstChainError(
                            "EVIDENCE_BINDING_MISMATCH",
                            "isolation binding disagrees with current evidence",
                            {"index": index, "field": key},
                        )
        normalized.append(item)
    if current_count != 1:
        raise FirstChainError("ISOLATION_EVIDENCE_MISSING",
                              "isolation requires exactly one current record")
    return normalized


def _leakage_isolation_gate(candidate, repo_info, selection, exclusion_table=None):
    gate_name = "leakage_isolation"
    leak_input = candidate.get("leakage", {})
    if leak_input is None:
        leak_input = {}
    if not isinstance(leak_input, Mapping):
        return _gate(gate_name, REJECT, "INVALID_LEAKAGE_INPUT",
                     "candidate.leakage must be a mapping")
    sample_target = repo_info.get("target") if repo_info else None
    provided_target = leak_input.get("target")
    if provided_target is not None and (
            not isinstance(provided_target, str) or not provided_target):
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
    if expected_sha is not None and (
            not isinstance(expected_sha, str)
            or any(item != expected_sha for item in target_shas)):
        return _gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                     "leakage.target_sha256 does not match target",
                     {"expected": expected_sha, "actual": target_shas})
    if repo_info and repo_info.get("target_sha256"):
        if any(item != repo_info["target_sha256"] for item in target_shas):
            return _gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                         "target differs from verified repository target digest")
    explicit_context = leak_input.get("context")
    sample_visible = repo_info.get("visible_context") if repo_info else None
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
    if not isinstance(contamination, Mapping):
        return _gate(gate_name, REJECT, "INVALID_PROVENANCE",
                     "repository contamination evidence must be a mapping")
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
        for key in ("repo", "commit", "path", "package", "test_name"):
            if key in merged_provenance and merged_provenance[key] != repo_info[key]:
                return _gate(gate_name, REJECT, "EVIDENCE_BINDING_MISMATCH",
                             "provenance differs from the verified repository",
                             {"field": key})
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
        for key in ("supervision_key", "target_sha256", "candidate_ref", "target_ref"):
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
                  "training_eligible": False,
                  "production_enabled": False,
                  "formal_export_enabled": False})


def _scan_policy_flips(value, path="candidate"):
    findings = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key == "training_eligible" and item is not False:
                findings.append({"path": f"{path}.{key}",
                                 "forbidden": "training_eligible", "value": item})
            if key in _POLICY_FLIP_KEYS and item is not False:
                findings.append({"path": f"{path}.{key}",
                                 "forbidden": key, "value": item})
            findings.extend(_scan_policy_flips(item, f"{path}.{key}"))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            findings.extend(_scan_policy_flips(item, f"{path}[{index}]"))
    return findings


def _production_gate(candidate, selection, bound_row, snapshot):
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
    if row is not bound_row:
        try:
            validate_go_row_binding(dict(row), selection, snapshot)
        except ProfileRegistryError as exc:
            return _gate(gate_name, REJECT, exc.code, exc.message, exc.details)
    if row.get("training_eligible") is not False:
        return _gate(gate_name, REJECT, "TRAINING_ELIGIBLE_FLIP",
                     "production row must keep training_eligible=false")
    receipt = production_input.get("receipt")
    authorization = production_input.get("authorization")
    try:
        result = policy_decide(
            row, selection, receipt, authorization=authorization,
            production_enabled=False,
        )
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
    try:
        validate_go_row_binding(bound_row, selection, snapshot)
    except ProfileRegistryError as exc:
        return _gate(gate_name, REJECT, exc.code, exc.message, exc.details)
    return _gate(gate_name, PASS, "PRODUCTION_CLOSED",
                 "formal export closed; training_eligible=false",
                 {"policy_code": "PRODUCTION_CLOSED", "accepted": False,
                  "manifest": None, "training_eligible": False,
                  "production_enabled": False, "formal_export_enabled": False})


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


def run_chain(chain, candidate, *, exclusion_table=None, go_binary=None,
              env_path=None, timeout=None, acceptance_runner=None):
    """Run one explicit Go first-link chain and return a structured decision."""
    if chain not in CHAINS:
        raise FirstChainError(
            "UNKNOWN_CHAIN", f"unknown chain: {chain!r}",
            {"chain": chain, "known_chains": list(CHAINS)},
        )
    if not isinstance(candidate, Mapping):
        raise FirstChainError("INVALID_CANDIDATE", "candidate must be a mapping")
    gates = []
    profile_gate, profile_identity, selection, bound_row, snapshot = _profile_gate(candidate)
    gates.append(profile_gate)
    if profile_gate.status != PASS:
        _append_not_run(gates, 1, f"profile gate {profile_gate.code}")
        return _decision(chain, profile_identity, gates)
    criterion_gate = _chain_criterion_gate(chain, candidate)
    gates.append(criterion_gate)
    if criterion_gate.status != PASS:
        _append_not_run(gates, 2, f"criterion gate {criterion_gate.code}")
        return _decision(chain, profile_identity, gates)
    go_gate = _go_acceptance_gate(
        candidate, runner=acceptance_runner, selection=selection,
    )
    gates.append(go_gate)
    if go_gate.status != PASS:
        _append_not_run(gates, 3, f"GO acceptance gate {go_gate.code}")
        return _decision(chain, profile_identity, gates)
    repo_gate, repo_info = _real_repo_gate(
        candidate, selection, snapshot, go_binary=go_binary,
        env_path=env_path, timeout=timeout,
    )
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
    prod_gate = _production_gate(candidate, selection, bound_row, snapshot)
    gates.append(prod_gate)
    return _decision(chain, profile_identity, gates)


def run_completion_chain(candidate, *, exclusion_table=None, go_binary=None,
                         env_path=None, timeout=None, acceptance_runner=None):
    """Entry point for the Go completion first chain."""
    return run_chain(
        COMPLETION, candidate, exclusion_table=exclusion_table,
        go_binary=go_binary, env_path=env_path, timeout=timeout,
        acceptance_runner=acceptance_runner,
    )


def run_repair_chain(candidate, *, exclusion_table=None, go_binary=None,
                     env_path=None, timeout=None, acceptance_runner=None):
    """Entry point for the Go repair first chain."""
    return run_chain(
        REPAIR, candidate, exclusion_table=exclusion_table,
        go_binary=go_binary, env_path=env_path, timeout=timeout,
        acceptance_runner=acceptance_runner,
    )


def migrate_legacy_rows(legacy_rows, *, selection):
    """Bind a detached five-bucket migration to the registered Go profile."""
    return p06.migrate_legacy_rows(legacy_rows, selection=_require_go_selection(selection))


def build_dry_run_manifest(derived_rows, *, release_id, selection,
                           previous_release_id=None, evidence_valid=True):
    """Build the P0-06 per-row manifests for a Go rehearsal release."""
    return p06.build_dry_run_manifest(
        derived_rows, release_id=release_id, selection=_require_go_selection(selection),
        previous_release_id=previous_release_id, evidence_valid=evidence_valid,
    )


serialize_dry_run_manifest = p06.serialize_dry_run_manifest


def consume_dry_run_manifest(release, *, selection):
    """Verify a Go dry-run release row by row."""
    return p06.consume_dry_run_manifest(release, selection=_require_go_selection(selection))


def consume_dry_run_jsonl(jsonl_text, *, selection):
    """Verify Go dry-run rows after transport through JSONL."""
    return p06.consume_dry_run_jsonl(jsonl_text, selection=_require_go_selection(selection))


def run_rehearsal(legacy_rows, *, selection, release_id, cost_items,
                  declared_cost_totals=None, human_review=None, previous_release=None,
                  retraction=None, evidence_valid=True):
    """Record one Go release rehearsal with all production switches closed."""
    selection = _require_go_selection(selection)
    if isinstance(cost_items, (list, tuple)):
        for index, item in enumerate(cost_items):
            if isinstance(item, Mapping) and isinstance(item.get("pipeline"), str):
                if item["pipeline"] not in CHAINS:
                    raise FirstChainError(
                        "UNKNOWN_CHAIN", "cost pipeline must name a Go first chain",
                        {"index": index, "pipeline": item["pipeline"]},
                    )
    result = p06.run_rehearsal(
        legacy_rows, selection=selection, release_id=release_id, cost_items=cost_items,
        declared_cost_totals=declared_cost_totals, human_review=human_review,
        previous_release=previous_release, retraction=retraction, evidence_valid=evidence_valid,
    )
    result.update(ticket="P1-01e", first_chain_version=VERSION, profile=_profile_summary(selection))
    return result
