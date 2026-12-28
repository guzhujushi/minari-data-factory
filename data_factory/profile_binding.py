"""Row-level binding of Registry Selection identity into factory sidecar data.

``profile_binding`` is a factory-internal sidecar sub-dict.  It is deliberately
kept outside the frozen BIR v0.2 / BCS v0.1 / lw 0.1 wire formats.  Binding is
authoritative only when derived from a ``Selection`` object; arbitrary
caller-supplied binding dictionaries are rejected.  Every bound row carries
``training_eligible=False`` and never becomes a trainable record.
"""
from __future__ import annotations

import re
from collections.abc import Mapping

from .common.schema import digest
from .profile_registry import ProfileRegistryError, Selection, assert_same_batch

BINDING_FIELD = "profile_binding"
BINDING_FIELDS = (
    "selection_digest",
    "profile_ref",
    "profile_id",
    "revision",
    "rules_digest",
    "build_digest",
    "scope_ref",
    "build_ref",
)
# Batch identity follows data_factory/profile_registry.py::assert_same_batch.
BATCH_IDENTITY_FIELDS = ("profile_id", "revision", "rules_digest", "build_digest")

_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_PROFILE_REF = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")


def _reject(code, message, **details):
    raise ProfileRegistryError(code, message, details)


def _expected_profile_ref(profile_id, revision, rules_digest):
    return "p" + digest([profile_id, revision, rules_digest])[:32]


def _validate_selection(selection):
    if not isinstance(selection, Selection):
        _reject("INVALID_SELECTION", "expected a Selection object",
                actual_type=type(selection).__name__)
    payload = {key: value for key, value in vars(selection).items()
               if key != "selection_digest"}
    try:
        expected_digest = digest(payload)
    except (TypeError, ValueError) as exc:
        _reject("INVALID_SELECTION", "selection fields are not canonically serializable",
                error=type(exc).__name__)
    if selection.selection_digest != expected_digest:
        _reject("INVALID_SELECTION", "selection digest does not match its fields",
                field="selection_digest", expected=expected_digest,
                actual=selection.selection_digest)
    try:
        expected_ref = _expected_profile_ref(selection.profile_id, selection.revision,
                                             selection.rules_digest)
    except (TypeError, ValueError) as exc:
        _reject("INVALID_SELECTION",
                "selection profile identity is not canonically serializable",
                error=type(exc).__name__)
    if selection.profile_ref != expected_ref:
        _reject("INVALID_SELECTION", "selection profile_ref does not match profile identity",
                field="profile_ref", expected=expected_ref,
                actual=selection.profile_ref)


def _binding_from_selection(selection):
    return {field: getattr(selection, field) for field in BINDING_FIELDS}


def _validate_binding_object(binding, selection):
    if not isinstance(binding, Mapping):
        _reject("BINDING_MISMATCH", "profile_binding must be a mapping",
                field=BINDING_FIELD, expected="mapping",
                actual=type(binding).__name__)
    missing = [field for field in BINDING_FIELDS if field not in binding]
    if missing:
        _reject("MISSING_BINDING", "profile_binding is missing required fields",
                location=BINDING_FIELD, missing=missing)
    extra = sorted(str(key) for key in binding if key not in BINDING_FIELDS)
    if extra:
        _reject("BINDING_MISMATCH", "profile_binding contains unexpected fields",
                field=BINDING_FIELD, extra=extra, expected=list(BINDING_FIELDS))
    mismatches = []
    for field in BINDING_FIELDS:
        expected = getattr(selection, field)
        actual = binding[field]
        if type(actual) is not type(expected) or actual != expected:
            mismatches.append({"field": field, "expected": expected, "actual": actual})
    if mismatches:
        first = mismatches[0]
        _reject("BINDING_MISMATCH", "row profile_binding does not match selection",
                field=first["field"], expected=first["expected"],
                actual=first["actual"], mismatches=mismatches,
                selection_digest=selection.selection_digest)


