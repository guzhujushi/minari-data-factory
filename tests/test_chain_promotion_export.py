"""Promotion, lineage indexing and generic M3 export admission tests."""
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from behavior_proto.primitive import CATALOG
from data_factory.common.schema import digest, parse, validate
from data_factory.common.storage import Store
from data_factory.contamination import ExclusionTable
from data_factory.dataset_export import export, groups, lineage_index
from data_factory.primitive_ingest import (
    HumanReviewer,
    TrustedProgram,
    ingest,
    primitive_status,
    promote,
)
from data_factory.reverse_translate import analyze_slices
from data_factory.runner import M3Runner, ScriptedTeacher
from data_factory.training_admission import (
    D2Admission,
    M3Admission,
    admit_view,
    build_view_source_index,
    make_admission,
)
from tests.test_m3_runner import (
    SOURCE,
    TOP_CANDIDATE,
    FixtureOracle,
    FixtureVerifier,
    action,
    make_task,
)


VERSIONS = {key: "fixture-1" for key in
            ("profile", "validator", "catalog", "provider", "prompt", "schema", "scorer")}


def task_record(identifier, *, lineage=("fixture/repo",), clone_hashes=("clone-a",),
                family="fixture-family", task_id="fixture-task", trajectory_id=None,
                mode="mock"):
    return {
        "schema_version": "df-0.1", "record_id": identifier, "job_id": "fixture",
        "task_id": task_id, "source_refs": [], "lineage": list(lineage),
        "task_family": family, "clone_hashes": list(clone_hashes), "mode": mode,
        "versions": VERSIONS, "created_at": "2026-11-28T00:00:00Z",
        "input_ref": "fixture-input", "output_ref": "fixture-output",
        "quality": {"structural": "PASS", "semantic": "NOT_RUN", "review": "pending",
                    "license": "UNKNOWN", "contamination": "UNKNOWN", "sensitive": False},
        "usage": {"calls": 0, "tokens": None, "seconds": 0, "money": None},
        "task_type": "reasoning_action", "trajectory_id": trajectory_id or "trajectory-" + identifier,
        "step": 0, "prompt": [{"role": "user", "content": "fixture input"}],
        "completion": [{"role": "assistant", "content": "{}"}], "terminal": "UNKNOWN",
        "label_scope": "mock_contract", "error_category": None,
    }


class RealModeFixtureTeacher(ScriptedTeacher):
    """Local real-mode-shaped fixture; this never contacts a teacher endpoint."""

    name = "local-real-mode-fixture"
    mode = "real"


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "store")

    def proposal(self):
        return {
            "candidate_ref": "fixture/local-int-increment",
            "operation": "reuse", "target_ref": "int.increment",
            "semantic_record": copy.deepcopy(CATALOG["int.increment"]),
            "provider_proposal": None, "optional_body_ref": None,
            "source_refs": [], "assumptions": [], "obligations": [], "unknowns": [],
            "rationale": "Reuse the existing seeded Primitive",
        }

    def artifact(self, payload):
        return self.store.artifact(payload)

    def verified_evidence(self, candidate_id):
        table = ExclusionTable.load()
        return [
            self.artifact({"kind": "test", "candidate_id": candidate_id,
                           "status": "PASS", "independent": True,
                           "command": "local fixture unit tests"}),
            self.artifact({"kind": "license", "candidate_id": candidate_id,
                           "status": "allowed", "source": "local fixture"}),
            self.artifact({"kind": "contamination", "candidate_id": candidate_id,
                           "status": "clean", "matches": [],
                           "exclusion_table_sha256": table.sha256}),
        ]


