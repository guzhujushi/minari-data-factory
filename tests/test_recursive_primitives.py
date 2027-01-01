"""C5 probes through guarded role calls, the legacy candidate lane and export."""

from dataclasses import replace
import json
import unittest

from behavior_proto.reverse_ast import elaborate_reverse
from jsonschema import ValidationError

from data_factory.adapters.execution_v012 import PureExecution
from data_factory.common.schema import canonical
from data_factory.contamination import ExclusionTable
from data_factory.l3_composition import L3Authorization
from data_factory.layered_harness import L3PatchVerifier
from data_factory.node_export import export_recursive_retriever
from data_factory.primitive_ingest import HumanReviewer, TrustedProgram
from data_factory.recursive_primitives import promote_reviewed, queue_review
from data_factory.retrieval_v012 import PrimitiveCandidateProjector
from data_factory.role_schema import VERSION, VERSION_V2, validate_output
import test_recursive_production as production_fixtures
from test_recursive_runtime import part, root


TYPE = {"builtin": "int"}
NOMINATION = {
    "name": "fixture.amount", "needed_function": "Produce the local fixture amount",
    "inputs": [], "output": TYPE, "requires": [], "ensures": [], "effects": [],
    "applicability": "Only the stated integer obligation.",
    "gap_reason": "No exact reusable evidence for this fixture.",
    "possible_providers": [], "validation_plan": "Verify the bounded amount independently.",
    "proposed_state": "new_capability", "reuse_reason": "Other local integer checks can reuse it.",
}


class PrimitiveRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = production_fixtures.ProductionEntryTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store = self.fixture.store

    def start(self, runtime, task, node, entry="L2", semantic="local_contract"):
        requirements = "Review the isolated fixture amount."
        packet = self.fixture.routing_packet(task, node, requirements, semantic=semantic)
        if entry == "L3":
            packet["observations"]["completion"] = {
                "value": "implementation_missing", "source": "mask_scope",
                "evidence_ref": packet["observations"]["semantic"]["evidence_ref"],
            }
        runtime.start(
            task, node, requirements=requirements,
            routing_source=self.fixture.grant(task, content=packet),
            task_source=self.fixture.grant(task, content=requirements, roles=("L1", "L2", "L3")),
        )

    def test_retrieval_selection_nomination_and_human_promotion(self):
        node = replace(root(atomic=True), contract="Measure specific amount")
        task = "retriever"
        executor = PureExecution(self.store, {"root": {
            "exact_domain": True, "allowed_primitives": ["int.absolute", "int.increment"],
            "inputs": [TYPE], "output": TYPE, "binding_contracts": {
                "int.increment": {"inputs": [TYPE], "output": {"builtin": "str"}},
            },
        }})
        # Ranking fixtures deliberately share the query term and differ in
        # compatibility. The legacy executor still performs all bind checks.
        identifiers = ("int.absolute", "int.increment", "int.add", "int.multiply")
        base = executor.catalog["int.absolute"]
        required = base["contracts"]["requires"]
        executor.contracts["root"]["satisfied_requires"] = required
        executor.contracts["root"]["binding_contracts"]["int.increment"]["satisfied_requires"] = required
        executor.catalog = {identifier: {**base,
                            "id": identifier, "description": "Measure specific amount"}
                            for identifier in identifiers}
        executor.providers = {identifier: executor.providers[identifier]
                              for identifier in identifiers}
        runtime = self.fixture.runtime(primitive_projector=PrimitiveCandidateProjector(executor, top_k=2))
        self.start(runtime, task, node)
        graph = runtime.queue.graphs.load(task)
        runtime.l2.primitive_allowlist[(task, node.node_id, graph.node_version(node.node_id))] = ("int.absolute",)
        self.fixture.proofs[node.contract, "check"] = self.store.artifact({"fixture": "amount"})
        self.fixture.script = lambda visible: {
            "bind": {"amount": 7}, "primitives": ["int.absolute"], "primitive_nomination": NOMINATION,
        }
        self.assertEqual(runtime.run(task), "VERIFIED", [
            e for e in runtime.events(task) if e["event"] in {"WORK_REJECTED", "TASK_TERMINAL",
                                                             "TEACHER_UNAVAILABLE", "REJECTED"}
        ])
        receipt, = self.fixture.export(task)
        call, = receipt["calls"]
        links = call["extensions"]["C5"]
        nomination_ref, = links["nomination_event_refs"]
        nomination = self.store.read(nomination_ref)
        self.assertEqual(nomination["visible_goal"]["contract"], node.contract)
        self.assertTrue(nomination["source_refs"])
        candidate_id = nomination["outcome"]["candidate_id"]
        self.assertFalse(nomination["outcome"]["available_for_bind"])
        self.assertFalse(nomination["outcome"]["installed"])
        self.assertEqual(nomination["outcome"]["state"], "Candidate")
        event, = [e for e in runtime.events(task) if e["event"] == "PRIMITIVE_NOMINATION_STAGED"]
        review_ref = event["review_ref"]
        self.assertTrue(self.store.get("review", review_ref)["review"]["requires_human_signoff"])
        analyzed_ref = queue_review(self.store, nomination_ref, candidate_id, diagnose_fn=lambda packet: {
            "contract_consistency": "consistent", "reuse_value": "doubtful",
            "evidence_sufficiency": "insufficient", "simulated": True,
        })
        advisory = self.store.get("review", analyzed_ref)["review"]
        self.assertEqual(advisory["analysis_status"], "ok")
        self.assertTrue(advisory["requires_human_signoff"])
        self.assertEqual(self.store.records("primitive_promotions"), [])
        with self.assertRaisesRegex(ValueError, "HumanReviewer"):
            promote_reviewed(self.store, review_ref, "Verified", authority=TrustedProgram("fixture-ai"),
                             evidence=[], reason="fixture")
        actor = HumanReviewer("fixture independent reviewer")
        with self.assertRaisesRegex(ValueError, "independent PASS"):
            promote_reviewed(self.store, review_ref, "Verified", authority=actor, evidence=[
                self.store.artifact({"kind": "test", "status": "UNKNOWN", "candidate_id": candidate_id}),
            ], reason="fixture")
        evidence = [self.store.artifact({"kind": kind, "status": status, "candidate_id": candidate_id, **extra})
                    for kind, status, extra in (
                        ("test", "PASS", {"independent": True}),
                        ("license", "allowed", {}),
                        ("contamination", "clean", {"exclusion_table_sha256": ExclusionTable.load().sha256}),
                    )]
        verified = promote_reviewed(self.store, review_ref, "Verified", authority=actor,
                                    evidence=evidence, reason="isolated verification control")
        reusable = promote_reviewed(self.store, review_ref, "Reusable", authority=actor, evidence=[
            self.store.artifact({"kind": "reuse", "status": "PASS", "independent": True,
                                 "candidate_id": candidate_id}),
        ], reason="isolated reuse control")
        self.assertEqual((verified["to_state"], reusable["to_state"]), ("Verified", "Reusable"))
        handoff = self.store.get("review", reusable["admission_handoff_ref"])
        self.assertEqual(handoff["formal_admission"], "AWAITING_EXTERNAL_APPROVAL")
        self.assertEqual(handoff["installation"], "NOT_RUN")
        self.assertEqual(handoff["retrieval_visibility"], "NOT_PUBLISHED")

        path = self.fixture.path / "retriever-research.jsonl"
        result = export_recursive_retriever(self.store.root, path, run_id="c2", task_id=task)
        self.assertEqual((result["row_count"], result["candidate_count"]), (1, 4))
        row = json.loads(path.read_text())
        self.assertEqual(row["retrieval_evidence_ref"], links["retrieval_evidence_ref"])
        self.assertEqual(row["teacher_decision_ref"], call["raw_ref"])
        self.assertEqual(row["exposed_ids"], ["int.absolute", "int.add"])
        by_id = {item["id"]: item for item in row["candidates"]}
        self.assertEqual(by_id["int.absolute"]["labels"]["teacher_selection"], "SELECTED")
        self.assertEqual(by_id["int.add"]["labels"]["applicability"], "UNKNOWN")
        self.assertFalse(by_id["int.add"]["labels"]["negative_sample"])
        self.assertEqual(by_id["int.multiply"]["disposition"], "top_n")
        self.assertEqual(by_id["int.multiply"]["labels"]["teacher_selection"], "NOT_EXPOSED")
        self.assertEqual(by_id["int.increment"]["reasons"], ["INCOMPATIBLE_CONTRACT"])
        self.assertTrue(row["behavior_evidence_refs"])
        self.assertFalse(row["training_eligible"])

    def test_l1_nomination_is_optional_and_conditional_fields_are_closed(self):
        valid = {"direct": "A bounded fixture.", "primitive_nomination": NOMINATION}
        for version in (VERSION, VERSION_V2):
            validate_output("L1", valid, version=version)
            validate_output("L1", {"direct": "A bounded fixture."}, version=version)
            for invalid in (
                {**NOMINATION, "proposed_state": "related_state"},
                {**NOMINATION, "parent_ref": "unknown"},
                {**NOMINATION, "installed": True},
                {**NOMINATION, "related_task": "root"},
            ):
                with self.assertRaises(ValidationError):
                    validate_output("L1", {**valid, "primitive_nomination": invalid}, version=version)
        runtime = self.fixture.runtime()
        self.fixture.script = lambda visible: {
            "split": {"local": part("Resolve bounded amount", "amount-duty")},
            "primitive_nomination": NOMINATION,
        } if "requirements" in visible else {"bind": {"amount": 7}}
        self.start(runtime, "optional", root(), entry="L1", semantic="needs_formalization")
        self.assertEqual(runtime.run("optional"), "VERIFIED")
        receipt, = self.fixture.export("optional")
        l1, *l2 = receipt["calls"]
        self.assertEqual(len(l1["extensions"]["C5"]["nomination_event_refs"]), 1)
        self.assertTrue(l2)
        self.assertTrue(all(call["extensions"]["C5"]["nomination_event_refs"] == [] for call in l2))

    def test_verified_fim_stages_a_distinct_pending_variant(self):
        path = "src/fixture.py"
        snapshot = {path: "def amount():\n    return 3 # checked\n"}
        verifier = L3PatchVerifier(snapshot)
        snapshot_ref = self.store.artifact(snapshot)
        edit = {
            "kind": "l3_local_edit", "target": "root", "path": path, "mode": "fim",
            "start_line": 2, "end_line": 2, "prefix": "    return ",
            "suffix": " # checked", "replacement": "7", "base_hash": verifier.snapshot.base_hash,
        }
        behavior, _, _ = elaborate_reverse("def amount() -> int: return 7")
        behavior_ref = self.store.artifact(behavior)
        behavior_check = self.store.artifact({"fixture_behavior": "PASS"})
        proposal = {key: value for key, value in NOMINATION.items()
                    if key not in ("proposed_state", "reuse_reason")}
        proposal["kind"] = "primitive_suggestion"
        plan = {
            "kind": "l2_behavior_plan", "target": "root", "goal_ref": "local",
            "proposals": [proposal], "return": "result",
            "steps": [{"id": "implement", "kind": "implementation_obligation",
                       "proposal_ref": "proposal:fixture.amount", "inputs": [], "output": "result",
                       "constraints": ["local bounded region"], "allowed_effects": [],
                       "verification_obligations": ["fixture output"]}],
        }

        def feedback(artifact):
            parsed = json.loads(artifact["content"])
            return {"edit": parsed, "plan": plan, "source": {"path": path},
                    "base_snapshot_ref": snapshot_ref,
                    "reuse_value": {"assessed": True, "has_reuse_value": True, "scope": "local_fixture",
                                    "rationale": "Review scope only."},
                    "behavior_evidence": {"fixture.amount": {
                        "parent_primitive_id": "int.absolute", "parent_revision": 1,
                    }}}

        def order(graph, node):
            return {"artifact_kind": "fim_edit", "behavior_ref": behavior_ref,
                    "evidence_refs": (behavior_check,), "primitive_feedback": feedback,
                    "implementation_contract": {key: value for key, value in edit.items()
                                                if key != "replacement"},
                    "authorization": L3Authorization("fixture-edit", reads=("project",), writes=(path,))}

        def check(visible, artifact, ref):
            def independent_runner(directory, context):
                status = "PASS" if (directory / path).read_text() == "def amount():\n    return 7 # checked\n" else "FAIL"
                return {"status": status, "cases": [{"status": status}]}

            result = verifier.verify(json.loads(artifact["content"]), test_runner=independent_runner)
            proof = self.store.artifact({"artifact_ref": ref, "verification_result": result})
            return {"checks": {"check": {"verdict": result["status"], "evidence_ref": proof}},
                    "writes": (path,), "outputs": {"amount": ref}}

        runtime = self.fixture.runtime(offline_implementation_order=order, offline_implementation_check=check)
        self.fixture.script = lambda visible: {
            "implement": canonical({**visible["implementation_contract"], "replacement": "7"}),
        }
        task = "fim"
        self.start(runtime, task, root(atomic=True, writes=(path,)), entry="L3", semantic="verified_behavior")
        self.assertEqual(runtime.run(task), "VERIFIED", [
            e for e in runtime.events(task) if e["event"] in {"WORK_REJECTED", "TASK_TERMINAL",
                                                             "TEACHER_UNAVAILABLE", "REJECTED"}
        ])
        event, = [item for item in runtime.events(task)
                  if item["event"] == "PRIMITIVE_IMPLEMENTATION_FEEDBACK"]
        candidate, = self.store.read(event["feedback_ref"])["result"]["candidate_records"]
        self.assertFalse(candidate["installed"])
        self.assertFalse(candidate["promotion_eligible"])
        self.assertEqual(candidate["evidence_status"], "PENDING_INDEPENDENT_BEHAVIOR_TESTS")
        sidecar_ref, = [row["sidecar_ref"] for row in self.store.records("raw")
                    if row.get("kind") == "primitive-family-sidecar-link"]
        sidecar = self.store.read(sidecar_ref)
        self.assertTrue(sidecar["variant_id"].startswith("fim:"))
        self.assertEqual(sidecar["parent_primitive_id"], "int.absolute")
        self.assertEqual((sidecar["relation"], sidecar["relation_review_status"]),
                         ("fim_adaptation", "PENDING_REVIEW"))
        self.assertEqual(self.store.records("primitive_promotions"), [])
