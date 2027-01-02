"""CORE-02a model wire and deterministic adapters for the existing node runtime."""

from collections import defaultdict

from jsonschema import Draft202012Validator

from .common.schema import canonical, digest
from .common.storage import safe
from .l1_decomposer import CRITERIA
from .teacher_schema import primitive_suggestion

VERSION = "minari.role/1"
VERSION_V2 = "minari.role/2"
SUPPORTED_VERSIONS = (VERSION, VERSION_V2)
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
_L1_INHERIT_EXPLICIT = _object({"duty": TEXT, "purpose": TEXT})
_L1_INHERITS = {"oneOf": [
    _array(TEXT, unique=True),
    _named(_L1_INHERIT_EXPLICIT),
]}
_L1_CHILD = _object(
    {"goal": TEXT, "outputs": _named(TEXT, 1), "duties": _named(_array(_L1_DUTY, 1), 1)},
    scope=_SCOPE, constraints=_array(TEXT, unique=True), inherits=_L1_INHERITS, inputs=_named(_L1_LINK),
)
L1_INPUT = _object({
    "requirements": TEXT, "constraints": _array(TEXT),
    "scope": _object({"reads": _array(TEXT), "writes": _array(TEXT)}),
    "inputs": _named(TEXT), "outputs": _named(TEXT),
    "obligations": _named(_object({"requirement": TEXT, "mode": {"enum": ["AND", "OR"]}})),
})
def _with_nomination(schema):
    suggestion = primitive_suggestion()
    fields = {key: value for key, value in suggestion["properties"].items()
              if key not in {"kind", "related_task", "related_failures", "use_case"}}
    nomination = {"oneOf": [
        _object({**fields, "proposed_state": {"const": "new_capability"},
                 "reuse_reason": TEXT}),
        _object({**fields, "proposed_state": {"const": "related_state"},
                 "reuse_reason": TEXT, "parent_ref": TEXT}),
    ]}
    return {"$defs": {
        "profile_type": suggestion["$defs"]["profile_type"], "primitive_nomination": nomination,
    }, "oneOf": [
        {**branch, "properties": {**branch["properties"],
                                  "primitive_nomination": {"$ref": "#/$defs/primitive_nomination"}}}
        for branch in schema["oneOf"]
    ]}


L1_OUTPUT = _with_nomination(_actions(split=_named(_L1_CHILD, 1), direct=TEXT))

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
L2_OUTPUT = _with_nomination({"oneOf": [
    _object({action: schema}, uses=_array(TEXT, unique=True), primitives=_array(TEXT, unique=True),
            scope=_SCOPE, **({"implement": {"const": True}} if action == "behavior" else {}))
    for action, (_, schema) in _L2_ACTIONS.items()
]})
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


def validate_output(role, response, *, version=VERSION, entry="initial", trigger=None,
                    projection=None, recursive=True):
    safe(response)
    if version == VERSION:
        Draft202012Validator(OUTPUT_SCHEMAS[role]).validate(response)
        return
    if version == VERSION_V2:
        validate_output_v2(role, response, entry=entry, trigger=trigger,
                           projection=projection, recursive=recursive)
        return
    raise ValueError(f"unsupported role schema version: {version!r}")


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
        inherited_raw = spec.get("inherits", [])
        explicit_inheritance = inherited_raw if isinstance(inherited_raw, dict) else {}
        inherited = list(inherited_raw) if isinstance(inherited_raw, dict) else list(inherited_raw)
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
                raise ValueError("inherited dependency input has no check coverage")
            if name in explicit_inheritance:
                requested = explicit_inheritance[name]
                matching = [check for duty, check in witnessed if duty == requested["duty"]]
                if not matching:
                    raise ValueError("explicit inherited dependency duty has no covering check")
                duty, check = requested["duty"], matching[0]
                purpose = requested["purpose"]
            else:
                duties = {duty for duty, _ in witnessed}
                if len(duties) != 1:
                    raise ValueError("ambiguous inherited dependency requires duty and purpose")
                duty, check = witnessed[0]
                purpose = "Runtime-expanded unique inherited dependency."
            source = parent_edges[name]
            edges.append({
                "producer_id": source.producer_id, "output_port": source.output_port,
                "input_port": name, "obligation_id": duty, "acceptance_check": check,
                "purpose": purpose,
            })
        for name in sorted(explicit_inheritance):
            if name not in parent_edges:
                raise ValueError("explicit inherited dependency requires a parent dependency")
        for name in sorted(set(inherited) - parent_edges.keys()):
            if name in explicit_inheritance:
                raise ValueError("explicit inherited dependency requires a parent dependency")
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


