"""Trusted lineage, split policy, usage history and retention isolation.

The registry is a guarded SQLite ledger. Every committed mutation is preceded
by a verified snapshot and appended to a digest ledger. Readback verifies the
event ledger, state digest and cross-table references before exposing a
``LineageIndex`` or B.1 lineage references. All records remain training
ineligible until independent formal admission; this module never enables
formal training or export.
"""
from __future__ import annotations

import os
import re
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any, Mapping, Sequence

from .common.schema import canonical, digest, parse

SCHEMA = "minari.lineage-registry/1"
GROUP_BASIS_VERSION = "minari.group-basis/1"
SPLIT_POLICY_VERSION = "minari-split-v1"
SPLIT_SEED = "minari-split-v1"
SPLIT_RATIOS = {"train": 80, "validation": 10, "test": 10}
MIN_GROUPS_PER_EVAL = 1
ASSIGNMENT_METHOD = "stable-hash-quota-v1"
SPLITS = ("train", "validation", "test")
SPLIT_TIE_ORDER = ("test", "validation", "train")
USAGE_CLASSES = ("internal", "benchmark_only", "reserved", "quarantine", "unknown")
ANCHOR_KINDS = ("task_origin", "source_item", "family", "reserved_set", "same_root")
EDGE_KINDS = ("translation", "paraphrase", "variant", "fork", "clone", "duplicate",
              "same_source", "same_family")
_CONTROLLED_PROVENANCE = frozenset({"controlled_standin", "fixture", "mock",
                                    "synthetic_standin", "controlled_substitute"})
_USAGE_CLASS_RANK = {name: rank for rank, name in enumerate(
    ("internal", "benchmark_only", "reserved", "unknown", "quarantine"))}
_SPLIT_RANK = {"train": 0, "validation": 1, "test": 2}
_CLEAR_STATUS = frozenset({"clear", "clean", "verified", "recorded", "allowed",
                           "pass", "approved", "rights_verified", "no_contamination"})
_NEGATIVE_STATUS = frozenset({"unknown", "unverified", "missing", "denied", "pending",
                              "conflict", "quarantined", "quarantine", "failed",
                              "contaminated", "prohibited"})
_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_GENESIS = digest(["minari-lineage-registry-genesis", SCHEMA])


class LineageRegistryError(ValueError):
    """Guarded lineage registry failure (integrity, missing history, conflict)."""

    def __init__(self, reason_code: str, detail: str = "", *, receipt: Mapping[str, Any] | None = None):
        self.reason_code = reason_code
        self.detail = detail
        self.receipt = dict(receipt or {})
        super().__init__(reason_code + (f": {detail}" if detail else ""))


class LineageConflictError(LineageRegistryError):
    """Registration or usage would cross splits or move a trained family to test."""


def _sorted_anchors(basis: Mapping[str, Any]) -> list[list[str]]:
    # same_root members connect rows via the component, but per-task ids must
    # not perturb the group id when another run of the same lineage joins.
    return sorted(
        {(str(item.get("kind")), str(item.get("ref")))
         for item in basis.get("anchors", [])
         if isinstance(item, Mapping) and item.get("kind") and item.get("ref")
         and item.get("kind") != "same_root"}
    )


def _sorted_edges(basis: Mapping[str, Any]) -> list[list[str]]:
    result = set()
    for item in basis.get("lineage_edges", []):
        if not isinstance(item, Mapping):
            continue
        kind = item.get("kind")
        from_ref, to_ref = item.get("from_ref"), item.get("to_ref")
        if not (kind and from_ref and to_ref):
            continue
        if str(from_ref).startswith("same_root:") or str(to_ref).startswith("same_root:"):
            continue
        result.add((str(kind), str(from_ref), str(to_ref)))
    return [list(item) for item in sorted(result)]


def group_id_from_basis(basis: Mapping[str, Any]) -> str:
    """Deterministically derive a group id from sorted anchors and lineage edges."""
    anchors = [list(item) for item in _sorted_anchors(basis)]
    edges = [list(item) for item in _sorted_edges(basis)]
    component = basis.get("component_id")
    if anchors or edges:
        material = {"anchors": anchors, "edges": edges}
    else:
        material = {"component_id": component}
    return "rd10-group:" + digest(["rd10-lineage-group-1.0", material])


def group_id_for(root_task_id: str, source_ref: str | None = None,
                 family_ref: str | None = None, component_ref: str | None = None,
                 language: str | None = None, *,
                 source: str | None = None, family: str | None = None,
                 component: str | None = None,
                 anchors: Sequence[Mapping[str, Any]] | None = None,
                 lineage_edges: Sequence[Mapping[str, Any]] | None = None) -> str:
    """Backward-compatible group derivation with optional lineage anchors."""
    if source_ref is None:
        source_ref = source
    if family_ref is None:
        family_ref = family
    if component_ref is None:
        component_ref = component
    if anchors is not None or lineage_edges is not None:
        basis = {
            "basis_version": GROUP_BASIS_VERSION, "component_id": component_ref,
            "anchors": list(anchors or []), "lineage_edges": list(lineage_edges or []),
            "basis_complete": True, "languages": [],
        }
        return group_id_from_basis(basis)
    if component_ref is not None:
        return group_id_from_basis({"component_id": component_ref})
    if source_ref is not None or family_ref is not None:
        derived = []
        if source_ref is not None:
            derived.append({"kind": "source_item", "ref": str(source_ref), "evidence_ref": "declared"})
        if family_ref is not None:
            derived.append({"kind": "family", "ref": str(family_ref), "evidence_ref": "declared"})
        return group_id_from_basis({
            "basis_version": GROUP_BASIS_VERSION, "component_id": None,
            "anchors": derived, "lineage_edges": [], "basis_complete": True, "languages": [],
        })
    return "rd10-group:" + digest(["rd10-root-group-0.1", root_task_id])


def validate_group_basis(basis: Mapping[str, Any]) -> list[str]:
    """Return closed-shape errors for a group_basis object (empty when valid)."""
    errors: list[str] = []
    if not isinstance(basis, Mapping):
        return ["group_basis_not_object"]
    if basis.get("basis_version") != GROUP_BASIS_VERSION:
        errors.append("group_basis_version")
    anchors = basis.get("anchors")
    if not isinstance(anchors, list):
        errors.append("group_basis_anchors")
    else:
        for index, item in enumerate(anchors):
            if not isinstance(item, Mapping):
                errors.append(f"group_anchor[{index}]")
                continue
            if item.get("kind") not in ANCHOR_KINDS:
                errors.append(f"group_anchor_kind[{index}]")
            for key in ("ref", "evidence_ref"):
                if not isinstance(item.get(key), str) or not item.get(key):
                    errors.append(f"group_anchor_{key}[{index}]")
    edges = basis.get("lineage_edges")
    if not isinstance(edges, list):
        errors.append("group_basis_edges")
    else:
        for index, item in enumerate(edges):
            if not isinstance(item, Mapping):
                errors.append(f"lineage_edge[{index}]")
                continue
            if item.get("kind") not in EDGE_KINDS:
                errors.append(f"lineage_edge_kind[{index}]")
            for key in ("from_ref", "to_ref", "evidence_ref"):
                if not isinstance(item.get(key), str) or not item.get(key):
                    errors.append(f"lineage_edge_{key}[{index}]")
    if not isinstance(basis.get("basis_complete"), bool):
        errors.append("group_basis_complete")
    languages = basis.get("languages")
    if not isinstance(languages, list) or not all(isinstance(item, str) for item in languages):
        errors.append("group_basis_languages")
    if basis.get("basis_complete") is False:
        reasons = basis.get("reason_codes")
        if not isinstance(reasons, list) or not reasons or not all(
                isinstance(item, str) and item for item in reasons):
            errors.append("group_basis_reason_codes")
    if "component_id" in basis and basis.get("component_id") is not None and not isinstance(
            basis.get("component_id"), str):
        errors.append("group_basis_component_id")
    if "split" in basis and basis.get("split") is not None and basis.get("split") not in SPLITS:
        errors.append("group_basis_split")
    if "group_id" in basis and basis.get("group_id") != group_id_from_basis(basis):
        errors.append("group_basis_group_id")
    return sorted(set(errors))


def default_split_policy() -> dict[str, Any]:
    return {
        "policy_version": SPLIT_POLICY_VERSION,
        "seed": SPLIT_SEED,
        "ratios": dict(SPLIT_RATIOS),
        "min_groups_per_eval": MIN_GROUPS_PER_EVAL,
        "assignment_method": ASSIGNMENT_METHOD,
    }


def validate_split_policy(policy: Mapping[str, Any] | None) -> list[str]:
    """Validate an explicit split policy without silently correcting it."""
    errors: list[str] = []
    if policy is None:
        return errors
    if not isinstance(policy, Mapping):
        return ["split_policy_not_object"]
    allowed = {"policy_version", "seed", "ratios", "min_groups_per_eval",
               "assignment_method", "registry_version"}
    if set(policy) - allowed:
        errors.append("split_policy_unknown_field")
    version = policy.get("policy_version", SPLIT_POLICY_VERSION)
    seed = policy.get("seed", SPLIT_SEED)
    method = policy.get("assignment_method", ASSIGNMENT_METHOD)
    if not isinstance(version, str) or not version:
        errors.append("invalid_split_policy_version")
    if not isinstance(seed, str) or not seed.strip():
        errors.append("invalid_split_policy_seed")
    if not isinstance(method, str) or not method:
        errors.append("invalid_split_assignment_method")
    elif version == SPLIT_POLICY_VERSION and method != ASSIGNMENT_METHOD:
        errors.append("split_policy_version_method_mismatch")
    ratios = policy.get("ratios", SPLIT_RATIOS)
    if not isinstance(ratios, Mapping) or set(ratios) != set(SPLITS):
        errors.append("invalid_split_ratios")
    else:
        for split in SPLITS:
            value = ratios.get(split)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                errors.append("invalid_split_ratio_value")
                break
        else:
            if sum(ratios.values()) != 100:
                errors.append("split_ratios_must_sum_to_100")
    minimum = policy.get("min_groups_per_eval", MIN_GROUPS_PER_EVAL)
    if not isinstance(minimum, int) or isinstance(minimum, bool) or minimum <= 0:
        errors.append("invalid_min_groups_per_eval")
    elif isinstance(ratios, Mapping) and all(
            isinstance(ratios.get(split), int) for split in ("validation", "test")):
        if minimum > 0 and (ratios.get("validation", 0) == 0 or ratios.get("test", 0) == 0):
            errors.append("split_policy_zero_eval_ratio_with_minimum")
    if "registry_version" in policy:
        registry_version = policy.get("registry_version")
        if not isinstance(registry_version, str) or not registry_version:
            errors.append("invalid_split_policy_registry_version")
    return sorted(set(errors))


def normalize_split_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    errors = validate_split_policy(policy)
    if errors:
        raise LineageRegistryError("invalid_split_policy", ",".join(errors))
    base = default_split_policy()
    if policy is not None:
        for key in ("policy_version", "seed", "ratios", "min_groups_per_eval",
                    "assignment_method", "registry_version"):
            if key in policy:
                base[key] = policy[key]
    base["ratios"] = {split: int(base["ratios"][split]) for split in SPLITS}
    base.setdefault("registry_version", SCHEMA)
    return base


def _split_policy_ref(config: Mapping[str, Any]) -> str:
    stable = {
        "policy_version": config["policy_version"],
        "seed": config["seed"],
        "ratios": {split: int(config["ratios"][split]) for split in SPLITS},
        "min_groups_per_eval": int(config["min_groups_per_eval"]),
        "assignment_method": config["assignment_method"],
        "registry_version": config.get("registry_version", SCHEMA),
    }
    return "split-policy:" + digest(["minari-split-policy-ref/1", stable])


def _strictest_split(splits: Sequence[str]) -> str | None:
    values = [split for split in splits if split in SPLITS]
    if not values:
        return None
    return max(values, key=lambda item: _SPLIT_RANK[item])


def _class_rank(value: str) -> int:
    return _USAGE_CLASS_RANK.get(value, _USAGE_CLASS_RANK["unknown"])


def _strictest_usage_class(values: Sequence[str]) -> str:
    return max(values, key=_class_rank) if values else "internal"


