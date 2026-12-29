"""TypeScript adapter for the P1 multilingual profile boundary.

Mirrors ``data_factory/language_adapters/python.py``: explicit registration in
a caller supplied Registry, trusted-snapshot selection, and row-level sidecar
binding via ``data_factory/profile_binding.py``. It never imports repository
code, never falls back to Python builtins, never guesses missing types or
toolchain state, and always emits ``training_eligible=False``.

Rules come from ``DEFAULT_RULES`` (canonical-JSON SHA-256) unless an explicit
``rules_path`` or ``rules`` mapping is supplied. The TypeScript type table is
never embedded here: it must come from the selected build target's explicit
``types`` mapping. Toolchain discovery checks explicit paths, PATH directories,
``NVM_BIN`` and nvm version installs, then calls ``node``/``tsc`` only when
both match TS 5.x + Node 22; otherwise it degrades to UNKNOWN. Validation pins
the probed Node directory first on PATH so ``tsc`` and ``node --test`` use the
same toolchain even in a non-interactive shell.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

from ..profile_binding import (
    BINDING_FIELD,
    bind_row,
    validate_batch,
    validate_row_binding,
)
from ..profile_registry import (
    ProfileDescription,
    ProfileRegistryError,
    Registry,
    Selection,
    _no_executable_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RULES_PATH = None  # built-in canonical rules; external path is optional
LANGUAGE = "TypeScript"
LANGUAGE_VERSION = "5.8"
ADAPTER_ID = "TypeScriptAdapter"
CAPABILITIES = ("types", "scope")
TS_MAJOR = 5
NODE_MAJOR = 22
MAX_SAFE_INTEGER = 9007199254740991
DEFAULT_MAX_RULES_BYTES = 1024 * 1024
DEFAULT_MAX_SOURCE_BYTES = 1024 * 1024
_SNAPSHOT_FIELDS = ("repo", "commit", "blobs", "build_targets")
_TS_SOURCE_SUFFIXES = {".ts", ".tsx", ".mts", ".cts"}
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_BARE_HASH = re.compile(r"(?:sha256:)?[0-9a-f]{64}\Z", re.I)
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")

DEFAULT_RULES = {
    "id": "typescript-5.8",
    "revision": 1,
    "language_version": LANGUAGE_VERSION,
    "toolchain": {"typescript_major": TS_MAJOR, "node_major": NODE_MAJOR},
    "compiler": {
        "require_strict_null_checks": True,
        "record_optional_switches": [
            "exactOptionalPropertyTypes",
            "noUncheckedIndexedAccess",
        ],
        "reject_jsx": True,
        "require_explicit_module_mode": True,
        "reject_dom_runtime": True,
    },
    "rules": {
        "TS.PRESENCE": "missing key, own undefined, null and 0 are distinct; == null and || collapse them",
        "TS.DEFAULT": "nullish coalescing preserves 0; logical or collapses 0 to the default",
        "TS.NUMERIC": "number is IEEE-754 double; MAX_SAFE_INTEGER is checked; bigint is a separate domain",
        "TS.ALIAS": "readonly is type-level only; spread copies are shallow; effect tests are required",
        "TS.UNION": "discriminated unions branch on the discriminant, not truthiness of code",
        "TS.MODULE": "tsconfig inheritance, module mode, aliases and runtime entry must resolve to one implementation",
    },
    "documentation_base": "https://www.typescriptlang.org/docs/",
}


def _reject(code, message, **details):
    raise ProfileRegistryError(code, message, details)


def _positive_byte_limit(value, field):
    if type(value) is not int or value <= 0:
        _reject("INVALID_FIELD", "byte limit must be a positive integer", field=field)
    return value


def _canonical_bytes(data):
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _reject_duplicate_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            _reject("INVALID_FIELD", "duplicate key in typescript rules file",
                    field="typescript_rules", key=key)
        result[key] = value
    return result


def _reject_nonfinite(token):
    _reject("INVALID_FIELD", "non-finite number in typescript rules file",
            field="typescript_rules", token=token)


def _read_rules_file(path, *, max_bytes=DEFAULT_MAX_RULES_BYTES):
    _positive_byte_limit(max_bytes, "max_rules_bytes")
    if not isinstance(path, (str, Path)):
        _reject("INVALID_FIELD", "rules_path must be a path or string", field="rules_path")
    path = Path(path)
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        _reject("MISSING_FIELD", "typescript rules file is missing",
                location="typescript_rules", missing=["rules_path"])
    except (OSError, ValueError) as exc:
        _reject("INVALID_FIELD", "typescript rules file could not be read",
                field="typescript_rules", error=type(exc).__name__)
    if size > max_bytes:
        _reject("INVALID_FIELD", "typescript rules file exceeds size limit",
                field="typescript_rules", reason="INPUT_TOO_LARGE",
                max_bytes=max_bytes, actual_bytes=size)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        _reject("MISSING_FIELD", "typescript rules file is missing",
                location="typescript_rules", missing=["rules_path"])
    except (OSError, ValueError) as exc:
        _reject("INVALID_FIELD", "typescript rules file could not be read",
                field="typescript_rules", error=type(exc).__name__)
    if len(raw) > max_bytes:
        _reject("INVALID_FIELD", "typescript rules file exceeds size limit",
                field="typescript_rules", reason="INPUT_TOO_LARGE",
                max_bytes=max_bytes, actual_bytes=len(raw))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _reject("INVALID_FIELD", "typescript rules file is not UTF-8",
                field="typescript_rules")
    try:
        data = json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_nonfinite)
    except (json.JSONDecodeError, RecursionError):
        _reject("INVALID_FIELD", "typescript rules file is not valid JSON",
                field="typescript_rules")
    if not isinstance(data, dict):
        _reject("INVALID_FIELD", "typescript rules file must contain a JSON object",
                field="typescript_rules")
    return data, hashlib.sha256(raw).hexdigest()


def _rules_and_digest(rules=None, rules_path=None, *,
                      max_bytes=DEFAULT_MAX_RULES_BYTES):
    _positive_byte_limit(max_bytes, "max_rules_bytes")
    if rules is not None and rules_path is not None:
        _reject("INVALID_FIELD", "pass either rules or rules_path, not both",
                field="typescript_rules")
    if rules_path is not None:
        return _read_rules_file(rules_path, max_bytes=max_bytes)
    data = copy.deepcopy(DEFAULT_RULES) if rules is None else rules
    if not isinstance(data, Mapping):
        _reject("INVALID_FIELD", "typescript rules must be a mapping",
                field="typescript_rules")
    try:
        raw = _canonical_bytes(data)
    except (TypeError, ValueError, RecursionError):
        _reject("INVALID_FIELD", "typescript rules are not canonically serializable",
                field="typescript_rules")
    if len(raw) > max_bytes:
        _reject("INVALID_FIELD", "typescript rules exceed size limit",
                field="typescript_rules", reason="INPUT_TOO_LARGE",
                max_bytes=max_bytes, actual_bytes=len(raw))
    try:
        detached = copy.deepcopy(dict(data))
    except RecursionError:
        _reject("INVALID_FIELD", "typescript rules are too deeply nested",
                field="typescript_rules")
    return detached, hashlib.sha256(raw).hexdigest()


def _rules_identity(data, *, language=LANGUAGE, language_version=LANGUAGE_VERSION):
    missing = [field for field in ("id", "revision")
               if field not in data or data[field] is None or data[field] == ""]
    if missing:
        _reject("MISSING_FIELD", "typescript rules identity field missing",
                location="typescript_rules", missing=missing)
    profile_id = data["id"]
    if (not isinstance(profile_id, str) or not profile_id.strip()
            or profile_id != profile_id.strip()):
        _reject("INVALID_FIELD", "typescript rules id must be nonempty, unpadded text",
                field="typescript_rules.id")
    revision = data["revision"]
    if type(revision) is not int or revision <= 0:
        _reject("INVALID_REVISION", "typescript rules revision must be a positive integer",
                field="typescript_rules.revision")
    if "language" in data and data["language"] != language:
        _reject("PROFILE_MISMATCH", "typescript rules language differs from profile",
                field="language", registered=language, repository=data["language"])
    if "language_version" in data and data["language_version"] != language_version:
        _reject("PROFILE_MISMATCH",
                "typescript rules language_version differs from profile",
                field="language_version", registered=language_version,
                repository=data["language_version"])
    return profile_id, revision


def load_typescript_rules(rules_path=None, *, rules=None,
                          max_bytes=DEFAULT_MAX_RULES_BYTES):
    """Read and validate TypeScript rules without executing repository code."""
    data, _ = _rules_and_digest(rules=rules, rules_path=rules_path, max_bytes=max_bytes)
    _rules_identity(data)
    return data


def _valid_capabilities(capabilities):
    if isinstance(capabilities, str) or not isinstance(capabilities, (tuple, list)):
        _reject("INVALID_PROFILE", "capabilities must be a sequence of identifiers",
                field="profile.capabilities")
    caps = tuple(capabilities)
    if (not caps
            or any(not isinstance(item, str) or not _ID.fullmatch(item) for item in caps)
            or len(set(caps)) != len(caps)):
        _reject("INVALID_PROFILE", "capabilities must be distinct inert identifiers",
                field="profile.capabilities")
    return caps


def typescript_profile_description(*, rules_path=None, rules=None, language=LANGUAGE,
                                   language_version=LANGUAGE_VERSION,
                                   capabilities=CAPABILITIES,
                                   max_rules_bytes=DEFAULT_MAX_RULES_BYTES):
    """Build the TypeScript ProfileDescription from explicit rules.

    ``profile_id`` and ``revision`` come from the rules payload (missing values
    are rejected, never defaulted). ``rules_digest`` is the SHA-256 of the exact
    raw rules file bytes, or of the canonical JSON bytes for built-in/mapping
    rules.
    """
    data, rules_digest = _rules_and_digest(
        rules=rules, rules_path=rules_path, max_bytes=max_rules_bytes)
    for field, value in (("language", language),
                         ("language_version", language_version)):
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            _reject("INVALID_FIELD", "expected nonempty, unpadded text",
                    field="profile." + field)
    if language != LANGUAGE:
        _reject("LANGUAGE_CONFLICT", "typescript profile description must be TypeScript",
                requested_language=language, registered=LANGUAGE)
    if language_version != LANGUAGE_VERSION:
        _reject("PROFILE_MISMATCH", "typescript profile requires the locked language version",
                field="profile.language_version", expected=LANGUAGE_VERSION,
                actual=language_version)
    profile_id, revision = _rules_identity(
        data, language=language, language_version=language_version)
    caps = _valid_capabilities(capabilities)
    return ProfileDescription(
        profile_id=profile_id,
        revision=revision,
        language=language,
        language_version=language_version,
        rules_digest=rules_digest,
        adapter=ADAPTER_ID,
        capabilities=caps,
    )


def register_typescript_profile(registry, *, rules_path=None, rules=None,
                                language=LANGUAGE, language_version=LANGUAGE_VERSION,
                                capabilities=CAPABILITIES,
                                max_rules_bytes=DEFAULT_MAX_RULES_BYTES):
    """Explicitly register the TypeScript ProfileDescription in ``registry``."""
    if not isinstance(registry, Registry):
        _reject("INVALID_FIELD", "expected a Profile Registry", field="registry")
    description = typescript_profile_description(
        rules_path=rules_path,
        rules=rules,
        language=language,
        language_version=language_version,
        capabilities=capabilities,
        max_rules_bytes=max_rules_bytes,
    )
    registry.register(description)
    return description


def build_typescript_snapshot(trusted_snapshot):
    """Validate a trusted snapshot and build the Registry.select mapping."""
    if not isinstance(trusted_snapshot, Mapping):
        _reject("INVALID_FIELD", "trusted snapshot must be a mapping",
                field="trusted_snapshot")
    _no_executable_config(trusted_snapshot, "trusted_snapshot")
    missing = [field for field in _SNAPSHOT_FIELDS
               if field not in trusted_snapshot or trusted_snapshot[field] is None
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
            _reject("INVALID_FIELD", "expected mapping", field="trusted_snapshot." + field)
    blobs = dict(trusted_snapshot["blobs"])
    build_targets = {}
    for name, row in trusted_snapshot["build_targets"].items():
        build_targets[name] = dict(row) if isinstance(row, Mapping) else row
    return {"repo": trusted_snapshot["repo"], "commit": trusted_snapshot["commit"],
            "blobs": blobs, "build_targets": build_targets}


def _need(evidence, key, location):
    if not isinstance(evidence, Mapping):
        _reject("INVALID_FIELD", "evidence must be a mapping", field=location)
    if key not in evidence or evidence[key] is None:
        _reject("MISSING_FIELD", "required evidence field missing",
                location=location, missing=[key])
    return evidence[key]


def validate_typescript_type_table(types, *, language=LANGUAGE, profile_id=None):
    """Validate an explicit TypeScript type table; reject Python fallback."""
    if language != LANGUAGE:
        _reject("CROSS_LANGUAGE_FALLBACK",
                "TypeScript type table cannot be resolved under another language",
                expected=LANGUAGE, actual=language, profile_id=profile_id)
    if types is None:
        _reject("MISSING_TYPE_TABLE", "explicit typescript type table required",
                location="build_target.types", missing=["types"], profile_id=profile_id)
    if not isinstance(types, Mapping):
        _reject("INVALID_TYPE_TABLE", "typescript type table must be a mapping",
                field="types", actual_type=type(types).__name__)
    if not types:
        _reject("MISSING_TYPE_TABLE", "typescript type table must not be empty",
                location="build_target.types", missing=["types"], profile_id=profile_id)
    normalized = {}
    for ref, entry in types.items():
        if not isinstance(ref, str) or not _ID.fullmatch(ref):
            _reject("INVALID_TYPE_TABLE", "type ref must be a short inert identifier",
                    ref=ref)
        if not isinstance(entry, Mapping):
            _reject("INVALID_TYPE_TABLE", "type entry must be a mapping", ref=ref)
        for bare_field in ("description", "value"):
            if (isinstance(entry.get(bare_field), str)
                    and _BARE_HASH.fullmatch(entry[bare_field])):
                _reject("INVALID_TYPE_TABLE",
                        "bare hash does not carry type semantics",
                        ref=ref, field=bare_field)
        if any(key in entry for key in ("builtin", "fallback", "python_builtin")):
            _reject("CROSS_LANGUAGE_FALLBACK",
                    "type entry must not declare Python/builtin fallback", ref=ref)
        domain = entry.get("domain")
        if not isinstance(domain, str) or not domain.strip() or domain != domain.strip():
            _reject("INVALID_TYPE_TABLE", "type entry requires a nonempty domain", ref=ref)
        lowered = domain.lower()
        if lowered.startswith("python") or ":python" in lowered:
            _reject("CROSS_LANGUAGE_FALLBACK",
                    "typescript type entry must not use a Python domain",
                    ref=ref, domain=domain)
        if not lowered.startswith("typescript"):
            _reject("INVALID_TYPE_TABLE", "type domain must be typescript-scoped",
                    ref=ref, domain=domain)
        match = entry.get("match")
        if match not in ("exact", "dynamic"):
            _reject("INVALID_TYPE_TABLE", "type entry match must be exact or dynamic",
                    ref=ref, actual=match)
        nullable = entry.get("nullable")
        if nullable is not None and type(nullable) is not bool:
            _reject("INVALID_TYPE_TABLE", "type entry nullable must be boolean",
                    ref=ref, actual=nullable)
        traits = entry.get("traits", [])
        if not isinstance(traits, (list, tuple)) or any(
                not isinstance(item, str) or not item.strip() for item in traits):
            _reject("INVALID_TYPE_TABLE", "type entry traits must be text names", ref=ref)
        normalized[ref] = {
            "ref": ref,
            "domain": domain,
            "match": match,
            "nullable": nullable,
            "nullable_present": "nullable" in entry,
            "traits": list(traits),
            "non_null_inferred": False,
        }
    return normalized


def resolve_typescript_type(ref, types, *, language=LANGUAGE, profile_id=None):
    """Resolve one ref strictly from the explicit TypeScript table."""
    if not isinstance(ref, str) or not _ID.fullmatch(ref):
        _reject("INVALID_FIELD", "type ref must be a short inert identifier",
                field="type_ref")
    table = validate_typescript_type_table(types, language=language, profile_id=profile_id)
    if ref not in table:
        _reject("TYPE_UNMAPPED",
                "type ref not present in explicit typescript table; no Python fallback",
                ref=ref, available=sorted(table), profile_id=profile_id)
    return dict(table[ref])


def check_toolchain_label(toolchain_version):
    """Classify a recorded toolchain label as TS 5.x + Node 22 or UNKNOWN."""
    text = toolchain_version if isinstance(toolchain_version, str) else ""
    ts_match = re.search(r"(?i)(?:typescript|tsc)\s*v?(\d+)(?:\.(\d+))?", text)
    node_match = re.search(r"(?i)node(?:\.js)?\s*v?(\d+)", text)
    reasons = []
    if ts_match is None:
        reasons.append({"tool": "typescript", "reason": "TOOLCHAIN_VERSION_UNPARSEABLE"})
    elif int(ts_match.group(1)) != TS_MAJOR:
        reasons.append({"tool": "typescript", "reason": "TOOLCHAIN_VERSION_MISMATCH",
                        "expected": f"{TS_MAJOR}.x", "actual": ts_match.group(0)})
    if node_match is None:
        reasons.append({"tool": "node", "reason": "TOOLCHAIN_VERSION_UNPARSEABLE"})
    elif int(node_match.group(1)) != NODE_MAJOR:
        reasons.append({"tool": "node", "reason": "TOOLCHAIN_VERSION_MISMATCH",
                        "expected": f"Node {NODE_MAJOR}.x", "actual": node_match.group(0)})
    return {"status": "OK" if not reasons else "UNKNOWN", "degraded": bool(reasons),
            "reasons": reasons, "training_eligible": False}


def select_typescript(registry, trusted_snapshot, target_path, build_target=None,
                      requested_language=None):
    """Select a TypeScript build binding; extensions never decide."""
    if not isinstance(registry, Registry):
        _reject("INVALID_FIELD", "expected a Profile Registry", field="registry")
    snapshot = build_typescript_snapshot(trusted_snapshot)
    selection = registry.select(snapshot, target_path, build_target, requested_language)
    if selection.language != LANGUAGE:
        _reject("PROFILE_MISMATCH", "typescript adapter requires a TypeScript selection",
                field="language", actual=selection.language, expected=LANGUAGE,
                evidence_refs=list(selection.evidence_refs))
    row = snapshot["build_targets"][selection.build_target]
    validate_typescript_type_table(row.get("types"), language=selection.language,
                                   profile_id=selection.profile_id)
    toolchain = check_toolchain_label(selection.toolchain_version)
    if toolchain["status"] != "OK":
        _reject("TOOLCHAIN_UNSUPPORTED",
                "toolchain evidence is outside TS 5.x + Node 22",
                toolchain_version=selection.toolchain_version,
                reasons=toolchain["reasons"], evidence_refs=list(selection.evidence_refs))
    return selection


def check_tsconfig_evidence(evidence):
    """Explicit TS config checks: strictNullChecks on, no JSX/DOM/loader/alias gaps."""
    if not isinstance(evidence, Mapping):
        _reject("INVALID_FIELD", "tsconfig evidence must be a mapping", field="tsconfig")
    strict = _need(evidence, "strict_null_checks", "tsconfig")
    if type(strict) is not bool:
        _reject("INVALID_FIELD", "strict_null_checks must be boolean",
                field="tsconfig.strict_null_checks")
    if strict is not True:
        _reject("TS_CONFIG_UNSUPPORTED", "first batch requires strictNullChecks enabled",
                field="tsconfig.strict_null_checks", actual=strict)
    flags = {}
    for snake, camel in (("exact_optional_property_types", "exactOptionalPropertyTypes"),
                         ("no_unchecked_indexed_access", "noUncheckedIndexedAccess")):
        value = _need(evidence, snake, "tsconfig")
        if type(value) is not bool:
            _reject("INVALID_FIELD", "compiler option evidence must be boolean",
                    field="tsconfig." + snake)
        flags[camel] = value
    if "jsx" not in evidence:
        _reject("MISSING_FIELD", "required evidence field missing",
                location="tsconfig", missing=["jsx"])
    jsx = evidence["jsx"]
    if not (jsx is False or jsx is None or jsx == "none"):
        _reject("TS_CONFIG_UNSUPPORTED", "first batch accepts no-JSX .ts only",
                field="tsconfig.jsx", actual=jsx)
    module = _need(evidence, "module", "tsconfig")
    resolution = _need(evidence, "module_resolution", "tsconfig")
    for field, value in (("module", module), ("module_resolution", resolution)):
        if (not isinstance(value, str) or not value.strip()
                or value.lower() in {"unknown", "none", "auto"}):
            _reject("TS_MODULE_UNKNOWN", "explicit module mode and resolution required",
                    field="tsconfig." + field, actual=value)
    inheritance = _need(evidence, "inheritance", "tsconfig")
    if (not isinstance(inheritance, (list, tuple)) or not inheritance
            or any(not isinstance(item, str) or not item.strip() for item in inheritance)):
        _reject("MISSING_FIELD", "tsconfig inheritance must be explicit",
                location="tsconfig", missing=["inheritance"])
    lock = _need(evidence, "package_lock", "tsconfig")
    if not isinstance(lock, str) or not lock.strip():
        _reject("MISSING_FIELD", "package lock evidence required",
                location="tsconfig", missing=["package_lock"])
    lib = _need(evidence, "lib", "tsconfig")
    if not isinstance(lib, (list, tuple)) or any(not isinstance(item, str) for item in lib):
        _reject("INVALID_FIELD", "tsconfig lib must be a list of names",
                field="tsconfig.lib")
    for item in lib:
        lowered = item.lower()
        if lowered == "dom" or lowered.startswith("dom."):
            _reject("TS_DOM_RUNTIME_DEPENDENCY",
                    "DOM runtime dependency is rejected in first batch",
                    field="tsconfig.lib", entry=item)
    loaders = _need(evidence, "runtime_loaders", "tsconfig")
    if not isinstance(loaders, (list, tuple)) or any(not isinstance(item, str) for item in loaders):
        _reject("INVALID_FIELD", "runtime_loaders must be a list",
                field="tsconfig.runtime_loaders")
    active_loaders = [item for item in loaders if item.strip()]
    if active_loaders:
        _reject("TS_LOADER_DEPENDENCY",
                "runtime loader dependency is rejected in first batch",
                field="tsconfig.runtime_loaders", entries=active_loaders)
    aliases = _need(evidence, "path_aliases", "tsconfig")
    if not isinstance(aliases, Mapping):
        _reject("INVALID_FIELD", "path_aliases must be a mapping",
                field="tsconfig.path_aliases")
    for alias, target in aliases.items():
        if (not isinstance(alias, str) or not alias.strip()
                or not isinstance(target, str) or not target.strip()
                or target.lower() in {"unknown", "unresolved"}):
            _reject("UNRESOLVED_PATH_ALIAS", "path alias is unresolved",
                    alias=alias, target=target)
    return {
        "status": "PASS",
        "compiler_options": {"strictNullChecks": True, **flags},
        "inheritance": list(inheritance),
        "package_lock": lock,
        "module": module,
        "module_resolution": resolution,
        "lib": list(lib),
        "path_aliases": dict(aliases),
        "training_eligible": False,
    }


_COLLAPSING_OPERATORS = {"==", "!=", "loose_equality", "truthiness", "logical_or", "||"}
_FOUR_STATE_KEYS = ("missing_key", "own_undefined", "null", "zero")
_NULLISH_OPERATORS = {"??", "nullish_coalescing", "nullish"}
_REJECTED_MARKERS = {"rejected", "reject", "error", "overflow", "err"}


def check_presence_nullish_evidence(evidence):
    """TS1/TS2: four distinct states and nullish-coalescing default rules."""
    if not isinstance(evidence, Mapping):
        _reject("INVALID_FIELD", "presence evidence must be a mapping", field="presence")
    four = _need(evidence, "four_states", "presence")
    if not isinstance(four, Mapping):
        _reject("INVALID_FIELD", "four_states must be a mapping",
                field="presence.four_states")
    missing = [key for key in _FOUR_STATE_KEYS if key not in four]
    if missing:
        _reject("MISSING_FIELD", "all four presence states are required",
                location="presence.four_states", missing=missing)
    labels = [four[key] for key in _FOUR_STATE_KEYS]
    if any(not isinstance(label, str) or not label.strip() for label in labels):
        _reject("INVALID_FIELD", "state labels must be nonempty text",
                field="presence.four_states")
    states = dict(zip(_FOUR_STATE_KEYS, labels))
    if (len(set(labels)) != 4
            or any(label.lower() in {"collapsed", "merged", "same", "nullish"}
                   for label in labels)):
        _reject("TS_NULLISH_COLLAPSE", "four presence states must be distinct",
                states=states)
    operator = _need(evidence, "operator", "presence")
    if (not isinstance(operator, str) or not operator.strip()
            or operator.strip() in _COLLAPSING_OPERATORS):
        _reject("TS_NULLISH_COLLAPSE",
                "loose equality or truthiness cannot distinguish four states",
                field="presence.operator", operator=operator)
    rule = _need(evidence, "default_rule", "presence")
    if not isinstance(rule, Mapping):
        _reject("INVALID_FIELD", "default_rule must be a mapping",
                field="presence.default_rule")
    rule_operator = _need(rule, "operator", "presence.default_rule")
    if not isinstance(rule_operator, str) or rule_operator.strip() in _COLLAPSING_OPERATORS:
        _reject("TS_ZERO_COLLAPSED", "logical or / truthiness collapses 0 to the default",
                field="presence.default_rule.operator", operator=rule_operator)
    if rule_operator not in _NULLISH_OPERATORS:
        _reject("TS_DEFAULT_RULE_VIOLATION", "nullish coalescing operator required",
                field="presence.default_rule.operator", actual=rule_operator)
    default = _need(rule, "default", "presence.default_rule")
    if type(default) is not int or default != 9:
        _reject("TS_DEFAULT_RULE_VIOLATION", "TS2 baseline default must be 9",
                field="presence.default_rule.default", expected=9, actual=default)
    observed = _need(rule, "observed", "presence.default_rule")
    if not isinstance(observed, Mapping):
        _reject("INVALID_FIELD", "observed must be a mapping",
                field="presence.default_rule.observed")
    expected = {"zero": 0, "null": 9, "undefined": 9}
    missing = [key for key in expected if key not in observed]
    if missing:
        _reject("MISSING_FIELD", "default_rule observed values missing",
                location="presence.default_rule.observed", missing=missing)
    for key, want in expected.items():
        actual = observed[key]
        if type(actual) is not type(want) or actual != want:
            _reject("TS_DEFAULT_RULE_VIOLATION",
                    "0 must remain 0; null/undefined use default 9",
                    field="presence.default_rule.observed." + key,
                    expected=want, actual=actual)
    return {
        "status": "PASS",
        "four_states": states,
        "default_rule": {"operator": rule_operator, "default": default,
                         "observed": dict(observed)},
        "training_eligible": False,
    }


def check_safe_integer_evidence(evidence):
    """TS3: safe-integer boundary checked, Number.isFinite alone is insufficient."""
    if not isinstance(evidence, Mapping):
        _reject("INVALID_FIELD", "numeric evidence must be a mapping", field="numeric")
    policy = _need(evidence, "policy", "numeric")
    if policy != "checked":
        code = "TS_BIGINT_RETURN_SWAP" if policy == "bigint" else "TS_NUMERIC_POLICY_UNSUPPORTED"
        _reject(code, "first batch requires checked number policy without bigint swap",
                field="numeric.policy", actual=policy)
    if bool(evidence.get("return_type_changed")):
        _reject("TS_BIGINT_RETURN_SWAP", "return type must not change to bigint implicitly",
                field="numeric.return_type_changed")
    bound = _need(evidence, "max_safe_integer", "numeric")
    if type(bound) is not int or bound != MAX_SAFE_INTEGER:
        _reject("TS_SAFE_INTEGER_BOUND", "MAX_SAFE_INTEGER must be exact",
                field="numeric.max_safe_integer", expected=MAX_SAFE_INTEGER, actual=bound)
    guards = _need(evidence, "guards", "numeric")
    if not isinstance(guards, (list, tuple)) or any(not isinstance(g, str) for g in guards):
        _reject("INVALID_FIELD", "guards must be a list of names", field="numeric.guards")
    allowed = {"number.issafeinteger", "max_safe_integer", "safe_integer_range",
               "checked_safe_integer"}
    if not any(guard.lower() in allowed for guard in guards):
        _reject("TS_SAFE_INTEGER_UNCHECKED",
                "Number.isFinite alone is insufficient; safe-integer guard required",
                field="numeric.guards", guards=list(guards))
    boundary = _need(evidence, "boundary", "numeric")
    overflow = _need(evidence, "overflow", "numeric")
    if not isinstance(boundary, Mapping) or not isinstance(overflow, Mapping):
        _reject("INVALID_FIELD", "boundary and overflow evidence must be mappings",
                field="numeric")
    if (type(boundary.get("input")) is not int
            or boundary.get("input") != MAX_SAFE_INTEGER
            or type(boundary.get("result")) is not int
            or boundary.get("result") != MAX_SAFE_INTEGER):
        _reject("TS_SAFE_INTEGER_UNCHECKED",
                "boundary case must return exact MAX_SAFE_INTEGER",
                field="numeric.boundary", boundary=dict(boundary))
    over_input = overflow.get("input")
    if type(over_input) is not int or over_input != MAX_SAFE_INTEGER + 1:
        _reject("TS_SAFE_INTEGER_UNCHECKED", "overflow case must test MAX_SAFE_INTEGER + 1",
                field="numeric.overflow.input", actual=over_input)
    if "result" not in overflow:
        _reject("MISSING_FIELD", "overflow case result missing",
                location="numeric.overflow", missing=["result"])
    result = overflow["result"]
    rejected = (
        (isinstance(result, str) and result.lower() in _REJECTED_MARKERS)
        or (isinstance(result, Mapping)
            and (result.get("rejected") is True
                 or str(result.get("status", "")).lower() in _REJECTED_MARKERS))
    )
    if not rejected:
        _reject("TS_SAFE_INTEGER_OVERFLOW_ACCEPTED",
                "MAX_SAFE_INTEGER + 1 must be rejected",
                field="numeric.overflow.result", actual=result)
    return {"status": "PASS", "policy": policy, "max_safe_integer": bound,
            "guards": list(guards), "training_eligible": False}


def check_readonly_alias_evidence(evidence):
    """TS4: readonly is not freeze; fresh array and alias effects must be tested."""
    if not isinstance(evidence, Mapping):
        _reject("INVALID_FIELD", "alias evidence must be a mapping", field="alias")
    readonly = _need(evidence, "readonly_declared", "alias")
    if type(readonly) is not bool:
        _reject("INVALID_FIELD", "readonly_declared must be boolean",
                field="alias.readonly_declared")
    assertion = evidence.get("type_assertion", False)
    if isinstance(assertion, Mapping):
        if (assertion.get("masks_key_fact") is True
                or assertion.get("kind") in {"as", "non_null_assertion", "readonly_cast"}):
            _reject("TS_ASSERTION_MASK", "type assertion must not mask alias facts",
                    field="alias.type_assertion")
    elif assertion is not False and assertion is not None:
        _reject("TS_ASSERTION_MASK", "type assertion must not replace effect evidence",
                field="alias.type_assertion", actual=assertion)
    effect = _need(evidence, "effect_test", "alias")
    if not isinstance(effect, Mapping):
        _reject("TS_READONLY_EFFECT_MISSING",
                "readonly type cannot replace an effect test", field="alias.effect_test")
    if effect.get("sort_mode") in {"in_place", "in_place_sort", "mutating",
                                   "Array.prototype.sort"}:
        _reject("TS_INPLACE_MUTATION", "in-place sort violates fresh-array contract",
                field="alias.effect_test.sort_mode", actual=effect.get("sort_mode"))
    required = ("original_before", "original_after", "second_alias_before",
                "second_alias_after", "result", "result_is_new_object")
    missing = [key for key in required if key not in effect]
    if missing:
        _reject("MISSING_FIELD", "alias effect test fields missing",
                location="alias.effect_test", missing=missing)
    before = effect["original_before"]
    if not isinstance(before, list) or not isinstance(effect["result"], list):
        _reject("INVALID_FIELD", "alias effect arrays must be lists",
                field="alias.effect_test")
    if (effect["original_after"] != before
            or effect["second_alias_after"] != effect["second_alias_before"]):
        _reject("TS_ALIAS_MUTATED", "original array or second alias was mutated",
                field="alias.effect_test")
    if effect["result_is_new_object"] is not True or effect["result"] != sorted(before):
        _reject("TS_ALIAS_MUTATED", "result must be a new sorted array",
                field="alias.effect_test.result")
    return {"status": "PASS", "readonly_declared": readonly,
            "result": list(effect["result"]), "training_eligible": False}


def check_discriminated_union_evidence(evidence):
    """TS5: branch on discriminant; ok=false with code=0 still selects failure."""
    if not isinstance(evidence, Mapping):
        _reject("INVALID_FIELD", "union evidence must be a mapping", field="union")
    discriminant = _need(evidence, "discriminant", "union")
    if not isinstance(discriminant, str) or not discriminant.strip():
        _reject("INVALID_FIELD", "discriminant must be nonempty text",
                field="union.discriminant")
    selector = _need(evidence, "branch_selector", "union")
    if (not isinstance(selector, str)
            or selector.strip() in {"code", "code_truthiness", "truthiness", "code_truthy"}
            or selector != discriminant):
        _reject("TS_TRUTHINESS_BRANCH",
                "must branch on discriminant, not truthiness of code",
                field="union.branch_selector", expected=discriminant, selector=selector)
    cases = _need(evidence, "cases", "union")
    if not isinstance(cases, list) or not cases:
        _reject("TS_BRANCH_COVERAGE_MISSING", "union cases must be explicit",
                field="union.cases")
    seen_zero_failure = False
    for index, case in enumerate(cases):
        location = f"union.cases[{index}]"
        if not isinstance(case, Mapping):
            _reject("INVALID_FIELD", "union case must be a mapping", field=location)
        for key in ("value", "code", "selected_label"):
            if key not in case:
                _reject("MISSING_FIELD", "union case field missing",
                        location=location, missing=[key])
        value = case["value"]
        if type(value) is not bool:
            _reject("INVALID_FIELD", "discriminant value must be boolean",
                    field=location + ".value", actual=value)
        if type(case["code"]) is not int:
            _reject("INVALID_FIELD", "union case code must be an integer",
                    field=location + ".code", actual=case["code"])
        expected = "success" if value else "failure"
        selected = str(case["selected_label"]).lower()
        if selected not in {"success", "failure"}:
            _reject("INVALID_FIELD", "selected_label must be success or failure",
                    field=location + ".selected_label", actual=case["selected_label"])
        if selected != expected:
            _reject("TS_TRUTHINESS_BRANCH", "code truthiness selects the wrong union branch",
                    field=location, value=value, case_code=case["code"],
                    selected_label=case["selected_label"], expected_label=expected)
        if value is False and case["code"] == 0:
            seen_zero_failure = True
    if not seen_zero_failure:
        _reject("TS_BRANCH_COVERAGE_MISSING",
                "union cases must cover ok=false with code=0", field="union.cases")
    return {"status": "PASS", "discriminant": discriminant, "cases": len(cases),
            "training_eligible": False}


def check_no_any_or_assertion_masking(evidence):
    """Proposal §4.1: reject any/type assertions that mask key facts."""
    if not isinstance(evidence, Mapping):
        _reject("INVALID_FIELD", "typing evidence must be a mapping", field="typing")
    any_used = _need(evidence, "any_used", "typing")
    if type(any_used) is not bool:
        _reject("INVALID_FIELD", "any_used must be boolean", field="typing.any_used")
    key_typed = _need(evidence, "key_facts_typed_without_any", "typing")
    if type(key_typed) is not bool:
        _reject("INVALID_FIELD", "key_facts_typed_without_any must be boolean",
                field="typing.key_facts_typed_without_any")
    if any_used and not key_typed:
        _reject("TS_ANY_BYPASS", "any must not bypass checking of key facts",
                field="typing.any_used")
    assertions = _need(evidence, "assertions", "typing")
    if not isinstance(assertions, (list, tuple)):
        _reject("INVALID_FIELD", "assertions must be a list", field="typing.assertions")
    for index, item in enumerate(assertions):
        if not isinstance(item, Mapping):
            _reject("INVALID_FIELD", "assertion record must be a mapping",
                    field=f"typing.assertions[{index}]")
        if "masks_key_fact" in item and type(item["masks_key_fact"]) is not bool:
            _reject("INVALID_FIELD", "masks_key_fact must be boolean",
                    field=f"typing.assertions[{index}].masks_key_fact")
        if item.get("masks_key_fact") is True:
            _reject("TS_ASSERTION_MASK", "type assertion masks a key fact",
                    field=f"typing.assertions[{index}]", site=item.get("site"))
    return {"status": "PASS", "any_used": any_used, "assertions": len(assertions),
            "training_eligible": False}


def check_module_run_evidence(evidence, toolchain=None):
    """TS6: config alias and runtime entry resolve to one implementation.

    Missing Node/toolchain is T/UNKNOWN (infrastructure), never a business FAIL.
    """
    if not isinstance(evidence, Mapping):
        _reject("INVALID_FIELD", "module evidence must be a mapping", field="module")
    if toolchain is not None and (
            not isinstance(toolchain, Mapping)
            or toolchain.get("status") != "AVAILABLE"):
        return {"status": "UNKNOWN", "reason": "INFRA_FAILURE",
                "toolchain_status": (toolchain.get("status")
                                     if isinstance(toolchain, Mapping) else None),
                "toolchain_reasons": (list(toolchain.get("reasons", []))
                                      if isinstance(toolchain, Mapping) else []),
                "training_eligible": False}
    if evidence.get("node_missing") is True:
        return {"status": "UNKNOWN", "reason": "INFRA_FAILURE",
                "detail": "missing Node is T, not a business failure",
                "training_eligible": False}
    if "node_missing" in evidence and type(evidence["node_missing"]) is not bool:
        _reject("INVALID_FIELD", "node_missing must be boolean",
                field="module.node_missing")
    mode = _need(evidence, "module_mode", "module")
    if (not isinstance(mode, str) or not mode.strip()
            or mode.lower() in {"unknown", "none", "auto"}):
        _reject("TS_MODULE_UNKNOWN", "module mode is not established",
                field="module.module_mode", actual=mode)
    aliases = _need(evidence, "path_aliases", "module")
    if not isinstance(aliases, Mapping):
        _reject("INVALID_FIELD", "path_aliases must be a mapping",
                field="module.path_aliases")
    for alias, target in aliases.items():
        if not isinstance(alias, str) or not alias.strip() or "\x00" in alias:
            _reject("INVALID_FIELD", "path alias key must be nonempty text",
                    field="module.path_aliases", alias=alias)
        if (not isinstance(target, str) or not target.strip() or "\x00" in target
                or target.lower() in {"unknown", "unresolved"}):
            _reject("UNRESOLVED_PATH_ALIAS", "path alias does not resolve",
                    alias=alias, target=target)
    configured = _need(evidence, "configured_target", "module")
    runtime = _need(evidence, "runtime_target", "module")
    for field, value in (("configured_target", configured), ("runtime_target", runtime)):
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            _reject("INVALID_FIELD", "target must be a nonempty path",
                    field="module." + field, actual=value)
    if configured != runtime:
        _reject("TS_MODULE_TARGET_MISMATCH",
                "configured alias and runtime entry resolve to different implementations",
                configured_target=configured, runtime_target=runtime)
    command = _need(evidence, "run_command", "module")
    if (not isinstance(command, (list, tuple)) or not command
            or any(not isinstance(part, str) or not part for part in command)):
        _reject("MISSING_FIELD", "explicit runtime command required",
                location="module", missing=["run_command"])
    if any("\x00" in part for part in command):
        _reject("INVALID_FIELD", "runtime command must not contain NUL bytes",
                field="module.run_command")
    return {"status": "PASS", "module_mode": mode, "configured_target": configured,
            "runtime_target": runtime, "run_command": list(command),
            "training_eligible": False}


_SEMANTIC_CHECKS = (
    ("tsconfig", check_tsconfig_evidence),
    ("presence_nullish", check_presence_nullish_evidence),
    ("safe_integer", check_safe_integer_evidence),
    ("readonly_alias", check_readonly_alias_evidence),
    ("discriminated_union", check_discriminated_union_evidence),
    ("typing", check_no_any_or_assertion_masking),
    ("module_run", check_module_run_evidence),
)


def evaluate_typescript_semantics(evidence, toolchain=None):
    """Evaluate all TS semantic checks; absent evidence stays UNKNOWN."""
    if not isinstance(evidence, Mapping):
        _reject("INVALID_FIELD", "semantic evidence must be a mapping", field="evidence")
    checks = {}
    for name, checker in _SEMANTIC_CHECKS:
        if name not in evidence or evidence[name] is None:
            checks[name] = {"status": "UNKNOWN", "reason": "EVIDENCE_MISSING"}
            continue
        try:
            checks[name] = (checker(evidence[name], toolchain=toolchain)
                            if name == "module_run" else checker(evidence[name]))
        except ProfileRegistryError as exc:
            checks[name] = {"status": "FAIL", "code": exc.code,
                            "message": exc.message, "details": dict(exc.details)}
    statuses = {item["status"] for item in checks.values()}
    if "FAIL" in statuses:
        overall = "FAIL"
    elif statuses == {"PASS"}:
        overall = "PASS"
    else:
        overall = "UNKNOWN"
    return {"status": overall, "checks": checks, "training_eligible": False,
            "formal_export": False}


def _parse_version(text):
    if not isinstance(text, str):
        return None
    match = _VERSION.search(text)
    return tuple(int(part) for part in match.groups()) if match else None


def _run_process(argv, *, cwd=None, timeout=10, runner=None, env=None):
    if runner is not None:
        try:
            result = runner(list(argv), cwd=cwd, timeout=timeout)
        except FileNotFoundError:
            return {"returncode": None, "reason": "TOOLCHAIN_MISSING"}
        except subprocess.TimeoutExpired:
            return {"returncode": None, "reason": "TIMEOUT"}
        except ValueError as exc:
            return {"returncode": None, "reason": "INVALID_COMMAND",
                    "error": type(exc).__name__}
        except OSError as exc:
            return {"returncode": None, "reason": "TOOLCHAIN_PROBE_FAILED",
                    "error": type(exc).__name__}
        if not isinstance(result, Mapping):
            return {"returncode": None, "reason": "RUNNER_INVALID"}
        return {"returncode": result.get("returncode"),
                "stdout": str(result.get("stdout", ""))[-2000:],
                "stderr": str(result.get("stderr", ""))[-2000:]}
    try:
        completed = subprocess.run(
            list(argv), cwd=cwd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            check=False, shell=False, env=env,
        )
    except FileNotFoundError:
        return {"returncode": None, "reason": "TOOLCHAIN_MISSING"}
    except subprocess.TimeoutExpired:
        return {"returncode": None, "reason": "TIMEOUT"}
    except ValueError as exc:
        return {"returncode": None, "reason": "INVALID_COMMAND",
                "error": type(exc).__name__}
    except OSError as exc:
        return {"returncode": None, "reason": "TOOLCHAIN_PROBE_FAILED",
                "error": type(exc).__name__}
    return {"returncode": completed.returncode,
            "stdout": (completed.stdout or "")[-2000:],
            "stderr": (completed.stderr or "")[-2000:]}


def _node_env(node_bin):
    """Return an environment with the probed Node directory first on PATH."""
    env = dict(os.environ)
    if not isinstance(node_bin, (str, Path)) or not str(node_bin).strip():
        return env
    text = str(node_bin)
    if os.sep in text or (os.altsep and os.altsep in text):
        node_dir = str(Path(text).expanduser().parent)
    else:
        resolved = shutil.which(text)
        if not resolved:
            return env
        node_dir = str(Path(resolved).parent)
    current = env.get("PATH", "")
    env["PATH"] = node_dir + (os.pathsep + current if current else "")
    return env


def _nvm_bin_dirs():
    """Return active NVM_BIN and nvm version bin dirs, matching major first."""
    candidates = []
    nvm_bin = os.environ.get("NVM_BIN")
    if nvm_bin:
        candidates.append((nvm_bin, "NVM_BIN"))
    nvm_dir = os.environ.get("NVM_DIR")
    base = Path(nvm_dir).expanduser() if nvm_dir else Path.home() / ".nvm"
    versions = base / "versions" / "node"
    try:
        entries = list(versions.iterdir()) if versions.is_dir() else []
    except OSError:
        entries = []
    scored = []
    for entry in entries:
        match = _VERSION.search(entry.name)
        if match is None:
            continue
        numeric = tuple(int(part) for part in match.groups())
        scored.append(((numeric[0] == NODE_MAJOR, numeric), entry / "bin"))
    scored.sort(key=lambda item: item[0], reverse=True)
    for _, path in scored:
        candidates.append((str(path), "nvm_versions"))
    return candidates


def _discovery_bin_dirs(preferred=()):
    """Ordered search dirs: explicit sibling, NVM_BIN, all PATH dirs, nvm."""
    candidates = list(preferred)
    candidates.extend(_nvm_bin_dirs())
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if directory:
            candidates.append((directory, "PATH"))
    ordered = []
    seen = set()
    for directory, source in candidates:
        if not isinstance(directory, str) or not directory.strip():
            continue
        key = os.path.normcase(os.path.normpath(directory))
        if key in seen:
            continue
        seen.add(key)
        ordered.append((directory, source))
    return ordered


def _bin_dir_hint(binary):
    """Return a sibling-dir hint only when the path has a directory component."""
    if not isinstance(binary, (str, Path)) or not str(binary).strip():
        return []
    text = str(binary)
    if os.sep in text or (os.altsep and os.altsep in text):
        return [(str(Path(text).expanduser().parent), "sibling")]
    return []


def _tool_candidates(tool_name, explicit, preferred_dirs=()):
    """Resolve explicit candidate verbatim or scan discovery dirs via which."""
    if explicit is not None:
        if not isinstance(explicit, (str, Path)) or not str(explicit).strip():
            return []
        return [(str(explicit), "explicit")]
    candidates = []
    seen = set()
    for directory, source in _discovery_bin_dirs(preferred=preferred_dirs):
        found = shutil.which(tool_name, path=directory)
        if not found:
            continue
        key = os.path.normcase(os.path.normpath(found))
        if key in seen:
            continue
        seen.add(key)
        candidates.append((found, source))
    return candidates


def _probe_tool_candidates(name, candidates, arg, major, expected, *,
                           runner, timeout, env=None):
    attempts = []
    for binary, source in candidates:
        run = _run_process([binary, arg], timeout=timeout, runner=runner, env=env)
        if run.get("returncode") != 0:
            reason = run.get("reason") or "TOOLCHAIN_PROBE_FAILED"
            attempts.append({"binary": str(binary), "source": source,
                             "status": "UNKNOWN", "reason": reason,
                             "expected": expected,
                             "returncode": run.get("returncode"),
                             "stderr": run.get("stderr", "")})
            continue
        parsed = _parse_version(run.get("stdout", ""))
        if parsed is None:
            attempts.append({"binary": str(binary), "source": source,
                             "status": "UNKNOWN",
                             "reason": "TOOLCHAIN_VERSION_UNPARSEABLE",
                             "expected": expected})
            continue
        actual = ".".join(str(part) for part in parsed)
        if parsed[0] == major:
            return {"binary": str(binary), "status": "OK", "version": actual,
                    "expected": expected, "source": source,
                    "attempts": len(attempts) + 1}
        attempts.append({"binary": str(binary), "source": source,
                         "status": "UNKNOWN",
                         "reason": "TOOLCHAIN_VERSION_MISMATCH",
                         "expected": expected, "version": actual,
                         "actual": actual})
    if not attempts:
        return {"binary": None, "status": "UNKNOWN",
                "reason": "TOOLCHAIN_MISSING", "expected": expected,
                "attempts": 0, "candidates": []}
    chosen = next((item for item in attempts
                   if item.get("reason") != "TOOLCHAIN_MISSING"), attempts[0])
    result = dict(chosen)
    result["status"] = "UNKNOWN"
    result["candidates"] = attempts
    return result


def probe_typescript_toolchain(*, node_path=None, tsc_path=None, runner=None, timeout=10):
    """Probe node/tsc via explicit paths, PATH and nvm; degrade to UNKNOWN."""
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        _reject("INVALID_FIELD", "timeout must be positive", field="timeout")
    node_candidates = _tool_candidates(
        "node", node_path, preferred_dirs=_bin_dir_hint(tsc_path))
    node_tool = _probe_tool_candidates(
        "node", node_candidates, "--version", NODE_MAJOR, f"Node {NODE_MAJOR}.x",
        runner=runner, timeout=timeout)
    node_env = (_node_env(node_tool.get("binary"))
                if node_tool.get("status") == "OK" else None)
    preferred = []
    if node_tool.get("status") == "OK":
        preferred.extend(_bin_dir_hint(node_tool.get("binary")))
    preferred.extend(_bin_dir_hint(node_path))
    tsc_candidates = _tool_candidates("tsc", tsc_path, preferred_dirs=preferred)
    tsc_tool = _probe_tool_candidates(
        "typescript", tsc_candidates, "--version", TS_MAJOR,
        f"TypeScript {TS_MAJOR}.x", runner=runner, timeout=timeout, env=node_env)
    tools = {"node": node_tool, "typescript": tsc_tool}
    reasons = []
    for name, tool in tools.items():
        if tool.get("status") == "OK":
            continue
        entry = {"tool": name, "reason": tool.get("reason", "TOOLCHAIN_MISSING"),
                 "expected": tool.get("expected")}
        actual = tool.get("actual", tool.get("version"))
        if actual is not None:
            entry["actual"] = actual
        reasons.append(entry)
    available = all(item.get("status") == "OK" for item in tools.values())
    version = (f"TypeScript {tsc_tool['version']} / Node {node_tool['version']}"
               if available else None)
    return {"status": "AVAILABLE" if available else "UNKNOWN",
            "degraded": not available, "tools": tools, "reasons": reasons,
            "toolchain_version": version, "training_eligible": False}


def _step_result(run):
    if run.get("returncode") is None:
        return {"status": "UNKNOWN", "reason": run.get("reason", "INFRASTRUCTURE_ERROR"),
                "returncode": None, "stderr": run.get("stderr", "")}
    status = "PASS" if run["returncode"] == 0 else "FAIL"
    return {"status": status, "returncode": run["returncode"],
            "stdout": run.get("stdout", ""), "stderr": run.get("stderr", "")}


def _project_input_problem(root, config, out, max_bytes):
    """Return an explicit UNKNOWN reason for oversized/non-UTF-8 project inputs."""
    def inspect(path):
        try:
            size = path.stat().st_size
        except OSError as exc:
            return {"reason": "INPUT_UNREADABLE", "path": str(path),
                    "error": type(exc).__name__}
        if size > max_bytes:
            return {"reason": "INPUT_TOO_LARGE", "path": str(path),
                    "max_bytes": max_bytes, "actual_bytes": size}
        try:
            raw = path.read_bytes()
        except OSError as exc:
            return {"reason": "INPUT_UNREADABLE", "path": str(path),
                    "error": type(exc).__name__}
        if len(raw) > max_bytes:
            return {"reason": "INPUT_TOO_LARGE", "path": str(path),
                    "max_bytes": max_bytes, "actual_bytes": len(raw)}
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError:
            return {"reason": "INPUT_ENCODING_INVALID", "path": str(path)}
        return None

    problem = inspect(config)
    if problem is not None:
        return problem
    try:
        candidates = sorted(root.rglob("*"))
    except OSError as exc:
        return {"reason": "INPUT_UNREADABLE", "path": str(root),
                "error": type(exc).__name__}
    for path in candidates:
        if not path.is_file() or path.suffix not in _TS_SOURCE_SUFFIXES:
            continue
        if out in path.parents:
            continue
        try:
            relative = path.relative_to(root)
        except ValueError:
            continue
        if any(part in {"node_modules", ".git"} for part in relative.parts):
            continue
        problem = inspect(path)
        if problem is not None:
            return problem
    return None


def _probe_tool_ok(tool, major):
    if not isinstance(tool, Mapping) or tool.get("status") != "OK":
        return False
    binary = tool.get("binary")
    if not isinstance(binary, str) or not binary:
        return False
    parsed = _parse_version(tool.get("version"))
    return parsed is not None and parsed[0] == major


def run_typescript_validation(*, project_root, tsconfig_path, test_command, out_dir,
                              runner=None, probe=None, timeout=120,
                              max_source_bytes=DEFAULT_MAX_SOURCE_BYTES):
    """Run tsc --noEmit, tsc emit to out_dir, then a locked test command.

    If the toolchain is missing or version-mismatched, or any step hits an
    infrastructure error, the affected step and overall status are UNKNOWN.
    PASS requires probe AVAILABLE and all three command exit codes == 0; a
    nonzero compile/test exit is FAIL. Exit status is the only adapter-level
    signal; case selection and independent assertions stay with the trusted
    driver (proposal §6.3).
    """
    _positive_byte_limit(max_source_bytes, "max_source_bytes")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        _reject("INVALID_FIELD", "timeout must be positive", field="timeout")
    for field, value in (("project_root", project_root), ("tsconfig_path", tsconfig_path),
                         ("out_dir", out_dir)):
        if (not isinstance(value, (str, Path)) or not str(value).strip()
                or "\x00" in str(value)):
            _reject("INVALID_FIELD", "path must be nonempty without NUL bytes",
                    field=field)
    if (not isinstance(test_command, (list, tuple)) or not test_command
            or any(not isinstance(part, str) or not part or "\x00" in part
                   for part in test_command)):
        _reject("INVALID_FIELD", "test_command must be an explicit list of arguments",
                field="test_command")
    root = Path(project_root).resolve()
    config = Path(tsconfig_path).resolve()
    out = Path(out_dir).resolve()
    if out == root:
        _reject("INVALID_FIELD", "out_dir must be an independent output directory",
                field="out_dir")
    if probe is not None and not isinstance(probe, Mapping):
        _reject("INVALID_FIELD", "probe must be a mapping", field="probe")
    probe = probe if probe is not None else probe_typescript_toolchain(
        runner=runner, timeout=min(10, timeout))
    result = {"toolchain": dict(probe), "training_eligible": False, "formal_export": False,
              "evidence_limit": "exit status only; case selection needs the trusted driver",
              "commands": []}
    if probe.get("status") != "AVAILABLE":
        result.update({
            "status": "UNKNOWN",
            "reason": "INFRA_FAILURE",
            "reasons": list(probe.get("reasons", [])),
            "compile": {"status": "UNKNOWN", "reason": "TOOLCHAIN_UNAVAILABLE"},
            "emit": {"status": "UNKNOWN", "reason": "TOOLCHAIN_UNAVAILABLE"},
            "test": {"status": "UNKNOWN", "reason": "TOOLCHAIN_UNAVAILABLE"},
        })
        return result
    if not config.is_file():
        result.update({
            "status": "UNKNOWN", "reason": "TS_CONFIG_MISSING",
            "compile": {"status": "UNKNOWN", "reason": "TS_CONFIG_MISSING"},
            "emit": {"status": "UNKNOWN", "reason": "TS_CONFIG_MISSING"},
            "test": {"status": "UNKNOWN", "reason": "TS_CONFIG_MISSING"},
        })
        return result
    tools = probe.get("tools") if isinstance(probe.get("tools"), Mapping) else {}
    ts_tool = tools.get("typescript") if isinstance(tools.get("typescript"), Mapping) else {}
    node_tool = tools.get("node") if isinstance(tools.get("node"), Mapping) else {}
    if (probe.get("degraded") is True
            or not _probe_tool_ok(ts_tool, TS_MAJOR)
            or not _probe_tool_ok(node_tool, NODE_MAJOR)):
        result.update({
            "status": "UNKNOWN", "reason": "TOOLCHAIN_UNAVAILABLE",
            "compile": {"status": "UNKNOWN", "reason": "TOOLCHAIN_UNAVAILABLE"},
            "emit": {"status": "UNKNOWN", "reason": "TOOLCHAIN_UNAVAILABLE"},
            "test": {"status": "UNKNOWN", "reason": "TOOLCHAIN_UNAVAILABLE"},
        })
        return result
    tsc_bin = ts_tool["binary"]
    node_bin = node_tool["binary"]
    problem = _project_input_problem(root, config, out, max_source_bytes)
    if problem is not None:
        reason = problem["reason"]
        result.update({
            "status": "UNKNOWN", "reason": reason, "input": problem,
            "compile": {"status": "UNKNOWN", "reason": reason},
            "emit": {"status": "UNKNOWN", "reason": reason},
            "test": {"status": "UNKNOWN", "reason": reason},
        })
        return result
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        result.update({
            "status": "UNKNOWN", "reason": "OUTPUT_DIR_UNWRITABLE",
            "error": type(exc).__name__,
            "compile": {"status": "UNKNOWN", "reason": "OUTPUT_DIR_UNWRITABLE"},
            "emit": {"status": "UNKNOWN", "reason": "OUTPUT_DIR_UNWRITABLE"},
            "test": {"status": "UNKNOWN", "reason": "OUTPUT_DIR_UNWRITABLE"},
        })
        return result
    run_env = _node_env(node_bin)
    compile_argv = [tsc_bin, "--noEmit", "-p", str(config)]
    result["commands"].append(compile_argv)
    compile_run = _run_process(compile_argv, cwd=str(root), timeout=timeout,
                               runner=runner, env=run_env)
    result["compile"] = _step_result(compile_run)
    if result["compile"]["status"] != "PASS":
        result["status"] = result["compile"]["status"]
        result["reason"] = "COMPILE_NOT_PASSED"
        result["emit"] = {"status": "NOT_RUN", "reason": "COMPILE_NOT_PASSED"}
        result["test"] = {"status": "NOT_RUN", "reason": "COMPILE_NOT_PASSED"}
        return result
    emit_argv = [tsc_bin, "-p", str(config), "--outDir", str(out)]
    result["commands"].append(emit_argv)
    emit_run = _run_process(emit_argv, cwd=str(root), timeout=timeout,
                            runner=runner, env=run_env)
    result["emit"] = _step_result(emit_run)
    if result["emit"]["status"] != "PASS":
        result["status"] = result["emit"]["status"]
        result["reason"] = "EMIT_NOT_PASSED"
        result["test"] = {"status": "NOT_RUN", "reason": "EMIT_NOT_PASSED"}
        return result
    test_argv = list(test_command)
    result["commands"].append(test_argv)
    test_run = _run_process(test_argv, cwd=str(root), timeout=timeout,
                            runner=runner, env=run_env)
    result["test"] = _step_result(test_run)
    statuses = {result["compile"]["status"], result["emit"]["status"],
                result["test"]["status"]}
    if "UNKNOWN" in statuses:
        result["status"] = "UNKNOWN"
    elif "FAIL" in statuses:
        result["status"] = "FAIL"
    else:
        result["status"] = "PASS"
    return result


def _require_typescript_selection(selection):
    if not isinstance(selection, Selection):
        _reject("INVALID_SELECTION", "expected a Selection object",
                actual_type=type(selection).__name__)
    if selection.language != LANGUAGE:
        _reject("LANGUAGE_CONFLICT", "TypeScript binding requires a TypeScript selection",
                expected=LANGUAGE, actual=selection.language,
                profile_id=selection.profile_id,
                evidence_refs=list(selection.evidence_refs))


def bind_typescript_row(row, selection):
    """Bind one row via profile_binding after rejecting non-TypeScript selections."""
    _require_typescript_selection(selection)
    return bind_row(row, selection)


def validate_typescript_row_binding(row, selection):
    """Validate one TypeScript row binding against its explicit Selection."""
    _require_typescript_selection(selection)
    return validate_row_binding(row, selection)


def validate_typescript_batch(rows, selections):
    """Validate a TypeScript batch; explicit Selection evidence is mandatory."""
    if selections is None:
        _reject("MISSING_FIELD", "TypeScript batch validation requires explicit selections",
                location="selections", missing=["selections"])
    if isinstance(selections, Selection):
        _require_typescript_selection(selections)
    elif isinstance(selections, (list, tuple)):
        for item in selections:
            _require_typescript_selection(item)
    else:
        _reject("INVALID_BATCH", "selections must be a Selection or one per row")
    return validate_batch(rows, selections)


__all__ = [
    "ADAPTER_ID", "BINDING_FIELD", "CAPABILITIES", "DEFAULT_MAX_RULES_BYTES",
    "DEFAULT_MAX_SOURCE_BYTES", "DEFAULT_RULES", "DEFAULT_RULES_PATH",
    "LANGUAGE", "LANGUAGE_VERSION", "MAX_SAFE_INTEGER", "NODE_MAJOR", "REPO_ROOT",
    "TS_MAJOR", "bind_typescript_row", "build_typescript_snapshot",
    "check_discriminated_union_evidence", "check_module_run_evidence",
    "check_no_any_or_assertion_masking", "check_presence_nullish_evidence",
    "check_readonly_alias_evidence", "check_safe_integer_evidence",
    "check_tsconfig_evidence", "check_toolchain_label", "evaluate_typescript_semantics",
    "load_typescript_rules", "probe_typescript_toolchain", "register_typescript_profile",
    "resolve_typescript_type", "run_typescript_validation", "select_typescript",
    "typescript_profile_description", "validate_typescript_batch",
    "validate_typescript_row_binding", "validate_typescript_type_table",
]
