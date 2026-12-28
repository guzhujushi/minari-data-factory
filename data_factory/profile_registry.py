"""Factory-internal, evidence-bound profile selection; no repository code is loaded."""

from dataclasses import dataclass
import re
from typing import Mapping

from .common.schema import digest


_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_FORBIDDEN = re.compile(r"plugin|callable|module|import_path|entry_?point|adapter_path", re.I)


class ProfileRegistryError(Exception):
    """Stable public rejection shape for the P0-02 adapter and rejection tests."""

    def __init__(self, code, message, details=None):
        self.code = code
        self.message = message
        self.details = dict(details or {})
        super().__init__(message)


def _reject(code, message, **details):
    raise ProfileRegistryError(code, message, details)


def _required(row, names, location):
    missing = [name for name in names if name not in row or row[name] is None or row[name] == ""]
    if missing:
        _reject("MISSING_FIELD", "required binding field missing", location=location, missing=missing)


def _text(value, field):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        _reject("INVALID_FIELD", "expected nonempty, unpadded text", field=field)


def _sha(value, field, rules=False):
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        _reject("INVALID_RULES_DIGEST" if rules else "INVALID_FIELD",
                "expected lowercase SHA-256 hex digest", field=field)


def _no_executable_config(value, location="snapshot"):
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                _reject("INVALID_FIELD", "mapping key must be text", field=location)
            if _FORBIDDEN.search(key):
                _reject("EXECUTABLE_CONFIG", "executable configuration is forbidden",
                        field=location + "." + key)
            _no_executable_config(item, location + "." + key)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _no_executable_config(item, f"{location}[{index}]")
    elif callable(value):
        _reject("EXECUTABLE_CONFIG", "callable value is forbidden", field=location)


@dataclass(frozen=True)
class ProfileDescription:
    profile_id: str
    revision: int
    language: str
    language_version: str
    rules_digest: str
    adapter: str
    capabilities: tuple[str, ...]


@dataclass(frozen=True)
class Selection:
    repo: str
    commit: str
    blob: str
    build_target: str
    target_path: str
    profile_id: str
    revision: int
    profile_ref: str
    language: str
    language_version: str
    toolchain_version: str
    dependency_digest: str
    build_digest: str
    rules_digest: str
    capabilities: tuple[str, ...]
    scope_ref: str
    build_ref: str
    evidence_refs: tuple[str, ...]
    selection_digest: str

    def to_dict(self):
        """Return a detached, non-training factory record (not a wire envelope)."""
        result = {name: getattr(self, name) for name in self.__dataclass_fields__}
        result["capabilities"] = list(self.capabilities)
        result["evidence_refs"] = list(self.evidence_refs)
        result["training_eligible"] = False
        return result


