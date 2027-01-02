"""RD-05 directed tests with real local checks of synthesized L2 outputs."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from tempfile import TemporaryDirectory
from unittest.mock import patch

from behavior_proto.reverse_ast import elaborate_reverse

from data_factory.common.schema import digest
from data_factory import or_selection
from data_factory.common.storage import Store
from data_factory.l0_recovery import L0Recovery
from data_factory.l2_reasoner import (
    L2Reasoner, L2Rejected, OutputKind, initial_fact_source_binding,
)
from data_factory.node_graph import Atomicity, Dependency, Node, NodeEvidence, Obligation, Port, Scope
from data_factory.node_queue import NodeQueue
from data_factory.node_rounds import (
    NodeRounds, RoundBudget, RoundBudgetExceeded, RoundCauseRejected, RoundStopped,
)


ATOMIC = Atomicity(True, True, True, True, "independently testable")
COMPOSITE = Atomicity(True, False, True, False, "needs separate work")
SCOPE = Scope(("source",), ("target",))
VALUE = Port("value", "integer")
INCOMING = Port("incoming", "integer")
PRIMITIVE = "primitive:reviewed-add"


def make_node(node_id, contract, *, parent="root", **kwargs):
    return Node(
        node_id, contract, SCOPE, ("check-local",), kwargs.pop("atomicity", ATOMIC),
        parent_id=parent, constraints=("keep the source read-only",), **kwargs,
    )


def local_checker(visible, output):
    """Execute a deterministic check rather than inject a claimed verdict."""
    kind, payload = output["kind"], output["payload"]
    actual = None
    if kind == "binding":
        actual = payload["outputs"]["value"]["value"]
    elif kind == "intermediate_behavior":
        actual = payload["behavior"] == "Preserve the validated value."
    verdict = "UNKNOWN" if actual is None else "PASS" if actual == 2 else "FAIL"
    if kind == "intermediate_behavior":
        verdict = "PASS" if actual is True else "FAIL"
    check = visible["goal"]["checks"][0]
    observation = f"{check} observed {actual!r}"
    return {check: {
        "verdict": verdict, "observation": observation,
        "evidence_ref": "fixture-check:" + digest([check, actual, verdict]),
    }}


class L2ReasonerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.store = Store(self.directory)
        self.queue = NodeQueue(self.store, run_id="run")
        self.nodes = (
            make_node("root", "Implement the entire pipeline for the project.", parent=None,
                      atomicity=COMPOSITE, obligations=(
                          Obligation("pipeline", "Preserve values across stages.",
                                     ("section", "source", "sibling", "future-node")),
                          Obligation("sibling-only", "Keep the unrelated stage private.", ("sibling",)),
                      )),
            make_node("section", "Validate the local processing phase.", atomicity=COMPOSITE,
                      obligations=(Obligation("validate", "Check the numeric result.", ("consumer",)),)),
            make_node("consumer", "Check one numeric value.", parent="section",
                      inputs=(INCOMING,), outputs=(VALUE,),
                      dependencies=(Dependency("source", "value", "incoming"),)),
            make_node("source", "Read the upstream database entry.", outputs=(VALUE,)),
            make_node("sibling", "Choose the secret sibling answer.", outputs=(VALUE,)),
            make_node("future-node", "Publish the next stage result.", inputs=(INCOMING,),
                      dependencies=(Dependency("consumer", "value", "incoming"),)),
        )
        self.queue.create_graph("task", self.nodes)
        self.rounds = NodeRounds(self.store, run_id="run", queue=self.queue)
        self.proof = self.store.artifact({"kind": "local-proof", "verdict": "PASS"})
        self.reasoner = L2Reasoner(self.rounds, checker=local_checker, primitive_allowlist={
            ("task", "consumer", 1): [PRIMITIVE],
        })
        self.verify("sibling", "artifact:sibling:verified")

    def test_atomicity_credential_gate_binds_run_revision_and_assessment(self):
        from dataclasses import asdict
        leaf = make_node("root", "Verify a non-atomic leaf.", parent=None, atomicity=COMPOSITE)
        self.queue.create_graph("atomic-cred", (leaf,))
        graph = self.queue.graphs.load("atomic-cred")
        node = graph.nodes[0]
        criteria = ("local_responsibility", "bounded_context",
                    "separable_contract", "independently_verifiable")
        assessment_ref = self.store.artifact({
            "kind": "direct_atomicity_assessment", "run_id": "run",
            "task_id": "atomic-cred", "node_id": "root", "graph_revision": 1,
            "node_version": 1, "criteria": dict.fromkeys(criteria, True),
            "independent": True, "training_eligible": False,
            "production_enabled": False, "formal_export": False,
        })
        credential = {
            "kind": "trusted_atomicity", "run_id": "run", "task_id": "atomic-cred",
            "node_id": "root", "node_version": 1, "graph_revision": 1,
            "contract_digest": digest(asdict(node)),
            "atomicity": dict.fromkeys(criteria, True),
            "assessment_ref": assessment_ref, "proposal_invocation_id": "recursive:" + "a" * 64,
            "training_eligible": False, "production_enabled": False, "formal_export": False,
        }
        valid_ref = self.store.artifact(credential)
        self.assertEqual(self.reasoner._atomicity_credential(graph, node, valid_ref),
                         credential)
        bad_assessment = self.store.artifact({
            "kind": "direct_atomicity_assessment", "run_id": "other-run",
            "task_id": "atomic-cred", "node_id": "root", "graph_revision": 1,
            "node_version": 1, "criteria": dict.fromkeys(criteria, True),
            "independent": True, "training_eligible": False,
            "production_enabled": False, "formal_export": False,
        })
        for label, mutated in (
            ("wrong_run", {**credential, "run_id": "other-run"}),
            ("wrong_graph_revision", {**credential, "graph_revision": 2}),
            ("wrong_node_version", {**credential, "node_version": 2}),
            ("wrong_task", {**credential, "task_id": "other-task"}),
            ("missing_assessment", {k: v for k, v in credential.items()
                                    if k != "assessment_ref"}),
            ("wrong_assessment", {**credential, "assessment_ref": bad_assessment}),
        ):
            ref = self.store.artifact(mutated)
            with self.subTest(label=label), self.assertRaisesRegex(
                    L2Rejected, "stale or mismatched"):
                self.reasoner._atomicity_credential(graph, node, ref)

    def verify(self, node_id, ref, revision=1):
        self.queue.record_evidence("task", NodeEvidence(
            "task", node_id, revision, (("value", ref),),
            (("check-local", f"check:{node_id}:{revision}"),),
        ))

    def project(self, **kwargs):
        return self.reasoner.project("task", "consumer", **kwargs)

    def submit(self, projection, kind="binding", payload=None, *, invocation="one", **kwargs):
        output = {
            "target": projection["input"]["target"], "kind": kind,
            "payload": {"outputs": {"value": {"kind": "integer", "value": 2}}}
            if payload is None else payload,
        }
        output.update(kwargs.pop("output_fields", {}))
        return self.reasoner.submit(
            "task", "consumer", projection_ref=projection["projection_ref"],
            output=output, invocation_id=invocation, candidate_id=f"candidate:{invocation}", **kwargs,
        )

    def test_projection_is_replayable_and_only_shows_local_provenance(self):
        self.verify("source", "artifact:source:verified")
        projection = self.project(primitive_refs=[PRIMITIVE])
        visible = projection["input"]
        self.assertEqual(set(visible), {
            "target", "goal", "ancestor_obligations", "boundary",
            "dependencies", "primitive_refs", "feedback",
        })
        self.assertEqual(visible["goal"]["contract"], self.nodes[2].contract)
        self.assertEqual(visible["ancestor_obligations"], [
            {"id": "validate", "requirement": "Check the numeric result."},
            {"id": "pipeline", "requirement": "Preserve values across stages."},
        ])
        self.assertEqual(visible["dependencies"], {"incoming": "artifact:source:verified"})
        self.assertEqual(visible["primitive_refs"], [PRIMITIVE])
        self.assertEqual(visible["boundary"]["writes"], ["target"])
        self.assertIsNone(visible["feedback"])
        for hidden in (self.nodes[0].contract, self.nodes[4].contract, self.nodes[5].contract,
                       "artifact:sibling:verified", "check:source:1"):
            self.assertNotIn(hidden, repr(visible))
        self.assertEqual(
            self.reasoner.read_artifact(projection["projection_ref"])["input"], visible,
        )

    def test_hidden_fields_and_unvetted_primitives_are_rejected_without_recording_payload(self):
        self.verify("source", "artifact:source:verified")
        for field in ("sibling_answers", "future_information", "private_oracle", "teacherHiddenReference"):
            with self.subTest(field=field):
                with self.assertRaises(L2Rejected) as rejected:
                    self.project(**{field: {"secret": "synthetic-hidden-content"}})
                last = self.reasoner.events("task", "consumer")[-1]
                self.assertEqual(last["event_id"], rejected.exception.event_id)
                self.assertEqual(last["event"], "PROJECTION_REJECTED")
                self.assertNotIn("synthetic-hidden-content", repr(last))
        with self.assertRaisesRegex(L2Rejected, "allowlist"):
            self.project(primitive_refs=["primitive:unvetted"])
        with self.assertRaisesRegex(L2Rejected, "non-atomic roots"):
            self.reasoner.project("task", "root")
        self.queue.revise_graph(
            "task", (*self.nodes[:2], replace(self.nodes[2], contract=self.nodes[0].contract),
                     *self.nodes[3:]), expected_revision=1,
        )
        with self.assertRaisesRegex(L2Rejected, "cross-node contract"):
            self.project()

    def test_local_output_scope_ports_and_ready_dependencies_are_enforced(self):
        with self.assertRaisesRegex(L2Rejected, "dependencies are not ready"):
            self.project()
        self.verify("source", "artifact:source:verified")
        projection = self.project(primitive_refs=[PRIMITIVE])
        for fields, reason in (
            ({"target": {**projection["input"]["target"], "node_id": "sibling"}}, "different task"),
            ({"target": {**projection["input"]["target"], "contract_ref": "forged"}}, "contract"),
            ({"target": {**projection["input"]["target"], "revision": True}}, "contract"),
            ({"dependencies": {"incoming": "artifact:future:guess"}}, "not ready"),
            ({"dependencies": {"future-input": "artifact:future:guess"}}, "structured fields"),
            ({"primitive_refs": ["primitive:unvetted"]}, "outside the projection"),
            ({"scope": {"reads": [], "writes": ["sibling-target"]}}, "read/write scope"),
            ({"payload": {"outputs": {"sibling-port": {"kind": "integer", "value": 2}}}},
             "structured fields"),
            ({"payload": {"outputs": {"value": {"kind": "string", "value": 2}}}}, "binding kind"),
            ({"payload": {"outputs": {"value": {"kind": "integer", "value": True}}}}, "scalar type"),
            ({"payload": {"outputs": {"value": {"kind": "integer", "value": {
                "teacher_hidden_reference": "answer",
            }}}}}, "forbidden visibility field"),
            ({"kind": "intermediate_behavior", "payload": {"behavior": self.nodes[0].contract}},
             "cross-node"),
            ({"kind": "intermediate_behavior", "payload": {
                "behavior": "Use artifact:sibling:verified in the final result.",
            }}, "cross-node"),
        ):
            with self.subTest(fields=fields), self.assertRaisesRegex(L2Rejected, reason):
                self.submit(projection, output_fields=fields)
        self.assertEqual(self.rounds.rounds("task"), [])
        accepted = self.submit(projection, output_fields={
            "dependencies": {"incoming": "artifact:source:verified"}, "primitive_refs": [PRIMITIVE],
        })
        self.assertEqual(accepted["round"]["role"], "L2")
        self.assertEqual(accepted["business_status"], "UNKNOWN")

    def test_actual_failed_check_causes_second_l2_round_and_no_feedback_repeat_is_rejected(self):
        self.verify("source", "artifact:source:verified")
        first_input = self.project()
        bad = {"outputs": {"value": {"kind": "integer", "value": 3}}}
        first = self.submit(first_input, payload=bad)
        self.assertEqual((first["work_status"], first["business_status"]), ("DONE", "FAIL"))
        self.assertFalse(first["node_closed"])
        feedback = first["round"]["validator_refs"][0]
        failed = self.reasoner.read_artifact(feedback)
        self.assertEqual(failed["checks"]["check-local"]["observation"], "check-local observed 3")
        self.assertEqual(failed["output_ref"], first["round"]["output_refs"][0])
        with self.assertRaisesRegex(L2Rejected, "explicit change_kind"):
            self.project()
        with self.assertRaisesRegex(L2Rejected, "preceding round"):
            self.project(change_kind="feedback", feedback_ref="fabricated")
        with self.assertRaisesRegex(L2Rejected, "stale"):
            self.submit(first_input, invocation="resample")
        revised = self.project(change_kind="independent_failure", feedback_ref=feedback)
        self.assertEqual(revised["input"]["feedback"]["checks"], failed["checks"])
        with self.assertRaisesRegex(RoundCauseRejected, "not a change cause"):
            self.reasoner.submit(
                "task", "consumer", projection_ref=revised["projection_ref"],
                invocation_id="candidate-as-cause", candidate_id=feedback, output={
                    "target": revised["input"]["target"], "kind": "binding", "payload": bad,
                },
            )
        self.assertEqual(self.rounds.events("task")[-1]["event"], "ROUND_CAUSE_REJECTED")
        second = self.submit(revised, invocation="two", close=True)
        self.assertEqual(second["round"]["role"], "L2")
        self.assertEqual(second["round"]["round"], 2)
        self.assertNotEqual(first["round"]["work_item_id"], second["round"]["work_item_id"])
        self.assertEqual(second["round"]["feedback_ref"], feedback)
        self.assertEqual(second["round"]["change_kind"], "independent_failure")
        self.assertEqual(second["round"]["change_ref"], feedback)
        self.assertEqual(second["round"]["input_refs"], [revised["projection_ref"]])
        self.assertEqual((second["work_status"], second["business_status"]), ("DONE", "PASS"))
        self.assertTrue(second["node_closed"])
        self.assertEqual(self.reasoner.get_by_invocation("one"), first)

    def test_one_round_closure_requires_all_independent_checks_without_publishing_graph_pass(self):
        self.verify("source", "artifact:source:verified")
        projection = self.project()
        bad = {"outputs": {"value": {"kind": "integer", "value": 9}}}
        with self.assertRaisesRegex(L2Rejected, "independent PASS"):
            self.submit(projection, payload=bad, close=True)
        with patch.object(self.reasoner, "checker", return_value={}):
            with self.assertRaisesRegex(L2Rejected, "no evidence"):
                self.submit(projection, close=True)
        self.assertEqual(self.rounds.rounds("task"), [])
        result = self.submit(projection, close=True)
        self.assertEqual(result["round"]["round"], 1)
        self.assertTrue(result["node_closed"])
        self.assertEqual(result["business_status"], "PASS")
        self.assertIsNone(self.queue.graphs.load("task").evidence_for("consumer"))
        self.assertEqual(self.queue.get_node("task", "future-node")["status"], "WAITING")
        with self.assertRaisesRegex(L2Rejected, "already closed"):
            self.project()

    def test_proposal_and_gap_are_explicit_and_do_not_revise_the_graph(self):
        self.verify("source", "artifact:source:verified")
        projection = self.project()
        proposal = {
            "goal": "Isolate the numeric comparison.", "checks": ["compare one operand"],
            "scope": {"reads": ["source"], "writes": []},
            "contract_change": "Allow a missing operand in the local contract.",
        }
        with self.assertRaisesRegex(L2Rejected, "exceeds"):
            self.submit(projection, "child_proposal", {
                **proposal, "scope": {"reads": ["another-stage"], "writes": []},
            })
        proposed = self.submit(projection, OutputKind.CHILD_PROPOSAL.value, proposal)
        self.assertTrue(proposed["proposal"]["requires_l1_confirmation"])
        self.assertEqual(proposed["proposal"]["status"], "NEEDS_L1_CONFIRMATION")
        self.assertEqual(proposed["proposal"]["parent_node_id"], "consumer")
        ref = proposed["round"]["validator_refs"][0]
        second_input = self.project(change_kind="feedback", feedback_ref=ref)
        with self.assertRaisesRegex(L2Rejected, "undeclared input"):
            self.submit(second_input, "gap", {"question": "Which format?", "input_port": "external"},
                        invocation="two")
        with self.assertRaisesRegex(L2Rejected, "CLAIMED queue work item"):
            self.submit(second_input, "gap", {"question": "Which format?"}, invocation="two")
        self.assertEqual(len(self.rounds.rounds("task")), 1)
        work = self.queue.claim(worker="fixture", task_id="task", node_id="consumer")
        gap = self.submit(second_input, OutputKind.GAP.value, {
            "question": "Which numeric format does this contract require?", "input_port": "incoming",
        }, invocation="two")
        request = gap["request"]
        self.assertEqual(
            [request[key] for key in ("task_id", "node_id", "work_item_id", "revision")],
            ["task", "consumer", work["work_item_id"], 1],
        )
        self.assertEqual(request["round_work_item_id"], gap["round"]["work_item_id"])
        self.assertNotEqual(request["work_item_id"], request["round_work_item_id"])
        self.assertEqual(request["status"], "PENDING")
        self.assertEqual(request["run_id"], "run")
        self.assertEqual(self.reasoner.requests("task", "consumer"), [request])
        self.assertEqual(self.reasoner.requests("task", "sibling"), [])
        self.assertEqual(self.queue.graphs.load("task").revision, 1)
        self.assertEqual(self.queue.graphs.load("task").children_of("consumer"), ())

    def test_reopen_restores_gap_projection_and_idempotency_even_after_revision(self):
        self.verify("source", "artifact:source:verified")
        self.queue.claim(worker="fixture", task_id="task", node_id="consumer")
        projection = self.project(primitive_refs=[PRIMITIVE])
        payload = {"question": "What is the local display precision?"}
        first = self.submit(projection, "gap", payload, tokens_used=7)
        self.queue.revise_graph(
            "task", (*self.nodes[:2], replace(self.nodes[2], contract="Check a bounded numeric value."),
                     *self.nodes[3:]), expected_revision=1,
        )
        store = Store(self.directory)
        self.rounds = NodeRounds(store, run_id="run")
        self.reasoner = L2Reasoner(self.rounds, checker=local_checker)
        self.assertEqual(self.reasoner.get_by_invocation("one"), first)
        self.assertEqual(self.reasoner.requests("task"), [first["request"]])
        self.assertEqual(
            self.reasoner.read_artifact(projection["projection_ref"])["input"], projection["input"],
        )
        replay = self.submit(projection, "gap", payload, tokens_used=7)
        self.assertEqual(replay, first)
        with self.assertRaisesRegex(L2Rejected, "different payload"):
            self.submit(projection, "gap", payload, tokens_used=8)
        with self.assertRaisesRegex(L2Rejected, "stale"):
            self.submit(projection, "gap", payload, invocation="new")
        with self.assertRaisesRegex(L2Rejected, "current queue binding"):
            self.project(change_kind="gap", feedback_ref=first["round"]["validator_refs"][0])
        self.assertEqual(self.rounds.budget("task")["used_invocations"], 1)
        self.assertEqual(self.rounds.budget("task")["used_tokens"], 7)
        self.assertEqual(len(self.reasoner.requests("task")), 1)
        next_input = self.project(
            change_kind="decomposition_change", feedback_ref=first["round"]["validator_refs"][0],
        )
        result = self.submit(next_input, invocation="revised")
        self.assertEqual(result["round"]["graph_revision"], 2)
        self.assertEqual(result["round"]["change_kind"], "decomposition_change")
        self.assertFalse(result["production_enabled"])
        self.assertFalse(result["training_eligible"])

    def test_concurrent_replay_does_not_create_duplicate_rounds_or_requests(self):
        self.verify("source", "artifact:source:verified")
        self.queue.claim(worker="fixture", task_id="task", node_id="consumer")
        projection = self.project()
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.submit, projection, "gap", {"question": "Which precision?"})
                    for _ in range(2)]
            results = [job.result() for job in jobs]
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(self.rounds.rounds("task")), 1)
        self.assertEqual(len(self.reasoner.requests("task")), 1)

    def test_round_admission_and_l2_artifacts_commit_together(self):
        self.verify("source", "artifact:source:verified")
        projection = self.project()
        with patch.object(self.reasoner, "_put", side_effect=RuntimeError("interrupted write")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.submit(projection)
        self.assertIsNone(self.reasoner.get_by_invocation("one"))
        self.assertEqual(self.rounds.rounds("task"), [])
        self.assertIsNone(self.rounds.budget("task"))
        with closing(self.store.connect()) as db:
            self.assertEqual(db.execute("SELECT kind FROM l2_reason_artifacts").fetchall(),
                             [("projection",)])
        self.assertEqual(self.submit(projection)["round"]["round"], 1)

    def test_node_round_budget_rejection_does_not_persist_output_or_request(self):
        self.verify("source", "artifact:source:verified")
        self.queue.claim(worker="fixture", task_id="task", node_id="consumer")
        self.rounds = NodeRounds(self.store, run_id="run", queue=self.queue,
                                 budget=RoundBudget(0, 10, 2, 1))
        self.reasoner = L2Reasoner(self.rounds, checker=local_checker)
        projection = self.project()
        with self.assertRaises(RoundBudgetExceeded):
            self.submit(projection, "gap", {"question": "Which precision?"})
        self.assertIsNone(self.reasoner.get_by_invocation("one"))
        self.assertEqual(self.reasoner.requests("task"), [])
        self.assertEqual(self.rounds.events("task")[-1]["event"], "BUDGET_REJECTED")
        self.assertEqual(self.reasoner.events("task", "consumer")[-1]["event"], "SUBMISSION_REJECTED")

    def test_local_plan_must_reference_a_local_verification_condition(self):
        self.verify("source", "artifact:source:verified")
        projection = self.project()
        with self.assertRaisesRegex(L2Rejected, "outside the local contract"):
            self.submit(projection, "local_plan", {
                "steps": [{"action": "Compare one numeric value.", "check": "root-integration"}],
            })
        payload = {"steps": [{"action": "Compare one numeric value.", "check": "check-local"}]}
        result = self.submit(projection, "local_plan", payload)
        saved = self.reasoner.read_artifact(result["round"]["output_refs"][0])
        self.assertEqual(saved["payload"], payload)
        self.assertEqual(result["business_status"], "UNKNOWN")

    def test_intermediate_behavior_pass_alone_does_not_authorize_another_round(self):
        self.queue.create_graph("atomic", (
            make_node("solo", "Preserve one validated value.", parent=None),
        ))
        projection = self.reasoner.project("atomic", "solo")
        result = self.reasoner.submit(
            "atomic", "solo", projection_ref=projection["projection_ref"],
            invocation_id="behavior", candidate_id="candidate:behavior", output={
                "target": projection["input"]["target"],
                "kind": "intermediate_behavior",
                "payload": {"behavior": "Preserve the validated value."},
            },
        )
        ref = result["round"]["validator_refs"][0]
        self.assertEqual(self.reasoner.read_artifact(ref)["checks"]["check-local"]["verdict"], "PASS")
        with self.assertRaisesRegex(L2Rejected, "passing checks alone"):
            self.reasoner.project("atomic", "solo", change_kind="feedback", feedback_ref=ref)
        self.assertEqual(len(self.rounds.rounds("atomic", "solo")), 1)

    def passing_checker(self, visible, output):
        return {check: {"verdict": "PASS", "evidence_ref": self.proof}
                for check in visible["goal"]["checks"]}

    def pipeline(self, task_id):
        self.queue.create_graph(task_id, (
            make_node("root", f"Coordinate {task_id}.", parent=None, atomicity=COMPOSITE,
                      obligations=(Obligation(
                          "combine", f"Combine {task_id} stages.", ("source", "consumer"),
                      ),)),
            make_node("source", f"Read {task_id}.", outputs=(VALUE,)),
            make_node("consumer", f"Compute {task_id}.", inputs=(INCOMING,), outputs=(VALUE,),
                      dependencies=(Dependency("source", "value", "incoming"),)),
        ))
        self.queue.record_evidence(task_id, NodeEvidence(
            task_id, "source", 1, (("value", f"artifact:{task_id}:source"),),
            (("check-local", f"check:{task_id}:source"),),
        ))

    def test_noncallable_checker_and_submit_argument_boundaries_reject_before_round(self):
        with self.assertRaisesRegex(ValueError, "independent local checker"):
            L2Reasoner(self.rounds, checker=None)
        self.verify("source", "artifact:source:verified")
        projection = self.project()
        for kwargs, message in (
            ({"close": 1}, "close must be a boolean"),
            ({"attempt": 0}, "positive integer"),
            ({"attempt": -1}, "positive integer"),
            ({"attempt": True}, "positive integer"),
            ({"attempt": 1.5}, "positive integer"),
            ({"tokens_used": -1}, "nonnegative integer"),
            ({"tokens_used": True}, "nonnegative integer"),
            ({"tokens_used": 1.5}, "nonnegative integer"),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(L2Rejected, message) as rejected:
                self.submit(projection, invocation="bad", **kwargs)
            last = self.reasoner.events("task", "consumer")[-1]
            self.assertEqual(last["event_id"], rejected.exception.event_id)
            self.assertEqual(last["event"], "SUBMISSION_REJECTED")
        for field in ("projection_ref", "invocation_id", "candidate_id"):
            with self.subTest(field=field):
                kwargs = {"projection_ref": projection["projection_ref"],
                          "invocation_id": "blank", "candidate_id": "candidate:blank"}
                kwargs[field] = " " if field == "projection_ref" else ""
                with self.assertRaisesRegex(L2Rejected, "nonempty string"):
                    self.reasoner.submit(
                        "task", "consumer",
                        output={"target": projection["input"]["target"], "kind": "binding",
                                "payload": {"outputs": {"value": {"kind": "integer", "value": 2}}}},
                        **kwargs,
                    )
        self.assertEqual(self.rounds.rounds("task"), [])
        self.assertIsNone(self.rounds.budget("task"))
        result = self.submit(projection, attempt=2, tokens_used=0)
        self.assertEqual((result["round"]["round"], result["round"]["attempt"]), (1, 2))
        self.assertEqual(result["round"]["tokens_used"], 0)
        reordered = {
            "payload": {"outputs": {"value": {"value": 2, "kind": "integer"}}},
            "kind": "binding", "target": projection["input"]["target"],
        }
        replay = self.reasoner.submit(
            "task", "consumer", projection_ref=projection["projection_ref"],
            invocation_id="one", candidate_id="candidate:one", output=reordered,
            attempt=2, tokens_used=0,
        )
        self.assertEqual(replay, result)
        self.assertEqual(len(self.rounds.rounds("task")), 1)

    def test_independent_checker_results_and_closure_gates_are_enforced(self):
        self.verify("source", "artifact:source:verified")
        projection = self.project()
        bad_checkers = (
            ({"check-local": {"verdict": "MAYBE", "evidence_ref": "fixture:x"}},
             "invalid independent checker verdict"),
            ({"check-local": {"verdict": "PASS", "evidence_ref": " "}}, "nonempty string"),
            ({"check-local": {"verdict": "PASS", "evidence_ref": "fixture:x", "observation": 7}},
             "nonempty string"),
            ({"root-integration": {"verdict": "PASS", "evidence_ref": "fixture:x"}},
             "structured fields"),
            ({"check-local": "PASS"}, "structured fields"),
            ({"check-local": {"verdict": "PASS", "evidence_ref": "fixture:x"}, "oracle": {}},
             "forbidden visibility field"),
        )
        for checks, message in bad_checkers:
            with self.subTest(message=message), patch.object(
                self.reasoner, "checker", return_value=checks,
            ):
                with self.assertRaisesRegex(L2Rejected, message) as rejected:
                    self.submit(projection, invocation="checker")
                last = self.reasoner.events("task", "consumer")[-1]
                self.assertEqual(last["event_id"], rejected.exception.event_id)
                self.assertEqual(last["event"], "SUBMISSION_REJECTED")
        self.assertEqual(self.rounds.rounds("task"), [])
        with self.assertRaisesRegex(L2Rejected, "all declared output bindings"):
            self.submit(projection, "intermediate_behavior",
                        {"behavior": "Preserve the validated value."}, invocation="behavior", close=True)
        self.queue.create_graph("composite-leaf", (
            make_node("root", "Coordinate a composite leaf.", parent=None, atomicity=COMPOSITE,
                      obligations=(Obligation("cover", "Cover the local leaf.", ("leaf",)),)),
            make_node("leaf", "Local non-atomic work.", parent="root", atomicity=COMPOSITE),
        ))
        composite = L2Reasoner(self.rounds, checker=self.passing_checker)
        leaf_projection = composite.project("composite-leaf", "leaf")
        with self.assertRaisesRegex(L2Rejected, "closure requires an atomic node"):
            composite.submit(
                "composite-leaf", "leaf", projection_ref=leaf_projection["projection_ref"],
                invocation_id="leaf-close", candidate_id="candidate:leaf-close",
                output={"target": leaf_projection["input"]["target"], "kind": "binding",
                        "payload": {"outputs": {}}}, close=True,
            )
        two_checks = Node("root", "Check two independent conditions.", SCOPE,
                          ("check-a", "check-b"), ATOMIC, parent_id=None)
        self.queue.create_graph("two-checks", (two_checks,))
        partial = L2Reasoner(self.rounds, checker=lambda visible, output: {
            "check-a": {"verdict": "PASS", "evidence_ref": self.proof},
        })
        two_projection = partial.project("two-checks", "root")
        with self.assertRaisesRegex(L2Rejected, "closure evidence does not satisfy"):
            partial.submit(
                "two-checks", "root", projection_ref=two_projection["projection_ref"],
                invocation_id="partial-close", candidate_id="candidate:partial-close",
                output={"target": two_projection["input"]["target"], "kind": "binding",
                        "payload": {"outputs": {}}}, close=True,
            )
        self.queue.create_graph("behavior-close", (
            make_node("solo", "Preserve one validated value.", parent=None),
        ))
        behavior = L2Reasoner(self.rounds, checker=local_checker)
        behavior_projection = behavior.project("behavior-close", "solo")
        closed = behavior.submit(
            "behavior-close", "solo", projection_ref=behavior_projection["projection_ref"],
            invocation_id="behavior-close", candidate_id="candidate:behavior-close",
            output={"target": behavior_projection["input"]["target"],
                    "kind": "intermediate_behavior",
                    "payload": {"behavior": "Preserve the validated value."}}, close=True,
        )
        self.assertTrue(closed["node_closed"])
        self.assertEqual(closed["business_status"], "PASS")
        self.assertIsNone(self.queue.graphs.load("behavior-close").evidence_for("solo"))

    def test_round_change_causes_and_independent_failure_are_gated(self):
        self.verify("source", "artifact:source:verified")
        projection = self.project()
        with self.assertRaisesRegex(L2Rejected, "first round cannot cite prior feedback"):
            self.project(change_kind="feedback", feedback_ref="fixture:prior")
        with self.assertRaisesRegex(L2Rejected, "first round cannot cite prior feedback"):
            self.project(feedback_ref="fixture:prior")
        first = self.submit(projection, payload={"outputs": {"value": {"kind": "integer", "value": 3}}})
        feedback = first["round"]["validator_refs"][0]
        with self.assertRaisesRegex(L2Rejected, "explicit change_kind"):
            self.project(change_kind="resample", feedback_ref=feedback)
        with self.assertRaisesRegex(L2Rejected, "gap cause requires a recorded request"):
            self.project(change_kind="gap", feedback_ref=feedback)
        revised = self.project(change_kind="independent_failure", feedback_ref=feedback)
        self.assertEqual(revised["input"]["feedback"]["checks"]["check-local"]["verdict"], "FAIL")
        second = self.submit(revised, invocation="two")
        self.assertEqual(second["round"]["change_kind"], "independent_failure")
        self.assertEqual(second["round"]["change_ref"], feedback)
        second_feedback = second["round"]["validator_refs"][0]
        with self.assertRaisesRegex(L2Rejected, "independent failure requires a failed check"):
            self.project(change_kind="independent_failure", feedback_ref=second_feedback)
        with self.assertRaisesRegex(L2Rejected, "passing checks alone"):
            self.project(change_kind="feedback", feedback_ref=second_feedback)

    def test_primitive_allowlist_is_node_and_version_bound(self):
        self.verify("source", "artifact:source:verified")
        reasoner = L2Reasoner(self.rounds, checker=local_checker, primitive_allowlist={
            ("task", "consumer", 1): [PRIMITIVE, PRIMITIVE + "-2"],
        })
        projected = reasoner.project("task", "consumer", primitive_refs=[PRIMITIVE + "-2", PRIMITIVE])
        self.assertEqual(projected["input"]["primitive_refs"], sorted([PRIMITIVE, PRIMITIVE + "-2"]))
        for allowlist in (
            {("task", "consumer", 2): [PRIMITIVE]},
            {("task", "source", 1): [PRIMITIVE]},
            {("other", "consumer", 1): [PRIMITIVE]},
        ):
            with self.subTest(allowlist=allowlist):
                other = L2Reasoner(self.rounds, checker=local_checker, primitive_allowlist=allowlist)
                with self.assertRaisesRegex(L2Rejected, "allowlist"):
                    other.project("task", "consumer", primitive_refs=[PRIMITIVE])
        for bad in (["a", "a"], [" "], "not-a-list"):
            with self.subTest(bad=bad), self.assertRaisesRegex(L2Rejected, "references|nonempty|expected"):
                L2Reasoner(self.rounds, checker=local_checker,
                           primitive_allowlist={("task", "consumer", 1): bad})
        self.queue.revise_graph(
            "task", (*self.nodes[:2], replace(self.nodes[2], contract="Check one revised numeric value."),
                     *self.nodes[3:]), expected_revision=1,
        )
        with self.assertRaisesRegex(L2Rejected, "allowlist"):
            reasoner.project("task", "consumer", primitive_refs=[PRIMITIVE])
        revised = L2Reasoner(self.rounds, checker=local_checker, primitive_allowlist={
            ("task", "consumer", 2): [PRIMITIVE],
        })
        self.assertEqual(
            revised.project("task", "consumer", primitive_refs=[PRIMITIVE])["input"]["primitive_refs"],
            [PRIMITIVE],
        )

    def test_stop_and_typed_hole_are_nonclosing_outcomes(self):
        self.verify("source", "artifact:source:verified")
        projection = self.project()
        with patch.object(self.reasoner, "checker", side_effect=AssertionError("checker must not run")):
            stopped = self.submit(projection, "stop", {"reason": "Missing verified local evidence."},
                                  invocation="stop-one")
        self.assertEqual((stopped["business_status"], stopped["node_closed"]), ("UNKNOWN", False))
        validator = self.reasoner.read_artifact(stopped["round"]["validator_refs"][0])
        self.assertEqual(validator["checks"], {})
        self.assertEqual(validator["check_execution"], "NOT_RUN")
        self.assertEqual(validator["reason_code"], "stop_action")
        self.assertIsNone(self.queue.graphs.load("task").evidence_for("consumer"))
        next_projection = self.project(
            change_kind="feedback", feedback_ref=stopped["round"]["validator_refs"][0],
        )
        with self.assertRaisesRegex(L2Rejected, "CLOSE_NOT_ADMISSIBLE"):
            self.submit(next_projection, "stop", {"reason": "Still missing."},
                        invocation="stop-two", close=True)
        self.assertEqual(len(self.rounds.rounds("task")), 1)
        self.queue.create_graph("hole", (make_node("root", "Verify one checked value.", parent=None),))
        hole = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
        projected = hole.project("hole", "root")
        hole_output = {
            "target": projected["input"]["target"], "kind": "typed_hole",
            "payload": {"reason": "A checked rule is still missing."},
        }
        with self.assertRaisesRegex(L2Rejected, "CLOSE_NOT_ADMISSIBLE"):
            hole.submit(
                "hole", "root", projection_ref=projected["projection_ref"],
                invocation_id="hole-close", candidate_id="candidate:hole-close",
                output=hole_output, close=True,
            )
        result = hole.submit(
            "hole", "root", projection_ref=projected["projection_ref"],
            invocation_id="hole", candidate_id="candidate:hole",
            output=hole_output,
        )
        self.assertEqual((result["business_status"], result["node_closed"]), ("UNKNOWN", False))
        validator = hole.read_artifact(result["round"]["validator_refs"][0])
        self.assertEqual(validator["checks"], {})
        self.assertEqual(validator["check_execution"], "NOT_RUN")
        self.assertEqual(validator["reason_code"], "typed_hole")
        self.assertIsNone(self.queue.graphs.load("hole").evidence_for("root"))

    def test_recursive_parent_waits_for_obligations_and_rejects_stale_local_results(self):
        def build(task_id, mode):
            root = make_node(
                "root", f"Combine {task_id} alternatives.", parent=None, atomicity=COMPOSITE,
                obligations=(Obligation("combine", f"Combine {task_id} work.", ("fast", "slow"), mode),),
            )
            self.queue.create_graph(task_id, (
                root,
                make_node("fast", f"Fast {task_id} result.", outputs=(VALUE,)),
                make_node("slow", f"Slow {task_id} result.", outputs=(VALUE,)),
            ))
        def decide(request):
            ranked = sorted(item["node_id"] for item in request["candidates"])
            return {"decided_by": "L2", "selected_node_id": ranked[0],
                    "basis": "Fixture local behavior review selects the first ranked legal alternative."}
        for task_id, mode in (("recursive-or", "OR"), ("recursive-and", "AND")):
            with self.subTest(task_id=task_id):
                build(task_id, mode)
                reasoner = L2Reasoner(
                    self.rounds, checker=self.passing_checker, recursive=True,
                    or_selection_decision=decide,
                )
                with self.assertRaisesRegex(L2Rejected, "parent obligations are not ready"):
                    reasoner.project(task_id, "root")
                self.queue.record_evidence(task_id, NodeEvidence(
                    task_id, "fast", 1, (("value", f"artifact:{task_id}:fast"),),
                    (("check-local", f"check:{task_id}:fast"),),
                ))
                if mode == "AND":
                    with self.assertRaisesRegex(L2Rejected, "parent obligations are not ready"):
                        reasoner.project(task_id, "root")
                    self.queue.record_evidence(task_id, NodeEvidence(
                        task_id, "slow", 1, (("value", f"artifact:{task_id}:slow"),),
                        (("check-local", f"check:{task_id}:slow"),),
                    ))
                projected = reasoner.project(task_id, "root")
                expected = [{"value": f"artifact:{task_id}:fast"}]
                if mode == "AND":
                    expected.append({"value": f"artifact:{task_id}:slow"})
                self.assertEqual(projected["input"]["local_results"], {"combine": expected})
        task_id = "recursive-or"
        reasoner = L2Reasoner(
            self.rounds, checker=self.passing_checker, recursive=True,
            or_selection_decision=decide,
        )
        old = reasoner.project(task_id, "root")
        self.queue.record_evidence(task_id, NodeEvidence(
            task_id, "slow", 1, (("value", f"artifact:{task_id}:slow"),),
            (("check-local", f"check:{task_id}:slow"),),
        ))
        with self.assertRaisesRegex(L2Rejected, "stale local child results"):
            reasoner.submit(
                task_id, "root", projection_ref=old["projection_ref"],
                invocation_id="stale-child", candidate_id="candidate:stale-child",
                output={"target": old["input"]["target"], "kind": "binding",
                        "payload": {"outputs": {}}},
            )
        self.assertEqual(self.rounds.rounds(task_id), [])
        fresh = reasoner.project(task_id, "root")
        self.assertEqual(fresh["input"]["local_results"], {"combine": [
            {"value": f"artifact:{task_id}:fast"},
        ]})
        closed = reasoner.submit(
            task_id, "root", projection_ref=fresh["projection_ref"],
            invocation_id="close-parent", candidate_id="candidate:close-parent",
            output={"target": fresh["input"]["target"], "kind": "binding",
                    "payload": {"outputs": {}}}, close=True,
        )
        self.assertTrue(closed["node_closed"])
        self.assertEqual(closed["business_status"], "PASS")
        graph = self.queue.graphs.load(task_id)
        root = next(node for node in graph.nodes if node.node_id == "root")
        choices = reasoner.closure_choices(graph, root)
        self.assertEqual(len(choices), 1)
        self.assertEqual(choices, (("combine", "fast"),))
        self.assertIsNotNone(graph.evidence_for(choices[0][1]))
        with closing(self.store.connect()) as db:
            selection = or_selection.node_selections(
                db, self.store, run_id="run", graph=graph, node_id="root",
            )
        self.assertEqual(selection, {"root": {"combine": "fast"}})


    def test_direct_l2_or_gate_unique_zero_multi_and_authorized_decision(self):
        def build(task_id):
            root = make_node(
                "root", f"Combine {task_id} alternatives.", parent=None,
                atomicity=COMPOSITE,
                obligations=(Obligation(
                    "pick", f"Pick one {task_id} alternative.", ("fast", "slow"), mode="OR",
                ),),
            )
            self.queue.create_graph(task_id, (
                root,
                make_node("fast", f"Fast {task_id} result.", outputs=(VALUE,)),
                make_node("slow", f"Slow {task_id} result.", outputs=(VALUE,)),
            ))

        def evidence(task_id, node_id):
            return NodeEvidence(
                task_id, node_id, 1, (("value", f"artifact:{task_id}:{node_id}"),),
                (("check-local", f"check:{task_id}:{node_id}"),),
            )

        build("l2-or-zero")
        reasoner = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
        with self.assertRaisesRegex(L2Rejected, "parent obligations are not ready"):
            reasoner.project("l2-or-zero", "root")

        build("l2-or-unique")
        self.queue.record_evidence("l2-or-unique", evidence("l2-or-unique", "fast"))
        reasoner = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
        projected = reasoner.project("l2-or-unique", "root")
        self.assertEqual(projected["input"]["local_results"], {
            "pick": [{"value": "artifact:l2-or-unique:fast"}],
        })
        graph = self.queue.graphs.load("l2-or-unique")
        root = next(node for node in graph.nodes if node.node_id == "root")
        with closing(self.store.connect()) as db:
            credentials = or_selection.graph_selection_credentials(
                db, self.store, run_id="run", graph=graph,
            )
        credential = credentials[("root", "pick")]
        self.assertEqual((credential["policy"], credential["selected_node_id"]),
                         ("runtime.unique_legal_candidate", "fast"))
        or_selection.validate_selection_credential(
            graph, root, root.obligations[0], credential, run_id="run",
        )
        closed = reasoner.submit(
            "l2-or-unique", "root", projection_ref=projected["projection_ref"],
            invocation_id="close-or-unique", candidate_id="candidate:close-or-unique",
            output={"target": projected["input"]["target"], "kind": "binding",
                    "payload": {"outputs": {}}}, close=True,
        )
        self.assertTrue(closed["node_closed"])
        graph = self.queue.graphs.load("l2-or-unique")
        root = next(node for node in graph.nodes if node.node_id == "root")
        self.assertIsNone(graph.evidence_for("root"))
        self.assertEqual(reasoner.closure_choices(graph, root), (("pick", "fast"),))

        build("l2-or-multi")
        self.queue.record_evidence("l2-or-multi", evidence("l2-or-multi", "fast"))
        self.queue.record_evidence("l2-or-multi", evidence("l2-or-multi", "slow"))
        uncovered = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
        with self.assertRaises(or_selection.SelectionUncovered):
            uncovered.project("l2-or-multi", "root")
        with closing(self.store.connect()) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM recursive_or_selections WHERE run_id=? AND task_id=?",
                ("run", "l2-or-multi"),
            ).fetchone()[0]
        self.assertEqual(count, 0)

        requests = []
        def decide(request):
            requests.append(request)
            return {"decided_by": "L2", "selected_node_id": "slow",
                    "basis": "L2 reviewed both local behaviors."}
        authorized = L2Reasoner(
            self.rounds, checker=self.passing_checker, recursive=True,
            or_selection_decision=decide,
        )
        selected = authorized.project("l2-or-multi", "root")
        self.assertEqual(selected["input"]["local_results"], {
            "pick": [{"value": "artifact:l2-or-multi:slow"}],
        })
        self.assertEqual(len(requests), 1)
        graph = self.queue.graphs.load("l2-or-multi")
        root = next(node for node in graph.nodes if node.node_id == "root")
        with closing(self.store.connect()) as db:
            credential = or_selection.graph_selection_credentials(
                db, self.store, run_id="run", graph=graph,
            )[("root", "pick")]
        self.assertEqual((credential["decided_by"], credential["selected_node_id"]),
                         ("L2", "slow"))
        closed = authorized.submit(
            "l2-or-multi", "root", projection_ref=selected["projection_ref"],
            invocation_id="close-or-multi", candidate_id="candidate:close-or-multi",
            output={"target": selected["input"]["target"], "kind": "binding",
                    "payload": {"outputs": {}}}, close=True,
        )
        self.assertTrue(closed["node_closed"])
        graph = self.queue.graphs.load("l2-or-multi")
        root = next(node for node in graph.nodes if node.node_id == "root")
        self.assertIsNone(graph.evidence_for("root"))
        self.assertEqual(authorized.closure_choices(graph, root), (("pick", "slow"),))

    def test_budget_exhaustion_and_no_progress_stop_are_bounded(self):
        self.pipeline("calls")
        rounds = NodeRounds(self.store, run_id="run", queue=self.queue,
                            budget=RoundBudget(1, 100, 8, 3))
        reasoner = L2Reasoner(rounds, checker=local_checker)
        first_projection = reasoner.project("calls", "consumer")
        bad = {"outputs": {"value": {"kind": "integer", "value": 3}}}
        first = reasoner.submit(
            "calls", "consumer", projection_ref=first_projection["projection_ref"],
            invocation_id="calls-one", candidate_id="candidate:calls-one",
            output={"target": first_projection["input"]["target"], "kind": "binding", "payload": bad},
        )
        second_projection = reasoner.project(
            "calls", "consumer", change_kind="independent_failure",
            feedback_ref=first["round"]["validator_refs"][0],
        )
        with self.assertRaisesRegex(RoundBudgetExceeded, "root_invocation_budget"):
            reasoner.submit(
                "calls", "consumer", projection_ref=second_projection["projection_ref"],
                invocation_id="calls-two", candidate_id="candidate:calls-two",
                output={"target": second_projection["input"]["target"], "kind": "binding", "payload": bad},
            )
        self.assertEqual(len(rounds.rounds("calls")), 1)
        self.assertEqual(rounds.budget("calls")["used_invocations"], 1)
        self.assertEqual(rounds.budget("calls")["remaining_invocations"], 0)
        self.assertTrue(any(
            event["event"] == "BUDGET_REJECTED"
            and event["detail"].get("reason") == "root_invocation_budget"
            for event in rounds.events("calls")
        ))

        self.pipeline("tokens")
        rounds = NodeRounds(self.store, run_id="run", queue=self.queue,
                            budget=RoundBudget(4, 5, 8, 3))
        reasoner = L2Reasoner(rounds, checker=local_checker)
        first_projection = reasoner.project("tokens", "consumer")
        first = reasoner.submit(
            "tokens", "consumer", projection_ref=first_projection["projection_ref"],
            invocation_id="tokens-one", candidate_id="candidate:tokens-one", tokens_used=5,
            output={"target": first_projection["input"]["target"], "kind": "binding", "payload": bad},
        )
        second_projection = reasoner.project(
            "tokens", "consumer", change_kind="independent_failure",
            feedback_ref=first["round"]["validator_refs"][0],
        )
        with self.assertRaisesRegex(RoundBudgetExceeded, "root_token_budget"):
            reasoner.submit(
                "tokens", "consumer", projection_ref=second_projection["projection_ref"],
                invocation_id="tokens-two", candidate_id="candidate:tokens-two", tokens_used=1,
                output={"target": second_projection["input"]["target"], "kind": "binding", "payload": bad},
            )
        self.assertEqual(rounds.budget("tokens")["used_tokens"], 5)
        self.assertEqual(len(rounds.rounds("tokens")), 1)

        self.pipeline("stall")
        rounds = NodeRounds(self.store, run_id="run", queue=self.queue,
                            budget=RoundBudget(8, 100, 8, 1))
        reasoner = L2Reasoner(rounds, checker=local_checker)
        first_projection = reasoner.project("stall", "consumer")
        first = reasoner.submit(
            "stall", "consumer", projection_ref=first_projection["projection_ref"],
            invocation_id="stall-one", candidate_id="candidate:stall-one",
            output={"target": first_projection["input"]["target"], "kind": "binding", "payload": bad},
        )
        second_projection = reasoner.project(
            "stall", "consumer", change_kind="independent_failure",
            feedback_ref=first["round"]["validator_refs"][0],
        )
        repeated = reasoner.submit(
            "stall", "consumer", projection_ref=second_projection["projection_ref"],
            invocation_id="stall-two", candidate_id="candidate:stall-two",
            output={"target": second_projection["input"]["target"], "kind": "binding", "payload": bad},
        )
        self.assertTrue(repeated["round"]["no_progress"])
        self.assertEqual(rounds.budget("stall", "consumer")["status"], "STOPPED_NO_PROGRESS")
        self.assertTrue(any(event["event"] == "STOPPED_NO_PROGRESS" for event in rounds.events("stall")))
        third_projection = reasoner.project(
            "stall", "consumer", change_kind="independent_failure",
            feedback_ref=repeated["round"]["validator_refs"][0],
        )
        with self.assertRaisesRegex(RoundStopped, "STOPPED_NO_PROGRESS"):
            reasoner.submit(
                "stall", "consumer", projection_ref=third_projection["projection_ref"],
                invocation_id="stall-three", candidate_id="candidate:stall-three",
                output={"target": third_projection["input"]["target"], "kind": "binding", "payload": bad},
            )
        self.assertEqual(len(rounds.rounds("stall")), 2)

    def test_cross_node_projection_and_invocation_reuse_are_rejected(self):
        self.queue.create_graph("cross", (
            make_node("root", "Coordinate cross checks.", parent=None, atomicity=COMPOSITE,
                      obligations=(Obligation("cover", "Cover both cross checks.", ("alpha", "beta")),)),
            make_node("alpha", "Compute alpha.", outputs=(VALUE,)),
            make_node("beta", "Compute beta.", outputs=(VALUE,)),
        ))
        reasoner = L2Reasoner(self.rounds, checker=local_checker)
        beta = reasoner.project("cross", "beta")
        with self.assertRaisesRegex(L2Rejected, "different task or node"):
            reasoner.submit(
                "cross", "alpha", projection_ref=beta["projection_ref"],
                invocation_id="cross", candidate_id="candidate:cross",
                output={"target": beta["input"]["target"], "kind": "binding",
                        "payload": {"outputs": {"value": {"kind": "integer", "value": 2}}}},
            )
        self.queue.record_evidence("cross", NodeEvidence(
            "cross", "beta", 1, (("value", "artifact:cross:beta"),),
            (("check-local", "check:cross:beta"),),
        ))
        with self.assertRaisesRegex(L2Rejected, "already closed"):
            reasoner.project("cross", "beta")
        with self.assertRaisesRegex(L2Rejected, "decomposed nodes"):
            self.reasoner.project("task", "section")
        with self.assertRaisesRegex(L2Rejected, "unknown task graph"):
            self.reasoner.project("missing", "consumer")
        with self.assertRaisesRegex(L2Rejected, "unknown node"):
            self.reasoner.project("task", "missing")
        alpha = reasoner.project("cross", "alpha")
        self.rounds.submit(
            task_id="cross", node_id="beta", role="L1", invocation_id="shared",
            candidate_id="candidate:l1", input_refs=("ref:in",), output_refs=("ref:out",),
            validator_refs=("ref:val",),
        )
        with self.assertRaisesRegex(L2Rejected, "another Work Item"):
            reasoner.submit(
                "cross", "alpha", projection_ref=alpha["projection_ref"],
                invocation_id="shared", candidate_id="candidate:shared",
                output={"target": alpha["input"]["target"], "kind": "binding",
                        "payload": {"outputs": {"value": {"kind": "integer", "value": 2}}}},
            )
        accepted = reasoner.submit(
            "cross", "alpha", projection_ref=alpha["projection_ref"],
            invocation_id="alpha-one", candidate_id="candidate:alpha-one",
            output={"target": alpha["input"]["target"], "kind": "binding",
                    "payload": {"outputs": {"value": {"kind": "integer", "value": 2}}}},
        )
        replay = reasoner.submit(
            "cross", "alpha", projection_ref=alpha["projection_ref"],
            invocation_id="alpha-one", candidate_id="candidate:alpha-one",
            output={"payload": {"outputs": {"value": {"value": 2, "kind": "integer"}}},
                    "kind": "binding", "target": alpha["input"]["target"]},
        )
        self.assertEqual(replay, accepted)
        with self.assertRaisesRegex(L2Rejected, "different payload"):
            reasoner.submit(
                "cross", "alpha", projection_ref=alpha["projection_ref"],
                invocation_id="alpha-one", candidate_id="candidate:alpha-one",
                output={"target": alpha["input"]["target"], "kind": "binding",
                        "payload": {"outputs": {"value": {"kind": "integer", "value": 2}}}},
                close=True,
            )
        self.assertEqual(len(self.rounds.rounds("cross", "alpha")), 1)

    def test_sensitive_payloads_and_tampered_artifacts_are_rejected_without_rounds(self):
        self.verify("source", "artifact:source:verified")
        projection = self.project()
        secret = "bearer fixture-secret-marker"
        with self.assertRaisesRegex(L2Rejected, "safe JSON") as rejected:
            self.submit(projection, payload={
                "outputs": {"value": {"kind": "string", "value": secret}},
            }, invocation="secret")
        self.assertEqual(self.reasoner.events("task", "consumer")[-1]["event_id"],
                         rejected.exception.event_id)
        self.assertNotIn("fixture-secret-marker",
                         repr(self.reasoner.events("task", "consumer")[-1]))
        self.assertEqual(self.rounds.rounds("task"), [])
        self.assertIsNone(self.rounds.budget("task"))
        with closing(self.store.connect()) as db, db:
            row = db.execute(
                "SELECT payload FROM l2_reason_artifacts WHERE run_id=? AND ref=?",
                ("run", projection["projection_ref"]),
            ).fetchone()
            payload = json.loads(row[0])
            payload["input"]["goal"]["contract"] = "Tampered projection."
            db.execute(
                "UPDATE l2_reason_artifacts SET payload=? WHERE run_id=? AND ref=?",
                (json.dumps(payload), "run", projection["projection_ref"]),
            )
        with self.assertRaisesRegex(L2Rejected, "digest mismatch"):
            self.reasoner.read_artifact(projection["projection_ref"])
        with self.assertRaisesRegex(L2Rejected, "digest mismatch"):
            self.submit(projection, invocation="tampered")
        with self.assertRaisesRegex(L2Rejected, "unknown L2 artifact"):
            self.reasoner.read_artifact("l2:missing")
        self.assertEqual(self.rounds.rounds("task"), [])

    def test_invalid_output_shapes_reject_with_durable_events(self):
        self.verify("source", "artifact:source:verified")
        projection = self.project()
        base = {"target": projection["input"]["target"], "kind": "binding",
                "payload": {"outputs": {"value": {"kind": "integer", "value": 2}}}}
        cases = (
            ([], "structured fields"),
            ({**base, "extra": "marker"}, "structured fields"),
            ({key: value for key, value in base.items() if key != "payload"}, "structured fields"),
            ({**base, "kind": "resume"}, "unknown L2 output kind"),
            ({**base, "payload": {}}, "structured fields"),
            ({**base, "payload": {"steps": []}, "kind": "local_plan"}, "needs verifiable steps"),
            ({**base, "payload": {"steps": [{"action": " ", "check": "check-local"}]},
              "kind": "local_plan"}, "nonempty string"),
            ({**base, "payload": {"outputs": {}}}, "structured fields"),
            ({**base, "payload": {"goal": "Isolate one part.",
                                  "scope": {"reads": [], "writes": []}, "checks": []},
              "kind": "child_proposal"}, "independent verification"),
            ({**base, "payload": {"goal": "Isolate one part.",
                                  "scope": {"reads": [], "writes": []},
                                  "checks": ["check-local"], "contract_change": " "},
              "kind": "child_proposal"}, "nonempty string"),
            ({**base, "payload": {"input_port": "incoming"}, "kind": "gap"}, "structured fields"),
            ({**base, "payload": {"question": " "}, "kind": "gap"}, "nonempty string"),
            ({**base, "payload": {}, "kind": "stop"}, "structured fields"),
            ({**base, "payload": {"reason": " "}, "kind": "stop"}, "nonempty string"),
        )
        for index, (output, message) in enumerate(cases):
            with self.subTest(index=index), self.assertRaisesRegex(L2Rejected, message) as rejected:
                self.reasoner.submit(
                    "task", "consumer", projection_ref=projection["projection_ref"],
                    invocation_id=f"bad-{index}", candidate_id=f"candidate:bad-{index}",
                    output=output,
                )
            last = self.reasoner.events("task", "consumer")[-1]
            self.assertEqual(last["event_id"], rejected.exception.event_id)
            self.assertEqual(last["event"], "SUBMISSION_REJECTED")
            self.assertNotIn("marker", repr(last))
        self.assertEqual(self.rounds.rounds("task"), [])
        self.assertIsNone(self.rounds.budget("task"))

    def test_recursive_behavior_requires_frozen_validation_and_selected_primitives(self):
        self.verify("source", "artifact:source:verified")
        bundle, _, _ = elaborate_reverse("def rule(): return abs(7)")
        recursive = L2Reasoner(
            self.rounds, checker=self.passing_checker, recursive=True,
            primitive_allowlist={("task", "consumer", 1): ["int.absolute"]},
        )
        projection = recursive.project("task", "consumer", primitive_refs=["int.absolute"])
        target = projection["input"]["target"]

        def submit(output, invocation):
            return recursive.submit(
                "task", "consumer", projection_ref=projection["projection_ref"],
                invocation_id=invocation, candidate_id=f"candidate:{invocation}", output=output,
            )

        malformed = {
            "target": target, "kind": "intermediate_behavior",
            "payload": {"behavior": {"bir": {}, "bcs": {}}},
        }
        with self.assertRaisesRegex(L2Rejected, "frozen validator|behavior"):
            submit(malformed, "malformed-behavior")
        unselected = {
            "target": target, "kind": "intermediate_behavior",
            "primitive_refs": [], "payload": {"behavior": bundle},
        }
        with self.assertRaisesRegex(L2Rejected, "selected candidates|authorized candidates"):
            submit(unselected, "unselected-primitive")
        self.assertEqual(self.rounds.rounds("task"), [])
        accepted = submit({
            "target": target, "kind": "intermediate_behavior",
            "primitive_refs": ["int.absolute"], "payload": {"behavior": bundle},
        }, "verified-behavior")
        self.assertEqual(accepted["work_status"], "DONE")
        self.assertFalse(accepted["node_closed"])
        self.assertEqual(len(self.rounds.rounds("task", "consumer")), 1)

    def test_recursive_checker_evidence_must_resolve_to_store_artifacts(self):
        self.queue.create_graph("proof-gate", (
            make_node("root", "Verify one checked value.", parent=None),
        ))
        missing = lambda visible, output: {
            "check-local": {"verdict": "PASS", "evidence_ref": "fixture:not-in-store"},
        }
        reasoner = L2Reasoner(self.rounds, checker=missing, recursive=True)
        projection = reasoner.project("proof-gate", "root")
        with self.assertRaisesRegex(L2Rejected, "evidence is unavailable"):
            reasoner.submit(
                "proof-gate", "root", projection_ref=projection["projection_ref"],
                invocation_id="missing-proof", candidate_id="candidate:missing-proof",
                output={"target": projection["input"]["target"], "kind": "binding",
                        "payload": {"outputs": {}}},
            )
        self.assertEqual(self.rounds.rounds("proof-gate"), [])
        good = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
        accepted = good.submit(
            "proof-gate", "root", projection_ref=projection["projection_ref"],
            invocation_id="readable-proof", candidate_id="candidate:readable-proof",
            output={"target": projection["input"]["target"], "kind": "binding",
                    "payload": {"outputs": {}}},
        )
        self.assertEqual(accepted["work_status"], "DONE")

    def test_parts_and_decomposed_node_proposals_are_locally_gated(self):
        self.queue.create_graph("parts", (
            make_node(
                "root", "Propose one local part.", parent=None, atomicity=COMPOSITE,
                obligations=(Obligation("duty", "Delegate the local duty.",
                                        checks=("check-local",)),),
            ),
        ))
        reasoner = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
        projection = reasoner.project("parts", "root")
        target = projection["input"]["target"]

        def submit(payload, invocation):
            return reasoner.submit(
                "parts", "root", projection_ref=projection["projection_ref"],
                invocation_id=invocation, candidate_id=f"candidate:{invocation}",
                output={"target": target, "kind": "child_proposal", "payload": payload},
            )

        with self.assertRaisesRegex(L2Rejected, "parts must be a nonempty object"):
            submit({"goal": "Split.", "scope": {"reads": [], "writes": []},
                    "checks": ["check-local"], "parts": {}}, "empty-parts")
        with self.assertRaisesRegex(L2Rejected, "missing structured fields"):
            submit({"parts": {"part": {"goal": "Incomplete."}}}, "bad-part")
        valid = {"parts": {"part": {
            "goal": "Perform one local step.", "outputs": {"value": "integer"},
            "duties": {"duty": [{
                "requirement": "Own the local duty.",
                "checks": [{"method": "Check the value."}],
            }]},
        }}}
        accepted = submit(valid, "valid-part")
        self.assertEqual(accepted["proposal"]["status"], "PROPOSED")

        self.queue.create_graph("decomposed", (
            make_node(
                "root", "Coordinate one decomposed node.", parent=None, atomicity=COMPOSITE,
                obligations=(Obligation("duty", "Delegate to leaf.", ("leaf",)),),
            ),
            make_node("leaf", "Produce the leaf value.", parent="root", outputs=(VALUE,)),
        ))
        self.queue.record_evidence("decomposed", NodeEvidence(
            "decomposed", "leaf", 1, (("value", "artifact:decomposed:leaf"),),
            (("check-local", "proof:decomposed:leaf"),),
        ))
        parent_reasoner = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
        parent_projection = parent_reasoner.project("decomposed", "root")
        with self.assertRaisesRegex(L2Rejected, "already decomposed"):
            parent_reasoner.submit(
                "decomposed", "root", projection_ref=parent_projection["projection_ref"],
                invocation_id="ordinary-revise", candidate_id="candidate:ordinary-revise",
                output={"target": parent_projection["input"]["target"],
                        "kind": "child_proposal",
                        "payload": {"goal": "Replace the leaf.",
                                    "scope": {"reads": [], "writes": []},
                                    "checks": ["check-local"]}},
            )

    def test_gap_expired_requires_a_settled_l0_request(self):
        self.verify("source", "artifact:source:verified")
        work = self.queue.claim(worker="fixture", task_id="task", node_id="consumer")
        recursive = L2Reasoner(self.rounds, checker=local_checker, recursive=True)
        projection = recursive.project("task", "consumer")
        first = recursive.submit(
            "task", "consumer", projection_ref=projection["projection_ref"],
            invocation_id="gap-before-revise", candidate_id="candidate:gap-before-revise",
            output={"target": projection["input"]["target"], "kind": "gap",
                    "payload": {"question": "Which local precision?"}},
        )
        request = first["request"]
        l0 = L0Recovery(self.store, run_id="run")
        l0_request = l0.request_gap(
            task_id="task", node_id="consumer", work_item_id=work["work_item_id"],
            graph_revision=1, gap_key=request["request_id"],
            description="Which local precision?", invocation_id="l0-gap-1",
            requested_fact="local_context",
        )
        self.queue.revise_graph(
            "task", (*self.nodes[:2], replace(self.nodes[2], contract="Check a revised numeric value."),
                     *self.nodes[3:]), expected_revision=1,
        )
        with self.assertRaisesRegex(L2Rejected, "still pending"):
            recursive.project("task", "consumer", change_kind="feedback",
                              feedback_ref=first["round"]["validator_refs"][0])
        l0.abandon(l0_request["request_id"], reason="request graph revision superseded", retry=False)
        expired = recursive.project("task", "consumer", change_kind="feedback",
                                    feedback_ref=first["round"]["validator_refs"][0])
        self.assertEqual(expired["input"]["feedback"]["kind"], "gap_expired")
        self.assertEqual(expired["input"]["feedback"]["reason_code"],
                         "graph_revision_superseded")

    def test_gap_claim_verifier_supports_an_alternate_queue_adapter(self):
        self.verify("source", "artifact:source:verified")
        reasoner = L2Reasoner(
            self.rounds, checker=local_checker,
            gap_claim_verifier=lambda db, graph, node_id: "external-work-1",
        )
        projection = reasoner.project("task", "consumer")
        result = reasoner.submit(
            "task", "consumer", projection_ref=projection["projection_ref"],
            invocation_id="external-gap", candidate_id="candidate:external-gap",
            output={"target": projection["input"]["target"], "kind": "gap",
                    "payload": {"question": "Which local precision?"}},
        )
        self.assertEqual(result["request"]["work_item_id"], "external-work-1")
        self.pipeline("task-strict")
        strict = L2Reasoner(self.rounds, checker=local_checker,
                            gap_claim_verifier=lambda db, graph, node_id: None)
        strict_projection = strict.project("task-strict", "consumer")
        with self.assertRaisesRegex(L2Rejected, "CLAIM_REQUIRED"):
            strict.submit(
                "task-strict", "consumer", projection_ref=strict_projection["projection_ref"],
                invocation_id="claim-required", candidate_id="candidate:claim-required",
                output={"target": strict_projection["input"]["target"], "kind": "gap",
                        "payload": {"question": "Which local precision?"}},
            )

    def test_unbound_envelopes_use_ingress_audit_without_fake_identity(self):
        with self.assertRaises(L2Rejected) as projected:
            self.reasoner.project(" ", "consumer")
        with self.assertRaises(L2Rejected) as submitted:
            self.reasoner.submit(
                " ", "consumer", projection_ref="not-used", invocation_id="secret-invocation",
                candidate_id="candidate", output={},
            )
        self.assertIsNotNone(projected.exception.ingress_id)
        self.assertIsNotNone(submitted.exception.ingress_id)
        events = self.reasoner.ingress_events()
        self.assertEqual(len(events), 2)
        self.assertEqual([event["entrypoint"] for event in events],
                         ["L2.project", "L2.submit"])
        self.assertTrue(all(event["decision"] == "REJECTED" for event in events))
        self.assertNotIn("secret-invocation", str(events))
        with closing(self.store.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM l2_reason_events").fetchone(), (0,))

    def test_projection_does_not_invent_checks_and_hidden_threshold_is_explicit(self):
        parent = Node(
            "root", "Coordinate empty checks.", SCOPE, (),
            Atomicity(True, False, True, False, "needs decomposition"), parent_id=None,
            obligations=(Obligation("combine", "Combine the leaf.", ("leaf",)),),
        )
        leaf = make_node("leaf", "Produce the leaf value.", parent="root", outputs=(VALUE,))
        self.queue.create_graph("no-checks", (parent, leaf))
        self.queue.record_evidence("no-checks", NodeEvidence(
            "no-checks", "leaf", 1, (("value", "artifact:no-checks:leaf"),),
            (("check-local", "proof:no-checks:leaf"),),
        ))
        recursive = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
        projection = recursive.project("no-checks", "root")
        self.assertEqual(projection["input"]["goal"]["checks"], [])
        with self.assertRaisesRegex(L2Rejected, "outside the local contract"):
            recursive.submit(
                "no-checks", "root", projection_ref=projection["projection_ref"],
                invocation_id="synthetic-check", candidate_id="candidate:synthetic-check",
                output={"target": projection["input"]["target"], "kind": "local_plan",
                        "payload": {"steps": [{"action": "Inspect.",
                                                "check": "l2_structure"}]}},
            )

        root_node = Node(
            "root", "Coordinate the short sibling.", SCOPE, ("check-local",),
            Atomicity(False, False, True, False, "needs children"), parent_id=None,
            obligations=(Obligation("duty", "Delegate both children.", ("target", "sibling")),),
        )
        target_node = make_node("target", "Target local work.", parent="root", outputs=(VALUE,))
        sibling_node = make_node("sibling", "x", parent="root", outputs=(VALUE,))
        self.queue.create_graph("threshold", (root_node, target_node, sibling_node))
        passing = lambda visible, output: {
            "check-local": {"verdict": "PASS", "evidence_ref": self.proof},
        }
        default = L2Reasoner(self.rounds, checker=passing)
        projection = default.project("threshold", "target")
        payload = {"behavior": "prefix x suffix"}
        strict = L2Reasoner(self.rounds, checker=passing, hidden_match_min_length=1)
        with self.assertRaisesRegex(L2Rejected, "cross-node"):
            strict.submit(
                "threshold", "target", projection_ref=projection["projection_ref"],
                invocation_id="strict-threshold", candidate_id="candidate:strict-threshold",
                output={"target": projection["input"]["target"],
                        "kind": "intermediate_behavior", "payload": payload},
            )
        default.submit(
            "threshold", "target", projection_ref=projection["projection_ref"],
            invocation_id="default-threshold", candidate_id="candidate:default-threshold",
            output={"target": projection["input"]["target"],
                    "kind": "intermediate_behavior", "payload": payload},
        )
        with self.assertRaisesRegex(ValueError, "positive integer"):
            L2Reasoner(self.rounds, checker=passing, hidden_match_min_length=0)

    def test_recursive_feedback_preserves_observation_diagnostics(self):
        self.queue.create_graph("observe", (
            make_node("root", "Compare one local value.", parent=None),
        ))
        failed = lambda visible, output: {
            "check-local": {
                "verdict": "FAIL", "evidence_ref": self.proof,
                "observation": "local check observed 3 instead of 2",
            },
        }
        reasoner = L2Reasoner(self.rounds, checker=failed, recursive=True)
        projection = reasoner.project("observe", "root")
        first = reasoner.submit(
            "observe", "root", projection_ref=projection["projection_ref"],
            invocation_id="observe-one", candidate_id="candidate:observe-one",
            output={"target": projection["input"]["target"], "kind": "binding",
                    "payload": {"outputs": {}}},
        )
        self.assertEqual(first["business_status"], "FAIL")
        with self.assertRaisesRegex(L2Rejected, "independent_failure change_kind"):
            reasoner.project(
                "observe", "root", change_kind="feedback",
                feedback_ref=first["round"]["validator_refs"][0],
            )
        next_projection = reasoner.project(
            "observe", "root", change_kind="independent_failure",
            feedback_ref=first["round"]["validator_refs"][0],
        )
        observation = next_projection["input"]["feedback"]["checks"]["check-local"]["observation"]
        self.assertEqual(observation, "local check observed 3 instead of 2")

    def test_l1_continuation_feedback_reads_bound_proposal_and_check_artifacts(self):
        root = make_node(
            "root", "Coordinate two local children.", parent=None, atomicity=COMPOSITE,
            obligations=(Obligation("duty", "Own both children.", ("leaf",)),),
        )
        leaf = make_node("leaf", "Produce one local value.", parent="root", outputs=(VALUE,))
        self.queue.create_graph("l1-follow", (root, leaf))
        self.queue.record_evidence("l1-follow", NodeEvidence(
            "l1-follow", "leaf", 1, (("value", "artifact:l1-follow:leaf"),),
            (("check-local", "proof:l1-follow:leaf"),),
        ))
        binding = {
            "run_id": "run", "task_id": "l1-follow", "node_id": "root",
            "graph_revision": 1, "node_version": 1,
            "work_item_id": "node-round:" + digest([
                "run", "l1-follow", "root", "l1-follow",
            ]), "invocation_id": "l1-follow",
            "candidate_id": "candidate:l1-follow",
        }
        input_ref = self.store.artifact({
            "schema_version": "minari.l1/1", "kind": "l1_input",
            "binding": binding, "producer": {"role": "L1Decomposer", "version": "1"},
            "payload": {"request": {"task_id": "l1-follow"}},
            "training_eligible": False, "production_enabled": False,
        })
        output_ref = self.store.artifact({
            "schema_version": "minari.l1/1", "kind": "l1_output",
            "binding": binding, "producer": {"role": "L1Decomposer", "version": "1"},
            "payload": {"status": "ACCEPTED", "output_revision": 1},
            "training_eligible": False, "production_enabled": False,
        })
        validator_ref = self.store.artifact({
            "schema_version": "minari.l1/1", "kind": "l1_validator",
            "binding": binding, "producer": {"role": "L1Decomposer", "version": "1"},
            "payload": {
                "method": "l1_structure_v1", "proposal_ref": input_ref,
                "output_ref": output_ref, "proposal_digest": digest({"proposal": "bound"}),
                "input_revision": 1, "output_revision": 1, "result": "ACCEPTED",
            },
            "training_eligible": False, "production_enabled": False,
        })
        self.rounds.submit(
            task_id="l1-follow", node_id="root", role="L1", invocation_id="l1-follow",
            candidate_id="candidate:l1-follow", input_refs=(input_ref,),
            output_refs=(output_ref,), validator_refs=(validator_ref,), state_ref=output_ref,
        )
        reasoner = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
        projection = reasoner.project(
            "l1-follow", "root", change_kind="feedback", feedback_ref=validator_ref,
        )
        feedback = projection["input"]["feedback"]
        self.assertEqual(feedback["kind"], "feedback")
        self.assertEqual(feedback["diagnostic_ref"], validator_ref)
        self.assertEqual(feedback["reason_code"], "l1_structural_revision")
        self.assertEqual(feedback["output_revision"], 1)
        self.assertEqual(feedback["proposal_digest"], digest({"proposal": "bound"}))
        self.assertNotIn("synthetic", repr(feedback).lower())

    def test_initial_facts_binding_authorization_and_recovery_rounds(self):
        node = Node(
            "root", "Resolve the local fact.", Scope(("project",), ()), ("check-local",),
            ATOMIC, parent_id=None, outputs=(VALUE,),
            obligations=(Obligation("duty", "Use one local fact.", checks=("check-local",)),),
        )
        queue = NodeQueue(self.store, run_id="run")
        queue.create_graph("facts", (node,))
        queue.create_graph("conflict", (node,))
        rounds = NodeRounds(self.store, run_id="run", queue=queue)

        def passing(visible, output):
            return {"check-local": {"verdict": "PASS", "evidence_ref": self.proof}}

        reasoner = L2Reasoner(rounds, checker=passing, recursive=True)
        with closing(self.store.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS recursive_tasks ("
                "run_id TEXT, task_id TEXT, entry TEXT NOT NULL, input_ref TEXT NOT NULL, "
                "deadline REAL NOT NULL, status TEXT NOT NULL, limits TEXT NOT NULL, "
                "route_ref TEXT, PRIMARY KEY(run_id, task_id))"
            )
        primary = {
            "source_ref": "src:req",
            "source_snapshot_ref": self.store.artifact({"requirements": "fixture"}),
            "roles": ["L1", "L2"], "resource": "project",
        }
        authorized = self.store.artifact({"facts": {"rate": 23}})
        unauthorized = self.store.artifact({"facts": {"rate": 23, "secret_fact": 99}})
        conflicting = self.store.artifact({"facts": {"rate": 24}})

        def add_route(task_id, extra):
            inheritance = self.store.artifact({"sources": [primary, *extra]})
            route = self.store.artifact({"source_inheritance_ref": inheritance})
            with closing(self.store.connect()) as db, db:
                db.execute(
                    "INSERT OR REPLACE INTO recursive_tasks VALUES(?,?,?,?,?,?,?,?)",
                    ("run", task_id, "L2", "input", 9_999_999_999.0, "ACTIVE", "{}", route),
                )

        add_route("facts", [
            {"source_ref": "src:auth", "source_snapshot_ref": authorized,
             "roles": ["L2"], "resource": "project"},
            {"source_ref": "src:unauth", "source_snapshot_ref": unauthorized,
             "roles": ["L1"], "resource": "project"},
        ])
        add_route("conflict", [
            {"source_ref": "src:auth", "source_snapshot_ref": authorized,
             "roles": ["L2"], "resource": "project"},
            {"source_ref": "src:conflict", "source_snapshot_ref": conflicting,
             "roles": ["L2"], "resource": "project"},
        ])

        def binding(task_id, node_id, revision, version, value, refs):
            return self.store.artifact({
                "task_id": task_id, "node_id": node_id,
                "graph_revision": revision, "node_version": version,
                "fact_key": "rate", "fact_value_digest": digest(value),
                "source_refs": list(refs),
            })

        def facts(**overrides):
            task_id = overrides.get("task_id", "facts")
            node_id = overrides.get("node_id", "root")
            revision = overrides.get("revision", 1)
            version = overrides.get("version", 1)
            value = overrides.get("value", 23)
            digest_value = overrides.get("digest_value", value)
            refs = tuple(overrides.get("refs", (authorized,)))
            return {"rate": {
                "fact_value": value, "source_refs": list(refs),
                "binding_ref": binding(task_id, node_id, revision, version, digest_value, refs),
            }}

        first = reasoner.project("facts", "root", initial_facts=facts())
        self.assertEqual(first["input"]["initial_facts"]["rate"]["fact_value"], 23)

        for bad in (
            facts(task_id="other-task"),
            facts(node_id="other-node"),
            facts(revision=2),
            facts(version=2),
            facts(digest_value=24),
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(L2Rejected, "stale or mismatched"):
                reasoner.project("facts", "root", initial_facts=bad)
        with self.assertRaisesRegex(L2Rejected, "not authorized"):
            reasoner.project("facts", "root", initial_facts=facts(refs=(unauthorized,)))
        with self.assertRaisesRegex(L2Rejected, "conflicts with authorized sources"):
            reasoner.project("conflict", "root", initial_facts=facts(task_id="conflict"))

        submitted = reasoner.submit(
            "facts", "root", projection_ref=first["projection_ref"],
            invocation_id="facts-round-1", candidate_id="candidate:facts-round-1",
            output={
                "target": first["input"]["target"], "kind": "local_plan",
                "payload": {"steps": [{"action": "Inspect the authorized fact.", "check": "check-local"}]},
            },
        )
        second = reasoner.project(
            "facts", "root", change_kind="feedback",
            feedback_ref=submitted["round"]["validator_refs"][0],
            initial_facts=facts(),
        )
        self.assertEqual(second["input"]["initial_facts"]["rate"]["fact_value"], 23)

    def test_same_key_ask_gap_not_needed_and_fact_change_fallbacks(self):
        node = Node(
            "root", "Resolve the local rate.", Scope(("project",), ()),
            ("check-local",), ATOMIC, parent_id=None,
            inputs=(Port("rate", "integer"), Port("other", "integer")),
            outputs=(VALUE,),
            obligations=(Obligation("duty", "Use the rate.", checks=("check-local",)),),
        )

        def checker(visible, output):
            verdict = "PASS" if output["kind"] == "binding" else "UNKNOWN"
            return {"check-local": {
                "verdict": verdict, "evidence_ref": self.proof,
            }}

        reasoner = L2Reasoner(self.rounds, checker=checker, recursive=True)
        with closing(self.store.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS recursive_tasks ("
                "run_id TEXT, task_id TEXT, entry TEXT NOT NULL, input_ref TEXT NOT NULL, "
                "deadline REAL NOT NULL, status TEXT NOT NULL, limits TEXT NOT NULL, "
                "route_ref TEXT, PRIMARY KEY(run_id, task_id))"
            )
        primary = {
            "source_ref": "src:req",
            "source_snapshot_ref": self.store.artifact({"requirements": "fixture"}),
            "roles": ["L1", "L2"], "resource": "project",
        }
        source_ok = self.store.artifact({"facts": {"rate": 23}})
        source_other = self.store.artifact({"facts": {"rate": 31}})
        source_conflict = self.store.artifact({"facts": {"rate": 24}})
        source_missing = self.store.artifact({"facts": {"other": 1}})
        ok_entry = {
            "source_ref": "src:ok", "source_snapshot_ref": source_ok,
            "roles": ["L2"], "resource": "project",
        }

        def add_route(task_id, extra):
            inheritance = self.store.artifact({"sources": [primary, *extra]})
            route = self.store.artifact({"source_inheritance_ref": inheritance})
            with closing(self.store.connect()) as db, db:
                db.execute(
                    "INSERT OR REPLACE INTO recursive_tasks VALUES(?,?,?,?,?,?,?,?)",
                    ("run", task_id, "L2", "input", 9_999_999_999.0,
                     "ACTIVE", "{}", route),
                )

        def fact_map(task_id, value=23, refs=(source_ok,), entries=(ok_entry,)):
            by_snapshot = {entry["source_snapshot_ref"]: entry for entry in entries}
            return {"rate": {
                "fact_value": value,
                "source_refs": list(refs),
                "binding_ref": self.store.artifact({
                    "task_id": task_id, "node_id": "root",
                    "graph_revision": 1, "node_version": 1,
                    "fact_key": "rate", "fact_value_digest": digest(value),
                    "source_refs": list(refs),
                    "source_bindings": sorted(
                        (initial_fact_source_binding(by_snapshot[ref]) for ref in refs),
                        key=lambda entry: (
                            entry["source_ref"], entry["source_snapshot_ref"],
                        ),
                    ),
                }),
            }}

        def ask(task_id, projection, invocation, *, port="rate", tokens=0):
            return reasoner.submit(
                task_id, "root", projection_ref=projection["projection_ref"],
                invocation_id=invocation, candidate_id="candidate:" + invocation,
                output={
                    "target": projection["input"]["target"], "kind": "gap",
                    "payload": {
                        "question": f"Provide {port}.",
                        "input_port": port,
                    },
                },
                tokens_used=tokens,
            )

        hit_task = "same-key-hit"
        self.queue.create_graph(hit_task, (node,))
        add_route(hit_task, [ok_entry])
        hit_projection = reasoner.project(
            hit_task, "root", initial_facts=fact_map(hit_task),
        )
        hit = ask(hit_task, hit_projection, "hit-ask", tokens=5)
        self.assertEqual(hit["gap_not_needed"]["status"], "GAP_NOT_NEEDED")
        self.assertEqual(hit["gap_not_needed"]["fact_key"], "rate")
        self.assertEqual(hit["gap_not_needed"]["fact_value_digest"], digest(23))
        self.assertIsNone(hit["request"])
        self.assertFalse(hit["node_closed"])
        self.assertEqual(hit["business_status"], "UNKNOWN")
        self.assertEqual(reasoner.requests(hit_task), [])
        self.assertEqual(
            sum(event["event"] == "GAP_NOT_NEEDED"
                for event in reasoner.events(hit_task, "root")), 1,
        )
        self.assertEqual(reasoner.rounds.budget(hit_task)["used_invocations"], 1)
        self.assertEqual(reasoner.rounds.budget(hit_task)["used_tokens"], 5)
        replay = ask(hit_task, hit_projection, "hit-ask", tokens=5)
        self.assertEqual(replay, hit)
        self.assertEqual(
            sum(event["event"] == "GAP_NOT_NEEDED"
                for event in reasoner.events(hit_task, "root")), 1,
        )
        self.assertEqual(reasoner.requests(hit_task), [])

        missing_task = "same-key-missing"
        self.queue.create_graph(missing_task, (node,))
        add_route(missing_task, [{
            "source_ref": "src:absent", "source_snapshot_ref": source_missing,
            "roles": ["L2"], "resource": "project",
        }])
        missing_projection = reasoner.project(missing_task, "root")
        with self.assertRaisesRegex(L2Rejected, "CLAIM_REQUIRED"):
            ask(missing_task, missing_projection, "missing-unclaimed")
        work = self.queue.claim(worker="fixture", task_id=missing_task, node_id="root")
        missing = ask(missing_task, missing_projection, "missing-claimed", tokens=6)
        self.assertNotIn("gap_not_needed", missing)
        self.assertEqual(missing["request"]["work_item_id"], work["work_item_id"])
        self.assertEqual(missing["request"]["revision"], 1)
        self.assertEqual(len(reasoner.requests(missing_task)), 1)
        self.assertEqual(
            reasoner.rounds.budget(missing_task)["used_invocations"], 1,
        )
        self.assertEqual(reasoner.rounds.budget(missing_task)["used_tokens"], 6)
        self.assertEqual(self.queue.get_node(missing_task, "root")["status"], "CLAIMED")

        changes = {
            "missing": [],
            "expired": [{**ok_entry, "source_snapshot_ref": source_other}],
            "revoked": [{**ok_entry, "roles": ["L1"]}],
            "conflict": [ok_entry, {
                "source_ref": "src:conflict",
                "source_snapshot_ref": source_conflict,
                "roles": ["L2"], "resource": "project",
            }],
        }
        for label, changed_sources in changes.items():
            with self.subTest(change=label):
                task = "same-key-change-" + label
                self.queue.create_graph(task, (node,))
                add_route(task, [ok_entry])
                projection = reasoner.project(
                    task, "root", initial_facts=fact_map(task),
                )
                work = self.queue.claim(worker="fixture", task_id=task, node_id="root")
                add_route(task, changed_sources)
                receipt = ask(task, projection, label + "-ask", tokens=4)
                self.assertNotIn("gap_not_needed", receipt)
                self.assertEqual(receipt["request"]["work_item_id"], work["work_item_id"])
                self.assertEqual(len(reasoner.requests(task)), 1)
                self.assertEqual(reasoner.rounds.budget(task)["used_tokens"], 4)
                self.assertFalse(any(
                    event["event"] == "GAP_NOT_NEEDED"
                    for event in reasoner.events(task, "root")
                ))

        recovery_task = "same-key-recovery"
        self.queue.create_graph(recovery_task, (node,))
        add_route(recovery_task, [ok_entry])
        work = self.queue.claim(
            worker="fixture", task_id=recovery_task, node_id="root",
        )
        first_projection = reasoner.project(
            recovery_task, "root", initial_facts=fact_map(recovery_task),
        )
        first = ask(recovery_task, first_projection, "recovery-gap",
                    port="other", tokens=3)
        self.assertIsNotNone(first["request"])
        l0 = L0Recovery(self.store, run_id="run")
        l0_request = l0.request_gap(
            task_id=recovery_task, node_id="root",
            work_item_id=work["work_item_id"], graph_revision=1,
            gap_key=first["request"]["request_id"],
            description="Provide other.", invocation_id="l0-other",
            requested_fact="other",
        )
        l0.record_project_artifact_lookup(
            l0_request["request_id"], invocation_id="l0-other-project",
            outcome="found", source_refs=(source_ok,), artifact_refs=(source_ok,),
            payload={"facts": {"other": 7}},
        )
        l0.respond(
            l0_request["request_id"], invocation_id="l0-other-response",
            task_id=recovery_task, node_id="root",
            work_item_id=work["work_item_id"], graph_revision=1,
            facts={"other": 7}, source_refs=(source_ok,),
        )
        recovery_projection = reasoner.project(
            recovery_task, "root", change_kind="gap",
            feedback_ref=first["round"]["validator_refs"][0],
            initial_facts=fact_map(recovery_task),
        )
        recovery = ask(
            recovery_task, recovery_projection, "recovery-same-key",
            port="rate", tokens=2,
        )
        self.assertEqual(recovery["gap_not_needed"]["status"], "GAP_NOT_NEEDED")
        self.assertEqual(recovery["gap_not_needed"]["fact_key"], "rate")
        self.assertEqual(recovery["gap_not_needed"]["projection_ref"],
                         recovery_projection["projection_ref"])
        self.assertIsNone(recovery["request"])
        self.assertEqual([item["request_id"] for item in reasoner.requests(recovery_task)],
                         [first["request"]["request_id"]])
        self.assertEqual(
            sum(event["event"] == "GAP_NOT_NEEDED"
                for event in reasoner.events(recovery_task, "root")), 1,
        )
        self.assertEqual(
            reasoner.rounds.budget(recovery_task)["used_invocations"], 2,
        )
