"""Offline deterministic tests for the P1 Java adapter and row binding.

These tests never touch the network, model/teacher APIs, ``.env``, secrets, or
``reports/data_factory/runs/``. Every bound row asserts
``training_eligible=False``; no frozen BIR/BCS/lw wire format is changed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from data_factory.common.schema import digest
from data_factory.language_adapters.java import (
    ADAPTER_ID,
    CAPABILITIES,
    JAVA_EVIDENCE_FIELD,
    JAVA_EVIDENCE_FIELDS,
    JAVA_RULES,
    LANGUAGE,
    LANGUAGE_VERSION,
    detect_java_toolchain,
    java_build_config,
    java_build_config_from_mapping,
    java_checked_add,
    java_evidence,
    java_profile_description,
    java_wrapping_add,
    bind_java_row,
    build_java_snapshot,
    inspect_java_source,
    load_java_rules,
    lookup_java_type,
    register_java_profile,
    resolve_java_overload,
    select_java,
    validate_java_batch,
    validate_java_method_contract,
    validate_java_row_binding,
    validate_java_type_ref,
    verify_java_unit,
)
from data_factory.language_adapters.python import (
    python_profile_description,
    register_python_profile,
)
from data_factory.profile_binding import BINDING_FIELD, BINDING_FIELDS, bind_row
from data_factory.profile_registry import ProfileRegistryError, Registry, Selection

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_JAVA_CONFIG = {
    "release": "21", "encoding": "UTF-8", "processor_mode": "none",
    "classpath": [], "jpms_path": [],
}


def java_target(description, *, path="src/Main.java", language=None,
                language_version=None, profile_id=None, revision=None,
                rules_digest=None, **overrides):
    row = {
        "paths": [path],
        "profile_id": description.profile_id if profile_id is None else profile_id,
        "revision": description.revision if revision is None else revision,
        "language": description.language if language is None else language,
        "language_version": (description.language_version if language_version is None
                             else language_version),
        "toolchain_version": "javac 21.0.1",
        "dependency_digest": "d" * 64,
        "build_digest": "1" * 64,
        "rules_digest": description.rules_digest if rules_digest is None else rules_digest,
        "scope_ref": "scope:java-main",
        "build_ref": "manifest:java-main",
        "evidence_refs": ["manifest:java-main", "lock:java-main"],
        "java": copy.deepcopy(DEFAULT_JAVA_CONFIG),
    }
    row.update(overrides)
    return row


def snapshot_with_targets(targets):
    blobs = {}
    for row in targets.values():
        if isinstance(row, dict):
            for path in row.get("paths", []):
                blobs.setdefault(path, hashlib.sha256(path.encode("utf-8")).hexdigest())
    return {"repo": "repo:fixture", "commit": "c" * 40,
            "blobs": blobs, "build_targets": targets}


def java_snapshot(description, **overrides):
    return snapshot_with_targets(
        {"java-main": java_target(description, **overrides)})


def unknown_toolchain(reason="missing toolchain executable(s): javac, java"):
    return {
        "status": "UNKNOWN", "available": False, "compatible": False,
        "required_major": 21, "javac_major": None, "java_major": None,
        "javac_version": None, "java_version": None, "toolchain_version": None,
        "javac_path": None, "java_path": None, "reason": reason,
        "compile_capable": False, "run_capable": False, "junit_capable": False,
        "training_eligible": False,
    }


def available_toolchain(javac_path="/opt/jdk21/bin/javac",
                        java_path="/opt/jdk21/bin/java"):
    return {
        "status": "AVAILABLE", "available": True, "compatible": True,
        "required_major": 21, "javac_major": 21, "java_major": 21,
        "javac_version": "javac 21.0.1", "java_version": "java 21.0.1",
        "toolchain_version": "javac 21.0.1", "javac_path": javac_path,
        "java_path": java_path, "reason": "javac and java major 21 matched",
        "compile_capable": True, "run_capable": True, "junit_capable": False,
        "training_eligible": False,
    }


def method_contract(**overrides):
    row = {
        "name": "add", "signature": "add(int,int)",
        "parameter_types": ["int", "int"], "return_type": "int",
        "throws": [],
        "nullability": {
            "return": {"nullable": False, "match": "exact"},
            "arg0": {"nullable": False, "match": "exact"},
            "arg1": {"nullable": False, "match": "exact"},
        },
        "resources": [],
    }
    row.update(overrides)
    return row


class JavaTestBase(unittest.TestCase):
    def setUp(self):
        self.description = java_profile_description()
        self.registry = Registry()
        register_java_profile(self.registry)
        self.snapshot = java_snapshot(self.description)
        self.selection = select_java(
            self.registry, self.snapshot, "src/Main.java", "java-main")

    def assert_code(self, code, fn):
        with self.assertRaises(ProfileRegistryError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception.message, str)
        self.assertIsInstance(caught.exception.details, dict)
        return caught.exception


class JavaProfileRulesTests(JavaTestBase):
    def test_profile_description_and_embedded_rules(self):
        rules = load_java_rules()
        self.assertEqual(self.description.profile_id, "java-21")
        self.assertEqual(self.description.revision, 1)
        self.assertEqual(self.description.language, LANGUAGE)
        self.assertEqual(self.description.language_version, LANGUAGE_VERSION)
        self.assertEqual(self.description.adapter, ADAPTER_ID)
        self.assertEqual(self.description.capabilities, CAPABILITIES)
        self.assertEqual(self.description.rules_digest, digest(rules))
        self.assertEqual(load_java_rules(), JAVA_RULES)
        rules["types"].clear()
        self.assertTrue(load_java_rules()["types"])
        self.assertIsNot(load_java_rules(), load_java_rules())

    def test_rules_digest_is_raw_file_bytes_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = json.dumps(JAVA_RULES, indent=2, sort_keys=True).encode("utf-8")
            path = Path(tmp) / "java-21.json"
            path.write_bytes(payload)
            desc = java_profile_description(rules_path=path)
            self.assertEqual(desc.rules_digest, hashlib.sha256(payload).hexdigest())
            self.assertNotEqual(desc.rules_digest, self.description.rules_digest)
            changed = copy.deepcopy(JAVA_RULES)
            changed["revision"] = 2
            changed_path = Path(tmp) / "java-21-r2.json"
            changed_path.write_text(json.dumps(changed), encoding="utf-8")
            changed_desc = java_profile_description(rules_path=changed_path)
            self.assertEqual((changed_desc.profile_id, changed_desc.revision),
                             ("java-21", 2))
            registry = Registry()
            register_java_profile(registry, rules_path=changed_path)
            snapshot = snapshot_with_targets(
                {"java-main": java_target(changed_desc)})
            selected = select_java(registry, snapshot, "src/Main.java",
                                   "java-main", rules_path=changed_path)
            self.assertEqual(selected.revision, 2)
            self.assert_code("PROFILE_MISMATCH", lambda: select_java(
                registry, snapshot, "src/Main.java", "java-main"))

    def test_missing_or_invalid_identity_and_tables_rejected(self):
        base = {"id": "java-21", "revision": 1, "types": {"int": {}},
                "rules": {"JA.X": ["a"]}, "toolchain": {"required_major": 21}}
        cases = []
        for field in ("id", "revision", "types", "rules", "toolchain"):
            payload = copy.deepcopy(base)
            del payload[field]
            cases.append((payload, "MISSING_FIELD", field))
        for revision in (0, True, "1"):
            payload = copy.deepcopy(base)
            payload["revision"] = revision
            cases.append((payload, "INVALID_REVISION", None))
        payload = copy.deepcopy(base)
        payload["types"] = {}
        cases.append((payload, "MISSING_FIELD", "types"))
        payload = copy.deepcopy(base)
        payload["id"] = " java-21"
        cases.append((payload, "INVALID_FIELD", None))
        with tempfile.TemporaryDirectory() as tmp:
            for index, (payload, code, missing) in enumerate(cases):
                path = Path(tmp) / f"case-{index}.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                caught = self.assert_code(
                    code, lambda p=path: java_profile_description(rules_path=p))
                if missing:
                    self.assertIn(missing, caught.details.get("missing", []))
            bad = Path(tmp) / "bad.json"
            for text, code in (("{not json", "INVALID_FIELD"),
                               ('{"id":"a","id":"b"}', "INVALID_FIELD"),
                               ('{"id":"a","revision":1,"n":NaN}', "INVALID_FIELD")):
                bad.write_text(text, encoding="utf-8")
                self.assert_code(code, lambda: java_profile_description(rules_path=bad))
            self.assert_code("MISSING_FIELD", lambda: java_profile_description(
                rules_path=Path(tmp) / "missing.json"))
            plugin = copy.deepcopy(JAVA_RULES)
            plugin["plugin_path"] = "evil.callable"
            bad.write_text(json.dumps(plugin), encoding="utf-8")
            self.assert_code("EXECUTABLE_CONFIG",
                             lambda: java_profile_description(rules_path=bad))

    def test_capabilities_language_and_version_validation(self):
        self.assert_code("INVALID_PROFILE", lambda: java_profile_description(capabilities=()))
        self.assert_code("INVALID_PROFILE",
                         lambda: java_profile_description(capabilities="types"))
        self.assert_code("INVALID_PROFILE",
                         lambda: java_profile_description(capabilities=(["types"],)))
        self.assert_code("LANGUAGE_CONFLICT",
                         lambda: java_profile_description(language="Python"))
        self.assert_code("PROFILE_MISMATCH",
                         lambda: java_profile_description(language_version="17"))
        self.assert_code("INVALID_FIELD",
                         lambda: java_profile_description(language_version="21.x"))
        self.assert_code("INVALID_FIELD", lambda: load_java_rules(123))


class JavaSelectionAndSnapshotTests(JavaTestBase):
    def test_explicit_registration_and_selection_fields(self):
        unregistered = Registry()
        self.assert_code("UNREGISTERED_PROFILE", lambda: select_java(
            unregistered, self.snapshot, "src/Main.java", "java-main"))
        description = register_java_profile(unregistered)
        self.assertEqual(description, self.description)
        self.assert_code("DUPLICATE_PROFILE",
                         lambda: register_java_profile(unregistered))
        self.assert_code("INVALID_FIELD", lambda: register_java_profile({}))

        selected = select_java(unregistered, self.snapshot, "src/Main.java",
                               "java-main")
        self.assertIsInstance(selected, Selection)
        self.assertEqual(selected.profile_id, "java-21")
        self.assertEqual(selected.revision, 1)
        self.assertEqual(selected.rules_digest, self.description.rules_digest)
        self.assertEqual(selected.language, LANGUAGE)
        self.assertEqual(selected.language_version, "21")
        self.assertEqual(selected.toolchain_version, "javac 21.0.1")
        self.assertNotEqual(selected.language_version, selected.toolchain_version)
        self.assertEqual(selected.profile_ref, "p" + digest([
            selected.profile_id, selected.revision, selected.rules_digest])[:32])
        self.assertEqual(selected.selection_digest, digest({
            key: value for key, value in vars(selected).items()
            if key != "selection_digest"}))
        self.assertIs(selected.to_dict()["training_eligible"], False)
        self.assertEqual(select_java(
            unregistered, self.snapshot, "src/Main.java", "java-main", "Java"),
            selected)
        self.assert_code("LANGUAGE_CONFLICT", lambda: select_java(
            unregistered, self.snapshot, "src/Main.java", "java-main", "Rust"))

    def test_missing_fields_membership_and_evidence_rejected(self):
        for field in ("repo", "commit", "blobs", "build_targets"):
            broken = java_snapshot(self.description)
            del broken[field]
            caught = self.assert_code("MISSING_FIELD", lambda b=broken: select_java(
                self.registry, b, "src/Main.java", "java-main"))
            self.assertIn(field, caught.details.get("missing", []))
        missing_blob = java_snapshot(self.description)
        del missing_blob["blobs"]["src/Main.java"]
        self.assert_code("MISSING_FIELD", lambda: select_java(
            self.registry, missing_blob, "src/Main.java", "java-main"))
        required = ("paths", "profile_id", "revision", "language",
                    "language_version", "toolchain_version",
                    "dependency_digest", "build_digest", "rules_digest",
                    "scope_ref", "build_ref", "evidence_refs")
        for field in required:
            broken = java_snapshot(self.description)
            del broken["build_targets"]["java-main"][field]
            self.assert_code("MISSING_FIELD", lambda b=broken: select_java(
                self.registry, b, "src/Main.java", "java-main"))
        no_membership = java_snapshot(self.description, paths=[])
        no_membership["blobs"]["src/Main.java"] = "b" * 64
        self.assert_code("EVIDENCE_INSUFFICIENT", lambda: select_java(
            self.registry, no_membership, "src/Main.java", "java-main"))
        no_evidence = java_snapshot(self.description, evidence_refs=[])
        self.assert_code("EVIDENCE_INSUFFICIENT", lambda: select_java(
            self.registry, no_evidence, "src/Main.java", "java-main"))
        self.assert_code("TARGET_NOT_FOUND", lambda: select_java(
            self.registry, self.snapshot, "src/Main.java", "missing"))
        caught = self.assert_code("MISSING_FIELD", lambda: select_java(
            self.registry, self.snapshot, "src/Main.java", None))
        self.assertIn("build_target", caught.details.get("missing", []))
        ambiguous = snapshot_with_targets({
            "java-main": java_target(self.description),
            "java-other": java_target(self.description, build_digest="2" * 64),
        })
        caught = self.assert_code("AMBIGUOUS_TARGET", lambda: select_java(
            self.registry, ambiguous, "src/Main.java", None))
        self.assertEqual(caught.details.get("candidates"),
                         ["java-main", "java-other"])

    def test_no_python_fallback_and_cross_language_rejected(self):
        python_desc = python_profile_description()
        register_python_profile(self.registry)
        python_target = {
            "paths": ["pkg/a.py"], "profile_id": python_desc.profile_id,
            "revision": python_desc.revision, "language": "Python",
            "language_version": python_desc.language_version,
            "toolchain_version": "CPython 3.12.16",
            "dependency_digest": "d" * 64, "build_digest": "3" * 64,
            "rules_digest": python_desc.rules_digest,
            "scope_ref": "scope:py", "build_ref": "manifest:py",
            "evidence_refs": ["manifest:py"],
        }
        mixed = snapshot_with_targets({"py-test": python_target})
        caught = self.assert_code("LANGUAGE_CONFLICT", lambda: select_java(
            self.registry, mixed, "pkg/a.py", "py-test"))
        self.assertEqual(caught.details.get("selected_language"), "Python")
        self.assertEqual(caught.details.get("profile_id"), python_desc.profile_id)
        go_target = java_target(
            self.description, path="svc/main.go", language="Go",
            language_version="1.22", profile_id="go-1.22",
            rules_digest="9" * 64)
        go_snapshot = snapshot_with_targets({"go-test": go_target})
        self.assert_code("UNREGISTERED_PROFILE", lambda: select_java(
            self.registry, go_snapshot, "svc/main.go", "go-test"))
        self.assert_code("LANGUAGE_CONFLICT", lambda: select_java(
            self.registry, go_snapshot, "svc/main.go", "go-test", "Python"))

    def test_java_build_config_required_and_release_locked(self):
        missing_cfg = java_snapshot(self.description)
        del missing_cfg["build_targets"]["java-main"]["java"]
        caught = self.assert_code("MISSING_FIELD", lambda: select_java(
            self.registry, missing_cfg, "src/Main.java", "java-main"))
        self.assertIn("java", caught.details.get("missing", []))
        for key in ("release", "encoding", "processor_mode", "classpath", "jpms_path"):
            broken = java_snapshot(self.description)
            del broken["build_targets"]["java-main"]["java"][key]
            caught = self.assert_code("MISSING_FIELD", lambda b=broken: select_java(
                self.registry, b, "src/Main.java", "java-main"))
            self.assertIn(key, caught.details.get("missing", []))
        bad = java_snapshot(self.description)
        bad["build_targets"]["java-main"]["java"]["processor_mode"] = "all"
        self.assert_code("ANNOTATION_PROCESSING_FORBIDDEN", lambda: select_java(
            self.registry, bad, "src/Main.java", "java-main"))
        bad = java_snapshot(self.description)
        bad["build_targets"]["java-main"]["java"]["release"] = "17"
        self.assert_code("JAVA_RELEASE_MISMATCH", lambda: select_java(
            self.registry, bad, "src/Main.java", "java-main"))
        bad = java_snapshot(self.description)
        bad["build_targets"]["java-main"]["java"]["extra"] = "x"
        self.assert_code("INVALID_FIELD", lambda: select_java(
            self.registry, bad, "src/Main.java", "java-main"))
        bad = java_snapshot(self.description)
        bad["build_targets"]["java-main"]["java"]["classpath"] = "lib/a.jar"
        self.assert_code("INVALID_FIELD", lambda: select_java(
            self.registry, bad, "src/Main.java", "java-main"))
        duplicated = java_snapshot(self.description)
        duplicated["build_targets"]["java-main"]["java"]["classpath"] = ["a.jar", "a.jar"]
        self.assert_code("INVALID_FIELD", lambda: select_java(
            self.registry, duplicated, "src/Main.java", "java-main"))

    def test_build_config_helpers(self):
        cfg = java_build_config()
        self.assertEqual(cfg["release"], "21")
        self.assertEqual(cfg["encoding"], "UTF-8")
        self.assertEqual(cfg["processor_mode"], "none")
        self.assertEqual(cfg["javac_flags"],
                         ("-proc:none", "--release", "21", "-encoding", "UTF-8"))
        self.assertIs(cfg["training_eligible"], False)
        self.assertEqual(java_build_config(module_path=["mods"])["jpms_path"], ("mods",))
        self.assert_code("INVALID_FIELD", lambda: java_build_config(
            module_path=["mods"], jpms_path=["x"]))
        self.assert_code("INVALID_FIELD", lambda: java_build_config(release="21.0"))
        self.assert_code("INVALID_FIELD", lambda: java_build_config(release="0"))
        self.assert_code("INVALID_FIELD", lambda: java_build_config(encoding=" UTF-8"))
        self.assert_code("ANNOTATION_PROCESSING_FORBIDDEN",
                         lambda: java_build_config(processor_mode="explicit"))
        self.assert_code("INVALID_FIELD", lambda: java_build_config(classpath="a.jar"))
        self.assert_code("INVALID_FIELD", lambda: java_build_config(classpath=[""]))
        cfg_map = java_build_config_from_mapping(DEFAULT_JAVA_CONFIG)
        self.assertEqual(cfg_map["release"], "21")
        self.assert_code("INVALID_FIELD",
                         lambda: java_build_config_from_mapping([]))

    def test_executable_config_and_snapshot_copy(self):
        calls = []

        def boom():
            calls.append("called")
            raise AssertionError("repository callable must never execute")

        source = java_snapshot(self.description)
        before = copy.deepcopy(source)
        built = build_java_snapshot(source)
        self.assertEqual(source, before)
        self.assertEqual(set(built), {"repo", "commit", "blobs", "build_targets"})
        self.assertIsNot(built["blobs"], source["blobs"])
        self.assertIsNot(built["build_targets"], source["build_targets"])
        with_plugin = java_snapshot(self.description)
        with_plugin["build_targets"]["java-main"]["plugin_path"] = "evil.module"
        self.assert_code("EXECUTABLE_CONFIG", lambda: select_java(
            self.registry, with_plugin, "src/Main.java", "java-main"))
        with_callable = java_snapshot(self.description)
        with_callable["callable_factory"] = boom
        self.assert_code("EXECUTABLE_CONFIG", lambda: select_java(
            self.registry, with_callable, "src/Main.java", "java-main"))
        self.assertEqual(calls, [])
        non_mapping = java_snapshot(self.description)
        non_mapping["build_targets"]["java-main"] = "not-a-row"
        self.assert_code("INVALID_FIELD", lambda: build_java_snapshot(non_mapping))


class JavaSemanticsTests(JavaTestBase):
    def test_type_table_distinguishes_primitive_and_wrapper(self):
        integer = lookup_java_type("int")
        wrapper = lookup_java_type("Integer")
        self.assertEqual(integer["kind"], "primitive")
        self.assertEqual(wrapper["kind"], "wrapper")
        self.assertNotEqual(integer["domain"], wrapper["domain"])
        self.assertEqual(integer["boxed"], "Integer")
        self.assertEqual(wrapper["primitive"], "int")
        caught = self.assert_code("UNKNOWN_JAVA_TYPE",
                                  lambda: lookup_java_type("Foo"))
        self.assertEqual(caught.details.get("type_name"), "Foo")
        self.assertIn("int", caught.details.get("available", []))
        self.assert_code("INVALID_FIELD", lambda: lookup_java_type(""))
        empty = copy.deepcopy(JAVA_RULES)
        empty["types"] = {}
        self.assert_code("MISSING_FIELD",
                         lambda: lookup_java_type("int", rules=empty))

    def test_generic_type_arguments_required_and_wildcards_rejected(self):
        self.assertEqual(validate_java_type_ref("List<Integer>")["base"], "List")
        nested = validate_java_type_ref("Map<String,List<Integer>>")
        self.assertEqual(len(nested["arguments"]), 2)
        self.assert_code("MISSING_GENERIC_ARGUMENTS",
                         lambda: validate_java_type_ref("List"))
        self.assert_code("INVALID_GENERIC_ARGUMENTS",
                         lambda: validate_java_type_ref("Map<String>"))
        self.assert_code("UNEXPECTED_GENERIC_ARGUMENTS",
                         lambda: validate_java_type_ref("String<Integer>"))
        self.assert_code("UNSUPPORTED_JAVA_TYPE",
                         lambda: validate_java_type_ref("List<?>"))
        self.assert_code("UNKNOWN_JAVA_TYPE",
                         lambda: validate_java_type_ref("List<Foo>"))
        self.assert_code("INVALID_JAVA_TYPE",
                         lambda: validate_java_type_ref("List<int"))

    def test_overload_resolution_exact_and_no_boxing_guess(self):
        methods = [
            {"name": "f", "parameter_types": ["int"], "signature": "f(int)"},
            {"name": "f", "parameter_types": ["Integer"], "signature": "f(Integer)"},
        ]
        self.assertEqual(resolve_java_overload(methods, ["int"])["signature"], "f(int)")
        self.assertEqual(resolve_java_overload(methods, ["Integer"])["signature"],
                         "f(Integer)")
        caught = self.assert_code("UNKNOWN_OVERLOAD", lambda: resolve_java_overload(
            [methods[1]], ["int"]))
        self.assertEqual(caught.details.get("argument_domains"),
                         ["java:primitive:int"])
        self.assert_code("AMBIGUOUS_OVERLOAD", lambda: resolve_java_overload(
            [methods[0], methods[0]], ["int"]))
        self.assert_code("INCOMPLETE_OVERLOAD_SIGNATURE", lambda: resolve_java_overload(
            [{"name": "f", "parameter_types": ["int"]}], ["int"]))
        bad = dict(methods[0], signature="f(Integer)")
        self.assert_code("INVALID_OVERLOAD_SIGNATURE", lambda: resolve_java_overload(
            [bad], ["int"]))
        self.assert_code("UNKNOWN_JAVA_TYPE", lambda: resolve_java_overload(
            [methods[0]], ["Foo"]))

    def test_method_contract_null_throws_and_resources(self):
        ok = validate_java_method_contract(method_contract())
        self.assertEqual(ok["status"], "VALIDATED")
        self.assertIs(ok["training_eligible"], False)
        missing_throws = {k: v for k, v in method_contract().items() if k != "throws"}
        self.assert_code("MISSING_CONTRACT_FIELD",
                         lambda: validate_java_method_contract(missing_throws))
        missing_null = method_contract()
        del missing_null["nullability"]["arg1"]
        self.assert_code("MISSING_NULL_CONTRACT",
                         lambda: validate_java_method_contract(missing_null))
        dynamic = method_contract()
        dynamic["nullability"]["return"] = {"nullable": False, "match": "dynamic"}
        self.assert_code("INVALID_NULL_CONTRACT",
                         lambda: validate_java_method_contract(dynamic))
        primitive_null = method_contract()
        primitive_null["nullability"]["arg0"] = {"nullable": True, "match": "exact"}
        self.assert_code("INVALID_NULL_CONTRACT",
                         lambda: validate_java_method_contract(primitive_null))
        self.assert_code("INVALID_FIELD", lambda: validate_java_method_contract(
            method_contract(throws="IOException")))
        resources = method_contract(
            resources=[{"name": "a", "type": "AutoCloseable", "owner": "caller"},
                       {"name": "b", "type": "AutoCloseable", "owner": "caller"}],
            close_order=["b", "a"])
        self.assertEqual(validate_java_method_contract(resources)["close_order"],
                         ["b", "a"])
        missing_order = method_contract(
            resources=[{"name": "a", "type": "AutoCloseable", "owner": "caller"}])
        self.assert_code("MISSING_RESOURCE_OWNER",
                         lambda: validate_java_method_contract(missing_order))
        wrong_order = method_contract(
            resources=[{"name": "a", "type": "AutoCloseable", "owner": "caller"},
                       {"name": "b", "type": "AutoCloseable", "owner": "caller"}],
            close_order=["a", "b"])
        self.assert_code("INVALID_RESOURCE_ORDER",
                         lambda: validate_java_method_contract(wrong_order))
        no_owner = method_contract(
            resources=[{"name": "a", "type": "AutoCloseable"}], close_order=["a"])
        self.assert_code("MISSING_RESOURCE_OWNER",
                         lambda: validate_java_method_contract(no_owner))
        not_closeable = method_contract(
            resources=[{"name": "a", "type": "String", "owner": "caller"}],
            close_order=["a"])
        self.assert_code("RESOURCE_TYPE_NOT_CLOSEABLE",
                         lambda: validate_java_method_contract(not_closeable))

    def test_checked_and_wrapping_add(self):
        self.assertEqual(java_checked_add(2 ** 31 - 1, 1),
                         {"status": "Overflow", "value": None, "bits": 32,
                          "training_eligible": False})
        self.assertEqual(java_checked_add(-1, 1),
                         {"status": "Ok", "value": 0, "bits": 32,
                          "training_eligible": False})
        self.assertEqual(java_wrapping_add(2 ** 31 - 1, 1)["value"], -(2 ** 31))
        self.assertEqual(java_checked_add(127, 1, bits=8)["status"], "Overflow")
        self.assert_code("INVALID_JAVA_INT", lambda: java_checked_add(True, 1))
        self.assert_code("INVALID_JAVA_INT", lambda: java_checked_add(2 ** 31, 0))
        self.assert_code("INVALID_FIELD", lambda: java_checked_add(1, 1, bits=12))


class JavaSourceInspectionTests(JavaTestBase):
    CLEAN = ("public class Main { public static void main(String[] a) "
             "{ System.out.println(1); } }")

    def test_clean_source_and_jdk_imports_pass(self):
        source = "import java.util.List;\n" + self.CLEAN
        result = inspect_java_source(source)
        self.assertEqual(result["status"], "INSPECTED")
        self.assertIs(result["rejected"], False)
        self.assertEqual(result["source_digest"],
                         hashlib.sha256(source.encode("utf-8")).hexdigest())
        self.assertEqual(result["external_imports"], [])
        self.assertIs(result["training_eligible"], False)

    def test_forbidden_feature_rejections(self):
        cases = [
            ("ANNOTATION_PROCESSING_REQUIRED",
             "import javax.annotation.processing.AbstractProcessor;\nclass P {}"),
            ("REFLECTION_FORBIDDEN",
             'class R { void f() throws Exception { Class.forName("x"); } }'),
            ("JNI_FORBIDDEN", "class N { native void f(); }"),
            ("FRAMEWORK_INJECTION_FORBIDDEN",
             "class S { @Autowired Object x; }"),
        ]
        for code, source in cases:
            caught = self.assert_code(code,
                                      lambda s=source: inspect_java_source(s))
            self.assertEqual(caught.details.get("line"), 1)
            self.assertIn("source_digest", caught.details)

    def test_external_import_requires_classpath(self):
        source = "import com.example.Lib;\npublic class Main {}"
        caught = self.assert_code("MISSING_CLASSPATH",
                                  lambda: inspect_java_source(source))
        self.assertEqual(caught.details.get("missing_imports"),
                         ["com.example.Lib"])
        with_cp = inspect_java_source(source, classpath=["libs/example.jar"])
        self.assertEqual(with_cp["external_imports"], ["com.example.Lib"])
        with_jp = inspect_java_source(source, jpms_path=["mods/example"])
        self.assertEqual(with_jp["jpms_path"], ["mods/example"])
        self.assert_code("INVALID_FIELD",
                         lambda: inspect_java_source(b"bytes"))
        self.assert_code("INVALID_FIELD",
                         lambda: inspect_java_source("x\x00y"))
        self.assert_code("INVALID_FIELD",
                         lambda: inspect_java_source("class A {}", imports="x"))


class JavaToolchainTests(JavaTestBase):
    CLEAN = JavaSourceInspectionTests.CLEAN

    def test_missing_toolchain_degrades_to_unknown_with_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = detect_java_toolchain(env_path=tmp)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertIs(report["available"], False)
        self.assertIs(report["compatible"], False)
        self.assertIsNone(report["toolchain_version"])
        self.assertIs(report["compile_capable"], False)
        self.assertIs(report["run_capable"], False)
        self.assertIn("missing toolchain", report["reason"])
        self.assertIs(report["training_eligible"], False)
        receipt = verify_java_unit(self.CLEAN, toolchain=report)
        self.assertEqual(receipt["status"], "UNKNOWN")
        self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
        self.assertEqual(receipt["run"]["status"], "NOT_RUN")
        self.assertEqual(receipt["tests"]["status"], "NOT_RUN")
        self.assertEqual(receipt["reason"], report["reason"])
        self.assertIs(receipt["training_eligible"], False)

    def test_version_mismatch_degrades_and_forged_report_rejected(self):
        mismatch = available_toolchain()
        mismatch.update({
            "status": "VERSION_MISMATCH", "available": True,
            "compatible": False, "javac_major": 17, "java_major": 17,
            "javac_version": "javac 17.0.2", "java_version": "java 17.0.2",
            "toolchain_version": "javac 17.0.2",
            "compile_capable": False, "run_capable": False,
            "reason": "toolchain version mismatch: javac major 17, java major 17, required 21",
        })
        receipt = verify_java_unit(self.CLEAN, toolchain=mismatch)
        self.assertEqual(receipt["status"], "UNKNOWN")
        self.assertIn("version mismatch", receipt["reason"])
        self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
        forged = available_toolchain()
        forged["javac_path"] = None
        self.assert_code("INVALID_TOOLCHAIN_EVIDENCE", lambda: verify_java_unit(
            self.CLEAN, toolchain=forged))
        forged = available_toolchain()
        forged["compatible"] = False
        self.assert_code("INVALID_TOOLCHAIN_EVIDENCE", lambda: verify_java_unit(
            self.CLEAN, toolchain=forged))

    def _write_fake_toolchain(self, tmp, javac_body, java_body):
        root = Path(tmp)
        args_file = root / "javac.args"
        javac = root / "javac"
        java = root / "java"
        javac.write_text("#!/bin/sh\n" + javac_body.replace("@ARGS@", str(args_file)),
                         encoding="utf-8")
        javac.chmod(0o755)
        java.write_text("#!/bin/sh\n" + java_body, encoding="utf-8")
        java.chmod(0o755)
        return javac, java, args_file

    def test_real_subprocess_invocation_with_fake_jdk(self):
        javac_body = """
