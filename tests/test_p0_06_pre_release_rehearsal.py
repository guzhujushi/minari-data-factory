"""Offline deterministic tests for P0-06 pre-release rehearsal.

All inputs are local in-memory fixtures.  The tests make no network, model or
teacher API call, never read ``.env`` or secrets, and never touch
``reports/data_factory/runs/``.  Every rehearsal value keeps
``training_eligible=False`` and both formal switches closed.
"""
from __future__ import annotations

import copy
import json
import unittest

from data_factory import pre_release_rehearsal as rehearsal
from data_factory.common.schema import canonical, digest
from data_factory.language_adapters.python import (
    python_profile_description,
    register_python_profile,
    select_python,
)
from data_factory.profile_registry import Registry

EXPECTED_BUCKETS = {
    "legacy_usable": 2,
    "reprojection_only": 1,
    "reverify_required": 2,
    "resample_required": 1,
    "quarantined": 1,
}
EXPECTED_TOTALS = {
    "samples": 4,
    "prompt_tokens": 21,
    "completion_tokens": 9,
    "total_tokens": 30,
    "token_cost": 6,
}
APPROVED_REVIEW = {
    "decision": "APPROVED",
    "rehearsal_only": True,
    "reviewer": "fixture-human",
    "review_ref": "fixture-review-1",
}


def make_selection():
    description = python_profile_description()
    registry = Registry()
    register_python_profile(registry)
    snapshot = {
        "repo": "repo:p0-06-fixture",
        "commit": "c" * 40,
        "blobs": {"pkg/fixture.py": "b" * 64},
        "build_targets": {
            "p0-06-target": {
                "paths": ["pkg/fixture.py"],
                "profile_id": description.profile_id,
                "revision": description.revision,
                "language": description.language,
                "language_version": description.language_version,
                "toolchain_version": "CPython 3.12.16",
                "dependency_digest": "d" * 64,
                "build_digest": "1" * 64,
                "rules_digest": description.rules_digest,
                "scope_ref": "scope:p0-06",
                "build_ref": "manifest:p0-06",
                "evidence_refs": ["manifest:p0-06"],
            },
        },
    }
    return select_python(registry, snapshot, "pkg/fixture.py", "p0-06-target")


def make_legacy_rows():
    specs = (
        ("legacy:usable-a", "旧版可用"),
        ("legacy:usable-b", "旧版可用"),
        ("legacy:reproject", "仅重投影"),
        ("legacy:reverify-a", "待复验"),
        ("legacy:reverify-b", "待复验"),
        ("legacy:resample", "需重采"),
        ("legacy:quarantine", "隔离"),
    )
    return [
        {
            "record_id": record_id,
            "bucket": bucket,
            "golden": index < 2,
            "legacy_fact": {
                "visible_facts": [f"fact:{record_id}"],
                "plan": [f"plan:{record_id}"],
                "labels": ["fixture-label"],
                "evidence": [f"evidence:{record_id}"],
            },
            "supervision_spans": [[0, 4]],
        }
        for index, (record_id, bucket) in enumerate(specs)
    ]


def make_cost_items():
    return [
        {
            "bucket": "旧版可用",
            "pipeline": "completion",
            "samples": 2,
            "prompt_tokens": 10,
            "completion_tokens": 4,
            "token_cost": 3,
        },
        {
            "bucket": "仅重投影",
            "pipeline": "completion",
            "samples": 1,
            "prompt_tokens": 6,
            "completion_tokens": 2,
            "token_cost": 2,
        },
        {
            "bucket": "旧版可用",
            "pipeline": "repair",
            "samples": 1,
            "prompt_tokens": 5,
            "completion_tokens": 3,
            "token_cost": 1,
        },
    ]


def refresh_entry_digests(entry):
    manifest = entry["manifest"]
    row = entry["row"]
    manifest["row_digest"] = digest(row)
    manifest["row_content_key"] = row["content_key"]
    content = {
        key: value for key, value in manifest.items()
        if key != "manifest_digest"
    }
    manifest["manifest_digest"] = digest(content)


class RehearsalBase(unittest.TestCase):
    def setUp(self):
        self.selection = make_selection()
        self.legacy_rows = make_legacy_rows()
        self.migrated = rehearsal.migrate_legacy_rows(
            self.legacy_rows, selection=self.selection,
        )
        self.release = rehearsal.build_dry_run_manifest(
            self.migrated["derived_rows"],
            release_id="rel-v1",
            selection=self.selection,
        )

    def check_closed(self, payload):
        self.assertIs(payload["training_eligible"], False)
        self.assertIs(payload["production_enabled"], False)
        self.assertIs(payload["formal_export_enabled"], False)

    def check_result_flags(self, result):
        self.assertIs(result["training_eligible"], False)
        self.assertIs(result["production_enabled"], False)
        self.assertIs(result["formal_export_enabled"], False)
        self.assertIs(result["dry_run"], True)


