"""Offline systematic rejection tests for the P1 TypeScript adapter (P1-04c).

Never reads ``.env``/secrets, calls teacher/model APIs, accesses the network,
or writes ``reports/data_factory/runs/``. Rejections must raise a stable
``ProfileRegistryError``, return ``UNKNOWN``/``FAIL`` without fabricated
``PASS``, and never fall back to Python or another language.
"""
from __future__ import annotations

import copy
import json
import os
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
    DEFAULT_MAX_RULES_BYTES,
    DEFAULT_MAX_SOURCE_BYTES,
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
from data_factory.profile_binding import BINDING_FIELD
from data_factory.profile_registry import ProfileRegistryError, Registry

TOOLCHAIN = "TypeScript 5.8.3 / Node 22.14.0"
VALID_TYPES = {
    "Num": {"domain": "typescript-5.8:r1:number", "match": "exact", "nullable": False},
    "JSONValue": {"domain": "typescript-5.8:r1:json", "match": "dynamic", "nullable": False},
}


def make_snapshot(description, *, types=VALID_TYPES, toolchain_version=TOOLCHAIN,
                  extra_target=None):
    target = {
        "paths": ["web/a.ts"],
        "profile_id": description.profile_id,
        "revision": description.revision,
        "language": description.language,
        "language_version": description.language_version,
        "toolchain_version": toolchain_version,
        "dependency_digest": "d" * 64,
        "build_digest": "1" * 64,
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


def available_probe(*, tsc_version="5.8.3", node_version="22.14.0"):
    return {
        "status": "AVAILABLE",
        "degraded": False,
        "tools": {
            "node": {"binary": "/bin/true", "status": "OK", "version": node_version},
            "typescript": {"binary": "/bin/true", "status": "OK", "version": tsc_version},
        },
        "reasons": [],
        "toolchain_version": f"TypeScript {tsc_version} / Node {node_version}",
        "training_eligible": False,
    }


class TypeScriptRejectionBase(unittest.TestCase):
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


def mutated(base, path, value):
    result = copy.deepcopy(base)
    target = result
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value
    return result


class TypeScriptInvalidInputRejectionTests(TypeScriptRejectionBase):
    def test_empty_and_invalid_encoding_rules_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for index, payload in enumerate((b"", b" \n\t", b'{"id":"x","revision":1}\x00',
                                            b'{"id":"x","revision":1,"note":"\xff"}')):
                path = Path(tmp) / f"rules-{index}.json"
                path.write_bytes(payload)
                with self.subTest(index=index):
                    caught = self.assert_code(
                        "INVALID_FIELD",
                        lambda p=path: typescript_profile_description(rules_path=p))
                    self.assertEqual(caught.details.get("field"), "typescript_rules")

    def test_oversized_rules_file_mapping_and_deep_nesting_rejected(self):
        payload = {"id": "ts-big", "revision": 1, "blob": "x" * DEFAULT_MAX_RULES_BYTES}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big-rules.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            caught = self.assert_code(
                "INVALID_FIELD", lambda: typescript_profile_description(rules_path=path))
            self.assertEqual(caught.details.get("reason"), "INPUT_TOO_LARGE")
            self.assertGreater(caught.details.get("actual_bytes", 0),
                               caught.details.get("max_bytes", 0))
        caught = self.assert_code(
            "INVALID_FIELD", lambda: typescript_profile_description(rules=payload))
        self.assertEqual(caught.details.get("reason"), "INPUT_TOO_LARGE")
        nested = {}
        for _ in range(2000):
            nested = {"deep": nested}
        self.assert_code("INVALID_FIELD", lambda: typescript_profile_description(
            rules={"id": "deep", "revision": 1, "nested": nested}))

    def test_wrong_language_and_version_profile_rules_rejected(self):
        caught = self.assert_code(
            "LANGUAGE_CONFLICT", lambda: typescript_profile_description(language="Python"))
        self.assertEqual(caught.details.get("registered"), "TypeScript")
        caught = self.assert_code(
            "PROFILE_MISMATCH",
            lambda: typescript_profile_description(language_version="4.9"))
        self.assertEqual(caught.details.get("field"), "profile.language_version")
        self.assert_code("PROFILE_MISMATCH", lambda: typescript_profile_description(
            rules={"id": "wrong-lang", "revision": 1, "language": "Python"}))
        self.assert_code("PROFILE_MISMATCH", lambda: typescript_profile_description(
            rules={"id": "wrong-ver", "revision": 1, "language_version": "4.9"}))
        self.assert_code("PROFILE_MISMATCH", lambda: load_typescript_rules(
            rules={"id": "wrong-ver", "revision": 1, "language_version": "4.9"}))
        self.assert_code("LANGUAGE_CONFLICT", lambda: register_typescript_profile(
            Registry(), language="JavaScript"))

    def test_empty_and_oversized_type_tables_and_refs_rejected(self):
        for table in (None, {}):
            with self.subTest(table=table):
                self.assert_code("MISSING_TYPE_TABLE",
                                 lambda t=table: validate_typescript_type_table(t))
        caught = self.assert_code("INVALID_TYPE_TABLE", lambda: validate_typescript_type_table([]))
        self.assertIsInstance(caught.details, dict)
        huge_ref = "A" * 1_000_000
        caught = self.assert_code(
            "INVALID_TYPE_TABLE",
            lambda: validate_typescript_type_table(
                {huge_ref: {"domain": "typescript-5.8:r1:number", "match": "exact"}}))
        self.assertIn("ref", caught.details)
        for ref in ("", huge_ref, "bad ref"):
            with self.subTest(ref=ref[:12]):
                self.assert_code("INVALID_FIELD",
                                 lambda r=ref: resolve_typescript_type(r, VALID_TYPES))
        for ref in ("int", "ty_int", "Missing"):
            with self.subTest(ref=ref):
                self.assert_code("TYPE_UNMAPPED",
                                 lambda r=ref: resolve_typescript_type(r, VALID_TYPES))
        self.assert_code("CROSS_LANGUAGE_FALLBACK", lambda: validate_typescript_type_table(
            VALID_TYPES, language="Python"))
        py_domain = {"Num": {"domain": "python-3.12:r3:int", "match": "exact"}}
        self.assert_code("CROSS_LANGUAGE_FALLBACK",
                         lambda: validate_typescript_type_table(py_domain))
        builtin = {"Num": {"domain": "typescript-5.8:r1:number", "match": "exact",
                           "builtin": "int"}}
        self.assert_code("CROSS_LANGUAGE_FALLBACK",
                         lambda: validate_typescript_type_table(builtin))
        hash_entry = {"Num": {"domain": "typescript-5.8:r1:number", "match": "exact",
                              "value": "a" * 64}}
        self.assert_code("INVALID_TYPE_TABLE",
                         lambda: validate_typescript_type_table(hash_entry))

    def test_cross_language_selection_and_binding_never_fallback(self):
        bad_snapshot = make_snapshot(self.description, extra_target={"language": "Python"})
        self.assert_code("PROFILE_MISMATCH", lambda: select_typescript(
            self.registry, bad_snapshot, "web/a.ts", "web-test"))
        self.assert_code("LANGUAGE_CONFLICT", lambda: select_typescript(
            self.registry, self.snapshot, "web/a.ts", "web-test", "Python"))

        py_description = python_profile_description()
        py_registry = Registry()
        register_python_profile(py_registry)
        py_snapshot = make_snapshot(
            py_description, extra_target={"paths": ["pkg/a.py"],
                                          "toolchain_version": "CPython 3.12.16"},
            types=None)
        py_snapshot["blobs"] = {"pkg/a.py": "b" * 64}
        py_selection = select_python(
            py_registry, py_snapshot, "pkg/a.py", "web-test")
        caught = self.assert_code(
            "LANGUAGE_CONFLICT",
            lambda: bind_typescript_row({"id": "x"}, py_selection))
        self.assertEqual(caught.details.get("actual"), "Python")
        self.assert_code("LANGUAGE_CONFLICT",
                         lambda: validate_typescript_row_binding({"id": "x"}, py_selection))

        row = bind_typescript_row({"id": "ts-row"}, self.selection)
        self.assertIs(row["training_eligible"], False)
        tampered = copy.deepcopy(row)
        tampered["training_eligible"] = True
        self.assert_code("BINDING_MISMATCH",
                         lambda: validate_typescript_row_binding(tampered, self.selection))
        self.assert_code("MISSING_FIELD", lambda: validate_typescript_batch([row], None))
        self.assert_code("INVALID_SELECTION",
                         lambda: bind_typescript_row({"id": "x"}, object()))

    def test_empty_and_nul_paths_commands_and_limits_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "tsconfig.json"
            config.write_text("{}", encoding="utf-8")
            for field, value in (("project_root", ""), ("project_root", root / "bad\x00path"),
                                 ("tsconfig_path", "a\x00b"), ("out_dir", "\x00")):
                kwargs = dict(project_root=root, tsconfig_path=config,
                              test_command=["node"], out_dir=root / "dist",
                              probe=available_probe())
                kwargs[field] = value
                with self.subTest(field=field, value=value):
                    self.assert_code("INVALID_FIELD", lambda k=kwargs: run_typescript_validation(**k))
            for command in ([], [""], ["node", "bad\x00arg"]):
                with self.subTest(command=command):
                    self.assert_code("INVALID_FIELD", lambda c=command: run_typescript_validation(
                        project_root=root, tsconfig_path=config, test_command=c,
                        out_dir=root / "dist", probe=available_probe()))
            for timeout in (0, -1, True, "10"):
                with self.subTest(timeout=timeout):
                    self.assert_code("INVALID_FIELD", lambda t=timeout: run_typescript_validation(
                        project_root=root, tsconfig_path=config, test_command=["node"],
                        out_dir=root / "dist", probe=available_probe(), timeout=t))
                    self.assert_code("INVALID_FIELD", lambda t=timeout: probe_typescript_toolchain(
                        node_path="/no/node", tsc_path="/no/tsc", timeout=t))
            self.assert_code("INVALID_FIELD", lambda: run_typescript_validation(
                project_root=root, tsconfig_path=config, test_command=["node"],
                out_dir=root, probe=available_probe()))
            self.assert_code("INVALID_FIELD", lambda: run_typescript_validation(
                project_root=root, tsconfig_path=config, test_command=["node"],
                out_dir=root / "dist", probe=available_probe(), max_source_bytes=True))

    def test_mistyped_evidence_boolean_and_path_inputs_rejected(self):
        semantics = valid_semantics()
        self.assert_code("TS_CONFIG_UNSUPPORTED", lambda: check_tsconfig_evidence(
            mutated(semantics["tsconfig"], ["jsx"], 0)))
        self.assert_code("INVALID_FIELD", lambda: check_tsconfig_evidence(
            mutated(semantics["tsconfig"], ["strict_null_checks"], 1)))
        self.assert_code("TS_ASSERTION_MASK", lambda: check_readonly_alias_evidence(
            mutated(semantics["readonly_alias"], ["type_assertion"], 0)))
        self.assert_code("INVALID_FIELD", lambda: check_no_any_or_assertion_masking(
            mutated(semantics["typing"], ["assertions"],
                    [{"site": "x", "masks_key_fact": 1}])))
        self.assert_code("INVALID_FIELD", lambda: check_module_run_evidence(
            mutated(semantics["module_run"], ["node_missing"], "yes")))
        self.assert_code("INVALID_FIELD", lambda: check_module_run_evidence(
            mutated(semantics["module_run"], ["path_aliases"], {None: "src/x"})))
        self.assert_code("INVALID_FIELD", lambda: check_module_run_evidence(
            mutated(semantics["module_run"], ["run_command"], ["node", "bad\x00arg"])))
        self.assert_code("INVALID_FIELD", lambda: check_module_run_evidence(
            mutated(semantics["module_run"], ["configured_target"], "dist/x\x00.js")))

    def test_snapshot_and_selection_guards_reject_invalid_inputs(self):
        self.assert_code("INVALID_FIELD", lambda: build_typescript_snapshot([]))
        for field in ("repo", "commit", "blobs", "build_targets"):
            broken = make_snapshot(self.description)
            broken[field] = ""
            with self.subTest(field=field):
                self.assert_code("MISSING_FIELD",
                                 lambda b=broken: build_typescript_snapshot(b))
        with_plugin = make_snapshot(self.description, extra_target={"plugin_path": "x.mjs"})
        self.assert_code("EXECUTABLE_CONFIG", lambda: build_typescript_snapshot(with_plugin))
        self.assert_code("EXECUTABLE_CONFIG", lambda: build_typescript_snapshot(
            make_snapshot(self.description, extra_target={"callback": lambda: None})))
        self.assert_code("MISSING_FIELD", lambda: select_typescript(
            self.registry, self.snapshot, "web/a.ts", None))
        self.assert_code("TARGET_NOT_FOUND", lambda: select_typescript(
            self.registry, self.snapshot, "web/a.ts", "missing"))
        self.assert_code("INVALID_FIELD", lambda: register_typescript_profile(object()))


class TypeScriptToolchainRejectionTests(TypeScriptRejectionBase):
    def test_missing_toolchain_simulation_degrades_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {"PATH": str(root / "empty"), "HOME": str(root),
                   "NVM_BIN": "", "NVM_DIR": str(root / ".nvm")}
            with mock.patch.dict(os.environ, env, clear=False):
                result = probe_typescript_toolchain()
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertIs(result["degraded"], True)
            self.assertIsNone(result["toolchain_version"])
            self.assertEqual({item["tool"] for item in result["reasons"]},
                             {"node", "typescript"})
            self.assertTrue(all(item["reason"] == "TOOLCHAIN_MISSING"
                                for item in result["reasons"]))
            self.assertIs(result["training_eligible"], False)
        explicit = probe_typescript_toolchain(
            node_path="/no/such/node", tsc_path="/no/such/tsc")
        self.assertEqual(explicit["status"], "UNKNOWN")
        self.assertEqual(explicit["tools"]["node"]["reason"], "TOOLCHAIN_MISSING")
        self.assertEqual(explicit["tools"]["typescript"]["reason"], "TOOLCHAIN_MISSING")

        def partial(argv, cwd=None, timeout=None):
            if argv[0] == "node":
                return {"returncode": 0, "stdout": "v22.14.0\n", "stderr": ""}
            raise FileNotFoundError(argv[0])

        missing_tsc = probe_typescript_toolchain(
            node_path="node", tsc_path="tsc", runner=partial)
        self.assertEqual(missing_tsc["status"], "UNKNOWN")
        self.assertEqual(missing_tsc["tools"]["node"]["status"], "OK")
        self.assertEqual(missing_tsc["tools"]["typescript"]["reason"], "TOOLCHAIN_MISSING")

    def test_version_mismatch_labels_and_probe_degrade_unknown(self):
        labels = ("TypeScript 4.9.5 / Node 22.14.0",
                  "TypeScript 5.8.3 / Node 20.20.2", "tsc unknown", "")
        for label in labels:
            with self.subTest(label=label):
                checked = check_toolchain_label(label)
                self.assertEqual(checked["status"], "UNKNOWN")
                self.assertIs(checked["degraded"], True)
                self.assertTrue(checked["reasons"])
                self.assertIs(checked["training_eligible"], False)
                snapshot = make_snapshot(self.description, toolchain_version=label)
                code = "MISSING_FIELD" if label == "" else "TOOLCHAIN_UNSUPPORTED"
                self.assert_code(code, lambda s=snapshot: select_typescript(
                    self.registry, s, "web/a.ts", "web-test"))

        def old_node(argv, cwd=None, timeout=None):
            if argv[0] == "node":
                return {"returncode": 0, "stdout": "v20.20.2\n", "stderr": ""}
            return {"returncode": 0, "stdout": "Version 5.8.3\n", "stderr": ""}

        def old_tsc(argv, cwd=None, timeout=None):
            if argv[0] == "node":
                return {"returncode": 0, "stdout": "v22.14.0\n", "stderr": ""}
            return {"returncode": 0, "stdout": "Version 4.9.5\n", "stderr": ""}

        for runner, tool in ((old_node, "node"), (old_tsc, "typescript")):
            with self.subTest(tool=tool):
                result = probe_typescript_toolchain(
                    node_path="node", tsc_path="tsc", runner=runner)
                self.assertEqual(result["status"], "UNKNOWN")
                reasons = {item["tool"]: item["reason"] for item in result["reasons"]}
                self.assertEqual(reasons.get(tool), "TOOLCHAIN_VERSION_MISMATCH")

    def test_invalid_utf8_tool_output_degrades_unknown_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "bad-encoding-tool"
            script.write_text(
                f"#!{sys.executable}\nimport sys\nsys.stdout.buffer.write(b'\\xff\\xfe\\n')\n",
                encoding="utf-8")
            script.chmod(0o755)
            result = probe_typescript_toolchain(node_path=str(script), tsc_path=str(script))
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertIs(result["degraded"], True)
            self.assertEqual({item["tool"] for item in result["reasons"]},
                             {"node", "typescript"})
            self.assertTrue(all(item["reason"] == "TOOLCHAIN_VERSION_UNPARSEABLE"
                                for item in result["reasons"]))
            self.assertIs(result["training_eligible"], False)

    def test_module_run_infrastructure_failure_is_unknown(self):
        evidence = valid_semantics()["module_run"]
        degraded = check_module_run_evidence(
            evidence, toolchain={"status": "UNKNOWN",
                                 "reasons": [{"tool": "node", "reason": "TOOLCHAIN_MISSING"}]})
        self.assertEqual(degraded["status"], "UNKNOWN")
        self.assertEqual(degraded["reason"], "INFRA_FAILURE")
        missing_node = dict(evidence, node_missing=True)
        result = check_module_run_evidence(missing_node)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason"], "INFRA_FAILURE")
        self.assertIs(result["training_eligible"], False)

    def test_validation_probe_unavailable_forged_or_mismatch_never_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "tsconfig.json"
            config.write_text("{}", encoding="utf-8")
            calls = []

            def runner(argv, cwd=None, timeout=None):
                calls.append(list(argv))
                return {"returncode": 0, "stdout": "", "stderr": ""}

            probes = [
                {"status": "UNKNOWN", "reasons": [{"tool": "node",
                                                   "reason": "TOOLCHAIN_MISSING"}]},
                {**available_probe(), "degraded": True},
                {"status": "AVAILABLE", "degraded": False, "tools": {
                    "node": {"binary": "/bin/true", "status": "UNKNOWN", "version": "22.14.0"},
                    "typescript": {"binary": "/bin/true", "status": "UNKNOWN",
                                   "version": "5.8.3"}}},
                available_probe(tsc_version="4.9.5"),
                available_probe(node_version="20.20.2"),
                {"status": "AVAILABLE", "degraded": False, "tools": {
                    "node": {"status": "OK", "version": "22.14.0"},
                    "typescript": {"status": "OK", "version": "5.8.3"}}},
            ]
            for index, probe in enumerate(probes):
                with self.subTest(index=index):
                    result = run_typescript_validation(
                        project_root=root, tsconfig_path=config, test_command=["node"],
                        out_dir=root / "dist", probe=probe, runner=runner, timeout=10)
                    self.assertEqual(result["status"], "UNKNOWN")
                    self.assertEqual(result["commands"], [])
                    for step in ("compile", "emit", "test"):
                        self.assertEqual(result[step]["status"], "UNKNOWN")
                    self.assertIs(result["training_eligible"], False)
                    self.assertIs(result["formal_export"], False)
            self.assertEqual(calls, [])

    def test_validation_missing_config_and_missing_binary_are_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_config = run_typescript_validation(
                project_root=root, tsconfig_path=root / "missing.json",
                test_command=["node"], out_dir=root / "dist",
                probe=available_probe(), timeout=10)
            self.assertEqual(missing_config["status"], "UNKNOWN")
            self.assertEqual(missing_config["reason"], "TS_CONFIG_MISSING")
            self.assertEqual(missing_config["commands"], [])
            config = root / "tsconfig.json"
            config.write_text("{}", encoding="utf-8")
            probe = available_probe()
            probe["tools"]["typescript"]["binary"] = str(root / "no-such-tsc")
            result = run_typescript_validation(
                project_root=root, tsconfig_path=config, test_command=["node"],
                out_dir=root / "dist", probe=probe, timeout=10)
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["compile"]["status"], "UNKNOWN")
            self.assertEqual(result["compile"]["reason"], "TOOLCHAIN_MISSING")
            self.assertEqual(result["emit"]["status"], "NOT_RUN")
            self.assertEqual(result["test"]["status"], "NOT_RUN")
            self.assertEqual(len(result["commands"]), 1)
            self.assertIs(result["training_eligible"], False)

    def test_validation_oversized_and_bad_encoding_inputs_unknown_before_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "tsconfig.json"
            config.write_text("{}", encoding="utf-8")
            calls = []

            def runner(argv, cwd=None, timeout=None):
                calls.append(list(argv))
                return {"returncode": 0, "stdout": "", "stderr": ""}

            def run():
                return run_typescript_validation(
                    project_root=root, tsconfig_path=config, test_command=["node"],
                    out_dir=root / "dist", probe=available_probe(), runner=runner, timeout=10)

            big = root / "big.ts"
            big.write_bytes(b"//" + b"x" * DEFAULT_MAX_SOURCE_BYTES)
            result = run()
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["reason"], "INPUT_TOO_LARGE")
            self.assertEqual(result["commands"], [])
            self.assertGreater(result["input"]["actual_bytes"], DEFAULT_MAX_SOURCE_BYTES)
            self.assertTrue(result["input"]["path"].endswith("big.ts"))
            big.unlink()

            bad = root / "bad.ts"
            bad.write_bytes(b'export const x = "\xff";\n')
            result = run()
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["reason"], "INPUT_ENCODING_INVALID")
            self.assertEqual(result["commands"], [])
            self.assertTrue(result["input"]["path"].endswith("bad.ts"))
            bad.unlink()

            config.write_bytes(b'{"strict":true}\xff')
            result = run()
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["reason"], "INPUT_ENCODING_INVALID")
            self.assertTrue(result["input"]["path"].endswith("tsconfig.json"))
            config.write_text("{}", encoding="utf-8")

            small = root / "small.ts"
            small.write_bytes(b"//" + b"x" * 100)
            result = run_typescript_validation(
                project_root=root, tsconfig_path=config, test_command=["node"],
                out_dir=root / "dist", probe=available_probe(), runner=runner,
                timeout=10, max_source_bytes=64)
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["reason"], "INPUT_TOO_LARGE")
            self.assertEqual(result["input"]["max_bytes"], 64)
            self.assertTrue(result["input"]["path"].endswith("small.ts"))
            self.assertEqual(calls, [])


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
PASS_TEST_JS = (
    'import test from "node:test";\n'
    'import assert from "node:assert/strict";\n'
    'test("passing control", () => { assert.equal(1, 1); });\n'
)
FAIL_TEST_JS = (
    'import test from "node:test";\n'
    'import assert from "node:assert/strict";\n'
    'test("intentional failure", () => { assert.equal(1, 2); });\n'
)


