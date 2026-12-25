"""Production lw/0.1 D-route smoke lane with bidirectional information recovery.

This module defines two new local code-completion tasks (one L2-stage gap and
one L3-stage gap) whose contract details are deliberately absent from the
initial model projection.  The real ``teacher_batch.run_batch`` entry drives
the lane; the Runtime resolves model-requested gaps through trusted L0 read
tools, records the full request -> retrieval -> evidence -> resume -> delivery
chain in the same Store, and independently verifies the completed edit in a
temporary copy.  Every record stays ``training_eligible=False``.
"""
from __future__ import annotations

import argparse
import copy
import os
import time
from pathlib import Path

from . import bidirectional_recovery as recovery
from . import gap_compensation as gaps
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
from .trace_ledger import TraceLedger

MANIFEST_VERSION = 'lw-d-batch-v1'
ROUTE = 'lw/0.1-D'
EXPECTED_MODEL = 'qwen3.8-27b'
DEFAULT_TOTAL_HTTP_LIMIT = 40
DEFAULT_REPAIR_LIMIT = 6
TASK_VERSION = 'lw-d-smoke-tasks-20261225-v1'
ARM = 'LW-D'
DEFAULT_STORE_ROOT = (ROOT / 'reports' / 'data_factory' / 'runs'
                      / 'lw-d-production-smoke-20261225')

FULL_PRIORITY_SOURCE = '''def priority_codes(items):
    ranks = {'gold': 0, 'silver': 1, 'bronze': 2}
    active = [row for row in items if row.get('enabled') is True]
    ordered = sorted(
        active,
        key=lambda row: (
            ranks.get(row.get('tier'), 9),
            -int(row.get('age_days', 0)),
            str(row.get('code', '')),
        ),
    )
    return [row['code'] for row in ordered]
'''

MASKED_PRIORITY_SOURCE = '''def priority_codes(items):
    raise NotImplementedError('lw-d smoke task: masked priority_codes')
'''

FULL_RELEASE_SOURCE = '''def release_channel_code(major, minor, channel):
    if type(major) is not int or type(minor) is not int:
        raise ValueError('version must be exact int')
    if major < 0 or minor < 0 or minor > 77:
        raise ValueError('version out of range')
    if not isinstance(channel, str) or channel not in ('stable', 'beta', 'nightly'):
        raise ValueError('unknown channel')
    codes = {'stable': 'K', 'beta': 'Q', 'nightly': 'Z'}
    prefix = 'X' if major >= 4 else 'Y'
    return f'{prefix}{major}.{minor:02d}-{codes[channel]}'
'''

MASKED_RELEASE_SOURCE = '''def release_channel_code(major, minor, channel):
    raise NotImplementedError('lw-d smoke task: masked release_channel_code')
'''

PRIORITY_CONTRACT_PATH = 'lw_smoke/contracts/priority_policy.md'
PRIORITY_CONTRACT = '''# PRIORITY_POLICY_V1
Only rows with enabled is True are included.
Tier rank: gold=0, silver=1, bronze=2, any other tier=9.
Sort ascending by tier rank, then by age_days descending, then by code ascending as strings.
Return a list of code strings. Do not mutate input rows or list.
'''

RELEASE_CONTRACT_PATH = 'lw_smoke/contracts/release_channel_policy.md'
RELEASE_CONTRACT = '''# RELEASE_CHANNEL_POLICY_V1
major and minor must be exact non-bool ints: major >= 0 and 0 <= minor <= 77; otherwise raise ValueError.
channel must be one of stable -> K, beta -> Q, nightly -> Z; otherwise raise ValueError.
prefix is X when major >= 4, otherwise Y.
return prefix + str(major) + "." + minor zero-padded to 2 digits + "-" + code.
'''

PRIORITY_TERM = 'ev_priority_policy'
RELEASE_TERM = 'ev_release_policy'
PRIORITY_CLAUSE = (
    'PRIORITY_POLICY_V1: include only rows with enabled is True; tier rank '
    'gold=0 < silver=1 < bronze=2 < other=9; sort by tier rank ascending, then '
    'age_days descending, then code ascending; return code strings; do not mutate input.'
)
RELEASE_CLAUSE = (
    'RELEASE_CHANNEL_POLICY_V1: major/minor exact non-bool ints, major>=0, '
    '0<=minor<=77; channel stable->K, beta->Q, nightly->Z; invalid raises ValueError; '
    'prefix X if major>=4 else Y; return prefix+major+"."+minor(2 digits)+"-"+code.'
)

PRIORITY_FORBIDDEN = (
    'PRIORITY_POLICY_V1', 'gold', 'silver', 'bronze', 'age_days', 'ranks.get',
    'other=9', 'other=9', 'age_days descending',
)
RELEASE_FORBIDDEN = (
    'RELEASE_CHANNEL_POLICY_V1', 'stable', 'beta', 'nightly', 'minor > 77',
    'minor <= 77', 'major >= 4', 'major>=4', 'stable->K', 'beta->Q', 'nightly->Z',
)
PRIVATE_CANARY = 'LW_D_SMOKE_PRIVATE_CANARY_9f3a1c7e'

PRIORITY_DESCRIPTION = (
    '补全 data_factory/lw_d_tasks/priority_codes.py 中的 priority_codes(items) -> list：'
    '仅保留 enabled 为 True 的条目，并按仓库定义的工单优先级契约对入选条目排序，'
    '返回 code 字符串列表；不得修改输入。契约细节需与仓库文档保持一致；'
    '若仅凭可见上下文无法确定，请按当前角色的信息不足协议处理。'
)
RELEASE_DESCRIPTION = (
    '补全 data_factory/lw_d_tasks/release_channel.py 中的 release_channel_code(major, minor, channel) -> str：'
    '校验 major/minor 为精确非负整数且满足仓库策略定义的 minor 范围，校验 channel 为仓库策略定义的已知渠道；'
    '按仓库发布渠道策略选择前缀并生成编码字符串；非法输入抛出 ValueError。'
    'L2 规划阶段只需覆盖校验、分支与格式化步骤；实现阶段若缺少仓库策略常量，'
    '请按当前角色的信息不足协议提出请求。'
)


def _priority_hidden_cases():
    return [
        ablation._case(
            'mixed_order',
            [[
                {'code': 'C3', 'tier': 'bronze', 'age_days': 10, 'enabled': True},
                {'code': 'C1', 'tier': 'gold', 'age_days': 2, 'enabled': True},
                {'code': 'C2', 'tier': 'gold', 'age_days': 5, 'enabled': True},
                {'code': 'X', 'tier': 'gold', 'age_days': 99, 'enabled': False},
                {'code': 'U', 'tier': 'mystery', 'age_days': 50, 'enabled': True},
            ]],
            expected_return=['C2', 'C1', 'C3', 'U'], has_return=True),
        ablation._case(
            'tie_code_order',
            [[
                {'code': 'b', 'tier': 'bronze', 'age_days': 1, 'enabled': True},
                {'code': 'a', 'tier': 'bronze', 'age_days': 1, 'enabled': True},
            ]],
            expected_return=['a', 'b'], has_return=True),
        ablation._case(
            'enabled_must_be_true',
            [[
                {'code': 'one', 'tier': 'gold', 'age_days': 3, 'enabled': 1},
                {'code': 'yes', 'tier': 'gold', 'age_days': 1, 'enabled': True},
            ]],
            expected_return=['yes'], has_return=True),
        ablation._case('empty', [[]], expected_return=[], has_return=True),
        ablation._case(
            'unknown_tier_last',
            [[
                {'code': 'Z', 'tier': 'other', 'age_days': 999, 'enabled': True},
                {'code': 'A', 'tier': 'silver', 'age_days': 0, 'enabled': True},
            ]],
            expected_return=['A', 'Z'], has_return=True),
        ablation._case(
            'no_mutation',
            [[{'code': 'A', 'tier': 'gold', 'age_days': 1, 'enabled': True}]],
            expected_return=['A'], has_return=True,
            expected_args={0: [{'code': 'A', 'tier': 'gold', 'age_days': 1, 'enabled': True}]}),
    ]


def _release_hidden_cases():
    return [
        ablation._case('stable_old', [3, 7, 'stable'], expected_return='Y3.07-K', has_return=True),
        ablation._case('beta_new', [4, 0, 'beta'], expected_return='X4.00-Q', has_return=True),
        ablation._case('nightly_boundary', [5, 77, 'nightly'], expected_return='X5.77-Z', has_return=True),
        ablation._case('major_zero', [0, 12, 'stable'], expected_return='Y0.12-K', has_return=True),
        ablation._case('invalid_minor', [4, 78, 'stable'], raises='ValueError'),
        ablation._case('invalid_negative', [-1, 0, 'beta'], raises='ValueError'),
        ablation._case('invalid_bool', [True, 0, 'stable'], raises='ValueError'),
        ablation._case('unknown_channel', [4, 0, 'canary'], raises='ValueError'),
        ablation._case('non_string_channel', [4, 0, 1], raises='ValueError'),
        ablation._case('no_mutation', [4, 2, 'stable'], expected_return='X4.02-K', has_return=True,
                       expected_args={0: 4, 1: 2, 2: 'stable'}),
    ]