def _validate_training_eligible(row, row_index=None):
    if row.get("training_eligible") is not False:
        details = {"field": "training_eligible", "expected": False}
        if "training_eligible" not in row:
            details["missing"] = ["training_eligible"]
        else:
            details["actual"] = row["training_eligible"]
        if row_index is not None:
            details["row_index"] = row_index
        _reject("BINDING_MISMATCH", "bound row must carry training_eligible=false",
                **details)


def validate_row_binding(row, selection):
    """Verify one row's sidecar binding and false training flag against Selection."""
    _validate_selection(selection)
    if not isinstance(row, Mapping):
        _reject("INVALID_ROW", "row must be a mapping",
                actual_type=type(row).__name__)
    if BINDING_FIELD not in row:
        _reject("MISSING_BINDING", "row has no profile_binding",
                missing=[BINDING_FIELD])
    _validate_binding_object(row[BINDING_FIELD], selection)
    _validate_training_eligible(row)
    return None


def bind_row(row, selection):
    """Return a new row carrying Selection-derived profile_binding metadata.

    ``selection`` must be a real ``Selection`` object; raw binding dictionaries
    are rejected.  If the input row already has ``profile_binding``, it is never
    silently overwritten: an identical binding is validated and preserved, and
    any conflict raises ``BINDING_CONFLICT``.  The returned row always carries
    ``training_eligible=False``; the input row is not mutated.
    """
    _validate_selection(selection)
    if not isinstance(row, Mapping):
        _reject("INVALID_ROW", "row must be a mapping",
                actual_type=type(row).__name__)
    if BINDING_FIELD in row:
        try:
            _validate_binding_object(row[BINDING_FIELD], selection)
        except ProfileRegistryError as exc:
            details = {"cause": exc.code}
            details.update(exc.details)
            raise ProfileRegistryError(
                "BINDING_CONFLICT",
                "existing profile_binding conflicts with selection; refusing to overwrite",
                details,
            ) from exc
        binding = dict(row[BINDING_FIELD])
    else:
        binding = _binding_from_selection(selection)
    bound = dict(row)
    bound[BINDING_FIELD] = binding
    bound["training_eligible"] = False
    return bound


def _validate_binding_shape(binding, row_index):
    if not isinstance(binding, Mapping):
        _reject("BINDING_MISMATCH", "profile_binding must be a mapping",
                field=BINDING_FIELD, row_index=row_index, expected="mapping",
                actual=type(binding).__name__)
    missing = [field for field in BINDING_FIELDS if field not in binding]
    if missing:
        _reject("MISSING_BINDING", "profile_binding is missing required fields",
                location=BINDING_FIELD, missing=missing, row_index=row_index)
    extra = sorted(str(key) for key in binding if key not in BINDING_FIELDS)
    if extra:
        _reject("BINDING_MISMATCH", "profile_binding contains unexpected fields",
                field=BINDING_FIELD, extra=extra, expected=list(BINDING_FIELDS),
                row_index=row_index)
    revision = binding["revision"]
    if type(revision) is not int or revision <= 0:
        _reject("BINDING_MISMATCH", "profile_binding revision must be a positive integer",
                field="revision", expected="positive integer", actual=revision,
                row_index=row_index)
    for field in ("selection_digest", "rules_digest", "build_digest"):
        value = binding[field]
        if not isinstance(value, str) or not _SHA256.fullmatch(value):
            _reject("BINDING_MISMATCH",
                    "profile_binding digest must be lowercase SHA-256",
                    field=field, actual=value, row_index=row_index)
    for field in ("profile_id", "scope_ref", "build_ref"):
        value = binding[field]
        if (not isinstance(value, str) or not value.strip()
                or value != value.strip()):
            _reject("BINDING_MISMATCH",
                    "profile_binding text field must be nonempty and unpadded",
                    field=field, actual=value, row_index=row_index)
    profile_ref = binding["profile_ref"]
    expected_ref = _expected_profile_ref(binding["profile_id"], binding["revision"],
                                         binding["rules_digest"])
    if (not isinstance(profile_ref, str) or not _PROFILE_REF.fullmatch(profile_ref)
            or profile_ref != expected_ref):
        _reject("BINDING_MISMATCH",
                "profile_binding profile_ref does not match profile identity",
                field="profile_ref", expected=expected_ref, actual=profile_ref,
                row_index=row_index)
    return binding


