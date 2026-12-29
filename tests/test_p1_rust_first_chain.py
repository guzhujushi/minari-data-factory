"""Offline P1-02e tests with a pinned Git blob and a real Cargo crate."""
import copy
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from data_factory import rust_first_chain as first
from data_factory.common.schema import digest
from data_factory.contamination import ExclusionTable
from data_factory.language_adapters import rust
from data_factory.profile_registry import Registry
from data_factory.real_repo_fim import sha256_text

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "37c9c88daa7e9099733c804058ad28e36a5425d3"
PATH = "tests/cross_language/fixtures/rust/compile/s1_positive.rs"
BLOB = "efd225f2fbb452dd70b56cc4f850b7fabb260fff"
SOURCE_SHA = "a890b3a9217074ba84b8021982ba15d29ad24ee83ad4a83442478af900a5fabf"
TARGET = "x86_64-unknown-linux-gnu"
PACKAGE = "p1_rs_fixture"
BODY = '    let x = String::from("owned");\n    let y = x;\n    y.len()\n'
REPAIR_BODY = '    String::from("owned!").len()\n'
INDEPENDENT_TESTS = """
#[test]
fn returns_owned_length() -> Result<(), &'static str> {
    if p1_rs_fixture::probe() == 5 && cfg!(feature = "fixture_feature") {
        Ok(())
    } else {
        Err("fixture behavior or build feature differs")
    }
}
"""
MANIFEST = """[package]
name = "p1_rs_fixture"
version = "0.0.0"
edition = "2021"
build = false
[features]
default = []
fixture_feature = []
[profile.dev]
panic = "unwind"
overflow-checks = true
"""
LOCK = 'version = 3\n\n[[package]]\nname = "p1_rs_fixture"\nversion = "0.0.0"\n'
TYPES = {
    "I32": {"domain": "rust2021:r1:i32", "match": "exact", "nullable": False,
            "traits": ["Copy"]},
}


def candidate(chain="completion"):
    profile = rust.rust_profile_description()
    features = ["fixture_feature"]
    lock_sha = sha256_text(LOCK)
    tests = (INDEPENDENT_TESTS.replace("== 5", "== 6") if chain == "repair"
             else INDEPENDENT_TESTS)
    build = {
        "paths": [PATH], "profile_id": profile.profile_id, "revision": profile.revision,
        "rules_digest": profile.rules_digest, "language": "Rust", "language_version": "2021",
        "toolchain_version": "rustc 1.75.0", "edition": "2021", "cargo_version": "1.75.0",
        "features": features, "target": TARGET, "overflow_checks": True, "panic": "unwind",
        "cargo_lock": lock_sha, "dependency_digest": lock_sha,
        "build_digest": digest({
            "manifest": MANIFEST, "cargo_version": "1.75.0", "target": TARGET,
            "features": features, "independent_tests": sha256_text(tests),
        }),
        "scope_ref": "scope:fixture", "build_ref": "build:fixture",
        "evidence_refs": ["manifest:fixture", "lock:fixture"], "types": TYPES,
    }
    return {
        "profile": {
            "snapshot": {"repo": "minari-p1-rust-local-fixture", "commit": COMMIT,
                         "blobs": {PATH: SOURCE_SHA}, "build_targets": {"crate": build}},
            "target_path": PATH, "build_target": "crate", "row": {"record_id": "rs-fixture"},
        },
        "repo": {
            "root": ROOT, "symbol": "probe",
            "target_span": (len(b"pub fn probe() -> usize {\n"),
                            len(b"pub fn probe() -> usize {\n") + len(BODY.encode())),
            "package": PACKAGE, "independent_tests": tests,
            "replacement": REPAIR_BODY if chain == "repair" else BODY, "split": "train",
        },
        "criteria": {"continuation": "Return the owned string length under the enabled feature",
                     "repair": "Restore the owned string length under the enabled feature"},
        "leakage": {"context": ["Complete the function using the existing signature."]},
    }


def build_row(item):
    return item["profile"]["snapshot"]["build_targets"]["crate"]


def selection_for(item):
    registry = Registry()
    rust.register_rust_profile(registry)
    return rust.select_rust(registry, item["profile"]["snapshot"], PATH, "crate")


