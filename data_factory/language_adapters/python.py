"""Python language adapter for the P0-02 profile registry boundary.

This adapter reads only the trusted snapshot mapping supplied by the caller and
the repository's Python 3.12 rules JSON file.  It never imports repository
modules, never loads plugins or callables, and never evaluates or executes
source text.

There is no implicit Python profile: ``python_profile_description`` builds a
description from explicit file contents and ``register_python_profile`` must be
called with an explicit ``Registry`` before ``select_python`` can succeed.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path

from ..profile_registry import (
    ProfileDescription,
    ProfileRegistryError,
    Registry,
    _no_executable_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RULES_PATH = REPO_ROOT / "behavior_proto" / "data" / "python-3.12.json"
LANGUAGE = "Python"
LANGUAGE_VERSION = "3.12"
ADAPTER_ID = "PythonAdapter"
CAPABILITIES = ("types", "scope")

_SNAPSHOT_FIELDS = ("repo", "commit", "blobs", "build_targets")
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")


def _reject(code, message, **details):
    raise ProfileRegistryError(code, message, details)


def _reject_duplicate_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            _reject("INVALID_FIELD", "duplicate key in python rules file",
                    field="python_rules", key=key)
        result[key] = value
    return result


def _reject_nonfinite(token):
    _reject("INVALID_FIELD", "non-finite number in python rules file",
            field="python_rules", token=token)


def _read_rules(rules_path=None):
    if rules_path is None:
        path = DEFAULT_RULES_PATH
    elif isinstance(rules_path, (str, Path)):
        path = Path(rules_path)
    else:
        _reject("INVALID_FIELD", "rules_path must be a path or string",
                field="rules_path")
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        _reject("MISSING_FIELD", "python rules file is missing",
                location="python_rules", missing=["rules_path"], path=str(path))
    except (OSError, ValueError) as exc:
        _reject("INVALID_FIELD", "python rules file could not be read",
                field="python_rules", path=str(path), error=type(exc).__name__)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _reject("INVALID_FIELD", "python rules file is not UTF-8",
                field="python_rules")
    try:
        data = json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_nonfinite)
    except (json.JSONDecodeError, RecursionError):
        _reject("INVALID_FIELD", "python rules file is not valid JSON",
                field="python_rules")
    if not isinstance(data, dict):
        _reject("INVALID_FIELD", "python rules file must contain a JSON object",
                field="python_rules")
    return data, hashlib.sha256(raw).hexdigest()


def _rules_identity(data):
    missing = [field for field in ("id", "revision")
               if field not in data or data[field] is None or data[field] == ""]
    if missing:
        _reject("MISSING_FIELD", "python rules identity field missing",
                location="python_rules", missing=missing)
    profile_id = data["id"]
    if (not isinstance(profile_id, str) or not profile_id.strip()
            or profile_id != profile_id.strip()):
        _reject("INVALID_FIELD", "python rules id must be nonempty, unpadded text",
                field="python_rules.id")
    revision = data["revision"]
    if type(revision) is not int or revision <= 0:
        _reject("INVALID_REVISION", "python rules revision must be a positive integer",
                field="python_rules.revision")
    return profile_id, revision


def load_python_rules(rules_path=None):
    """Read and validate python-3.12.json without executing any repository code."""
    data, _ = _read_rules(rules_path)
    _rules_identity(data)
    return data


def python_profile_description(*, rules_path=None, language=LANGUAGE,
                               language_version=LANGUAGE_VERSION,
                               capabilities=CAPABILITIES):
    """Construct the Python ProfileDescription from the rules file contents.

    ``profile_id`` and ``revision`` come from the JSON fields ``id`` and
    ``revision`` (missing values are rejected, never defaulted).  The
    ``rules_digest`` is the SHA-256 of the exact raw bytes of the rules file,
    with no whitespace or key-order normalization.
    """
    data, rules_digest = _read_rules(rules_path)
    profile_id, revision = _rules_identity(data)
    for field, value in (("language", language),
                         ("language_version", language_version)):
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            _reject("INVALID_FIELD", "expected nonempty, unpadded text",
                    field="profile." + field)
    if isinstance(capabilities, str) or not isinstance(capabilities, (tuple, list)):
        _reject("INVALID_PROFILE", "capabilities must be a sequence of identifiers",
                field="profile.capabilities")
    caps = tuple(capabilities)
    if (not caps
            or any(not isinstance(item, str) or not _ID.fullmatch(item)
                   for item in caps)
            or len(set(caps)) != len(caps)):
        _reject("INVALID_PROFILE", "capabilities must be distinct inert identifiers",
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


def register_python_profile(registry, *, rules_path=None, language=LANGUAGE,
                            language_version=LANGUAGE_VERSION,
                            capabilities=CAPABILITIES):
    """Explicitly register the Python ProfileDescription in ``registry``."""
    if not isinstance(registry, Registry):
        _reject("INVALID_FIELD", "expected a Profile Registry", field="registry")
    description = python_profile_description(
        rules_path=rules_path,
        language=language,
        language_version=language_version,
        capabilities=capabilities,
    )
    registry.register(description)
    return description


def build_python_snapshot(trusted_snapshot):
    """Validate a trusted snapshot and construct the Registry.select mapping.

    The full input is scanned by the P0-02a executable-configuration guard
    before the four Registry fields are copied.  Missing repository, commit,
    blob, build-target, membership, profile, or evidence fields are not
    invented here; the resulting mapping is passed to ``Registry.select``,
    which rejects missing or inconsistent evidence with P0-02a error codes.
    """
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
        build_targets[name] = dict(row) if isinstance(row, Mapping) else row
    return {
        "repo": trusted_snapshot["repo"],
        "commit": trusted_snapshot["commit"],
        "blobs": blobs,
        "build_targets": build_targets,
    }


def select_python(registry, trusted_snapshot, target_path, build_target=None,
                  requested_language=None):
    """Select a Python build binding; the .py extension alone never decides."""
    if not isinstance(registry, Registry):
        _reject("INVALID_FIELD", "expected a Profile Registry", field="registry")
    snapshot = build_python_snapshot(trusted_snapshot)
    return registry.select(snapshot, target_path, build_target, requested_language)
