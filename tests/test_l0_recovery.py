"""Directed tests for RD-07 exact L0 gap recovery."""

import unittest
from contextlib import closing
from dataclasses import replace
from tempfile import TemporaryDirectory

from data_factory.common.storage import Store
from data_factory.l0_recovery import (
    L0InvocationConflict,
    L0NodeQueue,
    L0QueryOrderRejected,
    L0Recovery,
    L0ResponseRejected,
    L0WakeRejected,
)
from data_factory.node_graph import (
    Atomicity,
    Dependency,
    Node,
    NodeEvidence,
    Obligation,
    Port,
    Scope,
)
from data_factory.role_queue import RoleQueue


ATOMIC = Atomicity(True, True, True, True, "Bounded contract and independent check")
COMPOSITE = Atomicity(True, False, True, True, "Requires separately bounded children")
VALUE = Port("value", "result")
INCOMING = Port("incoming", "result")


def node(node_id, parent=None, *, obligations=(), **changes):
    base = Node(
        node_id, f"Contract for {node_id}", Scope(("source",), ("target",)),
        ("independent",), COMPOSITE if obligations else ATOMIC,
        parent_id=parent, constraints=("read one source",),
        obligations=obligations,
    )
    return replace(base, **changes)


def group(name, *children):
    return Obligation(name, f"Complete {name}", children, "AND", ())


def recovery_graph():
    return (
        node("root", obligations=(group("all", "target", "sibling", "consumer"),)),
        node("target", "root", outputs=(VALUE,)),
        node("sibling", "root"),
        node("consumer", "root", inputs=(INCOMING,),
             dependencies=(Dependency("target", "value", "incoming"),)),
    )


def evidence(node_id, *, revision=1, outputs=()):
    return NodeEvidence(
        "task", node_id, revision,
        tuple((port, f"artifact/{node_id}/{revision}/{port}") for port in outputs),
        (("independent", f"check/{node_id}/{revision}/independent"),),
    )


