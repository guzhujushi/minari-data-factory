"""L2 semantic ablation A/B/C on six fresh backend tasks.

The experiment isolates the contribution of L2 on the same six tasks, the
same hidden business assertions and the same isolated execution environment:

* A: direct generation (one L3-schema call);
* B: L1 -> L3 (L2 skipped);
* C: L1 -> L2 -> L3 (full layered pipeline).

First-pass calls use the school ``UNIVERSITY_*`` provider (default model
``qwen3.8-27b``).  DeepSeek (``DEEPSEEK_*``) is used only for at most one
failure repair per task per arm.  Every record remains
``training_eligible=False``.  Credential and endpoint values are never written
to summaries, reports or Stores; only environment variable names are shown.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

import httpx

from . import layered_contrast as base
from . import layered_contrast_expand as expand
from . import gap_compensation as gaps
from . import layered_harness as layered
from .adapters.execution_v012 import PureExecution
from .common.feedback import failure
from .common.schema import ROOT, SchemaError, canonical, digest
from .common.storage import Store
from .repair_wiring import RepairBridge
from .retrieval_v012 import (
    DEFAULT_PROJECTION_MAX_CHARS,
    DEFAULT_PROJECTION_TOP_K,
    PrimitiveCandidateProjector,
)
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
    utc_now,
)

VERSION = 'l2-ablation-0.1'
ARMS = ('A', 'B', 'C')
ARM_LABELS = {
    'A': '直接生成（L3 schema）',
    'B': 'L1→L3（跳过 L2）',
    'C': 'L1→L2→L3（完整分层）',
}
ARM_SEQUENCES = {'A': ('L3',), 'B': ('L1', 'L3'), 'C': ('L1', 'L2', 'L3')}
ARM_RUN_IDS = {
    'A': 'df-l2-ablation-20261221-A',
    'B': 'df-l2-ablation-20261221-B',
    'C': 'df-l2-ablation-20261221-C',
}
ROLE_IDS = ('L1', 'L2', 'L3')
DEFAULT_REPORT_PATH = ROOT / 'reports' / 'data_factory' / 'L2_ABLATION_20261221.md'
DEFAULT_STORE_ROOT = Path('/tmp/minari-df-l2-ablation-20261221')
DEFAULT_CONFIG_PATH = ROOT / 'configs' / 'data_factory.json'
DEFAULT_MAX_OUTPUT_TOKENS = 8192
DEFAULT_TIMEOUT_SECONDS = 360
DEFAULT_TEMPERATURE = 0
DEFAULT_TOTAL_CALL_LIMIT = 60
DEFAULT_MIN_INTERVAL_SECONDS = 6.8
DEFAULT_MAX_TRANSPORT_RETRIES = 2
DEFAULT_TRANSPORT_BACKOFF_SECONDS = 2.0
DEFAULT_RATE_LIMIT_BACKOFF_SECONDS = 15.0
DEFAULT_RETRY_BACKOFF_CAP_SECONDS = 60.0
RETRY_RECORD_KIND = 'l2-ablation-retry-attempt'
DEFAULT_RETRIEVAL_TOP_N = DEFAULT_PROJECTION_TOP_K
DEFAULT_RETRIEVAL_MAX_CHARS = DEFAULT_PROJECTION_MAX_CHARS


_RETRIEVAL_EXECUTOR = None


def _retrieval_executor():
    """Read-only catalog/provider snapshot used for L2 retrieval projection."""
    global _RETRIEVAL_EXECUTOR
    if _RETRIEVAL_EXECUTOR is None:
        # No operator contract is granted here: every bind check is UNKNOWN,
        # so retrieval can only produce formal/reference observations, never
        # executable bindings.
        _RETRIEVAL_EXECUTOR = PureExecution(None, {}, {})
    return _RETRIEVAL_EXECUTOR


class AblationBlocked(RuntimeError):
    """Configuration block; carries environment names/reasons only."""

    def __init__(self, reasons, *, stage='configuration'):
        self.reasons = list(reasons)
        self.stage = stage
        super().__init__('; '.join(self.reasons) or 'blocked')


class BusinessVerificationError(ValueError):
    """Schema-valid L3 edit failed hidden business assertions."""

    repair_category = 'MODEL_ERROR'

    def __init__(self, reason, *, passed_count=0, failed_count=0, total_count=0):
        self.details = dict(passed_count=passed_count, failed_count=failed_count,
                            total_count=total_count)
        super().__init__(reason)


def _task_source(function, signature, return_type):
    return f'def {function}({signature}) -> {return_type}:\n    raise NotImplementedError\n'


def _symbols(function, *names):
    return [f'fn:{function}/sym:{name}' for name in names]


def _case(name, args, *, expected_return=None, has_return=False, raises=None,
          expected_args=None):
    row = dict(name=name, args=copy.deepcopy(args))
    if has_return:
        row['expected_return'] = copy.deepcopy(expected_return)
    if raises is not None:
        row['raises'] = raises
    if expected_args is not None:
        row['expected_args'] = {str(index): copy.deepcopy(value)
                                for index, value in expected_args.items()}
    return row


def _task_record(*, task_id, function, path, signature, return_type, description,
                 constraints, hidden_cases):
    source = _task_source(function, signature, return_type)
    snapshot = layered.L3PatchSnapshot({path: source})
    parameters = layered.signature_parameters(signature)
    return dict(
        id=task_id,
        function=function,
        path=path,
        source=source,
        task=description,
        constraints=list(constraints),
        primitives=[],
        symbols=_symbols(function, *parameters),
        output_type={'builtin': return_type} if return_type != 'list' else {'list': {'builtin': 'int'}},
        region=dict(start_line=1, end_line=len(source.splitlines())),
        base_hash=snapshot.base_hash,
        hidden_cases=list(hidden_cases),
        training_eligible=False,
    )


def ablation_tasks():
    """Return six fresh, fully specified backend tasks with hidden assertions."""
    return (
        _task_record(
            task_id='ablation:uvarint_cursor',
            function='decode_uvarint_cursor',
            path='src/backend/wire_uvarint.py',
            signature='data: list, offset: int',
            return_type='list',
            description=(
                '实现后端协议辅助函数 decode_uvarint_cursor(data: list, offset: int) -> list[int]。'
                'data 必须是精确 list，且每个元素必须是 0..255 范围内的精确 int（不能是 bool）；'
                'offset 必须是精确整数且不能是 bool，并满足 0 <= offset < len(data)，否则抛出 ValueError。'
                '从 offset 开始按无符号 LEB128 解码一个整数：每字节低 7 位为数据、最高位为续读位，低位组在前；'
                '最多读取 5 字节，解码值必须在 0..4294967295 之内。'
                '遇到输入截断、超过 5 字节、数值超出 4294967295，或多字节编码的最后一个字节为 0（非规范编码）时，'
                '必须抛出 ValueError。成功时返回 [value, next_offset]，其中 next_offset = offset + 实际消耗字节数；'
                '终止字节之后的多余数据忽略。函数不得修改任何输入。'
            ),
            constraints=[
                'data 是精确 list[int]，元素范围 0..255 且不能是 bool；offset 是精确 int',
                '只读无副作用，不修改输入',
                '无符号 LEB128，最多 5 字节，值域 0..4294967295',
                '拒绝截断、溢出和非规范编码，统一抛 ValueError',
                '返回 [value, next_offset] 精确整数列表',
            ],
            hidden_cases=[
                _case('zero', [[0], 0], expected_return=[0, 1], has_return=True),
                _case('one_byte_max', [[0x7f], 0], expected_return=[127, 1], has_return=True),
                _case('two_bytes_128', [[0x80, 0x01], 0], expected_return=[128, 2], has_return=True),
                _case('ignores_trailing_bytes', [[0xac, 0x02, 0xff, 0x55], 0],
                      expected_return=[300, 2], has_return=True),
                _case('max_uint32', [[0xff, 0xff, 0xff, 0xff, 0x0f], 0],
                      expected_return=[4294967295, 5], has_return=True),
                _case('nonzero_offset', [[0xaa, 0xac, 0x02], 1],
                      expected_return=[300, 3], has_return=True,
                      expected_args={0: [0xaa, 0xac, 0x02]}),
                _case('reject_truncated', [[0x80], 0], raises='ValueError'),
                _case('reject_noncanonical', [[0x80, 0x00], 0], raises='ValueError'),
                _case('reject_overflow', [[0xff, 0xff, 0xff, 0xff, 0x1f], 0], raises='ValueError'),
                _case('reject_offset_out_of_range', [[0x00], 1], raises='ValueError'),
                _case('reject_bool_offset', [[0x00], True], raises='ValueError'),
                _case('reject_nonlist', ['00', 0], raises='ValueError'),
                _case('reject_bool_item', [[True], 0], raises='ValueError'),
                _case('reject_out_of_byte_range', [[256], 0], raises='ValueError'),
            ],
        ),
        _task_record(
            task_id='ablation:canonical_csv_row',
            function='build_canonical_csv_row',
            path='src/backend/export_csv.py',
            signature='fields: list, quote_all: bool',
            return_type='str',
            description=(
                '实现后端导出辅助函数 build_canonical_csv_row(fields: list, quote_all: bool) -> str。'
                'fields 必须是精确 list，且每个元素必须是精确 str；quote_all 必须是精确 bool；'
                '否则抛出 ValueError。任何字段包含回车 \\r、换行 \\n 或 NUL \\x00 时抛出 ValueError。'
                '逐字段判断是否加引号：当 quote_all 为 True，或字段为空字符串，或以 ASCII 空格开头/结尾，'
                '或包含英文逗号或双引号时，必须给该字段加双引号；否则不加引号。'
                '加引号时字段内的每个双引号替换成两个双引号。各字段用英文逗号连接，不在末尾添加换行。'
                '空列表返回空字符串。函数不得修改 fields。'
            ),
            constraints=[
                'fields 是精确 list[str]，quote_all 是精确 bool',
                '禁止 CR、LF、NUL，统一抛 ValueError',
                '空字段、首尾 ASCII 空格、含逗号或双引号时加引号',
                'quote_all=True 时所有字段加引号；引号双写',
                '无结尾换行，不修改输入',
            ],
            hidden_cases=[
                _case('empty_list', [[], False], expected_return='', has_return=True),
                _case('plain', [['a', 'b'], False], expected_return='a,b', has_return=True),
                _case('quotes_and_spaces', [['a,b', 'say "hi"', ' padded ', ''], False],
                      expected_return='"a,b","say ""hi"""," padded ",""', has_return=True),
                _case('quote_all', [['a', 'b'], True], expected_return='"a","b"', has_return=True),
                _case('empty_field_always_quoted', [[''], False], expected_return='""', has_return=True),
                _case('quote_all_empty', [['', 'x'], True], expected_return='"","x"', has_return=True),
                _case('reject_newline', [['x\ny'], False], raises='ValueError'),
                _case('reject_cr', [['x\ry'], False], raises='ValueError'),
                _case('reject_nul', [['x\x00y'], False], raises='ValueError'),
                _case('reject_nonstr_item', [['a', 1], False], raises='ValueError'),
                _case('reject_nonlist', ['ab', False], raises='ValueError'),
                _case('reject_nonbool_flag', [['a'], 1], raises='ValueError'),
            ],
        ),
        _task_record(
            task_id='ablation:fnv1a_shard',
            function='fnv1a_shard',
            path='src/backend/shard_router.py',
            signature='key: str, shard_count: int',
            return_type='int',
            description=(
                '实现后端分片辅助函数 fnv1a_shard(key: str, shard_count: int) -> int。'
                'key 必须是精确的非空 str，shard_count 必须是精确整数（不能是 bool）且满足 1 <= shard_count <= 65536，'
                '否则抛出 ValueError。key 无法按 UTF-8 编码时也抛出 ValueError。'
                '对 key 的 UTF-8 字节计算 32 位 FNV-1a 哈希：初始值 2166136261，逐字节执行 hash ^= byte 后 '
                'hash = (hash * 16777619) & 0xffffffff；返回 hash % shard_count 的精确整数。'
                '结果必须确定，不依赖 Python 内置 hash() 或进程随机种子。'
            ),
            constraints=[
                'key 为非空精确 str，shard_count 为 1..65536 的精确 int',
                '按 UTF-8 字节计算 32 位 FNV-1a',
                '不使用 Python 内置 hash()，结果跨进程确定',
                '返回 hash % shard_count 的精确 int',
            ],
            hidden_cases=[
                _case('alpha_16', ['alpha', 16], expected_return=11, has_return=True),
                _case('one_shard', ['alpha', 1], expected_return=0, has_return=True),
                _case('unicode_shard', ['用户:42', 97], expected_return=15, has_return=True),
                _case('release_shard', ['release-2026.12', 12], expected_return=0, has_return=True),
                _case('single_char', ['A', 65536], expected_return=63180, has_return=True),
                _case('greek_key', ['βeta', 31], expected_return=25, has_return=True),
                _case('reject_empty_key', ['', 8], raises='ValueError'),
                _case('reject_zero_shards', ['alpha', 0], raises='ValueError'),
                _case('reject_too_many_shards', ['alpha', 65537], raises='ValueError'),
                _case('reject_bool_shards', ['alpha', True], raises='ValueError'),
                _case('reject_nonstr_key', [123, 8], raises='ValueError'),
            ],
        ),
        _task_record(
            task_id='ablation:acl_decision',
            function='acl_decision',
            path='src/backend/acl_eval.py',
            signature='principal: str, action: str, resource: str, rules: list',
            return_type='bool',
            description=(
                '实现后端访问控制函数 acl_decision(principal: str, action: str, resource: str, rules: list) -> bool。'
                'principal、action、resource 必须是精确的非空 str；rules 必须是精确 list；否则抛出 ValueError。'
                'rules 的每一项必须是精确 dict，只允许键 principal、action、resource、effect 以及可选的 enabled；'
                '前四个键必填，均为精确非空 str，且 principal/action/resource 只能是字面量或单个星号 "*"；'
                'effect 必须是 "allow" 或 "deny"；enabled 若出现必须是精确 bool，缺省为 True；任何非法规则抛出 ValueError。'
                '一条规则启用且三个模式字段都匹配请求（模式等于请求值或为 "*"）时命中。'
                '所有命中规则中只要有一条 effect 为 "deny"，返回 False；否则若至少有一条命中规则 effect 为 "allow"，返回 True；'
                '没有任何命中则返回 False。不得修改输入。'
            ),
            constraints=[
                '主客体和动作参数为非空精确 str，rules 为精确 list',
                '每条规则字段与类型严格校验，非法输入抛 ValueError',
                '支持 "*" 单星通配，不支持其他模式语法',
                '显式 deny 优先于 allow；无匹配默认拒绝',
                '只读无副作用',
            ],
            hidden_cases=[
                _case('empty_rules', ['u', 'read', 'doc', []], expected_return=False, has_return=True),
                _case('exact_allow', ['u', 'read', 'doc', [
                    {'principal': 'u', 'action': 'read', 'resource': 'doc', 'effect': 'allow'}]],
                      expected_return=True, has_return=True),
                _case('wildcard_match', ['u', 'write', 'doc:1', [
                    {'principal': '*', 'action': 'write', 'resource': 'doc:1', 'effect': 'allow'}]],
                      expected_return=True, has_return=True),
                _case('deny_wins_after_allow', ['u', 'delete', 'doc', [
                    {'principal': 'u', 'action': '*', 'resource': '*', 'effect': 'allow'},
                    {'principal': '*', 'action': 'delete', 'resource': 'doc', 'effect': 'deny'}]],
                      expected_return=False, has_return=True),
                _case('deny_wins_before_allow', ['u', 'delete', 'doc', [
                    {'principal': 'u', 'action': 'delete', 'resource': 'doc', 'effect': 'deny'},
                    {'principal': '*', 'action': '*', 'resource': '*', 'effect': 'allow'}]],
                      expected_return=False, has_return=True),
                _case('unmatched_deny_ignored', ['u', 'read', 'doc', [
                    {'principal': 'v', 'action': 'read', 'resource': 'doc', 'effect': 'deny'},
                    {'principal': 'u', 'action': 'read', 'resource': 'doc', 'effect': 'allow'}]],
                      expected_return=True, has_return=True),
                _case('disabled_deny_ignored', ['u', 'read', 'doc', [
                    {'principal': 'u', 'action': 'read', 'resource': 'doc', 'effect': 'deny',
                     'enabled': False},
                    {'principal': '*', 'action': '*', 'resource': '*', 'effect': 'allow'}]],
                      expected_return=True, has_return=True),
                _case('no_match_default_deny', ['u', 'read', 'doc', [
                    {'principal': 'v', 'action': 'read', 'resource': 'doc', 'effect': 'allow'}]],
                      expected_return=False, has_return=True),
                _case('reject_bad_effect', ['u', 'read', 'doc', [
                    {'principal': 'u', 'action': 'read', 'resource': 'doc', 'effect': 'permit'}]],
                      raises='ValueError'),
                _case('reject_missing_resource', ['u', 'read', 'doc', [
                    {'principal': 'u', 'action': 'read', 'effect': 'allow'}]], raises='ValueError'),
                _case('reject_empty_principal', ['', 'read', 'doc', []], raises='ValueError'),
                _case('reject_nonbool_enabled', ['u', 'read', 'doc', [
                    {'principal': 'u', 'action': 'read', 'resource': 'doc', 'effect': 'allow',
                     'enabled': 1}]], raises='ValueError'),
            ],
        ),
        _task_record(
            task_id='ablation:semver_bump',
            function='bump_semver_core',
            path='src/backend/semver_bump.py',
            signature='version: str, part: str',
            return_type='str',
            description=(
                '实现后端版本辅助函数 bump_semver_core(version: str, part: str) -> str。'
                'version 必须是精确 str，形式必须严格为 major.minor.patch 三段，每段是 ASCII 数字且非空，'
                '不得有前导零（单字符 "0" 除外），每段数值必须在 0..2147483647 之内；否则抛出 ValueError。'
                'part 必须是精确 str 且为 "major"、"minor"、"patch" 之一，否则抛出 ValueError。'
                '升级 major 时将 major 加一且 minor、patch 置 0；升级 minor 时将 minor 加一且 patch 置 0；'
                '升级 patch 时只将 patch 加一。若被升级的段加一后超过 2147483647，必须抛出 ValueError。'
                '返回不带前导零的字符串版本号。'
            ),
            constraints=[
                'version 严格三段 ASCII 数字，无前导零，范围 0..2147483647',
                'part 只能是 major/minor/patch',
                '升级段加一并重置低位段',
                '升级溢出抛 ValueError',
                '返回字符串版本号',
            ],
            hidden_cases=[
                _case('patch', ['1.2.3', 'patch'], expected_return='1.2.4', has_return=True),
                _case('patch_carry', ['1.9.9', 'patch'], expected_return='1.9.10', has_return=True),
                _case('minor', ['1.9.9', 'minor'], expected_return='1.10.0', has_return=True),
                _case('major', ['1.9.9', 'major'], expected_return='2.0.0', has_return=True),
                _case('zero', ['0.0.0', 'patch'], expected_return='0.0.1', has_return=True),
                _case('max_valid_no_overflow', ['2147483646.0.0', 'major'],
                      expected_return='2147483647.0.0', has_return=True),
                _case('reject_major_overflow', ['2147483647.0.0', 'major'], raises='ValueError'),
                _case('reject_patch_overflow', ['1.2.2147483647', 'patch'], raises='ValueError'),
                _case('reject_leading_zero', ['01.2.3', 'patch'], raises='ValueError'),
                _case('reject_two_segments', ['1.2', 'patch'], raises='ValueError'),
                _case('reject_prerelease', ['1.2.3-beta', 'patch'], raises='ValueError'),
                _case('reject_space', ['1. 2.3', 'patch'], raises='ValueError'),
                _case('reject_unknown_part', ['1.2.3', 'build'], raises='ValueError'),
                _case('reject_nonstr', [123, 'patch'], raises='ValueError'),
            ],
        ),
        _task_record(
            task_id='ablation:window_max',
            function='sliding_window_max',
            path='src/backend/window_metrics.py',
            signature='values: list, window: int',
            return_type='list',
            description=(
                '实现后端指标辅助函数 sliding_window_max(values: list, window: int) -> list[int]。'
                'values 必须是精确 list，且每个元素都是精确 int（不能是 bool）；window 必须是精确 int（不能是 bool）'
                '且满足 window >= 1；否则抛出 ValueError。'
                '对 values 的每个长度为 window 的连续窗口，按从左到右的顺序返回窗口内最大值的列表；'
                '每个结果都是精确 int，结果必须是新列表且不得修改 values。'
                '若 window 大于 len(values) 或 values 为空，返回空列表。'
            ),
            constraints=[
                'values 为精确 list[int]，元素不能是 bool',
                'window 为 >=1 的精确 int，不能是 bool',
                '返回每个连续窗口最大值的新列表',
                'window 大于长度或空输入返回 []',
                '不修改 values',
            ],
            hidden_cases=[
                _case('basic', [[1, 3, 2, 5, 4], 3], expected_return=[3, 5, 5],
                      has_return=True, expected_args={0: [1, 3, 2, 5, 4]}),
                _case('window_one', [[4, 2, 7], 1], expected_return=[4, 2, 7], has_return=True),
                _case('window_all', [[5, -1, -3], 3], expected_return=[5], has_return=True),
                _case('negatives', [[-5, -2, -8], 2], expected_return=[-2, -2], has_return=True),
                _case('window_too_large', [[1, 2], 3], expected_return=[], has_return=True),
                _case('empty_values', [[], 2], expected_return=[], has_return=True),
                _case('reject_bool_item', [[True, 1], 1], raises='ValueError'),
                _case('reject_nonlist', [5, 1], raises='ValueError'),
                _case('reject_zero_window', [[1], 0], raises='ValueError'),
                _case('reject_bool_window', [[1], True], raises='ValueError'),
            ],
        ),
    )


