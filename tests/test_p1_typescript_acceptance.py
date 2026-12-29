"""Independent literal oracles for the P1-04d TypeScript acceptance fixtures."""
import os
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_factory import ts1_6_acceptance as ts


class AcceptanceChecks:
    @classmethod
    def setUpClass(cls):
        cls.result = ts.check_acceptance(cls.case_id)

    def assert_positives(self, expected):
        self.assertEqual(self.result.status, "pass", self.result.execution_error)
        for candidate in ("reference", "alternative"):
            with self.subTest(candidate=candidate):
                self.assertEqual(self.result.observations[candidate], expected)
                self.assertEqual(self.result.violations[candidate], ())
        self.assertIs(self.result.training_eligible, False)
        self.assertIs(self.result.formal_export_enabled, False)

    def assert_variant(self, expected, violations):
        self.assertIsNone(self.result.execution_error)
        self.assertEqual(self.result.observations["variant"], expected)
        self.assertEqual(self.result.violations["variant"], violations)

    def assert_removed(self, kind, evidence, obligations):
        self.assertEqual(ts.CASES[self.case_id].evidence.kind, kind)
        with patch.object(ts, "_observe", side_effect=AssertionError("missing evidence must block execution")):
            result = ts.check_acceptance(self.case_id, removed_evidence={evidence})
        self.assertEqual(result.case_id, self.case_id)
        self.assertEqual(result.status, "pending")
        self.assertEqual(result.removed_evidence, (evidence,))
        self.assertEqual(result.missing_tools, ())
        self.assertEqual(result.observations, {})
        self.assertEqual(result.violations, {})
        self.assertIs(result.training_eligible, False)
        self.assertIs(result.formal_export_enabled, False)
        self.assert_obligations(result, obligations)
        self.assertEqual(result.handoff["terms"], obligations)

    def assert_obligations(self, result, obligations):
        handoff = result.handoff
        self.assertEqual(handoff["schema"], "lw_handoff_01")
        self.assertEqual(handoff["return"], "outcome")
        self.assertIs(handoff["require_fidelity"], True)
        self.assertEqual(handoff["steps"][0]["checks"], list(obligations))
        self.assertEqual({key: handoff["terms"][key] for key in obligations}, obligations)


class TS1Tests(AcceptanceChecks, unittest.TestCase):
    case_id = "TS1"

    def test_positive_four_property_states(self):
        self.assert_positives({"absent": "missing", "own_undefined": "undefined", "null": "null", "zero": "zero"})

    def test_loose_null_variant_merges_three_states(self):
        self.assert_variant(
            {"absent": "nullish", "own_undefined": "nullish", "null": "nullish", "zero": "zero"},
            ("absent", "null", "own_undefined"),
        )

    def test_missing_input_declaration(self):
        self.assert_removed(
            "F", "input-declaration",
            {"obligation1": "声明显式允许 undefined", "obligation2": "保留 own 属性义务"},
        )


class TS2Tests(AcceptanceChecks, unittest.TestCase):
    case_id = "TS2"

    def test_positive_nullish_default(self):
        self.assert_positives({"zero": 0, "null": 9})

    def test_logical_or_variant_overwrites_zero(self):
        self.assert_variant({"zero": 9, "null": 9}, ("zero",))

    def test_missing_default_condition(self):
        self.assert_removed("R", "default-condition", {"obligation1": "传 nullish 规则"})


class TS3Tests(AcceptanceChecks, unittest.TestCase):
    case_id = "TS3"

    def test_positive_exact_number_at_safe_boundary(self):
        self.assert_positives({
            "overflow": {"error": "RangeError"},
            "boundary": {"value": 9007199254740991, "type": "number"},
        })

    def test_finite_variant_accepts_unsafe_number(self):
        self.assert_variant({
            "overflow": {"value": 9007199254740992, "type": "number"},
            "boundary": {"value": 9007199254740991, "type": "number"},
        }, ("overflow",))

    def test_missing_precision_policy(self):
        self.assert_removed("R", "precision-policy", {"obligation1": "不得私换 bigint 返回类型"})


class TS4Tests(AcceptanceChecks, unittest.TestCase):
    case_id = "TS4"

    def test_positive_sorted_copy_preserves_both_references(self):
        self.assert_positives({"sorted": [1, 2], "new_array": True, "original": [2, 1], "alias": [2, 1]})

    def test_cast_variant_sorts_the_shared_array_in_place(self):
        self.assert_variant(
            {"sorted": [1, 2], "new_array": False, "original": [1, 2], "alias": [1, 2]},
            ("alias", "new_array", "original"),
        )

    def test_missing_write_constraint(self):
        self.assert_removed("R", "write-constraint", {"obligation1": "只读类型不能代替效果测试"})


class TS5Tests(AcceptanceChecks, unittest.TestCase):
    case_id = "TS5"

    def test_positive_covers_both_declared_branches(self):
        self.assert_positives({"failure_code_zero": "failure", "success": "success"})
        self.assert_obligations(self.result, {"obligation1": "查回声明", "obligation2": "核对分支覆盖"})
        self.assertEqual(self.result.handoff["terms"]["evidence"], "联合的两个分支以 ok:boolean 字面量区分")

    def test_code_truthiness_variant_mislabels_failure(self):
        self.assert_variant({"failure_code_zero": "success", "success": "success"}, ("failure_code_zero",))

    def test_missing_union_declaration(self):
        self.assert_removed(
            "F", "union-declaration", {"obligation1": "查回声明", "obligation2": "核对分支覆盖"},
        )


