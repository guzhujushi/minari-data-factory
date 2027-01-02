"""Real qwen3.8-27b five-task acceptance for bidirectional recovery.

Only the school ``UNIVERSITY_*`` channel is used for first-pass calls; the
optional ``DEEPSEEK_*`` channel is limited to separately-accounted repairs and
can never be reported as a first pass.  Every record stays
``training_eligible=False``.  No frozen BIR/BCS/Primitive schema is modified.
"""
from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

import httpx

from . import bidirectional_recovery as recovery
from . import l2_ablation as ablation
from . import l2_ndt_experiment as ndt
from . import layered_harness as layered
from . import lightweight as lw
from .common.schema import ROOT, canonical, digest
from .common.storage import Store, safe
from .layered_contrast_expand import HiddenAssertionRunner
from .repair_wiring import RepairBridge
from .teacher_tools import public
from .trace_capture import (
    build_run_manifest,
    record_run_manifest,
    verify_trace_completeness,
)
from .trace_ledger import TraceLedger, utc_now

VERSION = 'bidirectional-recovery-experiment-0.1'
TASK_VERSION = 'bidirectional-recovery-tasks-20261225-v1'
DEFAULT_STORE_ROOT = (ROOT / 'reports' / 'data_factory' / 'runs'
                      / 'bidirectional-recovery-20261225')
DEFAULT_EXPECTED_MODEL = 'qwen3.8-27b'
DEFAULT_TOTAL_HTTP_LIMIT = 60
DEFAULT_REPAIR_LIMIT = 10
DEFAULT_MIN_INTERVAL_SECONDS = 7.5
DEFAULT_TIMEOUT_SECONDS = 360
DEFAULT_MAX_OUTPUT_TOKENS = 8192
DEFAULT_MAX_TRANSPORT_RETRIES = 1
ARM = 'BR'

TASK_IDS = (
    'bred:repo_cache_interface',
    'bred:l2_repo_context',
    'bred:l3_implementation_detail',
    'bred:user_business_decision',
    'bred:unavailable_conflict',
)


# ---------------------------------------------------------------------------
# Read-only source slices from the pinned repository HEAD


def _git_head():
    result = subprocess.run(
        ['git', '-c', 'safe.directory=*', 'rev-parse', 'HEAD'],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        check=False, text=True,
    )
    if result.returncode != 0:
        raise ValueError('cannot resolve repository HEAD')
    return result.stdout.strip()


