"""Offline node contracts, revision-scoped evidence, and SQLite snapshots."""

from __future__ import annotations

import json
from collections import defaultdict, deque
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from functools import cached_property
from typing import ClassVar

from .common.schema import canonical
from .common.storage import safe


def _identifiers(values):
    if isinstance(values, str):
        raise ValueError("expected a collection of identifiers")
    values = tuple(values)
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("identifiers must be nonempty strings")
    if len(set(values)) != len(values):
        raise ValueError("duplicate identifier")
    return values


@dataclass(frozen=True)
class Port:
    name: str
    kind: str

    def __post_init__(self):
        _identifiers((self.name,))
        _identifiers((self.kind,))


@dataclass(frozen=True)
class Dependency:
    """Consume a producer output at its effective version in this graph."""

    producer_id: str
    output_port: str
    input_port: str


@dataclass(frozen=True)
class Scope:
    """Named read/write resources. Children may narrow the granted sets."""

    reads: tuple[str, ...] = ()
    writes: tuple[str, ...] = ()

    def __post_init__(self):
        for name in ("reads", "writes"):
            object.__setattr__(self, name, _identifiers(getattr(self, name)))


@dataclass(frozen=True)
class Atomicity:
    local_responsibility: bool
    bounded_context: bool
    separable_contract: bool
    independently_verifiable: bool
    rationale: str

    def __post_init__(self):
        _identifiers((self.rationale,))
        if any(type(value) is not bool for value in (
            self.local_responsibility, self.bounded_context,
            self.separable_contract, self.independently_verifiable,
        )):
            raise ValueError("atomicity criteria must be booleans")

    @property
    def is_atomic(self):
        return (self.local_responsibility and self.bounded_context
                and self.separable_contract and self.independently_verifiable)


@dataclass(frozen=True)
class Obligation:
    obligation_id: str
    requirement: str
    children: tuple[str, ...] = ()
    mode: str = "AND"
    checks: tuple[str, ...] = ()

    def __post_init__(self):
        _identifiers((self.obligation_id,))
        _identifiers((self.requirement,))
        object.__setattr__(self, "children", _identifiers(self.children))
        object.__setattr__(self, "checks", _identifiers(self.checks))
        if self.mode not in ("AND", "OR") or (self.mode == "OR" and len(self.children) < 2):
            raise ValueError("OR obligations require at least two alternatives")
        if not self.children and not self.checks:
            raise ValueError("local obligations require evidence checks")