class TS6Tests(AcceptanceChecks, unittest.TestCase):
    case_id = "TS6"

    def test_positive_compiler_and_node_resolve_the_same_implementation(self):
        self.assert_positives({
            "compiled": True,
            "compile_target": "expected.ts",
            "runtime_target": "expected.js",
            "same_implementation": True,
            "marker": "expected",
        })

    def test_wrong_module_compiles_but_runtime_returns_wrong_marker(self):
        self.assert_variant({
            "compiled": True,
            "compile_target": "expected.ts",
            "runtime_target": "wrong.js",
            "same_implementation": False,
            "marker": "wrong",
        }, ("marker", "runtime_target", "same_implementation"))

    def test_missing_module_config(self):
        self.assert_removed(
            "F", "module-config",
            {"obligation1": "核对项目路径别名与真实运行入口", "obligation2": "若仅缺 Node 为 T，不能记业务失败"},
        )

    def test_only_missing_node_is_tool_evidence_pending(self):
        with patch.object(ts, "_observe", side_effect=AssertionError("missing Node must block execution")):
            result = ts.check_acceptance("TS6", toolchain=ts.Toolchain(tsc="tsc", node=None))
        self.assertEqual(result.status, "pending")
        self.assertEqual(result.removed_evidence, ())
        self.assertEqual(result.missing_tools, ("T:Node",))
        self.assertIsNone(result.execution_error)
        self.assertEqual(result.observations, {})
        self.assertEqual(result.violations, {})
        self.assert_obligations(
            result,
            {"obligation1": "核对项目路径别名与真实运行入口", "obligation2": "若仅缺 Node 为 T，不能记业务失败"},
        )


class ToolchainDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        probe = ts.probe_typescript_toolchain()
        if probe.get("status") != "AVAILABLE":
            raise AssertionError(f"expected working TS toolchain: {probe}")
        cls.probe = probe

    def _link_tools(self, bin_dir: Path):
        bin_dir.mkdir(parents=True)
        for name, tool in (("node", "node"), ("tsc", "typescript")):
            (bin_dir / name).symlink_to(Path(self.probe["tools"][tool]["binary"]).resolve())
        return bin_dir

    def test_path_without_toolchain_discovers_nvm_node22_tsc5(self):
        with TemporaryDirectory(prefix="ts-nvm-") as home, TemporaryDirectory(prefix="ts-path-") as empty:
            nvm_bin = self._link_tools(
                Path(home) / ".nvm" / "versions" / "node" / "v22.0.0" / "bin")
            with patch.dict(
                os.environ,
                {"PATH": empty, "HOME": home, "NVM_BIN": "", "NVM_DIR": ""},
                clear=True,
            ):
                self.assertIsNone(shutil.which("tsc"))
                self.assertIsNone(shutil.which("node"))
                tools = ts.discover_toolchain()
                self.assertEqual(Path(tools.tsc).parent, nvm_bin)
                self.assertEqual(Path(tools.node).parent, nvm_bin)
                with patch.object(ts, "_observe", wraps=ts._observe) as observe:
                    result = ts.check_acceptance("TS1")
                self.assertEqual(observe.call_count, 1)
        self.assertEqual(result.status, "pass", result.execution_error)
        self.assertEqual(result.missing_tools, ())
        self.assertEqual(set(result.observations), set(ts.CANDIDATES))
        self.assertEqual(result.observations["reference"], ts.CASES["TS1"].expected)
        self.assertIs(result.training_eligible, False)
        self.assertIs(result.formal_export_enabled, False)

    def test_nvm_bin_is_used_when_path_is_empty(self):
        with TemporaryDirectory(prefix="ts-nvmbin-") as root, TemporaryDirectory(
                prefix="ts-home-") as home, TemporaryDirectory(prefix="ts-path-") as empty:
            bin_dir = self._link_tools(Path(root) / "bin")
            with patch.dict(
                os.environ,
                {"PATH": empty, "HOME": home, "NVM_BIN": str(bin_dir), "NVM_DIR": ""},
                clear=True,
            ):
                self.assertIsNone(shutil.which("tsc"))
                tools = ts.discover_toolchain()
                self.assertEqual(Path(tools.tsc).parent, bin_dir)
                self.assertEqual(Path(tools.node).parent, bin_dir)

    def test_missing_toolchain_is_pending_with_explicit_missing_tools(self):
        with TemporaryDirectory(prefix="ts-home-") as home, TemporaryDirectory(prefix="ts-path-") as empty:
            with patch.dict(
                os.environ,
                {"PATH": empty, "HOME": home, "NVM_BIN": "", "NVM_DIR": ""},
                clear=True,
            ), patch.object(ts, "_observe", side_effect=AssertionError(
                    "missing tools must block execution")):
                self.assertIsNone(shutil.which("tsc"))
                self.assertIsNone(shutil.which("node"))
                self.assertEqual(ts.discover_toolchain(), ts.Toolchain(None, None))
                result = ts.check_acceptance("TS1")
        self.assertEqual(result.status, "pending")
        self.assertEqual(result.missing_tools, ("T:tsc", "T:Node"))
        self.assertEqual(result.removed_evidence, ())
        self.assertIsNone(result.execution_error)
        self.assertEqual(result.observations, {})
        self.assertEqual(result.violations, {})
        self.assertIs(result.training_eligible, False)
        self.assertIs(result.formal_export_enabled, False)
