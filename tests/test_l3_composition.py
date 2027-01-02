"""Directed L3 implementation and composition tests for RD-06."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_factory.common.storage import Store
from data_factory.l3_composition import (
    FAILURE_TARGETS,
    FLOW_COLUMNS,
    ORDER_COLUMNS,
    WORK_COLUMNS,
    CompositionConflict,
    CompositionRewriteRejected,
    L3Authorization,
    L3AuthorizationRejected,
    L3Composition,
    L3CompositionError,
    L3ContractMutationRejected,
    L3EligibilityRejected,
    L3FlowbackRejected,
    L3InvocationConflict,
    L3StaleComposition,
    contains_private_failure_value,
    public_failure_observation,
    read_l2_failure,
)
from data_factory.node_graph import (
    Atomicity,
    Dependency,
    Node,
    NodeEvidence,
    NodeGraph,
    Obligation,
    Port,
    Scope,
)
from data_factory.node_queue import NodeQueue
from data_factory.node_rounds import (
    NodeRounds,
    RoundBudget,
    RoundBudgetExceeded,
    RoundCauseRejected,
)
from data_factory.role_queue import RoleQueue


ATOMIC = Atomicity(True, True, True, True, "Bounded contract and independent check")
COMPOSITE = Atomicity(True, False, True, True, "Requires separately bounded children")
VALUE = Port("value", "result")
INCOMING = Port("incoming", "result")


def leaf(node_id, parent, *, reads=("source",), writes=None, outputs=(VALUE,),
         inputs=(), dependencies=()):
    return Node(
        node_id, f"Contract for {node_id}",
        Scope(tuple(reads), tuple(writes if writes is not None else (f"region:{node_id}",))),
        ("independent",), ATOMIC, parent_id=parent,
        constraints=("read one source",), outputs=tuple(outputs),
        inputs=tuple(inputs), dependencies=tuple(dependencies),
    )


def composite(node_id, children=(), *, checks=("compose",), writes=(),
              reads=("source",), obligation_id="all", requirement="Complete all",
              mode="AND"):
    obligations = ()
    if children:
        obligations = (Obligation(
            obligation_id, requirement, tuple(children), mode, tuple(checks),
        ),)
    return Node(
        node_id, f"Contract for {node_id}", Scope(tuple(reads), tuple(writes)),
        ("independent",), COMPOSITE if obligations else ATOMIC,
        constraints=("read one source",), obligations=obligations,
    )


def solo_graph():
    return (
        composite("root", ("leaf",), writes=("region:leaf",)),
        leaf("leaf", "root"),
    )


def pipeline_graph():
    return (
        composite("root", ("a", "b"), writes=("region:a", "region:b")),
        leaf("a", "root", outputs=(VALUE,)),
        leaf("b", "root", inputs=(INCOMING,), outputs=(VALUE,),
             dependencies=(Dependency("a", "value", "incoming"),)),
    )


def failure_graph():
    return (
        composite("root", ("b", "r", "c"), writes=("region:b", "region:r", "region:c")),
        leaf("b", "root", outputs=()),
        leaf("r", "root", outputs=()),
        leaf("c", "root", outputs=()),
    )


def overlap_graph():
    return (
        composite("root", ("x", "y"), writes=("region:shared",)),
        leaf("x", "root", writes=("region:shared",)),
        leaf("y", "root", writes=("region:shared",)),
    )


def or_graph():
    return (
        composite("root", ("fast", "slow"), writes=("region:fast", "region:slow"),
                  obligation_id="pick", requirement="Pick one verified alternative",
                  mode="OR"),
        leaf("fast", "root", outputs=(VALUE,)),
        leaf("slow", "root", outputs=(VALUE,)),
    )


class L3CompositionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.store = Store(self.directory)

    def ref(self, label):
        """Materialise a readable Store artifact for a fixture reference label."""
        return self.store.artifact({"fixture_ref": label})

    def _stack(self, graph, *, task_id="task", max_claims=3, budget=None):
        queue = NodeQueue(self.store, run_id="run", max_claims=10)
        queue.create_graph(task_id, graph)
        rounds = NodeRounds(
            self.store, run_id="run",
            budget=budget or RoundBudget(30, 20_000, 8, 4), queue=queue,
        )
        l3 = L3Composition(
            self.store, run_id="run", queue=queue, rounds=rounds,
            max_claims=max_claims,
        )
        return queue, rounds, l3

    def _claim(self, l3, node_id, *, task_id="task", invocation=None, writes=None,
               reads=("source",), behavior_verified=True, behavior_ref=None,
               evidence_refs=None):
        auth_writes = writes if writes is not None else (f"region:{node_id}",)
        return l3.claim_implementation(
            worker="l3-worker", task_id=task_id, node_id=node_id,
            invocation_id=invocation or f"inv-{node_id}",
            behavior_ref=(behavior_ref if behavior_ref is not None
                          else self.ref(f"behavior:{node_id}")),
            behavior_verified=behavior_verified,
            behavior_evidence_refs=(evidence_refs if evidence_refs is not None
                                    else (self.ref(f"ver:behavior:{node_id}"),)),
            authorization=L3Authorization(
                f"auth:{task_id}:{node_id}", reads=reads, writes=auth_writes,
            ),
        )

    def _pass(self, l3, work, *, writes=None, patch=None, artifact=None,
              checks=None, tokens=0):
        node_id = work["node_id"]
        return l3.submit_implementation(work["work_item_id"], {
            "writes": writes or (f"region:{node_id}",),
            "patch_refs": (patch or self.ref(f"patch:{node_id}:1"),),
            "artifact_refs": (artifact or self.ref(f"artifact:{node_id}:1"),),
            "local_checks": checks or {"independent": self.ref(f"local:pass:{node_id}")},
            "local_passed": True,
            "tokens_used": tokens,
        })

    def _fail(self, l3, work, *, failure_class, evidence=None, responsible=None,
              **extra):
        node_id = work["node_id"]
        payload = {
            "writes": (f"region:{node_id}",),
            "patch_refs": (self.ref(f"patch:{node_id}:failed"),),
            "local_checks": {"independent": self.ref(f"local:fail:{node_id}")},
            "local_passed": False,
            "failure_class": failure_class,
            "failure_evidence_refs": evidence or (self.ref(f"validator:fail:{node_id}"),),
            "responsible_node_id": responsible or node_id,
        }
        payload.update(extra)
        return l3.submit_implementation(work["work_item_id"], payload)

    def _evidence(self, node_id, *, outputs=(), checks=None, task_id="task",
                  choices=()):
        return NodeEvidence(
            task_id, node_id, 1,
            tuple((port, ref) for port, ref in outputs),
            tuple((check, f"check:{task_id}:{node_id}:{check}")
                  for check in (checks or ("independent",))),
            tuple(choices),
        )

    def _artifacts_a_b(self, *, graph_revision=1, port_version=1):
        return (
            {"node_id": "a", "port": "value", "artifact_ref": self.ref("artifact:a:value"),
             "port_version": port_version, "graph_revision": graph_revision},
            {"node_id": "b", "port": "value", "artifact_ref": self.ref("artifact:b:value"),
             "port_version": port_version, "graph_revision": graph_revision},
        )

    def test_l3_claim_rejects_unverified_unready_parent_and_authorization_gaps(self):
        queue, rounds, l3 = self._stack(pipeline_graph())
        with self.assertRaisesRegex(L3EligibilityRejected, "not verified"):
            self._claim(l3, "a", behavior_verified=False)
        with self.assertRaisesRegex(L3EligibilityRejected, "requires evidence"):
            self._claim(l3, "a", evidence_refs=())
        with self.assertRaisesRegex(L3EligibilityRejected, "dependencies are not ready"):
            self._claim(l3, "b")
        with self.assertRaisesRegex(L3EligibilityRejected, "cannot implement a parent"):
            self._claim(l3, "root", writes=("region:a", "region:b"))
        with self.assertRaisesRegex(L3AuthorizationRejected, "does not cover node scope"):
            self._claim(l3, "a", writes=("region:tiny",))
        self.assertEqual(l3.works("task"), [])

        work = self._claim(l3, "a", invocation="inv-a-1")
        self.assertEqual(work["status"], "CLAIMED")
        self.assertEqual(work["behavior_ref"], self.ref("behavior:a"))
        self.assertTrue(work["behavior_verified"])
        self.assertEqual(work["authority_ref"], "auth:task:a")
        self.assertEqual(work["authorized_reads"], ("source",))
        self.assertEqual(work["authorized_writes"], ("region:a",))
        self.assertEqual(work["dependency_bindings"], {})
        self.assertEqual(work["graph_revision"], 1)
        self.assertEqual(work["node_version"], 1)
        self.assertFalse(work["business_pass"])
        self.assertFalse(work["training_eligible"])
        self.assertFalse(work["production_enabled"])
        with self.assertRaisesRegex(L3EligibilityRejected, "already has claimed"):
            self._claim(l3, "a", invocation="inv-a-other")

        with self.assertRaisesRegex(L3AuthorizationRejected, "writes exceed node region"):
            l3.submit_implementation(work["work_item_id"], {
                "writes": ("region:outside",),
                "patch_refs": (self.ref("patch:a"),),
                "local_checks": {"independent": self.ref("local:a")},
                "local_passed": True,
            })
        self.assertEqual(l3.get_work(work["work_item_id"])["status"], "CLAIMED")
        self.assertEqual(rounds.rounds("task"), [])

        contract_payloads = (
            {"contract": "relaxed contract"},
            {"verification_conditions": ("weaker",)},
            {"scope": {"writes": ["anything"]}},
            {"dependencies": []},
            {"node_id": "other"},
        )
        for extra in contract_payloads:
            payload = {
                "writes": ("region:a",), "patch_refs": (self.ref("patch:a"),),
                "local_checks": {"independent": self.ref("local:a")}, "local_passed": True,
                **extra,
            }
            with self.subTest(extra=extra), self.assertRaisesRegex(
                L3ContractMutationRejected, "may not modify contract field"
            ):
                l3.submit_implementation(work["work_item_id"], payload)
        with self.assertRaisesRegex(CompositionRewriteRejected, "whole-task rewrite"):
            l3.submit_implementation(work["work_item_id"], {
                "writes": ("region:a",), "patch_refs": (self.ref("patch:a"),),
                "local_checks": {"independent": self.ref("local:a")}, "local_passed": True,
                "whole_task_rewrite": True,
            })
        self.assertEqual(l3.get_work(work["work_item_id"])["status"], "CLAIMED")
        self.assertEqual(rounds.rounds("task"), [])

        revised = list(pipeline_graph())
        revised[1] = replace(revised[1], contract="Changed contract after claim")
        queue.revise_graph("task", revised, expected_revision=1)
        with self.assertRaisesRegex(L3EligibilityRejected, "contract changed since claim"):
            l3.submit_implementation(work["work_item_id"], {
                "writes": ("region:a",), "patch_refs": (self.ref("patch:a"),),
                "local_checks": {"independent": self.ref("local:a")}, "local_passed": True,
            })
        self.assertEqual(l3.get_work(work["work_item_id"])["status"], "CLAIMED")
        self.assertEqual(rounds.rounds("task"), [])
        self.assertTrue(any(
            event["event"] == "L3_REJECTED" for event in l3.events("task")
        ))

    def test_l3_implementation_acceptance_records_region_evidence_and_l3_round(self):
        queue, rounds, l3 = self._stack(solo_graph())
        claim_args = dict(
            worker="l3-worker", task_id="task", node_id="leaf",
            invocation_id="inv-leaf-1", behavior_ref=self.ref("behavior:leaf"),
            behavior_verified=True,
            behavior_evidence_refs=(self.ref("ver:behavior:leaf"),),
            authorization=L3Authorization(
                "auth:task:leaf", reads=("source",), writes=("region:leaf",),
            ),
        )
        work = l3.claim_implementation(**claim_args)
        self.assertEqual(l3.claim_implementation(**claim_args), work)
        with self.assertRaisesRegex(L3InvocationConflict, "different payload"):
            l3.claim_implementation(**{**claim_args, "worker": "other-worker"})
        self.assertEqual(l3.works("task", "leaf"), [work])

        implementation = {
            "writes": ("region:leaf",),
            "patch_refs": (self.ref("patch:leaf:1"),),
            "artifact_refs": (self.ref("artifact:leaf:value"),),
            "local_checks": {"independent": self.ref("local:check:leaf")},
            "local_passed": True,
            "tokens_used": 12,
        }
        with self.assertRaisesRegex(L3CompositionError, "every verification condition"):
            l3.submit_implementation(work["work_item_id"], {
                **implementation, "local_checks": {"other": self.ref("local:other")},
            })
        self.assertEqual(l3.get_work(work["work_item_id"])["status"], "CLAIMED")
        self.assertEqual(rounds.rounds("task", "leaf"), [])

        done = l3.submit_implementation(work["work_item_id"], implementation)
        self.assertEqual(done["status"], "DONE")
        self.assertEqual(done["local_verification"], "PASS")
        self.assertFalse(done["business_pass"])
        self.assertEqual(done["writes"], ("region:leaf",))
        self.assertEqual(done["patch_refs"], (self.ref("patch:leaf:1"),))
        self.assertEqual(done["artifact_refs"], (self.ref("artifact:leaf:value"),))
        self.assertEqual(done["local_checks"], {"independent": self.ref("local:check:leaf")})
        self.assertEqual(done["graph_revision"], 1)
        self.assertEqual(done["node_version"], 1)
        self.assertIsNone(queue.graphs.load("task").evidence_for("leaf"))
        self.assertNotEqual(queue.graphs.load("task").status("leaf"), "VERIFIED")
        self.assertIsNone(done["error"])
        self.assertTrue(done["round_work_item_id"].startswith("node-round:"))
        self.assertFalse(done["training_eligible"])
        self.assertFalse(done["production_enabled"])

        history = rounds.rounds("task", "leaf")
        self.assertEqual(len(history), 1)
        l3_round = history[0]
        self.assertEqual(l3_round["role"], "L3")
        self.assertEqual(l3_round["round"], 1)
        self.assertEqual(l3_round["task_id"], "task")
        self.assertEqual(l3_round["node_id"], "leaf")
        self.assertEqual(l3_round["graph_revision"], 1)
        self.assertEqual(l3_round["node_version"], 1)
        self.assertIn(self.ref("behavior:leaf"), l3_round["input_refs"])
        self.assertIn(self.ref("ver:behavior:leaf"), l3_round["input_refs"])
        self.assertCountEqual(
            l3_round["output_refs"],
            (self.ref("artifact:leaf:value"), self.ref("patch:leaf:1")),
        )
        self.assertEqual(l3_round["validator_refs"], (self.ref("local:check:leaf"),))
        self.assertEqual(l3_round["tokens_used"], 12)
        self.assertEqual(l3_round["work_item_id"], done["round_work_item_id"])
        self.assertTrue(any(
            event["event"] == "L3_COMPLETED" for event in l3.events("task")
        ))

        self.assertEqual(
            l3.submit_implementation(work["work_item_id"], implementation), done,
        )
        self.assertEqual(len(rounds.rounds("task", "leaf")), 1)
        self.assertEqual(rounds.budget("task")["used_invocations"], 1)
        with self.assertRaisesRegex(L3InvocationConflict, "already finalized"):
            l3.submit_implementation(work["work_item_id"], {
                **implementation, "artifact_refs": (self.ref("artifact:leaf:conflict"),),
            })
        self.assertEqual(l3.get_work(work["work_item_id"]), done)
        self.assertEqual(len(rounds.rounds("task", "leaf")), 1)

    def test_l3_local_failure_routes_behavior_requirement_context_with_evidence(self):
        queue, rounds, l3 = self._stack(failure_graph())
        claims = {
            node_id: self._claim(l3, node_id, invocation=f"inv-{node_id}")
            for node_id in ("b", "r", "c")
        }
        base = {
            "writes": ("region:c",),
            "patch_refs": (self.ref("patch:c:failed"),),
            "local_checks": {"independent": self.ref("local:fail:c")},
            "local_passed": False,
            "failure_class": "context",
            "failure_evidence_refs": (self.ref("validator:fail:c"),),
            "responsible_node_id": "c",
        }
        work_id = claims["c"]["work_item_id"]
        with self.assertRaisesRegex(L3FlowbackRejected, "explicit failure_class"):
            l3.submit_implementation(work_id, {k: v for k, v in base.items()
                                               if k != "failure_class"})
        with self.assertRaisesRegex(L3FlowbackRejected, "failure_evidence_refs"):
            l3.submit_implementation(work_id, {**base, "failure_evidence_refs": ()})
        with self.assertRaisesRegex(L3FlowbackRejected, "responsible_node_id"):
            l3.submit_implementation(work_id, {**base, "responsible_node_id": "missing"})
        with self.assertRaisesRegex(L3FlowbackRejected, "unknown failure_class"):
            l3.submit_implementation(work_id, {**base, "failure_class": "misc"})
        self.assertEqual(l3.get_work(work_id)["status"], "CLAIMED")
        self.assertEqual(rounds.rounds("task", "c"), [])

        cases = (
            ("b", "behavior", "b", "L2"),
            ("r", "requirement", "root", "L1"),
            ("c", "context", "c", "L0"),
        )
        failed_works = {}
        for node_id, failure_class, responsible, target_role in cases:
            failed = self._fail(
                l3, claims[node_id], failure_class=failure_class,
                evidence=(self.ref(f"validator:fail:{node_id}"),), responsible=responsible,
            )
            failed_works[node_id] = failed
            self.assertEqual(failed["status"], "FAILED")
            self.assertEqual(failed["local_verification"], "FAIL")
            self.assertFalse(failed["business_pass"])
            self.assertIsNone(queue.graphs.load("task").evidence_for(node_id))
            self.assertIsNotNone(failed["flowback_id"])
            flow = l3.get_flowback(failed["flowback_id"])
            self.assertEqual(flow["failure_class"], failure_class)
            self.assertEqual(flow["target_role"], target_role)
            self.assertEqual(flow["target_role"], FAILURE_TARGETS[failure_class])
            self.assertEqual(flow["node_id"], node_id)
            self.assertEqual(flow["responsible_node_id"], responsible)
            self.assertEqual(flow["evidence_refs"], (self.ref(f"validator:fail:{node_id}"),))
            self.assertEqual(flow["work_item_id"], failed["work_item_id"])
            self.assertEqual(flow["status"], "OPEN")
            self.assertFalse(flow["training_eligible"])
            self.assertFalse(flow["production_enabled"])
            node_rounds = rounds.rounds("task", node_id)
            self.assertEqual(len(node_rounds), 1)
            self.assertEqual(node_rounds[0]["role"], "L3")
            self.assertIn(self.ref(f"validator:fail:{node_id}"), node_rounds[0]["validator_refs"])
        self.assertEqual(
            [flow["target_role"] for flow in l3.flowbacks("task")],
            ["L2", "L1", "L0"],
        )
        behavior_flow = l3.get_flowback(failed_works["b"]["flowback_id"])
        evidence_ref = behavior_flow["evidence_refs"][0]
        follow_up = rounds.submit(
            task_id="task", node_id="b", role="L2", invocation_id="inv-b-l2",
            candidate_id="cand-b-l2",
            input_refs=(self.ref("behavior:b"), evidence_ref),
            output_refs=("output:b:l2",),
            validator_refs=(self.ref("validator:b:l2:pass"),),
            feedback_ref=evidence_ref, change_kind="feedback",
            change_ref=evidence_ref, state_ref="state:b:l2",
        )
        self.assertEqual(follow_up["round"], 2)
        self.assertEqual(follow_up["role"], "L2")
        self.assertEqual(follow_up["feedback_ref"], evidence_ref)

    def test_composition_wires_ports_dependencies_and_scopes_and_rejects_rewrite(self):
        queue, rounds, l3 = self._stack(pipeline_graph())
        work_a = self._claim(l3, "a", invocation="inv-a")
        done_a = self._pass(l3, work_a, artifact=self.ref("artifact:a:value"))
        queue.record_evidence(
            "task",
            self._evidence("a", outputs=(("value", self.ref("artifact:a:value")),)),
        )
        work_b = self._claim(l3, "b", invocation="inv-b")
        with self.assertRaises(CompositionConflict) as early:
            l3.create_composition_order(
                task_id="task", invocation_id="comp-early",
                artifacts=self._artifacts_a_b(),
            )
        self.assertEqual(early.exception.conflict_type, "not_terminal")
        self.assertEqual(early.exception.responsible_node_id, "b")
        done_b = self._pass(l3, work_b, artifact=self.ref("artifact:b:value"))
        self.assertEqual(done_a["status"], "DONE")
        self.assertEqual(done_b["status"], "DONE")

        order = l3.create_composition_order(
            task_id="task", invocation_id="comp-1", graph_revision=1,
            artifacts=self._artifacts_a_b(),
            original_obligations=({"obligation_id": "all", "requirement": "Complete all"},),
            global_verification={"passed": True, "check_refs": (self.ref("global:check:1"),)},
        )
        self.assertEqual(order["kind"], "WIRING_COMPOSITION")
        self.assertTrue(order["deterministic"])
        self.assertFalse(order["requires_regeneration"])
        self.assertFalse(order["whole_task_rewrite"])
        self.assertFalse(order["retroactive_local_endorsement"])
        self.assertEqual(order["graph_revision"], 1)
        self.assertFalse(order["root_closed"])
        self.assertFalse(order["root_business_pass"])
        self.assertEqual(order["status"], "UNKNOWN")
        self.assertEqual(order["overall_status"], "UNKNOWN")
        self.assertEqual(order["bindings"], [{
            "producer_id": "a",
            "output_port": "value",
            "input_port": "incoming",
            "consumer_id": "b",
            "artifact_ref": self.ref("artifact:a:value"),
            "port_version": 1,
            "graph_revision": 1,
        }])
        self.assertEqual(order["node_inputs"], {"b": {"incoming": self.ref("artifact:a:value")}})
        self.assertEqual(order["node_outputs"]["a"], {"value": self.ref("artifact:a:value")})
        self.assertEqual(order["node_outputs"]["b"], {"value": self.ref("artifact:b:value")})
        self.assertEqual(order["scopes"]["a"]["writes"], ["region:a"])
        self.assertEqual(order["scopes"]["b"]["writes"], ["region:b"])
        self.assertTrue(order["node_results"]["a"]["business_pass"])
        self.assertFalse(order["node_results"]["b"]["business_pass"])
        self.assertEqual(order["node_results"]["b"]["l3_status"], "DONE")
        self.assertEqual(order["node_results"]["b"]["l3_local_verification"], "PASS")
        self.assertEqual(order["partial_result"]["status"], "UNKNOWN")
        self.assertEqual(order["partial_result"]["terminal_nodes"], ["a", "b"])
        self.assertEqual(order["partial_result"]["pending_nodes"], ["root"])
        self.assertTrue(order["original_obligations"][0]["mapped"])
        self.assertFalse(order["original_obligations"][0]["closed"])
        self.assertFalse(order["training_eligible"])
        self.assertFalse(order["production_enabled"])

        same = l3.create_composition_order(
            task_id="task", invocation_id="comp-1", graph_revision=1,
            artifacts=self._artifacts_a_b(),
            original_obligations=({"obligation_id": "all", "requirement": "Complete all"},),
            global_verification={"passed": True, "check_refs": (self.ref("global:check:1"),)},
        )
        self.assertEqual(same, order)
        with self.assertRaisesRegex(L3InvocationConflict, "different payload"):
            l3.create_composition_order(
                task_id="task", invocation_id="comp-1", graph_revision=1,
                artifacts=self._artifacts_a_b(),
                global_verification={"passed": False,
                                     "check_refs": (self.ref("global:check:1"),)},
            )
        with self.assertRaisesRegex(CompositionRewriteRejected, "whole-task rewrite"):
            l3.create_composition_order(
                task_id="task", invocation_id="comp-rewrite",
                artifacts=self._artifacts_a_b(),
                extra_inputs={"whole_task_rewrite": True},
            )
        self.assertIsNone(l3.get_order_by_invocation("comp-rewrite"))

    def _accepted_pipeline(self):
        queue, rounds, l3 = self._stack(pipeline_graph())
        work_a = self._claim(l3, "a", invocation="inv-a")
        self._pass(l3, work_a, artifact=self.ref("artifact:a:value"))
        queue.record_evidence(
            "task", self._evidence("a", outputs=(("value", self.ref("artifact:a:value")),)),
        )
        work_b = self._claim(l3, "b", invocation="inv-b")
        self._pass(l3, work_b, artifact=self.ref("artifact:b:value"))
        return queue, rounds, l3

    def test_composition_conflicts_identify_responsible_nodes(self):
        queue, rounds, l3 = self._accepted_pipeline()
        a_artifact = {
            "node_id": "a", "port": "value", "artifact_ref": self.ref("artifact:a:value"),
            "port_version": 1, "graph_revision": 1,
        }
        b_artifact = {
            "node_id": "b", "port": "value", "artifact_ref": self.ref("artifact:b:value"),
            "port_version": 1, "graph_revision": 1,
        }
        with self.assertRaises(CompositionConflict) as missing:
            l3.create_composition_order(
                task_id="task", invocation_id="conf-missing",
                artifacts=(b_artifact,),
            )
        self.assertEqual(missing.exception.conflict_type, "missing_input_artifact")
        self.assertEqual(missing.exception.responsible_node_id, "a")
        self.assertIn("b", missing.exception.responsible_nodes)
        self.assertEqual(missing.exception.detail["consumer_id"], "b")
        self.assertEqual(missing.exception.detail["input_port"], "incoming")

        with self.assertRaises(CompositionConflict) as port:
            l3.create_composition_order(
                task_id="task", invocation_id="conf-port",
                artifacts=(a_artifact, {**b_artifact, "port_version": 2}),
            )
        self.assertEqual(port.exception.conflict_type, "port_version")
        self.assertEqual(port.exception.responsible_node_id, "b")
        self.assertEqual(port.exception.detail["expected_port_version"], 1)
        self.assertEqual(port.exception.detail["actual_port_version"], 2)

        with self.assertRaises(CompositionConflict) as graph_mismatch:
            l3.create_composition_order(
                task_id="task", invocation_id="conf-graph",
                artifacts=(a_artifact, {**b_artifact, "graph_revision": 99}),
            )
        self.assertEqual(graph_mismatch.exception.conflict_type, "graph_version")
        self.assertEqual(graph_mismatch.exception.responsible_node_id, "b")
        with self.assertRaises(CompositionConflict) as revision:
            l3.create_composition_order(
                task_id="task", invocation_id="conf-revision",
                graph_revision=99, artifacts=(a_artifact, b_artifact),
            )
        self.assertEqual(revision.exception.conflict_type, "graph_version")
        self.assertEqual(revision.exception.responsible_node_id, "root")
        rejected = [
            event for event in l3.events("task")
            if event["event"] == "COMPOSITION_REJECTED"
        ]
        self.assertEqual(len(rejected), 4)

        queue.create_graph("overlap", overlap_graph())
        work_x = self._claim(
            l3, "x", task_id="overlap", invocation="inv-x",
            writes=("region:shared",),
        )
        work_y = self._claim(
            l3, "y", task_id="overlap", invocation="inv-y",
            writes=("region:shared",),
        )
        self._pass(l3, work_x, writes=("region:shared",),
                   artifact=self.ref("artifact:x:value"))
        self._pass(l3, work_y, writes=("region:shared",),
                   artifact=self.ref("artifact:y:value"))
        with self.assertRaises(CompositionConflict) as overlap:
            l3.create_composition_order(
                task_id="overlap", invocation_id="conf-scope",
                artifacts=(
                    {"node_id": "x", "port": "value",
                     "artifact_ref": self.ref("artifact:x:value"),
                     "port_version": 1, "graph_revision": 1},
                    {"node_id": "y", "port": "value",
                     "artifact_ref": self.ref("artifact:y:value"),
                     "port_version": 1, "graph_revision": 1},
                ),
            )
        self.assertEqual(overlap.exception.conflict_type, "scope_overlap")
        self.assertEqual(overlap.exception.responsible_node_id, "x")
        self.assertEqual(overlap.exception.responsible_nodes, ("x", "y"))
        self.assertEqual(overlap.exception.detail["resource"], ["region:shared"])

    def test_composition_binds_verified_artifacts_to_their_individual_ports(self):
        root, child = solo_graph()
        queue, _, l3 = self._stack((root, replace(child, outputs=(
            VALUE, Port("other", "result"),
        ))))
        queue.record_evidence("task", self._evidence("leaf", outputs=(
            ("value", self.ref("artifact:leaf:value")), ("other", self.ref("artifact:leaf:other")),
        )))
        queue.record_evidence("task", self._evidence("root", checks=("independent", "compose")))
        value = {"node_id": "leaf", "port": "value", "artifact_ref": self.ref("artifact:leaf:value")}
        other = {"node_id": "leaf", "port": "other", "artifact_ref": self.ref("artifact:leaf:other")}
        inputs = {
            "task_id": "task", "graph_revision": 1,
            "global_verification": {"passed": True, "check_refs": (self.ref("global:check"),)},
        }
        valid = l3.create_composition_order(
            **inputs, invocation_id="valid", artifacts=(value, other),
        )
        self.assertEqual(valid["status"], "PASS")
        self.assertFalse(valid["training_eligible"])
        self.assertEqual(l3.create_composition_order(
            **inputs, invocation_id="valid", artifacts=(value, other),
        ), valid)

        substituted = ({**value, "artifact_ref": other["artifact_ref"]}, other)
        with self.assertRaises(CompositionConflict) as mismatch:
            l3.create_composition_order(**inputs, invocation_id="wrong-port", artifacts=substituted)
        self.assertEqual(mismatch.exception.detail["expected_artifact_ref"], value["artifact_ref"])
        self.assertEqual(mismatch.exception.detail["actual_artifact_ref"], other["artifact_ref"])
        self.assertIsNone(l3.get_order_by_invocation("wrong-port"))
        rejection = l3.events("task")[-1]
        self.assertEqual(rejection["event"], "COMPOSITION_REJECTED")
        self.assertEqual(rejection["event_id"], mismatch.exception.event_id)

        # Persist the result that the pre-G4 implementation would have produced.
        with patch.object(l3, "_verified_artifact_conflict", return_value=None):
            legacy = l3.create_composition_order(
                **inputs, invocation_id="legacy-wrong-port", artifacts=substituted,
            )
        self.assertEqual(legacy["status"], "PASS")
        with self.assertRaises(CompositionConflict) as replay:
            l3.create_composition_order(
                **inputs, invocation_id="legacy-wrong-port", artifacts=substituted,
            )
        self.assertEqual(replay.exception.conflict_type, "artifact_ref")
        self.assertEqual(l3.get_order(legacy["order_id"]), legacy)

    def test_composition_overall_verification_obligations_and_root_pass_boundaries(self):
        queue, rounds, l3 = self._accepted_pipeline()
        unclosed = l3.create_composition_order(
            task_id="task", invocation_id="comp-unclosed",
            artifacts=self._artifacts_a_b(),
            original_obligations=({"obligation_id": "all", "requirement": "Complete all"},),
            global_verification={"passed": True, "check_refs": (self.ref("global:check:1"),)},
        )
        self.assertFalse(unclosed["root_closed"])
        self.assertFalse(unclosed["root_business_pass"])
        self.assertEqual(unclosed["status"], "UNKNOWN")
        self.assertEqual(unclosed["partial_result"]["pending_nodes"], ["root"])
        self.assertTrue(unclosed["original_obligations"][0]["mapped"])
        self.assertFalse(unclosed["original_obligations"][0]["closed"])

        works_before = l3.works("task")
        queue.record_evidence(
            "task", self._evidence("b", outputs=(("value", self.ref("artifact:b:value")),)),
        )
        queue.record_evidence(
            "task", self._evidence("root", checks=("independent", "compose")),
        )
        closed = l3.create_composition_order(
            task_id="task", invocation_id="comp-closed",
            artifacts=self._artifacts_a_b(),
            original_obligations=({"obligation_id": "all", "requirement": "Complete all"},),
            global_verification={"passed": True, "check_refs": (self.ref("global:check:2"),)},
        )
        self.assertTrue(closed["root_closed"])
        self.assertTrue(closed["root_business_pass"])
        self.assertEqual(closed["status"], "PASS")
        self.assertTrue(closed["original_obligations"][0]["mapped"])
        self.assertTrue(closed["original_obligations"][0]["closed"])
        self.assertEqual(closed["original_obligations"][0]["matched_obligation_id"], "all")
        self.assertEqual(closed["original_obligations"][0]["node_id"], "root")
        self.assertTrue(closed["node_results"]["a"]["business_pass"])
        self.assertTrue(closed["node_results"]["b"]["business_pass"])
        self.assertFalse(closed["retroactive_local_endorsement"])
        self.assertEqual(l3.works("task"), works_before)
        for work in l3.works("task"):
            self.assertFalse(work["business_pass"])

        no_global = l3.create_composition_order(
            task_id="task", invocation_id="comp-no-global",
            artifacts=self._artifacts_a_b(),
            original_obligations=({"obligation_id": "all", "requirement": "Complete all"},),
        )
        self.assertTrue(no_global["root_closed"])
        self.assertEqual(no_global["status"], "UNKNOWN")
        self.assertFalse(no_global["root_business_pass"])
        self.assertEqual(
            no_global["partial_result"]["reason"], "overall verification not provided",
        )

        global_fail = l3.create_composition_order(
            task_id="task", invocation_id="comp-global-fail",
            artifacts=self._artifacts_a_b(),
            original_obligations=({"obligation_id": "all", "requirement": "Complete all"},),
            global_verification={
                "passed": False, "check_refs": (self.ref("global:fail:1"),),
                "responsible_node_id": "b",
            },
        )
        self.assertEqual(global_fail["status"], "FAIL")
        self.assertFalse(global_fail["root_business_pass"])
        self.assertEqual(global_fail["responsible_node_id"], "b")
        self.assertIsNotNone(global_fail["flowback_id"])
        global_flow = l3.get_flowback(global_fail["flowback_id"])
        self.assertEqual(global_flow["failure_class"], "behavior")
        self.assertEqual(global_flow["target_role"], "L2")
        self.assertEqual(global_flow["responsible_node_id"], "b")
        self.assertEqual(global_flow["evidence_refs"], (self.ref("global:fail:1"),))
        self.assertEqual(global_flow["order_id"], global_fail["order_id"])

        missing_original = l3.create_composition_order(
            task_id="task", invocation_id="comp-missing-original",
            artifacts=self._artifacts_a_b(),
            original_obligations=({"obligation_id": "missing", "requirement": "Missing requirement"},),
            global_verification={"passed": True, "check_refs": (self.ref("global:check:3"),)},
        )
        self.assertEqual(missing_original["status"], "FAIL")
        self.assertFalse(missing_original["root_business_pass"])
        self.assertFalse(missing_original["original_obligations"][0]["mapped"])
        missing_flow = l3.get_flowback(missing_original["flowback_id"])
        self.assertEqual(missing_flow["failure_class"], "requirement")
        self.assertEqual(missing_flow["target_role"], "L1")
        self.assertEqual(missing_flow["responsible_node_id"], "root")

        queue.create_graph("or-task", or_graph())
        work_fast = self._claim(l3, "fast", task_id="or-task", invocation="inv-or-fast")
        work_slow = self._claim(l3, "slow", task_id="or-task", invocation="inv-or-slow")
        self._pass(l3, work_fast, artifact=self.ref("artifact:fast:value"))
        self._pass(l3, work_slow, artifact=self.ref("artifact:slow:value"))
        queue.record_evidence(
            "or-task",
            self._evidence("fast", outputs=(("value", self.ref("artifact:fast:value")),),
                           task_id="or-task"),
        )
        queue.record_evidence(
            "or-task",
            self._evidence("root", checks=("independent", "compose"),
                           task_id="or-task", choices=(("pick", "fast"),)),
        )
        order = l3.create_composition_order(
            task_id="or-task", invocation_id="comp-or",
            artifacts=(
                {"node_id": "fast", "port": "value",
                 "artifact_ref": self.ref("artifact:fast:value"),
                 "port_version": 1, "graph_revision": 1},
            ),
            original_obligations=({"obligation_id": "pick", "requirement": "Pick one verified alternative"},),
            global_verification={"passed": True, "check_refs": (self.ref("global:or:1"),)},
        )
        self.assertTrue(order["root_closed"])
        self.assertEqual(order["contributions"]["unselected_or_excluded"], ["slow"])
        self.assertEqual(order["status"], "PASS")
        self.assertTrue(order["root_business_pass"])
        self.assertTrue(order["node_results"]["fast"]["business_pass"])
        self.assertFalse(order["node_results"]["slow"]["business_pass"])
        self.assertFalse(order["node_results"]["slow"]["graph_verified"])
        self.assertEqual(order["node_results"]["slow"]["l3_status"], "DONE")
        self.assertEqual(order["node_results"]["slow"]["l3_local_verification"], "PASS")
        self.assertFalse(order["retroactive_local_endorsement"])
        slow_work = l3.works("or-task", "slow")[0]
        self.assertEqual(slow_work["status"], "DONE")
        self.assertEqual(slow_work["local_verification"], "PASS")
        self.assertFalse(slow_work["business_pass"])


    def test_direct_composition_consumes_or_credential_and_real_unselected_dependency(self):
        from data_factory import or_selection
        from data_factory.common.schema import canonical

        root = Node(
            "root", "OR composition root", Scope(("source",), ("region:fast", "region:slow")),
            ("independent", "compose"), COMPOSITE, constraints=("read one source",),
            inputs=(INCOMING,), outputs=(),
            obligations=(Obligation(
                "pick", "Choose one verified alternative", ("fast", "slow"), "OR",
                ("compose",),
            ),),
            dependencies=(Dependency("slow", "value", "incoming"),),
        )
        fast = leaf("fast", "root")
        slow = leaf("slow", "root")
        queue, rounds, l3 = self._stack((root, fast, slow), task_id="or-comp")
        fast_art = self.ref("p2-or:fast")
        slow_art = self.ref("p2-or:slow")
        fast_work = self._claim(l3, "fast", task_id="or-comp", invocation="p2-or-inv-fast")
        slow_work = self._claim(l3, "slow", task_id="or-comp", invocation="p2-or-inv-slow")
        self._pass(l3, fast_work, artifact=fast_art)
        self._pass(l3, slow_work, artifact=slow_art)
        queue.record_evidence("or-comp", NodeEvidence(
            "or-comp", "fast", 1, (("value", fast_art),),
            (("independent", self.ref("p2-or:check:fast")),),
        ))
        queue.record_evidence("or-comp", NodeEvidence(
            "or-comp", "slow", 1, (("value", slow_art),),
            (("independent", self.ref("p2-or:check:slow")),),
        ))
        queue.record_evidence("or-comp", NodeEvidence(
            "or-comp", "root", 1, (),
            (("independent", self.ref("p2-or:check:root")),
             ("compose", self.ref("p2-or:check:compose"))),
            (("pick", "fast"),),
        ))
        artifacts = (
            {"node_id": "fast", "port": "value", "artifact_ref": fast_art,
             "port_version": 1, "graph_revision": 1},
            {"node_id": "slow", "port": "value", "artifact_ref": slow_art,
             "port_version": 1, "graph_revision": 1},
        )
        original = {"obligation_id": "pick", "requirement": "Choose one verified alternative"}
        global_check = {"passed": True, "check_refs": (self.ref("p2-or:global"),)}
        with self.assertRaises(CompositionConflict) as rejected:
            l3.create_composition_order(
                task_id="or-comp", invocation_id="p2-or-missing-credential",
                artifacts=artifacts, original_obligations=(original,),
                global_verification=global_check,
            )
        self.assertEqual(rejected.exception.conflict_type, "selection_rejected")

        graph = queue.graphs.load("or-comp")
        root_node = next(node for node in graph.nodes if node.node_id == "root")
        obligation = root_node.obligations[0]
        result = or_selection.resolve_selection(
            graph, root_node, obligation, run_id="run",
            resource_profiles={
                "fast": {"cost": 1, "latency": 2},
                "slow": {"cost": 2, "latency": 1},
            },
            read=self.store.read,
        )
        credential = result["credential"]
        credential_ref = or_selection.store_selection(
            self.store, run_id="run", graph=graph, node=root_node,
            obligation=obligation, credential=credential,
        )
        order = l3.create_composition_order(
            task_id="or-comp", invocation_id="p2-or-with-credential",
            artifacts=artifacts, original_obligations=(original,),
            global_verification=global_check,
        )
        self.assertTrue(order["root_closed"])
        self.assertTrue(order["root_business_pass"])
        self.assertEqual(set(order["contributions"]["nodes"]), {"root", "fast", "slow"})
        self.assertEqual(order["node_inputs"]["root"]["incoming"], slow_art)

        credential_path = self.store.root / "artifacts" / (credential_ref + ".json")
        credential_path.write_text(canonical({
            **credential, "basis": {**credential["basis"], "rule": "tampered"},
        }))
        with self.assertRaises(CompositionConflict) as tampered:
            l3.create_composition_order(
                task_id="or-comp", invocation_id="p2-or-tampered-credential",
                artifacts=artifacts, original_obligations=(original,),
                global_verification=global_check,
            )
        self.assertEqual(tampered.exception.conflict_type, "selection_rejected")

    def test_sqlite_reopen_restores_l3_records_and_invocations_are_idempotent(self):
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
            invocation_id="legacy-invoke", candidate_id="legacy-candidate",
            revision="legacy",
            source_evidence={"source_ref": "source", "review_ref": "review",
                             "authority": "reviewed"},
        )
        queue, rounds, l3 = self._stack(pipeline_graph())
        work_a = self._claim(l3, "a", invocation="inv-a")
        impl_a = {
            "writes": ("region:a",), "patch_refs": (self.ref("patch:a:1"),),
            "artifact_refs": (self.ref("artifact:a:value"),),
            "local_checks": {"independent": self.ref("local:pass:a")}, "local_passed": True,
            "tokens_used": 11,
        }
        done_a = l3.submit_implementation(work_a["work_item_id"], impl_a)
        queue.record_evidence(
            "task", self._evidence("a", outputs=(("value", self.ref("artifact:a:value")),)),
        )
        work_b = self._claim(l3, "b", invocation="inv-b")
        fail_impl_b = {
            "writes": ("region:b",), "patch_refs": (self.ref("patch:b:failed"),),
            "local_checks": {"independent": self.ref("local:fail:b")}, "local_passed": False,
            "failure_class": "behavior",
            "failure_evidence_refs": (self.ref("validator:fail:b"),),
            "responsible_node_id": "b", "tokens_used": 5,
        }
        failed_b = l3.submit_implementation(work_b["work_item_id"], fail_impl_b)

        queue.create_graph("ready", pipeline_graph())
        work_r1 = self._claim(l3, "a", task_id="ready", invocation="inv-ready-a")
        self._pass(l3, work_r1, artifact=self.ref("artifact:a:value"))
        queue.record_evidence(
            "ready",
            self._evidence("a", outputs=(("value", self.ref("artifact:a:value")),),
                           task_id="ready"),
        )
        work_r2 = self._claim(l3, "b", task_id="ready", invocation="inv-ready-b")
        self._pass(l3, work_r2, artifact=self.ref("artifact:b:value"))
        artifacts_ready = (
            {"node_id": "a", "port": "value", "artifact_ref": self.ref("artifact:a:value"),
             "port_version": 1, "graph_revision": 1},
            {"node_id": "b", "port": "value", "artifact_ref": self.ref("artifact:b:value"),
             "port_version": 1, "graph_revision": 1},
        )
        order = l3.create_composition_order(
            task_id="ready", invocation_id="comp-ready", graph_revision=1,
            artifacts=artifacts_ready,
            original_obligations=({"obligation_id": "all", "requirement": "Complete all"},),
            global_verification={"passed": True, "check_refs": (self.ref("global:2"),)},
        )

        existing_tables = (
            "role_work", "node_graph_revisions", "node_graph_evidence",
            "node_queue_nodes", "node_queue_work", "node_queue_events",
            "node_round_task_budgets", "node_round_nodes", "node_round_items",
            "node_round_events",
        )
        with closing(self.store.connect()) as db:
            schemas_before = {
                name: db.execute(
                    "SELECT sql FROM sqlite_master WHERE name=?", (name,),
                ).fetchone()
                for name in existing_tables
            }
            rows_before = {
                name: db.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()
                for name in existing_tables
            }
            l3_tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name LIKE 'l3_comp_%'",
                )
            }
        self.assertTrue({
            "l3_comp_work", "l3_comp_flows",
            "l3_comp_orders", "l3_comp_events",
        }.issubset(l3_tables))

        reopened_store = Store(self.directory)
        reopened_queue = NodeQueue(reopened_store, run_id="run")
        reopened_rounds = NodeRounds(
            reopened_store, run_id="run",
            budget=RoundBudget(999, 999_999, 99, 99), queue=reopened_queue,
        )
        reopened = L3Composition(
            reopened_store, run_id="run",
            queue=reopened_queue, rounds=reopened_rounds,
        )
        self.assertEqual(reopened.get_work(done_a["work_item_id"]), done_a)
        self.assertEqual(reopened.get_work(failed_b["work_item_id"]), failed_b)
        self.assertEqual(reopened.flowbacks("task"), l3.flowbacks("task"))
        self.assertEqual(reopened.orders("ready"), [order])
        self.assertEqual(
            L3Composition(reopened_store, run_id="run").orders("ready"), [order],
        )

        same_claim = reopened.claim_implementation(
            worker="l3-worker", task_id="task", node_id="a", invocation_id="inv-a",
            behavior_ref=self.ref("behavior:a"), behavior_verified=True,
            behavior_evidence_refs=(self.ref("ver:behavior:a"),),
            authorization=L3Authorization(
                "auth:task:a", reads=("source",), writes=("region:a",),
            ),
        )
        self.assertEqual(same_claim, done_a)
        with self.assertRaisesRegex(L3InvocationConflict, "different payload"):
            reopened.claim_implementation(
                worker="other-worker", task_id="task", node_id="a",
                invocation_id="inv-a", behavior_ref=self.ref("behavior:a"),
                behavior_verified=True,
                behavior_evidence_refs=(self.ref("ver:behavior:a"),),
                authorization=L3Authorization(
                    "auth:task:a", reads=("source",), writes=("region:a",),
                ),
            )
        self.assertEqual(
            reopened.submit_implementation(work_a["work_item_id"], impl_a), done_a,
        )
        self.assertEqual(
            reopened.submit_implementation(work_b["work_item_id"], fail_impl_b),
            failed_b,
        )
        self.assertEqual(len(reopened.works("task")), 2)
        self.assertEqual(len(reopened.flowbacks("task")), 1)
        self.assertEqual(len(reopened_rounds.rounds("task")), 2)
        with self.assertRaisesRegex(L3InvocationConflict, "already finalized"):
            reopened.submit_implementation(
                work_a["work_item_id"],
                {**impl_a, "patch_refs": (self.ref("patch:a:conflict"),)},
            )
        replayed_order = reopened.create_composition_order(
            task_id="ready", invocation_id="comp-ready", graph_revision=1,
            artifacts=artifacts_ready,
            original_obligations=({"obligation_id": "all", "requirement": "Complete all"},),
            global_verification={"passed": True, "check_refs": (self.ref("global:2"),)},
        )
        self.assertEqual(replayed_order, order)
        self.assertEqual(len(reopened.orders("ready")), 1)
        with self.assertRaisesRegex(L3InvocationConflict, "different payload"):
            reopened.create_composition_order(
                task_id="ready", invocation_id="comp-ready", graph_revision=1,
                artifacts=artifacts_ready,
                global_verification={"passed": False, "check_refs": (self.ref("global:2"),)},
            )
        for record in (
            same_claim,
            reopened.get_work(failed_b["work_item_id"]),
            reopened.get_flowback(failed_b["flowback_id"]),
            replayed_order,
        ):
            self.assertFalse(record["training_eligible"])
            self.assertFalse(record["production_enabled"])

        with closing(self.store.connect()) as db:
            schemas_after = {
                name: db.execute(
                    "SELECT sql FROM sqlite_master WHERE name=?", (name,),
                ).fetchone()
                for name in existing_tables
            }
            rows_after = {
                name: db.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()
                for name in existing_tables
            }
        self.assertEqual(schemas_after, schemas_before)
        self.assertEqual(rows_after, rows_before)
        self.assertEqual(role_queue.get("job"), role_before)
        with closing(self.store.connect()) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "UPDATE l3_comp_work SET status='FAILED' WHERE work_item_id=?",
                    (done_a["work_item_id"],),
                )
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "DELETE FROM l3_comp_flows WHERE flowback_id=?",
                    (failed_b["flowback_id"],),
                )
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "UPDATE l3_comp_orders SET status='FAIL' WHERE order_id=?",
                    (order["order_id"],),
                )
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "UPDATE l3_comp_events SET event='REWRITTEN' "
                    "WHERE event_id=(SELECT MIN(event_id) FROM l3_comp_events)",
                )
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "DELETE FROM l3_comp_events "
                    "WHERE event_id=(SELECT MIN(event_id) FROM l3_comp_events)",
                )


    def test_failed_claim_reclaim_boundary_and_cancel_semantics(self):
        queue, rounds, l3 = self._stack(solo_graph(), max_claims=2)
        first = self._claim(l3, "leaf", invocation="inv-1")
        fail_ref = self.ref("validator:fail:leaf:1")
        failed = self._fail(
            l3, first, failure_class="behavior", evidence=(fail_ref,),
        )
        self.assertEqual(failed["status"], "FAILED")
        self.assertEqual(l3.works("task", "leaf"), [failed])

        second = self._claim(l3, "leaf", invocation="inv-2")
        self.assertNotEqual(second["work_item_id"], first["work_item_id"])
        implementation = {
            "writes": ("region:leaf",),
            "patch_refs": (self.ref("patch:leaf:2"),),
            "artifact_refs": (self.ref("artifact:leaf:2"),),
            "local_checks": {"independent": self.ref("local:pass:leaf:2")},
            "local_passed": True,
        }
        # Round 2+ L3 results must cite a real prior-round change cause.
        with self.assertRaises(RoundCauseRejected):
            l3.submit_implementation(second["work_item_id"], implementation)
        self.assertEqual(l3.get_work(second["work_item_id"])["status"], "CLAIMED")
        self.assertEqual(len(rounds.rounds("task", "leaf")), 1)
        done = l3.submit_implementation(
            second["work_item_id"], implementation,
            change_kind="independent_failure", change_ref=fail_ref,
            feedback_ref=fail_ref,
        )
        self.assertEqual((done["status"], done["local_verification"]), ("DONE", "PASS"))
        history = rounds.rounds("task", "leaf")
        self.assertEqual([row["role"] for row in history], ["L3", "L3"])
        self.assertEqual([row["round"] for row in history], [1, 2])
        self.assertEqual(history[1]["feedback_ref"], fail_ref)
        self.assertEqual(l3.works("task", "leaf"), [failed, done])

        # max_claims=2 is exhausted exactly after the second claim.
        with self.assertRaisesRegex(L3EligibilityRejected, "claim budget exhausted") as exhausted:
            self._claim(l3, "leaf", invocation="inv-3")
        self.assertEqual(exhausted.exception.detail["claim_count"], 2)
        self.assertEqual(exhausted.exception.detail["max_claims"], 2)
        self.assertEqual(len(l3.works("task", "leaf")), 2)
        self.assertEqual(l3.events("task")[-1]["event"], "L3_REJECTED")

        # Cancellation settles an unimplemented claim without invented evidence.
        queue.create_graph("cancel-task", solo_graph())
        cancelled_claim = self._claim(
            l3, "leaf", task_id="cancel-task", invocation="inv-cancel",
        )
        l3.cancel_implementation(cancelled_claim["work_item_id"], reason="stop requested")
        cancelled = l3.get_work(cancelled_claim["work_item_id"])
        self.assertEqual(cancelled["status"], "FAILED")
        self.assertIsNone(cancelled["local_verification"])
        self.assertIsNone(cancelled["flowback_id"])
        self.assertEqual(cancelled["error"], "stop requested")
        self.assertEqual(rounds.rounds("cancel-task", "leaf"), [])
        self.assertEqual(l3.flowbacks("cancel-task"), [])
        self.assertTrue(any(
            event["event"] == "L3_CANCELLED" for event in l3.events("cancel-task", "leaf")
        ))
        with self.assertRaisesRegex(L3InvocationConflict, "already finalized"):
            l3.submit_implementation(cancelled_claim["work_item_id"], {
                "writes": ("region:leaf",), "patch_refs": (self.ref("patch:cancel"),),
                "local_checks": {"independent": self.ref("local:cancel")}, "local_passed": True,
            })
        self.assertEqual(l3.get_work(cancelled_claim["work_item_id"])["status"], "FAILED")
        with self.assertRaises(ValueError):
            l3.cancel_implementation(cancelled_claim["work_item_id"], reason="again")
        with self.assertRaises(ValueError):
            l3.cancel_implementation("l3-work:missing", reason="missing")
        with self.assertRaises(ValueError):
            l3.cancel_implementation(second["work_item_id"], reason="done")
        retry = self._claim(l3, "leaf", task_id="cancel-task", invocation="inv-cancel-2")
        self.assertEqual(retry["status"], "CLAIMED")

    def test_claim_concurrent_replay_and_cross_task_invocation_conflict(self):
        queue, rounds, l3 = self._stack(solo_graph())
        auth = L3Authorization("auth:leaf", reads=("source",), writes=("region:leaf",))

        def claim():
            return l3.claim_implementation(
                worker="worker", task_id="task", node_id="leaf",
                invocation_id="shared-invocation", behavior_ref=self.ref("behavior:leaf"),
                behavior_verified=True,
                behavior_evidence_refs=(self.ref("ver:behavior:leaf"),),
                authorization=auth,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(claim), pool.submit(claim)]
            first, second = (job.result() for job in jobs)
        self.assertEqual(first, second)
        self.assertEqual(len(l3.works("task")), 1)
        self.assertEqual(len([event for event in l3.events("task")
                              if event["event"] == "L3_CLAIMED"]), 1)

        with self.assertRaisesRegex(L3EligibilityRejected, "already has claimed"):
            self._claim(l3, "leaf", invocation="other-invocation")

        queue.create_graph("other-task", solo_graph())
        with self.assertRaisesRegex(L3InvocationConflict, "different payload"):
            l3.claim_implementation(
                worker="worker", task_id="other-task", node_id="leaf",
                invocation_id="shared-invocation", behavior_ref=self.ref("behavior:leaf"),
                behavior_verified=True,
                behavior_evidence_refs=(self.ref("ver:behavior:leaf"),),
                authorization=L3Authorization(
                    "auth:other", reads=("source",), writes=("region:leaf",),
                ),
            )
        self.assertEqual(l3.works("other-task"), [])
        self.assertTrue(any(
            event["event"] == "INVOCATION_CONFLICT" for event in l3.events("other-task")
        ))

    def test_l3_submit_atomic_recovery_and_budget_exhaustion(self):
        queue, rounds, l3 = self._stack(solo_graph())
        work = self._claim(l3, "leaf", invocation="inv-atomic")
        implementation = {
            "writes": ("region:leaf",),
            "patch_refs": (self.ref("patch:leaf:atomic"),),
            "artifact_refs": (self.ref("artifact:leaf:atomic"),),
            "local_checks": {"independent": self.ref("local:atomic")},
            "local_passed": True,
            "tokens_used": 3,
        }
        original_log = l3._log_event

        def crash_after_round_commit(db, **kwargs):
            if kwargs.get("event") == "L3_COMPLETED":
                raise RuntimeError("simulated crash after node round commit")
            return original_log(db, **kwargs)

        with patch.object(l3, "_log_event", side_effect=crash_after_round_commit):
            with self.assertRaisesRegex(RuntimeError, "simulated crash"):
                l3.submit_implementation(work["work_item_id"], implementation)
        claimed = l3.get_work(work["work_item_id"])
        self.assertEqual(claimed["status"], "CLAIMED")
        self.assertIsNone(claimed["local_verification"])
        self.assertIsNone(claimed["round_work_item_id"])
        history = rounds.rounds("task", "leaf")
        self.assertEqual(history, [])
        self.assertIsNone(rounds.budget("task"))
        self.assertIsNone(queue.graphs.load("task").evidence_for("leaf"))

        recovered = l3.submit_implementation(work["work_item_id"], implementation)
        self.assertEqual((recovered["status"], recovered["local_verification"]),
                         ("DONE", "PASS"))
        history = rounds.rounds("task", "leaf")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["role"], "L3")
        self.assertEqual(recovered["round_work_item_id"], history[0]["work_item_id"])
        self.assertEqual(rounds.budget("task")["used_invocations"], 1)

        zero_queue, zero_rounds, zero_l3 = self._stack(
            solo_graph(), task_id="no-budget",
            budget=RoundBudget(0, 0, 8, 4),
        )
        zero_work = self._claim(
            zero_l3, "leaf", task_id="no-budget", invocation="inv-no-budget",
        )
        with self.assertRaises(RoundBudgetExceeded):
            zero_l3.submit_implementation(zero_work["work_item_id"], {
                **implementation, "patch_refs": (self.ref("patch:zero"),),
                "artifact_refs": (self.ref("artifact:zero"),),
            })
        still_claimed = zero_l3.get_work(zero_work["work_item_id"])
        self.assertEqual(still_claimed["status"], "CLAIMED")
        self.assertIsNone(still_claimed["local_verification"])
        self.assertIsNone(still_claimed["flowback_id"])
        self.assertEqual(zero_rounds.rounds("no-budget"), [])
        self.assertEqual(zero_l3.flowbacks("no-budget"), [])
        self.assertIsNone(zero_queue.graphs.load("no-budget").evidence_for("leaf"))
        self.assertEqual(zero_rounds.budget("no-budget")["status"], "STOPPED_BUDGET")

    def test_l3_input_boundaries_authorization_and_role_eligibility(self):
        with self.assertRaises(ValueError):
            L3Composition(self.store, run_id=" ")
        for bad in (0, -1, True, 2.0):
            with self.subTest(max_claims=bad), self.assertRaises(ValueError):
                L3Composition(self.store, run_id="run", max_claims=bad)
        other_queue = NodeQueue(self.store, run_id="other", max_claims=10)
        with self.assertRaisesRegex(ValueError, "queue run_id mismatch"):
            L3Composition(self.store, run_id="run", queue=other_queue)
        other_rounds = NodeRounds(
            self.store, run_id="other", budget=RoundBudget(1, 1, 1, 1),
        )
        with self.assertRaisesRegex(ValueError, "rounds run_id mismatch"):
            L3Composition(self.store, run_id="run", rounds=other_rounds)

        with self.assertRaises(ValueError):
            L3Authorization("")
        with self.assertRaisesRegex(ValueError, "collection"):
            L3Authorization("auth", reads="source")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            L3Authorization("auth", writes=("region:x", "region:x"))
        with self.assertRaises(ValueError):
            L3Authorization("auth", writes=(" ",))
        authorization = L3Authorization(
            "auth", reads=("z", "a"), writes=("r2", "r1"),
        )
        self.assertEqual(authorization.reads, ("a", "z"))
        self.assertEqual(authorization.writes, ("r1", "r2"))
        queue, rounds, l3 = self._stack(solo_graph())
        with self.assertRaisesRegex(L3AuthorizationRejected, "does not cover node scope"):
            self._claim(l3, "leaf", reads=("other",), invocation="inv-read-gap")
        self.assertEqual(l3.works("task"), [])

        for field, bad in (
            ("worker", " "), ("task_id", " "), ("node_id", " "),
            ("invocation_id", " "), ("behavior_ref", " "),
        ):
            kwargs = dict(
                worker="worker", task_id="task", node_id="leaf",
                invocation_id="inv-bad", behavior_ref=self.ref("behavior:leaf"),
                behavior_verified=True,
                behavior_evidence_refs=("ver",), authorization=authorization,
            )
            kwargs[field] = bad
            with self.subTest(field=field), self.assertRaises(ValueError):
                l3.claim_implementation(**kwargs)
        with self.assertRaisesRegex(ValueError, "explicit true or false"):
            self._claim(l3, "leaf", behavior_verified="yes", invocation="inv-bool")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self._claim(l3, "leaf", evidence_refs=("ver", "ver"),
                        invocation="inv-dup")
        for bad in (0, -1, True):
            with self.subTest(expected_graph_revision=bad), self.assertRaises(ValueError):
                l3.claim_implementation(
                    worker="worker", task_id="task", node_id="leaf",
                    invocation_id="inv-rev", behavior_ref=self.ref("behavior:leaf"),
                    behavior_verified=True,
                    behavior_evidence_refs=("ver",), authorization=authorization,
                    expected_graph_revision=bad,
                )
        with self.assertRaisesRegex(L3EligibilityRejected, "graph revision does not match"):
            l3.claim_implementation(
                worker="worker", task_id="task", node_id="leaf",
                invocation_id="inv-rev", behavior_ref=self.ref("behavior:leaf"),
                behavior_verified=True,
                behavior_evidence_refs=("ver",), authorization=authorization,
                expected_graph_revision=2,
            )
        self.assertEqual(l3.works("task"), [])

        queue.create_graph("accepted", solo_graph())
        accepted = self._claim(
            l3, "leaf", task_id="accepted", invocation="inv-accepted",
            reads=("source", "extra"), writes=("region:leaf", "extra"),
        )
        self.assertEqual(accepted["authorized_reads"], ("extra", "source"))
        self.assertEqual(accepted["authorized_writes"], ("extra", "region:leaf"))
        queue.create_graph("exact", solo_graph())
        exact = l3.claim_implementation(
            worker="worker", task_id="exact", node_id="leaf",
            invocation_id="inv-exact", behavior_ref=self.ref("behavior:leaf"),
            behavior_verified=True, behavior_evidence_refs=("ver",),
            authorization=L3Authorization(
                "auth", reads=("source",), writes=("region:leaf",),
            ),
            expected_graph_revision=1,
        )
        self.assertEqual(exact["status"], "CLAIMED")

        queue.create_graph("already", solo_graph())
        queue.record_evidence(
            "already",
            NodeEvidence("already", "leaf", 1, (("value", self.ref("artifact:leaf:v")),),
                         (("independent", "check:already"),), ()),
        )
        with self.assertRaisesRegex(L3EligibilityRejected, "already verified"):
            l3.claim_implementation(
                worker="worker", task_id="already", node_id="leaf",
                invocation_id="inv-already", behavior_ref=self.ref("behavior:leaf"),
                behavior_verified=True, behavior_evidence_refs=("ver",),
                authorization=L3Authorization(
                    "auth", reads=("source",), writes=("region:leaf",),
                ),
            )
        non_atomic_node = Node(
            "root", "Non-atomic root", Scope(("source",), ()),
            ("independent",), COMPOSITE,
        )
        queue.create_graph("non-atomic", (non_atomic_node,))
        with self.assertRaisesRegex(L3EligibilityRejected, "not atomic enough"):
            l3.claim_implementation(
                worker="worker", task_id="non-atomic", node_id="root",
                invocation_id="inv-non-atomic", behavior_ref=self.ref("behavior:root"),
                behavior_verified=True, behavior_evidence_refs=("ver",),
                authorization=L3Authorization(
                    "auth", reads=("source",), writes=(),
                ),
            )

    def test_submit_and_composition_argument_equivalence_classes(self):
        queue, rounds, l3 = self._stack(solo_graph(), task_id="submit")
        work = self._claim(l3, "leaf", task_id="submit", invocation="inv-submit")
        base = {
            "writes": ("region:leaf",),
            "patch_refs": (self.ref("patch:leaf"),),
            "local_checks": {"independent": self.ref("local:leaf")},
            "local_passed": True,
        }
        with self.assertRaisesRegex(ValueError, "mapping"):
            l3.submit_implementation(work["work_item_id"], [])
        with self.assertRaises(ValueError):
            l3.submit_implementation("", base)
        with self.assertRaises(ValueError):
            l3.submit_implementation(work["work_item_id"], base, change_kind=" ")
        for extra, error in (
            ({"meta": {"contract": "mutated"}}, L3ContractMutationRejected),
            ({"meta": {"final_code": "whole"}}, CompositionRewriteRejected),
            ({"writes": ("region:leaf", "region:leaf")}, ValueError),
            ({"writes": ()}, L3AuthorizationRejected),
            ({"patch_refs": (), "artifact_refs": ()}, ValueError),
            ({"local_checks": {}}, ValueError),
            ({"local_passed": "true"}, ValueError),
            ({"tokens_used": -1}, ValueError),
            ({"tokens_used": True}, ValueError),
            ({"candidate_id": " "}, ValueError),
            ({"reason": " "}, ValueError),
            ({"failure_class": "behavior"}, ValueError),
        ):
            payload = {**base, **extra}
            with self.subTest(extra=extra), self.assertRaises(error):
                l3.submit_implementation(work["work_item_id"], payload)
        self.assertEqual(l3.get_work(work["work_item_id"])["status"], "CLAIMED")
        self.assertEqual(rounds.rounds("submit"), [])

        done = l3.submit_implementation(work["work_item_id"], {
            "writes": ("region:leaf",),
            "artifact_refs": (self.ref("artifact:leaf:v"),),
            "local_checks": {"independent": self.ref("local:leaf")},
            "local_passed": True,
            "tokens_used": 0,
        })
        self.assertEqual((done["status"], done["local_verification"]), ("DONE", "PASS"))
        self.assertEqual(done["patch_refs"], ())
        self.assertEqual(done["artifact_refs"], (self.ref("artifact:leaf:v"),))
        history = rounds.rounds("submit", "leaf")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["output_refs"], (self.ref("artifact:leaf:v"),))
        self.assertEqual(history[0]["tokens_used"], 0)

        invalid_calls = (
            dict(task_id=" ", invocation_id="c", artifacts=()),
            dict(task_id="submit", invocation_id=" ", artifacts=()),
            dict(task_id="submit", invocation_id="c", artifacts="bad"),
            dict(task_id="submit", invocation_id="c", artifacts=(), graph_revision=0),
            dict(task_id="submit", invocation_id="c", artifacts=(), graph_revision=True),
            dict(task_id="submit", invocation_id="c",
                 artifacts=({"node_id": "leaf", "port": "value"},)),
            dict(task_id="submit", invocation_id="c",
                 artifacts=({"node_id": "leaf", "port": "value",
                             "artifact_ref": "a", "extra": 1},)),
            dict(task_id="submit", invocation_id="c",
                 artifacts=({"node_id": "leaf", "port": "value",
                             "artifact_ref": "a", "port_version": 0},)),
            dict(task_id="submit", invocation_id="c",
                 artifacts=({"node_id": "leaf", "port": "value",
                             "artifact_ref": "a", "port_version": True},)),
            dict(task_id="submit", invocation_id="c",
                 artifacts=({"node_id": "leaf", "port": "value",
                             "artifact_ref": "a", "reads": "source"},)),
            dict(task_id="submit", invocation_id="c",
                 artifacts=({"node_id": "leaf", "port": "value",
                             "artifact_ref": "a", "reads": ("r", "r")},)),
            dict(task_id="submit", invocation_id="c", artifacts=(),
                 global_verification=[]),
            dict(task_id="submit", invocation_id="c", artifacts=(),
                 global_verification={"passed": "true", "check_refs": ("g",)}),
            dict(task_id="submit", invocation_id="c", artifacts=(),
                 global_verification={"passed": True, "check_refs": ()}),
            dict(task_id="submit", invocation_id="c", artifacts=(),
                 global_verification={"passed": True, "check_refs": ("g",),
                                      "extra": 1}),
            dict(task_id="submit", invocation_id="c", artifacts=(),
                 original_obligations="Complete"),
            dict(task_id="submit", invocation_id="c", artifacts=(),
                 original_obligations=({"obligation_id": None, "requirement": None},)),
            dict(task_id="submit", invocation_id="c", artifacts=(),
                 original_obligations=({"requirement": "x", "extra": 1},)),
            dict(task_id="submit", invocation_id="c", artifacts=(),
                 extra_inputs="bad"),
        )
        for kwargs in invalid_calls:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                l3.create_composition_order(**kwargs)
        self.assertEqual(l3.orders("submit"), [])
        self.assertIsNone(l3.get_order_by_invocation("c"))

    def test_read_l2_failure_projection_redacts_private_oracle_and_rejects_stale_bindings(self):
        queue, rounds, l3 = self._stack(solo_graph(), task_id="redact")
        work = self._claim(l3, "leaf", task_id="redact", invocation="inv-redact")
        evidence_ref = self.store.artifact({
            "observed": 11, "expected": 999,
            "sealed_oracle": "PRIVATE_SECRET",
            "nested": {"oracle_value": "TOKEN123"},
        })
        failed = l3.submit_implementation(work["work_item_id"], {
            "writes": ("region:leaf",), "patch_refs": (self.ref("patch:redact"),),
            "local_checks": {"independent": self.ref("local:redact")}, "local_passed": False,
            "failure_class": "behavior", "failure_evidence_refs": (evidence_ref,),
            "responsible_node_id": "leaf",
        })
        graph = queue.graphs.load("redact")
        node = next(item for item in graph.nodes if item.node_id == "leaf")
        round_item = rounds.get(failed["round_work_item_id"])
        with closing(self.store.connect()) as db:
            resolved = read_l2_failure(db, self.store, graph, node, round_item, evidence_ref)
        self.assertEqual(resolved["ref"], evidence_ref)
        self.assertEqual(resolved["independent_failure"]["verdict"], "FAIL")
        self.assertEqual(resolved["independent_failure"]["work_item_id"], work["work_item_id"])
        self.assertEqual(resolved["independent_failure"]["flowback_id"], failed["flowback_id"])
        self.assertEqual(resolved["independent_failure"]["round_work_item_id"],
                         failed["round_work_item_id"])
        self.assertEqual(resolved["independent_failure"]["facts"], {"observed": 11})
        self.assertNotIn("PRIVATE_SECRET", str(resolved))
        with closing(self.store.connect()) as db:
            opaque = read_l2_failure(
                db, self.store, graph, node, round_item, evidence_ref, opaque_ref=True,
            )
        self.assertTrue(opaque["ref"].startswith("l3-feedback:"))
        self.assertNotEqual(opaque["ref"], evidence_ref)
        self.assertEqual(opaque["independent_failure"]["facts"], {"observed": 11})

        self.assertEqual(public_failure_observation(None), {})
        self.assertEqual(public_failure_observation({"observed": [1, 2]}), {})
        self.assertEqual(public_failure_observation({"observed": 11, "expected": 11}), {})
        self.assertEqual(
            public_failure_observation({"observed": "val: SECRET", "sealed": "SECRET"}), {},
        )
        self.assertEqual(
            public_failure_observation({"observed": 11, "expected": 12}), {"observed": 11},
        )
        self.assertTrue(contains_private_failure_value("x SECRET y", {"sealed_oracle": "SECRET"}))
        self.assertFalse(contains_private_failure_value(1, {"expected": True}))

        wrong_ref = self.store.artifact({"observed": 11})
        with closing(self.store.connect()) as db:
            with self.assertRaisesRegex(L3FlowbackRejected, "not bound to the preceding"):
                read_l2_failure(db, self.store, graph, node, round_item, wrong_ref)
            with self.assertRaisesRegex(L3FlowbackRejected, "not bound to the preceding"):
                read_l2_failure(
                    db, self.store, graph, node,
                    {**round_item, "state_ref": "l3:wrong:FAIL"}, evidence_ref,
                )
        revised = queue.graphs.revise(
            "redact", graph.nodes, expected_revision=graph.revision, invalidate=("leaf",),
        )
        revised_node = next(item for item in revised.nodes if item.node_id == "leaf")
        with closing(self.store.connect()) as db:
            with self.assertRaisesRegex(L3FlowbackRejected, "current graph and node version"):
                read_l2_failure(db, self.store, revised, revised_node, round_item, evidence_ref)

        queue.create_graph("whole", solo_graph())
        whole_work = self._claim(l3, "leaf", task_id="whole", invocation="inv-whole")
        whole_ref = self.store.artifact({"observed": 1, "final_code": "whole-task"})
        whole_failed = l3.submit_implementation(whole_work["work_item_id"], {
            "writes": ("region:leaf",), "patch_refs": (self.ref("patch:whole"),),
            "local_checks": {"independent": self.ref("local:whole")}, "local_passed": False,
            "failure_class": "behavior", "failure_evidence_refs": (whole_ref,),
            "responsible_node_id": "leaf",
        })
        whole_graph = queue.graphs.load("whole")
        whole_node = next(item for item in whole_graph.nodes if item.node_id == "leaf")
        with closing(self.store.connect()) as db:
            with self.assertRaisesRegex(L3FlowbackRejected, "whole-task content"):
                read_l2_failure(
                    db, self.store, whole_graph, whole_node,
                    rounds.get(whole_failed["round_work_item_id"]), whole_ref,
                )

        queue.create_graph("unreadable", solo_graph())
        unreadable_work = self._claim(
            l3, "leaf", task_id="unreadable", invocation="inv-unreadable",
        )
        unreadable_ref = self.ref("validator:unreadable")
        unreadable_failed = l3.submit_implementation(unreadable_work["work_item_id"], {
            "writes": ("region:leaf",), "patch_refs": (self.ref("patch:unreadable"),),
            "local_checks": {"independent": self.ref("local:unreadable")}, "local_passed": False,
            "failure_class": "behavior", "failure_evidence_refs": (unreadable_ref,),
            "responsible_node_id": "leaf",
        })
        unreadable_graph = queue.graphs.load("unreadable")
        unreadable_node = next(
            item for item in unreadable_graph.nodes if item.node_id == "leaf"
        )
        (self.store.root / "artifacts" / (unreadable_ref + ".json")).unlink()
        with closing(self.store.connect()) as db:
            with self.assertRaisesRegex(L3FlowbackRejected, "unreadable RD-06 failure evidence"):
                read_l2_failure(
                    db, self.store, unreadable_graph, unreadable_node,
                    rounds.get(unreadable_failed["round_work_item_id"]), unreadable_ref,
                )

        with TemporaryDirectory() as other_directory:
            other_store = Store(other_directory)
            standalone = NodeGraph("standalone", (leaf("leaf", None),))
            with closing(other_store.connect()) as db:
                with self.assertRaisesRegex(L3FlowbackRejected, "missing RD-06 failure source"):
                    read_l2_failure(
                        db, other_store, standalone, standalone.nodes[0],
                        {"graph_revision": 1, "node_version": 1}, "any-ref",
                    )

    def test_composition_conflict_classes_and_scope_wiring(self):
        queue, rounds, l3 = self._accepted_pipeline()
        a_artifact = {
            "node_id": "a", "port": "value", "artifact_ref": self.ref("artifact:a:value"),
            "port_version": 1, "graph_revision": 1,
        }
        b_artifact = {
            "node_id": "b", "port": "value", "artifact_ref": self.ref("artifact:b:value"),
            "port_version": 1, "graph_revision": 1,
        }
        with self.assertRaises(CompositionConflict) as unknown_node:
            l3.create_composition_order(
                task_id="task", invocation_id="conf-unknown-node",
                artifacts=({"node_id": "ghost", "port": "value", "artifact_ref": "x"},),
            )
        self.assertEqual(unknown_node.exception.conflict_type, "unknown_node")
        self.assertEqual(unknown_node.exception.responsible_node_id, "ghost")

        with self.assertRaises(CompositionConflict) as unknown_port:
            l3.create_composition_order(
                task_id="task", invocation_id="conf-unknown-port",
                artifacts=({"node_id": "a", "port": "other", "artifact_ref": "x"},),
            )
        self.assertEqual(unknown_port.exception.conflict_type, "unknown_port")
        self.assertEqual(unknown_port.exception.responsible_node_id, "a")

        with self.assertRaises(CompositionConflict) as duplicate:
            l3.create_composition_order(
                task_id="task", invocation_id="conf-duplicate",
                artifacts=(
                    a_artifact,
                    {**a_artifact, "artifact_ref": self.ref("artifact:a:other")},
                ),
            )
        self.assertEqual(duplicate.exception.conflict_type, "port_version")
        self.assertIn("conflicting artifacts", duplicate.exception.detail["reason"])

        with self.assertRaises(CompositionConflict) as unknown_responsible:
            l3.create_composition_order(
                task_id="task", invocation_id="conf-global-node",
                artifacts=(a_artifact, b_artifact),
                global_verification={
                    "passed": False, "check_refs": (self.ref("global:check"),),
                    "responsible_node_id": "ghost",
                },
            )
        self.assertEqual(unknown_responsible.exception.conflict_type, "unknown_node")
        self.assertEqual(unknown_responsible.exception.responsible_node_id, "ghost")

        with self.assertRaises(CompositionConflict) as outside_write:
            l3.create_composition_order(
                task_id="task", invocation_id="conf-output-write",
                artifacts=({**a_artifact, "writes": ["region:outside"]}, b_artifact),
            )
        self.assertEqual(outside_write.exception.conflict_type, "scope_overlap")
        self.assertEqual(outside_write.exception.responsible_node_id, "a")
        self.assertEqual(outside_write.exception.detail["outside_writes"], ["region:outside"])

        queue.create_graph("noout", solo_graph())
        noout_work = self._claim(l3, "leaf", task_id="noout", invocation="inv-noout")
        self._pass(l3, noout_work, artifact=self.ref("artifact:leaf:value"))
        with self.assertRaises(CompositionConflict) as missing_output:
            l3.create_composition_order(
                task_id="noout", invocation_id="conf-noout", artifacts=(),
            )
        self.assertEqual(missing_output.exception.conflict_type, "missing_input_artifact")
        self.assertEqual(missing_output.exception.responsible_node_id, "leaf")
        self.assertEqual(missing_output.exception.detail["producer_id"], "leaf")
        self.assertEqual(missing_output.exception.detail["output_port"], "value")

        def scope_graph(*, wired):
            x = leaf(
                "x", "root", reads=("source",), writes=("region:shared",),
                outputs=(VALUE,),
            )
            y = leaf(
                "y", "root", reads=("source", "region:shared"),
                writes=("region:y",), outputs=(VALUE,),
                inputs=(INCOMING,) if wired else (),
                dependencies=(Dependency("x", "value", "incoming"),) if wired else (),
            )
            root = composite(
                "root", ("x", "y"), reads=("source", "region:shared"),
                writes=("region:shared", "region:y"),
            )
            return (root, x, y)

        for task_name, wired in (("unwired", False), ("wired", True)):
            queue.create_graph(task_name, scope_graph(wired=wired))
            x_work = self._claim(
                l3, "x", task_id=task_name, invocation=f"{task_name}-x",
                writes=("region:shared",),
            )
            self._pass(
                l3, x_work, writes=("region:shared",),
                artifact=self.ref("artifact:x:value"),
            )
            if wired:
                queue.record_evidence(task_name, self._evidence(
                    "x", outputs=(("value", self.ref("artifact:x:value")),), task_id=task_name,
                ))
            y_work = self._claim(
                l3, "y", task_id=task_name, invocation=f"{task_name}-y",
                reads=("source", "region:shared"), writes=("region:y",),
            )
            self._pass(l3, y_work, writes=("region:y",), artifact=self.ref("artifact:y:value"))
            artifacts = (
                {"node_id": "x", "port": "value", "artifact_ref": self.ref("artifact:x:value"),
                 "port_version": 1, "graph_revision": 1},
                {"node_id": "y", "port": "value", "artifact_ref": self.ref("artifact:y:value"),
                 "port_version": 1, "graph_revision": 1},
            )
            if wired:
                order = l3.create_composition_order(
                    task_id=task_name, invocation_id=f"{task_name}-order",
                    artifacts=artifacts,
                )
                self.assertEqual(order["status"], "UNKNOWN")
                self.assertEqual(order["bindings"], [{
                    "producer_id": "x", "output_port": "value",
                    "input_port": "incoming", "consumer_id": "y",
                    "artifact_ref": self.ref("artifact:x:value"),
                    "port_version": 1, "graph_revision": 1,
                }])
                self.assertEqual(
                    order["node_inputs"], {"y": {"incoming": self.ref("artifact:x:value")}},
                )
                self.assertIn("region:shared", order["scopes"]["y"]["reads"])
            else:
                with self.assertRaises(CompositionConflict) as unwired:
                    l3.create_composition_order(
                        task_id=task_name, invocation_id=f"{task_name}-order",
                        artifacts=artifacts,
                    )
                self.assertEqual(unwired.exception.conflict_type, "scope_overlap")
                self.assertEqual(unwired.exception.responsible_node_id, "x")
                self.assertEqual(unwired.exception.responsible_nodes, ("x", "y"))
                self.assertEqual(unwired.exception.detail["writer_id"], "x")
                self.assertEqual(unwired.exception.detail["reader_id"], "y")
                self.assertEqual(unwired.exception.detail["resource"], ["region:shared"])

    def test_storage_constraints_keep_training_and_production_closed(self):
        queue, rounds, l3 = self._accepted_pipeline()
        queue.record_evidence(
            "task", self._evidence("b", outputs=(("value", self.ref("artifact:b:value")),)),
        )
        queue.record_evidence(
            "task", self._evidence("root", checks=("independent", "compose")),
        )
        failed_order = l3.create_composition_order(
            task_id="task", invocation_id="comp-fail",
            artifacts=self._artifacts_a_b(),
            original_obligations=({"obligation_id": "all", "requirement": "Complete all"},),
            global_verification={
                "passed": False, "check_refs": (self.ref("global:fail"),),
                "responsible_node_id": "b",
            },
        )
        self.assertEqual(failed_order["status"], "FAIL")
        self.assertIsNotNone(failed_order["flowback_id"])
        self.assertFalse(failed_order["training_eligible"])
        self.assertFalse(failed_order["production_enabled"])
        flowback = l3.get_flowback(failed_order["flowback_id"])
        self.assertFalse(flowback["training_eligible"])
        self.assertFalse(flowback["production_enabled"])

        with closing(self.store.connect()) as db:
            work_row = db.execute(
                f"SELECT {', '.join(WORK_COLUMNS)} FROM l3_comp_work "
                "WHERE task_id='task' AND status='DONE' LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(work_row)
            work_base = dict(zip(WORK_COLUMNS, work_row))
            flow_row = db.execute(
                f"SELECT {', '.join(FLOW_COLUMNS)} FROM l3_comp_flows "
                "WHERE task_id='task' AND work_item_id IS NULL LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(flow_row)
            flow_base = dict(zip(FLOW_COLUMNS, flow_row))
            order_row = db.execute(
                f"SELECT {', '.join(ORDER_COLUMNS)} FROM l3_comp_orders "
                "WHERE task_id='task' LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(order_row)
            order_base = dict(zip(ORDER_COLUMNS, order_row))
            cases = (
                ("l3_comp_work", WORK_COLUMNS, work_base,
                 {"work_item_id": "clone-work-training",
                  "invocation_id": "clone-work-training-inv"},
                 "training_eligible"),
                ("l3_comp_work", WORK_COLUMNS, work_base,
                 {"work_item_id": "clone-work-production",
                  "invocation_id": "clone-work-production-inv"},
                 "production_enabled"),
                ("l3_comp_flows", FLOW_COLUMNS, flow_base,
                 {"flowback_id": "clone-flow-training"}, "training_eligible"),
                ("l3_comp_flows", FLOW_COLUMNS, flow_base,
                 {"flowback_id": "clone-flow-production"}, "production_enabled"),
                ("l3_comp_orders", ORDER_COLUMNS, order_base,
                 {"order_id": "clone-order-training",
                  "invocation_id": "clone-order-training-inv"},
                 "training_eligible"),
                ("l3_comp_orders", ORDER_COLUMNS, order_base,
                 {"order_id": "clone-order-production",
                  "invocation_id": "clone-order-production-inv"},
                 "production_enabled"),
            )
            for table, columns, base, identity, flag in cases:
                with self.subTest(table=table, flag=flag):
                    values = {**base, **identity, flag: 1}
                    sql = (
                        f"INSERT INTO {table} ({', '.join(columns)}) "
                        f"VALUES ({', '.join('?' for _ in columns)})"
                    )
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, tuple(values[column] for column in columns))
                    db.rollback()


    def test_claim_replay_and_terminal_replay_check_full_payload(self):
        queue, rounds, l3 = self._stack(solo_graph())
        work = self._claim(l3, "leaf", invocation="inv-replay")
        with self.assertRaisesRegex(L3InvocationConflict, "different payload"):
            self._claim(l3, "leaf", invocation="inv-replay", behavior_verified=False)
        self.assertEqual(l3.works("task", "leaf"), [work])
        self.assertTrue(any(
            event["event"] == "INVOCATION_CONFLICT" for event in l3.events("task")
        ))
        implementation = {
            "writes": ("region:leaf",),
            "patch_refs": (self.ref("patch:leaf:1"),),
            "artifact_refs": (self.ref("artifact:leaf:value"),),
            "local_checks": {"independent": self.ref("local:pass:leaf")},
            "local_passed": True,
            "tokens_used": 5,
        }
        done = l3.submit_implementation(work["work_item_id"], implementation)
        self.assertEqual(done["status"], "DONE")
        with self.assertRaisesRegex(L3InvocationConflict, "already finalized"):
            l3.submit_implementation(
                work["work_item_id"], {**implementation, "tokens_used": 999},
            )
        self.assertEqual(l3.get_work(work["work_item_id"]), done)

    def test_submit_rejects_node_verified_after_claim(self):
        queue, rounds, l3 = self._stack(solo_graph())
        work = self._claim(l3, "leaf", invocation="inv-verified-after")
        queue.record_evidence(
            "task",
            self._evidence("leaf", outputs=(("value", self.ref("artifact:leaf:value")),)),
        )
        with self.assertRaisesRegex(L3EligibilityRejected, "already verified"):
            l3.submit_implementation(work["work_item_id"], {
                "writes": ("region:leaf",),
                "patch_refs": (self.ref("patch:leaf:1"),),
                "local_checks": {"independent": self.ref("local:pass:leaf")},
                "local_passed": True,
            })
        self.assertEqual(l3.get_work(work["work_item_id"])["status"], "CLAIMED")
        self.assertEqual(rounds.rounds("task", "leaf"), [])
        self.assertTrue(any(
            event["event"] == "L3_REJECTED" for event in l3.events("task")
        ))

    def test_unreadable_evidence_and_global_check_references_are_rejected(self):
        queue, rounds, l3 = self._stack(pipeline_graph())
        work_a = self._claim(l3, "a", invocation="inv-a")
        missing_ref = "0" * 64
        rejected_cases = (
            ("patch", {
                "writes": ("region:a",), "patch_refs": (missing_ref,),
                "local_checks": {"independent": self.ref("local:pass:a")},
                "local_passed": True,
            }, L3CompositionError, "unreadable"),
            ("artifact", {
                "writes": ("region:a",), "patch_refs": (self.ref("patch:a:1"),),
                "artifact_refs": (missing_ref,),
                "local_checks": {"independent": self.ref("local:pass:a")},
                "local_passed": True,
            }, L3CompositionError, "unreadable"),
            ("local-check", {
                "writes": ("region:a",), "patch_refs": (self.ref("patch:a:1"),),
                "local_checks": {"independent": missing_ref},
                "local_passed": True,
            }, L3CompositionError, "unreadable"),
            ("failure-evidence", {
                "writes": ("region:a",), "patch_refs": (self.ref("patch:a:1"),),
                "local_checks": {"independent": self.ref("local:fail:a")},
                "local_passed": False, "failure_class": "behavior",
                "failure_evidence_refs": (missing_ref,), "responsible_node_id": "a",
            }, L3FlowbackRejected, "unreadable"),
        )
        for label, payload, error_cls, regex in rejected_cases:
            with self.subTest(label=label), self.assertRaisesRegex(error_cls, regex):
                l3.submit_implementation(work_a["work_item_id"], payload)
            self.assertEqual(l3.get_work(work_a["work_item_id"])["status"], "CLAIMED")
            self.assertEqual(rounds.rounds("task", "a"), [])
        self.assertGreaterEqual(
            sum(event["event"] == "L3_REJECTED" for event in l3.events("task")),
            len(rejected_cases),
        )

        queue.record_evidence(
            "task",
            self._evidence("a", outputs=(("value", self.ref("artifact:a:value")),)),
        )
        work_b = self._claim(l3, "b", invocation="inv-b")
        self._pass(l3, work_b, artifact=self.ref("artifact:b:value"))
        artifacts = (
            {"node_id": "a", "port": "value",
             "artifact_ref": "1" * 64,
             "port_version": 1, "graph_revision": 1},
            {"node_id": "b", "port": "value",
             "artifact_ref": self.ref("artifact:b:value"),
             "port_version": 1, "graph_revision": 1},
        )
        with self.assertRaises(CompositionConflict) as unreadable:
            l3.create_composition_order(
                task_id="task", invocation_id="comp-unreadable",
                artifacts=artifacts,
            )
        self.assertEqual(unreadable.exception.conflict_type, "unreadable_artifact")
        self.assertEqual(unreadable.exception.responsible_node_id, "a")
        self.assertIsNone(l3.get_order_by_invocation("comp-unreadable"))

        readable = (
            {"node_id": "a", "port": "value",
             "artifact_ref": self.ref("artifact:a:value"),
             "port_version": 1, "graph_revision": 1},
            {"node_id": "b", "port": "value",
             "artifact_ref": self.ref("artifact:b:value"),
             "port_version": 1, "graph_revision": 1},
        )
        with self.assertRaises(CompositionConflict) as bad_global:
            l3.create_composition_order(
                task_id="task", invocation_id="comp-unreadable-global",
                artifacts=readable,
                global_verification={
                    "passed": True, "check_refs": ("2" * 64,),
                },
            )
        self.assertEqual(bad_global.exception.conflict_type, "unreadable_global_check")
        self.assertIsNone(l3.get_order_by_invocation("comp-unreadable-global"))
        self.assertTrue(any(
            event["event"] == "COMPOSITION_REJECTED" for event in l3.events("task")
        ))

    def test_requirement_flowback_uses_unmet_obligation_evidence(self):
        queue, rounds, l3 = self._stack(solo_graph())
        queue.record_evidence(
            "task",
            self._evidence("leaf", outputs=(("value", self.ref("artifact:leaf:value")),)),
        )
        queue.record_evidence(
            "task", self._evidence("root", checks=("independent", "compose")),
        )
        artifacts = ({
            "node_id": "leaf", "port": "value",
            "artifact_ref": self.ref("artifact:leaf:value"),
            "port_version": 1, "graph_revision": 1,
        },)
        global_ref = self.ref("global:check")
        order = l3.create_composition_order(
            task_id="task", invocation_id="comp-requirement",
            artifacts=artifacts,
            original_obligations=({"obligation_id": "missing", "requirement": "Missing requirement"},),
            global_verification={"passed": True, "check_refs": (global_ref,)},
        )
        self.assertEqual(order["status"], "FAIL")
        flow = l3.get_flowback(order["flowback_id"])
        self.assertEqual(flow["failure_class"], "requirement")
        self.assertEqual(flow["target_role"], "L1")
        self.assertNotIn(global_ref, flow["evidence_refs"])
        self.assertIn("original-obligation:missing", flow["evidence_refs"])
        self.assertEqual(order["primary_failure"]["branch"], "original_obligation")
        self.assertEqual(len(order["failures"]), 1)
        self.assertEqual(
            order["failures"][0]["evidence_refs"],
            ["original-obligation:missing"],
        )
        both = l3.create_composition_order(
            task_id="task", invocation_id="comp-global-and-requirement",
            artifacts=artifacts,
            original_obligations=({"obligation_id": "missing", "requirement": "Missing requirement"},),
            global_verification={
                "passed": False, "check_refs": (self.ref("global:fail"),),
                "responsible_node_id": "leaf",
            },
        )
        self.assertEqual(both["status"], "FAIL")
        self.assertEqual(both["primary_failure"]["branch"], "global")
        self.assertEqual({item["branch"] for item in both["failures"]},
                         {"global", "original_obligation"})
        self.assertEqual(
            l3.get_flowback(both["flowback_id"])["evidence_refs"],
            (self.ref("global:fail"),),
        )

    def test_extra_inputs_duplicates_null_fields_and_input_events(self):
        queue, rounds, l3 = self._accepted_pipeline()
        extra = {"note": self.ref("artifact:extra")}
        order = l3.create_composition_order(
            task_id="task", invocation_id="comp-extra",
            artifacts=self._artifacts_a_b(),
            extra_inputs=extra,
        )
        self.assertEqual(order["extra_inputs"], extra)
        self.assertEqual(order["partial_result"]["reason"], "root_not_closed")
        self.assertEqual(order["partial_result"]["terminal_nodes"], ["a", "b"])
        self.assertEqual(
            set(order["partial_result"]["local_outputs"]), {"a", "b"},
        )
        replay = l3.create_composition_order(
            task_id="task", invocation_id="comp-extra",
            artifacts=self._artifacts_a_b(),
            extra_inputs=extra,
        )
        self.assertEqual(replay, order)
        a_artifact = self._artifacts_a_b()[0]
        with self.assertRaisesRegex(ValueError, "does not accept null"):
            l3.create_composition_order(
                task_id="task", invocation_id="comp-null",
                artifacts=({**a_artifact, "port_version": None},),
            )
        with self.assertRaises(L3CompositionError):
            l3.create_composition_order(
                task_id="task", invocation_id="comp-bad-extra",
                artifacts=self._artifacts_a_b(),
                extra_inputs={" ": self.ref("artifact:extra")},
            )
        self.assertTrue(any(
            event["event"] == "COMPOSITION_REJECTED" for event in l3.events("task")
        ))
        folded = l3.create_composition_order(
            task_id="task", invocation_id="comp-fold",
            artifacts=(a_artifact, a_artifact, self._artifacts_a_b()[1]),
        )
        self.assertEqual(folded["status"], "UNKNOWN")
        # A bound invalid payload leaves an L3_REJECTED event; envelope errors do not.
        work_a = l3.works("task", "a")[0]
        events_before = len(l3.events("task"))
        with self.assertRaises(ValueError):
            l3.submit_implementation(" ", {"writes": ("region:leaf",)})
        self.assertEqual(len(l3.events("task")), events_before)
        with self.assertRaises(ValueError):
            l3.submit_implementation(work_a["work_item_id"], [])
        self.assertEqual(l3.events("task")[-1]["event"], "L3_REJECTED")
        self.assertEqual(len(l3.events("task")), events_before + 1)

    def test_composition_replay_after_graph_revision_is_stale_or_historical(self):
        queue, rounds, l3 = self._stack(solo_graph())
        queue.record_evidence(
            "task",
            self._evidence("leaf", outputs=(("value", self.ref("artifact:leaf:value")),)),
        )
        queue.record_evidence(
            "task", self._evidence("root", checks=("independent", "compose")),
        )
        artifacts = ({
            "node_id": "leaf", "port": "value",
            "artifact_ref": self.ref("artifact:leaf:value"),
            "port_version": 1, "graph_revision": 1,
        },)
        global_ref = self.ref("global:check:1")
        inputs = {
            "task_id": "task", "invocation_id": "comp-history",
            "artifacts": artifacts,
            "original_obligations": ({"obligation_id": "all", "requirement": "Complete all"},),
            "global_verification": {"passed": True, "check_refs": (global_ref,)},
        }
        order = l3.create_composition_order(**inputs, graph_revision=1)
        self.assertEqual(order["status"], "PASS")

        nodes = list(solo_graph())
        nodes[1] = replace(nodes[1], contract="Changed contract")
        queue.revise_graph("task", nodes, expected_revision=1)
        self.assertEqual(queue.graphs.load("task").revision, 2)
        with self.assertRaises(L3StaleComposition) as stale:
            l3.create_composition_order(**inputs)
        self.assertEqual(stale.exception.detail["reason_code"], "STALE_COMPOSITION")
        with self.assertRaises(L3StaleComposition):
            l3.create_composition_order(**inputs, graph_revision=2)
        historical = l3.create_composition_order(**inputs, graph_revision=1)
        self.assertTrue(historical["historical"])
        self.assertEqual(historical["current_graph_revision"], 2)
        self.assertEqual(historical["order_id"], order["order_id"])
        self.assertNotIn("historical", l3.get_order(order["order_id"]))
        with self.assertRaisesRegex(L3InvocationConflict, "different payload"):
            l3.create_composition_order(
                **{**inputs, "extra_inputs": {"note": self.ref("artifact:extra")}},
                graph_revision=1,
            )
        self.assertEqual(len(l3.orders("task")), 1)


if __name__ == "__main__":
    unittest.main()
