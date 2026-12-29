"""Systematic rejection and negative tests for the P1 Go adapter.

Basis: docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md Go section,
§2.2 semantic difference table, §4.1 toolchain table, and GO1-GO6 rejection
table. Every negative case must end in an explicit rejection, FAIL, or UNKNOWN
and must never fake PASS or fall back to Python or another language.

These tests are offline and deterministic: no network, teacher API, ``.env``,
secret, or ``reports/data_factory/runs/`` access. Real ``go test`` is used for
compile/type/logic negatives; injected fake ``go`` scripts and mocks simulate
missing, unreadable, timed-out, and version-mismatched toolchains.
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
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from data_factory.language_adapters import go as go_adapter
from data_factory.language_adapters.go import (
    DEFAULT_MAX_FILENAME_BYTES,
    DEFAULT_MAX_RULES_BYTES,
    DEFAULT_MAX_RULES_DEPTH,
    DEFAULT_MAX_SOURCE_BYTES,
    DEFAULT_MAX_SOURCE_FILES,
    DEFAULT_MAX_TOTAL_SOURCE_BYTES,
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
from data_factory.profile_registry import (
    ProfileDescription,
    ProfileRegistryError,
    Registry,
)

ROOT = Path(__file__).resolve().parents[1]
GO_VERSION_RE = re.compile(r"go version\s+(go\S+)")

GO_PASS_FILES = {
    "add.go": "package fixture\n\nfunc Add(a, b int) int { return a + b }\n",
    "add_test.go": (
        "package fixture\n\nimport \"testing\"\n\n"
        "func TestAdd(t *testing.T) {\n"
        "\tif Add(2, 3) != 5 { t.Fatal(\"bad sum\") }\n"
        "}\n"
    ),
}
GO_SYNTAX_ERROR_FILES = {
    "add.go": "package fixture\nfunc Add(a, b int) int { return a + }\n",
    "add_test.go": GO_PASS_FILES["add_test.go"],
}
GO_TYPE_ERROR_FILES = {
    "add.go": "package fixture\nfunc Add(a, b int) int { return a + \"bad\" }\n",
    "add_test.go": GO_PASS_FILES["add_test.go"],
}
GO_UNDEFINED_FILES = {
    "add.go": "package fixture\nfunc Add(a, b int) int { return missing(a, b) }\n",
    "add_test.go": GO_PASS_FILES["add_test.go"],
}
GO_LOGIC_FAIL_FILES = {
    "add.go": GO_PASS_FILES["add.go"],
    "add_test.go": (
        "package fixture\n\nimport \"testing\"\n\n"
        "func TestAdd(t *testing.T) {\n"
        "\tif Add(2, 3) != 6 { t.Fatal(\"expected failure\") }\n"
        "}\n"
    ),
}


def find_real_go():
    candidates = [str(Path.home() / ".local" / "go" / "bin" / "go"),
                  shutil.which("go"),
                  shutil.which("go", path=os.defpath)]
    goroot = os.environ.get("GOROOT")
    if goroot:
        candidates.append(str(Path(goroot) / "bin" / "go"))
    seen = set()
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        resolved = os.path.realpath(candidate)
        if resolved in seen:
            continue
        seen.add(resolved)
        version = real_go_version(candidate)
        language = ".".join(version[2:].split(".")[:2])
        if language == LANGUAGE_VERSION:
            return candidate
    return None


def real_go_version(go):
    completed = subprocess.run(
        [go, "version"], capture_output=True, text=True, check=False)
    output = (completed.stdout or "") + "\n" + (completed.stderr or "")
    match = GO_VERSION_RE.search(output)
    if completed.returncode != 0 or match is None:
        raise AssertionError("unrecognized go version output: " + output.strip())
    return match.group(1)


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


def go_build_facts(**overrides):
    facts = {
        "goos": "linux", "goarch": "amd64", "build_tags": ["taglocked"],
        "cgo_enabled": False, "replace_locked": True,
        "toolchain_version": "go1.26.0", "language_version": "1.26",
    }
    facts.update(overrides)
    return facts


def base_rules():
    return copy.deepcopy(load_go_rules())


def make_fake_go(directory, *, version="go1.26.0", mode="pass"):
    path = Path(directory) / f"fake-go-{mode}"
    log = Path(directory) / f"fake-go-{mode}.log"
    if mode == "unreadable":
        body = ["#!/bin/sh", "echo 'not a go version line'", "exit 0"]
    elif mode == "version_fail":
        body = ["#!/bin/sh", "echo 'boom' >&2", "exit 2"]
    elif mode == "sleep_version":
        body = ["#!/bin/sh", "sleep 1",
                f'echo "go version {version} linux/amd64"', "exit 0"]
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
    if mode == "pass":
        body += ['echo \'{"Action":"run","Test":"TestAdd"}\'',
                 'echo \'{"Action":"pass","Test":"TestAdd"}\'',
                 'echo \'{"Action":"pass"}\'', "exit 0"]
    elif mode == "noevent":
        body += ['echo \'{"Action":"pass"}\'', "exit 0"]
    elif mode == "wrongtest":
        body += ['echo \'{"Action":"pass","Test":"TestOther"}\'', "exit 0"]
    elif mode == "fail":
        body += ['echo \'{"Action":"fail","Test":"TestAdd"}\'', "exit 1"]
    elif mode == "compilefail":
        body += ['echo \'{"Action":"build-fail"}\'',
                 "echo 'build failed' >&2", "exit 1"]
    elif mode == "pass_rc1":
        body += ['echo \'{"Action":"pass","Test":"TestAdd"}\'', "exit 1"]
    elif mode == "fail_rc0":
        body += ['echo \'{"Action":"fail","Test":"TestAdd"}\'', "exit 0"]
    elif mode == "malformed":
        body += ["echo 'not json'", "exit 0"]
    elif mode == "sleep_test":
        body += ["sleep 1", "exit 0"]
    elif mode not in ("unreadable", "version_fail", "sleep_version"):
        raise AssertionError("unknown fake mode: " + mode)
    path.write_text("\n".join(body) + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path, log


class GoRejectionBase(unittest.TestCase):
    def setUp(self):
        self.description = go_profile_description()
        self.registry = Registry()
        register_go_profile(self.registry)
        self.snapshot = make_snapshot(self.description)
        self.selection = select_go(
            self.registry, self.snapshot, "svc/main.go", "svc-go")

    def assert_code(self, code, fn, details=None):
        with self.assertRaises(ProfileRegistryError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception.message, str)
        self.assertIsInstance(caught.exception.details, dict)
        if details is not None:
            for key, value in details.items():
                self.assertEqual(caught.exception.details.get(key), value)
        return caught.exception

    def assert_never_pass(self, result):
        self.assertFalse(result.passed)
        self.assertNotEqual(result.status, "PASS")
        self.assertNotEqual(result.code, "GO_TEST_PASSED")

    def require_real_go(self):
        go = find_real_go()
        if go is None:
            self.fail("real Go 1.26 toolchain is required; "
                      "missing-toolchain paths use injected fakes")
        version = real_go_version(go)
        language = ".".join(version[2:].split(".")[:2])
        self.assertEqual(
            language, LANGUAGE_VERSION,
            f"installed Go {version} does not match profile Go {LANGUAGE_VERSION}")
        return go, version


class GoWrongCodeRejectionTests(GoRejectionBase):
    def test_real_go_wrong_code_type_and_logic_never_pass(self):
        go, version = self.require_real_go()
        facts = go_build_facts(
            toolchain_version=version, language_version=LANGUAGE_VERSION)
        good = verify_go_package(
            GO_PASS_FILES, package="fixture", test_name="TestAdd",
            build_facts=facts, go_binary=go)
        self.assertEqual(good.status, "PASS")
        self.assertTrue(good.passed)
        self.assertEqual(good.code, "GO_TEST_PASSED")
        for files, code in (
            (GO_SYNTAX_ERROR_FILES, "GO_COMPILE_FAILED"),
            (GO_TYPE_ERROR_FILES, "GO_COMPILE_FAILED"),
            (GO_UNDEFINED_FILES, "GO_COMPILE_FAILED"),
            (GO_LOGIC_FAIL_FILES, "GO_TEST_FAILED"),
        ):
            with self.subTest(code=code):
                result = verify_go_package(
                    files, package="fixture", test_name="TestAdd",
                    build_facts=facts, go_binary=go)
                self.assert_never_pass(result)
                self.assertEqual(result.status, "FAIL")
                self.assertEqual(result.code, code)

    def test_fake_go_requires_exact_pass_event_to_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = (
                ("noevent", "UNKNOWN", "GO_TEST_RESULT_UNVERIFIED"),
                ("wrongtest", "UNKNOWN", "GO_TEST_RESULT_UNVERIFIED"),
                ("fail_rc0", "UNKNOWN", "GO_TEST_RESULT_UNVERIFIED"),
                ("malformed", "UNKNOWN", "GO_TEST_RESULT_UNVERIFIED"),
                ("pass_rc1", "FAIL", "GO_TEST_FAILED"),
                ("compilefail", "FAIL", "GO_COMPILE_FAILED"),
                ("fail", "FAIL", "GO_TEST_FAILED"),
            )
            for mode, status, code in cases:
                fake, _ = make_fake_go(tmp, mode=mode)
                with self.subTest(mode=mode):
                    result = verify_go_package(
                        GO_PASS_FILES, package="fixture",
                        test_name="TestAdd", build_facts=go_build_facts(),
                        go_binary=str(fake))
                    self.assert_never_pass(result)
                    self.assertEqual(result.status, status)
                    self.assertEqual(result.code, code)
            good, _ = make_fake_go(tmp, mode="pass")
            passed = verify_go_package(
                GO_PASS_FILES, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts(), go_binary=str(good))
            self.assertEqual(passed.status, "PASS")
            self.assertTrue(passed.passed)

    def test_wrong_package_clause_rejected_and_external_test_allowed(self):
        wrong = {
            "add.go": "package other\nfunc Add(a, b int) int { return a + b }\n",
            "add_test.go": GO_PASS_FILES["add_test.go"].replace(
                "package fixture", "package other"),
        }
        with tempfile.TemporaryDirectory() as tmp:
            fake, log = make_fake_go(tmp, mode="pass")
            caught = self.assert_code(
                "GO_PACKAGE_MISMATCH",
                lambda: verify_go_package(
                    wrong, package="fixture", test_name="TestAdd",
                    build_facts=go_build_facts(), go_binary=str(fake)))
            self.assertEqual(caught.details.get("expected"), "fixture")
            self.assertEqual(caught.details.get("declared"), "other")
            self.assertFalse(log.exists())
        external = {
            "add.go": GO_PASS_FILES["add.go"],
            "add_test.go": GO_PASS_FILES["add_test.go"].replace(
                "package fixture", "package fixture_test"),
        }
        result = verify_go_package(
            external, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), go_binary="/nonexistent/p1-go")
        self.assertEqual(result.status, "UNKNOWN")
        self.assertEqual(result.code, "GO_TOOLCHAIN_MISSING")
        commented = {"add.go": "// leading comment\n/* block */\npackage fixture\n"}
        result = verify_go_package(
            commented, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), go_binary="/nonexistent/p1-go")
        self.assertEqual(result.status, "UNKNOWN")
        self.assertEqual(result.code, "GO_TOOLCHAIN_MISSING")
        self.assert_code(
            "GO_PACKAGE_MISMATCH",
            lambda: verify_go_package(
                {"add.go": "package fixture_test\n"}, package="fixture",
                test_name="TestAdd", build_facts=go_build_facts(),
                go_binary="/nonexistent/p1-go"))


class GoTypeErrorRejectionTests(GoRejectionBase):
    def test_build_target_type_errors_rejected(self):
        cases = (
            ("goos", 123, "INVALID_FIELD"),
            ("goarch", "", "INVALID_FIELD"),
            ("goos", " linux", "INVALID_FIELD"),
            ("build_tags", "tag", "INVALID_FIELD"),
            ("build_tags", [1], "INVALID_FIELD"),
            ("build_tags", ["a", "a"], "INVALID_FIELD"),
            ("build_tags", [""], "INVALID_FIELD"),
            ("build_tags", [" a"], "INVALID_FIELD"),
            ("cgo_enabled", 1, "INVALID_FIELD"),
            ("cgo_enabled", "false", "INVALID_FIELD"),
            ("cgo_enabled", True, "GO_CGO_UNSUPPORTED"),
            ("replace_locked", 1, "INVALID_FIELD"),
            ("replace_locked", False, "GO_UNLOCKED_REPLACE"),
            ("toolchain_version", 122, "INVALID_FIELD"),
            ("language_version", 1.26, "INVALID_FIELD"),
            ("language_version", True, "INVALID_FIELD"),
            ("language_version", "1.26.5", "INVALID_FIELD"),
        )
        for field, value, code in cases:
            with self.subTest(field=field, value=value):
                broken = make_go_target(self.description, **{field: value})
                self.assert_code(
                    code, lambda broken=broken: validate_go_build_target(broken))
        for field in ("goos", "goarch", "build_tags", "cgo_enabled",
                      "replace_locked", "toolchain_version"):
            broken = make_go_target(self.description)
            broken[field] = None
            with self.subTest(missing=field):
                self.assert_code(
                    "MISSING_FIELD",
                    lambda broken=broken: validate_go_build_target(broken))
        self.assert_code("INVALID_FIELD", lambda: validate_go_build_target([]))

    def test_type_table_entry_type_errors_and_unknown_python_names(self):
        bad_entries = (
            {"domain": "int32", "nullable": "false"},
            {"domain": "int32", "nullable": 1},
            {"domain": "int32", "nullable": None},
            {"domain": "int32", "traits": "abc"},
            {"domain": "int32", "traits": [1]},
            {"domain": "int32", "traits": ["a", "a"]},
            {"domain": "int32", "traits": [""]},
            {"domain": "int32", "traits": {}},
            {"domain": ""},
            {"domain": 1},
            {},
        )
        for entry in bad_entries:
            with self.subTest(entry=entry):
                rules = {"types": {"int32": entry}}
                self.assert_code("INVALID_FIELD", lambda rules=rules:
                    describe_go_type("int32", rules=rules))
        for type_name in ("str", "float", "list", "dict", "tuple", "bytes",
                          "object", "None", "Int32", "BOOL"):
            with self.subTest(type_name=type_name):
                caught = self.assert_code("GO_TYPE_UNKNOWN", lambda name=type_name:
                    describe_go_type(name))
                self.assertEqual(caught.details.get("type_name"), type_name)
        for type_name in ("", " int32", 123, None):
            with self.subTest(type_name=type_name):
                self.assert_code("INVALID_FIELD",
                                 lambda name=type_name: describe_go_type(name))
        with tempfile.TemporaryDirectory() as tmp:
            rules = base_rules()
            rules["types"]["int32"]["nullable"] = "false"
            path = Path(tmp) / "bad-nullable.json"
            path.write_text(json.dumps(rules), encoding="utf-8")
            self.assert_code("INVALID_FIELD",
                             lambda: load_go_rules(rules_path=path))
            self.assert_code("INVALID_FIELD", lambda:
                go_profile_description(rules_path=path))

    def test_semantic_fact_type_errors_return_unknown(self):
        cases = (
            (check_go_map_lookup, {"has_comma_ok": 1,
                                   "uses_zero_value_for_existence": False}),
            (check_go_map_lookup, {"has_comma_ok": True,
                                   "uses_zero_value_for_existence": "false"}),
            (check_go_slice_writeback, {"preserves_backing_alias": 1,
                                        "capacity_considered": True,
                                        "returns_length_separately": True}),
            (check_go_typed_nil, {"has_dynamic_type_evidence": True,
                                  "collapses_typed_nil_to_nil_interface": "no"}),
            (check_go_defer_first_error, {"defer_order": "LIFO",
                                          "args_at_registration": True,
                                          "first_error_prefix": True,
                                          "close_count": True}),
            (check_go_defer_first_error, {"defer_order": 1,
                                          "args_at_registration": True,
                                          "first_error_prefix": True,
                                          "close_count": 1}),
            (check_go_deterministic_order, {
                "requires_deterministic_order": True,
                "relies_on_map_iteration": False, "explicit_sort": "yes",
                "tested_multiple_insertion_orders": True}),
            (check_go_build_tags, {"bound_tags": "tag", "target_tags": [],
                                   "hardcoded_platform_value": False}),
            (check_go_build_tags, {"bound_tags": ["a"], "target_tags": ["a"],
                                   "hardcoded_platform_value": 1}),
            (check_go_build_tags, {"bound_tags": [1], "target_tags": ["a"],
                                   "hardcoded_platform_value": False}),
        )
        for checker, facts in cases:
            with self.subTest(checker=checker.__name__, facts=facts):
                result = checker(**facts)
                self.assertEqual(result["status"], "UNKNOWN")
                self.assertEqual(result["code"], "GO_FACT_INVALID")
        for checker in (check_go_map_lookup, check_go_slice_writeback,
                        check_go_typed_nil, check_go_defer_first_error,
                        check_go_deterministic_order, check_go_build_tags):
            with self.subTest(missing=checker.__name__):
                result = checker()
                self.assertEqual(result["status"], "UNKNOWN")
                self.assertEqual(result["code"], "GO_FACT_MISSING")


class GoVersionMismatchRejectionTests(GoRejectionBase):
    def test_real_go_version_mismatch_degrades_unknown_without_test(self):
        go, version = self.require_real_go()
        mismatch = "go1.26.99" if version != "go1.26.99" else "go1.26.98"
        status = probe_go_toolchain(mismatch, go_binary=go)
        self.assertEqual(status.status, "UNKNOWN")
        self.assertTrue(status.available)
        self.assertFalse(status.verified)
        self.assertEqual(status.code, "GO_TOOLCHAIN_VERSION_MISMATCH")
        self.assertEqual(status.expected_version, mismatch)
        self.assertEqual(status.actual_version, version)
        self.assertIn(mismatch, status.reason)
        self.assertIn(version, status.reason)
        self.assertIn("refusing to compile or test", status.reason)
        result = verify_go_package(
            GO_PASS_FILES, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(
                toolchain_version=mismatch, language_version=LANGUAGE_VERSION),
            go_binary=go)
        self.assert_never_pass(result)
        self.assertEqual(result.status, "UNKNOWN")
        self.assertEqual(result.code, "GO_TOOLCHAIN_VERSION_MISMATCH")
        self.assertEqual(result.command, ())
        self.assertEqual(result.event_count, 0)

    def test_build_target_rules_and_fake_version_mismatch_rejected(self):
        for bad in ("go1.25.0", "go1.27.0", "go1.260", "go1.2", "1.26.5"):
            with self.subTest(toolchain=bad):
                broken = make_go_target(
                    self.description, toolchain_version=bad)
                self.assert_code("GO_TOOLCHAIN_MISMATCH",
                                 lambda broken=broken:
                                 validate_go_build_target(broken))
        padded = make_go_target(
            self.description, toolchain_version="go1.26.0 ")
        self.assert_code("INVALID_FIELD", lambda:
            validate_go_build_target(padded))
        changed = make_snapshot(
            self.description, language_version="1.27",
            toolchain_version="go1.27.0")
        caught = self.assert_code(
            "PROFILE_MISMATCH",
            lambda: select_go(self.registry, changed, "svc/main.go", "svc-go"))
        self.assertEqual(caught.details.get("field"), "language_version")
        with tempfile.TemporaryDirectory() as tmp:
            for payload in (
                {"language": "Python"}, {"language": "Rust"},
                {"language_version": "1.27"},
                {"language_version": 1.26},
            ):
                rules = base_rules()
                rules.update(payload)
                path = Path(tmp) / "rules.json"
                path.write_text(json.dumps(rules), encoding="utf-8")
                with self.subTest(payload=payload):
                    self.assert_code("PROFILE_MISMATCH", lambda path=path:
                        go_profile_description(rules_path=path))
            fake, log = make_fake_go(tmp, version="go1.25.0", mode="pass")
            status = probe_go_toolchain("go1.26.0", go_binary=str(fake))
            self.assertEqual(status.status, "UNKNOWN")
            self.assertEqual(status.code, "GO_TOOLCHAIN_VERSION_MISMATCH")
            self.assertEqual(status.actual_version, "go1.25.0")
            result = verify_go_package(
                GO_PASS_FILES, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts(toolchain_version="go1.26.0"),
                go_binary=str(fake))
            self.assert_never_pass(result)
            self.assertEqual(result.code, "GO_TOOLCHAIN_VERSION_MISMATCH")
            self.assertEqual(result.command, ())
            self.assertFalse(log.exists())

    def test_identity_revision_and_registration_rejections(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = (
                ({"revision": 1}, "MISSING_FIELD", "id"),
                ({"id": "", "revision": 1}, "MISSING_FIELD", "id"),
                ({"id": " go-1.26", "revision": 1}, "INVALID_FIELD", None),
                ({"id": "go-1.26"}, "MISSING_FIELD", "revision"),
                ({"id": "go-1.26", "revision": None}, "MISSING_FIELD", "revision"),
                ({"id": "go-1.26", "revision": 0}, "INVALID_REVISION", None),
                ({"id": "go-1.26", "revision": -1}, "INVALID_REVISION", None),
                ({"id": "go-1.26", "revision": True}, "INVALID_REVISION", None),
                ({"id": "go-1.26", "revision": "1"}, "INVALID_REVISION", None),
                ({"id": "go-1.26", "revision": 1.0}, "INVALID_REVISION", None),
            )
            for index, (payload, code, missing_field) in enumerate(cases):
                path = Path(tmp) / f"identity-{index}.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.subTest(payload=payload):
                    caught = self.assert_code(code, lambda path=path:
                        go_profile_description(rules_path=path))
                    if missing_field is not None:
                        self.assertIn(
                            missing_field, caught.details.get("missing", []))
        self.assert_code("DUPLICATE_PROFILE",
                         lambda: register_go_profile(self.registry))
        unregistered = Registry()
        self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_go(
                unregistered, self.snapshot, "svc/main.go", "svc-go"))
        other_revision = make_snapshot(self.description, revision=2)
        self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_go(
                self.registry, other_revision, "svc/main.go", "svc-go"))
        for caps in ("types", [], ["types", "types"], ["bad-name"], [1]):
            with self.subTest(capabilities=caps):
                self.assert_code("INVALID_PROFILE", lambda caps=caps:
                    go_profile_description(capabilities=caps))


class GoToolchainMissingRejectionTests(GoRejectionBase):
    def test_missing_toolchain_paths_degrade_unknown_without_compile(self):
        status = probe_go_toolchain(
            "go1.26.0", go_binary="/nonexistent/p1-go-toolchain")
        self.assertEqual(status.status, "UNKNOWN")
        self.assertFalse(status.available)
        self.assertFalse(status.verified)
        self.assertEqual(status.code, "GO_TOOLCHAIN_MISSING")
        self.assertIsNone(status.binary)
        self.assertIn("no compile or test", status.reason)
        with mock.patch.object(go_adapter.shutil, "which", return_value=None):
            masked = probe_go_toolchain("go1.26.0")
        self.assertEqual(masked.status, "UNKNOWN")
        self.assertEqual(masked.code, "GO_TOOLCHAIN_MISSING")
        self.assertIn("no compile or test", masked.reason)
        empty_path = probe_go_toolchain("go1.26.0", env_path="")
        self.assertEqual(empty_path.status, "UNKNOWN")
        self.assertEqual(empty_path.code, "GO_TOOLCHAIN_MISSING")
        self.assertIn("PATH=<empty>", empty_path.reason)
        with tempfile.TemporaryDirectory() as tmp:
            empty_dir = Path(tmp) / "empty"
            empty_dir.mkdir()
            isolated = probe_go_toolchain(
                "go1.26.0", env_path=str(empty_dir))
            self.assertEqual(isolated.status, "UNKNOWN")
            self.assertEqual(isolated.code, "GO_TOOLCHAIN_MISSING")
            self.assertIn(str(empty_dir), isolated.reason)
        result = verify_go_package(
            GO_PASS_FILES, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(),
            go_binary="/nonexistent/p1-go-toolchain")
        self.assert_never_pass(result)
        self.assertEqual(result.status, "UNKNOWN")
        self.assertEqual(result.code, "GO_TOOLCHAIN_MISSING")
        self.assertEqual(result.command, ())
        self.assertEqual(result.event_count, 0)
        self.assertEqual(result.toolchain.verified, False)

    def test_unreadable_nonzero_timeout_and_unrunnable_probe_degrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            unreadable, _ = make_fake_go(tmp, mode="unreadable")
            status = probe_go_toolchain(
                "go1.26.0", go_binary=str(unreadable))
            self.assertEqual(status.status, "UNKNOWN")
            self.assertEqual(status.code, "GO_TOOLCHAIN_UNREADABLE")
            self.assertFalse(status.verified)
            failed, _ = make_fake_go(tmp, mode="version_fail")
            status = probe_go_toolchain("go1.26.0", go_binary=str(failed))
            self.assertEqual(status.status, "UNKNOWN")
            self.assertEqual(status.code, "GO_TOOLCHAIN_UNRUNNABLE")
            self.assertFalse(status.verified)
            sleepy, _ = make_fake_go(tmp, mode="sleep_version")
            started = probe_go_toolchain(
                "go1.26.0", go_binary=str(sleepy), timeout=0.05)
            self.assertEqual(started.status, "UNKNOWN")
            self.assertEqual(started.code, "GO_TOOLCHAIN_TIMEOUT")
            self.assertTrue(started.available)
            self.assertFalse(started.verified)
            plain = Path(tmp) / "plain-go"
            plain.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
            plain.chmod(0o644)
            denied = probe_go_toolchain(
                "go1.26.0", go_binary=str(plain))
            self.assertEqual(denied.status, "UNKNOWN")
            self.assertEqual(denied.code, "GO_TOOLCHAIN_UNRUNNABLE")
            self.assertFalse(denied.verified)
        with mock.patch.object(go_adapter.subprocess, "run",
                               side_effect=OSError("spawn failed")):
            unrunnable = probe_go_toolchain(
                "go1.26.0", go_binary="/bin/sh")
        self.assertEqual(unrunnable.status, "UNKNOWN")
        self.assertEqual(unrunnable.code, "GO_TOOLCHAIN_UNRUNNABLE")
        self.assertFalse(unrunnable.verified)

    def test_test_execution_timeout_and_unrunnable_degrade_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            sleepy, _ = make_fake_go(tmp, mode="sleep_test")
            result = verify_go_package(
                GO_PASS_FILES, package="fixture", test_name="TestAdd",
                build_facts=go_build_facts(), go_binary=str(sleepy),
                timeout=0.05)
            self.assert_never_pass(result)
            self.assertEqual(result.status, "UNKNOWN")
            self.assertEqual(result.code, "GO_TEST_TIMEOUT")
            self.assertEqual(result.event_count, 0)
            fake, _ = make_fake_go(tmp, mode="pass")
            version_ok = subprocess.CompletedProcess(
                args=["go", "version"], returncode=0,
                stdout="go version go1.26.0 linux/amd64\n", stderr="")
            with mock.patch.object(
                    go_adapter.subprocess, "run",
                    side_effect=[version_ok, OSError("spawn failed")]):
                failed = verify_go_package(
                    GO_PASS_FILES, package="fixture", test_name="TestAdd",
                    build_facts=go_build_facts(), go_binary=str(fake))
            self.assert_never_pass(failed)
            self.assertEqual(failed.status, "UNKNOWN")
            self.assertEqual(failed.code, "GO_TEST_UNRUNNABLE")
            self.assertEqual(failed.event_count, 0)

    def test_invalid_toolchain_arguments_rejected(self):
        for bad in ("", " go1.26.0", 123, None):
            with self.subTest(expected_version=bad):
                self.assert_code("INVALID_FIELD", lambda bad=bad:
                    probe_go_toolchain(bad, go_binary="/bin/sh"))
        for bad in ("", " go", 123):
            with self.subTest(go_binary=bad):
                self.assert_code("INVALID_FIELD", lambda bad=bad:
                    probe_go_toolchain("go1.26.0", go_binary=bad))
        self.assert_code("INVALID_FIELD", lambda:
            probe_go_toolchain("go1.26.0", env_path=123))
        self.assert_code("INVALID_FIELD", lambda: verify_go_package(
            GO_PASS_FILES, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), go_binary=123))
        self.assert_code("INVALID_FIELD", lambda: verify_go_package(
            GO_PASS_FILES, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), env_path=123))


class GoIllegalInputRejectionTests(GoRejectionBase):
    def test_empty_and_invalid_source_inputs_rejected(self):
        for bad_files in ({}, None, [], "x", {"a.go": ""},
                          {"a.go": "  \n\t"}):
            with self.subTest(files=bad_files):
                self.assert_code("INVALID_FIELD", lambda bad_files=bad_files:
                    verify_go_package(
                        bad_files, package="fixture", test_name="TestAdd",
                        build_facts=go_build_facts(),
                        go_binary="/nonexistent/p1-go"))
        for bad_package in ("", " fixture", "fixture ", "bad-name", 123, None):
            with self.subTest(package=bad_package):
                self.assert_code("INVALID_FIELD", lambda bad=bad_package:
                    verify_go_package(
                        GO_PASS_FILES, package=bad, test_name="TestAdd",
                        build_facts=go_build_facts(),
                        go_binary="/nonexistent/p1-go"))
        for bad_test in ("", "Add", "Test Add", "TestAdd ", 123, None):
            with self.subTest(test_name=bad_test):
                self.assert_code("INVALID_FIELD", lambda bad=bad_test:
                    verify_go_package(
                        GO_PASS_FILES, package="fixture", test_name=bad,
                        build_facts=go_build_facts(),
                        go_binary="/nonexistent/p1-go"))

    def test_oversized_and_filename_limits_rejected(self):
        source = GO_PASS_FILES["add_test.go"]
        oversized = source + "x" * (DEFAULT_MAX_SOURCE_BYTES + 1 - len(source))
        self.assertGreater(len(oversized), DEFAULT_MAX_SOURCE_BYTES)
        caught = self.assert_code("INVALID_FIELD", lambda: verify_go_package(
            {"add_test.go": oversized}, package="fixture",
            test_name="TestAdd", build_facts=go_build_facts(),
            go_binary="/nonexistent/p1-go"))
        self.assertEqual(caught.details.get("limit"), DEFAULT_MAX_SOURCE_BYTES)
        self.assert_code("INVALID_FIELD", lambda: verify_go_package(
            {"add_test.go": source}, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), go_binary="/nonexistent/p1-go",
            max_source_bytes=16))
        boundary = "package fixture\n"
        at_limit = verify_go_package(
            {"add_test.go": boundary}, package="fixture",
            test_name="TestAdd", build_facts=go_build_facts(),
            go_binary="/nonexistent/p1-go",
            max_source_bytes=len(boundary))
        self.assertEqual(at_limit.status, "UNKNOWN")
        self.assertEqual(at_limit.code, "GO_TOOLCHAIN_MISSING")
        pair = {"a.go": "package fixture\n", "b.go": "package fixture\n"}
        self.assert_code("INVALID_FIELD", lambda: verify_go_package(
            pair, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), go_binary="/nonexistent/p1-go",
            max_total_source_bytes=20))
        triple = {"a.go": "package fixture\n", "b.go": "package fixture\n",
                  "c.go": "package fixture\n"}
        self.assert_code("INVALID_FIELD", lambda: verify_go_package(
            triple, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), go_binary="/nonexistent/p1-go",
            max_source_files=2))
        many = {f"f{index}.go": "package fixture\n"
                for index in range(DEFAULT_MAX_SOURCE_FILES + 1)}
        self.assert_code("INVALID_FIELD", lambda: verify_go_package(
            many, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), go_binary="/nonexistent/p1-go"))
        prefix = "package fixture\n//"
        sized = prefix + "x" * (DEFAULT_MAX_SOURCE_BYTES - len(prefix))
        self.assertEqual(len(sized), DEFAULT_MAX_SOURCE_BYTES)
        chunks = {f"c{index}.go": sized for index in range(
            DEFAULT_MAX_TOTAL_SOURCE_BYTES // DEFAULT_MAX_SOURCE_BYTES + 1)}
        self.assert_code("INVALID_FIELD", lambda: verify_go_package(
            chunks, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), go_binary="/nonexistent/p1-go"))
        long_name = "a" * (DEFAULT_MAX_FILENAME_BYTES + 1) + ".go"
        caught = self.assert_code("INVALID_FIELD", lambda: verify_go_package(
            {long_name: boundary}, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), go_binary="/nonexistent/p1-go"))
        self.assertEqual(caught.details.get("limit"),
                         DEFAULT_MAX_FILENAME_BYTES)
        for bad_name in ("x.txt", "sub/x.go", "../x.go", "x.go/..",
                         ".hidden.go", "_ignored.go", "..go", "-flag.go",
                         "a\x00.go", "\u00e9.go", ""):
            with self.subTest(filename=bad_name):
                self.assert_code("INVALID_FIELD", lambda bad=bad_name:
                    verify_go_package(
                        {bad: boundary}, package="fixture",
                        test_name="TestAdd", build_facts=go_build_facts(),
                        go_binary="/nonexistent/p1-go"))
        ignored = {".bad.go": "package fixture\nnot go\n",
                   "add_test.go": source}
        self.assert_code("INVALID_FIELD", lambda: verify_go_package(
            ignored, package="fixture", test_name="TestAdd",
            build_facts=go_build_facts(), go_binary="/nonexistent/p1-go"))
        for kwargs in (
            {"max_source_bytes": 0}, {"max_source_bytes": -1},
            {"max_source_bytes": True}, {"max_source_bytes": "10"},
            {"max_total_source_bytes": 0}, {"max_total_source_bytes": False},
            {"max_source_files": 0}, {"max_filename_bytes": 0},
        ):
            with self.subTest(limits=kwargs):
                self.assert_code("INVALID_FIELD", lambda kwargs=kwargs:
                    verify_go_package(
                        GO_PASS_FILES, package="fixture",
                        test_name="TestAdd", build_facts=go_build_facts(),
                        go_binary="/nonexistent/p1-go", **kwargs))

    def test_encoding_anomalies_rejected(self):
        source = GO_PASS_FILES["add_test.go"]
        for bad_content in (source + "\x00", source + "\ud800",
                            b"package fixture\n", None, 123):
            with self.subTest(content=bad_content):
                self.assert_code("INVALID_FIELD", lambda bad=bad_content:
                    verify_go_package(
                        {"add_test.go": bad}, package="fixture",
                        test_name="TestAdd", build_facts=go_build_facts(),
                        go_binary="/nonexistent/p1-go"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, payload in (
                ("empty.json", b""),
                ("bad-utf8.json", b"\xff\xfe\x00"),
                ("surrogate.json", "\ud800".encode("utf-8", "surrogatepass")),
                ("bad-json.json", b"{not json"),
            ):
                path = root / name
                path.write_bytes(payload)
                with self.subTest(rules=name):
                    self.assert_code("INVALID_FIELD", lambda path=path:
                        go_profile_description(rules_path=path))


    def test_rules_structural_and_json_anomalies_rejected(self):
        self.assert_code("MISSING_FIELD", lambda:
            go_profile_description(rules_path="/nonexistent/go-rules.json"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assert_code("INVALID_FIELD", lambda:
                go_profile_description(rules_path=root))
            self.assert_code("INVALID_FIELD", lambda:
                go_profile_description(rules_path=123))
            for name, text in (
                ("duplicate.json",
                 '{"id":"go-1.26","id":"go-1.26","revision":1}'),
                ("nan.json", '{"id":"go-1.26","revision":NaN}'),
                ("inf.json", '{"id":"go-1.26","revision":Infinity}'),
                ("list.json", "[]"),
            ):
                path = root / name
                path.write_text(text, encoding="utf-8")
                with self.subTest(json=name):
                    self.assert_code("INVALID_FIELD", lambda path=path:
                        go_profile_description(rules_path=path))

            def write_rules(name, mutate):
                rules = base_rules()
                mutate(rules)
                path = root / name
                path.write_text(json.dumps(rules), encoding="utf-8")
                return path

            for name, mutate in (
                ("no-types.json", lambda rules: rules.pop("types")),
                ("empty-types.json", lambda rules: rules.update(types={})),
                ("list-types.json", lambda rules: rules.update(types=[])),
                ("bad-entry.json", lambda rules: rules["types"].update(
                    int32=[])),
                ("no-semantics.json", lambda rules: rules.pop("semantics")),
                ("empty-semantics.json", lambda rules: rules.update(
                    semantics={})),
                ("list-semantics.json", lambda rules: rules.update(
                    semantics=[])),
                ("missing-rule.json", lambda rules: rules["semantics"].pop(
                    "GO4_defer_first_error")),
                ("no-toolchain.json", lambda rules: rules.pop("toolchain")),
                ("list-toolchain.json", lambda rules: rules.update(
                    toolchain=[])),
            ):
                path = write_rules(name, mutate)
                expected = {
                    "no-types.json": "GO_TYPE_TABLE_MISSING",
                    "empty-types.json": "GO_TYPE_TABLE_MISSING",
                    "list-types.json": "GO_TYPE_TABLE_MISSING",
                    "bad-entry.json": "INVALID_FIELD",
                    "no-semantics.json": "GO_RULE_TABLE_MISSING",
                    "empty-semantics.json": "GO_RULE_TABLE_MISSING",
                    "list-semantics.json": "GO_RULE_TABLE_MISSING",
                    "missing-rule.json": "GO_RULE_UNKNOWN",
                    "no-toolchain.json": "MISSING_FIELD",
                    "list-toolchain.json": "MISSING_FIELD",
                }[name]
                with self.subTest(rules=name):
                    self.assert_code(expected, lambda path=path:
                        go_profile_description(rules_path=path))

    def test_nonfinite_and_invalid_timeouts_rejected(self):
        bad_timeouts = (0, -1, True, False, "10", None,
                        float("nan"), float("inf"), float("-inf"))
        for bad in bad_timeouts:
            with self.subTest(timeout=bad, call="probe"):
                self.assert_code("INVALID_FIELD", lambda bad=bad:
                    probe_go_toolchain(
                        "go1.26.0", go_binary="/bin/sh", timeout=bad))
            with self.subTest(timeout=bad, call="verify"):
                self.assert_code("INVALID_FIELD", lambda bad=bad:
                    verify_go_package(
                        GO_PASS_FILES, package="fixture",
                        test_name="TestAdd", build_facts=go_build_facts(),
                        go_binary="/nonexistent/p1-go", timeout=bad))


    def test_oversized_deep_and_malformed_rules_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            huge = base_rules()
            huge["blob"] = "x" * DEFAULT_MAX_RULES_BYTES
            huge_path = root / "huge.json"
            huge_path.write_text(json.dumps(huge), encoding="utf-8")
            caught = self.assert_code("INVALID_FIELD", lambda:
                go_profile_description(rules_path=huge_path))
            self.assertEqual(caught.details.get("limit"),
                             DEFAULT_MAX_RULES_BYTES)
            self.assertGreater(caught.details.get("actual", 0),
                               DEFAULT_MAX_RULES_BYTES)
            self.assert_code("INVALID_FIELD", lambda:
                go_profile_description(
                    rules_path=huge_path, max_rules_bytes=64))
            nested = {}
            cursor = nested
            for _ in range(DEFAULT_MAX_RULES_DEPTH + 5):
                nxt = {}
                cursor["nested"] = nxt
                cursor = nxt
            deep = base_rules()
            deep["nested"] = nested
            deep_path = root / "deep.json"
            deep_path.write_text(json.dumps(deep), encoding="utf-8")
            self.assert_code("INVALID_FIELD", lambda:
                go_profile_description(rules_path=deep_path))
            cycle = {}
            cycle["self"] = cycle
            self.assert_code("INVALID_FIELD", lambda:
                describe_go_type("int32", rules={"types": {
                    "int32": {"domain": "int32", "cycle": cycle}}}))
            for name, payload in (
                ("whitespace.json", b" \n\t"),
                ("bom.json", b"\xef\xbb\xbf" + json.dumps(base_rules()).encode()),
                ("nul.json", b'{"id":"go-1.26","revision":1\x00}'),
                ("ninf.json", b'{"id":"go-1.26","revision":-Infinity}'),
                ("number.json", b"1"),
                ("string.json", b'"x"'),
                ("null.json", b"null"),
                ("huge-array.json", b"[" * 65536),
            ):
                path = root / name
                path.write_bytes(payload)
                with self.subTest(rules=name):
                    self.assert_code("INVALID_FIELD", lambda path=path:
                        go_profile_description(rules_path=path))
            for kwargs in ({"max_rules_bytes": 0}, {"max_rules_bytes": True},
                           {"max_rules_depth": 0}, {"max_rules_depth": -1}):
                with self.subTest(limits=kwargs):
                    self.assert_code("INVALID_FIELD", lambda kwargs=kwargs:
                        load_go_rules(**kwargs))


class GoSemanticDifferenceRejectionTests(GoRejectionBase):
    def test_go1_map_lookup_rejections(self):
        zero_value = check_go_map_lookup(
            has_comma_ok=True, uses_zero_value_for_existence=True)
        self.assertEqual(zero_value["status"], "REJECT")
        self.assertEqual(zero_value["code"], "GO1_ZERO_VALUE_EXISTENCE")
        no_comma = check_go_map_lookup(
            has_comma_ok=False, uses_zero_value_for_existence=False)
        self.assertEqual(no_comma["status"], "REJECT")
        self.assertEqual(no_comma["code"], "GO1_COMMA_OK_MISSING")
        missing = check_go_map_lookup(has_comma_ok=True)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["code"], "GO_FACT_MISSING")
        self.assertIn("uses_zero_value_for_existence",
                      missing["missing"])
        self.assertNotEqual(missing["status"], "PASS")

    def test_go2_slice_writeback_rejections(self):
        cases = (
            (dict(preserves_backing_alias=False,
                  capacity_considered=True,
                  returns_length_separately=True),
             "GO2_SLICE_ALIAS_LOST"),
            (dict(preserves_backing_alias=True,
                  capacity_considered=False,
                  returns_length_separately=True),
             "GO2_CAPACITY_UNCHECKED"),
            (dict(preserves_backing_alias=True,
                  capacity_considered=True,
                  returns_length_separately=False),
             "GO2_LENGTH_SHARING_CONFLATED"),
        )
        for kwargs, code in cases:
            with self.subTest(code=code):
                result = check_go_slice_writeback(**kwargs)
                self.assertEqual(result["status"], "REJECT")
                self.assertEqual(result["code"], code)
        partial = check_go_slice_writeback(preserves_backing_alias=True)
        self.assertEqual(partial["status"], "UNKNOWN")
        self.assertEqual(partial["code"], "GO_FACT_MISSING")

    def test_go3_typed_nil_rejections(self):
        collapsed = check_go_typed_nil(
            has_dynamic_type_evidence=True,
            collapses_typed_nil_to_nil_interface=True)
        self.assertEqual(collapsed["status"], "REJECT")
        self.assertEqual(collapsed["code"], "GO3_TYPED_NIL_COLLAPSED")
        unverified = check_go_typed_nil(
            has_dynamic_type_evidence=False,
            collapses_typed_nil_to_nil_interface=False)
        self.assertEqual(unverified["status"], "UNKNOWN")
        self.assertEqual(unverified["code"], "GO3_DYNAMIC_TYPE_UNVERIFIED")
        missing = check_go_typed_nil()
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["code"], "GO_FACT_MISSING")

    def test_go4_defer_and_first_error_rejections(self):
        cases = (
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
        )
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
        invalid = check_go_defer_first_error(
            defer_order="LIFO", args_at_registration=True,
            first_error_prefix=True, close_count=True)
        self.assertEqual(invalid["status"], "UNKNOWN")
        self.assertEqual(invalid["code"], "GO_FACT_INVALID")

    def test_go5_deterministic_order_rejections(self):
        assumed = check_go_deterministic_order(
            requires_deterministic_order=True,
            relies_on_map_iteration=True, explicit_sort=True,
            tested_multiple_insertion_orders=True)
        self.assertEqual(assumed["status"], "REJECT")
        self.assertEqual(assumed["code"], "GO5_MAP_ORDER_ASSUMED")
        no_obligation = check_go_deterministic_order(
            requires_deterministic_order=False,
            relies_on_map_iteration=True, explicit_sort=False,
            tested_multiple_insertion_orders=False)
        self.assertEqual(no_obligation["status"], "REJECT")
        self.assertEqual(no_obligation["code"], "GO5_MAP_ORDER_ASSUMED")
        no_sort = check_go_deterministic_order(
            requires_deterministic_order=True,
            relies_on_map_iteration=False, explicit_sort=False,
            tested_multiple_insertion_orders=True)
        self.assertEqual(no_sort["status"], "REJECT")
        self.assertEqual(no_sort["code"], "GO5_SORT_REQUIRED")
        single = check_go_deterministic_order(
            requires_deterministic_order=True,
            relies_on_map_iteration=False, explicit_sort=True,
            tested_multiple_insertion_orders=False)
        self.assertEqual(single["status"], "UNKNOWN")
        self.assertEqual(single["code"], "GO5_INSERTION_ORDERS_UNVERIFIED")

    def test_go6_build_tags_rejections(self):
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
        self.assertEqual(mismatch["bound"], ["other"])
        self.assertEqual(mismatch["target"], ["taglocked"])
        missing = check_go_build_tags(
            bound_tags=None, target_tags=[], hardcoded_platform_value=False)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["code"], "GO_FACT_MISSING")
        invalid = check_go_build_tags(
            bound_tags="tag", target_tags=[], hardcoded_platform_value=False)
        self.assertEqual(invalid["status"], "UNKNOWN")
        self.assertEqual(invalid["code"], "GO_FACT_INVALID")


    def test_evaluate_go_semantics_reject_and_unknown_precedence(self):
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
        good = evaluate_go_semantics(copy.deepcopy(all_facts))
        self.assertEqual(good["status"], "PASS")
        self.assertEqual(good["code"], "GO_SEMANTICS_OK")
        self.assertEqual(len(good["checked"]), 6)
        self.assertEqual(good["unchecked"], [])

        empty = evaluate_go_semantics({})
        self.assertEqual(empty["status"], "UNKNOWN")
        self.assertEqual(empty["code"], "GO_FACT_MISSING")
        self.assertNotEqual(empty["status"], "PASS")

        unknown_only = copy.deepcopy(all_facts)
        unknown_only["GO3_typed_nil"]["has_dynamic_type_evidence"] = False
        result = evaluate_go_semantics(unknown_only)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["code"], "GO3_DYNAMIC_TYPE_UNVERIFIED")

        mixed = copy.deepcopy(all_facts)
        mixed["GO3_typed_nil"]["has_dynamic_type_evidence"] = False
        mixed["GO5_deterministic_order"]["relies_on_map_iteration"] = True
        result = evaluate_go_semantics(mixed)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["code"], "GO5_MAP_ORDER_ASSUMED")
        self.assertIn("UNKNOWN", [item["status"] for item in result["results"]])

        first_reject = copy.deepcopy(mixed)
        first_reject["GO1_map_lookup"][
            "uses_zero_value_for_existence"] = True
        result = evaluate_go_semantics(first_reject)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["code"], "GO1_ZERO_VALUE_EXISTENCE")

        extra = copy.deepcopy(all_facts)
        extra["GO1_map_lookup"]["extra"] = True
        result = evaluate_go_semantics(extra)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["code"], "GO_FACT_INVALID")

        non_mapping = copy.deepcopy(all_facts)
        non_mapping["GO1_map_lookup"] = []
        result = evaluate_go_semantics(non_mapping)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["code"], "GO_FACT_INVALID")

        subset = evaluate_go_semantics(
            {"GO1_map_lookup": all_facts["GO1_map_lookup"]},
            rules=["GO1_map_lookup"])
        self.assertEqual(subset["status"], "PASS")
        self.assertEqual(len(subset["unchecked"]), 5)

        missing = evaluate_go_semantics(
            {"GO1_map_lookup": all_facts["GO1_map_lookup"]})
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["code"], "GO_FACT_MISSING")
        self.assertIn("GO2_slice_writeback", missing["checked"])
        self.assertEqual(missing["unchecked"], [])

        self.assert_code("INVALID_FIELD", lambda:
            evaluate_go_semantics([], rules=["GO1_map_lookup"]))
        self.assert_code("INVALID_FIELD", lambda:
            evaluate_go_semantics({}, rules=[]))
        self.assert_code("INVALID_FIELD", lambda:
            evaluate_go_semantics({}, rules="GO1_map_lookup"))
        self.assert_code("GO_RULE_UNKNOWN", lambda:
            evaluate_go_semantics({"GO99": {}}, rules=["GO1_map_lookup"]))
        self.assert_code("GO_RULE_UNKNOWN", lambda:
            evaluate_go_semantics({}, rules=["GO99"]))
        self.assert_code("GO_RULE_UNKNOWN", lambda:
            evaluate_go_semantics({"GO99": {}}))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            extra_rule = base_rules()
            extra_rule["semantics"]["GO9_unknown"] = {
                "required_facts": ["x"]}
            path = root / "extra-rule.json"
            path.write_text(json.dumps(extra_rule), encoding="utf-8")
            self.assert_code("GO_RULE_UNKNOWN", lambda:
                evaluate_go_semantics(
                    {"GO9_unknown": {"x": True}}, rules_path=path))
            bad_required = base_rules()
            bad_required["semantics"]["GO1_map_lookup"] = {
                "required_facts": []}
            path = root / "bad-required.json"
            path.write_text(json.dumps(bad_required), encoding="utf-8")
            self.assert_code("INVALID_FIELD", lambda:
                evaluate_go_semantics({}, rules_path=path))


class GoNoOtherLanguageFallbackTests(GoRejectionBase):
    def test_go_rules_and_types_never_fall_back_to_python(self):
        python_rules_path = ROOT / "behavior_proto" / "data" / "python-3.12.json"
        self.assertTrue(python_rules_path.is_file())
        python_rules = json.loads(
            python_rules_path.read_text(encoding="utf-8"))
        self.assert_code("GO_TYPE_TABLE_MISSING", lambda:
            go_profile_description(rules_path=python_rules_path))
        self.assert_code("GO_TYPE_TABLE_MISSING", lambda:
            load_go_rules(rules_path=python_rules_path))
        self.assert_code("GO_TYPE_TABLE_MISSING", lambda:
            describe_go_type("int", rules=python_rules))
        for language in ("Python", "Rust", "Java", "TypeScript"):
            with self.subTest(language=language):
                self.assert_code("PROFILE_MISMATCH", lambda language=language:
                    go_profile_description(language=language))
        self.assert_code("GO_RULE_UNKNOWN", lambda:
            evaluate_go_semantics(
                {"PY_MAP_LOOKUP": {}}, rules=["GO1_map_lookup"]))
        self.assert_code("GO_TYPE_UNKNOWN", lambda:
            describe_go_type("int", rules={
                "types": {"int32": {"domain": "int32"}}}))
        self.assertEqual(describe_go_type("int32")["domain"], "int32")

    def test_select_and_bind_never_return_or_accept_python_selection(self):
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
        empty = Registry()
        self.assert_code(
            "UNREGISTERED_PROFILE",
            lambda: select_go(empty, self.snapshot, "svc/main.go", "svc-go"))
        spoofed = make_snapshot(self.description, language="Python")
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: select_go(both, spoofed, "svc/main.go", "svc-go",
                              requested_language="Python"))
        self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: select_go(both, spoofed, "svc/main.go", "svc-go"))
        py_selection = both.select(mixed, "pkg/a.py", "pkg-py")
        self.assertEqual(py_selection.language, "Python")
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: bind_go_row({"id": "row-1"}, py_selection, mixed))
        self.assert_code(
            "PROFILE_MISMATCH",
            lambda: validate_go_row_binding({"id": "row-1"}, py_selection))
        self.assert_code(
            "INVALID_SELECTION",
            lambda: bind_go_row(
                {"id": "row-1"}, self.selection.to_dict(), self.snapshot))

    def test_go_selected_rows_stay_false_training_and_non_go_never_passes(self):
        bound = bind_go_row(
            {"id": "row-1", "training_eligible": True},
            self.selection, self.snapshot)
        self.assertIs(bound["training_eligible"], False)
        self.assertEqual(bound[GO_EVIDENCE_FIELD]["cgo_enabled"], False)
        self.assertEqual(bound[GO_EVIDENCE_FIELD]["replace_locked"], True)
        self.assertFalse(self.selection.to_dict()["training_eligible"])
        self.assertEqual(self.selection.language, LANGUAGE)
        self.assertEqual(self.selection.language_version, LANGUAGE_VERSION)


class GoBindingRejectionTests(GoRejectionBase):
    def test_select_go_rejects_missing_ambiguous_and_incomplete_targets(self):
        self.assert_code("MISSING_FIELD", lambda:
            select_go(self.registry, self.snapshot, "svc/main.go", None))
        self.assert_code("TARGET_NOT_FOUND", lambda:
            select_go(self.registry, self.snapshot, "svc/main.go",
                      "missing-target"))
        self.assert_code("EVIDENCE_INSUFFICIENT", lambda:
            select_go(self.registry, make_snapshot(self.description, paths=[]),
                      "svc/main.go", "svc-go"))
        self.assert_code("EVIDENCE_INSUFFICIENT", lambda:
            select_go(self.registry,
                      make_snapshot(self.description, evidence_refs=[]),
                      "svc/main.go", "svc-go"))
        no_blob = make_snapshot(self.description)
        del no_blob["blobs"]["svc/main.go"]
        self.assert_code("MISSING_FIELD", lambda:
            select_go(self.registry, no_blob, "svc/main.go", "svc-go"))
        alpha = make_go_target(self.description, build_digest="1" * 64)
        beta = make_go_target(self.description, build_digest="2" * 64)
        ambiguous = make_snapshot(self.description)
        ambiguous["build_targets"] = {"alpha": alpha, "beta": beta}
        self.assert_code("AMBIGUOUS_TARGET", lambda:
            select_go(self.registry, ambiguous, "svc/main.go", None))
        self.assert_code("INVALID_FIELD", lambda:
            build_go_snapshot([]))
        for field in ("repo", "commit", "blobs", "build_targets"):
            broken = make_snapshot(self.description)
            del broken[field]
            with self.subTest(snapshot=field):
                self.assert_code("MISSING_FIELD", lambda broken=broken:
                    build_go_snapshot(broken))
        executable = make_snapshot(self.description)
        executable["build_targets"]["svc-go"]["plugin_path"] = "evil"
        self.assert_code("EXECUTABLE_CONFIG", lambda:
            select_go(self.registry, executable, "svc/main.go", "svc-go"))

    def test_row_and_batch_binding_rejections(self):
        self.assert_code("INVALID_ROW", lambda:
            bind_go_row([], self.selection, self.snapshot))
        self.assert_code("INVALID_SELECTION", lambda:
            bind_go_row({"id": "row-1"}, self.selection.to_dict(),
                        self.snapshot))
        forged = replace(self.selection, profile_id="go-forged")
        self.assert_code("INVALID_SELECTION", lambda:
            bind_go_row({"id": "row-1"}, forged, self.snapshot))
        wrong_language = replace(self.selection, language="Python")
        self.assert_code("PROFILE_MISMATCH", lambda:
            bind_go_row({"id": "row-1"}, wrong_language, self.snapshot))
        orphan = make_snapshot(self.description)
        orphan["build_targets"] = {
            "other-target": make_go_target(self.description)}
        self.assert_code("TARGET_NOT_FOUND", lambda:
            bind_go_row({"id": "row-1"}, self.selection, orphan))
        broken_snapshot = make_snapshot(self.description)
        del broken_snapshot["commit"]
        self.assert_code("MISSING_FIELD", lambda:
            bind_go_row({"id": "row-1"}, self.selection, broken_snapshot))

        bound = bind_go_row({"id": "row-1"}, self.selection, self.snapshot)
        conflicting = copy.deepcopy(bound)
        conflicting[GO_EVIDENCE_FIELD]["goos"] = "windows"
        caught = self.assert_code("BINDING_CONFLICT", lambda:
            bind_go_row(conflicting, self.selection, self.snapshot))
        self.assertEqual(caught.details.get("cause"), "GO_BINDING_MISMATCH")
        missing_evidence = copy.deepcopy(bound)
        del missing_evidence[GO_EVIDENCE_FIELD]
        self.assert_code("MISSING_BINDING", lambda:
            validate_go_row_binding(
                missing_evidence, self.selection, self.snapshot))
        bad_flag = copy.deepcopy(bound)
        bad_flag["training_eligible"] = True
        self.assert_code("BINDING_MISMATCH", lambda:
            validate_go_row_binding(bad_flag, self.selection, self.snapshot))
        for field in GO_EVIDENCE_FIELDS:
            tampered = copy.deepcopy(bound)
            tampered[GO_EVIDENCE_FIELD][field] = "0" * 64
            with self.subTest(tampered=field):
                caught = self.assert_code("GO_BINDING_MISMATCH", lambda
                    tampered=tampered: validate_go_row_binding(
                        tampered, self.selection, self.snapshot))
                self.assertEqual(caught.details.get("field"), field)
        extra = copy.deepcopy(bound)
        extra[GO_EVIDENCE_FIELD]["extra"] = "x"
        self.assert_code("GO_BINDING_MISMATCH", lambda:
            validate_go_row_binding(extra, self.selection, self.snapshot))
        self.assert_code("INVALID_BATCH", lambda:
            validate_go_batch([], self.selection, self.snapshot))
        self.assert_code("INVALID_BATCH", lambda:
            validate_go_batch(
                [bound], [self.selection, self.selection], self.snapshot))
        self.assert_code("INVALID_SELECTION", lambda:
            validate_go_batch(
                [bound], [self.selection.to_dict()], self.snapshot))
        other_snapshot = make_snapshot(
            self.description, build_digest="2" * 64)
        other_selection = select_go(
            self.registry, other_snapshot, "svc/main.go", "svc-go")
        other_bound = bind_go_row(
            {"id": "row-2"}, other_selection, other_snapshot)
        self.assert_code("BATCH_MISMATCH", lambda:
            validate_go_batch(
                [bound, other_bound],
                [self.selection, other_selection], self.snapshot))
        same = [bind_go_row({"id": f"r{index}"}, self.selection,
                            self.snapshot) for index in range(2)]
        same[1][GO_EVIDENCE_FIELD]["build_tags"] = ["other"]
        caught = self.assert_code("GO_BINDING_MISMATCH", lambda:
            validate_go_batch(same, self.selection, self.snapshot))
        self.assertEqual(caught.details.get("row_index"), 1)


if __name__ == "__main__":
    unittest.main()
