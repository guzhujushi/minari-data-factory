import copy
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from data_factory import ja1_6_acceptance as ja
from data_factory import java_first_chain as chain
from data_factory.common.schema import digest
from data_factory.contamination import ExclusionTable


def candidate(case_id="JA5", implementation="reference"):
    return {
        "profile": chain.fixture_profile(case_id, implementation),
        "continuation_criterion": "An independent caller observes the fixture outcome.",
        "repair_criterion": "The failure control reproduces the wrong outcome.",
        "ja": {"case_id": case_id, "implementation": implementation},
        "leakage": {"context": {"prompt": "Implement the method under the public contract."},
                    "split": "train"},
    }


class JavaFirstChainTests(unittest.TestCase):
    def test_completion_overload_uses_real_jdk_and_closed_policy(self):
        result = chain.run_completion_chain(candidate()).to_dict()
        self.assertEqual(result["terminal"], "PASS")
        self.assertEqual(result["chain"], "completion")
        self.assertEqual(result["profile"]["language"], "Java")
        self.assertEqual(
            [(gate["gate"], gate["status"], gate["code"]) for gate in result["gates"]],
            [("profile_binding", "PASS", "PROFILE_BOUND"),
             ("chain_criterion", "PASS", "CONTINUATION_CRITERION_PRESENT"),
             ("ja1_6_acceptance", "PASS", "JA_ACCEPTED"),
             ("real_repo_validation", "PASS", "JAVA_FIXTURE_VERIFIED"),
             ("leakage_isolation", "PASS", "LEAKAGE_ISOLATION_CLEAR"),
             ("production_policy", "PASS", "PRODUCTION_CLOSED")],
        )
        self.assertEqual(result["handoff_obligations"], ["overloadBinding"])
        self.assertEqual(result["gates"][2]["details"]["l3_handoff"]["terms"]["resolvedDispatch"],
                         "Dependency.f(Ljava/lang/Integer;)Ljava/lang/String;")
        self.assertEqual(result["gates"][3]["details"]["compile_status"], "PASSED")
        self.assertRegex(result["gates"][3]["details"]["toolchain_version"], r"^javac 21\b")
        self.assertIs(result["training_eligible"], False)
        self.assertIs(result["production_enabled"], False)
        self.assertIs(result["formal_export_enabled"], False)

    def test_repair_resource_alternative_uses_failure_control(self):
        result = chain.run_repair_chain(candidate("JA4", "alternative"))
        self.assertEqual(result.terminal, "PASS")
        self.assertEqual(result.chain, "repair")
        self.assertEqual([gate.status for gate in result.gates], ["PASS"] * 6)
        self.assertEqual(result.gates[1].code, "REPAIR_CRITERION_PRESENT")
        self.assertEqual(result.gates[2].details["violations"]["reference"], [])
        self.assertEqual(result.gates[2].details["violations"]["alternative"], [])
        self.assertEqual(result.gates[2].details["violations"]["variant"],
                         ["primary", "primaryIsBody", "suppressed", "events"])
        self.assertIn("closeOrder", result.handoff_obligations)
        self.assertIs(result.training_eligible, False)

    def test_all_six_wrong_variants_rejected(self):
        for case_id, mismatch in (
            ("JA1", "overflow"), ("JA2", "null"), ("JA3", "afterOriginalSet"),
            ("JA4", "primary"), ("JA5", "resolvedSignature"), ("JA6", "thirdVisits"),
        ):
            with self.subTest(case_id=case_id):
                result = chain.run_completion_chain(candidate(case_id, "variant"))
                self.assertEqual(result.terminal, "REJECT")
                self.assertEqual(result.gates[2].code, "JA_ACCEPTANCE_FAILED")
                self.assertIn(mismatch, result.gates[2].details["violations"]["variant"])
                self.assertEqual([gate.status for gate in result.gates[3:]], ["NOT_RUN"] * 3)

    def test_removed_evidence_pending_for_all_six(self):
        for case_id, kind, evidence in (
            ("JA1", "R", "overflowPolicy"), ("JA2", "F", "nullAllowed"),
            ("JA3", "R", "copyDepth"), ("JA4", "R", "exceptionPolicy"),
            ("JA5", "F", "dependencyClass"), ("JA6", "F", "orderedSource"),
        ):
            with self.subTest(case_id=case_id), patch.object(ja, "observe") as observe:
                item = candidate(case_id)
                item["ja"]["removed_evidence"] = [evidence]
                result = chain.run_repair_chain(item)
                self.assertEqual(result.terminal, "PENDING")
                self.assertEqual(result.gates[2].code, "JA_EVIDENCE_MISSING")
                self.assertEqual(result.gates[2].details["missing_evidence"], [kind, evidence])
                observe.assert_not_called()

    def test_unknown_chain_case_evidence_and_implementation(self):
        with self.assertRaises(chain.FirstChainError) as error:
            chain.run_chain("unknown", {})
        self.assertEqual(error.exception.code, "UNKNOWN_CHAIN")
        for override, code in (
            ({"case_id": "JA7"}, "UNKNOWN_JA_CASE"),
            ({"implementation": "arbitrary"}, "UNKNOWN_JA_CANDIDATE"),
            ({"removed_evidence": ["invented"]}, "UNKNOWN_JA_EVIDENCE"),
        ):
            with self.subTest(override=override):
                item = candidate()
                item["ja"].update(override)
                result = chain.run_completion_chain(item)
                self.assertEqual(result.terminal, "REJECT")
                self.assertEqual(result.gates[2].code, code)

    def test_non_java_and_fake_profile_and_row_binding_rejected(self):
        for field, value, code in (
            ("language", "python", "LANGUAGE_CONFLICT"),
            ("profile_id", "java-fictional", "UNREGISTERED_PROFILE"),
            ("rules_digest", "0" * 64, "PROFILE_MISMATCH"),
        ):
            with self.subTest(field=field):
                item = candidate()
                item["profile"]["snapshot"]["build_targets"]["fixture"][field] = value
                result = chain.run_completion_chain(item)
                self.assertEqual(result.gates[0].code, code)
                self.assertEqual(result.gates[2].status, "NOT_RUN")
        item = candidate()
        item["profile"]["row"] = {"profile_binding": {"language": "python"}}
        self.assertEqual(chain.run_completion_chain(item).gates[0].code, "BINDING_CONFLICT")

    def test_missing_java_toolchain_is_pending(self):
        item = candidate()
        with patch.object(chain.shutil, "which", return_value=None), patch.object(ja, "observe") as observe:
            result = chain.run_completion_chain(item)
        self.assertEqual(result.terminal, "PENDING")
        self.assertEqual(result.gates[2].code, "JAVA_TOOLCHAIN_UNAVAILABLE")
        self.assertEqual(result.gates[2].details["missing"], ["javac", "java", "javap"])
        self.assertEqual(result.gates[3].status, "NOT_RUN")
        observe.assert_not_called()

    def test_missing_criterion_only_closes_its_chain_in_both_directions(self):
        item = candidate("JA1")
        del item["continuation_criterion"]
        result = chain.run_completion_chain(item)
        self.assertEqual((result.terminal, result.reasons), ("PENDING", ("CONTINUATION_CRITERION_MISSING",)))
        self.assertEqual(chain.run_repair_chain(item).terminal, "PASS")
        item["continuation_criterion"] = "Caller tests overflow and ordinary addition."
        del item["repair_criterion"]
        result = chain.run_repair_chain(item)
        self.assertEqual((result.terminal, result.reasons), ("PENDING", ("REPAIR_CRITERION_MISSING",)))
        self.assertEqual(chain.run_completion_chain(item).terminal, "PASS")

    def test_repository_blob_conflict_rejected(self):
        item = candidate("JA1")
        item["profile"]["snapshot"]["blobs"]["Candidate.java"] = "1" * 64
        result = chain.run_completion_chain(item)
        self.assertEqual(result.terminal, "REJECT")
        self.assertEqual(result.gates[3].code, "FIXTURE_BINDING_MISMATCH")
        self.assertEqual(result.gates[4].status, "NOT_RUN")

    def test_leak_and_isolation_conflict_rejected(self):
        item = candidate("JA2")
        item["leakage"]["context"]["tool"] = ja.case_spec("JA2").reference
        result = chain.run_completion_chain(item)
        self.assertEqual(result.terminal, "REJECT")
        self.assertEqual(result.gates[4].code, "ANSWER_LEAK")
        del item["leakage"]["context"]["tool"]
        repo = item["profile"]["snapshot"]["repo"]
        item["leakage"]["records"] = [{
            "record_id": "another-split", "source_group_id": digest([repo, "JA2"]),
            "split": "validation",
        }]
        result = chain.run_completion_chain(item)
        self.assertEqual(result.terminal, "REJECT")
        self.assertEqual(result.gates[4].code, "ISOLATION_CONFLICT")
        self.assertEqual(result.gates[4].details["grouping_code"], "same_source_cross_set")

    def test_provenance_exclusion_rejected(self):
        item = candidate("JA6")
        table = ExclusionTable.from_text("## 排除\n- java-first-chain")
        result = chain.run_completion_chain(item, exclusion_table=table)
        self.assertEqual(result.terminal, "REJECT")
        self.assertEqual(result.gates[4].code, "EXCLUSION_MATCH")
        self.assertEqual(result.gates[4].details["matches"], ["java-first-chain"])

    def test_candidate_cannot_open_formal_export(self):
        item = candidate("JA1")
        item["production"] = {"formal_export_enabled": True}
        result = chain.run_repair_chain(item)
        self.assertEqual(result.terminal, "REJECT")
        self.assertEqual(result.gates[5].code, "FORMAL_EXPORT_FORBIDDEN")
        self.assertIs(result.formal_export_enabled, False)
        self.assertIs(result.training_eligible, False)


