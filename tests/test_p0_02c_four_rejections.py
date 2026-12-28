"""Offline deterministic four-group rejection end-to-end tests (P0-02c).

Basis:
- docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md §9.1 P0-02 (four
  rejection groups: non-Python empty type table, forged profiles, same path
  with different build targets, old default missing evidence; no cross-version
  batches).
- reports/data_factory/P0_02B_PYTHON_ADAPTER_BINDING_20261228.md
  "P0-02c 接缝" items 1-4 (testable entries wired end-to-end here).

These tests never touch the network, model/teacher APIs, ``.env``, secrets, or
``reports/data_factory/runs/``.  Every positive row asserts
``training_eligible=False``; no frozen BIR/BCS/lw wire format is touched.
"""
from __future__ import annotations

import copy
import hashlib
import unittest
from dataclasses import replace
from pathlib import Path

from data_factory.common.schema import digest
from data_factory.language_adapters.python import (
    python_profile_description,
    register_python_profile,
    select_python,
)
from data_factory.profile_binding import (
    BINDING_FIELD,
    bind_row,
    validate_batch,
    validate_row_binding,
)
from data_factory.profile_registry import (
    ProfileRegistryError,
    Registry,
    Selection,
)

ROOT = Path(__file__).resolve().parents[1]
RULES_PATH = ROOT / "behavior_proto" / "data" / "python-3.12.json"
RULES_SHA256 = hashlib.sha256(RULES_PATH.read_bytes()).hexdigest()


def _blob_sha(path):
    return hashlib.sha256(path.encode("utf-8")).hexdigest()


def python_target_row(description, **overrides):
    row = {
        "paths": ["pkg/a.py"],
        "profile_id": description.profile_id,
        "revision": description.revision,
        "language": description.language,
        "language_version": description.language_version,
        "toolchain_version": "CPython 3.12.16",
        "dependency_digest": "d" * 64,
        "build_digest": "1" * 64,
        "rules_digest": description.rules_digest,
        "scope_ref": "scope:pkg-test",
        "build_ref": "manifest:pkg-test",
        "evidence_refs": ["manifest:pkg-test", "lock:pkg-test"],
    }
    row.update(overrides)
    return row


def non_python_target_row(language, language_version, profile_id, revision,
                          path, toolchain_version, build_digest,
                          rules_digest="9" * 64, types_table=None):
    row = {
        "paths": [path],
        "profile_id": profile_id,
        "revision": revision,
        "language": language,
        "language_version": language_version,
        "toolchain_version": toolchain_version,
        "dependency_digest": "d" * 64,
        "build_digest": build_digest,
        "rules_digest": rules_digest,
        "scope_ref": "scope:" + profile_id,
        "build_ref": "manifest:" + profile_id,
        "evidence_refs": ["manifest:" + profile_id, "lock:" + profile_id],
    }
    if types_table is not None:
        row["types"] = types_table
    return row


def make_snapshot(targets):
    blobs = {}
    for target in targets.values():
        for path in target["paths"]:
            blobs.setdefault(path, _blob_sha(path))
    return {
        "repo": "repo:fixture",
        "commit": "c" * 40,
        "blobs": blobs,
        "build_targets": targets,
    }


class FourRejectionsBase(unittest.TestCase):
    """Shared setup: real rules file, explicit registration, Python selection."""

    def setUp(self):
        self.description = python_profile_description()
        self.registry = Registry()
        register_python_profile(self.registry)
        self.snapshot = make_snapshot(
            {"pkg-test": python_target_row(self.description)})
        self.selection = select_python(
            self.registry, self.snapshot, "pkg/a.py", "pkg-test")

    def assert_code(self, code, fn):
        with self.assertRaises(ProfileRegistryError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception.message, str)
        self.assertIsInstance(caught.exception.details, dict)
        return caught.exception


