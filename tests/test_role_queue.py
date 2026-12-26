"""Offline state-machine checks for the opt-in role queue."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_factory.common.storage import Store
from data_factory.role_queue import RoleQueue


class RoleQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.store = Store(self.path)
        self.store.append("raw", "source", {"kind": "source", "training_eligible": False})
        self.store.append("raw", "license", {"kind": "license-evidence", "training_eligible": False})
        self.store.append("raw", "contamination", {"kind": "contamination-evidence", "training_eligible": False})
        self.store.append("raw", "review", {"kind": "review", "source_ref": "source",
                                                 "decision": "ACCEPTED", "scope": "role_task",
                                                 "license_ref": "license",
                                                 "contamination_ref": "contamination",
                                                 "training_eligible": False})
        self.q = RoleQueue(self.store, run_id="run", max_claims=3)

    def add(self, work="one", candidate="c1", role="L1"):
        return self.q.enqueue(work_item_id=work, task_id="task", role=role,
                              node_id="node", invocation_id="invoke:" + work,
                              candidate_id=candidate, revision="rev1",
                              source_evidence={"source_ref": "source", "review_ref": "review",
                                               "authority": "reviewed-task"}, payload={})

    def candidate(self):
        return {"teacher_content": {"raw_ref": "raw"},
                "runtime_assembly": {"projection_ref": "projection"},
                "tool_observations": [], "verification": {"status": "PASS"},
                "soft_evaluation": {"status": "UNSCORED"},
                "admission": {"training_eligible": False, "status": "NOT_ADMITTED"}}

    def test_suspend_feedback_resume_other_work_and_duplicate(self):
        self.add()
        self.add("other", "c2")
        self.assertEqual(self.q.claim("L1")["work_item_id"], "one")
        self.q.suspend("one", request_id="req", message_id="m1", request={"need": "fact"})
        self.assertEqual(self.q.claim("L1")["work_item_id"], "other")
        self.assertEqual(self.q.suspend("one", request_id="req", message_id="m1",
                                        request={"need": "fact"})["status"], "WAITING")
        with self.assertRaises(ValueError):
            self.q.feedback("one", request_id="wrong", revision="rev1",
                            message_id="bad", feedback={"fact": 1})
        self.q.feedback("one", request_id="req", revision="rev1",
                        message_id="m2", feedback={"fact": 1})
        self.assertEqual(self.q.feedback("one", request_id="req", revision="rev1",
                                         message_id="m2", feedback={"fact": 1})["status"], "READY")
        self.assertEqual(self.q.claim("L1")["work_item_id"], "one")
        self.assertEqual(self.q.get("one")["feedback"], {"fact": 1})

    def test_candidates_do_not_conflict_in_trace_ledger(self):
        self.add()
        self.add("other", "c2")
        self.q.claim("L1")
        self.q.claim("L1")
        first = self.q.ledger_claim("one", attempt=1)
        second = self.q.ledger_claim("other", attempt=1)
        self.assertNotEqual(first["key"], second["key"])
        self.assertEqual(self.q.ledger_claim("one", attempt=1)["state"], "in_flight")
        # Negative control: the legacy task identity collapses both candidates.
        self.assertEqual(self.q.ledger.claim(run_id="negative", task_id="task",
                                             layer="L1")["state"], "claimed")
        self.assertEqual(self.q.ledger.claim(run_id="negative", task_id="task",
                                             layer="L1")["state"], "in_flight")

    def test_restart_and_uncertain_call_isolation(self):
        self.add()
        self.add("other", "c2")
        self.q.claim("L1")
        self.q.claim("L1")
        self.q.ledger_claim("one")
        reopened = RoleQueue(Store(self.path), run_id="run", max_claims=3)
        reopened.recover()
        self.assertEqual(reopened.get("one")["status"], "NEEDS_RECONCILIATION")
        self.assertEqual(reopened.claim("L1")["work_item_id"], "other")
        self.assertEqual(reopened.ledger.in_flight_calls("run")[0]["status"], "IN_FLIGHT")
        with self.assertRaises(ValueError):
            reopened.resolve_uncertain("one", resolution_ref="source", retry=True)
        self.store.append("raw", "settlement", {
            "kind": "role-call-settlement", "work_item_id": "one",
            "outcome": "RETRY_AUTHORIZED", "evidence_ref": "review",
            "training_eligible": False})
        reopened.resolve_uncertain("one", resolution_ref="settlement", retry=True)
        reopened.claim("L1")
        self.assertEqual(reopened.runtime_identity("one")["attempt"], 2)

    def test_completion_parent_and_failure_isolation(self):
        self.add()
        self.add("other", "c2")
        self.q.claim("L1")
        self.q.claim("L1")
        self.q.fail("other", error=RuntimeError("sensitive text"))
        self.assertEqual(self.q.get("other")["error"], "RuntimeError")
        done = self.q.complete("one", message_id="complete", candidate_record=self.candidate())
        self.assertEqual(done["status"], "DONE")
        self.assertEqual(self.q.complete("one", message_id="complete",
                                         candidate_record=self.candidate())["status"], "DONE")
        child = self.q.submit_downstream("one", message_id="handoff",
                                         work_item_id="child", task_id="task", role="L2",
                                         node_id="node2", invocation_id="invoke:child",
                                         candidate_id="c3", revision="rev1")
        self.assertEqual(child["status"], "READY")
        self.assertEqual(self.q.claim("L2")["work_item_id"], "child")
        self.assertFalse(self.store.get("raw", child["parent_refs"][0])["training_eligible"])

    def test_direct_task_rejects_missing_evidence_and_training_admission(self):
        with self.assertRaises(ValueError):
            self.q.enqueue(work_item_id="bad", task_id="task", role="L3",
                           node_id="node", invocation_id="invoke:bad",
                           candidate_id="c", revision="r")
        self.store.append("raw", "bad-review", {"source_ref": "other",
                                                 "decision": "ACCEPTED", "scope": "role_task",
                                                 "license_ref": "license",
                                                 "contamination_ref": "contamination"})
        with self.assertRaises(ValueError):
            self.q.enqueue(work_item_id="bad", task_id="task", role="L3",
                           node_id="node", invocation_id="invoke:bad",
                           candidate_id="c", revision="r",
                           source_evidence={"source_ref": "source", "review_ref": "bad-review",
                                            "authority": "reviewed-task"})
        self.add()
        self.q.claim("L1")
        candidate = self.candidate()
        candidate["admission"]["training_eligible"] = True
        with self.assertRaises(ValueError):
            self.q.complete("one", message_id="bad-completion", candidate_record=candidate)
        self.store.append("raw", "forged-parent", {
            "version": "role-queue-0.1", "task_id": "task",
            "work_item_id": "one", "training_eligible": False})
        with self.assertRaises(ValueError):
            self.q.enqueue(work_item_id="forged-child", task_id="task", role="L2",
                           node_id="node", invocation_id="invoke:forged",
                           candidate_id="c", revision="r",
                           parent_refs=["forged-parent"])

    def test_expired_feedback_and_recovery_budget(self):
        self.q.enqueue(work_item_id="expired", task_id="task", role="L3",
                       node_id="node", invocation_id="invoke:expired",
                       candidate_id="c", revision="r",
                       source_evidence={"source_ref": "source", "review_ref": "review",
                                        "authority": "reviewed-task"},
                       payload={"feedback_expires_at": "2000-01-01T00:00:00Z"})
        self.q.claim("L3")
        self.q.suspend("expired", request_id="r1", message_id="s",
                       request={"need": "fact"})
        with self.assertRaisesRegex(ValueError, "expired feedback"):
            self.q.feedback("expired", request_id="r1", revision="r",
                            message_id="f", feedback={"fact": 1})
        self.assertEqual(self.q.get("expired")["status"], "WAITING")

    def test_upstream_l0_feedback_resumes_only_matching_suspended_role(self):
        self.add()
        self.add("other", "c2")
        self.q.claim("L1")
        self.q.claim("L1")
        self.q.suspend("one", request_id="req", message_id="suspend",
                       request={"missing": "policy"})
        upstream = self.q.submit_upstream(
            "one", request_id="req", message_id="upstream",
            work_item_id="l0", task_id="task", role="L0", node_id="node",
            invocation_id="invoke:l0", candidate_id="c3", revision="rev1")
        self.assertEqual(upstream["status"], "READY")
        self.q.claim("L0")
        self.q.complete("l0", message_id="done-l0", candidate_record=self.candidate())
        with self.assertRaises(ValueError):
            self.q.feedback_from_upstream(
                "other", request_id="req", revision="rev1", message_id="wrong",
                upstream_work_item_id="l0", feedback={"fact": 1})
        self.q.feedback_from_upstream(
            "one", request_id="req", revision="rev1", message_id="feedback",
            upstream_work_item_id="l0", feedback={"fact": 1})
        self.assertEqual(self.q.get("one")["status"], "READY")
        self.assertEqual(self.q.claim("L1")["work_item_id"], "one")
        self.assertEqual(self.q.get("one")["feedback"]["fact"], 1)

    def test_operator_answer_requires_scoped_evidence_after_ask_user(self):
        self.add()
        self.q.claim("L1")
        self.q.suspend("one", request_id="ask", message_id="suspend-ask",
                       request={"category": "USER_BUSINESS_DECISION"})
        self.q.submit_upstream(
            "one", request_id="ask", message_id="upstream-ask",
            work_item_id="l0-ask", task_id="task", role="L0", node_id="node",
            invocation_id="invoke:l0-ask", candidate_id="c3", revision="rev1")
        self.q.claim("L0")
        candidate = self.candidate()
        candidate["verification"]["status"] = "ASK_USER"
        self.q.complete("l0-ask", message_id="done-ask", candidate_record=candidate)
        with self.assertRaises(ValueError):
            self.q.feedback_from_upstream(
                "one", request_id="ask", revision="rev1", message_id="wrong-ask",
                upstream_work_item_id="l0-ask", feedback={"value": "guess"})
        self.store.append("raw", "wrong-answer", {
            "kind": "role-operator-answer", "decision": "ACCEPTED",
            "run_id": "run", "task_id": "other", "work_item_id": "one",
            "request_id": "ask", "source": "operator", "value": "fact",
            "training_eligible": False})
        with self.assertRaises(ValueError):
            self.q.feedback_from_operator(
                "one", request_id="ask", revision="rev1",
                message_id="wrong-source", answer_ref="wrong-answer")
        self.store.append("raw", "answer", {
            "kind": "role-operator-answer", "decision": "ACCEPTED",
            "run_id": "run", "task_id": "task", "work_item_id": "one",
            "request_id": "ask", "source": "operator", "value": "fact",
            "training_eligible": False})
        self.q.feedback_from_operator(
            "one", request_id="ask", revision="rev1",
            message_id="accepted-answer", answer_ref="answer")
        self.assertEqual(self.q.claim("L1")["work_item_id"], "one")


if __name__ == "__main__":
    unittest.main()
