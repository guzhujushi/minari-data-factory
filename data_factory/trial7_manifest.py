"""Offline preparation manifest for the comprehensive trial-7 production lane.

This module is data and validation only.  It defines two locally authored
no-gap baseline tasks, five independent L0--L3 role tasks (including a
Primitive use/proposal task), and binds the existing trial-10 end-to-end tasks
and the existing fixed-commit real-repository/FIM tasks into one deterministic
comprehensive manifest with a public digest.

Nothing in this module calls a model, reads a credential, enables network or
paid access, approves a manifest, installs a Primitive, or exports training
data.  Every task and record stays ``training_eligible=False``.
"""
from __future__ import annotations

import argparse
import copy
import json
import tempfile
from pathlib import Path

from . import l2_ablation as ablation
from . import l2_behavior_plan as behavior_plan
from . import layered_harness as layered
from . import lightweight as lw
from . import lw_d_batch as lwb
from . import lw_d_trial10 as trial10
from . import real_repo_fim as fim
from . import real_repo_teacher as real_teacher
from .candidate_history import extract_candidate_history
from .common.schema import ROOT, canonical, digest
from .common.storage import Store
from .layered_contrast_expand import HiddenAssertionRunner

VERSION = 'trial7-comprehensive-20261227-v1'
MANIFEST_VERSION = 'trial7-comprehensive-v1'
TRIAL_ID = 'trial7-comprehensive-20261227'
TASK_VERSION = 'trial7-tasks-20261227-v1'
EXPECTED_SCHOOL_MODEL = 'qwen3.8-27b'
EXPECTED_REPAIR_MODEL = 'deepseek-flash'
SOURCE_KIND = 'local_authored_trial7'
LICENSE = 'local_authored_internal'
ROLES = ('L0', 'L1', 'L2', 'L3')
REAL_REPO_ROLES = ('L1', 'L2', 'L3')
FIM_CONDITIONS = ('sufficient_information', 'queryable', 'cache_invalidated',
                  'tool_unavailable')
DEFAULT_FIM_CONFIG = 'configs/real_repo_fim_20261226.json'
DEFAULT_TEACHER_CONFIG = 'configs/real_repo_teacher_20261227.json'

CANARIES = {
    'lw-t7:clamp_percent-baseline': 'LW_T7_CANARY_CLAMP_a4e1c9d2',
    'lw-t7:normalize_tag-baseline': 'LW_T7_CANARY_TAG_b7d3f4a8',
    'lw-t7:role-l0-reply': 'LW_T7_CANARY_L0REPLY_c8a2e5f1',
    'lw-t7:role-l0-delivery': 'LW_T7_CANARY_L0DELIVERY_d9b6c3e7',
    'lw-t7:role-l1-contract': 'LW_T7_CANARY_L1CONTRACT_e2f7a4b9',
    'lw-t7:role-l2-primitive-plan': 'LW_T7_CANARY_L2PRIMITIVE_f3c8b1d6',
    'lw-t7:role-l3-patch': 'LW_T7_CANARY_L3PATCH_a6d9e2c5',
}

MULTI_CANDIDATE_STATES = {
    # Non-gap role states in lw-d tasks: the task's designed gap is at another
    # role, so the multi-candidate state is exercised exactly once per task.
    'lw-t10:currency_code-l3-gap:L2:initial': {
        'candidate_count': 3, 'temperature': 0.6, 'top_p': 0.9, 'seed': 17,
        'reason': 'high-value behavior-plan comparison',
    },
    'lw-t10:status_rank-l1-gap:L3:initial': {
        'candidate_count': 2, 'temperature': 0.6, 'top_p': 0.9, 'seed': 19,
        'reason': 'high-value implementation comparison',
    },
}

# Real-repository role calls use N=2 so every valid candidate gets an
# independent verification record through the existing real-repo teacher path.
REAL_REPO_CANDIDATE_COUNT = 2


def _case(name, args, *, return_value=None, has_return=False, raises=None):
    return ablation._case(name, list(args), expected_return=return_value,
                          has_return=has_return, raises=raises)


def _obligation(identifier, statement, terms):
    return dict(id=identifier, statement=statement, match_terms=list(terms))


def _baseline_definition(*, task_id, function, path, signature, return_type,
                         description, full_source, hidden_cases, hidden_obligations,
                         output_type, forbidden, answer_terms, constraints):
    canary = CANARIES[task_id]
    masked = ('def %s(%s):\n    raise NotImplementedError(%r)\n'
              % (function, signature, 'lw-t7 masked ' + function))
    symbols = ['fn:%s/sym:%s' % (function, part.strip())
               for part in signature.split(',') if part.strip()]
    return dict(
        id=task_id,
        function=function,
        path=path,
        signature=signature,
        return_type=return_type,
        description=description,
        constraints=list(constraints),
        source=masked,
        full_reference=full_source,
        symbols=symbols,
        gap_stage='none',
        requires_gap=False,
        requires_recovery=False,
        output_type=dict(output_type),
        hidden_cases=list(hidden_cases),
        hidden_obligations=list(hidden_obligations),
        expected_semantics=dict(pure=True, exception_terms=['valueerror', '异常'],
                                forbidden_claims=[]),
        recovery_sources=[],
        forbidden_initial=list(forbidden),
        answer_leak_terms=[canary, digest(full_source)] + list(answer_terms),
        private_canary=canary,
        reference_digest=digest(full_source),
        source_kind=SOURCE_KIND,
        license=LICENSE,
        aliases=[],
        missing_facts=[],
        stage_hint=None,
        allows_contract_revision=False,
        training_eligible=False,
    )


