"""Deterministic rejection/negative tests for the P1 Java adapter.

Coverage:
- malformed Java code and static type errors never become PASS;
- version, encoding and toolchain-missing conditions explicitly reject or
  degrade to UNKNOWN;
- empty, oversized and encoding-abnormal inputs are rejected;
- semantic-difference rejection items (types, overloads, generics, null,
  throws, resources, boxing/overflow, annotation processing, reflection, JNI,
  framework injection, classpath) are enforced;
- Java never falls back to Python or another language and never emits a
  fabricated PASS or ``training_eligible=True``.

These tests are offline: no network, teacher API, ``.env``, secrets, frozen
BIR/BCS/lw wire changes, or writes to ``reports/data_factory/runs/``.
"""
from __future__ import annotations

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path

from data_factory.language_adapters.java import (
    DEFAULT_MAX_SOURCE_BYTES,
    JAVA_EVIDENCE_FIELD,
    detect_java_toolchain,
    inspect_java_source,
    java_build_config,
    java_build_config_from_mapping,
    java_checked_add,
    java_evidence,
    java_profile_description,
    java_wrapping_add,
    bind_java_row,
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
from data_factory.profile_binding import BINDING_FIELD, bind_row
from data_factory.profile_registry import ProfileRegistryError, Registry

CLEAN_SOURCE = "public class Main { public static void main(String[] a) {} }"
DEFAULT_JAVA_CONFIG = {
    "release": "21", "encoding": "UTF-8", "processor_mode": "none",
    "classpath": [], "jpms_path": [],
}


def java_target(description, **overrides):
    row = {
        "paths": ["src/Main.java"],
        "profile_id": description.profile_id,
        "revision": description.revision,
        "language": description.language,
        "language_version": description.language_version,
        "toolchain_version": "javac 21.0.1",
        "dependency_digest": "d" * 64,
        "build_digest": "1" * 64,
        "rules_digest": description.rules_digest,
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


def write_fake_toolchain(tmp, javac_body, java_body):
    root = Path(tmp)
    javac = root / "javac"
    java = root / "java"
    javac.write_text("#!/bin/sh\n" + javac_body, encoding="utf-8")
    javac.chmod(0o755)
    java.write_text("#!/bin/sh\n" + java_body, encoding="utf-8")
    java.chmod(0o755)
    return javac, java


FAKE_JAVAC_VERSION = (
    'if [ "$1" = "-version" ]; then echo "javac 21.0.1"; exit 0; fi\n'
)
FAKE_JAVA_VERSION = (
    'if [ "$1" = "-version" ]; then\n'
    '  echo \'openjdk version "21.0.1" 2023-10-17\'\n'
    '  exit 0\n'
    'fi\n'
)
FAKE_COMPILE_OK = """
out=""; prev=""
for arg in "$@"; do
  if [ "$prev" = "-d" ]; then out="$arg"; fi
  prev="$arg"
done
if [ -n "$out" ]; then mkdir -p "$out"; : > "$out/Main.class"; fi
exit 0
"""


class JavaRejectionBase(unittest.TestCase):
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

    def assert_never_pass(self, receipt):
        self.assertNotEqual(receipt.get("status"), "PASSED")
        self.assertIs(receipt.get("training_eligible"), False)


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


class JavaCodeAndTypeRejectionTests(JavaRejectionBase):
    def _real_receipt(self, source, **kwargs):
        report = detect_java_toolchain(required_major=21)
        receipt = verify_java_unit(source, toolchain=report, **kwargs)
        self.assert_never_pass(receipt)
        return report, receipt

    def test_syntax_error_fails_or_degrades_never_passes(self):
        source = "public class Broken { void f( { }"
        report, receipt = self._real_receipt(source)
        if report["status"] != "AVAILABLE":
            self.assertEqual(receipt["status"], "UNKNOWN")
            self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
            self.assertEqual(receipt["run"]["status"], "NOT_RUN")
            return
        self.assertEqual(receipt["status"], "FAILED")
        self.assertEqual(receipt["compile"]["status"], "FAILED")
        self.assertNotEqual(receipt["compile"]["returncode"], 0)
        self.assertTrue(receipt["compile"]["stderr"].strip())
        self.assertEqual(receipt["run"]["status"], "NOT_RUN")

    def test_type_error_fails_or_degrades_never_passes(self):
        source = 'public class BadType { int x = "not-an-int"; }'
        report, receipt = self._real_receipt(source)
        if report["status"] != "AVAILABLE":
            self.assertEqual(receipt["status"], "UNKNOWN")
            self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
            return
        self.assertEqual(receipt["status"], "FAILED")
        self.assertEqual(receipt["compile"]["status"], "FAILED")
        self.assertNotEqual(receipt["compile"]["returncode"], 0)
        self.assertTrue(receipt["compile"]["stderr"].strip())
        self.assertEqual(receipt["run"]["status"], "NOT_RUN")

    def test_primitive_wrapper_overload_and_generic_mismatches_rejected(self):
        self.assertEqual(lookup_java_type("int")["kind"], "primitive")
        self.assertEqual(lookup_java_type("Integer")["kind"], "wrapper")
        self.assertNotEqual(lookup_java_type("int")["domain"],
                            lookup_java_type("Integer")["domain"])
        methods = [
            {"name": "f", "parameter_types": ["int"], "signature": "f(int)"},
            {"name": "f", "parameter_types": ["Integer"], "signature": "f(Integer)"},
        ]
        caught = self.assert_code("UNKNOWN_OVERLOAD", lambda: resolve_java_overload(
            [methods[1]], ["int"]))
        self.assertEqual(caught.details.get("argument_domains"),
                         ["java:primitive:int"])
        self.assert_code("AMBIGUOUS_OVERLOAD", lambda: resolve_java_overload(
            [methods[0], methods[0]], ["int"]))
        self.assert_code("MISSING_GENERIC_ARGUMENTS",
                         lambda: validate_java_type_ref("List"))
        self.assert_code("INVALID_GENERIC_ARGUMENTS",
                         lambda: validate_java_type_ref("Map<String>"))
        self.assert_code("UNSUPPORTED_JAVA_TYPE",
                         lambda: validate_java_type_ref("List<?>"))
        self.assert_code("UNKNOWN_JAVA_TYPE",
                         lambda: validate_java_type_ref("List<str>"))
        self.assert_code("UNKNOWN_JAVA_TYPE",
                         lambda: lookup_java_type("str"))

    def test_null_throws_resources_and_integer_boundaries_rejected(self):
        missing_throws = {k: v for k, v in method_contract().items()
                          if k != "throws"}
        self.assert_code("MISSING_CONTRACT_FIELD",
                         lambda: validate_java_method_contract(missing_throws))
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
        wrong_order = method_contract(
            resources=[{"name": "a", "type": "AutoCloseable", "owner": "caller"},
                       {"name": "b", "type": "AutoCloseable", "owner": "caller"}],
            close_order=["a", "b"])
        self.assert_code("INVALID_RESOURCE_ORDER",
                         lambda: validate_java_method_contract(wrong_order))
        not_closeable = method_contract(
            resources=[{"name": "a", "type": "String", "owner": "caller"}],
            close_order=["a"])
        self.assert_code("RESOURCE_TYPE_NOT_CLOSEABLE",
                         lambda: validate_java_method_contract(not_closeable))
        overflow = java_checked_add(2 ** 31 - 1, 1)
        self.assertEqual(overflow["status"], "Overflow")
        self.assertIsNone(overflow["value"])
        self.assertIs(overflow["training_eligible"], False)
        wrapped = java_wrapping_add(2 ** 31 - 1, 1)
        self.assertEqual(wrapped["status"], "Wrapped")
        self.assertEqual(wrapped["value"], -(2 ** 31))
        self.assert_code("INVALID_JAVA_INT", lambda: java_checked_add(True, 1))
        self.assert_code("INVALID_JAVA_INT",
                         lambda: java_wrapping_add(2 ** 31, 0))


class JavaSemanticDifferenceRejectionTests(JavaRejectionBase):
    def test_forbidden_java_features_rejected(self):
        cases = [
            ("ANNOTATION_PROCESSING_REQUIRED",
             "class P { @SupportedAnnotationTypes(\"x\") void f() {} }"),
            ("REFLECTION_FORBIDDEN",
             'class R { void f() throws Exception { Class.forName("x"); } }'),
            ("JNI_FORBIDDEN", "class N { native void f(); }"),
            ("JNI_FORBIDDEN",
             "class N { void f() { System.loadLibrary(\"x\"); } }"),
            ("FRAMEWORK_INJECTION_FORBIDDEN",
             "class S { @Autowired Object x; }"),
            ("FRAMEWORK_INJECTION_FORBIDDEN",
             "import org.springframework.context.ApplicationContext;\nclass S {}"),
        ]
        for code, source in cases:
            with self.subTest(code=code):
                caught = self.assert_code(
                    code, lambda s=source: inspect_java_source(s))
                self.assertIn("source_digest", caught.details)

    def test_external_imports_require_explicit_classpath(self):
        source = "import com.example.Lib;\npublic class Main {}"
        caught = self.assert_code("MISSING_CLASSPATH",
                                  lambda: inspect_java_source(source))
        self.assertEqual(caught.details.get("missing_imports"),
                         ["com.example.Lib"])
        with_cp = inspect_java_source(source, classpath=["libs/example.jar"])
        self.assertEqual(with_cp["status"], "INSPECTED")
        self.assertEqual(with_cp["external_imports"], ["com.example.Lib"])
        self.assertIs(with_cp["training_eligible"], False)
        with_jp = inspect_java_source(source, jpms_path=["mods/example"])
        self.assertEqual(with_jp["jpms_path"], ["mods/example"])
        self.assertNotEqual(with_jp["status"], "PASSED")

    def test_build_lock_rejects_processor_release_and_encoding_changes(self):
        self.assert_code("ANNOTATION_PROCESSING_FORBIDDEN",
                         lambda: java_build_config(processor_mode="all"))
        bad = java_snapshot(self.description)
        bad["build_targets"]["java-main"]["java"]["release"] = "17"
        self.assert_code("JAVA_RELEASE_MISMATCH", lambda: select_java(
            self.registry, bad, "src/Main.java", "java-main"))
        self.assert_code("JAVA_ENCODING_MISMATCH",
                         lambda: java_build_config(encoding="UTF-16"))
        bad = java_snapshot(self.description)
        bad["build_targets"]["java-main"]["java"]["encoding"] = "ISO-8859-1"
        self.assert_code("JAVA_ENCODING_MISMATCH", lambda: select_java(
            self.registry, bad, "src/Main.java", "java-main"))
        self.assert_code("JAVA_ENCODING_MISMATCH",
                         lambda: java_build_config_from_mapping({
                             **DEFAULT_JAVA_CONFIG, "encoding": "NO-SUCH-CODEC"}))
        bad_config = {**DEFAULT_JAVA_CONFIG, "encoding": "UTF-16"}
        self.assert_code("JAVA_ENCODING_MISMATCH", lambda: verify_java_unit(
            CLEAN_SOURCE, build_config=bad_config))


class JavaVersionAndToolchainRejectionTests(JavaRejectionBase):
    def test_version_mismatch_rejected_at_profile_selection_and_evidence(self):
        self.assert_code("PROFILE_MISMATCH",
                         lambda: java_profile_description(language_version="17"))
        bad = java_snapshot(self.description)
        bad["build_targets"]["java-main"]["java"]["release"] = "17"
        self.assert_code("JAVA_RELEASE_MISMATCH", lambda: select_java(
            self.registry, bad, "src/Main.java", "java-main"))
        with tempfile.TemporaryDirectory() as tmp:
            javac, java = write_fake_toolchain(
                tmp, FAKE_JAVAC_VERSION, FAKE_JAVA_VERSION)
            wrong = detect_java_toolchain(
                required_major=22, javac_path=str(javac), java_path=str(java))
        self.assertEqual(wrong["status"], "VERSION_MISMATCH")
        self.assertIs(wrong["compatible"], False)
        self.assertIs(wrong["compile_capable"], False)
        receipt = verify_java_unit(CLEAN_SOURCE, toolchain=wrong)
        self.assertEqual(receipt["status"], "UNKNOWN")
        self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
        self.assertEqual(receipt["run"]["status"], "NOT_RUN")
        self.assertIn("version mismatch", receipt["reason"])
        self.assert_never_pass(receipt)
        evidence = java_evidence(self.selection, toolchain=wrong)
        self.assertEqual(evidence["toolchain_status"], "VERSION_MISMATCH")
        self.assertEqual(evidence["verification_status"], "UNKNOWN")
        self.assertIs(evidence["degraded"], True)
        self.assertIs(evidence["training_eligible"], False)
        self.assert_code("INVALID_JAVA_EVIDENCE", lambda: java_evidence(
            self.selection, toolchain=wrong, verification_status="PASSED"))
        self.assert_code("INVALID_JAVA_EVIDENCE", lambda: bind_java_row(
            {"id": "row"}, self.selection, toolchain=wrong,
            verification_status="COMPILED"))

    def test_target_toolchain_label_mismatch_rejected(self):
        bad = java_snapshot(self.description, toolchain_version="javac 17.0.1")
        caught = self.assert_code("JAVA_TOOLCHAIN_MISMATCH", lambda: select_java(
            self.registry, bad, "src/Main.java", "java-main"))
        self.assertIn("17", str(caught.details.get("actual")))
        invalid = java_snapshot(self.description, toolchain_version="not-a-jdk")
        self.assert_code("JAVA_TOOLCHAIN_MISMATCH", lambda: select_java(
            self.registry, invalid, "src/Main.java", "java-main"))
        accepted = java_snapshot(self.description, toolchain_version="JDK 21")
        selected = select_java(
            self.registry, accepted, "src/Main.java", "java-main")
        self.assertEqual(selected.toolchain_version, "JDK 21")
        self.assertEqual(selected.language_version, "21")

    def test_missing_and_partial_toolchain_degrade_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty"
            empty.mkdir()
            missing = detect_java_toolchain(env_path=str(empty))
            only_javac_dir = Path(tmp) / "only-javac"
            only_javac_dir.mkdir()
            javac_only = only_javac_dir / "javac"
            javac_only.write_text("#!/bin/sh\n" + FAKE_JAVAC_VERSION,
                                  encoding="utf-8")
            javac_only.chmod(0o755)
            partial_javac = detect_java_toolchain(env_path=str(only_javac_dir))
            only_java_dir = Path(tmp) / "only-java"
            only_java_dir.mkdir()
            java_only = only_java_dir / "java"
            java_only.write_text("#!/bin/sh\n" + FAKE_JAVA_VERSION,
                                 encoding="utf-8")
            java_only.chmod(0o755)
            partial_java = detect_java_toolchain(env_path=str(only_java_dir))
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertIs(missing["available"], False)
        self.assertIs(missing["compatible"], False)
        self.assertIn("missing toolchain", missing["reason"])
        self.assertIsNone(missing["javac_path"])
        self.assertIsNone(missing["java_path"])
        self.assertEqual(partial_javac["status"], "UNKNOWN")
        self.assertEqual(partial_javac["javac_path"], str(javac_only))
        self.assertIsNone(partial_javac["java_path"])
        self.assertIn("java", partial_javac["reason"])
        self.assertEqual(partial_java["status"], "UNKNOWN")
        self.assertIsNone(partial_java["javac_path"])
        self.assertEqual(partial_java["java_path"], str(java_only))
        self.assertIn("javac", partial_java["reason"])
        receipt = verify_java_unit(CLEAN_SOURCE, toolchain=missing)
        self.assertEqual(receipt["status"], "UNKNOWN")
        self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
        self.assertEqual(receipt["run"]["status"], "NOT_RUN")
        self.assertEqual(receipt["tests"]["status"], "NOT_RUN")
        self.assertIn("missing toolchain", receipt["reason"])
        self.assert_never_pass(receipt)
        evidence = java_evidence(self.selection, toolchain=missing)
        self.assertEqual(evidence["toolchain_status"], "UNKNOWN")
        self.assertEqual(evidence["verification_status"], "UNKNOWN")
        self.assertIs(evidence["degraded"], True)
        self.assertEqual(evidence["semantic_checks"][0]["code"], "JA.TOOLCHAIN")
        self.assertEqual(evidence["semantic_checks"][0]["status"], "UNKNOWN")
        bound = bind_java_row({"id": "missing"}, self.selection,
                              toolchain=missing)
        self.assertIs(bound["training_eligible"], False)
        self.assertIsNone(validate_java_row_binding(bound, self.selection))

    def test_forged_available_toolchain_reports_rejected(self):
        cases = [
            ("javac_path", None),
            ("java_path", None),
            ("compatible", False),
            ("javac_major", 17),
            ("java_major", 17),
            ("required_major", 17),
            ("compile_capable", False),
            ("run_capable", False),
        ]
        for field, value in cases:
            with self.subTest(field=field):
                forged = available_toolchain()
                forged[field] = value
                self.assert_code("INVALID_TOOLCHAIN_EVIDENCE",
                                 lambda f=forged: verify_java_unit(
                                     CLEAN_SOURCE, toolchain=f))
                self.assert_code("INVALID_TOOLCHAIN_EVIDENCE",
                                 lambda f=forged: java_evidence(
                                     self.selection, toolchain=f))
        contradictory = available_toolchain()
        contradictory.update({"status": "UNKNOWN", "compatible": True})
        self.assert_code("INVALID_TOOLCHAIN_EVIDENCE",
                         lambda: verify_java_unit(
                             CLEAN_SOURCE, toolchain=contradictory))
        bad_status = available_toolchain()
        bad_status["status"] = "PASSED"
        self.assert_code("INVALID_TOOLCHAIN_EVIDENCE",
                         lambda: verify_java_unit(
                             CLEAN_SOURCE, toolchain=bad_status))

    def test_probe_failure_and_invalid_toolchain_output_degrade_unknown(self):
        bodies = [
            ('if [ "$1" = "-version" ]; then echo broken >&2; exit 1; fi\nexit 0\n'),
            ('if [ "$1" = "-version" ]; then echo "not a version"; exit 0; fi\nexit 0\n'),
            ("if [ \"$1\" = \"-version\" ]; then printf '\\377\\377\\n' >&2; exit 0; fi\nexit 0\n"),
        ]
        for index, body in enumerate(bodies):
            with self.subTest(case=index), tempfile.TemporaryDirectory() as tmp:
                javac, java = write_fake_toolchain(
                    tmp, body, FAKE_JAVA_VERSION)
                report = detect_java_toolchain(
                    javac_path=str(javac), java_path=str(java))
                self.assertEqual(report["status"], "UNKNOWN")
                self.assertIs(report["available"], False)
                self.assertIs(report["compatible"], False)
                self.assertTrue(report["reason"].strip())
                receipt = verify_java_unit(CLEAN_SOURCE, toolchain=report)
                self.assertEqual(receipt["status"], "UNKNOWN")
                self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
                self.assert_never_pass(receipt)
        with tempfile.TemporaryDirectory() as tmp:
            javac, java = write_fake_toolchain(
                tmp,
                'if [ "$1" = "-version" ]; then sleep 2; exit 0; fi\nexit 0\n',
                FAKE_JAVA_VERSION)
            timed_out = detect_java_toolchain(
                javac_path=str(javac), java_path=str(java), timeout_seconds=0.1)
        self.assertEqual(timed_out["status"], "UNKNOWN")
        self.assertIn("probe", timed_out["reason"])
        with tempfile.TemporaryDirectory() as tmp:
            javac_body = (
                FAKE_JAVAC_VERSION
                + "printf '\\377\\377\\n' >&2\nexit 0\n"
            )
            javac, java = write_fake_toolchain(
                tmp, javac_body, FAKE_JAVA_VERSION)
            report = detect_java_toolchain(
                javac_path=str(javac), java_path=str(java))
            self.assertEqual(report["status"], "AVAILABLE")
            receipt = verify_java_unit(CLEAN_SOURCE, toolchain=report)
        self.assertEqual(receipt["status"], "UNKNOWN")
        self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
        self.assertEqual(receipt["run"]["status"], "NOT_RUN")
        self.assert_never_pass(receipt)

    def test_compile_failure_empty_output_and_failed_run_never_pass(self):
        failing_javac = (
            FAKE_JAVAC_VERSION
            + 'echo "error: cannot find symbol" >&2\nexit 1\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            javac, java = write_fake_toolchain(
                tmp, failing_javac, FAKE_JAVA_VERSION)
            report = detect_java_toolchain(
                javac_path=str(javac), java_path=str(java))
            receipt = verify_java_unit(
                CLEAN_SOURCE, main_class="Main", toolchain=report)
        self.assertEqual(receipt["status"], "FAILED")
        self.assertEqual(receipt["compile"]["status"], "FAILED")
        self.assertEqual(receipt["compile"]["returncode"], 1)
        self.assertIn("cannot find symbol", receipt["compile"]["stderr"])
        self.assertEqual(receipt["run"]["status"], "NOT_RUN")
        self.assert_never_pass(receipt)
        with tempfile.TemporaryDirectory() as tmp:
            javac, java = write_fake_toolchain(
                tmp, FAKE_JAVAC_VERSION + "exit 0\n", FAKE_JAVA_VERSION)
            report = detect_java_toolchain(
                javac_path=str(javac), java_path=str(java))
            receipt = verify_java_unit(
                CLEAN_SOURCE, main_class="Main", toolchain=report)
        self.assertEqual(receipt["status"], "UNKNOWN")
        self.assertIn("produced no class files", receipt["reason"])
        self.assertEqual(receipt["compile"]["status"], "UNKNOWN")
        self.assertEqual(receipt["run"]["status"], "NOT_RUN")
        self.assert_never_pass(receipt)
        failing_java = (
            FAKE_JAVA_VERSION + 'echo "runtime boom" >&2\nexit 2\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            javac, java = write_fake_toolchain(
                tmp, FAKE_JAVAC_VERSION + FAKE_COMPILE_OK, failing_java)
            report = detect_java_toolchain(
                javac_path=str(javac), java_path=str(java))
            receipt = verify_java_unit(
                CLEAN_SOURCE, main_class="Main", toolchain=report)
            self.assertEqual(report["status"], "AVAILABLE")
            no_junit = verify_java_unit(
                CLEAN_SOURCE, test_class="MainTest", toolchain=report)
        self.assertEqual(receipt["status"], "FAILED")
        self.assertEqual(receipt["compile"]["status"], "PASSED")
        self.assertEqual(receipt["run"]["status"], "FAILED")
        self.assertEqual(receipt["run"]["returncode"], 2)
        self.assert_never_pass(receipt)
        self.assertEqual(no_junit["status"], "UNKNOWN")
        self.assertEqual(no_junit["compile"]["status"], "PASSED")
        self.assertEqual(no_junit["tests"]["status"], "UNKNOWN")
        self.assertIn("JUnit launcher jar", no_junit["reason"])
        self.assert_never_pass(no_junit)

    def test_invalid_timeout_values_rejected(self):
        for value in (0, -1, float("nan"), float("inf"), True, "30"):
            with self.subTest(value=value):
                self.assert_code("INVALID_FIELD", lambda v=value: verify_java_unit(
                    CLEAN_SOURCE, timeout_seconds=v))
                self.assert_code("INVALID_FIELD",
                                 lambda v=value: detect_java_toolchain(
                                     timeout_seconds=v))


class JavaIllegalInputRejectionTests(JavaRejectionBase):
    def test_empty_whitespace_and_non_text_source_rejected(self):
        for value in ("", " \n\t\r\n"):
            with self.subTest(value=repr(value)):
                self.assert_code("EMPTY_SOURCE",
                                 lambda v=value: inspect_java_source(v))
                self.assert_code("EMPTY_SOURCE",
                                 lambda v=value: verify_java_unit(v))
        for value in (b"public class A {}", None, 123):
            with self.subTest(value_type=type(value).__name__):
                self.assert_code("INVALID_FIELD",
                                 lambda v=value: inspect_java_source(v))
                self.assert_code("INVALID_FIELD",
                                 lambda v=value: verify_java_unit(v))

    def test_oversized_source_rejected_with_explicit_limit(self):
        source = "public class Huge {" + " " * DEFAULT_MAX_SOURCE_BYTES + "}"
        caught = self.assert_code("JAVA_SOURCE_TOO_LARGE",
                                  lambda: inspect_java_source(source))
        self.assertEqual(caught.details.get("max_source_bytes"),
                         DEFAULT_MAX_SOURCE_BYTES)
        self.assertGreater(caught.details.get("actual_bytes"),
                           DEFAULT_MAX_SOURCE_BYTES)
        self.assert_code("JAVA_SOURCE_TOO_LARGE",
                         lambda: verify_java_unit(source))
        self.assert_code("JAVA_SOURCE_TOO_LARGE", lambda: verify_java_unit(
            CLEAN_SOURCE, max_source_bytes=8))
        self.assert_code("JAVA_SOURCE_TOO_LARGE", lambda: inspect_java_source(
            CLEAN_SOURCE, max_source_bytes=8))
        accented = 'public class A { String s = "é"; }'
        self.assert_code("JAVA_SOURCE_TOO_LARGE", lambda: inspect_java_source(
            accented, max_source_bytes=len(accented)))
        small = inspect_java_source(CLEAN_SOURCE, max_source_bytes=1024)
        self.assertEqual(small["status"], "INSPECTED")
        self.assertIs(small["training_eligible"], False)
        for bad in (0, -1, True, "10", None):
            with self.subTest(max_source_bytes=bad):
                self.assert_code("INVALID_FIELD", lambda b=bad: inspect_java_source(
                    CLEAN_SOURCE, max_source_bytes=b))

    def test_source_and_encoding_anomalies_rejected(self):
        surrogate = 'public class A { String s = "' + chr(0xD800) + '"; }'
        self.assert_code("INVALID_SOURCE_ENCODING",
                         lambda: inspect_java_source(surrogate))
        self.assert_code("INVALID_SOURCE_ENCODING",
                         lambda: verify_java_unit(surrogate))
        self.assert_code("INVALID_FIELD",
                         lambda: inspect_java_source("class A {}\x00"))
        self.assert_code("INVALID_FIELD",
                         lambda: inspect_java_source("class A {}", imports=["bad\x00"]))
        with tempfile.TemporaryDirectory() as tmp:
            bad_utf8 = Path(tmp) / "bad-utf8.json"
            bad_utf8.write_bytes(b'{"id":"java-21","note":"\xff"}')
            self.assert_code("INVALID_FIELD", lambda: java_profile_description(
                rules_path=bad_utf8))
            empty = Path(tmp) / "empty.json"
            empty.write_bytes(b"")
            self.assert_code("INVALID_FIELD", lambda: java_profile_description(
                rules_path=empty))

    def test_invalid_source_names_class_names_and_paths_rejected(self):
        toolchain = unknown_toolchain()
        for name in ("Main.txt", "../Main.java", "a/b.java", "a\\b.java",
                     "a\x00.java", "a\n.java"):
            with self.subTest(source_name=name):
                self.assert_code("INVALID_FIELD", lambda n=name: verify_java_unit(
                    CLEAN_SOURCE, source_name=n, toolchain=toolchain))
        for main_class in ("", "1Bad", "a/b", "A\n"):
            with self.subTest(main_class=main_class):
                self.assert_code("INVALID_FIELD", lambda c=main_class: verify_java_unit(
                    CLEAN_SOURCE, main_class=c, toolchain=toolchain))
        self.assert_code("INVALID_FIELD", lambda: java_build_config(
            classpath=["libs/a\x00.jar"]))
        bad_config = {**DEFAULT_JAVA_CONFIG, "classpath": ["libs/a\x00.jar"]}
        self.assert_code("INVALID_FIELD", lambda: verify_java_unit(
            CLEAN_SOURCE, build_config=bad_config))
        with tempfile.TemporaryDirectory() as tmp:
            report = detect_java_toolchain(
                javac_path="bad\x00path", java_path="bad\x00path",
                env_path=tmp)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertIs(report["training_eligible"], False)

    def test_invalid_rules_files_rejected(self):
        raw_cases = [
            (b"", "INVALID_FIELD"),
            (b"\xff\xfe\x00", "INVALID_FIELD"),
            (b"[]", "INVALID_FIELD"),
            (b'{"id":"a","id":"b"}', "INVALID_FIELD"),
            (b'{"id":"a","revision":1,"n":NaN}', "INVALID_FIELD"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for index, (raw, code) in enumerate(raw_cases):
                path = Path(tmp) / f"rules-{index}.json"
                path.write_bytes(raw)
                self.assert_code(code, lambda p=path: java_profile_description(
                    rules_path=p))


class JavaCrossLanguageAndBindingRejectionTests(JavaRejectionBase):
    def _python_selection(self):
        register_python_profile(self.registry)
        python_desc = python_profile_description()
        target = {
            "paths": ["pkg/a.py"],
            "profile_id": python_desc.profile_id,
            "revision": python_desc.revision,
            "language": python_desc.language,
            "language_version": python_desc.language_version,
            "toolchain_version": "CPython 3.12.16",
            "dependency_digest": "d" * 64,
            "build_digest": "3" * 64,
            "rules_digest": python_desc.rules_digest,
            "scope_ref": "scope:py",
            "build_ref": "manifest:py",
            "evidence_refs": ["manifest:py"],
        }
        snapshot = snapshot_with_targets({"py-test": target})
        return snapshot, self.registry.select(
            snapshot, "pkg/a.py", "py-test")

    def test_no_python_fallback_on_types_selection_and_bindings(self):
        python_snapshot, python_selection = self._python_selection()
        self.assertEqual(python_selection.language, "Python")
        caught = self.assert_code("LANGUAGE_CONFLICT", lambda: select_java(
            self.registry, python_snapshot, "pkg/a.py", "py-test"))
        self.assertEqual(caught.details.get("selected_language"), "Python")
        self.assert_code("LANGUAGE_CONFLICT", lambda: select_java(
            self.registry, self.snapshot, "src/Main.java", "java-main", "Python"))
        self.assert_code("LANGUAGE_CONFLICT", lambda: java_evidence(
            python_selection, toolchain=unknown_toolchain()))
        self.assert_code("LANGUAGE_CONFLICT", lambda: bind_java_row(
            {"id": "py-row"}, python_selection, toolchain=unknown_toolchain()))
        python_bound = bind_row({"id": "py-row"}, python_selection)
        self.assert_code("LANGUAGE_CONFLICT", lambda: validate_java_row_binding(
            python_bound, python_selection))
        self.assert_code("LANGUAGE_CONFLICT", lambda: validate_java_batch(
            [python_bound], python_selection))
        self.assert_code("MISSING_JAVA_EVIDENCE",
                         lambda: validate_java_batch([python_bound]))
        self.assert_code("UNKNOWN_JAVA_TYPE", lambda: lookup_java_type("str"))
        self.assert_code("UNKNOWN_JAVA_TYPE", lambda: validate_java_type_ref(
            "List<str>"))

    def test_forged_pass_and_training_flag_rejected_in_evidence_and_binding(self):
        bound = bind_java_row({"id": "row-1"}, self.selection,
                              toolchain=unknown_toolchain())
        self.assertIs(bound["training_eligible"], False)
        self.assertIs(self.selection.to_dict()["training_eligible"], False)
        self.assertIsNone(validate_java_row_binding(bound, self.selection))
        for status in ("COMPILED", "PASSED", "FAILED"):
            with self.subTest(verification_status=status):
                self.assert_code("INVALID_JAVA_EVIDENCE", lambda s=status: java_evidence(
                    self.selection, toolchain=unknown_toolchain(),
                    verification_status=s))
                self.assert_code("INVALID_JAVA_EVIDENCE", lambda s=status: bind_java_row(
                    {"id": "row"}, self.selection, toolchain=unknown_toolchain(),
                    verification_status=s))
        tamper_cases = [
            ("verification_status", "PASSED"),
            ("training_eligible", True),
            ("language", "Python"),
            ("toolchain_compatible", True),
            ("source_digest", "bad"),
            ("profile_ref", "pForged"),
        ]
        for field, value in tamper_cases:
            with self.subTest(field=field):
                tampered = copy.deepcopy(bound)
                tampered[JAVA_EVIDENCE_FIELD][field] = value
                self.assert_code("INVALID_JAVA_EVIDENCE",
                                 lambda t=tampered: validate_java_row_binding(
                                     t, self.selection))
        for checks in ([], [{"code": "JA.TYPE", "status": "PASS",
                             "reason": "forged"}],
                       [{"code": "JA.TYPE", "status": "PASSED", "reason": ""}]):
            with self.subTest(semantic_checks=checks):
                tampered = copy.deepcopy(bound)
                tampered[JAVA_EVIDENCE_FIELD]["semantic_checks"] = checks
                self.assert_code("INVALID_JAVA_EVIDENCE",
                                 lambda t=tampered: validate_java_row_binding(
                                     t, self.selection))
        tampered_binding = copy.deepcopy(bound)
        tampered_binding[BINDING_FIELD]["profile_ref"] = "pForged"
        self.assert_code("BINDING_MISMATCH", lambda: validate_java_row_binding(
            tampered_binding, self.selection))
        missing_evidence = bind_row({"id": "row"}, self.selection)
        self.assert_code("MISSING_JAVA_EVIDENCE",
                         lambda: validate_java_row_binding(
                             missing_evidence, self.selection))

    def test_unknown_batch_keeps_false_training_flag(self):
        rows = [bind_java_row({"id": f"row-{index}"}, self.selection,
                              toolchain=unknown_toolchain()) for index in range(2)]
        self.assertIsNone(validate_java_batch(rows))
        self.assertIsNone(validate_java_batch(rows, self.selection))
        for row in rows:
            self.assertIs(row["training_eligible"], False)
            self.assertEqual(row[JAVA_EVIDENCE_FIELD]["verification_status"],
                             "UNKNOWN")
            self.assertIs(row[JAVA_EVIDENCE_FIELD]["training_eligible"], False)


if __name__ == "__main__":
    unittest.main()
