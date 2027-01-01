"""C7 offline tests through the factory and guarded solver entry."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

import httpx
from jsonschema import ValidationError

from data_factory import incompleteness as c6
from data_factory import task_constructor as c7
from data_factory.common.schema import ROOT, canonical, digest
from data_factory.common.storage import Store
from data_factory.node_export import export_recursive_diagnostics
from data_factory.recursive_production import ProductionRuntime
from test_recursive_runtime import root


RULES_SOURCE = """def normalize(value):
    return value + 7391

def apply(value):
    base = normalize(value)
    return base * 217
"""
REPORT_SOURCE = """from rules import apply

def summarize(value):
    return apply(value) - 581
"""
CONTRACT = "Restore the inventory conversion and its reporting adjustment."
FILE = "rules.py"


def loc(name, path=FILE):
    return {"module": path, "symbol": name}


def full(name, path=FILE, **options):
    return {**loc(name, path), "scope": "function_body", **options}


def micro():
    return {**loc("apply"), "scope": "micro_region", "start_line": 6, "end_line": 6}


def edge(caller, callee):
    return {"caller": caller, "callee": callee}


def proposal(*regions, dependencies=()):
    return {"status": "PROPOSED", "objective": "Practice a change to the inventory conversion.",
            "workspace_modules": [FILE, "report.py"],
            "regions": list(regions), "dependencies": list(dependencies)}


class TaskConstructorTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.repo = self.path / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.parent = self.git("commit-tree", self.tree(RULES_SOURCE.replace("217", "218")))
        self.commit = self.git("commit-tree", self.tree(RULES_SOURCE), "-p", self.parent)
        self.audit = Store(self.path / "audit")
        self.solver = Store(self.path / "solver")
        self.source = {"repo": "c7-fixtures/inventory", "commit": self.commit, "language": "Python",
                       "license": "MIT", "lineage_repo": "c7-fixtures/inventory", "modules": [FILE, "report.py", "internal.py"],
                       "review_note": "Local fixture written for the constructor acceptance tests."}
        self.count = 0
        self.checks = []
        self.requests = []
        self.wires = []
        self.estimator_inputs = []
        self.estimate = "medium"
        self.requirements = CONTRACT
        self.context = "sufficient"
        self.proposal = proposal(full("apply"))

    def git(self, *arguments, data=""):
        return subprocess.run(
            ["git", "-C", str(self.repo), "-c", "user.name=Fixture",
             "-c", "user.email=fixture@example.invalid", *arguments], input=data,
            text=True, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ).stdout.strip()

    def tree(self, rules):
        report = self.git("hash-object", "-w", "--stdin", data=REPORT_SOURCE)
        source = self.git("hash-object", "-w", "--stdin", data=rules)
        internal = self.git("hash-object", "-w", "--stdin", data="# Audit assembly inventory note.\n")
        return self.git("mktree", data=(
            f"100644 blob {internal}\tinternal.py\n"
            f"100644 blob {report}\treport.py\n100644 blob {source}\trules.py\n"
        ))

    def teacher(self, request, *, response_schema):
        self.requests.append(request)
        self.assertEqual(response_schema, c7.PROPOSAL)
        return deepcopy(self.proposal)

    def review(self, data):
        return {"status": "APPROVED", "requirements": self.requirements,
                "semantic": "local_contract", "atomicity": "atomic", "context": self.context,
                **({"requested_fact": "confirm inventory unit"} if self.context == "missing" else {}),
                "reason": "Fixture has a scoped inventory conversion and downstream caller."}

    def estimator(self, visible):
        self.estimator_inputs.append(visible)
        return {"value": self.estimate, "rubric": "Fixture rubric applied to the masked public workspace."}

    def evaluate(self, files):
        # Execution is confined to this authored fixture and its controlled import.
        self.checks.append(files)
        rules = {}
        report = {}
        exec(files[FILE], rules)
        exec(files["report.py"].split("\n", 1)[1], {"apply": rules["apply"]}, report)
        try:
            answer = report["summarize"](3)
            matches = answer == 1603917
        except NotImplementedError:
            matches = False
        return {"verdict": "PASS" if matches else "FAIL", "observations": "Fixture inventory report check."}

    def factory(self):
        return c7.TaskConstructor(self.audit, offline_teacher=self.teacher, evaluate=self.evaluate,
                                  review=self.review, estimate=self.estimator)

    def construct(self, factory=None, **options):
        self.count += 1
        factory = factory or self.factory()
        ref = factory.construct(
            f"attempt-{self.count}", repo_root=self.repo, source=options.pop("source", self.source),
            target="high", training_role="L3", distribution={"seek_shapes": ["cross_module", "git_revert"]},
            **options,
        )
        return ref, self.audit.read(ref)

    def runtime(self):
        config = json.loads((ROOT / "configs/data_factory.json").read_text())
        config["providers"]["reasoning"].update(model="fixture-model", base_url="https://fixture.invalid/v1")
        config["max_retries"] = 0
        checker_ref = self.solver.artifact({"fixture": "C7 checked solver binding"})

        def transport(request):
            body = json.loads(request.content)
            self.wires.append(body)
            return httpx.Response(200, json={
                "model": "fixture-model", "choices": [{"finish_reason": "stop",
                    "message": {"content": '{"bind":{"amount":7}}'}}],
            })

        return ProductionRuntime(self.solver, run_id="c7", config=config, expected_model="fixture-model",
                                 checker=lambda *_: {"check": {"verdict": "PASS", "evidence_ref": checker_ref}},
                                 allowed_spdx=("MIT",), min_interval_seconds=0,
                                 transport=httpx.MockTransport(transport))

    def test_runtime_verification_persistence_and_wire(self):
        factory = self.factory()
        ref, row = self.construct(factory)
        self.assertEqual(row["status"], "CONSTRUCTED", row["reason"])
        public = self.audit.read(row["public_ref"])
        self.assertEqual(self.estimator_inputs, [public])
        self.assertEqual(set(public), {"requirements", "files"})
        self.assertEqual(self.checks[0], self.checks[2])
        self.assertIn("7391", public["files"][FILE])
        self.assertNotIn("217", canonical(public))
        self.assertIn("internal.py", self.requests[0]["original_files"])
        self.assertNotIn("internal.py", public["files"])
        self.assertIn("217", self.requests[0]["original_files"][FILE])
        self.assertEqual(self.requests[0]["history_candidates"],
                         [{"parent_commit": self.parent, "changed_modules": [FILE]}])
        verification = self.audit.read(row["verification_ref"])
        self.assertEqual([verification["checks"][stage]["verdict"]
                          for stage in ("original", "masked", "restored")], ["PASS", "FAIL", "PASS"])
        runtime = self.runtime()
        factory.start_offline(runtime, ref, task_id="inventory", root=root(atomic=True))
        self.assertEqual(runtime._task("inventory")["entry"], "L2")
        self.assertEqual(runtime.run("inventory"), "VERIFIED")
        body, = self.wires
        self.assertIn("Implement the requested behavior", canonical(body))
        for private in ("217", "reference", row["review_ref"], row["proposal_ref"], row["verification_ref"],
                        "estimated", "teacher_measured", "scope_shape", "internal.py"):
            self.assertNotIn(private, canonical(body))
        for private_ref in ("request_ref", "proposal_ref", "construction_ref", "verification_ref", "review_ref"):
            self.assertFalse((self.solver.root / "artifacts" / (row[private_ref] + ".json")).exists())
        export = self.path / "diagnostic.jsonl"
        export_recursive_diagnostics(self.solver.root, export, run_id="c7", task_id="inventory")
        receipt = json.loads(export.read_text())
        self.assertEqual(receipt["l0_routing_example"]["actual_path"], ["L2"])
        self.assertFalse(receipt["training_eligible"])
        self.assertFalse(receipt["formal_export"])
        self.assertNotIn(row["verification_ref"], canonical(receipt))

    def test_leaked_answer_is_rejected(self):
        self.requirements = "The answer is return base * 217."
        _, row = self.construct()
        self.assertEqual(row["status"], "REFUSED")
        self.assertIn("concealed source", row["reason"])
        self.assertNotIn("public_ref", row)
        self.assertEqual(self.checks, [])

    def test_leak_surfaces_and_separate_store(self):
        self.commit = self.git("commit-tree", self.tree(RULES_SOURCE + "\n# return base * 217\n"),
                               "-p", self.parent)
        self.source["commit"] = self.commit
        _, row = self.construct()
        self.assertNotIn("public_ref", row)
        self.source["commit"] = self.git("commit-tree", self.tree(RULES_SOURCE), "-p", self.parent)
        factory = self.factory()
        ref, row = self.construct(factory)
        self.assertEqual(row["status"], "CONSTRUCTED", row["reason"])
        runtime = self.runtime()
        runtime.store = self.audit
        with self.assertRaisesRegex(c7.CannotConstruct, "separate stores"):
            factory.start_offline(runtime, ref, task_id="inventory", root=root(atomic=True))

    def test_fabricated_dependency_is_rejected(self):
        self.proposal = proposal(full("apply"), full("normalize"),
                                 dependencies=[edge(loc("normalize"), loc("apply"))])
        _, row = self.construct()
        self.assertEqual(row["status"], "REFUSED")
        self.assertIn("claimed dependency", row["reason"])
        self.assertEqual(self.checks, [])

    def test_quota_does_not_admit_no_effect_task(self):
        self.proposal = proposal(full("apply", history={"parent_commit": self.parent}))
        self.source["commit"] = self.git("commit-tree", self.tree(RULES_SOURCE.replace("217", "218")),
                                         "-p", self.parent)
        _, row = self.construct()
        self.assertEqual(row["status"], "REFUSED")
        self.assertIn("compatible changed body", row["reason"])
        self.assertNotIn("public_ref", row)

    def test_invalid_behavioral_contrast_and_unknown(self):
        factory = self.factory()
        factory.evaluate = lambda _: {"verdict": "PASS", "observations": "Control never fails."}
        self.assertEqual(self.construct(factory)[1]["reason"], "expected_behavior_not_demonstrated")
        factory.evaluate = lambda _: {"verdict": c6.UNKNOWN}
        self.assertEqual(self.construct(factory)[1]["status"], c6.UNKNOWN)
        self.proposal = {"status": "REFUSED", "reason": "No safe construction."}
        self.assertEqual(self.construct()[1]["reason"], "teacher_declined")

    def test_five_shapes_real_parent_and_joint_distribution(self):
        rows = []
        for proposed in (proposal(micro()), proposal(full("apply")),
                         proposal(full("apply"), full("normalize")),
                         proposal(full("apply"), full("summarize", "report.py"),
                                  dependencies=[edge(loc("summarize", "report.py"), loc("apply"))]),
                         proposal(full("normalize"), full("apply", history={"parent_commit": self.parent}),
                                  full("summarize", "report.py"))):
            self.proposal = proposed
            _, row = self.construct()
            self.assertEqual(row["status"], "CONSTRUCTED", row["reason"])
            rows.append(row)
        self.assertEqual({c6.value(row["shape"]) for row in rows}, set(c6.SHAPES))
        self.assertEqual(len({(row["lineage_group"], row["split"]) for row in rows}), 1)
        history = self.audit.read(rows[-1]["construction_ref"])["pair"]
        self.assertTrue(history["direct_parent"])
        self.assertNotEqual(history["old_git_blob"], history["new_git_blob"])
        report = c7.distribution_report(rows, languages=["Python", "Rust"], soft_targets={"git_revert": .4},
                                        joint_targets={"Python": {"cross_module": .2}, "Rust": {"micro_region": .2}})
        self.assertEqual(report["shape_by_language"]["python"], {
            "micro_region": 1, "function_body": 1, "related_functions": 1,
            "cross_module": 2, "git_revert": 1, c6.UNKNOWN: 0,
        })
        self.assertEqual(report["history_by_scope"]["python"], {"cross_module": 1})
        self.assertEqual(report["share_minus_target"]["git_revert"], -.2)
        self.assertEqual(report["joint_share_minus_target"]["rust"]["micro_region"], c6.UNKNOWN)
        self.assertEqual(report["missing_cells"]["rust"], list(c6.SHAPES))
        self.assertFalse(c7.expansion_plan(report, supported_languages=["Python"])["requests"][0]["builder_available"])

    def test_difficulty_not_an_entry_or_depth(self):
        factory, runtime = self.factory(), self.runtime()
        results = []
        for index, (estimate, variant, context, expected) in enumerate([
            ("low", proposal(full("apply")), "sufficient", "L2"),
            ("high", proposal(full("apply")), "sufficient", "L2"),
            ("high", proposal(micro()), "sufficient", "L2"),
            ("high", proposal(micro()), "missing", "L0"),
        ]):
            self.estimate, self.proposal, self.context = estimate, variant, context
            ref, row = self.construct(factory)
            self.assertEqual(row["status"], "CONSTRUCTED", row["reason"])
            factory.start_offline(runtime, ref, task_id=f"routing-{index}", root=root(atomic=True))
            self.assertEqual(runtime._task(f"routing-{index}")["entry"], expected)
            results.append(row["assessment"])
            self.assertEqual(row["assessment"]["difficulty"]["teacher_measured"], c6.UNKNOWN)
            self.assertEqual(row["assessment"]["difficulty"]["student_measured"], c6.UNKNOWN)
        self.assertEqual(results[0]["completion"], results[1]["completion"])
        self.assertNotEqual(results[0]["difficulty"]["estimated"], results[1]["difficulty"]["estimated"])
        self.assertNotEqual(c6.value(results[1]["completion"]), c6.value(results[2]["completion"]))

    def test_schema_conditionals_and_isolated_lineage_conflict(self):
        for schema, value in [
            (c7.PROPOSAL, proposal({**loc("apply"), "scope": "micro_region", "start_line": 4})),
            (c7.PROPOSAL, {"status": "UNKNOWN", "regions": []}),
            (c7.PROPOSAL, proposal(full("apply", history={}))),
            (c7.CHECK, {"verdict": "PASS"}),
            (c7.MEASUREMENT, {"value": "low", "result": "PASS"}),
            (c7.REVIEW, {**self.review({}), "context": "missing"}),
        ]:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                c7.checked(schema, value)
        group = digest({"repository_lineage": self.source["lineage_repo"]})
        _, row = self.construct(existing_assignments=[
            {"lineage_group": group, "split": "train"}, {"lineage_group": group, "split": "test"},
        ])
        self.assertEqual(row["reason"], "historical_lineage_split_conflict")

    def test_source_restrictions_and_unavailable_language(self):
        for source, status in [
            ({**self.source, "license": "UNKNOWN"}, "REFUSED"),
            ({**self.source, "language": "Rust"}, c6.UNKNOWN),
            ({**self.source, "modules": [".env"]}, "REFUSED"),
        ]:
            self.assertEqual(self.construct(source=source)[1]["status"], status)
        self.assertEqual(self.requests, [])

    def test_historical_rows_preserved(self):
        directory = ROOT / "reports/data_factory"
        rows = c7.reassess_targets(sorted(directory.glob("P1_05_*_TARGETS_20261229.json")),
                                   directory / "C6_TARGET_ASSESSMENTS_20270101.jsonl")
        self.assertEqual(len(rows), 60)
        self.assertEqual(c6.distribution(rows)["shape_totals"]["function_body"], 48)
        self.assertEqual(c6.distribution(rows)["shape_totals"]["related_functions"], 12)
        self.assertTrue(all(row["actual_shape"] == row["split"] == c6.UNKNOWN
                            and row["status"] == "PRESERVED_TARGET" for row in rows))
