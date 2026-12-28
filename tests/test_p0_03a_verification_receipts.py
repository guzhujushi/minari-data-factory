"""Offline deterministic tests for P0-03a verification receipts.

These tests never touch the network, model/teacher APIs, ``.env``, secrets, or
``reports/data_factory/runs/``.  They do not modify existing code or golden
baselines and never produce trainable records (``training_eligible=False``).
"""
from __future__ import annotations

import copy
from dataclasses import FrozenInstanceError, replace
import unittest
from pathlib import Path

from data_factory.common.schema import digest
from data_factory.language_adapters.python import (
    python_profile_description,
    register_python_profile,
    select_python,
)
from data_factory.profile_binding import BINDING_FIELD, BINDING_FIELDS, bind_row
from data_factory.profile_registry import Registry
from data_factory.verification_receipts import (
    BUSINESS,
    COMPILE_TYPE,
    DOMAINS,
    DRIVER_VERIFICATION_FIELDS,
    ENVIRONMENT_FIELDS,
    EXECUTION_BASELINE_FAILED,
    EXECUTION_COMPLETED,
    EXECUTION_DRIVER_ERROR,
    EXECUTION_INFRASTRUCTURE_ERROR,
    EXECUTION_NO_CASES_SELECTED,
    EXECUTION_NOT_RUN,
    EXECUTION_TIMEOUT,
    FIDELITY,
    FIXED_SOURCE_SCOPE,
    OVERALL_FAIL,
    OVERALL_PASS,
    OVERALL_UNKNOWN,
    PROFILE_BUILD_FIELDS,
    PROVENANCE,
    RECEIPT_CONTENT_FIELDS,
    SCHEMA_VERSION,
    SERIALIZED_RECEIPT_FIELDS,
    SOURCE_INTEGRITY,
    STATUS_FAIL,
    STATUS_NOT_APPLICABLE,
    STATUS_PASS,
    STATUS_UNKNOWN,
    SUBJECT_FIELDS,
    SYNTAX,
    VERSIONS_FIELDS,
    ComparisonEvidence,
    VerificationReceipt,
    VerificationReceiptError,
    build_receipt,
    derive_comparison_result,
    make_comparison_evidence,
    profile_build_digest_of,
    profile_build_from_selection,
    receipt_from_dict,
    validate_comparison,
    validate_comparison_conclusion,
    validate_receipt,
)


def _make_python_selection():
    description = python_profile_description()
    registry = Registry()
    register_python_profile(registry)
    snapshot = {
        "repo": "repo:fixture",
        "commit": "c" * 40,
        "blobs": {"pkg/a.py": "b" * 64},
        "build_targets": {
            "pkg-test": {
                "paths": ["pkg/a.py"],
                "profile_id": description.profile_id,
                "revision": description.revision,
                "language": description.language,
                "language_version": description.language_version,
                "toolchain_version": "CPython 3.12.16",
                "dependency_digest": "d" * 64,
                "build_digest": "1" * 64,
                "rules_digest": description.rules_digest,
                "scope_ref": "scope:pkg-test",
                "build_ref": "manifest:pkg-test",
                "evidence_refs": ["manifest:pkg-test", "lock:pkg-test"],
            },
        },
    }
    return select_python(registry, snapshot, "pkg/a.py", "pkg-test")


def _subject(candidate="cand:a", patch_digest="a" * 64, **overrides):
    value = {
        "task": "task:1",
        "role": "L3",
        "candidate": candidate,
        "parent_version": "git:parent",
        "patch_digest": patch_digest,
    }
    value.update(overrides)
    return value


def _driver(**overrides):
    value = {
        "driver": "trusted-driver/1.0",
        "exit_code": 0,
        "executed_case_ids": ["case:1", "case:2"],
        "nonzero_assertions": 3,
        "observable_results": ["observed:result=ok"],
        "skipped_cases": [],
        "expected_failures": [],
    }
    value.update(overrides)
    return value


def _payload(selection, **overrides):
    profile = profile_build_from_selection(selection)
    value = {
        "schema_version": SCHEMA_VERSION,
        "subject": _subject(),
        "profile_build": profile.to_dict(),
        "profile_build_digest": profile_build_digest_of(profile),
        "environment": {
            "environment_digest": "e" * 64,
            "isolation": "isolated_workspace",
        },
        "versions": {
            "verifier": "verifier/1",
            "suite": "suite/1",
            "observer": "observer/1",
            "driver": "trusted-driver/1.0",
        },
        "scope": "candidate_output",
        "clause_ids": ["clause:1"],
        "case_selection": ["case:1", "case:2"],
        "execution_status": EXECUTION_COMPLETED,
        "domains": {domain: STATUS_PASS for domain in DOMAINS},
        "not_applicable_policies": {},
        "infrastructure_excluded": True,
        "driver_verification": _driver(),
        "reason": "all applicable domains passed",
        "log_refs": ["log:driver"],
        "source": "independent-driver",
        "self_reported": {},
        "training_eligible": False,
    }
    value.update(overrides)
    return value


def _unknown_payload(selection, **overrides):
    base = _payload(
        selection,
        domains={domain: STATUS_UNKNOWN for domain in DOMAINS},
        driver_verification=None,
        reason="verification gap",
    )
    base.update(overrides)
    return base


def _reseal(data, *, recompute_profile_build_digest=False):
    result = copy.deepcopy(data)
    if recompute_profile_build_digest:
        result["profile_build_digest"] = digest(result["profile_build"])
    content = {key: value for key, value in result.items()
               if key != "receipt_digest"}
    result["receipt_digest"] = digest(content)
    return result


class ReceiptTestBase(unittest.TestCase):
    def setUp(self):
        self.selection = _make_python_selection()

    def assert_code(self, code, fn):
        with self.assertRaises(VerificationReceiptError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception.message, str)
        self.assertIsInstance(caught.exception.details, dict)
        return caught.exception