class Group1NonPythonEmptyTypeTableTests(FourRejectionsBase):
    def test_non_python_build_targets_rejected_without_python_fallback(self):
        go_target = non_python_target_row(
            "Go", "1.22", "go-1.22", 1, "svc/main.go", "go1.22.5",
            "3" * 64, types_table=[])
        spoofed_go = non_python_target_row(
            "Go", "1.22", self.description.profile_id, self.description.revision,
            "svc/main.go", "go1.22.5", "4" * 64,
            rules_digest=self.description.rules_digest, types_table=[])
        snapshot = make_snapshot({
            "svc-go": go_target,
            "svc-go-spoofed": spoofed_go,
            "pkg-test": python_target_row(self.description),
        })
        before = copy.deepcopy(snapshot)

        caught = self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_python(self.registry, snapshot, "svc/main.go", "svc-go"))
        self.assertEqual(caught.details.get("profile_id"), "go-1.22")
        self.assertEqual(caught.details.get("revision"), 1)

        caught = self.assert_code(
            "PROFILE_MISMATCH",
            lambda: select_python(self.registry, snapshot, "svc/main.go",
                                  "svc-go-spoofed"))
        self.assertEqual(caught.details.get("field"), "language")
        self.assertEqual(caught.details.get("registered"), "Python")
        self.assertEqual(caught.details.get("repository"), "Go")

        caught = self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: select_python(self.registry, snapshot, "svc/main.go",
                                  "svc-go", requested_language="Python"))
        self.assertEqual(caught.details.get("requested_language"), "Python")
        self.assertEqual(caught.details.get("repository_language"), "Go")
        self.assertIn("manifest:go-1.22", caught.details.get("evidence_refs", []))

        rust = non_python_target_row(
            "Rust", "1.75", "rust-1.75", 1, "crates/core/src/lib.rs",
            "rustc 1.75.0", "5" * 64, types_table=[])
        rust_snapshot = make_snapshot({"crates-core": rust})
        caught = self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_python(self.registry, rust_snapshot,
                                  "crates/core/src/lib.rs", "crates-core"))
        self.assertEqual(caught.details.get("profile_id"), "rust-1.75")
        self.assertEqual(caught.details.get("revision"), 1)

        self.assertEqual(snapshot, before)
        self.assertIsInstance(
            select_python(self.registry, snapshot, "pkg/a.py", "pkg-test"),
            Selection)

    def test_positive_control_python_path_still_selects_and_binds(self):
        snapshot = make_snapshot({
            "svc-go": non_python_target_row(
                "Go", "1.22", "go-1.22", 1, "svc/main.go", "go1.22.5",
                "3" * 64, types_table=[]),
            "pkg-test": python_target_row(self.description),
        })
        self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_python(self.registry, snapshot, "svc/main.go", "svc-go"))
        selection = select_python(self.registry, snapshot, "pkg/a.py", "pkg-test")
        self.assertEqual(selection.language, "Python")
        self.assertEqual(selection.profile_id, self.description.profile_id)
        row = bind_row({"id": "python-row"}, selection)
        self.assertIs(row["training_eligible"], False)
        self.assertIsNone(validate_row_binding(row, selection))
        self.assertIsNone(validate_batch([row], selection))
        self.assertFalse(selection.to_dict()["training_eligible"])


class Group2ForgedProfileTests(FourRejectionsBase):
    def test_unregistered_profile_identity_rejected(self):
        row = python_target_row(self.description, revision=4)
        caught = self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_python(self.registry,
                                  make_snapshot({"pkg-test": row}),
                                  "pkg/a.py", "pkg-test"))
        self.assertEqual(caught.details.get("profile_id"),
                         self.description.profile_id)
        self.assertEqual(caught.details.get("revision"), 4)

        row = python_target_row(self.description, profile_id="python-3.11")
        caught = self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_python(self.registry,
                                  make_snapshot({"pkg-test": row}),
                                  "pkg/a.py", "pkg-test"))
        self.assertEqual(caught.details.get("profile_id"), "python-3.11")
        self.assertEqual(caught.details.get("revision"),
                         self.description.revision)

    def test_forged_build_evidence_rules_digest_rejected(self):
        row = python_target_row(self.description, rules_digest="f" * 64)
        caught = self.assert_code(
            "PROFILE_MISMATCH",
            lambda: select_python(self.registry,
                                  make_snapshot({"pkg-test": row}),
                                  "pkg/a.py", "pkg-test"))
        self.assertEqual(caught.details.get("field"), "rules_digest")
        self.assertEqual(caught.details.get("registered"),
                         self.description.rules_digest)
        self.assertEqual(caught.details.get("repository"), "f" * 64)

    def test_forged_binding_row_fields_rejected(self):
        bound = bind_row({"id": "row-1"}, self.selection)

        tampered = copy.deepcopy(bound)
        tampered[BINDING_FIELD]["profile_ref"] = "pForged"
        caught = self.assert_code(
            "BINDING_MISMATCH",
            lambda: validate_row_binding(tampered, self.selection))
        self.assertEqual(caught.details.get("field"), "profile_ref")
        caught = self.assert_code("BINDING_MISMATCH", lambda: validate_batch([tampered]))
        self.assertEqual(caught.details.get("field"), "profile_ref")
        self.assertEqual(caught.details.get("row_index"), 0)

        tampered = copy.deepcopy(bound)
        tampered[BINDING_FIELD]["selection_digest"] = "f" * 64
        caught = self.assert_code(
            "BINDING_MISMATCH",
            lambda: validate_row_binding(tampered, self.selection))
        self.assertEqual(caught.details.get("field"), "selection_digest")
        self.assertIn("selection_digest",
                      [item["field"] for item in caught.details["mismatches"]])

    def test_forged_selection_objects_rejected(self):
        bound = bind_row({"id": "row-1"}, self.selection)
        forged_id = replace(self.selection, profile_id="python-forged")
        self.assert_code("INVALID_SELECTION",
                         lambda: bind_row({"id": "x"}, forged_id))
        self.assert_code("INVALID_SELECTION",
                         lambda: validate_row_binding(bound, forged_id))
        caught = self.assert_code(
            "INVALID_SELECTION",
            lambda: validate_batch([bound], [forged_id]))
        self.assertEqual(caught.details.get("row_index"), 0)

        forged_ref = replace(self.selection, profile_ref="pForged")
        consistent = replace(forged_ref, selection_digest=digest(
            {key: value for key, value in vars(forged_ref).items()
             if key != "selection_digest"}))
        caught = self.assert_code("INVALID_SELECTION",
                                  lambda: bind_row({"id": "x"}, consistent))
        self.assertEqual(caught.details.get("field"), "profile_ref")

    def test_positive_control_authentic_identity_passes(self):
        selection = self.selection
        self.assertEqual(selection.profile_ref, "p" + digest(
            [selection.profile_id, selection.revision,
             selection.rules_digest])[:32])
        row = bind_row({"id": "authentic"}, selection)
        self.assertIs(row["training_eligible"], False)
        self.assertEqual(row[BINDING_FIELD]["rules_digest"], RULES_SHA256)
        self.assertIsNone(validate_row_binding(row, selection))
        self.assertIsNone(validate_batch([row], selection))
        self.assertIsNone(validate_batch([row]))


