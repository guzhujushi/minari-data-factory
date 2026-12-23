"""Trusted operator admission for the D2 lane and the generic M3 export lane."""
import copy
from collections.abc import Mapping
from functools import lru_cache

from .common.schema import ROOT, digest, validate
from .common.storage import safe
from .contamination import ExclusionTable, structured_identities
from .d2_pilot import verify_staged_d2
from .runner import verify_run
from .trace_capture import (
    VIEW_RECORD_KIND,
    VIEW_REQUIRED_FIELDS,
    VIEW_SOURCE_INDEX_SCHEMA,
    view_record_digest,
)


def lineage_key(value):
    return value.strip().lower().rstrip("/").removesuffix(".git")


def identity_keys(lineages, clones, task_families):
    return ({("repo", lineage_key(lineage)) for lineage in lineages}
            | {("clone", clone) for clone in clones}
            | {("family", family) for family in task_families})


class D2Admission:
    """This policy and DB are operator-controlled, outside the teacher interface."""

    lineage_index_enabled = False

    def __init__(self, store, policy, *, source_root=ROOT):
        validate("d2_admission", safe(policy))
        self.store = store
        self.source_root = source_root
        self.reviews = {key: entry.copy() for key, entry in policy["reviews"].items()}
        table = policy["exclusions"]
        self.reviewed = identity_keys(**table["reviewed"])
        self.excluded = identity_keys(**table["excluded"])
        self.table_ref = digest(table)

    def scope(self, records, mapping):
        incomplete, blocked = set(), set()
        for row in records:
            group = mapping[row["record_id"]]
            keys = identity_keys(row["lineage"], row["clone_hashes"], [row["task_family"]])
            if keys & self.excluded:
                blocked.add(group)
            if not row["lineage"] or not row["clone_hashes"] or not keys <= self.reviewed:
                incomplete.add(group)
        return incomplete, blocked

    def quality(self, row):
        review = self.reviews.get(digest(row))
        if review is None:
            return None
        return dict(row["quality"], review=review["decision"], license=review["license"],
                    contamination="clean")

    def evidence(self, row):
        try:
            evidence = verify_staged_d2(self.store, row, source_root=self.source_root)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if evidence is None:
            return None
        review = self.reviews[digest(row)]
        return dict(evidence, staged_row_sha256=digest(row), exclusion_table_sha256=self.table_ref,
                    review_sha256=digest(review), reviewer=review["reviewer"],
                    license_evidence=review["license_evidence"])


class M3Admission:
    """Operator review plus independent replay for generic Runner reasoning_action rows."""

    lineage_index_enabled = True

    def __init__(self, store, policy, *, exclusion_table=None):
        validate("m3_admission", safe(policy))
        self.store = store
        self.reviews = {key: entry.copy() for key, entry in policy["reviews"].items()}
        self.policy_ref = digest(policy)
        self.exclusion_table = exclusion_table or ExclusionTable.load()
        self.table_ref = self.exclusion_table.sha256

    @staticmethod
    def identities(row):
        return structured_identities(row.get("lineage", []), row.get("clone_hashes", []),
                                     [row.get("task_family")], row.get("source_refs", []))

    def excluded(self, row):
        return self.exclusion_table.matches(self.identities(row))

    def scope(self, records, mapping):
        incomplete, blocked = set(), set()
        for row in records:
            group = mapping[row["record_id"]]
            if self.excluded(row):
                blocked.add(group)
            if not row["lineage"] or not row["clone_hashes"] or not row["task_family"]:
                incomplete.add(group)
        return incomplete, blocked

    def quality(self, row):
        review = self.reviews.get(digest(row))
        if review is None:
            return None
        return dict(row["quality"], review=review["decision"], license=review["license"],
                    contamination=review["contamination"])

    def evidence(self, row):
        review = self.reviews.get(digest(row))
        if (review is None or review["decision"] != "approved"
                or review["license"] != "allowed" or review["contamination"] != "clean"):
            return None
        if self.excluded(row) or row["mode"] != "real" or row["terminal"] != "PASS":
            return None
        run = self.store.get("m3_runs", row["trajectory_id"])
        if run is None:
            return None
        if (run.get("trajectory_id") != row["trajectory_id"]
                or run.get("resume_signature") != row["trajectory_id"]
                or run.get("review_required") is not True):
            return None
        verified = verify_run(self.store, run)
        if (verified is None or verified["status"] != "PASS"
                or verified["terminal"] != "PASS" or run.get("mode") != "real"):
            return None
        matches = [record["reasoning_action"] for record in run.get("records", [])
                   if record.get("record_id") == row["record_id"]]
        if len(matches) != 1 or matches[0] != row:
            return None
        if any(record["reasoning_action"].get("mode") != "real"
               for record in run.get("records", [])):
            return None
        return dict(verified, record_sha256=digest(row), trajectory_sha256=digest(run),
                    review_sha256=digest(review), reviewer=review["reviewer"],
                    reviewed_at=review["reviewed_at"],
                    license_evidence=review["license_evidence"],
                    contamination_evidence=review["contamination_evidence"],
                    exclusion_table_sha256=self.table_ref,
                    admission_policy_sha256=self.policy_ref,
                    runner_training_eligible=run.get("training_eligible"),
                    runner_review_required=run.get("review_required"),
                    formal_admission="trusted-operator-review-and-replay")