@dataclass(frozen=True)
class Node:
    node_id: str
    contract: str
    scope: Scope
    verification_conditions: tuple[str, ...]
    atomicity: Atomicity
    parent_id: str | None = None
    constraints: tuple[str, ...] = ()
    inputs: tuple[Port, ...] = ()
    outputs: tuple[Port, ...] = ()
    dependencies: tuple[Dependency, ...] = ()
    obligations: tuple[Obligation, ...] = ()

    def __post_init__(self):
        _identifiers((self.node_id,))
        _identifiers((self.contract,))
        for name in ("constraints", "verification_conditions"):
            object.__setattr__(self, name, _identifiers(getattr(self, name)))
        for name in ("inputs", "outputs", "dependencies", "obligations"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        _identifiers(port.name for port in self.inputs)
        _identifiers(port.name for port in self.outputs)
        _identifiers(edge.input_port for edge in self.dependencies)
        _identifiers(item.obligation_id for item in self.obligations)
        if self.atomicity.is_atomic and not self.verification_conditions:
            raise ValueError("atomic nodes require independent verification conditions")


@dataclass(frozen=True)
class NodeEvidence:
    """References supplied by the caller after independent verification."""

    task_id: str
    node_id: str
    revision: int
    outputs: tuple[tuple[str, str], ...] = ()
    passed_checks: tuple[tuple[str, str], ...] = ()
    choices: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        _identifiers((self.task_id,))
        _identifiers((self.node_id,))
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("evidence requires a positive graph revision")
        for name in ("outputs", "passed_checks", "choices"):
            pairs = tuple((key, value) for key, value in getattr(self, name))
            _identifiers(key for key, _ in pairs)
            for _, value in pairs:
                _identifiers((value,))
            object.__setattr__(self, name, pairs)


@dataclass(frozen=True)
class NodeGraph:
    """A task snapshot. Tree membership and port edges have separate indexes."""

    task_id: str
    nodes: tuple[Node, ...]
    revision: int = 1
    _versions: tuple[tuple[str, int], ...] = ()
    _stale: frozenset[str] = frozenset()
    _evidence: tuple[NodeEvidence, ...] = ()

    training_eligible: ClassVar[bool] = False
    production_enabled: ClassVar[bool] = False

    def __post_init__(self):
        _identifiers((self.task_id,))
        object.__setattr__(self, "nodes", tuple(self.nodes))
        _identifiers(node.node_id for node in self.nodes)
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("graph revision must be positive")
        versions = dict(self._versions) or dict.fromkeys(self._nodes, self.revision)
        object.__setattr__(self, "_versions", tuple(
            (node_id, versions[node_id]) for node_id in self._nodes
        ))
        evidence = {item.node_id: item for item in self._evidence}
        object.__setattr__(self, "_evidence", tuple(
            evidence[node_id] for node_id in self._nodes if node_id in evidence
        ))
        self._validate_tree()
        self._validate_dependencies()
        self._validate_progress()

    @cached_property
    def _nodes(self):
        return {node.node_id: node for node in self.nodes}

    @cached_property
    def _children(self):
        children = defaultdict(list)
        for node in self.nodes:
            children[node.parent_id].append(node.node_id)
        return {parent: tuple(ids) for parent, ids in children.items()}

    def children_of(self, node_id):
        self._nodes[node_id]
        return self._children.get(node_id, ())

    @property
    def root_id(self):
        return self._children[None][0]

    def _validate_tree(self):
        if len(self._children.get(None, ())) != 1:
            raise ValueError("decomposition must have exactly one root")
        visited = {self.root_id}
        pending = [self.root_id]
        while pending:
            node_id = pending.pop()
            node = self._nodes[node_id]
            children = self.children_of(node_id)
            assigned = {child for item in node.obligations for child in item.children}
            if assigned != set(children):
                raise ValueError("obligations must cover exactly the direct children")
            if children and node.atomicity.is_atomic:
                raise ValueError("atomic nodes cannot have decomposition children")
            for child_id in children:
                child = self._nodes[child_id]
                if (not set(node.constraints).issubset(child.constraints)
                        or not set(child.scope.reads).issubset(node.scope.reads)
                        or not set(child.scope.writes).issubset(node.scope.writes)):
                    raise ValueError("child must inherit constraints and stay within parent scope")
                visited.add(child_id)
                pending.append(child_id)
        if visited != self._nodes.keys():
            raise ValueError("decomposition contains a cycle or disconnected parent")

    @cached_property
    def _consumers(self):
        consumers = defaultdict(list)
        for node in self.nodes:
            for edge in node.dependencies:
                consumers[edge.producer_id].append(node.node_id)
        return consumers

    def _validate_dependencies(self):
        pending_edges = {node.node_id: len(node.dependencies) for node in self.nodes}
        for node in self.nodes:
            inputs = {port.name: port.kind for port in node.inputs}
            for edge in node.dependencies:
                producer = self._nodes.get(edge.producer_id)
                if producer is None:
                    raise ValueError("dependency producer must belong to the task")
                outputs = {port.name: port.kind for port in producer.outputs}
                if edge.input_port not in inputs or outputs.get(edge.output_port) != inputs[edge.input_port]:
                    raise ValueError("dependency ports must exist and have matching kinds")
        available = deque(node_id for node_id, count in pending_edges.items() if not count)
        visited = 0
        while available:
            visited += 1
            for consumer in self._consumers.get(available.popleft(), ()):
                pending_edges[consumer] -= 1
                if not pending_edges[consumer]:
                    available.append(consumer)
        if visited != len(self.nodes):
            raise ValueError("dependency cycle")

    def _successors(self, node_id, *, previous=None):
        yield from self._consumers.get(node_id, ())
        parent = self._nodes[node_id].parent_id
        if parent is None:
            return
        if previous is not None and self._nodes[parent] == previous._nodes.get(parent):
            evidence = previous.evidence_for(parent)
            if evidence is not None:
                choices = dict(evidence.choices)
                if not any(
                    node_id in item.children
                    and (item.mode == "AND" or choices.get(item.obligation_id) == node_id)
                    for item in self._nodes[parent].obligations
                ):
                    return
        yield parent

    def _validate_progress(self):
        """Take the closure of nodes that can finish, assuming checks can pass."""
        possible = set()
        pending = set(self._nodes)
        while pending:
            node_id = pending.pop()
            if node_id in possible:
                continue
            node = self._nodes[node_id]
            if not all(edge.producer_id in possible for edge in node.dependencies):
                continue
            if any(
                not (set(item.children) <= possible if item.mode == "AND"
                     else possible.intersection(item.children))
                for item in node.obligations
            ):
                continue
            possible.add(node_id)
            pending.update(self._successors(node_id))
        if len(possible) != len(self.nodes):
            raise ValueError("no-progress cycle between dependencies and obligations")

    @cached_property
    def _node_versions(self):
        return dict(self._versions)

    def node_version(self, node_id):
        return self._node_versions[node_id]

    @cached_property
    def _verified(self):
        return {item.node_id: item for item in self._evidence}

    def evidence_for(self, node_id):
        self._nodes[node_id]
        return self._verified.get(node_id)

    def dependency_outputs(self, node_id):
        """Return input-port bindings, or None while any dependency is blocked."""
        bindings = {}
        for edge in self._nodes[node_id].dependencies:
            producer = self.evidence_for(edge.producer_id)
            if producer is None:
                return None
            bindings[edge.input_port] = dict(producer.outputs)[edge.output_port]
        return bindings

    def dependencies_ready(self, node_id):
        return self.dependency_outputs(node_id) is not None

    def status(self, node_id):
        if self.evidence_for(node_id) is not None:
            return "VERIFIED"
        if node_id in self._stale:
            return "STALE"
        return "READY" if self.dependencies_ready(node_id) else "BLOCKED"

    def obligation_closed(self, node_id, obligation_id, *, evidence=None):
        node = self._nodes[node_id]
        if evidence is not None and (
            evidence.task_id != self.task_id or evidence.node_id != node_id
            or evidence.revision != self.revision
        ):
            raise ValueError("obligation evidence belongs to a different task, node or revision")
        if evidence is None:
            evidence = self.evidence_for(node_id) or NodeEvidence(self.task_id, node_id, self.revision)
        for obligation in node.obligations:
            if obligation.obligation_id == obligation_id:
                return self._obligation_passes(obligation, evidence)
        raise KeyError(obligation_id)

    def _obligation_passes(self, obligation, evidence):
        if not set(obligation.checks).issubset(dict(evidence.passed_checks)):
            return False
        if obligation.mode == "OR":
            selected = dict(evidence.choices).get(obligation.obligation_id)
            return selected in obligation.children and self.evidence_for(selected) is not None
        return all(self.evidence_for(child) is not None for child in obligation.children)

    def with_evidence(self, evidence):
        """Accept independently checked outputs for the current graph revision."""
        if evidence.task_id != self.task_id:
            raise ValueError("evidence belongs to a different task")
        if evidence.revision != self.revision:
            raise ValueError("evidence belongs to a different graph revision")
        node_id = evidence.node_id
        node = self._nodes[node_id]
        previous = self.evidence_for(node_id)
        if previous is not None:
            if previous == evidence:
                return self
            raise ValueError("node version already has evidence")
        if not node.verification_conditions or (
            not node.atomicity.is_atomic and not self.children_of(node_id)
        ):
            raise ValueError("node needs decomposition or independent verification conditions")
        if not self.dependencies_ready(node_id):
            raise ValueError("dependency outputs are not ready")
        if dict(evidence.outputs).keys() != {port.name for port in node.outputs}:
            raise ValueError("evidence must bind every declared output port")
        if not set(node.verification_conditions).issubset(dict(evidence.passed_checks)):
            raise ValueError("independent verification evidence is required")
        alternatives = {item.obligation_id for item in node.obligations if item.mode == "OR"}
        if dict(evidence.choices).keys() != alternatives:
            raise ValueError("each OR obligation requires one explicit selection")
        if not all(self._obligation_passes(item, evidence) for item in node.obligations):
            raise ValueError("node obligations have not passed")
        return replace(self, _evidence=(*self._evidence, evidence))

    def revise(self, nodes, *, invalidate=()):
        """Make a new snapshot and invalidate affected consumers and parents."""
        revision = self.revision + 1
        successor = NodeGraph(self.task_id, tuple(nodes), revision)
        invalidate = _identifiers(invalidate)
        if not set(invalidate).issubset(self._nodes.keys() & successor._nodes.keys()):
            raise ValueError("explicit invalidation requires a retained node")
        affected = {
            node_id for node_id in self._nodes.keys() | successor._nodes.keys()
            if self._nodes.get(node_id) != successor._nodes.get(node_id)
        }
        affected.update(invalidate)
        pending = list(affected)
        while pending:
            node_id = pending.pop()
            for graph in (self, successor):
                if node_id in graph._nodes:
                    for target in graph._successors(node_id, previous=self):
                        if target not in affected:
                            affected.add(target)
                            pending.append(target)
        return replace(
            successor,
            _versions=tuple(
                (node_id, revision if node_id in affected else self.node_version(node_id))
                for node_id in successor._nodes
            ),
            _stale=frozenset((self._stale | affected) & self._nodes.keys() & successor._nodes.keys()),
            _evidence=tuple(item for item in self._evidence if item.node_id not in affected),
        )


def _node_from_json(value):
    return Node(
        **{
            **value,
            "scope": Scope(**value["scope"]),
            "atomicity": Atomicity(**value["atomicity"]),
            "inputs": tuple(Port(**item) for item in value["inputs"]),
            "outputs": tuple(Port(**item) for item in value["outputs"]),
            "dependencies": tuple(Dependency(**item) for item in value["dependencies"]),
            "obligations": tuple(Obligation(**item) for item in value["obligations"]),
        }
    )


class NodeGraphStore:
    """Store graph definitions and accepted evidence in separate append-only tables."""

    def __init__(self, store, *, run_id):
        _identifiers((run_id,))
        self.store = store
        self.run_id = run_id
        with closing(store.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS node_graph_revisions (
                    run_id TEXT NOT NULL, task_id TEXT NOT NULL,
                    revision INTEGER NOT NULL, snapshot TEXT NOT NULL,
                    PRIMARY KEY(run_id, task_id, revision)
                );
                CREATE TABLE IF NOT EXISTS node_graph_evidence (
                    run_id TEXT NOT NULL, task_id TEXT NOT NULL,
                    node_id TEXT NOT NULL, node_version INTEGER NOT NULL,
                    recorded_revision INTEGER NOT NULL, evidence TEXT NOT NULL,
                    PRIMARY KEY(run_id, task_id, node_id, node_version)
                );
            """)

    def _load(self, db, task_id, revision=None):
        key = (self.run_id, task_id)
        if revision is None:
            row = db.execute(
                "SELECT revision, snapshot FROM node_graph_revisions "
                "WHERE run_id=? AND task_id=? ORDER BY revision DESC LIMIT 1", key,
            ).fetchone()
        else:
            row = db.execute(
                "SELECT revision, snapshot FROM node_graph_revisions "
                "WHERE run_id=? AND task_id=? AND revision=?", (*key, revision),
            ).fetchone()
        if row is None:
            return None
        revision, payload = row
        snapshot = json.loads(payload)
        versions = snapshot["versions"]
        rows = db.execute(
            "SELECT node_id, node_version, evidence FROM node_graph_evidence "
            "WHERE run_id=? AND task_id=? AND recorded_revision<=?", (*key, revision),
        )
        evidence = tuple(
            NodeEvidence(**json.loads(payload)) for node_id, version, payload in rows
            if versions.get(node_id) == version
        )
        return NodeGraph(
            task_id, tuple(_node_from_json(node) for node in snapshot["nodes"]),
            revision, tuple(versions.items()), frozenset(snapshot["stale"]), evidence,
        )

    def load(self, task_id, *, revision=None):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN")
            return self._load(db, task_id, revision)

    def _insert_revision(self, db, graph):
        snapshot = {
            "nodes": [asdict(node) for node in graph.nodes],
            "versions": dict(graph._node_versions),
            "stale": sorted(graph._stale),
            "training_eligible": graph.training_eligible,
            "production_enabled": graph.production_enabled,
        }
        serialized = canonical(snapshot)
        # Store.safe descends JSON lists, including tuples serialized as lists.
        safe(json.loads(serialized))
        db.execute(
            "INSERT INTO node_graph_revisions VALUES (?, ?, ?, ?)",
            (self.run_id, graph.task_id, graph.revision, serialized),
        )

    def create(self, task_id, nodes):
        graph = NodeGraph(task_id, tuple(nodes))
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._load(db, task_id) is not None:
                raise ValueError("task already has a graph")
            self._insert_revision(db, graph)
        return graph

    def _current(self, db, task_id, expected_revision):
        graph = self._load(db, task_id)
        if graph is None:
            raise KeyError(task_id)
        if graph.revision != expected_revision:
            raise ValueError("graph revision has advanced")
        return graph

    def revise(self, task_id, nodes, *, expected_revision, invalidate=()):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            graph = self._current(db, task_id, expected_revision)
            updated = graph.revise(nodes, invalidate=invalidate)
            self._insert_revision(db, updated)
        return updated

    def record_evidence(self, task_id, evidence):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            graph = self._current(db, task_id, evidence.revision)
            updated = graph.with_evidence(evidence)
            if updated is not graph:
                serialized = canonical(asdict(evidence))
                safe(json.loads(serialized))
                db.execute(
                    "INSERT INTO node_graph_evidence VALUES (?, ?, ?, ?, ?, ?)",
                    (self.run_id, task_id, evidence.node_id,
                     graph.node_version(evidence.node_id), graph.revision, serialized),
                )
        return updated