class ContaminationTests(StoreCase):
    def test_frozen_exclusion_table_parses_and_matches_only_structured_names(self):
        table = ExclusionTable.load()

        self.assertEqual(table.names, tuple(sorted(table.names)))
        self.assertIn("requests", table.names)
        self.assertIn("codereval", table.names)
        self.assertIn("livecodebench", table.names)
        self.assertEqual(table.matches(["https://github.com/psf/requests"]), ["requests"])
        self.assertIn("3c7baaa05ab4aa49cc819ce3a819d260de19c157", table.commits)
        self.assertEqual(table.matches(["3c7baaa05ab4aa49cc819ce3a819d260de19c157"]),
                         ["3c7baaa05ab4aa49cc819ce3a819d260de19c157"])
        self.assertEqual(table.matches(["fixture/repo"]), [])
        self.assertRegex(table.sha256, r"^[0-9a-f]{64}$")
        self.assertEqual(table.evidence()["sha256"], table.sha256)

    def test_excluded_proposal_is_quarantined_and_never_stored_as_primitive(self):
        proposal = self.proposal()
        proposal["candidate_ref"] = "https://github.com/psf/requests@fixture-commit"

        result = ingest(proposal, self.store)

        self.assertEqual(result["state"], "Excluded")
        self.assertFalse(result["stored"])
        self.assertEqual(result["excluded"], ["requests"])
        self.assertEqual(self.store.records("primitives"), [])
        by_commit = self.proposal()
        by_commit["source_refs"] = [{
            "repo": "fixture/repo", "commit": "3c7baaa05ab4aa49cc819ce3a819d260de19c157",
            "path": "fixture.py", "sha256": "0" * 64, "line": 0, "end_line": 1,
        }]

        commit_result = ingest(by_commit, self.store)

        self.assertEqual(commit_result["state"], "Excluded")
        self.assertEqual(commit_result["excluded"], ["3c7baaa05ab4aa49cc819ce3a819d260de19c157"])
        self.assertEqual(self.store.records("primitives"), [])
        self.assertEqual(len(self.store.records("quarantine")), 2)

    def test_model_cannot_submit_a_promoted_state(self):
        proposal = self.proposal()
        proposal["state"] = "Verified"

        with self.assertRaises(ValueError):
            ingest(proposal, self.store)


class PrimitivePromotionTests(StoreCase):
    def candidate(self):
        return ingest(self.proposal(), self.store)["candidate_id"]

    def test_candidate_verified_reusable_history_is_complete_and_queryable(self):
        candidate_id = self.candidate()
        first = promote(
            self.store, candidate_id, "Verified",
            authority=TrustedProgram("local-test-runner"),
            evidence=self.verified_evidence(candidate_id),
            reason="Independent fixture tests, license and exclusion checks passed",
            at="2026-11-28T01:00:00+00:00",
        )
        reuse = self.artifact({"kind": "reuse", "candidate_id": candidate_id,
                               "status": "PASS", "independent": True,
                               "uses": ["fixture-a", "fixture-b"]})
        second = promote(
            self.store, candidate_id, "Reusable",
            authority=HumanReviewer("local-operator"),
            evidence=[reuse],
            reason="Two independent local consumers reused the Primitive",
            at="2026-11-28T02:00:00+00:00",
        )
        status = primitive_status(self.store, candidate_id)

        self.assertEqual(first["sequence"], 0)
        self.assertEqual(second["sequence"], 1)
        self.assertEqual(second["previous_promotion_sha256"], first["promotion_id"])
        self.assertEqual(status["state"], "Reusable")
        self.assertEqual([row["authority"] for row in status["history"]], [
            {"kind": "trusted-program", "id": "local-test-runner"},
            {"kind": "human-reviewer", "id": "local-operator"},
        ])
        self.assertEqual([row["created_at"] for row in status["history"]],
                         ["2026-11-28T01:00:00+00:00", "2026-11-28T02:00:00+00:00"])
        self.assertEqual([row["reason"] for row in status["history"]], [
            "Independent fixture tests, license and exclusion checks passed",
            "Two independent local consumers reused the Primitive",
        ])
        self.assertEqual([item["payload"]["kind"] for item in status["history"][0]["evidence"]],
                         ["test", "license", "contamination"])
        self.assertEqual(status["history"][1]["evidence"][0]["payload"]["uses"],
                         ["fixture-a", "fixture-b"])
        self.assertEqual(len(self.store.records("primitive_promotions")), 2)
        with self.assertRaises(ValueError):
            promote(self.store, candidate_id, "Reusable", authority=HumanReviewer("again"),
                    evidence=[reuse], reason="duplicate")
        self.assertEqual(len(self.store.records("primitive_promotions")), 2)

    def test_promotion_requires_trusted_authority_and_bound_evidence(self):
        candidate_id = self.candidate()
        with self.assertRaises(TypeError):
            promote(self.store, candidate_id, "Verified", authority={"kind": "human-reviewer"},
                    evidence=self.verified_evidence(candidate_id), reason="forged")

        test_only = self.artifact({"kind": "test", "candidate_id": candidate_id,
                                   "status": "PASS", "independent": True})
        with self.assertRaisesRegex(ValueError, "license"):
            promote(self.store, candidate_id, "Verified", authority=TrustedProgram("tests"),
                    evidence=[test_only], reason="incomplete")

        bad_license = self.artifact({"kind": "license", "candidate_id": "another-candidate",
                                     "status": "allowed"})
        contamination = self.artifact({"kind": "contamination", "candidate_id": candidate_id,
                                       "status": "clean", "matches": [],
                                       "exclusion_table_sha256": ExclusionTable.load().sha256})
        with self.assertRaisesRegex(ValueError, "license"):
            promote(self.store, candidate_id, "Verified", authority=TrustedProgram("tests"),
                    evidence=[test_only, bad_license, contamination], reason="wrong license owner")
        self.assertEqual(self.store.records("primitive_promotions"), [])

    def test_reusable_cannot_skip_verified(self):
        candidate_id = self.candidate()
        reuse = self.artifact({"kind": "reuse", "candidate_id": candidate_id,
                               "status": "PASS", "independent": True})

        with self.assertRaisesRegex(ValueError, "Candidate to Reusable"):
            promote(self.store, candidate_id, "Reusable", authority=HumanReviewer("operator"),
                    evidence=[reuse], reason="skip state")