def l3_candidate(response, *, artifact_kind, version=VERSION):
    validate_output("L3", response, version=version)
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


# minari.role/2 target model wire.  Version 1 above remains the historical
# decoder and is never silently upgraded.  These schemas compile only what the
# model may decide; identities, counts, lifecycle, validation and training
# labels stay in Runtime records.

def _single_action(action, payload):
    return {
        "type": "object", "properties": {action: payload},
        "required": [action], "additionalProperties": False,
    }


def _enum_array(values, *, minimum=0):
    values = sorted(set(values))
    if not values:
        return {"type": "array", "items": False, "maxItems": 0, "uniqueItems": True}
    return {
        "type": "array", "items": {"type": "string", "enum": values},
        "minItems": minimum, "uniqueItems": True,
    }


def _port_value_schema(kind):
    if kind in ("boolean", "integer", "number", "string", "null"):
        return {"type": kind}
    return dict(SCALAR)


def _revision_contract_schema():
    schema = _object(
        {}, goal=TEXT, scope=_SCOPE, constraints=_array(TEXT, unique=True),
        checks=_named(_array(_L1_CHECK, 1), 1),
    )
    schema["minProperties"] = 1
    return schema


_REVISION_CONTRACT_SCHEMA = _revision_contract_schema()


def _l1_revision_schema(*, contract_required):
    properties = {
        "retain": _named(TEXT),
        "replace": _named(_object({"child_ref": TEXT, "part": _L1_CHILD})),
        "append": _named(_L1_CHILD),
        "remove": _array(TEXT, unique=True),
    }
    required = ["retain", "replace", "append", "remove"]
    if contract_required:
        properties["contract"] = _REVISION_CONTRACT_SCHEMA
        required.append("contract")
    return {
        "type": "object", "properties": properties,
        "required": required, "additionalProperties": False,
    }


L1_INITIAL_OUTPUT_V2 = L1_OUTPUT
L1_OUTPUT_V2 = L1_INITIAL_OUTPUT_V2
L1_REVISION_TRIGGERS = ("contract_change", "structural_feedback", "decomposition_intent")
L1_REVISION_OUTPUTS = {
    trigger: _actions(split=_l1_revision_schema(
        contract_required=(trigger == "contract_change"),
    ))
    for trigger in L1_REVISION_TRIGGERS
}


def l1_v2_proposal(response, graph, *, entry="initial", trigger=None,
                   parent_id=None, atomicity_evidence=None):
    safe(response)
    if entry == "initial":
        validate_output_v2("L1", response, entry="initial")
        if "direct" in response:
            return None
        return decomposition_proposal(graph, graph.root_id, response["split"],
                                      atomicity_evidence=atomicity_evidence)
    if entry == "revision":
        if parent_id is None:
            raise ValueError("a revision target parent_id is required")
        return l1_revision_proposal(graph, parent_id, response, trigger=trigger)
    raise ValueError(f"unsupported L1 structural entry: {entry!r}")


