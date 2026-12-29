"""Offline L1 admission, graph revision, and restart acceptance tests."""

from copy import deepcopy
from contextlib import closing
from tempfile import TemporaryDirectory
import unittest

from data_factory.common.storage import Store
from data_factory.l1_decomposer import (
    DecompositionConflict,
    DecompositionRejected,
    L1Decomposer,
)
from data_factory.node_graph import Atomicity, Node, NodeEvidence, Obligation, Scope
from data_factory.node_queue import NodeQueue
from data_factory.node_rounds import RoundBudget


CONSTRAINT = "Process only the authorized sample"
COMPOSITE = Atomicity(True, False, True, True, "Identify bounded local operations")


def child(node_id, goal, *, inputs=(), dependencies=(), atomic=True):
    check = f"check-{node_id}"
    return {
        "node_id": node_id, "goal": goal,
        "scope": {"reads": ["source"], "writes": []},
        "constraints": [CONSTRAINT], "inputs": list(inputs),
        "outputs": [{"name": "value", "kind": "sample"}],
        "dependencies": list(dependencies), "acceptance": [{
            "check_id": check, "method": "Verify the fixture output against the expected sample",
            "input_ports": [port["name"] for port in inputs],
        }],
        "obligations": [{"obligation_id": "local", "requirement": goal, "checks": [check]}],
        "atomicity": {
            "local_responsibility": f"{node_id} owns the declared operation",
            "bounded_context": "One bounded sample" if atomic else None,
            "separable_contract": "Produces a typed sample",
            "independently_verifiable": f"Run {check} against a fixture",
        },
    }


def dependency(producer, consumer, *, obligation="root-duty"):
    return {
        "producer_id": producer, "output_port": "value", "input_port": "incoming",
        "obligation_id": obligation, "acceptance_check": f"check-{consumer}",
        "purpose": "Use the verified sample as the operand of the local operation",
    }


def consumer(node_id, producer):
    return child(node_id, f"Process the sample delivered to {node_id}",
                 inputs=[{"name": "incoming", "kind": "sample"}],
                 dependencies=[dependency(producer, node_id)])


def proposal(*children, obligation="root-duty", mode="AND"):
    return {"children": list(children), "assignments": [
        {"obligation_id": obligation, "mode": mode,
         "children": [item["node_id"] for item in children]},
    ]}


def root(*obligations):
    return Node("root", "Produce the checked sample collection", Scope(("source",)),
                ("root-check",), COMPOSITE, constraints=(CONSTRAINT,),
                obligations=obligations or (
                    Obligation("root-duty", "Produce a complete collection", checks=("root-check",)),
                ))