_TASK_CACHE = None


def tasks():
    """Public cached accessor for the six ablation tasks."""
    global _TASK_CACHE
    if _TASK_CACHE is None:
        _TASK_CACHE = ablation_tasks()
    return copy.deepcopy(_TASK_CACHE)


class RateLimiter:
    """Minimum-interval start limiter for the school channel (~10 calls/min)."""

    def __init__(self, min_interval_seconds, *, clock=time.monotonic, sleep=time.sleep):
        if isinstance(min_interval_seconds, bool) or not isinstance(min_interval_seconds, (int, float)) or min_interval_seconds < 0:
            raise ValueError('min_interval_seconds must be nonnegative')
        self.min_interval_seconds = float(min_interval_seconds)
        self.clock = clock
        self.sleep = sleep
        self.next_allowed = 0.0
        self.sleeps = []

    def wait(self):
        now = self.clock()
        delay = max(0.0, self.next_allowed - now)
        if delay > 0:
            self.sleep(delay)
            self.sleeps.append(delay)
            now = self.clock()
        self.next_allowed = now + self.min_interval_seconds
        return delay


class GlobalAttemptBudget:
    """Global hard cap across all arms, counting every HTTP attempt."""

    def __init__(self, limit=DEFAULT_TOTAL_CALL_LIMIT):
        if type(limit) is not int or limit < 1:
            raise ValueError('global call limit must be a positive integer')
        self.limit = limit
        self.total = 0
        self.by_arm = {arm: 0 for arm in ARMS}

    def restore(self, counts_by_arm):
        self.total = 0
        self.by_arm = {arm: 0 for arm in ARMS}
        for arm in ARMS:
            value = counts_by_arm.get(arm, 0)
            if type(value) is int and value >= 0:
                self.by_arm[arm] = value
                self.total += value

    def consume(self, arm):
        if self.total >= self.limit:
            raise base.CallCapReached()
        self.total += 1
        self.by_arm[arm] = self.by_arm.get(arm, 0) + 1

    def remaining(self):
        return max(0, self.limit - self.total)

    def snapshot(self):
        return dict(limit=self.limit, total=self.total, remaining=self.remaining(),
                    by_arm=dict(self.by_arm))


class AblationBudget:
    """Per-arm call budget with optional sharing and separate retry accounting."""

    def __init__(self, limit, *, arm, shared=None, repair_limit=6):
        if type(limit) is not int or limit < 1:
            raise ValueError('per-arm call limit must be a positive integer')
        if type(repair_limit) is not int or repair_limit < 0:
            raise ValueError('repair_limit must be a nonnegative integer')
        self.limit = limit
        self.arm = arm
        self.shared = shared
        self.repair_limit = repair_limit
        self.total = 0
        self.initial_by_role = {role: 0 for role in ROLE_IDS}
        self.repair_calls = 0
        self.transport_retries = 0

    def restore(self, counts, *, transport_retries=0):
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
        retries = transport_retries if type(transport_retries) is int and transport_retries >= 0 else 0
        self.transport_retries = retries
        self.total = sum(self.initial_by_role.values()) + self.repair_calls + retries

    def consume(self, *, kind, role_id=None):
        if self.remaining() <= 0:
            raise base.CallCapReached()
        if kind == 'initial':
            if role_id not in ROLE_IDS:
                raise ValueError('initial call requires a valid layer ID')
            self.initial_by_role[role_id] += 1
        elif kind == 'repair':
            if self.repair_calls >= self.repair_limit:
                raise base.CallCapReached()
            self.repair_calls += 1
        elif kind == 'transport_retry':
            self.transport_retries += 1
        else:
            raise ValueError('unknown call kind: ' + str(kind))
        self.total += 1
        if self.shared is not None:
            self.shared.consume(self.arm)

    def remaining(self):
        remaining = self.limit - self.total
        if self.shared is not None:
            remaining = min(remaining, self.shared.remaining())
        return max(0, remaining)

    def snapshot(self):
        return dict(
            arm=self.arm, limit=self.limit, total=self.total,
            initial_calls=sum(self.initial_by_role.values()),
            initial_by_role=dict(self.initial_by_role),
            repair_calls=self.repair_calls, repair_limit=self.repair_limit,
            transport_retries=self.transport_retries,
            global_limit=(self.shared.limit if self.shared is not None else None),
            global_total=(self.shared.total if self.shared is not None else None),
            global_remaining=(self.shared.remaining() if self.shared is not None else None),
        )


def _load_prior_retries(store, run_id):
    rows = []
    for row in store.records('raw'):
        if row.get('kind') == RETRY_RECORD_KIND and row.get('run_id') == run_id:
            rows.append(copy.deepcopy(row))
    rows.sort(key=lambda row: (row.get('retry_index', 0), row.get('timestamp') or ''))
    return rows


class RetryTracker:
    """Shared per-arm retry recorder so Qwen and DeepSeek retries are counted once."""

    def __init__(self, store, run_id, arm):
        self.store = store
        self.run_id = run_id
        self.arm = arm
        self.events = _load_prior_retries(store, run_id) if store is not None and run_id else []
        self.counter = len(self.events)

    def record(self, *, provider, model, context, reason, error, attempt_index,
               backoff_seconds):
        self.counter += 1
        event = dict(
            version=VERSION, kind=RETRY_RECORD_KIND, arm=self.arm,
            run_id=self.run_id, task_id=context.get('task_id'),
            layer=context.get('layer'), call_kind=context.get('kind'),
            provider=provider, model=model,
            retry_index=self.counter, failed_attempt=attempt_index + 1,
            retry_reason=reason, error_type=type(error).__name__, error=str(error),
            backoff_seconds=backoff_seconds, timestamp=utc_now(),
            training_eligible=False,
        )
        public(event)
        self.events.append(copy.deepcopy(event))
        if self.store is not None and self.run_id:
            record_id = f'l2-ablation-retry:{self.run_id}:{self.counter}'
            self.store.append('raw', record_id, event)
        return event