def l1_revision_proposal(graph, parent_id, response, *, trigger):
    if trigger not in L1_REVISION_TRIGGERS:
        raise ValueError(f"unsupported L1 revision trigger: {trigger!r}")
    safe(response)
    validate_output_v2("L1", response, entry="revision", trigger=trigger)
    parent = next(node for node in graph.nodes if node.node_id == parent_id)
    revision = response["split"]
    retain = dict(revision["retain"])
    replace = {alias: {"child_ref": value["child_ref"], "part": value["part"]}
               for alias, value in revision["replace"].items()}
    append = dict(revision["append"])
    remove = list(revision["remove"])
    old_children = set(graph.children_of(parent.node_id))
    if not old_children and (retain or replace or remove):
        raise ValueError(
            "a revision of a childless node cannot retain, replace, or remove children"
        )
    aliases = set(retain) | set(replace) | set(append)
    if len(aliases) != len(retain) + len(replace) + len(append):
        raise ValueError("revision aliases share one namespace and must be unique")
    if len(set(remove)) != len(remove):
        raise ValueError("removed child references must be unique")
    coverage = list(retain.values()) + [item["child_ref"] for item in replace.values()] + remove
    if any(ref not in old_children for ref in coverage):
        raise ValueError("revision references an unknown direct child")
    if len(coverage) != len(set(coverage)) or set(coverage) != old_children:
        raise ValueError("revision must cover every existing direct child exactly once")

    nodes = {node.node_id: node for node in graph.nodes}
    alias_outputs = {}
    for alias, ref in retain.items():
        old = nodes.get(ref)
        if old is None:
            raise ValueError("retained child must exist in the current graph")
        alias_outputs[alias] = {port.name: port.kind for port in old.outputs}
    for alias, item in replace.items():
        alias_outputs[alias] = dict(item["part"]["outputs"])
    for alias, part in append.items():
        alias_outputs[alias] = dict(part["outputs"])

    parent_inputs = {port.name for port in parent.inputs}
    known_obligations = {item.obligation_id for item in parent.obligations}
    parts = [(alias, item["part"]) for alias, item in replace.items()]
    parts.extend(append.items())
    for alias, part in sorted(parts):
        unknown = set(part["duties"]) - known_obligations if known_obligations else set()
        if unknown:
            raise ValueError("unknown parent obligation")
        if not set(part.get("inherits", [])) <= parent_inputs:
            raise ValueError("inherited input is outside the parent contract")
        if set(part.get("inputs", {})) & set(part.get("inherits", [])):
            raise ValueError("an input name must have one source")
        for name, edge in part.get("inputs", {}).items():
            source_alias = edge["from_child"]
            if source_alias not in aliases or source_alias == alias:
                raise ValueError("revision link must select another retained or new alias")
            if edge["output"] not in alias_outputs[source_alias]:
                raise ValueError("revision link must select a declared sibling output")
            if edge["duty"] not in part["duties"]:
                raise ValueError("revision link must serve a duty of its own part")
            if not any(
                name in check.get("uses", [])
                for duty in part["duties"][edge["duty"]] for check in duty["checks"]
            ):
                raise ValueError(
                    "revision link input must be exercised by a check of its duty"
                )

    contract = revision.get("contract")
    if contract is not None:
        contract = {key: contract[key] for key in sorted(contract)}
    return {
        "entry": "revision",
        "trigger": trigger,
        "parent_id": parent.node_id,
        "retain": {alias: retain[alias] for alias in sorted(retain)},
        "replace": {
            alias: {"child_ref": replace[alias]["child_ref"], "part": replace[alias]["part"]}
            for alias in sorted(replace)
        },
        "append": {alias: append[alias] for alias in sorted(append)},
        "remove": sorted(remove),
        "contract": contract,
    }


_L2_FEEDBACK_INDEPENDENT_FAILURE = _object(
    {"kind": {"const": "independent_failure"}, "diagnostic_ref": TEXT,
     "check_code": TEXT, "reason_code": TEXT},
    observed=SCALAR,
)
_L2_FEEDBACK_FEEDBACK = _object(
    {"kind": {"const": "feedback"}, "diagnostic_ref": TEXT, "reason_code": TEXT},
    prior_plan_ref=TEXT,
)
_L2_FEEDBACK_GAP = _object(
    {"kind": {"const": "gap"}, "fact_key": TEXT, "fact_value": {}},
    source_ref=TEXT,
)
L2_FEEDBACK_SCHEMA = {"oneOf": [
    _L2_FEEDBACK_INDEPENDENT_FAILURE,
    _L2_FEEDBACK_FEEDBACK,
    _L2_FEEDBACK_GAP,
    _object({"kind": {"const": "gap_expired"}, "reason_code": TEXT}),
    _object({"kind": {"const": "decomposition_change"}, "reason_code": TEXT}),
]}

