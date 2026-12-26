"""Read-only TRACE capture helpers for ARA trace evidence.

This module intentionally avoids any network, provider, or training-export side
effects.  It provides deterministic redaction with metadata, an immutable run
manifest builder, and a read-only completeness verifier for Store raw records.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from typing import Any

try:  # support both package and data_factory-on-sys.path imports
    from .common.schema import canonical, digest
    from .common.storage import safe as _store_safe
except ImportError:  # pragma: no cover - exercised by script-style imports
    from common.schema import canonical, digest
    from common.storage import safe as _store_safe


REDACTION_RULES_VERSION = "ara-trace-redaction-v2"

MANIFEST_KIND = "ara-trace-run-manifest"
MANIFEST_SCHEMA_VERSION = "ara-trace-manifest-v1"
MANIFEST_RECORD_PREFIX = "ara-trace-manifest:"

VIEW_RECORD_KIND = "lw-view-record"
VIEW_RECORD_SCHEMA_VERSION = "lw-view-01"
VIEW_SOURCE_INDEX_SCHEMA = "df-view-source-index-0.1"
VIEW_REQUIRED_FIELDS = (
    "run", "node", "origin", "parent", "arm", "invocation",
    "projection_ref", "raw_ref", "expanded_ref", "event_ref",
    "check_refs", "source_refs", "versions", "purpose", "training_eligible",
)
VIEW_VERSION_FIELDS = ("mode", "profile", "template", "policy", "catalog", "code")
_VIEW_DERIVED_FIELDS = frozenset({"record_id", "view_ref", "view_digest", "record_digest"})
_VIEW_VERSION_ALIASES = {
    "mode": ("mode", "view"),
    "profile": ("profile", "profile_id"),
    "template": ("template", "template_digest", "prompt_template"),
    "policy": ("policy", "policy_digest"),
    "catalog": ("catalog", "catalog_digest"),
    "code": ("code", "code_digest"),
}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

_PLACEHOLDER_CREDENTIAL_KEY = "[REDACTED:credential_key]"
_PLACEHOLDER_BEARER = "[REDACTED:bearer_token]"
_PLACEHOLDER_SK = "[REDACTED:sk_key]"
_PLACEHOLDER_URL = "[REDACTED:url_credentials]"
_STORE_FORBIDDEN_KEY_NAMES = frozenset(
    {"api_key", "password", "authorization", "access_token", "private_key"}
)
_REDACTION_PLACEHOLDERS = frozenset(
    {
        _PLACEHOLDER_CREDENTIAL_KEY,
        _PLACEHOLDER_BEARER,
        _PLACEHOLDER_SK,
        _PLACEHOLDER_URL,
    }
)

# Key-name matching follows common.storage.safe's credential vocabulary and
# extends it with secret/credential/bearer.  Matching is segment-aware and
# case-insensitive; bare "token" is deliberately not matched so usage counts
# such as max_tokens remain auditable.
_CREDENTIAL_KEY_JOINED_TERMS = frozenset(
    {
        "api_key",
        "apikey",
        "api_token",
        "access_token",
        "accesstoken",
        "refresh_token",
        "refreshtoken",
        "id_token",
        "auth_token",
        "session_token",
        "private_key",
        "privatekey",
        "secret_key",
        "client_secret",
        "authorization",
        "password",
        "passwd",
        "bearer",
    }
)
_CREDENTIAL_KEY_SEGMENT_TERMS = frozenset(
    {
        "password",
        "passwd",
        "authorization",
        "secret",
        "credential",
        "credentials",
        "bearer",
    }
)

_URL_CREDENTIAL_RE = re.compile(
    r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)(?P<userinfo>[^/\s:@]+:[^/\s@]+)@"
)
# Assignment labels are classified by _is_credential_key rather than a
# fixed vocabulary.  The scanner consumes the whole assignment (label,
# separator, and value) only when that classifier returns True.
_ASSIGNMENT_LABEL_RE = re.compile(
    r"""(?<![A-Za-z0-9_-])(?:"(?P<dq_label>[A-Za-z][A-Za-z0-9_-]*)"|'(?P<sq_label>[A-Za-z][A-Za-z0-9_-]*)'|(?P<bare_label>[A-Za-z][A-Za-z0-9_-]*))"""
)
_ASSIGNMENT_SEPARATOR_RE = re.compile(r"\s*[:=]\s*")
_QUOTED_VALUE_RE = re.compile(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'")
_NONSPACE_TOKEN_RE = re.compile(r"\S+")
_AUTH_SCHEME_RE = re.compile(r"([A-Za-z][A-Za-z0-9_-]*)[ \t]+")
_AUTH_PARAM_RE = re.compile(
    r"""[A-Za-z][A-Za-z0-9_.-]*=(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,]+)"""
)
_AUTH_PARAM_SEPARATOR_RE = re.compile(r"\s*,\s*")
_BEARER_TOKEN_RE = re.compile(r"(?i)bearer\s+\S+")
_SK_KEY_RE = re.compile(r"(?i)(?<![A-Za-z0-9_\-])sk-[A-Za-z0-9_\-]{4,}")

_REQUIRED_COMPLETENESS_CLASSES = (
    "teacher-batch-input",
    "teacher-visible-input",
    "teacher-proposal",
    "teacher-tool-observation",
    "teacher-model-settlement",
)
_EXACT_RECORD_CATEGORIES = {
    "ara-trace-manifest": "ara-trace-manifest",
    "ara-trace-run-manifest": "ara-trace-manifest",
    "teacher-batch-input": "teacher-batch-input",
    "teacher-visible-input": "teacher-visible-input",
    "teacher-proposal": "teacher-proposal",
    "teacher-tool-observation": "teacher-tool-observation",
    "teacher-model-settlement": "teacher-model-settlement",
    "teacher-model-error": "teacher-model-error",
    "repair-attempt": "repair-attempt",
    "repair-result": "repair-result",
}

_UNREADABLE = object()


class TraceScanError(RuntimeError):
    """Raised when trace redaction cannot complete safely."""


def _digest_value(value: Any) -> str:
    try:
        result = digest(value)
    except Exception as exc:  # pragma: no cover - defensive boundary
        raise TraceScanError(f"canonical digest failed: {type(exc).__name__}") from exc
    if isinstance(result, bytes):
        return result.decode("utf-8")
    return result


def _child_path(path: str, key: Any) -> str:
    if isinstance(key, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        return f"{path}.{key}"
    try:
        rendered = json.dumps(key, ensure_ascii=False, sort_keys=True)
    except Exception:
        rendered = json.dumps(str(key), ensure_ascii=False)
    return f"{path}[{rendered}]"


def _normalized_key_segments(key: str) -> tuple[list[str], str]:
    # Split camelCase/PascalCase and punctuation so "clientSecret",
    # "x-api-key", and "apiKey" all yield stable lower-case segments.
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key)
    expanded = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", expanded)
    expanded = re.sub(r"[^A-Za-z0-9]+", "_", expanded).strip("_").lower()
    segments = [part for part in expanded.split("_") if part]
    return segments, "_".join(segments)


def _is_credential_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    segments, joined = _normalized_key_segments(key)
    if not segments:
        return False
    if joined in _CREDENTIAL_KEY_JOINED_TERMS:
        return True
    if any(segment in _CREDENTIAL_KEY_SEGMENT_TERMS for segment in segments):
        return True
    # Joined multi-segment forms such as "openai_api_key" or "my_access_token".
    compact = joined.replace("_", "")
    for term in _CREDENTIAL_KEY_JOINED_TERMS:
        compact_term = term.replace("_", "")
        if compact_term in compact:
            return True
    return False


def _is_authorization_label(label: str) -> bool:
    segments, _joined = _normalized_key_segments(label)
    return "authorization" in segments


def _consume_assignment_value(
    text: str, start: int, *, authorization: bool
) -> tuple[int, str] | None:
    if start >= len(text):
        return None
    quoted = _QUOTED_VALUE_RE.match(text, start)
    if quoted is not None:
        return quoted.end(), "credential_key"

    if authorization:
        scheme = _AUTH_SCHEME_RE.match(text, start)
        if scheme is not None:
            kind = "bearer_token" if scheme.group(1).lower() == "bearer" else "credential_key"
            body_start = scheme.end()
            param = _AUTH_PARAM_RE.match(text, body_start)
            if param is not None:
                end = param.end()
                while True:
                    separator = _AUTH_PARAM_SEPARATOR_RE.match(text, end)
                    if separator is None:
                        break
                    next_param = _AUTH_PARAM_RE.match(text, separator.end())
                    if next_param is None:
                        break
                    end = next_param.end()
                return end, kind
            quoted_body = _QUOTED_VALUE_RE.match(text, body_start)
            if quoted_body is not None:
                return quoted_body.end(), kind
            token = _NONSPACE_TOKEN_RE.match(text, body_start)
            if token is not None:
                return token.end(), kind
            return scheme.end(1), kind
        token = _NONSPACE_TOKEN_RE.match(text, start)
        if token is not None:
            return token.end(), "credential_key"
        return None

    token = _NONSPACE_TOKEN_RE.match(text, start)
    if token is not None:
        return token.end(), "credential_key"
    return None


def _redact_credential_assignments(text: str, counts: dict[str, int]) -> str:
    pieces: list[str] = []
    pos = 0
    while pos < len(text):
        label_match = _ASSIGNMENT_LABEL_RE.search(text, pos)
        if label_match is None:
            pieces.append(text[pos:])
            break
        label = (
            label_match.group("dq_label")
            or label_match.group("sq_label")
            or label_match.group("bare_label")
        )
        separator = _ASSIGNMENT_SEPARATOR_RE.match(text, label_match.end())
        if separator is None:
            pieces.append(text[pos:label_match.end()])
            pos = label_match.end()
            continue
        if not _is_credential_key(label):
            pieces.append(text[pos:separator.end()])
            pos = separator.end()
            continue
        consumed = _consume_assignment_value(
            text, separator.end(), authorization=_is_authorization_label(label)
        )
        if consumed is None:
            pieces.append(text[pos:separator.end()])
            pos = separator.end()
            continue
        end, kind = consumed
        pieces.append(text[pos:label_match.start()])
        pieces.append(
            _PLACEHOLDER_BEARER if kind == "bearer_token" else _PLACEHOLDER_CREDENTIAL_KEY
        )
        counts[kind] += 1
        pos = end
    return "".join(pieces)


def _redaction_entry(redaction_type: str, path: str, redacted_value: Any) -> dict:
    return {
        "type": redaction_type,
        "path": path,
        "rules_version": REDACTION_RULES_VERSION,
        "redacted_digest": _digest_value(redacted_value),
    }


def _redact_string_value(
    value: str, path: str, redactions: list
) -> str:
    current = value
    counts = {
        "url_credentials": 0,
        "bearer_token": 0,
        "credential_key": 0,
        "sk_key": 0,
    }

    def replace_url(match: re.Match[str]) -> str:
        replacement = f"{match.group('scheme')}{_PLACEHOLDER_URL}@"
        if match.group(0) == replacement:
            return replacement
        counts["url_credentials"] += 1
        return replacement

    current = _URL_CREDENTIAL_RE.sub(replace_url, current)
    current = _redact_credential_assignments(current, counts)

    bearer_count = len(_BEARER_TOKEN_RE.findall(current))
    if bearer_count:
        current = _BEARER_TOKEN_RE.sub(_PLACEHOLDER_BEARER, current)
        counts["bearer_token"] += bearer_count

    sk_count = len(_SK_KEY_RE.findall(current))
    if sk_count:
        current = _SK_KEY_RE.sub(_PLACEHOLDER_SK, current)
        counts["sk_key"] = sk_count

    if current != value:
        for kind in ("url_credentials", "bearer_token", "credential_key", "sk_key"):
            if counts[kind]:
                redactions.append(_redaction_entry(kind, path, current))
    return current


def _redact_node(node: Any, path: str, redactions: list, active: set[int]) -> Any:
    if isinstance(node, Mapping):
        node_id = id(node)
        if node_id in active:
            raise TraceScanError("cyclic structure encountered during redaction")
        active.add(node_id)
        try:
            output = {}
            for key, value in node.items():
                child_path = _child_path(path, key)
                if _is_credential_key(key):
                    if isinstance(value, str) and value in _REDACTION_PLACEHOLDERS:
                        output[key] = value
                    else:
                        output[key] = _PLACEHOLDER_CREDENTIAL_KEY
                        redactions.append(
                            _redaction_entry(
                                "credential_key", child_path, _PLACEHOLDER_CREDENTIAL_KEY
                            )
                        )
                else:
                    output[key] = _redact_node(value, child_path, redactions, active)
            return output
        finally:
            active.remove(node_id)

    if isinstance(node, list):
        node_id = id(node)
        if node_id in active:
            raise TraceScanError("cyclic structure encountered during redaction")
        active.add(node_id)
        try:
            return [
                _redact_node(item, f"{path}[{index}]", redactions, active)
                for index, item in enumerate(node)
            ]
        finally:
            active.remove(node_id)

    if isinstance(node, tuple):
        node_id = id(node)
        if node_id in active:
            raise TraceScanError("cyclic structure encountered during redaction")
        active.add(node_id)
        try:
            return tuple(
                _redact_node(item, f"{path}[{index}]", redactions, active)
                for index, item in enumerate(node)
            )
        finally:
            active.remove(node_id)

    if isinstance(node, str):
        return _redact_string_value(node, path, redactions)

    # Deep-copy non-JSON leaf objects so the caller's input is never mutated.
    return copy.deepcopy(node)


def redact_payload(value: Any) -> tuple[Any, list[dict], bool]:
    """Return (redacted_payload, redactions, replay_exact).

    Scanning is deterministic and works on a deep copy.  Any scan failure raises
    TraceScanError rather than returning a partially redacted result.
    """

    redactions: list[dict] = []
    try:
        redacted = _redact_node(value, "$", redactions, set())
    except TraceScanError:
        raise
    except Exception as exc:
        raise TraceScanError(f"trace redaction scan failed: {type(exc).__name__}") from exc
    return redacted, redactions, len(redactions) == 0


def _unknown_if_missing(value: Any) -> Any:
    return "UNKNOWN" if value is None else value


def build_run_manifest(
    *,
    run_id: Any,
    provenance: Any,
    manifest_digest: Any,
    search: Any,
    harness_limits: Any,
    code_version: Any,
    provider_id: Any = None,
    model_id: Any = None,
    config_digest: Any = None,
    repo_commit: Any = None,
    tool_definitions: Any = None,
    visible_scope: Any = None,
    budget_caps: Any = None,
    sampling: Any = None,
    model_version: Any = None,
    model_version_source: Any = None,
    unknown_reasons: Any = None,
) -> dict:
    """Build a sanitized, immutable-ready TRACE run manifest (pure function)."""

    inputs = {
        "run_id": run_id,
        "provenance": provenance,
        "manifest_digest": manifest_digest,
        "search": search,
        "harness_limits": harness_limits,
        "code_version": code_version,
        "provider_id": provider_id,
        "model_id": model_id,
        "config_digest": config_digest,
        "repo_commit": repo_commit,
        "tool_definitions": tool_definitions,
        "visible_scope": visible_scope,
        "budget_caps": budget_caps,
        "sampling": sampling,
        "model_version": model_version,
        "model_version_source": model_version_source,
    }
    sanitized, redactions, replay_exact = redact_payload(inputs)

    manifest = {
        "kind": MANIFEST_KIND,
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "run_id": _unknown_if_missing(sanitized["run_id"]),
        "provenance": _unknown_if_missing(sanitized["provenance"]),
        "manifest_digest": _unknown_if_missing(sanitized["manifest_digest"]),
        "code_version": _unknown_if_missing(sanitized["code_version"]),
        "provider_id": _unknown_if_missing(sanitized["provider_id"]),
        "model_id": _unknown_if_missing(sanitized["model_id"]),
        "config_digest": _unknown_if_missing(sanitized["config_digest"]),
        "repo_commit": _unknown_if_missing(sanitized["repo_commit"]),
        "search": _unknown_if_missing(sanitized["search"]),
        "search_digest": "UNKNOWN",
        "harness_limits": _unknown_if_missing(sanitized["harness_limits"]),
        "harness_limits_digest": "UNKNOWN",
        "tool_definitions": _unknown_if_missing(sanitized["tool_definitions"]),
        "tool_definitions_digest": "UNKNOWN",
        "visible_scope": _unknown_if_missing(sanitized["visible_scope"]),
        "budget_caps": _unknown_if_missing(sanitized["budget_caps"]),
        "sampling": _unknown_if_missing(sanitized["sampling"]),
        "sampling_digest": "UNKNOWN",
        "model_version": _unknown_if_missing(sanitized["model_version"]),
        "model_version_source": _unknown_if_missing(sanitized["model_version_source"]),
        "visible_scope_digest": "UNKNOWN",
        "unknown_reasons": copy.deepcopy(unknown_reasons or {}),
        "redactions": redactions,
        "replay_exact": replay_exact,
        "training_eligible": False,
    }
    manifest, _ = _store_safe_manifest_view(manifest)
    for field in ("search", "harness_limits", "tool_definitions",
                  "sampling", "visible_scope"):
        value = manifest[field]
        manifest[f"{field}_digest"] = (
            "UNKNOWN" if value == "UNKNOWN" else _digest_value(value)
        )
    return manifest


def _first_present(mapping: Mapping, names: tuple[str, ...]) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return None


def _maybe_decode_json(payload: Any) -> Any:
    if isinstance(payload, bytes):
        try:
            payload = payload.decode("utf-8")
        except Exception:
            return payload
    if isinstance(payload, str):
        stripped = payload.lstrip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                return json.loads(payload)
            except Exception:
                return payload
    return payload


def _normalize_record(record: Any) -> dict:
    if isinstance(record, Mapping):
        raw = dict(record)
        kind = _first_present(
            raw, ("kind", "record_kind", "type", "event", "name")
        )
        if "payload" in raw:
            payload = raw["payload"]
        elif "data" in raw:
            payload = raw["data"]
        elif "value" in raw:
            payload = raw["value"]
        elif "body" in raw:
            payload = raw["body"]
        else:
            payload = raw
        payload = _maybe_decode_json(payload)
        record_id = _first_present(
            raw, ("id", "record_id", "rid", "ref", "key", "digest")
        )
        run_id = _first_present(raw, ("run_id", "batch_id"))
        if isinstance(payload, Mapping):
            if kind is None:
                kind = _first_present(
                    payload, ("kind", "record_kind", "type", "event", "name")
                )
            if run_id is None:
                run_id = _first_present(payload, ("run_id", "batch_id"))
        return {
            "id": record_id,
            "kind": kind,
            "payload": payload,
            "run_id": run_id,
            "record": raw,
        }

    kind = _first_present_attrs(
        record, ("kind", "record_kind", "type", "event", "name")
    )
    record_id = _first_present_attrs(
        record, ("id", "record_id", "rid", "ref", "key", "digest")
    )
    run_id = _first_present_attrs(record, ("run_id", "batch_id"))
    payload = _first_present_attrs(record, ("payload", "data", "value", "body"))
    if payload is None:
        payload = record
    payload = _maybe_decode_json(payload)
    if isinstance(payload, Mapping):
        if kind is None:
            kind = _first_present(
                payload, ("kind", "record_kind", "type", "event", "name")
            )
        if run_id is None:
            run_id = _first_present(payload, ("run_id", "batch_id"))
    return {
        "id": record_id,
        "kind": kind,
        "payload": payload,
        "run_id": run_id,
        "record": record,
    }


def _first_present_attrs(obj: Any, names: tuple[str, ...]) -> Any:
    for name in names:
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                return value
    return None


def _unwrap_reader_result(result: Any) -> list[Any]:
    if result is None:
        return []
    if isinstance(result, Mapping):
        for key in ("raw", "records", "items", "results", "rows"):
            if key in result:
                return _unwrap_reader_result(result[key])
        # A dict that already looks like a single record should not have its
        # values split into pseudo-records.
        if any(k in result for k in ("kind", "payload", "id", "record_id")):
            return [result]
        return list(result.values())
    if isinstance(result, (str, bytes)):
        return [result]
    try:
        return list(result)
    except TypeError:
        return [result]


def _invoke_reader(fn: Any) -> Any:
    last_type_error = None
    attempts = (
        (lambda: fn("raw")),
        (lambda: fn(stream="raw")),
        (lambda: fn()),
    )
    for attempt in attempts:
        try:
            return attempt()
        except TypeError as exc:
            last_type_error = exc
            continue
    if last_type_error is not None:
        raise last_type_error
    return _UNREADABLE


def _iter_sqlite_raw_records(store: Any) -> list[dict] | None:
    """Read Store's raw channel directly with SELECT (never a write)."""

    connect = getattr(store, "connect", None)
    if not callable(connect):
        return None
    connection = None
    try:
        connection = connect()
        if not hasattr(connection, "execute"):
            return None
        try:
            rows = connection.execute(
                "SELECT id, payload FROM records WHERE channel = ? ORDER BY rowid",
                ("raw",),
            ).fetchall()
        except Exception:
            rows = connection.execute(
                "SELECT id, payload FROM records WHERE channel = ? ORDER BY id",
                ("raw",),
            ).fetchall()
        return [
            _normalize_record(
                {"id": record_id, "payload": _maybe_decode_json(payload)}
            )
            for record_id, payload in rows
        ]
    except Exception:
        return None
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass


