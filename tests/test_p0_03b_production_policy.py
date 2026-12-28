"""Deterministic offline checks for the P0-03b formal policy boundary."""
from __future__ import annotations

import copy
from dataclasses import replace
import unittest

from data_factory.common.schema import digest
from data_factory.profile_binding import bind_row
from data_factory.production_policy import (
    APPROVED_STATES, CLOSED, EXPANDED_APPROVED, OFFLINE_REVERIFY,
    POLICY_VERSION, RAW_ONLY, SMALL_BATCH_APPROVED, VIEW_POLICIES,
    decide, permission_key, validate_manifest_row,
)
from data_factory.verification_receipts import (
    BUSINESS, DOMAINS, STATUS_FAIL, STATUS_NOT_APPLICABLE, STATUS_PASS,
    STATUS_UNKNOWN, build_receipt, make_comparison_evidence,
    profile_build_digest_of, profile_build_from_selection,
)
from tests.test_p0_03a_verification_receipts import (
    _make_python_selection, _payload, _subject,
)


def fixture(view="IMPLEMENTATION-FIM", *, candidate="cand:a", parent="git:parent"):
    selection = _make_python_selection()
    policy = VIEW_POLICIES[view]
    domains = {domain: (STATUS_PASS if domain in policy.required_domains
                        else STATUS_NOT_APPLICABLE) for domain in DOMAINS}
    receipt = build_receipt(_payload(
        selection, subject=_subject(candidate=candidate, parent_version=parent),
        scope=policy.scope, clause_ids=[policy.clause], domains=domains,
        not_applicable_policies=policy.na_policies,
    ))
    index = {domain: {"receipt_digest": receipt.receipt_digest,
                      "scope": policy.scope, "clause_id": policy.clause}
             for domain in policy.required_domains}
    row = bind_row({
        "record_id": "record:1", "subject": receipt.subject.to_dict(),
        "view": view, "scope": policy.scope,
        "task_kind": "completion", "build_config_family": "python-unit",
        "split_group": "group:1", "evidence_index": index,
    }, selection)
    auth = {"key": permission_key(selection, row["build_config_family"],
                                   row["task_kind"], view),
            "state": SMALL_BATCH_APPROVED, "approval_ref": "approval:1",
            "split_group": row["split_group"]}
    return row, selection, receipt, auth