class MigrationAndExportTests(RehearsalBase):
    def test_migration_counts_read_only_and_idempotent(self):
        original = copy.deepcopy(self.legacy_rows)
        first = rehearsal.migrate_legacy_rows(
            self.legacy_rows, selection=self.selection,
        )
        second = rehearsal.migrate_legacy_rows(
            self.legacy_rows, selection=self.selection,
        )
        self.assertEqual(first["bucket_counts"], EXPECTED_BUCKETS)
        self.assertEqual(
            list(first["bucket_counts"]), list(rehearsal.BUCKET_ORDER),
        )
        self.assertEqual(
            first["bucket_labels"],
            {
                "legacy_usable": "旧版可用",
                "reprojection_only": "仅重投影",
                "reverify_required": "待复验",
                "resample_required": "需重采",
                "quarantined": "隔离",
            },
        )
        self.assertEqual(first["sample_count"], 7)
        self.assertIs(first["read_only_input"], True)
        self.check_closed(first)
        self.assertEqual(self.legacy_rows, original)
        self.assertEqual(first["content_key"], second["content_key"])
        self.assertEqual(len(first["content_key"]), 64)
        self.assertEqual(first["derived_rows"], second["derived_rows"])
        by_id = {row["record_id"]: row for row in first["derived_rows"]}
        row = by_id["legacy:usable-a"]
        self.assertEqual(row["bucket"], "legacy_usable")
        self.assertEqual(row["bucket_label"], "旧版可用")
        self.assertEqual(
            row["profile_binding"]["selection_digest"],
            self.selection.selection_digest,
        )
        self.assertEqual(len(row["content_key"]), 64)
        self.assertIs(row["training_eligible"], False)
        self.assertIs(row["production_enabled"], False)
        self.assertIs(row["formal_export_enabled"], False)
        self.assertIs(row["dry_run"], True)
        by_id["legacy:usable-a"]["legacy_fact"]["visible_facts"].append(
            "derived-only-mutation",
        )
        self.assertEqual(self.legacy_rows, original)

    def test_unknown_bucket_rejected_explicitly(self):
        bad_rows = copy.deepcopy(self.legacy_rows)
        bad_rows[0]["bucket"] = "未知桶"
        with self.assertRaises(rehearsal.RehearsalError) as caught:
            rehearsal.migrate_legacy_rows(
                bad_rows, selection=self.selection,
            )
        self.assertEqual(caught.exception.code, "UNKNOWN_BUCKET")
        self.assertEqual(
            caught.exception.details["record_id"], "legacy:usable-a",
        )
        record = rehearsal.run_rehearsal(
            bad_rows,
            selection=self.selection,
            release_id="rel-unknown-bucket",
            cost_items=make_cost_items(),
        )
        self.assertEqual(record["terminal"], "REJECT")
        self.assertEqual(record["conclusion"], "REJECT")
        self.assertIn("UNKNOWN_BUCKET", record["reasons"])
        self.assertEqual(
            record["migration_bucket_counts"],
            {bucket: 0 for bucket in rehearsal.BUCKET_ORDER},
        )
        self.assertIsNone(record["consumption"])
        self.assertEqual(record["consumption_results"], [])
        self.check_closed(record)
        self.assertEqual(record["network_calls"], 0)
        self.assertEqual(record["teacher_calls"], 0)
        json.dumps(record, sort_keys=True)

    def test_dry_run_export_and_consume_all_rows_pass(self):
        self.assertEqual(self.release["release_id"], "rel-v1")
        self.assertEqual(self.release["line_count"], 7)
        self.assertEqual(len(self.release["rows"]), 7)
        expected_order = [
            "legacy:quarantine",
            "legacy:reproject",
            "legacy:resample",
            "legacy:reverify-a",
            "legacy:reverify-b",
            "legacy:usable-a",
            "legacy:usable-b",
        ]
        self.assertEqual(
            [entry["manifest"]["record_id"] for entry in self.release["rows"]],
            expected_order,
        )
        for entry in self.release["rows"]:
            manifest = entry["manifest"]
            row = entry["row"]
            self.assertEqual(len(manifest["manifest_digest"]), 64)
            self.assertEqual(manifest["row_digest"], digest(row))
            self.assertEqual(manifest["row_content_key"], row["content_key"])
            self.assertEqual(
                manifest["selection_digest"], self.selection.selection_digest,
            )
            self.assertIs(manifest["training_eligible"], False)
            self.assertIs(manifest["production_enabled"], False)
            self.assertIs(manifest["formal_export_enabled"], False)
        consumed = rehearsal.consume_dry_run_manifest(
            self.release, selection=self.selection,
        )
        self.assertEqual(consumed["status"], "PASS")
        self.assertEqual(consumed["code"], "DRY_RUN_CONSUMED")
        self.assertEqual(consumed["consumed"], 7)
        self.assertEqual(consumed["rejected"], 0)
        self.assertEqual(consumed["rejected_row_ids"], [])
        self.assertEqual(
            [item["status"] for item in consumed["results"]],
            ["PASS"] * 7,
        )
        self.assertEqual(
            {item["code"] for item in consumed["results"]},
            {"DRY_RUN_ROW_CONSUMED"},
        )
        for item in consumed["results"]:
            self.check_result_flags(item)
        self.check_closed(consumed)
        jsonl = rehearsal.serialize_dry_run_manifest(self.release)
        self.assertEqual(len(jsonl.splitlines()), 7)
        from_jsonl = rehearsal.consume_dry_run_jsonl(
            jsonl, selection=self.selection,
        )
        self.assertEqual(from_jsonl["status"], "PASS")
        self.assertEqual(from_jsonl["consumed"], 7)
        self.assertEqual(from_jsonl["rejected"], 0)
        self.check_closed(from_jsonl)

    def test_single_row_tamper_rejects_only_that_row(self):
        tampered = copy.deepcopy(self.release)
        target_id = tampered["rows"][2]["manifest"]["record_id"]
        tampered["rows"][2]["row"]["legacy_fact"]["visible_facts"].append(
            "tampered-row",
        )
        result = rehearsal.consume_dry_run_manifest(
            tampered, selection=self.selection,
        )
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["code"], "DRY_RUN_REJECTED")
        self.assertEqual(result["consumed"], 6)
        self.assertEqual(result["rejected"], 1)
        self.assertEqual(result["rejected_row_ids"], [target_id])
        by_id = {item["record_id"]: item for item in result["results"]}
        self.assertEqual(by_id[target_id]["status"], "REJECT")
        self.assertEqual(by_id[target_id]["code"], "ROW_DIGEST_MISMATCH")
        for record_id, item in by_id.items():
            if record_id != target_id:
                self.assertEqual(item["status"], "PASS")
            self.check_result_flags(item)

        digest_tampered = copy.deepcopy(self.release)
        digest_target = digest_tampered["rows"][4]["manifest"]["record_id"]
        digest_tampered["rows"][4]["manifest"]["manifest_digest"] = "0" * 64
        digest_result = rehearsal.consume_dry_run_manifest(
            digest_tampered, selection=self.selection,
        )
        self.assertEqual(digest_result["status"], "REJECT")
        self.assertEqual(digest_result["consumed"], 6)
        self.assertEqual(digest_result["rejected"], 1)
        self.assertEqual(digest_result["rejected_row_ids"], [digest_target])
        digest_by_id = {
            item["record_id"]: item for item in digest_result["results"]
        }
        self.assertEqual(
            digest_by_id[digest_target]["code"], "MANIFEST_DIGEST_MISMATCH",
        )

    def test_profile_binding_and_policy_flip_tampering_rejected(self):
        binding_case = copy.deepcopy(self.release)
        binding_target = binding_case["rows"][1]["manifest"]["record_id"]
        binding_case["rows"][1]["row"]["profile_binding"]["profile_ref"] = (
            "p" + "0" * 32
        )
        refresh_entry_digests(binding_case["rows"][1])
        binding_result = rehearsal.consume_dry_run_manifest(
            binding_case, selection=self.selection,
        )
        self.assertEqual(binding_result["status"], "REJECT")
        self.assertEqual(binding_result["consumed"], 6)
        self.assertEqual(binding_result["rejected"], 1)
        self.assertEqual(binding_result["rejected_row_ids"], [binding_target])
        binding_by_id = {
            item["record_id"]: item for item in binding_result["results"]
        }
        self.assertEqual(
            binding_by_id[binding_target]["code"], "PROFILE_BINDING_MISMATCH",
        )

        training_case = copy.deepcopy(self.release)
        training_target = training_case["rows"][2]["manifest"]["record_id"]
        training_case["rows"][2]["row"]["training_eligible"] = True
        refresh_entry_digests(training_case["rows"][2])
        training_result = rehearsal.consume_dry_run_manifest(
            training_case, selection=self.selection,
        )
        self.assertEqual(training_result["consumed"], 6)
        self.assertEqual(training_result["rejected_row_ids"], [training_target])
        training_by_id = {
            item["record_id"]: item for item in training_result["results"]
        }
        self.assertEqual(
            training_by_id[training_target]["code"],
            "TRAINING_ELIGIBLE_FORBIDDEN",
        )

        production_case = copy.deepcopy(self.release)
        production_target = production_case["rows"][3]["manifest"]["record_id"]
        production_case["rows"][3]["manifest"]["production_enabled"] = True
        refresh_entry_digests(production_case["rows"][3])
        production_result = rehearsal.consume_dry_run_manifest(
            production_case, selection=self.selection,
        )
        self.assertEqual(production_result["consumed"], 6)
        self.assertEqual(
            production_result["rejected_row_ids"], [production_target],
        )
        self.assertEqual(
            production_result["results"][3]["code"], "FORMAL_SWITCH_FORBIDDEN",
        )

        formal_case = copy.deepcopy(self.release)
        formal_target = formal_case["rows"][4]["manifest"]["record_id"]
        formal_case["rows"][4]["row"]["formal_export_enabled"] = True
        refresh_entry_digests(formal_case["rows"][4])
        formal_result = rehearsal.consume_dry_run_manifest(
            formal_case, selection=self.selection,
        )
        self.assertEqual(formal_result["consumed"], 6)
        self.assertEqual(formal_result["rejected_row_ids"], [formal_target])
        self.assertEqual(
            formal_result["results"][4]["code"], "FORMAL_SWITCH_FORBIDDEN",
        )
        for item in formal_result["results"]:
            self.check_result_flags(item)


