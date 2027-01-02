"""Replayable, offline L2 projections and node-local round admission.

The caller supplies a trusted Primitive allowlist and a local checker. The
teacher-shaped output is a separate, untrusted JSON object. The checker receives
only the projection and the schema-checked output and must be side-effect-free.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict
from enum import Enum

from behavior_proto.validator import validate as validate_behavior

from .common.schema import canonical, digest
from .common.storage import safe
from .l0_recovery import L2_GAP_PREFIX, l2_gap_requested_fact, resolved_l2_gap
from .l3_composition import L3FlowbackRejected, read_l2_failure
from . import or_selection
from .node_graph import NodeEvidence, atomicity_credential_errors, validate_atomicity_assessment
from .node_queue import _parent_obligations_ready
from .node_rounds import NodeRounds


class OutputKind(str, Enum):
    INTERMEDIATE_BEHAVIOR = "intermediate_behavior"
    LOCAL_PLAN = "local_plan"
    BINDING = "binding"
    CHILD_PROPOSAL = "child_proposal"
    GAP = "gap"
    STOP = "stop"
    TYPED_HOLE = "typed_hole"


class L2Rejected(ValueError):
    """Rejected input or output, with a persisted, payload-free event ID."""

    event_id = None


SCHEMA = """
CREATE TABLE IF NOT EXISTS l2_reason_artifacts (
    run_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(run_id, ref)
);
CREATE TABLE IF NOT EXISTS l2_reason_submissions (
    run_id TEXT NOT NULL,
    invocation_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    node_version INTEGER NOT NULL,
    closed INTEGER NOT NULL CHECK(closed IN (0,1)),
    fingerprint TEXT NOT NULL,
    receipt TEXT NOT NULL,
    PRIMARY KEY(run_id, invocation_id)
);
CREATE INDEX IF NOT EXISTS l2_reason_closed_node
    ON l2_reason_submissions(run_id, task_id, node_id, node_version) WHERE closed=1;