class ProductionPolicyTests(unittest.TestCase):
    def test_default_closed_and_permission_states(self):
        row, selection, receipt, auth = fixture()
        self.assertEqual(decide(row, selection, receipt)["code"], "PRODUCTION_CLOSED")
        for state in (CLOSED, RAW_ONLY, OFFLINE_REVERIFY):
            self.assertEqual(decide(row, selection, receipt,
                                    production_enabled=True,
                                    authorization=dict(auth, state=state))["code"],
                             "PERMISSION_NOT_APPROVED")
        for state in APPROVED_STATES:
            result = decide(row, selection, receipt, production_enabled=True,
                            authorization=dict(auth, state=state))
            self.assertTrue(result["accepted"])
            self.assertFalse(result["training_eligible"])
            self.assertFalse(result["manifest"]["training_eligible"])
        self.assertEqual(len(APPROVED_STATES), 2)
        self.assertEqual(EXPANDED_APPROVED, APPROVED_STATES[-1])

    def test_all_eight_views_have_explicit_policy_and_index(self):
        self.assertEqual(len(VIEW_POLICIES), 8)
        for view in VIEW_POLICIES:
            if view in ("RECOVERY", "REVIEW-PREFERENCE"):
                continue  # Their additional chain/pair conditions are tested below.
            with self.subTest(view=view):
                row, selection, receipt, auth = fixture(view)
                result = decide(row, selection, receipt,
                                authorization=auth, production_enabled=True)
                self.assertTrue(result["accepted"], result)
                self.assertEqual(result["clause"], VIEW_POLICIES[view].clause)
        row, selection, receipt, auth = fixture()
        row["view"] = "UNDECLARED"
        self.assertEqual(decide(row, selection, receipt,
                                authorization=auth, production_enabled=True)["code"],
                         "UNKNOWN_VIEW")

    def test_receipt_and_subject_are_checked_on_every_path(self):
        row, selection, receipt, auth = fixture()
        def run(value=receipt, test_row=row, test_auth=auth):
            return decide(test_row, selection, value, authorization=test_auth,
                          production_enabled=True)
        self.assertEqual(run(None)["code"], "INVALID_FIELD")
        damaged = receipt.to_dict()
        damaged["receipt_digest"] = "0" * 64
        self.assertEqual(run(damaged)["code"], "RECEIPT_DIGEST_MISMATCH")
        changed = copy.deepcopy(row)
        changed["subject"]["candidate"] = "other"
        self.assertEqual(run(test_row=changed)["code"], "SUBJECT_MISMATCH")
        changed = copy.deepcopy(row)
        changed["profile_binding"]["build_digest"] = "0" * 64
        self.assertEqual(run(test_row=changed)["code"], "BINDING_MISMATCH")
        other = replace(selection, build_digest="2" * 64)
        other = replace(other, selection_digest=digest({
            key: value for key, value in vars(other).items()
            if key != "selection_digest"}))
        foreign_profile = profile_build_from_selection(other)
        data = receipt.to_dict()
        data["profile_build"] = foreign_profile.to_dict()
        data["profile_build_digest"] = profile_build_digest_of(foreign_profile)
        data.pop("result")
        data.pop("receipt_digest")
        foreign = build_receipt(data)
        self.assertEqual(run(foreign)["code"], "PROFILE_BUILD_MISMATCH")
        self.assertEqual(run(test_auth=None)["code"], "AUTHORIZATION_MISSING")
        self.assertEqual(run(test_auth=dict(auth, split_group="other"))["code"],
                         "GROUP_CONFLICT")
        self.assertEqual(run(test_auth=dict(auth, key=auth["key"][:-1] + ("old",)))["code"],
                         "AUTHORIZATION_KEY_MISMATCH")

    def test_fixed_source_and_self_report_cannot_promote(self):
        row, selection, receipt, auth = fixture()
        data = receipt.to_dict()
        data["scope"] = "fixed_source_integrity"
        data["domains"][BUSINESS] = STATUS_UNKNOWN
        data["self_reported"] = {"accepted": True, "score": 1,
                                 "test_status": "PASS"}
        data.pop("result")
        data.pop("receipt_digest")
        fixed = build_receipt(data)
        self.assertEqual(decide(row, selection, fixed, authorization=auth,
                                production_enabled=True)["code"], "FIXED_SOURCE_ONLY")
        data = receipt.to_dict()
        data["domains"][BUSINESS] = STATUS_UNKNOWN
        data["self_reported"] = {"accepted": True, "score": 1,
                                 "test_status": "PASS"}
        data.pop("result")
        data.pop("receipt_digest")
        unknown = build_receipt(data)
        self.assertEqual(decide(row, selection, unknown, authorization=auth,
                                production_enabled=True)["code"], "DOMAIN_NOT_PASS")

    def test_policy_scope_clause_na_and_evidence_index(self):
        row, selection, receipt, auth = fixture("INTERACTION")
        def code(test_row=row, test_receipt=receipt):
            return decide(test_row, selection, test_receipt,
                          authorization=auth, production_enabled=True)["code"]
        changed = copy.deepcopy(row)
        changed["evidence_index"][BUSINESS]["receipt_digest"] = "0" * 64
        self.assertEqual(code(changed), "EVIDENCE_INDEX_MISMATCH")
        changed = copy.deepcopy(row)
        del changed["evidence_index"][BUSINESS]
        self.assertEqual(code(changed), "EVIDENCE_INDEX_MISSING")
        changed = copy.deepcopy(row)
        changed["scope"] = "other"
        self.assertEqual(code(changed), "SCOPE_MISMATCH")
        data = receipt.to_dict()
        data["clause_ids"] = ["other"]
        data.pop("result")
        data.pop("receipt_digest")
        self.assertEqual(code(test_receipt=build_receipt(data)), "CLAUSE_MISSING")
        data = receipt.to_dict()
        domain = next(iter(VIEW_POLICIES["INTERACTION"].na_policies))
        data["not_applicable_policies"][domain] = "arbitrary-policy"
        data.pop("result")
        data.pop("receipt_digest")
        self.assertEqual(code(test_receipt=build_receipt(data)), "POLICY_NOT_DECLARED")

    def test_comparison_requires_both_sides_and_reproducible_criterion(self):
        row, selection, candidate, auth = fixture("REVIEW-PREFERENCE")
        _, _, control, _ = fixture("REVIEW-PREFERENCE", candidate="cand:control")
        row["control_evidence_index"] = {
            domain: {"receipt_digest": control.receipt_digest,
                     "scope": control.scope,
                     "clause_id": VIEW_POLICIES["REVIEW-PREFERENCE"].clause}
            for domain in DOMAINS}
        row["control_subject"] = control.subject.to_dict()
        evidence = make_comparison_evidence(control, candidate, {
            "criterion_id": "criterion:1", "criterion_digest": "c" * 64,
            "reproducible": True})
        def code(control_value=control, evidence_value=evidence, test_row=row):
            return decide(test_row, selection, candidate, authorization=auth,
                          production_enabled=True, control_receipt=control_value,
                          comparison_evidence=evidence_value)["code"]
        self.assertEqual(code(), "POLICY_CANDIDATE_PASS")
        self.assertEqual(code(control_value=None), "COMPARISON_EVIDENCE_MISSING")
        changed = copy.deepcopy(row)
        changed["control_evidence_index"][BUSINESS]["receipt_digest"] = "0" * 64
        self.assertEqual(code(test_row=changed), "EVIDENCE_INDEX_MISMATCH")
        changed = copy.deepcopy(row)
        changed["control_subject"]["candidate"] = "wrong"
        self.assertEqual(code(test_row=changed), "WRONG_SIDE_SUBJECT")
        swapped = make_comparison_evidence(candidate, control, {
            "criterion_id": "criterion:1", "criterion_digest": "c" * 64,
            "reproducible": True})
        self.assertEqual(code(evidence_value=swapped), "WRONG_SIDE_SUBJECT")
        weak = make_comparison_evidence(control, candidate)
        self.assertEqual(code(evidence_value=weak), "COMPARISON_NOT_PASS")
        data = control.to_dict()
        data["domains"][BUSINESS] = STATUS_UNKNOWN
        data.pop("result")
        data.pop("receipt_digest")
        unknown = build_receipt(data)
        changed = copy.deepcopy(row)
        for entry in changed["control_evidence_index"].values():
            entry["receipt_digest"] = unknown.receipt_digest
        unknown_evidence = make_comparison_evidence(unknown, candidate, {
            "criterion_id": "criterion:1", "criterion_digest": "c" * 64,
            "reproducible": True})
        self.assertEqual(code(unknown, unknown_evidence, changed), "DOMAIN_NOT_PASS")

    def test_recovery_requires_attributable_parent_fail(self):
        row, selection, child, auth = fixture("RECOVERY", parent="cand:parent")
        data = child.to_dict()
        data["subject"] = _subject(candidate="cand:parent")
        data["domains"][BUSINESS] = STATUS_FAIL
        data.pop("result")
        data.pop("receipt_digest")
        parent = build_receipt(data)
        result = decide(row, selection, child, authorization=auth,
                        production_enabled=True, parent_receipt=parent)
        self.assertTrue(result["accepted"], result)
        self.assertEqual(decide(row, selection, child, authorization=auth,
                                production_enabled=True)["code"],
                         "PARENT_EVIDENCE_MISSING")
        self.assertEqual(decide(row, selection, child, authorization=auth,
                                production_enabled=True,
                                parent_receipt=child)["code"],
                         "PARENT_CHILD_CHAIN_INVALID")

    def test_manifest_consumer_detects_absence_drift_and_row_change(self):
        row, selection, receipt, auth = fixture()
        manifest = decide(row, selection, receipt, authorization=auth,
                          production_enabled=True)["manifest"]
        self.assertEqual(validate_manifest_row(row, manifest)["code"],
                         "MANIFEST_ROW_VALID")
        self.assertEqual(validate_manifest_row(row, None)["code"], "MANIFEST_MISSING")
        changed = copy.deepcopy(row)
        changed["record_id"] = "other"
        self.assertEqual(validate_manifest_row(changed, manifest)["code"],
                         "RECORD_DIGEST_MISMATCH")
        drift = dict(manifest, policy_version="old")
        drift["manifest_digest"] = digest({k: v for k, v in drift.items()
                                           if k != "manifest_digest"})
        self.assertEqual(validate_manifest_row(row, drift)["code"], "MANIFEST_STALE")
        self.assertEqual(validate_manifest_row(row, manifest,
                                               policy_version="next")["code"],
                         "MANIFEST_STALE")
        damaged = dict(manifest, manifest_digest="0" * 64)
        self.assertEqual(validate_manifest_row(row, damaged)["code"],
                         "MANIFEST_DIGEST_MISMATCH")
        changed_manifest = copy.deepcopy(manifest)
        changed_manifest["receipt_digests"]["candidate"] = "0" * 64
        changed_manifest["manifest_digest"] = digest({
            k: v for k, v in changed_manifest.items() if k != "manifest_digest"})
        self.assertEqual(validate_manifest_row(row, changed_manifest)["code"],
                         "MANIFEST_EVIDENCE_MISMATCH")
        self.assertFalse(manifest["training_eligible"])
        self.assertEqual(manifest["policy_version"], POLICY_VERSION)


if __name__ == "__main__":
    unittest.main()
