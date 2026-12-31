"""CORE-02a model wire and deterministic adapters for the existing node runtime."""

from collections import defaultdict

from jsonschema import Draft202012Validator

from .common.schema import canonical, digest
from .common.storage import safe
from .l1_decomposer import CRITERIA

VERSION = "minari.role/1"
TEXT = {"type": "string", "pattern": r"\S"}
SCALAR = {"type": ["string", "number", "boolean", "null"]}


def _object(required, **optional):
    return {
        "type": "object", "properties": {**required, **optional},
        "required": list(required), "additionalProperties": False,
    }


def _array(items, minimum=0, *, unique=False):
    return {"type": "array", "items": items, "minItems": minimum, "uniqueItems": unique}


def _named(values, minimum=0):
    return {
        "type": "object", "propertyNames": TEXT, "additionalProperties": values,
        "minProperties": minimum,
    }


def _actions(**actions):
    return {"oneOf": [_object({name: payload}) for name, payload in actions.items()]}


_SCOPE = _object({}, reads=_array(TEXT, unique=True), writes=_array(TEXT, unique=True))
_L1_CHECK = _object({"method": TEXT}, uses=_array(TEXT, unique=True))
_L1_DUTY = _object({"requirement": TEXT, "checks": _array(_L1_CHECK, 1)})
_L1_LINK = _object({"from_child": TEXT, "output": TEXT, "duty": TEXT, "purpose": TEXT})
_L1_CHILD = _object(
    {"goal": TEXT, "outputs": _named(TEXT, 1), "duties": _named(_array(_L1_DUTY, 1), 1)},
    scope=_SCOPE, constraints=_array(TEXT, unique=True), inherits=_array(TEXT, unique=True), inputs=_named(_L1_LINK),
)
L1_INPUT = _object({
    "requirements": TEXT, "constraints": _array(TEXT),
    "scope": _object({"reads": _array(TEXT), "writes": _array(TEXT)}),
    "inputs": _named(TEXT), "outputs": _named(TEXT),
    "obligations": _named(_object({"requirement": TEXT, "mode": {"enum": ["AND", "OR"]}})),
})
L1_OUTPUT = _actions(split=_named(_L1_CHILD, 1), direct=TEXT)

_L2_PROPOSAL = _object({"goal": TEXT, "checks": _array(TEXT, 1)},
                       scope=_SCOPE, contract_change=TEXT, parts=_named(_L1_CHILD, 1))
_L2_ACTIONS = {
    "behavior": ("intermediate_behavior", {"type": ["object", "string"]}),
    "typed_hole": ("typed_hole", TEXT),
    "plan": ("local_plan", _array(_object({"action": TEXT, "check": TEXT}), 1)),
    "bind": ("binding", _named(SCALAR)),
    "propose": ("child_proposal", _L2_PROPOSAL),
    "ask": ("gap", _object({"question": TEXT}, input_port=TEXT)),
    "stop": ("stop", TEXT),
}
L2_OUTPUT = {"oneOf": [
    _object({action: schema}, uses=_array(TEXT, unique=True), primitives=_array(TEXT, unique=True),
            scope=_SCOPE, **({"implement": {"const": True}} if action == "behavior" else {}))
    for action, (_, schema) in _L2_ACTIONS.items()
]}
L3_OUTPUT = {"oneOf": [
    _object({"implement": TEXT}, notes=TEXT),
    _object({"stop": TEXT}),
]}
# JSON fact values remain subject to the recovery component's factual-key gate.
L0_OUTPUT = _actions(
    fact={}, clarify=TEXT, stop=TEXT,
    lookup=_object({"tool": TEXT, "query": _object({"fact": TEXT})}),
)
OUTPUT_SCHEMAS = {"L1": L1_OUTPUT, "L2": L2_OUTPUT, "L3": L3_OUTPUT, "L0": L0_OUTPUT}


def validate_output(role, response):
    safe(response)
    Draft202012Validator(OUTPUT_SCHEMAS[role]).validate(response)


def l1_input(root, *, requirements):
    """Global view for initial decomposition."""
    visible = safe({
        "requirements": requirements, "constraints": list(root.constraints),
        "scope": {"reads": list(root.scope.reads), "writes": list(root.scope.writes)},
        "inputs": {port.name: port.kind for port in root.inputs},
        "outputs": {port.name: port.kind for port in root.outputs},
        "obligations": {item.obligation_id: {"requirement": item.requirement, "mode": item.mode}
                        for item in root.obligations},
    })
    Draft202012Validator(L1_INPUT).validate(visible)
    return visible