class ReceiptStructureAndImmutabilityTests(ReceiptTestBase):
    def test_complete_receipt_fields_frozen_structure_and_profile_alignment(self):
        receipt = build_receipt(_payload(self.selection))
        self.assertIsInstance(receipt, VerificationReceipt)
        data = receipt.to_dict()
        self.assertEqual(set(data), set(SERIALIZED_RECEIPT_FIELDS))
        self.assertEqual(data["schema_version"], SCHEMA_VERSION)
        self.assertEqual(data["result"], OVERALL_PASS)
        self.assertIs(receipt.training_eligible, False)
        self.assertIs(data["training_eligible"], False)
        self.assertRegex(receipt.receipt_digest, r"^[0-9a-f]{64}$")
        self.assertEqual(set(receipt.domains), set(DOMAINS))
        self.assertEqual(set(receipt.clause_ids), {"clause:1"})
        self.assertEqual(receipt.case_selection, ("case:1", "case:2"))
        self.assertEqual(receipt.driver_verification.executed_case_ids,
                         ("case:1", "case:2"))
        self.assertEqual(receipt.driver_verification.nonzero_assertions, 3)
        self.assertEqual(receipt.driver_verification.skipped_cases, ())
        self.assertEqual(receipt.driver_verification.expected_failures, ())
        self.assertEqual(receipt.receipt_digest,
                         digest({k: v for k, v in data.items()
                                 if k != "receipt_digest"}))
        self.assertIsNone(validate_receipt(receipt))
        roundtrip = receipt_from_dict(data)
        self.assertEqual(roundtrip.to_dict(), receipt.to_dict())

        profile = receipt.profile_build
        self.assertEqual(receipt.profile_build_digest,
                         digest(profile.to_dict()))
        binding = bind_row({}, self.selection)[BINDING_FIELD]
        for field in BINDING_FIELDS:
            self.assertEqual(getattr(profile, field), binding[field])
        self.assertEqual(profile.language, self.selection.language)
        self.assertEqual(profile.language_version, self.selection.language_version)
        self.assertEqual(profile.toolchain_version, self.selection.toolchain_version)
        self.assertEqual(profile.dependency_digest, self.selection.dependency_digest)

        with self.assertRaises(FrozenInstanceError):
            receipt.result = OVERALL_FAIL
        with self.assertRaises(FrozenInstanceError):
            receipt.subject = _subject()
        with self.assertRaises(FrozenInstanceError):
            receipt.case_selection = ("case:other",)
        with self.assertRaises(FrozenInstanceError):
            receipt.profile_build.profile_id = "forged"
        with self.assertRaises(TypeError):
            receipt.domains[BUSINESS] = STATUS_FAIL
        with self.assertRaises(TypeError):
            receipt.self_reported["accepted"] = True

        detached = receipt.to_dict()
        detached["result"] = OVERALL_FAIL
        detached["subject"]["candidate"] = "cand:forged"
        detached["case_selection"].append("case:3")
        detached["domains"][BUSINESS] = STATUS_FAIL
        self.assertEqual(receipt.result, OVERALL_PASS)
        self.assertEqual(receipt.subject.candidate, "cand:a")
        self.assertEqual(receipt.domains[BUSINESS], STATUS_PASS)
        self.assertEqual(receipt.case_selection, ("case:1", "case:2"))

        source_payload = _payload(self.selection,
                                  self_reported={"nested": [1, 2]})
        frozen = build_receipt(source_payload)
        source_payload["subject"]["candidate"] = "cand:mutated"
        source_payload["self_reported"]["nested"].append(3)
        source_payload["case_selection"].append("case:3")
        self.assertEqual(frozen.subject.candidate, "cand:a")
        self.assertEqual(frozen.self_reported["nested"], (1, 2))
        self.assertEqual(frozen.case_selection, ("case:1", "case:2"))

    def test_p0_02_selection_projection_matches_binding_and_derives_digest(self):
        profile = profile_build_from_selection(self.selection)
        binding = bind_row({}, self.selection)[BINDING_FIELD]
        self.assertEqual(set(binding), set(BINDING_FIELDS))
        for field in BINDING_FIELDS:
            self.assertEqual(getattr(profile, field), binding[field])
        self.assertEqual(profile.profile_id, self.selection.profile_id)
        self.assertEqual(profile.revision, self.selection.revision)
        self.assertEqual(profile.rules_digest, self.selection.rules_digest)
        self.assertEqual(profile.selection_digest, self.selection.selection_digest)
        self.assertEqual(profile.profile_ref, self.selection.profile_ref)
        self.assertEqual(profile_build_digest_of(profile),
                         digest(profile.to_dict()))

        forged = copy.deepcopy(profile.to_dict())
        forged["profile_ref"] = "pForged"
        resealed = _payload(
            self.selection,
            profile_build=forged,
            profile_build_digest=digest(forged),
        )
        self.assert_code("INVALID_FIELD",
                         lambda: build_receipt(resealed))

        self.assert_code("INVALID_PROFILE_BUILD",
                         lambda: profile_build_from_selection({"not": "selection"}))
        tampered_selection = replace(self.selection, profile_id="python-forged")
        self.assert_code("INVALID_PROFILE_BUILD",
                         lambda: profile_build_from_selection(tampered_selection))

    def test_missing_any_top_level_field_rejected(self):
        payload = _payload(self.selection)
        for field in RECEIPT_CONTENT_FIELDS:
            reduced = dict(payload)
            del reduced[field]
            with self.subTest(field=field):
                caught = self.assert_code(
                    "MISSING_FIELD", lambda reduced=reduced: build_receipt(reduced))
                self.assertIn(field, caught.details.get("missing", []))

        serialized = build_receipt(payload).to_dict()
        for field in SERIALIZED_RECEIPT_FIELDS:
            reduced = dict(serialized)
            del reduced[field]
            with self.subTest(serialized_field=field):
                caught = self.assert_code(
                    "MISSING_FIELD",
                    lambda reduced=reduced: validate_receipt(reduced))
                self.assertIn(field, caught.details.get("missing", []))

    def test_missing_nested_fields_rejected_without_defaults(self):
        base = _payload(self.selection)
        groups = (
            ("subject", SUBJECT_FIELDS),
            ("profile_build", PROFILE_BUILD_FIELDS),
            ("environment", ENVIRONMENT_FIELDS),
            ("versions", VERSIONS_FIELDS),
            ("driver_verification", DRIVER_VERIFICATION_FIELDS),
        )
        for location, fields in groups:
            for field in fields:
                candidate = copy.deepcopy(base)
                del candidate[location][field]
                with self.subTest(location=location, field=field):
                    caught = self.assert_code(
                        "MISSING_FIELD", lambda candidate=candidate: build_receipt(candidate))
                    self.assertEqual(caught.details.get("location"), location)
                    self.assertIn(field, caught.details.get("missing", []))

        for domain in DOMAINS:
            candidate = copy.deepcopy(base)
            del candidate["domains"][domain]
            with self.subTest(domain_missing=domain):
                caught = self.assert_code(
                    "MISSING_FIELD", lambda candidate=candidate: build_receipt(candidate))
                self.assertEqual(caught.details.get("location"), "domains")
                self.assertIn(domain, caught.details.get("missing", []))

        for key in ("case_id", "reason", "expected"):
            candidate = copy.deepcopy(base)
            candidate["driver_verification"]["skipped_cases"] = [
                {"case_id": "case:2", "reason": "expected skip", "expected": True}
            ]
            del candidate["driver_verification"]["skipped_cases"][0][key]
            with self.subTest(skip_missing=key):
                self.assert_code("MISSING_FIELD",
                                 lambda candidate=candidate: build_receipt(candidate))

        for key in ("case_id", "expected_reason", "observed_reason", "matched"):
            candidate = copy.deepcopy(base)
            candidate["driver_verification"]["expected_failures"] = [
                {
                    "case_id": "case:2",
                    "expected_reason": "expected failure",
                    "observed_reason": "expected failure",
                    "matched": True,
                }
            ]
            del candidate["driver_verification"]["expected_failures"][0][key]
            with self.subTest(failure_missing=key):
                self.assert_code("MISSING_FIELD",
                                 lambda candidate=candidate: build_receipt(candidate))

        serialized = build_receipt(base).to_dict()
        missing_subject = copy.deepcopy(serialized)
        del missing_subject["subject"]["patch_digest"]
        missing_subject = _reseal(missing_subject)
        self.assert_code("MISSING_FIELD",
                         lambda: validate_receipt(missing_subject))
        missing_domain = copy.deepcopy(serialized)
        del missing_domain["domains"][BUSINESS]
        missing_domain = _reseal(missing_domain)
        caught = self.assert_code("MISSING_FIELD",
                                  lambda: validate_receipt(missing_domain))
        self.assertIn(BUSINESS, caught.details.get("missing", []))

    def test_digest_tampering_every_key_field_rejected(self):
        data = build_receipt(_payload(self.selection)).to_dict()
        mutations = {
            "result": lambda item: item.__setitem__("result", OVERALL_FAIL),
            "candidate": lambda item: item["subject"].__setitem__("candidate", "cand:b"),
            "patch_digest": lambda item: item["subject"].__setitem__("patch_digest", "b" * 64),
            "profile_id": lambda item: item["profile_build"].__setitem__("profile_id", "forged"),
            "rules_digest": lambda item: item["profile_build"].__setitem__("rules_digest", "f" * 64),
            "selection_digest": lambda item: item["profile_build"].__setitem__("selection_digest", "f" * 64),
            "profile_build_digest": lambda item: item.__setitem__("profile_build_digest", "f" * 64),
            "case_id": lambda item: item["case_selection"].__setitem__(0, "case:other"),
            "clause_id": lambda item: item["clause_ids"].__setitem__(0, "clause:2"),
            "scope": lambda item: item.__setitem__("scope", "other_scope"),
            "environment_digest": lambda item: item["environment"].__setitem__("environment_digest", "f" * 64),
            "business_domain": lambda item: item["domains"].__setitem__(BUSINESS, STATUS_FAIL),
            "reason": lambda item: item.__setitem__("reason", "changed"),
            "source": lambda item: item.__setitem__("source", "changed"),
            "log_ref": lambda item: item["log_refs"].__setitem__(0, "log:other"),
            "receipt_digest": lambda item: item.__setitem__("receipt_digest", "0" * 64),
        }
        for name, mutate in mutations.items():
            tampered = copy.deepcopy(data)
            mutate(tampered)
            with self.subTest(tampered=name):
                self.assert_code("RECEIPT_DIGEST_MISMATCH",
                                 lambda tampered=tampered: validate_receipt(tampered))

        # A missing key is rejected before digest checking as MISSING_FIELD.
        missing = copy.deepcopy(data)
        missing["subject"]["patch_digest"] = None
        with self.subTest(tampered="none_patch_digest"):
            self.assert_code("RECEIPT_DIGEST_MISMATCH",
                             lambda: validate_receipt(missing))

    def test_resealed_digest_cannot_spoof_result_or_profile_digest(self):
        unknown = build_receipt(_unknown_payload(self.selection)).to_dict()
        spoofed_result = copy.deepcopy(unknown)
        spoofed_result["result"] = OVERALL_PASS
        spoofed_result = _reseal(spoofed_result)
        self.assert_code("RESULT_MISMATCH",
                         lambda: validate_receipt(spoofed_result))

        passed = build_receipt(_payload(self.selection)).to_dict()
        reduced_result = copy.deepcopy(passed)
        reduced_result["result"] = OVERALL_UNKNOWN
        reduced_result = _reseal(reduced_result)
        self.assert_code("RESULT_MISMATCH",
                         lambda: validate_receipt(reduced_result))

        bad_profile_digest = copy.deepcopy(passed)
        bad_profile_digest["profile_build_digest"] = "f" * 64
        bad_profile_digest = _reseal(bad_profile_digest)
        self.assert_code("PROFILE_BUILD_DIGEST_MISMATCH",
                         lambda: validate_receipt(bad_profile_digest))

        resealed_result = copy.deepcopy(passed)
        resealed_result["profile_build"]["profile_ref"] = "pForged"
        resealed_result["profile_build_digest"] = digest(
            resealed_result["profile_build"])
        resealed_result = _reseal(resealed_result)
        self.assert_code("INVALID_FIELD",
                         lambda: validate_receipt(resealed_result))

    def test_training_eligible_always_false_and_executable_config_rejected(self):
        payload = _payload(self.selection, training_eligible=True)
        self.assert_code("TRAINING_ELIGIBLE_FORBIDDEN",
                         lambda: build_receipt(payload))

        receipt = build_receipt(_payload(self.selection))
        self.assertIs(receipt.training_eligible, False)
        self.assertIs(receipt.to_dict()["training_eligible"], False)
        forged = receipt.to_dict()
        forged["training_eligible"] = True
        forged = _reseal(forged)
        self.assert_code("TRAINING_ELIGIBLE_FORBIDDEN",
                         lambda: validate_receipt(forged))

        called = []
        payload = _payload(self.selection)
        payload["self_reported"] = {"callback": lambda: called.append(True)}
        self.assert_code("EXECUTABLE_CONFIG",
                         lambda: build_receipt(payload))
        self.assertEqual(called, [])

        payload = _payload(self.selection)
        payload["self_reported"] = {"nested": {"plugin_path": "evil.module"}}
        self.assert_code("EXECUTABLE_CONFIG",
                         lambda: build_receipt(payload))

    def test_self_reported_fields_rejected_at_top_level_and_quarantined(self):
        for field, value in (
            ("accepted", True),
            ("score", 1.0),
            ("test_status", STATUS_PASS),
            ("test_pass", True),
            ("fixed_source_integrity", True),
            ("stdout", STATUS_PASS),
            ("printed_pass", STATUS_PASS),
        ):
            payload = _payload(self.selection, **{field: value})
            with self.subTest(field=field):
                self.assert_code("SELF_REPORTED_NOT_AUTHORITATIVE",
                                 lambda payload=payload: build_receipt(payload))

        quarantine = {
            "accepted": True,
            "score": 100,
            "test_status": STATUS_PASS,
            "test_pass": True,
            "fixed_source_integrity": True,
            "stdout": "PASS",
            "printed_pass": "PASS",
        }
        payload = _unknown_payload(self.selection, self_reported=quarantine)
        receipt = build_receipt(payload)
        self.assertEqual(receipt.result, OVERALL_UNKNOWN)
        self.assertEqual(receipt.self_reported["accepted"], True)
        self.assertIs(receipt.training_eligible, False)


