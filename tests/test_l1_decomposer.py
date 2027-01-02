"""Offline L1 admission, graph revision, and restart acceptance tests."""

from copy import deepcopy
from contextlib import closing
from tempfile import TemporaryDirectory
import unittest

from data_factory.common.schema import digest
from data_factory.common.storage import Store
from data_factory.l1_decomposer import (
    DecompositionConflict,
    DecompositionRejected,
    L1Decomposer,
)
from data_factory.l2_reasoner import L2Reasoner
from data_factory.node_graph import Atomicity, Node, NodeEvidence, Obligation, Port, Scope
from data_factory.node_queue import NodeQueue
from data_factory.node_rounds import RoundBudget
from data_factory.role_schema import decomposition_proposal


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
        engine = options.get("l1") or self.l1
        event = engine.get(invocation)
        self.assertEqual(event["status"], "REJECTED")
        self.assertRegex(event["reason"], reason)
        self.assertEqual(event["task_id"], options.get("task", "task"))
        self.assertEqual(event["node_id"], options.get("node", "root"))
        self.assertEqual(event["invocation_id"], invocation)
        self.assertEqual(event["candidate_id"], f"candidate-{invocation}")
        self.assertEqual(event["input_revision"], options.get("revision", 1))
        self.assertFalse(event["training_eligible"])
        self.assertFalse(event["production_enabled"])
        self.assertIsNone(engine.rounds.get_by_invocation(invocation))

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
        mirror_root = Node(
            "root", root().contract, Scope(("source",)), ("root-check",), COMPOSITE,
            constraints=(CONSTRAINT,), outputs=(Port("value", "sample"),),
            obligations=(Obligation("root-duty", "Produce a complete collection",
                                    checks=("root-check",)),),
        )
        self.l1.graphs.create("mirror-task", (mirror_root,))
        self.reject(proposal({**left, "goal": root().contract}), "distinct local goal",
                    invocation="mirror", task="mirror-task")
        self.assertEqual(self.l1.graphs.load("task").revision, 1)
        self.assertEqual(self.l1.graphs.load("mirror-task").revision, 1)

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
        wrong_kind = deepcopy(reader)
        wrong_kind["inputs"][0]["kind"] = "different"
        self.reject(proposal(producer, wrong_kind), "dependency ports",
                    invocation="wrong-kind")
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
            self.assertEqual(work["input_refs"], (item["input_artifact_ref"],))
            self.assertEqual(work["output_refs"], (item["artifact_ref"],))
            self.assertEqual(work["validator_refs"], (item["validator_artifact_ref"],))
            for ref in (work["input_refs"][0], work["output_refs"][0],
                        work["validator_refs"][0]):
                artifact = self.store.read(ref)
                self.assertEqual(artifact["schema_version"], "minari.l1/1")
                self.assertEqual(artifact["binding"]["invocation_id"], work["invocation_id"])
                self.assertFalse(artifact["training_eligible"])
                self.assertFalse(artifact["production_enabled"])
            output = self.store.read(item["artifact_ref"])["payload"]
            self.assertEqual(output["output_revision"], item["output_revision"])
            self.assertEqual(output["graph_diff"]["after_revision"], item["output_revision"])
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
        # A3: decomposition_change disables round feedback_ref; the external
        # feedback cause stays in change_ref and the normalized input artifact.
        self.assertIsNone(work["feedback_ref"])
        self.assertEqual(self.store.read(work["input_refs"][0])["payload"]["feedback_ref"], ref)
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
        self.l1.record_feedback(task_id="alternative", node_id="root", expected_revision=2,
                                ref="or-single-review", summary="Only one alternative remains")
        self.reject(proposal(left, mode="OR"), "at least two alternatives",
                    invocation="or-single", task="alternative", revision=2,
                    feedback="or-single-review")
        self.assertEqual(self.l1.graphs.load("alternative").revision, 2)

    def test_pending_or_root_allocates_two_alternatives(self):
        pending = Obligation(
            "root-duty", "Read by either method", mode="OR",
            checks=("root-check",), allocation="pending",
        )
        self.l1.graphs.create("pending-or", (root(pending),))
        self.assertEqual(
            self.l1.graphs.load("pending-or").nodes[0].obligations[0].allocation, "pending",
        )
        left, right = child("left", "Read from the index"), child("right", "Read by key")
        self.submit(proposal(left, right, mode="OR"), task="pending-or",
                    invocation="pending-two")
        updated = self.l1.graphs.load("pending-or")
        obligation = updated.nodes[0].obligations[0]
        self.assertEqual(obligation.allocation, "assigned")
        self.assertEqual(obligation.mode, "OR")
        self.assertEqual(set(obligation.children), {"left", "right"})
        self.l1.graphs.create("pending-or-one", (root(pending),))
        self.reject(proposal(left, mode="OR"), "at least two alternatives",
                    task="pending-or-one", invocation="pending-one")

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
        self.assertEqual(reopened.rounds.budget("task")["used_invocations"], 1)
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
        budget = limited.rounds.budget("task")
        self.assertEqual(budget["used_invocations"], 1)
        self.assertEqual(budget["remaining_invocations"], 0)
        self.assertEqual(budget["status"], "STOPPED_BUDGET")
        self.assertTrue(any(
            event["event"] == "BUDGET_REJECTED"
            and event["detail"]["reason"] == "root_invocation_budget"
            for event in limited.rounds.events("task")
        ))
        self.assertEqual(self.l1.get("over-budget")["status"], "REJECTED")

    def test_proposal_and_nested_contract_shapes_are_rejected(self):
        left = child("left", "Collect the sample")
        cases = (
            ("non-object", [], "unsupported fields"),
            ("missing-assignments", {"children": [left]}, "unsupported fields"),
            ("empty-children", {"children": [], "assignments": []}, "must have children"),
            ("children-not-array", {"children": {"left": left}, "assignments": []},
             "children must be an array"),
            ("child-missing-field", proposal({k: v for k, v in left.items() if k != "scope"}),
             "child has missing or unsupported fields"),
            ("outputs-duplicate", proposal({**left, "outputs": [
                {"name": "value", "kind": "sample"}, {"name": "value", "kind": "sample"},
            ]}), "duplicate identifier"),
            ("inputs-duplicate", proposal(child(
                "left", "Collect the sample",
                inputs=[{"name": "source", "kind": "sample"}, {"name": "source", "kind": "sample"}],
            )), "duplicate identifier"),
            ("acceptance-duplicate", proposal({**left, "acceptance": [
                left["acceptance"][0], left["acceptance"][0],
            ]}), "unique IDs"),
            ("acceptance-undeclared-port", proposal({**left, "acceptance": [
                {**left["acceptance"][0], "input_ports": ["unknown"]},
            ]}), "declared input ports"),
            ("acceptance-blank-method", proposal({**left, "acceptance": [
                {**left["acceptance"][0], "method": "   "},
            ]}), "acceptance method"),
            ("obligations-empty", proposal({**left, "obligations": []}),
             "child obligations must have declared acceptance checks"),
            ("obligation-unknown-check", proposal({**left, "obligations": [{
                "obligation_id": "local", "requirement": left["goal"], "checks": ["other"],
            }]}), "child obligations must have declared acceptance checks"),
            ("obligation-blank-id", proposal({**left, "obligations": [{
                **left["obligations"][0], "obligation_id": " ",
            }]}), "identifiers must be nonempty strings"),
            ("scope-blank-read", proposal({**left, "scope": {"reads": [" "], "writes": []}}),
             "reads must be a nonempty string"),
            ("constraints-blank", proposal({**left, "constraints": [" "]}),
             "constraints must be a nonempty string"),
            ("atomicity-blank", proposal({**left, "atomicity": {
                **left["atomicity"], "bounded_context": " ",
            }}), "bounded_context must be a nonempty string"),
            ("atomicity-boolean-false", proposal({**left, "atomicity": {
                **left["atomicity"], "local_responsibility": False,
            }}), "local_responsibility must be a nonempty string"),
            ("goal-whitespace", proposal({**left, "goal": "   "}),
             "identifiers must be nonempty strings"),
            ("sibling-goal-normalized-duplicate", proposal(
                child("first", "Read the sample"), child("second", "  READ   the   SAMPLE "),
            ), "distinct local goal"),
            ("duplicate-child-ids", proposal(
                child("same", "First work"), child("same", "Second work"),
            ), "duplicate child ID"),
        )
        for name, value, reason in cases:
            with self.subTest(case=name):
                self.reject(value, reason, invocation=name)
        self.assertEqual(self.l1.graphs.load("task").revision, 1)

    def test_inherited_ports_constraints_and_scope_are_conserved(self):
        scoped_root = Node(
            "root", "Produce the scoped sample",
            Scope(("source", "auxiliary"), ("target",)), ("root-check",), COMPOSITE,
            constraints=("Global rule A", "Global rule B"),
            inputs=(Port("source", "integer"),),
            outputs=(Port("result", "integer"),),
            obligations=(Obligation("root-duty", "Produce a scoped result",
                                    checks=("root-check",)),),
        )
        self.l1.graphs.create("scoped", (scoped_root,))
        valid = child("work", "Compute the integer result",
                      inputs=[{"name": "source", "kind": "integer"}])
        valid["outputs"] = [{"name": "result", "kind": "integer"}]
        valid["scope"] = {"reads": ["source"], "writes": []}
        valid["constraints"] = ["Global rule A", "Global rule B", "Local rule"]

        over_read = deepcopy(valid)
        over_read["scope"]["reads"].append("outside")
        self.reject(proposal(over_read), "stay within parent scope",
                    invocation="scope-read", task="scoped")
        over_write = deepcopy(valid)
        over_write["scope"]["writes"] = ["other-target"]
        self.reject(proposal(over_write), "stay within parent scope",
                    invocation="scope-write", task="scoped")
        dropped = deepcopy(valid)
        dropped["constraints"] = ["Global rule A"]
        self.reject(proposal(dropped), "inherit constraints",
                    invocation="drop-constraint", task="scoped")
        wrong_kind = deepcopy(valid)
        wrong_kind["inputs"][0]["kind"] = "string"
        self.reject(proposal(wrong_kind), "unbound child input",
                    invocation="wrong-kind", task="scoped")
        unknown_port = deepcopy(valid)
        unknown_port["inputs"] = [{"name": "auxiliary", "kind": "integer"}]
        unknown_port["acceptance"][0]["input_ports"] = ["auxiliary"]
        self.reject(proposal(unknown_port), "unbound child input",
                    invocation="unknown-port", task="scoped")

        self.submit(proposal(valid), task="scoped")
        graph = self.l1.graphs.load("scoped")
        work = next(node for node in graph.nodes if node.node_id == "work")
        self.assertEqual(work.constraints, ("Global rule A", "Global rule B", "Local rule"))
        self.assertEqual(work.scope, Scope(("source",), ()))
        self.assertEqual(work.inputs, (Port("source", "integer"),))
        self.assertEqual(work.outputs, (Port("result", "integer"),))
        self.assertEqual(graph.revision, 2)

    def test_multi_obligation_assignments_are_complete_and_order_independent(self):
        first = Obligation("first", "Complete the first duty", checks=("root-first",))
        second = Obligation("second", "Complete the second duty", checks=("root-second",))
        multi_root = Node(
            "root", "Produce two checked results", Scope(("source",)),
            ("root-first", "root-second"), COMPOSITE, constraints=(CONSTRAINT,),
            obligations=(first, second),
        )
        self.l1.graphs.create("multi", (multi_root,))
        left = child("left", "Do the left work")
        right = child("right", "Do the right work")

        def with_assignments(*assignments):
            return {"children": [left, right], "assignments": list(assignments)}

        invalid = (
            ("duplicate-parent", with_assignments(
                {"obligation_id": "first", "mode": "AND", "children": ["left"]},
                {"obligation_id": "first", "mode": "AND", "children": ["right"]},
                {"obligation_id": "second", "mode": "AND", "children": ["right"]},
            ), "unknown or duplicate parent obligation"),
            ("unknown-parent", with_assignments(
                {"obligation_id": "other", "mode": "AND", "children": ["left"]},
                {"obligation_id": "second", "mode": "AND", "children": ["right"]},
            ), "unknown or duplicate parent obligation"),
            ("missing-parent", with_assignments(
                {"obligation_id": "first", "mode": "AND", "children": ["left", "right"]},
            ), "every original parent obligation"),
            ("empty-children", with_assignments(
                {"obligation_id": "first", "mode": "AND", "children": ["left", "right"]},
                {"obligation_id": "second", "mode": "AND", "children": []},
            ), "responsible children"),
            ("unknown-child", with_assignments(
                {"obligation_id": "first", "mode": "AND", "children": ["left", "right"]},
                {"obligation_id": "second", "mode": "AND", "children": ["ghost"]},
            ), "responsible children"),
            ("uncovered-child", with_assignments(
                {"obligation_id": "first", "mode": "AND", "children": ["left"]},
                {"obligation_id": "second", "mode": "AND", "children": ["left"]},
            ), "every child must own"),
        )
        for name, value, reason in invalid:
            with self.subTest(case=name):
                self.reject(value, reason, invocation=name, task="multi")

        valid = with_assignments(
            {"obligation_id": "second", "mode": "AND", "children": ["right"]},
            {"obligation_id": "first", "mode": "AND", "children": ["left", "right"]},
        )
        self.submit(valid, invocation="multi-valid", task="multi")
        graph = self.l1.graphs.load("multi")
        self.assertEqual(graph.nodes[0].obligations, (
            Obligation("first", "Complete the first duty", ("left", "right"), "AND",
                       ("root-first",)),
            Obligation("second", "Complete the second duty", ("right",), "AND",
                       ("root-second",)),
        ))
        self.assertCountEqual(graph.children_of("root"), ("left", "right"))

    def test_child_identity_retired_ids_removal_and_obligation_preservation(self):
        branch = child("branch", "Inspect the branch", atomic=False)
        side = child("side", "Count the side sample")
        self.submit(proposal(branch, side), invocation="first")
        self.submit(proposal(child("leaf", "Inspect one leaf"), obligation="local"),
                    invocation="nested", node="branch", revision=2)
        for node_id in ("leaf", "branch", "side"):
            self.l1.graphs.record_evidence("task", NodeEvidence(
                "task", node_id, 3, (("value", f"out:{node_id}"),),
                ((f"check-{node_id}", f"verified:{node_id}"),),
            ))
        before = self.l1.graphs.load("task")
        self.assertEqual(before.revision, 3)
        self.assertEqual(before.status("side"), "VERIFIED")
        self.assertEqual(before.status("branch"), "VERIFIED")
        self.l1.record_feedback(task_id="task", node_id="root", expected_revision=3,
                                ref="fb-remove", summary="Remove the obsolete branch")

        self.reject(proposal(branch, branch, side), "duplicate child ID",
                    invocation="duplicate", revision=3, feedback="fb-remove")
        self.reject(proposal(branch, side, child("leaf", "Another leaf")),
                    "duplicate child ID or ID belongs to another branch",
                    invocation="branch-theft", revision=3, feedback="fb-remove")
        self.reject(proposal(branch, side, child("root", "Another root")),
                    "duplicate child ID or ID belongs to another branch",
                    invocation="root-steal", revision=3, feedback="fb-remove")
        changed_side = deepcopy(side)
        changed_side["obligations"][0]["requirement"] = "Changed side obligation"
        self.reject(proposal(branch, changed_side), "preserve its original obligations",
                    invocation="changed-obligation", revision=3, feedback="fb-remove")

        replacement = child("replacement", "Replace the obsolete branch")
        self.submit(proposal(replacement, side), invocation="remove", revision=3,
                    feedback="fb-remove")
        after = self.l1.graphs.load("task")
        self.assertEqual(after.revision, 4)
        self.assertEqual({node.node_id for node in after.nodes}, {"root", "side", "replacement"})
        self.assertEqual(after.status("side"), "VERIFIED")
        self.assertEqual(after.evidence_for("side"), before.evidence_for("side"))
        self.assertEqual(after.status("root"), "STALE")
        old = self.l1.graphs.load("task", revision=3)
        self.assertIn("branch", {node.node_id for node in old.nodes})
        self.assertIn("leaf", {node.node_id for node in old.nodes})

        self.l1.record_feedback(task_id="task", node_id="root", expected_revision=4,
                                ref="fb-retired", summary="Try the retired identity")
        self.reject(proposal(child("branch", "Reintroduce branch"), side),
                    "retired node ID cannot be reused", invocation="retired",
                    revision=4, feedback="fb-retired")
        self.assertEqual(self.l1.graphs.load("task").revision, 4)

    def test_revision_requires_real_change_and_historical_replay_is_stable(self):
        left = child("left", "Do the left work")
        original = proposal(left)
        first = self.submit(original, invocation="first")
        self.assertEqual(first["output_revision"], 2)
        self.l1.record_feedback(task_id="task", node_id="root", expected_revision=2,
                                ref="fb-change", summary="Require a genuinely new split")
        self.reject(original, "decomposition has no graph changes", invocation="same",
                    revision=2, feedback="fb-change")
        changed = deepcopy(original)
        changed["children"][0]["goal"] = "Do the left work differently"
        revised = self.submit(changed, invocation="change", revision=2, feedback="fb-change")
        self.assertEqual(revised["output_revision"], 3)

        replay = self.submit(original, invocation="first")
        self.assertEqual(replay, first)
        self.assertEqual(self.l1.get("first"), first)
        graph = self.l1.graphs.load("task")
        self.assertEqual(graph.revision, 3)
        self.assertEqual(len(self.l1.rounds.rounds("task", "root")), 2)
        self.assertEqual(self.l1.rounds.budget("task")["used_invocations"], 2)

    def test_invocation_replay_is_canonical_conflict_safe_and_cross_task_isolated(self):
        def reorder(value):
            if isinstance(value, dict):
                return {key: reorder(value[key]) for key in reversed(list(value))}
            if isinstance(value, list):
                return [reorder(item) for item in value]
            return value

        value = proposal(child("left", "Read the sample"))
        accepted = self.submit(value, invocation="accepted")
        replayed = self.submit(reorder(value), invocation="accepted")
        self.assertEqual(replayed, accepted)
        with self.assertRaises(DecompositionConflict):
            self.l1.submit(task_id="task", node_id="root", expected_revision=1,
                           invocation_id="accepted", candidate_id="other-candidate",
                           proposal=value)
        self.l1.graphs.create("other-task", (root(),))
        with self.assertRaises(DecompositionConflict):
            self.l1.submit(task_id="other-task", node_id="root", expected_revision=1,
                           invocation_id="accepted", candidate_id="candidate-accepted",
                           proposal=value)

        self.l1.graphs.create("reject-task", (root(),))
        bad = proposal({**child("bad", "Rejected child"), "acceptance": []})
        self.reject(bad, "independent acceptance", invocation="rejected", task="reject-task")
        with self.assertRaisesRegex(DecompositionRejected, "independent acceptance"):
            self.submit(bad, invocation="rejected", task="reject-task")
        with self.assertRaises(DecompositionConflict):
            self.submit(proposal(child("other", "Other child")), invocation="rejected",
                        task="reject-task")
        with closing(self.store.connect()) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM l1_decomp_events WHERE run_id=? AND invocation_id=?",
                ("run", "rejected"),
            ).fetchone()[0]
        self.assertEqual(count, 1)
        self.assertEqual(self.l1.graphs.load("task").revision, 2)
        self.assertEqual(self.l1.graphs.load("other-task").revision, 1)
        self.assertEqual(self.l1.graphs.load("reject-task").revision, 1)
        self.assertEqual(len(self.l1.rounds.rounds("task", "root")), 1)
        self.assertEqual(self.l1.rounds.rounds("other-task"), [])
        self.assertEqual(self.l1.rounds.budget("task")["used_invocations"], 1)

    def test_stale_revision_unknown_target_and_invalid_request_fields_are_rejected(self):
        self.submit(proposal(child("left", "Read the sample")))
        self.reject(proposal(child("other", "Other work")), "graph revision has advanced",
                    invocation="stale", revision=1)
        self.reject(proposal(child("other", "Other work")), "target node is not in the graph",
                    invocation="no-node", node="ghost", revision=2)
        self.reject(proposal(child("other", "Other work")), "missing-task",
                    invocation="no-task", task="missing-task", revision=1)

        for index, invalid_revision in enumerate((0, -1, True, 1.5, "2", None)):
            with self.subTest(case="revision", value=invalid_revision):
                with self.assertRaisesRegex(ValueError, "positive integer"):
                    self.submit(proposal(child("other", "Other work")),
                                invocation=f"invalid-revision-{index}",
                                revision=invalid_revision)
        invalid_identity = (
            ("task", {"task_id": " ", "node_id": "root", "invocation_id": "blank-task",
                      "candidate_id": "candidate"}),
            ("node", {"task_id": "task", "node_id": " ", "invocation_id": "blank-node",
                      "candidate_id": "candidate"}),
            ("invocation", {"task_id": "task", "node_id": "root", "invocation_id": " ",
                            "candidate_id": "candidate"}),
            ("candidate", {"task_id": "task", "node_id": "root", "invocation_id": "blank-candidate",
                           "candidate_id": " "}),
        )
        for name, fields in invalid_identity:
            with self.subTest(case=name):
                with self.assertRaisesRegex(ValueError, "nonempty string"):
                    self.l1.submit(
                        **fields, expected_revision=2,
                        proposal=proposal(child("other", "Other work")),
                    )
        with self.assertRaisesRegex(ValueError, "feedback reference"):
            self.submit(proposal(child("other", "Other work")), invocation="blank-feedback",
                        revision=2, feedback=" ")
        self.assertEqual(self.l1.graphs.load("task").revision, 2)
        self.assertEqual(len(self.l1.rounds.rounds("task")), 1)
        self.assertEqual(self.l1.rounds.budget("task")["used_invocations"], 1)

    def test_feedback_binding_idempotency_conflict_and_cross_task_binding(self):
        for index, invalid_revision in enumerate((0, -1, True, 1.5, "1")):
            with self.subTest(case="revision", value=invalid_revision):
                with self.assertRaisesRegex(ValueError, "positive integer"):
                    self.l1.record_feedback(
                        task_id="task", node_id="root", expected_revision=invalid_revision,
                        ref=f"bad-revision-{index}", summary="Observe",
                    )
        for field, expected in (
            ("task_id", "feedback field"), ("node_id", "feedback field"),
            ("ref", "feedback field"), ("summary", "feedback field"),
        ):
            values = {"task_id": "task", "node_id": "root", "ref": "bad-field",
                      "summary": "Observe"}
            values[field] = " "
            with self.subTest(case="blank", field=field):
                with self.assertRaisesRegex(ValueError, expected):
                    self.l1.record_feedback(expected_revision=1, **values)

        self.l1.record_feedback(task_id="task", node_id="root", expected_revision=1,
                                ref="fb-one", summary="Observe the constraint")
        self.l1.record_feedback(task_id="task", node_id="root", expected_revision=1,
                                ref="fb-one", summary="Observe the constraint")
        with self.assertRaisesRegex(ValueError, "different binding"):
            self.l1.record_feedback(task_id="task", node_id="root", expected_revision=1,
                                    ref="fb-one", summary="Conflicting summary")
        self.l1.graphs.create("feedback-other", (root(),))
        with self.assertRaisesRegex(ValueError, "different binding"):
            self.l1.record_feedback(task_id="feedback-other", node_id="root",
                                    expected_revision=1, ref="fb-one",
                                    summary="Observe the constraint")
        self.l1.record_feedback(task_id="task", node_id="root", expected_revision=1,
                                ref="fb-two", summary="Observe the constraint")
        self.l1.record_feedback(task_id="feedback-other", node_id="root",
                                expected_revision=1, ref="fb-task2",
                                summary="Observe another task")

        self.l1.record_feedback(task_id="task", node_id="root", expected_revision=1,
                                ref="fb-rev", summary="Revise the graph")
        self.submit(proposal(child("left", "Read the sample")), feedback="fb-rev")
        self.reject(proposal(child("next", "Next sample")), "feedback must bind",
                    invocation="cross-task-feedback", revision=2, feedback="fb-task2")
        with closing(self.store.connect()) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM l1_decomp_feedback WHERE run_id=?",
                ("run",),
            ).fetchone()[0]
        self.assertEqual(count, 4)

    def test_shared_task_budget_across_recursive_l1_rounds(self):
        limited = L1Decomposer(
            self.store, run_id="run",
            round_budget=RoundBudget(
                max_invocations=2, max_tokens=100,
                max_node_rounds=5, max_no_progress_rounds=3,
            ),
        )
        left = child("left", "Analyze the left sample", atomic=False)
        right = child("right", "Analyze the right sample", atomic=False)
        self.submit(proposal(left, right), invocation="root-split", l1=limited)
        self.submit(proposal(child("leaf", "Refine the left sample"), obligation="local"),
                    invocation="left-split", node="left", revision=2, l1=limited)
        self.reject(proposal(child("other", "Refine the right sample"), obligation="local"),
                    "root_invocation_budget", invocation="right-over-budget",
                    node="right", revision=3, l1=limited)
        graph = limited.graphs.load("task")
        self.assertEqual(graph.revision, 3)
        self.assertEqual(graph.children_of("right"), ())
        self.assertEqual({node.node_id for node in graph.nodes},
                         {"root", "left", "right", "leaf"})
        self.assertEqual(len(limited.rounds.rounds("task")), 2)
        budget = limited.rounds.budget("task")
        self.assertEqual(budget["used_invocations"], 2)
        self.assertEqual(budget["max_invocations"], 2)
        self.assertEqual(budget["remaining_invocations"], 0)

    def test_sensitive_rejection_is_quarantined_without_echo(self):
        value = proposal(child("left", "Read the sample"))
        value["children"][0]["constraints"] = ["bearer fixture-token"]
        with self.assertRaisesRegex(DecompositionRejected, "sensitive payload"):
            self.submit(value, invocation="quarantine")
        event = self.l1.get("quarantine")
        self.assertEqual(event["status"], "REJECTED")
        self.assertRegex(event["reason"], "sensitive payload")
        self.assertNotIn("fixture-token", str(event))
        self.assertEqual(event["retention_status"], "redacted_minimal")
        self.assertIsNone(event["proposal_ref"])
        self.assertNotIn("proposal", event)
        self.assertIsNone(self.l1.get_rejected_proposal("quarantine"))
        self.assertIsNone(self.l1.rounds.get_by_invocation("quarantine"))
        self.assertEqual(self.l1.graphs.load("task").revision, 1)

    def test_apply_local_requires_current_proposed_l2_round_and_rolls_back(self):
        self.l1.graphs.create("local", (root(),))
        alpha = child("alpha", "Analyze the alpha sample", atomic=False)
        beta = child("beta", "Analyze the beta sample", atomic=False)
        self.submit(proposal(alpha, beta), invocation="l1-root", task="local")

        def checker(visible, _output):
            return {check: {"verdict": "PASS", "evidence_ref": "fixture:" + check}
                    for check in visible["goal"]["checks"]}

        l2 = L2Reasoner(self.l1.rounds, checker=checker)
        projected = l2.project("local", "alpha")
        proposal_output = {
            "target": projected["input"]["target"], "kind": "child_proposal",
            "payload": {
                "goal": "Refine the alpha sample",
                "scope": {"reads": [], "writes": []},
                "checks": ["Verify the refined alpha sample"],
            },
        }
        receipt = l2.submit(
            "local", "alpha", projection_ref=projected["projection_ref"],
            invocation_id="l2-alpha", candidate_id="l2-candidate", output=proposal_output,
        )
        self.assertEqual(receipt["proposal"]["status"], "PROPOSED")
        graph = self.l1.graphs.load("local")
        parent = next(node for node in graph.nodes if node.node_id == "alpha")
        payload = proposal_output["payload"]
        valid = decomposition_proposal(graph, "alpha", {"local": {
            "goal": payload["goal"], "scope": payload["scope"],
            "inherits": [port.name for port in parent.inputs],
            "outputs": {port.name: port.kind for port in parent.outputs},
            "duties": {duty.obligation_id: [{
                "requirement": duty.requirement,
                "checks": [{"method": check} for check in payload["checks"]],
            }] for duty in parent.obligations},
        }})
        with self.assertRaisesRegex(ValueError, "current L2 proposal round"):
            self.l1.apply_local(task_id="local", node_id="alpha", expected_revision=2,
                                invocation_id="l1-root", proposal=valid)
        with self.assertRaisesRegex(ValueError, "every original parent obligation"):
            self.l1.apply_local(task_id="local", node_id="alpha", expected_revision=2,
                                invocation_id="l2-alpha",
                                proposal={**valid, "assignments": []})
        changed = deepcopy(valid)
        changed["children"][0]["goal"] = "A different child that was never proposed"
        with self.assertRaisesRegex(ValueError, "does not match the admitted L2 proposal"):
            self.l1.apply_local(task_id="local", node_id="alpha", expected_revision=2,
                                invocation_id="l2-alpha", proposal=changed)
        self.assertEqual(self.l1.graphs.load("local").revision, 2)
        updated = self.l1.apply_local(task_id="local", node_id="alpha", expected_revision=2,
                                      invocation_id="l2-alpha", proposal=valid)
        self.assertEqual(updated.revision, 3)
        expected_child = valid["children"][0]["node_id"]
        self.assertEqual(updated.children_of("alpha"), (expected_child,))
        self.assertEqual([row["role"] for row in self.l1.rounds.rounds("local", "alpha")],
                         ["L2"])
        admission = self.l1.get_local_admission("l2-alpha")
        self.assertEqual((admission["base_revision"], admission["output_revision"]), (2, 3))
        self.assertEqual(admission["proposal_digest"], digest(valid))
        self.assertEqual(self.store.read(admission["proposal_ref"])["kind"], "l1_local_proposal")
        self.assertIn("nodes_added",
                      self.store.read(admission["graph_diff_ref"])["payload"])
        self.assertEqual(self.l1.graphs.load("local", revision=2).revision, 2)

        with self.assertRaisesRegex(ValueError, "current L2 proposal round"):
            self.l1.apply_local(task_id="local", node_id="beta", expected_revision=3,
                                invocation_id="not-a-round",
                                proposal=proposal(child("leaf-b", "Recompute beta"),
                                                  obligation="local"))
        projected_beta = l2.project("local", "beta")
        contract_output = {
            "target": projected_beta["input"]["target"], "kind": "child_proposal",
            "payload": {
                "goal": "Change the beta contract",
                "scope": {"reads": [], "writes": []},
                "checks": ["Verify the beta contract"],
                "contract_change": "Widen the beta responsibility",
            },
        }
        contract_receipt = l2.submit(
            "local", "beta", projection_ref=projected_beta["projection_ref"],
            invocation_id="l2-beta-contract", candidate_id="l2-beta-contract-candidate",
            output=contract_output,
        )
        self.assertEqual(contract_receipt["proposal"]["status"], "NEEDS_L1_CONFIRMATION")
        with self.assertRaisesRegex(ValueError, "admitted L2 proposal"):
            self.l1.apply_local(task_id="local", node_id="beta", expected_revision=3,
                                invocation_id="l2-beta-contract",
                                proposal=proposal(child("leaf-b", "Recompute beta"),
                                                  obligation="local"))
        self.assertEqual(self.l1.graphs.load("local").revision, 3)

        atomic_root = Node(
            "root", "Run the trusted atomic root", Scope(("source",)), ("root-check",),
            Atomicity(True, True, True, True, "Trusted atomic root"),
            constraints=(CONSTRAINT,),
            obligations=(Obligation("root-duty", "Complete the atomic root",
                                    checks=("root-check",)),),
        )
        self.l1.graphs.create("local-atomic", (atomic_root,))
        projected_atomic = l2.project("local-atomic", "root")
        atomic_output = {
            "target": projected_atomic["input"]["target"], "kind": "child_proposal",
            "payload": {
                "goal": "Split the trusted atomic root",
                "scope": {"reads": [], "writes": []},
                "checks": ["Verify the proposed atomic split"],
            },
        }
        atomic_receipt = l2.submit(
            "local-atomic", "root", projection_ref=projected_atomic["projection_ref"],
            invocation_id="l2-atomic", candidate_id="l2-atomic-candidate",
            output=atomic_output,
        )
        self.assertEqual(atomic_receipt["proposal"]["status"], "PROPOSED")
        with self.assertRaisesRegex(ValueError, "trusted atomic node requires L1 confirmation"):
            self.l1.apply_local(task_id="local-atomic", node_id="root", expected_revision=1,
                                invocation_id="l2-atomic",
                                proposal=proposal(child("atomic-leaf", "Atomic leaf")))
        self.assertEqual(self.l1.graphs.load("local-atomic").revision, 1)

    def test_rejected_safe_proposal_is_isolated_readable_and_replayable(self):
        bad = proposal({**child("bad", "Rejected child"), "acceptance": []})
        with self.assertRaisesRegex(DecompositionRejected, "independent acceptance"):
            self.submit(bad, invocation="isolated")
        event = self.l1.get("isolated")
        self.assertEqual(event["retention_status"], "isolated_original")
        self.assertEqual(event["proposal_digest"], digest(bad))
        self.assertEqual(self.l1.get_rejected_proposal("isolated"), bad)
        artifact = self.store.read(event["proposal_ref"])
        self.assertEqual(artifact["kind"], "l1_rejected_proposal")
        self.assertEqual(artifact["payload"]["proposal"], bad)
        with self.assertRaisesRegex(DecompositionRejected, "independent acceptance"):
            self.submit(bad, invocation="isolated")
        self.assertEqual(self.l1.get("isolated"), event)
        with closing(self.store.connect()) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM l1_decomp_rejections").fetchone(), (1,),
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM l1_decomp_events WHERE run_id=?",
                           ("run",)).fetchone(), (1,),
            )

    def test_unbound_envelope_rejection_is_recorded_without_fake_identity(self):
        before = self.l1.ingress_events()
        with self.assertRaisesRegex(ValueError, "nonempty string"):
            self.l1.submit(
                task_id=" ", node_id="root", expected_revision=1,
                invocation_id="secret-invocation", candidate_id="candidate",
                proposal=proposal(child("left", "Read the sample")),
            )
        with self.assertRaisesRegex(ValueError, "positive integer"):
            self.submit(proposal(child("left", "Read the sample")), revision=0,
                        invocation="bad-rev")
        events = self.l1.ingress_events()
        self.assertEqual(len(events), len(before) + 2)
        self.assertTrue(all(event["decision"] == "REJECTED" for event in events[-2:]))
        self.assertNotIn("secret-invocation", str(events))
        with closing(self.store.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM l1_decomp_events").fetchone(), (0,))

    def test_feedback_replay_after_revision_is_idempotent_and_conflict_safe(self):
        self.l1.record_feedback(task_id="task", node_id="root", expected_revision=1,
                                ref="fb-replay", summary="Review the initial split")
        self.submit(proposal(child("left", "Read the sample")), feedback="fb-replay")
        self.l1.record_feedback(task_id="task", node_id="root", expected_revision=1,
                                ref="fb-replay", summary="Review the initial split")
        with self.assertRaisesRegex(ValueError, "different binding"):
            self.l1.record_feedback(task_id="task", node_id="root", expected_revision=1,
                                    ref="fb-replay", summary="Conflicting later replay")
        self.assertEqual(self.l1.graphs.load("task").revision, 2)

    def test_same_goal_requires_a_real_responsibility_difference(self):
        same_root = Node(
            "root", "Produce the checked sample collection", Scope(("source", "aux")),
            ("root-check",), COMPOSITE, constraints=(CONSTRAINT,),
            outputs=(Port("value", "sample"),),
            obligations=(Obligation("root-duty", "Produce a complete collection",
                                    checks=("root-check",)),),
        )
        self.l1.graphs.create("same-goal", (same_root,))
        narrower = child("narrower", same_root.contract)
        narrower["scope"]["reads"] = ["source"]
        self.submit(proposal(narrower), task="same-goal", invocation="narrower")
        self.assertEqual(self.l1.graphs.load("same-goal").revision, 2)

        duplicate = child("duplicate", same_root.contract)
        duplicate["scope"]["reads"] = ["source", "aux"]
        self.l1.graphs.create("same-goal-duplicate", (same_root,))
        self.reject(proposal(duplicate), "distinct local goal",
                    task="same-goal-duplicate", invocation="duplicate")

    def test_atomic_parent_reopen_is_rejected_without_pending_authorization(self):
        atomic_root = Node(
            "root", "Keep one verified atomic contract.", Scope(("source",)), ("root-check",),
            Atomicity(True, True, True, True, "Trusted atomic root"),
            constraints=(CONSTRAINT,),
            obligations=(Obligation("root-duty", "Complete the atomic root",
                                    checks=("root-check",)),),
        )
        self.l1.graphs.create("atomic-reopen", (atomic_root,))
        self.l1.record_feedback(
            task_id="atomic-reopen", node_id="root", expected_revision=1,
            ref="fb-atomic", summary="Review the atomic contract",
        )
        self.reject(
            proposal(child("leaf", "Try to split the atomic root")),
            "authorized withdrawal before decomposition",
            invocation="atomic-split", task="atomic-reopen", feedback="fb-atomic",
        )
        graph = self.l1.graphs.load("atomic-reopen")
        self.assertEqual(graph.revision, 1)
        self.assertEqual(graph.nodes, (atomic_root,))

    def test_decomposition_intents_persist_dedupe_consume_and_cancel(self):
        section = child("section", "Normalize the sample", atomic=False)
        first = self.submit(proposal(section), invocation="intent-split")
        intents = self.l1.intents("task")
        self.assertEqual(len(intents), 1)
        intent = intents[0]
        self.assertEqual((intent["node_id"], intent["status"], intent["action"]),
                         ("section", "PENDING", "decompose"))
        self.assertEqual(intent["admission_invocation_id"], "intent-split")
        self.submit(proposal(section), invocation="intent-split")
        self.assertEqual(len(self.l1.intents("task")), 1)
        consumed = self.l1.consume_intent(intent["intent_id"], work_item_id="work:section")
        self.assertEqual((consumed["status"], consumed["work_item_id"]),
                         ("CONSUMED", "work:section"))
        self.submit(proposal(section), invocation="intent-split")
        self.assertEqual(self.l1.intents("task")[0]["status"], "CONSUMED")
        self.assertEqual(first["decomposition_intents"][0]["node_id"], "section")

        self.l1.graphs.create("intent-cancel", (root(),))
        old = child("old-section", "Analyze the old sample", atomic=False)
        self.submit(proposal(old), task="intent-cancel", invocation="cancel-split")
        old_intent = self.l1.intents("intent-cancel")[0]
        self.l1.record_feedback(
            task_id="intent-cancel", node_id="root", expected_revision=2,
            ref="fb-replace", summary="Replace the obsolete branch",
        )
        self.submit(
            proposal(child("new-leaf", "Produce the replacement sample")),
            task="intent-cancel", invocation="replace", revision=2, feedback="fb-replace",
        )
        cancelled = self.l1.intents_for_id(old_intent["intent_id"])
        self.assertEqual(cancelled["status"], "CANCELLED")
        self.assertIn("superseded", cancelled["reason"])
