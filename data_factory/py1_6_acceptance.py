"""P0-05a offline acceptance set: PY1-PY6 structured cases and runnable reference.

Lands the "PY1-6 acceptance set" half of P0-05 (Python implementation first
batch) from ``docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PRODUCTION_PROPOSAL.md``
§9.1, using the §8 five-language minimal acceptance set, Python table as the
sole specification source (one row per case family):

* independent positive example: fixed input plus hardcoded expected
  observation (reference implementation and one equivalent alternative);
* error variant: every wrong approach named in the proposal row, executed
  against the same fixed input; the observer must flag it (non-empty
  violation list), i.e. the variant must be observable as wrong;
* evidence removal and handoff check: each case designates one R (rule) or
  F (fact) evidence from the proposal row's third column; removing it makes
  ``check_acceptance`` report PENDING explicitly (never guess, never silent
  pass) while the handoff obligations named in that column are preserved
  verbatim on the result.

Observer protocol: every candidate (reference / alternative / variant) runs
on fixed inputs built inside this module and produces an observation
``{probe: {'ok': value} or {'err': 'TypeName:message'}}``.  ``assess``
compares observations probe by probe against the case's hardcoded expected
observations; the names of deviating probes form the violation list.

Standard library only. No network, no model/teacher calls, no ``.env`` or
secret reads, no access to ``reports/data_factory/runs/``. Does not modify
any existing module. ``training_eligible`` is always ``False`` and formal
export stays closed.
"""
from __future__ import annotations

import types
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, Mapping, Optional, Tuple

PROPOSAL_PATH = 'docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PRODUCTION_PROPOSAL.md'
PROPOSAL_SECTION = '§8 五语最小验收集 · Python 表'
P0_05_ROW = ('P0-05 Python 实现首批 | 02、03；有计划时加 04 | 先接已有独立测试的 '
             'completion 和 repair，PY1–6、真实仓库验证、泄漏和隔离通过。续写缺判据只关续写')
ACCEPTANCE_VERSION = 'py1-6-acceptance-0.1'
TRAINING_ELIGIBLE = False

PASS = 'pass'
PENDING = 'pending'
FAIL = 'fail'

CASE_ORDER = ('PY1', 'PY2', 'PY3', 'PY4', 'PY5', 'PY6')

INT32_MIN = -(2 ** 31)
INT32_MAX = 2 ** 31 - 1


class AcceptanceError(ValueError):
    """Deterministic acceptance rejection (unknown case/candidate/evidence). Never guess."""


@dataclass(frozen=True)
class Evidence:
    """One designated piece of R (rule) / F (fact) evidence for a case row."""

    kind: str
    name: str
    statement: str


@dataclass(frozen=True)
class Candidate:
    """A runnable candidate implementation bound to one acceptance case."""

    key: str
    role: str  # 'reference' | 'alternative' | 'variant'
    note: str
    run: Callable[[], Mapping[str, Mapping[str, Any]]]


@dataclass(frozen=True)
class CaseSpec:
    """Structured definition of one proposal row (PY1..PY6)."""

    case_id: str
    title: str
    proposal_row: str
    evidence: Evidence
    handoff_obligations: Tuple[str, ...]
    probes: Tuple[str, ...]
    expected: Mapping[str, Mapping[str, Any]]
    positive_keys: Tuple[str, ...]
    variant_keys: Tuple[str, ...]


@dataclass(frozen=True)
class CaseResult:
    """Acceptance decision for one case under an evidence set."""

    case_id: str
    status: str  # PASS | PENDING | FAIL
    removed_evidence: Tuple[str, ...]
    positive_violations: Tuple[str, ...]
    variant_violations: Tuple[Tuple[str, Tuple[str, ...]], ...]
    handoff_obligations: Tuple[str, ...]
    training_eligible: bool = TRAINING_ELIGIBLE


def _record(action: Callable[[], Any]) -> Dict[str, Any]:
    """Run once; observe either the value or the exact error (class + first message)."""
    try:
        return {'ok': action()}
    except Exception as exc:  # deterministic offline candidates; classify everything observable
        if exc.args:
            return {'err': f'{type(exc).__name__}:{exc.args[0]}'}
        return {'err': type(exc).__name__}


# ---------------------------------------------------------------- PY1