class Group3SamePathDifferentTargetTests(FourRejectionsBase):
    def _same_path_snapshot(self):
        alpha = python_target_row(
            self.description, paths=["pkg/shared.py"], build_digest="1" * 64,
            scope_ref="scope:alpha", build_ref="manifest:alpha",
            evidence_refs=["manifest:alpha"])
        beta = python_target_row(
            self.description, paths=["pkg/shared.py"], build_digest="2" * 64,
            scope_ref="scope:beta", build_ref="manifest:beta",
            evidence_refs=["manifest:beta"])
        return make_snapshot({"pkg-alpha": alpha, "pkg-beta": beta})

    def test_ambiguous_same_path_requires_explicit_target(self):
        snapshot = self._same_path_snapshot()
        caught = self.assert_code(
            "AMBIGUOUS_TARGET",
            lambda: select_python(self.registry, snapshot, "pkg/shared.py", None))
        self.assertIn("build_target", caught.details.get("missing", []))
        self.assertEqual(caught.details.get("candidates"),
                         ["pkg-alpha", "pkg-beta"])

    def test_mixed_selection_batch_rejected(self):
        snapshot = self._same_path_snapshot()
        alpha = select_python(self.registry, snapshot, "pkg/shared.py", "pkg-alpha")
        beta = select_python(self.registry, snapshot, "pkg/shared.py", "pkg-beta")
        self.assertEqual(alpha.profile_id, beta.profile_id)
        self.assertEqual(alpha.revision, beta.revision)
        self.assertEqual(alpha.rules_digest, beta.rules_digest)
        self.assertNotEqual(alpha.build_digest, beta.build_digest)
        self.assertNotEqual(alpha.build_ref, beta.build_ref)
        self.assertNotEqual(alpha.selection_digest, beta.selection_digest)

        row_alpha = bind_row({"id": "row-alpha"}, alpha)
        row_beta = bind_row({"id": "row-beta"}, beta)

        caught = self.assert_code(
            "BATCH_MISMATCH",
            lambda: validate_batch([row_alpha, row_beta], [alpha, beta]))
        mismatches = caught.details["mismatches"]
        self.assertEqual(len(mismatches), 1)
        self.assertEqual(mismatches[0]["index"], 1)
        self.assertEqual(mismatches[0]["row_index"], 1)
        self.assertIn("build_digest", mismatches[0]["changed"])
        self.assertEqual(caught.details["baseline"]["build_digest"], "1" * 64)

        caught = self.assert_code("BATCH_MISMATCH",
                                  lambda: validate_batch([row_alpha, row_beta]))
        self.assertIn("build_digest",
                      caught.details["mismatches"][0]["changed"])
        self.assertEqual(caught.details["mismatches"][0]["row_index"], 1)

        caught = self.assert_code("BINDING_CONFLICT",
                                  lambda: bind_row(row_alpha, beta))
        self.assertEqual(caught.details.get("cause"), "BINDING_MISMATCH")

    def test_positive_control_same_selection_multi_row_passes(self):
        snapshot = self._same_path_snapshot()
        alpha = select_python(self.registry, snapshot, "pkg/shared.py", "pkg-alpha")
        rows = [bind_row({"id": "row-" + str(index)}, alpha) for index in range(3)]
        for row in rows:
            self.assertIs(row["training_eligible"], False)
            self.assertIsNone(validate_row_binding(row, alpha))
        self.assertIsNone(validate_batch(rows, alpha))
        self.assertIsNone(validate_batch(rows, [alpha] * len(rows)))
        self.assertIsNone(validate_batch(rows))