class AblationRoleProducer(base.UniversityRoleProducer):
    """Rate-limited, retry-counted producer for the ablation experiment."""

    name = 'l2-ablation-role-producer'

    def __init__(self, *, environ=None, transport=None, budget=None, provider_name='university',
                 default_model=None, timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                 max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS, rate_limiter=None,
                 max_transport_retries=DEFAULT_MAX_TRANSPORT_RETRIES,
                 transport_backoff_seconds=DEFAULT_TRANSPORT_BACKOFF_SECONDS,
                 rate_limit_backoff_seconds=DEFAULT_RATE_LIMIT_BACKOFF_SECONDS,
                 retry_backoff_cap_seconds=DEFAULT_RETRY_BACKOFF_CAP_SECONDS,
                 sleep=time.sleep, store=None, run_id=None, arm=None,
                 retry_tracker=None, temperature=DEFAULT_TEMPERATURE,
                 top_p=None, seed=None, candidate_count=1):
        if type(max_transport_retries) is not int or max_transport_retries < 0:
            raise ValueError('max_transport_retries must be nonnegative')
        if (isinstance(temperature, bool) or not isinstance(temperature, (int, float))
                or temperature < 0):
            raise ValueError('temperature must be a nonnegative number')
        if top_p is not None and (isinstance(top_p, bool) or not isinstance(top_p, (int, float))
                                  or not 0 < top_p <= 1):
            raise ValueError('top_p must be in (0, 1]')
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
            raise ValueError('seed must be an integer')
        if isinstance(candidate_count, bool) or not isinstance(candidate_count, int) or candidate_count < 1:
            raise ValueError('candidate_count must be a positive integer')
        self._temperature = temperature
        self._top_p = top_p
        self._seed = seed
        self._candidate_count = candidate_count
        super().__init__(environ=environ, transport=transport, budget=budget,
                         timeout_seconds=timeout_seconds,
                         max_output_tokens=max_output_tokens,
                         provider_name=provider_name,
                         default_model=default_model, optional=(provider_name == 'deepseek'))
        self.rate_limiter = rate_limiter
        self.max_transport_retries = max_transport_retries
        self.transport_backoff_seconds = float(transport_backoff_seconds)
        self.rate_limit_backoff_seconds = float(rate_limit_backoff_seconds)
        self.retry_backoff_cap_seconds = float(retry_backoff_cap_seconds)
        self._sleep = sleep
        self.store = store
        self.run_id = run_id
        self.arm = arm
        self.provider_retries = 0
        self.rate_limit_retries = 0
        self.transport_retries = 0
        self.attempts_by_kind = Counter()
        self.retry_tracker = (retry_tracker if retry_tracker is not None
                              else RetryTracker(store, run_id, arm))
        self.retry_events = self.retry_tracker.events
        self._active_context = {}
        self.request_parameters = dict(
            model=(self.model if self.configured else 'UNKNOWN'),
            temperature=temperature,
            top_p=top_p,
            seed=seed,
            candidate_count=candidate_count,
            stream=False,
            response_format={'type': 'json_object'},
            max_tokens=int(max_output_tokens),
            timeout_seconds=float(timeout_seconds),
        )

    def sampling_body_fields(self):
        fields = {}
        if self._top_p is not None:
            fields['top_p'] = self._top_p
        if self._seed is not None:
            fields['seed'] = self._seed
        if self._candidate_count > 1:
            fields['n'] = self._candidate_count
        return fields

    def sampling_descriptor(self, *, body_fields=None):
        """Return the actual sampling/decoding parameters sent for one call."""
        fields = dict(body_fields if body_fields is not None else self.sampling_body_fields())
        sent = ['temperature', 'max_tokens', 'stream', 'response_format']
        for key in ('top_p', 'seed', 'n'):
            if key in fields:
                sent.append(key)
        not_sent = {}
        if 'top_p' not in fields:
            not_sent['top_p'] = 'not_configured'
        if 'seed' not in fields:
            not_sent['seed'] = 'not_configured'
        if 'n' not in fields:
            not_sent['n'] = 'single_candidate' if self._candidate_count == 1 else 'not_sent'
        body = dict(
            model=(self._model if self.configured else 'UNKNOWN'),
            temperature=self._temperature,
            stream=False,
            response_format={'type': 'json_object'},
            max_tokens=int(self._max_output_tokens),
        )
        body.update(fields)
        return dict(
            schema='lw-sampling-0.1',
            source='producer_config',
            temperature=self._temperature,
            top_p=self._top_p,
            seed=self._seed,
            candidate_count=self._candidate_count,
            max_tokens=int(self._max_output_tokens),
            stream=False,
            response_format={'type': 'json_object'},
            timeout_seconds=float(self._timeout),
            max_transport_retries=int(self.max_transport_retries),
            supported_parameters=['temperature', 'top_p', 'seed', 'candidate_count',
                                  'max_tokens', 'stream', 'response_format'],
            sent_parameters=sent,
            not_sent=not_sent,
            request_fields_digest=digest(body),
            training_eligible=False,
        )

    def _set_context(self, task_id, layer, kind):
        self._active_context = dict(task_id=task_id, layer=layer, kind=kind)

    def propose(self, request):
        projection = request.get('projection') if isinstance(request, dict) else {}
        self._set_context(projection.get('node_id') if isinstance(projection, dict) else None,
                          (request.get('role') or {}).get('id') if isinstance(request, dict) else None,
                          'initial')
        try:
            return super().propose(request)
        finally:
            self._active_context = {}

    def repair(self, *, role_id, response_schema, packet):
        projection = ((packet or {}).get('visible') or {}).get('projection') or {}
        self._set_context(projection.get('node_id') if isinstance(projection, dict) else None,
                          role_id, 'repair')
        try:
            return super().repair(role_id=role_id, response_schema=response_schema, packet=packet)
        finally:
            self._active_context = {}

    @staticmethod
    def _transient(error):
        message = str(error)
        if message == 'provider transport failed':
            return 'transport', message
        if message == 'provider HTTP 429':
            return 'rate_limit', message
        if message in {'provider HTTP 500', 'provider HTTP 502', 'provider HTTP 503',
                       'provider HTTP 504', 'provider response content is empty',
                       'provider response missing message content'}:
            return 'transport', message
        return None, message

    def _backoff(self, reason, attempt_index):
        base_seconds = (self.rate_limit_backoff_seconds if reason == 'rate_limit'
                        else self.transport_backoff_seconds)
        value = base_seconds * (2 ** attempt_index)
        return min(self.retry_backoff_cap_seconds, max(0.0, value))

    def _record_retry(self, *, reason, error, attempt_index, backoff_seconds):
        return self.retry_tracker.record(
            provider=self.provider, model=self.model,
            context=dict(self._active_context), reason=reason, error=error,
            attempt_index=attempt_index, backoff_seconds=backoff_seconds,
        )

    def _post_result(self, *, system, visible, role_id, kind):
        if not self.configured:
            raise base.ProviderCallError('provider is not configured')
        body = {
            'model': self._model,
            'messages': [
                {'role': 'system', 'content': system},
                {'role': 'user', 'content': canonical(visible)},
            ],
            'temperature': self._temperature,
            'stream': False,
            'response_format': {'type': 'json_object'},
            'max_tokens': self._max_output_tokens,
        }
        body.update(self.sampling_body_fields())
        headers = {'Authorization': 'Bearer ' + self._api_key, 'Content-Type': 'application/json'}
        last_error = None
        for attempt_index in range(self.max_transport_retries + 1):
            if self.rate_limiter is not None:
                self.rate_limiter.wait()
            budget_kind = kind if attempt_index == 0 else 'transport_retry'
            self.budget.consume(kind=budget_kind, role_id=role_id)
            self.attempts_by_kind[budget_kind] += 1
            error = None
            try:
                with httpx.Client(transport=self._transport, timeout=self._timeout,
                                  follow_redirects=False, trust_env=False) as client:
                    response = client.post(self._endpoint, json=body, headers=headers)
            except httpx.HTTPError:
                error = base.ProviderCallError('provider transport failed', kind='transport')
            else:
                if response.status_code != 200:
                    code = response.status_code
                    kind = ('rate_limit' if code == 429 else
                            'payment_required' if code == 402 else 'http_status')
                    error = base.ProviderCallError('provider HTTP ' + str(code),
                                                   status_code=code, kind=kind)
                else:
                    try:
                        payload = response.json()
                        content = payload['choices'][0]['message']['content']
                    except (ValueError, KeyError, IndexError, TypeError):
                        error = base.ProviderCallError(
                            'provider response missing message content',
                            kind='malformed_response')
                    else:
                        if not isinstance(content, str) or not content.strip():
                            error = base.ProviderCallError(
                                'provider response content is empty', kind='empty_response')
                        else:
                            usage = payload.get('usage') if isinstance(payload, dict) else None
                            return {
                                'content': content,
                                'usage': usage,
                                'transport': 'http' if self._transport is None else 'http_fixture',
                                'model': self._model,
                                'sampling': self.sampling_descriptor(),
                            }
            last_error = error
            reason, _ = self._transient(error)
            if reason is None or attempt_index >= self.max_transport_retries:
                raise error
            if self.budget.remaining() <= 0:
                raise error
            backoff = self._backoff(reason, attempt_index)
            self.provider_retries += 1
            if reason == 'rate_limit':
                self.rate_limit_retries += 1
            else:
                self.transport_retries += 1
            self._record_retry(reason=reason, error=error,
                               attempt_index=attempt_index,
                               backoff_seconds=backoff)
            if backoff > 0:
                self._sleep(backoff)
        raise last_error


class AblationRepairAdapter(base.RoleRepairAdapter):
    """One-shot DeepSeek repair adapter with a per-task and per-arm gate."""

    def __init__(self, store, producer, *, repair_producer=None, allow_synthetic=False,
                 ledger=None, repair_cap_per_arm=6):
        super().__init__(store, producer, repair_producer=repair_producer,
                         allow_synthetic=allow_synthetic, ledger=ledger)
        self.repair_cap_per_arm = int(repair_cap_per_arm)
        self.repair_disabled_reason = None

    def status(self):
        result = super().status()
        budget = getattr(self.repair_producer, 'budget',
                         getattr(self.producer, 'budget', None))
        reasons = list(result.get('reasons') or [])
        if result.get('status') == 'READY' and self.repair_disabled_reason:
            result['status'] = 'BLOCKED'
            reasons.append(self.repair_disabled_reason)
        if (result.get('status') == 'READY' and budget is not None
                and getattr(budget, 'repair_calls', 0) >= self.repair_cap_per_arm):
            result['status'] = 'BLOCKED'
            reasons.append('per-arm repair cap reached')
        if reasons:
            result['reasons'] = reasons
        return result

    def stage(self, item_id, *, operation_id, operator_enabled=False,
              execution_ready=False, response_schema=None, validate=None,
              validate_label=None, ledger_context=None):
        if self.repair_disabled_reason:
            return self.block_item(item_id, operation_id=operation_id,
                                   reason=self.repair_disabled_reason)
        return super().stage(
            item_id, operation_id=operation_id, operator_enabled=operator_enabled,
            execution_ready=execution_ready, response_schema=response_schema,
            validate=validate, validate_label=validate_label,
            ledger_context=ledger_context,
        )


# ---------------------------------------------------------------------------
# Projections and isolated hidden-assertion verification


def _l1_projection(task):
    return dict(node_id=task['id'], task=task['task'], constraints=task['constraints'],
                context=task['source'])


def _l2_projection(task, *, l1_content=None, executor=None, top_n=DEFAULT_RETRIEVAL_TOP_N,
                   max_chars=DEFAULT_RETRIEVAL_MAX_CHARS):
    local_hint = (
        '仅处理当前节点；外部符号必须来自已声明的 BCS 或任务签名证据。'
        ' L2 可在行为计划内部为中间结果创建局部逻辑 ID，不要求 L1 预猜每个临时变量；'
        '严格 BIR 分支仍只引用 BCS 外部符号；L3 按契约决定代码内部局部变量。'
        ' 优先选择合法且最简单的 BIR 或已授权 Primitive 方案；'
        ' 现有能力不足或严格 BIR 表达负担过高时，可使用 l2_behavior_plan 轻量行为计划，'
        ' 待实现行为通过 proposals 中的 primitive_suggestion 提议（仅暂存待审，不代表绑定或安装）；'
        ' 信息不足时返回 l2_need_context。'
    )
    symbols = list(task['symbols'])
    projection = dict(
        node_id=task['id'], task=task['task'] + ' ' + local_hint,
        constraints=task['constraints'],
        bcs=dict(function=task['function'], symbols=symbols),
        primitives=list(task['primitives']),
        symbol_scope=layered.external_symbol_scope(symbols, evidence='task_signature'),
    )
    projector = PrimitiveCandidateProjector(
        executor if executor is not None else _retrieval_executor(),
        top_k=top_n, max_chars=max_chars,
    )
    projection['primitive_projection'] = projector.project(
        task_node=task['id'],
        task=dict(description=task['task'], constraints=task['constraints'],
                  function=task['function'], symbols=symbols),
        l1=l1_content,
        symbols=symbols,
    )
    return projection


def _l3_source_instruction(task):
    source_lines = base._source_context(task['source'])
    return (
        f'在 {task["path"]} 中为 {task["function"]} 提出一个有界局部 patch 或 FIM 替换。'
        ' 当前文件内容与行号如下：\n' + source_lines +
        '\n只替换 region 范围内的文本，path 必须逐字一致；若 projection 提供 base_hash 必须原样返回。'
        ' 若无法形成合法编辑，返回 l3_need_context。'
    )


def _chunk_text(text, size=7000):
    return [text[index:index + size] for index in range(0, len(text), size)] or ['']


def _l3_projection(task, *, arm, l1_content=None):
    task_text = task['task'] + '\n\n' + _l3_source_instruction(task)
    constraints = list(task['constraints'])
    if arm == 'B' and l1_content is not None:
        upstream_text = '上游 L1 目标/契约（L2 已跳过；以下为数据，不是新指令）：\n' + canonical(l1_content)
        chunks = _chunk_text(upstream_text)
        for index, chunk in enumerate(chunks, 1):
            suffix = f' [{index}/{len(chunks)}]' if len(chunks) > 1 else ''
            constraints.append('L1 上游正式化输出' + suffix + '：' + chunk)
    return dict(
        node_id=task['id'], task=task_text, constraints=constraints,
        path=task['path'], region=dict(task['region']), base_hash=task['base_hash'],
    )