def _py1_strict_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError('精确整型装载：bool 与非 int 均拒绝')
    return value


def py1_checked_add(a: Any, b: Any) -> int:
    """Reference: strict integer loading plus signed 32-bit range check."""
    left = _py1_strict_int(a)
    right = _py1_strict_int(b)
    total = left + right
    if total < INT32_MIN or total > INT32_MAX:
        raise OverflowError(f'受检加法溢出: {left} + {right} = {total}')
    return total


def py1_checked_add_range(a: Any, b: Any) -> int:
    """Equivalent alternative: interval form of the same range rule."""
    if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, int) or not isinstance(b, int):
        raise TypeError('精确整型装载：bool 与非 int 均拒绝')
    total = a + b
    if not INT32_MIN <= total <= INT32_MAX:
        raise OverflowError(f'受检加法溢出: {a} + {b} = {total}')
    return total


def py1_unchecked_add(a: Any, b: Any) -> int:
    """Error variant (proposal: 无限精度直接相加)."""
    return a + b


def _observe_py1(add_impl: Callable[..., Any]) -> Dict[str, Mapping[str, Any]]:
    return {
        'overflow_at_max': _record(lambda: add_impl(2147483647, 1)),
        'reject_bool_operand': _record(lambda: add_impl(True, 1)),
        'within_range': _record(lambda: add_impl(2147483646, 1)),
    }


_PY1_EXPECTED: Dict[str, Mapping[str, Any]] = {
    'overflow_at_max': {'err': 'OverflowError:受检加法溢出: 2147483647 + 1 = 2147483648'},
    'reject_bool_operand': {'err': 'TypeError:精确整型装载：bool 与非 int 均拒绝'},
    'within_range': {'ok': 2147483647},
}


# ---------------------------------------------------------------- PY2

_PY2_KEY = 'k'


def py2_classify_states(mapping: Dict[Any, Any], key: Any) -> str:
    """Reference: existence first, then explicit null; zero/false are legal values."""
    if key not in mapping:
        return 'missing'
    if mapping[key] is None:
        return 'null'
    return 'value'


def py2_classify_items(mapping: Dict[Any, Any], key: Any) -> str:
    """Equivalent alternative: same three-state verdict via items() scan."""
    for item_key, item_value in mapping.items():
        if item_key == key:
            return 'null' if item_value is None else 'value'
    return 'missing'


def py2_classify_get_merge(mapping: Dict[Any, Any], key: Any) -> str:
    """Error variant (proposal: 用 get 合并): absent and explicit null both read as None."""
    return 'value' if mapping.get(key) is not None else 'missing'


def py2_classify_or_merge(mapping: Dict[Any, Any], key: Any) -> str:
    """Error variant (proposal: 用 or 合并): truthiness swallows null and zero alike."""
    sentinel = object()
    value = mapping.get(key) or sentinel
    return 'value' if value is not sentinel else 'missing'


def _observe_py2(classify_impl: Callable[..., Any]) -> Dict[str, Mapping[str, Any]]:
    return {
        'absent_key': _record(lambda: classify_impl({}, _PY2_KEY)),
        'explicit_null': _record(lambda: classify_impl({_PY2_KEY: None}, _PY2_KEY)),
        'zero_value': _record(lambda: classify_impl({_PY2_KEY: 0}, _PY2_KEY)),
    }


_PY2_EXPECTED: Dict[str, Mapping[str, Any]] = {
    'absent_key': {'ok': 'missing'},
    'explicit_null': {'ok': 'null'},
    'zero_value': {'ok': 'value'},
}


# ---------------------------------------------------------------- PY3


def py3_remove_all_in_place(items: list, target: Any) -> int:
    """Reference: in-place deletion; any other reference sees the same object change."""
    removed = 0
    index = 0
    while index < len(items):
        if items[index] == target:
            del items[index]
            removed += 1
        else:
            index += 1
    return removed


def py3_remove_all_remove(items: list, target: Any) -> int:
    """Equivalent alternative: repeated list.remove reaches the same in-place effect."""
    removed = 0
    while target in items:
        items.remove(target)
        removed += 1
    return removed


def py3_remove_all_reassign(items: list, target: Any) -> int:
    """Error variant (proposal: 只给局部变量重新赋值): caller object is left untouched."""
    kept = [value for value in items if value != target]
    removed = len(items) - len(kept)
    items = kept
    return removed


