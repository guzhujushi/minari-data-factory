"""Offline deterministic tests for the P1 Go adapter and row evidence binding.

Basis: docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md Go section and
§5 toolchain table. These tests never touch the network, teacher APIs, ``.env``,
secrets, or ``reports/data_factory/runs/``. Fake `go` scripts exercise injected
degradation and subprocess/JSON plumbing; the real-toolchain test runs
unconditionally against an installed Go 1.26 and never skips.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from data_factory.common.schema import digest
from data_factory.language_adapters import go as go_adapter
from data_factory.language_adapters.go import (
    ADAPTER_ID,
    CAPABILITIES,
    GO_EVIDENCE_FIELD,
    GO_EVIDENCE_FIELDS,
    LANGUAGE,
    LANGUAGE_VERSION,
    bind_go_row,
    build_go_snapshot,
    check_go_build_tags,
    check_go_defer_first_error,
    check_go_deterministic_order,
    check_go_map_lookup,
    check_go_slice_writeback,
    check_go_typed_nil,
    describe_go_type,
    evaluate_go_semantics,
    go_profile_description,
    load_go_rules,
    probe_go_toolchain,
    register_go_profile,
    select_go,
    validate_go_batch,
    validate_go_build_target,
    validate_go_row_binding,
    verify_go_package,
)
from data_factory.profile_binding import BINDING_FIELD, BINDING_FIELDS
from data_factory.profile_registry import (
    ProfileDescription,
    ProfileRegistryError,
    Registry,
    Selection,
)

ROOT = Path(__file__).resolve().parents[1]


def make_go_target(description, **overrides):
    row = {
        "paths": ["svc/main.go"],
        "profile_id": description.profile_id,
        "revision": description.revision,
        "language": description.language,
        "language_version": description.language_version,
        "toolchain_version": "go1.26.0",
        "dependency_digest": "d" * 64,
        "build_digest": "1" * 64,
        "rules_digest": description.rules_digest,
        "scope_ref": "scope:svc-go",
        "build_ref": "manifest:svc-go",
        "evidence_refs": ["manifest:svc-go", "lock:svc-go"],
        "goos": "linux",
        "goarch": "amd64",
        "build_tags": ["taglocked"],
        "cgo_enabled": False,
        "replace_locked": True,
    }
    row.update(overrides)
    return row


def make_snapshot(description, *, extra_targets=None, **overrides):
    targets = {"svc-go": make_go_target(description, **overrides)}
    if extra_targets:
        targets.update(extra_targets)
    blobs = {}
    for target in targets.values():
        for path in target.get("paths", []):
            blobs.setdefault(path, hashlib.sha256(path.encode()).hexdigest())
    blobs.setdefault("svc/main.go", hashlib.sha256(b"svc/main.go").hexdigest())
    blobs.setdefault("pkg/a.py", hashlib.sha256(b"pkg/a.py").hexdigest())
    return {
        "repo": "repo:fixture",
        "commit": "c" * 40,
        "blobs": blobs,
        "build_targets": targets,
    }


def base_rules():
    return copy.deepcopy(load_go_rules())


class GoAdapterTestBase(unittest.TestCase):
    def setUp(self):
        self.description = go_profile_description()
        self.registry = Registry()
        register_go_profile(self.registry)
        self.snapshot = make_snapshot(self.description)
        self.selection = select_go(
            self.registry, self.snapshot, "svc/main.go", "svc-go")

    def assert_code(self, code, fn):
        with self.assertRaises(ProfileRegistryError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception.message, str)
        self.assertIsInstance(caught.exception.details, dict)
        return caught.exception



class GoProfileRulesTests(GoAdapterTestBase):
    def test_profile_description_derives_from_embedded_rules(self):
        rules = load_go_rules()
        self.assertEqual(rules["id"], "go-1.26")
        self.assertEqual(rules["revision"], 1)
        self.assertEqual(rules["language"], "Go")
        self.assertEqual(rules["language_version"], "1.26")
        self.assertIn("int32", rules["types"])
        self.assertIn("slice", rules["types"])
        self.assertIn("GO1_map_lookup", rules["semantics"])
        self.assertIn("GO6_build_tags", rules["semantics"])
        self.assertEqual(self.description.profile_id, "go-1.26")
        self.assertEqual(self.description.revision, 1)
        self.assertEqual(self.description.language, LANGUAGE)
        self.assertEqual(self.description.language_version, LANGUAGE_VERSION)
        self.assertEqual(self.description.adapter, ADAPTER_ID)
        self.assertEqual(self.description.capabilities, CAPABILITIES)
        expected = hashlib.sha256(
            go_adapter._EMBEDDED_GO_RULES_BYTES).hexdigest()
        self.assertEqual(self.description.rules_digest, expected)
        self.assertEqual(self.description, go_profile_description())

    def test_external_rules_digest_and_identity_rejections(self):
        rules = base_rules()
        with tempfile.TemporaryDirectory() as tmp:
            reformatted = Path(tmp) / "go-rules.json"
            payload = json.dumps(rules, indent=2, sort_keys=True).encode()
            reformatted.write_bytes(payload)
            derived = go_profile_description(rules_path=reformatted)
            self.assertEqual(derived.profile_id, rules["id"])
            self.assertEqual(derived.revision, rules["revision"])
            self.assertEqual(derived.rules_digest,
                             hashlib.sha256(payload).hexdigest())
            self.assertNotEqual(derived.rules_digest,
                                self.description.rules_digest)

            cases = [
                ({"revision": 1}, "MISSING_FIELD", "id"),
                ({"id": "go-1.26"}, "MISSING_FIELD", "revision"),
                ({"id": "", "revision": 1}, "MISSING_FIELD", "id"),
                ({"id": "go-1.26", "revision": 0}, "INVALID_REVISION", None),
                ({"id": "go-1.26", "revision": True}, "INVALID_REVISION", None),
                ({"id": "go-1.26", "revision": "1"}, "INVALID_REVISION", None),
                ({"id": " go-1.26", "revision": 1}, "INVALID_FIELD", None),
            ]
            for index, (payload, code, missing_field) in enumerate(cases):
                path = Path(tmp) / f"bad-{index}.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.subTest(index=index, payload=payload):
                    caught = self.assert_code(
                        code, lambda path=path:
                        go_profile_description(rules_path=path))
                    if missing_field is not None:
                        self.assertIn(
                            missing_field, caught.details.get("missing", []))

            invalid_json = Path(tmp) / "invalid.json"
            invalid_json.write_text("{not json", encoding="utf-8")
            self.assert_code("INVALID_FIELD", lambda: go_profile_description(
                rules_path=invalid_json))
            duplicate = Path(tmp) / "duplicate.json"
            duplicate.write_text(
                '{"id":"go-1.26","id":"go-1.26","revision":1}',
                encoding="utf-8")
            self.assert_code("INVALID_FIELD", lambda: go_profile_description(
                rules_path=duplicate))
            self.assert_code("MISSING_FIELD", lambda: go_profile_description(
                rules_path=Path(tmp) / "missing.json"))

            wrong_language = base_rules()
            wrong_language["language"] = "Python"
            path = Path(tmp) / "python-language.json"
            path.write_text(json.dumps(wrong_language), encoding="utf-8")
            caught = self.assert_code("PROFILE_MISMATCH", lambda:
                go_profile_description(rules_path=path))
            self.assertEqual(caught.details.get("field"), "language")

    def test_missing_tables_rejected_without_python_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            no_types = base_rules()
            del no_types["types"]
            path = Path(tmp) / "no-types.json"
            path.write_text(json.dumps(no_types), encoding="utf-8")
            self.assert_code("GO_TYPE_TABLE_MISSING", lambda:
                go_profile_description(rules_path=path))
            self.assert_code("GO_TYPE_TABLE_MISSING", lambda:
                describe_go_type("int32", rules=no_types))
            self.assert_code("GO_TYPE_TABLE_MISSING", lambda:
                describe_go_type("bool", rules=no_types))

            no_semantics = base_rules()
            del no_semantics["semantics"]
            path = Path(tmp) / "no-semantics.json"
            path.write_text(json.dumps(no_semantics), encoding="utf-8")
            self.assert_code("GO_RULE_TABLE_MISSING", lambda:
                go_profile_description(rules_path=path))

            missing_rule = base_rules()
            del missing_rule["semantics"]["GO4_defer_first_error"]
            path = Path(tmp) / "missing-rule.json"
            path.write_text(json.dumps(missing_rule), encoding="utf-8")
            self.assert_code("GO_RULE_UNKNOWN", lambda:
                go_profile_description(rules_path=path))

            no_toolchain = base_rules()
            del no_toolchain["toolchain"]
            path = Path(tmp) / "no-toolchain.json"
            path.write_text(json.dumps(no_toolchain), encoding="utf-8")
            self.assert_code("MISSING_FIELD", lambda:
                go_profile_description(rules_path=path))

        python_rules = ROOT / "behavior_proto" / "data" / "python-3.12.json"
        self.assert_code("GO_TYPE_TABLE_MISSING", lambda:
            go_profile_description(rules_path=python_rules))
        self.assert_code("GO_TYPE_TABLE_MISSING", lambda:
            describe_go_type("int", rules=json.loads(
                python_rules.read_text(encoding="utf-8"))))

    def test_explicit_registration_and_never_python_fallback(self):
        unregistered = Registry()
        self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_go(unregistered, self.snapshot, "svc/main.go", "svc-go"))
        description = register_go_profile(unregistered)
        self.assertEqual(description, self.description)
        self.assertIsInstance(description, ProfileDescription)
        self.assert_code(
            "DUPLICATE_PROFILE",
            lambda: register_go_profile(unregistered))
        selected = select_go(
            unregistered, self.snapshot, "svc/main.go", "svc-go")
        self.assertIsInstance(selected, Selection)
        self.assertEqual(selected.language, "Go")
        self.assertEqual(selected.language_version, "1.26")
        self.assertEqual(selected.toolchain_version, "go1.26.0")
        self.assertEqual(selected.target_path, "svc/main.go")
        self.assertEqual(selected.build_target, "svc-go")
        self.assertEqual(
            selected.profile_ref,
            "p" + digest([selected.profile_id, selected.revision,
                          selected.rules_digest])[:32])
        self.assertEqual(
            selected.selection_digest,
            digest({key: value for key, value in vars(selected).items()
                    if key != "selection_digest"}))
        self.assertFalse(selected.to_dict()["training_eligible"])

        details = self.assert_code(
            "MISSING_FIELD",
            lambda: select_go(self.registry, self.snapshot, "svc/main.go", None)
        ).details
        self.assertIn("build_target", details.get("missing", []))
        self.assert_code(
            "TARGET_NOT_FOUND",
            lambda: select_go(self.registry, self.snapshot, "svc/main.go",
                              "missing-target"))
        no_membership = make_snapshot(self.description, paths=[])
        self.assert_code(
            "EVIDENCE_INSUFFICIENT",
            lambda: select_go(self.registry, no_membership, "svc/main.go",
                              "svc-go"))
        no_evidence = make_snapshot(self.description, evidence_refs=[])
        self.assert_code(
            "EVIDENCE_INSUFFICIENT",
            lambda: select_go(self.registry, no_evidence, "svc/main.go",
                              "svc-go"))

        python_desc = ProfileDescription(
            "python-3.12", 3, "Python", "3.12", "a" * 64, "PythonAdapter",
            ("types", "scope"))
        python_target = {
            "paths": ["pkg/a.py"], "profile_id": "python-3.12",
            "revision": 3, "language": "Python", "language_version": "3.12",
            "toolchain_version": "CPython 3.12.16",
            "dependency_digest": "d" * 64, "build_digest": "2" * 64,
            "rules_digest": "a" * 64, "scope_ref": "scope:py",
            "build_ref": "manifest:py", "evidence_refs": ["manifest:py"],
        }
        both = Registry()
        register_go_profile(both)
        both.register(python_desc)
        mixed = make_snapshot(
            self.description, extra_targets={"pkg-py": python_target})
        caught = self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: select_go(both, mixed, "pkg/a.py", "pkg-py"))
        self.assertEqual(caught.details.get("repository_language"), "Python")
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: select_go(both, self.snapshot, "svc/main.go", "svc-go",
                              requested_language="Python"))
        spoofed = make_snapshot(self.description, language="Python")
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: select_go(both, spoofed, "svc/main.go", "svc-go",
                              requested_language="Python"))
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: select_go(both, spoofed, "svc/main.go", "svc-go"))

        calls = []

        def boom():
            calls.append("called")
            raise AssertionError("repository callable must never execute")

        with_plugin = make_snapshot(self.description)
        with_plugin["build_targets"]["svc-go"]["plugin_path"] = "evil"
        self.assert_code(
            "EXECUTABLE_CONFIG",
            lambda: select_go(self.registry, with_plugin, "svc/main.go",
                              "svc-go"))
        with_callable = make_snapshot(self.description)
        with_callable["callable_factory"] = boom
        self.assert_code(
            "EXECUTABLE_CONFIG",
            lambda: select_go(self.registry, with_callable, "svc/main.go",
                              "svc-go"))
        self.assertEqual(calls, [])


class GoBuildTargetTests(GoAdapterTestBase):
    def test_go_build_locks_rejected_when_missing_or_unsafe(self):
        target = make_go_target(self.description)
        for field in ("goos", "goarch", "build_tags", "cgo_enabled",
                      "replace_locked", "toolchain_version"):
            broken = copy.deepcopy(target)
            del broken[field]
            with self.subTest(missing=field):
                caught = self.assert_code(
                    "MISSING_FIELD",
                    lambda broken=broken: validate_go_build_target(broken))
                self.assertIn(field, caught.details.get("missing", []))

        cgo = make_go_target(self.description, cgo_enabled=True)
        self.assert_code("GO_CGO_UNSUPPORTED",
                         lambda: validate_go_build_target(cgo))
        replace = make_go_target(self.description, replace_locked=False)
        self.assert_code("GO_UNLOCKED_REPLACE",
                         lambda: validate_go_build_target(replace))
        for bad_tags in ("tag", ["a", "a"], None):
            broken = make_go_target(self.description, build_tags=bad_tags)
            with self.subTest(bad_tags=bad_tags):
                if bad_tags is None:
                    self.assert_code(
                        "MISSING_FIELD",
                        lambda broken=broken: validate_go_build_target(broken))
                else:
                    self.assert_code(
                        "INVALID_FIELD",
                        lambda broken=broken: validate_go_build_target(broken))
        for bad_toolchain in ("go1.25.0", "go1.27.0", "go1.260", "1.26.5"):
            broken = make_go_target(
                self.description, toolchain_version=bad_toolchain)
            with self.subTest(toolchain=bad_toolchain):
                caught = self.assert_code(
                    "GO_TOOLCHAIN_MISMATCH",
                    lambda broken=broken: validate_go_build_target(broken))
                self.assertEqual(caught.details.get("actual"), bad_toolchain)

        no_tags = make_go_target(self.description, build_tags=[])
        facts = validate_go_build_target(no_tags)
        self.assertEqual(facts["build_tags"], [])
        self.assertFalse(facts["cgo_enabled"])
        self.assertTrue(facts["replace_locked"])
        exact = make_go_target(self.description, toolchain_version="go1.26")
        self.assertEqual(
            validate_go_build_target(exact)["toolchain_version"], "go1.26")

    def test_snapshot_missing_and_executable_config_rejected(self):
        for field in ("repo", "commit", "blobs", "build_targets"):
            broken = make_snapshot(self.description)
            del broken[field]
            with self.subTest(field=field):
                caught = self.assert_code(
                    "MISSING_FIELD",
                    lambda broken=broken: build_go_snapshot(broken))
                self.assertIn(field, caught.details.get("missing", []))
        self.assert_code("INVALID_FIELD", lambda: build_go_snapshot([]))
        bad = make_snapshot(self.description)
        bad["blobs"] = []
        self.assert_code("INVALID_FIELD", lambda: build_go_snapshot(bad))
        source = make_snapshot(self.description)
        before = copy.deepcopy(source)
        built = build_go_snapshot(source)
        self.assertEqual(source, before)
        self.assertIsNot(built, source)
        self.assertIsNot(built["blobs"], source["blobs"])
        self.assertIsNot(built["build_targets"], source["build_targets"])


class GoTypeTableTests(GoAdapterTestBase):
    def test_explicit_type_table_describe(self):
        int32 = describe_go_type("int32")
        self.assertEqual(int32["domain"], "int32")
        self.assertEqual(int32["match"], "strict")
        self.assertIn("explicit_conversion", int32["traits"])
        rules = load_go_rules()
        self.assertEqual(rules["types"]["int32"]["width"], 32)
        self.assertEqual(rules["types"]["int64"]["width"], 64)
        self.assertEqual(rules["types"]["int"]["width"], "target")
        self.assertIn("distinct_from_int", rules["types"]["bool"]["traits"])
        self.assertIn("shares_backing_array",
                      rules["types"]["slice"]["traits"])
        self.assertIn("iteration_order_unspecified",
                      rules["types"]["map"]["traits"])
        self.assertIn("typed_nil_non_nil",
                      rules["types"]["interface"]["traits"])
        self.assertTrue(describe_go_type("interface")["nullable"])
        self.assertTrue(describe_go_type("error")["nullable"])
        self.assertFalse(describe_go_type("int32")["nullable"])

    def test_unknown_type_or_missing_table_rejected_never_python(self):
        for unknown in ("python:int", "MyDefinedInt", "Int32", "float32"):
            with self.subTest(unknown=unknown):
                caught = self.assert_code(
                    "GO_TYPE_UNKNOWN",
                    lambda unknown=unknown: describe_go_type(unknown))
                self.assertEqual(caught.details.get("type_name"), unknown)
        raw = base_rules()
        del raw["types"]
        self.assert_code(
            "GO_TYPE_TABLE_MISSING",
            lambda: describe_go_type("bool", rules=raw))
        self.assert_code("INVALID_FIELD", lambda: describe_go_type(" bool"))
        self.assert_code("INVALID_FIELD",
                         lambda: describe_go_type("bool", rules=[]))


class GoSemanticChecksTests(GoAdapterTestBase):
    def test_go1_map_lookup_comma_ok(self):
        result = check_go_map_lookup(
            has_comma_ok=True, uses_zero_value_for_existence=False)
        self.assertEqual(result["status"], "PASS")
        result = check_go_map_lookup(
            has_comma_ok=True, uses_zero_value_for_existence=True)
        self.assertEqual(result["code"], "GO1_ZERO_VALUE_EXISTENCE")
        self.assertEqual(result["status"], "REJECT")
        result = check_go_map_lookup(
            has_comma_ok=False, uses_zero_value_for_existence=False)
        self.assertEqual(result["code"], "GO1_COMMA_OK_MISSING")
        result = check_go_map_lookup(has_comma_ok=None,
                                     uses_zero_value_for_existence=False)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["code"], "GO_FACT_MISSING")
        self.assertIn("has_comma_ok", result["missing"])

    def test_go2_slice_writeback_alias_and_capacity(self):
        good = check_go_slice_writeback(
            preserves_backing_alias=True, capacity_considered=True,
            returns_length_separately=True)
        self.assertEqual(good["status"], "PASS")
        cases = [
            (dict(preserves_backing_alias=False,
                  capacity_considered=True,
                  returns_length_separately=True), "GO2_SLICE_ALIAS_LOST"),
            (dict(preserves_backing_alias=True,
                  capacity_considered=False,
                  returns_length_separately=True), "GO2_CAPACITY_UNCHECKED"),
            (dict(preserves_backing_alias=True,
                  capacity_considered=True,
                  returns_length_separately=False),
             "GO2_LENGTH_SHARING_CONFLATED"),
        ]
        for kwargs, code in cases:
            with self.subTest(code=code):
                result = check_go_slice_writeback(**kwargs)
                self.assertEqual(result["status"], "REJECT")
                self.assertEqual(result["code"], code)
        missing = check_go_slice_writeback(
            preserves_backing_alias=True, capacity_considered=None,
            returns_length_separately=True)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertIn("capacity_considered", missing["missing"])

    def test_go3_typed_nil_not_collapsed(self):
        good = check_go_typed_nil(
            has_dynamic_type_evidence=True,
            collapses_typed_nil_to_nil_interface=False)
        self.assertEqual(good["status"], "PASS")
        bad = check_go_typed_nil(
            has_dynamic_type_evidence=True,
            collapses_typed_nil_to_nil_interface=True)
        self.assertEqual(bad["status"], "REJECT")
        self.assertEqual(bad["code"], "GO3_TYPED_NIL_COLLAPSED")
        unknown = check_go_typed_nil(
            has_dynamic_type_evidence=False,
            collapses_typed_nil_to_nil_interface=False)
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertEqual(unknown["code"], "GO3_DYNAMIC_TYPE_UNVERIFIED")
        missing = check_go_typed_nil()
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["code"], "GO_FACT_MISSING")

    def test_go4_defer_lifo_first_error_close_once(self):
        good = check_go_defer_first_error(
            defer_order="LIFO", args_at_registration=True,
            first_error_prefix=True, close_count=1)
        self.assertEqual(good["status"], "PASS")
        cases = [
            (dict(defer_order="FIFO", args_at_registration=True,
                  first_error_prefix=True, close_count=1),
             "GO4_DEFER_ORDER"),
            (dict(defer_order="LIFO", args_at_registration=False,
                  first_error_prefix=True, close_count=1),
             "GO4_DEFER_ARGS"),
            (dict(defer_order="LIFO", args_at_registration=True,
                  first_error_prefix=False, close_count=1),
             "GO4_ERROR_PREFIX"),
            (dict(defer_order="LIFO", args_at_registration=True,
                  first_error_prefix=True, close_count=0),
             "GO4_CLOSE_COUNT"),
            (dict(defer_order="LIFO", args_at_registration=True,
                  first_error_prefix=True, close_count=2),
             "GO4_CLOSE_COUNT"),
        ]
        for kwargs, code in cases:
            with self.subTest(code=code, kwargs=kwargs):
                result = check_go_defer_first_error(**kwargs)
                self.assertEqual(result["status"], "REJECT")
                self.assertEqual(result["code"], code)
        missing = check_go_defer_first_error(
            defer_order="LIFO", args_at_registration=True,
            first_error_prefix=True)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["code"], "GO_FACT_MISSING")
        self.assertIn("close_count", missing["missing"])
        invalid = check_go_defer_first_error(
            defer_order="LIFO", args_at_registration=True,
            first_error_prefix=True, close_count=True)
        self.assertEqual(invalid["status"], "UNKNOWN")
        self.assertEqual(invalid["code"], "GO_FACT_INVALID")

    def test_go5_deterministic_order_needs_explicit_sort(self):
        good = check_go_deterministic_order(
            requires_deterministic_order=True,
            relies_on_map_iteration=False, explicit_sort=True,
            tested_multiple_insertion_orders=True)
        self.assertEqual(good["status"], "PASS")
        no_obligation = check_go_deterministic_order(
            requires_deterministic_order=False,
            relies_on_map_iteration=False, explicit_sort=False,
            tested_multiple_insertion_orders=False)
        self.assertEqual(no_obligation["status"], "PASS")
        self.assertEqual(no_obligation["code"], "GO5_NO_ORDER_OBLIGATION")
        assumed = check_go_deterministic_order(
            requires_deterministic_order=True,
            relies_on_map_iteration=True, explicit_sort=True,
            tested_multiple_insertion_orders=True)
        self.assertEqual(assumed["status"], "REJECT")
        self.assertEqual(assumed["code"], "GO5_MAP_ORDER_ASSUMED")
        no_sort = check_go_deterministic_order(
            requires_deterministic_order=True,
            relies_on_map_iteration=False, explicit_sort=False,
            tested_multiple_insertion_orders=True)
        self.assertEqual(no_sort["code"], "GO5_SORT_REQUIRED")
        single = check_go_deterministic_order(
            requires_deterministic_order=True,
            relies_on_map_iteration=False, explicit_sort=True,
            tested_multiple_insertion_orders=False)
        self.assertEqual(single["status"], "UNKNOWN")
        self.assertEqual(single["code"], "GO5_INSERTION_ORDERS_UNVERIFIED")
        missing = check_go_deterministic_order(
            requires_deterministic_order=True)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["code"], "GO_FACT_MISSING")

    def test_go6_build_tags_bound_to_target(self):
        good = check_go_build_tags(
            bound_tags=["linux", "taglocked"],
            target_tags=["taglocked", "linux"],
            hardcoded_platform_value=False)
        self.assertEqual(good["status"], "PASS")
        bypass = check_go_build_tags(
            bound_tags=["taglocked"], target_tags=["taglocked"],
            hardcoded_platform_value=True)
        self.assertEqual(bypass["status"], "REJECT")
        self.assertEqual(bypass["code"], "GO6_PLATFORM_BYPASS")
        mismatch = check_go_build_tags(
            bound_tags=["other"], target_tags=["taglocked"],
            hardcoded_platform_value=False)
        self.assertEqual(mismatch["status"], "REJECT")
        self.assertEqual(mismatch["code"], "GO6_TAG_MISMATCH")
        missing = check_go_build_tags(
            bound_tags=None, target_tags=[], hardcoded_platform_value=False)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["code"], "GO_FACT_MISSING")
        invalid = check_go_build_tags(
            bound_tags="tag", target_tags=[], hardcoded_platform_value=False)
        self.assertEqual(invalid["status"], "UNKNOWN")
        self.assertEqual(invalid["code"], "GO_FACT_INVALID")

    def test_evaluate_go_semantics_explicit_and_never_guess(self):
        all_facts = {
            "GO1_map_lookup": {
                "has_comma_ok": True,
                "uses_zero_value_for_existence": False},
            "GO2_slice_writeback": {
                "preserves_backing_alias": True,
                "capacity_considered": True,
                "returns_length_separately": True},
            "GO3_typed_nil": {
                "has_dynamic_type_evidence": True,
                "collapses_typed_nil_to_nil_interface": False},
            "GO4_defer_first_error": {
                "defer_order": "LIFO", "args_at_registration": True,
                "first_error_prefix": True, "close_count": 1},
            "GO5_deterministic_order": {
                "requires_deterministic_order": True,
                "relies_on_map_iteration": False, "explicit_sort": True,
                "tested_multiple_insertion_orders": True},
            "GO6_build_tags": {
                "bound_tags": ["taglocked"], "target_tags": ["taglocked"],
                "hardcoded_platform_value": False},
        }
        result = evaluate_go_semantics(all_facts)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(len(result["checked"]), 6)
        self.assertEqual(result["unchecked"], [])

        subset = evaluate_go_semantics(
            {"GO1_map_lookup": all_facts["GO1_map_lookup"]},
            rules=["GO1_map_lookup"])
        self.assertEqual(subset["status"], "PASS")

        empty = evaluate_go_semantics({})
        self.assertEqual(empty["status"], "UNKNOWN")
        self.assertEqual(empty["code"], "GO_FACT_MISSING")
        self.assertEqual(len(empty["unchecked"]), 0)

        rejected = copy.deepcopy(all_facts)
        rejected["GO5_deterministic_order"]["relies_on_map_iteration"] = True
        result = evaluate_go_semantics(rejected)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["code"], "GO5_MAP_ORDER_ASSUMED")

        missing = copy.deepcopy(all_facts)
        del missing["GO3_typed_nil"]
        result = evaluate_go_semantics(missing)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["code"], "GO_FACT_MISSING")

        extra = copy.deepcopy(all_facts)
        extra["GO1_map_lookup"]["extra"] = True
        result = evaluate_go_semantics(extra)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["code"], "GO_FACT_INVALID")

        self.assert_code("GO_RULE_UNKNOWN", lambda:
            evaluate_go_semantics(all_facts, rules=["NO_SUCH_RULE"]))
        self.assert_code("GO_RULE_UNKNOWN", lambda:
            evaluate_go_semantics({"NO_SUCH_RULE": {}}))


GO_PASS_FILES = {
    "add.go": "package fixture\n\nfunc Add(a, b int) int { return a + b }\n",
    "add_test.go": (
        "package fixture\n\nimport \"testing\"\n\n"
        "func TestAdd(t *testing.T) {\n"
        "\tif Add(2, 3) != 5 { t.Fatal(\"bad sum\") }\n"
        "}\n"
    ),
}
GO_FAIL_FILES = {
    "add.go": GO_PASS_FILES["add.go"],
    "add_test.go": (
        "package fixture\n\nimport \"testing\"\n\n"
        "func TestAdd(t *testing.T) {\n"
        "\tif Add(2, 3) != 6 { t.Fatal(\"expected failure\") }\n"
        "}\n"
    ),
}
GO_TYPE_ERROR_FILES = {
    "add.go": "package fixture\n\nfunc Add(a, b int) int { return a + \"bad\" }\n",
    "add_test.go": GO_PASS_FILES["add_test.go"],
}


def go_build_facts(**overrides):
    facts = {
        "goos": "linux", "goarch": "arm64", "build_tags": ["taglocked"],
        "cgo_enabled": False, "replace_locked": True,
        "toolchain_version": "go1.26.0", "language_version": "1.26",
    }
    facts.update(overrides)
    return facts


def make_fake_go(directory, *, version="go1.26.0", mode="pass"):
    path = Path(directory) / f"fake-go-{mode}"
    log = Path(directory) / f"fake-go-{mode}.log"
    if mode == "unreadable":
        body = ["#!/bin/sh", "echo 'not a go version line'", "exit 0"]
    else:
        body = [
            "#!/bin/sh",
            'if [ "$1" = "version" ]; then',
            f'  echo "go version {version} linux/amd64"',
            "  exit 0",
            "fi",
            f'printf "%s\\n" "$@" > "{log}"',
            f'printf "%s|%s|%s|%s|%s|%s\\n" "$GOOS" "$GOARCH" '
            f'"$CGO_ENABLED" "$GOTOOLCHAIN" "$GOPROXY" "$GOSUMDB" > "{log}.env"',
        ]
    if mode == "unreadable":
        pass
    elif mode == "pass":
        body += [
            "echo '{\"Action\":\"run\",\"Test\":\"TestAdd\"}'",
            "echo '{\"Action\":\"pass\",\"Test\":\"TestAdd\"}'",
            "echo '{\"Action\":\"pass\"}'",
            "exit 0",
        ]
    elif mode == "noevent":
        body += ["echo '{\"Action\":\"pass\"}'", "exit 0"]
    elif mode == "fail":
        body += ["echo '{\"Action\":\"fail\",\"Test\":\"TestAdd\"}'",
                 "echo '--- FAIL: TestAdd' >&2", "exit 1"]
    elif mode == "compilefail":
        body += ["echo '{\"Action\":\"build-fail\"}'",
                 "echo '# p1 fixture' >&2", "exit 1"]
    else:
        raise AssertionError("unknown fake mode: " + mode)
    path.write_text("\n".join(body) + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path, log


class GoToolchainTests(GoAdapterTestBase):
    def test_missing_toolchain_degrades_unknown_without_compile(self):
        status = probe_go_toolchain(
            "go1.26.0", go_binary="/nonexistent/p1-go-toolchain")
        self.assertEqual(status.status, "UNKNOWN")
        self.assertFalse(status.available)
        self.assertFalse(status.verified)
        self.assertEqual(status.code, "GO_TOOLCHAIN_MISSING")
        self.assertIsNone(status.binary)
        self.assertIn("no compile or test", status.reason)

        with mock.patch.object(go_adapter.shutil, "which", return_value=None):
            status = probe_go_toolchain("go1.26.0")
        self.assertEqual(status.status, "UNKNOWN")
        self.assertEqual(status.code, "GO_TOOLCHAIN_MISSING")
        self.assertIn("go", status.reason)
        empty_path = probe_go_toolchain("go1.26.0", env_path="")
        self.assertEqual(empty_path.status, "UNKNOWN")
        self.assertEqual(empty_path.code, "GO_TOOLCHAIN_MISSING")
        self.assertIn("PATH=<empty>", empty_path.reason)
        self.assertIn("no compile or test", empty_path.reason)

        result = verify_go_package(
            GO_PASS_FILES, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(),
            go_binary="/nonexistent/p1-go-toolchain")
        self.assertEqual(result.status, "UNKNOWN")
        self.assertFalse(result.passed)
        self.assertEqual(result.code, "GO_TOOLCHAIN_MISSING")
        self.assertEqual(result.command, ())
        self.assertEqual(result.event_count, 0)
        self.assertIn("no compile or test", result.reason)

    def test_probe_uses_explicit_path_and_defpath_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty"
            defbin = Path(tmp) / "defbin"
            home = Path(tmp) / "home"
            empty.mkdir()
            defbin.mkdir()
            home.mkdir()
            fake, _ = make_fake_go(defbin, version="go1.26.0", mode="pass")
            link = defbin / "go"
            link.symlink_to(fake)
            with mock.patch.dict(
                    os.environ, {"PATH": str(empty), "HOME": str(home),
                                 "GOROOT": ""},
                    clear=False), mock.patch.object(
                    go_adapter.os, "defpath", str(defbin)):
                status = probe_go_toolchain("go1.26.0")
                self.assertEqual(status.status, "READY")
                self.assertEqual(status.binary, str(link))
            with mock.patch.dict(
                    os.environ, {"PATH": str(empty), "HOME": str(home),
                                 "GOROOT": ""},
                    clear=False), mock.patch.object(
                    go_adapter.os, "defpath", str(empty)):
                missing = probe_go_toolchain("go1.26.0")
                self.assertEqual(missing.status, "UNKNOWN")
                self.assertEqual(missing.code, "GO_TOOLCHAIN_MISSING")
                self.assertIn("no compile or test", missing.reason)
                self.assertIn(str(empty), missing.reason)
                explicit = probe_go_toolchain("go1.26.0", env_path=str(empty))
                self.assertEqual(explicit.code, "GO_TOOLCHAIN_MISSING")
                self.assertIn(str(empty), explicit.reason)

    def test_probe_finds_user_local_go_when_path_points_elsewhere(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            localbin = home / ".local" / "go" / "bin"
            sysbin = Path(tmp) / "sysbin"
            localbin.mkdir(parents=True)
            sysbin.mkdir()
            local_fake, _ = make_fake_go(
                localbin, version="go1.26.0", mode="pass")
            local_go = localbin / "go"
            local_go.symlink_to(local_fake)
            sys_fake, _ = make_fake_go(
                sysbin, version="go1.22.2", mode="pass")
            sys_go = sysbin / "go"
            sys_go.symlink_to(sys_fake)
            with mock.patch.dict(
                    os.environ, {"PATH": str(sysbin), "HOME": str(home),
                                 "GOROOT": ""},
                    clear=False), mock.patch.object(
                    go_adapter.os, "defpath", str(sysbin)):
                status = probe_go_toolchain("go1.26.0")
                self.assertEqual(status.status, "READY")
                self.assertEqual(status.code, "GO_TOOLCHAIN_READY")
                self.assertEqual(status.actual_version, "go1.26.0")
                self.assertEqual(status.binary, str(local_go))
                explicit = probe_go_toolchain(
                    "go1.26.0", env_path=str(sysbin))
                self.assertEqual(explicit.status, "UNKNOWN")
                self.assertEqual(
                    explicit.code, "GO_TOOLCHAIN_VERSION_MISMATCH")

    def test_version_mismatch_degrades_unknown_and_skips_test(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake, log = make_fake_go(tmp, version="go1.25.0", mode="pass")
            status = probe_go_toolchain("go1.26.0", go_binary=str(fake))
            self.assertEqual(status.status, "UNKNOWN")
            self.assertTrue(status.available)
            self.assertFalse(status.verified)
            self.assertEqual(status.code, "GO_TOOLCHAIN_VERSION_MISMATCH")
            self.assertEqual(status.actual_version, "go1.25.0")
            self.assertIn("go1.26.0", status.reason)
            result = verify_go_package(
                GO_PASS_FILES, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts(), go_binary=str(fake))
            self.assertEqual(result.status, "UNKNOWN")
            self.assertFalse(result.passed)
            self.assertEqual(result.code, "GO_TOOLCHAIN_VERSION_MISMATCH")
            self.assertEqual(result.command, ())
            self.assertFalse(log.exists())

    def test_verified_fake_toolchain_invokes_offline_go_test(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake, log = make_fake_go(tmp, version="go1.26.0", mode="pass")
            status = probe_go_toolchain("go1.26.0", go_binary=str(fake))
            self.assertEqual(status.status, "READY")
            self.assertTrue(status.available)
            self.assertTrue(status.verified)
            self.assertEqual(status.actual_version, "go1.26.0")
            result = verify_go_package(
                GO_PASS_FILES, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts(), go_binary=str(fake))
            self.assertEqual(result.status, "PASS")
            self.assertTrue(result.passed)
            self.assertEqual(result.code, "GO_TEST_PASSED")
            self.assertEqual(result.event_count, 3)
            self.assertEqual(
                result.command[-1], ".")
            self.assertIn("-json", result.command)
            self.assertIn("-count=1", result.command)
            self.assertIn("^TestAdd$", result.command)
            self.assertIn("-tags", result.command)
            self.assertIn("taglocked", result.command)
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                ["test", "-json", "-count=1", "-run", "^TestAdd$",
                 "-tags", "taglocked", "."])
            self.assertEqual(
                Path(str(log) + ".env").read_text(encoding="utf-8").strip(),
                "linux|arm64|0|local|off|off")

    def test_exit_zero_without_pass_event_is_not_passed(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake, _ = make_fake_go(tmp, mode="noevent")
            result = verify_go_package(
                GO_PASS_FILES, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts(), go_binary=str(fake))
            self.assertEqual(result.status, "UNKNOWN")
            self.assertFalse(result.passed)
            self.assertEqual(result.code, "GO_TEST_RESULT_UNVERIFIED")
            self.assertIn("not reported as passed", result.reason)
            self.assertEqual(result.event_count, 1)

    def test_failing_and_compile_failing_runs_are_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            fail_bin, _ = make_fake_go(tmp, mode="fail")
            result = verify_go_package(
                GO_PASS_FILES, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts(), go_binary=str(fail_bin))
            self.assertEqual(result.status, "FAIL")
            self.assertFalse(result.passed)
            self.assertEqual(result.code, "GO_TEST_FAILED")
            compile_bin, _ = make_fake_go(tmp, mode="compilefail")
            result = verify_go_package(
                GO_PASS_FILES, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts(), go_binary=str(compile_bin))
            self.assertEqual(result.status, "FAIL")
            self.assertFalse(result.passed)
            self.assertEqual(result.code, "GO_COMPILE_FAILED")

    def test_unreadable_version_and_invalid_inputs_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            unreadable, _ = make_fake_go(tmp, mode="unreadable")
            status = probe_go_toolchain("go1.26.0", go_binary=str(unreadable))
            self.assertEqual(status.status, "UNKNOWN")
            self.assertEqual(status.code, "GO_TOOLCHAIN_UNREADABLE")
        invalid_calls = [
            lambda: verify_go_package(
                {}, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts()),
            lambda: verify_go_package(
                {"x.txt": "package fixture"}, package="fixture",
                test_name="TestAdd", build_facts=go_build_facts()),
            lambda: verify_go_package(
                {"sub/x.go": "package fixture"}, package="fixture",
                test_name="TestAdd", build_facts=go_build_facts()),
            lambda: verify_go_package(
                {"x.go": 123}, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts()),
            lambda: verify_go_package(
                GO_PASS_FILES, package="invalid-name", test_name="TestAdd",
                build_facts=go_build_facts()),
            lambda: verify_go_package(
                GO_PASS_FILES, package="fixture", test_name="Add",
                build_facts=go_build_facts()),
            lambda: verify_go_package(
                GO_PASS_FILES, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts(), timeout=0),
            lambda: probe_go_toolchain("go1.26.0", env_path=123),
        ]
        for index, call in enumerate(invalid_calls):
            with self.subTest(index=index):
                self.assert_code("INVALID_FIELD", call)

    def find_installed_go(self):
        candidates = [str(Path.home() / ".local" / "go" / "bin" / "go"),
                      shutil.which("go"),
                      shutil.which("go", path=os.defpath)]
        goroot = os.environ.get("GOROOT")
        if goroot:
            candidates.append(str(Path(goroot) / "bin" / "go"))
        for candidate in candidates:
            if not candidate or not Path(candidate).is_file():
                continue
            output = subprocess.run(
                [candidate, "version"], capture_output=True, text=True,
                check=False)
            match = re.search(r"go version\s+(go\S+)",
                              (output.stdout or "") + (output.stderr or ""))
            if output.returncode != 0 or match is None:
                continue
            actual = match.group(1)
            language = ".".join(actual[2:].split(".")[:2])
            if language == LANGUAGE_VERSION:
                return candidate, actual
        self.fail(f"real Go {LANGUAGE_VERSION} toolchain is required; "
                  "degradation paths are covered by injected fakes")

    def test_real_go_toolchain_when_installed(self):
        installed, actual = self.find_installed_go()
        language = ".".join(actual[2:].split(".")[:2])
        self.assertEqual(language, LANGUAGE_VERSION)
        status = probe_go_toolchain(actual)
        self.assertEqual(status.status, "READY")
        self.assertTrue(status.available)
        self.assertTrue(status.verified)
        self.assertEqual(status.code, "GO_TOOLCHAIN_READY")
        self.assertEqual(status.expected_version, actual)
        self.assertEqual(status.actual_version, actual)
        self.assertIsNotNone(status.binary)
        self.assertEqual(Path(status.binary).resolve(),
                         Path(installed).resolve())
        go = status.binary
        self.assertTrue(Path(go).is_file())
        mismatch_version = ("go1.26.99" if actual != "go1.26.99"
                            else "go1.26.98")
        mismatch = probe_go_toolchain(mismatch_version, go_binary=go)
        self.assertEqual(mismatch.status, "UNKNOWN")
        self.assertTrue(mismatch.available)
        self.assertFalse(mismatch.verified)
        self.assertEqual(mismatch.code, "GO_TOOLCHAIN_VERSION_MISMATCH")
        self.assertEqual(mismatch.actual_version, actual)
        goos = subprocess.run(
            [go, "env", "GOOS"], capture_output=True, text=True,
            check=False)
        goarch = subprocess.run(
            [go, "env", "GOARCH"], capture_output=True, text=True,
            check=False)
        self.assertEqual(goos.returncode, 0, goos.stderr)
        self.assertEqual(goarch.returncode, 0, goarch.stderr)
        goos, goarch = goos.stdout.strip(), goarch.stdout.strip()
        self.assertTrue(goos)
        self.assertTrue(goarch)
        facts = go_build_facts(
            goos=goos, goarch=goarch, build_tags=[], toolchain_version=actual,
            language_version=language)
        refused = verify_go_package(
            GO_PASS_FILES, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(
                goos=goos, goarch=goarch, build_tags=[],
                toolchain_version=mismatch_version,
                language_version=language),
            go_binary=go)
        self.assertEqual(refused.status, "UNKNOWN")
        self.assertFalse(refused.passed)
        self.assertEqual(refused.code, "GO_TOOLCHAIN_VERSION_MISMATCH")
        self.assertEqual(refused.command, ())
        self.assertEqual(refused.event_count, 0)
        passed = verify_go_package(
            GO_PASS_FILES, package="fixture", test_name="TestAdd",
            build_facts=facts, go_binary=go)
        self.assertEqual(passed.status, "PASS")
        self.assertTrue(passed.passed)
        self.assertEqual(passed.code, "GO_TEST_PASSED")
        self.assertGreater(passed.event_count, 0)
        self.assertEqual(passed.toolchain.actual_version, actual)
        self.assertEqual(passed.command[0], go)
        self.assertIn("-json", passed.command)
        self.assertIn("-count=1", passed.command)
        self.assertIn("^TestAdd$", passed.command)
        self.assertEqual(passed.command[-1], ".")
        failed = verify_go_package(
            GO_FAIL_FILES, package="fixture", test_name="TestAdd",
            build_facts=facts, go_binary=go)
        self.assertEqual(failed.status, "FAIL")
        self.assertFalse(failed.passed)
        self.assertEqual(failed.code, "GO_TEST_FAILED")
        self.assertGreater(failed.event_count, 0)
        compile_failed = verify_go_package(
            GO_TYPE_ERROR_FILES, package="fixture", test_name="TestAdd",
            build_facts=facts, go_binary=go)
        self.assertEqual(compile_failed.status, "FAIL")
        self.assertFalse(compile_failed.passed)
        self.assertEqual(compile_failed.code, "GO_COMPILE_FAILED")
        self.assertTrue(compile_failed.toolchain.verified)


class GoBindingTests(GoAdapterTestBase):
    def test_bind_go_row_sidecars_training_false_and_no_mutation(self):
        row = {
            "id": "row-1", "profile": "pExisting", "scope": "scope:lw",
            "payload": {"nested": [1, 2, 3]}, "training_eligible": True,
        }
        original = copy.deepcopy(row)
        bound = bind_go_row(row, self.selection, self.snapshot)
        self.assertIsNot(bound, row)
        self.assertEqual(row, original)
        self.assertNotIn(BINDING_FIELD, row)
        self.assertNotIn(GO_EVIDENCE_FIELD, row)
        self.assertIs(bound["training_eligible"], False)
        self.assertEqual(
            bound[BINDING_FIELD],
            {field: getattr(self.selection, field)
             for field in BINDING_FIELDS})
        expected_evidence = {
            "selection_digest": self.selection.selection_digest,
            "goos": "linux",
            "goarch": "amd64",
            "build_tags": ["taglocked"],
            "cgo_enabled": False,
            "replace_locked": True,
            "toolchain_version": "go1.26.0",
        }
        self.assertEqual(bound[GO_EVIDENCE_FIELD], expected_evidence)
        self.assertEqual(tuple(bound[GO_EVIDENCE_FIELD]), GO_EVIDENCE_FIELDS)
        self.assertIsNone(validate_go_row_binding(
            bound, self.selection, self.snapshot))
        self.assertIsNone(validate_go_row_binding(bound, self.selection))
        self.assertIsNone(validate_go_batch(
            [bound], self.selection, self.snapshot))
        self.assertIsNone(validate_go_batch([bound]))

        rows = [bind_go_row({"id": f"row-{index}"}, self.selection,
                            self.snapshot) for index in range(3)]
        self.assertIsNone(validate_go_batch(
            rows, self.selection, self.snapshot))
        self.assertIsNone(validate_go_batch(rows))
        self.assertFalse(self.selection.to_dict()["training_eligible"])

    def test_existing_go_evidence_is_preserved_or_rejected(self):
        first = bind_go_row({"id": "row-1"}, self.selection, self.snapshot)
        second = bind_go_row(first, self.selection, self.snapshot)
        self.assertEqual(second, first)
        self.assertIsNot(second, first)
        self.assertIsNot(second[GO_EVIDENCE_FIELD], first[GO_EVIDENCE_FIELD])
        self.assertIsNot(second[GO_EVIDENCE_FIELD]["build_tags"],
                         first[GO_EVIDENCE_FIELD]["build_tags"])
        without_flag = copy.deepcopy(first)
        del without_flag["training_eligible"]
        rebound = bind_go_row(without_flag, self.selection, self.snapshot)
        self.assertIs(rebound["training_eligible"], False)
        self.assertEqual(rebound[GO_EVIDENCE_FIELD],
                         first[GO_EVIDENCE_FIELD])

        conflicting = copy.deepcopy(first)
        conflicting[GO_EVIDENCE_FIELD]["build_tags"] = ["other"]
        before = copy.deepcopy(conflicting)
        caught = self.assert_code(
            "BINDING_CONFLICT",
            lambda: bind_go_row(conflicting, self.selection, self.snapshot))
        self.assertEqual(caught.details.get("cause"), "GO_BINDING_MISMATCH")
        self.assertEqual(conflicting, before)

        extra = copy.deepcopy(first)
        extra[GO_EVIDENCE_FIELD]["extra"] = "x"
        self.assert_code(
            "BINDING_CONFLICT",
            lambda: bind_go_row(extra, self.selection, self.snapshot))

        other_snapshot = make_snapshot(
            self.description, build_digest="2" * 64)
        other_selection = select_go(
            self.registry, other_snapshot, "svc/main.go", "svc-go")
        binding_conflict = bind_go_row(
            {"id": "row-1"}, other_selection, other_snapshot)
        caught = self.assert_code(
            "BINDING_CONFLICT",
            lambda: bind_go_row(
                binding_conflict, self.selection, self.snapshot))
        self.assertEqual(caught.details.get("cause"), "BINDING_MISMATCH")

    def test_go_binding_rejects_python_selection_and_tampering(self):
        python_desc = ProfileDescription(
            "python-3.12", 3, "Python", "3.12", "a" * 64, "PythonAdapter",
            ("types", "scope"))
        python_target = {
            "paths": ["pkg/a.py"], "profile_id": "python-3.12",
            "revision": 3, "language": "Python", "language_version": "3.12",
            "toolchain_version": "CPython 3.12.16",
            "dependency_digest": "d" * 64, "build_digest": "2" * 64,
            "rules_digest": "a" * 64, "scope_ref": "scope:py",
            "build_ref": "manifest:py", "evidence_refs": ["manifest:py"],
        }
        mixed = make_snapshot(
            self.description, extra_targets={"pkg-py": python_target})
        py_registry = Registry()
        py_registry.register(python_desc)
        py_selection = py_registry.select(mixed, "pkg/a.py", "pkg-py")
        self.assertEqual(py_selection.language, "Python")
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: bind_go_row({"id": "x"}, py_selection, mixed))
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: validate_go_row_binding({"id": "x"}, py_selection))
        self.assert_code(
            "INVALID_SELECTION",
            lambda: bind_go_row(
                {"id": "x"}, self.selection.to_dict(), self.snapshot))
        forged = replace(self.selection, profile_id="go-forged")
        self.assert_code(
            "INVALID_SELECTION",
            lambda: bind_go_row({"id": "x"}, forged, self.snapshot))

        bound = bind_go_row({"id": "row-1"}, self.selection, self.snapshot)
        replacements = {
            "selection_digest": "0" * 64, "goos": "windows",
            "goarch": "arm64", "build_tags": ["other"],
            "cgo_enabled": True, "replace_locked": False,
            "toolchain_version": "go1.26.1",
        }
        for field in GO_EVIDENCE_FIELDS:
            tampered = copy.deepcopy(bound)
            tampered[GO_EVIDENCE_FIELD][field] = replacements[field]
            with self.subTest(tampered_field=field):
                caught = self.assert_code(
                    "GO_BINDING_MISMATCH",
                    lambda tampered=tampered: validate_go_row_binding(
                        tampered, self.selection, self.snapshot))
                self.assertEqual(caught.details.get("field"), field)
        for field in ("selection_digest", "toolchain_version"):
            tampered = copy.deepcopy(bound)
            tampered[GO_EVIDENCE_FIELD][field] = replacements[field]
            with self.subTest(no_snapshot_field=field):
                caught = self.assert_code(
                    "GO_BINDING_MISMATCH",
                    lambda tampered=tampered: validate_go_row_binding(
                        tampered, self.selection))
                self.assertEqual(caught.details.get("field"), field)

        missing_go = copy.deepcopy(bound)
        del missing_go[GO_EVIDENCE_FIELD]
        caught = self.assert_code(
            "MISSING_BINDING",
            lambda: validate_go_row_binding(
                missing_go, self.selection, self.snapshot))
        self.assertIn(GO_EVIDENCE_FIELD, caught.details.get("missing", []))
        for field in GO_EVIDENCE_FIELDS:
            incomplete = copy.deepcopy(bound)
            del incomplete[GO_EVIDENCE_FIELD][field]
            with self.subTest(missing_field=field):
                caught = self.assert_code(
                    "MISSING_BINDING",
                    lambda incomplete=incomplete: validate_go_row_binding(
                        incomplete, self.selection, self.snapshot))
                self.assertIn(field, caught.details.get("missing", []))
        extra = copy.deepcopy(bound)
        extra[GO_EVIDENCE_FIELD]["extra"] = "x"
        self.assert_code(
            "GO_BINDING_MISMATCH",
            lambda: validate_go_row_binding(
                extra, self.selection, self.snapshot))
        non_mapping = copy.deepcopy(bound)
        non_mapping[GO_EVIDENCE_FIELD] = []
        self.assert_code(
            "GO_BINDING_MISMATCH",
            lambda: validate_go_row_binding(
                non_mapping, self.selection, self.snapshot))
        bad_flag = copy.deepcopy(bound)
        bad_flag["training_eligible"] = True
        self.assert_code(
            "BINDING_MISMATCH",
            lambda: validate_go_row_binding(
                bad_flag, self.selection, self.snapshot))

    def test_cross_snapshot_and_batch_tamper_rejected(self):
        bound = bind_go_row({"id": "row-1"}, self.selection, self.snapshot)
        other_snapshot = make_snapshot(
            self.description, goos="windows", build_digest="2" * 64,
            scope_ref="scope:other", build_ref="manifest:other")
        other_selection = select_go(
            self.registry, other_snapshot, "svc/main.go", "svc-go")
        caught = self.assert_code(
            "BINDING_MISMATCH",
            lambda: validate_go_row_binding(
                bound, other_selection, other_snapshot))
        fields = {item["field"] for item in caught.details["mismatches"]}
        self.assertIn("build_digest", fields)
        changed = make_snapshot(self.description, goos="windows")
        caught = self.assert_code(
            "GO_BINDING_MISMATCH",
            lambda: validate_go_row_binding(
                bound, self.selection, changed))
        self.assertEqual(caught.details.get("field"), "goos")
        changed_digest = make_snapshot(
            self.description, goos="windows", build_digest="2" * 64)
        caught = self.assert_code(
            "GO_BINDING_MISMATCH",
            lambda: bind_go_row(
                {"id": "x"}, self.selection, changed_digest))
        self.assertEqual(caught.details.get("field"), "build_digest")
        changed_tc = make_snapshot(
            self.description, toolchain_version="go1.26.1")
        caught = self.assert_code(
            "GO_BINDING_MISMATCH",
            lambda: bind_go_row({"id": "x"}, self.selection, changed_tc))
        self.assertEqual(caught.details.get("field"), "toolchain_version")
        missing_goos = make_snapshot(self.description)
        del missing_goos["build_targets"]["svc-go"]["goos"]
        caught = self.assert_code(
            "MISSING_FIELD",
            lambda: bind_go_row({"id": "x"}, self.selection, missing_goos))
        self.assertIn("goos", caught.details.get("missing", []))
        orphan = make_snapshot(self.description)
        orphan["build_targets"] = {
            "other-target": make_go_target(self.description)}
        self.assert_code(
            "TARGET_NOT_FOUND",
            lambda: bind_go_row({"id": "x"}, self.selection, orphan))

        rows = [
            bind_go_row({"id": "a"}, self.selection, self.snapshot),
            bind_go_row({"id": "b"}, other_selection, other_snapshot),
        ]
        self.assert_code(
            "BATCH_MISMATCH",
            lambda: validate_go_batch(rows, [self.selection,
                                             other_selection]))
        same = [bind_go_row({"id": f"r{index}"}, self.selection,
                            self.snapshot) for index in range(2)]
        same[1][GO_EVIDENCE_FIELD]["build_tags"] = ["other"]
        caught = self.assert_code(
            "GO_BINDING_MISMATCH",
            lambda: validate_go_batch(
                same, self.selection, self.snapshot))
        self.assertEqual(caught.details.get("row_index"), 1)
        no_go = copy.deepcopy(bound)
        del no_go[GO_EVIDENCE_FIELD]
        caught = self.assert_code(
            "MISSING_BINDING", lambda: validate_go_batch([no_go]))
        self.assertEqual(caught.details.get("row_index"), 0)

    def test_isolated_import_and_missing_toolchain_degrade_unknown(self):
        script = '''
import sys

class BlockRepositoryModules:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "behavior_proto" or fullname.startswith("behavior_proto."):
            raise AssertionError("repository module import attempted: " + fullname)
        return None

sys.meta_path.insert(0, BlockRepositoryModules())

from data_factory.profile_registry import Registry
from data_factory.language_adapters.go import (
    bind_go_row, probe_go_toolchain, register_go_profile, select_go,
    validate_go_row_binding, verify_go_package,
)

registry = Registry()
description = register_go_profile(registry)
snapshot = {
    "repo": "repo:subprocess", "commit": "c" * 40,
    "blobs": {"svc/main.go": "b" * 64},
    "build_targets": {"svc-go": {
        "paths": ["svc/main.go"], "profile_id": description.profile_id,
        "revision": description.revision, "language": description.language,
        "language_version": description.language_version,
        "toolchain_version": "go1.26.0", "dependency_digest": "d" * 64,
        "build_digest": "1" * 64, "rules_digest": description.rules_digest,
        "scope_ref": "scope:svc", "build_ref": "manifest:svc",
        "evidence_refs": ["manifest:svc"], "goos": "linux",
        "goarch": "amd64", "build_tags": ["taglocked"],
        "cgo_enabled": False, "replace_locked": True,
    }},
}
selection = select_go(registry, snapshot, "svc/main.go", "svc-go")
row = bind_go_row({"id": "subprocess-row"}, selection, snapshot)
validate_go_row_binding(row, selection, snapshot)
status = probe_go_toolchain("go1.26.0", go_binary="/nonexistent/p1-go")
result = verify_go_package(
    {"a.go": "package a\\n"}, package="a", test_name="TestA",
    build_facts=snapshot["build_targets"]["svc-go"],
    go_binary="/nonexistent/p1-go")
assert status.status == "UNKNOWN" and not status.verified
assert result.status == "UNKNOWN" and not result.passed
assert row["training_eligible"] is False
print("OK")
'''
        flags = ["-B"] + (["-O"] if sys.flags.optimize else [])
        completed = subprocess.run(
            [sys.executable, *flags, "-c", script], cwd=ROOT,
            capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "OK")


if __name__ == "__main__":
    unittest.main()
