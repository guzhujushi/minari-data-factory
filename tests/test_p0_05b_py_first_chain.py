"""Offline deterministic tests for P0-05b Python first-chain integration.

Covers completion and repair positive paths, PY1-PY6 error variants, removed
evidence PENDING with handoff obligations preserved, non-Python/forged profile
rejection, leakage and training/validation isolation rejection, continuation
and repair criterion isolation, policy flag immutability, and unknown chain/
evidence rejection. No network, teacher/model call, ``.env`` read, or skip.
"""
from __future__ import annotations

import copy
import json
import unittest
from dataclasses import replace
from pathlib import Path

from data_factory import py1_6_acceptance as p16
from data_factory import py_first_chain as fc
from data_factory.language_adapters.python import (
    LANGUAGE,
    python_profile_description,
    register_python_profile,
    select_python,
)
from data_factory.profile_binding import BINDING_FIELD, BINDING_FIELDS, bind_row
from data_factory.profile_registry import Registry

ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = "pkg/fixture_code.py"
BUILD_TARGET = "pkg-test"
REPO_ID = "local:py-first-chain-fixture"
REPO_SOURCE = (
    "def fixture_value(x):\n"
    "    \"\"\"Return x plus one for local fixture verification.\"\"\"\n"
    "    return x + 1\n"
    "\n"
    "def fixture_caller(x):\n"
    "    \"\"\"Call the fixture helper.\"\"\"\n"
    "    return fixture_value(x)\n"
)
REPO_TARGET = "    return x + 1\n"
GROUP_TRAIN = "a" * 64
GROUP_VALIDATION = "b" * 64

PY_VARIANT_VIOLATIONS = {
    ("PY1", "variant_arbitrary_precision"): ("overflow_at_max", "reject_bool_operand"),
    ("PY2", "variant_get_merge"): ("explicit_null",),
    ("PY2", "variant_or_merge"): ("explicit_null", "zero_value"),
    ("PY3", "variant_local_reassign"): ("alias_sees_removed",),
    ("PY4", "variant_eager_list"): ("result", "pull_count"),
    ("PY5", "variant_success_path_only"): ("failure_close_count",),
    ("PY6", "variant_new_object"): (
        "alpha_default_is_module_sentinel",
        "beta_default_is_module_sentinel",
        "alpha_miss_returns_alpha_sentinel",
        "beta_miss_returns_beta_sentinel",
        "default_stable_across_calls",
    ),
    ("PY6", "variant_wrong_import"): (
        "beta_default_is_module_sentinel",
        "beta_miss_returns_beta_sentinel",
    ),
}


def make_snapshot(description, **overrides):
    row = {
        "paths": [PROFILE_PATH],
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
    }
    row.update(overrides)
    return {
        "repo": "repo:fixture",
        "commit": "c" * 40,
        "blobs": {PROFILE_PATH: "b" * 64},
        "build_targets": {BUILD_TARGET: row},
    }


def make_candidate(description, *, snapshot=None, criteria=None):
    return {
        "criteria": copy.deepcopy(criteria) if criteria is not None else {
            "continuation": {"kind": "callable-contract", "caller": "fixture_caller"},
            "repair": {"kind": "parent-reproduces-failure", "parent": "fixture:parent"},
        },
        "profile": {
            "snapshot": snapshot if snapshot is not None else make_snapshot(description),
            "target_path": PROFILE_PATH,
            "build_target": BUILD_TARGET,
            "row": {"record_id": "row:fixture"},
        },
        "py": {},
        "repo": {
            "repo": REPO_ID,
            "path": PROFILE_PATH,
            "symbol": "fixture_value",
            "source": REPO_SOURCE,
        },
        "leakage": {
            "records": [
                {
                    "record_id": "train:peer",
                    "split": "train",
                    "source_group_id": GROUP_TRAIN,
                    "supervision_key": "task:train-peer",
                },
                {
                    "record_id": "validation:current",
                    "split": "validation",
                    "source_group_id": GROUP_VALIDATION,
                    "supervision_key": "task:validation-current",
                    "current": True,
                },
            ],
        },
    }


