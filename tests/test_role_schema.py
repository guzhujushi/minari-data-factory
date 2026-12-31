"""Contract tests for the minari.role/1 wire schemas and deterministic adapters."""

from copy import deepcopy
from types import SimpleNamespace
import unittest

from jsonschema import Draft202012Validator, ValidationError

from data_factory.common.schema import canonical
from data_factory.node_graph import Atomicity, Dependency, Node, NodeGraph, Obligation, Port, Scope
from data_factory.role_schema import (
    OUTPUT_SCHEMAS,
    VERSION,
    decomposition_proposal,
    l0_answer,
    l0_input,
    l1_child_evidence_key,
    l1_input,
    l1_proposal,
    l2_input,
    l2_output,
    l3_candidate,
    l3_input,
    validate_output,
)

CRITERIA = (
    "local_responsibility",
    "bounded_context",
    "separable_contract",
    "independently_verifiable",
)
GLOBAL = Atomicity(False, False, True, True, "The contract still requires decomposition.")
LOCAL = Atomicity(True, True, True, True, "Trusted fixture atomicity.")


def make_root(*, obligations=None, constraints=("global constraint",), reads=("project",),
              writes=("out",), inputs=(Port("root_in", "integer"),),
              outputs=(Port("root_out", "integer"),), verification=("root-check",)):
    if obligations is None:
        obligations = (
            Obligation("o1", "Deliver the checked root result.", checks=("root-check",)),
        )
    return Node(
        "root", "Root contract", Scope(reads=reads, writes=writes), verification, GLOBAL,
        constraints=constraints, inputs=inputs, outputs=outputs, obligations=obligations,
    )


def child_spec(goal="Local child", *, duties=None, outputs=None, inputs=None,
               inherits=None, uses=(), scope=None, constraints=None):
    spec = {
        "goal": goal,
        "outputs": {} if outputs is None else outputs,
        "duties": duties or {
            "o1": [{
                "requirement": f"Own {goal}.",
                "checks": [{"method": f"Check {goal}.", "uses": list(uses)}],
            }],
        },
    }
    if outputs is None:
        spec["outputs"] = {"result": "integer"}
    if inherits is not None:
        spec["inherits"] = list(inherits)
    if inputs is not None:
        spec["inputs"] = inputs
    if scope is not None:
        spec["scope"] = scope
    if constraints is not None:
        spec["constraints"] = list(constraints)
    return spec


def link(from_child="producer", output="result", duty="o1", purpose="Consume the sibling result."):
    return {"from_child": from_child, "output": output, "duty": duty, "purpose": purpose}


def l2_projection(*, outputs=None, dependencies=None):
    return {
        "target": {
            "task_id": "task-1", "node_id": "node:a", "revision": 3,
            "node_version": 4, "contract_ref": "contract:abc",
        },
        "goal": {
            "contract": "Compute the local answer.",
            "inputs": {"dep": "integer"},
            "outputs": {"answer": "integer", "note": "string"} if outputs is None else outputs,
            "checks": ["check-1", "check-2"],
            "obligations": [
                {"id": "o1", "requirement": "Provide the local answer.", "checks": ["check-1"]},
            ],
        },
        "ancestor_obligations": [
            {"id": "parent-o", "requirement": "Support the parent obligation."},
        ],
        "boundary": {
            "reads": ["project"], "writes": ["out"], "constraints": ["local constraint"],
        },
        "dependencies": {"dep": "artifact:dep"} if dependencies is None else dependencies,
        "primitive_refs": ["primitive:candidate"],
        "feedback": {"ref": "validator-ref", "checks": {"check-1": {"verdict": "FAIL"}}},
        "local_results": {"o1": [{"answer": "artifact:child"}]},
        "sibling_answer": "SIBLING_MARKER",
        "independent_oracle": "ORACLE_MARKER",
    }


def l0_request():
    return {
        "request_id": "request:1", "task_id": "task-1", "node_id": "node:a",
        "work_item_id": "work:1", "graph_revision": 2,
        "description": "Which rate is authoritative?", "requested_fact": "rate",
    }


