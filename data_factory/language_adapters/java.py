"""Java language adapter for the P1 profile registry and evidence binding.

This adapter reads only caller-supplied trusted snapshots and its own explicit
Java rule table. It never imports repository modules, never loads plugins or
callables, never evaluates Java source, and never falls back to the Python
adapter or Python rules. Java primitives and wrappers, overloads, generics,
throws, null contracts and resource owners are checked explicitly; any missing
table entry or unresolved match is rejected rather than guessed.

Toolchain probing is local and read-only. It resolves explicit paths, PATH,
JAVA_HOME/JDK_HOME and common JDK locations, recording the resolved paths.
When javac/java is missing or its major version differs from the profile,
verification degrades explicitly to UNKNOWN with a recorded reason and never
fabricates compile or test success.
Every bound row carries training_eligible=False; no frozen BIR/BCS/lw wire
format is changed.
"""
from __future__ import annotations

import glob
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

from ..profile_binding import bind_row, validate_batch, validate_row_binding
from ..profile_registry import (
    ProfileDescription,
    ProfileRegistryError,
    Registry,
    Selection,
    _no_executable_config,
)

LANGUAGE = "Java"
LANGUAGE_VERSION = "21"
ADAPTER_ID = "JavaAdapter"
CAPABILITIES = ("types", "scope", "overloads", "throws", "resources", "nullability")
DEFAULT_RELEASE = LANGUAGE_VERSION
DEFAULT_ENCODING = "UTF-8"
DEFAULT_PROCESSOR_MODE = "none"
DEFAULT_TOOLCHAIN_VERSION = "JDK 21"
DEFAULT_MAX_SOURCE_BYTES = 524288
JAVA_EVIDENCE_FIELD = "java_evidence"
JAVA_EVIDENCE_FIELDS = (
    "language",
    "language_version",
    "profile_ref",
    "rules_digest",
    "build_digest",
    "scope_ref",
    "toolchain_status",
    "toolchain_compatible",
    "toolchain_version",
    "toolchain_reason",
    "javac_version",
    "java_version",
    "semantic_checks",
    "source_digest",
    "verification_status",
    "degraded",
    "training_eligible",
)
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)*\Z")
_JAVA_TOOLCHAIN_LABEL = re.compile(
    r"(?:javac|java|jdk|openjdk)\s+([0-9]+)(?:\.[0-9]+)*"
    r"(?:[-+][A-Za-z0-9._+-]+)?\Z", re.I)
_CHECK_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,63}\Z")
_TOOLCHAIN_STATUSES = ("AVAILABLE", "UNKNOWN", "VERSION_MISMATCH")
_VERIFICATION_STATUSES = ("UNKNOWN", "NOT_RUN", "COMPILED", "PASSED", "FAILED")
_CHECK_STATUSES = ("PASSED", "REJECTED", "UNKNOWN", "NOT_RUN")

JAVA_RULES = {
    "id": "java-21",
    "revision": 1,
    "language_version": "21",
    "toolchain": {
        "required_major": 21,
        "preferred": DEFAULT_TOOLCHAIN_VERSION,
        "javac_flags": ["-proc:none", "--release", "21", "-encoding", "UTF-8"],
        "offline": True,
        "version_mismatch_policy": "UNKNOWN",
        "junit_policy": "explicit-separate-jar",
    },
    "types": {
        "boolean": {"kind": "primitive", "domain": "java:primitive:boolean", "nullable": False, "boxed": "Boolean"},
        "byte": {"kind": "primitive", "domain": "java:primitive:byte", "nullable": False, "boxed": "Byte"},
        "short": {"kind": "primitive", "domain": "java:primitive:short", "nullable": False, "boxed": "Short"},
        "char": {"kind": "primitive", "domain": "java:primitive:char", "nullable": False, "boxed": "Character"},
        "int": {"kind": "primitive", "domain": "java:primitive:int", "nullable": False, "boxed": "Integer"},
        "long": {"kind": "primitive", "domain": "java:primitive:long", "nullable": False, "boxed": "Long"},
        "float": {"kind": "primitive", "domain": "java:primitive:float", "nullable": False, "boxed": "Float"},
        "double": {"kind": "primitive", "domain": "java:primitive:double", "nullable": False, "boxed": "Double"},
        "Boolean": {"kind": "wrapper", "domain": "java:wrapper:Boolean", "nullable": True, "primitive": "boolean"},
        "Byte": {"kind": "wrapper", "domain": "java:wrapper:Byte", "nullable": True, "primitive": "byte"},
        "Short": {"kind": "wrapper", "domain": "java:wrapper:Short", "nullable": True, "primitive": "short"},
        "Character": {"kind": "wrapper", "domain": "java:wrapper:Character", "nullable": True, "primitive": "char"},
        "Integer": {"kind": "wrapper", "domain": "java:wrapper:Integer", "nullable": True, "primitive": "int"},
        "Long": {"kind": "wrapper", "domain": "java:wrapper:Long", "nullable": True, "primitive": "long"},
        "Float": {"kind": "wrapper", "domain": "java:wrapper:Float", "nullable": True, "primitive": "float"},
        "Double": {"kind": "wrapper", "domain": "java:wrapper:Double", "nullable": True, "primitive": "double"},
        "String": {"kind": "reference", "domain": "java:reference:String", "nullable": True},
        "Object": {"kind": "reference", "domain": "java:reference:Object", "nullable": True},
        "Number": {"kind": "reference", "domain": "java:reference:Number", "nullable": True},
        "List": {"kind": "generic", "domain": "java:generic:List", "nullable": True, "requires_type_arguments": True, "type_parameters": 1},
        "Map": {"kind": "generic", "domain": "java:generic:Map", "nullable": True, "requires_type_arguments": True, "type_parameters": 2},
        "ArrayList": {"kind": "generic", "domain": "java:generic:ArrayList", "nullable": True, "requires_type_arguments": True, "type_parameters": 1},
        "HashMap": {"kind": "generic", "domain": "java:generic:HashMap", "nullable": True, "requires_type_arguments": True, "type_parameters": 2},
        "AutoCloseable": {"kind": "reference", "domain": "java:reference:AutoCloseable", "nullable": True, "closeable": True},
    },
    "rules": {
        "JA.TYPE": ["primitive and wrapper domains are distinct; no implicit widening or boxing equivalence", "JLS 4"],
        "JA.OVERLOAD": ["overload identity is method name plus complete parameter types; static argument type is authoritative", "JLS 15.12"],
        "JA.NULL": ["missing null contract is UNKNOWN; nullable=false with match=dynamic cannot imply non-null", "JLS 4"],
        "JA.GENERIC": ["raw generic type cannot be guessed; List/Map type arguments must be explicit", "JLS 4.5"],
        "JA.THROWS": ["throws clause must be explicit; checked exceptions are not inferred", "JLS 8.4.6"],
        "JA.RESOURCE": ["resource owner and reverse close order must be explicit; failure cleanup cannot be trimmed", "JLS 14.20.3"],
        "JA.ARITH": ["int arithmetic wraps; checked addition maps out-of-range to Overflow", "JLS 15.18.2"],
        "JA.REJECT": ["annotation processing, reflection, JNI, framework injection and missing classpath are rejected", "proposal 4.1"],
        "JA.TOOLCHAIN": ["javac -proc:none --release/encoding locked; missing or mismatched toolchain is UNKNOWN", "proposal 4.1/5"],
    },
}


def _reject(code, message, **details):
    raise ProfileRegistryError(code, message, details)