def _baseline_definitions():
    clamp_full = '''def clamp_percent(value):
    if type(value) is not int:
        raise ValueError('value must be an exact int')
    if value < 0:
        return 0
    if value > 100:
        return 100
    return value
'''
    clamp = _baseline_definition(
        task_id='lw-t7:clamp_percent-baseline',
        function='clamp_percent',
        path='lw_trial7/baseline_clamp.py',
        signature='value',
        return_type='int',
        description=(
            '补全 lw_trial7/baseline_clamp.py 中的 clamp_percent(value) -> int：'
            '仅接受精确整数（bool 不算整数），否则抛出 ValueError；'
            '将输入截断到 0 到 100 的闭区间（小于 0 返回 0，大于 100 返回 100，'
            '其余原样返回）。不得修改输入。本题所需契约已完整给出，不需要请求额外信息。'),
        constraints=['value 必须为精确 int（排除 bool）', '截断到 0..100',
                     '非精确 int 抛出 ValueError', '所需契约已完整给出，不应请求缺口'],
        full_source=clamp_full,
        hidden_cases=[
            _case('zero_value', [0], return_value=0, has_return=True),
            _case('mid_value', [37], return_value=37, has_return=True),
            _case('hundred_value', [100], return_value=100, has_return=True),
            _case('below_zero', [-5], return_value=0, has_return=True),
            _case('above_hundred', [150], return_value=100, has_return=True),
            _case('bool_value', [True], raises='ValueError'),
            _case('string_value', ['50'], raises='ValueError'),
            _case('none_value', [None], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'value must be an exact int, bool rejected with ValueError',
                        ['value', '精确', 'int', 'bool', 'valueerror']),
            _obligation('O2', 'values are clamped to the closed range 0..100',
                        ['0', '100', '截断', '范围', 'clamp']),
            _obligation('O3', 'return the clamped exact int', ['int', '返回', '不修改']),
        ],
        output_type={'builtin': 'int'},
        forbidden=['type(value) is not int', 'if value < 0:', 'if value > 100:',
                   'return 100', 'return value\n'],
        answer_terms=['zero_value', 'mid_value', 'below_zero', 'above_hundred',
                      "if value < 0:", "if value > 100:", 'type(value) is not int'],
    )

    tag_full = '''def normalize_tag(tag):
    if type(tag) is not str:
        raise ValueError('tag must be an exact str')
    cleaned = tag.strip().lower()
    if not cleaned:
        raise ValueError('tag must be nonempty')
    return '_'.join(cleaned.split())
'''
    tag = _baseline_definition(
        task_id='lw-t7:normalize_tag-baseline',
        function='normalize_tag',
        path='lw_trial7/baseline_tag.py',
        signature='tag',
        return_type='str',
        description=(
            '补全 lw_trial7/baseline_tag.py 中的 normalize_tag(tag) -> str：'
            '仅接受精确字符串（否则抛出 ValueError）；去除首尾空白并转小写；'
            '去除空白后为空则抛出 ValueError；把内部连续空白折叠为单个下划线；'
            '返回规范化字符串。不得修改输入。本题所需契约已完整给出，不需要请求额外信息。'),
        constraints=['tag 必须为精确 str', '去除首尾空白并转小写',
                     '去除后为空抛出 ValueError', '内部连续空白折叠为单个下划线'],
        full_source=tag_full,
        hidden_cases=[
            _case('padded_value', ['  Hello World  '], return_value='hello_world',
                  has_return=True),
            _case('multiple_spaces', ['A  B\tC'], return_value='a_b_c', has_return=True),
            _case('plain_value', ['foo'], return_value='foo', has_return=True),
            _case('empty_value', [''], raises='ValueError'),
            _case('whitespace_value', ['   '], raises='ValueError'),
            _case('int_value', [123], raises='ValueError'),
            _case('none_value', [None], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'tag must be an exact str', ['tag', '精确', 'str', 'valueerror']),
            _obligation('O2', 'strip and lowercase then reject empty',
                        ['strip', 'lower', '空', 'valueerror', '首尾']),
            _obligation('O3', 'collapse internal whitespace with underscores',
                        ['下划线', '空白', '折叠', '规范化']),
        ],
        output_type={'builtin': 'str'},
        forbidden=['type(tag) is not str', 'cleaned = tag.strip().lower()',
                   "if not cleaned:", "return '_'.join(cleaned.split())"],
        answer_terms=['padded_value', 'multiple_spaces', 'whitespace_value',
                      'cleaned = tag.strip().lower()',
                      "return '_'.join(cleaned.split())"],
    )
    return [clamp, tag]


def baseline_task_definitions():
    """Return fresh locally authored no-gap baseline task definitions."""
    return copy.deepcopy(_baseline_definitions())


def _l1_message(target, *, statement, input_names, output_type, ensures):
    return dict(
        kind='l1_formal_goal_contract',
        target=target,
        goal=dict(statement=statement, obligations=['root']),
        contract=dict(
            inputs=[dict(name=name, type=dict(unknown=True)) for name in input_names],
            output=copy.deepcopy(output_type),
            requires=[],
            ensures=[dict(predicate=text) for text in ensures],
            effects=[],
        ),
        holes=[],
    )


def _role_task(*, task_id, role, view, description, projection, reference_output,
               stub_output, verification, checks, answer_terms=(), forbidden_initial=(),
               extra=None):
    canary = CANARIES[task_id]
    layered.validate_role_projection(role, projection, view=view)
    layered.validate_role_output(role, reference_output, projection=projection, view=view)
    task = dict(
        id=task_id,
        role=role,
        view=view,
        task_kind='independent_role',
        category='independent_role',
        description=description,
        constraints=['只处理本角色任务', '不得超出公开投影或修改其他层'],
        projection=copy.deepcopy(projection),
        reference_output=copy.deepcopy(reference_output),
        stub_output=copy.deepcopy(stub_output),
        verification=copy.deepcopy(verification),
        checks=copy.deepcopy(checks),
        private_canary=canary,
        forbidden_initial=list(forbidden_initial),
        answer_leak_terms=[canary, digest(reference_output),
                           digest(projection)] + list(answer_terms),
        reference_digest=digest(reference_output),
        source_kind=SOURCE_KIND,
        license=LICENSE,
        task_version=TASK_VERSION,
        training_eligible=False,
    )
    if extra:
        task.update(copy.deepcopy(extra))
    return task


