"""SQLite-backed node queue driven by NodeGraph readiness and revisions.

This module only schedules node work.  It does not call a teacher, does not
certify outputs, and leaves training eligibility and production permissions
closed.  NodeGraph remains the source of truth for graph revisions, port
evidence, dependency readiness, and parent obligations.
"""

from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timezone
from typing import ClassVar

from .common.schema import canonical, digest
from .common.storage import safe
from .node_graph import NodeEvidence, NodeGraph, NodeGraphStore


NODE_STATES = (
    "WAITING", "READY", "CLAIMED", "DONE", "FAILED_RETRYABLE",
    "FAILED_TERMINAL", "VERIFIED", "REMOVED",
)
WORK_STATES = ("CLAIMED", "DONE", "FAILED_RETRYABLE", "FAILED_TERMINAL", "INTERRUPTED", "STALE")
NODE_COLUMNS = (
    "run_id", "task_id", "node_id", "status", "reason", "graph_revision",
    "node_version", "graph_status", "claim_count", "active_work_item_id",
    "error", "updated_at",
)
WORK_COLUMNS = (
    "run_id", "work_item_id", "task_id", "node_id", "graph_revision",
    "node_version", "attempt", "worker", "status", "result_ref", "error",
    "created_at", "updated_at",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS node_queue_nodes (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    graph_revision INTEGER NOT NULL,
    node_version INTEGER NOT NULL,
    graph_status TEXT NOT NULL,
    claim_count INTEGER NOT NULL DEFAULT 0,
    active_work_item_id TEXT,
    error TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(run_id, task_id, node_id)
);
CREATE INDEX IF NOT EXISTS node_queue_nodes_ready
    ON node_queue_nodes(run_id, status, task_id, node_id);
CREATE TABLE IF NOT EXISTS node_queue_work (
    run_id TEXT NOT NULL,
    work_item_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    graph_revision INTEGER NOT NULL,
    node_version INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    worker TEXT NOT NULL,
    status TEXT NOT NULL,
    result_ref TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(run_id, work_item_id),
    UNIQUE(run_id, task_id, node_id, node_version, attempt)
);
CREATE UNIQUE INDEX IF NOT EXISTS node_queue_work_claimed
    ON node_queue_work(run_id, task_id, node_id, node_version)
    WHERE status='CLAIMED';
CREATE INDEX IF NOT EXISTS node_queue_work_node
    ON node_queue_work(run_id, task_id, node_id, attempt);
CREATE TABLE IF NOT EXISTS node_queue_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    graph_revision INTEGER NOT NULL,
    node_version INTEGER NOT NULL,
    event TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS node_queue_events_task
    ON node_queue_events(run_id, task_id, event_id);
"""


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _identifier(name, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


def _error_text(error):
    if isinstance(error, str):
        text = error.strip()
    else:
        text = f"{type(error).__name__}: {error}".strip()
    if not text:
        raise ValueError("failure error must be nonempty")
    safe({"error": text})
    return text


def _parent_obligations_ready(graph, node_id, nodes):
    """A composite parent is dispatchable only after its child basis is met."""
    if not graph.children_of(node_id):
        return True
    for obligation in nodes[node_id].obligations:
        if not obligation.children:
            continue
        if obligation.mode == "AND":
            if not all(graph.evidence_for(child) is not None for child in obligation.children):
                return False
        elif not any(graph.evidence_for(child) is not None for child in obligation.children):
            return False
    return True


def _dispatch_state(graph, node_id, nodes):
    graph_status = graph.status(node_id)
    if graph_status == "VERIFIED":
        return "VERIFIED", "GRAPH_VERIFIED", graph_status
    if not graph.dependencies_ready(node_id):
        return "WAITING", "DEPENDENCIES", graph_status
    if not _parent_obligations_ready(graph, node_id, nodes):
        return "WAITING", "OBLIGATIONS", graph_status
    if graph_status == "STALE":
        return "READY", "STALE_REQUEUE", graph_status
    if graph.children_of(node_id):
        return "READY", "OBLIGATIONS_READY", graph_status
    return "READY", "DEPENDENCIES_READY", graph_status


class NodeQueue:
    """Persist node dispatch states and work-item claims in SQLite."""

    training_eligible: ClassVar[bool] = False
    production_enabled: ClassVar[bool] = False

    def __init__(self, store, *, run_id, max_claims=3, graphs=None):
        _identifier("run_id", run_id)
        if type(max_claims) is not int or max_claims < 1:
            raise ValueError("max_claims must be a positive integer")
        self.store = store
        self.run_id = run_id
        self.max_claims = max_claims
        self.graphs = graphs if graphs is not None else NodeGraphStore(store, run_id=run_id)
        if getattr(self.graphs, "run_id", None) != run_id:
            raise ValueError("graph store run_id mismatch")
        with closing(store.connect()) as db, db:
            db.executescript(SCHEMA)

    @staticmethod
    def _node_dict_from_row(row):
        value = dict(zip(NODE_COLUMNS, row))
        value["training_eligible"] = False
        value["production_enabled"] = False
        return value

    @staticmethod
    def _work_dict_from_row(row):
        value = dict(zip(WORK_COLUMNS, row))
        value["training_eligible"] = False
        value["production_enabled"] = False
        return value

    @staticmethod
    def _event_dict_from_row(row):
        keys = ("event_id", "run_id", "task_id", "node_id", "graph_revision",
                "node_version", "event", "detail", "created_at")
        value = dict(zip(keys, row))
        value["detail"] = json.loads(value["detail"])
        value["training_eligible"] = False
        value["production_enabled"] = False
        return value

    def _get_node_row(self, db, task_id, node_id):
        return db.execute(
            f"SELECT {', '.join(NODE_COLUMNS)} FROM node_queue_nodes "
            "WHERE run_id=? AND task_id=? AND node_id=?",
            (self.run_id, task_id, node_id),
        ).fetchone()

    def _get_work_row(self, db, work_item_id):
        return db.execute(
            f"SELECT {', '.join(WORK_COLUMNS)} FROM node_queue_work "
            "WHERE run_id=? AND work_item_id=?",
            (self.run_id, work_item_id),
        ).fetchone()

    def _task_ids(self, db):
        rows = db.execute(
            "SELECT task_id FROM node_graph_revisions WHERE run_id=? "
            "UNION SELECT task_id FROM node_queue_nodes WHERE run_id=? ORDER BY task_id",
            (self.run_id, self.run_id),
        ).fetchall()
        return [row[0] for row in rows]

    def _log_event(self, db, *, task_id, node_id, graph_revision, node_version,
                   event, detail, now=None):
        detail = safe(dict(detail))
        timestamp = now or _utc_now()
        cursor = db.execute(
            "INSERT INTO node_queue_events(run_id,task_id,node_id,graph_revision,"
            "node_version,event,detail,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (self.run_id, task_id, node_id, graph_revision, node_version,
             event, canonical(detail), timestamp),
        )
        return {
            "event_id": cursor.lastrowid, "run_id": self.run_id,
            "task_id": task_id, "node_id": node_id,
            "graph_revision": graph_revision, "node_version": node_version,
            "event": event, "detail": detail, "created_at": timestamp,
            "training_eligible": False, "production_enabled": False,
        }

    def _close_claimed_work(self, db, task_id, node_id, error, now):
        rows = db.execute(
            "SELECT work_item_id FROM node_queue_work WHERE run_id=? AND task_id=? "
            "AND node_id=? AND status='CLAIMED'",
            (self.run_id, task_id, node_id),
        ).fetchall()
        for (work_item_id,) in rows:
            db.execute(
                "UPDATE node_queue_work SET status='STALE', error=?, updated_at=? "
                "WHERE run_id=? AND work_item_id=? AND status='CLAIMED'",
                (error, now, self.run_id, work_item_id),
            )

    def _sync_db(self, db, task_id):
        graph = self.graphs._load(db, task_id)
        if graph is None:
            return []
        nodes = {node.node_id: node for node in graph.nodes}
        rows = db.execute(
            f"SELECT {', '.join(NODE_COLUMNS)} FROM node_queue_nodes "
            "WHERE run_id=? AND task_id=?",
            (self.run_id, task_id),
        ).fetchall()
        existing = {row[2]: self._node_dict_from_row(row) for row in rows}
        now = _utc_now()
        events = []
        for node_id, old in existing.items():
            if node_id in nodes or old["status"] == "REMOVED":
                continue
            self._close_claimed_work(db, task_id, node_id, "node removed from graph", now)
            db.execute(
                "UPDATE node_queue_nodes SET status='REMOVED', reason='REMOVED', "
                "graph_revision=?, graph_status='REMOVED', active_work_item_id=NULL, "
                "error=?, updated_at=? WHERE run_id=? AND task_id=? AND node_id=?",
                (graph.revision, "node removed from graph", now,
                 self.run_id, task_id, node_id),
            )
            events.append(self._log_event(
                db, task_id=task_id, node_id=node_id,
                graph_revision=graph.revision, node_version=old["node_version"],
                event="REMOVED", detail={"reason": "REMOVED"}, now=now,
            ))
        for node in graph.nodes:
            node_id = node.node_id
            version = graph.node_version(node_id)
            base, reason, graph_status = _dispatch_state(graph, node_id, nodes)
            old = existing.get(node_id)
            if old is None:
                db.execute(
                    f"INSERT INTO node_queue_nodes ({', '.join(NODE_COLUMNS)}) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (self.run_id, task_id, node_id, base, reason, graph.revision,
                     version, graph_status, 0, None, None, now),
                )
                events.append(self._log_event(
                    db, task_id=task_id, node_id=node_id,
                    graph_revision=graph.revision, node_version=version,
                    event="ENQUEUED", detail={"status": base, "reason": reason},
                    now=now,
                ))
                continue
            if old["node_version"] != version:
                self._close_claimed_work(
                    db, task_id, node_id, "graph revision changed node version", now,
                )
                db.execute(
                    "UPDATE node_queue_nodes SET status=?, reason=?, graph_revision=?, "
                    "node_version=?, graph_status=?, claim_count=0, "
                    "active_work_item_id=NULL, error=NULL, updated_at=? "
                    "WHERE run_id=? AND task_id=? AND node_id=?",
                    (base, reason, graph.revision, version, graph_status, now,
                     self.run_id, task_id, node_id),
                )
                event = ("VERIFIED" if base == "VERIFIED" else
                         "STALE_REQUEUED" if base == "READY" else "STALE_WAITING")
                events.append(self._log_event(
                    db, task_id=task_id, node_id=node_id,
                    graph_revision=graph.revision, node_version=version, event=event,
                    detail={"from_version": old["node_version"], "status": base,
                            "reason": reason, "graph_status": graph_status}, now=now,
                ))
                continue
            if base == "VERIFIED":
                if old["status"] != "VERIFIED":
                    self._close_claimed_work(
                        db, task_id, node_id, "superseded by verified evidence", now,
                    )
                    db.execute(
                        "UPDATE node_queue_nodes SET status='VERIFIED', "
                        "reason='GRAPH_VERIFIED', graph_revision=?, "
                        "graph_status='VERIFIED', active_work_item_id=NULL, error=NULL, "
                        "updated_at=? WHERE run_id=? AND task_id=? AND node_id=?",
                        (graph.revision, now, self.run_id, task_id, node_id),
                    )
                    events.append(self._log_event(
                        db, task_id=task_id, node_id=node_id,
                        graph_revision=graph.revision, node_version=version,
                        event="VERIFIED", detail={"from": old["status"]}, now=now,
                    ))
                continue
            if old["status"] == "CLAIMED":
                if base == "READY":
                    continue
                self._close_claimed_work(
                    db, task_id, node_id, f"node became {base} ({reason})", now,
                )
                db.execute(
                    "UPDATE node_queue_nodes SET status=?, reason=?, graph_revision=?, "
                    "graph_status=?, active_work_item_id=NULL, updated_at=? "
                    "WHERE run_id=? AND task_id=? AND node_id=?",
                    (base, reason, graph.revision, graph_status, now,
                     self.run_id, task_id, node_id),
                )
                events.append(self._log_event(
                    db, task_id=task_id, node_id=node_id,
                    graph_revision=graph.revision, node_version=version,
                    event="BLOCKED", detail={"from": "CLAIMED", "reason": reason},
                    now=now,
                ))
                continue
            if old["status"] in ("DONE", "FAILED_RETRYABLE", "FAILED_TERMINAL"):
                continue
            if old["status"] == "REMOVED":
                db.execute(
                    "UPDATE node_queue_nodes SET status=?, reason=?, graph_revision=?, "
                    "node_version=?, graph_status=?, active_work_item_id=NULL, "
                    "error=NULL, updated_at=? WHERE run_id=? AND task_id=? AND node_id=?",
                    (base, reason, graph.revision, version, graph_status, now,
                     self.run_id, task_id, node_id),
                )
                events.append(self._log_event(
                    db, task_id=task_id, node_id=node_id,
                    graph_revision=graph.revision, node_version=version,
                    event="ENQUEUED", detail={"status": base, "reason": reason}, now=now,
                ))
                continue
            if (old["status"] != base or old["reason"] != reason
                    or old["graph_status"] != graph_status):
                db.execute(
                    "UPDATE node_queue_nodes SET status=?, reason=?, graph_revision=?, "
                    "graph_status=?, active_work_item_id=NULL, error=NULL, updated_at=? "
                    "WHERE run_id=? AND task_id=? AND node_id=?",
                    (base, reason, graph.revision, graph_status, now,
                     self.run_id, task_id, node_id),
                )
                if base == "READY" and old["status"] != "READY":
                    event = "STALE_REQUEUED" if graph_status == "STALE" else "WOKEN"
                elif base == "WAITING" and old["status"] != "WAITING":
                    event = "BLOCKED"
                else:
                    event = "STATE_UPDATED"
                events.append(self._log_event(
                    db, task_id=task_id, node_id=node_id,
                    graph_revision=graph.revision, node_version=version, event=event,
                    detail={"from": old["status"], "to": base, "reason": reason,
                            "graph_status": graph_status}, now=now,
                ))
        return events

    def create_graph(self, task_id, nodes):
        graph = self.graphs.create(task_id, tuple(nodes))
        self.sync(task_id)
        return graph

    def revise_graph(self, task_id, nodes, *, expected_revision, invalidate=()):
        graph = self.graphs.revise(
            task_id, tuple(nodes), expected_revision=expected_revision,
            invalidate=invalidate,
        )
        self.sync(task_id)
        return graph

    def record_evidence(self, task_id, evidence):
        graph = self.graphs.record_evidence(task_id, evidence)
        self.sync(task_id)
        return graph

    def sync(self, task_id):
        _identifier("task_id", task_id)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._sync_db(db, task_id)

    def _assert_dispatchable(self, db, task_id, node_id):
        graph = self.graphs._load(db, task_id)
        if graph is None:
            raise KeyError(task_id)
        nodes = {node.node_id: node for node in graph.nodes}
        if node_id not in nodes:
            raise KeyError(node_id)
        row = self._get_node_row(db, task_id, node_id)
        if row is None:
            raise KeyError(node_id)
        item = self._node_dict_from_row(row)
        if item["status"] == "CLAIMED":
            raise ValueError("node is already claimed")
        if item["status"] != "READY":
            if item["reason"] == "DEPENDENCIES":
                raise ValueError("dependencies are not ready")
            if item["reason"] == "OBLIGATIONS":
                raise ValueError("parent obligations are not closed")
            raise ValueError(
                f"node is not dispatchable: {item['status']} ({item['reason']})"
            )
        if item["claim_count"] >= self.max_claims:
            raise ValueError("claim budget exhausted")
        if graph.status(node_id) == "VERIFIED":
            raise ValueError("node is already VERIFIED")
        if not graph.dependencies_ready(node_id):
            raise ValueError("dependencies are not ready")
        if not _parent_obligations_ready(graph, node_id, nodes):
            raise ValueError("parent obligations are not closed")
        return graph, item

    def claim(self, *, worker, task_id=None, node_id=None):
        _identifier("worker", worker)
        if task_id is not None:
            _identifier("task_id", task_id)
        if node_id is not None:
            _identifier("node_id", node_id)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            tasks = [task_id] if task_id is not None else self._task_ids(db)
            for item_task in tasks:
                self._sync_db(db, item_task)
            if node_id is not None:
                if task_id is None:
                    matches = [
                        item_task for item_task in tasks
                        if db.execute(
                            "SELECT 1 FROM node_queue_nodes WHERE run_id=? "
                            "AND task_id=? AND node_id=?",
                            (self.run_id, item_task, node_id),
                        ).fetchone()
                    ]
                    if len(matches) != 1:
                        raise ValueError("task_id required for unknown or ambiguous node")
                    task_id = matches[0]
                graph, item = self._assert_dispatchable(db, task_id, node_id)
            else:
                query = (
                    f"SELECT {', '.join(NODE_COLUMNS)} FROM node_queue_nodes "
                    "WHERE run_id=? AND status='READY' AND claim_count<? "
                )
                args = (self.run_id, self.max_claims)
                if task_id is not None:
                    query += "AND task_id=? ORDER BY node_id LIMIT 1"
                    args += (task_id,)
                else:
                    query += "ORDER BY task_id, node_id LIMIT 1"
                row = db.execute(query, args).fetchone()
                if row is None:
                    return None
                item = self._node_dict_from_row(row)
                task_id, node_id = item["task_id"], item["node_id"]
                graph, item = self._assert_dispatchable(db, task_id, node_id)
            active = db.execute(
                "SELECT work_item_id FROM node_queue_work WHERE run_id=? "
                "AND task_id=? AND node_id=? AND status='CLAIMED'",
                (self.run_id, task_id, node_id),
            ).fetchone()
            if active is not None:
                raise ValueError("node is already claimed")
            version = graph.node_version(node_id)
            attempt = item["claim_count"] + 1
            work_item_id = "node-work:" + digest(
                [self.run_id, task_id, node_id, version, attempt]
            )
            now = _utc_now()
            db.execute(
                "INSERT INTO node_queue_work(run_id,work_item_id,task_id,node_id,"
                "graph_revision,node_version,attempt,worker,status,result_ref,error,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.run_id, work_item_id, task_id, node_id, graph.revision,
                 version, attempt, worker, "CLAIMED", None, None, now, now),
            )
            db.execute(
                "UPDATE node_queue_nodes SET status='CLAIMED', reason='CLAIMED', "
                "graph_revision=?, node_version=?, graph_status=?, claim_count=?, "
                "active_work_item_id=?, error=NULL, updated_at=? "
                "WHERE run_id=? AND task_id=? AND node_id=?",
                (graph.revision, version, graph.status(node_id), attempt,
                 work_item_id, now, self.run_id, task_id, node_id),
            )
            self._log_event(
                db, task_id=task_id, node_id=node_id,
                graph_revision=graph.revision, node_version=version,
                event="CLAIMED", detail={"work_item_id": work_item_id,
                                         "worker": worker, "attempt": attempt},
                now=now,
            )
            return self._work_dict_from_row(self._get_work_row(db, work_item_id))

    def complete(self, work_item_id, *, result_ref=None, evidence=None):
        _identifier("work_item_id", work_item_id)
        if result_ref is not None:
            _identifier("result_ref", result_ref)
            safe({"result_ref": result_ref})
        if evidence is not None and not isinstance(evidence, NodeEvidence):
            raise ValueError("evidence must be a NodeEvidence instance")
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._get_work_row(db, work_item_id)
            if row is None:
                raise ValueError("unknown work item")
            work = self._work_dict_from_row(row)
            if work["status"] != "CLAIMED":
                raise ValueError("completion requires claimed work")
            graph = self.graphs._load(db, work["task_id"])
            if graph is None:
                raise ValueError("graph unavailable")
            nodes = {node.node_id: node for node in graph.nodes}
            if work["node_id"] not in nodes:
                raise ValueError("node is not in current graph")
            if graph.node_version(work["node_id"]) != work["node_version"]:
                self._sync_db(db, work["task_id"])
                raise ValueError("work item is stale")
            if evidence is not None:
                if (evidence.task_id != work["task_id"]
                        or evidence.node_id != work["node_id"]):
                    raise ValueError("evidence belongs to a different work item")
                if evidence.revision != graph.revision:
                    raise ValueError("evidence revision must match current graph revision")
                graph.with_evidence(evidence)
        if evidence is not None:
            self.graphs.record_evidence(work["task_id"], evidence)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._get_work_row(db, work_item_id)
            if row is None:
                raise ValueError("unknown work item")
            current = self._work_dict_from_row(row)
            if current["status"] != "CLAIMED":
                raise ValueError("completion requires claimed work")
            graph = self.graphs._load(db, work["task_id"])
            if graph is None:
                raise ValueError("graph unavailable")
            now = _utc_now()
            db.execute(
                "UPDATE node_queue_work SET status='DONE', result_ref=?, updated_at=? "
                "WHERE run_id=? AND work_item_id=?",
                (result_ref, now, self.run_id, work_item_id),
            )
            db.execute(
                "UPDATE node_queue_nodes SET active_work_item_id=NULL, updated_at=? "
                "WHERE run_id=? AND task_id=? AND node_id=? AND active_work_item_id=?",
                (now, self.run_id, work["task_id"], work["node_id"], work_item_id),
            )
            self._log_event(
                db, task_id=work["task_id"], node_id=work["node_id"],
                graph_revision=graph.revision, node_version=work["node_version"],
                event="COMPLETED",
                detail={"work_item_id": work_item_id, "result_ref": result_ref},
                now=now,
            )
            if evidence is not None:
                self._sync_db(db, work["task_id"])
            else:
                db.execute(
                    "UPDATE node_queue_nodes SET status='DONE', reason='WORK_DONE', "
                    "graph_revision=?, graph_status=?, error=NULL, updated_at=? "
                    "WHERE run_id=? AND task_id=? AND node_id=? AND node_version=?",
                    (graph.revision, graph.status(work["node_id"]), now,
                     self.run_id, work["task_id"], work["node_id"], work["node_version"]),
                )
                self._log_event(
                    db, task_id=work["task_id"], node_id=work["node_id"],
                    graph_revision=graph.revision, node_version=work["node_version"],
                    event="STATE_UPDATED",
                    detail={"status": "DONE", "reason": "WORK_DONE"}, now=now,
                )
            return self._work_dict_from_row(self._get_work_row(db, work_item_id))

    def fail(self, work_item_id, *, error, retryable):
        _identifier("work_item_id", work_item_id)
        if type(retryable) is not bool:
            raise ValueError("retryable must be explicitly true or false")
        message = _error_text(error)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._get_work_row(db, work_item_id)
            if row is None:
                raise ValueError("unknown work item")
            work = self._work_dict_from_row(row)
            if work["status"] != "CLAIMED":
                raise ValueError("failure requires claimed work")
            graph = self.graphs._load(db, work["task_id"])
            if (graph is None
                    or work["node_id"] not in {node.node_id for node in graph.nodes}):
                self._sync_db(db, work["task_id"])
                raise ValueError("work item is stale")
            if graph.node_version(work["node_id"]) != work["node_version"]:
                self._sync_db(db, work["task_id"])
                raise ValueError("work item is stale")
            status = "FAILED_RETRYABLE" if retryable else "FAILED_TERMINAL"
            now = _utc_now()
            db.execute(
                "UPDATE node_queue_work SET status=?, error=?, updated_at=? "
                "WHERE run_id=? AND work_item_id=?",
                (status, message, now, self.run_id, work_item_id),
            )
            db.execute(
                "UPDATE node_queue_nodes SET status=?, reason=?, active_work_item_id=NULL, "
                "error=?, graph_revision=?, graph_status=?, updated_at=? "
                "WHERE run_id=? AND task_id=? AND node_id=?",
                (status, status, message, graph.revision, graph.status(work["node_id"]),
                 now, self.run_id, work["task_id"], work["node_id"]),
            )
            self._log_event(
                db, task_id=work["task_id"], node_id=work["node_id"],
                graph_revision=graph.revision, node_version=work["node_version"],
                event=status,
                detail={"work_item_id": work_item_id, "error": message}, now=now,
            )
            return self._work_dict_from_row(self._get_work_row(db, work_item_id))

    def interrupt(self, work_item_id, *, error):
        """Settle claimed work whose in-flight dispatch cannot be reconciled."""
        _identifier("work_item_id", work_item_id)
        message = _error_text(error)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._get_work_row(db, work_item_id)
            if row is None:
                raise ValueError("unknown work item")
            work = self._work_dict_from_row(row)
            if work["status"] != "CLAIMED":
                raise ValueError("interruption requires claimed work")
            graph = self.graphs._load(db, work["task_id"])
            now = _utc_now()
            db.execute(
                "UPDATE node_queue_work SET status='INTERRUPTED', error=?, updated_at=? "
                "WHERE run_id=? AND work_item_id=?",
                (message, now, self.run_id, work_item_id),
            )
            db.execute(
                "UPDATE node_queue_nodes SET status='FAILED_TERMINAL', "
                "reason='INTERRUPTED', error=?, active_work_item_id=NULL, "
                "graph_revision=?, graph_status=?, updated_at=? "
                "WHERE run_id=? AND task_id=? AND node_id=?",
                (message, graph.revision if graph else work["graph_revision"],
                 graph.status(work["node_id"]) if graph else "STALE",
                 now, self.run_id, work["task_id"], work["node_id"]),
            )
            self._log_event(
                db, task_id=work["task_id"], node_id=work["node_id"],
                graph_revision=(graph.revision if graph else work["graph_revision"]),
                node_version=work["node_version"], event="INTERRUPTED",
                detail={"work_item_id": work_item_id, "error": message}, now=now,
            )
            return self._work_dict_from_row(self._get_work_row(db, work_item_id))

    def retry(self, work_item_id):
        _identifier("work_item_id", work_item_id)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._get_work_row(db, work_item_id)
            if row is None:
                raise ValueError("unknown work item")
            work = self._work_dict_from_row(row)
            node_row = self._get_node_row(db, work["task_id"], work["node_id"])
            if node_row is None:
                raise ValueError("unknown queue node")
            node = self._node_dict_from_row(node_row)
            if work["status"] == "FAILED_TERMINAL" or node["status"] == "FAILED_TERMINAL":
                raise ValueError("terminal failure cannot be retried")
            if work["status"] != "FAILED_RETRYABLE" or node["status"] != "FAILED_RETRYABLE":
                raise ValueError("only retryable failure can be retried")
            graph = self.graphs._load(db, work["task_id"])
            if graph is None or work["node_id"] not in {n.node_id for n in graph.nodes}:
                self._sync_db(db, work["task_id"])
                raise ValueError("work item is stale")
            if graph.node_version(work["node_id"]) != work["node_version"]:
                self._sync_db(db, work["task_id"])
                raise ValueError("work item is stale")
            nodes = {n.node_id: n for n in graph.nodes}
            base, reason, graph_status = _dispatch_state(graph, work["node_id"], nodes)
            if base != "READY":
                raise ValueError(f"node cannot be retried: {base} ({reason})")
            if node["claim_count"] >= self.max_claims:
                raise ValueError("claim budget exhausted")
            active = db.execute(
                "SELECT work_item_id FROM node_queue_work WHERE run_id=? "
                "AND task_id=? AND node_id=? AND status='CLAIMED'",
                (self.run_id, work["task_id"], work["node_id"]),
            ).fetchone()
            if active is not None:
                raise ValueError("node is already claimed")
            retry_reason = "STALE_REQUEUE" if graph_status == "STALE" else "RETRY_READY"
            now = _utc_now()
            db.execute(
                "UPDATE node_queue_nodes SET status='READY', reason=?, graph_revision=?, "
                "graph_status=?, active_work_item_id=NULL, error=NULL, updated_at=? "
                "WHERE run_id=? AND task_id=? AND node_id=?",
                (retry_reason, graph.revision, graph_status, now,
                 self.run_id, work["task_id"], work["node_id"]),
            )
            self._log_event(
                db, task_id=work["task_id"], node_id=work["node_id"],
                graph_revision=graph.revision, node_version=work["node_version"],
                event="RETRIED",
                detail={"work_item_id": work_item_id, "attempt": work["attempt"],
                        "reason": retry_reason}, now=now,
            )
            return self._node_dict_from_row(
                self._get_node_row(db, work["task_id"], work["node_id"])
            )

    def finalize_failure(self, work_item_id, *, error=None):
        _identifier("work_item_id", work_item_id)
        message = _error_text(error) if error is not None else None
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._get_work_row(db, work_item_id)
            if row is None:
                raise ValueError("unknown work item")
            work = self._work_dict_from_row(row)
            if work["status"] == "FAILED_TERMINAL":
                return work
            if work["status"] != "FAILED_RETRYABLE":
                raise ValueError("finalize requires a retryable failure")
            node_row = self._get_node_row(db, work["task_id"], work["node_id"])
            if node_row is None:
                raise ValueError("unknown queue node")
            node = self._node_dict_from_row(node_row)
            if node["status"] != "FAILED_RETRYABLE":
                raise ValueError("queue node is not in a retryable failure state")
            message = message or work["error"] or "terminal failure"
            now = _utc_now()
            db.execute(
                "UPDATE node_queue_work SET status='FAILED_TERMINAL', error=?, "
                "updated_at=? WHERE run_id=? AND work_item_id=?",
                (message, now, self.run_id, work_item_id),
            )
            db.execute(
                "UPDATE node_queue_nodes SET status='FAILED_TERMINAL', "
                "reason='FAILED_TERMINAL', error=?, active_work_item_id=NULL, "
                "updated_at=? WHERE run_id=? AND task_id=? AND node_id=?",
                (message, now, self.run_id, work["task_id"], work["node_id"]),
            )
            graph = self.graphs._load(db, work["task_id"])
            self._log_event(
                db, task_id=work["task_id"], node_id=work["node_id"],
                graph_revision=(graph.revision if graph else work["graph_revision"]),
                node_version=work["node_version"], event="FAILED_TERMINAL",
                detail={"work_item_id": work_item_id, "error": message}, now=now,
            )
            return self._work_dict_from_row(self._get_work_row(db, work_item_id))

    def get(self, work_item_id):
        _identifier("work_item_id", work_item_id)
        with closing(self.store.connect()) as db:
            row = self._get_work_row(db, work_item_id)
        return None if row is None else self._work_dict_from_row(row)

    def get_node(self, task_id, node_id):
        _identifier("task_id", task_id)
        _identifier("node_id", node_id)
        with closing(self.store.connect()) as db:
            row = self._get_node_row(db, task_id, node_id)
        return None if row is None else self._node_dict_from_row(row)

    def nodes(self, task_id):
        _identifier("task_id", task_id)
        with closing(self.store.connect()) as db:
            rows = db.execute(
                f"SELECT {', '.join(NODE_COLUMNS)} FROM node_queue_nodes "
                "WHERE run_id=? AND task_id=? ORDER BY node_id",
                (self.run_id, task_id),
            ).fetchall()
        return [self._node_dict_from_row(row) for row in rows]

    def work_items(self, task_id, node_id=None):
        _identifier("task_id", task_id)
        if node_id is not None:
            _identifier("node_id", node_id)
        with closing(self.store.connect()) as db:
            query = (
                f"SELECT {', '.join(WORK_COLUMNS)} FROM node_queue_work "
                "WHERE run_id=? AND task_id=?"
            )
            args = (self.run_id, task_id)
            if node_id is not None:
                query += " AND node_id=?"
                args += (node_id,)
            query += " ORDER BY node_id, node_version, attempt"
            rows = db.execute(query, args).fetchall()
        return [self._work_dict_from_row(row) for row in rows]

    def events(self, task_id, node_id=None):
        _identifier("task_id", task_id)
        if node_id is not None:
            _identifier("node_id", node_id)
        keys = ("event_id", "run_id", "task_id", "node_id", "graph_revision",
                "node_version", "event", "detail", "created_at")
        with closing(self.store.connect()) as db:
            query = (
                f"SELECT {', '.join(keys)} FROM node_queue_events "
                "WHERE run_id=? AND task_id=?"
            )
            args = (self.run_id, task_id)
            if node_id is not None:
                query += " AND node_id=?"
                args += (node_id,)
            query += " ORDER BY event_id"
            rows = db.execute(query, args).fetchall()
        return [self._event_dict_from_row(row) for row in rows]
