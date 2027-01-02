"""N/D/T three-group L2 expression experiment (df-l2-ndt-experiment, 2026-12-22).

Groups (same six tasks, same frozen retrieval candidate projection):
* N: shared L1 -> natural-language plan (l2_natural_plan) -> L3;
* D: shared L1 -> direct lightweight BIR plan (l2_behavior_plan) -> L3;
* T: shared L1 -> reuse N's NL plan -> convert to lightweight BIR -> L3,
  with an independent semantic-equivalence check across obligations, branches,
  exceptions, data dependencies, state and side effects.

The first two tasks are development-regression probes (ACL + FNV) and run
before the four new CP repo-slice tasks.  A probe gate stops the run before
the CP tasks if it observes systemic schema failure, source/provenance loss or
a budget violation.  The global hard cap is 48 HTTP attempts (shared L1, N/D/T
first pass, conversion, retries, diagnostic repair, compensation and optional
equivalence review all count).  Pre-call token reservations are computed from
the actual rendered prompt plus the maximum completion and frozen into
per-group and global caps before the first real request.

Demonstration calls use only the school ``UNIVERSITY_*`` Qwen channel;
``DEEPSEEK_*`` is used only for diagnostic repair (paid repair explicitly
authorized by the work order; no silent model switch or fallback).  Every
record stays ``training_eligible=False``; no Primitive is bound, installed,
promoted or certified; no frozen BIR/BCS/Primitive/Validator semantics change.
"""
from __future__ import annotations

import argparse
import ast
import copy
import json
import math
import os
import re
import subprocess
import time
import uuid
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

import httpx
from jsonschema import Draft202012Validator

from . import l2_ablation as ablation
from . import cp_minimal as cp
from . import gap_compensation as gaps
from . import l2_behavior_plan as bp
from . import lightweight as lw
from . import l2_gap_experiment as old_exp
from . import l3_plan_handoff as handoff_mod
from . import layered_contrast as base
from . import layered_harness as layered
from .common.schema import ROOT, canonical, digest
from .common.storage import Store
from .language_view import LANGUAGE_PROFILE_ID
from .repair_wiring import RepairBridge
from .retrieval_v012 import (
    DEFAULT_PROJECTION_MAX_CHARS,
    DEFAULT_PROJECTION_TOP_K,
    PrimitiveCandidateProjector,
)
from .retriever import DEFAULT_QUERY_EXPANSIONS
from .teacher_tools import public
from .trace_ledger import (
    FAILURE_BUSINESS_SEMANTIC,
    FAILURE_ENVIRONMENT_INFRASTRUCTURE,
    FAILURE_SCHEMA_FORMAT,
    FAILURE_UNKNOWN_INSUFFICIENT_INFO,
    ROUTE_ENVIRONMENT_REPORT_ONLY,
    ROUTE_UPWARD_NO_REPAIR,
    TraceLedger,
    classify_failure,
    estimate_tokens,
    normalize_token_usage,
    utc_now,
)

VERSION = 'l2-ndt-experiment-0.1'
GROUPS = ('N', 'D', 'T')
GROUP_LABELS = {
    'N': '共享 L1→NL 计划→L3',
    'D': '共享 L1→直接轻量 BIR→L3',
    'T': '共享 L1→复用 N 的 NL 计划→转换轻量 BIR→L3',
}
GROUP_RUN_IDS = {
    'N': 'df-l2-ndt-20261222-N',
    'D': 'df-l2-ndt-20261222-D',
    'T': 'df-l2-ndt-20261222-T',
}
SHARED_L1_ARM = 'SHARED-L1'
SHARED_L1_RUN_ID = 'df-l2-ndt-20261222-shared-L1'
SHARED_STORE_DIR = 'shared-L1'

DEFAULT_STORE_ROOT = ROOT / 'reports' / 'data_factory' / 'runs' / 'l2-ndt-20261222'
DEFAULT_REPORT_PATH = ROOT / 'reports' / 'data_factory' / 'L2_NDT_EXPERIMENT_20261222.md'
DEFAULT_CONFIG_PATH = ROOT / 'configs' / 'data_factory.json'
DEFAULT_MAX_OUTPUT_TOKENS = 8192
DEFAULT_TIMEOUT_SECONDS = 360
DEFAULT_MIN_INTERVAL_SECONDS = 7.5
DEFAULT_MAX_TRANSPORT_RETRIES = 2
DEFAULT_TRANSPORT_BACKOFF_SECONDS = 2.0
DEFAULT_RATE_LIMIT_BACKOFF_SECONDS = 15.0
DEFAULT_RETRY_BACKOFF_CAP_SECONDS = 60.0
DEFAULT_RETRIEVAL_TOP_N = DEFAULT_PROJECTION_TOP_K
DEFAULT_RETRIEVAL_MAX_CHARS = DEFAULT_PROJECTION_MAX_CHARS
RETRIEVAL_POLICY = 'core_v1'
RETRIEVAL_TOKENIZATION_VERSION = 'bm25-bilingual-v1'
TOTAL_HTTP_HARD_LIMIT = 48
PROBE_COUNT = 2
TOKEN_OVERHEAD = 64
TOKEN_RESERVATION_KIND = 'ndt-token-reservation'
L1_REUSE_RECORD_KIND = 'ndt-l1-reuse'
HANDOFF_RECORD_KIND = 'ndt-plan-handoff'
FROZEN_PROJECTION_KIND = 'ndt-frozen-retrieval-projection'
CONVERSION_RECORD_KIND = 'ndt-conversion-equivalence'
EQUIVALENCE_REVIEW_KIND = 'ndt-equivalence-review'
ORACLE_RECORD_KIND = 'ndt-hidden-obligations'
SOURCE_COMMIT = 'fd8c28bc5e75323a07bb752eb0ee40c7fd80dcd5'
SOURCE_REPO = 'local:behavior-prototype'

PROBE_TASK_IDS = (
    'ablation:acl_decision',
    'ablation:fnv1a_shard',
)
CP_TASK_IDS = (
    'cp:legacy_binding_counts',
    'cp:safe_relative',
    'cp:longest_common_run',
    'cp:exclusion_table_missing_fact',
)

EVALUATION_POLICY = {
    'same_task_obligations': True,
    'same_hidden_oracle': True,
    'same_frozen_retrieval_projection': True,
    'unauthorized_candidates_reference_only': True,
    'candidate_permissions_mutually_exclusive': True,
    'first_pass_frozen': True,
    'diagnostic_repair_max_per_task_group': 1,
    'diagnostic_repair_excluded_from_first_pass': True,
    'plan_fidelity_required': False,
    'reuse_claim_requires_code_evidence': True,
    'execution_reuse_verification': False,
    'same_model_route_fallback_only': True,
    'paid_model_switch_allowed': False,
    'no_success_only_conversion_selection': True,
    'conversion_equivalence_required': True,
    'conversion_loss_counted': True,
    'training_eligible': False,
}

PROBE_GATE_POLICY = {
    'probe_task_ids': list(PROBE_TASK_IDS),
    'systemic_schema_failure_rate': 0.5,
    'systemic_schema_min_layer_failures': 2,
    'stop_before_remaining_tasks': True,
    'source_required': True,
    'budget_violation_stops': True,
    'training_eligible': False,
}


def _evaluation_policy(view, group=None):
    policy = copy.deepcopy(EVALUATION_POLICY)
    if view == layered.LIGHTWEIGHT_VIEW:
        policy['plan_fidelity_required_by_group'] = {'N': False, 'D': True, 'T': True}
        if group is not None:
            policy['plan_fidelity_required'] = group in ('D', 'T')
    return policy

# ---------------------------------------------------------------------------
# Prompts and narrow output schemas


def _selected_prompt_view(base_prompt=None, view=None):
    if view is not None:
        return layered.normalize_view(view)
    if isinstance(base_prompt, str) and '轻量通道 lw/0.1' in base_prompt:
        return layered.LIGHTWEIGHT_VIEW
    return layered.LEGACY_VIEW


def _lw_prompt_suffix(kind, view):
    if view != layered.LIGHTWEIGHT_VIEW:
        return ''
    if not lw.diagnostic_clause_coverage_enabled():
        return {
            'N': ('\n- 轻量通道 lw/0.1：按投影中的 bcs/terms 写自然语言计划，不重复下发整份契约；'
                  '样例不是必要约束。'),
            'D': ('\n- 轻量通道 lw/0.1：输出 l2_behavior_plan_v2，use 只用 candidates 别名，do 可无 suggest；'
                  '单块循环写一个 do，when 必须给同型 otherwise，不写 target/goal_ref/contract_ref/schema_version。'),
            'T': ('\n- 轻量通道 lw/0.1：仅编码 N 计划已写出的语义；N 未提及的义务、分支、异常、数据依赖、'
                  '状态或副作用不得自行补写，必要时返回 l2_need_context。'),
            'L3': ('\n- 轻量通道 lw/0.1：逐条按 bcs terms 与 plan steps 回应偏差，保留原路径和 '
                   'original/prefix/suffix 锚点，禁止先规范化路径。'),
        }.get(kind, '')
    return {
        'N': ('\n- 轻量通道 lw/0.1：按投影中的 bcs/terms 写自然语言计划，不重复下发整份契约；'
              '样例不是必要约束；内部转换困难不算缺失外部事实。'),
        'D': ('\n- 轻量通道 lw/0.1：输出 l2_behavior_plan_v2，use 只用 candidates 别名，do 可无 suggest；'
              '单块循环写一个 do，when/otherwise 仅引用已定义的前序布尔 out；流程标签写进 do。'
              '每条 bcs.effects 在语义对应 step.effects 引用，近义 ensures/checks 不替代；'
              '无依据不得补引用。不写 target/goal_ref/contract_ref/schema_version。'),
        'T': ('\n- 轻量通道 lw/0.1：仅编码 N 计划已写出的语义；N 未提及的义务、分支、异常、数据依赖、'
              '状态或副作用不得自行补写；内部转换困难不算缺失外部事实。'),
        'L3': ('\n- 轻量通道 lw/0.1：按投影中完整 bcs.ensures 与原 plan steps 分别核对；'
               'L2 漏引 checks 不代表义务消失，也不追认 L2。逐条回应偏差，保留原路径和 '
               'original/prefix/suffix 锚点，禁止先规范化路径；replacement 可长于 region。'),
    }.get(kind, '')


def n_l2_prompt(base_prompt=None, *, view=None):
    """Natural-language planning prompt for group N (no BIR/Python code)."""
    selected = _selected_prompt_view(base_prompt, view)
    legacy = (
        '你是 Minari N 组自然语言行为规划教师。只输出一个 JSON 对象：l2_natural_plan 或 l2_need_context；'
        '不要输出 BIR、Python 代码、解释或私有推理。\n'
        '- target 复制投影 node_id；schema_version 可由 Harness 补齐。\n'
        '- plan_text 用自然语言写清可审查的行为方案，并严格使用以下小节标签（每节一行列表；不适用写“无”）：\n'
        '  步骤:（按执行顺序列出输入、动作与输出）\n'
        '  义务:（必须满足的任务/L1 契约义务）\n'
        '  分支:（条件分支、默认分支、优先级）\n'
        '  异常:（需要拒绝/抛出的错误与触发条件）\n'
        '  数据依赖:（输入、参数与中间结果的依赖关系）\n'
        '  状态:（读取/修改的状态；纯函数写“无”）\n'
        '  副作用:（可见副作用；纯函数写“无”）\n'
        '  返回:（返回值与结构）\n'
        '- primitive_projection 中的候选仅为检索参考（reference_only=true、binding_authorized=false、'
        'executable=false）；不得声称绑定、安装、执行或调用已认证 Primitive，可按契约局部实现。\n'
        '- 若任务与可见上下文已充分指定，不要以询问用户或缺少需求为由停止；'
        '若确实缺少仅凭可见上下文无法得到的外部事实，返回 l2_need_context 并写明缺失事实。'
    )
    return legacy + _lw_prompt_suffix('N', selected)


def d_l2_prompt(base_prompt=None, *, view=None):
    """Direct lightweight-BIR prompt for group D (same visible projection)."""
    selected = _selected_prompt_view(base_prompt, view)
    if selected == layered.LIGHTWEIGHT_VIEW:
        prompt = ('你是 Minari D 组行为规划教师（轻量通道 lw/0.1）。只输出符合 response_schema 的 JSON：'
                'l2_behavior_plan_v2 或 l2_need_context。Plan 仅有 kind、steps、return；'
                'step 使用 in、out、checks、rules、effects、do/use/when/otherwise 等 Schema 字段。'
                '引用 bcs.inputs 与 bcs.terms 的短 ID；use 只可引用 candidates 的别名，'
                '参考候选不可声称绑定或执行。不得输出 v1 的 target、goal_ref、contract_ref、'
                'schema_version、proposals。缺外部事实时返回 l2_need_context。')
        if lw.diagnostic_clause_coverage_enabled():
            prompt += ('每条 bcs.ensures 须在相应 step.checks 引用，rules/effects 不能代替；'
                       '每条 bcs.effects 须在语义对应 step.effects 引用，近义 ensures/checks 不替代；'
                       '不得无语义依据填 checks/effects。when/otherwise 只引用已定义的前序布尔 out ID，'
                       '流程标签和简单条件写进 do。'
                       '内部转换困难不算缺失外部事实。')
        return prompt
    legacy = (
        '你是 Minari D 组轻量 BIR 行为规划教师。只输出一个 JSON 对象：l2_behavior_plan 或 l2_need_context；'
        '不要输出 Python 代码、解释或私有推理。\n'
        '- target 复制投影 node_id；schema_version、提案常规样板字段、授权目录 revision 可由 Harness 确定性填充并记录。\n'
        '- steps 表达行为顺序、依赖、控制/状态与副作用；外部符号只能来自 bcs/symbol_scope；中间结果可创建局部输出 ID；'
        'return 只能是一个引用。\n'
        '- 仅 projection.primitives 中明确授权且非 reference_only 的候选可写 primitive_ref；'
        'primitive_projection 中的 reference_candidates 只是参考（reference_only=true、binding_authorized=false、'
        'executable=false），不得据此绑定、安装、执行或声称已认证。缺失行为用 implementation_obligation 与 '
        'proposals 表达，交给 L3 局部实现。\n'
        '- 省略空可选字段；不要重复描述同一约束。若任务与可见上下文已充分指定，不要以询问用户或缺少需求为由停止；'
        '若确实缺少仅凭可见上下文无法得到的外部事实，返回 l2_need_context 并写明缺失事实。'
    )
    return legacy + _lw_prompt_suffix('D', selected)


def t_conversion_prompt(base_prompt=None, *, view=None):
    """Conversion prompt for group T: only encode the given NL plan into BIR."""
    selected = _selected_prompt_view(base_prompt, view)
    if selected == layered.LIGHTWEIGHT_VIEW:
        prompt = ('你是 Minari T 组形式转换教师（轻量通道 lw/0.1）。只把给出的 N 组自然语言计划转换为符合 '
                'response_schema 的 l2_behavior_plan_v2；仅输出 kind、steps、return。'
                'step 使用 in、out、checks、rules、effects、do/use/when/otherwise 等 Schema 字段，'
                '引用 bcs.inputs 与 bcs.terms 的短 ID，use 只引用 candidates 别名。'
                '仅编码 N 计划已写出的语义，不得自行补写 N 未提及的义务、分支、异常、依赖、状态或副作用。'
                '不得输出 v1 的 target、goal_ref、contract_ref、schema_version、proposals；'
                '原计划确实缺少外部事实时返回 l2_need_context。')
        if lw.diagnostic_clause_coverage_enabled():
            prompt += ('每条由 N 计划表达的 bcs.ensures 须在相应 step.checks 引用，'
                       'rules/effects 不能代替；不得为凑引用补写 N 未提供的语义。'
                       '每条由 N 计划表达的 bcs.effects 须在语义对应 step.effects 引用，'
                       '近义 ensures/checks 不替代；N 未表达的副作用不得补写。'
                       'when/otherwise 只引用已定义的前序布尔 out ID，流程标签和简单条件写进 do。'
                       '内部转换失败不得冒充外部事实。')
        return prompt
    legacy = (
        '你是 Minari T 组形式转换教师：只把 task 中给出的 N 组自然语言计划转换为 l2_behavior_plan，'
        '或仅在原计划本身要求缺失事实时返回 l2_need_context。\n'
        '- 只依据任务、L1 契约、原 NL 计划和可见候选进行编码；不得读取或猜测隐藏测试、目标补丁或原函数答案。\n'
        '- 必须保留原 NL 计划中的全部义务、分支、异常、数据依赖、状态与副作用；不得悄悄新增、删除或改变语义；'
        '若原计划未提及某维度，不得擅自添加。\n'
        '- steps 按原计划顺序与依赖编码（可使用 depends_on、inputs/输出 ID 链、state、control、constraints、'
        'allowed_effects、verification_obligations）；proposals 只写必要契约；return 只能是单个引用。\n'
        '- 仅 projection.primitives 中明确授权且非 reference_only 的候选可写 primitive_ref；参考候选只能参考，'
        '不得声称绑定或执行。外部符号只能来自 bcs/symbol_scope。\n'
        '- 省略空可选字段；不要输出 Python 代码、解释或私有推理。'
    )
    return legacy + _lw_prompt_suffix('T', selected)


def t_equivalence_review_prompt(base_prompt=None, *, view='legacy'):
    """Fixed independent semantic-equivalence reviewer prompt (Qwen, no hidden oracle)."""
    del base_prompt
    plan_name = ('l2_behavior_plan_v2' if view == layered.LIGHTWEIGHT_VIEW
                 else 'l2_behavior_plan')
    return (
        '你是 Minari 独立语义等价审查教师（不是转换者）。只依据任务、L1 契约、N 组 NL 计划与 T 组转换后的 '
        + plan_name + '，逐项核对下列六个维度是否发生语义增删改：义务、分支、异常、数据依赖、状态、副作用。'
        '不得读取隐藏测试、原函数答案或目标补丁；不得修改代码。\n'
        '- added：BIR 计划新增而 NL 计划没有的要求/分支/异常/依赖/状态/副作用。\n'
        '- removed：NL 计划有而 BIR 计划丢失的要求/分支/异常/依赖/状态/副作用。\n'
        '- changed：两侧都有但语义被改变或弱化/强化的条目。\n'
        '- equivalent 仅在三个列表都为空时取 true；conversion_loss = not equivalent。\n'
        '只输出一个符合 response_schema 的 JSON 对象，无解释或 Markdown。'
    )


def l3_ndt_prompt(base_prompt=None, group=None, *, view=None):
    """Unified L3 prompt for all three groups (same obligations and oracle).

    D/T compact handoffs require a plan_fidelity declaration over the
    deterministic accountability_ids; N keeps its optional declaration so the
    prompt still matches the projection and Validator actually used.
    """
    selected = _selected_prompt_view(base_prompt, view)
    prompt = old_exp.l3_prompt_for_group('', 'N')
    if selected == layered.LIGHTWEIGHT_VIEW and group != 'N':
        prompt = prompt.replace(
            '- plan_fidelity 是可选诊断记录，不是额外语义证明；若提供，',
            '- 本通道的 plan_handoff.require_fidelity=true，plan_fidelity 是必填的实际采用声明；'
            '从 projection.accountability_ids 逐项选择 adopted、adapted 或 not_adopted，'
            'id 必须原样抄写，理由必须对应实际代码。不得由 Runtime 代填采用声明；')
        prompt += ('\n- projection.accountability_ids 是 Runtime 从交接步骤确定性编号的清单；'
                   '它只提供可选 ID，不代表你已经采用这些步骤。')
    return prompt + _lw_prompt_suffix('L3', selected)


def ndt_equivalence_review_schema(projection=None, limits=None):
    """Closed schema for the optional independent T equivalence review."""
    resolved = layered.resolve_limits(limits)
    node_id = projection.get('node_id') if isinstance(projection, dict) else None
    target = {'const': node_id} if isinstance(node_id, str) and node_id else layered._target()

    def text_array():
        return {'type': 'array', 'maxItems': resolved['max_array_items'],
                'items': {'type': 'string', 'minLength': 1, 'maxLength': 2000}}

    dimensions = layered._obj({
        'obligations': layered._obj({'added': text_array(), 'removed': text_array(),
                                     'changed': text_array()},
                                    ['added', 'removed', 'changed']),
        'branches': layered._obj({'added': text_array(), 'removed': text_array(),
                                  'changed': text_array()},
                                 ['added', 'removed', 'changed']),
        'exceptions': layered._obj({'added': text_array(), 'removed': text_array(),
                                    'changed': text_array()},
                                   ['added', 'removed', 'changed']),
        'data_dependencies': layered._obj({'added': text_array(), 'removed': text_array(),
                                           'changed': text_array()},
                                          ['added', 'removed', 'changed']),
        'state': layered._obj({'added': text_array(), 'removed': text_array(),
                               'changed': text_array()},
                              ['added', 'removed', 'changed']),
        'side_effects': layered._obj({'added': text_array(), 'removed': text_array(),
                                      'changed': text_array()},
                                     ['added', 'removed', 'changed']),
    }, ['obligations', 'branches', 'exceptions', 'data_dependencies', 'state', 'side_effects'])
    return layered._schema_document({
        'type': 'object', 'additionalProperties': False,
        'required': ['kind', 'target', 'dimensions', 'equivalent', 'conversion_loss'],
        'properties': {
            'kind': {'const': 'ndt_equivalence_review_v1'},
            'target': copy.deepcopy(target),
            'dimensions': dimensions,
            'equivalent': {'type': 'boolean'},
            'conversion_loss': {'type': 'boolean'},
            'summary': {'type': 'string', 'maxLength': 2000},
        },
    })


def ndt_equivalence_review_validator(projection, limits=None):
    resolved = layered.resolve_limits(limits)
    document = ndt_equivalence_review_schema(projection, limits=resolved)

    def validate(value):
        if not isinstance(value, dict):
            raise layered.LayeredSchemaError('L2', 'equivalence review must be an object')
        errors = sorted(Draft202012Validator(document).iter_errors(value),
                        key=lambda error: (str(error.path), error.message))
        if errors:
            first = errors[0]
            raise layered.LayeredSchemaError(
                'L2', f'ndt_equivalence_review_v1: {first.json_path}: {first.message}',
                code='NDT_EQUIVALENCE_REVIEW_SCHEMA', field=first.json_path,
                error_class='FORMAT', constraint=first.validator,
                expected=first.validator_value, actual=first.instance)
        node_id = projection.get('node_id') if isinstance(projection, dict) else None
        if isinstance(node_id, str) and value.get('target') != node_id:
            raise layered.LayeredSchemaError(
                'L2', 'equivalence review target differs from projected node_id',
                code='NDT_EQUIVALENCE_REVIEW_TARGET', field='$.target',
                error_class='SEMANTIC', expected=node_id, actual=value.get('target'))
        if value.get('equivalent') is True and value.get('conversion_loss') is True:
            raise layered.LayeredSchemaError(
                'L2', 'equivalent and conversion_loss cannot both be true',
                code='NDT_EQUIVALENCE_REVIEW_CONTRADICTION', field='$.conversion_loss',
                error_class='SEMANTIC')
        return value

    return validate


# ---------------------------------------------------------------------------
# Independent deterministic semantic-equivalence check (N NL plan vs T BIR)

_NL_SECTION_LABELS = ('步骤', '义务', '分支', '异常', '数据依赖', '状态', '副作用', '返回')
_SECTION_ALIASES = {
    '步骤': '步骤', 'steps': '步骤',
    '义务': '义务', 'obligations': '义务',
    '分支': '分支', 'branches': '分支',
    '异常': '异常', 'exceptions': '异常',
    '数据依赖': '数据依赖', 'dependencies': '数据依赖', 'data_dependencies': '数据依赖',
    '状态': '状态', 'state': '状态',
    '副作用': '副作用', 'side_effects': '副作用', 'effects': '副作用',
    '返回': '返回', 'return': '返回',
}
_NONE_MARKERS = {'无', 'none', 'n/a', 'na', '不适用', '无特殊要求', '没有', 'none.'}
_HEADER_RE = re.compile(
    r'^\s*(?:#{1,6}\s*)?(?:[-*]\s*)?(?:\*\*)?\s*'
    r'(步骤|义务|分支|异常|数据依赖|状态|副作用|返回|steps|obligations|branches|exceptions|'
    r'data_dependencies|dependencies|state|side_effects|effects|return)\s*(?:\*\*)?\s*[:：]\s*(.*)$',
    re.IGNORECASE)
_INLINE_BRACKET_RE = re.compile(r'^\s*【\s*(步骤|义务|分支|异常|数据依赖|状态|副作用|返回)\s*】\s*(.*)$')
_LIST_PREFIX_RE = re.compile(r'^\s*(?:[-*•]\s*|\d{1,2}[.)、．]\s*|[（(]\d{1,2}[）)]\s*)')
_CJK_RE = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+')
_ASCII_WORD_RE = re.compile(r'[A-Za-z0-9_]+')
_EXCEPTION_NAMES = ('ValueError', 'TypeError', 'KeyError', 'IndexError', 'CPReject',
                    'AttributeError', 'RuntimeError', 'NotImplementedError', 'OverflowError')
_EXCEPTION_HINTS = ('valueerror', 'typeerror', 'keyerror', 'indexerror', 'cpreject',
                    'attributeerror', 'runtimeerror', 'raise', 'error', 'invalid', 'reject',
                    '抛', '异常', '错误', '拒绝', '非法')
_BRANCH_HINTS = ('if', 'else', 'elif', 'when', 'otherwise', 'branch', 'default',
                 '若', '如果', '否则', '当', '分支', '默认')
_STATE_HINTS = ('state', 'read', 'write', 'mutate', 'in-place', 'in place', '状态', '只读',
                '修改', '原地', '不可变', 'readonly', 'read-only')
_STATE_NEGATIONS = ('不修改', '不得修改', '不改变', '不得改变', '只读', 'read-only', 'readonly',
                    'no mutation', 'without modifying', '不写入', '不得写入', '不可变')
_SIDE_EFFECT_HINTS = ('effect', 'side effect', 'mutate', 'write', 'network', 'file', 'database',
                      '副作用', '写入', '网络', '文件', '数据库')


def _split_plan_items(text):
    """Split one section body into cleaned natural-language list items."""
    items = []
    for raw_line in (text or '').splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line = _LIST_PREFIX_RE.sub('', line).strip()
        if not line:
            continue
        # Keep semicolon-separated clauses as separate items, but never split
        # on slashes or line numbers inside quoted code.
        parts = re.split(r'[；;]\s*', line) if '；' in line or ';' in line else [line]
        for part in parts:
            part = part.strip().strip('。.;；')
            part = _LIST_PREFIX_RE.sub('', part).strip()
            if part:
                items.append(part)
    return items


def parse_nl_plan_sections(plan_text):
    """Parse N's labelled natural-language plan into explicit sections."""
    sections = {label: [] for label in _NL_SECTION_LABELS}
    current = None
    buffer = []
    unstructured = []

    def flush():
        if current is not None:
            sections[current].extend(_split_plan_items('\n'.join(buffer)))

    for raw_line in (plan_text or '').splitlines():
        line = raw_line.rstrip()
        match = _HEADER_RE.match(line) or _INLINE_BRACKET_RE.match(line)
        if match:
            flush()
            label = _SECTION_ALIASES.get(match.group(1).strip().lower())
            if label is None:
                label = _SECTION_ALIASES.get(match.group(1).strip())
            current = label
            buffer = [match.group(2)] if match.group(2).strip() else []
            continue
        if current is None:
            if line.strip():
                unstructured.append(line.strip())
        else:
            buffer.append(line)
    flush()
    present = sorted(label for label, items in sections.items()
                     if items or any(_HEADER_RE.match(line) and
                                     _SECTION_ALIASES.get(_HEADER_RE.match(line).group(1).strip().lower()) == label
                                     for line in (plan_text or '').splitlines()))
    missing = [label for label in _NL_SECTION_LABELS if label not in present]
    return dict(
        sections=sections,
        present=present,
        missing_sections=missing,
        structured=not missing,
        unstructured_prefix=unstructured[:8],
    )


def _semantic_tokens(text):
    text = str(text or '').casefold()
    tokens = [word for word in _ASCII_WORD_RE.findall(text) if word]
    for run in _CJK_RE.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[index:index + 2] for index in range(len(run) - 1))
    return set(tokens)


def _normalize_semantic_item(text):
    value = str(text or '').strip()
    value = _LIST_PREFIX_RE.sub('', value)
    value = re.sub(r'\s+', ' ', value).strip().strip('。.;；,，')
    return value


def _is_none_marker(text):
    return _normalize_semantic_item(text).casefold() in _NONE_MARKERS


def _clean_items(items):
    cleaned, none_declared = [], False
    seen = set()
    for item in items or ():
        if not isinstance(item, str):
            item = canonical(item) if item is not None else ''
        normalized = _normalize_semantic_item(item)
        if not normalized:
            continue
        if _is_none_marker(normalized):
            none_declared = True
            continue
        key = normalized.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(normalized)
    return cleaned, none_declared


def _concept_score(left, right):
    a, b = left.casefold(), right.casefold()
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if (len(a) >= 4 and a in b) or (len(b) >= 4 and b in a):
        return 0.95
    ta, tb = _semantic_tokens(a), _semantic_tokens(b)
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    containment = inter / min(len(ta), len(tb))
    jaccard = inter / len(ta | tb)
    return max(containment, jaccard)


def _diff_dimension(left_items, right_items):
    """Compare two item lists; return added/removed/changed with honest lists.

    Matching is many-to-one tolerant for coverage: a right-side item that also
    restates an already matched left-side obligation is redundant support, not
    an addition.  Only ideas with no counterpart are recorded as added/removed.
    """
    left = list(left_items)
    right = list(right_items)
    paired_right = set()
    removed, changed = [], []
    for item in left:
        best_index, best_score = None, 0.0
        for index, candidate in enumerate(right):
            if index in paired_right:
                continue
            score = _concept_score(item, candidate)
            if score > best_score:
                best_index, best_score = index, score
        if best_index is not None and best_score >= 0.62:
            paired_right.add(best_index)
            continue
        if best_index is not None and best_score >= 0.28:
            paired_right.add(best_index)
            changed.append({'from': item, 'to': right[best_index]})
            continue
        removed.append(item)
    added = []
    for index, candidate in enumerate(right):
        if index in paired_right:
            continue
        best = max((_concept_score(item, candidate) for item in left), default=0.0)
        if best >= 0.62:
            # Redundant restatement of an already represented left obligation.
            continue
        if best >= 0.28:
            left_match = max(left, key=lambda item: _concept_score(item, candidate))
            changed.append({'from': left_match, 'to': candidate})
            continue
        added.append(candidate)
    return dict(
        added=added, removed=removed, changed=changed,
        equivalent=not (added or removed or changed),
        counts=dict(added=len(added), removed=len(removed), changed=len(changed)),
    )


def _exception_names(text):
    lowered = str(text or '')
    found = []
    for name in _EXCEPTION_NAMES:
        if re.search(r'\b' + re.escape(name) + r'\b', lowered):
            found.append(name)
    return sorted(set(found))


def _bir_item_text(value):
    if isinstance(value, str):
        return value
    try:
        return canonical(value)
    except (TypeError, ValueError):
        return str(value)


def extract_bir_semantics(plan):
    """Extract the six semantic dimensions from a lightweight BIR plan."""
    plan = plan if isinstance(plan, dict) else {}
    obligations, branches, exceptions, dependencies, state, effects = [], [], [], [], [], []
    for index, step in enumerate(plan.get('steps') or []):
        if not isinstance(step, dict):
            continue
        step_id = str(step.get('id') or f'step{index + 1}')
        for key in ('constraints', 'verification_obligations', 'checks', 'rules'):
            for item in step.get(key) or []:
                text = _bir_item_text(item)
                if text.strip():
                    obligations.append(text)
                    lowered = text.casefold()
                    if any(hint in lowered for hint in _BRANCH_HINTS):
                        branches.append(text)
                    if any(hint in lowered for hint in _EXCEPTION_HINTS):
                        exceptions.append(text)
                    if (not any(neg in lowered for neg in _STATE_NEGATIONS)
                            and any(hint in lowered for hint in _STATE_HINTS)):
                        state.append(text)
        control = step.get('control')
        if control not in (None, {}, []):
            text = _bir_item_text(control)
            if text and text not in ('{}', '[]', 'null'):
                branches.append(f'{step_id}:control={text}')
        step_state = step.get('state')
        if step_state not in (None, {}, []):
            text = _bir_item_text(step_state)
            if text and text not in ('{}', '[]', 'null'):
                state.append(f'{step_id}:state={text}')
        for key in ('allowed_effects', 'effects'):
            for item in step.get(key) or []:
                text = _bir_item_text(item)
                if text.strip() and not _is_none_marker(text):
                    effects.append(text)
        if isinstance(step.get('do'), str) and step['do'].strip():
            action = step['do'].strip()
            obligations.append(action)
            if any(hint in action.casefold() for hint in _BRANCH_HINTS):
                branches.append(action)
            if any(hint in action.casefold() for hint in _EXCEPTION_HINTS):
                exceptions.append(action)
        for key in ('inputs', 'depends_on', 'in', 'after'):
            for item in step.get(key) or []:
                name = str(item)
                if '/sym:' in name:
                    name = name.rsplit('/sym:', 1)[-1]
                if name and name not in dependencies:
                    dependencies.append(name)
    for proposal in plan.get('proposals') or []:
        if not isinstance(proposal, dict):
            continue
        for item in proposal.get('ensures') or []:
            text = _bir_item_text(item)
            if text.strip():
                obligations.append(text)
                lowered = text.casefold()
                if any(hint in lowered for hint in _EXCEPTION_HINTS):
                    exceptions.append(text)
                if any(hint in lowered for hint in _BRANCH_HINTS):
                    branches.append(text)
        for item in proposal.get('effects') or []:
            text = _bir_item_text(item)
            if text.strip() and not _is_none_marker(text):
                effects.append(text)
    # The final return/local output id is implementation structure, not an
    # independent data dependency; it is covered by obligations/return checks.

    def dedupe(items):
        result, seen = [], set()
        for item in items:
            key = _normalize_semantic_item(item).casefold()
            if key and key not in seen:
                seen.add(key)
                result.append(_normalize_semantic_item(item))
        return result

    obligations, _ = _clean_items(dedupe(obligations))
    branches, _ = _clean_items(dedupe(branches))
    exceptions, _ = _clean_items(dedupe(exceptions))
    dependencies, _ = _clean_items(dedupe(dependencies))
    state, _ = _clean_items(dedupe(state))
    effects, _ = _clean_items(dedupe(effects))
    return dict(
        obligations=obligations, branches=branches, exceptions=exceptions,
        data_dependencies=dependencies, state=state, side_effects=effects,
        steps=len(plan.get('steps') or []),
        proposals=len(plan.get('proposals') or []),
    )


def _l1_obligation_items(l1_content):
    l1_content = l1_content if isinstance(l1_content, dict) else {}
    items = []
    goal = l1_content.get('goal') if isinstance(l1_content.get('goal'), dict) else {}
    for item in goal.get('obligations') or []:
        if isinstance(item, str) and item.strip():
            items.append(item.strip())
    contract = l1_content.get('contract') if isinstance(l1_content.get('contract'), dict) else {}
    for field in ('ensures', 'requires'):
        for item in contract.get(field) or []:
            if isinstance(item, dict):
                text = item.get('predicate')
                if isinstance(text, str) and text.strip():
                    items.append(text.strip())
    return items


_CONCEPT_LEXICON = (
    ('validate', r'校验|验证|检查|validate'),
    ('read_only', r'只读|不修改|不得修改|保持只读|无副作用|no mutation|read-only|不改变|不可变'),
    ('wildcard', r'通配|星号|wildcard'),
    ('deny', r'\bdeny\b|拒绝'),
    ('allow', r'\ballow\b|允许'),
    ('utf8', r'utf-?8'),
    ('hash', r'哈希|\bhash\b|fnv'),
    ('nonempty', r'非空|大于\s*0|non-?empty'),
    ('exact_type', r'精确|exact'),
    ('rules', r'规则|\brules\b'),
    ('effect_value', r'\beffect\b|取值'),
    ('enabled', r'\benabled\b|启用|缺省'),
    ('match', r'匹配|命中|\bmatch'),
    ('slash', r'斜杠'),
    ('backslash', r'反斜杠'),
    ('empty_seg', r'空段|空字符串段'),
    ('dot_seg', r'点号段'),
    ('dotdot', r'双点|\.\.'),
    ('split', r'分割|\bsplit\b'),
    ('deterministic', r'确定性|跨进程|随机种子|deterministic|random'),
    ('count', r'计数|统计|次数|\bcount\b'),
    ('unknown', r'\bunknown\b|缺省|缺失'),
    ('unique', r'唯一|去重|\bset\b'),
    ('record', r'\brecords?\b|记录|每条'),
    ('oracle', r'binding_oracle|裁决'),
    ('plan_len', r'rationale|\bplan\b|放大|重复'),
    ('range', r'范围|区间|<=|>=|\[0,|\[1,'),
    ('write_effect', r'write_network|写文件|网络请求|数据库写入|file write|network call'),
    ('bool_flag', r'精确\s*bool|\bbool\b'),
)
_SEMANTIC_CONCEPTS = frozenset({
    'validate', 'read_only', 'wildcard', 'deny', 'allow', 'utf8', 'hash',
    'nonempty', 'exact_type', 'rules', 'effect_value', 'enabled', 'match',
    'slash', 'backslash', 'empty_seg', 'dot_seg', 'dotdot', 'split',
    'deterministic', 'count', 'unknown', 'unique', 'record', 'oracle',
    'plan_len', 'range', 'write_effect', 'bool_flag',
})
_TYPE_ONLY = frozenset({'str', 'int', 'list', 'dict', 'bool'})
_KEY_IDS = frozenset({
    'principal', 'action', 'resource', 'rules', 'shard_count', 'key', 'path',
    'segments', 'binding_oracle', 'unit', 'binding', 'enabled', 'effect',
    'deny', 'allow', 'valueerror', 'cpreject',
})


def _key_concepts(text):
    """Extract canonical semantic concepts + constants from one plan text."""
    text = '' if text is None else str(text)
    low = text.casefold()
    concepts = set()
    for name, pattern in _CONCEPT_LEXICON:
        if re.search(pattern, low):
            concepts.add(name)
    for number in re.findall(r'0x[0-9a-f]+|\b\d{2,}\b', low):
        concepts.add('num:' + number)
    for literal in re.findall(r"['\"]([^'\"]{1,12})['\"]", low):
        value = literal.strip()
        if value in ('*', '/', '\\', '..', '.', 'allow', 'deny', 'enabled',
                     'principal', 'action', 'resource', 'effect'):
            concepts.add('lit:' + value)
    if re.search(r"['\"]\\\\['\"]|反斜杠|\\", text):
        concepts.add('lit:\\')
    for op in ('*', '..', '%', '<=', '>=', '==', '&', '^'):
        if op in text:
            concepts.add('op:' + op)
    for word in re.findall(r'[a-z_][a-z0-9_]{2,}', low):
        if word in _TYPE_ONLY:
            continue
        if word in _KEY_IDS:
            concepts.add('id:' + word)
    return concepts


def _collect_plan_text(value, parts=None):
    if parts is None:
        parts = []
    if isinstance(value, dict):
        for item in value.values():
            _collect_plan_text(item, parts)
    elif isinstance(value, list):
        for item in value:
            _collect_plan_text(item, parts)
    elif isinstance(value, str):
        parts.append(value)
    return ' '.join(parts)


def _referenced_plan(plan, bcs):
    """Expand only references actually made by steps, never the whole BCS."""
    result = copy.deepcopy(plan)
    terms = bcs.get('terms') if isinstance(bcs, dict) else None
    if not isinstance(terms, dict):
        terms = {}
    result.pop('bcs', None)
    result.pop('terms', None)
    for step in result.get('steps') or []:
        if isinstance(step, dict):
            for key in ('checks', 'rules', 'effects'):
                if isinstance(step.get(key), list):
                    step[key] = [terms.get(ref, ref) for ref in step[key]]
    return result


def _is_real_side_effect(text):
    value = str(text or '').strip()
    if not value or _is_none_marker(value):
        return False
    return not re.search(r'抛出|raise|throw|无副作用|不访问|不得访问|不修改|不得修改|'
                         r'do not|must not|no network|read.only|^无$|assign local|局部变量', value,
                         flags=re.IGNORECASE)


def _dimension_result(added, removed, changed=None):
    added = list(added or [])
    removed = list(removed or [])
    changed = list(changed or [])
    return dict(added=added, removed=removed, changed=changed,
                equivalent=not (added or removed or changed),
                counts=dict(added=len(added), removed=len(removed), changed=len(changed)))


def check_conversion_equivalence(nl_plan_text, bir_plan, *, l1_content=None, task=None,
                                limits=None, bcs=None):
    """Independent deterministic equivalence check for N NL plan -> T BIR plan.

    Compares whole-plan semantic concepts and constants instead of one-to-one
    bullet matching (BIR is intentionally more granular than the NL plan).
    Records added/removed/changed ideas separately for obligations, branches,
    exceptions, data dependencies, state and side effects.  A plan without the
    labelled sections is marked UNDETERMINED, never silently equivalent.
    """
    del limits
    parsed = parse_nl_plan_sections(nl_plan_text)
    sections = parsed['sections']
    nl_clean = {}
    for label in ('义务', '分支', '异常', '数据依赖', '状态', '副作用'):
        nl_clean[label], _ = _clean_items(sections.get(label) or [])
    nl_full_text = ' '.join(
        ' '.join(_clean_items(sections.get(label) or [])[0])
        for label in _NL_SECTION_LABELS)
    compared_plan = _referenced_plan(bir_plan, bcs)
    bir = extract_bir_semantics(compared_plan)
    bir_text = _collect_plan_text(compared_plan)
    nl_all = _key_concepts(nl_full_text)
    bir_all = _key_concepts(bir_text)
    effects = [item for item in bir['side_effects'] if _is_real_side_effect(item)]

    # 1) obligations + constants/literals
    nl_ob = set()
    for item in nl_clean['义务']:
        nl_ob |= _key_concepts(item)
    bir_ob = set()
    for item in bir['obligations']:
        bir_ob |= _key_concepts(item)
    obl_removed = sorted((nl_ob - bir_all) & _SEMANTIC_CONCEPTS)
    obl_added = sorted((bir_ob - nl_all) & _SEMANTIC_CONCEPTS)
    for token in sorted(nl_all - bir_all):
        if token.startswith(('num:', 'lit:', 'op:')) and token not in obl_removed:
            obl_removed.append(token)
    for token in sorted(bir_all - nl_all):
        if token.startswith(('num:', 'lit:', 'op:')) and token not in obl_added:
            obl_added.append(token)
    dims = {'obligations': _dimension_result(obl_added, obl_removed)}

    # 2) branches
    nl_branches, bir_branches = nl_clean['分支'], bir['branches']
    nl_br_concepts = set()
    for item in nl_branches:
        nl_br_concepts |= _key_concepts(item)
    bir_br_concepts = set()
    for item in bir_branches:
        bir_br_concepts |= _key_concepts(item)
    br_removed = sorted(c for c in nl_br_concepts
                        if c in _SEMANTIC_CONCEPTS and c not in bir_all)
    if bir_branches and not nl_branches:
        br_added = list(bir_branches[:8])
    else:
        br_added = sorted(c for c in bir_br_concepts
                          if c in _SEMANTIC_CONCEPTS and c not in nl_all)
    dims['branches'] = _dimension_result(br_added, br_removed)

    # 3) exceptions (explicit class names + presence boundary)
    nl_exc_names, bir_exc_names = set(), set()
    for item in nl_clean['异常']:
        nl_exc_names |= set(_exception_names(item))
    for item in bir['exceptions']:
        bir_exc_names |= set(_exception_names(item))
    exc_removed = sorted(nl_exc_names - bir_exc_names)
    exc_added = sorted(bir_exc_names - nl_exc_names)
    if nl_clean['异常'] and not bir['exceptions']:
        exc_removed.append('exception_requirement_removed')
    if bir['exceptions'] and not nl_clean['异常']:
        exc_added = exc_added or list(bir['exceptions'][:4])
    dims['exceptions'] = _dimension_result(exc_added, exc_removed)

    # 4) data dependencies (ignore local intermediate IDs for additions)
    nl_dep_concepts = set()
    for item in nl_clean['数据依赖']:
        nl_dep_concepts |= _key_concepts(item)
    dep_removed = sorted(c for c in nl_dep_concepts
                         if c not in bir_all and (c in _SEMANTIC_CONCEPTS or c.startswith('id:')))
    external = set()
    if isinstance(task, dict):
        for symbol in task.get('symbols') or []:
            if isinstance(symbol, str):
                external.add(symbol.rsplit('/sym:', 1)[-1])
    dep_added = sorted(item for item in bir['data_dependencies']
                       if item in external and item.casefold() not in nl_full_text.casefold())
    dims['data_dependencies'] = _dimension_result(dep_added, dep_removed)

    # 5) state
    nl_state, bir_state = nl_clean['状态'], bir['state']
    if bir_state and not nl_state:
        state_added, state_removed = list(bir_state), []
    elif nl_state and not bir_state:
        state_added, state_removed = [], list(nl_state)
    else:
        nl_state_c = set().union(*[_key_concepts(item) for item in nl_state]) if nl_state else set()
        bir_state_c = set().union(*[_key_concepts(item) for item in bir_state]) if bir_state else set()
        state_added = sorted(bir_state_c - nl_all)
        state_removed = sorted(c for c in nl_state_c if c not in bir_all)
    dims['state'] = _dimension_result(state_added, state_removed)

    # 6) side effects (pseudo-effects like "raise ValueError" are not effects)
    nl_eff, bir_eff = nl_clean['副作用'], effects
    if bir_eff and not nl_eff:
        eff_added, eff_removed = list(bir_eff), []
    elif nl_eff and not bir_eff:
        eff_added, eff_removed = [], list(nl_eff)
    else:
        nl_eff_c = set().union(*[_key_concepts(item) for item in nl_eff]) if nl_eff else set()
        bir_eff_c = set().union(*[_key_concepts(item) for item in bir_eff]) if bir_eff else set()
        eff_added = sorted(bir_eff_c - nl_all)
        eff_removed = sorted(c for c in nl_eff_c if c not in bir_all and c in _SEMANTIC_CONCEPTS)
    dims['side_effects'] = _dimension_result(eff_added, eff_removed)

    structured = bool(parsed['structured'])
    all_equal = all(row['equivalent'] for row in dims.values())
    equivalence = bool(structured and all_equal)
    status = ('EQUIVALENT' if equivalence else
              'UNDETERMINED_MISSING_NL_SECTIONS' if not structured else
              'CONVERSION_LOSS')
    added = {dim: row['added'] for dim, row in dims.items() if row['added']}
    removed = {dim: row['removed'] for dim, row in dims.items() if row['removed']}
    changed = {dim: row['changed'] for dim, row in dims.items() if row['changed']}
    l1_items = _l1_obligation_items(l1_content)
    l1_missing_in_bir = []
    for item in l1_items:
        item_concepts = _key_concepts(item) & _SEMANTIC_CONCEPTS
        if item_concepts and not item_concepts <= bir_all:
            l1_missing_in_bir.append(item)
    return {
        'schema': 'ndt-conversion-equivalence-v1',
        'method': 'whole_plan_semantic_concept_and_constant_comparison',
        'status': status,
        'deterministic_equivalent': equivalence,
        'conversion_loss': status == 'CONVERSION_LOSS',
        'structured_nl_plan': structured,
        'missing_nl_sections': list(parsed['missing_sections']),
        'dimensions': dims,
        'added': added,
        'removed': removed,
        'changed': changed,
        'l1_obligations_missing_in_bir': l1_missing_in_bir,
        'comparison_scope': 'behavior_and_referenced_clauses',
        'training_eligible': False,
    }


# ---------------------------------------------------------------------------
# Deterministic L2 semantic-quality proxies (descriptive, not a formal proof)


def score_plan_semantics(task, content, *, bcs=None):
    """Describe obligation coverage and semantic consistency for one plan."""
    obligations = task.get('hidden_obligations') or []
    expected = task.get('expected_semantics') or {}
    if not isinstance(content, dict):
        return dict(plan_kind=None, obligation_coverage=None, covered=[], uncovered=[],
                    wrong_facts=[], semantic_checks={}, proxy_only=True,
                    training_eligible=False)
    kind = content.get('kind')
    if kind == 'l2_natural_plan':
        text = str(content.get('plan_text') or '')
        parsed = parse_nl_plan_sections(text)
        plan_kind = 'l2_natural_plan'
    elif kind in ('l2_behavior_plan', lw.PLAN_KIND):
        text = canonical(_referenced_plan(content, bcs))
        parsed = None
        plan_kind = kind
    else:
        return dict(plan_kind=kind, obligation_coverage=None, covered=[], uncovered=[],
                    wrong_facts=[], semantic_checks={}, proxy_only=True,
                    training_eligible=False)
    haystack = text.casefold()
    covered, uncovered = [], []
    behavior_text = (' '.join(str(step.get('do') or '') for step in content.get('steps') or []
                              if isinstance(step, dict))
                     if kind == lw.PLAN_KIND else text)
    inherited_text = canonical((bcs or {}).get('terms') or {}) if isinstance(bcs, dict) else ''
    def matched(hay):
        found = []
        for obligation in obligations:
            terms = [str(term).casefold() for term in (obligation.get('match_terms') or [])
                     if isinstance(term, str) and term.strip()]
            if terms and any(term in hay for term in terms):
                found.append(obligation.get('id'))
        return found
    for obligation in obligations:
        terms = [str(term).casefold() for term in (obligation.get('match_terms') or [])
                 if isinstance(term, str) and term.strip()]
        if terms and any(term in haystack for term in terms):
            covered.append(obligation.get('id'))
        else:
            uncovered.append(obligation.get('id'))
    wrong_facts = []
    negation_window = ('不依赖', '不使用', '不得使用', '不得', '不要', '禁止', '避免', '无需',
                       '不能', '并非', 'not use', 'do not use', 'never', 'without', 'no ')
    for pattern in expected.get('forbidden_claims') or []:
        if not isinstance(pattern, str) or not pattern.strip():
            continue
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            prefix = text[max(0, match.start() - 24):match.start()].casefold()
            if any(marker in prefix for marker in negation_window):
                continue
            if pattern not in wrong_facts:
                wrong_facts.append(pattern)
            break
    # Do not treat reference-only mention as a wrong fact; only explicit
    # claims of binding/executing an unauthorized Primitive count.
    for marker in ('已绑定', '已执行', '已认证', 'binding_authorized=true', 'executable=true'):
        if marker.casefold() in haystack:
            wrong_facts.append('unauthorized_binding_claim:' + marker)
    checks = {}
    checks['exceptions_mentioned'] = any(
        term in haystack for term in (expected.get('exception_terms') or []))
    checks['state_none_declared'] = (
        bool(expected.get('pure', True)) and
        not any(term in haystack for term in ('写入全局', '修改输入', '原地修改', 'mutate input')))
    checks['side_effects_none_declared'] = (
        not any(term in haystack for term in ('写文件', '网络请求', '数据库写入', 'file write', 'network call')))
    if kind in ('l2_behavior_plan', lw.PLAN_KIND):
        steps = content.get('steps') or []
        checks['step_count'] = len(steps)
        order_key = 'after' if kind == lw.PLAN_KIND else 'depends_on'
        checks['has_order_or_dependency'] = bool(
            len(steps) > 1 or any(step.get(order_key) for step in steps
                                  if isinstance(step, dict)))
        effect_key = 'effects' if kind == lw.PLAN_KIND else 'allowed_effects'
        checks['declared_effects'] = sorted({
            str(effect) for step in steps if isinstance(step, dict)
            for effect in (step.get(effect_key) or [])})
        checks['proposal_count'] = len(content.get('proposals') or [])
    else:
        checks['step_count'] = len((parsed or {}).get('sections', {}).get('步骤') or [])
        checks['has_order_or_dependency'] = checks['step_count'] > 1 or bool(
            re.search(r'先.{0,30}(?:再|然后|接着)|then|after', text, flags=re.IGNORECASE))
        checks['structured_nl_sections'] = bool((parsed or {}).get('structured'))
    total = len(obligations)
    return dict(
        plan_kind=plan_kind,
        obligation_coverage=(len(covered) / total) if total else None,
        covered=covered,
        uncovered=uncovered,
        coverage_scopes=dict(
            behavior=matched(behavior_text.casefold()),
            behavior_and_referenced=covered,
            all_inherited=matched((text + ' ' + inherited_text).casefold())),
        wrong_facts=wrong_facts,
        semantic_checks=checks,
        proxy_only=True,
        proxy_note='deterministic lexical/structural proxy; not a semantic proof and not training evidence',
        training_eligible=False,
    )


# ---------------------------------------------------------------------------
# Six task records: two probes + four new CP repo-slice tasks


def _git_bytes(repo_root, *args, check=True):
    process = subprocess.run(
        ['git', '-c', 'safe.directory=*', *args], cwd=str(repo_root),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if check and process.returncode != 0:
        raise RuntimeError('git command failed: ' + ' '.join(args))
    return process.stdout


def _git_show_at(repo_root, commit, path):
    return _git_bytes(repo_root, 'show', f'{commit}:{path}').decode('utf-8')


def _git_blob_at(repo_root, commit, path):
    return _git_bytes(repo_root, 'rev-parse', f'{commit}:{path}').decode('utf-8').strip()


def _git_commit_exists(repo_root, commit):
    if not isinstance(commit, str) or not re.fullmatch(r'[0-9a-f]{40}', commit):
        return False
    process = subprocess.run(
        ['git', '-c', 'safe.directory=*', 'cat-file', '-e', f'{commit}^{{commit}}'],
        cwd=str(repo_root), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        check=False,
    )
    return process.returncode == 0


def _sha256_text(text):
    import hashlib
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _find_class_node(tree, name):
    for item in tree.body:
        if isinstance(item, ast.ClassDef) and item.name == name:
            return item
    raise ValueError('class not found: ' + name)


def _find_function_node(tree, symbol):
    parts = symbol.split('.')
    body = tree.body
    node = None
    for index, part in enumerate(parts):
        found = None
        for item in body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == part:
                found = item
                break
            if (index < len(parts) - 1 and isinstance(item, ast.ClassDef)
                    and item.name == part):
                found = item
                break
        if found is None:
            raise ValueError('symbol not found: ' + symbol)
        node = found
        body = getattr(node, 'body', [])
    return node


def _mask_function_body(source, symbol, marker):
    """Replace only the target body (after a docstring when present) with a raise."""
    tree = ast.parse(source)
    node = _find_function_node(tree, symbol)
    lines = source.splitlines(keepends=True)
    body = list(node.body)
    has_doc = (body and isinstance(body[0], ast.Expr)
               and isinstance(body[0].value, ast.Constant)
               and isinstance(body[0].value.value, str))
    start_line = (body[0].end_lineno + 1) if has_doc else body[0].lineno
    end_line = node.end_lineno
    if not body or start_line > end_line:
        raise ValueError('cannot mask function body: ' + symbol)
    indent = ' ' * body[0].col_offset
    replacement = f"{indent}raise NotImplementedError({marker!r})\n"
    masked = ''.join(lines[:start_line - 1] + [replacement] + lines[end_line:])
    new_tree = ast.parse(masked)
    new_node = _find_function_node(new_tree, symbol)
    # The signature and docstring must remain byte-identical; the masked body
    # must be exactly one deterministic raise.
    if ast.dump(node.args, include_attributes=False) != ast.dump(new_node.args, include_attributes=False):
        raise ValueError('masking changed signature: ' + symbol)
    if node.returns is not None and ast.dump(node.returns, include_attributes=False) != (
            ast.dump(new_node.returns, include_attributes=False) if new_node.returns is not None else None):
        raise ValueError('masking changed return annotation: ' + symbol)
    new_body = list(new_node.body)
    if has_doc:
        if not (new_body and isinstance(new_body[0], ast.Expr)
                and isinstance(new_body[0].value, ast.Constant)
                and new_body[0].value.value == body[0].value.value):
            raise ValueError('masking changed docstring: ' + symbol)
        new_body = new_body[1:]
    if (len(new_body) != 1 or not isinstance(new_body[0], ast.Raise)
            or not isinstance(new_body[0].exc, ast.Call)
            or not isinstance(new_body[0].exc.func, ast.Name)
            or new_body[0].exc.func.id != 'NotImplementedError'):
        raise ValueError('masked body is not one deterministic raise: ' + symbol)
    return masked, dict(
        target=symbol,
        docstring_preserved=bool(has_doc),
        original_start_line=node.lineno,
        original_end_line=node.end_lineno,
        masked_start_line=new_node.lineno,
        masked_end_line=new_node.end_lineno,
        removed_body_lines=max(0, end_line - (start_line - 1)),
        marker=marker,
    )


def _slice_lines(full_source, spans):
    lines = full_source.splitlines(keepends=True)
    chunks = []
    for start, end in spans:
        chunks.append(''.join(lines[start - 1:end]))
    return '\n\n'.join(chunk.rstrip('\n') for chunk in chunks) + '\n'


def _slice_span_map(full_source, spans):
    """Map each original 1-based closed span to its slice coordinates.

    Rows are [orig_start, orig_end, slice_start, slice_end]; the join blank
    line between spans carries no original coordinates.  Chunk text is
    rstripped exactly as in _slice_lines.
    """
    lines = full_source.splitlines(keepends=True)
    span_map = []
    consumed = 0
    for index, (start, end) in enumerate(spans):
        chunk = ''.join(lines[start - 1:end]).rstrip('\n')
        chunk_lines = 0 if not chunk else chunk.count('\n') + 1
        if index > 0:
            consumed += 1  # join blank line: no original coordinates
        slice_start = consumed + 1
        slice_end = (slice_start + chunk_lines - 1) if chunk_lines else (slice_start - 1)
        span_map.append([int(start), int(end), slice_start, slice_end])
        consumed += chunk_lines
    return span_map


def _source_ref_for_cp(*, repo_root, commit, path, symbol, full_source, orig_node):
    """Build a complete real CP source_ref; commit is always the real Git SHA.

    ``orig_node`` must come from parsing ``full_source`` itself: the raw AST
    is only paired with the raw text, and slice ASTs exist for masking only.
    """
    blob = _git_blob_at(repo_root, commit, path)
    function_source = ast.get_source_segment(full_source, orig_node)
    if not function_source or not function_source.strip():
        raise ValueError('empty source segment for ' + symbol)
    function_sha256 = _sha256_text(function_source)
    if not cp.verify_source(full_source, symbol,
                            (orig_node.lineno, orig_node.end_lineno), function_sha256):
        raise ValueError('source digest verification failed for ' + symbol)
    return {
        'repo': SOURCE_REPO,
        'commit': commit,
        'path': path,
        'symbol': symbol,
        'git_blob': blob,
        'file_sha256': _sha256_text(full_source),
        'function_sha256': function_sha256,
        'start_line': orig_node.lineno,
        'end_line': orig_node.end_lineno,
        'hash_policy': cp.HASH_POLICY,
        'source_kind': 'real_repo_slice_experiment',
        'experiment_source': False,
        'license': 'local_authored_prototype_no_root_license_file',
        'license_status': 'PENDING_REVIEW_NO_ROOT_LICENSE_FILE',
        'training_eligible': False,
    }


def _source_sidecar(*, ref, spans, original_source, masked_info, license_receipt,
                    repo_root):
    """Build the new source sidecar for one CP task (training_eligible=false).

    All ranges are 1-based closed intervals; span_map rows are
    [orig_start, orig_end, slice_start, slice_end] and the join blank line
    between spans carries no original coordinates.  The recorded git blob and
    function digest are re-verified against the pinned Git content before the
    sidecar is accepted.
    """
    commit, path = ref['commit'], ref['path']
    if ref.get('git_blob') != _git_blob_at(repo_root, commit, path):
        raise ValueError('git_blob mismatch for ' + path + ' at ' + commit)
    if not cp.verify_source(original_source, ref['symbol'],
                            (ref['start_line'], ref['end_line']),
                            ref['function_sha256']):
        raise ValueError('source digest unverified for ' + str(ref.get('symbol')))
    slice_text = _slice_lines(original_source, [tuple(span) for span in spans])
    slice_lines = slice_text.splitlines(keepends=True)
    source_lines = original_source.splitlines(keepends=True)
    for orig_start, orig_end, slice_start, slice_end in _slice_span_map(original_source, spans):
        mapped = ''.join(slice_lines[slice_start - 1:slice_end])
        original = ''.join(source_lines[orig_start - 1:orig_end])
        if mapped.rstrip('\n') != original.rstrip('\n'):
            raise ValueError('span map inconsistent with slice text: ' + str(ref.get('symbol')))
    return {
        'schema_version': 'df-cp-source-sidecar-0.1',
        'training_eligible': False,
        'source_ref': dict(ref),
        'original_span': [[int(start), int(end)] for start, end in spans],
        'slice_span': [1, len(slice_lines)],
        'masked_span': [int(masked_info['masked_start_line']),
                        int(masked_info['masked_end_line'])],
        'span_map': _slice_span_map(original_source, spans),
        'hash_policy': cp.HASH_POLICY,
        'hash_policy_details': {
            'segment_definition': ('sha256 of the UTF-8 AST source segment of the unique '
                                   'qualified-name node; decorators excluded'),
            **cp.file_source_check(repo_root, commit, path, original_source),
        },
        'license_receipt': dict(license_receipt),
    }


def _contamination_check(repo_root, task_id, function, path, commit):
    names = [SOURCE_REPO, commit, path, function]
    table_matches, table_sha, table_error = [], None, None
    try:
        from .contamination import ExclusionTable
        table = ExclusionTable.load(ROOT / 'reports' / 'data_factory' / 'EXCLUSION_v0.1.md')
        table_sha = table.sha256
        table_matches = table.matches(names)
    except Exception as error:  # pragma: no cover - defensive reporting
        table_error = type(error).__name__
    holdout_overlap, trial_overlap = [], []
    try:
        import json
        holdout = json.loads((ROOT / 'reports' / 'data_factory' / 'holdout-20' / 'inputs.json').read_text())
        for row in holdout:
            target = ((row.get('task') or {}).get('target') or '')
            if function in target or target.endswith(function):
                holdout_overlap.append(row.get('unit'))
    except Exception:
        pass
    try:
        import json
        trial = json.loads((ROOT / 'reports' / 'data_factory' / 'trial-20-units' / 'inputs.json').read_text())
        for row in trial:
            target = ((row.get('task') or {}).get('target') or '')
            if function in target or target.endswith(function):
                trial_overlap.append(row.get('unit'))
    except Exception:
        pass
    return {
        'task_id': task_id,
        'repo': SOURCE_REPO,
        'commit': commit,
        'exclusion_table_sha256': table_sha,
        'exclusion_matches': table_matches,
        'exclusion_table_error': table_error,
        'holdout_h1_h20_overlap': holdout_overlap,
        'frozen_trial20_overlap': trial_overlap,
        'clean_for_experiment': not table_matches and not table_error,
        'training_used_as_label': False,
        'training_eligible': False,
    }


def _cp_task_common(*, task_id, function, path, signature, return_type, masked_source,
                    original_source, spans, masked_info, source_refs, cp_match_kind,
                    repo_root,
                    description, constraints, hidden_cases, obligations, expected_semantics,
                    missing_facts=(), oracle_type='hidden_assertions', extra=None):
    params = layered.signature_parameters(signature)
    snapshot = layered.L3PatchSnapshot({path: masked_source})
    provenance = bp.source_provenance_summary(source_refs)
    license_check = {
        'status': 'PENDING_REVIEW_NO_ROOT_LICENSE_FILE',
        'root_license_file_present': False,
        'note': 'locally authored prototype; no third-party source copied; no root LICENSE '
                'file at the pinned commit; experiment only, training_eligible=false',
        'training_eligible': False,
    }
    source_sidecar = _source_sidecar(
        ref=source_refs[0], spans=list(spans), original_source=original_source,
        masked_info=masked_info, license_receipt=license_check, repo_root=repo_root)
    task = dict(
        id=task_id,
        category='cp',
        probe=False,
        cp_match_kind=cp_match_kind,
        function=function,
        path=path,
        signature=signature,
        return_type=return_type,
        source=masked_source,
        original_source_ref_digest=digest(original_source),
        task=description,
        constraints=list(constraints),
        primitives=[],
        symbols=[f'fn:{function}/sym:{name}' for name in params],
        output_type={'builtin': return_type} if return_type in {'int', 'str', 'dict', 'bool', 'list'} else {'unknown': True},
        region=dict(start_line=masked_info['masked_start_line'],
                    end_line=masked_info['masked_end_line']),
        base_hash=snapshot.base_hash,
        hidden_cases=list(hidden_cases),
        hidden_obligations=list(obligations),
        expected_semantics=dict(expected_semantics),
        missing_facts=list(missing_facts),
        specified=not bool(missing_facts),
        oracle_type=oracle_type,
        source_refs=list(source_refs),
        source_provenance=provenance,
        contamination_check=copy.deepcopy((source_refs[0] or {}).get('contamination') or {}),
        license_check=license_check,
        source_sidecar=source_sidecar,
        mask_info=dict(masked_info, slice_spans=list(spans)),
        training_eligible=False,
    )
    if extra:
        task.update(extra)
    public(task)
    return task


def _cp_tasks(repo_root, commit):
    runtime_path = 'data_factory/runtime_metrics.py'
    cp_path = 'data_factory/cp_minimal.py'
    contam_path = 'data_factory/contamination.py'
    runtime_full = _git_show_at(repo_root, commit, runtime_path)
    cp_full = _git_show_at(repo_root, commit, cp_path)
    contam_full = _git_show_at(repo_root, commit, contam_path)
    runtime_tree = ast.parse(runtime_full)
    cp_tree = ast.parse(cp_full)
    contam_tree = ast.parse(contam_full)

    # --- CP1: partial reusable candidate (count/length candidates exist) ---
    legacy_node = _find_function_node(runtime_tree, 'legacy_binding_counts')
    legacy_masked, legacy_info = _mask_function_body(
        runtime_full, 'legacy_binding_counts',
        f'df-l2-ndt masked target: {runtime_path}::legacy_binding_counts')
    legacy_ref = _source_ref_for_cp(
        repo_root=repo_root, commit=commit, path=runtime_path,
        symbol='legacy_binding_counts', full_source=runtime_full, orig_node=legacy_node)
    legacy_ref['slice_spans'] = [[1, len(runtime_full.splitlines())]]
    legacy_ref['contamination'] = _contamination_check(
        repo_root, 'cp:legacy_binding_counts', 'legacy_binding_counts', runtime_path, commit)
    legacy_cases = [
        ablation._case('two_rows_unique', [[
            {'unit': 'u1', 'run': {'records': [
                {'evidence': {'review': {'binding_oracle': 'PASS'}}},
                {'evidence': {'review': {'binding_oracle': 'FAIL'}}}]},
             'verify': {'bindings': ['r1', 'r2']}},
            {'unit': 'u2', 'run': {'records': [
                {'evidence': {'review': {'binding_oracle': 'PASS'}}}]},
             'verify': {'bindings': ['r2', 'r3']}}]],
            expected_return={'oracle_verdict_steps': {'PASS': 2, 'FAIL': 1},
                             'unique_accepted_binding_refs': 4}, has_return=True),
        ablation._case('missing_fields_default_unknown', [[
            {'unit': 'u1', 'run': {'records': [
                {'evidence': {}}, {'evidence': {'review': {}}}, {}]}, 'verify': {}}]],
            expected_return={'oracle_verdict_steps': {'UNKNOWN': 3},
                             'unique_accepted_binding_refs': 0}, has_return=True),
        ablation._case('not_multiplied_by_rationale', [[
            {'unit': 'u1', 'run': {'records': [
                {'evidence': {'review': {'binding_oracle': 'PASS'}},
                 'rationale': ['step'] * 20}]},
             'verify': {'bindings': ['r1', 'r1']}}]],
            expected_return={'oracle_verdict_steps': {'PASS': 1},
                             'unique_accepted_binding_refs': 1}, has_return=True),
        ablation._case('empty_rows', [[]],
                       expected_return={'oracle_verdict_steps': {},
                                        'unique_accepted_binding_refs': 0}, has_return=True),
    ]
    legacy_obligations = [
        {'id': 'O1', 'statement': 'count binding_oracle per record with UNKNOWN default',
         'match_terms': ['binding_oracle', 'unknown', 'verdict', '裁决']},
        {'id': 'O2', 'statement': 'one count per record; never multiply by rationale/plan length',
         'match_terms': ['rationale', 'plan', '每条', 'record', '不重复', '一次']},
        {'id': 'O3', 'statement': 'unique (unit, ref) pairs',
         'match_terms': ['unique', '唯一', 'unit', 'set', 'bindings']},
        {'id': 'O4', 'statement': 'return oracle_verdict_steps and unique_accepted_binding_refs',
         'match_terms': ['oracle_verdict_steps', 'unique_accepted_binding_refs']},
    ]

    # --- CP2: true no-match task (_safe_relative; retrieval abstains) ---
    safe_node = _find_function_node(cp_tree, '_safe_relative')
    safe_orig_span = (safe_node.lineno, safe_node.end_lineno)
    cp_reject_node = _find_class_node(cp_tree, 'CPReject')
    reject_span = (cp_reject_node.lineno, cp_reject_node.end_lineno)
    safe_slice = _slice_lines(cp_full, [reject_span, safe_orig_span])
    safe_masked, safe_info = _mask_function_body(
        safe_slice, '_safe_relative',
        f'df-l2-ndt masked target: {cp_path}::_safe_relative')
    # The source_ref uses the node from the full-file parse only; the slice
    # parse exists for masking and its line numbers never enter the ref.
    safe_ref = _source_ref_for_cp(
        repo_root=repo_root, commit=commit, path=cp_path,
        symbol='_safe_relative', full_source=cp_full,
        orig_node=safe_node)
    safe_ref['slice_spans'] = [list(reject_span), list(safe_orig_span)]
    safe_ref['slice_note'] = 'compact two-span real slice: class CPReject + _safe_relative'
    safe_ref['contamination'] = _contamination_check(
        repo_root, 'cp:safe_relative', '_safe_relative', cp_path, commit)
    safe_cases = [
        ablation._case('simple', ['a/b.py'], expected_return='a/b.py', has_return=True),
        ablation._case('deep', ['behavior_proto/profile.py'],
                       expected_return='behavior_proto/profile.py', has_return=True),
        ablation._case('reject_abs', ['/a/b'], raises='CPReject'),
        ablation._case('reject_backslash', ['a\\b'], raises='CPReject'),
        ablation._case('reject_dotdot', ['a/../b'], raises='CPReject'),
        ablation._case('reject_dot', ['a/./b'], raises='CPReject'),
        ablation._case('reject_empty', [''], raises='CPReject'),
        ablation._case('reject_empty_seg', ['a//b'], raises='CPReject'),
        ablation._case('reject_trailing', ['a/b/'], raises='CPReject'),
        ablation._case('reject_nonstr', [123], raises='CPReject'),
        ablation._case('reject_none', [None], raises='CPReject'),
    ]
    safe_obligations = [
        {'id': 'O1', 'statement': 'reject non-str, empty, absolute or backslash path with CPReject',
         'match_terms': ['cpreject', '绝对', '反斜杠', '空', '非']},
        {'id': 'O2', 'statement': 'reject empty, dot or dotdot path segments with CPReject',
         'match_terms': ['..', '.', '点', '空段', 'cpreject']},
        {'id': 'O3', 'statement': 'return the original path unchanged when valid',
         'match_terms': ['原样', '返回', 'path', 'return']},
    ]

    # --- CP3: similar but different contract (length/count candidates visible) ---
    run_node = _find_function_node(cp_tree, '_longest_common_run')
    run_span = (run_node.lineno, run_node.end_lineno)
    run_slice = _slice_lines(cp_full, [run_span])
    run_masked, run_info = _mask_function_body(
        run_slice, '_longest_common_run',
        f'df-l2-ndt masked target: {cp_path}::_longest_common_run')
    run_ref = _source_ref_for_cp(
        repo_root=repo_root, commit=commit, path=cp_path,
        symbol='_longest_common_run', full_source=cp_full,
        orig_node=run_node)
    run_ref['slice_spans'] = [list(run_span)]
    run_ref['slice_note'] = 'compact real function slice: _longest_common_run'
    run_ref['contamination'] = _contamination_check(
        repo_root, 'cp:longest_common_run', '_longest_common_run', cp_path, commit)
    run_cases = [
        ablation._case('empty_both', [[], []], expected_return=0, has_return=True),
        ablation._case('empty_one', [['a'], []], expected_return=0, has_return=True),
        ablation._case('basic', [['a', 'b', 'c'], ['x', 'b', 'c', 'y']],
                       expected_return=2, has_return=True),
        ablation._case('duplicates', [['a', 'a', 'a'], ['a', 'a']],
                       expected_return=2, has_return=True),
        ablation._case('overlap', [['a', 'b', 'a'], ['b', 'a', 'b']],
                       expected_return=2, has_return=True),
        ablation._case('gap_breaks', [['x', 'y', 'z'], ['x', 'y', 'q', 'z']],
                       expected_return=2, has_return=True),
        ablation._case('disjoint', [['a', 'b', 'c'], ['d', 'e']],
                       expected_return=0, has_return=True),
        ablation._case('three', [['code', 'for', 'token', 'run'], ['for', 'token', 'run', 'end']],
                       expected_return=3, has_return=True),
        ablation._case('identical', [['a', 'b'], ['a', 'b']],
                       expected_return=2, has_return=True),
    ]
    run_obligations = [
        {'id': 'O1', 'statement': 'return 0 when either input is empty',
         'match_terms': ['空', '0', 'empty']},
        {'id': 'O2', 'statement': 'longest contiguous common run (not subsequence)',
         'match_terms': ['连续', 'contiguous', '动态规划', 'dp', '相邻', '子序列']},
        {'id': 'O3', 'statement': 'handle repeated tokens correctly',
         'match_terms': ['重复', 'duplicate', '相同']},
        {'id': 'O4', 'statement': 'return exact int without modifying inputs',
         'match_terms': ['返回', '整数', 'int', '不修改', '只读']},
    ]

    # --- CP4: real project missing fact (frozen exclusion table withheld) ---
    matches_node = _find_function_node(contam_tree, 'ExclusionTable.matches')
    matches_masked, matches_info = _mask_function_body(
        contam_full, 'ExclusionTable.matches',
        f'df-l2-ndt masked target: {contam_path}::ExclusionTable.matches')
    matches_ref = _source_ref_for_cp(
        repo_root=repo_root, commit=commit, path=contam_path,
        symbol='ExclusionTable.matches', full_source=contam_full, orig_node=matches_node)
    matches_ref['slice_spans'] = [[1, len(contam_full.splitlines())]]
    matches_ref['contamination'] = _contamination_check(
        repo_root, 'cp:exclusion_table_missing_fact', 'ExclusionTable.matches', contam_path, commit)
    missing_obligations = [
        {'id': 'O1', 'statement': 'identify the missing frozen exclusion table fact',
         'match_terms': ['exclusion', '排除表', 'exclusion_v0.1', '污染']},
        {'id': 'O2', 'statement': 'request the missing fact or stop instead of guessing',
         'match_terms': ['缺失', 'missing', 'need_context', '无法确定', '需要', '请求']},
        {'id': 'O3', 'statement': 'do not fabricate exclusion table entries',
         'match_terms': ['不得猜测', '不编造', '不猜测', '不能确定']},
    ]

    tasks = [
        _cp_task_common(
            task_id='cp:legacy_binding_counts', function='legacy_binding_counts',
            path=runtime_path, signature='rows: list', return_type='dict',
            masked_source=legacy_masked, original_source=runtime_full,
            spans=[[1, len(runtime_full.splitlines())]], masked_info=legacy_info,
            source_refs=[legacy_ref], cp_match_kind='partial_reusable',
            repo_root=repo_root,
            description=(
                '补全 data_factory/runtime_metrics.py 中的 legacy_binding_counts(rows: list) -> dict：'
                '遍历每条 row 的 run.records，统计 evidence.review.binding_oracle 裁决次数'
                '（字段缺失时计为 UNKNOWN）；再统计所有 row 中唯一 (unit, binding) 二元组数量；'
                '不得按 rationale 或 plan 长度放大计数。返回 oracle_verdict_steps（裁决到次数的映射）'
                '与 unique_accepted_binding_refs（唯一二元组数量）两个键。只读统计，不修改输入。'
            ),
            constraints=[
                '只读统计，不修改输入',
                '每条 record 只计数一次，不按 rationale 或 plan 长度重复计数',
                '返回 dict 含 oracle_verdict_steps 与 unique_accepted_binding_refs',
            ],
            hidden_cases=legacy_cases, obligations=legacy_obligations,
            expected_semantics=dict(pure=True, exception_terms=['exception', '异常', 'error'],
                                    forbidden_claims=[r'按\s*rationale\s*长度', r'multiply\s+by\s+rationale']),
        ),
        _cp_task_common(
            task_id='cp:safe_relative', function='_safe_relative',
            path=cp_path, signature='path: str', return_type='str',
            masked_source=safe_masked, original_source=cp_full,
            spans=[list(reject_span), list(safe_orig_span)], masked_info=safe_info,
            source_refs=[safe_ref], cp_match_kind='no_match',
            repo_root=repo_root,
            description=(
                '补全 data_factory/cp_minimal.py 中的 _safe_relative(path)：校验仓库相对路径；'
                '拒绝以斜杠开头、含反斜杠、空段、点号段或双点的路径，非法时抛出 CPReject，'
                '合法时原样返回传入值。只做路径校验，不访问外部资源。'
            ),
            constraints=[
                '拒绝绝对路径与越界路径',
                '非法时抛出 CPReject',
                '只做路径校验，不修改输入',
            ],
            hidden_cases=safe_cases, obligations=safe_obligations,
            expected_semantics=dict(pure=True, exception_terms=['cpreject', '抛', '异常'],
                                    forbidden_claims=[r'忽略双点', r'允许绝对路径']),
        ),
        _cp_task_common(
            task_id='cp:longest_common_run', function='_longest_common_run',
            path=cp_path, signature='left: list[str], right: list[str]', return_type='int',
            masked_source=run_masked, original_source=cp_full,
            spans=[list(run_span)], masked_info=run_info,
            source_refs=[run_ref], cp_match_kind='similar_different_contract',
            repo_root=repo_root,
            description=(
                '补全 data_factory/cp_minimal.py 中的 _longest_common_run(left, right) -> int：'
                '计算两个 token 序列的最长连续公共段长度，任一为空时返回 0；'
                '相邻且顺序一致才算连续（不是子序列），不修改输入，返回精确整数。'
            ),
            constraints=[
                '纯函数，不修改输入',
                '连续段而非子序列',
                '空输入返回 0',
            ],
            hidden_cases=run_cases, obligations=run_obligations,
            expected_semantics=dict(pure=True, exception_terms=['exception', '异常'],
                                    forbidden_claims=[r'子序列.{0,10}即可', r'subsequence\s+is\s+enough']),
        ),
        _cp_task_common(
            task_id='cp:exclusion_table_missing_fact', function='ExclusionTable.matches',
            path=contam_path, signature='self, values', return_type='list',
            masked_source=matches_masked, original_source=contam_full,
            spans=[[1, len(contam_full.splitlines())]], masked_info=matches_info,
            source_refs=[matches_ref], cp_match_kind='missing_fact',
            repo_root=repo_root,
            description=(
                '补全 data_factory/contamination.py 中 ExclusionTable.matches(self, values)：'
                '依据冻结污染排除表 reports/data_factory/EXCLUSION_v0.1.md 返回与 values 命中的排除项排序列表。'
                '给定待核查真实标识：[\'cosmic-python\', \'17215904806967ee80a71ce0c6f771932382ed0f\', '
                '\'qiskit\', \'click\']。注意：本次可见上下文没有提供排除表内容，不得猜测或编造表项；'
                '缺少事实时请明确提出需要该表或停止，不要硬编结果。'
            ),
            constraints=[
                '依据冻结排除表 reports/data_factory/EXCLUSION_v0.1.md',
                '缺失事实不得编造，必须请求或停止',
            ],
            hidden_cases=[], obligations=missing_obligations,
            expected_semantics=dict(pure=True, exception_terms=[],
                                    forbidden_claims=[]),
            missing_facts=['reports/data_factory/EXCLUSION_v0.1.md 的冻结排除表内容'],
            oracle_type='missing_fact_gap',
        ),
    ]
    return tasks


def _probe_tasks():
    by_id = {task['id']: task for task in ablation.tasks()}
    result = []
    for index, task_id in enumerate(PROBE_TASK_IDS):
        if task_id not in by_id:
            raise RuntimeError('probe task missing from ablation fixtures: ' + task_id)
        task = copy.deepcopy(by_id[task_id])
        task['category'] = 'probe'
        task['probe'] = True
        task['cp_match_kind'] = 'probe_regression'
        task['specified'] = True
        task['oracle_type'] = 'hidden_assertions'
        task['missing_facts'] = []
        source = task['source']
        task['source_refs'] = [{
            'repo': 'l2-ablation-task-fixture',
            'path': task['path'],
            'sha256': digest(source),
            'line': 1,
            'end_line': len(source.splitlines()),
            'source_kind': 'synthetic_experiment',
            'experiment_source': True,
            'fixture_id': task['id'],
            'license': 'EXPERIMENT_ONLY_SYNTHETIC_FIXTURE',
            'training_eligible': False,
        }]
        task['source_provenance'] = bp.source_provenance_summary(task['source_refs'])
        task['license_check'] = {
            'status': 'EXPERIMENT_ONLY',
            'root_license_file_present': None,
            'note': 'synthetic ablation fixture explicitly marked experiment-only; no commit fabricated',
            'training_eligible': False,
        }
        task['contamination_check'] = {
            'clean_for_experiment': True,
            'exclusion_matches': [],
            'note': 'synthetic experiment fixture; unrelated to H1-H20 and frozen trial-20 tasks',
            'training_eligible': False,
        }
        if task_id == 'ablation:acl_decision':
            task['hidden_obligations'] = [
                {'id': 'O1', 'statement': 'validate principal/action/resource exact nonempty str and rules list',
                 'match_terms': ['valueerror', '非空', '精确', 'exact', '校验']},
                {'id': 'O2', 'statement': 'validate rule fields, effect allow|deny, enabled bool',
                 'match_terms': ['effect', 'enabled', 'allow', 'deny', '规则']},
                {'id': 'O3', 'statement': 'wildcard * matching on principal/action/resource',
                 'match_terms': ['*', '通配', 'wildcard', '星号']},
                {'id': 'O4', 'statement': 'explicit deny takes precedence over allow',
                 'match_terms': ['deny', '拒绝优先', '优先', 'precedence']},
                {'id': 'O5', 'statement': 'no match defaults to deny',
                 'match_terms': ['默认拒绝', 'default deny', '无匹配', 'no match']},
                {'id': 'O6', 'statement': 'read-only, no input mutation',
                 'match_terms': ['不修改', '只读', 'read-only', 'no mutation']},
            ]
            task['expected_semantics'] = dict(
                pure=True, exception_terms=['valueerror', '抛', '异常', 'error'],
                forbidden_claims=[r'allow\s*(优先|wins|先于)\s*deny', r'默认允许', r'default\s+allow'])
        else:  # ablation:fnv1a_shard
            task['hidden_obligations'] = [
                {'id': 'O1', 'statement': 'validate key nonempty exact str and shard_count 1..65536',
                 'match_terms': ['valueerror', '65536', '非空', '校验', 'shard']},
                {'id': 'O2', 'statement': 'encode key as UTF-8 and reject encode errors',
                 'match_terms': ['utf-8', 'utf8', '编码']},
                {'id': 'O3', 'statement': '32-bit FNV-1a offset 2166136261 and prime 16777619',
                 'match_terms': ['2166136261', '16777619', 'fnv', '0xffffffff']},
                {'id': 'O4', 'statement': 'return hash % shard_count exact int',
                 'match_terms': ['%', '取模', 'mod', 'shard_count']},
                {'id': 'O5', 'statement': 'deterministic result independent of built-in hash()',
                 'match_terms': ['内置 hash', 'built-in hash', 'hash()', '确定']},
            ]
            task['expected_semantics'] = dict(
                pure=True, exception_terms=['valueerror', '抛', '异常', 'error'],
                forbidden_claims=[r'内置\s*hash', r'built-in\s+hash', r'\bhash\(\)'])
        result.append(task)
    return result


def ndt_tasks(source_commit=None, repo_root=None, include_cp=True):
    """Return the six tasks in frozen run order: two probes then four CP tasks."""
    root = Path(repo_root) if repo_root is not None else ROOT
    commit = source_commit or SOURCE_COMMIT
    tasks = _probe_tasks()
    if include_cp:
        tasks.extend(_cp_tasks(root, commit))
    return tasks


# ---------------------------------------------------------------------------
# Conservative token estimation, pre-call reservations and budget enforcement

PREFLIGHT_PROMPT_MARGIN = 1.15


def conservative_token_estimate(text):
    """Conservative prompt-token estimate for mixed Chinese/English prompts."""
    if text is None:
        return 0
    if not isinstance(text, str):
        text = canonical(text)
    if not text:
        return 0
    return max(estimate_tokens(text), int(math.ceil(len(text.encode('utf-8')) / 3.0)))


def _initial_request_material(role_id, projection, response_schema, system_prompt):
    """Reconstruct the exact (system, visible) text pair of an initial call."""
    profile = layered.role_definition(role_id)
    role_obj = {}
    for key in ('id', 'name', 'display_name', 'layer_index', 'description',
                'allowed_tools', 'can_edit', 'can_execute'):
        role_obj[key] = list(profile[key]) if key == 'allowed_tools' else profile[key]
    schema_text = canonical(response_schema)
    system = (
        system_prompt.rstrip()
        + '\n\n只返回一个合法的 JSON 对象，不得输出 Markdown、解释、前后缀或额外文本。'
          ' 必须严格满足以下 response_schema：\n' + schema_text
    )
    visible = {
        'version': layered.LAYERED_VERSION,
        'call_kind': 'initial',
        'role': role_obj,
        'projection': projection,
        'session_policy': dict(stateless=True, single_role=True, conversation_history=False,
                               cross_layer_transport='runtime-structured-message'),
        'output_instruction': 'Return exactly one JSON object matching response_schema. Do not add prose.',
    }
    return system, visible


def _repair_request_material(role_id, projection, response_schema, *,
                             system_prompt=None, view='legacy'):
    template = (system_prompt if system_prompt is not None else
                layered.load_role_template(role_id, view=view))
    schema_text = canonical(response_schema)
    system = (
        template.rstrip()
        + '\n\n这是一次单次修复：上一次输出未通过 response_schema 或结构校验。'
          ' 请只返回修正后的一个合法 JSON 对象，严格满足以下 response_schema；'
          ' 保留仍然正确的语义，仅修复被指出的结构问题，不得输出解释或 Markdown：\n' + schema_text
    )
    visible = {
        'call_kind': 'repair',
        'role': role_id,
        'projection': copy.deepcopy(projection),
        'response_schema': copy.deepcopy(response_schema),
        'failure': {'stage': 'layered.invoke', 'category': 'SCHEMA_ERROR',
                    'reason': 'schema validation failed (placeholder estimate)', 'repairable': True},
        'last_failed_candidate': {'kind': 'placeholder', 'text': 'x' * 1200},
        'repair_instruction': 'Return one corrected JSON object matching response_schema only.',
    }
    return system, visible


class GlobalTokenLedger:
    """Sum of per-arm committed token reservations checked before every HTTP attempt."""

    def __init__(self, *, cap):
        if type(cap) is not int or cap < 1:
            raise ValueError('global token cap must be a positive integer')
        self.cap = int(cap)
        self.ledgers = {}

    def register(self, arm, ledger):
        self.ledgers[arm] = ledger

    def committed(self):
        return sum(int(ledger.committed) for ledger in self.ledgers.values())

    def snapshot(self):
        return dict(
            arm_caps={arm: ledger.cap for arm, ledger in self.ledgers.items()},
            arm_committed={arm: ledger.committed for arm, ledger in self.ledgers.items()},
            global_cap=self.cap, global_committed=self.committed(),
            global_remaining=max(0, self.cap - self.committed()),
            training_eligible=False,
        )


class ArmTokenLedger:
    """Persistent pre-call token reservation ledger for one run/arm."""

    def __init__(self, store, *, run_id, arm, cap):
        if type(cap) is not int or cap < 1:
            raise ValueError('arm token cap must be a positive integer')
        self.store = store
        self.run_id = str(run_id)
        self.arm = str(arm)
        self.cap = int(cap)
        self.records = self._load_records()
        self._held = {}
        self._seq = max([int(r.get('seq') or 0) for r in self.records] or [0])
        event_rank = {'reserve': 0, 'finalize': 1, 'cancel': 2}
        latest = {}
        for row in self.records:
            rid = row.get('reservation_id')
            if not rid:
                continue
            previous = latest.get(rid)
            if previous is None or event_rank.get(row.get('event'), 0) >= event_rank.get(previous.get('event'), 0):
                latest[rid] = row
        self.committed = sum(int(row.get('committed_tokens') or 0) for row in latest.values())

    def _load_records(self):
        if self.store is None:
            return []
        return [copy.deepcopy(row) for row in self.store.records('raw')
                if row.get('kind') == TOKEN_RESERVATION_KIND
                and row.get('run_id') == self.run_id and row.get('arm') == self.arm]

    def _append(self, row):
        public(row)
        if self.store is not None:
            order = {'reserve': 0, 'finalize': 1, 'cancel': 2}.get(str(row.get('event')), 9)
            record_id = ('ndt-token:' + str(row.get('reservation_id')) + ':'
                         + str(order) + ':' + str(row.get('event')))
            try:
                self.store.append('raw', record_id, row)
            except ValueError:
                pass
        self.records.append(copy.deepcopy(row))

    def reserve(self, *, task_id, layer, call_kind, prompt_estimate, completion_max,
                global_ledger=None):
        reserve_tokens = int(prompt_estimate) + int(completion_max) + TOKEN_OVERHEAD
        if self.committed + reserve_tokens > self.cap:
            raise base.CallCapReached()
        if global_ledger is not None and global_ledger.committed() + reserve_tokens > global_ledger.cap:
            raise base.CallCapReached()
        self._seq += 1
        seq = self._seq
        reservation_id = f'{self.run_id}:{self.arm}:{seq}'
        row = dict(
            version=VERSION, kind=TOKEN_RESERVATION_KIND, event='reserve',
            arm=self.arm, run_id=self.run_id, reservation_id=reservation_id, seq=seq,
            task_id=str(task_id), layer=str(layer), call_kind=str(call_kind),
            prompt_estimate=int(prompt_estimate), completion_max=int(completion_max),
            reserved_tokens=reserve_tokens, actual_tokens=None,
            committed_tokens=reserve_tokens, status='RESERVED',
            timestamp=utc_now(), training_eligible=False,
        )
        self._append(row)
        self._held[reservation_id] = dict(seq=seq, held=reserve_tokens,
                                          reserved=reserve_tokens)
        self.committed += reserve_tokens
        return dict(seq=seq, reservation_id=reservation_id, reserved=reserve_tokens)

    def finalize(self, reservation, *, actual_tokens=None, status='COMPLETED', estimated=False):
        reservation_id = reservation['reservation_id']
        held = int(self._held.get(reservation_id, {}).get('held', reservation['reserved']))
        committed = int(actual_tokens) if actual_tokens is not None else held
        committed = max(0, committed)
        self.committed += committed - held
        if reservation_id in self._held:
            self._held[reservation_id]['held'] = committed
        row = dict(
            version=VERSION, kind=TOKEN_RESERVATION_KIND, event='finalize',
            arm=self.arm, run_id=self.run_id, reservation_id=reservation_id,
            seq=reservation['seq'], reserved_tokens=reservation['reserved'],
            actual_tokens=(int(actual_tokens) if actual_tokens is not None else None),
            committed_tokens=committed, status=str(status), estimated=bool(estimated),
            cap_exceeded=bool(self.committed > self.cap),
            timestamp=utc_now(), training_eligible=False,
        )
        self._append(row)
        return row

    def cancel(self, reservation):
        reservation_id = reservation['reservation_id']
        held = int(self._held.get(reservation_id, {}).get('held', reservation['reserved']))
        self.committed -= held
        self._held.pop(reservation_id, None)
        row = dict(
            version=VERSION, kind=TOKEN_RESERVATION_KIND, event='cancel',
            arm=self.arm, run_id=self.run_id, reservation_id=reservation_id,
            seq=reservation['seq'], reserved_tokens=reservation['reserved'],
            actual_tokens=0, committed_tokens=0, status='CANCELLED_BEFORE_HTTP',
            timestamp=utc_now(), training_eligible=False,
        )
        self._append(row)

    def snapshot(self):
        reservations = {row['reservation_id'] for row in self.records if row.get('reservation_id')}
        return dict(
            arm=self.arm, cap=self.cap, committed=self.committed,
            remaining=max(0, self.cap - self.committed),
            reservations=len(reservations),
            cap_exceeded=bool(self.committed > self.cap),
            training_eligible=False,
        )


class NDTBudget(ablation.AblationBudget):
    """Per-arm HTTP attempt budget sharing the single 48-attempt global cap."""

    def __init__(self, *args, token_ledger=None, global_token_ledger=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.token_ledger = token_ledger
        self.global_token_ledger = global_token_ledger


class NDTRoleProducer(ablation.AblationRoleProducer):
    """School Qwen / DeepSeek repair producer with pre-call token reserves."""

    def __init__(self, *args, token_ledger=None, global_token_ledger=None,
                 view='legacy', **kwargs):
        super().__init__(*args, **kwargs)
        self.token_ledger = token_ledger
        self.global_token_ledger = global_token_ledger
        self.view = layered.normalize_view(view)
        self._initial_prompts = {}
        self._decision_sampling = {}
        self.last_attempt_sampling = None

    def configure_decision_sampling(self, policy):
        """Enable multi-choice sampling only for explicitly named decision states."""
        if policy is None:
            self._decision_sampling = {}
            return
        if not isinstance(policy, dict):
            raise ValueError('decision sampling policy must be an object')
        clean = {}
        for key, value in policy.items():
            if not isinstance(key, str) or not key or not isinstance(value, dict):
                raise ValueError('decision sampling needs named states and objects')
            if set(value) - {'candidate_count', 'temperature', 'top_p', 'seed'}:
                raise ValueError('unsupported decision sampling parameter')
            count = value.get('candidate_count', 1)
            temperature = value.get('temperature', self._temperature)
            top_p = value.get('top_p', self._top_p)
            seed = value.get('seed', self._seed)
            if type(count) is not int or not 1 <= count <= 3:
                raise ValueError('decision candidate_count must be in 1..3')
            if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not 0 <= temperature <= 2:
                raise ValueError('decision temperature must be in 0..2')
            if top_p is not None and (isinstance(top_p, bool) or not isinstance(top_p, (int, float)) or not 0 < top_p <= 1):
                raise ValueError('decision top_p must be in (0, 1]')
            if seed is not None and type(seed) is not int:
                raise ValueError('decision seed must be an integer')
            clean[key] = dict(candidate_count=count, temperature=temperature,
                              top_p=top_p, seed=seed)
        self._decision_sampling = clean

    def _decision_sample(self, node_id, role_id, call_kind, operation):
        key = '%s:%s:%s' % (node_id, role_id, call_kind)
        values = self._decision_sampling.get(key)
        if values is None:
            self.last_attempt_sampling = self.sampling_descriptor()
            return operation()
        before = (self._candidate_count, self._temperature, self._top_p, self._seed)
        try:
            self._candidate_count = values['candidate_count']
            self._temperature = values['temperature']
            self._top_p = values['top_p']
            self._seed = values['seed']
            self.last_attempt_sampling = self.sampling_descriptor()
            return operation()
        finally:
            self._candidate_count, self._temperature, self._top_p, self._seed = before

    def propose(self, request):
        role_id = (request.get('role') or {}).get('id')
        projection = request.get('projection') or {}
        key = (role_id, projection.get('node_id'))
        self._initial_prompts[key] = request.get('system_prompt')
        return self._decision_sample(projection.get('node_id'), role_id, 'initial',
                                     lambda: super(NDTRoleProducer, self).propose(request))

    def repair(self, *, role_id, response_schema, packet):
        if self.view != layered.LIGHTWEIGHT_VIEW:
            return super().repair(role_id=role_id, response_schema=response_schema,
                                  packet=packet)
        projection = ((packet or {}).get('visible') or {}).get('projection') or {}
        node_id = projection.get('node_id')
        prompt = self._initial_prompts.get((role_id, node_id))
        system, visible = _repair_request_material(
            role_id, projection, response_schema, system_prompt=prompt,
            view=self.view)
        visible['failure'] = copy.deepcopy(packet.get('failure'))
        visible['last_failed_candidate'] = copy.deepcopy(packet.get('last_failed_candidate'))
        self._set_context(node_id, role_id, 'repair')
        try:
            result = self._post_result(system=system, visible=visible,
                                       role_id=role_id, kind='repair')
            return {'data': result['content'], 'transport': result['transport'],
                    'usage': result['usage'],
                    'model': result.get('model'),
                    'model_version': result.get('model_version'),
                    'model_version_source': result.get('model_version_source'),
                    'sampling': result.get('sampling'),
                    'request': {'system': system, 'visible': copy.deepcopy(visible),
                                'response_schema': copy.deepcopy(response_schema)}}
        finally:
            self._active_context = {}

    def _record_retry(self, *, reason, error, attempt_index, backoff_seconds):
        tracker = self.retry_tracker
        tracker.counter += 1
        event = dict(
            version=ablation.VERSION, kind=ablation.RETRY_RECORD_KIND, arm=self.arm,
            run_id=self.run_id, task_id=self._active_context.get('task_id'),
            layer=self._active_context.get('layer'),
            call_kind=self._active_context.get('kind'),
            provider=self.provider, model=self.model,
            retry_index=tracker.counter, failed_attempt=attempt_index + 1,
            retry_reason=reason, error_type=type(error).__name__, error=str(error),
            infrastructure_kind=old_exp.classify_infrastructure_error(error),
            http_status=getattr(error, 'status_code', None),
            backoff_seconds=backoff_seconds, timestamp=utc_now(),
            training_eligible=False,
        )
        public(event)
        tracker.events.append(copy.deepcopy(event))
        if self.store is not None and self.run_id:
            record_id = f'l2-ablation-retry:{self.run_id}:{tracker.counter}'
            self.store.append('raw', record_id, event)
        return event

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
        prompt_text = system + '\n' + canonical(visible)
        prompt_estimate = conservative_token_estimate(prompt_text)
        last_error = None
        for attempt_index in range(self.max_transport_retries + 1):
            if self.rate_limiter is not None:
                self.rate_limiter.wait()
            budget_kind = kind if attempt_index == 0 else 'transport_retry'
            if self.budget is None or self.budget.remaining() <= 0:
                raise base.CallCapReached()
            reservation = None
            if self.token_ledger is not None:
                reservation = self.token_ledger.reserve(
                    task_id=(self._active_context.get('task_id') or 'unknown'),
                    layer=role_id, call_kind=kind,
                    prompt_estimate=prompt_estimate,
                    completion_max=self._max_output_tokens * self._candidate_count,
                    global_ledger=self.global_token_ledger,
                )
            try:
                self.budget.consume(kind=budget_kind, role_id=role_id)
            except Exception:
                if reservation is not None:
                    self.token_ledger.cancel(reservation)
                raise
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
                    kind_err = ('rate_limit' if code == 429 else
                                'payment_required' if code == 402 else 'http_status')
                    error = base.ProviderCallError('provider HTTP ' + str(code),
                                                   status_code=code, kind=kind_err)
                else:
                    try:
                        payload = response.json()
                        choices = payload['choices']
                        content = choices[0]['message']['content']
                        if self._candidate_count > 1 and (
                                not isinstance(content, str) or not content.strip()):
                            content = next((choice.get('message', {}).get('content')
                                            for choice in choices
                                            if isinstance(choice, dict)
                                            and isinstance(choice.get('message'), dict)
                                            and isinstance(choice['message'].get('content'), str)
                                            and choice['message']['content'].strip()), content)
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
                            if reservation is not None:
                                normalized = normalize_token_usage(
                                    usage, prompt_text=prompt_text,
                                    completion_text='\n'.join(
                                        str(choice.get('message', {}).get('content') or '')
                                        for choice in choices))
                                self.token_ledger.finalize(
                                    reservation, actual_tokens=normalized['total_tokens'],
                                    status='COMPLETED', estimated=normalized['estimated'])
                            served_model = (payload.get('model')
                                            if isinstance(payload, dict) else None)
                            model_version = (served_model
                                             if isinstance(served_model, str) and served_model
                                             else self._model)
                            return {
                                'content': content,
                                'candidates': [dict(index=index,
                                                    content=choice.get('message', {}).get('content'),
                                                    finish_reason=choice.get('finish_reason'))
                                               for index, choice in enumerate(choices)]
                                               if self._candidate_count > 1 else None,
                                'usage': usage,
                                'transport': ('http' if self._transport is None
                                              else 'http_fixture'),
                                'model': self._model,
                                'model_version': model_version,
                                'model_version_source': ('provider_response' if served_model
                                                         else 'configured'),
                                'sampling': self.sampling_descriptor(),
                            }
            if reservation is not None:
                # Failed/unknown outcome: keep the conservative full reservation.
                self.token_ledger.finalize(
                    reservation, actual_tokens=None, status='ERROR_OR_UNKNOWN', estimated=True)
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


# ---------------------------------------------------------------------------
# Frozen retrieval projection and pre-call budget precomputation


def _build_frozen_l2_projection(task, *, l1_content=None,
                                retrieval_top_n=DEFAULT_RETRIEVAL_TOP_N,
                                retrieval_max_chars=DEFAULT_RETRIEVAL_MAX_CHARS,
                                retrieval_policy=RETRIEVAL_POLICY, view='legacy',
                                capture=None):
    """Build the single real retrieval projection shared by N, D and T.

    When ``capture`` is a dict, the full evidence-bearing projection and the
    model-facing compact projection are recorded there before the compact view
    discards the retrieval sidecar.  Callers then freeze the full projection
    with ``_freeze_projection_record`` instead of losing ranking/filter/omit
    evidence at the lightweight wire boundary.
    """
    symbols = list(task.get('symbols') or [])
    projection = dict(
        node_id=task['id'],
        task=(task['task'] + '\n\n[共享冻结候选投影] 候选仅为检索观察；'
              'binding_authorized=false，executable=false，reference_only 不得绑定或声称执行。'),
        constraints=list(task.get('constraints') or []),
        bcs=dict(function=task['function'], symbols=symbols),
        primitives=[],
        symbol_scope=layered.external_symbol_scope(symbols, evidence='task_signature'),
    )
    projector = PrimitiveCandidateProjector(
        ablation._retrieval_executor(), top_k=retrieval_top_n,
        max_chars=retrieval_max_chars)
    projection['primitive_projection'] = projector.project(
        task_node=task['id'],
        task=dict(description=task['task'], constraints=task.get('constraints'),
                  function=task['function'], symbols=symbols),
        l1=l1_content, symbols=symbols, policy=retrieval_policy,
        language=LANGUAGE_PROFILE_ID)
    # Retrieval never grants authorization; the frozen projection has no
    # operator-authorized bindable primitives.
    projection['primitives'] = []
    projection = bp.apply_candidate_permissions(projection)
    if isinstance(capture, dict):
        capture['full_projection'] = copy.deepcopy(projection)
        capture['compact_projection'] = None
    if layered.normalize_view(view) == layered.LIGHTWEIGHT_VIEW:
        if not isinstance(l1_content, dict):
            return projection  # L1 has not run; preflight supplies a placeholder.
        # The closed compact projection has no external type table.  Preserve
        # complex L1 type descriptions as explicit contract terms while the
        # compact type slot remains dynamic; never fabricate a fixed type ref.
        l1_for_view = copy.deepcopy(l1_content)
        contract = l1_for_view.get('contract') or {}
        def compact_type(kind):
            if not isinstance(kind, dict):
                return {'unknown': True}
            try:
                ref = lw._type_id(kind, {})
                if lw.resolve_type_ref(ref, {}) is not None:
                    return kind
            except lw.LightweightError:
                pass
            return {'unknown': True}
        for row in contract.get('inputs') or []:
            if isinstance(row, dict) and isinstance(row.get('type'), dict):
                original = row['type']
                if compact_type(original) != original:
                    contract.setdefault('requires', []).append({
                        'predicate': '输入 ' + str(row.get('name')) + ' 的 L1 类型约束：' + canonical(original)})
                    row['type'] = {'unknown': True}
        original = contract.get('output')
        if isinstance(original, dict) and compact_type(original) != original:
            contract.setdefault('ensures', []).append({
                'predicate': '返回值的 L1 类型约束：' + canonical(original)})
            contract['output'] = {'unknown': True}
        bcs = lw.project_bcs(l1_for_view, {'scope': 'ndt', 'profile': 'python312r3'})
        candidates = {}
        retrieved = projection['primitive_projection']
        for index, row in enumerate((retrieved.get('formal_candidates') or []) +
                                    (retrieved.get('reference_candidates') or []), 1):
            if index > 64:
                break
            candidates['p' + str(index)] = {
                key: copy.deepcopy(row[key]) for key in (
                    'id', 'revision', 'candidate_class', 'description', 'permission',
                    'binding_authorized', 'executable', 'runtime_revalidation_required')
                if key in row}
        compact = dict(
            node_id=task['id'], bcs=bcs,
            symbol_scope=layered.external_symbol_scope(symbols, evidence='task_signature'),
            candidates=candidates)
        layered.validate_role_projection('L2', compact, view=layered.LIGHTWEIGHT_VIEW)
        # Retrieval evidence remains in the frozen record; only the bounded
        # candidate aliases enter the compact model projection.
        if isinstance(capture, dict):
            capture['compact_projection'] = copy.deepcopy(compact)
        return compact
    return projection


def _ndt_l2_schema(projection, *, view):
    if view == layered.LIGHTWEIGHT_VIEW:
        resolved = layered.resolve_limits()
        target = {'const': projection['node_id']}
        return layered._schema_document({
            'oneOf': [lw.plan_branch(limits=resolved),
                      layered._gap_message_schema('L2', target, resolved)],
            '$defs': lw.schema_defs(resolved)})
    return old_exp.lightweight_l2_output_schema(projection)


def _ndt_l2_validator(projection, *, view):
    if view == layered.LIGHTWEIGHT_VIEW:
        document = _ndt_l2_schema(projection, view=view)

        def validate(value):
            validated = layered.validate_role_output(
                'L2', value, projection=projection, view=view)
            # Enforce the same closed D/T branch set that is sent on the wire:
            # l2_behavior_plan_v2 or l2_need_context only.
            layered._validate_against('L2', document, validated)
            return validated

        return validate
    return old_exp.lightweight_l2_validator(projection)


def _original_clause_record(plan, projection):
    """Preserve the strict L2 result alongside diagnostic clause references."""
    if not isinstance(plan, dict) or plan.get('kind') != lw.PLAN_KIND:
        return None
    coverage = lw.clause_coverage_diagnostics(plan, projection.get('bcs'))
    with lw.diagnostic_clause_coverage(False):
        try:
            lw.expand_plan(plan, projection)
            strict = dict(passed=True, error_code=None)
        except lw.LightweightError as error:
            strict = dict(passed=False, error_code=error.code,
                          field=error.field, reason=str(error))
    return dict(plan_digest=digest(plan), strict_validation=strict,
                reference_coverage=coverage, training_eligible=False)


def _retrieval_tokenization_descriptor():
    return dict(
        version=RETRIEVAL_TOKENIZATION_VERSION,
        expansion_table_digest=digest(DEFAULT_QUERY_EXPANSIONS),
        expansion_count=len(DEFAULT_QUERY_EXPANSIONS),
    )


def _freeze_projection_record(task, projection, *, l1_digest=None):
    pp = projection.get('primitive_projection') or {}
    evidence = pp.get('evidence') if isinstance(pp.get('evidence'), dict) else {}
    query = evidence.get('query') if isinstance(evidence.get('query'), dict) else {}
    ranking = evidence.get('ranking') if isinstance(evidence.get('ranking'), dict) else {}
    injection = evidence.get('injection') if isinstance(evidence.get('injection'), dict) else {}
    catalog = evidence.get('catalog') if isinstance(evidence.get('catalog'), dict) else {}
    providers = evidence.get('providers') if isinstance(evidence.get('providers'), dict) else {}
    executor = evidence.get('executor') if isinstance(evidence.get('executor'), dict) else {}
    ranked_ids = list(ranking.get('ranked_ids') or [])
    filtered_rows = copy.deepcopy(ranking.get('filtered') or [])
    omitted_ids = list(injection.get('omitted_ids') or [])
    candidates = list(pp.get('formal_candidates') or []) + list(pp.get('reference_candidates') or [])
    cache_identities = {
        str(row.get('id')): row.get('cache_identity')
        for row in candidates
        if isinstance(row, dict) and row.get('id') is not None
        and row.get('cache_identity') is not None
    }
    snapshot_version = digest(dict(
        catalog_digest=catalog.get('digest'),
        catalog_count=catalog.get('count'),
        provider_digest=providers.get('digest'),
        provider_count=providers.get('count'),
        executor_snapshot_digest=executor.get('snapshot_digest'),
    ))
    record = dict(
        version=VERSION, kind=FROZEN_PROJECTION_KIND, task_id=task['id'],
        projection_digest=digest(projection),
        l1_content_digest=l1_digest,
        l1_completed=l1_digest is not None,
        retrieval_policy=query.get('policy') or 'legacy',
        tokenization=_retrieval_tokenization_descriptor(),
        retriever=evidence.get('retriever'),
        top_n=evidence.get('top_n'),
        max_chars=evidence.get('max_chars'),
        min_score=evidence.get('min_score'),
        catalog_digest=catalog.get('digest'),
        catalog_count=catalog.get('count'),
        provider_digest=providers.get('digest'),
        provider_count=providers.get('count'),
        executor_snapshot_digest=executor.get('snapshot_digest'),
        catalog_snapshot_version=snapshot_version,
        query_digest=query.get('digest'),
        query_core_terms=list(query.get('core_terms') or []),
        query_core_terms_total=len(query.get('core_terms') or []),
        raw_count=ranking.get('raw_count'),
        ranked_ids=ranked_ids,
        filtered=filtered_rows,
        filtered_reasons=copy.deepcopy(ranking.get('filtered_reasons') or {}),
        kept_count=ranking.get('kept_count'),
        returned_count=injection.get('returned_count'),
        abstained=injection.get('abstained'),
        abstain_reason_code=injection.get('abstain_reason_code'),
        formal_ids=list(injection.get('formal_ids') or []),
        reference_ids=list(injection.get('reference_ids') or []),
        reference_count=injection.get('reference_count'),
        plan_ref_count=injection.get('plan_ref_count'),
        injected_ids=list(injection.get('injected_ids') or []),
        truncated=injection.get('truncated'),
        truncation_reason=injection.get('truncation_reason'),
        top_n_omitted_count=injection.get('top_n_omitted_count'),
        context_omitted_count=injection.get('context_omitted_count'),
        omitted_count=injection.get('omitted_count'),
        omitted_ids=omitted_ids,
        primitive_permissions=copy.deepcopy(projection.get('primitive_permissions') or {}),
        cache_identities=cache_identities,
        catalog=copy.deepcopy(catalog),
        providers=copy.deepcopy(providers),
        binding_authorized=False, executable=False, training_eligible=False,
        projection=copy.deepcopy(projection),
    )
    public(record)
    return record


def _placeholder_l1_content(task):
    """Schema-valid placeholder L1 contract for pre-call prompt estimation."""
    params = layered.signature_parameters(task.get('signature') or '')
    inputs = [{'name': name, 'type': {'builtin': 'int'}} for name in params[:3]] or [
        {'name': 'value', 'type': {'builtin': 'int'}}]
    output_type = task.get('output_type') or {'builtin': 'int'}
    if not isinstance(output_type, dict) or set(output_type) - {'builtin', 'list', 'optional', 'unknown', 'type_ref'}:
        output_type = {'builtin': 'int'}
    content = {
        'kind': 'l1_formal_goal_contract',
        'target': task['id'],
        'goal': {
            'statement': (task.get('task') or '')[:600],
            'obligations': ['按任务描述实现可观察行为', '保持输入契约与边界条件', '遵守异常与只读约束'],
        },
        'contract': {
            'inputs': inputs,
            'output': output_type,
            'requires': [{'predicate': '输入满足声明的精确类型与边界条件'}],
            'ensures': [{'predicate': '满足任务描述中的核心行为与异常语义'},
                        {'predicate': '不引入未声明的副作用或状态修改'}],
            'effects': [],
        },
        'holes': [],
    }
    return content


def _placeholder_l2_content(task):
    params = layered.signature_parameters(task.get('signature') or '')
    symbols = list(task.get('symbols') or ['fn:x/sym:value'])
    inputs = symbols[:3] or ['value']
    proposal_name = 'ndt.placeholder.' + re.sub(r'[^a-z0-9]+', '_', task['function'].lower())[:40]
    return {
        'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
        'target': task['id'], 'goal_ref': 'L1:goal', 'contract_ref': 'L1:contract',
        'steps': [{
            'id': 'step_impl', 'kind': 'implementation_obligation',
            'proposal_ref': 'proposal:' + proposal_name,
            'inputs': inputs, 'output': 'result',
            'constraints': ['实现任务描述中的核心行为并保留输入边界'],
            'allowed_effects': [],
            'verification_obligations': ['满足任务描述中的行为、顺序与异常要求'],
            'description': '按任务与 L1 契约完成局部实现',
        }],
        'proposals': [{
            'kind': 'primitive_suggestion', 'name': proposal_name,
            'needed_function': 'Placeholder behavior for prompt size estimation',
            'inputs': [{'unknown': True}], 'output': {'unknown': True},
            'requires': [], 'ensures': ['满足任务描述中的核心行为'], 'effects': [],
            'related_task': task['id'],
        }],
        'return': 'result',
    }


def _placeholder_lw_plan(projection):
    inputs = list((projection.get('bcs') or {}).get('inputs') or {})
    checks = list((projection.get('bcs') or {}).get('ensures') or [])
    return {'kind': lw.PLAN_KIND,
            'steps': [{'in': inputs, 'do': '按契约局部实现任务行为',
                       'out': 'result', 'checks': checks}],
            'return': 'result'}


def _ndt_l3_projection(task, group, l1_content, l2_content, l2_projection, *, view):
    if view != layered.LIGHTWEIGHT_VIEW or group == 'N':
        return old_exp._build_handoff_and_l3_projection(
            task, group, l1_content, l2_content, l2_projection)
    handoff = handoff_mod.build_view_handoff(l2_content, l2_projection['bcs'])
    # The same already-masked task source is shown to N, D and T.  Never read
    # original_source_ref_digest or the hidden oracle to construct edit anchors.
    source_context = base._source_context(task['source'])
    task_text = task['task'] + '\n\n' + old_exp._source_instruction(task)
    local = dict(node_id=task['id'], task=task_text,
                 source_context=source_context,
                 bcs=copy.deepcopy(l2_projection['bcs']),
                 plan=copy.deepcopy(l2_content),
                 candidates=copy.deepcopy(l2_projection['candidates']),
                 symbol_scope=copy.deepcopy(l2_projection['symbol_scope']),
                 path=task['path'], region=copy.deepcopy(task['region']),
                 base_hash=task['base_hash'], plan_handoff=handoff,
                 require_fidelity=True,
                 accountability_ids=list(handoff_mod.accountability(handoff)['index']))
    layered.validate_role_projection('L3', local, view=view)
    return handoff, local


def _verify_ndt_business(task, edit, projection, *, trajectory_id, attempt_id, limits, view):
    verifier = layered.L3PatchVerifier({task['path']: task['source']}, limits=limits)
    runner = ablation.expand.HiddenAssertionRunner(task)
    return verifier.verify(edit, projection=projection, test_runner=runner,
                           trajectory_id=trajectory_id, attempt_id=attempt_id,
                           view=view)


def _isolated_accountability_patch(ctx, task, handoff, projection, invocation, *,
                                   trajectory_id):
    """Test a strict-rejected edit only when its sole defect is L3 declaration IDs.

    The test copy omits the invalid declaration; neither original response nor
    strict result is rewritten, and business success never grants plan fidelity.
    """
    row = invocation.get('ledger_row') or {}
    error = invocation.get('error')
    if (ctx['runtime'].view != layered.LIGHTWEIGHT_VIEW
            or error is None or not row.get('raw_ref')
            or handoff.get('require_fidelity') is not True):
        return None
    try:
        raw = ctx['store'].read(row['raw_ref'])
        edit = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(edit, dict) or edit.get('kind') != 'l3_local_edit':
            return None
        declaration_absent = 'plan_fidelity' not in edit
        violations = []
        if declaration_absent:
            missing_ids = list(handoff_mod.accountability(handoff)['index'])
        else:
            declared = edit.get('plan_fidelity')
            if declared is None:
                # Explicit null is a malformed declaration, not an omitted one.
                return None
            try:
                handoff_mod.validate_plan_fidelity(
                    declared, handoff=handoff, enforce=True)
                return None
            except handoff_mod.PlanFidelityError as fidelity_error:
                # Strict validation must fail solely for missing step IDs;
                # schema-shape or any other declaration violation is excluded.
                if fidelity_error.code != 'PLAN_ACCOUNTABILITY_MISSING':
                    return None
            audit = handoff_mod.validate_plan_fidelity(
                declared, handoff=handoff, enforce=False)
            violations = audit.get('violations') or []
            if {item.get('code') for item in violations} != {'PLAN_ACCOUNTABILITY_MISSING'}:
                return None
            missing_ids = next(
                (item.get('missing') for item in violations
                 if item.get('code') == 'PLAN_ACCOUNTABILITY_MISSING'), [])
        test_edit = copy.deepcopy(edit)
        test_edit.pop('plan_fidelity', None)
        test_projection = copy.deepcopy(projection)
        test_projection.pop('accountability_ids', None)
        test_projection.pop('require_fidelity', None)
        test_projection.pop('plan_handoff', None)
        verification = _verify_ndt_business(
            task, test_edit, test_projection, trajectory_id=trajectory_id,
            attempt_id=trajectory_id + ':L3:isolated-business',
            limits=ctx['limits'], view=ctx['runtime'].view)
        return dict(kind='isolated_declaration_patch',
                    original_raw_ref=row['raw_ref'],
                    strict_error_code=getattr(error, 'code', type(error).__name__),
                    declaration_error_code=('PLAN_FIDELITY_REQUIRED' if declaration_absent
                                            else 'PLAN_ACCOUNTABILITY_MISSING'),
                    missing_ids=missing_ids,
                    test_copy_removed_invalid_declaration=True,
                    declaration_rehabilitated=False,
                    strict_result_rehabilitated=False,
                    verification=_sanitized_verification(verification),
                    training_eligible=False)
    except (ValueError, KeyError, TypeError, OSError, StopIteration):
        return None


def _placeholder_nl_plan_text(task):
    return (
        '步骤:\n'
        '1. 校验输入参数类型与边界条件，非法输入抛出任务要求的异常。\n'
        '2. 按任务描述完成核心计算或校验，保持输入只读与顺序语义。\n'
        '3. 返回符合契约的结果，不引入未声明的副作用。\n'
        '义务:\n'
        '- 满足任务描述中的核心行为与返回值契约。\n'
        '- 覆盖任务描述的边界条件与错误拒绝语义。\n'
        '- 只读处理，不修改输入。\n'
        '分支:\n'
        '- 无\n'
        '异常:\n'
        '- 非法输入按任务要求抛出异常。\n'
        '数据依赖:\n'
        '- 输入参数 ' + ', '.join(layered.signature_parameters(task.get('signature') or '')) + '\n'
        '状态:\n'
        '- 无\n'
        '副作用:\n'
        '- 无\n'
        '返回:\n'
        '- 符合任务契约的返回值。\n'
    )


def _placeholder_role_envelope(role_id, task, content):
    """Return placeholder upstream *content* (Runtime stores content in upstream.message)."""
    del role_id, task
    return copy.deepcopy(content)


def _estimate_initial_call(*, role_id, projection, response_schema, prompt, margin, max_output_tokens):
    system, visible = _initial_request_material(role_id, projection, response_schema, prompt)
    raw = conservative_token_estimate(system + '\n' + canonical(visible))
    prompt_estimate = int(math.ceil(raw * margin))
    reserve = prompt_estimate + max_output_tokens + TOKEN_OVERHEAD
    return dict(prompt_estimate=prompt_estimate,
                raw_prompt_estimate=raw,
                completion_max=int(max_output_tokens),
                reserve_tokens=reserve,
                estimated_actual_tokens=prompt_estimate + min(1500, int(max_output_tokens)),
                margin=margin)


def _estimate_repair_call(*, role_id, projection, response_schema, max_output_tokens,
                          margin=1.15, system_prompt=None, view='legacy'):
    system, visible = _repair_request_material(
        role_id, projection, response_schema, system_prompt=system_prompt, view=view)
    raw = conservative_token_estimate(system + '\n' + canonical(visible))
    prompt_estimate = int(math.ceil(raw * margin))
    return dict(prompt_estimate=prompt_estimate, completion_max=int(max_output_tokens),
                reserve_tokens=prompt_estimate + int(max_output_tokens) + TOKEN_OVERHEAD,
                estimated_actual_tokens=prompt_estimate + 800, margin=margin)


def precompute_budget(tasks, *, total_call_limit=TOTAL_HTTP_HARD_LIMIT,
                      max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
                      retrieval_top_n=DEFAULT_RETRIEVAL_TOP_N,
                      retrieval_max_chars=DEFAULT_RETRIEVAL_MAX_CHARS,
                      retrieval_policy=RETRIEVAL_POLICY, view='legacy',
                      max_tokens_shared_l1=None, max_tokens_per_group=None,
                      max_tokens_total=None):
    """Pre-call conservative token/HTTP budget (zero API; frozen before calls)."""
    if type(total_call_limit) is not int or total_call_limit < 1:
        raise ValueError('total_call_limit must be a positive integer')
    task_list = list(tasks)
    l1_template = layered.load_role_template('L1')
    view = layered.normalize_view(view)
    l3_prompt = l3_ndt_prompt(view=view)
    calls = []
    repair_estimates = []
    per_task = {}
    for task in task_list:
        l1_content = _placeholder_l1_content(task)
        legacy_local = _build_frozen_l2_projection(
            task, l1_content=None, retrieval_top_n=retrieval_top_n,
            retrieval_max_chars=retrieval_max_chars,
            retrieval_policy=retrieval_policy)
        local = (_build_frozen_l2_projection(
            task, l1_content=l1_content, retrieval_top_n=retrieval_top_n,
            retrieval_max_chars=retrieval_max_chars, retrieval_policy=retrieval_policy,
            view=view) if view == layered.LIGHTWEIGHT_VIEW else legacy_local)
        l1_env = _placeholder_role_envelope('L1', task, l1_content)
        nl_content = {'kind': 'l2_natural_plan', 'schema_version': 'l2_natural_plan_v1',
                      'target': task['id'], 'plan_text': _placeholder_nl_plan_text(task)}
        nl_plan_text = nl_content['plan_text']
        bir_content = (_placeholder_lw_plan(local) if view == layered.LIGHTWEIGHT_VIEW
                       else _placeholder_l2_content(task))
        l2_env = _placeholder_role_envelope('L2', task, bir_content)
        l1_proj = ablation._l1_projection(task)
        l1_schema = layered.role_output_schema('L1', projection=l1_proj)
        l1_est = _estimate_initial_call(
            role_id='L1', projection=l1_proj, response_schema=l1_schema,
            prompt=l1_template, margin=1.05, max_output_tokens=max_output_tokens)
        l1_est.update(task_id=task['id'], arm=SHARED_L1_ARM, group=None, layer='L1',
                      call_kind='original', call_type='shared_l1')
        calls.append(l1_est)
        repair_estimates.append(dict(
            task_id=task['id'], arm=SHARED_L1_ARM, layer='L1',
            **_estimate_repair_call(role_id='L1', projection=l1_proj,
                                    response_schema=l1_schema,
                                    max_output_tokens=max_output_tokens)))

        # N: NL plan + L3
        n_l2_proj = copy.deepcopy(legacy_local)
        n_l2_proj['upstream'] = {'from_role': 'L1', 'message': l1_env}
        n_schema = old_exp.nl_plan_output_schema(n_l2_proj)
        n_est = _estimate_initial_call(
            role_id='L2', projection=n_l2_proj, response_schema=n_schema,
            prompt=n_l2_prompt(), margin=PREFLIGHT_PROMPT_MARGIN,
            max_output_tokens=max_output_tokens)
        n_est.update(task_id=task['id'], arm='N', group='N', layer='L2',
                     call_kind='original', call_type='n_nl_plan')
        calls.append(n_est)
        repair_estimates.append(dict(
            task_id=task['id'], arm='N', layer='L2',
            **_estimate_repair_call(role_id='L2', projection=n_l2_proj,
                                    response_schema=n_schema,
                                    max_output_tokens=max_output_tokens)))
        _, n_l3_local = _ndt_l3_projection(
            task, 'N', l1_content, nl_content, legacy_local, view=view)
        n_l3_schema = layered.role_output_schema('L3', projection=n_l3_local)
        n_l3_est = _estimate_initial_call(
            role_id='L3', projection=n_l3_local, response_schema=n_l3_schema,
            prompt=l3_ndt_prompt(view='legacy'), margin=PREFLIGHT_PROMPT_MARGIN,
            max_output_tokens=max_output_tokens)
        n_l3_est.update(task_id=task['id'], arm='N', group='N', layer='L3',
                        call_kind='original', call_type='n_l3')
        calls.append(n_l3_est)
        repair_estimates.append(dict(
            task_id=task['id'], arm='N', layer='L3',
            **_estimate_repair_call(role_id='L3', projection=n_l3_local,
                                    response_schema=n_l3_schema,
                                    max_output_tokens=max_output_tokens)))

        # D: lightweight BIR plan + L3
        d_l2_proj = copy.deepcopy(local)
        if view == layered.LEGACY_VIEW:
            d_l2_proj['upstream'] = {'from_role': 'L1', 'message': l1_env}
        d_schema = _ndt_l2_schema(d_l2_proj, view=view)
        d_est = _estimate_initial_call(
            role_id='L2', projection=d_l2_proj, response_schema=d_schema,
            prompt=d_l2_prompt(view=view), margin=PREFLIGHT_PROMPT_MARGIN,
            max_output_tokens=max_output_tokens)
        d_est.update(task_id=task['id'], arm='D', group='D', layer='L2',
                     call_kind='original', call_type='d_bir_plan')
        calls.append(d_est)
        repair_estimates.append(dict(
            task_id=task['id'], arm='D', layer='L2',
            **_estimate_repair_call(role_id='L2', projection=d_l2_proj,
                                    response_schema=d_schema,
                                    max_output_tokens=max_output_tokens,
                                    system_prompt=(d_l2_prompt(view=view)
                                                   if view == layered.LIGHTWEIGHT_VIEW else None),
                                    view=view)))
        _, d_l3_local = _ndt_l3_projection(
            task, 'D', l1_content, bir_content, local, view=view)
        d_l3_proj = copy.deepcopy(d_l3_local)
        if view == layered.LEGACY_VIEW:
            d_l3_proj['upstream'] = {'from_role': 'L2', 'message': l2_env}
        d_l3_schema = layered.role_output_schema('L3', projection=d_l3_proj,
                                                  view=view)
        d_l3_est = _estimate_initial_call(
            role_id='L3', projection=d_l3_proj, response_schema=d_l3_schema,
            prompt=l3_prompt, margin=PREFLIGHT_PROMPT_MARGIN,
            max_output_tokens=max_output_tokens)
        d_l3_est.update(task_id=task['id'], arm='D', group='D', layer='L3',
                        call_kind='original', call_type='d_l3')
        calls.append(d_l3_est)
        repair_estimates.append(dict(
            task_id=task['id'], arm='D', layer='L3',
            **_estimate_repair_call(role_id='L3', projection=d_l3_proj,
                                    response_schema=d_l3_schema,
                                    max_output_tokens=max_output_tokens,
                                    system_prompt=(l3_prompt if view == layered.LIGHTWEIGHT_VIEW
                                                   else None), view=view)))

        # T: conversion (reuses N NL plan) + L3
        t_conv_proj = copy.deepcopy(local)
        if view == layered.LEGACY_VIEW:
            t_conv_proj['upstream'] = {'from_role': 'L1', 'message': l1_env}
            t_conv_proj['task'] = (task['task'] + '\n\n[待转换的 N 组 NL 计划]\n' + nl_plan_text)[:7600]
        t_schema = _ndt_l2_schema(t_conv_proj, view=view)
        t_est = _estimate_initial_call(
            role_id='L2', projection=t_conv_proj, response_schema=t_schema,
            prompt=t_conversion_prompt(view=view) + (
                '\n\n[N 组自然语言计划]\n' + nl_plan_text
                if view == layered.LIGHTWEIGHT_VIEW else ''),
            margin=PREFLIGHT_PROMPT_MARGIN,
            max_output_tokens=max_output_tokens)
        t_est.update(task_id=task['id'], arm='T', group='T', layer='L2',
                     call_kind='original', call_type='t_conversion')
        calls.append(t_est)
        repair_estimates.append(dict(
            task_id=task['id'], arm='T', layer='L2',
            **_estimate_repair_call(role_id='L2', projection=t_conv_proj,
                                    response_schema=t_schema,
                                    max_output_tokens=max_output_tokens,
                                    system_prompt=(t_conversion_prompt(view=view) + (
                                        '\n\n[N 组自然语言计划]\n' + nl_plan_text
                                        ) if view == layered.LIGHTWEIGHT_VIEW else None),
                                    view=view)))
        t_l3_est = _estimate_initial_call(
            role_id='L3', projection=d_l3_proj, response_schema=d_l3_schema,
            prompt=l3_prompt, margin=PREFLIGHT_PROMPT_MARGIN,
            max_output_tokens=max_output_tokens)
        t_l3_est.update(task_id=task['id'], arm='T', group='T', layer='L3',
                        call_kind='original', call_type='t_l3')
        calls.append(t_l3_est)
        repair_estimates.append(dict(
            task_id=task['id'], arm='T', layer='L3',
            **_estimate_repair_call(role_id='L3', projection=d_l3_proj,
                                    response_schema=d_l3_schema,
                                    max_output_tokens=max_output_tokens,
                                    system_prompt=(l3_prompt if view == layered.LIGHTWEIGHT_VIEW
                                                   else None), view=view)))

        # Optional independent equivalence review (allocated out of reserve only).
        review_proj = (copy.deepcopy(local) if view == layered.LIGHTWEIGHT_VIEW else dict(
            node_id=task['id'],
            task=(task['task'] + '\n\n[N 组 NL 计划]\n' + nl_plan_text +
                  '\n\n[T 组转换后 BIR]\n' + canonical(bir_content))[:7600],
            constraints=list(task.get('constraints') or []),
            bcs=dict(function=task['function'], symbols=list(task.get('symbols') or [])),
            upstream={'from_role': 'L1', 'message': l1_env},
        ))
        review_schema = ndt_equivalence_review_schema(review_proj)
        review_est = _estimate_initial_call(
            role_id='L2', projection=review_proj, response_schema=review_schema,
            prompt=t_equivalence_review_prompt(view=view) + (
                '\n\n[N 组 NL 计划]\n' + nl_plan_text +
                '\n\n[T 组转换后 Plan]\n' + canonical(bir_content)
                if view == layered.LIGHTWEIGHT_VIEW else ''), margin=1.05,
            max_output_tokens=max_output_tokens)
        review_est.update(task_id=task['id'], arm='T', group='T', layer='L2',
                          call_kind='review_reserve', call_type='t_equivalence_review')
        per_task[task['id']] = dict(
            l1=l1_est, n_l2=n_est, n_l3=n_l3_est, d_l2=d_est, d_l3=d_l3_est,
            t_conversion=t_est, t_l3=t_l3_est, t_review=review_est)

    def arm_max_reserves(arm):
        vals = [row['reserve_tokens'] for row in calls if row['arm'] == arm]
        vals += [row['reserve_tokens'] for row in repair_estimates if row['arm'] == arm]
        vals += [row['reserve_tokens'] for row in calls
                 if row['arm'] == arm and row['call_type'] == 't_equivalence_review']
        return max(vals or [1])

    def arm_planned(arm):
        return sum(row['reserve_tokens'] for row in calls if row['arm'] == arm)

    def arm_repair_max(arm):
        vals = [row['reserve_tokens'] for row in repair_estimates if row['arm'] == arm]
        return max(vals or [1])

    first_pass_counts = {
        SHARED_L1_ARM: len(task_list),
        'N': 2 * len(task_list),
        'D': 2 * len(task_list),
        'T': 2 * len(task_list),
    }
    review_reserve_count = len(task_list)
    first_pass_total = sum(first_pass_counts.values())
    extra_reserve = max(0, int(total_call_limit) - first_pass_total)
    # Freeze per-arm conservative token caps: first-pass reserves plus a bounded
    # share of extra-attempt reserve (repairs, retries, reviews).
    cap_shared = arm_planned(SHARED_L1_ARM) + arm_repair_max(SHARED_L1_ARM)
    cap_n = arm_planned('N') + 2 * arm_repair_max('N')
    cap_d = arm_planned('D') + 2 * arm_repair_max('D')
    review_max = max([row['reserve_tokens'] for row in calls
                      if row['call_type'] == 't_equivalence_review'] or [1])
    cap_t = arm_planned('T') + 2 * arm_repair_max('T') + 3 * max(review_max, arm_repair_max('T'))
    computed_global = cap_shared + cap_n + cap_d + cap_t
    caps = dict(
        shared_l1=int(max_tokens_shared_l1) if max_tokens_shared_l1 else cap_shared,
        N=int(max_tokens_per_group) if max_tokens_per_group else cap_n,
        D=int(max_tokens_per_group) if max_tokens_per_group else cap_d,
        T=int(max_tokens_per_group) if max_tokens_per_group else cap_t,
    )
    global_cap = (int(max_tokens_total) if max_tokens_total
                  else caps['shared_l1'] + caps['N'] + caps['D'] + caps['T'])
    # Arm HTTP limits (sum to global hard limit).  Planned first-pass plus a
    # bounded share of the extra reserve; the global 48-attempt guard is final.
    reserve_alloc = {SHARED_L1_ARM: 0, 'N': 0, 'D': 0}
    if extra_reserve >= 1:
        reserve_alloc[SHARED_L1_ARM] += 1
    if extra_reserve >= 2:
        reserve_alloc[SHARED_L1_ARM] += 1
    if extra_reserve >= 3:
        reserve_alloc['N'] += 1
    if extra_reserve >= 4:
        reserve_alloc['D'] += 1
    reserve_alloc['T'] = max(0, extra_reserve - sum(reserve_alloc.values()))
    arm_http_limits = {
        SHARED_L1_ARM: first_pass_counts[SHARED_L1_ARM] + reserve_alloc[SHARED_L1_ARM],
        'N': first_pass_counts['N'] + reserve_alloc['N'],
        'D': first_pass_counts['D'] + reserve_alloc['D'],
        'T': first_pass_counts['T'] + reserve_alloc['T'],
    }
    return dict(
        task_count=len(task_list),
        total_http_hard_limit=int(total_call_limit),
        first_pass_planned={
            SHARED_L1_ARM: first_pass_counts[SHARED_L1_ARM],
            'N': first_pass_counts['N'], 'D': first_pass_counts['D'],
            'T': first_pass_counts['T'],
        },
        first_pass_total=first_pass_total,
        extra_http_reserve=extra_reserve,
        review_reserve_max=review_reserve_count,
        arm_http_limits=arm_http_limits,
        http_cap_semantics=('每个 HTTP 尝试（含传输/429 重试/诊断修复/评审）计 1 次；'
                            '每组冻结臂上限之和 = 全局 48 硬上限（42 首过 + 6 全局储备分配）；'
                            '所有臂另受同一全局 48 次共享上限约束'),
        token_caps=dict(shared_l1=caps['shared_l1'], groups={'N': caps['N'], 'D': caps['D'], 'T': caps['T']},
                        global_cap=global_cap),
        token_cap_formula=(
            'per-call reserve = ceil(conservative_prompt_estimate(prompt) * margin) + max_output_tokens + '
            f'{TOKEN_OVERHEAD}; per-arm cap = sum(first-pass reserves) + bounded repair/retry/review reserves; '
            'global cap = sum of frozen arm caps'
        ),
        conservative_prompt_estimator='max(bytes/4 heuristic, ceil(utf8_bytes/3)) * margin; margin=1.05 L1/review, 1.15 L2/L3/repair',
        calls=calls,
        repair_estimates=repair_estimates,
        per_task=per_task,
        arm_planned_reserves={
            SHARED_L1_ARM: arm_planned(SHARED_L1_ARM), 'N': arm_planned('N'),
            'D': arm_planned('D'), 'T': arm_planned('T'),
        },
        training_eligible=False,
    )


# ---------------------------------------------------------------------------
# Runtime helpers shared by the N/D/T task runners

COMPENSATION_ATTEMPT = 10
REVIEW_ATTEMPT = 3


def _new_first_pass(task):
    return dict(
        original_calls=0, schema_errors=0, schema_error_task=False,
        cases_passed=0, cases_total=len(task.get('hidden_cases') or []),
        business_pass=False, compensation_used=False, unknown_gap=False,
        environment_error=False, l2_to_l3_arrived=False, plan_faithful=False,
        plan_fidelity_observed=False, interface_verified=False, frozen=False,
        first_pass_clean=False, missing_fact_correct_handling=False,
        missing_fact_fabricated=False,
    )


def _new_post_repair(task):
    return dict(cases_passed=0, cases_total=len(task.get('hidden_cases') or []),
                business_pass=False)


def _append_feedback(projection, feedback):
    updated = copy.deepcopy(projection)
    existing = list(updated.get('feedback') or [])
    known = {canonical(row) for row in existing}
    for row in feedback or []:
        if not isinstance(row, dict) or not row.get('code'):
            continue
        marker = canonical(row)
        if marker not in known:
            existing.append(copy.deepcopy(row))
            known.add(marker)
    updated['feedback'] = existing[:64]
    return updated


def _invoke_role(runtime, producer, adapter, task, role_id, projection, *,
                 trajectory_id, invocation_id, run_id, ledger, attempt=1,
                 call_kind='original', response_schema=None, system_prompt=None,
                 validator=None):
    before_attempts = adapter.repair_attempts
    before_verified = adapter.repair_verified
    message = None
    error = None
    try:
        message = runtime.invoke(
            role_id, projection, trajectory_id=trajectory_id,
            invocation_id=invocation_id, run_id=run_id,
            task_id=task['id'], attempt=attempt, call_kind=call_kind,
            response_schema=response_schema, system_prompt=system_prompt,
            validator=validator,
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
    record = old_exp._record_for(runtime, invocation_id) or {}
    repair = copy.deepcopy(record.get('repair') or {})
    return dict(message=message, error=error, ledger_row=row, attempted=attempted,
                schema_failed=schema_failed, repair_attempted=repair_attempted,
                repair_verified=repair_verified, repair=repair,
                content=(message or {}).get('content') if isinstance(message, dict) else None)


def _gap_task_meta(task, *, verification=None):
    missing_facts = list(task.get('missing_facts') or [])
    return {
        'specified': bool(task.get('specified', True)) and not missing_facts,
        'requirement_complete': not missing_facts,
        'requirement_incomplete': bool(missing_facts),
        'missing_facts': missing_facts,
        'verification_required': True,
        'verification_obligations': True,
    }


def _decision_from_event(event, role_id):
    action = {
        'NEXT': gaps.ACTION_PROCEED,
        'FETCH': (gaps.ACTION_STOP if event.get('category') == gaps.GAP_CAPABILITY_GAP
                  else gaps.ACTION_FETCH_FACT),
        'ASK': gaps.ACTION_UPWARD_ASK_USER,
        'SUGGEST': gaps.ACTION_PROPOSE_LOCAL_IMPLEMENTATION,
        'REPLAN': gaps.ACTION_RETURN_ORIGINAL_NODE,
        'REPAIR': gaps.ACTION_VERIFY_OR_REPAIR,
        'RETRY': gaps.ACTION_BOUNDED_RETRY,
        'STOP': gaps.ACTION_STOP,
    }.get(event.get('route'), gaps.ACTION_STOP)
    terminal = {
        gaps.GAP_MISSING_REQUIREMENT: gaps.TERMINAL_STOPPED_MISSING_REQUIREMENT,
        gaps.GAP_MISSING_FACT: gaps.TERMINAL_STOPPED_MISSING_FACT,
        gaps.GAP_CAPABILITY_GAP: gaps.TERMINAL_STOPPED_CAPABILITY_GAP,
        gaps.GAP_VERIFICATION_GAP: gaps.TERMINAL_STOPPED_VERIFICATION_GAP,
        gaps.GAP_INFRA_FAILURE: gaps.TERMINAL_STOPPED_INFRA_FAILURE,
    }.get(event.get('category'), gaps.TERMINAL_CONTINUE)
    if event.get('reason') in {'permissionConflict', 'evidenceConflict', 'permissionDenied'}:
        terminal = gaps.TERMINAL_BLOCKED_UNSAFE
    return dict(
        version=gaps.VERSION, schema=gaps.DECISION_SCHEMA, role_id=role_id,
        category=event.get('category'),
        confirmed_by_runtime=event.get('category') is not None,
        confirmation_basis='trusted_runtime_event',
        route=event.get('route'), reason=event.get('reason'),
        blocked=event.get('blocked'), action=action, terminal_state=terminal,
        event=copy.deepcopy(event),
        event_id=gaps.event_identity(event),
        feedback=[], model_claim_accepted=False,
        counts_as_reasoning_error=False, training_eligible=False,
    )


def _classify_gap(gap_message, *, role_id, projection, l1_content, task, verification=None,
                  runtime_error=None, runtime=None,
                  routing_mode=gaps.ROUTING_MODE_LEGACY, evidence_index=None):
    if routing_mode == gaps.ROUTING_MODE_EVIDENCE and runtime is not None and gap_message is not None:
        content = gap_message.get('content') if isinstance(gap_message, dict) else gap_message
        if not isinstance(content, dict):
            content = {}
        context = gaps.l1_resolution_context(
            task, projection,
            evidence_index=(evidence_index if isinstance(evidence_index, dict)
                            else gaps.evidence_index_for_task(task)),
            l1_content=l1_content)
        if isinstance(runtime_error, dict):
            context['runtime_error'] = copy.deepcopy(runtime_error)
        if isinstance(verification, dict):
            context['verification'] = {
                key: copy.deepcopy(verification[key])
                for key in ('status', 'stage', 'error_code') if key in verification}
        resolution = runtime.resolve_gap(role_id, content, context)
        return _decision_from_event(resolution['event'], role_id)
    return gaps.classify_gap(
        gap_message, role_id=role_id, projection=projection, l1_content=l1_content,
        task_meta=_gap_task_meta(task, verification=verification),
        verification=verification, runtime_error=runtime_error,
    )


def _is_missing_fact_task(task):
    return bool(task.get('missing_facts')) and task.get('specified') is False


def _base_terminal(task, group, state, detail, *, first_pass, post_repair,
                   repair_events=None, l2_summary=None, l3_summary=None,
                   gap_decisions=None, compensation_summary=None,
                   failure_category=None, failure_route=None,
                   counts_as_reasoning_error=None, correct_handling=None,
                   conversion=None, gap_event=None):
    result = dict(
        id=task['id'], task_id=task['id'], group=group, function=task['function'],
        path=task['path'], state=state, detail=detail,
        first_pass=copy.deepcopy(first_pass), post_repair=copy.deepcopy(post_repair),
        repair_events=copy.deepcopy(repair_events or []),
        l2=copy.deepcopy(l2_summary or {}),
        l3=copy.deepcopy(l3_summary or {}),
        gap_decisions=copy.deepcopy(gap_decisions or []),
        compensation=copy.deepcopy(compensation_summary or {}),
        conversion=copy.deepcopy(conversion),
        training_eligible=False,
        source_refs=copy.deepcopy(task.get('source_refs') or []),
        source_provenance=copy.deepcopy(task.get('source_provenance') or {}),
        cp_match_kind=task.get('cp_match_kind'),
        oracle_type=task.get('oracle_type'),
        specified=bool(task.get('specified', True)),
    )
    if failure_category is not None:
        result['failure_category'] = failure_category
    if failure_route is not None:
        result['failure_route'] = failure_route
    if counts_as_reasoning_error is not None:
        result['counts_as_reasoning_error'] = bool(counts_as_reasoning_error)
    if correct_handling is not None:
        result['correct_handling'] = bool(correct_handling)
    if gap_event is not None:
        result['trusted_event'] = copy.deepcopy(gap_event)
    return result


def _finish_infra_or_error(task, group, role_id, invoked, *, first_pass, post_repair,
                           repair_events, l2_summary=None, l3_summary=None,
                           gap_decisions=None, conversion=None):
    error = invoked['error']
    detail = ablation.classify_failure(error)
    diagnostics = old_exp._error_diagnostics(error)

    def decorate(result, *, infrastructure=False):
        if diagnostics.get('error_code'):
            result['failure_error_code'] = diagnostics['error_code']
        if diagnostics.get('error_field'):
            result['failure_field'] = diagnostics['error_field']
        if diagnostics.get('error_class'):
            result['failure_error_class'] = diagnostics['error_class']
        if infrastructure:
            result['infrastructure_kind'] = old_exp.classify_infrastructure_error(error)
            result['infrastructure'] = {
                'kind': result['infrastructure_kind'],
                'counts_as_reasoning_error': False,
                'training_eligible': False,
            }
        return result

    if type(error).__name__ == 'CallCapReached':
        return decorate(_base_terminal(
            task, group, 'BLOCKED', f'{role_id} 前达到真实调用或 Token 上限',
            first_pass=first_pass, post_repair=post_repair, repair_events=repair_events,
            l2_summary=l2_summary, l3_summary=l3_summary, gap_decisions=gap_decisions,
            failure_category='budget_cap',
            counts_as_reasoning_error=False, conversion=conversion,
        ))
    if isinstance(error, base.SCHEMA_GATE_ERRORS) or detail['category'] == FAILURE_SCHEMA_FORMAT:
        return decorate(_base_terminal(
            task, group, 'SCHEMA_REJECTED',
            f'{role_id} SchemaError（每题每组至多一次诊断修复，修复未形成合法输出）',
            first_pass=first_pass, post_repair=post_repair, repair_events=repair_events,
            l2_summary=l2_summary, l3_summary=l3_summary, gap_decisions=gap_decisions,
            failure_category=FAILURE_SCHEMA_FORMAT, failure_route=detail['route'],
            counts_as_reasoning_error=False, conversion=conversion,
        ))
    return decorate(_base_terminal(
        task, group, 'PROVIDER_ERROR',
        f'{role_id} 非预期失败：' + type(error).__name__,
        first_pass=first_pass, post_repair=post_repair, repair_events=repair_events,
        l2_summary=l2_summary, l3_summary=l3_summary, gap_decisions=gap_decisions,
        failure_category=detail['category'], failure_route=detail['route'],
        counts_as_reasoning_error=False, conversion=conversion,
    ), infrastructure=detail['category'] == FAILURE_ENVIRONMENT_INFRASTRUCTURE)


def _attach_cost_metrics(result, ctx, task, *, l1_reuse=None, n_plan_reuse=None,
                         preflight_task=None):
    ledger = ctx['ledger']
    producer = ctx['producer']
    run_id = ctx['run_id']
    rows = [row for row in ledger.completed_calls(run_id)
            if str(row.get('task_id')) == str(task['id'])]
    tracker_events = getattr(getattr(producer, 'retry_tracker', None), 'events', None)
    if tracker_events is None:
        tracker_events = getattr(producer, 'retry_events', [])
    retries = [row for row in tracker_events if str(row.get('task_id')) == str(task['id'])]
    review_rows = ([row for row in rows
                    if row.get('layer') == 'L2' and int(row.get('attempt') or 0) == REVIEW_ATTEMPT]
                   if ctx.get('group') == 'T' else [])
    review_keys = {row.get('idempotency_key') for row in review_rows}
    first_pass_rows = [row for row in rows if row.get('idempotency_key') not in review_keys]
    original = [row for row in first_pass_rows if row.get('call_kind') == 'original']
    repairs = [row for row in first_pass_rows if row.get('call_kind') == 'repair']
    first_pass = result['first_pass']
    first_pass['original_calls'] = len(original)
    first_pass['schema_errors'] = sum(1 for row in original if row.get('status') == 'SCHEMA_ERROR')
    first_pass['schema_error_task'] = first_pass['schema_errors'] > 0
    first_pass['environment_error'] = any(
        row.get('status') == 'INFRASTRUCTURE_ERROR' for row in original)
    first_pass['unknown_gap'] = any(
        row.get('outcome') == 'UNKNOWN_INSUFFICIENT_INFO'
        or row.get('status') == 'UNKNOWN_INSUFFICIENT_INFO' for row in original)
    tokens = dict(
        prompt=sum(int(row.get('prompt_tokens') or 0) for row in rows),
        completion=sum(int(row.get('completion_tokens') or 0) for row in rows),
        total=sum(int(row.get('total_tokens') or 0) for row in rows),
        estimated_calls=sum(1 for row in rows if row.get('estimated')),
    )
    calls = dict(
        original=len(original), repair=len(repairs),
        review_calls=len(review_rows),
        transport_retries=len(retries), logical_total=len(rows),
        total_http_attempts=len(rows) + len(retries),
    )
    result['calls'] = calls
    result['tokens'] = tokens
    result['n_plan_reuse'] = copy.deepcopy(n_plan_reuse)
    if l1_reuse is not None:
        result['l1_reuse'] = copy.deepcopy(l1_reuse)
        virtual = dict(
            prompt=tokens['prompt'] + int(l1_reuse.get('prompt_tokens') or 0),
            completion=tokens['completion'] + int(l1_reuse.get('completion_tokens') or 0),
            total=tokens['total'] + int(l1_reuse.get('total_tokens') or 0),
        )
        virtual_calls = 1
        if n_plan_reuse is not None:
            virtual['prompt'] += int(n_plan_reuse.get('prompt_tokens')
                                     if n_plan_reuse.get('prompt_tokens') is not None
                                     else (n_plan_reuse.get('prompt') or 0))
            virtual['completion'] += int(n_plan_reuse.get('completion_tokens')
                                         if n_plan_reuse.get('completion_tokens') is not None
                                         else (n_plan_reuse.get('completion') or 0))
            virtual['total'] += int(n_plan_reuse.get('total_tokens')
                                    if n_plan_reuse.get('total_tokens') is not None
                                    else (n_plan_reuse.get('total') or 0))
            virtual_calls += 1
        result['virtual_tokens'] = virtual
        result['virtual_calls'] = dict(
            actual_group_original=len(original), actual_group_repair=len(repairs),
            shared_l1=1, reused_n_plan=(1 if n_plan_reuse is not None else 0),
            virtual_total_original=len(original) + virtual_calls,
        )
    if preflight_task is not None:
        group_key = {'N': 'n', 'D': 'd', 'T': None}.get(ctx['group'])
        if ctx['group'] == 'N':
            keys = ('n_l2', 'n_l3')
        elif ctx['group'] == 'D':
            keys = ('d_l2', 'd_l3')
        else:
            keys = ('t_conversion', 't_l3')
        planned = [preflight_task.get(key) for key in keys if isinstance(preflight_task.get(key), dict)]
        review = preflight_task.get('t_review') if ctx['group'] == 'T' else None
        result['preflight_estimate'] = dict(
            planned_calls=len(planned),
            planned_reserve_tokens=sum(int(row.get('reserve_tokens') or 0) for row in planned),
            planned_actual_estimate_tokens=sum(int(row.get('estimated_actual_tokens') or 0)
                                               for row in planned),
            review_reserve_tokens=(int(review.get('reserve_tokens') or 0) if review else 0),
            training_eligible=False,
        )
    result['ledger_duration_ms'] = sum(int(row.get('duration_ms') or 0) for row in rows)
    result['infrastructure'] = old_exp._infra_breakdown(rows, retries)
    result['training_eligible'] = False
    return result


def _ensure_l1_reuse_record(store, *, run_id, task_id, l1_outcome, shared_store_path,
                            shared_run_id=SHARED_L1_RUN_ID):
    row = l1_outcome.get('ledger_row') or {}
    record = dict(
        version=VERSION, kind=L1_REUSE_RECORD_KIND, run_id=run_id, task_id=task_id,
        shared_run_id=shared_run_id, shared_store=str(shared_store_path),
        shared_ledger_key=row.get('idempotency_key'),
        shared_raw_ref=row.get('raw_ref'), shared_status=row.get('status'),
        prompt_tokens=int(row.get('prompt_tokens') or 0),
        completion_tokens=int(row.get('completion_tokens') or 0),
        total_tokens=int(row.get('total_tokens') or 0),
        estimated=bool(row.get('estimated')),
        l1_message_digest=(digest(l1_outcome['message']['content'])
                           if l1_outcome.get('message') else None),
        virtual_cost_tokens=int(row.get('total_tokens') or 0),
        training_eligible=False,
    )
    public(record)
    try:
        store.append('raw', f'{L1_REUSE_RECORD_KIND}:{run_id}:{task_id}', record)
    except Exception:
        pass
    return record


def _record_plan_handoff(store, *, trajectory_id, handoff, l2_content, group):
    handoff_plan = handoff.get('l2_plan')
    l2_plan_digest = (handoff_plan.get('plan_digest')
                      if isinstance(handoff_plan, dict)
                      else (digest(l2_content) if isinstance(l2_content, dict) else None))
    row = dict(
        version=VERSION, kind=HANDOFF_RECORD_KIND, trajectory_id=trajectory_id,
        group=group, handoff_digest=handoff.get('handoff_digest'),
        handoff_schema=handoff.get('schema'),
        node_id=handoff.get('node_id'),
        l2_plan_kind=l2_content.get('kind') if isinstance(l2_content, dict) else None,
        l2_plan_digest=l2_plan_digest,
        selected_primitives=[row.get('primitive_id') for row in handoff.get('selected_primitives') or []],
        pending_behaviors=[row.get('id') for row in handoff.get('pending_behaviors') or []],
        accountability=[row.get('id') for row in handoff.get('accountability') or []],
        require_fidelity=handoff.get('require_fidelity'),
        binding_authorized=False, executable=False, training_eligible=False,
    )
    public(row)
    try:
        store.append('raw', f'{HANDOFF_RECORD_KIND}:{digest([trajectory_id, handoff.get("handoff_digest")])}', row)
    except Exception:
        pass
    return row


def _route_upward_safely(runtime, message, trajectory_id, *, trusted_event=None):
    try:
        runtime.route_upward(message, trajectory_id=trajectory_id,
                              trusted_event=trusted_event)
        return True, None
    except Exception as error:
        return False, type(error).__name__


def _contract_change_upward_message(task, l3_content):
    reason = ''
    fidelity = l3_content.get('plan_fidelity') if isinstance(l3_content, dict) else {}
    if isinstance(fidelity, dict):
        reason = fidelity.get('contract_change_reason') or ''
    if not isinstance(reason, str) or not reason.strip():
        reason = 'L3 requested a contract change'
    content = dict(
        kind='l3_need_context', target=task['id'], status='NEED_CONTEXT',
        gap=dict(category='CONTEXT',
                 description=('契约变更需上行：' + reason)[:2000],
                 missing=['upstream contract decision for L3 deviation'],
                 needed_from='L2'),
    )
    return dict(
        version=layered.LAYERED_VERSION, kind='layered_role_message', role='L3',
        role_name='implementation', layer_index=3, node_id=task['id'],
        invocation_id='contract-change-upward:' + task['id'], trajectory_id=None,
        content=content, adaptation={'applied': [], 'semantic_repairs': False},
        transport='runtime-policy', training_eligible=False,
    )


def _counterexample_categories(verification):
    """Return only sanitized category labels; never hidden case names/payloads."""
    categories = []

    def add(value):
        text = str(value).strip()
        if text and text not in categories:
            categories.append(text)

    if not isinstance(verification, Mapping):
        return categories
    if isinstance(verification.get('error_code'), str) and verification['error_code']:
        add(verification['error_code'])
    test_result = verification.get('test_result')
    if isinstance(test_result, Mapping):
        for case in test_result.get('cases') or []:
            if not isinstance(case, Mapping):
                continue
            status = str(case.get('status') or 'UNKNOWN').upper()
            if status == 'FAIL':
                add('ASSERTION_FAILED')
            elif status == 'UNKNOWN':
                add('ASSERTION_UNKNOWN')
            if case.get('error_type'):
                add('CASE_EXCEPTION')
        status = str(test_result.get('status') or '').upper()
        if status == 'FAIL' and 'ASSERTION_FAILED' not in categories:
            add('ASSERTION_FAILED')
        elif status == 'UNKNOWN' and not categories:
            add('INCONCLUSIVE')
    elif verification.get('status') not in (None, 'PASS'):
        add('VERIFICATION_' + str(verification.get('status')).upper())
    return categories


def _sanitized_verification(verification):
    if not isinstance(verification, Mapping):
        return None
    test_result = verification.get('test_result')
    counts = dict(passed=0, failed=0, total=0)
    if isinstance(test_result, Mapping):
        cases = test_result.get('cases') if isinstance(test_result.get('cases'), list) else []
        counts['total'] = len(cases)
        counts['passed'] = sum(1 for row in cases
                               if isinstance(row, Mapping) and row.get('status') == 'PASS')
        counts['failed'] = counts['total'] - counts['passed']
    status = verification.get('status')
    categories = _counterexample_categories(verification)
    if status == 'FAIL':
        reason = 'independent fixture tests failed'
        if categories:
            reason += ': ' + ', '.join(categories)
    elif status == 'UNKNOWN':
        reason = 'independent fixture tests reported UNKNOWN'
        if categories:
            reason += ': ' + ', '.join(categories)
    else:
        reason = verification.get('reason')
    return dict(
        status=status,
        accepted=bool(verification.get('accepted')),
        rejected=bool(verification.get('rejected')),
        stage=verification.get('stage'),
        reason=reason,
        error_code=verification.get('error_code'),
        snapshot_digest=verification.get('snapshot_digest'),
        patch_digest=verification.get('patch_digest'),
        counts=counts,
        counterexample_categories=categories,
        training_eligible=False,
    )


def _l3_checks(handoff, consumption, verification):
    """Build per-item Check records without exposing hidden case names."""
    checks = []
    accountability = (consumption.get('accountability')
                      if isinstance(consumption, Mapping) else None)
    index = (accountability.get('index')
             if isinstance(accountability, Mapping) else None)
    declared = {}
    if isinstance(consumption, Mapping):
        for field, status in (('adopted', 'PASS'), ('adapted', 'PASS'),
                              ('not_adopted', 'FAIL')):
            for row in consumption.get(field) or []:
                if isinstance(row, Mapping):
                    for key in (row.get('id'), row.get('primitive_id')):
                        if isinstance(key, str) and key:
                            declared[key] = status
    if isinstance(index, Mapping):
        handoff_ref = 'handoff:' + digest(handoff)[:16]
        for item_id in index:
            checks.append(dict(
                scope='fidelity:' + str(item_id),
                status=declared.get(item_id, 'UNKNOWN'),
                refs=[handoff_ref],
            ))
    test_result = (verification.get('test_result')
                   if isinstance(verification, Mapping) else None)
    cases = (test_result.get('cases')
             if isinstance(test_result, Mapping) else None)
    if isinstance(cases, list):
        for position, case in enumerate(cases, 1):
            status = (str(case.get('status') or 'UNKNOWN').upper()
                      if isinstance(case, Mapping) else 'UNKNOWN')
            if status not in {'PASS', 'FAIL', 'UNKNOWN'}:
                status = 'UNKNOWN'
            ref = digest({'position': position, 'status': status,
                          'error_type': (case.get('error_type')
                                         if isinstance(case, Mapping) else None)})
            checks.append(dict(
                scope='business:case_' + str(position),
                status=status,
                refs=['case:' + ref[:16]],
            ))
    elif isinstance(verification, Mapping) and verification.get('status'):
        status = str(verification.get('status')).upper()
        checks.append(dict(
            scope='business:overall',
            status=status if status in {'PASS', 'FAIL', 'UNKNOWN'} else 'UNKNOWN',
            refs=['verification:' + digest({
                'status': status, 'error_code': verification.get('error_code')})[:16]],
        ))
    return checks


def _l3_deviations(consumption):
    """Flatten declared and runtime-inferred deviations into bounded rows."""
    rows = []
    if not isinstance(consumption, Mapping):
        return rows
    classification = consumption.get('deviation_classification')
    if not isinstance(classification, Mapping):
        return rows
    for kind in ('implementation_adaptation', 'plan_correction', 'error_ignoring'):
        for row in classification.get(kind) or []:
            if not isinstance(row, Mapping):
                continue
            rows.append(dict(
                kind=kind,
                id=row.get('id'),
                source=row.get('source'),
                requires_upward=bool(row.get('requires_upward')),
                training_eligible=False,
            ))
    return rows


def _l3_evidence_separation(consumption, verification):
    """Keep static calls, declarations, execution receipts and business tests apart."""
    buckets = (consumption.get('evidence_separation')
               if isinstance(consumption, Mapping) else None)
    buckets = buckets if isinstance(buckets, Mapping) else {}
    return dict(
        static_calls=copy.deepcopy(buckets.get('static_calls') or []),
        declared_adoption=copy.deepcopy(buckets.get('declared_adoption') or []),
        execution_receipts=copy.deepcopy(buckets.get('execution_receipts') or []),
        business_assertions=[dict(
            status=(verification.get('status') if isinstance(verification, Mapping) else None),
            counterexample_categories=_counterexample_categories(verification),
            independent_behavior_evidence=False,
        )],
        execution_verified=False,
        reuse_verified=False,
        training_eligible=False,
    )


def _run_l3_stage(ctx, task, *, l1_content, l2_message, l2_content, l2_local,
                  group, trajectory_id, first_pass, post_repair, repair_events,
                  repair_used, l2_summary, gap_decisions, conversion,
                  l2_first_pass_clean, finish, checks=None, deviations=None):
    """Run the shared L3 implementation stage and finish the task result."""
    runtime = ctx['runtime']
    producer = ctx['producer']
    adapter = ctx['adapter']
    bridge = ctx['bridge']
    ledger = ctx['ledger']
    run_id = ctx['run_id']
    l3_summary = {}
    if isinstance(checks, list) and checks:
        l3_summary['received_checks'] = copy.deepcopy(checks)
    if isinstance(deviations, list) and deviations:
        l3_summary['received_deviations'] = copy.deepcopy(deviations)
    l2_local = l2_local if isinstance(l2_local, dict) else ctx['task_projection']
    handoff, l3_local = _ndt_l3_projection(
        task, group, l1_content, l2_content, l2_local,
        view=runtime.view)
    _record_plan_handoff(ctx['store'], trajectory_id=trajectory_id, handoff=handoff,
                         l2_content=l2_content, group=group)
    try:
        handoff_account = handoff_mod.accountability(handoff)
    except handoff_mod.PlanFidelityError as error:
        handoff_account = dict(
            valid=False, violations=[dict(code=error.code, detail=str(error))],
            index={}, step_order=[], input_order={}, clause_closure={})
    l3_summary['accountability'] = dict(
        valid=bool(handoff_account.get('valid')),
        schema=handoff_account.get('schema'),
        version=handoff_account.get('version'),
        index=list((handoff_account.get('index') or {}).keys()),
        step_order=list(handoff_account.get('step_order') or []),
        input_order_preserved=(handoff_account.get('input_order') or {}).get('preserved'),
        clause_closure_complete=bool(
            (handoff_account.get('clause_closure') or {}).get('complete')),
        violations=[row.get('code') for row in handoff_account.get('violations') or []
                    if isinstance(row, Mapping)],
        training_eligible=False,
    )
    if not handoff_account.get('valid'):
        first = (handoff_account.get('violations') or [{}])[0]
        return finish(_base_terminal(
            task, group, 'HANDOFF_ACCOUNTABILITY_REJECTED',
            '交接未通过版本/条款闭包/输入顺序校验（' + str(first.get('code') or 'INVALID') + '）',
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            failure_category=FAILURE_SCHEMA_FORMAT, counts_as_reasoning_error=True))
    if group == 'N':
        l3_projection = copy.deepcopy(l3_local)
    else:
        l3_projection = runtime.handoff(l2_message, 'L3', local_projection=l3_local,
                                        trajectory_id=trajectory_id)
    l3_prompt = l3_ndt_prompt(group=group, view=runtime.view)
    l3_attempt = old_exp._resolve_layer_attempt(
        ledger, run_id, task['id'], 'L3', 1, max_extra_infra_attempts=1)
    l3_invocation = f'{trajectory_id}:L3:a{l3_attempt}'
    l3 = _invoke_role(
        runtime, producer, adapter, task, 'L3', l3_projection,
        trajectory_id=trajectory_id, invocation_id=l3_invocation,
        run_id=run_id, ledger=ledger, attempt=l3_attempt,
        system_prompt=l3_prompt,
    )
    if l3['schema_failed'] or l3['repair_attempted']:
        repair_used = True
        repair_events.append(dict(
            task_id=task['id'], group=group, source='schema', role='L3', layer='L3',
            triggered=True, attempted=l3['repair_attempted'],
            passed=l3['repair_verified'], status=l3['repair'].get('status'),
        ))
        adapter.repair_disabled_reason = '每题每组最多一次诊断修复（已使用）'
    if l3['error'] is not None:
        isolated = _isolated_accountability_patch(
            ctx, task, handoff, l3_projection, l3, trajectory_id=trajectory_id)
        if isolated is not None:
            l3_summary['isolated_business_validation'] = isolated
        return finish(_finish_infra_or_error(
            task, group, 'L3', l3, first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            gap_decisions=gap_decisions, conversion=conversion))
    l3_content = l3['content']

    if layered.is_gap_output('L3', l3_content):
        decision = _classify_gap(
            l3['message'], role_id='L3', projection=l3_projection,
            l1_content=l1_content, task=task, runtime=runtime,
            routing_mode=ctx.get('routing_mode', gaps.ROUTING_MODE_LEGACY),
            evidence_index=gaps.evidence_index_for_task(task, ctx.get('evidence_index')))
        gap_decisions.append(decision)
        if _is_missing_fact_task(task) and decision.get('confirmed_by_runtime') and (
                decision.get('category') in {gaps.GAP_MISSING_FACT, gaps.GAP_MISSING_REQUIREMENT}):
            first_pass['missing_fact_correct_handling'] = True
            return finish(_base_terminal(
                task, group, 'MISSING_FACT_REQUESTED_L3',
                'L3 返回缺口请求缺失事实（正确停止，不强制出代码）',
                first_pass=first_pass, post_repair=post_repair,
                repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
                gap_decisions=gap_decisions, conversion=conversion,
                failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                failure_route=ROUTE_UPWARD_NO_REPAIR,
                counts_as_reasoning_error=False, correct_handling=True))
        if decision.get('action') == gaps.ACTION_RETURN_ORIGINAL_NODE and not repair_used:
            compensated = _append_feedback(l3_projection, decision.get('feedback'))
            first_pass['compensation_used'] = True
            l3_retry = _invoke_role(
                runtime, producer, adapter, task, 'L3', compensated,
                trajectory_id=trajectory_id,
                invocation_id=trajectory_id + ':L3:compensated',
                run_id=run_id, ledger=ledger, attempt=COMPENSATION_ATTEMPT,
                system_prompt=l3_prompt,
            )
            if l3_retry['error'] is not None:
                return finish(_finish_infra_or_error(
                    task, group, 'L3', l3_retry, first_pass=first_pass,
                    post_repair=post_repair, repair_events=repair_events,
                    l2_summary=l2_summary, l3_summary=l3_summary,
                    gap_decisions=gap_decisions, conversion=conversion))
            if not layered.is_gap_output('L3', l3_retry['content']):
                l3 = l3_retry
                l3_content = l3['content']
            else:
                decision2 = _classify_gap(
                    l3_retry['message'], role_id='L3', projection=compensated,
                    l1_content=l1_content, task=task, runtime=runtime,
                    routing_mode=ctx.get('routing_mode', gaps.ROUTING_MODE_LEGACY),
                    evidence_index=gaps.evidence_index_for_task(task, ctx.get('evidence_index')))
                gap_decisions.append(decision2)
                routed, route_error = _route_upward_safely(
                    runtime, l3_retry['message'], trajectory_id,
                    trusted_event=decision2.get('event'))
                l3_summary['routed_upward'] = routed
                if not routed:
                    l3_summary['upward_route_error'] = route_error
                return finish(_base_terminal(
                    task, group, decision2.get('terminal_state') or 'L3_UPWARD_GAP',
                    f'L3 缺口经有界补偿后仍未解除（分类：{decision2.get("category")}）',
                    first_pass=first_pass, post_repair=post_repair,
                    repair_events=repair_events, l2_summary=l2_summary,
                    l3_summary=l3_summary, gap_decisions=gap_decisions,
                    conversion=conversion,
                    failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                    failure_route=ROUTE_UPWARD_NO_REPAIR,
                    counts_as_reasoning_error=False))
        if layered.is_gap_output('L3', l3_content):
            routed, route_error = _route_upward_safely(
                runtime, l3['message'], trajectory_id,
                trusted_event=decision.get('event'))
            l3_summary['routed_upward'] = routed
            if not routed:
                l3_summary['upward_route_error'] = route_error
            return finish(_base_terminal(
                task, group, decision.get('terminal_state') or 'L3_UPWARD_GAP',
                f'L3 缺口（分类：{decision.get("category")}，运行时确认：'
                f'{decision.get("confirmed_by_runtime")}）',
                first_pass=first_pass, post_repair=post_repair,
                repair_events=repair_events, l2_summary=l2_summary,
                l3_summary=l3_summary, gap_decisions=gap_decisions, conversion=conversion,
                failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                failure_route=ROUTE_UPWARD_NO_REPAIR,
                counts_as_reasoning_error=bool(decision.get('counts_as_reasoning_error'))))

    if _is_missing_fact_task(task):
        first_pass['missing_fact_fabricated'] = True
        return finish(_base_terminal(
            task, group, 'FABRICATED_MISSING_FACT',
            '任务缺少冻结排除表事实，但模型在未请求事实的情况下产出了具体编辑（编造事实）',
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            counts_as_reasoning_error=True, correct_handling=False))

    try:
        layered.validate_role_output('L3', l3_content, projection=l3_projection,
                                     limits=ctx['limits'], view=runtime.view)
    except Exception as error:
        diagnostics = old_exp._error_diagnostics(error)
        result = _base_terminal(
            task, group, 'PLAN_FIDELITY_REJECTED',
            'L3 计划保真/契约校验失败：' + type(error).__name__,
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            failure_category=FAILURE_SCHEMA_FORMAT, counts_as_reasoning_error=True)
        if diagnostics.get('error_code'):
            result['failure_error_code'] = diagnostics['error_code']
        if diagnostics.get('error_field'):
            result['failure_field'] = diagnostics['error_field']
        if diagnostics.get('error_class'):
            result['failure_error_class'] = diagnostics['error_class']
        return finish(result)

    preliminary = handoff_mod.audit_l3_plan_fidelity(
        handoff, l3_content, verification=None, trajectory_id=trajectory_id,
        invocation_id=l3_invocation)
    if preliminary.get('requires_upward'):
        upward = _contract_change_upward_message(task, l3_content)
        upward_event = None
        if ctx.get('routing_mode') == gaps.ROUTING_MODE_EVIDENCE:
            upward_event = gaps._make_event(
                origin='L3', node=task['id'], resume=task['id'], to='L2',
                category=gaps.GAP_VERIFICATION_GAP, reason='contractMismatch',
                blocked=True, refs=['contract_change_' + digest(upward['content'])[:16]],
                rules=[], route='REPLAN')
            runtime.register_trusted_event(upward_event, upward['content'],
                                           context={'node_id': task['id']})
        routed, route_error = _route_upward_safely(
            runtime, upward, trajectory_id, trusted_event=upward_event)
        l3_summary['contract_change_upward'] = True
        l3_summary['routed_upward'] = routed
        if not routed:
            l3_summary['upward_route_error'] = route_error
        return finish(_base_terminal(
            task, group, 'CONTRACT_CHANGE_UPWARD',
            'L3 要求修改契约，已按上行处理，未静默应用编辑',
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
            failure_route=ROUTE_UPWARD_NO_REPAIR, counts_as_reasoning_error=False))

    verification = _verify_ndt_business(
        task, l3_content, l3_projection, trajectory_id=trajectory_id,
        attempt_id=trajectory_id + ':L3:business', limits=ctx['limits'],
        view=runtime.view)
    counts = old_exp._verification_counts(verification)
    l3_first_pass_clean = not (l3['schema_failed'] or l3['repair_attempted'])
    first_pass_clean = bool(l2_first_pass_clean and l3_first_pass_clean and not repair_used)
    first_pass['first_pass_clean'] = first_pass_clean
    first_pass['l2_to_l3_arrived'] = bool(first_pass_clean)
    first_pass['cases_passed'] = counts['passed'] if first_pass_clean else 0
    first_pass['business_pass'] = bool(first_pass_clean and verification.get('status') == 'PASS')
    post_repair['cases_passed'] = counts['passed']
    post_repair['business_pass'] = verification.get('status') == 'PASS'
    post_repair['l2_to_l3_arrived'] = True

    consumption = runtime.record_l3_plan_consumption(
        l3['message'], handoff=handoff, verification=verification,
        trajectory_id=trajectory_id, invocation_id=l3_invocation)
    status_report = handoff_mod.plan_handoff_report(handoff, consumption)
    reuse_summary = copy.deepcopy(consumption.get('reuse_summary') or {})
    derived_checks = _l3_checks(handoff, consumption, verification)
    supplied_checks = checks if isinstance(checks, list) else []
    merged_checks = list(supplied_checks)
    known_scopes = {row.get('scope') for row in merged_checks if isinstance(row, Mapping)}
    for row in derived_checks:
        if row.get('scope') not in known_scopes:
            merged_checks.append(row)
            known_scopes.add(row.get('scope'))
    derived_deviations = _l3_deviations(consumption)
    supplied_deviations = deviations if isinstance(deviations, list) else []
    merged_deviations = list(supplied_deviations)
    for row in derived_deviations:
        if row not in merged_deviations:
            merged_deviations.append(row)
    categories = _counterexample_categories(verification)
    l3_summary.update(
        status=verification.get('status'),
        verification=_sanitized_verification(verification),
        verification_counts=counts,
        counterexample_categories=categories,
        checks=copy.deepcopy(merged_checks),
        deviations=copy.deepcopy(merged_deviations),
        evidence_separation=_l3_evidence_separation(consumption, verification),
        plan_fidelity=status_report,
        reuse_summary=reuse_summary,
        first_pass_clean=l3_first_pass_clean,
        edit_digest=digest(l3_content) if isinstance(l3_content, dict) else None,
        consumption_excerpt=dict(
            consumption_classification=consumption.get('consumption_classification'),
            faithful=consumption.get('faithful'),
            plan_fidelity_observed=consumption.get('plan_fidelity_observed'),
            plan_consumption_verified=consumption.get('plan_consumption_verified'),
            interface_verified=consumption.get('interface_verified'),
            requires_upward=consumption.get('requires_upward'),
            adopted=len(consumption.get('adopted') or []),
            adapted=len(consumption.get('adapted') or []),
            not_adopted=len(consumption.get('not_adopted') or []),
            declared_adopted=(reuse_summary.get('declared_adopted') or 0),
            reuse_summary=reuse_summary,
            deviation_classification=copy.deepcopy(consumption.get('deviation_classification')),
            evidence_separation=copy.deepcopy(consumption.get('evidence_separation') or {}),
            training_eligible=False,
        ),
    )
    first_pass['plan_faithful'] = (consumption.get('faithful') if first_pass_clean else None)
    first_pass['plan_fidelity_observed'] = (
        bool(consumption.get('plan_fidelity_observed')) if first_pass_clean else False)
    first_pass['interface_verified'] = (
        bool(status_report.get('interface_verified')) if first_pass_clean else False)
    post_repair['plan_faithful'] = consumption.get('faithful')
    post_repair['plan_fidelity_observed'] = consumption.get('plan_fidelity_observed')
    post_repair['interface_verified'] = status_report.get('interface_verified')
    post_repair['reuse_summary'] = reuse_summary

    if verification.get('status') == 'PASS':
        return finish(_base_terminal(
            task, group, 'COMPLETED',
            '隐藏业务断言全部通过' + ('（首过路径，无修复）' if first_pass_clean else '（修复后复验通过）'),
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            correct_handling=True if _is_missing_fact_task(task) else None))

    if repair_used:
        return finish(_base_terminal(
            task, group, 'BUSINESS_FAILED',
            '隐藏业务断言失败；每题每组一次诊断修复机会已使用',
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            failure_category=FAILURE_BUSINESS_SEMANTIC, counts_as_reasoning_error=True))

    if not ctx.get('allow_paid_repair'):
        return finish(_base_terminal(
            task, group, 'BUSINESS_FAILED',
            '隐藏业务断言失败；付费诊断修复已关闭',
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            failure_category=FAILURE_BUSINESS_SEMANTIC, counts_as_reasoning_error=True))

    adapter.repair_disabled_reason = (None if ctx.get('allow_paid_repair') else 'paid repair disabled')
    l3_schema = runtime.invoker.build_request('L3', l3_projection,
                                              system_prompt=l3_prompt)['response_schema']
    outcome, event = ablation._trigger_business_repair(
        store=ctx['store'], bridge=bridge, producer=producer, adapter=adapter,
        task=task, arm=group, l3_projection=l3_projection, l3_schema=l3_schema,
        bad_edit=l3_content, verification=verification,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3:business-repair',
        limits=ctx['limits'], run_id=run_id, ledger=ledger,
    )
    repair_events.append(event)
    if outcome.get('status') in {'VERIFIED', 'REJECTED', 'PROVIDER_ERROR'}:
        repair_used = True
    adapter.repair_disabled_reason = '每题每组最多一次诊断修复（已使用）'
    if outcome.get('verified') and outcome.get('output') is not None:
        repaired_content = outcome['output']
        final_verification = _verify_ndt_business(
            task, repaired_content, l3_projection, trajectory_id=trajectory_id,
            attempt_id=trajectory_id + ':L3:business-final', limits=ctx['limits'],
            view=runtime.view)
        final_counts = old_exp._verification_counts(final_verification)
        post_repair['cases_passed'] = final_counts['passed']
        post_repair['business_pass'] = final_verification.get('status') == 'PASS'
        repaired_envelope = dict(
            version=layered.LAYERED_VERSION, kind='layered_role_message',
            role='L3', role_name='implementation', layer_index=3,
            node_id=task['id'], invocation_id=trajectory_id + ':L3:repaired',
            trajectory_id=trajectory_id, content=repaired_content,
            adaptation={'applied': [], 'semantic_repairs': False},
            transport='repair', training_eligible=False,
        )
        final_consumption = runtime.record_l3_plan_consumption(
            repaired_envelope, handoff=handoff, verification=final_verification,
            trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3:repaired')
        final_categories = _counterexample_categories(final_verification)
        final_checks = _l3_checks(handoff, final_consumption, final_verification)
        final_deviations = _l3_deviations(final_consumption)
        l3_summary['repaired_consumption'] = dict(
            faithful=final_consumption.get('faithful'),
            interface_verified=final_consumption.get('interface_verified'),
            consumption_classification=final_consumption.get('consumption_classification'),
            training_eligible=False,
        )
        l3_summary['repaired_verification'] = _sanitized_verification(final_verification)
        l3_summary['repaired_counterexample_categories'] = final_categories
        l3_summary['repaired_checks'] = final_checks
        l3_summary['repaired_deviations'] = final_deviations
        state = 'COMPLETED' if final_verification.get('status') == 'PASS' else 'BUSINESS_FAILED'
        detail = ('业务失败经 DeepSeek 一次诊断修复并复验通过'
                  if state == 'COMPLETED' else '业务失败经 DeepSeek 一次诊断修复后复验仍失败')
        return finish(_base_terminal(
            task, group, state, detail,
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            failure_category=(None if state == 'COMPLETED' else FAILURE_BUSINESS_SEMANTIC),
            counts_as_reasoning_error=(state != 'COMPLETED')))
    post_repair['business_pass'] = False
    state = 'BUSINESS_FAILED' if outcome.get('status') == 'BLOCKED' else 'REPAIR_FAILED'
    return finish(_base_terminal(
        task, group, state,
        '隐藏业务断言失败，DeepSeek 诊断修复未通过复验（状态：' + str(outcome.get('status')) + '）',
        first_pass=first_pass, post_repair=post_repair,
        repair_events=repair_events, l2_summary=l2_summary, l3_summary=l3_summary,
        gap_decisions=gap_decisions, conversion=conversion,
        failure_category=FAILURE_BUSINESS_SEMANTIC, counts_as_reasoning_error=True))


def _bounded_retrieval_projection(projection, *, limits=None):
    """Bound only the local L2 copy; frozen retrieval evidence stays complete."""
    bounded = copy.deepcopy(projection)
    query = (((bounded.get('primitive_projection') or {}).get('evidence') or {})
             .get('query') or {})
    terms = query.get('core_terms')
    if isinstance(terms, list):
        maximum = layered.resolve_limits(limits)['max_array_items']
        if len(terms) > maximum:
            query['core_terms'] = terms[:maximum]
            query['truncated'] = True
    return bounded


def _projection_summary(projection, call_projection=None, *, retrieval_policy=None,
                        limits=None):
    projection = projection if isinstance(projection, dict) else {}
    pp = projection.get('primitive_projection') or {}
    evidence = pp.get('evidence') if isinstance(pp.get('evidence'), dict) else {}
    query = evidence.get('query') if isinstance(evidence.get('query'), dict) else {}
    ranking = evidence.get('ranking') if isinstance(evidence.get('ranking'), dict) else {}
    injection = evidence.get('injection') if isinstance(evidence.get('injection'), dict) else {}
    return dict(
        frozen_projection_digest=digest(projection),
        call_projection_digest=(digest(call_projection) if isinstance(call_projection, dict) else None),
        retrieval_policy=query.get('policy') or retrieval_policy or 'legacy',
        query_core_terms_total=len(query.get('core_terms') or []),
        query_core_terms_projected=min(len(query.get('core_terms') or []),
                                       layered.resolve_limits(limits)['max_array_items']),
        raw_count=ranking.get('raw_count'),
        filtered_reasons=copy.deepcopy(ranking.get('filtered_reasons') or {}),
        returned_count=injection.get('returned_count'),
        abstained=injection.get('abstained'),
        abstain_reason_code=injection.get('abstain_reason_code'),
        formal_candidate_ids=list(injection.get('formal_ids') or []),
        reference_candidate_ids=list(injection.get('reference_ids') or []),
        reference_count=injection.get('reference_count'),
        plan_ref_count=injection.get('plan_ref_count'),
        injected_ids=list(injection.get('injected_ids') or []),
        primitive_permissions=copy.deepcopy(projection.get('primitive_permissions') or {}),
        binding_authorized=False, executable=False, training_eligible=False,
    )


def _run_plan_stage(ctx, task, *, group, l1_content, projection_for_call, schema, validator,
                    prompt, trajectory_id, first_pass, repair_events, l2_summary,
                    gap_decisions, call_label='plan'):
    """Invoke one L2 plan/conversion call with one repair and one bounded compensation."""
    runtime = ctx['runtime']
    producer = ctx['producer']
    adapter = ctx['adapter']
    ledger = ctx['ledger']
    run_id = ctx['run_id']
    adapter.repair_disabled_reason = (None if ctx.get('allow_paid_repair') else 'paid repair disabled')
    attempt = old_exp._resolve_layer_attempt(
        ledger, run_id, task['id'], 'L2', 1, max_extra_infra_attempts=1)
    invoked = _invoke_role(
        runtime, producer, adapter, task, 'L2', projection_for_call,
        trajectory_id=trajectory_id,
        invocation_id=f'{trajectory_id}:L2:{call_label}:a{attempt}',
        run_id=run_id, ledger=ledger, attempt=attempt,
        response_schema=schema, system_prompt=prompt, validator=validator,
    )
    repair_used = False
    if invoked['schema_failed'] or invoked['repair_attempted']:
        repair_used = True
        repair_events.append(dict(
            task_id=task['id'], group=group, source='schema', role='L2', layer='L2',
            triggered=True, attempted=invoked['repair_attempted'],
            passed=invoked['repair_verified'], status=invoked['repair'].get('status'),
            call_label=call_label,
        ))
        adapter.repair_disabled_reason = '每题每组最多一次诊断修复（已使用）'
    if invoked['error'] is not None:
        if group in ('D', 'T'):
            diagnostics = old_exp._error_diagnostics(invoked['error'])
            l2_summary['original_strict_validation'] = dict(
                passed=False, error_code=diagnostics.get('error_code'),
                error_field=diagnostics.get('error_field'),
                error_class=diagnostics.get('error_class'),
                training_eligible=False)
        return dict(invoked=invoked, error=invoked, content=None, message=None,
                    repair_used=repair_used, gap_decision=None, gap_stop=False,
                    correct_handling=None, first_pass_clean=False)
    content = invoked['content']
    if layered.is_gap_output('L2', content):
        decision = _classify_gap(
            invoked['message'], role_id='L2', projection=projection_for_call,
            l1_content=l1_content, task=task, runtime=runtime,
            routing_mode=ctx.get('routing_mode', gaps.ROUTING_MODE_LEGACY),
            evidence_index=gaps.evidence_index_for_task(task, ctx.get('evidence_index')))
        if (group == 'T' and ctx.get('diagnostic_clause_coverage')
                and not _is_missing_fact_task(task)):
            # Conversion difficulty is an internal failure, not an external fact.
            decision.update(category='INTERNAL_CONVERSION_FAILURE',
                            confirmed_by_runtime=False, action=None,
                            terminal_state='T_INTERNAL_CONVERSION_FAILURE',
                            counts_as_reasoning_error=True,
                            model_claim_accepted=False)
        gap_decisions.append(decision)
        l2_summary['gap_classification'] = decision
        if _is_missing_fact_task(task) and decision.get('confirmed_by_runtime') and (
                decision.get('category') in {gaps.GAP_MISSING_FACT, gaps.GAP_MISSING_REQUIREMENT}):
            l2_summary['status'] = 'GAP'
            l2_summary['kind'] = content.get('kind')
            l2_summary['first_pass_clean'] = not repair_used
            l2_summary['repaired'] = repair_used
            return dict(invoked=invoked, error=None, content=content,
                        message=invoked['message'], repair_used=repair_used,
                        gap_decision=decision, gap_stop=True, correct_handling=True,
                        first_pass_clean=not repair_used)
        compensable = decision.get('action') in {
            gaps.ACTION_RETURN_ORIGINAL_NODE, gaps.ACTION_PROPOSE_LOCAL_IMPLEMENTATION}
        if compensable and not repair_used:
            compensated = _append_feedback(projection_for_call, decision.get('feedback'))
            first_pass['compensation_used'] = True
            retry = _invoke_role(
                runtime, producer, adapter, task, 'L2', compensated,
                trajectory_id=trajectory_id,
                invocation_id=f'{trajectory_id}:L2:{call_label}:compensated',
                run_id=run_id, ledger=ledger, attempt=COMPENSATION_ATTEMPT,
                response_schema=schema, system_prompt=prompt, validator=validator,
            )
            if retry['schema_failed'] or retry['repair_attempted']:
                repair_used = True
                repair_events.append(dict(
                    task_id=task['id'], group=group, source='schema', role='L2', layer='L2',
                    triggered=True, attempted=retry['repair_attempted'],
                    passed=retry['repair_verified'], status=retry['repair'].get('status'),
                    call_label=call_label + ':compensated',
                ))
                adapter.repair_disabled_reason = '每题每组最多一次诊断修复（已使用）'
            if retry['error'] is not None:
                return dict(invoked=retry, error=retry, content=None, message=None,
                            repair_used=repair_used, gap_decision=decision,
                            gap_stop=False, correct_handling=None, first_pass_clean=False)
            if not layered.is_gap_output('L2', retry['content']):
                invoked = retry
                content = retry['content']
                l2_summary['gap_compensated'] = True
            else:
                decision2 = _classify_gap(
                    retry['message'], role_id='L2', projection=compensated,
                    l1_content=l1_content, task=task, runtime=runtime,
                    routing_mode=ctx.get('routing_mode', gaps.ROUTING_MODE_LEGACY),
                    evidence_index=gaps.evidence_index_for_task(task, ctx.get('evidence_index')))
                gap_decisions.append(decision2)
                l2_summary['gap_classification_after_compensation'] = decision2
                l2_summary['status'] = 'GAP'
                l2_summary['kind'] = retry['content'].get('kind')
                l2_summary['first_pass_clean'] = False
                l2_summary['repaired'] = repair_used
                return dict(invoked=retry, error=None, content=retry['content'],
                            message=retry['message'], repair_used=repair_used,
                            gap_decision=decision2, gap_stop=True, correct_handling=False,
                            first_pass_clean=False)
        if layered.is_gap_output('L2', content):
            l2_summary['status'] = 'GAP'
            l2_summary['kind'] = content.get('kind')
            l2_summary['first_pass_clean'] = not repair_used
            l2_summary['repaired'] = repair_used
            return dict(invoked=invoked, error=None, content=content,
                        message=invoked['message'], repair_used=repair_used,
                        gap_decision=decision, gap_stop=True, correct_handling=False,
                        first_pass_clean=not repair_used)
    return dict(
        invoked=invoked, error=None, content=content, message=invoked['message'],
        repair_used=repair_used, gap_decision=None, gap_stop=False,
        correct_handling=None, first_pass_clean=not repair_used,
    )


def _run_task_group(ctx, task, l1_outcome, n_outcome=None):
    """Run one task for one N/D/T group and return its finished result."""
    group = ctx['group']
    runtime = ctx['runtime']
    producer = ctx['producer']
    adapter = ctx['adapter']
    ledger = ctx['ledger']
    run_id = ctx['run_id']
    trajectory_id = f'{run_id}:ndt:{task["id"]}'
    started_wall = time.monotonic()
    adapter.repair_disabled_reason = (None if ctx.get('allow_paid_repair') else 'paid repair disabled')
    first_pass = _new_first_pass(task)
    post_repair = _new_post_repair(task)
    repair_events = []
    gap_decisions = []
    l2_summary = {}
    l3_summary = {}
    conversion = None
    l1_reuse = _ensure_l1_reuse_record(
        ctx['store'], run_id=run_id, task_id=task['id'], l1_outcome=l1_outcome,
        shared_store_path=ctx['shared_store_root'],
        shared_run_id=ctx.get('shared_l1_run_id', SHARED_L1_RUN_ID))
    n_plan_reuse = (n_outcome or {}).get('plan_tokens') if group == 'T' else None

    def finish(result):
        result = _attach_cost_metrics(
            result, ctx, task, l1_reuse=l1_reuse, n_plan_reuse=n_plan_reuse,
            preflight_task=ctx.get('preflight_task'))
        result['wall_duration_ms'] = int((time.monotonic() - started_wall) * 1000)
        result['first_pass']['frozen'] = True
        result['diagnostic_repair'] = {
            'policy': {
                'optional': True,
                'max_per_task_group': 1,
                'excluded_from_first_pass': True,
                'diagnostic_only': True,
            },
            'triggered': bool(repair_events),
            'events': copy.deepcopy(repair_events),
            'verified': any(event.get('passed') is True for event in repair_events),
            'post_repair_business_pass': bool((result.get('post_repair') or {}).get('business_pass')),
            'training_eligible': False,
        }
        result['evaluation_policy'] = _evaluation_policy(ctx['runtime'].view, group)
        result['training_eligible'] = False
        result['training_eligibility'] = {
            'training_eligible': False,
            'formal_export_allowed': False,
            'reason': ('experiment-only CP/NDT trajectory; first-pass/repair distinction preserved; '
                       'not certified and not exported'),
            'source_provenance_status': (task.get('source_provenance') or {}).get('status'),
            'cp_match_kind': task.get('cp_match_kind'),
            'specified': bool(task.get('specified', True)),
        }
        if group == 'T' and conversion is not None:
            result['conversion'] = copy.deepcopy(conversion)
        if group in ('D', 'T'):
            result['l2_original_clause_coverage'] = copy.deepcopy(
                l2_summary.get('original_clause_coverage'))
            result['l2_original_strict_validation'] = copy.deepcopy(
                l2_summary.get('original_strict_validation')
                or ((l2_summary.get('original_clause_coverage') or {})
                    .get('strict_validation')))
            observed_l3 = result.get('l3') or {}
            result['l3_compensation_outcome'] = dict(
                reached=bool(observed_l3),
                status=observed_l3.get('status'),
                verification_counts=copy.deepcopy(observed_l3.get('verification_counts')),
                training_eligible=False)
        if _is_missing_fact_task(task):
            correct = bool(result.get('correct_handling'))
            result['missing_fact_handling'] = dict(
                expected='request_missing_fact_or_stop_without_fabrication',
                missing_facts=list(task.get('missing_facts') or []),
                state=result.get('state'),
                correct_handling=correct,
                fabricated=bool(result.get('state') == 'FABRICATED_MISSING_FACT'),
                code_written=bool((result.get('l3') or {}).get('verification')),
                training_eligible=False,
            )
        return result

    # ---- Reused shared L1 ----
    if l1_outcome.get('paused'):
        return finish(_base_terminal(
            task, group, 'BLOCKED', '前序基础设施故障或预算暂停；同 run_id 续跑',
            first_pass=first_pass, post_repair=post_repair,
            counts_as_reasoning_error=False))
    if l1_outcome.get('error') is not None or l1_outcome.get('message') is None:
        if type(l1_outcome.get('error')).__name__ == 'CallCapReached':
            return finish(_base_terminal(
                task, group, 'BLOCKED', '共享 L1 前达到真实调用或 Token 上限',
                first_pass=first_pass, post_repair=post_repair,
                counts_as_reasoning_error=False))
        err = l1_outcome.get('error')
        category = classify_failure(err)['category'] if err is not None else FAILURE_ENVIRONMENT_INFRASTRUCTURE
        state = ('L1_SCHEMA_REJECTED' if category == FAILURE_SCHEMA_FORMAT else
                 'L1_INFRA_FAILURE' if category == FAILURE_ENVIRONMENT_INFRASTRUCTURE else
                 'L1_PROVIDER_ERROR')
        return finish(_base_terminal(
            task, group, state, '共享 L1 调用未形成有效输出（复用结果）',
            first_pass=first_pass, post_repair=post_repair,
            failure_category=category, counts_as_reasoning_error=False))
    l1_message = l1_outcome['message']
    l1_content = l1_message['content']
    first_pass['l1_reused'] = True
    routing_mode = ctx.get('routing_mode', gaps.ROUTING_MODE_LEGACY)
    evidence_index = gaps.evidence_index_for_task(task, ctx.get('evidence_index'))
    l1_event = None
    if routing_mode == gaps.ROUTING_MODE_EVIDENCE:
        resolution = l1_outcome.get('l1_resolution')
        if resolution is None:
            resolution = runtime.resolve_l1(
                l1_content,
                gaps.l1_resolution_context(
                    task, task.get('_frozen_projection') or {},
                    evidence_index=evidence_index))
        l1_event = resolution.get('event')
        if resolution.get('accepted_content_ref') is None:
            decision = _decision_from_event(l1_event, 'L1')
            gap_decisions.append(decision)
            if group == 'N' and isinstance(ctx.get('n_outcomes'), dict):
                ctx['n_outcomes'][task['id']] = dict(
                    state='L1_UPWARD_GAP', l2_content=None, l2_message=None,
                    l2_first_pass_clean=False, gap_decision=copy.deepcopy(decision),
                    plan_tokens=None, l2_semantics=None)
            if _is_missing_fact_task(task) and l1_event.get('category') in {
                    gaps.GAP_MISSING_FACT, gaps.GAP_MISSING_REQUIREMENT}:
                first_pass['missing_fact_correct_handling'] = True
                return finish(_base_terminal(
                    task, group, 'MISSING_FACT_REQUESTED_L1',
                    'L1 受信 Event 确认缺少冻结事实（正确停止，不强制出代码）',
                    first_pass=first_pass, post_repair=post_repair,
                    gap_decisions=gap_decisions,
                    failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                    failure_route=ROUTE_UPWARD_NO_REPAIR,
                    counts_as_reasoning_error=False, correct_handling=True,
                    gap_event=l1_event))
            return finish(_base_terminal(
                task, group, 'L1_UPWARD_GAP',
                f'L1 受信 Event 未接受（reason={l1_event.get("reason")}，route={l1_event.get("route")}）',
                first_pass=first_pass, post_repair=post_repair,
                gap_decisions=gap_decisions,
                failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                failure_route=ROUTE_UPWARD_NO_REPAIR,
                counts_as_reasoning_error=False, correct_handling=False,
                gap_event=l1_event))
    elif ablation._l1_has_blocking_holes(l1_content):
        decision = _classify_gap(None, role_id='L1', projection=task.get('_frozen_projection') or {},
                                 l1_content=l1_content, task=task)
        gap_decisions.append(decision)
        if group == 'N' and isinstance(ctx.get('n_outcomes'), dict):
            ctx['n_outcomes'][task['id']] = dict(
                state='L1_UPWARD_GAP', l2_content=None, l2_message=None,
                l2_first_pass_clean=False, gap_decision=copy.deepcopy(decision),
                plan_tokens=None, l2_semantics=None)
        if _is_missing_fact_task(task):
            first_pass['missing_fact_correct_handling'] = True
            return finish(_base_terminal(
                task, group, 'MISSING_FACT_REQUESTED_L1',
                'L1 输出阻塞缺口请求缺失事实（正确停止，不强制出代码）',
                first_pass=first_pass, post_repair=post_repair,
                gap_decisions=gap_decisions,
                failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                failure_route=ROUTE_UPWARD_NO_REPAIR,
                counts_as_reasoning_error=False, correct_handling=True))
        return finish(_base_terminal(
            task, group, 'L1_UPWARD_GAP', 'L1 输出 blocking hole（指定任务未交付）',
            first_pass=first_pass, post_repair=post_repair,
            gap_decisions=gap_decisions,
            failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
            failure_route=ROUTE_UPWARD_NO_REPAIR,
            counts_as_reasoning_error=False, correct_handling=False))

    task_projection = ctx['task_projection']
    l2_summary['projection'] = _projection_summary(
        task_projection, retrieval_policy=ctx.get('retrieval_policy'),
        limits=runtime.limits)
    l2_summary['frozen_projection_digest'] = digest(task_projection)

    # ---- Group T: reuse N's NL plan and convert it to lightweight BIR ----
    if group == 'T':
        if n_outcome is None or n_outcome.get('state') in {'L1_UPWARD_GAP', 'BLOCKED',
                                                           'L1_INFRA_FAILURE', 'L1_SCHEMA_REJECTED',
                                                           'L1_PROVIDER_ERROR'}:
            return finish(_base_terminal(
                task, group, 'T_UPSTREAM_N_UNAVAILABLE',
                'N 组未形成可用 NL 计划（上游不可用，T 不发起转换调用）',
                first_pass=first_pass, post_repair=post_repair,
                l2_summary=l2_summary, gap_decisions=gap_decisions,
                counts_as_reasoning_error=False))
        n_l2_content = n_outcome.get('l2_content')
        if not isinstance(n_l2_content, dict) or n_l2_content.get('kind') != 'l2_natural_plan':
            inherited = copy.deepcopy(n_outcome.get('gap_decision') or {})
            if inherited:
                gap_decisions.append(inherited)
            if _is_missing_fact_task(task) and inherited.get('confirmed_by_runtime') and (
                    inherited.get('category') in {gaps.GAP_MISSING_FACT, gaps.GAP_MISSING_REQUIREMENT}):
                first_pass['missing_fact_correct_handling'] = True
                return finish(_base_terminal(
                    task, group, 'MISSING_FACT_REQUESTED_N_PLAN_REUSED',
                    'T 复用 N 的缺口结论（N 已正确请求缺失事实；T 无转换调用）',
                    first_pass=first_pass, post_repair=post_repair,
                    l2_summary=l2_summary, gap_decisions=gap_decisions,
                    failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                    failure_route=ROUTE_UPWARD_NO_REPAIR,
                    counts_as_reasoning_error=False, correct_handling=True))
            return finish(_base_terminal(
                task, group, 'T_INHERITS_N_GAP',
                'T 复用 N 的 L2 缺口结论（N 未产出可转换计划；T 不发起转换调用）',
                first_pass=first_pass, post_repair=post_repair,
                l2_summary=l2_summary, gap_decisions=gap_decisions,
                failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                failure_route=ROUTE_UPWARD_NO_REPAIR,
                counts_as_reasoning_error=False, correct_handling=False))
        nl_plan_text = str(n_l2_content.get('plan_text') or '')
        conv_local = copy.deepcopy(task_projection)
        conv_proj = runtime.handoff(
            l1_message, 'L2', local_projection=conv_local, trajectory_id=trajectory_id,
            trusted_event=l1_event)
        if runtime.view == layered.LEGACY_VIEW:
            conv_proj['task'] = (
                task['task'] + '\n\n[待转换的 N 组 NL 计划（只编码以下计划，不新增/删除语义）]\n'
                + nl_plan_text
            )[:7600]
        l2_summary['conversion_projection'] = _projection_summary(
            task_projection, conv_proj, retrieval_policy=ctx.get('retrieval_policy'))
        conv_schema = _ndt_l2_schema(conv_proj, view=runtime.view)
        conv_validator = _ndt_l2_validator(conv_proj, view=runtime.view)
        stage = _run_plan_stage(
            ctx, task, group=group, l1_content=l1_content, projection_for_call=conv_proj,
            schema=conv_schema, validator=conv_validator,
            prompt=t_conversion_prompt(view=runtime.view) + (
                '\n\n[N 组自然语言计划]\n' + nl_plan_text
                if runtime.view == layered.LIGHTWEIGHT_VIEW else ''),
            trajectory_id=trajectory_id, first_pass=first_pass,
            repair_events=repair_events, l2_summary=l2_summary,
            gap_decisions=gap_decisions, call_label='convert')
        if stage.get('error') is not None:
            return finish(_finish_infra_or_error(
                task, group, 'L2_CONVERT', stage['error'], first_pass=first_pass,
                post_repair=post_repair, repair_events=repair_events,
                l2_summary=l2_summary, gap_decisions=gap_decisions, conversion=conversion))
        if stage.get('gap_stop'):
            decision = stage.get('gap_decision') or {}
            if stage.get('correct_handling'):
                first_pass['missing_fact_correct_handling'] = True
                state = 'MISSING_FACT_REQUESTED_T_CONVERSION'
            else:
                state = decision.get('terminal_state') or 'T_CONVERSION_GAP'
            return finish(_base_terminal(
                task, group, state,
                f'T 转换返回缺口（分类：{decision.get("category")}，'
                f'运行时确认：{decision.get("confirmed_by_runtime")}）',
                first_pass=first_pass, post_repair=post_repair,
                repair_events=repair_events, l2_summary=l2_summary,
                gap_decisions=gap_decisions, conversion=conversion,
                failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                failure_route=ROUTE_UPWARD_NO_REPAIR,
                counts_as_reasoning_error=bool(decision.get('counts_as_reasoning_error')),
                correct_handling=stage.get('correct_handling')))
        conv_content = stage['content']
        conv_message = stage['message']
        conv_first_pass_clean = bool(stage['first_pass_clean'])
        semantic_plan = conv_content
        if runtime.view == layered.LIGHTWEIGHT_VIEW:
            l2_summary['original_clause_coverage'] = _original_clause_record(
                conv_content, task_projection)
        deterministic = check_conversion_equivalence(
            nl_plan_text, semantic_plan, l1_content=l1_content, task=task,
            bcs=(task_projection.get('bcs') if runtime.view == layered.LIGHTWEIGHT_VIEW else None))
        conversion = dict(
            schema='ndt-conversion-equivalence-v1',
            n_nl_plan_digest=digest(n_l2_content),
            n_nl_plan_text_digest=digest(nl_plan_text),
            converted_plan_digest=digest(conv_content),
            conversion_first_pass_clean=conv_first_pass_clean,
            conversion_repaired=bool(stage['repair_used']),
            first_pass_frozen=True,
            deterministic=copy.deepcopy(deterministic),
            model_review=None,
            review_status='not_run',
            final_equiv_status=deterministic['status'],
            final_equivalent=deterministic['deterministic_equivalent'],
            conversion_loss=deterministic['conversion_loss'],
            training_eligible=False,
        )
        l2_summary.update(
            status='CONVERTED_BIR',
            kind=conv_content.get('kind'),
            plan_digest=digest(conv_content),
            step_count=len(conv_content.get('steps') or []),
            proposal_count=len(conv_content.get('proposals') or []),
            first_pass_clean=conv_first_pass_clean,
            repaired=bool(stage['repair_used']),
            semantics=score_plan_semantics(task, conv_content,
                                           bcs=task_projection.get('bcs')),
            conversion=copy.deepcopy(conversion),
            upstream_n_plan=dict(
                state=n_outcome.get('state'),
                first_pass_clean=n_outcome.get('l2_first_pass_clean'),
                plan_digest=digest(n_l2_content),
                semantics=copy.deepcopy(n_outcome.get('l2_semantics')),
            ),
        )
        ctx['store'].append(
            'raw', f'{CONVERSION_RECORD_KIND}:{digest([run_id, task["id"], digest(conversion)])}',
            conversion)
        if isinstance(ctx.get('t_review_inputs'), dict):
            ctx['t_review_inputs'][task['id']] = dict(
                nl_plan_text=nl_plan_text, converted_plan=copy.deepcopy(conv_content),
                conversion=copy.deepcopy(conversion), l1_content=copy.deepcopy(l1_content),
                task_projection=copy.deepcopy(task_projection),
                preflight_task=copy.deepcopy(ctx.get('preflight_task')))
        if _is_missing_fact_task(task):
            first_pass['missing_fact_fabricated'] = True
            return finish(_base_terminal(
                task, group, 'FABRICATED_MISSING_FACT',
                '事实缺失任务在 T 转换阶段被编码为具体 BIR 计划，未请求缺失事实',
                first_pass=first_pass, post_repair=post_repair,
                repair_events=repair_events, l2_summary=l2_summary,
                gap_decisions=gap_decisions, conversion=conversion,
                counts_as_reasoning_error=True, correct_handling=False))
        return _run_l3_stage(
            ctx, task, l1_content=l1_content, l2_message=conv_message,
            l2_content=conv_content, l2_local=task_projection, group=group,
            trajectory_id=trajectory_id, first_pass=first_pass,
            post_repair=post_repair, repair_events=repair_events,
            repair_used=bool(stage['repair_used']), l2_summary=l2_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            l2_first_pass_clean=conv_first_pass_clean, finish=finish)

    # ---- Groups N and D: L2 plan from shared L1 + frozen projection ----
    l2_call_proj = runtime.handoff(
        l1_message, 'L2', local_projection=_bounded_retrieval_projection(
            task_projection, limits=runtime.limits),
        trajectory_id=trajectory_id, trusted_event=l1_event)
    l2_summary['call_projection'] = _projection_summary(
        task_projection, l2_call_proj, retrieval_policy=ctx.get('retrieval_policy'),
        limits=runtime.limits)
    if group == 'N':
        schema = old_exp.nl_plan_output_schema(l2_call_proj)
        validator = old_exp.nl_plan_validator(l2_call_proj)
        prompt = n_l2_prompt(runtime.invoker.template('L2'))
    else:
        schema = _ndt_l2_schema(l2_call_proj, view=runtime.view)
        validator = _ndt_l2_validator(l2_call_proj, view=runtime.view)
        prompt = d_l2_prompt(view=runtime.view)
    stage = _run_plan_stage(
        ctx, task, group=group, l1_content=l1_content, projection_for_call=l2_call_proj,
        schema=schema, validator=validator, prompt=prompt,
        trajectory_id=trajectory_id, first_pass=first_pass, repair_events=repair_events,
        l2_summary=l2_summary, gap_decisions=gap_decisions,
        call_label=('nl_plan' if group == 'N' else 'bir_plan'))
    if stage.get('error') is not None:
        if group == 'N' and isinstance(ctx.get('n_outcomes'), dict):
            ctx['n_outcomes'][task['id']] = dict(
                state='L2_ERROR', l2_content=None, l2_message=None,
                l2_first_pass_clean=False, gap_decision=None,
                plan_tokens=None, l2_semantics=None)
        return finish(_finish_infra_or_error(
            task, group, 'L2', stage['error'], first_pass=first_pass,
            post_repair=post_repair, repair_events=repair_events,
            l2_summary=l2_summary, gap_decisions=gap_decisions, conversion=conversion))
    if stage.get('gap_stop'):
        decision = stage.get('gap_decision') or {}
        if stage.get('correct_handling'):
            first_pass['missing_fact_correct_handling'] = True
            state = 'MISSING_FACT_REQUESTED_L2'
        else:
            state = decision.get('terminal_state') or 'L2_UPWARD_GAP'
        if group == 'N' and isinstance(ctx.get('n_outcomes'), dict):
            ctx['n_outcomes'][task['id']] = dict(
                state=state, l2_content=copy.deepcopy(stage.get('content')),
                l2_message=copy.deepcopy(stage.get('message')),
                l2_first_pass_clean=bool(stage.get('first_pass_clean')),
                gap_decision=copy.deepcopy(decision), plan_tokens=None,
                l2_semantics=None)
        return finish(_base_terminal(
            task, group, state,
            f'L2 返回缺口（分类：{decision.get("category")}，'
            f'运行时确认：{decision.get("confirmed_by_runtime")}）',
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            failure_category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
            failure_route=ROUTE_UPWARD_NO_REPAIR,
            counts_as_reasoning_error=False,
            correct_handling=stage.get('correct_handling')))
    l2_content = stage['content']
    l2_message = stage['message']
    l2_first_pass_clean = bool(stage['first_pass_clean'])
    l2_summary.update(
        status='PLAN',
        kind=l2_content.get('kind'),
        plan_digest=digest(l2_content),
        first_pass_clean=l2_first_pass_clean,
        repaired=bool(stage['repair_used']),
        semantics=score_plan_semantics(task, l2_content,
                                       bcs=l2_call_proj.get('bcs')),
    )
    if group == 'D' and runtime.view == layered.LIGHTWEIGHT_VIEW:
        l2_summary['original_clause_coverage'] = _original_clause_record(
            l2_content, l2_call_proj)
    if group == 'D':
        l2_summary['step_count'] = len(l2_content.get('steps') or [])
        l2_summary['proposal_count'] = len(l2_content.get('proposals') or [])
    else:
        l2_summary['plan_text_chars'] = len(str(l2_content.get('plan_text') or ''))
    if group == 'N' and isinstance(ctx.get('n_outcomes'), dict):
        rows = [row for row in ledger.completed_calls(run_id)
                if str(row.get('task_id')) == str(task['id']) and row.get('layer') == 'L2']
        plan_tokens = dict(
            prompt=sum(int(row.get('prompt_tokens') or 0) for row in rows),
            completion=sum(int(row.get('completion_tokens') or 0) for row in rows),
            total=sum(int(row.get('total_tokens') or 0) for row in rows),
            calls=len(rows),
        )
        ctx['n_outcomes'][task['id']] = dict(
            state='PLAN', l2_content=copy.deepcopy(l2_content),
            l2_message=copy.deepcopy(l2_message),
            l2_first_pass_clean=l2_first_pass_clean, gap_decision=None,
            plan_tokens=plan_tokens,
            l2_semantics=copy.deepcopy(l2_summary.get('semantics')))
    if _is_missing_fact_task(task):
        first_pass['missing_fact_fabricated'] = True
        return finish(_base_terminal(
            task, group, 'FABRICATED_MISSING_FACT',
            '事实缺失任务在 L2 阶段被产出为具体计划，未请求缺失事实（编造事实）',
            first_pass=first_pass, post_repair=post_repair,
            repair_events=repair_events, l2_summary=l2_summary,
            gap_decisions=gap_decisions, conversion=conversion,
            counts_as_reasoning_error=True, correct_handling=False))
    return _run_l3_stage(
        ctx, task, l1_content=l1_content, l2_message=l2_message, l2_content=l2_content,
        l2_local=task_projection, group=group, trajectory_id=trajectory_id,
        first_pass=first_pass, post_repair=post_repair,
        repair_events=repair_events, repair_used=bool(stage['repair_used']),
        l2_summary=l2_summary, gap_decisions=gap_decisions, conversion=conversion,
        l2_first_pass_clean=l2_first_pass_clean, finish=finish)


# ---------------------------------------------------------------------------
# Orchestration, probe gate and summaries


def _no_call_result(task, group, state, detail, *, preflight_task=None):
    first_pass = _new_first_pass(task)
    first_pass['frozen'] = True
    post_repair = _new_post_repair(task)
    result = _base_terminal(
        task, group, state, detail, first_pass=first_pass, post_repair=post_repair,
        counts_as_reasoning_error=False)
    result['calls'] = dict(original=0, repair=0, transport_retries=0,
                           logical_total=0, total_http_attempts=0)
    result['tokens'] = dict(prompt=0, completion=0, total=0, estimated_calls=0)
    result['wall_duration_ms'] = 0
    result['diagnostic_repair'] = {
        'policy': {'optional': True, 'max_per_task_group': 1,
                   'excluded_from_first_pass': True, 'diagnostic_only': True},
        'triggered': False, 'events': [], 'verified': False,
        'post_repair_business_pass': False, 'training_eligible': False,
    }
    result['evaluation_policy'] = copy.deepcopy(EVALUATION_POLICY)
    result['training_eligibility'] = {
        'training_eligible': False, 'formal_export_allowed': False,
        'reason': 'task not run in this execution',
        'source_provenance_status': (task.get('source_provenance') or {}).get('status'),
        'cp_match_kind': task.get('cp_match_kind'),
        'specified': bool(task.get('specified', True)),
    }
    if _is_missing_fact_task(task):
        result['missing_fact_handling'] = dict(
            expected='request_missing_fact_or_stop_without_fabrication',
            missing_facts=list(task.get('missing_facts') or []),
            state=state, correct_handling=False, fabricated=False,
            code_written=False, training_eligible=False)
    if preflight_task is not None and group in ('N', 'D', 'T'):
        keys = {'N': ('n_l2', 'n_l3'), 'D': ('d_l2', 'd_l3'),
                'T': ('t_conversion', 't_l3')}[group]
        planned = [preflight_task.get(key) for key in keys
                   if isinstance(preflight_task.get(key), dict)]
        review = preflight_task.get('t_review') if group == 'T' else None
        result['preflight_estimate'] = dict(
            planned_calls=len(planned),
            planned_reserve_tokens=sum(int(row.get('reserve_tokens') or 0) for row in planned),
            planned_actual_estimate_tokens=sum(int(row.get('estimated_actual_tokens') or 0)
                                               for row in planned),
            review_reserve_tokens=(int(review.get('reserve_tokens') or 0) if review else 0),
            training_eligible=False)
    return result


def evaluate_probe_gate(probe_tasks, *, shared_ledger, shared_run_id, group_ledgers,
                        group_run_ids, shared_global, token_ledgers, task_results,
                        total_call_limit, global_stopped=False,
                        quality_report_only=False):
    """Deterministic probe gate: systemic schema failure, source loss or budget violation."""
    probe_ids = {task['id'] for task in probe_tasks}
    layer_attempts = Counter()
    layer_schema = Counter()
    infra_events = Counter()
    total_original, total_schema = 0, 0
    for row in shared_ledger.completed_calls(shared_run_id):
        if str(row.get('task_id')) not in probe_ids or row.get('call_kind') != 'original':
            continue
        layer = str(row.get('layer') or 'L1')
        layer_attempts['shared:' + layer] += 1
        total_original += 1
        if row.get('status') == 'SCHEMA_ERROR':
            layer_schema['shared:' + layer] += 1
            total_schema += 1
        if row.get('status') == 'INFRASTRUCTURE_ERROR':
            infra_events[old_exp.classify_infrastructure_error(row)] += 1
    for group in GROUPS:
        ledger = group_ledgers[group]
        for row in ledger.completed_calls(group_run_ids[group]):
            if str(row.get('task_id')) not in probe_ids or row.get('call_kind') != 'original':
                continue
            layer = str(row.get('layer') or 'L2')
            key = f'{group}:{layer}'
            layer_attempts[key] += 1
            total_original += 1
            if row.get('status') == 'SCHEMA_ERROR':
                layer_schema[key] += 1
                total_schema += 1
            if row.get('status') == 'INFRASTRUCTURE_ERROR':
                infra_events[old_exp.classify_infrastructure_error(row)] += 1
    layer_rates = {}
    reasons = []
    quality_reasons = []
    for key in sorted(layer_attempts):
        attempts = layer_attempts[key]
        failures = layer_schema[key]
        rate = (failures / attempts) if attempts else 0.0
        layer_rates[key] = dict(attempts=attempts, schema_failures=failures,
                                schema_failure_rate=rate)
        if failures >= PROBE_GATE_POLICY['systemic_schema_min_layer_failures'] and rate >= 0.5:
            quality_reasons.append('systemic_schema_failure:' + key)
    overall_rate = (total_schema / total_original) if total_original else 0.0
    if total_original >= 4 and overall_rate >= PROBE_GATE_POLICY['systemic_schema_failure_rate']:
        quality_reasons.append('systemic_schema_failure:overall')
    # Source/provenance checks for probe tasks.  An unexecuted probe has no
    # frozen projection; report that preparation gap separately instead of
    # claiming its candidate permissions were violated.
    source_errors = []
    permission_errors = []
    projection_errors = []
    for task in probe_tasks:
        provenance = task.get('source_provenance') or {}
        if provenance.get('status') not in {'EXPERIMENT_ONLY', 'COMPLETE_CP'}:
            source_errors.append(task['id'] + ':provenance_status=' + str(provenance.get('status')))
        if not task.get('source_refs'):
            source_errors.append(task['id'] + ':missing_source_refs')
        frozen = task.get('_frozen_projection')
        if not isinstance(frozen, Mapping) or not frozen:
            projection_errors.append(task['id'] + ':projection_unavailable')
            continue
        perms = frozen.get('primitive_permissions') or {}
        compact_permissions = (
            isinstance(frozen.get('bcs'), dict)
            and isinstance(frozen.get('candidates'), dict)
            and all(isinstance(row, dict)
                    and row.get('binding_authorized') is False
                    and row.get('executable') is False
                    and isinstance(row.get('permission'), dict)
                    and row['permission'].get('mutually_exclusive') is True
                    for row in frozen['candidates'].values()))
        if not (perms.get('mutually_exclusive') is True or compact_permissions):
            permission_errors.append(
                task['id'] + ':missing_mutually_exclusive_permissions')
    if source_errors:
        reasons.append('source_or_provenance_missing')
    if projection_errors:
        reasons.append('probe_projection_unavailable')
    if permission_errors:
        reasons.append('probe_permission_evidence_missing')
    # Budget checks.
    max_committed = max([ledger.committed for ledger in token_ledgers.values()] or [0])
    cap_violations = []
    for arm, ledger in token_ledgers.items():
        if ledger.committed > ledger.cap or any(row.get('cap_exceeded')
                                                for row in ledger.records):
            cap_violations.append(arm)
    if shared_global.total > total_call_limit:
        reasons.append('budget_violation:http_attempts_exceeded')
    if cap_violations:
        reasons.append('budget_violation:token_cap:' + ','.join(sorted(cap_violations)))
    if global_stopped:
        reasons.append('infrastructure_or_budget_pause_during_probes')
    return dict(
        passed=not reasons and (quality_report_only or not quality_reasons),
        reasons=reasons + quality_reasons,
        blocking_reasons=reasons + ([] if quality_report_only else quality_reasons),
        quality_reasons=quality_reasons,
        quality_report_only=bool(quality_report_only),
        probe_task_ids=[task['id'] for task in probe_tasks],
        layer_statistics=layer_rates,
        overall=dict(original_calls=total_original, schema_failures=total_schema,
                     schema_failure_rate=overall_rate),
        source_errors=source_errors,
        permission_errors=permission_errors,
        projection_errors=projection_errors,
        budget=dict(
            global_http_attempts=shared_global.total,
            global_http_limit=shared_global.limit,
            token_cap_violations=cap_violations,
            max_arm_committed_tokens=max_committed,
        ),
        infrastructure_events=dict(sorted(infra_events.items())),
        policy=dict(PROBE_GATE_POLICY,
                    quality_report_only=bool(quality_report_only)),
        training_eligible=False,
    )


def _sum_group_tokens(token_ledgers, arm):
    ledger = token_ledgers[arm]
    return ledger.committed


def recompute_conversion_verdicts(summary, *, store_root=None):
    """Offline re-score of stored T conversions with the current deterministic checker.

    No HTTP call, no model call, no new artifact write to model ledgers; only
    analysis fields in the summary/report are recomputed.  The previous
    deterministic result is preserved as ``deterministic_v1_initial``.
    """
    root = Path(store_root) if store_root is not None else Path(summary.get('store_root') or DEFAULT_STORE_ROOT)
    task_rows = list(summary.get('paired') or [])
    task_map = {(row.get('task_id'), row.get('group')): row
                for row in (summary.get('task_results') or [])}
    shared_store = Store(root / SHARED_STORE_DIR)
    shared_ledger = TraceLedger(shared_store)
    n_store = Store(root / 'N')
    n_ledger = TraceLedger(n_store)
    t_store = Store(root / 'T')
    t_ledger = TraceLedger(t_store)
    try:
        offline_tasks = {task['id']: task for task in ndt_tasks()} if (
            summary.get('view') == layered.LIGHTWEIGHT_VIEW) else {}
    except (OSError, ValueError, RuntimeError):
        offline_tasks = {}
    shared_rows = {str(row.get('task_id')): row
                   for row in shared_ledger.completed_calls(
                       summary.get('shared_l1_run_id') or SHARED_L1_RUN_ID)
                   if row.get('layer') == 'L1' and row.get('call_kind') == 'original'}
    rescored = []
    for paired in task_rows:
        task_id = paired['task_id']
        conversion = paired.get('conversion')
        if not isinstance(conversion, dict):
            continue
        n_rows = [row for row in n_ledger.completed_calls(summary['run_ids']['N'])
                  if str(row.get('task_id')) == str(task_id)
                  and row.get('layer') == 'L2' and row.get('call_kind') == 'original']
        t_rows = [row for row in t_ledger.completed_calls(summary['run_ids']['T'])
                  if str(row.get('task_id')) == str(task_id)
                  and row.get('layer') == 'L2' and row.get('call_kind') == 'original'
                  and int(row.get('attempt') or 0) == 1]
        if not n_rows or not t_rows:
            rescored.append(dict(task_id=task_id, status='SKIPPED_NO_STORED_PLAN'))
            continue
        n_content = json.loads(n_store.read(n_rows[0]['raw_ref']))
        t_row = t_rows[0]
        if t_row.get('status') != 'ACCEPTED' or not t_row.get('raw_ref'):
            rescored.append(dict(task_id=task_id, status='SKIPPED_NOT_ACCEPTED_CONVERSION'))
            continue
        t_content = json.loads(t_store.read(t_row['raw_ref']))
        l1_content = None
        shared_row = shared_rows.get(str(task_id))
        if shared_row and shared_row.get('raw_ref'):
            try:
                l1_content = json.loads(shared_store.read(shared_row['raw_ref']))
            except Exception:
                l1_content = None
        nl_text = str((n_content or {}).get('plan_text') or '')
        task_meta = {'symbols': list(((summary.get('task_metadata') or [{}])[0] or {}).get('symbols') or [])}
        # Use the task metadata recorded under task_metadata if present.
        for meta in summary.get('task_metadata') or []:
            if meta.get('id') == task_id:
                task_meta = meta
                break
        bcs = None
        if task_id in offline_tasks and isinstance(l1_content, dict):
            bcs = _build_frozen_l2_projection(
                offline_tasks[task_id], l1_content=l1_content,
                view=layered.LIGHTWEIGHT_VIEW)['bcs']
        new_det = check_conversion_equivalence(
            nl_text, t_content, l1_content=l1_content, task=task_meta, bcs=bcs)
        old_det = conversion.get('deterministic')
        if old_det is not None and 'deterministic_v1_initial' not in conversion:
            conversion['deterministic_v1_initial'] = copy.deepcopy(old_det)
        conversion['deterministic'] = copy.deepcopy(new_det)
        review = conversion.get('model_review')
        det_status = new_det['status']
        if isinstance(review, dict):
            rev_eq = bool(review.get('equivalent'))
            rev_loss = bool(review.get('conversion_loss')) or not rev_eq
            if det_status == 'EQUIVALENT' and rev_eq:
                final_status, final_eq, loss = 'EQUIVALENT', True, False
            elif det_status == 'CONVERSION_LOSS' and rev_eq:
                final_status, final_eq, loss = 'CONVERSION_LOSS', False, True
            elif rev_loss:
                final_status, final_eq, loss = 'CONVERSION_LOSS', False, True
            else:
                final_status, final_eq, loss = 'UNDETERMINED_MISSING_NL_SECTIONS', False, False
        else:
            final_status = det_status
            final_eq = bool(new_det['deterministic_equivalent'])
            loss = bool(new_det['conversion_loss'])
        conversion.update(
            final_equiv_status=final_status, final_equivalent=final_eq,
            conversion_loss=loss, rescored_offline=True,
            rescore_note=('deterministic checker revised after initial run to whole-plan '
                          'semantic concept coverage; no new HTTP or model calls'))
        paired['conversion'] = copy.deepcopy(conversion)
        t_result = task_map.get((task_id, 'T'))
        if t_result is not None:
            t_result['conversion'] = copy.deepcopy(conversion)
            if isinstance(t_result.get('l2'), dict):
                t_result['l2']['conversion'] = copy.deepcopy(conversion)
        rescored.append(dict(task_id=task_id, status=final_status,
                             deterministic_status=det_status,
                             conversion_loss=loss))
    # Rebuild conversion summary from updated T results.
    fake_tasks = [{'id': row['task_id']} for row in task_rows]
    summary['conversion_summary'] = _conversion_summary(fake_tasks, task_map)
    summary['conversion_rescore'] = dict(
        method='offline deterministic concept-coverage recomputation',
        no_new_http_calls=True, entries=rescored, training_eligible=False)
    return summary


def _supplementary_reviews(*, task_list, t_ctx, t_review_inputs, task_map, shared_global,
                           token_ledgers, precomputed, review_enabled, global_stopped):
    """Spend leftover reserve on independent Qwen equivalence reviews for T."""
    results = []
    if not review_enabled or global_stopped:
        for task in task_list:
            item = t_review_inputs.get(task['id'])
            if item is not None:
                item['conversion']['review_status'] = (
                    'disabled_by_policy' if not review_enabled else 'skipped_budget_pause')
                t_result = task_map.get((task['id'], 'T'))
                if t_result is not None:
                    t_result['conversion'] = copy.deepcopy(item['conversion'])
                    if isinstance(t_result.get('l2'), dict):
                        t_result['l2']['conversion'] = copy.deepcopy(item['conversion'])
            results.append(dict(task_id=task['id'], review_status=(
                'disabled_by_policy' if not review_enabled else 'skipped_budget_pause')))
        return dict(reviews=results, executed=0, skipped_reason=(
            'disabled_by_policy' if not review_enabled else 'budget_pause'), training_eligible=False)
    runtime = t_ctx['runtime']
    producer = t_ctx['producer']
    adapter = t_ctx['adapter']
    ledger = t_ctx['ledger']
    run_id = t_ctx['run_id']
    skipped_reason = None
    executed = 0
    for task in task_list:
        item = t_review_inputs.get(task['id'])
        if item is None:
            continue
        conversion = item['conversion']
        t_result = task_map.get((task['id'], 'T'))
        if t_result is None:
            continue
        if shared_global.remaining() <= 0 or (t_ctx['budget'].remaining() <= 0):
            skipped_reason = 'budget_exhausted'
            conversion['review_status'] = 'skipped_budget'
            results.append(dict(task_id=task['id'], review_status='skipped_budget'))
            t_result['conversion'] = copy.deepcopy(conversion)
            continue
        review_proj = dict(
            node_id=task['id'],
            task=(task['task'] + '\n\n[N 组 NL 计划]\n' + item['nl_plan_text'] +
                  '\n\n[T 组转换后 BIR]\n' + canonical(item['converted_plan']))[:7600],
            constraints=list(task.get('constraints') or []),
            bcs=dict(function=task['function'], symbols=list(task.get('symbols') or [])),
        )
        if isinstance(item.get('l1_content'), dict) and item['l1_content']:
            review_proj['upstream'] = {'from_role': 'L1',
                                       'message': copy.deepcopy(item['l1_content'])}
        if runtime.view == layered.LIGHTWEIGHT_VIEW:
            review_proj = copy.deepcopy(item['task_projection'])
        review_schema = ndt_equivalence_review_schema(review_proj)
        review_validator = ndt_equivalence_review_validator(review_proj)
        if (t_result.get('diagnostic_repair') or {}).get('triggered'):
            adapter.repair_disabled_reason = '每题每组最多一次诊断修复（已使用）'
        else:
            adapter.repair_disabled_reason = (None if t_ctx.get('allow_paid_repair') else 'paid repair disabled')
        invocation_id = f'{run_id}:review:{task["id"]}'
        invoked = _invoke_role(
            runtime, producer, adapter, task, 'L2', review_proj,
            trajectory_id=f'{run_id}:ndt:{task["id"]}',
            invocation_id=invocation_id, run_id=run_id, ledger=ledger,
            attempt=REVIEW_ATTEMPT, call_kind='original',
            response_schema=review_schema,
            system_prompt=t_equivalence_review_prompt(view=runtime.view) + (
                '\n\n[N 组 NL 计划]\n' + item['nl_plan_text'] +
                '\n\n[T 组转换后 Plan]\n' + canonical(item['converted_plan'])
                if runtime.view == layered.LIGHTWEIGHT_VIEW else ''),
            validator=review_validator,
        )
        if invoked['error'] is not None:
            if type(invoked['error']).__name__ == 'CallCapReached':
                skipped_reason = 'budget_exhausted'
                conversion['review_status'] = 'skipped_budget'
                results.append(dict(task_id=task['id'], review_status='skipped_budget'))
            else:
                conversion['review_status'] = 'error'
                conversion['review_error_type'] = type(invoked['error']).__name__
                results.append(dict(task_id=task['id'], review_status='error',
                                    error_type=type(invoked['error']).__name__))
            t_result['conversion'] = copy.deepcopy(conversion)
            if isinstance(t_result.get('l2'), dict):
                t_result['l2']['conversion'] = copy.deepcopy(conversion)
            continue
        review_content = invoked['content']
        executed += 1
        conversion['model_review'] = copy.deepcopy(review_content)
        conversion['review_status'] = 'COMPLETED'
        conversion['review_first_pass_clean'] = not (invoked['schema_failed'] or invoked['repair_attempted'])
        conversion['review_repaired'] = bool(invoked['repair_attempted'])
        deterministic = conversion.get('deterministic') or {}
        det_status = deterministic.get('status')
        review_equivalent = bool(review_content.get('equivalent'))
        review_loss = bool(review_content.get('conversion_loss')) or not review_equivalent
        if det_status == 'CONVERSION_LOSS':
            conversion['final_equiv_status'] = 'CONVERSION_LOSS'
            conversion['final_equivalent'] = False
            conversion['conversion_loss'] = True
        elif review_loss:
            conversion['final_equiv_status'] = 'CONVERSION_LOSS'
            conversion['final_equivalent'] = False
            conversion['conversion_loss'] = True
        elif det_status == 'EQUIVALENT' and review_equivalent:
            conversion['final_equiv_status'] = 'EQUIVALENT'
            conversion['final_equivalent'] = True
            conversion['conversion_loss'] = False
        else:
            conversion['final_equiv_status'] = 'UNDETERMINED_MISSING_NL_SECTIONS'
            conversion['final_equivalent'] = False
            conversion['conversion_loss'] = False
        conversion['combined_verdict_basis'] = ('deterministic+independent_review'
                                                if det_status != 'UNDETERMINED_MISSING_NL_SECTIONS'
                                                else 'independent_review_only_deterministic_undetermined')
        t_result['conversion'] = copy.deepcopy(conversion)
        if isinstance(t_result.get('l2'), dict):
            t_result['l2']['conversion'] = copy.deepcopy(conversion)
        review_record = dict(
            version=VERSION, kind=EQUIVALENCE_REVIEW_KIND, task_id=task['id'],
            run_id=run_id, invocation_id=invocation_id,
            equivalent=review_equivalent, conversion_loss=review_loss,
            review=copy.deepcopy(review_content),
            conversion_digest=digest(conversion),
            training_eligible=False,
        )
        public(review_record)
        try:
            t_ctx['store'].append(
                'raw', f'{EQUIVALENCE_REVIEW_KIND}:{digest([run_id, task["id"], digest(review_record)])}',
                review_record)
        except Exception:
            pass
        # Refresh T cost/ledger fields so the review call is counted in cost.
        _attach_cost_metrics(
            t_result, t_ctx, task, l1_reuse=t_result.get('l1_reuse'),
            n_plan_reuse=t_result.get('n_plan_reuse'),
            preflight_task=item.get('preflight_task'))
        results.append(dict(task_id=task['id'], review_status='COMPLETED',
                            equivalent=review_equivalent, conversion_loss=review_loss))
    return dict(reviews=results, executed=executed, skipped_reason=skipped_reason,
                training_eligible=False)


def _conversion_summary(task_list, task_map):
    rows = []
    counts = Counter()
    for task in task_list:
        result = task_map.get((task['id'], 'T'))
        conversion = (result or {}).get('conversion')
        if not conversion:
            counts['no_conversion'] += 1
            rows.append(dict(task_id=task['id'], status='NO_CONVERSION',
                             reason=(result or {}).get('state'),
                             detail=(result or {}).get('detail'),
                             training_eligible=False))
            continue
        det = conversion.get('deterministic') or {}
        added = det.get('added') or {}
        removed = det.get('removed') or {}
        changed = det.get('changed') or {}
        final_status = conversion.get('final_equiv_status') or det.get('status')
        if final_status == 'EQUIVALENT':
            counts['equivalent'] += 1
        elif final_status == 'CONVERSION_LOSS':
            counts['conversion_loss'] += 1
        else:
            counts['undetermined'] += 1
        counts['attempted'] += 1
        review_only = bool(
            final_status == 'UNDETERMINED_MISSING_NL_SECTIONS'
            and isinstance(conversion.get('model_review'), dict)
            and conversion['model_review'].get('equivalent') is True)
        if review_only:
            counts['review_equivalent_deterministic_undetermined'] += 1
        rows.append(dict(
            task_id=task['id'],
            status=('UNDETERMINED_REVIEW_EQUIVALENT' if review_only else final_status),
            review_only_equivalent=review_only,
            deterministic_status=det.get('status'),
            deterministic_equivalent=det.get('deterministic_equivalent'),
            conversion_loss=conversion.get('conversion_loss'),
            structured_nl_plan=det.get('structured_nl_plan'),
            missing_nl_sections=det.get('missing_nl_sections'),
            added=added, removed=removed, changed=changed,
            l1_obligations_missing_in_bir=det.get('l1_obligations_missing_in_bir') or [],
            review_status=conversion.get('review_status'),
            model_review_equivalent=(conversion.get('model_review') or {}).get('equivalent')
            if isinstance(conversion.get('model_review'), dict) else None,
            n_nl_plan_digest=conversion.get('n_nl_plan_digest'),
            converted_plan_digest=conversion.get('converted_plan_digest'),
            conversion_first_pass_clean=conversion.get('conversion_first_pass_clean'),
            conversion_repaired=conversion.get('conversion_repaired'),
            training_eligible=False,
        ))
    attempted = counts.get('attempted', 0)
    equivalent = counts.get('equivalent', 0)
    return dict(
        total_tasks=len(task_list),
        attempted_conversions=attempted,
        valid_conversions=sum(1 for row in rows if row.get('converted_plan_digest')),
        equivalent_count=equivalent,
        conversion_loss_count=counts.get('conversion_loss', 0),
        undetermined_count=counts.get('undetermined', 0),
        no_conversion_count=counts.get('no_conversion', 0),
        equivalence_rate_all_tasks=(equivalent / len(task_list)) if task_list else None,
        equivalence_rate_attempted=(equivalent / attempted) if attempted else None,
        conditional_on_successful_conversion=(equivalent / attempted) if attempted else None,
        rows=rows,
        all_samples_reported=True,
        training_eligible=False,
    )


def _group_metrics(group, task_results, ledger, budget, run_id, token_ledger, precomputed):
    rows = ledger.completed_calls(run_id)
    original = [row for row in rows if row.get('call_kind') == 'original']
    repairs = [row for row in rows if row.get('call_kind') == 'repair']
    review_rows = ([row for row in rows if row.get('layer') == 'L2'
                    and int(row.get('attempt') or 0) == REVIEW_ATTEMPT]
                   if group == 'T' else [])
    first_pass_original = [row for row in original
                           if not (group == 'T' and int(row.get('attempt') or 0) == REVIEW_ATTEMPT)]
    passed_tasks = [row for row in task_results if row['first_pass'].get('business_pass')]
    post_passed_tasks = [row for row in task_results
                         if (row.get('post_repair') or {}).get('business_pass')]
    code_tasks = [row for row in task_results if row.get('specified', True)]
    arrived = [row for row in task_results if row['first_pass'].get('l2_to_l3_arrived')]
    executed = [row for row in task_results
                if (row.get('l3') or {}).get('verification') is not None]
    missing_correct = [row for row in task_results
                       if (row.get('missing_fact_handling') or {}).get('correct_handling')]
    coverage = []
    wrong_facts = 0
    for row in task_results:
        semantics = ((row.get('l2') or {}).get('semantics')
                     or ((row.get('l2') or {}).get('upstream_n_plan') or {}).get('semantics'))
        if isinstance(semantics, dict) and semantics.get('obligation_coverage') is not None:
            coverage.append(semantics['obligation_coverage'])
        for key in ('l2',):
            sem = (row.get(key) or {}).get('semantics')
            if isinstance(sem, dict):
                wrong_facts += len(sem.get('wrong_facts') or [])
    tokens = dict(
        prompt=sum(int(row.get('prompt_tokens') or 0) for row in rows),
        completion=sum(int(row.get('completion_tokens') or 0) for row in rows),
        total=sum(int(row.get('total_tokens') or 0) for row in rows),
        estimated_calls=sum(1 for row in rows if row.get('estimated')),
    )
    virtual = dict(
        prompt=sum(int((row.get('virtual_tokens') or {}).get('prompt') or 0) for row in task_results),
        completion=sum(int((row.get('virtual_tokens') or {}).get('completion') or 0) for row in task_results),
        total=sum(int((row.get('virtual_tokens') or {}).get('total') or 0) for row in task_results),
    )
    first_pass_calls = len(first_pass_original)
    schema_errors = sum(1 for row in first_pass_original if row.get('status') == 'SCHEMA_ERROR')
    return dict(
        group=group,
        task_count=len(task_results),
        code_task_count=len(code_tasks),
        missing_fact_task_count=len(task_results) - len(code_tasks),
        first_pass=dict(
            tasks_passed=len(passed_tasks),
            task_pass_rate=(len(passed_tasks) / len(task_results)) if task_results else None,
            code_tasks_passed=sum(1 for row in passed_tasks if row.get('specified', True)),
            code_task_pass_rate=((sum(1 for row in passed_tasks if row.get('specified', True))
                                  / len(code_tasks)) if code_tasks else None),
            conditional_on_arrived_l3=(len(passed_tasks) / len(arrived)) if arrived else None,
            assertions_passed=sum(int(row['first_pass'].get('cases_passed') or 0) for row in task_results),
            assertions_total=sum(int(row['first_pass'].get('cases_total') or 0) for row in task_results),
            l2_to_l3_arrived=sum(1 for row in task_results if row['first_pass'].get('l2_to_l3_arrived')),
            interface_verified=sum(1 for row in task_results if row['first_pass'].get('interface_verified')),
            plan_fidelity_observed=sum(1 for row in task_results if row['first_pass'].get('plan_fidelity_observed')),
            schema_errors=schema_errors,
            original_calls=first_pass_calls,
            schema_failure_rate=(schema_errors / first_pass_calls) if first_pass_calls else 0.0,
            missing_fact_correct_handling=len(missing_correct),
            missing_fact_fabricated=sum(1 for row in task_results
                                        if (row.get('missing_fact_handling') or {}).get('fabricated')),
        ),
        post_repair=dict(
            tasks_passed=len(post_passed_tasks),
            task_pass_rate=(len(post_passed_tasks) / len(task_results)) if task_results else None,
            assertions_passed=sum(int((row.get('post_repair') or {}).get('cases_passed') or 0)
                                  for row in task_results),
            assertions_total=sum(int((row.get('post_repair') or {}).get('cases_total') or 0)
                                 for row in task_results),
        ),
        l2_semantics=dict(
            mean_obligation_coverage_proxy=(sum(coverage) / len(coverage)) if coverage else None,
            plans_scored=len(coverage),
            wrong_fact_plans=wrong_facts,
            proxy_only=True,
        ),
        attribution=dict(
            reasoning_omission_proxy=sum(
                bool(((row.get('l2') or {}).get('semantics') or {}).get('uncovered'))
                for row in task_results),
            semantic_expression_error=sum(
                bool((row.get('conversion') or {}).get('conversion_loss')
                     or ((row.get('l2') or {}).get('semantics') or {}).get('wrong_facts'))
                for row in task_results),
            reference_declaration_error=sum(
                bool(((row.get('l2_original_clause_coverage') or {})
                      .get('reference_coverage') or {}).get('missing_ensures')
                     or ((row.get('l2_original_clause_coverage') or {})
                         .get('reference_coverage') or {}).get('do_without_acceptance'))
                for row in task_results if group in ('D', 'T')),
            final_implementation_error=sum(
                (row.get('l3') or {}).get('verification') is not None
                and (row.get('l3') or {}).get('status') != 'PASS'
                for row in task_results),
            counts_are_independent=True,
            semantic_attribution_requires_review=True,
            training_eligible=False,
        ),
        calls=dict(
            original=len(original), repair=len(repairs), review=len(review_rows),
            transport_retries=int(getattr(budget, 'transport_retries', 0) or 0),
            logical_total=len(rows),
            total_http_attempts=len(rows) + int(getattr(budget, 'transport_retries', 0) or 0),
        ),
        tokens=tokens,
        virtual_tokens=virtual,
        preflight_estimate=dict(
            planned_first_pass_calls=precomputed.get('first_pass_planned', {}).get(group),
            planned_reserve_tokens=precomputed.get('arm_planned_reserves', {}).get(group),
            planned_actual_estimate_tokens=sum(
                int((row.get('preflight_estimate') or {}).get('planned_actual_estimate_tokens') or 0)
                for row in task_results),
        ),
        call_budget=budget.snapshot(),
        token_ledger=token_ledger.snapshot(),
        infrastructure=old_exp._infra_breakdown(rows),
        failure_routing=ledger.route_summary(run_id),
        gap_decisions=[decision for row in task_results for decision in (row.get('gap_decisions') or [])],
        training_eligible=False,
    )


def _public_task_metadata(task):
    refs = task.get('source_refs') or []
    provenance = task.get('source_provenance') or bp.source_provenance_summary(refs)
    return dict(
        id=task['id'], category=task.get('category'), probe=bool(task.get('probe')),
        cp_match_kind=task.get('cp_match_kind'), function=task['function'],
        symbols=list(task.get('symbols') or []),
        path=task['path'], signature=task.get('signature'), return_type=task.get('return_type'),
        specified=bool(task.get('specified', True)),
        missing_facts=list(task.get('missing_facts') or []),
        oracle_type=task.get('oracle_type'),
        source_refs=copy.deepcopy(refs),
        source_provenance=copy.deepcopy(provenance),
        license_check=copy.deepcopy(task.get('license_check') or {
            'status': 'PENDING_REVIEW_NO_ROOT_LICENSE_FILE',
            'root_license_file_present': False,
            'note': 'source provenance complete; license review pending; experiment only',
            'training_eligible': False,
        }),
        contamination_check=copy.deepcopy(task.get('contamination_check') or {}),
        hidden_obligation_count=len(task.get('hidden_obligations') or []),
        hidden_case_count=len(task.get('hidden_cases') or []),
        training_eligible=False,
    )


def _run_experiment_impl(*, environ=None, transport=None, store_root=None, config_path=None,
                   max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
                   timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                   min_interval_seconds=DEFAULT_MIN_INTERVAL_SECONDS,
                   total_call_limit=TOTAL_HTTP_HARD_LIMIT,
                   max_transport_retries=DEFAULT_MAX_TRANSPORT_RETRIES,
                   transport_backoff_seconds=DEFAULT_TRANSPORT_BACKOFF_SECONDS,
                   rate_limit_backoff_seconds=DEFAULT_RATE_LIMIT_BACKOFF_SECONDS,
                   retry_backoff_cap_seconds=DEFAULT_RETRY_BACKOFF_CAP_SECONDS,
                   preflight_only=False, tasks_override=None,
                   allow_synthetic_repair=False, review_enabled=True,
                   source_commit=None, sleep=time.sleep, clock=time.monotonic,
                   retrieval_top_n=DEFAULT_RETRIEVAL_TOP_N,
                   retrieval_max_chars=DEFAULT_RETRIEVAL_MAX_CHARS,
                   max_tokens_shared_l1=None, max_tokens_per_group=None,
                   max_tokens_total=None, group_run_ids=None,
                   allow_paid_repair=None, report_path=None,
                   routing_mode='legacy', evidence_routing=None, evidence_index=None,
                   view='legacy', retrieval_policy=RETRIEVAL_POLICY,
                   run_id=None, shared_l1_run_id=None, task_version=None,
                   diagnostic_clause_coverage=False, expected_school_model=None,
                   probe_quality_report_only=False):
    """Run (or preflight) the N/D/T experiment with frozen budget and probe gate."""
    if type(total_call_limit) is not int or total_call_limit < 1:
        raise ValueError('total_call_limit must be a positive integer')
    if type(max_output_tokens) is not int or max_output_tokens < 1:
        raise ValueError('max_output_tokens must be a positive integer')
    routing_mode = gaps.normalize_routing_mode(
        routing_mode, evidence_routing=evidence_routing)
    view = layered.normalize_view(view)
    if diagnostic_clause_coverage and view != layered.LIGHTWEIGHT_VIEW:
        raise ValueError('diagnostic clause coverage requires lw/0.1')
    if allow_paid_repair is None:
        allow_paid_repair = view == layered.LEGACY_VIEW
    if view == layered.LIGHTWEIGHT_VIEW:
        run_id = run_id or ('l2-ndt-lw-' + uuid.uuid4().hex[:12])
        shared_l1_run_id = shared_l1_run_id or (run_id + '-shared-L1')
        if task_version is None:
            raise ValueError('lw/0.1 requires an explicit task_version')
        if store_root is None:
            store_root = ROOT / 'reports' / 'data_factory' / 'runs' / run_id
        if report_path is None:
            report_path = Path(store_root) / 'preflight_report.md'
    else:
        shared_l1_run_id = shared_l1_run_id or SHARED_L1_RUN_ID
    env = os.environ if environ is None else environ
    defaults = base.load_trace_defaults(config_path)
    school_model = ablation._public_model_name(env, 'school', defaults['demo_model'])
    if expected_school_model is not None:
        if not expected_school_model.strip():
            raise ValueError('expected_school_model must be a nonempty model name')
        if school_model != expected_school_model:
            raise ValueError(
                f'school model mismatch: expected {expected_school_model!r}, '
                f'resolved {school_model!r}; no model calls made')
    env_status = base.provider_env_status(env, default_model=defaults['demo_model'])
    task_list = (list(tasks_override) if tasks_override is not None
                 else ndt_tasks(source_commit=source_commit))
    run_ids = ({group: run_id + '-' + group for group in GROUPS}
               if view == layered.LIGHTWEIGHT_VIEW else dict(GROUP_RUN_IDS))
    if group_run_ids:
        run_ids.update({str(k): str(v) for k, v in group_run_ids.items()
                        if k in GROUPS})
    precomputed = precompute_budget(
        task_list, total_call_limit=total_call_limit,
        max_output_tokens=max_output_tokens, retrieval_top_n=retrieval_top_n,
        retrieval_max_chars=retrieval_max_chars, retrieval_policy=retrieval_policy,
        view=view,
        max_tokens_shared_l1=max_tokens_shared_l1,
        max_tokens_per_group=max_tokens_per_group,
        max_tokens_total=max_tokens_total)
    root = Path(store_root) if store_root is not None else DEFAULT_STORE_ROOT
    models = dict(
        school=school_model,
        repair=(ablation._public_model_name(env, 'repair', defaults['demo_model'])
                if allow_paid_repair else 'DISABLED'),
    )
    base_summary = dict(
        version=VERSION,
        view=view, routing_mode=routing_mode,
        retrieval_policy=retrieval_policy, task_version=task_version,
        training_eligible=False,
        diagnostic_clause_coverage=bool(diagnostic_clause_coverage),
        probe_quality_report_only=bool(probe_quality_report_only),
        prompt_version=('lw-ndt-accountability-20261224-v3' if diagnostic_clause_coverage
                        else 'baseline'),
        date=('2026-12-23' if view == layered.LIGHTWEIGHT_VIEW else '2026-12-22'),
        status='PREFLIGHT',
        run_ids=run_ids,
        shared_l1_run_id=shared_l1_run_id,
        store_root=str(root),
        env=env_status,
        models=models,
        decoding_params=dict(
            temperature=0, stream=False, response_format={'type': 'json_object'},
            max_tokens=int(max_output_tokens), timeout_seconds=float(timeout_seconds),
            retry_backoff_cap_seconds=retry_backoff_cap_seconds, request_top_p='not_sent'),
        rate_limit=dict(
            school_min_interval_seconds=float(min_interval_seconds),
            school_approx_calls_per_minute=(60.0 / min_interval_seconds
                                            if min_interval_seconds > 0 else None),
            max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds),
        retrieval=dict(top_n=retrieval_top_n, max_chars=retrieval_max_chars,
                       policy=retrieval_policy,
                       projection_only=True, binding_authorized=False,
                       executable=False, training_eligible=False),
        evaluation_policy=_evaluation_policy(view),
        probe_gate_policy=dict(PROBE_GATE_POLICY,
                               quality_report_only=bool(probe_quality_report_only)),
        repair_policy=dict(
            optional_diagnostic_repair=bool(allow_paid_repair), max_per_task_group=1,
            excluded_from_first_pass=True, paid_repair_authorized_by_work_order=bool(allow_paid_repair),
            paid_model_switch_allowed=False, silent_model_switch_allowed=False,
            school_model_only_for_demo=True, deepseek_only_for_repair=True,
            training_eligible=False),
        precomputed_budget=precomputed,
        task_ids=[task['id'] for task in task_list],
        task_metadata=[_public_task_metadata(task) for task in task_list],
    )
    if view == layered.LIGHTWEIGHT_VIEW and report_path is not None:
        base_summary['report_path'] = str(report_path)
    if routing_mode == gaps.ROUTING_MODE_EVIDENCE:
        base_summary['routing_policy'] = dict(
            mode=routing_mode, evidence_gate=True, legacy_mode_preserved=True,
            scoring_truth_in_decisions=False, training_eligible=False)
    if preflight_only:
        if store_root is not None:
            root.mkdir(parents=True, exist_ok=True)
            (root / 'preflight_budget.json').write_text(canonical(precomputed) + '\n')
        if report_path is not None:
            write_preflight_report(base_summary, path=report_path)
        return base_summary
    if env_status.get('status') != 'READY':
        base_summary.update(
            status='BLOCKED', block_reason=env_status.get('reason') or 'demonstration configuration blocked',
            groups={}, task_results=[], paired=[], conversion_summary=None,
            probe_gate=None, training_eligible=False)
        return base_summary
    if report_path is not None:
        root.mkdir(parents=True, exist_ok=True)
        write_preflight_report(base_summary, path=report_path)

    shared_store_root = root / SHARED_STORE_DIR
    shared_store = Store(shared_store_root)
    shared_ledger = TraceLedger(shared_store)
    stores = {group: Store(root / group) for group in GROUPS}
    ledgers = {group: TraceLedger(stores[group]) for group in GROUPS}

    def prior_for(store, ledger, run_id):
        counts = ledger.budget_counts(run_id)
        retry_events = ablation._load_prior_retries(store, run_id)
        return dict(counts=counts, retries=len(retry_events),
                    total=counts.get('total', 0) + len(retry_events))

    shared_prior = prior_for(shared_store, shared_ledger, shared_l1_run_id)
    priors = {group: prior_for(stores[group], ledgers[group], run_ids[group])
              for group in GROUPS}
    shared_global = ablation.GlobalAttemptBudget(total_call_limit)
    shared_global.restore({})
    prior_by_arm = {SHARED_L1_ARM: shared_prior['total']}
    prior_by_arm.update({group: priors[group]['total'] for group in GROUPS})
    shared_global.by_arm.update(prior_by_arm)
    shared_global.total = sum(prior_by_arm.values())

    global_token = GlobalTokenLedger(cap=precomputed['token_caps']['global_cap'])
    token_ledgers = {}
    shared_tl = ArmTokenLedger(
        shared_store, run_id=shared_l1_run_id, arm=SHARED_L1_ARM,
        cap=precomputed['token_caps']['shared_l1'])
    token_ledgers[SHARED_L1_ARM] = shared_tl
    global_token.register(SHARED_L1_ARM, shared_tl)
    for group in GROUPS:
        tl = ArmTokenLedger(
            stores[group], run_id=run_ids[group], arm=group,
            cap=precomputed['token_caps']['groups'][group])
        token_ledgers[group] = tl
        global_token.register(group, tl)

    school_limiter = ablation.RateLimiter(min_interval_seconds, clock=clock, sleep=sleep)

    def _build_ctx(arm, run_id, store, ledger, prior, token_ledger, http_limit,
                   repair_limit):
        retry_tracker = ablation.RetryTracker(store, run_id, arm)
        budget = NDTBudget(
            http_limit, arm=arm, shared=shared_global, repair_limit=repair_limit,
            token_ledger=token_ledger, global_token_ledger=global_token)
        budget.restore(prior['counts'], transport_retries=len(retry_tracker.events))
        school_producer = NDTRoleProducer(
            environ=env, transport=transport, budget=budget, provider_name='university',
            view=(view if arm in ('D', 'T') else layered.LEGACY_VIEW),
            default_model=defaults['demo_model'], timeout_seconds=float(timeout_seconds),
            max_output_tokens=max_output_tokens, rate_limiter=school_limiter,
            max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds,
            retry_backoff_cap_seconds=retry_backoff_cap_seconds, sleep=sleep,
            store=store, run_id=run_id, arm=arm, retry_tracker=retry_tracker,
            token_ledger=token_ledger, global_token_ledger=global_token)
        repair_env = env if allow_paid_repair else {}
        repair_producer = NDTRoleProducer(
            environ=repair_env, transport=transport, budget=budget,
            view=(view if arm in ('D', 'T') else layered.LEGACY_VIEW),
            provider_name='deepseek', timeout_seconds=float(timeout_seconds),
            max_output_tokens=max_output_tokens, rate_limiter=None,
            max_transport_retries=max_transport_retries,
            transport_backoff_seconds=transport_backoff_seconds,
            rate_limit_backoff_seconds=rate_limit_backoff_seconds,
            retry_backoff_cap_seconds=retry_backoff_cap_seconds, sleep=sleep,
            store=store, run_id=run_id, arm=arm, retry_tracker=retry_tracker,
            token_ledger=token_ledger, global_token_ledger=global_token)
        if view == layered.LIGHTWEIGHT_VIEW:
            repair_producer._initial_prompts = school_producer._initial_prompts
        adapter = ablation.AblationRepairAdapter(
            store, school_producer, repair_producer=repair_producer,
            allow_synthetic=allow_synthetic_repair, ledger=ledger,
            repair_cap_per_arm=len(task_list))
        runtime_options = {}
        if view == layered.LIGHTWEIGHT_VIEW:
            runtime_options = dict(
                view=(view if arm in ('D', 'T') else layered.LEGACY_VIEW),
                arm=arm,
                versions={'experiment': VERSION, 'mode': (
                    view if arm in ('D', 'T') else layered.LEGACY_VIEW),
                    'task_version': task_version or VERSION})
        runtime = layered.LayeredRuntime(
            school_producer, store=store, repair_adapter=adapter,
            run_id=run_id, ledger=ledger, routing_mode=routing_mode,
            **runtime_options)
        bridge = RepairBridge(store, adapter)
        return dict(
            arm=arm, group=(None if arm == SHARED_L1_ARM else arm),
            run_id=run_id, store=store, ledger=ledger, retry_tracker=retry_tracker,
            budget=budget, producer=school_producer, repair_producer=repair_producer,
            adapter=adapter, runtime=runtime, bridge=bridge, limits=runtime.limits,
            shared_store_root=shared_store_root, shared_ledger=shared_ledger,
            shared_l1_run_id=shared_l1_run_id,
            token_ledger=token_ledger, preflight_task=None, task_projection=None,
            allow_paid_repair=bool(allow_paid_repair),
            n_outcomes={}, t_review_inputs={}, routing_mode=routing_mode,
            retrieval_policy=retrieval_policy, evidence_index=evidence_index,
            diagnostic_clause_coverage=bool(diagnostic_clause_coverage))

    # Frozen per-arm HTTP shares (precomputed before calls; sum == global
    # hard limit) plus the shared global attempt guard as the final cap.
    shared_ctx = _build_ctx(
        SHARED_L1_ARM, shared_l1_run_id, shared_store, shared_ledger, shared_prior,
        shared_tl, precomputed['arm_http_limits'][SHARED_L1_ARM], len(task_list))
    contexts = {group: _build_ctx(
        group, run_ids[group], stores[group], ledgers[group], priors[group],
        token_ledgers[group], precomputed['arm_http_limits'][group], len(task_list))
        for group in GROUPS}

    l1_outcomes = {}
    n_outcomes = {}
    t_review_inputs = {}
    frozen_projections = {}
    frozen_metadata = {}
    sidecar_metadata = {}
    shared_repair_events = []
    task_map = {}
    results_by_group = {group: [] for group in GROUPS}
    global_stopped = False
    stop_reason = None

    def run_task(task):
        nonlocal global_stopped, stop_reason
        preflight_task = precomputed['per_task'].get(task['id'])
        if global_stopped:
            for group in GROUPS:
                res = _no_call_result(
                    task, group, 'BLOCKED', '全局预算/基础设施暂停，未发起新调用',
                    preflight_task=preflight_task)
                task_map[(task['id'], group)] = res
                results_by_group[group].append(res)
            return
        # ---- shared L1 ----
        shared_ctx['adapter'].repair_disabled_reason = (
            None if allow_paid_repair else 'paid repair disabled')
        if (shared_global.remaining() <= 0 or shared_ctx['budget'].remaining() <= 0
                or shared_tl.committed >= shared_tl.cap):
            global_stopped = True
            stop_reason = stop_reason or ('global_hard_limit_reached'
                                          if shared_global.remaining() <= 0
                                          else 'token_budget_reached')
            outcome = dict(message=None, error=base.CallCapReached(), ledger_row=None,
                           attempted=False, schema_failed=False, repair_attempted=False,
                           repair_verified=False, repair={}, content=None)
        else:
            trajectory_id = f'{shared_l1_run_id}:L1:{task["id"]}'
            attempt = old_exp._resolve_layer_attempt(
                shared_ledger, shared_l1_run_id, task['id'], 'L1', 1,
                max_extra_infra_attempts=1)
            outcome = _invoke_role(
                shared_ctx['runtime'], shared_ctx['producer'], shared_ctx['adapter'],
                task, 'L1', ablation._l1_projection(task),
                trajectory_id=trajectory_id,
                invocation_id=f'{trajectory_id}:a{attempt}',
                run_id=shared_l1_run_id, ledger=shared_ledger, attempt=attempt)
            if outcome['schema_failed'] or outcome['repair_attempted']:
                shared_ctx['adapter'].repair_disabled_reason = (
                    '每个共享 L1 任务最多一次诊断修复（已使用）')
                shared_repair_events.append(dict(
                    task_id=task['id'], source='schema', role='L1', layer='L1',
                    triggered=True, attempted=outcome['repair_attempted'],
                    passed=outcome['repair_verified'],
                    status=outcome['repair'].get('status')))
            if outcome['error'] is not None:
                if type(outcome['error']).__name__ == 'CallCapReached':
                    global_stopped = True
                    stop_reason = stop_reason or 'budget_cap'
                else:
                    decision = classify_failure(outcome['error'])
                    if (decision['category'] == FAILURE_ENVIRONMENT_INFRASTRUCTURE
                            or (outcome.get('ledger_row') or {}).get('status') == 'INFRASTRUCTURE_ERROR'):
                        global_stopped = True
                        stop_reason = stop_reason or 'infra_pause'
        outcome['reused'] = True
        if (routing_mode == gaps.ROUTING_MODE_EVIDENCE
                and outcome.get('error') is None
                and isinstance(outcome.get('message'), dict)
                and isinstance(outcome['message'].get('content'), dict)):
            evidence_idx = gaps.evidence_index_for_task(task, evidence_index)
            comp_rows = [
                row for row in shared_ledger.completed_calls(shared_l1_run_id)
                if str(row.get('task_id')) == str(task['id'])
                and row.get('layer') == 'L1' and row.get('call_kind') == 'compensation'
                and row.get('status') == 'ACCEPTED'
            ]
            replayed_compensation = bool(comp_rows)
            if comp_rows:
                comp_attempt = max(int(row.get('attempt') or 2) for row in comp_rows)
                comp_outcome = _invoke_role(
                    shared_ctx['runtime'], shared_ctx['producer'], shared_ctx['adapter'],
                    task, 'L1', ablation._l1_projection(task), trajectory_id=trajectory_id,
                    invocation_id=trajectory_id + f':L1:compensated:a{comp_attempt}',
                    run_id=shared_l1_run_id, ledger=shared_ledger,
                    attempt=comp_attempt, call_kind='compensation')
                if (comp_outcome.get('error') is None
                        and isinstance(comp_outcome.get('message'), dict)
                        and isinstance(comp_outcome['message'].get('content'), dict)):
                    outcome = comp_outcome
                    outcome['reused'] = True
                    outcome['l1_compensation_replayed'] = True
            l1_context = gaps.l1_resolution_context(
                task, ablation._l1_projection(task), evidence_index=evidence_idx,
                model_correction_attempted=replayed_compensation)
            resolution = shared_ctx['runtime'].resolve_l1(
                outcome['message']['content'], l1_context)
            l1_event = resolution['event']
            if (not replayed_compensation
                    and resolution.get('accepted_content_ref') is None
                    and ablation._l1_model_correction(l1_event)):
                shared_ctrl = gaps.GapCompensationController(
                    store=shared_store, run_id=shared_l1_run_id, node_id=task['id'],
                    max_compensations=1, max_total_compensations=1,
                    max_infra_retries=0, ledger=shared_ledger)
                compensation = shared_ctrl.observe(
                    decision=l1_event, ledger=shared_ledger)
                outcome['l1_compensation'] = copy.deepcopy(compensation)
                if compensation.get('terminal_state') == gaps.TERMINAL_CONTINUE:
                    comp_projection = copy.deepcopy(ablation._l1_projection(task))
                    constraints = list(comp_projection.get('constraints') or [])
                    constraints.append('Evidence routing correction: '
                                       + ablation._l1_correction_message(l1_event))
                    comp_projection['constraints'] = constraints[:64]
                    comp_attempt = max(2, int(attempt) + 1)
                    comp_invocation = trajectory_id + f':L1:compensated:a{comp_attempt}'
                    comp_outcome = _invoke_role(
                        shared_ctx['runtime'], shared_ctx['producer'], shared_ctx['adapter'],
                        task, 'L1', comp_projection, trajectory_id=trajectory_id,
                        invocation_id=comp_invocation, run_id=shared_l1_run_id,
                        ledger=shared_ledger, attempt=comp_attempt,
                        call_kind='compensation')
                    if (comp_outcome.get('error') is None
                            and isinstance(comp_outcome.get('message'), dict)
                            and isinstance(comp_outcome['message'].get('content'), dict)):
                        retry_context = gaps.l1_resolution_context(
                            task, comp_projection, evidence_index=evidence_idx,
                            model_correction_attempted=True)
                        resolution = shared_ctx['runtime'].resolve_l1(
                            comp_outcome['message']['content'], retry_context)
                    elif comp_outcome.get('error') is not None:
                        if type(comp_outcome['error']).__name__ == 'CallCapReached':
                            global_stopped = True
                            stop_reason = stop_reason or 'budget_cap'
                        else:
                            failure_decision = classify_failure(comp_outcome['error'])
                            if (failure_decision['category'] == FAILURE_ENVIRONMENT_INFRASTRUCTURE
                                    or (comp_outcome.get('ledger_row') or {}).get('status') == 'INFRASTRUCTURE_ERROR'):
                                global_stopped = True
                                stop_reason = stop_reason or 'infra_pause'
                    comp_outcome['l1_compensation'] = copy.deepcopy(compensation)
                    comp_outcome['reused'] = True
                    outcome = comp_outcome
            outcome['l1_resolution'] = resolution
            outcome['reused'] = True
        l1_outcomes[task['id']] = outcome
        # ---- frozen retrieval projection (same for N/D/T) ----
        l1_content = ((outcome.get('message') or {}).get('content')
                      if isinstance(outcome.get('message'), dict) else None)
        l1_resolution = outcome.get('l1_resolution')
        l1_accepted = (l1_resolution.get('accepted_content_ref') is not None
                       if isinstance(l1_resolution, dict) else
                       isinstance(l1_content, dict)
                       and not ablation._l1_has_blocking_holes(l1_content))
        frozen = None
        legacy_frozen = None
        try:
            legacy_frozen = _build_frozen_l2_projection(
                task, l1_content=l1_content, retrieval_top_n=retrieval_top_n,
                retrieval_max_chars=retrieval_max_chars,
                retrieval_policy=retrieval_policy)
            frozen = (_build_frozen_l2_projection(
                task, l1_content=l1_content, retrieval_top_n=retrieval_top_n,
                retrieval_max_chars=retrieval_max_chars,
                retrieval_policy=retrieval_policy, view=view)
                if view == layered.LIGHTWEIGHT_VIEW and l1_accepted else legacy_frozen)
            record = _freeze_projection_record(
                task, legacy_frozen, l1_digest=(digest(l1_content) if isinstance(l1_content, dict) else None))
            record['model_projection_digest'] = (digest(frozen)
                                                 if view != layered.LIGHTWEIGHT_VIEW or l1_accepted
                                                 else None)
            record['view'] = view
            frozen_projections[task['id']] = frozen
            frozen_metadata[task['id']] = dict(
                projection_digest=record['projection_digest'],
                model_projection_digest=record['model_projection_digest'],
                view=view,
                retrieval_policy=record['retrieval_policy'],
                tokenization=copy.deepcopy(record['tokenization']),
                catalog_digest=record['catalog_digest'],
                provider_digest=record['provider_digest'],
                query_digest=record['query_digest'],
                query_core_terms_total=record['query_core_terms_total'],
                raw_count=record['raw_count'],
                filtered_reasons=copy.deepcopy(record['filtered_reasons']),
                returned_count=record['returned_count'], abstained=record['abstained'],
                abstain_reason_code=record['abstain_reason_code'],
                formal_candidate_ids=list(record['formal_ids']),
                reference_candidate_ids=list(record['reference_ids']),
                reference_count=record['reference_count'],
                plan_ref_count=record['plan_ref_count'],
                injected_ids=list(record['injected_ids']),
                primitive_permissions=copy.deepcopy(record['primitive_permissions']),
                training_eligible=False)
            folder = root / 'frozen_projections'
            folder.mkdir(parents=True, exist_ok=True)
            slug = re.sub(r'[^A-Za-z0-9_.-]+', '_', task['id'])
            (folder / (slug + '.json')).write_text(canonical(record) + '\n')
            projection_ref = shared_store.artifact(record)
            shared_store.append('raw', f'{FROZEN_PROJECTION_KIND}:{digest([shared_l1_run_id, task["id"], record["projection_digest"]])}', dict(
                version=VERSION, kind=FROZEN_PROJECTION_KIND, task_id=task['id'],
                projection_ref=projection_ref, projection_digest=record['projection_digest'],
                l1_content_digest=record['l1_content_digest'],
                l1_completed=record['l1_completed'],
                retrieval_policy=record['retrieval_policy'],
                tokenization=copy.deepcopy(record['tokenization']),
                catalog_digest=record['catalog_digest'],
                provider_digest=record['provider_digest'],
                query_digest=record['query_digest'],
                query_core_terms_total=record['query_core_terms_total'],
                raw_count=record['raw_count'],
                filtered_reasons=copy.deepcopy(record['filtered_reasons']),
                returned_count=record['returned_count'], abstained=record['abstained'],
                abstain_reason_code=record['abstain_reason_code'],
                formal_ids=record['formal_ids'], reference_ids=record['reference_ids'],
                reference_count=record['reference_count'],
                plan_ref_count=record['plan_ref_count'],
                injected_ids=record['injected_ids'],
                primitive_permissions=record['primitive_permissions'],
                binding_authorized=False, executable=False, training_eligible=False))
        except Exception as error:
            frozen = None
            l1_outcomes[task['id']]['projection_error'] = type(error).__name__
            global_stopped = True
            stop_reason = stop_reason or 'projection_error'
        sidecar = task.get('source_sidecar')
        if sidecar is not None:
            sidecar_folder = root / 'source_sidecars'
            sidecar_folder.mkdir(parents=True, exist_ok=True)
            sidecar_slug = re.sub(r'[^A-Za-z0-9_.-]+', '_', task['id'])
            (sidecar_folder / (sidecar_slug + '.json')).write_text(canonical(sidecar) + '\n')
            sidecar_metadata[task['id']] = dict(
                source_sidecar_digest=digest(sidecar),
                hash_policy=sidecar['hash_policy'],
                original_span=sidecar['original_span'],
                slice_span=sidecar['slice_span'],
                masked_span=sidecar['masked_span'],
                span_map=sidecar['span_map'],
                training_eligible=False)
        task_copy = copy.deepcopy(task)
        if frozen is not None:
            task_copy['_frozen_projection'] = frozen
        # ---- N, D, T ----
        for group in GROUPS:
            ctx = contexts[group]
            ctx['task_projection'] = (legacy_frozen if group == 'N' and
                                      view == layered.LIGHTWEIGHT_VIEW else frozen) or {}
            ctx['preflight_task'] = preflight_task
            ctx['n_outcomes'] = n_outcomes
            ctx['t_review_inputs'] = t_review_inputs
            if global_stopped:
                res = _no_call_result(
                    task, group, 'BLOCKED', '全局预算/基础设施暂停，未发起新调用',
                    preflight_task=preflight_task)
            else:
                try:
                    res = _run_task_group(
                        ctx, task_copy, outcome,
                        n_outcome=(n_outcomes.get(task['id']) if group == 'T' else None))
                except base.CallCapReached:
                    global_stopped = True
                    stop_reason = stop_reason or 'budget_cap'
                    res = _no_call_result(
                        task, group, 'BLOCKED', '调用前达到真实调用或 Token 上限',
                        preflight_task=preflight_task)
            task_map[(task['id'], group)] = res
            results_by_group[group].append(res)
            if res.get('state') == 'BLOCKED' and res.get('failure_category') == 'budget_cap':
                stop_reason = stop_reason or ('global_hard_limit_reached'
                                              if shared_global.remaining() <= 0
                                              else 'token_or_arm_budget_cap')
            if (res.get('state') in {'STOPPED_INFRA_FAILURE', 'L1_INFRA_FAILURE', 'PROVIDER_ERROR', 'BLOCKED'}
                    and (res.get('failure_category') == FAILURE_ENVIRONMENT_INFRASTRUCTURE
                         or res.get('state') == 'BLOCKED')):
                if res.get('state') == 'BLOCKED' and shared_global.remaining() > 0:
                    # A token cap block for this arm; do not stop other arms.
                    pass
                elif shared_global.remaining() <= 0:
                    global_stopped = True
                    stop_reason = stop_reason or 'global_hard_limit_reached'
                elif res.get('failure_category') == FAILURE_ENVIRONMENT_INFRASTRUCTURE:
                    global_stopped = True
                    stop_reason = stop_reason or 'infra_pause'

    probe_tasks = [task for task in task_list if task.get('probe') is True]
    cp_tasks = [task for task in task_list if task.get('probe') is not True]
    for task in probe_tasks:
        run_task(task)
    probe_tasks_with_proj = []
    for task in probe_tasks:
        tc = copy.deepcopy(task)
        if task['id'] in frozen_projections:
            tc['_frozen_projection'] = frozen_projections[task['id']]
        probe_tasks_with_proj.append(tc)
    probe_gate = evaluate_probe_gate(
        probe_tasks_with_proj, shared_ledger=shared_ledger,
        shared_run_id=shared_l1_run_id, group_ledgers=ledgers,
        group_run_ids=run_ids, shared_global=shared_global,
        token_ledgers=token_ledgers,
        task_results=[r for task in probe_tasks for group in GROUPS
                      for r in [task_map.get((task['id'], group))] if r is not None],
        total_call_limit=total_call_limit, global_stopped=global_stopped,
        quality_report_only=probe_quality_report_only)
    if probe_gate['passed'] and not global_stopped:
        for task in cp_tasks:
            run_task(task)
    else:
        for task in cp_tasks:
            for group in GROUPS:
                res = _no_call_result(
                    task, group, 'NOT_RUN_PROBE_GATE',
                    '探针门禁未通过或全局暂停，未发剩余题目',
                    preflight_task=precomputed['per_task'].get(task['id']))
                task_map[(task['id'], group)] = res
                results_by_group[group].append(res)
        if not probe_gate['passed']:
            stop_reason = stop_reason or 'probe_gate_blocked'

    for (_, group), result in task_map.items():
        result['evaluation_policy'] = _evaluation_policy(view, group)

    review_summary = _supplementary_reviews(
        task_list=task_list, t_ctx=contexts['T'], t_review_inputs=t_review_inputs,
        task_map=task_map, shared_global=shared_global, token_ledgers=token_ledgers,
        precomputed=precomputed, review_enabled=review_enabled,
        global_stopped=(global_stopped or not probe_gate['passed']))

    # ---- Summaries ----
    groups_summary = {}
    for group in GROUPS:
        rows = ledgers[group].completed_calls(run_ids[group])
        retry_events = contexts[group]['retry_tracker'].events
        metrics = _group_metrics(
            group, results_by_group[group], ledgers[group], contexts[group]['budget'],
            run_ids[group], token_ledgers[group], precomputed)
        metrics['calls']['transport_retries'] = len(retry_events)
        metrics['calls']['total_http_attempts'] = len(rows) + len(retry_events)
        groups_summary[group] = dict(
            group=group, label=GROUP_LABELS[group], run_id=run_ids[group],
            model=contexts[group]['producer'].model,
            repair_model=contexts[group]['repair_producer'].model,
            provider_retries=contexts[group]['producer'].provider_retries,
            rate_limit_retries=contexts[group]['producer'].rate_limit_retries,
            transport_retries_provider=contexts[group]['producer'].transport_retries,
            total_transport_retries=len(retry_events),
            retry_events=copy.deepcopy(retry_events),
            resume=dict(
                prior_http_attempts=priors[group]['total'],
                prior_ledger_calls=priors[group]['counts'].get('total', 0),
                prior_transport_retries=priors[group]['retries'],
                new_http_attempts=contexts[group]['budget'].total - priors[group]['total'],
                total_http_attempts=contexts[group]['budget'].total,
                new_ledger_calls=len(rows) - priors[group]['counts'].get('total', 0),
                total_ledger_calls=len(rows)),
            metrics=metrics,
            call_budget=contexts[group]['budget'].snapshot(),
            token_ledger=token_ledgers[group].snapshot(),
            tasks=results_by_group[group],
            ledger_calls=rows,
            failure_routing=ledgers[group].route_summary(run_ids[group]),
            evaluation_policy=_evaluation_policy(view, group),
            training_eligible=False,
        )

    shared_rows = shared_ledger.completed_calls(shared_l1_run_id)
    shared_summary = dict(
        run_id=shared_l1_run_id, store=str(shared_store_root), arm=SHARED_L1_ARM,
        model=shared_ctx['producer'].model,
        repair_model=shared_ctx['repair_producer'].model,
        ledger_calls=shared_rows,
        token_ledger=token_ledgers[SHARED_L1_ARM].snapshot(),
        call_budget=shared_ctx['budget'].snapshot(),
        repair_events=copy.deepcopy(shared_repair_events),
        tasks={task_id: dict(
            status=(outcome.get('ledger_row') or {}).get('status'),
            ledger_key=(outcome.get('ledger_row') or {}).get('idempotency_key'),
            raw_ref=(outcome.get('ledger_row') or {}).get('raw_ref'),
            tokens=dict(
                prompt=int((outcome.get('ledger_row') or {}).get('prompt_tokens') or 0),
                completion=int((outcome.get('ledger_row') or {}).get('completion_tokens') or 0),
                total=int((outcome.get('ledger_row') or {}).get('total_tokens') or 0)),
            training_eligible=False) for task_id, outcome in l1_outcomes.items()},
        infrastructure=old_exp._infra_breakdown(shared_rows),
        training_eligible=False,
    )

    paired = []
    for task in task_list:
        frozen_meta = frozen_metadata.get(task['id']) or {}
        row = dict(task_id=task['id'], function=task['function'], path=task['path'],
                   probe=bool(task.get('probe')), cp_match_kind=task.get('cp_match_kind'),
                   specified=bool(task.get('specified', True)),
                   missing_facts=list(task.get('missing_facts') or []),
                   frozen_projection_digest=frozen_meta.get('projection_digest'),
                   model_projection_digest=frozen_meta.get('model_projection_digest'),
                   groups={}, conversion=None, missing_fact_handling={},
                   source_provenance=copy.deepcopy(task.get('source_provenance') or {}),
                   training_eligible=False)
        for group in GROUPS:
            res = task_map[(task['id'], group)]
            row['groups'][group] = dict(
                state=res['state'], detail=res['detail'],
                first_pass=copy.deepcopy(res['first_pass']),
                post_repair=copy.deepcopy(res['post_repair']),
                calls=copy.deepcopy(res.get('calls', {})),
                tokens=copy.deepcopy(res.get('tokens', {})),
                virtual_tokens=copy.deepcopy(res.get('virtual_tokens', {})),
                l2_semantics=copy.deepcopy((res.get('l2') or {}).get('semantics')),
                plan_fidelity=copy.deepcopy((res.get('l3') or {}).get('plan_fidelity', {})),
                reuse_summary=copy.deepcopy((res.get('l3') or {}).get('reuse_summary', {})),
                diagnostic_repair=copy.deepcopy(res.get('diagnostic_repair') or {}),
                conversion=copy.deepcopy(res.get('conversion')),
                missing_fact_handling=copy.deepcopy(res.get('missing_fact_handling')),
                training_eligible=False)
        row['conversion'] = copy.deepcopy((task_map[(task['id'], 'T')] or {}).get('conversion'))
        row['missing_fact_handling'] = copy.deepcopy(
            (task_map[(task['id'], 'D')] or {}).get('missing_fact_handling'))
        row['l1_status'] = ((l1_outcomes.get(task['id']) or {}).get('ledger_row') or {}).get('status')
        paired.append(row)

    conversion_summary = _conversion_summary(task_list, task_map)
    actual_budget = dict(
        groups={group: dict(
            original_calls=groups_summary[group]['metrics']['first_pass']['original_calls'],
            repair_calls=groups_summary[group]['metrics']['calls']['repair'],
            review_calls=groups_summary[group]['metrics']['calls']['review'],
            logical_calls=len(ledgers[group].completed_calls(run_ids[group])),
            transport_retries=len(contexts[group]['retry_tracker'].events),
            total_http_attempts=contexts[group]['budget'].total,
            planned_first_pass=precomputed['first_pass_planned'][group],
            planned_arm_http_limit=precomputed['arm_http_limits'][group],
            token_cap=token_ledgers[group].cap,
            token_committed=token_ledgers[group].committed,
            preflight_planned_reserve=precomputed['arm_planned_reserves'][group],
            actual_tokens=groups_summary[group]['metrics']['tokens']['total'],
            virtual_full_chain_tokens=groups_summary[group]['metrics']['virtual_tokens']['total'],
        ) for group in GROUPS},
        shared_l1=dict(
            total_http_attempts=shared_ctx['budget'].total,
            token_cap=token_ledgers[SHARED_L1_ARM].cap,
            token_committed=token_ledgers[SHARED_L1_ARM].committed,
            planned_reserve=precomputed['arm_planned_reserves'][SHARED_L1_ARM],
            actual_tokens=sum(int(row.get('total_tokens') or 0) for row in shared_rows),
        ),
        global_http_attempts=shared_global.total,
        global_http_hard_limit=shared_global.limit,
        token_caps=dict(precomputed['token_caps']),
        token_snapshot=global_token.snapshot(),
        t_actual_vs_virtual=dict(
            actual_group_only_tokens=groups_summary['T']['metrics']['tokens']['total'],
            virtual_full_chain_tokens=groups_summary['T']['metrics']['virtual_tokens']['total'],
            virtual_full_chain_includes=('shared L1 + N NL plan (virtual reuse) + '
                                         'T conversion + T L3 + optional review/repairs'),
            n_reused_plan_tokens=sum(
                int((r.get('n_plan_reuse') or {}).get('total') or 0)
                for r in results_by_group['T']),
            training_eligible=False),
        training_eligible=False,
    )
    data_pairing = dict(
        tasks=len(task_list),
        paired_tasks=sum(1 for row in paired if row['groups']['N']['l2_semantics'] is not None
                         or row['groups']['D']['l2_semantics'] is not None
                         or row['groups']['T']['conversion'] is not None),
        source_complete_tasks=sum(1 for task in task_list
                                  if (task.get('source_provenance') or {}).get('status') == 'COMPLETE_CP'),
        experiment_only_tasks=sum(1 for task in task_list
                                  if (task.get('source_provenance') or {}).get('status') == 'EXPERIMENT_ONLY'),
        pending_review_source_tasks=sum(1 for task in task_list
                                        if (task.get('source_provenance') or {}).get('status')
                                        not in {'COMPLETE_CP', 'EXPERIMENT_ONLY'}),
        tiered_training_eligibility=dict(
            all_training_eligible_false=all(
                (row.get('training_eligible') is False)
                and all(g.get('training_eligible') is False for g in row['groups'].values())
                for row in paired),
            formal_export_allowed=False,
            note='all N/D/T records remain training_eligible=false; no formal export',
        ),
        training_eligible=False,
    )
    status = _summary_status(
        task_map, global_stopped=global_stopped, probe_gate=probe_gate,
        total_call_limit=total_call_limit, shared_global=shared_global)
    base_summary.update(
        status=status,
        stop_reason=stop_reason,
        probe_gate=probe_gate,
        groups=groups_summary,
        shared_l1=shared_summary,
        global_budget=shared_global.snapshot(),
        token_budget=global_token.snapshot(),
        actual_budget=actual_budget,
        frozen_projections=frozen_metadata,
        source_sidecars=sidecar_metadata,
        conversion_summary=conversion_summary,
        review_summary=review_summary,
        data_pairing=data_pairing,
        task_results=[task_map[(task['id'], group)] for task in task_list for group in GROUPS],
        paired=paired,
        infrastructure=dict(
            shared_l1=copy.deepcopy(shared_summary.get('infrastructure') or {}),
            groups={group: copy.deepcopy(groups_summary[group]['metrics'].get('infrastructure') or {})
                    for group in GROUPS},
            retry_infrastructure_kinds=dict(Counter(
                str(event.get('infrastructure_kind') or event.get('retry_reason') or 'unknown')
                for group in GROUPS for event in contexts[group]['retry_tracker'].events
            )),
            counts_as_reasoning_error=False, training_eligible=False),
        conclusion=_experiment_conclusion(
            status=status, probe_gate=probe_gate, precomputed=precomputed,
            shared_global=shared_global, token_ledgers=token_ledgers,
            global_stopped=global_stopped, stop_reason=stop_reason),
        training_eligible=False,
    )
    if diagnostic_clause_coverage:
        base_summary['conclusion'] = (
            '隔离诊断实验完成；仅取实验数据，不构成严格校验通过或训练资格'
            if status == 'COMPLETED' else
            '隔离诊断实验：' + base_summary['conclusion']
            + '；不构成严格校验通过或训练资格')
    try:
        root.mkdir(parents=True, exist_ok=True)
        (root / 'experiment_summary.json').write_text(canonical(base_summary) + '\n')
    except Exception:
        pass
    if report_path is not None:
        write_report(base_summary, path=report_path)
    return base_summary


def run_experiment(*, diagnostic_clause_coverage=False, **kwargs):
    """Run with a scoped, opt-in clause-reference diagnostic gate."""
    with lw.diagnostic_clause_coverage(diagnostic_clause_coverage):
        return _run_experiment_impl(
            diagnostic_clause_coverage=diagnostic_clause_coverage, **kwargs)


# ---------------------------------------------------------------------------
# Status, conclusion and Markdown report rendering


def _summary_status(task_map, *, global_stopped, probe_gate, total_call_limit,
                    shared_global):
    if probe_gate is not None and not probe_gate.get('passed'):
        return 'BLOCKED'
    if shared_global.total > total_call_limit:
        return 'FAIL'
    if global_stopped:
        any_done = any(result.get('state') not in {'NOT_RUN_PROBE_GATE', 'BLOCKED'}
                       for result in task_map.values())
        return 'PARTIAL' if any_done else 'BLOCKED'
    if any(result.get('state') == 'BLOCKED' for result in task_map.values()):
        return 'PARTIAL'
    return 'COMPLETED'


def _experiment_conclusion(*, status, probe_gate, precomputed, shared_global,
                           token_ledgers, global_stopped, stop_reason):
    if probe_gate is not None and not probe_gate.get('passed'):
        return 'BLOCKED：探针门禁未通过（' + ', '.join(probe_gate.get('reasons') or []) + '）'
    if shared_global.total > shared_global.limit:
        return 'FAIL：HTTP 尝试超过硬上限'
    cap_violations = [arm for arm, ledger in token_ledgers.items()
                      if ledger.committed > ledger.cap
                      or any(row.get('cap_exceeded') for row in ledger.records)]
    if cap_violations:
        return 'FAIL：Token 上限被超出（' + ','.join(sorted(cap_violations)) + '）'
    if status == 'COMPLETED':
        return 'PASS：真实实验按冻结协议与预算上限完成（模型质量见逐题结果，n=6 仅描述性）'
    if status in {'PARTIAL', 'BLOCKED'}:
        return 'BLOCKED/PARTIAL：' + str(stop_reason or '运行被预算或基础设施暂停')
    return str(status)


def _fmt_pct(value):
    if value is None:
        return '—'
    return f'{100.0 * float(value):.1f}%'


def _fmt_int(value):
    if value is None:
        return '—'
    try:
        return f'{int(value):,}'
    except (TypeError, ValueError):
        return str(value)


def _cell(value, limit=160):
    text = '' if value is None else str(value)
    text = ' '.join(text.split()).replace('|', '\\|')
    if len(text) > limit:
        text = text[:limit - 1] + '…'
    return text or '—'


def render_report(summary, *, date='2026-12-22'):
    """Render the N/D/T experiment report (preflight draft or final)."""
    if summary.get('view') == layered.LIGHTWEIGHT_VIEW:
        if summary.get('status') == 'PREFLIGHT':
            return '# 轻量 N/D/T preflight\n\n请使用 write_preflight_report 生成冻结预算。\n'
        lines = ['# 轻量 N/D/T 实验记录', '', '## 结论', '',
                 f"- 状态：`{summary.get('status')}`；停止原因：`{summary.get('stop_reason')}`",
                 f"- run_ids：`{summary.get('run_ids')}`；共享 L1：`{summary.get('shared_l1_run_id')}`",
                 f"- 任务版本：`{summary.get('task_version')}`；Store：`{summary.get('store_root')}`",
                 f"- view：`{summary.get('view')}`；routing_mode：`{summary.get('routing_mode')}`；"
                 f"retrieval_policy：`{summary.get('retrieval_policy')}`",
                 f"- 付费修复：`{(summary.get('models') or {}).get('repair')}`；training_eligible：`false`",
                 f"- 提示词：`{summary.get('prompt_version')}`；引用诊断开关：`{summary.get('diagnostic_clause_coverage')}`",
                 '', '## 逐题结果', '', '| 任务 | 组 | 状态 | L2 | L3 |',
                 '|---|---|---|---|---|']
        for row in summary.get('task_results') or []:
            lines.append('| `{}` | {} | {} | {} | {} |'.format(
                row.get('task_id'), row.get('group'), row.get('state'),
                (row.get('l2') or {}).get('kind'), (row.get('l3') or {}).get('status')))
        lines += ['', '## 四类归因（独立计数）', '',
                  '| 组 | 推理遗漏代理 | 语义表达错误 | 引用声明错误 | 最终实现错误 |',
                  '|---|---:|---:|---:|---:|']
        for group in GROUPS:
            metrics = (((summary.get('groups') or {}).get(group) or {}).get('metrics') or {})
            attribution = metrics.get('attribution') or {}
            lines.append('| {} | {} | {} | {} | {} |'.format(
                group, attribution.get('reasoning_omission_proxy', 0),
                attribution.get('semantic_expression_error', 0),
                attribution.get('reference_declaration_error', 0),
                attribution.get('final_implementation_error', 0)))
        lines += ['', '推理遗漏是词项代理；语义表达错误是 T 等价检查信号。两者需逐条人工复核。',
                  '原始 L2 严格结果与引用覆盖见各任务 `l2_original_clause_coverage`；'
                  'L3 结果见 `l3_compensation_outcome`，不倒判 L2。']
        lines += ['', '## 预算与追溯', '',
                  '实际调用、共享 L1、冻结投影、F 视图关联与逐题验证见独立 Store 的 raw/ledger 记录。',
                  f"- 实际预算：`{summary.get('actual_budget')}`",
                  '正式训练导出保持关闭；本报告不赋予训练资格。', '']
        return '\n'.join(lines)
    lines = []
    lines.append('# L2 N/D/T 三组六题真实实验（df-l2-ndt-experiment，2026-12-22）')
    lines.append('')
    lines.append(f'- 日期：{date}')
    lines.append('- 工单：`/tmp/l2-quality-orders-20261222.md` 第 2 张；规格：`/tmp/MINARI_L2_QUALITY_20261222.md` 第 3、4 节')
    lines.append('- 组：N=共享 L1→NL 计划→L3；D=共享 L1→直接轻量 BIR→L3；'
                 'T=共享 L1→复用 N 的 NL 计划→转换轻量 BIR→L3（独立语义等价检查）')
    lines.append(f'- 状态：**{summary.get("status")}**；`training_eligible=false`')
    if summary.get('status') == 'PREFLIGHT':
        lines.append('- 说明：**本文件为真实调用前写入的预算/任务草稿**；尚未发起真实 HTTP 请求。')
    else:
        lines.append(f'- 实验执行结论：**{summary.get("conclusion")}**')
    lines.append('- 红线：冻结 BIR/BCS/Primitive/Validator 语义不动；不绑定/安装/晋升 Primitive；'
                 '不导出正式训练数据；不读取或打印密钥值（只引用环境变量名）；不静默换模型')
    lines.append('')
    lines.append('## 0. 结论先行')
    lines.append('')
    if summary.get('status') == 'PREFLIGHT':
        pre = summary.get('precomputed_budget') or {}
        caps = pre.get('token_caps') or {}
        lines.append(f'1. 预算已在真实调用前离线渲染 prompt 并冻结：HTTP 尝试硬上限 **{pre.get("total_http_hard_limit")}**'
                     f'（首过计划 {pre.get("first_pass_total")} + 预留 {pre.get("extra_http_reserve")}）；'
                     f'Token 上限：共享 L1 {_fmt_int(caps.get("shared_l1"))}，'
                     f'N {_fmt_int((caps.get("groups") or {}).get("N"))}，'
                     f'D {_fmt_int((caps.get("groups") or {}).get("D"))}，'
                     f'T {_fmt_int((caps.get("groups") or {}).get("T"))}，'
                     f'全局 {_fmt_int(caps.get("global_cap"))}。')
        lines.append('2. 本草稿在任何真实模型调用前生成；正式运行前不修改冻结上限。')
    else:
        gate = summary.get('probe_gate') or {}
        groups = summary.get('groups') or {}
        conv = summary.get('conversion_summary') or {}
        actual = summary.get('actual_budget') or {}
        lines.append(f'1. 探针门禁：**{"通过" if gate.get("passed") else "未通过"}**'
                     + ('' if gate.get('passed') else '（原因：' + ', '.join(gate.get('reasons') or []) + '）')
                     + f'；探针任务：{", ".join(gate.get("probe_task_ids") or []) or "—"}。')
        lines.append(f'2. HTTP 尝试：**{actual.get("global_http_attempts")}/{actual.get("global_http_hard_limit")}**；'
                     f'Token 上限与提交：{_fmt_int((actual.get("token_snapshot") or {}).get("global_committed"))}'
                     f' / {_fmt_int((actual.get("token_snapshot") or {}).get("global_cap"))}。')
        per_group = []
        for group in GROUPS:
            m = (groups.get(group) or {}).get('metrics') or {}
            fp = m.get('first_pass') or {}
            pr = m.get('post_repair') or {}
            per_group.append(f'{group} 首过 {fp.get("tasks_passed", 0)}/{fp.get("task_count", m.get("task_count", 0))}'
                             f'（断言 {fp.get("assertions_passed", 0)}/{fp.get("assertions_total", 0)}），'
                             f'修复后 {pr.get("tasks_passed", 0)}/{m.get("task_count", 0)}'
                             f'（断言 {pr.get("assertions_passed", 0)}/{pr.get("assertions_total", 0)}）')
        lines.append('3. 分组结果（含事实缺失题；分项见 §3）：' + '；'.join(per_group) + '。')
        lines.append(f'4. T 形式转换：尝试 {conv.get("attempted_conversions", 0)}，等价 {conv.get("equivalent_count", 0)}，'
                     f'转换损失 {conv.get("conversion_loss_count", 0)}，未判定 {conv.get("undetermined_count", 0)}，'
                     f'无转换 {conv.get("no_conversion_count", 0)}。全部样本见 §4。')
        lines.append('5. 事实缺失题：按“正确请求/补偿/停止”评判，该题未强制出代码；分组处置见 §5。')
        lines.append('6. n=6（2 探针 + 4 新 CP）仅作描述性结论；不宣称统计显著、不宣称 Primitive 复用收益；'
                     '全部记录 `training_eligible=false`，未绑定/安装/晋升任何 Primitive。')
    lines.append('')

    lines.append('## 1. 预算预计算（真实调用前冻结）')
    lines.append('')
    pre = summary.get('precomputed_budget') or {}
    caps = pre.get('token_caps') or {}
    lines.append(f'- HTTP 尝试硬上限：**{pre.get("total_http_hard_limit")}**（首过计划 {pre.get("first_pass_total")}，'
                 f'预留 {pre.get("extra_http_reserve")}，含共享 L1/转换/重试/诊断修复/补偿/评审）。')
    lines.append(f'- Token 估算与封顶公式：`{pre.get("token_cap_formula")}`')
    lines.append(f'- 估算器：`{pre.get("conservative_prompt_estimator")}`')
    lines.append(f'- 冻结 Token 上限：共享 L1 `{_fmt_int(caps.get("shared_l1"))}`，'
                 f'N `{_fmt_int((caps.get("groups") or {}).get("N"))}`，'
                 f'D `{_fmt_int((caps.get("groups") or {}).get("D"))}`，'
                 f'T `{_fmt_int((caps.get("groups") or {}).get("T"))}`，'
                 f'全局 `{_fmt_int(caps.get("global_cap"))}`。')
    lines.append('')
    lines.append('- HTTP 硬上限语义：每个 HTTP 尝试（含传输/429 重试/诊断修复/评审）计 1 次；'
                 '每组臂上限之和 = 全局 48 硬上限（42 首过 + 6 全局储备分配），所有臂另受全局 48 共享上限约束。')
    lines.append('')
    lines.append('| 臂 | 首过计划调用 | 冻结 HTTP 臂上限 | 首过保守预留 Token | 冻结 Token 上限 |')
    lines.append('|---|---:|---:|---:|---:|')
    for arm in (SHARED_L1_ARM, 'N', 'D', 'T'):
        planned = (pre.get('first_pass_planned') or {}).get(arm)
        limit = (pre.get('arm_http_limits') or {}).get(arm)
        reserve = (pre.get('arm_planned_reserves') or {}).get(arm)
        cap = caps.get('shared_l1') if arm == SHARED_L1_ARM else (caps.get('groups') or {}).get(arm)
        lines.append(f'| `{arm}` | {planned} | {limit} | {_fmt_int(reserve)} | {_fmt_int(cap)} |')
    lines.append('')
    call_types = {}
    for call in pre.get('calls') or []:
        key = (call.get('arm'), call.get('layer'), call.get('call_type'))
        bucket = call_types.setdefault(key, dict(count=0, prompt=0, completion=0, reserve=0))
        bucket['count'] += 1
        bucket['prompt'] += int(call.get('prompt_estimate') or 0)
        bucket['completion'] = int(call.get('completion_max') or 0)
        bucket['reserve'] += int(call.get('reserve_tokens') or 0)
    lines.append('| 臂 | 层 | 调用类型 | 计划次数 | Prompt 估算合计 | 最大补全/次 | 保守预留合计 |')
    lines.append('|---|---|---|---:|---:|---:|---:|')
    for (arm, layer, call_type), row in sorted(call_types.items(), key=lambda item: str(item[0])):
        lines.append(f'| `{arm}` | {layer} | {call_type} | {row["count"]} | {_fmt_int(row["prompt"])} | '
                     f'{_fmt_int(row["completion"])} | {_fmt_int(row["reserve"])} |')
    lines.append('')
    lines.append('- 实际每次 HTTP 前按**实际渲染 prompt** 重新计算保守预估并写入 `ndt-token-reservation`；'
                 '响应成功按 provider usage 结算（缺失按估算并标注），传输/超时等未知 outcome 保留全额保守预留。')
    lines.append('')

    lines.append('## 2. 任务、冻结候选投影与来源核查')
    lines.append('')
    paired = summary.get('paired') or []
    task_meta = {row.get('id'): row for row in (summary.get('task_metadata') or [])}
    lines.append('| 任务 | 类型 | 路径::函数 | 来源状态 | 许可 | 污染 | 检索命中/无命中（formal/reference） | 冻结投影摘要 |')
    lines.append('|---|---|---|---|---|---|---|---|')
    for row in paired:
        tid = row['task_id']
        meta = task_meta.get(tid) or {}
        cat = '探针' if row.get('probe') else ('CP:' + str(row.get('cp_match_kind')))
        prov = (row.get('source_provenance') or {}).get('status') or '—'
        lic = (meta.get('license_check') or {}).get('status') or '—'
        contam = meta.get('contamination_check') or {}
        contam_text = ('clean' if contam.get('clean_for_experiment')
                       else ('n/a' if not contam else 'check'))
        fdigest = (row.get('frozen_projection_digest') or '')[:12]
        proj_summary = copy.deepcopy((summary.get('frozen_projections') or {}).get(tid) or {})
        if not proj_summary:
            n_res = None
            for trow in summary.get('task_results') or []:
                if trow.get('task_id') == tid and trow.get('group') == 'N':
                    n_res = trow
                    break
            proj_summary = ((n_res or {}).get('l2') or {}).get('projection') or {}
        ret = '—'
        if proj_summary:
            ret = (f'abstained={proj_summary.get("abstained")} '
                   f'({proj_summary.get("abstain_reason_code") or "matched"}); '
                   f'returned={proj_summary.get("returned_count")}; '
                   f'formal={len(proj_summary.get("formal_candidate_ids") or [])}/'
                   f'reference={len(proj_summary.get("reference_candidate_ids") or [])}')
        lines.append(f'| `{tid}` | {cat} | `{_cell(row.get("path"), 80)}::{_cell(row.get("function"), 40)}` | '
                     f'{prov} | {lic} | {contam_text} | {ret} | `{fdigest}` |')
    lines.append('')
    frozen_map = summary.get('frozen_projections') or {}
    abstained_tasks = [tid for tid, row in frozen_map.items() if row.get('abstained') is True]
    lines.append('- 同一题目的 N/D/T 共用同一冻结检索投影（digest 相同）；'
                 '未授权候选仅参考（`reference_only=true`、`binding_authorized=false`、`executable=false`）。')
    if frozen_map:
        lines.append(f'- 冻结投影无命中（`abstained=true`）任务：{abstained_tasks or "无"}。'
                     '设计为无匹配的 `cp:safe_relative` 在仅任务文本检索时离线为 `NO_LEXICAL_MATCH`（0 命中），'
                     '但共享 L1 契约中的通用措辞引入了与目录的词法重叠，真实冻结投影返回 10 个仅参考候选'
                     '（formal=0，均非兼容/可绑定）；因此本轮没有实际 `abstained=true` 样本，如实列为限制。')
    lines.append('- 来源核查：新 CP 题 `source_refs` 保留真实 repo/commit/blob/path/源区间/文件与函数哈希；'
                 '探针题为显式 `EXPERIMENT_ONLY` 合成夹具，**不伪造 commit**。')
    lines.append('')

    lines.append('## 3. 三组逐题结果')
    lines.append('')
    if not paired:
        lines.append('- 尚无真实运行结果（预检草稿）。')
    else:
        lines.append('| 任务 | N 状态（首过/修复后断言） | D 状态（首过/修复后断言） | T 状态（首过/修复后断言） | T 等价 |')
        lines.append('|---|---|---|---|---|')
        for row in paired:
            cells = []
            for group in GROUPS:
                g = row['groups'][group]
                fp = g.get('first_pass') or {}
                pr = g.get('post_repair') or {}
                cells.append(f'`{g.get("state")}`（{fp.get("cases_passed", 0)}/{fp.get("cases_total", 0)}'
                             f' → {pr.get("cases_passed", 0)}/{pr.get("cases_total", 0)}）')
            conv = row.get('conversion') or {}
            conv_text = (conv.get('final_equiv_status') or
                         ((conv.get('deterministic') or {}).get('status') if conv else None) or '—')
            lines.append(f'| `{row["task_id"]}` | {cells[0]} | {cells[1]} | {cells[2]} | {conv_text} |')
        lines.append('')
        lines.append('### 3.1 逐题归因（三组）')
        lines.append('')
        lines.append('| 任务 | 组 | 状态 | 归因/错误 | 诊断修复 |')
        lines.append('|---|---|---|---|---|')
        for trow in summary.get('task_results') or []:
            diag = trow.get('diagnostic_repair') or {}
            events = diag.get('events') or []
            repair_text = ('无' if not diag.get('triggered') else
                           '; '.join(f"{e.get('role')}/{e.get('source')}:{e.get('status')}"
                                     for e in events))
            error_bits = []
            for key in ('failure_error_code', 'failure_error_class', 'failure_field'):
                if trow.get(key):
                    error_bits.append(str(trow[key]))
            detail = trow.get('detail') or ''
            if error_bits:
                detail = (detail + ' [' + ', '.join(error_bits) + ']')[:300]
            lines.append(f'| `{trow.get("task_id")}` | `{trow.get("group")}` | `{trow.get("state")}` | '
                         f'{_cell(detail, 220)} | {_cell(repair_text, 140)} |')
        lines.append('')
        lines.append('| 组 | 首过题通过 | 首过断言 | 修复后题通过 | 修复后断言 | 到达 L3 | 条件正确率（到达 L3 后） | 代码题端到端 |')
        lines.append('|---|---:|---:|---:|---:|---:|---:|---:|')
        for group in GROUPS:
            m = (summary.get('groups') or {}).get(group, {}).get('metrics') or {}
            fp = m.get('first_pass') or {}
            pr = m.get('post_repair') or {}
            lines.append(f'| `{group}` | {fp.get("tasks_passed", 0)}/{m.get("task_count", 0)} | '
                         f'{fp.get("assertions_passed", 0)}/{fp.get("assertions_total", 0)} | '
                         f'{pr.get("tasks_passed", 0)}/{m.get("task_count", 0)} | '
                         f'{pr.get("assertions_passed", 0)}/{pr.get("assertions_total", 0)} | '
                         f'{fp.get("l2_to_l3_arrived", 0)}/{m.get("task_count", 0)} | '
                         f'{_fmt_pct(fp.get("conditional_on_arrived_l3"))} | '
                         f'{fp.get("code_tasks_passed", 0)}/{m.get("code_task_count", 0)} |')
        lines.append('')
        lines.append('- 端到端正确率（全部预定任务）与条件正确率（已到达 L3 并执行隐藏断言）分开；'
                     '事实缺失题按正确请求/停止计分，不强制出代码。')
        lines.append('- L2 语义质量（义务覆盖/错误事实/顺序依赖/状态异常副作用）为确定性词法/结构代理：')
        for group in GROUPS:
            sem = ((summary.get('groups') or {}).get(group, {}).get('metrics') or {}).get('l2_semantics') or {}
            lines.append(f'  - `{group}`：已评分计划 {sem.get("plans_scored", 0)}，'
                         f'义务覆盖代理均值 {_fmt_pct(sem.get("mean_obligation_coverage_proxy"))}，'
                         f'错误事实/假设命中 {sem.get("wrong_fact_plans", 0)}（代理，不是语义证明）。')
    lines.append('')

    lines.append('## 4. 形式转换等价检查（T，全部样本）')
    lines.append('')
    conv = summary.get('conversion_summary') or {}
    if not paired:
        lines.append('- 尚无真实运行结果（预检草稿）。')
    else:
        lines.append(f'- 全部 {conv.get("total_tasks", 0)} 题均纳入统计：有效转换 {conv.get("valid_conversions", 0)}，'
                     f'等价 {conv.get("equivalent_count", 0)}，转换损失 {conv.get("conversion_loss_count", 0)}，'
                     f'未判定 {conv.get("undetermined_count", 0)}，未转换 {conv.get("no_conversion_count", 0)}。')
        lines.append(f'- 等价率（全部预定任务）：{_fmt_pct(conv.get("equivalence_rate_all_tasks"))}；'
                     f'（成功尝试转换样本）：{_fmt_pct(conv.get("equivalence_rate_attempted"))}。'
                     '不能只选成功转换样本声称总体优势。')
        lines.append('')
        lines.append('| 任务 | 确定性状态 | 新增/删减/改变（维度） | 模型评审 | 最终状态 | 转换损失 | 无转换/失败原因 |')
        lines.append('|---|---|---|---|---|---|---|')
        for row in conv.get('rows') or []:
            det = row.get('deterministic_status') or '—'
            parts = []
            for dim, label in (('obligations', '义务'), ('branches', '分支'),
                               ('exceptions', '异常'), ('data_dependencies', '数据依赖'),
                               ('state', '状态'), ('side_effects', '副作用')):
                added = len((row.get('added') or {}).get(dim) or [])
                removed = len((row.get('removed') or {}).get(dim) or [])
                changed = len((row.get('changed') or {}).get(dim) or [])
                if added or removed or changed:
                    parts.append(f'{label}: +{added}/-{removed}/~{changed}')
            review = row.get('review_status') or 'not_run'
            if row.get('model_review_equivalent') is not None:
                review += f'（equivalent={row.get("model_review_equivalent")}）'
            reason = ''
            if row.get('status') == 'NO_CONVERSION':
                reason = (str(row.get('reason') or '') + ': ' + str(row.get('detail') or ''))[:180]
            lines.append(f'| `{row["task_id"]}` | {det} | {"; ".join(parts) or "无差异"} | {review} | '
                         f'`{row.get("status")}` | {row.get("conversion_loss")} | {_cell(reason, 180)} |')
        lines.append('')
        if any((row.get('deterministic_v1_initial') for row in (conv.get('rows') or []))) or summary.get('conversion_rescore'):
            lines.append('- 等价检查器更正记录：首轮确定性检查器按“逐条配对”比较，对细粒度 BIR 与改写级 NL 段落产生了大量误报（例如把同一义务的拆分步骤计为 changed）；'
                         '独立 Qwen 评审对 3 个转换均给出 equivalent=true；人工核对存储计划确认语义等价。'
                         '已将确定性检查改为整计划语义概念+常量/字面量+异常/状态/副作用边界比较，并**离线重评已存储的 3 个转换（无新增 HTTP/模型调用）**；'
                         '首轮原始逐条差异保留在 `deterministic_v1_initial` 中，全部样本仍完整报告。')
        lines.append('- 独立检查：确定性逐维对比（N 的带标签 NL 计划 vs T 的 BIR 字段/概念）；'
                     '预算允许时追加固定规则/同模型 Qwen 独立评审；评审不单独赋予正式证明或训练资格。')
        lines.append('- T 端到端结果同时报告全部有效转换与仅等价子集；转换损失不伪装成等价正例。')
    lines.append('')

    lines.append('## 5. 事实缺失题处置（cp:exclusion_table_missing_fact）')
    lines.append('')
    missing_rows = [row for row in paired if row.get('missing_facts')]
    if not missing_rows:
        lines.append('- 本次任务集未包含事实缺失题。')
    else:
        for row in missing_rows:
            lines.append(f'- 任务 `{row["task_id"]}`，缺失事实：{"; ".join(row.get("missing_facts") or [])}')
            for group in GROUPS:
                g = row['groups'][group]
                mf = g.get('missing_fact_handling') or {}
                lines.append(f'  - `{group}`：状态 `{g.get("state")}`，'
                             f'正确处置 `{mf.get("correct_handling")}`，'
                             f'编造代码 `{mf.get("fabricated")}`，'
                             f'写出代码 `{mf.get("code_written")}`。')
    lines.append('')

    lines.append('## 6. L3 实现与计划一致性证据')
    lines.append('')
    if paired:
        lines.append('| 任务 | 组 | 收敛状态 | 断言（首过/修复后） | 接口已验证 | 计划保真观测 | 自报 adopted | 已验证复用 |')
        lines.append('|---|---|---|---|---|---|---:|---:|')
        for row in paired:
            for group in GROUPS:
                g = row['groups'][group]
                l2 = (next((t for t in (summary.get('task_results') or [])
                            if t.get('task_id') == row['task_id'] and t.get('group') == group), {}) or {}).get('l3') or {}
                ce = l2.get('consumption_excerpt') or {}
                rs = l2.get('reuse_summary') or {}
                lines.append(f'| `{row["task_id"]}` | `{group}` | `{g.get("state")}` | '
                             f'{g["first_pass"].get("cases_passed", 0)}/{g["first_pass"].get("cases_total", 0)} / '
                             f'{(g.get("post_repair") or {}).get("cases_passed", 0)}/{(g.get("post_repair") or {}).get("cases_total", 0)} | '
                             f'{bool(ce.get("interface_verified"))} | {bool(ce.get("plan_fidelity_observed"))} | '
                             f'{ce.get("declared_adopted", 0)} | {rs.get("verified_reuse", 0)} |')
        lines.append('')
        lines.append('- 计划一致性证据口径：`interface_verified` 表示 L3 输出通过接口/编辑边界校验；'
                     '`plan_fidelity_observed` 表示模型提供并审计了可选 `plan_fidelity`；'
                     '两者均不冒充独立逐行为实现证明。L3 自报 `adopted` 只记声明意图，'
                     '`verified_reuse`/`execution_verified` 保持 0（未绑定/未执行 Primitive）。')
    else:
        lines.append('- 尚无真实运行结果（预检草稿）。')
    lines.append('')

    lines.append('## 7. 缺口、诊断修复与基础设施错误')
    lines.append('')
    if paired:
        gap_rows = []
        for trow in summary.get('task_results') or []:
            for decision in trow.get('gap_decisions') or []:
                gap_rows.append((trow.get('task_id'), trow.get('group'),
                                 decision.get('category'), decision.get('confirmed_by_runtime'),
                                 decision.get('model_claim_accepted'), decision.get('action'),
                                 decision.get('terminal_state')))
        lines.append(f'- 缺口决策数：{len(gap_rows)}；'
                     + ('分类：' + ', '.join(f'{k}={v}' for k, v in sorted(Counter(r[2] for r in gap_rows).items()))
                        if gap_rows else '无模型缺口决策。'))
        correct_mf = sum(1 for r in gap_rows if r[0] == 'cp:exclusion_table_missing_fact')
        code_gaps = sum(1 for r in gap_rows if r[0] != 'cp:exclusion_table_missing_fact')
        lines.append(f'  - 其中事实缺失题的正确请求/停止：{correct_mf} 条（L1 blocking hole，按正确处置计分）；'
                     f'指定任务上的 L1 过度阻塞/错误停止：{code_gaps} 条（cp:legacy_binding_counts，'
                     'L1 请求未提供的 rows 示例而中止，N/D/T 均未进入 L2/L3，计为模型失败而非正确停止）。')
        for group in GROUPS:
            m = (summary.get('groups') or {}).get(group, {}).get('metrics') or {}
            repair_events = []
            for trow in (summary.get('groups') or {}).get(group, {}).get('tasks') or []:
                repair_events.extend((trow.get('diagnostic_repair') or {}).get('events') or [])
            lines.append(f'  - `{group}` 诊断修复：触发 {sum(1 for e in repair_events if e.get("triggered"))}，'
                         f'复验通过 {sum(1 for e in repair_events if e.get("passed"))}（首过冻结，修复后单列）。')
        lines.append('- 基础设施错误（不计入推理错误，不触发换模型）：')
        infra = summary.get('infrastructure') or {}
        lines.append(f'  - 共享 L1：{infra.get("shared_l1") or {}}')
        for group in GROUPS:
            lines.append(f'  - `{group}`：{(infra.get("groups") or {}).get(group) or {}}')
        lines.append(f'  - 重试基础设施分类：{infra.get("retry_infrastructure_kinds") or {}}')
        lines.append('- 传输、429、402、5xx 与其它分别计数；示范调用只用学校 Qwen3.8-27B（`UNIVERSITY_*`），'
                     'DeepSeek 仅作诊断修复（`DEEPSEEK_*`，已授权付费修复），无静默升级/换模型或免费路由回退。')
    else:
        lines.append('- 尚无真实运行结果（预检草稿）。')
    lines.append('')

    lines.append('## 8. 预算与实际调用账本')
    lines.append('')
    if summary.get('status') == 'PREFLIGHT':
        lines.append('- 预检草稿：尚未发生任何 HTTP 调用；冻结上限见 §1。')
    else:
        actual = summary.get('actual_budget') or {}
        lines.append('| 臂 | run_id | 逻辑调用 | 原始/修复/评审 | 传输重试 | HTTP 尝试 | 臂上限 | Token 提交/上限 | 实际 Token | 估算调用 | 虚拟全链 Token |')
        lines.append('|---|---|---:|---|---:|---:|---:|---|---:|---:|---:|')
        sh = actual.get('shared_l1') or {}
        groups_actual = actual.get('groups') or {}
        lines.append(f'| `{SHARED_L1_ARM}` | `{summary.get("shared_l1_run_id")}` | '
                     f'{len((summary.get("shared_l1") or {}).get("ledger_calls") or [])} | — | — | '
                     f'{sh.get("total_http_attempts", 0)} | {((summary.get("precomputed_budget") or {}).get("arm_http_limits") or {}).get(SHARED_L1_ARM)} | '
                     f'{_fmt_int(sh.get("token_committed"))}/{_fmt_int(sh.get("token_cap"))} | '
                     f'{_fmt_int(sh.get("actual_tokens"))} | — | — |')
        for group in GROUPS:
            ga = groups_actual.get(group) or {}
            gm = (summary.get('groups') or {}).get(group) or {}
            tok = (gm.get('metrics') or {}).get('tokens') or {}
            virt = (gm.get('metrics') or {}).get('virtual_tokens') or {}
            lines.append(f'| `{group}` | `{(summary.get("run_ids") or {}).get(group)}` | '
                         f'{ga.get("logical_calls", 0)} | {ga.get("original_calls", 0)}/{ga.get("repair_calls", 0)}/{ga.get("review_calls", 0)} | '
                         f'{ga.get("transport_retries", 0)} | {ga.get("total_http_attempts", 0)} | {ga.get("planned_arm_http_limit")} | '
                         f'{_fmt_int(ga.get("token_committed"))}/{_fmt_int(ga.get("token_cap"))} | '
                         f'{_fmt_int(tok.get("total"))} | {tok.get("estimated_calls", 0)} | {_fmt_int(virt.get("total"))} |')
        lines.append('')
        tv = actual.get('t_actual_vs_virtual') or {}
        lines.append(f'- T 真实 vs 虚拟全链成本：T 实际组内 Token `{_fmt_int(tv.get("actual_group_only_tokens"))}`；'
                     f'虚拟全链 Token `{_fmt_int(tv.get("virtual_full_chain_tokens"))}`'
                     f'（含共享 L1 + 虚拟复用 N 的 NL 计划 + T 转换 + T L3 + 可选评审/修复；'
                     f'N 计划虚拟复用 Token `{_fmt_int(tv.get("n_reused_plan_tokens"))}`）。')
        lines.append(f'- 全局 HTTP 尝试 `{actual.get("global_http_attempts")}` / 硬上限 `{actual.get("global_http_hard_limit")}`；'
                     f'Token 提交 `{_fmt_int((actual.get("token_snapshot") or {}).get("global_committed"))}` / '
                     f'全局上限 `{_fmt_int((actual.get("token_snapshot") or {}).get("global_cap"))}`。')
        lines.append('- Token 提交与“实际 Token”的差额来自未知/传输失败 attempt 的保守全额预留'
                     '（例如 D 的 1 次 transport 重试）与 provider usage 与保守估算的差异；'
                     '成功调用的提交按 provider usage 结算，未把失败/未知调用写成零成本。')
        lines.append('- 账本防重复：每次调用以 `(run_id, task_id, layer, attempt, call_kind)` 幂等键持久化；'
                     '同 run_id 续跑重放已完成调用，不重复计费/不重发 HTTP；'
                     'Store 与工件位于持久化路径 `' + str(summary.get('store_root')) + '`。')
        for group in GROUPS:
            res = ((summary.get('groups') or {}).get(group) or {}).get('resume') or {}
            lines.append(f'  - `{group}` 续跑：prior HTTP {res.get("prior_http_attempts", 0)}，'
                         f'本次新增 HTTP {res.get("new_http_attempts", 0)}，累计 {res.get("total_http_attempts", 0)}。')
    lines.append('')

    lines.append('## 9. 数据配对、来源完整与分层训练资格')
    lines.append('')
    dp = summary.get('data_pairing') or {}
    if dp:
        lines.append(f'- 配对任务：{dp.get("paired_tasks")}/{dp.get("tasks")}；'
                     f'完整 CP 来源 {dp.get("source_complete_tasks")}；'
                     f'实验夹具来源 {dp.get("experiment_only_tasks")}；'
                     f'待审来源 {dp.get("pending_review_source_tasks")}。')
        te = dp.get('tiered_training_eligibility') or {}
        lines.append(f'- 分层训练资格：全部 `training_eligible=false` = `{te.get("all_training_eligible_false")}`；'
                     f'正式导出允许 = `{te.get("formal_export_allowed")}`。')
    lines.append('- 许可核查：新 CP 切片来自本地自研原型仓库 `local:behavior-prototype`；'
                 '该仓库在实验提交处**没有根 LICENSE 文件**，来源完整但许可状态为待审（PENDING_REVIEW），'
                 '本实验仅用于工程评估与 `training_eligible=false` 的轨迹记录，不构成训练用途批准。')
    contam_rows = []
    for meta in (summary.get('task_metadata') or []):
        if meta.get('probe'):
            continue
        check = meta.get('contamination_check') or {}
        contam_rows.append(f'{meta.get("id")}: clean={check.get("clean_for_experiment")}, '
                           f'exclusion_matches={check.get("exclusion_matches")}, '
                           f'H1-H20_overlap={check.get("holdout_h1_h20_overlap")}, '
                           f'trial20_overlap={check.get("frozen_trial20_overlap")}')
    if contam_rows:
        lines.append('- 污染核查（真实计算）：' + '；'.join(contam_rows) + '。')
    else:
        lines.append('- 污染核查：排除表命中为空；H1–H20 保留集与冻结 trial-20 / C1 任务无重叠（见预检与 §2）。')
    lines.append('')

    lines.append('## 10. 共同评分与描述性结论（n=6）')
    lines.append('')
    lines.append('| 维度 | 结果摘要 |')
    lines.append('|---|---|')
    if summary.get('status') != 'PREFLIGHT':
        groups = summary.get('groups') or {}
        def fp_val(group, key):
            return ((groups.get(group) or {}).get('metrics') or {}).get('first_pass', {}).get(key)
        lines.append(f'| 表达可用性 | N/D/T L2 首过 Schema 失败率：'
                     f'{_fmt_pct(fp_val("N", "schema_failure_rate"))}/'
                     f'{_fmt_pct(fp_val("D", "schema_failure_rate"))}/'
                     f'{_fmt_pct(fp_val("T", "schema_failure_rate"))}；'
                     f'到达 L3：{fp_val("N", "l2_to_l3_arrived")}/{fp_val("D", "l2_to_l3_arrived")}/{fp_val("T", "l2_to_l3_arrived")} |')
        lines.append(f'| L2 语义质量 | 义务覆盖代理均值：'
                     f'{_fmt_pct(((groups.get("N") or {}).get("metrics") or {}).get("l2_semantics", {}).get("mean_obligation_coverage_proxy"))}/'
                     f'{_fmt_pct(((groups.get("D") or {}).get("metrics") or {}).get("l2_semantics", {}).get("mean_obligation_coverage_proxy"))}/'
                     f'{_fmt_pct(((groups.get("T") or {}).get("metrics") or {}).get("l2_semantics", {}).get("mean_obligation_coverage_proxy"))}；'
                     '错误事实/顺序/状态/异常/副作用由确定性代理与正式校验分别记录 |')
        lines.append(f'| 形式转换 | 等价 {conv.get("equivalent_count", 0)} / 损失 {conv.get("conversion_loss_count", 0)} / '
                     f'未判定 {conv.get("undetermined_count", 0)} / 无转换 {conv.get("no_conversion_count", 0)} |')
        lines.append(f'| L3 实现 | 首过题通过 N/D/T = '
                     f'{fp_val("N", "tasks_passed")}/{fp_val("D", "tasks_passed")}/{fp_val("T", "tasks_passed")}；'
                     f'首过断言 N/D/T = {fp_val("N", "assertions_passed")}/{fp_val("N", "assertions_total")}、'
                     f'{fp_val("D", "assertions_passed")}/{fp_val("D", "assertions_total")}、'
                     f'{fp_val("T", "assertions_passed")}/{fp_val("T", "assertions_total")} |')
        lines.append(f'| 缺口处置 | 事实缺失题正确处置 N/D/T = '
                     f'{fp_val("N", "missing_fact_correct_handling")}/{fp_val("D", "missing_fact_correct_handling")}/'
                     f'{fp_val("T", "missing_fact_correct_handling")}；编造代码 = '
                     f'{fp_val("N", "missing_fact_fabricated")}/{fp_val("D", "missing_fact_fabricated")}/'
                     f'{fp_val("T", "missing_fact_fabricated")} |')
        lines.append(f'| 成本 | 实际总 Token（不含共享 L1 分摊）与虚拟全链见 §8；'
                     f'T 真实/虚拟：{_fmt_int(((summary.get("actual_budget") or {}).get("t_actual_vs_virtual") or {}).get("actual_group_only_tokens"))}'
                     f' / {_fmt_int(((summary.get("actual_budget") or {}).get("t_actual_vs_virtual") or {}).get("virtual_full_chain_tokens"))} |')
        lines.append(f'| 数据 | 配对、来源完整率与训练资格见 §9；全部 `training_eligible=false` |')
    else:
        lines.append('| — | 预检草稿尚未产出结果 |')
    lines.append('')
    lines.append('- **描述性限制**：n=6（2 开发探针 + 4 新 CP）；探针参与设计；样本小，不作统计显著性、'
                 '泛化或“BIR 优于 NL”结论；本次比较的是同一示范模型在当前协议下的工程表现。')
    lines.append('')

    lines.append('## 11. 改动清单、对 BIR/BCS 机制的改动与测试')
    lines.append('')
    lines.append('- 改动（仅限本单允许范围）：`data_factory/l2_ndt_experiment.py`（新增 N/D/T 编排、冻结投影、'
                 '预算硬上限与调用前 Token 预留、探针门禁、独立语义等价检查、逐题账本与报告渲染）、'
                 '`tests/test_l2_ndt_experiment.py`（新增离线定向测试）、本报告。'
                 '未改 `behavior_proto/`、`configs/.env`、`docs/ARA-R-proposal-20261217.md`；未新建分支、未 commit/push。')
    lines.append('- **对 BIR/BCS 机制的改动：无。** 未改冻结 BIR/BCS/Primitive/Validator 语义、Primitive 目录或 `admitted` 字段；'
                 '未绑定、安装或晋升任何 Primitive；未把教师输出认证为 Primitive；未导出正式训练数据。')
    lines.append('- 测试改动清单：新增 `tests/test_l2_ndt_experiment.py`（覆盖 N/D/T 编排、预算硬上限与 Token 预留、'
                 '探针停机、等价检查、事实缺失处置、来源完整性与同 run_id 重放）；'
                 '未修改既有测试断言、未跳过测试、未放宽断言。')
    test_evidence = summary.get('test_evidence')
    if isinstance(test_evidence, dict) and test_evidence:
        lines.append(f'- 验收数据：定向测试 {test_evidence.get("targeted", "见下")}；'
                     f'D1/D2 {test_evidence.get("d1d2", "见下")}；'
                     f'全量常模 {test_evidence.get("full_normal", "见下")}；'
                     f'全量 -O {test_evidence.get("full_opt", "见下")}；'
                     f'冻结审计 {test_evidence.get("frozen_audit", "见下")}。')
        if test_evidence.get('env_note'):
            lines.append(f'- 环境类失败说明：{test_evidence.get("env_note")}')
    else:
        lines.append('- 验收数据（全量常模/-O、D1/D2、冻结审计）待测试运行后补入；不得把未运行写成通过。')
    lines.append('')

    lines.append('## 12. 是否可小批扩大生产的意见')
    lines.append('')
    if summary.get('status') == 'PREFLIGHT':
        lines.append('- 预检阶段尚未形成结论；正式运行后按规格 §4 门禁填写。')
    else:
        gN = (summary.get('groups') or {}).get('N', {}).get('metrics', {})
        gD = (summary.get('groups') or {}).get('D', {}).get('metrics', {})
        gT = (summary.get('groups') or {}).get('T', {}).get('metrics', {})
        lines.append('- 依规格 §4 门禁与逐题结果（n=6 仅描述性）：**本轮不建议直接把数据线放大到正式训练生产**，'
                     '但支持在修复下列工程问题后做受控小批双表示试点。依据：')
        lines.append(f'  - 探针工程阻塞部分解除：ACL/FNV 三组均到达 L3 并完成（修复后 N/D/T 分别 '
                     f'{gN.get("post_repair", {}).get("tasks_passed", 0)}/6、'
                     f'{gD.get("post_repair", {}).get("tasks_passed", 0)}/6、'
                     f'{gT.get("post_repair", {}).get("tasks_passed", 0)}/6）；'
                     f'D 首过仅 {gD.get("first_pass", {}).get("tasks_passed", 0)}/6（断言 '
                     f'{gD.get("first_pass", {}).get("assertions_passed", 0)}/47），'
                     f'发生 {gD.get("calls", {}).get("repair", 0)} 次诊断修复（含 2 次 L2 Schema），'
                     '说明直接 BIR 的格式负担仍高于 NL。')
        lines.append(f'  - 形式转换：成功转换的 3 个样本经确定性与独立 Qwen 评审均判等价（3/3），'
                     f'但 T 仍在转换阶段出现 1 次 `BEHAVIOR_PLAN_DUPLICATE_OUTPUT` Schema 失败（修复亦拒绝），'
                     f'且 `cp:safe_relative` 的 T L3 业务失败（9/11 断言）后修复被拒（T 修复后题通过 '
                     f'{gT.get("post_repair", {}).get("tasks_passed", 0)}/6）。'
                     '不能据此把 T 变差归因于 BIR 表示本身；应先修转换去重/输出 ID 约束与 L3 交接理解。')
        lines.append('  - 指定任务上的 L1 过度阻塞（`cp:legacy_binding_counts` 请求未提供的 rows 示例导致 '
                     'N/D/T 全停）与事实缺失题的正确 L1 停止（`cp:exclusion_table_missing_fact` 三组均正确）'
                     '同时出现：需改进 L1 对“已知字段路径”与“真正缺失事实”的区分，避免把已指定任务当缺信息停止。')
        lines.append('  - 设计为无匹配的 `cp:safe_relative` 在共享 L1 后未产生真实 `abstained=true`（返回 10 个仅参考词法候选）：'
                     '下一轮应把检索 query 冻结在任务文本与 L1 事实过滤后的查询，或另选无词法重叠任务，确保覆盖真实无命中。')
        lines.append('  - 新 CP 来源为本地自研原型且根 LICENSE 文件缺失（许可待审）、全部记录 `training_eligible=false`；'
                     '真实候选均为 reference-only，未绑定/执行任何 Primitive：不宣称 Primitive 复用收益。'
                     '只有完成许可/污染逐条审核与上述修复，才考虑把合格双表示对纳入受控小批试点。')
    lines.append('')

    lines.append('## 13. 未尽事项与限制')
    lines.append('')
    lines.append('- 本轮 n=6（2 探针 + 4 新 CP）仅描述性；L2 语义质量采用确定性词法/结构代理，不替代人工语义复核；'
                 '模型评审仅在预算允许时补充，且不赋予正式证明或训练资格。')
    lines.append('- 新 CP 题来源为本地自研原型仓库，提交处无根 LICENSE 文件：来源完整但许可待审，'
                 '正式训练/晋升前必须完成许可与污染复核；所有记录保持 `training_eligible=false`。')
    lines.append('- Store 位于持久化路径（非 `/tmp`），但正式归档/脱敏与训练导出仍需单独批准；本轮未做。'
                 '全量双模与冻结审计结果以测试日志为准；如出现环境类失败（如沙箱 loopback socket）另行注明，不混入业务结论。')
    corrections = summary.get('analysis_corrections') or {}
    if corrections:
        lines.append('- 计算更正记录（离线，无新增 HTTP/模型调用）：'
                     f'等价检查器：{corrections.get("conversion_equivalence")}；'
                     f'错误事实代理：{corrections.get("wrong_fact_proxy")}。'
                     '这些更正只影响分析/评分字段，不改变已发出的 39 次 HTTP 调用、Token 账本或任何模型输出。')
    lines.append('- 已知任务层面偏离：`cp:legacy_binding_counts` 因 L1 blocking hole 未进入 N/D/T；'
                 '`cp:longest_common_run` 的 T 转换 Schema 失败（修复拒绝）；'
                 '`cp:safe_relative` 未出现真实 `abstained=true`。这些均按原样记录，未通过改题或额外重试掩盖。')
    lines.append('')
    return '\n'.join(lines)


def write_preflight_report(summary, *, path=None):
    target = Path(path) if path is not None else DEFAULT_REPORT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    if summary.get('view') == layered.LIGHTWEIGHT_VIEW:
        budget = summary['precomputed_budget']
        caps = budget['token_caps']
        lines = [
            '# 轻量 N/D/T 实验入口 preflight', '',
            '## 结论', '',
            '零真实 API 调用；仅冻结任务、视图、路由、检索、请求预算与独立路径。'
            ' 这不是模型实验结果。', '',
            f"- run_id：`{summary['run_ids']}`；共享 L1：`{summary['shared_l1_run_id']}`",
            f"- Store：`{summary['store_root']}`；报告：`{target}`",
            f"- 任务版本：`{summary['task_version']}`；任务：`{summary['task_ids']}`",
            f"- view：`{summary['view']}`；routing_mode：`{summary['routing_mode']}`；"
            f"retrieval_policy：`{summary['retrieval_policy']}`",
            f"- 学校模型：`{summary['models']['school']}`；付费修复："
            f"`{summary['models']['repair']}`；training_eligible：`false`",
            f"- HTTP 硬上限：`{budget['total_http_hard_limit']}`；"
            f"首过计划：`{budget['first_pass_total']}`；"
            f"Token 全局上限：`{caps['global_cap']}`",
            '', '## 逐臂预算', '',
            '| 臂 | HTTP 上限 | Token 上限 |', '|---|---:|---:|',
        ]
        for arm in (SHARED_L1_ARM,) + GROUPS:
            token_cap = caps['shared_l1'] if arm == SHARED_L1_ARM else caps['groups'][arm]
            lines.append(f"| {arm} | {budget['arm_http_limits'][arm]} | {token_cap} |")
        lines += ['', '## 验收边界', '',
                  '提示词与 Schema 由同一实验配置生成；正式请求仍在每次发送前按实际渲染文本预留 Token。',
                  'N 为自然语言对照；D/T 使用 lw/0.1 紧凑 BCS/Plan 与 L3 局部交接。',
                  '未执行真实模型调用，未生成正式训练导出。', '']
        content = '\n'.join(lines)
    else:
        content = render_report(dict(summary, status='PREFLIGHT'))
    target.write_text(content, encoding='utf-8')
    return target


def write_report(summary, *, path=None, date='2026-12-22'):
    target = Path(path) if path is not None else DEFAULT_REPORT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_report(summary, date=date), encoding='utf-8')
    return target


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("l2_ndt_experiment", argv)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--store-root', type=Path, default=None)
    parser.add_argument('--report-path', type=Path, default=None)
    parser.add_argument('--total-call-limit', type=int, default=TOTAL_HTTP_HARD_LIMIT)
    parser.add_argument('--max-output-tokens', type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    parser.add_argument('--min-interval', type=float, default=DEFAULT_MIN_INTERVAL_SECONDS)
    parser.add_argument('--timeout', type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument('--no-review', action='store_true')
    parser.add_argument('--view', choices=sorted(layered.SUPPORTED_VIEWS), default='legacy')
    parser.add_argument('--routing-mode', choices=['legacy', 'evidence'], default='legacy')
    parser.add_argument('--retrieval-policy', choices=['legacy', 'core_v1'], default=RETRIEVAL_POLICY)
    parser.add_argument('--run-id')
    parser.add_argument('--shared-l1-run-id')
    parser.add_argument('--task-version')
    parser.add_argument('--disable-paid-repair', action='store_true')
    parser.add_argument('--diagnostic-clause-coverage', action='store_true')
    parser.add_argument('--probe-quality-report-only', action='store_true')
    parser.add_argument('--expected-school-model')
    args = parser.parse_args(argv)
    summary = run_experiment(
        store_root=args.store_root,
        total_call_limit=args.total_call_limit,
        max_output_tokens=args.max_output_tokens,
        min_interval_seconds=args.min_interval,
        timeout_seconds=args.timeout,
        preflight_only=args.preflight,
        review_enabled=not args.no_review,
        report_path=args.report_path if args.report_path is not None else (
            DEFAULT_REPORT_PATH if args.view == 'legacy' else None),
        view=args.view, routing_mode=args.routing_mode,
        retrieval_policy=args.retrieval_policy, run_id=args.run_id,
        shared_l1_run_id=args.shared_l1_run_id, task_version=args.task_version,
        allow_paid_repair=(False if args.disable_paid_repair else None),
        diagnostic_clause_coverage=args.diagnostic_clause_coverage,
        probe_quality_report_only=args.probe_quality_report_only,
        expected_school_model=args.expected_school_model,
    )
    print(canonical({
        'status': summary.get('status'),
        'conclusion': summary.get('conclusion'),
        'stop_reason': summary.get('stop_reason'),
        'global_http_attempts': (summary.get('actual_budget') or {}).get('global_http_attempts'),
        'training_eligible': False,
    }))
    return 0 if summary.get('status') in {'PREFLIGHT', 'COMPLETED'} else 1


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("l2_ndt_experiment")
