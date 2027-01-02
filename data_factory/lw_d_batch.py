"""Production lw/0.1 D-route smoke lane with bidirectional information recovery.

This module defines two new local code-completion tasks (one L2-stage gap and
one L3-stage gap) whose contract details are deliberately absent from the
initial model projection.  The real ``teacher_batch.run_batch`` entry drives
the lane; the Runtime resolves model-requested gaps through trusted L0 read
tools, records the full request -> retrieval -> evidence -> resume -> delivery
sequence in the same Store, and independently verifies the completed edit in a
temporary copy.  Every record stays ``training_eligible=False``.
"""
from __future__ import annotations

import argparse
import copy
import os
import re
import tempfile
import time
from pathlib import Path

from . import bidirectional_recovery as recovery
from . import gap_compensation as gaps
from . import l2_ablation as ablation
from . import l2_ndt_experiment as ndt
from . import layered_harness as layered
from . import lightweight as lw
from . import lw_d_trial10 as trial10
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
from .trace_ledger import TraceLedger, classify_failure
from .lw_d_role_worker import (
    LwDRoleWorker, _find_invocation_view, record_role_decision_candidate)

MANIFEST_VERSION = 'lw-d-batch-v1'
ROUTE = 'lw/0.1-D'
EXPECTED_MODEL = 'qwen3.8-27b'
DEFAULT_TOTAL_HTTP_LIMIT = 40
DEFAULT_REPAIR_LIMIT = 6
TRIAL10_TOTAL_HTTP_LIMIT = 60
TRIAL10_REPAIR_LIMIT = 10
MAX_TOTAL_HTTP_LIMIT = 60
MAX_REPAIR_LIMIT = 10
TASK_VERSION = 'lw-d-smoke-tasks-20261225-v1'
TRIAL10_TASK_VERSION = trial10.TASK_VERSION
SUITES = ('smoke', 'trial10')
ARM = 'LW-D'
DEFAULT_STORE_ROOT = (ROOT / 'reports' / 'data_factory' / 'runs'
                      / 'lw-d-production-smoke-20261225')
DEFAULT_TRIAL10_STORE_ROOT = (ROOT / 'reports' / 'data_factory' / 'runs'
                              / 'lw-d-trial10-20261225')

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
            answer_leak_terms=[PRIVATE_CANARY, digest(FULL_PRIORITY_SOURCE),
                               'mixed_order', 'tie_code_order',
                               "ranks = {'gold': 0", "ranks.get(row.get('tier'), 9)"],
            private_canary=PRIVATE_CANARY,
            reference_digest=digest(FULL_PRIORITY_SOURCE),
            source_kind='local_authored_smoke',
            license='local_authored_internal',
            requires_gap=True,
            requires_recovery=True,
            missing_facts=[],
            aliases=[],
            stage_hint=None,
            allows_contract_revision=True,
            training_eligible=False,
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
            answer_leak_terms=[PRIVATE_CANARY, digest(FULL_RELEASE_SOURCE),
                               'stable_old', 'beta_new', 'nightly_boundary',
                               "codes = {'stable': 'K'", "prefix = 'X' if major >= 4"],
            private_canary=PRIVATE_CANARY,
            reference_digest=digest(FULL_RELEASE_SOURCE),
            source_kind='local_authored_smoke',
            license='local_authored_internal',
            requires_gap=True,
            requires_recovery=True,
            missing_facts=[],
            aliases=[],
            stage_hint=None,
            allows_contract_revision=True,
            training_eligible=False,
        ),
    ]


def _public_task(job):
    return dict(
        id=job['id'], route=ROUTE, target=job['id'], function=job['function'],
        path=job['path'], signature=job['signature'], return_type=job['return_type'],
        description=job['description'], constraints=list(job['constraints']),
    )


def _task_definitions_for_suite(suite):
    if suite == 'smoke':
        return _task_definitions()
    if suite == 'trial10':
        return trial10.trial10_task_definitions()
    raise ValueError('unknown LW-D suite: ' + str(suite))


def _task_version_for_job(job, fallback=TASK_VERSION):
    return job.get('task_version') or fallback


def _private_job(job, *, task_version=TASK_VERSION):
    result = copy.deepcopy(job)
    result['route'] = ROUTE
    result['target'] = job['id']
    result['task_version'] = task_version
    result['base_revision'] = task_version + ':' + job['id']
    result['task_digest'] = digest(_public_task(job))
    repo = {job['path']: job['source']}
    for source in job.get('recovery_sources') or []:
        repo[source['path']] = source['text']
    result['public_repo'] = repo
    result['region'] = dict(start_line=2, end_line=2)
    result['base_hash'] = layered.L3PatchSnapshot({job['path']: job['source']}).base_hash
    missing = [item for item in (job.get('missing_facts') or []) if isinstance(item, str)]
    result['missing_facts'] = list(missing)
    result['specified'] = not bool(missing)
    result['training_eligible'] = False
    if not result.get('source_kind'):
        result['source_kind'] = 'local_authored_smoke'
    if not result.get('license'):
        result['license'] = 'local_authored_internal'
    public(_public_task(job))
    return result


def build_jobs(suite='smoke'):
    """Return fresh public/private task jobs for one LW-D suite."""
    definitions = _task_definitions_for_suite(suite)
    task_version = TRIAL10_TASK_VERSION if suite == 'trial10' else TASK_VERSION
    jobs = []
    for definition in definitions:
        definition = copy.deepcopy(definition)
        definition['task_version'] = task_version
        private = _private_job(definition, task_version=task_version)
        jobs.append(dict(id=definition['id'], public=_public_task(definition),
                         private=private))
    return jobs


def build_trial10_jobs():
    """Return fresh public/private jobs for the ten-task isolated trial."""
    return build_jobs('trial10')


def build_manifest(vault, *, jobs=None, task_version=None):
    """Write private evaluator objects to a separate Store and return the manifest."""
    jobs = build_jobs() if jobs is None else jobs
    rows = []
    for job in jobs:
        version = task_version or _task_version_for_job(job['private'])
        ref = vault.artifact(job['private'])
        rows.append(dict(id=job['id'], task=copy.deepcopy(job['public']),
                         base_revision=version + ':' + job['id'],
                         evaluator_ref=ref))
    return dict(version=MANIFEST_VERSION, jobs=rows)


def build_trial10_manifest(vault):
    """Build the deterministic ten-task manifest (public digest is operator-approved)."""
    return build_manifest(vault, jobs=build_trial10_jobs(),
                          task_version=TRIAL10_TASK_VERSION)


