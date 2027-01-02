"""P1-03 per-target L1 eligibility policy, vectors and consumer contract probes."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from data_factory import l1_target_policy as policy
from data_factory import node_export
from data_factory.common.schema import canonical, digest
from data_factory.lineage_registry import LineageRegistry

ROOT = Path(__file__).resolve().parents[1]
VECTORS = ROOT / "docs" / "research" / "P1_03_L1_TARGET_ELIGIBILITY_VECTORS_20270102.json"
P1_00_VECTORS = ROOT / "docs" / "research" / "P1_00_CONTRACT_VECTORS_20270102.json"


class L1TargetEligibilityP103Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vector_doc = json.loads(VECTORS.read_text(encoding="utf-8"))
        cls.vectors = cls.vector_doc["vectors"]
        cls.by_id = {item["id"]: item for item in cls.vectors}

    def _vector(self, vector_id):
        return deepcopy(self.by_id[vector_id])

    def _context(self, vector_id):
        return self._vector(vector_id)["evidence_context"]

    def _legal_requirement_context(self):
        return self._context("P1-03.U03.requirement_recognition.legal_control")

    def _legal_formalization_context(self):
        return self._context("P1-03.U03.formalization.valid_output")

    def _legal_contract_context(self):
        return self._context("P1-03.U03.contract_construction.valid_alignment")

    def _replay_vector(self, vector):
        expected = vector["expected"]
        if vector["kind"] == "evaluation":
            try:
                receipt = policy.evaluate_l1_eligibility(
                    vector["subject_ref"], vector["target_id"],
                    vector["evidence_context"], vector["policy_version"],
                )
            except policy.L1EligibilityError as error:
                self.assertIn(expected.get("error", ""), error.reason_code, vector["id"])
                return
            if expected.get("error"):
                self.fail((vector["id"], "expected rejection", expected))
            self.assertEqual(receipt["decision"], expected["decision"], vector["id"])
            self.assertEqual(receipt["review_only"], expected["review_only"], vector["id"])
            self.assertFalse(receipt["training_eligible"], vector["id"])
            if "reason_codes" in expected:
                self.assertEqual(receipt["reason_codes"], expected["reason_codes"], vector["id"])
            for reason in expected.get("reason_codes_include", []):
                self.assertIn(reason, receipt["reason_codes"], vector["id"])
            self.assertEqual(
                policy.validate_eligibility_receipt(
                    receipt, vector["evidence_context"], recompute=True),
                [], vector["id"])
            self.assertTrue(policy.eligibility_ref(receipt).startswith("eligibility:"))
            return

        fresh = policy.evaluate_l1_eligibility(
            vector["subject_ref"], vector["target_id"],
            vector["evidence_context"], vector["policy_version"],
        ) if not expected.get("error") else None
        claimed_receipt = None
        if fresh is not None and vector.get("claimed_receipt_enabled", True):
            claimed_receipt = deepcopy(fresh)
            if vector.get("claimed_receipt_tamper"):
                claimed_receipt.update(deepcopy(vector["claimed_receipt_tamper"]))
        result = policy.consume_l1_eligibility_contract(
            vector["subject_ref"], vector["target_id"],
            vector["evidence_context"], vector["policy_version"],
            claimed_receipt=claimed_receipt,
            claimed_row=deepcopy(vector.get("claimed_row")),
            authorization=deepcopy(vector.get("authorization")),
            target_set=deepcopy(vector.get("target_set")),
        )
        self.assertEqual(result["accepted"], expected["accepted"], (vector["id"], result))
        self.assertEqual(result["review_only"], expected["review_only"], vector["id"])
        self.assertFalse(result["training_eligible"], vector["id"])
        self.assertFalse(result["production_enabled"], vector["id"])
        self.assertFalse(result["formal_export"], vector["id"])
        if "decision" in expected:
            self.assertEqual(result["decision"], expected["decision"], vector["id"])
        if "diagnostic_only" in expected:
            self.assertEqual(result["diagnostic_only"], expected["diagnostic_only"], vector["id"])
        counts = {
            "row_count": len(result["rows"]),
            "audit_count": len(result["audit_rows"]),
            "candidate_count": len(result["candidate_rows"]),
            "training_count": len(result["training_rows"]),
            "diagnostic_count": len(result["diagnostic_receipts"]),
        }
        for key, actual in counts.items():
            if key in expected:
                self.assertEqual(actual, expected[key], (vector["id"], key, result))
        for error in expected.get("errors_include", []):
            self.assertIn(error, result["errors"], (vector["id"], result["errors"]))
        for reason in expected.get("diagnostic_reasons_include", []):
            self.assertIn(reason, result["diagnostic_reason_codes"], vector["id"])
        row = result["rows"][0] if result["rows"] else {}
        if "row_supervision_eligible" in expected:
            self.assertEqual(
                row["supervision"]["eligible"], expected["row_supervision_eligible"],
                vector["id"])
        if "row_positive_candidate" in expected:
            self.assertEqual(
                row["positive_candidate"], expected["row_positive_candidate"], vector["id"])
        if "row_loss_applicable" in expected:
            self.assertEqual(
                row["loss_policy"]["loss_applicable"], expected["row_loss_applicable"],
                vector["id"])
            self.assertEqual(row["loss_policy"]["supervised_segments"], [], vector["id"])
        if expected["accepted"] and result["decision"] == "REVIEW_CANDIDATE" \
                and not result["diagnostic_only"]:
            self.assertEqual(counts["training_count"], 0, vector["id"])
            self.assertTrue(result["candidate_rows"][0]["review_only"], vector["id"])

    def test_01_policy_registry_version_and_closed_targets(self):
        self.assertEqual(policy.SCHEMA_VERSION, "minari.l1-target-eligibility/1")
        self.assertEqual(
            policy.SCHEMA_VERSION,
            node_export.SHARED_INTERFACE_VERSIONS["l1_target_eligibility"],
        )
        self.assertEqual(policy.POLICY_VERSION, "l1-target-policy/1")
        self.assertEqual(policy.SUPPORTED_POLICY_VERSIONS, ("l1-target-policy/1",))
        self.assertEqual(policy.REGISTERED_TARGETS, (
            "autonomous_decomposition", "requirement_recognition",
            "formalization", "contract_construction",
        ))
        self.assertEqual(policy.DECISIONS, ("ISOLATE", "INSUFFICIENT", "REVIEW_CANDIDATE"))
        self.assertEqual(policy.BOUNDARY, {
            "training_eligible": False, "production_enabled": False,
            "formal_export": False,
        })
        descriptor = policy.policy_descriptor()
        self.assertEqual(descriptor["policy_version"], policy.POLICY_VERSION)
        self.assertEqual(descriptor["registered_targets"], list(policy.REGISTERED_TARGETS))
        self.assertEqual(descriptor["targets"]["autonomous_decomposition"]["policy"],
                         "always_isolate")
        for target, spec in descriptor["targets"].items():
            for action in spec["a6_actions"]:
                self.assertIn(action, node_export.A6_ROLE_ACTIONS["L1"]
                              if target != "formalization" else node_export.A6_ROLE_ACTIONS["L2"])
        json.dumps(descriptor, ensure_ascii=False, allow_nan=False)

    def test_02_vectors_replay_with_exact_counts_and_target_coverage(self):
        self.assertEqual(self.vector_doc["schema_version"],
                         "minari.p1-03-l1-target-eligibility-vectors/1")
        self.assertEqual(self.vector_doc["frozen_on"], "2027-01-02")
        self.assertEqual(self.vector_doc["policy_version"], policy.POLICY_VERSION)
        self.assertEqual(len(self.vectors), 38)
        self.assertEqual(len({item["id"] for item in self.vectors}), 38)
        self.assertEqual(sum(item["kind"] == "evaluation" for item in self.vectors), 23)
        self.assertEqual(sum(item["kind"] == "contract" for item in self.vectors), 15)
        self.assertEqual(
            sum(item["expected"]["accepted"] for item in self.vectors
                if item["kind"] == "evaluation"), 23)
        self.assertEqual(
            sum(not item["expected"]["accepted"] for item in self.vectors
                if item["kind"] == "contract"), 11)
        self.assertEqual(
            {item["expected"].get("decision") for item in self.vectors
             if item["kind"] == "evaluation"},
            set(policy.DECISIONS),
        )
        for target in ("autonomous_decomposition", "requirement_recognition",
                       "formalization", "contract_construction"):
            target_vectors = [item for item in self.vectors if item["target_id"] == target]
            self.assertTrue(target_vectors, target)
            if target == "autonomous_decomposition":
                self.assertTrue(all(
                    item["expected"].get("decision") == "ISOLATE"
                    for item in target_vectors if item["kind"] == "evaluation"))
            else:
                self.assertTrue(any(
                    item["kind"] == "evaluation"
                    and item["expected"].get("decision") == "REVIEW_CANDIDATE"
                    for item in target_vectors), target)
                self.assertTrue(any(
                    item["kind"] == "evaluation"
                    and item["expected"].get("decision") != "REVIEW_CANDIDATE"
                    for item in target_vectors), target)
        for vector in self.vectors:
            with self.subTest(vector=vector["id"]):
                self._replay_vector(vector)

    def test_03_frozen_p1_00_b6_vectors_reconcile_with_policy(self):
        p1_00 = json.loads(P1_00_VECTORS.read_text(encoding="utf-8"))
        b6 = [item for item in p1_00["vectors"]
              if item.get("group") == "B.6" and item.get("operation") == "eligibility"]
        self.assertEqual(len(b6), 21)
        for vector in b6:
            with self.subTest(vector=vector["id"]):
                record = deepcopy(vector["input"])
                context = deepcopy(vector.get("context") or {})
                expected = vector["expected"]
                errors = policy.validate_eligibility_receipt(record, context)
                if expected["accepted"]:
                    self.assertEqual(errors, [], vector["id"])
                elif expected["reason"] in {
                        "origin_mismatch", "eligibility_training_eligible_must_be_false",
                        "review_only_decision_mismatch", "unregistered_target",
                        "policy_version_mismatch", "unsupported_eligibility_version",
                        "missing_field:policy_version", "unexpected_field:auto_approve",
                        "non_target_evidence_ref"}:
                    self.assertTrue(any(expected["reason"] in item for item in errors),
                                    (vector["id"], expected, errors))
                # Replay the raw subject/context through the production policy entry
                # when the record has the fields required by the frozen API.
                if not all(key in record for key in (
                        "row_or_subject_ref", "target_id", "policy_version")):
                    continue
                replay = deepcopy(context)
                replay["role_evidence_refs"] = list(record.get("role_evidence_refs") or [])
                replay["objective_evidence_refs"] = list(
                    record.get("objective_evidence_refs") or [])
                if record.get("source_inheritance_ref"):
                    replay["source_inheritance_ref"] = record["source_inheritance_ref"]
                try:
                    fresh = policy.evaluate_l1_eligibility(
                        record["row_or_subject_ref"], record["target_id"],
                        replay, record["policy_version"],
                    )
                except policy.L1EligibilityError as error:
                    if expected["reason"] == "policy_version_mismatch":
                        self.assertEqual(error.reason_code, "policy_version_mismatch",
                                         vector["id"])
                    elif expected["reason"] == "unregistered_target":
                        self.assertEqual(error.reason_code, "unregistered_target",
                                         vector["id"])
                    else:
                        self.fail((vector["id"], expected, error.reason_code))
                    continue
                if expected["accepted"]:
                    self.assertEqual(fresh["decision"], record["decision"], vector["id"])
                elif expected["reason"].startswith("decision_mismatch:"):
                    self.assertEqual(fresh["decision"], expected["reason"].split(":", 1)[1],
                                     vector["id"])
                    self.assertIn(
                        "eligibility_receipt_mismatch:decision",
                        policy.validate_eligibility_receipt(record, replay, recompute=True),
                        vector["id"])
                elif expected["reason"] in {
                        "renamed_split_not_requirement_recognition",
                        "post_hoc_translation_not_model_supervision",
                        "split_evidence_not_contract_construction",
                        "target_subject_mismatch", "non_target_evidence_ref"}:
                    self.assertIn(expected["reason"], fresh["reason_codes"], vector["id"])
                    self.assertNotEqual(fresh["decision"], "REVIEW_CANDIDATE", vector["id"])
                elif expected["reason"] == "origin_mismatch":
                    self.assertEqual(fresh["decision"], "ISOLATE", vector["id"])
                    self.assertIn("non_autonomous_origin", fresh["reason_codes"], vector["id"])

    def test_04_autonomous_split_and_revision_force_isolation_without_supervision(self):
        for vector_id, row_kind in (
            ("P1-03.M02.autonomous_split.isolated", "l1_split"),
            ("P1-03.M02.autonomous_revision.isolated", "l1_revision"),
        ):
            vector = self._vector(vector_id)
            receipt = policy.evaluate_l1_eligibility(
                vector["subject_ref"], vector["target_id"],
                vector["evidence_context"], vector["policy_version"],
            )
            self.assertEqual(receipt["decision"], "ISOLATE")
            self.assertEqual(receipt["reason_codes"], ["autonomous_decomposition_isolated"])
            self.assertFalse(receipt["review_only"])
            self.assertFalse(receipt["training_eligible"])
            self.assertEqual(policy.validate_eligibility_receipt(
                receipt, vector["evidence_context"], recompute=True), [])
            consumed = policy.consume_l1_eligibility_contract(
                vector["subject_ref"], vector["target_id"],
                vector["evidence_context"], vector["policy_version"],
                claimed_receipt=receipt,
                authorization={"authorized": True, "scope": "isolated_audit"},
            )
            self.assertTrue(consumed["accepted"], consumed["errors"])
            self.assertEqual(consumed["candidate_rows"], [])
            self.assertEqual(consumed["training_rows"], [])
            self.assertEqual(len(consumed["audit_rows"]), 1)
            audit = consumed["audit_rows"][0]
            self.assertEqual(audit["decision"], "ISOLATE")
            self.assertEqual(audit["target_id"], "autonomous_decomposition")
            self.assertFalse(audit["supervision"]["eligible"])
            self.assertFalse(audit["positive_candidate"])
            self.assertFalse(audit["loss_policy"]["loss_applicable"])
            self.assertEqual(audit["loss_policy"]["supervised_segments"], [])
            # V-03: promoting that row or tampering the receipt is rejected.
            tampered = deepcopy(receipt)
            tampered.update(decision="REVIEW_CANDIDATE", review_only=True,
                            reason_codes=[])
            rejected = policy.consume_l1_eligibility_contract(
                vector["subject_ref"], vector["target_id"],
                vector["evidence_context"], vector["policy_version"],
                claimed_receipt=tampered,
                claimed_row={"row_kind": row_kind, "positive_candidate": True,
                             "supervision": {"eligible": True}},
                authorization={"authorized": True, "scope": "isolated_audit"},
            )
            self.assertFalse(rejected["accepted"])
            self.assertEqual(rejected["rows"], [])
            self.assertEqual(rejected["candidate_rows"], [])
            self.assertIn("eligibility_receipt_mismatch:decision", rejected["errors"])
            self.assertIn("autonomous_decomposition_positive_forbidden", rejected["errors"])

    def test_05_requirement_recognition_legal_control_and_insufficient_controls(self):
        context = self._legal_requirement_context()
        receipt = policy.evaluate_l1_eligibility(
            "row:p1-03:rr-legal", "requirement_recognition", context,
            policy.POLICY_VERSION,
        )
        self.assertEqual(context["subject"]["role"], "L1")
        self.assertEqual(receipt["decision"], "REVIEW_CANDIDATE")
        self.assertTrue(receipt["review_only"])
        self.assertFalse(receipt["training_eligible"])
        consumed = policy.consume_l1_eligibility_contract(
            "row:p1-03:rr-legal", "requirement_recognition", context,
            policy.POLICY_VERSION, claimed_receipt=receipt,
            authorization={"authorized": True, "scope": "isolated_audit"},
        )
        self.assertTrue(consumed["accepted"])
        self.assertEqual(len(consumed["candidate_rows"]), 1)
        self.assertEqual(consumed["training_rows"], [])
        self.assertTrue(consumed["candidate_rows"][0]["review_only"])
        self.assertFalse(consumed["candidate_rows"][0]["training_eligible"])

        for vector_id, reason in (
            ("P1-03.U03.requirement_recognition.missed_target",
             "requirement_recognition_target_judgment_incomplete"),
            ("P1-03.U03.requirement_recognition.missed_omission",
             "requirement_recognition_target_judgment_incomplete"),
            ("P1-03.U03.requirement_recognition.prior_round_only",
             "non_target_evidence_ref"),
            ("P1-03.V06.root_audit_as_target_evidence",
             "non_target_evidence_ref"),
        ):
            vector = self._vector(vector_id)
            receipt = policy.evaluate_l1_eligibility(
                vector["subject_ref"], vector["target_id"],
                vector["evidence_context"], vector["policy_version"],
            )
            self.assertEqual(receipt["decision"], "INSUFFICIENT", vector_id)
            self.assertIn(reason, receipt["reason_codes"], vector_id)
            self.assertFalse(receipt["review_only"], vector_id)
            self.assertFalse(receipt["training_eligible"], vector_id)

        # V-04: changing the target name does not rename a split action.
        vector = self._vector("P1-03.V04.rename_split_as_requirement")
        receipt = policy.evaluate_l1_eligibility(
            vector["subject_ref"], vector["target_id"],
            vector["evidence_context"], vector["policy_version"],
        )
        self.assertEqual(receipt["decision"], "ISOLATE")
        self.assertIn("renamed_split_not_requirement_recognition", receipt["reason_codes"])

    def test_06_formalization_and_contract_construction_per_target_controls(self):
        formal = self._legal_formalization_context()
        formal_receipt = policy.evaluate_l1_eligibility(
            "row:p1-03:formal-legal", "formalization", formal, policy.POLICY_VERSION)
        self.assertEqual(formal_receipt["decision"], "REVIEW_CANDIDATE")
        self.assertTrue(formal_receipt["review_only"])
        self.assertFalse(formal_receipt["training_eligible"])

        contract = self._legal_contract_context()
        contract_receipt = policy.evaluate_l1_eligibility(
            "row:p1-03:contract-legal", "contract_construction", contract,
            policy.POLICY_VERSION)
        self.assertEqual(contract_receipt["decision"], "REVIEW_CANDIDATE")
        self.assertTrue(contract_receipt["review_only"])
        self.assertFalse(contract_receipt["training_eligible"])

        for vector_id, expected_decision, expected_reason in (
            ("P1-03.U03.formalization.missing_validator_auth",
             "INSUFFICIENT", "formalization_evidence_missing"),
            ("P1-03.V06.post_hoc_bir_formalization",
             "ISOLATE", "post_hoc_translation_not_model_supervision"),
            ("P1-03.V04.split_output_as_formalization",
             "ISOLATE", "decomposition_output_not_formalization"),
            ("P1-03.U03.contract_construction.missing_ports",
             "INSUFFICIENT", "contract_construction_evidence_missing"),
            ("P1-03.U03.contract_construction.split_refs_only",
             "INSUFFICIENT", "contract_evidence_not_independent_of_split"),
            ("P1-03.V04.cropped_split_as_contract",
             "ISOLATE", "split_evidence_not_contract_construction"),
        ):
            vector = self._vector(vector_id)
            receipt = policy.evaluate_l1_eligibility(
                vector["subject_ref"], vector["target_id"],
                vector["evidence_context"], vector["policy_version"],
            )
            self.assertEqual(receipt["decision"], expected_decision, vector_id)
            self.assertIn(expected_reason, receipt["reason_codes"], vector_id)
            self.assertFalse(receipt["review_only"], vector_id)

        # V-06: a template/external translation cannot claim native origin.
        vector = self._vector("P1-03.V06.template_claimed_native")
        receipt = policy.evaluate_l1_eligibility(
            vector["subject_ref"], vector["target_id"],
            vector["evidence_context"], vector["policy_version"],
        )
        self.assertEqual(receipt["decision"], "ISOLATE")
        self.assertEqual(receipt["origin_class"], "fixed_template_control")
        self.assertIn("origin_mismatch", receipt["reason_codes"])
        self.assertIn("non_autonomous_origin", receipt["reason_codes"])
        self.assertFalse(receipt["review_only"])
        consumed = policy.consume_l1_eligibility_contract(
            vector["subject_ref"], vector["target_id"],
            vector["evidence_context"], vector["policy_version"],
            claimed_receipt=receipt,
            authorization={"authorized": True, "scope": "isolated_audit"},
        )
        self.assertTrue(consumed["accepted"], consumed["errors"])
        self.assertEqual(consumed["candidate_rows"], [])
        self.assertEqual(consumed["training_rows"], [])
        self.assertFalse(consumed["audit_rows"][0]["positive_candidate"])
        self.assertFalse(consumed["audit_rows"][0]["supervision"]["eligible"])
        self.assertEqual(consumed["audit_rows"][0]["outcome"]["label"], "quarantine")

    def test_07_p1_02_trusted_snapshot_and_b4_verification_integration(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        registry = LineageRegistry(Path(directory.name) / "lineage.sqlite")
        registry.register_task(
            "root:p1-03:live", run_id="run:p1-03:live",
            source_ref="source:p1-03:live", language="Python",
            evidence_ref="evidence:source:p1-03:live",
            rights_status="verified", contamination_status="clear",
        )
        registry.record_usage(
            run_id="run:p1-03:live", root_task_id="root:p1-03:live",
            split="train", evidence_ref="evidence:usage:p1-03:live",
        )
        snapshot = registry.readback()
        inheritance = registry.source_inheritance(
            run_id="run:p1-03:live", root_task_id="root:p1-03:live")
        self.assertEqual(inheritance["status"], "verified")
        self.assertFalse(inheritance["training_prohibited"])
        context = self._legal_requirement_context()
        context["lineage_snapshot"] = deepcopy(snapshot)
        context["source_inheritance"] = deepcopy(inheritance)
        context["source_inheritance_ref"] = "source-inheritance:p1-03:live:1"
        receipt = policy.evaluate_l1_eligibility(
            "row:p1-03:live", "requirement_recognition", context,
            policy.POLICY_VERSION)
        self.assertEqual(receipt["decision"], "REVIEW_CANDIDATE", receipt)
        self.assertEqual(policy.validate_eligibility_receipt(
            receipt, context, recompute=True), [])

        # Live P1-02 readback catches a tampered serialized component.
        tampered_context = deepcopy(context)
        tampered_component = deepcopy(snapshot["components"][0])
        tampered_component["status"] = "unverified"
        tampered_component["rights_verified"] = False
        tampered_context["lineage_snapshot"]["components"] = [tampered_component]
        tampered_context["lineage_registry"] = registry
        tampered = policy.evaluate_l1_eligibility(
            "row:p1-03:live", "requirement_recognition", tampered_context,
            policy.POLICY_VERSION)
        self.assertEqual(tampered["decision"], "ISOLATE")
        self.assertIn("lineage_snapshot_mismatch", tampered["reason_codes"])

        stale_context = deepcopy(context)
        stale_context["expected_registry_snapshot_ref"] = "lineage-registry:" + "0" * 64
        stale = policy.evaluate_l1_eligibility(
            "row:p1-03:live", "requirement_recognition", stale_context,
            policy.POLICY_VERSION)
        self.assertEqual(stale["decision"], "ISOLATE")
        self.assertIn("lineage_snapshot_stale", stale["reason_codes"])

        # B.4 verification: removed, NOT_RUN, or self-verified cannot support a candidate.
        for mutate, expected_reason in (
            (lambda ctx: ctx.update(independent_verifications=[]),
             "independent_verification_missing"),
            (lambda ctx: ctx["independent_verifications"][0].update(
                execution_status="NOT_RUN", verdict="PASS"),
             "independent_verification_not_executed"),
            (lambda ctx: ctx["independent_verifications"][0].update(
                checker_id=ctx["independent_verifications"][0]["generator_id"]),
             "generator_cannot_verify_own_candidate"),
        ):
            mutated = deepcopy(context)
            mutate(mutated)
            result = policy.evaluate_l1_eligibility(
                "row:p1-03:live", "requirement_recognition", mutated,
                policy.POLICY_VERSION)
            self.assertEqual(result["decision"], "INSUFFICIENT")
            self.assertIn(expected_reason, result["reason_codes"])

    def test_08_guarded_row_anchor_reuses_action_identity_and_source_semantics(self):
        # These are the same provenance mappings used by build_guarded_role_view.
        for source_kind in ("autonomous_model", "offline_scripted",
                            "offline_http_fixture", "fixed_template_control",
                            "unrecognized_external"):
            self.assertEqual(
                policy._origin_from_source_kind(source_kind),
                node_export._origin_for_source(source_kind),
                source_kind,
            )
        unknown_context = self._legal_requirement_context()
        unknown_context["source_kind"] = "unrecognized_external"
        unknown_context["actual_origin"] = "autonomous_model"
        unknown = policy.evaluate_l1_eligibility(
            "row:p1-03:unknown-source", "requirement_recognition",
            unknown_context, policy.POLICY_VERSION)
        self.assertEqual(unknown["origin_class"], "unknown")
        self.assertEqual(unknown["decision"], "ISOLATE")
        self.assertIn("origin_mismatch", unknown["reason_codes"])
        self.assertIn("non_autonomous_origin", unknown["reason_codes"])
        forged = {
            "role": "L1", "row_kind": "l1_direct",
            "action_ref": "action:guarded:p1-03:rr", "origin_class": "autonomous_model",
            "provenance": {"source_kind": "offline_scripted"},
            "input": {"system": "s", "visible": {"requirements": "r"}, "tools": []},
            "validator": {"kind": "l1_decomposition_admission", "verdict": "PASS",
                          "evidence_refs": ["validator:guarded:p1-03"]},
            "validator_refs": ["validator:guarded:p1-03"],
            "source_inheritance": {"status": "denied_or_unverified",
                                   "reason_codes": ["source_training_prohibited"],
                                   "receipt_ref": "receipt:guarded:p1-03"},
        }
        self.assertIn(forged["row_kind"], node_export.A6_ROLE_ACTIONS["L1"])
        target_evidence = deepcopy(
            self._legal_requirement_context()["subject"]["requirement_recognition"])
        context = policy.evidence_context_from_guarded_row(
            forged, "requirement_recognition",
            target_evidence=target_evidence,
            objective_evidence_refs=target_evidence["evidence_refs"],
            a6_representation={
                "registered": True, "role": "L1", "action": "l1_direct",
                "target_id": "requirement_recognition",
                "action_ref": forged["action_ref"], "source_kind": "offline_scripted",
            },
        )
        self.assertEqual(context["actual_origin"], "scripted_or_mock")
        self.assertEqual(context["subject"]["claimed_origin_class"], "autonomous_model")
        receipt = policy.evaluate_l1_eligibility(
            "row:guarded:forged", "requirement_recognition", context,
            policy.POLICY_VERSION)
        self.assertEqual(receipt["origin_class"], "scripted_or_mock")
        self.assertEqual(receipt["decision"], "ISOLATE")
        self.assertIn("origin_mismatch", receipt["reason_codes"])
        self.assertIn("non_autonomous_origin", receipt["reason_codes"])

        # A real autonomous guarded action with trusted P1-02/B.4 evidence can be a
        # review candidate, anchored by the same row kind, action_ref and source kind.
        legal_context = self._legal_requirement_context()
        row = {
            "role": "L1", "row_kind": "l1_direct",
            "action_ref": legal_context["a6_representation"]["action_ref"],
            "origin_class": "autonomous_model",
            "provenance": {"source_kind": "autonomous_model"},
            "input": {"system": "s", "visible": {"requirements": "r"}, "tools": []},
            "validator": {"kind": "l1_decomposition_admission", "verdict": "PASS",
                          "evidence_refs": ["validator:guarded:p1-03:legal"]},
            "validator_refs": ["validator:guarded:p1-03:legal"],
        }
        adapted = policy.evidence_context_from_guarded_row(
            row, "requirement_recognition",
            source_inheritance=legal_context["source_inheritance"],
            lineage_snapshot=legal_context["lineage_snapshot"],
            target_evidence=target_evidence,
            objective_evidence_refs=target_evidence["evidence_refs"],
            independent_verifications=legal_context["independent_verifications"],
            require_independent_verification=True,
            a6_representation=legal_context["a6_representation"],
        )
        adapted_receipt = policy.evaluate_l1_eligibility(
            "row:guarded:legal", "requirement_recognition", adapted,
            policy.POLICY_VERSION)
        self.assertEqual(adapted_receipt["decision"], "REVIEW_CANDIDATE")
        self.assertEqual(adapted_receipt["origin_class"], "autonomous_model")

    def test_09_consumer_recompute_tamper_mixing_visibility_and_formal_zero(self):
        context = self._legal_requirement_context()
        subject_ref = "row:p1-03:consumer"
        receipt = policy.evaluate_l1_eligibility(
            subject_ref, "requirement_recognition", context, policy.POLICY_VERSION)
        verified = policy.verify_l1_eligibility(
            subject_ref, "requirement_recognition", context, policy.POLICY_VERSION,
            receipt, authorization={"authorized": True, "scope": "isolated_audit"})
        self.assertTrue(verified["accepted"], verified["errors"])
        self.assertEqual(verified["recomputed"], receipt)
        self.assertEqual(verified["eligibility_ref"], policy.eligibility_ref(receipt))

        # Any receipt-field tamper is caught by recomputation.
        for field, value in (
            ("decision", "ISOLATE"),
            ("review_only", False),
            ("training_eligible", True),
            ("objective_evidence_refs", ["objective:tampered"]),
            ("source_inheritance_ref", "inheritance:tampered"),
        ):
            tampered = deepcopy(receipt)
            tampered[field] = value
            result = policy.verify_l1_eligibility(
                subject_ref, "requirement_recognition", context,
                policy.POLICY_VERSION, tampered,
                authorization={"authorized": True, "scope": "isolated_audit"})
            self.assertFalse(result["accepted"], field)
            self.assertIsNone(result["visible_receipt"], field)

        # V-03: tampered elicibility/positive_candidate readback is fail-closed.
        isolated_context = self._context("P1-03.M02.autonomous_split.isolated")
        isolated = policy.consume_l1_eligibility_contract(
            "row:p1-03:isolated-tamper", "autonomous_decomposition",
            isolated_context, policy.POLICY_VERSION,
            claimed_row={
                "eligibility": {"decision": "ISOLATE", "positive_candidate": True,
                                "review_only": True, "training_eligible": True},
                "outcome": {"label": "positive_candidate", "positive_candidate": True},
                "supervision": {"eligible": True},
                "loss_policy": {"loss_applicable": True,
                                "supervised_segments": ["output.raw"]},
                "training_eligible": True,
            },
            authorization={"authorized": True, "scope": "isolated_audit"},
        )
        self.assertFalse(isolated["accepted"])
        self.assertEqual(isolated["rows"], [])
        self.assertEqual(isolated["candidate_rows"], [])
        self.assertEqual(isolated["training_rows"], [])
        self.assertIn("eligibility_positive_candidate_conflict", isolated["errors"])
        self.assertIn("autonomous_decomposition_positive_forbidden", isolated["errors"])
        self.assertIn("formal_loss_not_admitted", isolated["errors"])

        # V-03: mixing a valid specialization candidate into the autonomous set rejects it.
        mixed = policy.consume_l1_eligibility_contract(
            subject_ref, "requirement_recognition", context, policy.POLICY_VERSION,
            claimed_receipt=receipt, target_set=["autonomous_decomposition"],
            authorization={"authorized": True, "scope": "isolated_audit"},
        )
        self.assertFalse(mixed["accepted"])
        self.assertEqual(mixed["rows"], [])
        self.assertEqual(mixed["candidate_rows"], [])
        self.assertIn("specialization_candidate_in_autonomous_decomposition_set",
                      mixed["errors"])

        # Authorization / scope changes never expose an unauthorized candidate.
        for authorization, expected_error in (
            (None, "read_not_authorized"),
            ({"authorized": False, "scope": "isolated_audit"}, "read_not_authorized"),
            ({"authorized": True, "scope": "isolated_audit",
              "allowed_targets": ["contract_construction"]}, "target_not_authorized"),
            ({"authorized": True, "scope": "isolated_audit",
              "allowed_subjects": ["row:other"]}, "subject_not_authorized"),
            ({"authorized": True, "scope": "formal_training"},
             "FORMAL_TRAINING_NOT_ADMITTED"),
        ):
            hidden = policy.consume_l1_eligibility_contract(
                subject_ref, "requirement_recognition", context, policy.POLICY_VERSION,
                claimed_receipt=receipt, authorization=authorization,
            )
            self.assertFalse(hidden["accepted"])
            self.assertEqual(hidden["rows"], [])
            self.assertEqual(hidden["candidate_rows"], [])
            self.assertEqual(hidden["training_rows"], [])
            self.assertIn(expected_error, hidden["errors"])

        # Permission change forces recomputation; a stale candidate receipt conflicts.
        denied_context = deepcopy(context)
        denied_context["subject"]["permission"] = {
            "authorized": False, "status": "revoked",
        }
        denied = policy.consume_l1_eligibility_contract(
            subject_ref, "requirement_recognition", denied_context,
            policy.POLICY_VERSION, claimed_receipt=receipt,
            authorization={"authorized": True, "scope": "isolated_audit"},
        )
        self.assertFalse(denied["accepted"])
        self.assertEqual(denied["decision"], "ISOLATE")
        self.assertIn("permission_denied", denied["reason_codes"])
        self.assertEqual(denied["rows"], [])
        self.assertIn("eligibility_receipt_mismatch:decision", denied["errors"])

        # Policy version change is rejected rather than silently reusing receipts.
        with self.assertRaises(policy.L1EligibilityError) as caught:
            policy.evaluate_l1_eligibility(
                subject_ref, "requirement_recognition", context,
                "l1-target-policy/2")
        self.assertEqual(caught.exception.reason_code, "unsupported_policy_version")
        rejected_version = policy.consume_l1_eligibility_contract(
            subject_ref, "requirement_recognition", context,
            "l1-target-policy/2", claimed_receipt=receipt,
            authorization={"authorized": True, "scope": "isolated_audit"})
        self.assertFalse(rejected_version["accepted"])
        self.assertEqual(rejected_version["rows"], [])
        self.assertIn("unsupported_policy_version", rejected_version["errors"])

    def test_10_unregistered_a6_is_diagnostic_only_and_no_role_row_synthesized(self):
        for target_id, context in (
            ("requirement_recognition", self._legal_requirement_context()),
            ("formalization", self._legal_formalization_context()),
            ("contract_construction", self._legal_contract_context()),
        ):
            context.pop("a6_representation", None)
            receipt = policy.evaluate_l1_eligibility(
                "row:p1-03:diag", target_id, context, policy.POLICY_VERSION)
            self.assertEqual(receipt["decision"], "REVIEW_CANDIDATE", target_id)
            self.assertTrue(receipt["review_only"], target_id)
            self.assertFalse(receipt["training_eligible"], target_id)
            consumed = policy.consume_l1_eligibility_contract(
                "row:p1-03:diag", target_id, context,
                policy.POLICY_VERSION, claimed_receipt=receipt,
                authorization={"authorized": True, "scope": "isolated_audit"},
            )
            self.assertTrue(consumed["accepted"], (target_id, consumed["errors"]))
            self.assertTrue(consumed["diagnostic_only"], target_id)
            self.assertEqual(consumed["rows"], [], target_id)
            self.assertEqual(consumed["candidate_rows"], [], target_id)
            self.assertEqual(consumed["training_rows"], [], target_id)
            self.assertEqual(len(consumed["diagnostic_receipts"]), 1, target_id)
            self.assertEqual(
                consumed["diagnostic_reason_codes"],
                ["a6_representation_unregistered_diagnostic_only"],
            )
        context = self._legal_requirement_context()
        context.pop("a6_representation", None)
        synthesized = policy.consume_l1_eligibility_contract(
            "row:p1-03:diag", "requirement_recognition", context,
            policy.POLICY_VERSION,
            claimed_row={"row_kind": "l1_direct", "action_ref": "action:fabricated",
                         "positive_candidate": True, "supervision": {"eligible": True}},
            authorization={"authorized": True, "scope": "isolated_audit"},
        )
        self.assertFalse(synthesized["accepted"])
        self.assertEqual(synthesized["rows"], [])
        self.assertEqual(synthesized["candidate_rows"], [])
        self.assertIn("no_registered_a6_action_cannot_synthesize_role_row",
                      synthesized["errors"])

    def test_11_b1_training_use_links_only_evaluated_receipts_and_stays_closed(self):
        req_context = self._legal_requirement_context()
        formal_context = self._legal_formalization_context()
        req = policy.evaluate_l1_eligibility(
            "row:p1-03:b1:req", "requirement_recognition", req_context,
            policy.POLICY_VERSION)
        formal = policy.evaluate_l1_eligibility(
            "row:p1-03:b1:formal", "formalization", formal_context,
            policy.POLICY_VERSION)
        block = policy.training_use_from_eligibility([req, formal])
        self.assertEqual(block["origin_class"], "autonomous_model")
        self.assertEqual(block["target_ids"],
                         ["formalization", "requirement_recognition"])
        self.assertEqual(block["eligibility_refs"], sorted([
            policy.eligibility_ref(req), policy.eligibility_ref(formal),
        ]))
        self.assertEqual(len(block["target_ids"]), len(block["eligibility_refs"]))
        self.assertEqual(block["reason_codes"], [])
        for receipt in (req, formal):
            self.assertFalse(receipt["training_eligible"])
            self.assertTrue(receipt["review_only"])

        with self.assertRaises(policy.L1EligibilityError) as caught:
            policy.training_use_from_eligibility([req, deepcopy(req)])
        self.assertEqual(caught.exception.reason_code, "duplicate_eligibility_target")
        tampered = deepcopy(req)
        tampered["training_eligible"] = True
        with self.assertRaises(policy.L1EligibilityError) as caught:
            policy.training_use_from_eligibility([tampered])
        self.assertEqual(caught.exception.reason_code, "invalid_eligibility_receipt")

        scripted_context = deepcopy(req_context)
        scripted_context["actual_origin"] = "scripted_or_mock"
        scripted_context["source_kind"] = "offline_scripted"
        scripted_context["subject"]["native_action"] = False
        scripted = policy.evaluate_l1_eligibility(
            "row:p1-03:b1:scripted", "requirement_recognition",
            scripted_context, policy.POLICY_VERSION)
        self.assertEqual(scripted["decision"], "ISOLATE")
        self.assertEqual(scripted["origin_class"], "scripted_or_mock")
        ineligible_block = policy.training_use_from_eligibility([scripted])
        self.assertEqual(ineligible_block["target_ids"], [])
        self.assertEqual(ineligible_block["eligibility_refs"], [])
        self.assertEqual(ineligible_block["reason_codes"],
                         ["ineligible_origin_training_use"])

        # Formal consumption is always a closed, zero-row branch.
        formal_consumed = policy.consume_l1_eligibility_contract(
            "row:p1-03:b1:req", "requirement_recognition", req_context,
            policy.POLICY_VERSION, claimed_receipt=req,
            authorization={"authorized": True, "scope": "formal_training"})
        self.assertFalse(formal_consumed["accepted"])
        self.assertEqual(formal_consumed["rows"], [])
        self.assertEqual(formal_consumed["candidate_rows"], [])
        self.assertEqual(formal_consumed["training_rows"], [])
        self.assertIn("FORMAL_TRAINING_NOT_ADMITTED", formal_consumed["errors"])
        self.assertFalse(formal_consumed["training_eligible"])

    def test_12_receipt_validation_mutations_and_input_immutability(self):
        context = self._legal_requirement_context()
        subject_ref = "row:p1-03:validate"
        receipt = policy.evaluate_l1_eligibility(
            subject_ref, "requirement_recognition", context, policy.POLICY_VERSION)
        before_context = canonical(context)
        before_receipt = canonical(receipt)
        self.assertEqual(policy.validate_eligibility_receipt(
            receipt, context, recompute=True), [])
        self.assertEqual(canonical(context), before_context)
        self.assertEqual(canonical(receipt), before_receipt)
        self.assertEqual(
            policy.evaluate_l1_eligibility(
                subject_ref, "requirement_recognition", deepcopy(context),
                policy.POLICY_VERSION),
            receipt)
        self.assertEqual(
            policy.eligibility_ref(receipt),
            policy.eligibility_ref(deepcopy(receipt)),
        )

        cases = [
            ({"schema_version": "minari.l1-target-eligibility/2"},
             "unsupported_eligibility_version"),
            ({"decision": "APPROVED"}, "invalid_eligibility_decision"),
            ({"review_only": False}, "review_only_decision_mismatch"),
            ({"training_eligible": True},
             "eligibility_training_eligible_must_be_false"),
            ({"role_evidence_refs": ["b", "a"]},
             "invalid_eligibility_refs:role_evidence_refs"),
            ({"objective_evidence_refs": ["root:pass"]},
             "non_target_evidence_ref"),
            ({"objective_evidence_refs": []},
             "review_candidate_requires_objective_evidence"),
            ({"target_id": "unregistered_target"}, "unregistered_target"),
            ({"policy_version": "l1-target-policy/2"}, "unsupported_policy_version"),
        ]
        for patch, expected_error in cases:
            tampered = deepcopy(receipt)
            tampered.update(patch)
            errors = policy.validate_eligibility_receipt(tampered)
            self.assertTrue(any(expected_error in item for item in errors),
                            (patch, expected_error, errors))

        missing = deepcopy(receipt)
        missing.pop("policy_version")
        self.assertIn("missing_field:policy_version",
                      policy.validate_eligibility_receipt(missing))
        extra = deepcopy(receipt)
        extra["auto_approve"] = True
        self.assertIn("unexpected_field:auto_approve",
                      policy.validate_eligibility_receipt(extra))

        isolate_context = self._context("P1-03.M02.autonomous_split.isolated")
        isolate = policy.evaluate_l1_eligibility(
            "row:p1-03:validate-isolate", "autonomous_decomposition",
            isolate_context, policy.POLICY_VERSION)
        bad_isolate = deepcopy(isolate)
        bad_isolate["reason_codes"] = []
        self.assertIn("non_candidate_requires_reason",
                      policy.validate_eligibility_receipt(bad_isolate))
        promoted = deepcopy(isolate)
        promoted.update(decision="REVIEW_CANDIDATE", review_only=True,
                        reason_codes=[], role_evidence_refs=[],
                        objective_evidence_refs=[])
        self.assertIn("review_candidate_requires_role_evidence",
                      policy.validate_eligibility_receipt(promoted))
        promoted_with_refs = deepcopy(isolate)
        promoted_with_refs.update(decision="REVIEW_CANDIDATE", review_only=True,
                                  reason_codes=[])
        self.assertIn(
            "eligibility_receipt_mismatch:decision",
            policy.validate_eligibility_receipt(
                promoted_with_refs, isolate_context, recompute=True),
        )
        self.assertFalse(policy.verify_l1_eligibility(
            "row:p1-03:validate-isolate", "autonomous_decomposition",
            isolate_context, policy.POLICY_VERSION, promoted_with_refs,
            authorization={"authorized": True, "scope": "isolated_audit"},
        )["accepted"])

        # Context target/policy mismatches are rejected at the API boundary.
        mismatch = deepcopy(context)
        mismatch["policy_version"] = "l1-target-policy/2"
        with self.assertRaises(policy.L1EligibilityError) as caught:
            policy.evaluate_l1_eligibility(
                subject_ref, "requirement_recognition", mismatch,
                policy.POLICY_VERSION)
        self.assertEqual(caught.exception.reason_code, "policy_version_mismatch")
        mismatch = deepcopy(context)
        mismatch["evaluated_target"] = "formalization"
        with self.assertRaises(policy.L1EligibilityError) as caught:
            policy.evaluate_l1_eligibility(
                subject_ref, "requirement_recognition", mismatch,
                policy.POLICY_VERSION)
        self.assertEqual(caught.exception.reason_code, "target_mismatch")
        with self.assertRaises(policy.L1EligibilityError) as caught:
            policy.evaluate_l1_eligibility(
                subject_ref, "unregistered_target", context, policy.POLICY_VERSION)
        self.assertEqual(caught.exception.reason_code, "unregistered_target")
        with self.assertRaises(policy.L1EligibilityError) as caught:
            policy.evaluate_l1_eligibility(
                subject_ref, "requirement_recognition", context,
                "l1-target-policy/2")
        self.assertEqual(caught.exception.reason_code, "unsupported_policy_version")


if __name__ == "__main__":
    unittest.main()
