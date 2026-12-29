"""Rust language adapter for the P1-02 profile-registry boundary.

This adapter follows the P0-02 ``python`` adapter contract without sharing any
Python profile state.  It reads only explicit rules mappings/files supplied by
the caller and never imports repository modules or executes configuration
callables.  Type resolution is restricted to an explicit Rust edition-2021
type table: a missing table or an unmatched type reference is a hard error,
never a fallback to another language and never a guessed result.

Compiler probing and verification invoke ``rustc``/``cargo`` as fixed argv
subprocesses.  When the compiler is missing, unprobeable, or its version does
not match the expected lock, the result is ``UNKNOWN`` with an explicit reason;
compile or test success is never fabricated.  Every receipt and bound row
carries ``training_eligible=False`` and formal export stays disabled.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Mapping
from pathlib import Path

from ..common.schema import digest
from ..profile_binding import bind_row, validate_batch, validate_row_binding
from ..profile_registry import (
    ProfileDescription,
    ProfileRegistryError,
    Registry,
    Selection,
    _no_executable_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RULES_PATH = (
    REPO_ROOT / "configs" / "language_profiles" / "rust-edition2021-safe.json"
)
LANGUAGE = "Rust"
LANGUAGE_VERSION = "2021"
ADAPTER_ID = "RustAdapter"
CAPABILITIES = ("types", "scope", "tooling")

STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_REJECTED = "REJECTED"

_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_RUST_DOMAIN = re.compile(r"rust2021:r([1-9][0-9]*):[^\s]+\Z")
_RUSTC_VERSION = re.compile(r"^rustc\s+(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)\b")
_CARGO_VERSION = re.compile(r"^cargo\s+(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)\b")
_VERSION_TEXT = re.compile(
    r"(?<![0-9A-Za-z.])(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)(?![0-9A-Za-z.])"
)
_TYPE_FIELDS = frozenset(("domain", "match", "nullable", "traits"))
_SNAPSHOT_FIELDS = ("repo", "commit", "blobs", "build_targets")
_PANIC_STRATEGIES = ("unwind", "abort")
_PROHIBITED_SOURCE = (
    (re.compile(r"\bunsafe\b"), "unsafe_forbidden"),
    (re.compile(r"\bextern\b"), "ffi_forbidden"),
    (re.compile(r"proc_macro"), "proc_macro_forbidden"),
    (re.compile(r"#\s*!?\s*\[\s*(?:no_mangle|export_name|link_section)\b"),
     "ffi_attribute_forbidden"),
    (re.compile(r"\b(?:include|include_str|include_bytes)\s*!"),
     "include_macro_forbidden"),
    (re.compile(r"\bmacro_rules\s*!"), "complex_macro_forbidden"),
)


def _baseline_rules():
    """Return the proposal §3.1 Rust baseline; callers may override explicitly."""
    return {
        "id": "rust-edition2021-safe",
        "revision": 1,
        "edition": LANGUAGE_VERSION,
        "safety": "safe",
        "types": {
            "I32": {
                "domain": "rust2021:r1:i32",
                "match": "exact",
                "nullable": False,
                "traits": ["Copy"],
            },
            "Outcome": {
                "domain": "rust2021:r1:Result_i32_Overflow",
                "match": "exact",
                "nullable": False,
                "traits": [],
            },
        },
        "rules": {"checked": "explicit_i32_overflow"},
        "capabilities": {"strict_body": False, "local_plan": True},
    }


def _reject(code, message, **details):
    raise ProfileRegistryError(code, message, details)


def _reject_duplicate_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            _reject("INVALID_FIELD", "duplicate key in rust rules JSON",
                    field="rust_rules", key=key)
        result[key] = value
    return result


def _reject_nonfinite(token):
    _reject("INVALID_FIELD", "non-finite number in rust rules JSON",
            field="rust_rules", token=token)


def _decode_rules_bytes(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _reject("INVALID_FIELD", "rust rules file is not UTF-8",
                field="rust_rules")
    try:
        data = json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_nonfinite)
    except (json.JSONDecodeError, RecursionError):
        _reject("INVALID_FIELD", "rust rules file is not valid JSON",
                field="rust_rules")
    if not isinstance(data, dict):
        _reject("INVALID_FIELD", "rust rules file must contain a JSON object",
                field="rust_rules")
    return data


def _detach_rules_mapping(rules, location="rust_rules"):
    if not isinstance(rules, Mapping):
        _reject("INVALID_FIELD", "rust rules must be a mapping", field=location)
    try:
        _no_executable_config(rules, location)
    except RecursionError:
        _reject("INVALID_FIELD", "rust rules nesting is too deep", field=location)
    try:
        return json.loads(json.dumps(rules, allow_nan=False))
    except (TypeError, ValueError, RecursionError):
        _reject("INVALID_FIELD", "rust rules must be strict JSON-serializable",
                field=location)


def _rules_identity(data):
    missing = [field for field in ("id", "revision")
               if field not in data or data[field] is None or data[field] == ""]
    if missing:
        _reject("MISSING_FIELD", "rust rules identity field missing",
                location="rust_rules", missing=missing)
    profile_id = data["id"]
    if (not isinstance(profile_id, str) or not profile_id.strip()
            or profile_id != profile_id.strip()):
        _reject("INVALID_FIELD", "rust rules id must be nonempty, unpadded text",
                field="rust_rules.id")
    revision = data["revision"]
    if type(revision) is not int or revision <= 0:
        _reject("INVALID_REVISION",
                "rust rules revision must be a positive integer",
                field="rust_rules.revision")
    edition = data.get("edition")
    if edition is not None and edition != LANGUAGE_VERSION:
        _reject("PROFILE_MISMATCH", "Rust batch-one profile requires edition 2021",
                field="rust_rules.edition", expected=LANGUAGE_VERSION,
                actual=edition)
    return profile_id, revision


def _read_rules_with_digest(rules_path=None, *, rules=None):
    if rules_path is not None and rules is not None:
        _reject("INVALID_FIELD", "provide rules_path or rules, not both",
                field="rust_rules")
    if rules is not None:
        data = _detach_rules_mapping(rules)
        _rules_identity(data)
        try:
            rules_digest = digest(data)
        except (TypeError, ValueError) as exc:
            _reject("INVALID_FIELD", "rust rules are not canonically serializable",
                    field="rust_rules", error=type(exc).__name__)
        return data, rules_digest
    if rules_path is None:
        if DEFAULT_RULES_PATH.is_file():
            rules_path = DEFAULT_RULES_PATH
        else:
            data = _detach_rules_mapping(_baseline_rules())
            _rules_identity(data)
            return data, digest(data)
    if not isinstance(rules_path, (str, Path)):
        _reject("INVALID_FIELD", "rules_path must be a path or string",
                field="rules_path")
    path = Path(rules_path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        _reject("MISSING_FIELD", "rust rules file is missing",
                location="rust_rules", missing=["rules_path"], path=str(path))
    except (OSError, ValueError) as exc:
        _reject("INVALID_FIELD", "rust rules file could not be read",
                field="rust_rules", path=str(path), error=type(exc).__name__)
    data = _decode_rules_bytes(raw)
    _rules_identity(data)
    return data, hashlib.sha256(raw).hexdigest()


def load_rust_rules(rules_path=None, *, rules=None):
    """Read and validate Rust rules without executing repository code."""
    data, _ = _read_rules_with_digest(rules_path, rules=rules)
    _, revision = _rules_identity(data)
    if "types" not in data:
        _reject("MISSING_TYPE_TABLE",
                "Rust rules must declare an explicit type table",
                location="rust_rules.types", status=STATUS_UNKNOWN)
    validate_rust_type_table(data["types"], revision=revision,
                             location="rust_rules.types")
    return data


def validate_rust_type_table(types, *, revision=None, location="rust_types"):
    """Validate an explicit Rust type table; missing or empty is an error."""
    if types is None:
        _reject("MISSING_TYPE_TABLE", "Rust type table is required",
                location=location, status=STATUS_UNKNOWN)
    if not isinstance(types, Mapping):
        _reject("INVALID_TYPE_TABLE", "Rust type table must be a mapping",
                location=location, actual_type=type(types).__name__)
    if not types:
        _reject("MISSING_TYPE_TABLE", "Rust type table is empty",
                location=location, status=STATUS_UNKNOWN)
    if revision is not None and (type(revision) is not int or revision <= 0):
        _reject("INVALID_REVISION", "revision must be a positive integer",
                field="revision")
    normalized = {}
    seen_revisions = set()
    for ref, entry in types.items():
        if not isinstance(ref, str) or not _ID.fullmatch(ref):
            _reject("INVALID_TYPE_TABLE",
                    "type reference must be an inert identifier",
                    field=location, type_ref=ref)
        if not isinstance(entry, Mapping):
            _reject("INVALID_TYPE_TABLE", "type entry must be a mapping",
                    type_ref=ref)
        extra = sorted(str(key) for key in entry if key not in _TYPE_FIELDS)
        if extra:
            _reject("INVALID_TYPE_TABLE",
                    "unexpected field in Rust type entry",
                    type_ref=ref, extra=extra)
        domain = entry.get("domain")
        if (not isinstance(domain, str) or not domain.strip()
                or domain != domain.strip()):
            _reject("MISSING_FIELD", "Rust type entry domain missing",
                    location=location + "." + ref, missing=["domain"])
        domain_match = _RUST_DOMAIN.fullmatch(domain)
        if domain_match is None:
            _reject("PROFILE_MISMATCH",
                    "Rust type domain must use rust2021:r<revision> prefix",
                    type_ref=ref, field="domain", domain=domain,
                    status=STATUS_REJECTED)
        domain_revision = int(domain_match.group(1))
        if revision is not None and domain_revision != revision:
            _reject("PROFILE_MISMATCH",
                    "Rust type domain revision does not match profile revision",
                    type_ref=ref, field="domain", expected=revision,
                    actual=domain_revision, domain=domain)
        seen_revisions.add(domain_revision)
        match = entry.get("match", "exact")
        if match != "exact":
            _reject("UNSUPPORTED_TYPE_MATCH",
                    "Rust batch-one profile accepts exact type matches only",
                    type_ref=ref, field="match", actual=match,
                    status=STATUS_UNKNOWN)
        nullable = entry.get("nullable", False)
        if type(nullable) is not bool:
            _reject("INVALID_TYPE_TABLE", "nullable must be a boolean",
                    type_ref=ref, field="nullable")
        traits = entry.get("traits", [])
        if isinstance(traits, str) or not isinstance(traits, (list, tuple)):
            _reject("INVALID_TYPE_TABLE", "traits must be a sequence",
                    type_ref=ref, field="traits")
        trait_list = []
        for trait in traits:
            if (not isinstance(trait, str) or not trait.strip()
                    or trait != trait.strip() or trait in trait_list):
                _reject("INVALID_TYPE_TABLE",
                        "traits must be distinct nonempty text",
                        type_ref=ref, field="traits", trait=trait)
            trait_list.append(trait)
        normalized[ref] = {
            "domain": domain,
            "match": match,
            "nullable": nullable,
            "traits": tuple(trait_list),
        }
    if len(seen_revisions) > 1:
        _reject("PROFILE_MISMATCH",
                "Rust type table mixes profile revisions",
                field=location, revisions=sorted(seen_revisions))
    return normalized


def resolve_rust_type_ref(type_ref, *, profile=None, types=None, revision=None):
    """Resolve a Rust type ref only from an explicit Rust table; never guess."""
    if (not isinstance(type_ref, str) or not type_ref.strip()
            or type_ref != type_ref.strip()):
        _reject("INVALID_FIELD", "type_ref must be nonempty, unpadded text",
                field="type_ref")
    table = types
    if table is None and isinstance(profile, Mapping) and "types" in profile:
        table = profile["types"]
    if isinstance(profile, ProfileDescription):
        if profile.language != LANGUAGE:
            _reject("LANGUAGE_CONFLICT", "profile is not a Rust profile",
                    requested_language=LANGUAGE, profile_language=profile.language)
        if revision is None:
            revision = profile.revision
    elif isinstance(profile, Mapping):
        profile_language = profile.get("language")
        if profile_language is not None and profile_language != LANGUAGE:
            _reject("LANGUAGE_CONFLICT", "profile is not a Rust profile",
                    requested_language=LANGUAGE,
                    profile_language=profile_language)
        if revision is None and "revision" in profile:
            revision = profile["revision"]
    if table is None:
        _reject("MISSING_TYPE_TABLE",
                "explicit Rust type table is required; refusing fallback",
                location="rust_types", status=STATUS_UNKNOWN)
    normalized = validate_rust_type_table(table, revision=revision)
    if type_ref not in normalized:
        _reject("UNKNOWN_TYPE_REF",
                "type_ref is not in the Rust type table; no fallback or guessing",
                type_ref=type_ref, available=sorted(normalized),
                status=STATUS_UNKNOWN, reason="TYPE_NOT_IN_TABLE")
    entry = normalized[type_ref]
    return {
        "type_ref": type_ref,
        "domain": entry["domain"],
        "match": entry["match"],
        "nullable": entry["nullable"],
        "traits": list(entry["traits"]),
        "status": "KNOWN",
        "training_eligible": False,
    }


def require_rust_trait(type_ref, trait, *, profile=None, types=None, revision=None):
    """Report a trait only when the explicit table proves it; else UNKNOWN."""
    resolved = resolve_rust_type_ref(
        type_ref, profile=profile, types=types, revision=revision)
    if (not isinstance(trait, str) or not trait.strip()
            or trait != trait.strip()):
        _reject("INVALID_FIELD", "trait must be nonempty, unpadded text",
                field="trait")
    if trait in resolved["traits"]:
        return {**resolved, "trait": trait, "proven": True,
                "provenance": "explicit_type_table"}
    _reject("UNKNOWN_TRAIT",
            "trait is not proven by the type table; compiler confirmation required",
            type_ref=type_ref, trait=trait, status=STATUS_UNKNOWN,
            reason="TRAIT_REQUIRES_COMPILER")


def validate_rust_source(source):
    """Conservatively reject constructs outside the batch-one safe subset."""
    if not isinstance(source, str) or not source.strip():
        _reject("INVALID_FIELD", "Rust source must be nonempty text",
                field="source")
    try:
        source.encode("utf-8")
    except UnicodeEncodeError:
        _reject("INVALID_FIELD", "Rust source must be valid UTF-8 text",
                field="source")
    if "\x00" in source:
        _reject("INVALID_FIELD", "Rust source must not contain NUL bytes",
                field="source")
    for pattern, reason in _PROHIBITED_SOURCE:
        found = pattern.search(source)
        if found is not None:
            _reject("UNSUPPORTED_RUST_CONSTRUCT",
                    "Rust source is outside the safe edition-2021 subset",
                    reason=reason, construct=found.group(0),
                    status=STATUS_REJECTED)
    return None


def validate_rust_build_evidence(row):
    """Validate Rust-specific build facts when supplied; never invent them."""
    if not isinstance(row, Mapping):
        _reject("INVALID_FIELD", "build target row must be a mapping",
                field="build_target")
    language = row.get("language")
    if language is not None and language != LANGUAGE:
        _reject("LANGUAGE_CONFLICT", "build target is not Rust",
                requested_language=LANGUAGE, repository_language=language)
    edition = row.get("edition")
    if edition is not None and edition != LANGUAGE_VERSION:
        _reject("PROFILE_MISMATCH",
                "Rust batch-one profile requires edition 2021",
                field="edition", expected=LANGUAGE_VERSION, actual=edition)
    features = row.get("features")
    if features is not None:
        if isinstance(features, str) or not isinstance(features, (list, tuple)):
            _reject("INVALID_FIELD", "features must be an explicit sequence",
                    field="features")
        seen = set()
        for feature in features:
            if (not isinstance(feature, str) or not feature.strip()
                    or feature != feature.strip() or feature in seen):
                _reject("INVALID_FIELD",
                        "features must be distinct nonempty text",
                        field="features", feature=feature)
            seen.add(feature)
    panic = row.get("panic")
    if panic is not None and panic not in _PANIC_STRATEGIES:
        _reject("PROFILE_MISMATCH", "unsupported panic strategy",
                field="panic", actual=panic, allowed=list(_PANIC_STRATEGIES))
    overflow = row.get("overflow_checks")
    if overflow is not None and type(overflow) is not bool:
        _reject("INVALID_FIELD",
                "overflow_checks must be an explicit boolean",
                field="overflow_checks")
    cargo_lock = row.get("cargo_lock")
    if cargo_lock is not None and (not isinstance(cargo_lock, str)
                                   or not cargo_lock.strip()):
        _reject("INVALID_FIELD", "cargo_lock must be nonempty text",
                field="cargo_lock")
    target = row.get("target")
    if target is not None:
        if (not isinstance(target, str) or not target.strip()
                or target != target.strip()):
            _reject("INVALID_FIELD", "target must be nonempty, unpadded text",
                    field="target")
        if (target.lower() in {"*", "all", "any", "auto", "host", "native"}
                or "," in target):
            _reject("PROFILE_MISMATCH",
                    "Rust build target must be an explicit locked platform",
                    field="target", actual=target, status=STATUS_UNKNOWN)
    for flag, reason in (("unsafe", "unsafe_forbidden"),
                         ("ffi", "ffi_forbidden"),
                         ("proc_macro", "proc_macro_forbidden"),
                         ("build_script", "build_script_forbidden")):
        value = row.get(flag)
        if value is not None and type(value) is not bool:
            _reject("INVALID_FIELD",
                    "Rust capability flag must be a boolean",
                    field=flag, actual=value)
        if value is True:
            _reject("UNSUPPORTED_RUST_CONSTRUCT",
                    "Rust build target requests a forbidden capability",
                    field=flag, reason=reason, status=STATUS_REJECTED)
    if "types" in row:
        validate_rust_type_table(row["types"], revision=row.get("revision"))
    return None


def rust_profile_description(*, rules_path=None, rules=None, language=LANGUAGE,
                             language_version=LANGUAGE_VERSION,
                             capabilities=CAPABILITIES):
    """Construct the Rust ProfileDescription from explicit rules contents."""
    data, rules_digest = _read_rules_with_digest(rules_path, rules=rules)
    profile_id, revision = _rules_identity(data)
    if "types" not in data:
        _reject("MISSING_TYPE_TABLE",
                "Rust rules must declare an explicit type table",
                location="rust_rules.types", status=STATUS_UNKNOWN)
    validate_rust_type_table(data["types"], revision=revision,
                             location="rust_rules.types")
    for field, value in (("language", language),
                         ("language_version", language_version)):
        if (not isinstance(value, str) or not value.strip()
                or value != value.strip()):
            _reject("INVALID_FIELD", "expected nonempty, unpadded text",
                    field="profile." + field)
    if language != LANGUAGE:
        _reject("LANGUAGE_CONFLICT",
                "Rust adapter cannot register another language",
                requested_language=LANGUAGE, profile_language=language)
    if language_version != LANGUAGE_VERSION:
        _reject("PROFILE_MISMATCH",
                "Rust batch-one profile requires edition 2021",
                field="profile.language_version", expected=LANGUAGE_VERSION,
                actual=language_version)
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
    return ProfileDescription(profile_id=profile_id, revision=revision,
                              language=language, language_version=language_version,
                              rules_digest=rules_digest, adapter=ADAPTER_ID,
                              capabilities=caps)


def register_rust_profile(registry, *, rules_path=None, rules=None,
                          language=LANGUAGE, language_version=LANGUAGE_VERSION,
                          capabilities=CAPABILITIES):
    """Explicitly register the Rust ProfileDescription in ``registry``."""
    if not isinstance(registry, Registry):
        _reject("INVALID_FIELD", "expected a Profile Registry", field="registry")
    description = rust_profile_description(
        rules_path=rules_path, rules=rules, language=language,
        language_version=language_version, capabilities=capabilities)
    registry.register(description)
    return description


def build_rust_snapshot(trusted_snapshot):
    """Validate a trusted snapshot and construct the Registry.select mapping."""
    if not isinstance(trusted_snapshot, Mapping):
        _reject("INVALID_FIELD", "trusted snapshot must be a mapping",
                field="trusted_snapshot")
    try:
        _no_executable_config(trusted_snapshot, "trusted_snapshot")
    except RecursionError:
        _reject("INVALID_FIELD", "trusted snapshot nesting is too deep",
                field="trusted_snapshot")
    missing = [field for field in _SNAPSHOT_FIELDS
               if field not in trusted_snapshot
               or trusted_snapshot[field] is None
               or trusted_snapshot[field] == ""]
    if missing:
        _reject("MISSING_FIELD", "required trusted snapshot field missing",
                location="trusted_snapshot", missing=missing)
    for field in ("repo", "commit"):
        value = trusted_snapshot[field]
        if not isinstance(value, str) or not value.strip() or value != value.strip():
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


def select_rust(registry, trusted_snapshot, target_path, build_target=None,
                requested_language=None):
    """Select a Rust build binding; extension alone never decides."""
    if not isinstance(registry, Registry):
        _reject("INVALID_FIELD", "expected a Profile Registry", field="registry")
    snapshot = build_rust_snapshot(trusted_snapshot)
    selection = registry.select(snapshot, target_path, build_target,
                                requested_language)
    if selection.language != LANGUAGE:
        _reject("LANGUAGE_CONFLICT",
                "select_rust refuses a non-Rust Selection; no fallback",
                requested_language=LANGUAGE,
                selection_language=selection.language,
                evidence_refs=list(selection.evidence_refs))
    row = snapshot["build_targets"].get(selection.build_target)
    if not isinstance(row, Mapping):
        _reject("TARGET_NOT_FOUND", "build target is not in snapshot",
                build_target=selection.build_target)
    validate_rust_build_evidence(row)
    location = "build_targets." + selection.build_target + ".types"
    if "types" not in row:
        _reject("MISSING_TYPE_TABLE",
                "Rust selection requires an explicit type table in the build target",
                location=location, status=STATUS_UNKNOWN)
    validate_rust_type_table(row["types"], revision=selection.revision,
                             location=location)
    return selection


def _require_rust_selection(selection):
    if not isinstance(selection, Selection):
        _reject("INVALID_SELECTION", "expected a Selection object",
                actual_type=type(selection).__name__)
    if selection.language != LANGUAGE:
        _reject("LANGUAGE_CONFLICT",
                "Rust row binding requires a Rust Selection",
                requested_language=LANGUAGE,
                selection_language=selection.language)
    return selection


def bind_rust_row(row, selection, *, verification=None):
    """Bind Selection-derived profile_binding and optional Rust receipt."""
    _require_rust_selection(selection)
    bound = bind_row(row, selection)
    if verification is not None:
        validate_rust_receipt(verification, selection=selection)
        bound["rust_verification"] = dict(verification)
    return bound


def validate_rust_row(row, selection):
    """Validate profile_binding, false training flag, and optional receipt."""
    _require_rust_selection(selection)
    validate_row_binding(row, selection)
    if "rust_verification" in row:
        validate_rust_receipt(row["rust_verification"], selection=selection)
    return None


def validate_rust_batch(rows, selections=None):
    """Reject mixed profile/build batches and non-Rust selections."""
    if selections is not None:
        if isinstance(selections, Selection):
            _require_rust_selection(selections)
        elif isinstance(selections, (list, tuple)):
            for index, selection in enumerate(selections):
                try:
                    _require_rust_selection(selection)
                except ProfileRegistryError as exc:
                    details = dict(exc.details)
                    details["row_index"] = index
                    raise ProfileRegistryError(
                        exc.code, exc.message, details) from exc
    return validate_batch(rows, selections)


def _clip_output(value, limit=2000):
    if value is None:
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    elif not isinstance(value, str):
        value = str(value)
    if len(value) <= limit:
        return value
    return value[:limit] + "...[truncated]"


def _decode_argv_output(value):
    if value is None:
        return "", False
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8"), False
        except UnicodeDecodeError:
            return value.decode("utf-8", errors="replace"), True
    return str(value), False


def _run_argv(argv, *, cwd=None, timeout=30, env=None):
    """Run one fixed argv list without a shell; never hide failures."""
    argv = [str(item) for item in argv]
    try:
        completed = subprocess.run(
            argv,
            cwd=None if cwd is None else str(cwd),
            capture_output=True,
            text=False,
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        stdout, stdout_decode_error = _decode_argv_output(exc.stdout)
        stderr, stderr_decode_error = _decode_argv_output(exc.stderr)
        return {
            "argv": argv,
            "returncode": None,
            "stdout": _clip_output(stdout),
            "stderr": _clip_output(stderr),
            "error": "timeout",
            "timed_out": True,
            "stdout_decode_error": stdout_decode_error,
            "stderr_decode_error": stderr_decode_error,
        }
    except (OSError, ValueError, OverflowError) as exc:
        return {
            "argv": argv,
            "returncode": None,
            "stdout": "",
            "stderr": "",
            "error": type(exc).__name__,
            "timed_out": False,
            "stdout_decode_error": False,
            "stderr_decode_error": False,
        }
    stdout, stdout_decode_error = _decode_argv_output(completed.stdout)
    stderr, stderr_decode_error = _decode_argv_output(completed.stderr)
    return {
        "argv": argv,
        "returncode": completed.returncode,
        "stdout": _clip_output(stdout),
        "stderr": _clip_output(stderr),
        "error": None,
        "timed_out": False,
        "stdout_decode_error": stdout_decode_error,
        "stderr_decode_error": stderr_decode_error,
    }


def _resolve_program(explicit, default_name):
    if explicit is not None:
        if not isinstance(explicit, (str, Path)) or not str(explicit).strip():
            _reject("INVALID_FIELD", "program path must be nonempty text",
                    field=default_name)
        text = str(explicit)
        if Path(text).is_file():
            return text
        return shutil.which(text)
    return shutil.which(default_name)


def _probe_component(component, explicit_path, version_re, timeout):
    executable = _resolve_program(explicit_path, component)
    commands = []
    if executable is None:
        return {
            "component": component,
            "status": STATUS_UNKNOWN,
            "reason": "TOOLCHAIN_MISSING",
            "path": None,
            "version": None,
            "numeric_version": None,
            "returncode": None,
            "output": "",
            "commands": commands,
            "details": {
                "searched": (str(explicit_path)
                             if explicit_path is not None else component)
            },
        }
    run = _run_argv([executable, "--version"], timeout=timeout)
    commands.append(run)
    if run["error"] is not None or run["returncode"] != 0:
        reason = ("TOOLCHAIN_TIMEOUT" if run["timed_out"]
                  else "TOOLCHAIN_PROBE_FAILED")
        return {
            "component": component,
            "status": STATUS_UNKNOWN,
            "reason": reason,
            "path": executable,
            "version": None,
            "numeric_version": None,
            "returncode": run["returncode"],
            "output": "",
            "commands": commands,
            "details": {
                "path": executable,
                "error": run["error"],
                "returncode": run["returncode"],
                "stderr": run["stderr"],
            },
        }
    lines = (run["stdout"] or "").strip().splitlines()
    first_line = lines[0].strip() if lines else ""
    if run.get("stdout_decode_error"):
        return {
            "component": component,
            "status": STATUS_UNKNOWN,
            "reason": "TOOLCHAIN_UNPARSEABLE",
            "path": executable,
            "version": None,
            "numeric_version": None,
            "returncode": run["returncode"],
            "output": first_line,
            "commands": commands,
            "details": {"path": executable, "output": first_line,
                        "decode_error": "stdout"},
        }
    match = version_re.match(first_line)
    if match is None:
        return {
            "component": component,
            "status": STATUS_UNKNOWN,
            "reason": "TOOLCHAIN_UNPARSEABLE",
            "path": executable,
            "version": None,
            "numeric_version": None,
            "returncode": run["returncode"],
            "output": first_line,
            "commands": commands,
            "details": {"path": executable, "output": first_line},
        }
    return {
        "component": component,
        "status": STATUS_OK,
        "reason": None,
        "path": executable,
        "version": first_line,
        "numeric_version": match.group(1),
        "returncode": 0,
        "output": first_line,
        "commands": commands,
        "details": {},
    }


def probe_rust_tooling(*, rustc_path=None, cargo_path=None,
                       require_cargo=False, timeout=30):
    """Probe rustc/cargo versions; missing or broken tooling is UNKNOWN."""
    if (type(timeout) not in (int, float) or timeout <= 0
            or (type(timeout) is float and not math.isfinite(timeout))):
        _reject("INVALID_FIELD", "timeout must be a positive number",
                field="timeout")
    if type(require_cargo) is not bool:
        _reject("INVALID_FIELD", "require_cargo must be a boolean",
                field="require_cargo")
    rustc = _probe_component("rustc", rustc_path, _RUSTC_VERSION, timeout)
    cargo = None
    if require_cargo or cargo_path is not None:
        cargo = _probe_component("cargo", cargo_path, _CARGO_VERSION, timeout)
    commands = list(rustc["commands"]) + (list(cargo["commands"]) if cargo else [])
    status = STATUS_OK
    reason = None
    if rustc["status"] != STATUS_OK:
        status, reason = STATUS_UNKNOWN, rustc["reason"]
    elif require_cargo and (cargo is None or cargo["status"] != STATUS_OK):
        status = STATUS_UNKNOWN
        reason = cargo["reason"] if cargo is not None else "TOOLCHAIN_MISSING"
    return {
        "status": status,
        "reason": reason,
        "rustc": rustc,
        "cargo": cargo,
        "version": rustc["numeric_version"],
        "version_text": rustc["version"],
        "commands": commands,
        "details": {"rustc": rustc["details"],
                    "cargo": cargo["details"] if cargo else None},
        "training_eligible": False,
    }


def check_rust_version(expected_version, *, probe=None, rustc_path=None,
                       cargo_path=None, require_cargo=False, timeout=30):
    """Match the probed compiler against an explicit lock; else UNKNOWN."""
    result = (probe if probe is not None else probe_rust_tooling(
        rustc_path=rustc_path, cargo_path=cargo_path,
        require_cargo=require_cargo, timeout=timeout))
    if not isinstance(result, Mapping):
        _reject("INVALID_FIELD", "tooling probe must be a mapping",
                field="probe")
    rustc_info = result.get("rustc")
    if result.get("status") == STATUS_OK:
        if not isinstance(rustc_info, Mapping):
            _reject("INVALID_FIELD", "OK probe must include rustc details",
                    field="probe.rustc")
        if (not isinstance(rustc_info.get("version"), str)
                or not isinstance(rustc_info.get("numeric_version"), str)):
            _reject("INVALID_FIELD",
                    "OK probe rustc version details are incomplete",
                    field="probe.rustc")
    rustc_summary = rustc_info if isinstance(rustc_info, Mapping) else {}
    base = {
        "status": STATUS_UNKNOWN,
        "reason": None,
        "expected": expected_version,
        "actual": rustc_summary.get("version"),
        "numeric_version": rustc_summary.get("numeric_version"),
        "tooling": result,
        "training_eligible": False,
    }
    if result.get("status") != STATUS_OK:
        base["reason"] = result.get("reason") or "TOOLCHAIN_MISSING"
        return base
    if (not isinstance(expected_version, str)
            or not expected_version.strip()):
        base["reason"] = "TOOLCHAIN_VERSION_UNSPECIFIED"
        return base
    actual_full = rustc_summary["version"]
    actual_numeric = rustc_summary["numeric_version"]
    expected = expected_version.strip()
    match = _VERSION_TEXT.search(expected)
    if match is None:
        base["reason"] = "TOOLCHAIN_VERSION_UNPARSEABLE"
        return base
    version_ok = match.group(1) == actual_numeric
    if expected.startswith("rustc ") and "(" in expected:
        version_ok = version_ok and actual_full.startswith(expected)
    if not version_ok:
        base["reason"] = "TOOLCHAIN_VERSION_MISMATCH"
        base["expected_numeric"] = match.group(1)
        return base
    base["status"] = STATUS_OK
    base["reason"] = None
    return base


def validate_rust_receipt(receipt, *, selection=None):
    """Reject fabricated PASS receipts and non-false training flags."""
    if not isinstance(receipt, Mapping):
        _reject("INVALID_RECEIPT",
                "Rust verification receipt must be a mapping")
    if receipt.get("training_eligible") is not False:
        _reject("INVALID_RECEIPT",
                "Rust verification receipt must carry training_eligible=false",
                field="training_eligible",
                actual=receipt.get("training_eligible"))
    status = receipt.get("status")
    if status not in (STATUS_PASS, STATUS_FAIL, STATUS_UNKNOWN):
        _reject("INVALID_RECEIPT",
                "receipt status must be PASS, FAIL, or UNKNOWN",
                field="status", actual=status)
    if status == STATUS_UNKNOWN:
        reason = receipt.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            _reject("INVALID_RECEIPT", "UNKNOWN receipt must record a reason",
                    field="reason")
        return None
    if "run_tests" in receipt and type(receipt["run_tests"]) is not bool:
        _reject("INVALID_RECEIPT", "run_tests must be a boolean",
                field="run_tests", actual=receipt["run_tests"])
    tooling = receipt.get("tooling")
    if not isinstance(tooling, Mapping) or tooling.get("status") != STATUS_OK:
        _reject("INVALID_RECEIPT",
                "PASS/FAIL receipt requires an available tooling probe",
                field="tooling")
    checked = receipt.get("expected_checked")
    if not isinstance(checked, Mapping) or checked.get("status") != STATUS_OK:
        _reject("INVALID_RECEIPT",
                "PASS/FAIL receipt requires matched compiler version",
                field="expected_checked")
    if selection is not None:
        _require_rust_selection(selection)
        if checked.get("expected") != selection.toolchain_version:
            _reject("BINDING_MISMATCH",
                    "receipt expected version does not match Selection",
                    field="expected_version",
                    expected=selection.toolchain_version,
                    actual=checked.get("expected"))
    if status == STATUS_FAIL:
        return None
    kind = receipt.get("kind")
    if kind == "rust_crate_verification":
        results = receipt.get("results")
        if not isinstance(results, (list, tuple)) or not results:
            _reject("INVALID_RECEIPT",
                    "crate PASS receipt must record command results",
                    field="results")
        stages = set()
        for index, item in enumerate(results):
            if (not isinstance(item, Mapping)
                    or type(item.get("returncode")) is not int
                    or item.get("returncode") != 0):
                _reject("INVALID_RECEIPT",
                        "crate PASS receipt contains a failed command",
                        field="results", index=index)
            stage = item.get("stage")
            if not isinstance(stage, str) or not stage.strip():
                _reject("INVALID_RECEIPT",
                        "crate PASS receipt stage must be nonempty text",
                        field="results", index=index)
            stages.add(stage)
        missing = sorted({"metadata", "check", "test"} - stages)
        if missing:
            _reject("INVALID_RECEIPT",
                    "crate PASS receipt must include metadata, check, and test",
                    field="results", missing=missing)
        test_passed = receipt.get("test_passed")
        if type(test_passed) is not int or test_passed < 1:
            _reject("INVALID_RECEIPT",
                    "crate PASS receipt must record at least one passed test",
                    field="test_passed", actual=test_passed)
        return None
    if kind == "rust_source_verification":
        if type(receipt.get("run_tests")) is not bool:
            _reject("INVALID_RECEIPT",
                    "source PASS receipt must declare boolean run_tests",
                    field="run_tests")
        configs = receipt.get("configs")
        if not isinstance(configs, (list, tuple)) or not configs:
            _reject("INVALID_RECEIPT",
                    "source PASS receipt must record at least one config",
                    field="configs")
        for index, cfg in enumerate(configs):
            if not isinstance(cfg, Mapping) or cfg.get("status") != STATUS_PASS:
                _reject("INVALID_RECEIPT",
                        "source PASS receipt contains a non-PASS config",
                        field="configs", config_index=index)
            compiled = cfg.get("compile")
            if (not isinstance(compiled, Mapping)
                    or type(compiled.get("returncode")) is not int
                    or compiled.get("returncode") != 0):
                _reject("INVALID_RECEIPT",
                        "source PASS receipt requires successful compile",
                        field="configs", config_index=index)
            if receipt.get("run_tests") is True:
                test_run = cfg.get("test_run")
                if (not isinstance(test_run, Mapping)
                        or type(test_run.get("returncode")) is not int
                        or test_run.get("returncode") != 0):
                    _reject("INVALID_RECEIPT",
                            "source PASS receipt requires successful test run",
                            field="configs", config_index=index)
                test_passed = cfg.get("test_passed")
                if type(test_passed) is not int or test_passed < 1:
                    _reject("INVALID_RECEIPT",
                            "source PASS receipt requires at least one passed test",
                            field="configs", config_index=index)
        return None
    _reject("INVALID_RECEIPT", "unknown Rust verification receipt kind",
            field="kind", actual=kind)


_TEST_RESULT = re.compile(r"test result:\s+(?:ok|FAILED)\.\s+(\d+)\s+passed")


def _passed_test_count(output):
    if not isinstance(output, str):
        return 0
    return sum(int(match.group(1)) for match in _TEST_RESULT.finditer(output))


def _normalize_overflow_configs(overflow_checks):
    if type(overflow_checks) is bool:
        return (overflow_checks,)
    if (isinstance(overflow_checks, (list, tuple)) and overflow_checks
            and all(type(item) is bool for item in overflow_checks)):
        return tuple(overflow_checks)
    _reject("INVALID_FIELD",
            "overflow_checks must be a boolean or nonempty boolean sequence",
            field="overflow_checks")


def _nonempty_file(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def verify_rust_source(source, *, expected_version=None, crate_name="rust_probe",
                       overflow_checks=(True,), run_tests=False,
                       rustc_path=None, timeout=30, temp_root=None):
    """Compile (and optionally test) one Rust source with real rustc."""
    validate_rust_source(source)
    if not isinstance(crate_name, str) or not _ID.fullmatch(crate_name):
        _reject("INVALID_FIELD", "crate_name must be an inert identifier",
                field="crate_name")
    configs = _normalize_overflow_configs(overflow_checks)
    if type(run_tests) is not bool:
        _reject("INVALID_FIELD", "run_tests must be a boolean",
                field="run_tests")
    if temp_root is not None:
        if (not isinstance(temp_root, (str, Path))
                or not Path(temp_root).is_dir()):
            _reject("INVALID_FIELD", "temp_root must be an existing directory",
                    field="temp_root")
    probe = probe_rust_tooling(rustc_path=rustc_path, timeout=timeout)
    version_check = check_rust_version(expected_version, probe=probe)
    receipt = {
        "kind": "rust_source_verification",
        "status": STATUS_UNKNOWN,
        "reason": None,
        "expected_version": expected_version,
        "tooling": probe,
        "expected_checked": version_check,
        "overflow_checks": list(configs),
        "run_tests": run_tests,
        "configs": [],
        "commands": [],
        "training_eligible": False,
        "formal_export": False,
    }
    if version_check["status"] != STATUS_OK:
        receipt["reason"] = version_check["reason"]
        return receipt
    rustc = probe["rustc"]["path"]
    results = []
    commands = []
    all_ok = True
    tests_missing = False
    with tempfile.TemporaryDirectory(
            dir=None if temp_root is None else str(temp_root)) as tmp:
        source_path = Path(tmp) / (crate_name + ".rs")
        source_path.write_text(source, encoding="utf-8")
        for flag in configs:
            flag_text = "on" if flag else "off"
            metadata = Path(tmp) / (crate_name + "_" + flag_text + ".rmeta")
            compile_run = _run_argv([
                rustc, "--edition=2021", "--crate-type=lib",
                "--emit=metadata", "-F", "unsafe_code",
                "-C", "overflow-checks=" + flag_text,
                str(source_path), "-o", str(metadata),
            ], timeout=timeout)
            commands.append(compile_run)
            compile_ok = (compile_run["returncode"] == 0
                          and _nonempty_file(metadata))
            config_result = {
                "overflow_checks": flag,
                "compile": compile_run,
                "test_compile": None,
                "test_run": None,
                "test_passed": None,
                "status": STATUS_PASS if compile_ok else STATUS_FAIL,
            }
            if compile_run["returncode"] == 0 and not compile_ok:
                config_result["artifact_error"] = "missing_metadata"
            if config_result["status"] == STATUS_PASS and run_tests:
                binary = Path(tmp) / (crate_name + "_" + flag_text + "_test")
                test_compile = _run_argv([
                    rustc, "--edition=2021", "--test", "-F", "unsafe_code",
                    "-C", "overflow-checks=" + flag_text,
                    str(source_path), "-o", str(binary),
                ], timeout=timeout)
                commands.append(test_compile)
                config_result["test_compile"] = test_compile
                test_compile_ok = (test_compile["returncode"] == 0
                                   and _nonempty_file(binary))
                if test_compile["returncode"] == 0 and not test_compile_ok:
                    config_result["artifact_error"] = "missing_test_binary"
                if not test_compile_ok:
                    config_result["status"] = STATUS_FAIL
                else:
                    test_run = _run_argv([binary, "--test-threads=1"],
                                         timeout=timeout)
                    commands.append(test_run)
                    config_result["test_run"] = test_run
                    passed = _passed_test_count(test_run["stdout"])
                    config_result["test_passed"] = passed
                    if test_run["returncode"] != 0 or passed < 1:
                        config_result["status"] = STATUS_FAIL
                        if test_run["returncode"] == 0 and passed < 1:
                            tests_missing = True
            if config_result["status"] != STATUS_PASS:
                all_ok = False
            results.append(config_result)
            if not all_ok:
                break
    receipt["configs"] = results
    receipt["commands"] = commands
    if all_ok and results:
        receipt["status"] = STATUS_PASS
        receipt["reason"] = None
    else:
        receipt["status"] = STATUS_FAIL
        receipt["reason"] = ("NO_TESTS_EXECUTED" if tests_missing
                             else "RUSTC_VERIFICATION_FAILED")
    return receipt


def _cargo_selectors(package, features, target):
    if package is not None:
        if (not isinstance(package, str) or not package.strip()
                or package != package.strip()):
            _reject("INVALID_FIELD", "package must be nonempty, unpadded text",
                    field="package")
    if isinstance(features, str) or not isinstance(features, (list, tuple)):
        _reject("INVALID_FIELD", "features must be an explicit sequence",
                field="features")
    seen = set()
    feature_list = []
    for feature in features:
        if (not isinstance(feature, str) or not feature.strip()
                or feature != feature.strip() or feature in seen):
            _reject("INVALID_FIELD", "features must be distinct nonempty text",
                    field="features", feature=feature)
        seen.add(feature)
        feature_list.append(feature)
    if target is not None:
        if (not isinstance(target, str) or not target.strip()
                or target != target.strip()):
            _reject("INVALID_FIELD", "target must be nonempty, unpadded text",
                    field="target")
        if (target.lower() in {"*", "all", "any", "auto", "host", "native"}
                or "," in target):
            _reject("PROFILE_MISMATCH",
                    "Rust build target must be an explicit locked platform",
                    field="target", actual=target, status=STATUS_UNKNOWN)
    selectors = []
    if package:
        selectors += ["--package", package]
    if feature_list:
        selectors += ["--features", ",".join(feature_list)]
    if target:
        selectors += ["--target", target]
    return selectors


def _validate_crate_tree(crate_dir):
    if (crate_dir / "build.rs").exists():
        _reject("UNSUPPORTED_RUST_CONSTRUCT",
                "build.rs is forbidden in the batch-one profile",
                reason="build_script_forbidden", path="build.rs",
                status=STATUS_REJECTED)
    try:
        manifest = (crate_dir / "Cargo.toml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        _reject("INVALID_FIELD", "Cargo.toml could not be read",
                field="Cargo.toml", error=type(exc).__name__)
    if re.search(r"(?m)^\s*proc-macro\s*=\s*true\b", manifest):
        _reject("UNSUPPORTED_RUST_CONSTRUCT",
                "proc-macro crates are forbidden in the batch-one profile",
                reason="proc_macro_forbidden", path="Cargo.toml",
                status=STATUS_REJECTED)
    try:
        manifest_doc = tomllib.loads(manifest)
    except tomllib.TOMLDecodeError as exc:
        _reject("INVALID_FIELD", "Cargo.toml is not valid TOML",
                field="Cargo.toml", error=type(exc).__name__)
    lib = manifest_doc.get("lib")
    if isinstance(lib, Mapping):
        for key in ("proc-macro", "proc_macro"):
            if key not in lib:
                continue
            value = lib[key]
            if type(value) is not bool:
                _reject("INVALID_FIELD",
                        "Cargo.toml proc-macro flag must be boolean",
                        field="Cargo.toml.lib." + key, actual=value)
            if value:
                _reject("UNSUPPORTED_RUST_CONSTRUCT",
                        "proc-macro crates are forbidden in the batch-one profile",
                        reason="proc_macro_forbidden", path="Cargo.toml",
                        status=STATUS_REJECTED)
    package = manifest_doc.get("package")
    if isinstance(package, Mapping) and "build" in package:
        value = package["build"]
        if not isinstance(value, (bool, str)):
            _reject("INVALID_FIELD",
                    "Cargo.toml build entry must be boolean or path",
                    field="Cargo.toml.package.build", actual=value)
        if value is not False:
            _reject("UNSUPPORTED_RUST_CONSTRUCT",
                    "build scripts are forbidden in the batch-one profile",
                    reason="build_script_forbidden", path="Cargo.toml",
                    status=STATUS_REJECTED)
    for root_name in ("src", "tests"):
        root = crate_dir / root_name
        if not root.is_dir():
            continue
        for source_path in sorted(root.rglob("*.rs")):
            try:
                text = source_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                _reject("INVALID_FIELD", "Rust source could not be read",
                        path=str(source_path), error=type(exc).__name__)
            try:
                validate_rust_source(text)
            except ProfileRegistryError as exc:
                details = dict(exc.details)
                details["path"] = str(source_path)
                raise ProfileRegistryError(exc.code, exc.message, details) from exc


def verify_rust_crate(crate_dir, *, expected_version=None, package=None,
                      features=(), target=None, overflow_checks=None,
                      rustc_path=None, cargo_path=None, timeout=60):
    """Run locked offline cargo metadata/check/test; never fabricate PASS."""
    if not isinstance(crate_dir, (str, Path)):
        _reject("INVALID_FIELD", "crate_dir must be a path or string",
                field="crate_dir")
    crate_path = Path(crate_dir)
    if not crate_path.is_dir():
        _reject("MISSING_FIELD", "crate directory does not exist",
                location="crate_dir", missing=["crate_dir"],
                path=str(crate_path))
    if not (crate_path / "Cargo.toml").is_file():
        _reject("MISSING_FIELD", "Cargo.toml is required",
                location="crate_dir", missing=["Cargo.toml"],
                path=str(crate_path))
    _validate_crate_tree(crate_path)
    selectors = _cargo_selectors(package, features, target)
    if overflow_checks is None:
        configs = (None,)
    else:
        configs = _normalize_overflow_configs(overflow_checks)
    probe = probe_rust_tooling(
        rustc_path=rustc_path, cargo_path=cargo_path,
        require_cargo=True, timeout=timeout)
    version_check = check_rust_version(expected_version, probe=probe)
    receipt = {
        "kind": "rust_crate_verification",
        "status": STATUS_UNKNOWN,
        "reason": None,
        "expected_version": expected_version,
        "tooling": probe,
        "expected_checked": version_check,
        "selectors": selectors,
        "overflow_checks": list(configs),
        "results": [],
        "commands": [],
        "training_eligible": False,
        "formal_export": False,
    }
    if version_check["status"] != STATUS_OK:
        receipt["reason"] = version_check["reason"]
        return receipt
    cargo = probe["cargo"]["path"]
    base_env = dict(os.environ)
    base_env["CARGO_NET_OFFLINE"] = "true"
    base_env["CARGO_TERM_COLOR"] = "never"
    metadata_run = _run_argv(
        [cargo, "metadata", "--format-version", "1", "--locked", "--offline"],
        cwd=crate_path, timeout=timeout, env=base_env)
    metadata_run["stage"] = "metadata"
    receipt["results"].append(metadata_run)
    receipt["commands"].append(metadata_run)
    metadata_text = metadata_run.get("stdout") or ""
    if (metadata_run["returncode"] != 0
            or not metadata_text.lstrip().startswith("{")):
        receipt["status"] = STATUS_FAIL
        receipt["reason"] = "CARGO_METADATA_FAILED"
        return receipt
    total_passed = 0
    for flag in configs:
        env = dict(base_env)
        if flag is not None:
            flag_opt = "-C overflow-checks=" + ("on" if flag else "off")
            existing = env.get("RUSTFLAGS", "").strip()
            env["RUSTFLAGS"] = (existing + " " + flag_opt).strip()
        check_run = _run_argv(
            [cargo, "check", "--locked", "--offline", *selectors],
            cwd=crate_path, timeout=timeout, env=env)
        check_run["stage"] = "check"
        check_run["overflow_checks"] = flag
        receipt["results"].append(check_run)
        receipt["commands"].append(check_run)
        if check_run["returncode"] != 0:
            receipt["status"] = STATUS_FAIL
            receipt["reason"] = "CARGO_CHECK_FAILED"
            return receipt
        test_run = _run_argv(
            [cargo, "test", "--locked", "--offline", *selectors,
             "--", "--test-threads=1"],
            cwd=crate_path, timeout=timeout, env=env)
        test_run["stage"] = "test"
        test_run["overflow_checks"] = flag
        passed = _passed_test_count(test_run["stdout"])
        test_run["test_passed"] = passed
        receipt["results"].append(test_run)
        receipt["commands"].append(test_run)
        if test_run["returncode"] != 0:
            receipt["status"] = STATUS_FAIL
            receipt["reason"] = "CARGO_TEST_FAILED"
            return receipt
        if passed < 1:
            receipt["status"] = STATUS_FAIL
            receipt["reason"] = "NO_TESTS_EXECUTED"
            return receipt
        total_passed += passed
    receipt["test_passed"] = total_passed
    receipt["status"] = STATUS_PASS
    receipt["reason"] = None
    return receipt