class FirstChainBase(unittest.TestCase):
    def setUp(self):
        self.description = python_profile_description()

    def gate_map(self, decision):
        self.assertEqual([gate.gate for gate in decision.gates], list(fc.GATE_ORDER))
        return {gate.gate: gate for gate in decision.gates}

    def assert_no_flip(self, decision):
        self.assertIs(decision.training_eligible, False)
        self.assertIs(decision.formal_export_enabled, False)
        payload = decision.to_dict()
        self.assertIs(payload["training_eligible"], False)
        self.assertIs(payload["formal_export_enabled"], False)
        json.dumps(payload, sort_keys=True, ensure_ascii=False)

    def assert_rejected_gate(self, decision, gate_name, code):
        gates = self.gate_map(decision)
        self.assertEqual(decision.terminal, fc.REJECT)
        self.assertEqual(gates[gate_name].status, fc.REJECT)
        self.assertEqual(gates[gate_name].code, code)
        self.assert_no_flip(decision)
        return gates[gate_name]


class PositiveChainTests(FirstChainBase):
    def test_completion_positive_passes_all_gates(self):
        decision = fc.run_completion_chain(make_candidate(self.description))
        self.assertEqual(decision.chain, fc.COMPLETION)
        self.assertEqual(decision.terminal, fc.PASS)
        self.assertEqual(decision.reasons, ())
        self.assertEqual(decision.handoff_obligations, ())
        gates = self.gate_map(decision)
        self.assertEqual(
            [gate.status for gate in decision.gates],
            [fc.PASS] * len(fc.GATE_ORDER))
        self.assertEqual(gates["profile_binding"].code, "PROFILE_BOUND")
        self.assertEqual(gates["chain_criterion"].code,
                         "CONTINUATION_CRITERION_PRESENT")
        self.assertEqual(gates["py1_6_acceptance"].code, "PY1_6_ACCEPTED")
        self.assertEqual(gates["real_repo_validation"].code, "REAL_REPO_VERIFIED")
        self.assertEqual(gates["leakage_isolation"].code, "LEAKAGE_ISOLATION_CLEAR")
        self.assertEqual(gates["production_policy"].code, "PRODUCTION_CLOSED")
        self.assertEqual(decision.profile["language"], LANGUAGE)
        self.assertEqual(decision.profile["profile_id"], self.description.profile_id)
        self.assertEqual(decision.profile["revision"], self.description.revision)
        self.assertEqual(decision.profile["rules_digest"],
                         self.description.rules_digest)
        self.assertEqual(decision.profile["build_digest"], "1" * 64)
        self.assertTrue(decision.profile["profile_ref"].startswith("p"))
        self.assertEqual(set(decision.profile["binding"]), set(BINDING_FIELDS))
        self.assertIs(decision.profile["training_eligible"], False)
        self.assertIs(gates["real_repo_validation"].details["consistent"], True)
        self.assertIs(gates["real_repo_validation"].details["raw_bytes_match_text"], True)
        self.assertEqual(len(gates["real_repo_validation"].details["target_sha256"]), 64)
        self.assertIs(gates["leakage_isolation"].details["answer_leak"], False)
        self.assertEqual(gates["leakage_isolation"].details["splits"],
                         ["train", "validation"])
        self.assertEqual(gates["leakage_isolation"].details["isolation_records"], 2)
        self.assertEqual(gates["production_policy"].details["policy_code"],
                         "PRODUCTION_CLOSED")
        self.assertIs(gates["production_policy"].details["accepted"], False)
        self.assertIsNone(gates["production_policy"].details["manifest"])
        self.assert_no_flip(decision)

    def test_repair_positive_passes_all_gates_without_continuation_criterion(self):
        candidate = make_candidate(
            self.description, criteria={"repair": {"kind": "parent-failure"}})
        decision = fc.run_repair_chain(candidate)
        self.assertEqual(decision.chain, fc.REPAIR)
        self.assertEqual(decision.terminal, fc.PASS)
        gates = self.gate_map(decision)
        self.assertEqual(gates["chain_criterion"].code, "REPAIR_CRITERION_PRESENT")
        self.assertEqual([gate.status for gate in decision.gates],
                         [fc.PASS] * len(fc.GATE_ORDER))
        self.assertEqual(gates["py1_6_acceptance"].code, "PY1_6_ACCEPTED")
        self.assertEqual(gates["production_policy"].code, "PRODUCTION_CLOSED")
        self.assert_no_flip(decision)
        via_run_chain = fc.run_chain(fc.REPAIR, candidate)
        self.assertEqual(via_run_chain.terminal, decision.terminal)
        self.assertEqual([g.code for g in via_run_chain.gates],
                         [g.code for g in decision.gates])

    def test_decision_record_is_deterministic_and_json_serializable(self):
        first = fc.run_completion_chain(make_candidate(self.description))
        second = fc.run_completion_chain(make_candidate(self.description))
        self.assertEqual(first.terminal, second.terminal)
        self.assertEqual([g.to_dict() for g in first.gates],
                         [g.to_dict() for g in second.gates])
        payload = first.to_dict()
        self.assertEqual(payload["chain"], "completion")
        self.assertEqual(payload["terminal"], "PASS")
        self.assertEqual(set(payload), {
            "schema_version", "chain", "profile", "gates", "terminal",
            "reasons", "handoff_obligations", "training_eligible",
            "formal_export_enabled",
        })
        for gate in payload["gates"]:
            self.assertEqual(set(gate), {"gate", "status", "code", "reason", "details"})
        self.assertIs(payload["training_eligible"], False)
        self.assertIs(payload["formal_export_enabled"], False)


