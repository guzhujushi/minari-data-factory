"""Offline contract, dependency, revision, and SQLite tests for RD-01."""

import unittest
from contextlib import closing
from dataclasses import replace
from functools import cached_property
from tempfile import TemporaryDirectory

from data_factory import or_selection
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
from data_factory.root_verification import verify_root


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


    def test_atomicity_credential_binds_all_fields_and_run_context(self):
        from dataclasses import asdict
        from data_factory.common.schema import digest
        leaf = Node("root", "Contract for root", Scope(("source",), ("target",)),
                    ("independent",), COMPOSITE)
        graph = NodeGraph("task", (leaf,), 1, run_id="run-1")
        criteria = ("local_responsibility", "bounded_context",
                    "separable_contract", "independently_verifiable")
        credential = {
            "kind": "trusted_atomicity", "run_id": "run-1", "task_id": "task",
            "node_id": "root", "node_version": 1, "graph_revision": 1,
            "contract_digest": digest(asdict(leaf)),
            "atomicity": dict.fromkeys(criteria, True),
            "assessment_ref": "a" * 64, "proposal_invocation_id": "recursive:" + "b" * 64,
            "training_eligible": False, "production_enabled": False, "formal_export": False,
        }
        value = evidence("root")
        updated = graph.with_evidence(value, atomicity_credential=credential)
        self.assertEqual(updated.status("root"), "VERIFIED")
        for field, mutation in (
            ("run_id", "other-run"), ("task_id", "other-task"), ("node_id", "other-node"),
            ("node_version", 2), ("graph_revision", 2), ("contract_digest", "0" * 64),
            ("assessment_ref", ""), ("proposal_invocation_id", ""),
            ("training_eligible", True),
        ):
            with self.subTest(field=field), self.assertRaisesRegex(
                    ValueError, "decomposition or independent"):
                graph.with_evidence(value, atomicity_credential={
                    **credential, field: mutation})
        for field in ("run_id", "graph_revision", "assessment_ref", "proposal_invocation_id"):
            with self.subTest(missing=field), self.assertRaisesRegex(
                    ValueError, "decomposition or independent"):
                graph.with_evidence(value, atomicity_credential={
                    key: item for key, item in credential.items() if key != field})
        failed = {**credential, "atomicity": {
            **credential["atomicity"], "bounded_context": False}}
        with self.assertRaisesRegex(ValueError, "decomposition or independent"):
            graph.with_evidence(value, atomicity_credential=failed)
        # A graph without a run binding fails closed.
        unbound = NodeGraph("task", (leaf,), 1)
        with self.assertRaisesRegex(ValueError, "decomposition or independent"):
            unbound.with_evidence(value, atomicity_credential=credential)
        # Re-submitting recorded evidence with a mismatched credential is rejected.
        with self.assertRaisesRegex(ValueError, "decomposition or independent"):
            updated.with_evidence(value, atomicity_credential={**credential,
                                                               "run_id": "other-run"})


    def _or_nodes(self, *, root_dependency=None):
        root = Node(
            "root", "OR root contract", Scope(("source",), ("target",)), ("compose",),
            COMPOSITE, outputs=(VALUE,), constraints=("read one source",),
            inputs=(INCOMING,) if root_dependency else (),
            dependencies=(Dependency(root_dependency, "value", "incoming"),)
            if root_dependency else (),
            obligations=(group("alternative", "fast", "slow", mode="OR",
                              checks=("compose",)),),
        )
        return (
            root,
            node("fast", "root", outputs=(VALUE,)),
            node("slow", "root", outputs=(VALUE,)),
        )

    @staticmethod
    def _or_evidence(node_id, *, task_id="or-task", revision=1,
                     outputs=(), checks=(), choices=()):
        return NodeEvidence(
            task_id, node_id, revision,
            tuple((port, f"artifact/{node_id}/{revision}") for port in outputs),
            tuple((check, f"check/{node_id}/{revision}/{check}")
                  for check in ("independent", *checks)),
            choices,
        )

    def test_or_selection_accepts_unique_only_and_rejects_tampered_bindings(self):
        from data_factory.or_selection import (
            SelectionRejected, SelectionUncovered, resolve_selection,
            store_selection, validate_selection_credential,
        )

        nodes = self._or_nodes()
        fast_ev = self._or_evidence("fast", outputs=("value",))
        slow_ev = self._or_evidence("slow", outputs=("value",))
        graph = NodeGraph("or-task", nodes, run_id="run-or").with_evidence(fast_ev)
        root = graph.nodes[0]
        duty = root.obligations[0]
        zero = resolve_selection(
            NodeGraph("or-task", nodes, run_id="run-or"), root, duty, run_id="run-or",
        )
        self.assertEqual(zero["status"], "NO_CANDIDATE")
        self.assertIsNone(zero["credential"])
        with self.assertRaises(ValueError):
            NodeGraph("or-task", nodes, run_id="run-or").composition_contributors("root")

        unique = resolve_selection(graph, root, duty, run_id="run-or")
        self.assertEqual(unique["status"], "SELECTED")
        credential = unique["credential"]
        self.assertEqual((credential["selected_node_id"],
                          credential["unselected_node_ids"]), ("fast", ["slow"]))
        self.assertEqual((credential["decided_by"], credential["decision_owner"],
                          credential["policy"]), ("runtime", "runtime",
                                                  "runtime.unique_legal_candidate"))
        self.assertEqual(credential["basis_digest"], or_selection.digest(credential["basis"]))
        self.assertFalse(credential["role_supervision_row"])
        self.assertFalse(credential["training_supervision"])
        self.assertFalse(credential["training_eligible"])
        self.assertFalse(credential["production_enabled"])
        self.assertFalse(credential["formal_export"])
        self.assertEqual(validate_selection_credential(
            graph, root, duty, credential, run_id="run-or"), credential)

        reversed_root = replace(root, obligations=(
            replace(duty, children=("slow", "fast")),
        ))
        reordered = NodeGraph(
            "or-task", (reversed_root, nodes[1], nodes[2]), run_id="run-or",
        ).with_evidence(fast_ev)
        reordered_duty = reordered.nodes[0].obligations[0]
        self.assertEqual(resolve_selection(
            reordered, reordered.nodes[0], reordered_duty, run_id="run-or",
        )["credential"]["selected_node_id"], "fast")
        validate_selection_credential(
            reordered, reordered.nodes[0], reordered_duty, credential, run_id="run-or",
        )

        graph = graph.with_evidence(slow_ev)
        root = graph.nodes[0]
        duty = root.obligations[0]
        multi = resolve_selection(graph, root, duty, run_id="run-or")
        self.assertEqual(multi["status"], "STRATEGY_UNCOVERED")
        self.assertIsNone(multi["credential"])
        with self.assertRaisesRegex(ValueError, "candidate set|unavailable"):
            validate_selection_credential(graph, root, duty, credential, run_id="run-or")
        with self.assertRaises(SelectionUncovered):
            graph.composition_contributors("root")

        decision = {"decided_by": "L2", "selected_node_id": "slow",
                    "basis": "L2 reviewed local behavior of both alternatives."}
        selected = resolve_selection(
            graph, root, duty, run_id="run-or", decision=decision,
        )
        self.assertEqual(selected["status"], "SELECTED")
        chosen = selected["credential"]
        self.assertEqual(chosen["selected_node_id"], "slow")
        self.assertEqual(chosen["policy"], "L2.local_behavior_decision")
        validate_selection_credential(graph, root, duty, chosen, run_id="run-or")

        mutations = {
            "run": {**chosen, "run_id": "other-run"},
            "task": {**chosen, "task_id": "other-task"},
            "graph_revision": {**chosen, "graph_revision": 2},
            "node": {**chosen, "node_id": "other-node"},
            "node_version": {**chosen, "node_version": 2},
            "obligation": {**chosen, "obligation_id": "other-duty"},
            "candidate_digest": {**chosen, "candidate_set_digest": "0" * 64},
            "selected_version": {**chosen, "selected_node_version": 2},
            "unselected": {**chosen, "unselected_node_ids": []},
            "owner": {**chosen, "decision_owner": "runtime"},
            "evidence_kind": {**chosen, "decision_evidence_kind": "runtime_decision"},
            "policy": {**chosen, "policy": "runtime.unique_legal_candidate"},
            "basis": {**chosen, "basis": {"decision_basis": "tampered"}},
            "basis_digest": {**chosen, "basis_digest": "0" * 64},
            "role_row": {**chosen, "role_supervision_row": True},
            "training": {**chosen, "training_supervision": True},
            "boundary": {**chosen, "production_enabled": True},
            "second_active": {**chosen, "selected_node_ids": ["fast", "slow"]},
            "missing_basis_digest": {k: v for k, v in chosen.items()
                                     if k != "basis_digest"},
        }
        for label, mutated in mutations.items():
            with self.subTest(mutation=label):
                with self.assertRaises(ValueError):
                    validate_selection_credential(
                        graph, root, duty, mutated, run_id="run-or",
                    )
        with self.assertRaisesRegex(ValueError, "unexpected fields"):
            resolve_selection(
                graph, root, duty, run_id="run-or",
                decision={**decision, "selected_node_ids": ["fast", "slow"]},
            )
        quality = resolve_selection(
            graph, root, duty, run_id="run-or",
            resource_profiles={"fast": {"quality_score": 0.99},
                               "slow": {"quality_score": 0.1}},
        )
        self.assertEqual(quality["status"], "STRATEGY_UNCOVERED")
        self.assertFalse(or_selection.POLICY_REGISTRY["model.quality_score_assist"]["implemented"])
        self.assertIsNone(quality["credential"])

        # Evidence completion order and candidate-list order do not change the
        # legal set, resource choice or credential digest.
        base = NodeGraph("or-task", nodes, run_id="run-or")
        fast_first = base.with_evidence(fast_ev).with_evidence(slow_ev)
        slow_first = base.with_evidence(slow_ev).with_evidence(fast_ev)
        decision = {"decided_by": "L1", "selected_node_id": "slow",
                    "basis": "L1 reviewed the global tradeoff."}
        first_credential = resolve_selection(
            fast_first, fast_first.nodes[0], fast_first.nodes[0].obligations[0],
            run_id="run-or", decision=decision,
        )["credential"]
        second_credential = resolve_selection(
            slow_first, slow_first.nodes[0], slow_first.nodes[0].obligations[0],
            run_id="run-or", decision=decision,
        )["credential"]
        self.assertEqual(first_credential, second_credential)
        profile_a = {"fast": {"cost": 2, "latency": 1},
                     "slow": {"cost": 1, "latency": 2}}
        profile_b = {"slow": {"cost": 1, "latency": 2},
                     "fast": {"cost": 2, "latency": 1}}
        resource_a = resolve_selection(
            fast_first, fast_first.nodes[0], fast_first.nodes[0].obligations[0],
            run_id="run-or", resource_profiles=profile_a,
        )["credential"]
        resource_b = resolve_selection(
            slow_first, slow_first.nodes[0], slow_first.nodes[0].obligations[0],
            run_id="run-or", resource_profiles=profile_b,
        )["credential"]
        self.assertEqual(resource_a, resource_b)
        self.assertEqual(resource_a["selected_node_id"], "slow")

        # Storage binding is idempotent on replay and rejects a conflicting
        # second active selection for the same candidate set.
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(directory.name)
        graph = NodeGraph("or-task", nodes, run_id="run-or").with_evidence(fast_ev)
        graph = graph.with_evidence(slow_ev)
        root = graph.nodes[0]
        duty = root.obligations[0]
        fast_credential = resolve_selection(
            graph, root, duty, run_id="run-or",
            decision={"decided_by": "L1", "selected_node_id": "fast",
                      "basis": "L1 reviewed the global tradeoff."},
        )["credential"]
        slow_credential = resolve_selection(
            graph, root, duty, run_id="run-or",
            decision={"decided_by": "L1", "selected_node_id": "slow",
                      "basis": "L1 reviewed the global tradeoff."},
        )["credential"]
        ref = store_selection(
            store, run_id="run-or", graph=graph, node=root,
            obligation=duty, credential=fast_credential,
        )
        self.assertEqual(ref, store_selection(
            store, run_id="run-or", graph=graph, node=root,
            obligation=duty, credential=fast_credential,
        ))
        with self.assertRaises(SelectionRejected):
            store_selection(
                store, run_id="run-or", graph=graph, node=root,
                obligation=duty, credential=slow_credential,
            )


    def test_removed_candidate_verification_or_permission_changes_selection(self):
        from data_factory.or_selection import resolve_selection, validate_selection_credential

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(directory.name)
        outputs = {name: store.artifact({"branch": name}) for name in ("fast", "slow")}
        checks = {name: store.artifact({"check": name}) for name in ("fast", "slow")}
        nodes = self._or_nodes()
        graph = NodeGraph("or-task", nodes, run_id="run-or")
        for name in ("fast", "slow"):
            graph = graph.with_evidence(NodeEvidence(
                "or-task", name, 1, (("value", outputs[name]),),
                (("independent", checks[name]), ("check", checks[name])),
            ))
        root = graph.nodes[0]
        duty = root.obligations[0]
        profiles = {"fast": {"cost": 1, "latency": 1},
                    "slow": {"cost": 2, "latency": 2}}
        credential = resolve_selection(
            graph, root, duty, run_id="run-or", resource_profiles=profiles,
            read=store.read,
        )["credential"]
        self.assertEqual(credential["selected_node_id"], "fast")
        validate_selection_credential(
            graph, root, duty, credential, run_id="run-or", read=store.read,
        )

        # Removing one candidate's independent artifact drops it from the legal
        # set; no cached first-choice dispatch survives the counterfactual.
        (store.root / "artifacts" / f"{outputs['fast']}.json").unlink()
        remaining = resolve_selection(
            graph, root, duty, run_id="run-or", resource_profiles=profiles,
            read=store.read,
        )
        self.assertEqual(remaining["status"], "SELECTED")
        self.assertEqual(remaining["credential"]["selected_node_id"], "slow")
        self.assertEqual(remaining["credential"]["policy"],
                         "runtime.unique_legal_candidate")
        with self.assertRaisesRegex(ValueError, "candidate set changed"):
            validate_selection_credential(
                graph, root, duty, credential, run_id="run-or", read=store.read,
            )

        # Narrowing the fast branch's authorized write scope is a graph/permission
        # revision: its evidence is stale, the untouched branch remains verified,
        # and the old two-candidate credential cannot be rebound.
        graph2 = NodeGraph("or-task", nodes, run_id="run-or")
        fast_out = store.artifact({"branch": "fast2"})
        slow_out = store.artifact({"branch": "slow2"})
        for name, ref in (("fast", fast_out), ("slow", slow_out)):
            graph2 = graph2.with_evidence(NodeEvidence(
                "or-task", name, 1, (("value", ref),),
                (("independent", checks[name]), ("check", checks[name])),
            ))
        root2 = graph2.nodes[0]
        duty2 = root2.obligations[0]
        old_credential = resolve_selection(
            graph2, root2, duty2, run_id="run-or", resource_profiles=profiles,
            read=store.read,
        )["credential"]
        revised_nodes = list(graph2.nodes)
        fast_node = next(node for node in revised_nodes if node.node_id == "fast")
        revised_nodes[revised_nodes.index(fast_node)] = replace(
            fast_node, scope=Scope(("source",), ()),
        )
        revised = NodeGraph("or-task", revised_nodes, run_id="run-or")
        revised = revised.with_evidence(NodeEvidence(
            "or-task", "slow", 1, (("value", slow_out),),
            (("independent", checks["slow"]), ("check", checks["slow"])),
        ))
        self.assertIsNone(revised.evidence_for("fast"))
        self.assertIsNotNone(revised.evidence_for("slow"))
        revised_root = revised.nodes[0]
        revised_duty = revised_root.obligations[0]
        after_permission = resolve_selection(
            revised, revised_root, revised_duty, run_id="run-or", read=store.read,
        )
        self.assertEqual(after_permission["credential"]["selected_node_id"], "slow")
        with self.assertRaises(ValueError):
            validate_selection_credential(
                revised, revised_root, revised_duty, old_credential,
                run_id="run-or", read=store.read,
            )

    def test_direct_composition_and_root_verification_share_or_gate(self):
        from data_factory.or_selection import (
            resolve_selection, validate_selection_credential,
        )

        nodes = self._or_nodes(root_dependency="slow")
        original = NodeGraph("or-task", nodes, run_id="run-or")
        fast_ev = self._or_evidence("fast", outputs=("value",))
        slow_ev = self._or_evidence("slow", outputs=("value",))
        graph = original.with_evidence(fast_ev).with_evidence(slow_ev)
        root = graph.nodes[0]
        duty = root.obligations[0]
        credential = resolve_selection(
            graph, root, duty, run_id="run-or",
            decision={"decided_by": "L2", "selected_node_id": "fast",
                      "basis": "L2 reviewed both local alternatives."},
        )["credential"]
        root_ev = self._or_evidence(
            "root", outputs=("value",), checks=("compose",),
            choices=(("alternative", "fast"),),
        )
        graph = graph.with_evidence(root_ev)

        # The selected OR branch and the unselected branch's real dependency
        # edge both remain in the actual contribution closure.
        contributors = graph.composition_contributors(
            "root", selections={"root": {"alternative": "fast"}},
            selection_credentials={("root", "alternative"): credential},
        )
        self.assertEqual(contributors, ["fast", "slow"])
        with self.assertRaisesRegex(ValueError, "differs from its credential"):
            graph.composition_contributors(
                "root", selections={"root": {"alternative": "slow"}},
                selection_credentials={("root", "alternative"): credential},
            )

        read = lambda ref: {"fixture_ref": ref}
        with self.assertRaisesRegex(ValueError, "selection credential is missing"):
            verify_root(graph, original, root_ev, read=read)
        with self.assertRaises(ValueError):
            verify_root(graph, original, root_ev, read=read,
                        selections={("root", "alternative"): {
                            **credential, "basis": {"decision_basis": "tampered"}}})
        basis = verify_root(graph, original, root_ev, read=read,
                            selections={("root", "alternative"): credential})
        self.assertEqual(basis["status"], "VERIFIED")
        self.assertEqual(basis["root_obligations"][0]["selected_child"], "fast")
        self.assertEqual(basis["root_obligations"][0]["contributing_nodes"], ["fast"])
        self.assertEqual(set(basis["closure"]), {"root", "fast", "slow"})

        # Same text under a different original obligation ID cannot pass root P-01.
        changed = replace(root, obligations=(
            replace(duty, obligation_id="renamed-duty"),
        ))
        original_renamed = NodeGraph(
            "or-task", (changed, nodes[1], nodes[2]), run_id="run-or",
        )
        renamed = verify_root(
            graph, original_renamed, root_ev, read=read,
            selections={("root", "alternative"): credential},
        )
        self.assertEqual(renamed["status"], "FAIL")
        self.assertEqual(renamed["root_obligations"][0]["status"], "FAIL")

        # Missing current graph revision and missing independent child evidence
        # both fail closed; a valid current credential control still passes.
        with self.assertRaisesRegex(ValueError, "current graph"):
            verify_root(graph, original, replace(root_ev, revision=2), read=read,
                        selections={("root", "alternative"): credential})
        unclosed = original
        with self.assertRaises(ValueError):
            verify_root(unclosed, original, root_ev, read=read,
                        selections={("root", "alternative"): credential})
        validate_selection_credential(
            graph, root, duty, credential, run_id="run-or", read=read,
        )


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
