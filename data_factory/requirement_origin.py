"""Frozen factory-side requirements and versioned C6 observations."""

from jsonschema import Draft202012Validator

from . import incompleteness as c6
from .common.schema import digest

VERSION = "minari.requirement-origin/1"
PURPOSE = c6.choice("explicit", "derived", "recover_author_intent", "synthetic_task", "hypothesis")
REVIEW_CHECKS = ("answer_leakage", "constraint_coverage", "unambiguous", "solvable")
FLAGS = {key: {"const": value} for key, value in c6.BOUNDARY.items()}
REVIEW = c6.closed({
    "reviewer": c6.TEXT, "requirements_ref": c6.REF, "source_ref": c6.REF,
    "checks": c6.closed({key: c6.closed({"verdict": c6.choice("PASS", "FAIL", c6.UNKNOWN),
                                         "evidence_ref": c6.REF}) for key in REVIEW_CHECKS}),
})
REVIEW_EVIDENCE = c6.closed({
    "check": c6.choice(*REVIEW_CHECKS), "verdict": c6.choice("PASS", "FAIL", c6.UNKNOWN),
    "requirements_ref": c6.REF, "source_ref": c6.REF, "reviewer": c6.TEXT,
    "observation": c6.TEXT,
})
AUTHOR_EVIDENCE = c6.closed({
    "requirements_ref": c6.REF, "source_ref": c6.REF, "author_statement_ref": c6.REF,
    "reviewer": c6.TEXT,
})
RECORD = c6.closed({
    "schema": {"const": VERSION}, "task_id": c6.TEXT, "language": c6.TEXT,
    "requirements_ref": c6.REF, "level": c6.choice("R0", "R1", "R2", "R3"),
    "purpose": PURPOSE, "source_ref": c6.REF, "originator": c6.TEXT,
    "source_kind": c6.choice("offline_fixture", "reviewed_source"),
    "construction_ref": c6.REF, "review_ref": c6.REF, "author_evidence_ref": c6.REF,
    "observations": c6.OBSERVATIONS, "assessment": c6.ROUTING["properties"]["assessment"], **FLAGS,
}, required=["schema", "task_id", "language", "requirements_ref", "level", "purpose",
             "source_ref", "originator", "source_kind", "observations", "assessment", "review_ref", *FLAGS])
RECORD["allOf"] = [
    {"if": {"properties": {"level": {"const": level}}},
     "then": {"properties": {"purpose": c6.choice(*purposes)}, "required": list(required)}}
    for level, purposes, required in (
        ("R0", ("explicit",), ()), ("R1", ("derived",), ("construction_ref",)),
        ("R2", ("recover_author_intent", "synthetic_task"), ("construction_ref",)),
        ("R3", ("hypothesis",), ()),
    )
] + [{"if": {"properties": {"purpose": {"const": "recover_author_intent"}}},
      "then": {"required": ["author_evidence_ref"]}}]


def checked(read, record, *, task_id, requirements_ref, language):
    Draft202012Validator(RECORD).validate(record)
    if (record["task_id"], record["requirements_ref"], record["language"]) != (
        task_id, requirements_ref, language,
    ):
        raise ValueError("requirement versions differ")
    if not isinstance(read(requirements_ref), str):
        raise ValueError("frozen requirements must be text")
    read(record["source_ref"])
    if "construction_ref" in record:
        read(record["construction_ref"])
    if "author_evidence_ref" in record:
        author = read(record["author_evidence_ref"])
        Draft202012Validator(AUTHOR_EVIDENCE).validate(author)
        if (author["requirements_ref"] != requirements_ref or author["source_ref"] != record["source_ref"]
                or author["reviewer"] == record["originator"]):
            raise ValueError("original intent evidence differs from frozen requirement version")
        read(author["author_statement_ref"])
    review = read(record["review_ref"])
    Draft202012Validator(REVIEW).validate(review)
    if (review["reviewer"] == record["originator"] or review["requirements_ref"] != requirements_ref
            or review["source_ref"] != record["source_ref"]):
        raise ValueError("requirement review is not independent and version-bound")
    for name, check in review["checks"].items():
        proof = read(check["evidence_ref"])
        Draft202012Validator(REVIEW_EVIDENCE).validate(proof)
        if proof != {"requirements_ref": requirements_ref, "source_ref": record["source_ref"],
                     "reviewer": review["reviewer"], "check": name, "verdict": check["verdict"],
                     "observation": proof["observation"]}:
            raise ValueError("requirement review evidence is for a different subject")
        if record["level"] != "R3" and check["verdict"] != "PASS":
            raise ValueError("R0–R2 require a passing independent requirement review")
    for item in record["observations"].values():
        read(item["evidence_ref"])
        if "rubric_ref" in item:
            read(item["rubric_ref"])
    if record["assessment"] != c6.assess(record["observations"]):
        raise ValueError("six-dimensional assessment differs from its recorded observations")
    semantic = record["observations"].get("semantic")
    if semantic and semantic["requirement_origin"] != c6.UNKNOWN:
        raise ValueError("the requirement origin is attached after freezing its observations")
    return record