def make_admission(store, policy, *, kind=None, source_root=ROOT):
    """Construct the explicit export lane while preserving the default D2 behavior."""
    if kind not in {None, "d2", "m3"}:
        raise ValueError("admission kind must be d2 or m3")
    selected = kind or ("m3" if policy.get("version") == "m3-admission-0.1" else "d2")
    if selected == "m3":
        return M3Admission(store, policy)
    return D2Admission(store, policy, source_root=source_root)


VIEW_INDEX_SCHEMA = VIEW_SOURCE_INDEX_SCHEMA
TRAINING_ALLOWED_PURPOSES = frozenset({"formal_training", "training", "formal", "production"})
_MANIFEST_METADATA_KEYS = frozenset({
    "schema_version", "version", "trusted", "sha256", "digest", "manifest_digest", "groups",
})


@lru_cache(maxsize=1)
def _exclusion_table():
    return ExclusionTable.load()


def build_view_source_index(views, *, trusted=True):
    """Build a deterministic trusted source index from lw view records.

    ``views`` may be an iterable of view records (keyed by their ``record_id``)
    or an explicit mapping of task_record_id -> sidecar view record.  The
    mapping form keeps the closed task_record schema while linking the sidecar
    strictly through record_id.
    """
    entries = {}
    if isinstance(views, Mapping):
        for key, row in views.items():
            if not isinstance(key, str) or not key:
                raise ValueError("view index key must be a nonempty record_id")
            if not isinstance(row, Mapping):
                raise ValueError("view entries must be mappings")
            entries[key] = copy.deepcopy(dict(row))
    else:
        for row in views or []:
            if not isinstance(row, Mapping):
                raise ValueError("view entries must be mappings")
            record_id = row.get("record_id") or row.get("id")
            if not isinstance(record_id, str) or not record_id:
                raise ValueError("view entry lacks record_id")
            entries[record_id] = copy.deepcopy(dict(row))
    index = {
        "schema_version": VIEW_INDEX_SCHEMA,
        "trusted": bool(trusted),
        "records": entries,
    }
    index["sha256"] = digest(index)
    return index


def _manifest_entries(manifest):
    if isinstance(manifest, Mapping):
        if (isinstance(manifest.get("record_id"), str)
                and any(key in manifest for key in ("purpose", "training_eligible", "parent"))):
            return {manifest["record_id"]: manifest}, []
        for key in ("records", "views", "entries", "source_index", "view_index", "sources"):
            value = manifest.get(key)
            if isinstance(value, Mapping):
                return {str(k): v for k, v in value.items()}, []
            if isinstance(value, list):
                return _entries_from_list(value), []
        entries = {str(k): v for k, v in manifest.items()
                   if str(k) not in _MANIFEST_METADATA_KEYS}
        return entries, ([] if entries else ["missing_source_index"])
    if isinstance(manifest, list):
        entries = _entries_from_list(manifest)
        return entries, ([] if entries else ["missing_source_index"])
    return {}, ["missing_source_index"]