class Group4OldDefaultMissingEvidenceTests(FourRejectionsBase):
    def test_missing_snapshot_key_fields_rejected(self):
        for field in ("repo", "commit", "blobs", "build_targets"):
            broken = make_snapshot(
                {"pkg-test": python_target_row(self.description)})
            del broken[field]
            with self.subTest(field=field):
                caught = self.assert_code(
                    "MISSING_FIELD",
                    lambda broken=broken: select_python(
                        self.registry, broken, "pkg/a.py", "pkg-test"))
                self.assertIn(field, caught.details.get("missing", []))

        broken = make_snapshot({"pkg-test": python_target_row(self.description)})
        del broken["blobs"]["pkg/a.py"]
        caught = self.assert_code(
            "MISSING_FIELD",
            lambda: select_python(self.registry, broken, "pkg/a.py", "pkg-test"))
        self.assertIn("pkg/a.py", caught.details.get("missing", []))

    def test_missing_build_target_and_evidence_rejected(self):
        orphan = make_snapshot({})
        orphan["blobs"]["pkg/a.py"] = _blob_sha("pkg/a.py")
        caught = self.assert_code(
            "MISSING_FIELD",
            lambda: select_python(self.registry, orphan, "pkg/a.py", None))
        self.assertIn("build_target", caught.details.get("missing", []))
        self.assertEqual(caught.details.get("candidates"), [])

        self.assert_code(
            "TARGET_NOT_FOUND",
            lambda: select_python(self.registry, self.snapshot,
                                  "pkg/a.py", "no-such-target"))

        row = python_target_row(self.description)
        del row["evidence_refs"]
        caught = self.assert_code(
            "MISSING_FIELD",
            lambda: select_python(self.registry,
                                  make_snapshot({"pkg-test": row}),
                                  "pkg/a.py", "pkg-test"))
        self.assertIn("evidence_refs", caught.details.get("missing", []))

        empty_evidence = make_snapshot(
            {"pkg-test": python_target_row(self.description, evidence_refs=[])})
        caught = self.assert_code(
            "EVIDENCE_INSUFFICIENT",
            lambda: select_python(self.registry, empty_evidence, "pkg/a.py",
                                  "pkg-test"))
        self.assertEqual(caught.details.get("build_target"), "pkg-test")

        no_membership = make_snapshot(
            {"pkg-test": python_target_row(self.description, paths=[])})
        no_membership["blobs"]["pkg/a.py"] = _blob_sha("pkg/a.py")
        self.assert_code(
            "EVIDENCE_INSUFFICIENT",
            lambda: select_python(self.registry, no_membership, "pkg/a.py",
                                  "pkg-test"))

    def test_unbound_rows_rejected_missing_binding(self):
        caught = self.assert_code(
            "MISSING_BINDING",
            lambda: validate_row_binding({"id": "unbound"}, self.selection))
        self.assertIn(BINDING_FIELD, caught.details.get("missing", []))

        caught = self.assert_code(
            "MISSING_BINDING",
            lambda: validate_batch(
                [{"id": "unbound", "training_eligible": False}]))
        self.assertEqual(caught.details.get("row_index"), 0)
        self.assertIn(BINDING_FIELD, caught.details.get("missing", []))

    def test_no_python_default_fallback_selection(self):
        full = make_snapshot({"pkg-test": python_target_row(self.description)})
        fresh = Registry()
        caught = self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_python(fresh, full, "pkg/a.py", "pkg-test"))
        self.assertEqual(caught.details.get("profile_id"), "python-3.12")
        self.assertEqual(caught.details.get("revision"), 3)

    def test_positive_control_full_evidence_passes(self):
        self.assertEqual(self.selection.profile_id, "python-3.12")
        self.assertEqual(self.selection.language_version, "3.12")
        row = bind_row({"id": "full-evidence"}, self.selection)
        self.assertIs(row["training_eligible"], False)
        self.assertIsNone(validate_row_binding(row, self.selection))
        self.assertIsNone(validate_batch([row], self.selection))
        self.assertIsNone(validate_batch([row]))


if __name__ == "__main__":
    unittest.main()
