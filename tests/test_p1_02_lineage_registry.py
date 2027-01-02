"""P1-02 trusted lineage, split policy, retention and history migration probes."""
from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from data_factory.common.schema import digest
from data_factory.contamination import ExclusionTable
from data_factory.lineage_history import (
    migrate_history_package, package_inventory, scan_history_package,
)
from data_factory.lineage_registry import (
    ASSIGNMENT_METHOD, LineageConflictError, LineageRegistry,
    LineageRegistryError, MIN_GROUPS_PER_EVAL, SPLIT_POLICY_VERSION,
    SPLIT_RATIOS, SPLIT_SEED, near_duplicate_clues, validate_group_basis,
    validate_split_policy,
)
from tests.p1_00_contract_oracle import _validate_split_policy

ROOT = Path(__file__).resolve().parents[1]


class LineageRegistryP102Tests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def _registry(self, name="lineage.sqlite"):
        return LineageRegistry(self.root / name)

    def _task(self, registry, index, *, run_id="run", language="Python",
              source_prefix="src", rights_status="verified",
              contamination_status="clear", **extra):
        source_ref = f"{source_prefix}-{index}"
        role = extra.pop("role", "")
        root_id = f"root-{role}-{index}" if role else f"root-{index}"
        return registry.register_task(
            root_id, run_id=run_id, source_ref=source_ref, language=language,
            evidence_ref=f"ev-{source_ref}", rights_status=rights_status,
            contamination_status=contamination_status, **extra,
        )

    def _build_internal_groups(self, registry, count=5, *, order=None,
                               prefix="flow"):
        indices = list(range(count)) if order is None else list(order)
        receipts = []
        for index in indices:
            receipts.append(self._task(
                registry, index, run_id=f"run-{index}", source_prefix=prefix,
                language="Python" if index % 2 == 0 else "Chinese",
            ))
        return receipts

    def test_registration_idempotency_predecessor_conflict_and_tamper(self):
        registry = self._registry()
        first = registry.register_source(
            "source-1", snapshot_ref="snapshot-1", version="1",
            evidence_ref="ev-source-1", rights_status="verified",
            contamination_status="clear", metadata={"origin": "fixture"},
        )
        replay = registry.register_source(
            "source-1", snapshot_ref="snapshot-1", version="1",
            evidence_ref="ev-source-1", rights_status="verified",
            contamination_status="clear", metadata={"origin": "fixture"},
            expected_head_digest=first["prev_digest"],
        )
        self.assertEqual(replay, first)
        event_readback = registry.readback()
        self.assertEqual(event_readback["event_count"], 1)
        payload = json.loads(event_readback["events"][0]["payload"])
        self.assertEqual(payload["version"], "1")
        self.assertEqual(payload["evidence_ref"], "ev-source-1")
        self.assertEqual(payload["usage_class"], "internal")
        self.assertIn("predecessor_digest", payload)
        with self.assertRaises(LineageConflictError) as caught:
            registry.register_source(
                "source-1", version="1", evidence_ref="ev-different",
                rights_status="verified", contamination_status="clear",
            )
        self.assertEqual(caught.exception.reason_code, "lineage_idempotency_conflict")
        readback = registry.readback()
        self.assertEqual(readback["registration_meta"][0]["evidence_ref"], "ev-source-1")
        self.assertEqual(len(readback["conflicts"]), 1)
        self.assertEqual(len(readback["usages"]), 0)

        head = registry.readback()["head_digest"]
        registry.register_source("source-2", evidence_ref="ev-source-2",
                                 rights_status="verified", contamination_status="clear")
        with self.assertRaises(LineageConflictError) as stale:
            registry.register_source("source-3", evidence_ref="ev-source-3",
                                     rights_status="verified", contamination_status="clear",
                                     expected_head_digest=head)
        self.assertEqual(stale.exception.reason_code, "lineage_predecessor_stale")
        self.assertIsNone(registry.resolve_group(source_ref="source-3")["component_id"])

        tampered = self.root / "tampered.sqlite"
        shutil.copy2(registry.path, tampered)
        db = sqlite3.connect(tampered)
        try:
            db.execute("UPDATE registration_meta SET evidence_ref='tampered' "
                       "WHERE subject='source-2'")
            db.commit()
        finally:
            db.close()
        with self.assertRaisesRegex(LineageRegistryError, "integrity_error"):
            LineageRegistry(tampered, create=False).readback()

    def test_trusted_cross_language_root_ipv_edges_and_conflict_replay(self):
        registry = self._registry()
        a = registry.register_task(
            "ipv4-root", run_id="run-v4", source_ref="origin-v4", language="Python",
            evidence_ref="ev-origin-v4", rights_status="verified", contamination_status="clear",
        )
        b = registry.register_task(
            "ipv6-root", run_id="run-v6", source_ref="origin-v6", language="Chinese",
            evidence_ref="ev-origin-v6", rights_status="verified", contamination_status="clear",
        )
        c = registry.register_task(
            "rust-root", run_id="run-rs", source_ref="origin-rs", language="Rust",
            evidence_ref="ev-origin-rs", rights_status="verified", contamination_status="clear",
        )
        self.assertNotEqual(a["component_id"], b["component_id"])
        old_a_group = a["group_id"]
        edge_ab = registry.register_edge(
            "translation", "same_root:ipv4-root", "ipv6-root",
            evidence_ref="ev-translation-v4-v6",
        )
        edge_bc = registry.register_edge(
            "variant", "same_root:ipv6-root", "same_root:rust-root",
            evidence_ref="ev-variant-v6-rs",
        )
        self.assertEqual(edge_ab["component_id"], edge_bc["component_id"])
        self.assertEqual(registry.resolve_group(run_id="run-v4", root_task_id="ipv4-root")["component_id"],
                         registry.resolve_group(run_id="run-v6", root_task_id="ipv6-root")["component_id"])
        self.assertEqual(registry.resolve_group(run_id="run-rs", root_task_id="rust-root")["component_id"],
                         registry.resolve_group(run_id="run-v4", root_task_id="ipv4-root")["component_id"])
        merged_component = registry.resolve_group(
            run_id="run-v4", root_task_id="ipv4-root")["component_id"]
        usage = registry.record_usage(component_ref=merged_component, split="train",
                                      evidence_ref="ev-use-train")
        self.assertEqual(usage["history"], ["train"])
        # The former group id remains a sticky alias for the same component/split.
        via_old_alias = registry.resolve_group(component_ref=old_a_group)
        self.assertEqual(via_old_alias["component_id"], merged_component)
        self.assertEqual(via_old_alias["group_split"], "train")
        with self.assertRaises(LineageConflictError) as caught:
            registry.record_usage(component_ref=merged_component, split="test",
                                  evidence_ref="ev-use-test")
        self.assertEqual(caught.exception.reason_code, "lineage_split_conflict")
        readback = registry.readback()
        self.assertEqual(len(readback["usages"]), 1)
        self.assertEqual(readback["usages"][0]["split"], "train")
        self.assertEqual(readback["conflicts"][-1]["kind"], "trained_family_to_test")
        self.assertIn("lineage_component_conflict",
                      registry.resolve_group(component_ref=merged_component)["reason_codes"])

        # A merge that would cross splits is rejected, retained in the conflict
        # account, and the policy exposes the closed conflict shape.
        d = registry.register_task(
            "d-root", run_id="run-d", source_ref="origin-d", evidence_ref="ev-d",
            rights_status="verified", contamination_status="clear",
        )
        e = registry.register_task(
            "e-root", run_id="run-e", source_ref="origin-e", evidence_ref="ev-e",
            rights_status="verified", contamination_status="clear",
        )
        registry.record_usage(component_ref=d["component_id"], split="train", evidence_ref="ev-d-use")
        registry.record_usage(component_ref=e["component_id"], split="test", evidence_ref="ev-e-use")
        with self.assertRaises(LineageConflictError):
            registry.register_edge("variant", "d-root", "e-root", evidence_ref="ev-cross-split")
        policy = registry.readback()["split_policy"]
        self.assertEqual(policy["status"], "insufficient_groups")
        self.assertTrue(policy["conflicts"])
        conflict = policy["conflicts"][0]
        self.assertEqual(set(conflict), {
            "merged_group_id", "former_groups", "trigger_edge_ref", "proposed_split",
            "historical_use_refs", "policy_version", "audit_ref",
        })
        self.assertEqual(conflict["proposed_split"], "test")
        self.assertTrue(all(set(item) == {"group_id", "split"}
                            for item in conflict["former_groups"]))
        self.assertEqual(registry.readback()["usages"][-2]["split"], "train")
        self.assertEqual(registry.readback()["usages"][-1]["split"], "test")

    def test_near_duplicate_is_review_clue_only_then_trusted_merge_replays(self):
        records = [
            {"ref": "dup-a", "content": "Normalize an IPv4 address with a fixed mask."},
            {"ref": "dup-b", "content": "Normalize an IPv4 address with a fixed mask."},
        ]
        clues = near_duplicate_clues(records, threshold=0.8)
        self.assertEqual(clues["clue_count"], 1)
        self.assertEqual(clues["auto_merges"], 0)
        self.assertIs(clues["clues"][0]["merge_allowed"], False)
        self.assertIs(clues["clues"][0]["same_source_claim"], False)
        self.assertEqual(clues, near_duplicate_clues(list(reversed(records)), threshold=0.8))

        registry = self._registry()
        a = registry.register_task(
            "dup-a", run_id="run-a", source_ref="text-a", evidence_ref="ev-a",
            rights_status="verified", contamination_status="clear",
        )
        b = registry.register_task(
            "dup-b", run_id="run-b", source_ref="text-b", evidence_ref="ev-b",
            rights_status="verified", contamination_status="clear",
        )
        self.assertNotEqual(a["component_id"], b["component_id"])
        self.assertNotEqual(a["group_id"], b["group_id"])
        with self.assertRaises(ValueError):
            registry.register_edge("duplicate", "dup-a", "dup-b",
                                   evidence_ref="near-duplicate:0.99")
        with self.assertRaises(ValueError):
            registry.register_task(
                "dup-score-root", run_id="run-score", source_ref="text-score",
                evidence_ref="0.99", rights_status="verified",
                contamination_status="clear",
            )
        self.assertNotEqual(registry.resolve_group(root_task_id="dup-a")["component_id"],
                            registry.resolve_group(root_task_id="dup-b")["component_id"])
        merged = registry.register_edge(
            "paraphrase", "dup-a", "dup-b", evidence_ref="ev-human-review",
        )
        self.assertEqual(merged["component_id"],
                         registry.resolve_group(root_task_id="dup-b")["component_id"])
        self.assertEqual(registry.resolve_group(root_task_id="dup-b")["component_id"],
                         registry.resolve_group(root_task_id="dup-a")["component_id"])
        first = registry.readback()
        reopened = LineageRegistry(registry.path, create=False)
        second = reopened.readback()
        self.assertEqual(first["state_digest"], second["state_digest"])
        self.assertEqual(first["components"][0]["group_id"], second["components"][0]["group_id"])
        self.assertEqual(first["components"][0]["group_basis"]["lineage_edges"],
                         second["components"][0]["group_basis"]["lineage_edges"])

        c = registry.register_task(
            "extra-c", run_id="run-c", source_ref="extra-c-source",
            evidence_ref="ev-extra-c", rights_status="verified",
            contamination_status="clear",
        )
        d = registry.register_task(
            "extra-d", run_id="run-d", source_ref="extra-d-source",
            evidence_ref="ev-extra-d", rights_status="verified",
            contamination_status="clear",
            extra_edges=[{"kind": "variant", "from_ref": "extra-c",
                          "to_ref": "extra-d", "evidence_ref": "ev-extra-edge"}],
        )
        self.assertEqual(registry.resolve_group(run_id="run-c", root_task_id="extra-c")["component_id"],
                         registry.resolve_group(run_id="run-d", root_task_id="extra-d")["component_id"])
        self.assertEqual(d["component_id"],
                         registry.resolve_group(run_id="run-d", root_task_id="extra-d")["component_id"])
        d_again = registry.register_task(
            "extra-d", run_id="run-d", source_ref="extra-d-source",
            evidence_ref="ev-extra-d", rights_status="verified",
            contamination_status="clear",
            extra_edges=[{"kind": "variant", "from_ref": "extra-c",
                          "to_ref": "extra-d", "evidence_ref": "ev-extra-edge"}],
        )
        self.assertEqual(d_again["receipt_id"], d["receipt_id"])
        self.assertEqual(d_again["component_id"], d["component_id"])
        self.assertEqual(d_again["registry_snapshot_ref"], d["registry_snapshot_ref"])

    def test_sticky_split_policy_permutation_restart_and_new_safe_group(self):
        reg_a = self._registry("a.sqlite")
        reg_b = self._registry("b.sqlite")
        self._build_internal_groups(reg_a, 10, order=range(10))
        self._build_internal_groups(reg_b, 10, order=range(9, -1, -1))
        first = reg_a.assign_splits()
        second = reg_b.assign_splits()
        self.assertEqual(first["status"], "complete")
        self.assertEqual(first["policy"]["ratios"], SPLIT_RATIOS)
        self.assertEqual(first["policy"]["min_groups_per_eval"], MIN_GROUPS_PER_EVAL)
        self.assertEqual(first["policy"]["seed"], SPLIT_SEED)
        self.assertEqual(first["policy"]["assignment_method"], ASSIGNMENT_METHOD)
        self.assertEqual(first["assignments"], second["assignments"])
        self.assertGreaterEqual(first["internal_counts"]["validation"], 1)
        self.assertGreaterEqual(first["internal_counts"]["test"], 1)
        self.assertEqual(sum(first["internal_counts"].values()), 10)

        reopened = LineageRegistry(reg_a.path, create=False)
        replay = reopened.assign_splits()
        self.assertEqual(replay["assignments"], first["assignments"])
        self.assertFalse(replay["applied"])
        old_assignments = dict(first["assignments"])
        reopened.register_task(
            "root-new-safe", run_id="run-new-safe", source_ref="src-new-safe",
            evidence_ref="ev-new-safe", rights_status="verified", contamination_status="clear",
        )
        after_add = reopened.assign_splits()
        self.assertTrue(after_add["applied"])
        self.assertEqual(after_add["status"], "complete")
        for group_id, split in old_assignments.items():
            self.assertEqual(after_add["assignments"][group_id], split)
        new_group = reopened.resolve_group(run_id="run-new-safe", root_task_id="root-new-safe")["group_id"]
        self.assertIn(new_group, after_add["assignments"])
        self.assertEqual(sum(after_add["internal_counts"].values()), 11)

        custom_policy = {
            "policy_version": "minari-split-v2", "seed": "another-seed",
            "ratios": {"train": 70, "validation": 15, "test": 15},
            "min_groups_per_eval": 1, "assignment_method": ASSIGNMENT_METHOD,
        }
        self.assertEqual(validate_split_policy(custom_policy), [])
        rotated = reopened.assign_splits(custom_policy)
        self.assertEqual(rotated["assignments"], after_add["assignments"])
        bad = dict(custom_policy)
        bad["ratios"] = {"train": 70, "validation": 15, "test": 14}
        with self.assertRaises(LineageRegistryError):
            reopened.assign_splits(bad)

    def test_internal_eval_nonempty_and_benchmark_only_is_supplement_only(self):
        registry = self._registry()
        self._build_internal_groups(registry, 5)
        policy = registry.assign_splits()
        self.assertEqual(policy["status"], "complete")
        internal_counts = dict(policy["internal_counts"])
        self.assertGreaterEqual(internal_counts["validation"], 1)
        self.assertGreaterEqual(internal_counts["test"], 1)
        validation_group = next(group for group, split in policy["assignments"].items()
                                if split == "validation")
        test_group = next(group for group, split in policy["assignments"].items()
                          if split == "test")
        validation = registry.resolve_group(component_ref=validation_group)
        test = registry.resolve_group(component_ref=test_group)
        self.assertTrue(registry.consumption_gate(
            scope="internal_evaluation", component_ref=validation["component_id"])["allowed"])
        self.assertTrue(registry.consumption_gate(
            scope="internal_evaluation", component_ref=test["component_id"])["allowed"])

        benchmark = registry.register_task(
            "external-benchmark", run_id="external", source_ref="external-benchmark-source",
            evidence_ref="ev-external", usage_class="benchmark_only",
            rights_status="verified", contamination_status="clear",
            authority_ref="authority:external-benchmark",
        )
        benchmark_usage = registry.record_usage(
            component_ref=benchmark["component_id"], split="test",
            purpose="benchmark_evaluation", evidence_ref="ev-external-use",
            usage_class="benchmark_only",
        )
        self.assertFalse(benchmark_usage["effective_evaluation_group"])
        after = registry.assign_splits()
        self.assertEqual(after["status"], "complete")
        self.assertEqual(after["internal_group_count"], 5)
        self.assertEqual(after["internal_counts"], internal_counts)
        self.assertEqual(after["assignments"], policy["assignments"])
        self.assertTrue(registry.consumption_gate(
            scope="benchmark_evaluation", component_ref=benchmark["component_id"])["allowed"])
        self.assertFalse(registry.consumption_gate(
            scope="training_retrieval", component_ref=benchmark["component_id"])["allowed"])
        self.assertFalse(registry.consumption_gate(
            scope="internal_evaluation", component_ref=benchmark["component_id"])["allowed"])
        formal = registry.consumption_gate(
            scope="formal_training", component_ref=validation["component_id"])
        self.assertFalse(formal["allowed"])
        self.assertIn("FORMAL_TRAINING_NOT_ADMITTED", formal["reason_codes"])
        self.assertFalse(formal["training_eligible"])
        self.assertFalse(formal["production_enabled"])
        self.assertFalse(formal["formal_export"])

    def test_insufficient_internal_groups_block_and_external_does_not_fill(self):
        registry = self._registry()
        self._build_internal_groups(registry, 2)
        policy = registry.assign_splits()
        self.assertEqual(policy["status"], "insufficient_groups_train_only")
        self.assertEqual(policy["internal_counts"]["validation"], 0)
        self.assertEqual(policy["internal_counts"]["test"], 0)
        benchmark = registry.register_task(
            "benchmark-only-insufficient", run_id="external", source_ref="benchmark-source-2",
            evidence_ref="ev-bench-2", usage_class="benchmark_only",
            rights_status="verified", contamination_status="clear",
        )
        registry.record_usage(
            component_ref=benchmark["component_id"], split="test",
            purpose="benchmark_evaluation", evidence_ref="ev-bench-use",
            usage_class="benchmark_only",
        )
        after = registry.assign_splits()
        self.assertEqual(after["status"], "insufficient_groups_train_only")
        self.assertEqual(after["internal_group_count"], 2)
        self.assertEqual(after["internal_counts"]["validation"], 0)
        self.assertEqual(after["internal_counts"]["test"], 0)
        for receipt in self._build_internal_groups(registry, 2):
            gate = registry.consumption_gate(
                scope="internal_evaluation", component_ref=receipt["component_id"])
            self.assertFalse(gate["allowed"])
            self.assertIn("group_split_not_internal_eval", gate["reason_codes"])

    def test_retention_rights_standin_derivation_and_exclusion_table_gates(self):
        registry = self._registry()
        # Real internal train group: retrieval prefilter passes, formal stays false.
        internal = registry.register_task(
            "real-internal", run_id="run-int", source_ref="real-source",
            evidence_ref="ev-real", rights_status="verified", contamination_status="clear",
        )
        registry.record_usage(component_ref=internal["component_id"], split="train",
                              evidence_ref="ev-real-use")
        gate = registry.training_retrieval_gate(component_ref=internal["component_id"])
        self.assertTrue(gate["allowed"])
        self.assertFalse(gate["training_eligible"])
        self.assertFalse(gate["formal_export"])

        standin = registry.register_task(
            "standin-root", run_id="run-standin", source_ref="standin-source",
            evidence_ref="ev-standin", rights_status="verified",
            contamination_status="clear", provenance_class="controlled_standin",
        )
        self.assertTrue(registry.consumption_gate(
            scope="isolated_preview", component_ref=standin["component_id"])["allowed"])
        self.assertFalse(registry.consumption_gate(
            scope="internal_evaluation", component_ref=standin["component_id"])["allowed"])
        self.assertFalse(registry.training_retrieval_gate(
            component_ref=standin["component_id"])["allowed"])
        with self.assertRaises(LineageConflictError) as caught:
            registry.record_usage(component_ref=standin["component_id"], split="train",
                                  evidence_ref="ev-standin-train")
        self.assertEqual(caught.exception.reason_code, "controlled_standin_training_prohibited")
        self.assertEqual(registry.trusted_index().splits_by_component[standin["component_id"]],
                         frozenset())

        reserved = registry.register_reserved_set(
            "reserved-h1", evidence_ref="ev-reserved", rights_status="verified",
            contamination_status="clear",
        )
        reserved_task = registry.register_task(
            "reserved-root", run_id="run-res", reserved_ref="reserved-h1",
            evidence_ref="ev-reserved-task", rights_status="verified",
            contamination_status="clear",
        )
        self.assertEqual(reserved_task["usage_class"], "reserved")
        self.assertTrue(registry.consumption_gate(
            scope="reserved_evaluation", component_ref=reserved_task["component_id"])["allowed"])
        self.assertFalse(registry.consumption_gate(
            scope="internal_evaluation", component_ref=reserved_task["component_id"])["allowed"])
        with self.assertRaises(LineageConflictError) as reserved_error:
            registry.record_usage(component_ref=reserved_task["component_id"], split="train",
                                  evidence_ref="ev-reserved-train")
        self.assertEqual(reserved_error.exception.reason_code, "reserved_training_prohibited")

        benchmark = registry.register_task(
            "benchmark-root", run_id="run-bench", source_ref="benchmark-source",
            evidence_ref="ev-bench", usage_class="benchmark_only",
            rights_status="verified", contamination_status="clear",
        )
        derived = registry.register_task(
            "derived-root", run_id="run-derived", source_ref="derived-internal-source",
            evidence_ref="ev-derived", rights_status="verified", contamination_status="clear",
        )
        registry.register_edge("translation", "benchmark-root", "derived-root",
                               evidence_ref="ev-derived-from-benchmark")
        derived_resolved = registry.resolve_group(root_task_id="derived-root")
        self.assertEqual(derived_resolved["usage_class"], "benchmark_only")
        self.assertTrue(registry.consumption_gate(
            scope="benchmark_evaluation", component_ref=derived_resolved["component_id"])["allowed"])
        self.assertFalse(registry.consumption_gate(
            scope="training_retrieval", component_ref=derived_resolved["component_id"])["allowed"])
        with self.assertRaises(LineageConflictError):
            registry.record_usage(component_ref=derived_resolved["component_id"], split="train",
                                  evidence_ref="ev-derived-train")

        unknown_rows = registry.register_source(
            "unknown-rows-source", evidence_ref="ev-unknown-rows",
            rights_status="verified", contamination_status="clear",
            rows=[{"row_ref": "row-1", "rights_status": "verified",
                   "contamination_status": "unknown", "evidence_ref": "ev-row-1"}],
        )
        unknown_task = registry.register_task(
            "unknown-row-root", run_id="run-unknown", source_ref="unknown-rows-source",
            evidence_ref="ev-unknown-task", rights_status="verified",
            contamination_status="clear",
        )
        self.assertEqual(unknown_task["status"], "unverified")
        self.assertIn("row_contamination_unverified", unknown_task["reason_codes"])
        self.assertFalse(registry.training_retrieval_gate(
            component_ref=unknown_task["component_id"])["allowed"])
        self.assertEqual(registry.trusted_index().splits_by_component[unknown_task["component_id"]],
                         frozenset())

        forged = registry.register_source(
            "forged-license-source", evidence_ref="ev-forged",
            usage_class="benchmark_only", authority_ref="forged-license-claim",
        )
        self.assertEqual(forged["status"], "unverified")
        forged_task = registry.register_task(
            "forged-root", run_id="run-forged", source_ref="forged-license-source",
            evidence_ref="ev-forged-task", usage_class="benchmark_only",
        )
        self.assertFalse(registry.consumption_gate(
            scope="benchmark_evaluation", component_ref=forged_task["component_id"])["allowed"])

        table = ExclusionTable.from_text("## 排除\n- HumanEval\n- reserved-demo\n")
        self.assertFalse(table.training_retrieval_gate(
            ["HumanEval"], usage_class="internal", lineage_status="verified")["allowed"])
        bench_gate = table.training_retrieval_gate([], usage_class="benchmark_only")
        self.assertFalse(bench_gate["allowed"])
        self.assertIn("benchmark_only_training_prohibited", bench_gate["reason_codes"])
        standin_gate = table.training_retrieval_gate(
            [], provenance_class="controlled_standin")
        self.assertFalse(standin_gate["allowed"])
        self.assertIn("controlled_standin_training_prohibited", standin_gate["reason_codes"])
        derived_gate = table.training_retrieval_gate(
            [], derived_from=[{"usage_class": "benchmark_only"}])
        self.assertIn("benchmark_or_reserved_derived_training_prohibited",
                      derived_gate["reason_codes"])
        self.assertFalse(registry.training_retrieval_gate(
            component_ref=internal["component_id"], values=["HumanEval"])["allowed"])

    def test_b1_references_split_policy_contract_and_snapshot_staleness(self):
        registry = self._registry()
        self._build_internal_groups(registry, 3)
        assigned = registry.assign_splits()
        self.assertEqual(_validate_split_policy(
            registry.readback()["split_policy"]), [])
        validation_group = next(group for group, split in assigned["assignments"].items()
                                if split == "validation")
        resolved = registry.resolve_group(component_ref=validation_group)
        self.assertEqual(validate_group_basis(resolved["group_basis"]), [])
        self.assertEqual(resolved["group_basis_ref"],
                         "group-basis:" + digest(resolved["group_basis"]))
        self.assertEqual(resolved["split_policy_ref"],
                         registry.readback()["split_policy_ref"])
        b1 = resolved["b1_lineage"]
        self.assertEqual(set(b1), {
            "status", "usage_class", "reason_codes", "registry_snapshot_ref",
            "component_id", "group_id", "group_basis_ref", "split_policy_ref",
            "group_split",
        })
        self.assertEqual(b1["status"], "verified")
        self.assertEqual(b1["registry_snapshot_ref"], resolved["registry_snapshot_ref"])
        self.assertEqual(b1["component_id"], resolved["component_id"])
        self.assertEqual(b1["group_id"], resolved["group_id"])
        self.assertEqual(b1["group_split"], "validation")
        self.assertEqual(registry.readback(
            expected_snapshot_ref=b1["registry_snapshot_ref"])["ok"], True)
        self.assertEqual(_validate_split_policy(
            registry.readback()["split_policy"]), [])
        source_inh = registry.source_inheritance(component_ref=resolved["component_id"])
        self.assertEqual(source_inh["status"], "verified")
        self.assertFalse(source_inh["training_prohibited"])
        self.assertFalse(source_inh["training_eligible"])
        self.assertFalse(source_inh["production_enabled"])
        self.assertFalse(source_inh["formal_export"])

        registry.register_task(
            "new-safe", run_id="new-run", source_ref="new-safe-source",
            evidence_ref="ev-new-safe", rights_status="verified",
            contamination_status="clear",
        )
        with self.assertRaises(LineageRegistryError) as stale:
            registry.readback(expected_snapshot_ref=b1["registry_snapshot_ref"])
        self.assertEqual(stale.exception.reason_code, "lineage_snapshot_stale")

    def test_history_scan_and_migration_preserve_old_bytes_and_receipts(self):
        registry = self._registry()
        registry.register_source(
            "history-source", snapshot_ref="snapshot-history", evidence_ref="ev-history-source",
            rights_status="verified", contamination_status="clear",
        )
        task = registry.register_task(
            "history-root", run_id="history-run", source_ref="history-source",
            evidence_ref="ev-history-task", rights_status="verified",
            contamination_status="clear",
        )
        package = self.root / "history-package"
        package.mkdir()
        (package / "content.txt").write_text("legacy package bytes", encoding="utf-8")
        usage_ledger = {
            "usages": [{
                "usage_id": "legacy-usage-1", "split": "train",
                "purpose": "training_view", "evidence_ref": "ev-history-source",
                "component_id": task["component_id"],
            }],
        }
        (package / "usage_ledger.json").write_text(
            json.dumps(usage_ledger, sort_keys=True), encoding="utf-8")
        before = package_inventory(package)
        old_bytes = {path.name: path.read_bytes() for path in package.iterdir() if path.is_file()}
        scan = scan_history_package(
            package, registry=registry, expected_package_digest=before["package_digest"])
        self.assertEqual(scan["old_package_digest"], before["package_digest"])
        self.assertEqual(scan["old_usage_status"], "verified")
        self.assertEqual(scan["disposition"], "migrate")
        self.assertEqual(scan["old_usages"][0]["split"], "train")
        self.assertEqual(scan["evidence"]["status"], "verified")
        self.assertEqual(scan["component"]["component_id"], task["component_id"])
        self.assertEqual(old_bytes, {path.name: path.read_bytes()
                                     for path in package.iterdir() if path.is_file()})
        migrated = migrate_history_package(
            registry, package, expected_package_digest=before["package_digest"])
        self.assertEqual(migrated["disposition"], "migrate")
        self.assertTrue(migrated["old_bytes_preserved"])
        self.assertTrue(migrated["new_snapshot_ref"].startswith("lineage-event:"))
        self.assertEqual(package_inventory(package)["package_digest"],
                         before["package_digest"])
        self.assertEqual(old_bytes, {path.name: path.read_bytes()
                                     for path in package.iterdir() if path.is_file()})
        readback = registry.readback()
        self.assertEqual(len(readback["usages"]), 1)
        self.assertEqual(readback["usages"][0]["split"], "train")
        self.assertEqual(len(readback["history_migrations"]), 1)
        self.assertEqual(readback["history_migrations"][0]["package_digest"],
                         before["package_digest"])
        # Replaying the same package returns the original migration/usage receipt.
        migrated_again = migrate_history_package(registry, package)
        self.assertEqual(migrated_again["migration_receipt"]["receipt_id"],
                         migrated["migration_receipt"]["receipt_id"])
        self.assertEqual(migrated_again["imported_usage_receipts"][0]["receipt_id"],
                         migrated["imported_usage_receipts"][0]["receipt_id"])
        with self.assertRaises(ValueError):
            scan_history_package(package, registry=registry,
                                 expected_package_digest="0" * 64)

    def test_history_missing_evidence_and_conflict_are_quarantined(self):
        registry = self._registry()
        registry.register_source("known-source", evidence_ref="ev-known",
                                 rights_status="verified", contamination_status="clear")
        task = registry.register_task(
            "known-root", run_id="run", source_ref="known-source",
            evidence_ref="ev-known-task", rights_status="verified",
            contamination_status="clear",
        )
        missing = self.root / "missing-package"
        missing.mkdir()
        (missing / "summary.json").write_text(json.dumps({"note": "no ledger"}),
                                              encoding="utf-8")
        missing_scan = scan_history_package(missing, registry=registry)
        self.assertEqual(missing_scan["disposition"], "quarantine_missing_evidence")
        self.assertEqual(missing_scan["old_usage_status"], "missing")
        self.assertTrue(missing_scan["old_bytes_preserved"])
        missing_migration = migrate_history_package(registry, missing)
        self.assertEqual(missing_migration["disposition"], "quarantine_missing_evidence")
        self.assertEqual(missing_migration["imported_usage_receipts"], [])
        self.assertEqual(package_inventory(missing)["package_digest"],
                         missing_scan["old_package_digest"])

        unverified = self.root / "unverified-package"
        unverified.mkdir()
        forged_evidence = registry.readback()["registry_snapshot_ref"]
        (unverified / "usage_ledger.json").write_text(json.dumps({"usages": [{
            "usage_id": "u-unverified", "split": "train", "evidence_ref": forged_evidence,
            "component_id": task["component_id"],
        }]}), encoding="utf-8")
        unverified_scan = scan_history_package(unverified, registry=registry)
        self.assertEqual(unverified_scan["disposition"], "quarantine_missing_evidence")
        self.assertEqual(unverified_scan["evidence"]["status"], "unverified")
        self.assertIn(forged_evidence, unverified_scan["evidence"]["missing_refs"])
        unverified_migration = migrate_history_package(registry, unverified)
        self.assertEqual(unverified_migration["disposition"], "quarantine_missing_evidence")

        conflict = self.root / "conflict-package"
        conflict.mkdir()
        (conflict / "usage_ledger.json").write_text(json.dumps({"usages": [
            {"usage_id": "u-train", "split": "train", "evidence_ref": "ev-known",
             "component_id": task["component_id"]},
            {"usage_id": "u-test", "split": "test", "evidence_ref": "ev-known",
             "component_id": task["component_id"]},
        ]}), encoding="utf-8")
        before = package_inventory(conflict)["package_digest"]
        conflict_scan = scan_history_package(conflict, registry=registry)
        self.assertEqual(conflict_scan["disposition"], "quarantine_conflict")
        self.assertEqual(conflict_scan["old_usage_status"], "conflict")
        self.assertIsNotNone(conflict_scan["conflict"])
        self.assertIn("history_conflict", conflict_scan["reason_codes"])
        conflict_migration = migrate_history_package(registry, conflict)
        self.assertEqual(conflict_migration["disposition"], "quarantine_conflict")
        self.assertEqual(conflict_migration["imported_usage_receipts"], [])
        self.assertEqual(package_inventory(conflict)["package_digest"], before)
        forbidden = self.root / "forbidden-package"
        forbidden.mkdir()
        (forbidden / "usage_ledger.json").write_text(json.dumps({"usages": [{
            "usage_id": "u-bench-train", "split": "train",
            "usage_class": "benchmark_only", "evidence_ref": "ev-known",
            "component_id": task["component_id"],
        }]}), encoding="utf-8")
        forbidden_scan = scan_history_package(forbidden, registry=registry)
        self.assertEqual(forbidden_scan["disposition"], "quarantine_conflict")
        self.assertEqual(forbidden_scan["conflict"]["kind"],
                         "benchmark_only_history_usage_forbidden")
        forbidden_migration = migrate_history_package(registry, forbidden)
        self.assertEqual(forbidden_migration["disposition"], "quarantine_conflict")
        self.assertEqual(forbidden_migration["imported_usage_receipts"], [])
        self.assertEqual(len(registry.readback()["usages"]), 0)
        self.assertEqual(len(registry.readback()["history_migrations"]), 4)

    def test_actual_historical_packages_scan_read_only_and_report_missing_ledger(self):
        packages = [
            ROOT / "reports/data_factory/runs/rd09-trial-20261230-r6",
            ROOT / "reports/data_factory/runs/exp10-expansion-20261230-r1",
        ]
        for package in packages:
            with self.subTest(package=package.name):
                before = package_inventory(package)
                scan = scan_history_package(package)
                after = package_inventory(package)
                self.assertEqual(before["package_digest"], after["package_digest"])
                self.assertEqual(scan["old_package_digest"], before["package_digest"])
                self.assertEqual(scan["old_usage_status"], "missing")
                self.assertEqual(scan["disposition"], "quarantine_missing_evidence")
                self.assertIn("historical_usage_ledger_missing", scan["reason_codes"])
                self.assertTrue(scan["old_bytes_preserved"])
                self.assertGreater(scan["old_table_counts"]["records"], 0)


if __name__ == "__main__":
    unittest.main()
