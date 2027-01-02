"""P1-01 offline Store evidence, denominators, diagnostics and Session tests.

Every fixture is local and temporary.  No teacher call, credential, network,
formal export or BIR/BCS/Primitive/Validator change is involved.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import threading
import unittest

from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.failure_attribution import (
    DENOMINATORS,
    FAILURE_EVENT_VERSION,
    FAILURE_PAIR_VERSION,
    FailureAudit,
    attribute_failure,
    build_failure_event,
    build_failure_pair,
    validate_failure_event,
    validate_failure_pair,
)
from data_factory.node_graph import Atomicity, Node, NodeGraph, Scope
from data_factory.trace_ledger import (
    EVIDENCE_VERSION,
    SESSION_TURN_VERSION,
    SESSION_VERSION,
    EvidenceLedger,
    SessionRegistry,
    advance_session,
    session_absence,
    validate_evidence,
    validate_repository_snapshot,
    validate_semantic_cache_event,
    validate_session,
    validate_session_turn,
)

ATOMIC = Atomicity(True, True, True, True, "Bounded contract and independent check")


def graph():
    root = Node(
        "root", "Contract for root", Scope(("source",), ("target",)),
        ("independent",), ATOMIC,
    )
    return NodeGraph("task-1", (root,))


class P101Base(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store_path = self.root / "store"
        self.store = Store(self.store_path)
        self.evidence = EvidenceLedger(self.store)
        self.audit = FailureAudit(self.store)
        self.sessions = SessionRegistry(self.store)
        self.store.register_authority("auth:audit", ["isolated_audit"])
        self.store.register_authority("auth:runtime", ["runtime_use"])
        self.store.register_authority("auth:review", ["review_only"])
        self.art = self.store.artifact
        self.source_ref = self.art({"kind": "source", "snapshot": "v1"})
        self.source_snapshot = self.art({"kind": "source_snapshot", "v": 1})
        self.permission = self.art({
            "kind": "permission", "status": "active",
            "scopes": ["isolated_audit", "runtime_use", "review_only"],
        })
        self.as_of = self.art({"kind": "as_of", "v": 1})
        self.inheritance = self.art({"kind": "source_inheritance", "v": 1})
        self.input_ref = self.art({"kind": "input", "v": 1})
        self.decision = self.art({"kind": "admission_decision", "accepted": True})
        self.producer = {
            "kind": "runtime", "id": "runtime:main", "version": "1",
            "authority_ref": "authority:runtime:1",
        }
        self.source = {
            "source_refs": [self.source_ref],
            "source_snapshot_refs": [self.source_snapshot],
            "permission_ref": self.permission,
            "as_of_ref": self.as_of,
            "inheritance_ref": self.inheritance,
            "input_refs": [self.input_ref],
        }
        self.lineage = {
            "status": "verified", "usage_class": "internal", "reason_codes": [],
        }
        self.admission = {
            "scope": "isolated_audit", "status": "isolated",
            "reason_codes": ["isolated_audit_only"],
        }

    def binding(self, task_id="task-1", run_id="run-1"):
        return {
            "source_store_id": self.store.store_id,
            "run_id": run_id,
            "task_id": task_id,
        }

    def check(self, value, label):
        return self.art({"kind": "independent_check", "label": label, "value": value})

    def envelope(self, *, kind="state_event", payload=None, business_key=None,
                 **overrides):
        binding = {
            "identity_status": "assigned",
            "source_store_id": self.store.store_id,
            "run_id": "run-1", "task_id": "task-1",
            "node_id": "node-1", "graph_revision": 1, "node_version": 1,
            "invocation_id": "invocation:1", "round": 1, "attempt": 1,
            "session_id": "session:x", "session_turn_id": "turn:x",
            "repository_snapshot_ref": self.source_snapshot,
        }
        payload = payload or {"event_seq": 1, "state": "accepted"}
        values = {
            "kind": kind,
            "binding": binding,
            "producer": self.producer,
            "source": self.source,
            "lineage": self.lineage,
            "payload": payload,
            "admission": self.admission,
        }
        values.update(overrides)
        return self.evidence.build_envelope(**values)

    def record_task(self, task_id="task-1", run_id="run-1"):
        request = self.art({"requirements": [f"requirement:{task_id}"], "task_id": task_id})
        return self.evidence.record_task_accepted(
            task_binding=self.binding(task_id, run_id), request_ref=request,
            producer=self.producer, source=self.source, lineage=self.lineage,
            admission=self.admission,
        )

    def record_work(self, work_item_id="work-1", task_id="task-1", run_id="run-1"):
        return self.evidence.record_work_item_planned(
            task_binding=self.binding(task_id, run_id), work_item_id=work_item_id,
            node_id="node-1", graph_revision=1, node_version=1,
            producer=self.producer, source=self.source, lineage=self.lineage,
            admission=self.admission,
        )

    def execution(self, *, task_id="task-1", run_id="run-1", status="PASS",
                  independent=True, **changes):
        value = {
            "kind": "independent_execution",
            "task_id": task_id, "run_id": run_id,
            "family_ref": "family:1",
            "node_or_duty_ref": "node-1/duty:1",
            "component_id": "component:1",
            "visibility_ref": "visibility:1",
            "checker_ref": "checker:independent:1",
            "budget_permission_ref": "budget:1",
            "node_version": 1, "graph_revision": 1,
            "status": status, "executed": True, "independent": independent,
            "occurred_at": "2027-01-02T00:00:00.000Z",
        }
        value.update(changes)
        return self.art(value)

    def event_context(self, *, task_id="task-1", run_id="run-1", denominator="invocation",
                      **changes):
        context = {
            "denominator": denominator,
            "task_id": task_id, "run_id": run_id,
            "family_ref": "family:1",
            "node_or_duty_ref": "node-1/duty:1",
            "component_id": "component:1",
            "visibility_ref": "visibility:1",
            "checker_ref": "checker:independent:1",
            "budget_permission_ref": "budget:1",
            "node_version": 1, "graph_revision": 1,
            "independent": True,
        }
        context.update(changes)
        return context

    def record_event(self, subject_ref, event_seq, status, *, task_id="task-1",
                     run_id="run-1", denominator="invocation", execution_ref=None,
                     predecessor_ref=None, stage="execution", category="check",
                     reason_code="fixture", context=None, **changes):
        event = build_failure_event(
            subject_ref=subject_ref, event_seq=event_seq, stage=stage,
            status=status, category=category, reason_code=reason_code,
            predecessor_ref=predecessor_ref, execution_ref=execution_ref,
        )
        ctx = self.event_context(
            task_id=task_id, run_id=run_id, denominator=denominator,
        )
        if context:
            ctx.update(context)
        ctx.update(changes)
        return self.audit.record_failure_event(event, context=ctx)

    def pair_fixtures(self, *, task_id="task-1", run_id="run-1", prefix="inv"):
        pass_exec = self.execution(task_id=task_id, run_id=run_id, status="PASS")
        fail_exec = self.execution(task_id=task_id, run_id=run_id, status="FAIL")
        pass_event = self.record_event(
            f"{prefix}:pass", 1, "PASS", task_id=task_id, run_id=run_id,
            execution_ref=pass_exec,
        )
        fail_event = self.record_event(
            f"{prefix}:fail", 1, "FAIL", task_id=task_id, run_id=run_id,
            execution_ref=fail_exec,
        )
        basis = self.art({
            "schema_version": "minari.comparison-basis/1",
            "task_id": task_id,
            "family_ref": "family:1",
            "node_or_duty_ref": "node-1/duty:1",
            "component_id": "component:1",
            "visibility_ref": "visibility:1",
            "checker_ref": "checker:independent:1",
            "budget_permission_ref": "budget:1",
        })
        review = self.art({
            "schema_version": "minari.review/1", "independent": True,
            "decision": "ACCEPTED", "reviewer_ref": "reviewer:1",
        })
        return pass_event, fail_event, basis, review

    def pair(self, pass_event, fail_event, basis, review, **changes):
        values = {
            "pass_ref": pass_event["artifact_ref"],
            "fail_ref": fail_event["artifact_ref"],
            "task_id": "task-1",
            "node_or_duty_ref": "node-1/duty:1",
            "component_id": "component:1",
            "comparison_basis_ref": basis,
            "temporal_relation": "same_run_later_fail",
            "review_ref": review,
        }
        values.update(changes)
        return self.audit.record_failure_pair(**values)

    def session_fixtures(self, repository_id="repo:1", authority_ref="auth:repo:1"):
        self.sessions.register_repository(repository_id, authority_ref=authority_ref)
        snapshot = {
            "repository_id": repository_id,
            "revision_id": "rev-0",
            "tree_digest": digest(f"tree:{repository_id}:0"),
            "parents": [],
            "authority_ref": authority_ref,
        }
        reg = self.sessions.register_snapshot(snapshot)
        ws = self.sessions.register_workspace_authorization(
            repository_id, f"workspace:{repository_id}", authority_ref,
            scopes=("session",),
        )
        session = self.sessions.create_session(
            repository_id, f"workspace:{repository_id}", reg["snapshot_ref"],
        )
        return session, reg["snapshot_ref"], ws

    def snapshot_next(self, repository_id, previous_ref, authority_ref="auth:repo:1",
                      *, overlay_ref=None, revision="rev-1", parents=None):
        snapshot = {
            "repository_id": repository_id,
            "revision_id": revision,
            "tree_digest": digest(f"tree:{repository_id}:{revision}"),
            "parents": [previous_ref] if parents is None else parents,
            "authority_ref": authority_ref,
        }
        if overlay_ref is not None:
            snapshot["worktree_overlay_ref"] = overlay_ref
        return self.sessions.register_snapshot(snapshot)["snapshot_ref"]


class EvidenceStoreTests(P101Base):
    def test_evidence_restart_idempotency_and_half_write_visibility(self):
        receipt = self.record_task()
        original = self.evidence.read_evidence(receipt["artifact_ref"])
        self.assertEqual(original["schema_version"], EVIDENCE_VERSION)
        self.assertIs(original["training_eligible"], False)
        self.assertIs(original["production_enabled"], False)
        self.assertIs(original["formal_export"], False)
        self.assertEqual(self.evidence.receipt(receipt["artifact_ref"]), receipt)
        # Same payload/retry returns the identical receipt and does not append.
        request = self.art({"requirements": ["requirement:task-1"], "task_id": "task-1"})
        again = self.evidence.record_task_accepted(
            task_binding=self.binding(), request_ref=request,
            producer=self.producer, source=self.source, lineage=self.lineage,
            admission=self.admission,
        )
        self.assertEqual(again, receipt)

        # An artifact written without its state-index transaction is an orphan:
        # restart can read the file but must not expose it as committed evidence.
        orphan_envelope = self.envelope(business_key="orphan")
        orphan_ref = self.store.artifact(orphan_envelope)
        with self.assertRaises(ValueError):
            self.evidence.read_evidence(orphan_ref)
        # A future/unknown causal reference leaves no committed readback either.
        future = self.envelope(
            payload={"event_seq": 2, "state": "after"},
            causal_refs=[digest({"not": "committed"})],
        )
        future_ref = digest(future)
        with self.assertRaises(ValueError):
            self.evidence.record_evidence(future, business_key="future")
        with self.assertRaises(ValueError):
            self.evidence.read_evidence(future_ref)

        # A state-index insert failure rolls back the evidence index atomically.
        rollback_env = self.envelope(
            payload={"event_seq": 4, "state": "rollback"},
            business_key="rollback-only",
        )
        rollback_ref = digest(rollback_env)
        with self.assertRaises(ValueError):
            self.evidence.record_evidence(
                rollback_env,
                state={"denominator": "not-a-denominator", "subject_ref": "x",
                       "status": "X"},
            )
        with self.assertRaises(ValueError):
            self.evidence.read_evidence(rollback_ref)

        reopened = Store(self.store_path)
        ledger = EvidenceLedger(reopened)
        self.assertEqual(ledger.read_evidence(receipt["artifact_ref"]), original)
        self.assertEqual(ledger.receipt(receipt["artifact_ref"]), receipt)
        with self.assertRaises(ValueError):
            ledger.read_evidence(orphan_ref)
        with self.assertRaises(ValueError):
            ledger.read_evidence(future_ref)
        with self.assertRaises(ValueError):
            ledger.read_evidence(rollback_ref)

        # Scope readback is not transferable between audit/runtime/formal modes.
        scoped = self.envelope(
            payload={"event_seq": 5, "state": "scoped"},
            binding={**self.envelope()["binding"],
                     "session_absence_reason": "isolated_scope_fixture"},
        )
        scoped.pop("session_id", None)
        scoped.pop("session_turn_id", None)
        scoped.pop("repository_snapshot_ref", None)
        scoped["binding"].pop("session_id", None)
        scoped["binding"].pop("session_turn_id", None)
        scoped["binding"].pop("repository_snapshot_ref", None)
        scoped_receipt = self.evidence.record_evidence(scoped, business_key="scoped")
        self.assertEqual(
            self.evidence.read_for_scope(
                scoped_receipt["artifact_ref"], scope="isolated_audit",
                authority_ref="auth:audit",
            ),
            scoped,
        )
        with self.assertRaises(ValueError):
            self.evidence.read_for_scope(
                scoped_receipt["artifact_ref"], scope="isolated_audit",
                authority_ref=None,
            )
        with self.assertRaises(ValueError):
            self.evidence.read_for_scope(
                scoped_receipt["artifact_ref"], scope="runtime_use",
                authority_ref="auth:runtime",
            )
        with self.assertRaises(ValueError):
            self.evidence.read_for_scope(
                scoped_receipt["artifact_ref"], scope="formal_training",
                authority_ref="auth:audit",
            )

    def test_causal_future_self_cycle_and_deleted_original_rejected(self):
        first = self.envelope(payload={"event_seq": 1, "state": "first"})
        first_receipt = self.evidence.record_evidence(first, business_key="first")
        second = self.envelope(
            payload={"event_seq": 2, "state": "second"},
            causal_refs=[first_receipt["artifact_ref"]],
        )
        second_receipt = self.evidence.record_evidence(second, business_key="second")
        self.assertEqual(
            self.evidence.read_evidence(second_receipt["artifact_ref"])["causal_refs"],
            [first_receipt["artifact_ref"]],
        )
        # Future/uncommitted causal references reject and do not become readable.
        uncommitted_artifact = self.store.artifact({"kind": "not_indexed"})
        future = self.envelope(
            payload={"event_seq": 3, "state": "future"},
            causal_refs=[uncommitted_artifact],
        )
        with self.assertRaises(ValueError):
            self.evidence.record_evidence(future, business_key="future-cycle")
        # Tamper the same-Store refs relation into a cycle; readback must reject.
        with self.store.transaction() as db:
            db.execute(
                "INSERT INTO evidence_refs VALUES(?,?,?,?)",
                (first_receipt["artifact_ref"], "causal", second_receipt["artifact_ref"], 99),
            )
        with self.assertRaises(ValueError):
            self.evidence.read_evidence(first_receipt["artifact_ref"])

        # Deleting an original used by an otherwise committed envelope rejects.
        disposable = self.art({"kind": "disposable_original", "v": 1})
        with_original = self.envelope(
            payload={"event_seq": 9, "state": "needs_original"},
            evidence_refs=[disposable],
        )
        receipt = self.evidence.record_evidence(with_original, business_key="needs-original")
        (self.store.root / "artifacts" / (disposable + ".json")).unlink()
        with self.assertRaises(ValueError):
            self.evidence.read_evidence(receipt["artifact_ref"])

    def test_producer_store_version_permission_tampering_rejected(self):
        receipt = self.record_task()
        ref = receipt["artifact_ref"]
        with self.assertRaises(ValueError):
            self.evidence.read_evidence(ref, expected_version="minari.evidence/2")
        # Same business key with a swapped producer identity cannot overwrite.
        base = self.evidence.read_evidence(ref)
        swapped = json.loads(canonical(base))
        swapped["producer"] = {**swapped["producer"], "version": "2"}
        with self.assertRaises(ValueError):
            self.evidence.record_evidence(swapped, business_key=receipt["business_key"])
        with self.assertRaises(ValueError):
            self.evidence.register_producer(
                kind="runtime", id="runtime:main", version="2",
                authority_ref="authority:runtime:1",
            )
        # Source Store substitution is rejected both on publish and readback.
        other_path = self.root / "other-store"
        other = Store(other_path)
        other_store_id = other.store_id
        bad_store = self.envelope()
        bad_store["binding"]["source_store_id"] = other_store_id
        other_ledger = EvidenceLedger(other)
        with self.assertRaises(ValueError):
            self.evidence.record_evidence(bad_store, business_key="bad-store")
        with self.assertRaises(ValueError):
            other_ledger.read_evidence(ref)
        # Forged/revoked permission denies new publication and current readback.
        permission_ref = self.art({
            "kind": "permission", "status": "active", "scopes": ["isolated_audit"],
            "authorized": True,
        })
        self.store.register_authority(permission_ref, ["isolated_audit"])
        source = {**self.source, "permission_ref": permission_ref}
        allowed = self.evidence.build_envelope(
            kind="state_event", payload={"event_seq": 2, "state": "allowed"},
            binding=self.envelope()["binding"], producer=self.producer,
            source=source, lineage=self.lineage, admission=self.admission,
        )
        allowed_receipt = self.evidence.record_evidence(allowed, business_key="allowed")
        self.store.revoke_authority(permission_ref)
        with self.assertRaises(ValueError):
            self.evidence.read_evidence(allowed_receipt["artifact_ref"])
        denied = self.art({
            "kind": "permission", "status": "active", "authorized": False,
            "scopes": ["isolated_audit"],
        })
        denied_source = {**self.source, "permission_ref": denied}
        denied_env = self.evidence.build_envelope(
            kind="state_event", payload={"event_seq": 3, "state": "denied"},
            binding=self.envelope()["binding"], producer=self.producer,
            source=denied_source, lineage=self.lineage, admission=self.admission,
        )
        with self.assertRaises(ValueError):
            self.evidence.record_evidence(denied_env, business_key="denied")

    def test_boundary_scan_separates_true_new_missing_legacy_and_isolation(self):
        self.store.append("raw", "legacy-1", {
            "version": "trace-ledger-0.1", "kind": "old-internal",
            "training_eligible": False,
        })
        self.store.append("raw", "new-missing", {
            "schema_version": "minari.evidence/1", "kind": "state_event",
        })
        self.store.append("raw", "isolated-true", {
            "schema_version": "minari.evidence/1", "kind": "state_event",
            "admission": {"scope": "isolated_audit"},
            "training_eligible": True, "production_enabled": False,
            "formal_export": False,
        })
        diagnostic = self.audit.record_diagnostic(
            run_id="run-1", task_id="task-1", stage="dispatch",
            category="PROTOCOL_SCHEMA", reason_code="schema failure",
            error={"reason": "mask me sk-abcdefghijklmnopqrstuvwxyz"},
        )
        self.assertIs(diagnostic["training_eligible"], False)
        scan = self.evidence.boundary_scan()
        self.assertFalse(scan["ok"])
        self.assertEqual(scan["true_counts"].get("training_eligible"), 1)
        self.assertEqual(scan["new_missing_counts"].get("training_eligible"), 1)
        self.assertEqual(scan["new_missing_counts"].get("production_enabled"), 1)
        self.assertEqual(scan["new_missing_counts"].get("formal_export"), 1)
        self.assertGreaterEqual(scan["legacy_missing_counts"].get("production_enabled", 0), 1)
        self.assertGreaterEqual(scan["legacy_missing_counts"].get("formal_export", 0), 1)
        self.assertTrue(scan["isolation_negatives"])
        self.assertGreaterEqual(scan["isolated_records_count"], 1)
        legacy_entry = next(item for item in scan["legacy_missing"] if item["id"] == "legacy-1")
        self.assertTrue(legacy_entry["historical_version_assumption"])
        self.assertFalse(legacy_entry["backfilled"])
        self.assertFalse(legacy_entry["export_allowed"])
        # Historical raw is audited, never silently backfilled.
        raw = self.store.get("raw", "legacy-1")
        self.assertNotIn("production_enabled", raw)
        self.assertNotIn("formal_export", raw)

        # Revalidation persists a new three-false envelope while keeping raw.
        clean_path = self.root / "clean-store"
        clean = Store(clean_path)
        clean.append("raw", "legacy-clean", {"version": "trace-ledger-0.1", "x": 1})
        clean_ledger = EvidenceLedger(clean)
        binding = {
            "identity_status": "assigned",
            "source_store_id": clean.store_id, "run_id": "run-clean",
            "task_id": "task-clean", "node_id": "root",
            "graph_revision": 1, "node_version": 1,
            "session_absence_reason": "historical_no_session_evidence",
        }
        clean_source_ref = clean.artifact({"kind": "source", "snapshot": "v1"})
        clean_snapshot = clean.artifact({"kind": "source_snapshot", "v": 1})
        clean_permission = clean.artifact({
            "kind": "permission", "status": "active",
            "scopes": ["isolated_audit"],
        })
        clean_as_of = clean.artifact({"kind": "as_of", "v": 1})
        clean_inheritance = clean.artifact({"kind": "source_inheritance", "v": 1})
        clean_input = clean.artifact({"kind": "input", "v": 1})
        source_clean = {
            "source_refs": [clean_source_ref],
            "source_snapshot_refs": [clean_snapshot],
            "permission_ref": clean_permission,
            "as_of_ref": clean_as_of,
            "inheritance_ref": clean_inheritance,
            "input_refs": [clean_input],
        }
        revalidated = clean_ledger.revalidate_legacy_raw(
            "legacy-clean", binding=binding, producer=self.producer,
            source=source_clean, lineage=self.lineage, admission=self.admission,
            business_key="revalidate:legacy-clean",
        )
        self.assertIs(revalidated["training_eligible"], False)
        self.assertIs(revalidated["production_enabled"], False)
        self.assertIs(revalidated["formal_export"], False)
        clean_scan = clean_ledger.boundary_scan()
        self.assertTrue(clean_scan["ok"])
        self.assertIn("legacy-clean", [item["id"] for item in clean_scan["legacy_missing"]])
        self.assertEqual(clean.get("raw", "legacy-clean"), {"version": "trace-ledger-0.1", "x": 1})

    def test_b5_measurement_only_attaches_receipt_and_missing_reason(self):
        receipt = self.art({
            "schema_version": "minari.measurement/1",
            "kind": "measurement",
            "dimension": "difficulty",
            "status": "MEASURED",
            "value": 0.5,
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        })
        measured = self.envelope(
            kind="measurement",
            payload={"metric": "difficulty"},
            measurement={
                "status": "MEASURED", "measurement_refs": [receipt],
            },
        )
        recorded = self.evidence.record_evidence(measured, business_key="measured")
        self.assertEqual(
            self.evidence.read_evidence(recorded["artifact_ref"])["measurement"]["measurement_refs"],
            [receipt],
        )
        fake_receipt = self.art({"kind": "not_a_measurement_receipt", "value": 1})
        fake = self.envelope(
            kind="measurement", payload={"metric": "difficulty"},
            measurement={"status": "MEASURED", "measurement_refs": [fake_receipt]},
        )
        with self.assertRaises(ValueError):
            self.evidence.record_evidence(fake, business_key="fake-measurement")
        missing = self.envelope(
            kind="measurement", payload={"metric": "training_value"},
            measurement={"status": "UNKNOWN", "measurement_refs": []},
        )
        self.assertIn("empty_measurement_requires_missing_reason",
                      validate_evidence(missing))

    def test_external_candidate_identity_has_no_fabricated_node_or_session(self):
        binding = {
            "identity_status": "external_candidate",
            "missing_identity_reasons": ["external_source_only"],
            "session_absence_reason": "external_candidate_non_native",
        }
        external = self.evidence.build_envelope(
            kind="state_event",
            payload={"event_seq": 1, "state": "external_candidate"},
            binding=binding, producer=self.producer, source=self.source,
            lineage=self.lineage, admission=self.admission,
        )
        receipt = self.evidence.record_evidence(external, business_key="external")
        readback = self.evidence.read_evidence(receipt["artifact_ref"])
        self.assertEqual(readback["binding"]["identity_status"], "external_candidate")
        self.assertNotIn("node_id", readback["binding"])
        self.assertNotIn("invocation_id", readback["binding"])
        fabricated = {**binding, "node_id": "node-1"}
        env = self.evidence.build_envelope(
            kind="state_event", payload={"event_seq": 2, "state": "bad"},
            binding=fabricated, producer=self.producer, source=self.source,
            lineage=self.lineage, admission=self.admission,
        )
        self.assertIn("unproduced_identity_forbidden:node_id",
                      validate_evidence(env))

    def test_new_envelope_boundary_flags_missing_or_true_rejected(self):
        missing = self.envelope()
        missing.pop("formal_export")
        self.assertIn("missing_field:formal_export", validate_evidence(missing))
        with self.assertRaises(ValueError):
            self.evidence.record_evidence(missing, business_key="missing-flag")
        for flag in ("training_eligible", "production_enabled", "formal_export"):
            true_env = self.envelope()
            true_env[flag] = True
            self.assertIn(f"boundary_violation:{flag}", validate_evidence(true_env))
            with self.assertRaises(ValueError):
                self.evidence.record_evidence(true_env, business_key="true-" + flag)
        # formal_training cannot be admitted in this period.
        formal = self.envelope(admission={
            "scope": "formal_training", "status": "accepted",
            "reason_codes": ["bad"], "decision_ref": self.decision,
        })
        self.assertIn("formal_training_not_admitted", validate_evidence(formal))


class FailureDenominatorTests(P101Base):
    def test_four_denominators_reconcile_all_states_and_retry_is_stable(self):
        self.record_task("task-accepted-only", "run-1")
        self.record_task("task-started", "run-1")
        self.record_work("work-started", "task-started", "run-1")
        self.record_work("work-never-started", "task-started", "run-1")

        # invocation: started/returned, then every execution status family
        i1 = "invocation:1"
        e1 = self.record_event(i1, 1, "STARTED", task_id="task-started",
                               work_item_id="work-started")
        e2 = self.record_event(i1, 2, "RETURNED", task_id="task-started",
                               predecessor_ref=e1["artifact_ref"],
                               work_item_id="work-started")
        e3 = self.record_event(i1, 3, "PASS", task_id="task-started",
                               predecessor_ref=e2["artifact_ref"],
                               execution_ref=self.execution(task_id="task-started"),
                               work_item_id="work-started")
        # Retry of the exact same event must return the original receipt.
        e3_retry = self.record_event(i1, 3, "PASS", task_id="task-started",
                                     predecessor_ref=e2["artifact_ref"],
                                     execution_ref=self.execution(task_id="task-started"),
                                     work_item_id="work-started")
        self.assertEqual(e3_retry, e3)

        for idx, status in enumerate(("FAIL", "UNKNOWN", "NOT_RUN", "STOPPED", "INTERRUPTED"), start=2):
            subject = f"invocation:{idx}"
            start = self.record_event(subject, 1, "STARTED", task_id="task-started",
                                      work_item_id="work-started")
            returned = self.record_event(subject, 2, "RETURNED", task_id="task-started",
                                         predecessor_ref=start["artifact_ref"],
                                         work_item_id="work-started")
            execution_ref = (self.execution(task_id="task-started", status="FAIL")
                             if status == "FAIL" else None)
            self.record_event(subject, 3, status, task_id="task-started",
                              predecessor_ref=returned["artifact_ref"],
                              execution_ref=execution_ref, work_item_id="work-started")
        # started but not returned/settled -> computed unsettled
        i9 = "invocation:9"
        self.record_event(i9, 1, "STARTED", task_id="task-started",
                          work_item_id="work-started")
        # round denominator, separate from invocation
        r1 = "round:1"
        rs = self.record_event(r1, 1, "STARTED", task_id="task-started",
                               denominator="round", round=1)
        self.record_event(r1, 2, "PASS", task_id="task-started", denominator="round",
                          round=1, predecessor_ref=rs["artifact_ref"],
                          execution_ref=self.execution(task_id="task-started"))

        report = self.audit.reconcile_denominators("run-1")
        self.assertEqual(set(report["denominators"]), set(DENOMINATORS))
        self.assertEqual(report["tasks"]["accepted"], 2)
        self.assertEqual(report["tasks"]["accepted_not_started"], ["task-accepted-only"])
        self.assertEqual(report["work_items"]["planned"], 2)
        self.assertEqual(report["work_items"]["planned_not_started"], ["work-never-started"])
        inv = report["invocations"]
        self.assertEqual(inv["total_subjects"], 7)
        self.assertEqual(inv["execution"], {"PASS": 1, "FAIL": 1, "UNKNOWN": 1, "NOT_RUN": 1})
        self.assertIn("invocation:9", inv["unsettled_subjects"])
        self.assertIn(i1, inv["started_returned_subjects"])
        self.assertEqual(inv["stopped_subjects"], ["invocation:5"])
        self.assertEqual(inv["interrupted_subjects"], ["invocation:6"])
        # executed status families are preserved verbatim in origin events
        statuses = {}
        for subject in inv["subjects"]:
            statuses[subject["subject_ref"]] = subject["statuses"]
        self.assertIn("STOPPED", statuses["invocation:5"])
        self.assertIn("INTERRUPTED", statuses["invocation:6"])
        self.assertIn("UNKNOWN", statuses["invocation:3"])
        self.assertIn("NOT_RUN", statuses["invocation:4"])
        self.assertEqual(inv["status_counts"]["PASS"], 1)
        self.assertEqual(inv["status_counts"]["FAIL"], 1)
        self.assertTrue(inv["no_invocation_for_unstarted"])
        self.assertEqual(report["rounds"]["total_subjects"], 1)
        self.assertEqual(report["rounds"]["total_events"], 2)
        # every original is readable
        for ref in report["invocations"]["origin_refs"]:
            self.audit.read_failure_event(ref)
        for ref in report["tasks"]["origin_refs"]:
            self.evidence.read_evidence(ref)
        # Restart replay returns the same reconciled counts and receipts.
        reopened = Store(self.store_path)
        report2 = FailureAudit(reopened).reconcile_denominators("run-1")
        self.assertEqual(report2["invocations"]["execution"], report["invocations"]["execution"])
        self.assertEqual(report2["invocations"]["total_events"], report["invocations"]["total_events"])
        self.assertEqual(report2["invocations"]["receipt_refs"], report["invocations"]["receipt_refs"])
        self.assertEqual(report2["tasks"]["accepted_not_started"],
                         report["tasks"]["accepted_not_started"])

    def test_failure_event_predecessor_order_and_status_validation(self):
        first = self.record_event("invocation:p", 1, "STARTED")
        third = self.record_event("invocation:p", 3, "RETURNED",
                                  predecessor_ref=first["artifact_ref"])
        late = build_failure_event(
            subject_ref="invocation:p", event_seq=2, stage="execution",
            status="FAIL", category="check", reason_code="late",
            predecessor_ref=third["artifact_ref"],
            execution_ref=self.execution(status="FAIL"),
        )
        with self.assertRaises(ValueError) as ctx:
            self.audit.record_failure_event(late, context=self.event_context())
        self.assertIn("predecessor", str(ctx.exception))
        self.assertEqual(validate_failure_event(build_failure_event(
            subject_ref="invocation:p", event_seq=4, stage="execution",
            status="BAD", category="check", reason_code="x")),
            ["invalid_failure_status"])
        self.assertEqual(self.audit.read_failure_event(first["artifact_ref"])["status"], "STARTED")

    def test_controlled_pair_timing_causality_and_audit_scope(self):
        pass_event, fail_event, basis, review = self.pair_fixtures()
        receipt = self.pair(pass_event, fail_event, basis, review)
        self.assertEqual(receipt["scope"], "isolated_audit")
        self.assertIs(receipt["training_eligible"], False)
        again = self.pair(pass_event, fail_event, basis, review)
        self.assertEqual(again, receipt)
        pair = self.audit.read_failure_pair(receipt["pair_ref"], authority_ref="auth:audit")
        self.assertEqual(pair["scope"], "isolated_audit")
        self.assertIs(pair["dispatch_allowed"], False)
        self.assertIs(pair["training_eligible"], False)
        self.assertIs(pair["production_enabled"], False)
        self.assertIs(pair["formal_export"], False)
        self.assertEqual(pair["temporal"]["relation"], "same_run_later_fail")
        self.assertLess(pair["temporal"]["pass_committed_seq"],
                        pair["temporal"]["fail_committed_seq"])
        self.assertEqual(pair["temporal"]["pass_committed_at"],
                         self.audit.event_metadata(pass_event["artifact_ref"])["committed_at"])
        self.assertEqual(pair["temporal"]["fail_committed_at"],
                         self.audit.event_metadata(fail_event["artifact_ref"])["committed_at"])
        self.assertEqual(pair["source_events"]["pass"]["status"], "PASS")
        self.assertEqual(pair["source_events"]["fail"]["status"], "FAIL")
        with self.assertRaises(ValueError):
            self.audit.read_failure_pair(receipt["pair_ref"], authority_ref=None)
        with self.assertRaises(ValueError):
            self.audit.read_failure_pair(receipt["pair_ref"], authority_ref="auth:runtime")
        with self.assertRaises(ValueError):
            self.audit.read_failure_pair(receipt["pair_ref"], authority_ref="auth:audit",
                                         required_scope="runtime_use")
        with self.assertRaises(ValueError):
            self.audit.read_failure_pair(receipt["pair_ref"], authority_ref="auth:audit",
                                         required_scope="formal_training")

    def test_v01_unknown_not_run_stopped_interrupted_never_form_failure_pair(self):
        pass_event, fail_event, basis, review = self.pair_fixtures(prefix="v01")
        baseline_pairs = self.store.connect().execute("SELECT count(*) FROM failure_pairs").fetchone()[0]
        for index, status in enumerate(("UNKNOWN", "NOT_RUN", "STOPPED", "INTERRUPTED"), start=1):
            candidate = self.record_event(
                f"v01:bad:{index}", 1, status, task_id="task-1",
                execution_ref=(self.execution(status="UNKNOWN") if status == "UNKNOWN" else None),
            )
            with self.assertRaises(ValueError):
                self.pair(pass_event, candidate, basis, review,
                          temporal_relation="same_run_later_fail")
            # Original status is preserved; nothing is rewritten to FAIL.
            self.assertEqual(
                self.audit.read_failure_event(candidate["artifact_ref"])["status"], status)
        with self.assertRaises(ValueError):
            self.pair(fail_event, pass_event, basis, review,
                      temporal_relation="same_run_later_pass")
        after = self.store.connect().execute("SELECT count(*) FROM failure_pairs").fetchone()[0]
        self.assertEqual(after, baseline_pairs)

    def test_v02_ai_review_and_protocol_errors_stay_diagnostic_or_runtime(self):
        graph_value = graph()
        evidence_ref = self.check({"ok": True}, "trusted")
        ai = attribute_failure(
            self.store.read, graph=graph_value, source_kind="ai_review",
            failure_class="behavior", responsible_node_id="root",
            evidence_refs=[evidence_ref], advisory_only=True,
        )
        self.assertEqual(ai["status"], "DIAGNOSTIC")
        self.assertIsNone(ai["role"])
        self.assertIs(ai["dispatch_allowed"], False)
        protocol = attribute_failure(
            self.store.read, graph=graph_value, source_kind="l1_validation",
            failure_class="PROTOCOL_SCHEMA", responsible_node_id="root",
            evidence_refs=[evidence_ref],
        )
        self.assertEqual(protocol["role"], "Runtime")
        self.assertEqual(protocol["status"], "DIAGNOSTIC")
        self.assertIs(protocol["dispatch_allowed"], False)
        root = attribute_failure(
            self.store.read, graph=graph_value, source_kind="global_verification",
            failure_class="requirement", responsible_node_id="root",
            evidence_refs=[evidence_ref],
        )
        self.assertEqual(root["scope"], "root")
        self.assertIsNone(root["role"])
        self.assertIs(root["dispatch_allowed"], False)
        legitimate = attribute_failure(
            self.store.read, graph=graph_value, source_kind="local_check",
            failure_class="behavior", responsible_node_id="root",
            evidence_refs=[evidence_ref],
        )
        self.assertEqual(legitimate["role"], "L2")
        self.assertIs(legitimate["dispatch_allowed"], True)

        diagnostic = self.audit.record_diagnostic(
            run_id="run-1", task_id="task-1", node_id="node-1",
            work_item_id="work-1", invocation_id="invocation:1",
            stage="dispatch", category="PROTOCOL_SCHEMA",
            reason_code="invalid structured response",
            error={"reason": "authorization: secret-token-123", "error_type": "SchemaError"},
            details={"api_key": "should-not-persist", "safe": "kept"},
        )
        read = self.audit.read_diagnostic(diagnostic["diagnostic_ref"], authority_ref="auth:audit")
        self.assertEqual(read["role"], "Runtime")
        self.assertEqual(read["stage"], "dispatch")
        self.assertEqual(read["invocation_id"], "invocation:1")
        self.assertIs(read["dispatch_allowed"], False)
        serialized = canonical(read)
        self.assertNotIn("secret-token-123", serialized)
        self.assertNotIn("should-not-persist", serialized)
        with self.assertRaises(ValueError):
            self.audit.read_diagnostic(diagnostic["diagnostic_ref"], authority_ref="auth:runtime")
        # A diagnostic cannot be used to smuggle L1/L2 dispatch attribution.
        l1_attr = self.art({"role": "L1", "status": "ATTRIBUTED"})
        with self.assertRaises(ValueError):
            self.audit.record_diagnostic(
                run_id="run-1", task_id="task-1", stage="dispatch",
                category="PROTOCOL_SCHEMA", reason_code="bad",
                attribution_ref=l1_attr,
            )

    def test_v03_v05_pair_comparison_and_version_change_proof(self):
        pass_event, fail_event, basis, review = self.pair_fixtures(prefix="cmp")
        # cross family / visible condition / checker / component all reject
        for field, bad_value in (("family_ref", "family:2"),
                                 ("visibility_ref", "visibility:2"),
                                 ("checker_ref", "checker:2"),
                                 ("component_id", "component:2")):
            bad_exec = self.execution(status="FAIL", **{field: bad_value})
            bad_fail = self.record_event(
                f"cmp:bad:{field}", 1, "FAIL", execution_ref=bad_exec,
            )
            with self.assertRaises(ValueError):
                self.pair(pass_event, bad_fail, basis, review)
        # Version change without proof rejects; with a readable proof accepts.
        changed_exec = self.execution(status="FAIL", node_version=2)
        changed_fail = self.record_event("cmp:changed", 1, "FAIL",
                                         execution_ref=changed_exec)
        with self.assertRaises(ValueError) as ctx:
            self.pair(pass_event, changed_fail, basis, review)
        self.assertIn("version_change_proof", str(ctx.exception))
        proof = self.art({
            "schema_version": "minari.version-change-proof/1",
            "from_node_version": 1, "to_node_version": 2,
            "from_graph_revision": 1, "to_graph_revision": 1,
            "approved": True,
        })
        basis_with_proof = self.art({
            "schema_version": "minari.comparison-basis/1",
            "task_id": "task-1", "family_ref": "family:1",
            "node_or_duty_ref": "node-1/duty:1", "component_id": "component:1",
            "visibility_ref": "visibility:1", "checker_ref": "checker:independent:1",
            "budget_permission_ref": "budget:1",
            "version_change_proof_ref": proof,
        })
        accepted = self.pair(pass_event, changed_fail, basis_with_proof, review)
        self.assertEqual(accepted["scope"], "isolated_audit")
        # Training/qualification escalation rejects closed contract validation.
        for bad in ({"training_eligible": True}, {"production_enabled": True}):
            pair_value = build_failure_pair(
                pass_ref=pass_event["artifact_ref"], fail_ref=fail_event["artifact_ref"],
                task_id="task-1", node_or_duty_ref="node-1/duty:1",
                component_id="component:1", comparison_basis_ref=basis,
                temporal_relation="same_run_later_fail", review_ref=review,
            )
            pair_value.update(bad)
            self.assertTrue(validate_failure_pair(pair_value))
            with self.assertRaises(ValueError):
                self.audit.record_failure_pair(pair_value)

    def test_pair_requires_independence_equal_budget_and_independent_review(self):
        pass_event, fail_event, basis, review = self.pair_fixtures(prefix="ind")
        # Execution artifact disclaiming independence rejects even if context lies.
        non_independent = self.execution(status="FAIL", independent=False)
        bad_fail = self.audit.record_failure_event(
            build_failure_event(
                subject_ref="ind:non-independent", event_seq=1, stage="execution",
                status="FAIL", category="check", reason_code="bad",
                execution_ref=non_independent,
            ),
            context=self.event_context(independent=True),
        )
        with self.assertRaises(ValueError):
            self.pair(pass_event, bad_fail, basis, review)
        # Event lacking checker metadata cannot pair.
        no_checker_exec = self.execution(status="FAIL", checker_ref=None)
        no_checker = self.audit.record_failure_event(
            build_failure_event(
                subject_ref="ind:no-checker", event_seq=1, stage="execution",
                status="FAIL", category="check", reason_code="bad",
                execution_ref=no_checker_exec,
            ),
            context=self.event_context(checker_ref=None, independent=False),
        )
        with self.assertRaises(ValueError):
            self.pair(pass_event, no_checker, basis, review)
        # Budget/permission mismatch rejects.
        other_budget_exec = self.execution(status="FAIL",
                                           budget_permission_ref="budget:2")
        other_budget = self.record_event("ind:budget", 1, "FAIL",
                                         execution_ref=other_budget_exec,
                                         budget_permission_ref="budget:2")
        with self.assertRaises(ValueError):
            self.pair(pass_event, other_budget, basis, review)
        # Rejected review or review equal to execution evidence rejects.
        rejected_review = self.art({"decision": "REJECTED", "independent": True})
        with self.assertRaises(ValueError):
            self.pair(pass_event, fail_event, basis, rejected_review)
        exec_ref = self.audit.read_failure_event(pass_event["artifact_ref"])["execution_ref"]
        with self.assertRaises(ValueError):
            self.pair(pass_event, fail_event, basis, exec_ref)


class SessionIdentityTests(P101Base):
    def test_session_repository_snapshot_first_turn_and_restart(self):
        session, snapshot_ref, workspace = self.session_fixtures()
        self.assertEqual(set(session), {
            "schema_version", "session_id", "repository_id",
            "workspace_binding_ref", "initial_snapshot_ref", "created_event_ref",
        })
        self.assertEqual(session["schema_version"], SESSION_VERSION)
        self.assertTrue(session["session_id"].startswith("session:"))
        self.assertNotIn("repo:1", session["session_id"])
        self.assertEqual(validate_session(session), [])
        created = self.store.read(session["created_event_ref"])
        self.assertEqual(created["event"], "SESSION_CREATED")
        self.assertIs(created["training_eligible"], False)
        self.assertIs(created["production_enabled"], False)
        self.assertIs(created["formal_export"], False)
        self.assertEqual(self.sessions.read_session(session["session_id"]), session)
        # A second Session on the same repository receives a distinct opaque ID.
        second = self.sessions.create_session(
            "repo:1", "workspace:repo:1", snapshot_ref,
        )
        self.assertNotEqual(second["session_id"], session["session_id"])

        request = self.art({
            "requirements": ["first real requirement"],
            "task_binding": self.binding("task-first", "run-1"),
        })
        turn = advance_session(
            session["session_id"], session["created_event_ref"], request, snapshot_ref,
            store=self.store, task_binding=self.binding("task-first", "run-1"),
        )
        self.assertEqual(turn["schema_version"], SESSION_TURN_VERSION)
        self.assertEqual(turn["turn_seq"], 1)
        self.assertNotIn("previous_turn_ref", turn)
        self.assertEqual(turn["task_binding"], self.binding("task-first", "run-1"))
        self.assertEqual(self.sessions.read_turn(turn["turn_id"]), turn)
        state = self.sessions.session_state(session["session_id"])
        self.assertEqual(state["head_ref"], turn["accepted_event_ref"])
        self.assertEqual(len(state["turns"]), 1)
        self.assertEqual(state["turns"][0], turn)

        # Same head + same payload reads the original turn; no new turn/head.
        replay = self.sessions.advance_session(
            session["session_id"], session["created_event_ref"], request, snapshot_ref,
            task_binding=self.binding("task-first", "run-1"),
        )
        self.assertEqual(replay, turn)
        self.assertEqual(self.sessions.head_ref(session["session_id"]),
                         turn["accepted_event_ref"])
        self.assertEqual(len(self.sessions.session_state(session["session_id"])["turns"]), 1)

        reopened_path = self.store_path
        reopened = SessionRegistry(Store(reopened_path))
        self.assertEqual(reopened.read_session(session["session_id"]), session)
        self.assertEqual(reopened.read_turn(turn["turn_id"]), turn)
        self.assertEqual(reopened.session_state(session["session_id"])["head_ref"],
                         turn["accepted_event_ref"])

    def test_competing_head_and_cross_repo_overlay_reject_without_changing_head(self):
        session, snapshot_ref, workspace = self.session_fixtures()
        req1 = self.art({"requirements": ["first"]})
        first = self.sessions.advance_session(
            session["session_id"], session["created_event_ref"], req1, snapshot_ref,
            task_binding=self.binding("task-1"),
        )
        req_compete = self.art({"requirements": ["competing"]})
        with self.assertRaises(ValueError):
            self.sessions.advance_session(
                session["session_id"], session["created_event_ref"], req_compete, snapshot_ref,
                task_binding=self.binding("task-compete"),
            )
        self.assertEqual(self.sessions.head_ref(session["session_id"]),
                         first["accepted_event_ref"])
        self.assertEqual(len(self.sessions.session_state(session["session_id"])["turns"]), 1)

        # Cross-repository snapshot cannot chain into this Session.
        self.sessions.register_repository("repo:2", authority_ref="auth:repo:2")
        other_snapshot = self.sessions.register_snapshot({
            "repository_id": "repo:2", "revision_id": "rev-0",
            "tree_digest": digest("tree:repo:2"), "parents": [],
            "authority_ref": "auth:repo:2",
        })["snapshot_ref"]
        req_cross = self.art({"requirements": ["cross repo"]})
        with self.assertRaises(ValueError):
            self.sessions.advance_session(
                session["session_id"], first["accepted_event_ref"], req_cross,
                other_snapshot, task_binding=self.binding("task-cross"),
            )
        self.assertEqual(self.sessions.head_ref(session["session_id"]),
                         first["accepted_event_ref"])

        # Wrong overlay base repository and unlinked overlay/parents reject.
        wrong_overlay = self.art({
            "repository_id": "repo:2", "base_snapshot_ref": other_snapshot,
            "overlay_digest": digest("overlay-wrong"),
        })
        with self.assertRaises(ValueError):
            self.sessions.register_snapshot({
                "repository_id": "repo:1", "revision_id": "rev-bad-overlay",
                "tree_digest": digest("tree-bad"), "parents": [snapshot_ref],
                "authority_ref": "auth:repo:1",
                "worktree_overlay_ref": wrong_overlay,
            })
        good_overlay = self.art({
            "repository_id": "repo:1", "base_snapshot_ref": snapshot_ref,
            "overlay_digest": digest("overlay-ok"),
        })
        with self.assertRaises(ValueError):
            # base snapshot is not in parents -> broken overlay chain
            self.sessions.register_snapshot({
                "repository_id": "repo:1", "revision_id": "rev-unlinked-overlay",
                "tree_digest": digest("tree-bad2"), "parents": [],
                "authority_ref": "auth:repo:1",
                "worktree_overlay_ref": good_overlay,
            })
        self.assertEqual(self.sessions.head_ref(session["session_id"]),
                         first["accepted_event_ref"])
        self.assertEqual(len(self.sessions.session_state(session["session_id"])["turns"]), 1)

    def test_legitimate_successor_inheritance_settlement_and_replay(self):
        session, snapshot1, workspace = self.session_fixtures()
        req1 = self.art({"requirements": ["turn one"]})
        turn1 = self.sessions.advance_session(
            session["session_id"], session["created_event_ref"], req1, snapshot1,
            task_binding=self.binding("task-1"),
        )
        snapshot2 = self.snapshot_next("repo:1", snapshot1)
        inheritance2 = self.art({
            "schema_version": "minari.contract-inheritance/1",
            "previous_turn_ref": turn1["turn_id"],
            "previous_contract_state_ref": req1,
            "repository_snapshot_ref": snapshot2,
            "retained_refs": [], "expired_refs": [], "changed_refs": [],
            "dependency_diff_ref": req1,
            "authority_ref": "auth:repo:1",
            "validation_refs": [], "reason_codes": ["new_requirement_diff"],
        })
        req2 = self.art({"requirements": ["turn two"]})
        turn2 = self.sessions.advance_session(
            session["session_id"], turn1["accepted_event_ref"], req2, snapshot2,
            task_binding=self.binding("task-2"),
            inheritance_ref=inheritance2,
        )
        self.assertEqual(turn2["turn_seq"], 2)
        self.assertEqual(turn2["previous_turn_ref"], turn1["turn_id"])
        self.assertEqual(turn2["expected_head_ref"], turn1["accepted_event_ref"])
        self.assertEqual(turn2["inheritance_ref"], inheritance2)

        # Subsequent requirement requires verified inheritance, not template glue.
        snapshot3 = self.snapshot_next("repo:1", snapshot2, revision="rev-2")
        req3 = self.art({"requirements": ["turn three"]})
        with self.assertRaises(ValueError):
            self.sessions.advance_session(
                session["session_id"], turn2["accepted_event_ref"], req3, snapshot3,
                task_binding=self.binding("task-3"),
            )
        bad_link = self.art({
            "schema_version": "minari.contract-inheritance/1",
            "previous_turn_ref": turn1["turn_id"],  # wrong predecessor
            "previous_contract_state_ref": req2,
            "repository_snapshot_ref": snapshot3,
            "retained_refs": [], "expired_refs": [], "changed_refs": [],
            "dependency_diff_ref": req2, "authority_ref": "auth:repo:1",
            "validation_refs": [], "reason_codes": ["bad_link"],
        })
        with self.assertRaises(ValueError):
            self.sessions.advance_session(
                session["session_id"], turn2["accepted_event_ref"], req3, snapshot3,
                task_binding=self.binding("task-3"), inheritance_ref=bad_link,
            )

        # Settlement binds the previous contract state for the next inheritance.
        contract_state = self.art({"contract_state": "turn2-closed"})
        settlement = self.art({"settlement": "turn2-done"})
        self.sessions.settle_turn(
            turn2["turn_id"], repository_output_snapshot_ref=snapshot2,
            contract_state_ref=contract_state, business_snapshot_ref=req2,
            settlement_ref=settlement,
        )
        bad_contract = self.art({
            "schema_version": "minari.contract-inheritance/1",
            "previous_turn_ref": turn2["turn_id"],
            "previous_contract_state_ref": req2,  # not settled contract state
            "repository_snapshot_ref": snapshot3,
            "retained_refs": [], "expired_refs": [], "changed_refs": [],
            "dependency_diff_ref": req2, "authority_ref": "auth:repo:1",
            "validation_refs": [], "reason_codes": ["wrong_contract_state"],
        })
        with self.assertRaises(ValueError):
            self.sessions.advance_session(
                session["session_id"], turn2["accepted_event_ref"], req3, snapshot3,
                task_binding=self.binding("task-3"), inheritance_ref=bad_contract,
            )
        good_contract = self.art({
            "schema_version": "minari.contract-inheritance/1",
            "previous_turn_ref": turn2["turn_id"],
            "previous_contract_state_ref": contract_state,
            "repository_snapshot_ref": snapshot3,
            "retained_refs": [], "expired_refs": [], "changed_refs": [],
            "dependency_diff_ref": req2, "authority_ref": "auth:repo:1",
            "validation_refs": [settlement], "reason_codes": ["valid_inheritance"],
        })
        turn3 = self.sessions.advance_session(
            session["session_id"], turn2["accepted_event_ref"], req3, snapshot3,
            task_binding=self.binding("task-3"), inheritance_ref=good_contract,
        )
        self.assertEqual(turn3["turn_seq"], 3)
        state = self.sessions.session_state(session["session_id"])
        self.assertEqual([turn["turn_id"] for turn in state["turns"]],
                         [turn1["turn_id"], turn2["turn_id"], turn3["turn_id"]])
        # Reopen and replay history in original order.
        reopened = SessionRegistry(Store(self.store_path))
        replay = reopened.replay_session(session["session_id"])
        self.assertEqual([turn["turn_seq"] for turn in replay["turns"]], [1, 2, 3])
        self.assertEqual(replay["head_ref"], turn3["accepted_event_ref"])

    def test_concurrent_same_head_only_one_commit_survives(self):
        session, snapshot_ref, workspace = self.session_fixtures()
        req_a = self.art({"requirements": ["concurrent A"]})
        req_b = self.art({"requirements": ["concurrent B"]})
        reg_a = SessionRegistry(Store(self.store_path))
        reg_b = SessionRegistry(Store(self.store_path))
        barrier = threading.Barrier(2)

        def advance(registry, request, task_id):
            barrier.wait(timeout=5)
            return registry.advance_session(
                session["session_id"], session["created_event_ref"], request, snapshot_ref,
                task_binding=self.binding(task_id),
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(advance, reg_a, req_a, "task-a"),
                pool.submit(advance, reg_b, req_b, "task-b"),
            ]
            outcomes = []
            for future in futures:
                try:
                    outcomes.append(("ok", future.result(timeout=10)))
                except Exception as error:
                    outcomes.append(("error", str(error)))
        successes = [item for item in outcomes if item[0] == "ok"]
        errors = [item for item in outcomes if item[0] == "error"]
        self.assertEqual(len(successes), 1, outcomes)
        self.assertEqual(len(errors), 1, outcomes)
        winner = successes[0][1]
        state = SessionRegistry(Store(self.store_path)).session_state(session["session_id"])
        self.assertEqual(len(state["turns"]), 1)
        self.assertEqual(state["turns"][0]["turn_id"], winner["turn_id"])
        self.assertEqual(state["head_ref"], winner["accepted_event_ref"])

    def test_semantic_cache_event_validator_rejects_stale_or_model_smuggling(self):
        base = {
            "schema_version": "minari.semantic-cache-event/1",
            "session_id": "session:x", "turn_id": "turn:x",
            "task_binding": self.binding(),
            "node_binding": {"node_id": "node-1", "node_version": 1},
            "kind": "HIT", "key_basis_ref": "basis:1", "event_seq": 1,
            "validation_refs": ["validation:1"], "authority_ref": "auth:1",
            "reason_codes": [], "entry_ref": "entry:1",
        }
        context = {
            "session_id": "session:x", "turn_id": "turn:x",
            "current_authority_ref": "auth:1", "previous_seq": 0,
            "snapshot_matches": True, "bcs_version_matches": True,
        }
        self.assertEqual(validate_semantic_cache_event(base, context), [])
        stale = validate_semantic_cache_event(
            base, {**context, "snapshot_matches": False})
        self.assertIn("cache_hit_stale_snapshot", stale)
        revoked = validate_semantic_cache_event(
            base, {**context, "revoked_authority_refs": ["auth:1"]})
        self.assertIn("cache_authority_revoked", revoked)
        smuggling = {**base, "kind": "MODEL_ACTION"}
        self.assertIn("invalid_cache_kind", validate_semantic_cache_event(smuggling))
        no_validation = {**base, "validation_refs": []}
        self.assertIn("cache_hit_requires_validation",
                      validate_semantic_cache_event(no_validation))

    def test_identity_boundary_fabricated_ids_and_absence_reason(self):
        with self.assertRaises(ValueError):
            self.sessions.read_session("session:" + digest(["directory-name", "task-1"]))
        with self.assertRaises(ValueError):
            self.sessions.advance_session(
                "session:" + digest(["guessed"]), "head:fake",
                self.art({"requirements": ["fake"]}), self.source_snapshot,
                task_binding=self.binding(),
            )
        external = SessionRegistry(self.store, issuer="external")
        self.sessions.register_repository("repo:id", authority_ref="auth:repo:id")
        snap = self.sessions.register_snapshot({
            "repository_id": "repo:id", "revision_id": "rev-0",
            "tree_digest": digest("tree:id"), "parents": [],
            "authority_ref": "auth:repo:id",
        })["snapshot_ref"]
        self.sessions.register_workspace_authorization(
            "repo:id", "ws:id", "auth:repo:id",
        )
        with self.assertRaises(ValueError):
            external.create_session("repo:id", "ws:id", snap)

        # Partial Session identity is forbidden; absence requires an explicit reason.
        binding = {
            "identity_status": "assigned",
            "source_store_id": self.store.store_id, "run_id": "run-1",
            "task_id": "task-1", "node_id": "node-1",
            "graph_revision": 1, "node_version": 1,
        }
        partial = {**binding, "session_id": "session:x"}
        env = self.evidence.build_envelope(
            kind="state_event", payload={"event_seq": 1, "state": "x"},
            binding=partial, producer=self.producer, source=self.source,
            lineage=self.lineage, admission=self.admission,
        )
        self.assertIn("partial_session_identity_forbidden", validate_evidence(env))
        absent = {**binding, "session_absence_reason": "historical_no_session_evidence"}
        env_absent = self.evidence.build_envelope(
            kind="state_event", payload={"event_seq": 2, "state": "legacy"},
            binding=absent, producer=self.producer, source=self.source,
            lineage=self.lineage, admission=self.admission,
        )
        self.assertEqual(validate_evidence(env_absent), [])
        receipt = self.evidence.record_evidence(env_absent, business_key="legacy-evidence")
        self.assertEqual(self.evidence.read_evidence(receipt["artifact_ref"])["binding"],
                         absent)
        no_reason = dict(binding)
        env_no_reason = self.evidence.build_envelope(
            kind="state_event", payload={"event_seq": 3, "state": "legacy"},
            binding=no_reason, producer=self.producer, source=self.source,
            lineage=self.lineage, admission=self.admission,
        )
        self.assertIn("session_absence_reason_required", validate_evidence(env_no_reason))
        absence = session_absence("historical_no_session_evidence", historical_ref=receipt["artifact_ref"])
        self.assertEqual(absence["status"], "ABSENT")
        self.assertIs(absence["training_eligible"], False)


if __name__ == "__main__":
    unittest.main()