class EvidenceDomainTests(ReceiptTestBase):
    def test_each_domain_has_independent_status_and_na_requires_policy(self):
        domains = {
            SOURCE_INTEGRITY: STATUS_PASS,
            SYNTAX: STATUS_FAIL,
            COMPILE_TYPE: STATUS_UNKNOWN,
            FIDELITY: STATUS_NOT_APPLICABLE,
            BUSINESS: STATUS_UNKNOWN,
            PROVENANCE: STATUS_PASS,
        }
        policies = {FIDELITY: "policy:fidelity-not-required"}
        receipt = build_receipt(_payload(
            self.selection,
            domains=domains,
            not_applicable_policies=policies,
            driver_verification=_driver(),
            reason="syntax failed",
        ))
        for domain, status in domains.items():
            self.assertEqual(receipt.domains[domain], status)
        self.assertEqual(receipt.result, OVERALL_FAIL)

        no_policy = dict(domains)
        no_policy[FIDELITY] = STATUS_NOT_APPLICABLE
        self.assert_code(
            "NOT_APPLICABLE_WITHOUT_POLICY",
            lambda: build_receipt(_payload(
                self.selection,
                domains=no_policy,
                not_applicable_policies={},
                driver_verification=_driver(),
            )),
        )

        self.assert_code(
            "POLICY_STATUS_MISMATCH",
            lambda: build_receipt(_payload(
                self.selection,
                domains={domain: STATUS_PASS for domain in DOMAINS},
                not_applicable_policies={FIDELITY: "policy:declared"},
            )),
        )

        self.assert_code(
            "UNKNOWN_DOMAIN",
            lambda: build_receipt(_payload(
                self.selection,
                domains={**{d: STATUS_PASS for d in DOMAINS}, "other": STATUS_PASS},
            )),
        )
        self.assert_code(
            "INVALID_DOMAIN_STATUS",
            lambda: build_receipt(_payload(
                self.selection,
                domains={**{d: STATUS_PASS for d in DOMAINS}, BUSINESS: "passed"},
            )),
        )

    def test_overall_pass_requires_all_applicable_pass_and_business_pass(self):
        all_pass = build_receipt(_payload(self.selection))
        self.assertEqual(all_pass.result, OVERALL_PASS)

        unknown_fidelity = {domain: STATUS_PASS for domain in DOMAINS}
        unknown_fidelity[FIDELITY] = STATUS_UNKNOWN
        receipt = build_receipt(_payload(
            self.selection, domains=unknown_fidelity,
            reason="fidelity unknown"))
        self.assertEqual(receipt.result, OVERALL_UNKNOWN)

        fail_and_unknown = {domain: STATUS_PASS for domain in DOMAINS}
        fail_and_unknown[SYNTAX] = STATUS_FAIL
        fail_and_unknown[FIDELITY] = STATUS_UNKNOWN
        receipt = build_receipt(_payload(
            self.selection, domains=fail_and_unknown,
            reason="syntax failed and fidelity unknown"))
        self.assertEqual(receipt.result, OVERALL_FAIL)

        waived_syntax = {domain: STATUS_PASS for domain in DOMAINS}
        waived_syntax[SYNTAX] = STATUS_NOT_APPLICABLE
        receipt = build_receipt(_payload(
            self.selection,
            domains=waived_syntax,
            not_applicable_policies={SYNTAX: "policy:syntax-not-required"},
        ))
        self.assertEqual(receipt.result, OVERALL_PASS)

        business_na = {domain: STATUS_PASS for domain in DOMAINS}
        business_na[BUSINESS] = STATUS_NOT_APPLICABLE
        receipt = build_receipt(_payload(
            self.selection,
            domains=business_na,
            not_applicable_policies={BUSINESS: "policy:no-business-check"},
        ))
        self.assertEqual(receipt.result, OVERALL_UNKNOWN)

        all_na = {domain: STATUS_NOT_APPLICABLE for domain in DOMAINS}
        policies = {domain: "policy:not-required" for domain in DOMAINS}
        receipt = build_receipt(_payload(
            self.selection,
            domains=all_na,
            not_applicable_policies=policies,
            driver_verification=None,
            reason="no applicable domains",
        ))
        self.assertEqual(receipt.result, OVERALL_UNKNOWN)

    def test_fixed_source_integrity_cannot_elevate_business_or_overall(self):
        domains = {domain: STATUS_NOT_APPLICABLE for domain in DOMAINS}
        domains[SOURCE_INTEGRITY] = STATUS_PASS
        policies = {domain: "policy:fixed-source-only" for domain in DOMAINS
                    if domain != SOURCE_INTEGRITY}
        source_case = ["case:source"]
        receipt = build_receipt(_payload(
            self.selection,
            scope=FIXED_SOURCE_SCOPE,
            clause_ids=["clause:source-integrity"],
            case_selection=source_case,
            domains=domains,
            not_applicable_policies=policies,
            driver_verification=_driver(
                executed_case_ids=source_case,
                nonzero_assertions=1,
                observable_results=[],
            ),
            reason="only fixed source integrity checked",
        ))
        self.assertEqual(receipt.domains[SOURCE_INTEGRITY], STATUS_PASS)
        self.assertEqual(receipt.domains[BUSINESS], STATUS_NOT_APPLICABLE)
        self.assertEqual(receipt.result, OVERALL_UNKNOWN)

        candidate_scope = build_receipt(_payload(
            self.selection,
            scope="candidate_output",
            clause_ids=["clause:source-integrity"],
            case_selection=source_case,
            domains=domains,
            not_applicable_policies=policies,
            driver_verification=_driver(
                executed_case_ids=source_case,
                nonzero_assertions=1,
                observable_results=[],
            ),
            reason="source integrity only",
        ))
        self.assertEqual(candidate_scope.result, OVERALL_UNKNOWN)
        self.assertEqual(candidate_scope.domains[BUSINESS], STATUS_NOT_APPLICABLE)

        elevated_domains = dict(domains)
        elevated_domains[BUSINESS] = STATUS_PASS
        elevated_policies = {domain: policy for domain, policy in policies.items()
                             if domain != BUSINESS}
        self.assert_code(
            "FIXED_SOURCE_SCOPE_VIOLATION",
            lambda: build_receipt(_payload(
                self.selection,
                scope=FIXED_SOURCE_SCOPE,
                case_selection=source_case,
                domains=elevated_domains,
                not_applicable_policies=elevated_policies,
                driver_verification=_driver(
                    executed_case_ids=source_case,
                    nonzero_assertions=1,
                    observable_results=[],
                ),
            )),
        )

    def test_self_reported_accepted_score_status_cannot_construct_pass(self):
        payload = _unknown_payload(self.selection, self_reported={
            "accepted": True,
            "score": 1.0,
            "test_status": STATUS_PASS,
            "test_pass": True,
            "stdout": "PASS",
        })
        receipt = build_receipt(payload)
        self.assertEqual(receipt.result, OVERALL_UNKNOWN)

        for field, value in (
            ("accepted", True),
            ("score", 1.0),
            ("test_status", STATUS_PASS),
            ("test_pass", True),
        ):
            with self.subTest(field=field):
                bad = _unknown_payload(self.selection, **{field: value})
                self.assert_code("SELF_REPORTED_NOT_AUTHORITATIVE",
                                 lambda bad=bad: build_receipt(bad))


