"""C6 assessment and entry arbitration for the guarded recursive Runtime."""

from collections import Counter
from pathlib import Path

from jsonschema import Draft202012Validator

from .common.schema import digest, parse

VERSION = "minari.entry-routing/1"
UNKNOWN = "UNKNOWN"
ROLES = ("L0", "L1", "L2", "L3")
SHAPES = ("micro_region", "function_body", "related_functions", "cross_module", "git_revert")
DIFFICULTIES = ("target", "estimated", "teacher_measured", "student_measured")
DIMENSIONS = ("completion", "semantic", "context", "dependency", "atomicity", "difficulty")
BOUNDARY = {"training_eligible": False, "production_enabled": False, "formal_export": False}
TEXT = {"type": "string", "pattern": r"\S"}
REF = {"type": "string", "pattern": "^[0-9a-f]{64}$"}


def closed(properties, *, required=None):
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required,
            "additionalProperties": False}


def choice(*values):
    return {"enum": list(values)}


def known(values, source, **fields):
    return closed({
        "value": choice(*values), "source": {"const": source}, "evidence_ref": REF, **fields,
    })


def or_unknown(schema):
    return {"oneOf": [{"const": UNKNOWN}, schema]}


REQUIREMENT_ORIGIN = or_unknown(closed({"level": choice("R0", "R1", "R2", "R3"), "record_ref": REF}))
SEMANTIC = known(("verified_behavior", "local_contract", "needs_formalization"),
                 "reviewed_contract", requirement_origin=REQUIREMENT_ORIGIN)
CONTEXT = {"oneOf": [
    known(("sufficient",), "context_inventory"),
    known(("missing",), "context_inventory", requested_fact=TEXT),
]}
DEPENDENCY = known(("closed", "open"), "dependency_graph")
COMPLETION = known(("implementation_missing", "partial", "complete"), "mask_scope")
ATOMICITY = known(("atomic", "non_atomic"), "atomicity_check")
LEVELS = ("low", "medium", "high")
DIFFICULTY_ITEM = {"target": known(LEVELS, "operator_target"),
                   "estimated": known(LEVELS, "difficulty_rubric", rubric_ref=REF),
                   "teacher_measured": known(LEVELS, "teacher_measurement", rubric_ref=REF),
                   "student_measured": known(LEVELS, "student_measurement", rubric_ref=REF)}
COVERAGE = closed({"source": {"const": "executed_coverage"}, "covered": {"type": "integer", "minimum": 0},
                   "total": {"type": "integer", "minimum": 1}, "evidence_ref": REF})
REGIONS = {"type": "array", "items": {
    "type": "object", "required": ["module", "symbol", "scope"],
    "properties": {"module": TEXT, "symbol": TEXT, "scope": TEXT},
}}
L0_PROPOSAL = closed({"entry": choice(*ROLES), "reason": TEXT})
ADVICE = closed({**L0_PROPOSAL["properties"], "source": choice("factory_teacher", "offline_fixture"),
                 "trace_ref": REF})
ADVICE_TRACE = closed({
    "task_id": TEXT, "requirements_ref": REF, "source": ADVICE["properties"]["source"],
    "proposal": L0_PROPOSAL, "invocation_ref": {"type": ["string", "null"], "pattern": REF["pattern"]},
    **{key: {"const": status} for key, status in BOUNDARY.items()},
})
ADVICE_TRACE["allOf"] = [{
    "if": {"properties": {"source": {"const": "factory_teacher"}}},
    "then": {"properties": {"invocation_ref": REF}},
}]
ASSISTANCE = closed({
    "dimension": choice(*DIMENSIONS), "note": TEXT,
    "source": choice("factory_teacher", "offline_fixture"), "trace_ref": REF,
})
OBSERVATIONS = closed({
    "completion": COMPLETION, "semantic": SEMANTIC, "context": CONTEXT, "dependency": DEPENDENCY,
    "atomicity": ATOMICITY, "target": DIFFICULTY_ITEM["target"],
    "estimated": DIFFICULTY_ITEM["estimated"], "test_coverage": COVERAGE,
}, required=[])
PACKET = closed({
    "task_id": TEXT, "requirements_ref": REF, "root_ref": REF, "language": TEXT,
    "shape": or_unknown(known(SHAPES, "mask_scope")), "observations": OBSERVATIONS,
    "l0_advice": or_unknown(ADVICE), "teacher_assistance": {
        "type": "array", "items": ASSISTANCE, "uniqueItems": True,
    },
    "requirement_record_ref": REF,
}, required=["task_id", "requirements_ref", "root_ref", "language", "shape", "observations", "l0_advice"])
DECISION = closed({"entry": choice(*ROLES), "reason": TEXT, "requested_fact": TEXT,
                   "advice_comparison": choice("matches", "differs", UNKNOWN)})
