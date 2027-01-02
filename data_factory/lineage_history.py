"""Read-only history package scanning and migration into a trusted registry.

Historical packages and their original usage ledgers are never rewritten.  The
scanner opens SQLite files with ``mode=ro`` and ``PRAGMA query_only=ON``,
hashes package files before and after scanning, and treats exporter self-report
as insufficient unless a trusted registry corroborates the component and
evidence references.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Mapping, Sequence

from .common.schema import digest
from .lineage_registry import (
    LineageConflictError, LineageRegistry, SPLITS, USAGE_CLASSES,
)

SCHEMA = "minari.lineage-history-scan/1"
_USAGE_TABLES = ("legacy_usages", "lineage_usages", "training_usages", "usages")
_COMPONENT_TABLES = ("legacy_components", "lineage_components", "components")
_EVIDENCE_TABLES = ("legacy_evidence", "lineage_evidence", "evidence")


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def package_inventory(package_dir: Path | str) -> dict[str, Any]:
    """Return a deterministic read-only digest inventory of one package."""
    root = Path(package_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(root)
    files = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        files.append({"path": rel, "size": path.stat().st_size,
                      "sha256": _sha256_file(path)})
    package_digest = digest(["minari.history-package/1", files])
    return {"package_digest": package_digest, "file_count": len(files), "files": files}


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]


def _read_sqlite_records(db_path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {"present": db_path.is_file(), "tables": {},
                              "usages": [], "components": [], "evidence": []}
    if not db_path.is_file():
        return result
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for table in tables:
            if table.startswith("sqlite_"):
                continue
            try:
                count = int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            except sqlite3.DatabaseError:
                count = None
            result["tables"][table] = count
        for table in tables:
            cols = set(_columns(conn, table))
            if table in _USAGE_TABLES:
                keep = [column for column in (
                    "usage_id", "usage_ref", "split", "purpose", "evidence_ref",
                    "component_id", "group_id", "source_ref", "root_task_id",
                    "usage_class", "policy_version") if column in cols]
                if not keep:
                    continue
                for row in conn.execute(f'SELECT {",".join(keep)} FROM "{table}" LIMIT 10000'):
                    value = {key: row[key] for key in keep}
                    value["origin"] = f"sqlite:{table}"
                    result["usages"].append(value)
            elif table in _COMPONENT_TABLES:
                keep = [column for column in (
                    "component_id", "group_id", "source_ref", "family_ref",
                    "evidence_ref", "usage_class", "version") if column in cols]
                if not keep:
                    continue
                for row in conn.execute(f'SELECT {",".join(keep)} FROM "{table}" LIMIT 10000'):
                    value = {key: row[key] for key in keep}
                    value["origin"] = f"sqlite:{table}"
                    result["components"].append(value)
            elif table in _EVIDENCE_TABLES:
                keep = [column for column in (
                    "evidence_ref", "kind", "status", "source_ref", "version") if column in cols]
                if not keep:
                    continue
                for row in conn.execute(f'SELECT {",".join(keep)} FROM "{table}" LIMIT 10000'):
                    value = {key: row[key] for key in keep}
                    value["origin"] = f"sqlite:{table}"
                    result["evidence"].append(value)
    finally:
        conn.close()
    return result


def _normalize_evidence_refs(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, (list, tuple, set)):
        result = []
        for item in value:
            if isinstance(item, str) and item:
                result.append(item)
        return result
    return []


def _extract_package_records(root: Path) -> dict[str, Any]:
    records: dict[str, Any] = {
        "usages": [], "components": [], "evidence": [], "declared_conflicts": [],
        "origins": [], "sqlite": {},
    }
    json_sources = [("usage_ledger.json", "json_ledger"),
                    ("lineage.json", "json_ledger"),
                    ("history.json", "json_ledger"),
                    ("manifest.json", "manifest_self_report")]
    for filename, origin in json_sources:
        value = _read_json(root / filename)
        if not isinstance(value, Mapping):
            continue
        records["origins"].append(filename)
        for key in ("usages", "old_usages", "training_usages"):
            items = value.get(key)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, Mapping):
                        copy = dict(item)
                        copy["origin"] = origin + ":" + filename
                        records["usages"].append(copy)
        for key in ("components", "groups"):
            items = value.get(key)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, Mapping):
                        copy = dict(item)
                        copy["origin"] = origin + ":" + filename
                        records["components"].append(copy)
        evidence = value.get("evidence_refs")
        if isinstance(evidence, list):
            for ref in evidence:
                if isinstance(ref, str) and ref:
                    records["evidence"].append({"evidence_ref": ref, "origin": origin + ":" + filename})
        conflicts = value.get("conflicts")
        if isinstance(conflicts, list):
            records["declared_conflicts"].extend(
                dict(item) if isinstance(item, Mapping) else {"detail": item}
                for item in conflicts)
    sqlite_data = _read_sqlite_records(root / "index.sqlite")
    records["sqlite"] = sqlite_data
    records["usages"].extend(sqlite_data["usages"])
    records["components"].extend(sqlite_data["components"])
    records["evidence"].extend(sqlite_data["evidence"])
    return records


def _usage_split(value: Mapping[str, Any]) -> str | None:
    split = value.get("split")
    return split if split in SPLITS else None


def _usage_class(value: Mapping[str, Any]) -> str:
    cls = value.get("usage_class")
    if cls in USAGE_CLASSES:
        return str(cls)
    return "internal" if value.get("split") in SPLITS else "unknown"


def _component_lineage_refs(readback: Mapping[str, Any]) -> dict[str, set[str]]:
    """Collect only registered source/edge/usage evidence, not internal event refs."""
    result: dict[str, set[str]] = {}
    for component in readback.get("components") or []:
        refs: set[str] = set()
        basis = component.get("group_basis") or {}
        for anchor in basis.get("anchors") or []:
            if anchor.get("evidence_ref"):
                refs.add(str(anchor["evidence_ref"]))
        for edge in basis.get("lineage_edges") or []:
            if edge.get("evidence_ref"):
                refs.add(str(edge["evidence_ref"]))
        result[str(component["component_id"])] = refs
    for meta in readback.get("registration_meta") or []:
        if meta.get("component_id") and meta.get("evidence_ref"):
            result.setdefault(str(meta["component_id"]), set()).add(str(meta["evidence_ref"]))
    for usage in readback.get("usages") or []:
        if usage.get("component_id") and usage.get("evidence_ref"):
            result.setdefault(str(usage["component_id"]), set()).add(str(usage["evidence_ref"]))
    return result


def _find_component(readback: Mapping[str, Any], record: Mapping[str, Any]) -> dict[str, Any] | None:
    components = list(readback.get("components") or [])
    component_id = record.get("component_id")
    group_id = record.get("group_id")
    source_ref = record.get("source_ref")
    root_task_id = record.get("root_task_id")
    for component in components:
        if component_id and component.get("component_id") == component_id:
            return component
    for component in components:
        if group_id and component.get("group_id") == group_id:
            return component
    if root_task_id:
        tasks = {task["root_task_id"]: task for task in readback.get("tasks") or []}
        task = tasks.get(str(root_task_id))
        if task:
            for component in components:
                if component.get("component_id") == task.get("component_id"):
                    return component
    if source_ref:
        for component in components:
            basis = component.get("group_basis") or {}
            for anchor in basis.get("anchors") or []:
                if anchor.get("kind") == "source_item" and anchor.get("ref") == source_ref:
                    return component
    return None


def _base_scan(root: Path, *, package_ref: str, authorization_ref: str | None) -> dict[str, Any]:
    inventory = package_inventory(root)
    records = _extract_package_records(root)
    return {
        "schema": SCHEMA,
        "package_ref": package_ref,
        "old_package_digest": inventory["package_digest"],
        "old_package_file_count": inventory["file_count"],
        "old_package_files": inventory["files"],
        "old_table_counts": records["sqlite"].get("tables", {}),
        "extraction_origins": records["origins"],
        "read_only": True,
        "authorization_ref": authorization_ref,
        "training_eligible": False,
        "production_enabled": False,
        "formal_export": False,
    }


def scan_history_package(package_dir: Path | str, *, package_ref: str | None = None,
                         registry: LineageRegistry | None = None,
                         expected_package_digest: str | None = None,
                         authorization_ref: str | None = None) -> dict[str, Any]:
    """Scan one historical package read-only and classify migration disposition."""
    root = Path(package_dir).resolve()
    ref = package_ref or root.name
    scan = _base_scan(root, package_ref=ref, authorization_ref=authorization_ref)
    if expected_package_digest is not None and expected_package_digest != scan["old_package_digest"]:
        raise ValueError("history_package_digest_mismatch")
    records = _extract_package_records(root)
    raw_usages = [dict(item) for item in records["usages"] if isinstance(item, Mapping)]
    readback = registry.readback() if registry is not None else None
    component_by_id = {str(item["component_id"]): item
                       for item in (readback or {}).get("components") or []}
    registry_refs = _component_lineage_refs(readback) if readback else {}
    registry_usages = {}
    for row in (readback or {}).get("usages") or []:
        key = (str(row.get("component_id")), row.get("split"))
        registry_usages.setdefault(key, []).append(row)

    normalized_usages = []
    all_evidence_refs: set[str] = set()
    verified_evidence_refs: set[str] = set()
    missing_evidence_refs: set[str] = set()
    declared_components = list(records["components"])
    declared_conflicts = list(records["declared_conflicts"])
    conflicts: list[dict[str, Any]] = []
    split_by_component: dict[str, set[str]] = {}
    matched_components: dict[str, dict[str, Any]] = {}

    for index, usage in enumerate(raw_usages):
        usage_id = str(usage.get("usage_id") or usage.get("usage_ref") or f"legacy-usage-{index}")
        split = _usage_split(usage)
        usage_class = _usage_class(usage)
        if usage_class == "internal" and split not in SPLITS:
            conflicts.append({
                "kind": "usage_missing_or_invalid_split",
                "usage_id": usage_id, "declared_split": usage.get("split"),
            })
        elif usage_class == "benchmark_only" and split in ("train", "validation"):
            conflicts.append({
                "kind": "benchmark_only_history_usage_forbidden",
                "usage_id": usage_id, "split": split,
            })
        elif usage_class == "reserved" and split in ("train", "validation"):
            conflicts.append({
                "kind": "reserved_history_usage_forbidden",
                "usage_id": usage_id, "split": split,
            })
        elif usage_class in ("quarantine", "unknown") and split == "train":
            conflicts.append({
                "kind": "quarantined_or_unknown_history_usage_forbidden",
                "usage_id": usage_id, "usage_class": usage_class,
            })
        evidence_refs = _normalize_evidence_refs(
            usage.get("evidence_ref") or usage.get("evidence_refs"))
        all_evidence_refs.update(evidence_refs)
        component = _find_component(readback, usage) if readback else None
        component_id = (component or {}).get("component_id") or usage.get("component_id")
        group_id = (component or {}).get("group_id") or usage.get("group_id")
        if component_id:
            split_by_component.setdefault(str(component_id), set())
            if split:
                split_by_component[str(component_id)].add(split)
        verified_refs: list[str] = []
        if readback is not None and component is not None:
            component_refs = registry_refs.get(str(component["component_id"]), set())
            for evidence_ref in evidence_refs:
                if evidence_ref in component_refs:
                    verified_refs.append(evidence_ref)
                    verified_evidence_refs.add(evidence_ref)
                else:
                    missing_evidence_refs.add(evidence_ref)
            if not evidence_refs:
                missing_evidence_refs.add("missing_evidence_ref")
            existing_splits = set(component.get("history") or [])
            if split and existing_splits and split not in existing_splits:
                conflicts.append({
                    "kind": "usage_split_conflict",
                    "usage_id": usage_id,
                    "component_id": component_id,
                    "package_split": split,
                    "registry_history": sorted(existing_splits),
                })
            matched_components[str(component["component_id"])] = component
        else:
            missing_evidence_refs.update(evidence_refs or {"missing_evidence_ref"})
        normalized_usages.append({
            "usage_id": usage_id, "split": split, "usage_class": usage_class,
            "purpose": usage.get("purpose"),
            "evidence_refs": sorted(set(evidence_refs)),
            "verified_evidence_refs": sorted(set(verified_refs)),
            "component_id": component_id, "group_id": group_id,
            "source_ref": usage.get("source_ref"),
            "root_task_id": usage.get("root_task_id"),
            "origin": usage.get("origin"),
        })

    for component_id, splits in split_by_component.items():
        if len(splits) > 1:
            conflicts.append({
                "kind": "package_component_multiple_splits",
                "component_id": component_id, "splits": sorted(splits),
            })
    for item in declared_conflicts:
        conflicts.append({"kind": "package_declared_conflict", "detail": item})
    if records["sqlite"].get("present") and not raw_usages and not declared_conflicts:
        # A package without a lineage/usage ledger is not presumed untrained.
        pass

    evidence_status = ("missing" if not normalized_usages
                       else "verified" if normalized_usages
                       and all(item["verified_evidence_refs"] for item in normalized_usages)
                       and not missing_evidence_refs
                       else "unverified")
    if conflicts:
        old_usage_status = "conflict"
    elif not normalized_usages:
        old_usage_status = "missing"
    elif evidence_status == "verified":
        old_usage_status = "verified"
    else:
        old_usage_status = "unverified"

    component_summary = None
    if matched_components:
        component = sorted(matched_components.values(), key=lambda item: item["component_id"])[0]
        component_summary = {
            "component_id": component["component_id"],
            "group_id": component["group_id"],
            "group_basis_ref": "group-basis:" + digest(component["group_basis"]),
            "usage_class": component.get("usage_class"),
            "status": component.get("status"),
            "verified": component.get("status") == "verified",
            "registry_snapshot_ref": (readback or {}).get("registry_snapshot_ref"),
        }
    elif declared_components:
        declared = declared_components[0]
        component_summary = {
            "component_id": declared.get("component_id"),
            "group_id": declared.get("group_id"),
            "verified": False, "source": declared.get("origin") or "package_self_report",
        }

    reason_codes: list[str] = []
    if conflicts:
        disposition = "quarantine_conflict"
        reason_codes.append("history_conflict")
    elif not normalized_usages:
        disposition = "quarantine_missing_evidence"
        reason_codes.append("historical_usage_ledger_missing")
    elif any(item.get("usage_class") in ("quarantine", "unknown")
             for item in normalized_usages):
        disposition = "quarantine_missing_evidence"
        reason_codes.append("historical_usage_class_unverified")
    elif evidence_status != "verified":
        disposition = "quarantine_missing_evidence"
        reason_codes.append("source_evidence_unverified")
    else:
        disposition = "migrate"
    if readback is None:
        reason_codes.append("trusted_registry_not_supplied")
    elif evidence_status != "verified" and disposition == "migrate":
        disposition = "quarantine_missing_evidence"

    final_inventory = package_inventory(root)
    if final_inventory["package_digest"] != scan["old_package_digest"]:
        raise RuntimeError("history_package_mutated_during_scan")
    scan.update({
        "old_usage_status": old_usage_status,
        "old_usages": normalized_usages,
        "evidence": {
            "status": evidence_status,
            "refs": sorted(all_evidence_refs),
            "verified_refs": sorted(verified_evidence_refs),
            "missing_refs": sorted(missing_evidence_refs),
        },
        "component": component_summary,
        "conflict": conflicts[0] if conflicts else None,
        "conflicts": conflicts,
        "disposition": disposition,
        "reason_codes": sorted(set(reason_codes)),
        "old_bytes_preserved": True,
        "registry_snapshot_ref": (readback or {}).get("registry_snapshot_ref"),
        "new_snapshot_ref": (readback or {}).get("registry_snapshot_ref"),
        "registry_state_digest": (readback or {}).get("state_digest"),
    })
    return scan


def migrate_history_package(registry: LineageRegistry, package_dir: Path | str, *,
                            package_ref: str | None = None,
                            expected_package_digest: str | None = None,
                            authorization_ref: str | None = None,
                            import_verified_usage: bool = True) -> dict[str, Any]:
    """Scan read-only then record migration/import without touching old bytes."""
    scan = scan_history_package(
        package_dir, package_ref=package_ref, registry=registry,
        expected_package_digest=expected_package_digest,
        authorization_ref=authorization_ref,
    )
    imported_receipts = []
    if (import_verified_usage and scan["disposition"] == "migrate"
            and isinstance(scan.get("component"), Mapping)
            and scan["component"].get("component_id")):
        component_id = scan["component"]["component_id"]
        for usage in scan["old_usages"]:
            if usage.get("component_id") != component_id:
                continue
            if not usage.get("verified_evidence_refs"):
                continue
            try:
                receipt = registry.record_usage(
                    component_ref=component_id, split=usage.get("split"),
                    purpose=usage.get("purpose") or "historical_migration",
                    evidence_ref=usage["verified_evidence_refs"][0],
                    usage_class=usage.get("usage_class") or "internal",
                )
            except LineageConflictError as error:
                scan["disposition"] = "quarantine_conflict"
                scan["conflict"] = {
                    "kind": "migration_usage_conflict",
                    "component_id": component_id,
                    "reason_code": error.reason_code,
                    "detail": error.detail,
                }
                scan["reason_codes"] = sorted(set(scan["reason_codes"]) | {error.reason_code})
                break
            imported_receipts.append(receipt)
    migration_receipt = registry.record_history_migration(scan)
    final_scan = dict(scan)
    final_scan.update({
        "migration_receipt": migration_receipt,
        "imported_usage_receipts": imported_receipts,
        "new_snapshot_ref": migration_receipt["new_snapshot_ref"],
        "registry_snapshot_ref": migration_receipt["registry_snapshot_ref"],
        "registry_state_digest": migration_receipt["state_digest"],
        "old_bytes_preserved": package_inventory(package_dir)["package_digest"] == scan["old_package_digest"],
    })
    return final_scan