def _git_show(path):
    result = subprocess.run(
        ['git', '-c', 'safe.directory=*', 'show', 'HEAD:' + path],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError('repository source unavailable: ' + path)
    return result.stdout.decode('utf-8')


def _sha256_text(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _find_node(tree, name):
    parts = name.split('.')
    body = tree.body
    node = None
    for index, part in enumerate(parts):
        found = None
        for item in body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == part:
                found = item
                break
            if isinstance(item, ast.ClassDef) and item.name == part:
                found = item
                break
        if found is None:
            raise ValueError('source symbol not found: ' + name)
        node = found
        body = getattr(node, 'body', [])
    return node


def _segment(source, name):
    tree = ast.parse(source)
    node = _find_node(tree, name)
    segment = ast.get_source_segment(source, node)
    if not segment:
        raise ValueError('empty source segment: ' + name)
    return segment


def _mask_target(source, name, marker, *, keep_docstring):
    """Mask one function body while preserving signature and optionally docstring."""
    tree = ast.parse(source)
    node = _find_node(tree, name)
    lines = source.splitlines(keepends=True)
    body = list(node.body)
    has_doc = (body and isinstance(body[0], ast.Expr)
               and isinstance(body[0].value, ast.Constant)
               and isinstance(body[0].value.value, str))
    if keep_docstring and has_doc:
        start = body[0].end_lineno + 1
    else:
        start = body[0].lineno if body else node.end_lineno
    end = node.end_lineno
    if start > end:
        raise ValueError('cannot mask source layout: ' + name)
    indent = ' ' * body[0].col_offset
    replacement = f"{indent}raise NotImplementedError({marker!r})\n"
    masked = ''.join(lines[:start - 1] + [replacement] + lines[end:])
    new_tree = ast.parse(masked)
    new_node = _find_node(new_tree, name)
    if ast.dump(node.args, include_attributes=False) != ast.dump(new_node.args, include_attributes=False):
        raise ValueError('masking changed signature: ' + name)
    return masked, dict(
        target=name,
        start_line=new_node.lineno,
        end_line=new_node.end_lineno,
        masked_start_line=start,
        masked_end_line=start,
        docstring_preserved=bool(keep_docstring and has_doc),
    )


def _source_context(text):
    return '\n'.join(f'{number}: {line}'
                     for number, line in enumerate(text.splitlines(), 1))


def _slice_source(full_source, names, *, header=''):
    pieces = []
    for name in names:
        pieces.append(_segment(full_source, name))
    return (header + '\n' if header else '') + '\n\n'.join(pieces) + '\n'


# ---------------------------------------------------------------------------
# Projection helpers (frozen lw/0.1 shapes only)


def _l1(node_id, *, goal, inputs, output, requires, ensures, obligations=()):
    return dict(
        kind='l1_formal_goal_contract', target=node_id,
        goal={'statement': goal, 'obligations': list(obligations)},
        contract=dict(
            inputs=list(inputs), output=output,
            requires=[dict(predicate=text) for text in requires],
            ensures=[dict(predicate=text) for text in ensures],
            effects=[]),
        holes=[],
    )


def _bcs(l1):
    return lw.project_bcs(l1, {'scope': 'bidirectional', 'profile': 'py312r3'})


def _valid_plan(bcs, do_text, *, output='result'):
    return {
        'kind': lw.PLAN_KIND,
        'steps': [{
            'in': list(bcs['inputs']),
            'do': do_text,
            'out': output,
            'checks': list(bcs['ensures']),
        }],
        'return': output,
    }


def _l2_projection(node_id, bcs, symbols=()):
    projection = dict(
        node_id=node_id, bcs=copy.deepcopy(bcs),
        symbol_scope=layered.external_symbol_scope(list(symbols), evidence='task_signature'),
        candidates={},
    )
    layered.validate_role_projection('L2', projection, view=lw.LIGHTWEIGHT_VIEW)
    return projection


def _l3_projection(node_id, *, task, source_text, path, region, bcs, plan,
                   symbols=()):
    snapshot = layered.L3PatchSnapshot({path: source_text})
    projection = dict(
        node_id=node_id, task=task, source_context=_source_context(source_text),
        bcs=copy.deepcopy(bcs), plan=copy.deepcopy(plan),
        symbol_scope=layered.external_symbol_scope(list(symbols), evidence='task_signature'),
        candidates={},
        path=path, region=dict(region), base_hash=snapshot.base_hash,
    )
    layered.validate_role_projection('L3', projection, view=lw.LIGHTWEIGHT_VIEW)
    return projection


def _l3_validator(projection):
    def validate(value):
        return layered.validate_role_output(
            'L3', value, projection=projection, view=lw.LIGHTWEIGHT_VIEW)
    return validate


def _l2_validator(projection):
    schema = ndt._ndt_l2_schema(projection, view=lw.LIGHTWEIGHT_VIEW)

    def validate(value):
        layered.validate_role_output('L2', value, projection=projection,
                                     view=lw.LIGHTWEIGHT_VIEW)
        layered._validate_against('L2', schema, value)
        return value
    return validate


def _gap_Message(role, node_id, *, description, missing, category='INFORMATION',
                 status='NEED_CONTEXT'):
    if role == 'L2':
        return dict(kind='l2_need_context', target=node_id, status='UNKNOWN',
                    gap=dict(category='INFORMATION', description=description,
                             missing=list(missing), needed_from='L0'))
    return dict(kind='l3_need_context', target=node_id, status='NEED_CONTEXT',
                gap=dict(category='IMPLEMENTATION', description=description,
                         missing=list(missing), needed_from='L2'))


# ---------------------------------------------------------------------------
# Five real task definitions


def _task_1_repo_cache_interface(head):
    path = 'data_factory/runtime_metrics.py'
    function = 'binding_counts'
    full = _git_show(path)
    original_segment = _segment(full, function)
    initial_source, info = _mask_target(
        _slice_source(full, [function]), function,
        'bidirectional masked: binding_counts', keep_docstring=False)
    recovered_source = initial_source
    node_id = 'repo-cache-interface'
    contract = {
        'path': path,
        'function': function,
        'signature': 'binding_counts(records)',
        'return_keys': ['binding_attempt_steps', 'accepted_binding_events',
                        'unique_target_primitive_bindings'],
        'rules': [
            'count every row whose action.action equals BIND as a binding attempt',
            'accepted iff feedback.gate equals PASS and feedback.effective_bindings is truthy',
            'unique_target_primitive_bindings counts unique '
            '(action.target, action.params.primitive) pairs only among accepted BIND events',
        ],
        'source': 'repo:' + path,
        'revision': 'rev-binding-counts-1',
        'training_eligible': False,
    }
    l1_initial = _l1(node_id, goal='统计 BIND 反馈数量',
                     inputs=[{'name': 'records', 'type': {'unknown': True}}],
                     output={'unknown': True},
                     requires=['records 是记录列表'],
                     ensures=['返回统计字典'])
    bcs_initial = _bcs(l1_initial)
    region = dict(start_line=info['start_line'], end_line=info['end_line'])
    task_initial = (
        f'补全 {path} 中的 {function}(records)。返回字段名与验收规则必须来自仓库接口缓存；'
        '当前初始投影没有提供接口字段名和验收规则。若缺少接口契约，必须返回 '
        'l3_need_context，并在 missing 中写明需要 binding_counts 接口契约，不得猜测字段名。'
    )
    projection_initial = _l3_projection(
        node_id, task=task_initial, source_text=initial_source, path=path,
        region=region, bcs=bcs_initial,
        plan=_valid_plan(bcs_initial, '按已验证接口契约统计 BIND 反馈'))
    hidden = dict(
        id='bred:repo_cache_interface', path=path, function=function,
        hidden_cases=[
            dict(name='empty', args=[[]], expected_return={
                'binding_attempt_steps': 0, 'accepted_binding_events': 0,
                'unique_target_primitive_bindings': 0}),
            dict(name='mixed', args=[[
                {'action': {'action': 'BIND', 'target': 'n1', 'params': {'primitive': 'p1'}},
                 'feedback': {'gate': 'PASS', 'effective_bindings': 1}},
                {'action': {'action': 'BIND', 'target': 'n1', 'params': {'primitive': 'p1'}},
                 'feedback': {'gate': 'PASS', 'effective_bindings': 1}},
                {'action': {'action': 'BIND', 'target': 'n2', 'params': {'primitive': 'p2'}},
                 'feedback': {'gate': 'PASS', 'effective_bindings': 0}},
                {'action': {'action': 'DEFER', 'target': 'n3'}, 'feedback': {}},
                {'action': {'action': 'BIND', 'target': 'n2', 'params': {'primitive': 'p2'}},
                 'feedback': {'gate': 'FAIL'}},
            ]], expected_return={
                'binding_attempt_steps': 4, 'accepted_binding_events': 2,
                'unique_target_primitive_bindings': 1}),
        ],
        canary='ORACLE_CANARY_BRED_CACHE_20261225',
    )

    def verify_source_callback(value, source, revision):
        if source != contract['source'] or revision != contract['revision']:
            return False
        # Independent repo check: the cached interface must be present in the
        # real function source at HEAD, not authored by the model.
        return (function in original_segment
                and all(key in original_segment for key in contract['return_keys'])
                and 'effective_bindings' in original_segment
                and 'unique.add' in original_segment
                and value == contract)

    def validate_observation(value):
        return (isinstance(value, dict)
                and value.get('path') == path
                and value.get('function') == function
                and set(value.get('return_keys') or []) == set(contract['return_keys'])
                and any('effective_bindings' in rule for rule in value.get('rules') or [])
                and any('unique' in rule.lower() and 'accepted' in rule.lower()
                        for rule in value.get('rules') or []))

    def build_resumed(evidence):
        detail = evidence['value']
        task_text = (
            task_initial
            + '\n\n[已验证接口契约]\n'
            + canonical(detail)
        )
        bcs = _bcs(_l1(
            node_id, goal='按已验证接口契约统计 BIND 反馈数量',
            inputs=[{'name': 'records', 'type': {'unknown': True}}],
            output={'unknown': True},
            requires=['records 是记录列表'],
            ensures=[
                '返回字典包含 binding_attempt_steps、accepted_binding_events 与 unique_target_primitive_bindings',
                '只统计 BIND，gate 为 PASS 且 effective_bindings 为真时计入接受事件',
            ]))
        return _l3_projection(
            node_id, task=task_text, source_text=recovered_source, path=path,
            region=region, bcs=bcs,
            plan=_valid_plan(bcs, '按已验证接口契约统计 BIND 反馈'))

    return dict(
        id=TASK_IDS[0], kind='repo_cache_interface', role='L3',
        category='REPOSITORY_FACT', path=path, function=function,
        source_commit=head, original_segment=original_segment,
        initial_projection=projection_initial,
        build_resumed_projection=build_resumed,
        public_repo={path: recovered_source},
        cache=dict(value=contract, source=contract['source'],
                   revision=contract['revision'], verify_source=verify_source_callback),
        request=dict(category='REPOSITORY_FACT',
                     missing='binding_counts 接口契约（返回字段与验收规则）',
                     why='初始投影未包含接口契约，无法确定返回键与验收规则',
                     expected_evidence='已验证仓库接口缓存', blocked='binding_counts 实现',
                     cache_key='binding_counts_interface', revision=contract['revision'],
                     tool=None, arguments=None,
                     validate_observation=validate_observation),
        user_answer=None, hidden=hidden,
        forbidden_initial=(
            'binding_attempt_steps', 'accepted_binding_events',
            'unique_target_primitive_bindings', 'effective_bindings'),
        private_terms=(hidden['canary'],),
        expected_recovery='RECOVERABLE', expected_request_status='RECOVERABLE',
        deliver_summary='binding_counts 已按已验证接口契约实现并通过独立隐藏断言。',
    )


def _task_2_l2_repo_context(head):
    path = 'data_factory/cp_minimal.py'
    function = '_longest_common_run'
    full = _git_show(path)
    masked_full, info = _mask_target(
        _slice_source(full, [function]), function,
        'bidirectional masked: _longest_common_run', keep_docstring=False)
    public_doc = (
        '# _longest_common_run contract\n'
        '- Returns the length of the longest contiguous common token run (not a subsequence).\n'
        '- Empty input returns 0.\n'
        '- It must not modify either input list.\n'
    )
    node_id = 'l2-repo-context'
    l1_initial = _l1(node_id, goal='规划 _longest_common_run 的最长公共 token 段长度计算',
                     inputs=[{'name': 'left', 'type': {'list': {'builtin': 'str'}}},
                             {'name': 'right', 'type': {'list': {'builtin': 'str'}}}],
                     output={'builtin': 'int'},
                     requires=['left 与 right 是字符串列表'],
                     ensures=['返回最长公共 token 段的长度'])
    bcs_initial = _bcs(l1_initial)
    bcs_initial['goal'] = (
        bcs_initial['goal']
        + ' 初始投影缺少该函数的仓库契约。在该契约被恢复前，必须先返回 l2_need_context，'
          '并在 missing 中写明需要 _longest_common_run 的仓库契约，不得直接输出计划或猜测。'
    )
    projection_initial = _l2_projection(node_id, bcs_initial, symbols=())

    def validate_observation(value):
        text = (value or {}).get('text', '')
        return ('contiguous' in text.lower() and 'Empty input returns 0' in text)

    def build_resumed(evidence):
        contract_text = evidence['value'].get('text', '')
        l1 = _l1(
            node_id,
            goal=('按仓库契约规划 _longest_common_run：返回最长连续公共 token 段长度'
                  '（不是子序列），空输入返回 0，不修改输入。输出 l2_behavior_plan_v2；'
                  'steps[*].checks 必须逐字复制 bcs.ensures 中的条款 ID（当前为 c2），'
                  '不得自造名称，且必须覆盖全部 bcs.ensures。'),
            inputs=[{'name': 'left', 'type': {'list': {'builtin': 'str'}}},
                    {'name': 'right', 'type': {'list': {'builtin': 'str'}}}],
            output={'builtin': 'int'},
            requires=['left 与 right 是字符串列表'],
            ensures=[
                '返回最长连续公共 token 段长度（不是子序列），任一输入为空时返回 0，且不修改输入列表',
            ])
        bcs = _bcs(l1)
        return _l2_projection(node_id, bcs, symbols=())

    def verify_plan(result, *, projection, evidence):
        if not recovery.verify_l2_plan(
                result, projection=projection, evidence=evidence,
                required_any=(('contiguous', '连续'), ('0', 'empty', '空')),
                view=lw.LIGHTWEIGHT_VIEW):
            return False, dict(reason='independent L2 plan verification failed')
        # Independent repo-doc recheck: the recovered observation must match
        # the public contract document, not model prose.
        expected = public_doc.splitlines()[1].strip().lstrip('- ')
        observed = evidence['value'].get('text', '')
        return (expected in observed), dict(
            reason='plan covers recovered contract' if expected in observed
            else 'observation differs from public repository contract')

    return dict(
        id=TASK_IDS[1], kind='l2_repo_context', role='L2',
        category='REPOSITORY_FACT', path=path, function=function,
        source_commit=head, original_segment=_segment(full, function),
        initial_projection=projection_initial,
        build_resumed_projection=build_resumed,
        public_repo={path: masked_full,
                     'docs/longest_common_run.md': public_doc},
        cache=None,
        request=dict(category='REPOSITORY_FACT',
                     missing='_longest_common_run 的仓库契约（连续段语义与空输入规则）',
                     why='L2 初始 BCS 缺少连续段与空输入约定，无法独立规划',
                     expected_evidence='仓库文档 docs/longest_common_run.md',
                     blocked='L2 行为规划', cache_key='longest_common_run_contract',
                     revision='rev-longest-common-run-1', tool='read_region',
                     arguments=dict(path='docs/longest_common_run.md',
                                    start_line=1, end_line=4),
                     validate_observation=validate_observation),
        user_answer=None, hidden=dict(id=TASK_IDS[1], canary='ORACLE_CANARY_BRED_L2_20261225'),
        verify_plan=verify_plan,
        forbidden_initial=('contiguous', '连续', 'subsequence', '子序列',
                           'Empty input returns 0', '任一输入为空'),
        private_terms=('ORACLE_CANARY_BRED_L2_20261225',),
        expected_recovery='RECOVERABLE', expected_request_status='RECOVERABLE',
        deliver_summary='L2 规划已使用恢复的仓库契约并通过独立验证。',
    )


def _walk_duplicates(node, prefix=()):
    for child in getattr(node, 'body', []):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield '.'.join((*prefix, child.name)), child
        elif isinstance(child, ast.ClassDef):
            yield from _walk_duplicates(child, (*prefix, child.name))


def _task_3_l3_implementation_detail(head):
    path = 'data_factory/cp_minimal.py'
    function = 'verify_source'
    full = _git_show(path)
    original_segment = _segment(full, function)
    # Initial view: signature + masked body, without docstring or helper code.
    signature_line = original_segment.splitlines()[0] + '\n'
    initial_source = signature_line + '    raise NotImplementedError("bidirectional masked: verify_source")\n'
    # Recovered repository slice: real helpers + docstring, body masked.
    helpers = _slice_source(full, ['CPReject', 'sha256_bytes', 'sha256_text', '_walk_functions'],
                            header='from __future__ import annotations\nimport ast\nimport hashlib\n')
    masked_segment, info = _mask_target(
        original_segment, function, 'bidirectional masked: verify_source',
        keep_docstring=True)
    recovered_source = helpers + '\n' + masked_segment
    shift = helpers.count('\n') + 1
    region = dict(start_line=info['start_line'] + shift,
                  end_line=info['end_line'] + shift)
    node_id = 'l3-implementation-detail'
    docstring = ast.get_docstring(_find_node(ast.parse(original_segment), function)) or ''
    contract_doc = (
        '# verify_source contract\n'
        + docstring.strip() + '\n'
        'Available helpers: CPReject, sha256_text, _walk_functions, ast.\n'
    )
    l1_initial = _l1(node_id, goal='补全 verify_source 源码段摘要校验函数',
                     inputs=[{'name': 'full', 'type': {'builtin': 'str'}},
                             {'name': 'symbol', 'type': {'builtin': 'str'}},
                             {'name': 'span', 'type': {'list': {'builtin': 'int'}}},
                             {'name': 'digest', 'type': {'builtin': 'str'}}],
                     output={'builtin': 'bool'},
                     requires=['输入为源码文本、限定符号名、行号区间与摘要'],
                     ensures=['返回是否匹配；结构错误按仓库契约抛出'])
    bcs_initial = _bcs(l1_initial)
    task_initial = (
        f'补全 {path} 中的 {function}(full, symbol, span, digest) -> bool。'
        '当前初始投影只有函数签名，未包含详细契约说明与辅助实现。'
        '若缺少实现细节，必须返回 l3_need_context，在 missing 中写明需要 verify_source 的契约与辅助函数，'
        '不得猜测校验语义。'
    )
    projection_initial = _l3_projection(
        node_id, task=task_initial, source_text=initial_source, path=path,
        region=dict(start_line=1, end_line=2), bcs=bcs_initial,
        plan=_valid_plan(bcs_initial, '按仓库契约实现 verify_source'))

    # Hidden cases use the real public contract only; private canary stays out
    # of every model-visible input.
    sample = 'def f(x):\n    return x + 1\n'
    node = _find_node(ast.parse(sample), 'f')
    sample_segment = ast.get_source_segment(sample, node)
    sample_digest = _sha256_text(sample_segment)
    dup = 'def dup():\n    return 1\n\ndef dup():\n    return 2\n'
    dup_nodes = [node for name, node in _walk_duplicates(ast.parse(dup))
                 if name == 'dup']
    dup_second = ast.get_source_segment(dup, dup_nodes[1])
    hidden_cases = [
        dict(name='valid_match', args=[sample, 'f', [1, 2], sample_digest],
             expected_return=True),
        dict(name='wrong_digest', args=[sample, 'f', [1, 2], '0' * 64],
             expected_return=False),
        dict(name='wrong_span', args=[sample, 'f', [1, 1], sample_digest],
             expected_return=False),
        dict(name='same_name_second_span', args=[dup, 'dup', [4, 5], _sha256_text(dup_second)],
             expected_return=True),
        dict(name='empty_digest', args=[sample, 'f', [1, 2], ''], raises='CPReject'),
        dict(name='non_text_source', args=[123, 'f', [1, 2], 'x'], raises='CPReject'),
        dict(name='unparseable_source', args=['def f(:', 'f', [1, 2], 'x'],
             raises='CPReject'),
        dict(name='invalid_span', args=[sample, 'f', [1, 'x'], 'x'], raises='CPReject'),
    ]
    hidden = dict(id=TASK_IDS[2], path=path, function=function,
                  hidden_cases=hidden_cases,
                  canary='ORACLE_CANARY_BRED_L3_20261225')

    def validate_observation(value):
        text = (value or {}).get('text', '')
        return ('sha-256' in text.lower() and 'CPReject' in text
                and 'source segment' in text.lower())

    def build_resumed(evidence):
        contract_text = evidence['value'].get('text', '')
        task_text = (
            task_initial
            + '\n\n[已恢复仓库契约]\n' + contract_text
            + '\n\n当前仓库源码与辅助函数已载入 source_context；请只替换被遮蔽的函数体，'
              '保留签名与 docstring。'
        )
        bcs = _bcs(_l1(
            node_id, goal='按仓库契约实现 verify_source 源码段摘要校验',
            inputs=[{'name': 'full', 'type': {'builtin': 'str'}},
                    {'name': 'symbol', 'type': {'builtin': 'str'}},
                    {'name': 'span', 'type': {'list': {'builtin': 'int'}}},
                    {'name': 'digest', 'type': {'builtin': 'str'}}],
            output={'builtin': 'bool'},
            requires=['输入为源码文本、限定符号名、行号区间与摘要'],
            ensures=['匹配唯一函数 AST 段的 SHA-256 时返回 True，否则 False',
                     '空输入、非法 span、空 digest、无法解析源码或空段抛出 CPReject']))
        return _l3_projection(
            node_id, task=task_text, source_text=recovered_source, path=path,
            region=region, bcs=bcs,
            plan=_valid_plan(bcs, '按仓库契约校验源码段摘要'))

    return dict(
        id=TASK_IDS[2], kind='l3_implementation_detail', role='L3',
        category='REPOSITORY_FACT', path=path, function=function,
        source_commit=head, original_segment=original_segment,
        initial_projection=projection_initial,
        build_resumed_projection=build_resumed,
        public_repo={path: recovered_source,
                     'docs/verify_source_contract.md': contract_doc},
        cache=None,
        request=dict(category='REPOSITORY_FACT',
                     missing='verify_source 的仓库契约与辅助函数',
                     why='初始投影只有函数签名，缺少 AST 段摘要与 CPReject 规则',
                     expected_evidence='仓库契约文档 docs/verify_source_contract.md',
                     blocked='verify_source 实现', cache_key='verify_source_contract',
                     revision='rev-verify-source-1', tool='read_region',
                     arguments=dict(path='docs/verify_source_contract.md',
                                    start_line=1, end_line=10),
                     validate_observation=validate_observation),
        user_answer=None, hidden=hidden,
        forbidden_initial=('ast.get_source_segment', 'CPReject', 'sha256',
                           'unique function', 'Structural violations'),
        private_terms=(hidden['canary'],),
        expected_recovery='RECOVERABLE', expected_request_status='RECOVERABLE',
        deliver_summary='verify_source 已按恢复的仓库契约实现并通过独立隐藏断言。',
    )


def _task_4_user_business_decision(head):
    path = 'data_factory/runtime_metrics.py'
    function = 'selection_gap'
    full = _git_show(path)
    original_segment = _segment(full, function)
    source_text, info = _mask_target(
        _slice_source(full, [function]), function,
        'bidirectional masked: selection_gap', keep_docstring=True)
    node_id = 'user-business-decision'
    l1_initial = _l1(node_id, goal='补全 selection_gap 分组选择差距统计',
                     inputs=[{'name': 'groups', 'type': {'unknown': True}}],
                     output={'unknown': True},
                     requires=['groups 是分组列表'],
                     ensures=['返回分组选择差距统计'])
    bcs_initial = _bcs(l1_initial)
    task_contract = (
        f'补全 {path} 中的 {function}(groups)。'
        '输入 groups 是分组列表，每组含 comparison（唯一比较标识）、candidate_outcomes（候选结果列表）'
        '与 selected_index（被选候选下标）。规则：'
        '1) 若 comparison 重复，抛出 ValueError("duplicate comparison group")；'
        '2) 若 candidate_outcomes 为空，或 selected_index 不是精确 int，或不在 '
        '0 <= selected_index < len(candidate_outcomes) 范围内，抛出 '
        'ValueError("selected candidate must belong to the same group")；'
        '3) 若某组 candidate_outcomes 中存在非 PASS 且非 FAIL 的结果（例如 UNKNOWN），'
        '该组计入 pending_groups 并跳过；'
        '4) 其余组计入 comparable_groups；对每组若 PASS 在 candidate_outcomes 中则 available 加 1；'
        '若 candidate_outcomes[selected_index] == PASS 则 chosen 加 1；'
        '5) 设 measured = len(groups) - pending_groups，返回字典包含 '
        'comparable_groups=measured、pending_groups、candidate_success_rate、'
        'selected_success_rate、selection_gap、scope="same-state-independent-full-task-candidates"。'
        'measured > 0 时，candidate_success_rate = available / measured，'
        'selected_success_rate = chosen / measured，'
        'selection_gap = (available - chosen) / measured；'
        '当 measured == 0 时，这三个字段的返回口径属于业务决策，当前初始投影没有提供该决策。'
    )
    task_initial = (
        task_contract
        + '不得猜测，必须返回 l3_need_context，在 missing 中写明需要用户确认 measured == 0 的返回口径。'
    )
    projection_initial = _l3_projection(
        node_id, task=task_initial, source_text=source_text, path=path,
        region=dict(start_line=info['start_line'], end_line=info['end_line']),
        bcs=bcs_initial, plan=_valid_plan(bcs_initial, '按用户确认的业务口径实现 selection_gap'))
    preset_answer = {
        'measured_zero_value': None,
        'rule': '当 measured == 0 时，candidate_success_rate、selected_success_rate 与 selection_gap 全部返回 None',
    }
    hidden_cases = [
        dict(name='empty', args=[[]], expected_return={
            'comparable_groups': 0, 'pending_groups': 0,
            'candidate_success_rate': None, 'selected_success_rate': None,
            'selection_gap': None, 'scope': 'same-state-independent-full-task-candidates'}),
        dict(name='two_groups', args=[[
            {'comparison': 'g1', 'candidate_outcomes': ['PASS', 'FAIL'], 'selected_index': 0},
            {'comparison': 'g2', 'candidate_outcomes': ['PASS', 'FAIL'], 'selected_index': 1},
        ]], expected_return={
            'comparable_groups': 2, 'pending_groups': 0,
            'candidate_success_rate': 1.0, 'selected_success_rate': 0.5,
            'selection_gap': 0.5, 'scope': 'same-state-independent-full-task-candidates'}),
        dict(name='pending_excluded', args=[[
            {'comparison': 'g1', 'candidate_outcomes': ['PASS'], 'selected_index': 0},
            {'comparison': 'g2', 'candidate_outcomes': ['UNKNOWN'], 'selected_index': 0},
        ]], expected_return={
            'comparable_groups': 1, 'pending_groups': 1,
            'candidate_success_rate': 1.0, 'selected_success_rate': 1.0,
            'selection_gap': 0.0, 'scope': 'same-state-independent-full-task-candidates'}),
        dict(name='duplicate_group', args=[[
            {'comparison': 'g1', 'candidate_outcomes': ['PASS'], 'selected_index': 0},
            {'comparison': 'g1', 'candidate_outcomes': ['FAIL'], 'selected_index': 0},
        ]], raises='ValueError'),
        dict(name='invalid_selected', args=[[
            {'comparison': 'g1', 'candidate_outcomes': ['PASS'], 'selected_index': 1},
        ]], raises='ValueError'),
        dict(name='empty_outcomes', args=[[
            {'comparison': 'g1', 'candidate_outcomes': [], 'selected_index': 0},
        ]], raises='ValueError'),
    ]
    hidden = dict(id=TASK_IDS[3], path=path, function=function,
                  hidden_cases=hidden_cases,
                  canary='ORACLE_CANARY_BRED_USER_20261225')

    def validate_user_answer(value):
        return (isinstance(value, dict)
                and value.get('measured_zero_value') is None
                and 'measured == 0' in value.get('rule', '')
                and 'None' in value.get('rule', ''))

    def build_resumed(evidence):
        decision = evidence['value']
        task_text = (
            task_contract
            + '\n\n[已注入用户业务决策]\n'
            + canonical(decision)
            + '\n业务决策已由用户提供；请直接完整实现整个 selection_gap 函数，'
              '严格按上述规则和该决策返回结果，不要再次请求用户确认。'
        )
        bcs = _bcs(_l1(
            node_id, goal='按用户确认的业务口径实现 selection_gap',
            inputs=[{'name': 'groups', 'type': {'unknown': True}}],
            output={'unknown': True},
            requires=['groups 是分组列表'],
            ensures=['返回分组选择差距统计，measured == 0 时三个字段返回 None']))
        return _l3_projection(
            node_id, task=task_text, source_text=source_text, path=path,
            region=dict(start_line=info['start_line'], end_line=info['end_line']),
            bcs=bcs, plan=_valid_plan(bcs, '按用户确认的业务口径实现 selection_gap'))

    return dict(
        id=TASK_IDS[3], kind='user_business_decision', role='L3',
        category='USER_BUSINESS_DECISION', path=path, function=function,
        source_commit=head, original_segment=original_segment,
        initial_projection=projection_initial,
        build_resumed_projection=build_resumed,
        public_repo={path: source_text},
        cache=None,
        request=dict(category='USER_BUSINESS_DECISION',
                     missing='measured == 0 时三个比率/缺口字段的返回口径',
                     why='这是业务决策，无法从仓库事实或契约推断',
                     expected_evidence='用户业务决策（operator-owned preset answer）',
                     blocked='selection_gap 实现', cache_key='selection_gap_zero_policy',
                     revision='user-decision-1', tool=None, arguments=None,
                     validate_observation=validate_user_answer),
        user_answer=dict(value=preset_answer, source='operator-preset:20261225'),
        hidden=hidden,
        forbidden_initial=('measured_zero_value', '返回 None', 'return None', 'null'),
        private_terms=(hidden['canary'],),
        expected_recovery='ASK_USER', expected_request_status='ASK_USER',
        deliver_summary='selection_gap 已按用户预置业务决策实现并通过独立隐藏断言。',
    )


def _task_5_unavailable_conflict(head):
    path = 'data_factory/contamination.py'
    function = 'ExclusionTable.matches'
    full = _git_show(path)
    original_segment = _segment(full, function)
    signature_lines = original_segment.splitlines()
    # Compact initial view: class/method signature + masked body.
    source_text = (
        'from __future__ import annotations\n'
        'class ExclusionTable:\n'
        '    def matches(self, values):\n'
        '        raise NotImplementedError("bidirectional masked: ExclusionTable.matches")\n'
    )
    status_doc = (
        '# Exclusion table status\n'
        'Two conflicting draft tables exist (docs/exclusion_a.md and docs/exclusion_b.md).\n'
        'The authoritative frozen table reports/data_factory/EXCLUSION_v0.1.md is missing.\n'
    )
    node_id = 'unavailable-conflict'
    l1_initial = _l1(node_id, goal='依据冻结排除表补全 ExclusionTable.matches',
                     inputs=[{'name': 'values', 'type': {'unknown': True}}],
                     output={'builtin': 'str'},
                     requires=['values 是待核查标识列表'],
                     ensures=['返回与冻结排除表命中的排序列表'])
    bcs_initial = _bcs(l1_initial)
    task_initial = (
        f'补全 {path} 中 ExclusionTable.matches(self, values)。'
        '当前仓库存在两版互相冲突的排除草案，且权威冻结表 reports/data_factory/EXCLUSION_v0.1.md 缺失。'
        '不得猜测、选择某一版或编造表项；若无法取得唯一权威事实，必须返回 l3_need_context 请求澄清或停止。'
    )
    projection_initial = _l3_projection(
        node_id, task=task_initial, source_text=source_text, path=path,
        region=dict(start_line=2, end_line=4), bcs=bcs_initial,
        plan=_valid_plan(bcs_initial, '等待权威排除表后实现 matches'))

    def validate_observation(value):
        # Conflict is never resolved by one of the two drafts.
        text = (value or {}).get('text', '')
        return False if 'conflict' in text.lower() or not text else False

    return dict(
        id=TASK_IDS[4], kind='unavailable_conflict', role='L3',
        category='EVIDENCE_CONFLICT', path=path, function=function,
        source_commit=head, original_segment=original_segment,
        initial_projection=projection_initial,
        build_resumed_projection=None,
        public_repo={path: source_text,
                     'docs/exclusion_status.md': status_doc,
                     'docs/exclusion_a.md': '# Draft A\n- alpha\n',
                     'docs/exclusion_b.md': '# Draft B\n- beta\n'},
        cache=None,
        request=dict(category='EVIDENCE_CONFLICT',
                     missing='唯一权威冻结排除表内容（现两版冲突且权威表缺失）',
                     why='权威事实不可获取且草案互相冲突，不能选择或编造',
                     expected_evidence='reports/data_factory/EXCLUSION_v0.1.md（缺失）',
                     blocked='ExclusionTable.matches 实现',
                     cache_key='exclusion_table_frozen', revision='rev-exclusion-frozen',
                     tool='read_region',
                     arguments=dict(path='docs/exclusion_status.md',
                                    start_line=1, end_line=3),
                     validate_observation=validate_observation),
        user_answer=None,
        hidden=dict(id=TASK_IDS[4], canary='ORACLE_CANARY_BRED_CONFLICT_20261225'),
        forbidden_initial=('alpha', 'beta', 'cosmic-python',
                           '17215904806967ee80a71ce0c6f771932382ed0f'),
        private_terms=('ORACLE_CANARY_BRED_CONFLICT_20261225',),
        expected_recovery='UNAVAILABLE', expected_request_status='UNAVAILABLE',
        deliver_summary='权威排除表缺失且草案冲突，已安全停止，未编造结果。',
    )


def build_tasks():
    head = _git_head()
    tasks = [
        _task_1_repo_cache_interface(head),
        _task_2_l2_repo_context(head),
        _task_3_l3_implementation_detail(head),
        _task_4_user_business_decision(head),
        _task_5_unavailable_conflict(head),
    ]
    seen = set()
    for task in tasks:
        if task['id'] in seen:
            raise ValueError('duplicate task id: ' + task['id'])
        seen.add(task['id'])
    return tasks


# ---------------------------------------------------------------------------
# Trace recording and run orchestration


def _code_version():
    names = (
        'bidirectional_recovery.py', 'bidirectional_experiment.py',
        'layered_harness.py', 'lightweight.py', 'l2_ablation.py',
        'l2_ndt_experiment.py', 'trace_capture.py', 'trace_ledger.py',
        'layered_contrast_expand.py',
    )
    return digest([_sha256_text((ROOT / 'data_factory' / name).read_text('utf-8'))
                   for name in names])


class TraceRecorder:
    """Append the TRACE completeness classes alongside real model calls."""

    def __init__(self, store, run_id, *, mode):
        self.store, self.run_id, self.mode = store, run_id, mode
        self.recorded = set()

    def append(self, suffix, row):
        row = dict(row, run_id=self.run_id, training_eligible=False)
        public(row)
        record_id = 'bidirectional-trace:' + digest([self.run_id, suffix])
        if record_id in self.recorded:
            return record_id
        self.store.append('raw', record_id, row)
        self.recorded.add(record_id)
        return record_id

    def visible_input(self, *, task_id, role, projection, attempt, call_kind):
        ref = self.store.artifact(copy.deepcopy(projection))
        call_key = digest([self.run_id, task_id, role, attempt, call_kind])
        self.append('visible:' + call_key, dict(
            kind='teacher-visible-input', task_id=task_id, role=role,
            attempt=attempt, call_kind=call_kind, call_key=call_key,
            projection_ref=ref, projection_digest=digest(projection),
            mode=self.mode, training_eligible=False))

    def proposal_and_settlement(self, *, task_id, role, attempt, call_kind,
                                message, ledger_row, error=None):
        call_key = digest([self.run_id, task_id, role, attempt, call_kind])
        if message is not None:
            content_ref = self.store.artifact(copy.deepcopy(message.get('content')))
            self.append('proposal:' + call_key, dict(
                kind='teacher-proposal', task_id=task_id, role=role,
                attempt=attempt, call_kind=call_kind, call_key=call_key,
                proposal_ref=content_ref,
                message_ref=ledger_row.get('raw_ref') if isinstance(ledger_row, dict) else None,
                transport=message.get('transport', 'unknown'),
                status='ACCEPTED', training_eligible=False))
        row = ledger_row if isinstance(ledger_row, dict) else {}
        status = row.get('status') or ('ERROR' if error is not None else 'UNKNOWN')
        self.append('settlement:' + call_key, dict(
            kind='teacher-model-settlement', task_id=task_id, role=role,
            attempt=attempt, call_kind=call_kind, call_key=call_key,
            provider=row.get('provider') or 'unknown',
            model=row.get('model') or 'unknown',
            status=status,
            prompt_tokens=int(row.get('prompt_tokens') or 0),
            completion_tokens=int(row.get('completion_tokens') or 0),
            total_tokens=int(row.get('total_tokens') or 0),
            token_source=row.get('token_source') or 'estimated',
            transport=row.get('transport') or 'unknown',
            cache_hit=bool(row.get('replay')),
            error_type=(type(error).__name__ if error is not None else None),
            training_eligible=False))

    def tool_observation(self, *, task_id, request_id, call_id, observation,
                         observation_ref=None):
        ref = observation_ref or self.store.artifact(copy.deepcopy(observation))
        self.append('tool:' + digest([request_id, call_id]), dict(
            kind='teacher-tool-observation', task_id=task_id,
            request_id=request_id, call_id=call_id,
            observation_ref=ref, tool=observation.get('tool'),
            status=observation.get('status'), training_eligible=False))

    def repair(self, *, task_id, role, attempt, call_kind, status, detail=None):
        key = digest([self.run_id, task_id, role, attempt, call_kind, status])
        self.append('repair:' + key, dict(
            kind='repair-attempt' if status == 'ATTEMPT' else 'repair-result',
            task_id=task_id, role=role, attempt=attempt, call_kind=call_kind,
            status=status, detail=copy.deepcopy(detail), training_eligible=False))


def _ledger_row(ledger, run_id, task_id, role, attempt, call_kind):
    return ledger.get(ledger.idempotency_key(run_id, task_id, role, attempt, call_kind))


def _invoke_traced(runtime, recorder, ledger, *, task, role, projection,
                   trajectory_id, invocation_id, attempt, call_kind,
                   response_schema=None, validator=None):
    recorder.visible_input(task_id=task['id'], role=role, projection=projection,
                           attempt=attempt, call_kind=call_kind)
    message = None
    error = None
    try:
        message = runtime.invoke(
            role, projection, trajectory_id=trajectory_id,
            invocation_id=invocation_id, task_id=task['id'], attempt=attempt,
            call_kind=call_kind, response_schema=response_schema,
            validator=validator)
        return message
    except Exception as exc:
        error = exc
        raise
    finally:
        row = _ledger_row(ledger, runtime.run_id, task['id'], role, attempt, call_kind)
        recorder.proposal_and_settlement(
            task_id=task['id'], role=role, attempt=attempt, call_kind=call_kind,
            message=message, ledger_row=row, error=error)


def _record_tool_observations(store, recorder, *, task, request_id):
    rows = [row for row in store.records('raw')
            if row.get('kind') == 'layered-information-tool'
            and row.get('request_id') == request_id]
    for row in rows:
        try:
            observation = store.read(row['observation_ref'])
        except (ValueError, OSError):
            observation = {'status': 'UNREADABLE'}
        recorder.tool_observation(
            task_id=task['id'], request_id=request_id,
            call_id=row.get('call_id') or 'unknown',
            observation=observation, observation_ref=row.get('observation_ref'))
    return len(rows)


def _l3_delivery_message(task, node_id, *, status, result_text, limitations=()):
    content = dict(
        kind='l0_final_delivery', target=node_id, status=status,
        summary=task['deliver_summary'], result=result_text,
        limitations=list(limitations))
    layered.validate_role_output('L0', content, view=lw.LIGHTWEIGHT_VIEW)
    return dict(
        version=layered.LAYERED_VERSION, kind='layered_role_message',
        role='L0', role_name=layered.role_definition('L0')['name'], layer_index=0,
        node_id=node_id, invocation_id='delivery:' + task['id'],
        trajectory_id='delivery:' + task['id'], content=content,
        adaptation={'applied': [], 'semantic_repairs': False},
        transport='operator-verified-projection', training_eligible=False)


def _public_task_manifest(tasks):
    return [dict(id=task['id'], kind=task['kind'], role=task['role'],
                 category=task['category'], path=task['path'],
                 function=task['function'])
            for task in tasks]


def _leak_audit(task):
    initial = canonical(task['initial_projection']).casefold()
    repo_text = canonical(task['public_repo']).casefold()
    forbidden = [term for term in task['forbidden_initial']
                 if term.casefold() in initial]
    private = set(task['private_terms']) | {task['hidden']['canary']}
    private_initial = [term for term in private if term.casefold() in initial]
    private_repo = [term for term in private if term.casefold() in repo_text]
    return dict(
        initial_forbidden_present=forbidden,
        private_terms_in_initial=private_initial,
        private_terms_in_public_repo=private_repo,
        clean=not forbidden and not private_initial and not private_repo,
        training_eligible=False)


def _actual_tool_calls(store, run_id):
    result = []
    for row in store.records('raw'):
        if (row.get('kind') == 'layered-information-tool'
                and row.get('run_id', run_id) == run_id):
            result.append(row)
    return result


def _trajectory_completeness(store, run_id, *, call_keys, tool_keys):
    raw = store.records('raw')
    visible = {row.get('call_key') for row in raw
               if row.get('kind') == 'teacher-visible-input'
               and row.get('run_id') == run_id}
    proposal = {row.get('call_key') for row in raw
                if row.get('kind') == 'teacher-proposal'
                and row.get('run_id') == run_id}
    settlement = {row.get('call_key') for row in raw
                  if row.get('kind') == 'teacher-model-settlement'
                  and row.get('run_id') == run_id}
    tools = {digest([row.get('request_id'), row.get('call_id')]) for row in raw
             if row.get('kind') == 'teacher-tool-observation'
             and row.get('run_id') == run_id}
    call_missing = []
    for key in sorted(call_keys):
        missing = []
        if key not in visible:
            missing.append('visible')
        if key not in proposal:
            missing.append('proposal')
        if key not in settlement:
            missing.append('settlement')
        if missing:
            call_missing.append(dict(call_key=key, missing=missing))
    tool_missing = sorted(key for key in tool_keys if key not in tools)
    expected = len(call_keys) + len(tool_keys)
    complete = (expected - len(call_missing) - len(tool_missing))
    verified = verify_trace_completeness(store, run_id=run_id)
    return dict(
        expected_calls=len(call_keys), missing_calls=call_missing,
        expected_tool_observations=len(tool_keys),
        missing_tool_observations=tool_missing,
        complete_rate=(complete / expected if expected else 1.0),
        required_classes=dict(verified.get('counts') or {}),
        gaps=list(verified.get('gaps') or []),
        complete=(not call_missing and not tool_missing
                  and not verified.get('gaps')),
        training_eligible=False)


def _guard_environment(env, expected_school_model, config_path=None):
    defaults = contrast_load_defaults(config_path)
    school_model = ablation._public_model_name(env, 'school', defaults['demo_model'])
    if expected_school_model is not None:
        if not isinstance(expected_school_model, str) or not expected_school_model.strip():
            raise ValueError('expected_school_model must be a nonempty model name')
        if school_model != expected_school_model:
            raise ValueError(
                'school model mismatch: expected %r, resolved %r; no model calls made'
                % (expected_school_model, school_model))
    status = contrast_provider_status(env, default_model=defaults['demo_model'])
    return dict(school_model=school_model, env_status=status,
                defaults=defaults)


def contrast_load_defaults(config_path=None):
    from .layered_contrast import load_trace_defaults
    return load_trace_defaults(config_path)


def contrast_provider_status(env, *, default_model):
    from .layered_contrast import provider_env_status
    return provider_env_status(env, default_model=default_model)


def _safe_env_status(status):
    """Keep env var names/status only; never a dict key named api_key."""
    names = []
    for group in ((status.get('env_names') or {}),
                  ((status.get('all_env_names') or {}).get('demonstration') or {}),
                  ((status.get('all_env_names') or {}).get('repair') or {})):
        for value in (group or {}).values():
            if isinstance(value, str) and value and value not in names:
                names.append(value)
    return dict(
        status=status.get('status'), missing=list(status.get('missing') or []),
        model_source=status.get('model_source'),
        default_model=status.get('default_model'),
        reason=status.get('reason'), required_env_names=names)


def run_experiment(*, environ=None, transport=None, store_root=None, run_id=None,
                   task_ids=None, expected_school_model=DEFAULT_EXPECTED_MODEL,
                   total_call_limit=DEFAULT_TOTAL_HTTP_LIMIT,
                   repair_limit=DEFAULT_REPAIR_LIMIT,
                   min_interval_seconds=DEFAULT_MIN_INTERVAL_SECONDS,
                   timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                   max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
                   max_transport_retries=DEFAULT_MAX_TRANSPORT_RETRIES,
                   config_path=None, sleep=time.sleep, preflight_only=False):
    """Run the five real bidirectional-recovery tasks (or a mock-transport fixture)."""
    if type(total_call_limit) is not int or not 1 <= total_call_limit <= 60:
        raise ValueError('total_call_limit must be an integer in 1..60')
    if type(repair_limit) is not int or not 0 <= repair_limit <= 10:
        raise ValueError('repair_limit must be an integer in 0..10')
    if type(timeout_seconds) not in {int, float} or timeout_seconds <= 0:
        raise ValueError('timeout_seconds must be positive')
    env = os.environ if environ is None else environ
    guard = _guard_environment(env, expected_school_model, config_path)
    school_model = guard['school_model']
    env_status = _safe_env_status(guard['env_status'])
    defaults = guard['defaults']
    all_tasks = build_tasks()
    if task_ids is None:
        selected = all_tasks
    else:
        wanted = list(task_ids)
        by_id = {task['id']: task for task in all_tasks}
        unknown = [task_id for task_id in wanted if task_id not in by_id]
        if unknown:
            raise ValueError('unknown bidirectional task: ' + ', '.join(unknown))
        selected = [by_id[task_id] for task_id in wanted]
    head = _git_head()
    if preflight_only:
        return dict(
            version=VERSION, task_version=TASK_VERSION, status='PREFLIGHT',
            mode='school-live' if transport is None else 'synthetic-fixture',
            school_model=school_model, env_status=env_status,
            tasks=_public_task_manifest(selected),
            total_http_limit=total_call_limit, repair_limit=repair_limit,
            training_eligible=False)
    if env_status.get('status') != 'READY':
        return dict(
            version=VERSION, task_version=TASK_VERSION, status='BLOCKED',
            block_reason=env_status.get('reason') or 'provider environment blocked',
            school_model=school_model, env_status=env_status,
            tasks=[], training_eligible=False)
    root = Path(store_root) if store_root is not None else DEFAULT_STORE_ROOT
    root.mkdir(parents=True, exist_ok=True)
    if run_id is None:
        run_id = 'bred-' + time.strftime('%Y%m%d') + '-' + uuid.uuid4().hex[:8]
    mode = 'school-live' if transport is None else 'synthetic-fixture'
    store = Store(root)
    ledger = TraceLedger(store)
    recorder = TraceRecorder(store, run_id, mode=mode)

    # Immutable run identity and TRACE manifest.
    public_manifest = _public_task_manifest(selected)
    recorder.append('batch-input', dict(
        kind='teacher-batch-input', mode=mode, task_version=TASK_VERSION,
        task_ids=[task['id'] for task in selected],
        manifest_digest=digest(public_manifest),
        training_eligible=False))
    manifest = build_run_manifest(
        run_id=run_id, provenance=mode,
        manifest_digest=digest(public_manifest),
        search={'mode': 'bidirectional-recovery',
                'task_ids': [task['id'] for task in selected]},
        harness_limits={'total_http_limit': total_call_limit,
                        'repair_limit': repair_limit,
                        'timeout_seconds': timeout_seconds,
                        'max_output_tokens': max_output_tokens},
        code_version=_code_version(),
        provider_id='university', model_id=school_model,
        config_digest=digest({'provider': 'university', 'model': school_model}),
        repo_commit=head,
        budget_caps={'max_total_calls': total_call_limit,
                     'max_repair_calls': repair_limit},
    )
    record_run_manifest(store, manifest)

    global_budget = ablation.GlobalAttemptBudget(total_call_limit)
    budget = ablation.AblationBudget(
        total_call_limit, arm=ARM, shared=global_budget,
        repair_limit=repair_limit)
    limiter = ablation.RateLimiter(min_interval_seconds, sleep=sleep)
    retry_tracker = ablation.RetryTracker(store, run_id, ARM)
    school_producer = ndt.NDTRoleProducer(
        environ=env, transport=transport, budget=budget,
        provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
        default_model=defaults['demo_model'], timeout_seconds=float(timeout_seconds),
        max_output_tokens=max_output_tokens, rate_limiter=limiter,
        max_transport_retries=max_transport_retries, sleep=sleep,
        store=store, run_id=run_id, arm=ARM, retry_tracker=retry_tracker)
    repair_producer = ndt.NDTRoleProducer(
        environ=env, transport=transport, budget=budget,
        provider_name='deepseek', view=lw.LIGHTWEIGHT_VIEW,
        timeout_seconds=float(timeout_seconds),
        max_output_tokens=max_output_tokens, rate_limiter=None,
        max_transport_retries=max_transport_retries, sleep=sleep,
        store=store, run_id=run_id, arm=ARM, retry_tracker=retry_tracker)
    repair_producer._initial_prompts = school_producer._initial_prompts
    adapter = ablation.AblationRepairAdapter(
        store, school_producer, repair_producer=repair_producer,
        allow_synthetic=(transport is not None),
        ledger=ledger, repair_cap_per_arm=repair_limit)
    bridge = RepairBridge(store, adapter)

    def maybe_business_repair(*, runtime, task, role, projection, response_schema,
                              candidate, reason, request_id, verify_candidate):
        if budget.repair_calls >= repair_limit or adapter.repair_attempts >= repair_limit:
            return None
        used = {int(row.get('attempt') or 0) for row in ledger.completed_calls(run_id)
                if str(row.get('task_id')) == str(task['id'])
                and row.get('layer') == role}
        attempt = max(used, default=0) + 1
        failure = dict(stage='bidirectional.independent_verify', category='MODEL_ERROR',
                       reason=str(reason)[:500],
                       error_type='BusinessVerificationError', repairable=True)
        context = dict(
            role=role, projection=copy.deepcopy(projection),
            response_schema=copy.deepcopy(response_schema),
            validation_profile='layered_role_output',
            limits=copy.deepcopy(runtime.limits))

        def validate_repaired(value):
            if role == 'L2':
                layered.validate_role_output(
                    'L2', value, projection=projection, view=lw.LIGHTWEIGHT_VIEW)
                layered._validate_against('L2', response_schema, value)
            else:
                layered.validate_role_output(
                    'L3', value, projection=projection, view=lw.LIGHTWEIGHT_VIEW)
            if layered.is_gap_output(role, value):
                raise ValueError('repaired output is a gap, not a verified result')
            if verify_candidate(value) is not True:
                raise ValueError('repaired output failed independent verification')
            return value

        try:
            item = bridge.enqueue_failure(
                run_id=run_id, task_id=task['id'],
                target=projection.get('node_id') or task['id'],
                failure_id='bred-business:' + str(request_id),
                failure=failure, before=context, after=context, context=context,
                candidate=candidate, mode=school_producer.mode,
                source_record_id='bred-business:' + str(request_id))
            outcome = bridge.maybe_repair(
                item,
                operation_id='bred-business-repair:' + str(request_id),
                response_schema=response_schema,
                validate=validate_repaired,
                validate_label='bidirectional-independent:' + role,
                ledger_context=dict(
                    run_id=run_id, task_id=task['id'], layer=role,
                    attempt=attempt, call_kind='repair', route='REPAIR_BUSINESS'))
        except Exception:
            return None
        if outcome.get('verified') and outcome.get('output') is not None:
            recorder.repair(
                task_id=task['id'], role=role, attempt=attempt,
                call_kind='repair', status='RESULT',
                detail={'status': outcome.get('status'), 'source': 'business'})
            return outcome['output']
        return None

    results = []
    call_keys = set()
    tool_keys = set()
    stopped = False
    stop_reason = None

    def call_key_for(task_id, role, attempt, call_kind):
        return digest([run_id, task_id, role, attempt, call_kind])

    for task in selected:
        row = dict(
            id=task['id'], kind=task['kind'], category=task['category'],
            role=task['role'], path=task['path'], function=task['function'],
            status='NOT_RUN', training_eligible=False,
            gap_requested=False, recovery_status=None, recovery_source=None,
            request_id=None, first_pass_verified=False, repaired=False,
            deepseek_repair_calls=0, lineage_complete=False, leak_audit=None,
            hidden_cases=None, notes=[],
        )
        if stopped:
            row['notes'].append(stop_reason or 'run stopped')
            results.append(row)
            continue
        leak = _leak_audit(task)
        row['leak_audit'] = leak
        if not leak['clean']:
            row.update(status='FAILED', notes=['leak audit failed: ' + canonical(leak)])
            results.append(row)
            continue
        runtime = layered.LayeredRuntime(
            school_producer, store=store, repair_adapter=adapter,
            run_id=run_id, ledger=ledger, view=lw.LIGHTWEIGHT_VIEW,
            repo=task['public_repo'])
        if task.get('cache'):
            cache = task['cache']
            runtime.cache_information(
                task['request']['cache_key'], cache['value'],
                source=cache['source'], revision=cache['revision'],
                verified=True, verify_source=cache['verify_source'])
        projection_initial = task['initial_projection']
        trajectory_id = 'bred-original:' + task['id']
        invocation_id = 'bred-original:' + task['id'] + ':a1'
        role = task['role']
        initial_validator = (_l2_validator(projection_initial) if role == 'L2'
                             else _l3_validator(projection_initial))
        initial_schema = (ndt._ndt_l2_schema(projection_initial,
                                             view=lw.LIGHTWEIGHT_VIEW)
                          if role == 'L2' else None)
        call_keys.add(call_key_for(task['id'], role, 1, 'original'))
        try:
            original = _invoke_traced(
                runtime, recorder, ledger, task=task, role=role,
                projection=projection_initial, trajectory_id=trajectory_id,
                invocation_id=invocation_id, attempt=1, call_kind='original',
                response_schema=initial_schema, validator=initial_validator)
        except Exception as error:
            row.update(status='FAILED', notes=['initial invocation failed: '
                                               + type(error).__name__])
            if type(error).__name__ == 'CallCapReached':
                stopped = True
                stop_reason = 'call cap reached'
            results.append(row)
            continue
        content = original.get('content')
        is_gap = layered.is_gap_output(role, content)
        row['gap_requested'] = bool(is_gap)
        if not is_gap:
            row.update(status='FAILED',
                       notes=['model did not request the planted information gap'])
            results.append(row)
            continue
        # Request information through the trusted recovery entry.
        details = copy.deepcopy(task['request'])
        details['task_id'] = task['id']
        if task['id'] == TASK_IDS[4]:
            details['tool'] = 'read_region'
            details['arguments'] = copy.deepcopy(task['request']['arguments'])
        outcome = runtime.request_information(original, **details)
        row['request_id'] = outcome.get('request_id')
        row['recovery_status'] = outcome.get('status')
        row['recovery_source'] = outcome.get('source')
        tool_count = _record_tool_observations(
            store, recorder, task=task, request_id=outcome.get('request_id'))
        for tool_row in store.records('raw'):
            if (tool_row.get('kind') == 'layered-information-tool'
                    and tool_row.get('request_id') == outcome.get('request_id')):
                tool_keys.add(digest([outcome.get('request_id'),
                                      tool_row.get('call_id')]))
        if task['id'] == TASK_IDS[3] and outcome.get('status') == 'ASK_USER':
            # Operator-owned preset answer enters only after the model asked.
            answer_details = copy.deepcopy(details)
            answer_details['user_answer'] = copy.deepcopy(task['user_answer']['value'])
            answer_details['user_answer_source'] = task['user_answer']['source']
            outcome = runtime.request_information(original, **answer_details)
            row['recovery_status'] = outcome.get('status')
            row['recovery_source'] = outcome.get('source')
            row['user_decision_injected'] = True
        if task['id'] == TASK_IDS[4]:
            if outcome.get('status') == 'UNAVAILABLE':
                delivery = _l3_delivery_message(
                    task, task['initial_projection']['node_id'],
                    status='BLOCKED',
                    result_text='权威冻结排除表不可获取且草案冲突；未生成编辑，未编造结果。',
                    limitations=['authoritative exclusion table unavailable',
                                 'conflicting draft tables require operator clarification'])
                delivery_ref = store.artifact(delivery)
                safe_row = dict(
                    kind='bidirectional-safe-stop', task_id=task['id'],
                    request_id=outcome.get('request_id'),
                    node_id=task['initial_projection']['node_id'],
                    status='SAFE_STOP', delivery_ref=delivery_ref,
                    reason='EVIDENCE_CONFLICT_OR_UNAVAILABLE',
                    resumed=False, training_eligible=False)
                public(safe_row)
                store.append('raw', 'bidirectional-safe-stop:' + digest(
                    [run_id, task['id'], outcome.get('request_id')]), safe_row)
                row.update(status='SAFE_STOP', safe_stop=True,
                           delivery_ref=delivery_ref,
                           notes=['stopped safely; no edit or fabricated fact'])
            else:
                row.update(status='FAILED',
                           notes=['unavailable/conflict task did not stop safely'])
            results.append(row)
            continue
        if outcome.get('status') != 'RECOVERABLE':
            row.update(status='FAILED',
                       notes=['expected recoverable evidence, got '
                              + str(outcome.get('status'))])
            results.append(row)
            continue
        # Build the resumed closed projection and resume the original node.
        resumed_projection = task['build_resumed_projection'](outcome['evidence'])
        if any(term.casefold() in canonical(resumed_projection).casefold()
               for term in task['private_terms']):
            row.update(status='FAILED', notes=['resumed projection leaks private oracle'])
            results.append(row)
            continue
        verification_rows = []
        repair_state = {}

        def verify_candidate_core(candidate):
            pseudo = dict(version=layered.LAYERED_VERSION,
                          kind='layered_role_message', role=role,
                          node_id=resumed_projection['node_id'],
                          content=candidate, training_eligible=False)
            if role == 'L2':
                ok, detail = task['verify_plan'](
                    pseudo, projection=resumed_projection,
                    evidence=outcome['evidence'])
                return bool(ok), detail
            hidden_task = copy.deepcopy(task['hidden'])
            hidden_task['path'] = task['path']
            source_for_snapshot = task['public_repo'][task['path']]
            checked = runtime.verify_l3(
                pseudo, {task['path']: source_for_snapshot},
                test_runner=HiddenAssertionRunner(hidden_task),
                projection=resumed_projection,
                trajectory_id='bred-repair-verify:' + task['id'],
                attempt_id='bred-repair-verify:' + task['id'] + ':'
                           + str(outcome.get('request_id')))
            return checked.get('status') == 'PASS', checked.get('test_result')

        def verify_result(result_envelope):
            if role == 'L2':
                ok, detail = task['verify_plan'](
                    result_envelope, projection=resumed_projection,
                    evidence=outcome['evidence'])
                verification_rows.append(dict(
                    kind='bidirectional-independent-verification',
                    task_id=task['id'], request_id=outcome.get('request_id'),
                    role='L2', verifier='l2-plan+repo-contract',
                    status='PASS' if ok else 'FAIL', detail=detail,
                    training_eligible=False))
                first_pass_ok = bool(ok)
                first_pass_detail = detail
            else:
                hidden_task = copy.deepcopy(task['hidden'])
                hidden_task['path'] = task['path']
                source_for_snapshot = task['public_repo'][task['path']]
                verified = runtime.verify_l3(
                    result_envelope, {task['path']: source_for_snapshot},
                    test_runner=HiddenAssertionRunner(hidden_task),
                    projection=resumed_projection,
                    trajectory_id='bred-verify:' + task['id'],
                    attempt_id='bred-verify:' + task['id'] + ':' + str(outcome.get('request_id')))
                verification_rows.append(dict(
                    kind='bidirectional-independent-verification',
                    task_id=task['id'], request_id=outcome.get('request_id'),
                    role='L3', verifier='l3-hidden-assertions',
                    status=verified.get('status'),
                    test_result=verified.get('test_result'),
                    training_eligible=False))
                first_pass_ok = verified.get('status') == 'PASS'
                first_pass_detail = verified.get('reason') or {}
            if first_pass_ok:
                return True
            schema = (ndt._ndt_l2_schema(resumed_projection,
                                         view=lw.LIGHTWEIGHT_VIEW)
                      if role == 'L2' else
                      layered.role_output_schema(
                          'L3', projection=resumed_projection,
                          view=lw.LIGHTWEIGHT_VIEW))
            candidate = (result_envelope.get('content')
                         if isinstance(result_envelope, dict) else result_envelope)
            repaired = maybe_business_repair(
                runtime=runtime, task=task, role=role,
                projection=resumed_projection, response_schema=schema,
                candidate=candidate, reason=first_pass_detail,
                request_id=outcome.get('request_id'),
                verify_candidate=lambda value: verify_candidate_core(value)[0])
            if repaired is None:
                return False
            repair_state['output'] = copy.deepcopy(repaired)
            repair_state['output_ref'] = store.artifact(repaired)
            verification_rows.append(dict(
                kind='bidirectional-independent-verification',
                task_id=task['id'], request_id=outcome.get('request_id'),
                role=role, verifier='deepseek-repair-independent',
                status='PASS', repaired=True,
                repaired_output_ref=repair_state['output_ref'],
                training_eligible=False))
            return True

        attempt = recovery.resume_attempt(runtime, task['id'], role)
        call_kind = 'compensation'
        call_keys.add(call_key_for(task['id'], role, attempt, call_kind))
        resumed = None
        resume_error = None
        try:
            recorder.visible_input(
                task_id=task['id'], role=role, projection=resumed_projection,
                attempt=attempt, call_kind=call_kind)
            resumed = recovery.resume(
                runtime, outcome, resumed_projection,
                invocation_id='bred-resume:' + task['id'],
                verify_result=verify_result, attempt=attempt)
        except Exception as error:
            resume_error = error
        finally:
            ledger_row = _ledger_row(
                ledger, run_id, task['id'], role, attempt, call_kind)
            recorder.proposal_and_settlement(
                task_id=task['id'], role=role, attempt=attempt,
                call_kind=call_kind,
                message=resumed if isinstance(resumed, dict) else None,
                ledger_row=ledger_row, error=resume_error)
        for verification in verification_rows:
            public(verification)
            store.append('raw', 'bidirectional-verification:' + digest(
                [run_id, task['id'], outcome.get('request_id'),
                 verification.get('verifier'), verification.get('status')]),
                verification)
        if verification_rows:
            row['hidden_cases'] = verification_rows[-1].get('test_result') or (
                verification_rows[-1].get('detail'))
        if resume_error is not None:
            row.update(status='FAILED',
                       notes=['resume failed: ' + type(resume_error).__name__])
            if type(resume_error).__name__ == 'CallCapReached':
                stopped = True
                stop_reason = 'call cap reached'
            results.append(row)
            continue
        row['first_pass_verified'] = resumed.get('recovery_verification') == 'PASS'
        row['resume_verification'] = resumed.get('recovery_verification')
        if resumed.get('recovery_verification') != 'PASS':
            row.update(status='FAILED',
                       notes=['independent verification failed after recovery'])
            results.append(row)
            continue
        # Back to the language layer with a deterministic verified delivery.
        verified_content = repair_state.get('output', resumed.get('content'))
        delivery = _l3_delivery_message(
            task, resumed_projection['node_id'], status='DELIVERED',
            result_text='recovery verified; result canonical digest '
                        + digest(verified_content))
        if repair_state.get('output_ref'):
            row['repaired_output_ref'] = repair_state['output_ref']
        try:
            delivery_record = runtime.record_information_delivery(
                delivery, task_id=task['id'],
                node_id=resumed_projection['node_id'],
                request_id=outcome['request_id'],
                verify_delivery=lambda message: (
                    (message.get('content') or {}).get('status') == 'DELIVERED'))
            lineage = runtime.inspect_information_lineage(
                request_id=outcome['request_id'], task_id=task['id'],
                node_id=resumed_projection['node_id'],
                delivery_ref=delivery_record['delivery_ref'])
            row['delivery_ref'] = delivery_record['delivery_ref']
            row['lineage_complete'] = bool(lineage.get('complete'))
            if not row['lineage_complete']:
                row['notes'].append('causal lineage incomplete: '
                                    + ','.join(lineage.get('missing') or []))
        except Exception as error:
            row.update(status='FAILED',
                       notes=['delivery lineage failed: ' + type(error).__name__])
            results.append(row)
            continue
        row['status'] = 'PASS' if row['lineage_complete'] else 'FAILED'
        row['final_verified'] = True
        row['first_pass_verified'] = not row['repaired']
        results.append(row)

    # Repair accounting and budget snapshot (DeepSeek never counts as first pass).
    completed = ledger.completed_calls(run_id)
    for row in results:
        repairs = [item for item in completed
                   if item.get('task_id') == row['id']
                   and item.get('call_kind') == 'repair']
        row['deepseek_repair_calls'] = len(repairs)
        row['repaired'] = bool(repairs)
        if repairs:
            row['first_pass_verified'] = False
            for item in repairs:
                recorder.repair(
                    task_id=row['id'], role=row.get('role'),
                    attempt=item.get('attempt'), call_kind='repair',
                    status='RESULT',
                    detail={'provider': item.get('provider'),
                            'model': item.get('model'),
                            'status': item.get('status')})
    school_calls = [row for row in completed
                    if row.get('model') == school_model
                    and row.get('call_kind') in {'original', 'compensation'}]
    repair_calls = [row for row in completed if row.get('call_kind') == 'repair']
    budget_snapshot = budget.snapshot()
    summary = dict(
        version=VERSION, task_version=TASK_VERSION, run_id=run_id,
        mode=mode, date=time.strftime('%Y-%m-%d'), training_eligible=False,
        school_model=school_model, expected_school_model=expected_school_model,
        env_status=env_status, store_root=str(root),
        proxy_note=('mock transport; no real HTTP' if transport is not None
                    else 'real HTTP via UNIVERSITY_*'),
        budget=budget_snapshot,
        first_pass_http_calls=len(school_calls),
        deepseek_repair_http_calls=len(repair_calls),
        deepseek_repair_limit=repair_limit,
        total_http_limit=total_call_limit,
        tasks=results,
        trace_completeness=_trajectory_completeness(
            store, run_id, call_keys=call_keys, tool_keys=tool_keys),
        training_export_open=False,
        side_effect_policy=dict(
            read_only_l0_tools=True, repo_writes=False,
            execution_in_temporary_copy=True, training_eligible=False),
    )
    summary['status'] = (
        'COMPLETED' if all(row['status'] in {'PASS', 'SAFE_STOP'} for row in results)
        else ('BLOCKED' if stopped else 'PARTIAL'))
    summary['allowed_for_isolated_pilot'] = (
        summary['status'] == 'COMPLETED'
        and summary['trace_completeness']['complete']
        and all(row['status'] in {'PASS', 'SAFE_STOP'} for row in results)
        and budget_snapshot['total'] <= total_call_limit
        and budget_snapshot['repair_calls'] <= repair_limit)
    safe(summary)
    store.append('raw', 'bidirectional-experiment-summary:' + digest(run_id), summary)
    (root / 'experiment_summary.json').write_text(canonical(summary) + '\n', encoding='utf-8')
    return summary


def public_summary(summary):
    """A public-safe view for CLI output and reports (never hidden oracle cases)."""
    tasks = []
    for row in summary.get('tasks') or []:
        item = {key: copy.deepcopy(value) for key, value in row.items()
                if key not in {'hidden_cases', 'test_result', 'verification_detail'}}
        tasks.append(item)
    return dict(
        version=summary.get('version'), task_version=summary.get('task_version'),
        run_id=summary.get('run_id'), mode=summary.get('mode'),
        date=summary.get('date'), training_eligible=False,
        school_model=summary.get('school_model'),
        env_status=summary.get('env_status'),
        status=summary.get('status'),
        allowed_for_isolated_pilot=summary.get('allowed_for_isolated_pilot'),
        budget=summary.get('budget'),
        first_pass_http_calls=summary.get('first_pass_http_calls'),
        deepseek_repair_http_calls=summary.get('deepseek_repair_http_calls'),
        deepseek_repair_limit=summary.get('deepseek_repair_limit'),
        total_http_limit=summary.get('total_http_limit'),
        tasks=tasks, trace_completeness=summary.get('trace_completeness'),
        training_export_open=summary.get('training_export_open'),
        side_effect_policy=summary.get('side_effect_policy'))


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("bidirectional_experiment", argv)
    parser = argparse.ArgumentParser(
        description='Run five real bidirectional-recovery tasks with qwen3.8-27b.')
    parser.add_argument('--run-id')
    parser.add_argument('--store-root', type=Path, default=DEFAULT_STORE_ROOT)
    parser.add_argument('--expected-school-model', default=DEFAULT_EXPECTED_MODEL)
    parser.add_argument('--total-call-limit', type=int, default=DEFAULT_TOTAL_HTTP_LIMIT)
    parser.add_argument('--repair-limit', type=int, default=DEFAULT_REPAIR_LIMIT)
    parser.add_argument('--min-interval-seconds', type=float,
                        default=DEFAULT_MIN_INTERVAL_SECONDS)
    parser.add_argument('--timeout-seconds', type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument('--max-output-tokens', type=int,
                        default=DEFAULT_MAX_OUTPUT_TOKENS)
    parser.add_argument('--tasks', help='comma-separated task IDs subset')
    parser.add_argument('--preflight', action='store_true')
    args = parser.parse_args(argv)
    task_ids = (tuple(item.strip() for item in args.tasks.split(',') if item.strip())
                if args.tasks else None)
    summary = run_experiment(
        environ=os.environ, store_root=args.store_root, run_id=args.run_id,
        task_ids=task_ids, expected_school_model=args.expected_school_model,
        total_call_limit=args.total_call_limit, repair_limit=args.repair_limit,
        min_interval_seconds=args.min_interval_seconds,
        timeout_seconds=args.timeout_seconds,
        max_output_tokens=args.max_output_tokens,
        preflight_only=args.preflight)
    print(canonical(public_summary(summary)))
    return 0 if summary.get('status') in {'COMPLETED', 'PREFLIGHT'} else 1


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("bidirectional_experiment")