DECISION["allOf"] = [{
    "if": {"properties": {"entry": {"const": "L0"}}},
    "then": {"properties": {"requested_fact": {"not": {"const": UNKNOWN}}}},
    "else": {"properties": {"requested_fact": {"const": UNKNOWN}}},
}]
ROUTING = closed({
    "version": {"const": VERSION}, "review_ref": REF, "language": TEXT,
    "shape": PACKET["properties"]["shape"],
    "requirement_record_ref": REF,
    "assessment": closed({
        "completion": or_unknown(COMPLETION), "semantic": or_unknown(SEMANTIC),
        "context": or_unknown(CONTEXT), "dependency": or_unknown(DEPENDENCY),
        "atomicity": or_unknown(ATOMICITY),
        "difficulty": closed({key: or_unknown(schema) for key, schema in DIFFICULTY_ITEM.items()}),
    }),
    "initial_state": closed({
        "root_atomic": {"type": "boolean"}, "requirements_ref": REF,
        "test_coverage": or_unknown(COVERAGE),
    }),
    "l0_advice": or_unknown(ADVICE), "teacher_assistance": PACKET["properties"]["teacher_assistance"],
    "decision": DECISION,
    **{key: {"const": status} for key, status in BOUNDARY.items()},
})

ROUTING["required"].remove("requirement_record_ref")


def assess(observations):
    """Project independent observations. C6 performs no difficulty measurements."""
    Draft202012Validator(OBSERVATIONS).validate(observations)
    coverage = observations.get("test_coverage", UNKNOWN)
    if coverage != UNKNOWN and coverage["covered"] > coverage["total"]:
        raise ValueError("covered count exceeds coverage denominator")
    assessment = {key: observations.get(key, UNKNOWN) for key in DIMENSIONS[:-1]}
    assessment["difficulty"] = {key: observations.get(key, UNKNOWN) for key in DIFFICULTIES}
    return assessment


def value(record):
    return UNKNOWN if record == UNKNOWN else record["value"]


def record_l0_advice(store, *, task_id, requirements_ref, proposal, source, invocation_ref=None):
    """Retain the result of an independently authorized L0 semantic consultation."""
    trace = {
        "task_id": task_id, "requirements_ref": requirements_ref, "source": source,
        "proposal": proposal, "invocation_ref": invocation_ref, **BOUNDARY,
    }
    Draft202012Validator(ADVICE_TRACE).validate(trace)
    if invocation_ref is not None:
        store.read(invocation_ref)
    return {**proposal, "source": source, "trace_ref": store.artifact(trace)}


def mask_observation(evidence, evidence_ref):
    """Classify a reviewed mask receipt using region identity, never size percentages."""
    if not isinstance(evidence, dict):
        raise ValueError("mask evidence must be an object")
    history = evidence.get("pair", {})
    regions = evidence.get("regions", [])
    Draft202012Validator(REGIONS).validate(regions)
    if not isinstance(history, dict):
        raise ValueError("history pair evidence must be an object")
    if (history.get("status") == "paired" and history.get("actual_modification") is True
            and history.get("direct_parent") is True):
        shape = "git_revert"
    elif not regions:
        return UNKNOWN
    elif len({region["module"] for region in regions}) > 1:
        shape = "cross_module"
    elif len({region["symbol"] for region in regions}) > 1:
        shape = "related_functions"
    elif len(regions) == 1 and regions[0]["scope"] in ("function_body", "micro_region"):
        shape = regions[0]["scope"]
    else:
        return UNKNOWN
    return {"value": shape, "source": "mask_scope", "evidence_ref": evidence_ref}


def decide(assessment, *, root_atomic, advice):
    """Select by readiness and trusted evidence, with advice compared after selection."""
    fact = UNKNOWN
    context = assessment["context"]
    semantic = value(assessment["semantic"])
    if value(context) != "sufficient" or semantic == UNKNOWN:
        entry, reason = "L0", "information_missing_or_unverified"
        fact = context["requested_fact"] if value(context) == "missing" else "missing_task_information"
    elif (semantic == "needs_formalization" or not root_atomic
          or value(assessment["atomicity"]) != "atomic"
          or value(assessment["dependency"]) != "closed"):
        entry, reason = "L1", "formalization_or_planning_required"
    elif semantic == "verified_behavior" and value(assessment["completion"]) == "implementation_missing":
        entry, reason = "L3", "verified_behavior_needs_implementation"
    else:
        entry, reason = "L2", "bounded_contract_needs_reasoning"
    comparison = UNKNOWN if advice == UNKNOWN else ("matches" if advice["entry"] == entry else "differs")
    return {"entry": entry, "reason": reason, "requested_fact": fact, "advice_comparison": comparison}