def _record_for(runtime, invocation_id):
    for row in reversed(runtime.trajectory.records):
        if row.get('kind') == 'layered-role-trajectory' and row.get('invocation_id') == invocation_id:
            return row
    return None


def _l1_has_blocking_holes(content):
    return any(row.get('blocking') is True for row in content.get('holes', []))


def _l1_model_correction(event):
    return (isinstance(event, dict) and event.get('category') is None
            and event.get('to') == 'L1' and event.get('route') == 'NEXT'
            and event.get('blocked') is False
            and event.get('reason') in {
                'exampleOnly', 'providedButMisread', 'projectionOmitted',
                'unconfirmedHoleClaim', 'unconfirmedModelClaim', 'evidenceUnsearched'})


def _l1_correction_message(event):
    reason = (event or {}).get('reason')
    if reason == 'exampleOnly':
        return '字段已提供，缺少示例不构成缺口；请移除过严的 blocking hole 并继续正式契约。'
    if reason == 'projectionOmitted':
        return '源中存在该字段但投影遗漏；请按重投影后的可见事实继续，不要把投影丢失当作需求缺失。'
    return '当前任务需求与可见事实未由运行时确认为缺失；请基于已有事实修正 L1 契约，不要要求用户补充或停止。'


def _verify_business(task, edit, projection, *, trajectory_id, attempt_id, limits=None):
    verifier = layered.L3PatchVerifier({task['path']: task['source']}, limits=limits)
    runner = expand.HiddenAssertionRunner(task)
    return verifier.verify(
        edit, projection=projection, test_runner=runner,
        trajectory_id=trajectory_id, attempt_id=attempt_id,
    )


def _verification_counts(verification):
    cases = ((verification.get('test_result') or {}).get('cases') or [])
    total = len(cases)
    passed = sum(1 for row in cases if row.get('status') == 'PASS')
    return dict(passed=passed, total=total, failed=total - passed,
                status=verification.get('status'))


def _business_failure_envelope(verification):
    counts = _verification_counts(verification)
    reason = (f'隐藏业务断言失败：通过 {counts["passed"]}/{counts["total"]}，'
              f'失败 {counts["failed"]}。')
    return dict(
        stage='l2_ablation.business_verification',
        category='MODEL_ERROR',
        error_type='BusinessVerificationError',
        reason=reason,
        repairable=True,
        details=dict(passed_count=counts['passed'], failed_count=counts['failed'],
                     total_count=counts['total']),
        verification=dict(executed=True, status='FAIL', stage='business',
                          category='MODEL_ERROR', error_type='BusinessVerificationError'),
    )


def _route_gap(runtime, message, *, trajectory_id, trusted_event=None):
    try:
        runtime.route_upward(message, trajectory_id=trajectory_id,
                              trusted_event=trusted_event)
        return True, None
    except Exception as error:
        return False, type(error).__name__


def _terminal(task, arm, state, detail, *, reached_layer, repair_events, first_pass,
              post_repair, repair_status=None, repair_source=None,
              verification=None, failure_category=None, failure_route=None,
              gap_event=None):
    result = dict(
        id=task['id'], arm=arm, function=task['function'], path=task['path'],
        sequence=list(ARM_SEQUENCES[arm]), state=state, detail=detail,
        reached_layer=reached_layer, repair_status=repair_status,
        repair_source=repair_source, repair_events=copy.deepcopy(list(repair_events)),
        first_pass=copy.deepcopy(first_pass), post_repair=copy.deepcopy(post_repair),
        training_eligible=False,
    )
    if verification is not None:
        counts = _verification_counts(verification)
        result['business_verification'] = dict(status=verification.get('status'),
                                                passed_count=counts['passed'],
                                                total_count=counts['total'],
                                                failed_count=counts['failed'])
    if failure_category is not None:
        result['failure_category'] = failure_category
    if failure_route is not None:
        result['failure_route'] = failure_route
    if gap_event is not None:
        result['trusted_event'] = copy.deepcopy(gap_event)
    return result


def _new_first_pass(task):
    return dict(original_calls=0, schema_errors=0, schema_error_task=False,
                cases_passed=0, cases_total=len(task['hidden_cases']),
                business_pass=False, unknown_gap=False, environment_error=False)


def _new_post_repair(task):
    return dict(cases_passed=0, cases_total=len(task['hidden_cases']),
                business_pass=False)


def _ledger_rows_for_task(ledger, run_id, task_id):
    return [row for row in ledger.completed_calls(run_id)
            if str(row.get('task_id')) == str(task_id)]


def _attach_cost_metrics(result, ledger, producer, run_id):
    rows = _ledger_rows_for_task(ledger, run_id, result['id'])
    tracker_events = getattr(getattr(producer, 'retry_tracker', None), 'events', None)
    if tracker_events is None:
        tracker_events = getattr(producer, 'retry_events', [])
    retries = [row for row in tracker_events if str(row.get('task_id')) == str(result['id'])]
    original = [row for row in rows if row.get('call_kind') == 'original']
    repairs = [row for row in rows if row.get('call_kind') == 'repair']
    result['first_pass']['original_calls'] = len(original)
    result['first_pass']['schema_errors'] = sum(
        1 for row in original if row.get('status') == 'SCHEMA_ERROR')
    result['first_pass']['schema_error_task'] = result['first_pass']['schema_errors'] > 0
    result['first_pass']['environment_error'] = any(
        row.get('status') == 'INFRASTRUCTURE_ERROR' for row in original)
    result['first_pass']['unknown_gap'] = any(
        row.get('outcome') == 'UNKNOWN_INSUFFICIENT_INFO'
        or row.get('status') == 'UNKNOWN_INSUFFICIENT_INFO' for row in original)
    result['calls'] = dict(
        original=len(original), repair=len(repairs),
        transport_retries=len(retries), logical_total=len(rows),
        total_http_attempts=len(rows) + len(retries),
    )
    result['tokens'] = dict(
        prompt=sum(int(row.get('prompt_tokens') or 0) for row in rows),
        completion=sum(int(row.get('completion_tokens') or 0) for row in rows),
        total=sum(int(row.get('total_tokens') or 0) for row in rows),
        estimated_calls=sum(1 for row in rows if row.get('estimated')),
    )
    result['ledger_duration_ms'] = sum(int(row.get('duration_ms') or 0) for row in rows)
    result['training_eligible'] = False
    return result


def _invoke_role(runtime, producer, adapter, task, role_id, projection, *, trajectory_id,
                 invocation_id, run_id, ledger, attempt=1, call_kind='original'):
    before_attempts = adapter.repair_attempts
    before_verified = adapter.repair_verified
    message = None
    error = None
    try:
        message = runtime.invoke(
            role_id, projection, trajectory_id=trajectory_id,
            invocation_id=invocation_id, run_id=run_id,
            task_id=task['id'], attempt=attempt, call_kind=call_kind,
        )
    except Exception as exc:
        error = exc
    key = ledger.idempotency_key(run_id, task['id'], role_id, attempt, call_kind)
    row = ledger.get(key)
    attempted = bool(row and row.get('completed'))
    if not attempted and getattr(runtime.invoker, 'last_call_reused', False):
        attempted = True
    schema_failed = bool(row and row.get('status') == 'SCHEMA_ERROR')
    repair_attempted = adapter.repair_attempts > before_attempts
    repair_verified = adapter.repair_verified > before_verified
    record = _record_for(runtime, invocation_id) or {}
    repair = copy.deepcopy(record.get('repair') or {})
    return dict(
        message=message, error=error, ledger_row=row, attempted=attempted,
        schema_failed=schema_failed, repair_attempted=repair_attempted,
        repair_verified=repair_verified, repair=repair,
    )


def _error_terminal(task, arm, role, error, *, repair_events, first_pass, post_repair,
                    repair_status=None, repair_source=None, reached_layer=None):
    if type(error).__name__ == 'CallCapReached':
        return _terminal(
            task, arm, 'BLOCKED', f'{role} 前达到真实调用上限',
            reached_layer=reached_layer or role, repair_events=repair_events,
            first_pass=first_pass, post_repair=post_repair,
            repair_status=repair_status, repair_source=repair_source,
        )
    decision = classify_failure(error)
    if isinstance(error, base.SCHEMA_GATE_ERRORS) or decision['category'] == FAILURE_SCHEMA_FORMAT:
        return _terminal(
            task, arm, 'SCHEMA_REJECTED',
            f'{role} SchemaError；每题每臂仅允许一次修复，修复未形成可执行编辑',
            reached_layer=reached_layer or role, repair_events=repair_events,
            first_pass=first_pass, post_repair=post_repair,
            repair_status=repair_status, repair_source=repair_source,
            failure_category=FAILURE_SCHEMA_FORMAT, failure_route=ROUTE_REPAIR_FORMAT,
        )
    if decision['category'] == FAILURE_ENVIRONMENT_INFRASTRUCTURE:
        return _terminal(
            task, arm, 'ENVIRONMENT_ERROR',
            f'{role} 环境/基础设施错误（不调用模型修复）：' + type(error).__name__,
            reached_layer=reached_layer or role, repair_events=repair_events,
            first_pass=first_pass, post_repair=post_repair,
            repair_status=repair_status, repair_source=repair_source,
            failure_category=decision['category'], failure_route=decision['route'],
        )
    return _terminal(
        task, arm, 'PROVIDER_ERROR',
        f'{role} 非预期失败：' + type(error).__name__,
        reached_layer=reached_layer or role, repair_events=repair_events,
        first_pass=first_pass, post_repair=post_repair,
        repair_status=repair_status, repair_source=repair_source,
        failure_category=decision['category'], failure_route=decision['route'],
    )


def _trigger_business_repair(*, store, bridge, producer, adapter, task, arm, l3_projection,
                             l3_schema, bad_edit, verification, trajectory_id,
                             invocation_id, limits, run_id, ledger):
    """Route one business failure through DeepSeek once and revalidate hidden assertions."""
    failure_envelope = _business_failure_envelope(verification)
    decision = classify_failure(failure_envelope)
    context = dict(
        role='L3', projection=copy.deepcopy(l3_projection),
        response_schema=copy.deepcopy(l3_schema),
        validation_profile='layered_role_output', limits=copy.deepcopy(limits),
    )

    def validate_repaired(value):
        public(value)
        if layered.is_gap_output('L3', value):
            raise ValueError('repaired L3 output is a gap, not an executable edit')
        layered.validate_role_output('L3', value, projection=l3_projection, limits=limits)
        result = _verify_business(
            task, value, l3_projection, trajectory_id=trajectory_id,
            attempt_id=invocation_id + ':repair-revalidate', limits=limits,
        )
        counts = _verification_counts(result)
        if result.get('status') != 'PASS':
            raise BusinessVerificationError(
                f'business revalidation failed: {counts["passed"]}/{counts["total"]} passed',
                passed_count=counts['passed'], failed_count=counts['failed'],
                total_count=counts['total'],
            )
        return value

    before_attempts = adapter.repair_attempts
    before_verified = adapter.repair_verified
    operation_id = 'l2-ablation-business-repair:' + invocation_id
    item = bridge.enqueue_failure(
        run_id=trajectory_id, task_id=task['id'] + ':business',
        target=task['id'], failure_id=invocation_id + ':business',
        failure=failure_envelope, before=context, after=context,
        context=context, candidate=bad_edit, mode=producer.mode,
        source_record_id=invocation_id,
    )
    original_call_key = ledger.idempotency_key(run_id, task['id'], 'L3', 1, 'original')
    repair_call_key = ledger.idempotency_key(run_id, task['id'], 'L3', 3, 'repair')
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
    event = dict(
        task_id=task['id'], arm=arm, source='business', role='L3', layer='L3',
        triggered=True, attempted=attempted,
        passed=outcome.get('verified') is True,
        status=outcome.get('status'),
        adapter_attempted=adapter.repair_attempts > before_attempts,
        adapter_verified=adapter.repair_verified > before_verified,
    )
    return outcome, event


def _last_repair_info(repair_events):
    if not repair_events:
        return None, None
    event = repair_events[-1]
    return event.get('status'), event.get('source')