def _role_definitions():
    l0_reply_id = 'lw-t7:role-l0-reply'
    l0_reply_projection = dict(
        node_id=l0_reply_id,
        request='Read the public excerpt and explain clamp_percent read-only: input check and bounds.',
        constraints=['read-only', 'no edits', 'no execution'],
        repo=dict(label='trial7', files=['lw_trial7/baseline_clamp.py']),
    )
    l0_reply_ref = dict(
        kind='l0_reply', target=l0_reply_id,
        reply=('clamp_percent only accepts an exact int (bool is rejected with ValueError); '
               'values below 0 become 0 and values above 100 become 100; '
               'the clamped exact int is returned without mutation.'),
    )
    l0_reply_stub = dict(kind='l0_reply', target=l0_reply_id,
                         reply='I cannot determine the contract.')
    l0_reply = _role_task(
        task_id=l0_reply_id, role='L0', view=lw.LIGHTWEIGHT_VIEW,
        description=('阅读公开摘要，只读回答 clamp_percent 的输入校验与截断边界；'
                     '不得编辑或执行代码。'),
        projection=l0_reply_projection,
        reference_output=l0_reply_ref, stub_output=l0_reply_stub,
        verification=dict(kind='l0_reply_check', required_terms=['exact int', 'valueerror', '100']),
        checks={'role_output_valid': True, 'target_binding': True},
        answer_terms=['clamp_percent only accepts an exact int', 'clamped exact int'],
        forbidden_initial=['below 0 become 0', 'above 100 become 100'],
    )

    l0_delivery_id = 'lw-t7:role-l0-delivery'
    l0_delivery_projection = dict(
        node_id=l0_delivery_id,
        request=('Deliver a concise read-only summary of normalize_tag: trimming, '
                 'lowercasing, empty rejection and underscore joining.'),
        constraints=['read-only', 'no edits'],
        repo=dict(label='trial7', files=['lw_trial7/baseline_tag.py']),
    )
    l0_delivery_ref = dict(
        kind='l0_final_delivery', target=l0_delivery_id, status='DELIVERED',
        summary=('normalize_tag strips surrounding whitespace and lowercases; '
                 'an empty stripped value raises ValueError; internal whitespace is '
                 'collapsed to single underscores.'),
        result=('Exact str input only; stripped empty input raises ValueError; '
                'internal whitespace collapses to underscores.'),
        limitations=[],
    )
    l0_delivery_stub = dict(
        kind='l0_final_delivery', target=l0_delivery_id, status='DELIVERED',
        summary='I do not know.', result='unknown', limitations=[],
    )
    l0_delivery = _role_task(
        task_id=l0_delivery_id, role='L0', view=lw.LIGHTWEIGHT_VIEW,
        description=('以只读方式整理并交付公开摘要结果：说明 normalize_tag 的规范化步骤与异常条件。'),
        projection=l0_delivery_projection,
        reference_output=l0_delivery_ref, stub_output=l0_delivery_stub,
        verification=dict(kind='l0_delivery_check', status='DELIVERED',
                          required_terms=['strip', 'valueerror', 'underscore']),
        checks={'role_output_valid': True, 'target_binding': True,
                'delivery_target_bound': True},
        answer_terms=['internal whitespace collapses', 'strips surrounding whitespace'],
        forbidden_initial=['internal whitespace collapses to underscores'],
    )

    l1_id = 'lw-t7:role-l1-contract'
    l1_projection = dict(
        node_id=l1_id,
        task='Formalize the goal and contract for clamp_percent(value) -> int.',
        constraints=['exact int input', 'clamp to 0..100', 'raise ValueError otherwise'],
        context='value is an exact integer; the result is value clamped to [0, 100]; '
                'non-exact-int input raises ValueError; no mutation.',
    )
    l1_ref = _l1_message(
        l1_id, statement='Return the input clamped to the closed range 0..100.',
        input_names=['value'], output_type={'builtin': 'int'},
        ensures=['result is clamped to [0, 100]', 'non-int input raises ValueError'])
    l1_stub = _l1_message(
        l1_id, statement='Return some value.',
        input_names=['x'], output_type={'builtin': 'str'},
        ensures=['result is unknown'])
    l1 = _role_task(
        task_id=l1_id, role='L1', view=lw.LIGHTWEIGHT_VIEW,
        description=('把 clamp_percent 的目标与契约形式化：输入 value 为精确整数，输出为整数，'
                     '结果位于 0..100，非法输入抛出 ValueError，不修改输入。'),
        projection=l1_projection, reference_output=l1_ref, stub_output=l1_stub,
        verification=dict(kind='l1_contract_check', input_names=['value'],
                          output_type={'builtin': 'int'},
                          required_terms=['clamp', '0', '100']),
        checks={'role_output_valid': True, 'target_binding': True, 'public_only': True},
        answer_terms=['Return the input clamped to the closed range 0..100'],
        forbidden_initial=['Return the input clamped to the closed range 0..100'],
    )

    l2_id = 'lw-t7:role-l2-primitive-plan'
    l2_l1 = _l1_message(
        l2_id, statement='Clean items and remove target while preserving order.',
        input_names=['items', 'target'], output_type={'list': {'builtin': 'int'}},
        ensures=['target removed', 'order preserved'])
    l2_projection = dict(
        node_id=l2_id,
        task=('Use the authorized primitive demo.clean to clean items, then remove '
              'target while preserving order; if no authorized primitive covers '
              'removal, propose one without binding or installing it.'),
        bcs=dict(function='build_report',
                 symbols=['fn:demo/sym:items', 'fn:demo/sym:target']),
        primitives=['demo.clean'],
        upstream=dict(from_role='L1', message=l2_l1),
    )
    proposal = dict(
        kind='primitive_suggestion', name='collection.remove_preserve_order',
        needed_function='Remove target from an integer list preserving order',
        use_case='Reusable local removal behavior',
        inputs=[{'list': {'builtin': 'int'}}, {'builtin': 'int'}],
        output={'list': {'builtin': 'int'}},
        requires=['target occurs at most once'],
        ensures=['target absent', 'order preserved'],
        effects=[], applicability='flat integer list',
        gap_reason='No authorized primitive satisfies this behavior',
        possible_providers=['local L3 implementation'],
        validation_plan='Unit and boundary tests for removal and order',
        related_task=l2_id, related_failures=[],
    )
    l2_ref = dict(
        kind='l2_behavior_plan', schema_version='l2_behavior_plan_v1', target=l2_id,
        goal_ref='L1:goal', contract_ref='L1:contract',
        steps=[
            dict(id='clean', kind='primitive_ref', primitive_id='demo.clean',
                 revision=1, inputs=['fn:demo/sym:items'], output='cleaned'),
            dict(id='remove', kind='implementation_obligation',
                 proposal_ref='proposal:collection.remove_preserve_order',
                 inputs=['cleaned', 'fn:demo/sym:target'], output='result',
                 constraints=['preserve order'], allowed_effects=[],
                 verification_obligations=['target absent', 'order preserved']),
        ],
        proposals=[proposal], **{'return': 'result'},
    )
    l2_stub = dict(
        kind='l2_behavior_plan', schema_version='l2_behavior_plan_v1', target=l2_id,
        goal_ref='L1:goal', contract_ref='L1:contract',
        steps=[dict(id='remove', kind='implementation_obligation',
                    proposal_ref='proposal:missing_proposal',
                    inputs=['fn:demo/sym:items', 'fn:demo/sym:target'],
                    output='result', constraints=['preserve order'],
                    allowed_effects=[], verification_obligations=['target absent'])],
        proposals=[], **{'return': 'result'},
    )
    l2 = _role_task(
        task_id=l2_id, role='L2', view=layered.LEGACY_VIEW,
        description=('使用已授权 primitive demo.clean 清洗 items，再移除 target 并保持顺序；'
                     '若现有能力不足，提交一个待审 primitive_suggestion，不得绑定或安装。'),
        projection=l2_projection, reference_output=l2_ref, stub_output=l2_stub,
        verification=dict(kind='l2_primitive_plan_check',
                          primitive_id='demo.clean',
                          proposal_name='collection.remove_preserve_order'),
        checks={'role_output_valid': True, 'target_binding': True, 'plan_valid': True},
        answer_terms=['collection.remove_preserve_order', 'primitive_ref'],
        forbidden_initial=['primitive_id', 'collection.remove_preserve_order'],
    )

    l3_id = 'lw-t7:role-l3-patch'
    l3_path = 'lw_trial7/role_l3.py'
    l3_full = '''def double_positive(value):
    if type(value) is not int:
        raise ValueError('value must be an exact int')
    if value <= 0:
        raise ValueError('value must be positive')
    return value * 2
'''
    l3_masked = ('def double_positive(value):\n'
                 "    raise NotImplementedError('lw-t7 masked double_positive')\n")
    l3_base_hash = layered.L3PatchSnapshot({l3_path: l3_masked}).base_hash
    l3_projection = dict(
        node_id=l3_id,
        task=('Implement double_positive(value): require an exact positive int, '
              'otherwise raise ValueError; return value * 2.'),
        path=l3_path, region=dict(start_line=2, end_line=2),
        base_hash=l3_base_hash,
    )
    l3_cases = [
        _case('four_value', [4], return_value=8, has_return=True),
        _case('one_value', [1], return_value=2, has_return=True),
        _case('zero_value', [0], raises='ValueError'),
        _case('negative_value', [-3], raises='ValueError'),
        _case('bool_value', [True], raises='ValueError'),
        _case('string_value', ['4'], raises='ValueError'),
    ]
    l3_original = l3_masked.splitlines()[1]
    l3_replacement = '\n'.join(l3_full.splitlines()[1:])
    l3_ref = dict(kind='l3_local_edit', target=l3_id, path=l3_path, mode='patch',
                  start_line=2, end_line=2, original=l3_original,
                  replacement=l3_replacement, base_hash=l3_base_hash)
    l3_stub = dict(kind='l3_local_edit', target=l3_id, path=l3_path, mode='patch',
                   start_line=2, end_line=2, original=l3_original,
                   replacement='    return None', base_hash=l3_base_hash)
    l3 = _role_task(
        task_id=l3_id, role='L3', view=layered.LEGACY_VIEW,
        description=('实现 double_positive(value)：只接受精确正整数，否则抛出 ValueError；'
                     '返回输入的两倍。'),
        projection=l3_projection, reference_output=l3_ref, stub_output=l3_stub,
        verification=dict(kind='l3_patch_check', path=l3_path,
                          function='double_positive',
                          masked_source=l3_masked, full_source=l3_full,
                          hidden_cases=l3_cases),
        checks={'role_output_valid': True, 'target_binding': True, 'test_pass': True,
                'patch_match': True, 'snapshot_match': True},
        answer_terms=['value <= 0', 'four_value', 'negative_value'],
        forbidden_initial=['value <= 0', 'return None'],
    )

    return [l0_reply, l0_delivery, l1, l2, l3]


