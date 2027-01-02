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
    L0RecoveryError,
    L0ResponseRejected,
    L0WakeRejected,
    resolved_l2_gap,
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
from data_factory.node_queue import NodeQueue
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
        nodes = {item["node_id"]: item for item in self.queue.nodes("task")}
        self.assertEqual(nodes["target"]["status"], "WAITING")
        self.assertEqual(nodes["target"]["reason"], "L0_RECOVERY")
        self.assertEqual(nodes["target"]["l0_request_id"], request["request_id"])
        self.assertEqual(nodes["sibling"]["status"], "READY")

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
                facts={"routing-constraint": "main"}, source_refs=(), **common,
            )
        self.assertIsNone(self.recovery.response_for_request(request_id))
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")
        with self.assertRaisesRegex(L0ResponseRejected, "forbidden"):
            self.recovery.respond(
                request_id, invocation_id="resp-conclusion",
                facts={"routing-constraint": "main"}, source_refs=("tool:repo:result",),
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
                facts={"routing-constraint": "main"}, source_refs=("tool:repo:result",),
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
        self.assertTrue(all(
            not event["training_eligible"] and not event["production_enabled"]
            for event in rejected
        ))
        self.assertIsNone(self.recovery.response_for_request(request_id))
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")

        response = self.recovery.respond(
            request_id, invocation_id="resp-valid",
            facts={"routing-constraint": ["/v1/items"]},
            source_refs=("tool:repo:result",), **common,
        )
        self.assertEqual(response["response_kind"], "fact")
        self.assertEqual(response["source_refs"], ("tool:repo:result",))
        self.assertEqual(response["facts"]["routing-constraint"], ["/v1/items"])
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
                graph_revision=1, facts={"routing-constraint": "constraint"},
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
                graph_revision=1, facts={"routing-constraint": "constraint"},
                source_refs=("project:repo:graph",),
            )
        with self.assertRaisesRegex(L0WakeRejected, "work_item_id"):
            self.recovery.respond(
                request_id, invocation_id="resp-wrong-work", task_id="task",
                node_id="target", work_item_id="node-work:not-bound",
                graph_revision=1, facts={"routing-constraint": "constraint"},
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
            graph_revision=1, facts={"routing-constraint": "constraint"},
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
            "facts": {"routing-constraint": "constraint"},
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
        steps_before_stale = self.recovery.steps(request_id)
        with self.assertRaisesRegex(L0RecoveryError, "stale"):
            self.recovery.record_authorized_tool_result(
                request_id, invocation_id="tool-after-revise",
                tool_ref="tool:repo-read", authorization_ref="auth:readonly",
                source_refs=("tool:late",),
            )
        self.assertEqual(self.recovery.steps(request_id), steps_before_stale)
        with self.assertRaisesRegex(L0RecoveryError, "claimed|stale"):
            self.recovery.request_gap(
                task_id="task", node_id="target",
                work_item_id=work["work_item_id"], graph_revision=2,
                gap_key="missing-routing",
                description="Need an observed repository fact",
                invocation_id="req-after-revise",
                requested_fact="routing-constraint",
            )
        self.assertEqual(self.recovery.pending_requests("task"), [request])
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
            "facts": {"routing-constraint": ["/v1/items"]},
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
        self.assertEqual(
            sum(event["event"] == "L0_WAKE_REJECTED_ALREADY_RESOLVED"
                for event in self.recovery.events("task")),
            1,
        )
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
        request_conflicts = [
            event for event in self.recovery.events("task")
            if event["event"] == "L0_REQUEST_CONFLICT"
        ]
        self.assertEqual(len(request_conflicts), 1)
        self.assertEqual(
            request_conflicts[0]["detail"]["invocation_id"], "req-reopen",
        )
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
            "facts": {"routing-constraint": "main"},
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
        self.assertEqual(reopened.request_gap(**request_args)["status"], "WOKEN")
        self.assertEqual(reopened.events("task"), events_after_wake)
        with self.assertRaisesRegex(L0InvocationConflict, "different payload"):
            conflict_response = dict(response_args)
            conflict_response["facts"] = {"routing-constraint": "dev"}
            reopened.respond(
                request["request_id"], invocation_id="resp-reopen", **conflict_response,
            )
        response_conflicts = [
            event for event in reopened.events("task")
            if event["event"] == "L0_RESPONSE_CONFLICT"
        ]
        self.assertEqual(len(response_conflicts), 1)
        self.assertEqual(reopened.get_request(request["request_id"])["status"], "WOKEN")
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
        self.assertTrue(all(
            not item["training_eligible"] and not item["production_enabled"]
            for item in steps
        ))
        self.assertTrue(all(
            not item["training_eligible"] and not item["production_enabled"]
            for item in again.events("task")
        ))

    def test_gap_request_rejects_invalid_envelope_and_unbound_work(self):
        work = self.queue.claim(worker="w-target", task_id="task", node_id="target")
        base = {
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "graph_revision": 1,
            "gap_key": "missing-routing",
            "description": "Need an observed repository fact",
            "invocation_id": "req-boundary",
            "requested_fact": "routing-constraint",
        }
        invalid_envelopes = (
            ("blank-task", {"task_id": " "}),
            ("blank-node", {"node_id": ""}),
            ("non-string-work", {"work_item_id": 7}),
            ("blank-gap", {"gap_key": " "}),
            ("blank-description", {"description": "\t"}),
            ("blank-invocation", {"invocation_id": " "}),
            ("zero-revision", {"graph_revision": 0}),
            ("negative-revision", {"graph_revision": -1}),
            ("bool-revision", {"graph_revision": True}),
            ("float-revision", {"graph_revision": 1.0}),
            ("string-revision", {"graph_revision": "1"}),
            ("null-revision", {"graph_revision": None}),
            ("blank-requested-fact", {"requested_fact": " "}),
            ("non-string-requested-fact", {"requested_fact": 3}),
        )
        for label, patch in invalid_envelopes:
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    self.recovery.request_gap(**(base | patch))
        self.assertEqual(self.recovery.pending_requests(), [])
        self.assertEqual(self.queue.get_node("task", "target")["status"], "CLAIMED")

        sibling_work = self.queue.claim(worker="w-sibling", task_id="task", node_id="sibling")
        semantic_rejections = (
            ("unknown-task", {"task_id": "missing-task"}),
            ("noncurrent-revision", {"graph_revision": 2}),
            ("unknown-node", {"node_id": "missing-node"}),
            ("missing-work", {"work_item_id": "node-work:missing"}),
            ("wrong-work-node", {"work_item_id": sibling_work["work_item_id"]}),
        )
        events_before = len(self.recovery.events())
        for label, patch in semantic_rejections:
            with self.subTest(label=label):
                with self.assertRaises(L0RecoveryError):
                    self.recovery.request_gap(**(base | patch))
                self.assertEqual(self.recovery.pending_requests(), [])
                self.assertEqual(self.queue.get_node("task", "target")["status"], "CLAIMED")
        rejected = [
            event for event in self.recovery.events()[events_before:]
            if event["event"] == "L0_REQUEST_REJECTED"
        ]
        self.assertEqual(len(rejected), len(semantic_rejections))
        self.assertTrue(all(event["detail"]["reason"] for event in rejected))

        self.queue.fail(work["work_item_id"], error="hold for check", retryable=True)
        with self.assertRaises(L0RecoveryError):
            self.recovery.request_gap(**(base | {"invocation_id": "req-unclaimed"}))
        self.assertEqual(self.recovery.pending_requests(), [])
        self.assertEqual(self.queue.get_node("task", "target")["status"], "FAILED_RETRYABLE")

    def test_request_hold_failure_rolls_back_and_allows_retry(self):
        work = self.queue.claim(worker="w-target", task_id="task", node_id="target")
        args = {
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "graph_revision": 1,
            "gap_key": "missing-routing",
            "description": "Need an observed repository fact",
            "invocation_id": "req-hold-failure",
            "requested_fact": "routing-constraint",
        }
        original_fail = self.queue.fail

        def fail_unavailable(work_item_id, **kwargs):
            raise ValueError("hold unavailable")

        self.queue.fail = fail_unavailable
        try:
            with self.assertRaisesRegex(L0RecoveryError, "unable to hold work item"):
                self.recovery.request_gap(**args)
        finally:
            self.queue.fail = original_fail

        self.assertEqual(self.recovery.pending_requests("task"), [])
        self.assertIsNone(self.recovery.get_request_by_invocation("req-hold-failure"))
        self.assertEqual(self.queue.get_node("task", "target")["status"], "CLAIMED")
        self.assertEqual(self.queue.get(work["work_item_id"])["status"], "CLAIMED")
        events = self.recovery.events("task")
        rejected = [event for event in events if event["event"] == "L0_REQUEST_REJECTED"]
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0]["detail"]["reason"], "queue hold failed")
        self.assertFalse(any(event["event"] == "L0_GAP_REQUESTED" for event in events))

        request = self.recovery.request_gap(**args)
        self.assertEqual(request["status"], "WAITING")
        self.assertEqual(self.recovery.pending_requests("task"), [request])
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")

    def test_lookup_steps_validate_outcomes_sources_and_authorization(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        artifact_rejections = (
            ("bad-outcome", lambda: self.recovery.record_project_artifact_lookup(
                request_id, invocation_id="bad-artifact-outcome", outcome="unknown",
                source_refs=("project:repo:graph",),
            )),
            ("found-without-artifact", lambda: self.recovery.record_project_artifact_lookup(
                request_id, invocation_id="bad-artifact-found", outcome="found",
                source_refs=("project:repo:graph",),
            )),
            ("empty-sources", lambda: self.recovery.record_project_artifact_lookup(
                request_id, invocation_id="bad-artifact-empty-source", outcome="not_found",
                source_refs=(),
            )),
            ("duplicate-sources", lambda: self.recovery.record_project_artifact_lookup(
                request_id, invocation_id="bad-artifact-dup-source", outcome="not_found",
                source_refs=("project:repo:graph", "project:repo:graph"),
            )),
        )
        for label, action in artifact_rejections:
            with self.subTest(label=label):
                with self.assertRaises(L0RecoveryError):
                    action()
                self.assertEqual(self.recovery.steps(request_id), [])

        artifact = self.recovery.record_project_artifact_lookup(
            request_id, invocation_id="valid-artifact", outcome="not_found",
            source_refs=("project:repo:graph",),
        )
        self.assertEqual(artifact["outcome"], "not_found")
        tool_rejections = (
            ("bad-outcome", lambda: self.recovery.record_authorized_tool_result(
                request_id, invocation_id="bad-tool-outcome", tool_ref="tool:repo-read",
                authorization_ref="auth:readonly", outcome="unknown",
                source_refs=("tool:repo:result",),
            )),
            ("missing-tool", lambda: self.recovery.record_authorized_tool_result(
                request_id, invocation_id="bad-tool-ref", tool_ref=" ",
                authorization_ref="auth:readonly", source_refs=("tool:repo:result",),
            )),
            ("missing-authorization", lambda: self.recovery.record_authorized_tool_result(
                request_id, invocation_id="bad-tool-auth", tool_ref="tool:repo-read",
                authorization_ref=None, source_refs=("tool:repo:result",),
            )),
            ("empty-sources", lambda: self.recovery.record_authorized_tool_result(
                request_id, invocation_id="bad-tool-source", tool_ref="tool:repo-read",
                authorization_ref="auth:readonly", source_refs=(),
            )),
        )
        for label, action in tool_rejections:
            with self.subTest(label=label):
                with self.assertRaises(L0RecoveryError):
                    action()
                self.assertEqual(len(self.recovery.steps(request_id)), 1)

        tool = self.recovery.record_authorized_tool_result(
            request_id, invocation_id="valid-denied-tool", tool_ref="tool:repo-read",
            authorization_ref="auth:readonly", outcome="denied",
            source_refs=("tool:denied",),
        )
        self.assertEqual(tool["outcome"], "denied")
        with self.assertRaises(L0RecoveryError):
            self.recovery.ask_user(
                request_id, invocation_id="bad-question", question=" ",
            )
        self.assertEqual(len(self.recovery.steps(request_id)), 2)
        asked = self.recovery.ask_user(
            request_id, invocation_id="valid-question",
            question="Which pagination size is allowed?",
        )
        self.assertEqual(asked["outcome"], "asked")
        self.assertEqual(
            asked["source_refs"], ("project:repo:graph", "tool:denied"),
        )
        steps = self.recovery.steps(request_id)
        self.assertEqual(
            [(step["stage"], step["outcome"]) for step in steps],
            [
                ("PROJECT_ARTIFACT", "not_found"),
                ("AUTHORIZED_TOOL", "denied"),
                ("ASK_USER", "asked"),
            ],
        )
        self.assertTrue(all(
            not step["training_eligible"] and not step["production_enabled"]
            for step in steps
        ))
        rejected = [
            event for event in self.recovery.events("task")
            if event["event"] == "L0_STEP_REJECTED"
        ]
        self.assertEqual(len(rejected), 9)
        self.assertTrue(all(event["detail"]["reason"] for event in rejected))

    def test_stage_regression_step_replay_conflict_and_post_wake_freeze(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        artifact_args = {
            "invocation_id": "audit-artifact", "outcome": "not_found",
            "source_refs": ("project:repo:graph",), "artifact_refs": (),
            "payload": {"snapshot": "audit-a"},
        }
        artifact = self.recovery.record_project_artifact_lookup(
            request_id, **artifact_args,
        )
        self._tool(request_id, invocation="audit-tool")
        self.recovery.ask_user(
            request_id, invocation_id="audit-question",
            question="Which pagination size is allowed?",
        )
        steps_before = self.recovery.steps(request_id)
        for label, action in (
            ("artifact-after-ask", lambda: self.recovery.record_project_artifact_lookup(
                request_id, invocation_id="late-artifact", outcome="not_found",
                source_refs=("project:later",),
            )),
            ("tool-after-ask", lambda: self.recovery.record_authorized_tool_result(
                request_id, invocation_id="late-tool", tool_ref="tool:repo-read",
                authorization_ref="auth:readonly", source_refs=("tool:later",),
            )),
        ):
            with self.subTest(label=label):
                with self.assertRaisesRegex(L0QueryOrderRejected, "regression"):
                    action()
                self.assertEqual(self.recovery.steps(request_id), steps_before)
        query_rejections = [
            event for event in self.recovery.events("task")
            if event["event"] == "L0_QUERY_ORDER_REJECTED"
        ]
        self.assertEqual(len(query_rejections), 2)
        self.assertTrue(all(
            event["detail"]["reason"] == "query order regression"
            for event in query_rejections
        ))

        events_before_replay = self.recovery.events("task")
        self.assertEqual(
            self.recovery.record_project_artifact_lookup(request_id, **artifact_args),
            artifact,
        )
        self.assertEqual(self.recovery.events("task"), events_before_replay)
        self.assertEqual(len(self.recovery.steps(request_id)), 3)

        conflict_args = dict(artifact_args)
        conflict_args["payload"] = {"snapshot": "audit-b"}
        with self.assertRaises(L0InvocationConflict):
            self.recovery.record_project_artifact_lookup(request_id, **conflict_args)
        self.assertIn(
            "L0_STEP_CONFLICT",
            {event["event"] for event in self.recovery.events("task")},
        )
        self.assertEqual(len(self.recovery.steps(request_id)), 3)

        self.queue.create_graph("task-other", recovery_graph())
        other_work = self.queue.claim(
            worker="w-other", task_id="task-other", node_id="target",
        )
        other_request = self.recovery.request_gap(
            task_id="task-other", node_id="target",
            work_item_id=other_work["work_item_id"], graph_revision=1,
            gap_key="missing-routing", description="Other task gap",
            invocation_id="req-other",
        )
        with self.assertRaises(L0InvocationConflict):
            self.recovery.record_project_artifact_lookup(
                other_request["request_id"], **artifact_args,
            )
        self.assertEqual(self.recovery.steps(other_request["request_id"]), [])

        response = self.recovery.respond(
            request_id, invocation_id="audit-response",
            task_id="task", node_id="target",
            work_item_id=work["work_item_id"], graph_revision=1,
            facts={"routing-constraint": ["/v1/items"]},
            source_refs=("project:repo:graph", "tool:repo:result"),
        )
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")
        events_after_wake = self.recovery.events("task")
        self.assertEqual(
            self.recovery.record_project_artifact_lookup(request_id, **artifact_args),
            artifact,
        )
        self.assertEqual(self.recovery.events("task"), events_after_wake)
        with self.assertRaisesRegex(L0RecoveryError, "not WAITING"):
            self.recovery.record_authorized_tool_result(
                request_id, invocation_id="post-wake-tool",
                tool_ref="tool:repo-read", authorization_ref="auth:readonly",
                source_refs=("tool:post-wake",),
            )
        self.assertEqual(self.recovery.steps(request_id), steps_before)
        self.assertEqual(self.recovery.get_request(request_id)["status"], "WOKEN")
        self.assertEqual(response["request_id"], request_id)

    def test_response_requires_project_lookup_and_valid_fact_metadata(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        binding = {
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "graph_revision": 1,
        }
        with self.assertRaisesRegex(L0ResponseRejected, "project artifact"):
            self.recovery.respond(
                request_id, invocation_id="resp-before-artifact",
                facts={"routing-constraint": "main"},
                source_refs=("project:repo:graph",), **binding,
            )
        self.assertIsNone(self.recovery.response_for_request(request_id))
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")

        self._artifact(request_id)
        invalid_payloads = (
            ("empty-dict", {"facts": {}}),
            ("empty-list", {"facts": []}),
            ("list-empty-object", {"facts": [{}]}),
            ("list-primitive", {"facts": [1]}),
            ("null-facts", {"facts": None}),
            ("duplicate-sources", {
                "source_refs": ("project:repo:graph", "project:repo:graph"),
            }),
            ("unknown-field", {"unexpected": "value"}),
            ("nested-forbidden", {
                "facts": {"nested": {"final_answer": "use main"}},
            }),
            ("normalized-forbidden", {
                "facts": {" Node Answer ": "use main"},
            }),
            ("metadata-unbound-ref", {
                "source_metadata": ({
                    "source_ref": "forged:source", "license": "LicenseRef-forged",
                },),
            }),
            ("metadata-not-collection", {"source_metadata": "not-a-list"}),
            ("metadata-missing-ref", {
                "source_metadata": ({"license": "LicenseRef-repo-readonly"},),
            }),
            ("metadata-invented-for-project", {
                "source_metadata": ({
                    "source_ref": "project:repo:graph",
                    "license": "FAKE", "permissions": ["write"],
                },),
            }),
            ("metadata-unknown-field", {
                "source_metadata": ({
                    "source_ref": "project:repo:graph", "note": "invented",
                },),
            }),
            ("facts-wrong-key", {"facts": {"branch": "main"}}),
            ("facts-extra-key", {
                "facts": {"routing-constraint": "main", "extra": 1},
            }),
            ("list-facts", {"facts": [{"routing-constraint": "main"}]}),
            ("forged-source", {"source_refs": ("forged:source",)}),
        )
        for label, patch in invalid_payloads:
            with self.subTest(label=label):
                args = {
                    **binding, "facts": {"routing-constraint": "main"},
                    "source_refs": ("project:repo:graph",),
                }
                args.update(patch)
                with self.assertRaises(L0ResponseRejected):
                    self.recovery.respond(
                        request_id, invocation_id=f"resp-invalid-{label}", **args,
                    )
                self.assertIsNone(self.recovery.response_for_request(request_id))
                self.assertEqual(
                    self.queue.get_node("task", "target")["status"], "WAITING",
                )
        rejected = [
            event for event in self.recovery.events("task")
            if event["event"] == "L0_RESPONSE_REJECTED"
        ]
        self.assertEqual(len(rejected), 1 + len(invalid_payloads))

        response = self.recovery.respond(
            request_id, invocation_id="resp-valid-facts",
            facts={"routing-constraint": {"branch": "main"}},
            source_refs=("project:repo:graph",), **binding,
        )
        self.assertEqual(
            response["facts"], {"routing-constraint": {"branch": "main"}},
        )
        self.assertEqual(response["response_kind"], "fact")
        self.assertEqual(response["source_metadata"], ())
        self.assertFalse(response["training_eligible"])
        self.assertFalse(response["production_enabled"])
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")

    def test_respond_envelope_boundaries_and_unknown_request_are_rejected(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id)
        valid = {
            "request_id": request_id, "invocation_id": "resp-boundary",
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "graph_revision": 1,
            "facts": {"routing-constraint": "constraint"},
            "source_refs": ("project:repo:graph",),
        }
        invalid = (
            ("blank-request-id", {"request_id": " "}),
            ("non-string-request-id", {"request_id": 7}),
            ("blank-invocation", {"invocation_id": " "}),
            ("non-string-invocation", {"invocation_id": 7}),
            ("blank-task", {"task_id": ""}),
            ("blank-node", {"node_id": " "}),
            ("blank-work", {"work_item_id": ""}),
            ("zero-revision", {"graph_revision": 0}),
            ("negative-revision", {"graph_revision": -1}),
            ("bool-revision", {"graph_revision": True}),
            ("float-revision", {"graph_revision": 1.0}),
            ("string-revision", {"graph_revision": "1"}),
            ("null-revision", {"graph_revision": None}),
        )
        for label, patch in invalid:
            with self.subTest(label=label):
                args = dict(valid)
                args.update(patch)
                request_arg = args.pop("request_id")
                with self.assertRaises(ValueError):
                    self.recovery.respond(request_arg, **args)
                self.assertIsNone(self.recovery.response_for_request(request_id))
                self.assertEqual(
                    self.queue.get_node("task", "target")["status"], "WAITING",
                )

        unknown_args = dict(valid)
        unknown_args.pop("request_id")
        unknown_args["invocation_id"] = "resp-unknown-request"
        with self.assertRaises(KeyError):
            self.recovery.respond("l0-request:missing", **unknown_args)
        self.assertEqual(self.recovery.pending_requests("task"), [request])
        self.assertEqual(len(self.recovery.steps(request_id)), 1)

    def test_abandon_settles_request_without_response_and_frees_node(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id)
        steps_before = self.recovery.steps(request_id)
        self.recovery.abandon(request_id, reason="gap withdrawn", retry=True)

        self.assertEqual(self.recovery.get_request(request_id)["status"], "ABANDONED")
        self.assertEqual(
            self.recovery.get_request_by_invocation("req-1")["status"], "ABANDONED",
        )
        self.assertEqual(self.recovery.pending_requests("task"), [])
        self.assertIsNone(self.recovery.response_for_request(request_id))
        self.assertEqual(self.recovery.steps(request_id), steps_before)
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")
        self.assertNotIn(
            "l0_request_id", self.queue.get_node("task", "target"),
        )
        events = self.recovery.events("task")
        self.assertEqual(
            [event["detail"]["reason"] for event in events
             if event["event"] == "L0_ABANDONED"],
            ["gap withdrawn"],
        )
        self.assertFalse(any(event["event"] == "L0_WAKE_ACCEPTED" for event in events))

        with self.assertRaises(L0WakeRejected):
            self.recovery.respond(
                request_id, invocation_id="resp-after-abandon",
                task_id="task", node_id="target",
                work_item_id=work["work_item_id"], graph_revision=1,
                facts={"routing-constraint": "main"},
                source_refs=("project:repo:graph",),
            )
        self.assertIsNone(self.recovery.response_for_request(request_id))
        with self.assertRaises(ValueError):
            self.recovery.abandon(request_id, reason="again", retry=True)
        with self.assertRaises(ValueError):
            self.recovery.abandon("l0-request:missing", reason="again", retry=True)

        work2 = self.queue.claim(worker="w-target-2", task_id="task", node_id="target")
        self.assertEqual(work2["attempt"], 2)
        request2 = self.recovery.request_gap(
            task_id="task", node_id="target",
            work_item_id=work2["work_item_id"], graph_revision=1,
            gap_key="missing-routing", description="Need the gap again",
            invocation_id="req-2", requested_fact="routing-constraint",
        )
        self.assertNotEqual(request2["request_id"], request_id)
        self.assertEqual(request2["status"], "WAITING")
        self.assertEqual(self.recovery.pending_requests("task"), [request2])

        self.recovery.abandon(request2["request_id"], reason="stopped", retry=False)
        self.assertEqual(
            self.recovery.get_request(request2["request_id"])["status"], "ABANDONED",
        )
        self.assertEqual(self.recovery.pending_requests("task"), [])
        self.assertEqual(
            self.queue.get(work2["work_item_id"])["status"], "FAILED_TERMINAL",
        )
        self.assertEqual(
            self.queue.get_node("task", "target")["status"], "FAILED_TERMINAL",
        )
        self.assertIsNone(self.recovery.response_for_request(request2["request_id"]))
        with self.assertRaises(ValueError):
            self.queue.claim(worker="w-target-3", task_id="task", node_id="target")

    def test_two_tasks_with_same_node_id_wait_and_wake_independently(self):
        self.queue.create_graph("task-2", recovery_graph())
        work1 = self.queue.claim(worker="w-1", task_id="task", node_id="target")
        work2 = self.queue.claim(worker="w-2", task_id="task-2", node_id="target")
        request1 = self.recovery.request_gap(
            task_id="task", node_id="target",
            work_item_id=work1["work_item_id"], graph_revision=1,
            gap_key="missing-routing", description="First task gap",
            invocation_id="req-task-1",
        )
        request2 = self.recovery.request_gap(
            task_id="task-2", node_id="target",
            work_item_id=work2["work_item_id"], graph_revision=1,
            gap_key="missing-routing", description="Second task gap",
            invocation_id="req-task-2",
        )
        self._artifact(request1["request_id"], invocation="artifact-task-1")
        self._artifact(request2["request_id"], invocation="artifact-task-2")
        self.assertEqual(self.recovery.pending_requests("task"), [request1])
        self.assertEqual(self.recovery.pending_requests("task-2"), [request2])
        self.assertEqual(
            {item["node_id"]: item["status"] for item in self.queue.nodes("task")}["target"],
            "WAITING",
        )
        self.assertEqual(
            {item["node_id"]: item["status"] for item in self.queue.nodes("task-2")}["target"],
            "WAITING",
        )

        response1 = self.recovery.respond(
            request1["request_id"], invocation_id="resp-task-1",
            task_id="task", node_id="target",
            work_item_id=work1["work_item_id"], graph_revision=1,
            facts={"branch": "main"},
            source_refs=("project:repo:graph",),
        )
        self.assertEqual(response1["task_id"], "task")
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")
        self.assertEqual(self.queue.get_node("task-2", "target")["status"], "WAITING")
        self.assertEqual(self.recovery.pending_requests(), [request2])
        self.assertIsNone(self.recovery.response_for_request(request2["request_id"]))

        with self.assertRaises(L0WakeRejected):
            self.recovery.respond(
                request2["request_id"], invocation_id="resp-cross-task-work",
                task_id="task-2", node_id="target",
                work_item_id=work1["work_item_id"], graph_revision=1,
                facts={"branch": "other"},
                source_refs=("project:repo:graph",),
            )
        self.assertIn(
            "L0_WAKE_REJECTED_WORK_ITEM_MISMATCH",
            {event["event"] for event in self.recovery.events("task-2")},
        )
        self.assertEqual(self.queue.get_node("task-2", "target")["status"], "WAITING")

        response2 = self.recovery.respond(
            request2["request_id"], invocation_id="resp-task-2",
            task_id="task-2", node_id="target",
            work_item_id=work2["work_item_id"], graph_revision=1,
            facts={"branch": "other"},
            source_refs=("project:repo:graph",),
        )
        self.assertEqual(response2["task_id"], "task-2")
        self.assertEqual(self.queue.get_node("task-2", "target")["status"], "READY")

    def test_resolved_l2_gap_requires_exact_woken_identity_and_blocks_sibling_leak(self):
        work, request = self._claim_and_request(gap_key="missing-routing")
        request_id = request["request_id"]
        self._artifact(request_id, invocation="artifact-gap-1")
        gap1 = {
            "run_id": "run", "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "revision": 1,
            "node_version": 1, "request_id": "missing-routing",
        }
        with closing(self.store.connect()) as db:
            self.assertIsNone(resolved_l2_gap(db, gap1))
        response1 = self.recovery.respond(
            request_id, invocation_id="response-gap-1",
            task_id="task", node_id="target",
            work_item_id=work["work_item_id"], graph_revision=1,
            facts={"routing-constraint": "main"},
            source_refs=("project:repo:graph",),
        )
        with closing(self.store.connect()) as db:
            self.assertEqual(resolved_l2_gap(db, gap1), response1)

        self.queue.create_graph("task-2", recovery_graph())
        work2 = self.queue.claim(worker="w-2", task_id="task-2", node_id="target")
        request2 = self.recovery.request_gap(
            task_id="task-2", node_id="target",
            work_item_id=work2["work_item_id"], graph_revision=1,
            gap_key="missing-routing", description="Second task same gap key",
            invocation_id="req-gap-2",
        )
        self._artifact(request2["request_id"], invocation="artifact-gap-2")
        response2 = self.recovery.respond(
            request2["request_id"], invocation_id="response-gap-2",
            task_id="task-2", node_id="target",
            work_item_id=work2["work_item_id"], graph_revision=1,
            facts={"branch": "other"},
            source_refs=("project:repo:graph",),
        )
        gap2 = {
            "run_id": "run", "task_id": "task-2", "node_id": "target",
            "work_item_id": work2["work_item_id"], "revision": 1,
            "node_version": 1, "request_id": "missing-routing",
        }
        with closing(self.store.connect()) as db:
            self.assertEqual(resolved_l2_gap(db, gap1), response1)
            self.assertEqual(resolved_l2_gap(db, gap2), response2)
            for field, value in (
                ("run_id", "other-run"),
                ("task_id", "other-task"),
                ("node_id", "sibling"),
                ("work_item_id", "node-work:other"),
                ("revision", 2),
                ("node_version", 2),
                ("request_id", "other-gap"),
            ):
                with self.subTest(field=field):
                    self.assertIsNone(resolved_l2_gap(db, gap1 | {field: value}))

    def test_recovery_rejects_queue_bound_to_different_run_or_store(self):
        other_run_queue = NodeQueue(self.store, run_id="other")
        with self.assertRaisesRegex(ValueError, "run_id"):
            L0Recovery(self.store, run_id="run", queue=other_run_queue)

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        other_store = Store(directory.name)
        other_store_queue = NodeQueue(other_store, run_id="run")
        with self.assertRaisesRegex(ValueError, "store"):
            L0Recovery(self.store, run_id="run", queue=other_store_queue)

    def test_response_rejects_forged_sources_and_invented_metadata(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id)
        binding = {
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "graph_revision": 1,
        }
        with self.assertRaisesRegex(
            L0ResponseRejected, "recorded investigation steps",
        ):
            self.recovery.respond(
                request_id, invocation_id="resp-forged-source",
                facts={"routing-constraint": "main"},
                source_refs=("forged:source",), **binding,
            )
        self.assertIsNone(self.recovery.response_for_request(request_id))
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")
        with self.assertRaisesRegex(
            L0ResponseRejected, "recorded source metadata",
        ):
            self.recovery.respond(
                request_id, invocation_id="resp-invented-license",
                facts={"routing-constraint": "main"},
                source_refs=("project:repo:graph",),
                source_metadata=({
                    "source_ref": "project:repo:graph",
                    "license": "FAKE", "permissions": ["write"],
                },), **binding,
            )
        self.assertIsNone(self.recovery.response_for_request(request_id))
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")
        response = self.recovery.respond(
            request_id, invocation_id="resp-project-only",
            facts={"routing-constraint": "main"},
            source_refs=("project:repo:graph",), **binding,
        )
        self.assertEqual(response["source_metadata"], ())
        self.assertEqual(response["source_refs"], ("project:repo:graph",))

    def test_clarification_reply_source_is_allowed_only_after_ask_user(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id)
        self._tool(request_id)
        with self.assertRaisesRegex(
            L0ResponseRejected, "recorded investigation steps",
        ):
            # The source is not from a step and no ASK_USER was recorded yet.
            self.recovery.respond(
                request_id, invocation_id="resp-reply-too-early",
                task_id="task", node_id="target",
                work_item_id=work["work_item_id"], graph_revision=1,
                facts={"routing-constraint": "main"},
                source_refs=("fixture:user-fact",),
            )
        self.recovery.ask_user(
            request_id, invocation_id="ask-reply",
            question="Which routing constraint applies?",
        )
        response = self.recovery.respond(
            request_id, invocation_id="resp-user-reply",
            task_id="task", node_id="target",
            work_item_id=work["work_item_id"], graph_revision=1,
            facts={"routing-constraint": "main"},
            source_refs=("fixture:user-fact",),
            source_metadata=({
                "source_ref": "fixture:user-fact", "license": "FixtureLicense",
            },),
        )
        self.assertEqual(response["source_refs"], ("fixture:user-fact",))
        self.assertEqual(response["source_metadata"], ({
            "source_ref": "fixture:user-fact", "license": "FixtureLicense",
        },))
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")

    def test_facts_must_equal_requested_fact_and_recorded_observation(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self.recovery.record_project_artifact_lookup(
            request_id, invocation_id="observed-artifact", outcome="found",
            source_refs=("project:repo:graph",),
            artifact_refs=("artifact:routes@1",),
            payload={"facts": {"routing-constraint": "observed-value"}},
        )
        binding = {
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "graph_revision": 1,
            "source_refs": ("project:repo:graph",),
        }
        with self.assertRaisesRegex(
            L0ResponseRejected, "exactly the requested fact",
        ):
            self.recovery.respond(
                request_id, invocation_id="resp-wrong-fact",
                facts={"branch": "main"}, **binding,
            )
        with self.assertRaisesRegex(
            L0ResponseRejected, "recorded observation",
        ):
            self.recovery.respond(
                request_id, invocation_id="resp-drifted-value",
                facts={"routing-constraint": "drifted-value"}, **binding,
            )
        self.assertIsNone(self.recovery.response_for_request(request_id))
        response = self.recovery.respond(
            request_id, invocation_id="resp-matching-value",
            facts={"routing-constraint": "observed-value"}, **binding,
        )
        self.assertEqual(
            response["facts"], {"routing-constraint": "observed-value"},
        )
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")

    def test_identity_and_status_are_checked_before_payload(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id)
        work_item_id = work["work_item_id"]
        with self.assertRaisesRegex(L0WakeRejected, "task_id"):
            self.recovery.respond(
                request_id, invocation_id="resp-wrong-task-bad-payload",
                task_id="other", node_id="target", work_item_id=work_item_id,
                graph_revision=1, facts={}, source_refs=(),
            )
        response = self.recovery.respond(
            request_id, invocation_id="resp-valid-order",
            task_id="task", node_id="target", work_item_id=work_item_id,
            graph_revision=1, facts={"routing-constraint": "main"},
            source_refs=("project:repo:graph",),
        )
        self.assertEqual(response["task_id"], "task")
        with self.assertRaisesRegex(L0WakeRejected, "not WAITING"):
            self.recovery.respond(
                request_id, invocation_id="resp-resolved-bad-payload",
                task_id="task", node_id="target", work_item_id=work_item_id,
                graph_revision=1, facts={}, source_refs=(),
            )

    def test_project_lookup_and_clarification_are_recorded_once_per_request(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id, invocation="artifact-first")
        with self.assertRaisesRegex(
            L0RecoveryError, "recorded once per request",
        ):
            self._artifact(request_id, invocation="artifact-second")
        self.assertEqual(
            [step["stage"] for step in self.recovery.steps(request_id)],
            ["PROJECT_ARTIFACT"],
        )
        self._tool(request_id)
        self.recovery.ask_user(
            request_id, invocation_id="ask-first",
            question="Which routing constraint applies?",
        )
        steps_before = self.recovery.steps(request_id)
        with self.assertRaisesRegex(
            L0RecoveryError, "clarification is already recorded",
        ):
            self.recovery.ask_user(
                request_id, invocation_id="ask-second",
                question="A second clarification?",
            )
        self.assertEqual(self.recovery.steps(request_id), steps_before)

    def test_abandon_retry_budget_exhaustion_settles_terminal(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(directory.name)
        recovery = L0Recovery(store, run_id="run-budget", max_claims=1)
        queue = recovery.queue
        queue.create_graph("task", recovery_graph())
        work = queue.claim(worker="w-budget", task_id="task", node_id="target")
        request = recovery.request_gap(
            task_id="task", node_id="target", work_item_id=work["work_item_id"],
            graph_revision=1, gap_key="missing-routing",
            description="Need an observed repository fact",
            invocation_id="req-budget", requested_fact="routing-constraint",
        )
        recovery.abandon(request["request_id"], reason="stopped", retry=True)
        self.assertEqual(
            recovery.get_request(request["request_id"])["status"], "ABANDONED",
        )
        self.assertEqual(recovery.pending_requests("task"), [])
        self.assertEqual(
            queue.get(work["work_item_id"])["status"], "FAILED_TERMINAL",
        )
        self.assertEqual(queue.get_node("task", "target")["status"], "FAILED_TERMINAL")
        blocked = [
            event for event in recovery.events("task")
            if event["event"] == "L0_RETRY_BLOCKED"
        ]
        self.assertEqual(len(blocked), 1)
        self.assertTrue(blocked[0]["detail"]["terminal"])
        self.assertIn("claim budget exhausted", blocked[0]["detail"]["error"])
        with self.assertRaises(ValueError):
            queue.claim(worker="w-budget-2", task_id="task", node_id="target")


    def test_project_lookup_not_found_rejects_artifacts_and_unknown_reason(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        with self.assertRaisesRegex(L0RecoveryError, "forbids artifact_refs"):
            self.recovery.record_project_artifact_lookup(
                request_id, invocation_id="notfound-artifact", outcome="not_found",
                source_refs=("project:repo:graph",),
                artifact_refs=("artifact:routes@1",),
            )
        with self.assertRaisesRegex(L0RecoveryError, "absent or conflict"):
            self.recovery.record_project_artifact_lookup(
                request_id, invocation_id="notfound-reason", outcome="not_found",
                source_refs=("project:repo:graph",), artifact_refs=(),
                payload={"reason": "other"},
            )
        self.assertEqual(self.recovery.steps(request_id), [])

    def test_failed_tool_or_guessed_fact_never_becomes_a_verified_response(self):
        work, request = self._claim_and_request()
        request_id = request["request_id"]
        self._artifact(request_id, outcome="not_found")
        self.recovery.record_authorized_tool_result(
            request_id, invocation_id="tool-error", tool_ref="tool:repo-read",
            authorization_ref="auth:readonly", outcome="error",
            source_refs=("tool:error",),
            result={"routing-constraint": "speculated", "error": "timeout"},
        )
        common = {
            "task_id": "task", "node_id": "target",
            "work_item_id": work["work_item_id"], "graph_revision": 1,
        }
        with self.assertRaisesRegex(
            L0ResponseRejected, "successful recorded investigation steps",
        ):
            self.recovery.respond(
                request_id, invocation_id="resp-from-error",
                facts={"routing-constraint": "speculated"},
                source_refs=("tool:error",), **common,
            )
        self.assertIsNone(self.recovery.response_for_request(request_id))
        self.assertEqual(self.recovery.get_request(request_id)["status"], "WAITING")
        self.assertEqual(self.queue.get_node("task", "target")["status"], "WAITING")
        self.assertNotIn("FAILED_TERMINAL",
                         {item["status"] for item in self.queue.nodes("task")})

        self.recovery.ask_user(
            request_id, invocation_id="ask-after-error",
            question="Which routing constraint is authoritative?",
        )
        response = self.recovery.respond(
            request_id, invocation_id="user-answer",
            facts={"routing-constraint": "main"},
            source_refs=("user:reply",), **common,
        )
        self.assertEqual(response["facts"], {"routing-constraint": "main"})
        self.assertEqual(self.recovery.get_request(request_id)["status"], "WOKEN")
        self.assertEqual(self.queue.get_node("task", "target")["status"], "READY")
        self.assertNotIn("speculated", repr(self.recovery.events("task")))


if __name__ == "__main__":
    unittest.main()