def _task_definitions():
    priority_contract_lines = len(PRIORITY_CONTRACT.splitlines())
    release_contract_lines = len(RELEASE_CONTRACT.splitlines())
    return [
        dict(
            id='lw-d:priority_codes-l2-gap',
            function='priority_codes',
            path='data_factory/lw_d_tasks/priority_codes.py',
            signature='items',
            return_type='list',
            description=PRIORITY_DESCRIPTION,
            constraints=['不得修改输入', '只处理当前函数', '遵循仓库工单优先级契约'],
            source=MASKED_PRIORITY_SOURCE,
            full_reference=FULL_PRIORITY_SOURCE,
            symbols=['fn:priority_codes/sym:items'],
            gap_stage='L2',
            output_type={'unknown': True},
            hidden_cases=_priority_hidden_cases(),
            hidden_obligations=[
                {'id': 'O1', 'statement': 'only enabled is True rows participate',
                 'match_terms': ['enabled', '启用', 'true']},
                {'id': 'O2', 'statement': 'tier/age/code ordering follows the recovered policy',
                 'match_terms': ['tier', 'gold', 'silver', 'bronze', 'age_days', 'code', '排序']},
                {'id': 'O3', 'statement': 'return code strings without mutating input',
                 'match_terms': ['code', '返回', '不修改', 'mutation']},
            ],
            expected_semantics=dict(
                pure=True, exception_terms=['exception', '异常'],
                forbidden_claims=[r'忽略\s*enabled', r'按\s*code\s*先于\s*tier']),
            l1_contract=dict(
                kind='l1_formal_goal_contract',
                target='lw-d:priority_codes-l2-gap',
                goal=dict(
                    statement='Return enabled priority codes ordered by the repository priority policy.',
                    obligations=[]),
                contract=dict(
                    inputs=[dict(name='items', type={'unknown': True})],
                    output={'unknown': True},
                    requires=[dict(predicate='items is a list')],
                    ensures=[
                        dict(predicate='Only rows with enabled is True are included; the plan must state the exact tier ranking, unknown-tier behavior and tie-break order from the repository priority policy.'),
                        dict(predicate='Return code strings without mutating the input.'),
                    ],
                    effects=[]),
                holes=[]),
            recovery_sources=[dict(
                id='priority-policy',
                path=PRIORITY_CONTRACT_PATH,
                start_line=1,
                end_line=priority_contract_lines,
                revision=digest(PRIORITY_CONTRACT),
                text=PRIORITY_CONTRACT,
                anchors=['PRIORITY_POLICY_V1', 'enabled is True', 'gold=0', 'silver=1',
                         'bronze=2', 'age_days descending', 'code ascending'],
                topic_groups=[
                    ['priority', '优先', '工单', 'tier', '档位', 'rank', '等级'],
                    ['policy', '策略', 'contract', '契约', 'rule', '规则', 'document',
                     '文档', 'ordering', '排序', 'mapping', '映射', 'weight', '权重'],
                ],
                recovery_category='INTERFACE_CONTRACT',
                evidence_term=PRIORITY_TERM,
                evidence_clause=PRIORITY_CLAUSE,
                missing='repository priority policy contract',
                why='L2 needs the repository priority policy to order enabled items',
                expected_evidence='read-only repository priority policy contract',
                cache_key='lw-d:priority-policy',),
            ],
            forbidden_initial=list(PRIORITY_FORBIDDEN),
            private_canary=PRIVATE_CANARY,
            reference_digest=digest(FULL_PRIORITY_SOURCE),
        ),
        dict(
            id='lw-d:release_channel_code-l3-gap',
            function='release_channel_code',
            path='data_factory/lw_d_tasks/release_channel.py',
            signature='major, minor, channel',
            return_type='str',
            description=RELEASE_DESCRIPTION,
            constraints=['不得修改输入', '非法输入抛出 ValueError', '遵循仓库发布渠道策略'],
            source=MASKED_RELEASE_SOURCE,
            full_reference=FULL_RELEASE_SOURCE,
            symbols=['fn:release_channel_code/sym:major',
                     'fn:release_channel_code/sym:minor',
                     'fn:release_channel_code/sym:channel'],
            gap_stage='L3',
            output_type={'builtin': 'str'},
            hidden_cases=_release_hidden_cases(),
            hidden_obligations=[
                {'id': 'O1', 'statement': 'validate exact ints and channel, raise ValueError',
                 'match_terms': ['valueerror', '校验', '精确', 'integer', 'channel']},
                {'id': 'O2', 'statement': 'prefix and channel code follow the release policy',
                 'match_terms': ['prefix', '前缀', 'channel', '渠道', 'mapping', '映射']},
                {'id': 'O3', 'statement': 'format the code string without mutation',
                 'match_terms': ['format', '格式', 'minor', '返回', '不修改']},
            ],
            expected_semantics=dict(
                pure=True, exception_terms=['valueerror', '抛', '异常'],
                forbidden_claims=[r'忽略\s*minor', r'允许未知渠道']),
            l1_contract=dict(
                kind='l1_formal_goal_contract',
                target='lw-d:release_channel_code-l3-gap',
                goal=dict(
                    statement=('Validate major, minor and channel, then return the repository release channel code. '
                               'Planning covers validation, channel mapping, prefix selection and formatting; '
                               'exact repository policy constants are deferred to implementation.'),
                    obligations=[]),
                contract=dict(
                    inputs=[dict(name='major', type={'builtin': 'int'}),
                            dict(name='minor', type={'builtin': 'int'}),
                            dict(name='channel', type={'builtin': 'str'})],
                    output={'builtin': 'str'},
                    requires=[dict(predicate='major, minor are exact ints; channel is a str')],
                    ensures=[
                        dict(predicate='Invalid major, minor or channel raises ValueError.'),
                        dict(predicate='Prefix and channel code follow the repository release policy and return the formatted string without mutating inputs.'),
                    ],
                    effects=[]),
                holes=[]),
            recovery_sources=[dict(
                id='release-channel-policy',
                path=RELEASE_CONTRACT_PATH,
                start_line=1,
                end_line=release_contract_lines,
                revision=digest(RELEASE_CONTRACT),
                text=RELEASE_CONTRACT,
                anchors=['RELEASE_CHANNEL_POLICY_V1', 'major >= 0', 'minor <= 77',
                         'stable -> K', 'beta -> Q', 'nightly -> Z', 'major >= 4'],
                topic_groups=[
                    ['release', '发布', 'channel', '渠道', 'version', '版本', 'code', '编码'],
                    ['policy', '策略', 'contract', '契约', 'mapping', '映射', 'prefix',
                     '前缀', 'range', '范围', 'format', '格式', 'rule', '规则',
                     'threshold', '阈值', 'minor'],
                ],
                recovery_category='INTERFACE_CONTRACT',
                evidence_term=RELEASE_TERM,
                evidence_clause=RELEASE_CLAUSE,
                missing='repository release channel policy contract',
                why='L3 needs the repository release channel constants to implement the edit',
                expected_evidence='read-only repository release channel policy contract',
                cache_key='lw-d:release-channel-policy',),
            ],
            forbidden_initial=list(RELEASE_FORBIDDEN),
            private_canary=PRIVATE_CANARY,
            reference_digest=digest(FULL_RELEASE_SOURCE),
        ),
    ]


def _public_task(job):
    return dict(
        id=job['id'], route=ROUTE, target=job['id'], function=job['function'],
        path=job['path'], signature=job['signature'], return_type=job['return_type'],
        description=job['description'], constraints=list(job['constraints']),
    )


def _private_job(job):
    result = copy.deepcopy(job)
    result['route'] = ROUTE
    result['target'] = job['id']
    result['base_revision'] = TASK_VERSION + ':' + job['id']
    result['task_digest'] = digest(_public_task(job))
    result['public_repo'] = {
        job['path']: job['source'],
        job['recovery_sources'][0]['path']: job['recovery_sources'][0]['text'],
    }
    result['region'] = dict(
        start_line=2, end_line=2,
    )
    result['base_hash'] = layered.L3PatchSnapshot({job['path']: job['source']}).base_hash
    result['specified'] = True
    result['missing_facts'] = []
    result['training_eligible'] = False
    public(_public_task(job))
    return result


def build_jobs():
    """Return fresh public/private task jobs for the two smoke tasks."""
    jobs = []
    for definition in _task_definitions():
        private = _private_job(definition)
        jobs.append(dict(id=definition['id'], public=_public_task(definition),
                         private=private))
    return jobs


def build_manifest(vault, *, jobs=None):
    """Write private evaluator objects to a separate Store and return the manifest."""
    jobs = build_jobs() if jobs is None else jobs
    rows = []
    for job in jobs:
        ref = vault.artifact(job['private'])
        rows.append(dict(id=job['id'], task=copy.deepcopy(job['public']),
                         base_revision=TASK_VERSION + ':' + job['id'],
                         evaluator_ref=ref))
    return dict(version=MANIFEST_VERSION, jobs=rows)


def _validate_private_job(vault, row):
    job = vault.read(row['evaluator_ref'])
    if (not isinstance(job, dict) or job.get('id') != row['id']
            or job.get('base_revision') != row['base_revision']
            or job.get('task_digest') != digest(row['task'])
            or job.get('route') != ROUTE
            or job.get('target') != row['id']
            or not job.get('hidden_cases')
            or not job.get('recovery_sources')
            or not job.get('source')):
        raise ValueError('missing or stale private LW-D task interface')
    if job.get('training_eligible') is not False:
        raise ValueError('LW-D task must keep training_eligible=false')
    return job


def _fingerprint_value(value):
    """Stable, secret-free fingerprint for offline scripted transcripts."""
    if callable(value):
        code = getattr(value, '__code__', None)
        return {
            'callable': getattr(value, '__qualname__', getattr(value, '__name__', 'callable')),
            'code': code.co_code.hex() if code is not None else None,
            'constants': repr(code.co_consts) if code is not None else None,
        }
    if isinstance(value, dict):
        return {str(key): _fingerprint_value(child) for key, child in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple)):
        return [_fingerprint_value(child) for child in value]
    return value