def validate_batch(rows, selections=None):
    """Reject a batch containing mixed profile/build versions before writing.

    ``selections`` may be one ``Selection`` (shared by every row) or a sequence
    of one ``Selection`` per row.  In both forms P0-02a's
    ``assert_same_batch`` is invoked to reject mixed profile identity, revision,
    rules digest, or build digest.  Each row is then checked against its
    Selection.  When ``selections`` is omitted, a rows-only equivalent check
    validates binding shape, ``profile_ref`` coherence, ``training_eligible``,
    and P0-02a's four batch identity fields.  Passing Selections is required
    for full authentication of every binding field.
    """
    if not isinstance(rows, (list, tuple)) or not rows:
        _reject("INVALID_BATCH", "batch must contain rows")
    if any(not isinstance(row, Mapping) for row in rows):
        bad_index = next(index for index, row in enumerate(rows)
                         if not isinstance(row, Mapping))
        _reject("INVALID_ROW", "batch contains a non-mapping row",
                row_index=bad_index)
    if selections is not None:
        if isinstance(selections, Selection):
            selection_list = [selections] * len(rows)
        elif isinstance(selections, (list, tuple)) and len(selections) == len(rows):
            selection_list = list(selections)
        else:
            _reject("INVALID_BATCH",
                    "selections must be a Selection or one Selection per row",
                    rows=len(rows),
                    selections=(len(selections)
                                if isinstance(selections, (list, tuple)) else None))
        for index, selection in enumerate(selection_list):
            try:
                _validate_selection(selection)
            except ProfileRegistryError as exc:
                details = dict(exc.details)
                details["row_index"] = index
                raise ProfileRegistryError(exc.code, exc.message, details) from exc
        try:
            assert_same_batch(selection_list)
        except ProfileRegistryError as exc:
            details = dict(exc.details)
            mismatches = []
            for item in details.get("mismatches", []):
                row_mismatch = dict(item)
                row_mismatch.setdefault("row_index", row_mismatch.get("index"))
                mismatches.append(row_mismatch)
            if mismatches:
                details["mismatches"] = mismatches
            raise ProfileRegistryError(exc.code, exc.message, details) from exc
        for index, (row, selection) in enumerate(zip(rows, selection_list)):
            try:
                validate_row_binding(row, selection)
            except ProfileRegistryError as exc:
                details = dict(exc.details)
                details["row_index"] = index
                raise ProfileRegistryError(exc.code, exc.message, details) from exc
        return None

    bindings = []
    for index, row in enumerate(rows):
        if BINDING_FIELD not in row:
            _reject("MISSING_BINDING", "row has no profile_binding",
                    missing=[BINDING_FIELD], row_index=index)
        binding = _validate_binding_shape(row[BINDING_FIELD], index)
        _validate_training_eligible(row, row_index=index)
        bindings.append(binding)
    baseline = {field: bindings[0][field] for field in BATCH_IDENTITY_FIELDS}
    mismatches = []
    for index in range(1, len(bindings)):
        changed = {field: {"expected": baseline[field],
                           "actual": bindings[index][field]}
                   for field in BATCH_IDENTITY_FIELDS
                   if bindings[index][field] != baseline[field]}
        if changed:
            mismatches.append({
                "index": index,
                "row_index": index,
                "selection_digest": bindings[index]["selection_digest"],
                "changed": changed,
            })
    if mismatches:
        _reject("BATCH_MISMATCH", "profile or build differs within batch",
                baseline=baseline, mismatches=mismatches)
    return None