class TypeScriptRealToolchainRejectionTests(unittest.TestCase):
    def setUp(self):
        self.probe = probe_typescript_toolchain()
        self.assertEqual(self.probe["status"], "AVAILABLE", self.probe)

    def _write_project(self, root, source_bytes, test_js=PASS_TEST_JS):
        (root / "src").mkdir()
        (root / "test").mkdir()
        config = root / "tsconfig.json"
        config.write_text(json.dumps(TS_TSCONFIG), encoding="utf-8")
        (root / "src" / "x.ts").write_bytes(source_bytes)
        (root / "test" / "x.test.js").write_text(test_js, encoding="utf-8")
        return config

    def _run(self, root, config):
        return run_typescript_validation(
            project_root=root, tsconfig_path=config,
            test_command=["node", "--test", "test/x.test.js"],
            out_dir=root / "dist", probe=self.probe, timeout=60)

    def test_malformed_code_rejected_by_real_tsc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_project(root, b"export const broken: number = ;\n")
            result = self._run(root, config)
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["compile"]["status"], "FAIL")
            self.assertEqual(result["emit"]["status"], "NOT_RUN")
            self.assertEqual(result["test"]["status"], "NOT_RUN")
            self.assertEqual(len(result["commands"]), 1)
            self.assertIn("error TS1109", result["compile"]["stdout"])
            self.assertIs(result["training_eligible"], False)
            self.assertIs(result["formal_export"], False)

    def test_type_error_rejected_by_real_tsc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_project(root, b'export const bad: number = "not a number";\n')
            result = self._run(root, config)
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["compile"]["status"], "FAIL")
            self.assertEqual(result["emit"]["status"], "NOT_RUN")
            self.assertEqual(result["test"]["status"], "NOT_RUN")
            self.assertEqual(len(result["commands"]), 1)
            self.assertIn("error TS2322", result["compile"]["stdout"])
            self.assertIs(result["training_eligible"], False)

    def test_runtime_test_failure_never_faked_as_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_project(root, b"export const value = 1;\n", FAIL_TEST_JS)
            result = self._run(root, config)
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["compile"]["status"], "PASS")
            self.assertEqual(result["emit"]["status"], "PASS")
            self.assertEqual(result["test"]["status"], "FAIL")
            self.assertEqual(len(result["commands"]), 3)
            combined = result["test"]["stdout"] + result["test"]["stderr"]
            self.assertIn("# fail 1", combined)
            self.assertIs(result["training_eligible"], False)
            self.assertIs(result["formal_export"], False)

    def test_invalid_utf8_source_never_reaches_tsc_or_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_project(root, b'export const x = "\xff";\n')
            result = self._run(root, config)
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["reason"], "INPUT_ENCODING_INVALID")
            self.assertEqual(result["commands"], [])
            for step in ("compile", "emit", "test"):
                self.assertEqual(result[step]["status"], "UNKNOWN")
            self.assertFalse((root / "dist").exists())
            self.assertIs(result["training_eligible"], False)