class RoleSchemaContractTests(unittest.TestCase):
    def test_wire_version_output_registry_and_closed_action_schemas(self):
        self.assertEqual(VERSION, "minari.role/1")
        self.assertEqual(set(OUTPUT_SCHEMAS), {"L0", "L1", "L2", "L3"})
        for schema in OUTPUT_SCHEMAS.values():
            Draft202012Validator.check_schema(schema)

        valid = {
            "L1": {"direct": "The trusted contract is local."},
            "L2": {"stop": "The local evidence is insufficient."},
            "L3": {"implement": "bounded implementation"},
            "L0": {"clarify": "Which source is authoritative?"},
        }
        for role, response in valid.items():
            with self.subTest(valid=role):
                validate_output(role, response)

        empty_split = {
            "split": {"child": child_spec(outputs={})},
        }
        multiple_or_empty = (
            ("L1", {}),
            ("L1", {"direct": "local", "split": empty_split["split"]}),
            ("L2", {}),
            ("L2", {"bind": {"answer": 1}, "stop": "cannot decide"}),
            ("L3", {}),
            ("L3", {"implement": "x", "stop": "y"}),
            ("L0", {}),
            ("L0", {"fact": 7, "clarify": "Which value?"}),
        )
        for role, response in multiple_or_empty:
            with self.subTest(role=role, response=response):
                with self.assertRaises(ValidationError):
                    validate_output(role, response)

        runtime_fields = {
            "L1": ("task_id", "task-1"),
            "L2": ("node_closed", True),
            "L3": ("training_eligible", True),
            "L0": ("request_id", "request:1"),
        }
        for role, (field, value) in runtime_fields.items():
            with self.subTest(role=role, runtime_field=field):
                with self.assertRaises(ValidationError):
                    validate_output(role, {**valid[role], field: value})

    def test_validate_output_quarantines_non_json_and_sensitive_payloads(self):
        for response in ({"fact": float("nan")}, {"fact": float("inf")}):
            with self.subTest(response=response):
                with self.assertRaises(ValueError):
                    validate_output("L0", response)

        for response in (
            {"fact": {"password": "not-a-real-secret"}},
            {"clarify": "Authorization: Bearer fixture-token"},
        ):
            with self.subTest(response=response):
                with self.assertRaises(ValueError):
                    validate_output("L0", response)

    def test_l1_input_projects_caller_requirements_and_trusted_root_contract(self):
        or_obligation = Obligation(
            "either", "Choose either verified route.", children=("left", "right"),
            mode="OR", checks=("root-check",),
        )
        root = make_root(obligations=(
            Obligation("o1", "Deliver the checked root result.", checks=("root-check",)),
            or_obligation,
        ))
        visible = l1_input(root, requirements="Full caller requirement.")
        self.assertEqual(
            set(visible),
            {"requirements", "constraints", "scope", "inputs", "outputs", "obligations"},
        )
        self.assertEqual(visible["requirements"], "Full caller requirement.")
        self.assertNotEqual(visible["requirements"], root.contract)
        self.assertEqual(visible["constraints"], ["global constraint"])
        self.assertEqual(visible["scope"], {"reads": ["project"], "writes": ["out"]})
        self.assertEqual(visible["inputs"], {"root_in": "integer"})
        self.assertEqual(visible["outputs"], {"root_out": "integer"})
        self.assertEqual(visible["obligations"]["o1"],
                         {"requirement": "Deliver the checked root result.", "mode": "AND"})
        self.assertEqual(visible["obligations"]["either"]["mode"], "OR")

        empty_root = make_root(
            obligations=(), constraints=(), reads=(), writes=(), inputs=(), outputs=(),
            verification=(),
        )
        empty = l1_input(empty_root, requirements="Minimal requirement.")
        self.assertEqual(empty["constraints"], [])
        self.assertEqual(empty["scope"], {"reads": [], "writes": []})
        self.assertEqual(empty["inputs"], {})
        self.assertEqual(empty["outputs"], {})
        self.assertEqual(empty["obligations"], {})

        for invalid in ("", "   "):
            with self.subTest(requirements=invalid):
                with self.assertRaises(ValidationError):
                    l1_input(root, requirements=invalid)

    def test_l1_input_rejects_malformed_trusted_root_fields(self):
        base = SimpleNamespace(
            constraints=("global constraint",), scope=SimpleNamespace(reads=("project",), writes=("out",)),
            inputs=(SimpleNamespace(name="root_in", kind="integer"),),
            outputs=(SimpleNamespace(name="root_out", kind="integer"),),
            obligations=(SimpleNamespace(obligation_id="o1", requirement="Deliver it.", mode="AND"),),
        )
        cases = (
            ("blank_constraint", {"constraints": ("   ",)}),
            ("blank_scope", {"scope": SimpleNamespace(reads=("   ",), writes=("out",))}),
            ("blank_port_name", {"inputs": (SimpleNamespace(name="   ", kind="integer"),)}),
            ("blank_port_kind", {"outputs": (SimpleNamespace(name="root_out", kind="   "),)}),
            ("bad_mode", {"obligations": (
                SimpleNamespace(obligation_id="o1", requirement="Deliver it.", mode="and"),
            )}),
            ("blank_obligation", {"obligations": (
                SimpleNamespace(obligation_id="o1", requirement="   ", mode="AND"),
            )}),
        )
        for name, patch in cases:
            with self.subTest(case=name):
                root = SimpleNamespace(**{**vars(base), **patch})
                with self.assertRaises(ValidationError):
                    l1_input(root, requirements="Complete requirement.")

    def test_l1_output_enforces_split_minimums_and_runtime_derived_fields(self):
        valid_child = child_spec("Bounded work", uses=("root_in",), inherits=("root_in",))
        validate_output("L1", {"split": {"child": valid_child}})
        validate_output("L1", {"direct": "The trusted contract is already local."})

        for direct in ("", "   "):
            with self.subTest(direct=direct):
                with self.assertRaises(ValidationError):
                    validate_output("L1", {"direct": direct})

        invalid_children = (
            ("blank_alias", {" ": valid_child}),
            ("empty_split", {}),
            ("empty_outputs", {"c": {**valid_child, "outputs": {}}}),
            ("blank_output_type", {"c": {**valid_child, "outputs": {"result": "   "}}}),
            ("empty_duties", {"c": {**valid_child, "duties": {}}}),
            ("empty_duty_list", {"c": {**valid_child, "duties": {"o1": []}}}),
            ("empty_checks", {"c": {**valid_child, "duties": {
                "o1": [{"requirement": "Do work.", "checks": []}],
            }}}),
            ("model_node_id", {"c": {**valid_child, "node_id": "spoof"}}),
            ("model_acceptance", {"c": {**valid_child, "acceptance": []}}),
            ("model_atomicity", {"c": {**valid_child, "atomicity": dict.fromkeys(CRITERIA, "claimed")}}),
            ("link_with_kind", {"c": {
                **child_spec("Consumer", inputs={"prior": {
                    **link(), "kind": "integer",
                }}),
            }}),
        )
        for name, split in invalid_children:
            with self.subTest(case=name):
                with self.assertRaises(ValidationError):
                    validate_output("L1", {"split": split})

    def test_l1_proposal_direct_is_intent_only_and_split_is_initial_root_only(self):
        root = make_root()
        graph = NodeGraph("task-1", (root,))
        before = deepcopy(graph)
        self.assertIsNone(l1_proposal({"direct": "The root contract is local."}, graph))
        self.assertEqual(graph, before)

        initial = l1_proposal({"split": {"child": child_spec("Local leaf")}}, graph)
        self.assertEqual(set(initial), {"children", "assignments"})
        self.assertEqual(len(initial["children"]), 1)

        child = Node(
            "child", "Existing child", Scope(), ("child-check",), LOCAL, parent_id="root",
            constraints=("global constraint",), outputs=(Port("result", "integer"),),
            obligations=(Obligation("local", "Local duty.", checks=("child-check",)),),
        )
        decomposed_root = make_root(obligations=(
            Obligation("o1", "Deliver the checked root result.", children=("child",),
                       checks=("root-check",)),
        ))
        decomposed = NodeGraph("task-1", (decomposed_root, child))
        with self.assertRaises(ValueError):
            l1_proposal({"split": {"child": child_spec("Replacement leaf")}}, decomposed)
        with self.assertRaises(ValidationError):
            l1_proposal({"direct": "local", "split": {"child": child_spec("Invalid")}}, graph)

    def test_decomposition_proposal_encodes_semantics_and_derives_runtime_fields(self):
        root = make_root(obligations=(
            Obligation("o1", "Deliver the first obligation.", checks=("root-check",)),
            Obligation("o2", "Deliver the second obligation.", checks=("root-check",)),
        ))
        graph = NodeGraph("task-1", (root,))
        producer = child_spec(
            "Produce the checked integer", scope={"reads": ["project"]},
            constraints=["local producer constraint"], inherits=["root_in"],
            duties={
                "o1": [
                    {"requirement": "Produce locally.", "checks": [
                        {"method": "Check the local integer."},
                        {"method": "Check inherited evidence.", "uses": ["root_in"]},
                    ]},
                    {"requirement": "Also cover o1 with a second local duty.", "checks": [
                        {"method": "Check the second local duty."},
                    ]},
                ],
            },
        )
        consumer = child_spec(
            "Consume the produced integer", outputs={"report": "string"},
            inputs={"prior": link("producer", "result", "o1", "Use the verified integer.")},
            duties={
                "o1": [{"requirement": "Consume the integer.", "checks": [
                    {"method": "Check before reading."},
                    {"method": "Check the consumed result.", "uses": ["prior"]},
                ]}],
                "o2": [{"requirement": "Publish the report.", "checks": [
                    {"method": "Check the published report."},
                ]}],
            },
        )
        specs = {"consumer": consumer, "producer": producer}
        proposal = decomposition_proposal(graph, "root", specs)
        by_goal = {item["goal"]: item for item in proposal["children"]}
        made = by_goal["Produce the checked integer"]
        used = by_goal["Consume the produced integer"]
        self.assertNotEqual(made["node_id"], used["node_id"])
        self.assertEqual(made["constraints"], ["global constraint", "local producer constraint"])
        self.assertEqual(made["scope"], {"reads": ["project"], "writes": []})
        self.assertEqual(made["inputs"], [{"name": "root_in", "kind": "integer"}])
        self.assertEqual(made["outputs"], [{"name": "result", "kind": "integer"}])
        self.assertEqual(made["dependencies"], [])
        self.assertEqual(set(made["atomicity"]), set(CRITERIA))
        self.assertTrue(all(value is None for value in made["atomicity"].values()))

        self.assertEqual(used["constraints"], ["global constraint"])
        self.assertEqual(used["scope"], {"reads": [], "writes": []})
        self.assertEqual(used["inputs"], [{"name": "prior", "kind": "integer"}])
        self.assertEqual(used["outputs"], [{"name": "report", "kind": "string"}])
        self.assertEqual(len(used["dependencies"]), 1)
        edge = used["dependencies"][0]
        self.assertEqual(edge["producer_id"], made["node_id"])
        self.assertEqual((edge["output_port"], edge["input_port"]), ("result", "prior"))
        self.assertEqual(edge["obligation_id"], "o1")
        self.assertEqual(edge["purpose"], "Use the verified integer.")
        checks_by_method = {item["method"]: item["check_id"] for item in used["acceptance"]}
        self.assertEqual(edge["acceptance_check"], checks_by_method["Check the consumed result."])

        all_check_ids = [item["check_id"] for child in proposal["children"]
                         for item in child["acceptance"]]
        self.assertEqual(len(all_check_ids), len(set(all_check_ids)))
        assignment = {item["obligation_id"]: item for item in proposal["assignments"]}
        self.assertEqual(set(assignment), {"o1", "o2"})
        self.assertEqual(assignment["o1"]["mode"], "AND")
        self.assertEqual(len(assignment["o1"]["children"]), 2)
        self.assertEqual(set(assignment["o1"]["children"]), {made["node_id"], used["node_id"]})
        self.assertEqual(assignment["o2"]["children"], [used["node_id"]])

        reordered = decomposition_proposal(graph, "root", {"producer": producer, "consumer": consumer})
        self.assertEqual(canonical(proposal), canonical(reordered))

    def test_decomposition_proposal_rejects_conflicting_or_uncovered_wiring(self):
        root = make_root(obligations=(
            Obligation("o1", "Deliver the checked root result.", checks=("root-check",)),
        ))
        graph = NodeGraph("task-1", (root,))

        cases = (
            ("unknown_parent_obligation", {"a": child_spec(duties={
                "missing": [{"requirement": "r", "checks": [{"method": "m"}]}],
            })}),
            ("duplicate_input_source", {
                "a": child_spec("Consumer", inherits=["root_in"],
                                inputs={"root_in": link("b", "result", "o1")},
                                duties={"o1": [{"requirement": "r", "checks": [
                                    {"method": "m", "uses": ["root_in"]},
                                ]}]}),
                "b": child_spec("Producer", outputs={"result": "integer"}),
            }),
            ("inherited_outside_parent", {"a": child_spec(inherits=["missing_parent_input"])}),
            ("unknown_sibling", {"a": child_spec(
                inputs={"prior": link("missing", "result", "o1")},
                duties={"o1": [{"requirement": "r", "checks": [
                    {"method": "m", "uses": ["prior"]},
                ]}]},
            )}),
            ("missing_sibling_output", {
                "a": child_spec("Consumer", inputs={"prior": link("b", "missing", "o1")},
                                duties={"o1": [{"requirement": "r", "checks": [
                                    {"method": "m", "uses": ["prior"]},
                                ]}]}),
                "b": child_spec("Producer", outputs={"result": "integer"}),
            }),
            ("unexercised_dependency", {
                "a": child_spec("Consumer", inputs={"prior": link("b", "result", "o1")},
                                duties={"o1": [{"requirement": "r", "checks": [
                                    {"method": "m", "uses": []},
                                ]}]}),
                "b": child_spec("Producer", outputs={"result": "integer"}),
            }),
        )
        for name, specs in cases:
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    decomposition_proposal(graph, "root", specs)

    def test_inherited_parent_dependency_preserves_real_producer_and_requires_check_use(self):
        root = Node(
            "root", "Root with two branches", Scope(reads=("project",), writes=("out",)),
            ("root-check",), GLOBAL, outputs=(Port("root-out", "string"),),
            obligations=(Obligation("root-duty", "Aggregate two branches.",
                                    children=("parent", "producer")),),
        )
        producer = Node(
            "producer", "Existing producer", Scope(reads=("project",), writes=("out",)),
            ("producer-check",), LOCAL, parent_id="root", outputs=(Port("value", "integer"),),
        )
        parent = Node(
            "parent", "Nested parent", Scope(reads=("project",), writes=("out",)),
            ("parent-check",), GLOBAL, parent_id="root",
            inputs=(Port("incoming", "integer"),), outputs=(Port("result", "integer"),),
            dependencies=(Dependency("producer", "value", "incoming"),),
            obligations=(Obligation("parent-duty", "Use the parent input.", checks=("parent-check",)),),
        )
        graph = NodeGraph("task-1", (root, producer, parent))
        leaf = child_spec(
            "Leaf using inherited input", inherits=["incoming"],
            duties={"parent-duty": [{"requirement": "Consume the parent input.", "checks": [
                {"method": "Check the inherited integer.", "uses": ["incoming"]},
            ]}]},
        )
        proposal = decomposition_proposal(graph, "parent", {"leaf": leaf})
        child = proposal["children"][0]
        self.assertEqual(child["inputs"], [{"name": "incoming", "kind": "integer"}])
        self.assertEqual(len(child["dependencies"]), 1)
        edge = child["dependencies"][0]
        self.assertEqual((edge["producer_id"], edge["output_port"], edge["input_port"]),
                         ("producer", "value", "incoming"))
        self.assertEqual(edge["obligation_id"], "parent-duty")
        self.assertEqual(edge["acceptance_check"], child["acceptance"][0]["check_id"])

        no_use = deepcopy(leaf)
        no_use["duties"]["parent-duty"][0]["checks"][0]["uses"] = []
        with self.assertRaises(ValueError):
            decomposition_proposal(graph, "parent", {"leaf": no_use})

    def test_l1_child_evidence_key_binds_exact_contract_and_rejects_stale_evidence(self):
        root = make_root()
        graph = NodeGraph("task-1", (root,))
        specs = {
            "producer": child_spec("Producer", outputs={"result": "integer"}),
            "consumer": child_spec(
                "Consumer", inputs={"prior": link("producer", "result", "o1")},
                duties={"o1": [{"requirement": "Consume it.", "checks": [
                    {"method": "Check consumption.", "uses": ["prior"]},
                ]}]},
            ),
        }
        key = l1_child_evidence_key(graph, "consumer", specs)
        self.assertEqual(key, l1_child_evidence_key(graph, "consumer", specs, parent_id="root"))
        self.assertEqual(
            key,
            l1_child_evidence_key(graph, "consumer",
                                  {"consumer": specs["consumer"], "producer": specs["producer"]}),
        )
        self.assertNotEqual(key, l1_child_evidence_key(graph, "producer", specs))
        self.assertNotEqual(key, l1_child_evidence_key(NodeGraph("task-2", (root,)), "consumer", specs))
        self.assertNotEqual(key, l1_child_evidence_key(NodeGraph("task-1", (root,), revision=2),
                                                      "consumer", specs))
        self.assertNotEqual(key, l1_child_evidence_key(graph, "consumer", specs, parent_id="other"))
        changed = deepcopy(specs)
        changed["producer"]["outputs"]["result"] = "string"
        self.assertNotEqual(key, l1_child_evidence_key(graph, "consumer", changed))

        trusted = {criterion: f"trusted evidence for {criterion}" for criterion in CRITERIA}
        proposal = l1_proposal(
            {"split": specs}, graph,
            atomicity_evidence={key: trusted, "wrong-key": trusted},
        )
        by_goal = {item["goal"]: item for item in proposal["children"]}
        self.assertEqual(by_goal["Consumer"]["atomicity"], trusted)
        self.assertTrue(all(value is None for value in by_goal["Producer"]["atomicity"].values()))

        partial = l1_proposal(
            {"split": specs}, graph,
            atomicity_evidence={key: {"local_responsibility": "trusted proof"}},
        )
        atomicity = {item["goal"]: item["atomicity"] for item in partial["children"]}["Consumer"]
        self.assertEqual(atomicity["local_responsibility"], "trusted proof")
        self.assertTrue(all(atomicity[name] is None for name in CRITERIA if name != "local_responsibility"))

        stale = l1_proposal({"split": changed}, graph, atomicity_evidence={key: trusted})
        self.assertTrue(all(
            value is None
            for item in stale["children"] for value in item["atomicity"].values()
        ))

    def test_l2_input_exposes_only_local_projection_and_optional_local_results(self):
        projection = l2_projection()
        visible = l2_input(projection)
        self.assertEqual(
            set(visible),
            {"goal", "applicable_obligations", "boundary", "dependencies",
             "primitive_refs", "feedback", "local_results"},
        )
        self.assertEqual(visible["applicable_obligations"], projection["ancestor_obligations"])
        self.assertEqual(visible["goal"], projection["goal"])
        self.assertEqual(visible["boundary"], projection["boundary"])
        self.assertEqual(visible["dependencies"], projection["dependencies"])
        self.assertEqual(visible["primitive_refs"], projection["primitive_refs"])
        self.assertEqual(visible["feedback"], projection["feedback"])
        self.assertEqual(visible["local_results"], projection["local_results"])
        text = canonical(visible)
        for marker in ("SIBLING_MARKER", "ORACLE_MARKER", "target", "task-1"):
            self.assertNotIn(marker, text)

        without_results = deepcopy(projection)
        without_results.pop("local_results")
        visible_without = l2_input(without_results)
        self.assertNotIn("local_results", visible_without)

    def test_l2_output_adapts_every_action_and_optional_wire_metadata(self):
        projection = l2_projection()
        target = projection["target"]

        cases = (
            ("ask", {"ask": {"question": "Which dependency is needed?", "input_port": "dep"}},
             "gap", {"question": "Which dependency is needed?", "input_port": "dep"}),
            ("plan", {"plan": [{"action": "Inspect the local input.", "check": "check-1"}],
                      "uses": ["dep"], "primitives": ["primitive:candidate"],
                      "scope": {"reads": ["project"]}},
             "local_plan", {"steps": [{"action": "Inspect the local input.", "check": "check-1"}]}),
            ("behavior_string", {"behavior": "Describe the local transformation."},
             "intermediate_behavior", {"behavior": "Describe the local transformation."}),
            ("behavior_bundle", {"behavior": {"bir": {"body": []}, "bcs": {"nodes": []}},
                                 "implement": True},
             "intermediate_behavior", {"behavior": {"bir": {"body": []}, "bcs": {"nodes": []}}}),
            ("bind", {"bind": {"answer": 7, "note": "done"}},
             "binding", {"outputs": {
                 "answer": {"kind": "integer", "value": 7},
                 "note": {"kind": "string", "value": "done"},
             }}),
            ("stop", {"stop": "The local evidence is insufficient."},
             "stop", {"reason": "The local evidence is insufficient."}),
            ("typed_hole", {"typed_hole": "A checked implementation is still missing."},
             "typed_hole", {"reason": "A checked implementation is still missing."}),
        )
        for name, response, kind, payload in cases:
            with self.subTest(action=name):
                adapted = l2_output(response, projection)
                self.assertEqual(adapted["target"], target)
                self.assertEqual(adapted["kind"], kind)
                self.assertEqual(adapted["payload"], payload)
        plan = l2_output(cases[1][1], projection)
        self.assertEqual(plan["dependencies"], {"dep": "artifact:dep"})
        self.assertEqual(plan["primitive_refs"], ["primitive:candidate"])
        self.assertEqual(plan["scope"], {"reads": ["project"], "writes": []})

        proposal = l2_output(
            {"propose": {
                "goal": "Split into a local leaf",
                "checks": ["Check the local leaf."],
                "parts": {"leaf": child_spec("Leaf")},
                "contract_change": "Request L1 confirmation before contract change.",
            }},
            projection,
        )
        self.assertEqual(proposal["kind"], "child_proposal")
        self.assertEqual(proposal["payload"]["scope"], {"reads": [], "writes": []})
        self.assertEqual(proposal["payload"]["parts"], {"leaf": child_spec("Leaf")})
        self.assertIn("contract_change", proposal["payload"])

        propose_scope = l2_output(
            {"propose": {"goal": "Split", "checks": ["Check"], "scope": {"reads": ["project"]}}},
            projection,
        )
        self.assertEqual(propose_scope["payload"]["scope"], {"reads": ["project"], "writes": []})

    def test_l2_output_bind_coverage_scalar_boundaries_and_forbidden_claims(self):
        projection = l2_projection()
        for value in (0, -1, 1.5, False, None, ""):
            with self.subTest(scalar=value):
                adapted = l2_output({"bind": {"answer": value, "note": None}}, projection)
                self.assertEqual(adapted["payload"]["outputs"]["answer"],
                                 {"kind": "integer", "value": value})

        empty_outputs = l2_output({"bind": {}}, l2_projection(outputs={}))
        self.assertEqual(empty_outputs["payload"], {"outputs": {}})

        for binding in ({"answer": 7}, {"answer": 7, "note": "x", "extra": 1}):
            with self.subTest(binding=binding):
                with self.assertRaises(ValueError):
                    l2_output({"bind": binding}, projection)
        for non_scalar in ([1], {"nested": 1}):
            with self.subTest(non_scalar=non_scalar):
                with self.assertRaises(ValidationError):
                    l2_output({"bind": {"answer": non_scalar, "note": "x"}}, projection)

        with self.assertRaises(ValueError):
            l2_output({"plan": [{"action": "a", "check": "check-1"}], "uses": ["not-ready"]},
                      projection)

        invalid = (
            {"bind": {"answer": 1, "note": "x"}, "close": True},
            {"bind": {"answer": 1, "note": "x"}, "business_status": "PASS"},
            {"bind": {"answer": 1, "note": "x"}, "implement": True},
            {"behavior": "text", "business_status": "PASS"},
            {"behavior": "text", "implement": False},
            {"behavior": "text", "PASS": True},
            {"behavior": 7},
            {"plan": []},
            {"plan": [{"action": "a"}]},
            {"propose": {"goal": "g", "checks": []}},
            {"ask": {}},
            {"typed_hole": 7},
            {"stop": 7},
        )
        for response in invalid:
            with self.subTest(response=response):
                with self.assertRaises(ValidationError):
                    l2_output(response, projection)

    def test_l3_input_and_candidate_conserve_trusted_artifact_kind(self):
        visible = l3_input(
            goal="Implement the bounded local rule.",
            behavior={"bir": {"body": []}},
            boundary={"reads": ["project"], "writes": ["out"]},
            artifact_kind="trusted-kind",
            dependencies={"dep": "artifact:dep"},
            local_checks=("check-1",),
            implementation_contract={"form": "text"},
            feedback={"ref": "feedback-1"},
        )
        self.assertEqual(
            set(visible),
            {"goal", "behavior", "boundary", "artifact_kind", "dependencies",
             "feedback", "local_checks", "implementation_contract"},
        )
        self.assertEqual(visible["artifact_kind"], "trusted-kind")
        self.assertEqual(visible["local_checks"], ["check-1"])
        self.assertEqual(visible["implementation_contract"], {"form": "text"})
        self.assertEqual(visible["feedback"], {"ref": "feedback-1"})
        self.assertNotIn("task_id", visible)
        self.assertNotIn("node_id", visible)

        defaults = l3_input(
            goal="g", behavior="b", boundary={"reads": [], "writes": []},
            artifact_kind="text", dependencies={},
        )
        self.assertEqual(defaults["local_checks"], [])
        self.assertIsNone(defaults["implementation_contract"])
        self.assertIsNone(defaults["feedback"])

        candidate = l3_candidate(
            {"implement": "bounded patch", "notes": "Explains the local edit."},
            artifact_kind="trusted-kind",
        )
        self.assertEqual(candidate, {
            "artifact_kind": "trusted-kind", "content": "bounded patch",
            "notes": "Explains the local edit.",
        })
        self.assertEqual(
            l3_candidate({"implement": "bounded patch"}, artifact_kind="trusted-kind"),
            {"artifact_kind": "trusted-kind", "content": "bounded patch"},
        )
        self.assertEqual(l3_candidate({"stop": "No safe implementation."}, artifact_kind="trusted-kind"),
                         {"reason": "No safe implementation."})

        invalid = (
            {"implement": "", "notes": "x"},
            {"implement": "   ", "notes": "x"},
            {"implement": "x", "notes": ""},
            {"implement": "x", "stop": "y"},
            {"artifact_kind": "spoof", "implement": "x"},
            {"stop": "y", "notes": "n"},
            {"stop": ""},
        )
        for response in invalid:
            with self.subTest(response=response):
                with self.assertRaises(ValidationError):
                    l3_candidate(response, artifact_kind="trusted-kind")

    def test_l0_input_and_answer_enforce_observations_sources_and_identity(self):
        request = l0_request()
        visible = l0_input(request, observation={"rate": 4})
        self.assertEqual(set(visible), {"question", "fact", "observation"})
        self.assertEqual(visible["question"], request["description"])
        self.assertEqual(visible["fact"], "rate")
        self.assertEqual(visible["observation"], {"rate": 4})
        self.assertNotIn("request_id", visible)
        self.assertNotIn("task_id", visible)
        self.assertIsNone(l0_input(request, observation=None)["observation"])

        lookup = {"tool": "project_artifact", "query": {"fact": "rate"}}
        self.assertEqual(l0_answer({"lookup": lookup}, request, observed_facts={}, source_refs=()), lookup)
        self.assertEqual(l0_answer({"clarify": "Which source?"}, request,
                                   observed_facts={}, source_refs=()), {"question": "Which source?"})
        self.assertEqual(l0_answer({"stop": "No source."}, request,
                                   observed_facts={}, source_refs=()), {"reason": "No source."})

        observed = {"rate": {"b": 2, "a": 1}, "irrelevant": "HIDDEN_MARKER"}
        answer = l0_answer(
            {"fact": {"a": 1, "b": 2}}, request,
            observed_facts=observed, source_refs=("artifact:source",),
        )
        self.assertEqual(answer, {
            "task_id": "task-1", "node_id": "node:a", "work_item_id": "work:1", "graph_revision": 2,
            "facts": {"rate": {"a": 1, "b": 2}}, "source_refs": ("artifact:source",),
        })
        self.assertNotIn("HIDDEN_MARKER", canonical(answer))

        for value in (None, False, 0, "", [], {}):
            with self.subTest(fact_value=value):
                result = l0_answer({"fact": value}, request, observed_facts={"rate": value},
                                   source_refs=("artifact:source",))
                self.assertEqual(result["facts"], {"rate": value})

        invalid_evidence = (
            ({"observed_facts": {}, "source_refs": ("artifact:source",)}, {"fact": 4}),
            ({"observed_facts": {"rate": 4}, "source_refs": ()}, {"fact": 4}),
            ({"observed_facts": {"rate": 4}, "source_refs": ("artifact:source",)}, {"fact": 5}),
            ({"observed_facts": {"rate": 1}, "source_refs": ("artifact:source",)}, {"fact": True}),
        )
        for options, response in invalid_evidence:
            with self.subTest(options=options, response=response):
                with self.assertRaises(ValueError):
                    l0_answer(response, request, **options)

        blank_request = {**request, "requested_fact": ""}
        with self.assertRaises(ValueError):
            l0_answer({"fact": 4}, blank_request, observed_facts={"": 4},
                      source_refs=("artifact:source",))

        for response in (
            {"lookup": {"tool": "", "query": {"fact": "rate"}}},
            {"lookup": {"tool": "read", "query": {}}},
            {"lookup": {"tool": "read", "query": {"fact": "rate"}, "extra": 1}},
            {"lookup": lookup, "fact": 4},
            {"fact": 4, "task_id": "spoofed"},
            {"clarify": ""},
            {"stop": "   "},
        ):
            with self.subTest(response=response):
                with self.assertRaises(ValidationError):
                    l0_answer(response, request, observed_facts={"rate": 4},
                              source_refs=("artifact:source",))

    def test_adapters_are_deterministic_and_do_not_mutate_inputs(self):
        root = make_root()
        graph = NodeGraph("task-1", (root,))
        specs = {
            "a": child_spec("Local part", uses=("root_in",), inherits=("root_in",)),
        }
        request = l0_request()
        projection = l2_projection()
        fixtures = []

        def record(label, function, *args, **kwargs):
            before = deepcopy((args, kwargs))
            first = function(*args, **kwargs)
            after = (args, kwargs)
            second = function(*args, **kwargs)
            self.assertEqual(before, after, f"{label} mutated its inputs")
            self.assertEqual(canonical(first), canonical(second), f"{label} is not deterministic")
            fixtures.append((label, canonical(first)))

        record("l1_input", l1_input, root, requirements="Complete requirement.")
        record("l1_proposal", l1_proposal, {"split": specs}, graph)
        record("decomposition_proposal", decomposition_proposal, graph, "root", specs)
        record("l1_child_evidence_key", l1_child_evidence_key, graph, "a", specs)
        record("l2_input", l2_input, projection)
        record("l2_output", l2_output,
               {"plan": [{"action": "a", "check": "check-1"}], "uses": ["dep"]}, projection)
        record("l3_input", l3_input, goal="g", behavior="b",
               boundary={"reads": [], "writes": []}, artifact_kind="text", dependencies={})
        record("l3_candidate", l3_candidate, {"implement": "x"}, artifact_kind="text")
        record("l0_input", l0_input, request, observation=4)
        record("l0_answer", l0_answer, {"fact": 4}, request,
               observed_facts={"rate": 4}, source_refs=("artifact:source",))
        self.assertEqual(len(fixtures), 10)


if __name__ == "__main__":
    unittest.main()
