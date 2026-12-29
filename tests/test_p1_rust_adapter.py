"""Offline deterministic tests for the P1 Rust adapter and row binding.

These tests never touch the network, model/teacher APIs, ``.env``, secrets, or
``reports/data_factory/runs/``.  Real rustc/cargo calls are made only against
tiny temporary fixtures when the host tooling is present; when it is absent or
its version does not match the lock, the adapter must degrade to ``UNKNOWN``
with an explicit reason and never fabricate compile or test success.
"""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from data_factory.common.schema import digest
from data_factory.language_adapters.python import (
    python_profile_description,
    register_python_profile,
    select_python,
)
from data_factory.language_adapters.rust import (
    ADAPTER_ID,
    CAPABILITIES,
    LANGUAGE,
    LANGUAGE_VERSION,
    STATUS_FAIL,
    STATUS_OK,
    STATUS_PASS,
    STATUS_UNKNOWN,
    bind_rust_row,
    build_rust_snapshot,
    check_rust_version,
    load_rust_rules,
    probe_rust_tooling,
    register_rust_profile,
    require_rust_trait,
    resolve_rust_type_ref,
    rust_profile_description,
    select_rust,
    validate_rust_batch,
    validate_rust_build_evidence,
    validate_rust_receipt,
    validate_rust_row,
    validate_rust_source,
    validate_rust_type_table,
    verify_rust_crate,
    verify_rust_source,
)
from data_factory.profile_binding import BINDING_FIELD, BINDING_FIELDS
from data_factory.profile_registry import (
    ProfileDescription,
    ProfileRegistryError,
    Registry,
    Selection,
)

ROOT = Path(__file__).resolve().parents[1]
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
SAFE_SOURCE = (
    "pub fn add(a: i32, b: i32) -> Option<i32> { a.checked_add(b) }\n"
    "#[cfg(test)] mod tests {\n"
    "    #[test] fn reports_overflow() {\n"
    "        assert_eq!(super::add(i32::MAX, 1), None);\n"
    "        assert_eq!(super::add(1, 2), Some(3));\n"
    "    }\n"
    "}\n"
)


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


