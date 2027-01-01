"""C4 offline acceptance through guarded HTTP, independent checks and export."""

import ast
import json
import unittest

from behavior_proto.reverse_ast import elaborate_reverse
from data_factory import incompleteness as c6, requirement_origin as origins
from data_factory.common.schema import canonical, digest
from data_factory.l3_composition import L3Authorization
from data_factory.node_export import export_recursive_diagnostics, export_recursive_scoring
from data_factory.recursive_scoring import DIMENSIONS, ScoringPolicy
from data_factory import scoring_material
import test_recursive_production as production
import test_task_constructor as constructor


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.fixture = production.ProductionEntryTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store = self.fixture.store
        self.source_ref = self.store.artifact({"source": "offline C4 exercise"})
        self.verified = []
        self.sampled = []
        self.policy = ScoringPolicy(max_candidates=2, max_revisions=1, quality_floor=4,
                                    sample_temperature=0.65)

    def freeze(self, task, packet, requirements, *, level="R0", verdict="PASS"):
        purposes = {"R0": "explicit", "R1": "derived", "R2": "synthetic_task", "R3": "hypothesis"}
        refs = {}
        if level in ("R1", "R2"):
            refs["construction_ref"] = self.store.artifact({"private_construction_digest": digest(task)})
        refs["review_ref"] = origins.record_review(
            self.store, reviewer="independent-auditor", requirements_ref=digest(requirements),
            source_ref=self.source_ref, checks={
                key: {"verdict": verdict if key == "answer_leakage" else "PASS",
                      "observation": f"Independent reviewed observation for {key}"}
                for key in origins.REVIEW_CHECKS
            },
        )
        ref, observations = origins.freeze(
            self.store, task_id=task, requirements=requirements, language=packet["language"], level=level,
            purpose=purposes[level], source_ref=self.source_ref, originator="fixture-originator",
            observations=packet["observations"], source_kind="offline_fixture", **refs,
        )
        packet.update(requirement_record_ref=ref, observations=observations)
        return ref

    def admit(self, runtime, task, *, level="R0", requirements="Produce the measured amount of seven.",
              entry="L3", before=None):
        node = production.root(atomic=True, writes=("rule",) if entry == "L3" else ())
        packet = self.fixture.routing_packet(task, node, requirements, semantic=(
            "verified_behavior" if entry == "L3" else "local_contract"
        ))
        if entry == "L3":
            packet["observations"]["completion"] = {
                "value": "implementation_missing", "source": "mask_scope", "evidence_ref": self.source_ref,
            }
        ref = self.freeze(task, packet, requirements, level=level)
        if before is not None:
            before(packet)
        runtime.start(task, node, requirements=requirements,
                      routing_source=self.fixture.grant(task, content=packet, roles=c6.ROLES),
                      task_source=self.fixture.grant(task, content=requirements, roles=c6.ROLES))
        return ref

    def runtime(self, *, unknown=False, **options):
        behavior, _, _ = elaborate_reverse("def rule() -> int: return 7")
        behavior_ref = self.store.artifact(behavior)
        evidence = self.store.artifact({"kind": "offline_behavior_check", "result": "PASS"})

        def order(graph, node):
            return {"artifact_kind": "text", "behavior_ref": behavior_ref, "evidence_refs": (evidence,),
                    "authorization": L3Authorization("fixture-edits", reads=("project",), writes=("rule",))}

        def independent_check(visible, artifact, ref):
            implementation = artifact["content"]
            self.verified.append(implementation)
            result = ast.literal_eval(implementation.splitlines()[-1].removeprefix("return "))
            verdict = c6.UNKNOWN if unknown else ("PASS" if result == 7 else "FAIL")
            proof = self.store.artifact({"verdict": verdict, "artifact_ref": ref, "check": "fixture behavior"})
            return {"checks": {"check": {"verdict": verdict, "evidence_ref": proof}},
                    "writes": ("rule",), "outputs": {"amount": ref}}

        def script(visible):
            if "view" in visible:
                view = visible["view"]
                candidate = visible["candidate"]
                code = candidate.get("implement", "")
                score = 5
                if view == "quality":
                    score = 2 if code.startswith("# first") else (3 if code.startswith("# second") else 5)
                return {key: {"score": score, "reason": "Review the local return and remove redundant steps.",
                              "evidence": "public:candidate"} for key in DIMENSIONS[view]}
            if "artifact_kind" not in visible:
                return {"bind": {"amount": 7}}
            if "scoring_guidance" in visible:
                self.assertTrue(visible["scoring_guidance"]["prior_candidate"]["implement"].startswith("# second"))
                return {"implement": "return 7"}
            label = ("first", "second")[len(self.sampled)]
            self.sampled.append(label)
            return {"implement": f"# {label}\nreturn 7"}

        self.fixture.script = script
        return self.fixture.runtime(
            scoring_policy=self.policy, offline_implementation_order=order,
            offline_implementation_check=independent_check, **options,
        )

    def rows(self, view, task):
        path = self.fixture.path / f"{task}-{view}.jsonl"
        output = export_recursive_scoring(self.store.root, path, run_id="c2", task_id=task, view=view)
        data = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual(output["row_count"], len(data))
        self.assertFalse(output["training_eligible"])
        self.assertTrue(all(not row["training_eligible"] for row in data))
        return data

    def test_same_state_revises_and_reverifies_with_separate_labels(self):
        runtime = self.runtime()
        origin_ref = self.admit(runtime, "sample", level="R2")
        self.assertEqual(runtime.run("sample"), "VERIFIED", runtime.events("sample"))
        self.assertEqual(self.sampled, ["first", "second"])
        self.assertEqual(self.verified, ["# first\nreturn 7", "# second\nreturn 7", "return 7", "return 7"])
        receipt, = self.fixture.export("sample")
        self.assertEqual(len(receipt["calls"]), 9)
        audit = receipt["conditional_scoring"]
        count = lambda name: sum(row["event"] == "C4_" + name for row in audit)
        self.assertEqual([count(item) for item in ("CANDIDATE", "SCORE", "CHOICE", "FEEDBACK",
                                                    "REVERIFIED", "SELECTED", "EXPOSURE")],
                         [3, 6, 1, 1, 1, 1, 3])
        samples = [call for call in receipt["calls"] if call.get("purpose") in (None, "sample")]
        self.assertEqual(len({call["request_ref"] for call in samples}), 1)
        self.assertEqual(len({call["invocation_id"] for call in samples}), 2)
        self.assertEqual(self.fixture.wire[3][0]["temperature"], self.policy.sample_temperature)
        self.assertEqual(next(event for event in audit if event["event"] == "C4_REVERIFIED")["status"], "PASS")

        def review_root(subject):
            self.assertEqual(subject["requirements"], "Produce the measured amount of seven.")
            self.assertEqual(subject["outputs"]["amount"]["content"], "return 7")
            return {"origin_ref": origin_ref, "candidate_ref": subject["candidate_ref"],
                    "verdict": "PASS", "reason": "Checked the full user requirement against the returned result.",
                    "reviewer": "root-reviewer", "evidence_ref": self.store.artifact({"observed": 7})}

        scoring_material.record_root_review(runtime, "sample", review=review_root)
        self.add_pairs(runtime, origin_ref, "sample")
        quality, alignment = self.rows("quality", "sample"), self.rows("alignment", "sample")
        self.assertEqual(len(quality), 4)
        self.assertEqual(len(alignment), 5)
        self.assertEqual(sum(row["scope"] == "root_requirements" for row in alignment), 1)
        for left, right in zip(quality[:3], alignment[:3]):
            self.assertNotEqual(left["label_source"]["invocation_id"], right["label_source"]["invocation_id"])
            self.assertEqual(left["candidate_id"], right["candidate_id"])
            self.assertFalse(left["negative_sample"])
            self.assertEqual(right["requirement_purpose"], "synthetic_task")
            self.assertEqual(right["requirement_origin_ref"], origin_ref)
        self.assertEqual([row["selected"] for row in quality[:3]], [False, False, True])
        self.assertEqual(quality[2]["committed_verification"], "PASS")
        self.assertIsNotNone(quality[2]["parent_id"])
        self.assertEqual(quality[-1]["better"]["origin_ref"], quality[-1]["worse"]["origin_ref"])
        pair = next(row for row in alignment if row["scope"] == "counterfactual")
        self.assertEqual(pair["better"]["artifact_ref"], pair["worse"]["artifact_ref"])

    def add_pairs(self, runtime, origin_ref, task):
        req = "Produce a measured amount of eight."
        alt = self.fixture.routing_packet("alternate", production.root(atomic=True), req)
        other = self.freeze("alternate", alt, req, level="R2")
        evidence = self.store.artifact({"executed_checks": "counterfactual offline fixture"})
        preferred = self.store.artifact("return 7")
        equivalent = self.store.artifact("amount = 7\nreturn amount")

        def side(code, origin, verdict):
            return {"artifact_ref": code, "origin_ref": origin,
                    "verification_ref": self.store.artifact({
                        "artifact_ref": code, "origin_ref": origin, "executed": True,
                        "verdict": verdict, "verifier": "independent-fixture", "evidence_ref": evidence,
                    })}

        better = side(preferred, origin_ref, "PASS")
        worse = side(equivalent, origin_ref, "PASS")
        coverage = self.store.artifact({
            "origin_ref": origin_ref, "artifact_refs": [preferred, equivalent], "executed": True,
            "equivalence": "PASS", "evidence_ref": evidence,
        })
        compare = self.store.artifact({"reviewer": "quality-fixture", "better": better, "worse": worse,
                                       "requirement_coverage_ref": coverage, "reason": "Redundant assignment."})
        scoring_material.record_pair(runtime, task, view="quality", better=better, worse=worse,
                                     comparison_ref=compare)
        scoring_material.record_pair(runtime, task, view="alignment", better=better,
                                     worse=side(preferred, other, "FAIL"))

    def test_unknown_is_preserved_and_scores_cannot_release_candidate(self):
        runtime = self.runtime(unknown=True)
        self.admit(runtime, "unknown")
        self.assertEqual(runtime.run("unknown"), "UNKNOWN", runtime.events("unknown"))
        observed = [event["verification"] for event in runtime.events("unknown")
                    if event["event"] == "C4_CANDIDATE"]
        self.assertEqual(observed, [c6.UNKNOWN])
        row, = self.rows("alignment", "unknown")
        self.assertEqual(row["verification"]["verdict"], c6.UNKNOWN)
        self.assertEqual(row["score"]["status"], "SCORED")
        self.assertEqual(row["label_status"], c6.UNKNOWN)
        self.assertIsNone(row["committed_verification"])
        self.assertFalse(row["negative_sample"])
        events = runtime.events("unknown")
        self.assertFalse(any(event["event"] == "EVIDENCE_PUBLISHED" for event in events))
        self.assertEqual([event["status"] for event in events if event["event"] == "C4_CONDITION"], ["SKIPPED"])

    def test_budget_exhaustion_and_all_null(self):
        runtime = self.runtime(max_model_calls=2)
        script = self.fixture.script

        def abstaining(visible):
            if visible.get("view") == "quality":
                return {key: {"score": None, "reason": "Insufficient public evidence."}
                        for key in DIMENSIONS["quality"]}
            return script(visible)

        self.fixture.script = abstaining
        self.admit(runtime, "budget")
        self.assertEqual(runtime.run("budget"), "VERIFIED", runtime.events("budget"))
        score, = self.rows("quality", "budget")
        alignment, = self.rows("alignment", "budget")
        self.assertEqual(score["score"]["failure"], "NO_OBSERVABLE_RATINGS")
        self.assertEqual(alignment["score"]["failure"], "BUDGET_EXHAUSTED")
        self.assertEqual(len(self.fixture.wire), 2)
        self.assertTrue(any(event.get("reason") == "BUDGET_EXHAUSTED" for event in runtime.events("budget")))

    def test_r0_r1_r2_r3_binding_and_reassessment(self):
        runtime = self.runtime()
        for level in ("R0", "R1", "R2", "R3"):
            origin_ref = self.admit(runtime, level, entry="L2", level=level)
            self.assertEqual(runtime.run(level), "VERIFIED", runtime.events(level))
            receipt, = self.fixture.export(level)
            assessment = receipt["route"]["routing"]["assessment"]
            self.assertEqual(assessment["semantic"]["requirement_origin"],
                             {"record_ref": origin_ref, "level": level})
            self.assertEqual(set(assessment), set(c6.DIMENSIONS))
            self.assertEqual(assessment["difficulty"]["teacher_measured"], c6.UNKNOWN)
            exported, = self.rows("alignment", level)
            self.assertEqual(exported["label_status"], "AUXILIARY" if level == "R3" else "EVIDENCE_BACKED")
            self.assertIn("user_requirements", exported["scoring_input"]["input"]["projection"])
        self.assertEqual(self.store.read(origin_ref)["observations"]["atomicity"]["value"], "atomic")
        proof = self.store.artifact({"kind": "atomicity_check", "origin_ref": origin_ref,
                                     "observation": "Revised independent evidence."})
        result = origins.reassess(self.store, origin_ref, evidence={
            "atomicity": {"value": "non_atomic", "source": "atomicity_check", "evidence_ref": proof}
        })
        self.assertEqual(self.store.read(result)["assessment"]["atomicity"]["value"], "non_atomic")
        self.assertIsNone(self.store.read(result)["previous_ref"])
        self.assertEqual(self.store.read(origin_ref)["observations"]["atomicity"]["value"], "atomic")
        with self.assertRaisesRegex(ValueError, "actual recorded attempts"):
            measure = self.store.artifact({"kind": "teacher_measurement", "origin_ref": origin_ref})
            origins.reassess(self.store, origin_ref, previous_ref=result, evidence={
                "teacher_measured": {"value": "low", "source": "teacher_measurement", "evidence_ref": measure,
                                     "rubric_ref": proof}
            })

    def test_r3_assumption_has_no_reliable_alignment_label(self):
        runtime = self.runtime()
        self.admit(runtime, "hypothesis", entry="L2", level="R3")
        self.assertEqual(runtime.run("hypothesis"), "VERIFIED")
        row, = self.rows("alignment", "hypothesis")
        self.assertEqual(row["label_status"], "AUXILIARY")

    def test_malformed_score_is_preserved_as_protocol_failure(self):
        runtime = self.runtime()
        original = self.fixture.script
        self.fixture.script = lambda visible: (
            {"reasoning": {"score": 6}} if visible.get("view") == "quality" else original(visible)
        )
        self.admit(runtime, "malformed", entry="L2")
        self.assertEqual(runtime.run("malformed"), "VERIFIED")
        quality, = self.rows("quality", "malformed")
        self.assertIsNone(quality["label_source"])
        self.assertIsNotNone(quality["attempt"]["raw_ref"])
        self.assertEqual(quality["score"]["status"], c6.UNKNOWN)
        self.assertEqual(quality["score"]["failure"], "PROTOCOL_SCHEMA")

    def test_frozen_requirement_cannot_be_replaced_after_solving(self):
        runtime = self.runtime()
        frozen = self.admit(runtime, "immutable", entry="L2", level="R2")
        self.assertEqual(runtime.run("immutable"), "VERIFIED")
        calls = len(self.fixture.wire)

        def replace(packet):
            packet["requirement_record_ref"] = frozen

        with self.assertRaisesRegex(ValueError, "requirement versions differ"):
            self.admit(runtime, "immutable", entry="L2", level="R2",
                       requirements="Reverse the original output constraint.", before=replace)
        with self.assertRaisesRegex(ValueError, "different admission"):
            self.admit(runtime, "immutable", entry="L2", level="R2",
                       requirements="Replace the solved requirement with a new objective.")
        self.assertEqual(len(self.fixture.wire), calls)
        receipt, = self.fixture.export("immutable")
        self.assertEqual(receipt["route"]["routing"]["requirement_record_ref"], frozen)

    def test_c7_review_freezes_r2_before_solver(self):
        fixture = constructor.TaskConstructorTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        reviews = []

        def review_requirements(subject):
            reviews.append(subject)
            self.assertEqual(subject["public"]["requirements"], constructor.CONTRACT)
            self.assertIn("217", subject["original_files"][constructor.FILE])
            return {"reviewer": "c7-independent-reviewer",
                    "checks": {name: {"verdict": "PASS", "observations": f"Reviewed {name}."}
                               for name in origins.REVIEW_CHECKS}}

        factory = constructor.c7.TaskConstructor(
            fixture.audit, offline_teacher=fixture.teacher, evaluate=fixture.evaluate,
            review=fixture.review, estimate=fixture.estimator, review_requirements=review_requirements,
        )
        ref, record = fixture.construct(factory)
        self.assertEqual(record["status"], "CONSTRUCTED")
        self.assertEqual(len(reviews), 1)
        self.assertEqual(fixture.wires, [])
        self.store = self.fixture.store = fixture.solver
        runtime = self.runtime()
        factory.start_offline(runtime, ref, task_id="c7-r2", root=production.root(atomic=True))
        self.assertEqual(runtime.run("c7-r2"), "VERIFIED")
        target = fixture.path / "c7-c4.jsonl"
        export_recursive_diagnostics(fixture.solver.root, target, run_id="c2", task_id="c7-r2")
        receipt = json.loads(target.read_text())
        self.assertEqual([call.get("purpose") for call in receipt["calls"]], [None, "quality", "alignment"])
        self.assertEqual(receipt["l0_routing_example"]["actual_path"], ["L2"])
        route = receipt["route"]["routing"]
        origin_ref = route["requirement_record_ref"]
        self.assertEqual(route["assessment"]["semantic"]["requirement_origin"],
                         {"level": "R2", "record_ref": origin_ref})
        self.assertEqual(fixture.solver.read(origin_ref)["purpose"], "synthetic_task")
        quality, = self.rows("quality", "c7-r2")
        alignment, = self.rows("alignment", "c7-r2")
        self.assertEqual(quality["requirement_origin_ref"], origin_ref)
        self.assertEqual(alignment["label_status"], "EVIDENCE_BACKED")
        self.assertEqual(alignment["scoring_input"]["input"]["projection"]["user_requirements"],
                         constructor.CONTRACT)
        wire = canonical([body for body, _ in self.fixture.wire])
        self.assertIn(constructor.CONTRACT, wire)
        for hidden in ("217", record["construction_ref"], record["requirement_review_ref"], origin_ref):
            self.assertNotIn(hidden, wire)

    def test_r2_review_rejects_implementation_leak(self):
        req = "Follow the private implementation's intermediate decision sequence."
        packet = self.fixture.routing_packet("leak", production.root(atomic=True), req)
        with self.assertRaisesRegex(ValueError, "independent requirement review"):
            self.freeze("leak", packet, req, level="R2", verdict="FAIL")


if __name__ == "__main__":
    unittest.main()