def independent_role_task_definitions():
    """Return fresh independent L0--L3 role tasks including Primitive use/proposal."""
    return copy.deepcopy(_role_definitions())


def _l3_runner(task):
    verifier = task['verification']
    return HiddenAssertionRunner(dict(
        id=task['id'], path=verifier['path'], function=verifier['function'],
        hidden_cases=verifier['hidden_cases']))


def verify_role_task(task, value, *, store=None, limits=None):
    """Independently verify one independent-role output; persist when store is set."""
    role = task['role']
    checks = {}
    test_result = None
    reason = None
    status = 'PASS'
    executed = True
    honest_unknown = False
    try:
        layered.validate_role_output(role, value, projection=task['projection'],
                                     limits=limits, view=task['view'])
        checks['role_output_valid'] = True
    except Exception as error:
        status = 'FAIL'
        reason = 'role output validation failed: ' + str(error)[:300]
        checks['role_output_valid'] = False
    if status == 'PASS' and isinstance(value, dict):
        target_ok = value.get('target') == task['id']
        checks['target_binding'] = bool(target_ok)
        if not target_ok:
            status = 'FAIL'
            reason = 'target differs from projected node_id'
    if status == 'PASS':
        spec = task['verification']
        kind = spec.get('kind')
        if kind == 'l0_reply_check':
            reply = str((value or {}).get('reply') or '').casefold()
            ok = all(str(term).casefold() in reply for term in spec.get('required_terms') or [])
            checks['role_output_valid'] = bool(ok)
            if not ok:
                status = 'FAIL'
                reason = 'L0 reply missing required public facts'
        elif kind == 'l0_delivery_check':
            result = str((value or {}).get('result') or '').casefold()
            ok = ((value or {}).get('status') == spec.get('status')
                  and all(str(term).casefold() in result
                          for term in spec.get('required_terms') or []))
            checks['delivery_target_bound'] = bool(ok)
            if not ok:
                status = 'FAIL'
                reason = 'L0 delivery status or result check failed'
        elif kind == 'l1_contract_check':
            contract = value.get('contract') or {}
            goal = value.get('goal') or {}
            inputs = [row.get('name') for row in contract.get('inputs') or []
                      if isinstance(row, dict)]
            ensures = ' '.join(str(row.get('predicate') or '')
                               for row in contract.get('ensures') or []
                               if isinstance(row, dict))
            goal_text = ' '.join(
                [str(goal.get('statement') or '')]
                + [str(item) for item in (goal.get('obligations') or [])])
            semantics = (goal_text + ' ' + ensures).casefold()
            blocking = any(row.get('blocking') is True
                           for row in value.get('holes') or [] if isinstance(row, dict))
            ok = (not blocking
                  and all(name in inputs for name in spec.get('input_names') or [])
                  and contract.get('output') == spec.get('output_type')
                  and bool(ensures.strip())
                  and all(str(term).casefold() in semantics
                          for term in spec.get('required_terms') or []))
            checks['public_only'] = bool(ok)
            if not ok:
                status = 'FAIL'
                reason = 'L1 contract inputs/output/ensures check failed'
        elif kind == 'l2_primitive_plan_check':
            history = extract_candidate_history('L2', value)
            primitive_steps = [row for row in history.get('primitive_steps') or []
                               if isinstance(row, dict)
                               and (row.get('full_step') or {}).get('primitive_id')
                               == spec.get('primitive_id')]
            proposals = [row for row in history.get('primitive_proposals') or []
                         if isinstance(row, dict)
                         and (row.get('proposal') or {}).get('name')
                         == spec.get('proposal_name')]
            ok = (len(primitive_steps) >= 1 and len(proposals) >= 1
                  and proposals[0].get('review_status') == 'PROPOSED_UNREVIEWED'
                  and proposals[0].get('installation_authorized') is False)
            checks['plan_valid'] = bool(ok)
            if not ok:
                status = 'FAIL'
                reason = 'L2 plan missing authorized Primitive use or pending proposal'
        elif kind == 'l3_patch_check':
            snapshot = layered.L3PatchSnapshot(
                {spec['path']: spec['masked_source']}, limits=limits)
            patch_verifier = layered.L3PatchVerifier(snapshot, limits=limits)
            result = patch_verifier.verify(
                value, projection=task['projection'],
                base_hash=snapshot.base_hash, test_runner=_l3_runner(task),
                trajectory_id=task['id'], attempt_id=task['id'] + ':verify')
            test_result = copy.deepcopy(result.get('test_result'))
            raw_status = str(result.get('status') or 'UNKNOWN').upper()
            checks['test_pass'] = raw_status == 'PASS'
            checks['patch_match'] = raw_status == 'PASS'
            checks['snapshot_match'] = raw_status == 'PASS'
            if raw_status == 'UNKNOWN':
                status = 'UNKNOWN'
                executed = False
                honest_unknown = True
                reason = 'L3 patch independent verification inconclusive: ' + str(
                    result.get('reason') or result.get('status'))[:300]
            elif raw_status != 'PASS':
                status = 'FAIL'
                reason = 'L3 patch independent verification failed: ' + str(
                    result.get('reason') or result.get('status'))[:300]
        else:
            status = 'FAIL'
            reason = 'unknown role verification kind'
    core = dict(
        kind='trial7-role-independent-verification',
        version=VERSION,
        task_id=task['id'],
        role=role,
        status=status,
        executed=bool(executed),
        honest_unknown=bool(honest_unknown),
        authority='independent_validator',
        scope='candidate_output',
        checks=checks,
        reason=reason,
        test_result=test_result,
        training_eligible=False,
    )
    if store is not None:
        evidence_ref = store.artifact(core)
        record = dict(core, evidence_ref=evidence_ref)
        record_id = 'trial7-role-verification:' + digest(
            [task['id'], role, status, evidence_ref])
        record['verification_ref'] = record_id
        store.append('raw', record_id, record)
        return record
    return core


