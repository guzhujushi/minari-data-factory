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

from .common.schema import canonical, digest
from .common.storage import safe
from .l0_recovery import L2_GAP_PREFIX, resolved_l2_gap
from .l3_composition import L3FlowbackRejected, read_l2_failure
from .node_graph import NodeEvidence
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


def _local_text(value, hidden):
    if isinstance(value, str):
        if any(item == value or (len(item) >= 8 and item in value) for item in hidden):
            _reject("cross-node contract or evidence content")
    elif isinstance(value, dict):
        for child in value.values():
            _local_text(child, hidden)
    elif isinstance(value, list):
        for child in value:
            _local_text(child, hidden)


def _port_map(ports):
    return {port.name: port.kind for port in ports}


def _artifact_ref(kind, payload):
    return "l2:" + digest([kind, payload])


def _validate_scope(scope, boundary):
    _fields(scope, ("reads", "writes"))
    for access in ("reads", "writes"):
        if not set(_refs(scope[access])) <= set(boundary[access]):
            _reject("output exceeds the local read/write scope")


def _validate_output(output, visible, hidden, *, recursive=False):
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
    _local_text(payload, hidden)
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
        _fields(payload, ("goal", "scope", "checks"), ("contract_change", "parts"))
        _string(payload["goal"])
        if not _refs(payload["checks"]):
            _reject("child proposal needs independent verification conditions")
        _validate_scope(payload["scope"], visible["boundary"])
        if "contract_change" in payload:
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