class L0RecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.store = Store(self.directory)
        self.recovery = L0Recovery(self.store, run_id="run", max_claims=3)
        self.queue = self.recovery.queue
        self.queue.create_graph("task", recovery_graph())

    def _claim_and_request(self, *, invocation="req-1", gap_key="missing-routing"):
        work = self.queue.claim(worker="w-target", task_id="task", node_id="target")
        request = self.recovery.request_gap(
            task_id="task", node_id="target", work_item_id=work["work_item_id"],
            graph_revision=1, gap_key=gap_key,
            description="Need an observed repository fact", invocation_id=invocation,
            requested_fact="routing-constraint",
        )
        return work, request

    def _artifact(self, request_id, *, invocation="step-artifact", outcome="found"):
        return self.recovery.record_project_artifact_lookup(
            request_id, invocation_id=invocation, outcome=outcome,
            source_refs=("project:repo:graph",),
            artifact_refs=(("artifact:routes@1",) if outcome == "found" else ()),
            payload={"snapshot": "project-index:1"},
        )

    def _tool(self, request_id, *, invocation="step-tool"):
        return self.recovery.record_authorized_tool_result(
            request_id, invocation_id=invocation, tool_ref="tool:repo-read",
            authorization_ref="auth:readonly", source_refs=("tool:repo:result",),
            result={"routes": ["/v1/items"]}, license="LicenseRef-repo-readonly",
            permissions=["read"],
        )

    def test_gap_request_waits_and_query_order_is_enforced_with_events(self):
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")
        work, request = self._claim_and_request()
        self.assertIsInstance(self.queue, L0NodeQueue)
        self.assertEqual(request["status"], "WAITING")
        self.assertEqual(request["task_id"], "task")
        self.assertEqual(request["node_id"], "target")
        self.assertEqual(request["work_item_id"], work["work_item_id"])
        self.assertEqual(request["graph_revision"], 1)
        self.assertEqual(request["node_version"], 1)
        self.assertFalse(request["training_eligible"])
        self.assertFalse(request["production_enabled"])
        self.assertFalse(self.recovery.training_eligible)
        waiting = self.queue.get_node("task", "target")
        self.assertEqual(waiting["status"], "WAITING")
        self.assertEqual(waiting["reason"], "L0_RECOVERY")
        self.assertEqual(waiting["l0_request_id"], request["request_id"])
        self.assertEqual(self.recovery.node_state("task", "target")["status"], "WAITING")
        self.assertEqual(self.queue.get_node("task", "sibling")["status"], "READY")

        with self.assertRaisesRegex(L0QueryOrderRejected, "PROJECT_ARTIFACT"):
            self.recovery.ask_user(
                request["request_id"], invocation_id="ask-jump",
                question="Which route should be used?",
            )
        self.assertEqual(self.recovery.steps(request["request_id"]), [])
        with self.assertRaisesRegex(L0QueryOrderRejected, "PROJECT_ARTIFACT"):
            self._tool(request["request_id"], invocation="tool-jump")
        self.assertEqual(self.recovery.steps(request["request_id"]), [])
        query_events = [
            event for event in self.recovery.events("task")
            if event["event"] == "L0_QUERY_ORDER_REJECTED"
        ]
        self.assertEqual(len(query_events), 2)
        self.assertEqual(
            query_events[0]["detail"]["missing_stages"],
            ["PROJECT_ARTIFACT", "AUTHORIZED_TOOL"],
        )
        self.assertEqual(query_events[1]["detail"]["missing_stages"], ["PROJECT_ARTIFACT"])

        artifact = self._artifact(request["request_id"])
        self.assertEqual(artifact["stage"], "PROJECT_ARTIFACT")
        self.assertEqual(artifact["source_refs"], ("project:repo:graph",))
        self.assertEqual(artifact["payload"]["artifact_refs"], ["artifact:routes@1"])
        with self.assertRaisesRegex(L0QueryOrderRejected, "AUTHORIZED_TOOL"):
            self.recovery.ask_user(
                request["request_id"], invocation_id="ask-before-tool",
                question="Which route should be used?",
            )
        tool = self._tool(request["request_id"])
        self.assertEqual(tool["stage"], "AUTHORIZED_TOOL")
        self.assertEqual(tool["authorization_ref"], "auth:readonly")
        self.assertEqual(tool["source_refs"], ("tool:repo:result",))
        self.assertEqual(tool["license"], "LicenseRef-repo-readonly")
        self.assertEqual(tool["permissions"], ["read"])
        asked = self.recovery.ask_user(
            request["request_id"], invocation_id="ask-final",
            question="Confirm pagination size?",
        )
        self.assertEqual(asked["stage"], "ASK_USER")
        self.assertEqual(
            asked["source_refs"], ("project:repo:graph", "tool:repo:result"),
        )
        steps = self.recovery.steps(request["request_id"])
        self.assertEqual(
            [item["stage"] for item in steps],
            ["PROJECT_ARTIFACT", "AUTHORIZED_TOOL", "ASK_USER"],
        )
        self.assertTrue(all(item["source_refs"] for item in steps))

    def test_response_requires_facts_sources_and_forbids_node_answers(self):
        _, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id, outcome="not_found")
        self._tool(request_id)
        common = {
            "task_id": "task", "node_id": "target",
            "work_item_id": request["work_item_id"], "graph_revision": 1,
        }
        with self.assertRaisesRegex(L0ResponseRejected, "source_refs"):
            self.recovery.respond(
                request_id, invocation_id="resp-no-source",
                facts={"branch": "main"}, source_refs=(), **common,
            )
        self.assertIsNone(self.recovery.response_for_request(request_id))
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")
        with self.assertRaisesRegex(L0ResponseRejected, "forbidden"):
            self.recovery.respond(
                request_id, invocation_id="resp-conclusion",
                facts={"branch": "main"}, source_refs=("tool:repo:result",),
                conclusion="use the main branch", **common,
            )
        with self.assertRaisesRegex(
            L0ResponseRejected, "forbidden conclusion/answer field: node_answer",
        ):
            self.recovery.respond(
                request_id, invocation_id="resp-node-answer",
                facts={"node_answer": "Use the main branch"},
                source_refs=("tool:repo:result",), **common,
            )
        with self.assertRaisesRegex(
            L0ResponseRejected, "inherit tool license/permissions unchanged",
        ):
            self.recovery.respond(
                request_id, invocation_id="resp-permission-escalation",
                facts={"branch": "main"}, source_refs=("tool:repo:result",),
                source_metadata=({
                    "source_ref": "tool:repo:result",
                    "license": "LicenseRef-repo-readonly",
                    "permissions": ["read", "write"],
                },), **common,
            )
        rejected = [
            event for event in self.recovery.events("task")
            if event["event"] == "L0_RESPONSE_REJECTED"
        ]
        self.assertEqual(len(rejected), 4)
        self.assertIsNone(self.recovery.response_for_request(request_id))
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")

        response = self.recovery.respond(
            request_id, invocation_id="resp-valid",
            facts={"branch": "main", "routes": ["/v1/items"]},
            source_refs=("tool:repo:result",), **common,
        )
        self.assertEqual(response["response_kind"], "fact")
        self.assertEqual(response["source_refs"], ("tool:repo:result",))
        self.assertEqual(response["facts"]["branch"], "main")
        self.assertEqual(response["source_metadata"], ({
            "source_ref": "tool:repo:result",
            "license": "LicenseRef-repo-readonly",
            "permissions": ["read"],
        },))
        self.assertNotIn("conclusion", response)
        self.assertNotIn("node_answer", response)
        self.assertFalse(response["training_eligible"])
        self.assertFalse(response["production_enabled"])
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")

    def test_exact_wake_rejects_cross_node_task_and_work_item(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id)
        with self.assertRaisesRegex(L0WakeRejected, "node_id"):
            self.recovery.respond(
                request_id, invocation_id="resp-cross-node", task_id="task",
                node_id="sibling", work_item_id=work["work_item_id"],
                graph_revision=1, facts={"observed": "constraint"},
                source_refs=("project:repo:graph",),
            )
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")
        self.assertIsNone(self.recovery.response_for_request(request_id))
        sibling_work = self.queue.claim(worker="w-sibling", task_id="task", node_id="sibling")
        self.assertEqual(sibling_work["status"], "CLAIMED")
        with self.assertRaisesRegex(L0WakeRejected, "task_id"):
            self.recovery.respond(
                request_id, invocation_id="resp-wrong-task", task_id="other",
                node_id="target", work_item_id=work["work_item_id"],
                graph_revision=1, facts={"observed": "constraint"},
                source_refs=("project:repo:graph",),
            )
        with self.assertRaisesRegex(L0WakeRejected, "work_item_id"):
            self.recovery.respond(
                request_id, invocation_id="resp-wrong-work", task_id="task",
                node_id="target", work_item_id="node-work:not-bound",
                graph_revision=1, facts={"observed": "constraint"},
                source_refs=("project:repo:graph",),
            )
        events = {event["event"] for event in self.recovery.events("task")}
        self.assertIn("L0_WAKE_REJECTED_NODE_MISMATCH", events)
        self.assertIn("L0_WAKE_REJECTED_TASK_MISMATCH", events)
        self.assertIn("L0_WAKE_REJECTED_WORK_ITEM_MISMATCH", events)
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")
        response = self.recovery.respond(
            request_id, invocation_id="resp-valid", task_id="task",
            node_id="target", work_item_id=work["work_item_id"],
            graph_revision=1, facts={"observed": "constraint"},
            source_refs=("project:repo:graph",),
        )
        self.assertEqual(response["node_id"], "target")
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")

    def test_stale_revision_response_is_rejected_without_waking(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id)
        common = {
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"],
            "facts": {"observed": "constraint"},
            "source_refs": ("project:repo:graph",),
        }
        with self.assertRaisesRegex(L0WakeRejected, "stale"):
            self.recovery.respond(
                request_id, invocation_id="resp-wrong-rev", graph_revision=99,
                **common,
            )
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")
        self.assertIsNone(self.recovery.response_for_request(request_id))

        nodes = list(recovery_graph())
        nodes[1] = replace(nodes[1], contract="Revised target contract")
        self.queue.revise_graph("task", nodes, expected_revision=1)
        self.assertEqual(self.recovery.graphs.load("task").revision, 2)
        for invocation, revision in (("resp-old-rev", 1), ("resp-new-rev", 2)):
            with self.assertRaisesRegex(L0WakeRejected, "stale"):
                self.recovery.respond(
                    request_id, invocation_id=invocation, graph_revision=revision,
                    **common,
                )
        stale_events = [
            event for event in self.recovery.events("task")
            if event["event"] == "L0_WAKE_REJECTED_STALE_REVISION"
        ]
        self.assertEqual(len(stale_events), 3)
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")
        self.assertIsNone(self.recovery.response_for_request(request_id))

    def test_sibling_continues_dependency_waits_and_duplicate_response_is_idempotent(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id)
        self._tool(request_id)
        with self.assertRaisesRegex(ValueError, "WAITING on L0 recovery"):
            self.queue.claim(worker="w-target-again", task_id="task", node_id="target")
        with self.assertRaisesRegex(ValueError, "dependencies are not ready"):
            self.queue.claim(worker="w-consumer-early", task_id="task", node_id="consumer")
        self.assertEqual(self.queue.work_items("task", "consumer"), [])

        sibling_work = self.queue.claim(worker="w-sibling", task_id="task", node_id="sibling")
        self.assertEqual(sibling_work["status"], "CLAIMED")
        self.queue.complete(sibling_work["work_item_id"], evidence=evidence("sibling"))
        self.assertEqual(self.queue.get_node("task", "sibling")["status"], "VERIFIED")
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")
        self.assertEqual(self.queue.get_node("task", "consumer")["status"], "WAITING")
        self.assertIsNone(self.recovery.graphs.load("task").evidence_for("target"))
        self.assertEqual(self.queue.work_items("task", "consumer"), [])
        with self.assertRaisesRegex(ValueError, "dependencies are not ready"):
            self.queue.claim(worker="w-consumer-early-2", task_id="task", node_id="consumer")

        args = {
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "graph_revision": 1,
            "facts": {"routes": ["/v1/items"]},
            "source_refs": ("tool:repo:result",),
        }
        response = self.recovery.respond(
            request_id, invocation_id="resp-exact", **args,
        )
        events_before = self.recovery.events("task")
        queue_events_before = self.queue.events("task")
        self.assertEqual(
            self.recovery.respond(request_id, invocation_id="resp-exact", **args),
            response,
        )
        self.assertEqual(self.recovery.events("task"), events_before)
        self.assertEqual(self.queue.events("task"), queue_events_before)
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")
        with closing(self.store.connect()) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM l0_rec_responses").fetchone()[0], 1,
            )

        with self.assertRaisesRegex(L0WakeRejected, "not WAITING"):
            self.recovery.respond(request_id, invocation_id="resp-late", **args)
        with closing(self.store.connect()) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM l0_rec_responses").fetchone()[0], 1,
            )
        target_work = self.queue.claim(worker="w-target-2", task_id="task", node_id="target")
        self.assertEqual(target_work["attempt"], 2)
        self.queue.complete(
            target_work["work_item_id"],
            evidence=evidence("target", outputs=("value",)),
        )
        self.assertEqual(self.queue.get_node("task", "consumer")["status"], "READY")
        consumer_work = self.queue.claim(worker="w-consumer", task_id="task", node_id="consumer")
        self.assertEqual(consumer_work["node_id"], "consumer")

    def test_sqlite_reopen_restores_waiting_steps_and_idempotent_invocations(self):
        role_queue = RoleQueue(self.store, run_id="run", max_claims=1)
        for key in ("source", "license", "contamination"):
            self.store.append("raw", key, {"training_eligible": False})
        self.store.append("raw", "review", {
            "source_ref": "source", "decision": "ACCEPTED",
            "scope": "role_task", "license_ref": "license",
            "contamination_ref": "contamination", "training_eligible": False,
        })
        legacy = role_queue.enqueue(
            work_item_id="legacy-job", task_id="task", role="L1",
            node_id="legacy-job", invocation_id="legacy-invoke",
            candidate_id="legacy-candidate", revision="legacy",
            source_evidence={"source_ref": "source", "review_ref": "review",
                             "authority": "reviewed"},
        )
        existing_tables = (
            "role_work", "node_graph_revisions", "node_graph_evidence",
            "node_queue_nodes", "node_queue_work", "node_queue_events",
        )
        with closing(self.store.connect()) as db:
            schemas_before = {
                name: db.execute(
                    "SELECT sql FROM sqlite_master WHERE name=?", (name,),
                ).fetchone()
                for name in existing_tables
            }
            graph_rows_before = {
                name: db.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()
                for name in ("node_graph_revisions", "node_graph_evidence")
            }

        work = self.queue.claim(worker="w-target", task_id="task", node_id="target")
        request_args = {
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "graph_revision": 1,
            "gap_key": "missing-routing", "description": "Need an observed repository fact",
            "invocation_id": "req-reopen", "requested_fact": "routing-constraint",
        }
        request = self.recovery.request_gap(**request_args)
        self.assertEqual(self.recovery.request_gap(**request_args), request)
        conflict_args = dict(request_args)
        conflict_args["description"] = "Different payload"
        with self.assertRaisesRegex(L0InvocationConflict, "different payload"):
            self.recovery.request_gap(**conflict_args)
        self.assertEqual(len(self.recovery.pending_requests("task")), 1)
        step_args = (request["request_id"],)
        self._artifact(step_args[0], invocation="reopen-artifact")
        self._tool(step_args[0], invocation="reopen-tool")
        steps = self.recovery.steps(step_args[0])
        self.assertEqual(len(steps), 2)

        reopened = L0Recovery(Store(self.directory), run_id="run", max_claims=3)
        self.assertEqual(reopened.get_request(request["request_id"]), request)
        self.assertEqual(reopened.pending_requests("task"), [request])
        self.assertEqual(reopened.steps(request["request_id"]), steps)
        self.assertEqual(reopened.queue.get_node("task", "target")["status"], "WAITING")
        self.assertEqual(reopened.node_state("task", "target")["status"], "WAITING")
        sibling = reopened.queue.claim(worker="w-sibling", task_id="task", node_id="sibling")
        self.assertEqual(sibling["status"], "CLAIMED")

        response_args = {
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "graph_revision": 1,
            "facts": {"branch": "main"},
            "source_refs": ("tool:repo:result",),
        }
        response = reopened.respond(
            request["request_id"], invocation_id="resp-reopen", **response_args,
        )
        self.assertEqual(response["source_metadata"], ({
            "source_ref": "tool:repo:result",
            "license": "LicenseRef-repo-readonly", "permissions": ["read"],
        },))
        events_after_wake = reopened.events("task")
        self.assertEqual(
            reopened.respond(request["request_id"], invocation_id="resp-reopen", **response_args),
            response,
        )
        self.assertEqual(reopened.events("task"), events_after_wake)
        with self.assertRaisesRegex(L0InvocationConflict, "different payload"):
            conflict_response = dict(response_args)
            conflict_response["facts"] = {"branch": "dev"}
            reopened.respond(
                request["request_id"], invocation_id="resp-reopen", **conflict_response,
            )
        self.assertEqual(reopened.queue.get_node("task", "target")["status"], "READY")

        again = L0Recovery(Store(self.directory), run_id="run", max_claims=3)
        self.assertEqual(again.get_request(request["request_id"])["status"], "WOKEN")
        self.assertEqual(again.get_response_by_invocation("resp-reopen"), response)
        self.assertEqual(again.queue.get_node("task", "target")["status"], "READY")
        with closing(self.store.connect()) as db:
            schemas_after = {
                name: db.execute(
                    "SELECT sql FROM sqlite_master WHERE name=?", (name,),
                ).fetchone()
                for name in existing_tables
            }
            graph_rows_after = {
                name: db.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()
                for name in ("node_graph_revisions", "node_graph_evidence")
            }
            l0_tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name LIKE 'l0_rec_%'",
                )
            }
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM l0_rec_responses").fetchone()[0], 1,
            )
        self.assertEqual(schemas_after, schemas_before)
        self.assertEqual(graph_rows_after, graph_rows_before)
        self.assertTrue({
            "l0_rec_requests", "l0_rec_steps",
            "l0_rec_responses", "l0_rec_events",
        }.issubset(l0_tables))
        self.assertEqual(role_queue.get("legacy-job"), legacy)


if __name__ == "__main__":
    unittest.main()