class PyAcceptanceGateTests(FirstChainBase):
    def test_all_py_error_variants_rejected_by_both_first_chains(self):
        expected_pairs = {
            (case_id, key)
            for case_id in p16.CASE_ORDER
            for key in p16.case_spec(case_id).variant_keys
        }
        self.assertEqual(expected_pairs, set(PY_VARIANT_VIOLATIONS))
        runners = (
            (fc.COMPLETION, fc.run_completion_chain),
            (fc.REPAIR, fc.run_repair_chain),
        )
        for chain_name, runner in runners:
            for case_id in p16.CASE_ORDER:
                for key in p16.case_spec(case_id).variant_keys:
                    with self.subTest(chain=chain_name, case=case_id, variant=key):
                        candidate = make_candidate(self.description)
                        candidate["py"] = {"candidate_keys": {case_id: key}}
                        decision = runner(candidate)
                        gate = self.assert_rejected_gate(
                            decision, "py1_6_acceptance",
                            "PY1_6_VARIANT_REJECTED")
                        self.assertEqual(gate.details["case_id"], case_id)
                        self.assertEqual(gate.details["candidate_key"], key)
                        self.assertEqual(
                            gate.details["violations"],
                            list(PY_VARIANT_VIOLATIONS[(case_id, key)]))
                        gates = self.gate_map(decision)
                        self.assertEqual(gates["real_repo_validation"].status,
                                         fc.NOT_RUN)

    def test_removed_evidence_pending_preserves_handoff_obligations(self):
        for case_id in p16.CASE_ORDER:
            spec = p16.case_spec(case_id)
            with self.subTest(case=case_id):
                candidate = make_candidate(self.description)
                candidate["py"] = {
                    "removed_evidence": {case_id: [spec.evidence.name]}}
                decision = fc.run_completion_chain(candidate)
                self.assertEqual(decision.terminal, fc.PENDING)
                gates = self.gate_map(decision)
                gate = gates["py1_6_acceptance"]
                self.assertEqual(gate.status, fc.PENDING)
                self.assertEqual(gate.code, "PY_EVIDENCE_REMOVED")
                self.assertEqual(gate.details["pending_cases"], [case_id])
                self.assertEqual(gate.details["removed_evidence"],
                                 {case_id: [spec.evidence.name]})
                self.assertEqual(gate.details["handoff_obligations"],
                                 list(spec.handoff_obligations))
                self.assertEqual(decision.handoff_obligations,
                                 spec.handoff_obligations)
                self.assertEqual(decision.reasons, (
                    "py1_6_acceptance:PY_EVIDENCE_REMOVED:"
                    "designated PY evidence removed; explicit PENDING",))
                self.assertEqual(gates["real_repo_validation"].status, fc.NOT_RUN)
                self.assertEqual(gates["production_policy"].status, fc.NOT_RUN)
                self.assert_no_flip(decision)

    def test_repair_chain_removed_evidence_also_preserves_obligations(self):
        candidate = make_candidate(self.description)
        candidate["py"] = {"removed_evidence": {"PY2": ["null-value-policy"]}}
        decision = fc.run_repair_chain(candidate)
        self.assertEqual(decision.terminal, fc.PENDING)
        self.assertEqual(decision.handoff_obligations, ("保留哨兵语义",))
        gate = self.gate_map(decision)["py1_6_acceptance"]
        self.assertEqual(gate.status, fc.PENDING)
        self.assertEqual(gate.code, "PY_EVIDENCE_REMOVED")

    def test_unknown_evidence_and_unknown_case_rejected_without_guessing(self):
        candidate = make_candidate(self.description)
        candidate["py"] = {"removed_evidence": {"PY1": ["bogus-evidence"]}}
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "py1_6_acceptance", "UNKNOWN_EVIDENCE")
        self.assertEqual(gate.details["case_id"], "PY1")
        self.assertEqual(gate.details["unknown_evidence"], ["bogus-evidence"])
        self.assertEqual(decision.handoff_obligations, ())
        self.assertEqual(gate.details.get("handoff_obligations", []), [])
        self.assertEqual(self.gate_map(decision)["real_repo_validation"].status,
                         fc.NOT_RUN)

        candidate = make_candidate(self.description)
        candidate["py"] = {"removed_evidence": {"PY99": ["value-range"]}}
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "py1_6_acceptance", "UNKNOWN_CASE")
        self.assertEqual(gate.details["unknown_cases"], ["PY99"])
        self.assertEqual(decision.handoff_obligations, ())

        candidate = make_candidate(self.description)
        candidate["py"] = {"candidate_keys": {"PY1": "no-such-candidate"}}
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "py1_6_acceptance", "UNKNOWN_PY_CANDIDATE")
        self.assertEqual(gate.details["case_id"], "PY1")
        self.assertEqual(gate.details["candidate_key"], "no-such-candidate")
        self.assertEqual(decision.handoff_obligations, ())

    def test_supplied_observation_is_assessed_directly(self):
        bad_observation = {
            "overflow_at_max": {"ok": 2147483648},
            "reject_bool_operand": {"ok": 2},
            "within_range": {"ok": 2147483647},
        }
        candidate = make_candidate(self.description)
        candidate["py"] = {"observations": {"PY1": bad_observation}}
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "py1_6_acceptance", "PY1_6_VARIANT_REJECTED")
        self.assertEqual(gate.details["source"], "observation")
        self.assertEqual(gate.details["violations"],
                         ["overflow_at_max", "reject_bool_operand"])

        good_observation = {
            "overflow_at_max": {
                "err": "OverflowError:受检加法溢出: 2147483647 + 1 = 2147483648"},
            "reject_bool_operand": {
                "err": "TypeError:精确整型装载：bool 与非 int 均拒绝"},
            "within_range": {"ok": 2147483647},
        }
        candidate = make_candidate(self.description)
        candidate["py"] = {"observations": {"PY1": good_observation}}
        decision = fc.run_completion_chain(candidate)
        self.assertEqual(decision.terminal, fc.PASS)
        self.assertEqual(self.gate_map(decision)["py1_6_acceptance"].code,
                         "PY1_6_ACCEPTED")

    def test_malformed_observation_missing_probe_is_rejected(self):
        candidate = make_candidate(self.description)
        candidate["py"] = {"observations": {"PY1": {"within_range": {"ok": 1}}}}
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "py1_6_acceptance", "PY1_6_ACCEPTANCE_ERROR")
        self.assertEqual(gate.details["case_id"], "PY1")
        self.assertEqual(decision.handoff_obligations, ())