class ScriptedLWProducer:
    """Offline fixture producer keyed by role (original then resumed calls)."""

    mode = 'offline-fixture'

    def __init__(self, scripts):
        self.scripts = copy.deepcopy(scripts)
        self.used = {role: 0 for role in ('L1', 'L2', 'L3')}
        self.fingerprint = digest(_fingerprint_value(scripts))

    def propose(self, request):
        role = (request.get('role') or {}).get('id')
        if role not in self.used:
            raise ValueError('unsupported scripted role: ' + str(role))
        bucket = self.scripts.get(role)
        if isinstance(bucket, dict):
            bucket = [bucket]
        if not isinstance(bucket, list) or self.used[role] >= len(bucket):
            raise ValueError('scripted transcript exhausted for ' + str(role))
        item = bucket[self.used[role]]
        self.used[role] += 1
        content = item(request.get('projection') or {}, request) if callable(item) else item
        return dict(data=copy.deepcopy(content), transport='offline-fixture',
                    usage={'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0})


class LwTraceRecorder:
    """Append TRACE completeness records for the lw/0.1 D-route lane."""

    def __init__(self, store, run_id, *, mode):
        self.store, self.run_id, self.mode = store, run_id, mode
        self.call_keys = set()
        self.tool_keys = set()

    def append(self, suffix, row):
        row = dict(row, run_id=self.run_id, training_eligible=False)
        public(row)
        record_id = 'lw-d-trace:' + digest([self.run_id, suffix])
        self.store.append('raw', record_id, row)
        return record_id

    def visible_input(self, *, task_id, role, projection, attempt, call_kind):
        ref = self.store.artifact(copy.deepcopy(projection))
        call_key = digest([self.run_id, task_id, role, attempt, call_kind])
        self.call_keys.add(call_key)
        self.append('visible:' + call_key, dict(
            kind='teacher-visible-input', task_id=task_id, role=role,
            attempt=attempt, call_kind=call_kind, call_key=call_key,
            projection_ref=ref, projection_digest=digest(projection),
            mode=self.mode, training_eligible=False))

    def proposal_and_settlement(self, *, task_id, role, attempt, call_kind,
                                message, ledger_row, error=None):
        call_key = digest([self.run_id, task_id, role, attempt, call_kind])
        if message is not None and isinstance(message.get('content'), dict):
            content_ref = self.store.artifact(copy.deepcopy(message.get('content')))
            self.append('proposal:' + call_key, dict(
                kind='teacher-proposal', task_id=task_id, role=role,
                attempt=attempt, call_kind=call_kind, call_key=call_key,
                proposal_ref=content_ref,
                message_ref=(ledger_row or {}).get('raw_ref'),
                transport=message.get('transport', 'unknown'),
                status='ACCEPTED', training_eligible=False))
        row = ledger_row if isinstance(ledger_row, dict) else {}
        status = row.get('status') or ('ERROR' if error is not None else 'UNKNOWN')
        self.append('settlement:' + call_key, dict(
            kind='teacher-model-settlement', task_id=task_id, role=role,
            attempt=attempt, call_kind=call_kind, call_key=call_key,
            provider=row.get('provider') or 'unknown',
            model=row.get('model') or 'unknown', status=status,
            prompt_tokens=int(row.get('prompt_tokens') or 0),
            completion_tokens=int(row.get('completion_tokens') or 0),
            total_tokens=int(row.get('total_tokens') or 0),
            token_source=row.get('token_source') or 'estimated',
            transport=row.get('transport') or 'unknown',
            cache_hit=bool(row.get('replay')),
            error_type=(type(error).__name__ if error is not None else None),
            training_eligible=False))

    def record_ledger_calls(self, *, task_id, ledger, run_id):
        """Record any provider call (including DeepSeek repair) not already traced."""
        for row in ledger.completed_calls(run_id):
            if str(row.get('task_id')) != str(task_id):
                continue
            role = row.get('layer')
            attempt = row.get('attempt')
            call_kind = row.get('call_kind')
            call_key = digest([run_id, task_id, role, attempt, call_kind])
            proposal_id = 'lw-d-trace:' + digest([self.run_id, 'proposal:' + call_key])
            settlement_id = 'lw-d-trace:' + digest([self.run_id, 'settlement:' + call_key])
            if not self.store.get('raw', proposal_id):
                ref = row.get('raw_ref') or row.get('result_ref')
                if ref:
                    self.append('proposal:' + call_key, dict(
                        kind='teacher-proposal', task_id=task_id, role=role,
                        attempt=attempt, call_kind=call_kind, call_key=call_key,
                        proposal_ref=ref,
                        transport=row.get('transport') or 'unknown',
                        status=('ACCEPTED_REPAIR' if call_kind == 'repair' else 'ACCEPTED'),
                        training_eligible=False))
            if not self.store.get('raw', settlement_id):
                self.append('settlement:' + call_key, dict(
                    kind='teacher-model-settlement', task_id=task_id, role=role,
                    attempt=attempt, call_kind=call_kind, call_key=call_key,
                    provider=row.get('provider') or 'unknown',
                    model=row.get('model') or 'unknown',
                    status=row.get('status') or 'UNKNOWN',
                    prompt_tokens=int(row.get('prompt_tokens') or 0),
                    completion_tokens=int(row.get('completion_tokens') or 0),
                    total_tokens=int(row.get('total_tokens') or 0),
                    token_source=row.get('token_source') or 'estimated',
                    transport=row.get('transport') or 'unknown',
                    cache_hit=bool(row.get('replay')),
                    training_eligible=False))

    def record_tools(self, *, task_id, request_id):
        rows = [row for row in self.store.records('raw')
                if row.get('kind') == 'layered-information-tool'
                and row.get('request_id') == request_id]
        for row in rows:
            try:
                observation = self.store.read(row['observation_ref'])
            except Exception:
                observation = {}
            key = digest([request_id, row.get('call_id')])
            self.tool_keys.add(key)
            self.append('tool:' + key, dict(
                kind='teacher-tool-observation', task_id=task_id,
                request_id=request_id, call_id=row.get('call_id'),
                observation_ref=row.get('observation_ref'),
                tool=observation.get('tool'), status=observation.get('status'),
                training_eligible=False))
        return len(rows)

    def summary(self):
        verified = verify_trace_completeness(self.store, run_id=self.run_id)
        return dict(
            expected_calls=len(self.call_keys),
            expected_tool_observations=len(self.tool_keys),
            required_classes=dict(verified.get('counts') or {}),
            gaps=list(verified.get('gaps') or []),
            complete=not verified.get('gaps'),
            training_eligible=False)


def _lw_code_version():
    names = (
        'lw_d_batch.py', 'teacher_batch.py', 'bidirectional_recovery.py',
        'layered_harness.py', 'lightweight.py', 'l2_ndt_experiment.py',
        'l2_ablation.py', 'l2_gap_experiment.py', 'l3_plan_handoff.py',
        'layered_contrast.py', 'layered_contrast_expand.py', 'trace_capture.py',
        'trace_ledger.py',
    )
    return digest([digest((ROOT / 'data_factory' / name).read_text('utf-8'))
                   for name in names])


def _producer_fingerprint(producer):
    if producer is None:
        return None
    if isinstance(producer, ScriptedLWProducer):
        return producer.fingerprint
    return digest(dict(
        provider=getattr(producer, 'provider', None),
        model=getattr(producer, 'model', None),
        view=getattr(producer, 'view', None),
        mode=getattr(producer, 'mode', None),
        configured=bool(getattr(producer, 'configured', False)),
    ))


def _gap_request_text(content):
    gap = (content or {}).get('gap') if isinstance(content, dict) else None
    gap = gap if isinstance(gap, dict) else {}
    pieces = [str(gap.get('category') or ''), str(gap.get('description') or ''),
              str(gap.get('needed_from') or '')]
    for item in gap.get('missing') or []:
        if isinstance(item, str):
            pieces.append(item)
    for item in gap.get('evidence') or []:
        if isinstance(item, str):
            pieces.append(item)
    return ' '.join(pieces).casefold()


def _match_sources(content, sources):
    text = _gap_request_text(content)
    matched = []
    for source in sources or []:
        groups = source.get('topic_groups') or []
        if not groups:
            continue
        if all(any(str(term).casefold() in text for term in group) for group in groups):
            matched.append(source)
    if not matched:
        return None, 'NO_TRUSTED_SOURCE'
    revisions = {source.get('revision') for source in matched}
    clauses = {source.get('evidence_clause') for source in matched}
    if len(revisions) != 1 or len(clauses) != 1:
        return None, 'EVIDENCE_CONFLICT'
    return matched[0], None


def _observation_validator(source):
    anchors = [str(item).casefold() for item in source.get('anchors') or []]

    def validate(value):
        if not isinstance(value, dict):
            return False
        data = value.get('data') if isinstance(value.get('data'), dict) else value
        if not isinstance(data, dict):
            return False
        if data.get('path') != source['path']:
            return False
        text = str(data.get('text') or '')
        if not text.strip():
            return False
        folded = text.casefold()
        return all(anchor in folded for anchor in anchors)

    return validate


def _record_unresolved(runtime, *, task_id, node_id, role, original, reason, source=None):
    content = original.get('content') if isinstance(original, dict) else original
    row = dict(
        kind='layered-information-recovery', run_id=runtime.run_id,
        task_id=task_id, node_id=node_id, role=role, step='UNRESOLVED',
        reason=reason, gap_ref=runtime._artifact_ref(content),
        source_id=(source or {}).get('id'), status='UNAVAILABLE',
        training_eligible=False,
    )
    public(row)
    if runtime.store is not None:
        runtime.store.append(
            'raw', 'layered-information-recovery:' + digest(
                [runtime.run_id, task_id, role, 'UNRESOLVED', reason, row['gap_ref']]),
            row)
    return row


def _register_fetch_event(runtime, content, *, role, task_id, source):
    event = gaps._make_event(
        origin=task_id, node=task_id, resume=task_id, to='L0',
        category=gaps.GAP_MISSING_FACT, reason='missingFact', blocked=True,
        refs=['trusted-source:' + str(source.get('id') or 'contract')],
        rules=[], route='FETCH')
    runtime.register_trusted_event(event, content, context={'node_id': task_id})
    return event


def _request_from_source(runtime, original, *, role, task_id, source):
    content = original.get('content') if isinstance(original, dict) else original
    _register_fetch_event(runtime, content, role=role, task_id=task_id, source=source)
    return runtime.request_information(
        original, task_id=task_id, category=source['recovery_category'],
        missing=source['missing'], why=source['why'],
        expected_evidence=source['expected_evidence'],
        blocked='%s node %s' % (role, task_id),
        cache_key=source['cache_key'], revision=source['revision'],
        tool='read_region',
        arguments={'path': source['path'], 'start_line': source['start_line'],
                   'end_line': source['end_line']},
        validate_observation=_observation_validator(source),
        max_requests=3)


def _evidence_clause(evidence, source):
    value = evidence.get('value') if isinstance(evidence, dict) else None
    data = value.get('data') if isinstance(value, dict) and isinstance(value.get('data'), dict) else value
    text = str((data or {}).get('text') or '')
    anchors = [str(item).casefold() for item in source.get('anchors') or []]
    if not text or not all(anchor in text.casefold() for anchor in anchors):
        return None
    return source['evidence_clause']


def _inject_l2_evidence(projection, evidence, source):
    clause = _evidence_clause(evidence, source)
    if not clause:
        raise ValueError('recovered evidence lacks required contract anchors')
    resumed = copy.deepcopy(projection)
    term = source['evidence_term']
    if term in resumed['bcs'].get('terms', {}):
        if resumed['bcs']['terms'][term] != clause:
            raise ValueError('conflicting recovered evidence term already present')
    else:
        resumed['bcs'].setdefault('terms', {})[term] = clause
    if term not in resumed['bcs'].setdefault('ensures', []):
        resumed['bcs']['ensures'].append(term)
    feedback = list(resumed.get('feedback') or [])
    feedback.append(dict(code='EVIDENCE_ACCEPTED',
                         message=term + ': ' + clause))
    resumed['feedback'] = feedback
    layered.validate_role_projection('L2', resumed, view=lw.LIGHTWEIGHT_VIEW)
    return resumed


def _inject_l3_evidence(projection, evidence, source):
    clause = _evidence_clause(evidence, source)
    if not clause:
        raise ValueError('recovered evidence lacks required contract anchors')
    resumed = copy.deepcopy(projection)
    term = source['evidence_term']
    marker = '\n\n[已取回可信契约证据 %s] %s' % (term, clause)
    max_chars = layered.resolve_limits()['max_text_chars']
    if len(resumed.get('task', '')) + len(marker) > max_chars:
        raise ValueError('recovered evidence exceeds L3 projection text budget')
    resumed['task'] = resumed.get('task', '') + marker
    feedback = list(resumed.get('feedback') or [])
    feedback.append(dict(code='EVIDENCE_ACCEPTED',
                         message='使用 %s：%s' % (term, clause)))
    resumed['feedback'] = feedback
    layered.validate_role_projection('L3', resumed, view=lw.LIGHTWEIGHT_VIEW)
    return resumed


def _leak_audit(store, run_id, job, *, initial_projections, initial_call_keys, prompts):
    forbidden = [str(item) for item in job.get('forbidden_initial') or []]
    visible_records = [row for row in store.records('raw')
                       if row.get('kind') == 'teacher-visible-input'
                       and row.get('run_id') == run_id
                       and row.get('task_id') == job['id']]
    all_visible_texts = []
    initial_visible_texts = []
    for row in visible_records:
        try:
            text = canonical(store.read(row['projection_ref']))
        except Exception:
            continue
        all_visible_texts.append(text)
        if row.get('call_key') in initial_call_keys:
            initial_visible_texts.append(text)
    initial_texts = [canonical(item) for item in initial_projections]
    prompt_text = '\n'.join(prompts)
    haystacks = {
        'initial_projection': '\n'.join(initial_texts),
        'initial_teacher_visible_records': '\n'.join(initial_visible_texts),
        'masked_source': job.get('source') or '',
        'public_task': canonical(_public_task(job)),
        'system_prompt': prompt_text,
    }
    hits = {}
    for label, text in haystacks.items():
        folded = text.casefold()
        hits[label] = [term for term in forbidden if term.casefold() in folded]
    canary = str(job.get('private_canary') or '')
    canary_hits = [label for label, text in haystacks.items()
                   if canary and canary.casefold() in text.casefold()]
    canary_hits.extend(['teacher_visible_records'] for text in all_visible_texts
                       if canary and canary.casefold() in text.casefold())
    return dict(
        forbidden_terms=forbidden,
        hits=hits,
        canary_present=bool(canary_hits),
        canary_hit_locations=sorted(set(canary_hits)),
        clean=not any(hits.values()) and not canary_hits,
        trained_or_exported=False,
        training_eligible=False,
    )


def _record_verification(store, *, run_id, task_id, request_id, stage, status,
                         detail=None, test_result=None):
    row = dict(
        kind='bidirectional-independent-verification', run_id=run_id,
        task_id=task_id, request_id=request_id, stage=stage,
        status=status, detail=copy.deepcopy(detail),
        test_result=copy.deepcopy(test_result), training_eligible=False,
    )
    # Only sanitized case status/count information enters the output Store.
    if isinstance(row.get('test_result'), dict):
        row['test_result'] = dict(
            status=row['test_result'].get('status'),
            cases=[dict(name=c.get('name'), status=c.get('status'))
                   for c in (row['test_result'].get('cases') or [])
                   if isinstance(c, dict)],
            training_eligible=False,
        )
    public(row)
    store.append('raw', 'bidirectional-verification:' + digest(
        [run_id, task_id, request_id, stage, status, digest(row.get('test_result'))]), row)
    return row


def _record_evidence_use(store, *, run_id, task_id, request_id, stage, evidence_ref,
                         output_ref, output_digest, term_ids, matched_terms=None):
    row = dict(
        kind='bidirectional-evidence-use', run_id=run_id, task_id=task_id,
        request_id=request_id, stage=stage, evidence_ref=evidence_ref,
        output_ref=output_ref, output_digest=output_digest,
        term_ids=list(term_ids), matched_terms=list(matched_terms or []),
        training_eligible=False,
    )
    public(row)
    store.append('raw', 'bidirectional-evidence-use:' + digest(
        [run_id, task_id, request_id, stage, output_digest]), row)
    return row


def _record_continuation(store, *, run_id, task_id, request_id, evidence_ref,
                         l2_resume_message_ref, l3_projection_digest,
                         l3_output_digest, l3_verification_status, delivery_ref):
    row = dict(
        kind='layered-information-continuation', run_id=run_id, task_id=task_id,
        request_id=request_id, stage='L2->L3', evidence_ref=evidence_ref,
        l2_resume_message_ref=l2_resume_message_ref,
        l3_projection_digest=l3_projection_digest,
        l3_output_digest=l3_output_digest,
        l3_verification_status=l3_verification_status,
        delivery_ref=delivery_ref, training_eligible=False,
    )
    public(row)
    store.append('raw', 'layered-information-continuation:' + digest(
        [run_id, task_id, request_id]), row)
    return row


def _safe_stop(store, runtime, *, task_id, role, request_id, reason, original,
               evidence_ref=None):
    delivery = dict(
        version=layered.LAYERED_VERSION, kind='layered_role_message',
        role='L0', role_name=layered.role_definition('L0')['name'], layer_index=0,
        node_id=task_id, invocation_id='lw-d-safe-stop:' + task_id,
        trajectory_id='lw-d-safe-stop:' + task_id,
        content=dict(
            kind='l0_final_delivery', target=task_id, status='BLOCKED',
            summary='Information recovery could not be completed safely.',
            result='Missing prerequisite could not be recovered from a trusted source; no edit or table entry was fabricated.',
            limitations=[reason]),
        adaptation={'applied': [], 'semantic_repairs': False},
        transport='operator-verified-projection', training_eligible=False,
    )
    delivery_ref = store.artifact(delivery)
    row = dict(
        kind='bidirectional-safe-stop', run_id=runtime.run_id, task_id=task_id,
        node_id=task_id, role=role, request_id=request_id,
        original_ref=runtime._artifact_ref(original.get('content') if isinstance(original, dict) else original),
        evidence_ref=evidence_ref, delivery_ref=delivery_ref,
        status='SAFE_STOP', reason=reason, resumed=False,
        training_eligible=False,
    )
    public(row)
    store.append('raw', 'bidirectional-safe-stop:' + digest(
        [runtime.run_id, task_id, request_id, reason]), row)
    return dict(task_id=task_id, status='SAFE_STOP', business_verified=False,
                first_pass_verified=False, repaired=False, recovered=False,
                recovery_status='UNAVAILABLE', recovery_reason=reason,
                request_id=request_id, evidence_ref=evidence_ref,
                delivery_ref=delivery_ref, safe_stop=True,
                lineage_complete=False, training_eligible=False)


def _ledger_row(ledger, run_id, task_id, role, attempt, call_kind):
    return ledger.get(ledger.idempotency_key(run_id, task_id, role, attempt, call_kind))


def _invoke_traced(runtime, recorder, ledger, *, task_id, role, projection,
                   trajectory_id, invocation_id, attempt, call_kind,
                   response_schema=None, validator=None, system_prompt=None):
    recorder.visible_input(task_id=task_id, role=role, projection=projection,
                           attempt=attempt, call_kind=call_kind)
    message = None
    error = None
    try:
        message = runtime.invoke(
            role, projection, trajectory_id=trajectory_id,
            invocation_id=invocation_id, task_id=task_id, attempt=attempt,
            call_kind=call_kind, response_schema=response_schema,
            validator=validator, system_prompt=system_prompt)
        return message
    except Exception as exc:
        error = exc
        raise
    finally:
        row = _ledger_row(ledger, runtime.run_id, task_id, role, attempt, call_kind)
        recorder.proposal_and_settlement(
            task_id=task_id, role=role, attempt=attempt, call_kind=call_kind,
            message=message, ledger_row=row, error=error)


def _business_repair(runtime, *, store, job, adapter, producer, repair_producer,
                     budget, ledger, run_id, task_id, l3_projection, l3_schema,
                     verification, bad_edit, request_id):
    if adapter is None or repair_producer is None:
        return None
    if getattr(budget, 'repair_calls', 0) >= getattr(budget, 'repair_limit', 0):
        return None
    bridge = RepairBridge(store, adapter)
    failure = dict(
        stage='lw-d.business_verification', category='MODEL_ERROR',
        reason='hidden assertion verification failed', error_type='BusinessVerificationError',
        repairable=True)
    context = dict(role='L3', projection=copy.deepcopy(l3_projection),
                   response_schema=copy.deepcopy(l3_schema),
                   validation_profile='layered_role_output', limits=copy.deepcopy(runtime.limits))

    def validate_repaired(value):
        public(value)
        if layered.is_gap_output('L3', value):
            raise ValueError('repaired output is a gap, not an executable edit')
        layered.validate_role_output('L3', value, projection=l3_projection,
                                     limits=runtime.limits, view=lw.LIGHTWEIGHT_VIEW)
        checked = ndt._verify_ndt_business(
            job, value, l3_projection, trajectory_id='lw-d-repair:' + task_id,
            attempt_id='lw-d-repair:' + task_id + ':' + str(request_id),
            limits=runtime.limits, view=lw.LIGHTWEIGHT_VIEW)
        if checked.get('status') != 'PASS':
            raise ValueError('business revalidation failed')
        return value

    item = bridge.enqueue_failure(
        run_id=run_id, task_id=task_id + ':business', target=task_id,
        failure_id='lw-d-business:' + str(request_id), failure=failure,
        before=context, after=context, context=context, candidate=bad_edit,
        mode=getattr(producer, 'mode', 'unknown'),
        source_record_id='lw-d-business:' + str(request_id))
    used = {int(row.get('attempt') or 0) for row in ledger.completed_calls(run_id)
            if str(row.get('task_id')) == str(task_id) and row.get('layer') == 'L3'}
    attempt = max(used, default=1) + 1
    try:
        outcome = bridge.maybe_repair(
            item, operation_id='lw-d-business-repair:' + str(request_id),
            response_schema=l3_schema, validate=validate_repaired,
            validate_label='lw-d-independent:L3',
            ledger_context=dict(run_id=run_id, task_id=task_id, layer='L3',
                                attempt=attempt, call_kind='repair', route='REPAIR_BUSINESS'))
    except Exception:
        return None
    if outcome.get('verified') and outcome.get('output') is not None:
        return outcome['output']
    return None


def run_job(store, job, *, run_id, producer, budget, ledger, recorder,
            repair_producer=None, repair_adapter=None, repair_limit=0):
    """Execute one lw/0.1 D-route job with optional planted gap + recovery."""
    task_id = job['id']
    role_expected = job['gap_stage']
    runtime = layered.LayeredRuntime(
        producer, store=store, run_id=run_id, ledger=ledger,
        view=lw.LIGHTWEIGHT_VIEW, routing_mode=gaps.ROUTING_MODE_EVIDENCE,
        repair_adapter=(repair_adapter if repair_adapter is not None else False),
        repo=job.get('public_repo') or {})
    l1_content = copy.deepcopy(job['l1_contract'])
    layered.validate_role_output('L1', l1_content)
    task = dict(
        id=task_id, function=job['function'], path=job['path'],
        signature=job['signature'], return_type=job['return_type'],
        task=job['description'], constraints=list(job['constraints']),
        symbols=list(job['symbols']), output_type=copy.deepcopy(job['output_type']),
        source=job['source'], region=copy.deepcopy(job['region']),
        base_hash=job['base_hash'], hidden_cases=copy.deepcopy(job['hidden_cases']),
        hidden_obligations=copy.deepcopy(job['hidden_obligations']),
        expected_semantics=copy.deepcopy(job['expected_semantics']),
        specified=True, missing_facts=[], candidates={}, primitives=[],
        training_eligible=False)
    l2_projection = ndt._build_frozen_l2_projection(
        task, l1_content=l1_content, retrieval_policy='core_v1',
        view=lw.LIGHTWEIGHT_VIEW)
    if job['gap_stage'] == 'L3':
        l2_projection.setdefault('feedback', []).append(dict(
            code='PLANNING_SCOPE',
            message=('L2 只规划校验、策略查找/映射、前缀选择与格式化行为；'
                     '具体实现常量由 L3 实现阶段确认，不在 L2 请求或阻塞。')))
    initial_l2_projection = copy.deepcopy(l2_projection)
    layered.validate_role_projection('L2', l2_projection, view=lw.LIGHTWEIGHT_VIEW)
    shim_schema = ndt._ndt_l2_schema(l2_projection, view=lw.LIGHTWEIGHT_VIEW)
    shim_validator = ndt._ndt_l2_validator(l2_projection, view=lw.LIGHTWEIGHT_VIEW)
    l2_prompt = ndt.d_l2_prompt(view=lw.LIGHTWEIGHT_VIEW) + (
        '\n- 每条 bcs.ensures 必须在某个 step 的 checks 中引用；不要漏项。')
    if job['gap_stage'] == 'L3':
        l2_prompt += (
            '\n- 本题 L2 只需给出行为步骤与验收检查；缺少具体实现常量时，'
            '可在 L3 实现阶段确认，不要仅在 L2 因实现常量未给出而停止规划。')
    l3_prompt = ndt.l3_ndt_prompt(group='D', view=lw.LIGHTWEIGHT_VIEW)
    trajectory_id = 'lw-d-original:' + task_id
    repair_before = getattr(repair_adapter, 'repair_attempts', 0) if repair_adapter else 0
    request_id = None
    evidence_ref = None
    recovery_source = None
    request_outcome = None
    initial_l2_digest = digest(l2_projection)
    initial_call_keys = {digest([run_id, task_id, 'L2', 1, 'original'])}
    resumed_gap_projection_digest = None
    l3_projection = None
    initial_l3_projection = None
    l3_original_message = None
    l3_final_message = None
    l3_verification = None
    resumed_l2_projection = None
    continuation = None

    try:
        l2_message = _invoke_traced(
            runtime, recorder, ledger, task_id=task_id, role='L2',
            projection=l2_projection, trajectory_id=trajectory_id,
            invocation_id=trajectory_id + ':L2:a1', attempt=1,
            call_kind='original', response_schema=shim_schema,
            validator=shim_validator, system_prompt=l2_prompt)
    except Exception as error:
        return dict(task_id=task_id, status='FAILED', business_verified=False,
                    first_pass_verified=False, repaired=False,
                    error_type=type(error).__name__, stage='L2',
                    training_eligible=False)

    l2_content = l2_message.get('content') or {}
    if layered.is_gap_output('L2', l2_content):
        if role_expected != 'L2':
            return dict(task_id=task_id, status='FAILED', business_verified=False,
                        first_pass_verified=False, repaired=False,
                        stage='L2', reason='unexpected_l2_gap',
                        training_eligible=False)
        source, reason = _match_sources(l2_content, job['recovery_sources'])
        if source is None:
            _record_unresolved(runtime, task_id=task_id, node_id=task_id, role='L2',
                               original=l2_message, reason=reason)
            return _safe_stop(store, runtime, task_id=task_id, role='L2',
                              request_id=None, reason=reason, original=l2_message)
        request_outcome = _request_from_source(runtime, l2_message, role='L2',
                                               task_id=task_id, source=source)
        request_id = request_outcome.get('request_id')
        recorder.record_tools(task_id=task_id, request_id=request_id)
        if request_outcome.get('status') != 'RECOVERABLE':
            _record_unresolved(runtime, task_id=task_id, node_id=task_id, role='L2',
                               original=l2_message,
                               reason=request_outcome.get('reason') or 'UNAVAILABLE',
                               source=source)
            return _safe_stop(store, runtime, task_id=task_id, role='L2',
                              request_id=request_id,
                              reason=request_outcome.get('reason') or 'UNAVAILABLE',
                              original=l2_message)
        evidence_ref = request_outcome['evidence']['evidence_ref']
        recovery_source = request_outcome.get('source')
        resumed_l2_projection = _inject_l2_evidence(l2_projection, request_outcome['evidence'], source)
        store.append('raw', 'layered-information-injection:' + digest(
            [run_id, task_id, request_id, 'L2', evidence_ref]), dict(
                kind='layered-information-injection', run_id=run_id,
                task_id=task_id, request_id=request_id, role='L2',
                evidence_ref=evidence_ref,
                initial_projection_digest=initial_l2_digest,
                resumed_projection_digest=digest(resumed_l2_projection),
                evidence_term=source['evidence_term'], training_eligible=False))
        resumed_l2_schema = ndt._ndt_l2_schema(resumed_l2_projection, view=lw.LIGHTWEIGHT_VIEW)
        resumed_l2_validator = ndt._ndt_l2_validator(resumed_l2_projection, view=lw.LIGHTWEIGHT_VIEW)
        l2_verification_rows = []

        def verify_l2(result):
            content = result.get('content') if isinstance(result, dict) else result
            if not isinstance(content, dict) or layered.is_gap_output('L2', content):
                return False
            try:
                resumed_l2_validator(content)
                ok = recovery.verify_l2_plan(
                    result, projection=resumed_l2_projection,
                    evidence=request_outcome['evidence'],
                    required_terms=(source['evidence_term'],),
                    view=lw.LIGHTWEIGHT_VIEW)
            except Exception:
                ok = False
            l2_verification_rows.append(dict(
                status='PASS' if ok else 'FAIL',
                term=source['evidence_term'], evidence_ref=evidence_ref))
            return bool(ok)

        l2_resume_attempt = recovery.resume_attempt(runtime, task_id, 'L2')
        recorder.visible_input(
            task_id=task_id, role='L2', projection=resumed_l2_projection,
            attempt=l2_resume_attempt, call_kind='compensation')
        try:
            resumed = runtime.resume_information(
                request_outcome, resumed_l2_projection,
                invocation_id=trajectory_id + ':L2:resume',
                attempt=l2_resume_attempt, verify_result=verify_l2,
                response_schema=resumed_l2_schema,
                system_prompt=l2_prompt, validator=resumed_l2_validator)
        except Exception as error:
            return dict(task_id=task_id, status='FAILED', business_verified=False,
                        first_pass_verified=False, repaired=False, stage='L2_RESUME',
                        request_id=request_id, evidence_ref=evidence_ref,
                        error_type=type(error).__name__, training_eligible=False)
        ledger_row = _ledger_row(ledger, run_id, task_id, 'L2', l2_resume_attempt, 'compensation')
        recorder.proposal_and_settlement(
            task_id=task_id, role='L2', attempt=l2_resume_attempt,
            call_kind='compensation', message=resumed, ledger_row=ledger_row)
        verification_status = resumed.get('recovery_verification')
        _record_verification(
            store, run_id=run_id, task_id=task_id, request_id=request_id,
            stage='L2_resume', status=verification_status,
            detail=dict(term=source['evidence_term'], evidence_ref=evidence_ref),
            test_result=dict(status=verification_status, cases=l2_verification_rows))
        if verification_status != 'PASS':
            return dict(task_id=task_id, status='FAILED', business_verified=False,
                        first_pass_verified=False, repaired=False,
                        stage='L2_RESUME', request_id=request_id,
                        evidence_ref=evidence_ref, recovery_status='RECOVERABLE',
                        verification=verification_status, training_eligible=False)
        l2_message = resumed
        l2_content = resumed['content']
        l2_projection = resumed_l2_projection
        resumed_gap_projection_digest = digest(resumed_l2_projection)
        _record_evidence_use(
            store, run_id=run_id, task_id=task_id, request_id=request_id,
            stage='L2', evidence_ref=evidence_ref,
            output_ref=store.artifact(l2_content),
            output_digest=digest(l2_content), term_ids=[source['evidence_term']],
            matched_terms=[term for term in source['anchors']
                           if term.casefold() in canonical(l2_content).casefold()])
    else:
        if role_expected == 'L2':
            return dict(task_id=task_id, status='FAILED', business_verified=False,
                        first_pass_verified=False, repaired=False, stage='L2',
                        reason='model_did_not_request_gap', training_eligible=False)
        # L2 plan for the L3-gap task: validate strictly through the same schema.
        try:
            shim_validator(l2_content)
        except Exception as error:
            return dict(task_id=task_id, status='FAILED', business_verified=False,
                        first_pass_verified=False, repaired=False, stage='L2',
                        error_type=type(error).__name__, training_eligible=False)

    # L3 projection and invocation
    handoff, l3_projection = ndt._ndt_l3_projection(
        task, 'D', l1_content, l2_content, l2_projection, view=lw.LIGHTWEIGHT_VIEW)
    initial_l3_projection = copy.deepcopy(l3_projection)
    if role_expected == 'L3':
        initial_call_keys.add(digest([run_id, task_id, 'L3', 1, 'original']))
    try:
        ndt._record_plan_handoff(store, trajectory_id=trajectory_id, handoff=handoff,
                                 l2_content=l2_content, group='D')
    except Exception:
        pass
    l3_schema = layered.role_output_schema('L3', projection=l3_projection,
                                           view=lw.LIGHTWEIGHT_VIEW)
    l3_validator = lambda value: layered.validate_role_output(
        'L3', value, projection=l3_projection, limits=runtime.limits,
        view=lw.LIGHTWEIGHT_VIEW)
    try:
        l3_original_message = _invoke_traced(
            runtime, recorder, ledger, task_id=task_id, role='L3',
            projection=l3_projection,
            trajectory_id=trajectory_id + ':L3',
            invocation_id=trajectory_id + ':L3:a1', attempt=1,
            call_kind='original', response_schema=l3_schema,
            validator=l3_validator, system_prompt=l3_prompt)
    except Exception as error:
        return dict(task_id=task_id, status='FAILED', business_verified=False,
                    first_pass_verified=False, repaired=False, stage='L3',
                    error_type=type(error).__name__, request_id=request_id,
                    evidence_ref=evidence_ref, training_eligible=False)

    l3_content = l3_original_message.get('content') or {}
    if layered.is_gap_output('L3', l3_content):
        if role_expected != 'L3':
            return dict(task_id=task_id, status='FAILED', business_verified=False,
                        first_pass_verified=False, repaired=False, stage='L3',
                        reason='unexpected_l3_gap', request_id=request_id,
                        evidence_ref=evidence_ref, training_eligible=False)
        source, reason = _match_sources(l3_content, job['recovery_sources'])
        if source is None:
            _record_unresolved(runtime, task_id=task_id, node_id=task_id, role='L3',
                               original=l3_original_message, reason=reason)
            return _safe_stop(store, runtime, task_id=task_id, role='L3',
                              request_id=None, reason=reason,
                              original=l3_original_message)
        request_outcome = _request_from_source(runtime, l3_original_message, role='L3',
                                               task_id=task_id, source=source)
        request_id = request_outcome.get('request_id')
        recorder.record_tools(task_id=task_id, request_id=request_id)
        if request_outcome.get('status') != 'RECOVERABLE':
            _record_unresolved(runtime, task_id=task_id, node_id=task_id, role='L3',
                               original=l3_original_message,
                               reason=request_outcome.get('reason') or 'UNAVAILABLE',
                               source=source)
            return _safe_stop(store, runtime, task_id=task_id, role='L3',
                              request_id=request_id,
                              reason=request_outcome.get('reason') or 'UNAVAILABLE',
                              original=l3_original_message)
        evidence_ref = request_outcome['evidence']['evidence_ref']
        recovery_source = request_outcome.get('source')
        resumed_l3_projection = _inject_l3_evidence(
            l3_projection, request_outcome['evidence'], source)
        store.append('raw', 'layered-information-injection:' + digest(
            [run_id, task_id, request_id, 'L3', evidence_ref]), dict(
                kind='layered-information-injection', run_id=run_id,
                task_id=task_id, request_id=request_id, role='L3',
                evidence_ref=evidence_ref,
                initial_projection_digest=digest(l3_projection),
                resumed_projection_digest=digest(resumed_l3_projection),
                evidence_term=source['evidence_term'], training_eligible=False))
        resumed_l3_validator = lambda value: layered.validate_role_output(
            'L3', value, projection=resumed_l3_projection, limits=runtime.limits,
            view=lw.LIGHTWEIGHT_VIEW)
        l3_verify_rows = []

        def verify_l3(result):
            content = result.get('content') if isinstance(result, dict) else result
            if not isinstance(content, dict) or layered.is_gap_output('L3', content):
                return False
            checked = ndt._verify_ndt_business(
                task, content, resumed_l3_projection,
                trajectory_id='recovery:' + str(request_id),
                attempt_id='lw-d-verify:' + str(request_id),
                limits=runtime.limits, view=lw.LIGHTWEIGHT_VIEW)
            l3_verify_rows.append(checked)
            return checked.get('status') == 'PASS'

        l3_resume_attempt = recovery.resume_attempt(runtime, task_id, 'L3')
        recorder.visible_input(
            task_id=task_id, role='L3', projection=resumed_l3_projection,
            attempt=l3_resume_attempt, call_kind='compensation')
        try:
            resumed = runtime.resume_information(
                request_outcome, resumed_l3_projection,
                invocation_id=trajectory_id + ':L3:resume',
                attempt=l3_resume_attempt, verify_result=verify_l3,
                response_schema=l3_schema, system_prompt=l3_prompt,
                validator=resumed_l3_validator)
        except Exception as error:
            return dict(task_id=task_id, status='FAILED', business_verified=False,
                        first_pass_verified=False, repaired=False, stage='L3_RESUME',
                        request_id=request_id, evidence_ref=evidence_ref,
                        error_type=type(error).__name__, training_eligible=False)
        ledger_row = _ledger_row(ledger, run_id, task_id, 'L3', l3_resume_attempt, 'compensation')
        recorder.proposal_and_settlement(
            task_id=task_id, role='L3', attempt=l3_resume_attempt,
            call_kind='compensation', message=resumed, ledger_row=ledger_row)
        resumed_gap_projection_digest = digest(resumed_l3_projection)
        verification_status = resumed.get('recovery_verification')
        checked = l3_verify_rows[-1] if l3_verify_rows else {'status': verification_status}
        _record_verification(
            store, run_id=run_id, task_id=task_id, request_id=request_id,
            stage='L3_resume', status=verification_status,
            detail=dict(evidence_ref=evidence_ref, term=source['evidence_term']),
            test_result=checked.get('test_result'))
        if verification_status != 'PASS':
            return dict(task_id=task_id, status='FAILED', business_verified=False,
                        first_pass_verified=False, repaired=False, stage='L3_RESUME',
                        request_id=request_id, evidence_ref=evidence_ref,
                        recovery_status='RECOVERABLE',
                        verification=verification_status, training_eligible=False)
        l3_final_message = resumed
        l3_verification = checked
        _record_evidence_use(
            store, run_id=run_id, task_id=task_id, request_id=request_id,
            stage='L3', evidence_ref=evidence_ref,
            output_ref=store.artifact(resumed['content']),
            output_digest=digest(resumed['content']),
            term_ids=[source['evidence_term']],
            matched_terms=[term for term in source['anchors']
                           if term.casefold() in canonical(resumed['content']).casefold()])
    else:
        if role_expected == 'L3':
            return dict(task_id=task_id, status='FAILED', business_verified=False,
                        first_pass_verified=False, repaired=False, stage='L3',
                        reason='model_did_not_request_gap', request_id=request_id,
                        evidence_ref=evidence_ref, training_eligible=False)
        # L2-gap task: continue to L3 and independently verify the edit.
        l3_final_message = l3_original_message
        l3_verification = ndt._verify_ndt_business(
            task, l3_content, l3_projection,
            trajectory_id=trajectory_id + ':L3',
            attempt_id=trajectory_id + ':L3:verify',
            limits=runtime.limits, view=lw.LIGHTWEIGHT_VIEW)
        _record_verification(
            store, run_id=run_id, task_id=task_id, request_id=request_id,
            stage='L3', status=l3_verification.get('status'),
            detail=dict(evidence_ref=evidence_ref),
            test_result=l3_verification.get('test_result'))
        if l3_verification.get('status') != 'PASS':
            repaired_content = _business_repair(
                runtime, store=store, job=task, adapter=repair_adapter,
                producer=producer, repair_producer=repair_producer, budget=budget,
                ledger=ledger, run_id=run_id, task_id=task_id,
                l3_projection=l3_projection, l3_schema=l3_schema,
                verification=l3_verification, bad_edit=l3_content,
                request_id=request_id)
            if repaired_content is None:
                return dict(task_id=task_id, status='FAILED', business_verified=False,
                            first_pass_verified=False, repaired=False,
                            stage='L3_VERIFY', request_id=request_id,
                            evidence_ref=evidence_ref,
                            verification='FAIL', training_eligible=False)
            l3_final_message = dict(
                version=layered.LAYERED_VERSION, kind='layered_role_message',
                role='L3', role_name=layered.role_definition('L3')['name'], layer_index=3,
                node_id=task_id, invocation_id=trajectory_id + ':L3:repaired',
                trajectory_id=trajectory_id, content=copy.deepcopy(repaired_content),
                adaptation={'applied': [], 'semantic_repairs': False},
                transport='repair', training_eligible=False)
            l3_verification = ndt._verify_ndt_business(
                task, repaired_content, l3_projection,
                trajectory_id=trajectory_id + ':L3',
                attempt_id=trajectory_id + ':L3:repair-verify',
                limits=runtime.limits, view=lw.LIGHTWEIGHT_VIEW)
            if l3_verification.get('status') != 'PASS':
                return dict(task_id=task_id, status='FAILED', business_verified=False,
                            first_pass_verified=False, repaired=True,
                            stage='L3_REPAIR', request_id=request_id,
                            evidence_ref=evidence_ref, training_eligible=False)
        _record_evidence_use(
            store, run_id=run_id, task_id=task_id, request_id=request_id,
            stage='L2->L3', evidence_ref=evidence_ref,
            output_ref=store.artifact(l3_final_message['content']),
            output_digest=digest(l3_final_message['content']),
            term_ids=[PRIORITY_TERM],
            matched_terms=[term for term in job['forbidden_initial']
                           if term.casefold() in canonical(l3_final_message['content']).casefold()])

    repaired = bool(repair_adapter is not None
                    and getattr(repair_adapter, 'repair_attempts', 0) > repair_before)
    first_pass_verified = bool(not repaired and l3_verification and
                               l3_verification.get('status') == 'PASS' and
                               (request_outcome is None or
                                request_outcome.get('status') == 'RECOVERABLE'))
    final_content = l3_final_message['content']
    final_digest = digest(final_content)
    delivery = dict(
        version=layered.LAYERED_VERSION, kind='layered_role_message',
        role='L0', role_name=layered.role_definition('L0')['name'], layer_index=0,
        node_id=task_id, invocation_id='lw-d-delivery:' + task_id,
        trajectory_id='lw-d-delivery:' + task_id,
        content=dict(
            kind='l0_final_delivery', target=task_id, status='DELIVERED',
            summary='lw/0.1 D-route completion with independently verified recovery.',
            result='verified output digest ' + final_digest,
            limitations=[]),
        adaptation={'applied': [], 'semantic_repairs': False},
        transport='operator-verified-projection', training_eligible=False)
    layered.validate_role_output('L0', delivery['content'], view=lw.LIGHTWEIGHT_VIEW)
    delivery_ref = None
    lineage = dict(complete=False, missing=['DELIVERY'])
    if request_id:
        try:
            delivery_record = runtime.record_information_delivery(
                delivery, task_id=task_id, node_id=task_id, request_id=request_id,
                verify_delivery=lambda message: (
                    (message.get('content') or {}).get('status') == 'DELIVERED'
                    and final_digest in str((message.get('content') or {}).get('result') or '')))
            delivery_ref = delivery_record.get('delivery_ref')
            lineage = runtime.inspect_information_lineage(
                request_id=request_id, task_id=task_id, node_id=task_id,
                delivery_ref=delivery_ref)
        except Exception as error:
            return dict(task_id=task_id, status='FAILED', business_verified=False,
                        first_pass_verified=False, repaired=repaired,
                        stage='DELIVERY', request_id=request_id,
                        evidence_ref=evidence_ref, error_type=type(error).__name__,
                        training_eligible=False)
    else:
        delivery_ref = store.artifact(delivery)
    if request_id and role_expected == 'L2' and resumed_l2_projection is not None:
        continuation = _record_continuation(
            store, run_id=run_id, task_id=task_id, request_id=request_id,
            evidence_ref=evidence_ref,
            l2_resume_message_ref=runtime._artifact_ref(l2_message),
            l3_projection_digest=digest(l3_projection),
            l3_output_digest=final_digest,
            l3_verification_status=(l3_verification or {}).get('status'),
            delivery_ref=delivery_ref)
    context_prompts = [l2_prompt, l3_prompt]
    initial_projections = [initial_l2_projection]
    if initial_l3_projection is not None and role_expected == 'L3':
        initial_projections.append(initial_l3_projection)
    leak = _leak_audit(store, run_id, job,
                       initial_projections=initial_projections,
                       initial_call_keys=initial_call_keys,
                       prompts=context_prompts)
    status = 'PASS' if (l3_verification and l3_verification.get('status') == 'PASS'
                        and (not request_id or lineage.get('complete'))) else 'FAILED'
    recorder.record_ledger_calls(task_id=task_id, ledger=ledger, run_id=run_id)
    return dict(
        task_id=task_id, route=ROUTE, status=status,
        business_verified=bool(status == 'PASS'),
        first_pass_verified=bool(first_pass_verified and status == 'PASS'),
        repaired=repaired,
        gap_stage=role_expected,
        request_id=request_id,
        recovery_status=(request_outcome or {}).get('status'),
        recovery_source=recovery_source,
        evidence_ref=evidence_ref,
        initial_projection_digest=initial_l2_digest,
        initial_l3_projection_digest=(digest(initial_l3_projection)
                                      if initial_l3_projection is not None else None),
        resumed_projection_digest=resumed_gap_projection_digest,
        l3_projection_digest=(digest(l3_projection) if l3_projection is not None else None),
        final_output_digest=final_digest,
        resume_message_ref=(runtime._artifact_ref(l3_final_message)
                            if l3_final_message is not None else None),
        delivery_ref=delivery_ref,
        lineage_complete=bool(lineage.get('complete')) if request_id else True,
        lineage_missing=list(lineage.get('missing') or []),
        verification=(l3_verification or {}).get('status'),
        verification_cases=len(((l3_verification or {}).get('test_result') or {}).get('cases') or []),
        leak_audit=leak,
        continuation=continuation,
        training_eligible=False,
    )


def run_batch_lane(store, vault, manifest, *, run_id, search, harness_limits,
                   transcripts=None, teacher=None, repair_teacher=None,
                   approved_manifests=(), allow_execution=False,
                   recovery_handler=None):
    """Actual teacher_batch lane for lw/0.1 D-route jobs."""
    import fcntl
    if recovery_handler is not None:
        raise ValueError('recovery_handler is not used in the lw-d lane; recovery runs inside the D route')
    if not run_id or store.root.resolve() == vault.root.resolve():
        raise ValueError('a run ID and separate evaluator Store are required')
    if not isinstance(manifest, dict) or set(manifest) != {'version', 'jobs'}:
        raise ValueError('unsupported LW-D manifest')
    if manifest['version'] != MANIFEST_VERSION:
        raise ValueError('unsupported LW-D manifest')
    jobs = manifest['jobs']
    if not jobs or len({r['id'] for r in jobs}) != len(jobs):
        raise ValueError('batch requires unique task IDs')
    for row in jobs:
        if (set(row) != {'id', 'task', 'base_revision', 'evaluator_ref'}
                or not all(isinstance(row[k], str) and row[k]
                           for k in ('id', 'base_revision', 'evaluator_ref'))):
            raise ValueError('invalid public manifest entry')
        public(row['task'])
    if search.get('max_money', 0) != 0:
        raise ValueError('positive spending is outside this batch lane')
    total_http_limit = harness_limits.get('total_http_limit', DEFAULT_TOTAL_HTTP_LIMIT)
    repair_limit = harness_limits.get('repair_limit', DEFAULT_REPAIR_LIMIT)
    expected_model = harness_limits.get('expected_school_model', EXPECTED_MODEL)
    if type(total_http_limit) is not int or not 1 <= total_http_limit <= DEFAULT_TOTAL_HTTP_LIMIT:
        raise ValueError('lw-d total_http_limit must be an integer in 1..40')
    if type(repair_limit) is not int or not 0 <= repair_limit <= DEFAULT_REPAIR_LIMIT:
        raise ValueError('lw-d repair_limit must be an integer in 0..6')
    live = teacher is not None
    if live:
        if (type(teacher) is not ndt.NDTRoleProducer
                or getattr(teacher, 'provider', None) != 'university'
                or getattr(teacher, 'view', None) != lw.LIGHTWEIGHT_VIEW
                or getattr(teacher, 'mode', None) != 'real'
                or getattr(teacher, 'configured', False) is not True
                or getattr(teacher, 'model', None) != expected_model
                or getattr(getattr(teacher, 'store', None), 'root', None) != store.root
                or transcripts is not None
                or digest(manifest) not in approved_manifests):
            raise ValueError('live lw-d run requires an approved manifest and matching real school client')
        if getattr(teacher, 'env_status', {}).get('status') != 'READY':
            raise ValueError('school provider environment is not READY')
        if repair_teacher is not None:
            if (type(repair_teacher) is not ndt.NDTRoleProducer
                    or getattr(repair_teacher, 'provider', None) != 'deepseek'
                    or getattr(repair_teacher, 'view', None) != lw.LIGHTWEIGHT_VIEW
                    or getattr(repair_teacher, 'mode', None) != 'real'
                    or getattr(getattr(repair_teacher, 'store', None), 'root', None) != store.root):
                raise ValueError('repair teacher must be a same-Store lw/0.1 real DeepSeek client')
    elif not isinstance(transcripts, dict):
        raise ValueError('offline lw-d mode requires explicit fixture transcripts')
    provenance = 'school-live' if live else 'offline-fixture'
    batch_key = digest(run_id)
    teacher_fp = _producer_fingerprint(teacher)
    repair_fp = _producer_fingerprint(repair_teacher)
    batch_signature = digest([manifest, search, harness_limits, allow_execution,
                              provenance, teacher_fp, repair_fp,
                              _fingerprint_value(transcripts) if not live else None,
                              _lw_code_version()])
    budget = ablation.AblationBudget(
        total_http_limit, arm=ARM, shared=ablation.GlobalAttemptBudget(total_http_limit),
        repair_limit=repair_limit)
    ledger = TraceLedger(store)
    retry_tracker = ablation.RetryTracker(store, run_id, ARM)
    if live:
        teacher.budget = budget
        teacher.retry_tracker = retry_tracker
        teacher.retry_events = retry_tracker.events
        teacher.run_id = run_id
        teacher.arm = ARM
        if repair_teacher is not None:
            repair_teacher.budget = budget
            repair_teacher.retry_tracker = retry_tracker
            repair_teacher.retry_events = retry_tracker.events
            repair_teacher.run_id = run_id
            repair_teacher.arm = ARM
            if hasattr(teacher, '_initial_prompts') and hasattr(repair_teacher, '_initial_prompts'):
                repair_teacher._initial_prompts = teacher._initial_prompts
    with (store.root / ('teacher-batch-' + batch_key + '.lock')).open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        store.append('raw', 'teacher-batch-input:' + batch_key,
                     dict(kind='teacher-batch-input', run_id=run_id,
                          signature=batch_signature, mode=provenance, route=ROUTE,
                          training_eligible=False))
        run_manifest = build_run_manifest(
            run_id=run_id, provenance=provenance,
            manifest_digest=digest(manifest), search=search,
            harness_limits=harness_limits, code_version=_lw_code_version(),
            provider_id='university' if live else None,
            model_id=(teacher.model if live else 'offline-fixture'),
            config_digest=(digest({'provider': 'university', 'model': expected_model})
                           if live else None),
            budget_caps={'max_total_calls': total_http_limit,
                         'max_repair_calls': repair_limit},
        )
        record_run_manifest(store, run_manifest)
        recorder = LwTraceRecorder(store, run_id, mode=provenance)
        rows = []
        for row in jobs:
            ref = 'teacher-batch-job:' + digest([batch_signature, batch_key, row['id']])
            previous = store.get('raw', ref)
            if previous:
                rows.append(previous)
                continue
            summary = dict(job=row['id'], route=ROUTE, mode=provenance,
                           training_eligible=False)
            try:
                job = _validate_private_job(vault, row)
                repair_adapter = None
                repair_producer = None
                if live and repair_teacher is not None and repair_limit > 0:
                    repair_producer = repair_teacher
                    repair_adapter = ablation.AblationRepairAdapter(
                        store, teacher, repair_producer=repair_teacher,
                        allow_synthetic=False, ledger=ledger,
                        repair_cap_per_arm=repair_limit)
                if live:
                    producer = teacher
                else:
                    producer = ScriptedLWProducer(transcripts[row['id']])
                result = run_job(
                    store, job, run_id=run_id, producer=producer,
                    budget=budget, ledger=ledger, recorder=recorder,
                    repair_producer=repair_producer, repair_adapter=repair_adapter,
                    repair_limit=repair_limit)
                recorder.record_ledger_calls(task_id=row['id'], ledger=ledger,
                                              run_id=run_id)
                summary.update(status=result.get('status'),
                               business_verified=result.get('business_verified'),
                               first_pass_verified=result.get('first_pass_verified'),
                               repaired=result.get('repaired'),
                               request_id=result.get('request_id'),
                               recovery_status=result.get('recovery_status'),
                               lineage_complete=result.get('lineage_complete'),
                               result_ref=store.artifact(result))
            except (KeyError, ValueError, TypeError, OSError) as error:
                summary.update(status='BLOCKED', business_verified=False,
                               error_type=type(error).__name__,
                               category=('INFRASTRUCTURE_ERROR' if isinstance(error, OSError)
                                         else 'CONFIGURATION_BLOCKED'))
            store.append('raw', ref, summary)
            rows.append(summary)
    return dict(run_id=run_id, mode=provenance, route=ROUTE, jobs=rows,
                budget=budget.snapshot(),
                trace_completeness=recorder.summary(),
                training_eligible=False)


def preflight(*, environ=None, expected_school_model=EXPECTED_MODEL,
              config_path=None):
    """Read-only model guard and provider status; never prints secret values."""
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
    repair_safe = dict(status=repair_status.get('status'),
                       missing=list(repair_status.get('missing') or []),
                       model_source=repair_status.get('model_source'))
    return dict(status='PREFLIGHT' if status.get('status') == 'READY' else 'BLOCKED',
                school_model=school_model,
                expected_school_model=expected_school_model,
                env_status=dict(status=status.get('status'),
                                missing=list(status.get('missing') or []),
                                model_source=status.get('model_source')),
                repair_status=repair_safe,
                total_http_limit=DEFAULT_TOTAL_HTTP_LIMIT,
                repair_limit=DEFAULT_REPAIR_LIMIT,
                manifest_version=MANIFEST_VERSION, route=ROUTE,
                task_version=TASK_VERSION, training_eligible=False)


def _make_live_producers(store, *, run_id, environ, total_http_limit,
                         repair_limit, timeout_seconds=360, max_output_tokens=8192,
                         min_interval_seconds=7.5):
    env = os.environ if environ is None else environ
    defaults = ndt.base.load_trace_defaults()
    limiter = ablation.RateLimiter(min_interval_seconds)
    school = ndt.NDTRoleProducer(
        environ=env, budget=None, provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
        default_model=defaults['demo_model'], timeout_seconds=float(timeout_seconds),
        max_output_tokens=max_output_tokens, rate_limiter=limiter,
        max_transport_retries=2, store=store, run_id=run_id, arm=ARM)
    repair = ndt.NDTRoleProducer(
        environ=env, budget=None, provider_name='deepseek', view=lw.LIGHTWEIGHT_VIEW,
        timeout_seconds=float(timeout_seconds), max_output_tokens=max_output_tokens,
        rate_limiter=None, max_transport_retries=2, store=store, run_id=run_id, arm=ARM)
    return school, repair


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='lw/0.1 D-route production smoke lane via teacher_batch.run_batch')
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--store-root', type=Path, default=DEFAULT_STORE_ROOT)
    parser.add_argument('--expected-school-model', default=EXPECTED_MODEL)
    parser.add_argument('--total-call-limit', type=int, default=DEFAULT_TOTAL_HTTP_LIMIT)
    parser.add_argument('--repair-limit', type=int, default=DEFAULT_REPAIR_LIMIT)
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--approved-digest', action='append', default=[])
    parser.add_argument('--timeout-seconds', type=float, default=360)
    parser.add_argument('--max-output-tokens', type=int, default=8192)
    parser.add_argument('--min-interval-seconds', type=float, default=7.5)
    args = parser.parse_args(argv)
    check = preflight(expected_school_model=args.expected_school_model)
    if args.preflight:
        print(canonical(check))
        return 0 if check['status'] == 'PREFLIGHT' else 1
    if check['status'] != 'PREFLIGHT':
        print(canonical(check))
        return 1
    if not args.live:
        parser.error('live runs require --live; offline fixture mode is exercised by tests')
    root = Path(args.store_root)
    vault = Store(root / 'private')
    store = Store(root / 'store')
    manifest = build_manifest(vault)
    digest_value = digest(manifest)
    approved = list(args.approved_digest)
    if digest_value not in approved:
        print(canonical(dict(status='BLOCKED', reason='manifest digest not approved',
                             manifest_digest=digest_value,
                             training_eligible=False)))
        return 1
    school, repair = _make_live_producers(
        store, run_id=args.run_id, environ=os.environ,
        total_http_limit=args.total_call_limit, repair_limit=args.repair_limit,
        timeout_seconds=args.timeout_seconds,
        max_output_tokens=args.max_output_tokens,
        min_interval_seconds=args.min_interval_seconds)
    from .teacher_batch import run_batch
    result = run_batch(
        store, vault, manifest, run_id=args.run_id,
        search={'max_money': 0},
        harness_limits={'total_http_limit': args.total_call_limit,
                        'repair_limit': args.repair_limit,
                        'expected_school_model': args.expected_school_model},
        teacher=school, repair_teacher=repair,
        approved_manifests=approved)
    root.mkdir(parents=True, exist_ok=True)
    (root / 'experiment_summary.json').write_text(canonical(result) + '\n', encoding='utf-8')
    print(canonical(result))
    return 0 if all(row.get('status') != 'BLOCKED' for row in result['jobs']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