def routing_record(packet, *, root_snapshot, source_ref, read):
    """Validate referenced source artifacts and derive all persisted routing fields."""
    Draft202012Validator(PACKET).validate(packet)
    if packet["root_ref"] != digest(root_snapshot):
        raise ValueError("routing evidence belongs to a different root snapshot")
    observations, advice = packet["observations"], packet["l0_advice"]
    assessment = assess(observations)
    for item in observations.values():
        read(item["evidence_ref"])
        if "rubric_ref" in item:
            read(item["rubric_ref"])
    shape = packet["shape"]
    if shape != UNKNOWN and shape != mask_observation(read(shape["evidence_ref"]), shape["evidence_ref"]):
        raise ValueError("shape disagrees with recorded mask scope")
    assistance = packet.get("teacher_assistance", [])
    for item in assistance:
        read(item["trace_ref"])
    if advice != UNKNOWN:
        trace = read(advice["trace_ref"])
        Draft202012Validator(ADVICE_TRACE).validate(trace)
        proposal = {key: advice[key] for key in L0_PROPOSAL["properties"]}
        if any(trace.get(key) != expected for key, expected in {
            "task_id": packet["task_id"], "requirements_ref": packet["requirements_ref"],
            "source": advice["source"], "proposal": proposal,
        }.items()):
            raise ValueError("L0 advice is not bound to this task and requirements")
        invocation_ref = trace.get("invocation_ref")
        if invocation_ref is not None:
            read(invocation_ref)
    semantic = assessment["semantic"]
    origin_ref = packet.get("requirement_record_ref")
    if origin_ref is not None:
        from . import requirement_origin
        origin = requirement_origin.checked(
            read, read(origin_ref), task_id=packet["task_id"],
            requirements_ref=packet["requirements_ref"], language=packet["language"],
        )
        if requirement_origin.with_origin(origin, origin_ref) != observations:
            raise ValueError("routing observations differ from frozen requirements")
    elif semantic != UNKNOWN and semantic["requirement_origin"] != UNKNOWN:
        raise ValueError("semantic origin requires a frozen requirement record")
    criteria = root_snapshot["atomicity"]
    root_atomic = all(criteria[key] is True for key in (
        "local_responsibility", "bounded_context", "separable_contract", "independently_verifiable",
    ))
    record = {
        "version": VERSION, "review_ref": source_ref, "language": packet["language"],
        "shape": packet["shape"], "assessment": assessment, "initial_state": {
            "root_atomic": root_atomic, "requirements_ref": packet["requirements_ref"],
            "test_coverage": observations.get("test_coverage", UNKNOWN),
        }, "l0_advice": advice, "teacher_assistance": assistance,
        "decision": decide(assessment, root_atomic=root_atomic, advice=advice),
        **BOUNDARY,
    }
    if origin_ref is not None:
        record["requirement_record_ref"] = origin_ref
    Draft202012Validator(ROUTING).validate(record)
    return record


def distribution(rows, *, soft_targets=None):
    """Report joint counts and support gaps without rejecting any sampling mix."""
    targets = {} if soft_targets is None else soft_targets
    if set(targets) - set(SHAPES) or any(
        type(weight) not in (int, float) or not 0 <= weight <= 1 for weight in targets.values()
    ):
        raise ValueError("soft target weights must be fractions by shape")
    counts = Counter((row["language"], value(row["shape"])) for row in rows)
    languages = sorted({language for language, _ in counts})
    columns = (*SHAPES, UNKNOWN)
    table = {language: {shape: counts[language, shape] for shape in columns} for language in languages}
    totals = {shape: sum(row[shape] for row in table.values()) for shape in columns}
    total = sum(totals.values())
    shares = {shape: count / total for shape, count in totals.items()} if total else {}
    return {"total": total, "shape_by_language": table, "shape_totals": totals,
            "missing_cells": {language: [shape for shape in SHAPES if not row[shape]]
                              for language, row in table.items()},
            "actual_shares": shares, "soft_targets": dict(targets),
            "share_minus_target": {shape: shares[shape] - weight for shape, weight in targets.items()}
            if total else {}}


def backfill(manifests):
    """Assess historical target plans from their locators without creating samples."""
    rows, identities = [], set()
    for filename in manifests:
        path = Path(filename)
        content = parse(path.read_text())
        language = content["language"]
        for target in content["targets"]:
            task_id = target["id"]
            if (language, task_id) in identities:
                raise ValueError("duplicate target identity")
            identities.add((language, task_id))
            # TS source_locations and Rust related_symbols may contain support
            # code. Only the explicit multi-symbol target list counts as a group.
            grouped = len(target.get("symbols", ())) > 1
            locator = (grouped or target.get("function") or target.get("symbol")
                       or target.get("source_locations"))
            rows.append({
                "task_id": task_id, "language": language, "shape": {
                    "value": "related_functions" if grouped else "function_body",
                    "source": "historical_target_plan",
                    "locator": f"{path.name}#targets/{task_id}", "record_digest": digest(target),
                } if locator else UNKNOWN,
                "assessment": assess({}), **BOUNDARY,
            })
    return rows
