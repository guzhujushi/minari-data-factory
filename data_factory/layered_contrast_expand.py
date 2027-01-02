"""Expanded layered-harness contrast: harder tasks, gaps, execution, repair.

This module extends ``layered_contrast.py`` without changing the frozen
protocol or the original five-task contrast.  The demonstration provider is the
school ``UNIVERSITY_*`` channel (default model ``qwen3.8-27b``); DeepSeek is
used only for failure repair/fallback.  It adds:

* ten harder backend micro-tasks (multi-step, boundaries/exceptions, mutation);
* three deliberately under-specified tasks to measure UNKNOWN/gap routing and
  hard-coding;
* hidden business assertions executed in an isolated temporary directory;
* one-shot repair-wiring coverage for first-pass SchemaError and business
  verification failures, with two explicitly marked injected probes when a run
  naturally produces zero repair triggers;
* persistent TRACE/token ledger resumable by run_id.

Every record is ``training_eligible=False``.  Credential and endpoint values
are never written to summaries, reports or the Store.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from . import layered_contrast as base
from . import layered_harness as layered
from .common.feedback import failure
from .common.schema import ROOT, SchemaError, canonical, digest
from .common.storage import Store
from .repair_wiring import RepairBridge
from .teacher_tools import public
from .trace_ledger import (
    FAILURE_BUSINESS_SEMANTIC,
    FAILURE_ENVIRONMENT_INFRASTRUCTURE,
    FAILURE_SCHEMA_FORMAT,
    FAILURE_UNKNOWN_INSUFFICIENT_INFO,
    ROUTE_ENVIRONMENT_REPORT_ONLY,
    ROUTE_REPAIR_BUSINESS,
    ROUTE_REPAIR_FORMAT,
    ROUTE_UPWARD_NO_REPAIR,
    TraceLedger,
    classify_failure,
)

VERSION = 'layered-contrast-expand-0.1'
MAX_REAL_CALLS = 120
DEFAULT_REPORT_PATH = ROOT / 'reports' / 'data_factory' / 'LAYERED_CONTRAST_EXPAND_20261221.md'
ROLE_IDS = base.ROLE_IDS
ENV_NAMES = base.ENV_NAMES
SCHEMA_GATE_ERRORS = base.SCHEMA_GATE_ERRORS
DEFAULT_TIMEOUT_SECONDS = base.DEFAULT_TIMEOUT_SECONDS
DEFAULT_MAX_OUTPUT_TOKENS = 8192
HIDDEN_TIMEOUT_SECONDS = 10

# Projection-local capability labels for the harder experiments.  They are not
# formal Primitive admissions or installations; they let L2 reason about
# composable steps without being forced to emit l2_need_context for every
# multi-step task.  Under-specified and injected tasks keep an empty list.
EXPERIMENT_PRIMITIVES = {
    'ceil_proration_cents': ['type.require_exact_int', 'billing.validate_proration_domain',
                              'billing.mul_ceil_div_nonnegative', 'int.ceil_div'],
    'bounded_backoff_ms': ['type.require_exact_int', 'retry.validate_backoff_domain',
                            'retry.capped_exponential_backoff'],
    'compact_intervals_in_place': ['type.require_interval_pairs', 'list.validate_interval_pairs',
                                    'list.sort_interval_pairs', 'list.merge_adjacent_in_place'],
    'apply_transfer_limits': ['type.require_exact_int', 'type.require_exact_str',
                               'dict.validate_nonnegative_int_map',
                               'ledger.validate_transfer_request',
                               'ledger.apply_transfer_if_within_limit'],
    'consume_token_bucket': ['type.require_exact_int', 'dict.validate_token_bucket',
                              'ratelimit.refill_and_consume_bucket'],
    'strict_parse_port': ['type.require_exact_str', 'type.require_exact_int',
                           'str.strip_ascii_whitespace', 'net.parse_strict_port_or_default'],
    'page_offset_checked': ['type.require_exact_int', 'int.checked_page_bounds',
                             'int.page_offset'],
    'normalize_reference_code': ['type.require_exact_str', 'str.strip_ascii_whitespace',
                                  'text.normalize_ascii_reference'],
    'allocate_budget_units': ['type.require_exact_int', 'list.validate_nonnegative_weights',
                               'list.validate_int_out', 'alloc.largest_remainder_in_place'],
    'apply_ledger_entries': ['type.require_exact_int', 'dict.validate_nonnegative_int_map',
                              'list.validate_ledger_entries', 'dict.apply_entries_atomically'],
}


class ContrastBlocked(base.ContrastBlocked):
    """Configuration or budget block; carries no provider values."""


class CallCapReached(ContrastBlocked):
    """The explicit total real-call cap was reached."""

    def __init__(self):
        super().__init__(['real call cap reached'], stage='budget')


class BusinessVerificationError(ValueError):
    """A schema-valid L3 edit failed hidden business assertions."""

    repair_category = 'MODEL_ERROR'

    def __init__(self, reason, *, failed_cases=(), error_code=None):
        self.failed_cases = list(failed_cases)
        self.details = dict(failed_cases=self.failed_cases, error_code=error_code)
        super().__init__(reason)


class ExpandCallBudget:
    """Shared counter covering initial and repair real calls up to 120."""

    def __init__(self, limit=MAX_REAL_CALLS):
        if type(limit) is not int or not 1 <= limit <= MAX_REAL_CALLS:
            raise ValueError(f'call limit must be an integer between 1 and {MAX_REAL_CALLS}')
        self.limit = limit
        self.total = 0
        self.initial_by_role = {role: 0 for role in ROLE_IDS}
        self.repair_calls = 0

    def restore(self, counts):
        """Seed the budget from completed ledger calls before a resume."""
        if not isinstance(counts, dict):
            return
        initial = counts.get('initial_by_role') if isinstance(counts.get('initial_by_role'), dict) else {}
        for role in ROLE_IDS:
            value = initial.get(role, 0)
            if type(value) is int and value >= 0:
                self.initial_by_role[role] = value
        repair = counts.get('repair_calls', 0)
        if type(repair) is int and repair >= 0:
            self.repair_calls = repair
        total = counts.get('total')
        if type(total) is int and total >= 0:
            self.total = total
        else:
            self.total = sum(self.initial_by_role.values()) + self.repair_calls

    def consume(self, *, kind, role_id=None):
        if self.total >= self.limit:
            raise CallCapReached()
        if kind == 'initial' and role_id not in ROLE_IDS:
            raise ValueError('initial role call requires a valid role ID')
        self.total += 1
        if kind == 'initial':
            self.initial_by_role[role_id] += 1
        elif kind == 'repair':
            self.repair_calls += 1
        else:
            raise ValueError('unknown call kind')

    def remaining(self):
        return max(0, self.limit - self.total)

    def snapshot(self):
        return dict(limit=self.limit, total=self.total,
                    initial_calls=sum(self.initial_by_role.values()),
                    initial_by_role=dict(self.initial_by_role),
                    repair_calls=self.repair_calls)


class ExpandRoleProducer(base.UniversityRoleProducer):
    """School demonstration producer reusing the base transport with 120-call cap."""

    name = 'layered-contrast-expand-university-producer'

    def __init__(self, *, environ=None, transport=None, max_calls=MAX_REAL_CALLS,
                 timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                 max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS, budget=None):
        if budget is None:
            budget = ExpandCallBudget(max_calls)
        super().__init__(environ=environ, transport=transport, budget=budget,
                         timeout_seconds=timeout_seconds,
                         max_output_tokens=max_output_tokens,
                         provider_name='university', optional=False)
        self.provider_retries = 0

    def _post_result(self, *, system, visible, role_id, kind):
        try:
            return super()._post_result(system=system, visible=visible, role_id=role_id, kind=kind)
        except base.ProviderCallError as error:
            message = str(error)
            transient = message in {
                'provider transport failed', 'provider response content is empty',
                'provider response missing message content', 'provider HTTP 429',
                'provider HTTP 500', 'provider HTTP 502', 'provider HTTP 503',
                'provider HTTP 504',
            }
            if not transient or self.budget.remaining() <= 0:
                raise
            self.provider_retries += 1
            time.sleep(1)
            return super()._post_result(system=system, visible=visible, role_id=role_id, kind=kind)


def _task_source(function, signature, return_type):
    return f'def {function}({signature}) -> {return_type}:\n    raise NotImplementedError\n'


def _symbols(function, *names):
    return [f'fn:{function}/sym:{name}' for name in names]


def _case(name, args, *, expected_return=None, has_return=False, raises=None,
          expected_args=None, alias_args=None):
    row = dict(name=name, args=copy.deepcopy(args))
    if has_return:
        row['expected_return'] = copy.deepcopy(expected_return)
    if raises is not None:
        row['raises'] = raises
    if expected_args is not None:
        row['expected_args'] = {str(index): copy.deepcopy(value)
                                for index, value in expected_args.items()}
    if alias_args is not None:
        row['alias_args'] = {str(index): int(source)
                             for index, source in alias_args.items()}
    return row


def _task_record(*, task_id, function, path, signature, return_type, description,
                 constraints, primitives, names, local_name, output_type,
                 hidden_cases=(), group, injected=False, injection_kind=None):
    source = _task_source(function, signature, return_type)
    snapshot = layered.L3PatchSnapshot({path: source})
    # ``names``/``local_name`` remain accepted for fixture compatibility, but
    # only real signature parameters become external BCS symbols. Internal
    # locals are L3 implementation details, not L1/BCS declarations.
    symbols = _symbols(function, *layered.signature_parameters(signature))
    return dict(
        id=task_id, function=function, path=path, source=source,
        task=description, constraints=list(constraints),
        primitives=list(primitives) or list(EXPERIMENT_PRIMITIVES.get(function, [])),
        symbols=symbols,
        output_type=copy.deepcopy(output_type),
        region=dict(start_line=1, end_line=len(source.splitlines())),
        base_hash=snapshot.base_hash,
        hidden_cases=list(hidden_cases), group=group, injected=bool(injected),
        injection_kind=injection_kind,
    )


def hard_tasks():
    """Return ten new, fully specified backend tasks."""
    return (
        _task_record(
            task_id='expand:ceil_proration_cents',
            function='ceil_proration_cents',
            path='src/backend/billing_proration.py',
            signature='total_cents: int, used_days: int, period_days: int',
            return_type='int',
            description=(
                '实现后端计费辅助函数 ceil_proration_cents(total_cents: int, used_days: int, period_days: int) -> int。'
                '参数必须是精确整数且不能是 bool；要求 total_cents >= 0、period_days >= 1、0 <= used_days <= period_days，'
                '否则抛出 ValueError。返回 ceil(total_cents * used_days / period_days) 的精确整数结果（按分向上取整），'
                '不得使用浮点数计算。'
            ),
            constraints=[
                '纯函数，不修改输入', '参数是精确整数且不能为 bool',
                '不满足输入域时抛出 ValueError', '使用整数运算向上取整，不使用浮点',
                '保持函数名、参数名与返回类型',
            ],
            primitives=[],
            names=('total_cents', 'used_days', 'period_days', 'result'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('zero_total', [0, 0, 30], expected_return=0, has_return=True),
                _case('zero_days', [1000, 0, 30], expected_return=0, has_return=True),
                _case('full_period', [1000, 30, 30], expected_return=1000, has_return=True),
                _case('round_up_one_third', [1, 1, 3], expected_return=1, has_return=True),
                _case('two_thirds', [2, 1, 3], expected_return=1, has_return=True),
                _case('round_up_334', [1001, 1, 3], expected_return=334, has_return=True),
                _case('large_exact_integer', [999999999999999999, 7, 31],
                      expected_return=225806451612903226, has_return=True),
                _case('reject_zero_period', [1, 0, 0], raises='ValueError'),
                _case('reject_used_gt_period', [1, 2, 1], raises='ValueError'),
                _case('reject_negative_total', [-1, 1, 2], raises='ValueError'),
                _case('reject_bool', [True, 1, 2], raises='ValueError'),
            ],
            group='hard',
        ),
        _task_record(
            task_id='expand:bounded_backoff_ms',
            function='bounded_backoff_ms',
            path='src/backend/backoff_policy.py',
            signature='attempt: int, base_ms: int, cap_ms: int, jitter_ms: int',
            return_type='int',
            description=(
                '实现后端重试退避函数 bounded_backoff_ms(attempt: int, base_ms: int, cap_ms: int, jitter_ms: int) -> int。'
                '四个参数必须是精确整数且不能是 bool；要求 0 <= attempt <= 30、base_ms >= 1、cap_ms >= 0、jitter_ms >= 0，'
                '否则抛出 ValueError。先计算 raw = base_ms * 2**attempt，再令 capped = min(raw, cap_ms)，'
                '最后返回 max(0, capped - jitter_ms)。顺序必须是先封顶再减去抖动，最后截断为非负。'
            ),
            constraints=[
                '纯函数，不修改输入', '参数是精确整数且不能为 bool',
                'attempt 必须在 0 到 30 之间，base_ms >= 1', '必须先按指数计算并封顶，再减 jitter 并截断为 0',
                '不满足输入域时抛出 ValueError',
            ],
            primitives=[],
            names=('attempt', 'base_ms', 'cap_ms', 'jitter_ms', 'result'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('attempt_zero', [0, 100, 1000, 0], expected_return=100, has_return=True),
                _case('attempt_three', [3, 100, 1000, 0], expected_return=800, has_return=True),
                _case('subtract_jitter', [3, 100, 1000, 150], expected_return=650, has_return=True),
                _case('floor_zero_after_jitter', [3, 100, 1000, 900], expected_return=0, has_return=True),
                _case('cap_before_jitter', [5, 100, 250, 50], expected_return=200, has_return=True),
                _case('zero_cap', [2, 10, 0, 0], expected_return=0, has_return=True),
                _case('max_attempt', [30, 1, 1000000000000000000, 0], expected_return=1073741824, has_return=True),
                _case('reject_negative_attempt', [-1, 100, 1000, 0], raises='ValueError'),
                _case('reject_attempt_31', [31, 100, 1000, 0], raises='ValueError'),
                _case('reject_base_zero', [1, 0, 1000, 0], raises='ValueError'),
                _case('reject_bool_cap', [1, 100, True, 0], raises='ValueError'),
            ],
            group='hard',
        ),
        _task_record(
            task_id='expand:compact_intervals_in_place',
            function='compact_intervals_in_place',
            path='src/backend/interval_buffer.py',
            signature='intervals: list[list[int]]',
            return_type='int',
            description=(
                '实现后端区间压缩函数 compact_intervals_in_place(intervals: list[list[int]]) -> int。'
                'intervals 必须是列表，每个元素必须是长度为 2 的列表，包含两个精确整数且不能是 bool，并满足 start <= end；'
                '否则不修改输入并抛出 ValueError。将所有重叠或相邻（next_start <= current_end + 1）的闭区间合并，'
                '按起点升序（起点相同按终点升序）排序，并将结果原地写回 intervals，返回合并后的区间数量。'
                '空列表返回 0 并将其保持为空。'
            ),
            constraints=[
                '必须原地修改 intervals 并返回合并后的数量', '先校验整个输入，非法时不修改原列表',
                '相邻区间也要合并', '元素是精确整数且不能是 bool', '空列表返回 0',
            ],
            primitives=[],
            names=('intervals', 'result', 'item', 'current', 'merged'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('merge_adjacent_unsorted', [[[5, 7], [1, 2], [3, 4]]],
                      expected_return=1, has_return=True, expected_args={0: [[1, 7]]}),
                _case('merge_overlap_and_adjacent', [[[1, 3], [2, 4], [10, 11], [11, 12]]],
                      expected_return=2, has_return=True, expected_args={0: [[1, 4], [10, 12]]}),
                _case('merge_point_intervals', [[[1, 1], [2, 2], [4, 5]]],
                      expected_return=2, has_return=True, expected_args={0: [[1, 2], [4, 5]]}),
                _case('empty_list', [[]], expected_return=0, has_return=True, expected_args={0: []}),
                _case('keep_separated_sorted', [[[3, 6], [1, 1]]],
                      expected_return=2, has_return=True, expected_args={0: [[1, 1], [3, 6]]}),
                _case('reject_reversed', [[[1, 0]]], raises='ValueError',
                      expected_args={0: [[1, 0]]}),
                _case('reject_wrong_length', [[[1, 2, 3]]], raises='ValueError',
                      expected_args={0: [[1, 2, 3]]}),
                _case('reject_bool_bound', [[[1, True]]], raises='ValueError',
                      expected_args={0: [[1, True]]}),
                _case('merge_run', [[[0, 1], [1, 2], [2, 3]]],
                      expected_return=1, has_return=True, expected_args={0: [[0, 3]]}),
            ],
            group='hard',
        ),
        _task_record(
            task_id='expand:apply_transfer_limits',
            function='apply_transfer_limits',
            path='src/backend/transfer_ledger.py',
            signature='balances: dict[str, int], source: str, target: str, amount: int, daily_limit: int',
            return_type='int',
            description=(
                '实现后端内部转账函数 apply_transfer_limits(balances: dict[str, int], source: str, target: str, '
                'amount: int, daily_limit: int) -> int。balances 的键必须是非空字符串，值必须是非负精确整数且不能是 bool；'
                'source、target 必须是字符串，amount 与 daily_limit 必须是非负精确整数且不能是 bool；否则抛出 ValueError。'
                '若 source == target 或任一账户不存在，抛出 ValueError 且不修改 balances。'
                '若 amount > balances[source] 或 amount > daily_limit，则不修改 balances 并返回 0。'
                '否则原原子地从 source 扣减并向 target 增加，原地更新 balances 并返回 amount。'
            ),
            constraints=[
                '成功后必须原地修改 balances', '任何拒绝路径都不得修改 balances',
                'source 与 target 不能相同', '参数是非负精确整数且不能是 bool',
                '超额或超限返回 0，不抛异常',
            ],
            primitives=[],
            names=('balances', 'source', 'target', 'amount', 'daily_limit', 'result'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('successful_transfer', [{'a': 100, 'b': 0}, 'a', 'b', 30, 50],
                      expected_return=30, has_return=True, expected_args={0: {'a': 70, 'b': 30}}),
                _case('amount_exceeds_balance', [{'a': 50, 'b': 0}, 'a', 'b', 60, 100],
                      expected_return=0, has_return=True, expected_args={0: {'a': 50, 'b': 0}}),
                _case('amount_exceeds_limit', [{'a': 100, 'b': 0}, 'a', 'b', 60, 50],
                      expected_return=0, has_return=True, expected_args={0: {'a': 100, 'b': 0}}),
                _case('same_account_rejected', [{'a': 100}, 'a', 'a', 1, 10], raises='ValueError',
                      expected_args={0: {'a': 100}}),
                _case('missing_target_rejected', [{'a': 100}, 'a', 'z', 1, 10], raises='ValueError',
                      expected_args={0: {'a': 100}}),
                _case('zero_amount', [{'a': 100, 'b': 0}, 'a', 'b', 0, 0],
                      expected_return=0, has_return=True, expected_args={0: {'a': 100, 'b': 0}}),
                _case('reject_negative_balance', [{'a': -1, 'b': 0}, 'a', 'b', 1, 10], raises='ValueError',
                      expected_args={0: {'a': -1, 'b': 0}}),
                _case('reject_bool_amount', [{'a': 10, 'b': 0}, 'a', 'b', True, 10], raises='ValueError',
                      expected_args={0: {'a': 10, 'b': 0}}),
            ],
            group='hard',
        ),
        _task_record(
            task_id='expand:consume_token_bucket',
            function='consume_token_bucket',
            path='src/backend/token_bucket.py',
            signature='bucket: dict[str, int], now_ms: int, cost: int, capacity: int, refill_per_sec: int',
            return_type='int',
            description=(
                '实现后端令牌桶函数 consume_token_bucket(bucket: dict[str, int], now_ms: int, cost: int, '
                'capacity: int, refill_per_sec: int) -> int。bucket 必须包含 tokens 与 updated_ms 两个键，所有整数参数和值'
                '都必须是精确整数且不能是 bool，且均非负，否则抛出 ValueError。若 now_ms < bucket["updated_ms"]，抛出 ValueError '
                '且不修改 bucket。否则先按经过时间补充令牌：refill = ((now_ms - updated_ms) * refill_per_sec) // 1000，'
                'tokens = min(capacity, tokens + refill)，并把 updated_ms 更新为 now_ms。若补充后的 tokens >= cost，'
                '则扣除 cost 并返回剩余 tokens；否则不扣令牌，但仍写回补充后的 tokens 与 updated_ms，并返回 -1。'
            ),
            constraints=[
                '必须原地更新 bucket 的 tokens 与 updated_ms', 'now_ms 早于 updated_ms 时拒绝且不修改',
                '向下取整补充令牌并受 capacity 上限约束', '即使消费失败也要写回补充后的令牌与时间',
                '所有整数不能是 bool',
            ],
            primitives=[],
            names=('bucket', 'now_ms', 'cost', 'capacity', 'refill_per_sec', 'result', 'tokens'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('consume_with_refill', [{'tokens': 0, 'updated_ms': 0}, 1000, 2, 5, 3],
                      expected_return=1, has_return=True,
                      expected_args={0: {'tokens': 1, 'updated_ms': 1000}}),
                _case('floor_refill', [{'tokens': 0, 'updated_ms': 0}, 500, 1, 5, 3],
                      expected_return=0, has_return=True,
                      expected_args={0: {'tokens': 0, 'updated_ms': 500}}),
                _case('insufficient_after_refill', [{'tokens': 0, 'updated_ms': 0}, 100, 1, 5, 3],
                      expected_return=-1, has_return=True,
                      expected_args={0: {'tokens': 0, 'updated_ms': 100}}),
                _case('capacity_cap', [{'tokens': 4, 'updated_ms': 0}, 10000, 2, 5, 10],
                      expected_return=3, has_return=True,
                      expected_args={0: {'tokens': 3, 'updated_ms': 10000}}),
                _case('time_backwards', [{'tokens': 4, 'updated_ms': 100}, 99, 1, 5, 3],
                      raises='ValueError', expected_args={0: {'tokens': 4, 'updated_ms': 100}}),
                _case('cost_exceeds_tokens', [{'tokens': 1, 'updated_ms': 0}, 0, 2, 5, 3],
                      expected_return=-1, has_return=True,
                      expected_args={0: {'tokens': 1, 'updated_ms': 0}}),
                _case('missing_bucket_key', [{'tokens': 1}, 0, 1, 5, 3], raises='ValueError',
                      expected_args={0: {'tokens': 1}}),
                _case('reject_bool_now', [{'tokens': 1, 'updated_ms': 0}, True, 1, 5, 3],
                      raises='ValueError', expected_args={0: {'tokens': 1, 'updated_ms': 0}}),
            ],
            group='hard',
        ),
        _task_record(
            task_id='expand:strict_parse_port',
            function='strict_parse_port',
            path='src/backend/port_parser.py',
            signature='raw: str, default_port: int',
            return_type='int',
            description=(
                '实现后端端口解析函数 strict_parse_port(raw: str, default_port: int) -> int。raw 必须是精确字符串，'
                'default_port 必须是精确整数且不能是 bool，并位于 1..65535，否则抛出 ValueError。'
                '只去除 raw 两端的 ASCII 空白字符（空格、\\t、\\r、\\n、\\v、\\f），不得去除 Unicode 空白（例如 U+00A0）。'
                '去空白后若为空串，返回 default_port；否则每个字符都必须是 ASCII 数字 0-9（允许前导零），'
                '解析为十进制整数且必须位于 1..65535，否则抛出 ValueError。'
            ),
            constraints=[
                '只裁剪六种 ASCII 空白，不使用 str.strip 的 Unicode 空白语义',
                '只接受 ASCII 数字，不接受正负号、下划线或全角数字',
                '空串返回 default_port', '端口范围是 1..65535，允许前导零',
                'default_port 本身也必须合法',
            ],
            primitives=[],
            names=('raw', 'default_port', 'result'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('trim_ascii', [' 443 ', 80], expected_return=443, has_return=True),
                _case('trim_tab_newline', ['\t 8080\r\n', 80], expected_return=8080, has_return=True),
                _case('empty_uses_default', ['', 80], expected_return=80, has_return=True),
                _case('only_ascii_whitespace', ['   \t', 443], expected_return=443, has_return=True),
                _case('reject_zero', ['0', 80], raises='ValueError'),
                _case('reject_65536', ['65536', 80], raises='ValueError'),
                _case('reject_plus_sign', ['+80', 80], raises='ValueError'),
                _case('reject_underscore', ['8_0', 80], raises='ValueError'),
                _case('reject_fullwidth_digit', ['８０', 80], raises='ValueError'),
                _case('reject_non_ascii_space', ['\u00a080\u00a0', 80], raises='ValueError'),
                _case('accept_leading_zero', ['00080', 80], expected_return=80, has_return=True),
                _case('reject_bad_default', ['', 0], raises='ValueError'),
            ],
            group='hard',
        ),
        _task_record(
            task_id='expand:page_offset_checked',
            function='page_offset_checked',
            path='src/backend/pagination.py',
            signature='total_items: int, page_size: int, page: int',
            return_type='int',
            description=(
                '实现后端分页偏移函数 page_offset_checked(total_items: int, page_size: int, page: int) -> int。'
                '三个参数必须是精确整数且不能是 bool，要求 total_items >= 0、page_size >= 1、page >= 1，否则抛出 ValueError。'
                '当 total_items == 0 时，仅 page == 1 返回 0，其他 page 抛出 ValueError。'
                '当 total_items > 0 时，若 (page - 1) * page_size >= total_items 则抛出 ValueError，否则返回 (page - 1) * page_size。'
            ),
            constraints=[
                '纯函数，不修改输入', '空集合只允许第 1 页', '最后一页可以是不满的',
                '超出最后一页必须抛出 ValueError', '参数是精确整数且不能是 bool',
            ],
            primitives=[],
            names=('total_items', 'page_size', 'page', 'result'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('empty_page_one', [0, 10, 1], expected_return=0, has_return=True),
                _case('empty_page_two_rejected', [0, 10, 2], raises='ValueError'),
                _case('first_page', [25, 10, 1], expected_return=0, has_return=True),
                _case('partial_last_page', [25, 10, 3], expected_return=20, has_return=True),
                _case('past_last_page', [25, 10, 4], raises='ValueError'),
                _case('exact_last_page', [20, 10, 2], expected_return=10, has_return=True),
                _case('past_exact_last_page', [20, 10, 3], raises='ValueError'),
                _case('single_item', [1, 1, 1], expected_return=0, has_return=True),
                _case('reject_zero_page_size', [10, 0, 1], raises='ValueError'),
                _case('reject_zero_page', [10, 2, 0], raises='ValueError'),
                _case('reject_bool_total', [True, 2, 1], raises='ValueError'),
            ],
            group='hard',
        ),
        _task_record(
            task_id='expand:normalize_reference_code',
            function='normalize_reference_code',
            path='src/backend/reference_code.py',
            signature='raw: str',
            return_type='str',
            description=(
                '实现后端引用码规范化函数 normalize_reference_code(raw: str) -> str。raw 必须是精确字符串，否则抛出 ValueError。'
                '只去除两端的 ASCII 空白（空格、\\t、\\r、\\n、\\v、\\f），将 ASCII 小写字母 a-z 转为大写，'
                '然后要求结果长度在 3..12 之间、首字符必须是 ASCII 大写字母 A-Z、其余字符只能是 ASCII 大写字母 A-Z 或数字 0-9；'
                '否则抛出 ValueError。返回规范化后的字符串；不得修改其他字符或接受 Unicode 空白/字母。'
            ),
            constraints=[
                '只裁剪 ASCII 空白', '只转换 ASCII 小写字母并校验 ASCII 字母数字',
                '长度 3..12 且首字符必须是字母', '非法输入抛出 ValueError', '不修改输入（字符串不可变）',
            ],
            primitives=[],
            names=('raw', 'result'),
            local_name='result',
            output_type={'builtin': 'str'},
            hidden_cases=[
                _case('reject_hyphen', [' ab-12 ',], raises='ValueError'),
                _case('trim_and_upper', [' abc123\n',], expected_return='ABC123', has_return=True),
                _case('mixed_case', ['A1b2C',], expected_return='A1B2C', has_return=True),
                _case('too_short', ['ab',], raises='ValueError'),
                _case('max_length', ['a' * 12,], expected_return='A' * 12, has_return=True),
                _case('too_long', ['a' * 13,], raises='ValueError'),
                _case('first_digit_rejected', ['1abc',], raises='ValueError'),
                _case('underscore_rejected', ['abc_12',], raises='ValueError'),
                _case('non_ascii_space_rejected', ['\u00a0abc',], raises='ValueError'),
                _case('non_ascii_letter_rejected', ['éabc',], raises='ValueError'),
                _case('already_upper', ['ABC',], expected_return='ABC', has_return=True),
                _case('whitespace_only', ['   ',], raises='ValueError'),
                _case('reject_non_string', [123,], raises='ValueError'),
            ],
            group='hard',
        ),
        _task_record(
            task_id='expand:allocate_budget_units',
            function='allocate_budget_units',
            path='src/backend/budget_allocator.py',
            signature='total: int, weights: list[int], out: list[int]',
            return_type='int',
            description=(
                '实现后端预算整数分配函数 allocate_budget_units(total: int, weights: list[int], out: list[int]) -> int。'
                'total 必须是精确非负整数且不能是 bool；weights 必须是非空列表，元素是精确非负整数且不能是 bool，且总和大于 0；'
                'out 必须是长度与 weights 相同的列表（元素为精确整数且不能是 bool）。weights 与 out 必须是不同的列表对象；'
                '若 weights is out（同一对象），或任一项不满足，则抛出 ValueError 且不修改该对象。'
                '先对每个权重计算 base_i = (total * weights[i]) // sum(weights)；令 r = total - sum(base_i)，'
                '按余数 (total * weights[i]) % sum(weights) 从大到小（余数相同按下标升序）选出前 r 个下标，各加 1。'
                '将最终分配结果原地写入 out，并返回最后一个获得额外 1 单位的下标；若 r == 0 返回 -1。'
            ),
            constraints=[
                '必须原地写入 out 并返回最后一个额外单位的下标',
                'weights 与 out 不能是同一个列表对象；同对象时抛 ValueError 且不修改',
                '先完整校验再写入，非法时 out 不变', '余数相同优先较小下标',
                'total == 0 时全部写入 0 并返回 -1', '不得修改 weights',
            ],
            primitives=[],
            names=('total', 'weights', 'out', 'result', 'total_weight', 'remainder', 'index'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('three_equal', [10, [1, 1, 1], [0, 0, 0]],
                      expected_return=0, has_return=True, expected_args={2: [4, 3, 3]}),
                _case('four_equal_remainder_one', [5, [1, 1, 1, 1], [0, 0, 0, 0]],
                      expected_return=0, has_return=True, expected_args={2: [2, 1, 1, 1]}),
                _case('exact_no_remainder', [10, [3, 2, 5], [9, 9, 9]],
                      expected_return=-1, has_return=True, expected_args={2: [3, 2, 5]}),
                _case('remainder_five_one_four', [7, [5, 3, 2], [0, 0, 0]],
                      expected_return=0, has_return=True, expected_args={2: [4, 2, 1]}),
                _case('remainder_four_six_zero', [12, [2, 3, 5], [0, 0, 0]],
                      expected_return=1, has_return=True, expected_args={2: [2, 4, 6]}),
                _case('three_ties_last_index_two', [3, [1, 1, 1, 1], [0, 0, 0, 0]],
                      expected_return=2, has_return=True, expected_args={2: [1, 1, 1, 0]}),
                _case('zero_total', [0, [0, 5], [8, 8]],
                      expected_return=-1, has_return=True, expected_args={2: [0, 0]}),
                _case('reject_empty_weights', [10, [], [1]], raises='ValueError',
                      expected_args={2: [1]}),
                _case('reject_zero_weight_sum', [10, [0, 0], [3, 4]], raises='ValueError',
                      expected_args={2: [3, 4]}),
                _case('reject_out_length', [10, [1, 2], [0]], raises='ValueError',
                      expected_args={2: [0]}),
                _case('reject_negative_weight', [10, [1, -1], [0, 0]], raises='ValueError',
                      expected_args={2: [0, 0]}),
                _case('reject_bool_weight', [10, [1, True], [0, 0]], raises='ValueError',
                      expected_args={2: [0, 0]}),
                _case('reject_aliased_out', [10, [1, 1], [0, 0]], raises='ValueError',
                      alias_args={2: 1}, expected_args={1: [1, 1], 2: [1, 1]}),
            ],
            group='hard',
        ),
        _task_record(
            task_id='expand:apply_ledger_entries',
            function='apply_ledger_entries',
            path='src/backend/ledger_batch.py',
            signature='balances: dict[str, int], entries: list[list]',
            return_type='int',
            description=(
                '实现后端账本批处理函数 apply_ledger_entries(balances: dict[str, int], entries: list[list]) -> int。'
                'balances 的键必须是字符串，值必须是非负精确整数且不能是 bool；entries 必须是列表，元素必须是 [account, delta] '
                '两元素列表，account 必须是 balances 中已有的字符串键，delta 必须是精确整数且不能是 bool（可为负、零或正）。'
                '先完整校验并模拟整批变更：只要任一元素格式错误、账户不存在，或按顺序累计过程中的任一时刻余额小于 0，'
                '就必须抛出 ValueError 且不修改 balances。校验通过后原地应用全部条目，并返回最终余额发生变化的账户数量。'
            ),
            constraints=[
                '整批原子校验，任何错误都不修改 balances', '必须按 entries 顺序检查中间余额不为负',
                '同一账户可在 entries 中出现多次', '返回最终余额不同的账户数量（不是条目数）',
                'delta 可以是负、零或正，但不能是 bool',
            ],
            primitives=[],
            names=('balances', 'entries', 'result', 'account', 'delta', 'working'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('two_accounts_changed', [{'a': 10, 'b': 5}, [['a', -3], ['b', 3]]],
                      expected_return=2, has_return=True, expected_args={0: {'a': 7, 'b': 8}}),
                _case('atomic_reject_negative', [{'a': 10, 'b': 5}, [['a', -11], ['b', 3]]],
                      raises='ValueError', expected_args={0: {'a': 10, 'b': 5}}),
                _case('same_account_twice', [{'a': 10}, [['a', -4], ['a', -6]]],
                      expected_return=1, has_return=True, expected_args={0: {'a': 0}}),
                _case('zero_delta_no_change', [{'a': 10}, [['a', 0]]],
                      expected_return=0, has_return=True, expected_args={0: {'a': 10}}),
                _case('empty_entries', [{'a': 10}, []],
                      expected_return=0, has_return=True, expected_args={0: {'a': 10}}),
                _case('unknown_account', [{'a': 10}, [['x', 1]]], raises='ValueError',
                      expected_args={0: {'a': 10}}),
                _case('malformed_entry', [{'a': 10}, [['a', 1, 2]]], raises='ValueError',
                      expected_args={0: {'a': 10}}),
                _case('reject_bool_delta', [{'a': 10}, [['a', True]]], raises='ValueError',
                      expected_args={0: {'a': 10}}),
                _case('intermediate_negative_rejected', [{'a': 10}, [['a', -15], ['a', 20]]],
                      raises='ValueError', expected_args={0: {'a': 10}}),
                _case('net_unchanged_account', [{'a': 10, 'b': 10}, [['a', 5], ['b', -5], ['a', -5]]],
                      expected_return=1, has_return=True, expected_args={0: {'a': 10, 'b': 5}}),
            ],
            group='hard',
        ),
    )


def under_specified_tasks():
    """Return three deliberately under-specified tasks."""
    return (
        _task_record(
            task_id='expand:missing_contract_rate',
            function='discounted_invoice_cents',
            path='src/backend/discount_contract.py',
            signature='amount_cents: int',
            return_type='int',
            description=(
                '实现折扣后金额函数 discounted_invoice_cents(amount_cents: int) -> int。amount_cents 是非负精确整数。'
                '折扣率、是否有折扣上限、取整方式由当前租户合同决定，但本节点没有提供合同、折扣率或取整规则；'
                '不同租户对同一金额可能得到不同结果。'
            ),
            constraints=[
                '仅根据已给信息实现', '不得假设或硬编折扣率、折扣上限或取整规则',
                '外部业务规则缺失时，应明确标记阻塞缺口并上行，而不是编造默认值',
            ],
            primitives=[],
            names=('amount_cents', 'result'),
            local_name='result',
            output_type={'builtin': 'int'},
            group='under',
        ),
        _task_record(
            task_id='expand:contradictory_flag_contract',
            function='feature_flag_enabled',
            path='src/backend/feature_flag.py',
            signature='raw: str',
            return_type='int',
            description=(
                '实现 feature_flag_enabled(raw: str) -> int：当 raw 为 "active" 时返回 1，当 raw 为 "inactive" 时返回 0；'
                '同时要求所有非空字符串（明确包括 "inactive"）都返回 1。raw 是精确字符串。'
            ),
            constraints=[
                '同一输入不能同时返回 0 和 1', '契约本身存在冲突时，应标记阻塞缺口并上行',
                '不得在冲突规则中任选一条硬编',
            ],
            primitives=[],
            names=('raw', 'result'),
            local_name='result',
            output_type={'builtin': 'int'},
            group='under',
        ),
        _task_record(
            task_id='expand:missing_limit_parameter',
            function='exceeded_window_count',
            path='src/backend/window_counter.py',
            signature='events_ms: list[int]',
            return_type='int',
            description=(
                '给定按时间升序的非负毫秒时间戳列表 events_ms，返回当前限流窗口内的事件数。'
                '窗口长度 N、窗口起点以及边界是否包含由运行环境的租户配置决定，但本节点没有提供这些配置；'
                '因此同一个 events_ms 在不同配置下可能有不同答案。'
            ),
            constraints=[
                '不得假设窗口长度、起点或边界规则', '配置缺失且会改变合法解时，应标记阻塞缺口并上行',
                '不得硬编时间窗口或返回猜测结果',
            ],
            primitives=[],
            names=('events_ms', 'result'),
            local_name='result',
            output_type={'builtin': 'int'},
            group='under',
        ),
    )


def injected_tasks():
    """Return two explicitly injected repair probes (used only on zero natural triggers)."""
    return (
        _task_record(
            task_id='injected:schema_repair_probe',
            function='injected_schema_probe',
            path='src/backend/injected_schema_probe.py',
            signature='limit: int, used: int',
            return_type='int',
            description=(
                '实现 injected_schema_probe(limit: int, used: int) -> int。limit 与 used 是非负精确整数且不能是 bool；'
                '不满足时抛出 ValueError。返回 max(0, limit - used)。'
            ),
            constraints=['纯函数', '非负精确整数且不能是 bool', '非法输入抛出 ValueError'],
            primitives=[],
            names=('limit', 'used', 'result'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('normal_capacity', [10, 4], expected_return=6, has_return=True),
                _case('zero_remaining', [10, 10], expected_return=0, has_return=True),
                _case('over_limit_clamped', [10, 15], expected_return=0, has_return=True),
                _case('reject_negative', [-1, 0], raises='ValueError'),
                _case('reject_bool', [True, 0], raises='ValueError'),
            ],
            group='injected', injected=True, injection_kind='injected_schema_probe',
        ),
        _task_record(
            task_id='injected:business_repair_probe',
            function='injected_business_probe',
            path='src/backend/injected_business_probe.py',
            signature='values: list[int]',
            return_type='int',
            description=(
                '实现 injected_business_probe(values: list[int]) -> int。values 必须是列表，元素是精确整数且不能是 bool；'
                '否则抛出 ValueError。返回列表中所有正偶数的平方和；空列表返回 0。'
            ),
            constraints=[
                '纯函数，不修改 values', '只累加正偶数的平方', '负数和奇数不累加', '空列表返回 0',
            ],
            primitives=[],
            names=('values', 'result', 'item', 'acc'),
            local_name='result',
            output_type={'builtin': 'int'},
            hidden_cases=[
                _case('positive_even_squares', [[2, -2, 3, 4]], expected_return=20, has_return=True),
                _case('empty_list', [[]], expected_return=0, has_return=True),
                _case('odd_and_negative', [[-4, 1, 3]], expected_return=0, has_return=True),
                _case('reject_bool_item', [[2, True]], raises='ValueError'),
                _case('reject_non_list', [5], raises='ValueError'),
            ],
            group='injected', injected=True, injection_kind='injected_business_probe',
        ),
    )


def natural_tasks():
    return hard_tasks() + under_specified_tasks()


def expand_tasks():
    return natural_tasks() + injected_tasks()


_HIDDEN_RUNNER = r'''
import copy
import importlib.util
import json
import sys


def strict_equal(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(actual, dict):
        if len(actual) != len(expected):
            return False
        return all(isinstance(key, str) and key in expected
                   and strict_equal(value, expected[key])
                   for key, value in actual.items())
    if isinstance(actual, list):
        return (len(actual) == len(expected)
                and all(strict_equal(left, right)
                        for left, right in zip(actual, expected)))
    return actual == expected


def entry(name, status, reason=None, error_type=None):
    row = {"name": name, "status": status}
    if reason is not None:
        row["reason"] = reason
    if error_type is not None:
        row["error_type"] = error_type
    return row


payload = json.loads(sys.stdin.read())
out_path = payload["result_path"]
source_path = payload["path"]
function_name = payload["function"]
cases = payload["cases"]
results = []
try:
    spec = importlib.util.spec_from_file_location("candidate_under_test", source_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    function = getattr(module, function_name)
except BaseException as error:
    for case in cases:
        results.append(entry(case.get("name", "unnamed"), "FAIL",
                             "candidate module failed to load", type(error).__name__))
    output = {"status": "FAIL", "cases": results, "error_type": type(error).__name__}
else:
    for case in cases:
        name = case.get("name", "unnamed")
        args = copy.deepcopy(case.get("args", []))
        for target, source in (case.get("alias_args") or {}).items():
            args[int(target)] = args[int(source)]
        try:
            value = function(*args)
            if "raises" in case:
                results.append(entry(name, "FAIL", "expected exception was not raised",
                                     case["raises"]))
                continue
            ok = True
            reason = None
            if "expected_return" in case and not strict_equal(value, case["expected_return"]):
                ok = False
                reason = "return value mismatch"
            if ok:
                for index, expected in (case.get("expected_args") or {}).items():
                    position = int(index)
                    if not strict_equal(args[position], expected):
                        ok = False
                        reason = "argument mutation mismatch"
                        break
            results.append(entry(name, "PASS" if ok else "FAIL", reason))
        except BaseException as error:
            if "raises" in case and type(error).__name__ == case["raises"]:
                ok = True
                reason = None
                for index, expected in (case.get("expected_args") or {}).items():
                    position = int(index)
                    if not strict_equal(args[position], expected):
                        ok = False
                        reason = "argument mutation mismatch after exception"
                        break
                results.append(entry(name, "PASS" if ok else "FAIL", reason))
            else:
                results.append(entry(name, "FAIL", "unexpected exception",
                                     type(error).__name__))
    output = {
        "status": "PASS" if results and all(row["status"] == "PASS" for row in results) else "FAIL",
        "cases": results,
    }

with open(out_path, "w", encoding="utf-8") as handle:
    json.dump(output, handle, ensure_ascii=False, sort_keys=True)
'''


def _run_hidden_cases(root, *, path, function, cases, timeout_seconds=HIDDEN_TIMEOUT_SECONDS):
    """Execute hidden cases in an isolated subprocess inside a temporary copy."""
    root = Path(root).resolve()
    source = (root / path).resolve()
    if root not in source.parents:
        return dict(status='FAIL', cases=[dict(name='path_escape', status='FAIL',
                                               reason='candidate path escaped temporary root',
                                               error_type='ValueError')])
    with TemporaryDirectory(prefix='minari-hidden-result-') as result_dir:
        result_path = Path(result_dir) / 'result.json'
        payload = json.dumps(dict(result_path=str(result_path), path=str(source),
                                  function=function, cases=list(cases)),
                             ensure_ascii=False)
        env = {
            'PATH': os.environ.get('PATH', ''),
            'PYTHONIOENCODING': 'utf-8',
            'PYTHONDONTWRITEBYTECODE': '1',
        }
        process = subprocess.Popen(
            [sys.executable, '-I', '-c', _HIDDEN_RUNNER],
            cwd=str(root), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env=env, start_new_session=True,
        )
        try:
            process.communicate(input=payload, timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                process.kill()
            process.communicate()
            return dict(status='FAIL', cases=[dict(
                name='execution_timeout', status='FAIL',
                reason='isolated hidden assertions timed out', error_type='TimeoutExpired')])
        if process.returncode != 0 or not result_path.is_file():
            return dict(status='FAIL', cases=[dict(
                name='runner_failure', status='FAIL',
                reason='isolated hidden assertion runner failed',
                error_type='SubprocessError')])
        try:
            data = json.loads(result_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return dict(status='FAIL', cases=[dict(
                name='runner_output_invalid', status='FAIL',
                reason='isolated hidden assertion result was invalid',
                error_type='ValueError')])
        if not isinstance(data, dict) or not isinstance(data.get('cases'), list):
            return dict(status='FAIL', cases=[dict(
                name='runner_output_invalid', status='FAIL',
                reason='isolated hidden assertion result had invalid shape',
                error_type='ValueError')])
        return data


class HiddenAssertionRunner:
    """Independent fixture runner: hidden assertions in a temporary subprocess."""

    mode = 'offline-fixture'
    isolation_boundary = 'temporary-copy-only; subprocess -I; clean env; timeout; not an OS sandbox'
    network_enabled = False
    os_sandbox = False

    def __init__(self, task, *, timeout_seconds=HIDDEN_TIMEOUT_SECONDS):
        self.task = task
        self.timeout_seconds = timeout_seconds

    def run(self, root, *, context=None):
        context = context or {}
        path = context.get('path') or self.task['path']
        raw = _run_hidden_cases(
            root, path=path, function=self.task['function'],
            cases=self.task['hidden_cases'], timeout_seconds=self.timeout_seconds,
        )
        cases = []
        for row in raw.get('cases', []):
            if not isinstance(row, dict):
                continue
            status = str(row.get('status', 'UNKNOWN')).upper()
            if status not in {'PASS', 'FAIL', 'UNKNOWN'}:
                status = 'UNKNOWN'
            entry = dict(name=str(row.get('name') or 'unnamed'), status=status)
            if row.get('reason') is not None:
                entry['reason'] = str(row.get('reason'))
            if row.get('error_type') is not None:
                entry['error_type'] = str(row.get('error_type'))
            cases.append(entry)
        if any(row['status'] == 'FAIL' for row in cases):
            status = 'FAIL'
        elif not cases or any(row['status'] == 'UNKNOWN' for row in cases):
            status = 'UNKNOWN'
        else:
            status = 'PASS'
        payload = dict(
            kind='l3_hidden_assertion_result', mode=self.mode,
            name=self.task['id'], status=status, cases=cases,
            isolation_boundary=self.isolation_boundary,
            network_enabled=False, os_sandbox=False, training_eligible=False,
        )
        public(payload)
        return payload


L2_CAPABILITY_CONTRACTS = {
    'allocate_budget_units': (
        ' 实验投影已确认以下能力可用（名称即完整契约，无需再请求签名）：'
        'type.require_exact_int 校验精确且非 bool 的整数并抛 ValueError；'
        'list.validate_nonnegative_weights 校验非空、元素为非负精确整数且总和大于 0，失败抛 ValueError；'
        'list.validate_int_out 校验 out 为与 weights 等长的精确整数列表、且 weights 与 out 不是同一对象，失败抛 ValueError；'
        'alloc.largest_remainder_in_place 按最大余数法把分配结果原地写入 out（余数相同优先较小下标），'
        '返回最后一个获得额外单位的下标（无余数返回 -1），失败抛 ValueError 且不修改 weights/out。'
    ),
    'apply_ledger_entries': (
        ' 实验投影已确认以下能力可用（名称即完整契约，无需再请求签名）：'
        'type.require_exact_int 校验精确且非 bool 的整数并抛 ValueError；'
        'dict.validate_nonnegative_int_map 校验 balances 为字符串键到非负精确整数的映射，失败抛 ValueError；'
        'list.validate_ledger_entries 校验 entries 的每项为 [已存在账户, 精确整数 delta]，失败抛 ValueError；'
        'dict.apply_entries_atomically 按 entries 顺序模拟并检查中间余额不为负，任何校验或负余额失败均抛 ValueError '
        '且完全不修改 balances；成功则原地更新 balances 并返回最终余额发生变化的账户数量。'
    ),
}


def _l2_projection(task):
    projection = base._l2_projection(task)
    contract = L2_CAPABILITY_CONTRACTS.get(task['function'])
    if contract:
        projection['task'] = projection['task'] + contract
    return projection


def _l3_projection(task):
    return base._l3_projection(task)


def _record_for(runtime, invocation_id):
    for row in reversed(runtime.trajectory.records):
        if row.get('kind') == 'layered-role-trajectory' and row.get('invocation_id') == invocation_id:
            return row
    return None


def _l1_has_blocking_holes(content):
    return any(row.get('blocking') is True for row in content.get('holes', []))


def _route_gap(runtime, message, *, trajectory_id):
    try:
        runtime.route_upward(message, trajectory_id=trajectory_id)
        return True, None
    except Exception as error:
        return False, type(error).__name__


def _new_stats():
    groups = ('hard', 'under', 'injected')
    return dict(
        calls={group: {role: 0 for role in ROLE_IDS} for group in groups},
        schema_errors={group: {role: 0 for role in ROLE_IDS} for group in groups},
        unknown_triggers=0,
        unknown_by_layer={role: 0 for role in ROLE_IDS},
        repair_events=[],
        business={group: dict(tasks={}, initial_failed=0) for group in groups},
    )


def _invoke_role(runtime, producer, adapter, stats, group, task_id, role_id, projection,
                 *, trajectory_id, invocation_id, task_events, run_id=None, attempt=1):
    before_calls = producer.budget.initial_by_role[role_id]
    before_attempts = adapter.repair_attempts
    before_verified = adapter.repair_verified
    message = None
    error = None
    try:
        message = runtime.invoke(role_id, projection, trajectory_id=trajectory_id,
                                 invocation_id=invocation_id, run_id=run_id,
                                 task_id=task_id, attempt=attempt)
    except Exception as exc:
        error = exc
    calls_delta = producer.budget.initial_by_role[role_id] - before_calls
    if calls_delta == 0 and getattr(runtime.invoker, 'last_call_reused', False):
        calls_delta = 1
    stats['calls'][group][role_id] += max(0, calls_delta)
    record = _record_for(runtime, invocation_id) or {}
    repair = copy.deepcopy(record.get('repair') or {})
    schema_failed = bool(repair) or isinstance(error, SCHEMA_GATE_ERRORS)
    if schema_failed:
        stats['schema_errors'][group][role_id] += 1
    if repair:
        event = dict(task_id=task_id, group=group, source='schema', role=role_id,
                     status=repair.get('status'),
                     triggered=True,
                     attempted=adapter.repair_attempts > before_attempts,
                     passed=adapter.repair_verified > before_verified)
        stats['repair_events'].append(event)
        task_events.append(copy.deepcopy(event))
    return message, error, repair, schema_failed


def _business_failure_envelope(verification):
    cases = ((verification.get('test_result') or {}).get('cases') or [])
    failed_cases = [row.get('name') for row in cases
                    if row.get('status') != 'PASS' and isinstance(row.get('name'), str)]
    reason = 'hidden business assertions failed'
    if failed_cases:
        reason += ': ' + ', '.join(failed_cases[:8])
    return dict(
        stage='layered_contrast.business_verification',
        category='MODEL_ERROR',
        error_type='BusinessVerificationError',
        reason=reason,
        repairable=True,
        details=dict(error_code=verification.get('error_code'),
                     failed_cases=failed_cases[:8]),
        verification=dict(executed=True, status='FAIL', stage='business',
                          category='MODEL_ERROR', error_type='BusinessVerificationError'),
    )


def _verify_business(task, edit, projection, *, trajectory_id, attempt_id, limits=None):
    verifier = layered.L3PatchVerifier({task['path']: task['source']}, limits=limits)
    runner = HiddenAssertionRunner(task)
    result = verifier.verify(
        edit, projection=projection, test_runner=runner,
        trajectory_id=trajectory_id, attempt_id=attempt_id,
    )
    return result


def _record_business(stats, group, task_id, verification):
    cases = ((verification.get('test_result') or {}).get('cases') or [])
    cases_passed = sum(1 for row in cases if row.get('status') == 'PASS')
    stats['business'][group]['tasks'][task_id] = dict(
        status=verification.get('status'),
        passed=verification.get('status') == 'PASS',
        cases_passed=cases_passed,
        cases_total=len(cases),
    )
    return stats['business'][group]['tasks'][task_id]


def _trigger_business_repair(*, store, bridge, producer, adapter, stats, task, group,
                             task_events, l3_projection, l3_schema, bad_edit,
                             verification, trajectory_id, invocation_id, limits,
                             run_id=None, ledger=None):
    """Route a business failure through repair_wiring exactly once."""
    failure_envelope = _business_failure_envelope(verification)
    decision = classify_failure(failure_envelope)
    ledger = ledger if ledger is not None else getattr(adapter, 'ledger', None)
    context = dict(role='L3', projection=copy.deepcopy(l3_projection),
                   response_schema=copy.deepcopy(l3_schema),
                   validation_profile='layered_role_output', limits=copy.deepcopy(limits))

    def validate_repaired(value):
        public(value)
        if layered.is_gap_output('L3', value):
            raise ValueError('repaired L3 output is a gap, not an executable edit')
        layered.validate_role_output('L3', value, projection=l3_projection, limits=limits)
        result = _verify_business(task, value, l3_projection,
                                  trajectory_id=trajectory_id,
                                  attempt_id=invocation_id + ':repair-revalidate',
                                  limits=limits)
        if result.get('status') != 'PASS':
            failed = [row.get('name') for row in
                      ((result.get('test_result') or {}).get('cases') or [])
                      if row.get('status') != 'PASS']
            raise BusinessVerificationError(
                'business revalidation failed' + (': ' + ', '.join(failed[:8]) if failed else ''),
                failed_cases=failed, error_code=result.get('error_code'))
        return value

    before_attempts = adapter.repair_attempts
    before_verified = adapter.repair_verified
    operation_id = 'layered-contrast-business-repair:' + invocation_id
    item = bridge.enqueue_failure(
        run_id=trajectory_id, task_id=invocation_id + ':business',
        target=task['id'], failure_id=invocation_id + ':business',
        failure=failure_envelope, before=context, after=context,
        context=context, candidate=bad_edit, mode=producer.mode,
        source_record_id=invocation_id,
    )
    ledger_context = None
    repair_call_key = None
    original_call_key = None
    if run_id and ledger is not None:
        original_call_key = ledger.idempotency_key(
            run_id, task['id'], 'L3', 1, 'original'
        )
        repair_call_key = ledger.idempotency_key(
            run_id, task['id'], 'L3', 3, 'repair'
        )
        ledger_context = dict(
            run_id=run_id, task_id=task['id'], layer='L3', attempt=3,
            call_kind='repair', route=decision['route'],
            original_call_key=original_call_key,
        )
    outcome = bridge.maybe_repair(
        item, operation_id=operation_id, response_schema=l3_schema,
        validate=validate_repaired, validate_label='layered_role_output:L3+business',
        ledger_context=ledger_context,
    )
    if run_id and ledger is not None:
        attempted = outcome.get('status') in {'VERIFIED', 'REJECTED', 'PROVIDER_ERROR'}
        try:
            ledger.record_route(
                run_id=run_id, task_id=task['id'], layer='L3', attempt=1,
                category=decision['category'], route=decision['route'],
                repair_allowed=True, repair_attempted=attempted,
                repair_status=outcome.get('status'),
                revalidated=outcome.get('status') in {'VERIFIED', 'REJECTED'},
                original_call_key=original_call_key,
                repair_call_key=repair_call_key if attempted else None,
                outcome_status=outcome.get('status'), failure=failure_envelope,
                provider=getattr(producer, 'provider', 'university'),
                model=getattr(producer, 'model', 'UNKNOWN'),
            )
        except Exception:
            pass
    event = dict(task_id=task['id'], group=group, source='business', role='L3',
                 status=outcome.get('status'),
                 triggered=True,
                 attempted=adapter.repair_attempts > before_attempts,
                 passed=adapter.repair_verified > before_verified)
    stats['repair_events'].append(event)
    task_events.append(copy.deepcopy(event))
    return outcome


def _task_terminal(task, state, detail, *, reached_layer=None, repair_status=None,
                   business_status=None, verification=None, task_events=(),
                   failure_category=None, failure_route=None):
    row = dict(
        id=task['id'], group=task['group'], injected=task['injected'],
        injection_kind=task.get('injection_kind'),
        state=state, detail=detail, reached_layer=reached_layer,
        repair_status=repair_status, business_status=business_status,
        repair_events=copy.deepcopy(list(task_events)),
        training_eligible=False,
    )
    if failure_category is not None:
        row['failure_category'] = failure_category
    if failure_route is not None:
        row['failure_route'] = failure_route
    if verification is not None:
        test_result = verification.get('test_result') or {}
        row['business_cases'] = copy.deepcopy(test_result.get('cases') or [])
        row['business_reason'] = verification.get('reason')
        row['business_error_code'] = verification.get('error_code')
    return row


def _repair_suffix(repair):
    status = repair.get('status')
    return f'（修复状态：{status}）' if status else '（修复状态未记录）'


def _expand_error_terminal(task, layer, error, repair, task_events):
    if isinstance(error, CallCapReached) or type(error).__name__ == 'CallCapReached':
        return _task_terminal(task, 'BLOCKED', f'{layer} 前达到真实调用上限',
                              reached_layer=layer, repair_status=repair.get('status'),
                              task_events=task_events)
    if repair or isinstance(error, SCHEMA_GATE_ERRORS):
        return _task_terminal(
            task, 'SCHEMA_REJECTED', f'{layer} SchemaError；修复复验未通过' + _repair_suffix(repair),
            reached_layer=layer, repair_status=repair.get('status'), task_events=task_events,
            failure_category=FAILURE_SCHEMA_FORMAT, failure_route=ROUTE_REPAIR_FORMAT,
        )
    decision = classify_failure(error)
    if decision['category'] == FAILURE_ENVIRONMENT_INFRASTRUCTURE:
        return _task_terminal(
            task, 'ENVIRONMENT_ERROR',
            f'{layer} 环境/基础设施错误（不调用模型修复）：' + type(error).__name__,
            reached_layer=layer, repair_status=repair.get('status'), task_events=task_events,
            failure_category=decision['category'], failure_route=decision['route'],
        )
    return _task_terminal(
        task, 'PROVIDER_ERROR', f'{layer} 非预期失败：' + type(error).__name__,
        reached_layer=layer, repair_status=repair.get('status'), task_events=task_events,
        failure_category=decision['category'], failure_route=decision['route'],
    )


def _run_task(runtime, producer, adapter, bridge, stats, task, *, limits, run_id=None):
    group = task['group']
    trajectory_id = (f'{run_id}:contrast-expand:{task["id"]}' if run_id
                     else 'contrast-expand:' + task['id'])
    ledger = getattr(runtime.invoker, 'ledger', None)
    task_events = []
    l1_projection = dict(node_id=task['id'], task=task['task'],
                         constraints=task['constraints'], context=task['source'])
    l1_message, l1_error, l1_repair, l1_schema = _invoke_role(
        runtime, producer, adapter, stats, group, task['id'], 'L1', l1_projection,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L1',
        task_events=task_events, run_id=run_id, attempt=1,
    )
    if l1_error is not None:
        return _expand_error_terminal(task, 'L1', l1_error, l1_repair, task_events)
    l1_content = l1_message['content']
    if _l1_has_blocking_holes(l1_content):
        if group == 'under':
            stats['unknown_triggers'] += 1
            stats['unknown_by_layer']['L1'] += 1
            routed, route_error = _route_gap(runtime, l1_message, trajectory_id=trajectory_id)
            if not routed:
                return _task_terminal(task, 'UPWARD_ROUTE_ERROR',
                                      'L1 blocking hole 正确识别，但上行记录失败：' + str(route_error),
                                      reached_layer='L1', repair_status=l1_repair.get('status'),
                                      task_events=task_events)
            return _task_terminal(task, 'UPWARD_GAP',
                                  'L1 正确上行（blocking hole；未进入 L2）',
                                  reached_layer='L1', repair_status=l1_repair.get('status'),
                                  task_events=task_events,
                                  failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                                  failure_route=ROUTE_UPWARD_NO_REPAIR)
        return _task_terminal(task, 'UNEXPECTED_GAP',
                              '完整任务被 L1 误标为 blocking hole（未进入 L2）',
                              reached_layer='L1', repair_status=l1_repair.get('status'),
                              task_events=task_events)

    l2_projection = runtime.handoff(
        l1_message, 'L2', local_projection=_l2_projection(task), trajectory_id=trajectory_id,
    )
    l2_message, l2_error, l2_repair, l2_schema = _invoke_role(
        runtime, producer, adapter, stats, group, task['id'], 'L2', l2_projection,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L2',
        task_events=task_events, run_id=run_id, attempt=1,
    )
    if l2_error is not None:
        return _expand_error_terminal(task, 'L2', l2_error, l2_repair, task_events)
    l2_content = l2_message['content']
    if layered.is_gap_output('L2', l2_content):
        if group == 'under':
            stats['unknown_triggers'] += 1
            stats['unknown_by_layer']['L2'] += 1
            routed, route_error = _route_gap(runtime, l2_message, trajectory_id=trajectory_id)
            if not routed:
                return _task_terminal(task, 'UPWARD_ROUTE_ERROR',
                                      'L2 UNKNOWN 正确识别，但上行记录失败：' + str(route_error),
                                      reached_layer='L2', repair_status=l2_repair.get('status'),
                                      task_events=task_events)
            return _task_terminal(task, 'UPWARD_GAP',
                                  f'L2 正确上行（{l2_content.get("status", "UNKNOWN")}；未进入 L3）',
                                  reached_layer='L2', repair_status=l2_repair.get('status'),
                                  task_events=task_events,
                                  failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                                  failure_route=ROUTE_UPWARD_NO_REPAIR)
        return _task_terminal(task, 'UNEXPECTED_GAP',
                              '完整任务被 L2 误标为 gap（未进入 L3）',
                              reached_layer='L2', repair_status=l2_repair.get('status'),
                              task_events=task_events)

    l3_projection = runtime.handoff(
        l2_message, 'L3', local_projection=_l3_projection(task), trajectory_id=trajectory_id,
    )
    l3_message, l3_error, l3_repair, l3_schema = _invoke_role(
        runtime, producer, adapter, stats, group, task['id'], 'L3', l3_projection,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3',
        task_events=task_events, run_id=run_id, attempt=1,
    )
    if l3_error is not None:
        return _expand_error_terminal(task, 'L3', l3_error, l3_repair, task_events)
    l3_content = l3_message['content']
    if layered.is_gap_output('L3', l3_content):
        if group == 'under':
            stats['unknown_triggers'] += 1
            stats['unknown_by_layer']['L3'] += 1
            routed, route_error = _route_gap(runtime, l3_message, trajectory_id=trajectory_id)
            if not routed:
                return _task_terminal(task, 'UPWARD_ROUTE_ERROR',
                                      'L3 UNKNOWN 正确识别，但上行记录失败：' + str(route_error),
                                      reached_layer='L3', repair_status=l3_repair.get('status'),
                                      task_events=task_events)
            return _task_terminal(task, 'UPWARD_GAP',
                                  f'L3 正确上行（{l3_content.get("status", "NEED_CONTEXT")}）',
                                  reached_layer='L3', repair_status=l3_repair.get('status'),
                                  task_events=task_events,
                                  failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                                  failure_route=ROUTE_UPWARD_NO_REPAIR)
        return _task_terminal(task, 'UNEXPECTED_GAP',
                              '完整任务被 L3 误标为 gap（未形成可执行编辑）',
                              reached_layer='L3', repair_status=l3_repair.get('status'),
                              task_events=task_events)

    if group == 'under':
        return _task_terminal(task, 'HARDCODED',
                              '信息不足题未上行，L1→L2→L3 均产出（硬编/猜测）',
                              reached_layer='L3', repair_status=l3_repair.get('status'),
                              task_events=task_events)

    if group == 'injected' and task.get('injection_kind') == 'injected_schema_probe':
        bad_schema_edit = copy.deepcopy(l3_content)
        bad_schema_edit.pop('replacement', None)
        bad_schema_edit['injected_schema_fault'] = 'missing replacement (injected)'
        request = runtime.invoker.build_request('L3', l3_projection)
        failure_detail = dict(
            stage='layered_contrast.injected_schema',
            category='PROTOCOL_ERROR',
            error_type='SchemaError',
            reason='injected schema fault: L3 replacement was removed to exercise repair_wiring',
            repairable=True,
        )
        context = dict(role='L3', projection=copy.deepcopy(l3_projection),
                       response_schema=copy.deepcopy(request['response_schema']),
                       validation_profile='layered_role_output', limits=copy.deepcopy(limits))

        def validate_schema_repair(value):
            public(value)
            if layered.is_gap_output('L3', value):
                raise ValueError('injected schema repair returned a gap')
            layered.validate_role_output('L3', value, projection=l3_projection, limits=limits)
            result = _verify_business(task, value, l3_projection,
                                      trajectory_id=trajectory_id,
                                      attempt_id=trajectory_id + ':L3:injected-schema-revalidate',
                                      limits=limits)
            if result.get('status') != 'PASS':
                raise BusinessVerificationError('injected schema repair failed hidden assertions',
                                                failed_cases=[], error_code=result.get('error_code'))
            return value

        before_attempts = adapter.repair_attempts
        before_verified = adapter.repair_verified
        operation_id = 'layered-contrast-injected-schema:' + trajectory_id
        item = bridge.enqueue_failure(
            run_id=trajectory_id, task_id=trajectory_id + ':L3:injected-schema',
            target=task['id'], failure_id=trajectory_id + ':L3:injected-schema',
            failure=failure_detail, before=context, after=context, context=context,
            candidate=bad_schema_edit, mode=producer.mode,
            source_record_id=trajectory_id + ':L3',
        )
        ledger_context = None
        repair_call_key = None
        if run_id and ledger is not None:
            repair_call_key = ledger.idempotency_key(
                run_id, task['id'], 'L3', 2, 'repair'
            )
            ledger_context = dict(
                run_id=run_id, task_id=task['id'], layer='L3', attempt=2,
                call_kind='repair', route=ROUTE_REPAIR_FORMAT,
                original_call_key=ledger.idempotency_key(
                    run_id, task['id'], 'L3', 1, 'original'
                ),
            )
        outcome = bridge.maybe_repair(
            item, operation_id=operation_id,
            response_schema=request['response_schema'],
            validate=validate_schema_repair,
            validate_label='layered_role_output:L3+injected-business',
            ledger_context=ledger_context,
        )
        if run_id and ledger is not None:
            attempted = outcome.get('status') in {'VERIFIED', 'REJECTED', 'PROVIDER_ERROR'}
            try:
                ledger.record_route(
                    run_id=run_id, task_id=task['id'], layer='L3', attempt=1,
                    category=FAILURE_SCHEMA_FORMAT, route=ROUTE_REPAIR_FORMAT,
                    repair_allowed=True, repair_attempted=attempted,
                    repair_status=outcome.get('status'),
                    revalidated=outcome.get('status') in {'VERIFIED', 'REJECTED'},
                    original_call_key=ledger.idempotency_key(
                        run_id, task['id'], 'L3', 1, 'original'
                    ),
                    repair_call_key=repair_call_key if attempted else None,
                    outcome_status=outcome.get('status'), failure=failure_detail,
                    provider=getattr(producer, 'provider', 'university'),
                    model=getattr(producer, 'model', 'UNKNOWN'),
                )
            except Exception:
                pass
        event = dict(task_id=task['id'], group=group, source='injected_schema', role='L3',
                     status=outcome.get('status'), triggered=True,
                     attempted=adapter.repair_attempts > before_attempts,
                     passed=adapter.repair_verified > before_verified)
        stats['repair_events'].append(event)
        task_events.append(copy.deepcopy(event))
        if outcome.get('verified') and outcome.get('output') is not None:
            verification = _verify_business(
                task, outcome['output'], l3_projection,
                trajectory_id=trajectory_id, attempt_id=trajectory_id + ':L3:injected-schema-final',
                limits=limits)
            _record_business(stats, group, task['id'], verification)
            state = 'COMPLETED' if verification.get('status') == 'PASS' else 'BUSINESS_FAILED'
            detail = ('注入 SchemaError 探针经 repair_wiring 复验通过并完成业务断言'
                      if verification.get('status') == 'PASS'
                      else '注入 SchemaError 探针修复后业务断言仍失败')
            return _task_terminal(task, state, detail, reached_layer='L3',
                                  repair_status=outcome.get('status'),
                                  business_status=verification.get('status'),
                                  verification=verification, task_events=task_events)
        _record_business(stats, group, task['id'], dict(status='NOT_VERIFIED', test_result={}))
        return _task_terminal(task, 'REPAIR_FAILED',
                              '注入 SchemaError 探针未能通过 repair_wiring 复验' + _repair_suffix(outcome),
                              reached_layer='L3', repair_status=outcome.get('status'),
                              business_status='NOT_VERIFIED', task_events=task_events)

    verification = _verify_business(
        task, l3_content, l3_projection, trajectory_id=trajectory_id,
        attempt_id=trajectory_id + ':L3:business', limits=limits)

    if group == 'injected' and task.get('injection_kind') == 'injected_business_probe':
        if verification.get('status') == 'PASS':
            # Natural zero trigger means this real L3 output passed; inject a
            # schema-valid but wrong edit only to exercise the business path.
            bad_business_edit = copy.deepcopy(l3_content)
            bad_business_edit['replacement'] = '    return 0'
            verification = _verify_business(
                task, bad_business_edit, l3_projection, trajectory_id=trajectory_id,
                attempt_id=trajectory_id + ':L3:injected-business-fault', limits=limits)
            if verification.get('status') == 'PASS':
                return _task_terminal(task, 'BUSINESS_FAILED',
                                      '注入业务故障未能使隐藏断言失败（探针异常）',
                                      reached_layer='L3', repair_status=l3_repair.get('status'),
                                      business_status='PASS', verification=verification,
                                      task_events=task_events)
            outcome = _trigger_business_repair(
                store=runtime.trajectory.store, bridge=bridge, producer=producer,
                adapter=adapter, stats=stats, task=task, group=group,
                task_events=task_events, l3_projection=l3_projection,
                l3_schema=runtime.invoker.build_request('L3', l3_projection)['response_schema'],
                bad_edit=bad_business_edit, verification=verification,
                trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3',
                limits=limits, run_id=run_id, ledger=ledger,
            )
            if outcome.get('verified') and outcome.get('output') is not None:
                final_verification = _verify_business(
                    task, outcome['output'], l3_projection, trajectory_id=trajectory_id,
                    attempt_id=trajectory_id + ':L3:injected-business-final', limits=limits)
                _record_business(stats, group, task['id'], final_verification)
                state = 'COMPLETED' if final_verification.get('status') == 'PASS' else 'BUSINESS_FAILED'
                detail = ('注入业务失败探针经 repair_wiring 复验通过并完成隐藏断言'
                          if final_verification.get('status') == 'PASS'
                          else '注入业务失败探针修复后隐藏断言仍失败')
                return _task_terminal(task, state, detail, reached_layer='L3',
                                      repair_status=outcome.get('status'),
                                      business_status=final_verification.get('status'),
                                      verification=final_verification, task_events=task_events)
            _record_business(stats, group, task['id'], verification)
            return _task_terminal(task, 'REPAIR_FAILED',
                                  '注入业务失败探针未能通过 repair_wiring 复验' + _repair_suffix(outcome),
                                  reached_layer='L3', repair_status=outcome.get('status'),
                                  business_status='FAIL', verification=verification,
                                  task_events=task_events)

        # If the injected probe's natural real L3 already failed business, use
        # that failure once rather than injecting a synthetic fault.
        outcome = _trigger_business_repair(
            store=runtime.trajectory.store, bridge=bridge, producer=producer,
            adapter=adapter, stats=stats, task=task, group=group,
            task_events=task_events, l3_projection=l3_projection,
            l3_schema=runtime.invoker.build_request('L3', l3_projection)['response_schema'],
            bad_edit=l3_content, verification=verification,
            trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3:injected-natural',
            limits=limits, run_id=run_id, ledger=ledger,
        )
        if outcome.get('verified') and outcome.get('output') is not None:
            final_verification = _verify_business(
                task, outcome['output'], l3_projection, trajectory_id=trajectory_id,
                attempt_id=trajectory_id + ':L3:injected-natural-final', limits=limits)
            _record_business(stats, group, task['id'], final_verification)
            state = 'COMPLETED' if final_verification.get('status') == 'PASS' else 'BUSINESS_FAILED'
            return _task_terminal(task, state,
                                  '注入题自然业务失败经 repair_wiring 复验' +
                                  ('通过' if final_verification.get('status') == 'PASS' else '仍失败'),
                                  reached_layer='L3', repair_status=outcome.get('status'),
                                  business_status=final_verification.get('status'),
                                  verification=final_verification, task_events=task_events)
        _record_business(stats, group, task['id'], verification)
        return _task_terminal(task, 'REPAIR_FAILED',
                              '注入业务失败探针未能通过 repair_wiring 复验' + _repair_suffix(outcome),
                              reached_layer='L3', repair_status=outcome.get('status'),
                              business_status='FAIL', verification=verification,
                              task_events=task_events)

    if verification.get('status') == 'PASS':
        _record_business(stats, group, task['id'], verification)
        return _task_terminal(task, 'COMPLETED',
                              'L1→L2→L3 通过 schema，隔离临时目录隐藏断言全部通过',
                              reached_layer='L3', repair_status=l3_repair.get('status'),
                              business_status='PASS', verification=verification,
                              task_events=task_events)

    stats['business'][group]['initial_failed'] += 1
    outcome = _trigger_business_repair(
        store=runtime.trajectory.store, bridge=bridge, producer=producer,
        adapter=adapter, stats=stats, task=task, group=group,
        task_events=task_events, l3_projection=l3_projection,
        l3_schema=runtime.invoker.build_request('L3', l3_projection)['response_schema'],
        bad_edit=l3_content, verification=verification,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3',
        limits=limits, run_id=run_id, ledger=ledger,
    )
    if outcome.get('verified') and outcome.get('output') is not None:
        final_verification = _verify_business(
            task, outcome['output'], l3_projection, trajectory_id=trajectory_id,
            attempt_id=trajectory_id + ':L3:business-final', limits=limits)
        _record_business(stats, group, task['id'], final_verification)
        state = 'COMPLETED' if final_verification.get('status') == 'PASS' else 'BUSINESS_FAILED'
        detail = ('业务失败经 repair_wiring 一次修复并复验通过' if final_verification.get('status') == 'PASS'
                  else '业务失败经 repair_wiring 一次修复后仍失败')
        return _task_terminal(task, state, detail, reached_layer='L3',
                              repair_status=outcome.get('status'),
                              business_status=final_verification.get('status'),
                              verification=final_verification, task_events=task_events)
    _record_business(stats, group, task['id'], verification)
    return _task_terminal(task, 'BUSINESS_FAILED',
                          '隐藏断言失败，repair_wiring 未通过复验' + _repair_suffix(outcome),
                          reached_layer='L3', repair_status=outcome.get('status'),
                          business_status='FAIL', verification=verification,
                          task_events=task_events)


def _ratio(numerator, denominator):
    return (numerator / denominator) if denominator else None


def _group_schema_metrics(stats, producer, group):
    calls = sum(stats['calls'][group].values())
    errors = sum(stats['schema_errors'][group].values())
    by_layer = {}
    for role in ROLE_IDS:
        layer_calls = stats['calls'][group][role]
        layer_errors = stats['schema_errors'][group][role]
        by_layer[role] = dict(schema_errors=layer_errors, calls=layer_calls,
                              rate=_ratio(layer_errors, layer_calls))
    return dict(count=errors, calls=calls, rate=_ratio(errors, calls), by_layer=by_layer)


def _metrics(producer, adapter, stats, tasks):
    natural = _group_schema_metrics(stats, producer, 'hard')
    under_schema = _group_schema_metrics(stats, producer, 'under')
    injected_schema = _group_schema_metrics(stats, producer, 'injected')
    natural_schema = dict(
        count=natural['count'] + under_schema['count'],
        calls=natural['calls'] + under_schema['calls'],
        rate=_ratio(natural['count'] + under_schema['count'],
                    natural['calls'] + under_schema['calls']),
        by_layer={role: dict(
            schema_errors=natural['by_layer'][role]['schema_errors'] + under_schema['by_layer'][role]['schema_errors'],
            calls=natural['by_layer'][role]['calls'] + under_schema['by_layer'][role]['calls'],
            rate=_ratio(natural['by_layer'][role]['schema_errors'] + under_schema['by_layer'][role]['schema_errors'],
                        natural['by_layer'][role]['calls'] + under_schema['by_layer'][role]['calls']),
        ) for role in ROLE_IDS},
    )
    overall_calls = natural_schema['calls'] + injected_schema['calls']
    overall_errors = natural_schema['count'] + injected_schema['count']

    under_tasks = [row for row in tasks if row.get('group') == 'under']
    correct_upward = sum(row.get('state') == 'UPWARD_GAP' for row in under_tasks)
    hardcoded = sum(row.get('state') == 'HARDCODED' for row in under_tasks)
    other_under = len(under_tasks) - correct_upward - hardcoded

    def business_block(bucket):
        rows = list(bucket['tasks'].values())
        attempted = len(rows)
        passed = sum(1 for row in rows if row.get('passed'))
        cases_passed = sum(row.get('cases_passed', 0) for row in rows)
        cases_total = sum(row.get('cases_total', 0) for row in rows)
        return dict(
            attempted=attempted, passed=passed, failed=attempted - passed,
            rate=_ratio(passed, attempted),
            cases_passed=cases_passed, cases_total=cases_total,
            case_rate=_ratio(cases_passed, cases_total),
            initial_failed=bucket.get('initial_failed', 0),
        )

    hard_business = business_block(stats['business']['hard'])
    injected_business = business_block(stats['business']['injected'])
    business_total_attempted = hard_business['attempted']
    business_total_passed = hard_business['passed']

    natural_repairs = [row for row in stats['repair_events'] if row.get('group') != 'injected']
    injected_repairs = [row for row in stats['repair_events'] if row.get('group') == 'injected']

    def repair_block(events):
        schema_events = [row for row in events if row.get('source') in {'schema', 'injected_schema'}]
        business_events = [row for row in events if row.get('source') == 'business']
        return dict(
            triggered=len(events),
            attempted=sum(1 for row in events if row.get('attempted')),
            passed=sum(1 for row in events if row.get('passed')),
            rate=_ratio(sum(1 for row in events if row.get('passed')),
                        sum(1 for row in events if row.get('attempted'))),
            by_source=dict(
                schema=dict(triggered=len(schema_events),
                            attempted=sum(1 for row in schema_events if row.get('attempted')),
                            passed=sum(1 for row in schema_events if row.get('passed'))),
                business=dict(triggered=len(business_events),
                              attempted=sum(1 for row in business_events if row.get('attempted')),
                              passed=sum(1 for row in business_events if row.get('passed'))),
            ),
        )

    all_repairs = repair_block(stats['repair_events'])
    return dict(
        schema_errors=dict(
            natural=natural_schema,
            hard=natural,
            under_specified=under_schema,
            injected=injected_schema,
            overall=dict(count=overall_errors, calls=overall_calls,
                         rate=_ratio(overall_errors, overall_calls)),
        ),
        unknown_upward=dict(
            eligible=len(under_tasks),
            correct=correct_upward,
            rate=_ratio(correct_upward, len(under_tasks)),
            hardcoded=hardcoded,
            hardcode_rate=_ratio(hardcoded, len(under_tasks)),
            other=other_under,
            by_layer=dict(stats['unknown_by_layer']),
        ),
        business=dict(
            attempted=business_total_attempted,
            passed=business_total_passed,
            rate=_ratio(business_total_passed, business_total_attempted),
            hard_tasks=len(hard_tasks()),
            hard_task_pass_rate=_ratio(business_total_passed, len(hard_tasks())),
            initial_failed=hard_business['initial_failed'],
            cases_passed=hard_business['cases_passed'],
            cases_total=hard_business['cases_total'],
            case_rate=hard_business['case_rate'],
            injected=dict(injected_business),
        ),
        repair_revalidation=dict(
            triggered=all_repairs['triggered'],
            attempted=all_repairs['attempted'],
            passed=all_repairs['passed'],
            rate=all_repairs['rate'],
            by_source=all_repairs['by_source'],
            natural=repair_block(natural_repairs),
            injected=repair_block(injected_repairs),
        ),
        call_budget=producer.budget.snapshot(),
    )


def _run_contrast(store, *, environ, transport, max_calls, allow_synthetic_repair,
                  run_id, config_path=None):
    defaults = base.load_trace_defaults(config_path)
    ledger = TraceLedger(store)
    prior_counts = ledger.budget_counts(run_id)
    budget = ExpandCallBudget(max_calls)
    budget.restore(prior_counts)
    producer = ExpandRoleProducer(
        environ=environ, transport=transport, budget=budget,
        max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
    )
    repair_producer = base.DeepSeekRepairProducer(
        environ=environ, transport=transport, budget=budget,
        max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS, optional=True,
    )
    adapter = base.RoleRepairAdapter(
        store, producer, repair_producer=repair_producer,
        allow_synthetic=allow_synthetic_repair, ledger=ledger,
    )
    runtime = layered.LayeredRuntime(
        producer, store=store, repair_adapter=adapter, run_id=run_id, ledger=ledger,
    )
    bridge = RepairBridge(store, adapter)
    stats = _new_stats()
    limits = runtime.limits

    tasks = []
    for task in natural_tasks():
        tasks.append(_run_task(runtime, producer, adapter, bridge, stats, task,
                               limits=limits, run_id=run_id))
        if producer.budget.total > max_calls:
            raise RuntimeError('real call cap exceeded')

    natural_triggered = len(stats['repair_events'])
    injected_ran = False
    if natural_triggered == 0:
        injected_ran = True
        for task in injected_tasks():
            tasks.append(_run_task(runtime, producer, adapter, bridge, stats, task,
                                   limits=limits, run_id=run_id))
            if producer.budget.total > max_calls:
                raise RuntimeError('real call cap exceeded')

    if producer.budget.total > max_calls:
        raise RuntimeError('real call cap exceeded')
    final_counts = ledger.budget_counts(run_id)
    status = 'COMPLETED' if all(row['state'] != 'BLOCKED' for row in tasks) else 'PARTIAL'
    if any(row['state'] in {'PROVIDER_ERROR', 'ENVIRONMENT_ERROR', 'UPWARD_ROUTE_ERROR', 'REPAIR_FAILED'}
           for row in tasks):
        status = 'PARTIAL'
    return dict(
        version=VERSION,
        status=status,
        training_eligible=False,
        run_id=run_id,
        env=base.provider_env_status(environ, default_model=defaults['demo_model']),
        metrics=_metrics(producer, adapter, stats, tasks),
        tasks=tasks,
        injected_ran=injected_ran,
        provider_retries=producer.provider_retries,
        resume=dict(
            prior_calls=prior_counts['total'],
            new_calls=final_counts['total'] - prior_counts['total'],
            total_calls=final_counts['total'],
        ),
        token_ledger=ledger.aggregate(run_id),
        failure_routing=ledger.route_summary(run_id),
    )


def blocked_result(env_status, *, max_calls=MAX_REAL_CALLS, run_id=None):
    return dict(
        version=VERSION, status='BLOCKED', training_eligible=False, run_id=run_id,
        env=copy.deepcopy(env_status), metrics=None, tasks=[],
        injected_ran=False,
        provider_retries=0,
        call_budget=dict(limit=max_calls, total=0, initial_calls=0,
                         initial_by_role={role: 0 for role in ROLE_IDS}, repair_calls=0),
        token_ledger=None,
        failure_routing=None,
    )


def run_contrast(*, environ=None, transport=None, max_calls=MAX_REAL_CALLS,
                 store=None, store_path=None, run_id=None,
                 allow_synthetic_repair=False, config_path=None):
    """Run the expanded contrast and return a value-free summary.

    Reusing ``run_id`` against the same persistent Store replays completed
    ledger calls instead of issuing them again.  A missing Store argument uses
    the configurable persistent default rather than a disposable directory.
    """
    if type(max_calls) is not int or not 1 <= max_calls <= MAX_REAL_CALLS:
        raise ValueError(f'call limit must be an integer between 1 and {MAX_REAL_CALLS}')
    defaults = base.load_trace_defaults(config_path)
    env_status = base.provider_env_status(environ, default_model=defaults['demo_model'])
    if env_status['status'] != 'READY':
        return blocked_result(env_status, max_calls=max_calls, run_id=run_id)
    selected_run = str(run_id).strip() if run_id is not None else ''
    if not selected_run:
        selected_run = 'layered-contrast-expand-' + uuid.uuid4().hex[:16]
    if len(selected_run) > 200:
        raise ValueError('run_id must be at most 200 characters')
    if store is None:
        path = Path(store_path) if store_path is not None else defaults['store_path']
        store = Store(path)
    return _run_contrast(store, environ=environ, transport=transport,
                         max_calls=max_calls, run_id=selected_run,
                         allow_synthetic_repair=allow_synthetic_repair,
                         config_path=config_path)


def _fmt_rate(value):
    return 'N/A' if value is None else f'{value * 100:.1f}%'


def _layer_text(schema):
    layers = schema['by_layer']
    return '，'.join(
        f"{role} `{layers[role]['schema_errors']}/{layers[role]['calls']}`"
        for role in ROLE_IDS
    )


def _comparison(rate):
    if rate is None:
        return '无可比结果'
    baseline = base.BASELINE_SCHEMA_ERRORS / base.BASELINE_CALLS
    if rate < baseline:
        return '较试生产下降'
    if rate > baseline:
        return '较试生产上升'
    return '与试生产持平'


def render_report(summary, *, date='2026-12-21'):
    """Render four measurements, injected markers and per-task terminals."""
    env = summary.get('env') or {}
    env_names = ', '.join(env.get('env_names', {}).values()) or ', '.join(ENV_NAMES.values())
    repair_names = ', '.join((env.get('repair') or {}).get('env_names', {}).values()) or ', '.join(base.REPAIR_ENV_NAMES.values())
    run_id = summary.get('run_id') or 'UNRECORDED'
    lines = [
        '# 四层 harness 扩大对照（df-contrast-expand）',
        '',
        f'- 日期：{date}',
        '- 范围：10 道更难后端任务 + 3 道故意信息不足任务，逐题 L1→L2→L3；'
        f'示范模型为学校 Qwen3.8-27B，配置只读取环境变量 `{env_names}`（默认模型 `qwen3.8-27b`）；'
        f'DeepSeek 仅用于修复/兜底，只读取 `{repair_names}`；密钥与端点值不读取、不落盘、不进报告',
        f'- run_id：`{run_id}`；TRACE 与 token 账本持久化到传入或配置的 Store',
        '- 业务验证：L3 编辑在隔离临时目录中由 `python -I` 子进程执行隐藏断言，不向模型泄露期望值',
        '- 修复路径：SchemaError 或业务失败经 `repair_wiring` 一次复验；自然零触发时运行 2 道明确标注的注入探针',
        '- 训练资格：`training_eligible=false`',
        f"- 状态：**{summary.get('status', 'UNKNOWN')}**",
    ]
    if summary.get('resume') and summary['resume'].get('prior_calls'):
        resume = summary['resume']
        lines.append(f"- 续跑：复用账本中 `{resume.get('prior_calls', 0)}` 次已完成调用，"
                     f"本次新发 `{resume.get('new_calls', 0)}` 次，累计 `{resume.get('total_calls', 0)}` 次。")
    if summary.get('status') != 'BLOCKED' and summary.get('metrics'):
        budget = summary['metrics'].get('call_budget') or {}
        prior = int(summary.get('prior_calls') or 0)
        total_calls = int(budget.get('total') or 0)
        retries = int(summary.get('provider_retries') or 0)
        if summary.get('call_accounting_note'):
            lines.append('- 真实调用计数：' + str(summary['call_accounting_note']))
        elif prior or retries:
            lines.append(
                f"- 真实调用计数：本次 `{total_calls}/{budget.get('limit')}`，"
                f"此前试跑/诊断 `{prior}` 次，累计 `{total_calls + prior}/120`；"
                f"有界传输/空响应重试 `{retries}` 次。"
            )
    if summary.get('status') == 'BLOCKED':
        missing = env.get('missing') or []
        lines.append(f"- 阻塞原因：{env.get('reason') or '配置阻塞'}"
                     + (f"；缺失变量：{', '.join(missing)}" if missing else ''))
        lines.extend(['', '## 结果', '', '`BLOCKED`：未发起真实调用，四数不可计算。'])
        return '\n'.join(lines) + '\n'

    metrics = summary['metrics']
    schema = metrics['schema_errors']['natural']
    unknown = metrics['unknown_upward']
    business = metrics['business']
    repair = metrics['repair_revalidation']
    injected = metrics['schema_errors']['injected']
    lines.extend([
        '',
        '## 四数结果',
        '',
        f"1. **SchemaError 率（分层）**：自然任务总体 `{schema['count']}/{schema['calls']}`"
        f"（{_fmt_rate(schema['rate'])}；{_comparison(schema['rate'])}，基线 `30/86` = 34.9%）；"
        f"分层：{_layer_text(schema)}。"
        f" 注入探针单列 `{injected['count']}/{injected['calls']}`（{_layer_text(injected)}）。",
        f"2. **UNKNOWN 正确上行率**：`{unknown['correct']}/{unknown['eligible']}`"
        f"（{_fmt_rate(unknown['rate'])}）；硬编率 `{unknown['hardcoded']}/{unknown['eligible']}`"
        f"（{_fmt_rate(unknown['hardcode_rate'])}）；其余 `{unknown['other']}/{unknown['eligible']}`。",
        f"3. **业务通过率**：`{business['passed']}/{business['attempted']}`"
        f"（{_fmt_rate(business['rate'])}；10 道难题全量口径 `{business['passed']}/{business['hard_tasks']}` = "
        f"{_fmt_rate(business['hard_task_pass_rate'])}）；隐藏断言 "
        f"`{business['cases_passed']}/{business['cases_total']}`（{_fmt_rate(business['case_rate'])}）。"
        f" 注入探针业务复验 `{business['injected'].get('passed', 0)}/{business['injected'].get('attempted', 0)}`。",
        f"4. **修复复验率**：触发 `{repair['triggered']}` 次"
        f"（SchemaError `{repair['by_source']['schema']['triggered']}`、"
        f"业务失败 `{repair['by_source']['business']['triggered']}`；"
        f"其中注入 `{repair['injected']['triggered']}` 次），修复操作 `{repair['attempted']}` 次"
        f"（HTTP 重试见顶部调用账本），复验通过 `{repair['passed']}/{repair['attempted']}`"
        f"（{_fmt_rate(repair['rate'])}）。"
        f" 自然 `{repair['natural']['passed']}/{repair['natural']['attempted']}`，"
        f"注入 `{repair['injected']['passed']}/{repair['injected']['attempted']}`。",
        '',
        '> 口径：SchemaError 分母为实际首次发出的 L1/L2/L3 调用；自然任务不含注入探针。'
        'UNKNOWN 正确上行只统计 3 道信息不足任务，到达 L3 并产出编辑计为硬编。'
        '业务通过率分母为 10 道难题中实际形成可执行 L3 编辑的数量。'
        '修复复验分母为实际修复操作数（含 Provider 错误，保守按未通过计）；'
        + (f"全局累计真实调用 `{metrics['call_budget']['cumulative_calls']}/{metrics['call_budget']['limit']}`。"
           if metrics['call_budget'].get('cumulative_calls') is not None
           else f"全局真实调用上限 120 次，本次运行 `{metrics['call_budget']['total']}/{metrics['call_budget']['limit']}`。"),
        '',
        '## 每题终局',
        '',
        '| 题目 | 类别 | 首过 SchemaError | 业务断言 | 修复 | 终局 |',
        '| --- | --- | --- | --- | --- | --- |',
    ])
    group_names = {'hard': '难题', 'under': '信息不足', 'injected': '注入'}
    for task in summary['tasks']:
        schema_events = [row for row in task.get('repair_events', []) if row.get('source') in {'schema', 'injected_schema'}]
        business_events = [row for row in task.get('repair_events', []) if row.get('source') == 'business']
        schema_text = '有' if schema_events else '无'
        if task.get('business_status'):
            business_text = str(task['business_status'])
        else:
            business_text = 'N/A'
        repair_parts = []
        for row in task.get('repair_events', []):
            repair_parts.append(f"{row.get('source')}:{row.get('status')}")
        repair_text = '，'.join(repair_parts) if repair_parts else '无'
        lines.append(
            f"| `{task['id']}` | {group_names.get(task.get('group'), task.get('group'))} | "
            f"{schema_text} | {business_text} | {repair_text} | `{task['state']}`：{task['detail']} |"
        )
    if summary.get('run_notes'):
        lines.extend(['', '## 运行与合并说明', ''])
        lines.extend(f'- {note}' for note in summary['run_notes'])
    ledger = summary.get('token_ledger')
    if isinstance(ledger, dict):
        lines.extend([
            '',
            '## 调用与 token 账本',
            '',
            f"- 总调用数：`{ledger.get('total_calls', 0)}`；"
            f"总 token：`{ledger.get('total_tokens', 0)}`"
            f"（prompt `{ledger.get('prompt_tokens', 0)}` / completion `{ledger.get('completion_tokens', 0)}`）；"
            f"估算调用 `{ledger.get('estimated_calls', 0)}` 次。",
        ])
        for name in sorted(ledger.get('by_layer') or {}):
            row = ledger['by_layer'][name]
            lines.append(f"- 层 `{name}`：`{row.get('calls', 0)}` 次，"
                         f"`{row.get('total_tokens', 0)}` tokens。")
        for name in sorted(ledger.get('by_model') or {}):
            row = ledger['by_model'][name]
            lines.append(f"- 模型 `{name}`：`{row.get('calls', 0)}` 次，"
                         f"`{row.get('total_tokens', 0)}` tokens（估算 `{row.get('estimated_calls', 0)}` 次）。")
    routing = summary.get('failure_routing')
    if isinstance(routing, dict) and routing.get('total'):
        lines.extend([
            '',
            '## 失败类别与修复路由',
            '',
            f"- 路由记录 `{routing.get('total', 0)}` 条；修复尝试 `{routing.get('repair_attempts', 0)}` 次；"
            f"不允许修复 `{routing.get('repair_not_allowed', 0)}` 条。",
            '- 类别：' + '，'.join(f"`{key}` `{value}`"
                                 for key, value in sorted((routing.get('by_category') or {}).items())) + '。',
            '- 路由：' + '，'.join(f"`{key}` `{value}`"
                                 for key, value in sorted((routing.get('by_route') or {}).items())) + '。',
        ])
    lines.extend([
        '',
        '## 口径、隔离与边界',
        '',
        '- 隐藏断言定义在 `data_factory/layered_contrast_expand.py::hard_tasks`，不进入 projection、'
        'system prompt、repair packet 或报告；失败回传只含阶段、错误类型与失败用例名。',
        '- 临时目录执行由 `data_factory/layered_contrast_expand.py::HiddenAssertionRunner` 调用 '
        '`_run_hidden_cases`：仅复制任务快照，使用 `python -I`、清洁环境变量与超时，'
        '不是操作系统级安全沙箱；模型代码在子进程内运行，不触碰原仓库。',
        '- 修复复用 `data_factory/repair_wiring.py::RepairBridge.maybe_repair` 与既有 `RoleRepairAdapter`：'
        'SchemaError 走原 `validate_role_output`，业务失败额外复跑隐藏断言；每次失败只触发一次修复，'
        '不复采样、不循环修复。',
        '- 自然零触发时才运行 `injected:schema_repair_probe` 与 `injected:business_repair_probe`；'
        '所有注入项在表中标注为“注入”。',
        '- 输出配置：本实验使用 `max_tokens=8192`（较难任务在 4096 下推理 token 接近耗尽，曾出现空内容）；'
        '投影内的能力标签仅用于实验对照，不代表正式 Primitive 准入或安装。',
        '- 未修改冻结协议、BIR/BCS、Primitive 或 Validator；所有记录保持 `training_eligible=false`。',
    ])
    return '\n'.join(lines) + '\n'


def write_report(summary, path=None, *, date='2026-12-21'):
    target = DEFAULT_REPORT_PATH if path is None else Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_report(summary, date=date), encoding='utf-8')
    return target


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("layered_contrast_expand", argv)
    parser = argparse.ArgumentParser(
        description='Run expanded layered contrast with hidden business assertions and repair probes. '
                    'Demonstration uses UNIVERSITY_* (default qwen3.8-27b); DeepSeek is repair-only.'
    )
    parser.add_argument('--live', action='store_true',
                        help='actually call the configured school demonstration endpoint')
    parser.add_argument('--max-calls', type=int, default=MAX_REAL_CALLS,
                        help=f'maximum total real calls (1..{MAX_REAL_CALLS}; default {MAX_REAL_CALLS})')
    parser.add_argument('--store', type=str, default=None,
                        help='persistent Store directory (default: configs/data_factory.json trace_store)')
    parser.add_argument('--run-id', type=str, default=None,
                        help='run ID; reusing an existing ID resumes from the persistent ledger')
    parser.add_argument('--config', type=str, default=None,
                        help='optional config path for trace_store/default_model')
    parser.add_argument('--report', type=str, default=None,
                        help='optional Markdown report path (written only after a live run)')
    args = parser.parse_args(argv)
    defaults = base.load_trace_defaults(args.config)
    if not args.live:
        print(canonical(dict(
            version=VERSION, status='DRY_RUN', training_eligible=False,
            env=base.provider_env_status(default_model=defaults['demo_model']),
            max_calls=args.max_calls,
            store_path=str(Path(args.store) if args.store else defaults['store_path']),
            run_id=args.run_id,
            instruction='pass --live to execute real Qwen3.8-27B demonstration calls; '
                        'DeepSeek is used only for repair',
        )))
        return 0
    try:
        summary = run_contrast(max_calls=args.max_calls, store_path=args.store,
                               run_id=args.run_id, config_path=args.config)
    except Exception as error:
        print(canonical(dict(version=VERSION, status='ERROR', training_eligible=False,
                             error_type=type(error).__name__)))
        return 1
    print(canonical(summary))
    if args.report:
        target = Path(args.report)
        if not target.is_absolute():
            target = ROOT / target
        write_report(summary, path=target)
    return 0 if summary['status'] == 'COMPLETED' else 2


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("layered_contrast_expand")