def record_review(store, *, reviewer, requirements_ref, source_ref, checks):
    """Persist independently gathered observations, bound to the reviewed text."""
    identity = {"requirements_ref": requirements_ref, "source_ref": source_ref, "reviewer": reviewer}
    review = {**identity, "checks": {}}
    for key, item in checks.items():
        proof = {**identity, "check": key, "verdict": item["verdict"],
                 "observation": item["observation"]}
        Draft202012Validator(REVIEW_EVIDENCE).validate(proof)
        review["checks"][key] = {"verdict": item["verdict"], "evidence_ref": store.artifact(proof)}
    Draft202012Validator(REVIEW).validate(review)
    return store.artifact(review)


def with_origin(record, record_ref):
    observations = dict(record["observations"])
    if "semantic" in observations:
        observations["semantic"] = {**observations["semantic"], "requirement_origin": {
            "level": record["level"], "record_ref": record_ref,
        }}
    return observations


def freeze(store, *, task_id, language, requirements, level, purpose, source_ref,
           originator, source_kind, observations, **references):
    """Called by the trusted source pipeline before Runtime admission."""
    record = {"schema": VERSION, "task_id": task_id, "language": language,
              "requirements_ref": store.artifact(requirements), "level": level, "purpose": purpose,
              "source_ref": source_ref, "originator": originator, "source_kind": source_kind,
              "observations": observations, "assessment": c6.assess(observations),
              **references, **c6.BOUNDARY}
    checked(store.read, record, task_id=task_id, requirements_ref=digest(requirements), language=language)
    ref = store.artifact(record)
    return ref, with_origin(record, ref)


def reassess(store, origin_ref, *, evidence, previous_ref=None):
    """Append independently sourced C6 observations, preserving the predecessor."""
    origin = store.read(origin_ref)
    checked(store.read, origin, task_id=origin["task_id"], requirements_ref=origin["requirements_ref"],
            language=origin["language"])
    if previous_ref is None:
        before = c6.assess(with_origin(origin, origin_ref))
    else:
        previous = store.read(previous_ref)
        if previous.get("schema") != "minari.requirement-reassessment/1" or previous["origin_ref"] != origin_ref:
            raise ValueError("reassessment predecessor belongs to another requirement version")
        before = previous["assessment"]
    after = {**before, "difficulty": dict(before["difficulty"])}
    if not evidence:
        raise ValueError("reassessment requires new independent evidence")
    for key, item in evidence.items():
        if key not in ("semantic", "atomicity", *c6.DIFFICULTIES):
            raise ValueError("unsupported reassessment dimension")
        schema = {"semantic": c6.SEMANTIC, "atomicity": c6.ATOMICITY, **c6.DIFFICULTY_ITEM}[key]
        Draft202012Validator(schema).validate(item)
        target = after["difficulty"] if key in c6.DIFFICULTIES else after
        if target[key] == item or (target[key] != c6.UNKNOWN and
                                   target[key]["evidence_ref"] == item["evidence_ref"]):
            raise ValueError("reassessment requires new evidence")
        receipt = store.read(item["evidence_ref"])
        if not isinstance(receipt, dict) or receipt.get("origin_ref") != origin_ref or (
            receipt.get("kind") != item["source"]
        ):
            raise ValueError("reassessment requires version-bound independent evidence")
        if key in ("teacher_measured", "student_measured") and (
            receipt.get("executed") is not True or type(receipt.get("attempts")) is not int
            or receipt["attempts"] < 1
        ):
            raise ValueError("measured difficulty requires actual recorded attempts")
        if "rubric_ref" in item:
            store.read(item["rubric_ref"])
        if key == "semantic" and item["requirement_origin"] != {"level": origin["level"], "record_ref": origin_ref}:
            raise ValueError("semantic reassessment differs from frozen requirement origin")
        target[key] = item
    record = {"schema": "minari.requirement-reassessment/1", "origin_ref": origin_ref,
              "previous_ref": previous_ref, "assessment": after, **c6.BOUNDARY}
    ref = store.artifact(record)
    store.append("quarantine", "c4-reassessment:" + ref, record)
    return ref
