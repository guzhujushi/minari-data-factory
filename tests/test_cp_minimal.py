"""Deterministic offline CP minimal-slice acceptance tests."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from data_factory.cp_minimal import (
    CPReject, VERSION, _environment_failure, _run_runner, answer_body_source,
    canonical, classify_function, derive, enforce_same_source_split,
    find_definition, git_show, mask_function, scan_public_files,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "configs" / "cp_minimal_20261221.json"
FIXTURES = ROOT / "tests" / "df_fixtures"


def file_tree(root: Path) -> dict:
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


class CPMinimalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.temp_root = Path(cls.temp.name)
        cls.store_path = ROOT / "data" / "index.sqlite"
        cls.store_before = hashlib.sha256(cls.store_path.read_bytes()).hexdigest() if cls.store_path.exists() else None
        cls.config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        cls.output = cls.temp_root / "bundle-a"
        cls.result = derive(CONFIG_PATH, cls.output, repo_root=ROOT)
        cls.source = git_show(ROOT, cls.config["source"]["commit"], cls.config["source"]["path"])
        _, cls.source_node = find_definition(cls.source, cls.config["source"]["symbol"])
        cls.answer = answer_body_source(cls.source, cls.source_node)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def read_json(self, relative):
        return json.loads((self.output / relative).read_text(encoding="utf-8"))

    def test_derivation_passes_and_is_byte_identical(self):
        self.assertEqual(self.result["status"], "PASS")
        self.assertEqual(self.result["version"], VERSION)
        self.assertIs(self.result["training_eligible"], False)
        self.assertIs(self.result["store_written"], False)
        self.assertEqual(self.result["network_calls"], 0)
        second = self.temp_root / "bundle-b"
        second_result = derive(CONFIG_PATH, second, repo_root=ROOT)
        self.assertEqual(self.result, second_result)
        self.assertEqual(file_tree(self.output), file_tree(second))
        self.assertFalse(any("__pycache__" in path or path.endswith(".pyc")
                             for path in file_tree(self.output)))
        # No volatile temporary path or timestamp is serialized into the bundle.
        for path in self.output.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="ignore")
                self.assertNotIn(str(self.temp_root), text)
        store_after = hashlib.sha256(self.store_path.read_bytes()).hexdigest() if self.store_path.exists() else None
        self.assertEqual(self.store_before, store_after)

    def test_relative_output_path_still_verifies(self):
        relative = Path(os.path.relpath(self.temp_root / "relative-bundle", Path.cwd()))
        result = derive(CONFIG_PATH, relative, repo_root=ROOT)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["environment_failures"], 0)

    def test_public_package_whitelist_and_no_git_directory(self):
        public = self.output / "public"
        self.assertFalse((public / ".git").exists())
        self.assertFalse((self.output / "public" / "private").exists())
        expected = {
            "MANIFEST.json", "PROMPT.md", "PUBLIC_RULES.md", "SOURCE.json",
            "behavior_proto/data/python-3.12.json", "behavior_proto/profile.py",
        }
        actual = set(file_tree(public))
        self.assertEqual(actual, expected)
        manifest = self.read_json("public/MANIFEST.json")
        self.assertEqual(set(manifest["files"]), expected - {"MANIFEST.json"})
        for rel, meta in manifest["files"].items():
            raw = (public / rel).read_bytes()
            self.assertEqual(meta["bytes"], len(raw))
            self.assertEqual(meta["sha256"], hashlib.sha256(raw).hexdigest())
        prompt = (public / "PROMPT.md").read_text(encoding="utf-8")
        expected_prompt = self.config["public"]["prompt_template"].format(
            path_symbol="behavior_proto/profile.py::join_type",
            public_rules_ref=self.config["public"]["rules_ref"],
            scope=self.config["scope"])
        self.assertIn(expected_prompt, prompt)
        source = self.read_json("public/SOURCE.json")
        self.assertEqual(source["commit"], self.config["source"]["commit"])
        self.assertEqual(source["path"], self.config["source"]["path"])
        self.assertEqual(source["symbol"], self.config["source"]["symbol"])
        self.assertNotIn("answer", source)
        self.assertNotIn("body_sha256", source)
        # The public package contains no original body, no hidden cases, no canary.
        private_manifest = self.read_json("private/PRIVATE_MANIFEST.json")
        for rel in actual:
            text = (public / rel).read_text(encoding="utf-8", errors="ignore")
            self.assertNotIn(private_manifest["canary"], text)
            self.assertNotIn(self.answer, text)
        self.assertNotIn("hidden_cases", {p.name for p in public.rglob("*")})

    def test_masked_target_imports_and_fails_at_call(self):
        public = self.output / "public"
        script = (
            "import importlib, inspect, json, sys\n"
            "root, modname, symbol = sys.argv[1:4]\n"
            "sys.path.insert(0, root)\n"
            "module = importlib.import_module(modname)\n"
            "target = getattr(module, symbol)\n"
            "out = {'file': str(module.__file__), 'signature': str(inspect.signature(target)),\n"
            "       'docstring': inspect.getdoc(target), 'decorators': 0}\n"
            "try:\n"
            "    target({'builtin': 'int'}, {'builtin': 'int'})\n"
            "except Exception as error:\n"
            "    out['error'] = type(error).__name__\n"
            "    out['message'] = str(error)\n"
            "print(json.dumps(out, sort_keys=True))\n"
        )
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        process = subprocess.run(
            [sys.executable, "-B", "-c", script, str(public),
             self.config["source"]["module"], self.config["source"]["symbol"]],
            cwd=str(self.temp_root), env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        observed = json.loads(process.stdout)
        self.assertEqual(observed["error"], "NotImplementedError")
        self.assertIn(self.config["source"]["mask_marker"], observed["message"])
        self.assertEqual(observed["signature"], "(left, right)")
        self.assertEqual(observed["docstring"], "Least known outer type using only the existing type grammar.")
        self.assertTrue(Path(observed["file"]).resolve().is_relative_to(public.resolve()))

    def test_selection_records_skips_callers_tests_and_lineage(self):
        selection = self.read_json("selection.json")
        reasons = {row["reason"] for row in selection["skipped"]}
        self.assertEqual(reasons, {"pure_forwarding", "constant", "generated"})
        self.assertGreaterEqual(selection["callers"] and len(selection["callers"]), 3)
        self.assertTrue(all(not row["path"].startswith("tests/") for row in selection["callers"]))
        self.assertEqual(
            {row["path"] for row in selection["behavior_tests"]},
            {"tests/test_p1_type_system.py", "tests/test_semantic_kernel_v03.py"},
        )
        lineage = self.read_json("lineage.json")
        self.assertEqual(len(lineage["evolution_chain"]), 2)
        self.assertTrue(lineage["pinned_matches_chain_tip"])
        self.assertEqual(lineage["group"], self.result["lineage_group"])
        self.assertEqual(selection["split"]["status"], "ACCEPTED")

    def test_private_grading_reachability_and_error_variant(self):
        verification = self.read_json("verification.json")
        self.assertEqual(verification["status"], "PASS")
        self.assertTrue(verification["original"]["passed"])
        self.assertTrue(verification["masked"]["imported"])
        self.assertTrue(verification["masked"]["expected_failure"])
        self.assertTrue(verification["restored"]["passed"])
        self.assertEqual(verification["environment_failures"], [])
        variant = verification["error_variant"]
        self.assertTrue(variant["detected"])
        self.assertEqual(variant["replacement_occurrences"], 1)
        self.assertEqual(variant["rule_id"], "R8")
        self.assertEqual(variant["detected_by_rules"], ["R8"])
        self.assertEqual([row["id"] for row in variant["failed_cases"]], ["T20_generator_send_mismatch"])
        self.assertFalse(variant["business_test_unittest"]["passed"])
        self.assertTrue(all(row["status"] == "REACHABLE" for row in verification["reachability"].values()))
        grading = self.read_json("private/GRADING.json")
        self.assertEqual(len(grading["items"]), len(self.config["public"]["rules"]))
        for item in grading["items"]:
            self.assertTrue(item["required"])
            self.assertTrue(item["hidden_tests"])
            self.assertTrue(item["public_basis"])
            self.assertEqual(item["reachability"]["status"], "REACHABLE")
            self.assertTrue(any(row["path"] == "public/PUBLIC_RULES.md" for row in item["public_basis"]))
        private_manifest = self.read_json("private/PRIVATE_MANIFEST.json")
        self.assertTrue(private_manifest["canary"].startswith("dfcp-canary-"))
        self.assertIs(private_manifest["training_eligible"], False)
        blind = (self.output / "private" / "BLIND_REVIEW.md").read_text(encoding="utf-8")
        self.assertIn("不是独立人工盲审", blind)
        self.assertIn("`relaxed`", blind)
        self.assertIn("`isolated`", blind)

    def test_leak_scan_range_and_detectors(self):
        report = self.read_json("leak_scan.json")
        self.assertEqual(report["status"], "CLEAN")
        self.assertEqual(report["hits"], [])
        self.assertEqual(report["scan_range"]["file_count"], 6)
        threshold = report["thresholds"]["effective_token_clone_min_run"]
        self.assertLess(report["thresholds"]["max_normalized_run_observed"], threshold)
        answer = "def f(x):\n    return x + 1\n"
        clean = scan_public_files({"ok.py": b"value = 2\n"}, original_answer=answer, canary="dfcp-canary-x")
        self.assertEqual(clean["status"], "CLEAN")
        exact = scan_public_files({"leak.py": answer.encode()}, original_answer=answer,
                                  canary="dfcp-canary-x")
        self.assertIn("original_exact", {row["kind"] for row in exact["hits"]})
        clone = scan_public_files({"leak.py": b"def g(y):\n    return y + 1\n"},
                                  original_answer=answer, canary="dfcp-canary-x",
                                  token_clone_min_run=8)
        self.assertIn("normalized_token_clone", {row["kind"] for row in clone["hits"]})
        canary = scan_public_files({"leak.py": b"# dfcp-canary-x\n"}, original_answer=answer,
                                   canary="dfcp-canary-x")
        self.assertIn("private_canary", {row["kind"] for row in canary["hits"]})

    def test_bundle_manifest_is_complete(self):
        manifest = self.read_json("bundle_manifest.json")
        actual = {path: hashlib.sha256((self.output / path).read_bytes()).hexdigest()
                  for path in file_tree(self.output) if path != "bundle_manifest.json"}
        listed = {path: meta["sha256"] for path, meta in manifest["files"].items()}
        self.assertEqual(listed, actual)
        self.assertIs(manifest["training_eligible"], False)

    def test_counterexample_fixtures_are_rejected(self):
        # 1. Answer leak: full original body injected into a public candidate is quarantined.
        answer_fixture = json.loads((FIXTURES / "cp_minimal_answer_leak.json").read_text(encoding="utf-8"))
        self.assertEqual(answer_fixture["kind"], "answer_leak")
        def inject_answer(files):
            target = self.config["source"]["path"]
            files[target] = files[target] + b"\n# leaked answer\n" + self.answer.encode("utf-8")
            return files
        leak_out = self.temp_root / "fixture-answer-leak"
        result = derive(CONFIG_PATH, leak_out, repo_root=ROOT, public_transform=inject_answer)
        self.assertEqual(result["status"], "QUARANTINED")
        self.assertFalse((leak_out / "public").exists())
        scan = json.loads((leak_out / "quarantine" / "leak_scan.json").read_text(encoding="utf-8"))
        kinds = {row["kind"] for row in scan["hits"]}
        self.assertIn("original_exact", kinds)
        self.assertIn("normalized_token_clone", kinds)
        # 2. Pure forwarding: candidate rejected by the selection classifier and recorded as skipped.
        pure_fixture = json.loads((FIXTURES / "cp_minimal_pure_forwarding.json").read_text(encoding="utf-8"))
        candidate = pure_fixture["candidate"]
        source = git_show(ROOT, self.config["source"]["commit"], candidate["path"])
        _, node = find_definition(source, candidate["symbol"])
        reason, _ = classify_function(source, node, path=candidate["path"])
        self.assertEqual(reason, pure_fixture["expected_reason"])
        self.assertIn(pure_fixture["expected_reason"],
                      {row["reason"] for row in self.read_json("selection.json")["skipped"]})
        # 3. Same-source cross-split: same repo+function lineage cannot be test after validation.
        split_fixture = json.loads((FIXTURES / "cp_minimal_same_source_cross_split.json").read_text(encoding="utf-8"))
        existing = [{"lineage_group": self.result["lineage_group"],
                     "split": split_fixture["existing_split"],
                     "task_id": split_fixture["existing_task_id"]}]
        with self.assertRaises(CPReject) as raised:
            enforce_same_source_split(self.result["lineage_group"], split_fixture["requested_split"], existing)
        self.assertEqual(raised.exception.code, split_fixture["expected_code"])

    def test_environment_failures_are_classified_separately(self):
        private = self.output / "private"
        empty = self.temp_root / "empty-package"
        empty.mkdir()
        result = _run_runner(private, empty, self.config, mode="cases")
        self.assertEqual(result["status"], "ENVIRONMENT_FAILURE")
        self.assertEqual(result["environment"]["classification"], "environment_failure")
        synthetic = _environment_failure(
            {"returncode": 2, "stdout": "", "stderr": "Traceback\nModuleNotFoundError: No module named 'x'\n"},
            "synthetic")
        self.assertEqual(synthetic["classification"], "environment_failure")
        self.assertIsNone(_environment_failure(
            {"returncode": 1, "stdout": "", "stderr": "AssertionError: expected UNKNOWN\n"}, "synthetic"))


class CPMinimalMaskingTests(unittest.TestCase):
    def test_mask_preserves_decorators_signature_and_docstring(self):
        source = (
            "@decorator\n"
            "@configured(value=1)\n"
            "def target(a: int = 1, *, b: str = 'x') -> int:\n"
            "    \"\"\"Reviewed contract.\"\"\"\n"
            "    temporary = a + 1\n"
            "    return temporary\n"
        )
        masked, info = mask_function(source, "target", "df-cp-masked")
        self.assertIn("@decorator\n", masked)
        self.assertIn("@configured(value=1)\n", masked)
        self.assertIn("def target(a: int = 1, *, b: str = 'x') -> int:\n", masked)
        self.assertIn('    """Reviewed contract."""\n', masked)
        self.assertNotIn("temporary = a + 1", masked)
        self.assertIn("raise NotImplementedError('df-cp-masked')", masked)
        _, node = find_definition(masked, "target")
        self.assertEqual(len(node.decorator_list), 2)
        self.assertEqual(info["preserved"], ["decorators", "signature", "docstring", "other_symbols"])

    def test_shape_skips_pure_forwarding_and_constant(self):
        forward = "def f(x):\n    from pkg import helper\n    return helper(x)\n"
        constant = "def g():\n    return False\n"
        _, node_f = find_definition(forward, "f")
        _, node_g = find_definition(constant, "g")
        self.assertEqual(classify_function(forward, node_f, path="a.py")[0], "pure_forwarding")
        self.assertEqual(classify_function(constant, node_g, path="b.py")[0], "constant")
        self.assertEqual(classify_function(constant, node_g, path="b.generated.py")[0], "generated")


if __name__ == "__main__":
    unittest.main()
