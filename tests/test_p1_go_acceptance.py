"""P1-01d offline Go acceptance and handoff tests."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from data_factory import go1_6_acceptance as go


class GoAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = cls.enterClassContext(go.GoAcceptance())

    def assert_positive(self, case_id, expected):
        result = go.check_acceptance(self.runner, case_id)
        self.assertEqual(result.status, 'pass')
        self.assertEqual(result.positive_violations, (('reference', ()), ('alternative', ())))
        self.assertIs(result.training_eligible, False)
        self.assertEqual(result.handoff['schema'], 'lw_handoff_01')
        self.assertIs(result.handoff['require_fidelity'], True)
        for key in ('reference', 'alternative'):
            with self.subTest(candidate=key):
                self.assertEqual(self.runner.observe(case_id, key, result.handoff), expected)
        return result.handoff

    def assert_variants(self, case_id, expected):
        result = go.check_acceptance(self.runner, case_id)
        self.assertEqual(
            result.variant_violations,
            tuple((key, violations) for key, _, violations in expected),
        )
        for key, observation, violations in expected:
            with self.subTest(candidate=key):
                actual = self.runner.observe(case_id, key, result.handoff)
                self.assertEqual(actual, observation)
                self.assertEqual(go.assess(case_id, actual), violations)

    def assert_pending(self, case_id, kind, evidence, obligations):
        self.assertEqual(go.case_spec(case_id).evidence.kind, kind)
        with patch.object(self.runner, 'observe') as observe, patch.object(
            self.runner, 'recover_build_target',
        ) as recover:
            result = go.check_acceptance(self.runner, case_id, removed_evidence={evidence})
        observe.assert_not_called()
        recover.assert_not_called()
        self.assertEqual(result.case_id, case_id)
        self.assertEqual(result.status, 'pending')
        self.assertEqual(result.removed_evidence, (evidence,))
        self.assertEqual(result.handoff_obligations, obligations)
        self.assertIsNone(result.handoff)
        self.assertEqual(result.positive_violations, ())
        self.assertEqual(result.variant_violations, ())
        self.assertIs(result.training_eligible, False)

    def test_go1_positive(self):
        handoff = self.assert_positive('GO1', {'missing': [0, False], 'stored_zero': [0, True]})
        self.assertEqual(handoff['steps'][-1]['in'], ['value', 'present'])
        self.assertEqual(handoff['steps'][-1]['checks'], ['returnOrder'])
        self.assertEqual(handoff['terms']['returnOrder'], '两个返回值按数值、存在标记的顺序交接')

    def test_go1_variant(self):
        self.assert_variants('GO1', [
            ('zero_means_missing', {'missing': [0, False], 'stored_zero': [0, False]},
             ('stored_zero',)),
        ])
        self.assertEqual(go.assess('GO1', {'missing': [False, 0], 'stored_zero': [0, True]}),
                         ('missing',))

    def test_go1_removed_evidence(self):
        self.assert_pending('GO1', 'R', 'two-return-contract', (
            '两个返回值按数值、存在标记的顺序交接',
        ))

    def test_go1_l3_rejects_reordered_handoff(self):
        handoff = deepcopy(go.check_acceptance(self.runner, 'GO1').handoff)
        handoff['steps'][-1]['in'] = ['present', 'value']
        with self.assertRaisesRegex(ValueError, 'changed return order'):
            self.runner.observe('GO1', 'reference', handoff)

    def test_go2_positive(self):
        handoff = self.assert_positive('GO2', {
            'tight': {'length': 2, 'returned': [1, 3], 'alias_prefix': [1, 3], 'alias_length': 4},
            'spare': {'length': 2, 'returned': [1, 3], 'alias_prefix': [1, 3], 'alias_length': 4},
        })
        self.assertEqual(handoff['steps'][-1]['checks'], ['returnLength'])
        self.assertEqual(handoff['steps'][-1]['effects'], ['sharedPrefix'])
        self.assertEqual(handoff['terms']['returnLength'], '返回删除后的短片，长度为保留元素数')
        self.assertEqual(handoff['terms']['sharedPrefix'], '把保留元素写入原底层数组，第二别名可见相同前缀')

    def test_go2_variants(self):
        new_slice = {
            'tight': {'length': 2, 'returned': [1, 3], 'alias_prefix': [2, 1], 'alias_length': 4},
            'spare': {'length': 2, 'returned': [1, 3], 'alias_prefix': [2, 1], 'alias_length': 4},
        }
        local_truncate = {
            'tight': {'length': 2, 'returned': [2, 1], 'alias_prefix': [2, 1], 'alias_length': 4},
            'spare': {'length': 2, 'returned': [2, 1], 'alias_prefix': [2, 1], 'alias_length': 4},
        }
        self.assert_variants('GO2', [
            ('new_slice', new_slice, ('tight', 'spare')),
            ('local_truncate', local_truncate, ('tight', 'spare')),
        ])

    def test_go2_removed_evidence(self):
        self.assert_pending('GO2', 'F', 'slice-signature', (
            '返回删除后的短片，长度为保留元素数', '把保留元素写入原底层数组，第二别名可见相同前缀',
        ))

    def test_go3_positive(self):
        handoff = self.assert_positive('GO3', {'interface_is_nil': False, 'dynamic_type': '*main.E'})
        self.assertEqual(handoff['terms']['dynamicType'],
                         '接口持有 nil 的 *E，动态类型仍为 *E，普通接口比较为非 nil')

    def test_go3_variant(self):
        self.assert_variants('GO3', [
            ('reflect_nil', {'interface_is_nil': True, 'dynamic_type': '*main.E'},
             ('interface_is_nil',)),
        ])

    def test_go3_removed_evidence(self):
        self.assert_pending('GO3', 'F', 'interface-definition', (
            '接口持有 nil 的 *E，动态类型仍为 *E，普通接口比较为非 nil',
        ))

    def test_go4_positive(self):
        handoff = self.assert_positive('GO4', {'written': [1], 'error_index': 1, 'close_count': 1})
        self.assertEqual(handoff['steps'][-1]['effects'], ['writtenPrefix', 'closeOnce'])
        self.assertEqual(handoff['terms']['writtenPrefix'], '只保留首错前已成功写入的前缀')
        self.assertEqual(handoff['terms']['closeOnce'], '退出时关闭一次，包括首错退出')

    def test_go4_variants(self):
        self.assert_variants('GO4', [
            ('write_before_check', {'written': [1, -1], 'error_index': 1, 'close_count': 1},
             ('written',)),
            ('omit_close', {'written': [1], 'error_index': 1, 'close_count': 0}, ('close_count',)),
        ])

    def test_go4_removed_evidence(self):
        self.assert_pending('GO4', 'R', 'cleanup-responsibility', (
            '在首个负值处返回其索引', '只保留首错前已成功写入的前缀', '退出时关闭一次，包括首错退出',
        ))

    def test_go5_positive(self):
        handoff = self.assert_positive('GO5', {
            'bac': ['a', 'b', 'c'], 'cba': ['a', 'b', 'c'], 'acb': ['a', 'b', 'c'],
        })
        self.assertEqual(handoff['terms']['mapOrder'],
                         '每种插入顺序都按升序返回键，map 直接遍历无法保证排序')

    def test_go5_fixed_reverse_variant(self):
        self.assert_variants('GO5', [
            ('reverse_order', {'bac': ['c', 'b', 'a'], 'cba': ['c', 'b', 'a'], 'acb': ['c', 'b', 'a']},
             ('bac', 'cba', 'acb')),
        ])

    def test_go5_direct_range(self):
        handoff = go.check_acceptance(self.runner, 'GO5').handoff
        actual = self.runner.observe('GO5', 'direct_range', handoff)
        self.assertEqual(set(actual), {'bac', 'cba', 'acb'})
        mismatches = []
        for probe in ('bac', 'cba', 'acb'):
            self.assertCountEqual(actual[probe], ['a', 'b', 'c'])
            # Native iteration may happen to produce sorted keys in a given run.
            if actual[probe] != ['a', 'b', 'c']:
                mismatches.append(probe)
        self.assertEqual(go.assess('GO5', actual), tuple(mismatches))

    def test_go5_removed_evidence(self):
        self.assert_pending('GO5', 'R', 'sort-requirement', (
            '每种插入顺序都按升序返回键，map 直接遍历无法保证排序',
        ))

    def test_go6_positive(self):
        handoff = self.assert_positive('GO6', {'baseline': 'alpha', 'alternate_target': 'beta'})
        self.assertEqual(handoff['terms']['baselineTag'], '按构建目标使用 Go 标签 accept_alpha')
        self.assertEqual(handoff['terms']['alternateTag'], '按构建目标使用 Go 标签 accept_beta')
        self.assertEqual(handoff['terms']['activeImplementation'], 'L3 使用明确标签选中的同包实现')

    def test_go6_variant(self):
        self.assert_variants('GO6', [
            ('hardcode_other_target', {'baseline': 'beta', 'alternate_target': 'beta'}, ('baseline',)),
        ])

    def test_go6_removed_evidence(self):
        self.assert_pending('GO6', 'F', 'build-tags', (
            'L0 查回构建目标后交由 L1 恢复', 'L3 使用明确标签选中的同包实现',
        ))

    def test_go6_l0_recovery_restores_l1_and_l3(self):
        restored = self.runner.recover_build_target()
        self.assertEqual(restored, ('accept_alpha', 'accept_beta'))
        result = go.check_acceptance(
            self.runner, 'GO6', removed_evidence={'build-tags'}, recovered_target=restored,
        )
        self.assertEqual(result.status, 'pass')
        self.assertEqual(result.removed_evidence, ())
        self.assertEqual(result.positive_violations, (('reference', ()), ('alternative', ())))
        self.assertEqual(result.handoff['terms']['targetSelection'], 'L0 查回构建目标后交由 L1 恢复')
        self.assertEqual(self.runner.observe('GO6', 'reference', result.handoff),
                         {'baseline': 'alpha', 'alternate_target': 'beta'})
        self.assertIs(result.training_eligible, False)

    def test_go6_incomplete_recovery_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'recorded baseline and alternate build tags'):
            go.check_acceptance(
                self.runner, 'GO6', removed_evidence={'build-tags'}, recovered_target=('accept_alpha',),
            )