_L2_GOAL_V2 = _object({
    "contract": TEXT,
    "inputs": _named(TEXT),
    "outputs": _named(TEXT),
    "checks": _array(TEXT, unique=True),
    "obligations": _array(_object({
        "id": TEXT, "requirement": TEXT, "checks": _array(TEXT, unique=True),
    }, mode={"enum": ["AND", "OR"]})),
})
_L2_APPLICABLE_V2 = _array(_object({"id": TEXT, "requirement": TEXT}))
_L2_BOUNDARY_V2 = _object({
    "reads": _array(TEXT, unique=True),
    "writes": _array(TEXT, unique=True),
    "constraints": _array(TEXT, unique=True),
})
_L2_LOCAL_RESULTS_V2 = _named(_array(_named(TEXT)))
_L2_INITIAL_FACT_V2 = _object({
    "fact_value": {},
    "source_refs": _array(TEXT, 1, unique=True),
    "binding_ref": TEXT,
})
L2_INPUT_V2_RECURSIVE = _object({
    "goal": _L2_GOAL_V2,
    "applicable_obligations": _L2_APPLICABLE_V2,
    "boundary": _L2_BOUNDARY_V2,
    "dependencies": _named(TEXT),
    "primitive_refs": _array(TEXT, unique=True),
    "local_results": _L2_LOCAL_RESULTS_V2,
}, feedback=L2_FEEDBACK_SCHEMA, initial_facts=_named(_L2_INITIAL_FACT_V2, 1))
L2_INPUT_V2_NONRECURSIVE = _object({
    "goal": _L2_GOAL_V2,
    "applicable_obligations": _L2_APPLICABLE_V2,
    "boundary": _L2_BOUNDARY_V2,
    "dependencies": _named(TEXT),
    "primitive_refs": _array(TEXT, unique=True),
}, feedback=L2_FEEDBACK_SCHEMA)
L2_INPUT_V2 = {"oneOf": [L2_INPUT_V2_RECURSIVE, L2_INPUT_V2_NONRECURSIVE]}


def _normalise_l2_feedback(feedback):
    if feedback is None:
        return None
    if not isinstance(feedback, dict):
        raise ValueError("L2 feedback projection must be a closed object or absent")
    kind = feedback.get("kind")
    if kind == "independent_failure":
        allowed = ("kind", "diagnostic_ref", "check_code", "reason_code", "observed")
        return {key: feedback[key] for key in allowed if key in feedback}
    if kind == "feedback":
        allowed = ("kind", "diagnostic_ref", "reason_code", "prior_plan_ref")
        return {key: feedback[key] for key in allowed if key in feedback}
    if kind == "gap":
        allowed = ("kind", "fact_key", "fact_value", "source_ref")
        return {key: feedback[key] for key in allowed if key in feedback}
    if kind in ("gap_expired", "decomposition_change"):
        return {key: feedback[key] for key in ("kind", "reason_code") if key in feedback}
    if kind is not None:
        raise ValueError(f"unsupported L2 feedback branch: {kind!r}")
    gap_response = feedback.get("gap_response")
    if isinstance(gap_response, dict) and isinstance(gap_response.get("facts"), dict):
        facts = gap_response["facts"]
        if len(facts) != 1:
            raise ValueError(
                "legacy gap feedback must carry exactly one requested fact for v2"
            )
        fact_key, fact_value = next(iter(facts.items()))
        return {"kind": "gap", "fact_key": fact_key, "fact_value": fact_value}
    raise ValueError("L2 feedback projection lacks v2 branch evidence fields")


def l2_input_v2(projection, *, recursive=True):
    if not isinstance(projection, dict):
        raise ValueError("L2 projection must be an object")
    raw_goal = projection.get("goal")
    goal = {}
    if isinstance(raw_goal, dict):
        for key in ("contract", "inputs", "outputs", "checks"):
            if key in raw_goal:
                goal[key] = raw_goal[key]
        if isinstance(raw_goal.get("obligations"), list):
            goal["obligations"] = [
                {key: item[key] for key in ("id", "requirement", "checks", "mode") if key in item}
                if isinstance(item, dict) else item
                for item in raw_goal["obligations"]
            ]
        else:
            goal["obligations"] = raw_goal.get("obligations")
    else:
        goal = raw_goal

    raw_obligations = projection.get(
        "applicable_obligations", projection.get("ancestor_obligations", []),
    )
    applicable = [
        {key: item[key] for key in ("id", "requirement") if key in item}
        if isinstance(item, dict) else item
        for item in raw_obligations
    ] if isinstance(raw_obligations, list) else raw_obligations
    raw_boundary = projection.get("boundary")
    if isinstance(raw_boundary, dict):
        boundary = {
            key: raw_boundary[key] for key in ("reads", "writes", "constraints")
            if key in raw_boundary
        }
    else:
        boundary = raw_boundary
    dependencies = projection.get("dependencies")
    primitives = projection.get("primitive_refs")
    if isinstance(primitives, list):
        primitives = list(primitives)
    visible = {
        "goal": goal,
        "applicable_obligations": applicable,
        "boundary": boundary,
        "dependencies": dependencies,
        "primitive_refs": primitives,
    }
    feedback = _normalise_l2_feedback(projection.get("feedback"))
    if feedback is not None:
        visible["feedback"] = feedback
    if recursive:
        if "local_results" not in projection:
            raise ValueError("recursive L2 projection requires local_results")
        visible["local_results"] = projection["local_results"]
        if "initial_facts" in projection:
            if not isinstance(projection["initial_facts"], dict) or not projection["initial_facts"]:
                raise ValueError("initial_facts must be a nonempty mapping")
            visible["initial_facts"] = projection["initial_facts"]
        schema = L2_INPUT_V2_RECURSIVE
    else:
        schema = L2_INPUT_V2_NONRECURSIVE
    safe(visible)
    Draft202012Validator(schema).validate(visible)
    return visible