class Registry:
    def __init__(self):
        self._profiles = {}

    def register(self, description):
        """Explicit code-side registration; snapshot data never calls this method."""
        if not isinstance(description, ProfileDescription):
            _reject("INVALID_PROFILE", "expected ProfileDescription")
        row = vars(description)
        _required(row, ("profile_id", "revision", "language", "language_version",
                        "rules_digest", "adapter", "capabilities"), "profile")
        for field in ("profile_id", "language", "language_version", "adapter"):
            _text(row[field], "profile." + field)
        if type(description.revision) is not int or description.revision <= 0:
            _reject("INVALID_REVISION", "revision must be a positive integer", field="profile.revision")
        _sha(description.rules_digest, "profile.rules_digest", rules=True)
        if not _ID.fullmatch(description.adapter):
            _reject("INVALID_PROFILE", "adapter must be an inert identifier", field="profile.adapter")
        if (not isinstance(description.capabilities, (tuple, list)) or
                not description.capabilities or
                any(not isinstance(x, str) or not _ID.fullmatch(x) for x in description.capabilities) or
                len(set(description.capabilities)) != len(description.capabilities)):
            _reject("INVALID_PROFILE", "capabilities must be distinct inert identifiers",
                    field="profile.capabilities")
        normalized = ProfileDescription(**{**row, "capabilities": tuple(description.capabilities)})
        key = (normalized.profile_id, normalized.revision)
        if key in self._profiles:
            _reject("DUPLICATE_PROFILE", "profile revision already registered", profile_id=key[0], revision=key[1])
        self._profiles[key] = normalized

    def select(self, snapshot, target_path, build_target, requested_language=None):
        if not isinstance(snapshot, Mapping):
            _reject("INVALID_FIELD", "snapshot must be a mapping", field="snapshot")
        _no_executable_config(snapshot)
        _required(snapshot, ("repo", "commit", "blobs", "build_targets"), "snapshot")
        for field in ("repo", "commit"):
            _text(snapshot[field], "snapshot." + field)
        for field in ("blobs", "build_targets"):
            if not isinstance(snapshot[field], Mapping):
                _reject("INVALID_FIELD", "expected mapping", field="snapshot." + field)
        _text(target_path, "target_path")
        if target_path not in snapshot["blobs"]:
            _reject("MISSING_FIELD", "target blob missing", location="snapshot.blobs", missing=[target_path])
        blob = snapshot["blobs"][target_path]
        _sha(blob, "snapshot.blobs." + target_path)
        if build_target is None:
            candidates = [name for name, row in snapshot["build_targets"].items()
                          if isinstance(row, Mapping) and
                          isinstance(row.get("paths"), (list, tuple)) and
                          target_path in row["paths"]]
            _reject("AMBIGUOUS_TARGET" if len(candidates) > 1 else "MISSING_FIELD",
                    "explicit build target required", missing=["build_target"], candidates=candidates)
        _text(build_target, "build_target")
        row = snapshot["build_targets"].get(build_target)
        if not isinstance(row, Mapping):
            _reject("TARGET_NOT_FOUND", "build target is not in snapshot", build_target=build_target)
        names = ("paths", "profile_id", "revision", "language", "language_version",
                 "toolchain_version", "dependency_digest", "build_digest", "rules_digest",
                 "scope_ref", "build_ref", "evidence_refs")
        _required(row, names, "snapshot.build_targets." + build_target)
        if not isinstance(row["paths"], (list, tuple)) or target_path not in row["paths"]:
            _reject("EVIDENCE_INSUFFICIENT", "target path has no build membership evidence",
                    target_path=target_path, build_target=build_target)
        for field in ("profile_id", "language", "language_version", "toolchain_version",
                      "scope_ref", "build_ref"):
            _text(row[field], "build_target." + field)
        if type(row["revision"]) is not int or row["revision"] <= 0:
            _reject("INVALID_REVISION", "revision must be a positive integer", field="build_target.revision")
        for field in ("dependency_digest", "build_digest"):
            _sha(row[field], "build_target." + field)
        _sha(row["rules_digest"], "build_target.rules_digest", rules=True)
        refs = row["evidence_refs"]
        if not isinstance(refs, (list, tuple)) or not refs:
            _reject("EVIDENCE_INSUFFICIENT", "build evidence references required", build_target=build_target)
        for ref in refs:
            _text(ref, "build_target.evidence_refs")
        if requested_language is not None:
            _text(requested_language, "requested_language")
            if requested_language != row["language"]:
                _reject("LANGUAGE_CONFLICT", "requested language conflicts with build evidence",
                        requested_language=requested_language, repository_language=row["language"],
                        evidence_refs=list(refs))
        key = (row["profile_id"], row["revision"])
        profile = self._profiles.get(key)
        if profile is None:
            _reject("UNREGISTERED_PROFILE", "profile revision is not registered",
                    profile_id=key[0], revision=key[1], evidence_refs=list(refs))
        for field in ("language", "language_version", "rules_digest"):
            if row[field] != getattr(profile, field):
                _reject("PROFILE_MISMATCH", "build evidence differs from registered profile",
                        field=field, registered=getattr(profile, field), repository=row[field],
                        evidence_refs=list(refs))
        profile_ref = "p" + digest([profile.profile_id, profile.revision, profile.rules_digest])[:32]
        fields = dict(repo=snapshot["repo"], commit=snapshot["commit"], blob=blob,
                      build_target=build_target, target_path=target_path,
                      profile_id=profile.profile_id, revision=profile.revision, profile_ref=profile_ref,
                      language=profile.language, language_version=profile.language_version,
                      toolchain_version=row["toolchain_version"],
                      dependency_digest=row["dependency_digest"], build_digest=row["build_digest"],
                      rules_digest=profile.rules_digest, capabilities=profile.capabilities,
                      scope_ref=row["scope_ref"], build_ref=row["build_ref"], evidence_refs=tuple(refs))
        return Selection(**fields, selection_digest=digest(fields))


def assert_same_batch(selections):
    """Reject cross-version/build batches before P0-02b writes any rows."""
    if not isinstance(selections, (list, tuple)) or not selections:
        _reject("INVALID_BATCH", "batch must contain selections")
    if any(not isinstance(item, Selection) for item in selections):
        _reject("INVALID_BATCH", "batch contains a non-Selection item")
    fields = ("profile_id", "revision", "rules_digest", "build_digest")
    baseline = {field: getattr(selections[0], field) for field in fields}
    mismatches = []
    for index, item in enumerate(selections[1:], 1):
        changed = {field: {"expected": baseline[field], "actual": getattr(item, field)}
                   for field in fields if getattr(item, field) != baseline[field]}
        if changed:
            mismatches.append({"index": index, "selection_digest": item.selection_digest,
                               "changed": changed})
    if mismatches:
        _reject("BATCH_MISMATCH", "profile or build differs within batch",
                baseline=baseline, mismatches=mismatches)