def _copy_json(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def _reject_duplicate_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            _reject("INVALID_FIELD", "duplicate key in java rules file",
                    field="java_rules", key=key)
        result[key] = value
    return result


def _reject_nonfinite(token):
    _reject("INVALID_FIELD", "non-finite number in java rules file",
            field="java_rules", token=token)


def _validate_java_rules(data):
    if not isinstance(data, Mapping):
        _reject("INVALID_FIELD", "java rules table must be a mapping", field="java_rules")
    missing = [field for field in ("id", "revision", "types", "rules", "toolchain")
               if field not in data or data[field] is None or data[field] == ""]
    if missing:
        _reject("MISSING_FIELD", "java rules table is incomplete",
                location="java_rules", missing=missing)
    profile_id, revision = data["id"], data["revision"]
    if not isinstance(profile_id, str) or not profile_id.strip() or profile_id != profile_id.strip():
        _reject("INVALID_FIELD", "java rules id must be nonempty, unpadded text",
                field="java_rules.id")
    if type(revision) is not int or revision <= 0:
        _reject("INVALID_REVISION", "java rules revision must be a positive integer",
                field="java_rules.revision")
    for section in ("types", "rules", "toolchain"):
        if not isinstance(data[section], Mapping) or not data[section]:
            _reject("MISSING_FIELD", "java rules table section is missing or empty",
                    location="java_rules", missing=[section])
    _no_executable_config(data, "java_rules")
    for name, entry in data["types"].items():
        if not isinstance(name, str) or not isinstance(entry, Mapping):
            _reject("INVALID_FIELD", "java type table entry must be a mapping",
                    field="java_rules.types")
    for rule_id, rule in data["rules"].items():
        if (not isinstance(rule_id, str) or not _CHECK_CODE.fullmatch(rule_id)
                or not isinstance(rule, (list, tuple)) or not rule):
            _reject("INVALID_FIELD", "java rule entry must be a nonempty sequence",
                    field="java_rules.rules", rule_id=rule_id)
    return profile_id, revision


def _read_java_rules(rules_path=None):
    if rules_path is None:
        data = _copy_json(JAVA_RULES)
        _validate_java_rules(data)
        raw = json.dumps(data, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
        return data, hashlib.sha256(raw).hexdigest()
    if not isinstance(rules_path, (str, Path)):
        _reject("INVALID_FIELD", "rules_path must be a path or string", field="rules_path")
    path = Path(rules_path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        _reject("MISSING_FIELD", "java rules file is missing",
                location="java_rules", missing=["rules_path"], path=str(path))
    except (OSError, ValueError) as exc:
        _reject("INVALID_FIELD", "java rules file could not be read",
                field="java_rules", path=str(path), error=type(exc).__name__)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _reject("INVALID_FIELD", "java rules file is not UTF-8", field="java_rules")
    try:
        data = json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_nonfinite)
    except (json.JSONDecodeError, RecursionError):
        _reject("INVALID_FIELD", "java rules file is not valid JSON", field="java_rules")
    if not isinstance(data, dict):
        _reject("INVALID_FIELD", "java rules file must contain a JSON object",
                field="java_rules")
    _validate_java_rules(data)
    return data, hashlib.sha256(raw).hexdigest()


def load_java_rules(rules_path=None):
    """Read and validate the Java rule table without executing repository code."""
    data, _ = _read_java_rules(rules_path)
    return data


def java_profile_description(*, rules_path=None, language=LANGUAGE,
                             language_version=LANGUAGE_VERSION,
                             capabilities=CAPABILITIES):
    """Build the Java ProfileDescription from the explicit rules table."""
    data, rules_digest = _read_java_rules(rules_path)
    profile_id, revision = _validate_java_rules(data)
    if language != LANGUAGE:
        _reject("LANGUAGE_CONFLICT", "Java profile description must be Java",
                requested_language=language, registered=LANGUAGE)
    if not isinstance(language_version, str) or not _VERSION.fullmatch(language_version):
        _reject("INVALID_FIELD", "expected dotted numeric Java version",
                field="profile.language_version")
    table_version = data.get("language_version", language_version)
    if table_version != language_version:
        _reject("PROFILE_MISMATCH", "java rules table targets a different version",
                field="language_version", registered=table_version,
                requested=language_version)
    if isinstance(capabilities, str) or not isinstance(capabilities, (tuple, list)):
        _reject("INVALID_PROFILE", "capabilities must be a sequence of identifiers",
                field="profile.capabilities")
    caps = tuple(capabilities)
    if (not caps or any(not isinstance(item, str) or not _ID.fullmatch(item) for item in caps)
            or len(set(caps)) != len(caps)):
        _reject("INVALID_PROFILE", "capabilities must be distinct inert identifiers",
                field="profile.capabilities")
    return ProfileDescription(
        profile_id=profile_id, revision=revision, language=language,
        language_version=language_version, rules_digest=rules_digest,
        adapter=ADAPTER_ID, capabilities=caps,
    )


def register_java_profile(registry, *, rules_path=None, language=LANGUAGE,
                          language_version=LANGUAGE_VERSION,
                          capabilities=CAPABILITIES):
    """Explicitly register the Java ProfileDescription in ``registry``."""
    if not isinstance(registry, Registry):
        _reject("INVALID_FIELD", "expected a Profile Registry", field="registry")
    description = java_profile_description(
        rules_path=rules_path, language=language,
        language_version=language_version, capabilities=capabilities,
    )
    registry.register(description)
    return description


_SNAPSHOT_FIELDS = ("repo", "commit", "blobs", "build_targets")


def build_java_snapshot(trusted_snapshot):
    """Validate a trusted snapshot and copy only the four Registry fields."""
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
        if not isinstance(row, Mapping):
            _reject("INVALID_FIELD", "build target must be a mapping",
                    field="trusted_snapshot.build_targets." + str(name))
        copied = dict(row)
        if isinstance(copied.get("java"), Mapping):
            copied["java"] = dict(copied["java"])
        build_targets[name] = copied
    return {
        "repo": trusted_snapshot["repo"], "commit": trusted_snapshot["commit"],
        "blobs": blobs, "build_targets": build_targets,
    }


def select_java(registry, trusted_snapshot, target_path, build_target=None,
                requested_language=None, *, rules_path=None):
    """Select a Java build binding; the .java extension alone never decides."""
    if not isinstance(registry, Registry):
        _reject("INVALID_FIELD", "expected a Profile Registry", field="registry")
    snapshot = build_java_snapshot(trusted_snapshot)
    selection = registry.select(snapshot, target_path, build_target, requested_language)
    if selection.language != LANGUAGE:
        _reject("LANGUAGE_CONFLICT", "Java adapter refuses a non-Java selection",
                requested_language=requested_language,
                selected_language=selection.language,
                profile_id=selection.profile_id,
                evidence_refs=list(selection.evidence_refs))
    expected = java_profile_description(rules_path=rules_path)
    if (selection.profile_id, selection.revision, selection.rules_digest) != (
            expected.profile_id, expected.revision, expected.rules_digest):
        _reject("PROFILE_MISMATCH", "selection does not match Java profile identity",
                profile_id=selection.profile_id, revision=selection.revision,
                registered_profile_id=expected.profile_id,
                registered_revision=expected.revision,
                registered_rules_digest=expected.rules_digest,
                repository_rules_digest=selection.rules_digest,
                evidence_refs=list(selection.evidence_refs))
    target_row = trusted_snapshot["build_targets"][build_target]
    if "java" not in target_row or target_row["java"] is None:
        _reject("MISSING_FIELD", "Java build config is required in build target",
                location="build_target." + build_target + ".java", missing=["java"])
    java_config = java_build_config_from_mapping(target_row["java"])
    if java_config["release"] != selection.language_version:
        _reject("JAVA_RELEASE_MISMATCH",
                "javac --release must equal profile language version",
                field="java.release", expected=selection.language_version,
                actual=java_config["release"],
                evidence_refs=list(selection.evidence_refs))
    required_major = _version_major(selection.language_version,
                                    "selection.language_version")
    label = selection.toolchain_version
    match = _JAVA_TOOLCHAIN_LABEL.fullmatch(label) if isinstance(label, str) else None
    if match is None:
        _reject("JAVA_TOOLCHAIN_MISMATCH",
                "target toolchain version must identify a Java toolchain",
                field="toolchain_version", required_major=required_major,
                actual=label, evidence_refs=list(selection.evidence_refs))
    toolchain_major = int(match.group(1))
    if toolchain_major != required_major:
        _reject("JAVA_TOOLCHAIN_MISMATCH",
                "target toolchain version does not match Java profile major",
                field="toolchain_version", required_major=required_major,
                actual=label, major=toolchain_major,
                evidence_refs=list(selection.evidence_refs))
    return selection


def _rules_for_lookup(rules=None, rules_path=None):
    if rules is not None and rules_path is not None:
        _reject("INVALID_FIELD", "pass either rules or rules_path, not both",
                field="rules")
    if rules is not None:
        data = _copy_json(rules) if isinstance(rules, Mapping) else rules
        _validate_java_rules(data)
        return data
    data, _ = _read_java_rules(rules_path)
    return data


def lookup_java_type(type_name, *, rules=None, rules_path=None):
    if (not isinstance(type_name, str) or not type_name.strip()
            or type_name != type_name.strip()):
        _reject("INVALID_FIELD", "type_name must be nonempty, unpadded text",
                field="type_name")
    data = _rules_for_lookup(rules, rules_path)
    table = data.get("types")
    if not isinstance(table, Mapping) or not table:
        _reject("MISSING_FIELD", "java type table is missing or empty",
                location="java_rules", missing=["types"])
    if type_name not in table:
        _reject("UNKNOWN_JAVA_TYPE", "type is not in the Java type table",
                type_name=type_name, available=sorted(table))
    entry = table[type_name]
    if not isinstance(entry, Mapping):
        _reject("INVALID_FIELD", "java type table entry must be a mapping",
                field="java_rules.types." + type_name)
    result = _copy_json(dict(entry))
    result["type_name"] = type_name
    return result


def _split_generic_args(text):
    parts, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char == "<":
            depth += 1
        elif char == ">":
            depth -= 1
            if depth < 0:
                _reject("INVALID_JAVA_TYPE", "unbalanced generic type",
                        type_ref=text)
        elif char == "," and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    if depth != 0:
        _reject("INVALID_JAVA_TYPE", "unbalanced generic type", type_ref=text)
    parts.append(text[start:].strip())
    return parts


def parse_java_type_ref(type_ref):
    if (not isinstance(type_ref, str) or not type_ref.strip()
            or type_ref != type_ref.strip()):
        _reject("INVALID_FIELD", "type_ref must be nonempty, unpadded text",
                field="type_ref")
    if "?" in type_ref or "extends" in type_ref or "super" in type_ref:
        _reject("UNSUPPORTED_JAVA_TYPE", "wildcards and bounds are not supported",
                type_ref=type_ref)
    match = re.fullmatch(r"([A-Za-z_$][A-Za-z0-9_$.]*)(?:<(.*)>)?", type_ref)
    if not match:
        _reject("INVALID_JAVA_TYPE", "malformed Java type reference",
                type_ref=type_ref)
    base, arg_text = match.group(1), match.group(2)
    if arg_text is None:
        return base, []
    if not arg_text.strip():
        _reject("INVALID_JAVA_TYPE", "empty generic argument list",
                type_ref=type_ref)
    args = _split_generic_args(arg_text)
    if any(not item for item in args):
        _reject("INVALID_JAVA_TYPE", "empty generic argument", type_ref=type_ref)
    return base, args


def validate_java_type_ref(type_ref, *, rules=None, rules_path=None):
    base, args = parse_java_type_ref(type_ref)
    entry = lookup_java_type(base, rules=rules, rules_path=rules_path)
    expected_args = entry.get("type_parameters", 0)
    requires = bool(entry.get("requires_type_arguments", False))
    if requires and not args:
        _reject("MISSING_GENERIC_ARGUMENTS",
                "generic Java type requires explicit type arguments",
                type_ref=type_ref, base=base, required=expected_args)
    if not requires and args:
        _reject("UNEXPECTED_GENERIC_ARGUMENTS",
                "type does not accept generic arguments", type_ref=type_ref,
                base=base)
    if args and len(args) != expected_args:
        _reject("INVALID_GENERIC_ARGUMENTS",
                "generic argument count does not match type parameters",
                type_ref=type_ref, base=base, expected=expected_args,
                actual=len(args))
    arguments = [validate_java_type_ref(arg, rules=rules, rules_path=rules_path)
                 for arg in args]
    return {"type": type_ref, "base": base, "arguments": arguments, "entry": entry}


def resolve_java_overload(methods, argument_types, *, rules=None, rules_path=None):
    if not isinstance(methods, (list, tuple)) or not methods:
        _reject("INVALID_FIELD", "methods must be a nonempty sequence",
                field="methods")
    if not isinstance(argument_types, (list, tuple)):
        _reject("INVALID_FIELD", "argument_types must be a sequence",
                field="argument_types")
    normalized_args, arg_refs = [], []
    for item in argument_types:
        ref = validate_java_type_ref(item, rules=rules, rules_path=rules_path)
        arg_refs.append(ref)
        normalized_args.append(ref["type"])
    parsed = []
    for method in methods:
        if not isinstance(method, Mapping):
            _reject("INVALID_FIELD", "method declaration must be a mapping",
                    field="methods")
        if ("name" not in method or "parameter_types" not in method
                or "signature" not in method):
            _reject("INCOMPLETE_OVERLOAD_SIGNATURE",
                    "method requires name, parameter_types and complete signature",
                    present=sorted(k for k in method if isinstance(k, str)))
        name, params, signature = (method["name"], method["parameter_types"],
                                   method["signature"])
        if not isinstance(name, str) or not _ID.fullmatch(name):
            _reject("INVALID_FIELD", "method name must be an inert identifier",
                    field="name")
        if not isinstance(params, (list, tuple)) or any(
                not isinstance(p, str) for p in params):
            _reject("INVALID_FIELD", "parameter_types must be a sequence of text",
                    field="parameter_types")
        for param in params:
            validate_java_type_ref(param, rules=rules, rules_path=rules_path)
        expected_signature = name + "(" + ",".join(params) + ")"
        if signature != expected_signature:
            _reject("INVALID_OVERLOAD_SIGNATURE",
                    "signature must equal name(parameter_types)",
                    expected=expected_signature, actual=signature)
        parsed.append({"method": dict(method), "name": name,
                       "parameter_types": list(params), "signature": signature})
    exact = [item for item in parsed if item["parameter_types"] == normalized_args]
    if len(exact) == 1:
        result = _copy_json(exact[0]["method"])
        result["resolution"] = "EXACT"
        result["argument_types"] = normalized_args
        return result
    if len(exact) > 1:
        _reject("AMBIGUOUS_OVERLOAD", "more than one exact overload matches",
                signature=exact[0]["signature"], argument_types=normalized_args)
    _reject("UNKNOWN_OVERLOAD",
            "no exact overload; implicit boxing, unboxing or widening is never guessed",
            argument_types=normalized_args,
            candidate_signatures=[item["signature"] for item in parsed],
            argument_domains=[ref["entry"]["domain"] for ref in arg_refs])


def _validate_java_null_entry(entry, type_ref, label, rules=None, rules_path=None):
    if not isinstance(entry, Mapping):
        _reject("INVALID_NULL_CONTRACT", "nullability entry must be a mapping",
                field="nullability." + label)
    if "nullable" not in entry or "match" not in entry:
        _reject("MISSING_NULL_CONTRACT", "nullability entry requires nullable and match",
                field="nullability." + label,
                missing=[k for k in ("nullable", "match") if k not in entry])
    nullable, match = entry["nullable"], entry["match"]
    if type(nullable) is not bool:
        _reject("INVALID_NULL_CONTRACT", "nullable must be boolean",
                field="nullability." + label + ".nullable", actual=nullable)
    if match not in ("exact", "dynamic", "unknown"):
        _reject("INVALID_NULL_CONTRACT", "null match must be exact, dynamic or unknown",
                field="nullability." + label + ".match", actual=match)
    if nullable is False and match == "dynamic":
        _reject("INVALID_NULL_CONTRACT",
                "nullable=false with match=dynamic cannot imply non-null",
                field="nullability." + label)
    base, args = parse_java_type_ref(type_ref)
    if not args:
        try:
            entry_type = lookup_java_type(base, rules=rules, rules_path=rules_path)
        except ProfileRegistryError:
            entry_type = None
        if entry_type is not None and entry_type.get("kind") == "primitive" and nullable:
            _reject("INVALID_NULL_CONTRACT", "primitive Java type cannot be nullable",
                    field="nullability." + label, type_ref=type_ref)
    return {"nullable": nullable, "match": match}


def validate_java_method_contract(contract, *, rules=None, rules_path=None):
    if not isinstance(contract, Mapping):
        _reject("INVALID_FIELD", "method contract must be a mapping", field="contract")
    required = ("name", "signature", "parameter_types", "return_type",
                "throws", "nullability", "resources")
    missing = [field for field in required if field not in contract]
    if missing:
        _reject("MISSING_CONTRACT_FIELD", "Java method contract is incomplete",
                location="contract", missing=missing)
    name = contract["name"]
    if not isinstance(name, str) or not _ID.fullmatch(name):
        _reject("INVALID_FIELD", "method name must be an inert identifier", field="name")
    params = contract["parameter_types"]
    if not isinstance(params, (list, tuple)) or any(not isinstance(p, str) for p in params):
        _reject("INVALID_FIELD", "parameter_types must be a sequence of text",
                field="parameter_types")
    for param in params:
        validate_java_type_ref(param, rules=rules, rules_path=rules_path)
    return_type = contract["return_type"]
    if not isinstance(return_type, str):
        _reject("INVALID_FIELD", "return_type must be text", field="return_type")
    validate_java_type_ref(return_type, rules=rules, rules_path=rules_path)
    expected_signature = name + "(" + ",".join(params) + ")"
    if contract["signature"] != expected_signature:
        _reject("INVALID_OVERLOAD_SIGNATURE", "signature must equal name(parameter_types)",
                expected=expected_signature, actual=contract["signature"])
    throws = contract["throws"]
    if not isinstance(throws, (list, tuple)) or any(
            not isinstance(item, str) or not item.strip() or item != item.strip()
            for item in throws):
        _reject("INVALID_FIELD", "throws must be an explicit sequence of exception types",
                field="throws")
    nullability = contract["nullability"]
    if not isinstance(nullability, Mapping):
        _reject("MISSING_NULL_CONTRACT", "nullability contract must be a mapping",
                field="nullability")
    labels = ["return"] + [f"arg{index}" for index in range(len(params))]
    missing_null = [label for label in labels if label not in nullability]
    if missing_null:
        _reject("MISSING_NULL_CONTRACT", "nullability contract is incomplete",
                field="nullability", missing=missing_null)
    extra_null = sorted(str(key) for key in nullability if key not in labels)
    if extra_null:
        _reject("INVALID_NULL_CONTRACT", "unexpected nullability keys",
                field="nullability", extra=extra_null)
    normalized_null = {"return": _validate_java_null_entry(
        nullability["return"], return_type, "return", rules=rules,
        rules_path=rules_path)}
    for index, param in enumerate(params):
        label = f"arg{index}"
        normalized_null[label] = _validate_java_null_entry(
            nullability[label], param, label, rules=rules,
            rules_path=rules_path)
    resources = contract["resources"]
    if not isinstance(resources, (list, tuple)):
        _reject("INVALID_FIELD", "resources must be an explicit sequence",
                field="resources")
    normalized_resources, names = [], []
    for index, resource in enumerate(resources):
        if not isinstance(resource, Mapping):
            _reject("INVALID_FIELD", "resource entry must be a mapping",
                    field=f"resources[{index}]")
        for field in ("name", "type", "owner"):
            if (field not in resource or not isinstance(resource[field], str)
                    or not resource[field].strip()):
                code = "MISSING_RESOURCE_OWNER" if field == "owner" else "MISSING_FIELD"
                _reject(code, "resource requires name, type and owner",
                        field=f"resources[{index}].{field}")
        res_ref = validate_java_type_ref(resource["type"], rules=rules, rules_path=rules_path)
        if not res_ref["entry"].get("closeable", False):
            _reject("RESOURCE_TYPE_NOT_CLOSEABLE",
                    "resource type is not marked closeable in the Java type table",
                    field=f"resources[{index}].type", type_ref=resource["type"])
        names.append(resource["name"])
        normalized_resources.append(dict(resource))
    if len(set(names)) != len(names):
        _reject("INVALID_RESOURCE_ORDER", "duplicate resource names are ambiguous",
                resource_names=names)
    close_order = contract.get("close_order", [])
    if not isinstance(close_order, (list, tuple)) or any(
            not isinstance(item, str) for item in close_order):
        _reject("INVALID_FIELD", "close_order must be an explicit sequence of names",
                field="close_order")
    expected_close = list(reversed(names))
    if normalized_resources and "close_order" not in contract:
        _reject("MISSING_RESOURCE_OWNER", "close_order is required when resources are declared",
                field="close_order", expected=expected_close)
    if list(close_order) != expected_close:
        _reject("INVALID_RESOURCE_ORDER",
                "resource close order must be the reverse of open order",
                expected=expected_close, actual=list(close_order))
    return {
        "status": "VALIDATED", "name": name, "signature": expected_signature,
        "parameter_types": list(params), "return_type": return_type,
        "throws": list(throws), "nullability": normalized_null,
        "resources": normalized_resources, "close_order": expected_close,
        "training_eligible": False,
    }


def _signed_range(bits):
    if type(bits) is not int or bits not in (8, 16, 32, 64):
        _reject("INVALID_FIELD", "bits must be one of 8, 16, 32, 64", field="bits")
    limit = 1 << (bits - 1)
    return -limit, limit - 1


def java_checked_add(a, b, *, bits=32):
    """Model Math.addExact: out-of-range int addition maps to Overflow."""
    lo, hi = _signed_range(bits)
    for name, value in (("a", a), ("b", b)):
        if type(value) is not int or value < lo or value > hi:
            _reject("INVALID_JAVA_INT",
                    "operand must be a signed Java integer in range",
                    field=name, actual=value, minimum=lo, maximum=hi, bits=bits)
    total = a + b
    if total < lo or total > hi:
        return {"status": "Overflow", "value": None, "bits": bits,
                "training_eligible": False}
    return {"status": "Ok", "value": total, "bits": bits, "training_eligible": False}


def java_wrapping_add(a, b, *, bits=32):
    """Model ordinary Java int addition wrapping, retained as an error variant."""
    lo, hi = _signed_range(bits)
    for name, value in (("a", a), ("b", b)):
        if type(value) is not int or value < lo or value > hi:
            _reject("INVALID_JAVA_INT",
                    "operand must be a signed Java integer in range",
                    field=name, actual=value, minimum=lo, maximum=hi, bits=bits)
    span = 1 << bits
    wrapped = ((a + b + (1 << (bits - 1))) % span) - (1 << (bits - 1))
    return {"status": "Wrapped", "value": wrapped, "bits": bits,
            "training_eligible": False}


_JAVA_CONFIG_KEYS = ("release", "encoding", "processor_mode", "classpath", "jpms_path")


def _string_sequence(value, field):
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        _reject("INVALID_FIELD", "expected a sequence of paths", field=field)
    result = []
    for item in value:
        if (not isinstance(item, str) or not item.strip()
                or item != item.strip() or "\x00" in item):
            _reject("INVALID_FIELD",
                    "path entry must be nonempty, unpadded text without NUL",
                    field=field)
        result.append(item)
    if len(set(result)) != len(result):
        _reject("INVALID_FIELD", "duplicate path entries are ambiguous", field=field)
    return tuple(result)


def java_build_config(*, release=DEFAULT_RELEASE, encoding=DEFAULT_ENCODING,
                      processor_mode=DEFAULT_PROCESSOR_MODE, classpath=(),
                      jpms_path=(), module_path=None):
    if module_path is not None:
        if jpms_path:
            _reject("INVALID_FIELD", "pass either jpms_path or module_path, not both",
                    field="jpms_path")
        jpms_path = module_path
    if not isinstance(release, str) or not re.fullmatch(r"[0-9]+", release):
        _reject("INVALID_FIELD", "java release must be a numeric major version",
                field="java.release", actual=release)
    if int(release) <= 0:
        _reject("INVALID_FIELD", "java release must be positive",
                field="java.release", actual=release)
    if not isinstance(encoding, str) or not encoding.strip() or encoding != encoding.strip():
        _reject("INVALID_FIELD", "encoding must be nonempty, unpadded text",
                field="java.encoding")
    if encoding != DEFAULT_ENCODING:
        _reject("JAVA_ENCODING_MISMATCH",
                "javac encoding is locked to the profile default",
                field="java.encoding", expected=DEFAULT_ENCODING, actual=encoding)
    if processor_mode != DEFAULT_PROCESSOR_MODE:
        _reject("ANNOTATION_PROCESSING_FORBIDDEN",
                "annotation processing must stay disabled (-proc:none)",
                field="java.processor_mode", actual=processor_mode,
                required=DEFAULT_PROCESSOR_MODE)
    cp = _string_sequence(classpath, "java.classpath")
    jp = _string_sequence(jpms_path, "java.jpms_path")
    flags = ("-proc:none", "--release", release, "-encoding", encoding)
    return {
        "release": release, "encoding": encoding, "processor_mode": processor_mode,
        "classpath": cp, "jpms_path": jp, "javac_flags": flags,
        "training_eligible": False,
    }


def java_build_config_from_mapping(mapping):
    if not isinstance(mapping, Mapping):
        _reject("INVALID_FIELD", "java build config must be a mapping", field="java")
    allowed = set(_JAVA_CONFIG_KEYS) | {"module_path"}
    missing = [key for key in _JAVA_CONFIG_KEYS if key not in mapping]
    if missing:
        _reject("MISSING_FIELD", "java build config is incomplete",
                location="java", missing=missing)
    extra = sorted(str(key) for key in mapping if key not in allowed)
    if extra:
        _reject("INVALID_FIELD", "unexpected java build config keys",
                field="java", extra=extra)
    kwargs = {key: mapping[key] for key in _JAVA_CONFIG_KEYS}
    if "module_path" in mapping:
        kwargs["module_path"] = mapping["module_path"]
    return java_build_config(**kwargs)


_SOURCE_REJECTIONS = (
    ("ANNOTATION_PROCESSING_REQUIRED", "annotation processing", re.compile(
        r"javax\.annotation\.processing|@SupportedAnnotationTypes\b|"
        r"@SupportedSourceVersion\b|@AbstractProcessor\b|@AutoService\b|\bAbstractProcessor\b")),
    ("REFLECTION_FORBIDDEN", "reflection", re.compile(
        r"java\.lang\.reflect|java\.lang\.invoke|\bMethodHandles\b|"
        r"\bClass\.forName\s*\(|\.getDeclared(?:Method|Field|Constructor)\s*\(|"
        r"\.get(?:Method|Field|Constructor)\s*\(")),
    ("JNI_FORBIDDEN", "JNI or foreign-function access", re.compile(
        r"\bnative\s+(?:[A-Za-z_$][\w$<>\[\], ?]*)\s+[A-Za-z_$][\w$]*\s*\(|"
        r"System\.loadLibrary\s*\(|System\.load\s*\(|java\.lang\.foreign")),
    ("FRAMEWORK_INJECTION_FORBIDDEN", "framework injection", re.compile(
        r"@(?:Autowired|Inject|Resource|Component|Service|Controller|RestController|"
        r"RequestMapping|GetMapping|PostMapping|PutMapping|DeleteMapping|Bean|"
        r"SpringBootApplication|Configuration)\b|\borg\.springframework\b|"
        r"\bjavax\.inject\b|\bjakarta\.(?:inject|persistence)\b")),
)
_IMPORT_RE = re.compile(
    r"^\s*import\s+(?:static\s+)?([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+)\s*;", re.M)
_JDK_PREFIXES = ("java.", "javax.", "jdk.", "org.w3c.", "org.xml.")


def _first_match_line(source, pattern):
    for lineno, line in enumerate(source.splitlines(), 1):
        match = pattern.search(line)
        if match:
            return lineno, match.group(0)
    return None, None


def inspect_java_source(source, *, classpath=(), jpms_path=(), imports=None,
                        max_source_bytes=DEFAULT_MAX_SOURCE_BYTES):
    """Reject Java constructs that the first P1 profile cannot verify honestly."""
    if not isinstance(source, str):
        _reject("INVALID_FIELD", "Java source must be text", field="source")
    if type(max_source_bytes) is not int or max_source_bytes <= 0:
        _reject("INVALID_FIELD", "max_source_bytes must be a positive integer",
                field="max_source_bytes", actual=max_source_bytes)
    if not source.strip():
        _reject("EMPTY_SOURCE", "Java source must be nonempty text", field="source")
    try:
        raw_source = source.encode("utf-8")
    except UnicodeEncodeError:
        _reject("INVALID_SOURCE_ENCODING",
                "Java source must be valid UTF-8 text without lone surrogates",
                field="source")
    if len(raw_source) > max_source_bytes:
        _reject("JAVA_SOURCE_TOO_LARGE",
                "Java source exceeds the explicit byte limit",
                field="source", actual_bytes=len(raw_source),
                max_source_bytes=max_source_bytes)
    if "\x00" in source:
        _reject("INVALID_FIELD", "Java source contains NUL bytes", field="source")
    cp = _string_sequence(classpath, "java.classpath")
    jp = _string_sequence(jpms_path, "java.jpms_path")
    source_digest = hashlib.sha256(raw_source).hexdigest()
    for code, label, pattern in _SOURCE_REJECTIONS:
        line_no, token = _first_match_line(source, pattern)
        if line_no is not None:
            _reject(code, "unsupported Java feature: " + label,
                    line=line_no, token=token, source_digest=source_digest)
    if imports is None:
        imported = [match.group(1) for match in _IMPORT_RE.finditer(source)]
    elif (isinstance(imports, (list, tuple))
            and all(isinstance(i, str) and i.strip() and i == i.strip()
                    and "\x00" not in i for i in imports)):
        imported = list(imports)
    else:
        _reject("INVALID_FIELD",
                "imports must be a sequence of nonempty text without NUL",
                field="imports")
    external = sorted({name for name in imported
                       if not name.startswith(_JDK_PREFIXES)})
    if external and not cp and not jp:
        _reject("MISSING_CLASSPATH",
                "non-JDK imports require an explicit classpath or jpms path",
                missing_imports=external, source_digest=source_digest)
    checks = [
        {"code": "JA.REJECT", "status": "PASSED",
         "reason": "no annotation processing, reflection, JNI or framework injection"},
        {"code": "JA.CLASSPATH", "status": "PASSED",
         "reason": ("all imports are JDK packages or explicit paths were supplied"
                    if external else "all imports are JDK packages")},
    ]
    return {
        "status": "INSPECTED", "rejected": False, "source_digest": source_digest,
        "imports": sorted(set(imported)), "external_imports": external,
        "classpath": list(cp), "jpms_path": list(jp), "checks": checks,
        "training_eligible": False,
    }


def _parse_javac_major(text):
    match = re.search(r"javac\s+([0-9]+)(?:\.([0-9]+))?", text)
    if not match:
        return None
    major = int(match.group(1))
    if major == 1 and match.group(2):
        return int(match.group(2))
    return major


def _parse_java_major(text):
    match = re.search(r'version\s+"?([0-9]+)(?:\.([0-9]+))?', text)
    if not match:
        return None
    major = int(match.group(1))
    if major == 1 and match.group(2):
        return int(match.group(2))
    return major


def _run_version(path, timeout_seconds):
    try:
        proc = subprocess.run([path, "-version"], capture_output=True, text=True,
                              timeout=timeout_seconds, check=False)
    except (OSError, subprocess.TimeoutExpired, UnicodeError) as exc:
        return None, type(exc).__name__
    output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        return None, "exit %s: %s" % (proc.returncode, output.strip()[:200])
    return output, None


_DEFAULT_JAVA_SEARCH_PATTERNS = (
    "/usr/lib/jvm/*/bin",
    "/usr/local/openjdk*/bin",
    "/usr/local/opt/openjdk*/bin",
    "/opt/java/*/bin",
    "~/.sdkman/candidates/java/current/bin",
    "~/.asdf/installs/java/*/bin",
    "~/.jdks/*/bin",
)


def _executable_file(path):
    if not isinstance(path, str) or not path.strip() or "\x00" in path:
        return None
    if not os.path.isfile(path) or not os.access(path, os.X_OK):
        return None
    return path


def _java_search_dirs(env_path=None):
    if env_path is not None:
        raw_dirs = [part for part in str(env_path).split(os.pathsep) if part]
    else:
        raw_dirs = [part for part in os.environ.get("PATH", "").split(os.pathsep)
                    if part]
        for key in ("JAVA_HOME", "JDK_HOME"):
            home = os.environ.get(key)
            if home:
                raw_dirs.append(os.path.join(os.path.expanduser(home), "bin"))
        extra = os.environ.get("JAVA_TOOLCHAIN_PATH")
        if extra:
            for entry in extra.split(os.pathsep):
                if not entry:
                    continue
                home = os.path.expanduser(entry)
                bin_dir = os.path.join(home, "bin")
                if (os.path.isfile(os.path.join(bin_dir, "javac"))
                        or os.path.isfile(os.path.join(bin_dir, "java"))):
                    raw_dirs.append(bin_dir)
                else:
                    raw_dirs.append(home)
        for pattern in _DEFAULT_JAVA_SEARCH_PATTERNS:
            raw_dirs.extend(sorted(glob.glob(os.path.expanduser(pattern))))
    dirs, seen = [], set()
    for directory in raw_dirs:
        if not directory or not os.path.isdir(directory):
            continue
        marker = os.path.realpath(directory)
        if marker in seen:
            continue
        seen.add(marker)
        dirs.append(directory)
    return dirs


def _resolve_executable(explicit, name, search_dirs):
    if explicit is not None:
        return _executable_file(explicit)
    for directory in search_dirs:
        resolved = _executable_file(os.path.join(directory, name))
        if resolved is not None:
            return resolved
    return None


def _java_toolchain_candidates(javac_path, java_path, search_dirs):
    if javac_path is not None or java_path is not None:
        return [(_resolve_executable(javac_path, "javac", search_dirs),
                 _resolve_executable(java_path, "java", search_dirs))]
    candidates, seen = [], set()
    for directory in search_dirs:
        javac = _executable_file(os.path.join(directory, "javac"))
        java = _executable_file(os.path.join(directory, "java"))
        if javac is None and java is None:
            continue
        pair = (javac, java)
        if pair not in seen:
            seen.add(pair)
            candidates.append(pair)
    return candidates


def _toolchain_probe_values(javac, java, javac_output, java_output):
    javac_lines = (javac_output or "").strip().splitlines()
    java_lines = (java_output or "").strip().splitlines()
    javac_version = javac_lines[0] if javac_lines else None
    return {
        "javac_path": javac, "java_path": java,
        "javac_version": javac_version,
        "java_version": java_lines[0] if java_lines else None,
        "javac_major": _parse_javac_major(javac_output or ""),
        "java_major": _parse_java_major(java_output or ""),
        "toolchain_version": javac_version,
    }


def detect_java_toolchain(*, javac_path=None, java_path=None,
                          required_major=None, env_path=None,
                          timeout_seconds=10):
    """Probe local javac/java via explicit paths, PATH, JAVA_HOME and JDK dirs.

    Never claims available when missing, unrunnable or version-mismatched; the
    resolved paths and the search scope are always recorded in the report.
    """
    if required_major is None:
        required_major = JAVA_RULES["toolchain"]["required_major"]
    if type(required_major) is not int or required_major <= 0:
        _reject("INVALID_FIELD", "required_major must be a positive integer",
                field="required_major")
    if (type(timeout_seconds) not in (int, float)
            or not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
        _reject("INVALID_FIELD",
                "timeout_seconds must be a positive finite number",
                field="timeout_seconds", actual=timeout_seconds)
    search_dirs = _java_search_dirs(env_path)
    candidates = _java_toolchain_candidates(javac_path, java_path, search_dirs)
    result = {
        "status": "UNKNOWN", "available": False, "compatible": False,
        "required_major": required_major, "javac_major": None, "java_major": None,
        "javac_version": None, "java_version": None, "toolchain_version": None,
        "javac_path": None, "java_path": None, "reason": "",
        "compile_capable": False, "run_capable": False, "junit_capable": False,
        "training_eligible": False,
    }
    javac_found = next((j for j, _ in candidates if j is not None), None)
    java_found = next((v for _, v in candidates if v is not None), None)
    result["javac_path"] = javac_found
    result["java_path"] = java_found
    complete = [(j, v) for j, v in candidates if j and v]
    if not complete:
        missing = [name for name, found in (("javac", javac_found),
                                             ("java", java_found))
                   if found is None]
        where = ("the explicit env_path" if env_path is not None
                 else "PATH, JAVA_HOME and default JDK locations")
        result["reason"] = ("missing toolchain executable(s): " + ", ".join(missing)
                            + "; searched " + where
                            + "; no compile or test was run")
        return result
    first_mismatch = None
    first_probe_error = None
    first_parse_error = None
    for javac, java in complete:
        javac_output, javac_error = _run_version(javac, timeout_seconds)
        java_output, java_error = _run_version(java, timeout_seconds)
        if javac_error or java_error:
            parts = []
            if javac_error:
                parts.append("javac: " + javac_error)
            if java_error:
                parts.append("java: " + java_error)
            if first_probe_error is None:
                first_probe_error = "; ".join(parts)
            continue
        values = _toolchain_probe_values(javac, java, javac_output, java_output)
        if values["javac_major"] is None or values["java_major"] is None:
            if first_parse_error is None:
                first_parse_error = values
            continue
        if (values["javac_major"] != required_major
                or values["java_major"] != required_major):
            if first_mismatch is None:
                first_mismatch = values
            continue
        result.update(values)
        result.update({
            "status": "AVAILABLE", "available": True, "compatible": True,
            "compile_capable": True, "run_capable": True,
            "reason": "javac and java major %s matched" % required_major,
        })
        return result
    if first_mismatch is not None:
        result.update(first_mismatch)
        result["status"] = "VERSION_MISMATCH"
        result["reason"] = ("toolchain version mismatch: javac major %s, "
                            "java major %s, required %s" % (
                                first_mismatch["javac_major"],
                                first_mismatch["java_major"], required_major))
        return result
    if first_probe_error is not None:
        result["reason"] = "toolchain version probe failed: " + first_probe_error
        return result
    result.update(first_parse_error or {})
    result["reason"] = "could not parse javac/java version output"
    return result


_PUBLIC_TYPE_RE = re.compile(
    r"\bpublic\s+(?:final\s+|abstract\s+|sealed\s+|non-sealed\s+)?"
    r"(?:class|interface|enum|record)\s+([A-Za-z_$][\w$]*)")
_ANY_TYPE_RE = re.compile(r"\b(?:class|interface|enum|record)\s+([A-Za-z_$][\w$]*)")


def _validate_toolchain_report(toolchain, *, required_major=None):
    if not isinstance(toolchain, Mapping):
        _reject("INVALID_TOOLCHAIN_EVIDENCE", "toolchain report must be a mapping")
    if (required_major is not None
            and (type(required_major) is not int or required_major <= 0)):
        _reject("INVALID_FIELD", "required_major must be a positive integer",
                field="required_major", actual=required_major)
    status = toolchain.get("status")
    if status not in _TOOLCHAIN_STATUSES:
        _reject("INVALID_TOOLCHAIN_EVIDENCE", "unknown toolchain status",
                field="status", actual=status)
    compatible = toolchain.get("compatible")
    if type(compatible) is not bool:
        _reject("INVALID_TOOLCHAIN_EVIDENCE", "compatible must be boolean",
                field="compatible")
    reason = toolchain.get("reason")
    if not isinstance(reason, str):
        _reject("INVALID_TOOLCHAIN_EVIDENCE", "toolchain reason must be text",
                field="reason")
    if status == "AVAILABLE":
        if not compatible:
            _reject("INVALID_TOOLCHAIN_EVIDENCE", "AVAILABLE toolchain must be compatible")
        for field in ("javac_path", "java_path", "toolchain_version"):
            value = toolchain.get(field)
            if not isinstance(value, str) or not value.strip():
                _reject("INVALID_TOOLCHAIN_EVIDENCE",
                        "AVAILABLE toolchain requires executable paths and version",
                        field=field)
        for field in ("required_major", "javac_major", "java_major"):
            value = toolchain.get(field)
            if type(value) is not int or value <= 0:
                _reject("INVALID_TOOLCHAIN_EVIDENCE",
                        "AVAILABLE toolchain requires positive integer major versions",
                        field=field, actual=value)
            if required_major is not None and value != required_major:
                _reject("INVALID_TOOLCHAIN_EVIDENCE",
                        "AVAILABLE toolchain major does not match required major",
                        field=field, expected=required_major, actual=value)
        for field in ("available", "compile_capable", "run_capable"):
            if field in toolchain and toolchain[field] is not True:
                _reject("INVALID_TOOLCHAIN_EVIDENCE",
                        "AVAILABLE toolchain capability flags must be true",
                        field=field, actual=toolchain[field])
    else:
        if compatible:
            _reject("INVALID_TOOLCHAIN_EVIDENCE",
                    "non-AVAILABLE toolchain cannot be compatible",
                    field="compatible", actual=compatible, status=status)
        if not reason.strip():
            _reject("INVALID_TOOLCHAIN_EVIDENCE",
                    "degraded toolchain must record a reason", field="reason")
    return _copy_json(dict(toolchain))


def _resolve_build_config(build_config):
    if build_config is None:
        return java_build_config()
    if not isinstance(build_config, Mapping):
        _reject("INVALID_FIELD", "build_config must be a mapping",
                field="build_config")
    missing = [key for key in _JAVA_CONFIG_KEYS if key not in build_config]
    if missing:
        _reject("MISSING_FIELD", "java build config is incomplete",
                location="build_config", missing=missing)
    return java_build_config(
        release=build_config["release"], encoding=build_config["encoding"],
        processor_mode=build_config["processor_mode"],
        classpath=build_config["classpath"], jpms_path=build_config["jpms_path"],
    )


def _infer_source_name(source):
    match = _PUBLIC_TYPE_RE.search(source) or _ANY_TYPE_RE.search(source)
    return (match.group(1) if match else "Unit") + ".java"


def _target_class_name(name, field):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$.]*", name):
        _reject("INVALID_FIELD", "expected dotted Java class name", field=field)
    return name


def _run_process(command, timeout_seconds):
    try:
        proc = subprocess.run(command, capture_output=True, text=True,
                              timeout=timeout_seconds, check=False)
    except (OSError, subprocess.TimeoutExpired, UnicodeError) as exc:
        return None, type(exc).__name__
    return {"returncode": proc.returncode, "stdout": proc.stdout or "",
            "stderr": proc.stderr or ""}, None


def verify_java_unit(source, *, source_name=None, main_class=None,
                     build_config=None, toolchain=None, junit_jar=None,
                     test_class=None, timeout_seconds=30,
                     max_source_bytes=DEFAULT_MAX_SOURCE_BYTES):
    """Run javac/java only when the real toolchain is available and compatible."""
    if (type(timeout_seconds) not in (int, float)
            or not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
        _reject("INVALID_FIELD",
                "timeout_seconds must be a positive finite number",
                field="timeout_seconds", actual=timeout_seconds)
    cfg = _resolve_build_config(build_config)
    inspected = inspect_java_source(source, classpath=cfg["classpath"],
                                    jpms_path=cfg["jpms_path"],
                                    max_source_bytes=max_source_bytes)
    if source_name is None:
        source_name = _infer_source_name(source)
    if (not isinstance(source_name, str) or not source_name.endswith(".java")
            or "/" in source_name or "\\" in source_name or ".." in source_name
            or any(ord(char) < 32 for char in source_name)):
        _reject("INVALID_FIELD",
                "source_name must be a plain .java filename without control characters",
                field="source_name")
    if main_class is not None:
        main_class = _target_class_name(main_class, "main_class")
    if test_class is not None:
        test_class = _target_class_name(test_class, "test_class")
    if toolchain is None:
        toolchain = detect_java_toolchain(required_major=int(cfg["release"]))
    toolchain = _validate_toolchain_report(
        toolchain, required_major=int(cfg["release"]))
    base = {
        "source_digest": inspected["source_digest"], "source_name": source_name,
        "build_config": _copy_json(cfg), "toolchain": toolchain,
        "compile": {"status": "UNKNOWN", "returncode": None, "stdout": None,
                    "stderr": None},
        "run": {"status": "NOT_RUN", "returncode": None, "stdout": None,
                "stderr": None},
        "tests": {"status": "NOT_RUN", "returncode": None, "stdout": None,
                  "stderr": None},
        "training_eligible": False,
    }
    if toolchain.get("status") != "AVAILABLE":
        base.update({
            "status": "UNKNOWN",
            "reason": toolchain.get("reason") or "toolchain unavailable",
        })
        if test_class is not None:
            base["tests"] = {"status": "UNKNOWN", "returncode": None,
                             "stdout": None, "stderr": None,
                             "reason": "toolchain unavailable; tests not run"}
        return base
    with tempfile.TemporaryDirectory(prefix="java-adapter-") as tmp:
        root = Path(tmp)
        src_path = root / source_name
        classes_dir = root / "classes"
        classes_dir.mkdir()
        src_path.write_text(source, encoding="utf-8")
        javac_cmd = [
            toolchain["javac_path"], "-proc:none", "--release", cfg["release"],
            "-encoding", cfg["encoding"],
        ]
        if cfg["classpath"]:
            javac_cmd += ["-cp", os.pathsep.join(cfg["classpath"])]
        if cfg["jpms_path"]:
            javac_cmd += ["-p", os.pathsep.join(cfg["jpms_path"])]
        javac_cmd += ["-d", str(classes_dir), str(src_path)]
        compiled, compile_error = _run_process(javac_cmd, timeout_seconds)
        if compile_error:
            base.update({"status": "UNKNOWN",
                         "reason": "javac could not run: " + compile_error})
            return base
        base["compile"] = {"status": "PASSED" if compiled["returncode"] == 0 else "FAILED",
                           "returncode": compiled["returncode"],
                           "stdout": compiled["stdout"], "stderr": compiled["stderr"]}
        if compiled["returncode"] != 0:
            base.update({"status": "FAILED",
                         "reason": "javac exited with code %s" % compiled["returncode"]})
            if test_class is not None:
                base["tests"] = {"status": "NOT_RUN", "returncode": None,
                                 "stdout": None, "stderr": None}
            return base
        if not any(classes_dir.glob("*.class")):
            base["compile"]["status"] = "UNKNOWN"
            base.update({
                "status": "UNKNOWN",
                "reason": "javac exited 0 but produced no class files; "
                          "refusing to claim compilation",
            })
            return base
        runtime_cp = [str(classes_dir)] + list(cfg["classpath"])
        if test_class is not None:
            if (not isinstance(junit_jar, str) or not junit_jar.strip()
                    or not os.path.isfile(junit_jar)):
                base.update({
                    "status": "UNKNOWN",
                    "reason": "JUnit launcher jar is unavailable; compile passed but tests were not run",
                })
                base["tests"] = {"status": "UNKNOWN", "returncode": None,
                                 "stdout": None, "stderr": None,
                                 "reason": "junit_jar missing or not a file"}
                return base
            exec_cmd = [toolchain["java_path"], "-cp",
                        os.pathsep.join(runtime_cp + [junit_jar]),
                        "org.junit.platform.console.ConsoleLauncher",
                        "--select-class", test_class]
            executed, exec_error = _run_process(exec_cmd, timeout_seconds)
            if exec_error:
                base.update({"status": "UNKNOWN",
                             "reason": "JUnit launcher could not run: " + exec_error})
                base["tests"] = {"status": "UNKNOWN", "returncode": None,
                                 "stdout": None, "stderr": None, "reason": exec_error}
                return base
            passed = executed["returncode"] == 0
            base["tests"] = {
                "status": "PASSED" if passed else "FAILED",
                "returncode": executed["returncode"],
                "stdout": executed["stdout"], "stderr": executed["stderr"]}
            base.update({
                "status": "PASSED" if passed else "FAILED",
                "reason": ("JUnit passed" if passed else
                           "JUnit exited with code %s" % executed["returncode"]),
            })
            return base
        if main_class is not None:
            exec_cmd = [toolchain["java_path"], "-cp",
                        os.pathsep.join(runtime_cp), main_class]
            executed, exec_error = _run_process(exec_cmd, timeout_seconds)
            if exec_error:
                base.update({"status": "UNKNOWN",
                             "reason": "java could not run: " + exec_error})
                base["run"] = {"status": "UNKNOWN", "returncode": None,
                               "stdout": None, "stderr": None, "reason": exec_error}
                return base
            passed = executed["returncode"] == 0
            base["run"] = {
                "status": "PASSED" if passed else "FAILED",
                "returncode": executed["returncode"],
                "stdout": executed["stdout"], "stderr": executed["stderr"]}
            base.update({
                "status": "PASSED" if passed else "FAILED",
                "reason": ("java main passed" if passed else
                           "java exited with code %s" % executed["returncode"]),
            })
            return base
        base.update({"status": "COMPILED",
                     "reason": "compiled with javac; no execution requested"})
        return base


def _selection_is_java(selection):
    if not isinstance(selection, Selection):
        _reject("INVALID_SELECTION", "expected a Selection object",
                actual_type=type(selection).__name__)
    if selection.language != LANGUAGE:
        _reject("LANGUAGE_CONFLICT", "Java binding requires a Java Selection",
                selected_language=selection.language,
                profile_id=selection.profile_id,
                selection_digest=getattr(selection, "selection_digest", None))
    return selection


def _version_major(version, field):
    head = version.split(".")[0] if isinstance(version, str) else ""
    if not head.isdigit() or int(head) <= 0:
        _reject("INVALID_FIELD", "expected dotted numeric version", field=field)
    return int(head)


def _normalize_semantic_checks(semantic_checks, toolchain):
    if (isinstance(semantic_checks, Mapping)
            or not isinstance(semantic_checks, (list, tuple))):
        _reject("INVALID_FIELD", "semantic_checks must be a sequence",
                field="semantic_checks")
    checks = []
    for index, item in enumerate(semantic_checks):
        if not isinstance(item, Mapping):
            _reject("INVALID_FIELD", "semantic check must be a mapping",
                    field=f"semantic_checks[{index}]")
        for key in ("code", "status", "reason"):
            if key not in item or not isinstance(item[key], str) or not item[key].strip():
                _reject("INVALID_FIELD",
                        "semantic check requires code, status and reason",
                        field=f"semantic_checks[{index}].{key}")
        if not _CHECK_CODE.fullmatch(item["code"]):
            _reject("INVALID_FIELD", "semantic check code is not a short identifier",
                    field=f"semantic_checks[{index}].code")
        if item["status"] not in _CHECK_STATUSES:
            _reject("INVALID_FIELD", "semantic check status is not allowed",
                    field=f"semantic_checks[{index}].status",
                    actual=item["status"])
        checks.append({"code": item["code"], "status": item["status"],
                       "reason": item["reason"]})
    if not checks:
        degraded = toolchain["status"] != "AVAILABLE"
        checks.append({
            "code": "JA.TOOLCHAIN",
            "status": "UNKNOWN" if degraded else "NOT_RUN",
            "reason": (toolchain["reason"] if degraded else
                       "toolchain available; compile/test not requested"),
        })
    return checks


def java_evidence(selection, *, toolchain=None, semantic_checks=(),
                  source_digest=None, verification_status=None):
    """Build the per-row Java evidence sidecar derived from a Java Selection."""
    _selection_is_java(selection)
    required_major = _version_major(selection.language_version,
                                    "selection.language_version")
    if toolchain is None:
        toolchain = detect_java_toolchain(required_major=required_major)
    toolchain = _validate_toolchain_report(
        toolchain, required_major=required_major)
    if source_digest is not None:
        if not isinstance(source_digest, str) or not _SHA256.fullmatch(source_digest):
            _reject("INVALID_FIELD", "source_digest must be lowercase SHA-256",
                    field="source_digest")
    if verification_status is None:
        verification_status = ("NOT_RUN" if toolchain["status"] == "AVAILABLE"
                               else "UNKNOWN")
    if verification_status not in _VERIFICATION_STATUSES:
        _reject("INVALID_FIELD", "unknown verification_status",
                field="verification_status", actual=verification_status)
    if (verification_status in ("COMPILED", "PASSED", "FAILED")
            and toolchain["status"] != "AVAILABLE"):
        _reject("INVALID_JAVA_EVIDENCE",
                "cannot claim compile/test result without an available toolchain",
                verification_status=verification_status,
                toolchain_status=toolchain["status"])
    checks = _normalize_semantic_checks(semantic_checks, toolchain)
    return {
        "language": LANGUAGE,
        "language_version": selection.language_version,
        "profile_ref": selection.profile_ref,
        "rules_digest": selection.rules_digest,
        "build_digest": selection.build_digest,
        "scope_ref": selection.scope_ref,
        "toolchain_status": toolchain["status"],
        "toolchain_compatible": toolchain["compatible"],
        "toolchain_version": toolchain.get("toolchain_version"),
        "toolchain_reason": toolchain["reason"],
        "javac_version": toolchain.get("javac_version"),
        "java_version": toolchain.get("java_version"),
        "semantic_checks": checks,
        "source_digest": source_digest,
        "verification_status": verification_status,
        "degraded": toolchain["status"] != "AVAILABLE",
        "training_eligible": False,
    }


def _validate_java_evidence_object(evidence, *, selection=None, binding=None):
    if not isinstance(evidence, Mapping):
        _reject("INVALID_JAVA_EVIDENCE", "java_evidence must be a mapping",
                actual_type=type(evidence).__name__)
    missing = [field for field in JAVA_EVIDENCE_FIELDS if field not in evidence]
    if missing:
        _reject("MISSING_JAVA_EVIDENCE", "java_evidence is missing required fields",
                location=JAVA_EVIDENCE_FIELD, missing=missing)
    extra = sorted(str(key) for key in evidence if key not in JAVA_EVIDENCE_FIELDS)
    if extra:
        _reject("INVALID_JAVA_EVIDENCE", "java_evidence contains unexpected fields",
                field=JAVA_EVIDENCE_FIELD, extra=extra,
                expected=list(JAVA_EVIDENCE_FIELDS))
    if evidence["language"] != LANGUAGE:
        _reject("INVALID_JAVA_EVIDENCE", "java_evidence must be Java",
                field="language", expected=LANGUAGE, actual=evidence["language"])
    for field in ("language_version", "profile_ref", "scope_ref"):
        value = evidence[field]
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            _reject("INVALID_JAVA_EVIDENCE", "expected nonempty, unpadded text",
                    field=field, actual=value)
    if not _ID.fullmatch(evidence["profile_ref"]):
        _reject("INVALID_JAVA_EVIDENCE", "profile_ref is not a short reference",
                field="profile_ref", actual=evidence["profile_ref"])
    for field in ("rules_digest", "build_digest"):
        value = evidence[field]
        if not isinstance(value, str) or not _SHA256.fullmatch(value):
            _reject("INVALID_JAVA_EVIDENCE", "expected lowercase SHA-256",
                    field=field, actual=value)
    status = evidence["toolchain_status"]
    if status not in _TOOLCHAIN_STATUSES:
        _reject("INVALID_JAVA_EVIDENCE", "unknown toolchain status",
                field="toolchain_status", actual=status)
    compatible = evidence["toolchain_compatible"]
    if type(compatible) is not bool:
        _reject("INVALID_JAVA_EVIDENCE", "toolchain_compatible must be boolean",
                field="toolchain_compatible", actual=compatible)
    version = evidence["toolchain_version"]
    if version is not None and (not isinstance(version, str) or not version.strip()):
        _reject("INVALID_JAVA_EVIDENCE", "toolchain_version must be text or null",
                field="toolchain_version", actual=version)
    reason = evidence["toolchain_reason"]
    if not isinstance(reason, str):
        _reject("INVALID_JAVA_EVIDENCE", "toolchain_reason must be text",
                field="toolchain_reason", actual=reason)
    if status == "AVAILABLE":
        if not compatible or not isinstance(version, str) or not version.strip():
            _reject("INVALID_JAVA_EVIDENCE",
                    "AVAILABLE evidence requires compatible=true and a version",
                    field="toolchain_status")
    else:
        if compatible:
            _reject("INVALID_JAVA_EVIDENCE",
                    "degraded evidence cannot be compatible",
                    field="toolchain_compatible", actual=compatible,
                    toolchain_status=status)
        if not reason.strip():
            _reject("INVALID_JAVA_EVIDENCE", "degraded evidence requires a reason",
                    field="toolchain_reason")
    degraded = evidence["degraded"]
    if type(degraded) is not bool or degraded != (status != "AVAILABLE"):
        _reject("INVALID_JAVA_EVIDENCE",
                "degraded flag must match toolchain status",
                field="degraded", actual=degraded, toolchain_status=status)
    for field in ("javac_version", "java_version"):
        value = evidence[field]
        if value is not None and (not isinstance(value, str) or not value.strip()):
            _reject("INVALID_JAVA_EVIDENCE", "expected text or null",
                    field=field, actual=value)
    checks = evidence["semantic_checks"]
    if (isinstance(checks, (str, Mapping)) or not isinstance(checks, (list, tuple))
            or not checks):
        _reject("INVALID_JAVA_EVIDENCE", "semantic_checks must be a nonempty list",
                field="semantic_checks")
    for index, item in enumerate(checks):
        if not isinstance(item, Mapping):
            _reject("INVALID_JAVA_EVIDENCE", "semantic check must be a mapping",
                    field=f"semantic_checks[{index}]")
        for key in ("code", "status", "reason"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                _reject("INVALID_JAVA_EVIDENCE", "semantic check field missing",
                        field=f"semantic_checks[{index}].{key}")
        if not _CHECK_CODE.fullmatch(item["code"]) or item["status"] not in _CHECK_STATUSES:
            _reject("INVALID_JAVA_EVIDENCE", "semantic check code/status invalid",
                    field=f"semantic_checks[{index}]")
    source_digest = evidence["source_digest"]
    if source_digest is not None and (
            not isinstance(source_digest, str) or not _SHA256.fullmatch(source_digest)):
        _reject("INVALID_JAVA_EVIDENCE", "source_digest must be lowercase SHA-256",
                field="source_digest", actual=source_digest)
    vstatus = evidence["verification_status"]
    if vstatus not in _VERIFICATION_STATUSES:
        _reject("INVALID_JAVA_EVIDENCE", "unknown verification_status",
                field="verification_status", actual=vstatus)
    if vstatus in ("COMPILED", "PASSED", "FAILED") and status != "AVAILABLE":
        _reject("INVALID_JAVA_EVIDENCE",
                "cannot claim compile/test result without an available toolchain",
                field="verification_status", actual=vstatus,
                toolchain_status=status)
    if evidence["training_eligible"] is not False:
        _reject("INVALID_JAVA_EVIDENCE", "java_evidence must carry training_eligible=false",
                field="training_eligible", actual=evidence["training_eligible"])
    if selection is not None:
        _selection_is_java(selection)
        for field in ("language_version", "profile_ref", "rules_digest",
                      "build_digest", "scope_ref"):
            expected = getattr(selection, field)
            actual = evidence[field]
            if type(actual) is not type(expected) or actual != expected:
                _reject("INVALID_JAVA_EVIDENCE",
                        "java_evidence does not match Selection",
                        field=field, expected=expected, actual=actual,
                        selection_digest=selection.selection_digest)
    if binding is not None:
        if not isinstance(binding, Mapping):
            _reject("INVALID_JAVA_EVIDENCE", "profile_binding must be a mapping")
        for field in ("profile_ref", "rules_digest", "build_digest", "scope_ref"):
            expected = binding.get(field)
            actual = evidence[field]
            if type(actual) is not type(expected) or actual != expected:
                _reject("INVALID_JAVA_EVIDENCE",
                        "java_evidence does not match profile_binding",
                        field=field, expected=expected, actual=actual)
    return _copy_json(dict(evidence))


def validate_java_row_binding(row, selection):
    """Verify profile_binding plus Java-specific evidence for one bound row."""
    _selection_is_java(selection)
    validate_row_binding(row, selection)
    if JAVA_EVIDENCE_FIELD not in row:
        _reject("MISSING_JAVA_EVIDENCE", "row has no java_evidence",
                missing=[JAVA_EVIDENCE_FIELD])
    _validate_java_evidence_object(row[JAVA_EVIDENCE_FIELD], selection=selection)
    return None


def bind_java_row(row, selection, *, toolchain=None, semantic_checks=(),
                  source_digest=None, verification_status=None):
    """Return a new row carrying profile_binding plus Java evidence."""
    _selection_is_java(selection)
    if not isinstance(row, Mapping):
        _reject("INVALID_ROW", "row must be a mapping",
                actual_type=type(row).__name__)
    evidence = java_evidence(selection, toolchain=toolchain,
                             semantic_checks=semantic_checks,
                             source_digest=source_digest,
                             verification_status=verification_status)
    working = dict(row)
    if JAVA_EVIDENCE_FIELD in working:
        try:
            existing = _validate_java_evidence_object(
                working[JAVA_EVIDENCE_FIELD], selection=selection)
        except ProfileRegistryError as exc:
            details = {"cause": exc.code}
            details.update(exc.details)
            raise ProfileRegistryError(
                "BINDING_CONFLICT",
                "existing java_evidence conflicts with selection; refusing to overwrite",
                details) from exc
        if existing != evidence:
            raise ProfileRegistryError(
                "BINDING_CONFLICT",
                "existing java_evidence differs from the new Java evidence",
                {"field": JAVA_EVIDENCE_FIELD, "cause": "INVALID_JAVA_EVIDENCE",
                 "selection_digest": selection.selection_digest})
        evidence = existing
    working[JAVA_EVIDENCE_FIELD] = _copy_json(evidence)
    bound = bind_row(working, selection)
    if bound.get("training_eligible") is not False:
        _reject("INVALID_JAVA_EVIDENCE", "bound row must carry training_eligible=false")
    return bound


def validate_java_batch(rows, selections=None):
    """Validate one Java batch: profile binding, Java evidence and batch identity."""
    validate_batch(rows, selections)
    if selections is None:
        for index, row in enumerate(rows):
            if JAVA_EVIDENCE_FIELD not in row:
                _reject("MISSING_JAVA_EVIDENCE", "row has no java_evidence",
                        row_index=index, missing=[JAVA_EVIDENCE_FIELD])
            try:
                _validate_java_evidence_object(
                    row[JAVA_EVIDENCE_FIELD], binding=row.get("profile_binding"))
            except ProfileRegistryError as exc:
                details = dict(exc.details)
                details["row_index"] = index
                raise ProfileRegistryError(exc.code, exc.message, details) from exc
        return None
    if isinstance(selections, Selection):
        selection_list = [selections] * len(rows)
    elif isinstance(selections, (list, tuple)) and len(selections) == len(rows):
        selection_list = list(selections)
    else:
        _reject("INVALID_BATCH", "selections must be a Selection or one per row")
    for index, (row, selection) in enumerate(zip(rows, selection_list)):
        try:
            validate_java_row_binding(row, selection)
        except ProfileRegistryError as exc:
            details = dict(exc.details)
            details["row_index"] = index
            raise ProfileRegistryError(exc.code, exc.message, details) from exc
    return None