BUCKETS = ("legacy_usable", "reprojection_only", "reverify_required", "resample_required", "quarantined")
COST = [
    {"bucket": "legacy_usable", "pipeline": "completion", "samples": 2,
     "prompt_tokens": 9, "completion_tokens": 3, "token_cost": 5},
    {"bucket": "reverify_required", "pipeline": "repair", "samples": 1,
     "prompt_tokens": 4, "completion_tokens": 2, "token_cost": 2},
]
TOTALS = {"samples": 3, "prompt_tokens": 13, "completion_tokens": 5, "total_tokens": 18, "token_cost": 7}
APPROVAL = {"rehearsal_only": True, "decision": "APPROVED", "reviewer": "fixture-reviewer"}


class JavaRehearsalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.selection = chain.select_fixture_profile(chain.fixture_profile("JA5"))

    def setUp(self):
        self.rows = [
            {"record_id": f"row-{index}", "bucket": bucket,
             "payload": {"line": index}, "golden": index == 0}
            for index, bucket in enumerate(BUCKETS)
        ]

    def release(self, release_id, **kwargs):
        migration = chain.migrate_legacy_rows(self.rows, selection=self.selection)
        return chain.build_dry_run_manifest(
            migration["derived_rows"], selection=self.selection, release_id=release_id, **kwargs,
        )

    def rehearsal(self, **kwargs):
        return chain.run_rehearsal(
            self.rows, selection=self.selection, release_id="v2",
            cost_items=COST, declared_cost_totals=TOTALS, **kwargs,
        )

    def test_migration_five_buckets_read_only_and_idempotent(self):
        original = copy.deepcopy(self.rows)
        migrated = chain.migrate_legacy_rows(self.rows, selection=self.selection)
        repeated = chain.migrate_legacy_rows(self.rows, selection=self.selection)
        self.assertEqual(migrated["bucket_counts"], {
            "legacy_usable": 1, "reprojection_only": 1, "reverify_required": 1,
            "resample_required": 1, "quarantined": 1,
        })
        self.assertEqual(migrated["sample_count"], 5)
        self.assertEqual(migrated["golden_replay"]["status"], "PASS")
        self.assertEqual(migrated["golden_replay"]["matched_count"], 1)
        self.assertEqual(self.rows, original)
        self.assertRegex(migrated["content_key"], r"[0-9a-f]{64}")
        self.assertEqual(repeated, migrated)
        for row in migrated["derived_rows"]:
            self.assertIs(row["training_eligible"], False)

    def test_unknown_bucket_and_non_java_rehearsal_selection_rejected(self):
        self.rows[0]["bucket"] = "unknown"
        with self.assertRaises(chain.RehearsalError) as error:
            chain.migrate_legacy_rows(self.rows, selection=self.selection)
        self.assertEqual(error.exception.code, "UNKNOWN_BUCKET")
        with self.assertRaises(chain.RehearsalError) as error:
            chain.migrate_legacy_rows(self.rows, selection=replace(self.selection, language="python"))
        self.assertEqual(error.exception.code, "INVALID_JAVA_SELECTION")

    def test_jsonl_consumed_row_by_row_and_tampering_only_rejects_one(self):
        release = self.release("v1")
        exported = chain.serialize_dry_run_manifest(release)
        lines = exported.splitlines()
        self.assertEqual(len(lines), 5)
        consumed = chain.consume_dry_run_jsonl(exported, selection=self.selection)
        self.assertEqual((consumed["status"], consumed["consumed"], consumed["rejected"]),
                         ("PASS", 5, 0))
        self.assertEqual([row["code"] for row in consumed["results"]], ["DRY_RUN_ROW_CONSUMED"] * 5)
        row = json.loads(lines[1])
        row["row"]["payload"]["line"] = 999
        lines[1] = json.dumps(row)
        consumed = chain.consume_dry_run_jsonl("\n".join(lines), selection=self.selection)
        self.assertEqual((consumed["status"], consumed["consumed"], consumed["rejected"]),
                         ("REJECT", 4, 1))
        self.assertEqual(consumed["rejected_row_ids"], ["row-1"])
        self.assertEqual(consumed["results"][1]["code"], "ROW_DIGEST_MISMATCH")

    def test_unknown_manifest_and_invalid_evidence_rejected(self):
        release = self.release("v1")
        release["unexpected"] = True
        result = chain.consume_dry_run_manifest(release, selection=self.selection)
        self.assertEqual((result["status"], result["code"], result["rejected"]),
                         ("REJECT", "RELEASE_INVALID", 5))
        release = self.release("v1", evidence_valid=False)
        result = chain.consume_dry_run_manifest(release, selection=self.selection)
        self.assertEqual((result["status"], result["code"], result["rejected"]),
                         ("REJECT", "EVIDENCE_INVALID", 5))

    def test_retraction_keeps_history_and_valid_predecessor_consumable(self):
        previous = self.release("v1")
        current = self.release("v2", previous_release_id="v1")
        ledger = chain.ReleaseLedger()
        ledger.register(previous)
        ledger.register(current)
        self.assertEqual(ledger.consume("v2", selection=self.selection)["consumed"], 5)
        result = ledger.retract_release("v2", reason="fixture evidence withdrawn")
        self.assertEqual((result["accepted"], result["code"]), (True, "RELEASE_RETRACTED"))
        refused = ledger.consume("v2", selection=self.selection)
        self.assertEqual((refused["status"], refused["code"], refused["rejected"]),
                         ("REJECT", "RELEASE_RETRACTED", 5))
        fallback = ledger.rollback_previous("v2")
        self.assertEqual((fallback["code"], fallback["release_id"]), ("ROLLBACK_SELECTED", "v1"))
        self.assertEqual(ledger.consume("v1", selection=self.selection)["consumed"], 5)
        snapshot = ledger.snapshot()
        self.assertEqual(snapshot["releases"], [previous, current])
        self.assertEqual([event["event"] for event in snapshot["history"]],
                         ["REGISTER_RELEASE", "REGISTER_RELEASE", "RETRACT_RELEASE", "ROLLBACK"])
        missing = ledger.consume("unknown", selection=self.selection)
        self.assertEqual((missing["status"], missing["code"]), ("REJECT", "UNKNOWN_RELEASE"))

    def test_integrated_rehearsal_with_retraction_and_rollback(self):
        result = self.rehearsal(
            human_review=APPROVAL, previous_release=self.release("v1"),
            retraction={"target_type": "release", "reason": "fixture withdrawal"},
        )
        self.assertEqual(result["terminal"], "PASS")
        self.assertEqual(result["ticket"], "P1-03e")
        self.assertEqual(result["stage_errors"], [])
        self.assertEqual(result["consumption"]["code"], "RELEASE_RETRACTED")
        self.assertEqual(result["rollback"]["release_id"], "v1")
        self.assertEqual(result["fallback_consumption"]["consumed"], 5)

    def test_cost_reconciles_and_detects_mismatch(self):
        result = chain.reconcile_cost_ledger(COST, declared_totals=TOTALS)
        self.assertEqual((result["status"], result["code"]), ("PASS", "COST_RECONCILED"))
        self.assertEqual(result["totals"], {
            "samples": 3, "prompt_tokens": 13, "completion_tokens": 5,
            "total_tokens": 18, "token_cost": 7,
        })
        self.assertEqual(result["by_pipeline"]["completion"]["total_tokens"], 12)
        self.assertEqual(result["by_bucket"]["reverify_required"]["token_cost"], 2)
        mismatch = chain.reconcile_cost_ledger(COST, declared_totals={**TOTALS, "token_cost": 8})
        self.assertEqual((mismatch["status"], mismatch["code"]), ("REJECT", "COST_TOTAL_MISMATCH"))
        self.assertEqual(mismatch["details"]["mismatches"],
                         [{"field": "token_cost", "computed": 7, "declared": 8}])
        unknown = chain.reconcile_cost_ledger([{**COST[0], "bucket": "unknown"}])
        self.assertEqual((unknown["status"], unknown["code"]), ("REJECT", "UNKNOWN_BUCKET"))

    def test_pending_and_approved_review_keep_all_formal_switches_closed(self):
        pending = self.rehearsal()
        self.assertEqual((pending["terminal"], pending["conclusion"]),
                         ("PENDING", "PENDING_HUMAN_REVIEW"))
        approved = self.rehearsal(human_review=APPROVAL)
        self.assertEqual((approved["terminal"], approved["human_review"]["status"]),
                         ("PASS", "REHEARSAL_APPROVED"))
        for result in (pending, approved):
            self.assertEqual((result["network_calls"], result["teacher_calls"]), (0, 0))
            self.assertIs(result["training_eligible"], False)
            self.assertIs(result["production_enabled"], False)
            self.assertIs(result["formal_export_enabled"], False)
            self.assertIs(result["human_review"]["effective_production_approval"], False)
        invalid = self.rehearsal(human_review={**APPROVAL, "production_enabled": True})
        self.assertEqual(invalid["terminal"], "REJECT")
        self.assertEqual(invalid["human_review"]["code"], "FORMAL_SWITCH_FORBIDDEN")