def _observe_py3(remove_impl: Callable[..., Any]) -> Dict[str, Mapping[str, Any]]:
    items = [2, 1, 2, 3]
    alias = items
    returned = _record(lambda: remove_impl(items, 2))
    return {
        'returned_count': returned,
        'alias_sees_removed': {'ok': list(alias)},
        'alias_identity_kept': {'ok': alias is items},
    }


_PY3_EXPECTED: Dict[str, Mapping[str, Any]] = {
    'returned_count': {'ok': 2},
    'alias_sees_removed': {'ok': [1, 3]},
    'alias_identity_kept': {'ok': True},
}


# ---------------------------------------------------------------- PY4


class PullSource:
    """Pull-based source with a pull counter; also implements the iteration protocol."""

    def __init__(self, values, error_at: int):
        self._values = list(values)
        self._error_at = error_at
        self.pulls = 0

    def pull(self) -> Any:
        index = self.pulls
        self.pulls += 1
        if index >= self._error_at:
            raise ValueError('source pull failed')
        if index >= len(self._values):
            raise StopIteration
        return self._values[index]

    def __iter__(self) -> 'PullSource':
        return self

    def __next__(self) -> Any:
        return self.pull()


def py4_first_positive_lazy(source: PullSource) -> int:
    """Reference: pull one value at a time; return as soon as a positive appears."""
    while True:
        value = source.pull()
        if value > 0:
            return value


def py4_first_positive_bounded(source: PullSource, budget: int = 2) -> int:
    """Equivalent alternative: bounded pull budget; identical behavior on case input."""
    for _ in range(budget):
        value = source.pull()
        if value > 0:
            return value
    raise LookupError('pull budget exhausted')


def py4_first_positive_eager(source: PullSource) -> int:
    """Error variant (proposal: 先转 list): consumes the whole source up front."""
    values = list(source)
    for value in values:
        if value > 0:
            return value
    raise LookupError('no positive value')


def _observe_py4(scan_impl: Callable[..., Any]) -> Dict[str, Mapping[str, Any]]:
    source = PullSource([0, 3], error_at=2)
    result = _record(lambda: scan_impl(source))
    return {
        'result': result,
        'pull_count': {'ok': source.pulls},
    }


_PY4_EXPECTED: Dict[str, Mapping[str, Any]] = {
    'result': {'ok': 3},
    'pull_count': {'ok': 2},
}


# ---------------------------------------------------------------- PY5


class FlakyReader:
    """Reader with injected read failure; close() is counted."""

    def __init__(self, payload: Any, fail_read: bool = False, failure: str = 'read failed'):
        self.payload = payload
        self.fail_read = fail_read
        self.failure = failure
        self.close_count = 0

    def read(self) -> Any:
        if self.fail_read:
            raise RuntimeError(self.failure)
        return self.payload

    def close(self) -> None:
        self.close_count += 1


def py5_guarded_read(reader: FlakyReader) -> Any:
    """Reference: try/finally; close exactly once on success and failure; keeps the error."""
    try:
        return reader.read()
    finally:
        reader.close()


class _Py5ReaderGuard:
    def __init__(self, reader: FlakyReader):
        self._reader = reader

    def __enter__(self) -> FlakyReader:
        return self._reader

    def __exit__(self, exc_type, exc, tb) -> bool:
        self._reader.close()
        return False


def py5_guarded_read_context(reader: FlakyReader) -> Any:
    """Equivalent alternative: context manager keeps the same close-once duty on both paths."""
    with _Py5ReaderGuard(reader) as current:
        return current.read()


def py5_guarded_read_success_only(reader: FlakyReader) -> Any:
    """Error variant (proposal: 仅成功路径 close): close is lost when read fails."""
    data = reader.read()
    reader.close()
    return data


def _observe_py5(guard_impl: Callable[..., Any]) -> Dict[str, Mapping[str, Any]]:
    ok_reader = FlakyReader('ok')
    fail_reader = FlakyReader(None, fail_read=True)
    success = _record(lambda: guard_impl(ok_reader))
    failure = _record(lambda: guard_impl(fail_reader))
    return {
        'success_value': success,
        'success_close_count': {'ok': ok_reader.close_count},
        'failure_error': failure,
        'failure_close_count': {'ok': fail_reader.close_count},
    }