class RetractionTests(RehearsalBase):
    def test_retract_release_rejects_consumption_and_preserves_history(self):
        ledger = rehearsal.ReleaseLedger()
        registered = ledger.register(self.release)
        self.assertEqual(registered["accepted"], True)
        self.assertEqual(registered["code"], "RELEASE_REGISTERED")
        self.assertEqual(ledger.release_count, 1)
        self.assertEqual(ledger.history_entries, 1)
        original_release = copy.deepcopy(self.release)
        retraction = ledger.retract_release(
            "rel-v1", reason="fixture contamination",
        )
        self.assertEqual(retraction["accepted"], True)
        self.assertEqual(retraction["code"], "RELEASE_RETRACTED")
        self.assertEqual(retraction["reason"], "fixture contamination")
        snapshot = ledger.snapshot()
        self.assertEqual(len(snapshot["releases"]), 1)
        self.assertEqual(snapshot["releases"][0], original_release)
        self.assertEqual(ledger.get_release("rel-v1"), original_release)
        self.assertEqual(len(snapshot["history"]), 2)
        self.assertEqual(
            [item["event"] for item in snapshot["history"]],
            ["REGISTER_RELEASE", "RETRACT_RELEASE"],
        )
        self.assertEqual(
            snapshot["history"][1]["reason"], "fixture contamination",
        )
        consumed = ledger.consume("rel-v1", selection=self.selection)
        self.assertEqual(consumed["status"], "REJECT")
        self.assertEqual(consumed["code"], "RELEASE_RETRACTED")
        self.assertEqual(consumed["consumed"], 0)
        self.assertEqual(consumed["rejected"], 7)
        self.assertEqual(len(consumed["results"]), 7)
        for item in consumed["results"]:
            self.assertEqual(item["status"], "REJECT")
            self.assertEqual(item["code"], "RELEASE_RETRACTED")
            self.assertIn("fixture contamination", item["reason"])
            self.check_result_flags(item)
        self.assertEqual(
            consumed["retraction"]["reason"], "fixture contamination",
        )
        self.assertEqual(consumed["history_entries"], 2)
        self.assertEqual(ledger.release_count, 1)
        self.assertEqual(ledger.history_entries, 2)

    def test_retract_row_rejects_only_that_row_and_preserves_history(self):
        ledger = rehearsal.ReleaseLedger()
        ledger.register(self.release)
        original_release = copy.deepcopy(self.release)
        target_id = "legacy:reproject"
        retraction = ledger.retract_row(
            "rel-v1", target_id, reason="row evidence mismatch",
        )
        self.assertEqual(retraction["accepted"], True)
        self.assertEqual(retraction["code"], "ROW_RETRACTED")
        self.assertEqual(retraction["release_id"], "rel-v1")
        self.assertEqual(retraction["row_id"], target_id)
        self.assertEqual(retraction["reason"], "row evidence mismatch")
        snapshot = ledger.snapshot()
        self.assertEqual(snapshot["releases"][0], original_release)
        self.assertEqual(len(snapshot["history"]), 2)
        self.assertEqual(snapshot["history"][1]["event"], "RETRACT_ROW")
        self.assertEqual(
            snapshot["history"][1]["reason"], "row evidence mismatch",
        )
        self.assertEqual(
            snapshot["row_retractions"],
            [{
                "release_id": "rel-v1",
                "row_id": target_id,
                "event_id": 2,
                "reason": "row evidence mismatch",
            }],
        )
        consumed = ledger.consume("rel-v1", selection=self.selection)
        self.assertEqual(consumed["status"], "REJECT")
        self.assertEqual(consumed["code"], "ROW_RETRACTED")
        self.assertEqual(consumed["consumed"], 6)
        self.assertEqual(consumed["rejected"], 1)
        self.assertEqual(consumed["rejected_row_ids"], [target_id])
        by_id = {item["record_id"]: item for item in consumed["results"]}
        self.assertEqual(by_id[target_id]["status"], "REJECT")
        self.assertEqual(by_id[target_id]["code"], "ROW_RETRACTED")
        self.assertIn("row evidence mismatch", by_id[target_id]["reason"])
        for record_id, item in by_id.items():
            if record_id != target_id:
                self.assertEqual(item["status"], "PASS")
        self.assertEqual(consumed["retraction"]["type"], "row")
        self.assertEqual(consumed["history_entries"], 2)

    def test_retract_unknown_or_ambiguous_target_rejected(self):
        ledger = rehearsal.ReleaseLedger()
        ledger.register(self.release)
        original_release = copy.deepcopy(self.release)
        unknown_release = ledger.retract_release(
            "missing-release", reason="no guess",
        )
        self.assertEqual(unknown_release["accepted"], False)
        self.assertEqual(unknown_release["code"], "UNKNOWN_RELEASE")
        unknown_row = ledger.retract_row(
            "rel-v1", "missing-row", reason="no guess",
        )
        self.assertEqual(unknown_row["accepted"], False)
        self.assertEqual(unknown_row["code"], "UNKNOWN_ROW")
        unknown_target = ledger.retract("missing-target", reason="no guess")
        self.assertEqual(unknown_target["accepted"], False)
        self.assertEqual(
            unknown_target["code"], "UNKNOWN_RETRACTION_TARGET",
        )
        consumed_unknown = ledger.consume(
            "missing-release", selection=self.selection,
        )
        self.assertEqual(consumed_unknown["status"], "REJECT")
        self.assertEqual(consumed_unknown["code"], "UNKNOWN_RELEASE")
        self.assertEqual(consumed_unknown["results"], [])
        self.assertEqual(ledger.release_count, 1)
        self.assertEqual(ledger.history_entries, 1)
        self.assertEqual(ledger.get_release("rel-v1"), original_release)

        second = rehearsal.build_dry_run_manifest(
            self.migrated["derived_rows"],
            release_id="rel-v2",
            selection=self.selection,
            previous_release_id="rel-v1",
        )
        ledger.register(second)
        history_before = ledger.history_entries
        ambiguous = ledger.retract("legacy:usable-a", reason="must not guess")
        self.assertEqual(ambiguous["accepted"], False)
        self.assertEqual(ambiguous["code"], "AMBIGUOUS_ROW_TARGET")
        self.assertEqual(
            ambiguous["candidate_releases"], ["rel-v1", "rel-v2"],
        )
        self.assertEqual(ledger.history_entries, history_before)


