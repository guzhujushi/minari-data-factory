"""Directed L3 implementation and composition tests for RD-06."""

import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_factory.common.storage import Store
from data_factory.l3_composition import (
    FAILURE_TARGETS,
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
from data_factory.node_rounds import NodeRounds, RoundBudget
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
              obligation_id="all", requirement="Complete all", mode="AND"):
    obligations = ()
    if children:
        obligations = (Obligation(
            obligation_id, requirement, tuple(children), mode, tuple(checks),
        ),)
    return Node(
        node_id, f"Contract for {node_id}", Scope(("source",), tuple(writes)),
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

    def _stack(self, graph, *, task_id="task"):
        queue = NodeQueue(self.store, run_id="run", max_claims=10)
        queue.create_graph(task_id, graph)
        rounds = NodeRounds(
            self.store, run_id="run",
            budget=RoundBudget(30, 20_000, 8, 4), queue=queue,
        )
        l3 = L3Composition(self.store, run_id="run", queue=queue, rounds=rounds)
        return queue, rounds, l3

    def _claim(self, l3, node_id, *, task_id="task", invocation=None, writes=None,
               behavior_verified=True, behavior_ref=None, evidence_refs=None):
        auth_writes = writes if writes is not None else (f"region:{node_id}",)
        return l3.claim_implementation(
            worker="l3-worker", task_id=task_id, node_id=node_id,
            invocation_id=invocation or f"inv-{node_id}",
            behavior_ref=(behavior_ref if behavior_ref is not None
                          else f"behavior:{node_id}"),
            behavior_verified=behavior_verified,
            behavior_evidence_refs=(evidence_refs if evidence_refs is not None
                                    else (f"ver:behavior:{node_id}",)),
            authorization=L3Authorization(
                f"auth:{task_id}:{node_id}", reads=("source",), writes=auth_writes,
            ),
        )

    def _pass(self, l3, work, *, writes=None, patch=None, artifact=None,
              checks=None, tokens=0):
        node_id = work["node_id"]
        return l3.submit_implementation(work["work_item_id"], {
            "writes": writes or (f"region:{node_id}",),
            "patch_refs": (patch or f"patch:{node_id}:1",),
            "artifact_refs": (artifact or f"artifact:{node_id}:1",),
            "local_checks": checks or {"independent": f"local:pass:{node_id}"},
            "local_passed": True,
            "tokens_used": tokens,
        })

    def _fail(self, l3, work, *, failure_class, evidence=None, responsible=None,
              **extra):
        node_id = work["node_id"]
        payload = {
            "writes": (f"region:{node_id}",),
            "patch_refs": (f"patch:{node_id}:failed",),
            "local_checks": {"independent": f"local:fail:{node_id}"},
            "local_passed": False,
            "failure_class": failure_class,
            "failure_evidence_refs": evidence or (f"validator:fail:{node_id}",),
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
            {"node_id": "a", "port": "value", "artifact_ref": "artifact:a:value",
             "port_version": port_version, "graph_revision": graph_revision},
            {"node_id": "b", "port": "value", "artifact_ref": "artifact:b:value",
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
        self.assertEqual(work["behavior_ref"], "behavior:a")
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
                "patch_refs": ("patch:a",),
                "local_checks": {"independent": "local:a"},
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
                "writes": ("region:a",), "patch_refs": ("patch:a",),
                "local_checks": {"independent": "local:a"}, "local_passed": True,
                **extra,
            }
            with self.subTest(extra=extra), self.assertRaisesRegex(
                L3ContractMutationRejected, "may not modify contract field"
            ):
                l3.submit_implementation(work["work_item_id"], payload)
        with self.assertRaisesRegex(CompositionRewriteRejected, "whole-task rewrite"):
            l3.submit_implementation(work["work_item_id"], {
                "writes": ("region:a",), "patch_refs": ("patch:a",),
                "local_checks": {"independent": "local:a"}, "local_passed": True,
                "whole_task_rewrite": True,
            })
        self.assertEqual(l3.get_work(work["work_item_id"])["status"], "CLAIMED")
        self.assertEqual(rounds.rounds("task"), [])

        revised = list(pipeline_graph())
        revised[1] = replace(revised[1], contract="Changed contract after claim")
        queue.revise_graph("task", revised, expected_revision=1)
        with self.assertRaisesRegex(L3EligibilityRejected, "contract changed since claim"):
            l3.submit_implementation(work["work_item_id"], {
                "writes": ("region:a",), "patch_refs": ("patch:a",),
                "local_checks": {"independent": "local:a"}, "local_passed": True,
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
            invocation_id="inv-leaf-1", behavior_ref="behavior:leaf",
            behavior_verified=True,
            behavior_evidence_refs=("ver:behavior:leaf",),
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
            "patch_refs": ("patch:leaf:1",),
            "artifact_refs": ("artifact:leaf:value",),
            "local_checks": {"independent": "local:check:leaf"},
            "local_passed": True,
            "tokens_used": 12,
        }
        with self.assertRaisesRegex(L3CompositionError, "every verification condition"):
            l3.submit_implementation(work["work_item_id"], {
                **implementation, "local_checks": {"other": "local:other"},
            })
        self.assertEqual(l3.get_work(work["work_item_id"])["status"], "CLAIMED")
        self.assertEqual(rounds.rounds("task", "leaf"), [])

        done = l3.submit_implementation(work["work_item_id"], implementation)
        self.assertEqual(done["status"], "DONE")
        self.assertEqual(done["local_verification"], "PASS")
        self.assertFalse(done["business_pass"])
        self.assertEqual(done["writes"], ("region:leaf",))
        self.assertEqual(done["patch_refs"], ("patch:leaf:1",))
        self.assertEqual(done["artifact_refs"], ("artifact:leaf:value",))
        self.assertEqual(done["local_checks"], {"independent": "local:check:leaf"})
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
        self.assertIn("behavior:leaf", l3_round["input_refs"])
        self.assertIn("ver:behavior:leaf", l3_round["input_refs"])
        self.assertEqual(
            l3_round["output_refs"], ("artifact:leaf:value", "patch:leaf:1"),
        )
        self.assertEqual(l3_round["validator_refs"], ("local:check:leaf",))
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
                **implementation, "artifact_refs": ("artifact:leaf:conflict",),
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
            "patch_refs": ("patch:c:failed",),
            "local_checks": {"independent": "local:fail:c"},
            "local_passed": False,
            "failure_class": "context",
            "failure_evidence_refs": ("validator:fail:c",),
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
                evidence=(f"validator:fail:{node_id}",), responsible=responsible,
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
            self.assertEqual(flow["evidence_refs"], (f"validator:fail:{node_id}",))
            self.assertEqual(flow["work_item_id"], failed["work_item_id"])
            self.assertEqual(flow["status"], "OPEN")
            self.assertFalse(flow["training_eligible"])
            self.assertFalse(flow["production_enabled"])
            node_rounds = rounds.rounds("task", node_id)
            self.assertEqual(len(node_rounds), 1)
            self.assertEqual(node_rounds[0]["role"], "L3")
            self.assertIn(f"validator:fail:{node_id}", node_rounds[0]["validator_refs"])
        self.assertEqual(
            [flow["target_role"] for flow in l3.flowbacks("task")],
            ["L2", "L1", "L0"],
        )
        behavior_flow = l3.get_flowback(failed_works["b"]["flowback_id"])
        evidence_ref = behavior_flow["evidence_refs"][0]
        follow_up = rounds.submit(
            task_id="task", node_id="b", role="L2", invocation_id="inv-b-l2",
            candidate_id="cand-b-l2",
            input_refs=("behavior:b", evidence_ref),
            output_refs=("output:b:l2",),
            validator_refs=("validator:b:l2:pass",),
            feedback_ref=evidence_ref, change_kind="feedback",
            change_ref=evidence_ref, state_ref="state:b:l2",
        )
        self.assertEqual(follow_up["round"], 2)
        self.assertEqual(follow_up["role"], "L2")
        self.assertEqual(follow_up["feedback_ref"], evidence_ref)

    def test_composition_wires_ports_dependencies_and_scopes_and_rejects_rewrite(self):
        queue, rounds, l3 = self._stack(pipeline_graph())
        work_a = self._claim(l3, "a", invocation="inv-a")
        done_a = self._pass(l3, work_a, artifact="artifact:a:value")
        queue.record_evidence(
            "task",
            self._evidence("a", outputs=(("value", "artifact:a:value"),)),
        )
        work_b = self._claim(l3, "b", invocation="inv-b")
        with self.assertRaises(CompositionConflict) as early:
            l3.create_composition_order(
                task_id="task", invocation_id="comp-early",
                artifacts=self._artifacts_a_b(),
            )
        self.assertEqual(early.exception.conflict_type, "not_terminal")
        self.assertEqual(early.exception.responsible_node_id, "b")
        done_b = self._pass(l3, work_b, artifact="artifact:b:value")
        self.assertEqual(done_a["status"], "DONE")
        self.assertEqual(done_b["status"], "DONE")

        order = l3.create_composition_order(
            task_id="task", invocation_id="comp-1", graph_revision=1,
            artifacts=self._artifacts_a_b(),
            original_obligations=("Complete all",),
            global_verification={"passed": True, "check_refs": ("global:check:1",)},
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
            "artifact_ref": "artifact:a:value",
            "port_version": 1,
            "graph_revision": 1,
        }])
        self.assertEqual(order["node_inputs"], {"b": {"incoming": "artifact:a:value"}})
        self.assertEqual(order["node_outputs"]["a"], {"value": "artifact:a:value"})
        self.assertEqual(order["node_outputs"]["b"], {"value": "artifact:b:value"})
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
            original_obligations=("Complete all",),
            global_verification={"passed": True, "check_refs": ("global:check:1",)},
        )
        self.assertEqual(same, order)
        with self.assertRaisesRegex(L3InvocationConflict, "different payload"):
            l3.create_composition_order(
                task_id="task", invocation_id="comp-1", graph_revision=1,
                artifacts=self._artifacts_a_b(),
                global_verification={"passed": False,
                                     "check_refs": ("global:check:1",)},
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
        self._pass(l3, work_a, artifact="artifact:a:value")
        queue.record_evidence(
            "task", self._evidence("a", outputs=(("value", "artifact:a:value"),)),
        )
        work_b = self._claim(l3, "b", invocation="inv-b")
        self._pass(l3, work_b, artifact="artifact:b:value")
        return queue, rounds, l3

    def test_composition_conflicts_identify_responsible_nodes(self):
        queue, rounds, l3 = self._accepted_pipeline()
        a_artifact = {
            "node_id": "a", "port": "value", "artifact_ref": "artifact:a:value",
            "port_version": 1, "graph_revision": 1,
        }
        b_artifact = {
            "node_id": "b", "port": "value", "artifact_ref": "artifact:b:value",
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
                   artifact="artifact:x:value")
        self._pass(l3, work_y, writes=("region:shared",),
                   artifact="artifact:y:value")
        with self.assertRaises(CompositionConflict) as overlap:
            l3.create_composition_order(
                task_id="overlap", invocation_id="conf-scope",
                artifacts=(
                    {"node_id": "x", "port": "value",
                     "artifact_ref": "artifact:x:value",
                     "port_version": 1, "graph_revision": 1},
                    {"node_id": "y", "port": "value",
                     "artifact_ref": "artifact:y:value",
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
            ("value", "artifact:leaf:value"), ("other", "artifact:leaf:other"),
        )))
        queue.record_evidence("task", self._evidence("root", checks=("independent", "compose")))
        value = {"node_id": "leaf", "port": "value", "artifact_ref": "artifact:leaf:value"}
        other = {"node_id": "leaf", "port": "other", "artifact_ref": "artifact:leaf:other"}
        inputs = {
            "task_id": "task", "graph_revision": 1,
            "global_verification": {"passed": True, "check_refs": ("global:check",)},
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
            original_obligations=("Complete all",),
            global_verification={"passed": True, "check_refs": ("global:check:1",)},
        )
        self.assertFalse(unclosed["root_closed"])
        self.assertFalse(unclosed["root_business_pass"])
        self.assertEqual(unclosed["status"], "UNKNOWN")
        self.assertEqual(unclosed["partial_result"]["pending_nodes"], ["root"])
        self.assertTrue(unclosed["original_obligations"][0]["mapped"])
        self.assertFalse(unclosed["original_obligations"][0]["closed"])

        works_before = l3.works("task")
        queue.record_evidence(
            "task", self._evidence("b", outputs=(("value", "artifact:b:value"),)),
        )
        queue.record_evidence(
            "task", self._evidence("root", checks=("independent", "compose")),
        )
        closed = l3.create_composition_order(
            task_id="task", invocation_id="comp-closed",
            artifacts=self._artifacts_a_b(),
            original_obligations=("Complete all",),
            global_verification={"passed": True, "check_refs": ("global:check:2",)},
        )
        self.assertTrue(closed["root_closed"])
        self.assertTrue(closed["root_business_pass"])
        self.assertEqual(closed["status"], "PASS")
        self.assertTrue(closed["node_results"]["a"]["business_pass"])
        self.assertTrue(closed["node_results"]["b"]["business_pass"])
        self.assertFalse(closed["retroactive_local_endorsement"])
        self.assertEqual(l3.works("task"), works_before)
        for work in l3.works("task"):
            self.assertFalse(work["business_pass"])

        no_global = l3.create_composition_order(
            task_id="task", invocation_id="comp-no-global",
            artifacts=self._artifacts_a_b(),
            original_obligations=("Complete all",),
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
            original_obligations=("Complete all",),
            global_verification={
                "passed": False, "check_refs": ("global:fail:1",),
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
        self.assertEqual(global_flow["evidence_refs"], ("global:fail:1",))
        self.assertEqual(global_flow["order_id"], global_fail["order_id"])

        missing_original = l3.create_composition_order(
            task_id="task", invocation_id="comp-missing-original",
            artifacts=self._artifacts_a_b(),
            original_obligations=("Missing requirement",),
            global_verification={"passed": True, "check_refs": ("global:check:3",)},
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
        self._pass(l3, work_fast, artifact="artifact:fast:value")
        self._pass(l3, work_slow, artifact="artifact:slow:value")
        queue.record_evidence(
            "or-task",
            self._evidence("fast", outputs=(("value", "artifact:fast:value"),),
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
                 "artifact_ref": "artifact:fast:value",
                 "port_version": 1, "graph_revision": 1},
                {"node_id": "slow", "port": "value",
                 "artifact_ref": "artifact:slow:value",
                 "port_version": 1, "graph_revision": 1},
            ),
            original_obligations=("Pick one verified alternative",),
            global_verification={"passed": True, "check_refs": ("global:or:1",)},
        )
        self.assertTrue(order["root_closed"])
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
            "writes": ("region:a",), "patch_refs": ("patch:a:1",),
            "artifact_refs": ("artifact:a:value",),
            "local_checks": {"independent": "local:pass:a"}, "local_passed": True,
            "tokens_used": 11,
        }
        done_a = l3.submit_implementation(work_a["work_item_id"], impl_a)
        queue.record_evidence(
            "task", self._evidence("a", outputs=(("value", "artifact:a:value"),)),
        )
        work_b = self._claim(l3, "b", invocation="inv-b")
        fail_impl_b = {
            "writes": ("region:b",), "patch_refs": ("patch:b:failed",),
            "local_checks": {"independent": "local:fail:b"}, "local_passed": False,
            "failure_class": "behavior",
            "failure_evidence_refs": ("validator:fail:b",),
            "responsible_node_id": "b", "tokens_used": 5,
        }
        failed_b = l3.submit_implementation(work_b["work_item_id"], fail_impl_b)

        queue.create_graph("ready", pipeline_graph())
        work_r1 = self._claim(l3, "a", task_id="ready", invocation="inv-ready-a")
        self._pass(l3, work_r1, artifact="artifact:a:value")
        queue.record_evidence(
            "ready",
            self._evidence("a", outputs=(("value", "artifact:a:value"),),
                           task_id="ready"),
        )
        work_r2 = self._claim(l3, "b", task_id="ready", invocation="inv-ready-b")
        self._pass(l3, work_r2, artifact="artifact:b:value")
        artifacts_ready = (
            {"node_id": "a", "port": "value", "artifact_ref": "artifact:a:value",
             "port_version": 1, "graph_revision": 1},
            {"node_id": "b", "port": "value", "artifact_ref": "artifact:b:value",
             "port_version": 1, "graph_revision": 1},
        )
        order = l3.create_composition_order(
            task_id="ready", invocation_id="comp-ready", graph_revision=1,
            artifacts=artifacts_ready,
            original_obligations=("Complete all",),
            global_verification={"passed": True, "check_refs": ("global:2",)},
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
            behavior_ref="behavior:a", behavior_verified=True,
            behavior_evidence_refs=("ver:behavior:a",),
            authorization=L3Authorization(
                "auth:task:a", reads=("source",), writes=("region:a",),
            ),
        )
        self.assertEqual(same_claim, done_a)
        with self.assertRaisesRegex(L3InvocationConflict, "different payload"):
            reopened.claim_implementation(
                worker="other-worker", task_id="task", node_id="a",
                invocation_id="inv-a", behavior_ref="behavior:a",
                behavior_verified=True,
                behavior_evidence_refs=("ver:behavior:a",),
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
                {**impl_a, "patch_refs": ("patch:a:conflict",)},
            )
        replayed_order = reopened.create_composition_order(
            task_id="ready", invocation_id="comp-ready", graph_revision=1,
            artifacts=artifacts_ready,
            original_obligations=("Complete all",),
            global_verification={"passed": True, "check_refs": ("global:2",)},
        )
        self.assertEqual(replayed_order, order)
        self.assertEqual(len(reopened.orders("ready")), 1)
        with self.assertRaisesRegex(L3InvocationConflict, "different payload"):
            reopened.create_composition_order(
                task_id="ready", invocation_id="comp-ready", graph_revision=1,
                artifacts=artifacts_ready,
                global_verification={"passed": False, "check_refs": ("global:2",)},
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


if __name__ == "__main__":
    unittest.main()
