"""Offline deterministic tests for the P0-05a PY1-PY6 acceptance set.

Every case (family of tests per the proposal row) is covered by at least:
positive example passes with hardcoded expected observations, the proposal
error variant is recognized as wrong by the observer, and removing the
case's designated R/F evidence yields an explicit PENDING decision with the
handoff obligations preserved. Assertions are exact literals; no test is
skipped and none is tautological.

No network, no model/teacher calls, no ``.env`` or secret reads, no access
to ``reports/data_factory/runs/``. Every result asserts
``training_eligible=False``.
"""
from __future__ import annotations

import unittest

from data_factory import py1_6_acceptance as p16


PY1_POSITIVE_OBS = {
    'overflow_at_max': {'err': 'OverflowError:受检加法溢出: 2147483647 + 1 = 2147483648'},
    'reject_bool_operand': {'err': 'TypeError:精确整型装载：bool 与非 int 均拒绝'},
    'within_range': {'ok': 2147483647},
}
PY1_VARIANT_OBS = {
    'overflow_at_max': {'ok': 2147483648},
    'reject_bool_operand': {'ok': 2},
    'within_range': {'ok': 2147483647},
}
PY1_VARIANT_VIOLATIONS = ('overflow_at_max', 'reject_bool_operand')

PY2_POSITIVE_OBS = {
    'absent_key': {'ok': 'missing'},
    'explicit_null': {'ok': 'null'},
    'zero_value': {'ok': 'value'},
}
PY2_GET_OBS = {
    'absent_key': {'ok': 'missing'},
    'explicit_null': {'ok': 'missing'},
    'zero_value': {'ok': 'value'},
}
PY2_OR_OBS = {
    'absent_key': {'ok': 'missing'},
    'explicit_null': {'ok': 'missing'},
    'zero_value': {'ok': 'missing'},
}

PY3_POSITIVE_OBS = {
    'returned_count': {'ok': 2},
    'alias_sees_removed': {'ok': [1, 3]},
    'alias_identity_kept': {'ok': True},
}
PY3_VARIANT_OBS = {
    'returned_count': {'ok': 2},
    'alias_sees_removed': {'ok': [2, 1, 2, 3]},
    'alias_identity_kept': {'ok': True},
}

PY4_POSITIVE_OBS = {
    'result': {'ok': 3},
    'pull_count': {'ok': 2},
}
PY4_VARIANT_OBS = {
    'result': {'err': 'ValueError:source pull failed'},
    'pull_count': {'ok': 3},
}

PY5_POSITIVE_OBS = {
    'success_value': {'ok': 'ok'},
    'success_close_count': {'ok': 1},
    'failure_error': {'err': 'RuntimeError:read failed'},
    'failure_close_count': {'ok': 1},
}
PY5_VARIANT_OBS = {
    'success_value': {'ok': 'ok'},
    'success_close_count': {'ok': 1},
    'failure_error': {'err': 'RuntimeError:read failed'},
    'failure_close_count': {'ok': 0},
}

PY6_POSITIVE_OBS = {
    'alpha_default_is_module_sentinel': {'ok': True},
    'beta_default_is_module_sentinel': {'ok': True},
    'sentinels_distinct': {'ok': True},
    'hit_returns_stored_value': {'ok': 7},
    'alpha_miss_returns_alpha_sentinel': {'ok': True},
    'beta_miss_returns_beta_sentinel': {'ok': True},
    'cross_sentinel_value_preserved': {'ok': True},
    'default_stable_across_calls': {'ok': True},
}
PY6_NEW_OBJECT_OBS = {
    'alpha_default_is_module_sentinel': {'ok': False},
    'beta_default_is_module_sentinel': {'ok': False},
    'sentinels_distinct': {'ok': True},
    'hit_returns_stored_value': {'ok': 7},
    'alpha_miss_returns_alpha_sentinel': {'ok': False},
    'beta_miss_returns_beta_sentinel': {'ok': False},
    'cross_sentinel_value_preserved': {'ok': True},
    'default_stable_across_calls': {'ok': False},
}
PY6_NEW_OBJECT_VIOLATIONS = (
    'alpha_default_is_module_sentinel',
    'beta_default_is_module_sentinel',
    'alpha_miss_returns_alpha_sentinel',
    'beta_miss_returns_beta_sentinel',
    'default_stable_across_calls',
)
PY6_WRONG_IMPORT_OBS = {
    'alpha_default_is_module_sentinel': {'ok': True},
    'beta_default_is_module_sentinel': {'ok': False},
    'sentinels_distinct': {'ok': True},
    'hit_returns_stored_value': {'ok': 7},
    'alpha_miss_returns_alpha_sentinel': {'ok': True},
    'beta_miss_returns_beta_sentinel': {'ok': False},
    'cross_sentinel_value_preserved': {'ok': True},
    'default_stable_across_calls': {'ok': True},
}
PY6_WRONG_IMPORT_VIOLATIONS = (
    'beta_default_is_module_sentinel',
    'beta_miss_returns_beta_sentinel',
)