class TrustedDriverVerificationTests(ReceiptTestBase):
    def _pass_payload_with_driver(self, driver):
        return _payload(
            self.selection,
            domains={domain: STATUS_PASS for domain in DOMAINS},
            driver_verification=driver,
        )

    def test_pass_requires_complete_trusted_driver_and_exit_zero(self):
        payload = _payload(self.selection, driver_verification=None)
        self.assert_code("PASS_WITHOUT_DRIVER_EVIDENCE",
                         lambda: build_receipt(payload))

        payload = _payload(self.selection,
                           driver_verification=_driver(exit_code=1))
        self.assert_code("DRIVER_EXIT_CODE_NONZERO",
                         lambda: build_receipt(payload))

        payload = _payload(self.selection,
                           driver_verification=_driver(executed_case_ids=[]))
        self.assert_code("NO_EXECUTED_CASES",
                         lambda: build_receipt(payload))

        payload = _payload(
            self.selection,
            driver_verification=_driver(nonzero_assertions=0,
                                        observable_results=[]),
        )
        self.assert_code("NO_OBSERVABLE_RESULT",
                         lambda: build_receipt(payload))

        payload = _payload(
            self.selection,
            driver_verification=_driver(nonzero_assertions=0,
                                        observable_results=["returned:42"]),
        )
        receipt = build_receipt(payload)
        self.assertEqual(receipt.result, OVERALL_PASS)
        self.assertEqual(receipt.driver_verification.observable_results,
                         ("returned:42",))

        for field in DRIVER_VERIFICATION_FIELDS:
            bad_driver = _driver()
            del bad_driver[field]
            with self.subTest(missing_driver_field=field):
                caught = self.assert_code(
                    "MISSING_FIELD",
                    lambda bad_driver=bad_driver: build_receipt(
                        self._pass_payload_with_driver(bad_driver)))
                self.assertEqual(caught.details.get("location"),
                                 "driver_verification")
                self.assertIn(field, caught.details.get("missing", []))

    def test_case_accounting_skips_and_expected_failures(self):
        payload = _payload(
            self.selection,
            driver_verification=_driver(executed_case_ids=["case:other"]),
        )
        self.assert_code("EXECUTED_CASE_NOT_SELECTED",
                         lambda: build_receipt(payload))

        payload = _payload(
            self.selection,
            driver_verification=_driver(
                executed_case_ids=["case:1"],
                skipped_cases=[{
                    "case_id": "case:other",
                    "reason": "expected skip",
                    "expected": True,
                }],
            ),
        )
        self.assert_code("SKIPPED_CASE_NOT_SELECTED",
                         lambda: build_receipt(payload))

        payload = _payload(
            self.selection,
            driver_verification=_driver(executed_case_ids=["case:1"]),
        )
        self.assert_code("CASE_ACCOUNTING_MISMATCH",
                         lambda: build_receipt(payload))

        payload = _payload(
            self.selection,
            driver_verification=_driver(
                executed_case_ids=["case:1"],
                skipped_cases=[{
                    "case_id": "case:2",
                    "reason": "not expected",
                    "expected": False,
                }],
            ),
        )
        self.assert_code("UNEXPECTED_SKIPPED_CASE",
                         lambda: build_receipt(payload))

        payload = _payload(
            self.selection,
            driver_verification=_driver(
                executed_case_ids=["case:1"],
                skipped_cases=[{
                    "case_id": "case:2",
                    "reason": "expected skip",
                    "expected": True,
                }],
            ),
        )
        receipt = build_receipt(payload)
        self.assertEqual(receipt.result, OVERALL_PASS)
        self.assertEqual(len(receipt.driver_verification.skipped_cases), 1)

        payload = _payload(
            self.selection,
            driver_verification=_driver(
                expected_failures=[{
                    "case_id": "case:2",
                    "expected_reason": "expected failure",
                    "observed_reason": "wrong failure",
                    "matched": False,
                }],
            ),
        )
        self.assert_code("EXPECTED_FAILURE_MISMATCH",
                         lambda: build_receipt(payload))

        payload = _payload(
            self.selection,
            driver_verification=_driver(
                expected_failures=[{
                    "case_id": "case:2",
                    "expected_reason": "expected failure",
                    "observed_reason": "expected failure",
                    "matched": True,
                }],
            ),
        )
        receipt = build_receipt(payload)
        self.assertEqual(receipt.result, OVERALL_PASS)
        self.assertEqual(len(receipt.driver_verification.expected_failures), 1)

    def test_printed_pass_text_is_never_evidence(self):
        payload = _unknown_payload(
            self.selection,
            self_reported={"stdout": "PASS", "test_status": STATUS_PASS,
                           "accepted": True},
        )
        receipt = build_receipt(payload)
        self.assertEqual(receipt.result, OVERALL_UNKNOWN)

        payload = _payload(
            self.selection,
            driver_verification=None,
            self_reported={"stdout": "PASS", "test_status": STATUS_PASS},
        )
        self.assert_code("PASS_WITHOUT_DRIVER_EVIDENCE",
                         lambda: build_receipt(payload))

        payload = _payload(
            self.selection,
            driver_verification=_driver(exit_code=1),
            self_reported={"stdout": "PASS"},
        )
        self.assert_code("DRIVER_EXIT_CODE_NONZERO",
                         lambda: build_receipt(payload))

        payload = _payload(
            self.selection,
            driver_verification=_driver(executed_case_ids=["case:1"]),
            self_reported={"stdout": "PASS", "accepted": True},
        )
        self.assert_code("CASE_ACCOUNTING_MISMATCH",
                         lambda: build_receipt(payload))