class L1DecomposerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.store = Store(self.directory)
        self.l1 = L1Decomposer(self.store, run_id="run")
        self.l1.graphs.create("task", (root(),))

    def submit(self, value, *, invocation="split", node="root", revision=1,
               feedback=None, l1=None, task="task"):
        return (l1 or self.l1).submit(
            task_id=task, node_id=node, expected_revision=revision,
            invocation_id=invocation, candidate_id=f"candidate-{invocation}",
            proposal=value, feedback_ref=feedback,
        )

    def reject(self, value, reason, *, invocation, **options):
        with self.assertRaisesRegex(DecompositionRejected, reason):
            self.submit(value, invocation=invocation, **options)
        event = (options.get("l1") or self.l1).get(invocation)
        self.assertEqual(event["status"], "REJECTED")
        self.assertRegex(event["reason"], reason)
        self.assertNotIn("proposal", event)
        self.assertIsNone(self.l1.rounds.get_by_invocation(invocation))

    def test_lost_obligation_fake_node_and_missing_acceptance_are_rejected(self):
        left = child("left", "Collect the sample")
        base = proposal(left)
        missing = {**base, "assignments": []}
        self.reject(missing, "every original parent obligation", invocation="lost")
        self.reject(proposal({**left, "outputs": []}), "output port contract", invocation="fake")
        self.reject(proposal({**left, "acceptance": []}), "independent acceptance",
                    invocation="unchecked")
        self.reject(proposal({**left, "constraints": []}), "inherit constraints",
                    invocation="constraint")
        unowned = {**base, "children": [left, child("other", "Count samples")]}
        self.reject(unowned, "every child must own", invocation="unowned")
        self.reject(proposal({**left, "goal": root().contract}), "distinct local goal",
                    invocation="mirror")
        self.assertEqual(self.l1.graphs.load("task").revision, 1)

    def test_edges_require_consumer_contract_and_use_in_acceptance(self):
        producer = child("scan", "Read one sample")
        reader = consumer("read", "scan")
        for field, value, reason in (
            ("purpose", "", "purpose must be"),
            ("obligation_id", "unowned", "owned obligation"),
            ("acceptance_check", "unrelated-check", "acceptance check"),
            ("output_port", "missing", "dependency ports"),
        ):
            with self.subTest(field=field):
                invalid = deepcopy(reader)
                invalid["dependencies"][0][field] = value
                self.reject(proposal(producer, invalid), reason, invocation=field)
        self.reject(proposal(producer, {**reader, "dependencies": []}), "unbound child input",
                    invocation="unbound")
        unused_input = deepcopy(reader)
        unused_input["acceptance"][0]["input_ports"] = []
        self.reject(proposal(producer, unused_input), "exercised by its acceptance check",
                    invocation="unused-input")
        self.reject(proposal(consumer("scan", "read"), reader), "dependency cycle",
                    invocation="cycle")
        self.submit(proposal(producer, reader))
        graph = self.l1.graphs.load("task")
        self.assertEqual(graph.status("read"), "BLOCKED")
        self.assertEqual(graph.status("scan"), "READY")

    def test_final_code_and_whole_task_spec_fields_are_rejected(self):
        left = child("left", "Collect the sample")
        for field in ("final_code", "final_spec"):
            with self.subTest(field=field):
                self.reject({**proposal(left), field: "forbidden"}, "unsupported fields",
                            invocation=field)
                self.reject(proposal({**left, field: "forbidden"}), "unsupported fields",
                            invocation=f"nested-{field}")
        self.assertEqual(self.l1.graphs.load("task").revision, 1)

    def test_recursive_split_records_distinct_l1_rounds_and_intent(self):
        section = child("section", "Normalize the sample", atomic=False)
        first = self.submit(proposal(section, consumer("deliver", "section")))
        self.assertEqual(first["decomposition_intents"], [
            {"role": "L1", "node_id": "section", "revision": 2, "node_version": 2},
        ])
        leaf = child("leaf", "Validate a single sample field")
        second = self.submit(proposal(leaf, obligation="local"), node="section",
                             revision=2, invocation="recursive")
        graph = self.l1.graphs.load("task")
        self.assertEqual(graph.revision, 3)
        self.assertEqual(graph.children_of("root"), ("section", "deliver"))
        self.assertEqual(graph.children_of("section"), ("leaf",))
        self.assertEqual(second["decomposition_intents"], [])
        self.assertEqual(graph.status("deliver"), "STALE")
        self.assertEqual(graph.status("leaf"), "READY")
        self.assertEqual(graph.evidence_for("leaf"), None)
        for item in (first, second):
            work = self.l1.rounds.get(item["work_item_id"])
            self.assertEqual(work["role"], "L1")
            self.assertEqual(work["graph_revision"], item["output_revision"])
            self.assertEqual(work["input_refs"], (item["artifact_ref"] + "/input",))
            self.assertEqual(work["output_refs"], (item["artifact_ref"] + "/output",))
            self.assertEqual(work["validator_refs"], (item["artifact_ref"] + "/validator",))
            self.assertFalse(work["training_eligible"])
            self.assertFalse(item["production_enabled"])

    def test_revision_requires_bound_feedback_and_stales_only_affected_successors(self):
        tree = proposal(child("scan", "Read the sample"), consumer("convert", "scan"),
                        consumer("deliver", "convert"), child("side", "Count source records"))
        first = self.submit(tree)
        graph = self.l1.graphs.load("task")
        for node in graph.nodes[1:]:
            self.l1.graphs.record_evidence("task", NodeEvidence(
                "task", node.node_id, 2, (("value", f"sample:{node.node_id}"),),
                ((f"check-{node.node_id}", f"verified:{node.node_id}"),),
            ))
        historical = self.l1.graphs.load("task")
        revised = deepcopy(tree)
        revised["children"][0]["scope"]["reads"] = []
        self.reject(revised, "requires recorded feedback", invocation="no-feedback", revision=2)
        self.l1.record_feedback(task_id="task", node_id="scan", expected_revision=2,
                                ref="wrong-node", summary="Review the read scope")
        self.reject(revised, "feedback must bind", invocation="wrong-binding",
                    revision=2, feedback="wrong-node")
        ref = "question:scope"
        self.l1.record_feedback(task_id="task", node_id="root", expected_revision=2,
                                ref=ref, summary="Scan should consume the supplied sample only")
        result = self.submit(revised, revision=2, invocation="revise", feedback=ref)
        updated = self.l1.graphs.load("task")
        for node_id in ("root", "scan", "convert", "deliver"):
            self.assertEqual(updated.status(node_id), "STALE")
            self.assertIsNone(updated.evidence_for(node_id))
        self.assertFalse(updated.dependencies_ready("convert"))
        self.assertEqual(updated.status("side"), "VERIFIED")
        self.assertEqual(updated.node_version("side"), historical.node_version("side"))
        self.assertEqual(updated.evidence_for("side"), historical.evidence_for("side"))
        self.assertEqual(self.l1.graphs.load("task", revision=2), historical)
        self.assertEqual(updated.nodes[0].obligations, historical.nodes[0].obligations)
        self.assertEqual(self.l1.get("split"), first)
        work = self.l1.rounds.get(result["work_item_id"])
        self.assertEqual(work["round"], 2)
        self.assertEqual(work["change_ref"], ref)
        self.assertIn(ref, work["input_refs"])
        self.reject(tree, "feedback must bind", invocation="old-feedback",
                    revision=3, feedback=ref)
        self.l1.graphs.record_evidence("task", NodeEvidence(
            "task", "scan", 3, (("value", "sample:new"),), (("check-scan", "verified:new"),),
        ))
        current = self.l1.graphs.load("task")
        self.assertEqual(current.dependency_outputs("convert"), {"incoming": "sample:new"})
        self.assertEqual(current.status("convert"), "STALE")

    def test_and_or_modes_are_preserved(self):
        left, right = child("left", "Read from the index"), child("right", "Read by key")
        self.reject(proposal(left, right, mode="OR"), "preserve parent AND/OR",
                    invocation="and-to-or")
        alternatives = Obligation("root-duty", "Read by either method", ("left", "right"),
                                  "OR", ("root-check",))
        self.l1.graphs.create("alternative", (
            root(alternatives),
            *(Node(item["node_id"], item["goal"], Scope(("source",)),
                   (item["acceptance"][0]["check_id"],),
                   COMPOSITE, parent_id="root", constraints=(CONSTRAINT,),
                   obligations=(Obligation("local", item["goal"],
                                           checks=(item["acceptance"][0]["check_id"],)),))
              for item in (left, right)),
        ))
        self.l1.record_feedback(task_id="alternative", node_id="root", expected_revision=1,
                                ref="alternatives-review", summary="Declare checked read outputs")
        self.reject(proposal(left, right), "preserve parent AND/OR", invocation="or-to-and",
                    task="alternative", feedback="alternatives-review")
        self.submit(proposal(left, right, mode="OR"), task="alternative",
                    feedback="alternatives-review")
        graph = self.l1.graphs.load("alternative")
        self.assertEqual(graph.nodes[0].obligations, (alternatives,))
        self.assertEqual(graph.evidence_for("root"), None)

    def test_depth_and_node_counts_reject_with_durable_events(self):
        bounded = L1Decomposer(self.store, run_id="run", max_depth=1, max_children=1, max_nodes=2)
        first = child("first", "Read the sample fields", atomic=False)
        self.reject(proposal(first, child("other", "Count fields")), "maximum child count",
                    invocation="width", l1=bounded)
        self.submit(proposal(first), l1=bounded)
        leaf = proposal(child("leaf", "Parse the sample field"), obligation="local")
        self.reject(leaf, "maximum task node count", invocation="total",
                    node="first", revision=2, l1=bounded)
        depth_only = L1Decomposer(self.store, run_id="run", max_depth=1)
        self.reject(leaf, "maximum decomposition depth", invocation="depth",
                    node="first", revision=2, l1=depth_only)
        self.assertEqual(self.l1.graphs.load("task").revision, 2)

    def test_sqlite_reopen_replays_outcomes_without_graph_or_round_changes(self):
        queue = NodeQueue(self.store, run_id="run", graphs=self.l1.graphs)
        queue.sync("task")
        with closing(self.store.connect()) as db:
            schema_before = db.execute(
                "SELECT name, sql FROM sqlite_master WHERE name LIKE 'node_%' ORDER BY name",
            ).fetchall()
            queue_before = db.execute("SELECT * FROM node_queue_nodes").fetchall()
        left = child("left", "Read one sample")
        self.reject(proposal({**left, "acceptance": []}), "independent acceptance",
                    invocation="bad")
        accepted = self.submit(proposal(left))
        reopened = L1Decomposer(Store(self.directory), run_id="run")
        self.assertEqual(self.submit(proposal(left), l1=reopened), accepted)
        self.assertEqual(reopened.get("split"), accepted)
        self.assertEqual(reopened.graphs.load("task").revision, 2)
        self.assertEqual(len(reopened.rounds.rounds("task", "root")), 1)
        self.assertEqual(reopened.rounds.budget("task")["used_invocations"], 1)
        with self.assertRaises(DecompositionConflict):
            self.submit(proposal({**left, "goal": "Count records"}), l1=reopened)
        self.reject(proposal({**left, "acceptance": []}), "independent acceptance",
                    invocation="bad", l1=reopened)
        with closing(reopened.store.connect()) as db:
            self.assertEqual(db.execute(
                "SELECT name, sql FROM sqlite_master WHERE name LIKE 'node_%' ORDER BY name",
            ).fetchall(), schema_before)
            self.assertEqual(db.execute("SELECT * FROM node_queue_nodes").fetchall(), queue_before)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM l1_decomp_events").fetchone(), (2,))
        queue.sync("task")
        self.assertEqual(queue.get_node("task", "left")["status"], "READY")

    def test_round_budget_rejection_rolls_back_graph_and_round(self):
        limited = L1Decomposer(self.store, run_id="run",
                               round_budget=RoundBudget(
                                   max_invocations=1, max_tokens=100,
                                   max_node_rounds=3, max_no_progress_rounds=2,
                               ))
        section = child("section", "Normalize the sample", atomic=False)
        self.submit(proposal(section), l1=limited)
        before = limited.graphs.load("task")
        recursive = proposal(child("leaf", "Parse a sample field"), obligation="local")
        self.reject(recursive, "root_invocation_budget", invocation="over-budget",
                    l1=limited, node="section", revision=2)
        self.assertEqual(limited.graphs.load("task"), before)
        self.assertIsNone(limited.graphs.load("task", revision=3))
        self.assertEqual(len(limited.rounds.rounds("task")), 1)
