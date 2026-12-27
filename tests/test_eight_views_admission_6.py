"""Offline acceptance for ticket 6: eight views, layered admission, export, training consumption."""
from __future__ import annotations

import copy
import json
import math
import tempfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_factory import eval_feedback_4b as feedback4b
from data_factory import real_repo_fim as fim
from data_factory import real_repo_teacher as real_teacher
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store
from data_factory.dataset_export import export as dataset_export
from data_factory.eight_views import (
    DEFAULT_TASK_VERSIONS,
    VIEW_TYPES,
    audit_offline_export,
    derive_training_views,
    expand_views,
    export_layered_views,
    sample_views,
    view_to_task_record,
)
from data_factory.layered_admission import (
    ADMISSION_STATES,
    DEFAULT_LAYER_POLICIES,
    LayeredAdmission,
    admit_layered_view,
    admit_layered_views,
    scan_training_input,
    transition_state,
)
from data_factory.lw_d_role_worker import record_role_decision_candidate
from data_factory.training_admission import admit_view, build_view_source_index
from data_factory.training_consumption import (
    OfflineByteTokenizer,
    SPECIAL_IDS,
    TinyBigramModel,
    build_chat_example,
    consume_export_directory,
    verify_example,
)
from tests.test_real_repo_teacher_5b import (
    CONFIG_PATH,
    FixtureTeacher,
    REFACTOR_BODY,
    _l1_contract,
    _l2_bir,
    _l3_patch,
    _ratings,
)

FIXTURE_VERSIONS = {
    "mode": "eight-views/0.1",
    "profile": "python-3.12:r3",
    "template": "eight-view-chat-template/0.1",
    "policy": "layered-offline-admission/0.1",
    "catalog": "eight-view-catalog/0.1",
    "code": "a" * 64,
}