class AttributionAndComparisonTests(ReceiptTestBase):
    def test_baseline_failed_is_unknown_not_business_fail_or_pass(self):
        payload = _payload(
            self.selection,
            execution_status=EXECUTION_BASELINE_FAILED,
            domains={domain: STATUS_UNKNOWN for domain in DOMAINS},
            driver_verification=None,
            reason="baseline failed before candidate verification",
        )
        receipt = build_receipt(payload)
        self.assertEqual(receipt.result, OVERALL_UNKNOWN)

        for status in (STATUS_PASS, STATUS_FAIL):
            bad = copy.deepcopy(payload)
            bad["domains"][BUSINESS] = status
            with self.subTest(business_status=status):
                self.assert_code("ATTRIBUTION_VIOLATION",
                                 lambda bad=bad: build_receipt(bad))

    def test_no_cases_selected_is_unknown_gap(self):
        payload = _payload(
            self.selection,
            execution_status=EXECUTION_NO_CASES_SELECTED,
            case_selection=[],
            domains={domain: STATUS_UNKNOWN for domain in DOMAINS},
            driver_verification=None,
            reason="no tests selected",
        )
        receipt = build_receipt(payload)
        self.assertEqual(receipt.result, OVERALL_UNKNOWN)
        self.assertEqual(receipt.case_selection, ())

        for status in (STATUS_PASS, STATUS_FAIL):
            bad = copy.deepcopy(payload)
            bad["domains"][BUSINESS] = status
            with self.subTest(business_status=status):
                self.assert_code("ATTRIBUTION_VIOLATION",
                                 lambda bad=bad: build_receipt(bad))

        nonempty = _payload(
            self.selection,
            execution_status=EXECUTION_NO_CASES_SELECTED,
            case_selection=["case:1"],
            domains={domain: STATUS_UNKNOWN for domain in DOMAINS},
            driver_verification=None,
        )
        self.assert_code("NO_CASES_SELECTED_WITH_CASES",
                         lambda: build_receipt(nonempty))

        empty_completed = _payload(
            self.selection,
            execution_status=EXECUTION_COMPLETED,
            case_selection=[],
            domains={domain: STATUS_UNKNOWN for domain in DOMAINS},
            driver_verification=None,
        )
        self.assert_code("EMPTY_CASE_SELECTION",
                         lambda: build_receipt(empty_completed))

    def test_timeout_attribution_and_infrastructure_exclusion(self):
        unresolved = _payload(
            self.selection,
            execution_status=EXECUTION_TIMEOUT,
            infrastructure_excluded=False,
            domains={domain: STATUS_UNKNOWN for domain in DOMAINS},
            driver_verification=None,
            reason="timeout; infrastructure not excluded",
        )
        receipt = build_receipt(unresolved)
        self.assertEqual(receipt.result, OVERALL_UNKNOWN)

        for status in (STATUS_PASS, STATUS_FAIL):
            bad = copy.deepcopy(unresolved)
            bad["domains"][BUSINESS] = status
            with self.subTest(unresolved_business_status=status):
                self.assert_code("ATTRIBUTION_VIOLATION",
                                 lambda bad=bad: build_receipt(bad))

        domains = {domain: STATUS_NOT_APPLICABLE for domain in DOMAINS}
        domains[BUSINESS] = STATUS_FAIL
        policies = {domain: "policy:not-required" for domain in DOMAINS
                    if domain != BUSINESS}
        excluded = _payload(
            self.selection,
            execution_status=EXECUTION_TIMEOUT,
            infrastructure_excluded=True,
            domains=domains,
            not_applicable_policies=policies,
            driver_verification=None,
            reason="candidate timeout after infrastructure exclusion",
        )
        receipt = build_receipt(excluded)
        self.assertEqual(receipt.result, OVERALL_FAIL)

        # Even if all domains are PASS, a TIMEOUT receipt is never overall PASS.
        all_pass = build_receipt(_payload(
            self.selection,
            execution_status=EXECUTION_TIMEOUT,
            infrastructure_excluded=True,
        ))
        self.assertEqual(all_pass.result, OVERALL_UNKNOWN)

        for status_name in (EXECUTION_INFRASTRUCTURE_ERROR,
                            EXECUTION_DRIVER_ERROR,
                            EXECUTION_NOT_RUN):
            payload = _unknown_payload(
                self.selection,
                execution_status=status_name,
                reason="harness gap",
            )
            with self.subTest(execution_status=status_name):
                self.assertEqual(build_receipt(payload).result, OVERALL_UNKNOWN)
                bad = copy.deepcopy(payload)
                bad["domains"][BUSINESS] = STATUS_FAIL
                self.assert_code("ATTRIBUTION_VIOLATION",
                                 lambda bad=bad: build_receipt(bad))

    def _comparison_pair(self, *, control_result=OVERALL_PASS,
                         candidate_result=OVERALL_PASS):
        control_payload = _payload(
            self.selection,
            subject=_subject(candidate="cand:control", patch_digest="1" * 64),
        )
        if control_result == OVERALL_UNKNOWN:
            control_payload = _unknown_payload(
                self.selection,
                subject=_subject(candidate="cand:control", patch_digest="1" * 64),
            )
        elif control_result == OVERALL_FAIL:
            control_payload = _fail_payload(
                self.selection,
                subject=_subject(candidate="cand:control", patch_digest="1" * 64),
            )

        candidate_payload = _payload(
            self.selection,
            subject=_subject(candidate="cand:candidate", patch_digest="2" * 64),
        )
        if candidate_result == OVERALL_UNKNOWN:
            candidate_payload = _unknown_payload(
                self.selection,
                subject=_subject(candidate="cand:candidate", patch_digest="2" * 64),
            )
        elif candidate_result == OVERALL_FAIL:
            candidate_payload = _fail_payload(
                self.selection,
                subject=_subject(candidate="cand:candidate", patch_digest="2" * 64),
            )
        return build_receipt(control_payload), build_receipt(candidate_payload)

    def test_comparison_evidence_binds_both_sides_and_rejects_wrong_side(self):
        control, candidate = self._comparison_pair()
        criterion = {
            "criterion_id": "criterion:1",
            "criterion_digest": "c" * 64,
            "reproducible": True,
        }
        evidence = make_comparison_evidence(control, candidate, criterion)
        self.assertIsInstance(evidence, ComparisonEvidence)
        self.assertEqual(evidence.control.side, "control")
        self.assertEqual(evidence.control.candidate, "cand:control")
        self.assertEqual(evidence.control.patch_digest, "1" * 64)
        self.assertEqual(evidence.control.receipt_digest, control.receipt_digest)
        self.assertEqual(evidence.candidate.side, "candidate")
        self.assertEqual(evidence.candidate.candidate, "cand:candidate")
        self.assertEqual(evidence.candidate.patch_digest, "2" * 64)
        self.assertEqual(evidence.candidate.receipt_digest,
                         candidate.receipt_digest)

        self.assertIsNone(validate_comparison(control, candidate, evidence))

        with self.assertRaises(FrozenInstanceError):
            evidence.control.candidate = "cand:forged"
        with self.assertRaises(FrozenInstanceError):
            evidence.criterion.reproducible = False

        # Swapping receipts must reject as wrong-side evidence.
        self.assert_code("WRONG_SIDE_SUBJECT",
                         lambda: validate_comparison(candidate, control, evidence))

        # Moving candidate data into the control slot must reject.
        wrong_side = replace(
            evidence,
            control=replace(
                evidence.control,
                candidate=candidate.subject.candidate,
                patch_digest=candidate.subject.patch_digest,
                subject_digest=digest(candidate.subject.to_dict()),
                receipt_digest=candidate.receipt_digest,
                result=candidate.result,
            ),
        )
        caught = self.assert_code(
            "WRONG_SIDE_SUBJECT",
            lambda: validate_comparison(control, candidate, wrong_side))
        self.assertEqual(caught.details.get("side"), "control")
        self.assertIs(caught.details.get("looks_like_other_side"), True)

        self.assert_code("MISSING_COMPARISON_SIDE",
                         lambda: make_comparison_evidence(control, None, criterion))
        self.assert_code("COMPARISON_SIDE_IDENTICAL",
                         lambda: make_comparison_evidence(control, control, criterion))

    def test_single_side_pass_and_unpaired_unknown_cannot_elevate_comparison(self):
        control, candidate_unknown = self._comparison_pair(
            control_result=OVERALL_PASS, candidate_result=OVERALL_UNKNOWN)
        criterion = {
            "criterion_id": "criterion:1",
            "criterion_digest": "c" * 64,
            "reproducible": True,
        }
        evidence = make_comparison_evidence(control, candidate_unknown, criterion)
        self.assertEqual(
            derive_comparison_result(control, candidate_unknown, evidence),
            OVERALL_UNKNOWN)
        self.assert_code(
            "COMPARISON_PASS_OVERCLAIM",
            lambda: validate_comparison_conclusion(
                control, candidate_unknown, evidence, OVERALL_PASS))
        self.assertIsNone(validate_comparison_conclusion(
            control, candidate_unknown, evidence, OVERALL_UNKNOWN))

        control_pass, candidate_pass = self._comparison_pair()
        no_criterion = make_comparison_evidence(control_pass, candidate_pass, None)
        self.assertEqual(
            derive_comparison_result(control_pass, candidate_pass, no_criterion),
            OVERALL_UNKNOWN)
        self.assert_code(
            "COMPARISON_PASS_OVERCLAIM",
            lambda: validate_comparison_conclusion(
                control_pass, candidate_pass, no_criterion, OVERALL_PASS))

        not_reproducible = make_comparison_evidence(
            control_pass, candidate_pass,
            {"criterion_id": "criterion:1", "criterion_digest": "c" * 64,
             "reproducible": False})
        self.assertEqual(
            derive_comparison_result(control_pass, candidate_pass,
                                     not_reproducible),
            OVERALL_UNKNOWN)

        reproducible = make_comparison_evidence(control_pass, candidate_pass,
                                                criterion)
        self.assertEqual(
            derive_comparison_result(control_pass, candidate_pass, reproducible),
            OVERALL_PASS)
        self.assertIsNone(validate_comparison_conclusion(
            control_pass, candidate_pass, reproducible, OVERALL_PASS))

        control_pass2, candidate_fail = self._comparison_pair(
            control_result=OVERALL_PASS, candidate_result=OVERALL_FAIL)
        evidence_fail = make_comparison_evidence(
            control_pass2, candidate_fail, criterion)
        self.assertEqual(
            derive_comparison_result(control_pass2, candidate_fail,
                                     evidence_fail),
            OVERALL_FAIL)
        self.assert_code(
            "COMPARISON_PASS_OVERCLAIM",
            lambda: validate_comparison_conclusion(
                control_pass2, candidate_fail, evidence_fail, OVERALL_PASS))

    def test_environment_profile_build_scope_versions_mismatch_rejected(self):
        control, candidate = self._comparison_pair()
        evidence = make_comparison_evidence(
            control, candidate,
            {"criterion_id": "criterion:1", "criterion_digest": "c" * 64,
             "reproducible": True})

        bad_env = build_receipt(_payload(
            self.selection,
            subject=_subject(candidate="cand:candidate", patch_digest="2" * 64),
            environment={"environment_digest": "f" * 64,
                         "isolation": "isolated_workspace"},
        ))
        caught = self.assert_code(
            "ENVIRONMENT_MISMATCH",
            lambda: validate_comparison(control, bad_env, evidence))
        self.assertIn("control_environment", caught.details)
        self.assertIn("candidate_environment", caught.details)
        self.assert_code(
            "ENVIRONMENT_MISMATCH",
            lambda: make_comparison_evidence(control, bad_env, None))

        other_selection = _make_other_build_selection()
        other_profile = profile_build_from_selection(other_selection)
        bad_profile = build_receipt(_payload(
            other_selection,
            subject=_subject(candidate="cand:candidate", patch_digest="2" * 64),
            profile_build=other_profile.to_dict(),
            profile_build_digest=profile_build_digest_of(other_profile),
        ))
        self.assert_code(
            "PROFILE_BUILD_MISMATCH",
            lambda: validate_comparison(control, bad_profile, evidence))

        bad_scope = build_receipt(_payload(
            self.selection,
            subject=_subject(candidate="cand:candidate", patch_digest="2" * 64),
            scope="other_scope",
        ))
        self.assert_code(
            "COMPARISON_SCOPE_MISMATCH",
            lambda: validate_comparison(control, bad_scope, evidence))

        bad_versions = build_receipt(_payload(
            self.selection,
            subject=_subject(candidate="cand:candidate", patch_digest="2" * 64),
            versions={
                "verifier": "verifier/2",
                "suite": "suite/1",
                "observer": "observer/1",
                "driver": "trusted-driver/1.0",
            },
        ))
        self.assert_code(
            "COMPARISON_VERSION_MISMATCH",
            lambda: validate_comparison(control, bad_versions, evidence))


