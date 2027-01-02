"""Precise L0 gap recovery on top of RD-01/02/03 interfaces.

The layer records gap requests, ordered project-artifact / authorized-tool /
ASK_USER lookups, factual source-bound responses, and exact wakeups.  It is
offline-only: callers inject synthetic artifacts and tool results, no teacher
or real tool is invoked, and training eligibility / production permissions
stay closed.
"""

from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timezone
from typing import ClassVar

from .common.schema import canonical, digest
from .common.storage import safe
from .node_queue import NodeQueue


QUERY_STAGES = ("PROJECT_ARTIFACT", "AUTHORIZED_TOOL", "ASK_USER")
L2_GAP_PREFIX = "l2-gap:"
DEFAULT_L2_GAP_FACT = "local_context"
_STAGE_RANK = {stage: index for index, stage in enumerate(QUERY_STAGES)}
_PREREQUISITES = {
    "PROJECT_ARTIFACT": (),
    "AUTHORIZED_TOOL": ("PROJECT_ARTIFACT",),
    "ASK_USER": ("PROJECT_ARTIFACT", "AUTHORIZED_TOOL"),
}
_TOOL_OUTCOMES = ("completed", "unavailable", "denied", "error")
_ARTIFACT_OUTCOMES = ("found", "not_found")