class EightViewsAdmission6Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.store = Store(cls.root / "store")
        cls.config = real_teacher.load_teacher_config(CONFIG_PATH)
        cls.fim_bundle = fim.derive_offline_bundle(
            fim.load_config(Path(cls.config["fim_config_path"])),
            repo_root=Path(".").resolve())
        cls.task_bundle = real_teacher.build_tasks_from_bundle(
            cls.fim_bundle, repo_root=Path(".").resolve(), config=cls.config)
        cls.tasks = {row["task_id"]: row for row in cls.task_bundle["tasks"]}
        cls.oracles = cls.task_bundle["private_oracles"]
        cls.target_task = next(
            row for row in cls.task_bundle["tasks"]
            if row["task_kind"] == "completion" and row["condition"] == "sufficient_information")

        def choices(task_id, role, _request):
            task = cls.tasks[task_id]
            oracle = cls.oracles[task_id]
            if role == "L1":
                return [{}, _l1_contract(task_id),
                        _l1_contract(task_id, "Alternative valid contract statement")]
            if role == "L2":
                valid = _l2_bir(task)
                return [{}, valid, dict(valid, candidate_id="plan-2")]
            valid = _l3_patch(task, oracle)
            alternative = copy.deepcopy(valid)
            if task["task_kind"] == "refactor":
                alternative["replacement"] = REFACTOR_BODY + "\n    # alternative"
            return [{}, valid, alternative]

        cls.teacher_result = real_teacher.run_real_repo_teacher(
            cls.store, cls.task_bundle, producer=FixtureTeacher(choices),
            run_id="eight-views-fixture", task_ids=[cls.target_task["task_id"]],
            roles=("L1", "L2", "L3"), max_claims=3, max_teacher_calls=6,
            assessor=lambda _visible: _ratings(3))
        cls._append_l0_and_reverse_views()
        cls._append_preference_and_recovery_samples()
        cls.base_derivation = derive_training_views(cls.store, run_id="eight-views-fixture")
        cls.base_views = copy.deepcopy(cls.base_derivation["views"])
        cls.fim_derivation = derive_training_views(
            cls.store, fim_samples=cls.fim_bundle, include_fim_variants=True)
        full_by_id = {}
        for row in [*cls.base_views, *cls.fim_derivation["views"]]:
            full_by_id.setdefault(row["record_id"], copy.deepcopy(row))
        cls.full_views = [full_by_id[key] for key in sorted(full_by_id)]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # -- fixture builders -------------------------------------------------

    @classmethod
    def _verdict(cls, status):
        return {
            "status": status,
            "executed": True,
            "authority": "independent_validator",
            "evidence_ref": "fixture-verification:" + status,
        }

    @classmethod
    def _append_fixture_verification(cls, task_id, role, candidate_id):
        core = {
            "status": "PASS", "executed": True,
            "authority": "independent_validator",
            "task_id": str(task_id), "role": role, "candidate_id": str(candidate_id),
            "checks": {"role_output_valid": True, "target_binding": True, "public_only": True},
        }
        evidence_ref = cls.store.artifact(core)
        record = dict(
            core, kind="fixture-independent-verification", evidence_ref=evidence_ref,
            reason="offline fixture independent check", training_eligible=False)
        cls.store.append(
            "raw", "fixture-verification:" + digest([task_id, role, candidate_id]), record)

    @classmethod
    def _append_l0_and_reverse_views(cls):
        fixtures = [
            ("l0-interaction-fixture", "L0", "interaction", "INTERACTION",
             {"kind": "l0_reply", "target": "l0-interaction-fixture", "text": "public reply"},
             {"node_id": "l0-interaction-fixture", "request": "reply", "visible": "public"}),
            ("l0-delivery-fixture", "L0", "final_delivery", "DELIVERY",
             {"kind": "l0_final_delivery", "target": "l0-delivery-fixture",
              "status": "DELIVERED", "summary": "verified delivery"},
             {"node_id": "l0-delivery-fixture", "request": "deliver", "visible": "public"}),
            ("reverse-translation-fixture", "L2", "original", "REVERSE_TRANSLATION",
             {"kind": "reverse_translation_output",
              "source_sha256": digest("def f(x):\n    return x + 1\n"),
              "bcs": {"functions": {"f": {"name": "f"}}},
              "bir": {"f": [{"op": "return"}]}},
             {"node_id": "reverse-translation-fixture",
              "source_code": "def f(x):\n    return x + 1\n"}),
        ]
        for task_id, role, call_kind, view_type, content, projection in fixtures:
            candidate_id = "candidate-" + task_id
            raw_ref = cls.store.artifact(content)
            record_role_decision_candidate(
                cls.store, run_id="eight-views-fixture", task_id=task_id, role=role,
                invocation_id="invocation-" + task_id, call_kind=call_kind, attempt=1,
                projection=projection, message={"content": content}, raw_ref=raw_ref,
                ledger_row={
                    "selected_candidate_id": candidate_id, "candidate_count": 1,
                    "raw_ref": raw_ref, "provider": "fixture", "model": "fixture-model",
                }, source_refs=[], versions=FIXTURE_VERSIONS, model_generated=True,
                transport="offline-fixture", purpose="candidate_training",
                extra={"view_type": view_type})
            cls._append_fixture_verification(task_id, role, candidate_id)

    @classmethod
    def _append_preference_and_recovery_samples(cls):
        connection = cls.store.connect()
        try:
            rows = connection.execute(
                "SELECT payload FROM records WHERE channel='raw' ORDER BY id").fetchall()
        finally:
            connection.close()
        candidates = [json.loads(payload) for (payload,) in rows
                      if json.loads(payload).get("kind") == "lw-decision-candidate"
                      and json.loads(payload).get("role") == "L1"
                      and json.loads(payload).get("validation", {}).get("status") == "VALID"]
        if len(candidates) < 2:
            raise AssertionError("fixture requires two valid L1 candidates")
        high, low = candidates[0], candidates[1]

        def ratings(score):
            return _ratings(score)

        high_eval = feedback4b.evaluate(
            cls.store, high["candidate_id"], lambda _visible: ratings(4),
            work_item_id="work-preference", node_id=high["task_id"], revision="pref-high")
        low_eval = feedback4b.evaluate(
            cls.store, low["candidate_id"], lambda _visible: ratings(2),
            work_item_id="work-preference", node_id=low["task_id"], revision="pref-low")
        preference = real_teacher.form_real_repo_sample(
            cls.store, "preference", high["candidate_id"], low["candidate_id"],
            high_eval, low_eval, cls._verdict("PASS"), cls._verdict("PASS"))
        if preference is None:
            raise AssertionError("fixture preference sample was not formed")

        feedback = {"reason": "public structural feedback"}
        revised = copy.deepcopy(high["raw_output"])
        if isinstance(revised, str):
            revised = json.loads(revised)
        revised["goal"]["statement"] = "Revised by independent fixture"

        def verifier(value):
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    value = {}
            statement = ((value or {}).get("goal") or {}).get("statement")
            return cls._verdict("PASS" if statement == "Revised by independent fixture" else "FAIL")

        attempt = feedback4b.revise_offline(
            cls.store, low["candidate_id"], feedback=feedback, verifier=verifier,
            producer=lambda _visible, _feedback: copy.deepcopy(revised),
            max_revisions=1, budget=1, revision=1)
        child_id = attempt["candidate_id"]
        child_eval = feedback4b.evaluate(
            cls.store, child_id, lambda _visible: ratings(4),
            work_item_id="work-recovery", node_id=low["task_id"], revision="rec-high")
        parent_eval = feedback4b.evaluate(
            cls.store, low["candidate_id"], lambda _visible: ratings(1),
            work_item_id="work-recovery", node_id=low["task_id"], revision="rec-low")
        recovery = real_teacher.form_real_repo_sample(
            cls.store, "recovery", child_id, low["candidate_id"], child_eval, parent_eval,
            cls._verdict("PASS"), cls._verdict("FAIL"), feedback=feedback)
        if recovery is None:
            raise AssertionError("fixture recovery sample was not formed")

    def _admitted(self, views=None):
        return admit_layered_views(views if views is not None else self.base_views,
                                   store=self.store)

    # -- 1. generator -----------------------------------------------------

    def test_eight_views_generated_with_complete_fields_lineage_and_separation(self):
        self.assertEqual(len(VIEW_TYPES), 8)
        derivation = self.base_derivation
        self.assertEqual(derivation["counts"]["views"], 8)
        self.assertEqual(set(derivation["counts"]["by_type"]), set(VIEW_TYPES))
        for view_type in VIEW_TYPES:
            coverage = derivation["coverage"][view_type]
            self.assertEqual(coverage["status"], "READY", (view_type, coverage))
            self.assertGreaterEqual(coverage["count"], 1, view_type)
        self.assertGreaterEqual(derivation["counts"]["by_layer"]["L0"], 2)
        self.assertGreaterEqual(derivation["counts"]["by_layer"]["L1"], 3)
        self.assertGreaterEqual(derivation["counts"]["by_layer"]["L2"], 2)
        self.assertGreaterEqual(derivation["counts"]["by_layer"]["L3"], 1)

        before_rows = len(self.store.records("raw"))
        repeated = derive_training_views(self.store, run_id="eight-views-fixture")
        self.assertEqual(len(self.store.records("raw")), before_rows)
        self.assertEqual(repeated["counts"], derivation["counts"])

        required_provenance = {
            "teacher_generation", "runtime_assembly", "tool_observation",
            "independent_verification", "soft_evaluation", "admission",
        }
        required_association = {
            "run_id", "task_id", "work_item_id", "node", "invocation_id",
            "candidate_id", "parent_view_ref", "source_parent_ref", "request_id",
            "revision", "source_view_ref",
        }
        for view in self.base_views:
            self.assertEqual(view["purpose"], "training")
            self.assertIs(view["training_eligible"], False)
            self.assertIs(view["formal_export"], False)
            self.assertIs(view["offline_only"], True)
            for field in (
                    "run", "node", "origin", "parent", "arm", "invocation",
                    "projection_ref", "raw_ref", "expanded_ref", "event_ref",
                    "check_refs", "source_refs", "versions"):
                self.assertIn(field, view)
            self.assertTrue(required_association <= set(view["association"]))
            self.assertIsNotNone(view["work_item_id"])
            self.assertTrue(view["revision"])
            self.assertTrue(view["candidate_id"])
            self.assertTrue(view["input_data"])
            self.assertTrue(view["output_text"])
            self.assertIs(view["supervision"]["self_contained"], True)
            provenance = view["provenance"]
            self.assertTrue(required_provenance <= set(provenance))
            self.assertIs(provenance["runtime_assembly"]["model_generated"], False)
            self.assertIs(provenance["runtime_assembly"]["contains_supervision"], False)
            self.assertIs(provenance["tool_observation"]["teacher_generated"], False)
            self.assertIs(provenance["soft_evaluation"]["gate"], False)
            self.assertIs(provenance["admission"]["training_eligible"], False)
            self.assertEqual(scan_training_input(view["input_data"]), [], view["view_type"])
        fim_view = next(view for view in self.base_views
                        if view["view_type"] == "IMPLEMENTATION-FIM")
        self.assertIs(fim_view["assignment"]["target_absent_from_input"], True)
        self.assertNotIn(fim_view["output_text"], canonical(fim_view["input_data"]))
        preference = next(view for view in self.base_views
                          if view["view_type"] == "REVIEW-PREFERENCE")
        self.assertIs(preference["soft_evaluation"]["gate"], False)
        self.assertIn("better_candidate_ref", preference["preference"])
        recovery = next(view for view in self.base_views if view["view_type"] == "RECOVERY")
        self.assertTrue(recovery["recovery"]["feedback_ref"])

    def test_deterministic_runtime_delivery_and_tool_views_are_not_supervision(self):
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "store")
            for task_id, call_kind, transport, content in [
                ("runtime-delivery", "deterministic_delivery", "deterministic-delivery",
                 {"kind": "l0_final_delivery", "target": "runtime-delivery",
                  "status": "DELIVERED", "summary": "runtime assembled"}),
                ("runtime-tool", "tool_observation", "runtime-tool",
                 {"kind": "l0_tool_observation", "status": "OK"}),
            ]:
                candidate_id = "runtime-candidate-" + task_id
                raw_ref = store.artifact(content)
                record_role_decision_candidate(
                    store, run_id="runtime-only", task_id=task_id, role="L0",
                    invocation_id="invocation-" + task_id, call_kind=call_kind,
                    attempt=1, projection={"node_id": task_id, "visible": "public"},
                    message={"content": content}, raw_ref=raw_ref,
                    ledger_row={"selected_candidate_id": candidate_id, "candidate_count": 1,
                                "raw_ref": raw_ref, "provider": "fixture", "model": "fixture"},
                    source_refs=[], versions=FIXTURE_VERSIONS, model_generated=False,
                    transport=transport, purpose="layered_trace",
                    runtime_assembled=True, label_scope="runtime_assembly_only")
                core = {
                    "status": "PASS", "executed": True, "authority": "independent_validator",
                    "task_id": task_id, "role": "L0", "candidate_id": candidate_id,
                    "checks": {"role_output_valid": True, "target_binding": True},
                }
                evidence_ref = store.artifact(core)
                store.append(
                    "raw", "runtime-verification:" + digest([task_id, candidate_id]),
                    dict(core, kind="fixture-independent-verification",
                         evidence_ref=evidence_ref, training_eligible=False))
            derived = derive_training_views(store, run_id="runtime-only")
            self.assertEqual(derived["counts"]["by_type"]["DELIVERY"], 0)
            self.assertEqual(derived["counts"]["by_type"]["INTERACTION"], 0)
            self.assertEqual(derived["coverage"]["DELIVERY"]["status"], "NOT_RUN")
            self.assertIn("runtime_delivery_excluded_not_model_generated",
                          derived["coverage"]["DELIVERY"]["reasons"])
            self.assertIs(derived["training_eligible"], False)

    # -- 2. layered admission ---------------------------------------------

    def test_l0_l3_admission_state_machine_and_independent_evidence(self):
        self.assertEqual(ADMISSION_STATES[0], "NOT_RUN")
        self.assertEqual(transition_state("PENDING", "VERIFIED"), "VERIFIED")
        with self.assertRaises(ValueError):
            transition_state("ADMITTED", "PENDING")
        self.assertEqual(set(DEFAULT_LAYER_POLICIES), {"L0", "L1", "L2", "L3"})

        admitted = self._admitted()
        self.assertEqual(len(admitted), 8)
        for view in admitted:
            state = view["admission"]
            self.assertEqual(state["state"], "ADMITTED", (view["view_type"], state["reasons"]))
            self.assertEqual(state["status"], "OFFLINE_ADMITTED")
            self.assertIs(state["training_eligible"], False)
            self.assertIs(state["formal_export_allowed"], False)
            self.assertIs(state["soft_evaluation_gate"], False)
            self.assertIs(state["unknown_is_negative"], False)
            self.assertEqual(state["state_path"][-1], "ADMITTED")
            self.assertEqual(state["state_path"], ["NOT_RUN", "PENDING", "VERIFIED", "ADMITTED"])
        layers = {view["layer"] for view in admitted}
        self.assertEqual(layers, {"L0", "L1", "L2", "L3"})

        # Missing independent verification: PENDING, not admitted, never negative.
        missing = copy.deepcopy(next(view for view in self.base_views
                                    if view["view_type"] == "GROUNDING"))
        missing["provenance"]["independent_verification"] = {
            "status": "MISSING", "executed": False, "authority": None,
            "scope": "candidate_output", "evidence_refs": [], "checks": {},
        }
        missing["independent_verification"] = copy.deepcopy(
            missing["provenance"]["independent_verification"])
        missing["check_refs"] = []
        result = admit_layered_view(missing, store=self.store)
        self.assertEqual(result["admission"]["state"], "PENDING")
        self.assertIn("missing_independent_verification", result["admission"]["reasons"])
        self.assertIs(result["admission"]["negative_sample"], False)

        # Unexecuted / UNKNOWN evidence is not a negative sample and cannot pass.
        unknown = copy.deepcopy(next(view for view in self.base_views
                                     if view["view_type"] == "REASONING"))
        unknown["provenance"]["independent_verification"].update(
            {"status": "UNKNOWN", "executed": False})
        unknown["independent_verification"] = copy.deepcopy(
            unknown["provenance"]["independent_verification"])
        unknown["check_refs"] = []
        result = admit_layered_view(unknown, store=self.store)
        self.assertEqual(result["admission"]["state"], "UNKNOWN")
        self.assertIn("verification_not_executed", result["admission"]["reasons"])
        self.assertIs(result["admission"]["negative_sample"], False)
        self.assertIs(result["admission"]["unknown_is_negative"], False)

        # Soft evaluation content and score cannot replace the independent gate.
        soft_only = copy.deepcopy(next(view for view in self.base_views
                                       if view["view_type"] == "REVIEW-PREFERENCE"))
        soft_only["provenance"]["independent_verification"] = {
            "status": "MISSING", "executed": False, "authority": None,
            "scope": "candidate_output", "evidence_refs": [], "checks": {},
        }
        soft_only["independent_verification"] = copy.deepcopy(
            soft_only["provenance"]["independent_verification"])
        soft_only["check_refs"] = []
        soft_only["soft_evaluation"] = {
            "status": "SCORED", "gate": False, "does_not_change_admission": True,
            "evaluation_refs": ["fixture"], "evaluations": [],
        }
        result = admit_layered_view(soft_only, store=self.store)
        self.assertNotEqual(result["admission"]["state"], "ADMITTED")
        self.assertIs(result["admission"]["soft_evaluation_gate"], False)

        low_soft = copy.deepcopy(next(view for view in self.base_views
                                      if view["view_type"] == "GROUNDING"))
        low_soft["soft_evaluation"] = {
            "status": "SCORED", "gate": False, "does_not_change_admission": True,
            "evaluation_refs": ["low-score"], "evaluations": [
                {"quality_aggregate": {"mean": 0.0, "known": 5, "total": 5}},
            ]}
        self.assertEqual(admit_layered_view(low_soft, store=self.store)["admission"]["state"],
                         "ADMITTED")

        # L3 threshold: an overall PASS without test_pass must be rejected.
        l3_failure = copy.deepcopy(next(view for view in self.base_views
                                        if view["view_type"] == "IMPLEMENTATION-FIM"))
        l3_failure["provenance"]["independent_verification"]["checks"]["test_pass"] = False
        l3_failure["independent_verification"] = copy.deepcopy(
            l3_failure["provenance"]["independent_verification"])
        l3_failure["check_refs"] = []
        result = admit_layered_view(l3_failure, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("layer_check_failed:test_pass", result["admission"]["reasons"])

        # L2 threshold: target_binding false is rejected.
        l2_failure = copy.deepcopy(next(view for view in self.base_views
                                        if view["view_type"] == "REASONING"))
        l2_failure["provenance"]["independent_verification"]["checks"]["target_binding"] = False
        l2_failure["independent_verification"] = copy.deepcopy(
            l2_failure["provenance"]["independent_verification"])
        l2_failure["check_refs"] = []
        result = admit_layered_view(l2_failure, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("layer_check_failed:target_binding", result["admission"]["reasons"])

        # A bare PASS self-report without an evidence reference cannot pass.
        no_evidence = copy.deepcopy(next(view for view in self.base_views
                                         if view["view_type"] == "GROUNDING"))
        no_evidence["provenance"]["independent_verification"]["evidence_refs"] = []
        no_evidence["independent_verification"] = copy.deepcopy(
            no_evidence["provenance"]["independent_verification"])
        no_evidence["check_refs"] = []
        result = admit_layered_view(no_evidence, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("missing_independent_verification_evidence",
                      result["admission"]["reasons"])

        # L0 requires model-generated supervision, not deterministic Runtime
        # assembly; L1 requires role_output_valid in addition to a PASS status.
        l0_runtime = copy.deepcopy(next(view for view in self.base_views
                                        if view["view_type"] == "INTERACTION"))
        l0_runtime["teacher_generation"]["model_generated"] = False
        l0_runtime["provenance"]["teacher_generation"]["model_generated"] = False
        result = admit_layered_view(l0_runtime, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("runtime_assembly_not_model_supervision", result["admission"]["reasons"])

        l1_failure = copy.deepcopy(next(view for view in self.base_views
                                        if view["view_type"] == "GROUNDING"))
        l1_failure["provenance"]["independent_verification"]["checks"]["role_output_valid"] = False
        l1_failure["independent_verification"] = copy.deepcopy(
            l1_failure["provenance"]["independent_verification"])
        l1_failure["check_refs"] = []
        result = admit_layered_view(l1_failure, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("layer_check_failed:role_output_valid", result["admission"]["reasons"])

    def test_forged_admission_missing_evidence_cross_layer_and_group_controls(self):
        admitted = admit_layered_view(self.base_views[0], store=self.store)
        self.assertEqual(admitted["admission"]["state"], "ADMITTED")

        forged_eligible = copy.deepcopy(self.base_views[0])
        forged_eligible["training_eligible"] = True
        forged_eligible.pop("view_digest", None)
        forged_eligible.pop("record_digest", None)
        result = admit_layered_view(forged_eligible, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("forged_training_eligible", result["admission"]["reasons"])

        forged_state = copy.deepcopy(self.base_views[0])
        forged_state["provenance"]["independent_verification"] = {
            "status": "MISSING", "executed": False, "authority": None,
            "scope": "candidate_output", "evidence_refs": [], "checks": {},
        }
        forged_state["independent_verification"] = copy.deepcopy(
            forged_state["provenance"]["independent_verification"])
        forged_state["check_refs"] = []
        forged_state["admission"] = {
            "state": "ADMITTED", "status": "OFFLINE_ADMITTED",
            "training_eligible": False, "formal_export_allowed": False,
        }
        result = admit_layered_view(forged_state, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("forged_admission", result["admission"]["reasons"])
        self.assertEqual(result["admission"]["status"], "NOT_ADMITTED")

        no_license = copy.deepcopy(self.base_views[0])
        no_license["license"] = "UNKNOWN"
        no_license.pop("license_evidence", None)
        result = admit_layered_view(no_license, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("missing_license", result["admission"]["reasons"])

        no_contamination = copy.deepcopy(self.base_views[0])
        no_contamination["contamination"] = "UNKNOWN"
        no_contamination.pop("contamination_evidence", None)
        result = admit_layered_view(no_contamination, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("missing_contamination_evidence", result["admission"]["reasons"])

        # Cross-layer crosstalk: verification for another layer is rejected.
        crosstalk = copy.deepcopy(next(view for view in self.base_views
                                       if view["view_type"] == "REASONING"))
        crosstalk["provenance"]["independent_verification"]["role"] = "L3"
        crosstalk["independent_verification"]["role"] = "L3"
        crosstalk["check_refs"] = []
        result = admit_layered_view(crosstalk, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("cross_layer_mismatch", result["admission"]["reasons"])

        # A poisoned sibling in the same lineage group cannot leave a clean
        # sibling exportable under another layer.
        good = copy.deepcopy(next(view for view in self.base_views
                                  if view["view_type"] == "GROUNDING"))
        bad = copy.deepcopy(good)
        bad["record_id"] = "lw-eight-view:bad-same-group"
        bad["provenance"]["independent_verification"]["role"] = "L3"
        bad["independent_verification"]["role"] = "L3"
        bad["check_refs"] = []
        grouped = admit_layered_views([good, bad], store=self.store)
        states = {row["record_id"]: row["admission"] for row in grouped}
        self.assertEqual(states[good["record_id"]]["state"], "REJECTED")
        self.assertIn("cross_layer_same_group", states[good["record_id"]]["reasons"])
        self.assertIn("cross_layer_mismatch", states[bad["record_id"]]["reasons"])

    def test_runtime_future_verification_evaluation_and_target_leaks_rejected(self):
        base = next(view for view in self.base_views if view["view_type"] == "GROUNDING")
        cases = [
            ("runtime_assembly", {"role_definition": {"id": "L1"}, "session_policy": {"stateless": True}},
             "runtime_assembly_leak"),
            ("future_verification", {"kind": "future"}, "future_information_leak"),
            ("verification", {"expected_results": "hidden"}, "verification_answer_leak"),
            ("evaluation", {"reason": "SENTINEL_EVAL_TEXT"}, "evaluation_text_leak"),
            ("target_text", {"text": "SENTINEL_TARGET_TEXT"}, "target_leak"),
        ]
        for key, value, expected in cases:
            with self.subTest(key=key):
                leaked = copy.deepcopy(base)
                leaked["input_data"] = copy.deepcopy(base["input_data"])
                leaked["input_data"][key] = value
                result = admit_layered_view(leaked, store=self.store)
                self.assertEqual(result["admission"]["state"], "REJECTED")
                self.assertIn(expected, result["admission"]["reasons"])

        # JSON text embedded inside a prompt message is also scanned.
        embedded = {
            "role": "user",
            "content": canonical({"task": "visible", "verification": {"answer": "SENTINEL"}}),
        }
        self.assertIn("verification_answer_leak", scan_training_input(embedded))

        # FIM target must never be in the visible prefix or suffix.
        fim_view = next(view for view in self.base_views
                        if view["view_type"] == "IMPLEMENTATION-FIM")
        leaked_fim = copy.deepcopy(fim_view)
        target = leaked_fim["output_text"]
        leaked_fim["input_data"] = copy.deepcopy(fim_view["input_data"])
        leaked_fim["input_data"]["prefix"] = target + "\n" + str(
            leaked_fim["input_data"].get("prefix") or "")
        leaked_fim["assignment"] = dict(leaked_fim.get("assignment") or {},
                                        target_absent_from_input=False)
        result = admit_layered_view(leaked_fim, store=self.store)
        self.assertEqual(result["admission"]["state"], "REJECTED")
        self.assertIn("target_leak", result["admission"]["reasons"])

    # -- 3. export filtering / FIM / groups --------------------------------

    def test_offline_export_filters_unadmitted_runtime_leak_and_fim_target(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = copy.deepcopy(next(view for view in self.base_views
                                         if view["view_type"] == "GROUNDING"))
            missing["record_id"] = "lw-eight-view:missing-verification-export"
            missing["provenance"]["independent_verification"] = {
                "status": "MISSING", "executed": False, "authority": None,
                "scope": "candidate_output", "evidence_refs": [], "checks": {},
            }
            missing["independent_verification"] = copy.deepcopy(
                missing["provenance"]["independent_verification"])
            missing["check_refs"] = []
            views = copy.deepcopy(self.full_views) + [missing]
            result = export_layered_views(views, root / "export", store=self.store)
            self.assertEqual(result["blocked_count"], 1)
            self.assertEqual(result["formal_export"], False)
            self.assertIs(result["training_eligible"], False)
            self.assertGreaterEqual(result["admitted_count"], 8)
            offline = json.loads((root / "export" / "offline_manifest.json").read_text())
            self.assertIs(offline["formal_export"], False)
            self.assertIs(offline["training_eligible"], False)
            self.assertIn(missing["record_id"], offline["not_exported"])
            self.assertIn("missing_independent_verification",
                          offline["not_exported"][missing["record_id"]]["reasons"])
            exported_ids = set()
            for split in ("train", "validation", "test"):
                for line in (root / "export" / (split + ".jsonl")).read_text().splitlines():
                    if line.strip():
                        row = json.loads(line)
                        exported_ids.add(row["sample_id"])
                        self.assertNotEqual(row["sample_id"], missing["record_id"])
                        self.assertIs(json.loads(row["metadata_json"])["formal_export"], False)
            self.assertEqual(exported_ids, set(offline["passed"]))
            audit = audit_offline_export(root / "export")
            self.assertTrue(audit["ok"], audit["issues"])

        # Forged/unadmitted-only export produces zero JSONL rows.
        with TemporaryDirectory() as tmp:
            forged = copy.deepcopy(next(view for view in self.base_views
                                        if view["view_type"] == "DELIVERY"))
            forged["training_eligible"] = True
            forged["task_family"] = "isolated-forged-group"
            forged["lineage"] = ["isolated/forged-repo"]
            forged["clone_hashes"] = ["isolated-forged-clone"]
            result = export_layered_views([forged], Path(tmp) / "forged", store=self.store)
            self.assertEqual(result["admitted_count"], 0)
            self.assertEqual(result["manifest"]["rows"], 0)

        # Export-time Runtime leak: mutate the task_record prompt content after
        # admission and ensure the export gate, not just admission, rejects it.
        admitted = admit_layered_views(self.base_views, store=self.store)
        clean_view = admitted[0]
        tampered_record = view_to_task_record(clean_view, current_versions=DEFAULT_TASK_VERSIONS)
        tampered_record["prompt"][1]["content"] = canonical({
            "task": "visible",
            "runtime_assembly": {"role_definition": "forbidden"},
        })
        with TemporaryDirectory() as tmp:
            manifest = dataset_export(
                [tampered_record], Path(tmp) / "leak",
                current_versions=DEFAULT_TASK_VERSIONS,
                exclusions_verified=False, admission=None,
                source_index=build_view_source_index(admitted),
                layered_admission=LayeredAdmission(admitted, store=self.store),
                offline_only=True,
                metadata_by_record={clean_view["record_id"]: {"group": "g", "split": "train"}},
                offline_metadata={"formal_export": False, "training_eligible": False})
            self.assertEqual(manifest["rows"], 0)
            self.assertIn("runtime_assembly_leak", manifest["filters"])

        # Formal path remains closed: passing layered_admission without
        # offline_only=True is a hard error, never a formal export.
        with TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "offline-only"):
                dataset_export(
                    [view_to_task_record(clean_view, current_versions=DEFAULT_TASK_VERSIONS)],
                    Path(tmp) / "formal-attempt",
                    current_versions=DEFAULT_TASK_VERSIONS,
                    exclusions_verified=False, admission=None,
                    source_index=build_view_source_index(admitted),
                    layered_admission=LayeredAdmission(admitted, store=self.store),
                    offline_only=False)

    def test_fim_target_hidden_group_split_and_expansion(self):
        self.assertGreaterEqual(self.fim_derivation["counts"]["by_type"]["IMPLEMENTATION-FIM"], 7)
        self.assertEqual(self.fim_derivation["fim_variants_expanded"], 4)
        fim_views = [view for view in self.fim_derivation["views"]
                     if view["view_type"] == "IMPLEMENTATION-FIM"]
        self.assertGreaterEqual(len(fim_views), 7)
        groups = {}
        for view in fim_views:
            groups.setdefault(view["task_family"], []).append(view)
        self.assertTrue(any(len(rows) >= 6 for rows in groups.values()))
        for rows in groups.values():
            self.assertGreaterEqual(len(rows), 1)
            for view in rows:
                self.assertIs(view["assignment"]["target_absent_from_input"], True)
                self.assertNotIn(view["output_text"], canonical(view["input_data"]))
                self.assertEqual(view["layer"], "L3")
        multi = next(rows for rows in groups.values() if len(rows) > 1)
        fixed_variants = [row for row in fim_views
                          if row.get("condition")
                          and str(row.get("source_view_ref") or "").startswith("fim-condition:")]
        self.assertTrue(fixed_variants)
        self.assertTrue(all(not row["independent_supervision"] for row in fixed_variants))
        self.assertTrue(all(row["view_type"] == "IMPLEMENTATION-FIM" for row in multi))

        base_only = [row for row in fim_views
                     if row.get("condition") == "base"
                     and row.get("fim", {}).get("base_sample_id") == row["task_id"]]
        expansion = expand_views(
            self.base_views, fim_samples=self.fim_bundle, include_fim_variants=True)
        self.assertGreaterEqual(expansion["expanded"], 4)
        self.assertIs(expansion["formal_export"], False)
        self.assertIs(expansion["training_eligible"], False)
        self.assertTrue(any(row["view_type"] == "IMPLEMENTATION-FIM"
                            for row in base_only))

        # Conflicting explicit splits in one shared group are rejected.
        same_group = copy.deepcopy(multi[:2])
        same_group[0]["split"] = "train"
        same_group[1]["split"] = "test"
        results = admit_layered_views(same_group, store=self.store)
        for row in results:
            self.assertEqual(row["admission"]["state"], "REJECTED")
            self.assertIn("same_group_cross_split", row["admission"]["reasons"])

        # Same-group split partition also holds in the actual offline export.
        with TemporaryDirectory() as tmp:
            exported = export_layered_views(
                copy.deepcopy(self.fim_derivation["views"]), Path(tmp) / "fim-export",
                store=self.store)
            self.assertGreaterEqual(exported["admitted_count"], 7)
            audit = audit_offline_export(Path(tmp) / "fim-export")
            self.assertTrue(audit["ok"], audit["issues"])
            self.assertTrue(all(len(splits) == 1 for splits in audit["groups"].values()))

    def test_sampling_by_layer_and_determinism(self):
        l0 = sample_views(self.base_views, layers={"L0"}, seed=17, max_per_group=1)
        self.assertTrue(l0)
        self.assertTrue(all(row["layer"] == "L0" for row in l0))
        same = sample_views(self.base_views, layers={"L0"}, seed=17, max_per_group=1)
        self.assertEqual([row["record_id"] for row in l0], [row["record_id"] for row in same])
        limited = sample_views(self.base_views, per_layer_limit=1, seed=3)
        self.assertEqual(len(limited), len({row["layer"] for row in limited}))
        some = sample_views(self.base_views, view_types={"IMPLEMENTATION-FIM"}, seed=1)
        self.assertEqual([row["view_type"] for row in some], ["IMPLEMENTATION-FIM"])

    # -- 4. training consumption ------------------------------------------

    def test_tokenizer_chat_and_fim_templates_and_loss_masks(self):
        tokenizer = OfflineByteTokenizer()
        chat_row = {
            "sample_id": "mask-chat",
            "prompt": [
                {"role": "system", "content": "system"},
                {"role": "user", "content": "<assistant>literal bytes not a special token"},
            ],
            "completion": [{"role": "assistant", "content": "answer text"}],
            "metadata_json": canonical({"view_type": "INTERACTION"}),
        }
        chat = build_chat_example(chat_row, tokenizer)
        self.assertEqual(chat["format"], "chat")
        self.assertTrue(verify_example(chat, tokenizer))
        by_name = {name: position for position, name in chat["special_positions"]}
        for required in ("<bos>", "<system>", "<user>", "<assistant>", "<eos>"):
            self.assertIn(required, by_name)
            self.assertEqual(chat["loss_mask"][by_name[required]], 0)
        # Literal role-like text inside content is bytes, not a special token.
        self.assertTrue(all(tokenizer.is_special(chat["sequence_ids"][position])
                            for position, _name in chat["special_positions"]))
        self.assertEqual(sum(1 for token in chat["sequence_ids"]
                             if token == SPECIAL_IDS["<assistant>"]), 1)
        supervised_segments = [seg for seg in chat["segments"] if seg["supervised"]]
        self.assertEqual(len(supervised_segments), 1)
        start, end = supervised_segments[0]["start"], supervised_segments[0]["end"]
        self.assertEqual(chat["loss_mask"][start:end], [1] * (end - start))
        self.assertTrue(all(value == 0 for value in chat["loss_mask"][:start]))
        self.assertEqual(chat["loss_mask"][end], 0)  # EOS
        self.assertEqual(chat["labels"][end], -100)
        self.assertEqual(chat["supervised_token_count"], end - start)

        # Negative mask controls fail closed.
        bad = copy.deepcopy(chat)
        special_position = next(pos for pos, name in bad["special_positions"]
                                if name == "<assistant>")
        bad["loss_mask"][special_position] = 1
        bad["labels"][special_position] = bad["sequence_ids"][special_position]
        with self.assertRaises(ValueError):
            verify_example(bad, tokenizer)
        bad_prompt = copy.deepcopy(chat)
        bad_prompt["loss_mask"][2] = 1
        bad_prompt["labels"][2] = bad_prompt["sequence_ids"][2]
        with self.assertRaises(ValueError):
            verify_example(bad_prompt, tokenizer)

        fim_row = {
            "sample_id": "mask-fim",
            "prompt": [
                {"role": "system", "content": "Complete the masked region."},
                {"role": "user", "content": canonical({
                    "prefix": "def f():\n    ",
                    "suffix": "\n    return x\n",
                    "masker": "DF_FIM_MASK",
                })},
            ],
            "completion": [{"role": "assistant", "content": "return x + 1"}],
            "metadata_json": canonical({"view_type": "IMPLEMENTATION-FIM"}),
        }
        fim_example = build_chat_example(fim_row, tokenizer)
        self.assertEqual(fim_example["format"], "fim")
        self.assertTrue(verify_example(fim_example, tokenizer))
        names = [name for _pos, name in fim_example["special_positions"]]
        self.assertEqual(names, ["<bos>", "<fim_prefix>", "<fim_suffix>",
                                 "<fim_middle>", "<eos>"])
        supervised = [seg for seg in fim_example["segments"] if seg["supervised"]]
        self.assertEqual([seg["name"] for seg in supervised], ["fim_target"])
        start, end = supervised[0]["start"], supervised[0]["end"]
        self.assertEqual(fim_example["loss_mask"][start:end], [1] * (end - start))
        self.assertTrue(all(value == 0 for value in fim_example["loss_mask"][:start]))
        self.assertEqual(fim_example["loss_mask"][end], 0)
        prefix_start = next(seg["start"] for seg in fim_example["segments"]
                            if seg["name"] == "fim_prefix")
        prefix_end = next(seg["end"] for seg in fim_example["segments"]
                          if seg["name"] == "fim_prefix")
        self.assertTrue(all(value == 0 for value in fim_example["loss_mask"][prefix_start:prefix_end]))

    def test_tiny_gradient_smoke_consumes_exported_jsonl_including_fim(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "gradient-export"
            exported = export_layered_views(self.full_views, directory, store=self.store)
            self.assertGreaterEqual(exported["admitted_count"], 15)
            self.assertTrue((directory / "manifest.json").exists())
            report = consume_export_directory(directory, epochs=20, lr=0.1, seed=20261227)
            self.assertEqual(report["rows"], exported["manifest"]["rows"])
            self.assertGreaterEqual(report["fim_rows"], 8)
            self.assertGreaterEqual(report["chat_rows"], 7)
            self.assertGreater(report["total_supervised_tokens"], 0)
            self.assertEqual(report["smoke_formats"], ["chat", "fim"])
            self.assertTrue(report["loss_finite"])
            self.assertTrue(report["gradient_nonzero"])
            self.assertTrue(report["parameters_updated"])
            self.assertTrue(report["loss_decreased"])
            self.assertGreater(report["steps_accepted"], 0)
            self.assertGreater(report["initial_gradient_norm"], 0)
            self.assertGreater(report["parameter_delta_norm"], 0)
            self.assertIs(report["formal_export"], False)
            self.assertIs(report["training_eligible"], False)
            self.assertEqual(report["network_calls"], 0)
            self.assertEqual(report["pretrained_downloads"], 0)
            self.assertTrue(math.isfinite(report["final_loss"]))
            self.assertTrue(report["tokenizer"]["network_required"] is False)
            self.assertTrue(report["template"]["completion_loss_only"])

    # -- 5. integrity and top-level guard ----------------------------------

    def test_export_integrity_provenance_associations_and_training_eligible(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "integrity"
            result = export_layered_views(self.full_views, directory, store=self.store)
            audit = audit_offline_export(directory)
            self.assertTrue(audit["ok"], audit["issues"])
            self.assertIs(audit["formal_export"], False)
            self.assertIs(audit["training_eligible"], False)
            offline = json.loads((directory / "offline_manifest.json").read_text())
            manifest = json.loads((directory / "manifest.json").read_text())
            self.assertEqual(manifest["mode"], "debug")
            self.assertIs(offline["formal_export"], False)
            self.assertIs(offline["training_eligible"], False)
            self.assertEqual(set(offline["passed"]), set(offline["associations"]))
            self.assertFalse(any("training_eligible\":true" in
                                 path.read_text().replace(" ", "")
                                 for path in directory.glob("*.json*")))

            # Every exported JSONL row has all five-party provenance and
            # complete task/work_item/node/invocation/candidate lineage.
            exported_ids = set()
            for split in ("train", "validation", "test"):
                for line in (directory / (split + ".jsonl")).read_text().splitlines():
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    metadata = json.loads(row["metadata_json"])
                    self.assertIs(metadata["training_eligible"], False)
                    self.assertIs(metadata["formal_export"], False)
                    exported_ids.add(row["sample_id"])
                    for key in ("teacher_generation", "runtime_assembly", "tool_observation",
                                "independent_verification", "soft_evaluation", "admission"):
                        self.assertIn(key, metadata["provenance"])
                    self.assertIn(row["sample_id"], offline["passed"])
                    self.assertEqual(
                        metadata["association"]["work_item_id"],
                        offline["associations"][row["sample_id"]]["work_item_id"])
                    self.assertEqual(scan_training_input(row["prompt"]), [])
                    self.assertNotIn("public:projection", canonical(row["prompt"]))
                    self.assertNotIn("fixture review", canonical(row["prompt"]))
                    self.assertNotIn("fixture review", row["metadata_json"])
            self.assertEqual(exported_ids, set(offline["passed"]))
            # FIM variants keep a verifiable source parent link in the export.
            linked = [row for row in offline["associations"].values()
                      if row.get("source_parent_ref")]
            self.assertTrue(any(row["source_parent_ref"] in exported_ids for row in linked))
            # No group spans more than one JSONL split.
            self.assertTrue(all(len(splits) == 1 for splits in audit["groups"].values()))

            # Raw derived views and the export keep training eligibility false.
            for view in result["views"]:
                self.assertIs(view["training_eligible"], False)
                self.assertIs(view["admission"]["training_eligible"], False)
                self.assertIs(view["admission"]["formal_export_allowed"], False)

            # The existing formal view gate is untouched: a raw candidate view
            # is still rejected by admit_view for its teacher-assigned purpose.
            raw_candidates = [
                row for row in self.store.records("raw")
                if row.get("kind") == "lw-view-record"
                and row.get("purpose") == "candidate_training"
            ]
            self.assertTrue(raw_candidates)
            raw_index = build_view_source_index(raw_candidates)
            formal_reasons = admit_view(raw_candidates[0], raw_index)
            self.assertTrue(any(str(reason).startswith("purpose_not_admitted:")
                                for reason in formal_reasons), formal_reasons)
            for row in self.store.records("raw"):
                if isinstance(row, dict) and "training_eligible" in row:
                    self.assertIsNot(row["training_eligible"], True)


if __name__ == "__main__":
    unittest.main()