class RollbackAndCostTests(RehearsalBase):
    def test_rollback_uses_previous_release_with_valid_evidence(self):
        previous = rehearsal.build_dry_run_manifest(
            self.migrated["derived_rows"],
            release_id="rel-v0",
            selection=self.selection,
            evidence_valid=True,
        )
        current = rehearsal.build_dry_run_manifest(
            self.migrated["derived_rows"],
            release_id="rel-v2",
            selection=self.selection,
            previous_release_id="rel-v0",
            evidence_valid=True,
        )
        ledger = rehearsal.ReleaseLedger()
        ledger.register(previous)
        ledger.register(current)
        retracted = ledger.retract_release(
            "rel-v2", reason="current release withdrew",
        )
        self.assertEqual(retracted["code"], "RELEASE_RETRACTED")
        rolled = ledger.rollback_previous(
            "rel-v2", reason="fallback to still-evidenced release",
        )
        self.assertEqual(rolled["accepted"], True)
        self.assertEqual(rolled["status"], "PASS")
        self.assertEqual(rolled["code"], "ROLLBACK_SELECTED")
        self.assertEqual(rolled["release_id"], "rel-v0")
        self.assertEqual(rolled["from_release_id"], "rel-v2")
        self.assertEqual(
            rolled["reason"], "fallback to still-evidenced release",
        )
        fallback = ledger.consume(
            rolled["release_id"], selection=self.selection,
        )
        self.assertEqual(fallback["status"], "PASS")
        self.assertEqual(fallback["code"], "DRY_RUN_CONSUMED")
        self.assertEqual(fallback["consumed"], 7)
        self.assertEqual(fallback["rejected"], 0)
        snapshot = ledger.snapshot()
        self.assertEqual(len(snapshot["releases"]), 2)
        self.assertEqual(len(snapshot["history"]), 4)
        self.assertEqual(
            [item["event"] for item in snapshot["history"]],
            ["REGISTER_RELEASE", "REGISTER_RELEASE",
             "RETRACT_RELEASE", "ROLLBACK"],
       )
        self.check_closed(fallback)

        invalid_previous = rehearsal.build_dry_run_manifest(
            self.migrated["derived_rows"],
            release_id="rel-bad",
            selection=self.selection,
            evidence_valid=False,
        )
        current_after_bad = rehearsal.build_dry_run_manifest(
            self.migrated["derived_rows"],
            release_id="rel-v3",
            selection=self.selection,
            previous_release_id="rel-bad",
            evidence_valid=True,
        )
        ledger2 = rehearsal.ReleaseLedger()
        ledger2.register(invalid_previous)
        ledger2.register(current_after_bad)
        no_fallback = ledger2.rollback_previous("rel-v3", reason="none")
        self.assertEqual(no_fallback["accepted"], False)
        self.assertEqual(no_fallback["code"], "NO_VALID_FALLBACK")

    def test_cost_ledger_reconciles_by_bucket_and_pipeline(self):
        result = rehearsal.reconcile_cost_ledger(
            make_cost_items(), declared_totals=dict(EXPECTED_TOTALS),
        )
        self.assertEqual(result["accepted"], True)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["code"], "COST_RECONCILED")
        self.assertEqual(result["totals"], EXPECTED_TOTALS)
        self.assertEqual(result["declared_totals"], EXPECTED_TOTALS)
        self.assertEqual(result["entry_count"], 3)
        self.assertEqual(result["network_calls"], 0)
        self.assertEqual(result["teacher_calls"], 0)
        self.check_closed(result)
        self.assertEqual(
            result["by_bucket"],
            {
                "legacy_usable": {
                    "samples": 3, "prompt_tokens": 15,
                    "completion_tokens": 7, "total_tokens": 22,
                    "token_cost": 4,
                },
                "reprojection_only": {
                    "samples": 1, "prompt_tokens": 6,
                    "completion_tokens": 2, "total_tokens": 8,
                    "token_cost": 2,
                },
                "reverify_required": {
                    "samples": 0, "prompt_tokens": 0,
                    "completion_tokens": 0, "total_tokens": 0,
                    "token_cost": 0,
                },
                "resample_required": {
                    "samples": 0, "prompt_tokens": 0,
                    "completion_tokens": 0, "total_tokens": 0,
                    "token_cost": 0,
                },
                "quarantined": {
                    "samples": 0, "prompt_tokens": 0,
                    "completion_tokens": 0, "total_tokens": 0,
                    "token_cost": 0,
                },
            },
        )
        self.assertEqual(
            result["by_pipeline"],
            {
                "completion": {
                    "samples": 3, "prompt_tokens": 16,
                    "completion_tokens": 6, "total_tokens": 22,
                    "token_cost": 5,
                },
                "repair": {
                    "samples": 1, "prompt_tokens": 5,
                    "completion_tokens": 3, "total_tokens": 8,
                    "token_cost": 1,
                },
            },
        )
        self.assertEqual(
            result["by_bucket_pipeline"],
            {
                "legacy_usable/completion": {
                    "samples": 2, "prompt_tokens": 10,
                    "completion_tokens": 4, "total_tokens": 14,
                    "token_cost": 3,
                },
                "legacy_usable/repair": {
                    "samples": 1, "prompt_tokens": 5,
                    "completion_tokens": 3, "total_tokens": 8,
                    "token_cost": 1,
                },
                "reprojection_only/completion": {
                    "samples": 1, "prompt_tokens": 6,
                    "completion_tokens": 2, "total_tokens": 8,
                    "token_cost": 2,
                },
            },
        )

    def test_cost_ledger_mismatch_negative_and_unknown_bucket_rejected(self):
        mismatch_totals = dict(EXPECTED_TOTALS, token_cost=7)
        mismatch = rehearsal.reconcile_cost_ledger(
            make_cost_items(), declared_totals=mismatch_totals,
        )
        self.assertEqual(mismatch["accepted"], False)
        self.assertEqual(mismatch["status"], "REJECT")
        self.assertEqual(mismatch["code"], "COST_TOTAL_MISMATCH")
        self.assertEqual(mismatch["totals"], EXPECTED_TOTALS)
        self.assertEqual(
            mismatch["details"]["mismatches"],
            [{"field": "token_cost", "declared": 7, "computed": 6}],
        )
        self.check_closed(mismatch)

        negative_items = make_cost_items()
        negative_items[0]["token_cost"] = -1
        negative = rehearsal.reconcile_cost_ledger(negative_items)
        self.assertEqual(negative["accepted"], False)
        self.assertEqual(negative["code"], "NEGATIVE_COST")
        self.assertEqual(negative["details"]["field"], "token_cost")
        self.assertEqual(negative["details"]["value"], -1)

        negative_tokens = make_cost_items()
        negative_tokens[1]["prompt_tokens"] = -2
        negative_token_result = rehearsal.reconcile_cost_ledger(negative_tokens)
        self.assertEqual(negative_token_result["code"], "NEGATIVE_COST")

        unknown_items = make_cost_items()
        unknown_items[0]["bucket"] = "未知桶"
        unknown = rehearsal.reconcile_cost_ledger(unknown_items)
        self.assertEqual(unknown["accepted"], False)
        self.assertEqual(unknown["code"], "UNKNOWN_BUCKET")
        self.assertEqual(unknown["details"]["bucket"], "未知桶")
        self.check_closed(unknown)


