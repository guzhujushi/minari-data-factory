"""C2 acceptance probes through the normal entry and an in-memory HTTP transport."""

import json
from dataclasses import asdict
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
from data_factory.l3_composition import L3Authorization
from data_factory.node_export import export_recursive_diagnostics
from data_factory.real_repo_fim import _history_pair, mask_region
from data_factory.recursive_production import ProductionRuntime, SourceGrant
from data_factory.recursive_runtime import Limits
from test_recursive_runtime import part, root
from data_factory.role_schema import l1_child_evidence_key
from data_factory.l1_decomposer import CRITERIA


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
        review = self.store.artifact({
            "task_id": task, "content_ref": ref, "identities": list(identities),
            "license": "MIT", "permission": "teacher_context", "contamination": "clean",
            "roles": list(roles), "resource": resource,
        })
        return SourceGrant(ref, review)

    def start(self, runtime, task="task", *, entry="L2", extra=(), entry_source="recursive_runtime"):
        requirements = f"Public requirements for {task}."
        node = root(atomic=entry == "L2")
        packet = self.routing_packet(task, node, requirements, semantic=(
            "local_contract" if entry == "L2" else "needs_formalization"
        ))
        runtime.start(task, node, requirements=requirements,
                      routing_source=self.grant(task, content=packet),
                      task_source=self.grant(task, content=requirements, roles=("L1", "L2")),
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