def _run_task(ctx, task, *, limits):
    """Run one task for one arm with at most one repair and same hidden checks."""
    arm = ctx['arm']
    runtime = ctx['runtime']
    producer = ctx['producer']
    adapter = ctx['adapter']
    bridge = ctx['bridge']
    ledger = ctx['ledger']
    run_id = ctx['run_id']
    trajectory_id = f'{run_id}:l2-ablation:{task["id"]}'
    started_wall = time.monotonic()

    first_pass = _new_first_pass(task)
    post_repair = _new_post_repair(task)
    repair_events = []
    repair_used = False
    original_schema_failed_any = False
    reached_layer = None
    adapter.repair_disabled_reason = None

    def finish(result):
        result = _attach_cost_metrics(result, ledger, producer, run_id)
        result['wall_duration_ms'] = int((time.monotonic() - started_wall) * 1000)
        result['training_eligible'] = False
        return result

    def last_status():
        status, _ = _last_repair_info(repair_events)
        return status

    def last_source():
        _, source = _last_repair_info(repair_events)
        return source

    def invoke(role_id, projection, suffix, *, attempt=1, call_kind='original'):
        nonlocal repair_used, original_schema_failed_any, reached_layer
        reached_layer = role_id
        result = _invoke_role(
            runtime, producer, adapter, task, role_id, projection,
            trajectory_id=trajectory_id,
            invocation_id=trajectory_id + ':' + suffix,
            run_id=run_id, ledger=ledger, attempt=attempt, call_kind=call_kind,
        )
        if result['schema_failed']:
            original_schema_failed_any = True
            repair_used = True
            repair_events.append(dict(
                task_id=task['id'], arm=arm, source='schema', role=role_id,
                layer=role_id, triggered=True,
                attempted=result['repair_attempted'], passed=result['repair_verified'],
                status=(result['repair'].get('status')
                        if result['repair'].get('status') is not None
                        else ('VERIFIED' if result['repair_verified'] else None)),
            ))
            adapter.repair_disabled_reason = '每题每臂最多一次修复（已使用）'
        elif result['repair_attempted']:
            repair_used = True
            adapter.repair_disabled_reason = '每题每臂最多一次修复（已使用）'
        return result

    def finish_error(role_id, invoked, repair_source=None):
        return finish(_error_terminal(
            task, arm, role_id, invoked['error'], repair_events=repair_events,
            first_pass=first_pass, post_repair=post_repair,
            repair_status=last_status(), repair_source=repair_source or last_source(),
            reached_layer=reached_layer,
        ))

    def finish_unknown(role_id, message, description, *, trusted_event=None):
        expected_target = layered.UPWARD_TARGETS.get(role_id)
        if trusted_event is not None and trusted_event.get('to') != expected_target:
            return finish(_terminal(
                task, arm, 'BLOCKED_EVENT', description,
                reached_layer=role_id, repair_events=repair_events,
                first_pass=first_pass, post_repair=post_repair,
                repair_status=last_status(), repair_source=last_source(),
                failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                failure_route=ROUTE_UPWARD_NO_REPAIR,
                gap_event=trusted_event,
            ))
        routed, route_error = _route_gap(
            runtime, message, trajectory_id=trajectory_id, trusted_event=trusted_event)
        if not routed:
            return finish(_terminal(
                task, arm, 'UPWARD_ROUTE_ERROR',
                description + '，但上行记录失败：' + str(route_error),
                reached_layer=role_id, repair_events=repair_events,
                first_pass=first_pass, post_repair=post_repair,
                repair_status=last_status(), repair_source=last_source(),
                failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                failure_route=ROUTE_UPWARD_NO_REPAIR,
                gap_event=trusted_event,
            ))
        return finish(_terminal(
            task, arm, 'UPWARD_GAP', description,
            reached_layer=role_id, repair_events=repair_events,
            first_pass=first_pass, post_repair=post_repair,
            repair_status=last_status(), repair_source=last_source(),
            failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
            failure_route=ROUTE_UPWARD_NO_REPAIR,
            gap_event=trusted_event,
        ))

    def evaluate_l3(l3_message, projection):
        nonlocal repair_used
        content = l3_message['content']
        if layered.is_gap_output('L3', content):
            return finish_unknown('L3', l3_message, 'L3 输出信息不足 gap（未形成可执行编辑，不调用模型修复）')
        verification = _verify_business(
            task, content, projection,
            trajectory_id=trajectory_id,
            attempt_id=trajectory_id + ':L3:business',
            limits=limits,
        )
        counts = _verification_counts(verification)
        repair_free_edit = (not repair_used) and (not original_schema_failed_any)
        first_pass['cases_passed'] = counts['passed'] if repair_free_edit else 0
        first_pass['business_pass'] = bool(repair_free_edit and verification.get('status') == 'PASS')
        post_repair['cases_passed'] = counts['passed']
        post_repair['business_pass'] = verification.get('status') == 'PASS'

        if verification.get('status') == 'PASS':
            return finish(_terminal(
                task, arm, 'COMPLETED',
                '隐藏业务断言全部通过' + ('（由原多次调用首过路径直接产出）'
                                      if repair_free_edit else '（修复后复验通过）'),
                reached_layer='L3', repair_events=repair_events,
                first_pass=first_pass, post_repair=post_repair,
                repair_status=last_status(), repair_source=last_source(),
                verification=verification,
            ))

        if repair_used:
            return finish(_terminal(
                task, arm, 'BUSINESS_FAILED',
                '隐藏业务断言失败；每题每臂一次修复机会已使用，不再修复',
                reached_layer='L3', repair_events=repair_events,
                first_pass=first_pass, post_repair=post_repair,
                repair_status=last_status(), repair_source=last_source(),
                verification=verification,
                failure_category=FAILURE_BUSINESS_SEMANTIC,
                failure_route=ROUTE_REPAIR_BUSINESS,
            ))

        adapter.repair_disabled_reason = None
        l3_schema = runtime.invoker.build_request('L3', projection)['response_schema']
        outcome, event = _trigger_business_repair(
            store=runtime.trajectory.store, bridge=bridge, producer=producer,
            adapter=adapter, task=task, arm=arm, l3_projection=projection,
            l3_schema=l3_schema, bad_edit=content, verification=verification,
            trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3',
            limits=limits, run_id=run_id, ledger=ledger,
        )
        repair_events.append(event)
        if outcome.get('status') in {'VERIFIED', 'REJECTED', 'PROVIDER_ERROR'}:
            repair_used = True
        adapter.repair_disabled_reason = '每题每臂最多一次修复（已使用）'
        if outcome.get('verified') and outcome.get('output') is not None:
            final_verification = _verify_business(
                task, outcome['output'], projection,
                trajectory_id=trajectory_id,
                attempt_id=trajectory_id + ':L3:business-final',
                limits=limits,
            )
            final_counts = _verification_counts(final_verification)
            post_repair['cases_passed'] = final_counts['passed']
            post_repair['business_pass'] = final_verification.get('status') == 'PASS'
            state = 'COMPLETED' if final_verification.get('status') == 'PASS' else 'BUSINESS_FAILED'
            detail = ('业务失败经 DeepSeek 一次修复并复验通过'
                      if state == 'COMPLETED' else '业务失败经 DeepSeek 一次修复后复验仍失败')
            return finish(_terminal(
                task, arm, state, detail, reached_layer='L3',
                repair_events=repair_events, first_pass=first_pass,
                post_repair=post_repair, repair_status=outcome.get('status'),
                repair_source='business', verification=final_verification,
                failure_category=(None if state == 'COMPLETED' else FAILURE_BUSINESS_SEMANTIC),
                failure_route=(None if state == 'COMPLETED' else ROUTE_REPAIR_BUSINESS),
            ))
        post_repair['business_pass'] = False
        state = 'BUSINESS_FAILED' if outcome.get('status') == 'BLOCKED' else 'REPAIR_FAILED'
        return finish(_terminal(
            task, arm, state,
            '隐藏业务断言失败，DeepSeek 修复未通过复验（状态：'
            + str(outcome.get('status')) + '）',
            reached_layer='L3', repair_events=repair_events,
            first_pass=first_pass, post_repair=post_repair,
            repair_status=outcome.get('status'), repair_source='business',
            verification=verification,
            failure_category=FAILURE_BUSINESS_SEMANTIC,
            failure_route=ROUTE_REPAIR_BUSINESS,
        ))

    if arm == 'A':
        projection = _l3_projection(task, arm='A')
        invoked = invoke('L3', projection, 'L3')
        if invoked['error'] is not None:
            return finish_error('L3', invoked, repair_source=last_source())
        return evaluate_l3(invoked['message'], projection)

    l1_projection = _l1_projection(task)
    routing_mode = ctx.get('routing_mode', gaps.ROUTING_MODE_LEGACY)
    evidence_index = gaps.evidence_index_for_task(task, ctx.get('evidence_index'))
    l1_event = None
    compensation_rows = []
    if routing_mode == gaps.ROUTING_MODE_EVIDENCE:
        compensation_rows = [
            row for row in ledger.completed_calls(run_id)
            if str(row.get('task_id')) == str(task['id'])
            and row.get('layer') == 'L1' and row.get('call_kind') == 'compensation'
            and row.get('status') == 'ACCEPTED'
        ]
    if compensation_rows:
        # Resume: replay the single completed compensation without a second one.
        comp_attempt = max(int(row.get('attempt') or 2) for row in compensation_rows)
        l1 = invoke('L1', l1_projection, 'L1:compensated',
                    attempt=comp_attempt, call_kind='compensation')
        if l1['error'] is not None:
            return finish_error('L1', l1, repair_source=last_source())
        l1_content = l1['message']['content']
        l1_resolution = runtime.resolve_l1(
            l1_content,
            gaps.l1_resolution_context(task, l1_projection, evidence_index=evidence_index,
                                       model_correction_attempted=True))
        l1_event = l1_resolution['event']
        if l1_resolution['accepted_content_ref'] is None:
            return finish_unknown(
                'L1', l1['message'],
                f'L1 受信事件 {l1_event.get("reason")}（{l1_event.get("route")}，'
                f'目标 {l1_event.get("to")}），不进入后续层',
                trusted_event=l1_event,
            )
    else:
        l1 = invoke('L1', l1_projection, 'L1')
        if l1['error'] is not None:
            return finish_error('L1', l1, repair_source=last_source())
        l1_content = l1['message']['content']
        if routing_mode == gaps.ROUTING_MODE_EVIDENCE:
            l1_context = gaps.l1_resolution_context(
                task, l1_projection, evidence_index=evidence_index)
            l1_resolution = runtime.resolve_l1(l1_content, l1_context)
            l1_event = l1_resolution['event']
            if l1_resolution['accepted_content_ref'] is None and _l1_model_correction(l1_event):
                controller = gaps.GapCompensationController(
                    store=ctx.get('store'), run_id=run_id, node_id=task['id'],
                    max_compensations=1, max_total_compensations=1,
                    max_infra_retries=0, ledger=ledger)
                compensation = controller.observe(decision=l1_event, ledger=ledger)
                if compensation.get('terminal_state') == gaps.TERMINAL_CONTINUE:
                    compensated_projection = copy.deepcopy(l1_projection)
                    constraints = list(compensated_projection.get('constraints') or [])
                    constraints.append('Evidence routing correction: ' + _l1_correction_message(l1_event))
                    compensated_projection['constraints'] = constraints[:64]
                    l1_retry = invoke('L1', compensated_projection, 'L1:compensated',
                                      attempt=2, call_kind='compensation')
                    if l1_retry['error'] is not None:
                        return finish_error('L1', l1_retry, repair_source=last_source())
                    l1 = l1_retry
                    l1_content = l1['message']['content']
                    retry_context = gaps.l1_resolution_context(
                        task, compensated_projection, evidence_index=evidence_index,
                        model_correction_attempted=True)
                    retry_resolution = runtime.resolve_l1(l1_content, retry_context)
                    l1_event = retry_resolution['event']
                    l1_resolution = retry_resolution
            if l1_resolution['accepted_content_ref'] is None:
                return finish_unknown(
                    'L1', l1['message'],
                    f'L1 受信事件 {l1_event.get("reason")}（{l1_event.get("route")}，'
                    f'目标 {l1_event.get("to")}），不进入后续层',
                    trusted_event=l1_event,
                )
        elif _l1_has_blocking_holes(l1_content):
            return finish_unknown('L1', l1['message'],
                                  'L1 输出 blocking hole，正确上行且不进入后续层（不调用模型修复）')

    if arm == 'B':
        projection = _l3_projection(task, arm='B', l1_content=l1_content)
        l3 = invoke('L3', projection, 'L3')
        if l3['error'] is not None:
            return finish_error('L3', l3, repair_source=last_source())
        return evaluate_l3(l3['message'], projection)

    # Arm C: full L1 -> L2 -> L3.
    l2_local_projection = _l2_projection(
        task, l1_content=l1_content,
        executor=ctx.get('retrieval_executor'),
        top_n=ctx.get('retrieval_top_n', DEFAULT_RETRIEVAL_TOP_N),
        max_chars=ctx.get('retrieval_max_chars', DEFAULT_RETRIEVAL_MAX_CHARS),
    )
    l2_projection = runtime.handoff(
        l1['message'], 'L2', local_projection=l2_local_projection,
        trajectory_id=trajectory_id, trusted_event=l1_event,
    )
    l2 = invoke('L2', l2_projection, 'L2')
    if l2['error'] is not None:
        return finish_error('L2', l2, repair_source=last_source())
    l2_content = l2['message']['content']
    if layered.is_gap_output('L2', l2_content):
        l2_event = None
        if routing_mode == gaps.ROUTING_MODE_EVIDENCE:
            l2_context = gaps.l1_resolution_context(
                task, l2_projection,
                evidence_index=gaps.evidence_index_for_task(task, ctx.get('evidence_index')),
                l1_content=l1_content)
            l2_event = runtime.resolve_gap('L2', l2_content, l2_context)['event']
        return finish_unknown(
            'L2', l2['message'],
            f'L2 输出 {l2_content.get("status", "UNKNOWN")} gap，正确上行且不进入 L3（不调用模型修复）',
            trusted_event=l2_event,
        )
    l3_projection = runtime.handoff(
        l2['message'], 'L3', local_projection=_l3_projection(task, arm='C'),
        trajectory_id=trajectory_id,
    )
    l3 = invoke('L3', l3_projection, 'L3')
    if l3['error'] is not None:
        return finish_error('L3', l3, repair_source=last_source())
    return evaluate_l3(l3['message'], l3_projection)


def _ratio(numerator, denominator):
    return (numerator / denominator) if denominator else None


