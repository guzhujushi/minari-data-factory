"""Persistent, single-worker logical queues for independent L0--L3 work.

This is an opt-in scheduling surface.  It does not call a teacher or change the
existing batch lane.  A worker may use ``ledger_task_id`` for TraceLedger's
legacy (run, task, layer, attempt) key, then use LayeredRuntime and its normal
projection/Validator/recovery path.  The original task ID stays in this queue.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from .common.schema import canonical, digest
from .common.storage import safe
from .trace_ledger import TraceLedger, utc_now

ROLES = ("L0", "L1", "L2", "L3")
VERSION = "role-queue-0.1"


class RoleQueue:
    def __init__(self, store, *, run_id, max_claims):
        if not run_id or not isinstance(max_claims, int) or max_claims < 1:
            raise ValueError("run_id and positive max_claims required")
        self.store, self.run_id, self.max_claims = store, str(run_id), max_claims
        self.ledger = TraceLedger(store)
        with store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS role_work (
                    run_id TEXT NOT NULL, work_item_id TEXT NOT NULL,
                    task_id TEXT NOT NULL, role TEXT NOT NULL, node_id TEXT NOT NULL,
                    invocation_id TEXT NOT NULL, candidate_id TEXT NOT NULL,
                    parent_refs TEXT NOT NULL, source_evidence TEXT NOT NULL,
                    revision TEXT NOT NULL, status TEXT NOT NULL,
                    request_id TEXT, claim_count INTEGER NOT NULL DEFAULT 0,
                    payload TEXT NOT NULL, feedback TEXT, result_ref TEXT,
                    error TEXT, updated_at TEXT NOT NULL,
                    PRIMARY KEY(run_id, work_item_id),
                    UNIQUE(run_id, invocation_id),
                    UNIQUE(run_id, request_id)
                );
                CREATE INDEX IF NOT EXISTS role_work_ready
                    ON role_work(run_id, role, status, updated_at);
                CREATE TABLE IF NOT EXISTS role_queue_messages (
                    run_id TEXT NOT NULL, message_id TEXT NOT NULL,
                    work_item_id TEXT NOT NULL, kind TEXT NOT NULL,
                    payload_digest TEXT NOT NULL,
                    PRIMARY KEY(run_id, message_id)
                );
            """)

    @staticmethod
    def ledger_task_id(work_item_id):
        """Stable namespace for the legacy TraceLedger uniqueness constraint."""
        if not work_item_id:
            raise ValueError("work_item_id required")
        return "role-work:" + digest([str(work_item_id)])

    def ledger_claim(self, work_item_id, *, attempt=1, call_kind="original",
                     provider="UNKNOWN", model="UNKNOWN"):
        """Reserve a call for a manual worker; settle it before Runtime.invoke.

        LayeredRuntime.invoke claims its own call, so callers using that method
        should pass runtime_identity instead of preclaiming here.
        """
        item = self.get(work_item_id)
        if item is None or item["status"] != "CLAIMED":
            raise ValueError("only a claimed work item can reserve a model call")
        if attempt > self.max_claims or attempt < 1:
            raise ValueError("call budget exhausted")
        return self.ledger.claim(run_id=self.run_id,
                                 task_id=self.ledger_task_id(work_item_id),
                                 layer=item["role"], attempt=attempt,
                                 call_kind=call_kind, provider=provider, model=model)

    def runtime_identity(self, work_item_id):
        """Arguments for an opt-in LayeredRuntime.invoke call by a later worker.

        The queue never issues a model call.  LayeredRuntime owns its ledger
        claim and refuses an unresolved IN_FLIGHT call on replay.
        """
        item = self.get(work_item_id)
        if item is None or item["status"] != "CLAIMED":
            raise ValueError("work item must be claimed")
        return dict(role_id=item["role"], trajectory_id=item["work_item_id"],
                    invocation_id=item["invocation_id"], run_id=self.run_id,
                    task_id=self.ledger_task_id(work_item_id),
                    attempt=item["claim_count"])

    def _row(self, row):
        if row is None:
            return None
        keys = ("run_id", "work_item_id", "task_id", "role", "node_id",
                "invocation_id", "candidate_id", "parent_refs", "source_evidence",
                "revision", "status", "request_id", "claim_count", "payload",
                "feedback", "result_ref", "error", "updated_at")
        value = dict(zip(keys, row))
        for key in ("parent_refs", "source_evidence", "payload", "feedback"):
            if value[key] is not None:
                value[key] = json.loads(value[key])
        value["training_eligible"] = False
        return value

    def get(self, work_item_id):
        with self.store.connect() as db:
            return self._row(db.execute(
                "SELECT * FROM role_work WHERE run_id=? AND work_item_id=?",
                (self.run_id, work_item_id)).fetchone())

    def enqueue(self, *, work_item_id, task_id, role, node_id, invocation_id,
                candidate_id, revision, parent_refs=(), source_evidence=None,
                payload=None):
        if role not in ROLES or not all((work_item_id, task_id, node_id,
                                         invocation_id, candidate_id, revision)):
            raise ValueError("complete work identity and valid role required")
        parents = list(parent_refs)
        evidence = source_evidence or {}
        if not parents and not (isinstance(evidence, dict)
                                and evidence.get("source_ref")
                                and evidence.get("authority")
                                and evidence.get("review_ref")):
            raise ValueError("root role task needs independent source, authority and review evidence")
        if not parents:
            source = self.store.get("raw", evidence["source_ref"])
            review = self.store.get("raw", evidence["review_ref"])
            if (not source or not review
                    or review.get("source_ref") != evidence["source_ref"]
                    or review.get("decision") != "ACCEPTED"
                    or review.get("scope") != "role_task"
                    or not review.get("license_ref")
                    or not review.get("contamination_ref")):
                raise ValueError("root task needs accepted, source-linked role review with license and contamination evidence")
            if (not self.store.get("raw", review["license_ref"])
                    or not self.store.get("raw", review["contamination_ref"])):
                raise ValueError("root review evidence references must exist in Store")
        if parents and not all(isinstance(ref, str) and ref for ref in parents):
            raise ValueError("invalid parent reference")
        for ref in parents:
            prior = self.store.get("raw", ref)
            if (not prior or prior.get("version") != VERSION
                    or prior.get("task_id") != str(task_id)
                    or prior.get("training_eligible") is not False
                    or (prior.get("kind") == "role-queue-request"
                        and (role != "L0" or prior.get("role") == "L0"))):
                raise ValueError("parent reference has no valid candidate evidence")
            if prior.get("kind") == "role-queue-request":
                waiting = self.get(prior.get("work_item_id"))
                if (waiting is None or waiting["status"] != "WAITING"
                        or waiting["request_id"] != prior.get("request_id")
                        or prior.get("run_id") != self.run_id
                        or ref != "role-request:" + digest(
                            [self.run_id, prior.get("request_id")])):
                    raise ValueError("upstream request is no longer suspended")
            else:
                parent_id = prior.get("work_item_id")
                parent = self.get(parent_id)
                if (not parent_id or parent is None or parent["status"] != "DONE"
                        or prior.get("run_id") != self.run_id
                        or ref != "role-candidate:" + digest([self.run_id, parent_id])
                        or parent["result_ref"] != digest(prior)):
                    raise ValueError("parent reference has no completed candidate")
        payload = payload or {}
        safe(dict(parent_refs=parents, source_evidence=evidence, payload=payload))
        incoming = (str(task_id), role, str(node_id), str(invocation_id),
                    str(candidate_id), canonical(parents), canonical(evidence),
                    str(revision), canonical(payload))
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT task_id,role,node_id,invocation_id,candidate_id,"
                             "parent_refs,source_evidence,revision,payload FROM role_work "
                             "WHERE run_id=? AND work_item_id=?",
                             (self.run_id, work_item_id)).fetchone()
            if old is not None:
                if tuple(old) != incoming:
                    raise ValueError("conflicting work item identity")
                return self.get(work_item_id)
            db.execute("INSERT INTO role_work(run_id,work_item_id,task_id,role,node_id,"
                       "invocation_id,candidate_id,parent_refs,source_evidence,revision,"
                       "status,payload,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,'READY',?,?)",
                       (self.run_id, work_item_id, *incoming[:8], incoming[8], utc_now()))
        return self.get(work_item_id)

    def submit_downstream(self, parent_work_item_id, *, message_id, **child):
        """Create a child only from a completed parent's saved candidate."""
        parent = self.get(parent_work_item_id)
        if parent is None or parent["status"] != "DONE" or not parent["result_ref"]:
            raise ValueError("downstream submission requires completed parent")
        parent_ref = "role-candidate:" + digest([self.run_id, parent_work_item_id])
        if not self.store.get("raw", parent_ref):
            raise ValueError("parent candidate record unavailable")
        if child.get("task_id") != parent["task_id"]:
            raise ValueError("downstream task lineage mismatch")
        if child.get("parent_refs") not in (None, (), [], [parent_ref], (parent_ref,)):
            raise ValueError("downstream parent reference mismatch")
        child["parent_refs"] = [parent_ref]
        result = self.enqueue(**child)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._message(db, message_id=message_id, work_item_id=child["work_item_id"],
                          kind="DOWNSTREAM", payload=[parent_work_item_id, child["work_item_id"]])
        return result

    def claim(self, role):
        if role not in ROLES:
            raise ValueError("invalid role")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT work_item_id FROM role_work WHERE run_id=? AND role=? "
                             "AND status='READY' AND claim_count<? ORDER BY updated_at,work_item_id LIMIT 1",
                             (self.run_id, role, self.max_claims)).fetchone()
            if row is None:
                return None
            work_id = row[0]
            db.execute("UPDATE role_work SET status='CLAIMED',claim_count=claim_count+1,"
                       "updated_at=? WHERE run_id=? AND work_item_id=?",
                       (utc_now(), self.run_id, work_id))
        return self.get(work_id)

    def _message(self, db, *, message_id, work_item_id, kind, payload):
        if not message_id:
            raise ValueError("message_id required")
        fingerprint = digest(payload)
        old = db.execute("SELECT work_item_id,kind,payload_digest FROM role_queue_messages "
                         "WHERE run_id=? AND message_id=?", (self.run_id, message_id)).fetchone()
        if old is not None:
            if tuple(old) != (work_item_id, kind, fingerprint):
                raise ValueError("conflicting duplicate message")
            return False
        db.execute("INSERT INTO role_queue_messages VALUES(?,?,?,?,?)",
                   (self.run_id, message_id, work_item_id, kind, fingerprint))
        return True

    def suspend(self, work_item_id, *, request_id, message_id, request):
        if not request_id:
            raise ValueError("request_id required")
        safe(request)
        row = self.get(work_item_id)
        if row is None or row["status"] not in {"CLAIMED", "WAITING"}:
            raise ValueError("suspend requires claimed work")
        self.store.append("raw", "role-request:" + digest([self.run_id, request_id]),
                          dict(version=VERSION, kind="role-queue-request",
                               run_id=self.run_id, task_id=row["task_id"],
                               work_item_id=work_item_id, request_id=request_id,
                               role=row["role"], request=request,
                               training_eligible=False))
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._message(db, message_id=message_id, work_item_id=work_item_id,
                                 kind="SUSPEND", payload=[request_id, request]):
                return self.get(work_item_id)
            row = self.get(work_item_id)
            if row is None or row["status"] != "CLAIMED":
                raise ValueError("suspend requires claimed work")
            db.execute("UPDATE role_work SET status='WAITING',request_id=?,updated_at=? "
                       "WHERE run_id=? AND work_item_id=?",
                       (request_id, utc_now(), self.run_id, work_item_id))
        return self.get(work_item_id)

    def submit_upstream(self, waiting_work_item_id, *, request_id, message_id, **child):
        """Submit an L0 information task linked to a suspended role request."""
        waiting = self.get(waiting_work_item_id)
        if (waiting is None or waiting["status"] != "WAITING"
                or waiting["request_id"] != request_id or child.get("role") != "L0"
                or child.get("task_id") != waiting["task_id"]):
            raise ValueError("upstream submission requires the matching suspended role")
        request_ref = "role-request:" + digest([self.run_id, request_id])
        if not self.store.get("raw", request_ref):
            raise ValueError("suspended request record unavailable")
        child["parent_refs"] = [request_ref]
        result = self.enqueue(**child)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._message(db, message_id=message_id, work_item_id=child["work_item_id"],
                          kind="UPSTREAM", payload=[waiting_work_item_id, request_id,
                                                     child["work_item_id"]])
        return result

    def feedback_from_upstream(self, waiting_work_item_id, *, request_id,
                               revision, message_id, upstream_work_item_id, feedback):
        upstream = self.get(upstream_work_item_id)
        request_ref = "role-request:" + digest([self.run_id, request_id])
        candidate = (self.store.read(upstream["result_ref"])
                     if upstream is not None and upstream.get("result_ref") else None)
        if (upstream is None or upstream["status"] != "DONE"
                or upstream["role"] != "L0" or upstream["task_id"] !=
                (self.get(waiting_work_item_id) or {}).get("task_id")
                or upstream["parent_refs"] != [request_ref]
                or (candidate or {}).get("verification", {}).get("status")
                not in {"RECOVERABLE", "PASS"}):
            raise ValueError("feedback requires a completed matching L0 request")
        return self.feedback(waiting_work_item_id, request_id=request_id,
                             revision=revision, message_id=message_id,
                             feedback=dict(feedback, upstream_result_ref=upstream["result_ref"]))

    def feedback_from_operator(self, waiting_work_item_id, *, request_id,
                               revision, message_id, answer_ref):
        """Resume an ASK_USER request only with a saved, work-scoped answer."""
        item = self.get(waiting_work_item_id)
        answer = self.store.get("raw", answer_ref)
        if (item is None or item["status"] != "WAITING"
                or item["request_id"] != request_id
                or not isinstance(answer, dict)
                or answer.get("kind") != "role-operator-answer"
                or answer.get("decision") != "ACCEPTED"
                or answer.get("run_id") != self.run_id
                or answer.get("task_id") != item["task_id"]
                or answer.get("work_item_id") != waiting_work_item_id
                or answer.get("request_id") != request_id
                or answer.get("training_eligible") is not False
                or not answer.get("source") or "value" not in answer):
            raise ValueError("operator feedback requires accepted work-scoped answer evidence")
        return self.feedback(waiting_work_item_id, request_id=request_id,
                             revision=revision, message_id=message_id,
                             feedback=dict(request_id=request_id,
                                           answer_ref=answer_ref,
                                           status="OPERATOR_ANSWER",
                                           training_eligible=False))

    def feedback(self, work_item_id, *, request_id, revision, message_id, feedback):
        safe(feedback)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._message(db, message_id=message_id, work_item_id=work_item_id,
                                 kind="FEEDBACK", payload=[request_id, revision, feedback]):
                return self.get(work_item_id)
            row = self.get(work_item_id)
            if (row is None or row["status"] != "WAITING"
                    or row["request_id"] != request_id or row["revision"] != revision):
                raise ValueError("stale or unsolicited feedback")
            expires_at = row["payload"].get("feedback_expires_at")
            if expires_at is not None:
                if datetime.fromisoformat(expires_at.replace("Z", "+00:00")) <= datetime.now(timezone.utc):
                    raise ValueError("expired feedback")
            db.execute("UPDATE role_work SET status='READY',request_id=NULL,feedback=?,"
                       "updated_at=? WHERE run_id=? AND work_item_id=?",
                       (canonical(feedback), utc_now(), self.run_id, work_item_id))
        return self.get(work_item_id)

    def complete(self, work_item_id, *, message_id, candidate_record):
        """Save one layer candidate with explicit evidence categories, then finish."""
        required = ("teacher_content", "runtime_assembly", "tool_observations",
                    "verification", "soft_evaluation", "admission")
        if not isinstance(candidate_record, dict) or any(k not in candidate_record for k in required):
            raise ValueError("candidate evidence categories required")
        if candidate_record["admission"].get("training_eligible") is not False:
            raise ValueError("training_eligible must remain false")
        safe(candidate_record)
        item = self.get(work_item_id)
        if item is None:
            raise ValueError("unknown work item")
        record = dict(candidate_record, version=VERSION, run_id=self.run_id,
                      task_id=item["task_id"], work_item_id=work_item_id,
                      node_id=item["node_id"], invocation_id=item["invocation_id"],
                      candidate_id=item["candidate_id"], role=item["role"],
                      parent_refs=item["parent_refs"], revision=item["revision"],
                      source_evidence=item["source_evidence"],
                      training_eligible=False)
        ref = self.store.artifact(record)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._message(db, message_id=message_id, work_item_id=work_item_id,
                                 kind="COMPLETE", payload=ref):
                return self.get(work_item_id)
            if item["status"] != "CLAIMED":
                raise ValueError("completion requires claimed work")
            db.execute("UPDATE role_work SET status='DONE',result_ref=?,updated_at=? "
                       "WHERE run_id=? AND work_item_id=? AND status='CLAIMED'",
                       (ref, utc_now(), self.run_id, work_item_id))
        self.store.append("raw", "role-candidate:" + digest([self.run_id, work_item_id]), record)
        return self.get(work_item_id)

    def fail(self, work_item_id, *, error):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.get(work_item_id)
            if row is None or row["status"] != "CLAIMED":
                raise ValueError("failure requires claimed work")
            db.execute("UPDATE role_work SET status='FAILED',error=?,updated_at=? "
                       "WHERE run_id=? AND work_item_id=?",
                       (type(error).__name__, utc_now(), self.run_id, work_item_id))
        return self.get(work_item_id)

    def resolve_uncertain(self, work_item_id, *, resolution_ref, retry=False):
        """Require independent settlement evidence before any uncertain retry."""
        resolution = self.store.get("raw", resolution_ref)
        if not resolution:
            raise ValueError("settlement evidence must be persisted in Store")
        item = self.get(work_item_id)
        if item is None or item["status"] != "NEEDS_RECONCILIATION":
            raise ValueError("work item is not awaiting reconciliation")
        if retry and (resolution.get("kind") != "role-call-settlement"
                      or resolution.get("work_item_id") != work_item_id
                      or resolution.get("outcome") not in {"NOT_ISSUED", "RETRY_AUTHORIZED"}
                      or not resolution.get("evidence_ref")):
            raise ValueError("retry requires explicit, work-scoped settlement evidence")
        if retry and item["claim_count"] >= self.max_claims:
            raise ValueError("claim budget exhausted")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE role_work SET status=?,error=?,updated_at=? "
                       "WHERE run_id=? AND work_item_id=? AND status='NEEDS_RECONCILIATION'",
                       ("READY" if retry else "FAILED", "settled:" + resolution_ref,
                        utc_now(), self.run_id, work_item_id))
        return self.get(work_item_id)

    def recover(self):
        """After restart, requeue safe claims; quarantine uncertain model calls."""
        with self.store.connect() as db:
            completed = db.execute("SELECT work_item_id,result_ref FROM role_work WHERE "
                                   "run_id=? AND status='DONE'", (self.run_id,)).fetchall()
        for work_id, ref in completed:
            record_id = "role-candidate:" + digest([self.run_id, work_id])
            if self.store.get("raw", record_id) is None:
                self.store.append("raw", record_id, self.store.read(ref))
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT work_item_id,task_id,role,claim_count FROM role_work WHERE "
                                  "run_id=? AND status='CLAIMED'", (self.run_id,)).fetchall():
                work_id, task_id, role, count = row
                calls = [c for c in self.ledger.in_flight_calls(self.run_id)
                         if (c["task_id"] == self.ledger_task_id(work_id)
                             or (c["task_id"] == task_id and c["layer"] == role))]
                status = "NEEDS_RECONCILIATION" if calls else (
                    "READY" if count < self.max_claims else "FAILED")
                db.execute("UPDATE role_work SET status=?,updated_at=? WHERE run_id=? AND work_item_id=?",
                           (status, utc_now(), self.run_id, work_id))
        return {role: self.counts(role) for role in ROLES}

    def counts(self, role):
        with self.store.connect() as db:
            return dict(db.execute("SELECT status,COUNT(*) FROM role_work WHERE run_id=? "
                                   "AND role=? GROUP BY status", (self.run_id, role)))
