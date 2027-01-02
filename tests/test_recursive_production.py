"""C2 acceptance probes through the normal entry and an in-memory HTTP transport."""

import json
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from jsonschema import ValidationError

from behavior_proto.reverse_ast import elaborate_reverse
from data_factory import incompleteness as c6
from data_factory.common.schema import ROOT, canonical, digest, parse
from data_factory.common.storage import Store
from data_factory.contamination import ExclusionTable
from data_factory.l3_composition import L3Authorization
from data_factory.node_export import (
    consume_guarded_role_supervision, export_guarded_role_supervision,
    export_recursive_diagnostics, validate_node_row,
)
from data_factory.lineage_registry import LineageRegistry
from data_factory.l2_reasoner import initial_fact_source_binding
from data_factory.real_repo_fim import _history_pair, mask_region
from data_factory.recursive_production import ProductionRuntime, SourceGrant
from data_factory.recursive_runtime import Limits
from test_recursive_runtime import part, root
from data_factory.role_schema import l1_child_evidence_key
from data_factory.l1_decomposer import CRITERIA
from data_factory.node_graph import Atomicity, Node, Obligation, Port, Scope


class ProductionEntryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.store = Store(self.path / "store")
        self.config = parse((ROOT / "configs/data_factory.json").read_text())
        self.config["providers"]["reasoning"].update(
            model="fixture-model", base_url="https://fixture.invalid/v1",
        )
        self.config["max_retries"] = 0
        self.wire = []
        self.script = lambda visible: {"bind": {"amount": 7}}
        self.model = "fixture-model"
        self.usage = {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16}
        self.proofs = {}

    @staticmethod
    def visible(body):
        return {key: value for message in body["messages"][1:]
                for key, value in json.loads(message["content"]).items()}

    def transport(self, request):
        body = json.loads(request.content)
        visible = self.visible(body)
        result = {"model": self.model, "usage": self.usage, "choices": [
            {"finish_reason": "stop", "message": {"content": json.dumps(self.script(visible))}},
        ]}
        self.wire.append((body, result))
        return httpx.Response(200, json=result)

    def assess(self, graph, node, parts):
        for spec in parts.values():
            self.proofs[spec["goal"], "check"] = self.store.artifact({"public_fixture_check": spec["goal"]})
        return {
            l1_child_evidence_key(graph, label, parts, parent_id=node.node_id):
            dict.fromkeys(CRITERIA, "Independent fixture assessment.") for label in parts
        }

    def check(self, visible, output):
        goal = visible["goal"]["contract"]
        if output["kind"] == "binding":
            status = "PASS" if output["payload"]["outputs"]["amount"]["value"] == 7 else "FAIL"
        else:
            status = "UNKNOWN"
        return {key: {"verdict": status, "evidence_ref": self.proofs[goal, "check"]}
                for key in visible["goal"]["checks"]}

    def runtime(self, **options):
        goal = root().contract
        self.proofs[goal, "check"] = self.store.artifact({"public_fixture_check": goal})
        transport = options.pop("transport", httpx.MockTransport(self.transport))
        interval = options.pop("min_interval_seconds", 0)
        return ProductionRuntime(
            self.store, run_id="c2", config=self.config, expected_model="fixture-model",
            checker=self.check, assess_parts=self.assess, transport=transport,
            min_interval_seconds=interval, allowed_spdx=("MIT",), **options,
        )

    def grant(self, task, *, content, roles=("L2",), resource="project", identities=("c2-fixture",)):
        ref = self.store.artifact(content)
        license_evidence_ref = self.store.artifact({
            "kind": "source_license_evidence", "content_ref": ref, "license": "MIT",
            "decision": "allowed", "identities": list(identities),
        })
        contamination_evidence_ref = self.store.artifact({
            "kind": "source_contamination_evidence", "content_ref": ref, "status": "clean",
            "matches": [], "exclusion_table_sha256": ExclusionTable.load().sha256,
            "identities": list(identities),
        })
        permission_receipt_ref = self.store.artifact({
            "kind": "source_permission_receipt", "task_id": task, "content_ref": ref,
            "permission": "teacher_context", "resource": resource, "roles": list(roles),
        })
        review = self.store.artifact({
            "task_id": task, "content_ref": ref, "identities": list(identities),
            "license": "MIT", "license_evidence_ref": license_evidence_ref,
            "contamination": "clean", "contamination_evidence_ref": contamination_evidence_ref,
            "permission": "teacher_context", "permission_receipt_ref": permission_receipt_ref,
            "roles": list(roles), "resource": resource,
        })
        return SourceGrant(ref, review)

    def start(self, runtime, task="task", *, entry="L2", extra=(), entry_source="recursive_runtime",
              task_roles=("L1", "L2"), node=None):
        requirements = f"Public requirements for {task}."
        node = node or root(atomic=entry == "L2")
        packet = self.routing_packet(task, node, requirements, semantic=(
            "local_contract" if entry == "L2" else "needs_formalization"
        ))
        runtime.start(task, node, requirements=requirements,
                      routing_source=self.grant(task, content=packet),
                      task_source=self.grant(task, content=requirements, roles=task_roles),
                      artifact_grants=extra, entry_source=entry_source)

    def routing_packet(self, task, node, requirements, *, semantic="local_contract"):
        ref = self.store.artifact({"kind": "offline_reviewed_observations", "task": task})
        return {"task_id": task, "requirements_ref": digest(requirements),
                "root_ref": digest(asdict(node)), "language": "Python", "shape": c6.UNKNOWN,
                "l0_advice": c6.UNKNOWN, "observations": {
                    "semantic": {"value": semantic, "source": "reviewed_contract",
                                 "evidence_ref": ref, "requirement_origin": c6.UNKNOWN},
                    "context": {"value": "sufficient", "source": "context_inventory", "evidence_ref": ref},
                    "dependency": {"value": "closed", "source": "dependency_graph", "evidence_ref": ref},
                    "atomicity": {"value": "atomic" if node.atomicity.is_atomic else "non_atomic",
                                  "source": "atomicity_check", "evidence_ref": ref},
                }}

    def export(self, task):
        target = self.path / f"{task}.jsonl"
        export_recursive_diagnostics(self.store.root, target, run_id="c2", task_id=task)
        return [json.loads(line) for line in target.read_text().splitlines()]

    def test_role2_shapes_and_four_way_reconciliation(self):
        runtime = self.runtime()
        self.start(runtime, "direct")
        self.assertEqual(runtime.run("direct"), "VERIFIED")
        self.start(runtime, "branch", entry="L1")
        split = {
            "first": part("First independent result", "amount-duty"),
            "second": part("Second dependent result", "amount-duty", incoming="first"),
        }
        self.script = lambda visible: {"split": split} if "requirements" in visible else {
            "bind": {"amount": 7}, **({"uses": list(visible["dependencies"])} if visible["dependencies"] else {}),
        }
        self.assertEqual(runtime.run("branch"), "VERIFIED")
        self.assertEqual([len(runtime.queue.graphs.load(task).nodes) for task in ("direct", "branch")], [1, 3])
        calls = []
        for task in ("direct", "branch"):
            receipt, = self.export(task)
            self.assertFalse(receipt["training_eligible"])
            self.assertEqual(receipt["route"]["initial_state"], {
                "root_atomic": task == "direct", "requirements_ref": digest(f"Public requirements for {task}."),
                "test_coverage": c6.UNKNOWN,
            })
            self.assertEqual(receipt["status"], "VERIFIED")
            self.assertEqual(receipt["source_inheritance"]["sources"][0]["contamination_status"], "clear")
            decisions = {e["invocation_id"]: e for e in runtime.events(task) if e["event"] == "DECISION"}
            self.assertEqual(len(receipt["calls"]), len(decisions))
            for call in receipt["calls"]:
                self.assertEqual(call["adapted_ref"], decisions[call["invocation_id"]]["adapted_ref"])
                self.assertEqual(call["graph_revision"], decisions[call["invocation_id"]]["graph_revision"])
                calls.append(call)
        self.assertEqual(len(calls), len(self.wire))
        for call, (request, response) in zip(calls, self.wire):
            attempt, = call["http_attempts"]
            self.assertEqual(self.store.read(attempt["wire_request_ref"]), request)
            self.assertEqual(self.store.read(attempt["wire_response_ref"]), response)
            self.assertEqual(attempt["provider_usage"], self.usage)
            self.assertNotEqual(call["byte_proxy"], self.usage["total_tokens"])
        dependent_request, = [request for call in calls
                              if (request := self.store.read(call["request_ref"])).get("dependencies")]
        self.assertEqual(dependent_request["authorized_dependencies"]["prior"], {"kind": "integer", "value": 7})
        self.assertEqual(self.store.read(dependent_request["dependencies"]["prior"])["value"], 7)

    def test_c6_backfill_counts_and_joint_distribution(self):
        manifests = sorted((ROOT / "reports/data_factory").glob("P1_05_*_TARGETS_20261229.json"))
        rows = c6.backfill(manifests)
        saved = ROOT / "reports/data_factory/C6_TARGET_ASSESSMENTS_20270101.jsonl"
        self.assertEqual(saved.read_text(), "".join(canonical(row) + "\n" for row in rows))
        self.assertEqual(len(rows), 60)
        report = c6.distribution(rows, soft_targets={"micro_region": 0.2})
        self.assertEqual(report["shape_totals"], dict.fromkeys(c6.SHAPES + (c6.UNKNOWN,), 0)
                         | {"function_body": 48, "related_functions": 12})
        self.assertEqual(report["share_minus_target"], {"micro_region": -0.2})
        for language, cells in report["shape_by_language"].items():
            self.assertEqual(sum(cells.values()), 12)
            self.assertEqual(cells["related_functions"], 12 if language == "java" else 0)
        for row in rows:
            self.assertFalse(row["training_eligible"])
            self.assertNotIn("negative_sample", row)
            self.assertEqual(set(row["assessment"]), set(c6.DIMENSIONS))
            self.assertEqual(row["assessment"]["difficulty"], dict.fromkeys(c6.DIFFICULTIES, "UNKNOWN"))
            self.assertTrue(all(row["assessment"][key] == "UNKNOWN" for key in c6.DIMENSIONS[:-1]))

    def test_c6_unknowns_and_difficulty_schema(self):
        self.assertEqual(c6.assess({}), dict.fromkeys(c6.DIMENSIONS[:-1], "UNKNOWN") | {
            "difficulty": dict.fromkeys(c6.DIFFICULTIES, "UNKNOWN"),
        })
        ref = self.store.artifact({"kind": "test-difficulty-evidence"})
        estimate = {"value": "medium", "source": "difficulty_rubric", "evidence_ref": ref, "rubric_ref": ref}
        ranked = c6.assess({"estimated": estimate, "target": {
            "value": "high", "source": "operator_target", "evidence_ref": ref,
        }})["difficulty"]
        self.assertEqual(ranked, {"estimated": estimate, "target": {
            "value": "high", "source": "operator_target", "evidence_ref": ref,
        }, "teacher_measured": "UNKNOWN", "student_measured": "UNKNOWN"})
        for invalid in ({"estimated": {**estimate, "source": "mask_scope"}},
                        {"estimated": {**estimate, "value": 0.75}},
                        {"teacher_measured": estimate}, {"negative_sample": True},
                        {"context": {"value": "missing", "source": "context_inventory", "evidence_ref": ref}}):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                c6.assess(invalid)

    def test_c6_same_difficulty_has_different_entries_as_evidence_changes(self):
        node = root(atomic=True)
        facts = self.routing_packet("pair", node, "Compare the local terms.")["observations"]
        ref = facts["context"]["evidence_ref"]
        facts["target"] = {"value": "medium", "source": "operator_target", "evidence_ref": ref}
        for semantic, entry in (("needs_formalization", "L1"), ("local_contract", "L2"),
                                ("verified_behavior", "L3")):
            with self.subTest(semantic=semantic):
                facts["semantic"]["value"] = semantic
                facts["completion"] = {
                    "value": "implementation_missing", "source": "mask_scope", "evidence_ref": ref,
                }
                for difficulty in ("low", "medium", "high"):
                    facts["target"]["value"] = difficulty
                    decision = c6.decide(c6.assess(facts), root_atomic=True, advice=c6.UNKNOWN)
                    self.assertEqual(decision["entry"], entry)

    def test_c6_five_shapes_run_guarded_routing(self):
        behavior, _, _ = elaborate_reverse("def rule() -> int: return 7")
        behavior_ref = self.store.artifact(behavior)
        evidence = self.store.artifact({"kind": "offline_behavior_check", "result": "PASS"})

        def order(graph, node):
            return {"artifact_kind": "text", "behavior_ref": behavior_ref, "evidence_refs": (evidence,),
                    "authorization": L3Authorization("fixture-edits", reads=("project",), writes=("rule",))}

        def implementation_check(visible, artifact, artifact_ref):
            verdict = "PASS" if artifact["content"] == "7" else "FAIL"
            proof = self.store.artifact({"verdict": verdict, "artifact_ref": artifact_ref})
            return {"checks": {"check": {"verdict": verdict, "evidence_ref": proof}},
                    "writes": ("rule",), "outputs": {"amount": artifact_ref}}

        def script(visible):
            if "lookup_status" in visible:
                return {"observation_ref": visible["observation"]["observation_ref"]}
            if "artifact_kind" in visible:
                return {"implement": "7"}
            if "requirements" in visible:
                return {"split": {
                    "first": part("Initial result", "amount-duty"),
                    "second": part("Use preceding result", "amount-duty", incoming="first"),
                }}
            return {"bind": {"amount": 7}, **({"uses": list(visible["dependencies"])}
                                             if visible["dependencies"] else {})}

        self.script = script
        runtime = self.runtime(offline_implementation_order=order,
                               offline_implementation_check=implementation_check)
        cases = (
            ("micro_region", "Python", "verified_behavior", "L3", ["L3"], "VERIFIED"),
            ("function_body", "Python", "local_contract", "L2", ["L2"], "VERIFIED"),
            ("related_functions", "TypeScript", "needs_formalization", "L1",
             ["L1", "L2", "L2", "L2"], "VERIFIED"),
            ("cross_module", "TypeScript", "needs_formalization", "L0", ["L0"], "INTERACTION_DONE"),
            ("git_revert", "Python", "local_contract", "L2", ["L2"], "VERIFIED"),
        )
        rows = []
        for shape, language, semantic, entry, expected_path, expected_outcome in cases:
            with self.subTest(shape=shape):
                previous_wire_count = len(self.wire)
                task = "probe-" + shape
                node = root(atomic=entry in {"L2", "L3"}, writes=("rule",) if entry == "L3" else ())
                requirements = f"Recover the public amount for {task}."
                packet = self.routing_packet(task, node, requirements, semantic=semantic)
                mask_evidence = self.shape_evidence(shape)
                ref = self.store.artifact(mask_evidence)
                observation = c6.mask_observation(mask_evidence, ref)
                self.assertEqual(observation["value"], shape)
                packet.update(language=language, shape=observation)
                facts = packet["observations"]
                facts["completion"] = {
                    "value": "implementation_missing", "source": "mask_scope", "evidence_ref": ref,
                }
                facts["target"] = {"value": "medium", "source": "operator_target", "evidence_ref": evidence}
                grants = []
                if entry == "L0":
                    facts["context"].update(value="missing", requested_fact="module_owner")
                    grants.append(self.grant(task, content={"facts": {"module_owner": "local"}},
                                             roles=("L0",)))
                if shape == "function_body":
                    packet["l0_advice"] = self.offline_advice(
                        task, requirements, lambda question: {
                            "entry": "L3", "reason": "The public behavior seems complete.",
                        },
                    )
                    packet["teacher_assistance"] = [{
                        "dimension": "semantic", "note": "The fixture thinks behavior is verified.",
                        "source": "offline_fixture", "trace_ref": packet["l0_advice"]["trace_ref"],
                    }]
                    from data_factory import requirement_origin
                    review = requirement_origin.record_review(
                        self.store, reviewer="fixture_requirement_reviewer",
                        requirements_ref=digest(requirements), source_ref=ref, checks={
                            key: {"verdict": "PASS", "observation": "Reviewed fixture requirement."}
                            for key in requirement_origin.REVIEW_CHECKS
                        },
                    )
                    origin, observations = requirement_origin.freeze(
                        self.store, task_id=task, language=language, requirements=requirements,
                        level="R1", purpose="derived", source_ref=ref, construction_ref=ref,
                        originator="fixture_derivation", source_kind="offline_fixture",
                        observations=facts, review_ref=review,
                    )
                    packet.update(requirement_record_ref=origin, observations=observations)
                    facts = observations
                runtime.start(task, node, requirements=requirements,
                              task_source=self.grant(task, content=requirements, roles=c6.ROLES),
                              routing_source=self.grant(task, content=packet), artifact_grants=grants)
                self.assertEqual(runtime.run(task), expected_outcome, runtime.events(task))
                receipt, = self.export(task)
                routing = receipt["route"]["routing"]
                example = receipt["l0_routing_example"]
                self.assertEqual(example["ruling"]["entry"], entry)
                self.assertEqual(example["actual_path"], expected_path)
                self.assertEqual(example["result"], expected_outcome)
                self.assertEqual(example["suggestion"], packet["l0_advice"])
                self.assertEqual(routing["teacher_assistance"], packet.get("teacher_assistance", []))
                self.assertEqual(routing["assessment"]["semantic"], facts["semantic"])
                self.assertEqual(example["ruling"]["advice_comparison"],
                                 "differs" if shape == "function_body" else "UNKNOWN")
                self.assertEqual(receipt["route"]["initial_state"]["requirements_ref"], digest(requirements))
                self.assertEqual(routing["assessment"]["difficulty"]["teacher_measured"], "UNKNOWN")
                self.assertFalse(receipt["training_eligible"])
                self.assertNotIn("negative_sample", example)
                self.assertTrue(receipt["queue_path"])
                self.assertEqual(len(self.wire) - previous_wire_count, len(expected_path))
                for call, (body, _) in zip(receipt["calls"], self.wire[previous_wire_count:]):
                    project = self.visible(body)
                    self.assertNotIn("l0_advice", project)
                    self.assertNotIn("observations", project)
                    self.assertEqual(self.store.read(call["http_attempts"][0]["wire_request_ref"]), body)
                rows.append(routing)
        report = c6.distribution(rows)
        self.assertEqual(report["shape_totals"], dict.fromkeys(c6.SHAPES, 1) | {c6.UNKNOWN: 0})
        self.assertEqual([sum(n > 0 for n in row.values()) for row in report["shape_by_language"].values()],
                         [3, 2])

    def test_c6_caller_and_unbound_evidence_cannot_select_entry(self):
        runtime = self.runtime()
        task, requirements, node = "unbound", "Find the actual public amount.", root(atomic=True)
        packet = self.routing_packet(task, node, requirements)
        grant = self.grant(task, content=requirements)
        valid = self.grant(task, content=packet)
        with self.assertRaises(TypeError):
            runtime.start(task, node, requirements=requirements, task_source=grant,
                          routing_source=valid, entry="L3")
        for invalid in (dict(packet, task_id="other"), dict(packet, requirements_ref=digest("other")),
                        dict(packet, root_ref=digest("other"))):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                runtime.start(task, node, requirements=requirements, task_source=grant,
                              routing_source=self.grant(task, content=invalid))
        self.assertEqual(self.wire, [])
        self.assertIsNone(runtime.queue.graphs.load(task))

    def test_c6_runtime_ruling_precedes_conflicting_l0_advice(self):
        runtime = self.runtime()
        task, requirements, node = "advice-control", "Use the verified local contract.", root(atomic=True)
        packet = self.routing_packet(task, node, requirements)
        packet["l0_advice"] = self.offline_advice(task, requirements, lambda question: {
            "entry": "L3", "reason": "Fixture proposes implementation.",
        })
        runtime.start(task, node, requirements=requirements,
                      task_source=self.grant(task, content=requirements, roles=("L2", "L3")),
                      routing_source=self.grant(task, content=packet))
        self.assertEqual(runtime.run(task), "VERIFIED")
        receipt, = self.export(task)
        example = receipt["l0_routing_example"]
        self.assertEqual(example["suggestion"]["entry"], "L3")
        self.assertEqual(example["ruling"]["entry"], "L2")
        self.assertEqual(example["actual_path"], ["L2"])
        self.assertEqual(len(self.wire), 1)

    def offline_advice(self, task, requirements, advise):
        proposal = advise(requirements)
        invocation = self.store.artifact({
            "kind": "offline_l0_routing_exchange", "requirements_ref": digest(requirements),
            "proposal": proposal, "training_eligible": False,
        })
        return c6.record_l0_advice(
            self.store, task_id=task, requirements_ref=digest(requirements), proposal=proposal,
            source="offline_fixture", invocation_ref=invocation,
        )

    def test_c6_missing_information_remains_unknown_without_authorized_fact(self):
        runtime = self.runtime()
        task, requirements, node = "missing", "Find the missing terms.", root()
        packet = self.routing_packet(task, node, requirements)
        packet["observations"] = {}
        runtime.start(task, node, requirements=requirements,
                      task_source=self.grant(task, content=requirements, roles=("L0",)),
                      routing_source=self.grant(task, content=packet))
        self.script = lambda visible: {"clarify": "Which source defines the missing terms?"}
        self.assertEqual(runtime.run(task), "UNKNOWN")
        receipt, = self.export(task)
        example = receipt["l0_routing_example"]
        self.assertEqual(example["actual_path"], ["L0"])
        self.assertEqual(example["result"], "UNKNOWN")
        self.assertNotIn("negative_sample", example)
        self.assertEqual(receipt["route"]["routing"]["assessment"], c6.assess({}))
        self.assertTrue(any(row["event"] == "ROOT_RECOVERY_UNRESOLVED"
                            for row in receipt["execution_path"]))

    def shape_evidence(self, shape):
        if shape == "git_revert":
            parent, child = "a" * 40, "b" * 40
            with (patch("data_factory.real_repo_fim._direct_parent", return_value=parent),
                  patch("data_factory.real_repo_fim.cp.git_show",
                        side_effect=["def rule():\n    return 6\n", "def rule():\n    return 7\n"]),
                  patch("data_factory.real_repo_fim.cp.git_blob", side_effect=[parent, child])):
                pair = _history_pair(self.path, parent, child, "rule.py", symbol="rule")
            self.assertEqual(pair["status"], "paired")
            self.assertTrue(pair["actual_modification"])
            return {"kind": shape, "pair": pair}
        spans = {
            "micro_region": [("rule.py", "def rule():\n    x = 6\n    return x + 1\n", 2, 2)],
            "function_body": [("rule.py", "def rule():\n    x = 6\n    return x + 1\n", 2, 3)],
            "related_functions": [
                ("chain.ts", "function base() {\n  return 6;\n}\nfunction amount() {\n  return base() + 1;\n}\n", i, i)
                for i in (2, 5)
            ],
            "cross_module": [
                ("base.ts", "export function base() {\n  return 6;\n}\n", 2, 2),
                ("amount.ts", "import {base} from './base';\nexport function amount() {\n  return base() + 1;\n}\n", 3, 3),
            ],
        }
        regions = []
        for path, source, start, end in spans[shape]:
            replacement = "// C6_OFFLINE_GAP" if path.endswith(".ts") else None
            region = mask_region(source, start, end, "C6_OFFLINE_GAP", replacement_prefix=replacement)
            self.assertNotEqual(region["masked"], source)
            regions.append({"module": path, "symbol": "base" if start == 2 else "amount",
                            "scope": shape if shape in c6.SHAPES[:2] else "function_body",
                            "span": [start, end], "masked": region["masked"],
                            "removed_ref": digest(region["target"])})
        return {"kind": shape, "regions": regions}

    def test_fixed_template_entry_is_rejected_before_http(self):
        from data_factory import expansion_trial, rd09_trial

        runtime = self.runtime()
        for old in (rd09_trial, expansion_trial):
            name = old.__name__.split(".")[-1]
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "fixed template"):
                    old.run_trial(store_root=self.store.root, production=True)
                with self.assertRaisesRegex(ValueError, "fixed template"):
                    self.start(runtime, entry_source=name)
                self.assertEqual(old.BOUNDARY["source_kind"], "fixed_template_control")
        self.assertEqual(len(self.store.records("quarantine")), 2)
        self.assertEqual(self.wire, [])

    def test_model_mismatch_cannot_decide(self):
        for model in ("unexpected-model", None):
            with self.subTest(model=model):
                runtime = self.runtime()
                self.model = model
                task = "test-" + str(model)
                self.start(runtime, task)
                self.assertEqual(runtime.run(task), "UNKNOWN")
                receipt, = self.export(task)
                call, = receipt["calls"]
                self.assertIsNone(call["decision"])
                self.assertEqual(call["http_attempts"][0]["served_model"], model)

    def test_missing_usage_is_not_a_byte_proxy(self):
        self.usage = None
        runtime = self.runtime()
        self.start(runtime)
        self.assertEqual(runtime.run("task"), "VERIFIED")
        receipt, = self.export("task")
        call, = receipt["calls"]
        self.assertGreater(call["byte_proxy"], 16)
        self.assertIsNone(call["http_attempts"][0]["provider_usage"])

    def test_teacher_reads_only_authorized_artifact_content(self):
        runtime = self.runtime()
        permitted = self.grant("task", content={"amount": 7})
        self.start(runtime, extra=[
            permitted,
            self.grant("task", content={"marker": "WRONG_ROLE"}, roles=("L1",)),
            self.grant("task", content={"marker": "WRONG_RESOURCE"}, resource="other"),
        ])
        def read_amount(visible):
            approved = visible["authorized_artifacts"][permitted.content_ref]
            return {"bind": {"amount": approved["amount"]}}
        self.script = read_amount
        self.assertEqual(runtime.run("task"), "VERIFIED")
        actual = self.visible(self.wire[0][0])
        self.assertEqual(list(actual["authorized_artifacts"].values()), [{"amount": 7}])
        receipt, = self.export("task")
        self.assertNotIn("WRONG_ROLE", json.dumps(receipt))
        self.assertNotIn("WRONG_RESOURCE", json.dumps(receipt))

    def test_missing_or_excluded_source_blocks_admission(self):
        runtime = self.runtime()
        exclusion = runtime.exclusion.names[0]
        grant = self.grant("task", content="any", identities=(exclusion,))
        with self.assertRaisesRegex(ValueError, "source is excluded"):
            self.start(runtime, extra=[grant])
        self.assertEqual(self.wire, [])
        self.assertEqual(runtime.events("task")[0]["event"], "ADMISSION_REJECTED")

    def test_budget_exhaustion_stops_without_completion(self):
        runtime = self.runtime(max_model_calls=1)
        self.start(runtime, "consumes")
        self.assertEqual(runtime.run("consumes"), "VERIFIED")
        self.start(runtime)
        self.assertEqual(runtime.run("task"), "STOPPED_BUDGET")
        receipt, = self.export("task")
        self.assertEqual(receipt["status"], "STOPPED_BUDGET")
        self.assertIsNone(receipt["calls"][0]["decision"])
        self.assertEqual(receipt["calls"][0]["http_attempts"], [])
        self.assertEqual(len(self.wire), 1)

    def test_missing_route_is_rejected_by_runtime_and_export(self):
        runtime = self.runtime()
        self.start(runtime)
        with self.store.connect() as db:
            db.execute("DELETE FROM recursive_events WHERE event='ADMITTED' AND task_id='task'")
        with self.assertRaisesRegex(ValueError, "durable route"):
            runtime.run("task")
        with self.assertRaisesRegex(ValueError, "durable route"):
            self.export("task")
        self.assertEqual(self.wire, [])

    def test_transient_retry_has_separate_http_attempts(self):
        self.config["max_retries"] = 1
        failures = []
        def flaky(request):
            if not failures:
                failures.append(True)
                return httpx.Response(429, headers={"Retry-After": "0"})
            return self.transport(request)
        runtime = self.runtime(transport=httpx.MockTransport(flaky))
        self.start(runtime)
        self.assertEqual(runtime.run("task"), "VERIFIED")
        receipt, = self.export("task")
        call, = receipt["calls"]
        self.assertEqual([attempt["http_status"] for attempt in call["http_attempts"]], [429, 200])
        self.assertIsNotNone(call["model_reservation"])

    def test_interrupted_http_keeps_reservation_after_restart(self):
        def interrupt(request):
            raise KeyboardInterrupt

        runtime = self.runtime(transport=httpx.MockTransport(interrupt))
        self.start(runtime)
        with self.assertRaises(KeyboardInterrupt):
            runtime.run("task")
        restarted = self.runtime()
        self.assertEqual(restarted.run("task"), "INTERRUPTED")
        receipt, = self.export("task")
        call, = receipt["calls"]
        attempt, = call["http_attempts"]
        self.assertTrue(attempt["started"])
        self.assertIsNone(attempt["provider_usage"])
        self.assertIsNone(call["decision"])
        self.assertEqual(self.wire, [])

    def test_shared_rate_gate_stops_before_deadline_without_sending(self):
        runtime = self.runtime(min_interval_seconds=60, limits=Limits(max_seconds=30))
        self.start(runtime, "first")
        self.assertEqual(runtime.run("first"), "VERIFIED")
        other_worker = self.runtime(min_interval_seconds=60, limits=Limits(max_seconds=30))
        self.start(other_worker)
        self.assertEqual(other_worker.run("task"), "STOPPED_BUDGET")
        receipt, = self.export("task")
        attempt, = receipt["calls"][0]["http_attempts"]
        self.assertFalse(attempt["started"])
        self.assertEqual(len(self.wire), 1)

    def test_transport_unknown_never_retries_without_a_response(self):
        self.config["max_retries"] = 2
        entered = []
        def timed_out(request):
            entered.append(True)
            raise httpx.ReadTimeout("fake read timeout", request=request)

        runtime = self.runtime(transport=httpx.MockTransport(timed_out))
        self.start(runtime)
        self.assertEqual(runtime.run("task"), "UNKNOWN")
        receipt, = self.export("task")
        attempt, = receipt["calls"][0]["http_attempts"]
        self.assertTrue(attempt["started"])
        self.assertEqual(attempt["http_status"], "TRANSPORT_UNKNOWN")
        self.assertIsNone(attempt["provider_usage"])
        self.assertEqual(len(entered), 1)

    def test_initial_facts_recovery_round_projects_version_bound_fact(self):
        runtime = self.runtime()
        task = "t5-recovery"
        project = self.grant(task, content={"facts": {"local_context": 7}}, roles=("L0", "L2"))
        prior_project = self.grant(task, content={"facts": {"prior": 5}}, roles=("L0",))
        unauthorized = self.grant(task, content={"facts": {"secret_fact": 99}}, roles=("L1",))

        def script(visible):
            if "requested_fact" in visible:
                status = visible.get("lookup_status")
                if status == "pending":
                    return {"lookup": {"tool": "project_artifact",
                                       "query": {"requested_fact": visible["requested_fact"]}}}
                if status == "found":
                    return {"observation_ref": visible["observation"]["observation_ref"]}
                return {"clarify": "Which local_context is authoritative?"}
            if "requirements" in visible:
                return {"split": {
                    "source": part("Upstream amount branch", "amount-duty"),
                    "missing": part("Missing local branch", "amount-duty", incoming="source",
                                    reads=("project",)),
                    "independent": part("Independent sibling branch", "amount-duty"),
                }}
            goal = visible.get("goal", {}).get("contract")
            if goal == "Missing local branch":
                feedback = visible.get("feedback")
                if not feedback:
                    return {"ask": {"question": "Provide prior.", "input_port": "prior"}}
                if feedback.get("kind") == "gap":
                    return {"bind": {
                        "amount": visible["initial_facts"]["local_context"]["fact_value"],
                    }}
                return {"bind": {"amount": 7}}
            return {"bind": {"amount": 7}}

        self.script = script
        self.start(runtime, task, entry="L1", extra=(project, prior_project, unauthorized),
                   task_roles=("L1", "L2", "L0"))
        self.assertEqual(runtime.run(task), "VERIFIED", runtime.events(task)[-6:])
        graph = runtime.queue.graphs.load(task)
        missing = next(node for node in graph.nodes if node.contract == "Missing local branch")
        requests = [
            self.store.read(event["request_ref"]) for event in runtime.events(task)
            if event["event"] == "INVOKED" and event["role"] == "L2"
            and event["node_id"] == missing.node_id
        ]
        self.assertEqual(len(requests), 2)
        second = requests[1]
        self.assertEqual(second["feedback"]["kind"], "gap")
        fact = second["initial_facts"]["local_context"]
        self.assertEqual(fact["fact_value"], 7)
        binding = self.store.read(fact["binding_ref"])
        self.assertEqual({key: value for key, value in binding.items()
                          if key != "source_bindings"}, {
            "task_id": task, "node_id": missing.node_id,
            "graph_revision": graph.revision,
            "node_version": graph.node_version(missing.node_id),
            "fact_key": "local_context", "fact_value_digest": digest(7),
            "source_refs": fact["source_refs"],
        })
        route = self.store.read(runtime._task(task)["route_ref"])
        inheritance = self.store.read(route["source_inheritance_ref"])
        source_entry = next(
            item for item in inheritance["sources"]
            if item["source_snapshot_ref"] == fact["source_refs"][0]
        )
        self.assertEqual(binding["source_bindings"],
                         [initial_fact_source_binding(source_entry)])
        self.assertNotIn("secret_fact", canonical(requests))
        self.assertNotIn("secret_fact", canonical([wire[0] for wire in self.wire]))

    def test_same_key_ask_reuses_current_fact_in_first_and_recovery_rounds(self):
        first_runtime = self.runtime()
        first_task = "same-key-first"
        project = self.grant(
            first_task, content={"facts": {"local_context": 7}},
            roles=("L0", "L2"),
        )

        def first_script(visible):
            feedback = visible.get("feedback")
            if feedback is None:
                return {"ask": {"question": "Provide local_context."}}
            return {"bind": {
                "amount": visible["initial_facts"]["local_context"]["fact_value"],
            }}

        self.script = first_script
        self.start(first_runtime, first_task, entry="L2", extra=(project,),
                   task_roles=("L1", "L2"))
        self.assertEqual(first_runtime.step(first_task), "PROGRESSED")
        first_visible = self.visible(self.wire[-1][0])
        self.assertEqual(first_visible["initial_facts"]["local_context"]["fact_value"], 7)
        self.assertEqual(first_runtime.l0.pending_requests(first_task), [])
        self.assertEqual(first_runtime.queue.get_node(first_task, "root")["status"], "CLAIMED")
        self.assertFalse(any(
            event["event"] == "UPSTREAM_L0" for event in first_runtime.events(first_task)
        ))
        self.assertFalse(any(
            event["event"] == "INVOKED" and event["role"] == "L0"
            for event in first_runtime.events(first_task)
        ))
        self.assertEqual(sum(
            event["event"] == "GAP_NOT_NEEDED"
            for event in first_runtime.events(first_task)
        ), 1)
        self.assertEqual(sum(
            event["event"] == "GAP_NOT_NEEDED"
            for event in first_runtime.l2.events(first_task, "root")
        ), 1)
        with closing(self.store.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM l0_rec_requests").fetchone()[0], 0)
        self.assertEqual(first_runtime.run(first_task), "VERIFIED")
        self.assertFalse(any(
            event["event"] == "INVOKED" and event["role"] == "L0"
            for event in first_runtime.events(first_task)
        ))
        self.assertEqual(sum(
            event["event"] == "GAP_NOT_NEEDED"
            for event in first_runtime.events(first_task)
        ), 1)

        recovery_wire_start = len(self.wire)
        recovery_runtime = self.runtime()
        recovery_task = "same-key-recovery"
        fact_project = self.grant(
            recovery_task, content={"facts": {"local_context": 7}},
            roles=("L0", "L2"),
        )
        incoming_project = self.grant(
            recovery_task, content={"facts": {"incoming": 9}}, roles=("L0",),
        )

        def recovery_script(visible):
            if "lookup_status" in visible:
                if visible.get("lookup_status") == "found":
                    return {"observation_ref": visible["observation"]["observation_ref"]}
                if visible.get("tools"):
                    return {"lookup": {
                        "tool": visible["tools"][0],
                        "query": {"requested_fact": visible["requested_fact"]},
                    }}
                return {"clarify": "Which incoming value applies?"}
            feedback = visible.get("feedback")
            if feedback is None:
                return {"ask": {
                    "question": "Provide incoming.", "input_port": "incoming",
                }}
            if feedback.get("kind") == "gap":
                return {"ask": {
                    "question": "Provide local_context.", "input_port": "local_context",
                }}
            return {"bind": {
                "amount": visible["initial_facts"]["local_context"]["fact_value"],
            }}

        self.script = recovery_script
        node = root(atomic=True, inputs=("incoming", "local_context"))
        self.start(recovery_runtime, recovery_task, entry="L2", node=node,
                   extra=(fact_project, incoming_project),
                   task_roles=("L1", "L2", "L0"))
        self.assertEqual(recovery_runtime.run(recovery_task), "VERIFIED",
                         recovery_runtime.events(recovery_task)[-8:])
        events = recovery_runtime.events(recovery_task)
        self.assertEqual(sum(event["event"] == "UPSTREAM_L0" for event in events), 1)
        self.assertEqual(sum(event["event"] == "GAP_NOT_NEEDED" for event in events), 1)
        gap_event = next(event for event in events if event["event"] == "GAP_NOT_NEEDED")
        self.assertEqual(gap_event["fact_key"], "local_context")
        self.assertFalse(gap_event["request_created"])
        self.assertFalse(gap_event["l0_invoked"])
        l2_requests = [
            self.visible(body) for body, _ in self.wire[recovery_wire_start:]
            if "goal" in self.visible(body)
        ]
        self.assertEqual(len(l2_requests), 3)
        for visible in l2_requests[:2]:
            self.assertEqual(
                visible["initial_facts"]["local_context"]["fact_value"], 7,
            )
        self.assertEqual(l2_requests[1]["feedback"]["kind"], "gap")
        self.assertEqual(l2_requests[1]["feedback"]["fact_key"], "incoming")
        with closing(self.store.connect()) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM l0_rec_responses WHERE task_id=?",
                (recovery_task,),
            ).fetchone()[0], 1)
        self.assertEqual(recovery_runtime.l0.pending_requests(recovery_task), [])

    def test_same_key_ask_missing_revoked_and_conflicting_facts_still_open_gap(self):
        cases = {
            "missing": (),
            "revoked": (),
            "conflict": (),
        }
        for label in cases:
            with self.subTest(fact_state=label):
                runtime = self.runtime()
                task = "same-key-" + label
                wire_before = len(self.wire)
                extra = ()
                if label == "revoked":
                    extra = (self.grant(
                        task, content={"facts": {"local_context": 7}},
                        roles=("L1",),
                    ),)
                elif label == "conflict":
                    extra = (
                        self.grant(task, content={"facts": {"local_context": 7}},
                                   roles=("L0", "L2")),
                        self.grant(task, content={"facts": {"local_context": 8}},
                                   roles=("L0", "L2")),
                    )
                self.script = lambda visible: (
                    {"ask": {"question": "Provide local_context."}}
                    if visible.get("feedback") is None else {"bind": {"amount": 7}}
                )
                self.start(runtime, task, entry="L2", extra=extra,
                           task_roles=("L1", "L2"))
                self.assertEqual(runtime.step(task), "PROGRESSED")
                self.assertEqual(len(runtime.l0.pending_requests(task)), 1)
                events = runtime.events(task)
                self.assertFalse(any(
                    event["event"] == "GAP_NOT_NEEDED" for event in events
                ))
                self.assertFalse(any(
                    event["event"] == "INVOKED" and event["role"] in ("L0", "L1")
                    for event in events
                ))
                self.assertEqual(runtime.queue.get_node(task, "root")["status"], "WAITING")
                visible = self.visible(self.wire[-1][0])
                self.assertNotIn("local_context",
                                 visible.get("initial_facts", {}))
                self.assertEqual(len(self.wire), wire_before + 1)

    def test_dependency_release_projects_minimal_content_and_rejects_tampering(self):
        runtime = self.runtime()
        task = "dependency-release"
        raw_marker = "PRIVATE_UPSTREAM_SOURCE_MARKER"
        project = self.grant(
            task, content={"facts": {"rate": 7}, "private": raw_marker},
            roles=("L0", "L2"), resource="project",
        )

        def script(visible):
            if "requirements" in visible:
                return {"split": {
                    "producer": part("Read local rate", "amount-duty", reads=("project",)),
                    "consumer": part("Use local rate", "amount-duty", incoming="producer"),
                }}
            goal = visible.get("goal", {}).get("contract")
            if goal == "Read local rate":
                return {"bind": {
                    "amount": visible["initial_facts"]["rate"]["fact_value"],
                }}
            if goal == "Use local rate":
                return {
                    "bind": {
                        "amount": visible["authorized_dependencies"]["prior"]["value"],
                    },
                    "uses": list(visible["dependencies"]),
                }
            return {"bind": {"amount": 7}}

        self.script = script
        self.start(runtime, task, entry="L1", extra=(project,),
                   task_roles=("L1", "L2"))
        self.assertEqual(runtime.run(task), "VERIFIED", runtime.events(task)[-8:])
        graph = runtime.queue.graphs.load(task)
        producer = next(node for node in graph.nodes if node.contract == "Read local rate")
        consumer = next(node for node in graph.nodes if node.contract == "Use local rate")
        release_ref = graph.dependency_outputs(consumer.node_id)["prior"]
        release = self.store.read(release_ref)
        self.assertEqual(release["schema"], "minari.dependency-release/1")
        self.assertEqual(release["port"], "amount")
        self.assertEqual(release["producer"]["node_id"], producer.node_id)
        self.assertEqual(release["producer"]["node_version"],
                         graph.node_version(producer.node_id))
        self.assertTrue(release["license"])
        self.assertTrue(any(
            item["source_ref"] == project.review_ref
            and item["license"] == "MIT"
            and item["license_decision"] == "allowed"
            for item in release["license"]
        ))
        self.assertIn(project.review_ref, release["provenance"]["source_refs"])
        self.assertFalse(release["training_eligible"])
        self.assertFalse(release["production_enabled"])
        self.assertFalse(release["formal_export"])

        consumer_invoked = next(
            event for event in runtime.events(task)
            if event["event"] == "INVOKED" and event["node_id"] == consumer.node_id
        )
        self.assertNotIn(project.review_ref, consumer_invoked["source_refs"])
        consumer_request = self.store.read(consumer_invoked["request_ref"])
        self.assertEqual(consumer_request["authorized_dependencies"],
                         {"prior": {"kind": "integer", "value": 7}})
        self.assertEqual(consumer_request["dependencies"], {"prior": release_ref})
        self.assertNotIn(raw_marker, canonical(consumer_request))
        permission = self.store.read(consumer_invoked["permission_ref"])
        self.assertEqual(permission["dependency_releases"]["prior"]["release_ref"],
                         release_ref)
        self.assertEqual(
            permission["dependency_releases"]["prior"]["provenance_digest"],
            digest(release["provenance"]),
        )
        consumer_wire = [
            body for body, _ in self.wire
            if "goal" in self.visible(body)
            and self.visible(body)["goal"]["contract"] == "Use local rate"
        ]
        self.assertEqual(len(consumer_wire), 1)
        visible = self.visible(consumer_wire[0])
        self.assertEqual(visible["authorized_dependencies"],
                         {"prior": {"kind": "integer", "value": 7}})
        self.assertNotIn(raw_marker, canonical(visible))
        for hidden in ("license", "provenance", "permission_ref", "output_ref"):
            self.assertNotIn(hidden, visible)

        evidence_row = self.store.connect().execute(
            "SELECT evidence FROM node_graph_evidence WHERE run_id=? AND task_id=? "
            "AND node_id=?", ("c2", task, producer.node_id),
        ).fetchone()
        original_evidence = evidence_row[0]
        base_visible = {
            key: value for key, value in consumer_request.items()
            if not key.startswith("authorized_")
        }
        bad_releases = {
            "removed": (release["output_ref"], "release is missing or invalid"),
            "version": (
                self.store.artifact({
                    **release,
                    "producer": {
                        **release["producer"],
                        "node_version": release["producer"]["node_version"] + 1,
                    },
                }),
                "producer version",
            ),
            "swapped_producer": (
                self.store.artifact({
                    **release,
                    "producer": {**release["producer"], "node_id": "other-node"},
                }),
                "producer version",
            ),
            "provenance": (
                self.store.artifact({
                    **release,
                    "provenance": {
                        **release["provenance"],
                        "source_refs": [
                            *release["provenance"]["source_refs"], "forged:source",
                        ],
                    },
                }),
                "provenance",
            ),
            "license": (
                self.store.artifact({
                    **release,
                    "license": [
                        {**entry, "license_decision": "denied"}
                        if index == 0 else entry
                        for index, entry in enumerate(release["license"])
                    ],
                }),
                "license",
            ),
            "output": (
                self.store.artifact({**release, "value": 999}),
                "output binding",
            ),
        }
        wire_count = len(self.wire)
        for label, (bad_ref, reason) in bad_releases.items():
            with self.subTest(release=label):
                evidence = parse(original_evidence)
                evidence["outputs"] = [
                    [port, bad_ref if port == "amount" else ref]
                    for port, ref in evidence["outputs"]
                ]
                with closing(self.store.connect()) as db, db:
                    db.execute(
                        "UPDATE node_graph_evidence SET evidence=? "
                        "WHERE run_id=? AND task_id=? AND node_id=?",
                        (canonical(evidence), "c2", task, producer.node_id),
                    )
                try:
                    tampered_visible = {
                        **base_visible,
                        "dependencies": {"prior": bad_ref},
                    }
                    with self.assertRaisesRegex(ValueError, reason):
                        runtime._project_teacher(
                            task, consumer.node_id, "L2", tampered_visible,
                        )
                finally:
                    with closing(self.store.connect()) as db, db:
                        db.execute(
                            "UPDATE node_graph_evidence SET evidence=? "
                            "WHERE run_id=? AND task_id=? AND node_id=?",
                            (original_evidence, "c2", task, producer.node_id),
                        )
                self.assertEqual(len(self.wire), wire_count)

    def test_source_grant_tamper_matrix_rejects_before_any_teacher_call(self):
        cases = {
            "license_decision": ("lic", {"decision": "denied"}, "source license evidence"),
            "license_content": (
                "lic_content", self.store.artifact({"x": 1}), "source license evidence",
            ),
            "license_not_allowlisted": (
                "license_name", "GPL-3.0-only", "license permission is unresolved",
            ),
            "contamination_dirty": (
                "cont", {"status": "dirty"}, "source contamination evidence",
            ),
            "contamination_matches": (
                "cont", {"matches": ["reserved-family"]}, "source contamination evidence",
            ),
            "contamination_table": (
                "cont", {"exclusion_table_sha256": "0" * 64},
                "source contamination evidence",
            ),
            "permission_task": (
                "perm", {"task_id": "other-task"}, "source permission receipt",
            ),
            "permission_roles": (
                "perm", {"roles": ["L1"]}, "source permission receipt",
            ),
            "permission_resource": (
                "perm", {"resource": "other"}, "source permission receipt",
            ),
            "permission_content": (
                "perm_content", self.store.artifact({"x": 2}),
                "source permission receipt",
            ),
            "swapped_content": (
                "swap", {"facts": {"safe": 2}}, "source license evidence",
            ),
            "evaluator_field": (
                "evaluator", {"facts": {"safe": 1}, "hidden_tests": ["secret"]},
                "source contains evaluator fields",
            ),
            "excluded_identity": (
                "identity", ExclusionTable.load().names[0], "source is excluded",
            ),
        }
        for label, (kind, patch, reason) in cases.items():
            with self.subTest(case=label):
                task = "source-" + label
                base = self.grant(
                    task, content={"facts": {"safe": 1}}, roles=("L2",),
                    identities=("c2-fixture",),
                )
                review = self.store.read(base.review_ref)
                license_evidence = self.store.read(review["license_evidence_ref"])
                contamination = self.store.read(review["contamination_evidence_ref"])
                permission = self.store.read(review["permission_receipt_ref"])
                content_ref = base.content_ref
                if kind == "lic":
                    license_evidence = {**license_evidence, **patch}
                elif kind == "lic_content":
                    license_evidence = {**license_evidence, "content_ref": patch}
                elif kind == "license_name":
                    review["license"] = patch
                    license_evidence = {**license_evidence, "license": patch}
                elif kind == "cont":
                    contamination = {**contamination, **patch}
                elif kind == "perm":
                    permission = {**permission, **patch}
                elif kind == "perm_content":
                    permission = {**permission, "content_ref": patch}
                elif kind == "swap":
                    content_ref = self.store.artifact(patch)
                    review["content_ref"] = content_ref
                elif kind == "evaluator":
                    content_ref = self.store.artifact(patch)
                    review["content_ref"] = content_ref
                    license_evidence = {**license_evidence, "content_ref": content_ref}
                    contamination = {**contamination, "content_ref": content_ref}
                    permission = {**permission, "content_ref": content_ref}
                elif kind == "identity":
                    review["identities"] = [patch]
                review["license_evidence_ref"] = self.store.artifact(license_evidence)
                review["contamination_evidence_ref"] = self.store.artifact(contamination)
                review["permission_receipt_ref"] = self.store.artifact(permission)
                grant = SourceGrant(content_ref, self.store.artifact(review))
                runtime = self.runtime()
                with self.assertRaisesRegex(ValueError, reason):
                    self.start(runtime, task, entry="L2", extra=(grant,),
                               task_roles=("L1", "L2"))
                self.assertEqual(self.wire, [])
                events = runtime.events(task)
                self.assertEqual(events[0]["event"], "ADMISSION_REJECTED")

    def test_l0d05_rebind_impact_permission_and_duplicate_readback(self):
        runtime = self.runtime()
        task = "l0d05-rebind"

        def script(visible):
            if "lookup_status" in visible:
                if visible.get("lookup_status") == "found":
                    return {"observation_ref": visible["observation"]["observation_ref"]}
                if visible.get("tools"):
                    return {"lookup": {
                        "tool": visible["tools"][0],
                        "query": {"requested_fact": visible["requested_fact"]},
                    }}
                return {"clarify": "What local_context should be used?"}
            if "requirements" in visible:
                return {"split": {
                    "target": part("Ask local context", "amount-duty", reads=("project",)),
                    "sibling": part("Independent sibling", "amount-duty"),
                }}
            goal = visible.get("goal", {}).get("contract")
            if goal == "Ask local context":
                feedback = visible.get("feedback")
                if not feedback or feedback.get("kind") == "gap_expired":
                    return {"ask": {"question": "What local_context should be used?"}}
                if feedback.get("kind") == "gap":
                    return {"bind": {"amount": feedback["fact_value"]}}
            return {"bind": {"amount": 7}}

        self.script = script
        self.start(runtime, task, entry="L1", task_roles=("L1", "L2", "L0"))
        self.assertEqual(runtime.run(task), "WAITING", runtime.events(task)[-8:])
        first, = runtime.l0.pending_requests(task)
        self.assertEqual(
            [step["stage"] for step in runtime.l0.steps(first["request_id"])],
            ["PROJECT_ARTIFACT", "AUTHORIZED_TOOL", "ASK_USER"],
        )
        graph = runtime.queue.graphs.load(task)
        target = next(node for node in graph.nodes if node.contract == "Ask local context")
        sibling = next(node for node in graph.nodes if node.contract == "Independent sibling")
        original_revision = graph.revision
        target_version = runtime.queue.get_node(task, target.node_id)["node_version"]
        self.assertEqual(runtime.queue.get_node(task, sibling.node_id)["status"], "VERIFIED")

        def reviewed(request):
            return self.grant(task, content={
                "request": runtime._clarification_binding(request),
                "facts": {"local_context": 7},
            }, roles=("L0", "L2"), resource="project")

        old_approval = reviewed(first)
        revised_nodes = [
            replace(node, contract=node.contract + " revised")
            if node.node_id == sibling.node_id else node
            for node in graph.nodes
        ]
        self.proofs["Independent sibling revised", "check"] = self.store.artifact({
            "public_fixture_check": "Independent sibling revised",
        })
        runtime.queue.revise_graph(task, revised_nodes, expected_revision=graph.revision)
        with self.assertRaisesRegex(ValueError, "stale"):
            runtime.respond(first["request_id"], invocation_id="old-direct",
                            source=old_approval)
        self.assertEqual(runtime.run(task), "WAITING", runtime.events(task)[-8:])
        current, = runtime.l0.pending_requests(task)
        self.assertNotEqual(current["request_id"], first["request_id"])
        self.assertEqual(current["graph_revision"], original_revision + 1)
        self.assertEqual(runtime.queue.get_node(task, target.node_id)["node_version"],
                         target_version)
        self.assertEqual(runtime.l0.get_request(first["request_id"])["status"], "ABANDONED")

        with self.assertRaisesRegex(ValueError, "binding"):
            runtime.respond(current["request_id"], invocation_id="unbound",
                            source=old_approval)
        denied = self.grant(task, content={
            "request": runtime._clarification_binding(first),
            "facts": {"local_context": 7},
        }, roles=("L0",), resource="project")
        with self.assertRaisesRegex(ValueError, "permissions"):
            runtime.respond(current["request_id"], invocation_id="denied",
                            source=denied, rebind_from=first["request_id"])
        self.assertIsNone(runtime.l0.response_for_request(current["request_id"]))
        self.assertEqual(runtime.queue.get_node(task, target.node_id)["status"], "WAITING")

        response = runtime.respond(
            current["request_id"], invocation_id="rebind",
            source=old_approval, rebind_from=first["request_id"],
        )
        self.assertEqual(response["request_id"], current["request_id"])
        self.assertEqual(response["work_item_id"], current["work_item_id"])
        wake = next(
            event for event in runtime.l0.events(task)
            if event["event"] == "L0_WAKE_ACCEPTED"
            and event["request_id"] == current["request_id"]
        )
        self.assertIn("rebind_ref", wake["detail"])
        self.assertEqual(runtime.l0.pending_requests(task), [])
        self.assertEqual(runtime.queue.get_node(task, target.node_id)["status"], "READY")

        events_before = runtime.events(task)
        l0_events_before = runtime.l0.events(task)
        duplicate = runtime.respond(
            current["request_id"], invocation_id="rebind",
            source=old_approval, rebind_from=first["request_id"],
        )
        self.assertEqual(duplicate, response)
        self.assertEqual(runtime.events(task), events_before)
        self.assertEqual(runtime.l0.events(task), l0_events_before)
        with self.assertRaisesRegex(ValueError, "already settled"):
            runtime.respond(current["request_id"], invocation_id="after-settled",
                            source=reviewed(current))
        self.assertEqual(runtime.run(task), "VERIFIED", runtime.events(task)[-8:])

    def test_v02_l0_protocol_error_stays_unknown_without_fact_fail_or_l1_dispatch(self):
        runtime = self.runtime()
        task = "v02-protocol"

        def script(visible):
            if "lookup_status" in visible:
                return {
                    "lookup": {
                        "tool": "not-a-tool",
                        "query": {"requested_fact": visible["requested_fact"]},
                    },
                    "conclusion": "speculated value",
                }
            return {"ask": {"question": "Provide local_context."}}

        self.script = script
        self.start(runtime, task, entry="L2", task_roles=("L1", "L2", "L0"))
        self.assertEqual(runtime.run(task), "UNKNOWN", runtime.events(task)[-8:])
        events = runtime.events(task)
        self.assertFalse(any(event["event"] == "DOWNSTREAM_L2" for event in events))
        self.assertFalse(any(event["event"] == "GAP_NOT_NEEDED" for event in events))
        self.assertFalse(any(
            event["event"] == "INVOKED" and event["role"] == "L1"
            for event in events
        ))
        terminal = next(event for event in events if event["event"] == "TASK_TERMINAL")
        self.assertEqual(terminal["status"], "UNKNOWN")
        self.assertNotIn("speculated value", canonical(events))
        with closing(self.store.connect()) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM l0_rec_responses WHERE task_id=?", (task,),
            ).fetchone()[0], 0)

    def test_direct_nonatomic_requires_full_assessment_for_credential(self):
        runtime = self.runtime()
        runtime.assess_direct = lambda graph, node, raw: dict.fromkeys(CRITERIA, True)
        self.script = lambda visible: (
            {"direct": "Independent assessment establishes atomicity."}
            if "requirements" in visible else {"bind": {"amount": 7}}
        )
        self.start(runtime, "d03-direct", entry="L1")
        self.assertEqual(runtime.run("d03-direct"), "VERIFIED", runtime.events("d03-direct")[-6:])
        graph = runtime.queue.graphs.load("d03-direct")
        self.assertEqual((graph.revision, len(graph.nodes)), (1, 1))
        events = runtime.events("d03-direct")
        credentials = [event for event in events if event["event"] == "ATOMICITY_CREDENTIAL"]
        assessed = [event for event in events if event["event"] == "ATOMICITY_ASSESSED"]
        self.assertTrue(credentials and assessed)
        credential = self.store.read(credentials[0]["evidence_ref"])
        self.assertEqual(credential["kind"], "trusted_atomicity")
        self.assertEqual(credential["assessment_ref"], assessed[0]["evidence_ref"])
        self.assertEqual(credential["contract_digest"], digest(asdict(graph.nodes[0])))
        self.assertTrue(all(credential["atomicity"][key] is True for key in CRITERIA))

        missing = self.runtime()
        missing.assess_direct = lambda graph, node, raw: dict.fromkeys(CRITERIA, "UNKNOWN")
        self.script = lambda visible: {"direct": "No independent evidence."}
        self.start(missing, "d03-missing", entry="L1")
        self.assertEqual(missing.run("d03-missing"), "UNKNOWN")
        missing_events = missing.events("d03-missing")
        self.assertTrue(any(event["event"] == "ATOMICITY_EVIDENCE_MISSING"
                            for event in missing_events))
        self.assertFalse(any(event["event"] in ("ATOMICITY_CREDENTIAL", "DIRECT", "GRAPH_REVISED")
                             for event in missing_events))

    def test_or_root_pending_allocation_and_unselected_branch_exclusion(self):
        task = "or-root"
        duty = "opaque-duty-7c1e"
        root_goal = "OR root fixture"
        left_goal = "Atomic OR left fixture"
        right_goal = "Atomic OR right fixture"
        self.proofs[root_goal, "check"] = self.store.artifact({"public_fixture_check": root_goal})
        node = Node(
            "root", root_goal, Scope(reads=("project",), writes=()), ("check",),
            Atomicity(False, False, True, True, "Needs decomposition."),
            outputs=(Port("amount", "integer"),),
            obligations=(Obligation(duty, "Opaque OR duty.", mode="OR", checks=("check",),
                                    allocation="pending"),),
        )

        def script(visible):
            if "requested_fact" in visible:
                return {"clarify": "Unselected branch stays waiting."}
            if "requirements" in visible:
                return {"split": {
                    "left": part(left_goal, duty),
                    "right": part(right_goal, duty),
                }}
            if visible.get("goal", {}).get("contract") == right_goal:
                return {"ask": {"question": "Unselected branch needs a fact."}}
            return {"bind": {"amount": 7}}

        self.script = script
        runtime = self.runtime()
        self.start(runtime, task, entry="L1", node=node, task_roles=("L1", "L2", "L0"))
        self.assertEqual(runtime.run(task), "VERIFIED", runtime.events(task)[-6:])
        graph = runtime.queue.graphs.load(task)
        root_node = next(item for item in graph.nodes if item.node_id == graph.root_id)
        left = next(item for item in graph.nodes if item.contract == left_goal)
        right = next(item for item in graph.nodes if item.contract == right_goal)
        obligation = root_node.obligations[0]
        self.assertEqual((obligation.obligation_id, obligation.mode, obligation.allocation),
                         (duty, "OR", "assigned"))
        self.assertEqual(set(obligation.children), {left.node_id, right.node_id})
        receipt = self.store.read(next(event["receipt_ref"] for event in runtime.events(task)
                                       if event["event"] == "ROOT_VERIFIED"))
        record = receipt["root_obligations"][0]
        self.assertEqual(receipt["original_obligations"], [duty])
        self.assertEqual((record["obligation_id"], record["mode"], record["status"]),
                         (duty, "OR", "PASS"))
        self.assertEqual(record["selected_child"], left.node_id)
        self.assertEqual(record["contributing_nodes"], [left.node_id])
        self.assertEqual(graph.composition_contributors(graph.root_id), [left.node_id])
        unselected = runtime.l0.node_state(task, right.node_id)
        self.assertNotIn(unselected["status"], ("VERIFIED", "FAILED_TERMINAL"))

    def test_guarded_role_supervision_export_and_readback(self):
        runtime = self.runtime()
        self.script = lambda visible: {"bind": {"amount": 7}}
        self.start(runtime, "role-export")
        self.assertEqual(runtime.run("role-export"), "VERIFIED")
        registry = LineageRegistry(self.path / "lineage-registry.sqlite")
        registry.register_source("role-export-source", evidence_ref="source-evidence")
        registry.register_family("role-export-family", evidence_ref="family-evidence")
        registration = registry.register_task(
            "role-export", run_id="c2", source_ref="role-export-source",
            family_ref="role-export-family", evidence_ref="task-evidence",
        )
        registry.record_usage(component_ref=registration["component_id"], split="train",
                              evidence_ref="usage-evidence")
        destination = self.path / "role-view"
        manifest = export_guarded_role_supervision(
            self.store.root, destination, run_id="c2", task_id="role-export",
            lineage=registry, forbidden_tokens={"*": ["role-export-secret"]},
        )
        self.assertEqual(manifest["export_scope"], "isolated_preview")
        self.assertEqual(manifest["formal_admission"], {"status": "not_admitted"})
        self.assertFalse(manifest["training_eligible"])
        self.assertTrue(manifest["reconciliation"]["ok"])
        self.assertEqual(manifest["leak_check"]["status"], "PASS")
        self.assertTrue(manifest["consumable"])
        rows = [parse(line) for line in
                (destination / "rows.jsonl").read_text(encoding="utf-8").splitlines() if line]
        audit_rows = [parse(line) for line in
                      (destination / "audit-rows.jsonl").read_text(encoding="utf-8").splitlines()
                      if line]
        self.assertEqual(manifest["layer_counts"], {"L0": 0, "L1": 0, "L2": 1, "L3": 0})
        self.assertEqual([validate_node_row(row) for row in rows], [[]])
        self.assertTrue(all(row["outcome"]["positive_candidate"] is False for row in rows))
        self.assertEqual([validate_node_row(row) for row in audit_rows],
                         [["guarded_audit_not_training_row"]])
        consumed = consume_guarded_role_supervision(
            destination, reviewed_digests=[digest(row) for row in rows],
            lineage=registry, store_root=self.store.root,
        )
        self.assertEqual(consumed["positive_count"], 0)
        self.assertEqual(len(consumed["consumption"]["review_rows"]), 1)
        self.assertTrue(consumed["store_replayed"])
        formal = consume_guarded_role_supervision(
            destination, scope="formal_training",
            reviewed_digests=[digest(row) for row in rows],
            lineage=registry, store_root=self.store.root,
        )
        self.assertEqual(formal["positive_count"], 0)
        self.assertIn("FORMAL_TRAINING_NOT_ADMITTED",
                      formal["consumption"]["excluded_reason_counts"])

    def _or_guarded_task(self, task, duty="duty-opaque-or-7c1e"):
        root_goal = f"OR root {task}"
        left_goal = f"Atomic OR left {task}"
        right_goal = f"Atomic OR right {task}"
        self.proofs[root_goal, "check"] = self.store.artifact({"public_fixture_check": root_goal})
        node = Node(
            "root", root_goal, Scope(reads=("project",), writes=()), ("check",),
            Atomicity(False, False, True, True, "Needs decomposition."),
            outputs=(Port("amount", "integer"),),
            obligations=(Obligation(duty, "Opaque OR duty.", mode="OR", checks=("check",),
                                    allocation="pending"),),
        )
        def script(visible):
            if "requirements" in visible:
                return {"split": {
                    "left": part(left_goal, duty),
                    "right": part(right_goal, duty),
                }}
            return {"bind": {"amount": 7}}
        return node, duty, left_goal, right_goal, script

    def _or_registry(self, task, name):
        registry = LineageRegistry(self.path / (name + ".sqlite"))
        registry.register_source(name + "-source", evidence_ref="ev:source")
        registry.register_family(name + "-family", evidence_ref="ev:family")
        registration = registry.register_task(
            task, run_id="c2", source_ref=name + "-source",
            family_ref=name + "-family", evidence_ref="ev:task",
        )
        registry.record_usage(component_ref=registration["component_id"], split="train",
                              evidence_ref="ev:usage")
        return registry

    def test_direct_atomicity_credential_full_binding_gates(self):
        from data_factory.l2_reasoner import L2Rejected
        from data_factory.node_graph import NodeGraph
        from data_factory.root_verification import verify_root
        runtime = self.runtime()
        runtime.assess_direct = lambda graph, node, raw: dict.fromkeys(CRITERIA, True)
        self.script = lambda visible: (
            {"direct": "Independent assessment establishes atomicity."}
            if "requirements" in visible else {"bind": {"amount": 7}}
        )
        self.start(runtime, "d02-direct", entry="L1")
        self.assertEqual(runtime.run("d02-direct"), "VERIFIED",
                         runtime.events("d02-direct")[-6:])
        graph = runtime.queue.graphs.load("d02-direct")
        original = runtime.queue.graphs.load("d02-direct", revision=1)
        node = graph.nodes[0]
        evidence = graph.evidence_for(graph.root_id)
        events = runtime.events("d02-direct")
        credential_ref = next(e["evidence_ref"] for e in events
                              if e["event"] == "ATOMICITY_CREDENTIAL")
        assessment_ref = next(e["evidence_ref"] for e in events
                              if e["event"] == "ATOMICITY_ASSESSED")
        credential = self.store.read(credential_ref)
        assessment = self.store.read(assessment_ref)
        self.assertEqual(assessment["run_id"], runtime.run_id)
        self.assertEqual(assessment_ref, credential["assessment_ref"])
        self.assertEqual(graph.run_id, runtime.run_id)
        fresh = NodeGraph(graph.task_id, graph.nodes, graph.revision, run_id=graph.run_id)
        accepted = fresh.with_evidence(evidence, atomicity_credential=credential)
        self.assertEqual(accepted.status(graph.root_id), "VERIFIED")
        basis = verify_root(fresh, original, evidence, read=self.store.read,
                            atomicity_credential=credential)
        self.assertEqual(basis["status"], "VERIFIED")
        self.assertEqual(runtime.l2._atomicity_credential(graph, node, credential_ref),
                         credential)
        mutations = {
            "wrong_run": {**credential, "run_id": "other-run"},
            "wrong_task": {**credential, "task_id": "other-task"},
            "wrong_node": {**credential, "node_id": "other-node"},
            "wrong_node_version": {**credential, "node_version": 2},
            "wrong_graph_revision": {**credential, "graph_revision": graph.revision + 1},
            "wrong_contract_digest": {**credential, "contract_digest": "0" * 64},
            "failed_criterion": {**credential, "atomicity": {
                **credential["atomicity"], "bounded_context": False}},
            "missing_run_id": {k: v for k, v in credential.items() if k != "run_id"},
            "missing_assessment_ref": {k: v for k, v in credential.items()
                                       if k != "assessment_ref"},
            "missing_invocation": {k: v for k, v in credential.items()
                                   if k != "proposal_invocation_id"},
            "boundary_true": {**credential, "training_eligible": True},
        }
        for label, mutated in mutations.items():
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    fresh.with_evidence(evidence, atomicity_credential=mutated)
                with self.assertRaises(ValueError):
                    verify_root(fresh, original, evidence, read=self.store.read,
                                atomicity_credential=mutated)
                ref = self.store.artifact(mutated)
                with self.assertRaises(L2Rejected):
                    runtime.l2._atomicity_credential(graph, node, ref)
        tampered_assessment = {**assessment, "run_id": "other-run"}
        bad_assessment_ref = self.store.artifact(tampered_assessment)
        bad_credential = {**credential, "assessment_ref": bad_assessment_ref}
        with self.assertRaisesRegex(ValueError, "assessment is stale or mismatched"):
            verify_root(fresh, original, evidence, read=self.store.read,
                        atomicity_credential=bad_credential)
        with self.assertRaises(L2Rejected):
            runtime.l2._atomicity_credential(
                graph, node, self.store.artifact(bad_credential))
        unbound = NodeGraph(graph.task_id, graph.nodes, graph.revision)
        with self.assertRaises(ValueError):
            unbound.with_evidence(evidence, atomicity_credential=credential)

    def test_guarded_role_export_not_run_and_manifest_tamper_rejected(self):
        import shutil
        runtime = self.runtime()
        self.script = lambda visible: {"bind": {"amount": 7}}
        self.start(runtime, "export-gates")
        self.assertEqual(runtime.run("export-gates"), "VERIFIED")
        registry = self._or_registry("export-gates", "export-gates-lineage")
        tokens = {"*": ["export-gates-forbidden-token"]}
        good = self.path / "export-good"
        manifest = export_guarded_role_supervision(
            self.store.root, good, run_id="c2", task_id="export-gates",
            lineage=registry, forbidden_tokens=tokens,
        )
        self.assertEqual(manifest["leak_check"]["status"], "PASS")
        self.assertTrue(manifest["consumable"])
        rows = [parse(line) for line in (good / "rows.jsonl").read_text(
            encoding="utf-8").splitlines() if line]
        digests = [digest(row) for row in rows]
        consumed = consume_guarded_role_supervision(
            good, reviewed_digests=digests, lineage=registry, store_root=self.store.root,
            forbidden_tokens=tokens,
        )
        self.assertEqual(consumed["row_count"], len(rows))
        self.assertEqual(consumed["positive_count"], 0)
        self.assertTrue(consumed["store_replayed"])
        formal = consume_guarded_role_supervision(
            good, scope="formal_training", reviewed_digests=digests,
            lineage=registry, store_root=self.store.root, forbidden_tokens=tokens,
        )
        self.assertEqual(formal["positive_count"], 0)
        self.assertIn("FORMAL_TRAINING_NOT_ADMITTED",
                      formal["consumption"]["excluded_reason_counts"])
        not_run = self.path / "export-not-run"
        not_run_manifest = export_guarded_role_supervision(
            self.store.root, not_run, run_id="c2", task_id="export-gates",
            lineage=registry,
        )
        self.assertEqual(not_run_manifest["leak_check"]["status"], "NOT_RUN")
        self.assertIs(not_run_manifest["consumable"], False)
        self.assertEqual(not_run_manifest["non_consumable_reason"], "leak_check_not_run")
        for kwargs in ({}, {"forbidden_tokens": tokens}):
            with self.assertRaisesRegex(ValueError, "non-consumable|leak_check"):
                consume_guarded_role_supervision(
                    not_run, reviewed_digests=digests, lineage=registry,
                    store_root=self.store.root, **kwargs,
                )

        def tamper(name, mutate, *, recompute=True):
            target = self.path / ("tampered-" + name)
            shutil.copytree(good, target)
            manifest_path = target / "manifest.json"
            value = parse(manifest_path.read_text(encoding="utf-8"))
            mutate(value)
            if recompute:
                value["bundle_id"] = digest({key: item for key, item in value.items()
                                             if key != "bundle_id"})
            manifest_path.write_text(canonical(value) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError) as caught:
                consume_guarded_role_supervision(
                    target, reviewed_digests=digests, lineage=registry,
                    store_root=self.store.root, forbidden_tokens=tokens,
                )
            return str(caught.exception)

        cases = {
            "layer_counts": (lambda m: m.__setitem__(
                "layer_counts", {"L0": 999, "L1": 0, "L2": 0, "L3": 0}), "layer counts"),
            "label_counts": (lambda m: m.__setitem__(
                "label_counts", {"quarantine": 999}), "label counts"),
            "bundle_id": (lambda m: m.__setitem__("bundle_id", "0" * 64), "bundle_id"),
            "formal_admission": (lambda m: m.__setitem__(
                "formal_admission", {"status": "admitted"}), "formal admission"),
            "row_count": (lambda m: m.__setitem__("row_count", m["row_count"] + 1),
                          "row count"),
            "reconciliation": (lambda m: m["reconciliation"].__setitem__(
                "row_count", m["reconciliation"]["row_count"] + 1), "reconciliation"),
            "leak_not_run": (lambda m: m["leak_check"].__setitem__("status", "NOT_RUN"),
                             "leak_check"),
            "leak_other": (lambda m: m["leak_check"].__setitem__("status", "OTHER"),
                           "leak_check"),
        }
        for name, (mutate, fragment) in cases.items():
            with self.subTest(tamper=name):
                message = tamper(name, mutate, recompute=name != "bundle_id")
                self.assertIn(fragment, message)
        message = tamper("leak_checked_rows",
                         lambda m: m["leak_check"].__setitem__(
                             "checked_rows", m["leak_check"]["checked_rows"] + 1),
                         recompute=True)
        self.assertIn("leak_check", message)
        tampered = parse((good / "rows.jsonl").read_text(encoding="utf-8").splitlines()[0])
        tampered["outcome"]["positive_candidate"] = True
        self.assertTrue(validate_node_row(tampered))

    def test_or_multi_verified_strategy_uncovered_stop(self):
        runtime = self.runtime()
        node, duty, left_goal, right_goal, script = self._or_guarded_task("or-uncovered")
        self.script = script
        self.start(runtime, "or-uncovered", entry="L1", node=node, task_roles=("L1", "L2"))
        status = runtime.run("or-uncovered")
        self.assertEqual(status, "STRATEGY_UNCOVERED")
        events = runtime.events("or-uncovered")
        uncovered = [e for e in events if e["event"] == "OR_SELECTION_STRATEGY_UNCOVERED"]
        self.assertEqual(len(uncovered), 1)
        self.assertEqual(uncovered[0]["status"], "STRATEGY_UNCOVERED")
        self.assertFalse(any(e["event"] in ("OR_SELECTION", "ROOT_VERIFIED", "REJECTED")
                             for e in events))
        graph = runtime.queue.graphs.load("or-uncovered")
        self.assertIsNone(graph.evidence_for(graph.root_id))
        states = {item["node_id"]: item["status"]
                  for item in runtime.queue.nodes("or-uncovered")}
        self.assertNotIn("FAILED_TERMINAL", states.values())
        self.assertEqual(sum(1 for value in states.values() if value == "VERIFIED"), 2)
        with closing(self.store.connect()) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM recursive_or_selections WHERE run_id=? AND task_id=?",
                ("c2", "or-uncovered"),
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_or_runtime_unique_selection_credential_and_export_attribution(self):
        task = "or-unique-cred"
        runtime = self.runtime()
        node, duty, left_goal, right_goal, base_script = self._or_guarded_task(task)
        def script(visible):
            if "requested_fact" in visible:
                return {"clarify": "The unselected alternative stays waiting."}
            goal = (visible.get("goal") or {}).get("contract")
            if goal == right_goal:
                return {"ask": {"question": "The unselected alternative needs a fact."}}
            return base_script(visible)
        self.script = script
        self.start(runtime, task, entry="L1", node=node, task_roles=("L1", "L2", "L0"))
        self.assertEqual(runtime.run(task), "VERIFIED", runtime.events(task)[-6:])
        graph = runtime.queue.graphs.load(task)
        root_node = next(n for n in graph.nodes if n.node_id == graph.root_id)
        by_goal = {n.contract: n for n in graph.nodes}
        left_id, right_id = by_goal[left_goal].node_id, by_goal[right_goal].node_id
        events = runtime.events(task)
        selections = [e for e in events if e["event"] == "OR_SELECTION"]
        self.assertEqual(len(selections), 1)
        credential = self.store.read(selections[0]["credential_ref"])
        self.assertEqual(credential["decided_by"], "runtime")
        self.assertEqual(credential["decision_owner"], "runtime")
        self.assertEqual(credential["policy"], "runtime.unique_legal_candidate")
        self.assertEqual(credential["selected_node_id"], left_id)
        self.assertEqual(credential["unselected_node_ids"], [right_id])
        self.assertFalse(credential["role_supervision_row"])
        self.assertFalse(credential["training_supervision"])
        self.assertFalse(credential["training_eligible"])
        from data_factory.or_selection import validate_selection_credential
        validate_selection_credential(graph, root_node, root_node.obligations[0], credential)
        receipt = self.store.read(next(e["receipt_ref"] for e in events
                                       if e["event"] == "ROOT_VERIFIED"))
        record = receipt["root_obligations"][0]
        self.assertEqual(receipt["original_obligations"], [duty])
        self.assertEqual((record["status"], record["selected_child"],
                          record["contributing_nodes"]), ("PASS", left_id, [left_id]))
        self.assertEqual(record["selection"]["decided_by"], "runtime")
        self.assertEqual(record["selection"]["policy"], "runtime.unique_legal_candidate")
        registry = self._or_registry(task, "or-unique-lineage")
        dest = self.path / "or-unique-view"
        manifest = export_guarded_role_supervision(
            self.store.root, dest, run_id="c2", task_id=task, lineage=registry,
            forbidden_tokens={"*": ["or-unique-forbidden"]},
        )
        self.assertEqual(manifest["decision_evidence_counts"],
                         {"runtime": 1, "L1": 0, "L2": 0})
        self.assertEqual(len(manifest["decision_evidence"]), 1)
        entry = manifest["decision_evidence"][0]
        self.assertEqual((entry["decided_by"], entry["decision_owner"]),
                         ("runtime", "runtime"))
        self.assertFalse(entry["role_supervision_row"])
        self.assertFalse(entry["training_supervision"])
        rows = [parse(line) for line in (dest / "rows.jsonl").read_text(
            encoding="utf-8").splitlines() if line]
        l1_invoked = [e for e in events if e["event"] == "INVOKED" and e["role"] == "L1"]
        l1_rows = [row for row in rows if row["layer"] == "L1"]
        self.assertEqual(len(l1_rows), len(l1_invoked))
        consumed = consume_guarded_role_supervision(
            dest, reviewed_digests=[digest(row) for row in rows], lineage=registry,
            store_root=self.store.root, forbidden_tokens={"*": ["or-unique-forbidden"]},
        )
        self.assertEqual(consumed["row_count"], len(rows))

    def test_or_injected_l2_decision_selection_and_export(self):
        from data_factory.or_selection import validate_selection_credential
        task = "or-l2-decision"
        decision_ref = self.store.artifact({
            "kind": "offline_l2_or_decision", "task_id": task,
            "basis": "L2 reviewed local behavior of both verified alternatives.",
        })
        requests = []
        def decide(request):
            requests.append(request)
            ranked = sorted(item["node_id"] for item in request["candidates"])
            return {"decided_by": "L2", "selected_node_id": ranked[0],
                    "basis": "L2 reviewed local behavior of both verified alternatives.",
                    "decision_ref": decision_ref}
        runtime = self.runtime(or_selection_decision=decide)
        node, duty, left_goal, right_goal, script = self._or_guarded_task(task)
        self.script = script
        self.start(runtime, task, entry="L1", node=node, task_roles=("L1", "L2"))
        self.assertEqual(runtime.run(task), "VERIFIED", runtime.events(task)[-6:])
        graph = runtime.queue.graphs.load(task)
        root_node = next(n for n in graph.nodes if n.node_id == graph.root_id)
        obligation = root_node.obligations[0]
        events = runtime.events(task)
        selection_events = [e for e in events if e["event"] == "OR_SELECTION"]
        self.assertEqual(len(selection_events), 1)
        credential = self.store.read(selection_events[0]["credential_ref"])
        selected = credential["selected_node_id"]
        unselected = credential["unselected_node_ids"]
        self.assertEqual(len(requests), 1)
        self.assertEqual(len(requests[0]["candidates"]), 2)
        self.assertEqual(credential["run_id"], runtime.run_id)
        self.assertEqual(credential["graph_revision"], graph.revision)
        self.assertEqual(credential["node_id"], graph.root_id)
        self.assertEqual(credential["obligation_id"], duty)
        self.assertEqual(credential["decided_by"], "L2")
        self.assertEqual(credential["decision_owner"], "L2")
        self.assertEqual(credential["decision_evidence_kind"], "L2_role_decision_evidence")
        self.assertEqual(credential["policy"], "L2.local_behavior_decision")
        self.assertEqual(credential["policy_version"], "or-selection-policy/1")
        self.assertEqual(credential["basis"]["decision_ref"], decision_ref)
        self.assertEqual(len(unselected), 1)
        validate_selection_credential(graph, root_node, obligation, credential)
        self.assertTrue(all(graph.evidence_for(child) is not None
                            for child in obligation.children))
        receipt = self.store.read(next(e["receipt_ref"] for e in events
                                       if e["event"] == "ROOT_VERIFIED"))
        record = receipt["root_obligations"][0]
        self.assertEqual(receipt["original_obligations"], [duty])
        self.assertEqual((record["status"], record["selected_child"],
                          record["contributing_nodes"]), ("PASS", selected, [selected]))
        self.assertEqual(record["selection"]["decided_by"], "L2")
        self.assertEqual(set(record["contributing_children"]), set(obligation.children))
        self.assertEqual(graph.composition_contributors(graph.root_id), [selected])
        unselected_state = runtime.queue.get_node(task, unselected[0])
        self.assertEqual(unselected_state["status"], "VERIFIED")
        self.assertFalse(any(e["event"] == "REJECTED" and e["node_id"] == unselected[0]
                             for e in events))
        older = replace(graph, revision=graph.revision + 1)
        with self.assertRaisesRegex(ValueError, "stale|graph_revision"):
            validate_selection_credential(older, root_node, obligation, credential)
        with self.assertRaises(ValueError):
            validate_selection_credential(
                graph, root_node, obligation, {**credential, "run_id": "other-run"})
        changed_obligation = replace(obligation, requirement="Changed OR obligation.")
        with self.assertRaisesRegex(ValueError, "obligation changed"):
            validate_selection_credential(graph, root_node, changed_obligation, credential)
        tampered = {**credential, "selected_node_id": unselected[0]}
        with self.assertRaises(ValueError):
            validate_selection_credential(graph, root_node, obligation, tampered)
        from data_factory.root_verification import verify_root
        original = runtime.queue.graphs.load(task, revision=1)
        root_evidence = graph.evidence_for(graph.root_id)
        with self.assertRaisesRegex(ValueError, "selection credential is missing"):
            verify_root(graph, original, root_evidence, read=self.store.read)
        with self.assertRaises(ValueError):
            verify_root(graph, original, root_evidence, read=self.store.read,
                        selections={(graph.root_id, duty): tampered})
        basis = verify_root(graph, original, root_evidence, read=self.store.read,
                            selections={(graph.root_id, duty): credential})
        self.assertEqual(basis["root_obligations"][0]["selected_child"], selected)
        tampered_bindings = {
            "task": {**credential, "task_id": "other-task"},
            "node": {**credential, "node_id": "other-node"},
            "node_version": {**credential, "node_version": credential["node_version"] + 1},
            "candidate_digest": {**credential, "candidate_set_digest": "0" * 64},
            "owner": {**credential, "decision_owner": "runtime"},
            "policy": {**credential, "policy": "runtime.unique_legal_candidate"},
            "basis": {**credential, "basis": {"decision_basis": "tampered"}},
            "basis_digest": {**credential, "basis_digest": "0" * 64},
            "second_active": {**credential, "selected_node_ids": list(obligation.children)},
        }
        for label, mutated in tampered_bindings.items():
            with self.subTest(tamper=label):
                with self.assertRaises(ValueError):
                    validate_selection_credential(
                        graph, root_node, obligation, mutated, read=self.store.read,
                    )
                with self.assertRaises(ValueError):
                    verify_root(
                        graph, original, root_evidence, read=self.store.read,
                        selections={(graph.root_id, duty): mutated},
                    )
        registry = self._or_registry(task, "or-l2-lineage")
        dest = self.path / "or-l2-view"
        manifest = export_guarded_role_supervision(
            self.store.root, dest, run_id="c2", task_id=task, lineage=registry,
            forbidden_tokens={"*": ["or-l2-forbidden"]},
        )
        self.assertEqual(manifest["decision_evidence_counts"],
                         {"runtime": 0, "L1": 0, "L2": 1})
        entry = manifest["decision_evidence"][0]
        self.assertEqual((entry["decided_by"], entry["decision_owner"]), ("L2", "L2"))
        self.assertFalse(entry["role_supervision_row"])
        self.assertFalse(entry["training_supervision"])
        rows = [parse(line) for line in (dest / "rows.jsonl").read_text(
            encoding="utf-8").splitlines() if line]
        l1_invoked = [e for e in events if e["event"] == "INVOKED" and e["role"] == "L1"]
        self.assertEqual(len([row for row in rows if row["layer"] == "L1"]),
                         len(l1_invoked))
        consumed = consume_guarded_role_supervision(
            dest, reviewed_digests=[digest(row) for row in rows], lineage=registry,
            store_root=self.store.root, forbidden_tokens={"*": ["or-l2-forbidden"]},
        )
        self.assertEqual(consumed["row_count"], len(rows))
        decision_path = self.store.root / "artifacts" / (decision_ref + ".json")
        decision_path.unlink()
        with self.assertRaisesRegex(ValueError, "decision evidence is unavailable"):
            validate_selection_credential(
                graph, root_node, obligation, credential, read=self.store.read,
            )
        with self.assertRaisesRegex(ValueError, "decision evidence is unavailable"):
            verify_root(
                graph, original, root_evidence, read=self.store.read,
                selections={(graph.root_id, duty): credential},
            )

    def test_or_injected_l1_decision_selection(self):
        task = "or-l1-decision"
        decision_ref = self.store.artifact({
            "kind": "offline_l1_or_decision", "task_id": task,
            "basis": "L1 reviewed the global architecture tradeoff.",
        })
        requests = []
        def decide(request):
            requests.append(request)
            ranked = sorted(item["node_id"] for item in request["candidates"])
            return {"decided_by": "L1", "selected_node_id": ranked[0],
                    "basis": "L1 reviewed the global architecture tradeoff.",
                    "decision_ref": decision_ref}
        runtime = self.runtime(or_selection_decision=decide)
        node, duty, left_goal, right_goal, script = self._or_guarded_task(task)
        self.script = script
        self.start(runtime, task, entry="L1", node=node, task_roles=("L1", "L2"))
        self.assertEqual(runtime.run(task), "VERIFIED", runtime.events(task)[-6:])
        graph = runtime.queue.graphs.load(task)
        root_node = next(n for n in graph.nodes if n.node_id == graph.root_id)
        events = runtime.events(task)
        credential = self.store.read(next(e["credential_ref"] for e in events
                                          if e["event"] == "OR_SELECTION"))
        selected = credential["selected_node_id"]
        self.assertEqual(len(requests), 1)
        self.assertEqual(credential["decided_by"], "L1")
        self.assertEqual(credential["decision_owner"], "L1")
        self.assertEqual(credential["decision_evidence_kind"], "L1_role_decision_evidence")
        self.assertEqual(credential["policy"], "L1.global_tradeoff_decision")
        self.assertEqual(credential["basis"]["decision_ref"], decision_ref)
        receipt = self.store.read(next(e["receipt_ref"] for e in events
                                       if e["event"] == "ROOT_VERIFIED"))
        self.assertEqual(receipt["root_obligations"][0]["selected_child"], selected)
        self.assertEqual(receipt["root_obligations"][0]["contributing_nodes"], [selected])
        registry = self._or_registry(task, "or-l1-lineage")
        dest = self.path / "or-l1-view"
        manifest = export_guarded_role_supervision(
            self.store.root, dest, run_id="c2", task_id=task, lineage=registry,
            forbidden_tokens={"*": ["or-l1-forbidden"]},
        )
        self.assertEqual(manifest["decision_evidence_counts"],
                         {"runtime": 0, "L1": 1, "L2": 0})
        entry = manifest["decision_evidence"][0]
        self.assertEqual((entry["decided_by"], entry["decision_owner"]), ("L1", "L1"))
        self.assertFalse(entry["role_supervision_row"])
        rows = [parse(line) for line in (dest / "rows.jsonl").read_text(
            encoding="utf-8").splitlines() if line]
        l1_invoked = [e for e in events if e["event"] == "INVOKED" and e["role"] == "L1"]
        self.assertEqual(len([row for row in rows if row["layer"] == "L1"]),
                         len(l1_invoked))
        consumed = consume_guarded_role_supervision(
            dest, reviewed_digests=[digest(row) for row in rows], lineage=registry,
            store_root=self.store.root, forbidden_tokens={"*": ["or-l1-forbidden"]},
        )
        self.assertEqual(consumed["row_count"], len(rows))

    def test_or_resource_policy_selection_and_missing_fields_uncovered(self):
        task = "or-resource"
        def profiles(request):
            ranked = sorted(item["node_id"] for item in request["candidates"])
            return {ranked[0]: {"cost": 2, "latency": 1},
                    ranked[1]: {"cost": 1, "latency": 3}}
        runtime = self.runtime(or_resource_profiles=profiles)
        node, duty, left_goal, right_goal, script = self._or_guarded_task(task)
        self.script = script
        self.start(runtime, task, entry="L1", node=node, task_roles=("L1", "L2"))
        self.assertEqual(runtime.run(task), "VERIFIED", runtime.events(task)[-6:])
        graph = runtime.queue.graphs.load(task)
        root_node = next(n for n in graph.nodes if n.node_id == graph.root_id)
        events = runtime.events(task)
        credential = self.store.read(next(e["credential_ref"] for e in events
                                          if e["event"] == "OR_SELECTION"))
        expected_selected = sorted(root_node.obligations[0].children)[1]
        self.assertEqual(credential["policy"], "runtime.resource_policy")
        self.assertEqual(credential["decided_by"], "runtime")
        self.assertEqual(credential["decision_owner"], "runtime")
        self.assertEqual(credential["selected_node_id"], expected_selected)
        self.assertEqual(credential["basis"]["rule"], "min_cost_then_latency_then_node_id")
        self.assertEqual(credential["basis"]["resource_profiles"][expected_selected],
                         {"cost": 1, "latency": 3})
        receipt = self.store.read(next(e["receipt_ref"] for e in events
                                       if e["event"] == "ROOT_VERIFIED"))
        self.assertEqual(receipt["root_obligations"][0]["selected_child"],
                         expected_selected)
        self.assertEqual(receipt["root_obligations"][0]["contributing_nodes"],
                         [expected_selected])
        task2 = "or-resource-missing"
        def incomplete(request):
            ranked = sorted(item["node_id"] for item in request["candidates"])
            return {ranked[0]: {"cost": 1, "latency": 2}, ranked[1]: {"cost": 1}}
        runtime2 = self.runtime(or_resource_profiles=incomplete)
        node2, duty2, left2, right2, script2 = self._or_guarded_task(task2)
        self.script = script2
        self.start(runtime2, task2, entry="L1", node=node2, task_roles=("L1", "L2"))
        self.assertEqual(runtime2.run(task2), "STRATEGY_UNCOVERED")
        self.assertFalse(any(e["event"] in ("OR_SELECTION", "ROOT_VERIFIED")
                             for e in runtime2.events(task2)))

    def test_or_illegal_decision_rejected(self):
        task = "or-illegal"
        runtime = self.runtime(or_selection_decision=lambda request: {
            "decided_by": "L1", "selected_node_id": "node:missing",
            "basis": "illegal candidate choice",
        })
        node, duty, left_goal, right_goal, script = self._or_guarded_task(task)
        self.script = script
        self.start(runtime, task, entry="L1", node=node, task_roles=("L1", "L2"))
        status = runtime.run(task)
        self.assertEqual(status, "UNKNOWN")
        events = runtime.events(task)
        self.assertTrue(any(e["event"] == "OR_SELECTION_REJECTED" for e in events))
        self.assertFalse(any(e["event"] in ("OR_SELECTION", "ROOT_VERIFIED")
                             for e in events))
        with closing(self.store.connect()) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM recursive_or_selections WHERE run_id=? AND task_id=?",
                ("c2", task),
            ).fetchone()[0]
        self.assertEqual(count, 0)