class LineageIndexTests(StoreCase):
    def test_index_groups_repo_alias_and_clone_connectivity(self):
        one = task_record("one", lineage=["https://github.com/Example/Repo.git"],
                          clone_hashes=["clone-a"], family="family-a")
        two = task_record("two", lineage=["https://github.com/example/repo"],
                          clone_hashes=["clone-b"], family="family-b")
        linked = task_record("linked", lineage=["other/repo"], clone_hashes=["clone-b"],
                             family="family-c")

        index = lineage_index([one, two, linked])

        self.assertEqual(groups([one, two, linked])[one["record_id"]],
                         groups([one, two, linked])[linked["record_id"]])
        self.assertEqual(index["records"]["one"]["group"], index["records"]["linked"]["group"])
        group = index["groups"][index["records"]["one"]["group"]]
        self.assertEqual(group["record_ids"], ["linked", "one", "two"])
        self.assertIn("https://github.com/example/repo", group["lineages"])
        self.assertEqual(group["clone_hashes"], ["clone-a", "clone-b"])
        claimed = index["sha256"]
        unhashed = {key: value for key, value in index.items() if key != "sha256"}
        self.assertEqual(claimed, digest(unhashed))

    def test_lineage_index_rejects_conflicting_duplicate_ids(self):
        record = task_record("duplicate")
        with self.assertRaises(ValueError):
            lineage_index([record, copy.deepcopy(record)])