def _iter_raw_records(store: Any) -> list[dict]:
    sqlite_records = _iter_sqlite_raw_records(store)
    if sqlite_records is not None:
        return sqlite_records

    reader_names = (
        "iter_records",
        "records",
        "list_records",
        "read_records",
        "get_records",
        "iter_stream",
        "read_stream",
        "stream_records",
        "list_stream",
        "scan_stream",
        "raw_records",
        "iter_raw",
        "scan",
    )
    last_error: Exception | None = None
    for name in reader_names:
        fn = getattr(store, name, None)
        if not callable(fn):
            continue
        try:
            result = _invoke_reader(fn)
        except Exception as exc:
            last_error = exc
            continue
        if result is _UNREADABLE:
            continue
        return [_normalize_record(item) for item in _unwrap_reader_result(result)]

    for attr_name in ("raw_records", "records", "_records", "raw", "_raw"):
        value = getattr(store, attr_name, None)
        if value is None or callable(value):
            continue
        if isinstance(value, Mapping) and "raw" in value:
            value = value["raw"]
        return [_normalize_record(item) for item in _unwrap_reader_result(value)]

    detail = f": {type(last_error).__name__}" if last_error else ""
    raise RuntimeError(f"Store exposes no supported read-only raw record reader{detail}")

def _payload_equal(left: Any, right: Any) -> bool:
    if left == right:
        return True
    try:
        return canonical(left) == canonical(right)
    except Exception:
        return False