if [ "$1" = "-version" ]; then echo "javac 21.0.1"; exit 0; fi
printf '%s\\n' "$@" > "@ARGS@"
out=""
prev=""
for arg in "$@"; do
  if [ "$prev" = "-d" ]; then out="$arg"; fi
  prev="$arg"
done
if [ -n "$out" ]; then mkdir -p "$out"; : > "$out/Main.class"; fi
exit 0
"""
        java_body = """
if [ "$1" = "-version" ]; then
  echo 'openjdk version "21.0.1" 2023-10-17'
  exit 0
fi
echo "MAIN_OK"
exit 0
"""
        with tempfile.TemporaryDirectory() as tmp:
            javac, java, args_file = self._write_fake_toolchain(
                tmp, javac_body, java_body)
            report = detect_java_toolchain(
                javac_path=str(javac), java_path=str(java))
            self.assertEqual(report["status"], "AVAILABLE")
            self.assertIs(report["compatible"], True)
            self.assertIn("javac 21.0.1", report["toolchain_version"])
            receipt = verify_java_unit(
                self.CLEAN, main_class="Main", toolchain=report)
            self.assertEqual(receipt["status"], "PASSED")
            self.assertEqual(receipt["compile"]["status"], "PASSED")
            self.assertEqual(receipt["run"]["status"], "PASSED")
            self.assertIn("MAIN_OK", receipt["run"]["stdout"])
            args = args_file.read_text(encoding="utf-8").splitlines()
            for flag in ("-proc:none", "--release", "21", "-encoding", "UTF-8"):
                self.assertIn(flag, args)
            self.assertIs(receipt["training_eligible"], False)
            compiled_only = verify_java_unit(self.CLEAN, toolchain=report)
            self.assertEqual(compiled_only["status"], "COMPILED")
            self.assertEqual(compiled_only["run"]["status"], "NOT_RUN")
            no_junit = verify_java_unit(
                self.CLEAN, test_class="MainTest", toolchain=report)
            self.assertEqual(no_junit["status"], "UNKNOWN")
            self.assertEqual(no_junit["compile"]["status"], "PASSED")
            self.assertEqual(no_junit["tests"]["status"], "UNKNOWN")
            fake_jar = Path(tmp) / "junit-console.jar"
            fake_jar.write_bytes(b"not-a-real-jar")
            with_junit = verify_java_unit(
                self.CLEAN, test_class="MainTest", junit_jar=str(fake_jar),
                toolchain=report)
            self.assertEqual(with_junit["status"], "PASSED")
            self.assertEqual(with_junit["tests"]["status"], "PASSED")

    def test_compile_failure_and_empty_output_never_claimed_passed(self):
        failing_body = """
