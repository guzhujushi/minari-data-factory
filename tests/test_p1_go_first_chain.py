"""P1-01e tests against local Go source and detached release fixtures."""
import json
import os
import re
import shutil
import subprocess
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_factory import go_first_chain as go
from data_factory.contamination import ExclusionTable
from data_factory.go1_6_acceptance import GoAcceptance
from data_factory.language_adapters.go import (
    go_profile_description,
    probe_go_toolchain,
    register_go_profile,
    select_go,
)
from data_factory.profile_registry import Registry
from data_factory.real_repo_fim import sha256_text


PATH = "calc/score.go"
BUILD = "score-fixture"
EXPECTED_GATES = (
    "profile_binding", "chain_criterion", "go1_6_acceptance", "real_repo_validation",
    "leakage_isolation", "production_policy",
)
FILES = {
    "score.go": "package score\n\nfunc Award(n int) int { return n * 3 + 1 }\n",
    "score_test.go": """package score

import "testing"

func TestAward(t *testing.T) {
    for _, sample := range []struct{ n, want int }{{0, 1}, {-2, -5}, {3, 10}} {
        if got := Award(sample.n); got != sample.want {
            t.Errorf("Award(%d) = %d, want %d", sample.n, got, sample.want)
        }
    }
}
""",
}


_GO_VERSION = re.compile(r"go version\s+(go\S+)\s+(\S+)/(\S+)")


def find_go_toolchain(description):
    candidates = [
        Path.home() / ".local" / "go" / "bin" / "go",
        shutil.which("go"),
        shutil.which("go", path=os.defpath),
    ]
    goroot = os.environ.get("GOROOT")
    if goroot:
        candidates.append(Path(goroot) / "bin" / "go")
    for directory in (os.environ.get("GO_TOOLCHAIN_PATH") or "").split(os.pathsep):
        if directory:
            candidates.append(Path(directory) / "go")
    seen = set()
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        resolved = Path(candidate).resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        completed = subprocess.run(
            [str(candidate), "version"], capture_output=True, text=True,
            env={"GOTOOLCHAIN": "local", "GOENV": "off"}, check=False, timeout=10,
        )
        match = _GO_VERSION.search(
            (completed.stdout or "") + "\n" + (completed.stderr or ""))
        if completed.returncode != 0 or match is None:
            continue
        version, goos, goarch = match.groups()
        language = ".".join(version[2:].split(".")[:2])
        if language != description.language_version:
            continue
        status = probe_go_toolchain(version)
        if status.verified:
            return status.binary, version, goos, goarch
    raise RuntimeError(
        f"P1-01e tests require an installed Go {description.language_version} toolchain"
    )


def make_profile():
    description = go_profile_description()
    binary, toolchain_version, goos, goarch = find_go_toolchain(description)
    target = {
        "paths": [PATH], "profile_id": description.profile_id, "revision": description.revision,
        "language": description.language, "language_version": description.language_version,
        "rules_digest": description.rules_digest,
        "toolchain_version": toolchain_version, "dependency_digest": "d" * 64,
        "build_digest": "a" * 64, "scope_ref": "fixture:scope", "build_ref": "fixture:build",
        "evidence_refs": ["fixture:build"], "goos": goos, "goarch": goarch,
        "build_tags": [], "cgo_enabled": False, "replace_locked": True,
    }
    snapshot = {
        "repo": "repo:p1-go-score-fixture", "commit": "c" * 40,
        "blobs": {PATH: sha256_text(FILES["score.go"])}, "build_targets": {BUILD: target},
    }
    registry = Registry()
    register_go_profile(registry)
    selection = select_go(registry, snapshot, PATH, BUILD)
    return {"snapshot": snapshot, "target_path": PATH, "build_target": BUILD}, selection, binary