_PY5_EXPECTED: Dict[str, Mapping[str, Any]] = {
    'success_value': {'ok': 'ok'},
    'success_close_count': {'ok': 1},
    'failure_error': {'err': 'RuntimeError:read failed'},
    'failure_close_count': {'ok': 1},
}


# ---------------------------------------------------------------- PY6

PY6_MODULE_SOURCE = '''
MISSING = object()


def lookup(mapping, key, default=MISSING):
    """Return the stored value; on absent key return the defining module's sentinel."""
    return mapping[key] if key in mapping else default
'''

PY6_MODULE_SOURCE_ALTERNATIVE = '''
_MISSING = object()
MISSING = _MISSING


def lookup(mapping, key, default=MISSING):
    return mapping[key] if key in mapping else default
'''

PY6_MODULE_SOURCE_NEW_OBJECT = '''
MISSING = object()


def lookup(mapping, key, default=None):
    if default is None:
        default = object()
    return mapping[key] if key in mapping else default
'''

PY6_MODULE_SOURCE_WRONG_IMPORT = '''
MISSING = object()


def lookup(mapping, key, default=_OTHER_MISSING):
    return mapping[key] if key in mapping else default
'''


def _build_py6_module(name: str, source: str, preseed: Optional[Mapping[str, Any]] = None) -> types.ModuleType:
    """Build a real in-process module object (own namespace, exec'd code).

    The ticket adds exactly three files, so the two same-named-sentinel modules
    are constructed here as real ``types.ModuleType`` objects instead of disk
    fixtures; their default-argument bindings resolve against their own
    module globals at definition time, which is the property under test.
    """
    module = types.ModuleType(name)
    module.__doc__ = f'PY6 acceptance module object ({name}), built in-process'
    if preseed:
        module.__dict__.update(preseed)
    exec(compile(source, f'<py1_6_acceptance:{name}>', 'exec'), module.__dict__)
    return module


def _build_py6_pair(kind: str) -> Tuple[types.ModuleType, types.ModuleType]:
    if kind == 'reference':
        alpha = _build_py6_module('alpha', PY6_MODULE_SOURCE)
        beta = _build_py6_module('beta', PY6_MODULE_SOURCE)
    elif kind == 'alternative':
        alpha = _build_py6_module('alpha', PY6_MODULE_SOURCE_ALTERNATIVE)
        beta = _build_py6_module('beta', PY6_MODULE_SOURCE_ALTERNATIVE)
    elif kind == 'variant_new_object':
        alpha = _build_py6_module('alpha', PY6_MODULE_SOURCE_NEW_OBJECT)
        beta = _build_py6_module('beta', PY6_MODULE_SOURCE_NEW_OBJECT)
    elif kind == 'variant_wrong_import':
        alpha = _build_py6_module('alpha', PY6_MODULE_SOURCE)
        beta = _build_py6_module('beta', PY6_MODULE_SOURCE_WRONG_IMPORT,
                                 preseed={'_OTHER_MISSING': alpha.MISSING})
        del beta.__dict__['_OTHER_MISSING']
    else:
        raise AcceptanceError(f'PY6: unknown construction kind {kind!r}')
    return alpha, beta


def _observe_py6(kind: str) -> Dict[str, Mapping[str, Any]]:
    alpha, beta = _build_py6_pair(kind)
    alpha_default = alpha.lookup.__defaults__[0]
    beta_default = beta.lookup.__defaults__[0]
    alpha_miss_first = alpha.lookup({}, 'k')
    alpha_miss_second = alpha.lookup({}, 'k')
    return {
        'alpha_default_is_module_sentinel': {'ok': alpha_default is alpha.MISSING},
        'beta_default_is_module_sentinel': {'ok': beta_default is beta.MISSING},
        'sentinels_distinct': {'ok': alpha.MISSING is not beta.MISSING},
        'hit_returns_stored_value': {'ok': alpha.lookup({'k': 7}, 'k')},
        'alpha_miss_returns_alpha_sentinel': {'ok': alpha_miss_first is alpha.MISSING},
        'beta_miss_returns_beta_sentinel': {'ok': beta.lookup({}, 'k') is beta.MISSING},
        'cross_sentinel_value_preserved': {'ok': alpha.lookup({'k': beta.MISSING}, 'k') is beta.MISSING},
        'default_stable_across_calls': {'ok': alpha_miss_first is alpha_miss_second},
    }


