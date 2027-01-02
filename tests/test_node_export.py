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
from data_factory.lineage_registry import (
    LineageConflictError, LineageRegistry, LineageRegistryError,
)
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


def _write_artifact(root: Path, value) -> str:
    ref = digest(value)
    path = root / "artifacts" / (ref + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical(value), encoding="utf-8")
    return ref


def _make_diagnostic_store(root: Path, calls: list[dict], *, run_id: str = "run",
                           task_id: str = "task", status: str = "VERIFIED",
                           include_task: bool = True) -> None:
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "index.sqlite")
    try:
        db.executescript(
            """
            CREATE TABLE recursive_tasks(run_id TEXT, task_id TEXT, status TEXT);
            CREATE TABLE recursive_events(id INTEGER PRIMARY KEY, run_id TEXT, task_id TEXT,
                                          node_id TEXT, event TEXT, payload TEXT);
            CREATE TABLE node_round_items(run_id TEXT, work_item_id TEXT, task_id TEXT,
                                          node_id TEXT, role TEXT, round INTEGER,
                                          attempt INTEGER, invocation_id TEXT,
                                          input_refs TEXT, output_refs TEXT,
                                          feedback_ref TEXT, validator_refs TEXT);
            """
        )
        next_id = 1

        def add_event(node_id: str, kind: str, payload: dict) -> int:
            nonlocal next_id
            event_id = next_id
            next_id += 1
            db.execute(
                "INSERT INTO recursive_events VALUES (?,?,?,?,?,?)",
                (event_id, run_id, task_id, node_id, kind, canonical(payload)),
            )
            return event_id

        add_event("dispatcher", "DISPATCH", {})
        actions = {"L0": "lookup", "L1": "split", "L2": "plan", "L3": "implement"}
        for index, call in enumerate(calls):
            role = call.get("role", "L1")
            node_id = call.get("node_id", "node-1")
            work_item_id = call.get("work_item_id", f"work-{index + 1}")
            request = copy.deepcopy(call.get("request") or {"visible": {"goal": f"g{index + 1}"}})
            response = copy.deepcopy(call.get("response") or {"ok": True})
            adapted = copy.deepcopy(call.get("adapted") or {"adapted": index + 1})
            request_ref = _write_artifact(root, request)
            invoked_id = add_event(
                node_id,
                "INVOKED",
                {
                    "role": role,
                    "request_ref": request_ref,
                    "input_tokens": 1,
                    "work_item_id": work_item_id,
                    "node_version": 1,
                    "graph_revision": 1,
                },
            )
            invocation = "recursive:" + digest([run_id, task_id, invoked_id])
            raw = {
                "schema": call.get("schema", "minari.role/1"),
                "role": role,
                "task_id": task_id,
                "node_id": node_id,
                "invocation_id": invocation,
                "candidate_id": f"candidate:{index + 1}",
                "request": request,
                "response": response,
                "work_item_id": work_item_id,
                "node_version": 1,
                "graph_revision": 1,
                "training_eligible": False,
                "production_enabled": False,
            }
            raw_ref = _write_artifact(root, raw)
            adapted_ref = _write_artifact(root, adapted)
            if call.get("returned", True):
                returned_payload = {
                    "role": role,
                    "invoked": invoked_id,
                    "raw_ref": raw_ref,
                    "invocation_id": invocation,
                    "tokens": 2,
                }
                add_event(node_id, "RETURNED", returned_payload)
                for _ in range(int(call.get("extra_returns", 0))):
                    add_event(node_id, "RETURNED", returned_payload)
            if call.get("decided", True):
                decision = {
                    "role": role,
                    "action": call.get("action", actions[role]),
                    "invocation_id": invocation,
                    "candidate_id": f"candidate:{index + 1}",
                    "raw_ref": raw_ref,
                    "adapted_ref": adapted_ref,
                    "work_item_id": work_item_id,
                    "node_version": 1,
                    "graph_revision": 1,
                }
                add_event(node_id, "DECISION", decision)
                for _ in range(int(call.get("extra_decisions", 0))):
                    add_event(node_id, "DECISION", decision)
            if "check_events" in call:
                for event in call["check_events"]:
                    add_event(
                        node_id,
                        event["event"],
                        {"invocation_id": invocation, **event.get("payload", {})},
                    )
            elif role == "L1":
                add_event(node_id, "GRAPH_REVISED", {"invocation_id": invocation})
            elif role in ("L2", "L3"):
                add_event(
                    node_id,
                    "LOCAL_CHECKED" if role == "L2" else "IMPLEMENTATION_CHECKED",
                    {"invocation_id": invocation, "status": "PASS"},
                )
            elif role == "L0":
                add_event(
                    node_id,
                    "TOOL_LOOKUP",
                    {"invocation_id": invocation, "sources": ["source:test"]},
                )
            if call.get("round_item", role != "L0"):
                validators = call.get(
                    "validator_refs",
                    ["l1-decomp:test"] if role == "L1" else ["validator:test"],
                )
                round_invocation = ("l3-round:" + invocation) if role == "L3" else invocation
                db.execute(
                    "INSERT INTO node_round_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        run_id,
                        work_item_id,
                        task_id,
                        node_id,
                        role,
                        1,
                        1,
                        round_invocation,
                        canonical([]),
                        canonical([]),
                        None,
                        canonical(validators),
                    ),
                )
            if call.get("orphan_return"):
                add_event(
                    node_id,
                    "RETURNED",
                    {
                        "role": role,
                        "invoked": 999999,
                        "raw_ref": raw_ref,
                        "invocation_id": "recursive:orphan",
                        "tokens": 1,
                    },
                )
            if call.get("orphan_decision"):
                add_event(
                    node_id,
                    "DECISION",
                    {
                        "role": role,
                        "action": "split",
                        "invocation_id": "recursive:orphan",
                        "candidate_id": "candidate:orphan",
                        "raw_ref": raw_ref,
                        "adapted_ref": adapted_ref,
                        "work_item_id": work_item_id,
                        "node_version": 1,
                        "graph_revision": 1,
                    },
                )
        if include_task:
            db.execute("INSERT INTO recursive_tasks VALUES (?,?,?)", (run_id, task_id, status))
        db.commit()
    finally:
        db.close()