def make_candidate(profile):
    return {
        "profile": deepcopy(profile),
        "continuation_criterion": "TestAward specifies calls and expected return values.",
        "repair_criterion": "TestAward distinguishes the off-by-one offset from the fixed version.",
        "repo": {
            "package": "score", "test_name": "TestAward", "files": dict(FILES),
            "target": "return n * 3 + 1",
            "visible_context": {"signature": "func Award(n int) int", "requirement": "Score the input."},
        },
    }


class FirstChainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile, cls.selection, cls.go_binary = make_profile()
        go_dir = str(Path(cls.go_binary).parent)
        current_path = os.environ.get("PATH", "")
        pinned_path = go_dir + (os.pathsep + current_path if current_path else "")
        with patch.dict(os.environ, {"PATH": pinned_path}):
            cls.runner = cls.enterClassContext(GoAcceptance())

    def setUp(self):
        self.candidate = make_candidate(self.profile)

    def run_candidate(self, entry=go.run_completion_chain, **kwargs):
        return entry(self.candidate, acceptance_runner=self.runner, timeout=240, **kwargs).to_dict()

    def check_gate(self, result, index, terminal, code):
        self.assertEqual(result["terminal"], terminal)
        self.assertEqual(tuple(gate["gate"] for gate in result["gates"]), EXPECTED_GATES)
        self.assertEqual(result["gates"][index]["status"], terminal)
        self.assertEqual(result["gates"][index]["code"], code)
        self.assertEqual(
            [gate["status"] for gate in result["gates"][index + 1:]],
            ["NOT_RUN"] * (5 - index),
        )

    def check_success(self, entry, chain, criterion_code):
        result = self.run_candidate(entry)
        self.assertEqual(result["chain"], chain)
        self.assertEqual(result["terminal"], "PASS", result)
        self.assertEqual(tuple(gate["gate"] for gate in result["gates"]), EXPECTED_GATES)
        self.assertEqual([gate["status"] for gate in result["gates"]], ["PASS"] * 6)
        self.assertEqual([gate["code"] for gate in result["gates"]], [
            "PROFILE_BOUND", criterion_code, "GO1_6_ACCEPTED", "GO_REPO_VERIFIED",
            "LEAKAGE_ISOLATION_CLEAR", "PRODUCTION_CLOSED",
        ])
        cases = result["gates"][2]["details"]["case_results"]
        self.assertEqual({key: value["status"] for key, value in cases.items()}, {
            "GO1": "pass", "GO2": "pass", "GO3": "pass", "GO4": "pass", "GO5": "pass", "GO6": "pass",
        })
        verification = result["gates"][3]["details"]["verification"]
        self.assertEqual(verification["code"], "GO_TEST_PASSED")
        self.assertEqual(verification["test_name"], "TestAward")
        self.assertEqual(result["profile"]["profile_id"], "go-1.26")
        self.assertEqual(result["profile"]["language_version"], "1.26")
        self.assertEqual(
            result["profile"]["toolchain_version"],
            self.profile["snapshot"]["build_targets"][BUILD]["toolchain_version"],
        )
        self.assertEqual(result["profile"]["binding"]["selection_digest"], self.selection.selection_digest)
        check_closed(self, result)
        self.assertEqual((result["network_calls"], result["teacher_calls"]), (0, 0))

    def test_completion_passes_all_gates(self):
        self.check_success(go.run_completion_chain, "completion", "CONTINUATION_CRITERION_PRESENT")

    def test_repair_passes_all_gates(self):
        self.candidate["repo"]["visible_context"]["failure"] = "Award(0) previously returned 0."
        self.check_success(go.run_repair_chain, "repair", "REPAIR_CRITERION_PRESENT")

    def test_wrong_variants_for_all_six_cases(self):
        variants = {
            "GO1": {"zero_means_missing": ["stored_zero"]},
            "GO2": {"new_slice": ["tight", "spare"], "local_truncate": ["tight", "spare"]},
            "GO3": {"reflect_nil": ["interface_is_nil"]},
            "GO4": {"write_before_check": ["written"], "omit_close": ["close_count"]},
            "GO5": {"reverse_order": ["bac", "cba", "acb"]},
            "GO6": {"hardcode_other_target": ["baseline"]},
        }
        for case_id, candidates in variants.items():
            for key, violations in candidates.items():
                with self.subTest(case=case_id, candidate=key):
                    self.candidate["go"] = {"candidate_keys": {case_id: key}}
                    result = self.run_candidate()
                    self.check_gate(result, 2, "REJECT", "GO1_6_VARIANT_REJECTED")
                    self.assertEqual(result["gates"][2]["details"]["case_id"], case_id)
                    self.assertEqual(result["gates"][2]["details"]["violations"], violations)

    def test_removed_evidence_is_pending_without_guessing(self):
        evidence = {
            "GO1": "two-return-contract", "GO2": "slice-signature",
            "GO3": "interface-definition", "GO4": "cleanup-responsibility",
            "GO5": "sort-requirement", "GO6": "build-tags",
        }
        for case_id, key in evidence.items():
            with self.subTest(case=case_id), patch.object(
                self.runner, "observe", wraps=self.runner.observe,
            ) as observe:
                self.candidate["go"] = {
                    "removed_evidence": {case_id: [key]},
                    "candidate_keys": {case_id: "reference"},
                }
                result = self.run_candidate()
                self.check_gate(result, 2, "PENDING", "GO_EVIDENCE_REMOVED")
                details = result["gates"][2]["details"]
                self.assertEqual(details["pending_cases"], [case_id])
                self.assertEqual(details["removed_evidence"], {case_id: [key]})
                self.assertEqual(details["case_results"][case_id]["status"], "pending")
                self.assertNotIn(case_id, [call.args[0] for call in observe.call_args_list])

    def test_non_go_and_forged_profile_rejected(self):
        for selection, code in (
            (replace(self.selection, language="Python"), "NON_GO_PROFILE"),
            (replace(self.selection, selection_digest="b" * 64), "PROFILE_BINDING_MISMATCH"),
            ({"language": "Go"}, "INVALID_SELECTION"),
        ):
            with self.subTest(code=code):
                self.candidate["profile"]["selection"] = selection
                self.check_gate(self.run_candidate(), 0, "REJECT", code)

    def test_completion_criterion_only_blocks_completion(self):
        del self.candidate["continuation_criterion"]
        self.check_gate(self.run_candidate(), 1, "PENDING", "CONTINUATION_CRITERION_MISSING")
        self.check_success(go.run_repair_chain, "repair", "REPAIR_CRITERION_PRESENT")

    def test_repair_criterion_only_blocks_repair(self):
        del self.candidate["repair_criterion"]
        self.check_gate(
            self.run_candidate(go.run_repair_chain), 1, "PENDING", "REPAIR_CRITERION_MISSING",
        )
        self.check_success(go.run_completion_chain, "completion", "CONTINUATION_CRITERION_PRESENT")

    def test_missing_toolchain_is_pending(self):
        with TemporaryDirectory() as directory:
            result = self.run_candidate(go_binary=str(Path(directory) / "no-go"))
        self.check_gate(result, 3, "PENDING", "GO_TOOLCHAIN_MISSING")
        verification = result["gates"][3]["details"]["verification"]
        self.assertIs(verification["passed"], False)
        self.assertEqual(verification["event_count"], 0)

    def test_selected_source_digest_must_match(self):
        self.candidate["repo"]["files"]["score.go"] += "\n// different blob\n"
        result = self.run_candidate()
        self.check_gate(result, 3, "REJECT", "EVIDENCE_BINDING_MISMATCH")
        self.assertEqual(result["gates"][3]["details"]["field"], "blob")

    def test_off_by_one_fixture_fails_named_go_test(self):
        broken = FILES["score.go"].replace("n * 3 + 1", "n * 3")
        self.candidate["profile"]["snapshot"]["blobs"][PATH] = sha256_text(broken)
        self.candidate["repo"]["files"]["score.go"] = broken
        self.candidate["repo"]["target"] = "return n * 3"
        self.check_gate(self.run_candidate(go.run_repair_chain), 3, "REJECT", "GO_TEST_FAILED")

    def test_visible_context_leak_rejected(self):
        self.candidate["repo"]["visible_context"]["hidden_copy"] = "return n * 3 + 1"
        result = self.run_candidate()
        self.check_gate(result, 4, "REJECT", "ANSWER_LEAK")
        self.assertEqual(
            result["gates"][4]["details"]["target_sha256"], sha256_text("return n * 3 + 1"),
        )

    def test_cross_split_conflict_rejected(self):
        self.candidate["leakage"] = {"records": [
            {"record_id": "current", "source_group_id": "a" * 64, "split": "train"},
            {"record_id": "prior", "source_group_id": "a" * 64, "split": "validation"},
        ]}
        result = self.run_candidate()
        self.check_gate(result, 4, "REJECT", "ISOLATION_CONFLICT")
        self.assertEqual(result["gates"][4]["details"]["isolation_code"], "same_source_cross_set")

    def test_exclusion_match_rejected(self):
        table = ExclusionTable.from_text("## 排除\n- p1-go-score-fixture\n")
        result = self.run_candidate(exclusion_table=table)
        self.check_gate(result, 4, "REJECT", "EXCLUSION_MATCH")
        self.assertEqual(result["gates"][4]["details"]["matches"], ["p1-go-score-fixture"])

    def test_formal_switch_attempt_rejected(self):
        self.candidate["production"] = {"formal_export_enabled": True}
        result = self.run_candidate()
        self.check_gate(result, 5, "REJECT", "FORMAL_EXPORT_FORBIDDEN")
        check_closed(self, result)

    def test_unknown_chain_and_evidence_rejected(self):
        with self.assertRaises(go.FirstChainError) as caught:
            go.run_chain("extension", self.candidate)
        self.assertEqual(caught.exception.code, "UNKNOWN_CHAIN")
        for evidence, code in (
            ({"candidate_keys": {"GO7": "reference"}}, "UNKNOWN_CASE"),
            ({"removed_evidence": {"GO1": ["unregistered"]}}, "UNKNOWN_EVIDENCE"),
            ({"candidate_keys": {"GO1": "not-a-candidate"}}, "UNKNOWN_GO_CANDIDATE"),
            ({"unregistered": True}, "UNKNOWN_EVIDENCE"),
        ):
            with self.subTest(evidence=evidence):
                self.candidate["go"] = evidence
                self.check_gate(self.run_candidate(), 2, "REJECT", code)

    def test_toolchain_discovery_outside_path(self):
        with TemporaryDirectory() as directory, patch.dict(
                os.environ, {"PATH": directory}, clear=False):
            result = go.run_completion_chain(
                self.candidate, acceptance_runner=None, timeout=240,
            ).to_dict()
        self.assertEqual(result["terminal"], "PASS", result)
        self.assertEqual(result["gates"][2]["status"], "PASS")
        self.assertEqual(result["gates"][3]["status"], "PASS")
        verification = result["gates"][3]["details"]["verification"]
        self.assertEqual(
            Path(verification["toolchain"]["binary"]).resolve(),
            Path(self.go_binary).resolve(),
        )
        check_closed(self, result)


