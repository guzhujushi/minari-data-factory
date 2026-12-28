"""Offline deterministic tests for P0-02b Python adapter and row binding.

These tests never touch the network, model/teacher APIs, ``.env``, secrets, or
``reports/data_factory/runs/``.  Every bound row asserts
``training_eligible=False`` and no frozen BIR/BCS/lw wire format is changed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from data_factory.common.schema import digest
from data_factory.language_adapters.python import (
    ADAPTER_ID,
    CAPABILITIES,
    DEFAULT_RULES_PATH,
    LANGUAGE,
    LANGUAGE_VERSION,
    build_python_snapshot,
    load_python_rules,
    python_profile_description,
    register_python_profile,
    select_python,
)
from data_factory.profile_binding import (
    BINDING_FIELD,
    BINDING_FIELDS,
    bind_row,
    validate_batch,
    validate_row_binding,
)
from data_factory.profile_registry import (
    ProfileDescription,
    ProfileRegistryError,
    Registry,
    Selection,
)

ROOT = Path(__file__).resolve().parents[1]
RULES_PATH = ROOT / "behavior_proto" / "data" / "python-3.12.json"
RULES_BYTES = RULES_PATH.read_bytes()
RULES_DATA = json.loads(RULES_BYTES.decode("utf-8"))
RULES_SHA256 = hashlib.sha256(RULES_BYTES).hexdigest()
PROFILE_REF_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,47}\Z")


def make_snapshot(description, *, build_digest="1" * 64,
                  toolchain_version="CPython 3.12.16",
                  language_version=None, scope_ref="scope:pkg-test",
                  build_ref="manifest:pkg-test"):
    target = {
        "paths": ["pkg/a.py"],
        "profile_id": description.profile_id,
        "revision": description.revision,
        "language": description.language,
        "language_version": (description.language_version
                             if language_version is None else language_version),
        "toolchain_version": toolchain_version,
        "dependency_digest": "d" * 64,
        "build_digest": build_digest,
        "rules_digest": description.rules_digest,
        "scope_ref": scope_ref,
        "build_ref": build_ref,
        "evidence_refs": ["manifest:pkg-test", "lock:pkg-test"],
    }
    return {
        "repo": "repo:fixture",
        "commit": "c" * 40,
        "blobs": {"pkg/a.py": "b" * 64, "pkg/b.py": "e" * 64},
        "build_targets": {"pkg-test": target},
    }


class PythonAdapterBindingTests(unittest.TestCase):
    def setUp(self):
        self.description = python_profile_description()
        self.registry = Registry()
        register_python_profile(self.registry)
        self.snapshot = make_snapshot(self.description)
        self.selection = select_python(
            self.registry, self.snapshot, "pkg/a.py", "pkg-test")

    def assert_code(self, code, fn):
        with self.assertRaises(ProfileRegistryError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception.message, str)
        self.assertIsInstance(caught.exception.details, dict)
        return caught.exception

    # ------------------------------------------------------------------
    # Python ProfileDescription derivation and zero-default registration

    def test_python_profile_description_derives_from_rules_file(self):
        self.assertEqual(self.description.profile_id, RULES_DATA["id"])
        self.assertEqual(self.description.revision, RULES_DATA["revision"])
        self.assertEqual(self.description.rules_digest, RULES_SHA256)
        self.assertRegex(self.description.rules_digest, r"^[0-9a-f]{64}$")
        self.assertEqual(self.description.language, LANGUAGE)
        self.assertEqual(self.description.language_version, LANGUAGE_VERSION)
        self.assertEqual(self.description.adapter, ADAPTER_ID)
        self.assertEqual(self.description.capabilities, CAPABILITIES)
        self.assertEqual(self.description, python_profile_description())
        self.assertEqual(load_python_rules(), RULES_DATA)
        self.assertTrue(DEFAULT_RULES_PATH.is_file())
        self.assertEqual(DEFAULT_RULES_PATH, RULES_PATH)

    def test_rules_digest_is_raw_file_bytes_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            reformatted = Path(tmp) / "python-3.12.json"
            payload = json.dumps(RULES_DATA, indent=2, sort_keys=True).encode("utf-8")
            reformatted.write_bytes(payload)
            derived = python_profile_description(rules_path=reformatted)
            self.assertEqual(derived.profile_id, RULES_DATA["id"])
            self.assertEqual(derived.revision, RULES_DATA["revision"])
            self.assertEqual(derived.rules_digest, hashlib.sha256(payload).hexdigest())
            self.assertNotEqual(derived.rules_digest, self.description.rules_digest)

            changed_data = copy.deepcopy(RULES_DATA)
            changed_data["rules"]["PY.BIND"][0] += " (changed)"
            changed = Path(tmp) / "changed.json"
            changed_bytes = json.dumps(changed_data).encode("utf-8")
            changed.write_bytes(changed_bytes)
            changed_desc = python_profile_description(rules_path=changed)
            self.assertEqual(changed_desc.rules_digest,
                             hashlib.sha256(changed_bytes).hexdigest())
            self.assertNotEqual(changed_desc.rules_digest, self.description.rules_digest)

    def test_missing_or_invalid_rules_identity_rejected_without_fallback(self):
        cases = [
            ({"revision": 3}, "MISSING_FIELD", "id"),
            ({"id": "python-3.12"}, "MISSING_FIELD", "revision"),
            ({"id": "", "revision": 3}, "MISSING_FIELD", "id"),
            ({"id": "python-3.12", "revision": 0}, "INVALID_REVISION", None),
            ({"id": "python-3.12", "revision": True}, "INVALID_REVISION", None),
            ({"id": "python-3.12", "revision": "3"}, "INVALID_REVISION", None),
            ({"id": " python-3.12", "revision": 3}, "INVALID_FIELD", None),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for index, (payload, code, missing_field) in enumerate(cases):
                path = Path(tmp) / f"case-{index}.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.subTest(index=index, payload=payload):
                    caught = self.assert_code(
                        code, lambda path=path: python_profile_description(rules_path=path))
                    if missing_field is not None:
                        self.assertIn(missing_field, caught.details.get("missing", []))

            invalid_json = Path(tmp) / "invalid.json"
            invalid_json.write_text("{not json", encoding="utf-8")
            self.assert_code("INVALID_FIELD",
                             lambda: python_profile_description(rules_path=invalid_json))

            duplicate = Path(tmp) / "duplicate.json"
            duplicate.write_text(
                '{"id":"python-3.12","id":"python-3.12","revision":3}',
                encoding="utf-8")
            self.assert_code("INVALID_FIELD",
                             lambda: python_profile_description(rules_path=duplicate))

            missing_path = Path(tmp) / "missing.json"
            self.assert_code("MISSING_FIELD",
                             lambda: python_profile_description(rules_path=missing_path))

        self.assert_code(
            "INVALID_PROFILE",
            lambda: python_profile_description(capabilities=()))
        self.assert_code(
            "INVALID_PROFILE",
            lambda: python_profile_description(capabilities="types"))
        self.assert_code(
            "INVALID_PROFILE",
            lambda: python_profile_description(capabilities=(["types"],)))

    def test_explicit_registration_required_and_extension_never_decides(self):
        unregistered = Registry()
        self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_python(unregistered, self.snapshot, "pkg/a.py", "pkg-test"))

        description = register_python_profile(unregistered)
        self.assertEqual(description, self.description)
        self.assertIsInstance(description, ProfileDescription)
        self.assert_code(
            "DUPLICATE_PROFILE",
            lambda: register_python_profile(unregistered))

        selected = select_python(unregistered, self.snapshot, "pkg/a.py", "pkg-test")
        self.assertEqual(
            select_python(unregistered, self.snapshot, "pkg/a.py", "pkg-test", "Python"),
            selected)
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: select_python(
                unregistered, self.snapshot, "pkg/a.py", "pkg-test", "Rust"))
        self.assertIsInstance(selected, Selection)
        self.assertEqual(selected.profile_id, self.description.profile_id)
        self.assertEqual(selected.revision, self.description.revision)
        self.assertEqual(selected.rules_digest, self.description.rules_digest)
        self.assertEqual(selected.language, LANGUAGE)
        self.assertEqual(selected.language_version, "3.12")
        self.assertEqual(selected.toolchain_version, "CPython 3.12.16")
        self.assertNotEqual(selected.language_version, selected.toolchain_version)
        self.assertEqual(selected.target_path, "pkg/a.py")
        self.assertEqual(selected.build_target, "pkg-test")
        self.assertFalse(selected.to_dict()["training_eligible"])

        # Extension alone never selects a build target: no explicit target is
        # rejected, no target membership is rejected, and no evidence is rejected.
        details = self.assert_code(
            "MISSING_FIELD",
            lambda: select_python(self.registry, self.snapshot, "pkg/a.py", None)).details
        self.assertIn("build_target", details.get("missing", []))

        no_targets = make_snapshot(self.description)
        no_targets["build_targets"] = {}
        details = self.assert_code(
            "MISSING_FIELD",
            lambda: select_python(self.registry, no_targets, "pkg/a.py", None)).details
        self.assertIn("build_target", details.get("missing", []))

        no_membership = make_snapshot(self.description)
        no_membership["build_targets"]["pkg-test"]["paths"] = []
        self.assert_code(
            "EVIDENCE_INSUFFICIENT",
            lambda: select_python(self.registry, no_membership, "pkg/a.py", "pkg-test"))

        no_evidence = make_snapshot(self.description)
        no_evidence["build_targets"]["pkg-test"]["evidence_refs"] = []
        self.assert_code(
            "EVIDENCE_INSUFFICIENT",
            lambda: select_python(self.registry, no_evidence, "pkg/a.py", "pkg-test"))

        self.assert_code(
            "TARGET_NOT_FOUND",
            lambda: select_python(
                self.registry, self.snapshot, "pkg/a.py", "missing-target"))

        # CPython patch version must not impersonate the language version.
        wrong_language_version = make_snapshot(
            self.description, language_version="3.12.16")
        caught = self.assert_code(
            "PROFILE_MISMATCH",
            lambda: select_python(
                self.registry, wrong_language_version, "pkg/a.py", "pkg-test"))
        self.assertEqual(caught.details.get("field"), "language_version")

    def test_missing_snapshot_evidence_and_build_fields_rejected(self):
        for field in ("repo", "commit", "blobs", "build_targets"):
            broken = make_snapshot(self.description)
            del broken[field]
            with self.subTest(field=field):
                caught = self.assert_code(
                    "MISSING_FIELD",
                    lambda broken=broken: select_python(
                        self.registry, broken, "pkg/a.py", "pkg-test"))
                self.assertIn(field, caught.details.get("missing", []))

        missing_blob = make_snapshot(self.description)
        del missing_blob["blobs"]["pkg/a.py"]
        self.assert_code(
            "MISSING_FIELD",
            lambda: select_python(self.registry, missing_blob, "pkg/a.py", "pkg-test"))

        required_target_fields = (
            "paths", "profile_id", "revision", "language", "language_version",
            "toolchain_version", "dependency_digest", "build_digest",
            "rules_digest", "scope_ref", "build_ref", "evidence_refs",
        )
        for field in required_target_fields:
            broken = make_snapshot(self.description)
            del broken["build_targets"]["pkg-test"][field]
            with self.subTest(target_field=field):
                self.assert_code(
                    "MISSING_FIELD",
                    lambda broken=broken: select_python(
                        self.registry, broken, "pkg/a.py", "pkg-test"))

        self.assert_code("INVALID_FIELD", lambda: build_python_snapshot([]))
        bad_blobs = make_snapshot(self.description)
        bad_blobs["blobs"] = []
        self.assert_code("INVALID_FIELD",
                         lambda: build_python_snapshot(bad_blobs))

        source = make_snapshot(self.description)
        source_before = copy.deepcopy(source)
        built = build_python_snapshot(source)
        self.assertEqual(source, source_before)
        self.assertEqual(set(built), {"repo", "commit", "blobs", "build_targets"})
        self.assertIsNot(built, source)
        self.assertIsNot(built["blobs"], source["blobs"])
        self.assertIsNot(built["build_targets"], source["build_targets"])
        self.assertNotIn(BINDING_FIELD, source)

    def test_executable_config_rejected_without_execution(self):
        calls = []

        def boom():
            calls.append("called")
            raise AssertionError("repository callable must never execute")

        with_plugin = make_snapshot(self.description)
        with_plugin["build_targets"]["pkg-test"]["plugin_path"] = "evil.module"
        self.assert_code(
            "EXECUTABLE_CONFIG",
            lambda: select_python(
                self.registry, with_plugin, "pkg/a.py", "pkg-test"))

        with_callable = make_snapshot(self.description)
        with_callable["callable_factory"] = boom
        self.assert_code(
            "EXECUTABLE_CONFIG",
            lambda: select_python(
                self.registry, with_callable, "pkg/a.py", "pkg-test"))
        self.assertEqual(calls, [])

        nested_callable = make_snapshot(self.description)
        nested_callable["metadata"] = {"nested": {"entry_point": boom}}
        self.assert_code(
            "EXECUTABLE_CONFIG",
            lambda: build_python_snapshot(nested_callable))
        self.assertEqual(calls, [])

    def test_isolated_import_blocking_repository_modules(self):
        script = '''
import sys

class BlockRepositoryModules:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "behavior_proto" or fullname.startswith("behavior_proto."):
            raise AssertionError("repository module import attempted: " + fullname)
        return None

sys.meta_path.insert(0, BlockRepositoryModules())

from data_factory.profile_registry import Registry
from data_factory.language_adapters.python import register_python_profile, select_python
from data_factory.profile_binding import bind_row, validate_row_binding

registry = Registry()
description = register_python_profile(registry)
snapshot = {
    "repo": "repo:subprocess",
    "commit": "c" * 40,
    "blobs": {"pkg/a.py": "b" * 64},
    "build_targets": {
        "pkg-test": {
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
            "evidence_refs": ["manifest:pkg-test"],
        }
    },
}
selection = select_python(registry, snapshot, "pkg/a.py", "pkg-test")
row = bind_row({"id": "subprocess-row"}, selection)
validate_row_binding(row, selection)
print("OK")
'''
        flags = ["-B"] + (["-O"] if sys.flags.optimize else [])
        result = subprocess.run(
            [sys.executable, *flags, "-c", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "OK")

    # ------------------------------------------------------------------
    # Selection and per-row binding

    def test_selection_fields_and_profile_ref_are_selection_derived(self):
        selected = self.selection
        expected_ref = "p" + digest([
            selected.profile_id, selected.revision, selected.rules_digest])[:32]
        self.assertEqual(selected.profile_ref, expected_ref)
        self.assertRegex(selected.profile_ref, PROFILE_REF_RE)
        expected_digest = digest({
            key: value for key, value in vars(selected).items()
            if key != "selection_digest"
        })
        self.assertEqual(selected.selection_digest, expected_digest)
        exported = selected.to_dict()
        self.assertIs(exported["training_eligible"], False)
        self.assertEqual(exported["language_version"], "3.12")
        self.assertEqual(exported["toolchain_version"], "CPython 3.12.16")

    def test_bind_row_returns_new_row_with_exact_sidecar_and_false_training_flag(self):
        row = {
            "id": "row-1",
            "profile": "pExistingLwProfile",
            "scope": "scope:lw",
            "payload": {"nested": [1, 2, 3]},
            "training_eligible": True,
        }
        original = copy.deepcopy(row)
        bound = bind_row(row, self.selection)

        self.assertIsNot(bound, row)
        self.assertEqual(row, original)
        self.assertNotIn(BINDING_FIELD, row)
        self.assertIs(bound["training_eligible"], False)
        self.assertEqual(bound["profile"], "pExistingLwProfile")
        self.assertEqual(bound["scope"], "scope:lw")
        self.assertEqual(bound["payload"], original["payload"])
        self.assertEqual(set(bound) - set(row), {BINDING_FIELD})
        self.assertIsNot(bound[BINDING_FIELD], row)

        expected_binding = {
            "selection_digest": self.selection.selection_digest,
            "profile_ref": self.selection.profile_ref,
            "profile_id": self.selection.profile_id,
            "revision": self.selection.revision,
            "rules_digest": self.selection.rules_digest,
            "build_digest": self.selection.build_digest,
            "scope_ref": self.selection.scope_ref,
            "build_ref": self.selection.build_ref,
        }
        self.assertEqual(bound[BINDING_FIELD], expected_binding)
        self.assertEqual(tuple(bound[BINDING_FIELD]), BINDING_FIELDS)
        self.assertIsNone(validate_row_binding(bound, self.selection))

        # Binding fields cannot come from a caller-supplied bare dict and a
        # Selection whose internal digest no longer matches is rejected.
        self.assert_code("INVALID_SELECTION",
                         lambda: bind_row({"id": "x"}, expected_binding))
        self.assert_code("INVALID_SELECTION",
                         lambda: bind_row({"id": "x"}, self.selection.to_dict()))
        forged = replace(self.selection, profile_id="python-forged")
        self.assert_code("INVALID_SELECTION",
                         lambda: bind_row({"id": "x"}, forged))

    def test_validate_row_binding_rejects_tampering_missing_and_cross_version(self):
        bound = bind_row({"id": "row-1"}, self.selection)
        self.assertIsNone(validate_row_binding(bound, self.selection))

        for field in BINDING_FIELDS:
            tampered = copy.deepcopy(bound)
            expected = self.selection.__dict__[field]
            if field == "revision":
                replacement = expected + 1
            elif field in ("selection_digest", "rules_digest", "build_digest"):
                replacement = ("0" * 64) if expected != "0" * 64 else ("1" * 64)
            else:
                replacement = expected + "-tampered"
            tampered[BINDING_FIELD][field] = replacement
            with self.subTest(tampered_field=field):
                caught = self.assert_code(
                    "BINDING_MISMATCH",
                    lambda tampered=tampered: validate_row_binding(
                        tampered, self.selection))
                self.assertEqual(caught.details.get("field"), field)
                self.assertIn(field, [item["field"] for item in caught.details["mismatches"]])

        missing_row = {"id": "row-1", "training_eligible": False}
        caught = self.assert_code(
            "MISSING_BINDING",
            lambda: validate_row_binding(missing_row, self.selection))
        self.assertIn(BINDING_FIELD, caught.details.get("missing", []))

        for field in BINDING_FIELDS:
            incomplete = copy.deepcopy(bound)
            del incomplete[BINDING_FIELD][field]
            with self.subTest(missing_field=field):
                caught = self.assert_code(
                    "MISSING_BINDING",
                    lambda incomplete=incomplete: validate_row_binding(
                        incomplete, self.selection))
                self.assertIn(field, caught.details.get("missing", []))

        extra = copy.deepcopy(bound)
        extra[BINDING_FIELD]["unexpected"] = "x"
        caught = self.assert_code(
            "BINDING_MISMATCH",
            lambda: validate_row_binding(extra, self.selection))
        self.assertEqual(caught.details.get("field"), BINDING_FIELD)

        non_mapping = copy.deepcopy(bound)
        non_mapping[BINDING_FIELD] = "not-a-mapping"
        self.assert_code(
            "BINDING_MISMATCH",
            lambda: validate_row_binding(non_mapping, self.selection))

        for flag in (None, True, 0):
            tampered_flag = copy.deepcopy(bound)
            if flag is None:
                del tampered_flag["training_eligible"]
            else:
                tampered_flag["training_eligible"] = flag
            with self.subTest(training_eligible=flag):
                caught = self.assert_code(
                    "BINDING_MISMATCH",
                    lambda tampered_flag=tampered_flag: validate_row_binding(
                        tampered_flag, self.selection))
                self.assertEqual(caught.details.get("field"), "training_eligible")

        # Cross-version: a valid Selection from a different build must reject.
        other_snapshot = make_snapshot(
            self.description, build_digest="2" * 64,
            scope_ref="scope:pkg-test-v2", build_ref="manifest:pkg-test-v2")
        other_selection = select_python(
            self.registry, other_snapshot, "pkg/a.py", "pkg-test")
        caught = self.assert_code(
            "BINDING_MISMATCH",
            lambda: validate_row_binding(bound, other_selection))
        mismatched_fields = {item["field"] for item in caught.details["mismatches"]}
        self.assertIn("selection_digest", mismatched_fields)
        self.assertIn("build_digest", mismatched_fields)
        self.assertIn("scope_ref", mismatched_fields)
        self.assertIn("build_ref", mismatched_fields)

        # A bool revision must not compare equal to an integer revision (True == 1).
        with tempfile.TemporaryDirectory() as tmp:
            revision_one = Path(tmp) / "revision-one.json"
            revision_one.write_text(
                json.dumps({"id": RULES_DATA["id"], "revision": 1}), encoding="utf-8")
            desc_one = python_profile_description(rules_path=revision_one)
            registry_one = Registry()
            register_python_profile(registry_one, rules_path=revision_one)
            snapshot_one = make_snapshot(desc_one)
            selection_one = select_python(
                registry_one, snapshot_one, "pkg/a.py", "pkg-test")
            bound_one = bind_row({"id": "rev1"}, selection_one)
            bound_one[BINDING_FIELD]["revision"] = True
            caught = self.assert_code(
                "BINDING_MISMATCH",
                lambda: validate_row_binding(bound_one, selection_one))
            self.assertEqual(caught.details.get("field"), "revision")

    def test_existing_profile_binding_is_preserved_or_rejected_never_overwritten(self):
        first = bind_row({"id": "row-1"}, self.selection)
        first_before = copy.deepcopy(first)
        second = bind_row(first, self.selection)
        self.assertIsNot(second, first)
        self.assertEqual(second, first)
        self.assertEqual(second[BINDING_FIELD], first[BINDING_FIELD])
        self.assertIsNot(second[BINDING_FIELD], first[BINDING_FIELD])
        self.assertEqual(first, first_before)

        # A valid existing binding is preserved even when training_eligible is
        # filled in by bind_row.
        without_flag = copy.deepcopy(first)
        del without_flag["training_eligible"]
        rebound = bind_row(without_flag, self.selection)
        self.assertEqual(rebound[BINDING_FIELD], first[BINDING_FIELD])
        self.assertIs(rebound["training_eligible"], False)

        # Conflicting existing binding is never silently overwritten.
        other_snapshot = make_snapshot(self.description, build_digest="2" * 64)
        other_selection = select_python(
            self.registry, other_snapshot, "pkg/a.py", "pkg-test")
        conflicting = bind_row({"id": "row-1"}, other_selection)
        snapshot_before = copy.deepcopy(conflicting)
        caught = self.assert_code(
            "BINDING_CONFLICT",
            lambda: bind_row(conflicting, self.selection))
        self.assertEqual(caught.details.get("cause"), "BINDING_MISMATCH")
        self.assertEqual(conflicting, snapshot_before)

        tampered = copy.deepcopy(first)
        tampered[BINDING_FIELD]["revision"] += 1
        self.assert_code(
            "BINDING_CONFLICT",
            lambda: bind_row(tampered, self.selection))

        extra = copy.deepcopy(first)
        extra[BINDING_FIELD]["extra"] = "not-allowed"
        self.assert_code(
            "BINDING_CONFLICT",
            lambda: bind_row(extra, self.selection))

        not_mapping = copy.deepcopy(first)
        not_mapping[BINDING_FIELD] = []
        self.assert_code(
            "BINDING_CONFLICT",
            lambda: bind_row(not_mapping, self.selection))

    # ------------------------------------------------------------------
    # Batch consistency

    def test_validate_batch_same_selection_passes_and_mixed_selection_rejects(self):
        rows = [bind_row({"id": f"row-{index}"}, self.selection) for index in range(3)]
        self.assertIsNone(validate_batch(rows, self.selection))
        self.assertIsNone(validate_batch(rows, [self.selection] * len(rows)))
        self.assertIsNone(validate_batch(rows))

        other_snapshot = make_snapshot(
            self.description, build_digest="2" * 64,
            scope_ref="scope:pkg-test-v2", build_ref="manifest:pkg-test-v2")
        other_selection = select_python(
            self.registry, other_snapshot, "pkg/a.py", "pkg-test")
        mixed = [
            bind_row({"id": "a"}, self.selection),
            bind_row({"id": "b"}, other_selection),
        ]

        caught = self.assert_code(
            "BATCH_MISMATCH",
            lambda: validate_batch(mixed, [self.selection, other_selection]))
        self.assertEqual(caught.details["mismatches"][0]["index"], 1)
        self.assertEqual(caught.details["mismatches"][0]["row_index"], 1)
        self.assertIn("build_digest", caught.details["mismatches"][0]["changed"])
        self.assertEqual(caught.details["baseline"]["build_digest"], "1" * 64)

        caught = self.assert_code("BATCH_MISMATCH", lambda: validate_batch(mixed))
        self.assertEqual(caught.details["mismatches"][0]["index"], 1)
        self.assertIn("build_digest", caught.details["mismatches"][0]["changed"])

        caught = self.assert_code(
            "BINDING_MISMATCH",
            lambda: validate_batch(mixed, self.selection))
        self.assertEqual(caught.details.get("row_index"), 1)

        tampered = copy.deepcopy(rows)
        tampered[1]["profile_binding"]["profile_ref"] = "pForged"
        caught = self.assert_code(
            "BINDING_MISMATCH",
            lambda: validate_batch(tampered, self.selection))
        self.assertEqual(caught.details.get("row_index"), 1)
        self.assertEqual(caught.details.get("field"), "profile_ref")

        self.assert_code("INVALID_BATCH", lambda: validate_batch([], self.selection))
        self.assert_code(
            "INVALID_BATCH",
            lambda: validate_batch(rows, [self.selection]))
        self.assert_code(
            "INVALID_SELECTION",
            lambda: validate_batch(rows, [self.selection, "not-selection", self.selection]))
        self.assert_code(
            "INVALID_ROW",
            lambda: validate_batch([rows[0], "not-a-row"], self.selection))


if __name__ == "__main__":
    unittest.main()
