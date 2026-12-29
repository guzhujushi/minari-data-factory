"""Go language adapter for the P1 multilingual profile registry boundary.

The adapter registers an explicit Go 1.26 profile, binds Go build evidence into
factory sidecar rows, and evaluates Go-specific semantic facts from the proposal
(``docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md`` Go section and
§5 toolchain table).  It never imports repository modules, never loads arbitrary
callables, and never falls back to Python rules or an unknown type table.

Toolchain lookup uses an explicit binary when supplied, otherwise PATH with
~/.local/go/bin, GOROOT, and standard-path fallbacks; candidates are scanned for
the exact pinned version, and absence or mismatch is an explicit UNKNOWN
degradation with a recorded reason (including the searched paths).
Compilation and tests are run only when the exact pinned Go toolchain is
present.  No result is reported as passed without an explicit Go test pass
event.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from ..profile_binding import bind_row, validate_batch, validate_row_binding
from ..profile_registry import (
    ProfileDescription,
    ProfileRegistryError,
    Registry,
    Selection,
    _no_executable_config,
)

LANGUAGE = "Go"
LANGUAGE_VERSION = "1.26"
ADAPTER_ID = "GoAdapter"
CAPABILITIES = ("types", "scope", "build", "toolchain")
DEFAULT_TOOLCHAIN_TIMEOUT = 10.0
DEFAULT_TEST_TIMEOUT = 60.0
DEFAULT_MAX_SOURCE_BYTES = 262144
DEFAULT_MAX_TOTAL_SOURCE_BYTES = 1048576
DEFAULT_MAX_SOURCE_FILES = 64
DEFAULT_MAX_FILENAME_BYTES = 128
DEFAULT_MAX_RULES_BYTES = 1048576
DEFAULT_MAX_RULES_DEPTH = 32
GO_EVIDENCE_FIELD = "go_evidence"
GO_EVIDENCE_FIELDS = (
    "selection_digest",
    "goos",
    "goarch",
    "build_tags",
    "cgo_enabled",
    "replace_locked",
    "toolchain_version",
)

_SNAPSHOT_FIELDS = ("repo", "commit", "blobs", "build_targets")
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_PACKAGE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_TEST_NAME = re.compile(r"Test[A-Za-z0-9_]*\Z")
_GO_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]*\.go\Z")
_GO_VERSION = re.compile(r"go version\s+(go\S+)")
_LANG_VERSION = re.compile(r"\d+\.\d+\Z")

_EMBEDDED_GO_RULES_JSON = """{
  "id": "go-1.26",
  "revision": 1,
  "language": "Go",
  "language_version": "1.26",
  "toolchain": {
    "pin_prefix": "go1.26",
    "auto_download": false,
    "network": false,
    "cgo": false,
    "locked_replace": true
  },
  "types": {
    "bool": {"domain": "bool", "nullable": false, "zero": "false", "traits": ["distinct_from_int"]},
    "int": {"domain": "int", "nullable": false, "width": "target", "signed": true, "zero": "0", "traits": ["width_depends_on_goarch", "signed_overflow_defined"]},
    "int32": {"domain": "int32", "nullable": false, "width": 32, "signed": true, "zero": "0", "traits": ["explicit_conversion", "signed_overflow_defined"]},
    "int64": {"domain": "int64", "nullable": false, "width": 64, "signed": true, "zero": "0", "traits": ["explicit_conversion", "signed_overflow_defined"]},
    "uint32": {"domain": "uint32", "nullable": false, "width": 32, "signed": false, "zero": "0", "traits": ["explicit_conversion", "unsigned_wrap_defined"]},
    "uint64": {"domain": "uint64", "nullable": false, "width": 64, "signed": false, "zero": "0", "traits": ["explicit_conversion", "unsigned_wrap_defined"]},
    "float64": {"domain": "float64", "nullable": false, "width": 64, "zero": "0", "traits": ["ieee754"]},
    "string": {"domain": "string", "nullable": false, "zero": "", "traits": ["bytes_and_runes_distinct", "utf8_byte_offsets"]},
    "slice": {"domain": "slice", "nullable": false, "zero": "nil", "traits": ["value_copy_descriptor", "shares_backing_array", "len_and_cap_local"]},
    "array": {"domain": "array", "nullable": false, "zero": "elements", "traits": ["value_copy"]},
    "map": {"domain": "map", "nullable": false, "zero": "nil", "traits": ["iteration_order_unspecified", "comma_ok", "nil_map_read_zero"]},
    "struct": {"domain": "struct", "nullable": false, "traits": ["value_copy_fields"]},
    "pointer": {"domain": "pointer", "nullable": true, "zero": "nil", "traits": ["typed_nil"]},
    "interface": {"domain": "interface", "nullable": true, "zero": "nil", "traits": ["method_set", "typed_nil_non_nil"]},
    "error": {"domain": "error", "nullable": true, "zero": "nil", "traits": ["interface", "typed_nil_non_nil"]}
  },
  "semantics": {
    "GO1_map_lookup": {"required_facts": ["has_comma_ok", "uses_zero_value_for_existence"]},
    "GO2_slice_writeback": {"required_facts": ["preserves_backing_alias", "capacity_considered", "returns_length_separately"]},
    "GO3_typed_nil": {"required_facts": ["has_dynamic_type_evidence", "collapses_typed_nil_to_nil_interface"]},
    "GO4_defer_first_error": {"required_facts": ["defer_order", "args_at_registration", "first_error_prefix", "close_count"]},
    "GO5_deterministic_order": {"required_facts": ["requires_deterministic_order", "relies_on_map_iteration", "explicit_sort", "tested_multiple_insertion_orders"]},
    "GO6_build_tags": {"required_facts": ["bound_tags", "target_tags", "hardcoded_platform_value"]}
  }
}"""
_EMBEDDED_GO_RULES_BYTES = _EMBEDDED_GO_RULES_JSON.encode("utf-8")


def _reject(code, message, **details):
    raise ProfileRegistryError(code, message, details)


def _reject_duplicate_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            _reject("INVALID_FIELD", "duplicate key in go rules file",
                    field="go_rules", key=key)
        result[key] = value
    return result


def _reject_nonfinite(token):
    _reject("INVALID_FIELD", "non-finite number in go rules file",
            field="go_rules", token=token)


def _validate_json_depth(value, limit):
    stack = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            _reject("INVALID_FIELD", "go rules nesting is too deep",
                    field="go_rules", limit=limit)
        if isinstance(current, Mapping):
            for item in current.values():
                stack.append((item, depth + 1))
        elif isinstance(current, (list, tuple)):
            for item in current:
                stack.append((item, depth + 1))


def _read_go_rules(rules_path=None, *, max_rules_bytes=None,
                   max_rules_depth=None):
    raw_limit = _positive_limit(
        max_rules_bytes, DEFAULT_MAX_RULES_BYTES, "max_rules_bytes")
    depth_limit = _positive_limit(
        max_rules_depth, DEFAULT_MAX_RULES_DEPTH, "max_rules_depth")
    if rules_path is None:
        raw = _EMBEDDED_GO_RULES_BYTES
    elif isinstance(rules_path, (str, Path)):
        path = Path(rules_path)
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            _reject("MISSING_FIELD", "go rules file is missing",
                    location="go_rules", missing=["rules_path"], path=str(path))
        except (OSError, ValueError) as exc:
            _reject("INVALID_FIELD", "go rules file could not be read",
                    field="go_rules", path=str(path), error=type(exc).__name__)
    else:
        _reject("INVALID_FIELD", "rules_path must be a path or string",
                field="rules_path")
    if len(raw) > raw_limit:
        _reject("INVALID_FIELD", "go rules file exceeds byte limit",
                field="go_rules", limit=raw_limit, actual=len(raw))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _reject("INVALID_FIELD", "go rules file is not UTF-8", field="go_rules")
    try:
        data = json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_nonfinite)
    except (json.JSONDecodeError, RecursionError):
        _reject("INVALID_FIELD", "go rules file is not valid JSON",
                field="go_rules")
    if not isinstance(data, dict):
        _reject("INVALID_FIELD", "go rules file must contain a JSON object",
                field="go_rules")
    _validate_json_depth(data, depth_limit)
    return data, hashlib.sha256(raw).hexdigest()


def _rules_identity(data, *, language=LANGUAGE, language_version=LANGUAGE_VERSION):
    missing = [field for field in ("id", "revision")
               if field not in data or data[field] is None or data[field] == ""]
    if missing:
        _reject("MISSING_FIELD", "go rules identity field missing",
                location="go_rules", missing=missing)
    profile_id = data["id"]
    if (not isinstance(profile_id, str) or not profile_id.strip()
            or profile_id != profile_id.strip()):
        _reject("INVALID_FIELD", "go rules id must be nonempty, unpadded text",
                field="go_rules.id")
    revision = data["revision"]
    if type(revision) is not int or revision <= 0:
        _reject("INVALID_REVISION", "go rules revision must be a positive integer",
                field="go_rules.revision")
    if "language" in data and data["language"] != language:
        _reject("PROFILE_MISMATCH", "go rules language differs from profile",
                field="language", registered=language, repository=data["language"])
    if ("language_version" in data
            and data["language_version"] != language_version):
        _reject("PROFILE_MISMATCH",
                "go rules language_version differs from profile",
                field="language_version", registered=language_version,
                repository=data["language_version"])
    return profile_id, revision


def _validate_type_entry(name, entry, field):
    if (not isinstance(name, str) or not isinstance(entry, Mapping)
            or not isinstance(entry.get("domain"), str)
            or not entry.get("domain")):
        _reject("INVALID_FIELD", "go type entry is malformed",
                field=field, type_name=name)
    nullable = entry.get("nullable", False)
    if type(nullable) is not bool:
        _reject("INVALID_FIELD", "go type nullable must be boolean",
                field=field, type_name=name)
    traits = entry.get("traits", ())
    if (isinstance(traits, str) or not isinstance(traits, (list, tuple))
            or any(not isinstance(item, str) or not item for item in traits)
            or len(set(traits)) != len(traits)):
        _reject("INVALID_FIELD",
                "go type traits must be distinct nonempty text",
                field=field, type_name=name)


def _validate_go_rule_tables(data):
    types = data.get("types")
    if not isinstance(types, Mapping) or not types:
        _reject("GO_TYPE_TABLE_MISSING", "go type table is missing or empty",
                field="go_rules.types")
    for name, entry in types.items():
        _validate_type_entry(name, entry, "go_rules.types")
    semantics = data.get("semantics")
    if not isinstance(semantics, Mapping) or not semantics:
        _reject("GO_RULE_TABLE_MISSING",
                "go semantic rule table is missing or empty",
                field="go_rules.semantics")
    for rule in ("GO1_map_lookup", "GO2_slice_writeback", "GO3_typed_nil",
                 "GO4_defer_first_error", "GO5_deterministic_order",
                 "GO6_build_tags"):
        if rule not in semantics:
            _reject("GO_RULE_UNKNOWN", "required go semantic rule missing",
                    field="go_rules.semantics", rule=rule)
    if not isinstance(data.get("toolchain"), Mapping):
        _reject("MISSING_FIELD", "go toolchain rules missing",
                location="go_rules", missing=["toolchain"])


def load_go_rules(rules_path=None, *, max_rules_bytes=None,
                  max_rules_depth=None):
    """Read and validate the Go profile rules without executing repository code."""
    data, _ = _read_go_rules(
        rules_path, max_rules_bytes=max_rules_bytes,
        max_rules_depth=max_rules_depth)
    _rules_identity(data)
    _validate_go_rule_tables(data)
    return data


def go_profile_description(*, rules_path=None, language=LANGUAGE,
                           language_version=LANGUAGE_VERSION,
                           capabilities=CAPABILITIES, max_rules_bytes=None,
                           max_rules_depth=None):
    """Construct the Go ProfileDescription from rules contents (no fallback)."""
    data, rules_digest = _read_go_rules(
        rules_path, max_rules_bytes=max_rules_bytes,
        max_rules_depth=max_rules_depth)
    profile_id, revision = _rules_identity(
        data, language=language, language_version=language_version)
    _validate_go_rule_tables(data)
    for field, value in (("language", language),
                         ("language_version", language_version)):
        if (not isinstance(value, str) or not value.strip()
                or value != value.strip()):
            _reject("INVALID_FIELD", "expected nonempty, unpadded text",
                    field="profile." + field)
    if isinstance(capabilities, str) or not isinstance(capabilities, (tuple, list)):
        _reject("INVALID_PROFILE",
                "capabilities must be a sequence of identifiers",
                field="profile.capabilities")
    caps = tuple(capabilities)
    if (not caps
            or any(not isinstance(item, str) or not _ID.fullmatch(item)
                   for item in caps)
            or len(set(caps)) != len(caps)):
        _reject("INVALID_PROFILE",
                "capabilities must be distinct inert identifiers",
                field="profile.capabilities")
    return ProfileDescription(
        profile_id=profile_id,
        revision=revision,
        language=language,
        language_version=language_version,
        rules_digest=rules_digest,
        adapter=ADAPTER_ID,
        capabilities=caps,
    )


def register_go_profile(registry, *, rules_path=None, language=LANGUAGE,
                        language_version=LANGUAGE_VERSION,
                        capabilities=CAPABILITIES, max_rules_bytes=None,
                        max_rules_depth=None):
    """Explicitly register the Go ProfileDescription in ``registry``."""
    if not isinstance(registry, Registry):
        _reject("INVALID_FIELD", "expected a Profile Registry", field="registry")
    description = go_profile_description(
        rules_path=rules_path, language=language,
        language_version=language_version, capabilities=capabilities,
        max_rules_bytes=max_rules_bytes, max_rules_depth=max_rules_depth)
    registry.register(description)
    return description


def build_go_snapshot(trusted_snapshot):
    """Validate a trusted snapshot and copy only the Registry.select fields."""
    if not isinstance(trusted_snapshot, Mapping):
        _reject("INVALID_FIELD", "trusted snapshot must be a mapping",
                field="trusted_snapshot")
    _no_executable_config(trusted_snapshot, "trusted_snapshot")
    missing = [field for field in _SNAPSHOT_FIELDS
               if field not in trusted_snapshot
               or trusted_snapshot[field] is None
               or trusted_snapshot[field] == ""]
    if missing:
        _reject("MISSING_FIELD", "required trusted snapshot field missing",
                location="trusted_snapshot", missing=missing)
    for field in ("repo", "commit"):
        value = trusted_snapshot[field]
        if (not isinstance(value, str) or not value.strip()
                or value != value.strip()):
            _reject("INVALID_FIELD", "expected nonempty, unpadded text",
                    field="trusted_snapshot." + field)
    for field in ("blobs", "build_targets"):
        if not isinstance(trusted_snapshot[field], Mapping):
            _reject("INVALID_FIELD", "expected mapping",
                    field="trusted_snapshot." + field)
    blobs = dict(trusted_snapshot["blobs"])
    build_targets = {}
    for name, row in trusted_snapshot["build_targets"].items():
        build_targets[name] = dict(row) if isinstance(row, Mapping) else row
    return {
        "repo": trusted_snapshot["repo"],
        "commit": trusted_snapshot["commit"],
        "blobs": blobs,
        "build_targets": build_targets,
    }


def validate_go_build_target(row):
    """Reject missing/unlocked Go build facts; never fill defaults."""
    if not isinstance(row, Mapping):
        _reject("INVALID_FIELD", "go build target must be a mapping",
                field="go_build_target")
    required = ("goos", "goarch", "build_tags", "cgo_enabled",
                "replace_locked", "toolchain_version")
    missing = [name for name in required
               if name not in row or row[name] is None]
    if missing:
        _reject("MISSING_FIELD",
                "go build target is missing locked target facts",
                location="go_build_target", missing=missing)
    for field in ("goos", "goarch", "toolchain_version"):
        value = row[field]
        if (not isinstance(value, str) or not value.strip()
                or value != value.strip()):
            _reject("INVALID_FIELD", "expected nonempty, unpadded text",
                    field="go_build_target." + field)
    tags = row["build_tags"]
    if isinstance(tags, str) or not isinstance(tags, (list, tuple)):
        _reject("INVALID_FIELD",
                "build_tags must be a sequence of tag names",
                field="go_build_target.build_tags")
    cleaned_tags = []
    for tag in tags:
        if (not isinstance(tag, str) or not tag.strip()
                or tag != tag.strip()):
            _reject("INVALID_FIELD",
                    "build tag must be nonempty, unpadded text",
                    field="go_build_target.build_tags")
        cleaned_tags.append(tag)
    if len(set(cleaned_tags)) != len(cleaned_tags):
        _reject("INVALID_FIELD", "build_tags must be distinct",
                field="go_build_target.build_tags")
    cgo = row["cgo_enabled"]
    if type(cgo) is not bool:
        _reject("INVALID_FIELD", "cgo_enabled must be boolean",
                field="go_build_target.cgo_enabled")
    if cgo:
        _reject("GO_CGO_UNSUPPORTED", "CGO is outside the Go 1.26 profile",
                field="go_build_target.cgo_enabled")
    replace_locked = row["replace_locked"]
    if type(replace_locked) is not bool:
        _reject("INVALID_FIELD", "replace_locked must be boolean",
                field="go_build_target.replace_locked")
    if not replace_locked:
        _reject("GO_UNLOCKED_REPLACE",
                "unlocked replace directives are rejected",
                field="go_build_target.replace_locked")
    language_version = row.get("language_version", LANGUAGE_VERSION)
    if (not isinstance(language_version, str)
            or not _LANG_VERSION.fullmatch(language_version)):
        _reject("INVALID_FIELD", "language_version must be major.minor",
                field="go_build_target.language_version")
    toolchain = row["toolchain_version"]
    prefix = "go" + language_version
    if (not toolchain.startswith(prefix)
            or (len(toolchain) > len(prefix)
                and toolchain[len(prefix)].isdigit())):
        _reject("GO_TOOLCHAIN_MISMATCH",
                "toolchain version does not lock to the profile language version",
                expected_prefix=prefix, actual=toolchain)
    return {
        "goos": row["goos"],
        "goarch": row["goarch"],
        "build_tags": list(cleaned_tags),
        "cgo_enabled": False,
        "replace_locked": True,
        "toolchain_version": toolchain,
        "language_version": language_version,
    }


def select_go(registry, trusted_snapshot, target_path, build_target=None,
              requested_language=None):
    """Select a Go binding; never falls back to Python or another profile."""
    if not isinstance(registry, Registry):
        _reject("INVALID_FIELD", "expected a Profile Registry", field="registry")
    snapshot = build_go_snapshot(trusted_snapshot)
    effective_language = LANGUAGE if requested_language is None else requested_language
    selection = registry.select(snapshot, target_path, build_target,
                                effective_language)
    if selection.language != LANGUAGE:
        _reject("LANGUAGE_CONFLICT",
                "Go selector never returns a non-Go selection",
                requested_language=LANGUAGE,
                repository_language=selection.language,
                evidence_refs=list(selection.evidence_refs))
    validate_go_build_target(snapshot["build_targets"][selection.build_target])
    return selection


def _validated_rules(rules_path=None, *, max_rules_bytes=None,
                     max_rules_depth=None):
    data, _ = _read_go_rules(
        rules_path, max_rules_bytes=max_rules_bytes,
        max_rules_depth=max_rules_depth)
    _rules_identity(data)
    _validate_go_rule_tables(data)
    return data


def describe_go_type(type_name, *, rules_path=None, rules=None,
                     max_rules_bytes=None, max_rules_depth=None):
    """Describe one explicit Go type; unknown names fail, never fall back."""
    if (not isinstance(type_name, str) or not type_name.strip()
            or type_name != type_name.strip()):
        _reject("INVALID_FIELD", "type_name must be nonempty, unpadded text",
                field="type_name")
    if rules is None:
        data = _validated_rules(
            rules_path, max_rules_bytes=max_rules_bytes,
            max_rules_depth=max_rules_depth)
    else:
        data = rules
        depth_limit = _positive_limit(
            max_rules_depth, DEFAULT_MAX_RULES_DEPTH, "max_rules_depth")
        _validate_json_depth(data, depth_limit)
    if not isinstance(data, Mapping):
        _reject("INVALID_FIELD", "go rules must be a mapping", field="go_rules")
    table = data.get("types")
    if not isinstance(table, Mapping) or not table:
        _reject("GO_TYPE_TABLE_MISSING", "go type table is missing or empty",
                field="go_rules.types")
    entry = table.get(type_name)
    if not isinstance(entry, Mapping):
        _reject("GO_TYPE_UNKNOWN",
                "go type is not present in the explicit type table",
                type_name=type_name)
    _validate_type_entry(type_name, entry, "go_rules.types")
    return {
        "type": type_name,
        "domain": entry["domain"],
        "match": "strict",
        "nullable": entry.get("nullable", False),
        "traits": list(entry.get("traits", ())),
    }


def _semantic_result(status, code, reason, **details):
    result = {"status": status, "code": code, "reason": reason}
    result.update(details)
    return result


def _fact_problem(facts, bool_names=(), text_names=(), int_names=()):
    missing = [name for name, value in facts.items() if value is None]
    if missing:
        return _semantic_result(
            "UNKNOWN", "GO_FACT_MISSING", "required Go facts are missing",
            missing=missing)
    invalid = [name for name in bool_names if type(facts[name]) is not bool]
    invalid += [name for name in text_names
                if not isinstance(facts[name], str) or not facts[name]]
    invalid += [name for name in int_names
                if type(facts[name]) is not int]
    if invalid:
        return _semantic_result(
            "UNKNOWN", "GO_FACT_INVALID", "Go facts have invalid types",
            invalid=invalid)
    return None


def check_go_map_lookup(*, has_comma_ok=None,
                        uses_zero_value_for_existence=None):
    """GO1: comma-ok distinguishes missing key from a stored zero value."""
    facts = {"has_comma_ok": has_comma_ok,
             "uses_zero_value_for_existence": uses_zero_value_for_existence}
    problem = _fact_problem(facts, bool_names=tuple(facts))
    if problem:
        problem["rule"] = "GO1_map_lookup"
        return problem
    if uses_zero_value_for_existence:
        return _semantic_result(
            "REJECT", "GO1_ZERO_VALUE_EXISTENCE",
            "zero value must not be used to decide map key existence",
            rule="GO1_map_lookup")
    if not has_comma_ok:
        return _semantic_result(
            "REJECT", "GO1_COMMA_OK_MISSING",
            "map key presence requires the comma-ok form",
            rule="GO1_map_lookup")
    return _semantic_result(
        "PASS", "GO1_OK",
        "comma-ok keeps missing and stored-zero results distinct",
        rule="GO1_map_lookup")


def check_go_slice_writeback(*, preserves_backing_alias=None,
                             capacity_considered=None,
                             returns_length_separately=None):
    """GO2: slice copies a descriptor; backing sharing depends on capacity."""
    facts = {"preserves_backing_alias": preserves_backing_alias,
             "capacity_considered": capacity_considered,
             "returns_length_separately": returns_length_separately}
    problem = _fact_problem(facts, bool_names=tuple(facts))
    if problem:
        problem["rule"] = "GO2_slice_writeback"
        return problem
    if not preserves_backing_alias:
        return _semantic_result(
            "REJECT", "GO2_SLICE_ALIAS_LOST",
            "new slice drops the required backing-array alias",
            rule="GO2_slice_writeback")
    if not capacity_considered:
        return _semantic_result(
            "REJECT", "GO2_CAPACITY_UNCHECKED",
            "slice writeback must state the capacity cases",
            rule="GO2_slice_writeback")
    if not returns_length_separately:
        return _semantic_result(
            "REJECT", "GO2_LENGTH_SHARING_CONFLATED",
            "returned length and shared backing effect must stay separate",
            rule="GO2_slice_writeback")
    return _semantic_result(
        "PASS", "GO2_OK",
        "slice alias, capacity and returned length are checked separately",
        rule="GO2_slice_writeback")


def check_go_typed_nil(*, has_dynamic_type_evidence=None,
                       collapses_typed_nil_to_nil_interface=None):
    """GO3: an interface holding a typed nil is not a nil interface."""
    facts = {"has_dynamic_type_evidence": has_dynamic_type_evidence,
             "collapses_typed_nil_to_nil_interface":
                 collapses_typed_nil_to_nil_interface}
    problem = _fact_problem(facts, bool_names=tuple(facts))
    if problem:
        problem["rule"] = "GO3_typed_nil"
        return problem
    if collapses_typed_nil_to_nil_interface:
        return _semantic_result(
            "REJECT", "GO3_TYPED_NIL_COLLAPSED",
            "underlying nil pointer must not be collapsed to a nil interface",
            rule="GO3_typed_nil")
    if not has_dynamic_type_evidence:
        return _semantic_result(
            "UNKNOWN", "GO3_DYNAMIC_TYPE_UNVERIFIED",
            "dynamic type evidence is required to interpret a typed nil",
            rule="GO3_typed_nil")
    return _semantic_result(
        "PASS", "GO3_OK",
        "typed nil interface and dynamic type are kept distinct",
        rule="GO3_typed_nil")


def check_go_defer_first_error(*, defer_order=None,
                               args_at_registration=None,
                               first_error_prefix=None, close_count=None):
    """GO4: defers run LIFO with registered args; first error keeps prefix."""
    facts = {"defer_order": defer_order,
             "args_at_registration": args_at_registration,
             "first_error_prefix": first_error_prefix,
             "close_count": close_count}
    problem = _fact_problem(
        facts, bool_names=("args_at_registration", "first_error_prefix"),
        text_names=("defer_order",), int_names=("close_count",))
    if problem:
        problem["rule"] = "GO4_defer_first_error"
        return problem
    if defer_order != "LIFO":
        return _semantic_result(
            "REJECT", "GO4_DEFER_ORDER",
            "deferred calls execute last-in-first-out at function return",
            rule="GO4_defer_first_error")
    if not args_at_registration:
        return _semantic_result(
            "REJECT", "GO4_DEFER_ARGS",
            "defer evaluates arguments when the defer statement registers",
            rule="GO4_defer_first_error")
    if not first_error_prefix:
        return _semantic_result(
            "REJECT", "GO4_ERROR_PREFIX",
            "first error must be preserved while completed writes remain",
            rule="GO4_defer_first_error")
    if close_count != 1:
        return _semantic_result(
            "REJECT", "GO4_CLOSE_COUNT",
            "cleanup must close exactly once",
            rule="GO4_defer_first_error", actual=close_count)
    return _semantic_result(
        "PASS", "GO4_OK",
        "defer order, registered args, first error and close count match",
        rule="GO4_defer_first_error")


def check_go_deterministic_order(*, requires_deterministic_order=None,
                                 relies_on_map_iteration=None,
                                 explicit_sort=None,
                                 tested_multiple_insertion_orders=None):
    """GO5: Go map iteration order is unspecified; sorting must be explicit."""
    facts = {"requires_deterministic_order": requires_deterministic_order,
             "relies_on_map_iteration": relies_on_map_iteration,
             "explicit_sort": explicit_sort,
             "tested_multiple_insertion_orders":
                 tested_multiple_insertion_orders}
    problem = _fact_problem(facts, bool_names=tuple(facts))
    if problem:
        problem["rule"] = "GO5_deterministic_order"
        return problem
    if relies_on_map_iteration:
        return _semantic_result(
            "REJECT", "GO5_MAP_ORDER_ASSUMED",
            "map traversal order is unspecified and cannot justify ordering",
            rule="GO5_deterministic_order")
    if not requires_deterministic_order:
        return _semantic_result(
            "PASS", "GO5_NO_ORDER_OBLIGATION",
            "task states no deterministic output order obligation",
            rule="GO5_deterministic_order")
    if not explicit_sort:
        return _semantic_result(
            "REJECT", "GO5_SORT_REQUIRED",
            "deterministic output requires an explicit sort step",
            rule="GO5_deterministic_order")
    if not tested_multiple_insertion_orders:
        return _semantic_result(
            "UNKNOWN", "GO5_INSERTION_ORDERS_UNVERIFIED",
            "one insertion order cannot establish deterministic behavior",
            rule="GO5_deterministic_order")
    return _semantic_result(
        "PASS", "GO5_OK",
        "explicit sorting is verified across multiple insertion orders",
        rule="GO5_deterministic_order")


def check_go_build_tags(*, bound_tags=None, target_tags=None,
                        hardcoded_platform_value=None):
    """GO6: build tags must match the locked target; never hardcode a variant."""
    facts = {"bound_tags": bound_tags, "target_tags": target_tags,
             "hardcoded_platform_value": hardcoded_platform_value}
    missing = [name for name, value in facts.items() if value is None]
    if missing:
        return _semantic_result(
            "UNKNOWN", "GO_FACT_MISSING", "required Go facts are missing",
            rule="GO6_build_tags", missing=missing)
    if type(hardcoded_platform_value) is not bool:
        return _semantic_result(
            "UNKNOWN", "GO_FACT_INVALID",
            "hardcoded_platform_value must be boolean",
            rule="GO6_build_tags")
    for name in ("bound_tags", "target_tags"):
        value = facts[name]
        if (isinstance(value, str) or not isinstance(value, (list, tuple))
                or any(not isinstance(item, str) or not item
                       for item in value)):
            return _semantic_result(
                "UNKNOWN", "GO_FACT_INVALID",
                "build tags must be sequences of nonempty text",
                rule="GO6_build_tags", field=name)
    if hardcoded_platform_value:
        return _semantic_result(
            "REJECT", "GO6_PLATFORM_BYPASS",
            "hardcoded platform value bypasses the selected build target",
            rule="GO6_build_tags")
    if sorted(bound_tags) != sorted(target_tags):
        return _semantic_result(
            "REJECT", "GO6_TAG_MISMATCH",
            "bound build tags differ from the locked target tags",
            rule="GO6_build_tags", bound=sorted(bound_tags),
            target=sorted(target_tags))
    return _semantic_result(
        "PASS", "GO6_OK",
        "build tags match the locked target and no variant is hardcoded",
        rule="GO6_build_tags")


_GO_CHECKERS = {
    "GO1_map_lookup": check_go_map_lookup,
    "GO2_slice_writeback": check_go_slice_writeback,
    "GO3_typed_nil": check_go_typed_nil,
    "GO4_defer_first_error": check_go_defer_first_error,
    "GO5_deterministic_order": check_go_deterministic_order,
    "GO6_build_tags": check_go_build_tags,
}


def evaluate_go_semantics(facts, *, rules=None, rules_path=None,
                          max_rules_bytes=None, max_rules_depth=None):
    """Evaluate explicit Go facts; missing facts or unknown rules never pass."""
    if not isinstance(facts, Mapping):
        _reject("INVALID_FIELD", "go semantic facts must be a mapping",
                field="facts")
    table = _validated_rules(
        rules_path, max_rules_bytes=max_rules_bytes,
        max_rules_depth=max_rules_depth)["semantics"]
    if rules is None:
        selected = list(table)
    else:
        if (isinstance(rules, str) or not isinstance(rules, (list, tuple))
                or not rules):
            _reject("INVALID_FIELD",
                    "rules must be a nonempty sequence of rule ids",
                    field="rules")
        selected = []
        for name in rules:
            if not isinstance(name, str) or name not in table:
                _reject("GO_RULE_UNKNOWN", "unknown go semantic rule",
                        rule=name)
            if name not in selected:
                selected.append(name)
    for name in facts:
        if not isinstance(name, str) or name not in table:
            _reject("GO_RULE_UNKNOWN", "unknown go semantic fact topic",
                    rule=name)
    results = []
    rejected = None
    unknown = None
    for name in selected:
        required = table[name].get("required_facts")
        if (not isinstance(required, (list, tuple)) or not required
                or any(not isinstance(item, str) for item in required)):
            _reject("INVALID_FIELD",
                    "go semantic rule has malformed required_facts",
                    rule=name)
        if name not in facts:
            result = _semantic_result(
                "UNKNOWN", "GO_FACT_MISSING",
                "rule facts were not supplied", rule=name,
                missing=list(required))
        elif not isinstance(facts[name], Mapping):
            result = _semantic_result(
                "UNKNOWN", "GO_FACT_INVALID",
                "rule facts must be a mapping", rule=name)
        else:
            entry = facts[name]
            missing = [item for item in required
                       if item not in entry or entry[item] is None]
            extra = sorted(str(item) for item in entry
                           if item not in required)
            if missing:
                result = _semantic_result(
                    "UNKNOWN", "GO_FACT_MISSING",
                    "required rule facts are missing", rule=name,
                    missing=missing)
            elif extra:
                result = _semantic_result(
                    "UNKNOWN", "GO_FACT_INVALID",
                    "unexpected rule facts supplied", rule=name, extra=extra)
            else:
                checker = _GO_CHECKERS.get(name)
                if checker is None:
                    _reject("GO_RULE_UNKNOWN",
                            "no checker for go semantic rule", rule=name)
                result = checker(**{key: entry[key] for key in required})
        results.append(result)
        if result["status"] == "REJECT" and rejected is None:
            rejected = result
        elif result["status"] == "UNKNOWN" and unknown is None:
            unknown = result
    unchecked = [name for name in table if name not in selected]
    if rejected is not None:
        return {"status": "REJECT", "code": rejected["code"],
                "reason": rejected["reason"], "rule": rejected.get("rule"),
                "results": results, "checked": selected,
                "unchecked": unchecked}
    if unknown is not None:
        return {"status": "UNKNOWN", "code": unknown["code"],
                "reason": unknown["reason"], "rule": unknown.get("rule"),
                "results": results, "checked": selected,
                "unchecked": unchecked}
    return {"status": "PASS", "code": "GO_SEMANTICS_OK",
            "reason": "all selected Go semantic checks passed",
            "results": results, "checked": selected,
            "unchecked": unchecked}


@dataclass(frozen=True)
class GoToolchainStatus:
    status: str
    available: bool
    verified: bool
    code: str
    reason: str
    expected_version: str
    actual_version: str | None
    binary: str | None

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class GoVerification:
    status: str
    passed: bool
    code: str
    reason: str
    package: str
    test_name: str
    toolchain: GoToolchainStatus
    command: tuple[str, ...]
    event_count: int

    def to_dict(self):
        result = asdict(self)
        result["command"] = list(self.command)
        return result


def _search_dirs(env_path=None):
    """Ordered search directories: explicit env_path, else PATH + Go fallbacks."""
    if env_path is not None:
        if not isinstance(env_path, str):
            _reject("INVALID_FIELD", "env_path must be text", field="env_path")
        raw_parts = env_path.split(os.pathsep)
    else:
        raw_parts = []
        current = os.environ.get("PATH", "")
        if current:
            raw_parts.extend(current.split(os.pathsep))
        try:
            raw_parts.append(str(Path.home() / ".local" / "go" / "bin"))
        except (KeyError, RuntimeError):
            pass
        goroot = os.environ.get("GOROOT", "")
        if goroot:
            raw_parts.append(str(Path(goroot) / "bin"))
        if os.defpath:
            raw_parts.extend(os.defpath.split(os.pathsep))
        extra = os.environ.get("GO_TOOLCHAIN_PATH", "")
        if extra:
            raw_parts.extend(extra.split(os.pathsep))
    ordered = []
    seen = set()
    for part in raw_parts:
        if not part:
            continue
        key = os.path.normcase(os.path.normpath(part))
        if key in seen:
            continue
        seen.add(key)
        ordered.append(part)
    return ordered


def _search_path(env_path=None):
    """Build a search PATH from explicit input or host defaults (no cwd)."""
    return os.pathsep.join(_search_dirs(env_path))


def _tool_env(extra=None, *, env_path=None):
    env = {"GOENV": "off", "GOTOOLCHAIN": "local",
           "GOPROXY": "off", "GOSUMDB": "off"}
    path_parts = []
    if env_path is not None:
        path_parts.extend(_search_path(env_path).split(os.pathsep))
    default_path = _search_path(None)
    if default_path:
        path_parts.extend(default_path.split(os.pathsep))
    path_value = os.pathsep.join(
        dict.fromkeys(part for part in path_parts if part))
    if path_value:
        env["PATH"] = path_value
    for key in ("SYSTEMROOT", "WINDIR"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    if extra:
        env.update({key: str(value) for key, value in extra.items()})
    return env


def _go_binary_candidates(go_binary, *, env_path=None):
    search_path = _search_path(env_path)
    if go_binary is not None:
        if (not isinstance(go_binary, str) or not go_binary.strip()
                or go_binary != go_binary.strip()):
            _reject("INVALID_FIELD",
                    "go_binary must be nonempty, unpadded text",
                    field="go_binary")
        resolved = shutil.which(go_binary, path=search_path)
        if resolved is None and Path(go_binary).is_file():
            resolved = go_binary
        return [resolved] if resolved is not None else []
    candidates = []
    seen = set()
    for directory in _search_dirs(env_path):
        resolved = shutil.which("go", path=directory)
        if resolved is None:
            continue
        key = os.path.normcase(os.path.abspath(resolved))
        if key in seen:
            continue
        seen.add(key)
        candidates.append(resolved)
    return candidates


def _resolve_go_binary(go_binary, *, env_path=None):
    candidates = _go_binary_candidates(go_binary, env_path=env_path)
    return candidates[0] if candidates else None


def _require_positive_finite_timeout(timeout):
    if (type(timeout) not in (int, float) or not math.isfinite(timeout)
            or timeout <= 0):
        _reject("INVALID_FIELD",
                "timeout must be a positive finite number", field="timeout")


def probe_go_toolchain(expected_version, *, go_binary=None, env_path=None,
                       timeout=DEFAULT_TOOLCHAIN_TIMEOUT):
    """Probe the pinned Go toolchain across PATH, ~/.local/go/bin and fallbacks.

    Candidates are tried in order and the first exact version match wins.  If
    none match, a recorded mismatch or execution error degrades to UNKNOWN.
    """
    if (not isinstance(expected_version, str) or not expected_version.strip()
            or expected_version != expected_version.strip()):
        _reject("INVALID_FIELD",
                "expected_version must be nonempty, unpadded text",
                field="expected_version")
    _require_positive_finite_timeout(timeout)
    attempted = go_binary if go_binary is not None else "go"
    searched = _search_path(env_path)
    basis = (f"go_binary={go_binary!r}" if go_binary is not None
             else f"PATH={searched or '<empty>'}")
    candidates = _go_binary_candidates(go_binary, env_path=env_path)
    if not candidates:
        return GoToolchainStatus(
            status="UNKNOWN", available=False, verified=False,
            code="GO_TOOLCHAIN_MISSING",
            reason=(f"go toolchain not found ({attempted}; searched {basis}); "
                    "no compile or test was run"),
            expected_version=expected_version, actual_version=None,
            binary=None)
    first_mismatch = None
    first_error = None
    for resolved in candidates:
        try:
            completed = subprocess.run(
                [resolved, "version"], capture_output=True, text=True,
                timeout=timeout, env=_tool_env(env_path=env_path), check=False)
        except subprocess.TimeoutExpired:
            if first_error is None:
                first_error = GoToolchainStatus(
                    status="UNKNOWN", available=True, verified=False,
                    code="GO_TOOLCHAIN_TIMEOUT",
                    reason=f"go version timed out after {timeout}s",
                    expected_version=expected_version, actual_version=None,
                    binary=resolved)
            continue
        except OSError as exc:
            if first_error is None:
                first_error = GoToolchainStatus(
                    status="UNKNOWN", available=False, verified=False,
                    code="GO_TOOLCHAIN_UNRUNNABLE",
                    reason=f"go binary could not be executed: {type(exc).__name__}",
                    expected_version=expected_version, actual_version=None,
                    binary=resolved)
            continue
        output = (completed.stdout or "") + "\n" + (completed.stderr or "")
        if completed.returncode != 0:
            if first_error is None:
                first_error = GoToolchainStatus(
                    status="UNKNOWN", available=True, verified=False,
                    code="GO_TOOLCHAIN_UNRUNNABLE",
                    reason=f"go version exited {completed.returncode}",
                    expected_version=expected_version, actual_version=None,
                    binary=resolved)
            continue
        match = _GO_VERSION.search(output)
        if match is None:
            if first_error is None:
                first_error = GoToolchainStatus(
                    status="UNKNOWN", available=True, verified=False,
                    code="GO_TOOLCHAIN_UNREADABLE",
                    reason="could not parse go version output",
                    expected_version=expected_version, actual_version=None,
                    binary=resolved)
            continue
        actual = match.group(1)
        if actual != expected_version:
            if first_mismatch is None:
                first_mismatch = GoToolchainStatus(
                    status="UNKNOWN", available=True, verified=False,
                    code="GO_TOOLCHAIN_VERSION_MISMATCH",
                    reason=(f"expected {expected_version}, got {actual}; "
                            "refusing to compile or test"),
                    expected_version=expected_version, actual_version=actual,
                    binary=resolved)
            continue
        return GoToolchainStatus(
            status="READY", available=True, verified=True,
            code="GO_TOOLCHAIN_READY",
            reason="exact toolchain version match",
            expected_version=expected_version, actual_version=actual,
            binary=resolved)
    if first_mismatch is not None:
        return first_mismatch
    if first_error is not None:
        return first_error
    return GoToolchainStatus(
        status="UNKNOWN", available=False, verified=False,
        code="GO_TOOLCHAIN_MISSING",
        reason=(f"go toolchain not found ({attempted}; searched {basis}); "
                "no compile or test was run"),
        expected_version=expected_version, actual_version=None,
        binary=None)

def _positive_limit(value, default, field):
    if value is None:
        return default
    if type(value) is not int or value <= 0:
        _reject("INVALID_FIELD",
                "limit must be a positive integer", field=field)
    return value


def _validate_go_sources(files, *, max_source_bytes=None,
                         max_total_source_bytes=None,
                         max_source_files=None, max_filename_bytes=None):
    if not isinstance(files, Mapping) or not files:
        _reject("INVALID_FIELD", "files must be a non-empty mapping",
                field="files")
    per_file = _positive_limit(
        max_source_bytes, DEFAULT_MAX_SOURCE_BYTES, "max_source_bytes")
    total_limit = _positive_limit(
        max_total_source_bytes, DEFAULT_MAX_TOTAL_SOURCE_BYTES,
        "max_total_source_bytes")
    file_limit = _positive_limit(
        max_source_files, DEFAULT_MAX_SOURCE_FILES, "max_source_files")
    name_limit = _positive_limit(
        max_filename_bytes, DEFAULT_MAX_FILENAME_BYTES,
        "max_filename_bytes")
    if len(files) > file_limit:
        _reject("INVALID_FIELD", "too many Go source files",
                field="files", limit=file_limit, actual=len(files))
    normalized = {}
    total = 0
    for name, content in files.items():
        if (not isinstance(name, str) or not _GO_FILE.fullmatch(name)
                or len(name.encode("utf-8")) > name_limit):
            _reject("INVALID_FIELD",
                    "Go source filename must be a compiled root-level .go file",
                    field="files", filename=name, limit=name_limit)
        if not isinstance(content, str):
            _reject("INVALID_FIELD", "Go source content must be text",
                    field="files", filename=name)
        if "\x00" in content:
            _reject("INVALID_FIELD", "Go source contains NUL bytes",
                    field="files", filename=name)
        if not content.strip():
            _reject("INVALID_FIELD", "Go source content must be nonempty",
                    field="files", filename=name)
        try:
            encoded = content.encode("utf-8")
        except UnicodeEncodeError:
            _reject("INVALID_FIELD", "Go source is not valid UTF-8 text",
                    field="files", filename=name)
        if len(encoded) > per_file:
            _reject("INVALID_FIELD",
                    "Go source exceeds the per-file byte limit",
                    field="files", filename=name, limit=per_file,
                    actual=len(encoded))
        total += len(encoded)
        if total > total_limit:
            _reject("INVALID_FIELD", "Go sources exceed the total byte limit",
                    field="files", limit=total_limit, actual=total)
        normalized[name] = content
    return normalized


def _declared_go_package(source):
    index = 0
    length = len(source)
    while index < length:
        char = source[index]
        if char.isspace():
            index += 1
        elif source.startswith("//", index):
            newline = source.find("\n", index)
            if newline == -1:
                return None
            index = newline + 1
        elif source.startswith("/*", index):
            close = source.find("*/", index + 2)
            if close == -1:
                return None
            index = close + 2
        else:
            break
    match = re.match(r"package\s+([A-Za-z_][A-Za-z0-9_]*)", source[index:])
    return match.group(1) if match else None


def verify_go_package(files, *, package, test_name, build_facts,
                      go_binary=None, env_path=None,
                      timeout=DEFAULT_TEST_TIMEOUT,
                      max_source_bytes=None,
                      max_total_source_bytes=None,
                      max_source_files=None,
                      max_filename_bytes=None):
    """Run offline go test only with the exact pinned toolchain; never fake pass."""
    if not isinstance(package, str) or not _PACKAGE_NAME.fullmatch(package):
        _reject("INVALID_FIELD", "package must be a Go identifier",
                field="package")
    if not isinstance(test_name, str) or not _TEST_NAME.fullmatch(test_name):
        _reject("INVALID_FIELD", "test_name must be a Go Test identifier",
                field="test_name")
    _require_positive_finite_timeout(timeout)
    facts = validate_go_build_target(build_facts)
    sources = _validate_go_sources(
        files, max_source_bytes=max_source_bytes,
        max_total_source_bytes=max_total_source_bytes,
        max_source_files=max_source_files,
        max_filename_bytes=max_filename_bytes)
    for name, content in sources.items():
        declared = _declared_go_package(content)
        if declared is None:
            continue
        allowed = {package}
        if name.endswith("_test.go"):
            allowed.add(package + "_test")
        if declared not in allowed:
            _reject("GO_PACKAGE_MISMATCH",
                    "Go source package differs from the verified package",
                    field="files", filename=name, expected=package,
                    declared=declared)
    toolchain = probe_go_toolchain(
        facts["toolchain_version"], go_binary=go_binary,
        env_path=env_path)
    if not toolchain.verified:
        return GoVerification(
            status="UNKNOWN", passed=False, code=toolchain.code,
            reason=f"{toolchain.reason}; no compile or test was run",
            package=package, test_name=test_name, toolchain=toolchain,
            command=(), event_count=0)
    with tempfile.TemporaryDirectory(prefix="p1-go-") as tmp:
        root = Path(tmp)
        for subdir in (".gocache", "gopath", ".modcache", "home"):
            (root / subdir).mkdir()
        (root / "go.mod").write_text(
            f"module p1goverify\n\ngo {facts['language_version']}\n",
            encoding="utf-8")
        for name, content in sources.items():
            (root / name).write_text(content, encoding="utf-8")
        command = [toolchain.binary, "test", "-json", "-count=1",
                   "-run", f"^{test_name}$"]
        if facts["build_tags"]:
            command += ["-tags", ",".join(facts["build_tags"])]
        command.append(".")
        env = _tool_env({
            "GOOS": facts["goos"],
            "GOARCH": facts["goarch"],
            "CGO_ENABLED": "0",
            "GOCACHE": str(root / ".gocache"),
            "GOPATH": str(root / "gopath"),
            "GOMODCACHE": str(root / ".modcache"),
            "HOME": str(root / "home"),
        }, env_path=env_path)
        try:
            completed = subprocess.run(
                command, cwd=tmp, capture_output=True, text=True,
                timeout=timeout, env=env, check=False)
        except subprocess.TimeoutExpired:
            return GoVerification(
                status="UNKNOWN", passed=False, code="GO_TEST_TIMEOUT",
                reason=f"go test timed out after {timeout}s",
                package=package, test_name=test_name, toolchain=toolchain,
                command=tuple(command), event_count=0)
        except OSError as exc:
            return GoVerification(
                status="UNKNOWN", passed=False, code="GO_TEST_UNRUNNABLE",
                reason=f"go test could not start: {type(exc).__name__}",
                package=package, test_name=test_name, toolchain=toolchain,
                command=tuple(command), event_count=0)
    events = []
    for line in (completed.stdout or "").splitlines():
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(event, dict):
            events.append(event)
    test_pass = any(
        event.get("Action") == "pass" and event.get("Test") == test_name
        for event in events)
    build_fail = any(
        event.get("Action") == "build-fail" or event.get("FailedBuild")
        for event in events)
    if completed.returncode != 0:
        output = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
        code = ("GO_COMPILE_FAILED"
                if build_fail or "build failed" in output
                or "cannot find package" in output else "GO_TEST_FAILED")
        return GoVerification(
            status="FAIL", passed=False, code=code,
            reason=(f"go test exited {completed.returncode}: "
                    f"{output[-400:]}"),
            package=package, test_name=test_name, toolchain=toolchain,
            command=tuple(command), event_count=len(events))
    if not test_pass:
        return GoVerification(
            status="UNKNOWN", passed=False,
            code="GO_TEST_RESULT_UNVERIFIED",
            reason=(f"go test exited 0 without an explicit pass event for "
                    f"{test_name}; not reported as passed"),
            package=package, test_name=test_name, toolchain=toolchain,
            command=tuple(command), event_count=len(events))
    return GoVerification(
        status="PASS", passed=True, code="GO_TEST_PASSED",
        reason=f"explicit go test pass event observed for {test_name}",
        package=package, test_name=test_name, toolchain=toolchain,
        command=tuple(command), event_count=len(events))


def _require_go_selection(selection):
    if not isinstance(selection, Selection):
        _reject("INVALID_SELECTION", "expected a Selection object",
                actual_type=type(selection).__name__)
    if selection.language != LANGUAGE:
        _reject("PROFILE_MISMATCH",
                "Go row binding requires a Go Selection",
                field="language", expected=LANGUAGE,
                actual=selection.language)


def _go_evidence_from_target(selection, target_row):
    facts = validate_go_build_target(target_row)
    for field in ("profile_id", "revision", "language", "language_version",
                  "build_digest", "rules_digest", "scope_ref", "build_ref",
                  "toolchain_version"):
        expected_value = getattr(selection, field)
        actual_value = target_row.get(field)
        if actual_value != expected_value:
            _reject("GO_BINDING_MISMATCH",
                    "trusted build target differs from selection",
                    field=field, expected=expected_value,
                    actual=actual_value)
    return {
        "selection_digest": selection.selection_digest,
        "goos": facts["goos"],
        "goarch": facts["goarch"],
        "build_tags": list(facts["build_tags"]),
        "cgo_enabled": False,
        "replace_locked": True,
        "toolchain_version": facts["toolchain_version"],
    }


def _validate_go_evidence(evidence, expected, row_index=None):
    if not isinstance(evidence, Mapping):
        details = {"field": GO_EVIDENCE_FIELD, "expected": "mapping",
                   "actual": type(evidence).__name__}
        if row_index is not None:
            details["row_index"] = row_index
        _reject("GO_BINDING_MISMATCH", "go_evidence must be a mapping",
                **details)
    missing = [field for field in GO_EVIDENCE_FIELDS if field not in evidence]
    if missing:
        details = {"location": GO_EVIDENCE_FIELD, "missing": missing}
        if row_index is not None:
            details["row_index"] = row_index
        _reject("MISSING_BINDING",
                "go_evidence is missing required fields", **details)
    extra = sorted(str(key) for key in evidence
                   if key not in GO_EVIDENCE_FIELDS)
    if extra:
        details = {"field": GO_EVIDENCE_FIELD, "extra": extra}
        if row_index is not None:
            details["row_index"] = row_index
        _reject("GO_BINDING_MISMATCH",
                "go_evidence contains unexpected fields", **details)
    mismatches = []
    for field in GO_EVIDENCE_FIELDS:
        want = expected[field]
        got = evidence[field]
        if type(got) is not type(want) or got != want:
            mismatches.append({"field": field, "expected": want,
                               "actual": got})
    if mismatches:
        first = mismatches[0]
        details = {"field": first["field"], "expected": first["expected"],
                   "actual": first["actual"], "mismatches": mismatches}
        if row_index is not None:
            details["row_index"] = row_index
        _reject("GO_BINDING_MISMATCH",
                "go_evidence does not match selection or build target",
                **details)


def _validate_go_evidence_shape(evidence, row_index=None):
    if not isinstance(evidence, Mapping):
        _reject("GO_BINDING_MISMATCH", "go_evidence must be a mapping",
                field=GO_EVIDENCE_FIELD, row_index=row_index,
                actual=type(evidence).__name__)
    missing = [field for field in GO_EVIDENCE_FIELDS if field not in evidence]
    if missing:
        _reject("MISSING_BINDING",
                "go_evidence is missing required fields",
                location=GO_EVIDENCE_FIELD, missing=missing,
                row_index=row_index)
    extra = sorted(str(key) for key in evidence
                   if key not in GO_EVIDENCE_FIELDS)
    if extra:
        _reject("GO_BINDING_MISMATCH",
                "go_evidence contains unexpected fields",
                field=GO_EVIDENCE_FIELD, extra=extra, row_index=row_index)
    digest = evidence["selection_digest"]
    if (not isinstance(digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
        _reject("GO_BINDING_MISMATCH",
                "go_evidence selection_digest must be lowercase SHA-256",
                field="selection_digest", row_index=row_index)
    for field in ("goos", "goarch", "toolchain_version"):
        value = evidence[field]
        if (not isinstance(value, str) or not value.strip()
                or value != value.strip()):
            _reject("GO_BINDING_MISMATCH",
                    "go_evidence text field must be nonempty and unpadded",
                    field=field, row_index=row_index)
    tags = evidence["build_tags"]
    if (not isinstance(tags, list)
            or any(not isinstance(tag, str) or not tag.strip()
                   or tag != tag.strip() for tag in tags)
            or len(set(tags)) != len(tags)):
        _reject("GO_BINDING_MISMATCH",
                "go_evidence build_tags must be a list of distinct tags",
                field="build_tags", row_index=row_index)
    if type(evidence["cgo_enabled"]) is not bool or evidence["cgo_enabled"]:
        _reject("GO_BINDING_MISMATCH",
                "go_evidence cgo_enabled must be false",
                field="cgo_enabled", row_index=row_index)
    if type(evidence["replace_locked"]) is not bool or not evidence["replace_locked"]:
        _reject("GO_BINDING_MISMATCH",
                "go_evidence replace_locked must be true",
                field="replace_locked", row_index=row_index)
    return evidence


def bind_go_row(row, selection, trusted_snapshot):
    """Bind profile_binding plus Go build evidence; never mutates the input row."""
    _require_go_selection(selection)
    if not isinstance(row, Mapping):
        _reject("INVALID_ROW", "row must be a mapping",
                actual_type=type(row).__name__)
    bound = bind_row(row, selection)
    snapshot = build_go_snapshot(trusted_snapshot)
    target = snapshot["build_targets"].get(selection.build_target)
    if not isinstance(target, Mapping):
        _reject("TARGET_NOT_FOUND", "build target is not in trusted snapshot",
                build_target=selection.build_target)
    expected = _go_evidence_from_target(selection, target)
    if GO_EVIDENCE_FIELD in row:
        try:
            _validate_go_evidence(row[GO_EVIDENCE_FIELD], expected)
        except ProfileRegistryError as exc:
            details = {"cause": exc.code}
            details.update(exc.details)
            raise ProfileRegistryError(
                "BINDING_CONFLICT",
                "existing go_evidence conflicts with selection; refusing to overwrite",
                details) from exc
        evidence = dict(row[GO_EVIDENCE_FIELD])
        evidence["build_tags"] = list(evidence["build_tags"])
    else:
        evidence = expected
    bound[GO_EVIDENCE_FIELD] = evidence
    return bound


def validate_go_row_binding(row, selection, trusted_snapshot=None):
    """Validate profile_binding, training_eligible=false, and go_evidence."""
    _require_go_selection(selection)
    validate_row_binding(row, selection)
    if not isinstance(row, Mapping):
        _reject("INVALID_ROW", "row must be a mapping",
                actual_type=type(row).__name__)
    if GO_EVIDENCE_FIELD not in row:
        _reject("MISSING_BINDING", "row has no go_evidence",
                missing=[GO_EVIDENCE_FIELD])
    if trusted_snapshot is None:
        evidence = _validate_go_evidence_shape(row[GO_EVIDENCE_FIELD])
        if evidence["selection_digest"] != selection.selection_digest:
            _reject("GO_BINDING_MISMATCH",
                    "go_evidence selection_digest does not match selection",
                    field="selection_digest",
                    expected=selection.selection_digest,
                    actual=evidence["selection_digest"])
        if evidence["toolchain_version"] != selection.toolchain_version:
            _reject("GO_BINDING_MISMATCH",
                    "go_evidence toolchain_version does not match selection",
                    field="toolchain_version",
                    expected=selection.toolchain_version,
                    actual=evidence["toolchain_version"])
        return None
    snapshot = build_go_snapshot(trusted_snapshot)
    target = snapshot["build_targets"].get(selection.build_target)
    if not isinstance(target, Mapping):
        _reject("TARGET_NOT_FOUND", "build target is not in trusted snapshot",
                build_target=selection.build_target)
    expected = _go_evidence_from_target(selection, target)
    _validate_go_evidence(row[GO_EVIDENCE_FIELD], expected)
    return None


def validate_go_batch(rows, selections=None, trusted_snapshot=None):
    """Batch check: 02b consistency plus Go evidence on every row."""
    validate_batch(rows, selections)
    if not isinstance(rows, (list, tuple)) or not rows:
        _reject("INVALID_BATCH", "batch must contain rows")
    if isinstance(selections, Selection):
        selection_list = [selections] * len(rows)
    elif isinstance(selections, (list, tuple)):
        selection_list = list(selections)
    else:
        selection_list = None
    for index, row in enumerate(rows):
        if selection_list is not None:
            try:
                validate_go_row_binding(
                    row, selection_list[index], trusted_snapshot)
            except ProfileRegistryError as exc:
                details = dict(exc.details)
                details["row_index"] = index
                raise ProfileRegistryError(
                    exc.code, exc.message, details) from exc
        else:
            if not isinstance(row, Mapping):
                _reject("INVALID_ROW", "batch contains a non-mapping row",
                        row_index=index)
            if GO_EVIDENCE_FIELD not in row:
                _reject("MISSING_BINDING", "row has no go_evidence",
                        missing=[GO_EVIDENCE_FIELD], row_index=index)
            _validate_go_evidence_shape(
                row[GO_EVIDENCE_FIELD], row_index=index)
    return None
