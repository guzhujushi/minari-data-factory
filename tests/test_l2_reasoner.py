"""RD-05 directed tests with real local checks of synthesized L2 outputs."""

import json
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

    @staticmethod
    def passing_checker(visible, output):
        return {check: {"verdict": "PASS", "evidence_ref": f"fixture:{check}"}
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
            "check-a": {"verdict": "PASS", "evidence_ref": "fixture:check-a"},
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
        stopped = self.submit(projection, "stop", {"reason": "Missing verified local evidence."},
                              invocation="stop-one")
        self.assertEqual((stopped["business_status"], stopped["node_closed"]), ("UNKNOWN", False))
        self.assertIsNone(self.queue.graphs.load("task").evidence_for("consumer"))
        next_projection = self.project(
            change_kind="feedback", feedback_ref=stopped["round"]["validator_refs"][0],
        )
        with self.assertRaisesRegex(L2Rejected, "closure requires an atomic node"):
            self.submit(next_projection, "stop", {"reason": "Still missing."},
                        invocation="stop-two", close=True)
        self.assertEqual(len(self.rounds.rounds("task")), 1)
        self.queue.create_graph("hole", (make_node("root", "Verify one checked value.", parent=None),))
        hole = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
        projected = hole.project("hole", "root")
        result = hole.submit(
            "hole", "root", projection_ref=projected["projection_ref"],
            invocation_id="hole", candidate_id="candidate:hole",
            output={"target": projected["input"]["target"], "kind": "typed_hole",
                    "payload": {"reason": "A checked rule is still missing."}}, close=True,
        )
        self.assertEqual((result["business_status"], result["node_closed"]), ("UNKNOWN", False))
        self.assertEqual(hole.read_artifact(result["round"]["validator_refs"][0])["checks"], {})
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
        for task_id, mode in (("recursive-or", "OR"), ("recursive-and", "AND")):
            with self.subTest(task_id=task_id):
                build(task_id, mode)
                reasoner = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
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
        reasoner = L2Reasoner(self.rounds, checker=self.passing_checker, recursive=True)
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
            {"value": f"artifact:{task_id}:slow"},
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
        self.assertEqual(choices[0][0], "combine")
        self.assertIn(choices[0][1], {"fast", "slow"})
        self.assertIsNotNone(graph.evidence_for(choices[0][1]))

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
            "calls", "consumer", change_kind="feedback",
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
            "tokens", "consumer", change_kind="feedback",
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
            "stall", "consumer", change_kind="feedback",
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
            "stall", "consumer", change_kind="feedback",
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