def l1_child_evidence_key(graph, label, split, *, parent_id=None):
    # A linked producer can change the child contract's effective input type.
    return digest([graph.task_id, parent_id or graph.root_id, graph.revision, label, split])


def l1_proposal(response, graph, *, atomicity_evidence=None):
    """Adapt an initial split. Evidence is supplied by Runtime, never by the model.

    A direct decision is an intent for the caller to evaluate. No graph change
    or automatic direct admission is implied. Evidence keys bind the exact child contract.
    """
    validate_output("L1", response)
    if "direct" in response:
        return None
    return decomposition_proposal(graph, graph.root_id, response["split"],
                                  atomicity_evidence=atomicity_evidence)


def decomposition_proposal(graph, parent_id, specs, *, atomicity_evidence=None):
    """Mechanically encode locally declared parts; all semantic edges come from specs."""
    parent = next(node for node in graph.nodes if node.node_id == parent_id)
    if graph.children_of(parent.node_id):
        raise ValueError("role/1 L1 adapter expects initial decomposition")
    ids = {label: "node:" + digest([graph.task_id, parent.node_id, graph.revision, label])
           for label in specs}
    parent_inputs = {port.name: port.kind for port in parent.inputs}
    parent_edges = {edge.input_port: edge for edge in parent.dependencies}
    original = {item.obligation_id: item for item in parent.obligations}
    assigned = defaultdict(list)
    children = []
    for label, spec in sorted(specs.items()):
        node_id = ids[label]
        incoming = spec.get("inputs", {})
        inherited = spec.get("inherits", [])
        if set(incoming) & set(inherited):
            raise ValueError("an input name must have one source")
        if not set(inherited) <= parent_inputs.keys():
            raise ValueError("inherited input is outside the parent contract")
        input_kinds = {name: parent_inputs[name] for name in inherited}
        for name, link in incoming.items():
            producer = specs.get(link["from_child"])
            if producer is None or link["output"] not in producer["outputs"]:
                raise ValueError("dependency must select a declared sibling output")
            input_kinds[name] = producer["outputs"][link["output"]]

        obligations = []
        acceptance = []
        coverage = defaultdict(list)
        for duty_id, duties in sorted(spec["duties"].items()):
            if duty_id not in original:
                raise ValueError("unknown parent obligation")
            assigned[duty_id].append(node_id)
            for index, duty in enumerate(duties):
                obligation_id = "duty:" + digest([node_id, duty_id, index])
                checks = []
                for order, check in enumerate(duty["checks"]):
                    check_id = "check:" + digest([obligation_id, order])
                    ports = check.get("uses", [])
                    for port in ports:
                        coverage[duty_id, port].append(check_id)
                    acceptance.append({"check_id": check_id, "method": check["method"],
                                       "input_ports": ports})
                    checks.append(check_id)
                obligations.append({"obligation_id": obligation_id,
                                    "requirement": duty["requirement"], "checks": checks})
        edges = []
        for name, link in sorted(incoming.items()):
            check_ids = coverage[link["duty"], name]
            if not check_ids:
                raise ValueError("dependency input must be exercised by a check of its duty")
            edges.append({
                "producer_id": ids[link["from_child"]], "output_port": link["output"],
                "input_port": name, "obligation_id": link["duty"],
                "acceptance_check": check_ids[0], "purpose": link["purpose"],
            })
        for name in sorted(set(inherited) & parent_edges.keys()):
            witnessed = [(duty, checks[0]) for (duty, port), checks in coverage.items()
                         if port == name and checks]
            if not witnessed:
                raise ValueError("inherited dependency input must be exercised by a local check")
            duty, check = witnessed[0]
            source = parent_edges[name]
            edges.append({
                "producer_id": source.producer_id, "output_port": source.output_port,
                "input_port": name, "obligation_id": duty, "acceptance_check": check,
                "purpose": "Consume the declared inherited input.",
            })
        evidence_key = l1_child_evidence_key(graph, label, specs, parent_id=parent_id)
        evidence = (atomicity_evidence or {}).get(evidence_key, {})
        scope = spec.get("scope", {})
        children.append({
            "node_id": node_id, "goal": spec["goal"],
            "scope": {"reads": scope.get("reads", []), "writes": scope.get("writes", [])},
            "constraints": list(dict.fromkeys((*parent.constraints, *spec.get("constraints", [])))),
            "inputs": [{"name": name, "kind": kind} for name, kind in sorted(input_kinds.items())],
            "outputs": [{"name": name, "kind": kind} for name, kind in sorted(spec["outputs"].items())],
            "dependencies": edges, "obligations": obligations, "acceptance": acceptance,
            "atomicity": {name: evidence.get(name) for name in CRITERIA},
        })
    return {
        "children": children,
        "assignments": [{"obligation_id": key, "mode": original[key].mode,
                         "children": assigned[key]} for key in sorted(assigned)],
    }


