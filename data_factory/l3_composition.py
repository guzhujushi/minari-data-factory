"""L3 bounded implementation acceptance and deterministic composition orders.

L3 accepts only verified local behavior nodes whose dependencies are already
verified and whose write region fits both the node contract and an explicit
authorization.  Implementation outputs are structured synthetic records (no
teacher call here): region scope, patch/artifact references, and local
acceptance evidence.  Every L3 result is recorded as an independent role=L3
Work Item through NodeRounds; local failures carry real evidence references
and route explicitly to L2, L1, or L0.

Composition orders are explicit wiring records built from ports, dependency
edges, graph revisions, and read/write scopes.  Deterministic assembly never
requests a whole-task rewrite; port/version/scope/missing-artifact conflicts
are rejected with a responsible node.  Overall verification and original
obligation checks are recorded, and an unclosed root is reported as UNKNOWN
with partial results instead of being promoted to a root business PASS.

All tables are new ``l3_comp_*`` tables.  Training eligibility and production
permissions stay closed.
"""

from __future__ import annotations

import json
from collections import defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import ClassVar, Mapping

from .common.schema import canonical, digest
from .common.storage import safe
from .failure_attribution import attribute_failure
from .node_graph import NodeGraphStore
from .node_queue import NodeQueue
from .node_rounds import NodeRounds


FAILURE_CLASSES = ("behavior", "requirement", "context")
FAILURE_TARGETS = {"behavior": "L2", "requirement": "L1", "context": "L0"}
WORK_STATUSES = ("CLAIMED", "DONE", "FAILED")
LOCAL_VERIFICATIONS = ("PASS", "FAIL")
ORDER_STATUSES = ("UNKNOWN", "PASS", "FAIL")
CONTRACT_FIELDS = frozenset({
    "contract", "verification_conditions", "obligations", "scope", "inputs",
    "outputs", "dependencies", "constraints", "atomicity", "parent_id",
    "node_id", "graph_revision", "node_version",
})
WHOLE_TASK_REWRITE_FIELDS = frozenset({
    "rewrite", "whole_task_rewrite", "final_code", "final_solution",
    "whole_task_solution", "full_solution", "full_code", "full_patch",
    "regenerated_code", "regenerate", "regeneration", "code", "solution",
})


class L3CompositionError(ValueError):
    """Base error for rejected L3/composition operations."""

    def __init__(self, message, *, detail=None, event_id=None):
        super().__init__(message)
        self.detail = detail
        self.event_id = event_id


class L3EligibilityRejected(L3CompositionError):
    """Node lacks contract, verified behavior, trusted dependencies, or state."""


class L3AuthorizationRejected(L3CompositionError):
    """Authorization or write region does not permit the implementation."""


class L3ContractMutationRejected(L3CompositionError):
    """An implementation output attempted to change contract fields."""


class L3FlowbackRejected(L3CompositionError):
    """A local failure lacked explicit classification, evidence, or owner."""


class L3InvocationConflict(L3CompositionError):
    """An invocation id was replayed with a different payload."""


class L3StaleComposition(L3CompositionError):
    """An old composition invocation was reused after the graph changed."""


class CompositionRewriteRejected(L3CompositionError):
    """Composition work may wire artifacts but never rewrite the whole task."""


class CompositionConflict(L3CompositionError):
    """A composition check rejected the order and located responsibility."""

    def __init__(self, message, *, conflict_type, responsible_node_id,
                 responsible_nodes=(), detail=None, event_id=None):
        super().__init__(message, detail=detail, event_id=event_id)
        self.conflict_type = conflict_type
        self.responsible_node_id = responsible_node_id
        self.responsible_nodes = tuple(responsible_nodes)


def implementation_binding(port, artifact, artifact_ref, implementation_work):
    """Bind a verified implementation without replacing its original artifact."""
    return {
        "kind": port.kind, "value": artifact["content"], "port": port.name,
        "artifact_ref": artifact_ref, "implementation_work": implementation_work,
    }


def _identifier(name, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _refs(name, values, *, allow_empty=False):
    if isinstance(values, str):
        raise ValueError(f"{name} must be a collection of references")
    try:
        items = tuple(values)
    except TypeError as error:
        raise ValueError(f"{name} must be a collection of references") from error
    if not items and not allow_empty:
        raise ValueError(f"{name} must contain at least one reference")
    if any(not isinstance(item, str) or not item.strip() for item in items):
        raise ValueError(f"{name} must contain nonempty strings")
    if len(set(items)) != len(items):
        raise ValueError(f"{name} contains duplicate references")
    result = tuple(sorted(items))
    safe({name: list(result)})
    return result


def _mapping_refs(name, value):
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping of check to evidence reference")
    result = {}
    for key, ref in value.items():
        key = _identifier(f"{name} key", key)
        ref = _identifier(f"{name}[{key}]", ref)
        result[key] = ref
    if not result:
        raise ValueError(f"{name} must contain at least one entry")
    safe({name: result})
    return dict(sorted(result.items()))


def _node_contract_hash(node):
    return digest(asdict(node))


def _find_forbidden_key(value, forbidden, path="payload"):
    if isinstance(value, Mapping):
        for key, child in value.items():
            if isinstance(key, str) and key in forbidden:
                return f"{path}.{key}"
            found = _find_forbidden_key(child, forbidden, f"{path}.{key}")
            if found:
                return found
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            found = _find_forbidden_key(child, forbidden, f"{path}[{index}]")
            if found:
                return found
    return None


@dataclass(frozen=True)
class L3Authorization:
    """Explicit authorization for a node-local write region."""

    authority_ref: str
    reads: tuple[str, ...] = ()
    writes: tuple[str, ...] = ()

    def __post_init__(self):
        _identifier("authority_ref", self.authority_ref)
        object.__setattr__(self, "reads", _refs("authorization.reads", self.reads, allow_empty=True))
        object.__setattr__(self, "writes", _refs("authorization.writes", self.writes, allow_empty=True))


WORK_COLUMNS = (
    "run_id", "work_item_id", "task_id", "node_id", "worker", "invocation_id",
    "graph_revision", "node_version", "node_contract_hash", "behavior_ref",
    "behavior_verified", "behavior_evidence_refs", "authority_ref",
    "authorized_reads", "authorized_writes", "dependency_bindings", "status",
    "local_verification", "writes", "patch_refs", "artifact_refs",
    "local_checks", "input_refs", "output_refs", "validator_refs",
    "failure_class", "flowback_id", "round_work_item_id", "error",
    "training_eligible", "production_enabled", "created_at", "updated_at",
)
FLOW_COLUMNS = (
    "flowback_id", "run_id", "task_id", "node_id", "responsible_node_id",
    "failure_class", "target_role", "evidence_refs", "reason", "work_item_id",
    "order_id", "graph_revision", "node_version", "status",
    "training_eligible", "production_enabled", "created_at",
)
ORDER_COLUMNS = (
    "run_id", "order_id", "task_id", "invocation_id", "graph_revision",
    "status", "kind", "deterministic", "requires_regeneration", "payload",
    "result", "root_closed", "root_business_pass", "training_eligible",
    "production_enabled", "created_at",
)
EVENT_COLUMNS = (
    "event_id", "run_id", "task_id", "node_id", "event", "detail", "created_at",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS l3_comp_work (
    run_id TEXT NOT NULL,
    work_item_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    worker TEXT NOT NULL,
    invocation_id TEXT NOT NULL,
    graph_revision INTEGER NOT NULL CHECK(graph_revision>=1),
    node_version INTEGER NOT NULL CHECK(node_version>=1),
    node_contract_hash TEXT NOT NULL,
    behavior_ref TEXT NOT NULL,
    behavior_verified INTEGER NOT NULL CHECK(behavior_verified=1),
    behavior_evidence_refs TEXT NOT NULL,
    authority_ref TEXT NOT NULL,
    authorized_reads TEXT NOT NULL,
    authorized_writes TEXT NOT NULL,
    dependency_bindings TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('CLAIMED','DONE','FAILED')),
    local_verification TEXT CHECK(local_verification IS NULL OR local_verification IN ('PASS','FAIL')),
    writes TEXT,
    patch_refs TEXT,
    artifact_refs TEXT,
    local_checks TEXT,
    input_refs TEXT,
    output_refs TEXT,
    validator_refs TEXT,
    failure_class TEXT CHECK(failure_class IS NULL OR failure_class IN ('behavior','requirement','context')),
    flowback_id TEXT,
    round_work_item_id TEXT,
    error TEXT,
    training_eligible INTEGER NOT NULL DEFAULT 0 CHECK(training_eligible=0),
    production_enabled INTEGER NOT NULL DEFAULT 0 CHECK(production_enabled=0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(run_id, work_item_id),
    UNIQUE(run_id, invocation_id)
);
CREATE TRIGGER IF NOT EXISTS l3_comp_work_final_immutable
BEFORE UPDATE ON l3_comp_work
WHEN OLD.status IN ('DONE','FAILED')
BEGIN
    SELECT RAISE(ABORT, 'l3_comp_work final record is immutable');
END;
CREATE TRIGGER IF NOT EXISTS l3_comp_work_no_delete
BEFORE DELETE ON l3_comp_work
BEGIN
    SELECT RAISE(ABORT, 'l3_comp_work is append-only history');
END;
CREATE TABLE IF NOT EXISTS l3_comp_flows (
    flowback_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    responsible_node_id TEXT NOT NULL,
    failure_class TEXT NOT NULL CHECK(failure_class IN ('behavior','requirement','context')),
    target_role TEXT NOT NULL CHECK(target_role IN ('L2','L1','L0')),
    evidence_refs TEXT NOT NULL,
    reason TEXT NOT NULL,
    work_item_id TEXT,
    order_id TEXT,
    graph_revision INTEGER NOT NULL CHECK(graph_revision>=1),
    node_version INTEGER NOT NULL CHECK(node_version>=1),
    status TEXT NOT NULL,
    training_eligible INTEGER NOT NULL DEFAULT 0 CHECK(training_eligible=0),
    production_enabled INTEGER NOT NULL DEFAULT 0 CHECK(production_enabled=0),
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id, flowback_id),
    UNIQUE(run_id, work_item_id)
);
CREATE TRIGGER IF NOT EXISTS l3_comp_flows_no_update
BEFORE UPDATE ON l3_comp_flows
BEGIN
    SELECT RAISE(ABORT, 'l3_comp_flows is append-only');
END;
CREATE TRIGGER IF NOT EXISTS l3_comp_flows_no_delete
BEFORE DELETE ON l3_comp_flows
BEGIN
    SELECT RAISE(ABORT, 'l3_comp_flows is append-only');
END;
CREATE TABLE IF NOT EXISTS l3_comp_orders (
    run_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    invocation_id TEXT NOT NULL,
    graph_revision INTEGER NOT NULL CHECK(graph_revision>=1),
    status TEXT NOT NULL CHECK(status IN ('UNKNOWN','PASS','FAIL')),
    kind TEXT NOT NULL,
    deterministic INTEGER NOT NULL CHECK(deterministic IN (0,1)),
    requires_regeneration INTEGER NOT NULL CHECK(requires_regeneration IN (0,1)),
    payload TEXT NOT NULL,
    result TEXT NOT NULL,
    root_closed INTEGER NOT NULL CHECK(root_closed IN (0,1)),
    root_business_pass INTEGER NOT NULL CHECK(root_business_pass IN (0,1)),
    training_eligible INTEGER NOT NULL DEFAULT 0 CHECK(training_eligible=0),
    production_enabled INTEGER NOT NULL DEFAULT 0 CHECK(production_enabled=0),
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id, order_id),
    UNIQUE(run_id, invocation_id)
);
CREATE TRIGGER IF NOT EXISTS l3_comp_orders_no_update
BEFORE UPDATE ON l3_comp_orders
BEGIN
    SELECT RAISE(ABORT, 'l3_comp_orders is append-only');
