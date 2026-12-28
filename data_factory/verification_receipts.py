"""Immutable, offline verification receipts with explicit evidence domains.

P0-03a only defines the receipt structure, validation, evidence-domain
separation, trusted-driver checks, attribution rules, and side-bound comparison
evidence.  It does not implement production policy, run tests, call models or
teacher APIs, read ``.env``/secrets, read ``reports/data_factory/runs/``, or
execute repository configuration/callbacks.  Receipts are always
``training_eligible=False`` and never produce trainable records or open a
formal export.

Read-only imports from existing code (no existing module is modified):
- ``data_factory.common.schema.digest`` (canonical/digest rule used for every
  receipt, profile/build, and subject digest),
- ``data_factory.profile_binding.BINDING_FIELD/BINDING_FIELDS/bind_row`` and
  ``data_factory.profile_registry.Selection/ProfileRegistryError`` (the P0-02
  Selection/profile_binding shape projected into ``profile_build``).

Trust boundary: digests are canonical content digests, not signatures.  A
caller that rewrites a field *and* recomputes every digest can construct a
self-consistent forged object, exactly as with P0-02a/P0-02b.  Authenticity
must come from a trusted store/driver and an external reference, not from the
receipt digest alone.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
import re
from types import MappingProxyType
from typing import Any

from .common.schema import digest
from .profile_binding import BINDING_FIELD, BINDING_FIELDS, bind_row
from .profile_registry import ProfileRegistryError, Selection


SCHEMA_VERSION = "minari-verification-receipt-0.1"

# Exact §6.3 evidence domains.  ``compile/type`` is kept verbatim.
DOMAINS = (
    "source_integrity",
    "syntax",
    "compile/type",
    "fidelity",
    "business",
    "provenance",
)
SOURCE_INTEGRITY = "source_integrity"
SYNTAX = "syntax"
COMPILE_TYPE = "compile/type"
FIDELITY = "fidelity"
BUSINESS = "business"
PROVENANCE = "provenance"

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_NOT_APPLICABLE = "not_applicable"
DOMAIN_STATUSES = (
    STATUS_PASS,
    STATUS_FAIL,
    STATUS_UNKNOWN,
    STATUS_NOT_APPLICABLE,
)

OVERALL_PASS = "PASS"
OVERALL_FAIL = "FAIL"
OVERALL_UNKNOWN = "UNKNOWN"
OVERALL_RESULTS = (OVERALL_PASS, OVERALL_FAIL, OVERALL_UNKNOWN)

EXECUTION_COMPLETED = "COMPLETED"
EXECUTION_BASELINE_FAILED = "BASELINE_FAILED"
EXECUTION_NO_CASES_SELECTED = "NO_CASES_SELECTED"
EXECUTION_TIMEOUT = "TIMEOUT"
EXECUTION_INFRASTRUCTURE_ERROR = "INFRASTRUCTURE_ERROR"
EXECUTION_DRIVER_ERROR = "DRIVER_ERROR"
EXECUTION_NOT_RUN = "NOT_RUN"
EXECUTION_STATUSES = (
    EXECUTION_COMPLETED,
    EXECUTION_BASELINE_FAILED,
    EXECUTION_NO_CASES_SELECTED,
    EXECUTION_TIMEOUT,
    EXECUTION_INFRASTRUCTURE_ERROR,
    EXECUTION_DRIVER_ERROR,
    EXECUTION_NOT_RUN,
)

FIXED_SOURCE_SCOPE = "fixed_source_integrity"
COMPARISON_SIDES = ("control", "candidate")

# Self-reported fields are never authoritative.  They are rejected at top
# level and ignored when placed in the explicit ``self_reported`` quarantine.
SELF_REPORTED_AUTHORITATIVE_KEYS = frozenset({
    "accepted",
    "score",
    "test_status",
    "test_pass",
    "fixed_source_integrity",
    "fixed_source_integrity_passed",
    "stdout",
    "printed_pass",
})

SUBJECT_FIELDS = ("task", "role", "candidate", "parent_version", "patch_digest")
PROFILE_BUILD_FIELDS = (
    "profile_id",
    "revision",
    "profile_ref",
    "language",
    "language_version",
    "toolchain_version",
    "dependency_digest",
    "build_digest",
    "build_ref",
    "scope_ref",
    "rules_digest",
    "selection_digest",
)
ENVIRONMENT_FIELDS = ("environment_digest", "isolation")
VERSIONS_FIELDS = ("verifier", "suite", "observer", "driver")
CASE_SKIP_FIELDS = ("case_id", "reason", "expected")
EXPECTED_FAILURE_FIELDS = (
    "case_id",
    "expected_reason",
    "observed_reason",
    "matched",
)
DRIVER_VERIFICATION_FIELDS = (
    "driver",
    "exit_code",
    "executed_case_ids",
    "nonzero_assertions",
    "observable_results",
    "skipped_cases",
    "expected_failures",
)
COMPARISON_SIDE_FIELDS = (
    "side",
    "candidate",
    "patch_digest",
    "subject_digest",
    "receipt_digest",
    "result",
)
COMPARISON_CRITERION_FIELDS = ("criterion_id", "criterion_digest", "reproducible")
COMPARISON_EVIDENCE_FIELDS = ("control", "candidate", "criterion")

# All fields that must be present when constructing/validating a receipt.
RECEIPT_CONTENT_FIELDS = (
    "schema_version",
    "subject",
    "profile_build",
    "profile_build_digest",
    "environment",
    "versions",
    "scope",
    "clause_ids",
    "case_selection",
    "execution_status",
    "domains",
    "not_applicable_policies",
    "infrastructure_excluded",
    "driver_verification",
    "reason",
    "log_refs",
    "source",
    "self_reported",
    "training_eligible",
)
SERIALIZED_RECEIPT_FIELDS = RECEIPT_CONTENT_FIELDS + ("result", "receipt_digest")

_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_PROFILE_REF = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_FORBIDDEN_CONFIG_KEY = re.compile(
    r"plugin|callable|module|import_path|entry_?point|adapter_path", re.I
)


class VerificationReceiptError(Exception):
    """Stable rejection shape for receipts, domains, driver and comparisons."""

    def __init__(self, code, message, details=None):
        self.code = code
        self.message = message
        self.details = dict(details or {})
        super().__init__(message)


def _reject(code, message, **details):
    raise VerificationReceiptError(code, message, details)


def _freeze(value):
    if isinstance(value, Mapping):
        frozen = {}
        for key, item in value.items():
            frozen[key] = _freeze(item)
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def _thaw(value):
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw(item) for item in value]
    return value


def _check_no_executable_config(value, location):
    if callable(value):
        _reject("EXECUTABLE_CONFIG", "callable value is forbidden", location=location)
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                _reject("INVALID_FIELD", "mapping key must be text", location=location)
            if _FORBIDDEN_CONFIG_KEY.search(key):
                _reject("EXECUTABLE_CONFIG", "executable configuration is forbidden",
                        location=location + "." + key)
            _check_no_executable_config(item, location + "." + key)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _check_no_executable_config(item, f"{location}[{index}]")


def _require_mapping(value, location):
    if not isinstance(value, Mapping):
        _reject("INVALID_FIELD", "expected a mapping", location=location,
                actual_type=type(value).__name__)


def _require_keys(mapping, required, location, *, allow_extra=False):
    missing = [key for key in required if key not in mapping]
    if missing:
        _reject("MISSING_FIELD", "required field missing",
                location=location, missing=missing)
    if not allow_extra:
        extra = sorted(str(key) for key in mapping if key not in required)
        if extra:
            _reject("UNEXPECTED_FIELD", "unexpected field",
                    location=location, extra=extra)


def _record_mapping(value, record_type, location):
    if isinstance(value, record_type):
        return value.to_dict()
    if isinstance(value, Mapping):
        return value
    _reject("INVALID_FIELD", "expected mapping or " + record_type.__name__,
            location=location, actual_type=type(value).__name__)


def _text(value, field):
    if not isinstance(value, str) or not value or value != value.strip():
        _reject("INVALID_FIELD", "expected nonempty, unpadded text",
                field=field, actual=value)
    return value


def _sha256(value, field):
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        _reject("INVALID_FIELD", "expected lowercase SHA-256 hex digest",
                field=field, actual=value)
    return value


def _positive_int(value, field):
    if type(value) is not int or value <= 0:
        _reject("INVALID_FIELD", "expected positive integer",
                field=field, actual=value)
    return value


def _bool(value, field):
    if type(value) is not bool:
        _reject("INVALID_FIELD", "expected boolean", field=field, actual=value)
    return value


def _text_items(value, field, *, allow_empty=False, unique=False):
    if not isinstance(value, (list, tuple)):
        _reject("INVALID_FIELD", "expected list or tuple of text",
                field=field, actual_type=type(value).__name__)
    result = []
    seen = set()
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item or item != item.strip():
            _reject("INVALID_FIELD", "expected nonempty, unpadded text",
                    field=f"{field}[{index}]", actual=item)
        if unique:
            if item in seen:
                _reject("INVALID_FIELD", "duplicate value", field=field, value=item)
            seen.add(item)
        result.append(item)
    if not result and not allow_empty:
        _reject("INVALID_FIELD", "expected at least one item", field=field)
    return tuple(result)


# ---------------------------------------------------------------------------
# Frozen value objects


@dataclass(frozen=True)
class Subject:
    task: str
    role: str
    candidate: str
    parent_version: str
    patch_digest: str

    def to_dict(self):
        return {
            "task": self.task,
            "role": self.role,
            "candidate": self.candidate,
            "parent_version": self.parent_version,
            "patch_digest": self.patch_digest,
        }


@dataclass(frozen=True)
class ProfileBuild:
    profile_id: str
    revision: int
    profile_ref: str
    language: str
    language_version: str
    toolchain_version: str
    dependency_digest: str
    build_digest: str
    build_ref: str
    scope_ref: str
    rules_digest: str
    selection_digest: str

    def to_dict(self):
        return {
            "profile_id": self.profile_id,
            "revision": self.revision,
            "profile_ref": self.profile_ref,
            "language": self.language,
            "language_version": self.language_version,
            "toolchain_version": self.toolchain_version,
            "dependency_digest": self.dependency_digest,
            "build_digest": self.build_digest,
            "build_ref": self.build_ref,
            "scope_ref": self.scope_ref,
            "rules_digest": self.rules_digest,
            "selection_digest": self.selection_digest,
        }


@dataclass(frozen=True)
class Environment:
    environment_digest: str
    isolation: str

    def to_dict(self):
        return {
            "environment_digest": self.environment_digest,
            "isolation": self.isolation,
        }


@dataclass(frozen=True)
class Versions:
    verifier: str
    suite: str
    observer: str
    driver: str

    def to_dict(self):
        return {
            "verifier": self.verifier,
            "suite": self.suite,
            "observer": self.observer,
            "driver": self.driver,
        }


@dataclass(frozen=True)
class CaseSkip:
    case_id: str
    reason: str
    expected: bool

    def to_dict(self):
        return {
            "case_id": self.case_id,
            "reason": self.reason,
            "expected": self.expected,
        }


@dataclass(frozen=True)
class ExpectedFailure:
    case_id: str
    expected_reason: str
    observed_reason: str
    matched: bool

    def to_dict(self):
        return {
            "case_id": self.case_id,
            "expected_reason": self.expected_reason,
            "observed_reason": self.observed_reason,
            "matched": self.matched,
        }


@dataclass(frozen=True)
class DriverVerification:
    driver: str
    exit_code: int
    executed_case_ids: tuple[str, ...]
    nonzero_assertions: int
    observable_results: tuple[str, ...]
    skipped_cases: tuple[CaseSkip, ...]
    expected_failures: tuple[ExpectedFailure, ...]

    def to_dict(self):
        return {
            "driver": self.driver,
            "exit_code": self.exit_code,
            "executed_case_ids": list(self.executed_case_ids),
            "nonzero_assertions": self.nonzero_assertions,
            "observable_results": list(self.observable_results),
            "skipped_cases": [item.to_dict() for item in self.skipped_cases],
            "expected_failures": [item.to_dict() for item in self.expected_failures],
        }


@dataclass(frozen=True)
class ComparisonSideEvidence:
    side: str
    candidate: str
    patch_digest: str
    subject_digest: str
    receipt_digest: str
    result: str

    def to_dict(self):
        return {
            "side": self.side,
            "candidate": self.candidate,
            "patch_digest": self.patch_digest,
            "subject_digest": self.subject_digest,
            "receipt_digest": self.receipt_digest,
            "result": self.result,
        }


@dataclass(frozen=True)
class ComparisonCriterion:
    criterion_id: str
    criterion_digest: str
    reproducible: bool

    def to_dict(self):
        return {
            "criterion_id": self.criterion_id,
            "criterion_digest": self.criterion_digest,
            "reproducible": self.reproducible,
        }


@dataclass(frozen=True)
class ComparisonEvidence:
    control: ComparisonSideEvidence
    candidate: ComparisonSideEvidence
    criterion: ComparisonCriterion | None

    def to_dict(self):
        return {
            "control": self.control.to_dict(),
            "candidate": self.candidate.to_dict(),
            "criterion": None if self.criterion is None else self.criterion.to_dict(),
        }


@dataclass(frozen=True)
class VerificationReceipt:
    schema_version: str
    subject: Subject
    profile_build: ProfileBuild
    profile_build_digest: str
    environment: Environment
    versions: Versions
    scope: str
    clause_ids: tuple[str, ...]
    case_selection: tuple[str, ...]
    execution_status: str
    domains: Mapping[str, str]
    not_applicable_policies: Mapping[str, str]
    infrastructure_excluded: bool
    driver_verification: DriverVerification | None
    result: str
    reason: str
    log_refs: tuple[str, ...]
    source: str
    self_reported: Mapping[str, Any]
    training_eligible: bool
    receipt_digest: str

    def to_dict(self):
        return {
            "schema_version": self.schema_version,
            "subject": self.subject.to_dict(),
            "profile_build": self.profile_build.to_dict(),
            "profile_build_digest": self.profile_build_digest,
            "environment": self.environment.to_dict(),
            "versions": self.versions.to_dict(),
            "scope": self.scope,
            "clause_ids": list(self.clause_ids),
            "case_selection": list(self.case_selection),
            "execution_status": self.execution_status,
            "domains": {domain: self.domains[domain] for domain in DOMAINS},
            "not_applicable_policies": {
                domain: self.not_applicable_policies[domain]
                for domain in DOMAINS
                if domain in self.not_applicable_policies
            },
            "infrastructure_excluded": self.infrastructure_excluded,
            "driver_verification": (
                None if self.driver_verification is None
                else self.driver_verification.to_dict()
            ),
            "result": self.result,
            "reason": self.reason,
            "log_refs": list(self.log_refs),
            "source": self.source,
            "self_reported": _thaw(self.self_reported),
            "training_eligible": self.training_eligible,
            "receipt_digest": self.receipt_digest,
        }


# ---------------------------------------------------------------------------
# Normalizers


def _normalize_subject(value):
    data = _record_mapping(value, Subject, "subject")
    _require_keys(data, SUBJECT_FIELDS, "subject")
    result = Subject(
        task=_text(data["task"], "subject.task"),
        role=_text(data["role"], "subject.role"),
        candidate=_text(data["candidate"], "subject.candidate"),
        parent_version=_text(data["parent_version"], "subject.parent_version"),
        patch_digest=_sha256(data["patch_digest"], "subject.patch_digest"),
    )
    return result


def _normalize_profile_build(value):
    data = _record_mapping(value, ProfileBuild, "profile_build")
    _require_keys(data, PROFILE_BUILD_FIELDS, "profile_build")
    profile_id = _text(data["profile_id"], "profile_build.profile_id")
    revision = _positive_int(data["revision"], "profile_build.revision")
    rules_digest = _sha256(data["rules_digest"], "profile_build.rules_digest")
    profile_ref = _text(data["profile_ref"], "profile_build.profile_ref")
    expected_ref = "p" + digest([profile_id, revision, rules_digest])[:32]
    if (not _PROFILE_REF.fullmatch(profile_ref)) or profile_ref != expected_ref:
        _reject("INVALID_FIELD", "profile_ref does not match profile identity",
                field="profile_build.profile_ref", expected=expected_ref,
                actual=profile_ref)
    return ProfileBuild(
        profile_id=profile_id,
        revision=revision,
        profile_ref=profile_ref,
        language=_text(data["language"], "profile_build.language"),
        language_version=_text(data["language_version"],
                               "profile_build.language_version"),
        toolchain_version=_text(data["toolchain_version"],
                                "profile_build.toolchain_version"),
        dependency_digest=_sha256(data["dependency_digest"],
                                  "profile_build.dependency_digest"),
        build_digest=_sha256(data["build_digest"], "profile_build.build_digest"),
        build_ref=_text(data["build_ref"], "profile_build.build_ref"),
        scope_ref=_text(data["scope_ref"], "profile_build.scope_ref"),
        rules_digest=rules_digest,
        selection_digest=_sha256(data["selection_digest"],
                                 "profile_build.selection_digest"),
    )


def profile_build_digest_of(profile_build):
    """Return ``digest(profile_build.to_dict())`` using the repository rule."""
    normalized = _normalize_profile_build(profile_build)
    return digest(normalized.to_dict())


def profile_build_from_selection(selection):
    """Project a P0-02 ``Selection`` into the receipt's ``profile_build`` shape.

    The eight P0-02b ``profile_binding`` fields are obtained from the public
    ``bind_row`` path (read-only on the Selection) and preserved by value.
    The remaining four fields (language, language_version, toolchain_version,
    dependency_digest) come directly from the Selection.  ``selection_digest``
    is carried unchanged from the Selection.
    """
    if not isinstance(selection, Selection):
        _reject("INVALID_PROFILE_BUILD", "expected a P0-02 Selection object",
                actual_type=type(selection).__name__)
    try:
        bound = bind_row({}, selection)
    except ProfileRegistryError as exc:
        _reject("INVALID_PROFILE_BUILD", "Selection failed P0-02 binding validation",
                cause=exc.code, details=exc.details)
    binding = bound.get(BINDING_FIELD)
    if not isinstance(binding, Mapping):
        _reject("INVALID_PROFILE_BUILD", "profile_binding projection missing",
                field=BINDING_FIELD)
    if set(binding) != set(BINDING_FIELDS):
        _reject("INVALID_PROFILE_BUILD", "profile_binding shape differs from P0-02",
                expected=list(BINDING_FIELDS), actual=sorted(binding))
    return _normalize_profile_build({
        **{field: binding[field] for field in BINDING_FIELDS},
        "language": selection.language,
        "language_version": selection.language_version,
        "toolchain_version": selection.toolchain_version,
        "dependency_digest": selection.dependency_digest,
    })


def _normalize_environment(value):
    data = _record_mapping(value, Environment, "environment")
    _require_keys(data, ENVIRONMENT_FIELDS, "environment")
    return Environment(
        environment_digest=_sha256(data["environment_digest"],
                                   "environment.environment_digest"),
        isolation=_text(data["isolation"], "environment.isolation"),
    )


def _normalize_versions(value):
    data = _record_mapping(value, Versions, "versions")
    _require_keys(data, VERSIONS_FIELDS, "versions")
    return Versions(
        verifier=_text(data["verifier"], "versions.verifier"),
        suite=_text(data["suite"], "versions.suite"),
        observer=_text(data["observer"], "versions.observer"),
        driver=_text(data["driver"], "versions.driver"),
    )


def _normalize_case_skip(value, location):
    data = _record_mapping(value, CaseSkip, location)
    _require_keys(data, CASE_SKIP_FIELDS, location)
    return CaseSkip(
        case_id=_text(data["case_id"], location + ".case_id"),
        reason=_text(data["reason"], location + ".reason"),
        expected=_bool(data["expected"], location + ".expected"),
    )


def _normalize_expected_failure(value, location):
    data = _record_mapping(value, ExpectedFailure, location)
    _require_keys(data, EXPECTED_FAILURE_FIELDS, location)
    return ExpectedFailure(
        case_id=_text(data["case_id"], location + ".case_id"),
        expected_reason=_text(data["expected_reason"],
                              location + ".expected_reason"),
        observed_reason=_text(data["observed_reason"],
                              location + ".observed_reason"),
        matched=_bool(data["matched"], location + ".matched"),
    )


def _normalize_driver_verification(value):
    if value is None:
        return None
    data = _record_mapping(value, DriverVerification, "driver_verification")
    _require_keys(data, DRIVER_VERIFICATION_FIELDS, "driver_verification")
    exit_code = data["exit_code"]
    if type(exit_code) is not int:
        _reject("INVALID_FIELD", "expected integer exit code",
                field="driver_verification.exit_code", actual=exit_code)
    nonzero_assertions = data["nonzero_assertions"]
    if type(nonzero_assertions) is not int or nonzero_assertions < 0:
        _reject("INVALID_FIELD", "expected nonnegative assertion count",
                field="driver_verification.nonzero_assertions",
                actual=nonzero_assertions)
    executed = _text_items(data["executed_case_ids"],
                           "driver_verification.executed_case_ids",
                           allow_empty=True, unique=True)
    observable = _text_items(data["observable_results"],
                             "driver_verification.observable_results",
                             allow_empty=True, unique=False)
    raw_skips = data["skipped_cases"]
    if not isinstance(raw_skips, (list, tuple)):
        _reject("INVALID_FIELD", "expected list or tuple of skipped cases",
                field="driver_verification.skipped_cases")
    skips = []
    skip_ids = set()
    for index, item in enumerate(raw_skips):
        skip = _normalize_case_skip(
            item, f"driver_verification.skipped_cases[{index}]")
        if skip.case_id in skip_ids:
            _reject("INVALID_FIELD", "duplicate skipped case ID",
                    field="driver_verification.skipped_cases",
                    case_id=skip.case_id)
        skip_ids.add(skip.case_id)
        skips.append(skip)
    raw_failures = data["expected_failures"]
    if not isinstance(raw_failures, (list, tuple)):
        _reject("INVALID_FIELD", "expected list or tuple of expected failures",
                field="driver_verification.expected_failures")
    failures = []
    failure_ids = set()
    for index, item in enumerate(raw_failures):
        failure = _normalize_expected_failure(
            item, f"driver_verification.expected_failures[{index}]")
        if failure.case_id in failure_ids:
            _reject("INVALID_FIELD", "duplicate expected-failure case ID",
                    field="driver_verification.expected_failures",
                    case_id=failure.case_id)
        failure_ids.add(failure.case_id)
        failures.append(failure)
    return DriverVerification(
        driver=_text(data["driver"], "driver_verification.driver"),
        exit_code=exit_code,
        executed_case_ids=executed,
        nonzero_assertions=nonzero_assertions,
        observable_results=observable,
        skipped_cases=tuple(skips),
        expected_failures=tuple(failures),
    )


def _normalize_domains(value):
    _require_mapping(value, "domains")
    missing = [domain for domain in DOMAINS if domain not in value]
    if missing:
        _reject("MISSING_FIELD", "required evidence domain missing",
                location="domains", missing=missing)
    unknown = sorted(str(key) for key in value if key not in DOMAINS)
    if unknown:
        _reject("UNKNOWN_DOMAIN", "unknown evidence domain",
                location="domains", unknown=unknown,
                expected=list(DOMAINS))
    normalized = {}
    for domain in DOMAINS:
        status = value[domain]
        if status not in DOMAIN_STATUSES:
            _reject("INVALID_DOMAIN_STATUS", "unknown evidence domain status",
                    domain=domain, actual=status, expected=list(DOMAIN_STATUSES))
        normalized[domain] = status
    return MappingProxyType(normalized)


def _normalize_na_policies(value, domains):
    _require_mapping(value, "not_applicable_policies")
    unknown = sorted(str(key) for key in value if key not in DOMAINS)
    if unknown:
        _reject("UNKNOWN_DOMAIN", "unknown domain in not_applicable_policies",
                location="not_applicable_policies", unknown=unknown,
                expected=list(DOMAINS))
    normalized = {}
    for key, policy in value.items():
        if not isinstance(key, str) or key not in DOMAINS:
            _reject("UNKNOWN_DOMAIN", "unknown domain in not_applicable_policies",
                    location="not_applicable_policies", domain=key)
        normalized[key] = _text(policy, "not_applicable_policies." + key)
    for domain in DOMAINS:
        status = domains[domain]
        declared = domain in normalized
        if status == STATUS_NOT_APPLICABLE and not declared:
            _reject("NOT_APPLICABLE_WITHOUT_POLICY",
                    "not_applicable requires an explicit policy declaration",
                    domain=domain)
        if status != STATUS_NOT_APPLICABLE and declared:
            _reject("POLICY_STATUS_MISMATCH",
                    "policy declared not_applicable but domain has another status",
                    domain=domain, status=status, policy=normalized[domain])
    return MappingProxyType({domain: normalized[domain]
                             for domain in DOMAINS if domain in normalized})


def _normalize_self_reported(value):
    _require_mapping(value, "self_reported")
    _check_no_executable_config(value, "self_reported")
    for key in value:
        if not isinstance(key, str):
            _reject("INVALID_FIELD", "self_reported key must be text",
                    location="self_reported")
    try:
        digest(_thaw(value))
    except (TypeError, ValueError) as exc:
        _reject("INVALID_FIELD", "self_reported must be canonically serializable",
                location="self_reported", error=type(exc).__name__)
    return _freeze(value)


def _normalize_execution_status(value):
    if value not in EXECUTION_STATUSES:
        _reject("INVALID_EXECUTION_STATUS", "unknown execution status",
                actual=value, expected=list(EXECUTION_STATUSES))
    return value


def _normalize_comparison_side(value, expected_side, location):
    data = _record_mapping(value, ComparisonSideEvidence, location)
    _require_keys(data, COMPARISON_SIDE_FIELDS, location)
    side = _text(data["side"], location + ".side")
    if side != expected_side or side not in COMPARISON_SIDES:
        _reject("INVALID_COMPARISON", "comparison side label mismatch",
                location=location, expected=expected_side, actual=side)
    result = data["result"]
    if result not in OVERALL_RESULTS:
        _reject("INVALID_FIELD", "expected PASS, FAIL, or UNKNOWN",
                field=location + ".result", actual=result)
    return ComparisonSideEvidence(
        side=side,
        candidate=_text(data["candidate"], location + ".candidate"),
        patch_digest=_sha256(data["patch_digest"], location + ".patch_digest"),
        subject_digest=_sha256(data["subject_digest"], location + ".subject_digest"),
        receipt_digest=_sha256(data["receipt_digest"], location + ".receipt_digest"),
        result=result,
    )


def _normalize_comparison_criterion(value):
    if value is None:
        return None
    data = _record_mapping(value, ComparisonCriterion, "comparison.criterion")
    _require_keys(data, COMPARISON_CRITERION_FIELDS, "comparison.criterion")
    return ComparisonCriterion(
        criterion_id=_text(data["criterion_id"], "comparison.criterion.criterion_id"),
        criterion_digest=_sha256(data["criterion_digest"],
                                 "comparison.criterion.criterion_digest"),
        reproducible=_bool(data["reproducible"],
                           "comparison.criterion.reproducible"),
    )


def _normalize_comparison_evidence(value):
    data = _record_mapping(value, ComparisonEvidence, "comparison")
    _require_keys(data, COMPARISON_EVIDENCE_FIELDS, "comparison")
    control = _normalize_comparison_side(
        data["control"], "control", "comparison.control")
    candidate = _normalize_comparison_side(
        data["candidate"], "candidate", "comparison.candidate")
    criterion = _normalize_comparison_criterion(data["criterion"])
    return ComparisonEvidence(control=control, candidate=candidate,
                              criterion=criterion)


# ---------------------------------------------------------------------------
# Overall derivation, driver verification and receipt validation


def _require_driver_for_pass(driver, case_selection):
    if driver is None:
        _reject("PASS_WITHOUT_DRIVER_EVIDENCE",
                "PASS requires trusted driver verification fields")
    if driver.exit_code != 0:
        _reject("DRIVER_EXIT_CODE_NONZERO",
                "PASS requires driver exit_code == 0",
                exit_code=driver.exit_code)
    if not driver.executed_case_ids:
        _reject("NO_EXECUTED_CASES", "PASS requires actual executed case IDs")
    if driver.nonzero_assertions <= 0 and not driver.observable_results:
        _reject("NO_OBSERVABLE_RESULT",
                "PASS requires nonzero assertions or observable results")
    selected = set(case_selection)
    executed = set(driver.executed_case_ids)
    skipped_ids = {item.case_id for item in driver.skipped_cases}
    unselected_executed = sorted(executed - selected)
    if unselected_executed:
        _reject("EXECUTED_CASE_NOT_SELECTED",
                "executed case is not in case_selection",
                not_selected=unselected_executed)
    unselected_skipped = sorted(skipped_ids - selected)
    if unselected_skipped:
        _reject("SKIPPED_CASE_NOT_SELECTED",
                "skipped case is not in case_selection",
                not_selected=unselected_skipped)
    overlap = sorted(executed & skipped_ids)
    if overlap:
        _reject("CASE_ACCOUNTING_MISMATCH",
                "case cannot be both executed and skipped", overlap=overlap)
    accounted = executed | skipped_ids
    if accounted != selected:
        _reject("CASE_ACCOUNTING_MISMATCH",
                "executed and skipped cases must cover the case_selection",
                missing=sorted(selected - accounted),
                extra=sorted(accounted - selected))
    for skip in driver.skipped_cases:
        if skip.expected is not True:
            _reject("UNEXPECTED_SKIPPED_CASE",
                    "PASS requires skipped cases to be expected with a reason",
                    case_id=skip.case_id, reason=skip.reason)
    for failure in driver.expected_failures:
        if failure.matched is not True:
            _reject("EXPECTED_FAILURE_MISMATCH",
                    "PASS requires expected failures to be verified as matched",
                    case_id=failure.case_id,
                    expected_reason=failure.expected_reason,
                    observed_reason=failure.observed_reason)
        if failure.case_id not in selected:
            _reject("EXPECTED_FAILURE_MISMATCH",
                    "expected failure case is not in case_selection",
                    case_id=failure.case_id)
        if failure.case_id not in executed:
            _reject("EXPECTED_FAILURE_MISMATCH",
                    "expected failure case was not executed",
                    case_id=failure.case_id)


def _derive_overall_result(execution_status, domains, case_selection,
                           infrastructure_excluded, scope):
    """Derive overall result with explicit attribution and propagation rules.

    Rules:
    - NO_CASES_SELECTED: requires empty case_selection, no domain PASS/FAIL,
      and is UNKNOWN (verification gap), never business PASS/FAIL.
    - BASELINE_FAILED / INFRASTRUCTURE_ERROR / DRIVER_ERROR / NOT_RUN: business
      cannot be PASS/FAIL; overall is UNKNOWN.
    - TIMEOUT without infrastructure_excluded: business cannot be PASS/FAIL;
      overall is UNKNOWN.  With infrastructure_excluded=True: any applicable
      FAIL gives FAIL, otherwise UNKNOWN (timeout never gives PASS).
    - COMPLETED: any applicable FAIL gives FAIL (FAIL takes precedence over
      UNKNOWN); all applicable PASS is required for PASS, plus business must be
      PASS and fixed_source_integrity scope is never PASS.  Missing/NA/UNKNOWN
      business, an UNKNOWN applicable domain, or zero applicable domains gives
      UNKNOWN.  A domain is applicable iff it is not explicitly declared
      not_applicable with a policy.
    """
    if execution_status == EXECUTION_NO_CASES_SELECTED:
        if case_selection:
            _reject("NO_CASES_SELECTED_WITH_CASES",
                    "NO_CASES_SELECTED requires an empty case_selection",
                    case_selection=list(case_selection))
        for domain in DOMAINS:
            if domains[domain] in (STATUS_PASS, STATUS_FAIL):
                _reject("ATTRIBUTION_VIOLATION",
                        "no tests selected is a verification gap, not PASS/FAIL",
                        execution_status=execution_status, domain=domain,
                        status=domains[domain])
        return OVERALL_UNKNOWN
    if execution_status in (
            EXECUTION_BASELINE_FAILED,
            EXECUTION_INFRASTRUCTURE_ERROR,
            EXECUTION_DRIVER_ERROR,
            EXECUTION_NOT_RUN,
    ):
        if domains[BUSINESS] in (STATUS_PASS, STATUS_FAIL):
            _reject("ATTRIBUTION_VIOLATION",
                    "baseline/infrastructure/driver gap cannot be business PASS/FAIL",
                    execution_status=execution_status, domain=BUSINESS,
                    status=domains[BUSINESS])
        return OVERALL_UNKNOWN
    if execution_status == EXECUTION_TIMEOUT:
        if not infrastructure_excluded:
            if domains[BUSINESS] in (STATUS_PASS, STATUS_FAIL):
                _reject("ATTRIBUTION_VIOLATION",
                        "timeout with infrastructure unresolved must be UNKNOWN",
                        execution_status=execution_status, domain=BUSINESS,
                        status=domains[BUSINESS])
            return OVERALL_UNKNOWN
        applicable = [domain for domain in DOMAINS
                      if domains[domain] != STATUS_NOT_APPLICABLE]
        if any(domains[domain] == STATUS_FAIL for domain in applicable):
            return OVERALL_FAIL
        return OVERALL_UNKNOWN

    # execution_status == COMPLETED
    if not case_selection:
        _reject("EMPTY_CASE_SELECTION",
                "completed verification requires a nonempty case_selection")
    applicable = [domain for domain in DOMAINS
                  if domains[domain] != STATUS_NOT_APPLICABLE]
    if not applicable:
        return OVERALL_UNKNOWN
    if any(domains[domain] == STATUS_FAIL for domain in applicable):
        return OVERALL_FAIL
    if scope == FIXED_SOURCE_SCOPE:
        if domains[BUSINESS] == STATUS_PASS:
            _reject("FIXED_SOURCE_SCOPE_VIOLATION",
                    "fixed_source_integrity scope cannot assert business PASS",
                    scope=scope, business=STATUS_PASS)
        return OVERALL_UNKNOWN
    if domains[BUSINESS] != STATUS_PASS:
        return OVERALL_UNKNOWN
    if any(domains[domain] == STATUS_UNKNOWN for domain in applicable):
        return OVERALL_UNKNOWN
    if all(domains[domain] == STATUS_PASS for domain in applicable):
        return OVERALL_PASS
    return OVERALL_UNKNOWN


def _normalize_content(data):
    schema_version = _text(data["schema_version"], "schema_version")
    if schema_version != SCHEMA_VERSION:
        _reject("INVALID_SCHEMA_VERSION", "unsupported receipt schema_version",
                expected=SCHEMA_VERSION, actual=schema_version)
    subject = _normalize_subject(data["subject"])
    profile_build = _normalize_profile_build(data["profile_build"])
    profile_build_digest = _sha256(data["profile_build_digest"],
                                   "profile_build_digest")
    expected_profile_digest = digest(profile_build.to_dict())
    if profile_build_digest != expected_profile_digest:
        _reject("PROFILE_BUILD_DIGEST_MISMATCH",
                "profile_build_digest does not match profile_build content",
                expected=expected_profile_digest, actual=profile_build_digest)
    environment = _normalize_environment(data["environment"])
    versions = _normalize_versions(data["versions"])
    scope = _text(data["scope"], "scope")
    clause_ids = _text_items(data["clause_ids"], "clause_ids", unique=True)
    execution_status = _normalize_execution_status(data["execution_status"])
    case_selection = _text_items(data["case_selection"], "case_selection",
                                 allow_empty=True, unique=True)
    domains = _normalize_domains(data["domains"])
    na_policies = _normalize_na_policies(
        data["not_applicable_policies"], domains)
    infrastructure_excluded = _bool(data["infrastructure_excluded"],
                                    "infrastructure_excluded")
    driver = _normalize_driver_verification(data["driver_verification"])
    reason = _text(data["reason"], "reason")
    log_refs = _text_items(data["log_refs"], "log_refs", unique=True)
    source = _text(data["source"], "source")
    training_eligible = data["training_eligible"]
    if type(training_eligible) is not bool or training_eligible is not False:
        _reject("TRAINING_ELIGIBLE_FORBIDDEN",
                "training_eligible must be exactly false",
                actual=training_eligible)
    self_reported = _normalize_self_reported(data["self_reported"])

    overall = _derive_overall_result(
        execution_status, domains, case_selection, infrastructure_excluded,
        scope)
    if any(status == STATUS_PASS for status in domains.values()):
        _require_driver_for_pass(driver, case_selection)

    return {
        "schema_version": schema_version,
        "subject": subject,
        "profile_build": profile_build,
        "profile_build_digest": profile_build_digest,
        "environment": environment,
        "versions": versions,
        "scope": scope,
        "clause_ids": clause_ids,
        "case_selection": case_selection,
        "execution_status": execution_status,
        "domains": domains,
        "not_applicable_policies": na_policies,
        "infrastructure_excluded": infrastructure_excluded,
        "driver_verification": driver,
        "reason": reason,
        "log_refs": log_refs,
        "source": source,
        "self_reported": self_reported,
        "training_eligible": False,
    }, overall


def _check_top_level_self_reported(data):
    found = sorted(str(key) for key in data
                   if key in SELF_REPORTED_AUTHORITATIVE_KEYS)
    if found:
        _reject("SELF_REPORTED_NOT_AUTHORITATIVE",
                "self-reported fields are not receipt evidence; use domains and "
                "trusted driver verification",
                fields=found)


def build_receipt(payload):
    """Validate a complete payload and return an immutable receipt.

    ``result`` and ``receipt_digest`` are derived.  If supplied in the payload
    they must match the derived values (no caller-supplied PASS fill).  Missing
    required fields are rejected; no defaults are filled.
    """
    _require_mapping(payload, "receipt")
    _check_no_executable_config(payload, "receipt")
    _check_top_level_self_reported(payload)
    _require_keys(payload, RECEIPT_CONTENT_FIELDS, "receipt", allow_extra=True)
    allowed_extra = {"result", "receipt_digest"}
    extra = sorted(str(key) for key in payload if key not in RECEIPT_CONTENT_FIELDS
                   and key not in allowed_extra)
    if extra:
        _reject("UNEXPECTED_FIELD", "unexpected receipt field",
                location="receipt", extra=extra)

    fields, overall = _normalize_content(payload)
    if "result" in payload:
        claimed = payload["result"]
        if claimed not in OVERALL_RESULTS:
            _reject("INVALID_FIELD", "expected PASS, FAIL, or UNKNOWN",
                    field="result", actual=claimed)
        if claimed != overall:
            _reject("RESULT_MISMATCH",
                    "claimed result does not match derived overall result",
                    expected=overall, actual=claimed)

    provisional = VerificationReceipt(
        **fields,
        result=overall,
        receipt_digest="",
    )
    content = provisional.to_dict()
    del content["receipt_digest"]
    computed_digest = digest(content)
    if "receipt_digest" in payload:
        claimed_digest = _sha256(payload["receipt_digest"], "receipt_digest")
        if claimed_digest != computed_digest:
            _reject("RECEIPT_DIGEST_MISMATCH",
                    "receipt_digest does not match receipt content",
                    expected=computed_digest, actual=claimed_digest)
    return replace(provisional, receipt_digest=computed_digest)


def validate_receipt(receipt):
    """Recompute the canonical digest and validate every receipt field.

    Any tampering without a recomputed digest is rejected with
    ``RECEIPT_DIGEST_MISMATCH`` before semantic validation.  A self-consistent
    rewritten receipt is not cryptographically authenticated; see the module
    trust-boundary note.
    """
    if isinstance(receipt, VerificationReceipt):
        data = receipt.to_dict()
    else:
        data = receipt
    _require_mapping(data, "receipt")
    _check_no_executable_config(data, "receipt")
    _check_top_level_self_reported(data)
    _require_keys(data, SERIALIZED_RECEIPT_FIELDS, "receipt", allow_extra=False)

    claimed_digest = _sha256(data["receipt_digest"], "receipt_digest")
    without_digest = {key: value for key, value in data.items()
                      if key != "receipt_digest"}
    try:
        expected_digest = digest(without_digest)
    except (TypeError, ValueError) as exc:
        _reject("INVALID_FIELD", "receipt content is not canonically serializable",
                error=type(exc).__name__)
    if claimed_digest != expected_digest:
        _reject("RECEIPT_DIGEST_MISMATCH",
                "receipt_digest does not match receipt content",
                expected=expected_digest, actual=claimed_digest)

    _fields, derived_result = _normalize_content(data)
    claimed_result = data["result"]
    if claimed_result not in OVERALL_RESULTS:
        _reject("INVALID_FIELD", "expected PASS, FAIL, or UNKNOWN",
                field="result", actual=claimed_result)
    if claimed_result != derived_result:
        _reject("RESULT_MISMATCH",
                "result does not match derived overall result",
                expected=derived_result, actual=claimed_result)
    return None


def receipt_from_dict(data):
    """Validate a serialized receipt mapping and return its frozen object."""
    validate_receipt(data)
    return build_receipt(dict(data))


# ---------------------------------------------------------------------------
# Comparison evidence: per-side subject binding, same environment/profile/build


def _coerce_receipt(value, location):
    if value is None:
        _reject("MISSING_COMPARISON_SIDE",
                "comparison requires both control and candidate receipts",
                side=location)
    if isinstance(value, VerificationReceipt):
        validate_receipt(value)
        return value
    if isinstance(value, Mapping):
        return receipt_from_dict(value)
    _reject("INVALID_FIELD", "expected a verification receipt",
            location=location, actual_type=type(value).__name__)


def _subject_digest(subject):
    return digest(_normalize_subject(subject).to_dict())


def _side_dict(receipt):
    return {
        "side": None,
        "candidate": receipt.subject.candidate,
        "patch_digest": receipt.subject.patch_digest,
        "subject_digest": _subject_digest(receipt.subject),
        "receipt_digest": receipt.receipt_digest,
        "result": receipt.result,
    }


def _side_mismatches(evidence_side, receipt):
    expected = _side_dict(receipt)
    mismatches = []
    for field in ("candidate", "patch_digest", "subject_digest",
                  "receipt_digest", "result"):
        actual = getattr(evidence_side, field)
        if actual != expected[field]:
            mismatches.append({
                "field": field,
                "expected": expected[field],
                "actual": actual,
            })
    return mismatches


def _looks_like_other_side(evidence_side, other_receipt):
    expected = _side_dict(other_receipt)
    return (evidence_side.receipt_digest == expected["receipt_digest"]
            and evidence_side.subject_digest == expected["subject_digest"]
            and evidence_side.candidate == expected["candidate"]
            and evidence_side.patch_digest == expected["patch_digest"])


def validate_comparison(control, candidate, evidence):
    """Validate a two-sided comparison and reject wrong-side/mismatched pairs.

    Requires:
    - both side receipts valid and distinct subjects,
    - identical environment (same environment_digest/isolation),
    - identical profile/build identity and scope/clause IDs/versions,
    - comparison evidence per side matches that side's candidate, patch digest,
      subject digest, receipt digest, and result.
    """
    control_receipt = _coerce_receipt(control, "control")
    candidate_receipt = _coerce_receipt(candidate, "candidate")
    control_subject_digest = _subject_digest(control_receipt.subject)
    candidate_subject_digest = _subject_digest(candidate_receipt.subject)
    if (control_subject_digest == candidate_subject_digest
            or control_receipt.receipt_digest == candidate_receipt.receipt_digest):
        _reject("COMPARISON_SIDE_IDENTICAL",
                "control and candidate must have distinct bound subjects",
                control_subject_digest=control_subject_digest,
                candidate_subject_digest=candidate_subject_digest)

    evidence_normalized = _normalize_comparison_evidence(evidence)

    control_env = control_receipt.environment.to_dict()
    candidate_env = candidate_receipt.environment.to_dict()
    if control_env != candidate_env:
        _reject("ENVIRONMENT_MISMATCH",
                "control and candidate must share the same environment",
                control_environment=control_env,
                candidate_environment=candidate_env)

    control_profile = control_receipt.profile_build.to_dict()
    candidate_profile = candidate_receipt.profile_build.to_dict()
    if (control_receipt.profile_build_digest
            != candidate_receipt.profile_build_digest
            or control_profile != candidate_profile):
        _reject("PROFILE_BUILD_MISMATCH",
                "control and candidate must share the same profile/build",
                control_profile_build_digest=control_receipt.profile_build_digest,
                candidate_profile_build_digest=candidate_receipt.profile_build_digest,
                control_profile_id=control_profile["profile_id"],
                candidate_profile_id=candidate_profile["profile_id"],
                control_selection_digest=control_profile["selection_digest"],
                candidate_selection_digest=candidate_profile["selection_digest"])

    if (control_receipt.scope != candidate_receipt.scope
            or control_receipt.clause_ids != candidate_receipt.clause_ids):
        _reject("COMPARISON_SCOPE_MISMATCH",
                "control and candidate must share scope and clause IDs",
                control_scope=control_receipt.scope,
                candidate_scope=candidate_receipt.scope,
                control_clause_ids=list(control_receipt.clause_ids),
                candidate_clause_ids=list(candidate_receipt.clause_ids))

    control_versions = control_receipt.versions.to_dict()
    candidate_versions = candidate_receipt.versions.to_dict()
    if control_versions != candidate_versions:
        _reject("COMPARISON_VERSION_MISMATCH",
                "control and candidate must share verifier/suite/observer/driver versions",
                control_versions=control_versions,
                candidate_versions=candidate_versions)

    control_mismatches = _side_mismatches(
        evidence_normalized.control, control_receipt)
    if control_mismatches:
        _reject("WRONG_SIDE_SUBJECT",
                "control comparison evidence does not match the control subject",
                side="control",
                mismatches=control_mismatches,
                looks_like_other_side=_looks_like_other_side(
                    evidence_normalized.control, candidate_receipt))
    candidate_mismatches = _side_mismatches(
        evidence_normalized.candidate, candidate_receipt)
    if candidate_mismatches:
        _reject("WRONG_SIDE_SUBJECT",
                "candidate comparison evidence does not match the candidate subject",
                side="candidate",
                mismatches=candidate_mismatches,
                looks_like_other_side=_looks_like_other_side(
                    evidence_normalized.candidate, control_receipt))
    return None


def make_comparison_evidence(control, candidate, criterion=None):
    """Build side-bound comparison evidence from two validated receipts."""
    if control is None or candidate is None:
        _reject("MISSING_COMPARISON_SIDE",
                "comparison requires both control and candidate receipts",
                has_control=control is not None,
                has_candidate=candidate is not None)
    control_receipt = _coerce_receipt(control, "control")
    candidate_receipt = _coerce_receipt(candidate, "candidate")
    if (control_receipt.receipt_digest == candidate_receipt.receipt_digest
            or _subject_digest(control_receipt.subject)
            == _subject_digest(candidate_receipt.subject)):
        _reject("COMPARISON_SIDE_IDENTICAL",
                "control and candidate must have distinct bound subjects")
    control_data = _side_dict(control_receipt)
    control_data["side"] = "control"
    candidate_data = _side_dict(candidate_receipt)
    candidate_data["side"] = "candidate"
    normalized_criterion = _normalize_comparison_criterion(criterion)
    evidence = ComparisonEvidence(
        control=ComparisonSideEvidence(**control_data),
        candidate=ComparisonSideEvidence(**candidate_data),
        criterion=normalized_criterion,
    )
    validate_comparison(control_receipt, candidate_receipt, evidence)
    return evidence


def derive_comparison_result(control, candidate, evidence):
    """Return PASS only for two PASS sides plus a reproducible criterion.

    - Either side UNKNOWN -> UNKNOWN (UNKNOWN never pairs).
    - Either side FAIL (neither UNKNOWN) -> FAIL.
    - Both PASS without an explicit reproducible criterion -> UNKNOWN.
    - A single PASS side can never produce PASS.
    """
    control_receipt = _coerce_receipt(control, "control")
    candidate_receipt = _coerce_receipt(candidate, "candidate")
    validate_comparison(control_receipt, candidate_receipt, evidence)
    normalized = _normalize_comparison_evidence(evidence)
    if (control_receipt.result == OVERALL_UNKNOWN
            or candidate_receipt.result == OVERALL_UNKNOWN):
        return OVERALL_UNKNOWN
    if (control_receipt.result == OVERALL_FAIL
            or candidate_receipt.result == OVERALL_FAIL):
        return OVERALL_FAIL
    if (normalized.criterion is not None
            and normalized.criterion.reproducible is True):
        return OVERALL_PASS
    return OVERALL_UNKNOWN


def validate_comparison_conclusion(control, candidate, evidence, claimed_result):
    """Reject any claimed comparison result other than the derived one."""
    if claimed_result not in OVERALL_RESULTS:
        _reject("INVALID_FIELD", "expected PASS, FAIL, or UNKNOWN",
                field="comparison_result", actual=claimed_result)
    derived = derive_comparison_result(control, candidate, evidence)
    if claimed_result == derived:
        return None
    if claimed_result == OVERALL_PASS:
        _reject("COMPARISON_PASS_OVERCLAIM",
                "comparison PASS requires two PASS sides and a reproducible criterion",
                derived=derived, claimed=claimed_result)
    _reject("COMPARISON_RESULT_MISMATCH",
            "claimed comparison result does not match derived result",
            expected=derived, actual=claimed_result)