class RustFirstChainTests(unittest.TestCase):
    def check_closed(self, decision):
        self.assertIs(decision.training_eligible, False)
        self.assertIs(decision.formal_export_enabled, False)
        self.assertEqual(decision.gates[-1].details, {
            "accepted": False, "manifest": None, "training_eligible": False,
            "production_enabled": False, "formal_export_enabled": False,
        })

    def check_positive(self, decision, chain, criterion):
        self.assertEqual(decision.terminal, "PASS")
        self.assertEqual(decision.chain, chain)
        self.assertEqual([gate.code for gate in decision.gates], [
            "PROFILE_BOUND", criterion, "RS_ACCEPTANCE_PASSED", "RUST_CRATE_VERIFIED",
            "LEAKAGE_ISOLATION_CLEAR", "PRODUCTION_CLOSED",
        ])
        self.assertEqual([gate.status for gate in decision.gates], ["PASS"] * 6)
        self.assertEqual(decision.profile["language"], "Rust")
        repo = decision.gates[3].details
        self.assertEqual((repo["commit"], repo["blob"], repo["test_passed"]), (COMMIT, BLOB, 2))
        self.assertEqual([(row["stage"], row.get("overflow_checks")) for row in repo["results"]],
                         [("metadata", None), ("check", True), ("test", True),
                          ("check", False), ("test", False)])
        baseline = ([["PASS", None, [True, False]]] if chain == "completion" else
                    [["FAIL", "CARGO_TEST_FAILED", [True]], ["FAIL", "CARGO_TEST_FAILED", [False]]])
        self.assertEqual([[row["status"], row["reason"], row["overflow_checks"]]
                          for row in repo["baseline"]], baseline)
        self.assertEqual(decision.gates[4].details["counts"],
                         {"records": 1, "groups": 1, "distinct_supervision": 1})
        self.check_closed(decision)

    def test_completion_passes_when_only_repair_criterion_missing(self):
        item = candidate()
        del item["criteria"]["repair"]
        self.check_positive(first.run_completion_chain(item), "completion",
                            "CONTINUATION_CRITERION_PRESENT")
        decision = first.run_repair_chain(item)
        self.assertEqual((decision.terminal, decision.gates[1].code),
                         ("PENDING", "REPAIR_CRITERION_MISSING"))
        self.assertEqual([gate.status for gate in decision.gates[2:]], ["NOT_RUN"] * 4)

    def test_repair_passes_when_only_completion_criterion_missing(self):
        item = candidate("repair")
        del item["criteria"]["continuation"]
        self.check_positive(first.run_repair_chain(item), "repair", "REPAIR_CRITERION_PRESENT")
        decision = first.run_completion_chain(item)
        self.assertEqual((decision.terminal, decision.gates[1].code),
                         ("PENDING", "CONTINUATION_CRITERION_MISSING"))
        self.assertEqual([gate.status for gate in decision.gates[2:]], ["NOT_RUN"] * 4)

    def test_every_wrong_rs_variant_is_rejected(self):
        item = candidate()
        case_ids = ("RS1", "RS2", "RS3", "RS4", "RS5", "RS6")
        item["rs_acceptance"] = {"candidates": dict.fromkeys(case_ids, "variant")}
        decision = first.run_completion_chain(item)
        gate = decision.gates[2]
        self.assertEqual((decision.terminal, gate.code), ("REJECT", "RS_ACCEPTANCE_FAILED"))
        self.assertEqual(gate.details["failed_cases"], list(case_ids))
        self.assertEqual([gate.details["cases"][key]["candidate"] for key in case_ids],
                         ["variant"] * 6)
        self.assertEqual([gate.status for gate in decision.gates[3:]], ["NOT_RUN"] * 3)

    def test_each_required_rs_evidence_removal_is_pending(self):
        removed = {"RS1": "toolchain", "RS2": "offset_unit", "RS3": "copy_type",
                   "RS4": "business_mapping", "RS5": "resource_ownership", "RS6": "features"}
        for case_id, evidence in removed.items():
            with self.subTest(case_id=case_id):
                item = candidate()
                item["rs_acceptance"] = {"removed_evidence": {case_id: [evidence]}}
                decision = first.run_repair_chain(item)
                gate = decision.gates[2]
                self.assertEqual((decision.terminal, gate.code), ("PENDING", "RS_EVIDENCE_MISSING"))
                self.assertEqual(gate.details["cases"][case_id]["missing_evidence"], evidence)
                self.assertEqual(gate.details["cases"][case_id]["status"], "PENDING")
                self.assertEqual([gate.status for gate in decision.gates[3:]], ["NOT_RUN"] * 3)

    def test_unknown_chain_case_evidence_and_fixture_are_rejected(self):
        with self.assertRaises(first.FirstChainError) as ctx:
            first.run_chain("rewrite", candidate())
        self.assertEqual(ctx.exception.code, "UNKNOWN_CHAIN")
        for spec, code in (
            ({"candidates": {"RS0": "reference"}}, "UNKNOWN_RS_CASE"),
            ({"removed_evidence": {"RS6": ["compiler_guess"]}}, "UNKNOWN_RS_EVIDENCE"),
            ({"candidates": {"RS1": "invented"}}, "UNKNOWN_RS_CANDIDATE"),
        ):
            with self.subTest(code=code):
                item = candidate()
                item["rs_acceptance"] = spec
                decision = first.run_completion_chain(item)
                self.assertEqual((decision.terminal, decision.gates[2].code), ("REJECT", code))

    def test_non_rust_and_spoofed_profile_are_rejected(self):
        for field, value, code in (
            ("language", "python", "LANGUAGE_CONFLICT"),
            ("profile_id", "rust-lookalike", "UNREGISTERED_PROFILE"),
            ("rules_digest", "0" * 64, "PROFILE_MISMATCH"),
        ):
            with self.subTest(field=field):
                item = candidate()
                build_row(item)[field] = value
                decision = first.run_repair_chain(item)
                self.assertEqual((decision.terminal, decision.gates[0].code), ("REJECT", code))
                self.assertEqual([gate.status for gate in decision.gates[1:]], ["NOT_RUN"] * 5)

    def test_missing_toolchain_is_pending_without_fake_receipt(self):
        with tempfile.TemporaryDirectory() as empty_path:
            with patch.dict(os.environ, {"PATH": empty_path}):
                decision = first.run_completion_chain(candidate())
        gate = decision.gates[2]
        self.assertEqual((decision.terminal, gate.code, gate.details["reason"]),
                         ("PENDING", "RS_TOOLCHAIN_UNAVAILABLE", "TOOLCHAIN_MISSING"))
        self.assertEqual([gate.status for gate in decision.gates[3:]], ["NOT_RUN"] * 3)

    def test_crate_test_failure_is_rejected(self):
        item = candidate()
        item["repo"]["replacement"] = "    4\n"
        decision = first.run_completion_chain(item)
        self.assertEqual((decision.terminal, decision.gates[3].code),
                         ("REJECT", "CARGO_TEST_FAILED"))
        self.assertEqual(decision.gates[3].details["test_passed"], 0)

    def test_verified_git_blob_mismatch_is_rejected(self):
        item = candidate()
        item["profile"]["snapshot"]["blobs"][PATH] = "9" * 64
        decision = first.run_completion_chain(item)
        self.assertEqual((decision.terminal, decision.gates[3].code),
                         ("REJECT", "REPO_BINDING_MISMATCH"))

    def test_answer_leak_is_rejected(self):
        item = candidate()
        item["leakage"]["context"].append({"retrieval": BODY})
        decision = first.run_completion_chain(item)
        self.assertEqual((decision.terminal, decision.gates[4].code), ("REJECT", "ANSWER_LEAK"))
        self.assertEqual(decision.gates[5].status, "NOT_RUN")

    def test_exclusion_provenance_is_rejected(self):
        table = ExclusionTable.from_text("## 排除 fixture\n- minari-p1-rust-local-fixture\n")
        decision = first.run_completion_chain(candidate(), exclusion_table=table)
        self.assertEqual((decision.terminal, decision.gates[4].code), ("REJECT", "EXCLUSION_MATCH"))
        self.assertEqual(decision.gates[4].details["matches"], ["minari-p1-rust-local-fixture"])

    def test_isolation_conflict_is_rejected(self):
        item = candidate("repair")
        item["leakage"]["records"] = [{
            "record_id": "leaked-copy", "source_group_id": "a" * 64, "split": "validation",
            "target_sha256": sha256_text(BODY),
        }]
        decision = first.run_repair_chain(item)
        self.assertEqual((decision.terminal, decision.gates[4].code),
                         ("REJECT", "ISOLATION_CONFLICT"))
        self.assertEqual(decision.gates[4].details["field"], "target_sha256")

    def test_policy_flip_rejected_after_offline_verification(self):
        item = candidate("repair")
        item["production"] = {"production_enabled": True}
        decision = first.run_repair_chain(item)
        self.assertEqual((decision.terminal, decision.gates[5].code),
                         ("REJECT", "FORMAL_SWITCH_FORBIDDEN"))
        self.assertIs(decision.to_dict()["training_eligible"], False)
        self.assertIs(decision.to_dict()["formal_export_enabled"], False)