def check_closed(test, result):
    test.assertIs(result["training_eligible"], False)
    test.assertIs(result["production_enabled"], False)
    test.assertIs(result["formal_export_enabled"], False)


BUCKETS = {
    "legacy_usable": 1, "reprojection_only": 1, "reverify_required": 1,
    "resample_required": 1, "quarantined": 1,
}
COST_ITEMS = [
    {"bucket": "legacy_usable", "pipeline": "completion", "samples": 1,
     "prompt_tokens": 11, "completion_tokens": 3, "token_cost": 2},
    {"bucket": "reverify_required", "pipeline": "repair", "samples": 1,
     "prompt_tokens": 9, "completion_tokens": 2, "token_cost": 1},
]
TOTALS = {
    "samples": 2, "prompt_tokens": 20, "completion_tokens": 5,
    "total_tokens": 25, "token_cost": 3,
}
REVIEW = {"decision": "APPROVED", "rehearsal_only": True, "reviewer": "fixture-reviewer"}


class RehearsalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.selection, _ = make_profile()

    def setUp(self):
        self.rows = [
            {"record_id": f"fixture-{index}", "bucket": bucket,
             "legacy_fact": {"input": [index]}, "golden": index == 1}
            for index, bucket in enumerate(
                ["旧版可用", "仅重投影", "待复验", "需重采", "隔离"], 1,
            )
        ]

    def migrate(self):
        return go.migrate_legacy_rows(self.rows, selection=self.selection)

    def build(self, release_id="go-v1"):
        return go.build_dry_run_manifest(
            self.migrate(), release_id=release_id, selection=self.selection,
        )

    def rehearse(self, **kwargs):
        return go.run_rehearsal(
            self.rows, selection=self.selection, release_id="go-v2",
            cost_items=COST_ITEMS, **kwargs,
        )

    def test_migration_counts_read_only_and_same_content_keys(self):
        original = deepcopy(self.rows)
        first, second = self.migrate(), self.migrate()
        self.assertEqual(first["bucket_counts"], BUCKETS)
        self.assertEqual(first["sample_count"], 5)
        self.assertEqual(first["golden_replay"]["matched_count"], 1)
        self.assertEqual(first["golden_replay"]["status"], "PASS")
        self.assertIs(first["read_only_input"], True)
        self.assertEqual(first["content_key"], second["content_key"])
        self.assertRegex(first["content_key"], r"^[0-9a-f]{64}$")
        self.assertEqual(first["derived_rows"], second["derived_rows"])
        first["derived_rows"][0]["legacy_fact"]["input"].append(999)
        self.assertEqual(self.rows, original)
        check_closed(self, first)

    def test_consume_jsonl_and_reject_only_the_tampered_row(self):
        release = self.build()
        text = go.serialize_dry_run_manifest(release)
        result = go.consume_dry_run_jsonl(text, selection=self.selection)
        self.assertEqual((result["status"], result["consumed"], result["rejected"]), ("PASS", 5, 0))
        self.assertEqual(
            [row["record_id"] for row in result["results"]],
            ["fixture-1", "fixture-2", "fixture-3", "fixture-4", "fixture-5"],
        )
        lines = text.splitlines()
        entry = json.loads(lines[1])
        entry["row"]["legacy_fact"]["input"] = [999]
        lines[1] = json.dumps(entry)
        tampered = go.consume_dry_run_jsonl("\n".join(lines), selection=self.selection)
        self.assertEqual((tampered["status"], tampered["consumed"], tampered["rejected"]),
                         ("REJECT", 4, 1))
        self.assertEqual(tampered["rejected_row_ids"], ["fixture-2"])
        self.assertEqual([row["code"] for row in tampered["results"]], [
            "DRY_RUN_ROW_CONSUMED", "ROW_DIGEST_MISMATCH", "DRY_RUN_ROW_CONSUMED",
            "DRY_RUN_ROW_CONSUMED", "DRY_RUN_ROW_CONSUMED",
        ])
        check_closed(self, tampered)

    def test_release_retraction_preserves_history_and_previous_release_consumes(self):
        previous = self.build()
        before = deepcopy(previous)
        record = self.rehearse(
            previous_release=previous, human_review=REVIEW,
            retraction={"target_type": "release", "target_id": "go-v2", "reason": "fixture withdrawal"},
        )
        self.assertEqual(record["terminal"], "PASS", record["stage_errors"])
        self.assertEqual(record["retraction"]["code"], "RELEASE_RETRACTED")
        self.assertIs(record["retraction"]["history_preserved"], True)
        self.assertEqual(record["retraction"]["history_entries"], 3)
        self.assertEqual(record["consumption"]["status"], "REJECT")
        self.assertEqual(record["consumption"]["code"], "RELEASE_RETRACTED")
        self.assertEqual(record["consumption"]["rejected"], 5)
        self.assertEqual(record["rollback"]["code"], "ROLLBACK_SELECTED")
        self.assertEqual(record["rollback"]["release_id"], "go-v1")
        self.assertEqual(record["fallback_consumption"]["status"], "PASS")
        self.assertEqual(record["fallback_consumption"]["consumed"], 5)
        self.assertEqual(previous, before)
        check_closed(self, record)

    def test_unknown_bucket_and_manifest_explicitly_rejected(self):
        release = self.build()
        release["unknown_manifest_field"] = "unexpected"
        result = go.consume_dry_run_manifest(release, selection=self.selection)
        self.assertEqual((result["status"], result["code"], result["rejected"]),
                         ("REJECT", "RELEASE_INVALID", 5))
        record = self.rehearse(
            retraction={"target_type": "release", "target_id": "missing", "reason": "fixture"},
        )
        self.assertEqual(record["terminal"], "REJECT")
        self.assertEqual(record["reasons"], ["UNKNOWN_RELEASE"])
        self.rows[0]["bucket"] = "未知桶"
        record = self.rehearse()
        self.assertEqual(record["terminal"], "REJECT")
        self.assertEqual(record["reasons"], ["UNKNOWN_BUCKET"])

    def test_rehearsal_rejects_forged_go_selection(self):
        bad = replace(self.selection, rules_digest="b" * 64)
        with self.assertRaises(go.FirstChainError) as caught:
            go.migrate_legacy_rows(self.rows, selection=bad)
        self.assertEqual(caught.exception.code, "PROFILE_MISMATCH")

    def test_cost_reconciliation_and_mismatch(self):
        record = self.rehearse(declared_cost_totals=TOTALS)
        self.assertEqual(record["cost_ledger"]["code"], "COST_RECONCILED")
        self.assertEqual(record["cost_ledger"]["totals"], TOTALS)
        self.assertEqual(record["cost_ledger"]["by_pipeline"]["repair"]["total_tokens"], 11)
        self.assertEqual(record["cost_ledger"]["by_bucket"]["legacy_usable"]["total_tokens"], 14)
        failed = self.rehearse(declared_cost_totals=dict(TOTALS, token_cost=4))
        self.assertEqual(failed["terminal"], "REJECT")
        self.assertEqual(failed["reasons"], ["COST_TOTAL_MISMATCH"])
        self.assertEqual(failed["cost_ledger"]["details"]["mismatches"], [
            {"field": "token_cost", "declared": 4, "computed": 3},
        ])

    def test_human_review_pending_approved_and_forbidden_switch(self):
        pending = self.rehearse()
        approved = self.rehearse(human_review=REVIEW)
        self.assertEqual(pending["conclusion"], "PENDING_HUMAN_REVIEW")
        self.assertEqual(pending["terminal"], "PENDING")
        self.assertEqual(approved["human_review"]["status"], "REHEARSAL_APPROVED")
        self.assertEqual(approved["terminal"], "PASS")
        self.assertEqual(pending["migration_content_key"], approved["migration_content_key"])
        for result in (pending, approved):
            check_closed(self, result)
            self.assertIs(result["dry_run"], True)
            self.assertEqual((result["network_calls"], result["teacher_calls"]), (0, 0))
        forbidden = self.rehearse(human_review=dict(REVIEW, production_enabled=True))
        self.assertEqual(forbidden["terminal"], "REJECT")
        self.assertEqual(forbidden["reasons"], ["FORMAL_SWITCH_FORBIDDEN"])
        check_closed(self, forbidden)
