"""Quarantined root reviews and counterfactual material for C4."""

from jsonschema import Draft202012Validator

from . import incompleteness as c6, requirement_origin
from .common.schema import digest


ROOT_REVIEW = c6.closed({
    "candidate_ref": c6.REF, "origin_ref": c6.REF, "reviewer": c6.TEXT,
    "verdict": c6.choice("PASS", "FAIL", c6.UNKNOWN), "reason": c6.TEXT,
    "evidence_ref": c6.REF,
})
SIDE = c6.closed({
    "artifact_ref": c6.REF, "origin_ref": c6.REF, "verification_ref": c6.REF,
})
EXECUTED = c6.closed({
    "artifact_ref": c6.REF, "origin_ref": c6.REF, "verifier": c6.TEXT,
    "executed": {"const": True}, "verdict": c6.choice("PASS", "FAIL"),
    "evidence_ref": c6.REF,
})
COMPARISON = c6.closed({
    "reviewer": c6.TEXT, "better": SIDE, "worse": SIDE, "requirement_coverage_ref": c6.REF,
    "reason": c6.TEXT,
})
PAIR = c6.closed({
    "view": c6.choice("quality", "alignment"),
    "scope": {"const": "counterfactual"}, "better": SIDE, "worse": SIDE,
    "comparison_ref": c6.REF, "source_kind": c6.choice("offline_fixture", "reviewed_source"),
    **requirement_origin.FLAGS,
})
PAIR["allOf"] = [{
    "if": {"properties": {"view": {"const": "quality"}}},
    "then": {"properties": {"comparison_ref": c6.REF}},
    "else": {"properties": {"comparison_ref": {"const": None}}},
}]
PAIR["properties"]["comparison_ref"] = {"oneOf": [c6.REF, {"type": "null"}]}


def origin(read, ref):
    record = read(ref)
    return requirement_origin.checked(
        read, record, task_id=record["task_id"], requirements_ref=record["requirements_ref"],
        language=record["language"],
    )


def records_prefix(run_id, task_id):
    return "c4-material:" + digest([run_id, task_id]) + ":"


def checked_pair(read, record, *, anchor_ref, source_kind):
    Draft202012Validator(PAIR).validate(record)
    view = record["view"]
    better, worse = record["better"], record["worse"]
    if better["origin_ref"] != anchor_ref:
        raise ValueError("counterfactual is not anchored to this frozen task")
    sides = []
    for item, state in ((better, "PASS"), (worse, "PASS" if view == "quality" else "FAIL")):
        requirement = origin(read, item["origin_ref"])
        if requirement["level"] == "R3":
            raise ValueError("R3 hypotheses cannot supply counterfactual labels")
        read(item["artifact_ref"])
        proof = read(item["verification_ref"])
        Draft202012Validator(EXECUTED).validate(proof)
        if (proof["verdict"] != state or proof["origin_ref"] != item["origin_ref"]
                or proof["artifact_ref"] != item["artifact_ref"]
                or proof["verifier"] == requirement["originator"]):
            raise ValueError("counterfactual lacks independent candidate-specific evidence")
        read(proof["evidence_ref"])
        sides.append(requirement)
    if record["source_kind"] != ("offline_fixture" if any(
        item["source_kind"] == "offline_fixture" for item in sides
    ) or source_kind == "offline_http_fixture" else "reviewed_source"):
        raise ValueError("counterfactual source kind differs from its requirement records")
    if view == "alignment":
        if (better["artifact_ref"] != worse["artifact_ref"]
                or sides[0]["requirements_ref"] == sides[1]["requirements_ref"]
                or sides[0]["source_ref"] != sides[1]["source_ref"]
                or sides[0]["language"] != sides[1]["language"]
                or sides[0]["task_id"] != sides[1]["task_id"]):
            raise ValueError("Alignment counterfactual must vary only reviewed requirements of one task")
    else:
        if better["origin_ref"] != worse["origin_ref"] or better["artifact_ref"] == worse["artifact_ref"]:
            raise ValueError("Quality counterfactual must vary only the implementation")
        comparison = read(record["comparison_ref"])
        Draft202012Validator(COMPARISON).validate(comparison)
        if comparison["better"] != better or comparison["worse"] != worse:
            raise ValueError("Quality comparison refers to another implementation pair")
        coverage = read(comparison["requirement_coverage_ref"])
        if (coverage.get("executed") is not True or coverage.get("equivalence") != "PASS"
                or coverage.get("origin_ref") != better["origin_ref"]
                or coverage.get("artifact_refs") != [better["artifact_ref"], worse["artifact_ref"]]
                or not coverage.get("evidence_ref")):
            raise ValueError("Quality counterfactual lacks independent equivalence evidence")
        read(coverage["evidence_ref"])
    return record