class M3ExportTests(StoreCase):
    def runner(self, *, task=None, teacher=None, resume="m3-export-fixture"):
        return M3Runner(
            self.store, task or make_task(), "rev-1",
            teacher or RealModeFixtureTeacher([
                action("REQUIRE", query=TOP_CANDIDATE), action("VERIFY"), action("CLOSE")]),
            slicing=analyze_slices(SOURCE, "fixture.py"), oracle=FixtureOracle(),
            verifier=FixtureVerifier(), resume=resume,
        )

    def review_policy(self, records):
        return {
            "version": "m3-admission-0.1",
            "reviews": {
                digest(record): {
                    "reviewer": "local-fixture-operator", "decision": "approved",
                    "license": "allowed", "contamination": "clean",
                    "license_evidence": "local fixture only",
                    "contamination_evidence": "checked against EXCLUSION_v0.1.md",
                    "reviewed_at": "2026-11-28T03:00:00+00:00",
                }
                for record in records
            },
        }

    def exported(self, records, name, policy=None, *, debug=False):
        admission = M3Admission(self.store, policy) if policy is not None else None
        return export(records, self.root / name, debug=debug,
                      current_versions=records[0]["versions"], admission=admission)

    def test_mock_trace_is_rejected_even_when_reviewed(self):
        run = M3Runner(
            self.store, make_task(), "rev-1", ScriptedTeacher([
                action("REQUIRE", query=TOP_CANDIDATE), action("VERIFY"), action("CLOSE")]),
            slicing=analyze_slices(SOURCE, "fixture.py"), oracle=FixtureOracle(),
            verifier=FixtureVerifier(), resume="m3-mock-rejected",
        ).run()
        record = run["records"][0]["reasoning_action"]

        self.assertFalse(run["training_eligible"])
        manifest = self.exported([record], "mock-rejected", self.review_policy([record]))

        self.assertEqual(manifest["rows"], 0)
        self.assertEqual(manifest["filters"], {"mock_or_fixture": 1})

    def test_real_mode_fixture_with_review_and_replay_is_admitted(self):
        run = self.runner().run()
        record = run["records"][-1]["reasoning_action"]
        self.assertEqual(run["mode"], "real")
        self.assertEqual(run["terminal"], "PASS")
        self.assertEqual(record["terminal"], "PASS")

        manifest = self.exported([record], "real-admitted", self.review_policy([record]))

        self.assertEqual(manifest["rows"], 1)
        self.assertEqual(manifest["filters"], {})
        rows = [parse(line) for path in (self.root / "real-admitted").glob("*.jsonl")
                for line in path.read_text().splitlines()]
        self.assertEqual(len(rows), 1)
        metadata = parse(rows[0]["metadata_json"])
        self.assertEqual(metadata["runtime_evidence"]["record_sha256"], digest(record))
        self.assertEqual(metadata["runtime_evidence"]["formal_admission"],
                         "trusted-operator-review-and-replay")
        self.assertEqual(metadata["runtime_evidence"]["runner_training_eligible"], False)
        index = parse((self.root / "real-admitted" / "lineage_index.json").read_text())
        claimed = index.pop("sha256")
        self.assertEqual(claimed, digest(index))
        self.assertEqual(index["records"][record["record_id"]]["group"],
                         manifest["group_mapping"].popitem()[0])

    def test_formal_export_remains_closed_without_admission(self):
        run = self.runner().run()
        record = run["records"][0]["reasoning_action"]

        manifest = export([record], self.root / "closed", current_versions=record["versions"])

        self.assertEqual(manifest["rows"], 0)
        self.assertEqual(manifest["filters"], {"exclusions_unverified": 1})

    def test_exclusion_table_blocks_the_connected_group(self):
        task = make_task(
            repo="https://github.com/psf/requests",
            source_refs=[{"repo": "https://github.com/psf/requests", "commit": "a" * 40,
                          "path": "requests/api.py", "sha256": "c" * 64,
                          "line": 1, "end_line": 12}],
            task_family="requests-excluded-family",
        )
        run = self.runner(task=task, resume="m3-excluded").run()
        record = run["records"][0]["reasoning_action"]
        related = copy.deepcopy(record)
        related.update(record_id="related-safe", lineage=["fixture/safe"],
                       task_family="safe-family", task_id="safe-task")

        manifest = self.exported([record, related], "excluded-group",
                                 self.review_policy([record, related]))

        self.assertEqual(manifest["rows"], 0)
        self.assertEqual(manifest["filters"], {"evaluation_lineage": 2})

    def test_debug_export_is_separate_from_formal_contamination_admission(self):
        record = task_record("debug-mock")
        manifest = self.exported([record], "debug", debug=True)

        self.assertEqual(manifest["mode"], "debug")
        self.assertEqual(manifest["rows"], 1)
        self.assertEqual(manifest["filters"], {})

    def test_local_drill_candidate_promotion_and_export_decisions(self):
        candidate = ingest(self.proposal(), self.store)
        candidate_id = candidate["candidate_id"]
        self.assertEqual(candidate["state"], "Candidate")

        verified = promote(
            self.store, candidate_id, "Verified",
            authority=TrustedProgram("local-drill-tests"),
            evidence=self.verified_evidence(candidate_id),
            reason="local fixture tests, license, and exclusion checks passed",
            at="2026-11-28T04:00:00+00:00",
        )
        reuse = self.artifact({"kind": "reuse", "candidate_id": candidate_id,
                               "status": "PASS", "independent": True,
                               "uses": ["local-drill-consumer"]})
        reusable = promote(
            self.store, candidate_id, "Reusable",
            authority=HumanReviewer("local-drill-operator"),
            evidence=[reuse],
            reason="local fixture reuse evidence passed",
            at="2026-11-28T04:01:00+00:00",
        )
        status = primitive_status(self.store, candidate_id)
        self.assertEqual((verified["to_state"], reusable["to_state"], status["state"]),
                         ("Verified", "Reusable", "Reusable"))

        mock_run = M3Runner(
            self.store, make_task(), "rev-1",
            ScriptedTeacher([action("REQUIRE", query=TOP_CANDIDATE), action("VERIFY"),
                             action("CLOSE")]),
            slicing=analyze_slices(SOURCE, "fixture.py"), oracle=FixtureOracle(),
            verifier=FixtureVerifier(), resume="m3-local-drill-mock",
        ).run()
        mock_record = mock_run["records"][-1]["reasoning_action"]
        self.assertEqual(mock_record["terminal"], "PASS")
        self.assertFalse(mock_run["training_eligible"])
        rejected = self.exported([mock_record], "local-drill-mock-rejected",
                                 self.review_policy([mock_record]))
        self.assertEqual(rejected["filters"], {"mock_or_fixture": 1})

        real_run = self.runner(resume="m3-local-drill-real").run()
        real_record = real_run["records"][-1]["reasoning_action"]
        admitted = self.exported([real_record], "local-drill-real-admitted",
                                 self.review_policy([real_record]))
        self.assertEqual(admitted["rows"], 1)
        self.assertEqual(admitted["filters"], {})
        self.assertIn("runtime_evidence", parse(next((self.root / "local-drill-real-admitted")
                                                      .glob("*.jsonl")).read_text().strip())
                      .get("metadata_json", "{}"))

    def test_admission_factory_preserves_default_d2_and_detects_m3(self):
        d2_policy = {"exclusions": {"version": "v0.1",
                                    "reviewed": {"lineages": [], "clones": [], "task_families": []},
                                    "excluded": {"lineages": [], "clones": [], "task_families": []}},
                     "reviews": {}}
        self.assertIsInstance(make_admission(self.store, d2_policy), D2Admission)
        self.assertIsInstance(make_admission(self.store, {"version": "m3-admission-0.1",
                                                          "reviews": {}}), M3Admission)
        with self.assertRaises(ValueError):
            make_admission(self.store, d2_policy, kind="unknown")

    def test_d2_export_lane_does_not_gain_the_m3_lineage_artifact(self):
        record = task_record("d2-shape", mode="real")
        policy = {"exclusions": {"version": "v0.1",
                                 "reviewed": {"lineages": record["lineage"],
                                              "clones": record["clone_hashes"],
                                              "task_families": [record["task_family"]]},
                                 "excluded": {"lineages": [], "clones": [], "task_families": []}},
                  "reviews": {digest(record): {"reviewer": "fixture-operator", "decision": "approved",
                                               "license": "allowed", "license_evidence": "fixture"}}}
        admission = D2Admission(self.store, policy)

        export([record], self.root / "d2-debug", debug=True, current_versions=VERSIONS,
               admission=admission)

        self.assertFalse((self.root / "d2-debug" / "lineage_index.json").exists())