def _checked_results(checks, visible, hidden):
    checks = _json(checks)
    _guard_fields(checks)
    _local_text(checks, hidden)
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

    def __init__(self, rounds: NodeRounds, *, checker, primitive_allowlist=None, recursive=False):
        if not callable(checker):
            raise ValueError("an independent local checker is required")
        self.rounds = rounds
        self.store = rounds.store
        self.run_id = rounds.run_id
        self.checker = checker
        self.recursive = recursive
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
            return {"ref": ref, "reason": "local child results are ready"}, ref
        feedback = self._read(db, ref, "validator")
        if feedback["output_ref"] not in prev["output_refs"]:
            _reject("feedback is not bound to the preceding round output")
        verdicts = {item["verdict"] for item in feedback["checks"].values()}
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
            visible["checks"] = {key: {field: value[field] for field in ("verdict", "evidence_ref")}
                                 for key, value in feedback["checks"].items()}
        if self.recursive:
            prior = self._read(db, feedback["output_ref"], "output")
            if prior["kind"] == "local_plan":
                visible["prior_plan"] = prior["payload"]["steps"]
        if request is not None and kind not in ("gap", "decomposition_change"):
            if self.recursive and request["revision"] < graph.revision and kind == "feedback":
                visible["gap_expired"] = "The prior request version expired. Reassess the local missing fact."
                return visible, ref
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
        _reject("L2 gap requires a current CLAIMED queue work item")

    def _projection(self, db, task_id, node_id, primitive_refs, change_kind, feedback_ref):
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
                     "outputs": _port_map(node.outputs), "checks": checks or ["l2_structure"],
                     "obligations": [
                         {"id": item.obligation_id, "requirement": item.requirement,
                          "checks": item.checks} for item in node.obligations
                     ]},
            "ancestor_obligations": obligations,
            "boundary": {**asdict(node.scope), "constraints": node.constraints},
            "dependencies": dependencies,
            "primitive_refs": sorted(primitive_refs),
            "feedback": feedback,
        })
        if self.recursive:
            visible["local_results"] = {
                obligation.obligation_id: [dict(graph.evidence_for(child).outputs)
                                           for child in obligation.children
                                           if graph.evidence_for(child) is not None]
                for obligation in node.obligations if obligation.children
            }
        released = set(dependencies.values())
        for results in visible.get("local_results", {}).values():
            released.update(ref for result in results for ref in result.values())
        _guard_fields(visible)
        hidden = _outside_text(graph, node, released)
        for field in ("goal", "boundary", "primitive_refs", "feedback"):
            _local_text(visible[field], hidden)
        _local_text(visible["ancestor_obligations"],
                    _outside_text(graph, node, released, allowed_contracts=ancestor_ids))
        return visible, {
            "previous_work_item_id": prev["work_item_id"] if prev else None,
            "change_kind": change_kind, "change_ref": change_ref,
            **({"feedback_ref": feedback_ref} if self.recursive else {}),
        }

    def project(self, task_id, node_id, *, primitive_refs=(), change_kind=None,
                feedback_ref=None, **extra_fields):
        """Persist and return the exact teacher-visible input plus its replay reference."""
        task_id, node_id = _json([_string(task_id), _string(node_id)])
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if extra_fields:
                    _reject("unexpected projection fields")
                visible, cause = self._projection(
                    db, task_id, node_id, _refs(primitive_refs),
                    None if change_kind is None else _string(change_kind),
                    None if feedback_ref is None else _string(feedback_ref),
                )
                ref = self._put(db, "projection", {"input": visible, **cause})
            except L2Rejected as error:
                error.event_id = self._event(db, task_id, node_id, "PROJECTION_REJECTED", str(error))
                db.commit()
                raise
            self._event(db, task_id, node_id, "PROJECTED", "local input persisted", ref)
            return {"projection_ref": ref, "input": visible}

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
            for duty in node.obligations:
                current = [dict(graph.evidence_for(child).outputs) for child in duty.children
                           if graph.evidence_for(child) is not None]
                if duty.children and current != visible["local_results"][duty.obligation_id]:
                    _reject("stale local child results")
        released = set(dependencies.values())
        for results in visible.get("local_results", {}).values():
            released.update(ref for result in results for ref in result.values())
        hidden = _outside_text(graph, node, released)
        kind = _validate_output(output, visible, hidden, recursive=self.recursive)
        queue_work_id = self._claimed_gap_work(db, graph, node_id) if kind is OutputKind.GAP else None
        if kind is OutputKind.TYPED_HOLE:
            if not self.recursive:
                _reject("typed holes require a recursive runtime")
            checks = {}
        else:
            checks = _checked_results(self.checker(_json(visible), _json(output)), visible, hidden)
        output_ref = _artifact_ref("output", output)
        validation = {"output_ref": output_ref, "checks": checks}
        validator_ref = _artifact_ref("validator", validation)
        verdicts = {item["verdict"] for item in checks.values()}
        business_status = "FAIL" if "FAIL" in verdicts else "UNKNOWN"
        close = args["close"]
        if self.recursive and close:
            close = verdicts == {"PASS"} and (
                node.atomicity.is_atomic or bool(graph.children_of(node_id))
            )
        if close:
            if (not node.atomicity.is_atomic and not self.recursive) or kind not in (
                OutputKind.BINDING, OutputKind.INTERMEDIATE_BEHAVIOR,
            ):
                _reject("closure requires an atomic node and a local result")
            if node.outputs and kind is not OutputKind.BINDING:
                _reject("closure requires all declared output bindings")
            if verdicts != {"PASS"}:
                _reject("closure requires independent PASS evidence")
            evidence = NodeEvidence(
                task_id, node_id, graph.revision,
                tuple((port.name, output_ref) for port in node.outputs),
                tuple((check, item["evidence_ref"]) for check, item in checks.items()),
                choices=self.closure_choices(graph, node) if self.recursive else (),
            )
            try:
                # Validate against the RD-01 closure rules without publishing graph evidence.
                graph.with_evidence(evidence)
            except ValueError:
                _reject("closure evidence does not satisfy the node's independent checks")
            business_status = "PASS"

        round_item, error = self.rounds._submit_in_tx(
            db, task_id=task_id, node_id=node_id, role="L2",
            invocation_id=args["invocation_id"], candidate_id=args["candidate_id"],
            attempt=args["attempt"], tokens_used=args["tokens_used"],
            input_refs=(projection_ref,), output_refs=(output_ref,),
            validator_refs=(validator_ref,), feedback_ref=projection.get(
                "feedback_ref", feedback["ref"] if feedback else None),
            change_kind=projection["change_kind"], change_ref=projection["change_ref"],
            state_ref=f"l2:{kind.value}:{business_status}:{close}",
        )
        if error is not None:
            return None, error
        self._put(db, "output", output)
        self._put(db, "validator", validation)
        request = None
        proposal = None
        if kind is OutputKind.GAP:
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
            "node_closed": close, "request": request, "proposal": proposal, **_BOUNDARY,
        })
        db.execute(
            "INSERT INTO l2_reason_submissions VALUES(?,?,?,?,?,?,?,?)",
            (*key, task_id, node_id, target["node_version"], close,
             fingerprint, canonical(receipt)),
        )
        return receipt, None

    @staticmethod
    def closure_choices(graph, node):
        return tuple((duty.obligation_id, next(child for child in duty.children
                                              if graph.evidence_for(child) is not None))
                     for duty in node.obligations if duty.mode == "OR")

    def submit(self, task_id, node_id, *, projection_ref, invocation_id, candidate_id,
               output, close=False, attempt=None, tokens_used=0):
        """Check and atomically admit one synthetic result as an independent L2 round."""
        task_id, node_id = _json([_string(task_id), _string(node_id)])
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