class HumanReviewAndRecordTests(RehearsalBase):
    def test_without_human_review_rehearsal_is_pending_and_closed(self):
        review = rehearsal.evaluate_human_review(None)
        self.assertEqual(review["status"], "PENDING_HUMAN_REVIEW")
        self.assertEqual(review["code"], "HUMAN_REVIEW_PENDING")
        self.assertEqual(review["recorded"], False)
        self.assertEqual(review["rehearsal_approval"], False)
        self.assertEqual(review["effective_production_approval"], False)
        self.check_closed(review)
        record = rehearsal.run_rehearsal(
            self.legacy_rows,
            selection=self.selection,
            release_id="rel-pending",
            cost_items=make_cost_items(),
        )
        self.assertEqual(record["terminal"], "PENDING")
        self.assertEqual(record["conclusion"], "PENDING_HUMAN_REVIEW")
        self.assertEqual(record["reasons"], ["PENDING_HUMAN_REVIEW"])
        self.assertEqual(record["stage_errors"], [])
        self.assertEqual(record["migration_bucket_counts"], EXPECTED_BUCKETS)
        self.assertEqual(record["consumption"]["status"], "PASS")
        self.assertEqual(record["consumption"]["consumed"], 7)
        self.assertEqual(len(record["consumption_results"]), 7)
        self.assertEqual(
            {item["status"] for item in record["consumption_results"]},
            {"PASS"},
        )
        self.assertEqual(record["cost_ledger"]["accepted"], True)
        self.assertEqual(record["cost_ledger"]["totals"], EXPECTED_TOTALS)
        self.assertEqual(
            record["human_review"]["status"], "PENDING_HUMAN_REVIEW",
        )
        self.assertIs(record["retraction"]["performed"], False)
        self.assertIs(record["rollback"]["performed"], False)
        self.assertEqual(record["network_calls"], 0)
        self.assertEqual(record["teacher_calls"], 0)
        self.check_closed(record)
        json.dumps(record, sort_keys=True)

    def test_rehearsal_approval_is_rehearsal_only_and_closed(self):
        review = rehearsal.evaluate_human_review(APPROVED_REVIEW)
        self.assertEqual(review["status"], "REHEARSAL_APPROVED")
        self.assertEqual(review["code"], "REHEARSAL_APPROVAL_RECORDED")
        self.assertEqual(review["recorded"], True)
        self.assertEqual(review["rehearsal_approval"], True)
        self.assertEqual(review["scope"], "rehearsal_only")
        self.assertEqual(review["effective_production_approval"], False)
        self.assertEqual(review["details"]["reviewer"], "fixture-human")
        self.check_closed(review)
        record = rehearsal.run_rehearsal(
            self.legacy_rows,
            selection=self.selection,
            release_id="rel-approved",
            cost_items=make_cost_items(),
            declared_cost_totals=dict(EXPECTED_TOTALS),
            human_review=APPROVED_REVIEW,
        )
        self.assertEqual(record["terminal"], "PASS")
        self.assertEqual(record["conclusion"], "PASS")
        self.assertEqual(record["reasons"], [])
        self.assertEqual(
            record["human_review"]["status"], "REHEARSAL_APPROVED",
        )
        self.assertEqual(
            record["human_review"]["effective_production_approval"], False,
        )
        self.check_closed(record)
        self.check_closed(record["human_review"])
        bad_review = dict(APPROVED_REVIEW, formal_export_enabled=True)
        rejected_review = rehearsal.evaluate_human_review(bad_review)
        self.assertEqual(rejected_review["status"], "REJECT")
        self.assertEqual(
            rejected_review["code"], "FORMAL_SWITCH_FORBIDDEN",
        )
        self.check_closed(rejected_review)
        rejected_record = rehearsal.run_rehearsal(
            self.legacy_rows,
            selection=self.selection,
            release_id="rel-bad-review",
            cost_items=make_cost_items(),
            human_review=bad_review,
        )
        self.assertEqual(rejected_record["terminal"], "REJECT")
        self.assertEqual(rejected_record["conclusion"], "REJECT")
        self.assertIn("FORMAL_SWITCH_FORBIDDEN", rejected_record["reasons"])
        self.check_closed(rejected_record)

    def test_structured_record_with_retraction_and_rollback(self):
        previous = rehearsal.build_dry_run_manifest(
            self.migrated["derived_rows"],
            release_id="rel-v0",
            selection=self.selection,
            evidence_valid=True,
        )
        record = rehearsal.run_rehearsal(
            self.legacy_rows,
            selection=self.selection,
            release_id="rel-v2",
            cost_items=make_cost_items(),
            declared_cost_totals=dict(EXPECTED_TOTALS),
            human_review=APPROVED_REVIEW,
            previous_release=previous,
            retraction={
                "target_type": "release",
                "target_id": "rel-v2",
                "reason": "withdraw rehearsed v2",
            },
        )
        self.assertEqual(record["terminal"], "PASS")
        self.assertEqual(record["conclusion"], "PASS")
        self.assertEqual(record["reasons"], [])
        self.assertEqual(record["stage_errors"], [])
        self.assertEqual(record["migration_bucket_counts"], EXPECTED_BUCKETS)
        self.assertEqual(record["derived_row_count"], 7)
        self.assertEqual(record["manifest_summary"]["release_id"], "rel-v2")
        self.assertEqual(record["manifest_summary"]["line_count"], 7)
        self.assertEqual(
            record["manifest_summary"]["previous_release_id"], "rel-v0",
        )
        consumption = record["consumption"]
        self.assertEqual(consumption["status"], "REJECT")
        self.assertEqual(consumption["code"], "RELEASE_RETRACTED")
        self.assertEqual(consumption["consumed"], 0)
        self.assertEqual(consumption["rejected"], 7)
        self.assertEqual(len(record["consumption_results"]), 7)
        for item in record["consumption_results"]:
            self.assertEqual(item["status"], "REJECT")
            self.assertEqual(item["code"], "RELEASE_RETRACTED")
            self.assertIn("withdraw rehearsed v2", item["reason"])
            self.check_result_flags(item)
        retraction = record["retraction"]
        self.assertEqual(retraction["performed"], True)
        self.assertEqual(retraction["accepted"], True)
        self.assertEqual(retraction["code"], "RELEASE_RETRACTED")
        self.assertEqual(retraction["reason"], "withdraw rehearsed v2")
        rollback = record["rollback"]
        self.assertEqual(rollback["performed"], True)
        self.assertEqual(rollback["accepted"], True)
        self.assertEqual(rollback["code"], "ROLLBACK_SELECTED")
        self.assertEqual(rollback["release_id"], "rel-v0")
        fallback = record["fallback_consumption"]
        self.assertEqual(fallback["status"], "PASS")
        self.assertEqual(fallback["code"], "DRY_RUN_CONSUMED")
        self.assertEqual(fallback["consumed"], 7)
        self.assertEqual(fallback["rejected"], 0)
        self.assertEqual(record["cost_ledger"]["accepted"], True)
        self.assertEqual(record["cost_ledger"]["totals"], EXPECTED_TOTALS)
        self.assertEqual(
            record["human_review"]["status"], "REHEARSAL_APPROVED",
        )
        self.assertEqual(record["network_calls"], 0)
        self.assertEqual(record["teacher_calls"], 0)
        self.check_closed(record)
        json.dumps(record, sort_keys=True)

    def test_structured_record_rejects_unknown_retraction_target(self):
        record = rehearsal.run_rehearsal(
            self.legacy_rows,
            selection=self.selection,
            release_id="rel-unknown-target",
            cost_items=make_cost_items(),
            human_review=APPROVED_REVIEW,
            retraction={
                "target_type": "release",
                "target_id": "missing-release",
                "reason": "unknown target",
            },
        )
        self.assertEqual(record["terminal"], "REJECT")
        self.assertEqual(record["conclusion"], "REJECT")
        self.assertIn("UNKNOWN_RELEASE", record["reasons"])
        self.assertEqual(record["retraction"]["performed"], True)
        self.assertEqual(record["retraction"]["accepted"], False)
        self.assertEqual(record["retraction"]["code"], "UNKNOWN_RELEASE")
        self.assertIsNone(record["consumption"])
        self.assertEqual(record["consumption_results"], [])
        self.assertEqual(record["stage_errors"][0]["stage"], "retraction")
        self.assertEqual(record["stage_errors"][0]["code"], "UNKNOWN_RELEASE")
        self.check_closed(record)
        json.dumps(record, sort_keys=True)


class GoldenReplayTests(RehearsalBase):
    def test_golden_replay_checks_old_fields_and_content_keys(self):
        replay = self.migrated["golden_replay"]
        self.assertEqual(replay["status"], "PASS")
        self.assertEqual(replay["sample_count"], 2)
        self.assertEqual(replay["matched_count"], 2)
        self.assertEqual(
            [item["record_id"] for item in replay["rows"]],
            ["legacy:usable-a", "legacy:usable-b"],
        )
        for item in replay["rows"]:
            self.assertEqual(item["status"], "PASS")
            self.assertIs(item["matched"], True)
            self.assertEqual(item["field_mismatches"], [])
            self.assertEqual(
                item["content_key"], item["recomputed_content_key"],
            )
            self.assertEqual(
                item["legacy_source_digest"], item["original_digest"],
            )
            self.assertIn("legacy_fact", item["compared_fields"])
            self.assertIn("supervision_spans", item["compared_fields"])
