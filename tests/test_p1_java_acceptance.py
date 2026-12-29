"""Java §8 acceptance: real compile/run, fixed oracles and offline handoffs."""

from functools import cache
import unittest
from unittest.mock import patch

from data_factory import ja1_6_acceptance as ja


@cache
def completed_case(case_id):
    return ja.check_acceptance(case_id)


class JavaAcceptanceChecks:
    """Run the same three checks for each literal case definition below."""

    def assert_l3_handoff(self, result, terms, checks, rules):
        binding = {'rules': rules} if rules else {}
        self.assertEqual(result.l3_handoff, {
            'schema': 'lw_handoff_01',
            'steps': [{
                'do': self.title,
                'in': self.inputs,
                'out': 'outcome',
                'checks': checks,
                **self.effects,
                **binding,
            }],
            'terms': terms,
            'return': 'outcome',
            'require_fidelity': True,
        })
        self.assertEqual(result.l2_plan['steps'], result.l3_handoff['steps'])
        self.assertEqual(result.l1_bcs['terms'], terms)
        self.assertEqual(result.l1_bcs['requires'], rules)
        self.assertIs(result.training_eligible, False)
        self.assertIs(result.formal_export_enabled, False)

    def test_positive_reference_and_alternative(self):
        result = completed_case(self.case_id)
        self.assertEqual(result.status, 'pass')
        self.assertIsNone(result.missing_evidence)
        for candidate in ('reference', 'alternative'):
            with self.subTest(candidate=candidate):
                self.assertEqual(result.observations[candidate], self.positive)
                self.assertEqual(result.violations[candidate], ())
        terms = self.obligations | self.resolved_terms | {self.evidence[1]: self.evidence_statement}
        self.assert_l3_handoff(result, terms, self.checks + list(self.resolved_terms), [self.evidence[1]])
        facts = result.l1_bcs['facts']
        self.assertEqual(facts[self.evidence[1]], {
            'value': self.evidence_statement,
            'knowledge': 'KNOWN',
            'refs': [self.evidence[1]],
            'critical': True,
        })
        if self.resolved_terms:
            self.assertEqual(facts['resolvedDispatch'], {
                'value': 'Dependency.f(Ljava/lang/Integer;)Ljava/lang/String;',
                'knowledge': 'KNOWN',
                'refs': ['dependencyClass'],
                'critical': True,
            })

    def test_error_variant_compiles_executes_and_is_detected(self):
        result = completed_case(self.case_id)
        self.assertEqual(result.observations['variant'], self.wrong)
        self.assertEqual(result.violations['variant'], self.wrong_probes)

    def test_removed_evidence_suspends_and_preserves_obligations(self):
        with patch.object(ja, 'observe', side_effect=AssertionError('missing evidence reached Java')):
            result = ja.check_acceptance(self.case_id, removed_evidence={self.evidence[1]})
        self.assertEqual(result.status, 'pending')
        self.assertEqual(result.missing_evidence, self.evidence)
        self.assertEqual(result.observations, {})
        self.assertEqual(result.violations, {})
        self.assertEqual(result.l1_bcs['facts'], {})
        self.assert_l3_handoff(result, self.obligations, self.checks, [])

    effects = {}
    resolved_terms = {}


class JA1Tests(JavaAcceptanceChecks, unittest.TestCase):
    case_id = 'JA1'
    title = '受检加法'
    inputs = ['left', 'right']
    positive = {'overflow': 'Overflow', 'zero': '0'}
    wrong = {'overflow': '-2147483648', 'zero': '0'}
    wrong_probes = ('overflow',)
    evidence = ('R', 'overflowPolicy')
    evidence_statement = 'int 加法越界映射为 Overflow。'
    obligations = {'overflowLabel': 'int 加法越界使用统一错误标签。'}
    checks = ['overflowLabel']