class TypeScriptSemanticDifferenceRejectionTests(TypeScriptRejectionBase):
    def test_ts1_presence_states_and_ts2_nullish_defaults_rejected(self):
        base = valid_semantics()["presence_nullish"]
        cases = [
            (mutated(base, ["four_states", "own_undefined"], "null"),
             "TS_NULLISH_COLLAPSE"),
            (mutated(base, ["four_states", "zero"], "missing"), "TS_NULLISH_COLLAPSE"),
            (mutated(base, ["operator"], "=="), "TS_NULLISH_COLLAPSE"),
            (mutated(base, ["operator"], "!="), "TS_NULLISH_COLLAPSE"),
            (mutated(base, ["operator"], "truthiness"), "TS_NULLISH_COLLAPSE"),
            (mutated(base, ["operator"], "logical_or"), "TS_NULLISH_COLLAPSE"),
            (mutated(base, ["operator"], "||"), "TS_NULLISH_COLLAPSE"),
            (mutated(base, ["default_rule", "operator"], "||"), "TS_ZERO_COLLAPSED"),
            (mutated(base, ["default_rule", "operator"], "truthiness"), "TS_ZERO_COLLAPSED"),
            (mutated(base, ["default_rule", "operator"], "conditional"),
             "TS_DEFAULT_RULE_VIOLATION"),
            (mutated(base, ["default_rule", "default"], 8), "TS_DEFAULT_RULE_VIOLATION"),
            (mutated(base, ["default_rule", "observed", "zero"], 9),
             "TS_DEFAULT_RULE_VIOLATION"),
            (mutated(base, ["default_rule", "observed", "null"], 0),
             "TS_DEFAULT_RULE_VIOLATION"),
            (mutated(base, ["default_rule", "observed", "undefined"], 0),
             "TS_DEFAULT_RULE_VIOLATION"),
        ]
        for index, (evidence, code) in enumerate(cases):
            with self.subTest(index=index, code=code):
                self.assert_code(code, lambda e=evidence: check_presence_nullish_evidence(e))
        missing_state = copy.deepcopy(base)
        del missing_state["four_states"]["zero"]
        self.assert_code("MISSING_FIELD",
                         lambda: check_presence_nullish_evidence(missing_state))

    def test_ts3_safe_integer_policy_and_overflow_rejected(self):
        base = valid_semantics()["safe_integer"]
        cases = [
            (mutated(base, ["policy"], "bigint"), "TS_BIGINT_RETURN_SWAP"),
            (mutated(base, ["policy"], "unchecked"), "TS_NUMERIC_POLICY_UNSUPPORTED"),
            (mutated(base, ["return_type_changed"], True), "TS_BIGINT_RETURN_SWAP"),
            (mutated(base, ["max_safe_integer"], MAX_SAFE_INTEGER + 1),
             "TS_SAFE_INTEGER_BOUND"),
            (mutated(base, ["guards"], ["Number.isFinite"]), "TS_SAFE_INTEGER_UNCHECKED"),
            (mutated(base, ["boundary", "input"], MAX_SAFE_INTEGER - 1),
             "TS_SAFE_INTEGER_UNCHECKED"),
            (mutated(base, ["boundary", "result"], MAX_SAFE_INTEGER - 1),
             "TS_SAFE_INTEGER_UNCHECKED"),
            (mutated(base, ["overflow", "input"], MAX_SAFE_INTEGER),
             "TS_SAFE_INTEGER_UNCHECKED"),
            (mutated(base, ["overflow", "result"], MAX_SAFE_INTEGER + 1),
             "TS_SAFE_INTEGER_OVERFLOW_ACCEPTED"),
            (mutated(base, ["overflow", "result"], {"rejected": False}),
             "TS_SAFE_INTEGER_OVERFLOW_ACCEPTED"),
            (mutated(base, ["overflow", "result"], {"status": "accepted"}),
             "TS_SAFE_INTEGER_OVERFLOW_ACCEPTED"),
        ]
        for index, (evidence, code) in enumerate(cases):
            with self.subTest(index=index, code=code):
                self.assert_code(code, lambda e=evidence: check_safe_integer_evidence(e))

    def test_ts4_readonly_alias_effect_and_assertion_rejected(self):
        base = valid_semantics()["readonly_alias"]
        cases = [
            (mutated(base, ["type_assertion"], {"site": "sort", "kind": "as"}),
             "TS_ASSERTION_MASK"),
            (mutated(base, ["type_assertion"], {"site": "sort", "kind": "non_null_assertion"}),
             "TS_ASSERTION_MASK"),
            (mutated(base, ["type_assertion"], {"site": "sort", "kind": "readonly_cast"}),
             "TS_ASSERTION_MASK"),
            (mutated(base, ["type_assertion"], {"site": "sort", "masks_key_fact": True}),
             "TS_ASSERTION_MASK"),
            (mutated(base, ["type_assertion"], "as"), "TS_ASSERTION_MASK"),
            (mutated(base, ["effect_test"], "readonly-declared"),
             "TS_READONLY_EFFECT_MISSING"),
            (mutated(base, ["effect_test", "original_after"], [1, 2]), "TS_ALIAS_MUTATED"),
            (mutated(base, ["effect_test", "second_alias_after"], [1, 2]), "TS_ALIAS_MUTATED"),
            (mutated(base, ["effect_test", "result_is_new_object"], False), "TS_ALIAS_MUTATED"),
            (mutated(base, ["effect_test", "result"], [2, 1]), "TS_ALIAS_MUTATED"),
        ]
        for mode in ("in_place", "in_place_sort", "mutating", "Array.prototype.sort"):
            cases.append((mutated(base, ["effect_test", "sort_mode"], mode),
                          "TS_INPLACE_MUTATION"))
        for index, (evidence, code) in enumerate(cases):
            with self.subTest(index=index, code=code):
                self.assert_code(code, lambda e=evidence: check_readonly_alias_evidence(e))
        missing = copy.deepcopy(base)
        del missing["effect_test"]["result"]
        self.assert_code("MISSING_FIELD", lambda: check_readonly_alias_evidence(missing))

    def test_ts5_discriminated_union_truthiness_and_coverage_rejected(self):
        base = valid_semantics()["discriminated_union"]
        cases = [
            (mutated(base, ["branch_selector"], "code"), "TS_TRUTHINESS_BRANCH"),
            (mutated(base, ["branch_selector"], "code_truthy"), "TS_TRUTHINESS_BRANCH"),
            (mutated(base, ["branch_selector"], "truthiness"), "TS_TRUTHINESS_BRANCH"),
            (mutated(base, ["cases", 1, "selected_label"], "success"),
             "TS_TRUTHINESS_BRANCH"),
            (mutated(base, ["cases"], base["cases"][:1]), "TS_BRANCH_COVERAGE_MISSING"),
            (mutated(base, ["cases"], []), "TS_BRANCH_COVERAGE_MISSING"),
            (mutated(base, ["cases", 0, "value"], 1), "INVALID_FIELD"),
            (mutated(base, ["cases", 0, "code"], True), "INVALID_FIELD"),
            (mutated(base, ["cases", 0, "selected_label"], "maybe"), "INVALID_FIELD"),
        ]
        for index, (evidence, code) in enumerate(cases):
            with self.subTest(index=index, code=code):
                self.assert_code(code, lambda e=evidence: check_discriminated_union_evidence(e))

    def test_ts6_module_alias_target_and_command_rejected(self):
        base = valid_semantics()["module_run"]
        cases = [
            (mutated(base, ["module_mode"], "unknown"), "TS_MODULE_UNKNOWN"),
            (mutated(base, ["module_mode"], "none"), "TS_MODULE_UNKNOWN"),
            (mutated(base, ["module_mode"], "auto"), "TS_MODULE_UNKNOWN"),
            (mutated(base, ["module_mode"], ""), "TS_MODULE_UNKNOWN"),
            (mutated(base, ["path_aliases"], {"@core/*": "unresolved"}),
             "UNRESOLVED_PATH_ALIAS"),
            (mutated(base, ["path_aliases"], {"@core/*": None}), "UNRESOLVED_PATH_ALIAS"),
            (mutated(base, ["path_aliases"], {None: "src/core/*"}), "INVALID_FIELD"),
            (mutated(base, ["configured_target"], "dist/other/index.js"),
             "TS_MODULE_TARGET_MISMATCH"),
            (mutated(base, ["run_command"], []), "MISSING_FIELD"),
            (mutated(base, ["run_command"], [""]), "MISSING_FIELD"),
            (mutated(base, ["run_command"], ["node", "bad\x00arg"]), "INVALID_FIELD"),
        ]
        for index, (evidence, code) in enumerate(cases):
            with self.subTest(index=index, code=code):
                self.assert_code(code, lambda e=evidence: check_module_run_evidence(e))

    def test_tsconfig_dom_loader_jsx_any_and_assertion_rejected(self):
        tsconfig = valid_semantics()["tsconfig"]
        cases = [
            (mutated(tsconfig, ["strict_null_checks"], False), "TS_CONFIG_UNSUPPORTED"),
            (mutated(tsconfig, ["jsx"], True), "TS_CONFIG_UNSUPPORTED"),
            (mutated(tsconfig, ["jsx"], "react-jsx"), "TS_CONFIG_UNSUPPORTED"),
            (mutated(tsconfig, ["jsx"], 0), "TS_CONFIG_UNSUPPORTED"),
            (mutated(tsconfig, ["module"], "unknown"), "TS_MODULE_UNKNOWN"),
            (mutated(tsconfig, ["module"], "auto"), "TS_MODULE_UNKNOWN"),
            (mutated(tsconfig, ["module_resolution"], "none"), "TS_MODULE_UNKNOWN"),
            (mutated(tsconfig, ["lib"], ["ES2022", "DOM"]), "TS_DOM_RUNTIME_DEPENDENCY"),
            (mutated(tsconfig, ["lib"], ["dom.iterable"]), "TS_DOM_RUNTIME_DEPENDENCY"),
            (mutated(tsconfig, ["runtime_loaders"], ["tsx/esm"]), "TS_LOADER_DEPENDENCY"),
            (mutated(tsconfig, ["path_aliases"], {"@core/*": "unresolved"}),
             "UNRESOLVED_PATH_ALIAS"),
            (mutated(tsconfig, ["inheritance"], []), "MISSING_FIELD"),
            (mutated(tsconfig, ["package_lock"], ""), "MISSING_FIELD"),
        ]
        for index, (evidence, code) in enumerate(cases):
            with self.subTest(index=index, code=code):
                self.assert_code(code, lambda e=evidence: check_tsconfig_evidence(e))
        for key in ("exact_optional_property_types", "no_unchecked_indexed_access", "jsx"):
            missing = copy.deepcopy(tsconfig)
            del missing[key]
            with self.subTest(missing=key):
                self.assert_code("MISSING_FIELD",
                                 lambda e=missing: check_tsconfig_evidence(e))

        typing = valid_semantics()["typing"]
        bypass = mutated(typing, ["any_used"], True)
        bypass["key_facts_typed_without_any"] = False
        self.assert_code("TS_ANY_BYPASS",
                         lambda: check_no_any_or_assertion_masking(bypass))
        masked = mutated(typing, ["assertions"], [{"site": "input", "masks_key_fact": True}])
        self.assert_code("TS_ASSERTION_MASK",
                         lambda: check_no_any_or_assertion_masking(masked))
        bad_bool = mutated(typing, ["assertions"], [{"site": "input", "masks_key_fact": 1}])
        self.assert_code("INVALID_FIELD",
                         lambda: check_no_any_or_assertion_masking(bad_bool))

    def test_aggregate_semantics_fail_wins_and_missing_stays_unknown(self):
        semantics = valid_semantics()
        passed = evaluate_typescript_semantics(semantics)
        self.assertEqual(passed["status"], "PASS")
        self.assertIs(passed["training_eligible"], False)
        self.assertIs(passed["formal_export"], False)

        mixed = mutated(semantics, ["presence_nullish", "operator"], "==")
        del mixed["safe_integer"]
        result = evaluate_typescript_semantics(mixed)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["checks"]["presence_nullish"]["status"], "FAIL")
        self.assertEqual(result["checks"]["presence_nullish"]["code"], "TS_NULLISH_COLLAPSE")
        self.assertEqual(result["checks"]["safe_integer"]["status"], "UNKNOWN")
        self.assertEqual(result["checks"]["safe_integer"]["reason"], "EVIDENCE_MISSING")
        self.assertIs(result["training_eligible"], False)

        partial = copy.deepcopy(semantics)
        del partial["module_run"]
        result = evaluate_typescript_semantics(
            partial, toolchain={"status": "UNKNOWN", "reasons": []})
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["checks"]["module_run"]["status"], "UNKNOWN")
        self.assertIs(result["training_eligible"], False)
        self.assertIs(result["formal_export"], False)
        self.assert_code("INVALID_FIELD", lambda: evaluate_typescript_semantics([]))


if __name__ == "__main__":
    unittest.main()