def l2_input(projection):
    """Single-node projection. The target envelope stays with Runtime."""
    return safe({
        "goal": projection["goal"], "applicable_obligations": projection["ancestor_obligations"],
        "boundary": projection["boundary"], "dependencies": projection["dependencies"],
        "primitive_refs": projection["primitive_refs"], "feedback": projection["feedback"],
        **{key: projection[key] for key in ("local_results",) if key in projection},
    })


def l2_output(response, projection):
    validate_output("L2", response)
    action = next(name for name in _L2_ACTIONS if name in response)
    kind, _ = _L2_ACTIONS[action]
    value = response[action]
    if action == "bind":
        ports = projection["goal"]["outputs"]
        if value.keys() != ports.keys():
            raise ValueError("binding must cover exactly the projected outputs")
        payload = {"outputs": {port: {"kind": ports[port], "value": result}
                               for port, result in value.items()}}
    elif action == "propose":
        scope = value.get("scope", {})
        payload = {**value, "scope": {key: scope.get(key, []) for key in ("reads", "writes")}}
    elif action == "ask":
        payload = value
    else:
        field = {"plan": "steps", "behavior": "behavior", "stop": "reason", "typed_hole": "reason"}[action]
        payload = {field: value}
    output = {"target": projection["target"], "kind": kind, "payload": payload}
    if "uses" in response:
        if not set(response["uses"]) <= projection["dependencies"].keys():
            raise ValueError("used dependency is outside the ready projection")
        output["dependencies"] = {port: projection["dependencies"][port]
                                  for port in response["uses"]}
    if "primitives" in response:
        output["primitive_refs"] = response["primitives"]
    if "scope" in response:
        output["scope"] = {key: response["scope"].get(key, []) for key in ("reads", "writes")}
    return output


def l3_input(*, goal, behavior, boundary, artifact_kind, dependencies,
             local_checks=(), implementation_contract=None, feedback=None):
    return safe({
        "goal": goal, "behavior": behavior, "boundary": boundary,
        "artifact_kind": artifact_kind, "dependencies": dependencies, "feedback": feedback,
        "local_checks": list(local_checks), "implementation_contract": implementation_contract,
    })


def l3_candidate(response, *, artifact_kind):
    validate_output("L3", response)
    if "stop" in response:
        return {"reason": response["stop"]}
    candidate = {"artifact_kind": artifact_kind, "content": response["implement"]}
    if "notes" in response:
        candidate["notes"] = response["notes"]
    return candidate


def l0_input(request, *, observation):
    return safe({"question": request["description"], "fact": request["requested_fact"],
                 "observation": observation})


def l0_answer(response, request, *, observed_facts, source_refs):
    """Prepare a factual reply for L0Recovery.respond from trusted lookup evidence."""
    validate_output("L0", response)
    if "lookup" in response:
        return response["lookup"]
    if "clarify" in response:
        return {"question": response["clarify"]}
    if "stop" in response:
        return {"reason": response["stop"]}
    fact = request["requested_fact"]
    if not fact or fact not in observed_facts or not source_refs:
        raise ValueError("a factual reply requires observed evidence and sources")
    if canonical(response["fact"]) != canonical(observed_facts[fact]):
        raise ValueError("factual reply does not match the trusted observation")
    return {key: request[key] for key in ("task_id", "node_id", "work_item_id", "graph_revision")} | {
        "facts": {fact: response["fact"]}, "source_refs": source_refs,
    }