def _entries_from_list(rows):
    result = {}
    for row in rows:
        if isinstance(row, Mapping):
            record_id = row.get("record_id") or row.get("id")
            if isinstance(record_id, str) and record_id:
                result[record_id] = row
    return result


def _resolve_manifest_entry(entries, record_id, manifest=None):
    """Resolve a sidecar entry by direct record_id or explicit link fields."""
    if record_id in entries:
        return record_id, entries[record_id]
    if isinstance(manifest, Mapping):
        for map_key in ("by_record_id", "record_map", "sidecars"):
            mapping = manifest.get(map_key)
            if isinstance(mapping, Mapping):
                target = mapping.get(record_id)
                if isinstance(target, str) and target in entries:
                    return target, entries[target]
                if isinstance(target, Mapping):
                    return record_id, target
    for key, entry in entries.items():
        if not isinstance(entry, Mapping):
            continue
        for field in ("task_record_id", "source_record_id", "sidecar_for"):
            if entry.get(field) == record_id:
                return key, entry
    return None, None


def _manifest_digest_reasons(manifest):
    if not isinstance(manifest, Mapping):
        return []
    for field in ("sha256", "digest", "manifest_digest"):
        claimed = manifest.get(field)
        if claimed is None:
            continue
        unsigned = {key: value for key, value in manifest.items() if key != field}
        if not isinstance(claimed, str) or claimed != digest(unsigned):
            return ["source_index_digest_mismatch"]
    return []


def _identity_keys(record, entry):
    keys = set()
    for source in (record, entry):
        if not isinstance(source, Mapping):
            continue
        lineage = source.get("lineage")
        if isinstance(lineage, str):
            lineage = [lineage]
        if isinstance(lineage, (list, tuple, set)):
            for value in lineage:
                if isinstance(value, str) and value.strip():
                    keys.add(("lineage", lineage_key(value)))
        clones = source.get("clone_hashes")
        if isinstance(clones, str):
            clones = [clones]
        if isinstance(clones, (list, tuple, set)):
            for value in clones:
                if isinstance(value, str) and value.strip():
                    keys.add(("clone", value))
        for field, prefix in (("task_family", "family"), ("task_id", "task"),
                              ("trajectory_id", "trajectory"), ("group", "group")):
            value = source.get(field)
            if isinstance(value, str) and value.strip():
                keys.add((prefix, value))
    return keys


def _first_present(record, entry, fields):
    for source in (entry, record):
        if not isinstance(source, Mapping):
            continue
        for field in fields:
            if field in source and source[field] is not None:
                return source[field], True
    return None, False


def _license_reasons(record, entry):
    # The trusted source-index entry, not record self-report, is authoritative.
    if not isinstance(entry, Mapping):
        return ["missing_license"]
    license_value = entry.get("license")
    if license_value is None and isinstance(entry.get("quality"), Mapping):
        license_value = entry["quality"].get("license")
    evidence = (entry.get("license_evidence") or entry.get("license_receipt")
                or entry.get("license_sha256"))
    if license_value == "denied":
        return ["license_denied"]
    if license_value == "allowed":
        record_license = record.get("license") if isinstance(record, Mapping) else None
        if isinstance(record, Mapping) and isinstance(record.get("quality"), Mapping):
            record_license = record["quality"].get("license", record_license)
        if record_license == "denied":
            return ["license_denied"]
        return []
    if evidence:
        return []
    if not license_value or license_value in {"UNKNOWN", "unknown"}:
        return ["missing_license"]
    return ["license_not_allowed"]


