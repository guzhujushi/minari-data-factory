"""Work-order F: view-lineage trace records and trusted export gating."""
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_factory.common.schema import SchemaError, digest
from data_factory.common.storage import Store
from data_factory.dataset_export import export
from data_factory.layered_harness import LayeredTrajectory
from data_factory.trace_capture import (
    VIEW_RECORD_KIND,
    VIEW_REQUIRED_FIELDS,
    record_view,
    view_record_digest,
)
from data_factory.training_admission import admit_view, build_view_source_index


VERSIONS = {
    "mode": "lw/0.1",
    "profile": "python-3.12:r3",
    "template": "a" * 64,
    "policy": "b" * 64,
    "catalog": "c" * 64,
    "code": "d" * 64,
}

TASK_VERSIONS = {key: "fixture-1" for key in
                 ("profile", "validator", "catalog", "provider", "prompt", "schema", "scorer")}


def view_row(**overrides):
    row = {
        "run": "run-1",
        "node": "node-1",
        "origin": "node-1",
        "parent": None,
        "arm": "formal",
        "invocation": "inv-1",
        "projection_ref": None,
        "raw_ref": None,
        "expanded_ref": None,
        "event_ref": None,
        "check_refs": [],
        "source_refs": [],
        "versions": copy.deepcopy(VERSIONS),
        "purpose": "formal_training",
        "training_eligible": False,
        "license": "allowed",
        "contamination": "clean",
        "lineage": ["fixture/repo"],
        "clone_hashes": ["clone-a"],
        "task_family": "fixture-family",
        "task_id": "fixture-task",
        "trajectory_id": "fixture-trajectory",
    }
    row.update(overrides)
    return row


def task_record(record_id, *, lineage=("fixture/repo",), clone_hashes=("clone-a",),
                family="fixture-family", task_id="fixture-task", trajectory_id=None,
                mode="real", quality=None, versions=None):
    return {
        "schema_version": "df-0.1", "record_id": record_id, "job_id": "fixture",
        "task_id": task_id, "source_refs": [], "lineage": list(lineage),
        "task_family": family, "clone_hashes": list(clone_hashes), "mode": mode,
        "versions": copy.deepcopy(versions or TASK_VERSIONS),
        "created_at": "2026-12-23T00:00:00Z",
        "input_ref": "fixture-input", "output_ref": "fixture-output",
        "quality": quality or {
            "structural": "PASS", "semantic": "NOT_RUN", "review": "approved",
            "license": "allowed", "contamination": "clean", "sensitive": False,
        },
        "usage": {"calls": 0, "tokens": None, "seconds": 0, "money": None},
        "task_type": "reasoning_action",
        "trajectory_id": trajectory_id or "trajectory-" + record_id,
        "step": 0, "prompt": [{"role": "user", "content": "fixture input"}],
        "completion": [{"role": "assistant", "content": "{}"}], "terminal": "PASS",
        "label_scope": "fixture_contract", "error_category": None,
    }


def sidecar_entry(record_id, **overrides):
    row = {
        "record_id": record_id,
        "purpose": "formal_training",
        "training_eligible": False,
        "parent": None,
        "arm": "formal",
        "license": "allowed",
        "contamination": "clean",
        "lineage": ["fixture/repo"],
        "clone_hashes": ["clone-a"],
        "task_family": "fixture-family",
        "task_id": "fixture-task",
        "trajectory_id": "trajectory-" + record_id,
        "versions": copy.deepcopy(VERSIONS),
    }
    row.update(overrides)
    return row


class OpenAdmission:
    """Permissive legacy admission used only to prove the F gate cannot be bypassed."""

    lineage_index_enabled = False

    def scope(self, records, mapping):
        return set(), set()

    def quality(self, row):
        return dict(row["quality"], review="approved", license="allowed", contamination="clean")

    def evidence(self, row):
        return {"fixture_evidence": True}


class RecordViewTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "store")

    def test_record_view_requires_fields_and_false_training_eligible(self):
        for field in VIEW_REQUIRED_FIELDS:
            bad = view_row()
            bad.pop(field)
            with self.subTest(missing=field):
                with self.assertRaisesRegex(ValueError, "missing required fields"):
                    record_view(self.store, bad)
        for bad_eligible in (True, None, 1, "false"):
            bad = view_row(training_eligible=bad_eligible)
            with self.subTest(eligible=bad_eligible):
                with self.assertRaisesRegex(ValueError, "training_eligible must remain False"):
                    record_view(self.store, bad)
        for missing_version in ("mode", "profile", "template", "policy", "catalog", "code"):
            bad_versions = copy.deepcopy(VERSIONS)
            bad_versions.pop(missing_version)
            with self.subTest(version=missing_version):
                with self.assertRaisesRegex(ValueError, "versions missing"):
                    record_view(self.store, view_row(versions=bad_versions))
        self.assertEqual(self.store.records("raw"), [])
        self.assertEqual(self.store.records("quarantine"), [])

    def test_root_null_parent_and_explicit_null_artifacts_have_reasons(self):
        row = view_row(projection_ref=None, raw_ref=None, expanded_ref=None, event_ref=None,
                       check_refs=[], source_refs=[])
        first = record_view(self.store, row)
        second = record_view(self.store, row)
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("lw-view:"))
        self.assertEqual(len(self.store.records("raw")), 1)
        stored = self.store.get("raw", first)
        for field in VIEW_REQUIRED_FIELDS:
            self.assertIn(field, stored)
        self.assertEqual(stored["kind"], VIEW_RECORD_KIND)
        self.assertIs(stored["training_eligible"], False)
        self.assertIsNone(stored["parent"])
        for field in ("parent", "projection_ref", "raw_ref", "expanded_ref", "event_ref",
                      "check_refs", "source_refs"):
            self.assertIn(field, stored["null_reasons"])
            self.assertTrue(stored["null_reasons"][field])
        for field in ("mode", "profile", "template", "policy", "catalog", "code", "code_digest"):
            self.assertTrue(stored["versions"][field])
        self.assertEqual(stored["view_ref"], stored["view_digest"])
        self.assertEqual(stored["view_digest"], view_record_digest(stored))
        self.assertEqual(self.store.read(stored["view_ref"]), {
            key: value for key, value in stored.items()
            if key not in {"record_id", "view_ref", "view_digest", "record_digest"}
        })

        conflicting = view_row(projection_ref=None, raw_ref=None, expanded_ref=None,
                               event_ref=None, check_refs=[], source_refs=[],
                               arm="other-arm")
        # Different arm -> different identity -> distinct record, no conflict.
        third = record_view(self.store, conflicting)
        self.assertNotEqual(first, third)
        # Same identity, changed payload -> conflict.
        same_identity_different_payload = copy.deepcopy(row)
        same_identity_different_payload["event_ref"] = None
        same_identity_different_payload["source_refs"] = [{"repo": "fixture/other"}]
        with self.assertRaisesRegex(ValueError, "conflicting immutable record ID"):
            record_view(self.store, same_identity_different_payload)

    def test_record_view_redacts_secrets_before_store(self):
        row = view_row(
            note="Authorization: Bearer SENTINEL_VIEW_BEARER_1 and api_key=SENTINEL_VIEW_KEY_2",
            nested={"password": "SENTINEL_VIEW_PASSWORD_3"},
            versions=copy.deepcopy(VERSIONS),
        )
        rid = record_view(self.store, row)
        stored = self.store.get("raw", rid)
        rendered = json.dumps(stored, ensure_ascii=False, sort_keys=True)
        for sentinel in ("SENTINEL_VIEW_BEARER_1", "SENTINEL_VIEW_KEY_2",
                         "SENTINEL_VIEW_PASSWORD_3"):
            self.assertNotIn(sentinel, rendered)
        self.assertFalse(stored["replay_exact"])
        self.assertTrue(stored["redactions"])
        self.assertIs(stored["training_eligible"], False)
        # Scan the full store (SQLite + artifacts) for any leaked sentinel.
        surface = []
        for path in self.root.rglob("*"):
            if path.is_file():
                surface.append(path.read_bytes())
        blob = b"\n".join(surface)
        for sentinel in (b"SENTINEL_VIEW_BEARER_1", b"SENTINEL_VIEW_KEY_2",
                         b"SENTINEL_VIEW_PASSWORD_3"):
            self.assertNotIn(sentinel, blob)

    def test_missing_parent_and_digest_mismatch_quarantine(self):
        child = view_row(parent="missing-parent-id", invocation="child-1")
        qid = record_view(self.store, child)
        self.assertTrue(qid.startswith("lw-view-quarantine:"))
        self.assertIsNone(self.store.get("raw", qid))
        quarantined = self.store.get("quarantine", qid)
        self.assertIn("missing_parent", quarantined["quarantine_reasons"])
        self.assertIs(quarantined["training_eligible"], False)

        # A raw parent whose stored view digest does not match its body.
        tampered = {
            "kind": VIEW_RECORD_KIND, "record_id": "tampered-parent",
            "run": "r", "node": "n", "origin": "n", "parent": None, "arm": "formal",
            "invocation": "i", "purpose": "formal_training", "training_eligible": False,
            "versions": copy.deepcopy(VERSIONS), "view_digest": "0" * 64,
            "record_digest": "0" * 64,
        }
        self.store.append("raw", "tampered-parent", tampered)
        qid = record_view(self.store, view_row(parent="tampered-parent", invocation="child-2"))
        quarantined = self.store.get("quarantine", qid)
        self.assertIn("parent_digest_mismatch", quarantined["quarantine_reasons"])

        # A referenced artifact whose bytes no longer match its content address.
        ref = self.store.artifact({"ok": True})
        artifact_path = self.root / "store" / "artifacts" / (ref + ".json")
        artifact_path.write_text('{"ok":false}', encoding="utf-8")
        qid = record_view(self.store, view_row(
            invocation="child-3", projection_ref=ref))
        quarantined = self.store.get("quarantine", qid)
        self.assertIn("digest_mismatch:projection_ref", quarantined["quarantine_reasons"])

        # A referenced artifact that does not exist.
        qid = record_view(self.store, view_row(
            invocation="child-4", raw_ref="f" * 64))
        quarantined = self.store.get("quarantine", qid)
        self.assertIn("missing_artifact:raw_ref", quarantined["quarantine_reasons"])


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "store")

    def _stored_view(self, **overrides):
        row = view_row(**overrides)
        rid = record_view(self.store, row)
        stored = self.store.get("raw", rid)
        self.assertIsNotNone(stored, self.store.records("quarantine"))
        return stored

    def test_admit_view_accepts_clean_formal_and_rejects_bad_index(self):
        stored = self._stored_view()
        manifest = build_view_source_index([stored])
        rec = task_record(stored["record_id"], lineage=stored["lineage"],
                          clone_hashes=stored["clone_hashes"],
                          family=stored["task_family"], task_id=stored["task_id"],
                          trajectory_id=stored["trajectory_id"])
        self.assertEqual(admit_view(rec, manifest), [])
        self.assertEqual(admit_view(stored, manifest), [])

        self.assertIn("missing_source_index", admit_view(rec, None))
        self.assertIn("missing_source_index", admit_view(rec, {}))
        self.assertIn("missing_source_index",
                      admit_view(rec, build_view_source_index([])))
        tampered = copy.deepcopy(manifest)
        tampered["records"][stored["record_id"]]["arm"] = "changed"
        self.assertIn("source_index_digest_mismatch", admit_view(rec, tampered))
        untrusted = copy.deepcopy(manifest)
        untrusted["trusted"] = False
        untrusted["sha256"] = digest({k: v for k, v in untrusted.items() if k != "sha256"})
        self.assertIn("source_index_untrusted", admit_view(rec, untrusted))

    def test_unrelated_formal_record_is_not_contaminated_by_probe_in_index(self):
        formal = self._stored_view(invocation="formal-unrelated", lineage=["fixture/formal"],
                                   clone_hashes=["formal-clone"], task_family="formal-family",
                                   task_id="formal-task", trajectory_id="formal-traj")
        probe = self._stored_view(invocation="probe-unrelated", purpose="cross_language_probe",
                                  arm="cross_language_probe",
                                  lineage=["cross-language-probe/repo"],
                                  clone_hashes=["probe-clone"],
                                  task_family="probe-family", task_id="probe-task",
                                  trajectory_id="probe-traj")
        manifest = build_view_source_index([formal, probe])
        formal_rec = task_record(
            formal["record_id"], lineage=formal["lineage"],
            clone_hashes=formal["clone_hashes"], family=formal["task_family"],
            task_id=formal["task_id"], trajectory_id=formal["trajectory_id"])
        self.assertEqual(admit_view(formal_rec, manifest), [])

    def test_view_record_missing_required_fields_is_rejected(self):
        stored = self._stored_view()
        broken = copy.deepcopy(stored)
        broken.pop("run")
        manifest = build_view_source_index([broken])
        reasons = admit_view(broken, manifest)
        self.assertTrue(any(reason.startswith("missing_view_field:") for reason in reasons))

    def test_cross_language_probe_and_descendants_rejected(self):
        parent = self._stored_view(
            purpose="cross_language_probe", arm="cross_language_probe",
            invocation="probe-root", versions=copy.deepcopy(VERSIONS))
        child = self._stored_view(
            parent=parent["record_id"], purpose="formal_training", arm="formal-child",
            invocation="formal-child-1", versions=copy.deepcopy(VERSIONS))
        manifest = build_view_source_index([parent, child])
        child_rec = task_record(
            child["record_id"], lineage=child["lineage"], clone_hashes=child["clone_hashes"],
            family=child["task_family"], task_id=child["task_id"],
            trajectory_id=child["trajectory_id"])
        reasons = admit_view(child_rec, manifest)
        self.assertIn("parent_not_admitted", reasons)
        self.assertIn("cross_language_probe_excluded", reasons)
        self.assertIn("cross_language_probe_inherited", reasons)
        self.assertIn("cross_language_probe_excluded", admit_view(parent, manifest))

    def test_forged_eligible_missing_license_and_contamination(self):
        clean = self._stored_view()
        manifest = build_view_source_index([clean])
        rec = task_record(clean["record_id"], lineage=clean["lineage"],
                          clone_hashes=clean["clone_hashes"],
                          family=clean["task_family"], task_id=clean["task_id"])

        forged_record = copy.deepcopy(rec)
        forged_record["training_eligible"] = True
        self.assertIn("forged_training_eligible", admit_view(forged_record, manifest))

        forged_manifest = copy.deepcopy(manifest)
        forged_manifest["records"][clean["record_id"]]["training_eligible"] = True
        forged_manifest["sha256"] = digest({k: v for k, v in forged_manifest.items() if k != "sha256"})
        self.assertIn("forged_training_eligible", admit_view(rec, forged_manifest))

        no_license = copy.deepcopy(manifest)
        no_license["records"][clean["record_id"]].pop("license")
        no_license["sha256"] = digest({k: v for k, v in no_license.items() if k != "sha256"})
        self.assertIn("missing_license", admit_view(rec, no_license))

        denied = copy.deepcopy(no_license)
        denied["records"][clean["record_id"]]["license"] = "denied"
        denied["sha256"] = digest({k: v for k, v in denied.items() if k != "sha256"})
        self.assertIn("license_denied", admit_view(rec, denied))

        no_contamination = copy.deepcopy(manifest)
        no_contamination["records"][clean["record_id"]].pop("contamination")
        no_contamination["sha256"] = digest({k: v for k, v in no_contamination.items() if k != "sha256"})
        self.assertIn("missing_contamination_evidence", admit_view(rec, no_contamination))

        excluded_contamination = copy.deepcopy(manifest)
        excluded_contamination["records"][clean["record_id"]]["contamination"] = "excluded"
        excluded_contamination["sha256"] = digest(
            {k: v for k, v in excluded_contamination.items() if k != "sha256"})
        self.assertIn("contamination_excluded", admit_view(rec, excluded_contamination))

    def test_missing_parent_replay_and_cross_arm_same_group(self):
        clean = self._stored_view()
        manifest = build_view_source_index([clean])
        rec = task_record(clean["record_id"], lineage=clean["lineage"],
                          clone_hashes=clean["clone_hashes"],
                          family=clean["task_family"], task_id=clean["task_id"])

        lost_parent = copy.deepcopy(manifest)
        lost_parent["records"][clean["record_id"]].pop("parent")
        lost_parent["sha256"] = digest({k: v for k, v in lost_parent.items() if k != "sha256"})
        self.assertIn("missing_parent", admit_view(rec, lost_parent))

        ghost_parent = copy.deepcopy(manifest)
        ghost_parent["records"][clean["record_id"]]["parent"] = "lw-view:absent"
        ghost_parent["sha256"] = digest({k: v for k, v in ghost_parent.items() if k != "sha256"})
        self.assertIn("missing_parent", admit_view(rec, ghost_parent))

        replay = copy.deepcopy(manifest)
        replay["records"][clean["record_id"]]["replay"] = True
        replay["sha256"] = digest({k: v for k, v in replay.items() if k != "sha256"})
        self.assertIn("replay_not_admitted", admit_view(rec, replay))

        probe = copy.deepcopy(clean)
        probe["record_id"] = "lw-view:probe-same-group"
        probe["purpose"] = "cross_language_probe"
        probe["arm"] = "cross_language_probe"
        probe["invocation"] = "probe-other"
        probe["lineage"] = ["fixture/repo"]
        probe["task_family"] = clean["task_family"]
        probe["parent"] = None
        group_manifest = build_view_source_index([clean, probe])
        reasons = admit_view(rec, group_manifest)
        self.assertIn("cross_arm_same_group", reasons)
        self.assertIn("cross_language_probe_same_group", reasons)


class ExportViewGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "store")

    def _formal_manifest(self, record_id, **overrides):
        entry = sidecar_entry(record_id, **overrides)
        return build_view_source_index([entry])

    def test_formal_export_rejects_cross_language_chain_with_zero_rows(self):
        # Fixture -> request -> failure replay -> receipt -> paired result, plus
        # handwritten baseline, mutant and compiler-log records (all excluded).
        views = []
        parent = None
        specs = [
            ("fixture", "cross_language_probe"),
            ("model_request", "cross_language_probe"),
            ("failure_replay", "cross_language_probe"),
            ("receipt", "cross_language_probe"),
            ("paired_result", "cross_language_probe"),
            ("handwritten_baseline", "handwritten_benchmark"),
            ("mutant", "mutant"),
            ("compiler_log", "compiler_log"),
        ]
        for invocation, purpose in specs:
            row = view_row(
                run="cross-language-run", node="probe-node", origin="probe-node",
                parent=parent, arm="cross_language_probe", invocation=invocation,
                purpose=purpose, training_eligible=False, license="allowed",
                contamination="clean", lineage=["cross-language-probe/repo"],
                clone_hashes=["probe-clone"], task_family="probe-family",
                task_id="probe-task", trajectory_id="probe-trajectory",
            )
            rid = record_view(self.store, row)
            stored = self.store.get("raw", rid)
            self.assertIsNotNone(stored)
            views.append(stored)
            parent = rid
        manifest = build_view_source_index(views)
        records = [
            task_record(view["record_id"], lineage=view["lineage"],
                        clone_hashes=view["clone_hashes"],
                        family=view["task_family"], task_id=view["task_id"],
                        trajectory_id=view["trajectory_id"], mode="real")
            for view in views
        ]
        # Both a permissive legacy admission and admission=None are tried.
        for name, admission in (("permissive", OpenAdmission()), ("none", None)):
            with self.subTest(lane=name):
                result = export(
                    records, self.root / ("formal-" + name),
                    current_versions=TASK_VERSIONS, exclusions_verified=True,
                    admission=admission, source_index=manifest,
                )
                self.assertEqual(result["mode"], "training")
                self.assertEqual(result["rows"], 0)
                self.assertEqual(sum(result["filters"].values()), len(records))
                jsonl = list((self.root / ("formal-" + name)).glob("*.jsonl"))
                self.assertTrue(jsonl)
                self.assertFalse(any(path.read_text().strip() for path in jsonl))

    def test_same_group_as_experiment_and_missing_index_rejected(self):
        shared = sidecar_entry("formal-same-group", lineage=["fixture/shared-repo"],
                               clone_hashes=["shared-clone"], task_family="shared-family",
                               task_id="formal-task", trajectory_id="formal-trajectory")
        probe = sidecar_entry("probe-same-group", purpose="cross_language_probe",
                              training_eligible=False, parent=None,
                              lineage=["fixture/shared-repo"], clone_hashes=["shared-clone"],
                              task_family="shared-family", task_id="probe-task",
                              trajectory_id="probe-trajectory")
        manifest = build_view_source_index([shared, probe])
        formal = task_record("formal-same-group", lineage=["fixture/shared-repo"],
                             clone_hashes=["shared-clone"], family="shared-family",
                             task_id="formal-task", trajectory_id="formal-trajectory")
        result = export([formal], self.root / "same-group", current_versions=TASK_VERSIONS,
                        exclusions_verified=True, admission=OpenAdmission(),
                        source_index=manifest)
        self.assertEqual(result["rows"], 0)
        self.assertEqual(result["filters"].get("cross_arm_same_group"), 1)

        legacy = task_record("legacy-formal")
        legacy_result = export(
            [legacy], self.root / "legacy-ok", current_versions=TASK_VERSIONS,
            exclusions_verified=True, admission=OpenAdmission())
        self.assertEqual(legacy_result["rows"], 1)

        marked = task_record("marked-formal", lineage=["cross_language_probe/repo"])
        marked_result = export(
            [marked], self.root / "missing-index", current_versions=TASK_VERSIONS,
            exclusions_verified=True, admission=OpenAdmission())
        self.assertEqual(marked_result["rows"], 0)
        self.assertEqual(marked_result["filters"].get("missing_source_index"), 1)

        required_result = export(
            [legacy], self.root / "required-index", current_versions=TASK_VERSIONS,
            exclusions_verified=True, admission=OpenAdmission(), require_source_index=True)
        self.assertEqual(required_result["rows"], 0)
        self.assertEqual(required_result["filters"].get("missing_source_index"), 1)

        empty_result = export(
            [legacy], self.root / "empty-index", current_versions=TASK_VERSIONS,
            exclusions_verified=True, admission=OpenAdmission(), source_index={})
        self.assertEqual(empty_result["rows"], 0)
        self.assertEqual(empty_result["filters"].get("missing_source_index"), 1)

    def test_missing_license_forged_eligible_replay_lost_parent_and_contamination(self):
        cases = [
            ("missing-license", {"license": None}, "missing_license"),
            ("forged-eligible", {"training_eligible": True}, "forged_training_eligible"),
            ("replay", {"replay": True}, "replay_not_admitted"),
            ("lost-parent", {"_drop_parent": True}, "missing_parent"),
            ("contamination", {"contamination": "excluded"}, "contamination_excluded"),
            ("missing-contamination", {"contamination": None},
             "missing_contamination_evidence"),
            ("probe-purpose", {"purpose": "cross_language_probe"},
             "cross_language_probe_excluded"),
        ]
        for index, (name, overrides, expected) in enumerate(cases):
            with self.subTest(case=name):
                entry = sidecar_entry(name, lineage=["fixture/" + name],
                                      clone_hashes=["clone-" + name],
                                      task_family="family-" + name,
                                      task_id="task-" + name,
                                      trajectory_id="traj-" + name)
                drop_parent = overrides.pop("_drop_parent", False)
                entry.update(overrides)
                if entry.get("license") is None:
                    entry.pop("license", None)
                if entry.get("contamination") is None:
                    entry.pop("contamination", None)
                if drop_parent:
                    entry.pop("parent", None)
                manifest = build_view_source_index([entry])
                rec = task_record(name, lineage=["fixture/" + name],
                                  clone_hashes=["clone-" + name],
                                  family="family-" + name, task_id="task-" + name,
                                  trajectory_id="traj-" + name)
                result = export([rec], self.root / ("case-" + str(index)),
                                current_versions=TASK_VERSIONS, exclusions_verified=True,
                                admission=OpenAdmission(), source_index=manifest)
                self.assertEqual(result["rows"], 0, (name, result["filters"]))
                self.assertIn(expected, result["filters"], (name, result["filters"]))

    def test_task_record_schema_stays_closed_and_sidecar_links_by_record_id(self):
        clean = sidecar_entry("clean-formal")
        manifest = build_view_source_index([clean])
        rec = task_record("clean-formal")
        result = export([rec], self.root / "valid-sidecar", current_versions=TASK_VERSIONS,
                        exclusions_verified=True, admission=OpenAdmission(),
                        source_index=manifest)
        self.assertEqual(result["rows"], 1)
        self.assertEqual(result["filters"], {})
        alias = export([rec], self.root / "valid-sidecar-alias", current_versions=TASK_VERSIONS,
                       exclusions_verified=True, admission=OpenAdmission(),
                       view_manifest=manifest)
        self.assertEqual(alias["rows"], 1)

        with_extra = task_record("extra-field")
        with_extra["purpose"] = "formal_training"
        with self.assertRaises(SchemaError):
            export([with_extra], self.root / "closed-schema", current_versions=TASK_VERSIONS,
                   exclusions_verified=True, admission=OpenAdmission(),
                   source_index=manifest)

    def test_minimal_sidecar_without_view_versions_is_allowed_for_task_record(self):
        clean = sidecar_entry("minimal-sidecar")
        clean.pop("versions")
        manifest = build_view_source_index([clean])
        rec = task_record("minimal-sidecar")
        self.assertEqual(admit_view(rec, manifest), [])
        result = export([rec], self.root / "minimal-sidecar-export",
                        current_versions=TASK_VERSIONS, exclusions_verified=True,
                        admission=OpenAdmission(), source_index=manifest)
        self.assertEqual(result["rows"], 1)

    def test_sidecar_can_link_to_task_record_by_explicit_record_id(self):
        view = sidecar_entry("unused-view-id", task_record_id="linked-task-record",
                             lineage=["fixture/linked-repo"], clone_hashes=["linked-clone"],
                             task_family="linked-family", task_id="linked-task",
                             trajectory_id="linked-trajectory")
        manifest = build_view_source_index({"linked-task-record": view})
        rec = task_record("linked-task-record", lineage=["fixture/linked-repo"],
                          clone_hashes=["linked-clone"], family="linked-family",
                          task_id="linked-task", trajectory_id="linked-trajectory")
        self.assertEqual(admit_view(rec, manifest), [])
        result = export([rec], self.root / "linked-sidecar",
                        current_versions=TASK_VERSIONS, exclusions_verified=True,
                        admission=OpenAdmission(), source_index=manifest)
        self.assertEqual(result["rows"], 1)

    def test_debug_export_is_separate_and_never_training(self):
        probe = sidecar_entry("probe-debug", purpose="cross_language_probe",
                              lineage=["fixture/debug-probe"])
        manifest = build_view_source_index([probe])
        rec = task_record("probe-debug", lineage=["fixture/debug-probe"])
        formal = export([rec], self.root / "formal-debug-closed",
                        current_versions=TASK_VERSIONS, exclusions_verified=True,
                        admission=OpenAdmission(), source_index=manifest)
        self.assertEqual(formal["mode"], "training")
        self.assertEqual(formal["rows"], 0)

        debug = export([rec], self.root / "debug-only", debug=True,
                       current_versions=TASK_VERSIONS, admission=OpenAdmission(),
                       source_index=manifest)
        self.assertEqual(debug["mode"], "debug")
        self.assertEqual(debug["rows"], 1)
        self.assertTrue((self.root / "debug-only" / "manifest.json").exists())
        with self.assertRaises(FileExistsError):
            export([rec], self.root / "debug-only", current_versions=TASK_VERSIONS,
                   exclusions_verified=True, admission=OpenAdmission(),
                   source_index=manifest)


class TrajectoryViewGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "store")

    def test_layered_trajectory_records_view_associations_and_parent_link(self):
        trajectory = LayeredTrajectory(self.store, purpose="layered_trace", arm="lw/0.1",
                                       limits={"max_array_items": 64}, routing_mode="legacy")
        invocation = trajectory.record_invocation(
            role_id="L1", trajectory_id="tr-1", invocation_id="inv-l1", node_id="node-1",
            status="ACCEPTED",
            projection={"node_id": "node-1", "task": "fixture"},
            raw={"kind": "l1_formal_goal_contract", "target": "node-1"},
            adapted={"kind": "l1_formal_goal_contract", "target": "node-1"},
            message={"kind": "l1_formal_goal_contract", "target": "node-1"},
            transport="offline-fixture", template_digest="e" * 64,
            schema_digest="f" * 64, run_id="run-trajectory", attempt=1,
            call_kind="original", view="lw/0.1",
        )
        self.assertEqual(len(trajectory.views), 1)
        view = trajectory.views[0]
        self.assertEqual(view["kind"], VIEW_RECORD_KIND)
        for field in VIEW_REQUIRED_FIELDS:
            self.assertIn(field, view)
        self.assertIs(view["training_eligible"], False)
        self.assertIsNone(view["parent"])
        self.assertIn("parent", view["null_reasons"])
        self.assertTrue(view["projection_ref"])
        self.assertTrue(view["raw_ref"])
        self.assertEqual(view["versions"]["mode"], "lw/0.1")
        self.assertEqual(view["projection_ref"], invocation["projection_ref"])
        self.assertEqual(self.store.read(view["projection_ref"]), {"node_id": "node-1", "task": "fixture"})
        self.assertTrue(view["versions"]["profile"])
        self.assertTrue(view["versions"]["template"])
        self.assertTrue(view["versions"]["policy"])
        self.assertTrue(view["versions"]["catalog"])
        self.assertTrue(view["versions"]["code"])

        handoff = trajectory.record_handoff(
            trajectory_id="tr-1", from_role="L1", to_role="L2", node_id="node-1",
            message={"invocation_id": "inv-l1", "run_id": "run-trajectory",
                     "content": {"kind": "l1_formal_goal_contract", "target": "node-1"}},
        )
        self.assertEqual(handoff["training_eligible"], False)
        handoff_view = trajectory.views[-1]
        self.assertEqual(handoff_view["parent"], view["record_id"])
        self.assertIs(handoff_view["training_eligible"], False)
        self.assertIn("event_ref", handoff_view["null_reasons"])

        verification = trajectory.record_verification({
            "kind": "layered-verification-result", "trajectory_id": "tr-1",
            "attempt_id": "verify-1", "target": "node-1", "status": "PASS",
            "stage": "behavior", "error_code": None, "patch_digest": "1" * 64,
            "test_result": {"status": "PASS", "cases": [], "reason": None},
            "training_eligible": False,
        })
        self.assertIs(verification["training_eligible"], False)
        verification_view = trajectory.views[-1]
        self.assertEqual(verification_view["kind"], VIEW_RECORD_KIND)
        self.assertTrue(verification_view["raw_ref"])
        self.assertTrue(verification_view["check_refs"])
        self.assertIs(verification_view["training_eligible"], False)

        # Re-opening and replaying the same invocation is idempotent.
        reopened = LayeredTrajectory(self.store, purpose="layered_trace", arm="lw/0.1",
                                     limits={"max_array_items": 64}, routing_mode="legacy")
        reopened.record_invocation(
            role_id="L1", trajectory_id="tr-1", invocation_id="inv-l1", node_id="node-1",
            status="ACCEPTED",
            projection={"node_id": "node-1", "task": "fixture"},
            raw={"kind": "l1_formal_goal_contract", "target": "node-1"},
            adapted={"kind": "l1_formal_goal_contract", "target": "node-1"},
            message={"kind": "l1_formal_goal_contract", "target": "node-1"},
            transport="offline-fixture", template_digest="e" * 64,
            schema_digest="f" * 64, run_id="run-trajectory", attempt=1,
            call_kind="original", view="lw/0.1",
        )
        self.assertEqual(len(reopened.views), 1)
        raw_views = [row for row in self.store.records("raw")
                     if row.get("kind") == VIEW_RECORD_KIND]
        self.assertEqual(len(raw_views), 3)
        for row in self.store.records("raw"):
            self.assertIs(row.get("training_eligible"), False)


if __name__ == "__main__":
    unittest.main()