class ViewLineageGateTests(StoreCase):
    """Work-order F: trusted view/source index blocks experiments and derivatives."""

    VIEW_VERSIONS = {
        "mode": "lw/0.1", "profile": "python-3.12:r3",
        "template": "a" * 64, "policy": "b" * 64,
        "catalog": "c" * 64, "code": "d" * 64,
    }

    def runner(self, *, task=None, teacher=None, resume="view-gate-fixture"):
        return M3Runner(
            self.store, task or make_task(), "rev-1",
            teacher or RealModeFixtureTeacher([
                action("REQUIRE", query=TOP_CANDIDATE), action("VERIFY"), action("CLOSE")]),
            slicing=analyze_slices(SOURCE, "fixture.py"), oracle=FixtureOracle(),
            verifier=FixtureVerifier(), resume=resume,
        )

    def review_policy(self, records):
        return {
            "version": "m3-admission-0.1",
            "reviews": {
                digest(record): {
                    "reviewer": "local-fixture-operator", "decision": "approved",
                    "license": "allowed", "contamination": "clean",
                    "license_evidence": "local fixture only",
                    "contamination_evidence": "checked against EXCLUSION_v0.1.md",
                    "reviewed_at": "2026-11-28T03:00:00+00:00",
                }
                for record in records
            },
        }

    def entry(self, record, **overrides):
        row = {
            "record_id": record["record_id"],
            "purpose": "formal_training",
            "training_eligible": False,
            "parent": None,
            "arm": "formal",
            "license": "allowed",
            "contamination": "clean",
            "lineage": list(record["lineage"]),
            "clone_hashes": list(record["clone_hashes"]),
            "task_family": record["task_family"],
            "task_id": record["task_id"],
            "trajectory_id": record["trajectory_id"],
            "versions": copy.deepcopy(self.VIEW_VERSIONS),
        }
        row.update(overrides)
        return row

    def real_record(self):
        run = self.runner().run()
        record = run["records"][-1]["reasoning_action"]
        self.assertEqual(run["terminal"], "PASS")
        return record

    def test_cross_arm_same_group_is_rejected_even_with_m3_admission(self):
        record = self.real_record()
        formal = self.entry(record)
        probe = self.entry(
            record,
            record_id="probe-same-group",
            purpose="cross_language_probe",
            arm="cross_language_probe",
            lineage=list(record["lineage"]),
            clone_hashes=list(record["clone_hashes"]),
            task_family=record["task_family"],
            task_id="probe-task",
            trajectory_id="probe-trajectory",
        )
        manifest = build_view_source_index([formal, probe])
        self.assertIn("cross_arm_same_group", admit_view(record, manifest))

        policy = self.review_policy([record])
        result = export([record], self.root / "cross-arm-blocked",
                        current_versions=record["versions"],
                        admission=M3Admission(self.store, policy),
                        source_index=manifest)
        self.assertEqual(result["rows"], 0)
        self.assertIn("cross_arm_same_group", result["filters"])

    def test_missing_license_forged_eligible_replay_lost_parent_and_contamination(self):
        cases = [
            ("missing-license", {"license": None}, "missing_license"),
            ("forged-eligible", {"training_eligible": True}, "forged_training_eligible"),
            ("replay", {"replay": True}, "replay_not_admitted"),
            ("lost-parent", {"_drop_parent": True}, "missing_parent"),
            ("contamination", {"contamination": "excluded"}, "contamination_excluded"),
            ("probe", {"purpose": "cross_language_probe"}, "cross_language_probe_excluded"),
        ]
        for index, (name, overrides, expected) in enumerate(cases):
            with self.subTest(case=name):
                record = task_record(name, lineage=["fixture/" + name],
                                     clone_hashes=["clone-" + name],
                                     family="family-" + name, task_id="task-" + name,
                                     trajectory_id="traj-" + name)
                values = dict(overrides)
                drop_parent = values.pop("_drop_parent", False)
                entry = self.entry(record, **values)
                if entry.get("license") is None:
                    entry.pop("license", None)
                if drop_parent:
                    entry.pop("parent", None)
                manifest = build_view_source_index([entry])
                result = export([record], self.root / ("empty-admission-" + str(index)),
                                current_versions=VERSIONS, exclusions_verified=True,
                                source_index=manifest)
                self.assertEqual(result["rows"], 0, (name, result["filters"]))
                self.assertIn(expected, result["filters"], (name, result["filters"]))

    def test_missing_source_index_and_view_marker_are_rejected(self):
        normal = task_record("normal-legacy")
        missing = export([normal], self.root / "required-view-index",
                         current_versions=VERSIONS, exclusions_verified=True,
                         require_source_index=True)
        self.assertEqual(missing["rows"], 0)
        self.assertIn("missing_source_index", missing["filters"])

        marked = task_record("view-derived", lineage=["cross_language_probe/repo"])
        without_index = export([marked], self.root / "view-without-index",
                               current_versions=VERSIONS, exclusions_verified=True)
        self.assertEqual(without_index["rows"], 0)
        self.assertIn("missing_source_index", without_index["filters"])

        empty_index = export([normal], self.root / "empty-view-index",
                             current_versions=VERSIONS, exclusions_verified=True,
                             source_index={})
        self.assertEqual(empty_index["rows"], 0)
        self.assertIn("missing_source_index", empty_index["filters"])

    def test_cross_language_probe_cannot_bypass_m3_admission(self):
        record = self.real_record()
        probe = self.entry(record, purpose="cross_language_probe",
                           arm="cross_language_probe")
        manifest = build_view_source_index([probe])
        policy = self.review_policy([record])
        result = export([record], self.root / "probe-bypass",
                        current_versions=record["versions"],
                        admission=M3Admission(self.store, policy),
                        source_index=manifest)
        self.assertEqual(result["rows"], 0)
        self.assertIn("cross_language_probe_excluded", result["filters"])

    def test_debug_export_has_separate_manifest_and_never_training(self):
        record = task_record("debug-probe", lineage=["cross_language_probe/repo"])
        probe = self.entry(record, purpose="cross_language_probe",
                           lineage=["cross_language_probe/repo"])
        manifest = build_view_source_index([probe])
        formal = export([record], self.root / "formal-debug-closed",
                        current_versions=VERSIONS, exclusions_verified=True,
                        source_index=manifest)
        self.assertEqual(formal["rows"], 0)
        self.assertEqual(formal["mode"], "training")
        debug = export([record], self.root / "debug-separate", debug=True,
                       current_versions=VERSIONS, source_index=manifest)
        self.assertEqual(debug["mode"], "debug")
        self.assertEqual(debug["rows"], 1)
        self.assertNotEqual(formal["mode"], debug["mode"])


if __name__ == "__main__":
    unittest.main()
