"""Offline deterministic tests for the P1 TypeScript adapter and row binding.

These tests never touch the network, model/teacher APIs, ``.env``, secrets, or
``reports/data_factory/runs/``. Every bound row asserts
``training_eligible=False`` and no frozen BIR/BCS/lw wire format is changed.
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
from pathlib import Path
from unittest import mock

from data_factory.language_adapters.python import (
    python_profile_description,
    register_python_profile,
    select_python,
)
from data_factory.language_adapters.typescript import (
    ADAPTER_ID,
    CAPABILITIES,
    DEFAULT_RULES,
    LANGUAGE,
    LANGUAGE_VERSION,
    MAX_SAFE_INTEGER,
    bind_typescript_row,
    build_typescript_snapshot,
    check_discriminated_union_evidence,
    check_module_run_evidence,
    check_no_any_or_assertion_masking,
    check_presence_nullish_evidence,
    check_readonly_alias_evidence,
    check_safe_integer_evidence,
    check_tsconfig_evidence,
    check_toolchain_label,
    evaluate_typescript_semantics,
    load_typescript_rules,
    probe_typescript_toolchain,
    register_typescript_profile,
    resolve_typescript_type,
    run_typescript_validation,
    select_typescript,
    typescript_profile_description,
    validate_typescript_batch,
    validate_typescript_row_binding,
    validate_typescript_type_table,
)
from data_factory.profile_binding import BINDING_FIELD, BINDING_FIELDS
from data_factory.profile_registry import (
    ProfileRegistryError,
    Registry,
)

ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN = "TypeScript 5.8.3 / Node 22.14.0"
VALID_TYPES = {
    "Num": {"domain": "typescript-5.8:r1:number", "match": "exact", "nullable": False},
    "JSONValue": {"domain": "typescript-5.8:r1:json", "match": "dynamic", "nullable": False},
}
TS_TSCONFIG = {
    "compilerOptions": {
        "target": "ES2022",
        "module": "NodeNext",
        "moduleResolution": "NodeNext",
        "lib": ["ES2022"],
        "strict": True,
        "exactOptionalPropertyTypes": True,
        "noUncheckedIndexedAccess": True,
        "rootDir": "src",
        "outDir": "dist",
        "skipLibCheck": True,
    },
    "include": ["src/**/*.ts"],
}
TS_SOURCE = (
    "export interface Box { readonly value: number }\n"
    "export function addBox(a: Box, b: Box): number {\n"
    "  return a.value + b.value;\n"
    "}\n"
    "export function safeAdd(a: number, b: number): number | null {\n"
    "  const sum = a + b;\n"
    "  return Number.isSafeInteger(sum) ? sum : null;\n"
    "}\n"
)
TS_TEST_JS = (
    'import test from "node:test";\n'
    'import assert from "node:assert/strict";\n'
    'import { addBox, safeAdd } from "../dist/math.js";\n'
    'test("real compile and test", () => {\n'
    '  assert.equal(addBox({ value: 2 }, { value: 3 }), 5);\n'
    '  assert.equal(safeAdd(Number.MAX_SAFE_INTEGER, 1), null);\n'
    '  assert.equal(safeAdd(Number.MAX_SAFE_INTEGER, 0), Number.MAX_SAFE_INTEGER);\n'
    '});\n'
    'test("probed node major is 22", () => {\n'
    '  assert.match(process.versions.node, /^22\\./);\n'
    '});\n'
)


def make_snapshot(description, *, types=VALID_TYPES, build_digest="1" * 64,
                  toolchain_version=TOOLCHAIN, extra_target=None):
    target = {
        "paths": ["web/a.ts"],
        "profile_id": description.profile_id,
        "revision": description.revision,
        "language": description.language,
        "language_version": description.language_version,
        "toolchain_version": toolchain_version,
        "dependency_digest": "d" * 64,
        "build_digest": build_digest,
        "rules_digest": description.rules_digest,
        "scope_ref": "scope:web-test",
        "build_ref": "manifest:web-test",
        "evidence_refs": ["manifest:web-test", "lock:web-test"],
    }
    if types is not None:
        target["types"] = copy.deepcopy(types)
    if extra_target:
        target.update(extra_target)
    return {
        "repo": "repo:fixture",
        "commit": "c" * 40,
        "blobs": {"web/a.ts": "e" * 64},
        "build_targets": {"web-test": target},
    }


def valid_semantics():
    return {
        "tsconfig": {
            "strict_null_checks": True,
            "exact_optional_property_types": False,
            "no_unchecked_indexed_access": True,
            "jsx": False,
            "module": "NodeNext",
            "module_resolution": "NodeNext",
            "inheritance": ["tsconfig.base.json", "tsconfig.json"],
            "package_lock": "package-lock.json#sha256:" + "a" * 64,
            "lib": ["ES2022"],
            "runtime_loaders": [],
            "path_aliases": {"@core/*": "src/core/*"},
        },
        "presence_nullish": {
            "four_states": {
                "missing_key": "missing",
                "own_undefined": "undefined",
                "null": "null",
                "zero": "zero",
            },
            "operator": "explicit_presence",
            "default_rule": {
                "operator": "??",
                "default": 9,
                "observed": {"zero": 0, "null": 9, "undefined": 9},
            },
        },
        "safe_integer": {
            "policy": "checked",
            "max_safe_integer": MAX_SAFE_INTEGER,
            "guards": ["Number.isSafeInteger", "MAX_SAFE_INTEGER"],
            "boundary": {"input": MAX_SAFE_INTEGER, "result": MAX_SAFE_INTEGER},
            "overflow": {"input": MAX_SAFE_INTEGER + 1, "result": "rejected"},
            "return_type_changed": False,
        },
        "readonly_alias": {
            "readonly_declared": True,
            "type_assertion": False,
            "effect_test": {
                "original_before": [2, 1],
                "original_after": [2, 1],
                "second_alias_before": [2, 1],
                "second_alias_after": [2, 1],
                "result_is_new_object": True,
                "result": [1, 2],
                "sort_mode": "fresh",
            },
        },
        "discriminated_union": {
            "discriminant": "ok",
            "branch_selector": "ok",
            "cases": [
                {"value": True, "code": 0, "selected_label": "success"},
                {"value": False, "code": 0, "selected_label": "failure"},
                {"value": False, "code": 7, "selected_label": "failure"},
            ],
        },
        "typing": {
            "any_used": False,
            "key_facts_typed_without_any": True,
            "assertions": [{"site": "input", "masks_key_fact": False}],
        },
        "module_run": {
            "module_mode": "ESM",
            "path_aliases": {"@core/*": "src/core/*"},
            "configured_target": "dist/core/index.js",
            "runtime_target": "dist/core/index.js",
            "run_command": ["node", "--test", "dist/core/index.test.js"],
        },
    }


class TypeScriptTestBase(unittest.TestCase):
    def setUp(self):
        self.description = typescript_profile_description()
        self.registry = Registry()
        register_typescript_profile(self.registry)
        self.snapshot = make_snapshot(self.description)
        self.selection = select_typescript(
            self.registry, self.snapshot, "web/a.ts", "web-test")

    def assert_code(self, code, fn):
        with self.assertRaises(ProfileRegistryError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception.message, str)
        self.assertIsInstance(caught.exception.details, dict)
        return caught.exception


class TypeScriptProfileRegistrationTests(TypeScriptTestBase):
    def test_default_rules_and_explicit_file_digest(self):
        self.assertEqual(self.description.profile_id, DEFAULT_RULES["id"])
        self.assertEqual(self.description.revision, DEFAULT_RULES["revision"])
        self.assertEqual(self.description.adapter, ADAPTER_ID)
        self.assertEqual(self.description.language, LANGUAGE)
        self.assertEqual(self.description.language_version, LANGUAGE_VERSION)
        self.assertEqual(self.description.capabilities, CAPABILITIES)
        self.assertEqual(load_typescript_rules(), DEFAULT_RULES)
        payload = json.dumps(DEFAULT_RULES, indent=2, sort_keys=True).encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ts-rules.json"
            path.write_bytes(payload)
            derived = typescript_profile_description(rules_path=path)
            self.assertEqual(derived.rules_digest, hashlib.sha256(payload).hexdigest())
            self.assertNotEqual(derived.rules_digest, self.description.rules_digest)
        self.assertRegex(self.description.rules_digest, r"^[0-9a-f]{64}$")

    def test_invalid_rules_identity_and_json_rejected(self):
        cases = [
            ({"revision": 1}, "MISSING_FIELD"),
            ({"id": "typescript-5.8"}, "MISSING_FIELD"),
            ({"id": "", "revision": 1}, "MISSING_FIELD"),
            ({"id": "typescript-5.8", "revision": 0}, "INVALID_REVISION"),
            ({"id": "typescript-5.8", "revision": True}, "INVALID_REVISION"),
            ({"id": " typescript-5.8", "revision": 1}, "INVALID_FIELD"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for index, (payload, code) in enumerate(cases):
                path = Path(tmp) / f"case-{index}.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.subTest(index=index):
                    self.assert_code(code, lambda path=path: typescript_profile_description(rules_path=path))
            invalid = Path(tmp) / "invalid.json"
            invalid.write_text("{not json", encoding="utf-8")
            self.assert_code("INVALID_FIELD", lambda: typescript_profile_description(rules_path=invalid))
            duplicate = Path(tmp) / "duplicate.json"
            duplicate.write_text('{"id":"typescript-5.8","id":"typescript-5.8","revision":1}', encoding="utf-8")
            self.assert_code("INVALID_FIELD", lambda: typescript_profile_description(rules_path=duplicate))
            self.assert_code("MISSING_FIELD", lambda: typescript_profile_description(
                rules_path=Path(tmp) / "missing.json"))
        self.assert_code("INVALID_PROFILE", lambda: typescript_profile_description(capabilities=()))
        self.assert_code("INVALID_PROFILE", lambda: typescript_profile_description(capabilities="types"))


class TypeScriptSelectionAndTableTests(TypeScriptTestBase):
    def test_explicit_registration_and_extension_never_decides(self):
        fresh = Registry()
        self.assert_code("UNREGISTERED_PROFILE", lambda: select_typescript(
            fresh, self.snapshot, "web/a.ts", "web-test"))
        register_typescript_profile(fresh)
        self.assert_code("DUPLICATE_PROFILE", lambda: register_typescript_profile(fresh))
        selected = select_typescript(fresh, self.snapshot, "web/a.ts", "web-test")
        self.assertEqual(selected.language, LANGUAGE)
        self.assertEqual(selected.language_version, "5.8")
        self.assertEqual(selected.toolchain_version, TOOLCHAIN)
        self.assertIs(selected.to_dict()["training_eligible"], False)
        self.assert_code("LANGUAGE_CONFLICT", lambda: select_typescript(
            fresh, self.snapshot, "web/a.ts", "web-test", "Python"))
        self.assert_code("MISSING_FIELD", lambda: select_typescript(
            fresh, self.snapshot, "web/a.ts", None))
        self.assert_code("TARGET_NOT_FOUND", lambda: select_typescript(
            fresh, self.snapshot, "web/a.ts", "missing"))

    def test_snapshot_guard_missing_fields_and_executable_config(self):
        for field in ("repo", "commit", "blobs", "build_targets"):
            broken = make_snapshot(self.description)
            del broken[field]
            with self.subTest(field=field):
                details = self.assert_code("MISSING_FIELD", lambda b=broken: select_typescript(
                    self.registry, b, "web/a.ts", "web-test")).details
                self.assertIn(field, details.get("missing", []))
        source = make_snapshot(self.description)
        before = copy.deepcopy(source)
        built = build_typescript_snapshot(source)
        self.assertEqual(source, before)
        self.assertEqual(set(built), {"repo", "commit", "blobs", "build_targets"})
        self.assertIsNot(built, source)
        with_plugin = make_snapshot(self.description, extra_target={"plugin_path": "x.mjs"})
        self.assert_code("EXECUTABLE_CONFIG", lambda: select_typescript(
            self.registry, with_plugin, "web/a.ts", "web-test"))

    def test_toolchain_label_mismatch_rejected_at_selection(self):
        for label in ("TypeScript 4.9.5 / Node 22.14.0",
                      "TypeScript 5.8.3 / Node 20.20.2",
                      "tsc unknown"):
            with self.subTest(label=label):
                snapshot = make_snapshot(self.description, toolchain_version=label)
                caught = self.assert_code("TOOLCHAIN_UNSUPPORTED", lambda s=snapshot: select_typescript(
                    self.registry, s, "web/a.ts", "web-test"))
                self.assertEqual(caught.details.get("toolchain_version"), label)
                self.assertTrue(caught.details.get("reasons"))
        self.assertEqual(check_toolchain_label(TOOLCHAIN)["status"], "OK")

    def test_missing_or_empty_type_table_rejected(self):
        for types in (None, {}):
            snapshot = make_snapshot(self.description, types=types)
            with self.subTest(types=types):
                self.assert_code("MISSING_TYPE_TABLE", lambda s=snapshot: select_typescript(
                    self.registry, s, "web/a.ts", "web-test"))
        self.assert_code("INVALID_TYPE_TABLE", lambda: validate_typescript_type_table([]))

    def test_unmapped_ref_never_falls_back_to_python(self):
        for ref in ("int", "ty_int", "Missing"):
            with self.subTest(ref=ref):
                self.assert_code("TYPE_UNMAPPED", lambda r=ref: resolve_typescript_type(
                    r, VALID_TYPES))
        self.assert_code("CROSS_LANGUAGE_FALLBACK", lambda: validate_typescript_type_table(
            VALID_TYPES, language="Python"))

    def test_python_domain_builtin_and_bare_hash_rejected(self):
        py_domain = {"Num": {"domain": "python-3.12:r3:int", "match": "exact"}}
        self.assert_code("CROSS_LANGUAGE_FALLBACK", lambda: validate_typescript_type_table(py_domain))
        builtin = {"Num": {"domain": "typescript-5.8:r1:number", "match": "exact", "builtin": "int"}}
        self.assert_code("CROSS_LANGUAGE_FALLBACK", lambda: validate_typescript_type_table(builtin))
        bare = {"Num": "a" * 64}
        self.assert_code("INVALID_TYPE_TABLE", lambda: validate_typescript_type_table(bare))
        hash_semantics = {"Num": {"domain": "typescript-5.8:r1:number",
                                  "match": "exact", "value": "a" * 64}}
        self.assert_code("INVALID_TYPE_TABLE",
                         lambda: validate_typescript_type_table(hash_semantics))

    def test_dynamic_nullable_false_not_inferred_non_null(self):
        table = validate_typescript_type_table(VALID_TYPES)
        entry = table["JSONValue"]
        self.assertEqual(entry["match"], "dynamic")
        self.assertIs(entry["nullable"], False)
        self.assertIs(entry["non_null_inferred"], False)
        self.assertEqual(resolve_typescript_type("JSONValue", VALID_TYPES)["domain"],
                         "typescript-5.8:r1:json")


class TypeScriptSemanticCheckTests(TypeScriptTestBase):
    def test_tsconfig_checks(self):
        evidence = valid_semantics()["tsconfig"]
        result = check_tsconfig_evidence(evidence)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["compiler_options"]["strictNullChecks"], True)
        self.assertEqual(result["compiler_options"]["noUncheckedIndexedAccess"], True)
        self.assertIs(result["training_eligible"], False)

        mutations = [
            ({"strict_null_checks": False}, "TS_CONFIG_UNSUPPORTED"),
            ({"jsx": "react-jsx"}, "TS_CONFIG_UNSUPPORTED"),
            ({"module": "unknown"}, "TS_MODULE_UNKNOWN"),
            ({"lib": ["ES2022", "DOM"]}, "TS_DOM_RUNTIME_DEPENDENCY"),
            ({"runtime_loaders": ["tsx/esm"]}, "TS_LOADER_DEPENDENCY"),
            ({"path_aliases": {"@core/*": "unresolved"}}, "UNRESOLVED_PATH_ALIAS"),
        ]
        for patch, code in mutations:
            bad = dict(evidence, **patch)
            with self.subTest(code=code, patch=patch):
                self.assert_code(code, lambda b=bad: check_tsconfig_evidence(b))
        missing = dict(evidence)
        del missing["exact_optional_property_types"]
        self.assert_code("MISSING_FIELD", lambda: check_tsconfig_evidence(missing))

    def test_presence_four_states_and_nullish_default(self):
        evidence = valid_semantics()["presence_nullish"]
        self.assertEqual(check_presence_nullish_evidence(evidence)["status"], "PASS")

        collapsed = copy.deepcopy(evidence)
        collapsed["four_states"]["own_undefined"] = "null"
        self.assert_code("TS_NULLISH_COLLAPSE", lambda: check_presence_nullish_evidence(collapsed))

        loose = copy.deepcopy(evidence)
        loose["operator"] = "=="
        self.assert_code("TS_NULLISH_COLLAPSE", lambda: check_presence_nullish_evidence(loose))

        logical_or = copy.deepcopy(evidence)
        logical_or["default_rule"]["operator"] = "||"
        self.assert_code("TS_ZERO_COLLAPSED", lambda: check_presence_nullish_evidence(logical_or))

        zero_collapsed = copy.deepcopy(evidence)
        zero_collapsed["default_rule"]["observed"]["zero"] = 9
        self.assert_code("TS_DEFAULT_RULE_VIOLATION",
                         lambda: check_presence_nullish_evidence(zero_collapsed))

    def test_safe_integer_policy(self):
        evidence = valid_semantics()["safe_integer"]
        self.assertEqual(check_safe_integer_evidence(evidence)["status"], "PASS")

        finite_only = copy.deepcopy(evidence)
        finite_only["guards"] = ["Number.isFinite"]
        self.assert_code("TS_SAFE_INTEGER_UNCHECKED",
                         lambda: check_safe_integer_evidence(finite_only))

        accepted = copy.deepcopy(evidence)
        accepted["overflow"]["result"] = MAX_SAFE_INTEGER + 1
        self.assert_code("TS_SAFE_INTEGER_OVERFLOW_ACCEPTED",
                         lambda: check_safe_integer_evidence(accepted))

        bigint = copy.deepcopy(evidence)
        bigint["policy"] = "bigint"
        self.assert_code("TS_BIGINT_RETURN_SWAP", lambda: check_safe_integer_evidence(bigint))

        swapped = copy.deepcopy(evidence)
        swapped["return_type_changed"] = True
        self.assert_code("TS_BIGINT_RETURN_SWAP", lambda: check_safe_integer_evidence(swapped))

    def test_readonly_alias_effect(self):
        evidence = valid_semantics()["readonly_alias"]
        self.assertEqual(check_readonly_alias_evidence(evidence)["status"], "PASS")

        in_place = copy.deepcopy(evidence)
        in_place["effect_test"]["sort_mode"] = "in_place_sort"
        self.assert_code("TS_INPLACE_MUTATION", lambda: check_readonly_alias_evidence(in_place))

        mutated = copy.deepcopy(evidence)
        mutated["effect_test"]["second_alias_after"] = [1, 2]
        self.assert_code("TS_ALIAS_MUTATED", lambda: check_readonly_alias_evidence(mutated))

        no_effect = copy.deepcopy(evidence)
        no_effect["effect_test"] = "readonly-declared"
        self.assert_code("TS_READONLY_EFFECT_MISSING",
                         lambda: check_readonly_alias_evidence(no_effect))

        assertion = copy.deepcopy(evidence)
        assertion["type_assertion"] = {"site": "sort", "masks_key_fact": True}
        self.assert_code("TS_ASSERTION_MASK", lambda: check_readonly_alias_evidence(assertion))

    def test_discriminated_union_zero_code(self):
        evidence = valid_semantics()["discriminated_union"]
        self.assertEqual(check_discriminated_union_evidence(evidence)["status"], "PASS")

        truthy = copy.deepcopy(evidence)
        truthy["branch_selector"] = "code"
        self.assert_code("TS_TRUTHINESS_BRANCH",
                         lambda: check_discriminated_union_evidence(truthy))

        wrong_branch = copy.deepcopy(evidence)
        wrong_branch["cases"][1]["selected_label"] = "success"
        self.assert_code("TS_TRUTHINESS_BRANCH",
                         lambda: check_discriminated_union_evidence(wrong_branch))

        no_zero = copy.deepcopy(evidence)
        no_zero["cases"] = no_zero["cases"][:1]
        self.assert_code("TS_BRANCH_COVERAGE_MISSING",
                         lambda: check_discriminated_union_evidence(no_zero))

    def test_any_and_assertion_masking(self):
        evidence = valid_semantics()["typing"]
        self.assertEqual(check_no_any_or_assertion_masking(evidence)["status"], "PASS")

        any_bypass = copy.deepcopy(evidence)
        any_bypass["any_used"] = True
        any_bypass["key_facts_typed_without_any"] = False
        self.assert_code("TS_ANY_BYPASS",
                         lambda: check_no_any_or_assertion_masking(any_bypass))

        masked = copy.deepcopy(evidence)
        masked["assertions"] = [{"site": "input", "masks_key_fact": True}]
        self.assert_code("TS_ASSERTION_MASK",
                         lambda: check_no_any_or_assertion_masking(masked))

    def test_module_run_resolution_and_node_missing(self):
        evidence = valid_semantics()["module_run"]
        self.assertEqual(check_module_run_evidence(evidence)["status"], "PASS")

        unknown_mode = copy.deepcopy(evidence)
        unknown_mode["module_mode"] = "unknown"
        self.assert_code("TS_MODULE_UNKNOWN",
                         lambda: check_module_run_evidence(unknown_mode))

        alias = copy.deepcopy(evidence)
        alias["path_aliases"]["@core/*"] = "unresolved"
        self.assert_code("UNRESOLVED_PATH_ALIAS",
                         lambda: check_module_run_evidence(alias))

        mismatch = copy.deepcopy(evidence)
        mismatch["runtime_target"] = "dist/other/index.js"
        self.assert_code("TS_MODULE_TARGET_MISMATCH",
                         lambda: check_module_run_evidence(mismatch))

        node_missing = copy.deepcopy(evidence)
        node_missing["node_missing"] = True
        result = check_module_run_evidence(node_missing)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason"], "INFRA_FAILURE")
        degraded = check_module_run_evidence(evidence, toolchain={"status": "UNKNOWN",
                                                                  "reasons": [{"reason": "TOOLCHAIN_MISSING"}]})
        self.assertEqual(degraded["status"], "UNKNOWN")

    def test_evaluate_semantics_never_guesses(self):
        semantics = valid_semantics()
        self.assertEqual(evaluate_typescript_semantics(semantics)["status"], "PASS")
        partial = copy.deepcopy(semantics)
        del partial["safe_integer"]
        result = evaluate_typescript_semantics(partial)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["checks"]["safe_integer"]["reason"], "EVIDENCE_MISSING")
        broken = copy.deepcopy(semantics)
        broken["presence_nullish"]["operator"] = "=="
        self.assertEqual(evaluate_typescript_semantics(broken)["status"], "FAIL")
        result = evaluate_typescript_semantics(
            semantics, toolchain={"status": "UNKNOWN", "reasons": []})
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["checks"]["module_run"]["status"], "UNKNOWN")


class TypeScriptToolchainTests(TypeScriptTestBase):
    def _write_fake_tool(self, path, output):
        path.write_text(
            f"#!{sys.executable}\nprint({output!r})\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def _write_ts_project(self, root, *, broken=False):
        (root / "src").mkdir(parents=True, exist_ok=True)
        (root / "test").mkdir(parents=True, exist_ok=True)
        (root / "tsconfig.json").write_text(
            json.dumps(TS_TSCONFIG), encoding="utf-8")
        (root / "package.json").write_text(
            json.dumps({"type": "module"}), encoding="utf-8")
        source = TS_SOURCE
        if broken:
            source += 'export const bad: number = "not a number";\n'
        (root / "src" / "math.ts").write_text(source, encoding="utf-8")
        (root / "test" / "math.test.js").write_text(TS_TEST_JS, encoding="utf-8")
        return root / "tsconfig.json"

    def test_probe_available_with_injected_runner(self):
        calls = []

        def runner(argv, cwd=None, timeout=None):
            calls.append(list(argv))
            if argv[1] == "--version" and argv[0] == "node":
                return {"returncode": 0, "stdout": "v22.14.0\n", "stderr": ""}
            return {"returncode": 0, "stdout": "Version 5.8.3\n", "stderr": ""}

        result = probe_typescript_toolchain(node_path="node", tsc_path="tsc", runner=runner)
        self.assertEqual(result["status"], "AVAILABLE")
        self.assertIs(result["degraded"], False)
        self.assertEqual(result["toolchain_version"], "TypeScript 5.8.3 / Node 22.14.0")
        self.assertIs(result["training_eligible"], False)
        self.assertEqual(len(calls), 2)

    def test_probe_missing_and_mismatched_degrade_to_unknown(self):
        missing = probe_typescript_toolchain(node_path=None, tsc_path="/no/such/tsc")
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertTrue(missing["degraded"])
        self.assertEqual(missing["tools"]["typescript"]["binary"], "/no/such/tsc")
        self.assertEqual(missing["tools"]["typescript"]["reason"], "TOOLCHAIN_MISSING")
        self.assertIsNone(missing["toolchain_version"])
        self.assertIn("typescript", {item["tool"] for item in missing["reasons"]})

        def old_node(argv, cwd=None, timeout=None):
            if argv[0] == "node":
                return {"returncode": 0, "stdout": "v20.20.2\n", "stderr": ""}
            return {"returncode": 0, "stdout": "Version 5.8.3\n", "stderr": ""}

        mismatch = probe_typescript_toolchain(node_path="node", tsc_path="tsc", runner=old_node)
        self.assertEqual(mismatch["status"], "UNKNOWN")
        reasons = {item["tool"]: item["reason"] for item in mismatch["reasons"]}
        self.assertEqual(reasons.get("node"), "TOOLCHAIN_VERSION_MISMATCH")
        self.assertIsNone(mismatch["toolchain_version"])

        def old_tsc(argv, cwd=None, timeout=None):
            if argv[0] == "node":
                return {"returncode": 0, "stdout": "v22.14.0\n", "stderr": ""}
            return {"returncode": 0, "stdout": "Version 4.9.5\n", "stderr": ""}

        tsc_mismatch = probe_typescript_toolchain(
            node_path="node", tsc_path="tsc", runner=old_tsc)
        self.assertEqual(tsc_mismatch["status"], "UNKNOWN")
        reasons = {item["tool"]: item["reason"] for item in tsc_mismatch["reasons"]}
        self.assertEqual(reasons.get("typescript"), "TOOLCHAIN_VERSION_MISMATCH")
        self.assertEqual(tsc_mismatch["tools"]["typescript"]["actual"], "4.9.5")

        def failing(argv, cwd=None, timeout=None):
            return {"returncode": 1, "stdout": "", "stderr": "boom"}

        failed = probe_typescript_toolchain(node_path="node", tsc_path="tsc", runner=failing)
        self.assertEqual(failed["status"], "UNKNOWN")
        self.assertTrue(all(item["status"] == "UNKNOWN" for item in failed["tools"].values()))

    def test_validation_degrades_unknown_without_running_when_probe_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "tsconfig.json"
            config.write_text("{}", encoding="utf-8")
            calls = []
            probe = {"status": "UNKNOWN", "reasons": [{"tool": "typescript",
                                                       "reason": "TOOLCHAIN_MISSING"}]}
            result = run_typescript_validation(
                project_root=root, tsconfig_path=config,
                test_command=["node", "--test", "dist/a.test.js"],
                out_dir=root / "dist", probe=probe,
                runner=lambda argv, **kw: calls.append(argv),
            )
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["reason"], "INFRA_FAILURE")
            self.assertEqual(result["compile"]["status"], "UNKNOWN")
            self.assertEqual(result["emit"]["status"], "UNKNOWN")
            self.assertEqual(result["test"]["status"], "UNKNOWN")
            self.assertEqual(calls, [])
            self.assertIs(result["training_eligible"], False)
            self.assertIs(result["formal_export"], False)

    def _available_probe(self):
        return {"status": "AVAILABLE", "degraded": False,
                "tools": {"node": {"binary": "node", "status": "OK", "version": "22.14.0"},
                          "typescript": {"binary": "tsc", "status": "OK", "version": "5.8.3"}},
                "reasons": []}

    def test_validation_real_commands_drive_pass_or_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "tsconfig.json"
            config.write_text("{}", encoding="utf-8")
            seen = []

            def ok_runner(argv, cwd=None, timeout=None):
                seen.append(list(argv))
                return {"returncode": 0, "stdout": "", "stderr": ""}

            result = run_typescript_validation(
                project_root=root, tsconfig_path=config,
                test_command=["node", "--test", "dist/a.test.js"],
                out_dir=root / "dist", probe=self._available_probe(), runner=ok_runner)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(len(seen), 3)
            self.assertEqual(seen[0][1:3], ["--noEmit", "-p"])
            self.assertIn("--outDir", seen[1])
            self.assertEqual(seen[2], ["node", "--test", "dist/a.test.js"])

            def compile_fail(argv, cwd=None, timeout=None):
                if "--noEmit" in argv:
                    return {"returncode": 2, "stdout": "", "stderr": "type error"}
                return {"returncode": 0, "stdout": "", "stderr": ""}

            failed = run_typescript_validation(
                project_root=root, tsconfig_path=config,
                test_command=["node", "--test", "dist/a.test.js"],
                out_dir=root / "dist", probe=self._available_probe(), runner=compile_fail)
            self.assertEqual(failed["status"], "FAIL")
            self.assertEqual(failed["compile"]["status"], "FAIL")
            self.assertEqual(failed["test"]["status"], "NOT_RUN")

            def emit_fail(argv, cwd=None, timeout=None):
                if "--outDir" in argv:
                    return {"returncode": 1, "stdout": "", "stderr": "emit error"}
                return {"returncode": 0, "stdout": "", "stderr": ""}

            emit_failed = run_typescript_validation(
                project_root=root, tsconfig_path=config,
                test_command=["node", "--test", "dist/a.test.js"],
                out_dir=root / "dist", probe=self._available_probe(), runner=emit_fail)
            self.assertEqual(emit_failed["status"], "FAIL")
            self.assertEqual(emit_failed["emit"]["status"], "FAIL")
            self.assertEqual(emit_failed["test"]["status"], "NOT_RUN")

            def test_fail(argv, cwd=None, timeout=None):
                if argv[0] == "node":
                    return {"returncode": 1, "stdout": "", "stderr": "assertion"}
                return {"returncode": 0, "stdout": "", "stderr": ""}

            test_failed = run_typescript_validation(
                project_root=root, tsconfig_path=config,
                test_command=["node", "--test", "dist/a.test.js"],
                out_dir=root / "dist", probe=self._available_probe(), runner=test_fail)
            self.assertEqual(test_failed["status"], "FAIL")
            self.assertEqual(test_failed["test"]["status"], "FAIL")

            def timeout_runner(argv, cwd=None, timeout=None):
                raise subprocess.TimeoutExpired(argv, timeout)

            timed_out = run_typescript_validation(
                project_root=root, tsconfig_path=config,
                test_command=["node", "--test", "dist/a.test.js"],
                out_dir=root / "dist", probe=self._available_probe(), runner=timeout_runner)
            self.assertEqual(timed_out["status"], "UNKNOWN")
            self.assertEqual(timed_out["compile"]["reason"], "TIMEOUT")

    def test_real_host_probe_and_validation_actual_toolchain(self):
        probe = probe_typescript_toolchain()
        self.assertEqual(probe["status"], "AVAILABLE", probe)
        self.assertIs(probe["degraded"], False)
        node_version = probe["tools"]["node"]["version"]
        tsc_version = probe["tools"]["typescript"]["version"]
        self.assertRegex(node_version, r"^22\.\d+\.\d+$")
        self.assertRegex(tsc_version, r"^5\.\d+\.\d+$")
        self.assertEqual(probe["toolchain_version"],
                         f"TypeScript {tsc_version} / Node {node_version}")
        self.assertIs(probe["training_eligible"], False)
        snapshot = make_snapshot(
            self.description, toolchain_version=probe["toolchain_version"])
        selected = select_typescript(
            self.registry, snapshot, "web/a.ts", "web-test")
        self.assertEqual(selected.toolchain_version, probe["toolchain_version"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_ts_project(root)
            result = run_typescript_validation(
                project_root=root, tsconfig_path=config,
                test_command=["node", "--test", "test/math.test.js"],
                out_dir=root / "dist", probe=probe, timeout=60)
            self.assertEqual(result["status"], "PASS", result)
            self.assertEqual(result["compile"]["status"], "PASS")
            self.assertEqual(result["emit"]["status"], "PASS")
            self.assertEqual(result["test"]["status"], "PASS")
            self.assertEqual(len(result["commands"]), 3)
            self.assertTrue((root / "dist" / "math.js").is_file())
            self.assertIn("# fail 0", result["test"]["stdout"])
            self.assertIs(result["training_eligible"], False)
            self.assertIs(result["formal_export"], False)

    def test_real_host_type_error_fails_typecheck(self):
        probe = probe_typescript_toolchain()
        self.assertEqual(probe["status"], "AVAILABLE", probe)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_ts_project(root, broken=True)
            result = run_typescript_validation(
                project_root=root, tsconfig_path=config,
                test_command=["node", "--test", "test/math.test.js"],
                out_dir=root / "dist", probe=probe, timeout=60)
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["compile"]["status"], "FAIL")
            self.assertEqual(result["emit"]["status"], "NOT_RUN")
            self.assertEqual(result["test"]["status"], "NOT_RUN")
            self.assertEqual(len(result["commands"]), 1)
            self.assertIn("error TS2322", result["compile"]["stdout"])

    def test_probe_scans_path_dirs_for_compatible_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            v20 = root / "v20"
            v22 = root / "v22"
            home = root / "home"
            v20.mkdir()
            v22.mkdir()
            home.mkdir()
            self._write_fake_tool(v20 / "node", "v20.20.2")
            self._write_fake_tool(v22 / "node", "v22.24.0")
            self._write_fake_tool(v22 / "tsc", "Version 5.9.3")
            env = {"PATH": os.pathsep.join([str(v20), str(v22)]),
                   "HOME": str(home), "NVM_BIN": "",
                   "NVM_DIR": str(home / ".nvm")}
            with mock.patch.dict(os.environ, env, clear=False):
                result = probe_typescript_toolchain()
            self.assertEqual(result["status"], "AVAILABLE", result)
            self.assertEqual(result["tools"]["node"]["version"], "22.24.0")
            self.assertEqual(result["tools"]["node"]["attempts"], 2)
            self.assertEqual(result["tools"]["typescript"]["version"], "5.9.3")
            self.assertEqual(result["toolchain_version"],
                             "TypeScript 5.9.3 / Node 22.24.0")
            self.assertIs(result["training_eligible"], False)

    def test_probe_finds_nvm_install_when_path_has_no_node(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            bin_dir = home / ".nvm" / "versions" / "node" / "v22.24.0" / "bin"
            bin_dir.mkdir(parents=True)
            self._write_fake_tool(bin_dir / "node", "v22.24.0")
            self._write_fake_tool(bin_dir / "tsc", "Version 5.9.3")
            env = {"PATH": str(root / "empty"), "HOME": str(home),
                   "NVM_BIN": "", "NVM_DIR": str(home / ".nvm")}
            with mock.patch.dict(os.environ, env, clear=False):
                result = probe_typescript_toolchain()
            self.assertEqual(result["status"], "AVAILABLE", result)
            self.assertEqual(result["tools"]["node"]["source"], "nvm_versions")
            self.assertEqual(result["toolchain_version"],
                             "TypeScript 5.9.3 / Node 22.24.0")

    def test_probe_records_missing_toolchain_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {"PATH": str(root / "empty"), "HOME": str(root),
                   "NVM_BIN": "", "NVM_DIR": str(root / ".nvm")}
            with mock.patch.dict(os.environ, env, clear=False):
                result = probe_typescript_toolchain()
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertIs(result["degraded"], True)
            self.assertIsNone(result["toolchain_version"])
            self.assertEqual(result["tools"]["node"]["reason"], "TOOLCHAIN_MISSING")
            self.assertEqual(
                result["tools"]["typescript"]["reason"], "TOOLCHAIN_MISSING")
            self.assertEqual({item["tool"] for item in result["reasons"]},
                             {"node", "typescript"})
            self.assertIs(result["training_eligible"], False)


class TypeScriptBindingTests(TypeScriptTestBase):
    def test_bind_and_validate_row(self):
        row = bind_typescript_row({"id": "ts-row", "profile": "pStudio"}, self.selection)
        self.assertIs(row["training_eligible"], False)
        self.assertEqual(set(row[BINDING_FIELD]), set(BINDING_FIELDS))
        self.assertEqual(row[BINDING_FIELD]["profile_id"], self.description.profile_id)
        self.assertEqual(row[BINDING_FIELD]["rules_digest"], self.description.rules_digest)
        self.assertEqual(row["profile"], "pStudio")
        self.assertIsNone(validate_typescript_row_binding(row, self.selection))
        self.assertIsNone(validate_typescript_batch([row], self.selection))
        self.assertEqual(row[BINDING_FIELD]["selection_digest"],
                         self.selection.selection_digest)

    def test_python_selection_cannot_bind_typescript_row(self):
        py_description = python_profile_description()
        py_registry = Registry()
        register_python_profile(py_registry)
        py_snapshot = {
            "repo": "repo:fixture", "commit": "c" * 40,
            "blobs": {"pkg/a.py": "b" * 64},
            "build_targets": {
                "pkg-test": {
                    "paths": ["pkg/a.py"], "profile_id": py_description.profile_id,
                    "revision": py_description.revision, "language": py_description.language,
                    "language_version": py_description.language_version,
                    "toolchain_version": "CPython 3.12.16",
                    "dependency_digest": "d" * 64, "build_digest": "1" * 64,
                    "rules_digest": py_description.rules_digest,
                    "scope_ref": "scope:pkg-test", "build_ref": "manifest:pkg-test",
                    "evidence_refs": ["manifest:pkg-test"],
                }
            },
        }
        py_selection = select_python(py_registry, py_snapshot, "pkg/a.py", "pkg-test")
        caught = self.assert_code("LANGUAGE_CONFLICT",
                                  lambda: bind_typescript_row({"id": "x"}, py_selection))
        self.assertEqual(caught.details.get("expected"), LANGUAGE)
        self.assertEqual(caught.details.get("actual"), "Python")
        self.assert_code("LANGUAGE_CONFLICT",
                         lambda: validate_typescript_row_binding({"id": "x"}, py_selection))

    def test_tampered_binding_batch_mismatch_and_missing_selection(self):
        row = bind_typescript_row({"id": "ts-row"}, self.selection)
        tampered = copy.deepcopy(row)
        tampered[BINDING_FIELD]["profile_ref"] = "pForged"
        self.assert_code("BINDING_MISMATCH",
                         lambda: validate_typescript_row_binding(tampered, self.selection))
        self.assert_code("MISSING_FIELD", lambda: validate_typescript_batch([row], None))

        other_snapshot = make_snapshot(self.description, build_digest="2" * 64,
                                       extra_target={"scope_ref": "scope:other"})
        other = select_typescript(self.registry, other_snapshot, "web/a.ts", "web-test")
        other_row = bind_typescript_row({"id": "other"}, other)
        caught = self.assert_code("BATCH_MISMATCH",
                                  lambda: validate_typescript_batch([row, other_row], [self.selection, other]))
        self.assertIn("build_digest", caught.details["mismatches"][0]["changed"])
        rows = [bind_typescript_row({"id": "r" + str(i)}, self.selection) for i in range(3)]
        self.assertIsNone(validate_typescript_batch(rows, self.selection))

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
from data_factory.language_adapters.typescript import (
    bind_typescript_row, register_typescript_profile, select_typescript,
    validate_typescript_row_binding,
)

registry = Registry()
description = register_typescript_profile(registry)
snapshot = {
    "repo": "repo:subprocess", "commit": "c" * 40, "blobs": {"web/a.ts": "e" * 64},
    "build_targets": {"web-test": {
        "paths": ["web/a.ts"], "profile_id": description.profile_id,
        "revision": description.revision, "language": description.language,
        "language_version": description.language_version,
        "toolchain_version": "TypeScript 5.8.3 / Node 22.14.0",
        "dependency_digest": "d" * 64, "build_digest": "1" * 64,
        "rules_digest": description.rules_digest, "scope_ref": "scope:web-test",
        "build_ref": "manifest:web-test", "evidence_refs": ["manifest:web-test"],
        "types": {"Num": {"domain": "typescript-5.8:r1:number", "match": "exact"}},
    }},
}
selection = select_typescript(registry, snapshot, "web/a.ts", "web-test")
row = bind_typescript_row({"id": "subprocess-row"}, selection)
validate_typescript_row_binding(row, selection)
assert row["training_eligible"] is False
print("OK")
'''
        flags = ["-B"] + (["-O"] if sys.flags.optimize else [])
        result = subprocess.run(
            [sys.executable, *flags, "-c", script], cwd=ROOT,
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "OK")


if __name__ == "__main__":
    unittest.main()