def record_pair(runtime, task_id, *, view, better, worse, comparison_ref=None):
    task = runtime._task(task_id)
    route = runtime.store.read(task["route_ref"])
    anchor_ref = route["routing"]["requirement_record_ref"]
    requirements = [origin(runtime.store.read, side["origin_ref"]) for side in (better, worse)]
    record = checked_pair(runtime.store.read, {
        "scope": "counterfactual", "view": view, "better": better, "worse": worse,
        "comparison_ref": comparison_ref, "source_kind": (
            "offline_fixture" if runtime.source_kind == "offline_http_fixture" or any(
                item["source_kind"] == "offline_fixture" for item in requirements
            ) else "reviewed_source"
        ), **c6.BOUNDARY,
    }, anchor_ref=anchor_ref, source_kind=runtime.source_kind)
    ref = runtime.store.artifact(record)
    runtime.store.append("quarantine", records_prefix(runtime.run_id, task_id) + ref,
                         {"material_ref": ref, "scope": record["scope"], **c6.BOUNDARY})
    return ref


def root_candidate(runtime, task_id):
    if runtime._task(task_id)["status"] != "VERIFIED":
        raise ValueError("root alignment review requires independently completed root")
    graph = runtime.queue.graphs.load(task_id)
    evidence = graph.evidence_for(graph.root_id)
    if evidence is None:
        raise ValueError("verified root has no current evidence")
    return {"node_id": graph.root_id, "node_version": graph.node_version(graph.root_id),
            "graph_revision": graph.revision, "outputs": dict(evidence.outputs),
            "passed_checks": dict(evidence.passed_checks)}


def checked_root(read, record, *, task_id, anchor_ref, candidate):
    if (record["view"] != "alignment" or record["scope"] != "root_requirements"
            or record["task_id"] != task_id or record["candidate_ref"] != digest(candidate)
            or any(record[key] != value for key, value in c6.BOUNDARY.items())):
        raise ValueError("root requirement review differs from current completion")
    review = read(record["review_ref"])
    Draft202012Validator(ROOT_REVIEW).validate(review)
    requirement = origin(read, anchor_ref)
    if (review["origin_ref"] != anchor_ref or review["candidate_ref"] != record["candidate_ref"]
            or review["reviewer"] == requirement["originator"]):
        raise ValueError("root requirement review is not independent and version-bound")
    read(review["evidence_ref"])
    return review


def record_root_review(runtime, task_id, *, review):
    """Invoke a trusted root-level reviewer after the independent business gate."""
    task = runtime._task(task_id)
    route = runtime.store.read(task["route_ref"])
    anchor_ref = route["routing"]["requirement_record_ref"]
    candidate = root_candidate(runtime, task_id)
    candidate_ref = runtime.store.artifact(candidate)
    def reviewed_output(ref):
        payload = runtime.store.read(ref)
        if isinstance(payload, dict) and isinstance(payload.get("artifact_ref"), str):
            try:
                artifact = runtime.store.read(payload["artifact_ref"])
            except (KeyError, OSError, ValueError):
                artifact = None
            if isinstance(artifact, dict) and "content" in artifact:
                return artifact
        return payload

    result = review({
        "origin_ref": anchor_ref, "candidate_ref": candidate_ref,
        "requirements": runtime.store.read(route["initial_state"]["requirements_ref"]),
        "outputs": {key: reviewed_output(ref) for key, ref in candidate["outputs"].items()},
    })
    record = {"view": "alignment", "scope": "root_requirements", "task_id": task_id,
              "candidate_ref": candidate_ref, "review_ref": runtime.store.artifact(result), **c6.BOUNDARY}
    checked_root(runtime.store.read, record, task_id=task_id, anchor_ref=anchor_ref, candidate=candidate)
    ref = runtime.store.artifact(record)
    runtime.store.append("quarantine", records_prefix(runtime.run_id, task_id) + ref,
                         {"material_ref": ref, "scope": record["scope"], **c6.BOUNDARY})
    return ref