class JA2Tests(JavaAcceptanceChecks, unittest.TestCase):
    case_id = 'JA2'
    title = 'Map 查找'
    inputs = ['map', 'key']
    positive = {'missing': 'Missing', 'null': 'Null', 'zero': 'Value:0'}
    wrong = {'missing': 'Missing', 'null': 'Missing', 'zero': 'Value:0'}
    wrong_probes = ('null',)
    evidence = ('F', 'nullAllowed')
    evidence_statement = 'HashMap 允许键显式映射到 null。'
    obligations = {'keyPresence': '保留 containsKey 对应的键存在性，允许的值按空值政策解释。'}
    checks = ['keyPresence']


class JA3Tests(JavaAcceptanceChecks, unittest.TestCase):
    case_id = 'JA3'
    title = '泛型拷贝'
    inputs = ['original']
    positive = {'elementIdentity': 'true', 'afterOriginalSet': '[first, second]',
                'afterElementChange': '[first!, second]'}
    wrong = {'elementIdentity': 'true', 'afterOriginalSet': '[first, replacement]',
             'afterElementChange': '[first!, replacement]'}
    wrong_probes = ('afterOriginalSet', 'afterElementChange')
    evidence = ('R', 'copyDepth')
    evidence_statement = '容器浅复制，元素引用保持共享。'
    obligations = {'shallowCopy': '区分浅复制与视图，按复制深度约定验证容器和元素。'}
    checks = ['shallowCopy']


class JA4Tests(JavaAcceptanceChecks, unittest.TestCase):
    case_id = 'JA4'
    title = '资源修复'
    inputs = ['events', 'primary']
    positive = {'primary': 'E', 'primaryIsBody': 'true', 'suppressed': '[B, A]',
                'events': '[open A, open B, close B, close A]'}
    wrong = {'primary': 'B', 'primaryIsBody': 'false', 'suppressed': '[]',
             'events': '[open A, open B, close B]'}
    wrong_probes = ('primary', 'primaryIsBody', 'suppressed', 'events')
    evidence = ('R', 'exceptionPolicy')
    evidence_statement = '保留主体异常，将关闭失败按发生顺序附为 suppressed。'
    obligations = {
        'primaryError': '按异常政策确定主异常。',
        'suppressedOrder': '按异常政策处理 suppressed，保留关闭失败的发生顺序。',
        'closeOrder': '按 A、B 打开，退出时按 B、A 各关闭一次。',
    }
    checks = ['primaryError', 'suppressedOrder']
    effects = {'effects': ['closeOrder']}


class JA5Tests(JavaAcceptanceChecks, unittest.TestCase):
    case_id = 'JA5'
    title = '重载续写'
    inputs = ['argument']
    positive = {'marker': 'boxed',
                'resolvedSignature': 'Dependency.f(Ljava/lang/Integer;)Ljava/lang/String;'}
    wrong = {'marker': 'primitive', 'resolvedSignature': 'Dependency.f(I)Ljava/lang/String;'}
    wrong_probes = ('marker', 'resolvedSignature')
    evidence = ('F', 'dependencyClass')
    evidence_statement = '依赖类声明同名 f(int) 与 f(Integer)。'
    obligations = {'overloadBinding': '从 L1 到 L3 保留编译器为静态 Integer 参数解析的完整调用签名。'}
    checks = ['overloadBinding']
    resolved_terms = {'resolvedDispatch': 'Dependency.f(Ljava/lang/Integer;)Ljava/lang/String;'}


class JA6Tests(JavaAcceptanceChecks, unittest.TestCase):
    case_id = 'JA6'
    title = '流短路'
    inputs = ['source']
    positive = {'firstPositive': '2', 'thirdVisits': '0'}
    wrong = {'firstPositive': '2', 'thirdVisits': '1'}
    wrong_probes = ('thirdVisits',)
    evidence = ('F', 'orderedSource')
    evidence_statement = '来源流具有 encounter order。'
    obligations = {
        'encounterOrder': '按来源流的 encounter order 返回首个正数。',
        'shortCircuit': '命中首个正数后停止消费来源流。',
    }
    checks = ['encounterOrder', 'shortCircuit']
