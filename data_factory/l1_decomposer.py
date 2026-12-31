"""Validate structured, offline L1 proposals against a versioned node graph."""

from contextlib import closing
from dataclasses import replace
import json

from .common.schema import canonical, digest
from .common.storage import safe
from .node_graph import Atomicity, Dependency, Node, Obligation, Port, Scope
from .node_rounds import NodeRounds


class DecompositionRejected(ValueError):
    """A proposal was rejected and its reason was recorded."""


class DecompositionConflict(ValueError):
    """An invocation ID was reused with a different request."""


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
        assignments[obligation_id] = replace(original, children=children)
    if not originals or assignments.keys() != originals.keys():
        raise ValueError("every original parent obligation needs an assignment")
    covered = {child for item in assignments.values() for child in item.children}
    if covered != child_ids:
        raise ValueError("every child must own a parent obligation")
    return tuple(assignments[key] for key in originals)


def _validate_interfaces(parent, children, assignments, proposals):
    parent_inputs = set(parent.inputs)
    goals = {" ".join(parent.contract.casefold().split())}
    owners = {child.node_id: set() for child in children}
    for assignment in assignments:
        for child_id in assignment.children:
            owners[child_id].add(assignment.obligation_id)
    for child, raw in zip(children, proposals):
        goal = " ".join(child.contract.casefold().split())
        if goal in goals:
            raise ValueError("each child must have a distinct local goal")
        goals.add(goal)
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


class L1Decomposer:
    """Accept proposals for roots or children already registered in NodeGraphStore.

    Root depth is zero. Limits apply to direct children, graph depth, and the
    current task's total nodes. The wire format is a JSON object with children
    and assignments arrays. Atomicity criteria are evidence strings or null.
    """

    training_eligible = False
    production_enabled = False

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

    def record_feedback(self, *, task_id, node_id, expected_revision, ref, summary):
        """Register an external question or validator observation for one revision."""
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("expected revision must be a positive integer")
        safe([_text(item, "feedback field") for item in (task_id, node_id, ref, summary)])
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            graph = self.graphs._current(db, task_id, expected_revision)
            graph.node_version(node_id)
            existing = self._feedback(db, ref)
            row = (task_id, node_id, expected_revision, summary)
            if existing is not None:
                if existing != row:
                    raise ValueError("feedback reference already has a different binding")
                return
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
        atomicity = parent.atomicity
        if atomicity.is_atomic:
            atomicity = replace(atomicity, bounded_context=False,
                                rationale="Reopened for decomposition after recorded feedback")
        replacements = {child.node_id: child for child in children}
        replacements[parent.node_id] = replace(parent, obligations=assignments, atomicity=atomicity)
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

        updated, children = self._plan(db, graph, parent, request["proposal"])
        self.graphs._insert_revision(db, updated)
        ref = "l1-decomp:" + digest([self.run_id, invocation_id])
        input_refs = [ref + "/input"]
        if feedback_ref is not None:
            input_refs.append(feedback_ref)
        work, error = self.rounds._submit_in_tx(
            db, task_id=task_id, node_id=node_id, role="L1", attempt=None,
            invocation_id=invocation_id, candidate_id=request["candidate_id"],
            input_refs=tuple(sorted(input_refs)), output_refs=(ref + "/output",),
            validator_refs=(ref + "/validator",),
            feedback_ref=(feedback_ref if previous_round
                          and feedback_ref in previous_round["validator_refs"] else None),
            change_kind="decomposition_change" if previous_round else None,
            change_ref=feedback_ref if previous_round else None,
            state_ref=ref + "/output", tokens_used=0,
        )
        if error is not None:
            raise error
        return {
            "status": "ACCEPTED", "output_revision": updated.revision,
            "work_item_id": work["work_item_id"], "artifact_ref": ref,
            "decomposition_intents": [
                {"role": "L1", "node_id": child.node_id, "revision": updated.revision,
                 "node_version": updated.node_version(child.node_id)}
                for child in children
                if not child.atomicity.is_atomic and not updated.children_of(child.node_id)
            ],
        }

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
            if not intent or intent["status"] != "PROPOSED":
                raise ValueError("local graph change requires an admitted L2 proposal")
            parent = next(node for node in graph.nodes if node.node_id == node_id)
            if parent.atomicity.is_atomic:
                raise ValueError("trusted atomic node requires L1 confirmation before splitting")
            updated, _ = self._plan(db, graph, parent, proposal)
            self.graphs._insert_revision(db, updated)
        return updated

    def submit(self, *, task_id, node_id, expected_revision, invocation_id,
               candidate_id, proposal, feedback_ref=None):
        """Accept or reject a JSON proposal. Replay returns the original outcome."""
        identity = {
            "task_id": task_id, "node_id": node_id, "invocation_id": invocation_id,
            "candidate_id": candidate_id,
        }
        for name, value in identity.items():
            _text(value, name)
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("expected revision must be a positive integer")
        if feedback_ref is not None:
            _text(feedback_ref, "feedback reference")
        safe([*identity.values(), feedback_ref])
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
                try:
                    safe(request)
                    outcome = self._apply(db, request)
                except (ValueError, KeyError) as error:
                    db.execute("ROLLBACK TO proposal")
                    outcome = {"status": "REJECTED", "reason": str(error)}
                    # Rejected material can contain forbidden fields. Keep its fingerprint only.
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
