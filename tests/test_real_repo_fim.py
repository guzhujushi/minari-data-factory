"""Offline acceptance tests for the real-repository FIM first half.

These tests use only fixed commits already present in this repository, create
no production Store writes, call no teacher/network API and keep every derived
record non-training.
"""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from data_factory.common.storage import Store
from data_factory.real_repo_fim import (
    CONDITIONS,
    FIMReject,
    ROOT,
    assign_groups,
    classify_license,
    derive_offline_bundle,
    history_function_sample,
    load_config,
    mask_region,
    register_source_candidates,
    restore_masked_region,
    to_view_record_row,
    verify_fim_sample,
)
from data_factory.trace_capture import VIEW_REQUIRED_FIELDS, record_view, view_record_digest
from data_factory.training_admission import admit_view, build_view_source_index

CONFIG_PATH = ROOT / "configs" / "real_repo_fim_20261226.json"


class RealRepoFIMTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(CONFIG_PATH)
        cls.store_path = ROOT / "data" / "index.sqlite"
        cls.registry_path = ROOT / "data" / "review" / "projects.jsonl"
        cls.store_before = (hashlib.sha256(cls.store_path.read_bytes()).hexdigest()
                            if cls.store_path.exists() else None)
        cls.registry_before = hashlib.sha256(cls.registry_path.read_bytes()).hexdigest()
        cls.bundle = derive_offline_bundle(cls.config, repo_root=ROOT)
        cls.sources = {row["repo_key"]: row for row in cls.bundle["source_selection"]["sources"]}
        cls.samples = {row["sample_id"]: row for row in cls.bundle["fim_samples"]}
        cls.variants = {row["condition"]: row for row in cls.bundle["condition_variants"]}

    def sample(self, suffix):
        matches = [row for key, row in self.samples.items() if key.endswith(suffix) or key == suffix]
        self.assertEqual(len(matches), 1, suffix)
        return matches[0]

    def test_source_selection_license_block_compound_and_existing_registration(self):
        llama = self.sources["meta-llama/llama-models"]
        self.assertEqual(llama["selection"], "blocked_license")
        self.assertFalse(llama["selected"])
        self.assertEqual(llama["license"]["decision"], "blocked")
        self.assertTrue(llama["license"]["hard_block"])
        self.assertFalse(llama["license"]["formal_training_allowed"])
        self.assertIn("license_hard_block", llama["license"]["reason"])
        self.assertFalse(any(row["repo"].lower().endswith("meta-llama/llama-models")
                             for row in self.bundle["fim_samples"]))

        tqdm = self.sources["tqdm/tqdm"]
        self.assertEqual(tqdm["selection"], "skipped_license_review_required")
        self.assertEqual(tqdm["license"]["spdx_expression"], "MPL-2.0 AND MIT")
        self.assertEqual(tqdm["license"]["components"], ["MPL-2.0", "MIT"])
        self.assertEqual(tqdm["license"]["operators"], ["AND"])
        self.assertTrue(tqdm["license"]["compound"])
        self.assertEqual(tqdm["license"]["decision"], "review_required")
        self.assertNotEqual(tqdm["license"]["decision"], "allowed")

        local = self.sources["local:behavior-prototype"]
        self.assertEqual(local["selection"], "selected_local_authored")
        self.assertTrue(local["selected"])
        self.assertEqual(local["license"]["decision"], "local_authored_offline_only")
        self.assertFalse(local["license"]["formal_training_allowed"])
        self.assertEqual(self.bundle["counts"]["sources_total"], 12)
        self.assertEqual(self.bundle["counts"]["sources_selected"], 1)
        self.assertEqual(self.bundle["formal_admission"], "unchanged")
        self.assertEqual(self.bundle["network_calls"], 0)
        self.assertEqual(self.bundle["teacher_calls"], 0)

        # Existing source-management reuse: save only through the existing projects channel.
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            outcomes = register_source_candidates(store, self.bundle["source_selection"]["sources"])
            saved = [row for row in outcomes if row.get("status") == "saved"]
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["record_id"], self.bundle["source_registrations"][0]["record_id"])
            self.assertEqual(len(store.records("projects")), 1)
            self.assertEqual(len((Path(directory) / "review" / "projects.jsonl").read_text().splitlines()), 1)

    def test_license_negative_controls_never_flatten_restriction_or_compound(self):
        blocked = classify_license(
            "LicenseRef-model-specific-custom",
            allowed_spdx=["LicenseRef-model-specific-custom"],
            hard_block_terms=["to improve any other large language model"],
            evidence={
                "current_scope_decision": "rejected",
                "license_gate": "BLOCKED_CURRENT_SCOPE",
                "quotes": [{"quote": "to improve any other large language model"}],
            },
        )
        self.assertEqual(blocked["decision"], "blocked")
        self.assertTrue(blocked["hard_block"])
        self.assertFalse(blocked["formal_training_allowed"])

        compound = classify_license(
            "MPL-2.0 AND MIT",
            allowed_spdx=["MPL-2.0", "MIT"],
        )
        self.assertEqual(compound["spdx_expression"], "MPL-2.0 AND MIT")
        self.assertEqual(compound["components"], ["MPL-2.0", "MIT"])
        self.assertEqual(compound["operators"], ["AND"])
        self.assertTrue(compound["compound"])
        self.assertEqual(compound["decision"], "review_required")

    def test_remote_license_allowed_sources_skip_without_local_snapshot(self):
        mit = self.sources["more-itertools/more-itertools"]
        self.assertEqual(mit["license"]["decision"], "allowed")
        self.assertEqual(mit["selection"], "skipped_no_local_snapshot")
        self.assertFalse(mit["selected"])
        self.assertFalse(mit["local_available"])

    def test_mask_is_reversible_and_snapshot_matches_fixed_git_content(self):
        for sample in self.bundle["fim_samples"]:
            result = verify_fim_sample(sample, ROOT)
            self.assertTrue(result["consistent"], (sample["sample_id"], result["reasons"]))
            self.assertTrue(result["checks"]["file_source_check"]["raw_bytes_match_text"])
            visible = sample["model_visible"]
            private = sample["private"]
            snapshot = private["source_snapshot"]
            source = snapshot["source_text"]
            self.assertEqual(visible["prefix"] + private["target_text"] + visible["suffix"], source)
            self.assertEqual(visible["prefix"] + visible["masker"] + visible["suffix"],
                             visible["masked_source"])
            restored = restore_masked_region(visible["masked_source"], {
                "prefix": visible["prefix"], "marker": visible["masker"],
                "suffix": visible["suffix"], "target": private["target_text"],
            })
            self.assertEqual(restored, source)
            self.assertTrue(private["reversibility"]["masked_source_parses"])
            self.assertNotIn(private["target_text"], json.dumps(visible, ensure_ascii=False))

        scratch = "a = 1\nb = 2\nc = 3\n"
        region = mask_region(scratch, 2, 2, "DF_FIM_MASK scratch")
        self.assertEqual(region["masked"], "a = 1\n# DF_FIM_MASK scratch\nc = 3\n")
        self.assertEqual(restore_masked_region(region["masked"], region), scratch)
        with self.assertRaises(FIMReject) as raised:
            restore_masked_region(region["masked"].replace("c = 3", "c = 4"), region)
        self.assertEqual(raised.exception.code, "mask_anchor_mismatch")

    def test_snapshot_tamper_is_detected(self):
        sample = self.sample("history-join-type")
        broken = copy.deepcopy(sample)
        broken["private"]["source_snapshot"]["source_text"] += "\n# tampered\n"
        result = verify_fim_sample(broken, ROOT)
        self.assertFalse(result["consistent"])
        self.assertIn("snapshot_text_mismatch", result["reasons"])
        broken_target = copy.deepcopy(sample)
        broken_target["private"]["target_text"] = "return None\n"
        result = verify_fim_sample(broken_target, ROOT)
        self.assertFalse(result["consistent"])
        self.assertIn("prefix_suffix_target_not_source", result["reasons"])

    def test_history_parent_child_real_modification_pairs(self):
        self.assertEqual(self.bundle["counts"]["history_pairs"], 2)
        function_pair = next(row for row in self.bundle["history_pairs"]
                             if row.get("scope") == "function_body")
        region_pair = next(row for row in self.bundle["history_pairs"]
                           if row.get("scope") == "code_region")
        for pair in (function_pair, region_pair):
            self.assertEqual(pair["status"], "paired")
            self.assertEqual(pair["parent_commit"], "69be281de87e30b7323b537cf3c37edb4fdfd2e1")
            self.assertEqual(pair["child_commit"], "86d6afd97999cd4150d23081ca6d7d33fff1426f")
            self.assertTrue(pair["direct_parent"])
            self.assertTrue(pair["actual_modification"])
            self.assertNotEqual(pair["old_region_sha256"], pair["new_region_sha256"])
            self.assertEqual(len(pair["diff_hunk_sha256"]), 64)
        self.assertEqual(region_pair["old_span"], [97, 96])
        self.assertEqual(region_pair["new_span"], [119, 174])
        self.assertIn("def finite_member", region_pair["new_region_text"])

        child = self.sample("history-join-type")
        self.assertEqual(child["history"]["new_region_text"], child["private"]["target_text"])
        self.assertTrue(child["history"]["old_region_text"])
        self.assertNotEqual(child["private"]["target_text"], child["history"]["old_region_text"])

        wrong_parent = "4e449c06aa7545fb58bdcbaf1ccbe0b4cc917d03"
        with self.assertRaises(FIMReject) as raised:
            history_function_sample(
                repo_root=ROOT, repo="local:behavior-prototype",
                parent_commit=wrong_parent,
                child_commit="86d6afd97999cd4150d23081ca6d7d33fff1426f",
                path="behavior_proto/profile.py", symbol="join_type",
                marker="DF_FIM_MASK wrong-parent",
                source_license={"decision": "local_authored_offline_only"},
                contamination={"status": "not_matched"},
            )
        self.assertEqual(raised.exception.code, "not_direct_parent")

    def test_code_region_sample_and_deterministic_skip_records(self):
        regions = [row for row in self.bundle["fim_samples"] if row["source_kind"] == "code_region"]
        self.assertEqual(len(regions), 1)
        region = regions[0]
        self.assertIsNone(region["symbol"])
        self.assertIn("# DF_FIM_MASK region ", region["model_visible"]["masker"])
        self.assertIn("def finite_member", region["private"]["target_text"])
        self.assertIn("def union_type", region["private"]["target_text"])
        self.assertTrue(region["private"]["reversibility"]["masked_source_parses"])
        skipped_reasons = {row.get("reason") for row in self.bundle["skipped"]
                           if row.get("target") == "history-code-region"}
        self.assertIn("below_min_new_lines", skipped_reasons)
        self.assertEqual(self.bundle["counts"]["skipped"], len(self.bundle["skipped"]))

    def test_four_condition_variants_have_distinct_shapes_and_hidden_targets(self):
        self.assertEqual(set(self.variants), set(CONDITIONS))
        base_id = self.sample("history-join-type")["sample_id"]
        for condition, variant in self.variants.items():
            self.assertIs(variant["training_eligible"], False)
            self.assertEqual(variant["condition"], condition)
            self.assertEqual(variant["base_sample_id"], base_id)
            self.assertFalse(variant["independent_supervision"])
            self.assertEqual(variant["teacher_calls"], 0)
            self.assertEqual(variant["network_calls"], 0)
            self.assertIn("target_text", variant["visibility"]["hidden_target"])
            self.assertIn("source_snapshot", variant["visibility"]["private_oracle"])
            visible_text = json.dumps(variant["model_visible"], ensure_ascii=False)
            self.assertNotIn(variant["private"]["target_text"], visible_text)

        sufficient = self.variants["sufficient_information"]["model_visible"]
        self.assertIn("dependencies", sufficient)
        self.assertIn("public_contract", sufficient)
        self.assertNotIn("query_catalog", sufficient)
        self.assertNotIn("cache", sufficient)

        queryable = self.variants["queryable"]
        self.assertIn("query_catalog", queryable["model_visible"])
        self.assertNotIn("dependencies", queryable["model_visible"])
        self.assertEqual(queryable["runtime_fixtures"]["get_dependency_context"]["status"], "OK")
        self.assertEqual(queryable["runtime_fixtures"]["get_public_contract"]["status"], "OK")

        cache = self.variants["cache_invalidated"]["model_visible"]["cache"]
        self.assertEqual(cache["status"], "INVALIDATED")
        self.assertEqual(cache["stale_revision"], "69be281de87e30b7323b537cf3c37edb4fdfd2e1")
        self.assertEqual(cache["current_revision"], "86d6afd97999cd4150d23081ca6d7d33fff1426f")
        self.assertNotEqual(cache["cached_file_sha256"], cache["current_file_sha256"])
        self.assertTrue(cache["stale_cached_answer_is_not_authoritative"])

        unavailable = self.variants["tool_unavailable"]["model_visible"]
        self.assertEqual(unavailable["tool_availability"]["repository_query"]["status"], "UNAVAILABLE")
        self.assertEqual(unavailable["tool_availability"]["repository_query"]["error_code"], "TOOL_UNAVAILABLE")
        self.assertTrue(unavailable["fallback"]["allowed"])
        self.assertTrue(unavailable["fallback"]["must_not_fabricate_observations"])
        self.assertIn("claim_query_success", unavailable["output_contract"]["forbidden_actions"])

    def test_grouping_prevents_cross_split_and_repeated_supervision(self):
        grouping = self.bundle["grouping"]
        self.assertEqual(grouping["counts"]["groups"], 2)
        for group_id, group in grouping["groups"].items():
            self.assertEqual(group["split"], grouping["records"][group["record_ids"][0]]["split"])
            self.assertTrue(all(grouping["records"][record_id]["split"] == group["split"]
                                for record_id in group["record_ids"]))
            self.assertEqual(group["training_eligible"], False)
        shared_group = next(group for group in grouping["groups"].values()
                            if len(group["record_ids"]) == 6)
        self.assertEqual(shared_group["distinct_supervision_count"], 1)
        independent = [record_id for record_id in shared_group["record_ids"]
                       if grouping["records"][record_id]["independent_supervision"]]
        self.assertEqual(len(independent), 1)

        left = copy.deepcopy(self.sample("history-join-type"))
        right = copy.deepcopy(self.sample("history-join-type"))
        left["sample_id"] = "fim:conflict-left"
        right["sample_id"] = "fim:conflict-right"
        left["split"] = "validation"
        right["split"] = "test"
        with self.assertRaises(FIMReject) as raised:
            assign_groups([left, right])
        self.assertEqual(raised.exception.code, "same_source_cross_set")

        existing = [{"lineage_group": self.sample("history-join-type")["group_id"],
                     "split": "test", "task_id": "prior"}]
        with self.assertRaises(FIMReject) as raised:
            assign_groups([self.sample("history-join-type")], existing_assignments=existing)
        self.assertEqual(raised.exception.code, "same_source_cross_set")

        # Overlapping edit intervals in one fixed snapshot merge even if a caller
        # supplied different upstream group labels.
        overlap_a = copy.deepcopy(self.sample("history-join-type"))
        overlap_b = copy.deepcopy(self.sample("history-join-type"))
        overlap_a["sample_id"] = "fim:overlap-a"
        overlap_b["sample_id"] = "fim:overlap-b"
        overlap_a["source_group_id"] = "group-a"
        overlap_b["source_group_id"] = "group-b"
        merged = assign_groups([overlap_a, overlap_b])
        self.assertEqual(merged["counts"]["groups"], 1)
        self.assertEqual(merged["records"]["fim:overlap-a"]["group_id"],
                         merged["records"]["fim:overlap-b"]["group_id"])

    def test_view_record_reuse_and_formal_admission_unchanged(self):
        sample = self.sample("cp-join-type")
        row = to_view_record_row(sample, run="fim-offline-run", node="root",
                                 invocation="fim-offline-invocation")
        for field in VIEW_REQUIRED_FIELDS:
            self.assertIn(field, row)
        self.assertIs(row["training_eligible"], False)
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            record_id = record_view(store, row)
            stored = store.get("raw", record_id)
            self.assertIsNotNone(stored)
            self.assertEqual(stored["kind"], "lw-view-record")
            self.assertIs(stored["training_eligible"], False)
            self.assertEqual(stored["view_digest"], view_record_digest(stored))
            source_index = build_view_source_index([stored])
            reasons = admit_view(stored, source_index)
            self.assertIn("purpose_not_admitted:fim_offline_design", reasons)
            self.assertNotIn("forged_training_eligible", reasons)
        bad_sample = copy.deepcopy(sample)
        bad_sample["training_eligible"] = True
        with self.assertRaises(FIMReject):
            to_view_record_row(bad_sample, run="r", node="n", invocation="i")

    def test_bundle_is_deterministic_offline_and_reuses_existing_interfaces(self):
        second = derive_offline_bundle(self.config, repo_root=ROOT)
        self.assertEqual(json.dumps(self.bundle, sort_keys=True, ensure_ascii=False),
                         json.dumps(second, sort_keys=True, ensure_ascii=False))
        self.assertIs(self.bundle["training_eligible"], False)
        self.assertEqual(self.bundle["formal_admission"], "unchanged")
        self.assertEqual(self.bundle["counts"]["fim_samples"], 3)
        self.assertEqual(self.bundle["counts"]["condition_variants"], 4)
        self.assertEqual(self.bundle["counts"]["history_pairs"], 2)
        self.assertEqual(self.bundle["reuse"]["role_queue"]["used"], False)
        self.assertEqual(self.bundle["reuse"]["teacher"]["used"], False)
        self.assertEqual(self.bundle["reuse"]["network"]["used"], False)
        self.assertFalse(self.bundle["reuse"]["dataset_exporter"]["formal_admission_changed"])
        self.assertIn("project_candidate", self.bundle["reuse"]["source_management"]["schema"])
        store_after = (hashlib.sha256(self.store_path.read_bytes()).hexdigest()
                       if self.store_path.exists() else None)
        self.assertEqual(self.store_before, store_after)
        self.assertEqual(self.registry_before,
                         hashlib.sha256(self.registry_path.read_bytes()).hexdigest())
        text = json.dumps(self.bundle, ensure_ascii=False)
        self.assertNotIn("/tmp/", text)


if __name__ == "__main__":
    unittest.main()