L2_PROPOSAL_V2 = {"oneOf": [
    _object({"goal": TEXT, "checks": _array(TEXT, 1, unique=True)}, scope=_SCOPE),
    _object({"parts": _named(_L1_CHILD, 1)}),
    _object(
        {"goal": TEXT, "checks": _array(TEXT, 1, unique=True), "contract_change": TEXT},
        scope=_SCOPE, parts=_named(_L1_CHILD, 1),
    ),
]}

_L2_META_USES = _array(TEXT, unique=True)
_L2_META_PRIMITIVES = _array(TEXT, unique=True)
_L2_META_SCOPE = _SCOPE


def _l2_v2_branch(action, payload, *, uses=None, primitives=None, scope=None,
                  implement=False):
    optional = {}
    if uses is not None:
        optional["uses"] = uses
    if primitives is not None:
        optional["primitives"] = primitives
    if scope is not None:
        optional["scope"] = scope
    if implement:
        optional["implement"] = {"const": True}
    return _object({action: payload}, **optional)


def _static_l2_output_v2(*, recursive):
    branches = [
        _l2_v2_branch("ask", _object({"question": TEXT}, input_port=TEXT)),
        _l2_v2_branch("propose", L2_PROPOSAL_V2),
        _l2_v2_branch(
            "plan", _array(_object({"action": TEXT, "check": TEXT}), 1),
            uses=_L2_META_USES, primitives=_L2_META_PRIMITIVES, scope=_L2_META_SCOPE,
        ),
        _l2_v2_branch(
            "behavior", {"type": "object"},
            uses=_L2_META_USES, primitives=_L2_META_PRIMITIVES, scope=_L2_META_SCOPE,
            implement=True,
        ),
        _l2_v2_branch(
            "bind", _named(SCALAR, 1),
            uses=_L2_META_USES, primitives=_L2_META_PRIMITIVES, scope=_L2_META_SCOPE,
        ),
        _l2_v2_branch("stop", TEXT),
    ]
    if recursive:
        branches.append(_l2_v2_branch("typed_hole", TEXT))
    return _with_nomination({"oneOf": branches})


L2_OUTPUT_V2 = _static_l2_output_v2(recursive=True)


def _l2_scope_schema(boundary):
    reads = boundary.get("reads", []) if isinstance(boundary, dict) else []
    writes = boundary.get("writes", []) if isinstance(boundary, dict) else []
    return _object({}, reads=_enum_array(reads), writes=_enum_array(writes))


