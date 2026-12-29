"""RD-08 hard-metric probes. A reproduced integration gap is recorded in RD-08."""

from operator import add, sub
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from data_factory.l0_recovery import L0RecoveryError, L0ResponseRejected, L0WakeRejected
from data_factory.l1_decomposer import DecompositionRejected
from data_factory.l2_reasoner import L2Rejected
from data_factory.l3_composition import CompositionConflict, CompositionRewriteRejected
from data_factory.node_acceptance import (
    CHARGE_CENTS, DUTY, QUANTITY, QUESTION, TASK, TOTAL_PLAN_STEP, UNIT_CENTS,
    InvoiceScenario, binding, check_id, child, root, root_proposal,
)
from data_factory.node_rounds import RoundBudgetExceeded


class NodeAcceptanceTests(unittest.TestCase):
    def scenario(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return InvoiceScenario(directory.name)

    def assert_blocked(self, scenario, node_id):
        self.assertEqual(scenario.queue.get_node(TASK, node_id)["status"], "WAITING")
        with self.assertRaisesRegex(ValueError, "dependencies are not ready"):
            scenario.claim(node_id)
        with self.assertRaisesRegex(L2Rejected, "dependencies are not ready"):
            scenario.project(node_id)
        self.assertEqual(scenario.queue.work_items(TASK, node_id), [])

    def test_recursive_invoice_routes_distinct_work_and_closes_every_obligation(self):
        scenario = self.scenario()
        first, second = scenario.build()
        graph = scenario.graph()
        self.assertEqual(graph.children_of("root"), ("subtotal", "charge", "total"))
        self.assertEqual(graph.children_of("subtotal"), ("line",))
        self.assertEqual({row["node_id"] for row in scenario.queue.nodes(TASK)},
                         {"root", "subtotal", "charge", "total", "line"})
        self.assertEqual(first["decomposition_intents"][0]["node_id"], "subtotal")
        for receipt, target in ((first, "root"), (second, "subtotal")):
            row = scenario.rounds.get(receipt["work_item_id"])
            self.assertEqual((row["role"], row["node_id"]), ("L1", target))
        nodes = {node.node_id: node for node in graph.nodes}
        self.assertEqual({(edge.producer_id, edge.output_port, edge.input_port)
                          for edge in nodes["total"].dependencies},
                         {("subtotal", "cents", "base"), ("charge", "cents", "fee")})
        scenario.l1.record_feedback(
            task_id=TASK, node_id="root", expected_revision=graph.revision,
            ref="fixture:graph-review", summary="Check the direction of the charge dependency",
        )
        wrong = root_proposal()
        wrong["children"][1] = child(
            "charge", "Determine the service charge for one invoice",
            dependencies=(("gross", "total"),),
        )
        for invocation, invalid, message in (
            ("cyclic", wrong, "dependency cycle"),
            ("omitted-duty", {**root_proposal(), "assignments": []}, "parent obligation"),
            ("root-answer", {**root_proposal(), "final_solution": "synthetic prohibited field"},
             "unsupported fields"),
        ):
            with self.subTest(invocation=invocation):
                with self.assertRaisesRegex(DecompositionRejected, message):
                    scenario.split("root", invocation, invalid, feedback="fixture:graph-review")
                self.assertIsNone(scenario.rounds.get_by_invocation(invocation))
        self.assertEqual(scenario.graph(), graph)
        self.assert_no_whole_task(first["proposal"], second["proposal"])
        for node in nodes.values():
            for duty in node.obligations:
                self.assertTrue(duty.checks)
                self.assertLessEqual(set(duty.checks), set(node.verification_conditions))
                self.assertFalse(graph.obligation_closed(node.node_id, duty.obligation_id))
        with self.assertRaisesRegex(ValueError, "parent obligations are not closed"):
            scenario.claim("root")
        self.assert_blocked(scenario, "total")

        scenario.reason(scenario.claim("line"), QUANTITY * UNIT_CENTS)
        base = scenario.finish_subtotal()
        self.assert_blocked(scenario, "total")
        charge = scenario.reason(scenario.claim("charge"), CHARGE_CENTS)
        fee, = charge["round"]["output_refs"]
        self.assertEqual(scenario.graph().dependency_outputs("total"), {"base": base, "fee": fee})
        total = scenario.reason(scenario.claim("total"), QUANTITY * UNIT_CENTS + CHARGE_CENTS)
        root_work = scenario.claim("root")
        result_ref, = total["round"]["output_refs"]
        observed = scenario.amount(result_ref)
        self.assertEqual(observed, QUANTITY * UNIT_CENTS + CHARGE_CENTS)
        check = scenario.store.artifact({"observed": observed, "total_ref": result_ref})
        scenario.finish(root_work, None, {check_id("root"): check})

        work = scenario.queue.work_items(TASK)
        self.assertCountEqual([row["node_id"] for row in work], nodes.keys())
        self.assertEqual(len({row["work_item_id"] for row in work}), len(nodes))
        self.assertTrue(all(row["status"] == "DONE" for row in work))
        final_graph = scenario.graph()
        self.assertTrue(all(final_graph.obligation_closed(node.node_id, duty.obligation_id)
                            for node in nodes.values() for duty in node.obligations))
        self.assertEqual(final_graph.status("root"), "VERIFIED")

    def test_checked_l2_feedback_and_l1_revision_preserve_history(self):
        scenario = self.scenario()
        first, _ = scenario.build()
        line = scenario.claim("line")
        projected = scenario.project("line")
        failed_args = scenario.submission(projected, "line-wrong", binding(projected, 400))
        failed = scenario.l2.submit(TASK, "line", **failed_args)
        prior = failed["round"]
        feedback, = prior["validator_refs"]
        checks = scenario.l2.read_artifact(feedback)
        self.assertEqual(checks["checks"][check_id("line")]["observation"],
                         "observed 400, expected 1200")
        self.assertEqual(failed["business_status"], "FAIL")
        self.assertEqual(checks["output_ref"], prior["output_refs"][0])
        with self.assertRaisesRegex(L2Rejected, "preceding round"):
            scenario.project("line", change_kind="feedback", feedback_ref="fixture-unbound")
        revised_input = scenario.project("line", change_kind="feedback", feedback_ref=feedback)
        self.assertEqual(revised_input["input"]["feedback"]["checks"], checks["checks"])
        fixed_args = scenario.submission(revised_input, "line-fixed",
                                         binding(revised_input, 1200), close=True)
        fixed = scenario.l2.submit(TASK, "line", **fixed_args)
        self.assertEqual(fixed["business_status"], "PASS")
        self.assertEqual(fixed["round"]["feedback_ref"], feedback)
        self.assertEqual(fixed["round"]["round"], 2)
        for key in ("candidate_id", "invocation_id", "work_item_id"):
            self.assertNotEqual(fixed["round"][key], prior[key])
        self.assertEqual([row["role"] for row in scenario.rounds.rounds(TASK, "line")],
                         ["L2", "L2"])
        scenario.publish_local(line, fixed)
        scenario.finish_subtotal()
        scenario.reason(scenario.claim("charge"), CHARGE_CENTS)
        total_work = scenario.claim("total")
        total_input = scenario.project("total")
        sibling_before = scenario.queue.get_node(TASK, "charge")
        before = scenario.graph()

        changed = root_proposal()
        changed["children"][0]["scope"]["reads"].remove("legacy-price-index")
        with self.assertRaisesRegex(DecompositionRejected, "requires recorded feedback"):
            scenario.split("root", "unbound-revision", changed)
        review = scenario.store.artifact({
            "node_id": "subtotal", "revision": before.revision,
            "unused_source": "legacy-price-index",
        })
        scenario.l1.record_feedback(
            task_id=TASK, node_id="root", expected_revision=before.revision, ref=review,
            summary="The subtotal has no reason to read the legacy price index",
        )
        revision = scenario.split("root", "root-revision", changed, feedback=review)
        after = scenario.graph()
        self.assertEqual(after.revision, before.revision + 1)
        self.assertEqual({node.node_id for node in after.nodes if after.status(node.node_id) == "STALE"},
                         {"root", "subtotal", "line", "total"})
        self.assertEqual(scenario.queue.get_node(TASK, "charge"), sibling_before)
        self.assertEqual(after.evidence_for("charge"), before.evidence_for("charge"))
        self.assertEqual(scenario.queue.graphs.load(TASK, revision=before.revision), before)
        self.assertEqual(scenario.l1.get("root-split"), first)
        self.assertEqual(scenario.rounds.get(revision["work_item_id"])["change_ref"], review)
        self.assertEqual(scenario.queue.get(total_work["work_item_id"])["status"], "STALE")
        with self.assertRaisesRegex(ValueError, "completion requires claimed"):
            scenario.queue.complete(total_work["work_item_id"])
        with self.assertRaisesRegex(L2Rejected, "dependencies are not ready"):
            scenario.l2.submit(TASK, "total", **scenario.submission(
                total_input, "late-total", binding(total_input, 1325),
            ))
        with self.assertRaisesRegex(DecompositionRejected, "feedback must bind"):
            scenario.split("root", "replay-old-review", root_proposal(), feedback=review)
        self.assertEqual(scenario.queue.get_node(TASK, "line")["status"], "READY")
        with self.assertRaisesRegex(ValueError, "dependencies are not ready"):
            scenario.claim("total")
        fresh_line = scenario.claim("line")
        last_check, = fixed["round"]["validator_refs"]
        line_input = scenario.project("line", change_kind="decomposition_change",
                                      feedback_ref=last_check)
        rechecked = scenario.l2.submit(TASK, "line", **scenario.submission(
            line_input, "line-rechecked", binding(line_input, 1200), close=True,
        ))
        scenario.publish_local(fresh_line, rechecked)
        recomputed = scenario.finish_subtotal()
        self.assertEqual(scenario.graph().dependency_outputs("total")["base"], recomputed)
        self.assertEqual(scenario.queue.get_node(TASK, "total")["status"], "READY")
        self.assertEqual(scenario.queue.get_node(TASK, "charge"), sibling_before)

    def test_gap_crosses_roles_and_only_exact_response_releases_wait(self):
        scenario = self.scenario()
        scenario.build()
        charge = scenario.claim("charge")
        projected = scenario.project("charge")
        output = {"target": projected["input"]["target"], "kind": "gap",
                  "payload": {"question": QUESTION}}
        gap = scenario.l2.submit(TASK, "charge", **scenario.submission(projected, "gap", output))
        pending = gap["request"]
        self.assertEqual(scenario.l2.requests(TASK), [pending])
        self.assertEqual(gap["business_status"], "UNKNOWN")
        self.assertEqual(pending["work_item_id"], charge["work_item_id"])
        self.assertEqual(pending["round_work_item_id"], gap["round"]["work_item_id"])
        self.assertNotEqual(pending["work_item_id"], pending["round_work_item_id"])
        request_args = {
            "task_id": pending["task_id"], "node_id": pending["node_id"],
            "work_item_id": pending["work_item_id"], "graph_revision": pending["revision"],
            "gap_key": pending["request_id"], "description": pending["question"],
            "requested_fact": "charge_cents",
        }
        with self.assertRaisesRegex(L0RecoveryError, "L2 gap is not bound"):
            scenario.l0.request_gap(invocation_id="unknown-l2-gap", **{
                **request_args, "gap_key": "l2-gap:unrelated",
            })
        request = scenario.l0.request_gap(**request_args, invocation_id="direct-l2-gap")
        request_id = request["request_id"]
        self.assertEqual(request["gap_key"], pending["request_id"])
        scenario.l0.record_project_artifact_lookup(
            request_id, invocation_id="invoice-lookup", outcome="not_found",
            source_refs=("fixture:invoice-index",),
        )
        scenario.l0.record_authorized_tool_result(
            request_id, invocation_id="invoice-tool", tool_ref="fixture:read",
            authorization_ref="fixture:read-only", source_refs=("fixture:tool-result",),
            result={"charge_available": False}, permissions=["read"],
            license="LicenseRef-Fixture",
        )
        scenario.l0.ask_user(request_id, invocation_id="charge-question", question=QUESTION)
        self.assertEqual([step["stage"] for step in scenario.l0.steps(request_id)],
                         ["PROJECT_ARTIFACT", "AUTHORIZED_TOOL", "ASK_USER"])
        with self.assertRaisesRegex(ValueError, "WAITING on L0 recovery"):
            scenario.claim("charge")
        scenario.reason(scenario.claim("line"), QUANTITY * UNIT_CENTS)
        scenario.finish_subtotal()  # The charge's ready sibling completes during the wait.
        self.assertEqual(scenario.queue.get_node(TASK, "subtotal")["status"], "VERIFIED")
        self.assertEqual(scenario.queue.get_node(TASK, "charge")["status"], "WAITING")
        self.assert_blocked(scenario, "total")

        reply = {
            "task_id": TASK, "node_id": "charge", "work_item_id": request["work_item_id"],
            "graph_revision": pending["revision"], "facts": {"charge_cents": CHARGE_CENTS},
            "source_refs": ("fixture:user-fact",),
            "source_metadata": ({"source_ref": "fixture:user-fact", "license": "LicenseRef-Fixture"},),
        }
        for field, value in (("node_id", "subtotal"), ("work_item_id", "unrelated-work"),
                             ("task_id", "another-invoice"), ("graph_revision", 1)):
            with self.subTest(field=field):
                with self.assertRaises(L0WakeRejected):
                    scenario.l0.respond(request_id, invocation_id=f"wrong-{field}",
                                        **{**reply, field: value})
                self.assertIsNone(scenario.l0.response_for_request(request_id))
                self.assertEqual(scenario.queue.get_node(TASK, "charge")["status"], "WAITING")
        with self.assertRaisesRegex(L0ResponseRejected, "inherit tool license/permissions"):
            scenario.l0.respond(request_id, invocation_id="escalated-source", **{
                **reply, "source_refs": ("fixture:tool-result",),
                "source_metadata": ({
                    "source_ref": "fixture:tool-result", "license": "LicenseRef-Fixture",
                    "permissions": ["read", "write"],
                },),
            })
        self.assertIsNone(scenario.l0.response_for_request(request_id))

        feedback, = gap["round"]["validator_refs"]
        cause = {"change_kind": "gap", "feedback_ref": feedback}
        with self.assertRaisesRegex(L2Rejected, "exact resolved L0 response"):
            scenario.project("charge", **cause)
        with self.assertRaisesRegex(L2Rejected, "resolved L0 feedback or a decomposition change"):
            scenario.project("charge", change_kind="feedback", feedback_ref=feedback)
        scenario.reopen()
        self.assertEqual(scenario.l0.pending_requests(TASK), [request])
        before = {row["node_id"]: row for row in scenario.queue.nodes(TASK)}
        response = scenario.l0.respond(request_id, invocation_id="charge-reply", **reply)
        after = {row["node_id"]: row for row in scenario.queue.nodes(TASK)}
        self.assertEqual({node for node in before if before[node] != after[node]}, {"charge"})
        self.assertEqual(after["charge"]["status"], "READY")
        self.assertEqual(response["facts"], reply["facts"])
        self.assertEqual(response["source_refs"], reply["source_refs"])
        self.assert_blocked(scenario, "total")

        events = scenario.l0.events(TASK), scenario.queue.events(TASK)
        history = scenario.rounds.rounds(TASK)
        scenario.reopen()
        self.assertEqual(scenario.l0.respond(request_id, invocation_id="charge-reply", **reply),
                         response)
        self.assertEqual((scenario.l0.events(TASK), scenario.queue.events(TASK)), events)
        self.assertEqual(scenario.rounds.rounds(TASK), history)
        self.assertEqual(sum(event["event"] == "L0_WAKE_ACCEPTED" for event in events[0]), 1)
        resumed = scenario.claim("charge")
        self.assertEqual(resumed["attempt"], 2)
        self.assertNotEqual(resumed["work_item_id"], pending["work_item_id"])
        with self.assertRaisesRegex(L0RecoveryError, "L2 gap is not bound"):
            scenario.l0.request_gap(invocation_id="rebind-l2-gap", **{
                **request_args, "work_item_id": resumed["work_item_id"],
            })
        projected = scenario.project("charge", **cause)
        observed = projected["input"]["feedback"]["gap_response"]
        self.assertEqual(observed, {
            "gap_request_id": pending["request_id"], "request_id": request_id,
            "response_id": response["response_id"], "facts": reply["facts"],
            "source_refs": list(reply["source_refs"]),
            "source_metadata": list(reply["source_metadata"]),
        })
        self.assertEqual(scenario.project("charge", **cause), projected)
        self.assert_blocked(scenario, "total")
        result = scenario.reason(resumed, observed["facts"]["charge_cents"],
                                 invocation="charge-resumed", **cause)
        self.assertEqual(result["business_status"], "PASS")
        self.assertFalse(result["training_eligible"])
        self.assertFalse(result["production_enabled"])
        round_item = result["round"]
        self.assertEqual(round_item["input_refs"], [projected["projection_ref"]])
        self.assertEqual(round_item["feedback_ref"], feedback)
        self.assertEqual(round_item["change_ref"], response["response_id"])
        artifact = scenario.l2.read_artifact(projected["projection_ref"])
        self.assertEqual(artifact["previous_work_item_id"], gap["round"]["work_item_id"])
        scenario.reopen()
        self.assertEqual(scenario.l2.get_by_invocation("charge-resumed"), result)
        self.assertEqual(scenario.l2.read_artifact(projected["projection_ref"])["input"],
                         projected["input"])
        self.assertEqual(scenario.queue.get_node(TASK, "total")["status"], "READY")

    def test_local_l3_failure_probe_and_separate_composition_verification(self):
        failed_path = self.scenario()
        failed_path.build()
        total_work, behavior = failed_path.prepare_total()
        unrelated = failed_path.store.artifact({"observation": "Not the routed failure"})
        failed = failed_path.implement_total(
            behavior, sub, "subtract-fee", extra_checks={"other-check": unrelated},
        )
        self.assertEqual((failed["status"], failed["local_verification"]), ("FAILED", "FAIL"))
        flow = failed_path.l3.get_flowback(failed["flowback_id"])
        failure_ref, = flow["evidence_refs"]
        evidence = failed_path.store.read(failure_ref)
        self.assertEqual((evidence["observed"], evidence["expected"]), (1075, 1325))
        self.assertEqual(flow["target_role"], "L2")
        self.assertEqual(flow["responsible_node_id"], "total")
        self.assertEqual(flow["work_item_id"], failed["work_item_id"])
        failed_round = failed_path.rounds.get(failed["round_work_item_id"])
        self.assertIn(failure_ref, failed_round["validator_refs"])
        self.assertIn(unrelated, failed_round["validator_refs"])
        self.assertIsNone(failed_path.graph().evidence_for("total"))
        cause = {"change_kind": "independent_failure", "feedback_ref": failure_ref}
        forged = failed_path.store.artifact({**evidence, "observed": 999})
        for ref, error in ((forged, "preceding round"), (unrelated, "bound to the preceding RD-06")):
            with self.subTest(ref=ref), self.assertRaisesRegex(L2Rejected, error):
                failed_path.project("total", change_kind="independent_failure", feedback_ref=ref)
        self.assertEqual([row["role"] for row in failed_path.rounds.rounds(TASK, "total")],
                         ["L2", "L3"])
        with self.assertRaises(CompositionConflict) as failed_order:
            failed_path.order("after-failed-local", failed_path.artifacts())
        self.assertEqual((failed_order.exception.conflict_type,
                          failed_order.exception.responsible_node_id), ("not_terminal", "total"))

        failed_path.reopen()
        self.assertEqual(failed_path.implement_total(
            behavior, sub, "subtract-fee", extra_checks={"other-check": unrelated},
        ), failed)
        projected = failed_path.project("total", **cause)
        feedback = projected["input"]["feedback"]
        self.assertEqual(feedback, {
            "ref": failure_ref,
            "independent_failure": {
                "verdict": "FAIL", "work_item_id": failed["work_item_id"],
                "flowback_id": flow["flowback_id"], "round_work_item_id": failed_round["work_item_id"],
                "facts": evidence,
            },
        })
        facts = feedback["independent_failure"]["facts"]
        base, fee = (failed_path.amount(facts["bindings"][port]) for port in ("base", "fee"))
        self.assertEqual((base - fee, base + fee), (facts["observed"], facts["expected"]))
        plan = {
            "kind": "local_plan", "target": projected["input"]["target"],
            "dependencies": projected["input"]["dependencies"],
            "payload": {"steps": [{"action": TOTAL_PLAN_STEP, "check": facts["check"]}]},
        }
        args = failed_path.submission(projected, "revise-total-after-l3", plan)
        evidence_path = Path(failed_path.directory) / "artifacts" / f"{failure_ref}.json"
        original = evidence_path.read_bytes()
        try:
            evidence_path.write_bytes(b"{}")
            with self.assertRaisesRegex(L2Rejected, "unreadable RD-06 failure evidence"):
                failed_path.l2.submit(TASK, "total", **args)
            self.assertIsNone(failed_path.rounds.get_by_invocation(args["invocation_id"]))
        finally:
            evidence_path.write_bytes(original)
        revised = failed_path.l2.submit(TASK, "total", **args)
        revised_round = revised["round"]
        self.assertEqual(revised_round["input_refs"], [projected["projection_ref"]])
        self.assertEqual(revised_round["feedback_ref"], failure_ref)
        self.assertEqual(revised_round["change_ref"], failure_ref)
        self.assertEqual(revised_round["change_kind"], "independent_failure")
        persisted = failed_path.l2.read_artifact(projected["projection_ref"])
        self.assertEqual(persisted["previous_work_item_id"], failed_round["work_item_id"])
        self.assertEqual(persisted["input"], projected["input"])
        self.assertNotEqual(revised_round["output_refs"], behavior["round"]["output_refs"])
        repaired = failed_path.implement_total(revised, None, "implement-revised-total")
        self.assertEqual((repaired["status"], repaired["local_verification"]), ("DONE", "PASS"))
        repaired_round = failed_path.rounds.get(repaired["round_work_item_id"])
        self.assertIn(revised_round["output_refs"][0], repaired_round["input_refs"])
        self.assertEqual(repaired_round["feedback_ref"], revised_round["validator_refs"][0])
        self.assertEqual(failed_path.amount(repaired["artifact_refs"][0]), 1325)
        self.assertFalse(repaired["business_pass"])
        self.assertIsNone(failed_path.graph().evidence_for("total"))
        for record in (failed, flow, revised, revised_round, repaired, repaired_round):
            self.assertIs(record["training_eligible"], False)
            self.assertIs(record["production_enabled"], False)
        failed_path.finish(total_work, repaired["artifact_refs"][0], repaired["local_checks"])
        self.assertEqual(failed_path.graph().status("total"), "VERIFIED")
        history = failed_path.rounds.rounds(TASK, "total")
        self.assertEqual([row["role"] for row in history], ["L2", "L3", "L2", "L3"])
        failed_path.reopen()
        self.assertEqual(failed_path.l2.submit(TASK, "total", **args), revised)
        self.assertEqual(failed_path.implement_total(revised, None, "implement-revised-total"), repaired)
        self.assertEqual(failed_path.l2.read_artifact(projected["projection_ref"]), persisted)
        self.assertEqual(failed_path.rounds.rounds(TASK, "total"), history)

        scenario = self.scenario()
        scenario.build()
        total, behavior = scenario.prepare_total()
        done = scenario.implement_total(behavior, add, "add-fee")
        self.assertEqual((done["status"], done["local_verification"]), ("DONE", "PASS"))
        self.assertFalse(done["business_pass"])
        artifact, = done["artifact_refs"]
        self.assertIsNone(scenario.graph().evidence_for("total"))
        scenario.finish(total, artifact, done["local_checks"])
        actual = scenario.amount(artifact)
        expected = QUANTITY * UNIT_CENTS + CHARGE_CENTS
        self.assertEqual(actual, expected)
        global_check = scenario.store.artifact({"observed": actual, "expected": expected,
                                                "total_ref": artifact})
        verification = {"passed": actual == expected, "check_refs": (global_check,)}
        artifacts = scenario.artifacts()
        unclosed = scenario.order("root-unclosed", artifacts, verification)
        self.assertEqual(unclosed["status"], "UNKNOWN")
        self.assertFalse(unclosed["root_business_pass"])
        self.assertFalse(unclosed["original_obligations"][0]["closed"])
        scenario.finish(scenario.claim("root"), None, {check_id("root"): global_check})
        closed = scenario.order("root-verified", artifacts, verification)
        self.assertNotEqual(closed["order_id"], unclosed["order_id"])
        self.assertEqual(closed["status"], "PASS")
        self.assertTrue(closed["root_business_pass"])
        self.assertEqual(closed["node_inputs"]["total"], done["dependency_bindings"])
        self.assertTrue(all(duty["closed"] for duty in closed["obligations"]))
        self.assertTrue(closed["original_obligations"][0]["closed"])
        self.assertEqual(scenario.l3.get_work(done["work_item_id"]), done)
        self.assertEqual(scenario.l3.get_order(closed["order_id"]), closed)
        with self.assertRaises(CompositionConflict) as duplicate:
            scenario.order("conflicting-port", [
                *artifacts, {**artifacts[0], "artifact_ref": artifact},
            ], verification)
        self.assertEqual(duplicate.exception.conflict_type, "port_version")
        self.assertEqual(duplicate.exception.responsible_node_id, artifacts[0]["node_id"])
        with self.assertRaises(CompositionRewriteRejected):
            scenario.order("rewrite-request", artifacts, verification,
                           extra_inputs={"final_code": "synthetic prohibited field"})
        self.assertEqual(len(scenario.l3.orders(TASK)), 2)
        subtotal = next(port for port in artifacts if port["node_id"] == "subtotal")
        substituted = [
            {**port, "artifact_ref": artifact} if port["node_id"] == "subtotal" else port
            for port in artifacts
        ]
        with self.assertRaises(CompositionConflict) as replacement:
            scenario.order("substituted-subtotal", substituted, verification)
        conflict = replacement.exception
        self.assertEqual(conflict.conflict_type, "artifact_ref")
        self.assertEqual(conflict.responsible_node_id, "subtotal")
        self.assertEqual(conflict.detail["port"], subtotal["port"])
        self.assertEqual(conflict.detail["expected_artifact_ref"], subtotal["artifact_ref"])
        self.assertEqual(conflict.detail["actual_artifact_ref"], artifact)
        self.assertIsNone(scenario.l3.get_order_by_invocation("substituted-subtotal"))

    def test_l3_failure_feedback_rejects_wrong_node_and_stale_node_version(self):
        scenario = self.scenario()
        scenario.build()
        _, behavior = scenario.prepare_total()
        failed = scenario.implement_total(behavior, sub, "subtract-fee")
        failure_ref, = scenario.l3.get_flowback(failed["flowback_id"])["evidence_refs"]
        cause = {"change_kind": "independent_failure", "feedback_ref": failure_ref}
        graph = scenario.graph()
        graphs = scenario.queue.graphs
        revised = graphs.revise(TASK, graph.nodes, expected_revision=graph.revision,
                                invalidate=("total",))
        self.assertNotEqual(revised.node_version("total"), graph.node_version("total"))
        with self.assertRaisesRegex(L2Rejected, "current graph and node version"):
            scenario.project("total", **cause)
        graphs.revise(TASK, revised.nodes, expected_revision=revised.revision, invalidate=("charge",))
        with self.assertRaisesRegex(L2Rejected, "preceding round"):
            scenario.project("charge", **cause)

    def test_restart_replay_budget_failure_and_local_io(self):
        scenario = self.scenario()
        first, _ = scenario.build()
        line = scenario.claim("line")
        projected = scenario.project("line")
        failed_args = scenario.submission(projected, "first-line", binding(projected, 1))
        fail = scenario.l2.submit(TASK, "line", **failed_args)
        feedback, = fail["round"]["validator_refs"]
        later = scenario.project("line", change_kind="feedback", feedback_ref=feedback)
        repaired = binding(later, QUANTITY * UNIT_CENTS)
        repaired_args = scenario.submission(later, "corrected-line", repaired, close=True)
        fix = scenario.l2.submit(TASK, "line", **repaired_args)
        history = scenario.rounds.rounds(TASK)
        budget = scenario.rounds.budget(TASK)
        work_history = scenario.queue.work_items(TASK)
        scenario.reopen()

        self.assertEqual(scenario.l1.get("root-split"), first)
        self.assertEqual(scenario.queue.get(line["work_item_id"])["status"], "CLAIMED")
        with self.assertRaisesRegex(ValueError, "already claimed"):
            scenario.claim("line")
        self.assertEqual(scenario.l2.submit(TASK, "line", **repaired_args), fix)
        self.assertEqual(scenario.l2.submit(TASK, "line", **failed_args), fail)
        self.assertEqual(scenario.rounds.rounds(TASK), history)
        self.assertEqual(scenario.rounds.budget(TASK), budget)
        self.assertEqual(scenario.queue.work_items(TASK), work_history)

        for input_snapshot, args, receipt in ((projected, failed_args, fail), (later, repaired_args, fix)):
            row = scenario.rounds.get(receipt["round"]["work_item_id"])
            self.assertEqual(row["candidate_id"], args["candidate_id"])
            self.assertEqual(row["invocation_id"], args["invocation_id"])
            input_ref, = row["input_refs"]
            output_ref, = row["output_refs"]
            validator_ref, = row["validator_refs"]
            stored_input = scenario.l2.read_artifact(input_ref)
            stored_output = scenario.l2.read_artifact(output_ref)
            validator = scenario.l2.read_artifact(validator_ref)
            self.assertEqual(stored_input["input"], input_snapshot["input"])
            self.assertEqual(stored_output, args["output"])
            self.assertEqual(validator["output_ref"], output_ref)
            self.assert_no_whole_task(stored_input, stored_output)
            for value in (row, receipt):
                self.assertIs(value["training_eligible"], False)
                self.assertIs(value["production_enabled"], False)
        self.assertIsNone(projected["input"]["feedback"])
        self.assertEqual(later["input"]["feedback"]["ref"], feedback)
        self.assertEqual(later["input"]["dependencies"], {})
        self.assertNotIn(DUTY, repr(repaired))
        with self.assertRaisesRegex(L2Rejected, "non-atomic roots"):
            scenario.project("root")
        with self.assertRaisesRegex(L2Rejected, "unexpected projection fields"):
            scenario.project("charge", final_solution="synthetic prohibited field")
        charge_input = scenario.project("charge")
        forbidden = {**binding(charge_input, CHARGE_CENTS), "final_code": "synthetic prohibited field"}
        with self.assertRaisesRegex(L2Rejected, "forbidden visibility field"):
            scenario.l2.submit(
                TASK, "charge", **scenario.submission(charge_input, "prohibited-output", forbidden),
            )
        self.assertIsNone(scenario.l2.get_by_invocation("prohibited-output"))

        scenario.publish_local(line, fix)
        scenario.finish_subtotal()
        charge = scenario.claim("charge")
        over_limit = scenario.submission(
            charge_input, "over-budget", binding(charge_input, CHARGE_CENTS),
            tokens=scenario.budget.max_tokens,
        )
        with self.assertRaisesRegex(RoundBudgetExceeded, "root_token_budget"):
            scenario.l2.submit(TASK, "charge", **over_limit)
        self.assertIsNone(scenario.l2.get_by_invocation("over-budget"))
        self.assertEqual(scenario.rounds.rounds(TASK), history)
        self.assertEqual(scenario.rounds.budget(TASK)["used_tokens"], budget["used_tokens"])
        self.assertTrue(any(event["detail"].get("reason") == "root_token_budget"
                            for event in scenario.rounds.events(TASK, "charge")))
        failed = scenario.queue.fail(charge["work_item_id"],
                                     error="fixture budget refusal", retryable=False)
        self.assertEqual(failed["status"], "FAILED_TERMINAL")
        self.assertIsNone(scenario.graph().evidence_for("charge"))
        self.assert_blocked(scenario, "total")
        with self.assertRaisesRegex(ValueError, "parent obligations are not closed"):
            scenario.claim("root")
        self.assertIsNone(scenario.graph().evidence_for("root"))

    def assert_no_whole_task(self, *payloads):
        forbidden = {"finalcode", "finalsolution", "finalspec", "wholecode",
                     "wholetask", "rootanswer", "rootsolution", "entiretask"}

        def check(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    self.assertNotIn("".join(c for c in key.lower() if c.isalnum()), forbidden)
                    check(item)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    check(item)
            elif isinstance(value, str):
                self.assertNotIn(root().contract, value)

        for payload in payloads:
            check(payload)
