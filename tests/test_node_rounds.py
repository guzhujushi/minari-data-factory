"""Directed SQLite, budget, feedback, and reopen tests for RD-03."""

import sqlite3
import unittest
from contextlib import closing
from tempfile import TemporaryDirectory

from data_factory.common.storage import Store
from data_factory.node_graph import Atomicity, Node, Obligation, Scope
from data_factory.node_queue import NodeQueue
from data_factory.node_rounds import (
    NodeRounds,
    RoundBudget,
    RoundBudgetExceeded,
    RoundCauseRejected,
    RoundInvocationConflict,
    RoundStopped,
)
from data_factory.role_queue import RoleQueue


ATOMIC = Atomicity(True, True, True, True, "Bounded contract and independent check")
COMPOSITE = Atomicity(True, False, True, True, "Requires separately bounded children")


def node(node_id, parent=None, *, contract=None, obligations=()):
    return Node(
        node_id,
        contract or f"Contract for {node_id}",
        Scope(("source",), ("target",)),
        ("independent",),
        COMPOSITE if obligations else ATOMIC,
        parent_id=parent,
        constraints=("read one source",),
        obligations=obligations,
    )


def group(name, *children, mode="AND", checks=()):
    return Obligation(name, f"Complete {name}", children, mode, checks)


def solo_graph(contract="Contract for solo"):
    return (node("solo", contract=contract),)


def split_graph():
    return (
        node("root", obligations=(group("all", "left", "right"),)),
        node("left", "root"),
        node("right", "root"),
    )


def budget(**overrides):
    values = {
        "max_invocations": 20,
        "max_tokens": 10_000,
        "max_node_rounds": 6,
        "max_no_progress_rounds": 2,
    }
    values.update(overrides)
    return RoundBudget(**values)


def round_args(node_id, number, *, role="L2", candidate=None, invocation=None,
               input_refs=None, output_refs=None, validator_refs=None, **extra):
    args = {
        "task_id": "task",
        "node_id": node_id,
        "role": role,
        "attempt": number,
        "invocation_id": invocation or f"inv-{node_id}-{number}",
        "candidate_id": candidate or f"cand-{node_id}-{number}",
        "input_refs": input_refs or (f"input:{node_id}:{number}",),
        "output_refs": output_refs or (f"output:{node_id}:{number}",),
        "validator_refs": validator_refs or (f"validator:{node_id}:{number}",),
    }
    args.update(extra)
    return args


class NodeRoundsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.store = Store(self.directory)

    def _queue(self, graph, *, task_id="task", max_claims=10):
        queue = NodeQueue(self.store, run_id="run", max_claims=max_claims)
        queue.create_graph(task_id, graph)
        return queue

    def test_same_node_rounds_append_real_feedback_and_preserve_history(self):
        queue = self._queue(solo_graph())
        rounds = NodeRounds(
            self.store, run_id="run", budget=budget(), queue=queue,
        )
        first_args = round_args(
            "solo", 1,
            input_refs=("input:goal",),
            output_refs=("output:1",),
            validator_refs=("validator:fail:1",),
            state_ref="state:1",
            tokens_used=100,
        )
        first = rounds.submit(**first_args)
        self.assertEqual(first["round"], 1)
        self.assertEqual(first["attempt"], 1)
        self.assertEqual(first["graph_revision"], 1)
        self.assertEqual(first["node_version"], 1)
        self.assertEqual(first["role"], "L2")
        self.assertIsNone(first["feedback_ref"])
        self.assertIsNone(first["change_kind"])
        self.assertTrue(first["work_item_id"].startswith("node-round:"))
        self.assertFalse(first["training_eligible"])
        self.assertFalse(first["production_enabled"])

        second = rounds.submit(**round_args(
            "solo", 2,
            candidate="cand-solo-revised",
            input_refs=("input:goal", "output:1", "validator:fail:1"),
            output_refs=("output:2",),
            validator_refs=("validator:pass:2",),
            feedback_ref="validator:fail:1",
            change_kind="feedback",
            change_ref="validator:fail:1",
            state_ref="state:2",
            tokens_used=120,
        ))
        self.assertEqual(second["round"], 2)
        self.assertEqual(second["attempt"], 2)
        self.assertEqual(second["task_id"], "task")
        self.assertEqual(second["node_id"], "solo")
        self.assertNotEqual(first["work_item_id"], second["work_item_id"])
        self.assertEqual(second["feedback_ref"], "validator:fail:1")
        self.assertEqual(second["change_kind"], "feedback")
        self.assertEqual(second["change_ref"], "validator:fail:1")
        self.assertEqual(
            second["input_refs"],
            ("input:goal", "output:1", "validator:fail:1"),
        )
        self.assertEqual(rounds.get(first["work_item_id"]), first)
        self.assertEqual(rounds.rounds("task", "solo"), [first, second])
        task_budget = rounds.budget("task")
        self.assertEqual(task_budget["used_invocations"], 2)
        self.assertEqual(task_budget["used_tokens"], 220)
        self.assertEqual(task_budget["remaining_invocations"], 18)
        self.assertEqual(rounds.node_state("task", "solo")["round_count"], 2)

        with closing(self.store.connect()) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "UPDATE node_round_items SET candidate_id='rewritten' "
                    "WHERE work_item_id=?", (first["work_item_id"],),
                )
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "DELETE FROM node_round_items WHERE work_item_id=?",
                    (first["work_item_id"],),
                )
        self.assertEqual(rounds.get(first["work_item_id"]), first)

    def test_round_two_rejects_resampling_without_real_cause(self):
        queue = self._queue(solo_graph())
        rounds = NodeRounds(
            self.store, run_id="run", budget=budget(), queue=queue,
        )
        first = rounds.submit(**round_args(
            "solo", 1,
            output_refs=("output:1",),
            validator_refs=("validator:fail:1",),
            state_ref="state:1",
        ))
        with self.assertRaisesRegex(RoundCauseRejected, "explicit change_kind"):
            rounds.submit(**round_args(
                "solo", 2,
                candidate="cand-extra-sample",
                output_refs=("output:1",),
                validator_refs=("validator:fail:1",),
                state_ref="state:1",
            ))
        with self.assertRaisesRegex(RoundCauseRejected, "previous-round validator"):
            rounds.submit(**round_args(
                "solo", 2,
                candidate="cand-fabricated-feedback",
                feedback_ref="feedback:not-real",
                change_kind="feedback",
                change_ref="feedback:not-real",
                output_refs=("output:2",),
                validator_refs=("validator:2",),
                state_ref="state:2",
            ))
        with self.assertRaisesRegex(RoundCauseRejected, "not a change cause"):
            rounds.submit(**round_args(
                "solo", 2,
                candidate="cand-as-cause",
                change_kind="gap",
                change_ref="cand-as-cause",
                output_refs=("output:2",),
                validator_refs=("validator:2",),
                state_ref="state:2",
            ))
        self.assertEqual(len(rounds.rounds("task", "solo")), 1)
        self.assertEqual(rounds.budget("task")["used_invocations"], 1)
        self.assertEqual(rounds.get(first["work_item_id"]), first)
        rejected = [
            event for event in rounds.events("task", "solo")
            if event["event"] == "ROUND_CAUSE_REJECTED"
        ]
        self.assertEqual(len(rejected), 3)

        second = rounds.submit(**round_args(
            "solo", 2,
            candidate="cand-real-feedback",
            input_refs=("input:goal", "validator:fail:1"),
            output_refs=("output:2",),
            validator_refs=("validator:pass:2",),
            feedback_ref="validator:fail:1",
            change_kind="feedback",
            change_ref="validator:fail:1",
            state_ref="state:2",
        ))
        self.assertEqual(second["round"], 2)
        self.assertEqual(len(rounds.rounds("task", "solo")), 2)
        self.assertEqual(rounds.get(first["work_item_id"]), first)

    def test_gap_decomposition_change_and_independent_failure_are_explicit(self):
        queue = self._queue(solo_graph())
        rounds = NodeRounds(
            self.store, run_id="run",
            budget=budget(max_no_progress_rounds=5), queue=queue,
        )
        rounds.submit(**round_args(
            "solo", 1,
            output_refs=("output:1",),
            validator_refs=("validator:1",),
            state_ref="state:1",
        ))
        gap = rounds.submit(**round_args(
            "solo", 2,
            input_refs=("input:goal", "output:1", "gap:missing-port"),
            output_refs=("output:2",),
            validator_refs=("validator:2",),
            change_kind="gap",
            change_ref="gap:missing-port",
            state_ref="state:2",
        ))
        self.assertEqual(gap["change_kind"], "gap")
        with self.assertRaisesRegex(RoundCauseRejected, "newer graph revision"):
            rounds.submit(**round_args(
                "solo", 3,
                output_refs=("output:3",),
                validator_refs=("validator:3",),
                change_kind="decomposition_change",
                change_ref="graph:task:2",
                state_ref="state:3",
            ))
        queue.revise_graph(
            "task", solo_graph(contract="Contract for solo v2"),
            expected_revision=1,
        )
        revised = rounds.submit(**round_args(
            "solo", 3,
            input_refs=("input:goal", "output:2", "graph:task:2"),
            output_refs=("output:3",),
            validator_refs=("validator:3",),
            change_kind="decomposition_change",
            change_ref="graph:task:2",
            state_ref="state:3",
        ))
        self.assertEqual(revised["round"], 3)
        self.assertEqual(revised["graph_revision"], 2)
        self.assertEqual(revised["node_version"], 2)
        failure = rounds.submit(**round_args(
            "solo", 4,
            input_refs=("input:goal", "output:3", "validator:3"),
            output_refs=("output:4",),
            validator_refs=("validator:4",),
            change_kind="independent_failure",
            change_ref="validator:3",
            state_ref="state:4",
        ))
        self.assertEqual(failure["change_kind"], "independent_failure")
        self.assertEqual(
            [item["change_kind"] for item in rounds.rounds("task", "solo")],
            [None, "gap", "decomposition_change", "independent_failure"],
        )
        self.assertEqual(rounds.budget("task")["used_invocations"], 4)

    def test_root_budget_and_child_inheritance_prevent_split_bypass(self):
        queue = self._queue(split_graph())
        rounds = NodeRounds(
            self.store, run_id="run",
            budget=budget(
                max_invocations=3, max_tokens=1000,
                max_node_rounds=5, max_no_progress_rounds=3,
            ),
            queue=queue,
        )
        rounds.submit(**round_args(
            "root", 1,
            output_refs=("output:root:1",),
            validator_refs=("validator:root:1",),
            tokens_used=100,
        ))
        rounds.sync_budget("task")
        left_budget = rounds.budget("task", "left")
        right_budget = rounds.budget("task", "right")
        self.assertEqual(left_budget["inherited_invocations"], 2)
        self.assertEqual(left_budget["inherited_tokens"], 900)
        self.assertEqual(right_budget["inherited_invocations"], 2)
        self.assertEqual(rounds.budget("task")["used_invocations"], 1)

        rounds.submit(**round_args(
            "left", 1,
            output_refs=("output:left:1",),
            validator_refs=("validator:left:1",),
            tokens_used=50,
        ))
        self.assertEqual(rounds.budget("task")["used_invocations"], 2)
        self.assertEqual(
            rounds.budget("task", "right")["remaining_invocations"], 1,
        )
        self.assertEqual(
            rounds.budget("task", "right")["inherited_invocations"], 2,
        )

        right_args = round_args(
            "right", 1,
            output_refs=("output:right:1",),
            validator_refs=("validator:right:1",),
            tokens_used=50,
        )
        right_first = rounds.submit(**right_args)
        self.assertEqual(rounds.budget("task")["used_invocations"], 3)
        self.assertEqual(
            rounds.budget("task", "left")["remaining_invocations"], 0,
        )
        with self.assertRaisesRegex(RoundBudgetExceeded, "root_invocation_budget") as caught:
            rounds.submit(**round_args(
                "left", 2,
                input_refs=("input:goal", "output:left:1", "validator:left:1"),
                output_refs=("output:left:2",),
                validator_refs=("validator:left:2",),
                feedback_ref="validator:left:1",
                change_kind="feedback",
                change_ref="validator:left:1",
                state_ref="state:left:2",
                tokens_used=0,
            ))
        self.assertIsNotNone(caught.exception.event_id)
        self.assertEqual(caught.exception.detail["reason"], "root_invocation_budget")
        self.assertEqual(len(rounds.rounds("task")), 3)
        self.assertEqual(rounds.budget("task")["used_invocations"], 3)
        self.assertEqual(rounds.budget("task")["status"], "STOPPED_BUDGET")
        self.assertEqual(
            rounds.node_state("task", "left")["status"], "STOPPED_BUDGET",
        )
        events = rounds.events("task")
        self.assertTrue(any(
            event["event"] == "BUDGET_REJECTED"
            and event["detail"]["reason"] == "root_invocation_budget"
            for event in events
        ))
        self.assertEqual(rounds.submit(**right_args), right_first)
        self.assertEqual(len(rounds.rounds("task")), 3)
        self.assertEqual(rounds.budget("task")["used_invocations"], 3)

    def test_root_token_limit_and_node_round_limit_reject_with_events(self):
        queue = self._queue(solo_graph())
        token_rounds = NodeRounds(
            self.store, run_id="run",
            budget=budget(
                max_invocations=10, max_tokens=100,
                max_node_rounds=5, max_no_progress_rounds=3,
            ),
            queue=queue,
        )
        token_rounds.submit(**round_args(
            "solo", 1, output_refs=("output:1",),
            validator_refs=("validator:1",), tokens_used=60,
        ))
        with self.assertRaisesRegex(RoundBudgetExceeded, "root_token_budget"):
            token_rounds.submit(**round_args(
                "solo", 2,
                output_refs=("output:2",), validator_refs=("validator:2",),
                feedback_ref="validator:1", change_kind="feedback",
                change_ref="validator:1", state_ref="state:2",
                tokens_used=41,
            ))
        self.assertEqual(token_rounds.budget("task")["used_tokens"], 60)
        self.assertEqual(token_rounds.budget("task")["status"], "STOPPED_BUDGET")
        self.assertEqual(len(token_rounds.rounds("task", "solo")), 1)
        self.assertTrue(any(
            event["event"] == "BUDGET_REJECTED"
            and event["detail"]["reason"] == "root_token_budget"
            for event in token_rounds.events("task")
        ))

        queue.create_graph("rounds", solo_graph())
        cap_rounds = NodeRounds(
            self.store, run_id="run",
            budget=budget(
                max_invocations=10, max_tokens=10_000,
                max_node_rounds=2, max_no_progress_rounds=3,
            ),
            queue=queue,
        )
        cap_rounds.submit(**round_args(
            "solo", 1, task_id="rounds", invocation="inv-rounds-1",
            output_refs=("output:1",), validator_refs=("validator:1",),
            state_ref="state:1", tokens_used=10,
        ))
        cap_rounds.submit(**round_args(
            "solo", 2, task_id="rounds", invocation="inv-rounds-2",
            output_refs=("output:2",), validator_refs=("validator:2",),
            feedback_ref="validator:1", change_kind="feedback",
            change_ref="validator:1", state_ref="state:2", tokens_used=10,
        ))
        with self.assertRaisesRegex(RoundBudgetExceeded, "node_round_budget"):
            cap_rounds.submit(**round_args(
                "solo", 3, task_id="rounds", invocation="inv-rounds-3",
                output_refs=("output:3",), validator_refs=("validator:3",),
                feedback_ref="validator:2", change_kind="feedback",
                change_ref="validator:2", state_ref="state:3", tokens_used=10,
            ))
        self.assertEqual(len(cap_rounds.rounds("rounds", "solo")), 2)
        self.assertEqual(
            cap_rounds.node_state("rounds", "solo")["status"],
            "STOPPED_BUDGET",
        )
        self.assertTrue(any(
            event["event"] == "BUDGET_REJECTED"
            and event["detail"]["reason"] == "node_round_budget"
            for event in cap_rounds.events("rounds")
        ))

    def test_no_progress_limit_stops_node_and_blocks_more_rounds(self):
        queue = self._queue(solo_graph())
        rounds = NodeRounds(
            self.store, run_id="run",
            budget=budget(max_node_rounds=6, max_no_progress_rounds=2),
            queue=queue,
        )
        rounds.submit(**round_args(
            "solo", 1, output_refs=("output:1",),
            validator_refs=("validator:1",), state_ref="state:1",
        ))
        second = rounds.submit(**round_args(
            "solo", 2,
            output_refs=("output:1",), validator_refs=("validator:1",),
            feedback_ref="validator:1", change_kind="feedback",
            change_ref="validator:1", state_ref="state:1",
        ))
        self.assertTrue(second["no_progress"])
        self.assertEqual(
            rounds.node_state("task", "solo")["no_progress_count"], 1,
        )
        self.assertEqual(rounds.node_state("task", "solo")["status"], "ACTIVE")
        third = rounds.submit(**round_args(
            "solo", 3,
            output_refs=("output:1",), validator_refs=("validator:1",),
            feedback_ref="validator:1", change_kind="feedback",
            change_ref="validator:1", state_ref="state:1",
        ))
        self.assertTrue(third["no_progress"])
        self.assertEqual(
            rounds.node_state("task", "solo")["status"],
            "STOPPED_NO_PROGRESS",
        )
        self.assertTrue(any(
            event["event"] == "STOPPED_NO_PROGRESS"
            and event["detail"]["no_progress_count"] == 2
            for event in rounds.events("task")
        ))
        with self.assertRaisesRegex(RoundStopped, "STOPPED_NO_PROGRESS"):
            rounds.submit(**round_args(
                "solo", 4,
                output_refs=("output:4",), validator_refs=("validator:4",),
                feedback_ref="validator:1", change_kind="feedback",
                change_ref="validator:1", state_ref="state:4",
            ))
        self.assertEqual(len(rounds.rounds("task", "solo")), 3)

        queue.create_graph("reset", solo_graph())
        rounds.submit(**round_args(
            "solo", 1, task_id="reset", invocation="inv-reset-1",
            output_refs=("output:1",), validator_refs=("validator:1",),
            state_ref="state:1",
        ))
        rounds.submit(**round_args(
            "solo", 2, task_id="reset", invocation="inv-reset-2",
            output_refs=("output:1",), validator_refs=("validator:1",),
            feedback_ref="validator:1", change_kind="feedback",
            change_ref="validator:1", state_ref="state:1",
        ))
        progressed = rounds.submit(**round_args(
            "solo", 3, task_id="reset", invocation="inv-reset-3",
            output_refs=("output:3",), validator_refs=("validator:3",),
            feedback_ref="validator:1", change_kind="feedback",
            change_ref="validator:1", state_ref="state:3",
        ))
        self.assertFalse(progressed["no_progress"])
        self.assertEqual(
            rounds.node_state("reset", "solo")["no_progress_count"], 0,
        )
        self.assertEqual(rounds.node_state("reset", "solo")["status"], "ACTIVE")

    def test_sqlite_reopen_restores_history_budget_and_idempotent_replay(self):
        role_queue = RoleQueue(self.store, run_id="run", max_claims=1)
        for key in ("source", "license", "contamination"):
            self.store.append("raw", key, {"training_eligible": False})
        self.store.append("raw", "review", {
            "source_ref": "source", "decision": "ACCEPTED", "scope": "role_task",
            "license_ref": "license", "contamination_ref": "contamination",
            "training_eligible": False,
        })
        role_before = role_queue.enqueue(
            work_item_id="job", task_id="task", role="L1", node_id="job",
            invocation_id="legacy-invoke", candidate_id="legacy-candidate",
            revision="legacy",
            source_evidence={"source_ref": "source", "review_ref": "review",
                             "authority": "reviewed"},
        )
        queue = NodeQueue(self.store, run_id="run", max_claims=5)
        queue.create_graph("task", solo_graph())
        claim = queue.claim(worker="w1", task_id="task", node_id="solo")
        existing_tables = (
            "role_work", "node_graph_revisions", "node_graph_evidence",
            "node_queue_nodes", "node_queue_work", "node_queue_events",
        )
        with closing(self.store.connect()) as db:
            schemas_before = {
                name: db.execute(
                    "SELECT sql FROM sqlite_master WHERE name=?", (name,),
                ).fetchone()
                for name in existing_tables
            }
            rows_before = {
                name: db.execute(
                    f"SELECT * FROM {name} ORDER BY 1",
                ).fetchall()
                for name in existing_tables
            }

        rounds = NodeRounds(
            self.store, run_id="run",
            budget=budget(
                max_invocations=5, max_tokens=1000,
                max_node_rounds=4, max_no_progress_rounds=2,
            ),
            queue=queue,
        )
        first_args = round_args(
            "solo", 1, output_refs=("output:1",),
            validator_refs=("validator:1",), state_ref="state:1", tokens_used=30,
        )
        first = rounds.submit(**first_args)
        second_args = round_args(
            "solo", 2,
            input_refs=("input:goal", "validator:1"),
            output_refs=("output:2",), validator_refs=("validator:2",),
            feedback_ref="validator:1", change_kind="feedback",
            change_ref="validator:1", state_ref="state:2", tokens_used=40,
        )
        second = rounds.submit(**second_args)
        history = rounds.rounds("task", "solo")
        self.assertEqual(history, [first, second])
        with closing(self.store.connect()) as db:
            round_tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name LIKE 'node_round_%'",
                )
            }
        self.assertTrue({
            "node_round_task_budgets", "node_round_nodes",
            "node_round_items", "node_round_events",
        }.issubset(round_tables))

        reopened_store = Store(self.directory)
        reopened_queue = NodeQueue(reopened_store, run_id="run")
        reopened = NodeRounds(
            reopened_store, run_id="run",
            budget=budget(
                max_invocations=99, max_tokens=999_999,
                max_node_rounds=9, max_no_progress_rounds=9,
            ),
            queue=reopened_queue,
        )
        self.assertEqual(reopened.rounds("task", "solo"), history)
        reopened_budget = reopened.budget("task")
        self.assertEqual(reopened_budget["max_invocations"], 5)
        self.assertEqual(reopened_budget["max_tokens"], 1000)
        self.assertEqual(reopened_budget["used_invocations"], 2)
        self.assertEqual(reopened_budget["used_tokens"], 70)
        self.assertEqual(
            reopened.node_state("task", "solo")["max_rounds"], 4,
        )
        self.assertEqual(
            reopened.node_state("task", "solo")["round_count"], 2,
        )
        self.assertEqual(reopened.submit(**second_args), second)
        self.assertEqual(reopened.submit(**first_args), first)
        self.assertEqual(len(reopened.rounds("task", "solo")), 2)
        self.assertEqual(reopened.budget("task")["used_invocations"], 2)
        self.assertEqual(reopened.budget("task")["used_tokens"], 70)
        conflict_args = dict(second_args)
        conflict_args["candidate_id"] = "candidate-conflict"
        conflict_args["output_refs"] = ("output:conflict",)
        with self.assertRaisesRegex(RoundInvocationConflict, "different payload"):
            reopened.submit(**conflict_args)
        self.assertEqual(len(reopened.rounds("task", "solo")), 2)
        self.assertEqual(reopened.get_by_invocation("inv-solo-2"), second)
        self.assertTrue(any(
            event["event"] == "INVOCATION_CONFLICT"
            for event in reopened.events("task", "solo")
        ))

        with closing(self.store.connect()) as db:
            schemas_after = {
                name: db.execute(
                    "SELECT sql FROM sqlite_master WHERE name=?", (name,),
                ).fetchone()
                for name in existing_tables
            }
            rows_after = {
                name: db.execute(
                    f"SELECT * FROM {name} ORDER BY 1",
                ).fetchall()
                for name in existing_tables
            }
        self.assertEqual(schemas_after, schemas_before)
        self.assertEqual(rows_after, rows_before)
        self.assertEqual(role_queue.get("job"), role_before)
        self.assertEqual(queue.get(claim["work_item_id"])["status"], "CLAIMED")