class ProfileIdentityGateTests(FirstChainBase):
    def test_non_python_profile_rejected_with_p0_02_code(self):
        snapshot = make_snapshot(
            self.description, language="Go", language_version="1.22",
            profile_id="go-1.22", toolchain_version="go1.22.5",
            rules_digest="9" * 64)
        candidate = make_candidate(self.description, snapshot=snapshot)
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "profile_binding", "LANGUAGE_CONFLICT")
        self.assertEqual(gate.details["requested_language"], "Python")
        self.assertEqual(gate.details["repository_language"], "Go")
        self.assertEqual(decision.profile["language"], "Go")
        self.assertEqual(decision.profile["profile_id"], "go-1.22")
        gates = self.gate_map(decision)
        self.assertEqual(gates["chain_criterion"].status, fc.NOT_RUN)
        self.assertEqual(gates["production_policy"].status, fc.NOT_RUN)

    def test_forged_profile_identity_and_evidence_rejected(self):
        snapshot = make_snapshot(self.description, revision=self.description.revision + 1)
        decision = fc.run_completion_chain(
            make_candidate(self.description, snapshot=snapshot))
        gate = self.assert_rejected_gate(
            decision, "profile_binding", "UNREGISTERED_PROFILE")
        self.assertEqual(gate.details["profile_id"], self.description.profile_id)
        self.assertEqual(gate.details["revision"], self.description.revision + 1)

        snapshot = make_snapshot(self.description, rules_digest="f" * 64)
        decision = fc.run_completion_chain(
            make_candidate(self.description, snapshot=snapshot))
        gate = self.assert_rejected_gate(
            decision, "profile_binding", "PROFILE_MISMATCH")
        self.assertEqual(gate.details["field"], "rules_digest")
        self.assertEqual(gate.details["registered"], self.description.rules_digest)
        self.assertEqual(gate.details["repository"], "f" * 64)

    def test_forged_row_binding_and_supplied_selection_rejected(self):
        registry = Registry()
        register_python_profile(registry)
        selection = select_python(
            registry, make_snapshot(self.description), PROFILE_PATH, BUILD_TARGET)
        bound = bind_row({"record_id": "row:forged"}, selection)
        bound[BINDING_FIELD]["profile_ref"] = "pForged"
        candidate = make_candidate(self.description)
        candidate["profile"]["row"] = bound
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "profile_binding", "BINDING_CONFLICT")
        self.assertEqual(gate.details["field"], "profile_ref")

        candidate = make_candidate(self.description)
        candidate["profile"]["selection"] = replace(
            selection, language_version="3.12.16")
        decision = fc.run_completion_chain(candidate)
        self.assert_rejected_gate(
            decision, "profile_binding", "PROFILE_BINDING_MISMATCH")