BUCKETS = {"legacy_usable": 1, "reprojection_only": 1, "reverify_required": 1,
           "resample_required": 1, "quarantined": 1}
COST_ITEMS = [
    {"bucket": "legacy_usable", "pipeline": "completion", "samples": 2,
     "prompt_tokens": 7, "completion_tokens": 3, "token_cost": 5},
    {"bucket": "reverify_required", "pipeline": "repair", "samples": 3,
     "prompt_tokens": 11, "completion_tokens": 9, "token_cost": 8},
]
COST_TOTALS = {"samples": 5, "prompt_tokens": 18, "completion_tokens": 12,
               "total_tokens": 30, "token_cost": 13}
APPROVAL = {"rehearsal_only": True, "decision": "APPROVED", "reviewer": "fixture-reviewer"}


class RustRehearsalTests(unittest.TestCase):
    def setUp(self):
        self.selection = selection_for(candidate())
        self.rows = [
            {"record_id": f"rs-row-{index}", "bucket": bucket,
             "payload": {"version": index}, "golden": index == 0}
            for index, bucket in enumerate(BUCKETS)
        ]

    def manifest(self, release_id):
        migrated = first.migrate_legacy_rows(self.rows, selection=self.selection)
        return first.build_dry_run_manifest(migrated, selection=self.selection, release_id=release_id)

    def rehearse(self, **options):
        return first.run_rehearsal(self.rows, selection=self.selection, release_id="rs-v2",
                                   cost_items=COST_ITEMS, **options)

    def test_read_only_migration_counts_and_content_keys(self):
        before = copy.deepcopy(self.rows)
        first_pass = first.migrate_legacy_rows(self.rows, selection=self.selection)
        second_pass = first.migrate_legacy_rows(self.rows, selection=self.selection)
        self.assertEqual(self.rows, before)
        self.assertEqual(first_pass["bucket_counts"], BUCKETS)
        self.assertEqual(first_pass["sample_count"], 5)
        self.assertEqual(first_pass["golden_replay"]["status"], "PASS")
        self.assertEqual(first_pass["golden_replay"]["matched_count"], 1)
        self.assertRegex(first_pass["content_key"], r"^[a-f0-9]{64}$")
        self.assertEqual(first_pass["content_key"], second_pass["content_key"])
        self.assertEqual(first_pass["derived_rows"], second_pass["derived_rows"])

    def test_unknown_bucket_and_foreign_rehearsal_selection_rejected(self):
        self.rows[2]["bucket"] = "guess"
        result = self.rehearse()
        self.assertEqual((result["terminal"], result["reasons"]), ("REJECT", ["UNKNOWN_BUCKET"]))
        foreign = replace(self.selection, language="python")
        with self.assertRaises(first.rehearsal.RehearsalError) as ctx:
            first.migrate_legacy_rows(self.rows, selection=foreign)
        self.assertEqual(ctx.exception.code, "LANGUAGE_CONFLICT")

    def test_jsonl_tamper_rejects_exactly_one_row(self):
        release = self.manifest("rs-v1")
        lines = first.serialize_dry_run_manifest(release).splitlines()
        self.assertEqual(len(lines), 5)
        consumed = first.consume_dry_run_jsonl("\n".join(lines), selection=self.selection)
        self.assertEqual((consumed["status"], consumed["consumed"], consumed["rejected"]),
                         ("PASS", 5, 0))
        entry = json.loads(lines[1])
        entry["row"]["payload"]["version"] = 999
        lines[1] = json.dumps(entry)
        consumed = first.consume_dry_run_jsonl("\n".join(lines), selection=self.selection)
        self.assertEqual((consumed["status"], consumed["consumed"], consumed["rejected"]),
                         ("REJECT", 4, 1))
        self.assertEqual(consumed["rejected_row_ids"], ["rs-row-1"])
        self.assertEqual(consumed["results"][1]["code"], "ROW_DIGEST_MISMATCH")
        self.assertEqual([row["status"] for row in consumed["results"]],
                         ["PASS", "REJECT", "PASS", "PASS", "PASS"])

    def test_unknown_or_malformed_manifest_rejected(self):
        release = self.manifest("rs-v1")
        release["surprise"] = True
        consumed = first.consume_dry_run_manifest(release, selection=self.selection)
        self.assertEqual((consumed["status"], consumed["code"], consumed["rejected"]),
                         ("REJECT", "RELEASE_INVALID", 5))
        consumed = first.consume_dry_run_jsonl("{broken", selection=self.selection)
        self.assertEqual((consumed["status"], consumed["results"][0]["code"]),
                         ("REJECT", "MALFORMED_DRY_RUN_LINE"))
        release = self.manifest("rs-v1")
        release["rows"][0]["unexpected"] = "unknown envelope field"
        consumed = first.consume_dry_run_manifest(release, selection=self.selection)
        self.assertEqual((consumed["status"], consumed["consumed"], consumed["rejected"]),
                         ("REJECT", 4, 1))
        self.assertEqual(consumed["results"][0]["code"], "MANIFEST_INVALID")

    def test_withdrawal_preserves_history_and_rolls_back(self):
        previous = self.manifest("rs-v1")
        before = copy.deepcopy(previous)
        result = self.rehearse(previous_release=previous, human_review=APPROVAL,
                               retraction={"target_type": "release", "reason": "fixture withdrawal"})
        self.assertEqual(result["terminal"], "PASS")
        self.assertEqual(result["retraction"]["code"], "RELEASE_RETRACTED")
        self.assertEqual(result["retraction"]["history_entries"], 3)
        self.assertIs(result["retraction"]["history_preserved"], True)
        consumed = result["consumption"]
        self.assertEqual((consumed["status"], consumed["code"], consumed["rejected"]),
                         ("REJECT", "RELEASE_RETRACTED", 5))
        rollback = result["rollback"]
        self.assertEqual((rollback["code"], rollback["release_id"], rollback["history_entries"]),
                         ("ROLLBACK_SELECTED", "rs-v1", 4))
        fallback = result["fallback_consumption"]
        self.assertEqual((fallback["status"], fallback["release_id"], fallback["consumed"]),
                         ("PASS", "rs-v1", 5))
        self.assertEqual(previous, before)

    def test_cost_claims_reconcile_and_mismatch_fails(self):
        result = self.rehearse(declared_cost_totals=COST_TOTALS)
        cost = result["cost_ledger"]
        self.assertEqual((cost["status"], cost["code"], cost["totals"]),
                         ("PASS", "COST_RECONCILED", COST_TOTALS))
        self.assertEqual(cost["by_bucket"]["legacy_usable"]["samples"], 2)
        self.assertEqual(cost["by_pipeline"]["repair"]["total_tokens"], 20)
        result = self.rehearse(declared_cost_totals=dict(COST_TOTALS, total_tokens=31),
                               human_review=APPROVAL)
        self.assertEqual((result["terminal"], result["reasons"]), ("REJECT", ["COST_TOTAL_MISMATCH"]))
        self.assertEqual(result["cost_ledger"]["details"]["mismatches"],
                         [{"field": "total_tokens", "declared": 31, "computed": 30}])

    def test_approval_gate_never_opens_formal_switches(self):
        for approval, status, conclusion in (
            (None, "PENDING_HUMAN_REVIEW", "PENDING_HUMAN_REVIEW"),
            (APPROVAL, "REHEARSAL_APPROVED", "PASS"),
            (dict(APPROVAL, formal_export_enabled=True), "REJECT", "REJECT"),
        ):
            with self.subTest(status=status):
                result = self.rehearse(human_review=approval)
                self.assertEqual((result["human_review"]["status"], result["conclusion"]),
                                 (status, conclusion))
                for field in ("training_eligible", "production_enabled", "formal_export_enabled"):
                    self.assertIs(result[field], False)
                self.assertEqual((result["teacher_calls"], result["network_calls"]), (0, 0))
