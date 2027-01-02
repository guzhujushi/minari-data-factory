"""Append-only multi-round work items on node identity and graph versions.

Each round is one independent Work Item.  Round history is immutable and
append-only; later rounds must cite a real prior validator/feedback, gap,
decomposition change, or independent failure.  Root invocation/token budgets
are cumulative, children inherit the remaining budget, and repeated
no-progress rounds stop explicitly.  This module never calls a model and keeps
training eligibility and production permissions closed.
"""

from __future__ import annotations

import json
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import ClassVar

from .common.schema import canonical, digest
from .common.storage import safe
from .node_graph import NodeGraphStore


ROUND_CHANGE_KINDS = (
    "feedback", "gap", "decomposition_change", "independent_failure",
)
NODE_STATUSES = ("ACTIVE", "STOPPED_NO_PROGRESS", "STOPPED_BUDGET")
TASK_STATUSES = ("ACTIVE", "STOPPED_BUDGET")


@dataclass(frozen=True)
class RoundBudget:
    """Persisted task budget and per-node round/no-progress limits."""

    max_invocations: int
    max_tokens: int
    max_node_rounds: int
    max_no_progress_rounds: int

    def __post_init__(self):
        for name in ("max_invocations", "max_tokens"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        for name in ("max_node_rounds", "max_no_progress_rounds"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")


DEFAULT_BUDGET = RoundBudget(
    max_invocations=32,
    max_tokens=200_000,
    max_node_rounds=8,
    max_no_progress_rounds=3,
)


class RoundError(ValueError):
    """Base error for rejected round operations, with stable event metadata."""

    def __init__(self, message, *, event_id=None, detail=None):
        super().__init__(message)
        self.event_id = event_id
        self.detail = detail


class RoundBudgetExceeded(RoundError):
    """A root, node, or inherited budget rejected the round."""


class RoundStopped(RoundError):
    """A terminal node state rejected further rounds."""


class RoundInvocationConflict(RoundError):
    """An invocation ID was replayed with a different payload."""


class RoundCauseRejected(RoundError):
    """Round two or later lacks a valid explicit change cause."""


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _identifier(name, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


def _optional_identifier(name, value):
    return None if value is None else _identifier(name, value)


def _refs(name, values):
    if isinstance(values, str):
        raise ValueError(f"{name} must be a collection of references")
    try:
        items = tuple(values)
    except TypeError as error:
        raise ValueError(f"{name} must be a collection of references") from error
    if not items:
        raise ValueError(f"{name} must contain at least one reference")
    if any(not isinstance(item, str) or not item.strip() for item in items):
        raise ValueError(f"{name} must contain nonempty strings")
    if len(set(items)) != len(items):
        raise ValueError(f"{name} contains duplicate references")
    result = tuple(sorted(items))
    safe({name: list(result)})
    return result


TASK_COLUMNS = (
    "run_id", "task_id", "max_invocations", "max_tokens", "max_node_rounds",
    "max_no_progress_rounds", "used_invocations", "used_tokens", "status",
    "created_at", "updated_at",
)
NODE_COLUMNS = (
    "run_id", "task_id", "node_id", "parent_node_id", "graph_revision",
    "node_version", "inherited_invocations", "inherited_tokens", "max_rounds",
    "max_no_progress_rounds", "used_invocations", "used_tokens", "round_count",
    "no_progress_count", "status", "created_at", "updated_at",
)
ROUND_COLUMNS = (
    "run_id", "work_item_id", "task_id", "node_id", "graph_revision",
    "node_version", "role", "round", "attempt", "invocation_id",
    "candidate_id", "input_refs", "output_refs", "feedback_ref", "change_kind",
    "change_ref", "validator_refs", "state_ref", "tokens_used", "no_progress",
    "training_eligible", "production_enabled", "created_at",
)
EVENT_COLUMNS = (
    "event_id", "run_id", "task_id", "node_id", "event", "detail", "created_at",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS node_round_task_budgets (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    max_invocations INTEGER NOT NULL CHECK(max_invocations>=0),
    max_tokens INTEGER NOT NULL CHECK(max_tokens>=0),
    max_node_rounds INTEGER NOT NULL CHECK(max_node_rounds>=1),
    max_no_progress_rounds INTEGER NOT NULL CHECK(max_no_progress_rounds>=1),
    used_invocations INTEGER NOT NULL DEFAULT 0 CHECK(used_invocations>=0),
    used_tokens INTEGER NOT NULL DEFAULT 0 CHECK(used_tokens>=0),
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(run_id, task_id)
);
CREATE TABLE IF NOT EXISTS node_round_nodes (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    parent_node_id TEXT,
    graph_revision INTEGER NOT NULL CHECK(graph_revision>=1),
    node_version INTEGER NOT NULL CHECK(node_version>=1),
    inherited_invocations INTEGER NOT NULL CHECK(inherited_invocations>=0),
    inherited_tokens INTEGER NOT NULL CHECK(inherited_tokens>=0),
    max_rounds INTEGER NOT NULL CHECK(max_rounds>=1),
    max_no_progress_rounds INTEGER NOT NULL CHECK(max_no_progress_rounds>=1),
    used_invocations INTEGER NOT NULL DEFAULT 0 CHECK(used_invocations>=0),
    used_tokens INTEGER NOT NULL DEFAULT 0 CHECK(used_tokens>=0),
    round_count INTEGER NOT NULL DEFAULT 0 CHECK(round_count>=0),
    no_progress_count INTEGER NOT NULL DEFAULT 0 CHECK(no_progress_count>=0),
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(run_id, task_id, node_id)
);
CREATE TABLE IF NOT EXISTS node_round_items (
    run_id TEXT NOT NULL,
    work_item_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    graph_revision INTEGER NOT NULL CHECK(graph_revision>=1),
    node_version INTEGER NOT NULL CHECK(node_version>=1),
    role TEXT NOT NULL,
    round INTEGER NOT NULL CHECK(round>=1),
    attempt INTEGER NOT NULL CHECK(attempt>=1),
    invocation_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    input_refs TEXT NOT NULL,
    output_refs TEXT NOT NULL,
    feedback_ref TEXT,
    change_kind TEXT,
    change_ref TEXT,
    validator_refs TEXT NOT NULL,
    state_ref TEXT,
    tokens_used INTEGER NOT NULL CHECK(tokens_used>=0),
    no_progress INTEGER NOT NULL CHECK(no_progress IN (0,1)),
    training_eligible INTEGER NOT NULL DEFAULT 0 CHECK(training_eligible=0),
    production_enabled INTEGER NOT NULL DEFAULT 0 CHECK(production_enabled=0),
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id, work_item_id),
    UNIQUE(run_id, invocation_id),
    UNIQUE(run_id, task_id, node_id, round)
);
CREATE INDEX IF NOT EXISTS node_round_items_node
    ON node_round_items(run_id, task_id, node_id, round);
CREATE TRIGGER IF NOT EXISTS node_round_items_no_update
BEFORE UPDATE ON node_round_items
BEGIN
    SELECT RAISE(ABORT, 'node_round_items is append-only');
END;
CREATE TRIGGER IF NOT EXISTS node_round_items_no_delete
BEFORE DELETE ON node_round_items
BEGIN
    SELECT RAISE(ABORT, 'node_round_items is append-only');
END;
CREATE TABLE IF NOT EXISTS node_round_invocations (
    run_id TEXT NOT NULL, invocation_id TEXT NOT NULL, task_id TEXT NOT NULL,
    node_id TEXT NOT NULL, role TEXT NOT NULL, tokens INTEGER NOT NULL,
    returned INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(run_id, invocation_id)
);
CREATE TABLE IF NOT EXISTS node_round_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT,
    event TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS node_round_events_task
    ON node_round_events(run_id, task_id, event_id);
CREATE TABLE IF NOT EXISTS node_round_metering (
    run_id TEXT NOT NULL,
    invocation_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    role TEXT NOT NULL,
    byte_proxy INTEGER NOT NULL CHECK(byte_proxy>=0),
    budget_tokens INTEGER NOT NULL CHECK(budget_tokens>=0),
    prompt_tokens INTEGER NOT NULL CHECK(prompt_tokens>=0),
    completion_tokens INTEGER NOT NULL CHECK(completion_tokens>=0),
    token_source TEXT NOT NULL,
    estimated INTEGER NOT NULL CHECK(estimated IN (0,1)),
    estimated_fields TEXT NOT NULL,
    provider_usage TEXT,
    PRIMARY KEY(run_id, invocation_id)
);
"""


def _parse_refs(payload):
    return tuple(json.loads(payload))


def _round_dict(row):
    value = dict(zip(ROUND_COLUMNS, row))
    for field in ("input_refs", "output_refs", "validator_refs"):
        value[field] = _parse_refs(value[field])
    value["no_progress"] = bool(value["no_progress"])
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


def _task_dict(row):
    value = dict(zip(TASK_COLUMNS, row))
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


def _node_dict(row):
    value = dict(zip(NODE_COLUMNS, row))
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


def _event_dict(row):
    value = dict(zip(EVENT_COLUMNS, row))
    value["detail"] = json.loads(value["detail"])
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


class NodeRounds:
    """SQLite-backed append-only rounds with inherited budgets and stops."""

    training_eligible: ClassVar[bool] = False
    production_enabled: ClassVar[bool] = False

    def __init__(self, store, *, run_id, budget=None, graphs=None, queue=None):
        _identifier("run_id", run_id)
        if budget is not None and not isinstance(budget, RoundBudget):
            raise ValueError("budget must be a RoundBudget instance")
        if queue is not None:
            if getattr(queue, "run_id", None) != run_id:
                raise ValueError("queue run_id mismatch")
            queue_graphs = getattr(queue, "graphs", None)
            if queue_graphs is None:
                raise ValueError("queue has no graph store")
            if graphs is not None and graphs is not queue_graphs:
                raise ValueError("graphs must match queue.graphs")
            graphs = queue_graphs
        self.store = store
        self.run_id = run_id
        self.budget_policy = budget if budget is not None else DEFAULT_BUDGET
        self.graphs = graphs if graphs is not None else NodeGraphStore(store, run_id=run_id)
        if getattr(self.graphs, "run_id", None) != run_id:
            raise ValueError("graph store run_id mismatch")
        with closing(store.connect()) as db, db:
            db.executescript(SCHEMA)

    def _log_event(self, db, *, task_id, node_id, event, detail, now=None):
        payload = safe(dict(detail))
        timestamp = now or _utc_now()
        cursor = db.execute(
            "INSERT INTO node_round_events(run_id,task_id,node_id,event,detail,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (self.run_id, task_id, node_id, event, canonical(payload), timestamp),
        )
        return {
            "event_id": cursor.lastrowid,
            "run_id": self.run_id,
            "task_id": task_id,
            "node_id": node_id,
            "event": event,
            "detail": payload,
            "created_at": timestamp,
        }

    def _get_round(self, db, work_item_id):
        row = db.execute(
            f"SELECT {', '.join(ROUND_COLUMNS)} FROM node_round_items "
            "WHERE run_id=? AND work_item_id=?",
            (self.run_id, work_item_id),
        ).fetchone()
        return None if row is None else _round_dict(row)

    def _get_round_by_invocation(self, db, invocation_id):
        row = db.execute(
            f"SELECT {', '.join(ROUND_COLUMNS)} FROM node_round_items "
            "WHERE run_id=? AND invocation_id=?",
            (self.run_id, invocation_id),
        ).fetchone()
        return None if row is None else _round_dict(row)

    def _last_round(self, db, task_id, node_id):
        row = db.execute(
            f"SELECT {', '.join(ROUND_COLUMNS)} FROM node_round_items "
            "WHERE run_id=? AND task_id=? AND node_id=? ORDER BY round DESC LIMIT 1",
            (self.run_id, task_id, node_id),
        ).fetchone()
        return None if row is None else _round_dict(row)

    def _task_budget_row(self, db, task_id):
        row = db.execute(
            f"SELECT {', '.join(TASK_COLUMNS)} FROM node_round_task_budgets "
            "WHERE run_id=? AND task_id=?",
            (self.run_id, task_id),
        ).fetchone()
        return None if row is None else _task_dict(row)

    def _node_budget_row(self, db, task_id, node_id):
        row = db.execute(
            f"SELECT {', '.join(NODE_COLUMNS)} FROM node_round_nodes "
            "WHERE run_id=? AND task_id=? AND node_id=?",
            (self.run_id, task_id, node_id),
        ).fetchone()
        return None if row is None else _node_dict(row)

    def _ancestor_path(self, db, task_id, node_id):
        path = []
        seen = set()
        current = node_id
        while current is not None:
            if current in seen:
                raise ValueError("cycle in round budget ancestry")
            seen.add(current)
            row = self._node_budget_row(db, task_id, current)
            if row is None:
                break
            path.append(row)
            current = row["parent_node_id"]
        return path

    def _ensure_task_budget(self, db, task_id, now):
        row = self._task_budget_row(db, task_id)
        if row is not None:
            return row
        budget = self.budget_policy
        db.execute(
            "INSERT INTO node_round_task_budgets(run_id,task_id,max_invocations,"
            "max_tokens,max_node_rounds,max_no_progress_rounds,used_invocations,"
            "used_tokens,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (self.run_id, task_id, budget.max_invocations, budget.max_tokens,
             budget.max_node_rounds, budget.max_no_progress_rounds, 0, 0,
             "ACTIVE", now, now),
        )
        self._log_event(
            db, task_id=task_id, node_id=None, event="BUDGET_INITIALIZED",
            detail={"max_invocations": budget.max_invocations,
                    "max_tokens": budget.max_tokens,
                    "max_node_rounds": budget.max_node_rounds,
                    "max_no_progress_rounds": budget.max_no_progress_rounds},
            now=now,
        )
        return self._task_budget_row(db, task_id)

    def _ensure_budget_path(self, db, task_id, graph, node_id, now):
        nodes = {node.node_id: node for node in graph.nodes}
        if node_id not in nodes:
            raise KeyError(node_id)
        path = []
        seen = set()
        current = node_id
        while current is not None:
            if current in seen:
                raise ValueError("decomposition contains a cycle")
            seen.add(current)
            path.append(current)
            current = nodes[current].parent_id
        path.reverse()
        task = self._ensure_task_budget(db, task_id, now)
        for item_id in path:
            parent_id = nodes[item_id].parent_id
            version = graph.node_version(item_id)
            existing = self._node_budget_row(db, task_id, item_id)
            if existing is not None:
                db.execute(
                    "UPDATE node_round_nodes SET graph_revision=?, node_version=?, "
                    "updated_at=? WHERE run_id=? AND task_id=? AND node_id=?",
                    (graph.revision, version, now, self.run_id, task_id, item_id),
                )
                continue
            task_inv = max(0, task["max_invocations"] - task["used_invocations"])
            task_tok = max(0, task["max_tokens"] - task["used_tokens"])
            if parent_id is None:
                inherited_inv, inherited_tok = task_inv, task_tok
            else:
                parent = self._node_budget_row(db, task_id, parent_id)
                if parent is None:
                    raise ValueError("parent round budget is not registered")
                parent_inv = max(0, parent["inherited_invocations"]
                                 - parent["used_invocations"])
                parent_tok = max(0, parent["inherited_tokens"]
                                 - parent["used_tokens"])
                inherited_inv = min(task_inv, parent_inv)
                inherited_tok = min(task_tok, parent_tok)
            db.execute(
                "INSERT INTO node_round_nodes(run_id,task_id,node_id,parent_node_id,"
                "graph_revision,node_version,inherited_invocations,inherited_tokens,"
                "max_rounds,max_no_progress_rounds,used_invocations,used_tokens,"
                "round_count,no_progress_count,status,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.run_id, task_id, item_id, parent_id, graph.revision, version,
                 inherited_inv, inherited_tok, task["max_node_rounds"],
                 task["max_no_progress_rounds"], 0, 0, 0, 0, "ACTIVE", now, now),
            )
            self._log_event(
                db, task_id=task_id, node_id=item_id,
                event="NODE_BUDGET_REGISTERED",
                detail={"parent_node_id": parent_id,
                        "inherited_invocations": inherited_inv,
                        "inherited_tokens": inherited_tok,
                        "max_rounds": task["max_node_rounds"]}, now=now,
            )

    def _remaining_budget(self, db, task_id, node_id=None):
        task = self._task_budget_row(db, task_id)
        if task is None:
            return None
        remaining_inv = max(0, task["max_invocations"] - task["used_invocations"])
        remaining_tok = max(0, task["max_tokens"] - task["used_tokens"])
        node = None
        if node_id is not None:
            path = self._ancestor_path(db, task_id, node_id)
            if not path:
                return None
            node = path[0]
            for item in path:
                remaining_inv = min(
                    remaining_inv,
                    max(0, item["inherited_invocations"] - item["used_invocations"]),
                )
                remaining_tok = min(
                    remaining_tok,
                    max(0, item["inherited_tokens"] - item["used_tokens"]),
                )
        return remaining_inv, remaining_tok, task, node

    @staticmethod
    def _check_budget(task, path, tokens_used, *, invocations=1):
        target = path[0]
        if task["used_invocations"] + invocations > task["max_invocations"]:
            return "root_invocation_budget", target
        if task["used_tokens"] + tokens_used > task["max_tokens"]:
            return "root_token_budget", target
        if target["round_count"] + 1 > target["max_rounds"]:
            return "node_round_budget", target
        for item in path:
            if item["used_invocations"] + invocations > item["inherited_invocations"]:
                return "inherited_invocation_budget", item
            if item["used_tokens"] + tokens_used > item["inherited_tokens"]:
                return "inherited_token_budget", item
        return None

    def _charge(self, db, task_id, path, *, tokens, invocations, now):
        db.execute(
            "UPDATE node_round_task_budgets SET used_invocations=used_invocations+?, "
            "used_tokens=used_tokens+?, updated_at=? WHERE run_id=? AND task_id=?",
            (invocations, tokens, now, self.run_id, task_id),
        )
        for item in path:
            db.execute(
                "UPDATE node_round_nodes SET used_invocations=used_invocations+?, "
                "used_tokens=used_tokens+?, updated_at=? "
                "WHERE run_id=? AND task_id=? AND node_id=?",
                (invocations, tokens, now, self.run_id, task_id, item["node_id"]),
            )

    def reserve_invocation(self, db, *, task_id, node_id, role, invocation_id, input_tokens):
        """Reserve an actual dispatch before contacting its adapter."""
        now = _utc_now()
        self._ensure_budget_path(db, task_id, self.graphs._load(db, task_id), node_id, now)
        remaining_calls, remaining_tokens, task, node = self._remaining_budget(db, task_id, node_id)
        if not remaining_calls:
            raise RoundBudgetExceeded("invocation budget exhausted")
        if input_tokens >= remaining_tokens:
            raise RoundBudgetExceeded("token budget exhausted")
        if task["status"] != "ACTIVE" or node["status"] != "ACTIVE":
            raise RoundBudgetExceeded("budget is stopped")
        db.execute(
            "INSERT INTO node_round_invocations VALUES(?,?,?,?,?,?,0)",
            (self.run_id, invocation_id, task_id, node_id, role, input_tokens),
        )
        self._charge(db, task_id, self._ancestor_path(db, task_id, node_id),
                     tokens=input_tokens, invocations=1, now=now)
        return remaining_tokens - input_tokens

    def import_invocation(self, db, *, task_id, node_id, graph_revision, role,
                          invocation_id, tokens, returned):
        """Reconcile a pre-ledger call with any previously charged node round."""
        cursor = db.execute(
            "INSERT OR IGNORE INTO node_round_invocations VALUES(?,?,?,?,?,?,?)",
            (self.run_id, invocation_id, task_id, node_id, role, tokens, int(returned)),
        )
        if not cursor.rowcount:
            return
        now = _utc_now()
        if self._node_budget_row(db, task_id, node_id) is None:
            self._ensure_budget_path(db, task_id, self.graphs._load(db, task_id, graph_revision),
                                     node_id, now)
        round_id = f"l3-round:{invocation_id}" if role == "L3" else invocation_id
        prior = self._get_round_by_invocation(db, round_id)
        self._charge(db, task_id, self._ancestor_path(db, task_id, node_id),
                     tokens=tokens - (prior["tokens_used"] if prior else 0),
                     invocations=0 if prior else 1, now=now)

    def settle_invocation(self, db, invocation_id, *, tokens, metering=None):
        """Settle one invocation; metered calls charge reported/estimated tokens.

        ``byte_proxy`` is retained only as a separate transport diagnostic. It
        is never substituted for provider-reported usage, and a missing usage
        block is explicitly recorded as estimated by the caller.
        """
        row = db.execute(
            "SELECT task_id,node_id,role,tokens,returned FROM node_round_invocations "
            "WHERE run_id=? AND invocation_id=?", (self.run_id, invocation_id),
        ).fetchone()
        if row is None or row[4]:
            raise ValueError("invocation cannot be settled")
        task_id, node_id, role, reserved, _ = row
        if metering is None:
            if tokens < reserved:
                raise ValueError("invocation cannot be settled")
        else:
            if not isinstance(metering, dict):
                raise ValueError("invocation metering must be an object")
            if (type(metering.get("budget_tokens")) is not int or metering["budget_tokens"] < 0
                    or metering["budget_tokens"] != tokens):
                raise ValueError("metered budget tokens do not reconcile")
            for key in ("byte_proxy", "prompt_tokens", "completion_tokens"):
                if type(metering.get(key)) is not int or metering[key] < 0:
                    raise ValueError("metering counts must be nonnegative integers")
            if (metering["prompt_tokens"] + metering["completion_tokens"] != tokens
                    or metering["token_source"] not in ("response", "estimated", "mixed")
                    or type(metering.get("estimated")) is not bool
                    or metering["estimated"] != (metering["token_source"] != "response")):
                raise ValueError("metering source or totals are inconsistent")
            fields = metering.get("estimated_fields")
            if (not isinstance(fields, list) or any(not isinstance(item, str) for item in fields)
                    or len(set(fields)) != len(fields)):
                raise ValueError("metering estimated_fields must be unique strings")
            db.execute(
                "INSERT INTO node_round_metering(run_id,invocation_id,task_id,node_id,role,"
                "byte_proxy,budget_tokens,prompt_tokens,completion_tokens,token_source,"
                "estimated,estimated_fields,provider_usage) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.run_id, invocation_id, task_id, node_id, role,
                 metering["byte_proxy"], tokens, metering["prompt_tokens"],
                 metering["completion_tokens"], metering["token_source"],
                 int(metering["estimated"]), canonical(sorted(fields)),
                 canonical(metering.get("provider_usage"))),
            )
        db.execute(
            "UPDATE node_round_invocations SET tokens=?,returned=1 WHERE run_id=? AND invocation_id=?",
            (tokens, self.run_id, invocation_id),
        )
        self._charge(db, task_id, self._ancestor_path(db, task_id, node_id),
                     tokens=tokens - reserved, invocations=0, now=_utc_now())

    def _no_progress(self, db, task_id, node_id, prev, node_version,
                     output_refs, validator_refs, state_ref):
        if prev is None:
            return False
        seen_refs = set()
        seen_states = set()
        rows = db.execute(
            "SELECT node_version, output_refs, validator_refs, state_ref "
            "FROM node_round_items WHERE run_id=? AND task_id=? AND node_id=?",
            (self.run_id, task_id, node_id),
        ).fetchall()
        for prior_version, output_raw, validator_raw, prior_state in rows:
            if prior_version != node_version:
                continue
            seen_refs.update(_parse_refs(output_raw))
            seen_refs.update(_parse_refs(validator_raw))
            if prior_state is not None:
                seen_states.add(prior_state)
        new_evidence = any(
            ref not in seen_refs for ref in (*output_refs, *validator_refs)
        )
        # A node-version advance establishes a new baseline.  Within the same
        # node version, a previously observed semantic state is not progress,
        # even when it reappears after an intervening round.
        state_changed = node_version != prev["node_version"] or (
            state_ref is not None and state_ref not in seen_states
        )
        if node_version == prev["node_version"] and state_ref is None:
            state_changed = False
        return not (new_evidence or state_changed)

    @staticmethod
    def _validate_round_links(*, round_number, prev, graph, change_kind,
                              change_ref, feedback_ref, candidate_id, invocation_id):
        if round_number == 1:
            if change_kind is not None or change_ref is not None or feedback_ref is not None:
                raise RoundCauseRejected("round 1 cannot cite a prior-round change cause")
            return
        if prev is None:
            raise RoundCauseRejected("round 2 requires a previous round")
        if change_kind is None:
            raise RoundCauseRejected("round 2+ requires an explicit change_kind")
        if change_kind not in ROUND_CHANGE_KINDS:
            raise RoundCauseRejected("unknown change_kind for round 2+")
        if change_ref is None:
            raise RoundCauseRejected("round 2+ requires a change_ref")
        forbidden = {
            candidate_id, invocation_id, prev["candidate_id"], prev["invocation_id"],
        }
        if change_ref in forbidden:
            raise RoundCauseRejected("candidate or invocation id is not a change cause")
        if feedback_ref is not None and feedback_ref not in prev["validator_refs"]:
            raise RoundCauseRejected(
                "feedback_ref must reference previous-round validator evidence"
            )
        if change_kind == "feedback":
            if feedback_ref is None:
                raise RoundCauseRejected("feedback rounds require feedback_ref")
            if feedback_ref != change_ref:
                raise RoundCauseRejected("feedback_ref must match change_ref")
            if change_ref not in prev["validator_refs"]:
                raise RoundCauseRejected(
                    "feedback_ref must reference previous-round validator evidence"
                )
        elif change_kind == "decomposition_change":
            if graph.revision <= prev["graph_revision"]:
                raise RoundCauseRejected(
                    "decomposition change requires a newer graph revision"
                )
        elif change_kind == "independent_failure":
            if change_ref not in prev["validator_refs"]:
                raise RoundCauseRejected(
                    "independent failure must reference previous-round validator evidence"
                )

    @staticmethod
    def _same_payload(existing, *, task_id, node_id, role, attempt,
                      candidate_id, input_refs, output_refs, validator_refs,
                      feedback_ref, change_kind, change_ref, state_ref, tokens_used):
        return (
            existing["task_id"] == task_id
            and existing["node_id"] == node_id
            and existing["role"] == role
            and (attempt is None or existing["attempt"] == attempt)
            and existing["candidate_id"] == candidate_id
            and existing["input_refs"] == input_refs
            and existing["output_refs"] == output_refs
            and existing["validator_refs"] == validator_refs
            and existing["feedback_ref"] == feedback_ref
            and existing["change_kind"] == change_kind
            and existing["change_ref"] == change_ref
            and existing["state_ref"] == state_ref
            and existing["tokens_used"] == tokens_used
        )

    def _budget_terminal(self, db, *, task_id, node_id, reason, offending,
                         detail, now):
        """Persist the terminal budget mark and its rejection event."""
        db.execute(
            "UPDATE node_round_nodes SET status='STOPPED_BUDGET', updated_at=? "
            "WHERE run_id=? AND task_id=? AND node_id=? AND status='ACTIVE'",
            (now, self.run_id, task_id, node_id),
        )
        if reason.startswith("root_") or (
                offending is not None and offending["parent_node_id"] is None):
            db.execute(
                "UPDATE node_round_task_budgets SET status='STOPPED_BUDGET', "
                "updated_at=? WHERE run_id=? AND task_id=? AND status='ACTIVE'",
                (now, self.run_id, task_id),
            )
        return self._log_event(
            db, task_id=task_id, node_id=node_id, event="BUDGET_REJECTED",
            detail=detail, now=now,
        )

    def _budget_rejection(self, db, *, task_id, node_id, task, node_budget,
                          reason, offending, next_round, role, invocation_id,
                          tokens_used, now):
        detail = {
            "reason": reason,
            "invocation_id": invocation_id,
            "role": role,
            "requested_round": next_round,
            "requested_tokens": tokens_used,
            "task_used_invocations": task["used_invocations"],
            "task_max_invocations": task["max_invocations"],
            "task_used_tokens": task["used_tokens"],
            "task_max_tokens": task["max_tokens"],
            "node_round_count": node_budget["round_count"],
            "node_max_rounds": node_budget["max_rounds"],
        }
        if offending is not None:
            detail.update({
                "offending_node_id": offending["node_id"],
                "offending_used_invocations": offending["used_invocations"],
                "offending_inherited_invocations": offending["inherited_invocations"],
                "offending_used_tokens": offending["used_tokens"],
                "offending_inherited_tokens": offending["inherited_tokens"],
            })
        event = self._budget_terminal(
            db, task_id=task_id, node_id=node_id, reason=reason,
            offending=offending, detail=detail, now=now,
        )
        error = RoundBudgetExceeded(
            f"{reason}: round budget exceeded",
            event_id=event["event_id"], detail=detail,
        )
        # A caller may roll back its graph/round savepoint.  Keep the exact
        # terminal-budget inputs so the rejection can be committed independently.
        error.rejection = {
            "task_id": task_id, "node_id": node_id, "reason": reason,
            "offending": offending, "detail": detail,
        }
        return error

    def restore_budget_rejection(self, db, error):
        """Re-apply a rejected budget mark after its caller's savepoint rollback."""
        rejection = getattr(error, "rejection", None)
        if rejection is None:
            return error
        event = self._budget_terminal(
            db, task_id=rejection["task_id"], node_id=rejection["node_id"],
            reason=rejection["reason"], offending=rejection["offending"],
            detail=rejection["detail"], now=_utc_now(),
        )
        error.event_id = event["event_id"]
        return error

    def _submit_in_tx(self, db, *, task_id, node_id, role, attempt, invocation_id,
                      candidate_id, input_refs, output_refs, validator_refs,
                      feedback_ref, change_kind, change_ref, state_ref, tokens_used):
        existing = self._get_round_by_invocation(db, invocation_id)
        if existing is not None:
            if self._same_payload(
                existing, task_id=task_id, node_id=node_id, role=role,
                attempt=attempt, candidate_id=candidate_id, input_refs=input_refs,
                output_refs=output_refs, validator_refs=validator_refs,
                feedback_ref=feedback_ref, change_kind=change_kind,
                change_ref=change_ref, state_ref=state_ref, tokens_used=tokens_used,
            ):
                return existing, None
            detail = {
                "invocation_id": invocation_id,
                "existing_work_item_id": existing["work_item_id"],
                "incoming_node_id": node_id,
            }
            event = self._log_event(
                db, task_id=existing["task_id"], node_id=existing["node_id"],
                event="INVOCATION_CONFLICT", detail=detail,
            )
            return None, RoundInvocationConflict(
                "invocation already recorded with different payload",
                event_id=event["event_id"], detail=detail,
            )
        graph = self.graphs._load(db, task_id)
        if graph is None:
            raise KeyError(task_id)
        nodes = {node.node_id: node for node in graph.nodes}
        if node_id not in nodes:
            raise KeyError(node_id)
        now = _utc_now()
        self._ensure_task_budget(db, task_id, now)
        self._ensure_budget_path(db, task_id, graph, node_id, now)
        task = self._task_budget_row(db, task_id)
        path = self._ancestor_path(db, task_id, node_id)
        node_budget = path[0]
        next_round = node_budget["round_count"] + 1
        if task["status"] == "STOPPED_BUDGET" or node_budget["status"] == "STOPPED_BUDGET":
            return None, self._budget_rejection(
                db, task_id=task_id, node_id=node_id, task=task,
                node_budget=node_budget, reason="terminal_budget_stop",
                offending=node_budget, next_round=next_round, role=role,
                invocation_id=invocation_id, tokens_used=tokens_used, now=now,
            )
        if node_budget["status"] == "STOPPED_NO_PROGRESS":
            detail = {
                "reason": "STOPPED_NO_PROGRESS", "invocation_id": invocation_id,
                "role": role, "requested_round": next_round,
            }
            event = self._log_event(
                db, task_id=task_id, node_id=node_id, event="ROUND_REJECTED",
                detail=detail, now=now,
            )
            return None, RoundStopped(
                "node is STOPPED_NO_PROGRESS", event_id=event["event_id"],
                detail=detail,
            )
        prev = self._last_round(db, task_id, node_id)
        if prev is not None and prev["round"] != node_budget["round_count"]:
            raise ValueError("round history and budget counters diverged")
        charged = db.execute(
            "SELECT 1 FROM node_round_invocations "
            "WHERE run_id=? AND invocation_id=? AND task_id=? AND node_id=? AND role=? AND returned=1",
            (self.run_id, invocation_id.removeprefix("l3-round:") if role == "L3" else invocation_id,
             task_id, node_id, role),
        ).fetchone()
        budget_error = self._check_budget(task, path, 0 if charged else tokens_used,
                                          invocations=0 if charged else 1)
        if budget_error is not None:
            reason, offending = budget_error
            return None, self._budget_rejection(
                db, task_id=task_id, node_id=node_id, task=task,
                node_budget=node_budget, reason=reason, offending=offending,
                next_round=next_round, role=role, invocation_id=invocation_id,
                tokens_used=tokens_used, now=now,
            )
        try:
            self._validate_round_links(
                round_number=next_round, prev=prev, graph=graph,
                change_kind=change_kind, change_ref=change_ref,
                feedback_ref=feedback_ref, candidate_id=candidate_id,
                invocation_id=invocation_id,
            )
        except RoundCauseRejected as error:
            detail = {
                "reason": str(error), "invocation_id": invocation_id, "role": role,
                "requested_round": next_round, "change_kind": change_kind,
                "change_ref": change_ref, "candidate_id": candidate_id,
            }
            event = self._log_event(
                db, task_id=task_id, node_id=node_id,
                event="ROUND_CAUSE_REJECTED", detail=detail, now=now,
            )
            return None, RoundCauseRejected(
                str(error), event_id=event["event_id"], detail=detail,
            )
        node_version = graph.node_version(node_id)
        no_progress = self._no_progress(
            db, task_id, node_id, prev, node_version,
            output_refs, validator_refs, state_ref,
        )
        no_progress_count = (
            node_budget["no_progress_count"] + 1 if no_progress else 0
        )
        stop_no_progress = (
            no_progress_count >= node_budget["max_no_progress_rounds"]
        )
        effective_attempt = attempt if attempt is not None else next_round
        work_item_id = "node-round:" + digest(
            [self.run_id, task_id, node_id, invocation_id]
        )
        db.execute(
            "INSERT INTO node_round_items(run_id,work_item_id,task_id,node_id,"
            "graph_revision,node_version,role,round,attempt,invocation_id,"
            "candidate_id,input_refs,output_refs,feedback_ref,change_kind,"
            "change_ref,validator_refs,state_ref,tokens_used,no_progress,"
            "training_eligible,production_enabled,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.run_id, work_item_id, task_id, node_id, graph.revision,
             node_version, role, next_round, effective_attempt, invocation_id,
             candidate_id, canonical(list(input_refs)),
             canonical(list(output_refs)), feedback_ref, change_kind, change_ref,
             canonical(list(validator_refs)), state_ref, tokens_used,
             int(no_progress), 0, 0, now),
        )
        if not charged:
            self._charge(db, task_id, path, tokens=tokens_used, invocations=1, now=now)
        status = "STOPPED_NO_PROGRESS" if stop_no_progress else node_budget["status"]
        db.execute(
            "UPDATE node_round_nodes SET round_count=round_count+1, "
            "no_progress_count=?, status=?, updated_at=? "
            "WHERE run_id=? AND task_id=? AND node_id=?",
            (no_progress_count, status, now, self.run_id, task_id, node_id),
        )
        self._log_event(
            db, task_id=task_id, node_id=node_id, event="ROUND_RECORDED",
            detail={"work_item_id": work_item_id, "round": next_round,
                    "attempt": effective_attempt, "role": role,
                    "invocation_id": invocation_id, "no_progress": no_progress,
                    "no_progress_count": no_progress_count,
                    "status": status}, now=now,
        )
        if stop_no_progress:
            self._log_event(
                db, task_id=task_id, node_id=node_id,
                event="STOPPED_NO_PROGRESS",
                detail={"work_item_id": work_item_id, "round": next_round,
                        "no_progress_count": no_progress_count,
                        "max_no_progress_rounds": node_budget["max_no_progress_rounds"]},
                now=now,
            )
        return self._get_round(db, work_item_id), None

    def submit(self, *, task_id, node_id, role, invocation_id, candidate_id,
               input_refs, output_refs, validator_refs, attempt=None,
               feedback_ref=None, change_kind=None, change_ref=None,
               state_ref=None, tokens_used=0):
        """Append one round or replay the exact same invocation idempotently."""
        _identifier("task_id", task_id)
        _identifier("node_id", node_id)
        role = _identifier("role", role)
        invocation_id = _identifier("invocation_id", invocation_id)
        candidate_id = _identifier("candidate_id", candidate_id)
        input_refs = _refs("input_refs", input_refs)
        output_refs = _refs("output_refs", output_refs)
        validator_refs = _refs("validator_refs", validator_refs)
        feedback_ref = _optional_identifier("feedback_ref", feedback_ref)
        change_kind = _optional_identifier("change_kind", change_kind)
        change_ref = _optional_identifier("change_ref", change_ref)
        state_ref = _optional_identifier("state_ref", state_ref)
        if attempt is not None and (type(attempt) is not int or attempt < 1):
            raise ValueError("attempt must be a positive integer")
        if type(tokens_used) is not int or tokens_used < 0:
            raise ValueError("tokens_used must be a nonnegative integer")
        safe({
            "role": role, "invocation_id": invocation_id,
            "candidate_id": candidate_id, "feedback_ref": feedback_ref,
            "change_kind": change_kind, "change_ref": change_ref,
            "state_ref": state_ref,
        })
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row, error = self._submit_in_tx(
                db, task_id=task_id, node_id=node_id, role=role, attempt=attempt,
                invocation_id=invocation_id, candidate_id=candidate_id,
                input_refs=input_refs, output_refs=output_refs,
                validator_refs=validator_refs, feedback_ref=feedback_ref,
                change_kind=change_kind, change_ref=change_ref,
                state_ref=state_ref, tokens_used=tokens_used,
            )
            if error is None:
                return row
        raise error

    def sync_budget(self, task_id):
        """Register missing graph nodes with their parent's current remaining budget."""
        _identifier("task_id", task_id)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            graph = self.graphs._load(db, task_id)
            if graph is None:
                raise KeyError(task_id)
            now = _utc_now()
            self._ensure_task_budget(db, task_id, now)
            for node in graph.nodes:
                self._ensure_budget_path(db, task_id, graph, node.node_id, now)
        return self.budget(task_id)

    def budget(self, task_id, node_id=None):
        """Return persisted task budget, or a node's live inherited budget view."""
        _identifier("task_id", task_id)
        if node_id is not None:
            _identifier("node_id", node_id)
        with closing(self.store.connect()) as db:
            remaining = self._remaining_budget(db, task_id, node_id)
        if remaining is None:
            return None
        rem_inv, rem_tok, task, node = remaining
        if node_id is None:
            result = dict(task)
            result["remaining_invocations"] = rem_inv
            result["remaining_tokens"] = rem_tok
            return result
        result = dict(node)
        result["remaining_invocations"] = rem_inv
        result["remaining_tokens"] = rem_tok
        result["remaining_rounds"] = max(0, node["max_rounds"] - node["round_count"])
        result["task_status"] = task["status"]
        result["task_remaining_invocations"] = max(
            0, task["max_invocations"] - task["used_invocations"]
        )
        result["task_remaining_tokens"] = max(
            0, task["max_tokens"] - task["used_tokens"]
        )
        result["training_eligible"] = False
        result["production_enabled"] = False
        return result

    def node_state(self, task_id, node_id):
        return self.budget(task_id, node_id)

    def get(self, work_item_id):
        _identifier("work_item_id", work_item_id)
        with closing(self.store.connect()) as db:
            return self._get_round(db, work_item_id)

    def get_by_invocation(self, invocation_id):
        _identifier("invocation_id", invocation_id)
        with closing(self.store.connect()) as db:
            return self._get_round_by_invocation(db, invocation_id)

    def get_metering(self, invocation_id):
        """Return the persisted token-accounting receipt for one invocation."""
        _identifier("invocation_id", invocation_id)
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT byte_proxy,budget_tokens,prompt_tokens,completion_tokens,"
                "token_source,estimated,estimated_fields,provider_usage "
                "FROM node_round_metering WHERE run_id=? AND invocation_id=?",
                (self.run_id, invocation_id),
            ).fetchone()
        if row is None:
            return None
        return {
            "byte_proxy": row[0], "budget_tokens": row[1],
            "prompt_tokens": row[2], "completion_tokens": row[3],
            "token_source": row[4], "estimated": bool(row[5]),
            "estimated_fields": json.loads(row[6]),
            "provider_usage": json.loads(row[7]) if row[7] is not None else None,
        }

    def rounds(self, task_id, node_id=None):
        _identifier("task_id", task_id)
        if node_id is not None:
            _identifier("node_id", node_id)
        query = (
            f"SELECT {', '.join(ROUND_COLUMNS)} FROM node_round_items "
            "WHERE run_id=? AND task_id=?"
        )
        args = (self.run_id, task_id)
        if node_id is not None:
            query += " AND node_id=?"
            args += (node_id,)
        query += " ORDER BY node_id, round"
        with closing(self.store.connect()) as db:
            rows = db.execute(query, args).fetchall()
        return [_round_dict(row) for row in rows]

    def events(self, task_id, node_id=None):
        _identifier("task_id", task_id)
        if node_id is not None:
            _identifier("node_id", node_id)
        query = (
            f"SELECT {', '.join(EVENT_COLUMNS)} FROM node_round_events "
            "WHERE run_id=? AND task_id=?"
        )
        args = (self.run_id, task_id)
        if node_id is not None:
            query += " AND node_id=?"
            args += (node_id,)
        query += " ORDER BY event_id"
        with closing(self.store.connect()) as db:
            rows = db.execute(query, args).fetchall()
        return [_event_dict(row) for row in rows]