class LeakageIsolationGateTests(FirstChainBase):
    def test_answer_leak_in_nested_prompt_context_rejected(self):
        candidate = make_candidate(self.description)
        candidate["leakage"]["target"] = REPO_TARGET
        candidate["leakage"]["context"] = {
            "prompt": ["safe", {"nested": "before\n" + REPO_TARGET + "after"}],
        }
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "leakage_isolation", "ANSWER_LEAK")
        self.assertEqual(gate.details["context_index"], 0)
        self.assertEqual(len(gate.details["target_sha256"]), 64)
        self.assertEqual(self.gate_map(decision)["production_policy"].status,
                         fc.NOT_RUN)

        candidate = make_candidate(self.description)
        candidate["leakage"]["target"] = "return x + 999\n"
        decision = fc.run_completion_chain(candidate)
        self.assert_rejected_gate(
            decision, "leakage_isolation", "EVIDENCE_BINDING_MISMATCH")

    def test_training_validation_source_group_conflict_rejected(self):
        candidate = make_candidate(self.description)
        candidate["leakage"]["records"][0]["source_group_id"] = "c" * 64
        candidate["leakage"]["records"][1]["source_group_id"] = "c" * 64
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "leakage_isolation", "ISOLATION_CONFLICT")
        self.assertEqual(gate.details["isolation_code"], "same_source_cross_set")
        self.assertEqual(self.gate_map(decision)["production_policy"].status,
                         fc.NOT_RUN)

    def test_training_validation_shared_supervision_key_rejected(self):
        candidate = make_candidate(self.description)
        candidate["leakage"]["records"][0]["supervision_key"] = "task:shared"
        candidate["leakage"]["records"][1]["supervision_key"] = "task:shared"
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "leakage_isolation", "ISOLATION_CONFLICT")
        self.assertEqual(gate.details["conflicts"], [{
            "field": "supervision_key",
            "value": "task:shared",
            "splits": ["train", "validation"],
        }])

    def test_binding_inconsistency_rejected(self):
        candidate = make_candidate(self.description)
        candidate["leakage"]["records"][1]["binding"] = {
            "target_sha256": "0" * 64}
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "leakage_isolation", "EVIDENCE_BINDING_MISMATCH")
        self.assertEqual(gate.details["index"], 1)
        self.assertEqual(gate.details["field"], "target_sha256")

    def test_contamination_exclusion_match_rejected(self):
        candidate = make_candidate(self.description)
        candidate["leakage"]["provenance"] = {"repo": "click"}
        decision = fc.run_completion_chain(candidate)
        gate = self.assert_rejected_gate(
            decision, "leakage_isolation", "EXCLUSION_MATCH")
        self.assertEqual(gate.details["matches"], ["click"])
        self.assertEqual(len(gate.details["exclusion_sha256"]), 64)
        self.assertIs(gate.details["matches"] != [], True)


