"""Validate structured, offline L1 proposals against a versioned node graph."""

from contextlib import closing
from dataclasses import asdict, replace
import json
import os
import unicodedata
import uuid

from .common.schema import canonical, digest
from .common.storage import safe
from .node_graph import Atomicity, Dependency, Node, Obligation, Port, Scope
from .node_rounds import NodeRounds, RoundBudgetExceeded


class DecompositionRejected(ValueError):
    """A proposal was rejected and its reason was recorded."""


class DecompositionConflict(ValueError):
    """An invocation ID was reused with a different request."""


SCHEMA_VERSION = "minari.l1/1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS l1_decomp_events (
    run_id TEXT NOT NULL, invocation_id TEXT NOT NULL, task_id TEXT NOT NULL,
    node_id TEXT NOT NULL, fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (run_id, invocation_id)
);
CREATE TABLE IF NOT EXISTS l1_decomp_feedback (
    run_id TEXT NOT NULL, ref TEXT NOT NULL, task_id TEXT NOT NULL,
    node_id TEXT NOT NULL, revision INTEGER NOT NULL, summary TEXT NOT NULL,
    PRIMARY KEY (run_id, ref)
);
CREATE TABLE IF NOT EXISTS l1_decomp_artifacts (
    run_id TEXT NOT NULL, ref TEXT NOT NULL, kind TEXT NOT NULL,
    binding TEXT NOT NULL,
    PRIMARY KEY (run_id, ref)
);
CREATE TABLE IF NOT EXISTS l1_decomp_rejections (
    run_id TEXT NOT NULL, invocation_id TEXT NOT NULL,
    retention_status TEXT NOT NULL, proposal_ref TEXT, proposal_digest TEXT,
    redaction_reason TEXT, proposal_summary TEXT,
    PRIMARY KEY (run_id, invocation_id)
);
CREATE TABLE IF NOT EXISTS l1_decomp_ingress_events (
    ingress_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL, entrypoint TEXT NOT NULL, stage TEXT NOT NULL,
    decision TEXT NOT NULL, reason_code TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS l1_local_admissions (
    run_id TEXT NOT NULL, invocation_id TEXT NOT NULL,
    task_id TEXT NOT NULL, node_id TEXT NOT NULL,
    base_revision INTEGER NOT NULL, output_revision INTEGER NOT NULL,
    proposal_digest TEXT NOT NULL, proposal_ref TEXT NOT NULL,
    graph_diff_ref TEXT NOT NULL,
    PRIMARY KEY (run_id, invocation_id)
);
CREATE TABLE IF NOT EXISTS l1_decomp_intents (
    intent_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL, task_id TEXT NOT NULL, node_id TEXT NOT NULL,
    node_version INTEGER NOT NULL, action TEXT NOT NULL,
    created_graph_revision INTEGER NOT NULL,
    admission_invocation_id TEXT NOT NULL,
    admission_ref TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('PENDING','CONSUMED','CANCELLED')),
    work_item_id TEXT, reason TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(run_id, task_id, node_id, node_version, action)
);
"""
CRITERIA = (
    "local_responsibility", "bounded_context", "separable_contract",
    "independently_verifiable",
)
CHILD_FIELDS = (
    "node_id", "goal", "scope", "constraints", "inputs", "outputs",
    "dependencies", "obligations", "acceptance", "atomicity",
)
EDGE_FIELDS = ("producer_id", "output_port", "input_port", "obligation_id",
               "acceptance_check", "purpose")


def _fields(value, names, label):
    if not isinstance(value, dict) or value.keys() != set(names):
        raise ValueError(f"{label} has missing or unsupported fields")
    return value


def _items(value, label):
    if not isinstance(value, list):
        raise ValueError(f"{label} must be an array")
    return value


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")
    return value


def _names(value, label):
    return tuple(_text(item, label) for item in _items(value, label))


def _ports(value):
    return tuple(Port(**_fields(item, ("name", "kind"), "port"))
                 for item in _items(value, "ports"))


def _local_obligation(value):
    _fields(value, ("obligation_id", "requirement", "checks"), "local obligation")
    return (value["obligation_id"], value["requirement"],
            _names(value["checks"], "obligation checks"))


def _acceptance(value, inputs):
    checks = {}
    for raw in _items(value, "acceptance"):
        _fields(raw, ("check_id", "method", "input_ports"), "acceptance check")
        check_id = _text(raw["check_id"], "acceptance check ID")
        _text(raw["method"], "acceptance method")
        ports = _names(raw["input_ports"], "acceptance input ports")
        if check_id in checks or not set(ports) <= inputs:
            raise ValueError("acceptance checks need unique IDs and declared input ports")
        checks[check_id] = set(ports)
    if not checks:
        raise ValueError("child must have an independent acceptance check")
    return checks


def _child(raw, parent, previous):
    _fields(raw, CHILD_FIELDS, "child")
    inputs = _ports(raw["inputs"])
    acceptance = _acceptance(raw["acceptance"], {port.name for port in inputs})
    outputs = _ports(raw["outputs"])
    if not outputs:
        raise ValueError("child must have an output port contract")
    scope = _fields(raw["scope"], ("reads", "writes"), "scope")
    criteria = _fields(raw["atomicity"], CRITERIA, "atomicity evidence")
    evidence = tuple(
        _text(criteria[name], name) if criteria[name] is not None else None
        for name in CRITERIA
    )
    rationale = "\n".join(f"{name}: {item or 'pending'}"
                          for name, item in zip(CRITERIA, evidence))
    edges = _items(raw["dependencies"], "dependencies")
    for edge in edges:
        _fields(edge, EDGE_FIELDS, "dependency")
        for name in EDGE_FIELDS:
            _text(edge[name], name)
        if edge["input_port"] not in acceptance.get(edge["acceptance_check"], ()):
            raise ValueError("dependency input must be exercised by its acceptance check")
    duties = tuple(_local_obligation(item)
                   for item in _items(raw["obligations"], "local obligations"))
    if not duties or any(not set(checks) <= set(acceptance) for _, _, checks in duties):
        raise ValueError("child obligations must have declared acceptance checks")
    # The wire carries local duties. Existing subtree assignments stay in the graph.
    if previous is not None:
        if duties != tuple((item.obligation_id, item.requirement, item.checks)
                           for item in previous.obligations):
            raise ValueError("a retained child must preserve its original obligations")
        obligations = previous.obligations
    else:
        obligations = tuple(Obligation(key, requirement, checks=checks)
                            for key, requirement, checks in duties)
    atomicity = Atomicity(*(item is not None for item in evidence), rationale)
    return Node(
        raw["node_id"], raw["goal"],
        Scope(_names(scope["reads"], "reads"), _names(scope["writes"], "writes")),
        tuple(acceptance), atomicity, parent_id=parent.node_id,
        constraints=_names(raw["constraints"], "constraints"),
        inputs=inputs, outputs=outputs,
        dependencies=tuple(Dependency(edge["producer_id"], edge["output_port"],
                                      edge["input_port"]) for edge in edges),
        obligations=obligations,
    )


def _assign(parent, entries, child_ids):
    originals = {item.obligation_id: item for item in parent.obligations}
    assignments = {}
    for entry in _items(entries, "assignments"):
        _fields(entry, ("obligation_id", "mode", "children"), "assignment")
        obligation_id = _text(entry["obligation_id"], "obligation ID")
        if obligation_id not in originals or obligation_id in assignments:
            raise ValueError("unknown or duplicate parent obligation")
        original = originals[obligation_id]
        if entry["mode"] != original.mode:
            raise ValueError("assignment must preserve parent AND/OR mode")
        children = _names(entry["children"], "responsible children")
        if not children or not set(children) <= child_ids:
            raise ValueError("parent obligation needs responsible children")
        assignments[obligation_id] = replace(
            original, children=children, allocation="assigned",
        )
    if not originals or assignments.keys() != originals.keys():
        raise ValueError("every original parent obligation needs an assignment")
    covered = {child for item in assignments.values() for child in item.children}
    if covered != child_ids:
        raise ValueError("every child must own a parent obligation")
    return tuple(assignments[key] for key in originals)


def _validate_interfaces(parent, children, assignments, proposals):
    parent_inputs = set(parent.inputs)
    owners = {child.node_id: set() for child in children}
    for assignment in assignments:
        for child_id in assignment.children:
            owners[child_id].add(assignment.obligation_id)
    goals = {
        _normalise_goal(parent.contract):
            [_node_signature(parent, {item.obligation_id for item in parent.obligations})]
    }
    for child, raw in zip(children, proposals):
        goal = _normalise_goal(child.contract)
        signature = _node_signature(child, owners[child.node_id])
        if signature in goals.get(goal, []):
            raise ValueError("each child must have a distinct local goal")
        goals.setdefault(goal, []).append(signature)
        bound = {edge.input_port for edge in child.dependencies}
        if any(port.name not in bound and port not in parent_inputs for port in child.inputs):
            raise ValueError("unbound child input must inherit a parent input contract")
        for edge in raw["dependencies"]:
            if edge["obligation_id"] not in owners[child.node_id]:
                raise ValueError("dependency must serve an owned obligation")


def _descendants(graph, node_id):
    descendants = set()
    pending = list(graph.children_of(node_id))
    while pending:
        current = pending.pop()
        descendants.add(current)
        pending.extend(graph.children_of(current))
    return descendants


def _normalise_goal(value):
    folded = unicodedata.normalize("NFC", unicodedata.normalize("NFC", value).casefold())
    return " ".join(folded.split())


def _node_signature(node, owners=()):
    """Effective structural responsibility, ignoring alias/display order."""
    return {
        "scope": {
            "reads": sorted(set(node.scope.reads)),
            "writes": sorted(set(node.scope.writes)),
        },
        "constraints": sorted(set(node.constraints)),
        "inputs": sorted((port.name, port.kind) for port in node.inputs),
        "outputs": sorted((port.name, port.kind) for port in node.outputs),
        "owners": sorted(set(owners)),
    }


def _graph_diff(before, after):
    before_nodes = {node.node_id: node for node in before.nodes}
    after_nodes = {node.node_id: node for node in after.nodes}
    common = set(before_nodes) & set(after_nodes)
    changed = sorted(node_id for node_id in common
                     if before_nodes[node_id] != after_nodes[node_id])

    def edges(graph):
        return {
            (node.node_id, edge.producer_id, edge.output_port, edge.input_port)
            for node in graph.nodes for edge in node.dependencies
        }

    def obligations(graph):
        return {
            (node.node_id, item.obligation_id, item.requirement, item.mode,
             tuple(item.children), tuple(item.checks), item.allocation)
            for node in graph.nodes for item in node.obligations
        }

    old_edges, new_edges = edges(before), edges(after)
    old_obligations, new_obligations = obligations(before), obligations(after)
    return {
        "before_revision": before.revision,
        "after_revision": after.revision,
        "nodes_added": sorted(set(after_nodes) - set(before_nodes)),
        "nodes_removed": sorted(set(before_nodes) - set(after_nodes)),
        "nodes_changed": changed,
        "changed_fields": {
            node_id: sorted(
                field for field in asdict(before_nodes[node_id])
                if getattr(before_nodes[node_id], field) != getattr(after_nodes[node_id], field)
            )
            for node_id in changed
        },
        "edges_added": [list(item) for item in sorted(new_edges - old_edges)],
        "edges_removed": [list(item) for item in sorted(old_edges - new_edges)],
        "obligations_changed": sorted(
            {item[0] for item in old_obligations ^ new_obligations}
        ),
        "affected_versions": sorted(
            node_id for node_id in common
            if after.node_version(node_id) != before.node_version(node_id)
        ),
        "stale_nodes": sorted(node.node_id for node in after.nodes
                              if after.status(node.node_id) == "STALE"),
    }


def _redacted_shape(value):
    if isinstance(value, dict):
        return {"kind": "object", "fields": sorted(str(key) for key in value)}
    if isinstance(value, list):
        return {"kind": "array", "length": len(value)}
    return {"kind": type(value).__name__}


class AtomicityWithdrawalPolicy:
    """Pre-approved automatic withdrawal bound to an independent REFUTED review.

    The approval is an explicit trusted artifact naming permission, run/task/node
    scope and an independent review reference. Each invocation still checks the
    current graph revision, node version, contract digest and feedback binding;
    history and unaffected node artifacts remain intact in the graph store.
    """

    def __init__(self, store, *, run_id, approval_ref):
        self.store = store
        self.run_id = run_id
        self.approval_ref = approval_ref
        approval = store.read(approval_ref)
        if (not isinstance(approval, dict) or approval.get("kind") != "atomicity_withdrawal_approval"
                or approval.get("permission") != "withdraw_atomicity"
                or approval.get("run_id") != run_id
                or approval.get("auto_withdraw") is not True):
            raise ValueError("invalid pre-approved atomicity withdrawal policy")

    def __call__(self, graph, node, credential, feedback_ref):
        approval = self.store.read(self.approval_ref)
        if approval.get("task_id") not in (None, graph.task_id):
            raise ValueError("atomicity withdrawal approval belongs to another task")
        if approval.get("node_id") not in (None, node.node_id):
            raise ValueError("atomicity withdrawal approval belongs to another node")
        max_revision = approval.get("max_graph_revision")
        if max_revision is not None and graph.revision > max_revision:
            raise ValueError("atomicity withdrawal approval expired")
        review = self.store.read(approval["independent_review_ref"])
        binding = {
            "run_id": self.run_id, "task_id": graph.task_id, "node_id": node.node_id,
            "graph_revision": graph.revision, "node_version": graph.node_version(node.node_id),
            "contract_digest": digest(asdict(node)), "feedback_ref": feedback_ref,
        }
        if (not isinstance(review, dict) or review.get("verdict") != "REFUTED"
                or review.get("kind") != "independent_atomicity_review"
                or any(review.get(key) != value for key, value in binding.items())
                or review.get("criterion") not in CRITERIA):
            raise ValueError("pre-approved withdrawal lacks a current independent REFUTED review")
        self.store.read(review["evidence_ref"])
        return self.store.artifact({
            "kind": "atomicity_withdrawal", "decision": "WITHDRAW", **binding,
            "credential_ref": credential, "independent_review_ref": approval["independent_review_ref"],
            "policy_ref": self.approval_ref, "policy_kind": "preapproved_auto_withdraw",
            "history_preserved": True, "training_eligible": False, "production_enabled": False,
        })


class L1Decomposer:
    """Accept proposals for roots or children already registered in NodeGraphStore.

    Root depth is zero. Limits apply to direct children, graph depth, and the
    current task's total nodes. The wire format is a JSON object with children
    and assignments arrays. Atomicity criteria are evidence strings or null.
    """

    training_eligible = False
    production_enabled = False
    atomicity_withdrawal = None

    def __init__(self, store, *, run_id, max_depth=4, max_children=8,
                 max_nodes=64, round_budget=None):
        for limit in (max_depth, max_children, max_nodes):
            if type(limit) is not int or limit < 1:
                raise ValueError("decomposition limits must be positive integers")
        self.store = store
        self.run_id = run_id
        self.max_depth = max_depth
        self.max_children = max_children
        self.max_nodes = max_nodes
        self.rounds = NodeRounds(store, run_id=run_id, budget=round_budget)
        self.graphs = self.rounds.graphs
        with closing(store.connect()) as db, db:
            db.executescript(SCHEMA)

    def _ingress_rejection(self, *, entrypoint, stage, reason_code):
        """Record an unbound envelope rejection without echoing caller values."""
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                "INSERT INTO l1_decomp_ingress_events"
                "(run_id,entrypoint,stage,decision,reason_code) VALUES(?,?,?,?,?)",
                (self.run_id, entrypoint, stage, "REJECTED", reason_code),
            )
        return cursor.lastrowid

    def ingress_events(self):
        with closing(self.store.connect()) as db:
            db.row_factory = None
            rows = db.execute(
                "SELECT ingress_id,entrypoint,stage,decision,reason_code,created_at "
                "FROM l1_decomp_ingress_events WHERE run_id=? ORDER BY ingress_id",
                (self.run_id,),
            ).fetchall()
        keys = ("ingress_id", "entrypoint", "stage", "decision", "reason_code", "created_at")
        return [dict(zip(keys, row)) for row in rows]

    @staticmethod
    def _artifact_envelope(*, kind, binding, payload):
        envelope = {
            "schema_version": SCHEMA_VERSION,
            "kind": kind,
            "binding": binding,
            "producer": {"role": "L1Decomposer", "version": "1"},
            "payload": payload,
            "training_eligible": False,
            "production_enabled": False,
        }
        safe(envelope)
        return digest(envelope), envelope

    def _persist_artifact(self, db, ref, envelope, *, kind, binding):
        """Write a Store-compatible immutable artifact and register its binding."""
        content = canonical(envelope)
        directory = self.store.root / "artifacts"
        directory.mkdir(exist_ok=True)
        path = directory / (ref + ".json")
        if path.exists():
            if path.read_text(encoding="utf-8") != content:
                raise ValueError("corrupt artifact")
        else:
            temp = directory / (ref + f".{os.getpid()}.{uuid.uuid4().hex}.tmp")
            try:
                with temp.open("w", encoding="utf-8") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                try:
                    os.link(temp, path)
                except FileExistsError:
                    if path.read_text(encoding="utf-8") != content:
                        raise ValueError("corrupt artifact")
            finally:
                temp.unlink(missing_ok=True)
        db.execute(
            "INSERT INTO l1_decomp_artifacts(run_id,ref,kind,binding) VALUES(?,?,?,?) "
            "ON CONFLICT(run_id,ref) DO NOTHING",
            (self.run_id, ref, kind, canonical(binding)),
        )
        return ref

    def _store_artifact(self, db, *, kind, binding, payload):
        ref, envelope = self._artifact_envelope(kind=kind, binding=binding, payload=payload)
        return self._persist_artifact(db, ref, envelope, kind=kind, binding=binding)

    def record_feedback(self, *, task_id, node_id, expected_revision, ref, summary):
        """Register an external question or validator observation for one revision."""
        if type(expected_revision) is not int or expected_revision < 1:
            self._ingress_rejection(entrypoint="L1.feedback", stage="envelope",
                                    reason_code="invalid_revision")
            raise ValueError("expected revision must be a positive integer")
        try:
            safe([_text(item, "feedback field") for item in (task_id, node_id, ref, summary)])
        except ValueError as error:
            self._ingress_rejection(entrypoint="L1.feedback", stage="envelope",
                                    reason_code="invalid_feedback_envelope")
            raise error
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = (task_id, node_id, expected_revision, summary)
            # A historical replay is resolved by identity before checking the
            # current graph revision; otherwise a retry after a revision would
            # be misclassified as stale instead of idempotent.
            existing = self._feedback(db, ref)
            if existing is not None:
                if existing != row:
                    raise ValueError("feedback reference already has a different binding")
                return
            graph = self.graphs._current(db, task_id, expected_revision)
            graph.node_version(node_id)
            db.execute("INSERT INTO l1_decomp_feedback VALUES (?, ?, ?, ?, ?, ?)",
                       (self.run_id, ref, *row))

    def _feedback(self, db, ref):
        return db.execute(
            "SELECT task_id, node_id, revision, summary FROM l1_decomp_feedback "
            "WHERE run_id=? AND ref=?", (self.run_id, ref),
        ).fetchone()

    def _plan(self, db, graph, parent, proposal):
        _fields(proposal, ("children", "assignments"), "proposal")
        raw_children = _items(proposal["children"], "children")
        if not raw_children:
            raise ValueError("decomposition must have children")
        if len(raw_children) > self.max_children:
            raise ValueError("maximum child count exceeded")
        previous = {node.node_id: node for node in graph.nodes}
        old_ids = set(graph.children_of(parent.node_id))
        children = []
        seen = set()
        for raw in raw_children:
            _fields(raw, CHILD_FIELDS, "child")
            node_id = _text(raw["node_id"], "child node ID")
            if node_id in seen or (node_id in previous and node_id not in old_ids):
                raise ValueError("duplicate child ID or ID belongs to another branch")
            if node_id not in previous and db.execute(
                "SELECT 1 FROM node_graph_revisions AS graph, "
                "json_each(graph.snapshot, '$.nodes') AS node "
                "WHERE run_id=? AND task_id=? AND json_extract(node.value, '$.node_id')=? "
                "LIMIT 1", (self.run_id, graph.task_id, node_id),
            ).fetchone():
                raise ValueError("retired node ID cannot be reused")
            seen.add(node_id)
            children.append(_child(raw, parent, previous.get(node_id)))
        assignments = _assign(parent, proposal["assignments"], seen)
        _validate_interfaces(parent, children, assignments, raw_children)
        if parent.atomicity.is_atomic:
            # A5 / L1-D03: an ordinary structural proposal cannot revoke a credential.
            raise ValueError("trusted atomic node requires authorized withdrawal before decomposition")
        replacements = {child.node_id: child for child in children}
        replacements[parent.node_id] = replace(parent, obligations=assignments)
        removed = set()
        invalidate = set()
        for node_id in old_ids:
            if node_id not in seen:
                removed.add(node_id)
                removed.update(_descendants(graph, node_id))
            elif previous[node_id] != replacements[node_id]:
                invalidate.update(_descendants(graph, node_id))
        nodes = [replacements.get(node.node_id, node) for node in graph.nodes
                 if node.node_id not in removed]
        nodes.extend(child for child in children if child.node_id not in previous)
        if len(nodes) > self.max_nodes:
            raise ValueError("maximum task node count exceeded")
        if dict(previous) == {node.node_id: node for node in nodes}:
            raise ValueError("decomposition has no graph changes")
        updated = graph.revise(nodes, invalidate=sorted(invalidate))
        pending = [(updated.root_id, 0)]
        while pending:
            node_id, depth = pending.pop()
            if depth > self.max_depth:
                raise ValueError("maximum decomposition depth exceeded")
            pending.extend((child_id, depth + 1) for child_id in updated.children_of(node_id))
        return updated, children

    def check_atomicity_withdrawal(self, graph, node, ref, feedback_ref):
        """Check a configured independent reviewer/policy decision at the current version."""
        if self.atomicity_withdrawal is None or not node.atomicity.is_atomic:
            raise ValueError("authorized atomicity withdrawal is unavailable")
        try:
            record = self.store.read(ref)
            binding = {
                "run_id": self.run_id, "task_id": graph.task_id, "node_id": node.node_id,
                "graph_revision": graph.revision, "node_version": graph.node_version(node.node_id),
                "contract_digest": digest(asdict(node)), "feedback_ref": feedback_ref,
            }
            if not isinstance(record, dict) or any(record.get(key) != value for key, value in {
                **binding, "kind": "atomicity_withdrawal", "decision": "WITHDRAW",
            }.items()):
                raise ValueError("atomicity withdrawal is stale or unauthorized")
            review = self.store.read(record["independent_review_ref"])
            policy = self.store.read(record["policy_ref"])
            credential = self.store.read(record["credential_ref"])
            if (not isinstance(review, dict) or review.get("verdict") != "REFUTED"
                    or any(review.get(key) != value for key, value in binding.items())
                    or review.get("criterion") not in CRITERIA
                    or not isinstance(policy, dict) or policy.get("permission") != "withdraw_atomicity"
                    or policy.get("run_id") != self.run_id
                    or not isinstance(credential, dict) or credential.get("kind") != "trusted_atomicity"
                    or any(credential.get(key) != binding[key] for key in (
                        "run_id", "task_id", "node_id", "graph_revision", "node_version",
                        "contract_digest",
                    ))):
                raise ValueError("atomicity withdrawal requires independent refutation and approval")
            self.store.read(review["evidence_ref"])
        except (KeyError, OSError, TypeError) as error:
            raise ValueError("atomicity withdrawal evidence is unavailable") from error

    def _apply(self, db, request):
        task_id, node_id = request["task_id"], request["node_id"]
        invocation_id = request["invocation_id"]
        if self.rounds._get_round_by_invocation(db, invocation_id) is not None:
            raise ValueError("invocation already belongs to another node round")
        graph = self.graphs._current(db, task_id, request["input_revision"])
        parent = next((node for node in graph.nodes if node.node_id == node_id), None)
        if parent is None:
            raise ValueError("target node is not in the graph")
        previous_round = self.rounds._last_round(db, task_id, node_id)
        feedback_ref = request["feedback_ref"]
        if feedback_ref is not None:
            feedback = self._feedback(db, feedback_ref)
            if feedback is None or feedback[:3] != (task_id, node_id, graph.revision):
                raise ValueError("feedback must bind to this task, node and input revision")
        elif graph.children_of(node_id) or parent.atomicity.is_atomic or previous_round:
            raise ValueError("revision requires recorded feedback")

        proposal = request["proposal"]
        if isinstance(proposal, dict) and "parent_goal" in proposal:
            if feedback_ref is None or previous_round is None or previous_round["role"] != "L2":
                raise ValueError("parent contract change requires current L2 feedback")
            check = db.execute(
                "SELECT payload FROM l2_reason_artifacts WHERE run_id=? AND ref=? AND kind='output'",
                (self.run_id, previous_round["output_refs"][0]),
            ).fetchone()
            if (feedback_ref not in previous_round["validator_refs"]
                    or previous_round["graph_revision"] != graph.revision
                    or check is None or not json.loads(check[0]).get("payload", {}).get("contract_change")):
                raise ValueError("parent contract change lacks an admitted current L2 revision intent")
            goal = _text(proposal["parent_goal"], "revised parent goal")
            if goal == parent.contract:
                raise ValueError("contract revision does not change the parent contract")
            withdrawal_ref = proposal.get("withdrawal_ref")
            if withdrawal_ref is not None:
                self.check_atomicity_withdrawal(graph, parent, withdrawal_ref, feedback_ref)
                parent = replace(parent, atomicity=Atomicity(
                    False, False, False, False, "Independent withdrawal " + withdrawal_ref,
                ))
            parent = replace(parent, contract=goal)
            proposal = {key: value for key, value in proposal.items()
                        if key not in ("parent_goal", "withdrawal_ref")}
        updated, children = self._plan(db, graph, parent, proposal)
        intents = [
            {"role": "L1", "node_id": child.node_id, "revision": updated.revision,
             "node_version": updated.node_version(child.node_id)}
            for child in children
            if not child.atomicity.is_atomic and not updated.children_of(child.node_id)
        ]
        work_item_id = "node-round:" + digest(
            [self.run_id, task_id, node_id, invocation_id]
        )
        input_binding = {
            "run_id": self.run_id, "task_id": task_id, "node_id": node_id,
            "graph_revision": graph.revision, "node_version": graph.node_version(node_id),
            "work_item_id": work_item_id, "invocation_id": invocation_id,
            "candidate_id": request["candidate_id"],
        }
        output_binding = {
            "run_id": self.run_id, "task_id": task_id, "node_id": node_id,
            "graph_revision": updated.revision,
            "node_version": updated.node_version(node_id),
            "work_item_id": work_item_id, "invocation_id": invocation_id,
            "candidate_id": request["candidate_id"],
        }
        input_ref, input_envelope = self._artifact_envelope(
            kind="l1_input", binding=input_binding,
            payload={"request": request, "feedback_ref": feedback_ref},
        )
        diff = _graph_diff(graph, updated)
        output_payload = {
            "status": "ACCEPTED", "input_revision": graph.revision,
            "output_revision": updated.revision, "graph_diff": diff,
            "decomposition_intents": intents,
        }
        output_ref, output_envelope = self._artifact_envelope(
            kind="l1_output", binding=output_binding, payload=output_payload,
        )
        validator_payload = {
            "method": "l1_structure_v1", "proposal_ref": input_ref,
            "output_ref": output_ref,
            "proposal_digest": digest(request["proposal"]),
            "input_revision": graph.revision, "output_revision": updated.revision,
            "structure_checks": {
                "schema": "valid", "assignments": "covered",
                "interfaces": "valid", "graph": "admitted",
            },
            "result": "ACCEPTED",
        }
        validator_ref, validator_envelope = self._artifact_envelope(
            kind="l1_validator", binding=output_binding, payload=validator_payload,
        )
        round_feedback_ref = (
            feedback_ref if previous_round
            and feedback_ref in previous_round["validator_refs"] else None
        )
        self.graphs._insert_revision(db, updated)
        work, error = self.rounds._submit_in_tx(
            db, task_id=task_id, node_id=node_id, role="L1", attempt=None,
            invocation_id=invocation_id, candidate_id=request["candidate_id"],
            input_refs=(input_ref,), output_refs=(output_ref,),
            validator_refs=(validator_ref,), feedback_ref=round_feedback_ref,
            change_kind="decomposition_change" if previous_round else None,
            change_ref=feedback_ref if previous_round else None,
            state_ref=output_ref, tokens_used=0,
        )
        if error is not None:
            raise error
        pending = db.execute(
            "SELECT intent_id,node_id,node_version FROM l1_decomp_intents "
            "WHERE run_id=? AND task_id=? AND status='PENDING'",
            (self.run_id, task_id),
        ).fetchall()
        current_nodes = {node.node_id: node for node in updated.nodes}
        for intent_id, intent_node_id, intent_version in pending:
            if (intent_node_id not in current_nodes
                    or updated.node_version(intent_node_id) != intent_version):
                db.execute(
                    "UPDATE l1_decomp_intents SET status='CANCELLED', reason=?, "
                    "updated_at=CURRENT_TIMESTAMP WHERE intent_id=?",
                    ("node version superseded by graph revision", intent_id),
                )
        for intent in intents:
            intent_id = "l1-intent:" + digest([
                self.run_id, task_id, intent["node_id"], intent["node_version"], "decompose",
            ])
            db.execute(
                "INSERT INTO l1_decomp_intents"
                "(intent_id,run_id,task_id,node_id,node_version,action,"
                "created_graph_revision,admission_invocation_id,admission_ref,status) "
                "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(intent_id) DO NOTHING",
                (intent_id, self.run_id, task_id, intent["node_id"],
                 intent["node_version"], "decompose", updated.revision,
                 invocation_id, output_ref, "PENDING"),
            )
        self._persist_artifact(db, input_ref, input_envelope,
                               kind="l1_input", binding=input_binding)
        self._persist_artifact(db, output_ref, output_envelope,
                               kind="l1_output", binding=output_binding)
        self._persist_artifact(db, validator_ref, validator_envelope,
                               kind="l1_validator", binding=output_binding)
        return {
            "status": "ACCEPTED", "output_revision": updated.revision,
            "work_item_id": work["work_item_id"], "artifact_ref": output_ref,
            "input_artifact_ref": input_ref,
            "validator_artifact_ref": validator_ref,
            "decomposition_intents": intents,
        }

    @staticmethod
    def _normalise_proposal_for_compare(value):
        children = []
        for child in value["children"]:
            copy = dict(child)
            copy.pop("atomicity", None)
            children.append(copy)
        children.sort(key=lambda item: canonical(item.get("node_id")))
        assignments = sorted(value["assignments"],
                             key=lambda item: canonical(item.get("obligation_id")))
        return {"children": children, "assignments": assignments}

    @staticmethod
    def _local_parts(graph, parent, payload):
        if "parts" in payload:
            return payload["parts"]
        return {"local": {
            "goal": payload["goal"],
            "scope": payload.get("scope", {}),
            "inherits": [port.name for port in parent.inputs],
            "outputs": {port.name: port.kind for port in parent.outputs},
            "duties": {
                duty.obligation_id: [{
                    "requirement": duty.requirement,
                    "checks": [{"method": check} for check in payload["checks"]],
                }]
                for duty in parent.obligations
            },
        }}

    def apply_local(self, *, task_id, node_id, expected_revision, invocation_id, proposal):
        """Admit a current L2 decomposition without creating a fictitious L1 round."""
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            graph = self.graphs._current(db, task_id, expected_revision)
            prev = self.rounds._last_round(db, task_id, node_id)
            if (prev is None or prev["role"] != "L2" or prev["invocation_id"] != invocation_id
                    or prev["graph_revision"] != expected_revision):
                raise ValueError("local decomposition requires the current L2 proposal round")
            row = db.execute(
                "SELECT receipt FROM l2_reason_submissions WHERE run_id=? AND invocation_id=?",
                (self.run_id, invocation_id),
            ).fetchone()
            intent = json.loads(row[0])["proposal"] if row else None
            if (not intent or intent["status"] != "PROPOSED"
                    or intent.get("parent_node_id") != node_id):
                raise ValueError("local graph change requires an admitted L2 proposal")
            parent = next(node for node in graph.nodes if node.node_id == node_id)
            if graph.children_of(node_id):
                raise ValueError("ordinary local proposal cannot revise an already decomposed node")
            if parent.atomicity.is_atomic:
                raise ValueError("trusted atomic node requires L1 confirmation before splitting")
            output_ref = intent.get("output_ref")
            artifact = db.execute(
                "SELECT kind,payload FROM l2_reason_artifacts WHERE run_id=? AND ref=?",
                (self.run_id, output_ref),
            ).fetchone()
            if artifact is None or artifact[0] != "output":
                raise ValueError("local graph change requires a readable L2 output artifact")
            output = json.loads(artifact[1])
            if output_ref != "l2:" + digest(["output", output]):
                raise ValueError("L2 output artifact digest mismatch")
            if output.get("kind") != "child_proposal":
                raise ValueError("local graph change requires an L2 child proposal")
            if "contract_change" in output.get("payload", {}):
                raise ValueError("contract change requires the L1 revision entry point")
            # First apply local structural validation so callers get the
            # precise graph error for malformed proposals; then bind the
            # supplied adapted proposal to the admitted L2 raw output.
            updated, _ = self._plan(db, graph, parent, proposal)
            from .role_schema import decomposition_proposal
            try:
                expected = decomposition_proposal(
                    graph, node_id, self._local_parts(graph, parent, output["payload"]),
                    atomicity_evidence=None,
                )
            except ValueError as error:
                raise ValueError(f"L2 proposal cannot be adapted: {error}") from error
            if (canonical(self._normalise_proposal_for_compare(proposal))
                    != canonical(self._normalise_proposal_for_compare(expected))):
                raise ValueError("proposal does not match the admitted L2 proposal")
            self.graphs._insert_revision(db, updated)
            diff = _graph_diff(graph, updated)
            binding = {
                "run_id": self.run_id, "task_id": task_id, "node_id": node_id,
                "graph_revision": updated.revision,
                "node_version": updated.node_version(node_id),
                "invocation_id": invocation_id,
            }
            proposal_ref = self._store_artifact(
                db, kind="l1_local_proposal", binding=binding,
                payload={"proposal": proposal, "l2_output_ref": output_ref},
            )
            graph_diff_ref = self._store_artifact(
                db, kind="l1_graph_diff", binding=binding, payload=diff,
            )
            db.execute(
                "INSERT INTO l1_local_admissions VALUES(?,?,?,?,?,?,?,?,?)",
                (self.run_id, invocation_id, task_id, node_id, graph.revision,
                 updated.revision, digest(proposal), proposal_ref, graph_diff_ref),
            )
        return updated

    def get_local_admission(self, invocation_id):
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT task_id,node_id,base_revision,output_revision,proposal_digest,"
                "proposal_ref,graph_diff_ref FROM l1_local_admissions "
                "WHERE run_id=? AND invocation_id=?",
                (self.run_id, invocation_id),
            ).fetchone()
        if row is None:
            return None
        keys = ("task_id", "node_id", "base_revision", "output_revision",
                "proposal_digest", "proposal_ref", "graph_diff_ref")
        return dict(zip(keys, row))

    def intents(self, task_id, node_id=None):
        query = (
            "SELECT intent_id,node_id,node_version,action,created_graph_revision,"
            "admission_invocation_id,admission_ref,status,work_item_id,reason "
            "FROM l1_decomp_intents WHERE run_id=? AND task_id=?"
        )
        args = (self.run_id, task_id)
        if node_id is not None:
            query += " AND node_id=?"
            args += (node_id,)
        with closing(self.store.connect()) as db:
            rows = db.execute(query + " ORDER BY intent_id", args).fetchall()
        keys = ("intent_id", "node_id", "node_version", "action",
                "created_graph_revision", "admission_invocation_id", "admission_ref",
                "status", "work_item_id", "reason")
        return [dict(zip(keys, row)) for row in rows]

    def consume_intent(self, intent_id, *, work_item_id):
        """Bind a pending intent to its unique work item in one transaction."""
        if not isinstance(intent_id, str) or not intent_id.strip():
            raise ValueError("intent_id must be a nonempty string")
        if not isinstance(work_item_id, str) or not work_item_id.strip():
            raise ValueError("work_item_id must be a nonempty string")
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT status FROM l1_decomp_intents WHERE run_id=? AND intent_id=?",
                (self.run_id, intent_id),
            ).fetchone()
            if row is None:
                raise KeyError(intent_id)
            if row[0] != "PENDING":
                raise ValueError("only a pending intent may be consumed")
            db.execute(
                "UPDATE l1_decomp_intents SET status='CONSUMED', work_item_id=?, "
                "reason=NULL, updated_at=CURRENT_TIMESTAMP WHERE intent_id=?",
                (work_item_id, intent_id),
            )
        return self.intents_for_id(intent_id)

    def cancel_intent(self, intent_id, *, reason):
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason must be a nonempty string")
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT status FROM l1_decomp_intents WHERE run_id=? AND intent_id=?",
                (self.run_id, intent_id),
            ).fetchone()
            if row is None:
                raise KeyError(intent_id)
            if row[0] != "PENDING":
                raise ValueError("only a pending intent may be cancelled")
            db.execute(
                "UPDATE l1_decomp_intents SET status='CANCELLED', reason=?, "
                "updated_at=CURRENT_TIMESTAMP WHERE intent_id=?",
                (reason, intent_id),
            )
        return self.intents_for_id(intent_id)

    def intents_for_id(self, intent_id):
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT intent_id,node_id,node_version,action,created_graph_revision,"
                "admission_invocation_id,admission_ref,status,work_item_id,reason "
                "FROM l1_decomp_intents WHERE run_id=? AND intent_id=?",
                (self.run_id, intent_id),
            ).fetchone()
        if row is None:
            return None
        keys = ("intent_id", "node_id", "node_version", "action",
                "created_graph_revision", "admission_invocation_id", "admission_ref",
                "status", "work_item_id", "reason")
        return dict(zip(keys, row))

    def submit(self, *, task_id, node_id, expected_revision, invocation_id,
               candidate_id, proposal, feedback_ref=None):
        """Accept or reject a JSON proposal. Replay returns the original outcome."""
        identity = {
            "task_id": task_id, "node_id": node_id, "invocation_id": invocation_id,
            "candidate_id": candidate_id,
        }
        try:
            for name, value in identity.items():
                _text(value, name)
            if type(expected_revision) is not int or expected_revision < 1:
                raise ValueError("expected revision must be a positive integer")
            if feedback_ref is not None:
                _text(feedback_ref, "feedback reference")
            safe([*identity.values(), feedback_ref])
        except ValueError as error:
            self._ingress_rejection(entrypoint="L1.submit", stage="envelope",
                                    reason_code="invalid_envelope")
            raise error
        request = {**identity, "input_revision": expected_revision,
                   "proposal": proposal, "feedback_ref": feedback_ref}
        serialized = canonical(request)
        fingerprint = digest(request)
        # Work from the same JSON snapshot that was fingerprinted and will be audited.
        request = json.loads(serialized)
        key = (self.run_id, invocation_id)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT fingerprint, payload FROM l1_decomp_events "
                "WHERE run_id=? AND invocation_id=?", key,
            ).fetchone()
            if existing is not None:
                if existing[0] != fingerprint:
                    raise DecompositionConflict("invocation already recorded with different request")
                result = json.loads(existing[1])
            else:
                db.execute("SAVEPOINT proposal")
                error = None
                try:
                    safe(request)
                    outcome = self._apply(db, request)
                except (ValueError, KeyError) as caught:
                    error = caught
                    db.execute("ROLLBACK TO proposal")
                    if isinstance(error, RoundBudgetExceeded):
                        self.rounds.restore_budget_rejection(db, error)
                    outcome = {"status": "REJECTED", "reason": str(error)}
                    rejected_proposal = request.get("proposal")
                    retention_status = "redacted_minimal"
                    proposal_ref = None
                    proposal_digest = None
                    redaction_reason = "unsafe_payload"
                    proposal_summary = canonical(_redacted_shape(rejected_proposal))
                    try:
                        safe(rejected_proposal)
                    except (ValueError, TypeError):
                        pass
                    else:
                        retention_status = "isolated_original"
                        redaction_reason = None
                        proposal_digest = digest(rejected_proposal)
                        binding = {
                            "run_id": self.run_id, "task_id": task_id,
                            "node_id": node_id, "graph_revision": expected_revision,
                            "invocation_id": invocation_id,
                            "candidate_id": candidate_id,
                        }
                        proposal_ref = self._store_artifact(
                            db, kind="l1_rejected_proposal", binding=binding,
                            payload={"proposal": rejected_proposal},
                        )
                    db.execute(
                        "INSERT INTO l1_decomp_rejections VALUES(?,?,?,?,?,?,?)",
                        (self.run_id, invocation_id, retention_status, proposal_ref,
                         proposal_digest, redaction_reason, proposal_summary),
                    )
                    outcome.update({
                        "retention_status": retention_status,
                        "proposal_ref": proposal_ref,
                        "proposal_digest": proposal_digest,
                        "redaction_reason": redaction_reason,
                    })
                    # The public event carries a reference or redacted shape,
                    # never an unsafe proposal body.
                    request.pop("proposal")
                db.execute("RELEASE proposal")
                result = {**request, **outcome, "training_eligible": False,
                          "production_enabled": False}
                db.execute("INSERT INTO l1_decomp_events VALUES (?, ?, ?, ?, ?, ?)",
                           (*key, task_id, node_id, fingerprint, canonical(result)))
        if result["status"] == "REJECTED":
            raise DecompositionRejected(result["reason"])
        return result

    def get(self, invocation_id):
        """Return the durable result, including rejection reason or accepted proposal."""
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT payload FROM l1_decomp_events WHERE run_id=? AND invocation_id=?",
                (self.run_id, invocation_id),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def get_rejected_proposal(self, invocation_id):
        """Read an isolated rejected proposal artifact when retention allowed it."""
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT proposal_ref FROM l1_decomp_rejections "
                "WHERE run_id=? AND invocation_id=?",
                (self.run_id, invocation_id),
            ).fetchone()
        if row is None or row[0] is None:
            return None
        return self.store.read(row[0])["payload"]["proposal"]
