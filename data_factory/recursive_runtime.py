"""Role/1 runtime for state-driven execution on the node queue."""

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
import fcntl
import json
from time import time

from jsonschema import ValidationError

from behavior_proto.validator import validate as validate_behavior

from .common.schema import canonical, digest
from . import recursive_primitives
from .l0_recovery import L0Recovery
from .l1_decomposer import L1Decomposer
from .l2_reasoner import L2Reasoner
from .l3_composition import L3Composition
from .node_graph import NodeEvidence
from .node_rounds import RoundBudget, RoundBudgetExceeded
from .role_schema import (
    VERSION, decomposition_proposal, l0_answer, l0_input, l1_input, l1_proposal,
    l2_input, l2_output, l3_candidate, l3_input, validate_output,
)

BOUNDARY = {"training_eligible": False, "production_enabled": False}
SCHEMA = """
CREATE TABLE IF NOT EXISTS recursive_tasks (
    run_id TEXT, task_id TEXT, entry TEXT NOT NULL, input_ref TEXT NOT NULL,
    deadline REAL NOT NULL, status TEXT NOT NULL, limits TEXT NOT NULL,
    route_ref TEXT,
    PRIMARY KEY(run_id, task_id)
);
CREATE TABLE IF NOT EXISTS recursive_events (
    id INTEGER PRIMARY KEY, run_id TEXT, task_id TEXT, node_id TEXT,
    event TEXT NOT NULL, payload TEXT NOT NULL, at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS recursive_events_task ON recursive_events(run_id, task_id, id);
"""


@dataclass(frozen=True)
class Limits:
    max_depth: int = 8
    max_nodes: int = 64
    max_calls: int = 128
    max_tokens: int = 250_000
    max_seconds: int = 60
    max_node_rounds: int = 16
    max_no_progress_rounds: int = 2

    def __post_init__(self):
        if any(type(value) is not int or value < 1 for value in asdict(self).values()):
            raise ValueError("runtime limits must be positive integers")


@dataclass(frozen=True)
class ToolGrant:
    """A caller-authorized read-only fact provider and its provenance."""

    resource: str
    authority_ref: str
    read: object


class ProjectArtifactConflict(ValueError):
    """Two readable authorized artifacts hold different values for one fact."""


class ProjectArtifacts:
    """Look up only task-authorized content-addressed project objects."""

    def __init__(self, store, grants=None):
        self.store = store
        self.grants = dict(grants or {})

    def lookup(self, task_id, scope, fact):
        grant = self.grants.get((task_id, fact))
        if grant is None or grant[0] not in scope.reads:
            return {}, ()
        observed = {}
        sources = []
        for ref in grant[1]:
            value = self.store.read(ref)
            facts = value.get("facts", {})
            if fact in facts:
                if fact in observed and canonical(observed[fact]) != canonical(facts[fact]):
                    raise ProjectArtifactConflict("conflicting project artifact facts")
                observed[fact] = facts[fact]
                sources.append(ref)
        return observed, tuple(sources)


class Stopped(ValueError):
    pass


class TeacherUnavailable(ValueError):
    """A dispatch has no accepted model result."""

    def __init__(self, message, *, category="CONFIGURATION_BLOCKED"):
        super().__init__(message)
        self.category = category