class ChainCriterionIsolationTests(FirstChainBase):
    def test_missing_continuation_only_suspends_completion(self):
        candidate = make_candidate(
            self.description, criteria={"repair": {"kind": "parent-failure"}})
        completion = fc.run_completion_chain(candidate)
        self.assertEqual(completion.terminal, fc.PENDING)
        gates = self.gate_map(completion)
        self.assertEqual(gates["chain_criterion"].status, fc.PENDING)
        self.assertEqual(gates["chain_criterion"].code,
                         "CONTINUATION_CRITERION_MISSING")
        self.assertEqual(gates["py1_6_acceptance"].status, fc.NOT_RUN)
        self.assertEqual(gates["real_repo_validation"].status, fc.NOT_RUN)
        self.assertEqual(gates["production_policy"].status, fc.NOT_RUN)
        self.assert_no_flip(completion)

        repair = fc.run_repair_chain(candidate)
        self.assertEqual(repair.terminal, fc.PASS)
        repair_gates = self.gate_map(repair)
        self.assertEqual(repair_gates["chain_criterion"].code,
                         "REPAIR_CRITERION_PRESENT")
        self.assertEqual([gate.status for gate in repair.gates],
                         [fc.PASS] * len(fc.GATE_ORDER))
        self.assert_no_flip(repair)

    def test_missing_repair_only_suspends_repair(self):
        candidate = make_candidate(
            self.description,
            criteria={"continuation": {"kind": "callable-contract"}})
        repair = fc.run_repair_chain(candidate)
        self.assertEqual(repair.terminal, fc.PENDING)
        gates = self.gate_map(repair)
        self.assertEqual(gates["chain_criterion"].status, fc.PENDING)
        self.assertEqual(gates["chain_criterion"].code, "REPAIR_CRITERION_MISSING")
        self.assertEqual(gates["py1_6_acceptance"].status, fc.NOT_RUN)
        self.assert_no_flip(repair)

        completion = fc.run_completion_chain(candidate)
        self.assertEqual(completion.terminal, fc.PASS)
        completion_gates = self.gate_map(completion)
        self.assertEqual(completion_gates["chain_criterion"].code,
                         "CONTINUATION_CRITERION_PRESENT")
        self.assertEqual([gate.status for gate in completion.gates],
                         [fc.PASS] * len(fc.GATE_ORDER))
        self.assert_no_flip(completion)

    def test_unknown_chain_name_is_explicitly_rejected(self):
        candidate = make_candidate(self.description)
        for chain_name in ("continuation", "refactor", "", None):
            with self.subTest(chain=chain_name):
                with self.assertRaises(fc.FirstChainError) as caught:
                    fc.run_chain(chain_name, candidate)
                self.assertEqual(caught.exception.code, "UNKNOWN_CHAIN")
                self.assertEqual(caught.exception.details["chain"], chain_name)
                self.assertEqual(caught.exception.details["known_chains"],
                                 ["completion", "repair"])