def trial10_manifest_digest():
    """Return the deterministic public manifest digest without network calls."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix='lw-t10-digest-') as tmp:
        return digest(build_trial10_manifest(Store(Path(tmp) / 'private')))


def _validate_private_job(vault, row):
    job = vault.read(row['evaluator_ref'])
    if (not isinstance(job, dict) or job.get('id') != row['id']
            or job.get('base_revision') != row['base_revision']
            or job.get('task_digest') != digest(row['task'])
            or job.get('route') != ROUTE
            or job.get('target') != row['id']
            or not job.get('hidden_cases')
            or (job.get('requires_gap') is not False and not job.get('recovery_sources'))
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
    provider = 'offline-fixture'
    model = 'offline-fixture'
    model_version = 'offline-fixture'
    model_version_source = 'offline-fixture'
    configured = False
    temperature = None
    top_p = None
    seed = None
    candidate_count = 1

    def __init__(self, scripts):
        self.scripts = copy.deepcopy(scripts)
        self.used = {role: 0 for role in ('L1', 'L2', 'L3')}
        self.fingerprint = digest(_fingerprint_value(scripts))

    def sampling_descriptor(self):
        return dict(
            schema='lw-sampling-0.1', source='offline-fixture', applies=False,
            provider='offline-fixture', model='offline-fixture',
            temperature=None, top_p=None, seed=None, candidate_count=1,
            max_tokens=None, stream=False, response_format=None,
            supported_parameters=[], sent_parameters=[],
            not_sent={'live_sampling': 'offline-fixture: no model call issued'},
            training_eligible=False)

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
                    usage={'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0},
                    model=self.model, model_version=self.model_version,
                    model_version_source=self.model_version_source,
                    sampling=self.sampling_descriptor())


class LwTraceRecorder:
    """Append TRACE completeness records for the lw/0.1 D-route lane."""

    def __init__(self, store, run_id, *, mode, sampling=None, model_version=None,
                 manifest=None):
        self.store, self.run_id, self.mode = store, run_id, mode
        self.sampling = copy.deepcopy(sampling) if sampling is not None else None
        self.model_version = model_version
        self.manifest = copy.deepcopy(manifest) if isinstance(manifest, dict) else None
        self.call_keys = set()
        self.tool_keys = set()

    def _repro_fields(self):
        manifest = self.manifest if isinstance(self.manifest, dict) else {}
        fields = {}
        for key in ('manifest_digest', 'repo_commit', 'tool_definitions_digest',
                    'visible_scope_digest', 'sampling_digest', 'model_version'):
            if manifest.get(key) is not None:
                fields[key] = manifest.get(key)
        return {'reproducibility': fields} if fields else {}

    def append(self, suffix, row):
        row = dict(row, run_id=self.run_id, training_eligible=False,
                   **self._repro_fields())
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
            mode=self.mode, model_version=self.model_version,
            sampling=copy.deepcopy(self.sampling),
            training_eligible=False))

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
            model=row.get('model') or 'unknown',
            model_version=row.get('model_version') or self.model_version,
            model_version_source=row.get('model_version_source'),
            sampling=copy.deepcopy(row.get('sampling') or self.sampling),
            input_ref=row.get('input_ref'),
            template_digest=row.get('template_digest'),
            schema_digest=row.get('schema_digest'),
            status=status,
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
                    model_version=row.get('model_version') or self.model_version,
                    model_version_source=row.get('model_version_source'),
                    sampling=copy.deepcopy(row.get('sampling') or self.sampling),
                    input_ref=row.get('input_ref'),
                    template_digest=row.get('template_digest'),
                    schema_digest=row.get('schema_digest'),
                    status=row.get('status') or 'UNKNOWN',
                    prompt_tokens=int(row.get('prompt_tokens') or 0),
                    completion_tokens=int(row.get('completion_tokens') or 0),
                    total_tokens=int(row.get('total_tokens') or 0),
                    token_source=row.get('token_source') or 'estimated',
                    transport=row.get('transport') or 'unknown',
                    cache_hit=bool(row.get('replay')),
                    training_eligible=False))
            if call_kind == 'repair':
                visible_id = 'lw-d-trace:' + digest(
                    [self.run_id, 'visible:' + str(call_key)])
                if row.get('input_ref') and not self.store.get('raw', visible_id):
                    self.call_keys.add(call_key)
                    input_digest = row.get('input_digest')
                    if not input_digest:
                        try:
                            input_digest = digest(self.store.read(row.get('input_ref')))
                        except Exception:
                            input_digest = None
                    self.append('visible:' + str(call_key), dict(
                        kind='teacher-visible-input', task_id=task_id,
                        role=role, attempt=attempt, call_kind='repair',
                        call_key=call_key,
                        projection_ref=row.get('input_ref'),
                        projection_digest=input_digest,
                        template_digest=row.get('template_digest'),
                        schema_digest=row.get('schema_digest'),
                        mode=self.mode,
                        model_version=(row.get('model_version')
                                       or self.model_version),
                        sampling=copy.deepcopy(row.get('sampling') or self.sampling),
                        training_eligible=False))
                repair_io_id = 'lw-d-trace:' + digest(
                    [self.run_id, 'repair_io:' + str(call_key)])
                if not self.store.get('raw', repair_io_id):
                    self.append('repair_io:' + str(call_key), dict(
                        kind='teacher-repair-call-io', task_id=task_id,
                        role=role, attempt=attempt, call_kind='repair',
                        call_key=call_key, input_ref=row.get('input_ref'),
                        raw_ref=row.get('raw_ref'), result_ref=row.get('result_ref'),
                        provider=row.get('provider'), model=row.get('model'),
                        model_version=row.get('model_version') or self.model_version,
                        sampling=copy.deepcopy(row.get('sampling') or self.sampling),
                        status=row.get('status') or 'UNKNOWN',
                        transport=row.get('transport') or 'unknown',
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
            reconciled_in_flight=int(verified.get('reconciled_in_flight') or 0),
            excluded_reconciled_settlements=int(
                verified.get('excluded_reconciled_settlements') or 0),
            training_eligible=False)


def _current_view_versions():
    """Real formal-library snapshot digests for view-record versions."""
    executor = ablation._retrieval_executor()
    catalog_digest = digest(executor.catalog)
    provider_digest = digest(executor.providers)
    executor_snapshot_digest = digest(executor.snapshot)
    catalog_snapshot_version = digest(dict(
        catalog_digest=catalog_digest,
        catalog_count=len(executor.catalog),
        provider_digest=provider_digest,
        provider_count=len(executor.providers),
        executor_snapshot_digest=executor_snapshot_digest))
    return dict(
        catalog=catalog_digest, provider=provider_digest,
        catalog_snapshot=catalog_snapshot_version,
        executor_snapshot=executor_snapshot_digest), catalog_snapshot_version


def _repo_commit():
    """Return the current local git commit without network or secret access."""
    try:
        git_dir = ROOT / '.git'
        if git_dir.is_file():
            text = git_dir.read_text('utf-8').strip()
            if text.startswith('gitdir:'):
                git_dir = (ROOT / text.split(':', 1)[1].strip()).resolve()
        head = (git_dir / 'HEAD').read_text('utf-8').strip()
        if re.fullmatch(r'[0-9a-f]{40}', head):
            return head
        if head.startswith('ref: '):
            ref = head[5:].strip()
            ref_path = git_dir / ref
            if ref_path.is_file():
                value = ref_path.read_text('utf-8').strip()
                if re.fullmatch(r'[0-9a-f]{40}', value):
                    return value
            packed = git_dir / 'packed-refs'
            if packed.is_file():
                for line in packed.read_text('utf-8').splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[1] == ref and re.fullmatch(r'[0-9a-f]{40}', parts[0]):
                        return parts[0]
    except OSError:
        pass
    return 'UNKNOWN'


def _tool_definitions_snapshot():
    """Deterministic tool/role surface contract for the manifest."""
    roles = {}
    for role_id in layered.ROLE_IDS:
        definition = layered.role_definition(role_id)
        roles[role_id] = {key: copy.deepcopy(definition.get(key)) for key in (
            'name', 'display_name', 'layer_index', 'description', 'allowed_tools',
            'can_edit', 'can_execute', 'output_schema', 'projection_schema')
            if key in definition}
    l0_tools = layered.L0ReadOnlyTools({}).definitions()
    public(l0_tools)
    return dict(
        schema='lw-tool-definitions-0.1',
        roles=roles,
        l0_read_only_tools=l0_tools,
        other_model_tools=[],
        response_schema_binding=dict(role_specific=True,
                                     recorded_in='teacher-visible-input'),
        training_eligible=False)


def _visible_scope_snapshot(jobs):
    """Explicit visibility contract for the run manifest (no hidden oracle)."""
    return dict(
        schema='lw-visible-scope-0.1',
        mode='closed-per-role-projection',
        roles={
            'L0': dict(fields=['projection', 'tool_observations'],
                       tools=list(layered.L0_TOOL_NAMES),
                       model_generated=False),
            'L1': dict(fields=['node_id', 'task', 'constraints', 'context'],
                       includes_private_evaluator=False),
            'L2': dict(fields=['node_id', 'bcs', 'symbol_scope', 'candidates', 'feedback'],
                       compact=True, candidate_alias_limit=64,
                       includes_full_retrieval_evidence=False),
            'L3': dict(fields=['node_id', 'task', 'source_context', 'bcs', 'plan',
                               'candidates', 'symbol_scope', 'path', 'region',
                               'base_hash', 'plan_handoff', 'require_fidelity',
                               'accountability_ids'],
                       includes_private_evaluator=False),
        },
        excluded=['full_reference', 'hidden_cases', 'hidden_obligations',
                  'expected_semantics', 'answer_leak_terms', 'private_canary',
                  'recovery_sources_before_recovery'],
        task_ids=[str(row['id']) for row in jobs],
        actual_projection_digests_recorded_in='teacher-visible-input',
        private_evaluator_refs_visible_to_teacher=False,
        training_eligible=False)


def _producer_sampling_profile(producer, *, provenance):
    if producer is None:
        return None
    descriptor = getattr(producer, 'sampling_descriptor', None)
    if callable(descriptor):
        try:
            profile = copy.deepcopy(descriptor())
            profile.setdefault('applies', True)
            return profile
        except Exception:
            pass
    return dict(
        schema='lw-sampling-0.1', source=str(getattr(producer, 'mode', provenance)),
        provider=getattr(producer, 'provider', None),
        model=getattr(producer, 'model', None),
        temperature=getattr(producer, 'temperature', None),
        top_p=getattr(producer, 'top_p', None),
        seed=getattr(producer, 'seed', None),
        candidate_count=int(getattr(producer, 'candidate_count', 1)),
        supported_parameters=[], sent_parameters=[], not_sent={},
        applies=True, training_eligible=False)


def _sampling_snapshot(teacher, repair_teacher, harness_limits, *, provenance):
    teacher_profile = _producer_sampling_profile(teacher, provenance=provenance)
    if teacher_profile is None:
        teacher_profile = dict(
            schema='lw-sampling-0.1', source=provenance,
            provider='offline-fixture', model='offline-fixture',
            temperature=None, top_p=None, seed=None, candidate_count=1,
            max_tokens=None, stream=False, response_format=None,
            supported_parameters=[], sent_parameters=[],
            not_sent={'live_sampling': 'offline-fixture: no model call issued'},
            applies=False, training_eligible=False)
    repair_profile = _producer_sampling_profile(repair_teacher, provenance=provenance)
    return dict(
        schema='lw-sampling-0.1', provenance=provenance,
        candidate_count=int(harness_limits.get(
            'candidate_count',
            getattr(teacher, 'candidate_count', 1) if teacher is not None else 1)),
        teacher=teacher_profile, repair=repair_profile,
        temperature=teacher_profile.get('temperature'),
        top_p=teacher_profile.get('top_p'),
        seed=teacher_profile.get('seed'),
        max_tokens=teacher_profile.get('max_tokens'),
        stream=teacher_profile.get('stream'),
        response_format=copy.deepcopy(teacher_profile.get('response_format')),
        supported_parameters=list(teacher_profile.get('supported_parameters') or []),
        sent_parameters=list(teacher_profile.get('sent_parameters') or []),
        not_sent=copy.deepcopy(teacher_profile.get('not_sent') or {}),
        applies=teacher_profile.get('applies', False),
        training_eligible=False)


def _model_version_snapshot(teacher, *, provenance):
    if teacher is None:
        return 'offline-fixture', 'offline-fixture'
    model = getattr(teacher, 'model', None) or (
        'offline-fixture' if provenance == 'offline-fixture' else 'UNKNOWN')
    version = getattr(teacher, 'model_version', None) or model
    source = getattr(teacher, 'model_version_source', None) or (
        'configured' if provenance != 'offline-fixture' else 'offline-fixture')
    return version, source


def _task_source_refs(store, *, run_id, task_id):
    refs = []
    for row in store.records('raw'):
        if not isinstance(row, dict):
            continue
        if (row.get('kind') == 'lw-d-validated-source'
                and str(row.get('task_id')) == str(task_id)):
            source_ref = 'lw-d-role-source:' + digest(
                [run_id, task_id, row.get('public_task_digest')])
            license_ref = 'lw-d-role-license:' + digest(
                [run_id, task_id, row.get('license') or 'local_authored_internal'])
            contamination_ref = 'lw-d-role-contamination:' + digest(
                [run_id, task_id, 'experiment-only'])
            review_ref = 'lw-d-role-review:' + digest([run_id, task_id, source_ref])
            refs = [
                dict(ref=source_ref, kind='validated_source',
                     source_kind=row.get('source_kind'),
                     public_task_digest=row.get('public_task_digest'),
                     training_eligible=False),
                dict(ref=review_ref, kind='role_task_review',
                     decision='ACCEPTED', scope='role_task',
                     formal_admission=False, training_eligible=False),
                dict(ref=license_ref, kind='license_evidence',
                     license=row.get('license') or 'local_authored_internal',
                     training_eligible=False),
                dict(ref=contamination_ref, kind='contamination_evidence',
                     status='EXPERIMENT_ONLY_NOT_FORMAL_CLEARANCE',
                     training_eligible=False),
            ]
            break
    return refs


def _record_handoff_view(runtime, message, to_role, local_projection, trajectory_id):
    """Create the existing Runtime handoff + handoff view; fall back safely."""
    try:
        projection = runtime.handoff(
            message, to_role, local_projection=copy.deepcopy(local_projection),
            trajectory_id=trajectory_id)
        from_role = message.get('role')
        suffix = message.get('invocation_id') or digest(message.get('content'))
        expected = '%s->%s:%s' % (from_role, to_role, suffix)
        view = runtime.trajectory.find_view(expected)
        if view is None:
            for row in reversed(runtime.trajectory.views):
                if (row.get('kind') == 'lw-view-record'
                        and row.get('from_role') == from_role
                        and row.get('to_role') == to_role):
                    view = row
                    break
        return projection, (view or {}).get('record_id')
    except Exception as error:
        row = dict(kind='lw-d-lineage-recording-fallback',
                   run_id=runtime.run_id, task_id=message.get('node_id'),
                   from_role=message.get('role'), to_role=to_role,
                   error_type=type(error).__name__, training_eligible=False)
        public(row)
        if runtime.store is not None:
            runtime.store.append('raw', 'lw-d-lineage-fallback:' + digest(
                [runtime.run_id, message.get('invocation_id'), to_role,
                 type(error).__name__]), row)
        return copy.deepcopy(local_projection), None


def _record_layered_verification(runtime, verification, *, parent=None,
                                 parent_refs=(), purpose='layered_trace'):
    if not isinstance(verification, dict):
        return None
    record = copy.deepcopy(verification)
    record['run_id'] = runtime.run_id
    record['parent'] = parent
    refs = []
    if parent is not None:
        refs.append(parent)
    for ref in parent_refs or ():
        if isinstance(ref, str) and ref and ref not in refs:
            refs.append(ref)
    record['parent_refs'] = refs
    record['purpose'] = purpose
    try:
        runtime.trajectory.record_verification(record)
        target = (record.get('attempt_id') or record.get('invocation_id')
                  or str(record.get('patch_digest') or 'verify'))
        view = runtime.trajectory.find_view(target)
        return (view or {}).get('record_id')
    except Exception:
        return None


def _record_repair_candidate_views(store, *, runtime, run_id, task_id, ledger,
                                   versions=None):
    """Persist candidate lw-view-record rows for verified repair calls."""
    created = []
    if versions is None:
        if runtime is None:
            versions, _ = _current_view_versions()
        else:
            versions = runtime.trajectory.view_versions({})
    existing = set()
    existing_raw_refs = set()
    for row in store.records('raw'):
        if (isinstance(row, dict) and row.get('kind') == 'lw-view-record'
                and row.get('purpose') == 'candidate_training'
                and str(row.get('run')) == str(run_id)):
            existing.add(str(row.get('invocation')))
            if row.get('raw_ref'):
                existing_raw_refs.add(row.get('raw_ref'))
    for row in ledger.completed_calls(run_id):
        if str(row.get('task_id')) != str(task_id):
            continue
        if row.get('call_kind') != 'repair':
            continue
        if row.get('status') not in {'VERIFIED', 'ACCEPTED'}:
            continue
        role = row.get('layer')
        if role not in {'L1', 'L2', 'L3'}:
            continue
        attempt = int(row.get('attempt') or 0)
        invocation_id = 'repair:%s:%s:%s' % (role, attempt, row.get('idempotency_key'))
        invocation_key = 'candidate:%s:%s' % (role, invocation_id)
        if invocation_key in existing or row.get('raw_ref') in existing_raw_refs:
            continue
        outcome = None
        if row.get('result_ref'):
            try:
                outcome = store.read(row['result_ref'])
            except Exception:
                outcome = None
        output = outcome.get('output') if isinstance(outcome, dict) and 'output' in outcome else None
        message = {'content': output if output is not None else dict(
            kind='repair_output', raw_ref=row.get('raw_ref'))}
        parent = None
        parent_rank = None
        for view in store.records('raw'):
            if (isinstance(view, dict) and view.get('kind') == 'lw-view-record'
                    and view.get('purpose') != 'candidate_training'
                    and str(view.get('run')) == str(run_id)
                    and str(view.get('node')) == str(task_id)
                    and view.get('role') == role
                    and not view.get('from_role') and not view.get('supervision')):
                rank = (int(view.get('attempt') or 0),
                        1 if view.get('call_kind') == 'compensation' else 0)
                if parent_rank is None or rank >= parent_rank:
                    parent_rank = rank
                    parent = view.get('record_id')
        try:
            view_ref, _ = record_role_decision_candidate(
                store, run_id=run_id, task_id=task_id, role=role,
                invocation_id=invocation_id, call_kind='repair', attempt=attempt,
                projection=None, projection_ref=row.get('input_ref'),
                message=message, raw_ref=row.get('raw_ref'), ledger_row=row,
                parent=parent, parent_refs=[parent] if parent else (),
                source_refs=_task_source_refs(store, run_id=run_id, task_id=task_id),
                versions=versions,
                model_generated=True, transport=row.get('transport'),
                label_scope='verified_repair_output',
                purpose='candidate_training', runtime_assembled=False,
                negative_control=False)
            created.append(view_ref)
            existing.add(invocation_key)
        except Exception:
            continue
    return created


def _record_missing_role_candidates(store, *, runtime, run_id, task_id, ledger,
                                    versions=None):
    """Fill candidate views for accepted role invocations (e.g. direct run_job)."""
    if versions is None:
        if runtime is None:
            versions, _ = _current_view_versions()
        else:
            versions = runtime.trajectory.view_versions({})
    existing = set()
    for row in store.records('raw'):
        if (isinstance(row, dict) and row.get('kind') == 'lw-view-record'
                and row.get('purpose') == 'candidate_training'
                and str(row.get('run')) == str(run_id)):
            existing.add(str(row.get('invocation')))
    created = []
    for entry in store.records('raw'):
        if not isinstance(entry, dict):
            continue
        if (entry.get('kind') != 'layered-role-trajectory'
                or str(entry.get('run_id')) != str(run_id)
                or str(entry.get('node_id')) != str(task_id)
                or entry.get('role') not in {'L1', 'L2', 'L3'}
                or entry.get('status') != 'ACCEPTED'):
            continue
        invocation_id = entry.get('invocation_id')
        key = 'candidate:%s:%s' % (entry.get('role'), invocation_id)
        if key in existing:
            continue
        projection = None
        if entry.get('projection_ref'):
            try:
                projection = store.read(entry['projection_ref'])
            except Exception:
                projection = None
        content = None
        if entry.get('message_ref'):
            try:
                content = store.read(entry['message_ref'])
            except Exception:
                content = None
        if content is None:
            continue
        ledger_row = ledger.get(ledger.idempotency_key(
            run_id, task_id, entry.get('role'), entry.get('attempt', 1),
            entry.get('call_kind', 'original'))) or {}
        view = (runtime.trajectory.find_view(invocation_id)
                if runtime is not None
                else _find_invocation_view(store, invocation_id=invocation_id,
                                           role=entry.get('role'), run_id=run_id))
        parent = (view or {}).get('record_id')
        try:
            view_ref, _ = record_role_decision_candidate(
                store, run_id=run_id, task_id=task_id,
                role=entry.get('role'), invocation_id=invocation_id,
                call_kind=entry.get('call_kind', 'original'),
                attempt=entry.get('attempt', 1), projection=projection,
                projection_ref=entry.get('projection_ref'),
                template_digest=entry.get('template_digest'),
                schema_digest=entry.get('schema_digest'),
                message={'content': content},
                raw_ref=entry.get('raw_ref'), ledger_row=ledger_row,
                parent=parent, parent_refs=[parent] if parent else (),
                source_refs=_task_source_refs(store, run_id=run_id, task_id=task_id),
                versions=versions,
                model_generated=bool(entry.get('raw_ref')),
                transport=entry.get('transport'),
                label_scope='accepted_role_output',
                purpose='candidate_training', runtime_assembled=False,
                negative_control=False)
            created.append(view_ref)
            existing.add(key)
        except Exception:
            continue
    return created


def _lw_code_version():
    names = (
        'lw_d_batch.py', 'lw_d_trial10.py', 'teacher_batch.py',
        'bidirectional_recovery.py', 'layered_harness.py', 'lightweight.py',
        'l2_ndt_experiment.py',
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
    if isinstance(content, dict) and isinstance(content.get('holes'), list):
        for hole in content.get('holes') or []:
            if isinstance(hole, dict):
                for key in ('description', 'question', 'acceptance', 'id'):
                    if isinstance(hole.get(key), str):
                        pieces.append(hole[key])
    return ' '.join(pieces).casefold()


def _classify_gap_category(content):
    """Map an unexpected model gap into one of the seven recovery categories."""
    gap = (content or {}).get('gap') if isinstance(content, dict) else None
    gap = gap if isinstance(gap, dict) else {}
    raw_category = str(gap.get('category') or '').casefold()
    text = _gap_request_text(content)
    if ('user' in raw_category or 'business' in raw_category or 'decision' in raw_category
            or any(term in text for term in ('user decision', 'business decision',
                                              'operator decision', '用户决定', '业务决定',
                                              '需要用户', '请用户确认', 'ask user'))):
        return 'USER_BUSINESS_DECISION'
    if ('conflict' in raw_category or any(term in text for term in (
            'conflict', 'contradict', 'disagree', '冲突', '不一致'))):
        return 'EVIDENCE_CONFLICT'
    if ('permission' in raw_category or any(term in text for term in (
            'permission', 'unauthorized', 'denied', '权限', '未授权'))):
        return 'CAPABILITY_PERMISSION'
    if ('primitive' in raw_category or any(term in text for term in (
            'primitive', 'candidate', 'binding', '原语', '候选'))):
        return 'PRIMITIVE'
    if ('environment' in raw_category or any(term in text for term in (
            'environment', 'runtime', 'python version', '环境', '运行环境'))):
        return 'ENVIRONMENT'
    if ('contract' in raw_category or 'interface' in raw_category or any(term in text for term in (
            'contract', 'policy', 'rule', 'interface', '契约', '策略', '规则', '接口'))):
        return 'INTERFACE_CONTRACT'
    return 'REPOSITORY_FACT'


def _consistent_sources(matched):
    revisions = {source.get('revision') for source in matched}
    clauses = {source.get('evidence_clause') for source in matched}
    if len(revisions) != 1 or len(clauses) != 1:
        return None, 'EVIDENCE_CONFLICT'
    return matched[0], None


def _match_preset_sources(content, sources):
    text = _gap_request_text(content)
    matched = []
    for source in sources or []:
        if source.get('preset') is False:
            continue
        groups = source.get('topic_groups') or []
        if not groups:
            continue
        if all(any(str(term).casefold() in text for term in group) for group in groups):
            matched.append(source)
    if not matched:
        return None, None
    return _consistent_sources(matched)


def _match_general_sources(content, sources):
    """Classify an unforeseen gap against the non-preset source catalog."""
    text = _gap_request_text(content)
    scored = []
    for source in sources or []:
        terms = []
        for key in ('aliases', 'anchors'):
            for term in source.get(key) or []:
                value = str(term).casefold()
                if len(value) >= 2 and value not in terms:
                    terms.append(value)
        score = sum(1 for term in terms if term in text)
        if score > 0:
            scored.append((score, source))
    if not scored:
        return None, None
    best = max(score for score, _ in scored)
    top = [source for score, source in scored if score == best]
    return _consistent_sources(top)


def _match_sources(content, sources):
    """Backward-compatible preset matcher used by older callers/tests."""
    source, reason = _match_preset_sources(content, sources)
    if source is not None or reason is not None:
        return source, reason
    return _match_general_sources(content, sources)


def _classify_and_match(content, job, *, role, projection=None, task=None, runtime=None):
    sources = job.get('recovery_sources') or []
    category = _classify_gap_category(content)
    preset_source, preset_reason = _match_preset_sources(content, sources)
    if preset_source is not None:
        result = dict(category=category, source=preset_source, preset=True,
                      unforeseen=False, reason=None, runtime_category=None)
    elif preset_reason == 'EVIDENCE_CONFLICT':
        result = dict(category='EVIDENCE_CONFLICT', source=None, preset=False,
                      unforeseen=False, reason='EVIDENCE_CONFLICT',
                      runtime_category=None)
    else:
        general_source, general_reason = _match_general_sources(content, sources)
        if general_source is not None:
            result = dict(category=category, source=general_source, preset=False,
                          unforeseen=True, reason=None, runtime_category=None)
        elif general_reason == 'EVIDENCE_CONFLICT':
            result = dict(category='EVIDENCE_CONFLICT', source=None, preset=False,
                          unforeseen=True, reason='EVIDENCE_CONFLICT',
                          runtime_category=None)
        elif category == 'EVIDENCE_CONFLICT':
            result = dict(category=category, source=None, preset=None,
                          unforeseen=True, reason='EVIDENCE_CONFLICT',
                          runtime_category=None)
        else:
            result = dict(category=category, source=None, preset=None,
                          unforeseen=True,
                          reason=('USER_INPUT_REQUIRED'
                                  if category == 'USER_BUSINESS_DECISION'
                                  else 'NO_TRUSTED_SOURCE'),
                          runtime_category=None)
    if runtime is not None and task is not None:
        try:
            decision = gaps.classify_gap(
                content, role_id=role, projection=projection or {},
                l1_content=(content if role == 'L1' else None),
                task_meta=gaps.public_task_meta(task))
            result['runtime_category'] = decision.get('category')
            result['runtime_confirmed'] = bool(decision.get('confirmed_by_runtime'))
            result['runtime_action'] = decision.get('action')
        except Exception:
            result['runtime_category'] = None
    if runtime is not None and runtime.store is not None:
        row = dict(
            kind='layered-information-classification', run_id=runtime.run_id,
            task_id=job['id'], role=role, category=result['category'],
            preset=result['preset'], unforeseen=result['unforeseen'],
            source_id=(result['source'] or {}).get('id'), reason=result['reason'],
            runtime_category=result.get('runtime_category'),
            runtime_confirmed=result.get('runtime_confirmed'),
            runtime_action=result.get('runtime_action'),
            gap_ref=runtime._artifact_ref(content), training_eligible=False,
        )
        public(row)
        runtime.store.append('raw', 'layered-information-classification:' + digest(
            [runtime.run_id, job['id'], role, result['category'], result['reason'],
             digest(content)]), row)
    return result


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


def _register_fetch_event(runtime, content, *, role, task_id, source, route='FETCH'):
    if route == 'ASK':
        category, reason = gaps.GAP_MISSING_REQUIREMENT, 'missingRequirement'
        source_ref = 'trusted-user-decision'
    else:
        category, reason = gaps.GAP_MISSING_FACT, 'missingFact'
        source_ref = 'trusted-source:' + str((source or {}).get('id') or 'contract')
    event = gaps._make_event(
        origin=task_id, node=task_id, resume=task_id, to='L0',
        category=category, reason=reason, blocked=True,
        refs=[source_ref], rules=[], route=route)
    runtime.register_trusted_event(event, content, context={'node_id': task_id})
    return event


def _request_from_source(runtime, original, *, role, task_id, source, category=None,
                         user_answer=None, user_answer_source=None, now=None):
    content = original.get('content') if isinstance(original, dict) else original
    active_category = category or (source or {}).get('recovery_category') or 'REPOSITORY_FACT'
    if active_category == 'USER_BUSINESS_DECISION' or source is None:
        _register_fetch_event(runtime, content, role=role, task_id=task_id,
                              source=source, route='ASK')
        digest_key = digest(content)
        validate_answer = None
        if user_answer is not None:
            validate_answer = lambda value, expected=copy.deepcopy(user_answer): value == expected
        return runtime.request_information(
            original, task_id=task_id, category='USER_BUSINESS_DECISION',
            missing='operator business decision required',
            why='%s requested a user-owned business decision' % role,
            expected_evidence='operator-owned business decision',
            blocked='%s node %s' % (role, task_id),
            cache_key='lw-d:user-decision:' + digest_key[:16],
            revision='operator-1', tool=None, arguments=None,
            user_answer=user_answer, user_answer_source=user_answer_source,
            now=now, max_requests=3, validate_observation=validate_answer)
    _register_fetch_event(runtime, content, role=role, task_id=task_id,
                          source=source, route='FETCH')
    return runtime.request_information(
        original, task_id=task_id, category=active_category,
        missing=source['missing'], why=source['why'],
        expected_evidence=source['expected_evidence'],
        blocked='%s node %s' % (role, task_id),
        cache_key=source['cache_key'], revision=source['revision'],
        tool='read_region',
        arguments={'path': source['path'], 'start_line': source['start_line'],
                   'end_line': source['end_line']},
        validate_observation=_observation_validator(source),
        max_requests=3, now=now)


def _evidence_clause(evidence, source):
    if str((source or {}).get('recovery_category') or '') == 'USER_BUSINESS_DECISION':
        value = evidence.get('value') if isinstance(evidence, dict) else None
        return ('USER_BUSINESS_DECISION: ' + canonical(value)).strip()
    value = evidence.get('value') if isinstance(evidence, dict) else None
    data = value.get('data') if isinstance(value, dict) and isinstance(value.get('data'), dict) else value
    text = str((data or {}).get('text') or '')
    anchors = [str(item).casefold() for item in source.get('anchors') or []]
    if not text or not all(anchor in text.casefold() for anchor in anchors):
        return None
    return source['evidence_clause']


class _EvidenceInjectionRejected(ValueError):
    """Runtime refused to inject an ID not backed by delivered evidence."""


def _l1_contract_predicate_entries(content):
    """Return every structured L1 predicate entry in contract requires/ensures."""
    contract = content.get('contract') if isinstance(content, dict) else None
    if not isinstance(contract, dict):
        return []
    entries = []
    for section in ('requires', 'ensures'):
        rows = contract.get(section)
        if not isinstance(rows, list):
            continue
        for index, item in enumerate(rows):
            if isinstance(item, dict) and isinstance(item.get('predicate'), str):
                entries.append((section, index, item))
    return entries


def _l1_structured_ref_locations(content):
    locations = []
    for section, index, item in _l1_contract_predicate_entries(content):
        refs = item.get('refs')
        if not isinstance(refs, list):
            continue
        for ref in refs:
            if isinstance(ref, str) and ref:
                locations.append(dict(section=section, index=index, ref=ref))
    return locations


def _inject_l1_resume_refs(content, *, evidence, source, evidence_ref,
                           injected_terms=None):
    """Deterministically attach one delivered evidence clause ID to L1 refs.

    The injection is structural and auditable: only a verified, actually
    delivered evidence artifact may contribute its own clause ID, and the
    returned provenance keeps model-declared refs separate from runtime
    injections.  The model's raw response artifact is never rewritten.
    """
    if (not isinstance(content, dict)
            or content.get('kind') != 'l1_formal_goal_contract'):
        raise ValueError('L1 resume output is not a formal goal contract')
    if not isinstance(evidence, dict) or evidence.get('verified') is not True:
        raise _EvidenceInjectionRejected(
            'refusing to inject evidence that was not verified as delivered')
    value = evidence.get('value')
    if value is None:
        raise _EvidenceInjectionRejected(
            'refusing to inject evidence without a delivered value')
    actual_ref = evidence.get('evidence_ref')
    if (not isinstance(actual_ref, str)
            or actual_ref != digest(value)):
        raise _EvidenceInjectionRejected(
            'refusing to inject evidence with an invalid delivered artifact ref')
    if evidence_ref is not None and evidence_ref != actual_ref:
        raise _EvidenceInjectionRejected(
            'evidence delivery ref does not match verified artifact')
    term = (source or {}).get('evidence_term')
    if not isinstance(term, str) or not term.strip():
        raise _EvidenceInjectionRejected(
            'delivered evidence has no clause ID')
    if _evidence_clause(evidence, source) is None:
        raise _EvidenceInjectionRejected(
            'delivered evidence does not satisfy source anchors')
    requested = [term] if injected_terms is None else list(injected_terms)
    if (not requested
            or any(not isinstance(item, str) or item != term for item in requested)):
        raise _EvidenceInjectionRejected(
            'refusing to inject an evidence clause ID that was not delivered')

    resumed = copy.deepcopy(content)
    before_locations = _l1_structured_ref_locations(resumed)
    model_declared_locations = [
        location for location in before_locations if location['ref'] == term
    ]
    runtime_injected_locations = []
    injection_reason = 'model_declared' if model_declared_locations else 'no_contract_predicate'
    if not model_declared_locations:
        entries = _l1_contract_predicate_entries(resumed)
        target_section = (
            'ensures' if any(section == 'ensures' for section, _, _ in entries)
            else 'requires' if any(section == 'requires' for section, _, _ in entries)
            else None
        )
        targets = [item for section, _, item in entries if section == target_section]
        max_items = layered.resolve_limits()['max_array_items']
        if targets:
            if any(len([ref for ref in (item.get('refs') or [])
                        if isinstance(ref, str)]) >= max_items
                   for item in targets):
                injection_reason = 'schema_capacity'
            else:
                for item in targets:
                    refs = list(item.get('refs') or [])
                    if term not in refs:
                        refs.append(term)
                        item['refs'] = refs
                injection_reason = 'runtime_injected'
        runtime_injected_locations = [
            location for location in _l1_structured_ref_locations(resumed)
            if location not in before_locations
        ]

    post_locations = _l1_structured_ref_locations(resumed)
    post_covered = [location for location in post_locations if location['ref'] == term]
    provenance = dict(
        policy='deterministic_runtime_refs',
        evidence_term=term,
        evidence_ref=actual_ref,
        model_declared_refs=sorted({location['ref'] for location in before_locations}),
        model_declared_locations=copy.deepcopy(model_declared_locations),
        model_declared_coverage=bool(model_declared_locations),
        runtime_injected_refs=sorted({location['ref'] for location in runtime_injected_locations}),
        runtime_injected_locations=copy.deepcopy(runtime_injected_locations),
        post_injection_refs=sorted({location['ref'] for location in post_locations}),
        post_injection_locations=copy.deepcopy(post_locations),
        post_injection_coverage=bool(post_covered),
        injection_provenance={term: (
            'model_declared' if model_declared_locations
            else 'runtime_injected' if runtime_injected_locations
            else 'missing')},
        injection_applied=bool(runtime_injected_locations),
        injection_reason=injection_reason,
        strict_track=True,
        injection_does_not_rehabilitate_model_declaration=True,
        training_eligible=False,
    )
    return resumed, provenance


def _ref_track_summary(compensation, final, *, evidence_term, evidence_ref,
                       repair_attempted, repair_status, verification_status,
                       verification_reason):
    compensation = compensation if isinstance(compensation, dict) else {}
    final = final if isinstance(final, dict) else {}
    return dict(
        strict_track=True,
        evidence_term=evidence_term,
        evidence_ref=evidence_ref,
        model_declared_ref_coverage=bool(compensation.get('model_declared_coverage')),
        model_declared_refs=list(compensation.get('model_declared_refs') or []),
        runtime_injected_refs=list(compensation.get('runtime_injected_refs') or []),
        post_injection_ref_coverage=bool(compensation.get('post_injection_coverage')),
        compensation_injection_provenance=copy.deepcopy(
            compensation.get('injection_provenance') or {}),
        final_model_declared_ref_coverage=bool(final.get('model_declared_coverage')),
        final_runtime_injected_refs=list(final.get('runtime_injected_refs') or []),
        final_post_injection_ref_coverage=bool(final.get('post_injection_coverage')),
        final_injection_provenance=copy.deepcopy(final.get('injection_provenance') or {}),
        repair_attempted=bool(repair_attempted),
        repair_status=repair_status,
        verification_status=verification_status,
        verification_reason=verification_reason,
        injection_does_not_rehabilitate_model_declaration=True,
        training_eligible=False,
    )


def _summarize_ref_track(task_results):
    tracks = [row.get('ref_track') for row in task_results
              if isinstance(row, dict) and isinstance(row.get('ref_track'), dict)]
    total = len(tracks)
    return dict(
        strict_track=True,
        l1_resume_cases=total,
        model_declared_ref_coverage=dict(
            covered=sum(1 for row in tracks if row.get('model_declared_ref_coverage')),
            total=total),
        post_injection_ref_coverage=dict(
            covered=sum(1 for row in tracks if row.get('post_injection_ref_coverage')),
            total=total),
        final_model_declared_ref_coverage=dict(
            covered=sum(1 for row in tracks
                        if row.get('final_model_declared_ref_coverage')),
            total=total),
        final_post_injection_ref_coverage=dict(
            covered=sum(1 for row in tracks
                        if row.get('final_post_injection_ref_coverage')),
            total=total),
        runtime_injected_cases=sum(
            1 for row in tracks if row.get('runtime_injected_refs')),
        final_runtime_injected_cases=sum(
            1 for row in tracks if row.get('final_runtime_injected_refs')),
        repair_attempted_cases=sum(
            1 for row in tracks if row.get('repair_attempted')),
        verified_cases=sum(
            1 for row in tracks if row.get('verification_status') == 'PASS'),
        injection_does_not_rehabilitate_model_declaration=True,
        training_eligible=False,
    )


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


def _inject_l1_evidence(projection, evidence, source):
    clause = _evidence_clause(evidence, source)
    if not clause:
        raise ValueError('recovered evidence lacks required contract anchors')
    resumed = copy.deepcopy(projection)
    term = source['evidence_term']
    hint = ('证据 %s 已由 L0 取回，必须写入 contract，并保留条款 ID %s：%s'
            % (term, term, clause))
    constraints = list(resumed.get('constraints') or [])
    limits = layered.resolve_limits()
    if len(constraints) >= limits['max_array_items']:
        constraints = constraints[:limits['max_array_items'] - 1]
    constraints.append(hint)
    resumed['constraints'] = constraints
    marker = '\n\n[已取回可信证据 %s] %s' % (term, clause)
    context = str(resumed.get('context') or '')
    if len(context) + len(marker) <= limits['max_text_chars']:
        resumed['context'] = context + marker
    layered.validate_role_projection('L1', resumed, view=lw.LIGHTWEIGHT_VIEW)
    return resumed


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


def _l1_prompt():
    base = layered.load_role_template('L1', view=lw.LIGHTWEIGHT_VIEW)
    return (base + '\n\n[本入口为 lw/0.1 D 路线] 只返回 l1_formal_goal_contract；'
            '先从当前任务提取可确定的目标、接口与义务。只有缺失事实使这些目标或契约'
            '无法被可靠表达时，才标记 blocking hole 并上行请求。若缺少的只是 L2 规划'
            '或 L3 实现所需的仓库策略常量，可保留对应的待核义务并交给下层请求；'
            '不要猜测常量，也不要仅为预设的缺口层次而请求。')


def _l2_prompt(job):
    prompt = ndt.d_l2_prompt(view=lw.LIGHTWEIGHT_VIEW) + (
        '\n- 每条 bcs.ensures 必须在某个 step 的 checks 中引用；不要漏项。')
    if job.get('gap_stage') == 'L3':
        prompt += (
            '\n- 本题 L2 只需给出行为步骤与验收检查；缺少具体实现常量时，'
            '可在 L3 实现阶段确认，不要仅在 L2 因实现常量未给出而停止规划。')
    return prompt


def _l3_prompt():
    return ndt.l3_ndt_prompt(group='D', view=lw.LIGHTWEIGHT_VIEW)


def _leak_meta(job):
    forbidden = []
    for item in job.get('forbidden_initial') or []:
        text = str(item)
        if text and text not in forbidden:
            forbidden.append(text)
    answer = []
    for item in job.get('answer_leak_terms') or []:
        text = str(item)
        if text and text not in answer:
            answer.append(text)
    canary = str(job.get('private_canary') or '')
    if canary and canary not in answer:
        answer.append(canary)
    return forbidden, answer, canary


def _scan_texts(job, texts, *, allow_forbidden=()):
    forbidden, answer, canary = _leak_meta(job)
    allowed = {str(item).casefold() for item in allow_forbidden if str(item)}
    forbidden_hits = {}
    answer_hits = {}
    canary_hits = []
    for label, text in texts.items():
        folded = str(text).casefold()
        fh = [term for term in forbidden
              if term.casefold() not in allowed and term.casefold() in folded]
        if fh:
            forbidden_hits[label] = fh
        ah = [term for term in answer if term.casefold() in folded]
        if ah:
            answer_hits[label] = ah
        if canary and canary.casefold() in folded:
            canary_hits.append(label)
    return dict(
        forbidden_terms=forbidden,
        answer_leak_terms=answer,
        hits=forbidden_hits,
        answer_hits=answer_hits,
        canary_present=bool(canary_hits),
        canary_hit_locations=sorted(set(canary_hits)),
        clean=not forbidden_hits and not answer_hits and not canary_hits,
        training_eligible=False,
    )


def _hard_leak_gate(job, texts, *, allow_forbidden=()):
    return _scan_texts(job, texts, allow_forbidden=allow_forbidden)


def _isolate_leak(store, runtime, *, job, phase, report):
    row = dict(
        kind='layered-information-leak-isolation', run_id=runtime.run_id,
        task_id=job['id'], node_id=job['id'], phase=phase,
        reason='LEAK_HARD_GATE', leak_audit=copy.deepcopy(report),
        isolated=True, training_eligible=False)
    public(row)
    if store is not None:
        store.append('raw', 'layered-information-leak-isolation:' + digest(
            [runtime.run_id, job['id'], phase, digest(report)]), row)
    return dict(
        task_id=job['id'], route=ROUTE, status='ISOLATED',
        business_verified=False, first_pass_verified=False, repaired=False,
        leak_isolated=True, leak_audit=report, stage=phase,
        lineage_complete=False, training_eligible=False)


def _leak_audit(store, run_id, job, *, initial_projections, initial_call_keys,
                prompts, allowed_forbidden=()):
    forbidden, answer, canary = _leak_meta(job)
    visible_records = [row for row in store.records('raw')
                       if row.get('kind') == 'teacher-visible-input'
                       and row.get('run_id') == run_id
                       and row.get('task_id') == job['id']]
    all_visible_texts = {}
    initial_visible_texts = {}
    for row in visible_records:
        try:
            text = canonical(store.read(row['projection_ref']))
        except Exception:
            continue
        key = row.get('call_key') or str(row.get('projection_ref'))
        all_visible_texts['visible:' + str(key)] = text
        if row.get('call_key') in initial_call_keys:
            initial_visible_texts['initial_visible:' + str(key)] = text
    fixed = {
        'masked_source': job.get('source') or '',
        'public_task': canonical(_public_task(job)),
        'system_prompt': '\n'.join(prompts),
    }
    initial_projection_texts = {
        'initial_projection:' + str(index): canonical(item)
        for index, item in enumerate(initial_projections)}
    initial_report = _scan_texts(job, {**fixed, **initial_projection_texts,
                                       **initial_visible_texts})
    all_report = _scan_texts(
        job,
        {**fixed, **initial_projection_texts, **all_visible_texts},
        allow_forbidden=allowed_forbidden)
    return dict(
        forbidden_terms=forbidden,
        answer_leak_terms=answer,
        hits=all_report['hits'],
        answer_hits=all_report['answer_hits'],
        initial_hits=initial_report['hits'],
        initial_answer_hits=initial_report['answer_hits'],
        canary_present=all_report['canary_present'],
        canary_hit_locations=all_report['canary_hit_locations'],
        clean=bool(all_report['clean'] and initial_report['clean']),
        scanned_positions=['masked_source', 'public_task', 'system_prompt',
                           'initial_projection', 'teacher_visible_input'],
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
                   response_schema=None, validator=None, system_prompt=None,
                   parent=None, parent_refs=None):
    worker = getattr(runtime, '_lw_d_role_worker', None)
    recorder.visible_input(task_id=task_id, role=role, projection=projection,
                           attempt=attempt, call_kind=call_kind)
    message = None
    error = None
    try:
        if worker is not None:
            message = worker.invoke(
                runtime, role, projection, trajectory_id=trajectory_id,
                invocation_id=invocation_id, task_id=task_id, attempt=attempt,
                call_kind=call_kind, response_schema=response_schema,
                validator=validator, system_prompt=system_prompt,
                parent=parent, parent_refs=parent_refs)
        else:
            message = runtime.invoke(
                role, projection, trajectory_id=trajectory_id,
                invocation_id=invocation_id, task_id=task_id, attempt=attempt,
                call_kind=call_kind, response_schema=response_schema,
                validator=validator, system_prompt=system_prompt,
                parent=parent, parent_refs=parent_refs)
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


def _l1_resume_repair(runtime, *, store, job, adapter, repair_producer, budget,
                      ledger, run_id, task_id, request_id, projection,
                      response_schema, bad_content, failure_reason,
                      validate_candidate):
    """Route one repairable L1_RESUME failure to the bounded DeepSeek repair route."""
    if adapter is None or repair_producer is None:
        return dict(status='DISABLED', verified=False, attempted=False,
                    reason='repair route unavailable', training_eligible=False)
    if getattr(adapter, 'repair_attempts', 0) > 0:
        return dict(status='SKIPPED', verified=False, attempted=False,
                    reason='per-task repair already used',
                    training_eligible=False)
    budget_limit = getattr(budget, 'repair_limit', 0)
    if budget is not None and getattr(budget, 'repair_calls', 0) >= budget_limit:
        return dict(status='BLOCKED', verified=False, attempted=False,
                    reason='repair cap reached', training_eligible=False)
    bridge = RepairBridge(store, adapter)
    failure = dict(
        stage='lw-d.L1_RESUME', category='MODEL_ERROR',
        reason=str(failure_reason), error_type='L1ResumeVerificationError',
        repairable=True,
    )
    context = dict(
        role='L1', projection=copy.deepcopy(projection),
        response_schema=copy.deepcopy(response_schema),
        validation_profile='layered_role_output',
        limits=copy.deepcopy(runtime.limits),
    )

    def validate_repaired(value):
        public(value)
        return validate_candidate(value)

    producer = getattr(getattr(runtime, 'invoker', None), 'producer', None)
    item = bridge.enqueue_failure(
        run_id=run_id, task_id=task_id + ':l1_resume', target=task_id,
        failure_id='lw-d-l1-resume:' + str(request_id), failure=failure,
        before=context, after=context, context=context,
        candidate=bad_content, mode=getattr(producer, 'mode', 'unknown'),
        source_record_id='lw-d-l1-resume:' + str(request_id),
    )
    used = set()
    if ledger is not None:
        used = {int(row.get('attempt') or 0) for row in ledger.completed_calls(run_id)
                if str(row.get('task_id')) == str(task_id)
                and row.get('layer') == 'L1'}
    repair_attempt = max(used, default=1) + 1
    try:
        outcome = bridge.maybe_repair(
            item, operation_id='lw-d-l1-resume-repair:' + str(request_id),
            response_schema=response_schema, validate=validate_repaired,
            validate_label='layered_role_output:L1_RESUME',
            ledger_context=dict(
                run_id=run_id, task_id=task_id, layer='L1',
                attempt=repair_attempt, call_kind='repair',
                route='REPAIR_L1_RESUME',
                original_call_key=(
                    ledger.idempotency_key(run_id, task_id, 'L1', 2, 'compensation')
                    if ledger is not None else None),
            ),
        )
    except Exception as error:
        return dict(status='REPAIR_ERROR', verified=False, attempted=True,
                    error_type=type(error).__name__, training_eligible=False,
                    attempts=repair_attempt)
    attempted = outcome.get('status') in {'VERIFIED', 'REJECTED', 'PROVIDER_ERROR'}
    if ledger is not None:
        try:
            ledger.record_route(
                run_id=run_id, task_id=task_id, layer='L1', attempt=2,
                category='BUSINESS_SEMANTIC', route='REPAIR_L1_RESUME',
                repair_allowed=True, repair_attempted=attempted,
                repair_status=outcome.get('status'),
                revalidated=outcome.get('status') in {'VERIFIED', 'REJECTED'},
                original_call_key=ledger.idempotency_key(
                    run_id, task_id, 'L1', 2, 'compensation'),
                repair_call_key=(
                    ledger.idempotency_key(run_id, task_id, 'L1', repair_attempt, 'repair')
                    if attempted else None),
                outcome_status=outcome.get('status'), failure=failure,
                provider=getattr(producer, 'provider', None),
                model=getattr(producer, 'model', None),
            )
        except Exception:
            pass
    return dict(
        status=outcome.get('status'), verified=bool(outcome.get('verified')),
        attempted=attempted, output=copy.deepcopy(outcome.get('output')),
        reason=outcome.get('reason'), error_type=outcome.get('error_type'),
        item_id=outcome.get('item_id'), operation_id=outcome.get('operation_id'),
        repair_trace_ref=outcome.get('repair_trace_ref'),
        transport=outcome.get('transport'), ledger_attempt=repair_attempt,
        training_eligible=False,
    )


def _record_l1_ref_provenance(store, *, run_id, task_id, request_id, attempt,
                              evidence_ref, evidence_term, compensation,
                              final, compensation_content, final_content,
                              repair, verification_status, verification_reason):
    compensation_ref = (store.artifact(compensation_content)
                        if compensation_content is not None else None)
    final_ref = store.artifact(final_content) if final_content is not None else None
    row = dict(
        kind='lw-d-l1-ref-provenance', run_id=run_id, task_id=task_id,
        request_id=request_id, role='L1', stage='L1_RESUME',
        attempt=attempt, evidence_ref=evidence_ref, evidence_term=evidence_term,
        policy='deterministic_runtime_refs',
        compensation_content_ref=compensation_ref,
        final_content_ref=final_ref,
        compensation=copy.deepcopy(compensation),
        final=copy.deepcopy(final),
        model_declared_refs=list((compensation or {}).get('model_declared_refs') or []),
        model_declared_ref_coverage=bool(
            (compensation or {}).get('model_declared_coverage')),
        runtime_injected_refs=list((final or {}).get('runtime_injected_refs') or []),
        post_injection_refs=list((final or {}).get('post_injection_refs') or []),
        post_injection_ref_coverage=bool(
            (final or {}).get('post_injection_coverage')),
        injection_provenance=copy.deepcopy((final or {}).get('injection_provenance') or {}),
        verification_status=verification_status,
        verification_reason=verification_reason,
        repair_attempted=bool((repair or {}).get('attempted')),
        repair_status=(repair or {}).get('status'),
        repair_verified=bool((repair or {}).get('verified')),
        repair_ledger_attempt=(repair or {}).get('ledger_attempt'),
        injection_does_not_rehabilitate_model_declaration=True,
        strict_track=True, training_eligible=False,
    )
    public(row)
    record_id = 'lw-d-l1-ref-provenance:' + digest([
        run_id, task_id, request_id, attempt, verification_status,
        compensation_ref, final_ref, row.get('repair_status'),
    ])
    store.append('raw', record_id, row)
    return record_id, row


def _operator_user_answer(job, role):
    answers = job.get('user_answers')
    if not isinstance(answers, dict):
        return None
    for key in (role + ':' + job['id'], role, job['id'], 'default'):
        value = answers.get(key)
        if isinstance(value, dict) and 'value' in value:
            return dict(value)
    return None


def _allowed_forbidden_terms(job, evidence, source):
    forbidden, _, _ = _leak_meta(job)
    pieces = [str((source or {}).get('evidence_clause') or '')]
    value = evidence.get('value') if isinstance(evidence, dict) else None
    if value is not None:
        pieces.append(canonical(value))
    haystack = '\n'.join(pieces).casefold()
    return [term for term in forbidden if term.casefold() in haystack]


def _handle_role_gap(runtime, recorder, ledger, store, *, job, task, role, message,
                     projection, role_schema, role_prompt, run_id, request_ids,
                     l1_content=None, repair_adapter=None, repair_producer=None,
                     budget=None, repair_limit=0):
    """Classify one role gap, then cache/L0/ask_user resume or safe-stop."""
    content = message.get('content')
    classification = _classify_and_match(
        content, job, role=role, projection=projection, task=task, runtime=runtime)
    category = classification['category']
    source = classification['source']
    reason = classification['reason']
    if reason == 'EVIDENCE_CONFLICT' or category == 'EVIDENCE_CONFLICT':
        _record_unresolved(runtime, task_id=job['id'], node_id=job['id'], role=role,
                           original=message, reason='EVIDENCE_CONFLICT', source=source)
        return dict(kind='SAFE_STOP', reason='EVIDENCE_CONFLICT', request_id=None,
                    evidence_ref=None, classification=classification)
    outcome = None
    request_id = None
    if source is None:
        if category != 'USER_BUSINESS_DECISION':
            _record_unresolved(runtime, task_id=job['id'], node_id=job['id'], role=role,
                               original=message, reason=reason or 'NO_TRUSTED_SOURCE',
                               source=None)
            return dict(kind='SAFE_STOP', reason=reason or 'NO_TRUSTED_SOURCE',
                        request_id=None, evidence_ref=None, classification=classification)
        # ask_user: first record ASK_USER, then resume only with operator answer.
        answer = _operator_user_answer(job, role)
        outcome = _request_from_source(
            runtime, message, role=role, task_id=job['id'], source=None,
            category='USER_BUSINESS_DECISION')
        request_id = outcome.get('request_id')
        if request_id:
            request_ids.append(request_id)
        recorder.record_tools(task_id=job['id'], request_id=request_id)
        worker = getattr(runtime, '_lw_d_role_worker', None)
        if outcome.get('status') == 'ASK_USER' and answer is None and worker is not None:
            answer = worker.operator_answer(request_id)
        if outcome.get('status') == 'ASK_USER' and answer is not None:
            outcome = _request_from_source(
                runtime, message, role=role, task_id=job['id'], source=None,
                category='USER_BUSINESS_DECISION',
                user_answer=copy.deepcopy(answer.get('value')),
                user_answer_source=str(answer.get('source') or 'operator-owned'))
            recorder.record_tools(task_id=job['id'], request_id=request_id)
        if worker is not None:
            worker.on_request(outcome)
        if outcome.get('status') != 'RECOVERABLE':
            _record_unresolved(runtime, task_id=job['id'], node_id=job['id'], role=role,
                               original=message, reason='USER_INPUT_REQUIRED',
                               source=None)
            return dict(kind='SAFE_STOP', reason='USER_INPUT_REQUIRED',
                        request_id=request_id, evidence_ref=None,
                        classification=classification)
    else:
        outcome = _request_from_source(
            runtime, message, role=role, task_id=job['id'], source=source,
            category=category)
        request_id = outcome.get('request_id')
        if request_id:
            request_ids.append(request_id)
        recorder.record_tools(task_id=job['id'], request_id=request_id)
        worker = getattr(runtime, '_lw_d_role_worker', None)
        if worker is not None:
            worker.on_request(outcome)
        if outcome.get('status') != 'RECOVERABLE':
            failure_reason = outcome.get('reason') or outcome.get('status') or 'UNAVAILABLE'
            _record_unresolved(runtime, task_id=job['id'], node_id=job['id'], role=role,
                               original=message, reason=failure_reason, source=source)
            return dict(kind='SAFE_STOP', reason=failure_reason,
                        request_id=request_id,
                        evidence_ref=outcome.get('evidence_ref'),
                        classification=classification)
    evidence = outcome['evidence']
    evidence_ref = evidence['evidence_ref']
    if source is None and category == 'USER_BUSINESS_DECISION':
        source = dict(id='user-decision',
                      recovery_category='USER_BUSINESS_DECISION',
                      evidence_term='ev_user_decision', evidence_clause='',
                      anchors=[], path='', start_line=1, end_line=1)
    verify_rows = []
    ref_track = None
    ref_provenance_ref = None
    comp_state = {}
    repair_state = {}
    if role == 'L1':
        resumed_projection = _inject_l1_evidence(projection, evidence, source or {})
        resumed_schema = layered.role_output_schema('L1', projection=resumed_projection)
        resumed_validator = lambda value: layered.validate_role_output(
            'L1', value, projection=resumed_projection, view=lw.LIGHTWEIGHT_VIEW)
        required_term = (source or {}).get('evidence_term') or ''

        def check_l1_content(value):
            if not isinstance(value, dict) or value.get('kind') != 'l1_formal_goal_contract':
                return None, None, 'not_l1_contract'
            try:
                resumed_validator(value)
            except Exception:
                return None, None, 'strict_validator_failed'
            if any(row.get('blocking') is True for row in value.get('holes') or []):
                return None, None, 'blocking_hole_remaining'
            try:
                injected, provenance = _inject_l1_resume_refs(
                    value, evidence=evidence, source=source or {},
                    evidence_ref=evidence_ref)
            except _EvidenceInjectionRejected:
                raise
            try:
                resumed_validator(injected)
            except Exception:
                return None, provenance, 'post_injection_validator_failed'
            if any(row.get('blocking') is True for row in injected.get('holes') or []):
                return None, provenance, 'blocking_hole_remaining'
            if not provenance.get('post_injection_coverage'):
                return None, provenance, provenance.get('injection_reason') or 'evidence_ref_missing'
            return injected, provenance, None

        def validate_repair_candidate(value):
            injected, provenance, failure_reason = check_l1_content(value)
            if failure_reason is not None:
                raise ValueError(
                    'L1_RESUME original Validator rejected repair: ' + str(failure_reason))
            repair_state['provenance'] = copy.deepcopy(provenance)
            repair_state['content'] = copy.deepcopy(injected)
            return copy.deepcopy(injected)

        def verify(result):
            value = result.get('content') if isinstance(result, dict) else result
            if 'original_content' not in comp_state:
                comp_state['original_content'] = copy.deepcopy(value)
                comp_state['original_message'] = (
                    copy.deepcopy(result) if isinstance(result, dict)
                    else copy.deepcopy(value))
            try:
                injected, provenance, failure_reason = check_l1_content(value)
            except _EvidenceInjectionRejected as error:
                comp_state['provenance'] = None
                comp_state['final_provenance'] = None
                comp_state['reason'] = 'evidence_delivery_invalid'
                comp_state['error'] = str(error)
                comp_state['repairable'] = False
                return False
            comp_state['provenance'] = copy.deepcopy(provenance)
            comp_state['reason'] = failure_reason
            if failure_reason is None:
                comp_state['final_content'] = copy.deepcopy(injected)
                comp_state['final_provenance'] = copy.deepcopy(provenance)
                comp_state['repairable'] = False
                if isinstance(result, dict):
                    result['content'] = copy.deepcopy(injected)
                    result['l1_ref_provenance'] = copy.deepcopy(provenance)
                return True
            comp_state['final_content'] = copy.deepcopy(value)
            comp_state['final_provenance'] = copy.deepcopy(provenance)
            comp_state['repairable'] = True
            already_repaired = (
                isinstance(result, dict) and result.get('transport') == 'repair')
            if (already_repaired or repair_adapter is None or repair_producer is None
                    or getattr(repair_adapter, 'repair_attempts', 0) > 0):
                return False
            outcome = _l1_resume_repair(
                runtime, store=store, job=job, adapter=repair_adapter,
                repair_producer=repair_producer, budget=budget, ledger=ledger,
                run_id=run_id, task_id=job['id'], request_id=request_id,
                projection=resumed_projection, response_schema=resumed_schema,
                bad_content=copy.deepcopy(value), failure_reason=failure_reason,
                validate_candidate=validate_repair_candidate)
            repair_state.update(copy.deepcopy(outcome))
            if outcome.get('verified') and outcome.get('output') is not None:
                repaired = copy.deepcopy(outcome['output'])
                repaired_provenance = copy.deepcopy(
                    repair_state.get('provenance') or comp_state.get('provenance'))
                comp_state['final_content'] = repaired
                comp_state['final_provenance'] = repaired_provenance
                comp_state['reason'] = None
                comp_state['repaired'] = True
                if isinstance(result, dict):
                    result['content'] = copy.deepcopy(repaired)
                    result['transport'] = 'repair'
                    result['repair'] = dict(
                        status=outcome.get('status'), verified=True,
                        ledger_attempt=outcome.get('ledger_attempt'),
                        item_id=outcome.get('item_id'),
                        operation_id=outcome.get('operation_id'),
                        training_eligible=False)
                    result['l1_ref_provenance'] = copy.deepcopy(repaired_provenance)
                return True
            return False
    elif role == 'L2':
        resumed_projection = _inject_l2_evidence(projection, evidence, source or {})
        resumed_schema = ndt._ndt_l2_schema(resumed_projection, view=lw.LIGHTWEIGHT_VIEW)
        resumed_validator = ndt._ndt_l2_validator(
            resumed_projection, view=lw.LIGHTWEIGHT_VIEW)
        required_term = (source or {}).get('evidence_term') or ''

        def verify(result):
            value = result.get('content') if isinstance(result, dict) else result
            if not isinstance(value, dict) or layered.is_gap_output('L2', value):
                return False
            try:
                resumed_validator(value)
                return recovery.verify_l2_plan(
                    result, projection=resumed_projection, evidence=evidence,
                    required_terms=((required_term,) if required_term else ()),
                    view=lw.LIGHTWEIGHT_VIEW)
            except Exception:
                return False
    else:
        resumed_projection = _inject_l3_evidence(projection, evidence, source or {})
        resumed_schema = layered.role_output_schema(
            'L3', projection=resumed_projection, view=lw.LIGHTWEIGHT_VIEW)
        resumed_validator = lambda value: layered.validate_role_output(
            'L3', value, projection=resumed_projection,
            limits=runtime.limits, view=lw.LIGHTWEIGHT_VIEW)

        def verify(result):
            value = result.get('content') if isinstance(result, dict) else result
            if not isinstance(value, dict) or layered.is_gap_output('L3', value):
                return False
            try:
                checked = ndt._verify_ndt_business(
                    task, value, resumed_projection,
                    trajectory_id='recovery:' + str(request_id),
                    attempt_id='lw-d-verify:' + str(request_id),
                    limits=runtime.limits, view=lw.LIGHTWEIGHT_VIEW)
            except Exception:
                return False
            verify_rows.append(checked)
            return checked.get('status') == 'PASS'

    allowed_key = _allowed_forbidden_terms(job, evidence, source)
    resume_report = _hard_leak_gate(
        job, {'resumed_projection': canonical(resumed_projection)},
        allow_forbidden=allowed_key)
    if not resume_report['clean']:
        return dict(kind='ISOLATED', report=resume_report,
                    phase=role + '_RESUME', request_id=request_id,
                    evidence_ref=evidence_ref)
    store.append('raw', 'layered-information-injection:' + digest(
        [run_id, job['id'], request_id, role, evidence_ref]), dict(
            kind='layered-information-injection', run_id=run_id,
            task_id=job['id'], request_id=request_id, role=role,
            evidence_ref=evidence_ref,
            initial_projection_digest=digest(projection),
            resumed_projection_digest=digest(resumed_projection),
            evidence_term=(source or {}).get('evidence_term'),
            evidence_source=outcome.get('source'),
            refs_policy=('deterministic_runtime_refs' if role == 'L1' else None),
            training_eligible=False))
    role_orig_view = (runtime.trajectory.find_view(message.get('invocation_id'))
                      if isinstance(message, dict) else None)
    role_orig_view_ref = (role_orig_view or {}).get('record_id')
    observation_view_ref = None
    try:
        if runtime is not None:
            observation_view_ref, _ = record_role_decision_candidate(
                store, run_id=run_id, task_id=job['id'], role='L0',
                invocation_id='lw-d-recovery:%s:%s' % (role, request_id),
                call_kind='recovery_observation', attempt=1,
                projection=None, projection_ref=None,
                message={'content': dict(
                    kind='recovery_observation', request_id=request_id,
                    requested_role=role, source=outcome.get('source'),
                    status=outcome.get('status'),
                    evidence_ref=evidence.get('evidence_ref'))},
                raw_ref=evidence.get('evidence_ref'),
                parent=role_orig_view_ref,
                parent_refs=[ref for ref in (role_orig_view_ref,) if ref],
                source_refs=_task_source_refs(store, run_id=run_id, task_id=job['id']),
                versions=runtime.trajectory.view_versions({}),
                model_generated=False, transport='runtime-recovery',
                label_scope='runtime_tool_observation', purpose='layered_trace',
                runtime_assembled=True, negative_control=False)
    except Exception:
        observation_view_ref = None
    resume_parent_ref = observation_view_ref or role_orig_view_ref
    resume_parent_refs = [ref for ref in (role_orig_view_ref,
                                          observation_view_ref) if ref]
    attempt = recovery.resume_attempt(runtime, job['id'], role)
    invocation_id = 'lw-d-resume:%s:%s' % (job['id'], role)
    visible_input = dict(
        task_id=job['id'], role=role, attempt=attempt,
        call_kind='compensation')
    recorder.visible_input(projection=resumed_projection, **visible_input)
    resumed = None
    error = None
    try:
        worker = getattr(runtime, '_lw_d_role_worker', None)
        resume_call = (worker.resume_information if worker is not None
                       else lambda runtime, recovery, projection, **details:
                       runtime.resume_information(recovery, projection, **details))
        resumed = resume_call(
            runtime, outcome, resumed_projection, invocation_id=invocation_id,
            attempt=attempt, verify_result=verify, response_schema=resumed_schema,
            system_prompt=role_prompt, validator=resumed_validator,
            parent=resume_parent_ref, parent_refs=resume_parent_refs)
    except Exception as exc:
        error = exc
        raise
    finally:
        ledger_row = _ledger_row(ledger, run_id, job['id'], role, attempt, 'compensation')
        if role == 'L1' and comp_state.get('original_message') is not None:
            recorder.proposal_and_settlement(
                task_id=job['id'], role=role, attempt=attempt,
                call_kind='compensation',
                message=comp_state.get('original_message'),
                ledger_row=ledger_row, error=error)
            if repair_state.get('attempted'):
                recorder.record_ledger_calls(task_id=job['id'], ledger=ledger,
                                             run_id=run_id)
        elif resumed is not None or error is not None:
            recorder.proposal_and_settlement(
                task_id=job['id'], role=role, attempt=attempt,
                call_kind='compensation', message=resumed, ledger_row=ledger_row,
                error=error)
    verification_status = resumed.get('recovery_verification')
    checked = verify_rows[-1] if verify_rows else None
    if role == 'L1':
        compensation_provenance = comp_state.get('provenance')
        final_provenance = comp_state.get('final_provenance') or compensation_provenance
        verification_reason = comp_state.get('reason')
        ref_track = _ref_track_summary(
            compensation_provenance, final_provenance,
            evidence_term=required_term, evidence_ref=evidence_ref,
            repair_attempted=bool(repair_state.get('attempted')),
            repair_status=repair_state.get('status'),
            verification_status=verification_status,
            verification_reason=verification_reason)
        ref_provenance_ref, _ = _record_l1_ref_provenance(
            store, run_id=run_id, task_id=job['id'], request_id=request_id,
            attempt=attempt, evidence_ref=evidence_ref,
            evidence_term=required_term, compensation=compensation_provenance,
            final=final_provenance,
            compensation_content=comp_state.get('original_content'),
            final_content=comp_state.get('final_content'),
            repair=repair_state, verification_status=verification_status,
            verification_reason=verification_reason)
        if repair_state.get('attempted'):
            recorder.record_ledger_calls(task_id=job['id'], ledger=ledger,
                                         run_id=run_id)
    detail = dict(evidence_ref=evidence_ref,
                  term=(source or {}).get('evidence_term'))
    if role == 'L1':
        detail.update(
            ref_provenance_ref=ref_provenance_ref,
            model_declared_ref_coverage=bool(
                (ref_track or {}).get('model_declared_ref_coverage')),
            post_injection_ref_coverage=bool(
                (ref_track or {}).get('post_injection_ref_coverage')),
            runtime_injected_refs=list(
                (ref_track or {}).get('runtime_injected_refs') or []),
            verification_reason=(ref_track or {}).get('verification_reason'),
            repair_attempted=bool(repair_state.get('attempted')),
            repair_status=repair_state.get('status'))
    _record_verification(
        store, run_id=run_id, task_id=job['id'], request_id=request_id,
        stage=role + '_resume', status=verification_status,
        detail=detail,
        test_result=(checked.get('test_result') if checked else
                     dict(status=verification_status, cases=verify_rows)))
    if role == 'L3' and isinstance(checked, dict):
        resumed_view = runtime.trajectory.find_view(invocation_id)
        resumed_view_ref = ((resumed_view or {}).get('record_id')
                            or observation_view_ref or role_orig_view_ref)
        _record_layered_verification(
            runtime, checked, parent=resumed_view_ref,
            parent_refs=[ref for ref in (resumed_view_ref, role_orig_view_ref,
                                         observation_view_ref) if ref])
    if verification_status != 'PASS':
        failure_category = None
        if role == 'L1':
            failure_category = (
                'ENVIRONMENT_INFRASTRUCTURE'
                if (comp_state.get('reason') == 'evidence_delivery_invalid'
                    or repair_state.get('status') in {
                        'PROVIDER_ERROR', 'BLOCKED', 'REPAIR_ERROR'})
                else 'MODEL_ERROR')
        return dict(kind='FAILED', stage=role + '_RESUME',
                    verification=verification_status, request_id=request_id,
                    evidence_ref=evidence_ref, classification=classification,
                    repaired=bool(repair_state.get('attempted')),
                    repair_status=repair_state.get('status'),
                    failure_category=failure_category,
                    ref_track=ref_track,
                    ref_provenance_ref=ref_provenance_ref)
    return dict(
        kind='RECOVERED', message=resumed, projection=resumed_projection,
        request_id=request_id, evidence_ref=evidence_ref,
        recovery_source=outcome.get('source'), source_meta=source,
        evidence=evidence, verification=checked,
        verification_status=verification_status,
        classification=classification, ref_track=ref_track,
        ref_provenance_ref=ref_provenance_ref,
        repaired=bool(repair_state.get('attempted')),
        repair_status=repair_state.get('status'))

def _run_job_flow(store, job, *, run_id, producer, budget, ledger, recorder,
                  repair_producer=None, repair_adapter=None, repair_limit=0,
                  role_worker=None):
    """Execute one lw/0.1 D-route job with live L1, generic gaps and hard leak gates."""
    task_id = job['id']
    expected_stage = job.get('gap_stage')
    view_versions, catalog_snapshot_version = _current_view_versions()
    catalog_digest = view_versions['catalog']
    provider_digest = view_versions['provider']
    executor_snapshot_digest = view_versions['executor_snapshot']
    runtime = layered.LayeredRuntime(
        producer, store=store, run_id=run_id, ledger=ledger,
        view=lw.LIGHTWEIGHT_VIEW, routing_mode=gaps.ROUTING_MODE_EVIDENCE,
        repair_adapter=(repair_adapter if repair_adapter is not None else False),
        repo=job.get('public_repo') or {}, versions=view_versions)
    runtime._lw_d_role_worker = role_worker
    task = dict(
        id=task_id, function=job['function'], path=job['path'],
        signature=job['signature'], return_type=job['return_type'],
        task=job['description'], constraints=list(job['constraints']),
        symbols=list(job['symbols']), output_type=copy.deepcopy(job['output_type']),
        source=job['source'], region=copy.deepcopy(job['region']),
        base_hash=job['base_hash'], hidden_cases=copy.deepcopy(job['hidden_cases']),
        hidden_obligations=copy.deepcopy(job['hidden_obligations']),
        expected_semantics=copy.deepcopy(job['expected_semantics']),
        specified=True,
        missing_facts=[],
        candidates={}, primitives=[], training_eligible=False)
    l1_prompt = _l1_prompt()
    l2_prompt_base = _l2_prompt(job)
    l3_prompt = _l3_prompt()
    l1_constraints = list(job['constraints'])
    if job.get('stage_hint'):
        l1_constraints.append(job['stage_hint'])
    l1_projection = dict(node_id=task_id, task=job['description'],
                         constraints=l1_constraints, context=job['source'])
    layered.validate_role_projection('L1', l1_projection, view=lw.LIGHTWEIGHT_VIEW)
    pre_report = _hard_leak_gate(job, {
        'public_task': canonical(_public_task(job)),
        'masked_source': job['source'],
        'l1_prompt': l1_prompt,
        'initial_L1_projection': canonical(l1_projection),
    })
    if not pre_report['clean']:
        return _isolate_leak(store, runtime, job=job, phase='PRECHECK_L1',
                             report=pre_report)
    l1_schema = layered.role_output_schema('L1', projection=l1_projection)
    l1_validator = lambda value: layered.validate_role_output(
        'L1', value, projection=l1_projection, view=lw.LIGHTWEIGHT_VIEW)
    l1_attempts = 0
    l1_message = None
    l1_content = None
    l1_projection_current = l1_projection
    initial_projections = []
    initial_call_keys = set()
    allowed_forbidden = []
    request_ids = []
    request_outcome = None
    recovery_source = None
    evidence_ref = None
    any_gap_requested = False
    any_recovery = False
    contract_revision_used = False
    classifications = []
    l1_ref_track = None
    l1_ref_provenance_ref = None
    l1_original_key = digest([run_id, task_id, 'L1', 1, 'original'])
    initial_call_keys.add(l1_original_key)
    initial_projections.append(copy.deepcopy(l1_projection))

    # ---- live L1 ----
    try:
        l1_message = _invoke_traced(
            runtime, recorder, ledger, task_id=task_id, role='L1',
            projection=l1_projection, trajectory_id='lw-d-original:' + task_id,
            invocation_id='lw-d-original:%s:L1:a1' % task_id, attempt=1,
            call_kind='original', response_schema=l1_schema,
            validator=l1_validator, system_prompt=l1_prompt)
        l1_attempts = 1
    except Exception as error:
        failure = classify_failure(error)
        return dict(task_id=task_id, route=ROUTE, status='FAILED',
                    stage='L1', reason='l1_invocation_failed',
                    failure_category=failure.get('category'),
                    error_type=type(error).__name__,
                    business_verified=False, first_pass_verified=False,
                    repaired=False, training_eligible=False)
    l1_content = l1_message.get('content') or {}

    def _l1_accepted(res):
        return isinstance(res, dict) and res.get('accepted_content_ref') is not None

    def _apply_l1_recovery(gap_result):
        nonlocal l1_message, l1_content, l1_projection_current
        nonlocal request_outcome, recovery_source, evidence_ref, any_recovery
        nonlocal resolution, l1_ref_track, l1_ref_provenance_ref
        if gap_result['kind'] == 'RECOVERED':
            l1_message = gap_result['message']
            l1_content = l1_message.get('content') or {}
            l1_projection_current = gap_result['projection']
            request_outcome = dict(status='RECOVERABLE')
            recovery_source = gap_result.get('recovery_source')
            evidence_ref = gap_result.get('evidence_ref')
            any_recovery = True
            l1_ref_track = copy.deepcopy(gap_result.get('ref_track'))
            l1_ref_provenance_ref = gap_result.get('ref_provenance_ref')
            allowed_forbidden.extend(_allowed_forbidden_terms(
                job, gap_result['evidence'], gap_result.get('source_meta')))
            _record_evidence_use(
                store, run_id=run_id, task_id=task_id,
                request_id=gap_result['request_id'], stage='L1',
                evidence_ref=evidence_ref,
                output_ref=store.artifact(l1_content),
                output_digest=digest(l1_content),
                term_ids=[(gap_result.get('source_meta') or {}).get('evidence_term')],
                matched_terms=[term for term in (gap_result.get('source_meta') or {}).get('anchors') or []
                               if term.casefold() in canonical(l1_content).casefold()])
            resolution = runtime.resolve_l1(
                l1_content, gaps.l1_resolution_context(task, l1_projection_current))
            return None
        if gap_result['kind'] == 'ISOLATED':
            return _isolate_leak(store, runtime, job=job,
                                 phase=gap_result.get('phase', 'L1_RESUME'),
                                 report=gap_result['report'])
        if gap_result['kind'] == 'SAFE_STOP':
            stop = _safe_stop(store, runtime, task_id=task_id, role='L1',
                              request_id=gap_result.get('request_id'),
                              reason=gap_result['reason'], original=l1_message,
                              evidence_ref=gap_result.get('evidence_ref'))
            stop['leak_audit'] = _leak_audit(
                store, run_id, job,
                initial_projections=initial_projections,
                initial_call_keys=initial_call_keys,
                prompts=[l1_prompt, l2_prompt_base, l3_prompt],
                allowed_forbidden=allowed_forbidden)
            return stop if stop['leak_audit']['clean'] else _isolate_leak(
                store, runtime, job=job, phase='SAFE_STOP_LEAK',
                report=stop['leak_audit'])
        if gap_result.get('ref_track') is not None:
            l1_ref_track = copy.deepcopy(gap_result.get('ref_track'))
            l1_ref_provenance_ref = gap_result.get('ref_provenance_ref')
        return dict(task_id=task_id, route=ROUTE, status='FAILED',
                    stage=gap_result.get('stage', 'L1_RESUME'),
                    reason=gap_result.get('verification'),
                    request_id=gap_result.get('request_id'),
                    evidence_ref=gap_result.get('evidence_ref'),
                    gap_requested=True, recovery_observed=any_recovery,
                    recovery_status=('RECOVERABLE' if any_recovery else None),
                    recovery_source=recovery_source,
                    failure_category=gap_result.get('failure_category'),
                    ref_track=l1_ref_track,
                    ref_provenance_ref=l1_ref_provenance_ref,
                    business_verified=False, first_pass_verified=False,
                    repaired=bool(gap_result.get('repaired')),
                    training_eligible=False)

    resolution = None
    event = None
    if ablation._l1_has_blocking_holes(l1_content):
        any_gap_requested = True
        probe = _classify_and_match(
            l1_content, job, role='L1', projection=l1_projection_current,
            task=task, runtime=None)
        if probe.get('source') is not None or probe.get('category') == 'USER_BUSINESS_DECISION':
            gap_result = _handle_role_gap(
                runtime, recorder, ledger, store, job=job, task=task, role='L1',
                message=l1_message, projection=l1_projection_current,
                role_schema=l1_schema, role_prompt=l1_prompt, run_id=run_id,
                request_ids=request_ids, repair_adapter=repair_adapter,
                repair_producer=repair_producer, budget=budget,
                repair_limit=repair_limit)
            classifications.append(gap_result.get('classification'))
            terminal = _apply_l1_recovery(gap_result)
            if terminal is not None:
                return terminal
        else:
            resolution = runtime.resolve_l1(
                l1_content, gaps.l1_resolution_context(task, l1_projection_current))
            event = resolution.get('event')
            if (event is not None and ablation._l1_model_correction(event)
                    and not contract_revision_used
                    and job.get('allows_contract_revision', True)):
                contract_revision_used = True
                revised_projection = copy.deepcopy(l1_projection_current)
                revised_projection.setdefault('constraints', []).append(
                    ablation._l1_correction_message(event))
                layered.validate_role_projection('L1', revised_projection,
                                                 view=lw.LIGHTWEIGHT_VIEW)
                revision_report = _hard_leak_gate(
                    job, {'revised_L1_projection': canonical(revised_projection)},
                    allow_forbidden=allowed_forbidden)
                if not revision_report['clean']:
                    return _isolate_leak(store, runtime, job=job,
                                         phase='L1_REVISION', report=revision_report)
                revision_attempt = recovery.resume_attempt(runtime, task_id, 'L1')
                revision_schema = layered.role_output_schema(
                    'L1', projection=revised_projection)
                revision_validator = lambda value: layered.validate_role_output(
                    'L1', value, projection=revised_projection,
                    view=lw.LIGHTWEIGHT_VIEW)
                try:
                    l1_prev_view = runtime.trajectory.find_view(
                        l1_message.get('invocation_id')) if l1_message else None
                    l1_prev_ref = (l1_prev_view or {}).get('record_id')
                    revised = _invoke_traced(
                        runtime, recorder, ledger, task_id=task_id, role='L1',
                        projection=revised_projection,
                        trajectory_id='lw-d-original:' + task_id,
                        invocation_id='lw-d-original:%s:L1:revision' % task_id,
                        attempt=revision_attempt, call_kind='compensation',
                        response_schema=revision_schema,
                        validator=revision_validator, system_prompt=l1_prompt,
                        parent=l1_prev_ref,
                        parent_refs=[l1_prev_ref] if l1_prev_ref else ())
                    l1_attempts += 1
                except Exception as error:
                    failure = classify_failure(error)
                    return dict(task_id=task_id, route=ROUTE, status='FAILED',
                                stage='L1_REVISION',
                                reason='l1_contract_revision_failed',
                                failure_category=failure.get('category'),
                                error_type=type(error).__name__,
                                business_verified=False, first_pass_verified=False,
                                repaired=False, training_eligible=False)
                store.append('raw', 'lw-d-l1-contract-revision:' + digest(
                    [run_id, task_id, digest(l1_content), digest(revised['content'])]),
                    dict(kind='lw-d-l1-contract-revision', run_id=run_id,
                         task_id=task_id, reason=event.get('reason'),
                         original_ref=store.artifact(l1_content),
                         revised_ref=store.artifact(revised['content']),
                         training_eligible=False))
                l1_message = revised
                l1_content = revised.get('content') or {}
                l1_projection_current = revised_projection
                if ablation._l1_has_blocking_holes(l1_content):
                    probe = _classify_and_match(
                        l1_content, job, role='L1',
                        projection=l1_projection_current, task=task, runtime=None)
                    if (probe.get('source') is not None
                            or probe.get('category') == 'USER_BUSINESS_DECISION'):
                        gap_result = _handle_role_gap(
                            runtime, recorder, ledger, store, job=job, task=task,
                            role='L1', message=l1_message,
                            projection=l1_projection_current,
                            role_schema=revision_schema, role_prompt=l1_prompt,
                            run_id=run_id, request_ids=request_ids,
                            repair_adapter=repair_adapter,
                            repair_producer=repair_producer, budget=budget,
                            repair_limit=repair_limit)
                        classifications.append(gap_result.get('classification'))
                        terminal = _apply_l1_recovery(gap_result)
                        if terminal is not None:
                            return terminal
                    else:
                        resolution = runtime.resolve_l1(
                            l1_content,
                            gaps.l1_resolution_context(task, l1_projection_current))
                        event = resolution.get('event')
                else:
                    resolution = runtime.resolve_l1(
                        l1_content,
                        gaps.l1_resolution_context(task, l1_projection_current))
                    event = resolution.get('event')
    else:
        resolution = runtime.resolve_l1(
            l1_content, gaps.l1_resolution_context(task, l1_projection_current))
        event = resolution.get('event')
        if not _l1_accepted(resolution):
            if (event is not None and event.get('route') in {'FETCH', 'ASK'}
                    and event.get('blocked') is True):
                probe = _classify_and_match(
                    l1_content, job, role='L1',
                    projection=l1_projection_current, task=task, runtime=None)
                if (probe.get('source') is not None
                        or probe.get('category') == 'USER_BUSINESS_DECISION'):
                    any_gap_requested = True
                    gap_result = _handle_role_gap(
                        runtime, recorder, ledger, store, job=job, task=task,
                        role='L1', message=l1_message,
                        projection=l1_projection_current,
                        role_schema=l1_schema, role_prompt=l1_prompt,
                        run_id=run_id, request_ids=request_ids,
                        repair_adapter=repair_adapter,
                        repair_producer=repair_producer, budget=budget,
                        repair_limit=repair_limit)
                    classifications.append(gap_result.get('classification'))
                    terminal = _apply_l1_recovery(gap_result)
                    if terminal is not None:
                        return terminal

    if not _l1_accepted(resolution):
        reason = (event or {}).get('reason') or 'L1_UPWARD_GAP'
        stop = _safe_stop(store, runtime, task_id=task_id, role='L1',
                          request_id=request_ids[-1] if request_ids else None,
                          reason=str(reason), original=l1_message,
                          evidence_ref=evidence_ref)
        stop['leak_audit'] = _leak_audit(
            store, run_id, job, initial_projections=initial_projections,
            initial_call_keys=initial_call_keys,
            prompts=[l1_prompt, l2_prompt_base, l3_prompt],
            allowed_forbidden=allowed_forbidden)
        return stop if stop['leak_audit']['clean'] else _isolate_leak(
            store, runtime, job=job, phase='L1_UPWARD_LEAK',
            report=stop['leak_audit'])
    if any(term.casefold() in canonical(l1_content).casefold()
           for term in job.get('answer_leak_terms') or []):
        report = _hard_leak_gate(job, {'l1_output': canonical(l1_content)})
        return _isolate_leak(store, runtime, job=job, phase='L1_OUTPUT',
                             report=report)

    # ---- L2 ----
    retrieval_capture = {}
    l2_projection = ndt._build_frozen_l2_projection(
        task, l1_content=l1_content, retrieval_policy='core_v1',
        view=lw.LIGHTWEIGHT_VIEW, capture=retrieval_capture)
    full_l2_projection = retrieval_capture.get('full_projection')
    frozen_projection_ref = None
    primitive_projection_ref = None
    primitive_projection_record_ref = None
    if isinstance(full_l2_projection, dict):
        frozen_record = ndt._freeze_projection_record(
            task, full_l2_projection, l1_digest=digest(l1_content))
        frozen_projection_ref = store.artifact(frozen_record)
        primitive_projection_ref = store.artifact(
            full_l2_projection.get('primitive_projection') or {})
        pp = full_l2_projection.get('primitive_projection') or {}
        evidence = pp.get('evidence') if isinstance(pp.get('evidence'), dict) else {}
        retrieval_summary = dict(
            kind='lw-d-primitive-projection', version=ndt.VERSION,
            run_id=run_id, task_id=task_id,
            frozen_projection_ref=frozen_projection_ref,
            primitive_projection_ref=primitive_projection_ref,
            full_projection_ref=store.artifact(full_l2_projection),
            compact_projection_digest=(digest(retrieval_capture.get('compact_projection'))
                                       if isinstance(retrieval_capture.get('compact_projection'), dict)
                                       else None),
            projection_digest=frozen_record['projection_digest'],
            retrieval_policy=frozen_record['retrieval_policy'],
            retriever=frozen_record.get('retriever'),
            top_n=frozen_record.get('top_n'),
            max_chars=frozen_record.get('max_chars'),
            min_score=frozen_record.get('min_score'),
            catalog_digest=frozen_record['catalog_digest'],
            catalog_count=frozen_record.get('catalog_count'),
            provider_digest=frozen_record['provider_digest'],
            provider_count=frozen_record.get('provider_count'),
            executor_snapshot_digest=frozen_record.get('executor_snapshot_digest'),
            catalog_snapshot_version=frozen_record.get('catalog_snapshot_version'),
            query_digest=frozen_record['query_digest'],
            raw_count=frozen_record['raw_count'],
            ranked_ids=list(frozen_record.get('ranked_ids') or []),
            filtered=copy.deepcopy(frozen_record.get('filtered') or []),
            filtered_reasons=copy.deepcopy(frozen_record['filtered_reasons']),
            returned_count=frozen_record['returned_count'],
            abstained=frozen_record['abstained'],
            abstain_reason_code=frozen_record['abstain_reason_code'],
            formal_ids=list(frozen_record['formal_ids']),
            reference_ids=list(frozen_record['reference_ids']),
            injected_ids=list(frozen_record['injected_ids']),
            omitted_ids=list(frozen_record.get('omitted_ids') or []),
            omitted_count=frozen_record.get('omitted_count'),
            truncated=frozen_record.get('truncated'),
            truncation_reason=frozen_record.get('truncation_reason'),
            primitive_permissions=copy.deepcopy(frozen_record['primitive_permissions']),
            cache_identities=copy.deepcopy(frozen_record.get('cache_identities') or {}),
            binding_authorized=False, executable=False, training_eligible=False)
        public(retrieval_summary)
        primitive_projection_record_ref = 'lw-d-primitive-projection:' + digest(
            [run_id, task_id, frozen_record['projection_digest']])
        store.append('raw', primitive_projection_record_ref, retrieval_summary)
        frozen_sidecar_id = ndt.FROZEN_PROJECTION_KIND + ':' + digest(
            [run_id, task_id, frozen_record['projection_digest']])
        store.append('raw', frozen_sidecar_id, dict(
            version=ndt.VERSION, kind=ndt.FROZEN_PROJECTION_KIND,
            run_id=run_id, task_id=task_id,
            projection_ref=frozen_projection_ref,
            primitive_projection_ref=primitive_projection_ref,
            projection_digest=frozen_record['projection_digest'],
            l1_content_digest=frozen_record['l1_content_digest'],
            l1_completed=frozen_record['l1_completed'],
            retrieval_policy=frozen_record['retrieval_policy'],
            tokenization=copy.deepcopy(frozen_record['tokenization']),
            catalog_digest=frozen_record['catalog_digest'],
            provider_digest=frozen_record['provider_digest'],
            catalog_snapshot_version=frozen_record.get('catalog_snapshot_version'),
            executor_snapshot_digest=frozen_record.get('executor_snapshot_digest'),
            query_digest=frozen_record['query_digest'],
            query_core_terms_total=frozen_record['query_core_terms_total'],
            raw_count=frozen_record['raw_count'],
            ranked_ids=list(frozen_record.get('ranked_ids') or []),
            filtered=copy.deepcopy(frozen_record.get('filtered') or []),
            filtered_reasons=copy.deepcopy(frozen_record['filtered_reasons']),
            returned_count=frozen_record['returned_count'],
            abstained=frozen_record['abstained'],
            abstain_reason_code=frozen_record['abstain_reason_code'],
            formal_ids=list(frozen_record['formal_ids']),
            reference_ids=list(frozen_record['reference_ids']),
            reference_count=frozen_record['reference_count'],
            plan_ref_count=frozen_record['plan_ref_count'],
            injected_ids=list(frozen_record['injected_ids']),
            omitted_ids=list(frozen_record.get('omitted_ids') or []),
            omitted_count=frozen_record.get('omitted_count'),
            primitive_permissions=copy.deepcopy(frozen_record['primitive_permissions']),
            cache_identities=copy.deepcopy(frozen_record.get('cache_identities') or {}),
            binding_authorized=False, executable=False, training_eligible=False))
    if job.get('gap_stage') == 'L3':
        l2_projection.setdefault('feedback', []).append(dict(
            code='PLANNING_SCOPE',
            message=('L2 只规划校验、策略查找/映射、前缀选择与格式化行为；'
                     '具体实现常量由 L3 实现阶段确认，不在 L2 请求或阻塞。')))
    if job.get('stage_hint') and job.get('gap_stage') == 'L2':
        l2_projection.setdefault('feedback', []).append(dict(
            code='PLANNING_SCOPE', message=job['stage_hint']))
    l1_final_view = runtime.trajectory.find_view(
        l1_message.get('invocation_id')) if isinstance(l1_message, dict) else None
    l1_final_view_ref = (l1_final_view or {}).get('record_id')
    l2_projection, l1_l2_handoff_view = _record_handoff_view(
        runtime, l1_message, 'L2', l2_projection,
        trajectory_id='lw-d-original:' + task_id)
    layered.validate_role_projection('L2', l2_projection, view=lw.LIGHTWEIGHT_VIEW)
    l2_pre_recovery = not any_recovery
    if l2_pre_recovery:
        initial_projections.append(copy.deepcopy(l2_projection))
        initial_call_keys.add(digest([run_id, task_id, 'L2', 1, 'original']))
    l2_report = _hard_leak_gate(
        job, {'initial_L2_projection': canonical(l2_projection),
              'l2_prompt': l2_prompt_base},
        allow_forbidden=allowed_forbidden)
    if not l2_report['clean']:
        return _isolate_leak(store, runtime, job=job, phase='L2_PRECHECK',
                             report=l2_report)
    initial_l2_digest = digest(l2_projection)
    l2_schema = ndt._ndt_l2_schema(l2_projection, view=lw.LIGHTWEIGHT_VIEW)
    l2_validator = ndt._ndt_l2_validator(l2_projection, view=lw.LIGHTWEIGHT_VIEW)
    l2_parent_ref = l1_l2_handoff_view or l1_final_view_ref
    l2_parent_refs = [ref for ref in (l1_l2_handoff_view, l1_final_view_ref) if ref]
    try:
        l2_message = _invoke_traced(
            runtime, recorder, ledger, task_id=task_id, role='L2',
            projection=l2_projection, trajectory_id='lw-d-original:' + task_id,
            invocation_id='lw-d-original:%s:L2:a1' % task_id, attempt=1,
            call_kind='original', response_schema=l2_schema,
            validator=l2_validator, system_prompt=l2_prompt_base,
            parent=l2_parent_ref, parent_refs=l2_parent_refs)
    except Exception as error:
        failure = classify_failure(error)
        return dict(task_id=task_id, route=ROUTE, status='FAILED',
                    stage='L2', reason='l2_invocation_failed',
                    failure_category=failure.get('category'),
                    error_type=type(error).__name__,
                    ref_track=l1_ref_track,
                    business_verified=False, first_pass_verified=False,
                    repaired=False, training_eligible=False)
    l2_content = l2_message.get('content') or {}
    l2_projection_current = l2_projection
    resumed_l2_projection = None
    if layered.is_gap_output('L2', l2_content):
        any_gap_requested = True
        gap_result = _handle_role_gap(
            runtime, recorder, ledger, store, job=job, task=task, role='L2',
            message=l2_message, projection=l2_projection_current,
            role_schema=l2_schema, role_prompt=l2_prompt_base, run_id=run_id,
            request_ids=request_ids, l1_content=l1_content)
        classifications.append(gap_result.get('classification'))
        if gap_result['kind'] == 'RECOVERED':
            l2_message = gap_result['message']
            l2_content = l2_message.get('content') or {}
            l2_projection_current = gap_result['projection']
            resumed_l2_projection = l2_projection_current
            request_outcome = dict(status='RECOVERABLE')
            recovery_source = gap_result.get('recovery_source')
            evidence_ref = gap_result.get('evidence_ref')
            any_recovery = True
            allowed_forbidden.extend(_allowed_forbidden_terms(
                job, gap_result['evidence'], gap_result.get('source_meta')))
            _record_evidence_use(
                store, run_id=run_id, task_id=task_id,
                request_id=gap_result['request_id'], stage='L2',
                evidence_ref=evidence_ref,
                output_ref=store.artifact(l2_content),
                output_digest=digest(l2_content),
                term_ids=[(gap_result.get('source_meta') or {}).get('evidence_term')],
                matched_terms=[term for term in (gap_result.get('source_meta') or {}).get('anchors') or []
                               if term.casefold() in canonical(l2_content).casefold()])
        elif gap_result['kind'] == 'ISOLATED':
            return _isolate_leak(store, runtime, job=job,
                                 phase=gap_result.get('phase', 'L2_RESUME'),
                                 report=gap_result['report'])
        elif gap_result['kind'] == 'SAFE_STOP':
            stop = _safe_stop(store, runtime, task_id=task_id, role='L2',
                              request_id=gap_result.get('request_id'),
                              reason=gap_result['reason'], original=l2_message,
                              evidence_ref=gap_result.get('evidence_ref'))
            stop['leak_audit'] = _leak_audit(
                store, run_id, job, initial_projections=initial_projections,
                initial_call_keys=initial_call_keys,
                prompts=[l1_prompt, l2_prompt_base, l3_prompt],
                allowed_forbidden=allowed_forbidden)
            return stop if stop['leak_audit']['clean'] else _isolate_leak(
                store, runtime, job=job, phase='L2_SAFE_STOP_LEAK',
                report=stop['leak_audit'])
        else:
            return dict(task_id=task_id, route=ROUTE, status='FAILED',
                        stage=gap_result.get('stage', 'L2_RESUME'),
                        verification=gap_result.get('verification'),
                        request_id=gap_result.get('request_id'),
                        evidence_ref=gap_result.get('evidence_ref'),
                        ref_track=l1_ref_track,
                        business_verified=False, first_pass_verified=False,
                        repaired=False, training_eligible=False)
    else:
        # Explicit strict/diagnostic separation: diagnostic coverage is recorded
        # separately and can never rehabilitate a strict result.
        with lw.diagnostic_clause_coverage(False):
            try:
                lw.expand_plan(l2_content, l2_projection_current)
                strict_l2 = dict(passed=True, error_code=None)
            except Exception as error:
                strict_l2 = dict(passed=False,
                                 error_code=getattr(error, 'code', type(error).__name__))
        if strict_l2['passed']:
            coverage = lw.clause_coverage_diagnostics(
                l2_content, l2_projection_current.get('bcs'))
            record = dict(
                kind='lw-d-dual-track-diagnostic', run_id=run_id,
                task_id=task_id, stage='L2',
                strict_validation=strict_l2,
                diagnostic_coverage=coverage,
                diagnostic_only=True, strict_result_rehabilitated=False,
                training_eligible=False)
            public(record)
            store.append('raw', 'lw-d-dual-track:' + digest(
                [run_id, task_id, 'L2', digest(record)]), record)

    # ---- L3 ----
    handoff, l3_projection = ndt._ndt_l3_projection(
        task, 'D', l1_content, l2_content, l2_projection_current,
        view=lw.LIGHTWEIGHT_VIEW)
    initial_l3_projection = copy.deepcopy(l3_projection)
    if job.get('stage_hint') and job.get('gap_stage') == 'L3':
        feedback = list(l3_projection.get('feedback') or [])
        feedback.append(dict(code='PLANNING_SCOPE', message=job['stage_hint']))
        l3_projection['feedback'] = feedback[:layered.resolve_limits()['max_array_items']]
    l2_final_view = runtime.trajectory.find_view(
        l2_message.get('invocation_id')) if isinstance(l2_message, dict) else None
    l2_final_view_ref = (l2_final_view or {}).get('record_id')
    l3_projection, l2_l3_handoff_view = _record_handoff_view(
        runtime, l2_message, 'L3', l3_projection,
        trajectory_id='lw-d-original:' + task_id)
    layered.validate_role_projection('L3', l3_projection, view=lw.LIGHTWEIGHT_VIEW)
    l3_pre_recovery = not any_recovery
    if l3_pre_recovery:
        initial_projections.append(copy.deepcopy(l3_projection))
        initial_call_keys.add(digest([run_id, task_id, 'L3', 1, 'original']))
    l3_report = _hard_leak_gate(
        job, {'initial_L3_projection': canonical(l3_projection),
              'l3_prompt': l3_prompt},
        allow_forbidden=allowed_forbidden)
    if not l3_report['clean']:
        return _isolate_leak(store, runtime, job=job, phase='L3_PRECHECK',
                             report=l3_report)
    try:
        ndt._record_plan_handoff(store, trajectory_id='lw-d-original:' + task_id,
                                 handoff=handoff, l2_content=l2_content, group='D')
    except Exception:
        pass
    l3_schema = layered.role_output_schema(
        'L3', projection=l3_projection, view=lw.LIGHTWEIGHT_VIEW)
    l3_validator = lambda value: layered.validate_role_output(
        'L3', value, projection=l3_projection, limits=runtime.limits,
        view=lw.LIGHTWEIGHT_VIEW)
    l3_parent_ref = l2_l3_handoff_view or l2_final_view_ref
    l3_parent_refs = [ref for ref in (l2_l3_handoff_view, l2_final_view_ref) if ref]
    try:
        l3_message = _invoke_traced(
            runtime, recorder, ledger, task_id=task_id, role='L3',
            projection=l3_projection, trajectory_id='lw-d-original:%s:L3' % task_id,
            invocation_id='lw-d-original:%s:L3:a1' % task_id, attempt=1,
            call_kind='original', response_schema=l3_schema,
            validator=l3_validator, system_prompt=l3_prompt,
            parent=l3_parent_ref, parent_refs=l3_parent_refs)
    except Exception as error:
        failure = classify_failure(error)
        return dict(task_id=task_id, route=ROUTE, status='FAILED',
                    stage='L3', reason='l3_invocation_failed',
                    failure_category=failure.get('category'),
                    error_type=type(error).__name__,
                    ref_track=l1_ref_track,
                    business_verified=False, first_pass_verified=False,
                    repaired=False, training_eligible=False)
    l3_content = l3_message.get('content') or {}
    l3_projection_current = l3_projection
    l3_verification = None
    verification_view_refs = []
    if layered.is_gap_output('L3', l3_content):
        any_gap_requested = True
        gap_result = _handle_role_gap(
            runtime, recorder, ledger, store, job=job, task=task, role='L3',
            message=l3_message, projection=l3_projection_current,
            role_schema=l3_schema, role_prompt=l3_prompt, run_id=run_id,
            request_ids=request_ids, l1_content=l1_content)
        classifications.append(gap_result.get('classification'))
        if gap_result['kind'] == 'RECOVERED':
            l3_message = gap_result['message']
            l3_content = l3_message.get('content') or {}
            l3_projection_current = gap_result['projection']
            l3_verification = gap_result.get('verification')
            request_outcome = dict(status='RECOVERABLE')
            recovery_source = gap_result.get('recovery_source')
            evidence_ref = gap_result.get('evidence_ref')
            any_recovery = True
            allowed_forbidden.extend(_allowed_forbidden_terms(
                job, gap_result['evidence'], gap_result.get('source_meta')))
            _record_evidence_use(
                store, run_id=run_id, task_id=task_id,
                request_id=gap_result['request_id'], stage='L3',
                evidence_ref=evidence_ref,
                output_ref=store.artifact(l3_content),
                output_digest=digest(l3_content),
                term_ids=[(gap_result.get('source_meta') or {}).get('evidence_term')],
                matched_terms=[term for term in (gap_result.get('source_meta') or {}).get('anchors') or []
                               if term.casefold() in canonical(l3_content).casefold()])
        elif gap_result['kind'] == 'ISOLATED':
            return _isolate_leak(store, runtime, job=job,
                                 phase=gap_result.get('phase', 'L3_RESUME'),
                                 report=gap_result['report'])
        elif gap_result['kind'] == 'SAFE_STOP':
            stop = _safe_stop(store, runtime, task_id=task_id, role='L3',
                              request_id=gap_result.get('request_id'),
                              reason=gap_result['reason'], original=l3_message,
                              evidence_ref=gap_result.get('evidence_ref'))
            stop['leak_audit'] = _leak_audit(
                store, run_id, job, initial_projections=initial_projections,
                initial_call_keys=initial_call_keys,
                prompts=[l1_prompt, l2_prompt_base, l3_prompt],
                allowed_forbidden=allowed_forbidden)
            return stop if stop['leak_audit']['clean'] else _isolate_leak(
                store, runtime, job=job, phase='L3_SAFE_STOP_LEAK',
                report=stop['leak_audit'])
        else:
            return dict(task_id=task_id, route=ROUTE, status='FAILED',
                        stage=gap_result.get('stage', 'L3_RESUME'),
                        verification=gap_result.get('verification'),
                        request_id=gap_result.get('request_id'),
                        evidence_ref=gap_result.get('evidence_ref'),
                        ref_track=l1_ref_track,
                        business_verified=False, first_pass_verified=False,
                        repaired=False, training_eligible=False)
    else:
        l3_verification = ndt._verify_ndt_business(
            task, l3_content, l3_projection_current,
            trajectory_id='lw-d-original:%s:L3' % task_id,
            attempt_id='lw-d-original:%s:L3:verify' % task_id,
            limits=runtime.limits, view=lw.LIGHTWEIGHT_VIEW)
        _record_verification(
            store, run_id=run_id, task_id=task_id,
            request_id=request_ids[-1] if request_ids else None,
            stage='L3', status=l3_verification.get('status'),
            detail=dict(evidence_ref=evidence_ref),
            test_result=l3_verification.get('test_result'))
        l3_orig_view = runtime.trajectory.find_view(l3_message.get('invocation_id'))
        l3_orig_view_ref = (l3_orig_view or {}).get('record_id')
        verify_view_ref = _record_layered_verification(
            runtime, l3_verification, parent=l3_orig_view_ref,
            parent_refs=[ref for ref in (l3_orig_view_ref,) if ref])
        if verify_view_ref:
            verification_view_refs.append(verify_view_ref)
        if l3_verification.get('status') != 'PASS':
            repaired_content = _business_repair(
                runtime, store=store, job=task, adapter=repair_adapter,
                producer=producer, repair_producer=repair_producer, budget=budget,
                ledger=ledger, run_id=run_id, task_id=task_id,
                l3_projection=l3_projection_current, l3_schema=l3_schema,
                verification=l3_verification, bad_edit=l3_content,
                request_id=request_ids[-1] if request_ids else None)
            if repaired_content is None:
                return dict(task_id=task_id, route=ROUTE, status='FAILED',
                            business_verified=False, first_pass_verified=False,
                            repaired=False, stage='L3_VERIFY',
                            request_id=request_ids[-1] if request_ids else None,
                            evidence_ref=evidence_ref, verification='FAIL',
                            ref_track=l1_ref_track, training_eligible=False)
            repair_views = _record_repair_candidate_views(
                store, runtime=runtime, run_id=run_id, task_id=task_id,
                ledger=ledger)
            repair_parent_ref = repair_views[-1] if repair_views else l3_orig_view_ref
            l3_message = dict(
                version=layered.LAYERED_VERSION, kind='layered_role_message',
                role='L3', role_name=layered.role_definition('L3')['name'],
                layer_index=3, node_id=task_id,
                invocation_id='lw-d-original:%s:L3:repaired' % task_id,
                trajectory_id='lw-d-original:' + task_id,
                content=copy.deepcopy(repaired_content),
                adaptation={'applied': [], 'semantic_repairs': False},
                transport='repair', training_eligible=False)
            l3_verification = ndt._verify_ndt_business(
                task, repaired_content, l3_projection_current,
                trajectory_id='lw-d-original:%s:L3' % task_id,
                attempt_id='lw-d-original:%s:L3:repair-verify' % task_id,
                limits=runtime.limits, view=lw.LIGHTWEIGHT_VIEW)
            verify_view_ref = _record_layered_verification(
                runtime, l3_verification, parent=repair_parent_ref,
                parent_refs=[ref for ref in (repair_parent_ref,
                                             l3_orig_view_ref) if ref])
            if verify_view_ref:
                verification_view_refs.append(verify_view_ref)
            if l3_verification.get('status') != 'PASS':
                return dict(task_id=task_id, route=ROUTE, status='FAILED',
                            business_verified=False, first_pass_verified=False,
                            repaired=True, stage='L3_REPAIR',
                            request_id=request_ids[-1] if request_ids else None,
                            evidence_ref=evidence_ref, ref_track=l1_ref_track,
                            training_eligible=False)
    if l3_verification is None:
        l3_verification = ndt._verify_ndt_business(
            task, l3_message['content'], l3_projection_current,
            trajectory_id='lw-d-original:%s:L3' % task_id,
            attempt_id='lw-d-final:%s:L3:verify' % task_id,
            limits=runtime.limits, view=lw.LIGHTWEIGHT_VIEW)
        final_l3_view = runtime.trajectory.find_view(l3_message.get('invocation_id'))
        final_l3_ref = (final_l3_view or {}).get('record_id')
        verify_view_ref = _record_layered_verification(
            runtime, l3_verification, parent=final_l3_ref,
            parent_refs=[ref for ref in (final_l3_ref,) if ref])
        if verify_view_ref:
            verification_view_refs.append(verify_view_ref)
    if (resumed_l2_projection is not None and l3_verification is not None
            and l3_verification.get('status') == 'PASS'):
        _record_evidence_use(
            store, run_id=run_id, task_id=task_id,
            request_id=request_ids[-1] if request_ids else None,
            stage='L2->L3', evidence_ref=evidence_ref,
            output_ref=store.artifact(l3_message['content']),
            output_digest=digest(l3_message['content']),
            term_ids=[(job.get('recovery_sources') or [{}])[0].get('evidence_term')],
            matched_terms=[term for term in job.get('forbidden_initial') or []
                           if term.casefold() in canonical(l3_message['content']).casefold()])
    if job.get('requires_gap') and not any_gap_requested:
        return dict(task_id=task_id, route=ROUTE, status='FAILED',
                    business_verified=False, first_pass_verified=False,
                    repaired=False, reason='model_did_not_request_gap',
                    job_stage=expected_stage, training_eligible=False)
    if (job.get('requires_recovery') and not any_recovery
            and l3_verification.get('status') == 'PASS'):
        return dict(task_id=task_id, route=ROUTE, status='FAILED',
                    business_verified=False, first_pass_verified=False,
                    repaired=False, reason='expected_recovery_not_observed',
                    job_stage=expected_stage, training_eligible=False)

    repaired = bool(repair_adapter is not None
                    and getattr(repair_adapter, 'repair_attempts', 0) > 0)
    first_pass_verified = bool(not repaired and not contract_revision_used
                               and l3_verification
                               and l3_verification.get('status') == 'PASS' and
                               (request_outcome is None
                                or request_outcome.get('status') == 'RECOVERABLE'))
    final_content = l3_message['content']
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
    lineage = dict(complete=True, missing=[])
    if request_ids:
        lineage_complete = True
        lineage_missing = []
        for rid in dict.fromkeys(request_ids):
            try:
                record = runtime.record_information_delivery(
                    delivery, task_id=task_id, node_id=task_id, request_id=rid,
                    verify_delivery=lambda message: (
                        (message.get('content') or {}).get('status') == 'DELIVERED'
                        and final_digest in str((message.get('content') or {}).get('result') or '')))
                delivery_ref = record.get('delivery_ref') or delivery_ref
                result_lineage = runtime.inspect_information_lineage(
                    request_id=rid, task_id=task_id, node_id=task_id,
                    delivery_ref=delivery_ref)
                if not result_lineage.get('complete'):
                    lineage_complete = False
                    lineage_missing.extend(result_lineage.get('missing') or [])
            except Exception as error:
                return dict(task_id=task_id, route=ROUTE, status='FAILED',
                            business_verified=False, first_pass_verified=False,
                            repaired=repaired, stage='DELIVERY',
                            request_id=rid, evidence_ref=evidence_ref,
                            error_type=type(error).__name__,
                            training_eligible=False)
        lineage = dict(complete=lineage_complete, missing=sorted(set(lineage_missing)))
    else:
        delivery_ref = store.artifact(delivery)
    if resumed_l2_projection is not None and request_ids:
        _record_continuation(
            store, run_id=run_id, task_id=task_id, request_id=request_ids[-1],
            evidence_ref=evidence_ref,
            l2_resume_message_ref=runtime._artifact_ref(l2_message),
            l3_projection_digest=digest(l3_projection_current),
            l3_output_digest=final_digest,
            l3_verification_status=(l3_verification or {}).get('status'),
            delivery_ref=delivery_ref)
    leak = _leak_audit(
        store, run_id, job, initial_projections=initial_projections,
        initial_call_keys=initial_call_keys,
        prompts=[l1_prompt, l2_prompt_base, l3_prompt],
        allowed_forbidden=allowed_forbidden)
    if not leak['clean']:
        return _isolate_leak(store, runtime, job=job, phase='FINAL', report=leak)
    status = 'PASS' if (l3_verification and l3_verification.get('status') == 'PASS'
                        and (not request_ids or lineage.get('complete'))) else 'FAILED'
    recorder.record_ledger_calls(task_id=task_id, ledger=ledger, run_id=run_id)
    initial_l3_digest = digest(initial_l3_projection) if initial_l3_projection is not None else None
    return dict(
        task_id=task_id, route=ROUTE, status=status,
        business_verified=bool(status == 'PASS'),
        first_pass_verified=bool(first_pass_verified and status == 'PASS'),
        repaired=repaired,
        gap_stage=expected_stage,
        l1_source='live', l1_calls=l1_attempts,
        contract_revision_used=contract_revision_used,
        gap_requested=any_gap_requested,
        recovery_observed=any_recovery,
        request_id=request_ids[-1] if request_ids else None,
        request_ids=list(dict.fromkeys(request_ids)),
        recovery_status=('RECOVERABLE' if any_recovery else
                         (request_outcome or {}).get('status')),
        recovery_source=recovery_source,
        evidence_ref=evidence_ref,
        ref_track=l1_ref_track,
        ref_provenance_ref=l1_ref_provenance_ref,
        initial_projection_digest=initial_l2_digest,
        initial_l3_projection_digest=initial_l3_digest,
        resumed_projection_digest=(digest(l3_projection_current)
                                   if any_recovery else None),
        l3_projection_digest=digest(l3_projection_current),
        final_output_digest=final_digest,
        resume_message_ref=(runtime._artifact_ref(l3_message)
                            if l3_message is not None else None),
        delivery_ref=delivery_ref,
        lineage_complete=bool(lineage.get('complete')) if request_ids else True,
        lineage_missing=list(lineage.get('missing') or []),
        verification=(l3_verification or {}).get('status'),
        verification_cases=len(((l3_verification or {}).get('test_result') or {}).get('cases') or []),
        verification_view_refs=list(verification_view_refs),
        primitive_projection_ref=primitive_projection_ref,
        frozen_projection_ref=frozen_projection_ref,
        primitive_projection_record_ref=primitive_projection_record_ref,
        frozen_projection_record_ref=(
            ndt.FROZEN_PROJECTION_KIND + ':' + digest(
                [run_id, task_id, frozen_record['projection_digest']])
            if isinstance(full_l2_projection, dict) else None),
        catalog_digest=catalog_digest,
        provider_digest=provider_digest,
        executor_snapshot_digest=executor_snapshot_digest,
        catalog_snapshot_version=catalog_snapshot_version,
        l1_l2_handoff_view_ref=l1_l2_handoff_view,
        l2_l3_handoff_view_ref=l2_l3_handoff_view,
        leak_audit=leak,
        classifications=[item for item in classifications if item],
        diagnostic_track=dict(
            strict_only=True, diagnostic_counts_recorded=True,
            strict_result_rehabilitated=False, training_eligible=False),
        training_eligible=False,
    )


def run_job(store, job, *, run_id, producer, budget, ledger, recorder,
            repair_producer=None, repair_adapter=None, repair_limit=0,
            role_worker=None):
    """Run one job; production supplies a RoleQueue worker for every role."""
    try:
        result = _run_job_flow(
            store, job, run_id=run_id, producer=producer, budget=budget,
            ledger=ledger, recorder=recorder, repair_producer=repair_producer,
            repair_adapter=repair_adapter, repair_limit=repair_limit,
            role_worker=role_worker)
    except Exception:
        if role_worker is not None:
            role_worker.finish(dict(status='FAILED', training_eligible=False))
        raise
    if role_worker is not None:
        result = dict(result, role_queue=role_worker.finish(result))
    versions, _ = _current_view_versions()
    repair_views = _record_repair_candidate_views(
        store, runtime=None, run_id=run_id, task_id=job['id'], ledger=ledger,
        versions=versions)
    if repair_views:
        result = dict(result, repair_candidate_view_refs=list(repair_views))
    if role_worker is None:
        _record_missing_role_candidates(
            store, runtime=None, run_id=run_id, task_id=job['id'], ledger=ledger,
            versions=versions)
    candidate_view_refs = [
        row.get('record_id') for row in store.records('raw')
        if (isinstance(row, dict) and row.get('kind') == 'lw-view-record'
            and row.get('purpose') == 'candidate_training'
            and str(row.get('run')) == str(run_id)
            and (row.get('node') == job['id'] or row.get('task_id') == job['id']))]
    return dict(result, candidate_view_refs=candidate_view_refs,
                evaluation_stages=_evaluation_stages(result))


def _evaluation_stages(result):
    """Keep raw, assembly, recovery, repair and business outcomes distinct."""
    passed = result.get('status') == 'PASS' and result.get('business_verified') is True
    injected = bool(((result.get('ref_track') or {}).get('runtime_injected_refs') or []))
    recovered = bool(result.get('recovery_observed'))
    repaired = bool(result.get('repaired'))
    raw = bool(passed and not recovered and not repaired
               and not result.get('contract_revision_used') and not injected
               and not result.get('gap_requested'))
    return dict(raw_model_pass=raw,
                runtime_assembly_pass=bool(passed and injected),
                recovery_pass=bool(passed and recovered),
                repair_pass=bool(passed and repaired),
                business_pass=bool(passed),
                runtime_injected_ids_are_semantic_judgment=False,
                l0_deterministic_delivery_is_teacher_supervision=False,
                training_eligible=False)


def _failure_attribution(result):
    if result.get('status') == 'PASS':
        return None
    category = str(result.get('failure_category') or result.get('category') or '').upper()
    reason = str(result.get('reason') or result.get('recovery_status') or '').upper()
    verification = str(result.get('verification') or '').upper()
    if 'PERMISSION' in category or 'PERMISSION' in reason or 'DENIED' in reason:
        return 'PERMISSION_DENIED'
    if 'TOOL' in category or 'TOOL' in reason:
        return 'TOOL_FAILURE'
    if ('UNKNOWN' in category or 'INSUFFICIENT' in category
            or reason in {'USER_INPUT_REQUIRED', 'NO_TRUSTED_SOURCE'}
            or result.get('status') == 'SAFE_STOP'):
        return 'UNKNOWN_INSUFFICIENT_INFO'
    if 'SCHEMA' in category or 'FORMAT' in category:
        return 'FORMAT_ERROR'
    if (reason in {'MODEL_DID_NOT_REQUEST_GAP', 'EXPECTED_RECOVERY_NOT_OBSERVED'}
            or 'BUSINESS' in category or 'MODEL_ERROR' in category
            or verification in {'FAIL', 'FAILED'}):
        return 'REAL_FAILURE'
    return 'INFRASTRUCTURE'


def _evaluation_statistics(results):
    stages = ('raw_model_pass', 'runtime_assembly_pass', 'recovery_pass',
              'repair_pass', 'business_pass')
    rows = [_evaluation_stages(row) for row in results]
    attribution = {key: 0 for key in ('UNKNOWN_INSUFFICIENT_INFO',
                                      'REAL_FAILURE', 'FORMAT_ERROR',
                                      'TOOL_FAILURE', 'PERMISSION_DENIED',
                                      'INFRASTRUCTURE')}
    for row in results:
        key = _failure_attribution(row)
        if key is not None:
            attribution[key] += 1
    return dict(tasks=len(results),
                stage_counts={key: sum(bool(row[key]) for row in rows)
                              for key in stages},
                failure_attribution=attribution,
                stage_counts_overlap_by_design=True,
                training_eligible=False)


def run_batch_lane(store, vault, manifest, *, run_id, search, harness_limits,
                   transcripts=None, teacher=None, repair_teacher=None,
                   approved_manifests=(), allow_execution=False,
                   recovery_handler=None, fixture_transport=False):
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
    max_http = DEFAULT_TOTAL_HTTP_LIMIT if len(jobs) <= 2 else MAX_TOTAL_HTTP_LIMIT
    max_repair = DEFAULT_REPAIR_LIMIT if len(jobs) <= 2 else MAX_REPAIR_LIMIT
    total_http_limit = harness_limits.get('total_http_limit', max_http)
    repair_limit = harness_limits.get('repair_limit', max_repair)
    expected_model = harness_limits.get('expected_school_model', EXPECTED_MODEL)
    if type(total_http_limit) is not int or not 1 <= total_http_limit <= max_http:
        raise ValueError('lw-d total_http_limit must be an integer in 1..%d' % max_http)
    if type(repair_limit) is not int or not 0 <= repair_limit <= max_repair:
        raise ValueError('lw-d repair_limit must be an integer in 0..%d' % max_repair)
    live = teacher is not None
    decision_sampling = harness_limits.get('decision_sampling')
    if decision_sampling is not None:
        if not live or not isinstance(teacher, ndt.NDTRoleProducer):
            raise ValueError('decision sampling requires the live role producer')
        teacher.configure_decision_sampling(decision_sampling)
    provenance = 'offline-fixture'
    if live:
        mode = getattr(teacher, 'mode', None)
        if mode == 'real':
            provenance = 'school-live'
            if (type(teacher) is not ndt.NDTRoleProducer
                    or getattr(teacher, 'provider', None) != 'university'
                    or getattr(teacher, 'view', None) != lw.LIGHTWEIGHT_VIEW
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
        elif fixture_transport and mode == 'synthetic-fixture':
            provenance = 'offline-mocktransport'
            if (type(teacher) is not ndt.NDTRoleProducer
                    or getattr(teacher, 'provider', None) != 'university'
                    or getattr(teacher, 'view', None) != lw.LIGHTWEIGHT_VIEW
                    or getattr(teacher, 'configured', False) is not True
                    or getattr(teacher, 'model', None) != expected_model
                    or getattr(getattr(teacher, 'store', None), 'root', None) != store.root
                    or transcripts is not None
                    or digest(manifest) not in approved_manifests):
                raise ValueError('fixture-transport lw-d run requires an approved manifest and matching mock school client')
            if repair_teacher is not None:
                if (type(repair_teacher) is not ndt.NDTRoleProducer
                        or getattr(repair_teacher, 'provider', None) != 'deepseek'
                        or getattr(repair_teacher, 'view', None) != lw.LIGHTWEIGHT_VIEW
                        or getattr(repair_teacher, 'mode', None) != 'synthetic-fixture'
                        or getattr(getattr(repair_teacher, 'store', None), 'root', None) != store.root):
                    raise ValueError('fixture repair teacher must be a same-Store lw/0.1 mock DeepSeek client')
        else:
            raise ValueError('live lw-d run requires an approved manifest and matching real school client')
    elif not isinstance(transcripts, dict):
        raise ValueError('offline lw-d mode requires explicit fixture transcripts')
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
    reconciled_in_flight = []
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
        sampling_snapshot = _sampling_snapshot(
            teacher, repair_teacher, harness_limits, provenance=provenance)
        model_version, model_version_source = _model_version_snapshot(
            teacher, provenance=provenance)
        repo_commit = _repo_commit()
        tool_definitions = _tool_definitions_snapshot()
        visible_scope = _visible_scope_snapshot(jobs)
        tool_definitions_digest = digest(tool_definitions)
        visible_scope_digest = digest(visible_scope)
        config_snapshot = dict(
            route=ROUTE, manifest_version=MANIFEST_VERSION,
            provenance=provenance, expected_model=expected_model,
            teacher_model=(teacher.model if live else 'offline-fixture'),
            model_version=model_version,
            model_version_source=model_version_source,
            sampling=sampling_snapshot, harness_limits=harness_limits,
            tool_definitions_digest=tool_definitions_digest,
            visible_scope_digest=visible_scope_digest,
            training_eligible=False)
        store.append('raw', 'teacher-batch-input:' + batch_key,
                     dict(kind='teacher-batch-input', run_id=run_id,
                          signature=batch_signature, mode=provenance, route=ROUTE,
                          repo_commit=repo_commit,
                          model_version=model_version,
                          model_version_source=model_version_source,
                          sampling=copy.deepcopy(sampling_snapshot),
                          tool_definitions_digest=tool_definitions_digest,
                          visible_scope_digest=visible_scope_digest,
                          training_eligible=False))
        unknown_reasons = {}
        if repo_commit == 'UNKNOWN':
            unknown_reasons['repo_commit'] = 'git metadata unavailable'
        run_manifest = build_run_manifest(
            run_id=run_id, provenance=provenance,
            manifest_digest=digest(manifest), search=search,
            harness_limits=harness_limits, code_version=_lw_code_version(),
            provider_id='university' if live else 'offline-fixture',
            model_id=(teacher.model if live else 'offline-fixture'),
            config_digest=digest(config_snapshot),
            repo_commit=repo_commit,
            tool_definitions=tool_definitions,
            visible_scope=visible_scope,
            sampling=sampling_snapshot,
            model_version=model_version,
            model_version_source=model_version_source,
            budget_caps={'max_total_calls': total_http_limit,
                         'max_repair_calls': repair_limit},
            unknown_reasons=unknown_reasons,
        )
        record_run_manifest(store, run_manifest)
        recorder = LwTraceRecorder(store, run_id, mode=provenance,
                                   sampling=sampling_snapshot,
                                   model_version=model_version,
                                   manifest=run_manifest)
        # The batch lock is held here, so any remaining IN_FLIGHT claim for
        # this run is a stale startup interruption, never a live peer call.
        reconciled_in_flight = ledger.reconcile_in_flight(
            run_id, reason='startup reconciliation for interrupted IN_FLIGHT')
        reconciled_by_task = {}
        for item in reconciled_in_flight:
            reconciled_by_task.setdefault(str(item.get('task_id')), []).append(item)
        rows = []
        task_results = []
        for row in jobs:
            ref = 'teacher-batch-job:' + digest([batch_signature, batch_key, row['id']])
            previous = store.get('raw', ref)
            if previous:
                rows.append(previous)
                if previous.get('result_ref'):
                    try:
                        prior_result = store.read(previous['result_ref'])
                        if isinstance(prior_result, dict):
                            task_results.append(prior_result)
                    except Exception:
                        pass
                continue
            reconciled_for_task = reconciled_by_task.get(str(row['id']))
            if reconciled_for_task:
                summary = dict(
                    job=row['id'], route=ROUTE, mode=provenance,
                    status='ISOLATED', business_verified=False,
                    first_pass_verified=False, repaired=False,
                    gap_requested=False, recovery_observed=False,
                    contract_revision_used=False,
                    recovery_status='INFRASTRUCTURE_ISOLATED',
                    failure_category='ENVIRONMENT_INFRASTRUCTURE',
                    in_flight_isolated=True, model_trace_complete=False,
                    in_flight_reconciliation_refs=[
                        ledger.reconciliation_record_id(item['idempotency_key'])
                        for item in reconciled_for_task],
                    training_eligible=False)
                store.append('raw', ref, summary)
                rows.append(summary)
                task_results.append(summary)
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
                        allow_synthetic=(provenance == 'offline-mocktransport'),
                        ledger=ledger, repair_cap_per_arm=repair_limit)
                if live:
                    producer = teacher
                else:
                    producer = ScriptedLWProducer(transcripts[row['id']])
                role_worker = LwDRoleWorker(
                    store, run_id=run_id, job=job,
                    max_claims=total_http_limit)
                if role_worker.waits_for_feedback():
                    pending = dict(summary, status='WAITING_FEEDBACK',
                                   business_verified=False,
                                   first_pass_verified=False, repaired=False,
                                   failure_category='UNKNOWN_INSUFFICIENT_INFO',
                                   training_eligible=False)
                    rows.append(pending)
                    task_results.append(pending)
                    continue
                result = run_job(
                    store, job, run_id=run_id, producer=producer,
                    budget=budget, ledger=ledger, recorder=recorder,
                    repair_producer=repair_producer, repair_adapter=repair_adapter,
                    repair_limit=repair_limit, role_worker=role_worker)
                task_results.append(result)
                recorder.record_ledger_calls(task_id=row['id'], ledger=ledger,
                                              run_id=run_id)
                summary.update(status=result.get('status'),
                               business_verified=result.get('business_verified'),
                               first_pass_verified=result.get('first_pass_verified'),
                               repaired=result.get('repaired'),
                               gap_requested=result.get('gap_requested'),
                               recovery_observed=result.get('recovery_observed'),
                               contract_revision_used=result.get('contract_revision_used'),
                               request_id=result.get('request_id'),
                               recovery_status=result.get('recovery_status'),
                               ref_track=result.get('ref_track'),
                               lineage_complete=result.get('lineage_complete'),
                               leak_isolated=bool(result.get('leak_isolated')),
                               leak_clean=bool((result.get('leak_audit') or {}).get('clean'))
                               if result.get('leak_audit') else None,
                               result_ref=store.artifact(result))
            except (KeyError, ValueError, TypeError, OSError) as error:
                summary.update(status='BLOCKED', business_verified=False,
                               error_type=type(error).__name__,
                               category=('INFRASTRUCTURE_ERROR' if isinstance(error, OSError)
                                         else 'CONFIGURATION_BLOCKED'))
            store.append('raw', ref, summary)
            rows.append(summary)
        reconciliation_summary = dict(
            history_policy='append_only_no_rewrite',
            reconciled_in_flight=len(reconciled_in_flight),
            isolated_tasks=sorted({str(item.get('task_id'))
                                   for item in reconciled_in_flight}),
            records=[dict(
                task_id=item.get('task_id'), layer=item.get('layer'),
                attempt=item.get('attempt'), call_kind=item.get('call_kind'),
                terminal_status=item.get('terminal_status'),
                isolation=item.get('isolation'),
                record_ref=ledger.reconciliation_record_id(item['idempotency_key']),
                counts_as_model_trace=False, training_eligible=False)
                for item in reconciled_in_flight],
            counts_as_model_trace=False, training_eligible=False)
    mode_calls = {'single_candidate': dict(logical_calls=0, returned_candidates=0),
                  'best_of_n': dict(logical_calls=0, returned_candidates=0)}
    for call in ledger.completed_calls(run_id):
        requested = (call.get('sampling') or {}).get('candidate_count', 1)
        mode_key = 'best_of_n' if isinstance(requested, int) and requested > 1 else 'single_candidate'
        mode_calls[mode_key]['logical_calls'] += 1
        mode_calls[mode_key]['returned_candidates'] += int(
            call.get('candidate_count') or (1 if call.get('raw_ref') else 0))
    return dict(run_id=run_id, mode=provenance, route=ROUTE, jobs=rows,
                model_calls_by_sampling_mode=mode_calls,
                evaluation_statistics=_evaluation_statistics(task_results),
                ref_track=_summarize_ref_track(task_results),
                in_flight_reconciliation=reconciliation_summary,
                budget=budget.snapshot(),
                trace_completeness=recorder.summary(),
                training_eligible=False)


def preflight(*, environ=None, expected_school_model=EXPECTED_MODEL,
              config_path=None, suite='smoke', total_http_limit=None,
              repair_limit=None):
    """Read-only model guard and provider status; never prints secret values."""
    env = os.environ if environ is None else environ
    defaults = ndt.base.load_trace_defaults(config_path)
    school_model = ablation._public_model_name(env, 'school', defaults['demo_model'])
    status = ndt.base.provider_env_status(env, default_model=defaults['demo_model'])
    repair_status = status.get('repair') if isinstance(status.get('repair'), dict) else {}
    if suite not in SUITES:
        return dict(status='BLOCKED', reason='unknown suite', suite=suite,
                    training_eligible=False)
    suite_http = TRIAL10_TOTAL_HTTP_LIMIT if suite == 'trial10' else DEFAULT_TOTAL_HTTP_LIMIT
    suite_repair = TRIAL10_REPAIR_LIMIT if suite == 'trial10' else DEFAULT_REPAIR_LIMIT
    total_http_limit = suite_http if total_http_limit is None else total_http_limit
    repair_limit = suite_repair if repair_limit is None else repair_limit
    task_version = TRIAL10_TASK_VERSION if suite == 'trial10' else TASK_VERSION
    if expected_school_model and school_model != expected_school_model:
        return dict(status='BLOCKED', reason='school model mismatch',
                    school_model=school_model,
                    expected_school_model=expected_school_model,
                    suite=suite, task_version=task_version,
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
                suite=suite, task_version=task_version,
                env_status=dict(status=status.get('status'),
                                missing=list(status.get('missing') or []),
                                model_source=status.get('model_source')),
                repair_status=repair_safe,
                total_http_limit=total_http_limit,
                repair_limit=repair_limit,
                manifest_version=MANIFEST_VERSION, route=ROUTE,
                training_eligible=False)


def _make_live_producers(store, *, run_id, environ, total_http_limit,
                         repair_limit, timeout_seconds=360, max_output_tokens=8192,
                         min_interval_seconds=7.5, temperature=0, top_p=None,
                         seed=None, candidate_count=1):
    env = os.environ if environ is None else environ
    defaults = ndt.base.load_trace_defaults()
    limiter = ablation.RateLimiter(min_interval_seconds)
    sampling = dict(temperature=temperature, top_p=top_p, seed=seed,
                    candidate_count=candidate_count)
    school = ndt.NDTRoleProducer(
        environ=env, budget=None, provider_name='university', view=lw.LIGHTWEIGHT_VIEW,
        default_model=defaults['demo_model'], timeout_seconds=float(timeout_seconds),
        max_output_tokens=max_output_tokens, rate_limiter=limiter,
        max_transport_retries=2, store=store, run_id=run_id, arm=ARM,
        **sampling)
    repair = ndt.NDTRoleProducer(
        environ=env, budget=None, provider_name='deepseek', view=lw.LIGHTWEIGHT_VIEW,
        timeout_seconds=float(timeout_seconds), max_output_tokens=max_output_tokens,
        rate_limiter=None, max_transport_retries=2, store=store, run_id=run_id, arm=ARM,
        **sampling)
    return school, repair


def manifest_digest_for_suite(suite='smoke'):
    """Compute a deterministic public manifest digest without a live Store."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix='lw-d-digest-') as tmp:
        vault = Store(Path(tmp) / 'private')
        manifest = (build_trial10_manifest(vault) if suite == 'trial10'
                    else build_manifest(vault))
        return digest(manifest)


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("lw_d_batch", argv)
    parser = argparse.ArgumentParser(
        description='lw/0.1 D-route production lane via teacher_batch.run_batch')
    parser.add_argument('--run-id', default=None)
    parser.add_argument('--suite', choices=SUITES, default='smoke')
    parser.add_argument('--store-root', type=Path, default=None)
    parser.add_argument('--expected-school-model', default=EXPECTED_MODEL)
    parser.add_argument('--total-call-limit', type=int, default=None)
    parser.add_argument('--repair-limit', type=int, default=None)
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--print-manifest-digest', action='store_true')
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--approved-digest', action='append', default=[])
    parser.add_argument('--timeout-seconds', type=float, default=360)
    parser.add_argument('--max-output-tokens', type=int, default=8192)
    parser.add_argument('--min-interval-seconds', type=float, default=7.5)
    parser.add_argument('--temperature', type=float, default=0)
    parser.add_argument('--top-p', type=float, default=None)
    parser.add_argument('--seed', type=int, default=None)
    parser.add_argument('--candidate-count', type=int, default=1)
    args = parser.parse_args(argv)
    suite_http = TRIAL10_TOTAL_HTTP_LIMIT if args.suite == 'trial10' else DEFAULT_TOTAL_HTTP_LIMIT
    suite_repair = TRIAL10_REPAIR_LIMIT if args.suite == 'trial10' else DEFAULT_REPAIR_LIMIT
    total_http_limit = suite_http if args.total_call_limit is None else args.total_call_limit
    repair_limit = suite_repair if args.repair_limit is None else args.repair_limit
    if args.print_manifest_digest:
        # Deterministic public summary; no model call, no Store under reports/.
        with tempfile.TemporaryDirectory(prefix='lw-d-manifest-') as tmp:
            vault = Store(Path(tmp) / 'private')
            jobs = build_jobs(args.suite)
            manifest = build_manifest(
                vault, jobs=jobs,
                task_version=(TRIAL10_TASK_VERSION if args.suite == 'trial10'
                              else TASK_VERSION))
        print(canonical(dict(
            suite=args.suite,
            task_version=(TRIAL10_TASK_VERSION if args.suite == 'trial10'
                          else TASK_VERSION),
            task_count=len(manifest['jobs']),
            task_ids=[row['id'] for row in manifest['jobs']],
            manifest_version=MANIFEST_VERSION,
            manifest_digest=digest(manifest),
            budget=dict(total_http_limit=total_http_limit,
                        repair_limit=repair_limit,
                        baseline_qwen_calls=3 * len(manifest['jobs']),
                        expected_qwen_calls_with_recovery=4 * len(manifest['jobs'])),
            training_eligible=False)))
        return 0
    check = preflight(expected_school_model=args.expected_school_model,
                      suite=args.suite, total_http_limit=total_http_limit,
                      repair_limit=repair_limit)
    if args.preflight:
        print(canonical(check))
        return 0 if check['status'] == 'PREFLIGHT' else 1
    if check['status'] != 'PREFLIGHT':
        print(canonical(check))
        return 1
    if not args.live:
        parser.error('live runs require --live; offline fixture mode is exercised by tests')
    if not args.run_id:
        parser.error('--run-id is required for live runs')
    root = (Path(args.store_root) if args.store_root is not None else
            (DEFAULT_TRIAL10_STORE_ROOT if args.suite == 'trial10' else DEFAULT_STORE_ROOT))
    vault = Store(root / 'private')
    store = Store(root / 'store')
    if args.suite == 'trial10':
        manifest = build_trial10_manifest(vault)
    else:
        manifest = build_manifest(vault)
    digest_value = digest(manifest)
    approved = list(args.approved_digest)
    if digest_value not in approved:
        print(canonical(dict(status='BLOCKED', reason='manifest digest not approved',
                             manifest_digest=digest_value, suite=args.suite,
                             training_eligible=False)))
        return 1
    school, repair = _make_live_producers(
        store, run_id=args.run_id, environ=os.environ,
        total_http_limit=total_http_limit, repair_limit=repair_limit,
        timeout_seconds=args.timeout_seconds,
        max_output_tokens=args.max_output_tokens,
        min_interval_seconds=args.min_interval_seconds,
        temperature=args.temperature, top_p=args.top_p,
        seed=args.seed, candidate_count=args.candidate_count)
    from .teacher_batch import run_batch
    result = run_batch(
        store, vault, manifest, run_id=args.run_id,
        search={'max_money': 0},
        harness_limits={'total_http_limit': total_http_limit,
                        'repair_limit': repair_limit,
                        'expected_school_model': args.expected_school_model},
        teacher=school, repair_teacher=repair,
        approved_manifests=approved)
    root.mkdir(parents=True, exist_ok=True)
    (root / 'experiment_summary.json').write_text(canonical(result) + '\n', encoding='utf-8')
    print(canonical(result))
    return 0 if all(row.get('status') not in {'BLOCKED', 'ISOLATED'} for row in result['jobs']) else 1


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("lw_d_batch")