class RecursiveRuntime:
    """Drive one durable dispatch at a time with a local teacher adapter.

    The adapter receives only (role, visible, limits). The caller supplies
    independent checkers, optional atomicity assessment, and local tool grants.
    A Store and run ID identify the execution across process restarts.
    """

    guarded_entry = False
    wire_version = VERSION

    def __init__(self, store, *, run_id, teacher, checker, limits=None,
                 assess_parts=None, project_artifacts=None, tools=None,
                 implementation_order=None, implementation_check=None, primitive_allowlist=None,
                 primitive_projector=None):
        self.store = store
        self.run_id = run_id
        self.teacher = teacher
        self.limits = limits or Limits()
        self.assess_parts = assess_parts
        self.project_artifacts = project_artifacts or ProjectArtifacts(store)
        self.tools = dict(tools or {})
        self.implementation_order = implementation_order
        self.implementation_check = implementation_check
        self.primitive_projector = primitive_projector
        self.l0 = L0Recovery(store, run_id=run_id, max_claims=self.limits.max_node_rounds)
        self.queue = self.l0.queue
        self.l1 = L1Decomposer(
            store, run_id=run_id, max_depth=self.limits.max_depth,
            max_children=self.limits.max_nodes, max_nodes=self.limits.max_nodes,
            round_budget=RoundBudget(self.limits.max_calls, self.limits.max_tokens,
                                     self.limits.max_node_rounds, self.limits.max_no_progress_rounds),
        )
        def check_local(visible, output):
            results = checker(visible, output)
            for check in results.values():
                if check.get("verdict") == "PASS":
                    try:
                        store.read(check["evidence_ref"])
                    except (KeyError, OSError) as error:
                        raise ValueError("independent check evidence is unavailable") from error
            return results

        self.l2 = L2Reasoner(self.l1.rounds, checker=check_local, recursive=True,
                             primitive_allowlist=primitive_allowlist)
        self.l3 = L3Composition(store, run_id=run_id, rounds=self.l1.rounds, queue=self.queue,
                                max_claims=self.limits.max_node_rounds)
        with closing(store.connect()) as db, db:
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            if "route_ref" not in {row[1] for row in db.execute("PRAGMA table_info(recursive_tasks)")}:
                db.execute("ALTER TABLE recursive_tasks ADD COLUMN route_ref TEXT")

    @contextmanager
    def _lock(self, task_id):
        name = digest([self.run_id, task_id])
        with (self.store.root / f"recursive-{name}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def _task(self, task_id):
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT entry,input_ref,deadline,status,limits,route_ref FROM recursive_tasks "
                "WHERE run_id=? AND task_id=?", (self.run_id, task_id),
            ).fetchone()
        if row is None:
            raise KeyError(task_id)
        return dict(zip(("entry", "input_ref", "deadline", "status", "limits", "route_ref"), row))

    def start(self, task_id, root, *, requirements, entry="L1"):
        """Register one root with a trusted entry selection."""
        return self._start(task_id, root, requirements=requirements, entry=entry, route_ref=None)

    def _start(self, task_id, root, *, requirements, entry, route_ref):
        if bool(route_ref) != self.guarded_entry:
            raise ValueError("guarded admission requires a durable route")
        if entry not in ("L0", "L1", "L2", "L3"):
            raise ValueError("unknown task entry")
        if entry in ("L2", "L3") and not root.atomicity.is_atomic:
            raise ValueError("direct local entry requires established atomicity")
        ref = self.store.artifact(l1_input(root, requirements=requirements))
        limits = canonical(asdict(self.limits))
        with self._lock(task_id):
            graph = self.queue.graphs.load(task_id)
            if graph is None:
                graph = self.queue.create_graph(task_id, (root,))
            elif graph.revision != 1 or graph.nodes != (root,):
                raise ValueError("task ID already belongs to a different or revised graph")
            with closing(self.store.connect()) as db, db:
                cursor = db.execute(
                    "INSERT OR IGNORE INTO recursive_tasks "
                    "(run_id,task_id,entry,input_ref,deadline,status,limits,route_ref) VALUES(?,?,?,?,?,?,?,?)",
                    (self.run_id, task_id, entry, ref, time() + self.limits.max_seconds, "ACTIVE", limits,
                     route_ref),
                )
                if cursor.rowcount:
                    admission = {"entry": entry, "input_ref": ref}
                    if route_ref:
                        admission["route_ref"] = route_ref
                    self._insert_event(db, task_id, root.node_id, "ADMITTED", admission)
            item = self._task(task_id)
            if (item["entry"], item["input_ref"], item["limits"], item["route_ref"]) != (
                entry, ref, limits, route_ref,
            ):
                raise ValueError("task ID already has a different admission")
        return graph

    def _evidence(self, ref):
        """Read independent evidence, mapping unreadable references to rejections."""
        try:
            return self.store.read(ref)
        except (KeyError, OSError) as error:
            raise ValueError("independent check evidence is unavailable") from error

    def _insert_event(self, db, task_id, node_id, event, payload):
        cursor = db.execute("INSERT INTO recursive_events VALUES(NULL,?,?,?,?,?,?)",
                            (self.run_id, task_id, node_id, event, canonical(payload), time()))
        return cursor.lastrowid

    def _event(self, task_id, node_id, event, **payload):
        with closing(self.store.connect()) as db, db:
            return self._insert_event(db, task_id, node_id, event, payload)

    def events(self, task_id):
        with closing(self.store.connect()) as db:
            rows = db.execute(
                "SELECT id,node_id,event,payload,at FROM recursive_events "
                "WHERE run_id=? AND task_id=? ORDER BY id", (self.run_id, task_id),
            ).fetchall()
        return [{"id": key, "node_id": node, "event": event, "at": at, **json.loads(payload)}
                for key, node, event, payload, at in rows]

    def _finish(self, task_id, node_id, status, reason):
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE recursive_tasks SET status=? WHERE run_id=? AND task_id=?",
                       (status, self.run_id, task_id))
            self._insert_event(db, task_id, node_id, "TASK_TERMINAL",
                               {"status": status, "reason": reason})
        return status

    def _project_teacher(self, task_id, node_id, role, visible):
        return visible, {}

    def _decide(self, task_id, node_id, role, visible, *, invocation, max_bytes, seconds,
                purpose=None, candidate_batch=None):
        return self.teacher.decide(role, visible, max_tokens=max_bytes, timeout=seconds)

    def _validate_route(self, task_id, task):
        if bool(task["route_ref"]) != self.guarded_entry:
            raise ValueError("task must use its original guarded or offline entry")

    def _call(self, task_id, node_id, role, visible, *, work, adapt, before=None,
              purpose=None, prepare=None, candidate_batch=None, scoring_attempt=None):
        task = self._task(task_id)
        visible, provenance = self._project_teacher(task_id, node_id, role, visible)
        if prepare is not None:
            visible = prepare(visible)
        input_tokens = len(canonical(visible).encode())
        byte_input = {"input_byte_proxy": input_tokens} if self.guarded_entry else {"input_tokens": input_tokens}
        envelope = {key: work[key] for key in ("work_item_id", "node_version", "graph_revision")}
        if purpose is not None:
            envelope.update(purpose=purpose, candidate_batch=candidate_batch, scoring_attempt=scoring_attempt)
        if role == "L2" and purpose not in ("quality", "alignment"):
            retrieval_ref = work.get("retrieval_evidence_ref")
            if retrieval_ref is not None:
                provenance = {**provenance, "retrieval_evidence_ref": retrieval_ref}
        request_ref = self.store.artifact(visible)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            seconds = task["deadline"] - time()
            if seconds <= 0:
                raise Stopped("time budget exhausted")
            sequence = self._insert_event(db, task_id, node_id, "INVOKED", {
                "role": role, "request_ref": request_ref, **byte_input, **envelope, **provenance,
            })
            invocation = "recursive:" + digest([self.run_id, task_id, sequence])
            output_budget = self.l1.rounds.reserve_invocation(
                db, task_id=task_id, node_id=node_id, role=role, invocation_id=invocation,
                input_tokens=input_tokens,
            )
            if before is not None:
                _, error = before(db, invocation)
                if error is not None:
                    raise error
        candidate = "candidate:" + digest(invocation)
        response = self._decide(task_id, node_id, role, json.loads(canonical(visible)),
                                invocation=invocation, max_bytes=output_budget,
                                seconds=task["deadline"] - time(),
                                **({"purpose": purpose, "candidate_batch": candidate_batch}
                                   if purpose is not None else {}))
        tokens = input_tokens + len(canonical(response).encode())
        byte_total = {"byte_proxy": tokens} if self.guarded_entry else {"tokens": tokens}
        raw_ref = self.store.artifact({
            "schema": self.wire_version, "role": role, "task_id": task_id, "node_id": node_id,
            "invocation_id": invocation, "candidate_id": candidate, "request": visible,
            "response": response, **envelope, **provenance, **BOUNDARY,
        })
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self.l1.rounds.settle_invocation(db, invocation, tokens=tokens)
            self._insert_event(db, task_id, node_id, "RETURNED", {
                "role": role, "invoked": sequence, "raw_ref": raw_ref,
                "invocation_id": invocation, **byte_total,
            })
        if tokens - input_tokens > output_budget or time() >= task["deadline"]:
            raise Stopped("teacher exceeded token or time budget")
        try:
            if purpose not in ("quality", "alignment"):
                validate_output(role, response, version=self.wire_version)
        except ValidationError as error:
            raise ValueError(f"{role} response violates role Schema ({error.validator})") from error
        if role in ("L1", "L2") and purpose not in ("quality", "alignment"):
            recursive_primitives.nomination_input(response, visible)
        adapted = adapt(response)
        metadata = {"uses", "scope", "primitives", "notes", "primitive_nomination"}
        if role == "L2":
            metadata.add("implement")
        action = purpose if purpose in ("quality", "alignment") else next(
            key for key in response if key not in metadata
        )
        self._event(task_id, node_id, "DECISION", role=role, action=action,
                    invocation_id=invocation, candidate_id=candidate, raw_ref=raw_ref,
                    adapted_ref=self.store.artifact(adapted), **envelope)
        return response, adapted, invocation, candidate, tokens

    def _reconcile_legacy_usage(self, task_id, events):
        calls = [event for event in events if event["event"] == "INVOKED" and "input_tokens" not in event]
        if not calls:
            return
        returns = {event["invoked"]: event["tokens"] for event in events if event["event"] == "RETURNED"}
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for call in calls:
                seq = call["id"]
                tokens = returns.get(seq)
                if tokens is None:
                    tokens = len(canonical(self.store.read(call["request_ref"])).encode())
                self.l1.rounds.import_invocation(
                    db, task_id=task_id, node_id=call["node_id"], graph_revision=call["graph_revision"],
                    role=call["role"], invocation_id="recursive:" + digest([self.run_id, task_id, seq]),
                    tokens=tokens, returned=seq in returns,
                )

    def step(self, task_id):
        """Dispatch one ready action, or return WAITING or the durable terminal state."""
        with self._lock(task_id):
            task = self._task(task_id)
            self._validate_route(task_id, task)
            if task["status"] != "ACTIVE":
                return task["status"]
            if task["limits"] != canonical(asdict(self.limits)):
                raise ValueError("resume requires the original budget limits")
            graph = self.queue.graphs.load(task_id)
            events = self.events(task_id)
            if not self.guarded_entry:
                self._reconcile_legacy_usage(task_id, events)
            started = {item["id"]: item for item in events if item["event"] == "DISPATCH"}
            settled = {item["dispatch"] for item in events if item["event"] == "SETTLED"}
            for dispatch in sorted(started.keys() - settled):
                if self.guarded_entry:
                    item = started[dispatch]
                    self._interrupt_claim(task_id, item["node_id"], "dispatch interrupted")
                    self._event(task_id, item["node_id"], "SETTLED", dispatch=dispatch,
                                outcome="INTERRUPTED", node_version=item["node_version"])
                    return self._finish(task_id, item["node_id"], "INTERRUPTED", "dispatch interrupted")
                self._settle_interruption(task_id, started[dispatch])
            events = self.events(task_id)
            if time() >= task["deadline"]:
                return self._finish(task_id, graph.root_id, "STOPPED_BUDGET", "time budget exhausted")
            self.queue.sync(task_id)
            for request in self.l0.pending_requests(task_id):
                if request["graph_revision"] != graph.revision:
                    self.l0.abandon(request["request_id"], reason="request graph revision superseded",
                                    retry=True)
            queue_nodes = self.queue.nodes(task_id)
            if graph.evidence_for(graph.root_id) is not None:
                return self._finish(task_id, graph.root_id, "VERIFIED", "root check evidence recorded")
            states = {item["node_id"]: item for item in queue_nodes}
            root_status = states[graph.root_id]["status"]
            if root_status in ("FAILED_TERMINAL", "DONE"):
                if self._business_failed(graph, queue_nodes):
                    return self._finish(task_id, graph.root_id, "FAIL", "independent business check failed")
                interaction = task["entry"] == "L0" and root_status == "DONE" and any(
                    event["event"] == "INTERACTION_RECORDED" for event in events
                )
                if interaction:
                    return self._finish(task_id, graph.root_id, "INTERACTION_DONE",
                                        "local interaction recorded")
                return self._unclosed_terminal(task_id, graph, events, queue_nodes)
            nodes = {node.node_id: node for node in graph.nodes}
            # Active local reasoning is runnable. L0 holds are visible as WAITING.
            runnable = [item for item in queue_nodes if item["status"] in ("READY", "CLAIMED")]
            if not runnable and not self.l0.pending_requests(task_id):
                if self._business_failed(graph, queue_nodes):
                    return self._finish(task_id, graph.root_id, "FAIL", "independent business check failed")
                return self._unclosed_terminal(task_id, graph, events, queue_nodes,
                                               reason="no executable node")
            ready = sorted(runnable, key=lambda item: (
                item["status"] != "CLAIMED", item["claim_count"], item["node_id"],
            ))
            pending = self.l0.pending_requests(task_id)
            actionable = [request for request in pending if not any(
                item["stage"] == "ASK_USER" for item in self.l0.steps(request["request_id"])
            )]
            # Give ready siblings a dispatch before investigating a newly raised gap.
            request = actionable[0] if actionable and not ready else None
            if request is None and not ready:
                return "WAITING"
            node = nodes[(request or ready[0])["node_id"]]
            dispatch = self._event(task_id, node.node_id, "DISPATCH",
                                   graph_revision=graph.revision,
                                   node_version=graph.node_version(node.node_id),
                                   request_id=request["request_id"] if request else None)
            work = None
            try:
                if request:
                    self._recover(graph, node, request)
                else:
                    item = ready[0]
                    work = (self.queue.get(item["active_work_item_id"]) if item["status"] == "CLAIMED"
                            else self.queue.claim(worker="recursive", task_id=task_id, node_id=node.node_id))
                    self._advance(task, graph, node, work, events)
            except (Stopped, RoundBudgetExceeded) as error:
                if not self.guarded_entry:
                    self._fail_claim(work, str(error))
                outcome = self._finish(task_id, node.node_id, "STOPPED_BUDGET", str(error))
            except TeacherUnavailable as error:
                outcome = self._finish(task_id, node.node_id, "UNKNOWN", str(error))
            except (ValueError, ValidationError) as error:
                self._fail_claim(work, str(error))
                for item in self.l3.works(task_id, node.node_id):
                    if item["status"] == "CLAIMED":
                        self.l3.cancel_implementation(item["work_item_id"], reason="local dispatch rejected")
                if request and self.l0.get_request(request["request_id"])["status"] == "WAITING":
                    self.l0.abandon(request["request_id"], reason="L0 response rejected", retry=False)
                self._event(task_id, node.node_id, "REJECTED", reason=str(error))
                outcome = "PROGRESSED"
            else:
                outcome = "PROGRESSED"
            self._event(task_id, node.node_id, "SETTLED", dispatch=dispatch, outcome=outcome)
            return outcome

    def run(self, task_id):
        while (status := self.step(task_id)) == "PROGRESSED":
            pass
        return status

    def _interrupt_claim(self, task_id, node_id, reason):
        state = self.queue.get_node(task_id, node_id)
        work_id = state["active_work_item_id"]
        if work_id and self.queue.get(work_id)["status"] == "CLAIMED":
            self.queue.interrupt(work_id, error=reason)
        for work in self.l3.works(task_id, node_id):
            if work["status"] == "CLAIMED":
                self.l3.cancel_implementation(work["work_item_id"], reason=reason)

    def _fail_claim(self, work, reason):
        if work and self.queue.get(work["work_item_id"])["status"] == "CLAIMED":
            self.queue.fail(work["work_item_id"], error=reason, retryable=False)

    def _advance(self, task, graph, node, work, events):
        task_id, node_id = graph.task_id, node.node_id
        previous = self.l1.rounds.rounds(task_id, node_id)
        entry = task["entry"] if node_id == graph.root_id else "L2"
        if not previous and not graph.children_of(node_id) and entry == "L1" and not any(
            event["node_id"] == node_id and event["event"] == "DIRECT" for event in events
        ):
            self._initial_split(task, graph, node, work)
            return
        if not previous and entry == "L0":
            self._root_interaction(task, graph, node, work)
            return
        if not previous and entry == "L3":
            self._implement(graph, node, work)
            return
        self._reason(graph, node, work, previous[-1] if previous else None)

    def _unclosed_terminal(self, task_id, graph, events, queue_nodes, *,
                           reason="root has no verified result"):
        """Settle a root without closure using the most specific accepted receipt."""
        states = {item["node_id"]: item for item in queue_nodes}
        versions = {node.node_id: graph.node_version(node.node_id) for node in graph.nodes}
        for event in events:
            node_id = event.get("node_id")
            if (event["event"] == "STOPPED_NO_PROGRESS"
                    and event.get("node_version") == versions.get(node_id)):
                return self._finish(task_id, graph.root_id, "STOPPED_NO_PROGRESS",
                                    "repeated local state without new evidence")
        for event in events:
            node_id = event.get("node_id")
            state = states.get(node_id)
            if (event["event"] == "SETTLED" and event.get("outcome") == "INTERRUPTED"
                    and event.get("node_version") == versions.get(node_id)
                    and state is not None and state["status"] == "FAILED_TERMINAL"):
                return self._finish(task_id, graph.root_id, "INTERRUPTED",
                                    "interrupted dispatch could not be recovered")
        return self._finish(task_id, graph.root_id, "UNKNOWN", reason)

    def _settle_interruption(self, task_id, dispatch):
        node_id = dispatch["node_id"]
        reason = "dispatch interrupted before settlement"
        request_id = dispatch.get("request_id")
        if request_id:
            request = self.l0.get_request(request_id)
            if request["status"] == "WAITING":
                self.l0.abandon(request_id, reason=reason, retry=False)
        else:
            state = self.queue.get_node(task_id, node_id)
            if (state["node_version"] == dispatch["node_version"]
                    and state["active_work_item_id"]):
                self._fail_claim(self.queue.get(state["active_work_item_id"]), reason)
        for work in self.l3.works(task_id, node_id):
            if work["status"] == "CLAIMED" and work["node_version"] == dispatch["node_version"]:
                self.l3.cancel_implementation(work["work_item_id"], reason=reason)
        self._event(task_id, node_id, "SETTLED", dispatch=dispatch["id"], outcome="INTERRUPTED",
                    node_version=dispatch.get("node_version"))

    def _business_failed(self, graph, queue_nodes):
        failed = {item["node_id"] for item in queue_nodes if item["status"] == "FAILED_TERMINAL"}
        checks = {}
        for event in self.events(graph.task_id):
            node_id = event["node_id"]
            if (node_id in failed and event["event"] in (
                    "LOCAL_CHECKED", "IMPLEMENTATION_CHECKED", "STOPPED")
                    and event.get("node_version") == graph.node_version(node_id)):
                checks[node_id] = event["status"]
        return "FAIL" in checks.values()

    def _root_interaction(self, task, graph, node, work):
        task_id, node_id = graph.task_id, node.node_id
        request = {"description": self.store.read(task["input_ref"])["requirements"],
                   "requested_fact": None}
        visible = l0_input(request, observation=None)
        visible["tools"] = (["project_artifact"] if "project" in node.scope.reads else []) + [
            tool for tool, grant in self.tools.items() if grant.resource in node.scope.reads
        ]
        raw, answer, invocation, _, _ = self._call(
            task_id, node_id, "L0", visible, work=work,
            adapt=lambda raw: l0_answer(raw, request, observed_facts={}, source_refs=()),
        )
        if "stop" in raw:
            self._fail_claim(work, answer["reason"])
            self._finish(task_id, node_id, "STOPPED", answer["reason"])
            return
        if "lookup" in raw:
            tool, fact = answer["tool"], answer["query"]["fact"]
            if tool not in visible["tools"]:
                raise ValueError("lookup is outside the offered tools")
            if tool == "project_artifact":
                facts, sources = self.project_artifacts.lookup(task_id, node.scope, fact)
                authority = None
            else:
                grant = self.tools[tool]
                value, refs = grant.read(fact)
                sources = tuple(refs)
                authority = grant.authority_ref
                facts = {fact: value} if sources else {}
            try:
                for ref in sources:
                    self.store.read(ref)
            except OSError as error:
                raise ValueError("lookup evidence is unavailable") from error
            self._event(task_id, node_id, "TOOL_LOOKUP", tool=tool, invocation_id=invocation,
                        sources=list(sources), authority_ref=authority)
            if fact not in facts or not sources:
                raise ValueError("lookup requires observed evidence and sources")
            answer = {"facts": facts, "source_refs": sources}
        result_ref = self.store.artifact(answer)
        self.queue.complete(work["work_item_id"], result_ref=result_ref)
        self._event(task_id, node_id, "INTERACTION_RECORDED", invocation_id=invocation,
                    work_item_id=work["work_item_id"], result_ref=result_ref)

    def _assess(self, graph, node, specs):
        if self.assess_parts is None:
            return {}
        return self.assess_parts(graph, node, specs)

    def _initial_split(self, task, graph, node, work):
        task_id, node_id = graph.task_id, node.node_id

        def adapt(raw):
            evidence = self._assess(graph, node, raw["split"]) if "split" in raw else {}
            return l1_proposal(raw, graph, atomicity_evidence=evidence)

        raw, proposal, invocation, candidate, _ = self._call(
            task_id, node_id, "L1", self.store.read(task["input_ref"]), work=work, adapt=adapt,
        )
        if "direct" in raw:
            if not node.atomicity.is_atomic:
                raise ValueError("L1 direct has no trusted atomicity evidence")
            evidence_ref = self.store.artifact({
                "kind": "trusted_atomicity", "task_id": task_id, "node_id": node_id,
                "node_version": graph.node_version(node_id), "atomicity": asdict(node.atomicity),
            })
            self._event(task_id, node_id, "DIRECT", invocation_id=invocation, evidence_ref=evidence_ref)
        else:
            self._admit_split(graph, node, proposal, invocation, candidate=candidate)
        recursive_primitives.stage_nomination(self, task_id, node_id, invocation, raw)

    def _admit_split(self, graph, node, proposal, invocation, *, candidate=None, feedback_ref=None):
        task_id, node_id = graph.task_id, node.node_id
        args = dict(task_id=task_id, node_id=node_id, expected_revision=graph.revision,
                    invocation_id=invocation, proposal=proposal)
        try:
            if candidate is None:
                updated = self.l1.apply_local(**args)
            else:
                receipt = self.l1.submit(**args, candidate_id=candidate, feedback_ref=feedback_ref)
                updated = self.queue.graphs.load(task_id, revision=receipt["output_revision"])
        except ValueError as error:
            if str(error).startswith(("maximum task node count", "maximum decomposition depth",
                                      "maximum child count")):
                raise Stopped(str(error)) from error
            raise
        self.queue.sync(task_id)
        self._event(task_id, node_id, "GRAPH_REVISED", invocation_id=invocation,
                    before=graph.revision, after=updated.revision,
                    created=sorted({n.node_id for n in updated.nodes} - {n.node_id for n in graph.nodes}),
                    proposal_ref=self.store.artifact(proposal))

    def _cause(self, graph, node, previous):
        if previous is None:
            return {}
        ref = previous["validator_refs"][0]
        if previous["role"] == "L3":
            work = next(item for item in self.l3.works(graph.task_id, node.node_id)
                        if item["round_work_item_id"] == previous["work_item_id"])
            ref = self.l3.get_flowback(work["flowback_id"])["evidence_refs"][0]
            kind = "independent_failure"
        elif previous["role"] == "L1":
            kind = "feedback"
        elif previous["node_version"] != graph.node_version(node.node_id):
            kind = "decomposition_change"
        else:
            receipt = self.l2.get_by_invocation(previous["invocation_id"])
            gap = receipt["request"]
            kind = ("gap" if gap and gap["revision"] == graph.revision else
                    "independent_failure" if receipt["business_status"] == "FAIL" else "feedback")
        return {"feedback_ref": ref, "change_kind": kind}

    @staticmethod
    def _l2_visible(projection, *, change_kind):
        return l2_input(projection)

    _l2_output = staticmethod(l2_output)

    def _local_candidate(self, graph, node, role, work, visible, *, adapt, check, before=None):
        return self._call(graph.task_id, node.node_id, role, visible, work=work, adapt=adapt, before=before)

    def _reason(self, graph, node, work, previous):
        task_id, node_id = graph.task_id, node.node_id
        budget = self.l1.rounds.budget(task_id, node_id)
        if budget and (not budget["remaining_rounds"] or budget["status"] != "ACTIVE"):
            raise Stopped("node round budget exhausted")
        allowed = self.l2.primitive_allowlist.get((task_id, node_id, work["node_version"]), ())
        cause = self._cause(graph, node, previous)
        retrieval = {}
        if self.primitive_projector is not None:
            allowed, candidates, ref = recursive_primitives.retrieve(
                self.store, self.primitive_projector, graph, node, work, allowed)
            retrieval = {"primitive_candidates": candidates}
            work = {**work, "retrieval_evidence_ref": ref}
            self._event(task_id, node_id, "PRIMITIVE_RETRIEVED", retrieval_evidence_ref=ref,
                        work_item_id=work["work_item_id"], node_version=work["node_version"])
        projected = self.l2.project(task_id, node_id, primitive_refs=tuple(allowed), **cause)
        projection = projected["input"]
        visible = self._l2_visible(projection, change_kind=cause.get("change_kind"))
        raw, output, invocation, candidate, tokens = self._local_candidate(
            graph, node, "L2", work, {**visible, **retrieval},
            adapt=lambda raw: self._l2_output(raw, projection),
            check=lambda output: self.l2.check_alternative(graph, node, projection, output),
        )
        semantic_ref = None
        if "behavior" in raw:
            semantic_ref = self._check_behavior(
                graph, node, raw["behavior"], allowed=allowed,
                selected=raw["primitives"] if "primitives" in raw else None,
                invocation=invocation,
            )
        receipt = self.l2.submit(
            task_id, node_id, projection_ref=projected["projection_ref"],
            invocation_id=invocation, candidate_id=candidate, output=output,
            close=("bind" in raw or ("behavior" in raw and "implement" not in raw)),
            tokens_used=tokens,
        )
        nomination_ref = recursive_primitives.stage_nomination(self, task_id, node_id, invocation, raw)
        round_item = receipt["round"]
        self._event(task_id, node_id, "LOCAL_CHECKED", invocation_id=invocation,
                    receipt_ref=self.store.artifact(receipt), status=receipt["business_status"],
                    node_version=work["node_version"], semantic_ref=semantic_ref)
        if "typed_hole" in raw:
            hole_ref = self.store.artifact({
                "target": projection["target"], "reason": raw["typed_hole"],
                "contract": projection["goal"], "scope": projection["boundary"],
                "dependencies": projection["dependencies"], "status": "UNKNOWN",
            })
            self._event(task_id, node_id, "TYPED_HOLE", invocation_id=invocation,
                        status="UNKNOWN", artifact_ref=hole_ref, node_version=work["node_version"])
            self._fail_claim(work, "local behavior remains unresolved")
            return
        budget = self.l1.rounds.budget(task_id, node_id)
        if budget["status"] == "STOPPED_NO_PROGRESS":
            self._fail_claim(work, "repeated local state without new evidence")
            self._event(task_id, node_id, "STOPPED_NO_PROGRESS", invocation_id=invocation,
                        node_version=work["node_version"])
            return
        if receipt["request"]:
            gap = receipt["request"]
            request = self.l0.request_gap(
                task_id=task_id, node_id=node_id, work_item_id=work["work_item_id"],
                graph_revision=gap["revision"], gap_key=gap["request_id"], description=gap["question"],
                invocation_id=invocation + ":gap", requested_fact=gap.get("input_port", "local_context"),
            )
            self._event(task_id, node_id, "UPSTREAM_L0", request_id=request["request_id"],
                        work_item_id=work["work_item_id"], graph_revision=gap["revision"])
        elif receipt["proposal"]:
            self._local_split(graph, node, work, raw, receipt)
        elif "stop" in raw:
            self._fail_claim(work, raw["stop"])
            status = receipt["business_status"]
            if projection["feedback"] and self._cause(graph, node, previous)["change_kind"] == "independent_failure":
                status = "FAIL"
            self._event(task_id, node_id, "STOPPED", invocation_id=invocation, status=status,
                        node_version=work["node_version"])
        elif receipt["node_closed"]:
            ref = round_item["validator_refs"][0]
            proof = self.l2.read_artifact(ref)["checks"]
            outputs = {port: self.store.artifact({**binding, "producer_work": work["work_item_id"],
                                                   "port": port}) for port, binding in
                       output["payload"].get("outputs", {}).items()}
            result_ref = self.store.artifact(raw["behavior"]) if semantic_ref else round_item["output_refs"][0]
            self._complete(graph, node, work, outputs, proof, result_ref)
        elif raw.get("implement"):
            validator_ref = round_item["validator_refs"][0]
            proof = self.l2.read_artifact(validator_ref)["checks"]
            if set(proof) == set(projection["goal"]["checks"]) and all(
                check["verdict"] == "PASS" for check in proof.values()
            ):
                self._verify_checks(proof)
                self._implement(graph, node, work, behavior=raw["behavior"],
                                behavior_ref=self.store.artifact(raw["behavior"]), validator_ref=validator_ref,
                                semantic_ref=semantic_ref, nomination_ref=nomination_ref)
            elif receipt["business_status"] == "FAIL":
                failures = sorted({
                    str(check["evidence_ref"]) for check in proof.values()
                    if check.get("verdict") == "FAIL" and check.get("evidence_ref")
                })
                self._event(task_id, node_id, "IMPLEMENTATION_DISPATCH", invocation_id=invocation,
                            status="FLOWBACK", node_version=work["node_version"],
                            reason_code="independent_failure", failure_evidence_refs=failures)
            else:
                self._event(task_id, node_id, "IMPLEMENTATION_DISPATCH", invocation_id=invocation,
                            status="WAITING_FOR_EVIDENCE", node_version=work["node_version"],
                            reason_code="checks_incomplete")
                self._event(task_id, node_id, "IMPLEMENTATION_WAITING_FOR_EVIDENCE",
                            invocation_id=invocation)

    def _local_split(self, graph, node, work, raw, receipt):
        task_id, node_id = graph.task_id, node.node_id
        spec = raw["propose"]
        round_item = receipt["round"]
        candidate = None
        feedback_ref = None
        if "contract_change" in spec:
            feedback_ref = round_item["validator_refs"][0]
            self.l1.record_feedback(task_id=task_id, node_id=node_id, expected_revision=graph.revision,
                                    ref=feedback_ref, summary=spec["contract_change"])
            visible = l1_input(node, requirements=node.contract) | {
                "feedback": {"proposal": spec, "local_checks": self.l2.read_artifact(feedback_ref)["checks"]},
            }
            decision, _, invocation, candidate, _ = self._call(
                task_id, node_id, "L1", visible, work=work, adapt=lambda raw: raw,
            )
            if "direct" in decision:
                raise ValueError("contract change requires a compatible revised split")
            parts = decision["split"]
        else:
            invocation = round_item["invocation_id"]
            parts = spec.get("parts")
            if parts is None:
                # The role/1 shorthand delegates the existing result and duties as a unit.
                parts = {"local": {
                    "goal": spec["goal"], "scope": spec.get("scope", {}),
                    "inherits": [port.name for port in node.inputs],
                    "outputs": {port.name: port.kind for port in node.outputs},
                    "duties": {duty.obligation_id: [{"requirement": duty.requirement,
                                "checks": [{"method": check} for check in spec["checks"]]}]
                               for duty in node.obligations},
                }}
        proposal = decomposition_proposal(graph, node_id, parts,
                                          atomicity_evidence=self._assess(graph, node, parts))
        self._admit_split(graph, node, proposal, invocation, candidate=candidate, feedback_ref=feedback_ref)

    def _check_behavior(self, graph, node, behavior, *, allowed, selected=None, invocation=None):
        if not isinstance(behavior, dict):
            raise ValueError("behavior requires a structured BIR/BCS bundle")
        report = validate_behavior(behavior, allowed_writes=node.scope.writes, semantic_kernel=True)
        bindings = [
            binding
            for function in report["effective_view"].values()
            for binding in function["primitive_bindings"].values()
            if "primitive" in binding
        ]
        used = {binding["primitive"] for binding in bindings}
        if not used <= set(allowed) or (selected is not None and used != set(selected)):
            raise ValueError("behavior Primitive bindings must match authorized candidates")
        if any(type(binding.get("provider_revision")) is not int
               or binding["provider_revision"] < 1 for binding in bindings):
            raise ValueError("behavior Primitive lacks a verified provider revision")
        bundle_ref = self.store.artifact(behavior)
        evidence_ref = self.store.artifact({"bundle_ref": bundle_ref, "report": report})
        status = report["gates"]["enter_behavior"]
        self._event(graph.task_id, node.node_id, "SEMANTIC_CHECKED",
                    invocation_id=invocation, status=status, evidence_ref=evidence_ref,
                    node_version=graph.node_version(node.node_id))
        if status != "PASS" or not report["effective_view"]:
            raise ValueError("frozen validator did not establish local behavior semantics")
        return evidence_ref

    def _verify_checks(self, checks):
        for check in checks.values():
            if check["verdict"] != "PASS":
                raise ValueError("completion requires independent passing checks")
            self._evidence(check["evidence_ref"])

    def _complete(self, graph, node, work, outputs, checks, result_ref):
        self._verify_checks(checks)
        evidence = NodeEvidence(
            graph.task_id, node.node_id, graph.revision, tuple(outputs.items()),
            tuple((key, value["evidence_ref"]) for key, value in checks.items()),
            self.l2.closure_choices(graph, node),
        )
        self.queue.complete(work["work_item_id"], result_ref=result_ref, evidence=evidence)
        self._event(graph.task_id, node.node_id, "EVIDENCE_PUBLISHED",
                    work_item_id=work["work_item_id"], outputs=outputs,
                    checks=dict(evidence.passed_checks), graph_revision=graph.revision)

    def _recovery_decision(self, task_id, node_id, request, work, *, observed, refs,
                           available, lookup_status):
        visible = l0_input(request, observation=observed.get(request["requested_fact"]))
        visible["tools"] = available
        visible["lookup_status"] = lookup_status
        raw, answer, invocation, _, _ = self._call(
            task_id, node_id, "L0", visible, work=work,
            adapt=lambda raw: l0_answer(raw, request, observed_facts=observed, source_refs=refs),
        )
        return next(iter(raw)), answer, invocation

    def _recover(self, graph, node, request):
        task_id, node_id = graph.task_id, node.node_id
        request_id, fact = request["request_id"], request["requested_fact"]
        work = self.queue.get(request["work_item_id"])
        steps = self.l0.steps(request_id)
        authorized_tools = [tool for tool, grant in self.tools.items()
                            if grant.resource in node.scope.reads]
        project_authorized = "project" in node.scope.reads
        if not steps:
            if project_authorized:
                available = ["project_artifact"]
                call_stage = "project"
            else:
                available = authorized_tools
                call_stage = "observe"
            observed, refs = {}, ()
            lookup_status = "pending" if available else "unavailable"
        else:
            latest = steps[-1]
            payload = latest["payload"]
            observed = payload.get("facts", payload.get("result") or {})
            refs = latest["source_refs"] if observed else ()
            available = authorized_tools if latest["stage"] == "PROJECT_ARTIFACT" and not refs else []
            call_stage = "observe"
            lookup_status = latest["outcome"]
            if latest["stage"] == "PROJECT_ARTIFACT" and latest["outcome"] == "not_found":
                if payload.get("reason") == "conflict":
                    lookup_status = "conflict"
            elif latest["stage"] == "AUTHORIZED_TOOL" and latest["outcome"] == "completed":
                lookup_status = "found" if observed else "unavailable"
            elif latest["stage"] == "ASK_USER":
                lookup_status = "pending"
        action, answer, invocation = self._recovery_decision(
            task_id, node_id, request, work, observed=observed, refs=refs,
            available=available, lookup_status=lookup_status,
        )
        if action == "lookup":
            tool = answer["tool"]
            if tool not in available or answer["query"]["fact"] != fact:
                raise ValueError("lookup is outside the offered tools or request fact")
            if call_stage == "project":
                try:
                    facts, sources = self._lookup_project(task_id, node.scope, fact)
                except ProjectArtifactConflict:
                    conflict_ref = self.store.artifact(
                        {"lookup": "project_artifact", "fact": fact, "found": False,
                         "reason": "conflict", **BOUNDARY}
                    )
                    self.l0.record_project_artifact_lookup(
                        request_id, invocation_id=invocation, outcome="not_found",
                        source_refs=(conflict_ref,), artifact_refs=(),
                        payload={"facts": {}, "reason": "conflict"},
                    )
                    self._event(task_id, node_id, "TOOL_LOOKUP", request_id=request_id, tool=tool,
                                sources=[], conflict=True, invocation_id=invocation)
                    return
                source_refs = sources or (self.store.artifact(
                    {"lookup": "project_artifact", "fact": fact, "found": False, **BOUNDARY}
                ),)
                self.l0.record_project_artifact_lookup(
                    request_id, invocation_id=invocation, outcome="found" if sources else "not_found",
                    source_refs=source_refs, artifact_refs=sources, payload={"facts": facts},
                )
            else:
                grant = self.tools[tool]
                value, references = grant.read(fact)
                facts = {fact: value} if references else {}
                sources = tuple(references)
                for ref in sources:
                    self.store.read(ref)
                self.l0.record_authorized_tool_result(
                    request_id, invocation_id=invocation, tool_ref=tool,
                    authorization_ref=grant.authority_ref, source_refs=sources or (
                        self.store.artifact({"tool": tool, "fact": fact, "found": False}),
                    ), outcome="completed" if sources else "unavailable", result=facts,
                )
            self._event(task_id, node_id, "TOOL_LOOKUP", request_id=request_id, tool=tool,
                        sources=list(sources), invocation_id=invocation)
        elif action == "fact":
            response = self.l0.respond(request_id, invocation_id=invocation, **answer)
            self._event(task_id, node_id, "DOWNSTREAM_L2", request_id=request_id,
                        invocation_id=invocation, response_id=response["response_id"], source_refs=list(refs),
                        resumed_from_work_item_id=work["work_item_id"],
                        graph_revision=graph.revision, node_version=graph.node_version(node_id))
        elif action == "clarify":
            if available or observed or (not steps and project_authorized):
                raise ValueError("clarification requires exhausted authorized lookup")
            latest_stage = latest["stage"] if steps else None
            if latest_stage is None:
                empty_ref = self.store.artifact(
                    {"lookup": "project_artifact", "fact": fact, "found": False,
                     "reason": "scope", **BOUNDARY}
                )
                self.l0.record_project_artifact_lookup(
                    request_id, invocation_id=invocation + ":project", outcome="not_found",
                    source_refs=(empty_ref,), artifact_refs=(),
                    payload={"facts": {}, "reason": "absent"},
                )
                latest_stage = "PROJECT_ARTIFACT"
            if latest_stage == "PROJECT_ARTIFACT":
                policy = self.store.artifact({"kind": "tool_registry_scope_check", "eligible_tools": []})
                self.l0.record_authorized_tool_result(
                    request_id, invocation_id=invocation + ":policy", tool_ref="local-tool-registry",
                    authorization_ref=policy, source_refs=(policy,), outcome="unavailable",
                )
            self.l0.ask_user(request_id, invocation_id=invocation, question=answer["question"])
        else:
            self.l0.abandon(request_id, reason=answer["reason"], retry=False)
            self._event(task_id, node_id, "L0_STOPPED", request_id=request_id, reason=answer["reason"])

    def _lookup_project(self, task_id, scope, fact):
        return self.project_artifacts.lookup(task_id, scope, fact)

    def respond(self, request_id, *, invocation_id, task_id, node_id, work_item_id,
                graph_revision, facts, source_refs):
        """Accept externally supplied facts only after a recorded clarification."""
        request = self.l0.get_request(request_id)
        if request is None:
            raise KeyError(request_id)
        with self._lock(request["task_id"]):
            self._validate_route(request["task_id"], self._task(request["task_id"]))
            if not any(step["stage"] == "ASK_USER" for step in self.l0.steps(request_id)):
                raise ValueError("request has no pending user clarification")
            existing = self.l0.get_response_by_invocation(invocation_id)
            if existing is None and self._task(request["task_id"])["status"] != "ACTIVE":
                raise ValueError("task is no longer active")
            if set(facts) != {request["requested_fact"]}:
                raise ValueError("clarification must answer exactly the requested fact")
            for ref in source_refs:
                try:
                    self.store.read(ref)
                except OSError as error:
                    raise ValueError("clarification evidence is unavailable") from error
            response = self.l0.respond(
                request_id, invocation_id=invocation_id, task_id=task_id, node_id=node_id,
                work_item_id=work_item_id, graph_revision=graph_revision, facts=facts,
                source_refs=source_refs,
            )
            if existing is None:
                self._event(task_id, node_id, "DOWNSTREAM_L2", request_id=request_id,
                            response_id=response["response_id"], resumed_from_work_item_id=work_item_id,
                            graph_revision=graph_revision, node_version=request["node_version"])
            return response

    def _implement(self, graph, node, work, *, behavior=None, behavior_ref=None, validator_ref=None,
                   semantic_ref=None, nomination_ref=None):
        task_id, node_id = graph.task_id, node.node_id
        if self.implementation_order is None or self.implementation_check is None:
            self._event(task_id, node_id, "IMPLEMENTATION_DISPATCH",
                        status="STOPPED", reason_code="implementation_adapter_unavailable",
                        node_version=work["node_version"])
            raise ValueError("no trusted local implementation order/checker")
        order = self.implementation_order(graph, node)
        if order is None:
            self._event(task_id, node_id, "IMPLEMENTATION_DISPATCH",
                        status="STOPPED", reason_code="no_authorization",
                        node_version=work["node_version"])
            raise ValueError("no authorization for local implementation")
        if behavior_ref is None:
            behavior_ref = order["behavior_ref"]
            behavior = self._evidence(behavior_ref)
            behavior_evidence = tuple(order["evidence_refs"])
            for ref in behavior_evidence:
                self._evidence(ref)
            if not behavior_evidence:
                raise ValueError("direct implementation requires independent behavior evidence")
            semantic_ref = self._check_behavior(
                graph, node, behavior, allowed=self.l2.primitive_allowlist.get(
                    (task_id, node_id, work["node_version"]), ()),
            )
            behavior_evidence += (semantic_ref,)
        else:
            behavior_evidence = (validator_ref, semantic_ref)
        authorization = order["authorization"]
        self._event(task_id, node_id, "IMPLEMENTATION_DISPATCH",
                    status="READY", node_version=work["node_version"],
                    behavior_ref=behavior_ref, semantic_ref=semantic_ref,
                    validator_refs=[ref for ref in (validator_ref, semantic_ref) if ref],
                    authorization_ref=getattr(authorization, "authority_ref", None))
        visible = l3_input(
            goal=node.contract, behavior=behavior,
            boundary={"reads": list(node.scope.reads), "writes": list(node.scope.writes)},
            artifact_kind=order["artifact_kind"], dependencies=graph.dependency_outputs(node_id),
            local_checks=node.verification_conditions,
            implementation_contract=order.get("implementation_contract"),
        )
        claim = {
            "worker": "recursive", "task_id": task_id, "node_id": node_id,
            "behavior_ref": behavior_ref, "behavior_verified": True,
            "behavior_evidence_refs": behavior_evidence, "authorization": authorization,
            "expected_graph_revision": graph.revision,
        }
        first = []

        def reserve(db, invocation):
            result = self.l3._claim_in_tx(db, invocation_id=invocation, **claim)
            first.append(result[0])
            return result

        def check_alternative(artifact):
            ref = self.store.artifact(artifact)
            checked = self.implementation_check(visible, artifact, ref)
            grant = self.l3._authorization(authorization)
            if (not set(checked["writes"]) <= set(grant.writes)
                    or set(checked["outputs"]) != {port.name for port in node.outputs}
                    or any(output != ref for output in checked["outputs"].values())):
                raise ValueError("implementation candidate escaped its verified scope")
            return checked["checks"]

        raw, artifact, invocation, candidate, tokens = self._local_candidate(
            graph, node, "L3", work, visible,
            adapt=lambda raw: l3_candidate(raw, artifact_kind=order["artifact_kind"]),
            check=check_alternative, before=reserve,
        )
        if first[0]["invocation_id"] != invocation:
            self.l3.cancel_implementation(first[0]["work_item_id"], reason="alternate candidate selected")
            self.l3.claim_implementation(invocation_id=invocation, **claim)
        l3_work = next(item for item in self.l3.works(task_id, node_id)
                       if item["invocation_id"] == invocation)
        artifact_ref = self.store.artifact(artifact)
        if "stop" in raw:
            self.l3.cancel_implementation(l3_work["work_item_id"], reason=artifact["reason"])
            self._fail_claim(work, artifact["reason"])
            return
        checked = self.implementation_check(visible, artifact, artifact_ref)
        checks = checked["checks"]
        needed = set(node.verification_conditions).union(*(d.checks for d in node.obligations))
        passed = set(checks) == needed and all(value["verdict"] == "PASS" for value in checks.values())
        for check in checks.values():
            self._evidence(check["evidence_ref"])
        args = {
            "writes": checked["writes"], "patch_refs": (artifact_ref,),
            "local_checks": {key: value["evidence_ref"] for key, value in checks.items()},
            "local_passed": passed, "candidate_id": candidate, "tokens_used": tokens,
        }
        if not passed:
            failures = tuple(dict.fromkeys(value["evidence_ref"] for value in checks.values()
                                           if value["verdict"] == "FAIL"))
            if not failures:
                self.l3.cancel_implementation(l3_work["work_item_id"], reason="independent evidence incomplete")
                self._fail_claim(work, "independent implementation evidence incomplete")
                return
            args.update(failure_class="behavior", failure_evidence_refs=failures,
                        responsible_node_id=node_id, reason="independent local implementation check failed")
        else:
            outputs = checked["outputs"]
            if any(ref != artifact_ref for ref in outputs.values()):
                self._event(task_id, node_id, "OUTPUT_BINDING_REJECTED", invocation_id=invocation,
                            node_version=work["node_version"], artifact_ref=artifact_ref,
                            outputs=outputs, local_verification="PASS",
                            reason_code="OUTPUT_BINDING_REJECTED")
                self.l3.cancel_implementation(
                    l3_work["work_item_id"],
                    reason="output binding rejected: implementation output is not the verified artifact",
                )
                raise ValueError("implementation output is not the verified artifact")
        cause = ({"change_kind": "feedback", "change_ref": validator_ref, "feedback_ref": validator_ref}
                 if validator_ref else {})
        result = self.l3.submit_implementation(l3_work["work_item_id"], args, **cause)
        self._event(task_id, node_id, "IMPLEMENTATION_CHECKED", invocation_id=invocation,
                    status=result["local_verification"], work_item_id=l3_work["work_item_id"],
                    flowback_id=result["flowback_id"], node_version=work["node_version"],
                    validator_refs=list(args["local_checks"].values()))
        if passed:
            recursive_primitives.implementation_feedback(
                self, graph, node, invocation, order, artifact_ref, checks, nomination_ref,
                verified_writes=checked["writes"],
            )
            self._complete(graph, node, work, checked["outputs"], checks, artifact_ref)