def _contamination_reasons(record, entry):
    # The trusted source-index entry, not record self-report, is authoritative.
    if not isinstance(entry, Mapping):
        return ["missing_contamination_evidence"]
    contamination = entry.get("contamination")
    if contamination is None and isinstance(entry.get("quality"), Mapping):
        contamination = entry["quality"].get("contamination")
    evidence = (entry.get("contamination_evidence")
                or entry.get("decontamination_receipt")
                or entry.get("exclusion_table_sha256"))
    reasons = []
    if contamination in {"excluded", "dirty", "contaminated", "blocked"}:
        reasons.append("contamination_excluded")
    elif not (contamination == "clean" or evidence):
        if contamination in {"unknown", "UNKNOWN", "unverified", None, ""}:
            reasons.append("missing_contamination_evidence")
        else:
            reasons.append("contamination_not_clear")
    if contamination == "clean" and isinstance(record, Mapping):
        record_contamination = record.get("contamination")
        if isinstance(record.get("quality"), Mapping):
            record_contamination = record["quality"].get("contamination", record_contamination)
        if record_contamination in {"excluded", "dirty", "contaminated", "blocked"}:
            reasons.append("contamination_excluded")
    identities = []
    for source in (entry, record):
        if not isinstance(source, Mapping):
            continue
        identities.extend(structured_identities(
            source.get("lineage", []), source.get("clone_hashes", []),
            [source.get("task_family")], source.get("source_refs", []),
            source.get("identities", [])))
    if identities:
        try:
            if _exclusion_table().matches(identities):
                reasons.append("contamination_excluded")
        except Exception:
            reasons.append("missing_contamination_evidence")
    return reasons


def _versions_reasons(record, entry):
    # The sidecar is authoritative for view versions.  A legacy task_record's
    # seven-key versions dict is validated by its own closed Schema and must
    # not be misread as a malformed view-version record.
    versions = entry.get("versions") if isinstance(entry, Mapping) else None
    if not isinstance(versions, Mapping):
        view_like = (
            (isinstance(entry, Mapping) and (
                entry.get("kind") == VIEW_RECORD_KIND or "view_ref" in entry
                or "view_digest" in entry))
            or (isinstance(record, Mapping) and (
                record.get("kind") == VIEW_RECORD_KIND
                and "purpose" in record and "versions" not in record))
        )
        return ["missing_versions"] if view_like else []
    missing = []
    for key in ("mode", "profile", "template", "policy", "catalog"):
        if not isinstance(versions.get(key), str) or not versions[key].strip():
            missing.append(key)
    if not ((isinstance(versions.get("code"), str) and versions["code"].strip())
            or (isinstance(versions.get("code_digest"), str) and versions["code_digest"].strip())):
        missing.append("code")
    if missing:
        return ["incomplete_versions:" + ",".join(missing)]
    return []


def _arm_disallowed(arm):
    if not isinstance(arm, str) or not arm.strip():
        return None
    lowered = arm.lower()
    experiment_tokens = ("cross_language", "cross-language", "probe", "mutant",
                         "benchmark", "compiler", "debug", "experiment")
    if any(token in lowered for token in experiment_tokens) or arm in {
            "N", "D", "T", "SHARED-L1", "shared_l1"}:
        return "arm_not_admitted:" + arm
    return None


def _disallowed_entry(entry):
    if not isinstance(entry, Mapping):
        return True, "invalid_source_index_entry"
    if entry.get("training_eligible") is True:
        return True, "forged_training_eligible"
    purpose = entry.get("purpose")
    if isinstance(purpose, str) and purpose.strip() and purpose not in TRAINING_ALLOWED_PURPOSES:
        if "cross_language" in purpose.lower() or purpose in {"cross-language-probe"}:
            return True, "cross_language_probe_excluded"
        return True, f"purpose_not_admitted:{purpose}"
    arm_reason = _arm_disallowed(entry.get("arm"))
    if arm_reason:
        return True, arm_reason
    return False, None


