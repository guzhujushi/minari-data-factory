"""RD-05 directed tests with real local checks of synthesized L2 outputs."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_factory.common.schema import digest
from data_factory.common.storage import Store
from data_factory.l2_reasoner import L2Reasoner, L2Rejected, OutputKind
from data_factory.node_graph import Atomicity, Dependency, Node, NodeEvidence, Obligation, Port, Scope
from data_factory.node_queue import NodeQueue
from data_factory.node_rounds import NodeRounds, RoundBudget, RoundBudgetExceeded, RoundCauseRejected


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
        self.reasoner = L2Reasoner(self.rounds, checker=local_checker, primitive_allowlist={
            ("task", "consumer", 1): [PRIMITIVE],
        })
        self.verify("sibling", "artifact:sibling:verified")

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
        revised = self.project(change_kind="feedback", feedback_ref=feedback)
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
        self.assertEqual(second["round"]["change_kind"], "feedback")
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
