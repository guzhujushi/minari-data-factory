"""Scripted role/1 development probes. All teacher exchanges are local."""

from collections import Counter
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from behavior_proto.reverse_ast import elaborate_reverse

from data_factory.common.storage import Store
from data_factory import or_selection
from data_factory.core02a_smoke import ScriptedTeacher
from data_factory.l0_recovery import L0RecoveryError
from data_factory.l1_decomposer import CRITERIA
from data_factory.l3_composition import L3Authorization
from data_factory.node_export import consume_rows, export_recursive_diagnostics, validate_node_row
from data_factory.node_graph import Atomicity, Node, Obligation, Port, Scope
from data_factory.recursive_runtime import Limits, ProjectArtifacts, RecursiveRuntime, ToolGrant
from data_factory.role_schema import l1_child_evidence_key


RUN = "core02-offline"
LOCAL = Atomicity(True, True, True, True, "Fixture verifier established a bounded contract.")
GLOBAL = Atomicity(False, False, True, True, "Local responsibilities must be determined.")


def root(*, atomic=False, inputs=(), writes=()):
    return Node("root", "Compute the verified amount", Scope(reads=("project",), writes=writes),
                ("check",), LOCAL if atomic else GLOBAL, inputs=tuple(Port(p, "integer") for p in inputs),
                outputs=(Port("amount", "integer"),),
                obligations=(Obligation("amount-duty", "Deliver the checked amount.", checks=("check",)),))


def part(goal, duty, *, incoming=None, inherits=(), reads=()):
    declared = {
        "goal": goal, "outputs": {"amount": "integer"}, "inherits": list(inherits),
        "scope": {"reads": list(reads)},
        "duties": {duty: [{"requirement": f"Verify {goal.lower()}.",
                           "checks": [{"method": "Check actual independent amount",
                                       "uses": [*inherits, *(["prior"] if incoming else [])]}]}]},
    }
    if incoming:
        declared["inputs"] = {"prior": {"from_child": incoming, "output": "amount", "duty": duty,
                                          "purpose": "Use the verified preceding amount."}}
    return declared


class OfflineTeacher(ScriptedTeacher):
    def __init__(self, store, decide):
        super().__init__(store)
        self.script = decide

    def decide(self, role, visible, *, max_tokens, timeout):
        self.exchanges.append((role, visible))
        return self.script(role, visible)


class RecursiveRuntimeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(directory.name)
        self.proofs = {
            verdict: self.store.artifact({"verdict": verdict, "kind": "offline-test-observation"})
            for verdict in ("PASS", "FAIL", "UNKNOWN")
        }
        self.expected = {}
        self.non_atomic_goals = set()
        self.behavior, _, _ = elaborate_reverse("def rule() -> int: return 7")
        self.local_proofs = {}
        self.prepare_proofs("Compute the verified amount")

    def prepare_proofs(self, goal):
        self.local_proofs[goal] = {
            verdict: self.store.artifact({"goal": goal, "verdict": verdict, "kind": "local-fixture-check"})
            for verdict in ("PASS", "FAIL", "UNKNOWN")
        }

    def checker(self, visible, output):
        kind = output["kind"]
        verdict = "UNKNOWN"
        if kind == "binding":
            candidate = output["payload"]["outputs"]["amount"]["value"]
            expected = self.expected[visible["goal"]["contract"]]
            verdict = "PASS" if candidate == expected else "FAIL"
        elif kind == "intermediate_behavior":
            verdict = "PASS" if output["payload"]["behavior"] == self.behavior else "FAIL"
        return {key: {"verdict": verdict, "evidence_ref": self.local_proofs[visible["goal"]["contract"]][verdict]}
                for key in visible["goal"]["checks"]}

    def assess(self, graph, node, parts):
        for spec in parts.values():
            self.prepare_proofs(spec["goal"])
        return {l1_child_evidence_key(graph, label, parts, parent_id=node.node_id):
                dict.fromkeys(CRITERIA, "Fixture assessor admits this local contract.")
                for label in parts if parts[label]["goal"] not in self.non_atomic_goals}

    def runtime(self, script, **kwargs):
        return RecursiveRuntime(self.store, run_id=RUN, teacher=OfflineTeacher(self.store, script),
                                checker=self.checker, assess_parts=self.assess, **kwargs)

    def record(self, runtime, task):
        target = os.environ.get("CORE02_TRACE_FILE")
        if not target:
            return
        graph = runtime.queue.graphs.load(task)
        events = runtime.events(task)
        by_id = {node.node_id: node for node in graph.nodes}
        depths = {}
        for node in graph.nodes:
            depth, parent = 0, node.parent_id
            while parent is not None:
                depth += 1
                parent = by_id[parent].parent_id
            depths[node.node_id] = depth
        value = {
            "test": self._testMethodName, "task": task,
            "nodes": [{"id": node.node_id, "goal": node.contract, "parent": node.parent_id,
                       "depth": depths[node.node_id], "version": graph.node_version(node.node_id),
                       "status": graph.status(node.node_id),
                       "dependencies": dict(graph.dependency_outputs(node.node_id) or {}),
                       "edges": [[edge.producer_id, edge.output_port, edge.input_port]
                                 for edge in node.dependencies]} for node in graph.nodes],
            "decisions": dict(Counter(f"{e['role']}.{e['action']}"
                                      for e in events if e["event"] == "DECISION")),
            "runtime_events": dict(Counter(event["event"] for event in events)),
            "queue_events": dict(Counter(event["event"] for event in runtime.queue.events(task))),
            "rounds": dict(Counter(round_item["role"] for round_item in runtime.l1.rounds.rounds(task))),
            "terminal": runtime._task(task)["status"],
            "recovery": [{"event": event["event"], "node": event["node_id"],
                          "detail": event["detail"]} for event in runtime.l0.events(task)],
            "flow": [event for event in events if event["event"] in {
                "UPSTREAM_L0", "DOWNSTREAM_L2", "TOOL_LOOKUP", "GRAPH_REVISED",
                "IMPLEMENTATION_CHECKED", "TASK_TERMINAL", "REJECTED",
            }],
        }
        with Path(target).open("a") as output:
            print(json.dumps(value), file=output)

    def start(self, runtime, task, *, entry="L1", atomic=False, inputs=(), writes=()):
        runtime.start(task, root(atomic=atomic, inputs=inputs, writes=writes), entry=entry,
                      requirements="Complete requirement. ROOT_ONLY_MARKER")

    def test_t1_atomic_direct_and_l1_direct_intent(self):
        self.expected["Compute the verified amount"] = 7
        def script(role, visible):
            if role == "L1":
                self.assertIn("ROOT_ONLY_MARKER", visible["requirements"])
                return {"direct": "The contract can be evaluated locally."}
            self.assertNotIn("ROOT_ONLY_MARKER", json.dumps(visible))
            return {"bind": {"amount": 7}}

        runtime = self.runtime(script)
        for entry in ("L1", "L2"):
            self.start(runtime, entry, entry=entry, atomic=True)
            self.assertEqual(runtime.run(entry), "VERIFIED")
            self.assertEqual(len(runtime.queue.graphs.load(entry).nodes), 1)
            self.record(runtime, entry)


    def test_or_base_runtime_shares_gate_for_unique_multi_and_authorized_choices(self):
        def run_or(task, *, mode, decision=None, profiles=None):
            duty = f"or-duty-{task}"
            root_goal = f"OR root {task}"
            left_goal = f"OR left {task}"
            right_goal = f"OR right {task}"
            self.prepare_proofs(root_goal)
            self.expected[root_goal] = 7
            self.expected[left_goal] = 7
            self.expected[right_goal] = 7
            node = Node(
                "root", root_goal, Scope(("project",), ()), ("check",), GLOBAL,
                outputs=(Port("amount", "integer"),),
                obligations=(Obligation(
                    duty, "Choose one verified alternative.", mode="OR",
                    checks=("check",), allocation="pending",
                ),),
            )

            def script(role, visible):
                if "requirements" in visible:
                    return {"split": {
                        "left": part(left_goal, duty),
                        "right": part(right_goal, duty),
                    }}
                if role == "L0" or "requested_fact" in visible:
                    return {"clarify": "Unselected branch stays waiting."}
                goal = (visible.get("goal") or {}).get("contract")
                if mode == "unique" and goal == right_goal:
                    return {"ask": {"question": "The unselected branch needs a fact."}}
                return {"bind": {"amount": 7}}

            runtime = self.runtime(
                script, or_selection_decision=decision,
                or_resource_profiles=profiles,
            )
            runtime.start(task, node, requirements=f"Public OR requirements for {task}.",
                          entry="L1")
            status = runtime.run(task)
            return runtime, status, root_goal, left_goal, right_goal, duty

        runtime, status, root_goal, left_goal, right_goal, duty = run_or(
            "or-base-unique", mode="unique",
        )
        self.assertEqual(status, "VERIFIED", runtime.events("or-base-unique")[-8:])
        graph = runtime.queue.graphs.load("or-base-unique")
        root = next(node for node in graph.nodes if node.node_id == graph.root_id)
        by_goal = {node.contract: node for node in graph.nodes}
        events = runtime.events("or-base-unique")
        selection_events = [e for e in events if e["event"] == "OR_SELECTION"]
        self.assertEqual(len(selection_events), 1)
        credential = self.store.read(selection_events[0]["credential_ref"])
        self.assertEqual(credential["policy"], "runtime.unique_legal_candidate")
        self.assertEqual(credential["selected_node_id"], by_goal[left_goal].node_id)
        or_selection.validate_selection_credential(
            graph, root, root.obligations[0], credential, run_id=runtime.run_id,
        )
        receipt = self.store.read(next(
            e["receipt_ref"] for e in events if e["event"] == "ROOT_VERIFIED"
        ))
        self.assertEqual(receipt["root_obligations"][0]["selected_child"],
                         by_goal[left_goal].node_id)
        self.assertEqual(graph.composition_contributors(
            graph.root_id, selections={graph.root_id: {duty: by_goal[left_goal].node_id}},
        ), [by_goal[left_goal].node_id])

        runtime, status, root_goal, left_goal, right_goal, duty = run_or(
            "or-base-multi", mode="multi",
        )
        self.assertEqual(status, "STRATEGY_UNCOVERED")
        events = runtime.events("or-base-multi")
        self.assertTrue(any(e["event"] == "OR_SELECTION_STRATEGY_UNCOVERED"
                            for e in events))
        self.assertFalse(any(e["event"] in ("OR_SELECTION", "ROOT_VERIFIED", "REJECTED")
                             for e in events))
        graph = runtime.queue.graphs.load("or-base-multi")
        self.assertIsNone(graph.evidence_for(graph.root_id))
        states = {item["node_id"]: item["status"]
                  for item in runtime.queue.nodes("or-base-multi")}
        self.assertEqual(sum(value == "VERIFIED" for value in states.values()), 2)
        self.assertNotIn("FAILED_TERMINAL", states.values())
        with closing(self.store.connect()) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM recursive_or_selections WHERE run_id=? AND task_id=?",
                (runtime.run_id, "or-base-multi"),
            ).fetchone()[0]
        self.assertEqual(count, 0)

        for owner in ("L2", "L1"):
            task = f"or-base-{owner.lower()}"
            def decide(request, owner=owner):
                ranked = sorted(item["node_id"] for item in request["candidates"])
                return {"decided_by": owner,
                        "selected_node_id": ranked[-1] if owner == "L1" else ranked[0],
                        "basis": f"{owner} reviewed the verified OR alternatives."}
            runtime, status, root_goal, left_goal, right_goal, duty = run_or(
                task, mode="multi", decision=decide,
            )
            self.assertEqual(status, "VERIFIED", runtime.events(task)[-8:])
            graph = runtime.queue.graphs.load(task)
            root = next(node for node in graph.nodes if node.node_id == graph.root_id)
            events = runtime.events(task)
            credential = self.store.read(next(
                e["credential_ref"] for e in events if e["event"] == "OR_SELECTION"
            ))
            self.assertEqual((credential["decided_by"], credential["decision_owner"],
                              credential["policy"]),
                             (owner, owner, or_selection.DECIDED_POLICY[owner]))
            or_selection.validate_selection_credential(
                graph, root, root.obligations[0], credential, run_id=runtime.run_id,
            )
            receipt = self.store.read(next(
                e["receipt_ref"] for e in events if e["event"] == "ROOT_VERIFIED"
            ))
            self.assertEqual(receipt["root_obligations"][0]["selected_child"],
                             credential["selected_node_id"])

        def profiles(request):
            ranked = sorted(item["node_id"] for item in request["candidates"])
            return {ranked[0]: {"cost": 2, "latency": 2},
                    ranked[1]: {"cost": 1, "latency": 5}}
        runtime, status, root_goal, left_goal, right_goal, duty = run_or(
            "or-base-resource", mode="multi", profiles=profiles,
        )
        self.assertEqual(status, "VERIFIED", runtime.events("or-base-resource")[-8:])
        graph = runtime.queue.graphs.load("or-base-resource")
        root = next(node for node in graph.nodes if node.node_id == graph.root_id)
        credential = self.store.read(next(
            e["credential_ref"] for e in runtime.events("or-base-resource")
            if e["event"] == "OR_SELECTION"
        ))
        self.assertEqual((credential["policy"], credential["decided_by"],
                          credential["selected_node_id"]),
                         ("runtime.resource_policy", "runtime",
                          sorted(node.node_id for node in graph.nodes
                                 if node.parent_id == graph.root_id)[1]))
        or_selection.validate_selection_credential(
            graph, root, root.obligations[0], credential, run_id=runtime.run_id,
        )

    def test_t1_interaction(self):
        runtime = self.runtime(lambda role, visible: {"clarify": "Which amount is needed?"})
        self.start(runtime, "interaction", entry="L0")
        self.assertEqual(runtime.run("interaction"), "INTERACTION_DONE")
        self.record(runtime, "interaction")

    def test_t2_t3_t4_state_driven_local_proposals(self):
        self.non_atomic_goals = {"Analyze the transformation", "Refine the operation"}
        first, second, third, fourth = ("Clean the number", "Derive the value", "Apply the value",
                                        "Verify the applied value")
        self.expected = {"Compute the verified amount": 7, "Independent side": 9,
                         "Analyze the transformation": 7, "Refine the operation": 7,
                         first: 1, second: 2, third: 4, fourth: 7}

        def consume(visible, amount):
            ref = visible["dependencies"]["prior"]
            return {"bind": {"amount": self.store.read(ref)["value"] + amount}, "uses": ["prior"]}

        def script(role, visible):
            if role == "L1":
                self.assertIn("ROOT_ONLY_MARKER", visible["requirements"])
                return {"split": {"side": part("Independent side", "amount-duty"),
                                  "analysis": part("Analyze the transformation", "amount-duty", incoming="side")}}
            self.assertEqual(role, "L2")
            self.assertNotIn("ROOT_ONLY_MARKER", json.dumps(visible))
            self.assertNotIn("target", visible)
            goal = visible["goal"]["contract"]
            duty = visible["goal"]["obligations"][0]["id"]
            results = visible["local_results"]
            if goal == "Analyze the transformation" and not results:
                return {"propose": {"goal": "Separate the necessary operation",
                                    "checks": ["Check the intermediate result"],
                                    "parts": {"operation": part("Refine the operation", duty, inherits=("prior",))}}}
            if goal == "Refine the operation" and not results:
                return {"propose": {"goal": "Resolve the observed input sequence",
                                    "checks": ["Check each derived amount"],
                                    "parts": {"clean": part(first, duty, inherits=("prior",)), "derive": part(second, duty, incoming="clean"),
                                              "apply": part(third, duty, incoming="derive"),
                                              "verify": part(fourth, duty, incoming="apply")}}}
            if results:
                amounts = [self.store.read(item["amount"])["value"]
                           for group in results.values() for item in group]
                self.assertIn(7, amounts)
                return {"bind": {"amount": min(value for value in amounts if value >= 7)}}
            if goal in (first, second, third, fourth):
                return consume(visible, {first: -8, second: 1, third: 2, fourth: 3}[goal])
            return {"bind": {"amount": self.expected[goal]}}

        runtime = self.runtime(script)
        self.start(runtime, "uneven")
        previous_budget = (0, 0)
        while True:
            status = runtime.step("uneven")
            events = runtime.events("uneven")
            budget = runtime.l1.rounds.budget("uneven")
            if budget is not None:
                invoked = [event for event in events if event["event"] == "INVOKED"]
                returned = [event for event in events if event["event"] == "RETURNED"]
                self.assertEqual(budget["used_invocations"], len(invoked))
                self.assertEqual(budget["used_tokens"], sum(event["tokens"] for event in returned))
                self.assertGreaterEqual(budget["used_invocations"], previous_budget[0])
                self.assertGreaterEqual(budget["used_tokens"], previous_budget[1])
                self.assertLessEqual(budget["used_invocations"], runtime.limits.max_calls)
                self.assertLessEqual(budget["used_tokens"], runtime.limits.max_tokens)
                previous_budget = (budget["used_invocations"], budget["used_tokens"])
            if status != "PROGRESSED":
                break
        self.assertEqual(status, "VERIFIED", runtime.events("uneven"))
        graph = runtime.queue.graphs.load("uneven")
        self.assertEqual(len(graph.nodes), 8)
        self.assertEqual(sum(len(node.dependencies) for node in graph.nodes), 6)
        revisions = [event for event in runtime.events("uneven") if event["event"] == "GRAPH_REVISED"]
        self.assertEqual([(event["before"], event["after"]) for event in revisions],
                         [(index, index + 1) for index in range(1, graph.revision)])
        created = {node_id for event in revisions for node_id in event["created"]}
        self.assertEqual(created, {node.node_id for node in graph.nodes if node.node_id != graph.root_id})
        self.assertTrue(all(graph.evidence_for(node.node_id) is not None for node in graph.nodes))
        side = next(node for node in graph.nodes if node.contract == "Independent side")
        self.assertEqual(graph.node_version(side.node_id), 2)
        self.assertIsNotNone(graph.evidence_for(side.node_id))
        self.record(runtime, "uneven")

    def test_t5_real_lookup_and_precise_resume(self):
        source = self.store.artifact({"facts": {"rate": 4, "irrelevant": "HIDDEN_MARKER"}})
        lookup = ProjectArtifacts(self.store, {("lookup", "rate"): ("project", (source,))})
        self.expected = {"Compute the verified amount": 7, "Read local rate": 4,
                         "Use local rate": 7, "Independent side": 9}

        def script(role, visible):
            self.assertNotIn("HIDDEN_MARKER", json.dumps(visible))
            if role == "L1":
                return {"split": {
                    "missing": part("Read local rate", "amount-duty", inherits=("rate",), reads=("project",)),
                    "consumer": part("Use local rate", "amount-duty", incoming="missing"),
                    "side": part("Independent side", "amount-duty"),
                }}
            if role == "L0":
                if visible["tools"]:
                    return {"lookup": {"tool": "project_artifact", "query": {"fact": visible["fact"]}}}
                return {"fact": visible["observation"]}
            goal = visible["goal"]["contract"]
            if goal == "Read local rate":
                if not visible["feedback"]:
                    return {"ask": {"question": "What rate is recorded in the project?", "input_port": "rate"}}
                return {"bind": {"amount": visible["feedback"]["gap_response"]["facts"]["rate"]}}
            if goal == "Use local rate":
                return {"bind": {"amount": self.store.read(visible["dependencies"]["prior"])["value"] + 3},
                        "uses": ["prior"]}
            return {"bind": {"amount": self.expected[goal]}}

        runtime = self.runtime(script, project_artifacts=lookup)
        self.start(runtime, "lookup", inputs=("rate",))
        self.assertEqual(runtime.run("lookup"), "VERIFIED", runtime.events("lookup"))
        events = runtime.events("lookup")
        up = next(event for event in events if event["event"] == "UPSTREAM_L0")
        down = next(event for event in events if event["event"] == "DOWNSTREAM_L2")
        self.assertEqual((up["node_id"], up["request_id"], up["work_item_id"]),
                         (down["node_id"], down["request_id"], down["resumed_from_work_item_id"]))
        self.assertTrue(any(e["event"] == "TOOL_LOOKUP" and e["sources"] == [source] for e in events))
        graph = runtime.queue.graphs.load("lookup")
        side = next(n.node_id for n in graph.nodes if n.contract == "Independent side")
        consumer = next(n.node_id for n in graph.nodes if n.contract == "Use local rate")
        completed = {e["node_id"]: e["id"] for e in events if e["event"] == "EVIDENCE_PUBLISHED"}
        self.assertLess(up["id"], completed[side])
        self.assertLess(completed[side], down["id"])
        self.assertLess(down["id"], completed[consumer])
        first = self.store.root / "audit-lookup.jsonl"
        replay = self.store.root / "audit-lookup-replay.jsonl"
        args = {"run_id": RUN, "task_id": "lookup", "forbidden_tokens": {"lookup": ["HIDDEN_MARKER"]}}
        manifest = export_recursive_diagnostics(self.store.root, first, **args)
        self.assertEqual(export_recursive_diagnostics(self.store.root, replay, **args), manifest)
        rows = [json.loads(line) for line in first.read_text().splitlines()]
        self.assertEqual(len({row["export_id"] for row in rows}), manifest["calls"])
        self.assertEqual(consume_rows(rows)["positive_count"], 0)
        self.assertEqual(manifest["excluded_calls"], [])
        self.assertTrue(all(not validate_node_row(row) for row in rows))
        budget = runtime.l1.rounds.budget("lookup")
        invoked = [e for e in events if e["event"] == "INVOKED"]
        self.assertEqual(sum(e["role"] == "L0" for e in invoked), 2)
        self.assertEqual(budget["used_invocations"], len(invoked))
        self.assertEqual(budget["used_tokens"], sum(e["tokens"] for e in events if e["event"] == "RETURNED"))
        self.record(runtime, "lookup")

    def test_t6_failed_child_local_revision_preserves_unaffected_evidence(self):
        self.expected = {"Compute the verified amount": 7, "Good helper": 5, "Refine estimate": 7,
                         "Recheck actual amount": 7}
        def script(role, visible):
            if role == "L1" and "feedback" not in visible:
                return {"split": {"stable": part("Good helper", "amount-duty"),
                                  "estimate": part("Refine estimate", "amount-duty")}}
            if role == "L1":
                self.assertNotIn("ROOT_ONLY_MARKER", json.dumps(visible))
                duty = next(iter(visible["obligations"]))
                return {"split": {"recheck": part("Recheck actual amount", duty)}}
            goal = visible["goal"]["contract"]
            if goal == "Refine estimate" and not visible["local_results"]:
                if visible["feedback"] is None:
                    return {"bind": {"amount": 6}}
                self.assertEqual({check["verdict"] for check in visible["feedback"]["checks"].values()}, {"FAIL"})
                return {"propose": {"goal": "Reconsider current obligation", "checks": ["Check actual amount"],
                                    "contract_change": "Resolve the missing independent estimate obligation."}}
            return {"bind": {"amount": self.expected[goal]}}

        runtime = self.runtime(script)
        self.start(runtime, "repair")
        self.assertEqual(runtime.run("repair"), "VERIFIED", runtime.events("repair"))
        graph = runtime.queue.graphs.load("repair")
        self.assertEqual(graph.revision, 3)
        revisions = [event for event in runtime.events("repair") if event["event"] == "GRAPH_REVISED"]
        self.assertEqual([(event["before"], event["after"]) for event in revisions], [(1, 2), (2, 3)])
        created = {node_id for event in revisions for node_id in event["created"]}
        self.assertEqual(created, {node.node_id for node in graph.nodes if node.node_id != graph.root_id})
        good = next(n for n in graph.nodes if n.contract == "Good helper")
        self.assertEqual(graph.node_version(good.node_id), 2)
        self.assertIsNotNone(graph.evidence_for(good.node_id))
        estimate = next(n for n in graph.nodes if n.contract == "Refine estimate")
        estimate_rounds = [item for item in runtime.l1.rounds.rounds("repair")
                           if item["node_id"] == estimate.node_id]
        self.assertEqual(sum(item["node_version"] == 2 for item in estimate_rounds), 2)
        self.assertTrue(any(item["role"] == "L1" and item["node_version"] == 3 for item in estimate_rounds))
        self.assertTrue(any(item["role"] == "L2" and item["node_version"] == 3 for item in estimate_rounds))
        self.assertEqual(len({item["candidate_id"] for item in estimate_rounds}), len(estimate_rounds))
        self.record(runtime, "repair")

    def test_t7_cycle_no_progress_and_node_budget(self):
        def cycle(role, visible):
            return {"split": {"a": part("First amount", "amount-duty", incoming="b"),
                              "b": part("Second amount", "amount-duty", incoming="a")}}

        runtime = self.runtime(cycle)
        self.start(runtime, "cycle")
        self.assertEqual(runtime.run("cycle"), "UNKNOWN")
        self.assertEqual(runtime.queue.graphs.load("cycle").revision, 1)
        self.assertTrue(any("cycle" in event.get("reason", "") for event in runtime.events("cycle")))
        self.record(runtime, "cycle")

        def plan(role, visible):
            return {"plan": [{"action": "Try to inspect the amount.", "check": "check"}]}

        runtime = self.runtime(plan)
        self.start(runtime, "stalled", entry="L2", atomic=True)
        self.assertEqual(runtime.run("stalled"), "STOPPED_NO_PROGRESS")
        self.assertTrue(any(e["event"] == "STOPPED_NO_PROGRESS" for e in runtime.events("stalled")))
        self.record(runtime, "stalled")

        def split(role, visible):
            return {"split": {"a": part("First amount", "amount-duty"),
                              "b": part("Second amount", "amount-duty")}}

        runtime = self.runtime(split, limits=Limits(max_nodes=2))
        self.start(runtime, "limited")
        self.assertEqual(runtime.run("limited"), "STOPPED_BUDGET")
        self.assertEqual(runtime.queue.graphs.load("limited").revision, 1)
        self.record(runtime, "limited")

        runtime = self.runtime(plan, limits=Limits(max_calls=1))
        self.start(runtime, "calls-limited", entry="L2", atomic=True)
        self.assertEqual(runtime.run("calls-limited"), "STOPPED_BUDGET")
        self.assertEqual(sum(e["event"] == "INVOKED" for e in runtime.events("calls-limited")), 1)
        self.record(runtime, "calls-limited")

    def test_t6_l3_failure_flows_back_and_retries_same_node(self):
        behavior_ref = self.store.artifact(self.behavior)
        sealed_value = "PRIVATE_FIXTURE_ORACLE_ONLY"
        authorization = L3Authorization("fixture-edits", reads=("project",), writes=("rule",))

        def order(graph, node):
            return {"artifact_kind": "text", "authorization": authorization,
                    "behavior_ref": behavior_ref, "evidence_refs": (self.proofs["PASS"],)}

        def check(visible, artifact, ref):
            passed = artifact["content"] == "7"
            verdict = "PASS" if passed else "FAIL"
            proof = self.store.artifact({"artifact_ref": ref, "verdict": verdict,
                                         "observed": artifact["content"], "expected": 7,
                                         "sealed_oracle": sealed_value})
            return {"checks": {"check": {"verdict": verdict, "evidence_ref": proof}},
                    "writes": ("rule",), "outputs": {"amount": ref}}

        repaired = False
        def script(role, visible):
            nonlocal repaired
            if role == "L2":
                if visible["feedback"]:
                    self.assertEqual(visible["feedback"]["independent_failure"]["facts"]["observed"], "6")
                    failure = visible["feedback"]["independent_failure"]
                    self.assertEqual(failure["facts"], {"observed": "6"})
                    self.assertNotIn(sealed_value, json.dumps(visible))
                    repaired = True
                return {"behavior": self.behavior, "implement": True}
            self.assertEqual(role, "L3")
            return {"implement": "7" if repaired or direct else "6"}

        runtime = self.runtime(script, implementation_order=order, implementation_check=check)
        for task, entry in (("l3-direct", "L3"), ("l3-repair", "L2")):
            direct = entry == "L3"
            self.start(runtime, task, entry=entry, atomic=True, writes=("rule",))
            self.assertEqual(runtime.run(task), "VERIFIED", runtime.events(task))
            if entry == "L2":
                self.assertEqual([row["local_verification"] for row in runtime.l3.works(task)], ["FAIL", "PASS"])
                destination = self.store.root / "failure-redacted.jsonl"
                manifest = export_recursive_diagnostics(self.store.root, destination, run_id=RUN, task_id=task)
                self.assertEqual(manifest["row_count"], 4)
                self.assertEqual(manifest["excluded_calls"], [])
                self.assertNotIn(sealed_value, destination.read_text())
                rows = [json.loads(line) for line in destination.read_text().splitlines()]
                self.assertTrue(all(not validate_node_row(row) for row in rows))
                self.assertEqual([row["validator"]["verdict"] for row in rows if row["layer"] == "L3"],
                                 ["FAIL", "PASS"])
                self.assertEqual(consume_rows(rows)["positive_count"], 0)
            self.record(runtime, task)

    def test_t8_pause_reopen_stale_cross_task_and_duplicate_response(self):
        self.expected["Compute the verified amount"] = 7
        source = self.store.artifact({"facts": {"rate": 7}})
        registry = {"read_rate": ToolGrant("project", "test-authority",
                                           lambda fact: (self.store.read(source)["facts"][fact], (source,)))}

        def script(role, visible):
            if role == "L0":
                if visible["tools"]:
                    return {"lookup": {"tool": visible["tools"][0], "query": {"fact": visible["fact"]}}}
                return {"clarify": "Which rate is authoritative?"}
            feedback = visible["feedback"] or {}
            if "gap_response" in feedback:
                return {"bind": {"amount": feedback["gap_response"]["facts"]["rate"]}}
            return {"ask": {"question": "Which rate is authoritative?", "input_port": "rate"}}

        # Exercise the authorized-tool result before the separate clarification scenario.
        def authorized(role, visible):
            if role == "L0" and visible["observation"] is not None:
                return {"fact": visible["observation"]}
            return script(role, visible)

        runtime = self.runtime(authorized, tools=registry)
        self.start(runtime, "authorized", entry="L2", atomic=True, inputs=("rate",))
        self.assertEqual(runtime.run("authorized"), "VERIFIED", runtime.events("authorized"))
        self.record(runtime, "authorized")

        no_result = {"read_rate": ToolGrant("project", "test-authority", lambda fact: (None, ()))}
        runtime = self.runtime(script, tools=no_result)
        for task in ("first", "second"):
            self.start(runtime, task, entry="L2", atomic=True, inputs=("rate",))
        self.assertEqual(runtime.run("first"), "WAITING")
        self.assertEqual(runtime.queue.get_node("second", "root")["status"], "READY")
        request = runtime.l0.pending_requests("first")[0]
        self.store = Store(self.store.root)
        runtime = self.runtime(script, tools=no_result)
        self.start(runtime, "early", entry="L2", atomic=True, inputs=("rate",))
        self.assertEqual(runtime.step("early"), "PROGRESSED")
        early = runtime.l0.pending_requests("early")[0]
        with self.assertRaisesRegex(ValueError, "no pending user clarification"):
            runtime.respond(early["request_id"], invocation_id="early-answer",
                            facts={"rate": 7}, source_refs=(source,),
                            **{key: early[key] for key in ("task_id", "node_id", "work_item_id", "graph_revision")})
        self.assertEqual(runtime.run("second"), "WAITING")
        args = {key: request[key] for key in ("task_id", "node_id", "work_item_id", "graph_revision")}
        args.update(facts={"rate": 7}, source_refs=(source,))
        for patch in ({"task_id": "second"}, {"node_id": "wrong-node"}, {"graph_revision": 2},
                      {"work_item_id": "wrong-work"}):
            with self.assertRaises(L0RecoveryError):
                runtime.respond(request["request_id"], invocation_id=str(patch), **(args | patch))
        without_facts = {key: value for key, value in args.items() if key not in ("facts", "source_refs")}
        with self.assertRaises(ValueError):
            runtime.respond(request["request_id"], invocation_id="extra-fact",
                            **without_facts, facts={"rate": 7, "extra": 1}, source_refs=(source,))
        with self.assertRaises(ValueError):
            runtime.respond(request["request_id"], invocation_id="missing-fact",
                            **without_facts, facts={}, source_refs=(source,))
        response = runtime.respond(request["request_id"], invocation_id="user-fact", **args)
        self.assertEqual(runtime.respond(request["request_id"], invocation_id="user-fact", **args), response)
        self.assertEqual(runtime.run("first"), "VERIFIED")
        downstream = [event for event in runtime.events("first") if event["event"] == "DOWNSTREAM_L2"]
        self.assertEqual([event["request_id"] for event in downstream], [request["request_id"]])
        self.assertEqual(runtime.queue.get_node("second", "root")["status"], "WAITING")
        previous = runtime.l0.pending_requests("second")[0]
        previous_graph = runtime.queue.graphs.load("second")
        revised_root = replace(previous_graph.nodes[0], constraints=("Require a fresh source observation.",))
        runtime.queue.revise_graph("second", (revised_root,), expected_revision=previous_graph.revision)
        wrong_version = {key: previous[key] for key in ("task_id", "node_id", "work_item_id", "graph_revision")}
        with self.assertRaises(L0RecoveryError):
            runtime.respond(previous["request_id"], invocation_id="old-graph", **wrong_version,
                            facts={"rate": 7}, source_refs=(source,))
        self.assertEqual(runtime.run("second"), "WAITING")
        new = runtime.l0.pending_requests("second")[0]
        self.assertEqual(runtime.l0.get_request(previous["request_id"])["status"], "ABANDONED")
        self.assertEqual(new["graph_revision"], 2)
        self.assertEqual(new["node_id"], previous["node_id"])
        self.assertNotEqual(new["work_item_id"], previous["work_item_id"])
        new_args = {key: new[key] for key in ("task_id", "node_id", "work_item_id", "graph_revision")}
        new_args.update(facts={"rate": 7}, source_refs=(source,))
        runtime.respond(new["request_id"], invocation_id="new-fact", **new_args)
        self.assertEqual(runtime.run("second"), "VERIFIED")
        second_down = [event for event in runtime.events("second") if event["event"] == "DOWNSTREAM_L2"]
        self.assertEqual([event["request_id"] for event in second_down], [new["request_id"]])
        before = runtime.events("first")
        self.assertEqual(runtime.run("first"), "VERIFIED")
        self.assertEqual(runtime.events("first"), before)
        self.assertEqual(runtime.respond(request["request_id"], invocation_id="user-fact", **args), response)
        self.assertEqual(sum(event["event"] == "DOWNSTREAM_L2" for event in runtime.events("first")), 1)
        self.record(runtime, "first")
        self.record(runtime, "second")

    def test_f01_f02_root_stop_fabricated_and_real_lookup(self):
        observed = self.store.artifact({"facts": {"rate": 4}})
        queries = []

        def read(fact):
            queries.append(fact)
            return (4, [observed]) if fact == "rate" else (None, [])

        for task, response, status in (
            ("root-stop", {"stop": "No safe interaction."}, "STOPPED"),
            ("root-fake", {"lookup": {"tool": "invented", "query": {"fact": "rate"}}}, "UNKNOWN"),
            ("root-empty", {"lookup": {"tool": "read", "query": {"fact": "missing"}}}, "UNKNOWN"),
            ("root-real", {"lookup": {"tool": "read", "query": {"fact": "rate"}}}, "INTERACTION_DONE"),
            ("root-fake-fact", {"fact": 4}, "UNKNOWN"),
        ):
            with self.subTest(task=task):
                runtime = self.runtime(lambda role, visible: response,
                                       tools={"read": ToolGrant("project", "test-authority", read)})
                self.start(runtime, task, entry="L0")
                self.assertEqual(runtime.run(task), status)
                events = runtime.events(task)
                lookups = [item for item in events if item["event"] == "TOOL_LOOKUP"]
                self.assertEqual([item["sources"] for item in lookups],
                                 [[observed]] if task == "root-real" else
                                 [[]] if task == "root-empty" else [])
                self.assertEqual(runtime.l1.rounds.budget(task)["used_invocations"], 1)
        self.assertEqual(queries, ["missing", "rate"])
        project_source = self.store.artifact({"facts": {"rate": 5}})
        project_lookup = ProjectArtifacts(self.store, {("root-project", "rate"): ("project", (project_source,))})
        runtime = self.runtime(
            lambda role, visible: {"lookup": {"tool": "project_artifact", "query": {"fact": "rate"}}},
            project_artifacts=project_lookup,
        )
        self.start(runtime, "root-project", entry="L0")
        self.assertEqual(runtime.run("root-project"), "INTERACTION_DONE", runtime.events("root-project"))
        lookups = [event for event in runtime.events("root-project") if event["event"] == "TOOL_LOOKUP"]
        self.assertEqual([(event["tool"], event["sources"]) for event in lookups],
                         [("project_artifact", [project_source])])

    def test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected(self):
        parent, child, sibling = "Parent goal text", "Nested local child", "Sibling confidential detail"
        self.non_atomic_goals = {parent}
        self.expected = dict.fromkeys((root().contract, parent, child, sibling), 7)
        for leak in (False, True):
            task = "parent-leak" if leak else "parent-obligation"
            delivered = []
            parent_spec = part(parent, "amount-duty")
            parent_spec["duties"]["amount-duty"][0]["requirement"] = (
                f"Deliver {parent}." + (f" {sibling}" if leak else "")
            )

            def script(role, visible):
                if role == "L1":
                    return {"split": {"parent": parent_spec, "sibling": part(sibling, "amount-duty")}}
                goal = visible["goal"]["contract"]
                if goal == parent and not visible["local_results"]:
                    duty = visible["goal"]["obligations"][0]["id"]
                    return {"propose": {"goal": "Resolve the remaining local work",
                                        "checks": ["Check the required amount"],
                                        "parts": {"child": part(child, duty)}}}
                if goal == child:
                    delivered.extend(item["requirement"] for item in visible["applicable_obligations"])
                return {"bind": {"amount": 7}}

            runtime = self.runtime(script)
            self.start(runtime, task)
            if leak:
                self.assertEqual(runtime.run(task), "UNKNOWN")
                self.assertFalse(delivered)
                self.assertIn("cross-node contract or evidence content",
                              [e["reason"] for e in runtime.events(task) if e["event"] == "REJECTED"])
            else:
                self.assertEqual(runtime.run(task), "VERIFIED")
                self.assertIn(f"Deliver {parent}.", delivered)

    def test_f04_trusted_atomic_node_rejects_unconfirmed_l2_split(self):
        def script(role, visible):
            self.assertEqual(role, "L2")
            return {"propose": {"goal": "Split the trusted root", "checks": ["Local check"],
                                "parts": {"part": part("Proposed local piece", "amount-duty")}}}

        runtime = self.runtime(script)
        self.start(runtime, "atomic-split", entry="L2", atomic=True)
        self.assertEqual(runtime.run("atomic-split"), "UNKNOWN")
        graph = runtime.queue.graphs.load("atomic-split")
        self.assertEqual((graph.revision, len(graph.nodes)), (1, 1))
        self.assertTrue(graph.nodes[0].atomicity.is_atomic)
        self.assertIn("trusted atomic node requires L1 confirmation before splitting",
                      [e["reason"] for e in runtime.events("atomic-split") if e["event"] == "REJECTED"])

    def test_f05_inflight_child_is_settled_and_ready_sibling_runs(self):
        class Interrupted(Exception):
            pass

        goals = ("First independent branch", "Second independent branch")
        self.expected = dict.fromkeys(goals, 7)
        interrupted = []

        def script(role, visible):
            if role == "L1":
                return {"split": {str(i): part(goal, "amount-duty") for i, goal in enumerate(goals)}}
            interrupted.append(visible["goal"]["contract"])
            raise Interrupted

        task = "interrupt-child"
        runtime = self.runtime(script)
        self.start(runtime, task)
        self.assertEqual(runtime.step(task), "PROGRESSED")
        with self.assertRaises(Interrupted):
            runtime.step(task)
        resumed = []

        def finish(role, visible):
            resumed.append(visible["goal"]["contract"])
            return {"bind": {"amount": 7}}

        runtime = self.runtime(finish)
        self.assertEqual(runtime.run(task), "INTERRUPTED")
        self.assertEqual(resumed, list(set(goals) - set(interrupted)))
        states = {item["node_id"]: item["status"] for item in runtime.queue.nodes(task)}
        graph = runtime.queue.graphs.load(task)
        for node in graph.nodes:
            if node.contract in goals:
                expected = "FAILED_TERMINAL" if node.contract in interrupted else "VERIFIED"
                self.assertEqual(states[node.node_id], expected)
        events = runtime.events(task)
        self.assertEqual(sum(e.get("outcome") == "INTERRUPTED" for e in events), 1)
        budget = runtime.l1.rounds.budget(task)
        self.assertEqual(budget["used_invocations"], len([e for e in events if e["event"] == "INVOKED"]))
        self.assertEqual(budget["used_tokens"], sum(e["tokens"] for e in events if e["event"] == "RETURNED")
                         + next(e["input_tokens"] for e in events if e["event"] == "INVOKED" and
                                e["id"] not in {r["invoked"] for r in events if r["event"] == "RETURNED"}))
        destination = self.store.root / "interrupted.jsonl"
        manifest = export_recursive_diagnostics(self.store.root, destination, run_id=RUN, task_id=task)
        self.assertEqual([row["reason"] for row in manifest["excluded_calls"]], ["interrupted_dispatch"])

    def test_f08_frozen_bundle_and_primitive_gate_with_typed_hole(self):
        bundle, _, _ = elaborate_reverse("def rule(): return abs(7)")
        root_node = replace(root(atomic=True), outputs=())
        cases = (
            ("text", {"behavior": "THIS_STRING_IS_NOT_A_BIR_OR_BCS_DOCUMENT"}, (), "UNKNOWN"),
            ("malformed", {"behavior": {"bir": {}, "bcs": {}}}, (), "UNKNOWN"),
            ("admitted", {"behavior": bundle, "primitives": ["int.absolute"]}, ("int.absolute",), "VERIFIED"),
            ("derived", {"behavior": bundle}, ("int.absolute",), "VERIFIED"),
            ("outside", {"behavior": bundle}, (), "UNKNOWN"),
            ("subset", {"behavior": bundle, "primitives": []}, ("int.absolute",), "UNKNOWN"),
            ("superset", {"behavior": bundle, "primitives": ["int.absolute", "x.extra"]},
             ("int.absolute",), "UNKNOWN"),
            ("hole", {"typed_hole": "The implementation still lacks a checked rule."}, (), "UNKNOWN"),
        )

        def independent(visible, output):
            return {key: {"verdict": "PASS", "evidence_ref": self.proofs["PASS"]}
                    for key in visible["goal"]["checks"]}

        for task, response, allowed, expected in cases:
            with self.subTest(task=task):
                runtime = RecursiveRuntime(
                    self.store, run_id=RUN, teacher=OfflineTeacher(self.store, lambda role, visible: response),
                    checker=independent, primitive_allowlist={(task, "root", 1): allowed},
                )
                runtime.start(task, root_node, entry="L2", requirements="Verify the local behavior")
                self.assertEqual(runtime.run(task), expected)
                events = runtime.events(task)
                if task == "admitted":
                    check = next(e for e in events if e["event"] == "SEMANTIC_CHECKED")
                    evidence = self.store.read(check["evidence_ref"])
                    self.assertEqual(self.store.read(evidence["bundle_ref"]), bundle)
                    bindings = evidence["report"]["effective_view"]["fn:rule"]["primitive_bindings"]
                    self.assertTrue(all(item["provider_revision"] >= 1 for item in bindings.values()))
                if task == "hole":
                    hole = next(e for e in events if e["event"] == "TYPED_HOLE")
                    evidence = self.store.read(hole["artifact_ref"])
                    self.assertEqual(evidence["status"], "UNKNOWN")
                    self.assertEqual(evidence["contract"]["contract"], root_node.contract)
                    self.assertFalse(any(e["event"] == "EVIDENCE_PUBLISHED" for e in events))
        runtime = RecursiveRuntime(
            self.store, run_id=RUN,
            teacher=OfflineTeacher(self.store, lambda role, visible: {
                "behavior": bundle, "primitives": ["int.absolute"],
            }),
            checker=independent, primitive_allowlist={("version-drift", "root", 2): ("int.absolute",)},
        )
        runtime.start("version-drift", root_node, entry="L2", requirements="Verify the local behavior")
        self.assertEqual(runtime.run("version-drift"), "UNKNOWN", runtime.events("version-drift"))
        self.assertTrue(any("Primitive bindings must match authorized candidates" in event.get("reason", "")
                            for event in runtime.events("version-drift") if event["event"] == "REJECTED"))

    def test_terminal_independently_rejected_binding_is_business_fail(self):
        self.expected[root().contract] = 7
        runtime = self.runtime(lambda role, visible: {"bind": {"amount": 9}})
        self.start(runtime, "business-fail", entry="L2", atomic=True)
        self.assertEqual(runtime.run("business-fail"), "FAIL")
        events = runtime.events("business-fail")
        self.assertEqual([e["status"] for e in events if e["event"] == "LOCAL_CHECKED"],
                         ["FAIL", "FAIL", "FAIL"])
        self.assertEqual(events[-1]["status"], "FAIL")

    def recovery_script(self, l0_response, *, child_reads=("project",), child_goal="Read local rate"):
        def script(role, visible):
            if role == "L1":
                return {"split": {"need": part(child_goal, "amount-duty",
                                               inherits=("rate",), reads=child_reads)}}
            if role == "L0":
                return l0_response(visible) if callable(l0_response) else l0_response
            if visible["goal"]["contract"] == child_goal:
                if visible["feedback"]:
                    return {"bind": {"amount": visible["feedback"]["gap_response"]["facts"]["rate"]}}
                return {"ask": {"question": "What rate is required?", "input_port": "rate"}}
            return {"bind": {"amount": 7}}
        return script

    def test_t7_shared_budget_round_and_depth_boundaries(self):
        goals = ("First side", "Second side")
        self.expected = {root().contract: 7, goals[0]: 7, goals[1]: 7}

        def split_bind(role, visible):
            if role == "L1":
                return {"split": {str(index): part(goal, "amount-duty")
                                  for index, goal in enumerate(goals)}}
            return {"bind": {"amount": 7}}

        for limit, expected in ((3, "STOPPED_BUDGET"), (4, "VERIFIED")):
            with self.subTest(budget="shared_calls", limit=limit):
                task = f"shared-calls-{limit}"
                runtime = self.runtime(split_bind, limits=Limits(max_calls=limit))
                self.start(runtime, task)
                self.assertEqual(runtime.run(task), expected, runtime.events(task))
                events = runtime.events(task)
                self.assertEqual(sum(event["event"] == "INVOKED" for event in events), limit)
                self.assertEqual(len(runtime.queue.graphs.load(task).nodes), 3)
                self.record(runtime, task)

        self.expected = {root().contract: 7, "Independent side": 9}

        def one_child(role, visible):
            if role == "L1":
                return {"split": {"side": part("Independent side", "amount-duty")}}
            if visible["goal"]["contract"] == "Independent side":
                return {"bind": {"amount": 9}}
            return {"bind": {"amount": 7}}

        runtime = self.runtime(one_child, limits=Limits(max_nodes=2))
        self.start(runtime, "exact-nodes")
        self.assertEqual(runtime.run("exact-nodes"), "VERIFIED", runtime.events("exact-nodes"))
        self.assertEqual(len(runtime.queue.graphs.load("exact-nodes").nodes), 2)

        parent, leaf = "Parent work", "Leaf work"
        self.non_atomic_goals = {parent}
        self.expected = {root().contract: 7, parent: 7, leaf: 7}

        def depth_script(role, visible):
            if role == "L1":
                return {"split": {"parent": part(parent, "amount-duty")}}
            if visible["goal"]["contract"] == parent and not visible["local_results"]:
                duty = visible["goal"]["obligations"][0]["id"]
                return {"propose": {"goal": "Split parent", "checks": ["Check actual independent amount"],
                                    "parts": {"leaf": part(leaf, duty)}}}
            return {"bind": {"amount": 7}}

        for depth, expected in ((1, "STOPPED_BUDGET"), (2, "VERIFIED")):
            with self.subTest(budget="depth", limit=depth):
                task = f"depth-limit-{depth}"
                runtime = self.runtime(depth_script, limits=Limits(max_depth=depth))
                self.start(runtime, task)
                self.assertEqual(runtime.run(task), expected, runtime.events(task))
                graph = runtime.queue.graphs.load(task)
                self.assertEqual((graph.revision, len(graph.nodes)), (2, 2) if depth == 1 else (3, 3))
        self.non_atomic_goals = set()

        self.expected = {root().contract: 7}
        for limit, expected in ((2, "STOPPED_BUDGET"), (3, "VERIFIED")):
            with self.subTest(budget="node_rounds", limit=limit):
                count = {"calls": 0}

                def plan_then_bind(role, visible, count=count):
                    count["calls"] += 1
                    if count["calls"] < 3:
                        return {"plan": [{"action": f"Inspect step {count['calls']}.",
                                          "check": "check"}]}
                    return {"bind": {"amount": 7}}

                task = f"round-limit-{limit}"
                runtime = self.runtime(plan_then_bind, limits=Limits(max_node_rounds=limit))
                self.start(runtime, task, entry="L2", atomic=True)
                self.assertEqual(runtime.run(task), expected, runtime.events(task))
                self.assertEqual(count["calls"], limit)
                self.assertEqual(sum(event["event"] == "INVOKED" for event in runtime.events(task)), limit)

    def test_t7_token_and_deadline_precall_rejection(self):
        self.expected[root().contract] = 7
        calls = []

        def bind(role, visible):
            calls.append((role, visible))
            return {"bind": {"amount": 7}}

        runtime = self.runtime(bind, limits=Limits(max_tokens=1))
        self.start(runtime, "token-exhausted", entry="L2", atomic=True)
        self.assertEqual(runtime.run("token-exhausted"), "STOPPED_BUDGET",
                         runtime.events("token-exhausted"))
        self.assertEqual(calls, [])
        self.assertEqual(sum(event["event"] == "INVOKED"
                             for event in runtime.events("token-exhausted")), 0)

        clock = {"now": 100.0}
        with patch("data_factory.recursive_runtime.time", side_effect=lambda: clock["now"]):
            for task, when, expected in (("deadline-over", 111.0, "STOPPED_BUDGET"),
                                         ("deadline-in", 105.0, "VERIFIED")):
                with self.subTest(task=task):
                    clock["now"] = 100.0
                    calls.clear()
                    runtime = self.runtime(bind, limits=Limits(max_seconds=10))
                    self.start(runtime, task, entry="L2", atomic=True)
                    clock["now"] = when
                    self.assertEqual(runtime.run(task), expected, runtime.events(task))
                    invoked = sum(event["event"] == "INVOKED" for event in runtime.events(task))
                    self.assertEqual(invoked, 0 if expected == "STOPPED_BUDGET" else 1)
                    self.assertEqual(len(calls), invoked)

    def test_start_admission_direct_atomicity_and_terminal_idempotence(self):
        self.expected[root().contract] = 7
        runtime = self.runtime(lambda role, visible: {"bind": {"amount": 7}})
        for task, entry in (("bad-entry", "BOGUS"), ("non-atomic-l2", "L2"), ("non-atomic-l3", "L3")):
            with self.subTest(invalid=task):
                with self.assertRaises(ValueError):
                    runtime.start(task, root(atomic=False), entry=entry, requirements="Requirement.")
                self.assertIsNone(runtime.queue.graphs.load(task))
                with self.assertRaises(KeyError):
                    runtime._task(task)

        self.start(runtime, "atomic-l2", entry="L2", atomic=True)
        self.assertEqual(sum(event["event"] == "ADMITTED"
                             for event in runtime.events("atomic-l2")), 1)
        self.start(runtime, "atomic-l2", entry="L2", atomic=True)
        self.assertEqual(sum(event["event"] == "ADMITTED"
                             for event in runtime.events("atomic-l2")), 1)
        for entry, requirements in (("L0", "Complete requirement. ROOT_ONLY_MARKER"),
                                    ("L2", "Different requirement.")):
            with self.subTest(conflict=entry):
                with self.assertRaises(ValueError):
                    runtime.start("atomic-l2", root(atomic=True), entry=entry, requirements=requirements)

        direct_runtime = self.runtime(lambda role, visible: {"direct": "Local direct."})
        self.start(direct_runtime, "direct-no-evidence", entry="L1", atomic=False)
        self.assertEqual(direct_runtime.run("direct-no-evidence"), "UNKNOWN",
                         direct_runtime.events("direct-no-evidence"))
        events = direct_runtime.events("direct-no-evidence")
        self.assertFalse(any(event["event"] == "DIRECT" for event in events))
        self.assertIn("L1 direct has no trusted atomicity evidence",
                      [event.get("reason") for event in events if event["event"] == "REJECTED"])

        self.assertEqual(runtime.run("atomic-l2"), "VERIFIED", runtime.events("atomic-l2"))
        events = runtime.events("atomic-l2")
        budget = runtime.l1.rounds.budget("atomic-l2")
        self.assertEqual(runtime.run("atomic-l2"), "VERIFIED")
        self.assertEqual(runtime.events("atomic-l2"), events)
        self.assertEqual(runtime.l1.rounds.budget("atomic-l2"), budget)

    def test_role_wire_rejects_undeclared_fields_actions_bind_and_scope_escalation(self):
        self.expected[root().contract] = 7
        cases = (
            ("l1-two-actions", "L1", False,
             {"direct": "Local.", "split": {"a": part("A", "amount-duty")}},
             "oneOf", False),
            ("l2-extra-field", "L2", True, {"bind": {"amount": 7}, "extra": 1},
             "oneOf", False),
            ("l2-missing-port", "L2", True, {"bind": {"other": 7}},
             "binding must cover exactly", False),
            ("l2-wrong-kind", "L2", True, {"bind": {"amount": "seven"}},
             "scalar type", True),
            ("l2-scope-escape", "L2", True,
             {"propose": {"goal": "Escape", "checks": ["check"],
                          "scope": {"reads": ["secret"]}}},
             "output exceeds the local read/write scope", True),
        )
        for task, entry, atomic, response, reason, records_decision in cases:
            with self.subTest(task=task):
                runtime = self.runtime(lambda role, visible, response=response: response)
                self.start(runtime, task, entry=entry, atomic=atomic)
                self.assertEqual(runtime.run(task), "UNKNOWN", runtime.events(task))
                events = runtime.events(task)
                self.assertFalse(any(event["event"] == "EVIDENCE_PUBLISHED" for event in events))
                self.assertFalse(any(event["event"] == "GRAPH_REVISED" for event in events))
                self.assertTrue(any(reason in event.get("reason", "") for event in events
                                    if event["event"] == "REJECTED"), (reason, events))
                self.assertEqual(any(event["event"] == "DECISION" for event in events),
                                 records_decision)

    def test_t2_shorthand_propose_expands_local_part(self):
        parent, leaf = "Parent work", "Local leaf work"
        self.non_atomic_goals = {parent}
        self.expected = {root().contract: 7, parent: 7, leaf: 7}

        def script(role, visible):
            if role == "L1":
                return {"split": {"parent": part(parent, "amount-duty")}}
            self.assertEqual(role, "L2")
            self.assertNotIn("ROOT_ONLY_MARKER", json.dumps(visible))
            if visible["goal"]["contract"] == parent and not visible["local_results"]:
                return {"propose": {"goal": leaf, "checks": ["Check actual independent amount"]}}
            return {"bind": {"amount": 7}}

        runtime = self.runtime(script)
        self.start(runtime, "shorthand")
        self.assertEqual(runtime.run("shorthand"), "VERIFIED", runtime.events("shorthand"))
        graph = runtime.queue.graphs.load("shorthand")
        self.assertEqual((graph.revision, len(graph.nodes)), (3, 3))
        child = next(node for node in graph.nodes if node.contract == leaf)
        parent_node = next(node for node in graph.nodes if node.contract == parent)
        self.assertEqual(child.parent_id, parent_node.node_id)
        revisions = [event for event in runtime.events("shorthand") if event["event"] == "GRAPH_REVISED"]
        created = {node_id for event in revisions for node_id in event["created"]}
        self.assertEqual(created, {node.node_id for node in graph.nodes if node.node_id != graph.root_id})
        self.assertTrue(all(graph.evidence_for(node.node_id) is not None for node in graph.nodes))
        self.record(runtime, "shorthand")

    def test_t2_rewrite_preserves_graph_semantics(self):
        def join_spec(goal, left, right):
            return {
                "goal": goal, "outputs": {"amount": "integer"}, "inherits": [],
                "scope": {"reads": []},
                "duties": {"amount-duty": [{"requirement": f"Verify {goal.lower()}.",
                                             "checks": [{"method": "Check actual independent amount",
                                                         "uses": ["left_value", "right_value"]}]}]},
                "inputs": {
                    "left_value": {"from_child": left, "output": "amount",
                                   "duty": "amount-duty", "purpose": "Use the left result."},
                    "right_value": {"from_child": right, "output": "amount",
                                    "duty": "amount-duty", "purpose": "Use the right result."},
                },
            }

        def shape(graph):
            nodes = {node.node_id: node for node in graph.nodes}
            depths = {}
            for node in graph.nodes:
                depth, parent = 0, node.parent_id
                while parent is not None:
                    depth += 1
                    parent = nodes[parent].parent_id
                depths[node.node_id] = depth
            parent_degrees = sorted(len(graph.children_of(node.node_id)) for node in graph.nodes)
            dependency_edges = sorted((depths[edge.producer_id], depths[node.node_id])
                                      for node in graph.nodes for edge in node.dependencies)
            return len(graph.nodes), max(depths.values()), tuple(parent_degrees), tuple(dependency_edges)

        variants = (
            ("t2-shape-base", "Add the two independent parts", ("left", "right", "join"),
             ("Left part", "Right part", "Combined part")),
            ("t2-shape-rewrite", "Combine the two separate components", ("alpha", "beta", "merge"),
             ("Alpha branch", "Beta branch", "Merged result")),
        )
        shapes = []
        for task, requirement, aliases, goals in variants:
            left, right, join = aliases
            left_goal, right_goal, join_goal = goals
            self.expected = {root().contract: 7, left_goal: 6, right_goal: 8, join_goal: 14}
            self.prepare_proofs(join_goal)

            def script(role, visible, requirement=requirement, left=left, right=right, join=join,
                       left_goal=left_goal, right_goal=right_goal, join_goal=join_goal):
                if role == "L1":
                    self.assertEqual(visible["requirements"], requirement)
                    return {"split": {
                        left: part(left_goal, "amount-duty"),
                        right: part(right_goal, "amount-duty"),
                        join: join_spec(join_goal, left, right),
                    }}
                goal = visible["goal"]["contract"]
                if goal == join_goal:
                    dependencies = visible["dependencies"]
                    amount = (self.store.read(dependencies["left_value"])["value"]
                              + self.store.read(dependencies["right_value"])["value"])
                    return {"bind": {"amount": amount},
                            "uses": ["left_value", "right_value"]}
                return {"bind": {"amount": self.expected[goal]}}

            runtime = self.runtime(script)
            runtime.start(task, root(), entry="L1", requirements=requirement)
            self.assertEqual(runtime.run(task), "VERIFIED", runtime.events(task))
            graph = runtime.queue.graphs.load(task)
            self.assertEqual(len(graph.nodes), 4)
            self.assertEqual(sum(len(node.dependencies) for node in graph.nodes), 2)
            shapes.append(shape(graph))
        self.assertEqual(shapes[0], shapes[1])

    def test_l0_lookup_order_permission_and_fact_integrity(self):
        self.expected = {root().contract: 7, "Read local rate": 7}

        def runtime_for(task, script, **kwargs):
            runtime = self.runtime(script, **kwargs)
            self.start(runtime, task, inputs=("rate",))
            return runtime

        # Clarify before project lookup/authorized tools are exhausted.
        runtime = runtime_for("premature-clarify",
                              self.recovery_script({"clarify": "Tell me the rate now."}))
        self.assertEqual(runtime.run("premature-clarify"), "UNKNOWN",
                         runtime.events("premature-clarify"))
        events = runtime.events("premature-clarify")
        self.assertFalse(any(event["event"] == "DOWNSTREAM_L2" for event in events))
        self.assertFalse(any(event["event"] == "EVIDENCE_PUBLISHED" for event in events))
        self.assertIn("clarification requires exhausted authorized lookup",
                      [event.get("reason") for event in events if event["event"] == "REJECTED"])
        self.assertEqual(runtime.l0.pending_requests("premature-clarify"), [])
        self.assertTrue(any(event["event"] == "L0_ABANDONED"
                            for event in runtime.l0.events("premature-clarify")))

        # An authorized-tool grant outside the node read scope is not offered or read.
        reads = []
        hidden_source = self.store.artifact({"facts": {"rate": 4, "secret": "NO_ACCESS_MARKER"}})

        def read_outside_scope(fact):
            reads.append(fact)
            return 4, (hidden_source,)

        registry = {"read_rate": ToolGrant("workspace", "test-authority", read_outside_scope)}

        def unauthorized_tool(visible):
            if visible["tools"]:
                return {"lookup": {"tool": "project_artifact", "query": {"fact": "rate"}}}
            return {"lookup": {"tool": "read_rate", "query": {"fact": "rate"}}}

        runtime = runtime_for("unauthorized-tool",
                              self.recovery_script(unauthorized_tool), tools=registry)
        self.assertEqual(runtime.run("unauthorized-tool"), "UNKNOWN",
                         runtime.events("unauthorized-tool"))
        self.assertEqual(reads, [])
        self.assertFalse(any(event["event"] == "DOWNSTREAM_L2"
                             for event in runtime.events("unauthorized-tool")))
        self.assertIn("lookup is outside the offered tools or request fact",
                      [event.get("reason") for event in runtime.events("unauthorized-tool")
                       if event["event"] == "REJECTED"])

        # Project artifact content outside the node read scope never reaches the model,
        # and an unauthorized tool name is never projected into visible["tools"].
        lookup = ProjectArtifacts(self.store, {("unauthorized-scope", "rate"): ("project", (hidden_source,))})
        seen = []
        offered = []

        def project_scope(visible):
            seen.append(json.dumps(visible, sort_keys=True))
            offered.append(list(visible["tools"]))
            if "project_artifact" in visible["tools"]:
                return {"lookup": {"tool": "project_artifact", "query": {"fact": "rate"}}}
            return {"clarify": "No authorized source; provide the rate."}

        runtime = runtime_for("unauthorized-scope",
                              self.recovery_script(project_scope, child_reads=()),
                              project_artifacts=lookup)
        self.assertEqual(runtime.run("unauthorized-scope"), "WAITING",
                         runtime.events("unauthorized-scope"))
        self.assertTrue(all("NO_ACCESS_MARKER" not in item for item in seen))
        self.assertTrue(offered)
        self.assertTrue(all("project_artifact" not in tools for tools in offered), offered)
        lookups = [event for event in runtime.events("unauthorized-scope") if event["event"] == "TOOL_LOOKUP"]
        self.assertEqual(lookups, [])
        pending = runtime.l0.pending_requests("unauthorized-scope")
        self.assertEqual(len(pending), 1)
        steps = runtime.l0.steps(pending[0]["request_id"])
        self.assertEqual([step["stage"] for step in steps],
                         ["PROJECT_ARTIFACT", "AUTHORIZED_TOOL", "ASK_USER"])
        self.assertEqual(steps[0]["outcome"], "not_found")

        # A factual reply that does not match the trusted observation is rejected.
        source = self.store.artifact({"facts": {"rate": 4}})
        good_tool = {"read_rate": ToolGrant("project", "test-authority",
                                            lambda fact: (4, (source,)))}

        def wrong_value(visible):
            if visible["tools"]:
                return {"lookup": {"tool": visible["tools"][-1], "query": {"fact": "rate"}}}
            if visible["observation"] is not None:
                return {"fact": 5}
            return {"clarify": "What rate?"}

        runtime = runtime_for("fact-mismatch", self.recovery_script(wrong_value), tools=good_tool)
        self.assertEqual(runtime.run("fact-mismatch"), "UNKNOWN",
                         runtime.events("fact-mismatch"))
        self.assertIn("factual reply does not match the trusted observation",
                      [event.get("reason") for event in runtime.events("fact-mismatch")
                       if event["event"] == "REJECTED"])
        self.assertFalse(any(event["event"] == "DOWNSTREAM_L2"
                             for event in runtime.events("fact-mismatch")))

        # A lookup for a different fact than the request is rejected before the tool runs.
        reads.clear()

        def read_drift(fact):
            reads.append(fact)
            return 4, (source,)

        drift_tool = {"read_rate": ToolGrant("project", "test-authority", read_drift)}

        def wrong_query_fact(visible):
            if visible["tools"]:
                fact = "rate" if visible["tools"][-1] == "project_artifact" else "other"
                return {"lookup": {"tool": visible["tools"][-1], "query": {"fact": fact}}}
            return {"clarify": "What rate?"}

        runtime = runtime_for("fact-drift", self.recovery_script(wrong_query_fact), tools=drift_tool)
        self.assertEqual(runtime.run("fact-drift"), "UNKNOWN", runtime.events("fact-drift"))
        self.assertEqual(reads, [])
        self.assertIn("lookup is outside the offered tools or request fact",
                      [event.get("reason") for event in runtime.events("fact-drift")
                       if event["event"] == "REJECTED"])
        self.assertFalse(any(event["event"] == "DOWNSTREAM_L2"
                             for event in runtime.events("fact-drift")))

    def test_l0_stop_settles_request_without_wakeup(self):
        self.expected = {root().contract: 7, "Read local rate": 7}
        runtime = self.runtime(self.recovery_script({"stop": "No authorized source."}))
        self.start(runtime, "l0-downstream-stop", inputs=("rate",))
        self.assertEqual(runtime.run("l0-downstream-stop"), "UNKNOWN",
                         runtime.events("l0-downstream-stop"))
        events = runtime.events("l0-downstream-stop")
        self.assertFalse(any(event["event"] == "DOWNSTREAM_L2" for event in events))
        self.assertFalse(any(event["event"] == "EVIDENCE_PUBLISHED" for event in events))
        self.assertIn("No authorized source.",
                      [event.get("reason") for event in events if event["event"] == "L0_STOPPED"])
        self.assertEqual(runtime.l0.pending_requests("l0-downstream-stop"), [])
        self.assertTrue(any(event["event"] == "L0_ABANDONED"
                            for event in runtime.l0.events("l0-downstream-stop")))

    def test_t8_interrupted_l0_request_is_abandoned_without_replay(self):
        class Interrupted(Exception):
            pass

        self.expected[root().contract] = 7

        def ask_then_interrupt(role, visible):
            if role == "L0":
                raise Interrupted
            if not (visible["feedback"] or {}).get("gap_response"):
                return {"ask": {"question": "Which rate is authoritative?", "input_port": "rate"}}
            return {"bind": {"amount": 7}}

        runtime = self.runtime(ask_then_interrupt)
        self.start(runtime, "t8-l0-interrupt", entry="L2", atomic=True, inputs=("rate",))
        self.assertEqual(runtime.step("t8-l0-interrupt"), "PROGRESSED")
        request = runtime.l0.pending_requests("t8-l0-interrupt")[0]
        with self.assertRaises(Interrupted):
            runtime.step("t8-l0-interrupt")
        reopened = self.runtime(lambda role, visible: self.fail("unsettled L0 call was repeated"))
        self.assertEqual(reopened.run("t8-l0-interrupt"), "INTERRUPTED",
                         reopened.events("t8-l0-interrupt"))
        events = reopened.events("t8-l0-interrupt")
        self.assertEqual(sum(event["event"] == "INVOKED" for event in events), 2)
        self.assertEqual([event["outcome"] for event in events
                          if event["event"] == "SETTLED" and "outcome" in event], ["PROGRESSED", "INTERRUPTED"])
        self.assertEqual(reopened.l0.get_request(request["request_id"])["status"], "ABANDONED")
        self.assertEqual(reopened.l0.pending_requests("t8-l0-interrupt"), [])
        self.assertTrue(any(event["event"] == "L0_ABANDONED"
                            for event in reopened.l0.events("t8-l0-interrupt")))

    def test_l2_stop_preserves_unknown_or_failure(self):
        self.expected[root().contract] = 7
        runtime = self.runtime(lambda role, visible: {"stop": "Not enough evidence."})
        self.start(runtime, "l2-stop-unknown", entry="L2", atomic=True)
        self.assertEqual(runtime.run("l2-stop-unknown"), "UNKNOWN",
                         runtime.events("l2-stop-unknown"))
        events = runtime.events("l2-stop-unknown")
        self.assertEqual([event["status"] for event in events if event["event"] == "STOPPED"],
                         ["UNKNOWN"])
        self.assertFalse(any(event["event"] == "EVIDENCE_PUBLISHED" for event in events))

        def fail_then_stop(role, visible):
            if visible["feedback"] is None:
                return {"bind": {"amount": 9}}
            return {"stop": "Independent check failed; stop."}

        runtime = self.runtime(fail_then_stop)
        self.start(runtime, "l2-stop-fail", entry="L2", atomic=True)
        self.assertEqual(runtime.run("l2-stop-fail"), "FAIL", runtime.events("l2-stop-fail"))
        events = runtime.events("l2-stop-fail")
        self.assertEqual([event["status"] for event in events if event["event"] == "STOPPED"],
                         ["FAIL"])
        self.assertFalse(any(event["event"] == "EVIDENCE_PUBLISHED" for event in events))
        rounds = runtime.l1.rounds.rounds("l2-stop-fail")
        self.assertEqual(len(rounds), 2)
        self.assertEqual({item["role"] for item in rounds}, {"L2"})
        self.assertEqual(len({item["candidate_id"] for item in rounds}), 2)

    def test_l3_stop_authorization_and_artifact_conservation(self):
        behavior_ref = self.store.artifact(self.behavior)
        authorization = L3Authorization("fixture-edits", reads=("project",), writes=("rule",))

        def order_with(evidence_refs=(self.proofs["PASS"],)):
            def order(graph, node):
                return {"artifact_kind": "text", "authorization": authorization,
                        "behavior_ref": behavior_ref, "evidence_refs": evidence_refs}
            return order

        runtime = self.runtime(
            lambda role, visible: {"stop": "Cannot implement safely."},
            implementation_order=order_with(),
            implementation_check=lambda *args: self.fail("implementation check must not run"),
        )
        self.start(runtime, "l3-stop", entry="L3", atomic=True, writes=("rule",))
        self.assertEqual(runtime.run("l3-stop"), "UNKNOWN", runtime.events("l3-stop"))
        events = runtime.events("l3-stop")
        self.assertFalse(any(event["event"] in ("IMPLEMENTATION_CHECKED", "EVIDENCE_PUBLISHED")
                             for event in events))
        self.assertTrue(all(work["status"] == "FAILED" for work in runtime.l3.works("l3-stop")))

        runtime = self.runtime(
            lambda role, visible: {"implement": "7"},
            implementation_order=lambda graph, node: None,
            implementation_check=lambda *args: None,
        )
        self.start(runtime, "l3-no-auth", entry="L3", atomic=True, writes=("rule",))
        self.assertEqual(runtime.run("l3-no-auth"), "UNKNOWN", runtime.events("l3-no-auth"))
        self.assertEqual(sum(event["event"] == "INVOKED"
                             for event in runtime.events("l3-no-auth")), 0)
        self.assertIn("no authorization for local implementation",
                      [event.get("reason") for event in runtime.events("l3-no-auth")
                       if event["event"] == "REJECTED"])

        runtime = self.runtime(
            lambda role, visible: {"implement": "7"},
            implementation_order=order_with(()),
            implementation_check=lambda *args: None,
        )
        self.start(runtime, "l3-no-behavior-evidence", entry="L3", atomic=True, writes=("rule",))
        self.assertEqual(runtime.run("l3-no-behavior-evidence"), "UNKNOWN",
                         runtime.events("l3-no-behavior-evidence"))
        self.assertEqual(sum(event["event"] == "INVOKED"
                             for event in runtime.events("l3-no-behavior-evidence")), 0)
        self.assertIn("direct implementation requires independent behavior evidence",
                      [event.get("reason") for event in runtime.events("l3-no-behavior-evidence")
                       if event["event"] == "REJECTED"])

        other = self.store.artifact({"verdict": "PASS", "other": True})

        def check_wrong_output(visible, artifact, ref):
            return {"checks": {"check": {"verdict": "PASS", "evidence_ref": self.proofs["PASS"]}},
                    "writes": ("rule",), "outputs": {"amount": other}}

        runtime = self.runtime(
            lambda role, visible: {"implement": "7"},
            implementation_order=order_with(), implementation_check=check_wrong_output,
        )
        self.start(runtime, "l3-wrong-output", entry="L3", atomic=True, writes=("rule",))
        self.assertEqual(runtime.run("l3-wrong-output"), "UNKNOWN",
                         runtime.events("l3-wrong-output"))
        events = runtime.events("l3-wrong-output")
        self.assertFalse(any(event["event"] == "EVIDENCE_PUBLISHED" for event in events))
        self.assertIn("implementation output is not the verified artifact",
                      [event.get("reason") for event in events if event["event"] == "REJECTED"])
        self.assertFalse(any(event["event"] == "IMPLEMENTATION_CHECKED" for event in events))
        self.assertTrue(any(event["event"] == "OUTPUT_BINDING_REJECTED" for event in events))
        self.assertEqual([work["status"] for work in runtime.l3.works("l3-wrong-output")],
                         ["FAILED"])

        def check_incomplete(visible, artifact, ref):
            return {"checks": {"other": {"verdict": "PASS", "evidence_ref": self.proofs["PASS"]}},
                    "writes": (), "outputs": {}}

        runtime = self.runtime(
            lambda role, visible: {"implement": "7"},
            implementation_order=order_with(), implementation_check=check_incomplete,
        )
        self.start(runtime, "l3-incomplete", entry="L3", atomic=True, writes=("rule",))
        self.assertEqual(runtime.run("l3-incomplete"), "UNKNOWN",
                         runtime.events("l3-incomplete"))
        events = runtime.events("l3-incomplete")
        self.assertFalse(any(event["event"] in ("IMPLEMENTATION_CHECKED", "EVIDENCE_PUBLISHED")
                             for event in events))
        self.assertIn("independent evidence incomplete",
                      [work.get("error") for work in runtime.l3.works("l3-incomplete")])

    def test_independent_check_evidence_must_be_present_and_readable(self):
        self.expected[root().contract] = 7

        def checker_for(ref):
            def check(visible, output):
                return {key: {"verdict": "PASS", "evidence_ref": ref}
                        for key in visible["goal"]["checks"]}
            return check

        runtime = RecursiveRuntime(
            self.store, run_id=RUN,
            teacher=OfflineTeacher(self.store, lambda role, visible: {"bind": {"amount": 7}}),
            checker=checker_for("0" * 64),
        )
        self.start(runtime, "missing-evidence", entry="L2", atomic=True)
        self.assertEqual(runtime.run("missing-evidence"), "UNKNOWN",
                         runtime.events("missing-evidence"))
        events = runtime.events("missing-evidence")
        self.assertFalse(any(event["event"] == "EVIDENCE_PUBLISHED" for event in events))
        self.assertIn("independent check evidence is unavailable",
                      [event.get("reason") for event in events if event["event"] == "REJECTED"])

        proof = self.store.artifact({"verdict": "PASS", "kind": "corrupt-probe"})
        (self.store.root / "artifacts" / f"{proof}.json").write_text('{"verdict": "FAIL"}')
        runtime = RecursiveRuntime(
            self.store, run_id=RUN,
            teacher=OfflineTeacher(self.store, lambda role, visible: {"bind": {"amount": 7}}),
            checker=checker_for(proof),
        )
        self.start(runtime, "corrupt-evidence", entry="L2", atomic=True)
        self.assertEqual(runtime.run("corrupt-evidence"), "UNKNOWN",
                         runtime.events("corrupt-evidence"))
        events = runtime.events("corrupt-evidence")
        self.assertFalse(any(event["event"] == "EVIDENCE_PUBLISHED" for event in events))
        self.assertIn("artifact hash mismatch",
                      [event.get("reason") for event in events if event["event"] == "REJECTED"])

    def test_l0_project_conflict_keeps_gap_and_offers_next_stage(self):
        self.expected = {root().contract: 7, "Read local rate": 7}
        conflicting = (
            self.store.artifact({"facts": {"rate": 4}}),
            self.store.artifact({"facts": {"rate": 5}}),
        )
        project = ProjectArtifacts(
            self.store, {("conflict-gap", "rate"): ("project", conflicting)})

        def l0(visible):
            if "project_artifact" in visible["tools"]:
                return {"lookup": {"tool": "project_artifact", "query": {"fact": "rate"}}}
            return {"clarify": "Which rate is authoritative?"}

        runtime = self.runtime(self.recovery_script(l0), project_artifacts=project)
        self.start(runtime, "conflict-gap", inputs=("rate",))
        self.assertEqual(runtime.run("conflict-gap"), "WAITING",
                         runtime.events("conflict-gap"))
        events = runtime.events("conflict-gap")
        self.assertFalse(any(event["event"] == "DOWNSTREAM_L2" for event in events))
        self.assertFalse(any(event["event"] == "EVIDENCE_PUBLISHED" for event in events))
        pending = runtime.l0.pending_requests("conflict-gap")
        self.assertEqual(len(pending), 1)
        steps = runtime.l0.steps(pending[0]["request_id"])
        self.assertEqual(steps[0]["stage"], "PROJECT_ARTIFACT")
        self.assertEqual(steps[0]["outcome"], "not_found")
        self.assertEqual(steps[0]["payload"]["reason"], "conflict")
        self.assertEqual([step["stage"] for step in steps],
                         ["PROJECT_ARTIFACT", "AUTHORIZED_TOOL", "ASK_USER"])

    def test_visible_tools_filter_project_artifact_by_node_scope(self):
        self.expected[root().contract] = 7

        def start_interaction(task, reads):
            node = replace(root(atomic=True), scope=Scope(reads=reads, writes=()))
            scripted = OfflineTeacher(self.store, lambda role, visible: {
                "clarify": "Provide the amount."})
            runtime = RecursiveRuntime(self.store, run_id=RUN, teacher=scripted,
                                       checker=self.checker, assess_parts=self.assess)
            runtime.start(task, node, entry="L0", requirements="Complete requirement.")
            self.assertEqual(runtime.run(task), "INTERACTION_DONE")
            return scripted.exchanges[-1][1]

        self.assertEqual(start_interaction("root-scope-none", ())["tools"], [])
        visible = start_interaction("root-scope-project", ("project",))
        self.assertEqual(visible["tools"], ["project_artifact"])

    def test_l3_missing_check_evidence_maps_to_rejected(self):
        behavior_ref = self.store.artifact(self.behavior)
        authorization = L3Authorization("fixture-edits", reads=("project",), writes=("rule",))

        def order(graph, node):
            return {"artifact_kind": "text", "authorization": authorization,
                    "behavior_ref": behavior_ref, "evidence_refs": (self.proofs["PASS"],)}

        def missing(visible, artifact, ref):
            return {"checks": {"check": {"verdict": "PASS", "evidence_ref": "0" * 64}},
                    "writes": ("rule",), "outputs": {"amount": ref}}

        runtime = self.runtime(
            lambda role, visible: {"implement": "7"},
            implementation_order=order, implementation_check=missing,
        )
        self.start(runtime, "l3-missing-evidence", entry="L3", atomic=True, writes=("rule",))
        self.assertEqual(runtime.run("l3-missing-evidence"), "UNKNOWN",
                         runtime.events("l3-missing-evidence"))
        events = runtime.events("l3-missing-evidence")
        self.assertFalse(any(event["event"] in ("IMPLEMENTATION_CHECKED", "EVIDENCE_PUBLISHED")
                             for event in events))
        self.assertIn("independent check evidence is unavailable",
                      [event.get("reason") for event in events if event["event"] == "REJECTED"])
        self.assertEqual([work["status"] for work in runtime.l3.works("l3-missing-evidence")],
                         ["FAILED"])

    def test_behavior_provider_revision_must_be_positive_int(self):
        bundle, _, _ = elaborate_reverse("def rule(): return abs(7)")
        root_node = replace(root(atomic=True), outputs=())
        for index, revision in enumerate((0, "1", True, None)):
            with self.subTest(revision=revision):
                task = f"rev-bad-{index}"
                report = {
                    "gates": {"enter_behavior": "PASS"},
                    "effective_view": {"fn:rule": {"primitive_bindings": {
                        "fn:rule/op:1": {"primitive": "int.absolute",
                                         "provider_revision": revision}}}},
                }
                with patch("data_factory.recursive_runtime.validate_behavior",
                           return_value=report):
                    runtime = RecursiveRuntime(
                        self.store, run_id=RUN,
                        teacher=OfflineTeacher(self.store, lambda role, visible: {
                            "behavior": bundle}),
                        checker=self.checker,
                        primitive_allowlist={(task, "root", 1): ("int.absolute",)},
                    )
                    runtime.start(task, root_node, entry="L2", requirements="Verify the local behavior")
                    self.assertEqual(runtime.run(task), "UNKNOWN", runtime.events(task))
                self.assertTrue(any("lacks a verified provider revision" in str(event.get("reason"))
                                    for event in runtime.events(task)
                                    if event["event"] == "REJECTED"))

    def test_resume_requires_original_limits(self):
        self.expected[root().contract] = 7
        script = lambda role, visible: {"bind": {"amount": 7}}
        runtime = self.runtime(script, limits=Limits(max_calls=8))
        self.start(runtime, "limit-resume", entry="L2", atomic=True)
        other = self.runtime(script, limits=Limits(max_calls=9))
        with self.assertRaisesRegex(ValueError, "resume requires the original budget limits"):
            other.step("limit-resume")
        self.assertEqual(runtime.run("limit-resume"), "VERIFIED")
        raised = self.runtime(script, limits=Limits(max_calls=9))
        self.start(raised, "limit-new-task", entry="L2", atomic=True)
        self.assertEqual(raised.run("limit-new-task"), "VERIFIED")

    def test_implement_dispatch_receipts_flowback_and_waiting(self):
        bundle, _, _ = elaborate_reverse("def rule(): return abs(7)")
        root_node = replace(root(atomic=True), outputs=())
        for task, verdict, status in (("impl-flowback", "FAIL", "FLOWBACK"),
                                      ("impl-waiting", "UNKNOWN", "WAITING_FOR_EVIDENCE")):
            with self.subTest(task=task):
                def independent(visible, output, verdict=verdict):
                    return {key: {"verdict": verdict, "evidence_ref": self.proofs[verdict]}
                            for key in visible["goal"]["checks"]}
                runtime = RecursiveRuntime(
                    self.store, run_id=RUN,
                    teacher=OfflineTeacher(self.store, lambda role, visible: {
                        "behavior": bundle, "primitives": ["int.absolute"], "implement": True}),
                    checker=independent,
                    primitive_allowlist={(task, "root", 1): ("int.absolute",)},
                )
                runtime.start(task, root_node, entry="L2", requirements="Verify the local behavior")
                self.assertEqual(runtime.step(task), "PROGRESSED")
                events = runtime.events(task)
                dispatch = [event for event in events if event["event"] == "IMPLEMENTATION_DISPATCH"]
                self.assertEqual([event["status"] for event in dispatch], [status])
                self.assertEqual(dispatch[0]["node_version"], 1)
                self.assertFalse(any(event["event"] == "IMPLEMENTATION_CHECKED" for event in events))
                if status == "FLOWBACK":
                    self.assertEqual(dispatch[0]["reason_code"], "independent_failure")
                    self.assertTrue(dispatch[0]["failure_evidence_refs"])
                else:
                    self.assertEqual(dispatch[0]["reason_code"], "checks_incomplete")