def _make_other_build_selection():
    description = python_profile_description()
    registry = Registry()
    register_python_profile(registry)
    snapshot = {
        "repo": "repo:fixture",
        "commit": "c" * 40,
        "blobs": {"pkg/a.py": "b" * 64},
        "build_targets": {
            "pkg-other": {
                "paths": ["pkg/a.py"],
                "profile_id": description.profile_id,
                "revision": description.revision,
                "language": description.language,
                "language_version": description.language_version,
                "toolchain_version": "CPython 3.12.16",
                "dependency_digest": "d" * 64,
                "build_digest": "2" * 64,
                "rules_digest": description.rules_digest,
                "scope_ref": "scope:pkg-other",
                "build_ref": "manifest:pkg-other",
                "evidence_refs": ["manifest:pkg-other", "lock:pkg-other"],
            },
        },
    }
    return select_python(registry, snapshot, "pkg/a.py", "pkg-other")


def _fail_payload(selection, **overrides):
    domains = {domain: STATUS_NOT_APPLICABLE for domain in DOMAINS}
    domains[BUSINESS] = STATUS_FAIL
    policies = {domain: "policy:not-required" for domain in DOMAINS
                if domain != BUSINESS}
    value = _payload(
        selection,
        domains=domains,
        not_applicable_policies=policies,
        driver_verification=None,
        reason="business failed",
    )
    value.update(overrides)
    return value


if __name__ == "__main__":
    unittest.main()