def _synthetic_positive_row(rows, layer="L2"):
    """Reviewed autonomous-row fixture for row-validation tests."""
    row = copy.deepcopy(next(item for item in rows if item["layer"] == layer))
    row["provenance"]["source_kind"] = "autonomous_model"
    row["origin_class"] = "autonomous_model"
    row["source_inheritance"] = {
        "status": "verified", "formal_training_allowed": False,
        "positive_supervision_allowed": True, "training_prohibited": False,
    }
    row["supervision"] = {"eligible": True, "target": "output.raw"}
    row["output"] = {"raw": canonical(row["output"])}
    row["validator"] = {
        **row["validator"], "verdict": "PASS",
        "kind": node_export._SUPERVISION_CHECKS[layer],
    }
    if not row["validator_refs"]:
        row["validator_refs"] = ["synthetic-validator"]
    row["outcome"].update(label="positive_candidate", positive_candidate=True,
                          quarantine_reasons=[], validator_verdict="PASS")
    return row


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
        raw_rows = [parse(line) for line in
                    (cls.export_dir / "nodes.jsonl").read_text(encoding="utf-8").splitlines()
                    if line.strip()]
        cls.reviewed_digests = [digest(row) for row in raw_rows]
        cls.component_by_task = {
            row["root_task_id"]: "rd10-component:" + digest(row["root_task_id"])
            for row in raw_rows
        }
        cls.splits_by_component = {
            component: frozenset({node_export.split_for_group(
                node_export.group_id_for(task_id),
            )})
            for task_id, component in cls.component_by_task.items()
        }
        cls.lineage = node_export.LineageIndex(
            component_by_task=cls.component_by_task,
            splits_by_component=cls.splits_by_component,
        )
        cls.consumer = node_export.NodeTrainingConsumer(
            cls.export_dir, forbidden_tokens=cls.forbidden, store_roots=cls.stores,
            reviewed_digests=cls.reviewed_digests, lineage=cls.lineage)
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
        self.assertEqual(manifest["label_counts"], {"quarantine": 46})
        self.assertIs(manifest["formal_training_admitted"], False)
        self.assertEqual(manifest["scope_separation"],
                         {"isolated_preview": True, "formal_training": False})
        self.assertEqual(manifest["reconciliation"]["unexplained_orphans"]["total"], 0)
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
            self.assertEqual(row["outcome"]["label"], "quarantine")
            self.assertIs(row["outcome"]["positive_candidate"], False)
            self.assertIn("fixed_template_control", row["outcome"]["quarantine_reasons"])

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
            if row["layer"] == "L0":
                self.assertTrue(row["l0"]["step_refs"])
                self.assertEqual(row["validator_refs"], [])
                self.assertEqual(row["validator"]["kind"], "l0_recovery_trace")
            else:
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
        # task_outcome is an audit snapshot; root failure does not propagate into local labels.
        self.assertFalse(any(row["outcome"]["label"] == "negative_task_failure" for row in git_r5))
        self.assertTrue(all(row["outcome"]["label"] == "quarantine" for row in git_r5))
        self.assertTrue(all("fixed_template_control" in row["outcome"]["quarantine_reasons"]
                            for row in git_r5))
        self.assertTrue(any(row["validator"]["verdict"] == "PASS" for row in git_r5))
        self.assertTrue(any(row["validator"]["verdict"] == "FAIL" for row in git_r5))
        self.assertTrue(all(row["outcome"]["task_outcome"] == "PASS" for row in git_r6))
        self.assertTrue(all(row["outcome"]["label"] == "quarantine" for row in git_r6))
        self.assertTrue(all("fixed_template_control" in row["outcome"]["quarantine_reasons"]
                            for row in git_r6))
        self.assertFalse({row["export_id"] for row in git_r5} & {row["export_id"] for row in git_r6})
        self.assertEqual({row["group_id"] for row in git_r5}, {row["group_id"] for row in git_r6})
        other_r5 = [
            row for row in self.rows
            if row["run_id"] == "rd09-trial-20261230-r5"
            and row["root_task_id"] != "rd09:git-masked-projection-gate"
        ]
        self.assertEqual(len(other_r5), 26)
        self.assertTrue(all(row["outcome"]["task_outcome"] == "PASS" for row in other_r5))
        self.assertTrue(all(row["outcome"]["label"] == "quarantine" for row in other_r5))
        self.assertTrue(all("fixed_template_control" in row["outcome"]["quarantine_reasons"]
                            for row in other_r5))
        self.assertEqual(sum(1 for row in self.rows if row["validator"]["verdict"] == "FAIL"), 4)
        l1_rows = [row for row in self.rows if row["layer"] == "L1"]
        self.assertEqual(len(l1_rows), 12)
        self.assertTrue(all(":L1:" in row["call_id"] and ":f0:" in row["call_id"] for row in l1_rows))
        self.assertTrue(all(":f0:" not in row["invocation_id"] for row in l1_rows))
        self.assertTrue(all("fixed_template_control" in row["outcome"]["quarantine_reasons"]
                            for row in self.rows))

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
        self.assertTrue(all(row["outcome"]["label"] == "quarantine" for row in git_multi))
        self.assertTrue(all("fixed_template_control" in row["outcome"]["quarantine_reasons"]
                            for row in git_multi))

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
        self.assertEqual(report["positive_count"], 0)
        self.assertEqual(report["positive_by_layer"], {"L0": 0, "L1": 0, "L2": 0, "L3": 0})
        self.assertEqual(report["excluded_count"], 46)
        self.assertEqual(report["positive_count"] + report["excluded_count"],
                         report["row_count"])
        self.assertGreaterEqual(report["excluded_reason_counts"].get("quarantined", 0), 46)
        self.assertTrue(all(receipt["label"] == "quarantine"
                            for receipt in self.consumer.consumption["excluded"]))
        positive_ids = {row["export_id"] for row in self.consumer.positive_examples()}
        self.assertEqual(len(positive_ids), 0)
        for row in self.consumer.positive_examples():
            self.assertIn(row["task_outcome"], ("PASS", "FAIL", "UNKNOWN"))
            self.assertEqual(row["group_id"], node_export.group_id_for(row["root_task_id"]))
        for row in self.consumer.consumption["excluded"]:
            self.assertNotIn(row["export_id"], positive_ids)
        self.assertTrue(any(
            row["run_id"] == "rd09-trial-20261230-r5"
            and row["root_task_id"] == "rd09:git-masked-projection-gate"
            for row in self.consumer.rows
        ))
        plans = [
            row for row in self.rows
            if row["layer"] == "L2" and row.get("output_kind") == "local_plan"
        ]
        self.assertEqual(len(plans), 6)
        positive_plans = [row for row in plans if row["outcome"]["positive_candidate"]]
        self.assertEqual(len(positive_plans), 0)
        for row in plans:
            self.assertEqual(row["validator"]["verdict"], "PASS")
            self.assertEqual(row["outcome"]["business_status"], "UNKNOWN")
            self.assertIs(row["outcome"]["node_closed"], False)
            self.assertEqual(row["outcome"]["label"], "quarantine")
            self.assertIn("fixed_template_control", row["outcome"]["quarantine_reasons"])
        for row in plans:
            self.assertIn(row["outcome"]["task_outcome"], ("PASS", "FAIL"))
        self.assertFalse(any(row["outcome"]["label"] == "negative_task_failure"
                             for row in plans))
        base = _synthetic_positive_row(self.rows, "L2")
        cases = []
        missing = copy.deepcopy(base)
        missing.pop("validator_refs")
        cases.append(("missing_validator_refs", missing, "missing_fields:validator_refs"))
        bad_positive = copy.deepcopy(base)
        bad_positive["validator"]["verdict"] = "FAIL"
        cases.append(("positive_validator_not_pass", bad_positive, "positive_validator_not_pass"))
        bad_flag = copy.deepcopy(base)
        bad_flag["outcome"]["positive_candidate"] = False
        cases.append(("positive_label_mismatch", bad_flag, "positive_label_mismatch"))
        bad_label = copy.deepcopy(base)
        bad_label["outcome"]["label"] = "unknown"
        cases.append(("positive_label_mismatch_reverse", bad_label, "positive_label_mismatch"))
        quarantined = copy.deepcopy(base)
        quarantined["outcome"]["quarantine_reasons"] = ["tampered"]
        cases.append(("positive_with_quarantine", quarantined, "positive_with_quarantine"))
        multi = _synthetic_positive_row(
            [row for row in self.rows if row["layer"] == "L2" and row["round"] == 2], "L2")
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
        self.assertEqual(git_group["labels"], {"quarantine": 20})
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

    def test_11_finalize_row_label_decision_table(self):
        template = copy.deepcopy(next(
            row for row in self.rows if row["layer"] == "L2"
        ))
        template["provenance"]["source_kind"] = "autonomous_model"
        template["outcome"]["quarantine_reasons"] = []

        def classify(*, task="PASS", verdict="PASS", row_kind=None,
                     output_kind=None, reasons=None, settlement=None):
            row = copy.deepcopy(template)
            row["outcome"]["task_outcome"] = task
            row["outcome"]["quarantine_reasons"] = list(reasons or [])
            if settlement is not None:
                row["outcome"]["settlement_status"] = settlement
            row["validator"]["verdict"] = verdict
            if row_kind is not None:
                row["row_kind"] = row_kind
            if output_kind is not None:
                row["output_kind"] = output_kind
            return node_export._finalize_row(row)["outcome"]

        cases = (
            ("positive", {}, "positive_candidate", True),
            ("verdict_fail", {"verdict": "FAIL"}, "negative_local_failure", False),
            ("task_fail_not_propagated", {"task": "FAIL"}, "positive_candidate", True),
            ("task_unknown_not_propagated", {"task": "UNKNOWN", "verdict": "FAIL"},
             "negative_local_failure", False),
            ("diagnostic_row", {"verdict": "UNKNOWN", "row_kind": "diagnostic_gap"},
             "diagnostic_gap", False),
            ("diagnostic_output", {"verdict": "UNKNOWN", "output_kind": "gap"},
             "diagnostic_gap", False),
            ("quarantine", {"reasons": ["tampered"]}, "quarantine", False),
            ("quarantine_wins", {"verdict": "PASS", "reasons": ["tampered"]}, "quarantine", False),
            ("unknown", {"verdict": "UNKNOWN"}, "unknown", False),
            ("unverified", {"verdict": "NOT_RUN"}, "unverified", False),
            ("stopped_budget", {"verdict": "UNKNOWN", "settlement": "STOPPED_BUDGET"},
             "stopped_budget", False),
            ("stopped_no_progress", {"verdict": "UNKNOWN", "settlement": "STOPPED_NO_PROGRESS"},
             "stopped_no_progress", False),
            ("stopped", {"verdict": "UNKNOWN", "settlement": "STOPPED"}, "stopped", False),
            ("interrupted", {"verdict": "UNKNOWN", "settlement": "INTERRUPTED"}, "interrupted", False),
            ("settlement_keeps_role_pass", {"verdict": "PASS", "settlement": "STOPPED"},
             "positive_candidate", True),
        )
        for name, changes, label, positive in cases:
            with self.subTest(case=name):
                outcome = classify(**changes)
                self.assertEqual(outcome["label"], label)
                self.assertIs(outcome["positive_candidate"], positive)
                self.assertEqual(outcome["validator_verdict"], changes.get("verdict", "PASS"))
        unknown = classify(verdict="UNKNOWN")
        self.assertIs(unknown["positive_candidate"], False)
        self.assertNotEqual(unknown["label"], "positive_candidate")
        self.assertEqual(unknown["validator_verdict"], "UNKNOWN")

    def test_12_export_identity_is_component_sensitive_and_checked(self):
        identity = {
            "run_id": "run-a",
            "layer": "L2",
            "root_task_id": "task-a",
            "node_id": "node-a",
            "invocation_key": "inv-a",
            "round_no": 2,
            "attempt_no": 1,
        }
        base = node_export.export_id_for(**identity)
        self.assertEqual(base, node_export.export_id_for(**identity))
        for field, replacement in (
            ("run_id", "run-b"),
            ("layer", "L3"),
            ("root_task_id", "task-b"),
            ("node_id", "node-b"),
            ("invocation_key", "inv-b"),
            ("round_no", 3),
            ("attempt_no", 2),
        ):
            with self.subTest(field=field):
                changed = dict(identity)
                changed[field] = replacement
                self.assertNotEqual(base, node_export.export_id_for(**changed))
        self.assertNotEqual(
            node_export.export_id_for(**{**identity, "round_no": None}),
            node_export.export_id_for(**{**identity, "round_no": 0}),
        )
        row = _synthetic_positive_row(self.rows, "L2")
        row["export_id"] = "rd10:" + "0" * 64
        self.assertIn("export_id_mismatch", node_export.validate_node_row(row))

    def test_13_row_validation_rejects_boundary_and_role_evidence_corruption(self):
        l1 = copy.deepcopy(next(row for row in self.rows if row["layer"] == "L1"))
        l2 = _synthetic_positive_row(self.rows, "L2")
        l2_multi = copy.deepcopy(next(
            row for row in self.rows if row["layer"] == "L2" and int(row["round"] or 0) > 1
        ))
        l3 = copy.deepcopy(next(row for row in self.rows if row["layer"] == "L3"))
        cases = []
        cases.append(("non_object", None, "row_not_object"))
        value = copy.deepcopy(l2)
        value.pop("source_store")
        cases.append(("missing_field", value, "missing_fields:source_store"))
        value = copy.deepcopy(l2)
        value["schema_version"] = "rd10-node-view-0.0"
        cases.append(("schema_version", value, "schema_version"))
        value = copy.deepcopy(l2)
        value["role"] = "L3"
        cases.append(("role_mismatch", value, "role_layer_mismatch"))
        value = copy.deepcopy(l2)
        value["training_eligible"] = True
        cases.append(("boundary", value, "boundary_violation"))
        value = copy.deepcopy(l2)
        value["input"] = {}
        cases.append(("empty_input", value, "missing_input"))
        value = copy.deepcopy(l2)
        value["validator"] = {"verdict": "MAYBE"}
        cases.append(("invalid_validator", value, "invalid_validator"))
        value = copy.deepcopy(l2)
        value["round"] = 0
        cases.append(("l2_round_zero", value, "invalid_l2_round"))
        value = copy.deepcopy(l2_multi)
        value["feedback_ref"] = None
        cases.append(("l2_missing_feedback", value, "multi_round_missing_feedback_ref"))
        value = copy.deepcopy(l3)
        value["attempt"] = "1"
        cases.append(("l3_attempt_type", value, "invalid_l3_round_attempt"))
        value = copy.deepcopy(l2)
        value["outcome"]["label"] = "diagnostic_gap"
        cases.append(("positive_label_mismatch", value, "positive_label_mismatch"))
        value = copy.deepcopy(l2)
        value["group_id"] = "rd10-group:" + "0" * 64
        cases.append(("group_mismatch", value, "group_id_mismatch"))
        value = copy.deepcopy(l2)
        other_split = next(
            split for split in ("train", "validation", "test")
            if split != value["group_split"]
        )
        value["group_split"] = other_split
        cases.append(("split_mismatch", value, "group_split_mismatch"))
        value = copy.deepcopy(l2)
        value["validator_refs"] = ["valid", ""]
        cases.append(("invalid_refs", value, "invalid_validator_refs"))
        value = copy.deepcopy(l1)
        value["validator_refs"] = []
        cases.append(("empty_l1_refs", value, "missing_validator_refs"))
        value = copy.deepcopy(l3)
        value["round"] = 0
        cases.append(("l3_round_zero", value, "invalid_l3_round_attempt"))
        value = copy.deepcopy(l2)
        value["feedback_ref"] = "l2:" + "0" * 64
        cases.append(("l2_first_round_feedback", value, "first_round_feedback_forbidden"))
        value = copy.deepcopy(l2)
        value["outcome"]["label"] = "unknown"
        cases.append(("positive_flag_mismatch", value, "positive_label_mismatch"))
        value = copy.deepcopy(l2)
        value["outcome"]["positive_candidate"] = False
        cases.append(("positive_label_not_true", value, "positive_label_mismatch"))
        for name, row, expected in cases:
            with self.subTest(case=name):
                self.assertIn(expected, node_export.validate_node_row(row))

    def test_14_consumer_enforces_feedback_scope_and_rejects_duplicate_rows(self):
        l2_rows = [row for row in self.rows if row["layer"] == "L2"]
        multi = next(row for row in l2_rows if int(row["round"] or 0) > 1)
        key = (multi["run_id"], multi["root_task_id"], multi["node_id"])
        previous = next(
            row for row in l2_rows
            if (row["run_id"], row["root_task_id"], row["node_id"]) == key
            and row["round"] == multi["round"] - 1
        )
        self.assertEqual(multi["feedback_ref"], previous["validator_refs"][0])
        valid_multi = node_export.consume_rows([previous, multi])
        self.assertFalse(any(
            "invalid_feedback_link" in item["reasons"]
            for item in valid_multi["excluded"]
        ))
        bad_multi = copy.deepcopy(multi)
        bad_multi["feedback_ref"] = "l2:" + "0" * 64
        invalid_multi = node_export.consume_rows([previous, bad_multi])
        self.assertIn(
            "invalid_feedback_link",
            {reason for item in invalid_multi["excluded"] for reason in item["reasons"]},
        )
        l3 = _synthetic_positive_row(self.rows, "L3")
        l3_key = (l3["run_id"], l3["root_task_id"], l3["node_id"])
        same_node_l2 = [
            row for row in l2_rows
            if (row["run_id"], row["root_task_id"], row["node_id"]) == l3_key
        ]
        valid_l3 = node_export.consume_rows(same_node_l2 + [l3])
        self.assertFalse(any(
            "invalid_l3_feedback_ref" in item["reasons"]
            for item in valid_l3["excluded"]
        ))
        bad_l3 = copy.deepcopy(l3)
        bad_l3["feedback_ref"] = "l2:" + "0" * 64
        invalid_l3 = node_export.consume_rows(same_node_l2 + [bad_l3])
        self.assertIn(
            "invalid_l3_feedback_ref",
            {reason for item in invalid_l3["excluded"] for reason in item["reasons"]},
        )
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "dup"
            shutil.copytree(self.export_dir, destination)
            nodes_path = destination / "nodes.jsonl"
            lines = nodes_path.read_text(encoding="utf-8").splitlines()
            positive_line = lines[0]
            duplicate_id = json.loads(positive_line)["export_id"]
            nodes_path.write_text("\n".join([positive_line, *lines]) + "\n",
                                  encoding="utf-8")
            consumer = node_export.NodeTrainingConsumer(destination)
            self.assertFalse(consumer.validation["ok"])
            self.assertIn("duplicate_export_id", consumer.validation["errors"])
            self.assertEqual(consumer.validation["duplicate_export_ids"], [duplicate_id])
            # Fail-closed: an invalid package exposes zero candidates.
            self.assertEqual(consumer.positive_examples(), [])

        duplicate = node_export.consume_rows([self.rows[0], self.rows[0]])
        self.assertEqual(duplicate["positive_count"], 0)
        self.assertEqual(duplicate["positive_rows"], [])
        self.assertTrue(all("duplicate_export_id" in item["reasons"]
                            for item in duplicate["excluded"]))

        round_one = _synthetic_positive_row(
            [row for row in self.rows if row["layer"] == "L2" and row["round"] == 1], "L2")
        round_one["feedback_ref"] = "l2:" + "0" * 64
        feedback_first = node_export.consume_rows([round_one])
        self.assertEqual(feedback_first["positive_count"], 0)
        self.assertIn(
            "first_round_feedback_forbidden",
            {reason for item in feedback_first["excluded"] for reason in item["reasons"]},
        )

    def test_15_group_plan_conserves_rows_and_rejects_conflicting_groups(self):
        plan = node_export.group_plan(self.rows)
        row_ids = [eid for group in plan.values() for eid in group["row_ids"]]
        self.assertEqual(sorted(row_ids), sorted(row["export_id"] for row in self.rows))
        self.assertEqual(len(row_ids), len(set(row_ids)))
        for group in plan.values():
            self.assertEqual(group["row_ids"], sorted(group["row_ids"]))
            self.assertEqual(sum(group["layers"].values()), len(group["row_ids"]))
            self.assertEqual(sum(group["labels"].values()), len(group["row_ids"]))
        self.assertEqual(node_export.group_plan(list(reversed(self.rows))), plan)
        sample = [copy.deepcopy(self.rows[0]), copy.deepcopy(self.rows[1])]
        for row in sample:
            row["root_task_id"] = "root-same"
        sample[0]["group_id"] = node_export.group_id_for("root-same")
        sample[0]["group_split"] = node_export.split_for_group(sample[0]["group_id"])
        sample[1]["group_id"] = sample[0]["group_id"]
        sample[1]["group_split"] = sample[0]["group_split"]
        self.assertEqual(len(node_export.group_plan(sample)), 1)
        conflict = copy.deepcopy(sample)
        conflict[1]["group_id"] = node_export.group_id_for("root-other")
        with self.assertRaises(ValueError):
            node_export.group_plan(conflict)
        conflict = copy.deepcopy(sample)
        conflict[1]["root_task_id"] = "root-other"
        with self.assertRaises(ValueError):
            node_export.group_plan(conflict)
        conflict = copy.deepcopy(sample)
        conflict[1]["group_split"] = next(
            split for split in ("train", "validation", "test")
            if split != sample[0]["group_split"]
        )
        with self.assertRaises(ValueError):
            node_export.group_plan(conflict)

    def test_16_leak_scan_detects_scoped_tokens_and_respects_l3_output_skip(self):
        row = _synthetic_positive_row(self.rows, "L2")
        l3 = copy.deepcopy(next(row for row in self.rows if row["layer"] == "L3"))
        token = "SECRET_LEAK_TOKEN_9f3"
        row["input"] = {"system": f"prefix {token}", "visible": {}}
        scan = node_export.leak_scan([row], {row["root_task_id"]: [token]})
        self.assertEqual(scan["status"], "FAIL")
        self.assertEqual(scan["checked_rows"], 1)
        self.assertEqual(scan["checked_tokens"], 1)
        self.assertEqual(len(scan["matches"]), 1)
        self.assertEqual(scan["matches"][0]["export_id"], row["export_id"])
        self.assertEqual(scan["matches"][0]["token_digest"], digest(token))
        self.assertNotIn(token, canonical(scan))
        self.assertEqual(
            node_export.leak_scan([row], {"other-task": [token]})["status"], "PASS")
        self.assertEqual(
            node_export.leak_scan([row], {"*": [token]})["status"], "FAIL")
        l3["output"] = {"artifact_kind": "text", "content": f"target {token}", "notes": ""}
        self.assertEqual(node_export.leak_scan([l3], {"*": [token]})["status"], "PASS")
        self.assertEqual(
            node_export.leak_scan(
                [l3], {"*": [token]}, skip_output_layers=())["status"],
            "FAIL",
        )
        l3["input"] = {"system": f"input {token}", "visible": {}}
        self.assertEqual(node_export.leak_scan([l3], {"*": [token]})["status"], "FAIL")
        with self.assertRaises(ValueError):
            node_export.leak_scan([row], ["not-a-mapping"])
        quoted = copy.deepcopy(row)
        quoted["input"] = {"system": 'prefix he said "x" then next', "visible": {}}
        self.assertEqual(
            node_export.leak_scan([quoted], {"*": ['he said "x"']})["status"], "FAIL")
        multiline = copy.deepcopy(row)
        multiline["input"] = {"system": "line one\nline \"two\"", "visible": {}}
        self.assertEqual(
            node_export.leak_scan([multiline], {"*": ['line one\nline "two"']})["status"],
            "FAIL")
        folded = copy.deepcopy(row)
        folded["input"] = {"system": "prefix s\\u212Aecr\\u212Aet token", "visible": {}}
        self.assertEqual(
            node_export.leak_scan([folded], {"*": ["secret token"]})["status"], "PASS")
        casefold = copy.deepcopy(row)
        casefold["input"] = {"system": "prefix SECRET_TOKEN value", "visible": {}}
        self.assertEqual(
            node_export.leak_scan([casefold], {"*": ["secret_token"]})["status"], "FAIL")

    def test_17_verify_evidence_rejects_missing_events_artifacts_and_steps(self):
        def first(layer):
            return copy.deepcopy(next(row for row in self.rows if row["layer"] == layer))

        cases = []
        row = first("L2")
        row["input_refs"] = ["l2:" + "0" * 64]
        cases.append(("l2_projection", row, "unresolvable_projection"))
        row = first("L2")
        row["output_refs"] = ["l2:" + "0" * 64]
        cases.append(("l2_output", row, "unresolvable_output"))
        row = first("L2")
        row["validator_refs"] = ["l2:" + "0" * 64]
        cases.append(("l2_validator", row, "unresolvable_validator"))
        row = first("L1")
        row["invocation_id"] = "missing-invocation"
        cases.append(("l1_event", row, "missing_l1_event"))
        row = first("L3")
        row["provenance"]["patch_refs"] = ["0" * 64]
        cases.append(("l3_patch", row, "unresolvable_patch_ref"))
        row = first("L3")
        check_key = next(iter(row["provenance"]["local_check_refs"]))
        row["provenance"]["local_check_refs"][check_key] = "0" * 64
        cases.append(("l3_local_check", row, "unresolvable_local_check"))
        row = first("L0")
        row["output_refs"] = ["missing-response"]
        cases.append(("l0_response", row, "missing_l0_response"))
        row = first("L0")
        row["l0"]["step_refs"] = ["bad"]
        cases.append(("l0_step_format", row, "invalid_l0_step_ref"))
        row = first("L0")
        row["l0"]["step_refs"] = ["l0_rec_steps:999999"]
        cases.append(("l0_step_missing", row, "missing_l0_step"))
        row = first("L2")
        row["run_id"] = "unknown-run"
        cases.append(("unknown_run", row, "missing_store_reader"))
        for name, row, expected in cases:
            with self.subTest(case=name):
                result = node_export.verify_evidence([row], self.stores)
                self.assertFalse(result["ok"])
                self.assertTrue(
                    any(expected in error for error in result["errors"]),
                    (name, result["errors"]),
                )

    def test_18_reconcile_detects_loss_inflation_and_reports_extra_runs(self):
        baseline = node_export.reconcile_with_store(self.stores, self.rows)
        self.assertTrue(baseline["ok"])
        self.assertEqual(
            node_export.reconcile_with_store(self.stores, list(reversed(self.rows))),
            baseline,
        )
        victim = copy.deepcopy(next(
            row for row in self.rows
            if row["run_id"].endswith("r6") and row["layer"] == "L1"
        ))
        dropped = [row for row in self.rows if row["export_id"] != victim["export_id"]]
        loss = node_export.reconcile_with_store(self.stores, dropped)
        self.assertFalse(loss["ok"])
        self.assertEqual(loss["exported_rows"], 45)
        self.assertTrue(any(not check["matched"] for check in loss["checks"]))
        inflated = list(self.rows) + [victim]
        extra_rows = node_export.reconcile_with_store(self.stores, inflated)
        self.assertFalse(extra_rows["ok"])
        self.assertEqual(extra_rows["exported_rows"], 47)
        orphan = copy.deepcopy(next(row for row in self.rows if row["layer"] == "L0"))
        orphan["run_id"] = "not-a-store"
        reported = node_export.reconcile_with_store(self.stores, list(self.rows) + [orphan])
        self.assertIn("not-a-store", reported["extra_run_ids_in_export"])
        self.assertFalse(reported["ok"])
        self.assertTrue(reported["unexplained_orphans"]["unbacked_export_records"])
        self.assertEqual(baseline["unexplained_orphans"]["total"], 0)
        stripped = copy.deepcopy(self.rows)
        l0_row = next(row for row in stripped if row["layer"] == "L0")
        l0_row["l0"]["step_refs"] = []
        l0_row["validator_refs"] = []
        unpaired = node_export.reconcile_with_store(self.stores, stripped)
        self.assertFalse(unpaired["ok"])
        self.assertTrue(unpaired["unexplained_orphans"]["orphan_l0_steps"])
        self.assertTrue(any(check["source"] == "l0_rec_steps" and not check["matched"]
                            for check in unpaired["checks"]))

    def test_19_export_is_deterministic_separate_and_non_overwriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            first = node_export.export_node_views(
                self.stores, base / "first", forbidden_tokens=self.forbidden)
            second = node_export.export_node_views(
                self.stores, base / "second", forbidden_tokens=self.forbidden)
            self.assertEqual(
                (base / "first" / "nodes.jsonl").read_bytes(),
                (base / "second" / "nodes.jsonl").read_bytes(),
            )
            self.assertEqual(canonical(first), canonical(second))
            left = node_export.build_rows(self.stores)
            right = node_export.build_rows(list(reversed(self.stores)))
            self.assertEqual(
                {row["export_id"]: canonical(row) for row in left},
                {row["export_id"]: canonical(row) for row in right},
            )
            snapshot = {
                name: (base / "first" / name).read_bytes()
                for name in ("nodes.jsonl", "manifest.json")
            }
            with self.assertRaises(FileExistsError):
                node_export.export_node_views(
                    self.stores, base / "first", forbidden_tokens=self.forbidden)
            for name, content in snapshot.items():
                self.assertEqual((base / "first" / name).read_bytes(), content)
            with self.assertRaises(ValueError):
                node_export.export_node_views([], base / "empty")
            unscanned = node_export.export_node_views(self.stores, base / "unscanned")
            self.assertNotEqual(unscanned["leak_check"]["status"], "PASS")
            self.assertEqual(unscanned["leak_check"]["matches"], [])
            leaked_dest = base / "leaked"
            with self.assertRaisesRegex(ValueError, "leak scan"):
                node_export.export_node_views(
                    self.stores, leaked_dest, forbidden_tokens={"*": ["rd10:"]})
            self.assertFalse(leaked_dest.exists())
            manifest_dest = base / "manifest-leak"
            with self.assertRaisesRegex(ValueError, "leak scan"):
                node_export.export_node_views(
                    self.stores, manifest_dest,
                    forbidden_tokens={"*": ["rd10-node-export-0.1"]})
            self.assertFalse(manifest_dest.exists())
            self.assertFalse(any(path.name.startswith(".node-export-") for path in base.iterdir()))

    def test_20_quarantined_row_is_retained_and_not_trained(self):
        victim = next(
            row for row in self.rows
            if row["run_id"].endswith("r6") and row["layer"] == "L1"
        )
        r6_rows = [row for row in self.rows if row["run_id"].endswith("r6")]
        expected_positives = 0
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "store"
            shutil.copytree(STORE_R6, store)
            db = sqlite3.connect(store / "index.sqlite")
            try:
                found = db.execute(
                    "SELECT payload FROM l1_decomp_events "
                    "WHERE run_id=? AND invocation_id=?",
                    (victim["run_id"], victim["invocation_id"]),
                ).fetchone()
                self.assertIsNotNone(found)
                payload = parse(found[0])
                payload["status"] = "REJECTED"
                db.execute(
                    "UPDATE l1_decomp_events SET payload=? "
                    "WHERE run_id=? AND invocation_id=?",
                    (canonical(payload), victim["run_id"], victim["invocation_id"]),
                )
                db.commit()
            finally:
                db.close()
            destination = Path(tmp) / "export"
            manifest = node_export.export_node_views(
                [store], destination, forbidden_tokens=self.forbidden)
            self.assertEqual(manifest["row_count"], len(r6_rows))
            self.assertEqual(manifest["label_counts"].get("quarantine"), len(r6_rows))
            self.assertEqual(
                manifest["label_counts"].get("positive_candidate", 0), expected_positives)
            fresh_rows = [parse(line) for line in
                          (destination / "nodes.jsonl").read_text(encoding="utf-8").splitlines()
                          if line.strip()]
            consumer = node_export.NodeTrainingConsumer(
                destination, forbidden_tokens=self.forbidden, store_roots=[store],
                reviewed_digests=[digest(row) for row in fresh_rows], lineage=self.lineage)
            self.assertTrue(consumer.validation["ok"], consumer.validation["errors"])
            affected = next(
                row for row in consumer.rows if row["export_id"] == victim["export_id"]
            )
            self.assertEqual(affected["outcome"]["label"], "quarantine")
            self.assertIs(affected["outcome"]["positive_candidate"], False)
            self.assertEqual(affected["outcome"]["task_outcome"], "PASS")
            self.assertIn("l1_not_accepted", affected["outcome"]["quarantine_reasons"])
            self.assertEqual(consumer.consumption["positive_count"], expected_positives)
            self.assertEqual(
                consumer.report()["excluded_reason_counts"].get("quarantined"), len(r6_rows))

    def test_21_consumer_rejects_tampered_manifest_and_duplicate_rows(self):
        manifest_cases = (
            (
                "training_flag",
                lambda manifest: manifest.update(training_eligible=True),
                "manifest_boundary:training_eligible",
            ),
            (
                "production_flag",
                lambda manifest: manifest.update(production_enabled=True),
                "manifest_boundary:production_enabled",
            ),
            (
                "formal_flag",
                lambda manifest: manifest.update(formal_export=True),
                "manifest_boundary:formal_export",
            ),
            (
                "offline_flag",
                lambda manifest: manifest.update(offline_only=False),
                "manifest_not_offline_only",
            ),
            (
                "schema_version",
                lambda manifest: manifest.update(schema_version="other"),
                "manifest_schema_version",
            ),
            (
                "row_count",
                lambda manifest: manifest.update(row_count=manifest["row_count"] + 1),
                "row_count_mismatch",
            ),
            (
                "layer_counts",
                lambda manifest: manifest.update(
                    layer_counts={"L0": 0, "L1": 0, "L2": 0, "L3": 0}),
                "layer_counts_mismatch",
            ),
            (
                "groups",
                lambda manifest: manifest.update(groups={}),
                "manifest_groups_mismatch",
            ),
            (
                "file_digest",
                lambda manifest: manifest["files"].update({"nodes.jsonl": "0" * 64}),
                "nodes_jsonl_digest_mismatch",
            ),
            (
                "leak_status",
                lambda manifest: manifest["leak_check"].update({"status": "FAIL"}),
                "leak_check_failed",
            ),
            (
                "reconciliation",
                lambda manifest: manifest["reconciliation"].update({"ok": False}),
                "reconciliation_failed",
            ),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for index, (name, mutate, expected) in enumerate(manifest_cases):
                with self.subTest(case=name):
                    destination = Path(tmp) / f"m{index}"
                    shutil.copytree(self.export_dir, destination)
                    manifest_path = destination / "manifest.json"
                    manifest = parse(manifest_path.read_text(encoding="utf-8"))
                    mutate(manifest)
                    manifest_path.write_text(canonical(manifest) + "\n", encoding="utf-8")
                    consumer = node_export.NodeTrainingConsumer(destination)
                    self.assertFalse(consumer.validation["ok"], name)
                    self.assertTrue(
                        any(expected in error for error in consumer.validation["errors"]),
                        (name, consumer.validation["errors"]),
                    )
            duplicate_dir = Path(tmp) / "duplicate"
            shutil.copytree(self.export_dir, duplicate_dir)
            nodes_path = duplicate_dir / "nodes.jsonl"
            lines = nodes_path.read_text(encoding="utf-8").splitlines()
            positive_line = lines[0]
            duplicate_id = json.loads(positive_line)["export_id"]
            nodes_path.write_text("\n".join([positive_line, *lines]) + "\n",
                                  encoding="utf-8")
            duplicate = node_export.NodeTrainingConsumer(duplicate_dir)
            self.assertFalse(duplicate.validation["ok"])
            self.assertIn("duplicate_export_id", duplicate.validation["errors"])
            self.assertIn(duplicate_id, duplicate.validation["duplicate_export_ids"])
            self.assertEqual(duplicate.positive_examples(), [])
            leaked = node_export.NodeTrainingConsumer(
                self.export_dir, forbidden_tokens={"*": ["rd10:"]})
            self.assertFalse(leaked.validation["ok"])
            self.assertIn("leak_check_failed", leaked.validation["errors"])
            with self.assertRaises(ValueError):
                self.consumer.select_split("holdout")

    def test_22_diagnostic_export_rejects_duplicate_orphan_and_unknown_calls(self):
        cases = (
            ("unknown_task", [{"role": "L1"}], {"include_task": False},
             "unknown recursive diagnostic task"),
            ("duplicate_return", [{"role": "L1", "extra_returns": 1}], {},
             "duplicate role/1 return"),
            ("duplicate_decision", [{"role": "L1", "extra_decisions": 1}], {},
             "duplicate role/1 decision"),
            ("orphan_return", [{"role": "L1", "orphan_return": True}], {},
             "role/1 return has no invocation"),
            ("orphan_decision", [{"role": "L1", "orphan_decision": True}], {},
             "role/1 decision has no matching invocation"),
            ("decision_without_return", [{"role": "L1", "returned": False}], {},
             "role/1 decision has no matching return"),
            ("unknown_schema_version", [{"role": "L1", "schema": "minari.role/other"}], {},
             "unsupported source schema version"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for name, calls, options, expected in cases:
                with self.subTest(case=name):
                    root = Path(tmp) / name
                    _make_diagnostic_store(root, calls, **options)
                    destination = root / "out.jsonl"
                    with self.assertRaisesRegex(ValueError, expected):
                        node_export.export_recursive_diagnostics(
                            root, destination, run_id="run", task_id="task")
                    self.assertFalse(destination.exists())

    def test_23_diagnostic_export_records_incomplete_calls_without_rows(self):
        cases = (
            ("missing_return",
             [{"role": "L1", "returned": False, "decided": False}],
             "missing_return"),
            ("missing_decision", [{"role": "L1", "decided": False}],
             "missing_decision"),
            ("missing_role_round", [{"role": "L2", "round_item": False}],
             "missing_role_round"),
            ("missing_decomposition_receipt",
             [{"role": "L1", "validator_refs": []}],
             "missing_decomposition_receipt"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for name, calls, expected in cases:
                with self.subTest(case=name):
                    root = Path(tmp) / name
                    _make_diagnostic_store(root, calls)
                    destination = root / "out.jsonl"
                    result = node_export.export_recursive_diagnostics(
                        root, destination, run_id="run", task_id="task",
                        forbidden_tokens={"*": ["SECRET_MARK"]})
                    self.assertEqual(result["row_count"], 0)
                    self.assertEqual(
                        [item["reason"] for item in result["excluded_calls"]],
                        [expected],
                    )
                    self.assertTrue(destination.exists())
                    self.assertEqual(destination.read_text(encoding="utf-8"), "")
                    self.assertIs(result["training_eligible"], False)
                    self.assertIs(result["production_enabled"], False)
                    self.assertIs(result["formal_export"], False)
            root = Path(tmp) / "partial"
            _make_diagnostic_store(root, [
                {"role": "L1", "node_id": "good"},
                {"role": "L1", "node_id": "incomplete", "decided": False},
            ])
            destination = root / "out.jsonl"
            result = node_export.export_recursive_diagnostics(
                root, destination, run_id="run", task_id="task")
            self.assertEqual(result["calls"], 2)
            self.assertEqual(result["row_count"], 1)
            self.assertEqual(
                [item["reason"] for item in result["excluded_calls"]],
                ["missing_decision"],
            )
            rows = [
                parse(line)
                for line in destination.read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(len(rows), 1)
            self.assertEqual(node_export.validate_node_row(rows[0]), [])
            self.assertIn("offline_scripted_teacher",
                          rows[0]["outcome"]["quarantine_reasons"])
            self.assertIs(rows[0]["training_eligible"], False)
            self.assertEqual(node_export.consume_rows(rows)["positive_count"], 0)

    def test_24_diagnostic_export_fails_closed_on_leaks_private_data_and_existing_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            leak_root = Path(tmp) / "leak"
            _make_diagnostic_store(leak_root, [{
                "role": "L1",
                "request": {"visible": {"goal": "SECRET_MARK"}},
            }])
            leak_destination = leak_root / "out.jsonl"
            with self.assertRaisesRegex(ValueError, "leak scan"):
                node_export.export_recursive_diagnostics(
                    leak_root, leak_destination, run_id="run", task_id="task",
                    forbidden_tokens={"*": ["SECRET_MARK"]})
            self.assertFalse(leak_destination.exists())

            private_root = Path(tmp) / "private"
            _make_diagnostic_store(private_root, [{
                "role": "L2",
                "request": {"feedback": {
                    "ref": "a" * 64,
                    "independent_failure": {
                        "flowback_id": "fb-1",
                        "facts": {"observed": "6", "sealed": "SECRET_MARK"},
                    },
                }},
                "response": {"plan": [{"action": "SECRET_MARK"}]},
            }])
            private_destination = private_root / "out.jsonl"
            result = node_export.export_recursive_diagnostics(
                private_root, private_destination, run_id="run", task_id="task")
            self.assertEqual(result["row_count"], 0)
            self.assertEqual(
                [item["reason"] for item in result["excluded_calls"]],
                ["private_failure_evidence_in_response"],
            )
            self.assertEqual(private_destination.read_text(encoding="utf-8"), "")
            self.assertNotIn("SECRET_MARK",
                             private_destination.read_text(encoding="utf-8"))

            existing_root = Path(tmp) / "existing"
            _make_diagnostic_store(existing_root, [{"role": "L1"}])
            existing = existing_root / "out.jsonl"
            existing.write_text("old-result\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                node_export.export_recursive_diagnostics(
                    existing_root, existing, run_id="run", task_id="task")
            self.assertEqual(existing.read_text(encoding="utf-8"), "old-result\n")

    def test_25_abandoned_l0_request_exports_terminal_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "store"
            shutil.copytree(STORE_R5, store)
            db = sqlite3.connect(store / "index.sqlite")
            try:
                db.execute(
                    "CREATE TABLE l0_rec_abandonments ("
                    "request_id TEXT PRIMARY KEY, reason TEXT NOT NULL, created_at TEXT NOT NULL)")
                request_id = db.execute(
                    "SELECT request_id FROM l0_rec_requests WHERE run_id=?",
                    ("rd09-trial-20261230-r5",)).fetchone()[0]
                db.execute("INSERT INTO l0_rec_abandonments VALUES (?,?,?)",
                           (request_id, "no authorized source", "2027-01-01T00:00:00Z"))
                db.commit()
            finally:
                db.close()
            rows = node_export.build_rows([store])
            l0_rows = [row for row in rows if row["layer"] == "L0"]
            self.assertEqual(len(l0_rows), 1)
            row = l0_rows[0]
            self.assertEqual(row["outcome"]["business_status"], "ABANDONED")
            self.assertEqual(row["outcome"]["label"], "quarantine")
            self.assertIs(row["outcome"]["positive_candidate"], False)
            self.assertIn("fixed_template_control", row["outcome"]["quarantine_reasons"])
            self.assertEqual(row["provenance"]["abandoned_reason"], "no authorized source")
            self.assertNotIn("l0_not_woken", row["outcome"]["quarantine_reasons"])
            self.assertEqual(node_export.validate_node_row(row), [])
            expected = sum(1 for item in rows
                           if item["outcome"]["label"] == "positive_candidate")
            consumption = node_export.consume_rows(rows)
            self.assertEqual(consumption["positive_count"], expected)
            self.assertNotIn(row["export_id"],
                             {item["export_id"] for item in consumption["positive_rows"]})

class LineageExportInterfaceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def _registry(self, name="registry.sqlite"):
        registry = LineageRegistry(self.root / name)
        registry.register_source("lineage-source", language="Python",
                                 evidence_ref="lineage-source-evidence")
        registry.register_family("lineage-family", language="Python",
                                 evidence_ref="lineage-family-evidence")
        return registry

    def _row(self, registry, *, task_id="lineage-task", layer="L2", round_no=1,
             feedback_ref=None, positive=True):
        resolved = registry.resolve_group(run_id="lineage-run", root_task_id=task_id)
        basis = copy.deepcopy(resolved["group_basis"])
        if not basis.get("split") and resolved.get("history"):
            basis["split"] = resolved["history"][0]
        row_kind = "local_implementation" if layer == "L3" else "initial_judgment"
        validator_kind = node_export._SUPERVISION_CHECKS[layer]
        row = {
            "schema_version": node_export.SCHEMA_VERSION,
            "schema": node_export.GUARDED_ROLE_VIEW_SCHEMA,
            "export_id": node_export.export_id_for(
                run_id="lineage-run", layer=layer, root_task_id=task_id,
                node_id="node-1", invocation_key="inv-1", round_no=round_no, attempt_no=1),
            "run_id": "lineage-run", "source_store": "lineage-test-store",
            "root_task_id": task_id, "group_id": resolved["group_id"],
            "group_split": basis.get("split") or node_export.split_for_group(resolved["group_id"]),
            "group_basis": basis, "lineage_refs": resolved["lineage_refs"] or ["lineage-registry:test"],
            "layer": layer, "role": layer, "row_kind": row_kind,
            "node_id": "node-1", "work_item_id": "work-1",
            "round": round_no, "attempt": 1, "invocation_id": "inv-1",
            "call_id": "1", "feedback_ref": feedback_ref,
            "input_refs": ["input-ref"], "output_refs": ["output-ref"],
            "validator_refs": ["validator-ref"],
            "request_ref": "a" * 64, "response_ref": "b" * 64,
            "input": {"goal": "reviewed local contract"},
            "output": {"raw": {"bind": {"amount": 7}}},
            "validator": {"kind": validator_kind, "verdict": "PASS"},
            "provenance": {
                "source_kind": "autonomous_model", "candidate_id": "candidate:1",
                "decision": "bind", "view": "guarded_role_supervision",
            },
            "outcome": {
                "task_outcome": "PASS", "label": "positive_candidate",
                "positive_candidate": True, "business_status": "PASS",
                "node_closed": True, "validator_verdict": "PASS",
                "quarantine_reasons": [],
            },
            **node_export.BOUNDARY,
            "export_scope": node_export.ISOLATED_PREVIEW, "review_only": True,
            "origin_class": "autonomous_model",
            "source_inheritance": {
                "status": "verified", "formal_training_allowed": False,
                "positive_supervision_allowed": True, "training_prohibited": False,
            },
            "supervision": {"eligible": True, "target": "output.raw"},
            "loss_policy": node_export._preview_loss_policy(),
        }
        if not positive:
            row["provenance"]["source_kind"] = "offline_scripted"
            row["origin_class"] = "scripted_or_mock"
            row["source_inheritance"] = {
                "status": "verified", "formal_training_allowed": False,
                "positive_supervision_allowed": False, "training_prohibited": True,
            }
            row["outcome"].update(label="quarantine", positive_candidate=False,
                                  quarantine_reasons=["scripted_or_mock"])
            row["supervision"] = {"eligible": False}
        row["row_digest"] = node_export._role_row_digest(row)
        return row

    def test_lineage_registry_cross_root_grouping_conflicts_and_readback(self):
        registry = self._registry()
        first = registry.register_task(
            "lineage-root-a", run_id="run-a", source_ref="lineage-source",
            family_ref="lineage-family", language="Python", evidence_ref="evidence-a",
        )
        second = registry.register_task(
            "lineage-root-b", run_id="run-b", source_ref="lineage-source",
            family_ref="lineage-family", language="Chinese", evidence_ref="evidence-b",
        )
        self.assertEqual(first["group_id"], second["group_id"])
        self.assertEqual(node_export.group_id_for(
            "lineage-root-a", source_ref="lineage-source",
            family_ref="lineage-family", language="Python"),
            node_export.group_id_for(
                "lineage-root-b", source_ref="lineage-source",
                family_ref="lineage-family", language="Chinese"))
        resolved = registry.resolve_group(root_task_id="lineage-root-a")
        self.assertTrue(resolved["basis_complete"])
        self.assertEqual(resolved["group_basis"]["languages"], ["Chinese", "Python"])
        usage = registry.record_usage(component_ref=first["component_id"], split="train",
                                      evidence_ref="usage-train")
        self.assertEqual(usage["history"], ["train"])
        with self.assertRaises(LineageConflictError) as caught:
            registry.record_usage(component_ref=second["component_id"], split="test",
                                  evidence_ref="usage-test")
        self.assertEqual(caught.exception.reason_code, "lineage_split_conflict")
        # Cross-split component merge is isolated.
        registry.register_source("lineage-source-b", evidence_ref="evidence-sb")
        registry.register_family("lineage-family-b", evidence_ref="evidence-fb")
        other = registry.register_task(
            "lineage-root-c", run_id="run-c", source_ref="lineage-source-b",
            family_ref="lineage-family-b", evidence_ref="evidence-c",
        )
        registry.record_usage(component_ref=other["component_id"], split="test",
                              evidence_ref="usage-test-b")
        with self.assertRaises(LineageConflictError):
            registry.register_task(
                "lineage-root-merge", run_id="run-merge", source_ref="lineage-source",
                family_ref="lineage-family-b", evidence_ref="evidence-merge",
            )
        readback = registry.readback()
        self.assertTrue(readback["ok"])
        self.assertEqual(len(readback["conflicts"]), 2)
        self.assertEqual(readback["event_count"], 11)
        # Missing usage history remains unverified for a trusted consumer index.
        registry.register_source("lineage-source-c", evidence_ref="evidence-sc")
        registry.register_family("lineage-family-c", evidence_ref="evidence-fc")
        nohist = registry.register_task(
            "lineage-root-nohist", run_id="run-nohist",
            source_ref="lineage-source-c", family_ref="lineage-family-c",
            evidence_ref="evidence-nohist",
        )
        index = registry.trusted_index()
        errors = index.row_errors([{
            "export_id": "nohist-row", "root_task_id": "lineage-root-nohist",
            "group_id": nohist["group_id"], "group_split": "train",
        }])
        self.assertEqual(errors, {"nohist-row": "lineage_history_unverified"})
        self.assertEqual(index.group_id_by_task["lineage-root-a"],
                         index.group_id_by_task["lineage-root-b"])
        # Raw DB tampering fails the guarded readback.
        tampered = self.root / "tampered.sqlite"
        shutil.copy2(registry.path, tampered)
        db = sqlite3.connect(tampered)
        try:
            db.execute("UPDATE tasks SET evidence_ref='tampered' WHERE root_task_id='lineage-root-a'")
            db.commit()
        finally:
            db.close()
        with self.assertRaisesRegex(LineageRegistryError, "integrity_error"):
            LineageRegistry(tampered, create=False).readback()

    def test_guarded_role_view_consumer_gates_and_row_digest(self):
        registry = self._registry()
        receipt = registry.register_task(
            "lineage-task", run_id="lineage-run", source_ref="lineage-source",
            family_ref="lineage-family", evidence_ref="task-evidence",
        )
        registry.record_usage(component_ref=receipt["component_id"], split="train",
                              evidence_ref="usage-evidence")
        row = self._row(registry)
        self.assertEqual(node_export.validate_node_row(row), [])
        lineage = registry.trusted_index()
        preview = node_export.consume_rows(
            [row], scope=node_export.ISOLATED_PREVIEW,
            reviewed_digests=[digest(row)], lineage=lineage,
        )
        self.assertEqual(preview["positive_count"], 1)
        self.assertEqual(preview["training_positive_count"], 0)
        wrong = node_export.consume_rows(
            [row], scope=node_export.ISOLATED_PREVIEW,
            reviewed_digests=["0" * 64], lineage=lineage,
        )
        self.assertEqual(wrong["positive_count"], 0)
        self.assertIn("preview_review_not_authorized", wrong["excluded_reason_counts"])
        formal = node_export.consume_rows(
            [row], scope=node_export.FORMAL_TRAINING,
            reviewed_digests=[digest(row)], lineage=lineage,
        )
        self.assertEqual(formal["positive_count"], 0)
        for reason in ("FORMAL_TRAINING_NOT_ADMITTED", "review_only_forbidden",
                       "training_ineligible"):
            self.assertIn(reason, formal["excluded_reason_counts"])
        missing = node_export.consume_rows(
            [row], scope=node_export.ISOLATED_PREVIEW,
            reviewed_digests=[digest(row)],
        )
        self.assertEqual(missing["positive_count"], 0)
        self.assertIn("lineage_history_unverified", missing["excluded_reason_counts"])
        tampered = copy.deepcopy(row)
        tampered["outcome"].update(label="negative_local_failure", positive_candidate=False,
                                   validator_verdict="FAIL")
        self.assertIn("row_digest_mismatch", node_export.validate_node_row(tampered))
        self.assertEqual(node_export.consume_rows(
            [tampered], scope=node_export.ISOLATED_PREVIEW,
            reviewed_digests=[digest(tampered)], lineage=lineage,
        )["positive_count"], 0)
        duplicate = node_export.consume_rows(
            [row, row], scope=node_export.ISOLATED_PREVIEW,
            reviewed_digests=[digest(row)], lineage=lineage,
        )
        self.assertEqual(duplicate["positive_count"], 0)
        self.assertIn("duplicate_export_id", duplicate["excluded_reason_counts"])
        audit = {"schema": node_export.GUARDED_ROW_SCHEMA, "export_id": row["export_id"]}
        self.assertEqual(node_export.validate_node_row(audit),
                         ["guarded_audit_not_training_row"])
        audit_consumed = node_export.consume_rows(
            [audit], scope=node_export.ISOLATED_PREVIEW,
            reviewed_digests=[digest(audit)], lineage=lineage,
        )
        self.assertEqual(audit_consumed["positive_count"], 0)
        self.assertIn("guarded_audit_not_training_row",
                      audit_consumed["excluded_reason_counts"])
        renamed = copy.deepcopy(audit)
        renamed["schema"] = node_export.GUARDED_ROLE_VIEW_SCHEMA
        self.assertTrue(node_export.validate_node_row(renamed))
        self.assertEqual(node_export.consume_rows(
            [renamed], scope=node_export.ISOLATED_PREVIEW,
            reviewed_digests=[digest(renamed)], lineage=lineage,
        )["positive_count"], 0)
        with self.assertRaisesRegex(PermissionError, "FORMAL_TRAINING_NOT_ADMITTED"):
            node_export.export_guarded_role_supervision(
                self.root, self.root / "unused",
                run_id="lineage-run", task_id="lineage-task",
                export_scope=node_export.FORMAL_TRAINING,
            )
