"""RD-10 per-node training view export tests (RD-09 stores, read-only)."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from data_factory import node_export, rd09_trial
from data_factory.common.schema import canonical, digest, parse

ROOT = Path(__file__).resolve().parents[1]
STORE_R5 = ROOT / "reports" / "data_factory" / "runs" / "rd09-trial-20261230-r5"
STORE_R6 = ROOT / "reports" / "data_factory" / "runs" / "rd09-trial-20261230-r6"


def _store_snapshot(root: Path) -> dict:
    items = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            stat = path.stat()
            items[str(path.relative_to(root))] = {
                "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
    return items

def _read_only_rows(root: Path, sql: str, params: tuple = ()) -> list[dict]:
    db = sqlite3.connect((root / "index.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA query_only=ON")
        return [dict(row) for row in db.execute(sql, params)]
    finally:
        db.close()


def _artifact(root: Path, ref: str):
    path = root / "artifacts" / (ref + ".json")
    value = parse(path.read_text(encoding="utf-8"))
    if digest(value) != ref:
        raise AssertionError(f"artifact digest mismatch: {ref}")
    return value


class NodeExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stores = [STORE_R5, STORE_R6]
        cls._snapshots = {str(root): _store_snapshot(root) for root in cls.stores}
        _, _, fim_tokens = rd09_trial._masked_fim_spec()
        cls.git_task = rd09_trial._task_git()
        cls.forbidden = {
            "rd09:fim-trailing-comma": list(fim_tokens),
            "rd09:git-masked-projection-gate": list(cls.git_task.hidden_tokens),
        }
        cls.tmp = Path(tempfile.mkdtemp(prefix="rd10_node_export_test_"))
        cls.export_dir = cls.tmp / "export"
        cls.manifest = node_export.export_node_views(
            cls.stores, cls.export_dir, forbidden_tokens=cls.forbidden)
        cls.consumer = node_export.NodeTrainingConsumer(
            cls.export_dir, forbidden_tokens=cls.forbidden, store_roots=cls.stores)
        cls.rows = cls.consumer.rows

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_01_source_stores_unchanged_read_only(self):
        for root in self.stores:
            self.assertEqual(_store_snapshot(root), self._snapshots[str(root)])
            self.assertTrue((root / "index.sqlite").is_file())
            self.assertTrue((root / "summary.json").is_file())

    def test_02_boundary_and_manifest(self):
        manifest = self.manifest
        self.assertEqual(manifest["schema_version"], node_export.EXPORT_SCHEMA_VERSION)
        self.assertIs(manifest["training_eligible"], False)
        self.assertIs(manifest["production_enabled"], False)
        self.assertIs(manifest["formal_export"], False)
        self.assertIs(manifest["offline_only"], True)
        self.assertEqual(manifest["formal_admission"], "not_performed")
        self.assertEqual(manifest["row_count"], 46)
        self.assertEqual(manifest["layer_counts"], {"L0": 2, "L1": 12, "L2": 26, "L3": 6})
        self.assertEqual(manifest["label_counts"], {
            "diagnostic_gap": 1,
            "negative_local_failure": 3,
            "negative_task_failure": 10,
            "positive_candidate": 32,
        })
        self.assertEqual(manifest["leak_check"]["status"], "PASS")
        self.assertEqual(manifest["leak_check"]["matches"], [])
        self.assertEqual(len({row["export_id"] for row in self.rows}), 46)
        self.assertEqual(self.consumer.validation["ok"], True, self.consumer.validation["errors"])
        for row in self.rows:
            self.assertIs(row["training_eligible"], False)
            self.assertIs(row["production_enabled"], False)
            self.assertIs(row["formal_export"], False)
            self.assertEqual(row["schema_version"], node_export.SCHEMA_VERSION)
            self.assertEqual(node_export.validate_node_row(row), [])

    def test_03_layer_counts_reconcile_with_store_denominators(self):
        rec = self.manifest["reconciliation"]
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["exported_rows"], 46)
        self.assertEqual(rec["school_call_backed_rows"], 44)
        self.assertEqual(rec["school_call_denominator"], 44)
        self.assertTrue(rec["checks"])
        self.assertTrue(all(check["matched"] for check in rec["checks"]))
        expected = {
            ("rd09-trial-20261230-r5", STORE_R5): {"L1": 10, "L2": 20, "L3": 5, "L0": 1, "school": 35},
            ("rd09-trial-20261230-r6", STORE_R6): {"L1": 2, "L2": 6, "L3": 1, "L0": 1, "school": 9},
        }
        for (run_id, root), exp in expected.items():
            rows = [row for row in self.rows if row["run_id"] == run_id]
            for layer in ("L1", "L2", "L3", "L0"):
                self.assertEqual(len([row for row in rows if row["layer"] == layer]), exp[layer])
            denom = rec["denominators_by_run"][run_id]
            self.assertEqual(denom["scalar"]["rd09_school_calls"], exp["school"])
            self.assertEqual(denom["scalar"]["l1_decomp_events"], exp["L1"])
            self.assertEqual(denom["scalar"]["l2_reason_submissions"], exp["L2"])
            self.assertEqual(denom["scalar"]["l3_comp_work"], exp["L3"])
            self.assertEqual(denom["scalar"]["l0_rec_requests"], exp["L0"])
            self.assertEqual(denom["scalar"]["l0_rec_responses"], exp["L0"])
            self.assertEqual(len(rows), exp["L1"] + exp["L2"] + exp["L3"] + exp["L0"])
            # Independent read-only SQL cross-check against the raw Store tables.
            for table, count in (
                ("l1_decomp_events", exp["L1"]),
                ("l2_reason_submissions", exp["L2"]),
                ("l3_comp_work", exp["L3"]),
                ("l0_rec_requests", exp["L0"]),
                ("l0_rec_responses", exp["L0"]),
                ("rd09_school_calls", exp["school"]),
            ):
                found = _read_only_rows(root, f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]
                self.assertEqual(found, count, (run_id, table))
        for row in self.rows:
            for field in ("export_id", "run_id", "source_store", "root_task_id",
                          "node_id", "work_item_id", "invocation_id"):
                self.assertTrue(isinstance(row[field], str) and row[field], (row["export_id"], field))
            self.assertTrue(row["validator_refs"])
            self.assertEqual(row["layer"], row["role"])
            self.assertIn("verdict", row["validator"])
            self.assertEqual(self.consumer.evidence["ok"], True, self.consumer.evidence["errors"])

    def test_04_failure_rows_and_run_lineage(self):
        git_r5 = [
            row for row in self.rows
            if row["run_id"] == "rd09-trial-20261230-r5"
            and row["root_task_id"] == "rd09:git-masked-projection-gate"
        ]
        git_r6 = [
            row for row in self.rows
            if row["run_id"] == "rd09-trial-20261230-r6"
            and row["root_task_id"] == "rd09:git-masked-projection-gate"
        ]
        self.assertEqual(len(git_r5), 10)
        self.assertEqual(len(git_r6), 10)
        self.assertTrue(all(row["outcome"]["task_outcome"] == "FAIL" for row in git_r5))
        self.assertTrue(all(row["outcome"]["label"] == "negative_task_failure" for row in git_r5))
        self.assertFalse(any(row["outcome"]["positive_candidate"] for row in git_r5))
        self.assertTrue(all(row["outcome"]["task_outcome"] == "PASS" for row in git_r6))
        self.assertEqual(sum(1 for row in git_r6 if row["outcome"]["label"] == "positive_candidate"), 8)
        self.assertEqual(sum(1 for row in git_r6 if row["outcome"]["label"] == "diagnostic_gap"), 1)
        self.assertEqual(sum(1 for row in git_r6 if row["outcome"]["label"] == "negative_local_failure"), 1)
        self.assertEqual({row["run_id"] for row in git_r5}, {"rd09-trial-20261230-r5"})
        self.assertEqual({row["run_id"] for row in git_r6}, {"rd09-trial-20261230-r6"})
        self.assertFalse({row["export_id"] for row in git_r5} & {row["export_id"] for row in git_r6})
        self.assertEqual({row["group_id"] for row in git_r5}, {row["group_id"] for row in git_r6})
        other_r5 = [
            row for row in self.rows
            if row["run_id"] == "rd09-trial-20261230-r5"
            and row["root_task_id"] != "rd09:git-masked-projection-gate"
        ]
        self.assertEqual(len(other_r5), 26)
        self.assertTrue(all(row["outcome"]["task_outcome"] == "PASS" for row in other_r5))
        self.assertEqual(sum(1 for row in other_r5 if row["outcome"]["label"] == "positive_candidate"), 24)
        self.assertEqual(sum(1 for row in other_r5 if row["outcome"]["label"] == "negative_local_failure"), 2)
        self.assertEqual(sum(1 for row in self.rows if row["validator"]["verdict"] == "FAIL"), 4)
        l1_rows = [row for row in self.rows if row["layer"] == "L1"]
        self.assertEqual(len(l1_rows), 12)
        self.assertTrue(all(":L1:" in row["call_id"] and ":f0:" in row["call_id"] for row in l1_rows))
        self.assertTrue(all(":f0:" not in row["invocation_id"] for row in l1_rows))
        self.assertTrue(all(row["outcome"]["quarantine_reasons"] == [] for row in self.rows))

    def test_05_multi_round_l2_feedback_and_l3_links(self):
        l2_rows = [row for row in self.rows if row["layer"] == "L2"]
        multi = [row for row in l2_rows if isinstance(row["round"], int) and row["round"] > 1]
        self.assertEqual(len(multi), 6)
        self.assertEqual(sum(1 for row in multi if row["run_id"].endswith("r5")), 4)
        self.assertEqual(sum(1 for row in multi if row["run_id"].endswith("r6")), 2)
        by_round = {
            (row["run_id"], row["root_task_id"], row["node_id"], row["round"]): row
            for row in l2_rows
        }
        for row in l2_rows:
            if row["round"] == 1:
                self.assertIsNone(row["feedback_ref"])
                self.assertIsNone(row["feedback_evidence"])
                self.assertIsNone(row["input"]["visible"].get("feedback"))
        for row in multi:
            key = (row["run_id"], row["root_task_id"], row["node_id"])
            previous = by_round[key + (row["round"] - 1,)]
            self.assertTrue(row["feedback_ref"])
            self.assertEqual(row["feedback_ref"], previous["validator_refs"][0])
            self.assertEqual(row["input"]["visible"]["feedback"]["ref"], row["feedback_ref"])
            self.assertEqual(row["feedback_evidence"]["ref"], row["feedback_ref"])
            self.assertEqual(row["feedback_evidence"]["prior_validator_verdict"],
                             previous["validator"]["verdict"])
            if row["change_kind"] == "gap":
                self.assertIsNotNone(row["input"]["visible"]["feedback"].get("gap_response"))
                self.assertIsNotNone(row["feedback_evidence"]["gap_response"])
            else:
                self.assertIn(row["change_kind"], ("feedback", "independent_failure"))
        for row in (item for item in self.rows if item["layer"] == "L3"):
            prior_l2 = [
                item for item in l2_rows
                if (item["run_id"], item["root_task_id"], item["node_id"])
                == (row["run_id"], row["root_task_id"], row["node_id"])
            ]
            self.assertTrue(prior_l2)
            l2_validators = [ref for item in prior_l2 for ref in item["validator_refs"]]
            self.assertIn(row["feedback_ref"], l2_validators)
        git_multi = [
            row for row in multi
            if row["root_task_id"] == "rd09:git-masked-projection-gate"
            and row["run_id"].endswith("r5")
        ]
        self.assertEqual(len(git_multi), 2)
        self.assertTrue(all(row["outcome"]["label"] == "negative_task_failure" for row in git_multi))

    def test_06_inputs_are_historical_visible_snapshots(self):
        stores = {
            "rd09-trial-20261230-r5": STORE_R5,
            "rd09-trial-20261230-r6": STORE_R6,
        }
        for row in self.rows:
            root = stores[row["run_id"]]
            if row["layer"] in ("L1", "L2", "L3"):
                request = _artifact(root, row["request_ref"])
                self.assertEqual(row["input"]["visible"], request["visible"], row["export_id"])
                self.assertEqual(row["input"]["system"], request["system"], row["export_id"])
                expected_digest = digest({
                    "model": request["model"],
                    "system": request["system"],
                    "visible": request["visible"],
                    "output_schema": request["output_schema"],
                })
                call = _read_only_rows(
                    root,
                    "SELECT request_digest FROM rd09_school_calls WHERE call_id=?",
                    (row["call_id"],),
                )
                self.assertEqual(len(call), 1)
                self.assertEqual(expected_digest, call[0]["request_digest"])
            if row["layer"] == "L2":
                projection = _read_only_rows(
                    root,
                    "SELECT payload FROM l2_reason_artifacts WHERE ref=? AND kind='projection'",
                    (row["input_refs"][0],),
                )[0]
                self.assertEqual(row["input"]["visible"], parse(projection["payload"])["input"])
        l2_rows = [row for row in self.rows if row["layer"] == "L2"]
        for first in (row for row in l2_rows if row["round"] == 1):
            later = [
                row for row in l2_rows
                if (row["run_id"], row["root_task_id"], row["node_id"])
                == (first["run_id"], first["root_task_id"], first["node_id"])
                and row["round"] > 1
            ]
            for second in later:
                self.assertNotIn(canonical(second["output"]), canonical(first["input"]))
                self.assertIsNone(first["input"]["visible"].get("feedback"))
        phrase = "Transport success and ledger status do not establish L1 acceptance"
        git_r5 = [
            row for row in self.rows
            if row["run_id"].endswith("r5")
            and row["root_task_id"] == "rd09:git-masked-projection-gate"
        ]
        git_r6 = [
            row for row in self.rows
            if row["run_id"].endswith("r6")
            and row["root_task_id"] == "rd09:git-masked-projection-gate"
        ]
        self.assertEqual(sum(1 for row in git_r5 if phrase in canonical(row["input"])), 0)
        self.assertGreater(sum(1 for row in git_r6 if phrase in canonical(row["input"])), 0)
        for run_id in ("rd09-trial-20261230-r5", "rd09-trial-20261230-r6"):
            l0_rows = [row for row in self.rows if row["run_id"] == run_id and row["layer"] == "L0"]
            self.assertEqual(len(l0_rows), 1)
            facts = l0_rows[0]["output"]["facts"]
            identity_r2 = [
                row for row in l2_rows
                if row["run_id"] == run_id and row["node_id"] == "identity" and row["round"] == 2
            ][0]
            gap = identity_r2["input"]["visible"]["feedback"]["gap_response"]
            self.assertEqual(gap["facts"], facts)
            self.assertEqual(gap["request_id"], l0_rows[0]["input"]["request"]["request_id"])
            self.assertEqual(gap["response_id"], l0_rows[0]["output"]["response_id"])

    def test_07_leak_check_no_masked_diff_or_oracle_or_hidden_answer(self):
        scan = node_export.leak_scan(self.rows, self.forbidden)
        self.assertEqual(scan["status"], "PASS")
        self.assertEqual(scan["matches"], [])
        self.assertEqual(scan["checked_rows"], 46)
        hidden_body, _, _ = rd09_trial._masked_fim_spec()
        for row in self.rows:
            scrubbed = ({key: value for key, value in row.items() if key != "output"}
                        if row["layer"] == "L3" else row)
            self.assertNotIn(hidden_body, canonical(scrubbed), row["export_id"])
            self.assertNotIn("oracle", canonical(row).lower(), row["export_id"])
        oracle_tokens = [
            "computes_acceptance", "digest_none_when_skipped",
            "guards_compact_projection", "rd09-independent-hidden-oracle", "oracle_ref",
        ]
        oracle_scan = node_export.leak_scan(
            self.rows, {"*": oracle_tokens}, skip_output_layers=())
        self.assertEqual(oracle_scan["status"], "PASS", oracle_scan["matches"])
        self.assertEqual(oracle_scan["matches"], [])
        manifest_text = (self.export_dir / "manifest.json").read_text(encoding="utf-8")
        self.assertNotIn("oracle", manifest_text.lower())
        for token in oracle_tokens:
            self.assertNotIn(token, manifest_text)
        git_tokens = list(self.git_task.hidden_tokens)
        self.assertGreater(len(git_tokens), 0)
        for row in (item for item in self.rows
                    if item["root_task_id"] == "rd09:git-masked-projection-gate"):
            for token in git_tokens:
                self.assertNotIn(token, canonical(row["input"]),
                                 (row["export_id"], digest(token)))
        stores = {
            "rd09-trial-20261230-r5": STORE_R5,
            "rd09-trial-20261230-r6": STORE_R6,
        }
        for row in (item for item in self.rows if item["layer"] == "L3"):
            response = _artifact(stores[row["run_id"]], row["response_ref"])
            self.assertEqual(row["output"], response)

    def test_08_reference_consumer_excludes_non_positive_and_invalid_rows(self):
        report = self.consumer.report()
        self.assertTrue(self.consumer.validation["ok"], self.consumer.validation["errors"])
        self.assertEqual(report["positive_count"], 32)
        self.assertEqual(report["positive_by_layer"], {"L0": 1, "L1": 10, "L2": 16, "L3": 5})
        self.assertEqual(report["excluded_count"], 14)
        self.assertEqual(report["excluded_reason_counts"], {
            "label:diagnostic_gap": 1,
            "label:negative_local_failure": 3,
            "label:negative_task_failure": 10,
        })
        positive_ids = {row["export_id"] for row in self.consumer.positive_examples()}
        self.assertEqual(len(positive_ids), 32)
        for row in self.consumer.positive_examples():
            self.assertEqual(row["task_outcome"], "PASS")
            self.assertEqual(row["group_id"], node_export.group_id_for(row["root_task_id"]))
        for row in self.consumer.consumption["excluded"]:
            self.assertNotIn(row["export_id"], positive_ids)
        self.assertFalse(any(
            row["run_id"] == "rd09-trial-20261230-r5"
            and row["root_task_id"] == "rd09:git-masked-projection-gate"
            for row in self.consumer.positive_examples()
        ))
        plans = [
            row for row in self.rows
            if row["layer"] == "L2" and row.get("output_kind") == "local_plan"
        ]
        self.assertEqual(len(plans), 6)
        positive_plans = [row for row in plans if row["outcome"]["positive_candidate"]]
        self.assertEqual(len(positive_plans), 5)
        for row in plans:
            self.assertEqual(row["validator"]["verdict"], "PASS")
            self.assertEqual(row["outcome"]["business_status"], "UNKNOWN")
            self.assertIs(row["outcome"]["node_closed"], False)
        for row in positive_plans:
            self.assertEqual(row["outcome"]["task_outcome"], "PASS")
        self.assertEqual(sum(
            1 for row in plans if row["outcome"]["label"] == "negative_task_failure"), 1)
        base = copy.deepcopy(next(
            row for row in self.rows
            if row["outcome"]["label"] == "positive_candidate" and row["layer"] == "L2"
        ))
        cases = []
        missing = copy.deepcopy(base)
        missing.pop("validator_refs")
        cases.append(("missing_validator_refs", missing, "missing_fields:validator_refs"))
        bad_positive = copy.deepcopy(base)
        bad_positive["validator"]["verdict"] = "FAIL"
        cases.append(("positive_validator_not_pass", bad_positive, "positive_validator_not_pass"))
        bad_task = copy.deepcopy(base)
        bad_task["outcome"]["task_outcome"] = "FAIL"
        cases.append(("positive_task_not_pass", bad_task, "positive_task_not_pass"))
        quarantined = copy.deepcopy(base)
        quarantined["outcome"]["quarantine_reasons"] = ["tampered"]
        cases.append(("positive_with_quarantine", quarantined, "positive_with_quarantine"))
        multi = copy.deepcopy(next(
            row for row in self.rows
            if row["layer"] == "L2" and row["round"] == 2
            and row["outcome"]["label"] == "positive_candidate"
        ))
        multi["feedback_ref"] = "l2:" + "0" * 64
        cases.append(("invalid_feedback_link", multi, "invalid_feedback_link"))
        for name, bad_row, expected_reason in cases:
            result = node_export.consume_rows([bad_row])
            self.assertEqual(result["positive_count"], 0, name)
            reasons = {reason for item in result["excluded"] for reason in item["reasons"]}
            self.assertIn(expected_reason, reasons, name)
        tampered_dir = self.tmp / "tampered"
        shutil.copytree(self.export_dir, tampered_dir)
        tampered_path = tampered_dir / "nodes.jsonl"
        lines = tampered_path.read_text(encoding="utf-8").splitlines()
        changed = json.loads(lines[0])
        changed["unexpected"] = True
        lines[0] = canonical(changed)
        tampered_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tampered = node_export.NodeTrainingConsumer(tampered_dir)
        self.assertFalse(tampered.validation["ok"])
        self.assertIn("nodes_jsonl_digest_mismatch", tampered.validation["errors"])

    def test_09_group_isolation_and_group_splits(self):
        groups = self.consumer.by_group()
        self.assertEqual(len(groups), 5)
        roots_to_groups: dict[str, set] = {}
        for row in self.rows:
            self.assertEqual(row["group_id"], node_export.group_id_for(row["root_task_id"]))
            roots_to_groups.setdefault(row["root_task_id"], set()).add(row["group_id"])
            self.assertEqual(row["group_split"], node_export.split_for_group(row["group_id"]))
        for root, gids in roots_to_groups.items():
            self.assertEqual(len(gids), 1, root)
        self.assertEqual(len({next(iter(gids)) for gids in roots_to_groups.values()}), 5)
        for gid, members in groups.items():
            self.assertEqual(len({row["group_split"] for row in members}), 1, gid)
            self.assertEqual(
                sum(1 for row in self.rows if row["group_id"] == gid), len(members))
        git_gid = node_export.group_id_for("rd09:git-masked-projection-gate")
        git_group = self.manifest["groups"][git_gid]
        self.assertEqual(git_group["root_task_id"], "rd09:git-masked-projection-gate")
        self.assertEqual(git_group["run_ids"],
                         ["rd09-trial-20261230-r5", "rd09-trial-20261230-r6"])
        self.assertEqual(git_group["task_outcomes"], ["FAIL", "PASS"])
        self.assertEqual(git_group["layers"], {"L0": 2, "L1": 4, "L2": 12, "L3": 2})
        self.assertEqual(git_group["labels"], {
            "diagnostic_gap": 1,
            "negative_local_failure": 1,
            "negative_task_failure": 10,
            "positive_candidate": 8,
        })
        total_split = sum(
            len(self.consumer.select_split(split))
            for split in ("train", "validation", "test")
        )
        self.assertEqual(total_split, 46)

    def test_10_static_no_teacher_credentials_or_mutable_store(self):
        source = Path(node_export.__file__).read_text(encoding="utf-8")
        for token in ("httpx", "SchoolNodeClient", ".env", "UNIVERSITY_", "api_key", "environ"):
            self.assertNotIn(token, source, token)
        self.assertNotIn("from .common.storage import Store", source)
        self.assertNotIn("Store(", source)
        for token in ("flatten", "chain", "from_iterable"):
            self.assertNotIn(token, source, token)
        for line in source.splitlines():
            self.assertFalse(line.strip().startswith("assert "), line)
        self.assertTrue((self.export_dir / "nodes.jsonl").is_file())
        self.assertTrue((self.export_dir / "manifest.json").is_file())