def l2_output_schema(projection=None, *, recursive=True):
    if projection is None:
        return _static_l2_output_v2(recursive=recursive)
    goal = projection.get("goal", {}) if isinstance(projection, dict) else {}
    dependencies = projection.get("dependencies", {}) if isinstance(projection, dict) else {}
    primitives = projection.get("primitive_refs", []) if isinstance(projection, dict) else []
    boundary = projection.get("boundary", {}) if isinstance(projection, dict) else {}
    inputs = sorted((goal.get("inputs") or {}).keys()) if isinstance(goal, dict) else []
    outputs = goal.get("outputs") or {} if isinstance(goal, dict) else {}
    checks = sorted(goal.get("checks") or []) if isinstance(goal, dict) else []
    uses_schema = _enum_array(dependencies.keys() if isinstance(dependencies, dict) else [])
    primitives_schema = _enum_array(primitives if isinstance(primitives, list) else [])
    scope_schema = _l2_scope_schema(boundary)
    proposal_schema = {"oneOf": [
        _object({"goal": TEXT, "checks": _array(TEXT, 1, unique=True)}, scope=scope_schema),
        _object({"parts": _named(_L1_CHILD, 1)}),
        _object(
            {"goal": TEXT, "checks": _array(TEXT, 1, unique=True), "contract_change": TEXT},
            scope=scope_schema, parts=_named(_L1_CHILD, 1),
        ),
    ]}

    ask_payload = _object({"question": TEXT}, input_port={"type": "string", "enum": inputs})
    if not inputs:
        ask_payload = _object({"question": TEXT})
    branches = [
        _l2_v2_branch("ask", ask_payload),
        _l2_v2_branch("propose", proposal_schema),
    ]
    if checks:
        branches.append(_l2_v2_branch(
            "plan", _array(_object({
                "action": TEXT, "check": {"type": "string", "enum": checks},
            }), 1),
            uses=uses_schema, primitives=primitives_schema, scope=scope_schema,
        ))
    branches.append(_l2_v2_branch(
        "behavior", {"type": "object"},
        uses=uses_schema, primitives=primitives_schema, scope=scope_schema,
        implement=True,
    ))
    if outputs:
        bind_port_schemas = {
            name: _port_value_schema(kind) for name, kind in outputs.items()
        }
        branches.append(_l2_v2_branch(
            "bind", {"type": "object", "properties": bind_port_schemas,
                     "required": sorted(bind_port_schemas), "additionalProperties": False},
            uses=uses_schema, primitives=primitives_schema, scope=scope_schema,
        ))
    branches.append(_l2_v2_branch("stop", TEXT))
    if recursive:
        branches.append(_l2_v2_branch("typed_hole", TEXT))
    return _with_nomination({"oneOf": branches})