def _store_safe_manifest_view(value: Any) -> tuple[Any, bool]:
    """Return a Store-safe copy when redacted values still sit under a key
    name rejected by common.storage.safe().

    This never hides an unredacted value: a forbidden key is only escaped when
    its value is one of this module's redaction placeholders.
    """

    if isinstance(value, Mapping):
        output = {}
        changed = False
        for key, child in value.items():
            if (
                isinstance(key, str)
                and key.lower() in _STORE_FORBIDDEN_KEY_NAMES
                and child
            ):
                if not (isinstance(child, str) and child in _REDACTION_PLACEHOLDERS):
                    raise ValueError(
                        "manifest contains an unredacted forbidden credential field"
                    )
                alias = key + "[REDACTED_KEY_NAME]"
                suffix = 2
                while alias in output:
                    alias = f"{key}[REDACTED_KEY_NAME:{suffix}]"
                    suffix += 1
                output[alias] = copy.deepcopy(child)
                changed = True
                continue
            nested, nested_changed = _store_safe_manifest_view(child)
            output[key] = nested
            changed = changed or nested_changed
        return output, changed
    if isinstance(value, list):
        output_list = []
        changed = False
        for item in value:
            nested, nested_changed = _store_safe_manifest_view(item)
            output_list.append(nested)
            changed = changed or nested_changed
        return output_list, changed
    if isinstance(value, tuple):
        output_tuple = []
        changed = False
        for item in value:
            nested, nested_changed = _store_safe_manifest_view(item)
            output_tuple.append(nested)
            changed = changed or nested_changed
        return tuple(output_tuple), changed
    return value, False


