"""Directed SQLite and state-machine tests for RD-02 node queue."""

import unittest
from contextlib import closing
from dataclasses import replace
from tempfile import TemporaryDirectory

from data_factory.common.storage import Store
from data_factory.node_graph import (
    Atomicity,
    Dependency,
    Node,
    NodeEvidence,
    NodeGraphStore,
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


def group(name, *children, mode="AND", checks=()):
    return Obligation(name, f"Complete {name}", children, mode, checks)


def pipeline():
    return (
        node("root", obligations=(group("all", "section", "consumer", "final", "sibling"),)),
        node("section", "root", obligations=(group("section", "leaf", checks=("compose",)),)),
        node("leaf", "section", outputs=(VALUE,)),
        node("consumer", "root", inputs=(INCOMING,), outputs=(VALUE,),
             dependencies=(Dependency("leaf", "value", "incoming"),)),
        node("final", "root", inputs=(INCOMING,),
             dependencies=(Dependency("consumer", "value", "incoming"),)),
        node("sibling", "root"),
    )


def and_graph():
    return (
        node("root", obligations=(group("all", "a", "b", checks=("compose",)),)),
        node("a", "root"),
        node("b", "root"),
    )


def or_graph():
    return (
        node("root", obligations=(
            Obligation("pick", "Pick one verified alternative", ("fast", "slow"),
                       "OR", ("compose",)),
        )),
        node("fast", "root"),
        node("slow", "root"),
    )


def evidence(node_id, *, revision=1, outputs=(), checks=(), choices=(), task_id="task"):
    return NodeEvidence(
        task_id, node_id, revision,
        tuple((port, f"artifact/{node_id}/{revision}") for port in outputs),
        tuple((check, f"check/{node_id}/{revision}/{check}")
              for check in ("independent", *checks)),
        tuple(choices),
    )


class NodeQueueTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.store = Store(self.directory)

    def test_dependency_wait_then_ready_and_duplicate_claim_rejected(self):
        queue = NodeQueue(self.store, run_id="run")
        queue.create_graph("task", pipeline())
        consumer = queue.get_node("task", "consumer")
        self.assertEqual(consumer["status"], "WAITING")
        self.assertEqual(consumer["reason"], "DEPENDENCIES")
        self.assertEqual(queue.get_node("task", "leaf")["status"], "READY")
        with self.assertRaisesRegex(ValueError, "dependencies are not ready"):
            queue.claim(worker="w0", task_id="task", node_id="consumer")
        self.assertEqual(queue.work_items("task", "consumer"), [])

        work = queue.claim(worker="w1", task_id="task", node_id="leaf")
        self.assertEqual(work["status"], "CLAIMED")
        self.assertEqual(work["attempt"], 1)
        with self.assertRaisesRegex(ValueError, "already claimed"):
            queue.claim(worker="w2", task_id="task", node_id="leaf")
        done = queue.complete(
            work["work_item_id"], evidence=evidence("leaf", outputs=("value",)),
        )
        self.assertEqual(done["status"], "DONE")
        self.assertEqual(queue.get_node("task", "leaf")["status"], "VERIFIED")
        self.assertEqual(queue.get_node("task", "leaf")["graph_status"], "VERIFIED")
        self.assertEqual(queue.get_node("task", "consumer")["status"], "READY")
        consumer_work = queue.claim(worker="w3", task_id="task", node_id="consumer")
        self.assertEqual(consumer_work["node_id"], "consumer")
        self.assertEqual(consumer_work["attempt"], 1)

    def test_stale_revision_requeues_affected_and_preserves_unrelated_claim(self):
        queue = NodeQueue(self.store, run_id="run", max_claims=3)
        queue.create_graph("task", pipeline())
        leaf_work = queue.claim(worker="w1", task_id="task", node_id="leaf")
        queue.complete(
            leaf_work["work_item_id"], evidence=evidence("leaf", outputs=("value",)),
        )
        consumer_work = queue.claim(worker="w2", task_id="task", node_id="consumer")
        queue.complete(
            consumer_work["work_item_id"],
            evidence=evidence("consumer", outputs=("value",)),
        )
        self.assertEqual(queue.get_node("task", "consumer")["status"], "VERIFIED")
        sibling_work = queue.claim(worker="w3", task_id="task", node_id="sibling")
        sibling_before = queue.get_node("task", "sibling")
        self.assertEqual(sibling_before["status"], "CLAIMED")
        events_before = len(queue.events("task"))

        nodes = list(pipeline())
        nodes[2] = replace(nodes[2], contract="Revised leaf contract")
        queue.revise_graph("task", nodes, expected_revision=1)
        new_events = queue.events("task")[events_before:]

        self.assertEqual(queue.get_node("task", "leaf")["status"], "READY")
        self.assertEqual(queue.get_node("task", "leaf")["reason"], "STALE_REQUEUE")
        self.assertEqual(queue.get_node("task", "leaf")["graph_status"], "STALE")
        self.assertEqual(queue.get_node("task", "consumer")["status"], "WAITING")
        self.assertEqual(queue.get_node("task", "consumer")["reason"], "DEPENDENCIES")
        self.assertEqual(queue.get_node("task", "consumer")["node_version"], 2)
        self.assertEqual(queue.get_node("task", "root")["status"], "WAITING")
        self.assertEqual(queue.get_node("task", "root")["reason"], "OBLIGATIONS")
        self.assertEqual(queue.get_node("task", "sibling"), sibling_before)
        self.assertNotIn("sibling", {event["node_id"] for event in new_events})
        self.assertEqual(
            {event["node_id"] for event in new_events},
            {"leaf", "section", "consumer", "final", "root"},
        )
        with self.assertRaisesRegex(ValueError, "dependencies are not ready"):
            queue.claim(worker="w4", task_id="task", node_id="consumer")

        renewed_leaf = queue.claim(worker="w5", task_id="task", node_id="leaf")
        queue.complete(
            renewed_leaf["work_item_id"],
            evidence=evidence("leaf", revision=2, outputs=("value",)),
        )
        self.assertEqual(queue.get_node("task", "consumer")["status"], "READY")
        self.assertEqual(queue.get_node("task", "consumer")["graph_status"], "STALE")
        self.assertEqual(queue.get_node("task", "sibling"), sibling_before)
        self.assertEqual(
            queue.get(sibling_work["work_item_id"])["status"], "CLAIMED",
        )

    def test_external_graph_revision_is_detected_by_sync(self):
        queue = NodeQueue(self.store, run_id="run")
        queue.graphs.create("task", pipeline())
        self.assertEqual(queue.get_node("task", "leaf"), None)
        first_events = queue.sync("task")
        self.assertTrue(first_events)
        leaf_before = queue.get_node("task", "leaf")
        self.assertEqual(leaf_before["status"], "READY")
        self.assertEqual(queue.get_node("task", "sibling")["status"], "READY")
        queue.graphs.revise("task", pipeline(), expected_revision=1,
                            invalidate=("sibling",))
        new_events = queue.sync("task")
        self.assertEqual(queue.get_node("task", "leaf"), leaf_before)
        self.assertEqual(queue.get_node("task", "sibling")["status"], "READY")
        self.assertEqual(queue.get_node("task", "sibling")["reason"], "STALE_REQUEUE")
        self.assertEqual(queue.get_node("task", "sibling")["graph_status"], "STALE")
        self.assertIn("sibling", {event["node_id"] for event in new_events})
        self.assertNotIn("leaf", {event["node_id"] for event in new_events})

    def test_and_parent_waits_until_every_child_is_verified(self):
        queue = NodeQueue(self.store, run_id="run")
        queue.create_graph("task", and_graph())
        root = queue.get_node("task", "root")
        self.assertEqual(root["status"], "WAITING")
        self.assertEqual(root["reason"], "OBLIGATIONS")
        with self.assertRaisesRegex(ValueError, "parent obligations are not closed"):
            queue.claim(worker="w0", task_id="task", node_id="root")
        first = queue.claim(worker="w1", task_id="task")
        self.assertIn(first["node_id"], {"a", "b"})
        queue.complete(
            first["work_item_id"],
            evidence=evidence(first["node_id"]),
        )
        self.assertEqual(queue.get_node("task", "root")["status"], "WAITING")
        with self.assertRaisesRegex(ValueError, "parent obligations are not closed"):
            queue.claim(worker="w2", task_id="task", node_id="root")
        second = queue.claim(worker="w3", task_id="task")
        self.assertIn(second["node_id"], {"a", "b"})
        self.assertNotEqual(second["node_id"], first["node_id"])
        queue.complete(
            second["work_item_id"],
            evidence=evidence(second["node_id"]),
        )
        root = queue.get_node("task", "root")
        self.assertEqual(root["status"], "READY")
        self.assertEqual(root["reason"], "OBLIGATIONS_READY")
        root_work = queue.claim(worker="w4", task_id="task", node_id="root")
        self.assertEqual(root_work["status"], "CLAIMED")
        queue.complete(
            root_work["work_item_id"], evidence=evidence("root", checks=("compose",)),
        )
        self.assertEqual(queue.get_node("task", "root")["status"], "VERIFIED")

    def test_or_parent_waits_for_alternative_and_explicit_choice(self):
        queue = NodeQueue(self.store, run_id="run")
        queue.create_graph("task", or_graph())
        root = queue.get_node("task", "root")
        self.assertEqual(root["status"], "WAITING")
        self.assertEqual(root["reason"], "OBLIGATIONS")
        with self.assertRaisesRegex(ValueError, "parent obligations are not closed"):
            queue.claim(worker="w0", task_id="task", node_id="root")
        fast_work = queue.claim(worker="w1", task_id="task", node_id="fast")
        queue.complete(fast_work["work_item_id"], evidence=evidence("fast"))
        root = queue.get_node("task", "root")
        self.assertEqual(root["status"], "READY")
        self.assertEqual(queue.get_node("task", "slow")["status"], "READY")
        root_work = queue.claim(worker="w2", task_id="task", node_id="root")
        with self.assertRaisesRegex(ValueError, "explicit selection"):
            queue.complete(
                root_work["work_item_id"], evidence=evidence("root", checks=("compose",)),
            )
        self.assertEqual(
            queue.get(root_work["work_item_id"])["status"], "CLAIMED",
        )
        self.assertIsNone(queue.graphs.load("task").evidence_for("root"))
        queue.complete(
            root_work["work_item_id"],
            evidence=evidence(
                "root", checks=("compose",), choices=(("pick", "fast"),),
            ),
        )
        self.assertEqual(queue.get_node("task", "root")["status"], "VERIFIED")
        self.assertEqual(queue.get_node("task", "slow")["status"], "READY")
        self.assertIsNone(queue.graphs.load("task").evidence_for("slow"))

    def test_failure_requires_explicit_retry_or_terminal(self):
        queue = NodeQueue(self.store, run_id="run", max_claims=3)
        queue.create_graph("task", (node("solo"),))
        work = queue.claim(worker="w1", task_id="task", node_id="solo")
        with self.assertRaises(TypeError):
            queue.fail(work["work_item_id"], error="boom")
        failed = queue.fail(work["work_item_id"], error="boom", retryable=True)
        self.assertEqual(failed["status"], "FAILED_RETRYABLE")
        self.assertEqual(queue.get_node("task", "solo")["status"], "FAILED_RETRYABLE")
        with self.assertRaisesRegex(ValueError, "not dispatchable"):
            queue.claim(worker="w2", task_id="task", node_id="solo")
        retried = queue.retry(work["work_item_id"])
        self.assertEqual(retried["status"], "READY")
        self.assertEqual(retried["reason"], "RETRY_READY")
        self.assertEqual(queue.get(work["work_item_id"])["status"], "FAILED_RETRYABLE")
        work2 = queue.claim(worker="w3", task_id="task", node_id="solo")
        self.assertEqual(work2["attempt"], 2)
        terminal = queue.fail(
            work2["work_item_id"], error=ValueError("bad"), retryable=False,
        )
        self.assertEqual(terminal["status"], "FAILED_TERMINAL")
        self.assertIn("ValueError: bad", terminal["error"])
        with self.assertRaisesRegex(ValueError, "terminal failure cannot be retried"):
            queue.retry(work2["work_item_id"])
        with self.assertRaisesRegex(ValueError, "not dispatchable"):
            queue.claim(worker="w4", task_id="task", node_id="solo")
        queue.create_graph("task2", (node("solo"),))
        work3 = queue.claim(worker="w5", task_id="task2", node_id="solo")
        queue.fail(work3["work_item_id"], error="retry later", retryable=True)
        finalized = queue.finalize_failure(work3["work_item_id"], error="stop now")
        self.assertEqual(finalized["status"], "FAILED_TERMINAL")
        self.assertEqual(queue.get_node("task2", "solo")["status"], "FAILED_TERMINAL")

    def test_interrupt_settles_claimed_work_as_interrupted_terminal(self):
        queue = NodeQueue(self.store, run_id="run")
        queue.create_graph("task", (node("solo"),))
        work = queue.claim(worker="w1", task_id="task", node_id="solo")
        interrupted = queue.interrupt(
            work["work_item_id"], error="dispatch interrupted before settlement",
        )
        self.assertEqual(interrupted["status"], "INTERRUPTED")
        self.assertIn("dispatch interrupted", interrupted["error"])
        item = queue.get(work["work_item_id"])
        self.assertEqual(item["status"], "INTERRUPTED")
        self.assertEqual(queue.get_node("task", "solo")["status"], "FAILED_TERMINAL")
        self.assertEqual(queue.get_node("task", "solo")["reason"], "INTERRUPTED")
        self.assertTrue(any(event["event"] == "INTERRUPTED"
                            for event in queue.events("task")))
        with self.assertRaisesRegex(ValueError, "claimed work"):
            queue.interrupt(work["work_item_id"], error="second interruption")
        with self.assertRaisesRegex(ValueError, "not dispatchable"):
            queue.claim(worker="w2", task_id="task", node_id="solo")

    def test_done_is_not_verified_until_evidence_is_recorded(self):
        queue = NodeQueue(self.store, run_id="run")
        queue.create_graph("task", pipeline())
        work = queue.claim(worker="w1", task_id="task", node_id="leaf")
        done = queue.complete(work["work_item_id"], result_ref="artifact/leaf")
        self.assertEqual(done["status"], "DONE")
        leaf = queue.get_node("task", "leaf")
        self.assertEqual(leaf["status"], "DONE")
        self.assertEqual(leaf["reason"], "WORK_DONE")
        self.assertIsNone(queue.graphs.load("task").evidence_for("leaf"))
        self.assertEqual(queue.get_node("task", "consumer")["status"], "WAITING")
        with self.assertRaisesRegex(ValueError, "completion requires claimed work"):
            queue.complete(work["work_item_id"])
        with self.assertRaisesRegex(ValueError, "not dispatchable"):
            queue.claim(worker="w2", task_id="task", node_id="leaf")
        queue.record_evidence("task", evidence("leaf", outputs=("value",)))
        leaf = queue.get_node("task", "leaf")
        self.assertEqual(leaf["status"], "VERIFIED")
        self.assertEqual(queue.get_node("task", "consumer")["status"], "READY")
        self.assertFalse(leaf["training_eligible"])
        self.assertFalse(leaf["production_enabled"])

    def test_sqlite_reopen_preserves_state_and_existing_tables(self):
        role_queue = RoleQueue(self.store, run_id="run", max_claims=1)
        for key in ("source", "license", "contamination"):
            self.store.append("raw", key, {"training_eligible": False})
        self.store.append("raw", "review", {
            "source_ref": "source", "decision": "ACCEPTED", "scope": "role_task",
            "license_ref": "license", "contamination_ref": "contamination",
            "training_eligible": False,
        })
        role_before = role_queue.enqueue(
            work_item_id="job", task_id="task", role="L1", node_id="job",
            invocation_id="invoke", candidate_id="candidate", revision="legacy",
            source_evidence={"source_ref": "source", "review_ref": "review",
                             "authority": "reviewed"},
        )
        graphs = NodeGraphStore(self.store, run_id="run")
        names = ("role_work", "node_graph_revisions", "node_graph_evidence")
        with closing(self.store.connect()) as db:
            schemas_before = {
                name: db.execute(
                    "SELECT sql FROM sqlite_master WHERE name=?", (name,),
                ).fetchone()
                for name in names
            }
        queue = NodeQueue(self.store, run_id="run")
        queue.create_graph("task", pipeline())
        work = queue.claim(worker="w1", task_id="task", node_id="leaf")
        with closing(self.store.connect()) as db:
            queue_tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name LIKE 'node_queue_%'",
                )
            }
        self.assertTrue(
            {"node_queue_nodes", "node_queue_work", "node_queue_events"}
            .issubset(queue_tables)
        )
        reopened = NodeQueue(Store(self.directory), run_id="run")
        leaf = reopened.get_node("task", "leaf")
        self.assertEqual(leaf["status"], "CLAIMED")
        self.assertEqual(leaf["active_work_item_id"], work["work_item_id"])
        self.assertEqual(reopened.get(work["work_item_id"])["status"], "CLAIMED")
        with self.assertRaisesRegex(ValueError, "already claimed"):
            reopened.claim(worker="w2", task_id="task", node_id="leaf")
        with closing(self.store.connect()) as db:
            schemas_after = {
                name: db.execute(
                    "SELECT sql FROM sqlite_master WHERE name=?", (name,),
                ).fetchone()
                for name in names
            }
            role_count = db.execute("SELECT COUNT(*) FROM role_work").fetchone()
        self.assertEqual(schemas_after, schemas_before)
        self.assertEqual(role_count, (1,))
        self.assertEqual(role_queue.get("job"), role_before)
        self.assertEqual(graphs.load("task").revision, 1)
