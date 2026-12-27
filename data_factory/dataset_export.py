"""Quality filtering and lineage grouping for stable JSONL and optional Parquet."""
import argparse
import collections
import copy
import hashlib
import json
from pathlib import Path

from .common.schema import canonical, digest, validate
from .common.storage import safe
from .training_admission import admit_view, lineage_key

FEATURES = ("sample_id", "task_type", "trajectory_id", "step", "prompt", "completion", "metadata_json")
VERSION_KEYS = ("profile", "validator", "catalog", "provider", "prompt", "schema", "scorer")


def groups(records):
    parent = list(range(len(records)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen = {}
    for i, record in enumerate(records):
        keys = ([("repo", lineage_key(key)) for key in record["lineage"]]
                + [("clone", key) for key in record["clone_hashes"]]
                + [("family", record["task_family"]), ("task", record["task_id"]),
                   ("trajectory", record["trajectory_id"])])
        for key in keys:
            if key in seen:
                parent[root(i)] = root(seen[key])
            seen[key] = i
    members = collections.defaultdict(list)
    for i, record in enumerate(records):
        members[root(i)].append(record["record_id"])
    identity = {index: digest(sorted(ids)) for index, ids in members.items()}
    return {record["record_id"]: identity[root(i)] for i, record in enumerate(records)}


def lineage_index(records):
    """Build a deterministic repo/clone/family group index over every candidate view."""
    records = list(records)
    record_ids = [record["record_id"] for record in records]
    if len(set(record_ids)) != len(record_ids):
        raise ValueError("duplicate record_id in lineage index")
    mapping = groups(records)
    members = collections.defaultdict(list)
    for record in records:
        members[mapping[record["record_id"]]].append(record)
    group_entries = {}
    for group, rows in sorted(members.items()):
        group_entries[group] = {
            "record_ids": sorted(row["record_id"] for row in rows),
            "lineages": sorted({lineage_key(value) for row in rows for value in row["lineage"]}),
            "clone_hashes": sorted({value for row in rows for value in row["clone_hashes"]}),
            "task_families": sorted({row["task_family"] for row in rows}),
            "task_ids": sorted({row["task_id"] for row in rows}),
            "trajectory_ids": sorted({row["trajectory_id"] for row in rows}),
        }
    record_entries = {}
    for record in records:
        group = mapping[record["record_id"]]
        record_entries[record["record_id"]] = {
            "group": group,
            "lineages": sorted({lineage_key(value) for value in record["lineage"]}),
            "clone_hashes": sorted(set(record["clone_hashes"])),
            "task_family": record["task_family"],
            "task_id": record["task_id"],
            "trajectory_id": record["trajectory_id"],
        }
    index = {"schema_version": "df-lineage-index-0.1", "groups": group_entries,
             "records": record_entries}
    index["sha256"] = digest(index)
    return index


def _resolve_source_index(admission, source_index, view_index, view_manifest=None):
    candidates = []
    for name, value in (("source_index", source_index), ("view_index", view_index),
                        ("view_manifest", view_manifest)):
        if value is not None:
            candidates.append((name, value))
    for attr in ("source_index", "view_index", "view_manifest"):
        if admission is None:
            continue
        value = getattr(admission, attr, None)
        if value is not None:
            candidates.append((attr, value))
    if not candidates:
        return None
    first_name, first = candidates[0]
    for name, value in candidates[1:]:
        if value != first:
            raise ValueError(f"conflicting source indexes: {first_name} vs {name}")
    return first


def _record_view_markers(record):
    """Detect records that declare an experiment/view origin without an index.

    The task_record schema stays closed, so this is a conservative fallback
    for obvious cross-language/view identifiers; the trusted source index is
    the primary gate.
    """
    values = []
    for field in ("record_id", "label_scope", "task_family"):
        value = record.get(field)
        if isinstance(value, str):
            values.append(value)
    for field in ("lineage", "clone_hashes"):
        value = record.get(field)
        if isinstance(value, (list, tuple, set)):
            values.extend(item for item in value if isinstance(item, str))
    for ref in record.get("source_refs") or []:
        if isinstance(ref, dict):
            values.extend(str(ref.get(key)) for key in
                          ("repo", "path", "task_family", "purpose") if ref.get(key))
        elif isinstance(ref, str):
            values.append(ref)
    return any(
        "cross_language_probe" in value
        or "cross-language-probe" in value
        or value.startswith("lw-view:")
        for value in values
    )


def export(records, destination, *, debug=False, current_versions, exclusions_verified=False,
           excluded_lineages=(), parquet=False, admission=None, lineage_index_output=None,
           source_index=None, view_index=None, view_manifest=None,
           require_source_index=False, layered_admission=None, offline_only=False,
           metadata_by_record=None, offline_metadata=None):
    records = list(records)
    if layered_admission is not None and (not offline_only or debug):
        raise ValueError("layered_admission export is offline-only and cannot use debug bypass; formal export remains closed")
    if offline_only and layered_admission is None:
        raise ValueError("offline_only export requires layered_admission")
    for record in records:
        validate("task_record", record)
    mapping = groups(records)  # Build before filtering so alternate views remain in the same split.
    trusted_index = _resolve_source_index(admission, source_index, view_index, view_manifest)
    if getattr(admission, "requires_source_index", False):
        require_source_index = True
    view_reasons = {}
    group_view_reasons = {}
    if trusted_index is not None:
        for row in records:
            reasons = admit_view(row, trusted_index)
            if reasons:
                view_reasons[row["record_id"]] = reasons
                group = mapping[row["record_id"]]
                group_view_reasons.setdefault(group, reasons[0])
    if lineage_index_output is None:
        lineage_index_output = bool(getattr(admission, "lineage_index_enabled", False))
    lineage = lineage_index(records) if lineage_index_output else None
    blocked_lineages = {lineage_key(name) for name in excluded_lineages}
    blocked_groups = {mapping[row["record_id"]] for row in records
                      if any(lineage_key(name) in blocked_lineages for name in row["lineage"])}
    incomplete_groups = set()
    if admission is not None and not debug:
        incomplete_groups, excluded_groups = admission.scope(records, mapping)
        blocked_groups |= excluded_groups
    unique, rejected = {}, collections.Counter()
    for row in sorted(records, key=lambda r: r["record_id"]):
        reason = None
        evidence = None
        q = row["quality"]
        group = mapping[row["record_id"]]
        try:
            safe(row)
        except ValueError:
            reason = "sensitive"
        if reason is None and not debug:
            view_rejection = view_reasons.get(row["record_id"])
            if view_rejection:
                reason = view_rejection[0]
            elif group in group_view_reasons:
                reason = "cross_arm_same_group"
            elif trusted_index is None and (require_source_index or _record_view_markers(row)):
                reason = "missing_source_index"
            elif layered_admission is not None:
                reason = layered_admission.reject_export_row(row)
        if reason is None and group in blocked_groups:
            reason = "evaluation_lineage"
        if reason is None and row["versions"] != current_versions:
            reason = "STALE"
        if not debug and reason is None and layered_admission is None:
            if row["mode"] != "real":
                reason = "mock_or_fixture"
            elif (group in incomplete_groups if admission is not None else not exclusions_verified):
                reason = "exclusions_unverified"
            else:
                if admission is not None and row["task_type"] == "reasoning_action":
                    q = admission.quality(row)
                if (q is None or q["sensitive"] or q["license"] != "allowed"
                        or q["contamination"] != "clean" or q["review"] != "approved"):
                    reason = "quality_quarantine"
                elif q["structural"] != "PASS" or row["terminal"] == "FAIL":
                    reason = "failed_candidate"
                elif row["task_type"] in ("reasoning_action", "recovery", "preference", "scorer"):
                    if (admission is not None and row["task_type"] == "reasoning_action"
                            and row["terminal"] == "PASS"):
                        evidence = admission.evidence(row)
                    if evidence is None:
                        reason = "M3_evidence_import_unavailable"
                elif row["task_type"] == "semantic":
                    reason = "independent_evidence_import_unavailable"
                else:
                    reason = "trusted_training_admission_not_connected"
        if reason:
            rejected[reason] += 1
            continue
        fingerprint = digest([row["task_type"], row["prompt"], row["completion"], mapping[row["record_id"]]])
        if fingerprint in unique:
            rejected["duplicate"] += 1
        else:
            unique[fingerprint] = (row, q, evidence)
    directory = Path(destination)
    directory.mkdir(parents=True, exist_ok=False)  # Immutable export version.
    splits = {"train": [], "validation": [], "test": []}
    group_splits = {}
    for row, q, evidence in unique.values():
        group = mapping[row["record_id"]]
        selector = int(group[:8], 16) % 10
        split = "test" if selector == 0 else "validation" if selector == 1 else "train"
        group_splits[group] = split
        metadata = {"group": group, "mode": row["mode"], "quality": q, "versions": row["versions"],
                    "terminal": row["terminal"], "label_scope": row["label_scope"],
                    "source_refs": row["source_refs"], "loss_mask": "completion_only_at_tokenization",
                    "student_logprob": None}
        if isinstance(metadata_by_record, dict) and row["record_id"] in metadata_by_record:
            metadata.update(copy.deepcopy(metadata_by_record[row["record_id"]]))
        if evidence is not None:
            metadata["runtime_evidence"] = evidence
        splits[split].append({"sample_id": row["record_id"], "task_type": row["task_type"],
                              "trajectory_id": row["trajectory_id"], "step": row["step"],
                              "prompt": row["prompt"], "completion": row["completion"],
                              "metadata_json": canonical(metadata)})
    files = {}
    if lineage is not None:
        index_path = directory / "lineage_index.json"
        index_path.write_text(canonical(lineage) + "\n", encoding="utf-8")
        files[index_path.name] = hashlib.sha256(index_path.read_bytes()).hexdigest()
    for split, rows in splits.items():
        path = directory / (split + ".jsonl")
        path.write_text("".join(canonical(row) + "\n" for row in rows), encoding="utf-8")
        files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        if parquet:
            import pyarrow as pa
            import pyarrow.parquet as pq
            message = pa.struct([("role", pa.string()), ("content", pa.string())])
            arrow_schema = pa.schema([("sample_id", pa.string()), ("task_type", pa.string()),
                                      ("trajectory_id", pa.string()), ("step", pa.int64()),
                                      ("prompt", pa.list_(message)), ("completion", pa.list_(message)),
                                      ("metadata_json", pa.string())])
            target = directory / (split + ".parquet")
            pq.write_table(pa.Table.from_pylist(rows, schema=arrow_schema), target)
            files[target.name] = hashlib.sha256(target.read_bytes()).hexdigest()
    if offline_only:
        offline_payload = copy.deepcopy(offline_metadata) if isinstance(offline_metadata, dict) else {}
        offline_payload.update({
            "schema_version": offline_payload.get("schema_version", "df-offline-layered-export-0.1"),
            "formal_export": False,
            "training_eligible": False,
            "offline_only": True,
            "rows": len(unique),
            "manifest_mode": "debug",
            "group_mapping": copy.deepcopy(group_splits),
            "filters": dict(rejected),
            "files": copy.deepcopy(files),
        })
        offline_path = directory / "offline_manifest.json"
        offline_path.write_text(canonical(offline_payload) + "\n", encoding="utf-8")
        files[offline_path.name] = hashlib.sha256(offline_path.read_bytes()).hexdigest()
    manifest = {"schema_version": "df-0.1", "mode": "debug" if debug or offline_only else "training",
                "rows": len(unique), "projects": len({p for row, _, _ in unique.values() for p in row["lineage"]}),
                "trajectories": len({row["trajectory_id"] for row, _, _ in unique.values()}),
                "group_mapping": group_splits, "filters": dict(rejected), "files": files,
                "versions": [digest(current_versions)], "token_count": None,
                "token_method": ("OFFLINE_ONLY: df-offline-byte-tokenizer-0.1; formal training tokenizer not selected"
                                 if offline_only else "NOT_RUN: training tokenizer not selected")}
    validate("dataset_manifest", manifest)
    (directory / "manifest.json").write_text(canonical(manifest) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("records", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--parquet", action="store_true")
    parser.add_argument("--versions", type=Path, required=True)
    parser.add_argument("--store", type=Path, help="operator-controlled staging Store")
    parser.add_argument("--admission", type=Path, help="trusted v0.1 exclusion table and row reviews")
    parser.add_argument("--admission-kind", choices=("d2", "m3"),
                        help="explicit export lane; inferred from an m3 policy when omitted")
    args = parser.parse_args()
    from .common.schema import parse
    if (args.store is None) != (args.admission is None):
        parser.error("--store and --admission must be supplied together")
    admission = None
    if args.store is not None:
        from .common.storage import Store
        from .training_admission import make_admission
        policy = parse(args.admission.read_text())
        admission = make_admission(Store(args.store), policy, kind=args.admission_kind)
    rows = [parse(line) for line in args.records.read_text().splitlines()]
    print(canonical(export(rows, args.destination, debug=args.debug, parquet=args.parquet,
                           current_versions=parse(args.versions.read_text()), admission=admission)))


if __name__ == "__main__":
    main()