class PolicyImmutabilityTests(FirstChainBase):
    def test_training_eligible_and_formal_export_cannot_flip(self):
        self.assertIs(fc.TRAINING_ELIGIBLE, False)
        self.assertIs(fc.FORMAL_EXPORT_ENABLED, False)
        mutations = (
            ("top_training", lambda c: c.update({"training_eligible": True}),
             "TRAINING_ELIGIBLE_FLIP"),
            ("row_training", lambda c: c["profile"]["row"].update(
                {"training_eligible": True}), "TRAINING_ELIGIBLE_FLIP"),
            ("production_on", lambda c: c.update(
                {"production": {"production_enabled": True}}),
             "FORMAL_EXPORT_FORBIDDEN"),
            ("export_on", lambda c: c.update(
                {"production": {"formal_export_enabled": True}}),
             "FORMAL_EXPORT_FORBIDDEN"),
        )
        for label, mutate, expected_code in mutations:
            with self.subTest(mutation=label):
                candidate = make_candidate(self.description)
                mutate(candidate)
                decision = fc.run_completion_chain(candidate)
                gate = self.assert_rejected_gate(
                    decision, "production_policy", expected_code)
                self.assertTrue(gate.details["findings"])
                self.assert_no_flip(decision)

    def test_chain_decision_rejects_flipped_flags_at_construction(self):
        with self.assertRaises(fc.FirstChainError) as caught:
            fc.ChainDecision(
                chain=fc.COMPLETION, profile={}, gates=(), terminal=fc.PASS,
                reasons=(), training_eligible=True)
        self.assertEqual(caught.exception.code, "TRAINING_ELIGIBLE_FLIP")
        with self.assertRaises(fc.FirstChainError) as caught:
            fc.ChainDecision(
                chain=fc.REPAIR, profile={}, gates=(), terminal=fc.PASS,
                reasons=(), formal_export_enabled=True)
        self.assertEqual(caught.exception.code, "FORMAL_EXPORT_FORBIDDEN")

    def test_module_guardrails(self):
        self.assertEqual(
            fc.PROPOSAL_PATH,
            "docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md")
        self.assertEqual(fc.CHAINS, ("completion", "repair"))
        self.assertEqual(fc.GATE_ORDER, (
            "profile_binding", "chain_criterion", "py1_6_acceptance",
            "real_repo_validation", "leakage_isolation", "production_policy"))
        self.assertIs(fc.TRAINING_ELIGIBLE, False)
        self.assertIs(fc.FORMAL_EXPORT_ENABLED, False)


if __name__ == "__main__":
    unittest.main()