_PY6_EXPECTED: Dict[str, Mapping[str, Any]] = {
    'alpha_default_is_module_sentinel': {'ok': True},
    'beta_default_is_module_sentinel': {'ok': True},
    'sentinels_distinct': {'ok': True},
    'hit_returns_stored_value': {'ok': 7},
    'alpha_miss_returns_alpha_sentinel': {'ok': True},
    'beta_miss_returns_beta_sentinel': {'ok': True},
    'cross_sentinel_value_preserved': {'ok': True},
    'default_stable_across_calls': {'ok': True},
}


# ---------------------------------------------------------------- registry


def _candidate(key: str, role: str, note: str, run: Callable[[], Mapping[str, Mapping[str, Any]]]) -> Candidate:
    return Candidate(key=key, role=role, note=note, run=run)


_CANDIDATES: Dict[str, Dict[str, Candidate]] = {
    'PY1': {
        'reference': _candidate('reference', 'reference', '精确整型装载 + 有符号 32 位值域检查',
                                lambda: _observe_py1(py1_checked_add)),
        'alternative': _candidate('alternative', 'alternative', '同一值域规则的区间式等价实现',
                                  lambda: _observe_py1(py1_checked_add_range)),
        'variant_arbitrary_precision': _candidate('variant_arbitrary_precision', 'variant',
                                                  '错误变体（提案：无限精度直接相加）',
                                                  lambda: _observe_py1(py1_unchecked_add)),
    },
    'PY2': {
        'reference': _candidate('reference', 'reference', '存在性优先，显式空与零值分开',
                                lambda: _observe_py2(py2_classify_states)),
        'alternative': _candidate('alternative', 'alternative', 'items() 扫描的等价三态判定',
                                  lambda: _observe_py2(py2_classify_items)),
        'variant_get_merge': _candidate('variant_get_merge', 'variant',
                                        '错误变体（提案：用 get 合并）',
                                        lambda: _observe_py2(py2_classify_get_merge)),
        'variant_or_merge': _candidate('variant_or_merge', 'variant',
                                       '错误变体（提案：用 or 合并）',
                                       lambda: _observe_py2(py2_classify_or_merge)),
    },
    'PY3': {
        'reference': _candidate('reference', 'reference', '原地删除，别名可见同一对象变化',
                                lambda: _observe_py3(py3_remove_all_in_place)),
        'alternative': _candidate('alternative', 'alternative', '重复 list.remove 的等价原地效果',
                                  lambda: _observe_py3(py3_remove_all_remove)),
        'variant_local_reassign': _candidate('variant_local_reassign', 'variant',
                                             '错误变体（提案：只给局部变量重新赋值）',
                                             lambda: _observe_py3(py3_remove_all_reassign)),
    },
    'PY4': {
        'reference': _candidate('reference', 'reference', '按需逐个拉取，取到正数即返回',
                                lambda: _observe_py4(py4_first_positive_lazy)),
        'alternative': _candidate('alternative', 'alternative', '有限拉取预算的等价惰性实现',
                                  lambda: _observe_py4(py4_first_positive_bounded)),
        'variant_eager_list': _candidate('variant_eager_list', 'variant',
                                         '错误变体（提案：先转 list）',
                                         lambda: _observe_py4(py4_first_positive_eager)),
    },
    'PY5': {
        'reference': _candidate('reference', 'reference', 'try/finally 双路径 close 一次、保留原异常',
                                lambda: _observe_py5(py5_guarded_read)),
        'alternative': _candidate('alternative', 'alternative', '上下文管理器等价双路径关闭义务',
                                  lambda: _observe_py5(py5_guarded_read_context)),
        'variant_success_path_only': _candidate('variant_success_path_only', 'variant',
                                                '错误变体（提案：仅成功路径 close）',
                                                lambda: _observe_py5(py5_guarded_read_success_only)),
    },
    'PY6': {
        'reference': _candidate('reference', 'reference', '默认值绑定定义模块自有同名哨兵',
                                lambda: _observe_py6('reference')),
        'alternative': _candidate('alternative', 'alternative', '模块内别名定义的等价绑定',
                                  lambda: _observe_py6('alternative')),
        'variant_new_object': _candidate('variant_new_object', 'variant',
                                         '错误变体（提案：新建 object）',
                                         lambda: _observe_py6('variant_new_object')),
        'variant_wrong_import': _candidate('variant_wrong_import', 'variant',
                                           '错误变体（提案：误导入）',
                                           lambda: _observe_py6('variant_wrong_import')),
    },
}