def _find_record_by_id(records: list[dict], record_id: str) -> dict | None:
    for record in records:
        candidates = (record.get("id"), record.get("kind"))
        if any(candidate is not None and str(candidate) == record_id for candidate in candidates):
            return record
    return None


def _lookup_store_record(store: Any, record_id: str) -> Any:
    getter = getattr(store, "get", None)
    if callable(getter):
        try:
            return getter("raw", record_id)
        except TypeError:
            pass
        except Exception:
            pass
    try:
        records = _iter_raw_records(store)
    except Exception:
        return _UNREADABLE
    found = _find_record_by_id(records, record_id)
    if found is None:
        return None
    return found.get("payload")


def record_run_manifest(store: Any, manifest: dict) -> str:
    """Append a manifest once under a deterministic id; never overwrite it."""

    if not isinstance(manifest, Mapping) or "run_id" not in manifest:
        raise ValueError("manifest must be a mapping containing run_id")

    record_id = MANIFEST_RECORD_PREFIX + str(_digest_value(manifest["run_id"]))
    comparison_view, _ = _store_safe_manifest_view(manifest)

    existing = _lookup_store_record(store, record_id)
    if existing is not _UNREADABLE and existing is not None:
        if _payload_equal(existing, manifest) or _payload_equal(existing, comparison_view):
            return record_id
        raise ValueError(f"manifest id conflict for {record_id}")

    try:
        store.append("raw", record_id, manifest)
    except ValueError:
        current = _lookup_store_record(store, record_id)
        if current is not _UNREADABLE and current is not None:
            if _payload_equal(current, manifest) or _payload_equal(current, comparison_view):
                return record_id
            raise ValueError(f"manifest id conflict for {record_id}") from None

        store_view, changed = _store_safe_manifest_view(manifest)
        if not changed:
            raise
        try:
            store.append("raw", record_id, store_view)
        except ValueError:
            current = _lookup_store_record(store, record_id)
            if current is not _UNREADABLE and current is not None:
                if _payload_equal(current, store_view):
                    return record_id
                raise ValueError(f"manifest id conflict for {record_id}") from None
            raise
    return record_id

