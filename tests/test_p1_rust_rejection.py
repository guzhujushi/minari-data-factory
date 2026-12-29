"""Systematic offline rejection tests for the P1 Rust adapter.

Basis:
- docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md §2.2, §4.1 Rust
  row, §5.1, and §9.1 P1-02.
- reports/data_factory/P1_RS_ADAPTER_20261229.md "语义差异与显式检查/拒绝".

Every negative case must raise an explicit ``ProfileRegistryError`` or produce
an explicit ``FAIL``/``UNKNOWN`` receipt.  No case may become ``PASS`` by
fallback, and no fake toolchain, fixture, or test result is production data.
These tests never touch the network, teacher/model APIs, ``.env``, secrets, or
``reports/data_factory/runs/``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from data_factory.language_adapters import rust as rust_adapter
from data_factory.language_adapters.python import (
    python_profile_description,
    register_python_profile,
    select_python,
)
from data_factory.profile_binding import BINDING_FIELD
from data_factory.profile_registry import (
    ProfileDescription,
    ProfileRegistryError,
    Registry,
    Selection,
)

RULES_TYPES = {
    "I32": {
        "domain": "rust2021:r1:i32",
        "match": "exact",
        "nullable": False,
        "traits": ["Copy"],
    },
    "Outcome": {
        "domain": "rust2021:r1:Result_i32_Overflow",
        "match": "exact",
        "nullable": False,
        "traits": [],
    },
}


def rust_rules(*, revision=1, types=None, **overrides):
    row = {
        "id": "rust-edition2021-safe",
        "revision": revision,
        "edition": "2021",
        "safety": "safe",
        "types": copy.deepcopy(RULES_TYPES if types is None else types),
        "rules": {"checked": "explicit_i32_overflow"},
        "capabilities": {"strict_body": False, "local_plan": True},
    }
    row.update(overrides)
    return row


def rust_target_row(description, *, types=None, **overrides):
    row = {
        "paths": ["crates/core/src/lib.rs"],
        "profile_id": description.profile_id,
        "revision": description.revision,
        "language": description.language,
        "language_version": description.language_version,
        "toolchain_version": "rustc 1.75.0",
        "dependency_digest": "d" * 64,
        "build_digest": "1" * 64,
        "rules_digest": description.rules_digest,
        "scope_ref": "scope:crates-core",
        "build_ref": "manifest:crates-core",
        "evidence_refs": ["manifest:crates-core", "lock:crates-core"],
        "edition": "2021",
        "features": [],
        "panic": "unwind",
        "overflow_checks": True,
        "types": copy.deepcopy(RULES_TYPES if types is None else types),
    }
    row.update(overrides)
    return row


def make_snapshot(targets):
    blobs = {}
    for target in targets.values():
        for path in target.get("paths", []):
            blobs.setdefault(path, hashlib.sha256(path.encode("utf-8")).hexdigest())
    return {
        "repo": "repo:fixture",
        "commit": "c" * 40,
        "blobs": blobs,
        "build_targets": targets,
    }


def python_target_row(description):
    return {
        "paths": ["pkg/a.py"],
        "profile_id": description.profile_id,
        "revision": description.revision,
        "language": description.language,
        "language_version": description.language_version,
        "toolchain_version": "CPython 3.12.16",
        "dependency_digest": "d" * 64,
        "build_digest": "2" * 64,
        "rules_digest": description.rules_digest,
        "scope_ref": "scope:py",
        "build_ref": "manifest:py",
        "evidence_refs": ["manifest:py"],
    }


def write_executable(directory, name, text):
    path = Path(directory) / name
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


def write_python_executable(directory, name, body):
    return write_executable(directory, name, "#!" + sys.executable + "\n" + body)


def write_crate(root, manifest, files=None):
    root = Path(root)
    (root / "src").mkdir(parents=True, exist_ok=True)
    manifest_path = root / "Cargo.toml"
    if isinstance(manifest, bytes):
        manifest_path.write_bytes(manifest)
    else:
        manifest_path.write_text(manifest, encoding="utf-8")
    for rel, content in (files or {}).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    return root


class RustRejectionBase(unittest.TestCase):
    def setUp(self):
        self.description = rust_adapter.rust_profile_description()
        self.registry = Registry()
        rust_adapter.register_rust_profile(self.registry)
        self.target = rust_target_row(self.description)
        self.snapshot = make_snapshot({"crates-core": self.target})
        self.selection = rust_adapter.select_rust(
            self.registry, self.snapshot, "crates/core/src/lib.rs", "crates-core")

    def assert_code(self, code, fn, *, reason=None, status=None):
        with self.assertRaises(ProfileRegistryError) as caught:
            fn()
        exc = caught.exception
        self.assertEqual(exc.code, code)
        self.assertIsInstance(exc.message, str)
        self.assertTrue(exc.message)
        self.assertIsInstance(exc.details, dict)
        if reason is not None:
            self.assertEqual(exc.details.get("reason"), reason)
        if status is not None:
            self.assertEqual(exc.details.get("status"), status)
        return exc

    def assert_not_pass(self, receipt):
        self.assertIsInstance(receipt, dict)
        self.assertNotEqual(receipt.get("status"), rust_adapter.STATUS_PASS)
        self.assertIs(receipt.get("training_eligible"), False)
        self.assertIs(receipt.get("formal_export"), False)


class RustSourceCompileRejectionTests(RustRejectionBase):
    def test_real_rustc_rejects_syntax_type_and_borrow_errors_never_pass(self):
        host = rust_adapter.probe_rust_tooling()
        if host["status"] != rust_adapter.STATUS_OK:
            receipt = rust_adapter.verify_rust_source(
                "pub fn broken( {", expected_version="rustc 1.75.0")
            self.assertEqual(receipt["status"], rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(receipt["configs"], [])
            self.assert_not_pass(receipt)
            return
        expected = "rustc " + host["rustc"]["numeric_version"]
        cases = {
            "syntax": "pub fn broken( {",
            "type": "pub fn bad() -> i32 { let _x: i32 = true; 0 }",
            "borrow": (
                'pub fn bad() -> String { '
                'let s = String::from("a"); let _t = s; s }'
            ),
            "undefined": "pub fn bad() -> i32 { missing_symbol() }",
        }
        for label, source in cases.items():
            with self.subTest(case=label):
                receipt = rust_adapter.verify_rust_source(
                    source, expected_version=expected, overflow_checks=True)
                self.assertEqual(receipt["status"], rust_adapter.STATUS_FAIL)
                self.assertEqual(receipt["reason"], "RUSTC_VERIFICATION_FAILED")
                self.assertNotEqual(receipt["status"], rust_adapter.STATUS_PASS)
                self.assertEqual(len(receipt["configs"]), 1)
                config = receipt["configs"][0]
                self.assertEqual(config["status"], rust_adapter.STATUS_FAIL)
                self.assertNotEqual(config["compile"]["returncode"], 0)
                self.assertIn("error", config["compile"]["stderr"])
                self.assertIsNone(rust_adapter.validate_rust_receipt(receipt))
                self.assert_not_pass(receipt)

    def test_forbidden_source_constructs_rejected_before_toolchain(self):
        cases = (
            ("pub unsafe fn f() {}", "unsafe_forbidden"),
            ('extern "C" fn f() {}', "ffi_forbidden"),
            ("#[proc_macro] pub fn f() {}", "proc_macro_forbidden"),
            ("#[no_mangle] pub fn f() {}", "ffi_attribute_forbidden"),
            ('#[export_name = "exported"] pub fn f() {}',
             "ffi_attribute_forbidden"),
            ('#[link_section = ".text"] pub fn f() {}',
             "ffi_attribute_forbidden"),
            ('pub fn f() { include!("x.rs"); }', "include_macro_forbidden"),
            ('pub fn f() { let _ = include_str!("x.txt"); }',
             "include_macro_forbidden"),
            ('pub fn f() { let _ = include_bytes!("x.bin"); }',
             "include_macro_forbidden"),
            ("macro_rules! m { () => {} }", "complex_macro_forbidden"),
        )
        for source, reason in cases:
            with self.subTest(reason=reason, source=source):
                caught = self.assert_code(
                    "UNSUPPORTED_RUST_CONSTRUCT",
                    lambda source=source: rust_adapter.validate_rust_source(source),
                    reason=reason, status=rust_adapter.STATUS_REJECTED)
                self.assertTrue(caught.details.get("construct"))
        self.assertIsNone(rust_adapter.validate_rust_source(
            "pub fn f(x: i32) -> i32 { x.checked_add(1).unwrap_or(0) }\n"))
        self.assert_code(
            "UNSUPPORTED_RUST_CONSTRUCT",
            lambda: rust_adapter.verify_rust_source(
                "pub unsafe fn f() {}", expected_version="rustc 1.75.0",
                rustc_path="/nonexistent/rustc"),
            reason="unsafe_forbidden", status=rust_adapter.STATUS_REJECTED)


class RustTypeRejectionTests(RustRejectionBase):
    @staticmethod
    def entry(**overrides):
        row = {
            "domain": "rust2021:r1:i32",
            "match": "exact",
            "nullable": False,
            "traits": ["Copy"],
        }
        row.update(overrides)
        return row

    def test_type_table_rejections_and_revision_domains(self):
        for types in (None, {}):
            with self.subTest(types=types):
                self.assert_code(
                    "MISSING_TYPE_TABLE",
                    lambda types=types: rust_adapter.validate_rust_type_table(types),
                    status=rust_adapter.STATUS_UNKNOWN)
        for types in ([], "I32", 1):
            with self.subTest(types=types):
                self.assert_code(
                    "INVALID_TYPE_TABLE",
                    lambda types=types: rust_adapter.validate_rust_type_table(types))
        bad_refs = ("", " I32", "1I32", "A" * 49, 1)
        for ref in bad_refs:
            with self.subTest(ref=ref):
                self.assert_code(
                    "INVALID_TYPE_TABLE", lambda ref=ref: (
                        rust_adapter.validate_rust_type_table({ref: self.entry()})))
        self.assert_code(
            "INVALID_TYPE_TABLE",
            lambda: rust_adapter.validate_rust_type_table({"I32": "not-a-mapping"}))
        self.assert_code(
            "INVALID_TYPE_TABLE",
            lambda: rust_adapter.validate_rust_type_table(
                {"I32": self.entry(extra_field=1)}))
        for domain in (None, "", " ", " rust2021:r1:i32"):
            with self.subTest(domain=domain):
                self.assert_code(
                    "MISSING_FIELD",
                    lambda domain=domain: rust_adapter.validate_rust_type_table(
                        {"I32": self.entry(domain=domain)}))
        for domain in ("python-3.12:r3:int", "rust2021:r0:i32",
                       "rust2021:r1:"):
            with self.subTest(domain=domain):
                caught = self.assert_code(
                    "PROFILE_MISMATCH",
                    lambda domain=domain: rust_adapter.validate_rust_type_table(
                        {"I32": self.entry(domain=domain)}),
                    status=rust_adapter.STATUS_REJECTED)
                self.assertEqual(caught.details.get("field"), "domain")
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: rust_adapter.validate_rust_type_table(
                {"I32": self.entry(domain="rust2021:r2:i32")}, revision=1))
        mixed = {
            "I32": self.entry(),
            "J64": self.entry(domain="rust2021:r2:i64"),
        }
        caught = self.assert_code(
            "PROFILE_MISMATCH",
            lambda: rust_adapter.validate_rust_type_table(mixed))
        self.assertEqual(caught.details.get("revisions"), [1, 2])
        for match in ("dynamic", None, ""):
            with self.subTest(match=match):
                self.assert_code(
                    "UNSUPPORTED_TYPE_MATCH",
                    lambda match=match: rust_adapter.validate_rust_type_table(
                        {"I32": self.entry(match=match)}),
                    status=rust_adapter.STATUS_UNKNOWN)
        for nullable in (0, 1, "false", []):
            with self.subTest(nullable=nullable):
                self.assert_code(
                    "INVALID_TYPE_TABLE",
                    lambda nullable=nullable: rust_adapter.validate_rust_type_table(
                        {"I32": self.entry(nullable=nullable)}))
        bad_traits = ("Copy", 1, {"Copy": True}, ["", " "], ["Copy", "Copy"],
                      [1], [" Copy"])
        for traits in bad_traits:
            with self.subTest(traits=traits):
                self.assert_code(
                    "INVALID_TYPE_TABLE",
                    lambda traits=traits: rust_adapter.validate_rust_type_table(
                        {"I32": self.entry(traits=traits)}))
        for revision in (0, True, "1"):
            with self.subTest(revision=revision):
                self.assert_code(
                    "INVALID_REVISION",
                    lambda revision=revision: rust_adapter.validate_rust_type_table(
                        RULES_TYPES, revision=revision))
        normalized = rust_adapter.validate_rust_type_table(RULES_TYPES, revision=1)
        self.assertEqual(normalized["I32"]["traits"], ("Copy",))
        self.assertEqual(normalized["I32"]["domain"], "rust2021:r1:i32")

    def test_unknown_type_and_unproven_trait_are_unknown_not_fallback(self):
        for bad_ref in ("", " I32", None, 1):
            with self.subTest(type_ref=bad_ref):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda bad_ref=bad_ref: rust_adapter.resolve_rust_type_ref(
                        bad_ref, types=RULES_TYPES))
        for kwargs in ({}, {"types": {}}, {"types": None}):
            with self.subTest(kwargs=kwargs):
                self.assert_code(
                    "MISSING_TYPE_TABLE",
                    lambda kwargs=kwargs: rust_adapter.resolve_rust_type_ref(
                        "I32", **kwargs),
                    status=rust_adapter.STATUS_UNKNOWN)
        huge_ref = "T" * 10000
        for ref in ("int", "usize", "Vec", huge_ref):
            with self.subTest(type_ref=ref[:24]):
                caught = self.assert_code(
                    "UNKNOWN_TYPE_REF",
                    lambda ref=ref: rust_adapter.resolve_rust_type_ref(
                        ref, types=RULES_TYPES),
                    status=rust_adapter.STATUS_UNKNOWN,
                    reason="TYPE_NOT_IN_TABLE")
                self.assertEqual(caught.details.get("type_ref"), ref)
                self.assertEqual(caught.details.get("available"),
                                 sorted(RULES_TYPES))
        python_desc = python_profile_description()
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: rust_adapter.resolve_rust_type_ref(
                "I32", profile=python_desc, types=RULES_TYPES))
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: rust_adapter.resolve_rust_type_ref(
                "I32", profile={"language": "Python", "types": RULES_TYPES}))
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: rust_adapter.resolve_rust_type_ref(
                "I32", profile={"language": "Rust", "revision": 2,
                                "types": RULES_TYPES}))
        resolved = rust_adapter.resolve_rust_type_ref("I32", types=RULES_TYPES)
        self.assertEqual(resolved["status"], "KNOWN")
        self.assertEqual(resolved["domain"], "rust2021:r1:i32")
        self.assertEqual(resolved["traits"], ["Copy"])
        self.assertIs(resolved["training_eligible"], False)

        proven = rust_adapter.require_rust_trait(
            "I32", "Copy", types=RULES_TYPES)
        self.assertTrue(proven["proven"])
        self.assertIs(proven["training_eligible"], False)
        for trait in ("Send", "Sync", "Clone", "X" * 10000):
            with self.subTest(trait=trait[:24]):
                caught = self.assert_code(
                    "UNKNOWN_TRAIT",
                    lambda trait=trait: rust_adapter.require_rust_trait(
                        "I32", trait, types=RULES_TYPES),
                    status=rust_adapter.STATUS_UNKNOWN,
                    reason="TRAIT_REQUIRES_COMPILER")
                self.assertEqual(caught.details.get("trait"), trait)
        for trait in ("", " Copy", None, 1):
            with self.subTest(trait=trait):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda trait=trait: rust_adapter.require_rust_trait(
                        "I32", trait, types=RULES_TYPES))


class RustProfileSelectionRejectionTests(RustRejectionBase):
    def test_profile_and_selection_version_language_conflicts(self):
        missing_id = {"revision": 1, "types": RULES_TYPES}
        caught = self.assert_code(
            "MISSING_FIELD",
            lambda: rust_adapter.rust_profile_description(rules=missing_id))
        self.assertIn("id", caught.details.get("missing", []))
        missing_rev = {"id": "r", "types": RULES_TYPES}
        caught = self.assert_code(
            "MISSING_FIELD",
            lambda: rust_adapter.rust_profile_description(rules=missing_rev))
        self.assertIn("revision", caught.details.get("missing", []))
        for profile_id in ("", " r", 1):
            with self.subTest(profile_id=profile_id):
                code = "MISSING_FIELD" if profile_id == "" else "INVALID_FIELD"
                self.assert_code(
                    code,
                    lambda profile_id=profile_id: rust_adapter.rust_profile_description(
                        rules=rust_rules(id=profile_id)))
        for revision in (0, True, "1"):
            with self.subTest(revision=revision):
                self.assert_code(
                    "INVALID_REVISION",
                    lambda revision=revision: rust_adapter.rust_profile_description(
                        rules=rust_rules(revision=revision)))
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: rust_adapter.rust_profile_description(
                rules=rust_rules(edition="2018")))
        for bad_types in (None, {}):
            with self.subTest(bad_types=bad_types):
                self.assert_code(
                    "MISSING_TYPE_TABLE",
                    lambda bad_types=bad_types: rust_adapter.rust_profile_description(
                        rules={**rust_rules(), "types": bad_types}),
                    status=rust_adapter.STATUS_UNKNOWN)
        no_types = rust_rules()
        del no_types["types"]
        self.assert_code(
            "MISSING_TYPE_TABLE",
            lambda: rust_adapter.rust_profile_description(rules=no_types))
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: rust_adapter.rust_profile_description(
                rules=rust_rules(), language="Python"))
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: rust_adapter.rust_profile_description(
                rules=rust_rules(), language_version="2018"))
        for caps in ((), "types", ["types", "types"], ["bad name"]):
            with self.subTest(capabilities=caps):
                self.assert_code(
                    "INVALID_PROFILE",
                    lambda caps=caps: rust_adapter.rust_profile_description(
                        rules=rust_rules(), capabilities=caps))
        self.assert_code(
            "INVALID_FIELD",
            lambda: rust_adapter.rust_profile_description(
                rules=rust_rules(), rules_path=Path("ignored.json")))
        self.assert_code(
            "INVALID_FIELD",
            lambda: rust_adapter.register_rust_profile(object()))

        unregistered = Registry()
        self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: rust_adapter.select_rust(
                unregistered, self.snapshot, "crates/core/src/lib.rs",
                "crates-core"))
        for override, code in (
            ({"language_version": "2018"}, "PROFILE_MISMATCH"),
            ({"edition": "2018"}, "PROFILE_MISMATCH"),
            ({"rules_digest": "f" * 64}, "PROFILE_MISMATCH"),
            ({"features": "all"}, "INVALID_FIELD"),
            ({"language": "Python"}, "PROFILE_MISMATCH"),
        ):
            with self.subTest(override=override):
                snapshot = make_snapshot({"crates-core": rust_target_row(
                    self.description, **override)})
                self.assert_code(
                    code,
                    lambda snapshot=snapshot: rust_adapter.select_rust(
                        self.registry, snapshot, "crates/core/src/lib.rs",
                        "crates-core"))
        for types in (None, {}):
            with self.subTest(types=types):
                target = rust_target_row(self.description)
                target["types"] = types
                snapshot = make_snapshot({"crates-core": target})
                self.assert_code(
                    "MISSING_TYPE_TABLE",
                    lambda snapshot=snapshot: rust_adapter.select_rust(
                        self.registry, snapshot, "crates/core/src/lib.rs",
                        "crates-core"),
                    status=rust_adapter.STATUS_UNKNOWN)
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: rust_adapter.select_rust(
                self.registry, self.snapshot, "crates/core/src/lib.rs",
                "crates-core", requested_language="Python"))

    def test_python_registry_and_selection_never_fallback(self):
        both = Registry()
        rust_adapter.register_rust_profile(both)
        python_desc = register_python_profile(both)
        python_snapshot = make_snapshot(
            {"py": python_target_row(python_desc)})
        python_selection = select_python(
            both, python_snapshot, "pkg/a.py", "py")
        self.assertIsInstance(python_selection, Selection)
        caught = self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: rust_adapter.select_rust(
                both, python_snapshot, "pkg/a.py", "py"))
        self.assertEqual(caught.details.get("selection_language"), "Python")
        self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: rust_adapter.select_rust(
                self.registry, python_snapshot, "pkg/a.py", "py"))
        self.assertEqual(
            rust_adapter.select_rust(
                both, self.snapshot, "crates/core/src/lib.rs",
                "crates-core").language, "Rust")
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: rust_adapter.resolve_rust_type_ref(
                "I32", profile={
                    "language": "Rust",
                    "types": {"I32": {
                        "domain": "python-3.12:r3:int",
                        "match": "exact", "nullable": False, "traits": [],
                    }},
                }))

        bound = rust_adapter.bind_rust_row({"id": "rust-row"}, self.selection)
        self.assertIs(bound["training_eligible"], False)
        self.assertEqual(bound[BINDING_FIELD]["profile_id"],
                         self.description.profile_id)
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: rust_adapter.bind_rust_row({"id": "x"}, python_selection))
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: rust_adapter.validate_rust_row(bound, python_selection))
        caught = self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: rust_adapter.validate_rust_batch(
                [bound], [python_selection]))
        self.assertEqual(caught.details.get("row_index"), 0)
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: rust_adapter.validate_rust_batch(
                [bound], python_selection))
        for bad_selection in ({"not": "a selection"}, None, "Rust"):
            with self.subTest(bad_selection=bad_selection):
                self.assert_code(
                    "INVALID_SELECTION",
                    lambda bad_selection=bad_selection: rust_adapter.bind_rust_row(
                        {"id": "x"}, bad_selection))


class RustToolchainRejectionTests(RustRejectionBase):
    def test_toolchain_missing_and_probe_failures_are_unknown(self):
        missing = rust_adapter.probe_rust_tooling(
            rustc_path="/nonexistent/p1-rustc",
            cargo_path="/nonexistent/p1-cargo", require_cargo=True)
        self.assertEqual(missing["status"], rust_adapter.STATUS_UNKNOWN)
        self.assertEqual(missing["reason"], "TOOLCHAIN_MISSING")
        self.assertEqual(missing["rustc"]["status"], rust_adapter.STATUS_UNKNOWN)
        self.assertEqual(missing["cargo"]["status"], rust_adapter.STATUS_UNKNOWN)
        self.assertIs(missing["training_eligible"], False)
        checked = rust_adapter.check_rust_version("rustc 1.75.0", probe=missing)
        self.assertEqual(checked["status"], rust_adapter.STATUS_UNKNOWN)
        self.assertEqual(checked["reason"], "TOOLCHAIN_MISSING")
        receipt = rust_adapter.verify_rust_source(
            "pub fn f() {}", expected_version="rustc 1.75.0",
            rustc_path="/nonexistent/p1-rustc")
        self.assertEqual(receipt["status"], rust_adapter.STATUS_UNKNOWN)
        self.assertEqual(receipt["reason"], "TOOLCHAIN_MISSING")
        self.assertEqual(receipt["configs"], [])
        self.assert_not_pass(receipt)
        self.assertIsNone(rust_adapter.validate_rust_receipt(receipt))

        with tempfile.TemporaryDirectory() as tmp:
            crate = write_crate(
                Path(tmp) / "crate",
                '[package]\nname="probe"\nversion="0.1.0"\nedition="2021"\n',
                {"src/lib.rs": "pub fn f() -> i32 { 1 }\n"})
            crate_receipt = rust_adapter.verify_rust_crate(
                crate, expected_version="rustc 1.75.0",
                rustc_path="/nonexistent/p1-rustc",
                cargo_path="/nonexistent/p1-cargo")
            self.assertEqual(crate_receipt["status"],
                             rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(crate_receipt["reason"], "TOOLCHAIN_MISSING")
            self.assertEqual(crate_receipt["results"], [])
            self.assert_not_pass(crate_receipt)

        with mock.patch.object(
                rust_adapter.shutil, "which", return_value=None), mock.patch.object(
                rust_adapter.subprocess, "run",
                side_effect=AssertionError("must not spawn")) as run:
            patched = rust_adapter.probe_rust_tooling()
            self.assertEqual(patched["status"], rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(patched["reason"], "TOOLCHAIN_MISSING")
            run.assert_not_called()

        python_probe = rust_adapter.probe_rust_tooling(
            rustc_path=sys.executable)
        self.assertEqual(python_probe["status"], rust_adapter.STATUS_UNKNOWN)
        self.assertEqual(python_probe["reason"], "TOOLCHAIN_UNPARSEABLE")

        with tempfile.TemporaryDirectory() as tmp:
            failing = write_executable(
                tmp, "failing-rustc", "#!/bin/sh\nexit 7\n")
            probe = rust_adapter.probe_rust_tooling(rustc_path=failing)
            self.assertEqual(probe["status"], rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(probe["reason"], "TOOLCHAIN_PROBE_FAILED")
            self.assertEqual(probe["rustc"]["returncode"], 7)
            self.assertEqual(len(probe["commands"]), 1)

            unparseable = write_executable(
                tmp, "unparseable-rustc",
                "#!/bin/sh\nprintf 'not-a-rustc-version\\n'\n")
            probe = rust_adapter.probe_rust_tooling(rustc_path=unparseable)
            self.assertEqual(probe["status"], rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(probe["reason"], "TOOLCHAIN_UNPARSEABLE")

            bad_bytes = write_python_executable(
                tmp, "bad-bytes-rustc",
                "import sys\n"
                "sys.stdout.buffer.write(b'rustc 1.75.0 \\xff\\n')\n"
                "raise SystemExit(0)\n")
            probe = rust_adapter.probe_rust_tooling(rustc_path=bad_bytes)
            self.assertEqual(probe["status"], rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(probe["reason"], "TOOLCHAIN_UNPARSEABLE")
            self.assertEqual(probe["rustc"]["details"].get("decode_error"),
                             "stdout")

            huge = write_python_executable(
                tmp, "huge-rustc",
                "import sys\nsys.stdout.write('x' * 10000 + '\\n')\n")
            probe = rust_adapter.probe_rust_tooling(rustc_path=huge)
            self.assertEqual(probe["status"], rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(probe["reason"], "TOOLCHAIN_UNPARSEABLE")
            self.assertTrue(probe["rustc"]["output"].endswith("...[truncated]"))

            slow = write_python_executable(
                tmp, "slow-rustc", "import time\ntime.sleep(5)\n")
            probe = rust_adapter.probe_rust_tooling(
                rustc_path=slow, timeout=0.05)
            self.assertEqual(probe["status"], rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(probe["reason"], "TOOLCHAIN_TIMEOUT")
            self.assertTrue(probe["rustc"]["commands"][0]["timed_out"])

    def test_fake_toolchain_exit_zero_without_evidence_never_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty_rustc = write_executable(
                tmp, "empty-rustc",
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then echo 'rustc 1.75.0 (fake)'; exit 0; fi\n"
                "exit 0\n")
            receipt = rust_adapter.verify_rust_source(
                "pub fn f() {}", expected_version="rustc 1.75.0",
                rustc_path=empty_rustc)
            self.assertEqual(receipt["status"], rust_adapter.STATUS_FAIL)
            self.assertEqual(receipt["reason"], "RUSTC_VERIFICATION_FAILED")
            self.assertEqual(receipt["configs"][0].get("artifact_error"),
                             "missing_metadata")
            self.assert_not_pass(receipt)
            self.assertIsNone(rust_adapter.validate_rust_receipt(receipt))

            metadata_only = write_python_executable(
                tmp, "metadata-only-rustc",
                "import sys\n"
                "if len(sys.argv) > 1 and sys.argv[1] == '--version':\n"
                "    print('rustc 1.75.0 (fake)')\n"
                "    raise SystemExit(0)\n"
                "if '--test' not in sys.argv and '-o' in sys.argv:\n"
                "    open(sys.argv[sys.argv.index('-o') + 1], 'wb').write(b'fake')\n"
                "raise SystemExit(0)\n")
            receipt = rust_adapter.verify_rust_source(
                "pub fn f() {}", expected_version="rustc 1.75.0",
                rustc_path=metadata_only, run_tests=True)
            self.assertEqual(receipt["status"], rust_adapter.STATUS_FAIL)
            self.assertEqual(receipt["configs"][0].get("artifact_error"),
                             "missing_test_binary")
            self.assert_not_pass(receipt)

            fake_cargo = write_executable(
                tmp, "fake-cargo",
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then echo 'cargo 1.75.0'; exit 0; fi\n"
                "if [ \"$1\" = 'test' ]; then echo 'test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out'; exit 0; fi\n"
                "exit 0\n")
            crate = write_crate(
                Path(tmp) / "crate",
                '[package]\nname="probe"\nversion="0.1.0"\nedition="2021"\n',
                {"src/lib.rs": "pub fn f() -> i32 { 1 }\n"})
            crate_receipt = rust_adapter.verify_rust_crate(
                crate, expected_version="rustc 1.75.0",
                rustc_path=empty_rustc, cargo_path=fake_cargo)
            self.assertEqual(crate_receipt["status"], rust_adapter.STATUS_FAIL)
            self.assertEqual(crate_receipt["reason"],
                             "CARGO_METADATA_FAILED")
            self.assert_not_pass(crate_receipt)

    def test_version_mismatch_unspecified_unparseable_and_bad_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "compiled.marker"
            fake_rustc = write_python_executable(
                tmp, "marker-rustc",
                "import sys\n"
                "if len(sys.argv) > 1 and sys.argv[1] == '--version':\n"
                "    print('rustc 1.75.0 (fake)')\n"
                "    raise SystemExit(0)\n"
                f"open({str(marker)!r}, 'a').write('called')\n"
                "raise SystemExit(0)\n")
            fake_cargo = write_executable(
                tmp, "marker-cargo",
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then echo 'cargo 1.75.0'; exit 0; fi\n"
                "exit 0\n")
            probe = rust_adapter.probe_rust_tooling(rustc_path=fake_rustc)
            self.assertEqual(probe["status"], rust_adapter.STATUS_OK)
            self.assertIs(probe["training_eligible"], False)

            mismatch = rust_adapter.check_rust_version(
                "rustc 0.0.0 (fake)", probe=probe)
            self.assertEqual(mismatch["status"], rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(mismatch["reason"],
                             "TOOLCHAIN_VERSION_MISMATCH")
            self.assertEqual(mismatch["expected_numeric"], "0.0.0")
            self.assertEqual(mismatch["numeric_version"], "1.75.0")
            self.assertIs(mismatch["training_eligible"], False)
            for expected in ("", "   ", None, 175):
                with self.subTest(expected=expected):
                    unspecified = rust_adapter.check_rust_version(
                        expected, probe=probe)
                    self.assertEqual(unspecified["status"],
                                     rust_adapter.STATUS_UNKNOWN)
                    self.assertEqual(unspecified["reason"],
                                     "TOOLCHAIN_VERSION_UNSPECIFIED")
            for expected in ("rustc", "no version", "X" * 10000):
                with self.subTest(expected=expected[:24]):
                    unparseable = rust_adapter.check_rust_version(
                        expected, probe=probe)
                    self.assertEqual(unparseable["status"],
                                     rust_adapter.STATUS_UNKNOWN)
                    self.assertEqual(unparseable["reason"],
                                     "TOOLCHAIN_VERSION_UNPARSEABLE")
            for expected in ("rustc 1.75.0", "1.75.0",
                             "rustc 1.75.0 (fake)"):
                with self.subTest(expected=expected):
                    matched = rust_adapter.check_rust_version(
                        expected, probe=probe)
                    self.assertEqual(matched["status"], rust_adapter.STATUS_OK)
                    self.assertIs(matched["training_eligible"], False)

            for bad_probe in ([], {"status": "OK"},
                              {"status": "OK", "rustc": {}},
                              {"status": "OK", "rustc": {"version": "x"}}):
                with self.subTest(bad_probe=bad_probe):
                    self.assert_code(
                        "INVALID_FIELD",
                        lambda bad_probe=bad_probe: rust_adapter.check_rust_version(
                            "rustc 1.75.0", probe=bad_probe))

            source_receipt = rust_adapter.verify_rust_source(
                "pub fn f() {}", expected_version="rustc 0.0.0",
                rustc_path=fake_rustc)
            self.assertEqual(source_receipt["status"],
                             rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(source_receipt["reason"],
                             "TOOLCHAIN_VERSION_MISMATCH")
            self.assertEqual(source_receipt["configs"], [])
            self.assert_not_pass(source_receipt)
            self.assertFalse(marker.exists())

            crate = write_crate(
                Path(tmp) / "crate",
                '[package]\nname="probe"\nversion="0.1.0"\nedition="2021"\n',
                {"src/lib.rs": "pub fn f() -> i32 { 1 }\n"})
            crate_receipt = rust_adapter.verify_rust_crate(
                crate, expected_version="rustc 0.0.0",
                rustc_path=fake_rustc, cargo_path=fake_cargo)
            self.assertEqual(crate_receipt["status"],
                             rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(crate_receipt["reason"],
                             "TOOLCHAIN_VERSION_MISMATCH")
            self.assertEqual(crate_receipt["results"], [])
            self.assert_not_pass(crate_receipt)
            self.assertFalse(marker.exists())

            for timeout in (0, -1, True, "30", float("nan"),
                            float("inf"), None):
                with self.subTest(timeout=timeout):
                    self.assert_code(
                        "INVALID_FIELD",
                        lambda timeout=timeout: rust_adapter.probe_rust_tooling(
                            rustc_path=fake_rustc, timeout=timeout))
            self.assert_code(
                "INVALID_FIELD",
                lambda: rust_adapter.probe_rust_tooling(
                    rustc_path=fake_rustc, require_cargo="yes"))
            huge_timeout = rust_adapter.probe_rust_tooling(
                rustc_path="/nonexistent/rustc", timeout=10 ** 1000)
            self.assertEqual(huge_timeout["status"],
                             rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(huge_timeout["reason"], "TOOLCHAIN_MISSING")


class RustIllegalInputRejectionTests(RustRejectionBase):
    def test_rules_empty_oversized_deep_and_bad_encoding_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def put(name, data):
                path = root / name
                if isinstance(data, bytes):
                    path.write_bytes(data)
                else:
                    path.write_text(data, encoding="utf-8")
                return path

            invalid_files = {
                "empty.json": b"",
                "whitespace.json": b" \n\t",
                "broken.json": b"{",
                "array.json": b"[]",
                "number.json": b"1",
                "string.json": b'"x"',
                "null.json": b"null",
                "bom.json": b"\xef\xbb\xbf" + json.dumps(rust_rules()).encode(),
                "latin1.json": b"\xff\xfe",
                "nul.json": b'{"id":"r","revision":1\x00}',
                "duplicate.json": b'{"id":"r","id":"r","revision":1}',
                "nan.json": b'{"id":"r","revision":1,"x":NaN}',
                "inf.json": b'{"id":"r","revision":1,"x":Infinity}',
                "ninf.json": b'{"id":"r","revision":1,"x":-Infinity}',
                "huge-malformed.json": b"[" * 65536,
                "deep.json": (b'{"id":"r","revision":1,"x":'
                              + b"[" * 20000 + b"]" * 20000 + b"}"),
            }
            for name, payload in invalid_files.items():
                with self.subTest(file=name):
                    path = put(name, payload)
                    self.assert_code(
                        "INVALID_FIELD",
                        lambda path=path: rust_adapter.load_rust_rules(
                            rules_path=path))
            utf8_error = self.assert_code(
                "INVALID_FIELD",
                lambda: rust_adapter.load_rust_rules(rules_path=root / "latin1.json"))
            self.assertIn("UTF-8", utf8_error.message)

            rules_cases = (
                ({}, "MISSING_FIELD"),
                ({"revision": 1, "types": RULES_TYPES}, "MISSING_FIELD"),
                ({"id": "r", "types": RULES_TYPES}, "MISSING_FIELD"),
                (rust_rules(id=""), "MISSING_FIELD"),
                (rust_rules(id=" rust"), "INVALID_FIELD"),
                (rust_rules(revision=0), "INVALID_REVISION"),
                (rust_rules(revision=True), "INVALID_REVISION"),
                (rust_rules(revision="1"), "INVALID_REVISION"),
            )
            for payload, code in rules_cases:
                with self.subTest(payload=payload):
                    self.assert_code(
                        code,
                        lambda payload=payload: rust_adapter.load_rust_rules(
                            rules=payload))
            for bad_types in (None, {}):
                with self.subTest(types=bad_types):
                    payload = rust_rules()
                    payload["types"] = bad_types
                    self.assert_code(
                        "MISSING_TYPE_TABLE",
                        lambda payload=payload: rust_adapter.load_rust_rules(
                            rules=payload),
                        status=rust_adapter.STATUS_UNKNOWN)
            missing_types = rust_rules()
            del missing_types["types"]
            self.assert_code(
                "MISSING_TYPE_TABLE",
                lambda: rust_adapter.load_rust_rules(rules=missing_types))

            self.assert_code(
                "MISSING_FIELD",
                lambda: rust_adapter.load_rust_rules(
                    rules_path=root / "does-not-exist.json"))
            self.assert_code(
                "INVALID_FIELD",
                lambda: rust_adapter.load_rust_rules(rules_path=root))
            for rules_path in (123, b"x", []):
                with self.subTest(rules_path=rules_path):
                    self.assert_code(
                        "INVALID_FIELD",
                        lambda rules_path=rules_path: rust_adapter.load_rust_rules(
                            rules_path=rules_path))
            self.assert_code(
                "INVALID_FIELD",
                lambda: rust_adapter.load_rust_rules(
                    rules_path=root / "empty.json", rules=rust_rules()))
            for rules in ([], "not a mapping", 42):
                with self.subTest(rules=rules):
                    self.assert_code(
                        "INVALID_FIELD",
                        lambda rules=rules: rust_adapter.rust_profile_description(
                            rules=rules))

            deep = {}
            cursor = deep
            for _ in range(2000):
                nxt = {}
                cursor["nested"] = nxt
                cursor = nxt
            self.assert_code(
                "INVALID_FIELD",
                lambda: rust_adapter.rust_profile_description(rules=deep))
            cycle = {}
            cycle["self"] = cycle
            self.assert_code(
                "INVALID_FIELD",
                lambda: rust_adapter.rust_profile_description(rules=cycle))

    def test_source_and_argument_illegal_inputs_rejected(self):
        surrogate_source = "pub fn f() { let _ = \"" + chr(0xD800) + "\"; }"
        for source in ("", "  \n\t", None, b"", 123, surrogate_source,
                       "pub fn f() {}\x00"):
            with self.subTest(source=repr(source)[:40]):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda source=source: rust_adapter.validate_rust_source(source))
        self.assert_code(
            "INVALID_FIELD",
            lambda: rust_adapter.verify_rust_source(
                surrogate_source, expected_version="rustc 1.75.0",
                rustc_path="/nonexistent/rustc"))
        for crate_name in ("", "bad-name", "1abc", "A" * 49, 1):
            with self.subTest(crate_name=crate_name):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda crate_name=crate_name: rust_adapter.verify_rust_source(
                        "pub fn f() {}", expected_version="rustc 1.75.0",
                        crate_name=crate_name, rustc_path="/nonexistent/rustc"))
        for run_tests in (1, "yes", None):
            with self.subTest(run_tests=run_tests):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda run_tests=run_tests: rust_adapter.verify_rust_source(
                        "pub fn f() {}", expected_version="rustc 1.75.0",
                        run_tests=run_tests, rustc_path="/nonexistent/rustc"))
        for overflow in (None, (), [], "yes", (True, 1), [1]):
            with self.subTest(overflow_checks=overflow):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda overflow=overflow: rust_adapter.verify_rust_source(
                        "pub fn f() {}", expected_version="rustc 1.75.0",
                        overflow_checks=overflow,
                        rustc_path="/nonexistent/rustc"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            not_dir = root / "file.txt"
            not_dir.write_text("x", encoding="utf-8")
            for temp_root in (root / "missing", not_dir):
                with self.subTest(temp_root=temp_root):
                    self.assert_code(
                        "INVALID_FIELD",
                        lambda temp_root=temp_root: rust_adapter.verify_rust_source(
                            "pub fn f() {}", expected_version="rustc 1.75.0",
                            temp_root=temp_root, rustc_path="/nonexistent/rustc"))
            for rustc_path in ("", 123, []):
                with self.subTest(rustc_path=rustc_path):
                    self.assert_code(
                        "INVALID_FIELD",
                        lambda rustc_path=rustc_path: rust_adapter.probe_rust_tooling(
                            rustc_path=rustc_path))
            self.assert_code(
                "INVALID_FIELD",
                lambda: rust_adapter.probe_rust_tooling(
                    cargo_path="", require_cargo=True))

            crate = write_crate(
                root / "crate",
                '[package]\nname="probe"\nversion="0.1.0"\nedition="2021"\n',
                {"src/lib.rs": "pub fn f() -> i32 { 1 }\n"})
            for crate_dir in (None, 123, []):
                with self.subTest(crate_dir=crate_dir):
                    self.assert_code(
                        "INVALID_FIELD",
                        lambda crate_dir=crate_dir: rust_adapter.verify_rust_crate(
                            crate_dir))
            self.assert_code(
                "MISSING_FIELD",
                lambda: rust_adapter.verify_rust_crate(
                    root / "missing-crate",
                    expected_version="rustc 1.75.0",
                    rustc_path="/nonexistent/rustc",
                    cargo_path="/nonexistent/cargo"))
            self.assert_code(
                "MISSING_FIELD",
                lambda: rust_adapter.verify_rust_crate(
                    root, expected_version="rustc 1.75.0",
                    rustc_path="/nonexistent/rustc",
                    cargo_path="/nonexistent/cargo"))
            for kwargs, code in (
                ({"package": ""}, "INVALID_FIELD"),
                ({"package": " probe"}, "INVALID_FIELD"),
                ({"features": "all"}, "INVALID_FIELD"),
                ({"features": ["a", "a"]}, "INVALID_FIELD"),
                ({"features": [" a"]}, "INVALID_FIELD"),
                ({"target": " x86_64"}, "INVALID_FIELD"),
                ({"target": "*"}, "PROFILE_MISMATCH"),
                ({"target": "all"}, "PROFILE_MISMATCH"),
                ({"target": "x86_64,wasm32"}, "PROFILE_MISMATCH"),
                ({"overflow_checks": []}, "INVALID_FIELD"),
            ):
                with self.subTest(kwargs=kwargs):
                    self.assert_code(
                        code,
                        lambda kwargs=kwargs: rust_adapter.verify_rust_crate(
                            crate, expected_version="rustc 1.75.0",
                            rustc_path="/nonexistent/rustc",
                            cargo_path="/nonexistent/cargo", **kwargs))


class RustSemanticRejectionTests(RustRejectionBase):
    def test_build_evidence_flags_features_panic_and_target_rejected(self):
        base = rust_target_row(self.description)
        self.assertIsNone(rust_adapter.validate_rust_build_evidence(base))
        for row in (None, [], "row"):
            with self.subTest(row=row):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda row=row: rust_adapter.validate_rust_build_evidence(row))
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: rust_adapter.validate_rust_build_evidence({"language": "Python"}))
        for edition in ("2018", "2024", ""):
            with self.subTest(edition=edition):
                self.assert_code(
                    "PROFILE_MISMATCH",
                    lambda edition=edition: rust_adapter.validate_rust_build_evidence(
                        {"edition": edition}))
        for features in ("all", 1, {"a": True}, ["a", "a"], [""],
                         [" a"], [1]):
            with self.subTest(features=features):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda features=features: rust_adapter.validate_rust_build_evidence(
                        {"features": features}))
        for panic in ("ignored", "none", "", 1):
            with self.subTest(panic=panic):
                self.assert_code(
                    "PROFILE_MISMATCH",
                    lambda panic=panic: rust_adapter.validate_rust_build_evidence(
                        {"panic": panic}))
        for overflow in ("yes", 1, [], {}):
            with self.subTest(overflow_checks=overflow):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda overflow=overflow: rust_adapter.validate_rust_build_evidence(
                        {"overflow_checks": overflow}))
        for cargo_lock in ("", "   ", 123, []):
            with self.subTest(cargo_lock=cargo_lock):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda cargo_lock=cargo_lock: rust_adapter.validate_rust_build_evidence(
                        {"cargo_lock": cargo_lock}))
        for target in ("", " x86_64", 1):
            with self.subTest(target=target):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda target=target: rust_adapter.validate_rust_build_evidence(
                        {"target": target}))
        for target in ("*", "all", "any", "auto", "host", "native",
                       "x86_64,wasm32"):
            with self.subTest(target=target):
                self.assert_code(
                    "PROFILE_MISMATCH",
                    lambda target=target: rust_adapter.validate_rust_build_evidence(
                        {"target": target}),
                    status=rust_adapter.STATUS_UNKNOWN)
        self.assertIsNone(rust_adapter.validate_rust_build_evidence(
            {"language": "Rust", "edition": "2021", "features": ["default"],
             "panic": "abort", "overflow_checks": False,
             "cargo_lock": "Cargo.lock",
             "target": "x86_64-unknown-linux-gnu"}))
        for flag, reason in (("unsafe", "unsafe_forbidden"),
                             ("ffi", "ffi_forbidden"),
                             ("proc_macro", "proc_macro_forbidden"),
                             ("build_script", "build_script_forbidden")):
            with self.subTest(flag=flag):
                self.assert_code(
                    "UNSUPPORTED_RUST_CONSTRUCT",
                    lambda flag=flag: rust_adapter.validate_rust_build_evidence(
                        {flag: True}),
                    reason=reason, status=rust_adapter.STATUS_REJECTED)
                for value in (1, "true", []):
                    self.assert_code(
                        "INVALID_FIELD",
                        lambda flag=flag, value=value: (
                            rust_adapter.validate_rust_build_evidence({flag: value})))
                self.assertIsNone(rust_adapter.validate_rust_build_evidence(
                    {flag: False}))

        self.assert_code(
            "EXECUTABLE_CONFIG",
            lambda: rust_adapter.rust_profile_description(
                rules={**rust_rules(), "plugin": "evil.module"}))
        self.assert_code(
            "EXECUTABLE_CONFIG",
            lambda: rust_adapter.build_rust_snapshot({
                **self.snapshot, "metadata": {"entry_point": "evil"}}))
        calls = []
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["extra"] = lambda: calls.append("called")
        self.assert_code(
            "EXECUTABLE_CONFIG",
            lambda: rust_adapter.build_rust_snapshot(snapshot))
        self.assertEqual(calls, [])
        deep = {}
        cursor = deep
        for _ in range(2000):
            nxt = {}
            cursor["nested"] = nxt
            cursor = nxt
        self.assert_code(
            "INVALID_FIELD",
            lambda: rust_adapter.build_rust_snapshot({
                **self.snapshot, "extra": deep}))

    def test_crate_tree_build_scripts_proc_macros_and_bad_encoding_rejected(self):
        package = (
            '[package]\nname="probe"\nversion="0.1.0"\nedition="2021"\n'
        )
        safe_source = {"src/lib.rs": "pub fn f() -> i32 { 1 }\n"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def verify(crate):
                return rust_adapter.verify_rust_crate(
                    crate, expected_version="rustc 1.75.0",
                    rustc_path="/nonexistent/p1-rustc",
                    cargo_path="/nonexistent/p1-cargo")

            valid = write_crate(root / "valid", package, safe_source)
            receipt = verify(valid)
            self.assertEqual(receipt["status"], rust_adapter.STATUS_UNKNOWN)
            self.assertEqual(receipt["reason"], "TOOLCHAIN_MISSING")
            self.assertEqual(receipt["results"], [])
            self.assert_not_pass(receipt)

            root_script = write_crate(
                root / "root-script", package,
                {**safe_source, "build.rs": "fn main() {}\n"})
            caught = self.assert_code(
                "UNSUPPORTED_RUST_CONSTRUCT",
                lambda: verify(root_script),
                reason="build_script_forbidden",
                status=rust_adapter.STATUS_REJECTED)
            self.assertEqual(caught.details.get("path"), "build.rs")

            custom_script = write_crate(
                root / "custom-script",
                package + 'build = "gen.rs"\n',
                {**safe_source, "gen.rs": "fn main() {}\n"})
            caught = self.assert_code(
                "UNSUPPORTED_RUST_CONSTRUCT",
                lambda: verify(custom_script),
                reason="build_script_forbidden",
                status=rust_adapter.STATUS_REJECTED)
            self.assertEqual(caught.details.get("path"), "Cargo.toml")

            for name, manifest in (
                ("proc-macro", package + '[lib]\nproc-macro = true\n'),
                ("quoted-proc-macro", package + '[lib]\n"proc-macro" = true\n'),
                ("inline-proc-macro",
                 'lib = { proc-macro = true }\n' + package),
            ):
                with self.subTest(manifest=name):
                    crate = write_crate(root / name, manifest, safe_source)
                    self.assert_code(
                        "UNSUPPORTED_RUST_CONSTRUCT",
                        lambda crate=crate: verify(crate),
                        reason="proc_macro_forbidden",
                        status=rust_adapter.STATUS_REJECTED)

            for name, manifest in (
                ("broken-toml", "[package\n"),
                ("bad-proc-macro-value",
                 package + '[lib]\nproc-macro = "true"\n'),
                ("bad-build-value", package + "build = 1\n"),
            ):
                with self.subTest(manifest=name):
                    crate = write_crate(root / name, manifest, safe_source)
                    self.assert_code(
                        "INVALID_FIELD", lambda crate=crate: verify(crate))

            bad_manifest = write_crate(
                root / "bad-manifest",
                b"\xff\xfe\x00",
                safe_source)
            self.assert_code(
                "INVALID_FIELD", lambda: verify(bad_manifest))

            unsafe_source = write_crate(
                root / "unsafe-source", package,
                {"src/lib.rs": "pub unsafe fn f() {}\n"})
            caught = self.assert_code(
                "UNSUPPORTED_RUST_CONSTRUCT",
                lambda: verify(unsafe_source),
                reason="unsafe_forbidden",
                status=rust_adapter.STATUS_REJECTED)
            self.assertTrue(str(caught.details.get("path")).endswith("lib.rs"))

            macro_source = write_crate(
                root / "macro-source", package,
                {**safe_source,
                 "tests/extra.rs": "macro_rules! m { () => {} }\n"})
            caught = self.assert_code(
                "UNSUPPORTED_RUST_CONSTRUCT",
                lambda: verify(macro_source),
                reason="complex_macro_forbidden",
                status=rust_adapter.STATUS_REJECTED)
            self.assertTrue(str(caught.details.get("path")).endswith("extra.rs"))

            bad_source = write_crate(
                root / "bad-source", package,
                {"src/lib.rs": b"\xff\xfe"})
            self.assert_code("INVALID_FIELD", lambda: verify(bad_source))


class RustReceiptRejectionTests(RustRejectionBase):
    def source_receipt(self):
        return {
            "kind": "rust_source_verification",
            "status": rust_adapter.STATUS_PASS,
            "reason": None,
            "tooling": {"status": rust_adapter.STATUS_OK},
            "expected_checked": {
                "status": rust_adapter.STATUS_OK,
                "expected": "rustc 1.75.0",
            },
            "run_tests": True,
            "configs": [{
                "status": rust_adapter.STATUS_PASS,
                "compile": {"returncode": 0},
                "test_run": {"returncode": 0},
                "test_passed": 1,
            }],
            "training_eligible": False,
        }

    def crate_receipt(self):
        return {
            "kind": "rust_crate_verification",
            "status": rust_adapter.STATUS_PASS,
            "reason": None,
            "tooling": {"status": rust_adapter.STATUS_OK},
            "expected_checked": {
                "status": rust_adapter.STATUS_OK,
                "expected": "rustc 1.75.0",
            },
            "results": [
                {"stage": "metadata", "returncode": 0},
                {"stage": "check", "returncode": 0},
                {"stage": "test", "returncode": 0},
            ],
            "test_passed": 1,
            "training_eligible": False,
        }

    def assert_invalid_receipt(self, receipt):
        self.assert_code(
            "INVALID_RECEIPT",
            lambda receipt=receipt: rust_adapter.validate_rust_receipt(receipt))

    def test_forged_pass_receipts_and_type_confusion_rejected(self):
        valid = self.source_receipt()
        self.assertIsNone(rust_adapter.validate_rust_receipt(valid))
        for non_mapping in (None, [], "receipt"):
            with self.subTest(non_mapping=non_mapping):
                self.assert_code(
                    "INVALID_RECEIPT",
                    lambda non_mapping=non_mapping: rust_adapter.validate_rust_receipt(
                        non_mapping))
        for flag in (True, 0, None):
            with self.subTest(training_eligible=flag):
                bad = {**valid, "training_eligible": flag}
                self.assert_invalid_receipt(bad)
        missing_flag = copy.deepcopy(valid)
        del missing_flag["training_eligible"]
        self.assert_code(
            "INVALID_RECEIPT",
            lambda: rust_adapter.validate_rust_receipt(missing_flag))
        for status in ("OK", "REJECTED", "PASSED", True, None):
            with self.subTest(status=status):
                bad = {**valid, "status": status}
                self.assert_invalid_receipt(bad)
        for reason in (None, "", "   "):
            with self.subTest(reason=reason):
                unknown = {
                    "status": rust_adapter.STATUS_UNKNOWN,
                    "reason": reason,
                    "training_eligible": False,
                }
                self.assert_code(
                    "INVALID_RECEIPT",
                    lambda unknown=unknown: rust_adapter.validate_rust_receipt(
                        unknown))
        degraded = {
            "status": rust_adapter.STATUS_UNKNOWN,
            "reason": "TOOLCHAIN_MISSING",
            "training_eligible": False,
        }
        self.assertIsNone(rust_adapter.validate_rust_receipt(degraded))

        source_cases = []
        for field in ("tooling", "expected_checked", "run_tests", "configs",
                      "kind"):
            mutated = copy.deepcopy(valid)
            del mutated[field]
            source_cases.append((field, mutated))
        for field in ("tooling", "expected_checked"):
            mutated = copy.deepcopy(valid)
            mutated[field] = {"status": rust_adapter.STATUS_UNKNOWN}
            source_cases.append((field + "-unknown", mutated))
        for value in (1, "true"):
            mutated = copy.deepcopy(valid)
            mutated["run_tests"] = value
            source_cases.append(("run_tests-" + repr(value), mutated))
        for value in ({}, [], ["not-a-mapping"]):
            mutated = copy.deepcopy(valid)
            mutated["configs"] = value
            source_cases.append(("configs-" + repr(value), mutated))
        for label, mutated in source_cases:
            with self.subTest(source_case=label):
                self.assert_invalid_receipt(mutated)

        nested_source_cases = []
        for compile_value in (None, "bad", {"returncode": False},
                              {"returncode": 1}):
            mutated = copy.deepcopy(valid)
            mutated["configs"][0]["compile"] = compile_value
            nested_source_cases.append(("compile-" + repr(compile_value), mutated))
        for test_run in (None, "bad", {"returncode": False},
                         {"returncode": 1}):
            mutated = copy.deepcopy(valid)
            mutated["configs"][0]["test_run"] = test_run
            nested_source_cases.append(("test_run-" + repr(test_run), mutated))
        for test_passed in (0, True, "1", None):
            mutated = copy.deepcopy(valid)
            mutated["configs"][0]["test_passed"] = test_passed
            nested_source_cases.append(
                ("test_passed-" + repr(test_passed), mutated))
        cfg_not_pass = copy.deepcopy(valid)
        cfg_not_pass["configs"][0]["status"] = rust_adapter.STATUS_UNKNOWN
        nested_source_cases.append(("config-unknown", cfg_not_pass))
        for label, mutated in nested_source_cases:
            with self.subTest(source_nested=label):
                self.assert_invalid_receipt(mutated)

        crate_valid = self.crate_receipt()
        self.assertIsNone(rust_adapter.validate_rust_receipt(crate_valid))
        crate_cases = []
        for results in (None, {}, [], ["not-a-mapping"]):
            mutated = copy.deepcopy(crate_valid)
            mutated["results"] = results
            crate_cases.append(("results-" + repr(results), mutated))
        for index in range(3):
            for returncode in (False, 1):
                mutated = copy.deepcopy(crate_valid)
                mutated["results"][index]["returncode"] = returncode
                crate_cases.append(
                    (f"rc-{index}-{returncode}", mutated))
            mutated = copy.deepcopy(crate_valid)
            mutated["results"][index]["stage"] = ["bad"]
            crate_cases.append((f"stage-list-{index}", mutated))
            mutated = copy.deepcopy(crate_valid)
            mutated["results"][index]["stage"] = ""
            crate_cases.append((f"stage-empty-{index}", mutated))
            mutated = copy.deepcopy(crate_valid)
            del mutated["results"][index]
            crate_cases.append((f"missing-stage-{index}", mutated))
        for test_passed in (0, True, "1", None):
            mutated = copy.deepcopy(crate_valid)
            mutated["test_passed"] = test_passed
            crate_cases.append(("crate-test_passed-" + repr(test_passed), mutated))
        for label, mutated in crate_cases:
            with self.subTest(crate_case=label):
                self.assert_invalid_receipt(mutated)

    def test_receipt_selection_binding_and_unknown_degradation(self):
        valid = self.source_receipt()
        self.assertIsNone(rust_adapter.validate_rust_receipt(
            valid, selection=self.selection))
        mismatched = copy.deepcopy(valid)
        mismatched["expected_checked"]["expected"] = "rustc 0.0.0"
        caught = self.assert_code(
            "BINDING_MISMATCH",
            lambda: rust_adapter.validate_rust_receipt(
                mismatched, selection=self.selection))
        self.assertEqual(caught.details.get("field"), "expected_version")
        self.assertEqual(caught.details.get("expected"), "rustc 1.75.0")
        self.assertEqual(caught.details.get("actual"), "rustc 0.0.0")
        self.assert_code(
            "BINDING_MISMATCH",
            lambda: rust_adapter.bind_rust_row(
                {"id": "x"}, self.selection, verification=mismatched))

        degraded = {
            "status": rust_adapter.STATUS_UNKNOWN,
            "reason": "TOOLCHAIN_VERSION_MISMATCH",
            "training_eligible": False,
        }
        bound = rust_adapter.bind_rust_row(
            {"id": "degraded"}, self.selection, verification=degraded)
        self.assertIs(bound["training_eligible"], False)
        self.assertEqual(bound["rust_verification"]["status"],
                         rust_adapter.STATUS_UNKNOWN)
        self.assertIsNone(rust_adapter.validate_rust_row(
            bound, self.selection))
        self.assert_code(
            "INVALID_RECEIPT",
            lambda: rust_adapter.bind_rust_row(
                {"id": "x"}, self.selection,
                verification={**degraded, "reason": ""}))

        forged = copy.deepcopy(valid)
        forged["tooling"] = {"status": rust_adapter.STATUS_UNKNOWN}
        self.assert_code(
            "INVALID_RECEIPT",
            lambda: rust_adapter.bind_rust_row(
                {"id": "x"}, self.selection, verification=forged))

        failed = copy.deepcopy(valid)
        failed["status"] = rust_adapter.STATUS_FAIL
        self.assertIsNone(rust_adapter.validate_rust_receipt(failed))
        failed_without_tooling = copy.deepcopy(failed)
        del failed_without_tooling["tooling"]
        self.assert_code(
            "INVALID_RECEIPT",
            lambda: rust_adapter.validate_rust_receipt(failed_without_tooling))
        self.assert_code(
            "INVALID_SELECTION",
            lambda: rust_adapter.validate_rust_receipt(
                valid, selection={"not": "a selection"}))


class RustEvidenceAndBindingRejectionTests(RustRejectionBase):
    def test_snapshot_evidence_and_target_rejections(self):
        for snapshot in (None, [], "snapshot"):
            with self.subTest(snapshot=snapshot):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda snapshot=snapshot: rust_adapter.build_rust_snapshot(
                        snapshot))
        for field in ("repo", "commit", "blobs", "build_targets"):
            broken = make_snapshot({"crates-core": self.target})
            del broken[field]
            with self.subTest(missing=field):
                caught = self.assert_code(
                    "MISSING_FIELD",
                    lambda broken=broken: rust_adapter.build_rust_snapshot(broken))
                self.assertIn(field, caught.details.get("missing", []))
        for field, value in (("repo", " repo"), ("commit", " commit"),
                             ("blobs", []), ("build_targets", [])):
            broken = make_snapshot({"crates-core": self.target})
            broken[field] = value
            with self.subTest(field=field, value=value):
                self.assert_code(
                    "INVALID_FIELD",
                    lambda broken=broken: rust_adapter.build_rust_snapshot(broken))

        missing_blob = make_snapshot({"crates-core": self.target})
        del missing_blob["blobs"]["crates/core/src/lib.rs"]
        self.assert_code(
            "MISSING_FIELD",
            lambda: rust_adapter.select_rust(
                self.registry, missing_blob, "crates/core/src/lib.rs",
                "crates-core"))
        bad_blob = make_snapshot({"crates-core": self.target})
        bad_blob["blobs"]["crates/core/src/lib.rs"] = "not-a-sha256"
        self.assert_code(
            "INVALID_FIELD",
            lambda: rust_adapter.select_rust(
                self.registry, bad_blob, "crates/core/src/lib.rs",
                "crates-core"))
        bad_rules_digest = make_snapshot({"crates-core": rust_target_row(
            self.description, rules_digest="not-a-sha256")})
        self.assert_code(
            "INVALID_RULES_DIGEST",
            lambda: rust_adapter.select_rust(
                self.registry, bad_rules_digest, "crates/core/src/lib.rs",
                "crates-core"))
        bad_build_digest = make_snapshot({"crates-core": rust_target_row(
            self.description, build_digest="not-a-sha256")})
        self.assert_code(
            "INVALID_FIELD",
            lambda: rust_adapter.select_rust(
                self.registry, bad_build_digest, "crates/core/src/lib.rs",
                "crates-core"))
        for override in ({"paths": []}, {"evidence_refs": []}):
            broken = make_snapshot({"crates-core": rust_target_row(
                self.description, **override)})
            broken["blobs"]["crates/core/src/lib.rs"] = hashlib.sha256(
                b"crates/core/src/lib.rs").hexdigest()
            with self.subTest(override=override):
                self.assert_code(
                    "EVIDENCE_INSUFFICIENT",
                    lambda broken=broken: rust_adapter.select_rust(
                        self.registry, broken, "crates/core/src/lib.rs",
                        "crates-core"))
        caught = self.assert_code(
            "MISSING_FIELD",
            lambda: rust_adapter.select_rust(
                self.registry, self.snapshot, "crates/core/src/lib.rs", None))
        self.assertIn("build_target", caught.details.get("missing", []))
        alpha = rust_target_row(self.description, build_digest="1" * 64,
                                scope_ref="scope:alpha",
                                build_ref="manifest:alpha")
        beta = rust_target_row(self.description, build_digest="2" * 64,
                               scope_ref="scope:beta",
                               build_ref="manifest:beta")
        ambiguous = make_snapshot({"alpha": alpha, "beta": beta})
        caught = self.assert_code(
            "AMBIGUOUS_TARGET",
            lambda: rust_adapter.select_rust(
                self.registry, ambiguous, "crates/core/src/lib.rs", None))
        self.assertEqual(set(caught.details.get("candidates", [])),
                         {"alpha", "beta"})
        self.assert_code(
            "TARGET_NOT_FOUND",
            lambda: rust_adapter.select_rust(
                self.registry, self.snapshot, "crates/core/src/lib.rs",
                "missing-target"))
        non_mapping = make_snapshot({"crates-core": self.target})
        non_mapping["build_targets"]["crates-core"] = "not-a-mapping"
        self.assert_code(
            "TARGET_NOT_FOUND",
            lambda: rust_adapter.select_rust(
                self.registry, non_mapping, "crates/core/src/lib.rs",
                "crates-core"))
        self.assert_code(
            "INVALID_FIELD",
            lambda: rust_adapter.select_rust(
                self.registry, self.snapshot, "crates/core/src/lib.rs",
                "crates-core", requested_language=""))
        self.assert_code(
            "INVALID_FIELD",
            lambda: rust_adapter.select_rust(
                self.registry, self.snapshot, "crates/core/src/lib.rs",
                " crates-core"))

    def test_binding_tamper_mixed_batch_and_conflict_rejected(self):
        bound = rust_adapter.bind_rust_row({"id": "row-1"}, self.selection)
        self.assertIsNone(rust_adapter.validate_rust_row(
            bound, self.selection))
        missing = copy.deepcopy(bound)
        del missing[BINDING_FIELD]
        self.assert_code(
            "MISSING_BINDING",
            lambda: rust_adapter.validate_rust_row(missing, self.selection))
        for field in ("profile_ref", "selection_digest", "profile_id",
                      "revision", "rules_digest", "build_digest",
                      "scope_ref", "build_ref"):
            tampered = copy.deepcopy(bound)
            tampered[BINDING_FIELD][field] = "forged"
            with self.subTest(field=field):
                caught = self.assert_code(
                    "BINDING_MISMATCH",
                    lambda tampered=tampered: rust_adapter.validate_rust_row(
                        tampered, self.selection))
                self.assertEqual(caught.details.get("field"), field)
        for flag in (True, 0, None):
            with self.subTest(training_eligible=flag):
                bad = copy.deepcopy(bound)
                bad["training_eligible"] = flag
                self.assert_code(
                    "BINDING_MISMATCH",
                    lambda bad=bad: rust_adapter.validate_rust_row(
                        bad, self.selection))
        conflict = copy.deepcopy(bound)
        conflict[BINDING_FIELD]["profile_ref"] = "pForged"
        self.assert_code(
            "BINDING_CONFLICT",
            lambda: rust_adapter.bind_rust_row(
                conflict, self.selection))
        self.assert_code(
            "BINDING_CONFLICT",
            lambda: rust_adapter.bind_rust_row(
                {BINDING_FIELD: {"profile_ref": "pForged"}}, self.selection))

        other_snapshot = make_snapshot({"crates-core": rust_target_row(
            self.description, build_digest="2" * 64,
            scope_ref="scope:other", build_ref="manifest:other")})
        other = rust_adapter.select_rust(
            self.registry, other_snapshot, "crates/core/src/lib.rs",
            "crates-core")
        self.assert_code(
            "BINDING_CONFLICT",
            lambda: rust_adapter.bind_rust_row(bound, other))
        mixed = [bound, rust_adapter.bind_rust_row({"id": "row-2"}, other)]
        caught = self.assert_code(
            "BATCH_MISMATCH",
            lambda: rust_adapter.validate_rust_batch(
                mixed, [self.selection, other]))
        self.assertIn("build_digest",
                      caught.details["mismatches"][0]["changed"])
        self.assert_code(
            "BATCH_MISMATCH",
            lambda: rust_adapter.validate_rust_batch(mixed))
        self.assert_code(
            "INVALID_BATCH",
            lambda: rust_adapter.validate_rust_batch([]))
        self.assert_code(
            "INVALID_ROW",
            lambda: rust_adapter.validate_rust_batch(
                ["not-a-row"], self.selection))
        self.assert_code(
            "INVALID_BATCH",
            lambda: rust_adapter.validate_rust_batch(
                [bound], [self.selection, self.selection]))


class RustCrateCompileRejectionTests(RustRejectionBase):
    def test_real_cargo_check_and_test_failures_never_pass(self):
        host = rust_adapter.probe_rust_tooling(require_cargo=True)
        package = (
            '[package]\nname="probe"\nversion="0.1.0"\nedition="2021"\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            if host["status"] != rust_adapter.STATUS_OK:
                crate = write_crate(
                    root / "crate", package,
                    {"src/lib.rs": "pub fn f() -> i32 { 1 }\n"})
                receipt = rust_adapter.verify_rust_crate(
                    crate, expected_version="rustc 1.75.0")
                self.assertEqual(receipt["status"],
                                 rust_adapter.STATUS_UNKNOWN)
                self.assertEqual(receipt["results"], [])
                self.assert_not_pass(receipt)
                return
            expected = "rustc " + host["rustc"]["numeric_version"]
            cargo = host["cargo"]["path"]

            def generate_lock(crate):
                completed = subprocess.run(
                    [cargo, "generate-lockfile", "--offline"], cwd=crate,
                    capture_output=True, text=True, timeout=60, check=False)
                self.assertEqual(completed.returncode, 0, completed.stderr)

            bad_code = write_crate(
                root / "bad-code", package,
                {"src/lib.rs": "pub fn bad() -> i32 { true }\n"})
            generate_lock(bad_code)
            receipt = rust_adapter.verify_rust_crate(
                bad_code, expected_version=expected)
            self.assertEqual(receipt["status"], rust_adapter.STATUS_FAIL)
            self.assertEqual(receipt["reason"], "CARGO_CHECK_FAILED")
            self.assert_not_pass(receipt)
            self.assertIsNone(rust_adapter.validate_rust_receipt(receipt))

            bad_test = write_crate(
                root / "bad-test", package,
                {"src/lib.rs": (
                    "pub fn f() -> i32 { 1 }\n"
                    "#[cfg(test)] mod tests {\n"
                    "    #[test] fn fails() { assert!(false); }\n"
                    "}\n"
                )})
            generate_lock(bad_test)
            receipt = rust_adapter.verify_rust_crate(
                bad_test, expected_version=expected)
            self.assertEqual(receipt["status"], rust_adapter.STATUS_FAIL)
            self.assertEqual(receipt["reason"], "CARGO_TEST_FAILED")
            self.assert_not_pass(receipt)

            zero_test = write_crate(
                root / "zero-test", package,
                {"src/lib.rs": "pub fn f() -> i32 { 1 }\n"})
            generate_lock(zero_test)
            receipt = rust_adapter.verify_rust_crate(
                zero_test, expected_version=expected)
            self.assertEqual(receipt["status"], rust_adapter.STATUS_FAIL)
            self.assertEqual(receipt["reason"], "NO_TESTS_EXECUTED")
            self.assert_not_pass(receipt)


if __name__ == "__main__":
    unittest.main()