CREATE TABLE IF NOT EXISTS l2_reason_events (
    event_id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    event TEXT NOT NULL,
    reason TEXT NOT NULL,
    ref TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS l2_reason_ingress_events (
    ingress_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    entrypoint TEXT NOT NULL,
    stage TEXT NOT NULL,
    decision TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

_BOUNDARY = {"training_eligible": False, "production_enabled": False}
_SCALAR_KINDS = {
    "boolean": (bool,), "integer": (int,), "number": (int, float),
    "string": (str,), "null": (type(None),),
}
_FORBIDDEN_FIELDS = {
    "siblinganswer", "siblinganswers", "unrelatedsiblings", "future",
    "futureinfo", "futureinformation", "futureoutputs", "oracle", "privateoracle",
    "teacherhiddenreference", "teacherhiddenreferences", "hiddenreference",
    "hiddenreferences", "hiddenanswer", "rootanswer", "wholetask",
    "entiretask", "rootsolution", "finalcode",
}


def _reject(reason):
    raise L2Rejected(reason)


def _fields(value, required, optional=()):
    if (not isinstance(value, dict) or not set(required) <= value.keys()
            or value.keys() - set(required) - set(optional)):
        _reject("unexpected or missing structured fields")


def _string(value):
    if not isinstance(value, str) or not value.strip():
        _reject("expected a nonempty string")
    return value


def _refs(values):
    if not isinstance(values, (list, tuple)):
        _reject("expected a list of references")
    refs = [_string(value) for value in values]
    if len(set(refs)) != len(refs):
        _reject("duplicate references")
    return refs


def _json(value):
    try:
        return safe(json.loads(canonical(value)))
    except (ValueError, TypeError, RecursionError, OverflowError):
        _reject("payload must be safe JSON")


def _guard_fields(value):
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = re.sub(r"[^a-z0-9]", "", key.lower())
            if normalized in _FORBIDDEN_FIELDS:
                _reject("forbidden visibility field")
            _guard_fields(child)
    elif isinstance(value, list):
        for child in value:
            _guard_fields(child)


def _outside_text(graph, node, visible_refs, *, allowed_contracts=()):
    """Known cross-node contracts and unreleased graph evidence are out of scope."""
    hidden = set()
    for other in graph.nodes:
        if other.node_id == node.node_id:
            continue
        if other.node_id not in allowed_contracts and (
            other.node_id == graph.root_id or other.contract != node.contract
        ):
            hidden.add(other.contract)
        evidence = graph.evidence_for(other.node_id)
        if evidence is not None:
            hidden.update(ref for _, ref in (*evidence.outputs, *evidence.passed_checks)
                          if ref not in visible_refs)
    return hidden


def _local_text(value, hidden, min_length=8):
    if isinstance(value, str):
        if any(item == value or (len(item) >= min_length and item in value)
               for item in hidden):
            _reject("cross-node contract or evidence content")
    elif isinstance(value, dict):
        for child in value.values():
            _local_text(child, hidden, min_length)
    elif isinstance(value, list):
        for child in value:
            _local_text(child, hidden, min_length)


def _port_map(ports):
    return {port.name: port.kind for port in ports}


def _artifact_ref(kind, payload):
    return "l2:" + digest([kind, payload])


def initial_fact_source_binding(source):
    """Bind the exact authorized source entry used by a projected initial fact."""
    return {
        "source_ref": source.get("source_ref"),
        "source_snapshot_ref": source.get("source_snapshot_ref"),
        "resource": source.get("resource"),
        "roles": sorted(source.get("roles", ())),
        "license_ref": source.get("license_ref"),
        "permission_ref": source.get("permission_ref"),
        "source_admission_ref": source.get("source_admission_ref"),
        "source_entry_digest": digest(source),
    }


def _source_entry_current(source, *, task_id, read):
    """Recheck the current source/permission receipts without granting new rights."""
    if not isinstance(source, dict):
        return False
    snapshot = source.get("source_snapshot_ref")
    if not isinstance(snapshot, str) or not snapshot.strip():
        return False
    try:
        read(snapshot)
        license_decision = source.get("license_decision")
        if license_decision is not None and license_decision != "allowed":
            return False
        contamination_status = source.get("contamination_status")
        if contamination_status is not None and contamination_status != "clear":
            return False
        permission_status = source.get("permission_status")
        if (permission_status is not None
                and permission_status not in ("recorded", "allowed")):
            return False
        license_ref = source.get("license_evidence_ref")
        if license_ref is not None:
            license_evidence = read(license_ref)
            if (not isinstance(license_evidence, dict)
                    or license_evidence.get("kind") != "source_license_evidence"
                    or license_evidence.get("content_ref") != snapshot
                    or license_evidence.get("license") != source.get("license")
                    or license_evidence.get("decision") != "allowed"):
                return False
        contamination_ref = source.get("contamination_evidence_ref")
        if contamination_ref is not None:
            contamination = read(contamination_ref)
            if (not isinstance(contamination, dict)
                    or contamination.get("kind") != "source_contamination_evidence"
                    or contamination.get("content_ref") != snapshot
                    or contamination.get("status") != "clean"
                    or contamination.get("matches") != []):
                return False
        permission_ref = source.get("permission_receipt_ref")
        if permission_ref is not None:
            receipt = read(permission_ref)
            if (not isinstance(receipt, dict)
                    or receipt.get("kind") != "source_permission_receipt"
                    or receipt.get("task_id") != task_id
                    or receipt.get("content_ref") != snapshot
                    or receipt.get("permission") != "teacher_context"
                    or receipt.get("resource") != source.get("resource")
                    or sorted(receipt.get("roles", ())) != sorted(source.get("roles", ()))):
                return False
        admission_ref = source.get("source_admission_ref")
        if admission_ref is not None:
            admission = read(admission_ref)
            if (not isinstance(admission, dict)
                    or admission.get("training_admission_reasons") != []):
                return False
    except (KeyError, OSError, TypeError, ValueError):
        return False
    return True


def _validate_scope(scope, boundary):
    _fields(scope, ("reads", "writes"))
    for access in ("reads", "writes"):
        if not set(_refs(scope[access])) <= set(boundary[access]):
            _reject("output exceeds the local read/write scope")


def _validate_parts(parts, visible):
    if not isinstance(parts, dict) or not parts:
        _reject("child proposal parts must be a nonempty object")
    known_obligations = {
        item["id"] for item in visible["goal"].get("obligations", [])
        if isinstance(item, dict) and "id" in item
    }
    for alias, part in parts.items():
        _string(alias)
        _fields(part, ("goal", "outputs", "duties"),
                ("scope", "constraints", "inherits", "inputs"))
        _string(part["goal"])
        outputs = part["outputs"]
        if not isinstance(outputs, dict) or not outputs:
            _reject("part outputs must be a nonempty object")
        for name, kind in outputs.items():
            _string(name)
            _string(kind)
        duties = part["duties"]
        if not isinstance(duties, dict) or not duties:
            _reject("part duties must be a nonempty object")
        for duty_id, items in duties.items():
            _string(duty_id)
            if known_obligations and duty_id not in known_obligations:
                _reject("part duty is outside the local contract")
            if not isinstance(items, list) or not items:
                _reject("part duty needs at least one declared item")
            for duty in items:
                _fields(duty, ("requirement", "checks"))
                _string(duty["requirement"])
                checks = duty["checks"]
                if not isinstance(checks, list) or not checks:
                    _reject("part duty needs independent checks")
                for check in checks:
                    _fields(check, ("method",), ("uses",))
                    _string(check["method"])
                    if "uses" in check:
                        _refs(check["uses"])
        if "scope" in part:
            _fields(part["scope"], (), ("reads", "writes"))
            for key in ("reads", "writes"):
                if key in part["scope"]:
                    _refs(part["scope"][key])
        if "constraints" in part:
            _refs(part["constraints"])
        if "inherits" in part:
            inherited = part["inherits"]
            if isinstance(inherited, dict):
                for port, spec in inherited.items():
                    _string(port)
                    if not isinstance(spec, dict) or set(spec) != {"duty", "purpose"}:
                        _reject("explicit inherited dependency requires duty and purpose")
                    _string(spec["duty"])
                    _string(spec["purpose"])
            else:
                _refs(inherited)
        if "inputs" in part:
            incoming = part["inputs"]
            if not isinstance(incoming, dict):
                _reject("part inputs must be an object")
            for name, link in incoming.items():
                _string(name)
                _fields(link, ("from_child", "output", "duty", "purpose"))
                for key in ("from_child", "output", "duty", "purpose"):
                    _string(link[key])
                if link["from_child"] not in parts:
                    _reject("part dependency selects an unknown sibling")
                target = parts[link["from_child"]]
                if link["output"] not in target["outputs"]:
                    _reject("part dependency selects an undeclared output")
                if link["duty"] not in duties:
                    _reject("part dependency must serve an owned duty")
    return parts


def _validate_output(output, visible, hidden, *, recursive=False, min_length=8):
    _guard_fields(output)
    _fields(output, ("target", "kind", "payload"), ("dependencies", "primitive_refs", "scope"))
    if canonical(output["target"]) != canonical(visible["target"]):
        _reject("output targets a different task, node, revision, or contract")
    try:
        kind = OutputKind(output["kind"])
    except ValueError:
        _reject("unknown L2 output kind")
    dependencies = output.get("dependencies", {})
    _fields(dependencies, (), visible["dependencies"])
    if any(visible["dependencies"][port] != ref for port, ref in dependencies.items()):
        _reject("output references a dependency that was not ready in the projection")
    if not set(_refs(output.get("primitive_refs", []))) <= set(visible["primitive_refs"]):
        _reject("output references a Primitive outside the projection")
    if "scope" in output:
        _validate_scope(output["scope"], visible["boundary"])

    payload = output["payload"]
    _local_text(payload, hidden, min_length)
    if kind is OutputKind.INTERMEDIATE_BEHAVIOR:
        _fields(payload, ("behavior",))
        if not recursive or not isinstance(payload["behavior"], dict):
            _string(payload["behavior"])
    elif kind is OutputKind.LOCAL_PLAN:
        _fields(payload, ("steps",))
        steps = payload["steps"]
        if not isinstance(steps, list) or not steps:
            _reject("local plan needs verifiable steps")
        for step in steps:
            _fields(step, ("action", "check"))
            _string(step["action"])
            if step["check"] not in visible["goal"]["checks"]:
                _reject("plan step check is outside the local contract")
    elif kind is OutputKind.BINDING:
        ports = visible["goal"]["outputs"]
        _fields(payload, ("outputs",))
        _fields(payload["outputs"], ports)
        for port, binding in payload["outputs"].items():
            _fields(binding, ("kind", "value"))
            if binding["kind"] != ports[port]:
                _reject("binding kind does not match the local output port")
            scalar_types = _SCALAR_KINDS.get(ports[port], (str, int, float, bool, type(None)))
            if type(binding["value"]) not in scalar_types:
                _reject("binding value does not match the local port's scalar type")
    elif kind is OutputKind.CHILD_PROPOSAL:
        _fields(payload, (), ("goal", "scope", "checks", "contract_change", "parts"))
        has_parts = "parts" in payload
        has_contract = "contract_change" in payload
        if has_parts:
            _validate_parts(payload["parts"], visible)
        if has_contract or not has_parts:
            if not {"goal", "scope", "checks"} <= payload.keys():
                _reject("structured fields")
            _string(payload["goal"])
            if not _refs(payload["checks"]):
                _reject("child proposal needs independent verification conditions")
            _validate_scope(payload["scope"], visible["boundary"])
        else:
            # Compatibility for the legacy role/1 explicit-parts wrapper; the
            # target role/2 branch carries only parts.  Every present optional
            # field is still checked rather than trusted.
            if "goal" in payload:
                _string(payload["goal"])
            if "scope" in payload:
                _validate_scope(payload["scope"], visible["boundary"])
            if "checks" in payload and not _refs(payload["checks"]):
                _reject("child proposal needs independent verification conditions")
        if has_contract:
            _string(payload["contract_change"])
    elif kind in (OutputKind.STOP, OutputKind.TYPED_HOLE):
        _fields(payload, ("reason",))
        _string(payload["reason"])
    else:
        _fields(payload, ("question",), ("input_port",))
        _string(payload["question"])
        if ("input_port" in payload
                and _string(payload["input_port"]) not in visible["goal"]["inputs"]):
            _reject("gap names an undeclared input port")
    return kind


def _checked_results(checks, visible, hidden, min_length=8):
    checks = _json(checks)
    _guard_fields(checks)
    _local_text(checks, hidden, min_length)
    _fields(checks, (), visible["goal"]["checks"])
    if not checks:
        _reject("independent checker supplied no evidence")
    for result in checks.values():
        _fields(result, ("verdict", "evidence_ref"), ("observation",))
        if result["verdict"] not in ("PASS", "FAIL", "UNKNOWN"):
            _reject("invalid independent checker verdict")
        _string(result["evidence_ref"])
        if "observation" in result:
            _string(result["observation"])
    return checks


class L2Reasoner:
    """Admission for synthesized L2 output on a shared NodeRounds Store.

    `primitive_allowlist` maps (task_id, node_id, node_version) to vetted
    candidate references. A listed candidate is visible only when requested.
    `checker(input, output)` supplies independently observed local check results.
    """

    training_eligible = False
    production_enabled = False

    def __init__(self, rounds: NodeRounds, *, checker, primitive_allowlist=None,
                 recursive=False, gap_claim_verifier=None,
                 hidden_match_min_length=8, scoped_composition=False,
                 or_selection_decision=None, or_resource_profiles=None):
        if not callable(checker):
            raise ValueError("an independent local checker is required")
        if gap_claim_verifier is not None and not callable(gap_claim_verifier):
            raise ValueError("gap_claim_verifier must be callable")
        for name, hook in (("or_selection_decision", or_selection_decision),
                           ("or_resource_profiles", or_resource_profiles)):
            if hook is not None and not callable(hook):
                raise ValueError(name + " must be callable")
        if (type(hidden_match_min_length) is not int
                or hidden_match_min_length < 1):
            raise ValueError("hidden_match_min_length must be a positive integer")
        self.rounds = rounds
        self.store = rounds.store
        self.run_id = rounds.run_id
        self.checker = checker
        self.recursive = recursive
        # Retained for callers that inspect the old flag; both paths now use
        # the same OR selection gate and never default to the first child.
        self.scoped_composition = scoped_composition
        self.or_selection_decision = or_selection_decision
        self.or_resource_profiles = or_resource_profiles
        self.gap_claim_verifier = gap_claim_verifier
        self.hidden_match_min_length = hidden_match_min_length
        self.primitive_allowlist = {
            key: frozenset(_refs(refs))
            for key, refs in (primitive_allowlist or {}).items()
        }
        with closing(self.store.connect()) as db, db:
            db.executescript(SCHEMA)

    def _event(self, db, task_id, node_id, event, reason, ref=None):
        cursor = db.execute(
            "INSERT INTO l2_reason_events(run_id,task_id,node_id,event,reason,ref) "
            "VALUES(?,?,?,?,?,?)", (self.run_id, task_id, node_id, event, reason, ref),
        )
        return cursor.lastrowid

    def _ingress_rejection(self, *, entrypoint, stage, reason_code, error):
        """Record an unbound envelope rejection without caller identity values."""
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                "INSERT INTO l2_reason_ingress_events"
                "(run_id,entrypoint,stage,decision,reason_code) VALUES(?,?,?,?,?)",
                (self.run_id, entrypoint, stage, "REJECTED", reason_code),
            )
        error.ingress_id = cursor.lastrowid
        return error

    def ingress_events(self):
        with closing(self.store.connect()) as db:
            rows = db.execute(
                "SELECT ingress_id,entrypoint,stage,decision,reason_code,created_at "
                "FROM l2_reason_ingress_events WHERE run_id=? ORDER BY ingress_id",
                (self.run_id,),
            ).fetchall()
        keys = ("ingress_id", "entrypoint", "stage", "decision", "reason_code", "created_at")
        return [dict(zip(keys, row)) for row in rows]

    def _put(self, db, kind, payload):
        ref = _artifact_ref(kind, payload)
        db.execute(
            "INSERT INTO l2_reason_artifacts VALUES(?,?,?,?) "
            "ON CONFLICT(run_id, ref) DO NOTHING",
            (self.run_id, ref, kind, canonical(payload)),
        )
        return ref

    def _read(self, db, ref, kind=None):
        row = db.execute(
            "SELECT kind,payload FROM l2_reason_artifacts WHERE run_id=? AND ref=?",
            (self.run_id, ref),
        ).fetchone()
        if row is None or (kind is not None and row[0] != kind):
            _reject("unknown L2 artifact reference")
        payload = json.loads(row[1])
        if ref != _artifact_ref(row[0], payload):
            _reject("L2 artifact digest mismatch")
        return payload

    def read_artifact(self, ref):
        """Replay the persisted projection, output, or validator artifact."""
        with closing(self.store.connect()) as db:
            return self._read(db, _string(ref))

    def _context(self, db, task_id, node_id):
        graph = self.rounds.graphs._load(db, task_id)
        if graph is None:
            _reject("unknown task graph")
        nodes = {node.node_id: node for node in graph.nodes}
        node = nodes.get(node_id)
        if node is None:
            _reject("unknown node")
        if self.recursive:
            if not _parent_obligations_ready(graph, node_id, nodes):
                _reject("parent obligations are not ready")
        elif graph.children_of(node_id) or (node.parent_id is None and not node.atomicity.is_atomic):
            _reject("decomposed nodes and non-atomic roots require their own route")
        closed = db.execute(
            "SELECT 1 FROM l2_reason_submissions "
            "WHERE run_id=? AND task_id=? AND node_id=? AND node_version=? AND closed=1",
            (self.run_id, task_id, node_id, graph.node_version(node_id)),
        ).fetchone()
        if closed or graph.evidence_for(node_id) is not None:
            _reject("node version is already closed")
        dependencies = graph.dependency_outputs(node_id)
        if dependencies is None:
            _reject("node dependencies are not ready")
        return graph, node, nodes, dependencies

    def _validate_primitives(self, task_id, node_id, node_version, primitive_refs):
        allowed = self.primitive_allowlist.get((task_id, node_id, node_version), ())
        if not set(primitive_refs) <= set(allowed):
            _reject("Primitive candidate is outside the node allowlist")

    def _gap_settled(self, db, gap_key):
        has_requests = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='l0_rec_requests'"
        ).fetchone() is not None
        if not has_requests:
            return False
        has_abandonments = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='l0_rec_abandonments'"
        ).fetchone() is not None
        rows = db.execute(
            "SELECT request_id,status FROM l0_rec_requests WHERE run_id=? AND gap_key=?",
            (self.run_id, gap_key),
        ).fetchall()
        for request_id, status in rows:
            if status == "WOKEN":
                return True
            if has_abandonments and db.execute(
                "SELECT 1 FROM l0_rec_abandonments WHERE request_id=?", (request_id,)
            ).fetchone() is not None:
                return True
        return False

    def _l1_continuation_feedback(self, db, graph, node, prev, ref):
        """Read structural provenance at its original revision, never as closure evidence."""
        try:
            artifact = self.store.read(ref)
        except (ValueError, OSError) as error:
            raise L2Rejected("L1 feedback requires a readable validator artifact") from error
        if (not isinstance(artifact, dict) or artifact.get("kind") != "l1_validator"
                or artifact.get("schema_version") != "minari.l1/1"):
            _reject("L1 feedback does not reference a current L1 validator artifact")
        binding = artifact.get("binding")
        origin = self.rounds.graphs._load(db, graph.task_id, prev["graph_revision"])
        if origin is None:
            _reject("L1 feedback validator graph snapshot is unavailable")
        original = next((item for item in origin.nodes if item.node_id == node.node_id), None)
        if original != node:
            _reject("L1 feedback no longer describes the current node contract")
        expected = {
            "run_id": self.run_id, "task_id": graph.task_id, "node_id": node.node_id,
            "graph_revision": origin.revision, "node_version": origin.node_version(node.node_id),
            "work_item_id": prev["work_item_id"], "invocation_id": prev["invocation_id"],
            "candidate_id": prev["candidate_id"],
        }
        if not isinstance(binding, dict) or any(binding.get(key) != value for key, value in expected.items()):
            _reject("L1 feedback validator binding is stale")
        payload = artifact.get("payload")
        if (not isinstance(payload, dict) or payload.get("result") != "ACCEPTED"
                or payload.get("output_revision") != origin.revision
                or payload.get("output_ref") not in prev["output_refs"]
                or payload.get("proposal_ref") not in prev["input_refs"]):
            _reject("L1 feedback validator did not accept the revision")
        for key in ("proposal_ref", "output_ref"):
            candidate = payload.get(key)
            try:
                self.store.read(_string(candidate))
            except (ValueError, OSError, KeyError) as error:
                raise L2Rejected(f"L1 feedback {key} is unavailable") from error
        feedback = {
            "ref": ref, "kind": "feedback",
            "diagnostic_ref": ref, "reason_code": "l1_structural_revision",
            "output_revision": payload.get("output_revision"),
            "proposal_digest": payload.get("proposal_digest"),
        }
        return feedback, ref

    def _feedback(self, db, graph, node, prev, kind, ref):
        if prev is None:
            if kind is not None or ref is not None:
                _reject("first round cannot cite prior feedback")
            return None, None
        if kind not in ("feedback", "independent_failure", "gap", "decomposition_change"):
            _reject("later L2 rounds require an explicit change_kind and prior check feedback")
        if ref not in prev["validator_refs"]:
            _reject("feedback must reference the immediately preceding round's validator")
        if prev["role"] == "L3" and kind == "independent_failure":
            try:
                return read_l2_failure(db, self.store, graph, node, prev, ref,
                                       opaque_ref=self.recursive), ref
            except L3FlowbackRejected as error:
                _reject(str(error))
        if self.recursive and prev["role"] == "L1":
            if kind != "feedback" or not graph.children_of(node.node_id):
                _reject("L1 continuation requires completed local child work")
            return self._l1_continuation_feedback(db, graph, node, prev, ref)
        feedback = self._read(db, ref, "validator")
        if feedback["output_ref"] not in prev["output_refs"]:
            _reject("feedback is not bound to the preceding round output")
        verdicts = {item["verdict"] for item in feedback["checks"].values()}
        if self.recursive and "FAIL" in verdicts and kind == "feedback":
            _reject("independent failure requires independent_failure change_kind")
        if kind == "feedback" and verdicts == {"PASS"} and not (
            self.recursive and self._read(db, feedback["output_ref"], "output")["kind"] == "local_plan"
        ):
            _reject("passing checks alone do not justify repeated inference")
        if kind == "independent_failure" and "FAIL" not in verdicts:
            _reject("independent failure requires a failed check")
        row = db.execute(
            "SELECT receipt FROM l2_reason_submissions WHERE run_id=? AND invocation_id=?",
            (self.run_id, prev["invocation_id"]),
        ).fetchone()
        request = json.loads(row[0])["request"] if row else None
        visible = {"ref": ref, "checks": feedback["checks"]}
        if self.recursive:
            prior = self._read(db, feedback["output_ref"], "output")
            if prior["kind"] == "local_plan":
                visible["prior_plan"] = prior["payload"]["steps"]
        if request is not None and kind not in ("gap", "decomposition_change"):
            if self.recursive and request["revision"] < graph.revision and kind == "feedback":
                if not self._gap_settled(db, request["request_id"]):
                    _reject("preceding L2 gap is still pending; exact resolution or settlement is required")
                expired = {
                    "ref": ref, "kind": "gap_expired",
                    "reason_code": "graph_revision_superseded",
                    "diagnostic_ref": ref,
                }
                return expired, ref
            _reject("preceding L2 gap requires resolved L0 feedback or a decomposition change")
        if kind == "gap":
            if request is None:
                _reject("gap cause requires a recorded request from the preceding round")
            if (request.get("round_work_item_id") != prev["work_item_id"]
                    or request["revision"] != graph.revision
                    or request["node_version"] != graph.node_version(node.node_id)):
                _reject("preceding L2 gap lacks a current queue binding")
            response = resolved_l2_gap(db, request)
            if response is None:
                _reject("preceding L2 gap requires an exact resolved L0 response")
            visible["gap_response"] = {
                "gap_request_id": request["request_id"],
                **{key: response[key] for key in (
                    "request_id", "response_id", "facts", "source_refs", "source_metadata",
                )},
            }
            return visible, response["response_id"]
        change_ref = ref
        if kind == "decomposition_change":
            if (graph.revision <= prev["graph_revision"]
                    or graph.node_version(node.node_id) == prev["node_version"]):
                _reject("decomposition cause requires a revised node in a newer graph")
            change_ref = "node-revision:" + digest([graph.task_id, node.node_id, graph.revision])
        return visible, change_ref

    def _claimed_gap_work(self, db, graph, node_id):
        if self.gap_claim_verifier is not None:
            work_item_id = self.gap_claim_verifier(db, graph, node_id)
            if isinstance(work_item_id, str) and work_item_id.strip():
                return work_item_id
            _reject("CLAIM_REQUIRED: L2 gap requires a current CLAIMED queue work item")
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='node_queue_work'"
        ).fetchone() is not None:
            row = db.execute(
                "SELECT work.work_item_id FROM node_queue_nodes AS node "
                "JOIN node_queue_work AS work ON work.run_id=node.run_id "
                "AND work.task_id=node.task_id AND work.node_id=node.node_id "
                "AND work.work_item_id=node.active_work_item_id "
                "WHERE node.run_id=? AND node.task_id=? AND node.node_id=? "
                "AND node.status='CLAIMED' AND work.status='CLAIMED' "
                "AND work.graph_revision=? AND work.node_version=?",
                (self.run_id, graph.task_id, node_id, graph.revision, graph.node_version(node_id)),
            ).fetchone()
            if row is not None:
                return row[0]
        _reject("CLAIM_REQUIRED: L2 gap requires a current CLAIMED queue work item")

    @staticmethod
    def _selection_hook(hook, request):
        return hook(request) if callable(hook) else hook

    @staticmethod
    def _selection_value(selections, node_id, obligation_id):
        value = (selections or {}).get(node_id, {}).get(obligation_id)
        if isinstance(value, dict) and value.get("schema") == or_selection.SELECTION_SCHEMA:
            return value.get("selected_node_id")
        return value

    def _prepare_or_selections(self, graph, node):
        """Resolve and persist currently legal OR selections before a write tx."""
        if graph.evidence_for(node.node_id) is not None:
            return {}
        or_duties = [item for item in node.obligations
                     if item.mode == "OR" and item.children]
        if not or_duties:
            return {}
        with closing(self.store.connect()) as db:
            try:
                existing = or_selection.node_selections(
                    db, self.store, run_id=self.run_id, graph=graph, node_id=node.node_id,
                )
            except or_selection.SelectionRejected:
                raise
            except (ValueError, OSError):
                existing = {}
        current = existing.get(node.node_id, {})
        selections = {node.node_id: {}}
        for obligation in or_duties:
            candidates = or_selection.legal_candidates(
                graph, obligation, read=self.store.read,
            )
            if not candidates:
                continue
            if obligation.obligation_id in current:
                selections[node.node_id][obligation.obligation_id] = (
                    current[obligation.obligation_id])
                continue
            request = or_selection.selection_request(
                graph, node, obligation, run_id=self.run_id, read=self.store.read,
            )
            decision = None
            profiles = None
            if len(candidates) > 1:
                try:
                    decision = self._selection_hook(self.or_selection_decision, request)
                    profiles = self._selection_hook(self.or_resource_profiles, request)
                except or_selection.SelectionRejected:
                    raise
                except (OSError, ValueError, TypeError) as error:
                    raise or_selection.SelectionRejected(
                        "or selection hook evidence is invalid"
                    ) from error
            outcome = or_selection.resolve_selection(
                graph, node, obligation, run_id=self.run_id,
                decision=decision, resource_profiles=profiles,
                read=self.store.read,
            )
            if outcome["status"] == "NO_CANDIDATE":
                continue
            if outcome["status"] != "SELECTED":
                raise or_selection.SelectionUncovered(
                    outcome.get("reason") or "OR selection strategy uncovered"
                )
            credential = outcome["credential"]
            or_selection.store_selection(
                self.store, run_id=self.run_id, graph=graph, node=node,
                obligation=obligation, credential=credential,
            )
            selections[node.node_id][obligation.obligation_id] = credential["selected_node_id"]
        return selections if selections[node.node_id] else {}

    def _prepare_context_or_selections(self, task_id, node_id):
        """Best-effort context lookup for pre-transaction OR resolution."""
        try:
            with closing(self.store.connect()) as db:
                graph, node, _, _ = self._context(db, task_id, node_id)
        except L2Rejected:
            return
        self._prepare_or_selections(graph, node)

    def _projection(self, db, task_id, node_id, primitive_refs, change_kind, feedback_ref,
                    initial_facts=None):
        graph, node, nodes, dependencies = self._context(db, task_id, node_id)
        version = graph.node_version(node_id)
        self._validate_primitives(task_id, node_id, version, primitive_refs)
        prev = self.rounds._last_round(db, task_id, node_id)
        feedback, change_ref = self._feedback(db, graph, node, prev, change_kind, feedback_ref)
        obligations = []
        ancestor_ids = set()
        branch = node
        while branch.parent_id is not None:
            parent = nodes[branch.parent_id]
            ancestor_ids.add(parent.node_id)
            obligations.extend(
                {"id": obligation.obligation_id, "requirement": obligation.requirement}
                for obligation in parent.obligations if branch.node_id in obligation.children
            )
            branch = parent
        checks = sorted(set(node.verification_conditions).union(
            *(obligation.checks for obligation in node.obligations)
        ))
        visible = _json({
            "target": {"task_id": task_id, "node_id": node_id, "revision": graph.revision,
                       "node_version": version, "contract_ref": digest(asdict(node))},
            "goal": {"contract": node.contract, "inputs": _port_map(node.inputs),
                     "outputs": _port_map(node.outputs), "checks": checks,
                     "obligations": [
                         {"id": item.obligation_id, "requirement": item.requirement,
                          "checks": item.checks, "mode": item.mode}
                         for item in node.obligations
                     ]},
            "ancestor_obligations": obligations,
            "boundary": {**asdict(node.scope), "constraints": node.constraints},
            "dependencies": dependencies,
            "primitive_refs": sorted(primitive_refs),
            "feedback": feedback,
        })
        if self.recursive:
            try:
                selections = or_selection.node_selections(
                    db, self.store, run_id=self.run_id, graph=graph, node_id=node_id,
                )
            except or_selection.SelectionRejected:
                raise
            except (ValueError, OSError) as error:
                raise L2Rejected("stored OR selection credential is stale or mismatched") from error
            visible["local_results"] = self._local_results(graph, node, selections=selections)
            if initial_facts is not None:
                if not isinstance(initial_facts, dict) or not initial_facts:
                    _reject("initial_facts must be a nonempty mapping")
                allowed_entries = self._authorized_fact_entries(db, task_id, node)
                checked_facts = {}
                for key, item in sorted(initial_facts.items()):
                    _string(key)
                    checked_facts[key] = self._validate_initial_fact(
                        graph, node, key, item, allowed_entries,
                    )
                if checked_facts:
                    visible["initial_facts"] = checked_facts
        released = set(dependencies.values())
        for results in visible.get("local_results", {}).values():
            released.update(ref for result in results for ref in result.values())
        _guard_fields(visible)
        hidden = _outside_text(graph, node, released)
        for field in ("goal", "boundary", "primitive_refs", "feedback"):
            _local_text(visible[field], hidden, self.hidden_match_min_length)
        _local_text(visible["ancestor_obligations"],
                    _outside_text(graph, node, released, allowed_contracts=ancestor_ids),
                    self.hidden_match_min_length)
        return visible, {
            "previous_work_item_id": prev["work_item_id"] if prev else None,
            "change_kind": change_kind, "change_ref": change_ref,
            **({"feedback_ref": feedback_ref} if self.recursive else {}),
        }

    def _authorized_fact_entries(self, db, task_id, node):
        """Return currently authorized L2 source entries under the durable route."""
        has_route = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recursive_tasks'"
        ).fetchone()
        if has_route is None:
            _reject("initial fact authorization is unavailable")
        row = db.execute(
            "SELECT route_ref FROM recursive_tasks WHERE run_id=? AND task_id=?",
            (self.run_id, task_id),
        ).fetchone()
        if row is None or not row[0]:
            _reject("initial fact authorization is unavailable")
        try:
            route = self.store.read(row[0])
            inheritance = self.store.read(route["source_inheritance_ref"])
            sources = inheritance["sources"][1:]
        except (KeyError, OSError, TypeError, ValueError):
            _reject("initial fact authorization is unavailable")
        if not isinstance(sources, list):
            _reject("initial fact authorization is unavailable")
        allowed = {}
        for source in sources:
            if (not isinstance(source, dict)
                    or "L2" not in source.get("roles", ())
                    or source.get("resource") not in node.scope.reads):
                continue
            snapshot = source.get("source_snapshot_ref")
            if (not isinstance(snapshot, str) or not snapshot.strip()
                    or not _source_entry_current(
                        source, task_id=task_id, read=self.store.read,
                    )):
                continue
            allowed[snapshot] = source
        return allowed

    def _authorized_fact_sources(self, db, task_id, node):
        """Return snapshots this node's L2 role may read under the durable route."""
        return set(self._authorized_fact_entries(db, task_id, node))

    def _validate_initial_fact(self, graph, node, key, item, allowed_entries):
        if not isinstance(item, dict) or set(item) != {
            "fact_value", "source_refs", "binding_ref"
        }:
            _reject("initial fact has an invalid shape")
        refs = _refs(item["source_refs"])
        if not refs:
            _reject("initial fact requires source references")
        binding_ref = _string(item["binding_ref"])
        try:
            binding = self.store.read(binding_ref)
        except (OSError, ValueError):
            _reject("initial fact version binding is unavailable")
        expected = {
            "task_id": graph.task_id, "node_id": node.node_id,
            "graph_revision": graph.revision,
            "node_version": graph.node_version(node.node_id), "fact_key": key,
            "fact_value_digest": digest(item["fact_value"]),
            "source_refs": list(refs),
        }
        if not isinstance(binding, dict) or any(
            binding.get(field) != value for field, value in expected.items()
        ):
            _reject("initial fact version binding is stale or mismatched")
        if any(ref not in allowed_entries for ref in refs):
            _reject("initial fact source is not authorized for this node")
        if "source_bindings" in binding:
            expected_bindings = sorted(
                (initial_fact_source_binding(allowed_entries[ref]) for ref in refs),
                key=lambda entry: (entry["source_ref"], entry["source_snapshot_ref"]),
            )
            if canonical(binding["source_bindings"]) != canonical(expected_bindings):
                _reject("initial fact version binding is stale or mismatched")
        observed_values = set()
        observed_refs = set()
        for ref in sorted(allowed_entries):
            try:
                content = self.store.read(ref)
            except (OSError, ValueError):
                continue
            facts = content.get("facts") if isinstance(content, dict) else None
            if not isinstance(facts, dict) or key not in facts:
                continue
            observed_values.add(canonical(facts[key]))
            observed_refs.add(ref)
        value_digest = canonical(item["fact_value"])
        if not observed_values:
            _reject("initial fact is absent from authorized sources")
        if observed_values != {value_digest}:
            _reject("initial fact conflicts with authorized sources")
        if not set(refs) <= observed_refs:
            _reject("initial fact source does not provide the projected value")
        return item

    def _current_initial_facts(self, db, graph, node, visible):
        """Revalidate projection facts against current sources and permissions."""
        initial = visible.get("initial_facts")
        if not isinstance(initial, dict):
            return {}, {}
        try:
            allowed_entries = self._authorized_fact_entries(db, graph.task_id, node)
        except L2Rejected as error:
            return {}, {key: str(error) for key in initial}
        current, invalid = {}, {}
        for key, item in sorted(initial.items()):
            try:
                current[key] = self._validate_initial_fact(
                    graph, node, key, item, allowed_entries,
                )
            except L2Rejected as error:
                invalid[key] = str(error)
        return current, invalid

    def _local_results(self, graph, node, selections=None):
        results = {}
        for duty in node.obligations:
            if not duty.children:
                continue
            if duty.mode == "OR":
                selected = self._selection_value(
                    selections, node.node_id, duty.obligation_id,
                )
                if selected is not None:
                    children = graph.contributing_children(
                        node.node_id, duty, selections,
                    )
                else:
                    candidates = or_selection.legal_candidates(
                        graph, duty, read=self.store.read,
                    )
                    if not candidates:
                        children = ()
                    elif len(candidates) == 1:
                        children = (candidates[0]["node_id"],)
                    else:
                        raise or_selection.SelectionUncovered(
                            "OR selection strategy uncovered: multiple verified "
                            "alternatives require a current selection credential"
                        )
            else:
                children = duty.children
            results[duty.obligation_id] = [dict(graph.evidence_for(child).outputs)
                                          for child in children if graph.evidence_for(child) is not None]
        return results

    def project(self, task_id, node_id, *, primitive_refs=(), change_kind=None,
                feedback_ref=None, initial_facts=None, **extra_fields):
        """Persist and return the exact teacher-visible input plus its replay reference."""
        try:
            task_id, node_id = _json([_string(task_id), _string(node_id)])
        except L2Rejected as error:
            self._ingress_rejection(entrypoint="L2.project", stage="envelope",
                                    reason_code="invalid_identity", error=error)
            raise
        self._prepare_context_or_selections(task_id, node_id)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if extra_fields:
                    _reject("unexpected projection fields")
                visible, cause = self._projection(
                    db, task_id, node_id, _refs(primitive_refs),
                    None if change_kind is None else _string(change_kind),
                    None if feedback_ref is None else _string(feedback_ref),
                    initial_facts=initial_facts,
                )
                ref = self._put(db, "projection", {"input": visible, **cause})
            except L2Rejected as error:
                error.event_id = self._event(db, task_id, node_id, "PROJECTION_REJECTED", str(error))
                db.commit()
                raise
            self._event(db, task_id, node_id, "PROJECTED", "local input persisted", ref)
            return {"projection_ref": ref, "input": visible}

    def _validate_local_output(self, graph, node, visible, output):
        released = set(visible["dependencies"].values())
        for results in visible.get("local_results", {}).values():
            released.update(ref for result in results for ref in result.values())
        hidden = _outside_text(graph, node, released)
        kind = _validate_output(
            output, visible, hidden, recursive=self.recursive,
            min_length=self.hidden_match_min_length,
        )
        if self.recursive and kind is OutputKind.INTERMEDIATE_BEHAVIOR:
            self._validate_frozen_behavior(node, output, visible)
        return kind, hidden

    def _run_local_checks(self, visible, output, hidden):
        checks = _checked_results(
            self.checker(_json(visible), _json(output)), visible, hidden,
            self.hidden_match_min_length,
        )
        self._verify_checked_evidence(checks)
        return checks

    def check_alternative(self, graph, node, visible, output):
        """Check a candidate in the current projection without publishing it."""
        _, hidden = self._validate_local_output(graph, node, visible, output)
        return self._run_local_checks(visible, output, hidden)

    def _validate_frozen_behavior(self, node, output, visible):
        """Reject an unverified recursive behavior dict at the L2 admission gate."""
        behavior = output["payload"]["behavior"]
        if not isinstance(behavior, dict):
            _reject("behavior requires a structured BIR/BCS bundle")
        try:
            report = validate_behavior(
                behavior, allowed_writes=node.scope.writes, semantic_kernel=True,
            )
        except (ValueError, KeyError, TypeError) as error:
            raise L2Rejected("frozen validator rejected the local behavior") from error
        bindings = [
            binding
            for function in report.get("effective_view", {}).values()
            for binding in function.get("primitive_bindings", {}).values()
            if "primitive" in binding
        ]
        used = {binding["primitive"] for binding in bindings}
        allowed = set(visible["primitive_refs"])
        if not used <= allowed:
            _reject("behavior Primitive bindings must match authorized candidates")
        if "primitive_refs" in output and used != set(output["primitive_refs"]):
            _reject("behavior Primitive bindings must match selected candidates")
        if any(type(binding.get("provider_revision")) is not int
               or binding["provider_revision"] < 1 for binding in bindings):
            _reject("behavior Primitive lacks a verified provider revision")
        if (report.get("gates", {}).get("enter_behavior") != "PASS"
                or not report.get("effective_view")):
            _reject("frozen validator did not establish local behavior semantics")

    def _verify_checked_evidence(self, checks):
        """Recursive evidence references must resolve to readable Store artifacts."""
        if not self.recursive:
            return
        for item in checks.values():
            if item["verdict"] in ("PASS", "FAIL"):
                try:
                    self.store.read(item["evidence_ref"])
                except (ValueError, OSError) as error:
                    raise L2Rejected("independent check evidence is unavailable") from error

    def _atomicity_credential(self, graph, node, ref):
        if ref is None:
            return None
        try:
            credential = self.store.read(_string(ref))
        except (OSError, ValueError):
            _reject("atomicity credential is unavailable")
        require_assessment = not node.atomicity.is_atomic
        errors = atomicity_credential_errors(
            credential, run_id=self.run_id, task_id=graph.task_id, node=node,
            node_version=graph.node_version(node.node_id), graph_revision=graph.revision,
            require_assessment=require_assessment,
        )
        if errors:
            _reject("atomicity credential is stale or mismatched")
        if require_assessment:
            try:
                validate_atomicity_assessment(
                    self.store.read, credential, run_id=self.run_id,
                    task_id=graph.task_id, node_id=node.node_id,
                    node_version=graph.node_version(node.node_id),
                    graph_revision=graph.revision,
                )
            except ValueError:
                _reject("atomicity credential is stale or mismatched")
        return credential

    def _admit(self, db, task_id, node_id, args, fingerprint):
        key = (self.run_id, args["invocation_id"])
        existing = db.execute(
            "SELECT fingerprint,receipt FROM l2_reason_submissions "
            "WHERE run_id=? AND invocation_id=?", key,
        ).fetchone()
        if existing:
            if existing[0] != fingerprint:
                _reject("invocation already recorded with different payload")
            return json.loads(existing[1]), None
        if self.rounds._get_round_by_invocation(db, args["invocation_id"]) is not None:
            _reject("invocation already belongs to another Work Item")

        projection_ref = args["projection_ref"]
        projection = self._read(db, projection_ref, "projection")
        visible = projection["input"]
        target = visible["target"]
        if (target["task_id"], target["node_id"]) != (task_id, node_id):
            _reject("projection belongs to a different task or node")
        graph, node, _, dependencies = self._context(db, task_id, node_id)
        atomicity_credential = self._atomicity_credential(
            graph, node, args.get("atomicity_credential_ref"),
        )
        selection_error = None
        try:
            selections = or_selection.node_selections(
                db, self.store, run_id=self.run_id, graph=graph, node_id=node_id,
            )
        except or_selection.SelectionRejected:
            raise
        except (ValueError, OSError) as error:
            selections = {}
            selection_error = error
        prev = self.rounds._last_round(db, task_id, node_id)
        if (target["revision"] != graph.revision
                or target["node_version"] != graph.node_version(node_id)
                or visible["dependencies"] != dependencies
                or projection["previous_work_item_id"] != (prev["work_item_id"] if prev else None)):
            _reject("stale graph or preceding-round projection")
        self._validate_primitives(task_id, node_id, target["node_version"], visible["primitive_refs"])
        feedback = visible["feedback"]
        current_feedback, change_ref = self._feedback(
            db, graph, node, prev, projection["change_kind"],
            projection.get("feedback_ref", feedback["ref"] if feedback else None),
        )
        if (_json(current_feedback) != feedback or change_ref != projection["change_ref"]):
            _reject("stale L2 feedback projection")
        output = args["output"]
        if self.recursive:
            try:
                current_local = self._local_results(
                    graph, node, selections=selections,
                )
            except or_selection.SelectionUncovered as error:
                raise L2Rejected("stale local child results") from error
            if current_local != visible["local_results"]:
                _reject("stale local child results")
            if selection_error is not None:
                raise or_selection.SelectionRejected(
                    "stored OR selection credential is invalid"
                ) from selection_error
        kind, hidden = self._validate_local_output(graph, node, visible, output)
        if (kind is OutputKind.CHILD_PROPOSAL and graph.children_of(node_id)
                and "contract_change" not in output["payload"]):
            _reject("ordinary proposal cannot revise an already decomposed node")
        current_initial, invalid_initial = (
            self._current_initial_facts(db, graph, node, visible)
            if self.recursive else ({}, {})
        )
        gap_not_needed = None
        if kind is OutputKind.GAP:
            fact_key = l2_gap_requested_fact(output["payload"])
            projected = (visible.get("initial_facts")
                         if isinstance(visible.get("initial_facts"), dict) else {})
            item = current_initial.get(fact_key) if fact_key in projected else None
            if item is not None:
                gap_not_needed = {
                    "status": "GAP_NOT_NEEDED",
                    "reason": "same-key unique current authorized fact is already projected",
                    "fact_key": fact_key,
                    "fact_value_digest": digest(item["fact_value"]),
                    "source_refs": list(item["source_refs"]),
                    "binding_ref": item["binding_ref"],
                    "projection_ref": projection_ref,
                    "graph_revision": graph.revision,
                    "node_version": target["node_version"],
                    **_BOUNDARY,
                    "formal_export": False,
                }
            elif set(invalid_initial) - {fact_key}:
                _reject("initial fact is stale or no longer authorized")
        elif invalid_initial:
            _reject("initial fact is stale or no longer authorized")
        queue_work_id = (
            self._claimed_gap_work(db, graph, node_id)
            if kind is OutputKind.GAP and gap_not_needed is None else None
        )
        if kind is OutputKind.TYPED_HOLE and not self.recursive:
            _reject("typed holes require a recursive runtime")
        output_ref = _artifact_ref("output", output)
        if kind in (OutputKind.STOP, OutputKind.TYPED_HOLE):
            checks = {}
            check_execution = "NOT_RUN"
            reason_code = "stop_action" if kind is OutputKind.STOP else "typed_hole"
        else:
            checks = self._run_local_checks(visible, output, hidden)
            check_execution = "EXECUTED"
            reason_code = None
        validation = {
            "output_ref": output_ref, "checks": checks,
            "check_execution": check_execution,
        }
        if reason_code is not None:
            validation["reason_code"] = reason_code
        validator_ref = _artifact_ref("validator", validation)
        verdicts = {item["verdict"] for item in checks.values()}
        business_status = "FAIL" if "FAIL" in verdicts else "UNKNOWN"
        # Recursive closure requests with independent counterevidence are
        # completed reasoning rounds, with no published closure.
        close = args["close"] and not (self.recursive and business_status == "FAIL")
        if close:
            if not (node.atomicity.is_atomic or bool(graph.children_of(node_id))
                    or atomicity_credential is not None):
                _reject("CLOSE_NOT_ADMISSIBLE: closure requires an atomic node and a local result")
            if kind not in (OutputKind.BINDING, OutputKind.INTERMEDIATE_BEHAVIOR):
                _reject("CLOSE_NOT_ADMISSIBLE: closure requires a local result")
            if node.outputs and kind is not OutputKind.BINDING:
                _reject("CLOSE_NOT_ADMISSIBLE: closure requires all declared output bindings")
            if verdicts != {"PASS"}:
                _reject("CLOSE_NOT_ADMISSIBLE: closure requires independent PASS evidence")
            if not set(visible["goal"]["checks"]) <= set(checks):
                _reject("CLOSE_NOT_ADMISSIBLE: closure evidence does not satisfy the node's independent checks")
            evidence = NodeEvidence(
                task_id, node_id, graph.revision,
                tuple((port.name, output_ref) for port in node.outputs),
                tuple((check, item["evidence_ref"]) for check, item in checks.items()),
                choices=self._closure_choices(graph, node, selections),
            )
            try:
                # Validate against the RD-01 closure rules without publishing graph evidence.
                graph.with_evidence(evidence, atomicity_credential=atomicity_credential)
            except ValueError:
                _reject("CLOSE_NOT_ADMISSIBLE: closure evidence does not satisfy the node's independent checks")
            business_status = "PASS"

        round_item, error = self.rounds._submit_in_tx(
            db, task_id=task_id, node_id=node_id, role="L2",
            invocation_id=args["invocation_id"], candidate_id=args["candidate_id"],
            attempt=args["attempt"], tokens_used=args["tokens_used"],
            input_refs=(projection_ref,), output_refs=(output_ref,),
            validator_refs=(validator_ref,), feedback_ref=projection.get(
                "feedback_ref", feedback["ref"] if feedback else None),
            change_kind=projection["change_kind"], change_ref=projection["change_ref"],
            state_ref="l2:" + digest({
                "kind": kind.value, "business_status": business_status, "close": close,
                "dependencies": visible["dependencies"],
                "local_results": visible.get("local_results", {}),
            }),
        )
        if error is not None:
            return None, error
        self._put(db, "output", output)
        self._put(db, "validator", validation)
        request = None
        proposal = None
        if gap_not_needed is not None:
            gap_not_needed = {
                **gap_not_needed,
                "round_work_item_id": round_item["work_item_id"],
                "invocation_id": args["invocation_id"],
            }
            self._event(
                db, task_id, node_id, "GAP_NOT_NEEDED",
                "same-key current authorized fact already projected: "
                + gap_not_needed["fact_key"],
                ref=gap_not_needed["binding_ref"],
            )
        elif kind is OutputKind.GAP:
            round_work_id = round_item["work_item_id"]
            request = {
                "request_id": L2_GAP_PREFIX + digest([self.run_id, round_work_id]),
                "run_id": self.run_id,
                "task_id": task_id, "node_id": node_id, "work_item_id": queue_work_id,
                "round_work_item_id": round_work_id,
                "revision": graph.revision, "node_version": target["node_version"],
                "status": "PENDING", "output_ref": output_ref, **output["payload"], **_BOUNDARY,
            }
        if kind is OutputKind.CHILD_PROPOSAL:
            changes_contract = "contract_change" in output["payload"]
            proposal = {
                "parent_node_id": node_id,
                "status": "NEEDS_L1_CONFIRMATION" if changes_contract else "PROPOSED",
                "requires_l1_confirmation": changes_contract,
                "output_ref": output_ref,
            }
        receipt = _json({
            "round": round_item, "work_status": "DONE", "business_status": business_status,
            "node_closed": close, "request": request, "proposal": proposal,
            **({"gap_not_needed": gap_not_needed} if gap_not_needed is not None else {}),
            **_BOUNDARY,
        })
        db.execute(
            "INSERT INTO l2_reason_submissions VALUES(?,?,?,?,?,?,?,?)",
            (*key, task_id, node_id, target["node_version"], close,
             fingerprint, canonical(receipt)),
        )
        return receipt, None

    def _closure_choices(self, graph, node, selections):
        choices = []
        for duty in node.obligations:
            if duty.mode != "OR" or not duty.children:
                continue
            selected = self._selection_value(
                selections, node.node_id, duty.obligation_id,
            )
            if selected is not None:
                children = graph.contributing_children(
                    node.node_id, duty, selections,
                )
                choices.append((duty.obligation_id, children[0]))
                continue
            candidates = or_selection.legal_candidates(
                graph, duty, read=self.store.read,
            )
            if not candidates:
                # Zero legal alternatives leave this OR obligation unclosed;
                # NodeGraph.with_evidence will reject the incomplete choice set.
                continue
            if len(candidates) == 1:
                choices.append((duty.obligation_id, candidates[0]["node_id"]))
                continue
            raise or_selection.SelectionUncovered(
                "OR selection strategy uncovered: multiple verified alternatives "
                "require a current selection credential"
            )
        return tuple(choices)

    def closure_choices(self, graph, node, selections=None):
        if selections is None:
            selections = self._prepare_or_selections(graph, node)
            with closing(self.store.connect()) as db:
                try:
                    stored = or_selection.node_selections(
                        db, self.store, run_id=self.run_id, graph=graph,
                        node_id=node.node_id,
                    ).get(node.node_id, {})
                except or_selection.SelectionRejected:
                    raise
                except (ValueError, OSError) as error:
                    raise or_selection.SelectionRejected(
                        "stored OR selection credential is invalid"
                    ) from error
        else:
            with closing(self.store.connect()) as db:
                try:
                    stored = or_selection.node_selections(
                        db, self.store, run_id=self.run_id, graph=graph,
                        node_id=node.node_id,
                    ).get(node.node_id, {})
                except or_selection.SelectionRejected:
                    raise
                except (ValueError, OSError):
                    stored = {}
        choices = []
        for duty in node.obligations:
            if duty.mode != "OR" or not duty.children:
                continue
            selected = self._selection_value(
                selections, node.node_id, duty.obligation_id,
            )
            candidates = or_selection.legal_candidates(
                graph, duty, read=self.store.read,
            )
            if selected is None:
                if not candidates:
                    continue
                if len(candidates) == 1 and not stored:
                    choices.append((duty.obligation_id, candidates[0]["node_id"]))
                    continue
                if len(candidates) == 1 and stored.get(duty.obligation_id) == candidates[0]["node_id"]:
                    choices.append((duty.obligation_id, candidates[0]["node_id"]))
                    continue
                if len(candidates) > 1:
                    raise or_selection.SelectionUncovered(
                        "OR selection strategy uncovered: multiple verified alternatives "
                        "require a current selection credential"
                    )
                continue
            if len(candidates) > 1 and stored.get(duty.obligation_id) != selected:
                raise or_selection.SelectionRejected(
                    "OR selection requires a current selection credential"
                )
            children = graph.contributing_children(node.node_id, duty, selections)
            choices.append((duty.obligation_id, children[0]))
        return tuple(choices)

    def submit(self, task_id, node_id, *, projection_ref, invocation_id, candidate_id,
               output, close=False, attempt=None, tokens_used=0,
               atomicity_credential_ref=None):
        """Check and atomically admit one synthetic result as an independent L2 round."""
        try:
            task_id, node_id = _json([_string(task_id), _string(node_id)])
        except L2Rejected as error:
            self._ingress_rejection(entrypoint="L2.submit", stage="envelope",
                                    reason_code="invalid_identity", error=error)
            raise
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if type(close) is not bool:
                    _reject("close must be a boolean")
                if attempt is not None and (type(attempt) is not int or attempt < 1):
                    _reject("attempt must be a positive integer")
                if type(tokens_used) is not int or tokens_used < 0:
                    _reject("tokens_used must be a nonnegative integer")
                args = _json({
                    "projection_ref": _string(projection_ref),
                    "invocation_id": _string(invocation_id), "candidate_id": _string(candidate_id),
                    "output": output, "close": close, "attempt": attempt, "tokens_used": tokens_used,
                    **({"atomicity_credential_ref": _string(atomicity_credential_ref)}
                       if atomicity_credential_ref is not None else {}),
                })
                receipt, error = self._admit(db, task_id, node_id, args, digest([task_id, node_id, args]))
            except L2Rejected as rejected:
                error = rejected
            if error is not None:
                event_id = self._event(db, task_id, node_id, "SUBMISSION_REJECTED", str(error))
                if isinstance(error, L2Rejected):
                    error.event_id = event_id
                db.commit()
                raise error
            return receipt

    def get_by_invocation(self, invocation_id):
        """Read an admitted work receipt after reopening the Store."""
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT receipt FROM l2_reason_submissions WHERE run_id=? AND invocation_id=?",
                (self.run_id, _string(invocation_id)),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def requests(self, task_id, node_id=None):
        """Return durable upward requests for a downstream recovery adapter."""
        query = "SELECT receipt FROM l2_reason_submissions WHERE run_id=? AND task_id=?"
        args = (self.run_id, _string(task_id))
        if node_id is not None:
            query += " AND node_id=?"
            args += (_string(node_id),)
        with closing(self.store.connect()) as db:
            rows = db.execute(query + " ORDER BY rowid", args).fetchall()
        return [request for (row,) in rows if (request := json.loads(row)["request"]) is not None]

    def events(self, task_id, node_id):
        with closing(self.store.connect()) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT * FROM l2_reason_events WHERE run_id=? AND task_id=? AND node_id=? "
                "ORDER BY event_id", (self.run_id, _string(task_id), _string(node_id)),
            ).fetchall()
        return [{**dict(row), **_BOUNDARY} for row in rows]
