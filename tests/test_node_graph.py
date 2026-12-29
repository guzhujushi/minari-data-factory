"""Offline contract, dependency, revision, and SQLite tests for RD-01."""

import unittest
from contextlib import closing
from dataclasses import replace
from functools import cached_property
from tempfile import TemporaryDirectory

from data_factory.common.storage import Store
from data_factory.node_graph import (
    Atomicity,
    Dependency,
    Node,
    NodeEvidence,
    NodeGraph,
    NodeGraphStore,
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
        node_id, f"Contract for {node_id}", Scope(("source",), ("target",)), ("independent",),
        COMPOSITE if obligations else ATOMIC,
        parent_id=parent, constraints=("read one source",), obligations=obligations,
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


def evidence(node_id, *, revision=1, outputs=(), checks=(), choices=(), task_id="task"):
    return NodeEvidence(
        task_id, node_id, revision, tuple((port, f"artifact/{node_id}/{revision}") for port in outputs),
        tuple((check, f"check/{node_id}/{revision}/{check}") for check in ("independent", *checks)),
        choices,
    )


class NodeGraphTests(unittest.TestCase):
    def test_recursive_tree_and_dependency_readiness_are_independent(self):
        graph = NodeGraph("task", pipeline())
        self.assertEqual(graph.root_id, "root")
        self.assertEqual(graph.children_of("section"), ("leaf",))
        self.assertIn("section", graph.children_of("root"))
        self.assertEqual(graph.status("leaf"), "READY")
        self.assertEqual(graph.status("consumer"), "BLOCKED")
        with self.assertRaisesRegex(ValueError, "not ready"):
            graph.with_evidence(evidence("consumer", outputs=("value",)))
        graph = graph.with_evidence(evidence("leaf", outputs=("value",)))
        self.assertEqual(graph.dependency_outputs("consumer"), {"incoming": "artifact/leaf/1"})
        self.assertEqual(graph.status("consumer"), "READY")
        self.assertIsNone(graph.evidence_for("section"))
        self.assertEqual(graph.status("final"), "BLOCKED")

    def test_ports_checks_and_task_identity_are_required(self):
        graph = NodeGraph("task", pipeline())
        with self.assertRaisesRegex(ValueError, "output port"):
            graph.with_evidence(evidence("leaf"))
        with self.assertRaisesRegex(ValueError, "independent verification"):
            graph.with_evidence(replace(evidence("leaf", outputs=("value",)), passed_checks=()))
        with self.assertRaisesRegex(ValueError, "different task"):
            graph.with_evidence(evidence("leaf", task_id="other", outputs=("value",)))
        nodes = list(pipeline())
        for edge in (Dependency("other", "value", "incoming"),
                     Dependency("leaf", "missing", "incoming"),
                     Dependency("leaf", "value", "missing")):
            with self.subTest(edge=edge), self.assertRaises(ValueError):
                NodeGraph("task", (*nodes[:3], replace(nodes[3], dependencies=(edge,)), *nodes[4:]))
        nodes[3] = replace(nodes[3], inputs=(Port("incoming", "incompatible"),))
        with self.assertRaisesRegex(ValueError, "matching kinds"):
            NodeGraph("task", nodes)

    def test_rejects_dependency_cycle_and_tree_dependency_deadlock(self):
        nodes = list(pipeline())
        leaf = nodes[2]
        nodes[2] = replace(leaf, inputs=(INCOMING,),
                           dependencies=(Dependency("consumer", "value", "incoming"),))
        with self.assertRaisesRegex(ValueError, "dependency cycle"):
            NodeGraph("task", nodes)
        nodes[1] = replace(nodes[1], outputs=(VALUE,))
        nodes[2] = replace(leaf, inputs=(INCOMING,),
                           dependencies=(Dependency("section", "value", "incoming"),))
        with self.assertRaisesRegex(ValueError, "no-progress cycle"):
            NodeGraph("task", nodes)

    def test_tree_requires_parent_scope_constraints_and_assigned_children(self):
        root, section, leaf, *others = pipeline()
        bad_leaves = (
            replace(leaf, constraints=()),
            replace(leaf, scope=Scope((), ("outside",))),
            replace(leaf, parent_id="absent"),
        )
        for invalid in bad_leaves:
            with self.subTest(node=invalid), self.assertRaises(ValueError):
                NodeGraph("task", (root, section, invalid, *others))
        with self.assertRaisesRegex(ValueError, "atomic nodes cannot"):
            NodeGraph("task", (root, replace(section, atomicity=ATOMIC), leaf, *others))
        with self.assertRaisesRegex(ValueError, "independent verification conditions"):
            replace(leaf, verification_conditions=())
        graph = NodeGraph("task", (replace(leaf, parent_id=None, atomicity=COMPOSITE),))
        with self.assertRaisesRegex(ValueError, "needs decomposition"):
            graph.with_evidence(evidence("leaf", outputs=("value",)))

    def test_and_requires_all_child_results_and_combination_evidence(self):
        graph = NodeGraph("task", pipeline())
        section_result = evidence("section", checks=("compose",))
        with self.assertRaisesRegex(ValueError, "obligations"):
            graph.with_evidence(section_result)
        graph = graph.with_evidence(evidence("leaf", outputs=("value",)))
        self.assertFalse(graph.obligation_closed("section", "section"))
        self.assertTrue(graph.obligation_closed("section", "section", evidence=section_result))
        with self.assertRaisesRegex(ValueError, "obligations"):
            graph.with_evidence(evidence("section"))
        graph = graph.with_evidence(section_result)
        self.assertTrue(graph.obligation_closed("section", "section"))
        graph = graph.with_evidence(evidence("consumer", outputs=("value",)))
        graph = graph.with_evidence(evidence("final"))
        self.assertFalse(graph.obligation_closed("root", "all"))
        graph = graph.with_evidence(evidence("sibling"))
        self.assertTrue(graph.obligation_closed("root", "all"))
        self.assertEqual(graph.with_evidence(evidence("root")).status("root"), "VERIFIED")

    def test_or_requires_explicit_verified_choice_and_allows_progress(self):
        graph = NodeGraph("task", (
            node("root", outputs=(VALUE,), obligations=(
                group("alternative", "fast", "slow", mode="OR", checks=("compose",)),
            )),
            node("fast", "root"),
            node("slow", "root", inputs=(INCOMING,),
                 dependencies=(Dependency("root", "value", "incoming"),)),
        ))
        graph = graph.with_evidence(evidence("fast"))
        self.assertEqual(graph.status("slow"), "BLOCKED")
        with self.assertRaisesRegex(ValueError, "explicit selection"):
            graph.with_evidence(evidence("root", outputs=("value",), checks=("compose",)))
        with self.assertRaisesRegex(ValueError, "obligations"):
            graph.with_evidence(evidence("root", outputs=("value",), checks=("compose",),
                                         choices=(("alternative", "slow"),)))
        with self.assertRaisesRegex(ValueError, "obligations"):
            graph.with_evidence(evidence("root", outputs=("value",), choices=(("alternative", "fast"),)))
        result = evidence("root", outputs=("value",), checks=("compose",),
                          choices=(("alternative", "fast"),))
        graph = graph.with_evidence(result)
        self.assertTrue(graph.obligation_closed("root", "alternative"))
        self.assertIsNone(graph.evidence_for("slow"))
        self.assertEqual(graph.status("slow"), "READY")
        revised = graph.revise(graph.nodes, invalidate=("slow",))
        self.assertEqual(revised.status("root"), "VERIFIED")
        self.assertEqual(revised.status("slow"), "STALE")
        revised = graph.revise(graph.nodes, invalidate=("fast",))
        self.assertEqual(revised.status("root"), "STALE")
        self.assertFalse(revised.dependencies_ready("slow"))

    def test_revision_propagates_stale_and_requires_new_evidence(self):
        original = NodeGraph("task", pipeline())
        for node_id, options in (
            ("leaf", {"outputs": ("value",)}), ("section", {"checks": ("compose",)}),
            ("consumer", {"outputs": ("value",)}), ("final", {}), ("sibling", {}), ("root", {}),
        ):
            original = original.with_evidence(evidence(node_id, **options))
        nodes = list(pipeline())
        nodes[2] = replace(nodes[2], contract="Revised leaf contract")
        updated = original.revise(nodes)
        self.assertEqual(updated.revision, 2)
        for node_id in ("root", "section", "leaf", "consumer", "final"):
            with self.subTest(node=node_id):
                self.assertEqual(updated.status(node_id), "STALE")
                self.assertEqual(updated.node_version(node_id), 2)
                self.assertIsNone(updated.evidence_for(node_id))
                self.assertEqual(original.status(node_id), "VERIFIED")
        self.assertEqual(updated.node_version("sibling"), 1)
        self.assertEqual(updated.evidence_for("sibling"), evidence("sibling"))
        self.assertFalse(updated.dependencies_ready("consumer"))
        with self.assertRaisesRegex(ValueError, "different graph revision"):
            updated.with_evidence(evidence("leaf", outputs=("value",)))
        updated = updated.with_evidence(evidence("leaf", revision=2, outputs=("value",)))
        self.assertEqual(updated.status("leaf"), "VERIFIED")
        self.assertEqual(updated.status("consumer"), "STALE")
        self.assertEqual(updated.dependency_outputs("consumer"), {"incoming": "artifact/leaf/2"})

    def test_rewiring_removal_and_explicit_invalidation(self):
        root, section, leaf, consumer, final, sibling = pipeline()
        original = NodeGraph("task", (root, section, leaf, consumer, final, sibling))
        new_root = replace(root, obligations=(group("all", "consumer", "final", "sibling", "new"),))
        producer = node("new", "root", outputs=(VALUE,))
        consumer = replace(consumer, dependencies=(Dependency("new", "value", "incoming"),))
        updated = original.revise((new_root, consumer, final, sibling, producer))
        self.assertEqual(updated.status("new"), "READY")
        self.assertEqual(updated.status("sibling"), "READY")
        self.assertEqual(updated.status("consumer"), "STALE")
        self.assertEqual(updated.status("final"), "STALE")
        self.assertEqual(original.children_of("section"), ("leaf",))
        with self.assertRaises(KeyError):
            updated.status("leaf")
        rechecked = updated.revise(updated.nodes, invalidate=("sibling",))
        self.assertEqual(rechecked.status("sibling"), "STALE")
        self.assertEqual(rechecked.status("new"), "READY")


class NodeGraphStoreTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.store = Store(self.directory)

    @cached_property
    def graphs(self):
        return NodeGraphStore(self.store, run_id="run")

    def test_round_trip_keeps_revision_history_and_effective_node_versions(self):
        created = self.graphs.create("task", pipeline())
        self.assertEqual(self.graphs.load("task"), created)
        leaf = evidence("leaf", outputs=("value",))
        self.graphs.record_evidence("task", leaf)
        original = self.graphs.record_evidence("task", evidence("sibling"))
        self.assertEqual(self.graphs.record_evidence("task", leaf), original)
        with self.assertRaisesRegex(ValueError, "already has evidence"):
            self.graphs.record_evidence("task", replace(leaf, outputs=(("value", "other"),)))
        self.graphs.revise("task", pipeline(), expected_revision=1, invalidate=("leaf",))
        reopened = NodeGraphStore(Store(self.directory), run_id="run")
        self.assertEqual(reopened.load("task", revision=1), original)
        self.assertEqual(reopened.load("task").status("leaf"), "STALE")
        self.assertEqual(reopened.load("task").status("sibling"), "VERIFIED")
        with self.assertRaisesRegex(ValueError, "revision has advanced"):
            reopened.record_evidence("task", leaf)
        with self.assertRaisesRegex(ValueError, "revision has advanced"):
            reopened.revise("task", pipeline(), expected_revision=1)
        renewed = evidence("leaf", revision=2, outputs=("value",))
        current = reopened.record_evidence("task", renewed)
        self.assertEqual(reopened.load("task"), current)
        self.assertEqual(reopened.load("task", revision=1).evidence_for("leaf"), leaf)
        self.assertEqual(reopened.load("task").evidence_for("leaf"), renewed)
        self.assertFalse(current.training_eligible)
        self.assertFalse(current.production_enabled)

    def test_evidence_arriving_after_unrelated_revision_stays_out_of_history(self):
        self.graphs.create("task", pipeline())
        self.graphs.revise("task", pipeline(), expected_revision=1, invalidate=("leaf",))
        self.graphs.record_evidence("task", evidence("sibling", revision=2))
        historical = self.graphs.load("task", revision=1)
        self.assertIsNone(historical.evidence_for("sibling"))
        self.assertEqual(historical.status("sibling"), "READY")
        current = self.graphs.load("task")
        self.assertEqual(current.status("sibling"), "VERIFIED")
        self.assertEqual(current.node_version("sibling"), 1)
        isolated = NodeGraphStore(self.store, run_id="other")
        self.assertIsNone(isolated.load("task"))
        isolated.create("task", pipeline())
        self.assertIsNone(isolated.load("task").evidence_for("sibling"))

    def test_rejected_revision_leaves_current_revision_and_evidence_intact(self):
        self.graphs.create("task", pipeline())
        before = self.graphs.record_evidence("task", evidence("leaf", outputs=("value",)))
        with self.assertRaises(ValueError):
            self.graphs.revise("task", pipeline()[:-1], expected_revision=1)
        self.assertEqual(self.graphs.load("task"), before)
        self.assertIsNone(self.graphs.load("task", revision=2))

    def test_existing_role_work_schema_and_row_are_preserved(self):
        queue = RoleQueue(self.store, run_id="legacy", max_claims=1)
        for key in ("source", "license", "contamination"):
            self.store.append("raw", key, {"training_eligible": False})
        self.store.append("raw", "review", {
            "source_ref": "source", "decision": "ACCEPTED", "scope": "role_task",
            "license_ref": "license", "contamination_ref": "contamination",
            "training_eligible": False,
        })
        before = queue.enqueue(
            work_item_id="job", task_id="task", role="L1", node_id="job",
            invocation_id="invoke", candidate_id="candidate", revision="legacy",
            source_evidence={"source_ref": "source", "review_ref": "review", "authority": "reviewed"},
        )
        with closing(self.store.connect()) as db:
            schema = db.execute("SELECT sql FROM sqlite_master WHERE name='role_work'").fetchone()
        graphs = NodeGraphStore(self.store, run_id="legacy")
        graphs.create("task", pipeline())
        graphs.revise("task", pipeline(), expected_revision=1, invalidate=("leaf",))
        self.assertEqual(queue.get("job"), before)
        with closing(self.store.connect()) as db:
            self.assertEqual(
                db.execute("SELECT sql FROM sqlite_master WHERE name='role_work'").fetchone(),
                schema,
            )
            self.assertEqual(db.execute("SELECT COUNT(*) FROM role_work").fetchone(), (1,))