def admit_view(record: dict, manifest: dict) -> list[str]:
    """Return training rejection reasons for one record against a trusted view index.

    The manifest is the trusted source index (sidecar keyed by ``record_id``).
    A missing index, missing entry, forged eligibility, non-training purpose
    (including ``cross_language_probe``), missing parent/license/contamination
    evidence, replay, or a record sharing a group with an experiment entry all
    produce explicit rejection reasons.  An empty list means this view-lineage
    gate raised no objection; the caller still applies its existing formal
    admission/quality rules.
    """

    reasons = []
    if not isinstance(record, Mapping):
        return ["invalid_record"]
    if manifest is None:
        return ["missing_source_index"]
    if isinstance(manifest, Mapping) and manifest.get("trusted") is False:
        reasons.append("source_index_untrusted")
    reasons.extend(_manifest_digest_reasons(manifest))
    entries, entry_errors = _manifest_entries(manifest)
    reasons.extend(entry_errors)
    if not isinstance(entries, Mapping) or not entries:
        if "missing_source_index" not in reasons:
            reasons.append("missing_source_index")
        return list(dict.fromkeys(reasons))

    record_id = record.get("record_id") or record.get("id")
    if not isinstance(record_id, str) or not record_id:
        reasons.append("missing_record_id")
        return list(dict.fromkeys(reasons))
    resolved_id, entry = _resolve_manifest_entry(entries, record_id, manifest)
    if resolved_id is None or entry is None:
        reasons.append("missing_source_index_entry")
        return list(dict.fromkeys(reasons))
    if not isinstance(entry, Mapping):
        reasons.append("invalid_source_index_entry")
        return list(dict.fromkeys(reasons))

    for source in (record, entry):
        if isinstance(source, Mapping) and (
                source.get("kind") == VIEW_RECORD_KIND or "view_ref" in source):
            missing_view = [field for field in VIEW_REQUIRED_FIELDS if field not in source]
            if missing_view:
                reasons.append("missing_view_field:" + ",".join(missing_view))

    # The sidecar/index is authoritative; a record cannot self-certify a
    # different purpose, eligibility or view digest.
    record_eligible = record.get("training_eligible")
    entry_eligible = entry.get("training_eligible")
    if record_eligible is True or entry_eligible is True:
        reasons.append("forged_training_eligible")
    elif record_eligible is not None and record_eligible is not False:
        reasons.append("invalid_training_eligible")
    elif entry_eligible is not None and entry_eligible is not False:
        reasons.append("invalid_training_eligible")
    elif entry_eligible is not False:
        reasons.append("missing_training_eligible")

    record_purpose = record.get("purpose")
    entry_purpose = entry.get("purpose")
    purpose = entry_purpose
    if not isinstance(entry_purpose, str) or not entry_purpose.strip():
        reasons.append("missing_purpose")
        purpose = record_purpose
    if not isinstance(purpose, str) or not purpose.strip():
        if "missing_purpose" not in reasons:
            reasons.append("missing_purpose")
    elif purpose not in TRAINING_ALLOWED_PURPOSES:
        if "cross_language" in purpose.lower() or purpose == "cross-language-probe":
            reasons.append("cross_language_probe_excluded")
        else:
            reasons.append("purpose_not_admitted:" + purpose)
    elif (isinstance(record_purpose, str) and record_purpose.strip()
            and record_purpose != entry_purpose):
        reasons.append("source_index_purpose_mismatch")

    arm = entry.get("arm") if isinstance(entry, Mapping) else None
    if arm is None and isinstance(record, Mapping):
        arm = record.get("arm")
    arm_reason = _arm_disallowed(arm)
    if arm_reason:
        reasons.append(arm_reason)

    # Verify sidecar digest consistency where both sides carry one.
    expected_digest = entry.get("view_digest") or entry.get("record_digest")
    record_digest = record.get("view_digest") or record.get("record_digest")
    if expected_digest and record_digest and expected_digest != record_digest:
        reasons.append("source_index_digest_mismatch")
    if expected_digest and (entry.get("kind") == "lw-view-record" or "view_digest" in entry):
        try:
            if view_record_digest(entry) != expected_digest:
                reasons.append("source_index_digest_mismatch")
        except Exception:
            reasons.append("source_index_digest_mismatch")
    if "view_digest" in record:
        try:
            if view_record_digest(record) != record["view_digest"]:
                reasons.append("record_digest_mismatch")
        except Exception:
            reasons.append("record_digest_mismatch")

    # Parent closure and inheritance (a root may have parent=None, but the
    # parent field itself must be declared).
    has_parent = "parent" in entry or "parent" in record
    parent = entry.get("parent") if "parent" in entry else record.get("parent")
    if not has_parent:
        reasons.append("missing_parent")
    elif parent is not None:
        if not isinstance(parent, str) or not parent.strip():
            reasons.append("invalid_parent")
        elif parent == record_id:
            reasons.append("parent_cycle")
        else:
            seen = {record_id}
            current = parent
            while current is not None:
                if current in seen:
                    reasons.append("parent_cycle")
                    break
                seen.add(current)
                _ancestor_id, ancestor = _resolve_manifest_entry(entries, current, manifest)
                if not isinstance(ancestor, Mapping):
                    reasons.append("missing_parent")
                    break
                bad, reason = _disallowed_entry(ancestor)
                if ancestor.get("training_eligible") is not False:
                    bad = True
                    reason = reason or "forged_training_eligible"
                if bad:
                    reasons.append("parent_not_admitted")
                    if reason:
                        reasons.append(reason)
                    if isinstance(ancestor.get("purpose"), str) and "cross_language" in ancestor["purpose"].lower():
                        reasons.append("cross_language_probe_inherited")
                    break
                expected_parent_digest = entry.get("parent_digest")
                ancestor_digest = ancestor.get("view_digest") or ancestor.get("record_digest")
                if expected_parent_digest and ancestor_digest and expected_parent_digest != ancestor_digest:
                    reasons.append("parent_digest_mismatch")
                    break
                current = ancestor.get("parent")

    # Replay provenance: any replay of an experiment cannot be admitted.
    replay_target, has_replay = _first_present(
        record, entry, ("replay_of", "replayed_from"))
    replay_flag, has_replay_flag = _first_present(record, entry, ("replay", "replayed"))
    if has_replay and replay_target is not None:
        if not isinstance(replay_target, str) or replay_target not in entries:
            reasons.append("missing_replay_target")
        else:
            _replay_id, replay_entry = _resolve_manifest_entry(entries, replay_target, manifest)
            if not isinstance(replay_entry, Mapping):
                reasons.append("missing_replay_target")
            else:
                target_bad, target_reason = _disallowed_entry(replay_entry)
                if target_bad:
                    reasons.append("replay_not_admitted")
                    if target_reason:
                        reasons.append(target_reason)
                    if (isinstance(replay_entry.get("purpose"), str)
                            and "cross_language" in replay_entry["purpose"].lower()):
                        reasons.append("cross_language_probe_inherited")
    if has_replay_flag and replay_flag is True:
        reasons.append("replay_not_admitted")

    reasons.extend(_license_reasons(record, entry))
    reasons.extend(_contamination_reasons(record, entry))
    reasons.extend(_versions_reasons(record, entry))

    # Cross-arm group contamination must be evaluated over the whole trusted
    # index, not just the records present in this export call.
    record_keys = _identity_keys(record, entry)
    record_invocation = (
        entry.get("run") if isinstance(entry, Mapping) else None,
        entry.get("invocation") if isinstance(entry, Mapping) else None,
        entry.get("node") if isinstance(entry, Mapping) else None,
    )
    for other_id, other_entry in entries.items():
        if other_id == record_id or not isinstance(other_entry, Mapping):
            continue
        other_bad, other_reason = _disallowed_entry(other_entry)
        if other_entry.get("training_eligible") is True:
            other_bad = True
        if not other_bad:
            continue
        other_keys = _identity_keys(None, other_entry)
        same_group = bool(record_keys & other_keys)
        other_invocation = (
            other_entry.get("run"), other_entry.get("invocation"), other_entry.get("node"),
        )
        same_invocation = (record_invocation[0] is not None
                           and record_invocation[0] == other_invocation[0]
                           and record_invocation[1] is not None
                           and record_invocation[1] == other_invocation[1]
                           and record_invocation[2] == other_invocation[2])
        if same_group or same_invocation:
            reasons.append("cross_arm_same_group")
            if other_reason == "cross_language_probe_excluded" or (
                    isinstance(other_entry.get("purpose"), str)
                    and "cross_language" in other_entry["purpose"].lower()):
                reasons.append("cross_language_probe_same_group")
            if same_invocation:
                reasons.append("replay_conflict")

    # Manifest-level group declarations are also trusted exclusions.
    groups = manifest.get("groups") if isinstance(manifest, Mapping) else None
    if isinstance(groups, Mapping):
        candidate_groups = set()
        for source in (record, entry):
            if isinstance(source, Mapping):
                group = source.get("group")
                if isinstance(group, str) and group:
                    candidate_groups.add(group)
        for group_id in candidate_groups:
            group_entry = groups.get(group_id)
            if isinstance(group_entry, Mapping):
                bad, _reason = _disallowed_entry(group_entry)
                if group_entry.get("training_eligible") is True:
                    bad = True
                if bad:
                    reasons.append("cross_arm_same_group")

    # De-duplicate while preserving priority order.
    return list(dict.fromkeys(reasons))