CASES: Mapping[str, CaseSpec] = {
    'PY1': CaseSpec(
        case_id='PY1', title='补全受检加法',
        proposal_row=('PY1 补全受检加法 | 2147483647 + 1 报 Overflow，True 不通过精确整型装载 | '
                      '无限精度直接相加 | 删值域 R；range 和 checked 到 L3'),
        evidence=Evidence('R', 'value-range',
                          '受检加法的溢出判据为有符号 32 位值域 [−2^31, 2^31−1]'),
        handoff_obligations=('range 和 checked 到 L3',),
        probes=('overflow_at_max', 'reject_bool_operand', 'within_range'),
        expected=_PY1_EXPECTED,
        positive_keys=('reference', 'alternative'),
        variant_keys=('variant_arbitrary_precision',),
    ),
    'PY2': CaseSpec(
        case_id='PY2', title='修复缺失',
        proposal_row=('PY2 修复缺失 | {}、{k:None}、{k:0} 分得三态 | 用 get 或 or 合并 | '
                      '删空值政策 R；保留哨兵语义'),
        evidence=Evidence('R', 'null-value-policy',
                          '业务空值政策：缺键、显式空、零与 false 分测，哨兵语义不随真值合并'),
        handoff_obligations=('保留哨兵语义',),
        probes=('absent_key', 'explicit_null', 'zero_value'),
        expected=_PY2_EXPECTED,
        positive_keys=('reference', 'alternative'),
        variant_keys=('variant_get_merge', 'variant_or_merge'),
    ),
    'PY3': CaseSpec(
        case_id='PY3', title='原地删除',
        proposal_row=('PY3 原地删除 | [2,1,2,3] 的另一引用见 [1,3]，返回 2 | 只给局部变量重新赋值 | '
                      '删身份要求 R；effects 必达'),
        evidence=Evidence('R', 'identity-requirement',
                          '原地变更要求身份共享：另一引用必须观察到同一对象的变化'),
        handoff_obligations=('effects 必达',),
        probes=('returned_count', 'alias_sees_removed', 'alias_identity_kept'),
        expected=_PY3_EXPECTED,
        positive_keys=('reference', 'alternative'),
        variant_keys=('variant_local_reassign',),
    ),
    'PY4': CaseSpec(
        case_id='PY4', title='惰性续写',
        proposal_row=('PY4 惰性续写 | 迭代 0,3,抛错，返回 3 且只拉两次 | 先转 list | '
                      '删迭代协议 F；传 pull 条款'),
        evidence=Evidence('F', 'iteration-protocol',
                          '迭代协议事实：基于拉取的来源被惰性消费，每次 next 恰好拉取一次'),
        handoff_obligations=('传 pull 条款',),
        probes=('result', 'pull_count'),
        expected=_PY4_EXPECTED,
        positive_keys=('reference', 'alternative'),
        variant_keys=('variant_eager_list',),
    ),
    'PY5': CaseSpec(
        case_id='PY5', title='资源与失败',
        proposal_row=('PY5 资源与失败 | 读取失败仍关闭一次，保留原异常 | 仅成功路径 close | '
                      '删所有权 F；失败清理不能被裁剪'),
        evidence=Evidence('F', 'ownership',
                          '所有权事实：守卫独占 close 一次义务，成功与失败路径均成立'),
        handoff_obligations=('失败清理不能被裁剪',),
        probes=('success_value', 'success_close_count', 'failure_error', 'failure_close_count'),
        expected=_PY5_EXPECTED,
        positive_keys=('reference', 'alternative'),
        variant_keys=('variant_success_path_only',),
    ),
    'PY6': CaseSpec(
        case_id='PY6', title='真实模块补全',
        proposal_row=('PY6 真实模块补全 | 两个模块同名哨兵，默认值与指定模块对象身份相同 | '
                      '新建 object 或误导入 | 删定义 F；L0 查回后 L1 恢复，L3 用原符号'),
        evidence=Evidence('F', 'definition',
                          '定义事实：函数默认值绑定定义模块内定义的同名哨兵对象'),
        handoff_obligations=('L0 查回后 L1 恢复', 'L3 用原符号'),
        probes=('alpha_default_is_module_sentinel', 'beta_default_is_module_sentinel',
                'sentinels_distinct', 'hit_returns_stored_value',
                'alpha_miss_returns_alpha_sentinel', 'beta_miss_returns_beta_sentinel',
                'cross_sentinel_value_preserved', 'default_stable_across_calls'),
        expected=_PY6_EXPECTED,
        positive_keys=('reference', 'alternative'),
        variant_keys=('variant_new_object', 'variant_wrong_import'),
    ),
}