def _record_run_ids(record: dict) -> set[str]:
    identifiers: set[str] = set()
    for source in (record, record.get("payload")):
        if not isinstance(source, Mapping):
            continue
        for key in ("run_id", "batch_id"):
            value = source.get(key)
            if value is not None:
                identifiers.add(str(value))
    return identifiers


def _record_attribution(record: dict, run_id: str, manifest_record_id: str) -> str:
    record_id = record.get("id")
    record_id_text = "" if record_id is None else str(record_id)
    if record_id_text == manifest_record_id:
        return "manifest"
    identifiers = _record_run_ids(record)
    if run_id in identifiers:
        return "run"
    if identifiers:
        return "other_run"
    return "unattributable"


def _record_id_tail(record_id: Any) -> str:
    if record_id is None:
        return ""
    return str(record_id).lower().rsplit(":", 1)[-1].strip()


def _classify_record(record: dict) -> str | None:
    record_id = record.get("id")
    kind = record.get("kind")
    payload = record.get("payload")
    record_id_text = "" if record_id is None else str(record_id)
    record_id_lower = record_id_text.lower()
    tail = _record_id_tail(record_id)

    payload_kind = payload.get("kind") if isinstance(payload, Mapping) else None
    if isinstance(payload_kind, str) and payload_kind.strip():
        return _EXACT_RECORD_CATEGORIES.get(payload_kind.strip().lower(), "other")

    kind_text = "" if kind is None else str(kind).strip().lower()
    if kind_text:
        category = _EXACT_RECORD_CATEGORIES.get(kind_text)
        if category is not None:
            return category
        if kind_text.startswith("teacher-") or "manifest" in kind_text:
            return "other"

    if "ara-trace-manifest" in record_id_lower or "ara-trace-run-manifest" in record_id_lower:
        return "ara-trace-manifest"
    if "batch-input" in record_id_lower or tail in {"batch-input", "batch_input"}:
        return "teacher-batch-input"
    if "visible-input" in record_id_lower or tail in {"visible-input", "visible_input"}:
        return "teacher-visible-input"
    if (
        "tool-observation" in record_id_lower
        or "tool_observation" in record_id_lower
        or tail in {"observation", "tool-observation", "tool_observation"}
    ):
        return "teacher-tool-observation"
    if "settlement" in record_id_lower or tail in {"settlement", "model-settlement"}:
        return "teacher-model-settlement"
    if (
        "model-error" in record_id_lower
        or "model_error" in record_id_lower
        or tail in {"error", "model-error", "model_error"}
    ):
        return "teacher-model-error"
    if "proposal" in record_id_lower:
        return "teacher-proposal"
    if isinstance(payload, Mapping):
        lowered_keys = {str(key).lower() for key in payload.keys()}
        if lowered_keys & {"proposal_ref", "proposal_id"}:
            return "teacher-proposal"
    return "other"