def _validate_l2_parts_v2(parts, projection):
    goal = projection.get("goal", {}) if isinstance(projection, dict) else {}
    boundary = projection.get("boundary", {}) if isinstance(projection, dict) else {}
    allowed_reads = set(boundary.get("reads", [])) if isinstance(boundary, dict) else set()
    allowed_writes = set(boundary.get("writes", [])) if isinstance(boundary, dict) else set()
    node_inputs = set((goal.get("inputs") or {}).keys()) if isinstance(goal, dict) else set()
    known = {
        item["id"] for item in (goal.get("obligations") or [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    for alias, part in parts.items():
        if known and (set(part["duties"]) - known):
            raise ValueError("part duty is outside the local contract")
        if not set(part.get("inherits", [])) <= node_inputs:
            raise ValueError("part inherits an input outside the local contract")
        scope = part.get("scope", {})
        if (not set(scope.get("reads", [])) <= allowed_reads
                or not set(scope.get("writes", [])) <= allowed_writes):
            raise ValueError("part scope exceeds the local boundary")
        for name, edge in part.get("inputs", {}).items():
            if edge["from_child"] not in parts:
                raise ValueError("part dependency selects an unknown sibling")
            target = parts[edge["from_child"]]
            if edge["output"] not in target["outputs"]:
                raise ValueError("part dependency selects an undeclared output")
            if edge["duty"] not in part["duties"]:
                raise ValueError("part dependency must serve an owned duty")
            if not any(
                name in check.get("uses", [])
                for duty in part["duties"][edge["duty"]] for check in duty["checks"]
            ):
                raise ValueError(
                    "part dependency input must be exercised by a check of its duty"
                )
    return parts


def l2_output_v2(response, projection, *, recursive=True):
    safe(response)
    schema = l2_output_schema(projection, recursive=recursive)
    Draft202012Validator(schema).validate(response)
    action = next(name for name in _L2_ACTIONS if name in response)
    kind, _ = _L2_ACTIONS[action]
    value = response[action]
    if action == "bind":
        ports = projection["goal"]["outputs"]
        if set(value) != set(ports):
            raise ValueError("binding must cover exactly the projected outputs")
        payload = {"outputs": {
            port: {"kind": ports[port], "value": result}
            for port, result in value.items()
        }}
    elif action == "propose":
        if "parts" in value and "goal" not in value and "contract_change" not in value:
            _validate_l2_parts_v2(value["parts"], projection)
            payload = {"parts": value["parts"]}
        else:
            scope = value.get("scope", {})
            payload = {
                "goal": value["goal"], "checks": list(value["checks"]),
                "scope": {"reads": list(scope.get("reads", [])),
                          "writes": list(scope.get("writes", []))},
            }
            if "contract_change" in value:
                payload["contract_change"] = value["contract_change"]
            if "parts" in value:
                _validate_l2_parts_v2(value["parts"], projection)
                payload["parts"] = value["parts"]
    elif action == "plan":
        payload = {"steps": [
            {"action": step["action"], "check": step["check"]} for step in value
        ]}
    elif action == "behavior":
        payload = {"behavior": value}
    elif action in ("stop", "typed_hole"):
        payload = {"reason": value}
    else:
        payload = value
    output = {"target": projection["target"], "kind": kind, "payload": payload}
    if "uses" in response:
        if not set(response["uses"]) <= set(projection["dependencies"]):
            raise ValueError("used dependency is outside the ready projection")
        output["dependencies"] = {
            port: projection["dependencies"][port] for port in response["uses"]
        }
    if "primitives" in response:
        if not set(response["primitives"]) <= set(projection["primitive_refs"]):
            raise ValueError("Primitive selection is outside the projection")
        output["primitive_refs"] = list(response["primitives"])
    if "scope" in response:
        output["scope"] = {
            key: list(response["scope"].get(key, [])) for key in ("reads", "writes")
        }
    return output


L0_NONFOUND_STATUSES = ("pending", "not_found", "conflict", "denied", "unavailable", "error")
_L0_OBSERVATION_V2 = _object({"observation_ref": TEXT, "fact_value": {}})
_L0_LOOKUP_V2 = _object({"tool": TEXT, "query": _object({"requested_fact": TEXT})})
L0_INPUT_V2 = {"oneOf": [
    _object({"question": TEXT, "requested_fact": TEXT,
             "lookup_status": {"const": "found"}, "observation": _L0_OBSERVATION_V2}),
    _object({"question": TEXT, "requested_fact": TEXT,
             "lookup_status": {"enum": list(L0_NONFOUND_STATUSES)}},
            tools=_array(TEXT, 1, unique=True)),
]}
L0_OUTPUT_V2 = _actions(
    lookup=_L0_LOOKUP_V2, observation_ref=TEXT, clarify=TEXT, stop=TEXT,
)


def l0_input_schema(*, available_tools=(), observation_refs=()):
    tools = sorted(set(available_tools))
    observations = sorted(set(observation_refs))
    branches = []
    if observations:
        branches.append(_object({
            "question": TEXT, "requested_fact": TEXT,
            "lookup_status": {"const": "found"},
            "observation": _object({
                "observation_ref": {"type": "string", "enum": observations},
                "fact_value": {},
            }),
        }))
    base = {
        "question": TEXT, "requested_fact": TEXT,
        "lookup_status": {"enum": list(L0_NONFOUND_STATUSES)},
    }
    if tools:
        branches.append(_object(
            base, tools={"type": "array", "items": {"type": "string", "enum": tools},
                         "minItems": 1, "uniqueItems": True},
        ))
    else:
        branches.append(_object(base))
    return {"oneOf": branches}


def l0_input_v2(request, *, lookup_status, observation=None, tools=None,
                available_tools=None):
    visible = {
        "question": request.get("description") if isinstance(request, dict) else None,
        "requested_fact": request.get("requested_fact") if isinstance(request, dict) else None,
        "lookup_status": lookup_status,
    }
    if lookup_status == "found":
        if available_tools:
            raise ValueError("found lookup disables tools")
        if tools:
            raise ValueError("found lookup disables tools")
        if observation is None:
            visible["observation"] = None
            observation_refs = ()
        else:
            visible["observation"] = observation
            ref = observation.get("observation_ref") if isinstance(observation, dict) else None
            observation_refs = (ref,) if isinstance(ref, str) and ref.strip() else ()
        schema = l0_input_schema(observation_refs=observation_refs)
    else:
        if observation is not None:
            raise ValueError("observation is disabled unless lookup_status is found")
        if available_tools is not None:
            available = sorted(set(available_tools))
            if available:
                if tools is None or set(tools) != set(available):
                    raise ValueError("tools must equal the projected authorized options")
                visible["tools"] = sorted(set(tools))
            elif tools:
                raise ValueError("tools are disabled when no authorized option is available")
        elif tools:
            visible["tools"] = sorted(set(tools))
        schema = l0_input_schema(available_tools=visible.get("tools", ()))
    safe(visible)
    Draft202012Validator(schema).validate(visible)
    return visible


def l0_output_schema(*, requested_fact, tools=(), observation_refs=(),
                     allow_clarify=True):
    if not isinstance(requested_fact, str) or not requested_fact.strip():
        raise ValueError("requested_fact must be a nonempty string")
    tools = sorted(set(tools))
    observations = sorted(set(observation_refs))
    branches = []
    if tools:
        branches.append(_single_action("lookup", _object({
            "tool": {"type": "string", "enum": tools},
            "query": _object({"requested_fact": {"const": requested_fact}}),
        })))
    if observations:
        branches.append(_single_action(
            "observation_ref", {"type": "string", "enum": observations},
        ))
    if allow_clarify:
        branches.append(_single_action("clarify", TEXT))
    branches.append(_single_action("stop", TEXT))
    return {"oneOf": branches}


def l0_answer_v2(response, request, *, lookup_status, available_tools=(),
                 observations=None, allow_clarify=True):
    safe(response)
    if lookup_status not in ("found",) + L0_NONFOUND_STATUSES:
        raise ValueError("unsupported L0 lookup status")
    requested_fact = request.get("requested_fact") if isinstance(request, dict) else None
    if not isinstance(requested_fact, str) or not requested_fact.strip():
        raise ValueError("requested_fact must be a nonempty string")
    observations = {} if observations is None else observations
    if not isinstance(observations, dict):
        raise ValueError("observations must be a mapping")
    tools = () if lookup_status == "found" else sorted(set(available_tools))
    observation_refs = tuple(sorted(observations)) if lookup_status == "found" else ()
    if lookup_status == "found":
        allow_clarify = False
    schema = l0_output_schema(
        requested_fact=requested_fact, tools=tools,
        observation_refs=observation_refs, allow_clarify=allow_clarify,
    )
    Draft202012Validator(schema).validate(response)
    if "lookup" in response:
        return response["lookup"]
    if "observation_ref" in response:
        ref = response["observation_ref"]
        record = observations.get(ref) if isinstance(observations, dict) else None
        if not isinstance(record, dict) or "fact_value" not in record:
            raise ValueError("observation_ref is not bound to a trusted observation")
        if record.get("requested_fact") != requested_fact:
            raise ValueError("observation does not provide the requested fact")
        source_refs = record.get("source_refs")
        if (not isinstance(source_refs, (list, tuple)) or not source_refs
                or any(not isinstance(item, str) or not item.strip() for item in source_refs)
                or len(set(source_refs)) != len(source_refs)):
            raise ValueError("observation requires trusted unique source references")
        safe(record["fact_value"])
        identity = ("task_id", "node_id", "work_item_id", "graph_revision")
        if any(key not in request for key in identity):
            raise ValueError("request identity is incomplete")
        return {
            **{key: request[key] for key in identity},
            "facts": {requested_fact: record["fact_value"]},
            "source_refs": tuple(source_refs),
        }
    if "clarify" in response:
        return {"question": response["clarify"]}
    return {"reason": response["stop"]}


L3_OUTPUT_V2 = L3_OUTPUT
OUTPUT_SCHEMAS_V2 = {
    "L1": L1_OUTPUT_V2, "L2": L2_OUTPUT_V2,
    "L3": L3_OUTPUT_V2, "L0": L0_OUTPUT_V2,
}


def validate_output_v2(role, response, *, entry="initial", trigger=None,
                       projection=None, recursive=True):
    safe(response)
    if role == "L1":
        if entry == "initial":
            schema = L1_INITIAL_OUTPUT_V2
        elif entry == "revision":
            if trigger not in L1_REVISION_OUTPUTS:
                raise ValueError(f"unsupported L1 revision trigger: {trigger!r}")
            schema = L1_REVISION_OUTPUTS[trigger]
        else:
            raise ValueError(f"unsupported L1 structural entry: {entry!r}")
        Draft202012Validator(schema).validate(response)
        return
    if role == "L2":
        Draft202012Validator(l2_output_schema(projection, recursive=recursive)).validate(response)
        return
    if role == "L3":
        Draft202012Validator(L3_OUTPUT_V2).validate(response)
        return
    if role == "L0":
        Draft202012Validator(L0_OUTPUT_V2).validate(response)
        return
    raise KeyError(role)