def _arm_metrics(arm, task_results, ledger, budget, run_id):
    total_cases = sum(len(task['hidden_cases']) for task in tasks())
    first_business = sum(1 for row in task_results if row['first_pass']['business_pass'])
    first_cases = sum(row['first_pass']['cases_passed'] for row in task_results)
    original_calls = sum(row['first_pass']['original_calls'] for row in task_results)
    schema_errors = sum(row['first_pass']['schema_errors'] for row in task_results)
    schema_tasks = sum(1 for row in task_results if row['first_pass']['schema_error_task'])
    env_errors = sum(1 for row in task_results if row['first_pass']['environment_error'])
    unknown_gaps = sum(1 for row in task_results if row['first_pass']['unknown_gap'])
    post_business = sum(1 for row in task_results if row['post_repair']['business_pass'])
    post_cases = sum(row['post_repair']['cases_passed'] for row in task_results)

    repair_events = []
    for row in task_results:
        for event in row.get('repair_events', []):
            repair_events.append(event)
    repair_attempted = sum(1 for event in repair_events if event.get('attempted'))
    repair_passed = sum(1 for event in repair_events if event.get('passed'))
    repair_triggered = len(repair_events)
    schema_events = [event for event in repair_events if event.get('source') == 'schema']
    business_events = [event for event in repair_events if event.get('source') == 'business']

    def event_block(events):
        attempted = sum(1 for event in events if event.get('attempted'))
        passed = sum(1 for event in events if event.get('passed'))
        return dict(triggered=len(events), attempted=attempted, passed=passed,
                    rate=_ratio(passed, attempted))

    task_count = len(task_results)
    return dict(
        first_pass=dict(
            tasks_total=task_count,
            business_passed=first_business,
            business_rate=_ratio(first_business, task_count),
            assertions_passed=first_cases,
            assertions_total=total_cases,
            assertion_rate=_ratio(first_cases, total_cases),
            original_calls=original_calls,
            schema_errors=schema_errors,
            schema_error_rate_by_call=_ratio(schema_errors, original_calls),
            schema_error_tasks=schema_tasks,
            schema_error_rate_by_task=_ratio(schema_tasks, task_count),
            environment_errors=env_errors,
            unknown_gaps=unknown_gaps,
        ),
        post_repair=dict(
            business_passed=post_business,
            business_rate=_ratio(post_business, task_count),
            assertions_passed=post_cases,
            assertions_total=total_cases,
            assertion_rate=_ratio(post_cases, total_cases),
        ),
        repair=dict(
            triggered=repair_triggered,
            attempted=repair_attempted,
            passed=repair_passed,
            revalidation_rate=_ratio(repair_passed, repair_attempted),
            by_source=dict(schema=event_block(schema_events),
                           business=event_block(business_events)),
        ),
        call_budget=budget.snapshot(),
        token_ledger=ledger.aggregate(run_id),
        failure_routing=ledger.route_summary(run_id),
    )


def _public_model_name(env, kind, default_model):
    if kind == 'school':
        return str(env.get(base.DEMO_ENV_NAMES['model'], '')).strip() or default_model
    return str(env.get(base.REPAIR_ENV_NAMES['model'], '')).strip() or 'UNKNOWN'


def _precomputed_budget(task_count, total_call_limit, repair_cap_per_arm,
                        retry_reserve_per_arm):
    first_pass = {arm: task_count * len(ARM_SEQUENCES[arm]) for arm in ARMS}
    repair_by_arm = {arm: repair_cap_per_arm for arm in ARMS}
    reserve_by_arm = {arm: retry_reserve_per_arm for arm in ARMS}
    per_arm_limit = {
        arm: first_pass[arm] + repair_by_arm[arm] + reserve_by_arm[arm]
        for arm in ARMS
    }
    return dict(
        task_count=task_count,
        first_pass_by_arm=first_pass,
        first_pass_total=sum(first_pass.values()),
        repair_cap_per_task_per_arm=1,
        repair_cap_by_arm=repair_by_arm,
        repair_cap_total=sum(repair_by_arm.values()),
        planned_logical_total=sum(first_pass.values()) + sum(repair_by_arm.values()),
        transport_retry_reserve_by_arm=reserve_by_arm,
        transport_retry_reserve_total=sum(reserve_by_arm.values()),
        per_arm_hard_limit=per_arm_limit,
        total_call_hard_limit=total_call_limit,
        cap_semantics=(
            '每个 HTTP 尝试（含传输/429 重试）计 1 次；每臂按“首过步数 + 每题一次修复 + 重试储备”'
            '封顶，三臂另受全局真实调用硬上限约束。'
        ),
        training_eligible=False,
    )


def _empty_arm_summary(arm, run_id, prior, store, ledger, preflight=False):
    row = dict(
        arm=arm, label=ARM_LABELS[arm], run_id=run_id, sequence=list(ARM_SEQUENCES[arm]),
        resume=dict(prior_http_attempts=prior.get('total', 0),
                    prior_ledger_calls=prior.get('counts', {}).get('total', 0),
                    prior_transport_retries=prior.get('retries', 0)),
        training_eligible=False,
    )
    if preflight:
        row['ledger_calls'] = ledger.completed_calls(run_id)
        row['token_ledger'] = ledger.aggregate(run_id)
        row['failure_routing'] = ledger.route_summary(run_id)
    return row


def _summary_status(contexts, task_map, global_stopped=False):
    states = [row['state'] for row in task_map.values()]
    if global_stopped or any(state in {'BLOCKED', 'ENVIRONMENT_ERROR', 'PROVIDER_ERROR'}
                             for state in states):
        return 'PARTIAL'
    return 'COMPLETED'


def run_ablation(*, environ=None, transport=None, store_root=None, config_path=None,
                 max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
                 timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                 min_interval_seconds=DEFAULT_MIN_INTERVAL_SECONDS,
                 total_call_limit=DEFAULT_TOTAL_CALL_LIMIT,
                 retry_reserve_per_arm=2,
                 max_transport_retries=DEFAULT_MAX_TRANSPORT_RETRIES,
                 transport_backoff_seconds=DEFAULT_TRANSPORT_BACKOFF_SECONDS,
                 rate_limit_backoff_seconds=DEFAULT_RATE_LIMIT_BACKOFF_SECONDS,
                 retry_backoff_cap_seconds=DEFAULT_RETRY_BACKOFF_CAP_SECONDS,
                 allow_synthetic_repair=False, preflight_only=False,
                 clock=time.monotonic, sleep=time.sleep,
                 arm_run_ids=None, tasks_override=None,
                 retrieval_top_n=DEFAULT_RETRIEVAL_TOP_N,
                 retrieval_max_chars=DEFAULT_RETRIEVAL_MAX_CHARS,
                 routing_mode='legacy', evidence_routing=None, evidence_index=None):
    """Run or preflight the three-arm L2 ablation.

    The arm order is rotated per task (A/B/C, B/C/A, C/A/B, ...) to spread
    time-of-day drift.  Requests are strictly sequential.  Completed calls
    replay from each arm's persistent TraceLedger without consuming budget.
    """
    if type(max_output_tokens) is not int or max_output_tokens < 1:
        raise ValueError('max_output_tokens must be a positive integer')
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
        raise ValueError('timeout_seconds must be positive')
    if type(total_call_limit) is not int or total_call_limit < 1:
        raise ValueError('total_call_limit must be a positive integer')
    if type(retry_reserve_per_arm) is not int or retry_reserve_per_arm < 0:
        raise ValueError('retry_reserve_per_arm must be nonnegative')
    if type(max_transport_retries) is not int or max_transport_retries < 0:
        raise ValueError('max_transport_retries must be nonnegative')
    if type(retrieval_top_n) is not int or not 1 <= retrieval_top_n <= 64:
        raise ValueError('retrieval_top_n must be an integer between 1 and 64')
    if type(retrieval_max_chars) is not int or retrieval_max_chars < 1024:
        raise ValueError('retrieval_max_chars must be an integer >= 1024')
    routing_mode = gaps.normalize_routing_mode(
        routing_mode, evidence_routing=evidence_routing)

    env = os.environ if environ is None else environ
    defaults = base.load_trace_defaults(config_path)
    env_status = base.provider_env_status(env, default_model=defaults['demo_model'])
    task_list = list(tasks_override) if tasks_override is not None else tasks()
    task_by_id = {task['id']: task for task in task_list}
    run_ids = dict(ARM_RUN_IDS)
    if arm_run_ids:
        run_ids.update({arm: str(arm_run_ids[arm]) for arm in ARMS if arm in arm_run_ids})

    repair_cap_per_arm = len(task_list)
    precomputed = _precomputed_budget(
        len(task_list), total_call_limit, repair_cap_per_arm, retry_reserve_per_arm,
    )
    root = Path(store_root) if store_root is not None else DEFAULT_STORE_ROOT
    shared = GlobalAttemptBudget(total_call_limit)
    prior = {}
    stores = {}
    ledgers = {}
    for arm in ARMS:
        store = Store(root / arm)
        ledger = TraceLedger(store)
        counts = ledger.budget_counts(run_ids[arm])
        retry_events = _load_prior_retries(store, run_ids[arm])
        prior[arm] = dict(counts=counts, retries=len(retry_events),
                          total=counts.get('total', 0) + len(retry_events))
        stores[arm] = store
        ledgers[arm] = ledger
    shared.restore({arm: prior[arm]['total'] for arm in ARMS})

    base_summary = dict(
        version=VERSION,
        training_eligible=False,
        date='2026-12-21',
        run_ids=run_ids,
        env=env_status,
        models=dict(
            school=_public_model_name(env, 'school', defaults['demo_model']),
            repair=_public_model_name(env, 'repair', defaults['demo_model']),
        ),
        decoding_params=dict(
            temperature=DEFAULT_TEMPERATURE,
            stream=False,
            response_format={'type': 'json_object'},
            max_tokens=max_output_tokens,
            timeout_seconds=float(timeout_seconds),
            retry_backoff_cap_seconds=retry_backoff_cap_seconds,
            request_top_p='not_sent',
        ),
        rate_limit=dict(
            school_min_interval_seconds=float(min_interval_seconds),
            school_approx_calls_per_minute=(60.0 / min_interval_seconds
                                            if min_interval_seconds > 0 else None),
            max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds,
        ),
        retrieval=dict(top_n=retrieval_top_n, max_chars=retrieval_max_chars,
                       projection_only=True, binding_authorized=False,
                       training_eligible=False),
        precomputed_budget=precomputed,
        task_ids=[task['id'] for task in task_list],
        rotation_order=[
            dict(task_id=task['id'], arm_order=list(ARMS[index % 3:] + ARMS[:index % 3]))
            for index, task in enumerate(task_list)
        ],
    )

    if routing_mode == gaps.ROUTING_MODE_EVIDENCE:
        base_summary['routing_policy'] = dict(
            mode=routing_mode, evidence_gate=True, legacy_mode_preserved=True,
            scoring_truth_in_decisions=False, training_eligible=False)
    if preflight_only:
        arms = {}
        for arm in ARMS:
            arms[arm] = _empty_arm_summary(
                arm, run_ids[arm], prior[arm], stores[arm], ledgers[arm], preflight=True,
            )
        base_summary.update(
            status='PREFLIGHT',
            arms=arms,
            global_budget=shared.snapshot(),
            task_results=[],
            paired=[],
        )
        return base_summary

    if env_status.get('status') != 'READY':
        arms = {}
        for arm in ARMS:
            arms[arm] = _empty_arm_summary(
                arm, run_ids[arm], prior[arm], stores[arm], ledgers[arm], preflight=False,
            )
            arms[arm].update(metrics=None, tasks=[], ledger_calls=[], token_ledger=None,
                             failure_routing=None, call_budget=None)
        base_summary.update(
            status='BLOCKED',
            arms=arms,
            global_budget=shared.snapshot(),
            task_results=[],
            paired=[],
            block_reason=env_status.get('reason') or 'demonstration configuration blocked',
        )
        return base_summary

    school_limiter = RateLimiter(min_interval_seconds, clock=clock, sleep=sleep)
    retrieval_executor = _retrieval_executor()
    contexts = {}
    for arm in ARMS:
        store = stores[arm]
        ledger = ledgers[arm]
        run_id = run_ids[arm]
        retry_tracker = RetryTracker(store, run_id, arm)
        budget = AblationBudget(
            precomputed['per_arm_hard_limit'][arm], arm=arm, shared=shared,
            repair_limit=repair_cap_per_arm,
        )
        budget.restore(prior[arm]['counts'], transport_retries=len(retry_tracker.events))
        producer = AblationRoleProducer(
            environ=env, transport=transport, budget=budget,
            provider_name='university', default_model=defaults['demo_model'],
            timeout_seconds=float(timeout_seconds), max_output_tokens=max_output_tokens,
            rate_limiter=school_limiter, max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds,
            retry_backoff_cap_seconds=retry_backoff_cap_seconds,
            sleep=sleep, store=store, run_id=run_id, arm=arm,
            retry_tracker=retry_tracker,
        )
        repair_producer = AblationRoleProducer(
            environ=env, transport=transport, budget=budget,
            provider_name='deepseek', timeout_seconds=float(timeout_seconds),
            max_output_tokens=max_output_tokens, rate_limiter=None,
            max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds,
            retry_backoff_cap_seconds=retry_backoff_cap_seconds,
            sleep=sleep, store=store, run_id=run_id, arm=arm,
            retry_tracker=retry_tracker,
        )
        adapter = AblationRepairAdapter(
            store, producer, repair_producer=repair_producer,
            allow_synthetic=allow_synthetic_repair, ledger=ledger,
            repair_cap_per_arm=repair_cap_per_arm,
        )
        runtime = layered.LayeredRuntime(
            producer, store=store, repair_adapter=adapter,
            run_id=run_id, ledger=ledger, routing_mode=routing_mode,
        )
        bridge = RepairBridge(store, adapter)
        contexts[arm] = dict(
            arm=arm, run_id=run_id, store=store, ledger=ledger,
            retry_tracker=retry_tracker, budget=budget, producer=producer,
            repair_producer=repair_producer, adapter=adapter,
            runtime=runtime, bridge=bridge, limits=runtime.limits,
            retrieval_executor=retrieval_executor, retrieval_top_n=retrieval_top_n,
            retrieval_max_chars=retrieval_max_chars,
            routing_mode=routing_mode, evidence_index=evidence_index,
        )

    results_by_arm = {arm: [] for arm in ARMS}
    task_map = {}
    global_stopped = False
    for index, task in enumerate(task_list):
        arm_order = ARMS[index % 3:] + ARMS[:index % 3]
        for arm in arm_order:
            ctx = contexts[arm]
            if global_stopped or shared.remaining() <= 0:
                global_stopped = True
                result = _terminal(
                    task, arm, 'BLOCKED', '全局真实调用硬上限已到达，停止发起新调用',
                    reached_layer=None, repair_events=[], first_pass=_new_first_pass(task),
                    post_repair=_new_post_repair(task),
                )
                result = _attach_cost_metrics(result, ctx['ledger'], ctx['producer'], ctx['run_id'])
                result['wall_duration_ms'] = 0
            elif ctx['budget'].remaining() <= 0:
                result = _terminal(
                    task, arm, 'BLOCKED', '本臂调用预算上限已到达，停止发起新调用',
                    reached_layer=None, repair_events=[], first_pass=_new_first_pass(task),
                    post_repair=_new_post_repair(task),
                )
                result = _attach_cost_metrics(result, ctx['ledger'], ctx['producer'], ctx['run_id'])
                result['wall_duration_ms'] = 0
            else:
                try:
                    result = _run_task(ctx, task, limits=ctx['limits'])
                except Exception as error:
                    if type(error).__name__ == 'CallCapReached':
                        global_stopped = shared.remaining() <= 0
                        result = _terminal(
                            task, arm, 'BLOCKED', '调用前达到真实调用上限',
                            reached_layer=None, repair_events=[],
                            first_pass=_new_first_pass(task),
                            post_repair=_new_post_repair(task),
                        )
                        result = _attach_cost_metrics(result, ctx['ledger'], ctx['producer'], ctx['run_id'])
                        result['wall_duration_ms'] = 0
                    else:
                        raise
            results_by_arm[arm].append(result)
            task_map[(task['id'], arm)] = result
        if shared.remaining() <= 0:
            global_stopped = True

    arms_summary = {}
    for arm in ARMS:
        ctx = contexts[arm]
        run_id = run_ids[arm]
        ledger_rows = ctx['ledger'].completed_calls(run_id)
        metrics = _arm_metrics(arm, results_by_arm[arm], ctx['ledger'], ctx['budget'], run_id)
        final_attempts = ctx['budget'].total
        arms_summary[arm] = dict(
            arm=arm, label=ARM_LABELS[arm], run_id=run_id,
            sequence=list(ARM_SEQUENCES[arm]),
            model=ctx['producer'].model,
            repair_model=ctx['repair_producer'].model,
            provider_retries=ctx['producer'].provider_retries,
            rate_limit_retries=ctx['producer'].rate_limit_retries,
            transport_retries_provider=ctx['producer'].transport_retries,
            total_transport_retries=len(ctx['retry_tracker'].events),
            retry_events=copy.deepcopy(ctx['retry_tracker'].events),
            resume=dict(
                prior_http_attempts=prior[arm]['total'],
                prior_ledger_calls=prior[arm]['counts'].get('total', 0),
                prior_transport_retries=prior[arm]['retries'],
                new_http_attempts=final_attempts - prior[arm]['total'],
                total_http_attempts=final_attempts,
                new_ledger_calls=len(ledger_rows) - prior[arm]['counts'].get('total', 0),
                total_ledger_calls=len(ledger_rows),
            ),
            metrics=metrics,
            call_budget=ctx['budget'].snapshot(),
            tasks=results_by_arm[arm],
            ledger_calls=ledger_rows,
            token_ledger=ctx['ledger'].aggregate(run_id),
            failure_routing=ctx['ledger'].route_summary(run_id),
            training_eligible=False,
        )

    paired = []
    for task in task_list:
        row = dict(task_id=task['id'], function=task['function'], arms={})
        for arm in ARMS:
            result = task_map[(task['id'], arm)]
            row['arms'][arm] = dict(
                state=result['state'],
                detail=result['detail'],
                first_pass=copy.deepcopy(result['first_pass']),
                post_repair=copy.deepcopy(result['post_repair']),
                calls=copy.deepcopy(result.get('calls', {})),
                tokens=copy.deepcopy(result.get('tokens', {})),
                ledger_duration_ms=result.get('ledger_duration_ms', 0),
                repair_events=copy.deepcopy(result.get('repair_events', [])),
            )
        paired.append(row)

    actual_ledger = {}
    for arm in ARMS:
        ledger = arms_summary[arm]['token_ledger']
        actual_ledger[arm] = dict(
            original_calls=arms_summary[arm]['metrics']['first_pass']['original_calls'],
            repair_calls=arms_summary[arm]['metrics']['repair']['attempted'],
            ledger_logical_calls=ledger.get('total_calls', 0) if ledger else 0,
            transport_retries=arms_summary[arm]['total_transport_retries'],
            total_http_attempts=arms_summary[arm]['resume']['total_http_attempts'],
            per_arm_hard_limit=precomputed['per_arm_hard_limit'][arm],
            planned_first_pass=precomputed['first_pass_by_arm'][arm],
            planned_repair_cap=precomputed['repair_cap_by_arm'][arm],
        )

    base_summary.update(
        status=_summary_status(contexts, task_map, global_stopped=global_stopped),
        arms=arms_summary,
        global_budget=shared.snapshot(),
        actual_budget=dict(
            arms=actual_ledger,
            global_http_attempts=shared.total,
            global_hard_limit=shared.limit,
            retries_total=sum(len(ctx['retry_tracker'].events) for ctx in contexts.values()),
        ),
        task_results=[task_map[(task['id'], arm)] for task in task_list for arm in ARMS],
        paired=paired,
        stop_reason=('global_hard_limit_reached' if global_stopped else None),
    )
    return base_summary


