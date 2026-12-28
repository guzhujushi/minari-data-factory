"""Offline deterministic replay for the P0-01b golden baseline.

The test reads only the committed golden manifest and committed historical
sources.  It never touches ``reports/data_factory/runs/``, never reads
``.env`` or secrets, never opens a network connection, and never calls a
model or teacher API.  Every derived record stays ``training_eligible=False``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from data_factory import bidirectional_recovery as recovery_mod
from data_factory import cp_minimal as cp
from data_factory import eight_views
from data_factory import layered_admission
from data_factory import layered_harness as layered
from data_factory import real_repo_fim as fim
from data_factory import real_repo_teacher as real_teacher
from data_factory import trial7_manifest as t7
from data_factory.common.schema import ROOT, canonical, digest
from data_factory.common.storage import Store

MANIFEST_PATH = ROOT / "reports" / "data_factory" / "p0_01b_golden_manifest_20261228.json"
BUNDLE_PATH = ROOT / "reports" / "data_factory" / "real_repo_fim_20261226" / "offline_bundle.json"
TRIAL7_MANIFEST_PATH = ROOT / "reports" / "data_factory" / "TRIAL7_MANIFEST_20261227.json"
FIM_CONFIG_PATH = ROOT / "configs" / "real_repo_fim_20261226.json"


class OfflineProducer:
    """Tiny in-process test double; no HTTP client and no model provider."""

    mode = "offline-fixture"

    def __init__(self, output):
        self.output = output
        self.requests = []

    def propose(self, request):
        self.requests.append(copy.deepcopy(request))
        return {
            "data": copy.deepcopy(self.output),
            "transport": "offline-fixture",
        }


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _all_keys(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _all_keys(child)
    elif isinstance(value, list):
        for item in value:
            yield from _all_keys(item)


class GoldenReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        cls.samples = {row["id"]: row for row in cls.manifest["samples"]}
        cls.bundle = json.loads(BUNDLE_PATH.read_text(encoding="utf-8"))
        cls.trial7_manifest = json.loads(TRIAL7_MANIFEST_PATH.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # Manifest invariants and immutable historical digests

    def test_manifest_invariants_and_historical_digests_unchanged(self):
        manifest = self.manifest
        self.assertEqual(manifest["schema_version"], "minari-p0-01b-golden-manifest-0.1")
        self.assertEqual(manifest["ticket"], "P0-01b")
        self.assertEqual(
            manifest["baseline_head"],
            "aed4d40cb0b395ccb1cea5e3ca11473b2e8c73a5",
        )
        self.assertEqual(manifest["baseline_head_short"], "aed4d40")
        constraints = manifest["constraints"]
        self.assertIs(constraints["read_only"], True)
        self.assertEqual(constraints["network_calls"], 0)
        self.assertEqual(constraints["teacher_calls"], 0)
        self.assertIs(constraints["formal_export_allowed"], False)
        self.assertIs(constraints["training_eligible"], False)
        self.assertIs(constraints["runs_required"], False)
        self.assertIs(constraints["frozen_contracts_changed"], False)

        # Historical evidence files must keep their locked SHA256 values.
        for relative, expected_digest in manifest["source_digests"].items():
            path = ROOT / relative
            self.assertTrue(path.is_file(), relative)
            self.assertEqual(_sha256_file(path), expected_digest, relative)

        # Trial7 manifest and FIM bundle anchors.
        self.assertEqual(
            digest(self.trial7_manifest),
            manifest["anchors"]["trial7_manifest_canonical_digest"],
        )
        self.assertIs(self.trial7_manifest["training_eligible"], False)
        self.assertIs(self.trial7_manifest["formal_export_allowed"], False)
        real_repo = self.trial7_manifest["task_families"]["real_repo"]
        self.assertEqual(
            real_repo["fim_bundle_digest"],
            manifest["anchors"]["trial7_fim_bundle_canonical_digest"],
        )
        self.assertEqual(
            real_repo["bundle_digest"],
            manifest["anchors"]["trial7_completion_bundle_digest"],
        )
        self.assertEqual(
            _sha256_file(BUNDLE_PATH),
            manifest["anchors"]["trial7_fim_bundle_file_sha256"],
        )
        self.assertEqual(
            digest(self.bundle),
            manifest["anchors"]["trial7_fim_bundle_canonical_digest"],
        )
        summary = manifest["fim_bundle_summary"]
        self.assertEqual(summary["formal_admission"], self.bundle["formal_admission"])
        self.assertIs(summary["training_eligible"], False)
        self.assertIs(self.bundle["training_eligible"], False)
        self.assertEqual(summary["network_calls"], self.bundle["network_calls"])
        self.assertEqual(summary["teacher_calls"], self.bundle["teacher_calls"])
        self.assertIs(summary["store_written"], False)
        self.assertIs(self.bundle["store_written"], False)
        self.assertEqual(summary["counts"], self.bundle["counts"])

        # Every golden entry is self-contained, non-training, and has no
        # private oracle payload embedded.
        self.assertEqual(len(manifest["samples"]), 11)
        self.assertEqual(len(self.samples), len(manifest["samples"]))
        types = [row["type"] for row in manifest["samples"]]
        self.assertEqual(types.count("trial7_fim_fixed_source"), 3)
        self.assertEqual(types.count("trial7_fim_history_pair"), 2)
        self.assertEqual(types.count("completion_exact"), 1)
        self.assertEqual(types.count("completion_nonexact"), 1)
        self.assertEqual(types.count("l2_wrong_reference"), 1)
        self.assertEqual(types.count("recovery_upward_request"), 1)
        self.assertEqual(types.count("recovery_feedback_resume"), 1)
        self.assertEqual(types.count("missing_parent_preflight"), 1)
        for row in manifest["samples"]:
            for field in ("id", "type", "provenance", "minimal_fields", "expected"):
                self.assertIn(field, row, row.get("id"))
            self.assertIs(row["training_eligible"], False, row["id"])
            source_path = row["provenance"].get("source_path")
            if source_path:
                self.assertNotIn("/runs/", source_path, row["id"])
                self.assertTrue((ROOT / source_path).is_file(), row["id"])
        forbidden = {
            "target_text",
            "expected_source_text",
            "expected_replacement_text",
            "hidden_cases",
            "oracle_cases",
            "private_canary",
            "canary",
        }
        self.assertTrue(forbidden.isdisjoint(set(_all_keys(manifest))))

    def test_eight_view_inventory_and_boundaries(self):
        inventory = self.manifest["eight_view_inventory"]
        self.assertEqual(inventory["total"], 81)
        self.assertEqual(inventory["real_model_views"], 74)
        self.assertEqual(inventory["original_fim_views"], 7)
        counts = inventory["counts"]
        self.assertEqual(sum(counts.values()), inventory["total"])
        self.assertEqual(set(counts), set(layered_admission.VIEW_TYPES))
        self.assertEqual(set(counts), set(eight_views.LAYER_FOR_VIEW))
        self.assertEqual(
            counts,
            {
                "INTERACTION": 2,
                "GROUNDING": 18,
                "REASONING": 14,
                "IMPLEMENTATION-FIM": 23,
                "REVERSE_TRANSLATION": 0,
                "RECOVERY": 24,
                "DELIVERY": 0,
                "REVIEW-PREFERENCE": 0,
            },
        )
        not_run = {"REVERSE_TRANSLATION", "DELIVERY", "REVIEW-PREFERENCE"}
        for view in not_run:
            self.assertEqual(counts[view], 0)
            self.assertEqual(inventory["status"][view], "NOT_RUN")
            self.assertIn(view, inventory["not_run_reasons"])
            self.assertTrue(inventory["not_run_reasons"][view])
        for view in set(counts) - not_run:
            self.assertEqual(inventory["status"][view], "READY")
        self.assertIs(inventory["training_eligible"], False)

    # ------------------------------------------------------------------
    # Trial7 FIM fixed-source samples and parent/child history pairs

    def test_trial7_fim_fixed_source_and_history_pair_replay(self):
        config = fim.load_config(FIM_CONFIG_PATH)
        derived = fim.derive_offline_bundle(config, repo_root=ROOT)
        self.assertEqual(derived, self.bundle)
        self.assertEqual(digest(derived), self.manifest["anchors"]["trial7_fim_bundle_canonical_digest"])
        for commit in self.manifest["fim_bundle_summary"]["required_commits"]:
            self.assertRegex(commit, r"^[0-9a-f]{40}$")
            self.assertTrue(cp.git_commit_exists(ROOT, commit), commit)

        samples_by_id = {row["sample_id"]: row for row in self.bundle["fim_samples"]}
        fim_entries = [
            row for row in self.manifest["samples"]
            if row["type"] == "trial7_fim_fixed_source"
        ]
        self.assertEqual(len(fim_entries), 3)
        for entry in fim_entries:
            minimal = entry["minimal_fields"]
            sample = samples_by_id[minimal["sample_id"]]
            for field in ("source_kind", "commit", "path", "symbol"):
                self.assertEqual(sample.get(field), minimal[field], (entry["id"], field))
            self.assertEqual(
                (sample.get("private") or {}).get("target_sha256"),
                minimal["target_sha256"],
                (entry["id"], "target_sha256"),
            )
            if minimal["history"] is None:
                self.assertIsNone(sample.get("history"))
                self.assertIsNone(entry["expected"]["history_parent_direct"])
            else:
                history = sample["history"]
                for field in ("status", "parent_commit", "child_commit", "scope", "pair_sha256"):
                    self.assertEqual(history.get(field), minimal["history"][field], (entry["id"], field))
                self.assertEqual(
                    fim._direct_parent(ROOT, minimal["history"]["child_commit"]),
                    minimal["history"]["parent_commit"],
                )
                self.assertIs(entry["expected"]["history_parent_direct"], True)
            result = fim.verify_fim_sample(sample, ROOT)
            self.assertIs(result["consistent"], entry["expected"]["consistent"], entry["id"])
            self.assertEqual(result["reasons"], entry["expected"]["reasons"], entry["id"])
            self.assertIs(sample["training_eligible"], False)
            view_row = fim.to_view_record_row(
                sample, run="p0-01b", node="p0-01b-replay", invocation="p0-01b-replay",
            )
            self.assertIs(view_row["training_eligible"], False)

        pairs_by_scope = {row["scope"]: row for row in self.bundle["history_pairs"]}
        pair_entries = [
            row for row in self.manifest["samples"]
            if row["type"] == "trial7_fim_history_pair"
        ]
        self.assertEqual(len(pair_entries), 2)
        for entry in pair_entries:
            minimal = entry["minimal_fields"]
            pair = pairs_by_scope[minimal["scope"]]
            for field in (
                "status", "parent_commit", "child_commit", "path", "symbol",
                "direct_parent", "actual_modification", "old_region_sha256",
                "new_region_sha256", "diff_hunk_sha256", "pair_sha256",
            ):
                self.assertEqual(pair.get(field), minimal[field], (entry["id"], field))
            self.assertEqual(
                fim._direct_parent(ROOT, minimal["child_commit"]),
                minimal["parent_commit"],
            )
            self.assertEqual(
                digest({key: value for key, value in pair.items() if key != "pair_sha256"}),
                pair["pair_sha256"],
            )
            self.assertEqual(pair["status"], entry["expected"]["status"])
            self.assertIs(pair["direct_parent"], entry["expected"]["direct_parent"])
            self.assertIs(pair["actual_modification"], entry["expected"]["actual_modification"])
            self.assertIs(pair["training_eligible"], False)

    # ------------------------------------------------------------------
    # Completion reconstruction: exact PASS vs non-exact UNKNOWN

    def test_completion_exact_and_nonexact_replay(self):
        built = real_teacher.build_tasks_from_bundle(
            self.bundle,
            repo_root=ROOT,
            config=self.manifest["completion_rebuild_config"],
        )
        manifest_tasks = {
            row["id"]: row
            for row in self.trial7_manifest["task_families"]["real_repo"]["tasks"]
        }
        selected = [
            task for task in built["tasks"]
            if task["task_kind"] == "completion"
            and task["condition"] in ("base",) + fim.CONDITIONS
        ]
        self.assertEqual(len(selected), 5)
        for task in selected:
            self.assertIn(task["task_id"], manifest_tasks)
            self.assertEqual(digest(task), manifest_tasks[task["task_id"]]["task_digest"])
            self.assertIs(manifest_tasks[task["task_id"]]["training_eligible"], False)
        selected_public_bundle = {
            "schema_version": built["schema_version"],
            "tasks": sorted(copy.deepcopy(selected), key=lambda row: row["task_id"]),
            "training_eligible": False,
        }
        self.assertEqual(
            digest(selected_public_bundle),
            self.trial7_manifest["task_families"]["real_repo"]["bundle_digest"],
        )
        self.assertEqual(
            digest(selected_public_bundle),
            self.manifest["anchors"]["trial7_completion_bundle_digest"],
        )

        for sample_id in ("golden:completion:exact", "golden:completion:nonexact"):
            entry = self.samples[sample_id]
            minimal = entry["minimal_fields"]
            task = next(row for row in selected if row["task_id"] == minimal["task_id"])
            oracle = built["private_oracles"][minimal["task_id"]]
            self.assertEqual(task["task_kind"], minimal["task_kind"])
            self.assertEqual(task["condition"], minimal["condition"])
            self.assertEqual(task["path"], minimal["path"])
            self.assertEqual(task["symbol"], minimal["symbol"])
            self.assertEqual(task["commit"], minimal["commit"])
            self.assertEqual(digest(task), minimal["task_digest"])
            self.assertEqual(oracle["base_hash"], minimal["base_hash"])
            self.assertEqual(oracle["region"], minimal["region"])
            self.assertEqual(oracle["marker"].rstrip("\n"), minimal["masked_line"])
            self.assertEqual(
                _sha256_text(oracle["expected_source_text"]),
                minimal["expected_source_sha256"],
            )

            candidate = minimal["candidate"]
            if entry["type"] == "completion_exact":
                replacement = oracle["expected_replacement_text"]
                self.assertEqual(
                    _sha256_text(replacement),
                    candidate["expected_replacement_sha256"],
                )
            else:
                replacement = candidate["replacement_text"]
                self.assertEqual(_sha256_text(replacement), candidate["replacement_sha256"])
                self.assertEqual(candidate["original"], minimal["masked_line"])
            patch = {
                "kind": "l3_local_edit",
                "target": minimal["task_id"],
                "path": minimal["path"],
                "mode": "patch",
                "start_line": minimal["region"]["start_line"],
                "end_line": minimal["region"]["end_line"],
                "original": minimal["masked_line"],
                "replacement": replacement,
                "base_hash": minimal["base_hash"],
            }
            with tempfile.TemporaryDirectory() as tmp:
                store = Store(Path(tmp) / "store")
                verdict = real_teacher.verify_candidate(
                    store, task, oracle, "L3", entry["id"], patch,
                )
                expected = entry["expected"]
                self.assertEqual(verdict["status"], expected["status"], entry["id"])
                self.assertIs(verdict["executed"], expected["executed"], entry["id"])
                self.assertIs(verdict["honest_unknown"], expected["honest_unknown"], entry["id"])
                self.assertIs(verdict["negative_sample"], expected["negative_sample"], entry["id"])
                self.assertEqual(verdict["checks"]["functional_correctness"], "UNKNOWN")
                self.assertIs(
                    verdict["checks"]["syntax_parse"],
                    expected["checks"]["syntax_parse"] == "PASS",
                )
                self.assertIs(
                    verdict["checks"]["exact_source_reconstruction"],
                    expected["checks"]["exact_source_reconstruction"] == "PASS",
                )
                cases = {
                    row["name"]: row["status"]
                    for row in ((verdict.get("test_result") or {}).get("cases") or [])
                    if isinstance(row, dict)
                }
                self.assertEqual(cases, expected["checks"], entry["id"])
                self.assertIs(verdict["training_eligible"], False)
                for record in store.records("raw"):
                    self.assertIsNot(record.get("training_eligible"), True)

            if entry["type"] == "completion_nonexact":
                self.assertNotEqual(verdict["status"], "PASS")
                self.assertIs(verdict["negative_sample"], False)
                self.assertEqual(verdict["checks"]["functional_correctness"], "UNKNOWN")

    # ------------------------------------------------------------------
    # L2 wrong reference: goal_ref=root must stay a schema error

    def test_l2_goal_ref_root_schema_error_replay(self):
        entry = self.samples["golden:l2:goal-ref-root"]
        minimal = entry["minimal_fields"]
        tasks = {task["id"]: task for task in t7.independent_role_task_definitions()}
        task = tasks[minimal["task_id"]]
        self.assertEqual(task["role"], minimal["role"])
        self.assertEqual(task["view"], minimal["view"])
        self.assertEqual(
            digest({key: task[key] for key in ("id", "role", "view", "description", "projection")}),
            minimal["task_digest"],
        )
        self.assertEqual(digest(task["projection"]), minimal["projection_digest"])
        row = next(
            item for item in self.trial7_manifest["task_families"]["independent_roles"]["tasks"]
            if item["id"] == minimal["task_id"]
        )
        self.assertEqual(row["task_digest"], minimal["task_digest"])
        self.assertEqual(row["projection_digest"], minimal["projection_digest"])
        self.assertIs(row["training_eligible"], False)

        # The unmodified reference output validates; only the goal_ref override fails.
        validated = layered.validate_role_output(
            "L2", copy.deepcopy(task["reference_output"]),
            projection=task["projection"], view=task["view"],
        )
        self.assertEqual(validated["kind"], "l2_behavior_plan")

        plan = copy.deepcopy(task["reference_output"])
        plan.update(minimal["override"])
        expected = entry["expected"]
        with self.assertRaises(layered.LayeredSchemaError) as raised:
            layered.validate_role_output(
                "L2", plan, projection=task["projection"], view=task["view"],
            )
        error = raised.exception
        self.assertEqual(error.code, expected["error_code"])
        self.assertEqual(error.field, expected["field"])
        self.assertEqual(error.details.get("actual"), expected["actual"])
        self.assertEqual(error.details.get("code"), expected["error_code"])

        envelope = layered._trajectory_error(error)
        self.assertEqual(envelope["category"], expected["category"])
        self.assertEqual(envelope["details"]["code"], expected["error_code"])
        self.assertEqual(envelope["details"]["field"], expected["field"])
        self.assertEqual(envelope["details"]["actual"], expected["actual"])

        verdict = t7.verify_role_task(task, plan)
        self.assertEqual(verdict["status"], expected["verify_role_task_status"])
        self.assertIs(verdict["checks"]["role_output_valid"], False)
        self.assertIs(verdict["training_eligible"], False)

    # ------------------------------------------------------------------
    # Recovery pair: upward request -> verified feedback -> delivery lineage

    def test_recovery_request_to_feedback_pair_replay(self):
        request_entry = self.samples["golden:recovery:request"]
        feedback_entry = self.samples["golden:recovery:feedback"]
        request_fields = request_entry["minimal_fields"]
        feedback_fields = feedback_entry["minimal_fields"]
        self.assertEqual(feedback_fields["request_entry"], request_entry["id"])
        self.assertEqual(feedback_fields["task_id"], request_fields["task_id"])
        self.assertEqual(feedback_fields["node_id"], request_fields["node_id"])

        task_id = request_fields["task_id"]
        node_id = request_fields["node_id"]
        contract = copy.deepcopy(request_fields["evidence_contract"])
        path = contract["path"]
        projection = {
            "node_id": node_id,
            "task": "Complete binding_counts(records) using the verified interface contract",
            "path": path,
            "region": {"start_line": 1, "end_line": 10},
        }
        gap = {
            "kind": request_fields["gap_kind"],
            "target": node_id,
            "status": "UNKNOWN",
            "gap": {
                "category": "CONTEXT",
                "description": "need binding_counts interface contract",
                "missing": [request_fields["missing"]],
                "needed_from": "L2",
            },
        }

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "store")
            producer = OfflineProducer(gap)
            runtime = layered.LayeredRuntime(
                producer,
                store=store,
                run_id=request_fields["run_id"],
                repo={path: "def binding_counts(records):\n    return value\n"},
            )
            original = runtime.invoke(
                "L3", projection,
                trajectory_id="p0-01b-original-traj",
                invocation_id="p0-01b-original-call",
                task_id=task_id,
            )
            self.assertEqual(original["content"]["kind"], "l3_need_context")

            runtime.cache_information(
                request_fields["cache_key"],
                contract,
                source=contract["source"],
                revision=contract["revision"],
                verified=True,
                verify_source=lambda value, source, revision: (
                    value == contract
                    and source == contract["source"]
                    and revision == contract["revision"]
                ),
            )
            recovery = runtime.request_information(
                original,
                task_id=task_id,
                category=request_fields["category"],
                missing=request_fields["missing"],
                why=request_fields["why"],
                expected_evidence=request_fields["expected_evidence"],
                blocked=request_fields["blocked"],
                cache_key=request_fields["cache_key"],
                revision=request_fields["revision"],
                tool=None,
                validate_observation=lambda value: value == contract,
            )
            self.assertEqual(recovery["status"], request_entry["expected"]["status"])
            self.assertEqual(recovery["source"], request_entry["expected"]["source"])
            self.assertIs(recovery["training_eligible"], False)
            self.assertEqual(recovery["original_trajectory_id"], "p0-01b-original-traj")
            self.assertEqual(recovery["original_invocation_id"], "p0-01b-original-call")
            self.assertEqual(recovery["evidence"]["value"], contract)
            self.assertEqual(recovery["evidence"]["evidence_ref"], digest(contract))
            steps = [
                row["step"] for row in store.records("raw")
                if row.get("kind") == "layered-information-recovery"
                and row.get("request_id") == recovery["request_id"]
            ]
            self.assertIn(request_entry["expected"]["request_step"], steps)
            self.assertIn(request_entry["expected"]["evidence_step"], steps)

            resumed_candidate = copy.deepcopy(feedback_fields["resumed_candidate"])
            producer.output = resumed_candidate

            def verify_resumed(result):
                content = result.get("content")
                if not isinstance(content, dict) or content != resumed_candidate:
                    return False
                rendered = canonical(content)
                return all(key in rendered for key in contract["return_keys"])

            resumed = runtime.resume_information(
                recovery, projection, verify_result=verify_resumed,
            )
            self.assertEqual(resumed["recovery_verification"], feedback_entry["expected"]["verification_status"])
            self.assertEqual(resumed["content"], resumed_candidate)

            l0_projection = {
                "node_id": node_id,
                "request": "Deliver the independently verified recovery result",
                "constraints": ["report verified result only"],
            }
            producer.output = copy.deepcopy(feedback_fields["delivery"])
            delivery = runtime.invoke(
                "L0", l0_projection,
                trajectory_id="p0-01b-delivery-traj",
                invocation_id="p0-01b-delivery-call",
                task_id=task_id,
            )
            delivery_record = runtime.record_information_delivery(
                delivery,
                task_id=task_id,
                node_id=node_id,
                request_id=recovery["request_id"],
                verify_delivery=lambda message: (
                    (message.get("content") or {}).get("status") == "DELIVERED"
                ),
            )
            self.assertEqual(
                delivery_record["delivery_verification"],
                feedback_entry["expected"]["delivery_verification"],
            )

            lineage = runtime.inspect_information_lineage(
                request_id=recovery["request_id"],
                task_id=task_id,
                node_id=node_id,
                delivery_ref=delivery_record["delivery_ref"],
            )
            self.assertIs(lineage["complete"], feedback_entry["expected"]["lineage_complete"])
            self.assertEqual(lineage["missing"], feedback_entry["expected"]["missing"])
            self.assertEqual(lineage["task_id"], task_id)
            self.assertEqual(lineage["node_id"], node_id)
            self.assertIs(lineage["storage_ok"], True)
            self.assertTrue(set(feedback_fields["required_steps"]) <= set(lineage["steps"]))
            self.assertEqual(
                lineage["original_trajectory"]["call_kind"],
                feedback_fields["expected_trajectories"]["original"],
            )
            self.assertEqual(
                lineage["recovery_trajectory"]["call_kind"],
                feedback_fields["expected_trajectories"]["recovery"],
            )
            self.assertNotEqual(
                lineage["original_trajectory"]["invocation_id"],
                lineage["recovery_trajectory"]["invocation_id"],
            )
            self.assertIs(lineage["training_eligible"], False)

            resume_rows = [
                row for row in store.records("raw")
                if row.get("kind") == "layered-information-recovery"
                and row.get("step") == "RESUME_RESULT"
                and row.get("request_id") == recovery["request_id"]
            ]
            self.assertEqual(len(resume_rows), 1)
            self.assertEqual(resume_rows[0]["verification_status"], feedback_entry["expected"]["verification_status"])
            for record in store.records("raw"):
                self.assertIsNot(record.get("training_eligible"), True)
            # Sanity-check the public verification helper on the recovered result.
            self.assertTrue(recovery_mod.inspect_delivery_lineage(
                runtime, request_id=recovery["request_id"],
            )["complete"])

    # ------------------------------------------------------------------
    # Missing parent commit preflight

    def test_missing_parent_commit_preflight_replay(self):
        entry = self.samples["golden:preflight:missing-parent-commit"]
        minimal = entry["minimal_fields"]
        expected = entry["expected"]

        actual_root = fim._git_text(ROOT, "rev-list", "--max-parents=0", "HEAD").strip()
        self.assertEqual(actual_root, minimal["child_commit"])
        self.assertNotIn(actual_root, {"69be281de87e30b7323b537cf3c37edb4fdfd2e1"})

        with self.assertRaises(fim.FIMReject) as raised:
            fim._direct_parent(ROOT, minimal["child_commit"])
        self.assertEqual(raised.exception.code, expected["error_code"])
        self.assertEqual(raised.exception.details.get("child_commit"), minimal["child_commit"])

        with self.assertRaises(fim.FIMReject) as raised_history:
            fim.history_function_sample(
                repo_root=ROOT,
                repo=minimal["probe_target"]["source_repo"],
                parent_commit=minimal["parent_commit"],
                child_commit=minimal["child_commit"],
                path=minimal["path"],
                symbol=minimal["symbol"],
                marker=minimal["probe_target"]["marker"],
                source_license={"decision": "local_authored_offline_only"},
                contamination={"status": "not_matched"},
            )
        self.assertEqual(raised_history.exception.code, expected["error_code"])

        probe_config = copy.deepcopy(fim.load_config(FIM_CONFIG_PATH))
        probe_config["fim_targets"].append(copy.deepcopy(minimal["probe_target"]))
        probe_bundle = fim.derive_offline_bundle(probe_config, repo_root=ROOT)
        skipped = [
            row for row in probe_bundle["skipped"]
            if row.get("target") == minimal["probe_target"]["id"]
        ]
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["reason"], expected["skipped_reason"])
        self.assertIn("no first parent", skipped[0]["detail"])
        self.assertEqual(
            probe_bundle["counts"]["fim_samples"], expected["accepted_sample_count"],
        )
        self.assertEqual(
            probe_bundle["counts"]["skipped"],
            self.manifest["fim_bundle_summary"]["counts"]["skipped"] + 1,
        )
        for sample in probe_bundle["fim_samples"]:
            history = sample.get("history") or {}
            self.assertNotEqual(history.get("child_commit"), minimal["child_commit"])
            self.assertNotEqual(history.get("parent_commit"), minimal["parent_commit"])
        self.assertIs(probe_bundle["training_eligible"], False)
        self.assertIs(expected["silent_root_fallback"], False)
        self.assertIs(expected["auto_filled_parent"], False)


if __name__ == "__main__":
    unittest.main()