# Keys that would make L0 answer for the node or return an inference, rather
# than returning source-bound facts.  Top-level unknown fields are rejected
# separately, so these names get a specific reason in events and exceptions.
_EXACT_FORBIDDEN_KEYS = frozenset({
    "answer", "answers", "node_answer", "final_answer", "suggested_answer",
    "conclusion", "conclusions", "recommendation", "recommendations",
    "solution", "solutions", "reasoning", "inference", "inferences",
    "decision", "decisions", "resolution", "proposal", "derived_answer",
})
_FORBIDDEN_KEY_TOKENS = (
    "conclusion", "reasoning", "inference", "recommendation",
    "node_answer", "final_answer", "suggested_answer", "solution",
)


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _identifier(name, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


def l2_gap_requested_fact(payload):
    """Return the same fact key the Runtime binds to an L2 ask/gap request."""
    if not isinstance(payload, dict):
        raise ValueError("L2 gap payload must be an object")
    if "input_port" not in payload:
        return DEFAULT_L2_GAP_FACT
    return _identifier("input_port", payload["input_port"])


def _optional_identifier(name, value):
    if value is None:
        return None
    return _identifier(name, value)


def _positive_int(name, value):
    if type(value) is not int or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _source_refs(values, *, allow_empty=False):
    if values is None:
        values = ()
    if isinstance(values, str) or not isinstance(values, (list, tuple)):
        raise ValueError("source_refs must be a collection of identifiers")
    refs = tuple(values)
    if any(not isinstance(ref, str) or not ref.strip() for ref in refs):
        raise ValueError("source_refs must be nonempty strings")
    if len(set(refs)) != len(refs):
        raise ValueError("duplicate source_ref")
    if not refs and not allow_empty:
        raise ValueError("source_refs must be nonempty")
    return refs


def _json_value(name, value):
    if value is None:
        return None
    try:
        safe(value)
        return json.loads(canonical(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be safe JSON data: {exc}") from exc


def _normalise_key(key):
    return str(key).strip().lower().replace("-", "_").replace(" ", "_")


def _is_forbidden_key(key):
    normalized = _normalise_key(key)
    return normalized in _EXACT_FORBIDDEN_KEYS or any(
        token in normalized for token in _FORBIDDEN_KEY_TOKENS
    )


def _check_factual_keys(value, path="$"):
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError(f"{path}: object keys must be nonempty strings")
            if _is_forbidden_key(key):
                raise ValueError(f"{path}: forbidden conclusion/answer field: {key}")
            _check_factual_keys(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _check_factual_keys(child, f"{path}[{index}]")
    return value


def _normalise_facts(facts):
    if facts is None:
        raise ValueError("facts must be nonempty factual data")
    value = _json_value("facts", facts)
    if not isinstance(value, dict) or not value:
        raise ValueError("facts must be a nonempty object")
    _check_factual_keys(value)
    return value


def _normalise_source_metadata(metadata):
    if metadata is None:
        return None
    if isinstance(metadata, (str, bytes)) or not isinstance(metadata, (list, tuple)):
        raise ValueError("source_metadata must be a collection of objects")
    result = []
    for index, item in enumerate(metadata):
        if not isinstance(item, dict):
            raise ValueError(f"source_metadata[{index}] must be an object")
        _check_factual_keys(item, f"source_metadata[{index}]")
        source_ref = _identifier(f"source_metadata[{index}].source_ref", item.get("source_ref"))
        value = _json_value(f"source_metadata[{index}]", item)
        value["source_ref"] = source_ref
        result.append(value)
    return tuple(result)


class L0RecoveryError(ValueError):
    """Base error carrying the committed audit event id when one exists."""

    def __init__(self, message, *, event_id=None, detail=None):
        super().__init__(message)
        self.event_id = event_id
        self.detail = detail or {}


class L0InvocationConflict(L0RecoveryError):
    """Same invocation id was retried with a different payload."""


class L0QueryOrderRejected(L0RecoveryError):
    """A tool/ASK_USER step jumped ahead of required earlier queries."""


class L0ResponseRejected(L0RecoveryError):
    """A response was not factual, lacked sources, or was otherwise invalid."""


class L0WakeRejected(L0RecoveryError):
    """A response did not match the bound request/node/work item/revision."""


REQUEST_COLUMNS = (
    "request_id", "run_id", "request_invocation_id", "task_id", "node_id",
    "work_item_id", "graph_revision", "node_version", "gap_key", "description",
    "requested_fact", "status", "created_at", "resolved_at",
)
STEP_COLUMNS = (
    "step_id", "run_id", "request_id", "invocation_id", "task_id", "node_id",
    "graph_revision", "seq", "stage", "outcome", "source_refs", "payload",
    "tool_ref", "authorization_ref", "license", "permissions", "created_at",
)
RESPONSE_COLUMNS = (
    "response_id", "run_id", "response_invocation_id", "request_id", "task_id",
    "node_id", "work_item_id", "graph_revision", "response_kind", "facts",
    "source_refs", "source_metadata", "created_at",
)
EVENT_COLUMNS = (
    "event_id", "run_id", "task_id", "node_id", "request_id", "event",
    "detail", "created_at",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS l0_rec_requests (
    request_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    request_invocation_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    work_item_id TEXT NOT NULL,
    graph_revision INTEGER NOT NULL,
    node_version INTEGER NOT NULL,
    gap_key TEXT NOT NULL,
    description TEXT NOT NULL,
    requested_fact TEXT,
    status TEXT NOT NULL CHECK(status IN ('WAITING','WOKEN')),
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    training_eligible INTEGER NOT NULL DEFAULT 0 CHECK(training_eligible=0),
    production_enabled INTEGER NOT NULL DEFAULT 0 CHECK(production_enabled=0),
    UNIQUE(run_id, request_invocation_id)
);
CREATE TABLE IF NOT EXISTS l0_rec_abandonments (
    request_id TEXT PRIMARY KEY, reason TEXT NOT NULL, created_at TEXT NOT NULL
);
DROP INDEX IF EXISTS l0_rec_requests_one_waiting;
CREATE INDEX IF NOT EXISTS l0_rec_requests_waiting
    ON l0_rec_requests(run_id, task_id, node_id) WHERE status='WAITING';
CREATE TRIGGER IF NOT EXISTS l0_rec_requests_active_unique BEFORE INSERT ON l0_rec_requests
WHEN NEW.status='WAITING' AND EXISTS (
    SELECT 1 FROM l0_rec_requests AS old
    WHERE old.run_id=NEW.run_id AND old.task_id=NEW.task_id AND old.node_id=NEW.node_id
      AND old.status='WAITING'
      AND old.request_id NOT IN (SELECT request_id FROM l0_rec_abandonments)
)
BEGIN
    SELECT RAISE(ABORT, 'node already has an active L0 request');
END;
CREATE INDEX IF NOT EXISTS l0_rec_requests_node
    ON l0_rec_requests(run_id, task_id, node_id, status);
CREATE TABLE IF NOT EXISTS l0_rec_steps (
    step_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    invocation_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    graph_revision INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    stage TEXT NOT NULL
        CHECK(stage IN ('PROJECT_ARTIFACT','AUTHORIZED_TOOL','ASK_USER')),
    outcome TEXT NOT NULL,
    source_refs TEXT NOT NULL,
    payload TEXT NOT NULL,
    tool_ref TEXT,
    authorization_ref TEXT,
    license TEXT,
    permissions TEXT,
    created_at TEXT NOT NULL,
    training_eligible INTEGER NOT NULL DEFAULT 0 CHECK(training_eligible=0),
    production_enabled INTEGER NOT NULL DEFAULT 0 CHECK(production_enabled=0),
    UNIQUE(run_id, invocation_id),
    UNIQUE(request_id, seq)
);
CREATE INDEX IF NOT EXISTS l0_rec_steps_request
    ON l0_rec_steps(request_id, seq);
CREATE TRIGGER IF NOT EXISTS l0_rec_steps_no_update
    BEFORE UPDATE ON l0_rec_steps
    BEGIN SELECT RAISE(ABORT, 'l0_rec_steps is append-only'); END;
CREATE TRIGGER IF NOT EXISTS l0_rec_steps_no_delete
    BEFORE DELETE ON l0_rec_steps
    BEGIN SELECT RAISE(ABORT, 'l0_rec_steps is append-only'); END;
CREATE TABLE IF NOT EXISTS l0_rec_responses (
    response_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    response_invocation_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    work_item_id TEXT NOT NULL,
    graph_revision INTEGER NOT NULL,
    response_kind TEXT NOT NULL CHECK(response_kind='fact'),
    facts TEXT NOT NULL,
    source_refs TEXT NOT NULL,
    source_metadata TEXT NOT NULL,
    created_at TEXT NOT NULL,
    training_eligible INTEGER NOT NULL DEFAULT 0 CHECK(training_eligible=0),
    production_enabled INTEGER NOT NULL DEFAULT 0 CHECK(production_enabled=0),
    UNIQUE(run_id, response_invocation_id),
    UNIQUE(request_id)
);
CREATE TRIGGER IF NOT EXISTS l0_rec_responses_no_update
    BEFORE UPDATE ON l0_rec_responses
    BEGIN SELECT RAISE(ABORT, 'l0_rec_responses is append-only'); END;
CREATE TRIGGER IF NOT EXISTS l0_rec_responses_no_delete
    BEFORE DELETE ON l0_rec_responses
    BEGIN SELECT RAISE(ABORT, 'l0_rec_responses is append-only'); END;
CREATE TABLE IF NOT EXISTS l0_rec_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    request_id TEXT,
    event TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS l0_rec_events_task
    ON l0_rec_events(run_id, task_id, event_id);
CREATE INDEX IF NOT EXISTS l0_rec_events_request
    ON l0_rec_events(run_id, request_id, event_id);
"""


def _request_dict(row):
    value = dict(zip(REQUEST_COLUMNS, row))
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


def _step_dict(row):
    value = dict(zip(STEP_COLUMNS, row))
    value["source_refs"] = tuple(json.loads(value["source_refs"]))
    value["payload"] = json.loads(value["payload"])
    for field in ("license", "permissions"):
        value[field] = None if value[field] is None else json.loads(value[field])
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


def _response_dict(row):
    value = dict(zip(RESPONSE_COLUMNS, row))
    value["facts"] = json.loads(value["facts"])
    value["source_refs"] = tuple(json.loads(value["source_refs"]))
    value["source_metadata"] = tuple(json.loads(value["source_metadata"]))
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


def _event_dict(row):
    value = dict(zip(EVENT_COLUMNS, row))
    value["detail"] = json.loads(value["detail"])
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


def resolved_l2_gap(db, gap):
    """Read the settled fact for the exact L2 handoff in the caller's snapshot."""
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='l0_rec_responses'"
    ).fetchone() is None:
        return None
    row = db.execute(
        f"SELECT {', '.join('response.' + column for column in RESPONSE_COLUMNS)} "
        "FROM l0_rec_requests AS request JOIN l0_rec_responses AS response "
        "USING(run_id, request_id, task_id, node_id, work_item_id, graph_revision) "
        "WHERE request.run_id=? AND request.task_id=? AND request.node_id=? "
        "AND request.work_item_id=? AND request.graph_revision=? "
        "AND request.node_version=? AND request.gap_key=? AND request.status='WOKEN'",
        (gap["run_id"], gap["task_id"], gap["node_id"], gap["work_item_id"],
         gap["revision"], gap["node_version"], gap["request_id"]),
    ).fetchone()
    return None if row is None else _response_dict(row)


class L0NodeQueue(NodeQueue):
    """NodeQueue view projecting pending L0 requests as WAITING.

    The underlying queue uses RD-02's retryable hold so a waiting node cannot
    be claimed and siblings can still be dispatched.  L0Recovery keeps the
    authoritative WAITING request state and this view exposes it through the
    normal NodeQueue read/claim interface.
    """

    def _waiting_request_id(self, task_id, node_id):
        with closing(self.store.connect()) as db:
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='l0_rec_requests'",
            ).fetchone()
            if exists is None:
                return None
            row = db.execute(
                "SELECT request_id FROM l0_rec_requests WHERE run_id=? AND task_id=? "
                "AND node_id=? AND status='WAITING' AND request_id NOT IN "
                "(SELECT request_id FROM l0_rec_abandonments) LIMIT 1",
                (self.run_id, task_id, node_id),
            ).fetchone()
        return None if row is None else row[0]

    def _waiting_map(self, task_id):
        with closing(self.store.connect()) as db:
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='l0_rec_requests'",
            ).fetchone()
            if exists is None:
                return {}
            rows = db.execute(
                "SELECT node_id, request_id FROM l0_rec_requests WHERE run_id=? "
                "AND task_id=? AND status='WAITING' AND request_id NOT IN "
                "(SELECT request_id FROM l0_rec_abandonments)",
                (self.run_id, task_id),
            ).fetchall()
        return {node_id: request_id for node_id, request_id in rows}

    @staticmethod
    def _overlay(item, request_id):
        if item is None or request_id is None:
            return item
        value = dict(item)
        value["status"] = "WAITING"
        value["reason"] = "L0_RECOVERY"
        value["l0_request_id"] = request_id
        return value

    def get_node(self, task_id, node_id):
        item = super().get_node(task_id, node_id)
        if item is None:
            return None
        return self._overlay(item, self._waiting_request_id(task_id, node_id))

    def nodes(self, task_id):
        waiting = self._waiting_map(task_id)
        return [self._overlay(item, waiting.get(item["node_id"]))
                for item in super().nodes(task_id)]

    def claim(self, *, worker, task_id=None, node_id=None):
        if task_id is not None and node_id is not None:
            request_id = self._waiting_request_id(task_id, node_id)
            if request_id is not None:
                raise ValueError(f"node is WAITING on L0 recovery: {request_id}")
        return super().claim(worker=worker, task_id=task_id, node_id=node_id)


class L0Recovery:
    """SQLite-backed L0 gap requests, ordered lookups, facts, and exact wakeups."""

    training_eligible: ClassVar[bool] = False
    production_enabled: ClassVar[bool] = False

    def __init__(self, store, *, run_id, queue=None, max_claims=3):
        _identifier("run_id", run_id)
        if queue is not None:
            if getattr(queue, "run_id", None) != run_id:
                raise ValueError("queue run_id mismatch")
            if getattr(getattr(queue, "store", None), "root", None) != store.root:
                raise ValueError("queue store mismatch")
        self.store = store
        self.run_id = run_id
        with closing(store.connect()) as db, db:
            db.executescript(SCHEMA)
        self.queue = queue if queue is not None else L0NodeQueue(
            store, run_id=run_id, max_claims=max_claims,
        )
        self.graphs = self.queue.graphs

    def _log_event(self, db, *, task_id, node_id, request_id, event, detail, now=None):
        payload = safe(dict(detail))
        timestamp = now or _utc_now()
        cursor = db.execute(
            "INSERT INTO l0_rec_events(run_id,task_id,node_id,request_id,event,"
            "detail,created_at) VALUES(?,?,?,?,?,?,?)",
            (self.run_id, task_id, node_id, request_id, event,
             canonical(payload), timestamp),
        )
        return {
            "event_id": cursor.lastrowid, "run_id": self.run_id,
            "task_id": task_id, "node_id": node_id, "request_id": request_id,
            "event": event, "detail": payload, "created_at": timestamp,
            "training_eligible": False, "production_enabled": False,
        }

    def _get_request(self, db, request_id):
        row = db.execute(
            f"SELECT {', '.join(REQUEST_COLUMNS)} FROM l0_rec_requests "
            "WHERE run_id=? AND request_id=?",
            (self.run_id, request_id),
        ).fetchone()
        if row is None:
            return None
        value = _request_dict(row)
        if db.execute("SELECT 1 FROM l0_rec_abandonments WHERE request_id=?", (request_id,)).fetchone():
            value["status"] = "ABANDONED"
        return value

    def _get_request_by_invocation(self, db, invocation_id):
        row = db.execute(
            f"SELECT {', '.join(REQUEST_COLUMNS)} FROM l0_rec_requests "
            "WHERE run_id=? AND request_invocation_id=?",
            (self.run_id, invocation_id),
        ).fetchone()
        return None if row is None else self._get_request(db, _request_dict(row)["request_id"])

    def _waiting_request_for_node(self, db, task_id, node_id):
        row = db.execute(
            f"SELECT {', '.join(REQUEST_COLUMNS)} FROM l0_rec_requests "
            "WHERE run_id=? AND task_id=? AND node_id=? AND status='WAITING' "
            "AND request_id NOT IN (SELECT request_id FROM l0_rec_abandonments) "
            "ORDER BY created_at, request_id LIMIT 1",
            (self.run_id, task_id, node_id),
        ).fetchone()
        return None if row is None else _request_dict(row)

    def _get_step(self, db, step_id):
        row = db.execute(
            f"SELECT {', '.join(STEP_COLUMNS)} FROM l0_rec_steps "
            "WHERE run_id=? AND step_id=?",
            (self.run_id, step_id),
        ).fetchone()
        return None if row is None else _step_dict(row)

    def _get_step_by_invocation(self, db, invocation_id):
        row = db.execute(
            f"SELECT {', '.join(STEP_COLUMNS)} FROM l0_rec_steps "
            "WHERE run_id=? AND invocation_id=?",
            (self.run_id, invocation_id),
        ).fetchone()
        return None if row is None else _step_dict(row)

    def _steps_for_request(self, db, request_id):
        rows = db.execute(
            f"SELECT {', '.join(STEP_COLUMNS)} FROM l0_rec_steps "
            "WHERE run_id=? AND request_id=? ORDER BY seq",
            (self.run_id, request_id),
        ).fetchall()
        return [_step_dict(row) for row in rows]

    def _get_response(self, db, response_id):
        row = db.execute(
            f"SELECT {', '.join(RESPONSE_COLUMNS)} FROM l0_rec_responses "
            "WHERE run_id=? AND response_id=?",
            (self.run_id, response_id),
        ).fetchone()
        return None if row is None else _response_dict(row)

    def _get_response_by_invocation(self, db, invocation_id):
        row = db.execute(
            f"SELECT {', '.join(RESPONSE_COLUMNS)} FROM l0_rec_responses "
            "WHERE run_id=? AND response_invocation_id=?",
            (self.run_id, invocation_id),
        ).fetchone()
        return None if row is None else _response_dict(row)

    def _response_for_request(self, db, request_id):
        row = db.execute(
            f"SELECT {', '.join(RESPONSE_COLUMNS)} FROM l0_rec_responses "
            "WHERE run_id=? AND request_id=?",
            (self.run_id, request_id),
        ).fetchone()
        return None if row is None else _response_dict(row)

    def _underlying_node(self, task_id, node_id):
        if isinstance(self.queue, L0NodeQueue):
            return NodeQueue.get_node(self.queue, task_id, node_id)
        return self.queue.get_node(task_id, node_id)

    @staticmethod
    def _same_request(existing, *, task_id, node_id, work_item_id,
                      graph_revision, gap_key, description, requested_fact):
        return (
            existing["task_id"] == task_id
            and existing["node_id"] == node_id
            and existing["work_item_id"] == work_item_id
            and existing["graph_revision"] == graph_revision
            and existing["gap_key"] == gap_key
            and existing["description"] == description
            and existing["requested_fact"] == requested_fact
        )

    @staticmethod
    def _same_step(existing, *, request_id, invocation_id, stage, outcome,
                   source_refs, payload, tool_ref, authorization_ref,
                   license, permissions):
        return (
            existing["request_id"] == request_id
            and existing["invocation_id"] == invocation_id
            and existing["stage"] == stage
            and existing["outcome"] == outcome
            and existing["source_refs"] == source_refs
            and existing["payload"] == payload
            and existing["tool_ref"] == tool_ref
            and existing["authorization_ref"] == authorization_ref
            and existing["license"] == license
            and existing["permissions"] == permissions
        )

    @staticmethod
    def _same_response(existing, *, response_invocation_id, request_id, task_id,
                       node_id, work_item_id, graph_revision, facts, source_refs,
                       source_metadata):
        return (
            existing["response_invocation_id"] == response_invocation_id
            and existing["request_id"] == request_id
            and existing["task_id"] == task_id
            and existing["node_id"] == node_id
            and existing["work_item_id"] == work_item_id
            and existing["graph_revision"] == graph_revision
            and existing["facts"] == facts
            and existing["source_refs"] == source_refs
            and existing["source_metadata"] == source_metadata
        )

    def _inherit_source_metadata(self, db, request_id, response_refs):
        wanted = set(response_refs)
        inherited = []
        for step in self._steps_for_request(db, request_id):
            if (step["stage"] != "AUTHORIZED_TOOL"
                    or step["outcome"] != "completed"):
                continue
            for source_ref in step["source_refs"]:
                if source_ref in wanted:
                    inherited.append({
                        "source_ref": source_ref,
                        "license": step["license"],
                        "permissions": step["permissions"],
                    })
        return tuple(inherited)

    def request_gap(self, *, task_id, node_id, work_item_id, graph_revision,
                    gap_key, description, invocation_id, requested_fact=None):
        """Bind a gap to a claimed node work item and put that node in WAITING."""
        for name, value in (
            ("task_id", task_id), ("node_id", node_id),
            ("work_item_id", work_item_id), ("gap_key", gap_key),
            ("description", description), ("invocation_id", invocation_id),
        ):
            _identifier(name, value)
        _positive_int("graph_revision", graph_revision)
        requested_fact = _optional_identifier("requested_fact", requested_fact)

        created = None
        error = None
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = self._get_request_by_invocation(db, invocation_id)
            if existing is not None:
                if self._same_request(
                    existing, task_id=task_id, node_id=node_id,
                    work_item_id=work_item_id, graph_revision=graph_revision,
                    gap_key=gap_key, description=description,
                    requested_fact=requested_fact,
                ):
                    return existing
                event = self._log_event(
                    db, task_id=existing["task_id"], node_id=existing["node_id"],
                    request_id=existing["request_id"], event="L0_REQUEST_CONFLICT",
                    detail={"invocation_id": invocation_id,
                            "incoming_task_id": task_id,
                            "incoming_node_id": node_id},
                )
                error = L0InvocationConflict(
                    "request invocation already recorded with different payload",
                    event_id=event["event_id"], detail=event["detail"],
                )
            else:
                graph = self.graphs._load(db, task_id)
                work_row = self.queue._get_work_row(db, work_item_id)
                work = None if work_row is None else self.queue._work_dict_from_row(work_row)
                waiting = self._waiting_request_for_node(db, task_id, node_id)
                reason = None
                if graph is None:
                    reason = "graph unavailable for task"
                elif graph.revision != graph_revision:
                    reason = "request graph revision is not current"
                elif node_id not in {node.node_id for node in graph.nodes}:
                    reason = "node is not in the current graph"
                elif work is None:
                    reason = "work item does not exist"
                elif (work["task_id"] != task_id or work["node_id"] != node_id):
                    reason = "work item is bound to a different task or node"
                elif work["status"] != "CLAIMED":
                    reason = "work item must be claimed before requesting a gap"
                elif (work["graph_revision"] != graph_revision
                      or work["node_version"] != graph.node_version(node_id)):
                    reason = "work item is stale for the current graph revision"
                elif waiting is not None:
                    reason = "node already has a WAITING L0 request"
                elif gap_key.startswith(L2_GAP_PREFIX) and not self._matches_l2_gap(
                    db, task_id, node_id, work_item_id, graph_revision, gap_key,
                ):
                    reason = "L2 gap is not bound to this claimed work item"
                if reason is not None:
                    event = self._log_event(
                        db, task_id=task_id, node_id=node_id, request_id=None,
                        event="L0_REQUEST_REJECTED",
                        detail={"invocation_id": invocation_id, "work_item_id": work_item_id,
                                "graph_revision": graph_revision, "reason": reason,
                                "existing_request_id": (
                                    waiting["request_id"] if waiting is not None else None
                                )},
                    )
                    error = L0RecoveryError(
                        reason, event_id=event["event_id"], detail=event["detail"],
                    )
                else:
                    now = _utc_now()
                    request_id = "l0-request:" + digest([self.run_id, invocation_id])
                    db.execute(
                        "INSERT INTO l0_rec_requests(request_id,run_id,"
                        "request_invocation_id,task_id,node_id,work_item_id,"
                        "graph_revision,node_version,gap_key,description,"
                        "requested_fact,status,created_at,resolved_at,"
                        "training_eligible,production_enabled) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (request_id, self.run_id, invocation_id, task_id, node_id,
                         work_item_id, graph_revision, graph.node_version(node_id),
                         gap_key, description, requested_fact, "WAITING", now,
                         None, 0, 0),
                    )
                    created = self._get_request(db, request_id)
        if error is not None:
            raise error
        if created is None:
            return None

        try:
            self.queue.fail(
                work_item_id, error=f"L0_WAITING:{created['request_id']}",
                retryable=True,
            )
        except Exception as exc:
            with closing(self.store.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "DELETE FROM l0_rec_requests WHERE run_id=? AND request_id=?",
                    (self.run_id, created["request_id"]),
                )
                self._log_event(
                    db, task_id=task_id, node_id=node_id,
                    request_id=created["request_id"], event="L0_REQUEST_REJECTED",
                    detail={"invocation_id": invocation_id, "reason": "queue hold failed",
                            "error": str(exc)},
                )
            raise L0RecoveryError(
                f"unable to hold work item for L0 recovery: {exc}",
            ) from exc

        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._log_event(
                db, task_id=task_id, node_id=node_id,
                request_id=created["request_id"], event="L0_GAP_REQUESTED",
                detail={"invocation_id": invocation_id,
                        "work_item_id": work_item_id,
                        "graph_revision": graph_revision,
                        "node_version": created["node_version"],
                        "gap_key": gap_key, "requested_fact": requested_fact},
            )
        return self.get_request(created["request_id"])

    def _matches_l2_gap(self, db, task_id, node_id, work_item_id, revision, gap_key):
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='l2_reason_submissions'"
        ).fetchone() is None:
            return False
        return db.execute(
            "SELECT 1 FROM l2_reason_submissions "
            "WHERE run_id=? AND task_id=? AND node_id=? "
            "AND json_extract(receipt, '$.request.request_id')=? "
            "AND json_extract(receipt, '$.request.work_item_id')=? "
            "AND json_extract(receipt, '$.request.revision')=? "
            "AND json_extract(receipt, '$.request.round_work_item_id') IS NOT NULL",
            (self.run_id, task_id, node_id, gap_key, work_item_id, revision),
        ).fetchone() is not None

    @staticmethod
    def _prepare_step(*, stage, outcome, source_refs, payload, tool_ref,
                      authorization_ref, license, permissions, allow_empty_source):
        if stage not in _STAGE_RANK:
            raise ValueError("unknown query stage")
        outcome = _identifier("outcome", outcome)
        refs = _source_refs(source_refs, allow_empty=allow_empty_source)
        payload_value = _json_value("payload", {} if payload is None else payload)
        if not isinstance(payload_value, dict):
            raise ValueError("step payload must be an object")
        tool_ref = _optional_identifier("tool_ref", tool_ref)
        authorization_ref = _optional_identifier("authorization_ref", authorization_ref)
        license_value = _json_value("license", license)
        permissions_value = _json_value("permissions", permissions)
        if stage == "PROJECT_ARTIFACT":
            if outcome not in _ARTIFACT_OUTCOMES:
                raise ValueError("artifact lookup outcome must be found or not_found")
            if tool_ref is not None or authorization_ref is not None or (
                license_value is not None or permissions_value is not None
            ):
                raise ValueError("tool fields are only valid for AUTHORIZED_TOOL")
            artifact_refs = payload_value.get("artifact_refs", [])
            if outcome == "found":
                if not isinstance(artifact_refs, list) or not artifact_refs:
                    raise ValueError("found project artifact lookup requires artifact_refs")
                _source_refs(artifact_refs)
            else:
                if artifact_refs:
                    raise ValueError(
                        "not_found project artifact lookup forbids artifact_refs"
                    )
                reason_value = payload_value.get("reason")
                if reason_value is not None and reason_value not in ("absent", "conflict"):
                    raise ValueError(
                        "project artifact not_found reason must be absent or conflict"
                    )
        elif stage == "AUTHORIZED_TOOL":
            if outcome not in _TOOL_OUTCOMES:
                raise ValueError("tool outcome must be completed, unavailable, denied or error")
            if tool_ref is None:
                raise ValueError("AUTHORIZED_TOOL requires tool_ref")
            if authorization_ref is None:
                raise ValueError("AUTHORIZED_TOOL requires authorization_ref")
        else:
            if outcome != "asked":
                raise ValueError("ASK_USER outcome must be asked")
            _identifier("question", payload_value.get("question"))
            if payload_value.get("question_ref") is not None:
                _optional_identifier("question_ref", payload_value["question_ref"])
            if tool_ref is not None or authorization_ref is not None or (
                license_value is not None or permissions_value is not None
            ):
                raise ValueError("tool fields are only valid for AUTHORIZED_TOOL")
        return {
            "stage": stage, "outcome": outcome, "source_refs": refs,
            "payload": payload_value, "tool_ref": tool_ref,
            "authorization_ref": authorization_ref, "license": license_value,
            "permissions": permissions_value,
        }

    def _record_step(self, *, request_id, invocation_id, stage, outcome,
                     source_refs, payload, tool_ref=None, authorization_ref=None,
                     license=None, permissions=None, allow_empty_source=False):
        _identifier("request_id", request_id)
        _identifier("invocation_id", invocation_id)
        value = None
        error = None
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            request = self._get_request(db, request_id)
            if request is None:
                error = KeyError(request_id)
            else:
                task_id, node_id = request["task_id"], request["node_id"]
                now = _utc_now()
                try:
                    prepared = self._prepare_step(
                        stage=stage, outcome=outcome, source_refs=source_refs,
                        payload=payload, tool_ref=tool_ref,
                        authorization_ref=authorization_ref, license=license,
                        permissions=permissions, allow_empty_source=allow_empty_source,
                    )
                except ValueError as exc:
                    event = self._log_event(
                        db, task_id=task_id, node_id=node_id, request_id=request_id,
                        event="L0_STEP_REJECTED",
                        detail={"invocation_id": invocation_id, "stage": stage,
                                "reason": str(exc)}, now=now,
                    )
                    error = L0RecoveryError(
                        str(exc), event_id=event["event_id"], detail=event["detail"],
                    )
                else:
                    existing = self._get_step_by_invocation(db, invocation_id)
                    if existing is not None:
                        if self._same_step(
                            existing, request_id=request_id, invocation_id=invocation_id,
                            **prepared,
                        ):
                            value = existing
                        else:
                            event = self._log_event(
                                db, task_id=task_id, node_id=node_id, request_id=request_id,
                                event="L0_STEP_CONFLICT",
                                detail={"invocation_id": invocation_id,
                                        "existing_step_id": existing["step_id"],
                                        "incoming_stage": stage}, now=now,
                            )
                            error = L0InvocationConflict(
                                "step invocation already recorded with different payload",
                                event_id=event["event_id"], detail=event["detail"],
                            )
                    elif request["status"] != "WAITING":
                        event = self._log_event(
                            db, task_id=task_id, node_id=node_id, request_id=request_id,
                            event="L0_STEP_REJECTED",
                            detail={"invocation_id": invocation_id, "stage": stage,
                                    "reason": "request is not WAITING"}, now=now,
                        )
                        error = L0RecoveryError(
                            "request is not WAITING", event_id=event["event_id"],
                            detail=event["detail"],
                        )
                    else:
                        value, error = self._append_step_in_tx(
                            db, request=request, invocation_id=invocation_id,
                            prepared=prepared, allow_empty_source=allow_empty_source,
                            now=now,
                        )
        if error is not None:
            raise error
        return value

    def _append_step_in_tx(self, db, *, request, invocation_id, prepared,
                           allow_empty_source, now):
        task_id, node_id = request["task_id"], request["node_id"]
        request_id = request["request_id"]
        graph = self.graphs.load(task_id)
        if (graph is None or graph.revision != request["graph_revision"]
                or graph.node_version(node_id) != request["node_version"]):
            event = self._log_event(
                db, task_id=task_id, node_id=node_id, request_id=request_id,
                event="L0_STEP_REJECTED",
                detail={"invocation_id": invocation_id,
                        "stage": prepared["stage"],
                        "reason": "request graph revision or node version is stale"},
                now=now,
            )
            return None, L0RecoveryError(
                "request graph revision or node version is stale",
                event_id=event["event_id"], detail=event["detail"],
            )
        steps = self._steps_for_request(db, request_id)
        prior_stages = [item["stage"] for item in steps]
        stage = prepared["stage"]
        required = _PREREQUISITES[stage]
        missing = [item for item in required if item not in prior_stages]
        max_rank = max((_STAGE_RANK[item] for item in prior_stages), default=-1)
        if _STAGE_RANK[stage] < max_rank:
            reason = "query order regression"
        elif missing:
            reason = f"query order requires {' and '.join(missing)} before {stage}"
        else:
            reason = None
        if reason is not None:
            event = self._log_event(
                db, task_id=task_id, node_id=node_id, request_id=request_id,
                event="L0_QUERY_ORDER_REJECTED",
                detail={"invocation_id": invocation_id, "stage": stage,
                        "required_stages": list(required),
                        "missing_stages": missing,
                        "completed_stages": prior_stages, "reason": reason},
                now=now,
            )
            return None, L0QueryOrderRejected(
                reason, event_id=event["event_id"], detail=event["detail"],
            )
        if stage == "PROJECT_ARTIFACT" and "PROJECT_ARTIFACT" in prior_stages:
            event = self._log_event(
                db, task_id=task_id, node_id=node_id, request_id=request_id,
                event="L0_STEP_REJECTED",
                detail={"invocation_id": invocation_id, "stage": stage,
                        "reason": "project artifact lookup is recorded once per request"},
                now=now,
            )
            return None, L0RecoveryError(
                "project artifact lookup is recorded once per request",
                event_id=event["event_id"], detail=event["detail"],
            )
        if stage == "ASK_USER" and "ASK_USER" in prior_stages:
            event = self._log_event(
                db, task_id=task_id, node_id=node_id, request_id=request_id,
                event="L0_STEP_REJECTED",
                detail={"invocation_id": invocation_id, "stage": stage,
                        "reason": "a clarification is already recorded for this request"},
                now=now,
            )
            return None, L0RecoveryError(
                "a clarification is already recorded for this request",
                event_id=event["event_id"], detail=event["detail"],
            )

        refs = prepared["source_refs"]
        if not refs and allow_empty_source:
            refs = tuple(dict.fromkeys(
                ref for item in steps for ref in item["source_refs"]
            ))
        if not refs:
            event = self._log_event(
                db, task_id=task_id, node_id=node_id, request_id=request_id,
                event="L0_STEP_REJECTED",
                detail={"invocation_id": invocation_id, "stage": stage,
                        "reason": "source_refs must be nonempty"},
                now=now,
            )
            return None, L0RecoveryError(
                "source_refs must be nonempty", event_id=event["event_id"],
                detail=event["detail"],
            )

        seq = max((item["seq"] for item in steps), default=0) + 1
        license_raw = (None if prepared["license"] is None
                       else canonical(prepared["license"]))
        permissions_raw = (None if prepared["permissions"] is None
                           else canonical(prepared["permissions"]))
        cursor = db.execute(
            "INSERT INTO l0_rec_steps(run_id,request_id,invocation_id,task_id,"
            "node_id,graph_revision,seq,stage,outcome,source_refs,payload,"
            "tool_ref,authorization_ref,license,permissions,created_at,"
            "training_eligible,production_enabled) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,0)",
            (self.run_id, request_id, invocation_id, task_id, node_id,
             request["graph_revision"], seq, stage, prepared["outcome"],
             canonical(list(refs)), canonical(prepared["payload"]),
             prepared["tool_ref"], prepared["authorization_ref"],
             license_raw, permissions_raw, now),
        )
        step = self._get_step(db, cursor.lastrowid)
        self._log_event(
            db, task_id=task_id, node_id=node_id, request_id=request_id,
            event="L0_STEP_RECORDED",
            detail={"step_id": step["step_id"], "seq": seq, "stage": stage,
                    "outcome": step["outcome"],
                    "source_refs": list(step["source_refs"]),
                    "tool_ref": step["tool_ref"],
                    "authorization_ref": step["authorization_ref"],
                    "license": step["license"],
                    "permissions": step["permissions"]},
            now=now,
        )
        return step, None

    def record_project_artifact_lookup(self, request_id, *, invocation_id, outcome,
                                       source_refs, artifact_refs=(), payload=None):
        """Record the mandatory first lookup of effective project artifacts."""
        if payload is None:
            base = {}
        elif isinstance(payload, dict):
            base = dict(payload)
        else:
            raise ValueError("artifact lookup payload must be an object")
        base["artifact_refs"] = list(_source_refs(
            artifact_refs, allow_empty=True,
        ))
        return self._record_step(
            request_id=request_id, invocation_id=invocation_id,
            stage="PROJECT_ARTIFACT", outcome=outcome,
            source_refs=source_refs, payload=base,
        )

    def record_authorized_tool_result(self, request_id, *, invocation_id, tool_ref,
                                      authorization_ref, source_refs,
                                      outcome="completed", result=None, license=None,
                                      permissions=None):
        """Record a synthetic authorized-tool result without granting rights."""
        return self._record_step(
            request_id=request_id, invocation_id=invocation_id,
            stage="AUTHORIZED_TOOL", outcome=outcome, source_refs=source_refs,
            payload={"result": result}, tool_ref=tool_ref,
            authorization_ref=authorization_ref, license=license,
            permissions=permissions,
        )

    def ask_user(self, request_id, *, invocation_id, question, source_refs=None,
                 question_ref=None):
        """Record ASK_USER only after artifact lookup and an authorized tool step."""
        payload = {"question": question}
        if question_ref is not None:
            payload["question_ref"] = question_ref
        return self._record_step(
            request_id=request_id, invocation_id=invocation_id,
            stage="ASK_USER", outcome="asked", source_refs=source_refs,
            payload=payload, allow_empty_source=True,
        )

    def _record_rejection(self, db, request, *, invocation_id, event, reason,
                          detail=None, error_type=L0RecoveryError):
        payload = {"invocation_id": invocation_id, "reason": reason}
        if detail:
            payload.update(detail)
        event_row = self._log_event(
            db, task_id=request["task_id"], node_id=request["node_id"],
            request_id=request["request_id"], event=event, detail=payload,
        )
        return error_type(reason, event_id=event_row["event_id"],
                          detail=event_row["detail"])

    def _response_payload(self, db, request, *, facts, source_refs,
                          source_metadata, extra):
        if extra:
            fields = sorted(extra)
            forbidden = [key for key in fields if _is_forbidden_key(key)]
            reason = ("forbidden conclusion/answer field" if forbidden
                      else "unknown response field")
            raise ValueError(reason)
        facts_value = _normalise_facts(facts)
        refs_value = _source_refs(source_refs)
        metadata_value = _normalise_source_metadata(source_metadata)
        steps = self._steps_for_request(db, request["request_id"])
        usable_steps = [
            step for step in steps
            if ((step["stage"] == "PROJECT_ARTIFACT" and step["outcome"] == "found")
                or (step["stage"] == "AUTHORIZED_TOOL" and step["outcome"] == "completed"))
        ]
        disallowed_refs = {
            ref for step in steps
            if (step["stage"] == "AUTHORIZED_TOOL"
                and step["outcome"] != "completed")
            for ref in step["source_refs"]
        }
        step_refs = {
            ref for step in steps for ref in step["source_refs"]
        } - disallowed_refs
        reply_only_refs = set(refs_value) - step_refs
        has_clarification = any(step["stage"] == "ASK_USER" for step in steps)
        if reply_only_refs & disallowed_refs:
            raise ValueError(
                "response source_refs must come from successful recorded investigation steps"
            )
        if reply_only_refs and not has_clarification:
            raise ValueError(
                "response source_refs must come from recorded investigation steps"
            )
        requested_fact = request["requested_fact"]
        if requested_fact is not None:
            if set(facts_value) != {requested_fact}:
                raise ValueError("facts must contain exactly the requested fact")
            for step in usable_steps:
                payload = step["payload"]
                for container_key in ("facts", "result"):
                    observed = payload.get(container_key)
                    if (isinstance(observed, dict)
                            and requested_fact in observed
                            and canonical(facts_value[requested_fact])
                            != canonical(observed[requested_fact])):
                        raise ValueError(
                            "fact value does not match the recorded observation"
                        )
        else:
            for step in usable_steps:
                payload = step["payload"]
                for container_key in ("facts", "result"):
                    observed = payload.get(container_key)
                    if not isinstance(observed, dict):
                        continue
                    for name, value in facts_value.items():
                        if (name in observed
                                and canonical(value) != canonical(observed[name])):
                            raise ValueError(
                                "fact value does not match the recorded observation"
                            )
        inherited = self._inherit_source_metadata(db, request["request_id"], refs_value)
        inherited_by_ref = {}
        for entry in inherited:
            inherited_by_ref.setdefault(entry["source_ref"], []).append(entry)
        if metadata_value is None:
            metadata_value = tuple(inherited)
        else:
            meta_refs = {item["source_ref"] for item in metadata_value}
            if not meta_refs.issubset(set(refs_value)):
                raise ValueError(
                    "source_metadata must reference response source_refs"
                )
            seen = set()
            for index, item in enumerate(metadata_value):
                unknown = set(item) - {"source_ref", "license", "permissions"}
                if unknown:
                    raise ValueError(
                        "source_metadata[%d] has unknown fields: %s"
                        % (index, sorted(unknown))
                    )
                ref = item["source_ref"]
                if ref in seen:
                    raise ValueError("source_metadata contains duplicate source_ref")
                seen.add(ref)
                if ref in inherited_by_ref:
                    normalized = {
                        "source_ref": ref,
                        "license": item.get("license"),
                        "permissions": item.get("permissions"),
                    }
                    if not any(
                        canonical(normalized) == canonical(entry)
                        for entry in inherited_by_ref[ref]
                    ):
                        raise ValueError(
                            "source_metadata must inherit tool license/permissions unchanged"
                        )
                elif ref in reply_only_refs and has_clarification:
                    continue
                elif (item.get("license") is not None
                      or item.get("permissions") is not None):
                    raise ValueError(
                        "source_metadata must match the recorded source metadata"
                    )
            for entry in inherited:
                if not any(
                    item["source_ref"] == entry["source_ref"]
                    and item.get("license") == entry["license"]
                    and item.get("permissions") == entry["permissions"]
                    for item in metadata_value
                ):
                    raise ValueError(
                        "source_metadata must inherit tool license/permissions unchanged"
                    )
        return {
            "facts": facts_value,
            "source_refs": refs_value,
            "source_metadata": metadata_value,
        }

    def _validate_response(self, *, request_id, invocation_id, task_id, node_id,
                           work_item_id, graph_revision, facts, source_refs,
                           source_metadata, extra):
        value = None
        error = None
        ready = None
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            request = self._get_request(db, request_id)
            if request is None:
                return None, KeyError(request_id), None
            if task_id != request["task_id"]:
                error = self._record_rejection(
                    db, request, invocation_id=invocation_id,
                    event="L0_WAKE_REJECTED_TASK_MISMATCH",
                    reason="response task_id does not match request",
                    detail={"request_task_id": request["task_id"],
                            "response_task_id": task_id},
                    error_type=L0WakeRejected,
                )
                return None, error, None
            if node_id != request["node_id"]:
                error = self._record_rejection(
                    db, request, invocation_id=invocation_id,
                    event="L0_WAKE_REJECTED_NODE_MISMATCH",
                    reason="response node_id does not match request",
                    detail={"request_node_id": request["node_id"],
                            "response_node_id": node_id},
                    error_type=L0WakeRejected,
                )
                return None, error, None
            if work_item_id != request["work_item_id"]:
                error = self._record_rejection(
                    db, request, invocation_id=invocation_id,
                    event="L0_WAKE_REJECTED_WORK_ITEM_MISMATCH",
                    reason="response work_item_id does not match request",
                    detail={"request_work_item_id": request["work_item_id"],
                            "response_work_item_id": work_item_id},
                    error_type=L0WakeRejected,
                )
                return None, error, None

            existing = self._get_response_by_invocation(db, invocation_id)
            if existing is not None:
                try:
                    payload = self._response_payload(
                        db, request, facts=facts, source_refs=source_refs,
                        source_metadata=source_metadata, extra=extra,
                    )
                except ValueError as exc:
                    error = self._record_rejection(
                        db, request, invocation_id=invocation_id,
                        event="L0_RESPONSE_REJECTED", reason=str(exc),
                        error_type=L0ResponseRejected,
                    )
                else:
                    if self._same_response(
                        existing, response_invocation_id=invocation_id,
                        request_id=request_id, task_id=task_id, node_id=node_id,
                        work_item_id=work_item_id, graph_revision=graph_revision,
                        facts=payload["facts"], source_refs=payload["source_refs"],
                        source_metadata=payload["source_metadata"],
                    ):
                        value = existing
                    else:
                        error = self._record_rejection(
                            db, request, invocation_id=invocation_id,
                            event="L0_RESPONSE_CONFLICT",
                            reason="response invocation already recorded with different payload",
                            detail={"existing_response_id": existing["response_id"]},
                            error_type=L0InvocationConflict,
                        )
                return value, error, None

            if request["status"] != "WAITING":
                error = self._record_rejection(
                    db, request, invocation_id=invocation_id,
                    event="L0_WAKE_REJECTED_ALREADY_RESOLVED",
                    reason="request is not WAITING; response already settled",
                    error_type=L0WakeRejected,
                )
                return None, error, None
            graph = self.graphs.load(request["task_id"])
            if (graph_revision != request["graph_revision"]
                    or graph is None
                    or graph.revision != request["graph_revision"]
                    or graph.node_version(request["node_id"])
                    != request["node_version"]):
                error = self._record_rejection(
                    db, request, invocation_id=invocation_id,
                    event="L0_WAKE_REJECTED_STALE_REVISION",
                    reason="response or request graph revision is stale",
                    detail={"request_graph_revision": request["graph_revision"],
                            "response_graph_revision": graph_revision,
                            "current_graph_revision": (
                                graph.revision if graph is not None else None
                            )},
                    error_type=L0WakeRejected,
                )
                return None, error, None

            steps = self._steps_for_request(db, request_id)
            if not any(item["stage"] == "PROJECT_ARTIFACT" for item in steps):
                error = self._record_rejection(
                    db, request, invocation_id=invocation_id,
                    event="L0_RESPONSE_REJECTED",
                    reason="project artifact lookup required before response",
                    error_type=L0ResponseRejected,
                )
            else:
                try:
                    payload = self._response_payload(
                        db, request, facts=facts, source_refs=source_refs,
                        source_metadata=source_metadata, extra=extra,
                    )
                except ValueError as exc:
                    error = self._record_rejection(
                        db, request, invocation_id=invocation_id,
                        event="L0_RESPONSE_REJECTED", reason=str(exc),
                        error_type=L0ResponseRejected,
                    )
                else:
                    ready = {
                        "request": request, "facts": payload["facts"],
                        "source_refs": payload["source_refs"],
                        "source_metadata": payload["source_metadata"],
                    }
        if error is not None:
            return None, error, None
        return value, None, ready

    def _reject_wake_outside_tx(self, request, *, invocation_id, event, reason,
                                detail=None):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._record_rejection(
                db, request, invocation_id=invocation_id, event=event,
                reason=reason, detail=detail, error_type=L0WakeRejected,
            )

    def respond(self, request_id, *, invocation_id, task_id, node_id,
                work_item_id, graph_revision, facts, source_refs,
                source_metadata=None, **extra):
        """Validate a factual response and wake only the exact bound request."""
        for name, value in (
            ("request_id", request_id), ("invocation_id", invocation_id),
            ("task_id", task_id), ("node_id", node_id),
            ("work_item_id", work_item_id),
        ):
            _identifier(name, value)
        _positive_int("graph_revision", graph_revision)

        existing, error, ready = self._validate_response(
            request_id=request_id, invocation_id=invocation_id, task_id=task_id,
            node_id=node_id, work_item_id=work_item_id,
            graph_revision=graph_revision, facts=facts,
            source_refs=source_refs, source_metadata=source_metadata,
            extra=extra,
        )
        if error is not None:
            raise error
        if existing is not None:
            return existing

        request = ready["request"]
        bound_task, bound_node = request["task_id"], request["node_id"]
        work = self.queue.get(work_item_id)
        if (work is None or work["task_id"] != bound_task
                or work["node_id"] != bound_node):
            raise self._reject_wake_outside_tx(
                request, invocation_id=invocation_id,
                event="L0_WAKE_REJECTED_WORK_ITEM_MISMATCH",
                reason="bound work item is missing or does not match request",
            )
        node = self._underlying_node(bound_task, bound_node)
        if work["status"] == "CLAIMED" and node is not None and node["status"] == "CLAIMED":
            try:
                self.queue.fail(
                    work_item_id, error=f"L0_WAITING:{request_id}", retryable=True,
                )
            except ValueError as exc:
                raise self._reject_wake_outside_tx(
                    request, invocation_id=invocation_id,
                    event="L0_WAKE_REJECTED_QUEUE_STATE",
                    reason="unable to hold work item before wake",
                    detail={"error": str(exc)},
                ) from exc
            work = self.queue.get(work_item_id)
            node = self._underlying_node(bound_task, bound_node)
        if work is None or work["status"] != "FAILED_RETRYABLE" or node is None:
            raise self._reject_wake_outside_tx(
                request, invocation_id=invocation_id,
                event="L0_WAKE_REJECTED_QUEUE_STATE",
                reason="bound work item is not in the L0 retryable hold",
                detail={"work_status": None if work is None else work["status"],
                        "node_status": None if node is None else node["status"]},
            )
        if node["status"] == "FAILED_RETRYABLE":
            try:
                self.queue.retry(work_item_id)
            except ValueError as exc:
                raise self._reject_wake_outside_tx(
                    request, invocation_id=invocation_id,
                    event="L0_WAKE_REJECTED_QUEUE_STATE",
                    reason="queue retry rejected the L0 wake",
                    detail={"error": str(exc)},
                ) from exc
        elif node["status"] != "READY":
            raise self._reject_wake_outside_tx(
                request, invocation_id=invocation_id,
                event="L0_WAKE_REJECTED_QUEUE_STATE",
                reason="node is not in a wakeable L0 state",
                detail={"node_status": node["status"]},
            )

        value = None
        error = None
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._get_request(db, request_id)
            existing = self._get_response_by_invocation(db, invocation_id)
            if current is None:
                error = KeyError(request_id)
            elif existing is not None:
                if self._same_response(
                    existing, response_invocation_id=invocation_id,
                    request_id=request_id, task_id=task_id, node_id=node_id,
                    work_item_id=work_item_id, graph_revision=graph_revision,
                    facts=ready["facts"], source_refs=ready["source_refs"],
                    source_metadata=ready["source_metadata"],
                ):
                    value = existing
                else:
                    error = self._record_rejection(
                        db, current, invocation_id=invocation_id,
                        event="L0_RESPONSE_CONFLICT",
                        reason="response invocation already recorded with different payload",
                        error_type=L0InvocationConflict,
                    )
            elif current["status"] != "WAITING":
                error = self._record_rejection(
                    db, current, invocation_id=invocation_id,
                    event="L0_WAKE_REJECTED_ALREADY_RESOLVED",
                    reason="request is not WAITING; response already settled",
                    error_type=L0WakeRejected,
                )
            else:
                value = self._accept_response(
                    db, current, invocation_id=invocation_id, payload=ready, detail={},
                )
        if error is not None:
            raise error
        return value

    def _accept_response(self, db, request, *, invocation_id, payload, detail):
        request_id, task_id, node_id, work_item_id, graph_revision = (
            request[key] for key in ("request_id", "task_id", "node_id", "work_item_id", "graph_revision")
        )
        now = _utc_now()
        response_id = "l0-response:" + digest([self.run_id, invocation_id])
        db.execute(
            "INSERT INTO l0_rec_responses(response_id,run_id,"
            "response_invocation_id,request_id,task_id,node_id,"
            "work_item_id,graph_revision,response_kind,facts,source_refs,"
            "source_metadata,created_at,training_eligible,production_enabled) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,0,0)",
            (response_id, self.run_id, invocation_id, request_id,
             task_id, node_id, work_item_id, graph_revision, "fact",
             canonical(payload["facts"]),
             canonical(list(payload["source_refs"])),
             canonical(list(payload["source_metadata"])), now),
        )
        db.execute(
            "UPDATE l0_rec_requests SET status='WOKEN', resolved_at=? "
            "WHERE run_id=? AND request_id=? AND status='WAITING'",
            (now, self.run_id, request_id),
        )
        self._log_event(
            db, task_id=task_id, node_id=node_id, request_id=request_id,
            event="L0_WAKE_ACCEPTED",
            detail={"response_id": response_id,
                    "invocation_id": invocation_id, "woke": True,
                    "work_item_id": work_item_id,
                    "graph_revision": graph_revision, **detail}, now=now,
        )
        return self._get_response_by_invocation(db, invocation_id)

    def _wake_reviewed(self, request, *, invocation_id, facts, source_refs,
                       source_metadata, detail):
        """Wake an externally reviewed answer and persist it in one transaction."""
        _identifier("invocation_id", invocation_id)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._get_request(db, request["request_id"])
            graph = self.graphs._load(db, request["task_id"])
            if current != request or current["status"] != "WAITING":
                raise ValueError("clarification is already settled")
            if (graph.revision != current["graph_revision"]
                    or graph.node_version(current["node_id"]) != current["node_version"]):
                raise ValueError("clarification revision is stale")
            if self._get_response_by_invocation(db, invocation_id) is not None:
                raise ValueError("clarification response invocation is already recorded")
            row = self.queue._get_work_row(db, current["work_item_id"])
            work = self.queue._work_dict_from_row(row) if row is not None else None
            if (work is None or any(work[key] != current[key] for key in (
                    "task_id", "node_id", "graph_revision", "node_version"))):
                raise ValueError("clarification work binding is stale")
            if not any(step["stage"] == "ASK_USER"
                       for step in self._steps_for_request(db, current["request_id"])):
                raise ValueError("request has no pending user clarification")
            payload = self._response_payload(
                db, current, facts=facts, source_refs=source_refs,
                source_metadata=source_metadata, extra={},
            )
            self.queue._retry_in_tx(db, current["work_item_id"])
            return self._accept_response(
                db, current, invocation_id=invocation_id, payload=payload, detail=detail,
            )

    def abandon(self, request_id, *, reason, retry):
        """Settle an unanswered request without manufacturing a factual response."""
        _identifier("reason", reason)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            request = self._get_request(db, request_id)
            if request is None or request["status"] != "WAITING":
                raise ValueError("only a waiting request may be abandoned")
            now = _utc_now()
            db.execute("INSERT INTO l0_rec_abandonments VALUES (?,?,?)", (request_id, reason, now))
            self._log_event(db, task_id=request["task_id"], node_id=request["node_id"],
                            request_id=request_id, event="L0_ABANDONED", detail={"reason": reason})
        task_id, node_id = request["task_id"], request["node_id"]
        self.queue.sync(task_id)
        work = self.queue.get(request["work_item_id"])
        node = self.queue.get_node(task_id, node_id)
        if (work["status"] == "FAILED_RETRYABLE" and node["status"] == "FAILED_RETRYABLE"
                and work["node_version"] == node["node_version"]):
            if retry:
                try:
                    self.queue.retry(work["work_item_id"])
                except ValueError as exc:
                    # A retry that the queue rejects (for example exhausted claim
                    # budget) must not leave a half-settled FAILED_RETRYABLE node.
                    terminal_reason = (
                        f"L0 abandoned without retry: {reason} ({exc})"
                    )
                    self.queue.finalize_failure(
                        work["work_item_id"], error=terminal_reason,
                    )
                    with closing(self.store.connect()) as db, db:
                        db.execute("BEGIN IMMEDIATE")
                        self._log_event(
                            db, task_id=task_id, node_id=node_id,
                            request_id=request_id, event="L0_RETRY_BLOCKED",
                            detail={"reason": reason, "error": str(exc),
                                    "terminal": True},
                        )
            else:
                self.queue.finalize_failure(work["work_item_id"], error=reason)

    def get_request(self, request_id):
        _identifier("request_id", request_id)
        with closing(self.store.connect()) as db:
            return self._get_request(db, request_id)

    def get_request_by_invocation(self, invocation_id):
        _identifier("invocation_id", invocation_id)
        with closing(self.store.connect()) as db:
            return self._get_request_by_invocation(db, invocation_id)

    def get_response(self, response_id):
        _identifier("response_id", response_id)
        with closing(self.store.connect()) as db:
            return self._get_response(db, response_id)

    def get_response_by_invocation(self, invocation_id):
        _identifier("invocation_id", invocation_id)
        with closing(self.store.connect()) as db:
            return self._get_response_by_invocation(db, invocation_id)

    def response_for_request(self, request_id):
        _identifier("request_id", request_id)
        with closing(self.store.connect()) as db:
            return self._response_for_request(db, request_id)

    def steps(self, request_id):
        _identifier("request_id", request_id)
        with closing(self.store.connect()) as db:
            if self._get_request(db, request_id) is None:
                raise KeyError(request_id)
            return self._steps_for_request(db, request_id)

    def pending_requests(self, task_id=None):
        if task_id is not None:
            _identifier("task_id", task_id)
        query = (
            f"SELECT {', '.join(REQUEST_COLUMNS)} FROM l0_rec_requests "
            "WHERE run_id=? AND status='WAITING' "
            "AND request_id NOT IN (SELECT request_id FROM l0_rec_abandonments)"
        )
        args = [self.run_id]
        if task_id is not None:
            query += " AND task_id=?"
            args.append(task_id)
        query += " ORDER BY task_id, node_id, created_at, request_id"
        with closing(self.store.connect()) as db:
            rows = db.execute(query, args).fetchall()
        return [_request_dict(row) for row in rows]

    def events(self, task_id=None, *, node_id=None, request_id=None):
        if task_id is not None:
            _identifier("task_id", task_id)
        if node_id is not None:
            _identifier("node_id", node_id)
        if request_id is not None:
            _identifier("request_id", request_id)
        query = (
            f"SELECT {', '.join(EVENT_COLUMNS)} FROM l0_rec_events "
            "WHERE run_id=?"
        )
        args = [self.run_id]
        for field, value in (
            ("task_id", task_id), ("node_id", node_id), ("request_id", request_id),
        ):
            if value is not None:
                query += f" AND {field}=?"
                args.append(value)
        query += " ORDER BY event_id"
        with closing(self.store.connect()) as db:
            rows = db.execute(query, args).fetchall()
        return [_event_dict(row) for row in rows]

    def node_state(self, task_id, node_id):
        """Return the node queue view with pending L0 requests projected as WAITING."""
        _identifier("task_id", task_id)
        _identifier("node_id", node_id)
        item = self.queue.get_node(task_id, node_id)
        if item is None:
            return None
        with closing(self.store.connect()) as db:
            waiting = self._waiting_request_for_node(db, task_id, node_id)
        if waiting is not None:
            item = dict(item)
            item["status"] = "WAITING"
            item["reason"] = "L0_RECOVERY"
            item["l0_request_id"] = waiting["request_id"]
        return item


__all__ = [
    "DEFAULT_L2_GAP_FACT",
    "L0InvocationConflict",
    "L0NodeQueue",
    "L0QueryOrderRejected",
    "L0Recovery",
    "L0RecoveryError",
    "L0ResponseRejected",
    "L0WakeRejected",
    "QUERY_STAGES",
    "l2_gap_requested_fact",
]
