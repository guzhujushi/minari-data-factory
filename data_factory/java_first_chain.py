"""P1-03e Java first-chain integration and pre-release rehearsal (offline).

Two explicit first-link chains, ``completion`` and ``repair``, reuse only
existing read-only interfaces: P1-03 profile identity binding
(``language_adapters.java``, ``profile_registry``, ``profile_binding``);
JA1-JA6 acceptance (``ja1_6_acceptance.check_acceptance``);
local Java toolchain and repository verification (``verify_java_unit`` over a
temporary Git fixture built from the existing acceptance source);
leakage/isolation (``contamination`` and ``real_repo_fim.assign_groups``);
and production policy (``production_policy.decide`` with formal export closed).

The rehearsal layer reuses ``pre_release_rehearsal`` read-only behind a Java
``Selection`` guard: legacy five-bucket migration, row-by-row dry-run
export/consume, release and row retraction with evidence-backed rollback, cost
reconciliation, and rehearsal-only human review.

No network, model/teacher call, ``.env``/secret read, or access to
``reports/data_factory/runs/`` occurs here. Unknown chain names, evidence,
buckets, candidates, or manifests are rejected explicitly, never guessed.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import ja1_6_acceptance as ja
from . import pre_release_rehearsal as rehearsal
from . import real_repo_fim as rr
from .common.schema import digest
from .contamination import ExclusionTable, structured_identities
from .language_adapters.java import (
    LANGUAGE,
    bind_java_row,
    detect_java_toolchain,
    java_build_config,
    java_build_config_from_mapping,
    java_profile_description,
    register_java_profile,
    select_java,
    validate_java_row_binding,
    verify_java_unit,
)
from .profile_binding import bind_row, validate_row_binding
from .profile_registry import ProfileRegistryError, Registry, Selection
from .production_policy import decide as policy_decide

VERSION = "java-first-chain-0.1"
PROPOSAL_PATH = "docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md"
P1_03_ROW = (
    "P1-03 Java 单模块 | 共用 02–04 | JavacTask、classpath、JUnit、JA1–6 后走 06"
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
    "ja1_6_acceptance",
    "real_repo_validation",
    "leakage_isolation",
    "production_policy",
)
TRAINING_ELIGIBLE = False
FORMAL_EXPORT_ENABLED = False
_ALLOWED_SPLITS = ("train", "validation", "test")
_POLICY_FLIP_KEYS = ("production_enabled", "formal_export_enabled")
_SOURCE_FIELDS = ("repo", "commit", "path", "source_group_id")
_ISOLATION_REFS = ("supervision_key", "target_sha256", "candidate_ref", "target_ref")
_JA_CANDIDATES = ("reference", "alternative", "variant")

# P0-06 rehearsal vocabulary re-exported under the Java rehearsal layer.
PENDING_HUMAN_REVIEW = rehearsal.PENDING_HUMAN_REVIEW
REHEARSAL_APPROVED = rehearsal.REHEARSAL_APPROVED
BUCKET_ORDER = rehearsal.BUCKET_ORDER
BUCKET_LABELS = rehearsal.BUCKET_LABELS
LEGACY_USABLE = rehearsal.LEGACY_USABLE
REPROJECTION_ONLY = rehearsal.REPROJECTION_ONLY
REVERIFY_REQUIRED = rehearsal.REVERIFY_REQUIRED
RESAMPLE_REQUIRED = rehearsal.RESAMPLE_REQUIRED
QUARANTINED = rehearsal.QUARANTINED
RehearsalError = rehearsal.RehearsalError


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
    production_enabled: bool = False

    def __post_init__(self):
        if self.chain not in CHAINS:
            raise FirstChainError("UNKNOWN_CHAIN", f"unknown chain: {self.chain!r}")
        if self.terminal not in (PASS, PENDING, REJECT):
            raise FirstChainError("INVALID_TERMINAL", f"invalid terminal: {self.terminal!r}")
        if self.training_eligible is not False:
            raise FirstChainError("TRAINING_ELIGIBLE_FLIP", "training_eligible must stay false")
        if self.formal_export_enabled is not False or self.production_enabled is not False:
            raise FirstChainError("FORMAL_EXPORT_FORBIDDEN", "formal switches must stay closed")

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
            "production_enabled": self.production_enabled,
        }


def _fixture_source(spec, case_id, implementation):
    resource = ja._JAVA_RESOURCE if case_id == "JA4" else ""
    method = getattr(spec, implementation)
    return f"{ja._JAVA_IMPORTS}\nfinal class Candidate {{ {method} }}\n{spec.dependency}{resource}"


def _git(root, *args, data=None):
    # Disable host/user Git settings and templates for the disposable object store.
    env = {
        "PATH": os.defpath, "HOME": str(root), "LANG": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ALLOW_PROTOCOL": "",
    }
    try:
        return subprocess.run(
            ["git", *args], cwd=root, env=env, input=data, capture_output=True,
            timeout=10, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise FirstChainError("FIXTURE_REPO_UNAVAILABLE", type(exc).__name__) from exc


def _fixture_objects(source):
    with tempfile.TemporaryDirectory(prefix="java-first-chain-") as tmp:
        root = Path(tmp)
        _git(root, "init", "--quiet", "--template=", "--object-format=sha256")
        blob = _git(root, "hash-object", "-w", "--stdin", data=source.encode("utf-8")).strip()
        tree = _git(root, "mktree", data=b"100644 blob " + blob + b"\tCandidate.java\n")
        restored = _git(root, "cat-file", "blob", tree.strip().decode() + ":Candidate.java")
    return tree.strip().decode(), blob.decode(), restored.decode("utf-8")


def fixture_profile(case_id, implementation="reference", *, repo="fixture/java-first-chain"):
    """Build a local fixture snapshot. Its revision is a Git tree, with no commit."""
    if not isinstance(case_id, str) or implementation not in _JA_CANDIDATES:
        raise FirstChainError("UNKNOWN_JA_CANDIDATE", "unrecognized fixture identifier")
    try:
        spec = ja.case_spec(case_id)
    except ja.AcceptanceError as exc:
        raise FirstChainError("UNKNOWN_JA_CASE", str(exc)) from exc
    tree, blob, _ = _fixture_objects(_fixture_source(spec, case_id, implementation))
    profile = java_profile_description()
    cfg = java_build_config(release=profile.language_version)
    declared_cfg = {key: value for key, value in cfg.items()
                    if key not in ("javac_flags", "training_eligible")}
    path = "Candidate.java"
    target = "fixture"
    return {
        "target_path": path, "build_target": target,
        "snapshot": {
            "repo": repo, "commit": tree, "blobs": {path: blob},
            "build_targets": {target: {
                "paths": [path], "profile_id": profile.profile_id,
                "revision": profile.revision, "language": profile.language,
                "language_version": profile.language_version,
                "rules_digest": profile.rules_digest,
                "toolchain_version": "JDK " + profile.language_version,
                "dependency_digest": rr.sha256_text(spec.dependency),
                "build_digest": digest(cfg), "scope_ref": "fixture:" + case_id,
                "build_ref": "fixture:" + tree, "evidence_refs": ["git:tree:" + tree],
                "java": declared_cfg,
            }},
        },
    }


def select_fixture_profile(profile):
    """Resolve the claimed snapshot through the registered Java adapter."""
    if not isinstance(profile, Mapping):
        raise FirstChainError("INVALID_PROFILE_INPUT", "profile must be a mapping")
    registry = Registry()
    register_java_profile(registry)
    selection = select_java(
        registry, profile.get("snapshot"), profile.get("target_path"),
        profile.get("build_target"), requested_language=LANGUAGE,
    )
    if "selection" in profile and profile["selection"] != selection:
        raise FirstChainError("PROFILE_BINDING_MISMATCH", "supplied selection differs")
    return selection


def _criterion_gate(chain, candidate):
    field = "continuation_criterion" if chain == COMPLETION else "repair_criterion"
    value = candidate.get(field)
    code = field.upper()
    if value is None or isinstance(value, str) and not value.strip():
        return _gate("chain_criterion", PENDING, code + "_MISSING", "criterion missing")
    if not isinstance(value, str):
        return _gate("chain_criterion", REJECT, "INVALID_CRITERION", "expected text criterion")
    return _gate("chain_criterion", PASS, code + "_PRESENT", "criterion supplied")


def _ja_gate(candidate, selection):
    name = "ja1_6_acceptance"
    request = candidate.get("ja")
    if not isinstance(request, Mapping) or set(request) - {
        "case_id", "implementation", "removed_evidence",
    }:
        raise FirstChainError("INVALID_JA_INPUT", "expected a JA fixture request")
    case_id = request.get("case_id")
    implementation = request.get("implementation")
    removed = request.get("removed_evidence", ())
    if not isinstance(case_id, str) or implementation not in _JA_CANDIDATES:
        raise FirstChainError("UNKNOWN_JA_CANDIDATE", "unrecognized fixture identifier")
    if not isinstance(removed, (list, tuple, frozenset, set)) or any(
        not isinstance(item, str) for item in removed
    ):
        raise FirstChainError("INVALID_JA_EVIDENCE", "expected evidence identifiers")
    try:
        spec = ja.case_spec(case_id)
    except ja.AcceptanceError as exc:
        raise FirstChainError("UNKNOWN_JA_CASE", str(exc)) from exc
    unknown = sorted(set(removed) - {spec.evidence.name})
    if unknown:
        raise FirstChainError("UNKNOWN_JA_EVIDENCE", "unrecognized evidence", {"names": unknown})
    release = selection.language_version
    if not removed:
        tools = {name: shutil.which(name) for name in ("javac", "java", "javap")}
        required = ("javac", "java", "javap") if spec.dependency else ("javac", "java")
        missing = [tool for tool in required if tools[tool] is None]
        if missing:
            return _gate(name, PENDING, "JAVA_TOOLCHAIN_UNAVAILABLE",
                         "required executables unavailable", {"missing": missing}), None
        toolchain = detect_java_toolchain(
            javac_path=tools["javac"], java_path=tools["java"], required_major=int(release),
        )
        if toolchain["status"] != "AVAILABLE":
            return _gate(name, PENDING, "JAVA_TOOLCHAIN_UNAVAILABLE",
                         toolchain["reason"], {"toolchain_status": toolchain["status"]}), None
    try:
        result = ja.check_acceptance(case_id, removed_evidence=frozenset(removed), release=release)
    except ja.AcceptanceError:
        return _gate(name, PENDING, "JA_OBSERVATION_UNAVAILABLE",
                     "local JA probe did not complete"), None
    details = {"case_id": case_id, "implementation": implementation}
    if result.status == ja.PENDING:
        details["missing_evidence"] = result.missing_evidence
        details["l3_handoff"] = result.l3_handoff
        return _gate(name, PENDING, "JA_EVIDENCE_MISSING", "critical evidence absent", details), None
    details["violations"] = result.violations
    if result.status != ja.PASS or result.violations[implementation]:
        return _gate(name, REJECT, "JA_ACCEPTANCE_FAILED", "JA oracle mismatch", details), None
    details["handoff_obligations"] = [key for key, _ in spec.obligations]
    details["l3_handoff"] = result.l3_handoff
    return _gate(name, PASS, "JA_ACCEPTED", "JA positives and negative control checked", details), (
        case_id, spec, implementation, toolchain,
    )


def _repo_gate(profile, selection, row, accepted):
    name = "real_repo_validation"
    case_id, spec, implementation, toolchain = accepted
    cfg = java_build_config_from_mapping(
        profile["snapshot"]["build_targets"][selection.build_target]["java"],
    )
    tree, blob, source = _fixture_objects(_fixture_source(spec, case_id, implementation))
    if (selection.target_path != "Candidate.java" or selection.commit != tree
            or selection.blob != blob or cfg != java_build_config(release=selection.language_version)
            or selection.build_digest != digest(cfg)
            or selection.dependency_digest != rr.sha256_text(spec.dependency)
            or selection.scope_ref != "fixture:" + case_id
            or selection.build_ref != "fixture:" + tree
            or selection.evidence_refs != ("git:tree:" + tree,)):
        raise FirstChainError("FIXTURE_BINDING_MISMATCH", "snapshot differs from the local Java fixture")
    verification = verify_java_unit(
        source, source_name=selection.target_path, build_config=cfg, toolchain=toolchain,
    )
    status = verification["status"]
    details = {
        "tree": tree, "blob": blob, "source_digest": verification["source_digest"],
        "toolchain_version": verification["toolchain"]["toolchain_version"],
        "compile_status": verification["compile"]["status"],
    }
    if status != "COMPILED" or verification["compile"]["status"] != "PASSED":
        return _gate(name, PENDING if status == "UNKNOWN" else REJECT,
                     "JAVA_VERIFICATION_" + status, verification["reason"], details), None
    bound = bind_java_row(
        row, selection, toolchain=toolchain,
        source_digest=verification["source_digest"], verification_status=status,
    )
    validate_java_row_binding(bound, selection)
    return _gate(name, PASS, "JAVA_FIXTURE_VERIFIED",
                 "Git object recovered and compiled with javac", details), bound


def _visible_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _visible_strings(key)
            yield from _visible_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _visible_strings(item)
    else:
        raise FirstChainError("INVALID_VISIBLE_CONTEXT", "context must contain text")


def _isolation_counts(records):
    seen = {}
    for record in records:
        if not isinstance(record, Mapping) or record.get("split") not in _ALLOWED_SPLITS:
            raise FirstChainError("INVALID_ISOLATION_RECORD", "explicit split required")
        for key in _ISOLATION_REFS:
            value = record.get(key)
            if value is None:
                continue
            if not isinstance(value, str) or not value:
                raise FirstChainError("INVALID_ISOLATION_RECORD", "invalid " + key)
            previous = seen.setdefault((key, value), record["split"])
            if previous != record["split"]:
                raise FirstChainError("ISOLATION_CONFLICT", "evidence crosses splits", {"field": key})
        source = (record.get("repo"), record.get("commit"), record.get("path"))
        if all(isinstance(item, str) and item for item in source):
            if seen.setdefault(source, record["split"]) != record["split"]:
                raise FirstChainError("ISOLATION_CONFLICT", "fixture source crosses splits")
    try:
        return rr.assign_groups(records)["counts"]
    except (rr.FIMReject, AttributeError, TypeError, ValueError) as exc:
        raise FirstChainError("ISOLATION_CONFLICT", "source-group isolation failed",
                              {"grouping_code": getattr(exc, "code", "INVALID_GROUP")}) from exc


def _bind_isolation_record(record):
    row = dict(record)
    binding = row.pop("binding", {})
    if not isinstance(binding, Mapping) or set(binding) - set(_SOURCE_FIELDS + _ISOLATION_REFS):
        raise FirstChainError("INVALID_ISOLATION_RECORD", "unknown isolation binding evidence")
    for key, value in binding.items():
        if row.setdefault(key, value) != value:
            raise FirstChainError("EVIDENCE_BINDING_MISMATCH",
                                  "isolation binding disagrees with record", {"field": key})
    return row


def _leakage_gate(candidate, selection, accepted, exclusion_table):
    name = "leakage_isolation"
    case_id, spec, implementation, _ = accepted
    leakage = candidate.get("leakage")
    if not isinstance(leakage, Mapping) or set(leakage) - {"context", "split", "records"}:
        raise FirstChainError("INVALID_LEAKAGE_INPUT", "unknown or missing leakage evidence")
    visible = tuple(_visible_strings(leakage.get("context")))
    if not any(text.strip() for text in visible):
        raise FirstChainError("LEAKAGE_EVIDENCE_MISSING", "visible context required")
    answers = [" ".join(getattr(spec, label).split()) for label in ("reference", "alternative")]
    if any(answer in " ".join(text.split()) for text in visible for answer in answers):
        return _gate(name, REJECT, "ANSWER_LEAK", "fixture answer in visible context")
    records = leakage.get("records", ())
    if not isinstance(records, (list, tuple)) or any(not isinstance(r, Mapping) for r in records):
        raise FirstChainError("INVALID_ISOLATION_RECORD", "expected isolation records")
    records = [_bind_isolation_record(record) for record in records]
    # The chain's own record is derived from verified identity, never from a hint.
    anchor = {
        "record_id": "fixture:" + selection.selection_digest,
        "source_group_id": digest([selection.repo, case_id]),
        "repo": selection.repo, "commit": selection.commit, "path": selection.target_path,
        "target_sha256": rr.sha256_text(getattr(spec, implementation).strip()),
        "candidate_ref": selection.blob, "split": leakage.get("split"),
    }
    identities = structured_identities(anchor, records)
    try:
        table = exclusion_table if exclusion_table is not None else ExclusionTable.load()
        matches = table.matches(identities)
    except OSError as exc:
        raise FirstChainError("EXCLUSION_TABLE_UNAVAILABLE", type(exc).__name__) from exc
    if matches:
        return _gate(name, REJECT, "EXCLUSION_MATCH", "excluded provenance", {"matches": matches})
    counts = _isolation_counts([anchor, *records])
    return _gate(name, PASS, "LEAKAGE_ISOLATION_CLEAR", "context and split checked",
                 {"isolation_counts": counts, "exclusion_sha256": table.sha256})


def _check_closed(value):
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key == "training_eligible" and item is not False:
                raise FirstChainError("TRAINING_ELIGIBLE_FLIP", "training eligibility stays false")
            if key in _POLICY_FLIP_KEYS and item is not False:
                raise FirstChainError("FORMAL_EXPORT_FORBIDDEN", "formal switches stay closed")
            _check_closed(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_closed(item)


def _production_gate(candidate, selection, row):
    _check_closed(candidate)
    result = policy_decide(row, selection, None, production_enabled=False)
    if (result["code"] != "PRODUCTION_CLOSED" or result["accepted"] is not False
            or result["training_eligible"] is not False or result["manifest"] is not None):
        raise FirstChainError("POLICY_NOT_CLOSED", "production policy must reject export")
    return _gate("production_policy", PASS, "PRODUCTION_CLOSED", "dry-run policy verified",
                 {"training_eligible": False, "production_enabled": False,
                  "formal_export_enabled": False})


def run_chain(chain, candidate, *, exclusion_table=None):
    """Evaluate a local fixture using profile, chain criterion, JA request and leakage inputs."""
    if chain not in CHAINS:
        raise FirstChainError("UNKNOWN_CHAIN", f"unknown chain: {chain!r}")
    if not isinstance(candidate, Mapping):
        raise FirstChainError("INVALID_CANDIDATE", "candidate must be a mapping")
    identity = {}
    gates = []
    try:
        profile = candidate.get("profile")
        selection = select_fixture_profile(profile)
        row = bind_row(profile.get("row", {}), selection)
        validate_row_binding(row, selection)
        identity = selection.to_dict()
        gates.append(_gate("profile_binding", PASS, "PROFILE_BOUND", "Java identity verified"))
        gates.append(_criterion_gate(chain, candidate))
        if gates[-1].status == PASS:
            gate, accepted = _ja_gate(candidate, selection)
            gates.append(gate)
        if gates[-1].status == PASS:
            gate, bound = _repo_gate(profile, selection, row, accepted)
            gates.append(gate)
        if gates[-1].status == PASS:
            gates.append(_leakage_gate(candidate, selection, accepted, exclusion_table))
        if gates[-1].status == PASS:
            gates.append(_production_gate(candidate, selection, bound))
    except (ProfileRegistryError, FirstChainError) as exc:
        gates.append(_gate(GATE_ORDER[len(gates)], REJECT, exc.code, exc.message, exc.details))
    final = gates[-1]
    for name in GATE_ORDER[len(gates):]:
        gates.append(_gate(name, NOT_RUN, "NOT_RUN", "blocked by " + final.gate))
    reasons = () if final.status == PASS else (final.code,)
    obligations = tuple(
        item for gate in gates for item in gate.details.get("handoff_obligations", ())
    )
    return ChainDecision(chain, identity, tuple(gates), final.status, reasons, obligations)


def run_completion_chain(candidate, *, exclusion_table=None):
    return run_chain(COMPLETION, candidate, exclusion_table=exclusion_table)


def run_repair_chain(candidate, *, exclusion_table=None):
    return run_chain(REPAIR, candidate, exclusion_table=exclusion_table)


def _require_java_selection(selection):
    profile = java_profile_description()
    fields = ("language", "language_version", "profile_id", "revision", "rules_digest")
    if not isinstance(selection, Selection) or any(
        getattr(selection, field) != getattr(profile, field) for field in fields
    ):
        raise RehearsalError("INVALID_JAVA_SELECTION", "registered Java selection required")
    try:
        bind_row({}, selection)
    except ProfileRegistryError as exc:
        raise RehearsalError(exc.code, exc.message, exc.details) from exc


def migrate_legacy_rows(legacy_rows, *, selection):
    _require_java_selection(selection)
    return rehearsal.migrate_legacy_rows(legacy_rows, selection=selection)


def build_dry_run_manifest(derived_rows, *, selection, release_id,
                           previous_release_id=None, evidence_valid=True):
    _require_java_selection(selection)
    return rehearsal.build_dry_run_manifest(
        derived_rows, selection=selection, release_id=release_id,
        previous_release_id=previous_release_id, evidence_valid=evidence_valid,
    )


def serialize_dry_run_manifest(release):
    return rehearsal.serialize_dry_run_manifest(release)


def consume_dry_run_jsonl(jsonl_text, *, selection):
    _require_java_selection(selection)
    return rehearsal.consume_dry_run_jsonl(jsonl_text, selection=selection)


def consume_dry_run_manifest(release, *, selection):
    _require_java_selection(selection)
    return rehearsal.consume_dry_run_manifest(release, selection=selection)


def reconcile_cost_ledger(items, *, declared_totals=None):
    return rehearsal.reconcile_cost_ledger(items, declared_totals=declared_totals)


def evaluate_human_review(record):
    return rehearsal.evaluate_human_review(record)


class ReleaseLedger(rehearsal.ReleaseLedger):
    """Use the existing append-only ledger with a Java consumer selection."""

    def consume(self, release_id, *, selection):
        _require_java_selection(selection)
        return super().consume(release_id, selection=selection)


def run_rehearsal(legacy_rows, *, selection, release_id, cost_items,
                  declared_cost_totals=None, human_review=None,
                  previous_release=None, retraction=None, evidence_valid=True):
    """Run the P0-06 dry-run lifecycle for a Java fixture selection."""
    _require_java_selection(selection)
    if previous_release is not None:
        previous = consume_dry_run_manifest(previous_release, selection=selection)
        if previous["status"] != PASS:
            raise RehearsalError(previous["code"], previous["reason"])
    result = rehearsal.run_rehearsal(
        legacy_rows, selection=selection, release_id=release_id, cost_items=cost_items,
        declared_cost_totals=declared_cost_totals, human_review=human_review,
        previous_release=previous_release, retraction=retraction, evidence_valid=evidence_valid,
    )
    return {**result, "schema_version": VERSION, "ticket": "P1-03e",
            "profile_ref": selection.profile_ref}