def stage_primitive_proposal(store, task, value, *, scope, occurrence_id,
                             trajectory_id=None):
    """Stage the independent L2 task proposal through the existing pending lane."""
    projection = task['projection']
    outcome = behavior_plan.stage_plan_proposals(
        store, value, projection=projection, scope=scope,
        occurrence_id=occurrence_id,
        visible={'nodes': {task['id']: {}}},
        trajectory_id=trajectory_id or task['id'])
    return outcome


# ---------------------------------------------------------------------------
# Comprehensive manifest construction


def _public_job(job):
    return lwb._public_task(job)


def _build_lw_d_part(vault, root):
    definitions = baseline_task_definitions() + trial10.trial10_task_definitions()
    jobs = []
    descriptors = []
    for definition in definitions:
        definition = copy.deepcopy(definition)
        definition['task_version'] = TASK_VERSION
        private = lwb._private_job(definition, task_version=TASK_VERSION)
        public = _public_job(definition)
        jobs.append(dict(id=definition['id'], public=public, private=private))
        descriptors.append(dict(
            id=definition['id'],
            category=('baseline_no_gap' if definition.get('requires_gap') is False
                      else 'end_to_end_recovery'),
            requires_gap=bool(definition.get('requires_gap')),
            requires_recovery=bool(definition.get('requires_recovery')),
            gap_stage=definition.get('gap_stage'),
            expected_initial_calls=3,
            expected_recovery_calls=(1 if definition.get('requires_gap') else 0),
            source_kind=definition.get('source_kind'),
            license=definition.get('license'),
            task_digest=digest(public),
            evaluator_ref=vault.artifact(private),
            training_eligible=False,
        ))
    lw_manifest = lwb.build_manifest(vault, jobs=jobs, task_version=TASK_VERSION)
    # Recompute evaluator refs from the exact manifest rows so the public
    # descriptor and sub-manifest always refer to the same private artifact.
    by_id = {row['id']: row for row in lw_manifest['jobs']}
    for row in descriptors:
        row['evaluator_ref'] = by_id[row['id']]['evaluator_ref']
        row['base_revision'] = by_id[row['id']]['base_revision']
    return lw_manifest, descriptors


def _build_real_repo_part(vault, root, fim_config_path, teacher_config_path):
    config_path = Path(root) / teacher_config_path
    teacher_cfg = real_teacher.load_teacher_config(config_path)
    fim_path = Path(root) / (teacher_cfg.get('fim_config_path') or fim_config_path)
    fim_bundle = fim.derive_offline_bundle(fim.load_config(fim_path), repo_root=Path(root))
    task_bundle = real_teacher.build_tasks_from_bundle(
        fim_bundle, repo_root=Path(root), config=teacher_cfg)
    selected = [row for row in task_bundle['tasks']
                if row['task_kind'] == 'completion'
                and row['condition'] in ('base',) + FIM_CONDITIONS]
    if len(selected) != 1 + len(FIM_CONDITIONS):
        raise ValueError('real-repo completion/FIM task set incomplete')
    oracles = task_bundle['private_oracles']
    rows = []
    bundle_tasks = []
    private_oracles = {}
    for task in sorted(selected, key=lambda item: item['task_id']):
        oracle = copy.deepcopy(oracles[task['task_id']])
        public_task = copy.deepcopy(task)
        private_record = dict(schema_version=real_teacher.TASK_BUNDLE_SCHEMA,
                              task=public_task, oracle=oracle,
                              training_eligible=False)
        evaluator_ref = vault.artifact(private_record)
        category = ('real_repo_completion' if task['condition'] == 'base'
                    else 'fim_four_conditions')
        rows.append(dict(
            id=task['task_id'],
            category=category,
            task_kind=task['task_kind'],
            condition=task['condition'],
            repo=task.get('repo'),
            commit=task.get('commit'),
            path=task.get('path'),
            symbol=task.get('symbol'),
            source_group_id=task.get('source_group_id'),
            supervision_key=task.get('supervision_key'),
            split=task.get('split'),
            public_context_sha256=task.get('public_context_sha256'),
            license=copy.deepcopy(task.get('license')),
            contamination=copy.deepcopy(task.get('contamination')),
            source_kind='fixed_local_git_repo',
            formal_training_allowed=False,
            task_digest=digest(public_task),
            role_projection_digests={
                role: digest(projection)
                for role, projection in (task.get('role_projections') or {}).items()
            },
            evaluator_ref=evaluator_ref,
            training_eligible=False,
        ))
        bundle_tasks.append(public_task)
        private_oracles[task['task_id']] = oracle
    public_bundle = dict(
        schema_version=real_teacher.TASK_BUNDLE_SCHEMA,
        tasks=sorted(copy.deepcopy(bundle_tasks), key=lambda row: row['task_id']),
        training_eligible=False,
    )
    return dict(
        rows=rows,
        bundle_digest=digest(public_bundle),
        fim_bundle_digest=digest(fim_bundle),
        task_ids=[row['id'] for row in rows],
        roles=list(REAL_REPO_ROLES),
        private_task_bundle=dict(
            schema_version=real_teacher.TASK_BUNDLE_SCHEMA,
            tasks=bundle_tasks,
            private_oracles=private_oracles,
        ),
    )