def verify_trace_completeness(store: Any, *, run_id: str) -> dict:
    """Read-only completeness check for one run's TRACE raw records."""

    run_id_value = _unknown_if_missing(run_id)
    run_id_text = str(run_id_value)
    manifest_record_id = MANIFEST_RECORD_PREFIX + str(_digest_value(run_id_value))

    counts = {
        "ara-trace-manifest": 0,
        "teacher-batch-input": 0,
        "teacher-visible-input": 0,
        "teacher-proposal": 0,
        "teacher-tool-observation": 0,
        "teacher-model-settlement": 0,
        "teacher-model-error": 0,
        "repair-attempt": 0,
        "repair-result": 0,
    }
    unattributable = {category: 0 for category in counts}
    records = _iter_raw_records(store)
    reconciled_call_keys = set()
    reconciled_in_flight = 0
    for record in records:
        payload = record.get("payload") if isinstance(record, Mapping) else None
        if not isinstance(payload, Mapping):
            continue
        if payload.get("kind") != "trace-in-flight-reconciliation":
            continue
        attribution = _record_attribution(record, run_id_text, manifest_record_id)
        if attribution != "run":
            continue
        reconciled_in_flight += 1
        call_key = payload.get("trace_record_call_key")
        if not isinstance(call_key, str) or not call_key:
            fields = (
                payload.get("run_id"), payload.get("task_id"),
                payload.get("layer"), payload.get("attempt"),
                payload.get("call_kind"),
            )
            if all(value is not None for value in fields):
                try:
                    call_key = _digest_value(list(fields))
                except TraceScanError:
                    call_key = None
        if isinstance(call_key, str) and call_key:
            reconciled_call_keys.add(call_key)

    excluded_reconciled_settlements = 0
    for record in records:
        category = _classify_record(record)
        if category not in counts:
            continue
        attribution = _record_attribution(record, run_id_text, manifest_record_id)
        if attribution == "other_run":
            continue
        if attribution == "unattributable":
            unattributable[category] += 1
            continue
        payload = record.get("payload") if isinstance(record, Mapping) else None
        if (category == "teacher-model-settlement"
                and isinstance(payload, Mapping)
                and payload.get("call_key") in reconciled_call_keys):
            excluded_reconciled_settlements += 1
            continue
        counts[category] += 1

    manifest_present = counts["ara-trace-manifest"] > 0
    gaps: list[str] = []
    if not manifest_present:
        gaps.append("missing:ara-trace-manifest")
    for required_class in _REQUIRED_COMPLETENESS_CLASSES:
        if counts[required_class] == 0:
            gaps.append(f"missing:{required_class}")
    for category, count in unattributable.items():
        if count:
            gaps.append(f"unattributable:{category}:{count}")

    return {
        "run_id": run_id_value,
        "manifest_present": manifest_present,
        "counts": counts,
        "gaps": gaps,
        "reconciled_in_flight": reconciled_in_flight,
        "excluded_reconciled_settlements": excluded_reconciled_settlements,
        "training_eligible": False,
    }


def _is_hex_ref(value: Any) -> bool:
    return isinstance(value, str) and _HEX64.fullmatch(value) is not None