class PyAcceptanceMixin:
    """Shared assertions for the evidence-removal and spec-shape checks."""

    def assert_pending_result(self, result, case_id, evidence_name, handoff):
        self.assertEqual(result.case_id, case_id)
        self.assertEqual(result.status, p16.PENDING)
        self.assertEqual(result.removed_evidence, (evidence_name,))
        self.assertEqual(result.positive_violations, ())
        self.assertEqual(result.variant_violations, ())
        self.assertEqual(result.handoff_obligations, handoff)
        self.assertFalse(result.training_eligible)


class Py1AcceptanceTests(PyAcceptanceMixin, unittest.TestCase):
    """PY1 补全受检加法：2147483647+1 报 Overflow，True 不通过精确整型装载。"""

    def test_positive_reference_passes(self):
        obs = p16.observe('PY1', 'reference')
        self.assertEqual(obs, PY1_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY1', obs), ())

    def test_positive_alternative_equivalent(self):
        obs = p16.observe('PY1', 'alternative')
        self.assertEqual(obs, PY1_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY1', obs), ())

    def test_error_variant_recognized(self):
        obs = p16.observe('PY1', 'variant_arbitrary_precision')
        self.assertEqual(obs, PY1_VARIANT_OBS)
        self.assertEqual(p16.assess('PY1', obs), PY1_VARIANT_VIOLATIONS)

    def test_evidence_removal_pending(self):
        result = p16.check_acceptance('PY1', removed_evidence={'value-range'})
        self.assert_pending_result(result, 'PY1', 'value-range', ('range 和 checked 到 L3',))

    def test_unknown_evidence_rejected(self):
        with self.assertRaises(p16.AcceptanceError):
            p16.check_acceptance('PY1', removed_evidence={'ownership'})

    def test_spec_matches_proposal(self):
        spec = p16.case_spec('PY1')
        self.assertEqual(spec.evidence.kind, 'R')
        self.assertEqual(spec.evidence.name, 'value-range')
        self.assertEqual(spec.handoff_obligations, ('range 和 checked 到 L3',))
        self.assertIn('无限精度直接相加', spec.proposal_row)
        self.assertIn('range 和 checked 到 L3', spec.proposal_row)


class Py2AcceptanceTests(PyAcceptanceMixin, unittest.TestCase):
    """PY2 修复缺失：{}、{k:None}、{k:0} 分得三态。"""

    def test_positive_reference_passes(self):
        obs = p16.observe('PY2', 'reference')
        self.assertEqual(obs, PY2_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY2', obs), ())

    def test_positive_alternative_equivalent(self):
        obs = p16.observe('PY2', 'alternative')
        self.assertEqual(obs, PY2_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY2', obs), ())

    def test_error_variants_recognized(self):
        get_obs = p16.observe('PY2', 'variant_get_merge')
        self.assertEqual(get_obs, PY2_GET_OBS)
        self.assertEqual(p16.assess('PY2', get_obs), ('explicit_null',))
        or_obs = p16.observe('PY2', 'variant_or_merge')
        self.assertEqual(or_obs, PY2_OR_OBS)
        self.assertEqual(p16.assess('PY2', or_obs), ('explicit_null', 'zero_value'))

    def test_evidence_removal_pending(self):
        result = p16.check_acceptance('PY2', removed_evidence={'null-value-policy'})
        self.assert_pending_result(result, 'PY2', 'null-value-policy', ('保留哨兵语义',))

    def test_unknown_evidence_rejected(self):
        with self.assertRaises(p16.AcceptanceError):
            p16.check_acceptance('PY2', removed_evidence={'value-range'})

    def test_spec_matches_proposal(self):
        spec = p16.case_spec('PY2')
        self.assertEqual(spec.evidence.kind, 'R')
        self.assertEqual(spec.evidence.name, 'null-value-policy')
        self.assertEqual(spec.handoff_obligations, ('保留哨兵语义',))
        self.assertIn('用 get 或 or 合并', spec.proposal_row)
        self.assertIn('保留哨兵语义', spec.proposal_row)


class Py3AcceptanceTests(PyAcceptanceMixin, unittest.TestCase):
    """PY3 原地删除：[2,1,2,3] 另一引用见 [1,3]，返回 2。"""

    def test_positive_reference_passes(self):
        obs = p16.observe('PY3', 'reference')
        self.assertEqual(obs, PY3_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY3', obs), ())

    def test_positive_alternative_equivalent(self):
        obs = p16.observe('PY3', 'alternative')
        self.assertEqual(obs, PY3_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY3', obs), ())

    def test_error_variant_recognized(self):
        obs = p16.observe('PY3', 'variant_local_reassign')
        self.assertEqual(obs, PY3_VARIANT_OBS)
        self.assertEqual(p16.assess('PY3', obs), ('alias_sees_removed',))

    def test_evidence_removal_pending(self):
        result = p16.check_acceptance('PY3', removed_evidence={'identity-requirement'})
        self.assert_pending_result(result, 'PY3', 'identity-requirement', ('effects 必达',))

    def test_unknown_evidence_rejected(self):
        with self.assertRaises(p16.AcceptanceError):
            p16.check_acceptance('PY3', removed_evidence={'iteration-protocol'})

    def test_spec_matches_proposal(self):
        spec = p16.case_spec('PY3')
        self.assertEqual(spec.evidence.kind, 'R')
        self.assertEqual(spec.evidence.name, 'identity-requirement')
        self.assertEqual(spec.handoff_obligations, ('effects 必达',))
        self.assertIn('只给局部变量重新赋值', spec.proposal_row)
        self.assertIn('effects 必达', spec.proposal_row)


class Py4AcceptanceTests(PyAcceptanceMixin, unittest.TestCase):
    """PY4 惰性续写：迭代 0,3,抛错，返回 3 且只拉两次。"""

    def test_positive_reference_passes(self):
        obs = p16.observe('PY4', 'reference')
        self.assertEqual(obs, PY4_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY4', obs), ())

    def test_positive_alternative_equivalent(self):
        obs = p16.observe('PY4', 'alternative')
        self.assertEqual(obs, PY4_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY4', obs), ())

    def test_error_variant_recognized(self):
        obs = p16.observe('PY4', 'variant_eager_list')
        self.assertEqual(obs, PY4_VARIANT_OBS)
        self.assertEqual(p16.assess('PY4', obs), ('result', 'pull_count'))

    def test_evidence_removal_pending(self):
        result = p16.check_acceptance('PY4', removed_evidence={'iteration-protocol'})
        self.assert_pending_result(result, 'PY4', 'iteration-protocol', ('传 pull 条款',))

    def test_unknown_evidence_rejected(self):
        with self.assertRaises(p16.AcceptanceError):
            p16.check_acceptance('PY4', removed_evidence={'null-value-policy'})

    def test_spec_matches_proposal(self):
        spec = p16.case_spec('PY4')
        self.assertEqual(spec.evidence.kind, 'F')
        self.assertEqual(spec.evidence.name, 'iteration-protocol')
        self.assertEqual(spec.handoff_obligations, ('传 pull 条款',))
        self.assertIn('先转 list', spec.proposal_row)
        self.assertIn('传 pull 条款', spec.proposal_row)


class Py5AcceptanceTests(PyAcceptanceMixin, unittest.TestCase):
    """PY5 资源与失败：读取失败仍关闭一次，保留原异常。"""

    def test_positive_reference_passes(self):
        obs = p16.observe('PY5', 'reference')
        self.assertEqual(obs, PY5_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY5', obs), ())

    def test_positive_alternative_equivalent(self):
        obs = p16.observe('PY5', 'alternative')
        self.assertEqual(obs, PY5_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY5', obs), ())

    def test_error_variant_recognized(self):
        obs = p16.observe('PY5', 'variant_success_path_only')
        self.assertEqual(obs, PY5_VARIANT_OBS)
        self.assertEqual(p16.assess('PY5', obs), ('failure_close_count',))

    def test_evidence_removal_pending(self):
        result = p16.check_acceptance('PY5', removed_evidence={'ownership'})
        self.assert_pending_result(result, 'PY5', 'ownership', ('失败清理不能被裁剪',))

    def test_unknown_evidence_rejected(self):
        with self.assertRaises(p16.AcceptanceError):
            p16.check_acceptance('PY5', removed_evidence={'definition'})

    def test_spec_matches_proposal(self):
        spec = p16.case_spec('PY5')
        self.assertEqual(spec.evidence.kind, 'F')
        self.assertEqual(spec.evidence.name, 'ownership')
        self.assertEqual(spec.handoff_obligations, ('失败清理不能被裁剪',))
        self.assertIn('仅成功路径 close', spec.proposal_row)
        self.assertIn('失败清理不能被裁剪', spec.proposal_row)


class Py6AcceptanceTests(PyAcceptanceMixin, unittest.TestCase):
    """PY6 真实模块补全：两模块同名哨兵，默认值与指定模块对象身份相同。"""

    def test_positive_reference_passes(self):
        obs = p16.observe('PY6', 'reference')
        self.assertEqual(obs, PY6_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY6', obs), ())

    def test_positive_alternative_equivalent(self):
        obs = p16.observe('PY6', 'alternative')
        self.assertEqual(obs, PY6_POSITIVE_OBS)
        self.assertEqual(p16.assess('PY6', obs), ())

    def test_error_variants_recognized(self):
        new_object_obs = p16.observe('PY6', 'variant_new_object')
        self.assertEqual(new_object_obs, PY6_NEW_OBJECT_OBS)
        self.assertEqual(p16.assess('PY6', new_object_obs), PY6_NEW_OBJECT_VIOLATIONS)
        wrong_import_obs = p16.observe('PY6', 'variant_wrong_import')
        self.assertEqual(wrong_import_obs, PY6_WRONG_IMPORT_OBS)
        self.assertEqual(p16.assess('PY6', wrong_import_obs), PY6_WRONG_IMPORT_VIOLATIONS)

    def test_evidence_removal_pending(self):
        result = p16.check_acceptance('PY6', removed_evidence={'definition'})
        self.assert_pending_result(
            result, 'PY6', 'definition', ('L0 查回后 L1 恢复', 'L3 用原符号'))

    def test_unknown_evidence_rejected(self):
        with self.assertRaises(p16.AcceptanceError):
            p16.check_acceptance('PY6', removed_evidence={'value-range'})

    def test_spec_matches_proposal(self):
        spec = p16.case_spec('PY6')
        self.assertEqual(spec.evidence.kind, 'F')
        self.assertEqual(spec.evidence.name, 'definition')
        self.assertEqual(spec.handoff_obligations, ('L0 查回后 L1 恢复', 'L3 用原符号'))
        self.assertIn('新建 object 或误导入', spec.proposal_row)
        self.assertIn('L0 查回后 L1 恢复', spec.proposal_row)


class SuiteTests(unittest.TestCase):
    """Whole-set behavior: all six cases, guardrails, and the removal matrix."""

    def test_all_six_cases_pass_in_clean_state(self):
        results = p16.run_all()
        self.assertEqual(len(results), 6)
        self.assertEqual([r.case_id for r in results], list(p16.CASE_ORDER))
        self.assertEqual([r.status for r in results], ['pass'] * 6)
        for result in results:
            self.assertEqual(result.positive_violations, ())
            for _key, violations in result.variant_violations:
                self.assertTrue(violations)
            self.assertFalse(result.training_eligible)

    def test_removed_evidence_matrix(self):
        removals = {
            case_id: frozenset({p16.case_spec(case_id).evidence.name})
            for case_id in p16.CASE_ORDER
        }
        results = p16.run_all(removed_evidence=removals)
        self.assertEqual([r.status for r in results], ['pending'] * 6)
        for case_id, result in zip(p16.CASE_ORDER, results):
            self.assertEqual(
                result.handoff_obligations, p16.case_spec(case_id).handoff_obligations)
            self.assertEqual(result.positive_violations, ())
            self.assertEqual(result.variant_violations, ())

    def test_module_guardrails(self):
        self.assertFalse(p16.TRAINING_ELIGIBLE)
        self.assertEqual(
            p16.PROPOSAL_PATH,
            'docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PRODUCTION_PROPOSAL.md')
        for case_id in p16.CASE_ORDER:
            spec = p16.case_spec(case_id)
            self.assertTrue(spec.positive_keys)
            self.assertTrue(spec.variant_keys)
            for key in list(spec.positive_keys) + list(spec.variant_keys):
                self.assertEqual(set(p16.observe(case_id, key)), set(spec.probes))