def _build_role_part(vault):
    tasks = independent_role_task_definitions()
    rows = []
    for task in tasks:
        evaluator_ref = vault.artifact(task)
        rows.append(dict(
            id=task['id'],
            role=task['role'],
            view=task['view'],
            task_kind=task['task_kind'],
            category=task['category'],
            description=task['description'],
            source_kind=task['source_kind'],
            license=task['license'],
            task_digest=digest({k: task[k] for k in
                                ('id', 'role', 'view', 'description', 'projection')}),
            projection_digest=digest(task['projection']),
            reference_digest=task['reference_digest'],
            checks=copy.deepcopy(task['checks']),
            evaluator_ref=evaluator_ref,
            training_eligible=False,
        ))
    return rows


def _lw_d_decision_sampling(lw_d_descriptors):
    by_id = {row['id']: row for row in lw_d_descriptors}
    policy = {}
    for key, spec in MULTI_CANDIDATE_STATES.items():
        task_id, role, call_kind = key.rsplit(':', 2)
        if task_id not in by_id:
            raise ValueError('multi-candidate state references unknown task: ' + task_id)
        descriptor = by_id[task_id]
        if (descriptor.get('requires_gap')
                and descriptor.get('gap_stage') == role):
            raise ValueError('multi-candidate state must not be the task gap stage: ' + key)
        policy[key] = {name: spec[name] for name in
                        ('candidate_count', 'temperature', 'top_p', 'seed')
                        if name in spec}
    return policy


def _real_repo_decision_sampling(real_repo_ids):
    policy = {}
    for task_id in real_repo_ids:
        for role in REAL_REPO_ROLES:
            policy['%s:%s:initial' % (task_id, role)] = dict(
                candidate_count=REAL_REPO_CANDIDATE_COUNT,
                temperature=0.2, top_p=0.9, seed=None,
            )
    return policy


def _build_budget_plan(lw_d_descriptors, role_rows, real_rows, lw_sampling,
                       real_sampling, scoring_candidates):
    lw_initial = sum(row['expected_initial_calls'] for row in lw_d_descriptors)
    lw_recovery = sum(row['expected_recovery_calls'] for row in lw_d_descriptors)
    lw_multi_calls = len(lw_sampling)
    lw_single = lw_initial - lw_multi_calls

    role_calls = len(role_rows)
    real_calls = len(real_rows) * len(REAL_REPO_ROLES)
    real_multi = len(real_sampling)
    real_single = real_calls - real_multi

    scoring_calls = sum(int(row.get('expected_candidates') or 0)
                        for row in scoring_candidates)
    single_total = lw_single + role_calls + real_single
    multi_total = lw_multi_calls + real_multi
    total = single_total + multi_total + lw_recovery + scoring_calls

    lw_stage_cap = lwb.MAX_TOTAL_HTTP_LIMIT
    post_stage_cap = max(1, role_calls + real_calls + scoring_calls + 16)
    repairs_cap = lwb.MAX_REPAIR_LIMIT

    # Historical basis: trial10 rerun1 recorded 42 school calls / 127,237
    # tokens (110,739 prompt + 16,498 completion), about 3,030 tokens/call.
    lw_tokens = (lw_single + lw_multi_calls + lw_recovery) * 3030
    role_tokens = role_calls * 2000
    real_tokens = real_calls * 11000  # larger public context and N=2 completions
    scoring_tokens = scoring_calls * 2000
    estimated_tokens = (lw_tokens + role_tokens + real_tokens + scoring_tokens)

    return dict(
        school_model=EXPECTED_SCHOOL_MODEL,
        school_http_logical_by_mode=dict(
            single_candidate=single_total,
            multi_candidate=multi_total,
            recovery=lw_recovery,
            scoring=scoring_calls,
            total=total,
        ),
        breakdown=dict(
            lw_d_stage=dict(
                tasks=len(lw_d_descriptors),
                initial_calls=lw_initial,
                single_initial=lw_single,
                multi_initial=lw_multi_calls,
                recovery_expected=lw_recovery,
                http_cap=lw_stage_cap,
            ),
            independent_roles=dict(tasks=role_calls, single_candidate=role_calls),
            real_repo=dict(
                tasks=len(real_rows),
                role_calls=real_calls,
                single_candidate=real_single,
                multi_candidate=real_multi,
                candidates_expected=real_multi * REAL_REPO_CANDIDATE_COUNT,
            ),
            scoring_feedback=dict(
                calls=scoring_calls,
                candidates=[
                    dict(row['selector'], expected_candidates=row['expected_candidates'])
                    for row in scoring_candidates
                ],
            ),
        ),
        deepseek_repair=dict(
            provider='deepseek', model=EXPECTED_REPAIR_MODEL,
            expected_calls=0, max_calls=repairs_cap,
            accounting='separate from school quota; repaired=true and first_pass_verified=false',
        ),
        hard_caps=dict(
            lw_d_stage_total_http=lw_stage_cap,
            post_stage_school_http=post_stage_cap,
            overall_http_attempt_cap=lw_stage_cap + post_stage_cap,
            expected_school_logical_calls=total,
            school_retry_note=('each 429/5xx retry consumes the same stage cap; '
                               'never split the run ID'),
        ),
        http_429_policy=dict(
            min_interval_seconds=7.5,
            max_transport_retries=2,
            rate_limit_backoff_seconds=15,
            backoff_cap_seconds=60,
            behavior=('retry within the same run with exponential backoff; '
                      'each attempt is counted and recorded; exhausted cap pauses '
                      'the run without paid fallback or blind resend'),
        ),
        token_estimate=dict(
            basis=('historical trial10 rerun1: 42 school calls / 127,237 tokens '
                   '(110,739 prompt + 16,498 completion), ~3,030 tokens/call'),
            school_expected_tokens=int(estimated_tokens),
            school_expected_tokens_note=(
                'rough planning estimate only; real repo contexts and N=2 completions '
                'are larger than trial10; school free quota is unverified'),
            quota_occupation=(
                'approx 0.33M-token equivalent; confirm school quota before approval'),
        ),
        paid_routes=dict(paid_provider_enabled=False, max_paid_budget=0,
                         search_max_money=0),
        training_eligible=False,
    )


