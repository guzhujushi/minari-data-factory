"""Targeted offline tests for the two TypeScript chains and the release rehearsal."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from data_factory import pre_release_rehearsal as rehearsal
from data_factory import typescript_first_chain as first
from data_factory.contamination import ExclusionTable
from data_factory.language_adapters.typescript import probe_typescript_toolchain


class FixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.toolchain = probe_typescript_toolchain()["toolchain_version"]

    def candidate(self, chain="completion"):
        return first.fixture_candidate(chain, toolchain_version=self.toolchain)

    def check_closed(self, result):
        self.assertIs(result["training_eligible"], False)
        self.assertIs(result["production_enabled"], False)
        self.assertIs(result["formal_export_enabled"], False)

    def check_gate(self, result, index, status, code):
        self.assertEqual(result["gates"][index]["status"], status)
        self.assertEqual(result["gates"][index]["code"], code)

    def check_positive(self, result):
        self.assertEqual(result["terminal"], "PASS")
        self.assertEqual(result["profile"]["language"], "TypeScript")
        self.assertEqual([gate["gate"] for gate in result["gates"]], [
            "profile_binding", "chain_criterion", "ts1_6_acceptance",
            "real_repo_validation", "leakage_isolation", "production_policy",
        ])
        self.assertEqual([gate["status"] for gate in result["gates"]], ["PASS"] * 6)
        self.assertEqual(result["gates"][3]["details"]["candidate"],
                         {"compile": "PASS", "emit": "PASS", "test": "PASS"})
        self.check_gate(result, 5, "PASS", "PRODUCTION_CLOSED")
        self.assertIsNone(result["gates"][5]["details"]["policy"]["manifest"])
        self.assertEqual(result["network_calls"], 0)
        self.assertEqual(result["teacher_calls"], 0)
        self.check_closed(result)


class FirstChainTests(FixtureTest):
    def test_completion_positive_with_alternative_acceptance_candidate(self):
        candidate = self.candidate()
        candidate["acceptance"]["candidates"] = {"TS5": "alternative"}
        result = first.run_completion_chain(candidate)
        self.check_positive(result)
        cases = result["gates"][2]["details"]["cases"]
        self.assertEqual(list(cases), ["TS1", "TS2", "TS3", "TS4", "TS5", "TS6"])
        self.assertEqual(cases["TS5"]["candidate"], "alternative")
        self.assertEqual([case["status"] for case in cases.values()], ["PASS"] * 6)
        self.assertEqual([case["wrong_variant_detected"] for case in cases.values()], [True] * 6)

    def test_repair_positive_reproduces_baseline_failure(self):
        result = first.run_repair_chain(self.candidate("repair"))
        self.check_positive(result)
        self.assertEqual(result["gates"][3]["details"]["baseline"],
                         {"compile": "PASS", "emit": "PASS", "test": "FAIL"})

    def test_each_executable_wrong_variant_is_rejected(self):
        candidate = self.candidate()
        expected = {
            "TS1": ["absent", "null", "own_undefined"], "TS2": ["zero"],
            "TS3": ["overflow"], "TS4": ["alias", "new_array", "original"],
            "TS5": ["failure_code_zero"], "TS6": ["marker", "runtime_target", "same_implementation"],
        }
        candidate["acceptance"]["candidates"] = dict.fromkeys(expected, "variant")
        result = first.run_completion_chain(candidate)
        self.assertEqual(result["terminal"], "REJECT")
        self.check_gate(result, 2, "REJECT", "TS_ACCEPTANCE_REJECTED")
        cases = result["gates"][2]["details"]["cases"]
        for case, violations in expected.items():
            with self.subTest(case=case):
                self.assertEqual(cases[case]["status"], "REJECT")
                self.assertEqual(cases[case]["suite_status"], "pass")
                self.assertEqual(cases[case]["violations"], violations)
                self.assertIs(cases[case]["execution_failed"], False)
        self.check_gate(result, 3, "NOT_RUN", "PRIOR_GATE_STOPPED")

    def test_named_evidence_removals_are_pending(self):
        candidate = self.candidate()
        removed = {
            "TS1": ["input-declaration"], "TS2": ["default-condition"],
            "TS3": ["precision-policy"], "TS4": ["write-constraint"],
            "TS5": ["union-declaration"], "TS6": ["module-config"],
        }
        candidate["acceptance"]["removed_evidence"] = removed
        result = first.run_completion_chain(candidate)
        self.assertEqual(result["terminal"], "PENDING")
        self.check_gate(result, 2, "PENDING", "TS_EVIDENCE_MISSING")
        self.assertEqual(result["gates"][2]["details"]["cases"],
                         {case: {"status": "pending", "removed": names}
                          for case, names in removed.items()})

    def test_missing_node_is_pending_without_executing_acceptance(self):
        probe = {"status": "UNKNOWN", "reasons": [{"tool": "node", "reason": "TOOLCHAIN_MISSING"}]}
        with patch.object(first.ts, "probe_typescript_toolchain", return_value=probe), patch.object(
            first.acceptance, "check_acceptance", side_effect=AssertionError("unexpected execution"),
        ):
            result = first.run_completion_chain(self.candidate())
        self.assertEqual(result["terminal"], "PENDING")
        self.check_gate(result, 2, "PENDING", "TOOLCHAIN_UNAVAILABLE")
        self.assertEqual(result["gates"][2]["details"]["reasons"],
                         [{"tool": "node", "reason": "TOOLCHAIN_MISSING"}])
        self.check_gate(result, 3, "NOT_RUN", "PRIOR_GATE_STOPPED")

    def test_non_typescript_and_forged_profile_are_rejected(self):
        for field, value, code in (
            ("language", "Python", "LANGUAGE_CONFLICT"),
            ("profile_id", "typescript-forged", "UNREGISTERED_PROFILE"),
        ):
            with self.subTest(field=field):
                candidate = self.candidate()
                profile = candidate["profile"]
                profile["snapshot"]["build_targets"][profile["build_target"]][field] = value
                result = first.run_completion_chain(candidate)
                self.assertEqual(result["terminal"], "REJECT")
                self.check_gate(result, 0, "REJECT", code)

    def test_unknown_chain_case_and_evidence_are_rejected(self):
        with self.assertRaises(first.FirstChainError) as caught:
            first.run_chain("other", self.candidate())
        self.assertEqual(caught.exception.code, "UNKNOWN_CHAIN")
        for removals, code in (({"TS7": []}, "UNKNOWN_CASE"),
                               ({"TS6": ["guessed-config"]}, "UNKNOWN_EVIDENCE")):
            with self.subTest(removals=removals):
                candidate = self.candidate()
                candidate["acceptance"]["removed_evidence"] = removals
                result = first.run_completion_chain(candidate)
                self.assertEqual(result["terminal"], "REJECT")
                self.check_gate(result, 2, "REJECT", code)

    def test_missing_completion_criterion_only_closes_completion(self):
        completion = self.candidate()
        repair = self.candidate("repair")
        for candidate in (completion, repair):
            del candidate["criteria"]["completion"]
        result = first.run_completion_chain(completion)
        self.assertEqual(result["terminal"], "PENDING")
        self.check_gate(result, 1, "PENDING", "CHAIN_CRITERION_MISSING")
        self.check_positive(first.run_repair_chain(repair))

    def test_missing_repair_criterion_only_closes_repair(self):
        completion = self.candidate()
        repair = self.candidate("repair")
        for candidate in (completion, repair):
            del candidate["criteria"]["repair"]
        result = first.run_repair_chain(repair)
        self.assertEqual(result["terminal"], "PENDING")
        self.check_gate(result, 1, "PENDING", "CHAIN_CRITERION_MISSING")
        self.check_positive(first.run_completion_chain(completion))

    def test_repository_blob_drift_is_rejected(self):
        candidate = self.candidate()
        profile = candidate["profile"]
        profile["snapshot"]["blobs"][profile["target_path"]] = "d" * 64
        result = first.run_completion_chain(candidate)
        self.assertEqual(result["terminal"], "REJECT")
        self.check_gate(result, 3, "REJECT", "REPO_BINDING_MISMATCH")

    def test_answer_leak_is_rejected(self):
        candidate = self.candidate("repair")
        candidate["leakage"]["context"] = {"prompt": ["  return value ?? 9;\n"]}
        result = first.run_repair_chain(candidate)
        self.assertEqual(result["terminal"], "REJECT")
        self.check_gate(result, 4, "REJECT", "ANSWER_LEAK")
        self.check_gate(result, 5, "NOT_RUN", "PRIOR_GATE_STOPPED")

    def test_cross_split_source_group_is_rejected(self):
        candidate = self.candidate()
        profile = candidate["profile"]
        candidate["leakage"]["records"] = [{
            "record_id": "overlap", "split": "validation",
            "source_group_id": "a" * 64, "repo": "repo:p1-04e-local-fixture",
            "commit": profile["snapshot"]["commit"], "path": "src/target.ts",
            "model_visible": {"edit_region": {"original": {"start_line": 3, "end_line": 3}}},
        }]
        result = first.run_completion_chain(candidate)
        self.assertEqual(result["terminal"], "REJECT")
        self.check_gate(result, 4, "REJECT", "ISOLATION_CONFLICT")

    def test_exclusion_table_matches_repository(self):
        table = ExclusionTable.from_text("## 排除\n- p1-04e-local-fixture\n")
        result = first.run_completion_chain(self.candidate(), exclusion_table=table)
        self.assertEqual(result["terminal"], "REJECT")
        self.check_gate(result, 4, "REJECT", "EXCLUSION_MATCH")

    def test_formal_switch_attempt_is_rejected(self):
        candidate = self.candidate()
        candidate["production_enabled"] = True
        result = first.run_completion_chain(candidate)
        self.assertEqual(result["terminal"], "REJECT")
        self.check_gate(result, 5, "REJECT", "FORMAL_SWITCH_FORBIDDEN")
        self.check_closed(result)


_BUCKET_COUNTS = {
    "legacy_usable": 1, "reprojection_only": 1, "reverify_required": 1,
    "resample_required": 1, "quarantined": 1,
}
_TOTALS = {"samples": 5, "prompt_tokens": 15, "completion_tokens": 5,
           "total_tokens": 20, "token_cost": 10}
_APPROVAL = {
    "decision": "APPROVED", "rehearsal_only": True,
    "reviewer": "fixture-reviewer", "review_ref": "fixture-review-1",
}


class RehearsalTests(FixtureTest):
    def setUp(self):
        self.profile = self.candidate()["profile"]
        self.rows = [
            {"record_id": f"ts-legacy-{index}", "bucket": label, "golden": index < 2,
             "legacy_fact": {"plan": ["fixture-plan"], "evidence": ["fixture-oracle"]},
             "supervision_spans": [[0, 4]]}
            for index, label in enumerate(("旧版可用", "仅重投影", "待复验", "需重采", "隔离"))
        ]
        self.costs = [
            {"bucket": bucket, "pipeline": "completion" if index < 3 else "repair",
             "samples": 1, "prompt_tokens": 3, "completion_tokens": 1, "token_cost": 2}
            for index, bucket in enumerate(_BUCKET_COUNTS)
        ]

    def run_release(self, **changes):
        options = dict(profile=self.profile, release_id="ts-v2", cost_items=self.costs,
                       declared_cost_totals=_TOTALS)
        return first.run_rehearsal(self.rows, **{**options, **changes})

    def export_release(self):
        rows = first.migrate_legacy_rows(self.rows, profile=self.profile)["derived_rows"]
        return first.export_dry_run(rows, profile=self.profile, release_id="ts-v1")

    def test_five_bucket_read_only_idempotent_migration(self):
        original = deepcopy(self.rows)
        first_run = first.migrate_legacy_rows(self.rows, profile=self.profile)
        second_run = first.migrate_legacy_rows(self.rows, profile=self.profile)
        self.assertEqual(first_run["bucket_counts"], _BUCKET_COUNTS)
        self.assertEqual(first_run["sample_count"], 5)
        self.assertIs(first_run["read_only_input"], True)
        self.assertEqual(first_run["content_key"], second_run["content_key"])
        self.assertEqual(len(first_run["content_key"]), 64)
        self.assertEqual(first_run["derived_rows"], second_run["derived_rows"])
        self.assertEqual(first_run["golden_replay"]["matched_count"], 2)
        self.assertEqual(first_run["golden_replay"]["status"], "PASS")
        self.assertEqual(self.rows, original)
        self.check_closed(first_run)

    def test_unknown_bucket_is_rejected(self):
        self.rows[0]["bucket"] = "unknown"
        result = self.run_release()
        self.assertEqual(result["terminal"], "REJECT")
        self.assertEqual(result["reasons"], ["UNKNOWN_BUCKET"])
        self.assertIsNone(result["manifest_summary"])

    def test_dry_run_jsonl_consumes_each_row_and_rejects_only_tampered_row(self):
        release = self.export_release()
        lines = rehearsal.serialize_dry_run_manifest(release).splitlines()
        self.assertEqual(len(lines), 5)
        received = first.consume_dry_run_jsonl("\n".join(lines), profile=self.profile)
        self.assertEqual(received["status"], "PASS")
        self.assertEqual([(row["line_number"], row["record_id"]) for row in received["results"]],
                         [(1, "ts-legacy-0"), (2, "ts-legacy-1"), (3, "ts-legacy-2"),
                          (4, "ts-legacy-3"), (5, "ts-legacy-4")])
        tampered = json.loads(lines[2])
        tampered["row"]["legacy_fact"]["plan"] = ["changed"]
        lines[2] = json.dumps(tampered, ensure_ascii=False)
        received = first.consume_dry_run_jsonl("\n".join(lines), profile=self.profile)
        self.assertEqual(received["status"], "REJECT")
        self.assertEqual(received["consumed"], 4)
        self.assertEqual(received["rejected"], 1)
        self.assertEqual(received["rejected_row_ids"], ["ts-legacy-2"])
        self.assertEqual(received["results"][2]["code"], "ROW_DIGEST_MISMATCH")
        self.check_closed(received)

    def test_unknown_manifest_is_explicitly_rejected_per_row(self):
        lines = rehearsal.serialize_dry_run_manifest(self.export_release()).splitlines()
        unknown = json.loads(lines[0])
        unknown["manifest"]["schema_version"] = "unknown-manifest"
        lines[0] = json.dumps(unknown, ensure_ascii=False)
        result = first.consume_dry_run_jsonl("\n".join(lines), profile=self.profile)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["consumed"], 4)
        self.assertEqual(result["rejected_row_ids"], ["ts-legacy-0"])
        self.assertEqual(result["results"][0]["code"], "NOT_DRY_RUN")

    def test_release_retraction_preserves_history_and_rolls_back(self):
        previous = self.export_release()
        original = deepcopy(previous)
        result = self.run_release(
            human_review=_APPROVAL, previous_release=previous,
            retraction={"target_type": "release", "reason": "fixture regression"},
        )
        self.assertEqual(result["terminal"], "PASS")
        self.assertEqual(result["retraction"]["code"], "RELEASE_RETRACTED")
        self.assertIs(result["retraction"]["history_preserved"], True)
        self.assertEqual(result["retraction"]["history_entries"], 3)
        self.assertEqual(result["consumption"]["status"], "REJECT")
        self.assertEqual(result["consumption"]["code"], "RELEASE_RETRACTED")
        self.assertEqual(result["consumption"]["rejected"], 5)
        self.assertEqual(result["rollback"]["code"], "ROLLBACK_SELECTED")
        self.assertEqual(result["rollback"]["history_entries"], 4)
        self.assertEqual(result["fallback_consumption"]["release_id"], "ts-v1")
        self.assertEqual(result["fallback_consumption"]["consumed"], 5)
        self.assertEqual(result["fallback_consumption"]["status"], "PASS")
        self.assertEqual(previous, original)
        self.check_closed(result)

    def test_unknown_previous_release_manifest_is_rejected(self):
        result = self.run_release(previous_release={"release_id": "ts-v1", "format": "unknown"})
        self.assertEqual(result["terminal"], "REJECT")
        self.assertEqual(result["reasons"], ["INVALID_RELEASE"])

    def test_unknown_retraction_target_is_rejected(self):
        result = self.run_release(
            retraction={"target_type": "release", "target_id": "no-such-release", "reason": "fixture"},
        )
        self.assertEqual(result["terminal"], "REJECT")
        self.assertEqual(result["reasons"], ["UNKNOWN_RELEASE"])
        self.assertEqual(result["retraction"]["code"], "UNKNOWN_RELEASE")

    def test_cost_ledger_reconciles_and_rejects_mismatch(self):
        ledger = self.run_release()["cost_ledger"]
        self.assertEqual(ledger["status"], "PASS")
        self.assertEqual(ledger["code"], "COST_RECONCILED")
        self.assertEqual(ledger["totals"], _TOTALS)
        self.assertEqual(ledger["by_pipeline"]["completion"]["samples"], 3)
        self.assertEqual(ledger["by_bucket"]["quarantined"]["token_cost"], 2)
        result = self.run_release(declared_cost_totals={**_TOTALS, "token_cost": 11})
        self.assertEqual(result["terminal"], "REJECT")
        self.assertEqual(result["reasons"], ["COST_TOTAL_MISMATCH"])
        self.assertEqual(result["cost_ledger"]["details"]["mismatches"],
                         [{"field": "token_cost", "declared": 11, "computed": 10}])

    def test_pending_and_approved_human_gate_both_keep_switches_closed(self):
        pending = self.run_release()
        self.assertEqual(pending["terminal"], "PENDING")
        self.assertEqual(pending["conclusion"], "PENDING_HUMAN_REVIEW")
        self.assertEqual(pending["human_review"]["status"], "PENDING_HUMAN_REVIEW")
        self.assertEqual(pending["migration_replay"]["status"], "PASS")
        self.assertEqual(pending["export_roundtrip"]["status"], "PASS")
        self.assertEqual(pending["export_roundtrip"]["consumed"], 5)
        self.check_closed(pending)
        approved = self.run_release(human_review=_APPROVAL)
        self.assertEqual(approved["terminal"], "PASS")
        self.assertEqual(approved["human_review"]["status"], "REHEARSAL_APPROVED")
        self.assertEqual(approved["network_calls"], 0)
        self.assertEqual(approved["teacher_calls"], 0)
        self.check_closed(approved)
        self.check_closed(approved["human_review"])