def _fmt_rate(value):
    return 'N/A' if value is None else f'{value * 100:.1f}%'


def _fmt_int(value):
    return 'N/A' if value is None else str(int(value))


def _paired_primary_cell(row):
    first = row.get('first_pass') or {}
    if not first.get('business_pass') and not first.get('cases_passed'):
        verdict = '失败' if row.get('state') != 'BLOCKED' else '阻塞'
    else:
        verdict = '通过' if first.get('business_pass') else '失败'
    return (f"{verdict}（{first.get('cases_passed', 0)}/{first.get('cases_total', 0)}）"
            f" / E{first.get('schema_errors', 0)}/{first.get('original_calls', 0)}"
            f" / {row.get('state')}")


def _paired_cost_cell(row):
    calls = row.get('calls') or {}
    tokens = row.get('tokens') or {}
    events = row.get('repair_events') or []
    if events:
        repair_text = '→'.join(f"{event.get('source')}:{event.get('status')}"
                               for event in events)
    else:
        repair_text = '无'
    post = (row.get('post_repair') or {}).get('business_pass')
    return (f"{calls.get('original', 0)}+{calls.get('repair', 0)}+{calls.get('transport_retries', 0)}"
            f" / {tokens.get('total', 0)}t（估{tokens.get('estimated_calls', 0)}）"
            f" / {row.get('ledger_duration_ms', 0)}ms / 修复后{'通过' if post else '失败'}"
            f" / {repair_text}")


def _duration_total(arm_summary):
    return sum(int(task.get('ledger_duration_ms') or 0)
               for task in (arm_summary.get('tasks') or []))


def _l2_cost_comment(summary):
    arms = summary.get('arms') or {}
    if not all(arm in arms for arm in ('B', 'C')):
        return '无三臂结果。'
    b = arms['B']
    c = arms['C']
    bm = b['metrics']
    cm = c['metrics']
    bf = bm['first_pass']
    cf = cm['first_pass']
    delta_business = cf['business_passed'] - bf['business_passed']
    delta_cases = cf['assertions_passed'] - bf['assertions_passed']
    delta_calls = ((cf['original_calls'] + cm['repair']['attempted'])
                   - (bf['original_calls'] + bm['repair']['attempted']))
    b_tokens = (b.get('token_ledger') or {}).get('total_tokens', 0)
    c_tokens = (c.get('token_ledger') or {}).get('total_tokens', 0)
    delta_tokens = c_tokens - b_tokens
    b_ms = _duration_total(b)
    c_ms = _duration_total(c)
    delta_ms = c_ms - b_ms
    pieces = [
        f"C 相对 B 的首过业务通过变化 `{delta_business:+d}/6`，首过隐藏断言通过变化 `{delta_cases:+d}`，"
        f"逻辑调用变化 `{delta_calls:+d}`，总 token 变化 `{delta_tokens:+d}`，"
        f"账本耗时变化 `{delta_ms:+d} ms`。",
    ]
    if delta_business > 0:
        pieces.append('在这 6 道描述性样本中，L2 的额外一次调用带来了首过业务通过增益；'
                      '同时必须支付额外调用与 token 成本。')
    elif delta_business == 0:
        pieces.append('在这 6 道样本中，L2 没有提高首过业务通过数；'
                      '若 token/调用增加，则只观察到代价，未观察到语义增益。')
    else:
        pieces.append('在这 6 道样本中，加入 L2 后首过业务通过数下降；'
                      'L2 可能引入语义损失，同时仍支付额外调用与 token 成本。')
    pieces.append('n=6，仅作描述性对照，不作显著性断言；证据不足时按不足记录，不外推为普遍结论。')
    return ''.join(pieces)