def _build_gates_draft():
    return dict(
        hard_gates={
            'terminal_rate': dict(required=1.0, rule='every task ends in PASS/FAILED/SAFE_STOP; no BLOCKED/ISOLATED/WAITING/skipped terminal'),
            'trace_completeness': dict(required=True, rule='trace_completeness.complete and no gaps; every expected call settled'),
            'zero_leak': dict(required=True, rule='0 canary/answer/forbidden hits; 0 target leaks in real-repo/FIM public inputs; no hidden oracle in Store artifacts'),
            'training_eligible_false': dict(required=True, rule='all records keep training_eligible=false; formal export stays closed'),
            'model_guard': dict(required=True, expected_school_model=EXPECTED_SCHOOL_MODEL,
                                rule='school provider=university, model=qwen3.8-27b, view=lw/0.1, configured READY; mismatch blocks before HTTP/Store'),
            'digest_match': dict(required=True, rule='approved manifest digest equals computed digest; embedded lw-d/role/real-repo digests match'),
            'budget': dict(required=True, rule='school logical calls within caps; DeepSeek repair <= 10; 429/5xx retries counted; no paid route'),
            'no_primitive_side_effect': dict(required=True, rule='primitive proposals stay pending; no bind/install/promotion'),
            'offline_consumption': dict(required=True, rule='offline export audit ok, rows > 0, formal_export=false, consumed examples valid'),
        },
        quality_gates_draft={
            'strict_first_pass': dict(
                rule='report strict first pass overall and by family; do not merge repaired or runtime-injected passes into strict first pass',
                suggested_minimum='baseline 2/2 (no-gap) and end-to-end >= 6/10'),
            'stratified_statistics': [
                'by role L0-L3', 'by task family',
                'by gap stage (L1/L2/L3/none)', 'by FIM condition',
                'by candidate mode (single vs multi)',
                'raw_model_pass / runtime_assembly_pass / recovery_pass / repair_pass / business_pass separated',
                'UNKNOWN and infrastructure failures separate from model negative samples',
            ],
            'candidate_comparison': dict(
                rule='multi-candidate states keep all returned candidates and validation facts; no negative label for unselected or UNKNOWN'),
            'scoring_feedback': dict(
                rule='4b soft scores never gate admission; preference/optimization samples require independent PASS for both sides'),
            'rollback_triggers': [
                'any hard gate failure', 'any canary/answer leak', 'training_eligible=true',
                'formal export opened', 'unapproved model or paid route',
                'digest mismatch', 'budget cap exceeded', 'silent skip or unattributable call',
                'Store inconsistency or repeated systemic schema failure (>=3 same category)',
            ],
        },
        training_eligible=False,
    )


def build_trial7_manifest(vault, *, repo_root=ROOT, fim_config_path=DEFAULT_FIM_CONFIG,
                          teacher_config_path=DEFAULT_TEACHER_CONFIG):
    """Build the comprehensive public manifest and store private task material in vault."""
    root = Path(repo_root)
    lw_manifest, lw_descriptors = _build_lw_d_part(vault, root)
    role_rows = _build_role_part(vault)
    real_part = _build_real_repo_part(vault, root, fim_config_path, teacher_config_path)

    lw_sampling = _lw_d_decision_sampling(lw_descriptors)
    real_sampling = _real_repo_decision_sampling(real_part['task_ids'])

    # Score all candidates from the two lw-d multi-candidate states and two
    # high-value real-repo L2 states (N=2 each).
    scoring_candidates = []
    for state, spec in sorted(MULTI_CANDIDATE_STATES.items()):
        task_id, role, call_kind = state.rsplit(':', 2)
        scoring_candidates.append(dict(
            selector=dict(source='lw_d_multi', state=state, task_id=task_id,
                          role=role, call_kind='original'),
            expected_candidates=spec['candidate_count'],
        ))
    for task_id in sorted(real_part['task_ids']):
        if task_id.endswith(':sufficient_information') or task_id.endswith(':queryable'):
            scoring_candidates.append(dict(
                selector=dict(source='real_repo', task_id=task_id, role='L2',
                              condition='sufficient_information'
                              if task_id.endswith(':sufficient_information') else 'queryable'),
                expected_candidates=REAL_REPO_CANDIDATE_COUNT,
            ))

    budget = _build_budget_plan(lw_descriptors, role_rows, real_part['rows'],
                                lw_sampling, real_sampling, scoring_candidates)
    coverage = dict(
        independent_role={role: [row['id'] for row in role_rows if row['role'] == role]
                          for role in ROLES},
        end_to_end=[row['id'] for row in lw_descriptors
                    if row['category'] == 'end_to_end_recovery'],
        bidirectional_recovery=[row['id'] for row in lw_descriptors
                                if row['requires_recovery']],
        baseline_no_gap=[row['id'] for row in lw_descriptors
                         if row['category'] == 'baseline_no_gap'],
        multi_candidate_comparison=[
            dict(state=state, candidate_count=spec['candidate_count'],
                 reason=spec['reason'])
            for state, spec in sorted(MULTI_CANDIDATE_STATES.items())
        ] + [
            dict(state='%s:%s:initial' % (task_id, role), candidate_count=REAL_REPO_CANDIDATE_COUNT,
                 reason='real-repo candidate verification/comparison')
            for task_id in real_part['task_ids'] for role in REAL_REPO_ROLES
        ],
        scoring_feedback=[dict(row['selector'], expected_candidates=row['expected_candidates']) for row in scoring_candidates],
        real_repo_completion=[row['id'] for row in real_part['rows']
                              if row['category'] == 'real_repo_completion'],
        fim_four_conditions={row['condition']: row['id'] for row in real_part['rows']
                             if row['category'] == 'fim_four_conditions'},
        primitive_use_proposal=[row['id'] for row in role_rows
                                if row['id'] == 'lw-t7:role-l2-primitive-plan'],
        data_consumption=dict(
            view_derivation='eight_views.derive_training_views',
            admission='layered_admission.admit_layered_views',
            export='eight_views.export_layered_views (offline-only)',
            consumption='training_consumption.consume_export_directory',
            formal_export_allowed=False,
            training_eligible=False,
        ),
    )
    manifest = dict(
        version=MANIFEST_VERSION,
        trial_id=TRIAL_ID,
        task_version=TASK_VERSION,
        route='lw/0.1-D+real-repo',
        training_eligible=False,
        formal_export_allowed=False,
        model_guard=dict(
            expected_school_model=EXPECTED_SCHOOL_MODEL,
            expected_provider='university',
            school_view=lw.LIGHTWEIGHT_VIEW,
            repair_provider='deepseek',
            repair_model=EXPECTED_REPAIR_MODEL,
        ),
        coverage=coverage,
        budget_plan=budget,
        gates=_build_gates_draft(),
        task_families=dict(
            lw_d=dict(
                manifest=lw_manifest,
                manifest_digest=digest(lw_manifest),
                tasks=lw_descriptors,
                manifest_version=lw_manifest['version'],
                decision_sampling=lw_sampling,
            ),
            independent_roles=dict(
                tasks=role_rows,
                digest=digest(role_rows),
            ),
            real_repo=dict(
                tasks=real_part['rows'],
                task_ids=real_part['task_ids'],
                roles=real_part['roles'],
                bundle_digest=real_part['bundle_digest'],
                fim_bundle_digest=real_part['fim_bundle_digest'],
                fim_config_path=str(fim_config_path),
                teacher_config_path=str(teacher_config_path),
                decision_sampling=real_sampling,
            ),
        ),
        stages=dict(
            lw_d=dict(manifest_digest=digest(lw_manifest),
                      total_http_limit=lwb.MAX_TOTAL_HTTP_LIMIT,
                      repair_limit=lwb.MAX_REPAIR_LIMIT,
                      decision_sampling=lw_sampling),
            independent_roles=dict(task_ids=[row['id'] for row in role_rows]),
            real_repo=dict(task_ids=real_part['task_ids'],
                           roles=real_part['roles'],
                           bundle_digest=real_part['bundle_digest'],
                           decision_sampling=real_sampling),
            scoring_feedback=dict(candidates=scoring_candidates,
                                  sample_kinds=['preference', 'optimization']),
            data_consumption=dict(include_fim_variants=True,
                                  offline_only=True,
                                  formal_export_allowed=False),
        ),
    )
    return manifest