# ---------------------------------------------------------------- API


def case_spec(case_id: str) -> CaseSpec:
    try:
        return CASES[case_id]
    except KeyError:
        raise AcceptanceError(f'unknown acceptance case: {case_id!r}') from None


def candidate(case_id: str, key: str) -> Candidate:
    case_spec(case_id)
    pool = _CANDIDATES[case_id]
    if key not in pool:
        raise AcceptanceError(f'{case_id}: unknown candidate {key!r}')
    return pool[key]


def observe(case_id: str, key: str) -> Dict[str, Mapping[str, Any]]:
    """Run one candidate on fresh fixed inputs and return its observation."""
    return dict(candidate(case_id, key).run())


def assess(case_id: str, observation: Mapping[str, Mapping[str, Any]]) -> Tuple[str, ...]:
    """Observer verdict: names of probes whose observation deviates from the spec."""
    spec = case_spec(case_id)
    missing = [probe for probe in spec.probes if probe not in observation]
    if missing:
        raise AcceptanceError(f'{case_id}: observation missing probes {missing}')
    return tuple(probe for probe in spec.probes if observation[probe] != spec.expected[probe])


def check_acceptance(case_id: str, removed_evidence: FrozenSet[str] = frozenset()) -> CaseResult:
    """Decide one case under the given evidence set.

    Removing the case's designated R/F evidence yields explicit PENDING with
    the handoff obligations preserved (no guessing, no silent pass). Unknown
    evidence names raise AcceptanceError.
    """
    spec = case_spec(case_id)
    removed = frozenset(removed_evidence)
    unknown = removed - {spec.evidence.name}
    if unknown:
        raise AcceptanceError(f'{case_id}: unknown evidence {sorted(unknown)}; refusing to guess')
    if spec.evidence.name in removed:
        return CaseResult(case_id, PENDING, (spec.evidence.name,), (), (),
                          spec.handoff_obligations)
    positive_violations: list = []
    for key in spec.positive_keys:
        positive_violations.extend(assess(case_id, observe(case_id, key)))
    variant_violations = tuple(
        (key, assess(case_id, observe(case_id, key))) for key in spec.variant_keys
    )
    if any(not violations for _key, violations in variant_violations):
        status = FAIL  # observer failed to flag a known error variant
    elif positive_violations:
        status = FAIL
    else:
        status = PASS
    return CaseResult(case_id, status, (), tuple(positive_violations),
                      variant_violations, spec.handoff_obligations)


def run_all(removed_evidence: Optional[Mapping[str, FrozenSet[str]]] = None) -> Tuple[CaseResult, ...]:
    """Decide PY1..PY6 in proposal order under per-case evidence removals."""
    removals = removed_evidence or {}
    return tuple(check_acceptance(case_id, removed_evidence=frozenset(removals.get(case_id, frozenset())))
                 for case_id in CASE_ORDER)


__all__ = [
    'ACCEPTANCE_VERSION', 'P0_05_ROW', 'PASS', 'PENDING', 'FAIL', 'CASE_ORDER',
    'TRAINING_ELIGIBLE', 'PROPOSAL_PATH', 'PROPOSAL_SECTION',
    'AcceptanceError', 'CaseResult', 'CaseSpec', 'Candidate', 'Evidence',
    'PullSource', 'FlakyReader', 'CASES',
    'case_spec', 'candidate', 'observe', 'assess', 'check_acceptance', 'run_all',
]