if [ "$1" = "-version" ]; then echo "javac 21.0.1"; exit 0; fi
echo "error: cannot find symbol" >&2
exit 1
"""
        java_body = """
if [ "$1" = "-version" ]; then
  echo 'openjdk version "21.0.1" 2023-10-17'
  exit 0
fi
exit 0
"""
        with tempfile.TemporaryDirectory() as tmp:
            javac, java, _ = self._write_fake_toolchain(tmp, failing_body, java_body)
            report = detect_java_toolchain(javac_path=str(javac), java_path=str(java))
            receipt = verify_java_unit(self.CLEAN, main_class="Main", toolchain=report)
            self.assertEqual(receipt["status"], "FAILED")
            self.assertEqual(receipt["compile"]["status"], "FAILED")
            self.assertEqual(receipt["compile"]["returncode"], 1)
            self.assertIn("cannot find symbol", receipt["compile"]["stderr"])
            self.assertEqual(receipt["run"]["status"], "NOT_RUN")
        empty_body = """
if [ "$1" = "-version" ]; then echo "javac 21.0.1"; exit 0; fi
exit 0
"""
        with tempfile.TemporaryDirectory() as tmp:
            javac, java, _ = self._write_fake_toolchain(tmp, empty_body, java_body)
            report = detect_java_toolchain(javac_path=str(javac), java_path=str(java))
            receipt = verify_java_unit(self.CLEAN, main_class="Main", toolchain=report)
            self.assertEqual(receipt["status"], "UNKNOWN")
            self.assertIn("produced no class files", receipt["reason"])

    def test_real_jdk_compile_and_run_when_available(self):
        report = detect_java_toolchain(required_major=21)
        source = ('public class Hello { public static void main(String[] a) '
                  '{ System.out.println("REAL_OK"); } }')
        if report["status"] != "AVAILABLE":
            self.assertIn(report["status"], ("UNKNOWN", "VERSION_MISMATCH"))
            self.assertIs(report["available"], False)
            self.assertIs(report["compatible"], False)
            self.assertTrue(report["reason"].strip())
            receipt = verify_java_unit(source, main_class="Hello", toolchain=report)
            self.assertEqual(receipt["status"], "UNKNOWN")
            self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
            self.assertEqual(receipt["run"]["status"], "NOT_RUN")
            self.assertIs(receipt["training_eligible"], False)
            bound = bind_java_row({"id": "real-hello"}, self.selection,
                                  toolchain=report,
                                  verification_status=receipt["status"],
                                  source_digest=receipt["source_digest"])
            self.assertIs(bound["training_eligible"], False)
            self.assertIsNone(validate_java_row_binding(bound, self.selection))
            return
        self.assertIs(report["available"], True)
        self.assertIs(report["compatible"], True)
        self.assertEqual(report["required_major"], 21)
        self.assertEqual(report["javac_major"], 21)
        self.assertEqual(report["java_major"], 21)
        self.assertTrue(report["javac_version"].startswith("javac 21."))
        self.assertTrue(report["java_version"].startswith(("openjdk", "java")))
        self.assertTrue(os.path.isfile(report["javac_path"]))
        self.assertTrue(os.path.isfile(report["java_path"]))
        receipt = verify_java_unit(source, main_class="Hello", toolchain=report)
        self.assertEqual(receipt["status"], "PASSED")
        self.assertEqual(receipt["compile"]["status"], "PASSED")
        self.assertEqual(receipt["compile"]["returncode"], 0)
        self.assertEqual(receipt["run"]["status"], "PASSED")
        self.assertEqual(receipt["run"]["returncode"], 0)
        self.assertIn("REAL_OK", receipt["run"]["stdout"])
        self.assertIs(receipt["training_eligible"], False)
        bound = bind_java_row({"id": "real-hello"}, self.selection,
                              toolchain=report,
                              verification_status=receipt["status"],
                              source_digest=receipt["source_digest"])
        self.assertEqual(bound[JAVA_EVIDENCE_FIELD]["toolchain_status"],
                         "AVAILABLE")
        self.assertEqual(bound[JAVA_EVIDENCE_FIELD]["verification_status"],
                         "PASSED")
        self.assertIs(bound["training_eligible"], False)
        self.assertIsNone(validate_java_row_binding(bound, self.selection))

    def test_probe_resolves_java_home_and_keeps_env_path_isolated(self):
        javac_body = ('if [ "$1" = "-version" ]; then echo "javac 21.0.1"; '
                      'exit 0; fi\nexit 0\n')
        java_body = ('if [ "$1" = "-version" ]; then\n'
                     '  echo \'openjdk version "21.0.1" 2023-10-17\'\n'
                     '  exit 0\nfi\nexit 0\n')
        saved = {key: os.environ.get(key)
                 for key in ("PATH", "JAVA_HOME", "JDK_HOME", "JAVA_TOOLCHAIN_PATH")}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                jdk_bin = Path(tmp) / "jdk" / "bin"
                jdk_bin.mkdir(parents=True)
                javac, java, _ = self._write_fake_toolchain(
                    jdk_bin, javac_body, java_body)
                empty = Path(tmp) / "empty"
                empty.mkdir()
                os.environ["PATH"] = ""
                os.environ["JAVA_HOME"] = str(Path(tmp) / "jdk")
                os.environ.pop("JDK_HOME", None)
                os.environ.pop("JAVA_TOOLCHAIN_PATH", None)
                report = detect_java_toolchain(required_major=21)
                self.assertEqual(report["status"], "AVAILABLE")
                self.assertEqual(report["javac_path"], str(javac))
                self.assertEqual(report["java_path"], str(java))
                isolated = detect_java_toolchain(
                    required_major=21, env_path=str(empty))
                self.assertEqual(isolated["status"], "UNKNOWN")
                self.assertIn("missing toolchain", isolated["reason"])
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_real_toolchain_evidence_records_available_version(self):
        report = detect_java_toolchain(required_major=21)
        evidence = java_evidence(self.selection, toolchain=report)
        self.assertEqual(evidence["toolchain_status"], report["status"])
        self.assertEqual(evidence["toolchain_compatible"], report["compatible"])
        self.assertEqual(evidence["toolchain_version"], report["toolchain_version"])
        self.assertEqual(evidence["toolchain_reason"], report["reason"])
        self.assertEqual(evidence["degraded"], report["status"] != "AVAILABLE")
        if report["status"] == "AVAILABLE":
            self.assertEqual(evidence["verification_status"], "NOT_RUN")
            self.assertIs(evidence["degraded"], False)
            self.assertTrue(evidence["toolchain_version"].startswith("javac 21."))
        else:
            self.assertEqual(evidence["verification_status"], "UNKNOWN")
            self.assertIs(evidence["degraded"], True)
        self.assertIs(evidence["training_eligible"], False)

    def test_real_toolchain_type_check_and_version_mismatch(self):
        report = detect_java_toolchain(required_major=21)
        broken = ('public class Broken { public static void main(String[] a) '
                  '{ int x = "not-an-int"; } }')
        if report["status"] != "AVAILABLE":
            self.assertIn(report["status"], ("UNKNOWN", "VERSION_MISMATCH"))
            receipt = verify_java_unit(broken, main_class="Broken",
                                       toolchain=report)
            self.assertEqual(receipt["status"], "UNKNOWN")
            self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
            self.assertNotEqual(receipt["status"], "PASSED")
            return
        wrong = detect_java_toolchain(
            required_major=report["javac_major"] + 1,
            javac_path=report["javac_path"], java_path=report["java_path"])
        self.assertEqual(wrong["status"], "VERSION_MISMATCH")
        self.assertIs(wrong["compatible"], False)
        self.assertIs(wrong["compile_capable"], False)
        degraded = verify_java_unit(self.CLEAN, main_class="Main",
                                    toolchain=wrong)
        self.assertEqual(degraded["status"], "UNKNOWN")
        self.assertEqual(degraded["compile"]["status"], "UNKNOWN")
        self.assertIn("version mismatch", degraded["reason"])
        self.assertNotEqual(degraded["status"], "PASSED")
        failed = verify_java_unit(broken, main_class="Broken", toolchain=report)
        self.assertEqual(failed["status"], "FAILED")
        self.assertEqual(failed["compile"]["status"], "FAILED")
        self.assertNotEqual(failed["compile"]["returncode"], 0)
        self.assertTrue(failed["compile"]["stderr"].strip())
        self.assertEqual(failed["run"]["status"], "NOT_RUN")
        self.assertIs(failed["training_eligible"], False)

    def test_real_toolchain_junit_console_path_with_fixture_jar(self):
        report = detect_java_toolchain(required_major=21)
        source = "public class MainTest {}"
        if report["status"] != "AVAILABLE":
            receipt = verify_java_unit(source, test_class="MainTest",
                                       toolchain=report)
            self.assertEqual(receipt["status"], "UNKNOWN")
            self.assertEqual(receipt["tests"]["status"], "UNKNOWN")
            self.assertNotEqual(receipt["tests"]["status"], "PASSED")
            return
        missing = verify_java_unit(source, test_class="MainTest", toolchain=report)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["compile"]["status"], "PASSED")
        self.assertEqual(missing["tests"]["status"], "UNKNOWN")
        self.assertIn("JUnit launcher jar", missing["reason"])
        launcher = (
            "package org.junit.platform.console;\n"
            "public class ConsoleLauncher {\n"
            "  public static void main(String[] args) {\n"
            "    boolean fail = false;\n"
            "    for (String arg : args) {\n"
            "      if (arg.contains(\"Fail\")) { fail = true; }\n"
            "    }\n"
            "    System.out.println(\"FIXTURE_CONSOLE_OK\");\n"
            "    if (fail) { System.exit(1); }\n"
            "  }\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "src" / "org" / "junit" / "platform" / "console"
            src_dir.mkdir(parents=True)
            launcher_src = src_dir / "ConsoleLauncher.java"
            launcher_src.write_text(launcher, encoding="utf-8")
            fixture_classes = root / "fixture-classes"
            fixture_classes.mkdir()
            compiled = subprocess.run(
                [report["javac_path"], "-proc:none", "--release", "21",
                 "-encoding", "UTF-8", "-d", str(fixture_classes),
                 str(launcher_src)],
                capture_output=True, text=True, check=False)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            fixture_jar = root / "junit-console-fixture.jar"
            with zipfile.ZipFile(fixture_jar, "w") as archive:
                for class_file in fixture_classes.rglob("*.class"):
                    archive.write(class_file,
                                  class_file.relative_to(fixture_classes).as_posix())
            passed = verify_java_unit(source, test_class="MainTest",
                                      junit_jar=str(fixture_jar), toolchain=report)
            self.assertEqual(passed["status"], "PASSED")
            self.assertEqual(passed["compile"]["status"], "PASSED")
            self.assertEqual(passed["tests"]["status"], "PASSED")
            self.assertIn("FIXTURE_CONSOLE_OK", passed["tests"]["stdout"])
            failed = verify_java_unit("public class FailTest {}",
                                      test_class="FailTest",
                                      junit_jar=str(fixture_jar), toolchain=report)
            self.assertEqual(failed["status"], "FAILED")
            self.assertEqual(failed["compile"]["status"], "PASSED")
            self.assertEqual(failed["tests"]["status"], "FAILED")
            self.assertEqual(failed["tests"]["returncode"], 1)
            self.assertIs(failed["training_eligible"], False)


class JavaBindingTests(JavaTestBase):
    def test_bind_java_row_sidecars_and_false_training_flag(self):
        row = {"id": "row-1", "payload": {"nested": [1, 2]},
               "training_eligible": True}
        original = copy.deepcopy(row)
        bound = bind_java_row(row, self.selection,
                              toolchain=unknown_toolchain())
        self.assertIsNot(bound, row)
        self.assertEqual(row, original)
        self.assertNotIn(BINDING_FIELD, row)
        self.assertNotIn(JAVA_EVIDENCE_FIELD, row)
        self.assertIs(bound["training_eligible"], False)
        self.assertEqual(set(bound) - set(row),
                         {BINDING_FIELD, JAVA_EVIDENCE_FIELD})
        expected_binding = {field: getattr(self.selection, field)
                            for field in BINDING_FIELDS}
        self.assertEqual(bound[BINDING_FIELD], expected_binding)
        evidence = bound[JAVA_EVIDENCE_FIELD]
        self.assertEqual(set(evidence), set(JAVA_EVIDENCE_FIELDS))
        self.assertEqual(evidence["language"], "Java")
        self.assertEqual(evidence["language_version"], "21")
        self.assertEqual(evidence["profile_ref"], self.selection.profile_ref)
        self.assertEqual(evidence["toolchain_status"], "UNKNOWN")
        self.assertIs(evidence["degraded"], True)
        self.assertEqual(evidence["verification_status"], "UNKNOWN")
        self.assertEqual(evidence["semantic_checks"][0]["code"], "JA.TOOLCHAIN")
        self.assertEqual(evidence["semantic_checks"][0]["status"], "UNKNOWN")
        self.assertIs(evidence["training_eligible"], False)
        self.assertIsNone(validate_java_row_binding(bound, self.selection))
        self.assertIsNone(validate_java_batch([bound], self.selection))
        self.assertIsNone(validate_java_batch([bound]))
        available = bind_java_row(
            {"id": "row-2"}, self.selection, toolchain=available_toolchain(),
            verification_status="PASSED", source_digest="a" * 64,
            semantic_checks=[{"code": "JA.TYPE", "status": "PASSED",
                              "reason": "type table checked"}])
        self.assertEqual(available[JAVA_EVIDENCE_FIELD]["toolchain_status"],
                         "AVAILABLE")
        self.assertEqual(available[JAVA_EVIDENCE_FIELD]["verification_status"],
                         "PASSED")
        self.assertIs(available[JAVA_EVIDENCE_FIELD]["degraded"], False)
        self.assertIsNone(validate_java_row_binding(available, self.selection))

    def test_bind_java_row_refuses_conflicts_and_python_selection(self):
        first = bind_java_row({"id": "row-1"}, self.selection,
                              toolchain=unknown_toolchain())
        same = bind_java_row(first, self.selection,
                             toolchain=unknown_toolchain())
        self.assertEqual(same, first)
        self.assertIsNot(same[JAVA_EVIDENCE_FIELD], first[JAVA_EVIDENCE_FIELD])
        other = copy.deepcopy(first)
        other[JAVA_EVIDENCE_FIELD]["toolchain_reason"] = "different reason"
        self.assert_code("BINDING_CONFLICT", lambda: bind_java_row(
            other, self.selection, toolchain=unknown_toolchain()))
        extra = copy.deepcopy(first)
        extra[JAVA_EVIDENCE_FIELD]["extra"] = "x"
        self.assert_code("BINDING_CONFLICT", lambda: bind_java_row(
            extra, self.selection, toolchain=unknown_toolchain()))
        python_desc = python_profile_description()
        python_registry = Registry()
        register_python_profile(python_registry)
        python_target = {
            "paths": ["pkg/a.py"], "profile_id": python_desc.profile_id,
            "revision": python_desc.revision, "language": "Python",
            "language_version": python_desc.language_version,
            "toolchain_version": "CPython 3.12.16",
            "dependency_digest": "d" * 64, "build_digest": "3" * 64,
            "rules_digest": python_desc.rules_digest, "scope_ref": "scope:py",
            "build_ref": "manifest:py", "evidence_refs": ["manifest:py"],
        }
        python_selection = python_registry.select(
            snapshot_with_targets({"py-test": python_target}),
            "pkg/a.py", "py-test")
        self.assert_code("LANGUAGE_CONFLICT", lambda: bind_java_row(
            {"id": "py-row"}, python_selection, toolchain=unknown_toolchain()))
        self.assert_code("LANGUAGE_CONFLICT",
                         lambda: java_evidence(python_selection,
                                               toolchain=unknown_toolchain()))
        python_bound = bind_row({"id": "py-row"}, python_selection)
        self.assert_code("LANGUAGE_CONFLICT",
                         lambda: validate_java_row_binding(python_bound,
                                                           python_selection))

    def test_validate_java_row_binding_rejects_tampering_and_forged_pass(self):
        bound = bind_java_row({"id": "row-1"}, self.selection,
                              toolchain=unknown_toolchain())
        self.assert_code("INVALID_JAVA_EVIDENCE", lambda: java_evidence(
            self.selection, toolchain=unknown_toolchain(),
            verification_status="PASSED"))
        no_evidence = bind_row({"id": "row-1"}, self.selection)
        caught = self.assert_code("MISSING_JAVA_EVIDENCE", lambda: validate_java_row_binding(
            no_evidence, self.selection))
        self.assertIn(JAVA_EVIDENCE_FIELD, caught.details.get("missing", []))
        no_binding = {"id": "row-1",
                      JAVA_EVIDENCE_FIELD: bound[JAVA_EVIDENCE_FIELD]}
        self.assert_code("MISSING_BINDING", lambda: validate_java_row_binding(
            no_binding, self.selection))
        tampered_binding = copy.deepcopy(bound)
        tampered_binding[BINDING_FIELD]["profile_ref"] = "pForged"
        self.assert_code("BINDING_MISMATCH", lambda: validate_java_row_binding(
            tampered_binding, self.selection))
        tampered_evidence = copy.deepcopy(bound)
        tampered_evidence[JAVA_EVIDENCE_FIELD]["profile_ref"] = "pForged"
        caught = self.assert_code("INVALID_JAVA_EVIDENCE", lambda: validate_java_row_binding(
            tampered_evidence, self.selection))
        self.assertEqual(caught.details.get("field"), "profile_ref")
        for field, value in (("language", "Python"),
                             ("toolchain_status", "BROKEN"),
                             ("degraded", False),
                             ("verification_status", "PASSED"),
                             ("training_eligible", True),
                             ("source_digest", "bad")):
            tampered = copy.deepcopy(bound)
            tampered[JAVA_EVIDENCE_FIELD][field] = value
            self.assert_code("INVALID_JAVA_EVIDENCE", lambda t=tampered: validate_java_row_binding(
                t, self.selection))
        forged = copy.deepcopy(bound)
        forged[JAVA_EVIDENCE_FIELD]["verification_status"] = "PASSED"
        self.assert_code("INVALID_JAVA_EVIDENCE", lambda: validate_java_row_binding(
            forged, self.selection))
        other_snapshot = java_snapshot(self.description, build_digest="2" * 64)
        other_selection = select_java(self.registry, other_snapshot,
                                      "src/Main.java", "java-main")
        other_bound = bind_java_row({"id": "row-2"}, other_selection,
                                    toolchain=unknown_toolchain())
        caught = self.assert_code("BINDING_MISMATCH", lambda: validate_java_row_binding(
            other_bound, self.selection))
        self.assertIn("build_digest", {item["field"] for item in caught.details["mismatches"]})

    def test_validate_java_batch_same_and_mixed(self):
        rows = [bind_java_row({"id": f"row-{index}"}, self.selection,
                              toolchain=unknown_toolchain()) for index in range(3)]
        self.assertIsNone(validate_java_batch(rows, self.selection))
        self.assertIsNone(validate_java_batch(rows, [self.selection] * len(rows)))
        self.assertIsNone(validate_java_batch(rows))
        other_snapshot = java_snapshot(
            self.description, build_digest="2" * 64,
            scope_ref="scope:java-other", build_ref="manifest:java-other")
        other_selection = select_java(self.registry, other_snapshot,
                                      "src/Main.java", "java-main")
        mixed = [rows[0], bind_java_row({"id": "row-other"}, other_selection,
                                        toolchain=unknown_toolchain())]
        caught = self.assert_code("BATCH_MISMATCH", lambda: validate_java_batch(
            mixed, [self.selection, other_selection]))
        self.assertEqual(caught.details["mismatches"][0]["index"], 1)
        self.assertEqual(caught.details["mismatches"][0]["row_index"], 1)
        self.assertIn("build_digest", caught.details["mismatches"][0]["changed"])
        caught = self.assert_code("BATCH_MISMATCH",
                                  lambda: validate_java_batch(mixed))
        self.assertEqual(caught.details["mismatches"][0]["row_index"], 1)
        missing_evidence = copy.deepcopy(rows)
        del missing_evidence[1][JAVA_EVIDENCE_FIELD]
        caught = self.assert_code("MISSING_JAVA_EVIDENCE",
                                  lambda: validate_java_batch(missing_evidence))
        self.assertEqual(caught.details.get("row_index"), 1)
        tampered = copy.deepcopy(rows)
        tampered[1][JAVA_EVIDENCE_FIELD]["profile_ref"] = "pForged"
        caught = self.assert_code("INVALID_JAVA_EVIDENCE",
                                  lambda: validate_java_batch(tampered))
        self.assertEqual(caught.details.get("row_index"), 1)
        self.assert_code("INVALID_BATCH",
                         lambda: validate_java_batch(rows, [self.selection]))
        self.assert_code("INVALID_BATCH",
                         lambda: validate_java_batch([], self.selection))


class JavaIsolationTests(unittest.TestCase):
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
from data_factory.language_adapters.java import register_java_profile
from data_factory.language_adapters.java import java_profile_description

registry = Registry()
description = register_java_profile(registry)
if description.language != "Java" or java_profile_description() != description:
    raise SystemExit("unexpected java profile")
print("OK")
'''
        flags = ["-B"] + (["-O"] if sys.flags.optimize else [])
        result = subprocess.run(
            [sys.executable, *flags, "-c", script], cwd=ROOT,
            capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "OK")


if __name__ == "__main__":
    unittest.main()