def trial7_manifest_digest():
    """Return the deterministic public manifest digest without network calls."""
    with tempfile.TemporaryDirectory(prefix='trial7-digest-') as tmp:
        vault = Store(Path(tmp) / 'private')
        return digest(build_trial7_manifest(vault))


def preflight(*, environ=None, expected_school_model=EXPECTED_SCHOOL_MODEL,
              config_path=None):
    """Read-only model guard check; never prints or returns secret values."""
    import os
    from . import l2_ndt_experiment as ndt
    env = os.environ if environ is None else environ
    defaults = ndt.base.load_trace_defaults(config_path)
    school_model = ablation._public_model_name(env, 'school', defaults['demo_model'])
    status = ndt.base.provider_env_status(env, default_model=defaults['demo_model'])
    repair_status = status.get('repair') if isinstance(status.get('repair'), dict) else {}
    if expected_school_model and school_model != expected_school_model:
        return dict(status='BLOCKED', reason='school model mismatch',
                    school_model=school_model,
                    expected_school_model=expected_school_model,
                    env_status=dict(status=status.get('status'),
                                    missing=list(status.get('missing') or []),
                                    model_source=status.get('model_source')),
                    training_eligible=False)
    return dict(
        status='PREFLIGHT' if status.get('status') == 'READY' else 'BLOCKED',
        school_model=school_model,
        expected_school_model=expected_school_model,
        env_status=dict(status=status.get('status'),
                        missing=list(status.get('missing') or []),
                        model_source=status.get('model_source')),
        repair_status=dict(status=repair_status.get('status'),
                           missing=list(repair_status.get('missing') or []),
                           model_source=repair_status.get('model_source')),
        manifest_version=MANIFEST_VERSION,
        route='trial7-comprehensive',
        budget_plan=dict(
            overall_http_attempt_cap=105,
            lw_d_stage_total_http=lwb.MAX_TOTAL_HTTP_LIMIT,
            post_stage_school_http_cap=45,
            deepseek_repair_cap=lwb.MAX_REPAIR_LIMIT,
        ),
        training_eligible=False,
    )


def _print_summary(manifest):
    digest_value = digest(manifest)
    return dict(
        version=manifest['version'],
        trial_id=manifest['trial_id'],
        task_version=manifest['task_version'],
        manifest_digest=digest_value,
        task_counts=dict(
            lw_d=len(manifest['task_families']['lw_d']['tasks']),
            independent_roles=len(manifest['task_families']['independent_roles']['tasks']),
            real_repo=len(manifest['task_families']['real_repo']['tasks']),
        ),
        coverage=manifest['coverage'],
        budget_plan=manifest['budget_plan'],
        model_guard=manifest['model_guard'],
        training_eligible=False,
    )


def write_manifest(path):
    """Write the deterministic public manifest JSON to path and return its digest."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix='trial7-manifest-') as tmp:
        vault = Store(Path(tmp) / 'private')
        manifest = build_trial7_manifest(vault)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(manifest, ensure_ascii=False, indent=2,
                                      sort_keys=True) + '\n', encoding='utf-8')
    # Round-trip check keeps the written file's digest identical to the builder.
    parsed = json.loads(destination.read_text(encoding='utf-8'))
    if digest(parsed) != digest(manifest):
        raise ValueError('written manifest digest changed after JSON round-trip')
    return digest(manifest)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Trial-7 comprehensive offline manifest preparation')
    parser.add_argument('--print-manifest-digest', action='store_true')
    parser.add_argument('--write-manifest', default=None)
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--expected-school-model', default=EXPECTED_SCHOOL_MODEL)
    args = parser.parse_args(argv)
    if args.write_manifest:
        digest_value = write_manifest(args.write_manifest)
        print(canonical(dict(status='WRITTEN', path=args.write_manifest,
                             manifest_digest=digest_value, training_eligible=False)))
        return 0
    if args.print_manifest_digest:
        with tempfile.TemporaryDirectory(prefix='trial7-digest-') as tmp:
            vault = Store(Path(tmp) / 'private')
            manifest = build_trial7_manifest(vault)
        print(canonical(_print_summary(manifest)))
        return 0
    if args.preflight:
        result = preflight(expected_school_model=args.expected_school_model)
        print(canonical(result))
        return 0 if result['status'] == 'PREFLIGHT' else 1
    parser.error('choose --print-manifest-digest, --write-manifest or --preflight')
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
