"""Contract tests for the minari.role/1 wire schemas and deterministic adapters."""

from copy import deepcopy
from types import SimpleNamespace
import unittest

from jsonschema import Draft202012Validator, ValidationError

from data_factory.common.schema import canonical
from data_factory.node_graph import Atomicity, Dependency, Node, NodeGraph, Obligation, Port, Scope
from data_factory.role_schema import (
    L0_INPUT_V2,
    L0_OUTPUT_V2,
    L1_INITIAL_OUTPUT_V2,
    L1_REVISION_OUTPUTS,
    L2_INPUT_V2,
    L2_OUTPUT_V2,
    OUTPUT_SCHEMAS_V2,
    OUTPUT_SCHEMAS,
    SUPPORTED_VERSIONS,
    VERSION,
    VERSION_V2,
    decomposition_proposal,
    l0_answer,
    l0_answer_v2,
    l0_input,
    l0_input_schema,
    l0_input_v2,
    l0_output_schema,
    l1_child_evidence_key,
    l1_input,
    l1_proposal,
    l1_revision_proposal,
    l1_v2_proposal,
    l2_input,
    l2_input_v2,
    l2_output,
    l2_output_schema,
    l2_output_v2,
    l3_candidate,
    l3_input,
    validate_output,
    validate_output_v2,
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


class RoleSchemaV2ContractTests(unittest.TestCase):
    def _revised_graph(self):
        root = Node(
            "root", "Root revision contract", Scope(reads=("project",), writes=("out",)),
            ("root-check",), GLOBAL, outputs=(Port("root-out", "integer"),),
            obligations=(Obligation(
                "o1", "Deliver the revised root.", children=("a", "b"),
                checks=("root-check",),
            ),),
        )
        a = Node(
            "a", "Old child A", Scope(reads=("project",), writes=("out",)),
            ("a-check",), LOCAL, parent_id="root",
            outputs=(Port("result", "integer"),),
            obligations=(Obligation("local-a", "Own A.", checks=("a-check",)),),
        )
        b = Node(
            "b", "Old child B", Scope(reads=("project",), writes=("out",)),
            ("b-check",), LOCAL, parent_id="root",
            outputs=(Port("result", "integer"),),
            obligations=(Obligation("local-b", "Own B.", checks=("b-check",)),),
        )
        return NodeGraph("task-1", (root, a, b))

    def _revision_response(self, *, contract=True):
        appended = child_spec(
            "New child C", outputs={"out": "string"},
            inputs={"prior": link("a_alias", "result", "o1", "Consume retained A.")},
            duties={"o1": [{"requirement": "Consume retained A.", "checks": [
                {"method": "Check the retained A output.", "uses": ["prior"]},
            ]}]},
        )
        revision = {
            "retain": {"a_alias": "a"},
            "replace": {"b_alias": {
                "child_ref": "b",
                "part": child_spec("Replacement B", outputs={"result": "integer"}),
            }},
            "append": {"c_alias": appended},
            "remove": [],
        }
        if contract:
            revision["contract"] = {
                "goal": "Narrow the root contract.",
                "scope": {"reads": ["project"]},
                "constraints": ["keep the revision bounded"],
                "checks": {"o1": [{"method": "Check the revised root."}]},
            }
        return {"split": revision}

    def test_v2_version_separation_static_schemas_and_closed_runtime_fields(self):
        self.assertEqual(VERSION, "minari.role/1")
        self.assertEqual(VERSION_V2, "minari.role/2")
        self.assertEqual(tuple(SUPPORTED_VERSIONS), (VERSION, VERSION_V2))
        self.assertEqual(set(OUTPUT_SCHEMAS_V2), {"L0", "L1", "L2", "L3"})
        schemas = (
            L0_INPUT_V2, L0_OUTPUT_V2, L1_INITIAL_OUTPUT_V2, L2_INPUT_V2,
            L2_OUTPUT_V2, *OUTPUT_SCHEMAS_V2.values(), *L1_REVISION_OUTPUTS.values(),
        )
        for schema in schemas:
            Draft202012Validator.check_schema(schema)

        with self.assertRaises(ValueError):
            validate_output("L3", {"implement": "x"}, version="minari.role/unknown")

        valid = {
            "L1": {"direct": "The trusted contract is local."},
            "L2": {"stop": "The local evidence is insufficient."},
            "L3": {"implement": "bounded implementation"},
            "L0": {"clarify": "Which source is authoritative?"},
        }
        forbidden = (
            "close", "business_status", "PASS", "FAIL", "UNKNOWN", "verdict",
            "label", "outcome", "training_eligible", "production_enabled",
            "formal_export", "positive_candidate", "node_closed", "status",
            "verified", "semantic_pass", "gates", "effective_view",
        )
        for role, response in valid.items():
            with self.subTest(role=role):
                validate_output_v2(role, response)
                validate_output(role, response, version=VERSION_V2)
            for field in forbidden:
                with self.subTest(role=role, forbidden=field):
                    with self.assertRaises(ValidationError):
                        validate_output_v2(role, {**response, field: True})

        multiple_or_empty = (
            ("L1", {}),
            ("L1", {"direct": "local", "split": {"c": child_spec("c")}}),
            ("L2", {}),
            ("L2", {"bind": {"answer": 1}, "stop": "cannot decide"}),
            ("L3", {}),
            ("L3", {"implement": "x", "stop": "y"}),
            ("L0", {}),
            ("L0", {"observation_ref": "obs:1", "clarify": "Which value?"}),
        )
        for role, response in multiple_or_empty:
            with self.subTest(role=role, response=response):
                with self.assertRaises(ValidationError):
                    validate_output_v2(role, response)

        for role, response in (
            ("L1", {"stop": "not a decomposition decision"}),
            ("L2", {"direct": "not a local decision"}),
        ):
            with self.subTest(role=role, cross_role=response):
                with self.assertRaises(ValidationError):
                    validate_output_v2(role, response)

    def test_v2_l1_revision_schema_and_adapter_cover_all_explicit_operations(self):
        graph = self._revised_graph()
        response = self._revision_response()
        validate_output_v2("L1", response, entry="revision", trigger="contract_change")
        proposal = l1_revision_proposal(graph, "root", response, trigger="contract_change")
        self.assertEqual(proposal["entry"], "revision")
        self.assertEqual(proposal["trigger"], "contract_change")
        self.assertEqual(proposal["parent_id"], "root")
        self.assertEqual(proposal["retain"], {"a_alias": "a"})
        self.assertEqual(set(proposal["replace"]), {"b_alias"})
        self.assertEqual(proposal["replace"]["b_alias"]["child_ref"], "b")
        self.assertEqual(set(proposal["append"]), {"c_alias"})
        self.assertEqual(proposal["remove"], [])
        self.assertEqual(proposal["contract"]["goal"], "Narrow the root contract.")
        self.assertEqual(
            canonical(l1_v2_proposal(
                response, graph, entry="revision", trigger="contract_change", parent_id="root",
            )),
            canonical(proposal),
        )

        invalid_schema = (
            {"split": {
                "retain": {}, "replace": {}, "append": {}, "contract": {
                    "goal": "g",
                },
            }},
            {"direct": "Revision cannot use direct."},
            {"split": {"c": child_spec("Initial split shape is not a revision.")}},
            {"split": {
                "retain": {}, "replace": {}, "append": {}, "remove": [],
            }},
            {"split": {
                "retain": {}, "replace": {}, "append": {}, "remove": [],
                "contract": {},
            }},
            {"split": {
                "retain": {}, "replace": {}, "append": {}, "remove": [],
                "contract": {"goal": "g", "unknown": "x"},
            }},
            {"split": {
                "retain": {}, "replace": {}, "append": {}, "remove": [],
                "contract": {"goal": "g"},
                "business_status": "PASS",
            }},
        )
        for item in invalid_schema:
            with self.subTest(invalid=item):
                with self.assertRaises(ValidationError):
                    validate_output_v2("L1", item, entry="revision", trigger="contract_change")

        structural = {
            "split": {"retain": {}, "replace": {}, "append": {}, "remove": []},
        }
        validate_output_v2("L1", structural, entry="revision", trigger="structural_feedback")
        validate_output_v2("L1", structural, entry="revision", trigger="decomposition_intent")
        for trigger in ("structural_feedback", "decomposition_intent"):
            with self.subTest(trigger=trigger):
                with self.assertRaises(ValidationError):
                    validate_output_v2(
                        "L1", self._revision_response(contract=True), entry="revision",
                        trigger=trigger,
                    )

        invalid_adapter = (
            ("alias_collision", {"split": {
                "retain": {"same": "a"}, "replace": {}, "append": {"same": child_spec("C")},
                "remove": ["b"],
            }}),
            ("duplicate_old_child", {"split": {
                "retain": {"a_alias": "a"}, "replace": {"b_alias": {
                    "child_ref": "b", "part": child_spec("B2"),
                }}, "append": {}, "remove": ["b"],
            }}),
            ("missing_old_child", {"split": {
                "retain": {"a_alias": "a"}, "replace": {}, "append": {}, "remove": [],
            }}),
            ("unknown_old_child", {"split": {
                "retain": {"x": "missing"}, "replace": {}, "append": {}, "remove": ["a", "b"],
            }}),
            ("unknown_parent_obligation", {"split": {
                "retain": {}, "replace": {"b_alias": {
                    "child_ref": "b",
                    "part": child_spec("B2", duties={"unknown": [{
                        "requirement": "Unknown.", "checks": [{"method": "m"}],
                    }]}),
                }}, "append": {}, "remove": ["a"],
            }}),
        )
        for name, item in invalid_adapter:
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    l1_revision_proposal(graph, "root", item, trigger="structural_feedback")

        root_only = NodeGraph("task-1", (make_root(),))
        empty_revision = l1_revision_proposal(
            root_only, "root",
            {"split": {"retain": {}, "replace": {}, "append": {}, "remove": []}},
            trigger="structural_feedback",
        )
        self.assertEqual(empty_revision["append"], {})
        with self.assertRaises(ValueError):
            l1_revision_proposal(
                root_only, "root",
                {"split": {
                    "retain": {"a": "a"}, "replace": {}, "append": {}, "remove": [],
                }},
                trigger="structural_feedback",
            )

    def test_v2_l1_initial_preserves_or_mode_and_keeps_legacy_routes_separate(self):
        parent = SimpleNamespace(
            node_id="root", constraints=("global constraint",), inputs=(),
            dependencies=(),
            obligations=(SimpleNamespace(obligation_id="either", mode="OR"),),
        )
        graph = SimpleNamespace(
            task_id="task-or", revision=1, root_id="root", nodes=(parent,),
            children_of=lambda _node_id: (),
        )
        response = {"split": {"left": child_spec(
            "Left alternative", duties={"either": [{
                "requirement": "Offer left.", "checks": [{"method": "Check left."}],
            }]},
        )}}
        proposal = l1_v2_proposal(response, graph)
        self.assertEqual(proposal["assignments"], [{
            "obligation_id": "either", "mode": "OR", "children": [proposal["children"][0]["node_id"]],
        }])
        self.assertIsNone(l1_v2_proposal({"direct": "Trusted local contract."}, graph))

        root = make_root()
        initial = NodeGraph("task-1", (root,))
        self.assertIsNone(l1_proposal({"direct": "Existing v1 direct."}, initial))
        with self.assertRaises(ValidationError):
            l1_v2_proposal(
                {"split": {"c": {**child_spec("Bad field"), "node_id": "spoof"}}}, graph,
            )

    def test_v2_l2_input_projection_and_closed_feedback_branches(self):
        projection = l2_projection()
        projection["feedback"] = {
            "kind": "independent_failure", "diagnostic_ref": "diag:1",
            "check_code": "VALUE_MISMATCH", "reason_code": "CHECK_FAILED", "observed": 7,
        }
        visible = l2_input_v2(projection)
        self.assertEqual(
            set(visible),
            {"goal", "applicable_obligations", "boundary", "dependencies",
             "primitive_refs", "feedback", "local_results"},
        )
        self.assertEqual(visible["applicable_obligations"], projection["ancestor_obligations"])
        self.assertEqual(visible["feedback"], projection["feedback"])
        self.assertEqual(visible["local_results"], projection["local_results"])
        text = canonical(visible)
        for marker in (
            "SIBLING_MARKER", "ORACLE_MARKER", "target", "task-1",
            "training_eligible", "business_status", "outcome", "label",
        ):
            self.assertNotIn(marker, text)

        without_results = deepcopy(projection)
        without_results.pop("local_results")
        nonrecursive = l2_input_v2(without_results, recursive=False)
        self.assertNotIn("local_results", nonrecursive)
        Draft202012Validator(L2_INPUT_V2).validate(nonrecursive)
        Draft202012Validator(L2_INPUT_V2).validate(visible)

        with self.assertRaises(ValueError):
            l2_input_v2(without_results, recursive=True)

        extra_goal = deepcopy(projection)
        extra_goal["goal"]["target_marker"] = "must not reach the model"
        projected_goal = l2_input_v2(extra_goal)
        self.assertNotIn("target_marker", canonical(projected_goal))

        branches = (
            {"kind": "independent_failure", "diagnostic_ref": "d", "check_code": "C",
             "reason_code": "R", "observed": 0},
            {"kind": "feedback", "diagnostic_ref": "d", "reason_code": "R",
             "prior_plan_ref": "plan:1"},
            {"kind": "gap", "fact_key": "rate", "fact_value": None, "source_ref": "src:1"},
            {"kind": "gap_expired", "reason_code": "R"},
            {"kind": "decomposition_change", "reason_code": "R"},
        )
        for feedback in branches:
            with self.subTest(feedback=feedback):
                item = deepcopy(projection)
                item["feedback"] = feedback
                normalized = l2_input_v2(item)["feedback"]
                self.assertEqual(normalized["kind"], feedback["kind"])
                Draft202012Validator(L2_INPUT_V2).validate(l2_input_v2(item))

        invalid_schema = (
            {"kind": "independent_failure", "diagnostic_ref": "d", "reason_code": "R"},
            {"kind": "independent_failure", "diagnostic_ref": "d", "check_code": "C",
             "reason_code": "R", "observed": [1]},
            {"kind": "feedback", "diagnostic_ref": "d", "reason_code": "R", "checks": {}},
            {"kind": "gap", "fact_key": "rate"},
            {"kind": "gap_expired", "reason_code": "R", "fact_value": 1},
            {"kind": "unknown", "reason_code": "R"},
        )
        for feedback in invalid_schema:
            with self.subTest(invalid_feedback=feedback):
                wire = deepcopy(visible)
                wire["feedback"] = feedback
                with self.assertRaises(ValidationError):
                    Draft202012Validator(L2_INPUT_V2).validate(wire)

        legacy_gap = deepcopy(projection)
        legacy_gap["feedback"] = {
            "ref": "validator-ref",
            "checks": {"check-1": {"verdict": "PASS"}},
            "gap_response": {
                "request_id": "request:1", "response_id": "response:1",
                "facts": {"rate": 4}, "source_refs": ["artifact:source"],
                "source_metadata": [],
            },
        }
        mapped_gap = l2_input_v2(legacy_gap)["feedback"]
        self.assertEqual(mapped_gap, {"kind": "gap", "fact_key": "rate", "fact_value": 4})

        legacy_feedback = deepcopy(projection)
        legacy_feedback["feedback"] = {
            "ref": "validator-ref", "kind": "feedback", "diagnostic_ref": "validator-ref",
            "reason_code": "l1_structural_revision", "output_revision": 2,
            "proposal_digest": "digest",
        }
        self.assertEqual(l2_input_v2(legacy_feedback)["feedback"], {
            "kind": "feedback", "diagnostic_ref": "validator-ref",
            "reason_code": "l1_structural_revision",
        })

        legacy_unmapped = deepcopy(projection)
        legacy_unmapped["feedback"] = {
            "ref": "validator-ref", "checks": {"check-1": {"verdict": "FAIL"}},
        }
        with self.assertRaises(ValueError):
            l2_input_v2(legacy_unmapped)

    def test_v2_l2_output_action_metadata_matrix_and_structured_behavior(self):
        projection = l2_projection()
        valid = (
            {"ask": {"question": "Which dependency is needed?", "input_port": "dep"}},
            {"propose": {"goal": "Split", "checks": ["check-1"]}},
            {"plan": [{"action": "Inspect the input.", "check": "check-1"}],
             "uses": ["dep"], "primitives": ["primitive:candidate"],
             "scope": {"reads": ["project"]}},
            {"behavior": {"bir": {"body": []}}, "implement": True,
             "uses": ["dep"], "primitives": ["primitive:candidate"],
             "scope": {"reads": ["project"]}},
            {"bind": {"answer": 7, "note": "done"},
             "uses": ["dep"], "primitives": ["primitive:candidate"],
             "scope": {"reads": ["project"]}},
            {"stop": "The local evidence is insufficient."},
            {"typed_hole": "A checked implementation is still missing."},
        )
        for response in valid:
            with self.subTest(valid=response):
                validate_output_v2("L2", response, projection=projection)
                adapted = l2_output_v2(response, projection)
                self.assertEqual(adapted["target"], projection["target"])

        invalid = (
            {"ask": {"question": "q"}, "uses": ["dep"]},
            {"propose": {"goal": "g", "checks": ["check-1"]}, "scope": {"reads": ["project"]}},
            {"stop": "stop", "uses": ["dep"]},
            {"typed_hole": "hole", "primitives": ["primitive:candidate"]},
            {"behavior": "legacy free text is not a v2 bundle"},
            {"behavior": {"bir": {"body": []}}, "implement": False},
            {"plan": [{"action": "a", "check": "check-1"}], "implement": True},
            {"bind": {"answer": 1, "note": "x"}, "implement": True},
            {"ask": {"question": "q"}, "implement": True},
            {"ask": {"question": "q"}, "close": True},
            {"stop": "stop", "business_status": "PASS"},
            {"bind": {"answer": 1, "note": "x"}, "verdict": "PASS"},
            {"behavior": {"bir": {"body": []}}, "PASS": True},
            {"behavior": {"bir": {"body": []}}, "effective_view": {"root": {}}},
        )
        for response in invalid:
            with self.subTest(invalid=response):
                with self.assertRaises(ValidationError):
                    l2_output_v2(response, projection)

        # v1 keeps the explicit legacy string decoder for historical callers.
        self.assertEqual(
            l2_output({"behavior": "legacy behavior"}, projection)["payload"]["behavior"],
            "legacy behavior",
        )
        with self.assertRaises(ValidationError):
            validate_output_v2("L2", {"behavior": "legacy free text"})
        with self.assertRaises(ValidationError):
            l2_output_v2({"typed_hole": "reason"}, projection, recursive=False)

        no_checks = deepcopy(projection)
        no_checks["goal"]["checks"] = []
        with self.assertRaises(ValidationError):
            l2_output_v2({"plan": [{"action": "a", "check": "check-1"}]}, no_checks)

    def test_v2_l2_compiled_bind_types_uses_primitives_scope_and_plan_checks(self):
        projection = l2_projection(outputs={
            "integer": "integer", "number": "number", "string": "string",
            "boolean": "boolean", "nothing": "null", "custom": "domain-kind",
        })
        valid_bind = {
            "integer": 1, "number": 1.5, "string": "x", "boolean": True,
            "nothing": None, "custom": "domain-scalar",
        }
        adapted = l2_output_v2({"bind": valid_bind, "uses": ["dep"]}, projection)
        self.assertEqual(adapted["payload"]["outputs"]["integer"], {"kind": "integer", "value": 1})
        self.assertEqual(adapted["dependencies"], {"dep": "artifact:dep"})

        for response in (
            {"bind": {"integer": 1}},
            {"bind": {**valid_bind, "extra": 1}},
            {"bind": {**valid_bind, "integer": True}},
            {"bind": {**valid_bind, "integer": 1.5}},
            {"bind": {**valid_bind, "number": "1"}},
            {"bind": {**valid_bind, "string": 1}},
            {"bind": {**valid_bind, "boolean": 1}},
            {"bind": {**valid_bind, "custom": {"nested": 1}}},
            {"bind": {**valid_bind, "custom": [1, 2]}},
        ):
            with self.subTest(bind=response):
                with self.assertRaises(ValidationError):
                    l2_output_v2(response, projection)

        empty = l2_projection(outputs={})
        with self.assertRaises(ValidationError):
            l2_output_v2({"bind": {}}, empty)

        for response in (
            {"plan": [{"action": "a", "check": "not-visible"}]},
            {"bind": {"integer": 1, "number": 1.5, "string": "x", "boolean": True,
                      "nothing": None, "custom": []}, "uses": ["missing"]},
            {"bind": {"integer": 1, "number": 1.5, "string": "x", "boolean": True,
                      "nothing": None, "custom": []}, "primitives": ["not-projected"]},
            {"bind": {"integer": 1, "number": 1.5, "string": "x", "boolean": True,
                      "nothing": None, "custom": "v"}, "scope": {"reads": ["outside"]}},
            {"bind": {"integer": 1, "number": 1.5, "string": "x", "boolean": True,
                      "nothing": None, "custom": "v"}, "scope": {"writes": ["outside"]}},
        ):
            with self.subTest(invalid=response):
                with self.assertRaises(ValidationError):
                    l2_output_v2(response, projection)

    def test_v2_l2_propose_three_closed_branches_and_adapter_mapping(self):
        projection = l2_projection()
        shorthand = {"propose": {
            "goal": "Split into a leaf", "checks": ["Check the leaf."],
            "scope": {"reads": ["project"]},
        }}
        shorthand_out = l2_output_v2(shorthand, projection)["payload"]
        self.assertEqual(shorthand_out, {
            "goal": "Split into a leaf", "checks": ["Check the leaf."],
            "scope": {"reads": ["project"], "writes": []},
        })

        explicit = {"propose": {"parts": {"leaf": child_spec("Leaf")}}}
        explicit_out = l2_output_v2(explicit, projection)["payload"]
        self.assertEqual(set(explicit_out), {"parts"})
        self.assertEqual(explicit_out["parts"]["leaf"]["goal"], "Leaf")

        changed = {"propose": {
            "goal": "Change the local contract", "checks": ["Check the change."],
            "contract_change": "Requires L1 confirmation.",
            "scope": {"writes": ["out"]},
            "parts": {"leaf": child_spec("Leaf")},
        }}
        changed_out = l2_output_v2(changed, projection)["payload"]
        self.assertEqual(changed_out["contract_change"], "Requires L1 confirmation.")
        self.assertEqual(changed_out["scope"], {"reads": [], "writes": ["out"]})
        self.assertIn("parts", changed_out)

        invalid = (
            {"propose": {"goal": "g", "checks": ["c"], "parts": {"leaf": child_spec("Leaf")}}},
            {"propose": {"goal": "g", "contract_change": "change"}},
            {"propose": {"goal": "g", "checks": []}},

            {"propose": {"parts": {}}},
            {"propose": {"parts": {"leaf": child_spec("Leaf")}, "goal": "g"}},
            {"propose": {"parts": {"leaf": child_spec("Leaf")}, "scope": {"reads": ["project"]}}},
            {"propose": {"parts": {"leaf": child_spec("Leaf")}, "contract_change": "x"}},
            {"propose": {"goal": "g", "checks": ["c"], "contract_change": "x",
                         "parts": {"leaf": {**child_spec("Leaf"), "node_id": "spoof"}}}},
            {"propose": {"goal": "g", "checks": ["c"]}, "uses": ["dep"]},
            {"propose": {"goal": "g", "checks": ["c"], "scope": {"reads": ["outside"]}}},
        )
        for response in invalid:
            with self.subTest(invalid=response):
                with self.assertRaises(ValidationError):
                    l2_output_v2(response, projection)

        unknown_duty = {"propose": {"parts": {"leaf": child_spec(
            "Leaf", duties={"not-in-projection": [{
                "requirement": "Unknown duty.", "checks": [{"method": "m"}],
            }]},
        )}}}
        with self.assertRaises(ValueError):
            l2_output_v2(unknown_duty, projection)
        excess_scope = {"propose": {"parts": {"leaf": child_spec(
            "Leaf", scope={"reads": ["outside"]},
        )}}}
        with self.assertRaises(ValueError):
            l2_output_v2(excess_scope, projection)

    def test_v2_l0_input_observation_and_tools_conditions(self):
        request = l0_request()
        for value in (None, False, 0, "", [], {}):
            with self.subTest(found_value=value):
                visible = l0_input_v2(
                    request, lookup_status="found",
                    observation={"observation_ref": "obs:1", "fact_value": value},
                    available_tools=(), tools=None,
                )
                self.assertEqual(set(visible), {
                    "question", "requested_fact", "lookup_status", "observation",
                })
                self.assertEqual(visible["observation"]["fact_value"], value)
                Draft202012Validator(l0_input_schema(
                    observation_refs=("obs:1",),
                )).validate(visible)
                Draft202012Validator(L0_INPUT_V2).validate(visible)

        for invalid in (
            {"observation_ref": "", "fact_value": 1},
            {"fact_value": 1},
            {"observation_ref": "obs:1", "fact_value": 1, "extra": True},
        ):
            with self.subTest(found_invalid=invalid):
                with self.assertRaises(ValidationError):
                    Draft202012Validator(l0_input_schema(
                        observation_refs=("obs:1",),
                    )).validate({"question": "q", "requested_fact": "rate",
                                 "lookup_status": "found", "observation": invalid})

        with self.assertRaises(ValueError):
            l0_input_v2(
                request, lookup_status="found",
                observation={"observation_ref": "obs:1", "fact_value": 1},
                available_tools=("read",),
            )

        for status in ("pending", "not_found", "conflict", "denied", "unavailable", "error"):
            with self.subTest(status=status):
                visible = l0_input_v2(
                    request, lookup_status=status,
                    tools=["read", "project_artifact"],
                    available_tools=["project_artifact", "read"],
                )
                self.assertEqual(set(visible), {
                    "question", "requested_fact", "lookup_status", "tools",
                })
                self.assertEqual(visible["tools"], ["project_artifact", "read"])
                Draft202012Validator(l0_input_schema(
                    available_tools=("project_artifact", "read"),
                )).validate(visible)
                Draft202012Validator(L0_INPUT_V2).validate(visible)

        no_tools = l0_input_v2(request, lookup_status="pending", available_tools=())
        self.assertNotIn("tools", no_tools)
        Draft202012Validator(L0_INPUT_V2).validate(no_tools)

        with self.assertRaises(ValueError):
            l0_input_v2(request, lookup_status="pending", observation={"observation_ref": "o"})
        with self.assertRaises((ValueError, ValidationError)):
            l0_input_v2(request, lookup_status="pending", tools=["unknown"],
                        available_tools=["project_artifact"])
        with self.assertRaises(ValidationError):
            l0_input_v2(request, lookup_status="unknown")
        with self.assertRaises(ValidationError):
            l0_input_v2({**request, "description": "   "}, lookup_status="pending")

        wire = {"question": "q", "requested_fact": "rate", "lookup_status": "found",
                "observation": {"observation_ref": "obs:1", "fact_value": 1},
                "tools": ["read"]}
        with self.assertRaises(ValidationError):
            Draft202012Validator(L0_INPUT_V2).validate(wire)
        wire = {"question": "q", "requested_fact": "rate", "lookup_status": "pending",
                "observation": {"observation_ref": "obs:1", "fact_value": 1}}
        with self.assertRaises(ValidationError):
            Draft202012Validator(L0_INPUT_V2).validate(wire)

    def test_v2_l0_output_observation_ref_lookup_clarify_and_stop(self):
        request = l0_request()
        observations = {
            "obs:1": {
                "requested_fact": "rate", "fact_value": {"b": 2, "a": 1},
                "source_refs": ("src:1", "src:2"),
            },
        }
        schema = l0_output_schema(requested_fact="rate", observation_refs=("obs:1",))
        Draft202012Validator(schema).validate({"observation_ref": "obs:1"})
        answer = l0_answer_v2(
            {"observation_ref": "obs:1"}, request, lookup_status="found",
            observations=observations,
        )
        self.assertEqual(answer, {
            "task_id": "task-1", "node_id": "node:a", "work_item_id": "work:1",
            "graph_revision": 2, "facts": {"rate": {"b": 2, "a": 1}},
            "source_refs": ("src:1", "src:2"),
        })
        self.assertNotIn("HIDDEN_MARKER", canonical(answer))

        for value in (None, False, 0, "", [], {}):
            with self.subTest(value=value):
                item = deepcopy(observations)
                item["obs:1"]["fact_value"] = value
                result = l0_answer_v2(
                    {"observation_ref": "obs:1"}, request, lookup_status="found",
                    observations=item,
                )
                self.assertEqual(result["facts"], {"rate": value})

        for response in (
            {"fact": 4},
            {"observation_ref": "unknown"},
            {"observation_ref": "obs:1", "task_id": "spoof"},
            {"observation_ref": "obs:1", "lookup": {
                "tool": "read", "query": {"requested_fact": "rate"},
            }},
            {"clarify": "A fact is already available."},
            {"stop": "stop", "training_eligible": True},
        ):
            with self.subTest(invalid=response):
                with self.assertRaises(ValidationError):
                    l0_answer_v2(response, request, lookup_status="found",
                                 observations=observations)

        bad_observation = deepcopy(observations)
        bad_observation["obs:1"]["requested_fact"] = "other"
        with self.assertRaises(ValueError):
            l0_answer_v2({"observation_ref": "obs:1"}, request, lookup_status="found",
                         observations=bad_observation)
        bad_observation = deepcopy(observations)
        bad_observation["obs:1"]["source_refs"] = ()
        with self.assertRaises(ValueError):
            l0_answer_v2({"observation_ref": "obs:1"}, request, lookup_status="found",
                         observations=bad_observation)

        lookup_schema = l0_output_schema(
            requested_fact="rate", tools=("project_artifact", "read"),
        )
        Draft202012Validator(lookup_schema).validate({
            "lookup": {"tool": "read", "query": {"requested_fact": "rate"}},
        })
        lookup = l0_answer_v2(
            {"lookup": {"tool": "read", "query": {"requested_fact": "rate"}}},
            request, lookup_status="pending", available_tools=("project_artifact", "read"),
        )
        self.assertEqual(lookup, {
            "tool": "read", "query": {"requested_fact": "rate"},
        })
        for response in (
            {"lookup": {"tool": "unknown", "query": {"requested_fact": "rate"}}},
            {"lookup": {"tool": "read", "query": {"fact": "rate"}}},
            {"lookup": {"tool": "read", "query": {"requested_fact": "rate"}, "extra": 1}},
            {"observation_ref": "obs:1"},
            {"fact": 4},
        ):
            with self.subTest(invalid_lookup=response):
                with self.assertRaises(ValidationError):
                    l0_answer_v2(response, request, lookup_status="pending",
                                 available_tools=("project_artifact", "read"))

        self.assertEqual(
            l0_answer_v2({"clarify": "Which source?"}, request, lookup_status="pending"),
            {"question": "Which source?"},
        )
        self.assertEqual(
            l0_answer_v2({"stop": "No source."}, request, lookup_status="pending"),
            {"reason": "No source."},
        )
        with self.assertRaises(ValidationError):
            l0_answer_v2({"clarify": "Which source?"}, request, lookup_status="pending",
                         allow_clarify=False)
        for response in ({"clarify": ""}, {"stop": "   "}):
            with self.subTest(blank=response):
                with self.assertRaises(ValidationError):
                    l0_answer_v2(response, request, lookup_status="pending")

        for response in (
            {"lookup": {"tool": "read", "query": {"requested_fact": "rate"}}},
            {"observation_ref": "obs:1"},
            {"clarify": "Which source?"},
            {"stop": "No source."},
        ):
            with self.subTest(static=response):
                validate_output_v2("L0", response)

    def test_v2_l3_boundary_and_four_state_labels_stay_out_of_model_wire(self):
        validate_output_v2("L3", {"implement": "bounded patch", "notes": "local note"})
        validate_output_v2("L3", {"implement": "bounded patch"})
        validate_output_v2("L3", {"stop": "No safe implementation."})
        for response in (
            {"implement": "x", "stop": "y"},
            {"stop": "y", "notes": "n"},
            {"implement": "x", "notes": ""},
            {"stop": ""},
            {"implement": "x", "business_status": "PASS"},
            {"implement": "x", "training_eligible": True},
        ):
            with self.subTest(invalid=response):
                with self.assertRaises(ValidationError):
                    validate_output_v2("L3", response)

        projection = l2_projection()
        stopped = l2_output_v2({"stop": "Evidence is insufficient."}, projection)
        hole = l2_output_v2({"typed_hole": "Missing checked behavior."}, projection)
        self.assertEqual((stopped["kind"], hole["kind"]), ("stop", "typed_hole"))
        for adapted in (stopped, hole):
            self.assertNotIn("business_status", adapted["payload"])
            self.assertNotIn("verdict", adapted["payload"])
            self.assertNotIn("label", canonical(adapted))

    def test_v2_adapters_are_deterministic_and_do_not_mutate_inputs(self):
        graph = self._revised_graph()
        revision = self._revision_response()
        projection = l2_projection()
        projection["feedback"] = {
            "kind": "feedback", "diagnostic_ref": "d", "reason_code": "R",
        }
        request = l0_request()
        observations = {"obs:1": {
            "requested_fact": "rate", "fact_value": 4, "source_refs": ("src:1",),
        }}
        fixtures = []

        def record(label, function, *args, **kwargs):
            before = deepcopy((args, kwargs))
            first = function(*args, **kwargs)
            after = (args, kwargs)
            second = function(*args, **kwargs)
            self.assertEqual(before, after, f"{label} mutated its inputs")
            self.assertEqual(canonical(first), canonical(second), f"{label} is not deterministic")
            fixtures.append((label, canonical(first)))

        record("l1_v2_proposal_initial", l1_v2_proposal,
               {"direct": "Trusted local contract."}, graph)
        record("l1_revision_proposal", l1_revision_proposal,
               graph, "root", revision, trigger="contract_change")
        record("l2_input_v2", l2_input_v2, projection)
        record("l2_output_v2", l2_output_v2,
               {"plan": [{"action": "a", "check": "check-1"}], "uses": ["dep"]}, projection)
        record("l0_input_v2", l0_input_v2, request, lookup_status="found",
               observation={"observation_ref": "obs:1", "fact_value": 4})
        record("l0_answer_v2", l0_answer_v2, {"observation_ref": "obs:1"}, request,
               lookup_status="found", observations=observations)
        self.assertEqual(len(fixtures), 6)


if __name__ == "__main__":
    unittest.main()
