"""P0-06 offline pre-release rehearsal layer (dry-run only).

The layer rehearses legacy read-only migration, row-by-row dry-run manifest
export/consumption, release and row retraction with evidence-backed fallback,
cost reconciliation, and human-review gating.  It reuses the P0-02 profile
binding check and the P0-03 production policy gate read-only.

This module never opens production or formal export: ``production_enabled``,
``formal_export_enabled`` and ``training_eligible`` are always ``False``.  It
performs no file or network I/O and makes no model or teacher API call.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping

from .common.schema import canonical, digest, parse
from .profile_binding import bind_row, validate_row_binding
from .profile_registry import ProfileRegistryError, Selection
from .production_policy import POLICY_VERSION, decide as policy_decide

VERSION = "minari-p0-06-pre-release-rehearsal-0.1"
DRY_RUN_MANIFEST_SCHEMA = "minari-p0-06-dry-run-manifest-0.1"
DRY_RUN_RELEASE_SCHEMA = "minari-p0-06-dry-run-release-0.1"
CONSUMPTION_SCHEMA = "minari-p0-06-consumption-0.1"
COST_SCHEMA = "minari-p0-06-cost-ledger-0.1"
HUMAN_REVIEW_SCHEMA = "minari-p0-06-human-review-0.1"
PROPOSAL_PATH = "docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md"

LEGACY_USABLE = "legacy_usable"
REPROJECTION_ONLY = "reprojection_only"
REVERIFY_REQUIRED = "reverify_required"
RESAMPLE_REQUIRED = "resample_required"
QUARANTINED = "quarantined"
BUCKET_ORDER = (
    LEGACY_USABLE,
    REPROJECTION_ONLY,
    REVERIFY_REQUIRED,
    RESAMPLE_REQUIRED,
    QUARANTINED,
)
BUCKET_LABELS = {
    LEGACY_USABLE: "旧版可用",
    REPROJECTION_ONLY: "仅重投影",
    REVERIFY_REQUIRED: "待复验",
    RESAMPLE_REQUIRED: "需重采",
    QUARANTINED: "隔离",
}
_BUCKET_BY_LABEL = {label: bucket for bucket, label in BUCKET_LABELS.items()}

PASS = "PASS"
PENDING = "PENDING"
REJECT = "REJECT"
PENDING_HUMAN_REVIEW = "PENDING_HUMAN_REVIEW"
REHEARSAL_APPROVED = "REHEARSAL_APPROVED"

TRAINING_ELIGIBLE = False
PRODUCTION_ENABLED = False
FORMAL_EXPORT_ENABLED = False
DRY_RUN = True

COST_TOTAL_FIELDS = (
    "samples", "prompt_tokens", "completion_tokens", "total_tokens", "token_cost",
)
COST_ITEM_FIELDS = (
    "bucket", "pipeline", "samples", "prompt_tokens", "completion_tokens", "token_cost",
)
_COST_UNIT = "fixture_token_cost_units"

_RELEASE_METADATA_KEYS = (
    "schema_version", "mode", "release_id", "previous_release_id",
    "evidence_valid", "selection_digest", "profile_ref", "line_count",
    "dry_run", "training_eligible", "production_enabled",
    "formal_export_enabled",
)
_RELEASE_FIELDS = frozenset(_RELEASE_METADATA_KEYS) | {"rows", "release_digest"}
_MANIFEST_CONTENT_FIELDS = (
    "schema_version", "mode", "release_id", "line_number", "record_id",
    "row_digest", "row_content_key", "previous_release_id", "evidence_valid",
    "selection_digest", "profile_ref", "dry_run", "training_eligible",
    "production_enabled", "formal_export_enabled",
)
_MANIFEST_FIELDS = frozenset(_MANIFEST_CONTENT_FIELDS) | {"manifest_digest"}

_POLICY_FLIP_KEYS = {
    "training_eligible": "TRAINING_ELIGIBLE_FORBIDDEN",
    "production_enabled": "FORMAL_SWITCH_FORBIDDEN",
    "formal_export_enabled": "FORMAL_SWITCH_FORBIDDEN",
    "formal_export": "FORMAL_SWITCH_FORBIDDEN",
}


class RehearsalError(ValueError):
    """Deterministic rejection for invalid rehearsal input."""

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


def _flags():
    return {
        "training_eligible": TRAINING_ELIGIBLE,
        "production_enabled": PRODUCTION_ENABLED,
        "formal_export_enabled": FORMAL_EXPORT_ENABLED,
        "dry_run": DRY_RUN,
    }


def _is_text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _normalize_bucket(value):
    if not isinstance(value, str):
        return None
    if value in BUCKET_LABELS:
        return value
    return _BUCKET_BY_LABEL.get(value)


def _policy_flip_findings(value, path="rehearsal"):
    findings = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key in _POLICY_FLIP_KEYS and item is not False:
                findings.append({
                    "path": f"{path}.{key}",
                    "forbidden": key,
                    "value": _plain(item),
                })
            findings.extend(_policy_flip_findings(item, f"{path}.{key}"))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            findings.extend(_policy_flip_findings(item, f"{path}[{index}]"))
    return findings


def _require_nonempty_rows(rows, code, label):
    if not isinstance(rows, (list, tuple)) or not rows:
        raise RehearsalError(code, f"{label} must be a nonempty sequence")


def _flip_code(findings):
    if any(item["forbidden"] == "training_eligible" for item in findings):
        return "TRAINING_ELIGIBLE_FORBIDDEN"
    if findings:
        return "FORMAL_SWITCH_FORBIDDEN"
    return None


def _require_selection(selection):
    if not isinstance(selection, Selection):
        raise RehearsalError(
            "INVALID_SELECTION", "selection must be a verified Selection object",
            {"actual_type": type(selection).__name__},
        )


def _copy_legacy_rows(legacy_rows):
    _require_nonempty_rows(legacy_rows, "INVALID_LEGACY_ROWS", "legacy_rows")
    try:
        copied = copy.deepcopy(legacy_rows)
    except (TypeError, ValueError) as exc:
        raise RehearsalError(
            "INVALID_LEGACY_ROWS", "legacy rows must be deep-copyable",
            {"error_type": type(exc).__name__},
        ) from exc
    if any(not isinstance(row, Mapping) for row in copied):
        raise RehearsalError("INVALID_LEGACY_ROWS", "each legacy row must be a mapping")
    return copied


def migrate_legacy_rows(legacy_rows, *, selection):
    """Read-only migration of legacy rows into the five P0-01 buckets.

    The caller's object is deep-copied before any field is added.  Every
    derived row is bound through P0-02 ``bind_row`` and carries closed policy
    flags.  Re-running over the same input yields the same content keys.
    """
    _require_selection(selection)
    source_rows = _copy_legacy_rows(legacy_rows)
    derived_rows = []
    seen = set()
    for index, raw in enumerate(source_rows):
        record_id = raw.get("record_id")
        if not _is_text(record_id):
            raise RehearsalError(
                "INVALID_LEGACY_ROW", "record_id must be nonempty unpadded text",
                {"row_index": index},
            )
        if record_id in seen:
            raise RehearsalError(
                "DUPLICATE_RECORD_ID", "legacy record_id must be unique",
                {"record_id": record_id},
            )
        seen.add(record_id)
        bucket = _normalize_bucket(raw.get("bucket"))
        if bucket is None:
            raise RehearsalError(
                "UNKNOWN_BUCKET", "legacy row uses an unknown P0-01 bucket",
                {"record_id": record_id, "bucket": raw.get("bucket")},
            )
        findings = _policy_flip_findings(raw)
        if findings:
            raise RehearsalError(
                _flip_code(findings),
                "legacy row attempts to open a closed policy switch",
                {"record_id": record_id, "findings": findings},
            )
        try:
            legacy_source_digest = digest(dict(raw))
        except (TypeError, ValueError) as exc:
            raise RehearsalError(
                "INVALID_LEGACY_ROW", "legacy row is not canonically serializable",
                {"record_id": record_id, "error_type": type(exc).__name__},
            ) from exc
        working = copy.deepcopy(dict(raw))
        working.update({
            "bucket": bucket,
            "bucket_label": BUCKET_LABELS[bucket],
            "migration_origin": "legacy_read_only",
            "migration_version": VERSION,
            "legacy_source_digest": legacy_source_digest,
            "dry_run": DRY_RUN,
            "production_enabled": PRODUCTION_ENABLED,
            "formal_export_enabled": FORMAL_EXPORT_ENABLED,
        })
        try:
            bound = bind_row(working, selection)
        except ProfileRegistryError as exc:
            raise RehearsalError(
                exc.code, exc.message, {**exc.details, "record_id": record_id},
            ) from exc
        content = {key: value for key, value in bound.items() if key != "content_key"}
        try:
            bound["content_key"] = digest(content)
        except (TypeError, ValueError) as exc:
            raise RehearsalError(
                "INVALID_LEGACY_ROW", "derived row is not canonically serializable",
                {"record_id": record_id, "error_type": type(exc).__name__},
            ) from exc
        derived_rows.append(bound)

    derived_rows.sort(key=lambda item: item["record_id"])
    bucket_counts = {bucket: 0 for bucket in BUCKET_ORDER}
    for row in derived_rows:
        bucket_counts[row["bucket"]] += 1
    source_by_id = {row["record_id"]: row for row in source_rows}
    normalized_keys = {
        "bucket", "bucket_label", "migration_origin", "migration_version",
        "legacy_source_digest", "dry_run", "production_enabled",
        "formal_export_enabled", "profile_binding", "training_eligible",
        "content_key",
    }
    golden_rows = []
    for row in derived_rows:
        if row.get("golden") is not True:
            continue
        original = source_by_id[row["record_id"]]
        compared_fields = sorted(
            key for key in original if key not in normalized_keys
        )
        mismatches = [
            key for key in compared_fields if row.get(key) != original.get(key)
        ]
        recomputed_key = digest({
            key: value for key, value in row.items() if key != "content_key"
        })
        matched = (
            not mismatches
            and digest(dict(original)) == row["legacy_source_digest"]
            and recomputed_key == row["content_key"]
        )
        golden_rows.append({
            "record_id": row["record_id"],
            "legacy_source_digest": row["legacy_source_digest"],
            "original_digest": digest(dict(original)),
            "content_key": row["content_key"],
            "recomputed_content_key": recomputed_key,
            "compared_fields": compared_fields,
            "field_mismatches": mismatches,
            "matched": matched,
            "status": PASS if matched else REJECT,
        })
    golden_status = (
        PASS if golden_rows and all(item["matched"] for item in golden_rows)
        else (REJECT if golden_rows else "NOT_APPLICABLE")
    )
    key_payload = {
        "schema_version": VERSION,
        "bucket_counts": bucket_counts,
        "rows": [[row["record_id"], row["content_key"]] for row in derived_rows],
    }
    return {
        "schema_version": VERSION,
        "mode": "rehearsal_dry_run",
        "read_only_input": True,
        "derived_rows": derived_rows,
        "bucket_counts": bucket_counts,
        "bucket_labels": dict(BUCKET_LABELS),
        "sample_count": len(derived_rows),
        "golden_replay": {
            "status": golden_status,
            "sample_count": len(golden_rows),
            "matched_count": sum(1 for item in golden_rows if item["matched"]),
            "rows": golden_rows,
        },
        "content_key": digest(key_payload),
        "training_eligible": TRAINING_ELIGIBLE,
        "production_enabled": PRODUCTION_ENABLED,
        "formal_export_enabled": FORMAL_EXPORT_ENABLED,
    }


def _extract_derived_rows(value):
    if isinstance(value, Mapping) and "derived_rows" in value:
        rows = value["derived_rows"]
    else:
        rows = value
    if not isinstance(rows, (list, tuple)) or not rows:
        raise RehearsalError("EMPTY_RELEASE", "dry-run manifest requires derived rows")
    return copy.deepcopy(list(rows))


def _release_metadata(release):
    return {key: release.get(key) for key in _RELEASE_METADATA_KEYS}


def _validate_release_identity(release_id, previous_release_id, evidence_valid):
    if not _is_text(release_id):
        raise RehearsalError("INVALID_RELEASE_ID", "release_id must be nonempty unpadded text")
    if previous_release_id is not None:
        if not _is_text(previous_release_id):
            raise RehearsalError(
                "INVALID_RELEASE_ID", "previous_release_id must be nonempty text or None",
            )
        if previous_release_id == release_id:
            raise RehearsalError("INVALID_RELEASE_TREE", "release cannot reference itself")
    if type(evidence_valid) is not bool:
        raise RehearsalError("INVALID_EVIDENCE_STATUS", "evidence_valid must be boolean")


def build_dry_run_manifest(
    derived_rows,
    *,
    release_id,
    selection,
    previous_release_id=None,
    evidence_valid=True,
):
    """Export one detached dry-run release with a digest per manifest row."""
    _require_selection(selection)
    rows = _extract_derived_rows(derived_rows)
    _validate_release_identity(release_id, previous_release_id, evidence_valid)
    normalized = []
    seen = set()
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise RehearsalError(
                "INVALID_ROW", "derived row must be a mapping", {"row_index": index},
            )
        row = copy.deepcopy(dict(row))
        record_id = row.get("record_id")
        if not _is_text(record_id):
            raise RehearsalError(
                "INVALID_ROW", "derived row requires record_id",
                {"row_index": index},
            )
        if record_id in seen:
            raise RehearsalError(
                "DUPLICATE_RECORD_ID", "derived record_id must be unique",
                {"record_id": record_id},
            )
        seen.add(record_id)
        if not _is_text(row.get("content_key")):
            raise RehearsalError(
                "MISSING_CONTENT_KEY", "derived row requires migration content_key",
                {"record_id": record_id},
            )
        findings = _policy_flip_findings(row)
        if findings:
            raise RehearsalError(
                _flip_code(findings), "derived row must remain closed",
                {"record_id": record_id, "findings": findings},
            )
        if (row.get("training_eligible") is not False
                or row.get("production_enabled") is not False
                or row.get("formal_export_enabled") is not False
                or row.get("dry_run") is not True):
            raise RehearsalError(
                "ROW_POLICY_NOT_CLOSED", "derived row is not a closed dry-run row",
                {"record_id": record_id},
            )
        try:
            validate_row_binding(row, selection)
        except ProfileRegistryError as exc:
            raise RehearsalError(
                "PROFILE_BINDING_MISMATCH", "derived row does not bind to selection",
                {"record_id": record_id, "binding_code": exc.code, **exc.details},
            ) from exc
        normalized.append(row)

    normalized.sort(key=lambda item: item["record_id"])
    entries = []
    for line_number, row in enumerate(normalized, 1):
        content = {
            "schema_version": DRY_RUN_MANIFEST_SCHEMA,
            "mode": "rehearsal_dry_run",
            "release_id": release_id,
            "line_number": line_number,
            "record_id": row["record_id"],
            "row_digest": digest(row),
            "row_content_key": row["content_key"],
            "previous_release_id": previous_release_id,
            "evidence_valid": evidence_valid,
            "selection_digest": selection.selection_digest,
            "profile_ref": selection.profile_ref,
            "dry_run": DRY_RUN,
            "training_eligible": TRAINING_ELIGIBLE,
            "production_enabled": PRODUCTION_ENABLED,
            "formal_export_enabled": FORMAL_EXPORT_ENABLED,
        }
        manifest = dict(content, manifest_digest=digest(content))
        entries.append({"manifest": manifest, "row": copy.deepcopy(row)})

    release = {
        "schema_version": DRY_RUN_RELEASE_SCHEMA,
        "mode": "rehearsal_dry_run",
        "release_id": release_id,
        "previous_release_id": previous_release_id,
        "evidence_valid": evidence_valid,
        "selection_digest": selection.selection_digest,
        "profile_ref": selection.profile_ref,
        "line_count": len(entries),
        "rows": entries,
        "release_digest": "",
        "dry_run": DRY_RUN,
        "training_eligible": TRAINING_ELIGIBLE,
        "production_enabled": PRODUCTION_ENABLED,
        "formal_export_enabled": FORMAL_EXPORT_ENABLED,
    }
    release["release_digest"] = digest(_release_metadata(release))
    return release


def serialize_dry_run_manifest(release):
    """Serialize a dry-run release as canonical one-manifest-row-per-line JSONL."""
    if not isinstance(release, Mapping) or not isinstance(release.get("rows"), list):
        raise RehearsalError("INVALID_RELEASE", "release must contain manifest rows")
    if not release["rows"]:
        raise RehearsalError("EMPTY_RELEASE", "release contains no manifest rows")
    try:
        return "".join(canonical(entry) + "\n" for entry in release["rows"])
    except (TypeError, ValueError) as exc:
        raise RehearsalError(
            "RELEASE_NOT_SERIALIZABLE", "release rows are not canonically serializable",
            {"error_type": type(exc).__name__},
        ) from exc


def _row_result(
    status,
    code,
    reason,
    *,
    record_id=None,
    release_id=None,
    line_number=None,
    manifest=None,
    details=None,
):
    return {
        "record_id": record_id,
        "release_id": release_id,
        "line_number": line_number,
        "status": status,
        "code": code,
        "reason": reason,
        "manifest_digest": (manifest.get("manifest_digest")
                            if isinstance(manifest, Mapping) else None),
        "row_digest": (manifest.get("row_digest")
                       if isinstance(manifest, Mapping) else None),
        "details": _plain(details or {}),
        "training_eligible": TRAINING_ELIGIBLE,
        "production_enabled": PRODUCTION_ENABLED,
        "formal_export_enabled": FORMAL_EXPORT_ENABLED,
        "dry_run": DRY_RUN,
    }


def _release_reject_result(entry, code, reason):
    manifest = entry.get("manifest") if isinstance(entry, Mapping) else None
    row = entry.get("row") if isinstance(entry, Mapping) else None
    manifest = manifest if isinstance(manifest, Mapping) else {}
    row = row if isinstance(row, Mapping) else {}
    record_id = row.get("record_id") or manifest.get("record_id")
    return _row_result(
        REJECT, code, reason,
        record_id=record_id if isinstance(record_id, str) else None,
        release_id=(manifest.get("release_id")
                    if isinstance(manifest.get("release_id"), str) else None),
        line_number=(manifest.get("line_number")
                     if type(manifest.get("line_number")) is int else None),
        manifest=manifest,
    )


def _validate_dry_run_entry(entry, selection, *, expected_release_id=None):
    if not isinstance(entry, Mapping):
        return _row_result(REJECT, "MALFORMED_DRY_RUN_LINE", "line must be a mapping")
    manifest = entry.get("manifest")
    row = entry.get("row")
    if not isinstance(manifest, Mapping) or not isinstance(row, Mapping):
        return _row_result(
            REJECT, "MALFORMED_DRY_RUN_LINE",
            "line must contain manifest and row mappings",
        )
    record_id = row.get("record_id") or manifest.get("record_id")
    record_id = record_id if isinstance(record_id, str) else None
    release_id = manifest.get("release_id")
    release_id = release_id if isinstance(release_id, str) else None
    line_number = manifest.get("line_number")
    line_number = line_number if type(line_number) is int else None
    findings = _policy_flip_findings(entry)
    if findings:
        return _row_result(
            REJECT, _flip_code(findings),
            "training eligibility or a formal switch is forbidden in a dry-run row",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest, details={"findings": findings},
        )
    if set(manifest) != _MANIFEST_FIELDS:
        return _row_result(
            REJECT, "MANIFEST_INVALID", "manifest row has missing or unexpected fields",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    if (manifest.get("schema_version") != DRY_RUN_MANIFEST_SCHEMA
            or manifest.get("mode") != "rehearsal_dry_run"
            or manifest.get("dry_run") is not True
            or row.get("dry_run") is not True):
        return _row_result(
            REJECT, "NOT_DRY_RUN", "row is not marked as a rehearsal dry-run",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    if (manifest.get("training_eligible") is not False
            or row.get("training_eligible") is not False):
        return _row_result(
            REJECT, "TRAINING_ELIGIBLE_FORBIDDEN", "training_eligible must stay false",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    if (manifest.get("production_enabled") is not False
            or manifest.get("formal_export_enabled") is not False
            or row.get("production_enabled") is not False
            or row.get("formal_export_enabled") is not False):
        return _row_result(
            REJECT, "FORMAL_SWITCH_FORBIDDEN", "production and formal export must stay closed",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    if (type(manifest.get("line_number")) is not int
            or manifest["line_number"] < 1
            or type(manifest.get("evidence_valid")) is not bool
            or not _is_text(manifest.get("record_id"))
            or not _is_text(manifest.get("row_content_key"))
            or (manifest.get("previous_release_id") is not None
                and not _is_text(manifest.get("previous_release_id")))):
        return _row_result(
            REJECT, "MANIFEST_INVALID", "manifest field type or value is invalid",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    content = {key: value for key, value in manifest.items() if key != "manifest_digest"}
    try:
        computed_manifest_digest = digest(content)
    except (TypeError, ValueError):
        return _row_result(
            REJECT, "MANIFEST_INVALID", "manifest is not canonically serializable",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    if manifest.get("manifest_digest") != computed_manifest_digest:
        return _row_result(
            REJECT, "MANIFEST_DIGEST_MISMATCH", "manifest digest does not match content",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    if expected_release_id is not None and manifest["release_id"] != expected_release_id:
        return _row_result(
            REJECT, "RELEASE_MISMATCH", "manifest row belongs to another release",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    if not isinstance(selection, Selection):
        return _row_result(
            REJECT, "INVALID_SELECTION", "selection must be a verified Selection object",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    if (manifest["selection_digest"] != selection.selection_digest
            or manifest["profile_ref"] != selection.profile_ref):
        return _row_result(
            REJECT, "PROFILE_BINDING_MISMATCH",
            "manifest selection identity does not match the consumer selection",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    if manifest["record_id"] != row.get("record_id"):
        return _row_result(
            REJECT, "ROW_ID_MISMATCH", "manifest record_id differs from row record_id",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    try:
        computed_row_digest = digest(row)
    except (TypeError, ValueError):
        return _row_result(
            REJECT, "ROW_INVALID", "row is not canonically serializable",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    if manifest["row_digest"] != computed_row_digest:
        return _row_result(
            REJECT, "ROW_DIGEST_MISMATCH", "row digest does not match row content",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
            details={"expected": manifest["row_digest"], "actual": computed_row_digest},
        )
    if manifest["row_content_key"] != row.get("content_key"):
        return _row_result(
            REJECT, "ROW_CONTENT_KEY_MISMATCH",
            "manifest content key does not match row content key",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    try:
        validate_row_binding(row, selection)
    except ProfileRegistryError as exc:
        return _row_result(
            REJECT, "PROFILE_BINDING_MISMATCH", "row profile_binding is invalid",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
            details={"binding_code": exc.code, **exc.details},
        )
    try:
        policy = policy_decide(row, selection, None, production_enabled=False)
    except (ProfileRegistryError, TypeError, ValueError) as exc:
        return _row_result(
            REJECT, "PRODUCTION_POLICY_ERROR", "production policy gate raised an error",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest, details={"error_type": type(exc).__name__},
        )
    if (not isinstance(policy, Mapping)
            or policy.get("accepted") is not False
            or policy.get("code") != "PRODUCTION_CLOSED"
            or policy.get("manifest") is not None
            or policy.get("training_eligible") is not False):
        return _row_result(
            REJECT, "PRODUCTION_POLICY_NOT_CLOSED",
            "production policy gate did not report the closed state",
            record_id=record_id, release_id=release_id, line_number=line_number,
            manifest=manifest,
        )
    return _row_result(
        PASS, "DRY_RUN_ROW_CONSUMED", "dry-run manifest row verified",
        record_id=record_id, release_id=release_id, line_number=line_number,
        manifest=manifest,
        details={"policy_version": POLICY_VERSION, "policy_code": "PRODUCTION_CLOSED"},
    )


def _summarize_consumption(
    results,
    *,
    release_id=None,
    release_code=None,
    release_reason=None,
    release_digest=None,
):
    consumed = sum(1 for item in results if item.get("status") == PASS)
    rejected = len(results) - consumed
    rejected_ids = sorted({
        item["record_id"] for item in results
        if item.get("status") == REJECT and isinstance(item.get("record_id"), str)
    })
    if results and rejected == 0:
        status, code = PASS, "DRY_RUN_CONSUMED"
        reason = "all dry-run manifest rows passed"
    elif release_code:
        status, code = REJECT, release_code
        reason = release_reason or "release rejected"
    elif not results:
        status, code = REJECT, "EMPTY_RELEASE"
        reason = "release contains no manifest rows"
    else:
        status, code = REJECT, "DRY_RUN_REJECTED"
        reason = "one or more dry-run manifest rows were rejected"
    return {
        "schema_version": CONSUMPTION_SCHEMA,
        "mode": "rehearsal_dry_run",
        "release_id": release_id,
        "status": status,
        "code": code,
        "reason": reason,
        "results": results,
        "consumed": consumed,
        "rejected": rejected,
        "rejected_row_ids": rejected_ids,
        "release_digest": release_digest,
        "training_eligible": TRAINING_ELIGIBLE,
        "production_enabled": PRODUCTION_ENABLED,
        "formal_export_enabled": FORMAL_EXPORT_ENABLED,
        "dry_run": DRY_RUN,
    }


def _reject_whole_release(entries, code, reason, *, release_id, release_digest=None):
    results = [
        _release_reject_result(entry, code, reason)
        for entry in entries
    ]
    return _summarize_consumption(
        results, release_id=release_id, release_code=code,
        release_reason=reason, release_digest=release_digest,
    )


def consume_dry_run_manifest(release, *, selection):
    """Consume one dry-run release row by row without stopping on a bad row."""
    if not isinstance(release, Mapping):
        return _summarize_consumption(
            [], release_code="INVALID_RELEASE",
            release_reason="release must be a mapping",
        )
    entries = release.get("rows")
    release_id = release.get("release_id")
    release_id = release_id if isinstance(release_id, str) else None
    metadata = _release_metadata(release)
    findings = _policy_flip_findings(metadata)
    if findings:
        if not isinstance(entries, list):
            entries = []
        return _reject_whole_release(
            entries, _flip_code(findings),
            "release metadata attempts to open a closed policy switch",
            release_id=release_id,
        )
    if set(release) != _RELEASE_FIELDS:
        if not isinstance(entries, list):
            entries = []
        return _reject_whole_release(
            entries, "RELEASE_INVALID",
            "release has missing or unexpected fields",
            release_id=release_id,
        )
    if not isinstance(entries, list) or not entries:
        return _summarize_consumption(
            [], release_id=release_id, release_code="EMPTY_RELEASE",
            release_reason="release contains no manifest rows",
        )
    if (release.get("schema_version") != DRY_RUN_RELEASE_SCHEMA
            or release.get("mode") != "rehearsal_dry_run"
            or release.get("dry_run") is not True
            or not _is_text(release.get("release_id"))
            or type(release.get("line_count")) is not int
            or release["line_count"] != len(entries)
            or type(release.get("evidence_valid")) is not bool
            or (release.get("previous_release_id") is not None
                and not _is_text(release.get("previous_release_id")))):
        return _reject_whole_release(
            entries, "RELEASE_INVALID", "release metadata is invalid",
            release_id=release_id,
        )
    try:
        computed_digest = digest(metadata)
    except (TypeError, ValueError):
        return _reject_whole_release(
            entries, "RELEASE_INVALID", "release metadata is not serializable",
            release_id=release_id,
        )
    if release.get("release_digest") != computed_digest:
        return _reject_whole_release(
            entries, "RELEASE_DIGEST_MISMATCH",
            "release digest does not match release metadata",
            release_id=release_id,
        )
    if not isinstance(selection, Selection):
        return _reject_whole_release(
            entries, "INVALID_SELECTION",
            "selection must be a verified Selection object",
            release_id=release_id,
        )
    if (release["selection_digest"] != selection.selection_digest
            or release["profile_ref"] != selection.profile_ref):
        return _reject_whole_release(
            entries, "PROFILE_BINDING_MISMATCH",
            "release selection identity does not match the consumer selection",
            release_id=release_id, release_digest=release.get("release_digest"),
        )
    if release["evidence_valid"] is not True:
        return _reject_whole_release(
            entries, "EVIDENCE_INVALID",
            "release does not have valid rehearsal evidence",
            release_id=release_id, release_digest=release.get("release_digest"),
        )
    results = [
        _validate_dry_run_entry(
            entry, selection, expected_release_id=release["release_id"],
        )
        for entry in entries
    ]
    return _summarize_consumption(
        results, release_id=release_id,
        release_digest=release.get("release_digest"),
    )


def consume_dry_run_jsonl(jsonl_text, *, selection):
    """Re-read exported JSONL line by line; malformed lines reject individually."""
    if not isinstance(jsonl_text, str):
        return _summarize_consumption(
            [], release_code="INVALID_JSONL",
            release_reason="dry-run manifest JSONL must be text",
        )
    numbered = [
        (line_number, line)
        for line_number, line in enumerate(jsonl_text.splitlines(), 1)
        if line.strip()
    ]
    if not numbered:
        return _summarize_consumption(
            [], release_code="EMPTY_RELEASE",
            release_reason="dry-run manifest JSONL has no rows",
        )
    results = []
    for source_line, line in numbered:
        try:
            entry = parse(line)
        except (TypeError, ValueError) as exc:
            results.append(_row_result(
                REJECT, "MALFORMED_DRY_RUN_LINE",
                "JSONL line could not be parsed as canonical JSON",
                line_number=source_line,
                details={"error_type": type(exc).__name__},
            ))
            continue
        results.append(_validate_dry_run_entry(entry, selection))
    release_ids = sorted({
        item["release_id"] for item in results
        if isinstance(item.get("release_id"), str)
    })
    release_id = release_ids[0] if len(release_ids) == 1 else None
    return _summarize_consumption(results, release_id=release_id)


class ReleaseLedger:
    """Append-only in-memory ledger for dry-run releases and retractions.

    Release records and history entries are never deleted or rewritten.  A
    retraction is recorded as a separate event; rollback only selects a
    previous release that still has valid evidence and is not retracted.
    """

    def __init__(self):
        self._releases = {}
        self._release_order = []
        self._release_retractions = {}
        self._row_retractions = {}
        self._history = []

    @property
    def release_count(self):
        return len(self._releases)

    @property
    def release_ids(self):
        return tuple(self._release_order)

    @property
    def history_entries(self):
        return len(self._history)

    def _append_history(self, event, **fields):
        item = {"event_id": len(self._history) + 1, "event": event}
        item.update(_plain(fields))
        self._history.append(item)
        return item

    def _result(self, accepted, code, message, **details):
        plain_details = _plain(details)
        payload = {
            "schema_version": VERSION,
            "accepted": accepted,
            "status": PASS if accepted else REJECT,
            "code": code,
            "message": message,
            "reason": plain_details.get("reason", message),
            "details": plain_details,
            "history_entries": len(self._history),
            "history_preserved": True,
            "training_eligible": TRAINING_ELIGIBLE,
            "production_enabled": PRODUCTION_ENABLED,
            "formal_export_enabled": FORMAL_EXPORT_ENABLED,
            "dry_run": DRY_RUN,
        }
        reserved = {
            "schema_version", "accepted", "status", "code", "message",
            "reason", "details", "history_entries", "history_preserved",
            "training_eligible", "production_enabled",
            "formal_export_enabled", "dry_run",
        }
        for key, value in plain_details.items():
            if key not in reserved:
                payload[key] = value
        return payload

    def register(self, release):
        """Store an immutable deep copy of a dry-run release."""
        if not isinstance(release, Mapping):
            raise RehearsalError("INVALID_RELEASE", "release must be a mapping")
        if set(release) != _RELEASE_FIELDS:
            raise RehearsalError("INVALID_RELEASE", "release fields are incomplete or unexpected")
        release_id = release.get("release_id")
        if not _is_text(release_id):
            raise RehearsalError("INVALID_RELEASE_ID", "release_id must be nonempty text")
        if release_id in self._releases:
            raise RehearsalError(
                "DUPLICATE_RELEASE", "release_id is already registered",
                {"release_id": release_id},
            )
        findings = _policy_flip_findings(release)
        if findings:
            raise RehearsalError(
                _flip_code(findings), "release attempts to open a closed policy switch",
                {"release_id": release_id, "findings": findings},
            )
        metadata = _release_metadata(release)
        if (release.get("schema_version") != DRY_RUN_RELEASE_SCHEMA
                or release.get("mode") != "rehearsal_dry_run"
                or release.get("dry_run") is not True
                or type(release.get("evidence_valid")) is not bool
                or type(release.get("line_count")) is not int
                or not isinstance(release.get("rows"), list)
                or release["line_count"] != len(release["rows"])
                or not release["rows"]):
            raise RehearsalError(
                "INVALID_RELEASE", "release metadata or row count is invalid",
                {"release_id": release_id},
            )
        if release.get("release_digest") != digest(metadata):
            raise RehearsalError(
                "RELEASE_DIGEST_MISMATCH", "release digest does not match metadata",
                {"release_id": release_id},
            )
        record_ids = []
        seen = set()
        for entry in release["rows"]:
            if (not isinstance(entry, Mapping)
                    or not isinstance(entry.get("manifest"), Mapping)
                    or not isinstance(entry.get("row"), Mapping)):
                raise RehearsalError(
                    "INVALID_RELEASE", "release rows must contain manifest and row mappings",
                    {"release_id": release_id},
                )
            manifest = entry["manifest"]
            row = entry["row"]
            record_id = manifest.get("record_id")
            if (not _is_text(record_id)
                    or row.get("record_id") != record_id
                    or manifest.get("release_id") != release_id):
                raise RehearsalError(
                    "INVALID_RELEASE", "release row identity is inconsistent",
                    {"release_id": release_id, "record_id": record_id},
                )
            if record_id in seen:
                raise RehearsalError(
                    "DUPLICATE_RECORD_ID", "release contains duplicate record_id",
                    {"release_id": release_id, "record_id": record_id},
                )
            seen.add(record_id)
            record_ids.append(record_id)
        stored = copy.deepcopy(dict(release))
        self._releases[release_id] = stored
        self._release_order.append(release_id)
        self._append_history(
            "REGISTER_RELEASE", release_id=release_id,
            release_digest=stored["release_digest"], record_ids=record_ids,
        )
        return self._result(
            True, "RELEASE_REGISTERED",
            "dry-run release registered without mutating historical records",
            release_id=release_id, record_ids=record_ids,
            release_digest=stored["release_digest"],
        )

    def get_release(self, release_id):
        release = self._releases.get(release_id)
        return copy.deepcopy(release) if release is not None else None

    def snapshot(self):
        return {
            "releases": [copy.deepcopy(self._releases[key]) for key in self._release_order],
            "history": copy.deepcopy(self._history),
            "release_retractions": copy.deepcopy(self._release_retractions),
            "row_retractions": [
                {"release_id": release_id, "row_id": row_id, **copy.deepcopy(meta)}
                for (release_id, row_id), meta in sorted(self._row_retractions.items())
            ],
            "history_preserved": True,
            "training_eligible": TRAINING_ELIGIBLE,
            "production_enabled": PRODUCTION_ENABLED,
            "formal_export_enabled": FORMAL_EXPORT_ENABLED,
            "dry_run": DRY_RUN,
        }

    def _row_releases(self, row_id):
        found = []
        for release_id in self._release_order:
            for entry in self._releases[release_id]["rows"]:
                if entry["manifest"]["record_id"] == row_id:
                    found.append(release_id)
                    break
        return found

    def retract_release(self, release_id, *, reason):
        if not _is_text(reason):
            return self._result(
                False, "RETRACTION_REASON_REQUIRED",
                "retraction requires a nonempty reason", release_id=release_id,
            )
        if not _is_text(release_id) or release_id not in self._releases:
            return self._result(
                False, "UNKNOWN_RELEASE", "unknown release id; refusing to guess",
                release_id=release_id,
            )
        if release_id in self._release_retractions:
            return self._result(
                False, "ALREADY_RETRACTED", "release is already retracted",
                release_id=release_id,
            )
        event = self._append_history(
            "RETRACT_RELEASE", release_id=release_id,
            target_id=release_id, reason=reason,
        )
        self._release_retractions[release_id] = {
            "event_id": event["event_id"], "reason": reason,
        }
        return self._result(
            True, "RELEASE_RETRACTED", "release retracted; history retained",
            release_id=release_id, target_id=release_id, reason=reason,
        )

    def retract_row(self, release_id, row_id, *, reason):
        if not _is_text(reason):
            return self._result(
                False, "RETRACTION_REASON_REQUIRED",
                "retraction requires a nonempty reason",
                release_id=release_id, row_id=row_id,
            )
        if not _is_text(release_id) or release_id not in self._releases:
            return self._result(
                False, "UNKNOWN_RELEASE", "unknown release id; refusing to guess",
                release_id=release_id, row_id=row_id,
            )
        if not _is_text(row_id):
            return self._result(
                False, "UNKNOWN_ROW", "row id must be nonempty text",
                release_id=release_id, row_id=row_id,
            )
        rows = {
            entry["manifest"]["record_id"]
            for entry in self._releases[release_id]["rows"]
        }
        if row_id not in rows:
            return self._result(
                False, "UNKNOWN_ROW", "unknown row id in release; refusing to guess",
                release_id=release_id, row_id=row_id,
            )
        key = (release_id, row_id)
        if key in self._row_retractions:
            return self._result(
                False, "ALREADY_RETRACTED", "release row is already retracted",
                release_id=release_id, row_id=row_id,
            )
        event = self._append_history(
            "RETRACT_ROW", release_id=release_id, row_id=row_id,
            target_id=row_id, reason=reason,
        )
        self._row_retractions[key] = {
            "event_id": event["event_id"], "reason": reason,
        }
        return self._result(
            True, "ROW_RETRACTED", "release row retracted; history retained",
            release_id=release_id, row_id=row_id, target_id=row_id, reason=reason,
        )

    def retract(self, target_id, *, reason, release_id=None, target_type="auto"):
        if target_type not in ("auto", "release", "row"):
            return self._result(
                False, "INVALID_RETRACTION_TARGET_TYPE",
                "target_type must be auto, release, or row",
                target_id=target_id, target_type=target_type,
            )
        if release_id is not None:
            if target_type == "release":
                return self.retract_release(target_id, reason=reason)
            return self.retract_row(release_id, target_id, reason=reason)
        if target_type == "release":
            return self.retract_release(target_id, reason=reason)
        matches = self._row_releases(target_id) if isinstance(target_id, str) else []
        if target_type == "row":
            if not _is_text(target_id) or not matches:
                return self._result(
                    False, "UNKNOWN_ROW", "unknown row id; refusing to guess",
                    target_id=target_id,
                )
            if len(matches) > 1:
                return self._result(
                    False, "AMBIGUOUS_ROW_TARGET",
                    "row id appears in multiple releases; supply release_id",
                    target_id=target_id, candidate_releases=matches,
                )
            return self.retract_row(matches[0], target_id, reason=reason)
        if isinstance(target_id, str) and target_id in self._releases:
            return self.retract_release(target_id, reason=reason)
        if len(matches) == 1:
            return self.retract_row(matches[0], target_id, reason=reason)
        if len(matches) > 1:
            return self._result(
                False, "AMBIGUOUS_ROW_TARGET",
                "row id appears in multiple releases; supply release_id",
                target_id=target_id, candidate_releases=matches,
            )
        return self._result(
            False, "UNKNOWN_RETRACTION_TARGET",
            "target is neither a known release nor a known row; refusing to guess",
            target_id=target_id,
        )

    def _usable_release(self, release_id):
        release = self._releases.get(release_id)
        if release is None or release_id in self._release_retractions:
            return False
        if release.get("evidence_valid") is not True:
            return False
        return any(
            (release_id, entry["manifest"]["record_id"]) not in self._row_retractions
            for entry in release["rows"]
        )

    def rollback_previous(self, release_id, *, reason="release retracted"):
        if not _is_text(release_id) or release_id not in self._releases:
            return self._result(
                False, "UNKNOWN_RELEASE", "unknown release id; refusing to guess",
                release_id=release_id,
            )
        if not _is_text(reason):
            return self._result(
                False, "RETRACTION_REASON_REQUIRED",
                "rollback requires a nonempty reason", release_id=release_id,
            )
        current = self._releases[release_id].get("previous_release_id")
        visited = {release_id}
        while current is not None:
            if current in visited:
                return self._result(
                    False, "RELEASE_HISTORY_CYCLE",
                    "release history contains a cycle",
                    release_id=release_id, cycle_at=current,
                )
            visited.add(current)
            if self._usable_release(current):
                self._append_history(
                    "ROLLBACK", from_release_id=release_id,
                    release_id=current, reason=reason,
                )
                return self._result(
                    True, "ROLLBACK_SELECTED",
                    "selected previous release with valid evidence",
                    from_release_id=release_id, release_id=current, reason=reason,
                )
            previous = self._releases.get(current)
            current = previous.get("previous_release_id") if previous else None
        return self._result(
            False, "NO_VALID_FALLBACK",
            "no previous release retains valid evidence",
            from_release_id=release_id,
        )

    def consume(self, release_id, *, selection):
        """Consume a release with ledger retractions applied row by row."""
        if not _is_text(release_id) or release_id not in self._releases:
            result = _summarize_consumption(
                [], release_id=release_id if isinstance(release_id, str) else None,
                release_code="UNKNOWN_RELEASE",
                release_reason="unknown release id; refusing to guess",
            )
            result["history_entries"] = len(self._history)
            return result
        release = self._releases[release_id]
        entries = release["rows"]
        release_digest = release.get("release_digest")
        release_retraction = self._release_retractions.get(release_id)
        if release_retraction is not None:
            result = _reject_whole_release(
                entries, "RELEASE_RETRACTED",
                f"release retracted: {release_retraction['reason']}",
                release_id=release_id, release_digest=release_digest,
            )
            result["retraction"] = {
                "type": "release", "release_id": release_id,
                "reason": release_retraction["reason"],
                "event_id": release_retraction["event_id"],
            }
            result["history_entries"] = len(self._history)
            return result
        base = consume_dry_run_manifest(release, selection=selection)
        row_retractions = []
        updated_results = []
        for item in base["results"]:
            key = (release_id, item.get("record_id"))
            meta = self._row_retractions.get(key)
            if meta is None:
                updated_results.append(item)
                continue
            reason = f"row retracted: {meta['reason']}"
            updated = dict(item)
            updated.update({
                "status": REJECT,
                "code": "ROW_RETRACTED",
                "reason": reason,
                "details": _plain({
                    **item.get("details", {}),
                    "retraction_reason": meta["reason"],
                    "retraction_event_id": meta["event_id"],
                }),
            })
            updated_results.append(updated)
            row_retractions.append({
                "release_id": release_id,
                "row_id": item.get("record_id"),
                "reason": meta["reason"],
                "event_id": meta["event_id"],
            })
        if not row_retractions:
            base["history_entries"] = len(self._history)
            base["history_preserved"] = True
            return base
        result = _summarize_consumption(
            updated_results, release_id=release_id, release_digest=release_digest,
        )
        rejected_codes = {
            item["code"] for item in updated_results if item["status"] == REJECT
        }
        if rejected_codes == {"ROW_RETRACTED"}:
            result["code"] = "ROW_RETRACTED"
            result["reason"] = "one or more manifest rows were retracted"
        result["retraction"] = {"type": "row", "rows": row_retractions}
        result["history_entries"] = len(self._history)
        result["history_preserved"] = True
        return result


def _zero_cost():
    return {
        "samples": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "token_cost": 0,
    }


def _add_cost(target, item):
    for field in COST_TOTAL_FIELDS:
        target[field] += item[field]


def _cost_reject(code, reason, *, details=None, totals=None, declared=None):
    payload = {
        "schema_version": COST_SCHEMA,
        "mode": "rehearsal_dry_run",
        "accepted": False,
        "status": REJECT,
        "code": code,
        "reason": reason,
        "details": _plain(details or {}),
        "totals": _plain(totals) if totals is not None else None,
        "declared_totals": _plain(declared) if declared is not None else None,
        "by_bucket": None,
        "by_pipeline": None,
        "by_bucket_pipeline": None,
        "entry_count": 0,
        "unit": _COST_UNIT,
        "network_calls": 0,
        "teacher_calls": 0,
    }
    payload.update(_flags())
    return payload


def reconcile_cost_ledger(items, *, declared_totals=None):
    """Aggregate fixture sample/token/cost numbers and reconcile declared totals."""
    if not isinstance(items, (list, tuple)) or not items:
        return _cost_reject(
            "EMPTY_COST_LEDGER", "cost ledger requires at least one fixture entry",
        )
    totals = _zero_cost()
    by_bucket = {bucket: _zero_cost() for bucket in BUCKET_ORDER}
    by_pipeline = {}
    by_bucket_pipeline = {}
    for index, item in enumerate(items):
        if not isinstance(item, Mapping) or any(
                field not in item for field in COST_ITEM_FIELDS):
            return _cost_reject(
                "INVALID_COST_ITEM",
                "cost entry must contain bucket, pipeline, sample, token and cost fields",
                details={"index": index},
            )
        bucket = _normalize_bucket(item["bucket"])
        if bucket is None:
            return _cost_reject(
                "UNKNOWN_BUCKET", "cost entry uses an unknown P0-01 bucket",
                details={"index": index, "bucket": item["bucket"]},
            )
        pipeline = item["pipeline"]
        if not _is_text(pipeline):
            return _cost_reject(
                "INVALID_COST_ITEM", "cost entry pipeline must be nonempty text",
                details={"index": index},
            )
        for field in COST_ITEM_FIELDS[2:]:
            value = item[field]
            if type(value) is not int:
                return _cost_reject(
                    "INVALID_COST_ITEM", "cost fields must be integers",
                    details={"index": index, "field": field, "value": _plain(value)},
                )
            if value < 0:
                return _cost_reject(
                    "NEGATIVE_COST", "negative sample, token or cost value is forbidden",
                    details={"index": index, "field": field, "value": value},
                )
        entry_cost = {
            "samples": item["samples"],
            "prompt_tokens": item["prompt_tokens"],
            "completion_tokens": item["completion_tokens"],
            "total_tokens": item["prompt_tokens"] + item["completion_tokens"],
            "token_cost": item["token_cost"],
        }
        pair_key = f"{bucket}/{pipeline}"
        by_pipeline.setdefault(pipeline, _zero_cost())
        by_bucket_pipeline.setdefault(pair_key, _zero_cost())
        _add_cost(totals, entry_cost)
        _add_cost(by_bucket[bucket], entry_cost)
        _add_cost(by_pipeline[pipeline], entry_cost)
        _add_cost(by_bucket_pipeline[pair_key], entry_cost)

    bucket_sum = _zero_cost()
    for value in by_bucket.values():
        _add_cost(bucket_sum, value)
    pipeline_sum = _zero_cost()
    for value in by_pipeline.values():
        _add_cost(pipeline_sum, value)
    if bucket_sum != totals or pipeline_sum != totals:
        return _cost_reject(
            "COST_LEDGER_INCONSISTENT", "bucket/pipeline sums do not reconcile to total",
            details={"bucket_sum": bucket_sum, "pipeline_sum": pipeline_sum},
            totals=totals,
        )
    ordered_pipelines = {key: by_pipeline[key] for key in sorted(by_pipeline)}
    ordered_pairs = {key: by_bucket_pipeline[key] for key in sorted(by_bucket_pipeline)}
    declared = copy.deepcopy(totals)
    if declared_totals is not None:
        if (not isinstance(declared_totals, Mapping)
                or set(declared_totals) != set(COST_TOTAL_FIELDS)):
            return _cost_reject(
                "INVALID_DECLARED_TOTALS",
                "declared totals must contain exactly the five total fields",
                totals=totals, declared=declared_totals,
            )
        for field in COST_TOTAL_FIELDS:
            value = declared_totals[field]
            if type(value) is not int:
                return _cost_reject(
                    "INVALID_DECLARED_TOTALS", "declared totals must be integers",
                    details={"field": field}, totals=totals, declared=declared_totals,
                )
            if value < 0:
                return _cost_reject(
                    "NEGATIVE_COST", "declared totals cannot be negative",
                    details={"field": field, "value": value},
                    totals=totals, declared=declared_totals,
                )
        mismatches = [
            {"field": field, "declared": declared_totals[field], "computed": totals[field]}
            for field in COST_TOTAL_FIELDS
            if declared_totals[field] != totals[field]
        ]
        if mismatches:
            return _cost_reject(
                "COST_TOTAL_MISMATCH", "declared totals disagree with item sums",
                details={"mismatches": mismatches},
                totals=totals, declared=declared_totals,
            )
        declared = copy.deepcopy(dict(declared_totals))

    payload = {
        "schema_version": COST_SCHEMA,
        "mode": "rehearsal_dry_run",
        "accepted": True,
        "status": PASS,
        "code": "COST_RECONCILED",
        "reason": "bucket and pipeline sums reconcile with totals",
        "details": {"reconciliation_source": "declared" if declared_totals is not None else "computed"},
        "totals": totals,
        "declared_totals": declared,
        "by_bucket": by_bucket,
        "by_pipeline": ordered_pipelines,
        "by_bucket_pipeline": ordered_pairs,
        "entry_count": len(items),
        "unit": _COST_UNIT,
        "network_calls": 0,
        "teacher_calls": 0,
    }
    payload.update(_flags())
    return payload


def _human_review_result(status, code, reason, *, recorded, rehearsal_approval, details=None):
    payload = {
        "schema_version": HUMAN_REVIEW_SCHEMA,
        "mode": "rehearsal_dry_run",
        "status": status,
        "code": code,
        "reason": reason,
        "details": _plain(details or {}),
        "recorded": recorded,
        "rehearsal_approval": rehearsal_approval,
        "effective_production_approval": False,
        "scope": "rehearsal_only",
    }
    payload.update(_flags())
    return payload


def evaluate_human_review(record):
    """Evaluate an optional rehearsal-only human review record.

    Absence yields PENDING_HUMAN_REVIEW.  A supplied record can only be a
    rehearsal approval; it never opens production or formal export.
    """
    if (record is None
            or (isinstance(record, Mapping) and not record)
            or (isinstance(record, (list, tuple)) and not record)):
        return _human_review_result(
            PENDING_HUMAN_REVIEW, "HUMAN_REVIEW_PENDING",
            "no human approval record; production remains closed",
            recorded=False, rehearsal_approval=False,
        )
    if not isinstance(record, Mapping):
        return _human_review_result(
            REJECT, "INVALID_HUMAN_REVIEW",
            "human review record must be a mapping",
            recorded=False, rehearsal_approval=False,
            details={"actual_type": type(record).__name__},
        )
    findings = _policy_flip_findings(record)
    if findings:
        return _human_review_result(
            REJECT, _flip_code(findings),
            "human review record cannot open a formal switch",
            recorded=False, rehearsal_approval=False,
            details={"findings": findings},
        )
    for key in ("production_approved", "formal_approval", "effective_production_approval"):
        if record.get(key) not in (None, False):
            return _human_review_result(
                REJECT, "FORMAL_SWITCH_FORBIDDEN",
                "real production approval is outside this rehearsal",
                recorded=False, rehearsal_approval=False,
                details={"field": key, "value": _plain(record.get(key))},
            )
    if record.get("rehearsal_only") is not True:
        return _human_review_result(
            REJECT, "REAL_APPROVAL_FORBIDDEN",
            "this layer records rehearsal approval only",
            recorded=False, rehearsal_approval=False,
        )
    decision = record.get("decision")
    if decision == "REJECTED":
        return _human_review_result(
            REJECT, "HUMAN_REVIEW_REJECTED",
            "rehearsal human review rejected the release",
            recorded=True, rehearsal_approval=False,
        )
    if decision != "APPROVED":
        return _human_review_result(
            REJECT, "INVALID_HUMAN_REVIEW",
            "decision must be APPROVED for a rehearsal approval record",
            recorded=True, rehearsal_approval=False,
            details={"decision": _plain(decision)},
        )
    reviewer = record.get("reviewer")
    review_ref = record.get("review_ref")
    if not _is_text(reviewer) or (review_ref is not None and not _is_text(review_ref)):
        return _human_review_result(
            REJECT, "INVALID_HUMAN_REVIEW",
            "rehearsal approval requires a reviewer and valid optional review_ref",
            recorded=True, rehearsal_approval=False,
        )
    return _human_review_result(
        REHEARSAL_APPROVED, "REHEARSAL_APPROVAL_RECORDED",
        "rehearsal-only human approval recorded; formal switches remain closed",
        recorded=True, rehearsal_approval=True,
        details={"decision": "APPROVED", "reviewer": reviewer, "review_ref": review_ref},
    )


def _stage_error(stage, code, message, details=None):
    return {
        "stage": stage,
        "code": code,
        "message": message,
        "details": _plain(details or {}),
    }


def _unique(items):
    result = []
    for item in items:
        if item not in result:
            result.append(item)
    return result


def _initial_retraction():
    return {
        "performed": False,
        "accepted": False,
        "code": "NOT_REQUESTED",
        "reason": "no retraction requested",
        "history_preserved": True,
    }


def _initial_rollback():
    return {
        "performed": False,
        "accepted": False,
        "code": "NOT_REQUESTED",
        "reason": "no rollback requested",
    }


def _apply_retraction(ledger, release_id, request):
    if not isinstance(request, Mapping):
        result = {
            "accepted": False,
            "status": REJECT,
            "code": "INVALID_RETRACTION_REQUEST",
            "reason": "retraction must be a mapping",
            "history_preserved": True,
        }
        result["performed"] = True
        return result
    target_type = request.get("target_type", "auto")
    reason = request.get("reason")
    explicit_release = request.get("release_id")
    target_id = request.get("target_id")
    if target_type == "row":
        row_id = request.get("row_id") or request.get("record_id") or target_id
        result = ledger.retract_row(
            explicit_release or release_id, row_id, reason=reason,
        )
    elif target_type == "release":
        result = ledger.retract_release(
            target_id or explicit_release or release_id, reason=reason,
        )
    else:
        result = ledger.retract(
            target_id or explicit_release or release_id,
            reason=reason, release_id=explicit_release, target_type=target_type,
        )
    result = dict(result)
    result["performed"] = True
    return result


def _check_retraction_enforced(consumption, retraction):
    if not isinstance(consumption, Mapping) or consumption.get("status") != REJECT:
        return "RETRACTION_NOT_ENFORCED"
    if retraction.get("code") == "RELEASE_RETRACTED":
        if consumption.get("code") != "RELEASE_RETRACTED":
            return "RETRACTION_NOT_ENFORCED"
        reason = retraction.get("reason")
        if not isinstance(reason, str) or not all(
                reason in str(item.get("reason", ""))
                for item in consumption.get("results", [])):
            return "RETRACTION_REASON_LOST"
        return None
    if retraction.get("code") == "ROW_RETRACTED":
        row_id = retraction.get("row_id")
        reason = retraction.get("reason")
        matches = [
            item for item in consumption.get("results", [])
            if item.get("record_id") == row_id
        ]
        if not matches:
            return "RETRACTION_NOT_ENFORCED"
        if matches[0].get("code") != "ROW_RETRACTED":
            return "RETRACTION_NOT_ENFORCED"
        if not isinstance(reason, str) or reason not in str(matches[0].get("reason", "")):
            return "RETRACTION_REASON_LOST"
        return None
    return "RETRACTION_NOT_ENFORCED"


def run_rehearsal(
    legacy_rows,
    *,
    selection,
    release_id,
    cost_items,
    declared_cost_totals=None,
    human_review=None,
    previous_release=None,
    retraction=None,
    evidence_valid=True,
):
    """Run the complete offline P0-06 rehearsal and return a structured record."""
    stage_errors = []
    migrated = None
    release = None
    consumption = None
    fallback_consumption = None
    retraction_result = _initial_retraction()
    rollback_result = _initial_rollback()
    ledger = ReleaseLedger()
    previous_release_id = None
    if previous_release is not None:
        if not isinstance(previous_release, Mapping):
            stage_errors.append(_stage_error(
                "previous_release", "INVALID_PREVIOUS_RELEASE",
                "previous_release must be a dry-run release mapping",
            ))
        elif not _is_text(previous_release.get("release_id")):
            stage_errors.append(_stage_error(
                "previous_release", "INVALID_PREVIOUS_RELEASE",
                "previous_release requires a release_id",
            ))
        else:
            previous_release_id = previous_release["release_id"]

    try:
        migrated = migrate_legacy_rows(legacy_rows, selection=selection)
    except (RehearsalError, ProfileRegistryError, TypeError, ValueError) as exc:
        stage_errors.append(_stage_error(
            "migration", getattr(exc, "code", "MIGRATION_ERROR"), str(exc),
            getattr(exc, "details", {}),
        ))
    if migrated is not None:
        try:
            release = build_dry_run_manifest(
                migrated["derived_rows"], release_id=release_id,
                selection=selection, previous_release_id=previous_release_id,
                evidence_valid=evidence_valid,
            )
        except (RehearsalError, ProfileRegistryError, TypeError, ValueError) as exc:
            stage_errors.append(_stage_error(
                "dry_run_export", getattr(exc, "code", "EXPORT_ERROR"), str(exc),
                getattr(exc, "details", {}),
            ))

    if release is not None:
        if previous_release is not None and previous_release_id is not None:
            try:
                ledger.register(previous_release)
            except (RehearsalError, TypeError, ValueError) as exc:
                stage_errors.append(_stage_error(
                    "previous_release", getattr(exc, "code", "PREVIOUS_REGISTER_ERROR"),
                    str(exc),
                ))
        registered = False
        try:
            ledger.register(release)
            registered = True
        except (RehearsalError, TypeError, ValueError) as exc:
            stage_errors.append(_stage_error(
                "dry_run_export", getattr(exc, "code", "REGISTER_ERROR"), str(exc),
            ))
        if registered and retraction is not None:
            retraction_result = _apply_retraction(ledger, release_id, retraction)
            if retraction_result.get("accepted") is not True:
                stage_errors.append(_stage_error(
                    "retraction", retraction_result.get("code", "RETRACTION_REJECTED"),
                    retraction_result.get("reason", "retraction rejected"),
                ))
            else:
                consumption = ledger.consume(release_id, selection=selection)
                enforced_error = _check_retraction_enforced(consumption, retraction_result)
                if enforced_error is not None:
                    stage_errors.append(_stage_error(
                        "retraction", enforced_error,
                        "retracted target was not rejected as required by consumption",
                    ))
                if previous_release is not None:
                    rollback_result = dict(ledger.rollback_previous(
                        release_id,
                        reason=(retraction_result.get("reason") or "release retracted"),
                    ))
                    rollback_result["performed"] = True
                    if rollback_result.get("accepted") is True:
                        fallback_consumption = ledger.consume(
                            rollback_result["release_id"], selection=selection,
                        )
                        if fallback_consumption.get("status") != PASS:
                            stage_errors.append(_stage_error(
                                "fallback_consumption",
                                fallback_consumption.get("code", "FALLBACK_REJECTED"),
                                fallback_consumption.get("reason", "fallback consumption failed"),
                            ))
                    else:
                        stage_errors.append(_stage_error(
                            "rollback", rollback_result.get("code", "ROLLBACK_REJECTED"),
                            rollback_result.get("reason", "rollback failed"),
                        ))
                else:
                    rollback_result = {
                        "performed": False, "accepted": False,
                        "code": "NO_PREVIOUS_RELEASE",
                        "reason": "no previous release supplied",
                    }
        elif registered:
            consumption = ledger.consume(release_id, selection=selection)
            if consumption.get("status") != PASS:
                stage_errors.append(_stage_error(
                    "consumption", consumption.get("code", "CONSUMPTION_REJECTED"),
                    consumption.get("reason", "dry-run consumption rejected"),
                    {"rejected_row_ids": consumption.get("rejected_row_ids", [])},
                ))

    cost_ledger = reconcile_cost_ledger(
        cost_items, declared_totals=declared_cost_totals,
    )
    if cost_ledger.get("accepted") is not True:
        stage_errors.append(_stage_error(
            "cost_ledger", cost_ledger.get("code", "COST_REJECTED"),
            cost_ledger.get("reason", "cost ledger rejected"),
            cost_ledger.get("details", {}),
        ))
    human = evaluate_human_review(human_review)
    if human.get("status") == REJECT:
        stage_errors.append(_stage_error(
            "human_review", human.get("code", "HUMAN_REVIEW_REJECTED"),
            human.get("reason", "human review rejected"),
            human.get("details", {}),
        ))

    failure_codes = _unique([
        item.get("code", "REHEARSAL_ERROR") for item in stage_errors
    ])
    if failure_codes:
        terminal, conclusion, reasons = REJECT, REJECT, failure_codes
    elif human.get("status") == PENDING_HUMAN_REVIEW:
        terminal, conclusion = PENDING, PENDING_HUMAN_REVIEW
        reasons = [PENDING_HUMAN_REVIEW]
    elif human.get("status") == REHEARSAL_APPROVED:
        terminal, conclusion, reasons = PASS, PASS, []
    else:
        terminal, conclusion = REJECT, REJECT
        reasons = ["INVALID_HUMAN_REVIEW"]

    manifest_summary = None
    if release is not None:
        manifest_summary = {
            "release_id": release["release_id"],
            "previous_release_id": release["previous_release_id"],
            "evidence_valid": release["evidence_valid"],
            "line_count": release["line_count"],
            "release_digest": release["release_digest"],
            "rows": [
                {
                    "record_id": entry["manifest"]["record_id"],
                    "content_key": entry["manifest"]["row_content_key"],
                    "row_digest": entry["manifest"]["row_digest"],
                }
                for entry in release["rows"]
            ],
        }
    bucket_counts = (
        migrated["bucket_counts"] if migrated is not None
        else {bucket: 0 for bucket in BUCKET_ORDER}
    )
    return {
        "schema_version": VERSION,
        "ticket": "P0-06",
        "mode": "rehearsal_dry_run",
        "release_id": release_id,
        "previous_release_id": previous_release_id,
        "migration_bucket_counts": bucket_counts,
        "migration_content_key": (
            migrated["content_key"] if migrated is not None else None
        ),
        "derived_row_count": migrated["sample_count"] if migrated is not None else 0,
        "manifest_summary": manifest_summary,
        "consumption": consumption,
        "consumption_results": (
            consumption.get("results", []) if isinstance(consumption, Mapping) else []
        ),
        "retraction": retraction_result,
        "rollback": rollback_result,
        "fallback_consumption": fallback_consumption,
        "cost_ledger": cost_ledger,
        "human_review": human,
        "terminal": terminal,
        "conclusion": conclusion,
        "reasons": reasons,
        "stage_errors": stage_errors,
        "network_calls": 0,
        "teacher_calls": 0,
        "training_eligible": TRAINING_ELIGIBLE,
        "production_enabled": PRODUCTION_ENABLED,
        "formal_export_enabled": FORMAL_EXPORT_ENABLED,
        "dry_run": DRY_RUN,
    }