class RustAdapterFixture(unittest.TestCase):
    def setUp(self):
        self.description = rust_profile_description()
        self.registry = Registry()
        register_rust_profile(self.registry)
        self.target = rust_target_row(self.description)
        self.snapshot = make_snapshot({"crates-core": self.target})
        self.selection = select_rust(
            self.registry, self.snapshot, "crates/core/src/lib.rs", "crates-core")

    def assert_code(self, code, fn):
        with self.assertRaises(ProfileRegistryError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception.message, str)
        self.assertIsInstance(caught.exception.details, dict)
        return caught.exception

    def test_profile_registration_rules_identity_and_raw_file_digest(self):
        self.assertIsInstance(self.description, ProfileDescription)
        self.assertEqual(self.description.profile_id, "rust-edition2021-safe")
        self.assertEqual(self.description.revision, 1)
        self.assertRegex(self.description.rules_digest, r"^[0-9a-f]{64}$")
        self.assertEqual(self.description.language, LANGUAGE)
        self.assertEqual(self.description.language_version, LANGUAGE_VERSION)
        self.assertEqual(self.description.adapter, ADAPTER_ID)
        self.assertEqual(self.description.capabilities, CAPABILITIES)
        self.assertEqual(self.description, rust_profile_description())
        self.assertEqual(load_rust_rules()["types"], RULES_TYPES)

        cases = [
            ({"revision": 1, "types": RULES_TYPES}, "MISSING_FIELD", "id"),
            ({"id": "r", "types": RULES_TYPES}, "MISSING_FIELD", "revision"),
            ({"id": "r", "revision": 0, "types": RULES_TYPES}, "INVALID_REVISION", None),
            ({"id": "r", "revision": True, "types": RULES_TYPES}, "INVALID_REVISION", None),
            ({"id": "r", "revision": "1", "types": RULES_TYPES}, "INVALID_REVISION", None),
            ({"id": " r", "revision": 1, "types": RULES_TYPES}, "INVALID_FIELD", None),
            (rust_rules(edition="2018"), "PROFILE_MISMATCH", "rust_rules.edition"),
        ]
        for payload, code, field in cases:
            with self.subTest(code=code, payload=payload):
                caught = self.assert_code(
                    code, lambda payload=payload: rust_profile_description(rules=payload))
                if field is not None:
                    if code == "MISSING_FIELD":
                        self.assertIn(field, caught.details.get("missing", []))
                    else:
                        self.assertEqual(caught.details.get("field"), field)

        self.assert_code("LANGUAGE_CONFLICT", lambda: rust_profile_description(
            rules=rust_rules(), language="Python"))
        self.assert_code("PROFILE_MISMATCH", lambda: rust_profile_description(
            rules=rust_rules(), language_version="2018"))
        self.assert_code("INVALID_PROFILE", lambda: rust_profile_description(
            rules=rust_rules(), capabilities=()))

        unregistered = Registry()
        self.assert_code("UNREGISTERED_PROFILE", lambda: select_rust(
            unregistered, self.snapshot, "crates/core/src/lib.rs", "crates-core"))
        register_rust_profile(unregistered)
        self.assert_code("DUPLICATE_PROFILE", lambda: register_rust_profile(unregistered))

        explicit_types = {
            "J64": {"domain": "rust2021:r2:i64", "match": "exact",
                    "nullable": False, "traits": ["Copy"]},
        }
        explicit = rust_profile_description(rules=rust_rules(
            revision=2, types=explicit_types))
        self.assertEqual(explicit.revision, 2)
        self.assertEqual(explicit.profile_id, "rust-edition2021-safe")

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rust-rules.json"
            raw = json.dumps(rust_rules(), indent=2, sort_keys=True).encode("utf-8")
            path.write_bytes(raw)
            from_file = rust_profile_description(rules_path=path)
            self.assertEqual(from_file.rules_digest, hashlib.sha256(raw).hexdigest())
            reformatted = Path(tmp) / "reformatted.json"
            reformatted.write_bytes(
                json.dumps(rust_rules(), separators=(",", ":")).encode("utf-8"))
            self.assertNotEqual(
                rust_profile_description(rules_path=reformatted).rules_digest,
                from_file.rules_digest)

            invalid = Path(tmp) / "invalid.json"
            invalid.write_text("{not json", encoding="utf-8")
            self.assert_code("INVALID_FIELD",
                             lambda: rust_profile_description(rules_path=invalid))
            duplicate = Path(tmp) / "duplicate.json"
            duplicate.write_text('{"id":"r","id":"r","revision":1}', encoding="utf-8")
            self.assert_code("INVALID_FIELD",
                             lambda: rust_profile_description(rules_path=duplicate))
            nonfinite = Path(tmp) / "nonfinite.json"
            nonfinite.write_text('{"id":"r","revision":1,"x":NaN}', encoding="utf-8")
            self.assert_code("INVALID_FIELD",
                             lambda: rust_profile_description(rules_path=nonfinite))
            self.assert_code("MISSING_FIELD", lambda: rust_profile_description(
                rules_path=Path(tmp) / "missing.json"))
        self.assert_code("INVALID_FIELD", lambda: rust_profile_description(
            rules_path="ignored.json", rules=rust_rules()))

    def test_missing_or_unmatched_type_table_never_falls_back(self):
        for payload in (
            {"id": "r", "revision": 1},
            {"id": "r", "revision": 1, "types": {}},
            {"id": "r", "revision": 1, "types": None},
        ):
            with self.subTest(payload=payload):
                self.assert_code("MISSING_TYPE_TABLE",
                                 lambda payload=payload: rust_profile_description(rules=payload))
        self.assert_code("INVALID_TYPE_TABLE", lambda: rust_profile_description(
            rules=rust_rules(types=[])))

        python_domain = {
            "I32": {"domain": "python-3.12:r3:int", "match": "exact",
                    "nullable": False, "traits": []},
        }
        caught = self.assert_code("PROFILE_MISMATCH", lambda: rust_profile_description(
            rules=rust_rules(types=python_domain)))
        self.assertEqual(caught.details.get("field"), "domain")

        resolved = resolve_rust_type_ref("I32", types=RULES_TYPES)
        self.assertEqual(resolved["domain"], "rust2021:r1:i32")
        self.assertEqual(resolved["traits"], ["Copy"])
        self.assertEqual(resolved["status"], "KNOWN")
        self.assertIs(resolved["training_eligible"], False)

        self.assert_code("MISSING_TYPE_TABLE", lambda: resolve_rust_type_ref("I32"))
        self.assert_code("MISSING_TYPE_TABLE",
                         lambda: resolve_rust_type_ref("I32", types={}))
        caught = self.assert_code("UNKNOWN_TYPE_REF", lambda: resolve_rust_type_ref(
            "int", types=RULES_TYPES))
        self.assertEqual(caught.details.get("status"), STATUS_UNKNOWN)
        self.assertEqual(caught.details.get("reason"), "TYPE_NOT_IN_TABLE")
        self.assertIn("I32", caught.details.get("available", []))
        self.assertEqual(caught.details.get("type_ref"), "int")

        self.assert_code("LANGUAGE_CONFLICT", lambda: resolve_rust_type_ref(
            "I32", profile={"language": "Python", "types": RULES_TYPES}))
        self.assert_code("LANGUAGE_CONFLICT", lambda: resolve_rust_type_ref(
            "I32", profile=python_profile_description(), types=RULES_TYPES))

        dynamic = {
            "I32": {"domain": "rust2021:r1:i32", "match": "dynamic",
                    "nullable": False, "traits": []},
        }
        caught = self.assert_code("UNSUPPORTED_TYPE_MATCH",
                                  lambda: resolve_rust_type_ref("I32", types=dynamic))
        self.assertEqual(caught.details.get("status"), STATUS_UNKNOWN)

        copy = require_rust_trait("I32", "Copy", types=RULES_TYPES)
        self.assertTrue(copy["proven"])
        caught = self.assert_code("UNKNOWN_TRAIT", lambda: require_rust_trait(
            "I32", "Send", types=RULES_TYPES))
        self.assertEqual(caught.details.get("status"), STATUS_UNKNOWN)
        self.assertEqual(caught.details.get("reason"), "TRAIT_REQUIRES_COMPILER")

    def test_selection_requires_evidence_and_never_falls_back(self):
        selected = self.selection
        expected_ref = "p" + digest(
            [selected.profile_id, selected.revision, selected.rules_digest])[:32]
        self.assertEqual(selected.profile_ref, expected_ref)
        self.assertEqual(selected.language, "Rust")
        self.assertEqual(selected.language_version, "2021")
        self.assertEqual(selected.toolchain_version, "rustc 1.75.0")
        self.assertIs(selected.to_dict()["training_eligible"], False)

        missing_types = rust_target_row(self.description)
        del missing_types["types"]
        self.assert_code("MISSING_TYPE_TABLE", lambda: select_rust(
            self.registry, make_snapshot({"crates-core": missing_types}),
            "crates/core/src/lib.rs", "crates-core"))
        self.assert_code("MISSING_TYPE_TABLE", lambda: select_rust(
            self.registry, make_snapshot({"crates-core": rust_target_row(
                self.description, types={})}),
            "crates/core/src/lib.rs", "crates-core"))

        for field in ("repo", "commit", "blobs", "build_targets"):
            broken = make_snapshot({"crates-core": rust_target_row(self.description)})
            del broken[field]
            with self.subTest(field=field):
                caught = self.assert_code("MISSING_FIELD", lambda broken=broken: select_rust(
                    self.registry, broken, "crates/core/src/lib.rs", "crates-core"))
                self.assertIn(field, caught.details.get("missing", []))

        missing_blob = make_snapshot({"crates-core": rust_target_row(self.description)})
        del missing_blob["blobs"]["crates/core/src/lib.rs"]
        self.assert_code("MISSING_FIELD", lambda: select_rust(
            self.registry, missing_blob, "crates/core/src/lib.rs", "crates-core"))

        for override in ({"paths": []}, {"evidence_refs": []}):
            broken = make_snapshot({"crates-core": rust_target_row(
                self.description, **override)})
            if override == {"paths": []}:
                broken["blobs"]["crates/core/src/lib.rs"] = hashlib.sha256(
                    b"crates/core/src/lib.rs").hexdigest()
            with self.subTest(override=override):
                self.assert_code("EVIDENCE_INSUFFICIENT", lambda broken=broken: select_rust(
                    self.registry, broken, "crates/core/src/lib.rs", "crates-core"))

        caught = self.assert_code("MISSING_FIELD", lambda: select_rust(
            self.registry, self.snapshot, "crates/core/src/lib.rs", None))
        self.assertIn("build_target", caught.details.get("missing", []))
        self.assert_code("TARGET_NOT_FOUND", lambda: select_rust(
            self.registry, self.snapshot, "crates/core/src/lib.rs", "missing"))
        self.assert_code("LANGUAGE_CONFLICT", lambda: select_rust(
            self.registry, self.snapshot, "crates/core/src/lib.rs", "crates-core",
            "Python"))
        self.assert_code("PROFILE_MISMATCH", lambda: select_rust(
            self.registry, make_snapshot({"crates-core": rust_target_row(
                self.description, rules_digest="f" * 64)}),
            "crates/core/src/lib.rs", "crates-core"))
        self.assert_code("PROFILE_MISMATCH", lambda: select_rust(
            self.registry, make_snapshot({"crates-core": rust_target_row(
                self.description, language_version="2018")}),
            "crates/core/src/lib.rs", "crates-core"))

        self.assert_code("UNREGISTERED_PROFILE", lambda: select_rust(
            self.registry,
            make_snapshot({"py": {
                "paths": ["pkg/a.py"],
                "profile_id": "python-3.12", "revision": 3,
                "language": "Python", "language_version": "3.12",
                "toolchain_version": "CPython 3.12.16",
                "dependency_digest": "d" * 64, "build_digest": "2" * 64,
                "rules_digest": "9" * 64, "scope_ref": "scope:py",
                "build_ref": "manifest:py", "evidence_refs": ["manifest:py"],
            }}),
            "pkg/a.py", "py"))

        both = Registry()
        register_rust_profile(both)
        py_desc = register_python_profile(both)
        py_target = {
            "paths": ["pkg/a.py"],
            "profile_id": py_desc.profile_id, "revision": py_desc.revision,
            "language": py_desc.language, "language_version": py_desc.language_version,
            "toolchain_version": "CPython 3.12.16",
            "dependency_digest": "d" * 64, "build_digest": "2" * 64,
            "rules_digest": py_desc.rules_digest, "scope_ref": "scope:py",
            "build_ref": "manifest:py", "evidence_refs": ["manifest:py"],
        }
        caught = self.assert_code("LANGUAGE_CONFLICT", lambda: select_rust(
            both, make_snapshot({"py": py_target}), "pkg/a.py", "py"))
        self.assertEqual(caught.details.get("selection_language"), "Python")
        self.assertIsInstance(
            select_python(both, make_snapshot({"py": py_target}), "pkg/a.py", "py"),
            Selection)

        shared_path = "crates/shared/src/lib.rs"
        alpha = rust_target_row(self.description, paths=[shared_path],
                                build_digest="1" * 64, scope_ref="scope:alpha",
                                build_ref="manifest:alpha")
        beta = rust_target_row(self.description, paths=[shared_path],
                               build_digest="2" * 64, scope_ref="scope:beta",
                               build_ref="manifest:beta")
        ambiguous = make_snapshot({"alpha": alpha, "beta": beta})
        caught = self.assert_code("AMBIGUOUS_TARGET", lambda: select_rust(
            self.registry, ambiguous, shared_path, None))
        self.assertEqual(caught.details.get("candidates"), ["alpha", "beta"])
        selected_alpha = select_rust(self.registry, ambiguous, shared_path, "alpha")
        selected_beta = select_rust(self.registry, ambiguous, shared_path, "beta")
        self.assertNotEqual(selected_alpha.build_digest, selected_beta.build_digest)
        self.assert_code("BATCH_MISMATCH", lambda: validate_rust_batch([
            bind_rust_row({"id": "a"}, selected_alpha),
            bind_rust_row({"id": "b"}, selected_beta),
        ], [selected_alpha, selected_beta]))

    def test_rust_build_evidence_and_forbidden_source_rejected(self):
        base = rust_target_row(self.description)
        for override, code in (
            ({"edition": "2018"}, "PROFILE_MISMATCH"),
            ({"features": "all"}, "INVALID_FIELD"),
            ({"features": ["a", "a"]}, "INVALID_FIELD"),
            ({"panic": "ignored"}, "PROFILE_MISMATCH"),
            ({"overflow_checks": "yes"}, "INVALID_FIELD"),
            ({"overflow_checks": 1}, "INVALID_FIELD"),
            ({"cargo_lock": ""}, "INVALID_FIELD"),
        ):
            row = copy.deepcopy(base)
            row.update(override)
            with self.subTest(override=override):
                self.assert_code(code, lambda row=row: validate_rust_build_evidence(row))
        for flag, reason in (("unsafe", "unsafe_forbidden"),
                             ("ffi", "ffi_forbidden"),
                             ("proc_macro", "proc_macro_forbidden"),
                             ("build_script", "build_script_forbidden")):
            row = rust_target_row(self.description, **{flag: True})
            caught = self.assert_code(
                "UNSUPPORTED_RUST_CONSTRUCT",
                lambda row=row: validate_rust_build_evidence(row))
            self.assertEqual(caught.details.get("reason"), reason)
        for source, reason in (
            ("pub unsafe fn f() {}", "unsafe_forbidden"),
            ('extern "C" fn f() {}', "ffi_forbidden"),
            ("#[proc_macro] pub fn f() {}", "proc_macro_forbidden"),
            ("#[no_mangle] pub fn f() {}", "ffi_attribute_forbidden"),
            ('pub fn f() { include!("x.rs"); }', "include_macro_forbidden"),
        ):
            with self.subTest(reason=reason):
                caught = self.assert_code(
                    "UNSUPPORTED_RUST_CONSTRUCT",
                    lambda source=source: validate_rust_source(source))
                self.assertEqual(caught.details.get("reason"), reason)
                self.assertEqual(caught.details.get("status"), "REJECTED")
        self.assertIsNone(validate_rust_source(SAFE_SOURCE))
        self.assertIsNone(validate_rust_build_evidence(base))

    def test_row_binding_sidecar_tamper_and_batch_consistency(self):
        row = {"id": "row-1", "profile": "pExisting", "training_eligible": True}
        original = copy.deepcopy(row)
        bound = bind_rust_row(row, self.selection)
        self.assertIsNot(bound, row)
        self.assertEqual(row, original)
        self.assertIs(bound["training_eligible"], False)
        self.assertEqual(bound["profile"], "pExisting")
        self.assertEqual(tuple(bound[BINDING_FIELD]), BINDING_FIELDS)
        self.assertEqual(bound[BINDING_FIELD]["profile_id"], "rust-edition2021-safe")
        self.assertIsNone(validate_rust_row(bound, self.selection))

        py_registry = Registry()
        py_desc = register_python_profile(py_registry)
        py_snapshot = make_snapshot({"py": {
            "paths": ["pkg/a.py"], "profile_id": py_desc.profile_id,
            "revision": py_desc.revision, "language": py_desc.language,
            "language_version": py_desc.language_version,
            "toolchain_version": "CPython 3.12.16", "dependency_digest": "d" * 64,
            "build_digest": "2" * 64, "rules_digest": py_desc.rules_digest,
            "scope_ref": "scope:py", "build_ref": "manifest:py",
            "evidence_refs": ["manifest:py"]}})
        py_selection = select_python(py_registry, py_snapshot, "pkg/a.py", "py")
        self.assert_code("LANGUAGE_CONFLICT",
                         lambda: bind_rust_row({"id": "x"}, py_selection))
        self.assert_code("LANGUAGE_CONFLICT",
                         lambda: validate_rust_row(bound, py_selection))

        for field in BINDING_FIELDS:
            tampered = copy.deepcopy(bound)
            expected = self.selection.__dict__[field]
            if field == "revision":
                replacement = expected + 1
            elif field in ("selection_digest", "rules_digest", "build_digest"):
                replacement = "0" * 64 if expected != "0" * 64 else "1" * 64
            else:
                replacement = expected + "-tampered"
            tampered[BINDING_FIELD][field] = replacement
            with self.subTest(field=field):
                caught = self.assert_code(
                    "BINDING_MISMATCH",
                    lambda tampered=tampered: validate_rust_row(
                        tampered, self.selection))
                self.assertEqual(caught.details.get("field"), field)

        missing = copy.deepcopy(bound)
        del missing[BINDING_FIELD]["profile_ref"]
        self.assert_code("MISSING_BINDING",
                         lambda: validate_rust_row(missing, self.selection))
        extra = copy.deepcopy(bound)
        extra[BINDING_FIELD]["extra"] = 1
        self.assert_code("BINDING_MISMATCH",
                         lambda: validate_rust_row(extra, self.selection))
        for flag in (True, 0, None):
            bad = copy.deepcopy(bound)
            if flag is None:
                del bad["training_eligible"]
            else:
                bad["training_eligible"] = flag
            with self.subTest(training_eligible=flag):
                self.assert_code("BINDING_MISMATCH",
                                 lambda bad=bad: validate_rust_row(bad, self.selection))

        other_snapshot = make_snapshot({"crates-core": rust_target_row(
            self.description, build_digest="2" * 64, scope_ref="scope:other",
            build_ref="manifest:other")})
        other_selection = select_rust(
            self.registry, other_snapshot, "crates/core/src/lib.rs", "crates-core")
        self.assert_code("BINDING_CONFLICT",
                         lambda: bind_rust_row(bound, other_selection))
        rows = [bind_rust_row({"id": "r-" + str(i)}, self.selection) for i in range(3)]
        self.assertIsNone(validate_rust_batch(rows, self.selection))
        self.assertIsNone(validate_rust_batch(rows))
        mixed = [rows[0], bind_rust_row({"id": "other"}, other_selection)]
        caught = self.assert_code(
            "BATCH_MISMATCH",
            lambda: validate_rust_batch(mixed, [self.selection, other_selection]))
        self.assertIn("build_digest", caught.details["mismatches"][0]["changed"])
        self.assert_code("LANGUAGE_CONFLICT",
                         lambda: validate_rust_batch(
                             rows, [self.selection, py_selection, self.selection]))
        self.assert_code("BATCH_MISMATCH", lambda: validate_rust_batch(mixed))

    def test_isolated_import_and_no_executable_config(self):
        script = '''
import sys

class BlockRepositoryModules:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "behavior_proto" or fullname.startswith("behavior_proto."):
            raise AssertionError("repository module import attempted: " + fullname)
        return None

sys.meta_path.insert(0, BlockRepositoryModules())

from data_factory.profile_registry import Registry
from data_factory.language_adapters.rust import (
    register_rust_profile, select_rust, bind_rust_row, validate_rust_row,
    resolve_rust_type_ref,
)

registry = Registry()
description = register_rust_profile(registry)
types = {
    "I32": {"domain": "rust2021:r1:i32", "match": "exact",
            "nullable": False, "traits": ["Copy"]},
}
snapshot = {
    "repo": "repo:subprocess",
    "commit": "c" * 40,
    "blobs": {"src/lib.rs": "b" * 64},
    "build_targets": {
        "core": {
            "paths": ["src/lib.rs"],
            "profile_id": description.profile_id,
            "revision": description.revision,
            "language": description.language,
            "language_version": description.language_version,
            "toolchain_version": "rustc 1.75.0",
            "dependency_digest": "d" * 64,
            "build_digest": "1" * 64,
            "rules_digest": description.rules_digest,
            "scope_ref": "scope:core",
            "build_ref": "manifest:core",
            "evidence_refs": ["manifest:core"],
            "types": types,
        }
    },
}
selection = select_rust(registry, snapshot, "src/lib.rs", "core")
row = bind_rust_row({"id": "subprocess-row"}, selection)
validate_rust_row(row, selection)
resolved = resolve_rust_type_ref("I32", types=types)
print("OK" if resolved["domain"] == "rust2021:r1:i32" else "FAIL")
'''
        flags = ["-B"] + (["-O"] if sys.flags.optimize else [])
        result = subprocess.run(
            [sys.executable, *flags, "-c", script],
            cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "OK")

        calls = []

        def boom():
            calls.append("called")
            raise AssertionError("configuration callable must never run")

        with_plugin = make_snapshot({"crates-core": rust_target_row(self.description)})
        with_plugin["build_targets"]["crates-core"]["plugin_path"] = "evil.module"
        self.assert_code("EXECUTABLE_CONFIG", lambda: select_rust(
            self.registry, with_plugin, "crates/core/src/lib.rs", "crates-core"))
        with_callable = make_snapshot({"crates-core": rust_target_row(self.description)})
        with_callable["metadata"] = {"nested": {"entry_point": boom}}
        self.assert_code("EXECUTABLE_CONFIG", lambda: build_rust_snapshot(with_callable))
        rules_with_callable = rust_rules()
        rules_with_callable["plugin"] = boom
        self.assert_code("EXECUTABLE_CONFIG", lambda: rust_profile_description(
            rules=rules_with_callable))
        self.assertEqual(calls, [])

    def test_tooling_missing_and_version_mismatch_degrade_to_unknown(self):
        missing = probe_rust_tooling(
            rustc_path="/nonexistent/rustc", cargo_path="/nonexistent/cargo",
            require_cargo=True)
        self.assertEqual(missing["status"], STATUS_UNKNOWN)
        self.assertEqual(missing["reason"], "TOOLCHAIN_MISSING")
        self.assertIs(missing["training_eligible"], False)
        self.assertEqual(missing["rustc"]["status"], STATUS_UNKNOWN)
        self.assertEqual(missing["cargo"]["status"], STATUS_UNKNOWN)

        checked = check_rust_version("rustc 1.75.0", probe=missing)
        self.assertEqual(checked["status"], STATUS_UNKNOWN)
        self.assertEqual(checked["reason"], "TOOLCHAIN_MISSING")

        receipt = verify_rust_source(
            "pub fn f() {}", expected_version="rustc 1.75.0",
            rustc_path="/nonexistent/rustc")
        self.assertEqual(receipt["status"], STATUS_UNKNOWN)
        self.assertEqual(receipt["reason"], "TOOLCHAIN_MISSING")
        self.assertEqual(receipt["configs"], [])
        self.assertIs(receipt["training_eligible"], False)

        no_expected = verify_rust_source("pub fn f() {}")
        self.assertEqual(no_expected["status"], STATUS_UNKNOWN)
        self.assertIn(no_expected["reason"],
                      ("TOOLCHAIN_MISSING", "TOOLCHAIN_VERSION_UNSPECIFIED"))

        with tempfile.TemporaryDirectory() as tmp:
            crate = Path(tmp)
            (crate / "src").mkdir()
            (crate / "Cargo.toml").write_text(
                '[package]\nname = "probe"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8")
            (crate / "src" / "lib.rs").write_text(
                "pub fn f() -> i32 { 1 }\n", encoding="utf-8")
            crate_receipt = verify_rust_crate(
                crate, expected_version="rustc 1.75.0",
                cargo_path="/nonexistent/cargo")
            self.assertEqual(crate_receipt["status"], STATUS_UNKNOWN)
            self.assertEqual(crate_receipt["reason"], "TOOLCHAIN_MISSING")
            self.assertEqual(crate_receipt["results"], [])

        host = probe_rust_tooling()
        if host["status"] == STATUS_OK:
            mismatch = check_rust_version("rustc 0.0.0", probe=host)
            self.assertEqual(mismatch["status"], STATUS_UNKNOWN)
            self.assertEqual(mismatch["reason"], "TOOLCHAIN_VERSION_MISMATCH")
            self.assertEqual(mismatch["numeric_version"], host["version"])
            mismatch_receipt = verify_rust_source(
                "pub fn f() {}", expected_version="rustc 0.0.0")
            self.assertEqual(mismatch_receipt["status"], STATUS_UNKNOWN)
            self.assertEqual(mismatch_receipt["reason"],
                             "TOOLCHAIN_VERSION_MISMATCH")
            self.assertEqual(mismatch_receipt["configs"], [])
        else:
            self.assertEqual(host["status"], STATUS_UNKNOWN)
            self.assertTrue(host["reason"])

    def test_real_rustc_compile_and_test_when_available(self):
        host = probe_rust_tooling()
        if host["status"] != STATUS_OK:
            receipt = verify_rust_source(
                SAFE_SOURCE, expected_version="rustc 1.75.0", run_tests=True)
            self.assertEqual(receipt["status"], STATUS_UNKNOWN)
            self.assertEqual(receipt["configs"], [])
            return
        expected = "rustc " + host["rustc"]["numeric_version"]
        receipt = verify_rust_source(
            SAFE_SOURCE, expected_version=expected,
            overflow_checks=(True, False), run_tests=True)
        self.assertEqual(receipt["status"], STATUS_PASS, receipt)
        self.assertEqual(receipt["reason"], None)
        self.assertEqual(len(receipt["configs"]), 2)
        for cfg in receipt["configs"]:
            self.assertEqual(cfg["status"], STATUS_PASS)
            self.assertEqual(cfg["compile"]["returncode"], 0)
            self.assertEqual(cfg["test_compile"]["returncode"], 0)
            self.assertEqual(cfg["test_run"]["returncode"], 0)
            self.assertGreaterEqual(cfg["test_passed"], 1)
        self.assertTrue(receipt["commands"])
        self.assertIs(receipt["training_eligible"], False)
        self.assertIs(receipt["formal_export"], False)
        self.assertIsNone(validate_rust_receipt(receipt))

        failing = verify_rust_source(
            'pub fn bad() -> i32 { "not an integer" }',
            expected_version=expected, overflow_checks=True)
        self.assertEqual(failing["status"], STATUS_FAIL)
        self.assertEqual(failing["reason"], "RUSTC_VERIFICATION_FAILED")
        self.assertNotEqual(failing["configs"][0]["compile"]["returncode"], 0)
        self.assertIn("error", failing["configs"][0]["compile"]["stderr"])

        no_tests = verify_rust_source(
            "pub fn ok() -> i32 { 1 }\n", expected_version=expected,
            overflow_checks=True, run_tests=True)
        self.assertEqual(no_tests["status"], STATUS_FAIL)
        self.assertEqual(no_tests["reason"], "NO_TESTS_EXECUTED")

    def test_real_cargo_offline_check_and_test_when_available(self):
        host = probe_rust_tooling(require_cargo=True)
        with tempfile.TemporaryDirectory() as tmp:
            crate = Path(tmp)
            (crate / "src").mkdir()
            (crate / "Cargo.toml").write_text(
                '[package]\nname = "rust_probe"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8")
            (crate / "src" / "lib.rs").write_text(SAFE_SOURCE, encoding="utf-8")
            if host["status"] != STATUS_OK:
                receipt = verify_rust_crate(
                    crate, expected_version="rustc 1.75.0")
                self.assertEqual(receipt["status"], STATUS_UNKNOWN)
                self.assertEqual(receipt["results"], [])
                return
            expected = "rustc " + host["rustc"]["numeric_version"]
            lock = subprocess.run(
                [host["cargo"]["path"], "generate-lockfile", "--offline"],
                cwd=crate, capture_output=True, text=True, timeout=60, check=False)
            self.assertEqual(lock.returncode, 0, lock.stderr)
            self.assertTrue((crate / "Cargo.lock").is_file())

            receipt = verify_rust_crate(
                crate, expected_version=expected, package="rust_probe")
            self.assertEqual(receipt["status"], STATUS_PASS, receipt)
            self.assertEqual(receipt["reason"], None)
            stages = [item["stage"] for item in receipt["results"]]
            self.assertEqual(stages, ["metadata", "check", "test"])
            for item in receipt["results"]:
                self.assertEqual(item["returncode"], 0)
                self.assertIn("--locked", item["argv"])
                self.assertIn("--offline", item["argv"])
            self.assertGreaterEqual(receipt["test_passed"], 1)
            self.assertIs(receipt["training_eligible"], False)
            self.assertIsNone(validate_rust_receipt(receipt))

            ungenerated = Path(tmp) / "no-lock"
            (ungenerated / "src").mkdir(parents=True)
            (ungenerated / "Cargo.toml").write_text(
                '[package]\nname = "no_lock"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8")
            (ungenerated / "src" / "lib.rs").write_text(
                "pub fn f() -> i32 { 1 }\n", encoding="utf-8")
            no_lock = verify_rust_crate(ungenerated, expected_version=expected)
            self.assertEqual(no_lock["status"], STATUS_FAIL)
            self.assertEqual(no_lock["reason"], "CARGO_METADATA_FAILED")

            build_script = Path(tmp) / "build-script"
            (build_script / "src").mkdir(parents=True)
            (build_script / "Cargo.toml").write_text(
                '[package]\nname = "b"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8")
            (build_script / "build.rs").write_text("fn main() {}\n", encoding="utf-8")
            (build_script / "src" / "lib.rs").write_text(
                "pub fn f() -> i32 { 1 }\n", encoding="utf-8")
            caught = self.assert_code(
                "UNSUPPORTED_RUST_CONSTRUCT",
                lambda: verify_rust_crate(build_script, expected_version=expected))
            self.assertEqual(caught.details.get("reason"), "build_script_forbidden")

            proc_macro = Path(tmp) / "proc-macro"
            (proc_macro / "src").mkdir(parents=True)
            (proc_macro / "Cargo.toml").write_text(
                '[package]\nname = "pm"\nversion = "0.1.0"\nedition = "2021"\n'
                '[lib]\nproc-macro = true\n', encoding="utf-8")
            (proc_macro / "src" / "lib.rs").write_text(
                "pub fn f() -> i32 { 1 }\n", encoding="utf-8")
            caught = self.assert_code(
                "UNSUPPORTED_RUST_CONSTRUCT",
                lambda: verify_rust_crate(proc_macro, expected_version=expected))
            self.assertEqual(caught.details.get("reason"), "proc_macro_forbidden")

    def test_receipt_validation_rejects_fabricated_pass(self):
        source_receipt = {
            "kind": "rust_source_verification",
            "status": STATUS_PASS,
            "reason": None,
            "tooling": {"status": STATUS_OK},
            "expected_checked": {"status": STATUS_OK, "expected": "rustc 1.75.0"},
            "run_tests": True,
            "configs": [{
                "status": STATUS_PASS,
                "compile": {"returncode": 0},
                "test_run": {"returncode": 0},
                "test_passed": 1,
            }],
            "training_eligible": False,
        }
        self.assertIsNone(validate_rust_receipt(source_receipt))
        unknown = {"status": STATUS_UNKNOWN, "reason": "TOOLCHAIN_MISSING",
                   "training_eligible": False}
        self.assertIsNone(validate_rust_receipt(unknown))
        self.assert_code("INVALID_RECEIPT",
                         lambda: validate_rust_receipt({**unknown, "reason": ""}))
        self.assert_code("INVALID_RECEIPT", lambda: validate_rust_receipt(
            {**source_receipt, "training_eligible": True}))
        self.assert_code("INVALID_RECEIPT", lambda: validate_rust_receipt(
            {**source_receipt, "tooling": {"status": STATUS_UNKNOWN}}))
        self.assert_code("INVALID_RECEIPT", lambda: validate_rust_receipt(
            {**source_receipt, "expected_checked": {"status": STATUS_UNKNOWN}}))

        failed_test = copy.deepcopy(source_receipt)
        failed_test["configs"][0]["test_run"]["returncode"] = 1
        self.assert_code("INVALID_RECEIPT",
                         lambda: validate_rust_receipt(failed_test))
        zero_tests = copy.deepcopy(source_receipt)
        zero_tests["configs"][0]["test_passed"] = 0
        self.assert_code("INVALID_RECEIPT",
                         lambda: validate_rust_receipt(zero_tests))
        bad_compile = copy.deepcopy(source_receipt)
        bad_compile["configs"][0]["compile"]["returncode"] = 101
        self.assert_code("INVALID_RECEIPT",
                         lambda: validate_rust_receipt(bad_compile))

        crate_receipt = {
            "kind": "rust_crate_verification",
            "status": STATUS_PASS,
            "reason": None,
            "tooling": {"status": STATUS_OK},
            "expected_checked": {"status": STATUS_OK, "expected": "rustc 1.75.0"},
            "results": [
                {"stage": "metadata", "returncode": 0},
                {"stage": "check", "returncode": 0},
                {"stage": "test", "returncode": 0},
            ],
            "test_passed": 1,
            "training_eligible": False,
        }
        self.assertIsNone(validate_rust_receipt(crate_receipt, selection=self.selection))
        missing_test = copy.deepcopy(crate_receipt)
        missing_test["results"] = missing_test["results"][:2]
        self.assert_code("INVALID_RECEIPT",
                         lambda: validate_rust_receipt(missing_test))
        no_pass = copy.deepcopy(crate_receipt)
        no_pass["test_passed"] = 0
        self.assert_code("INVALID_RECEIPT", lambda: validate_rust_receipt(no_pass))

        mismatched = copy.deepcopy(source_receipt)
        mismatched["expected_checked"]["expected"] = "rustc 0.0.0"
        caught = self.assert_code("BINDING_MISMATCH", lambda: validate_rust_receipt(
            mismatched, selection=self.selection))
        self.assertEqual(caught.details.get("field"), "expected_version")
        self.assert_code("BINDING_MISMATCH", lambda: bind_rust_row(
            {"id": "x"}, self.selection, verification=mismatched))

        degraded = {"status": STATUS_UNKNOWN, "reason": "TOOLCHAIN_MISSING",
                    "training_eligible": False}
        degraded_row = bind_rust_row(
            {"id": "degraded"}, self.selection, verification=degraded)
        self.assertIs(degraded_row["training_eligible"], False)
        self.assertEqual(degraded_row["rust_verification"]["status"], STATUS_UNKNOWN)
        self.assertIsNone(validate_rust_row(degraded_row, self.selection))
        bound = bind_rust_row({"id": "bound"}, self.selection, verification=source_receipt)
        self.assertIs(bound["training_eligible"], False)
        self.assertIsNone(validate_rust_row(bound, self.selection))


if __name__ == "__main__":
    unittest.main()