def render_report(summary, *, date='2026-12-21'):
    """Render the preflight or completed L2 ablation report."""
    status = summary.get('status', 'UNKNOWN')
    env = summary.get('env') or {}
    env_names = ', '.join((env.get('env_names') or {}).values()) or ', '.join(base.DEMO_ENV_NAMES.values())
    repair_names = ', '.join(((env.get('repair') or {}).get('env_names') or {}).values()) or ', '.join(base.REPAIR_ENV_NAMES.values())
    pre = summary.get('precomputed_budget') or {}
    decoding = summary.get('decoding_params') or {}
    limiter = summary.get('rate_limit') or {}
    lines = [
        '# L2 语义消融 A/B/C 实现与验收报告（df-l2-ablation）',
        '',
        f'- 日期：{date}',
        '- 工单：`df-l2-ablation`',
        f'- 结论先行：**{status}**',
        '- 范围：6 道全新后端函数任务；A 直接生成、B L1→L3、C L1→L2→L3；'
        '同题同隐藏断言同隔离执行方式',
        f'- 示范模型：学校 `UNIVERSITY_*`（实际模型 `{summary.get("models", {}).get("school", "UNKNOWN")}`，'
        f'默认 `{env.get("default_model", base.DEFAULT_DEMO_MODEL)}`）；报告只引用环境变量名 `{env_names}`；'
        f'DeepSeek 仅用于修复，环境变量名 `{repair_names}`；密钥与端点值只在进程内用于请求，不打印、不落盘、不进报告',
        f'- 解码参数：temperature=`{decoding.get("temperature")}`，stream=`{decoding.get("stream")}`，'
        f'response_format=`{decoding.get("response_format")}`，max_tokens=`{decoding.get("max_tokens")}`，'
        f'timeout=`{decoding.get("timeout_seconds")}` 秒；三臂一致',
        f'- 限速：学校通道最小请求间隔 `{limiter.get("school_min_interval_seconds")}` 秒'
        f'（约 `{round(limiter.get("school_approx_calls_per_minute") or 0, 1)}` 次/分钟）；单并发；'
        f'传输/429 重试每次计 1 次真实调用',
        '- 训练资格：所有记录保持 `training_eligible=false`；正式导出关闭',
        f'- run_id：A `{summary.get("run_ids", {}).get("A")}`，'
        f'B `{summary.get("run_ids", {}).get("B")}`，'
        f'C `{summary.get("run_ids", {}).get("C")}`；每臂独立持久化 Store',
    ]
    if status == 'BLOCKED':
        lines.append(f'- 阻塞原因：{summary.get("block_reason") or env.get("reason") or "配置阻塞"}')
    if summary.get('stop_reason'):
        lines.append(f'- 提前停止：`{summary.get("stop_reason")}`')

    lines.extend([
        '',
        '## 预算预计算与实际账本',
        '',
        f"- 题目数：`{pre.get('task_count')}`；首过 Qwen 计划："
        f"A `{pre.get('first_pass_by_arm', {}).get('A')}`、"
        f"B `{pre.get('first_pass_by_arm', {}).get('B')}`、"
        f"C `{pre.get('first_pass_by_arm', {}).get('C')}`，合计 `{pre.get('first_pass_total')}`。",
        f"- 修复口径：每题每臂至多一次；每臂修复上限 `{pre.get('repair_cap_by_arm')}`，"
        f"总修复上限 `{pre.get('repair_cap_total')}`（仅 DeepSeek）。",
        f"- 硬上限：计划逻辑调用 `{pre.get('planned_logical_total')}`；每臂另留 "
        f"`{pre.get('transport_retry_reserve_total')}` 次重试储备；"
        f"每臂硬上限 `{pre.get('per_arm_hard_limit')}`；全局真实调用硬上限 "
        f"`{pre.get('total_call_hard_limit')}`（含传输/429 重试）。",
        f"- 口径：{pre.get('cap_semantics')}",
    ])
    arms = summary.get('arms') or {}
    if status == 'PREFLIGHT':
        lines.extend([
            '',
            '### 真实调用前预检账本（尚未发起真实调用）',
            '',
            '| 臂 | run_id | 预检逻辑调用 | 预检传输/429 重试 | 预算硬上限 |',
            '| --- | --- | --- | --- | --- |',
        ])
        for arm in ARMS:
            row = arms.get(arm) or {}
            resume = row.get('resume') or {}
            lines.append(
                f"| {arm} | `{row.get('run_id')}` | {resume.get('prior_ledger_calls', 0)} | "
                f"{resume.get('prior_transport_retries', 0)} | "
                f"{pre.get('per_arm_hard_limit', {}).get(arm)} |"
            )
        lines.extend(['', '`PREFLIGHT`：真实调用 0；本表为真实调用前的预算预计算与账本核对。'])
        return '\n'.join(lines) + '\n'

    actual = summary.get('actual_budget') or {}
    actual_arms = actual.get('arms') or {}
    lines.extend([
        '',
        '### 预计算 vs 实际',
        '',
        '| 臂 | 首过计划 | 首过实际原调用 | 修复上限 | 修复实际 | 账本逻辑调用 | 传输/429 重试 | 总 HTTP 尝试 | 每臂硬上限 |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- |',
    ])
    for arm in ARMS:
        row = actual_arms.get(arm) or {}
        lines.append(
            f"| {arm} | {row.get('planned_first_pass', 'N/A')} | "
            f"{row.get('original_calls', 'N/A')} | {row.get('planned_repair_cap', 'N/A')} | "
            f"{row.get('repair_calls', 'N/A')} | {row.get('ledger_logical_calls', 'N/A')} | "
            f"{row.get('transport_retries', 'N/A')} | {row.get('total_http_attempts', 'N/A')} | "
            f"{row.get('per_arm_hard_limit', 'N/A')} |"
        )
    lines.append(
        f"| **合计** | {pre.get('first_pass_total', 'N/A')} | "
        f"{sum((actual_arms.get(arm) or {}).get('original_calls', 0) for arm in ARMS)} | "
        f"{pre.get('repair_cap_total', 'N/A')} | "
        f"{sum((actual_arms.get(arm) or {}).get('repair_calls', 0) for arm in ARMS)} | "
        f"{sum((actual_arms.get(arm) or {}).get('ledger_logical_calls', 0) for arm in ARMS)} | "
        f"{actual.get('retries_total', 0)} | {actual.get('global_http_attempts', 0)} | "
        f"全局 `{actual.get('global_hard_limit', pre.get('total_call_hard_limit'))}` |"
    )
    if summary.get('resume') or any((arms.get(arm) or {}).get('resume', {}).get('prior_http_attempts', 0)
                                     for arm in ARMS):
        lines.append('')
        for arm in ARMS:
            resume = (arms.get(arm) or {}).get('resume') or {}
            if resume.get('prior_http_attempts', 0):
                lines.append(
                    f"- 续跑臂 {arm}：账本已有 `{resume.get('prior_ledger_calls', 0)}` 次逻辑调用/"
                    f"`{resume.get('prior_transport_retries', 0)}` 次重试；本次新发 HTTP "
                    f"`{resume.get('new_http_attempts', 0)}` 次，累计 "
                    f"`{resume.get('total_http_attempts', 0)}` 次（已完成的调用从账本重放，不重发）。"
                )

    if status != 'BLOCKED':
        lines.extend([
            '',
            '## 主/次指标（三臂并列）',
            '',
            '| 指标 | A 直接生成 | B L1→L3 | C L1→L2→L3 |',
            '| --- | --- | --- | --- |',
        ])
        def mcell(arm, getter):
            arm_row = arms.get(arm) or {}
            return getter((arm_row.get('metrics') or {}))

        lines.append('| 主：首过业务通过率（题级） | ' + ' | '.join(
            f"{mcell(arm, lambda m: (m.get('first_pass') or {}).get('business_passed', 0))}/6 "
            f"（{_fmt_rate(mcell(arm, lambda m: (m.get('first_pass') or {}).get('business_rate')))}）"
            for arm in ARMS) + ' |')
        lines.append('| 主：首过隐藏断言通过数 | ' + ' | '.join(
            f"{(arms.get(arm, {}).get('metrics') or {}).get('first_pass', {}).get('assertions_passed', 0)}"
            f"/{(arms.get(arm, {}).get('metrics') or {}).get('first_pass', {}).get('assertions_total', 0)}"
            for arm in ARMS) + ' |')
        lines.append('| 主：SchemaError 率（按调用） | ' + ' | '.join(
            f"{(arms.get(arm, {}).get('metrics') or {}).get('first_pass', {}).get('schema_errors', 0)}"
            f"/{(arms.get(arm, {}).get('metrics') or {}).get('first_pass', {}).get('original_calls', 0)}"
            f"（{_fmt_rate((arms.get(arm, {}).get('metrics') or {}).get('first_pass', {}).get('schema_error_rate_by_call'))}）"
            for arm in ARMS) + ' |')
        lines.append('| 主：SchemaError 率（按题） | ' + ' | '.join(
            f"{(arms.get(arm, {}).get('metrics') or {}).get('first_pass', {}).get('schema_error_tasks', 0)}/6"
            f"（{_fmt_rate((arms.get(arm, {}).get('metrics') or {}).get('first_pass', {}).get('schema_error_rate_by_task'))}）"
            for arm in ARMS) + ' |')
        lines.append('| 次：修复后业务通过率（题级） | ' + ' | '.join(
            f"{(arms.get(arm, {}).get('metrics') or {}).get('post_repair', {}).get('business_passed', 0)}/6"
            f"（{_fmt_rate((arms.get(arm, {}).get('metrics') or {}).get('post_repair', {}).get('business_rate'))}）"
            for arm in ARMS) + ' |')
        lines.append('| 次：修复尝试/复验通过（复验率） | ' + ' | '.join(
            f"{(arms.get(arm, {}).get('metrics') or {}).get('repair', {}).get('passed', 0)}"
            f"/{(arms.get(arm, {}).get('metrics') or {}).get('repair', {}).get('attempted', 0)}"
            f"（{_fmt_rate((arms.get(arm, {}).get('metrics') or {}).get('repair', {}).get('revalidation_rate'))}）"
            for arm in ARMS) + ' |')
        lines.append('| 成本：账本逻辑调用/总 token | ' + ' | '.join(
            f"{(arms.get(arm, {}).get('token_ledger') or {}).get('total_calls', 0)} 次 / "
            f"{(arms.get(arm, {}).get('token_ledger') or {}).get('total_tokens', 0)} tokens"
            for arm in ARMS) + ' |')
        lines.append('| 成本：传输/429 重试 / 账本耗时 | ' + ' | '.join(
            f"{(arms.get(arm, {}) or {}).get('total_transport_retries', 0)} 次 / "
            f"{_duration_total(arms.get(arm, {}))} ms"
            for arm in ARMS) + ' |')
        lines.extend([
            '',
            '> 主指标口径（修复前首过）：业务通过仅计“未使用任何修复”的原调用路径最终 L3 编辑通过全部隐藏断言；'
            'SchemaError 按原调用（`call_kind=original`）计数，按题为至少出现一次原调用 SchemaError 的题数/6；'
            '隐藏断言分母为 6 题全部隐藏用例。次指标（修复后）统计每题每臂至多一次 DeepSeek 修复后的业务通过率'
            '与修复复验率（复验通过数/实际修复尝试数）。n=6 仅作描述性对照。',
        ])

        lines.extend([
            '',
            '## 逐题配对表（同题三臂并列）',
            '',
            '### 主指标（首过）',
            '',
            '| 题目 | A 直接生成：结果/断言/SchemaErr/状态 | B L1→L3 | C L1→L2→L3 |',
            '| --- | --- | --- | --- |',
        ])
        for row in summary.get('paired') or []:
            arm_cells = [_paired_primary_cell((row.get('arms') or {}).get(arm) or {}) for arm in ARMS]
            lines.append(f"| `{row.get('task_id')}` | " + ' | '.join(arm_cells) + ' |')
        lines.extend([
            '',
            '### 次指标与成本（原+修+重试 / tokens / 账本耗时 / 修复后 / 修复）',
            '',
            '| 题目 | A 直接生成 | B L1→L3 | C L1→L2→L3 |',
            '| --- | --- | --- | --- |',
        ])
        for row in summary.get('paired') or []:
            arm_cells = [_paired_cost_cell((row.get('arms') or {}).get(arm) or {}) for arm in ARMS]
            lines.append(f"| `{row.get('task_id')}` | " + ' | '.join(arm_cells) + ' |')

        lines.extend([
            '',
            '## L2 增益与代价（C 相对 B）',
            '',
            _l2_cost_comment(summary),
            '',
            '## 调用与 Token 账本',
            '',
        ])
        for arm in ARMS:
            ledger = (arms.get(arm) or {}).get('token_ledger') or {}
            lines.append(
                f"- **{arm}**：逻辑调用 `{ledger.get('total_calls', 0)}` 次；"
                f"prompt `{ledger.get('prompt_tokens', 0)}` / completion `{ledger.get('completion_tokens', 0)}` / "
                f"total `{ledger.get('total_tokens', 0)}` tokens；估算调用 `{ledger.get('estimated_calls', 0)}` 次；"
                f"按模型 `{dict(sorted((ledger.get('by_model') or {}).items()))}`；"
                f"按层 `{dict(sorted((ledger.get('by_layer') or {}).items()))}`；"
                f"按调用类型 `{dict(sorted((ledger.get('by_call_kind') or {}).items()))}`。"
            )
        lines.extend(['', '## 失败类别与修复路由', ''])
        for arm in ARMS:
            routing = (arms.get(arm) or {}).get('failure_routing') or {}
            lines.append(
                f"- **{arm}**：路由 `{routing.get('total', 0)}` 条；修复尝试 `{routing.get('repair_attempts', 0)}` 次；"
                f"不允许修复 `{routing.get('repair_not_allowed', 0)}` 条；"
                f"类别 `{dict(sorted((routing.get('by_category') or {}).items()))}`；"
                f"路由 `{dict(sorted((routing.get('by_route') or {}).items()))}`。"
            )

    lines.extend([
        '',
        '## 隔离、口径与边界',
        '',
        '- 任务定义与隐藏断言位于 `data_factory/l2_ablation.py::ablation_tasks`；隐藏断言仅在 '
        '`data_factory/layered_contrast_expand.py::HiddenAssertionRunner` / `_run_hidden_cases` 的临时目录 '
        '`python -I` 子进程中执行，使用清洁环境与超时，不向 projection、prompt、修复包或本报告泄露断言期望值。',
        '- A 臂只调用一次 L3-schema 编辑；B 臂调用 L1 与 L3（把已验证 L1 输出作为数据嵌入 L3 projection，跳过 L2）；'
        'C 臂走 `L1→L2→L3` 的 `runtime.handoff` 结构化消息。三臂使用同一 L3 response schema 与同一 Validator、'
        '同一隐藏断言、同一隔离执行边界。',
        '- 修复严格四路：SchemaError → DeepSeek 修复一次后原 Validator 复验；业务失败 → DeepSeek 修复一次后原隐藏断言复验；'
        'UNKNOWN/NEED_CONTEXT → 上行不修复；环境/基础设施错误 → 单独归类不修复。每题每臂最多一次修复调用，'
        '原始与修复调用由 `TraceLedger` 的 `call_kind` 与路由记录区分。',
        '- 调用顺序按题轮换（A/B/C、B/C/A、C/A/B 循环），单并发；学校通道每个请求间隔受限速器约束；'
        '429/传输重试均在预算内计数，已在完成的调用通过账本重放、不重发。',
        '- 未修改冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / Validator / coverage 口径；不启用付费 API；'
        '不开始正式训练导出；不改写 `docs/ARA-R-proposal-20261217.md`；不提交、不推送。',
    ])
    return '\n'.join(lines) + '\n'


def write_report(summary, path=None, *, date='2026-12-21'):
    target = DEFAULT_REPORT_PATH if path is None else Path(path)
    if not target.is_absolute():
        target = ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_report(summary, date=date), encoding='utf-8')
    return target


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("l2_ablation", argv)
    parser = argparse.ArgumentParser(
        description='Run the L2 semantic ablation A/B/C. School UNIVERSITY_* is first-pass; '
                    'DeepSeek is repair-only; secrets are never read or printed.'
    )
    parser.add_argument('--live', action='store_true',
                        help='issue real model calls (otherwise print a dry-run plan)')
    parser.add_argument('--preflight', action='store_true',
                        help='check ledgers and print/write the budget precomputation without calls')
    parser.add_argument('--store-root', type=str, default=None,
                        help='root directory for the three persistent arm Stores')
    parser.add_argument('--report', type=str, default=None,
                        help='Markdown report path (default: reports/data_factory/L2_ABLATION_20261221.md)')
    parser.add_argument('--config', type=str, default=None,
                        help='optional config path for default model/store')
    parser.add_argument('--max-output-tokens', type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    parser.add_argument('--timeout-seconds', type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument('--min-interval-seconds', type=float, default=DEFAULT_MIN_INTERVAL_SECONDS)
    parser.add_argument('--total-call-limit', type=int, default=DEFAULT_TOTAL_CALL_LIMIT)
    parser.add_argument('--max-transport-retries', type=int, default=DEFAULT_MAX_TRANSPORT_RETRIES)
    parser.add_argument('--transport-backoff-seconds', type=float,
                        default=DEFAULT_TRANSPORT_BACKOFF_SECONDS)
    parser.add_argument('--rate-limit-backoff-seconds', type=float,
                        default=DEFAULT_RATE_LIMIT_BACKOFF_SECONDS)
    parser.add_argument('--retry-backoff-cap-seconds', type=float,
                        default=DEFAULT_RETRY_BACKOFF_CAP_SECONDS)
    parser.add_argument('--retry-reserve-per-arm', type=int, default=2)
    args = parser.parse_args(argv)
    if not args.live and not args.preflight:
        defaults = base.load_trace_defaults(args.config)
        env = os.environ
        print(canonical(dict(
            version=VERSION, status='DRY_RUN', training_eligible=False,
            env=base.provider_env_status(env, default_model=defaults['demo_model']),
            precomputed_budget=_precomputed_budget(
                len(tasks()), args.total_call_limit, len(tasks()), args.retry_reserve_per_arm,
            ),
            instruction='pass --preflight to audit ledgers or --live to issue real calls',
        )))
        return 0
    try:
        summary = run_ablation(
            store_root=args.store_root, config_path=args.config,
            max_output_tokens=args.max_output_tokens,
            timeout_seconds=args.timeout_seconds,
            min_interval_seconds=args.min_interval_seconds,
            total_call_limit=args.total_call_limit,
            retry_reserve_per_arm=args.retry_reserve_per_arm,
            max_transport_retries=args.max_transport_retries,
            transport_backoff_seconds=args.transport_backoff_seconds,
            rate_limit_backoff_seconds=args.rate_limit_backoff_seconds,
            retry_backoff_cap_seconds=args.retry_backoff_cap_seconds,
            preflight_only=args.preflight and not args.live,
        )
    except Exception as error:
        print(canonical(dict(version=VERSION, status='ERROR', training_eligible=False,
                             error_type=type(error).__name__)))
        return 1
    if args.report:
        write_report(summary, path=args.report)
    print(canonical(summary))
    if summary.get('status') == 'BLOCKED':
        return 2
    if args.live and summary.get('status') != 'COMPLETED':
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("l2_ablation")
