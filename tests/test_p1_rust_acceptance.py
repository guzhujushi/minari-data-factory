"""Independent offline assertions for the proposal's six Rust acceptance rows."""
import unittest
from unittest.mock import patch

from data_factory import rs1_6_acceptance as rs


class RustAcceptanceTests(unittest.TestCase):
    def check_positive(self, case_id, expected, *, requires=(), ensures, effects=()):
        for candidate in ('reference', 'alternative'):
            with self.subTest(candidate=candidate):
                observed = rs.observe(case_id, candidate)
                self.assertEqual(observed, expected)
                self.assertEqual(rs.assess(case_id, observed), ())

        result = rs.check_acceptance(case_id)
        self.assertEqual(result.status, 'PASS')
        self.assertIs(result.missing, None)
        self.assertIs(result.training_eligible, False)
        self.assertEqual(result.positive_violations, (('reference', ()), ('alternative', ())))
        self.assertEqual(result.obligations, requires + ensures + effects)

        handoff = result.handoff
        self.assertEqual(handoff['schema'], 'lw_handoff_01')
        self.assertIs(handoff['require_fidelity'], True)
        self.assertEqual(handoff['return'], 'result')
        self.assertEqual(len(handoff['steps']), 1)
        self.assertEqual(tuple(handoff['terms'].values()), requires + ensures + effects)
        step = handoff['steps'][0]
        for field, clauses in (('rules', requires), ('checks', ensures + effects), ('effects', effects)):
            self.assertEqual(tuple(handoff['terms'][ref] for ref in step[field]), clauses)

    def check_variant(self, case_id, expected, violations):
        observed = rs.observe(case_id, 'variant')
        self.assertEqual(observed, expected)
        self.assertEqual(rs.assess(case_id, observed), violations)

    def check_missing(self, case_id, kind, name, obligations):
        with patch.object(rs, '_handoff') as handoff, patch.object(rs, 'observe') as observe:
            result = rs.check_acceptance(case_id, removed_evidence={name})
        handoff.assert_not_called()
        observe.assert_not_called()
        self.assertEqual(result.status, 'PENDING')
        self.assertEqual((result.missing.kind, result.missing.name), (kind, name))
        self.assertEqual(result.obligations, obligations)
        self.assertIsNone(result.handoff)
        self.assertEqual(result.positive_violations, ())
        self.assertEqual(result.variant_violations, ())
        self.assertIs(result.training_eligible, False)

    def test_rs1_positive(self):
        self.check_positive(
            'RS1', {'checks_on.overflow': 'Err', 'checks_off.overflow': 'Err'},
            requires=('输入为有符号 32 位整数',),
            ensures=('精确和溢出时走 Err 分支，两种溢出检查配置结果一致',),
        )

    def test_rs1_wrapping_variant(self):
        self.check_variant('RS1', {'checks_on.overflow': 'Ok(-2147483648)',
                                   'checks_off.overflow': 'Ok(-2147483648)'},
                           ('checks_on.overflow', 'checks_off.overflow'))

    def test_rs1_missing_toolchain(self):
        self.check_missing('RS1', 'T', 'toolchain', (
            '输入为有符号 32 位整数', '精确和溢出时走 Err 分支，两种溢出检查配置结果一致',
        ))

    def test_rs2_positive(self):
        self.check_positive(
            'RS2', {'split': 'Boundary', 'whole': (2, True), 'invalid_tail': 'Invalid'},
            requires=('偏移量按 UTF-8 字节计',),
            ensures=('先验证整个输入，非法 UTF-8 返回 Invalid',
                     '非字符边界返回 Boundary，成功时返回源输入的借用片'),
        )

    def test_rs2_slice_first_variant(self):
        self.check_variant('RS2', {'split': 'Invalid', 'whole': (2, True), 'invalid_tail': (2, True)},
                           ('split', 'invalid_tail'))

    def test_rs2_missing_offset_unit(self):
        self.check_missing('RS2', 'R', 'offset_unit', (
            '偏移量按 UTF-8 字节计', '先验证整个输入，非法 UTF-8 返回 Invalid',
            '非字符边界返回 Boundary，成功时返回源输入的借用片',
        ))

    def test_rs2_local_reference_compile_rejection(self):
        status, codes = rs.compile_rejection('RS2')
        self.assertEqual(status, 1)
        self.assertEqual(codes, ('E0515',))

    def test_rs3_positive(self):
        self.check_positive(
            'RS3', {'events': ('open', 'drop')},
            requires=('拥有值的类型不实现 Copy',),
            ensures=('拥有状态转为 consumed，只消费一次',),
            effects=('同一资源执行一次 Drop',),
        )

    def test_rs3_duplicate_resource_variant(self):
        self.check_variant('RS3', {'events': ('open', 'open', 'drop', 'drop')}, ('events',))

    def test_rs3_missing_copy_type(self):
        self.check_missing('RS3', 'F', 'copy_type', (
            '拥有值的类型不实现 Copy', '拥有状态转为 consumed，只消费一次', '同一资源执行一次 Drop',
        ))

    def test_rs3_use_after_move_compile_rejection(self):
        status, codes = rs.compile_rejection('RS3')
        self.assertEqual(status, 1)
        self.assertEqual(codes, ('E0382',))

    def test_rs4_positive(self):
        self.check_positive(
            'RS4', {'missing': 'Missing', 'null': 'Null', 'zero': ('Value', 0)},
            ensures=('None 映射 Missing，Some(None) 映射 Null，Some(Some(v)) 映射 Value(v)',),
        )

    def test_rs4_merge_layers_variant(self):
        self.check_variant('RS4', {'missing': 'Missing', 'null': 'Missing', 'zero': ('Value', 0)},
                           ('null',))

    def test_rs4_missing_business_mapping(self):
        self.check_missing('RS4', 'R', 'business_mapping', (
            'None 映射 Missing，Some(None) 映射 Null，Some(Some(v)) 映射 Value(v)',
        ))

    def test_rs5_positive(self):
        self.check_positive(
            'RS5', {'outcome': ('Err', -1), 'writes': (1,), 'drops': 1},
            requires=('调用接收 Writer 的所有权',),
            ensures=('遇首负立即返回 Err，携带该负值',),
            effects=('保留首错前的成功写入', 'Writer 在退出时释放一次'),
        )

    def test_rs5_ignore_error_variant(self):
        self.check_variant('RS5', {'outcome': 'Ok', 'writes': (1, 2), 'drops': 1},
                           ('outcome', 'writes'))

    def test_rs5_missing_resource_ownership(self):
        self.check_missing('RS5', 'F', 'resource_ownership', (
            '调用接收 Writer 的所有权', '遇首负立即返回 Err，携带该负值',
            '保留首错前的成功写入', 'Writer 在退出时释放一次',
        ))

    def test_rs6_positive(self):
        self.check_positive(
            'RS6', {'default.selected': False, 'default.marker': 'default',
                    'alternate.selected': True, 'alternate.marker': 'alternate'},
            requires=('使用目标 crate rs6_fixture、符号 rs6_fixture::completion::marker 及实际构建的 feature 配置',),
            ensures=('默认配置与启用 alternate 分别由同名函数返回各自标记',),
        )

    def test_rs6_default_implementation_variant(self):
        self.check_variant('RS6', {'default.selected': False, 'default.marker': 'default',
                                   'alternate.selected': True, 'alternate.marker': 'default'},
                           ('alternate.marker',))

    def test_rs6_missing_features(self):
        self.check_missing('RS6', 'F', 'features', (
            '使用目标 crate rs6_fixture、符号 rs6_fixture::completion::marker 及实际构建的 feature 配置',
            '默认配置与启用 alternate 分别由同名函数返回各自标记',
        ))