def _status_is_clear(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower() in _CLEAR_STATUS


_REVIEW_CLUE_PREFIXES = (
    "near-duplicate", "near_duplicate", "review-clue", "review_clue",
    "text-similarity", "text_similarity", "similarity-score",
    "similarity_score", "jaccard-score", "jaccard_score",
)


def _is_review_clue_evidence(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    lowered = value.strip().lower()
    if re.fullmatch(r"(?:0(?:\.\d+)?|1(?:\.0+)?)", lowered):
        return True
    if any(lowered == prefix or lowered.startswith(prefix + sep)
           for prefix in _REVIEW_CLUE_PREFIXES for sep in (":", "/", "#", " ", "=", "-")):
        return True
    if ("jaccard" in lowered or "similarity" in lowered) and re.search(r"\d", lowered):
        return True
    return False


def _normalize_content(value: Any) -> str:
    if isinstance(value, (Mapping, list, tuple)):
        raw = canonical(value)
    else:
        raw = str(value)
    raw = unicodedata.normalize("NFKC", raw).lower()
    return " ".join(_TOKEN_RE.findall(raw))


def content_fingerprint(value: Any) -> dict[str, Any]:
    """Deterministic content fingerprint used only for review clues."""
    normalized = _normalize_content(value)
    tokens = normalized.split()
    shingles = sorted({" ".join(tokens[index:index + 3])
                       for index in range(max(0, len(tokens) - 2))})
    return {
        "normalized_digest": digest(["minari-content-normalized/1", normalized]),
        "token_count": len(tokens),
        "shingle_count": len(shingles),
        "tokens": tokens,
        "shingles": shingles,
    }


def near_duplicate_clues(records: Sequence[Mapping[str, Any]], *, threshold: float = 0.82,
                         max_clues: int = 1000) -> dict[str, Any]:
    """Return text-similarity review clues; never assert or merge same-source."""
    if not isinstance(threshold, (int, float)) or isinstance(threshold, bool) or not 0 < threshold <= 1:
        raise ValueError("threshold must be between 0 and 1")
    prepared = []
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            continue
        ref = (record.get("ref") or record.get("record_ref") or record.get("root_task_id")
               or record.get("task_id") or record.get("id") or f"record-{index}")
        content = None
        for key in ("content", "text", "prompt", "body", "payload"):
            if record.get(key) is not None:
                content = record.get(key)
                break
        if content is None:
            continue
        prepared.append((str(ref), content_fingerprint(content)))
    prepared.sort(key=lambda item: item[0])
    clues = []
    for left_index in range(len(prepared)):
        left_ref, left = prepared[left_index]
        left_shingles = set(left["shingles"])
        left_tokens = set(left["tokens"])
        for right_index in range(left_index + 1, len(prepared)):
            right_ref, right = prepared[right_index]
            right_shingles = set(right["shingles"])
            right_tokens = set(right["tokens"])
            union = left_shingles | right_shingles
            if union:
                score = len(left_shingles & right_shingles) / len(union)
                method = "normalized-token-3gram-jaccard-v1"
            else:
                union_tokens = left_tokens | right_tokens
                score = (len(left_tokens & right_tokens) / len(union_tokens)) if union_tokens else 0.0
                method = "normalized-token-jaccard-v1"
            if score + 1e-12 < float(threshold):
                continue
            clues.append({
                "left_ref": left_ref, "right_ref": right_ref,
                "score": round(score, 12), "scoring_method": method,
                "exact_normalized_match": left["normalized_digest"] == right["normalized_digest"],
                "classification": "review_clue_only", "same_source_claim": False,
                "merge_allowed": False, "requires_trusted_evidence": True,
                "training_eligible": False, "production_enabled": False,
                "formal_export": False,
            })
    clues.sort(key=lambda item: (-item["score"], item["left_ref"], item["right_ref"]))
    truncated = len(clues) > max_clues
    if truncated:
        clues = clues[:max_clues]
    return {
        "schema": "minari.near-duplicate-review/1", "threshold": float(threshold),
        "records_considered": len(prepared), "clue_count": len(clues),
        "truncated": truncated, "clues": clues, "auto_merges": 0,
        "basis_note": "text similarity is a review clue only; source/family anchors or explicit trusted edges are required to merge components",
        "training_eligible": False, "production_enabled": False, "formal_export": False,
    }


def _table_rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    conn.row_factory = sqlite3.Row
    return [dict(row) for row in conn.execute(sql, params)]


def _json_object(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return parse(value)
    except Exception:
        return value


class LineageRegistry:
    """Guarded persistent lineage, split-usage and migration ledger."""

    def __init__(self, path: Path | str, *, create: bool = True):
        self.path = Path(path)
        if not self.path.exists():
            if not create:
                raise FileNotFoundError(self.path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = self._connect()
            try:
                self._initialize(conn)
            finally:
                conn.close()
        else:
            conn = self._connect()
            try:
                meta = ({row["key"]: row["value"] for row in _table_rows(
                    conn, "SELECT key,value FROM meta")} if self._has_meta(conn) else {})
                if meta.get("schema_version") != SCHEMA:
                    raise LineageRegistryError(
                        "lineage_registry_schema_mismatch",
                        f"expected {SCHEMA}, found {meta.get('schema_version')!r}",
                    )
                self._verify_conn(conn)
            finally:
                conn.close()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @staticmethod
    def _has_meta(conn: sqlite3.Connection) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
        ).fetchone()
        return row is not None

    def _initialize(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE events (
                seq INTEGER PRIMARY KEY,
                event_id TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                outcome TEXT NOT NULL,
                payload TEXT NOT NULL,
                prev_digest TEXT NOT NULL,
                digest TEXT NOT NULL
            );
            CREATE TABLE components (
                component_id TEXT PRIMARY KEY,
                created_seq INTEGER NOT NULL
            );
            CREATE TABLE anchors (
                component_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                ref TEXT NOT NULL,
                language TEXT,
                evidence_ref TEXT NOT NULL,
                snapshot_ref TEXT,
                version TEXT NOT NULL DEFAULT '1',
                PRIMARY KEY (kind, ref)
            );
            CREATE TABLE tasks (
                run_id TEXT NOT NULL,
                root_task_id TEXT NOT NULL,
                component_id TEXT NOT NULL,
                language TEXT,
                evidence_ref TEXT NOT NULL,
                version TEXT NOT NULL DEFAULT '1',
                row_ref TEXT,
                PRIMARY KEY (run_id, root_task_id)
            );
            CREATE TABLE edges (
                edge_id TEXT PRIMARY KEY,
                component_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                from_ref TEXT NOT NULL,
                to_ref TEXT NOT NULL,
                evidence_ref TEXT NOT NULL,
                version TEXT NOT NULL,
                created_seq INTEGER NOT NULL,
                UNIQUE (kind, from_ref, to_ref)
            );
            CREATE TABLE usages (
                usage_id TEXT PRIMARY KEY,
                component_id TEXT NOT NULL,
                split TEXT NOT NULL,
                purpose TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                evidence_ref TEXT NOT NULL,
                run_id TEXT,
                root_task_id TEXT,
                family_ref TEXT,
                usage_class TEXT NOT NULL DEFAULT 'internal',
                event_digest TEXT NOT NULL
            );
            CREATE TABLE conflicts (
                conflict_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                reason_code TEXT NOT NULL,
                detail TEXT NOT NULL,
                event_digest TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE TABLE component_conflicts (
                conflict_id TEXT NOT NULL,
                component_id TEXT NOT NULL,
                PRIMARY KEY (conflict_id, component_id)
            );
            CREATE TABLE registrations (
                receipt_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                subject TEXT NOT NULL,
                component_id TEXT NOT NULL,
                event_digest TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE TABLE registration_meta (
                kind TEXT NOT NULL,
                subject TEXT NOT NULL,
                version TEXT NOT NULL,
                component_id TEXT NOT NULL,
                usage_class TEXT NOT NULL,
                rights_status TEXT,
                license_status TEXT,
                permission_status TEXT,
                contamination_status TEXT,
                authority_ref TEXT,
                provenance_class TEXT,
                snapshot_ref TEXT,
                metadata_json TEXT NOT NULL,
                rows_json TEXT NOT NULL,
                evidence_ref TEXT NOT NULL,
                event_digest TEXT NOT NULL,
                PRIMARY KEY (kind, subject, version)
            );
            CREATE TABLE split_assignments (
                component_id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL,
                split TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                seed TEXT NOT NULL,
                assignment_method TEXT NOT NULL,
                hash_rank TEXT NOT NULL,
                assigned_seq INTEGER NOT NULL,
                locked INTEGER NOT NULL,
                event_digest TEXT NOT NULL
            );
            CREATE TABLE group_aliases (
                group_id TEXT PRIMARY KEY,
                component_id TEXT NOT NULL,
                event_digest TEXT NOT NULL
            );
            CREATE TABLE idempotency_keys (
                key_kind TEXT NOT NULL,
                subject TEXT NOT NULL,
                version TEXT NOT NULL,
                payload_digest TEXT NOT NULL,
                receipt_id TEXT NOT NULL,
                PRIMARY KEY (key_kind, subject, version)
            );
            CREATE TABLE receipts (
                receipt_id TEXT PRIMARY KEY,
                receipt_json TEXT NOT NULL
            );
            CREATE TABLE history_migrations (
                migration_id TEXT PRIMARY KEY,
                package_ref TEXT NOT NULL,
                package_digest TEXT NOT NULL,
                old_usage_json TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                component_id TEXT,
                conflict_json TEXT NOT NULL,
                disposition TEXT NOT NULL,
                event_digest TEXT NOT NULL,
                new_snapshot_ref TEXT NOT NULL
            );
            """
        )
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO meta(key,value) VALUES('schema_version',?)", (SCHEMA,))
        conn.execute("INSERT INTO meta(key,value) VALUES('head_digest',?)", (_GENESIS,))
        state = self._state_digest(conn, _GENESIS)
        conn.execute("INSERT INTO meta(key,value) VALUES('state_digest',?)", (state,))
        conn.commit()

    def _meta(self, conn: sqlite3.Connection) -> dict[str, str]:
        return {row["key"]: row["value"] for row in _table_rows(conn, "SELECT key,value FROM meta")}

    def _state_payload(self, conn: sqlite3.Connection) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "components": _table_rows(conn, "SELECT component_id,created_seq FROM components ORDER BY component_id"),
            "anchors": _table_rows(
                conn, "SELECT component_id,kind,ref,language,evidence_ref,snapshot_ref,version "
                      "FROM anchors ORDER BY kind,ref"),
            "tasks": _table_rows(
                conn, "SELECT run_id,root_task_id,component_id,language,evidence_ref,version,row_ref "
                      "FROM tasks ORDER BY run_id,root_task_id"),
            "edges": _table_rows(
                conn, "SELECT edge_id,component_id,kind,from_ref,to_ref,evidence_ref,version,created_seq "
                      "FROM edges ORDER BY edge_id"),
            "usages": _table_rows(
                conn, "SELECT usage_id,component_id,split,purpose,policy_version,evidence_ref,run_id,"
                      "root_task_id,family_ref,usage_class,event_digest FROM usages ORDER BY usage_id"),
            "conflicts": _table_rows(
                conn, "SELECT conflict_id,kind,reason_code,detail,event_digest,payload "
                      "FROM conflicts ORDER BY conflict_id"),
            "component_conflicts": _table_rows(
                conn, "SELECT conflict_id,component_id FROM component_conflicts ORDER BY conflict_id,component_id"),
            "registrations": _table_rows(
                conn, "SELECT receipt_id,kind,subject,component_id,event_digest,payload "
                      "FROM registrations ORDER BY receipt_id"),
            "registration_meta": _table_rows(
                conn, "SELECT kind,subject,version,component_id,usage_class,rights_status,"
                      "license_status,permission_status,contamination_status,authority_ref,"
                      "provenance_class,snapshot_ref,metadata_json,rows_json,evidence_ref,event_digest "
                      "FROM registration_meta ORDER BY kind,subject,version"),
            "split_assignments": _table_rows(
                conn, "SELECT component_id,group_id,split,policy_version,seed,assignment_method,"
                      "hash_rank,assigned_seq,locked,event_digest FROM split_assignments ORDER BY component_id"),
            "group_aliases": _table_rows(
                conn, "SELECT group_id,component_id,event_digest FROM group_aliases ORDER BY group_id"),
            "idempotency_keys": _table_rows(
                conn, "SELECT key_kind,subject,version,payload_digest,receipt_id "
                      "FROM idempotency_keys ORDER BY key_kind,subject,version"),
            "history_migrations": _table_rows(
                conn, "SELECT migration_id,package_ref,package_digest,old_usage_json,evidence_json,"
                      "component_id,conflict_json,disposition,event_digest,new_snapshot_ref "
                      "FROM history_migrations ORDER BY migration_id"),
        }

    def _state_digest(self, conn: sqlite3.Connection, head: str | None = None) -> str:
        if head is None:
            head = self._meta(conn)["head_digest"]
        return digest([SCHEMA, head, self._state_payload(conn)])

    def _event_receipt(self, event: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "schema": SCHEMA, "receipt_id": event["event_id"], "event_id": event["event_id"],
            "seq": event["seq"], "event_type": event["event_type"],
            "outcome": event["outcome"], "prev_digest": event["prev_digest"],
            "event_digest": event["digest"], "head_digest": event["digest"],
        }

    def _verify_conn(self, conn: sqlite3.Connection) -> dict[str, Any]:
        meta = self._meta(conn)
        if meta.get("schema_version") != SCHEMA:
            raise LineageRegistryError("lineage_registry_schema_mismatch")
        events = _table_rows(conn, "SELECT seq,event_id,event_type,outcome,payload,prev_digest,digest FROM events ORDER BY seq")
        event_by_id: dict[str, dict] = {}
        prev = _GENESIS
        for index, event in enumerate(events, start=1):
            if event["seq"] != index:
                raise LineageRegistryError("lineage_registry_integrity_error", "event sequence gap")
            core = {
                "seq": event["seq"], "event_type": event["event_type"],
                "outcome": event["outcome"], "payload": event["payload"],
            }
            expected = digest([SCHEMA, core, prev])
            if event["prev_digest"] != prev or event["digest"] != expected:
                raise LineageRegistryError("lineage_registry_integrity_error", f"event digest mismatch at {event['seq']}")
            if event["event_id"] != "lineage-event:" + expected:
                raise LineageRegistryError("lineage_registry_integrity_error", f"event id mismatch at {event['seq']}")
            event_by_id[event["event_id"]] = event
            prev = expected
        if meta.get("head_digest") != prev:
            raise LineageRegistryError("lineage_registry_integrity_error", "head digest mismatch")
        expected_state = self._state_digest(conn, prev)
        if meta.get("state_digest") != expected_state:
            raise LineageRegistryError("lineage_registry_integrity_error", "state digest mismatch")
        component_ids = {row["component_id"] for row in _table_rows(conn, "SELECT component_id FROM components")}
        for table, column in (("anchors", "component_id"), ("tasks", "component_id"),
                              ("edges", "component_id"), ("usages", "component_id"),
                              ("registration_meta", "component_id"),
                              ("split_assignments", "component_id"), ("group_aliases", "component_id")):
            for row in _table_rows(conn, f"SELECT {column} AS component_id FROM {table}"):
                value = row["component_id"]
                if table == "registration_meta" and not value:
                    continue
                if value and value not in component_ids:
                    raise LineageRegistryError("lineage_registry_integrity_error", f"orphan {table}")
        for row in _table_rows(conn, "SELECT receipt_id,event_digest FROM registrations"):
            event = event_by_id.get(row["receipt_id"])
            if event is None or event["digest"] != row["event_digest"]:
                raise LineageRegistryError("lineage_registry_integrity_error", "registration event mismatch")
        for row in _table_rows(conn, "SELECT usage_id,event_digest FROM usages"):
            if "lineage-event:" + row["event_digest"] not in event_by_id:
                raise LineageRegistryError("lineage_registry_integrity_error", "usage event mismatch")
        for row in _table_rows(conn, "SELECT conflict_id,event_digest FROM conflicts"):
            if "lineage-event:" + row["event_digest"] not in event_by_id:
                raise LineageRegistryError("lineage_registry_integrity_error", "conflict event mismatch")
        for row in _table_rows(conn, "SELECT receipt_id,receipt_json FROM receipts"):
            try:
                receipt = parse(row["receipt_json"])
            except Exception as exc:
                raise LineageRegistryError("lineage_registry_integrity_error", "receipt json corrupt") from exc
            if receipt.get("receipt_id") != row["receipt_id"] or receipt.get("event_id") not in event_by_id:
                raise LineageRegistryError("lineage_registry_integrity_error", "receipt event missing")
        for row in _table_rows(conn, "SELECT receipt_id FROM idempotency_keys"):
            if row["receipt_id"] not in event_by_id:
                raise LineageRegistryError("lineage_registry_integrity_error", "idempotency receipt missing")
        for row in _table_rows(conn, "SELECT component_id,split FROM split_assignments"):
            if row["component_id"] not in component_ids or row["split"] not in SPLITS:
                raise LineageRegistryError("lineage_registry_integrity_error", "split assignment corrupt")
        return {"meta": meta, "events": events, "head_digest": prev, "state_digest": expected_state}

    def _append_event(self, conn: sqlite3.Connection, event_type: str, outcome: str,
                      payload: Mapping[str, Any]) -> dict[str, Any]:
        meta = self._meta(conn)
        prev = meta["head_digest"]
        row = conn.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()
        seq = int(row[0]) + 1
        body = canonical(payload)
        core = {"seq": seq, "event_type": event_type, "outcome": outcome, "payload": body}
        event_digest = digest([SCHEMA, core, prev])
        event_id = "lineage-event:" + event_digest
        conn.execute(
            "INSERT INTO events(seq,event_id,event_type,outcome,payload,prev_digest,digest) VALUES(?,?,?,?,?,?,?)",
            (seq, event_id, event_type, outcome, body, prev, event_digest),
        )
        conn.execute("UPDATE meta SET value=? WHERE key='head_digest'", (event_digest,))
        return {
            "schema": SCHEMA, "receipt_id": event_id, "event_id": event_id,
            "seq": seq, "event_type": event_type, "outcome": outcome,
            "prev_digest": prev, "event_digest": event_digest,
            "head_digest": event_digest,
        }

    def _store_receipt(self, conn: sqlite3.Connection, receipt: Mapping[str, Any]) -> None:
        conn.execute("INSERT OR REPLACE INTO receipts(receipt_id,receipt_json) VALUES(?,?)",
                     (receipt["receipt_id"], canonical(dict(receipt))))

    def _store_idempotency(self, conn: sqlite3.Connection, key_kind: str, subject: str,
                           version: str, payload_digest: str, receipt_id: str) -> None:
        conn.execute(
            "INSERT INTO idempotency_keys(key_kind,subject,version,payload_digest,receipt_id) "
            "VALUES(?,?,?,?,?)",
            (key_kind, subject, version, payload_digest, receipt_id),
        )

    def _find_idempotency(self, conn: sqlite3.Connection, key_kind: str, subject: str,
                          version: str, payload_digest: str) -> tuple[str | None, dict[str, Any] | None]:
        row = conn.execute(
            "SELECT payload_digest,receipt_id FROM idempotency_keys "
            "WHERE key_kind=? AND subject=? AND version=?",
            (key_kind, subject, version),
        ).fetchone()
        if row is None:
            return None, None
        if row["payload_digest"] != payload_digest:
            return "conflict", {"existing_receipt_id": row["receipt_id"],
                                "existing_payload_digest": row["payload_digest"]}
        receipt_row = conn.execute(
            "SELECT receipt_json FROM receipts WHERE receipt_id=?", (row["receipt_id"],)
        ).fetchone()
        if receipt_row is not None:
            return "match", parse(receipt_row["receipt_json"])
        event = conn.execute(
            "SELECT seq,event_id,event_type,outcome,payload,prev_digest,digest FROM events WHERE event_id=?",
            (row["receipt_id"],),
        ).fetchone()
        return "match", self._event_receipt(dict(event)) if event else None

    def _record_rejection(self, conn: sqlite3.Connection, *, conflict_kind: str,
                          reason_code: str, detail: str, payload: Mapping[str, Any],
                          subject: str, component_ids: Sequence[str] = ()) -> dict[str, Any]:
        event = self._append_event(conn, conflict_kind, "rejected", payload)
        conflict_id = "lineage-conflict:" + event["event_digest"]
        conn.execute(
            "INSERT INTO conflicts(conflict_id,kind,reason_code,detail,event_digest,payload) VALUES(?,?,?,?,?,?)",
            (conflict_id, conflict_kind, reason_code, detail, event["event_digest"],
             canonical(dict(payload))),
        )
        for component_id in sorted({item for item in component_ids if item}):
            conn.execute(
                "INSERT OR IGNORE INTO component_conflicts(conflict_id,component_id) VALUES(?,?)",
                (conflict_id, component_id),
            )
        conn.execute(
            "INSERT INTO registrations(receipt_id,kind,subject,component_id,event_digest,payload) "
            "VALUES(?,?,?,?,?,?)",
            (event["receipt_id"], conflict_kind, subject, "", event["event_digest"],
             canonical({"rejected": True, "reason_code": reason_code, "detail": detail, **payload})),
        )
        state_digest = self._state_digest(conn)
        conn.execute("UPDATE meta SET value=? WHERE key='state_digest'", (state_digest,))
        receipt = dict(event)
        receipt.update(state_digest=state_digest, conflict_id=conflict_id,
                       reason_code=reason_code, detail=detail, rejected=True)
        self._store_receipt(conn, receipt)
        conn.commit()
        return receipt

    def _check_expected_head(self, conn: sqlite3.Connection, expected_head_digest: str | None) -> None:
        if expected_head_digest is None:
            return
        expected = str(expected_head_digest)
        if expected.startswith("lineage-registry:"):
            expected = expected.split(":", 1)[1]
        current = self._meta(conn)["head_digest"]
        if expected != current:
            raise LineageRegistryError("lineage_predecessor_stale",
                                       f"expected predecessor {expected}, current head is {current}")

    def _anchor_component(self, conn: sqlite3.Connection, kind: str, ref: str) -> str | None:
        row = conn.execute(
            "SELECT component_id FROM anchors WHERE kind=? AND ref=?", (kind, ref)
        ).fetchone()
        return row["component_id"] if row else None

    def _task_component(self, conn: sqlite3.Connection, run_id: str, root_task_id: str) -> str | None:
        row = conn.execute(
            "SELECT component_id FROM tasks WHERE run_id=? AND root_task_id=?",
            (run_id, root_task_id),
        ).fetchone()
        return row["component_id"] if row else None

    def _task_component_by_root(self, conn: sqlite3.Connection, root_task_id: str) -> str | None:
        rows = _table_rows(conn, "SELECT DISTINCT component_id FROM tasks WHERE root_task_id=?",
                           (root_task_id,))
        values = sorted({row["component_id"] for row in rows if row["component_id"]})
        return values[0] if len(values) == 1 else None

    def _component_splits(self, conn: sqlite3.Connection, component_id: str) -> set[str]:
        rows = _table_rows(
            conn, "SELECT DISTINCT split FROM usages WHERE component_id=? AND split<>''", (component_id,)
        )
        return {row["split"] for row in rows if row["split"] in SPLITS}

    def _component_assigned_split(self, conn: sqlite3.Connection, component_id: str) -> str | None:
        row = conn.execute(
            "SELECT split FROM split_assignments WHERE component_id=?", (component_id,)
        ).fetchone()
        return row["split"] if row else None

    def _component_locked_splits(self, conn: sqlite3.Connection, component_id: str) -> set[str]:
        values = self._component_splits(conn, component_id)
        assigned = self._component_assigned_split(conn, component_id)
        if assigned in SPLITS:
            values.add(assigned)
        return values

    def _component_anchors(self, conn: sqlite3.Connection, component_id: str) -> list[dict]:
        return _table_rows(
            conn,
            "SELECT kind,ref,language,evidence_ref,snapshot_ref,version FROM anchors "
            "WHERE component_id=? ORDER BY kind,ref", (component_id,),
        )

    def _component_edges(self, conn: sqlite3.Connection, component_id: str) -> list[dict]:
        return _table_rows(
            conn,
            "SELECT edge_id,kind,from_ref,to_ref,evidence_ref,version FROM edges "
            "WHERE component_id=? ORDER BY edge_id", (component_id,),
        )

    def _component_conflicts(self, conn: sqlite3.Connection, component_id: str) -> list[dict]:
        rows = _table_rows(
            conn,
            "SELECT c.conflict_id,c.kind,c.reason_code,c.detail,c.event_digest,c.payload "
            "FROM component_conflicts cc JOIN conflicts c ON c.conflict_id=cc.conflict_id "
            "WHERE cc.component_id=? ORDER BY c.conflict_id", (component_id,),
        )
        for row in rows:
            row["payload"] = _json_object(row.get("payload"))
        return rows

    def _evaluate_rights(self, meta: Mapping[str, Any] | None, *, strict: bool) -> tuple[bool, str | None]:
        if meta is None:
            return (False, "missing_source_rights") if strict else (True, "legacy_internal_default")
        usage_class = str(meta.get("usage_class") or "internal")
        rights_status = meta.get("rights_status")
        license_status = meta.get("license_status")
        permission_status = meta.get("permission_status")
        contamination_status = meta.get("contamination_status")
        explicit = any(value is not None for value in
                       (rights_status, license_status, permission_status, contamination_status))
        if strict and not explicit:
            return False, "source_rights_unverified"
        if explicit:
            if rights_status is not None and not _status_is_clear(rights_status):
                return False, "source_rights_unverified"
            if license_status is not None and not _status_is_clear(license_status):
                return False, "source_license_unverified"
            if permission_status is not None and not _status_is_clear(permission_status):
                return False, "source_permission_unverified"
            if contamination_status is not None and not _status_is_clear(contamination_status):
                return False, "source_contamination_unverified"
            rights_pair = (_status_is_clear(rights_status)
                           or (_status_is_clear(license_status) and _status_is_clear(permission_status)))
            if not rights_pair:
                return False, "source_rights_unverified"
            if not _status_is_clear(contamination_status):
                return False, "source_contamination_unverified"
            return True, None
        if strict:
            return False, "source_rights_unverified"
        return (True, "legacy_internal_default") if usage_class == "internal" else (False, "source_rights_unverified")

    def _component_registration_meta(self, conn: sqlite3.Connection, component_id: str) -> list[dict]:
        rows = _table_rows(
            conn,
            "SELECT kind,subject,version,component_id,usage_class,rights_status,license_status,"
            "permission_status,contamination_status,authority_ref,provenance_class,snapshot_ref,"
            "metadata_json,rows_json,evidence_ref,event_digest FROM registration_meta "
            "WHERE component_id=? ORDER BY kind,subject,version", (component_id,),
        )
        for row in rows:
            row["metadata"] = _json_object(row.get("metadata_json"))
            row["rows"] = _json_object(row.get("rows_json"))
        return rows

    def _component_policy_state(self, conn: sqlite3.Connection, component_id: str) -> dict[str, Any]:
        metas = self._component_registration_meta(conn, component_id)
        classes = ["internal"]
        rights_ok = True
        rights_reasons: list[str] = []
        contamination_ok = True
        provenance_classes: set[str] = set()
        authority_refs: set[str] = set()
        evidence_refs: set[str] = set()
        for meta in metas:
            cls = str(meta.get("usage_class") or "internal")
            if cls not in USAGE_CLASSES:
                cls = "unknown"
            classes.append(cls)
            if meta.get("authority_ref"):
                authority_refs.add(str(meta["authority_ref"]))
            if meta.get("provenance_class"):
                provenance_classes.add(str(meta["provenance_class"]))
            if meta.get("evidence_ref"):
                evidence_refs.add(str(meta["evidence_ref"]))
            ok, reason = self._evaluate_rights(meta, strict=cls != "internal")
            if not ok:
                rights_ok = False
                if reason:
                    rights_reasons.append(reason)
            if meta.get("contamination_status") is not None and not _status_is_clear(
                    meta.get("contamination_status")):
                contamination_ok = False
                rights_reasons.append("source_contamination_unverified")
            rows = meta.get("rows")
            if isinstance(rows, list):
                for row in rows:
                    if not isinstance(row, Mapping) or not row.get("row_ref") or not row.get("evidence_ref"):
                        rights_ok = False
                        rights_reasons.append("row_rights_or_contamination_unverified")
                        continue
                    row_meta = dict(row)
                    row_meta.setdefault("usage_class", cls)
                    ok, reason = self._evaluate_rights(row_meta, strict=True)
                    if not ok:
                        rights_ok = False
                        rights_reasons.append("row_" + (reason or "rights_unverified"))
                    if row.get("contamination_status") is not None and not _status_is_clear(
                            row.get("contamination_status")):
                        contamination_ok = False
                        rights_reasons.append("row_contamination_unverified")
                    if row.get("evidence_ref"):
                        evidence_refs.add(str(row["evidence_ref"]))
        if any(cls == "quarantine" for cls in classes):
            rights_ok = False
            rights_reasons.append("source_quarantined")
        if not contamination_ok:
            rights_ok = False
        return {
            "usage_class": _strictest_usage_class(classes),
            "rights_verified": rights_ok,
            "contamination_clear": contamination_ok and rights_ok,
            "rights_reasons": sorted(set(rights_reasons)),
            "provenance_classes": sorted(provenance_classes),
            "controlled_standin": bool(provenance_classes & _CONTROLLED_PROVENANCE),
            "authority_refs": sorted(authority_refs),
            "rights_evidence_refs": sorted(evidence_refs),
        }

    def _component_basis(self, conn: sqlite3.Connection, component_id: str,
                         *, head: str | None = None,
                         state_digest: str | None = None) -> dict[str, Any]:
        anchors = self._component_anchors(conn, component_id)
        tasks = _table_rows(
            conn, "SELECT run_id,root_task_id,language,evidence_ref,version,row_ref FROM tasks "
                  "WHERE component_id=? ORDER BY run_id,root_task_id", (component_id,))
        edges = self._component_edges(conn, component_id)
        languages = sorted({item["language"] for item in [*anchors, *tasks] if item.get("language")})
        lineage_edges = [
            {"kind": item["kind"], "from_ref": item["from_ref"], "to_ref": item["to_ref"],
             "evidence_ref": item["evidence_ref"]}
            for item in edges
        ]
        evidence_refs = {str(item["evidence_ref"]) for item in [*anchors, *tasks, *edges]
                         if item.get("evidence_ref")}
        policy_state = self._component_policy_state(conn, component_id)
        evidence_refs.update(policy_state["rights_evidence_refs"])
        splits = self._component_splits(conn, component_id)
        conflicts = self._component_conflicts(conn, component_id)
        has_lineage_anchor = any(
            item["kind"] in ("source_item", "family", "task_origin", "reserved_set")
            for item in anchors
        ) or bool(lineage_edges)
        structural_complete = bool(
            has_lineage_anchor and (anchors or lineage_edges)
            and all(isinstance(item.get("evidence_ref"), str) and item["evidence_ref"]
                    for item in [*anchors, *tasks, *edges])
        )
        rights_verified = bool(policy_state["rights_verified"])
        basis_complete = structural_complete and rights_verified and not conflicts
        reason_codes: list[str] = list(policy_state["rights_reasons"])
        if not structural_complete:
            reason_codes.append("lineage_history_unverified")
        if conflicts:
            reason_codes.append("lineage_component_conflict")
            reason_codes.extend(str(item.get("reason_code")) for item in conflicts)
        if policy_state["usage_class"] in ("quarantine", "unknown"):
            reason_codes.append("usage_class_" + policy_state["usage_class"])
        if policy_state["controlled_standin"]:
            reason_codes.append("controlled_standin_not_formal_internal")
        if len(splits) > 1:
            reason_codes.append("lineage_split_conflict")
        reason_codes = sorted(set(item for item in reason_codes if item))
        basis = {
            "basis_version": GROUP_BASIS_VERSION,
            "component_id": component_id,
            "anchors": [
                {key: item[key] for key in ("kind", "ref", "language", "evidence_ref",
                                            "snapshot_ref", "version")
                 if item.get(key) is not None}
                for item in anchors
            ],
            "lineage_edges": lineage_edges,
            "basis_complete": basis_complete,
            "languages": languages,
        }
        if reason_codes:
            basis["reason_codes"] = reason_codes
        basis["group_id"] = group_id_from_basis(basis)
        if len(splits) == 1:
            basis["split"] = next(iter(splits))
        else:
            basis.pop("split", None)
        if conflicts:
            status = "conflict"
        elif not basis_complete or policy_state["usage_class"] in ("quarantine", "unknown"):
            status = "unverified"
        else:
            status = "verified"
        effective_internal = bool(
            status == "verified" and policy_state["usage_class"] == "internal"
            and policy_state["rights_verified"] and not policy_state["controlled_standin"]
            and structural_complete
        )
        lineage_refs = set(evidence_refs)
        if state_digest:
            lineage_refs.add("lineage-registry:" + state_digest)
        regs = _table_rows(
            conn, "SELECT receipt_id,event_digest FROM registrations WHERE component_id=? "
                  "ORDER BY receipt_id", (component_id,))
        usages = _table_rows(
            conn, "SELECT usage_id,evidence_ref,event_digest FROM usages WHERE component_id=? ORDER BY usage_id",
            (component_id,))
        lineage_refs.update("lineage-event:" + row["event_digest"] for row in [*regs, *usages])
        lineage_refs.update(str(row["evidence_ref"]) for row in usages if row.get("evidence_ref"))
        return {
            "component_id": component_id, "group_id": basis["group_id"],
            "group_basis": basis, "basis_complete": basis_complete,
            "structural_complete": structural_complete,
            "rights_verified": rights_verified,
            "contamination_status": "clear" if policy_state["contamination_clear"] else "unverified",
            "usage_class": policy_state["usage_class"],
            "provenance_classes": policy_state["provenance_classes"],
            "controlled_standin": policy_state["controlled_standin"],
            "effective_internal_group": effective_internal,
            "status": status, "quarantined": status != "verified",
            "reason_codes": reason_codes,
            "conflict_ids": sorted(item["conflict_id"] for item in conflicts),
            "split": basis.get("split"),
            "assigned_split": self._component_assigned_split(conn, component_id),
            "history": sorted(splits), "lineage_refs": sorted(lineage_refs),
            "registered": True,
        }

    def _component_for_group(self, conn: sqlite3.Connection, group_id: str) -> str | None:
        if not isinstance(group_id, str):
            return None
        if group_id.startswith("rd10-group:"):
            alias = conn.execute(
                "SELECT component_id FROM group_aliases WHERE group_id=?", (group_id,)
            ).fetchone()
            if alias:
                return alias["component_id"]
            for row in _table_rows(conn, "SELECT component_id FROM components ORDER BY component_id"):
                if self._component_basis(conn, row["component_id"])["group_id"] == group_id:
                    return row["component_id"]
        return None

    def _candidate_components(self, conn: sqlite3.Connection, *, run_id: str | None,
                              root_task_id: str | None, source_ref: str | None,
                              family_ref: str | None, component_ref: str | None,
                              reserved_ref: str | None = None) -> list[str]:
        found: list[str] = []
        if component_ref:
            row = conn.execute(
                "SELECT component_id FROM components WHERE component_id=?", (component_ref,)
            ).fetchone()
            if row:
                found.append(row["component_id"])
            else:
                by_group = self._component_for_group(conn, component_ref)
                found.append(by_group if by_group else component_ref)
        if run_id and root_task_id:
            value = self._task_component(conn, run_id, root_task_id)
            if value:
                found.append(value)
        if root_task_id:
            value = self._anchor_component(conn, "same_root", root_task_id)
            if value:
                found.append(value)
            value = self._task_component_by_root(conn, root_task_id)
            if value:
                found.append(value)
        if source_ref:
            value = self._anchor_component(conn, "source_item", source_ref)
            if value:
                found.append(value)
        if family_ref:
            value = self._anchor_component(conn, "family", family_ref)
            if value:
                found.append(value)
        if reserved_ref:
            value = self._anchor_component(conn, "reserved_set", reserved_ref)
            if value:
                found.append(value)
        return sorted(set(found))

    def _provisional_group_id(self, conn: sqlite3.Connection, component_ids: Sequence[str],
                              *, extra_anchors: Sequence[Mapping[str, Any]] = (),
                              extra_edges: Sequence[Mapping[str, Any]] = ()) -> str:
        anchors: list[Mapping[str, Any]] = list(extra_anchors)
        edges: list[Mapping[str, Any]] = list(extra_edges)
        for component_id in sorted(set(component_ids)):
            if conn.execute("SELECT 1 FROM components WHERE component_id=?", (component_id,)).fetchone():
                member = self._component_basis(conn, component_id)["group_basis"]
                anchors.extend(member.get("anchors") or [])
                edges.extend(member.get("lineage_edges") or [])
        return group_id_from_basis({
            "basis_version": GROUP_BASIS_VERSION, "component_id": None,
            "anchors": anchors, "lineage_edges": edges,
            "basis_complete": True, "languages": [],
        })

    def _merge_conflict_payload(self, conn: sqlite3.Connection, component_ids: Sequence[str],
                                *, trigger_edge_ref: str | None = None,
                                extra_anchors: Sequence[Mapping[str, Any]] = (),
                                extra_edges: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
        former = []
        all_splits: list[str] = []
        historical_refs: set[str] = set()
        for component_id in sorted(set(component_ids)):
            if not conn.execute("SELECT 1 FROM components WHERE component_id=?", (component_id,)).fetchone():
                continue
            basis = self._component_basis(conn, component_id)
            splits = self._component_locked_splits(conn, component_id)
            all_splits.extend(splits)
            historical_refs.update(basis.get("lineage_refs") or [])
            former.append({
                "component_id": component_id, "group_id": basis["group_id"],
                "split": _strictest_split(splits) or basis.get("split"),
                "usage_class": basis.get("usage_class"),
            })
        merged_group = self._provisional_group_id(
            conn, [item["component_id"] for item in former],
            extra_anchors=extra_anchors, extra_edges=extra_edges,
        )
        return {
            "merged_group_id": merged_group, "former_groups": former,
            "trigger_edge_ref": trigger_edge_ref or "lineage_anchor",
            "proposed_split": _strictest_split(all_splits) or "test",
            "historical_use_refs": sorted(historical_refs),
            "policy_version": SPLIT_POLICY_VERSION,
        }

    def _merge_or_reuse(self, conn: sqlite3.Connection, candidates: list[str],
                        new_anchors: list[tuple[str, str, str | None, str]],
                        *, trigger_edge_ref: str | None = None,
                        extra_edges: Sequence[Mapping[str, Any]] = ()) -> tuple[str, list[str]]:
        existing = [item for item in candidates if conn.execute(
            "SELECT 1 FROM components WHERE component_id=?", (item,)).fetchone()]
        new_ids = [item for item in candidates if item not in existing]
        if len(existing) > 1:
            splits = set().union(*(self._component_locked_splits(conn, item) for item in existing))
            if len(splits) > 1:
                error = LineageConflictError(
                    "lineage_split_conflict", "component merge would cross splits",
                )
                error._conflict_payload = self._merge_conflict_payload(
                    conn, existing, trigger_edge_ref=trigger_edge_ref,
                    extra_anchors=[{"kind": kind, "ref": ref, "evidence_ref": ev}
                                   for kind, ref, _lang, ev in new_anchors],
                    extra_edges=extra_edges,
                )
                error._conflict_components = list(existing)
                raise error
            target = sorted(existing)[0]
            for old in existing[1:]:
                self._reassign_component(conn, old, target)
        elif existing:
            target = existing[0]
        elif new_ids:
            target = sorted(new_ids)[0]
        else:
            anchor_keys = sorted((kind, ref) for kind, ref, _language, _evidence in new_anchors)
            target = "lineage-component:" + digest(["minari-lineage-component/1", anchor_keys])
        if not conn.execute("SELECT 1 FROM components WHERE component_id=?", (target,)).fetchone():
            seq = int(conn.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]) + 1
            conn.execute("INSERT INTO components(component_id,created_seq) VALUES(?,?)", (target, seq))
        return target, existing

    def _reassign_component(self, conn: sqlite3.Connection, old: str, new: str) -> None:
        if old == new:
            return
        old_basis = self._component_basis(conn, old)
        old_group_id = old_basis["group_id"]
        old_assignment = conn.execute(
            "SELECT * FROM split_assignments WHERE component_id=?", (old,)
        ).fetchone()
        new_assignment = conn.execute(
            "SELECT * FROM split_assignments WHERE component_id=?", (new,)
        ).fetchone()
        if old_assignment and new_assignment and old_assignment["split"] != new_assignment["split"]:
            raise LineageConflictError("lineage_split_conflict",
                                       "component merge would cross assigned splits")
        conn.execute("UPDATE anchors SET component_id=? WHERE component_id=?", (new, old))
        conn.execute("UPDATE tasks SET component_id=? WHERE component_id=?", (new, old))
        conn.execute("UPDATE edges SET component_id=? WHERE component_id=?", (new, old))
        conn.execute("UPDATE usages SET component_id=? WHERE component_id=?", (new, old))
        conn.execute("UPDATE registration_meta SET component_id=? WHERE component_id=?", (new, old))
        conn.execute("UPDATE group_aliases SET component_id=? WHERE component_id=?", (new, old))
        conn.execute("UPDATE component_conflicts SET component_id=? WHERE component_id=?", (new, old))
        conn.execute("INSERT OR IGNORE INTO group_aliases(group_id,component_id,event_digest) VALUES(?,?,?)",
                     (old_group_id, new, "merged"))
        if old_assignment:
            if new_assignment:
                conn.execute("DELETE FROM split_assignments WHERE component_id=?", (old,))
            else:
                conn.execute("UPDATE split_assignments SET component_id=? WHERE component_id=?", (new, old))
        conn.execute("DELETE FROM components WHERE component_id=?", (old,))

    def _register_meta(self, conn: sqlite3.Connection, *, kind: str, subject: str, version: str,
                       component_id: str, usage_class: str, rights_status: str | None,
                       license_status: str | None, permission_status: str | None,
                       contamination_status: str | None, authority_ref: str | None,
                       provenance_class: str | None, snapshot_ref: str | None,
                       metadata: Mapping[str, Any] | None, rows: Sequence[Mapping[str, Any]] | None,
                       evidence_ref: str, event_digest: str) -> None:
        conn.execute(
            "INSERT OR REPLACE INTO registration_meta("
            "kind,subject,version,component_id,usage_class,rights_status,license_status,"
            "permission_status,contamination_status,authority_ref,provenance_class,snapshot_ref,"
            "metadata_json,rows_json,evidence_ref,event_digest) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (kind, subject, version, component_id, usage_class, rights_status, license_status,
             permission_status, contamination_status, authority_ref, provenance_class,
             snapshot_ref, canonical(dict(metadata or {})), canonical(list(rows or [])),
             evidence_ref, event_digest),
        )

    def _register_anchor(self, *, kind: str, ref: str, evidence_ref: str,
                         language: str | None, component_ref: str | None,
                         run_id: str | None, root_task_id: str | None,
                         version: str = "1", snapshot_ref: str | None = None,
                         usage_class: str = "internal",
                         rights_status: str | None = None,
                         license_status: str | None = None,
                         permission_status: str | None = None,
                         contamination_status: str | None = None,
                         authority_ref: str | None = None,
                         provenance_class: str | None = None,
                         metadata: Mapping[str, Any] | None = None,
                         rows: Sequence[Mapping[str, Any]] | None = None,
                         purpose: str | None = None,
                         expected_head_digest: str | None = None) -> dict[str, Any]:
        if not isinstance(ref, str) or not ref:
            raise ValueError("lineage anchor ref must be a non-empty string")
        if not isinstance(evidence_ref, str) or not evidence_ref:
            raise ValueError("lineage registration requires a non-empty evidence_ref")
        if _is_review_clue_evidence(evidence_ref):
            raise ValueError("review_clue_is_not_source_evidence")
        if kind not in ANCHOR_KINDS:
            raise ValueError("invalid lineage anchor kind")
        if usage_class not in USAGE_CLASSES:
            raise ValueError("invalid usage_class")
        if not isinstance(version, str) or not version:
            raise ValueError("lineage version must be non-empty")
        payload_base = {
            "kind": "anchor", "anchor_kind": kind, "ref": ref,
            "source_ref": ref if kind == "source_item" else None,
            "family_ref": ref if kind == "family" else None,
            "reserved_set_ref": ref if kind == "reserved_set" else None,
            "language": language, "evidence_ref": evidence_ref,
            "snapshot_ref": snapshot_ref, "version": version,
            "usage_class": usage_class, "purpose": purpose or "registration",
            "rights_status": rights_status, "license_status": license_status,
            "permission_status": permission_status,
            "contamination_status": contamination_status,
            "authority_ref": authority_ref, "provenance_class": provenance_class,
            "metadata": dict(metadata or {}), "rows": [dict(item) for item in (rows or [])],
            "component_ref": component_ref,
        }
        payload_digest = digest(payload_base)
        key_kind = "anchor:" + kind
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._verify_conn(conn)
            status, result = self._find_idempotency(conn, key_kind, ref, version, payload_digest)
            if status == "match" and result is not None:
                conn.rollback()
                return result
            if status == "conflict":
                candidates = self._candidate_components(
                    conn, run_id=run_id, root_task_id=root_task_id,
                    source_ref=ref if kind == "source_item" else None,
                    family_ref=ref if kind == "family" else None,
                    component_ref=component_ref,
                    reserved_ref=ref if kind == "reserved_set" else None,
                )
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_registration_conflict",
                    reason_code="lineage_idempotency_conflict",
                    detail="same registration key with different payload",
                    payload={"kind": "anchor", "anchor_kind": kind, "ref": ref,
                             "version": version, "payload_digest": payload_digest,
                             "existing": result},
                    subject=f"{kind}:{ref}",
                )
                raise LineageConflictError("lineage_idempotency_conflict",
                                           "same registration key with different payload",
                                           receipt=receipt)
            try:
                self._check_expected_head(conn, expected_head_digest)
            except LineageRegistryError as error:
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_predecessor_rejected",
                    reason_code=error.reason_code, detail=error.detail,
                    payload={**payload_base, "expected_head_digest": expected_head_digest},
                    subject=f"{kind}:{ref}",
                )
                raise LineageConflictError(error.reason_code, error.detail, receipt=receipt) from error
            candidates = self._candidate_components(
                conn, run_id=run_id, root_task_id=root_task_id,
                source_ref=ref if kind == "source_item" else None,
                family_ref=ref if kind == "family" else None,
                component_ref=component_ref,
                reserved_ref=ref if kind == "reserved_set" else None,
            )
            new_anchor = (kind, ref, language, evidence_ref)
            pre_group_ids = {
                cid: self._component_basis(conn, cid)["group_id"]
                for cid in candidates
                if conn.execute("SELECT 1 FROM components WHERE component_id=?", (cid,)).fetchone()
            }
            try:
                component_id, _before = self._merge_or_reuse(
                    conn, candidates, [new_anchor], trigger_edge_ref=evidence_ref,
                )
            except LineageConflictError as error:
                conflict_payload = getattr(error, "_conflict_payload", payload_base)
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_anchor_conflict",
                    reason_code=error.reason_code, detail=error.detail,
                    payload=conflict_payload, subject=f"{kind}:{ref}",
                    component_ids=getattr(error, "_conflict_components", candidates),
                )
                raise LineageConflictError(error.reason_code, error.detail, receipt=receipt) from error
            existing = conn.execute(
                "SELECT component_id FROM anchors WHERE kind=? AND ref=?", (kind, ref)
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO anchors(component_id,kind,ref,language,evidence_ref,snapshot_ref,version) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (component_id, kind, ref, language, evidence_ref, snapshot_ref, version),
                )
            else:
                conn.execute(
                    "UPDATE anchors SET component_id=?, language=COALESCE(?,language), "
                    "evidence_ref=?, snapshot_ref=COALESCE(?,snapshot_ref), version=? "
                    "WHERE kind=? AND ref=?",
                    (component_id, language, evidence_ref, snapshot_ref, version, kind, ref),
                )
            predecessor_head = self._meta(conn)["head_digest"]
            payload = {**payload_base, "component_id": component_id,
                       "predecessor_digest": predecessor_head}
            event = self._append_event(conn, "anchor_registered", "committed", payload)
            self._register_meta(
                conn, kind=kind, subject=ref, version=version, component_id=component_id,
                usage_class=usage_class, rights_status=rights_status,
                license_status=license_status, permission_status=permission_status,
                contamination_status=contamination_status, authority_ref=authority_ref,
                provenance_class=provenance_class, snapshot_ref=snapshot_ref,
                metadata=metadata, rows=rows, evidence_ref=evidence_ref,
                event_digest=event["event_digest"],
            )
            conn.execute(
                "INSERT INTO registrations(receipt_id,kind,subject,component_id,event_digest,payload) "
                "VALUES(?,?,?,?,?,?)",
                (event["receipt_id"], "anchor", f"{kind}:{ref}", component_id,
                 event["event_digest"], canonical(payload)),
            )
            basis = self._component_basis(conn, component_id, head=event["event_digest"])
            conn.execute(
                "INSERT OR REPLACE INTO group_aliases(group_id,component_id,event_digest) VALUES(?,?,?)",
                (basis["group_id"], component_id, event["event_digest"]),
            )
            for old_group_id in pre_group_ids.values():
                conn.execute(
                    "INSERT OR REPLACE INTO group_aliases(group_id,component_id,event_digest) VALUES(?,?,?)",
                    (old_group_id, component_id, event["event_digest"]),
                )
            self._store_idempotency(conn, key_kind, ref, version, payload_digest,
                                    event["receipt_id"])
            state_digest = self._state_digest(conn)
            basis = self._component_basis(
                conn, component_id, head=event["event_digest"], state_digest=state_digest,
            )
            conn.execute("UPDATE meta SET value=? WHERE key='state_digest'", (state_digest,))
            receipt = dict(event)
            receipt.update(
                state_digest=state_digest, component_id=component_id,
                group_id=basis["group_id"], group_basis=basis["group_basis"],
                split=basis["split"], history=basis["history"],
                usage_class=basis["usage_class"], status=basis["status"],
                reason_codes=basis["reason_codes"], lineage_refs=basis["lineage_refs"],
                registry_snapshot_ref="lineage-registry:" + state_digest,
            )
            self._store_receipt(conn, receipt)
            conn.commit()
            return receipt
        finally:
            conn.close()

    def register_source(self, source_ref: str, *, snapshot_ref: str | None = None,
                        language: str | None = None, evidence_ref: str,
                        component_ref: str | None = None,
                        version: str = "1", usage_class: str = "internal",
                        rights_status: str | None = None,
                        license_status: str | None = None,
                        permission_status: str | None = None,
                        contamination_status: str | None = None,
                        authority_ref: str | None = None,
                        provenance_class: str | None = None,
                        metadata: Mapping[str, Any] | None = None,
                        rows: Sequence[Mapping[str, Any]] | None = None,
                        purpose: str | None = None,
                        expected_head_digest: str | None = None) -> dict[str, Any]:
        receipt = self._register_anchor(
            kind="source_item", ref=source_ref, evidence_ref=evidence_ref,
            language=language, component_ref=component_ref,
            run_id=None, root_task_id=None, version=version,
            snapshot_ref=snapshot_ref, usage_class=usage_class,
            rights_status=rights_status, license_status=license_status,
            permission_status=permission_status,
            contamination_status=contamination_status,
            authority_ref=authority_ref, provenance_class=provenance_class,
            metadata=metadata, rows=rows, purpose=purpose,
            expected_head_digest=expected_head_digest,
        )
        if snapshot_ref:
            receipt["snapshot_ref"] = snapshot_ref
        return receipt

    def register_family(self, family_ref: str, *, language: str | None = None,
                        evidence_ref: str, component_ref: str | None = None,
                        version: str = "1", usage_class: str = "internal",
                        rights_status: str | None = None,
                        license_status: str | None = None,
                        permission_status: str | None = None,
                        contamination_status: str | None = None,
                        authority_ref: str | None = None,
                        provenance_class: str | None = None,
                        metadata: Mapping[str, Any] | None = None,
                        rows: Sequence[Mapping[str, Any]] | None = None,
                        purpose: str | None = None,
                        expected_head_digest: str | None = None) -> dict[str, Any]:
        return self._register_anchor(
            kind="family", ref=family_ref, evidence_ref=evidence_ref,
            language=language, component_ref=component_ref,
            run_id=None, root_task_id=None, version=version,
            snapshot_ref=None, usage_class=usage_class,
            rights_status=rights_status, license_status=license_status,
            permission_status=permission_status,
            contamination_status=contamination_status,
            authority_ref=authority_ref, provenance_class=provenance_class,
            metadata=metadata, rows=rows, purpose=purpose,
            expected_head_digest=expected_head_digest,
        )

    def register_reserved_set(self, reserved_set_ref: str, *, evidence_ref: str,
                              language: str | None = None,
                              component_ref: str | None = None,
                              version: str = "1",
                              usage_class: str = "reserved",
                              rights_status: str | None = None,
                              license_status: str | None = None,
                              permission_status: str | None = None,
                              contamination_status: str | None = None,
                              authority_ref: str | None = None,
                              provenance_class: str | None = None,
                              metadata: Mapping[str, Any] | None = None,
                              rows: Sequence[Mapping[str, Any]] | None = None,
                              purpose: str | None = None,
                              expected_head_digest: str | None = None) -> dict[str, Any]:
        return self._register_anchor(
            kind="reserved_set", ref=reserved_set_ref, evidence_ref=evidence_ref,
            language=language, component_ref=component_ref,
            run_id=None, root_task_id=None, version=version,
            snapshot_ref=None, usage_class=usage_class,
            rights_status=rights_status, license_status=license_status,
            permission_status=permission_status,
            contamination_status=contamination_status,
            authority_ref=authority_ref, provenance_class=provenance_class,
            metadata=metadata, rows=rows, purpose=purpose,
            expected_head_digest=expected_head_digest,
        )

    def _apply_task_extra_edges(self, receipt: Mapping[str, Any],
                                extra_edges: Sequence[Mapping[str, Any]], *,
                                run_id: str, root_task_id: str,
                                evidence_ref: str, version: str) -> dict[str, Any]:
        if not extra_edges:
            return dict(receipt)
        for edge in extra_edges:
            if not isinstance(edge, Mapping):
                raise ValueError("extra_edges entries must be mappings")
            self.register_edge(
                str(edge.get("kind") or ""), str(edge.get("from_ref") or ""),
                str(edge.get("to_ref") or ""),
                evidence_ref=str(edge.get("evidence_ref") or evidence_ref),
                version=str(edge.get("version") or version),
            )
        refreshed = self.resolve_group(run_id=run_id, root_task_id=root_task_id)
        updated = dict(receipt)
        updated.update(
            component_id=refreshed.get("component_id"),
            group_id=refreshed.get("group_id"),
            group_basis=refreshed.get("group_basis"),
            split=refreshed.get("split"), history=refreshed.get("history"),
            usage_class=refreshed.get("usage_class"), status=refreshed.get("status"),
            reason_codes=refreshed.get("reason_codes"),
            lineage_refs=refreshed.get("lineage_refs"),
            registry_snapshot_ref=refreshed.get("registry_snapshot_ref"),
            state_digest=refreshed.get("registry_state_digest"),
            head_digest=refreshed.get("head_digest"),
        )
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._verify_conn(conn)
            self._store_receipt(conn, updated)
            conn.commit()
        finally:
            conn.close()
        return updated

    def register_task(self, root_task_id: str, *, run_id: str, source_ref: str | None = None,
                      family_ref: str | None = None, component_ref: str | None = None,
                      language: str | None = None, evidence_ref: str,
                      extra_edges: Sequence[Mapping[str, Any]] = (),
                      reserved_ref: str | None = None,
                      row_ref: str | None = None,
                      version: str = "1", usage_class: str = "internal",
                      rights_status: str | None = None,
                      license_status: str | None = None,
                      permission_status: str | None = None,
                      contamination_status: str | None = None,
                      authority_ref: str | None = None,
                      provenance_class: str | None = None,
                      metadata: Mapping[str, Any] | None = None,
                      purpose: str | None = None,
                      expected_head_digest: str | None = None) -> dict[str, Any]:
        if not isinstance(root_task_id, str) or not root_task_id:
            raise ValueError("root_task_id must be non-empty")
        if not isinstance(run_id, str) or not run_id:
            raise ValueError("run_id must be non-empty")
        if not isinstance(evidence_ref, str) or not evidence_ref:
            raise ValueError("lineage registration requires a non-empty evidence_ref")
        if _is_review_clue_evidence(evidence_ref):
            raise ValueError("review_clue_is_not_source_evidence")
        if usage_class not in USAGE_CLASSES:
            raise ValueError("invalid usage_class")
        if not isinstance(version, str) or not version:
            raise ValueError("lineage version must be non-empty")
        subject = f"{run_id}:{root_task_id}"
        payload_base = {
            "kind": "task", "run_id": run_id, "root_task_id": root_task_id,
            "source_ref": source_ref, "family_ref": family_ref,
            "reserved_ref": reserved_ref, "row_ref": row_ref,
            "component_ref": component_ref, "language": language,
            "evidence_ref": evidence_ref, "version": version,
            "usage_class": usage_class, "purpose": purpose or "registration",
            "rights_status": rights_status, "license_status": license_status,
            "permission_status": permission_status,
            "contamination_status": contamination_status,
            "authority_ref": authority_ref, "provenance_class": provenance_class,
            "metadata": dict(metadata or {}),
            "extra_edges": [dict(item) for item in extra_edges],
        }
        payload_digest = digest(payload_base)
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._verify_conn(conn)
            status, result = self._find_idempotency(conn, "task", subject, version, payload_digest)
            if status == "match" and result is not None:
                conn.rollback()
                return self._apply_task_extra_edges(
                    result, extra_edges, run_id=run_id, root_task_id=root_task_id,
                    evidence_ref=evidence_ref, version=version,
                )
            if status == "conflict":
                candidates = self._candidate_components(
                    conn, run_id=run_id, root_task_id=root_task_id,
                    source_ref=source_ref, family_ref=family_ref,
                    component_ref=component_ref, reserved_ref=reserved_ref,
                )
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_task_conflict",
                    reason_code="lineage_idempotency_conflict",
                    detail="same task registration key with different payload",
                    payload={**payload_base, "payload_digest": payload_digest,
                             "existing": result},
                    subject=f"task:{subject}",
                )
                raise LineageConflictError("lineage_idempotency_conflict",
                                           "same task registration key with different payload",
                                           receipt=receipt)
            try:
                self._check_expected_head(conn, expected_head_digest)
            except LineageRegistryError as error:
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_predecessor_rejected",
                    reason_code=error.reason_code, detail=error.detail,
                    payload={**payload_base, "expected_head_digest": expected_head_digest},
                    subject=f"task:{subject}",
                )
                raise LineageConflictError(error.reason_code, error.detail, receipt=receipt) from error
            new_anchors: list[tuple[str, str, str | None, str]] = [
                ("same_root", root_task_id, language, evidence_ref),
            ]
            if source_ref is not None:
                new_anchors.append(("source_item", source_ref, language, evidence_ref))
            if family_ref is not None:
                new_anchors.append(("family", family_ref, language, evidence_ref))
            if reserved_ref is not None:
                new_anchors.append(("reserved_set", reserved_ref, language, evidence_ref))
            candidates = self._candidate_components(
                conn, run_id=run_id, root_task_id=root_task_id,
                source_ref=source_ref, family_ref=family_ref,
                component_ref=component_ref, reserved_ref=reserved_ref,
            )
            pre_group_ids = {
                cid: self._component_basis(conn, cid)["group_id"]
                for cid in candidates
                if conn.execute("SELECT 1 FROM components WHERE component_id=?", (cid,)).fetchone()
            }
            try:
                component_id, _before = self._merge_or_reuse(
                    conn, candidates, new_anchors, trigger_edge_ref=evidence_ref,
                )
            except LineageConflictError as error:
                conflict_payload = getattr(error, "_conflict_payload", payload_base)
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_task_conflict",
                    reason_code=error.reason_code, detail=error.detail,
                    payload=conflict_payload, subject=f"task:{subject}",
                    component_ids=getattr(error, "_conflict_components", candidates),
                )
                raise LineageConflictError(error.reason_code, error.detail, receipt=receipt) from error
            for kind, ref, lang, evidence in new_anchors:
                existing = conn.execute(
                    "SELECT component_id FROM anchors WHERE kind=? AND ref=?", (kind, ref)
                ).fetchone()
                if existing is None:
                    conn.execute(
                        "INSERT INTO anchors(component_id,kind,ref,language,evidence_ref,snapshot_ref,version) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (component_id, kind, ref, lang, evidence, None, version),
                    )
                else:
                    conn.execute(
                        "UPDATE anchors SET component_id=?, language=COALESCE(?,language), "
                        "evidence_ref=?, version=? WHERE kind=? AND ref=?",
                        (component_id, lang, evidence, version, kind, ref),
                    )
            existing_task = conn.execute(
                "SELECT component_id,language,evidence_ref FROM tasks WHERE run_id=? AND root_task_id=?",
                (run_id, root_task_id),
            ).fetchone()
            if existing_task is None:
                conn.execute(
                    "INSERT INTO tasks(run_id,root_task_id,component_id,language,evidence_ref,version,row_ref) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (run_id, root_task_id, component_id, language, evidence_ref, version, row_ref),
                )
            else:
                conn.execute(
                    "UPDATE tasks SET component_id=?, language=COALESCE(?,language), "
                    "evidence_ref=?, version=?, row_ref=COALESCE(?,row_ref) "
                    "WHERE run_id=? AND root_task_id=?",
                    (component_id, language, evidence_ref, version, row_ref, run_id, root_task_id),
                )
            predecessor_head = self._meta(conn)["head_digest"]
            payload = {**payload_base, "component_id": component_id,
                       "predecessor_digest": predecessor_head}
            event = self._append_event(conn, "task_registered", "committed", payload)
            self._register_meta(
                conn, kind="task", subject=subject, version=version,
                component_id=component_id, usage_class=usage_class,
                rights_status=rights_status, license_status=license_status,
                permission_status=permission_status,
                contamination_status=contamination_status, authority_ref=authority_ref,
                provenance_class=provenance_class, snapshot_ref=None, metadata=metadata,
                rows=None, evidence_ref=evidence_ref, event_digest=event["event_digest"],
            )
            conn.execute(
                "INSERT INTO registrations(receipt_id,kind,subject,component_id,event_digest,payload) "
                "VALUES(?,?,?,?,?,?)",
                (event["receipt_id"], "task", f"task:{subject}", component_id,
                 event["event_digest"], canonical(payload)),
            )
            basis = self._component_basis(conn, component_id, head=event["event_digest"])
            conn.execute(
                "INSERT OR REPLACE INTO group_aliases(group_id,component_id,event_digest) VALUES(?,?,?)",
                (basis["group_id"], component_id, event["event_digest"]),
            )
            for old_group_id in pre_group_ids.values():
                conn.execute(
                    "INSERT OR REPLACE INTO group_aliases(group_id,component_id,event_digest) VALUES(?,?,?)",
                    (old_group_id, component_id, event["event_digest"]),
                )
            self._store_idempotency(conn, "task", subject, version, payload_digest,
                                    event["receipt_id"])
            state_digest = self._state_digest(conn)
            basis = self._component_basis(
                conn, component_id, head=event["event_digest"], state_digest=state_digest,
            )
            conn.execute("UPDATE meta SET value=? WHERE key='state_digest'", (state_digest,))
            receipt = dict(event)
            receipt.update(
                state_digest=state_digest, component_id=component_id,
                group_id=basis["group_id"], group_basis=basis["group_basis"],
                split=basis["split"], history=basis["history"],
                usage_class=basis["usage_class"], status=basis["status"],
                reason_codes=basis["reason_codes"], lineage_refs=basis["lineage_refs"],
                registry_snapshot_ref="lineage-registry:" + state_digest,
            )
            self._store_receipt(conn, receipt)
            conn.commit()
        finally:
            conn.close()
        return self._apply_task_extra_edges(
            receipt, extra_edges, run_id=run_id, root_task_id=root_task_id,
            evidence_ref=evidence_ref, version=version,
        )

    def _endpoint_component(self, conn: sqlite3.Connection, ref: str) -> str | None:
        if not isinstance(ref, str) or not ref:
            return None
        if ":" in ref:
            prefix, value = ref.split(":", 1)
            if prefix in ("same_root", "source_item", "family", "reserved_set", "task_origin"):
                found = self._anchor_component(conn, prefix, value)
                if found:
                    return found
        rows = _table_rows(conn, "SELECT DISTINCT component_id FROM anchors WHERE ref=?", (ref,))
        values = sorted({row["component_id"] for row in rows if row["component_id"]})
        if len(values) == 1:
            return values[0]
        if len(values) > 1:
            return None
        root = self._anchor_component(conn, "same_root", ref)
        if root:
            return root
        return self._task_component_by_root(conn, ref)

    def _normalize_edge(self, kind: str, from_ref: str, to_ref: str,
                        evidence_ref: str, version: str) -> dict[str, Any]:
        if kind not in EDGE_KINDS:
            raise ValueError("invalid lineage edge kind")
        for name, value in (("from_ref", from_ref), ("to_ref", to_ref),
                            ("evidence_ref", evidence_ref), ("version", version)):
            if not isinstance(value, str) or not value:
                raise ValueError(f"lineage edge {name} must be non-empty")
        if _is_review_clue_evidence(evidence_ref):
            raise ValueError("review_clue_is_not_source_evidence")
        return {"kind": kind, "from_ref": from_ref, "to_ref": to_ref,
                "evidence_ref": evidence_ref, "version": version}

    def register_edge(self, kind: str, from_ref: str, to_ref: str, *,
                      evidence_ref: str, version: str = "1",
                      expected_head_digest: str | None = None) -> dict[str, Any]:
        edge = self._normalize_edge(kind, from_ref, to_ref, evidence_ref, version)
        subject = f"{kind}:{from_ref}->{to_ref}"
        payload_digest = digest({"kind": "edge", **edge})
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._verify_conn(conn)
            status, result = self._find_idempotency(conn, "lineage_edge", subject, version,
                                                    payload_digest)
            if status == "match" and result is not None:
                conn.rollback()
                return result
            left_component = self._endpoint_component(conn, from_ref)
            right_component = self._endpoint_component(conn, to_ref)
            components = sorted({item for item in (left_component, right_component) if item})
            if status == "conflict" or not left_component or not right_component:
                reason = ("lineage_idempotency_conflict" if status == "conflict"
                          else "lineage_edge_endpoint_unverified")
                detail = ("same lineage edge key with different payload" if status == "conflict"
                          else "lineage edge endpoints must resolve to trusted registered components")
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_edge_rejected",
                    reason_code=reason, detail=detail,
                    payload={"kind": "edge", **edge, "payload_digest": payload_digest,
                             "left_component": left_component,
                             "right_component": right_component},
                    subject=subject,
                )
                raise LineageConflictError(reason, detail, receipt=receipt)
            try:
                self._check_expected_head(conn, expected_head_digest)
            except LineageRegistryError as error:
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_predecessor_rejected",
                    reason_code=error.reason_code, detail=error.detail,
                    payload={"kind": "edge", **edge, "expected_head_digest": expected_head_digest},
                    subject=subject,
                )
                raise LineageConflictError(error.reason_code, error.detail, receipt=receipt) from error
            pre_group_ids = {
                cid: self._component_basis(conn, cid)["group_id"]
                for cid in components
            }
            try:
                component_id, _before = self._merge_or_reuse(
                    conn, components, [], trigger_edge_ref=evidence_ref,
                    extra_edges=[edge],
                )
            except LineageConflictError as error:
                conflict_payload = getattr(
                    error, "_conflict_payload",
                    self._merge_conflict_payload(conn, components,
                                                 trigger_edge_ref=evidence_ref,
                                                 extra_edges=[edge]),
                )
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_edge_conflict",
                    reason_code=error.reason_code, detail=error.detail,
                    payload=conflict_payload, subject=subject,
                    component_ids=getattr(error, "_conflict_components", components),
                )
                raise LineageConflictError(error.reason_code, error.detail, receipt=receipt) from error
            edge_id = "lineage-edge:" + digest(["minari-lineage-edge/1", edge])
            seq = int(conn.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]) + 1
            conn.execute(
                "INSERT OR IGNORE INTO edges(edge_id,component_id,kind,from_ref,to_ref,evidence_ref,version,created_seq) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (edge_id, component_id, kind, from_ref, to_ref, evidence_ref, version, seq),
            )
            predecessor_head = self._meta(conn)["head_digest"]
            payload = {"kind": "edge", **edge, "edge_id": edge_id,
                       "component_id": component_id, "predecessor_digest": predecessor_head}
            event = self._append_event(conn, "lineage_edge_registered", "committed", payload)
            conn.execute(
                "INSERT INTO registrations(receipt_id,kind,subject,component_id,event_digest,payload) "
                "VALUES(?,?,?,?,?,?)",
                (event["receipt_id"], "lineage_edge", subject, component_id,
                 event["event_digest"], canonical(payload)),
            )
            basis = self._component_basis(conn, component_id, head=event["event_digest"])
            conn.execute(
                "INSERT OR REPLACE INTO group_aliases(group_id,component_id,event_digest) VALUES(?,?,?)",
                (basis["group_id"], component_id, event["event_digest"]),
            )
            for old_group_id in pre_group_ids.values():
                conn.execute(
                    "INSERT OR REPLACE INTO group_aliases(group_id,component_id,event_digest) VALUES(?,?,?)",
                    (old_group_id, component_id, event["event_digest"]),
                )
            conn.execute("UPDATE split_assignments SET group_id=? WHERE component_id=?",
                         (basis["group_id"], component_id))
            self._store_idempotency(conn, "lineage_edge", subject, version, payload_digest,
                                    event["receipt_id"])
            state_digest = self._state_digest(conn)
            basis = self._component_basis(
                conn, component_id, head=event["event_digest"], state_digest=state_digest,
            )
            conn.execute("UPDATE meta SET value=? WHERE key='state_digest'", (state_digest,))
            receipt = dict(event)
            receipt.update(
                state_digest=state_digest, component_id=component_id, edge_id=edge_id,
                group_id=basis["group_id"], group_basis=basis["group_basis"],
                split=basis["split"], history=basis["history"],
                usage_class=basis["usage_class"], status=basis["status"],
                reason_codes=basis["reason_codes"], lineage_refs=basis["lineage_refs"],
                registry_snapshot_ref="lineage-registry:" + state_digest,
            )
            self._store_receipt(conn, receipt)
            conn.commit()
            return receipt
        finally:
            conn.close()

    def _lock_history_split(self, conn: sqlite3.Connection, component_id: str,
                            group_id: str, split: str, event_digest: str,
                            policy_version: str) -> None:
        row = conn.execute(
            "SELECT split FROM split_assignments WHERE component_id=?", (component_id,)
        ).fetchone()
        seq = int(conn.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0])
        if row is None:
            conn.execute(
                "INSERT INTO split_assignments(component_id,group_id,split,policy_version,seed,"
                "assignment_method,hash_rank,assigned_seq,locked,event_digest) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (component_id, group_id, split, policy_version, SPLIT_SEED,
                 ASSIGNMENT_METHOD, digest([SPLIT_SEED, group_id]), seq, 1, event_digest),
            )
        else:
            conn.execute(
                "UPDATE split_assignments SET locked=1, group_id=?, event_digest=? "
                "WHERE component_id=? AND split=?",
                (group_id, event_digest, component_id, split),
            )
        conn.execute("INSERT OR IGNORE INTO group_aliases(group_id,component_id,event_digest) VALUES(?,?,?)",
                     (group_id, component_id, event_digest))

    def record_usage(self, *, evidence_ref: str, split: str | None = None,
                     purpose: str = "training_view",
                     policy_version: str = SPLIT_POLICY_VERSION,
                     component_ref: str | None = None,
                     component_id: str | None = None,
                     root_task_id: str | None = None, run_id: str | None = None,
                     source_ref: str | None = None, family_ref: str | None = None,
                     reserved_ref: str | None = None,
                     usage_class: str | None = None,
                     expected_head_digest: str | None = None) -> dict[str, Any]:
        if component_ref is None:
            component_ref = component_id
        if split is not None and split not in SPLITS:
            raise ValueError("split must be train, validation or test")
        if not isinstance(evidence_ref, str) or not evidence_ref:
            raise ValueError("usage registration requires a non-empty evidence_ref")
        if not isinstance(purpose, str) or not purpose:
            raise ValueError("usage purpose must be non-empty")
        if not isinstance(policy_version, str) or not policy_version:
            raise ValueError("usage policy_version must be non-empty")
        if usage_class is not None and usage_class not in USAGE_CLASSES:
            raise ValueError("invalid usage_class")
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._verify_conn(conn)
            candidates = self._candidate_components(
                conn, run_id=run_id, root_task_id=root_task_id,
                source_ref=source_ref, family_ref=family_ref,
                component_ref=component_ref, reserved_ref=reserved_ref,
            )
            existing_components = [item for item in candidates if conn.execute(
                "SELECT 1 FROM components WHERE component_id=?", (item,)).fetchone()]
            base_payload = {"split": split, "purpose": purpose, "policy_version": policy_version,
                            "evidence_ref": evidence_ref, "component_ref": component_ref,
                            "root_task_id": root_task_id, "run_id": run_id,
                            "source_ref": source_ref, "family_ref": family_ref,
                            "reserved_ref": reserved_ref, "usage_class": usage_class}
            if len(existing_components) != 1:
                if len(existing_components) > 1:
                    all_splits = set().union(
                        *(self._component_locked_splits(conn, item) for item in existing_components)
                    )
                    reason = ("lineage_split_conflict" if len(all_splits) > 1
                              else "lineage_history_unverified")
                    detail = "lineage anchors resolve to multiple components"
                    payload = (self._merge_conflict_payload(conn, existing_components,
                                                             trigger_edge_ref=evidence_ref)
                               if len(all_splits) > 1 else base_payload)
                    receipt = self._record_rejection(
                        conn, conflict_kind="lineage_usage_rejected", reason_code=reason,
                        detail=detail, payload=payload,
                        subject=f"usage:{component_ref or root_task_id or family_ref or source_ref or 'unknown'}:{split}",
                        component_ids=existing_components,
                    )
                    raise LineageConflictError(reason, detail, receipt=receipt)
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_usage_rejected",
                    reason_code="lineage_history_unverified",
                    detail="component is not registered", payload=base_payload,
                    subject=f"usage:{component_ref or root_task_id or family_ref or source_ref or 'unknown'}:{split}",
                )
                raise LineageConflictError("lineage_history_unverified",
                                           "component is not registered", receipt=receipt)
            component_id = existing_components[0]
            basis = self._component_basis(conn, component_id)
            if basis["status"] == "conflict":
                payload = {**base_payload, "component_id": component_id,
                           "conflict_ids": basis["conflict_ids"]}
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_usage_rejected",
                    reason_code="lineage_component_conflict",
                    detail="component is locked by an unresolved lineage conflict",
                    payload=payload, subject=f"usage:{component_id}:{split}",
                )
                raise LineageConflictError("lineage_component_conflict",
                                           "component is locked by an unresolved conflict",
                                           receipt=receipt)
            component_class = str(basis["usage_class"])
            if usage_class is not None and _class_rank(usage_class) < _class_rank(component_class):
                payload = {**base_payload, "component_id": component_id,
                           "component_usage_class": component_class}
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_usage_class_conflict",
                    reason_code="lineage_usage_class_conflict",
                    detail=f"component usage_class {component_class} cannot be upgraded to {usage_class}",
                    payload=payload, subject=f"usage:{component_id}:{split}",
                )
                raise LineageConflictError("lineage_usage_class_conflict",
                                           "usage_class cannot be relaxed", receipt=receipt)
            effective_class = usage_class or component_class
            if not basis["rights_verified"] and effective_class == "internal":
                payload = {**base_payload, "component_id": component_id,
                           "reason_codes": basis["reason_codes"]}
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_usage_rejected",
                    reason_code="source_rights_or_contamination_unverified",
                    detail="rights/contamination evidence is unverified",
                    payload=payload, subject=f"usage:{component_id}:{split}",
                )
                raise LineageConflictError("source_rights_or_contamination_unverified",
                                           "rights/contamination evidence is unverified",
                                           receipt=receipt)
            if effective_class == "internal":
                if split is None:
                    raise ValueError("internal usage requires a split")
                if not basis["basis_complete"]:
                    payload = {**base_payload, "component_id": component_id,
                               "reason_codes": basis["reason_codes"]}
                    receipt = self._record_rejection(
                        conn, conflict_kind="lineage_usage_rejected",
                        reason_code="lineage_history_unverified",
                        detail="component lineage basis is incomplete",
                        payload=payload, subject=f"usage:{component_id}:{split}",
                    )
                    raise LineageConflictError("lineage_history_unverified",
                                               "component lineage basis is incomplete",
                                               receipt=receipt)
                if basis["controlled_standin"] and split == "train":
                    payload = {**base_payload, "component_id": component_id,
                               "provenance_classes": basis["provenance_classes"]}
                    receipt = self._record_rejection(
                        conn, conflict_kind="lineage_usage_rejected",
                        reason_code="controlled_standin_training_prohibited",
                        detail="controlled stand-ins cannot enter train usage",
                        payload=payload, subject=f"usage:{component_id}:{split}",
                    )
                    raise LineageConflictError("controlled_standin_training_prohibited",
                                               "controlled stand-in cannot be train",
                                               receipt=receipt)
            elif effective_class == "benchmark_only":
                if split in ("train", "validation"):
                    reason = ("benchmark_only_training_prohibited" if split == "train"
                              else "benchmark_only_internal_eval_prohibited")
                    payload = {**base_payload, "component_id": component_id}
                    receipt = self._record_rejection(
                        conn, conflict_kind="lineage_usage_rejected", reason_code=reason,
                        detail="benchmark-only data may only supplement evaluation",
                        payload=payload, subject=f"usage:{component_id}:{split}",
                    )
                    raise LineageConflictError(reason,
                                               "benchmark-only data may not enter train or internal validation",
                                               receipt=receipt)
            elif effective_class == "reserved":
                if split not in (None, "test"):
                    reason = ("reserved_training_prohibited" if split == "train"
                              else "reserved_internal_eval_forbidden")
                    payload = {**base_payload, "component_id": component_id}
                    receipt = self._record_rejection(
                        conn, conflict_kind="lineage_usage_rejected", reason_code=reason,
                        detail="reserved data is limited to separate reserved evaluation",
                        payload=payload, subject=f"usage:{component_id}:{split}",
                    )
                    raise LineageConflictError(reason,
                                               "reserved data cannot enter train",
                                               receipt=receipt)
            else:
                if split == "train":
                    reason = ("quarantine_training_prohibited" if effective_class == "quarantine"
                              else "unknown_usage_training_prohibited")
                    payload = {**base_payload, "component_id": component_id}
                    receipt = self._record_rejection(
                        conn, conflict_kind="lineage_usage_rejected", reason_code=reason,
                        detail="quarantined or unknown data cannot be assigned to train",
                        payload=payload, subject=f"usage:{component_id}:{split}",
                    )
                    raise LineageConflictError(reason,
                                               "quarantined or unknown data cannot be train",
                                               receipt=receipt)
            history = self._component_splits(conn, component_id)
            assigned = self._component_assigned_split(conn, component_id)
            locked = set(history)
            if assigned in SPLITS:
                locked.add(assigned)
            if split in SPLITS and locked and split not in locked:
                kind = ("trained_family_to_test"
                        if "train" in locked and split == "test" else "component_cross_split")
                detail = f"component {component_id} already has locked split usage {sorted(locked)}"
                payload = {**base_payload, "component_id": component_id,
                           "existing_splits": sorted(locked), "usage_class": effective_class}
                receipt = self._record_rejection(
                    conn, conflict_kind=kind, reason_code="lineage_split_conflict",
                    detail=detail, payload=payload, subject=f"usage:{component_id}:{split}",
                    component_ids=[component_id],
                )
                raise LineageConflictError("lineage_split_conflict", detail, receipt=receipt)
            usage_id = "lineage-usage:" + digest([
                SCHEMA, component_id, split or "", purpose, policy_version, evidence_ref,
                run_id, root_task_id, family_ref, effective_class,
            ])
            payload_key = {
                "kind": "usage", "usage_id": usage_id, "component_id": component_id,
                "split": split, "purpose": purpose, "policy_version": policy_version,
                "evidence_ref": evidence_ref, "run_id": run_id, "root_task_id": root_task_id,
                "family_ref": family_ref, "usage_class": effective_class,
            }
            payload_digest = digest(payload_key)
            status, result = self._find_idempotency(conn, "usage", usage_id, "1", payload_digest)
            if status == "match" and result is not None:
                conn.rollback()
                return result
            if status == "conflict":
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_usage_conflict",
                    reason_code="lineage_idempotency_conflict",
                    detail="same usage id with different payload", payload=payload_key,
                    subject=f"usage:{usage_id}", component_ids=[component_id],
                )
                raise LineageConflictError("lineage_idempotency_conflict",
                                           "same usage id with different payload",
                                           receipt=receipt)
            try:
                self._check_expected_head(conn, expected_head_digest)
            except LineageRegistryError as error:
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_predecessor_rejected",
                    reason_code=error.reason_code, detail=error.detail,
                    payload={**payload_key, "expected_head_digest": expected_head_digest},
                    subject=f"usage:{usage_id}", component_ids=[component_id],
                )
                raise LineageConflictError(error.reason_code, error.detail, receipt=receipt) from error
            predecessor_head = self._meta(conn)["head_digest"]
            payload = {
                "usage_id": usage_id, "component_id": component_id, "split": split,
                "purpose": purpose, "policy_version": policy_version,
                "evidence_ref": evidence_ref, "run_id": run_id,
                "root_task_id": root_task_id, "family_ref": family_ref,
                "usage_class": effective_class, "predecessor_digest": predecessor_head,
            }
            event = self._append_event(conn, "usage_recorded", "committed", payload)
            conn.execute(
                "INSERT OR IGNORE INTO usages(usage_id,component_id,split,purpose,policy_version,"
                "evidence_ref,run_id,root_task_id,family_ref,usage_class,event_digest) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (usage_id, component_id, split or "", purpose, policy_version, evidence_ref,
                 run_id, root_task_id, family_ref, effective_class, event["event_digest"]),
            )
            if split in SPLITS:
                self._lock_history_split(conn, component_id, basis["group_id"], split,
                                         event["event_digest"], policy_version)
            conn.execute(
                "INSERT INTO registrations(receipt_id,kind,subject,component_id,event_digest,payload) "
                "VALUES(?,?,?,?,?,?)",
                (event["receipt_id"], "usage", f"usage:{usage_id}", component_id,
                 event["event_digest"], canonical(payload)),
            )
            self._store_idempotency(conn, "usage", usage_id, "1", payload_digest,
                                    event["receipt_id"])
            state_digest = self._state_digest(conn)
            refreshed = self._component_basis(
                conn, component_id, head=event["event_digest"], state_digest=state_digest,
            )
            conn.execute("UPDATE meta SET value=? WHERE key='state_digest'", (state_digest,))
            effective_eval = bool(
                effective_class == "internal" and split in ("validation", "test")
                and refreshed["effective_internal_group"]
            )
            receipt = dict(event)
            receipt.update(
                state_digest=state_digest, usage_id=usage_id, component_id=component_id,
                group_id=refreshed["group_id"], group_basis=refreshed["group_basis"],
                split=split, group_split=split, history=refreshed["history"],
                usage_class=effective_class,
                effective_evaluation_group=effective_eval,
                effective_internal_group=refreshed["effective_internal_group"],
                lineage_refs=refreshed["lineage_refs"],
                registry_snapshot_ref="lineage-registry:" + state_digest,
            )
            self._store_receipt(conn, receipt)
            conn.commit()
            return receipt
        finally:
            conn.close()

    def _allocate_quotas(self, total: int, ratios: Mapping[str, int],
                         min_eval: int) -> dict[str, int]:
        quotas = {split: 0 for split in SPLITS}
        exact = {split: total * int(ratios[split]) / 100.0 for split in SPLITS}
        for split in SPLITS:
            quotas[split] = int(exact[split])
        remaining = total - sum(quotas.values())
        order = sorted(SPLITS, key=lambda split: (-(exact[split] - quotas[split]),
                                                  SPLIT_TIE_ORDER.index(split)))
        for split in order[:remaining]:
            quotas[split] += 1

        def reserve(split: str) -> int:
            if split in ("validation", "test"):
                return min_eval
            if split == "train" and int(ratios["train"]) > 0:
                return 1 if total >= 2 * min_eval + 1 else 0
            return 0

        for split in ("validation", "test"):
            while quotas[split] < min_eval:
                donors = [item for item in SPLITS if item != split and quotas[item] > reserve(item)]
                if not donors:
                    break
                donor = max(donors, key=lambda item: (quotas[item] - reserve(item),
                                                       quotas[item], _SPLIT_RANK[item]))
                quotas[donor] -= 1
                quotas[split] += 1
        return quotas

    def _compute_split_policy(self, conn: sqlite3.Connection,
                              policy_config: Mapping[str, Any] | None = None) -> dict[str, Any]:
        config = normalize_split_policy(policy_config)
        component_rows = _table_rows(conn, "SELECT component_id FROM components ORDER BY component_id")
        components = [self._component_basis(conn, row["component_id"]) for row in component_rows]
        conflict_rows = _table_rows(
            conn, "SELECT conflict_id,kind,reason_code,detail,event_digest,payload "
                  "FROM conflicts ORDER BY conflict_id")
        policy_conflicts = []
        for row in conflict_rows:
            payload = _json_object(row.get("payload"))
            if not isinstance(payload, Mapping):
                continue
            former = payload.get("former_groups")
            if not isinstance(former, list) or len(former) < 2:
                continue
            policy_conflicts.append({
                "merged_group_id": str(payload.get("merged_group_id") or ""),
                "former_groups": [
                    {"group_id": str(item.get("group_id") or ""),
                     "split": (item.get("split") if item.get("split") in SPLITS else "test")}
                    for item in former if isinstance(item, Mapping)
                ],
                "trigger_edge_ref": str(payload.get("trigger_edge_ref") or ""),
                "proposed_split": (payload.get("proposed_split")
                                   if payload.get("proposed_split") in SPLITS else "test"),
                "historical_use_refs": list(payload.get("historical_use_refs") or []),
                "policy_version": str(payload.get("policy_version") or config["policy_version"]),
                "audit_ref": "lineage-conflict:" + row["event_digest"],
            })
        internal = [basis for basis in components
                    if basis["status"] == "verified" and basis["effective_internal_group"]]
        assignments: dict[str, str] = {}
        locked_counts = {split: 0 for split in SPLITS}
        unassigned: list[tuple[str, str, dict]] = []
        for basis in internal:
            locked_splits = set(basis["history"])
            if basis.get("assigned_split") in SPLITS:
                locked_splits.add(basis["assigned_split"])
            if len(locked_splits) > 1:
                continue
            if len(locked_splits) == 1:
                split = next(iter(locked_splits))
                assignments[basis["group_id"]] = split
                locked_counts[split] += 1
            else:
                rank = digest(["minari-split-rank-v1", config["seed"], basis["group_id"]])
                unassigned.append((rank, basis["group_id"], basis))
        unassigned.sort(key=lambda item: (item[0], item[1]))
        total = len(internal)
        minimum = int(config["min_groups_per_eval"])
        quotas = {split: 0 for split in SPLITS}
        status = "complete"
        required_train = 1 if int(config["ratios"]["train"]) > 0 else 0
        if total == 0:
            status = "insufficient_groups"
        elif total < 2 * minimum + required_train:
            locked_eval = locked_counts["validation"] or locked_counts["test"]
            status = ("insufficient_groups" if (locked_eval or policy_conflicts)
                      else "insufficient_groups_train_only")
            quotas["train"] = total
            if status == "insufficient_groups_train_only":
                for _rank, group_id, _basis in unassigned:
                    assignments[group_id] = "train"
        else:
            quotas = self._allocate_quotas(total, config["ratios"], minimum)
            residual = {split: max(0, quotas[split] - locked_counts[split]) for split in SPLITS}
            cursor = 0
            for split in SPLITS:
                for _ in range(residual[split]):
                    if cursor >= len(unassigned):
                        break
                    _rank, group_id, _basis = unassigned[cursor]
                    assignments[group_id] = split
                    cursor += 1
            while cursor < len(unassigned):
                _rank, group_id, _basis = unassigned[cursor]
                split = max(
                    ("train", "validation", "test"),
                    key=lambda item: (
                        quotas[item] - sum(1 for value in assignments.values() if value == item),
                        item,
                    ),
                )
                assignments[group_id] = split
                cursor += 1
            final_counts = {split: sum(1 for value in assignments.values() if value == split)
                            for split in SPLITS}
            if final_counts["validation"] < minimum or final_counts["test"] < minimum:
                status = "insufficient_groups"
            elif required_train and final_counts["train"] < 1:
                status = "insufficient_groups"
        result = {
            "policy_version": config["policy_version"],
            "seed": config["seed"],
            "ratios": {split: int(config["ratios"][split]) for split in SPLITS},
            "min_groups_per_eval": minimum,
            "assignment_method": config["assignment_method"],
            "registry_version": config.get("registry_version", SCHEMA),
            "status": status,
            "conflicts": policy_conflicts,
        }
        result["_assignments"] = assignments
        result["_internal_counts"] = {
            split: sum(1 for value in assignments.values() if value == split) for split in SPLITS
        }
        result["_internal_group_count"] = total
        return result

    def assign_splits(self, policy: Mapping[str, Any] | None = None, *,
                      expected_head_digest: str | None = None) -> dict[str, Any]:
        config = normalize_split_policy(policy)
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            verified = self._verify_conn(conn)
            try:
                self._check_expected_head(conn, expected_head_digest)
            except LineageRegistryError as error:
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_predecessor_rejected",
                    reason_code=error.reason_code, detail=error.detail,
                    payload={"kind": "split_policy", "policy_version": config["policy_version"],
                             "expected_head_digest": expected_head_digest},
                    subject="split_policy:" + config["policy_version"],
                )
                raise LineageConflictError(error.reason_code, error.detail, receipt=receipt) from error
            plan = self._compute_split_policy(conn, config)
            assignments = dict(plan.pop("_assignments"))
            internal_counts = dict(plan.pop("_internal_counts"))
            internal_group_count = plan.pop("_internal_group_count")
            policy_ref = _split_policy_ref(plan)
            new_assignments: dict[str, str] = {}
            if plan["status"] == "complete":
                existing = {row["component_id"] for row in
                            _table_rows(conn, "SELECT component_id FROM split_assignments")}
                component_by_group = {}
                for row in _table_rows(conn, "SELECT component_id FROM components ORDER BY component_id"):
                    basis = self._component_basis(conn, row["component_id"])
                    component_by_group[basis["group_id"]] = row["component_id"]
                for group_id, split in sorted(assignments.items()):
                    component_id = component_by_group.get(group_id)
                    if component_id and component_id not in existing:
                        new_assignments[group_id] = split
            receipt = None
            if new_assignments:
                predecessor_head = self._meta(conn)["head_digest"]
                payload = {
                    "policy_version": config["policy_version"],
                    "seed": config["seed"], "ratios": plan["ratios"],
                    "min_groups_per_eval": plan["min_groups_per_eval"],
                    "assignment_method": config["assignment_method"],
                    "policy_ref": policy_ref, "assignments": new_assignments,
                    "status": plan["status"], "predecessor_digest": predecessor_head,
                }
                event = self._append_event(conn, "split_policy_applied", "committed", payload)
                component_by_group = {}
                for row in _table_rows(conn, "SELECT component_id FROM components ORDER BY component_id"):
                    basis = self._component_basis(conn, row["component_id"])
                    component_by_group[basis["group_id"]] = (row["component_id"], basis)
                for group_id, split in sorted(new_assignments.items()):
                    component_id = component_by_group[group_id][0]
                    conn.execute(
                        "INSERT OR REPLACE INTO split_assignments(component_id,group_id,split,"
                        "policy_version,seed,assignment_method,hash_rank,assigned_seq,locked,event_digest) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (component_id, group_id, split, config["policy_version"], config["seed"],
                         config["assignment_method"],
                         digest(["minari-split-rank-v1", config["seed"], group_id]),
                         event["seq"], 0, event["event_digest"]),
                    )
                    conn.execute("INSERT OR IGNORE INTO group_aliases(group_id,component_id,event_digest) "
                                 "VALUES(?,?,?)", (group_id, component_id, event["event_digest"]))
                conn.execute(
                    "INSERT INTO registrations(receipt_id,kind,subject,component_id,event_digest,payload) "
                    "VALUES(?,?,?,?,?,?)",
                    (event["receipt_id"], "split_policy", policy_ref, "",
                     event["event_digest"], canonical(payload)),
                )
                state_digest = self._state_digest(conn)
                conn.execute("UPDATE meta SET value=? WHERE key='state_digest'", (state_digest,))
                receipt = dict(event)
                receipt.update(state_digest=state_digest, policy_ref=policy_ref,
                               assignments=new_assignments)
                self._store_receipt(conn, receipt)
                conn.commit()
            else:
                conn.rollback()
                state_digest = verified["state_digest"]
            internal_assignments = {}
            supplement_assignments = {}
            for row in _table_rows(conn, "SELECT component_id,group_id,split FROM split_assignments"):
                basis = self._component_basis(conn, row["component_id"])
                target = (internal_assignments if basis.get("effective_internal_group")
                          else supplement_assignments)
                target[row["group_id"]] = row["split"]
            return {
                "schema": SCHEMA, "policy": plan, "policy_ref": policy_ref,
                "status": plan["status"], "assignments": internal_assignments,
                "supplement_assignments": supplement_assignments,
                "planned_assignments": assignments,
                "internal_counts": internal_counts,
                "internal_group_count": internal_group_count,
                "applied": bool(new_assignments), "receipt": receipt,
                "state_digest": state_digest,
                "registry_snapshot_ref": "lineage-registry:" + state_digest,
                "training_eligible": False, "production_enabled": False,
                "formal_export": False,
            }
        finally:
            conn.close()

    def _resolve_read(self, *, run_id: str | None, root_task_id: str | None,
                      source_ref: str | None, family_ref: str | None,
                      component_ref: str | None, language: str | None,
                      reserved_ref: str | None = None) -> dict[str, Any]:
        conn = self._connect()
        try:
            state = self._verify_conn(conn)
            candidates = self._candidate_components(
                conn, run_id=run_id, root_task_id=root_task_id,
                source_ref=source_ref, family_ref=family_ref,
                component_ref=component_ref, reserved_ref=reserved_ref,
            )
            existing = [item for item in candidates if conn.execute(
                "SELECT 1 FROM components WHERE component_id=?", (item,)).fetchone()]
            if len(existing) > 1:
                splits = set().union(*(self._component_locked_splits(conn, item) for item in existing))
                if len(splits) > 1:
                    raise LineageConflictError(
                        "lineage_split_conflict", "anchors resolve to components with different splits")
                raise LineageRegistryError(
                    "lineage_anchor_component_conflict",
                    "anchors resolve to multiple registered components",
                )
            if len(existing) == 1:
                basis = self._component_basis(
                    conn, existing[0], state_digest=state["state_digest"],
                )
                basis["head_digest"] = state["head_digest"]
                basis["state_digest"] = state["state_digest"]
                return basis
            anchors = []
            if source_ref is not None:
                anchors.append({"kind": "source_item", "ref": str(source_ref),
                                "evidence_ref": "unregistered"})
            if family_ref is not None:
                anchors.append({"kind": "family", "ref": str(family_ref),
                                "evidence_ref": "unregistered"})
            if reserved_ref is not None:
                anchors.append({"kind": "reserved_set", "ref": str(reserved_ref),
                                "evidence_ref": "unregistered"})
            if root_task_id is not None:
                anchors.append({"kind": "same_root", "ref": str(root_task_id),
                                "evidence_ref": "unregistered"})
            languages = [language] if isinstance(language, str) and language else []
            basis = {
                "basis_version": GROUP_BASIS_VERSION, "component_id": None,
                "anchors": anchors, "lineage_edges": [],
                "basis_complete": False,
                "reason_codes": ["lineage_history_unverified"],
                "languages": languages,
            }
            basis["group_id"] = group_id_from_basis(basis)
            return {
                "component_id": None, "group_id": basis["group_id"], "group_basis": basis,
                "basis_complete": False, "structural_complete": False,
                "rights_verified": False, "status": "unverified", "quarantined": True,
                "usage_class": "unknown", "history": [], "lineage_refs": [],
                "registered": False, "split": None, "assigned_split": None,
                "effective_internal_group": False,
                "reason_codes": ["lineage_history_unverified"],
                "conflict_ids": [], "registry_state_digest": state["state_digest"],
                "head_digest": state["head_digest"], "state_digest": state["state_digest"],
            }
        finally:
            conn.close()

    def resolve_group(self, *, root_task_id: str | None = None, run_id: str | None = None,
                      source_ref: str | None = None, family_ref: str | None = None,
                      component_ref: str | None = None, language: str | None = None,
                      reserved_ref: str | None = None) -> dict[str, Any]:
        resolved = self._resolve_read(
            run_id=run_id, root_task_id=root_task_id, source_ref=source_ref,
            family_ref=family_ref, component_ref=component_ref, language=language,
            reserved_ref=reserved_ref,
        )
        state_digest = resolved.get("state_digest") or resolved.get("registry_state_digest")
        registry_snapshot_ref = "lineage-registry:" + state_digest
        conn = self._connect()
        try:
            self._verify_conn(conn)
            plan = self._compute_split_policy(conn)
        finally:
            conn.close()
        planned = dict(plan.pop("_assignments"))
        plan.pop("_internal_counts", None)
        plan.pop("_internal_group_count", None)
        policy_ref = _split_policy_ref(plan)
        group_id = resolved.get("group_id")
        group_split = None
        if resolved.get("registered"):
            if len(resolved.get("history") or []) == 1:
                group_split = resolved["history"][0]
            elif resolved.get("assigned_split") in SPLITS:
                group_split = resolved["assigned_split"]
            else:
                group_split = planned.get(group_id)
        resolved["split"] = group_split
        resolved["group_split"] = group_split
        resolved["split_policy"] = plan
        resolved["split_policy_ref"] = policy_ref
        resolved["registry_snapshot_ref"] = registry_snapshot_ref
        resolved["registry_state_digest"] = state_digest
        resolved["registry_version"] = SCHEMA
        basis = resolved.get("group_basis")
        resolved["group_basis_ref"] = ("group-basis:" + digest(basis)
                                       if isinstance(basis, Mapping) else None)
        resolved["b1_lineage"] = self._b1_lineage_from_resolution(resolved)
        if not resolved.get("lineage_refs"):
            resolved["lineage_refs"] = []
        return resolved

    @staticmethod
    def _b1_lineage_from_resolution(resolved: Mapping[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {
            "status": resolved.get("status") or "unverified",
            "usage_class": resolved.get("usage_class") or "unknown",
            "reason_codes": sorted(set(resolved.get("reason_codes") or [])),
        }
        for key in ("registry_snapshot_ref", "component_id", "group_id",
                    "group_basis_ref", "split_policy_ref", "group_split"):
            value = resolved.get(key)
            if value is not None:
                result[key] = value
        return result

    def b1_lineage(self, **kwargs: Any) -> dict[str, Any]:
        return dict(self.resolve_group(**kwargs)["b1_lineage"])

    def source_inheritance(self, **kwargs: Any) -> dict[str, Any]:
        resolved = self.resolve_group(**kwargs)
        basis = resolved.get("group_basis") or {}
        source_refs = sorted({item.get("ref") for item in basis.get("anchors") or []
                              if item.get("kind") == "source_item" and item.get("ref")})
        snapshot_refs = sorted({item.get("snapshot_ref") for item in basis.get("anchors") or []
                                if item.get("snapshot_ref")})
        reserved_refs = sorted({item.get("ref") for item in basis.get("anchors") or []
                                if item.get("kind") == "reserved_set" and item.get("ref")})
        verified = (resolved.get("status") == "verified"
                    and resolved.get("basis_complete") is True)
        return {
            "status": "verified" if verified else "denied_or_unverified",
            "registry_snapshot_ref": resolved.get("registry_snapshot_ref"),
            "component_id": resolved.get("component_id"),
            "group_id": resolved.get("group_id"),
            "group_basis_ref": resolved.get("group_basis_ref"),
            "usage_class": resolved.get("usage_class") or "unknown",
            "reason_codes": sorted(set(resolved.get("reason_codes") or [])),
            "source_refs": source_refs, "source_snapshot_refs": snapshot_refs,
            "reserved_set_refs": reserved_refs,
            "evidence_refs": sorted(set(resolved.get("lineage_refs") or [])),
            "training_prohibited": (not verified
                                    or resolved.get("usage_class") != "internal"),
            "training_eligible": False, "production_enabled": False,
            "formal_export": False,
        }

    def consumption_gate(self, *, scope: str, root_task_id: str | None = None,
                         run_id: str | None = None, source_ref: str | None = None,
                         family_ref: str | None = None, component_ref: str | None = None,
                         reserved_ref: str | None = None, values: Sequence[Any] = (),
                         exclusion_table: Any | None = None,
                         expected_registry_snapshot_ref: str | None = None,
                         authority_ref: str | None = None) -> dict[str, Any]:
        allowed_scopes = ("isolated_preview", "internal_evaluation", "benchmark_evaluation",
                          "reserved_evaluation", "training_retrieval", "formal_training")
        if scope not in allowed_scopes:
            raise ValueError("unknown consumption scope")
        resolved = self.resolve_group(
            root_task_id=root_task_id, run_id=run_id, source_ref=source_ref,
            family_ref=family_ref, component_ref=component_ref, reserved_ref=reserved_ref,
        )
        reasons: set[str] = set()
        for code in resolved.get("reason_codes") or []:
            if code in ("lineage_history_unverified", "lineage_component_conflict",
                        "source_rights_or_contamination_unverified",
                        "source_rights_unverified", "source_license_unverified",
                        "source_permission_unverified",
                        "source_contamination_unverified"):
                reasons.add(code)
        if expected_registry_snapshot_ref is not None and (
                expected_registry_snapshot_ref != resolved.get("registry_snapshot_ref")):
            reasons.add("registry_snapshot_mismatch")
        if not resolved.get("registered"):
            reasons.add("lineage_unregistered")
        if resolved.get("status") != "verified":
            reasons.add("lineage_status_" + str(resolved.get("status") or "unverified"))
        usage_class = str(resolved.get("usage_class") or "unknown")
        group_split = resolved.get("group_split")
        provenance = set(resolved.get("provenance_classes") or [])
        if scope == "formal_training":
            reasons.add("FORMAL_TRAINING_NOT_ADMITTED")
        elif scope == "training_retrieval":
            if usage_class != "internal":
                reasons.add("usage_class_not_internal")
            if group_split != "train":
                reasons.add("group_split_not_train")
            if not resolved.get("effective_internal_group"):
                reasons.add("not_effective_internal_group")
            if provenance & _CONTROLLED_PROVENANCE:
                reasons.add("controlled_standin_training_prohibited")
            from .contamination import ExclusionTable
            table = exclusion_table or ExclusionTable.load()
            gate = table.training_retrieval_gate(
                values=list(values) + [source_ref, family_ref, reserved_ref,
                                       resolved.get("component_id"), resolved.get("group_id")],
                usage_class=usage_class, lineage_status=str(resolved.get("status")),
                provenance_class=",".join(sorted(provenance)) or None,
            )
            if not gate["allowed"]:
                reasons.update(gate["reason_codes"])
        elif scope == "internal_evaluation":
            if usage_class != "internal":
                reasons.add("usage_class_not_internal")
            if group_split not in ("validation", "test"):
                reasons.add("group_split_not_internal_eval")
            if not resolved.get("effective_internal_group"):
                reasons.add("not_effective_internal_group")
            if provenance & _CONTROLLED_PROVENANCE:
                reasons.add("controlled_standin_not_real_internal")
        elif scope == "benchmark_evaluation":
            if usage_class != "benchmark_only":
                reasons.add("usage_class_not_benchmark_only")
            if group_split not in (None, "test"):
                reasons.add("benchmark_group_split_forbidden")
            if provenance & _CONTROLLED_PROVENANCE:
                reasons.add("controlled_standin_not_real_benchmark")
        elif scope == "reserved_evaluation":
            if usage_class != "reserved":
                reasons.add("usage_class_not_reserved")
            if group_split not in (None, "test"):
                reasons.add("reserved_group_split_forbidden")
            if provenance & _CONTROLLED_PROVENANCE:
                reasons.add("controlled_standin_not_real_reserved")
        elif scope == "isolated_preview":
            if usage_class in ("quarantine", "unknown") or resolved.get("status") == "conflict":
                reasons.add("quarantine_not_previewable")
        reason_codes = sorted(item for item in reasons if item)
        return {
            "schema": "minari.lineage-consumption-gate/1", "scope": scope,
            "allowed": not reason_codes, "reason_codes": reason_codes,
            "registry_snapshot_ref": resolved.get("registry_snapshot_ref"),
            "component_id": resolved.get("component_id"),
            "group_id": resolved.get("group_id"),
            "group_basis_ref": resolved.get("group_basis_ref"),
            "split_policy_ref": resolved.get("split_policy_ref"),
            "group_split": group_split, "usage_class": usage_class,
            "authority_ref_observed": authority_ref,
            "authority_does_not_grant_formal_use": True,
            "requires_scope_authority": True,
            "training_eligible": False, "production_enabled": False,
            "formal_export": False,
        }

    def training_retrieval_gate(self, *, root_task_id: str | None = None,
                                run_id: str | None = None,
                                source_ref: str | None = None,
                                family_ref: str | None = None,
                                component_ref: str | None = None,
                                values: Sequence[Any] = (),
                                exclusion_table: Any | None = None) -> dict[str, Any]:
        return self.consumption_gate(
            scope="training_retrieval", root_task_id=root_task_id, run_id=run_id,
            source_ref=source_ref, family_ref=family_ref, component_ref=component_ref,
            values=values, exclusion_table=exclusion_table,
        )

    def near_duplicate_clues(self, records: Sequence[Mapping[str, Any]], *,
                             threshold: float = 0.82,
                             max_clues: int = 1000) -> dict[str, Any]:
        return near_duplicate_clues(records, threshold=threshold, max_clues=max_clues)

    def record_history_migration(self, scan_result: Mapping[str, Any], *,
                                 expected_head_digest: str | None = None) -> dict[str, Any]:
        if not isinstance(scan_result, Mapping):
            raise ValueError("scan_result must be a mapping")
        package_ref = str(scan_result.get("package_ref") or "")
        package_digest = str(scan_result.get("old_package_digest") or "")
        disposition = str(scan_result.get("disposition") or "")
        if not package_ref or not package_digest or not disposition:
            raise ValueError("history migration requires package_ref, old_package_digest and disposition")
        component_value = scan_result.get("component")
        if isinstance(component_value, Mapping):
            component_value = {
                key: component_value.get(key)
                for key in ("component_id", "group_id", "usage_class", "verified")
                if key in component_value
            }
        payload_base = {
            "kind": "history_migration", "package_ref": package_ref,
            "package_digest": package_digest,
            "old_usage": list(scan_result.get("old_usages") or []),
            "evidence": dict(scan_result.get("evidence") or {}),
            "component": component_value,
            "conflict": scan_result.get("conflict"),
            "disposition": disposition,
            "reason_codes": list(scan_result.get("reason_codes") or []),
        }
        payload_digest = digest(payload_base)
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._verify_conn(conn)
            status, result = self._find_idempotency(
                conn, "history_migration", package_ref, package_digest, payload_digest)
            if status == "match" and result is not None:
                conn.rollback()
                return result
            if status == "conflict":
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_history_migration_conflict",
                    reason_code="lineage_idempotency_conflict",
                    detail="same historical package digest with different migration payload",
                    payload={**payload_base, "existing": result},
                    subject=f"history:{package_ref}", component_ids=(),
                )
                raise LineageConflictError("lineage_idempotency_conflict",
                                           "same historical package digest with different payload",
                                           receipt=receipt)
            try:
                self._check_expected_head(conn, expected_head_digest)
            except LineageRegistryError as error:
                receipt = self._record_rejection(
                    conn, conflict_kind="lineage_predecessor_rejected",
                    reason_code=error.reason_code, detail=error.detail,
                    payload={**payload_base, "expected_head_digest": expected_head_digest},
                    subject=f"history:{package_ref}",
                )
                raise LineageConflictError(error.reason_code, error.detail, receipt=receipt) from error
            predecessor_head = self._meta(conn)["head_digest"]
            payload = {**payload_base, "predecessor_digest": predecessor_head}
            event = self._append_event(conn, "legacy_history_migrated", "committed", payload)
            new_snapshot_ref = "lineage-event:" + event["event_digest"]
            migration_id = "lineage-migration:" + digest(
                ["minari-history-migration/1", package_ref, package_digest, event["event_digest"]])
            component = scan_result.get("component")
            component_id = component.get("component_id") if isinstance(component, Mapping) else None
            conn.execute(
                "INSERT INTO history_migrations(migration_id,package_ref,package_digest,"
                "old_usage_json,evidence_json,component_id,conflict_json,disposition,event_digest,new_snapshot_ref) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (migration_id, package_ref, package_digest,
                 canonical(list(scan_result.get("old_usages") or [])),
                 canonical(dict(scan_result.get("evidence") or {})),
                 component_id, canonical(scan_result.get("conflict")),
                 disposition, event["event_digest"], new_snapshot_ref),
            )
            conn.execute(
                "INSERT INTO registrations(receipt_id,kind,subject,component_id,event_digest,payload) "
                "VALUES(?,?,?,?,?,?)",
                (event["receipt_id"], "history_migration", f"history:{package_ref}",
                 component_id or "", event["event_digest"], canonical(payload)),
            )
            self._store_idempotency(conn, "history_migration", package_ref, package_digest,
                                    payload_digest, event["receipt_id"])
            state_digest = self._state_digest(conn)
            conn.execute("UPDATE meta SET value=? WHERE key='state_digest'", (state_digest,))
            receipt = dict(event)
            receipt.update(
                state_digest=state_digest, migration_id=migration_id,
                new_snapshot_ref=new_snapshot_ref, disposition=disposition,
                registry_snapshot_ref="lineage-registry:" + state_digest,
                training_eligible=False, production_enabled=False, formal_export=False,
            )
            self._store_receipt(conn, receipt)
            conn.commit()
            return receipt
        finally:
            conn.close()

    def readback(self, *, expected_snapshot_ref: str | None = None) -> dict[str, Any]:
        conn = self._connect()
        try:
            verified = self._verify_conn(conn)
            registry_snapshot_ref = "lineage-registry:" + verified["state_digest"]
            if expected_snapshot_ref is not None and expected_snapshot_ref != registry_snapshot_ref:
                raise LineageRegistryError(
                    "lineage_snapshot_stale",
                    f"expected {expected_snapshot_ref}, current is {registry_snapshot_ref}",
                )
            conflicts = _table_rows(
                conn, "SELECT conflict_id,kind,reason_code,detail,event_digest,payload "
                      "FROM conflicts ORDER BY conflict_id")
            for row in conflicts:
                row["payload"] = _json_object(row.get("payload"))
            registrations = _table_rows(
                conn, "SELECT receipt_id,kind,subject,component_id,event_digest,payload "
                      "FROM registrations ORDER BY receipt_id")
            for row in registrations:
                row["payload"] = _json_object(row.get("payload"))
            tasks = _table_rows(
                conn, "SELECT run_id,root_task_id,component_id,language,evidence_ref,version,row_ref "
                      "FROM tasks ORDER BY run_id,root_task_id")
            usages = _table_rows(
                conn, "SELECT usage_id,component_id,split,purpose,policy_version,evidence_ref,"
                      "run_id,root_task_id,family_ref,usage_class,event_digest "
                      "FROM usages ORDER BY usage_id")
            components = []
            for row in _table_rows(conn, "SELECT component_id FROM components ORDER BY component_id"):
                components.append(self._component_basis(
                    conn, row["component_id"], state_digest=verified["state_digest"],
                ))
            split_policy = self._compute_split_policy(conn)
            planned_assignments = dict(split_policy.pop("_assignments"))
            internal_counts = dict(split_policy.pop("_internal_counts"))
            internal_group_count = split_policy.pop("_internal_group_count")
            split_policy_ref = _split_policy_ref(split_policy)
            component_conflicts = _table_rows(
                conn, "SELECT conflict_id,component_id FROM component_conflicts "
                      "ORDER BY conflict_id,component_id")
            split_assignments = _table_rows(
                conn, "SELECT component_id,group_id,split,policy_version,seed,assignment_method,"
                      "hash_rank,assigned_seq,locked,event_digest FROM split_assignments ORDER BY component_id")
            group_aliases = _table_rows(
                conn, "SELECT group_id,component_id,event_digest FROM group_aliases ORDER BY group_id")
            registration_meta = self._component_registration_meta_all(conn)
            history_migrations = _table_rows(
                conn, "SELECT migration_id,package_ref,package_digest,old_usage_json,evidence_json,"
                      "component_id,conflict_json,disposition,event_digest,new_snapshot_ref "
                      "FROM history_migrations ORDER BY migration_id")
            for row in history_migrations:
                row["old_usage"] = _json_object(row.pop("old_usage_json"))
                row["evidence"] = _json_object(row.pop("evidence_json"))
                row["conflict"] = _json_object(row.pop("conflict_json"))
            locked_components = sorted({row["component_id"] for row in component_conflicts})
            return {
                "schema": SCHEMA, "registry_version": SCHEMA, "ok": True,
                "head_digest": verified["head_digest"],
                "state_digest": verified["state_digest"],
                "registry_snapshot_ref": registry_snapshot_ref,
                "event_count": len(verified["events"]), "events": verified["events"],
                "tasks": tasks, "usages": usages, "conflicts": conflicts,
                "component_conflicts": component_conflicts,
                "locked_components": locked_components,
                "registrations": registrations, "components": components,
                "registration_meta": registration_meta,
                "split_policy": split_policy, "split_policy_ref": split_policy_ref,
                "split_assignments": split_assignments,
                "planned_assignments": planned_assignments,
                "internal_counts": internal_counts,
                "internal_group_count": internal_group_count,
                "group_aliases": group_aliases,
                "history_migrations": history_migrations,
                "snapshot": {
                    "registry_version": SCHEMA,
                    "registry_digest": verified["state_digest"],
                    "head_digest": verified["head_digest"],
                    "state_digest": verified["state_digest"],
                    "event_count": len(verified["events"]),
                    "registry_snapshot_ref": registry_snapshot_ref,
                },
                "training_eligible": False, "production_enabled": False,
                "formal_export": False,
            }
        finally:
            conn.close()

    def _component_registration_meta_all(self, conn: sqlite3.Connection) -> list[dict]:
        rows = _table_rows(
            conn, "SELECT kind,subject,version,component_id,usage_class,rights_status,"
                  "license_status,permission_status,contamination_status,authority_ref,"
                  "provenance_class,snapshot_ref,metadata_json,rows_json,evidence_ref,event_digest "
                  "FROM registration_meta ORDER BY kind,subject,version")
        for row in rows:
            row["metadata"] = _json_object(row.pop("metadata_json"))
            row["rows"] = _json_object(row.pop("rows_json"))
        return rows

    def trusted_index(self) -> Any:
        """Build a LineageIndex only from a verified registry readback."""
        state = self.readback()
        from .node_export import LineageIndex  # lazy import avoids module cycle

        component_by_task: dict[str, str] = {}
        group_id_by_task: dict[str, str] = {}
        group_basis_by_task: dict[str, dict[str, Any]] = {}
        splits_by_component: dict[str, frozenset[str]] = {}
        for row in state["tasks"]:
            root = row["root_task_id"]
            component = row["component_id"]
            if root in component_by_task and component_by_task[root] != component:
                raise LineageRegistryError(
                    "lineage_registry_integrity_error",
                    f"root task maps to conflicting components: {root}",
                )
            component_by_task[root] = component
        for component in state["components"]:
            cid = component["component_id"]
            if component.get("status") == "verified" and component.get("effective_internal_group"):
                splits_by_component[cid] = frozenset(component["history"])
            else:
                splits_by_component[cid] = frozenset()
            for row in state["tasks"]:
                if row["component_id"] != cid:
                    continue
                root = row["root_task_id"]
                group_id_by_task[root] = component["group_id"]
                group_basis_by_task[root] = dict(component["group_basis"])
        return LineageIndex(
            component_by_task=component_by_task,
            splits_by_component=splits_by_component,
            group_id_by_task=group_id_by_task,
            group_basis_by_task=group_basis_by_task,
            registry_digest=state["state_digest"],
        )


def open_registry(path: Path | str, *, create: bool = False) -> LineageRegistry:
    return LineageRegistry(path, create=create)