END;
CREATE TRIGGER IF NOT EXISTS l3_comp_orders_no_delete
BEFORE DELETE ON l3_comp_orders
BEGIN
    SELECT RAISE(ABORT, 'l3_comp_orders is append-only');
END;
CREATE TABLE IF NOT EXISTS l3_comp_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    node_id TEXT,
    event TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS l3_comp_events_task
    ON l3_comp_events(run_id, task_id, event_id);
CREATE TRIGGER IF NOT EXISTS l3_comp_events_no_update
BEFORE UPDATE ON l3_comp_events
BEGIN SELECT RAISE(ABORT, 'l3_comp_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS l3_comp_events_no_delete
BEFORE DELETE ON l3_comp_events
BEGIN SELECT RAISE(ABORT, 'l3_comp_events is append-only'); END;
"""


def _json_refs(payload):
    return () if payload is None else tuple(json.loads(payload))


def _json_mapping(payload):
    return {} if payload is None else dict(json.loads(payload))


def _work_dict(row):
    value = dict(zip(WORK_COLUMNS, row))
    value["behavior_verified"] = bool(value["behavior_verified"])
    for field in ("behavior_evidence_refs", "authorized_reads", "authorized_writes",
                  "writes", "patch_refs", "artifact_refs", "input_refs",
                  "output_refs", "validator_refs"):
        value[field] = _json_refs(value[field])
    for field in ("dependency_bindings", "local_checks"):
        value[field] = _json_mapping(value[field])
    value["business_pass"] = False
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


def _flow_dict(row):
    value = dict(zip(FLOW_COLUMNS, row))
    value["evidence_refs"] = _json_refs(value["evidence_refs"])
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


def read_l2_failure(db, store, graph, node, round_item, ref, *, opaque_ref=False):
    """Resolve a Store artifact through the immediately preceding RD-06 failure."""
    task_id, node_id = graph.task_id, node.node_id
    revision, version = graph.revision, graph.node_version(node_id)
    if (round_item["graph_revision"], round_item["node_version"]) != (revision, version):
        raise L3FlowbackRejected("L3 failure feedback requires the current graph and node version")
    tables = db.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' "
        "AND name IN ('l3_comp_work', 'l3_comp_flows')"
    ).fetchone()[0]
    if tables != 2:
        raise L3FlowbackRejected("missing RD-06 failure source")
    row = db.execute(
        "SELECT work.work_item_id, work.flowback_id, work.invocation_id, "
        "work.input_refs, work.output_refs, work.validator_refs, flow.evidence_refs "
        "FROM l3_comp_work AS work JOIN l3_comp_flows AS flow "
        "ON flow.run_id=work.run_id AND flow.flowback_id=work.flowback_id "
        "AND flow.work_item_id=work.work_item_id AND flow.task_id=work.task_id "
        "AND flow.node_id=work.node_id AND flow.responsible_node_id=work.node_id "
        "AND flow.graph_revision=work.graph_revision AND flow.node_version=work.node_version "
        "AND flow.failure_class=work.failure_class "
        "WHERE work.run_id=? AND work.round_work_item_id=? AND work.task_id=? "
        "AND work.node_id=? AND work.graph_revision=? AND work.node_version=? "
        "AND work.node_contract_hash=? AND work.status='FAILED' "
        "AND work.local_verification='FAIL' AND work.failure_class='behavior' "
        "AND flow.status='OPEN' AND flow.target_role='L2' AND flow.order_id IS NULL",
        (round_item["run_id"], round_item["work_item_id"], task_id, node_id,
         revision, version, _node_contract_hash(node)),
    ).fetchone()
    if row is None:
        raise L3FlowbackRejected("missing RD-06 failure source for the preceding round")
    work_id, flow_id, invocation_id, inputs, outputs, validators, evidence = row
    if (round_item["invocation_id"] != f"l3-round:{invocation_id}"
            or round_item["state_ref"] != f"l3:{work_id}:FAIL"
            or _json_refs(inputs) != round_item["input_refs"]
            or _json_refs(outputs) != round_item["output_refs"]
            or _json_refs(validators) != round_item["validator_refs"]
            or ref not in _json_refs(evidence)):
        raise L3FlowbackRejected("reference is not bound to the preceding RD-06 failure")
    try:
        facts = store.read(ref)
    except (ValueError, OSError) as error:
        raise L3FlowbackRejected("unreadable RD-06 failure evidence") from error
    if _find_forbidden_key(facts, WHOLE_TASK_REWRITE_FIELDS):
        raise L3FlowbackRejected("whole-task content is outside L2 failure feedback")
    return {
        "ref": "l3-feedback:" + digest(flow_id) if opaque_ref else ref,
        "independent_failure": {
            "verdict": "FAIL", "work_item_id": work_id, "flowback_id": flow_id,
            "round_work_item_id": round_item["work_item_id"], "facts": public_failure_observation(facts),
        },
    }



def public_failure_observation(facts):
    """Project only the checker's public scalar observation."""
    if not isinstance(facts, dict) or type(facts.get("observed")) not in (str, int, float, bool):
        return {}
    observed = facts["observed"]
    # A legacy diagnostic may have copied private material into its observation.
    if contains_private_failure_value(observed, facts):
        return {}
    return {"observed": observed}


def contains_private_failure_value(value, facts):
    def private_values(item, sealed=False):
        if isinstance(item, dict):
            for key, child in item.items():
                private = any(marker in key.lower() for marker in ("expected", "oracle", "sealed"))
                yield from private_values(child, sealed or private)
        elif isinstance(item, list):
            for child in item:
                yield from private_values(child, sealed)
        elif sealed and item is not None:
            yield item

    def contains(item, secret):
        if isinstance(item, dict):
            return any(contains(child, secret) for child in item.values())
        if isinstance(item, list):
            return any(contains(child, secret) for child in item)
        return (type(item) is type(secret) and item == secret) or (
            isinstance(item, str) and isinstance(secret, str) and bool(secret) and secret in item
        )

    return any(contains(value, secret) for secret in private_values(facts))


def _order_dict(row):
    value = dict(zip(ORDER_COLUMNS, row))
    payload = json.loads(value.pop("payload"))
    result = json.loads(value.pop("result"))
    value["deterministic"] = bool(value["deterministic"])
    value["requires_regeneration"] = bool(value["requires_regeneration"])
    value["root_closed"] = bool(value["root_closed"])
    value["root_business_pass"] = bool(value["root_business_pass"])
    value["training_eligible"] = False
    value["production_enabled"] = False
    value["payload"] = payload
    value.update(result)
    return value


def _event_dict(row):
    value = dict(zip(EVENT_COLUMNS, row))
    value["detail"] = json.loads(value["detail"])
    value["training_eligible"] = False
    value["production_enabled"] = False
    return value


def _normalize_artifact(item, index):
    if not isinstance(item, Mapping):
        raise ValueError(f"artifact[{index}] must be a mapping")
    allowed = {"node_id", "port", "artifact_ref", "port_version",
               "graph_revision", "reads", "writes"}
    extra = set(item) - allowed
    if extra:
        raise ValueError(f"artifact[{index}] has unknown fields: {sorted(extra)}")
    node_id = _identifier(f"artifact[{index}].node_id", item.get("node_id"))
    port = _identifier(f"artifact[{index}].port", item.get("port"))
    artifact_ref = _identifier(f"artifact[{index}].artifact_ref", item.get("artifact_ref"))
    port_version = item.get("port_version")
    if "port_version" in item and port_version is None:
        raise ValueError(f"artifact[{index}].port_version does not accept null")
    if port_version is not None and (type(port_version) is not int or port_version < 1):
        raise ValueError(f"artifact[{index}].port_version must be a positive integer")
    graph_revision = item.get("graph_revision")
    if "graph_revision" in item and graph_revision is None:
        raise ValueError(f"artifact[{index}].graph_revision does not accept null")
    if graph_revision is not None and (type(graph_revision) is not int or graph_revision < 1):
        raise ValueError(f"artifact[{index}].graph_revision must be a positive integer")
    for name in ("reads", "writes"):
        if name in item and item[name] is None:
            raise ValueError(f"artifact[{index}].{name} does not accept null")
    reads = _refs(f"artifact[{index}].reads", item.get("reads", ()), allow_empty=True)
    writes = _refs(f"artifact[{index}].writes", item.get("writes", ()), allow_empty=True)
    return {
        "node_id": node_id, "port": port, "artifact_ref": artifact_ref,
        "port_version": port_version, "graph_revision": graph_revision,
        "reads": list(reads), "writes": list(writes),
    }


def _normalize_global_verification(value):
    if value is None:
        return {"provided": False, "passed": False, "check_refs": [],
                "responsible_node_id": None}
    if not isinstance(value, Mapping):
        raise ValueError("global_verification must be a mapping")
    extra = set(value) - {"passed", "check_refs", "responsible_node_id"}
    if extra:
        raise ValueError(f"global_verification has unknown fields: {sorted(extra)}")
    passed = value.get("passed")
    if type(passed) is not bool:
        raise ValueError("global_verification.passed must be explicit true or false")
    check_refs = _refs(
        "global_verification.check_refs", value.get("check_refs", ()), allow_empty=False,
    )
    responsible = value.get("responsible_node_id")
    if responsible is not None:
        responsible = _identifier("global_verification.responsible_node_id", responsible)
    if passed:
        # A locating node is only meaningful for an independent FAIL. Legacy
        # callers may still carry one on PASS; it is ignored rather than reused.
        responsible = None
    return {"provided": True, "passed": passed, "check_refs": list(check_refs),
            "responsible_node_id": responsible}


def _normalize_extra_inputs(value):
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("extra_inputs must be a mapping")
    result = {}
    for key, ref in value.items():
        key = _identifier("extra_inputs key", key)
        ref = _identifier(f"extra_inputs[{key}]", ref)
        result[key] = ref
    safe(dict(result))
    return dict(sorted(result.items()))


def _normalize_original_obligations(values):
    if values is None:
        return []
    if isinstance(values, str):
        raise ValueError("original_obligations must be a collection")
    result = []
    for index, item in enumerate(values):
        if isinstance(item, str):
            result.append({
                "obligation_id": None,
                "requirement": _identifier(f"original_obligations[{index}]", item),
            })
            continue
        if not isinstance(item, Mapping):
            raise ValueError(f"original_obligations[{index}] must be a string or mapping")
        extra = set(item) - {"obligation_id", "requirement"}
        if extra:
            raise ValueError(f"original_obligations[{index}] has unknown fields: {sorted(extra)}")
        obligation_id = item.get("obligation_id")
        requirement = item.get("requirement")
        if obligation_id is None and requirement is None:
            raise ValueError(f"original_obligations[{index}] requires an identifier or requirement")
        if obligation_id is not None:
            obligation_id = _identifier(f"original_obligations[{index}].obligation_id", obligation_id)
        if requirement is not None:
            requirement = _identifier(f"original_obligations[{index}].requirement", requirement)
        result.append({"obligation_id": obligation_id, "requirement": requirement})
    return result


class L3Composition:
    """Persist L3 local implementation acceptance and composition work orders."""

    training_eligible: ClassVar[bool] = False
    production_enabled: ClassVar[bool] = False

    def __init__(self, store, *, run_id, queue=None, rounds=None, budget=None,
                 max_claims=3):
        _identifier("run_id", run_id)
        if type(max_claims) is not int or max_claims < 1:
            raise ValueError("max_claims must be a positive integer")
        self.store = store
        self.run_id = run_id
        self.max_claims = max_claims
        if queue is not None:
            if getattr(queue, "run_id", None) != run_id:
                raise ValueError("queue run_id mismatch")
            self.queue = queue
            self.graphs = queue.graphs
        else:
            self.queue = None
            self.graphs = NodeGraphStore(store, run_id=run_id)
        if rounds is not None:
            if getattr(rounds, "run_id", None) != run_id:
                raise ValueError("rounds run_id mismatch")
            self.rounds = rounds
        else:
            self.rounds = NodeRounds(
                store, run_id=run_id, budget=budget, graphs=self.graphs,
            )
        with closing(store.connect()) as db, db:
            db.executescript(SCHEMA)

    def _evidence_is_readable(self, ref):
        """Accept Store artifacts and current L2 private artifacts as readable.

        L2 still keeps its artifacts in ``l2_reason_artifacts`` under ``l2:``
        references; unified Store materialisation is a cross-module target.
        """
        if not isinstance(ref, str) or not ref.strip():
            return False
        try:
            self.store.read(ref)
            return True
        except (ValueError, OSError):
            pass
        if not ref.startswith("l2:"):
            return False
        try:
            with closing(self.store.connect()) as db:
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='l2_reason_artifacts'"
                ).fetchone() is None:
                    return False
                row = db.execute(
                    "SELECT kind, payload FROM l2_reason_artifacts "
                    "WHERE run_id=? AND ref=?",
                    (self.run_id, ref),
                ).fetchone()
        except Exception:
            return False
        if row is None:
            return False
        try:
            payload = json.loads(row[1])
            return ref == "l2:" + digest([row[0], payload])
        except (TypeError, ValueError):
            return False

    def _log_event(self, db, *, task_id, node_id, event, detail):
        payload = safe(dict(detail))
        timestamp = _utc_now()
        cursor = db.execute(
            "INSERT INTO l3_comp_events(run_id,task_id,node_id,event,detail,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (self.run_id, task_id, node_id, event, canonical(payload), timestamp),
        )
        return {
            "event_id": cursor.lastrowid, "run_id": self.run_id,
            "task_id": task_id, "node_id": node_id, "event": event,
            "detail": payload, "created_at": timestamp,
            "training_eligible": False, "production_enabled": False,
        }

    def _record_event(self, *, task_id, node_id, event, detail):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._log_event(
                db, task_id=task_id, node_id=node_id, event=event, detail=detail,
            )

    def _get_work_row(self, db, work_item_id):
        return db.execute(
            f"SELECT {', '.join(WORK_COLUMNS)} FROM l3_comp_work "
            "WHERE run_id=? AND work_item_id=?",
            (self.run_id, work_item_id),
        ).fetchone()

    def _work_by_invocation(self, db, invocation_id):
        row = db.execute(
            f"SELECT {', '.join(WORK_COLUMNS)} FROM l3_comp_work "
            "WHERE run_id=? AND invocation_id=?",
            (self.run_id, invocation_id),
        ).fetchone()
        return None if row is None else _work_dict(row)

    def _get_flow_row(self, db, flowback_id):
        return db.execute(
            f"SELECT {', '.join(FLOW_COLUMNS)} FROM l3_comp_flows "
            "WHERE run_id=? AND flowback_id=?",
            (self.run_id, flowback_id),
        ).fetchone()

    def _get_order_row(self, db, order_id):
        return db.execute(
            f"SELECT {', '.join(ORDER_COLUMNS)} FROM l3_comp_orders "
            "WHERE run_id=? AND order_id=?",
            (self.run_id, order_id),
        ).fetchone()

    def _order_by_invocation(self, db, invocation_id):
        row = db.execute(
            f"SELECT {', '.join(ORDER_COLUMNS)} FROM l3_comp_orders "
            "WHERE run_id=? AND invocation_id=?",
            (self.run_id, invocation_id),
        ).fetchone()
        return None if row is None else _order_dict(row)

    @staticmethod
    def _authorization(value):
        if isinstance(value, L3Authorization):
            return value
        if isinstance(value, Mapping):
            safe(dict(value))
            return L3Authorization(**value)
        raise ValueError("authorization must be an L3Authorization or mapping")

    @staticmethod
    def _claim_matches(existing, *, task_id, node_id, worker, behavior_ref,
                       behavior_verified, behavior_evidence_refs, authorization):
        return (
            existing["task_id"] == task_id
            and existing["node_id"] == node_id
            and existing["worker"] == worker
            and existing["behavior_ref"] == behavior_ref
            and existing["behavior_verified"] is behavior_verified
            and existing["behavior_evidence_refs"] == behavior_evidence_refs
            and existing["authority_ref"] == authorization.authority_ref
            and existing["authorized_reads"] == authorization.reads
            and existing["authorized_writes"] == authorization.writes
        )

    def claim_implementation(self, *, worker, task_id, node_id, invocation_id,
                             behavior_ref, behavior_verified,
                             behavior_evidence_refs, authorization,
                             expected_graph_revision=None):
        """Claim a bounded L3 implementation for a verified local behavior."""
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            work, error = self._claim_in_tx(
                db, worker=worker, task_id=task_id, node_id=node_id, invocation_id=invocation_id,
                behavior_ref=behavior_ref, behavior_verified=behavior_verified,
                behavior_evidence_refs=behavior_evidence_refs, authorization=authorization,
                expected_graph_revision=expected_graph_revision,
            )
        if error is not None:
            raise error
        return work

    def _claim_in_tx(self, db, *, worker, task_id, node_id, invocation_id, behavior_ref,
                     behavior_verified, behavior_evidence_refs, authorization, expected_graph_revision):
        worker = _identifier("worker", worker)
        task_id = _identifier("task_id", task_id)
        node_id = _identifier("node_id", node_id)
        invocation_id = _identifier("invocation_id", invocation_id)
        behavior_ref = _identifier("behavior_ref", behavior_ref)
        if type(behavior_verified) is not bool:
            raise ValueError("behavior_verified must be explicit true or false")
        behavior_evidence_refs = _refs(
            "behavior_evidence_refs", behavior_evidence_refs, allow_empty=True,
        )
        authorization = self._authorization(authorization)
        if expected_graph_revision is not None and (
            type(expected_graph_revision) is not int or expected_graph_revision < 1
        ):
            raise ValueError("expected_graph_revision must be a positive integer")

        existing = self._work_by_invocation(db, invocation_id)
        if existing is not None:
            if self._claim_matches(
                existing, task_id=task_id, node_id=node_id, worker=worker,
                behavior_ref=behavior_ref, behavior_verified=behavior_verified,
                behavior_evidence_refs=behavior_evidence_refs,
                authorization=authorization,
            ):
                return existing, None
            event = self._log_event(
                db, task_id=task_id, node_id=node_id, event="INVOCATION_CONFLICT",
                detail={"invocation_id": invocation_id,
                        "existing_work_item_id": existing["work_item_id"]},
            )
            return None, L3InvocationConflict(
                "invocation already recorded with different payload",
                event_id=event["event_id"],
            )

        def reject(error_cls, message, extra=None):
            detail = {"reason": message, **(extra or {})}
            event = self._log_event(
                db, task_id=task_id, node_id=node_id, event="L3_REJECTED", detail=detail,
            )
            return None, error_cls(message, detail=detail, event_id=event["event_id"])

        if behavior_verified is not True:
            return reject(L3EligibilityRejected, "local behavior is not verified")
        if not behavior_evidence_refs:
            return reject(L3EligibilityRejected,
                   "verified local behavior requires evidence references")

        graph = self.graphs._load(db, task_id)
        if graph is None:
            raise KeyError(task_id)
        nodes = {node.node_id: node for node in graph.nodes}
        if node_id not in nodes:
            raise KeyError(node_id)
        node = nodes[node_id]
        if expected_graph_revision is not None and graph.revision != expected_graph_revision:
            return reject(L3EligibilityRejected, "graph revision does not match expected revision",
                   {"requested_revision": expected_graph_revision,
                    "current_revision": graph.revision})
        if graph.children_of(node_id):
            return reject(L3EligibilityRejected, "L3 cannot implement a parent task")
        if not node.atomicity.is_atomic:
            return reject(L3EligibilityRejected, "node contract is not atomic enough for L3")
        if not node.verification_conditions:
            return reject(L3EligibilityRejected, "node contract lacks verification conditions")
        if graph.evidence_for(node_id) is not None:
            return reject(L3EligibilityRejected, "node is already verified")
        if not graph.dependencies_ready(node_id):
            return reject(L3EligibilityRejected, "dependencies are not ready")
        if (not set(node.scope.reads) <= set(authorization.reads)
                or not set(node.scope.writes) <= set(authorization.writes)):
            return reject(L3AuthorizationRejected, "authorization does not cover node scope",
                   {"required_reads": sorted(node.scope.reads),
                    "required_writes": sorted(node.scope.writes),
                    "authorized_reads": list(authorization.reads),
                    "authorized_writes": list(authorization.writes)})

        version = graph.node_version(node_id)
        work_item_id = "l3-work:" + digest(
            [self.run_id, task_id, node_id, invocation_id]
        )
        error = None
        count = db.execute(
            "SELECT COUNT(*) FROM l3_comp_work WHERE run_id=? AND task_id=? "
            "AND node_id=? AND node_version=?",
            (self.run_id, task_id, node_id, version),
        ).fetchone()[0]
        active = db.execute(
            "SELECT work_item_id FROM l3_comp_work WHERE run_id=? AND task_id=? "
            "AND node_id=? AND node_version=? AND status='CLAIMED'",
            (self.run_id, task_id, node_id, version),
        ).fetchone()
        if count >= self.max_claims:
            detail = {"reason": "claim budget exhausted",
                      "claim_count": count, "max_claims": self.max_claims}
            event = self._log_event(
                db, task_id=task_id, node_id=node_id, event="L3_REJECTED",
                detail=detail,
            )
            error = L3EligibilityRejected(
                "claim budget exhausted", detail=detail,
                event_id=event["event_id"],
            )
        elif active is not None:
            detail = {"reason": "node already has claimed L3 work",
                      "active_work_item_id": active[0]}
            event = self._log_event(
                db, task_id=task_id, node_id=node_id, event="L3_REJECTED",
                detail=detail,
            )
            error = L3EligibilityRejected(
                "node already has claimed L3 work", detail=detail,
                event_id=event["event_id"],
            )
        else:
            now = _utc_now()
            bindings = graph.dependency_outputs(node_id) or {}
            db.execute(
                "INSERT INTO l3_comp_work(run_id,work_item_id,task_id,node_id,"
                "worker,invocation_id,graph_revision,node_version,"
                "node_contract_hash,behavior_ref,behavior_verified,"
                "behavior_evidence_refs,authority_ref,authorized_reads,"
                "authorized_writes,dependency_bindings,status,"
                "local_verification,writes,patch_refs,artifact_refs,"
                "local_checks,input_refs,output_refs,validator_refs,"
                "failure_class,flowback_id,round_work_item_id,error,"
                "training_eligible,production_enabled,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.run_id, work_item_id, task_id, node_id, worker,
                 invocation_id, graph.revision, version,
                 _node_contract_hash(node), behavior_ref, 1,
                 canonical(list(behavior_evidence_refs)),
                 authorization.authority_ref,
                 canonical(list(authorization.reads)),
                 canonical(list(authorization.writes)),
                 canonical(bindings), "CLAIMED", None, None, None, None,
                 None, None, None, None, None, None, None, None, 0, 0,
                 now, now),
            )
            self._log_event(
                db, task_id=task_id, node_id=node_id, event="L3_CLAIMED",
                detail={"work_item_id": work_item_id, "worker": worker,
                        "invocation_id": invocation_id,
                        "graph_revision": graph.revision,
                        "node_version": version,
                        "behavior_ref": behavior_ref,
                        "authority_ref": authorization.authority_ref},
            )
            return _work_dict(self._get_work_row(db, work_item_id)), None
        return None, error

    def cancel_implementation(self, work_item_id, *, reason):
        """Settle an unimplemented order without inventing local check evidence."""
        _identifier("reason", reason)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._get_work_row(db, work_item_id)
            if row is None or _work_dict(row)["status"] != "CLAIMED":
                raise ValueError("only a claimed implementation may be cancelled")
            work = _work_dict(row)
            db.execute(
                "UPDATE l3_comp_work SET status='FAILED', error=?, updated_at=? "
                "WHERE run_id=? AND work_item_id=?",
                (reason, _utc_now(), self.run_id, work_item_id),
            )
            self._log_event(db, task_id=work["task_id"], node_id=work["node_id"],
                            event="L3_CANCELLED", detail={"work_item_id": work_item_id, "reason": reason})

    def submit_implementation(self, work_item_id, implementation, *,
                              change_kind=None, change_ref=None,
                              feedback_ref=None):
        """Record a bounded L3 implementation result or a classified failure."""
        work_item_id = _identifier("work_item_id", work_item_id)
        with closing(self.store.connect()) as db:
            row = self._get_work_row(db, work_item_id)
        if row is None:
            raise KeyError(work_item_id)
        work = _work_dict(row)
        task_id, node_id = work["task_id"], work["node_id"]
        error = None
        result = None
        attribution = None
        attribution_ref = None
        flowback_id = None

        class _AbortRejection(Exception):
            pass

        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            work = _work_dict(self._get_work_row(db, work_item_id))

            def reject(error_cls, message, extra=None):
                nonlocal error
                detail = {"reason": message, **(extra or {})}
                event = self._log_event(
                    db, task_id=task_id, node_id=node_id,
                    event="L3_REJECTED", detail=detail,
                )
                error = error_cls(message, detail=detail, event_id=event["event_id"])
                raise _AbortRejection()

            def require_readable(label, refs, error_cls):
                for ref in refs:
                    if not self._evidence_is_readable(ref):
                        reject(error_cls, f"{label} reference is unreadable",
                               {"ref": ref})

            try:
                if not isinstance(implementation, Mapping):
                    reject(L3CompositionError, "implementation must be a mapping")
                try:
                    safe(dict(implementation))
                except (TypeError, ValueError) as exc:
                    reject(L3CompositionError,
                           f"implementation must be safe JSON data: {exc}")
                forbidden = _find_forbidden_key(
                    implementation, CONTRACT_FIELDS, "implementation",
                )
                if forbidden:
                    reject(L3ContractMutationRejected,
                           f"implementation may not modify contract field: {forbidden}",
                           {"field": forbidden})
                rewrite = _find_forbidden_key(
                    implementation, WHOLE_TASK_REWRITE_FIELDS, "implementation",
                )
                if rewrite:
                    reject(CompositionRewriteRejected,
                           f"implementation may not request whole-task rewrite field: {rewrite}",
                           {"field": rewrite})
                try:
                    writes = _refs(
                        "writes", implementation.get("writes", ()), allow_empty=True,
                    )
                    patch_refs = _refs(
                        "patch_refs", implementation.get("patch_refs", ()),
                        allow_empty=True,
                    )
                    artifact_refs = _refs(
                        "artifact_refs", implementation.get("artifact_refs", ()),
                        allow_empty=True,
                    )
                except ValueError as exc:
                    reject(L3CompositionError, str(exc))
                if not writes:
                    reject(L3AuthorizationRejected,
                           "implementation must declare a nonempty write region")
                if not patch_refs and not artifact_refs:
                    reject(L3CompositionError,
                           "implementation requires patch_refs or artifact_refs")
                try:
                    local_checks = _mapping_refs(
                        "local_checks", implementation.get("local_checks"),
                    )
                except ValueError as exc:
                    reject(L3CompositionError, str(exc))
                local_passed = implementation.get("local_passed")
                if type(local_passed) is not bool:
                    reject(L3CompositionError,
                           "local_passed must be explicit true or false")
                failure_class = implementation.get("failure_class")
                if failure_class is not None:
                    try:
                        failure_class = _identifier("failure_class", failure_class)
                    except ValueError as exc:
                        reject(L3CompositionError, str(exc))
                    if failure_class not in FAILURE_CLASSES:
                        reject(L3FlowbackRejected,
                               "unknown failure_class; expected behavior, requirement, or context",
                               {"failure_class": failure_class})
                try:
                    failure_evidence_refs = _refs(
                        "failure_evidence_refs",
                        implementation.get("failure_evidence_refs", ()),
                        allow_empty=True,
                    )
                except ValueError as exc:
                    reject(L3CompositionError, str(exc))
                responsible_node_id = implementation.get("responsible_node_id")
                if responsible_node_id is not None:
                    try:
                        responsible_node_id = _identifier(
                            "responsible_node_id", responsible_node_id,
                        )
                    except ValueError as exc:
                        reject(L3CompositionError, str(exc))
                try:
                    input_refs = _refs(
                        "input_refs", implementation.get("input_refs", ()),
                        allow_empty=True,
                    )
                except ValueError as exc:
                    reject(L3CompositionError, str(exc))
                tokens_used = implementation.get("tokens_used", 0)
                if type(tokens_used) is not int or tokens_used < 0:
                    reject(L3CompositionError,
                           "tokens_used must be a nonnegative integer")
                candidate_id = implementation.get("candidate_id")
                try:
                    if candidate_id is None:
                        candidate_id = "l3-candidate:" + work["invocation_id"]
                    else:
                        candidate_id = _identifier("candidate_id", candidate_id)
                except ValueError as exc:
                    reject(L3CompositionError, str(exc))
                reason = implementation.get("reason")
                try:
                    if reason is None:
                        reason = (
                            f"L3 local verification "
                            f"{'passed' if local_passed else 'failed'} on node {node_id}"
                        )
                    else:
                        reason = _identifier("reason", reason)
                    for name, value in (("change_kind", change_kind),
                                        ("change_ref", change_ref),
                                        ("feedback_ref", feedback_ref)):
                        if value is not None:
                            _identifier(name, value)
                except ValueError as exc:
                    reject(L3CompositionError, str(exc))

                round_input_refs = tuple(sorted({
                    work["behavior_ref"], *work["behavior_evidence_refs"],
                    *work["dependency_bindings"].values(), *input_refs,
                }))
                round_output_refs = tuple(sorted({*patch_refs, *artifact_refs}))
                round_validator_refs = tuple(sorted({
                    *local_checks.values(), *failure_evidence_refs,
                }))
                state_ref = f"l3:{work_item_id}:{'PASS' if local_passed else 'FAIL'}"
                round_invocation_id = f"l3-round:{work['invocation_id']}"

                if work["status"] in ("DONE", "FAILED"):
                    flow_row = (self._get_flow_row(db, work["flowback_id"])
                                if work["flowback_id"] else None)
                    round_row = db.execute(
                        "SELECT candidate_id, change_kind, change_ref, feedback_ref, role, "
                        "input_refs, output_refs, validator_refs, tokens_used "
                        "FROM node_round_items WHERE run_id=? AND work_item_id=?",
                        (self.run_id, work["round_work_item_id"]),
                    ).fetchone()
                    flow = None if flow_row is None else _flow_dict(flow_row)
                    matches = (
                        work["writes"] == writes
                        and work["patch_refs"] == patch_refs
                        and work["artifact_refs"] == artifact_refs
                        and work["local_checks"] == local_checks
                        and work["local_verification"] == ("PASS" if local_passed else "FAIL")
                        and work["failure_class"] == failure_class
                        and work["input_refs"] == round_input_refs
                        and work["output_refs"] == round_output_refs
                        and work["validator_refs"] == round_validator_refs
                        and work["error"] == (None if local_passed else reason)
                        and round_row is not None
                        and round_row[0] == candidate_id
                        and round_row[1] == change_kind
                        and round_row[2] == change_ref
                        and round_row[3] == feedback_ref
                        and round_row[4] == "L3"
                        and tuple(json.loads(round_row[5])) == round_input_refs
                        and tuple(json.loads(round_row[6])) == round_output_refs
                        and tuple(json.loads(round_row[7])) == round_validator_refs
                        and round_row[8] == tokens_used
                        and (
                            (local_passed and flow is None)
                            or (not local_passed and flow is not None
                                and flow["responsible_node_id"] == responsible_node_id
                                and flow["failure_class"] == failure_class
                                and flow["evidence_refs"] == failure_evidence_refs)
                        )
                    )
                    if matches:
                        result = work
                    else:
                        event = self._log_event(
                            db, task_id=task_id, node_id=node_id,
                            event="INVOCATION_CONFLICT",
                            detail={"work_item_id": work_item_id,
                                    "invocation_id": work["invocation_id"]},
                        )
                        error = L3InvocationConflict(
                            "work item already finalized with different payload",
                            event_id=event["event_id"],
                        )
                    raise _AbortRejection()

                graph = self.graphs._load(db, task_id)
                if graph is None:
                    raise KeyError(task_id)
                nodes = {item.node_id: item for item in graph.nodes}
                if node_id not in nodes:
                    raise KeyError(node_id)
                node = nodes[node_id]
                if (graph.revision != work["graph_revision"]
                        or graph.node_version(node_id) != work["node_version"]
                        or _node_contract_hash(node) != work["node_contract_hash"]):
                    reject(L3EligibilityRejected, "node contract changed since claim",
                           {"claimed_revision": work["graph_revision"],
                            "current_revision": graph.revision,
                            "claimed_node_version": work["node_version"],
                            "current_node_version": graph.node_version(node_id)})
                if graph.evidence_for(node_id) is not None:
                    reject(L3EligibilityRejected, "node is already verified",
                           {"node_id": node_id})
                outside = sorted(set(writes) - set(node.scope.writes))
                if outside:
                    reject(L3AuthorizationRejected, "writes exceed node region",
                           {"outside_writes": outside,
                            "node_writes": sorted(node.scope.writes)})
                unauthorized = sorted(set(writes) - set(work["authorized_writes"]))
                if unauthorized:
                    reject(L3AuthorizationRejected, "writes exceed authorization",
                           {"unauthorized_writes": unauthorized})

                require_readable("patch_refs", patch_refs, L3CompositionError)
                require_readable("artifact_refs", artifact_refs, L3CompositionError)
                require_readable(
                    "local_checks", tuple(local_checks.values()), L3CompositionError,
                )
                require_readable(
                    "failure_evidence_refs", failure_evidence_refs,
                    L3FlowbackRejected,
                )

                if local_passed:
                    if (failure_class is not None or failure_evidence_refs
                            or responsible_node_id is not None):
                        reject(L3CompositionError,
                               "passing implementation cannot carry a failure classification or flowback")
                    missing = sorted(
                        set(node.verification_conditions) - set(local_checks)
                    )
                    if missing:
                        reject(L3CompositionError,
                               "local PASS requires evidence for every verification condition",
                               {"missing_checks": missing})
                else:
                    if failure_class is None:
                        reject(L3FlowbackRejected,
                               "local failure requires an explicit failure_class in "
                               "behavior/requirement/context")
                    if not failure_evidence_refs:
                        reject(L3FlowbackRejected,
                               "local failure requires failure_evidence_refs")
                    if responsible_node_id is None or responsible_node_id not in nodes:
                        reject(L3FlowbackRejected,
                               "local failure requires a responsible_node_id present in the graph",
                               {"responsible_node_id": responsible_node_id})

                round_record, round_error = self.rounds._submit_in_tx(
                    db, task_id=task_id, node_id=node_id, role="L3", attempt=None,
                    invocation_id=round_invocation_id, candidate_id=candidate_id,
                    input_refs=round_input_refs, output_refs=round_output_refs,
                    validator_refs=round_validator_refs, feedback_ref=feedback_ref,
                    change_kind=change_kind, change_ref=change_ref,
                    state_ref=state_ref, tokens_used=tokens_used,
                )
                if round_error is not None:
                    error = round_error
                    raise _AbortRejection()
                status = "DONE" if local_passed else "FAILED"
                local_verification = "PASS" if local_passed else "FAIL"
                error_text = None if local_passed else reason
                flowback_id = None
                if not local_passed:
                    flowback_id = "l3-flow:" + digest(
                        [self.run_id, task_id, node_id, work_item_id, failure_class]
                    )
                now = _utc_now()
                attribution_ref = None
                if flowback_id is not None:
                    target_role = FAILURE_TARGETS[failure_class]
                    attribution = attribute_failure(
                        self.store.read, graph=graph, source_kind="local_check",
                        failure_class=failure_class, responsible_node_id=responsible_node_id,
                        evidence_refs=failure_evidence_refs,
                    )
                    attribution_ref = digest(attribution)
                    db.execute(
                        "INSERT INTO l3_comp_flows(flowback_id,run_id,task_id,node_id,"
                        "responsible_node_id,failure_class,target_role,evidence_refs,"
                        "reason,work_item_id,order_id,graph_revision,node_version,status,"
                        "training_eligible,production_enabled,created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (flowback_id, self.run_id, task_id, node_id,
                         responsible_node_id, failure_class, target_role,
                         canonical(list(failure_evidence_refs)), reason,
                         work_item_id, None, graph.revision, work["node_version"],
                         "OPEN", 0, 0, now),
                    )
                db.execute(
                    "UPDATE l3_comp_work SET status=?, local_verification=?, writes=?, "
                    "patch_refs=?, artifact_refs=?, local_checks=?, input_refs=?, "
                    "output_refs=?, validator_refs=?, failure_class=?, flowback_id=?, "
                    "round_work_item_id=?, error=?, updated_at=? "
                    "WHERE run_id=? AND work_item_id=? AND status='CLAIMED'",
                    (status, local_verification, canonical(list(writes)),
                     canonical(list(patch_refs)), canonical(list(artifact_refs)),
                     canonical(local_checks), canonical(list(round_input_refs)),
                     canonical(list(round_output_refs)),
                     canonical(list(round_validator_refs)), failure_class,
                     flowback_id, round_record["work_item_id"], error_text, now,
                     self.run_id, work_item_id),
                )
                self._log_event(
                    db, task_id=task_id, node_id=node_id, event="L3_COMPLETED",
                    detail={"work_item_id": work_item_id, "status": status,
                            "local_verification": local_verification,
                            "graph_status": graph.status(node_id),
                            "flowback_id": flowback_id,
                            "round_work_item_id": round_record["work_item_id"]},
                )
                if flowback_id is not None:
                    self._log_event(
                        db, task_id=task_id, node_id=node_id, event="FLOWBACK_RECORDED",
                        detail={"flowback_id": flowback_id, "node_id": node_id,
                                "responsible_node_id": responsible_node_id,
                                "failure_class": failure_class,
                                "target_role": target_role,
                                "attribution_ref": attribution_ref,
                                "evidence_refs": list(failure_evidence_refs)},
                    )
                    self._log_event(
                        db, task_id=task_id, node_id=node_id, event="FAILURE_ATTRIBUTED",
                        detail={"flowback_id": flowback_id, "attribution_ref": attribution_ref,
                                "attributed_role": attribution["role"],
                                "status": attribution["status"]},
                    )
                result = _work_dict(self._get_work_row(db, work_item_id))
            except _AbortRejection:
                pass
        if error is not None:
            raise error
        if flowback_id is not None and attribution_ref is not None:
            self.store.artifact(attribution)
        return result

    def _latest_l3_work(self, db, task_id, node_id, graph_revision, node_version):
        row = db.execute(
            f"SELECT {', '.join(WORK_COLUMNS)} FROM l3_comp_work "
            "WHERE run_id=? AND task_id=? AND node_id=? AND graph_revision=? "
            "AND node_version=? ORDER BY rowid DESC LIMIT 1",
            (self.run_id, task_id, node_id, graph_revision, node_version),
        ).fetchone()
        return None if row is None else _work_dict(row)

    @staticmethod
    def _producer_closure(nodes, node_id):
        seen = set()
        pending = [node_id]
        while pending:
            current = pending.pop()
            for edge in nodes[current].dependencies:
                if edge.producer_id not in seen:
                    seen.add(edge.producer_id)
                    pending.append(edge.producer_id)
        return seen

    def create_composition_order(self, *, task_id, invocation_id, artifacts,
                                 graph_revision=None, original_obligations=(),
                                 global_verification=None, extra_inputs=None,
                                 consumer_id=None):
        """Explicitly wire terminal node artifacts into a deterministic order."""
        task_id = _identifier("task_id", task_id)
        invocation_id = _identifier("invocation_id", invocation_id)
        if consumer_id is not None:
            _identifier("consumer_id", consumer_id)
            if graph_revision is None or original_obligations or global_verification or extra_inputs:
                raise ValueError("scoped composition requires a current revision and wiring only")
        if isinstance(artifacts, str):
            raise ValueError("artifacts must be a collection")
        try:
            raw_artifacts = tuple(artifacts)
        except TypeError as error:
            raise ValueError("artifacts must be a collection") from error
        if graph_revision is not None and (
            type(graph_revision) is not int or graph_revision < 1
        ):
            raise ValueError("graph_revision must be a positive integer")
        rewrite = _find_forbidden_key(
            {
                "artifacts": raw_artifacts,
                "original_obligations": original_obligations,
                "global_verification": global_verification,
                "extra_inputs": extra_inputs,
            },
            WHOLE_TASK_REWRITE_FIELDS,
        )
        if rewrite:
            message = f"composition may not request whole-task rewrite field: {rewrite}"
            event = self._record_event(
                task_id=task_id, node_id=None, event="COMPOSITION_REJECTED",
                detail={"reason": message, "field": rewrite},
            )
            raise CompositionRewriteRejected(
                message, detail={"field": rewrite}, event_id=event["event_id"],
            )
        error = None
        order = None
        try:
            normalized_artifacts = [
                _normalize_artifact(item, index)
                for index, item in enumerate(raw_artifacts)
            ]
            normalized_obligations = _normalize_original_obligations(original_obligations)
            normalized_global = _normalize_global_verification(global_verification)
            normalized_extra = _normalize_extra_inputs(extra_inputs)
        except ValueError as exc:
            event = self._record_event(
                task_id=task_id, node_id=None, event="COMPOSITION_REJECTED",
                detail={"reason": str(exc)},
            )
            raise L3CompositionError(
                str(exc), detail={"reason": str(exc)}, event_id=event["event_id"],
            ) from exc
        payload = {
            "task_id": task_id,
            "graph_revision": graph_revision,
            "artifacts": normalized_artifacts,
            "original_obligations": normalized_obligations,
            "global_verification": normalized_global,
            "extra_inputs": normalized_extra,
        }
        if consumer_id is not None:
            payload["consumer_id"] = consumer_id
        payload_text = canonical(payload)
        safe(json.loads(payload_text))
        self._prepare_or_selections(task_id, graph_revision=graph_revision)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = self._order_by_invocation(db, invocation_id)
            if existing is not None:
                graph = self.graphs._load(db, task_id)
                if graph is None:
                    raise KeyError(task_id)
                current_revision = graph.revision
                if (current_revision != existing["graph_revision"]
                        and (consumer_id is not None or graph_revision != existing["graph_revision"])):
                    detail = {
                        "invocation_id": invocation_id,
                        "reason_code": "STALE_COMPOSITION",
                        "existing_order_id": existing["order_id"],
                        "existing_graph_revision": existing["graph_revision"],
                        "current_graph_revision": current_revision,
                    }
                    event = self._log_event(
                        db, task_id=task_id, node_id=None,
                        event="COMPOSITION_REJECTED",
                        detail=detail | {"reason": "STALE_COMPOSITION"},
                    )
                    error = L3StaleComposition(
                        "STALE_COMPOSITION: composition invocation belongs to a different graph revision",
                        detail=detail, event_id=event["event_id"],
                    )
                elif canonical(existing["payload"]) != payload_text:
                    event = self._log_event(
                        db, task_id=task_id, node_id=None, event="INVOCATION_CONFLICT",
                        detail={"invocation_id": invocation_id,
                                "existing_order_id": existing["order_id"]},
                    )
                    error = L3InvocationConflict(
                        "composition invocation already recorded with different payload",
                        event_id=event["event_id"],
                    )
                elif (graph_revision == existing["graph_revision"]
                      and current_revision != existing["graph_revision"]):
                    historical = dict(existing)
                    historical["historical"] = True
                    historical["current_graph_revision"] = current_revision
                    order = historical
                elif consumer_id is not None:
                    order, error = self._create_order_in_tx(
                        db, task_id=task_id, invocation_id=invocation_id,
                        artifacts=normalized_artifacts, graph_revision=graph_revision,
                        original_obligations=normalized_obligations,
                        global_verification=normalized_global, extra_inputs=normalized_extra,
                        payload_text=payload_text, consumer_id=consumer_id, existing=existing,
                    )
                elif existing["status"] != "PASS":
                    order = existing
                else:
                    graph = self.graphs._load(db, task_id, existing["graph_revision"])
                    # Evidence may have been added after the order at the same revision.
                    verified_artifacts = (
                        art for art in normalized_artifacts
                        if existing["node_results"][art["node_id"]]["graph_verified"]
                    )
                    error = self._verified_artifact_conflict(
                        db, graph, verified_artifacts,
                    )
                    if error is None:
                        order = existing
            else:
                order, error = self._create_order_in_tx(
                    db, task_id=task_id, invocation_id=invocation_id,
                    artifacts=normalized_artifacts,
                    graph_revision=graph_revision,
                    original_obligations=normalized_obligations,
                    global_verification=normalized_global,
                    extra_inputs=normalized_extra,
                    payload_text=payload_text,
                    consumer_id=consumer_id,
                )
        if error is not None:
            raise error
        if isinstance(order, Mapping) and isinstance(order.get("failure_attribution"), Mapping):
            self.store.artifact(order["failure_attribution"])
        return order

    def _composition_conflict(self, db, task_id, conflict_type, responsible_node_id,
                              responsible_nodes, message, extra=None):
        detail = {
            "conflict_type": conflict_type,
            "responsible_node_id": responsible_node_id,
            "responsible_nodes": list(responsible_nodes),
            "reason": message,
            **(extra or {}),
        }
        event = self._log_event(
            db, task_id=task_id, node_id=responsible_node_id,
            event="COMPOSITION_REJECTED", detail=detail,
        )
        return CompositionConflict(
            message, conflict_type=conflict_type,
            responsible_node_id=responsible_node_id,
            responsible_nodes=responsible_nodes,
            detail=detail, event_id=event["event_id"],
        )

    def _verified_artifact_conflict(self, db, graph, artifacts):
        for art in artifacts:
            node_id, port = art["node_id"], art["port"]
            evidence = graph.evidence_for(node_id)
            if evidence is None:
                continue
            expected_ref = dict(evidence.outputs).get(port)
            actual_ref = art["artifact_ref"]
            if actual_ref != expected_ref:
                return self._composition_conflict(
                    db, graph.task_id, "artifact_ref", node_id, (node_id,),
                    f"artifact reference does not match verified output of {node_id}.{port}",
                    {"port": port, "expected_artifact_ref": expected_ref,
                     "actual_artifact_ref": actual_ref},
                )
        return None

    def _check_contribution(self, graph, node, work, index):
        proof = graph.evidence_for(node.node_id)
        if not all(self._evidence_is_readable(ref) for _, ref in proof.passed_checks):
            return "implementation_evidence", "composition check evidence is unreadable"
        if work is not None:
            if (work["status"] != "DONE" or work["local_verification"] != "PASS"
                    or work["node_contract_hash"] != _node_contract_hash(node)
                    or work["dependency_bindings"] != graph.dependency_outputs(node.node_id)
                    or work["local_checks"] != dict(proof.passed_checks)):
                return "implementation_evidence", "implementation does not match current contribution evidence"
            if (not set(node.scope.reads) <= set(work["authorized_reads"])
                    or not set(node.scope.writes) <= set(work["authorized_writes"])
                    or not set(work["writes"]) <= set(node.scope.writes)):
                return "scope_overlap", "implementation contribution exceeds its authorization"
        for port in node.outputs:
            art = index.get((node.node_id, port.name))
            if art is None:
                continue  # The required-output check records the missing port.
            try:
                binding = self.store.read(art["artifact_ref"])
                if (not isinstance(binding, dict) or binding.get("port") != port.name
                        or binding.get("kind") != port.kind or "value" not in binding):
                    return "artifact_binding", "output binding does not match its declared port"
                if work is None:
                    if "implementation_work" in binding:
                        return "implementation_evidence", "implementation output lacks its work record"
                else:
                    raw_ref = binding["artifact_ref"]
                    if (raw_ref not in work["patch_refs"]
                            or binding != implementation_binding(port, self.store.read(raw_ref),
                                                                 raw_ref, work["work_item_id"])):
                        return "artifact_binding", "output differs from the verified implementation artifact"
            except (KeyError, TypeError, ValueError, OSError):
                return "artifact_binding", "complete verified output binding is unavailable"
        return None

    @staticmethod
    def _authorized_shared_read(reader, work, writer_id, resources, index):
        if work is None or not set(resources) <= set(work["authorized_reads"]):
            return False
        return any(
            edge.producer_id == writer_id
            and (art := index.get((writer_id, edge.output_port))) is not None
            and work["dependency_bindings"].get(edge.input_port) == art["artifact_ref"]
            and art["artifact_ref"] in work["input_refs"]
            for edge in reader.dependencies
        )

    def _prepare_or_selections(self, task_id, *, graph_revision=None):
        """Persist Runtime-derived unique OR credentials before a write tx."""
        from . import or_selection
        with closing(self.store.connect()) as db:
            graph = self.graphs._load(db, task_id)
            if graph is None:
                return
            if graph_revision is not None and graph.revision != graph_revision:
                return
            for node in graph.nodes:
                duties = [duty for duty in node.obligations
                          if duty.mode == "OR" and duty.children]
                if not duties:
                    continue
                try:
                    existing = or_selection.node_selections(
                        db, self.store, run_id=self.run_id, graph=graph,
                        node_id=node.node_id,
                    ).get(node.node_id, {})
                except or_selection.SelectionRejected:
                    raise
                except (ValueError, OSError):
                    existing = {}
                for obligation in duties:
                    candidates = or_selection.legal_candidates(
                        graph, obligation, read=self.store.read,
                    )
                    if len(candidates) != 1 or obligation.obligation_id in existing:
                        continue
                    outcome = or_selection.resolve_selection(
                        graph, node, obligation, run_id=self.run_id,
                        read=self.store.read,
                    )
                    if outcome["status"] != "SELECTED":
                        continue
                    or_selection.store_selection(
                        self.store, run_id=self.run_id, graph=graph, node=node,
                        obligation=obligation, credential=outcome["credential"],
                    )

    def _create_order_in_tx(self, db, *, task_id, invocation_id, artifacts,
                            graph_revision, original_obligations,
                            global_verification, extra_inputs, payload_text, consumer_id=None,
                            existing=None):
        def reject(conflict_type, responsible_node_id, responsible_nodes,
                   message, extra=None):
            return None, self._composition_conflict(
                db, task_id, conflict_type, responsible_node_id, responsible_nodes,
                message, extra,
            )

        graph = self.graphs._load(db, task_id)
        if graph is None:
            raise KeyError(task_id)
        if graph_revision is not None and graph.revision != graph_revision:
            return reject(
                "graph_version", graph.root_id, (graph.root_id,),
                "graph revision does not match requested revision",
                {"requested_revision": graph_revision,
                 "current_revision": graph.revision},
            )
        from . import or_selection
        try:
            selections = or_selection.graph_selections(
                db, self.store, run_id=self.run_id, graph=graph, strict=True,
            )
        except or_selection.SelectionRejected as error:
            return reject(
                "selection_rejected", graph.root_id, (graph.root_id,), str(error),
            )
        nodes = {node.node_id: node for node in graph.nodes}
        root_id = graph.root_id
        scoped = consumer_id is not None
        if scoped:
            if consumer_id not in nodes:
                return reject("unknown_node", consumer_id, (consumer_id,), "unknown composition consumer")
            try:
                contributor_ids = set(graph.composition_contributors(
                    consumer_id, selections=selections,
                ))
            except ValueError as error:
                return reject("contribution", consumer_id, (consumer_id,), str(error))
            contribution_nodes = [node for node in graph.nodes if node.node_id in contributor_ids]
            active_nodes = contribution_nodes
            consumers = [*contribution_nodes, nodes[consumer_id]]
        else:
            # Non-scoped composition includes only actual contributions and
            # their real dependency closure. An unselected OR branch does not
            # carry artifact or obligation duties.
            contributor_ids = {root_id}
            pending = [root_id]
            while pending:
                current = nodes[pending.pop()]
                related = {edge.producer_id for edge in current.dependencies}
                for duty in current.obligations:
                    if duty.mode != "OR":
                        related.update(duty.children)
                        continue
                    try:
                        related.update(graph.contributing_children(
                            current.node_id, duty, selections,
                        ))
                    except ValueError as error:
                        return reject(
                            "selection_rejected", current.node_id,
                            (current.node_id,), str(error),
                        )
                for child in sorted(related - contributor_ids):
                    contributor_ids.add(child)
                    pending.append(child)
            contribution_nodes = [node for node in graph.nodes if node.node_id in contributor_ids]
            active_nodes = list(graph.nodes)
            consumers = contribution_nodes
        for node in contribution_nodes:
            for duty in node.obligations:
                if duty.mode != "OR" or not duty.children:
                    continue
                candidates = or_selection.legal_candidates(
                    graph, duty, read=self.store.read,
                )
                if not candidates:
                    continue
                selected = (selections.get(node.node_id) or {}).get(duty.obligation_id)
                if selected is None:
                    return reject(
                        "selection_rejected", node.node_id, (node.node_id,),
                        "OR contribution requires a current selection credential",
                    )
                if selected not in {item["node_id"] for item in candidates}:
                    return reject(
                        "selection_rejected", node.node_id, (node.node_id,),
                        "OR selection names an unavailable contribution",
                    )
        gv_responsible = global_verification.get("responsible_node_id")
        if gv_responsible is not None and gv_responsible not in nodes:
            return reject(
                "unknown_node", gv_responsible, (gv_responsible,),
                f"global verification references unknown responsible node {gv_responsible}",
            )
        if global_verification["provided"]:
            for check_ref in global_verification["check_refs"]:
                if not self._evidence_is_readable(check_ref):
                    return reject(
                        "unreadable_global_check", root_id, (root_id,),
                        "global verification check reference is unreadable",
                        {"check_ref": check_ref},
                    )
        index = {}
        artifact_reads = defaultdict(set)
        artifact_writes = defaultdict(set)
        for art in artifacts:
            node_id = art["node_id"]
            if node_id not in nodes:
                return reject(
                    "unknown_node", node_id, (node_id,),
                    f"artifact references unknown node {node_id}",
                    {"port": art["port"]},
                )
            if node_id not in contributor_ids:
                return reject("contribution", node_id, (node_id,), "artifact is outside contribution closure")
            node = nodes[node_id]
            if art["port"] not in {port.name for port in node.outputs}:
                return reject(
                    "unknown_port", node_id, (node_id,),
                    f"node {node_id} does not declare output port {art['port']}",
                    {"port": art["port"]},
                )
            expected_version = graph.node_version(node_id)
            if scoped and (art["port_version"] is None or art["graph_revision"] is None):
                return reject("port_version", node_id, (node_id,),
                              "composition artifact requires explicit versions")
            port_version = (art["port_version"]
                            if art["port_version"] is not None else expected_version)
            if port_version != expected_version:
                return reject(
                    "port_version", node_id, (node_id,),
                    f"port version mismatch for node {node_id} port {art['port']}",
                    {"expected_port_version": expected_version,
                     "actual_port_version": port_version, "port": art["port"]},
                )
            artifact_revision = (art["graph_revision"]
                                 if art["graph_revision"] is not None else graph.revision)
            if artifact_revision != graph.revision:
                return reject(
                    "graph_version", node_id, (node_id,),
                    f"artifact graph revision mismatch for node {node_id}",
                    {"expected_graph_revision": graph.revision,
                     "actual_graph_revision": artifact_revision},
                )
            if not self._evidence_is_readable(art["artifact_ref"]):
                return reject(
                    "unreadable_artifact", node_id, (node_id,),
                    f"artifact reference for node {node_id} is unreadable",
                    {"port": art["port"], "artifact_ref": art["artifact_ref"]},
                )
            key = (node_id, art["port"])
            resolved = {
                "node_id": node_id, "port": art["port"],
                "artifact_ref": art["artifact_ref"],
                "port_version": port_version,
                "graph_revision": artifact_revision,
                "reads": list(art["reads"]), "writes": list(art["writes"]),
            }
            if key in index:
                if index[key] != resolved:
                    return reject(
                        "port_version", node_id, (node_id,),
                        f"conflicting artifacts for node {node_id} port {art['port']}",
                        {"existing": index[key], "incoming": resolved},
                    )
                continue
            index[key] = resolved
            artifact_reads[node_id].update(art["reads"])
            artifact_writes[node_id].update(art["writes"])

        conflict = self._verified_artifact_conflict(db, graph, index.values())
        if conflict is not None:
            return None, conflict

        leaf_ids = [
            node.node_id for node in contribution_nodes
            if not graph.children_of(node.node_id)
        ]
        node_results = {}
        l3_by_node = {}
        for node in active_nodes:
            node_id = node.node_id
            proof = graph.evidence_for(node_id)
            verified = proof is not None
            latest = self._latest_l3_work(
                db, task_id, node_id, proof.revision if scoped else graph.revision,
                graph.node_version(node_id),
            )
            l3_terminal = (
                latest is not None and latest["status"] == "DONE"
                and latest["local_verification"] == "PASS"
            )
            # A failed L3 attempt can be followed by a valid L2 contribution.
            l3_by_node[node_id] = latest if not scoped or l3_terminal else None
            if graph.children_of(node_id) and node_id != root_id:
                legal_terminal = verified
            else:
                legal_terminal = verified or l3_terminal
            node_results[node_id] = {
                "node_id": node_id,
                "graph_status": graph.status(node_id),
                "graph_verified": verified,
                "l3_status": None if latest is None else latest["status"],
                "l3_local_verification": (
                    None if latest is None else latest["local_verification"]
                ),
                "legal_terminal": legal_terminal,
                "business_pass": verified,
                "outputs": {},
            }
            if node_id != root_id and not legal_terminal:
                observed = ("no L3 work" if latest is None
                            else f"L3 {latest['status']}/{latest['local_verification']}")
                return reject(
                    "not_terminal", node_id, (node_id,),
                    f"node {node_id} is not in a legal terminal state",
                    {"graph_status": graph.status(node_id), "observed": observed},
                )

        for consumer in consumers:
            for edge in consumer.dependencies:
                if not node_results[edge.producer_id]["graph_verified"]:
                    return reject(
                        "unverified_input_artifact", edge.producer_id,
                        tuple(sorted({edge.producer_id, consumer.node_id})),
                        f"graph evidence is required to consume output of {edge.producer_id}",
                        {"consumer_id": consumer.node_id,
                         "input_port": edge.input_port,
                         "output_port": edge.output_port},
                    )

        scopes = {}
        for node in contribution_nodes:
            node_id = node.node_id
            base_reads = set(node.scope.reads)
            base_writes = set(node.scope.writes)
            latest = l3_by_node[node_id]
            if (latest is not None and latest["status"] == "DONE"
                    and latest["local_verification"] == "PASS"):
                actual_writes = set(latest["writes"]) if latest["writes"] else base_writes
            else:
                actual_writes = base_writes
            reads = base_reads | artifact_reads[node_id]
            writes = actual_writes | artifact_writes[node_id]
            if scoped:
                # A checker reporting fewer writes cannot remove a declared reservation.
                writes |= base_writes
                error = self._check_contribution(graph, node, latest, index)
                if error:
                    conflict_type, message = error
                    return reject(conflict_type, node_id, (node_id,), message)
            outside = sorted((writes - base_writes) | (reads - base_reads if scoped else set()))
            if outside:
                return reject(
                    "scope_overlap", node_id, (node_id,),
                    f"node {node_id} accesses resources outside its node region during composition"
                    if scoped else f"node {node_id} writes outside its node region during composition",
                    {"outside_access" if scoped else "outside_writes": outside},
                )
            scopes[node_id] = {"reads": sorted(reads), "writes": sorted(writes)}

        for left_index, left_id in enumerate(leaf_ids):
            for right_id in leaf_ids[left_index + 1:]:
                shared = sorted(
                    set(scopes[left_id]["writes"]) & set(scopes[right_id]["writes"])
                )
                if shared:
                    return reject(
                        "scope_overlap", left_id, (left_id, right_id),
                        f"read/write scope overlap between {left_id} and {right_id}",
                        {"resource": shared,
                         "conflicting_nodes": [left_id, right_id]},
                    )
        for writer_id in leaf_ids:
            writes = set(scopes[writer_id]["writes"])
            if not writes:
                continue
            for reader_id in leaf_ids:
                if reader_id == writer_id:
                    continue
                shared = sorted(writes & set(scopes[reader_id]["reads"]))
                if not shared:
                    continue
                if scoped and self._authorized_shared_read(nodes[reader_id], l3_by_node[reader_id],
                                                          writer_id, shared, index):
                    continue
                if not scoped and writer_id in self._producer_closure(nodes, reader_id):
                    continue
                return reject(
                    "scope_overlap", writer_id, (writer_id, reader_id),
                    f"unwired read/write scope overlap between {writer_id} and {reader_id}",
                    {"resource": shared, "writer_id": writer_id,
                     "reader_id": reader_id},
                )

        bindings = []
        node_inputs = defaultdict(dict)
        required_outputs = set()
        consumers_of = defaultdict(list)
        output_nodes = contributor_ids if scoped else leaf_ids
        for producer_id in output_nodes:
            for port in nodes[producer_id].outputs:
                required_outputs.add((producer_id, port.name))
        for node in consumers:
            for edge in node.dependencies:
                required_outputs.add((edge.producer_id, edge.output_port))
                consumers_of[(edge.producer_id, edge.output_port)].append(
                    (node.node_id, edge.input_port)
                )
        for producer_id, port_name in sorted(required_outputs):
            if (producer_id, port_name) in index:
                continue
            consumers = consumers_of.get((producer_id, port_name), [])
            responsible = tuple(sorted({
                producer_id, *(consumer_id for consumer_id, _ in consumers),
            }))
            if consumers:
                consumer_id, input_port = consumers[0]
                return reject(
                    "missing_input_artifact", producer_id, responsible,
                    f"missing input artifact for node {consumer_id} input "
                    f"'{input_port}' from {producer_id}.{port_name}",
                    {"consumer_id": consumer_id, "input_port": input_port,
                     "producer_id": producer_id, "output_port": port_name},
                )
            return reject(
                "missing_input_artifact", producer_id, responsible,
                f"missing output artifact for node {producer_id} port '{port_name}'",
                {"producer_id": producer_id, "output_port": port_name},
            )
        for node in consumers:
            for edge in node.dependencies:
                art = index[(edge.producer_id, edge.output_port)]
                bindings.append({
                    "producer_id": edge.producer_id,
                    "output_port": edge.output_port,
                    "input_port": edge.input_port,
                    "consumer_id": node.node_id,
                    "artifact_ref": art["artifact_ref"],
                    "port_version": art["port_version"],
                    "graph_revision": art["graph_revision"],
                })
                node_inputs[node.node_id][edge.input_port] = art["artifact_ref"]

        node_outputs = {}
        for node in active_nodes:
            outputs = {}
            evidence = graph.evidence_for(node.node_id)
            if evidence is not None:
                outputs.update(dict(evidence.outputs))
            for (artifact_node, port_name), art in index.items():
                if artifact_node == node.node_id:
                    outputs[port_name] = art["artifact_ref"]
            node_outputs[node.node_id] = outputs
            node_results[node.node_id]["outputs"] = outputs

        all_obligations = []
        for node in contribution_nodes:
            for obligation in node.obligations:
                closed = graph.obligation_closed(
                    node.node_id, obligation.obligation_id, selections=selections,
                )
                all_obligations.append({
                    "node_id": node.node_id,
                    "obligation_id": obligation.obligation_id,
                    "requirement": obligation.requirement,
                    "mode": obligation.mode,
                    "children": list(obligation.children),
                    "checks": list(obligation.checks),
                    "closed": closed,
                    "responsible_node_id": node.node_id,
                })

        original_records = []
        for item in original_obligations:
            match = None
            if item["obligation_id"] is not None:
                match = next((record for record in all_obligations
                              if record["obligation_id"] == item["obligation_id"]), None)
            if match is None:
                original_records.append({
                    "obligation_id": item["obligation_id"],
                    "requirement": item["requirement"],
                    "mapped": False,
                    "mapping_basis": "exact_obligation_id",
                    "matched_obligation_id": None,
                    "node_id": root_id,
                    "closed": False,
                    "responsible_node_id": root_id,
                })
                continue
            original_records.append({
                "obligation_id": item["obligation_id"],
                "requirement": item["requirement"] if item["requirement"] is not None else match["requirement"],
                "mapped": True,
                "mapping_basis": "exact_obligation_id",
                "matched_obligation_id": match["obligation_id"],
                "node_id": match["node_id"],
                "closed": match["closed"],
                "responsible_node_id": match["responsible_node_id"],
            })

        root = nodes[root_id]
        root_closed = not scoped and graph.evidence_for(root_id) is not None and all(
            graph.obligation_closed(
                root_id, obligation.obligation_id, selections=selections,
            )
            for obligation in root.obligations
        )
        unmet_original = [
            record for record in original_records
            if not (record["mapped"] and record["closed"])
        ]
        original_closed = not unmet_original
        global_passed = (
            global_verification["provided"]
            and global_verification["passed"]
            and bool(global_verification["check_refs"])
        )
        unclosed_obligations = [
            record for record in all_obligations if not record["closed"]
        ]
        pending_nodes = [consumer_id if scoped else root_id] if not root_closed else []
        partial_result = None
        responsible_node_id = None
        if not root_closed:
            overall_status = "UNKNOWN"
            root_business_pass = False
            terminal_nodes = sorted(
                node_id for node_id, result in node_results.items()
                if node_id != root_id and result["legal_terminal"]
            )
            partial_result = {
                "status": "UNKNOWN",
                "reason": "scoped_wiring_only" if scoped else "root_not_closed",
                "terminal_nodes": terminal_nodes,
                "pending_nodes": pending_nodes,
                "local_outputs": {
                    node_id: node_results[node_id]["outputs"]
                    for node_id in terminal_nodes
                },
                "unclosed_obligations": unclosed_obligations,
                "root_business_pass": False,
            }
        elif not global_verification["provided"]:
            overall_status = "UNKNOWN"
            root_business_pass = False
            responsible_node_id = root_id
            partial_result = {
                "status": "UNKNOWN",
                "reason": "overall verification not provided",
                "terminal_nodes": sorted(
                    node_id for node_id in node_results if node_id != root_id
                ),
                "pending_nodes": [],
                "unclosed_obligations": unclosed_obligations,
                "root_business_pass": False,
            }
        elif not global_passed:
            overall_status = "FAIL"
            root_business_pass = False
            responsible_node_id = (
                global_verification["responsible_node_id"] or root_id
            )
        elif not original_closed:
            overall_status = "FAIL"
            root_business_pass = False
            responsible_node_id = (
                unmet_original[0]["responsible_node_id"]
                if unmet_original else root_id
            )
        else:
            overall_status = "PASS"
            root_business_pass = True
            responsible_node_id = None

        order_id = "l3-order:" + digest([self.run_id, task_id, invocation_id])
        now = _utc_now()
        flowback_id = None
        composition_flow = None
        target_node = None
        primary_failure = None
        failures = []
        if overall_status == "FAIL":
            if not global_passed:
                flow_class = "behavior"
                flow_reason = "composition overall verification failed"
                flow_evidence = tuple(sorted(set(global_verification["check_refs"])))
                failures.append({
                    "branch": "global",
                    "failure_class": "behavior",
                    "responsible_node_id": (
                        global_verification["responsible_node_id"] or root_id
                    ),
                    "evidence_refs": list(flow_evidence),
                    "reason": flow_reason,
                })
            else:
                flow_class = "requirement"
                flow_reason = "composition original obligation check failed"
                flow_evidence = tuple(sorted({
                    "original-obligation:"
                    + (record["obligation_id"] or record["requirement"])
                    for record in unmet_original
                })) or (f"composition:{order_id}",)
            for record in unmet_original:
                ref = "original-obligation:" + (
                    record["obligation_id"] or record["requirement"]
                )
                failures.append({
                    "branch": "original_obligation",
                    "obligation_id": (
                        record["matched_obligation_id"] or record["obligation_id"]
                    ),
                    "failure_class": "requirement",
                    "responsible_node_id": record["responsible_node_id"],
                    "evidence_refs": [ref],
                    "reason": "composition original obligation check failed",
                })
            primary_failure = failures[0]
            flowback_id = "l3-comp-flow:" + digest(
                [self.run_id, task_id, order_id]
            )
            target_node = responsible_node_id or root_id
            composition_flow = {
                "flowback_id": flowback_id,
                "node_id": target_node,
                "responsible_node_id": target_node,
                "failure_class": flow_class,
                "target_role": FAILURE_TARGETS[flow_class],
                "evidence_refs": flow_evidence,
                "reason": flow_reason,
                "order_id": order_id,
                "graph_revision": graph.revision,
                "node_version": graph.node_version(target_node),
                "status": "OPEN",
                "created_at": now,
            }
        attribution_ref = None
        attribution_record = None
        if overall_status == "FAIL":
            attr_source = "global_verification" if not global_passed else "composition_original_obligation"
            attribution_record = attribute_failure(
                self.store.read, graph=graph, source_kind=attr_source,
                failure_class=flow_class, responsible_node_id=responsible_node_id,
                evidence_refs=flow_evidence,
            )
        result = {
            "kind": "WIRING_COMPOSITION",
            "deterministic": True,
            "requires_regeneration": False,
            "whole_task_rewrite": False,
            "retroactive_local_endorsement": False,
            "bindings": bindings,
            "node_inputs": {
                node_id: dict(values)
                for node_id, values in sorted(node_inputs.items())
            },
            "node_outputs": node_outputs,
            "scopes": scopes,
            "node_results": node_results,
            "obligations": all_obligations,
            "contributions": {
                "nodes": sorted(contributor_ids),
                "dependency_closure": sorted({
                    edge.producer_id for node in contribution_nodes for edge in node.dependencies
                }),
                "unselected_or_excluded": sorted(nodes.keys() - contributor_ids),
                "basis": "actual_obligations_and_real_dependency_closure",
            },
            "original_obligations": original_records,
            "global_verification": global_verification,
            "extra_inputs": extra_inputs,
            "root_closed": root_closed,
            "root_business_pass": root_business_pass,
            "overall_status": overall_status,
            "status": overall_status,
            "responsible_node_id": responsible_node_id,
            "flowback_id": flowback_id,
            "partial_result": partial_result,
            "conflicts": [],
            **({"failure_attribution": attribution_record} if attribution_record else {}),
        }
        if scoped:
            result.update(consumer_id=consumer_id, wiring_verified=True, formal_export=False)
        if existing is not None:
            if any(existing.get(key) != value for key, value in result.items()):
                return reject("order_evidence", consumer_id, (consumer_id,),
                              "stored scoped order differs from current wiring")
            return existing, None
        if overall_status == "FAIL":
            result["primary_failure"] = primary_failure
            result["failures"] = failures
        safe(result)
        db.execute(
            "INSERT INTO l3_comp_orders(run_id,order_id,task_id,invocation_id,"
            "graph_revision,status,kind,deterministic,requires_regeneration,"
            "payload,result,root_closed,root_business_pass,training_eligible,"
            "production_enabled,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.run_id, order_id, task_id, invocation_id, graph.revision,
             overall_status, "WIRING_COMPOSITION", 1, 0, payload_text,
             canonical(result), int(root_closed), int(root_business_pass),
             0, 0, now),
        )
        if composition_flow is not None:
            db.execute(
                "INSERT INTO l3_comp_flows(flowback_id,run_id,task_id,node_id,"
                "responsible_node_id,failure_class,target_role,evidence_refs,"
                "reason,work_item_id,order_id,graph_revision,node_version,status,"
                "training_eligible,production_enabled,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (flowback_id, self.run_id, task_id, target_node, target_node,
                 composition_flow["failure_class"],
                 composition_flow["target_role"],
                 canonical(list(composition_flow["evidence_refs"])),
                 composition_flow["reason"], None, order_id, graph.revision,
                 composition_flow["node_version"], "OPEN", 0, 0, now),
            )
            if attribution_record is not None:
                attribution_ref = digest(attribution_record)
                result["failure_attribution_ref"] = attribution_ref
                self._log_event(
                    db, task_id=task_id, node_id=target_node, event="FAILURE_ATTRIBUTED",
                    detail={"flowback_id": flowback_id, "attribution_ref": attribution_ref,
                            "attributed_role": attribution_record["role"],
                            "status": attribution_record["status"]},
                )
        self._log_event(
            db, task_id=task_id, node_id=None, event="COMPOSITION_RECORDED",
            detail={"order_id": order_id, "status": overall_status,
                    "root_closed": root_closed,
                    "root_business_pass": root_business_pass,
                    "bindings": len(bindings),
                    "flowback_id": flowback_id},
        )
        if composition_flow is not None:
            self._log_event(
                db, task_id=task_id, node_id=target_node,
                event="FLOWBACK_RECORDED",
                detail={"flowback_id": flowback_id, "order_id": order_id,
                        "failure_class": composition_flow["failure_class"],
                        "target_role": composition_flow["target_role"],
                        "responsible_node_id": target_node,
                        "evidence_refs": list(composition_flow["evidence_refs"])},
            )
        return _order_dict(self._get_order_row(db, order_id)), None

    def get_work(self, work_item_id):
        _identifier("work_item_id", work_item_id)
        with closing(self.store.connect()) as db:
            row = self._get_work_row(db, work_item_id)
        return None if row is None else _work_dict(row)

    def works(self, task_id, node_id=None):
        _identifier("task_id", task_id)
        if node_id is not None:
            _identifier("node_id", node_id)
        query = (
            f"SELECT {', '.join(WORK_COLUMNS)} FROM l3_comp_work "
            "WHERE run_id=? AND task_id=?"
        )
        args = (self.run_id, task_id)
        if node_id is not None:
            query += " AND node_id=?"
            args += (node_id,)
        query += " ORDER BY rowid"
        with closing(self.store.connect()) as db:
            rows = db.execute(query, args).fetchall()
        return [_work_dict(row) for row in rows]

    def get_flowback(self, flowback_id):
        _identifier("flowback_id", flowback_id)
        with closing(self.store.connect()) as db:
            row = self._get_flow_row(db, flowback_id)
        return None if row is None else _flow_dict(row)

    def flowbacks(self, task_id, node_id=None):
        _identifier("task_id", task_id)
        if node_id is not None:
            _identifier("node_id", node_id)
        query = (
            f"SELECT {', '.join(FLOW_COLUMNS)} FROM l3_comp_flows "
            "WHERE run_id=? AND task_id=?"
        )
        args = (self.run_id, task_id)
        if node_id is not None:
            query += " AND node_id=?"
            args += (node_id,)
        query += " ORDER BY rowid"
        with closing(self.store.connect()) as db:
            rows = db.execute(query, args).fetchall()
        return [_flow_dict(row) for row in rows]

    def get_order(self, order_id):
        _identifier("order_id", order_id)
        with closing(self.store.connect()) as db:
            row = self._get_order_row(db, order_id)
        return None if row is None else _order_dict(row)

    def get_order_by_invocation(self, invocation_id):
        _identifier("invocation_id", invocation_id)
        with closing(self.store.connect()) as db:
            return self._order_by_invocation(db, invocation_id)

    def orders(self, task_id):
        _identifier("task_id", task_id)
        with closing(self.store.connect()) as db:
            rows = db.execute(
                f"SELECT {', '.join(ORDER_COLUMNS)} FROM l3_comp_orders "
                "WHERE run_id=? AND task_id=? ORDER BY rowid",
                (self.run_id, task_id),
            ).fetchall()
        return [_order_dict(row) for row in rows]

    def events(self, task_id, node_id=None):
        _identifier("task_id", task_id)
        if node_id is not None:
            _identifier("node_id", node_id)
        query = (
            f"SELECT {', '.join(EVENT_COLUMNS)} FROM l3_comp_events "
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