def _version_value(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, Mapping):
        for key in ("digest", "sha256", "version", "id", "revision"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate
    return None


def _canonical_view_versions(versions: Any) -> dict:
    if not isinstance(versions, Mapping):
        raise ValueError("record_view versions must be a mapping")
    normalized = {}
    missing = []
    for key, aliases in _VIEW_VERSION_ALIASES.items():
        for alias in aliases:
            value = _version_value(versions.get(alias))
            if value is not None:
                normalized[key] = value
                break
        else:
            missing.append(key)
    if missing:
        raise ValueError("record_view versions missing: " + ", ".join(missing))
    # Keep the explicit code-digest spelling alongside the proposal's labels.
    normalized["code_digest"] = normalized["code"]
    alias_names = {alias for aliases in _VIEW_VERSION_ALIASES.values() for alias in aliases}
    for key, value in versions.items():
        if key not in normalized and key not in alias_names:
            normalized[key] = copy.deepcopy(value)
    return normalized


def view_record_digest(record: Any) -> str:
    """Return the content digest of a view record body without derived refs."""
    if not isinstance(record, Mapping):
        raise ValueError("view record must be a mapping")
    body = {key: copy.deepcopy(value) for key, value in record.items()
            if key not in _VIEW_DERIVED_FIELDS}
    return _digest_value(body)


def _lookup_raw_record(store: Any, record_id: str) -> Any:
    getter = getattr(store, "get", None)
    if callable(getter):
        try:
            found = getter("raw", record_id)
            if found is not None:
                return found
        except Exception:
            pass
    reader = getattr(store, "records", None)
    if callable(reader):
        try:
            for row in reader("raw"):
                if (isinstance(row, Mapping)
                        and (row.get("record_id") == record_id or row.get("id") == record_id)):
                    return row
        except Exception:
            pass
    return None


def _artifact_ref_reasons(store: Any, field: str, value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, str) or not value.strip():
        return [f"invalid_artifact_ref:{field}"]
    if not _is_hex_ref(value):
        # Opaque references (for example a domain event ID) are not content
        # addressed and cannot be digest-verified here.
        return []
    reader = getattr(store, "read", None)
    if not callable(reader):
        return [f"artifact_reader_unavailable:{field}"]
    try:
        reader(value)
    except FileNotFoundError:
        return [f"missing_artifact:{field}"]
    except ValueError:
        return [f"digest_mismatch:{field}"]
    except OSError:
        return [f"missing_artifact:{field}"]
    except Exception:
        return [f"artifact_unreadable:{field}"]
    return []


def _parent_reasons(store: Any, parent: Any, seen: set[str] | None = None,
                    depth: int = 0) -> list[str]:
    if parent is None:
        return []
    if depth > 64:
        return ["parent_cycle"]
    if not isinstance(parent, str) or not parent.strip():
        return ["invalid_parent"]
    seen = set() if seen is None else seen
    if parent in seen:
        return ["parent_cycle"]
    seen.add(parent)
    if _is_hex_ref(parent):
        reader = getattr(store, "read", None)
        if not callable(reader):
            return ["missing_parent"]
        try:
            value = reader(parent)
        except FileNotFoundError:
            return ["missing_parent"]
        except ValueError:
            return ["parent_digest_mismatch"]
        except Exception:
            return ["missing_parent"]
    else:
        value = _lookup_raw_record(store, parent)
        if value is None:
            return ["missing_parent"]
    if not isinstance(value, Mapping):
        return ["invalid_parent"]
    if value.get("training_eligible") is True:
        return ["parent_training_eligible"]
    expected = value.get("view_digest") or value.get("record_digest")
    if expected is not None:
        actual = view_record_digest(value) if (
            value.get("kind") == VIEW_RECORD_KIND or "view_digest" in value
        ) else _digest_value(value)
        if expected != actual:
            return ["parent_digest_mismatch"]
    nested = value.get("parent")
    if nested is not None:
        reasons = _parent_reasons(store, nested, seen, depth + 1)
        if reasons:
            return reasons
    return []


def _append_once(store: Any, channel: str, record_id: str, payload: Any) -> str:
    getter = getattr(store, "get", None)
    existing = None
    if callable(getter):
        try:
            existing = getter(channel, record_id)
        except Exception:
            existing = None
    if existing is not None:
        if _payload_equal(existing, payload):
            return "duplicate"
        raise ValueError(
            f"conflicting immutable record ID: channel={channel}, id={record_id}"
        )
    result = store.append(channel, record_id, payload)
    if result == "duplicate" and callable(getter):
        existing = getter(channel, record_id)
        if existing is not None and not _payload_equal(existing, payload):
            raise ValueError(
                f"conflicting immutable record ID: channel={channel}, id={record_id}"
            )
    return result


def record_view(store: Any, row: dict) -> str:
    """Persist one redacted lw view-lineage association record.

    Required association fields are ``run``, ``node``, ``origin``, ``parent``,
    ``arm``, ``invocation``, ``projection_ref``, ``raw_ref``, ``expanded_ref``,
    ``event_ref``, ``check_refs``, ``source_refs``, ``versions``, ``purpose``
    and ``training_eligible``.  A root may set ``parent`` to ``None``.  Every
    null or empty artifact slot must carry an explicit reason in
    ``null_reasons``.  Records are redacted before storage; a missing parent or
    a mismatched parent/artifact digest is isolated in the Store quarantine
    channel instead of the raw channel.
    """

    if store is None or not callable(getattr(store, "append", None)) or not callable(
            getattr(store, "artifact", None)):
        raise ValueError("record_view requires a Store with artifact/append")
    if not isinstance(row, Mapping):
        raise ValueError("record_view row must be a mapping")
    missing = [field for field in VIEW_REQUIRED_FIELDS if field not in row]
    if missing:
        raise ValueError("record_view missing required fields: " + ", ".join(missing))
    if row.get("training_eligible") is not False:
        raise ValueError("record_view training_eligible must remain False")
    for field in ("run", "node", "origin", "arm", "invocation", "purpose"):
        value = row.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"record_view {field} must be a nonempty string")
    if not isinstance(row.get("versions"), Mapping):
        raise ValueError("record_view versions must be a mapping")
    versions = _canonical_view_versions(row["versions"])
    check_refs = row.get("check_refs")
    source_refs = row.get("source_refs")
    if not isinstance(check_refs, list):
        raise ValueError("record_view check_refs must be a list")
    if not isinstance(source_refs, list):
        raise ValueError("record_view source_refs must be a list")

    supplied_reasons = row.get("null_reasons")
    if supplied_reasons is None:
        supplied_reasons = row.get("artifact_reasons")
    if supplied_reasons is None:
        supplied_reasons = row.get("reasons")
    if supplied_reasons is None:
        supplied_reasons = {}
    if not isinstance(supplied_reasons, Mapping):
        raise ValueError("record_view null_reasons must be a mapping")
    null_reasons = {
        str(key): str(value) for key, value in supplied_reasons.items()
        if isinstance(value, str) and value.strip()
    }

    quarantine_reasons: list[str] = []
    parent = row.get("parent")
    quarantine_reasons.extend(_parent_reasons(store, parent))
    if parent is None:
        null_reasons.setdefault("parent", "root")
    parent_refs = []
    supplied_parent_refs = row.get("parent_refs")
    if supplied_parent_refs is not None:
        if not isinstance(supplied_parent_refs, (list, tuple)):
            raise ValueError("record_view parent_refs must be a list")
        for index, ref in enumerate(supplied_parent_refs):
            if not isinstance(ref, str) or not ref.strip():
                quarantine_reasons.append(f"invalid_parent_ref:{index}")
                continue
            parent_refs.append(ref)
            for reason in _parent_reasons(store, ref):
                quarantine_reasons.append(f"parent_refs[{index}]:{reason}")
    if not parent_refs and "parent_refs" in row:
        null_reasons.setdefault("parent_refs", "root")
    for field in ("projection_ref", "raw_ref", "expanded_ref", "event_ref"):
        value = row.get(field)
        if value is None:
            null_reasons.setdefault(field, "not_produced")
        elif field in {"projection_ref", "raw_ref", "expanded_ref"} and not _is_hex_ref(value):
            quarantine_reasons.append(f"invalid_artifact_ref:{field}")
        else:
            quarantine_reasons.extend(_artifact_ref_reasons(store, field, value))
    if not check_refs:
        null_reasons.setdefault("check_refs", "not_applicable")
    else:
        for index, ref in enumerate(check_refs):
            if not isinstance(ref, str) or not ref.strip():
                quarantine_reasons.append(f"invalid_check_ref:{index}")
            else:
                quarantine_reasons.extend(
                    _artifact_ref_reasons(store, f"check_refs[{index}]", ref)
                )
    if not source_refs:
        null_reasons.setdefault("source_refs", "not_applicable")
    else:
        for index, ref in enumerate(source_refs):
            if isinstance(ref, str):
                if not ref.strip():
                    quarantine_reasons.append(f"invalid_source_ref:{index}")
            elif isinstance(ref, Mapping):
                sha = ref.get("sha256")
                if sha is not None and not _is_hex_ref(sha):
                    quarantine_reasons.append(f"invalid_source_digest:{index}")
                artifact_ref = ref.get("artifact_ref") or ref.get("ref")
                if artifact_ref is not None:
                    quarantine_reasons.extend(
                        _artifact_ref_reasons(store, f"source_refs[{index}]", artifact_ref)
                    )
            else:
                quarantine_reasons.append(f"invalid_source_ref:{index}")

    claimed_digest = row.get("record_digest") or row.get("payload_digest")
    if claimed_digest is not None:
        unsigned = {
            key: value for key, value in row.items()
            if key not in {"record_digest", "payload_digest", "view_ref", "view_digest"}
        }
        if not isinstance(claimed_digest, str) or claimed_digest != _digest_value(unsigned):
            quarantine_reasons.append("record_digest_mismatch")

    redacted, redactions, replay_exact = redact_payload(dict(row))
    redacted, _ = _store_safe_manifest_view(redacted)
    if not isinstance(redacted, Mapping):
        raise ValueError("record_view redaction did not produce an object")
    _store_safe(redacted)

    body = copy.deepcopy(dict(redacted))
    for derived in _VIEW_DERIVED_FIELDS | {"payload_digest"}:
        body.pop(derived, None)
    body["version"] = VIEW_RECORD_SCHEMA_VERSION
    body["kind"] = VIEW_RECORD_KIND
    body["versions"] = versions
    body["training_eligible"] = False
    body["null_reasons"] = null_reasons
    body["redactions"] = redactions
    body["replay_exact"] = replay_exact
    body["redaction_rules_version"] = REDACTION_RULES_VERSION
    body["parent"] = copy.deepcopy(redacted.get("parent"))
    if "parent_refs" in row or parent_refs:
        body["parent_refs"] = copy.deepcopy(parent_refs)
    for field in ("projection_ref", "raw_ref", "expanded_ref", "event_ref"):
        body[field] = copy.deepcopy(redacted.get(field))
    body["check_refs"] = copy.deepcopy(redacted.get("check_refs"))
    body["source_refs"] = copy.deepcopy(redacted.get("source_refs"))
    _store_safe(body)

    view_ref = store.artifact(body)
    body_digest = _digest_value(body)
    if view_ref != body_digest:
        raise ValueError("record_view artifact digest mismatch")
    identity = {
        "run": body["run"], "node": body["node"], "origin": body["origin"],
        "arm": body["arm"], "invocation": body["invocation"], "purpose": body["purpose"],
    }
    record_id = "lw-view:" + _digest_value(identity)

    if quarantine_reasons:
        qreasons = sorted(set(quarantine_reasons))
        quarantined = dict(
            body, record_id=record_id, attempted_record_id=record_id,
            view_ref=view_ref, view_digest=body_digest, record_digest=body_digest,
            kind="lw-view-quarantine", quarantine_reasons=qreasons,
            training_eligible=False,
        )
        quarantine_id = "lw-view-quarantine:" + _digest_value(
            [record_id, qreasons, body_digest]
        )
        _append_once(store, "quarantine", quarantine_id, quarantined)
        return quarantine_id

    stored = dict(
        body, record_id=record_id, view_ref=view_ref, view_digest=body_digest,
        record_digest=body_digest,
    )
    _append_once(store, "raw", record_id, stored)
    return record_id
