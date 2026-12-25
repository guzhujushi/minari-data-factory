"""Ten-task manifest definitions for the lw/0.1 D-route isolated trial.

Every task is locally authored for this repository (no external source and no
third-party licence obligation), has a unique id/function/path, an independent
hidden-assertion verifier, and a repository contract that L0 may read back only
after an explicit role gap request.  These definitions are data-only: they do
not grant Primitive admission, installation, training eligibility or export.
"""
from __future__ import annotations

import copy

from . import l2_ablation as ablation
from .common.schema import digest

TASK_VERSION = 'lw-d-trial10-20261225-v1'
SOURCE_KIND = 'local_authored_trial10'
LICENSE = 'local_authored_internal'

# Private canaries stay in the private evaluator Store; a visible occurrence
# isolates the whole task.
CANARIES = {
    'lw-t10:status_rank-l1-gap': 'LW_T10_CANARY_STATUS_7a1f9c2e',
    'lw-t10:role_weight-l1-gap': 'LW_T10_CANARY_ROLE_4b8e6d31',
    'lw-t10:discount_bucket-l2-gap': 'LW_T10_CANARY_DISCOUNT_2c9a5f70',
    'lw-t10:bucket_for-l2-gap': 'LW_T10_CANARY_BUCKET_8e3b1d64',
    'lw-t10:shipping_zone-l2-gap': 'LW_T10_CANARY_SHIP_6f0c4a29',
    'lw-t10:currency_code-l3-gap': 'LW_T10_CANARY_CURRENCY_1d7e8b53',
    'lw-t10:priority_label-l3-gap': 'LW_T10_CANARY_LABEL_5a2f9c17',
    'lw-t10:retry_delay-l3-gap': 'LW_T10_CANARY_RETRY_9c4d2e81',
    'lw-t10:approval_mode-l1-gap': 'LW_T10_CANARY_APPROVAL_3e6a7f45',
    'lw-t10:rollout_channel-nonpreset': 'LW_T10_CANARY_ROLLOUT_0b5d8a72',
}


def _source(task_id, *, term, path, text, anchors, topic_groups, category,
            clause, missing, why, preset=True, aliases=()):
    return dict(
        id=task_id + '-policy',
        preset=bool(preset),
        path=path,
        start_line=1,
        end_line=len(text.splitlines()),
        revision=digest(text),
        text=text,
        anchors=list(anchors),
        topic_groups=[list(group) for group in topic_groups],
        aliases=list(aliases),
        recovery_category=category,
        evidence_term=term,
        evidence_clause=clause,
        missing=missing,
        why=why,
        expected_evidence='read-only repository policy contract',
        cache_key=task_id + ':policy',
    )


def _contract_summary(title, body):
    return title + ': ' + ' '.join(line.strip() for line in body.splitlines()[1:]).strip()


def _definition(task_id, *, function, path, signature, return_type, description,
                constraints, masked_source, full_source, hidden_cases,
                hidden_obligations, gap_stage, output_type, source, forbidden,
                answer_terms, aliases=(), missing_facts=(), stage_hint=None,
                allows_contract_revision=True):
    canary = CANARIES[task_id]
    masked_source = ('def %s(%s):\n    raise NotImplementedError(%r)\n'
                     % (function, signature, 'lw-t10 masked ' + function))
    return dict(
        id=task_id,
        function=function,
        path=path,
        signature=signature,
        return_type=return_type,
        description=description,
        constraints=list(constraints),
        source=masked_source,
        full_reference=full_source,
        symbols=['fn:%s/sym:%s' % (function, part.strip())
                 for part in signature.split(',') if part.strip()],
        gap_stage=gap_stage,
        requires_gap=True,
        requires_recovery=True,
        output_type=dict(output_type),
        hidden_cases=list(hidden_cases),
        hidden_obligations=list(hidden_obligations),
        expected_semantics=dict(pure=True, exception_terms=['valueerror', '异常'],
                                forbidden_claims=[]),
        recovery_sources=[source],
        forbidden_initial=list(forbidden),
        answer_leak_terms=[canary, digest(full_source)] + list(answer_terms),
        private_canary=canary,
        reference_digest=digest(full_source),
        source_kind=SOURCE_KIND,
        license=LICENSE,
        aliases=list(aliases),
        missing_facts=list(missing_facts),
        stage_hint=stage_hint,
        allows_contract_revision=bool(allows_contract_revision),
        training_eligible=False,
    )


def _masked(function, marker):
    return 'def %s:\n    raise NotImplementedError(%r)\n' % (function, marker)


def _obligation(identifier, statement, terms):
    return dict(id=identifier, statement=statement, match_terms=list(terms))


def _case(name, args, *, return_value=None, has_return=False, raises=None):
    return ablation._case(name, list(args), expected_return=return_value,
                          has_return=has_return, raises=raises)


def _status_rank():
    full = '''def status_rank(status):
    if type(status) is not str:
        raise ValueError('status must be a str')
    ranks = {'open': 1, 'pending': 2, 'closed': 3}
    return ranks.get(status, 9)
'''
    contract = '''# STATUS_RANK_POLICY_V1
status must be an exact str; otherwise raise ValueError.
Ranks: open -> 1, pending -> 2, closed -> 3.
Any other str is an unknown status and returns 9.
Return an exact int; do not mutate inputs.
'''
    source = _source(
        'lw-t10:status_rank-l1-gap', term='ev_status_rank_policy',
        path='lw_trial10/contracts/status_rank_policy.md', text=contract,
        anchors=['STATUS_RANK_POLICY_V1', 'open -> 1', 'pending -> 2',
                 'closed -> 3', 'returns 9'],
        topic_groups=[['status', '状态', 'rank', '排序', '名次'],
                      ['policy', '策略', 'contract', '契约', 'mapping', '映射', 'rule', '规则']],
        category='INTERFACE_CONTRACT',
        clause=_contract_summary('STATUS_RANK_POLICY_V1', contract),
        missing='repository status ranking policy contract',
        why='L1 needs the repository status ranking policy')
    return _definition(
        'lw-t10:status_rank-l1-gap', function='status_rank',
        path='lw_trial10/status_rank.py', signature='status', return_type='int',
        description=('补全 lw_trial10/status_rank.py 中的 status_rank(status) -> int：'
                     '校验 status 为精确字符串；依据仓库状态排序契约把已知状态映射到对应名次，'
                     '未知状态返回契约默认名次；非字符串输入抛出 ValueError。'
                     '状态名、名次与默认值均以仓库契约为准，不得猜测。'),
        constraints=['非字符串抛出 ValueError', '遵循仓库状态排序契约', '不得修改输入'],
        masked_source=_masked('status_rank', 'lw-t10 masked status_rank'),
        full_source=full,
        hidden_cases=[
            _case('open_status', ['open'], return_value=1, has_return=True),
            _case('pending_status', ['pending'], return_value=2, has_return=True),
            _case('closed_status', ['closed'], return_value=3, has_return=True),
            _case('unknown_status', ['other'], return_value=9, has_return=True),
            _case('empty_status', [''], return_value=9, has_return=True),
            _case('int_status', [1], raises='ValueError'),
            _case('none_status', [None], raises='ValueError'),
            _case('bool_status', [True], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'status must be an exact str', ['status', '字符串', 'str']),
            _obligation('O2', 'known statuses map to policy ranks', ['open', 'pending', 'closed', '名次']),
            _obligation('O3', 'unknown status returns the policy default', ['9', '默认', 'unknown']),
        ],
        gap_stage='L1', output_type={'builtin': 'int'}, source=source,
        forbidden=['STATUS_RANK_POLICY_V1', 'open -> 1', 'pending -> 2', 'closed -> 3',
                   'returns 9', "ranks = ", 'ranks.get'],
        answer_terms=["ranks = {'open': 1", 'ranks.get(status, 9)',
                      'open_status', 'pending_status', 'closed_status'],
        missing_facts=['repository status ranking policy contract'],
    )


def _role_weight():
    full = '''def role_weight(role):
    if type(role) is not str:
        raise ValueError('role must be a str')
    weights = {'admin': 3, 'editor': 2, 'viewer': 1}
    if role not in weights:
        raise ValueError('unknown role')
    return weights[role]
'''
    contract = '''# ROLE_WEIGHT_POLICY_V1
role must be an exact str; otherwise raise ValueError.
Known roles: admin -> 3, editor -> 2, viewer -> 1.
Any other role raises ValueError.
Return an exact int.
'''
    source = _source(
        'lw-t10:role_weight-l1-gap', term='ev_role_weight_policy',
        path='lw_trial10/contracts/role_weight_policy.md', text=contract,
        anchors=['ROLE_WEIGHT_POLICY_V1', 'admin -> 3', 'editor -> 2', 'viewer -> 1',
                 'Any other role raises ValueError'],
        topic_groups=[['role', '角色', 'weight', '权重', '权限'],
                      ['policy', '策略', 'contract', '契约', 'mapping', '映射', 'rule', '规则']],
        category='INTERFACE_CONTRACT',
        clause=_contract_summary('ROLE_WEIGHT_POLICY_V1', contract),
        missing='repository role weight policy contract',
        why='L1 needs the repository role weight policy')
    return _definition(
        'lw-t10:role_weight-l1-gap', function='role_weight',
        path='lw_trial10/role_weight.py', signature='role', return_type='int',
        description=('补全 lw_trial10/role_weight.py 中的 role_weight(role) -> int：'
                     '校验 role 为精确字符串；依据仓库角色权重契约把已知角色映射到对应权重，'
                     '未知角色抛出 ValueError。角色名与权重均以仓库契约为准，不得猜测。'),
        constraints=['非字符串抛出 ValueError', '未知角色抛出 ValueError', '遵循仓库角色权重契约'],
        masked_source=_masked('role_weight', 'lw-t10 masked role_weight'),
        full_source=full,
        hidden_cases=[
            _case('admin_role', ['admin'], return_value=3, has_return=True),
            _case('editor_role', ['editor'], return_value=2, has_return=True),
            _case('viewer_role', ['viewer'], return_value=1, has_return=True),
            _case('guest_role', ['guest'], raises='ValueError'),
            _case('empty_role', [''], raises='ValueError'),
            _case('int_role', [5], raises='ValueError'),
            _case('none_role', [None], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'role must be an exact str', ['role', '字符串', 'str']),
            _obligation('O2', 'known roles map to policy weights', ['admin', 'editor', 'viewer', '权重']),
            _obligation('O3', 'unknown roles raise ValueError', ['unknown', 'valueerror', '未知']),
        ],
        gap_stage='L1', output_type={'builtin': 'int'}, source=source,
        forbidden=['ROLE_WEIGHT_POLICY_V1', 'admin -> 3', 'editor -> 2', 'viewer -> 1',
                   'weights = ', 'weights[role]'],
        answer_terms=["weights = {'admin': 3", 'weights[role]', 'admin_role',
                      'editor_role', 'viewer_role'],
        missing_facts=['repository role weight policy contract'],
    )


def _discount_bucket():
    full = '''def discount_bucket(total):
    if type(total) is not int:
        raise ValueError('total must be exact int')
    if total < 0:
        raise ValueError('total must be nonnegative')
    if total >= 1000:
        return 20
    if total >= 500:
        return 10
    return 0
'''
    contract = '''# DISCOUNT_BUCKET_POLICY_V1
total must be exact non-bool int and >= 0; otherwise raise ValueError.
total >= 1000 -> 20
500 <= total < 1000 -> 10
0 <= total < 500 -> 0
Return an exact int.
'''
    source = _source(
        'lw-t10:discount_bucket-l2-gap', term='ev_discount_bucket_policy',
        path='lw_trial10/contracts/discount_bucket_policy.md', text=contract,
        anchors=['DISCOUNT_BUCKET_POLICY_V1', '1000 -> 20', '500 <= total < 1000 -> 10',
                 '0 <= total < 500 -> 0'],
        topic_groups=[['discount', '折扣', 'bucket', '分档', '档位', 'total'],
                      ['policy', '策略', 'contract', '契约', 'threshold', '阈值', 'rule', '规则']],
        category='INTERFACE_CONTRACT',
        clause=_contract_summary('DISCOUNT_BUCKET_POLICY_V1', contract),
        missing='repository discount bucket policy contract',
        why='L2 needs the repository discount thresholds')
    return _definition(
        'lw-t10:discount_bucket-l2-gap', function='discount_bucket',
        path='lw_trial10/discount_bucket.py', signature='total', return_type='int',
        description=('补全 lw_trial10/discount_bucket.py 中的 discount_bucket(total) -> int：'
                     '校验 total 为精确非负整数；依据仓库折扣分档契约返回对应折扣档位；'
                     '非法输入抛出 ValueError。具体阈值与档位以仓库契约为准，不得猜测。'),
        constraints=['非精确整数或负数抛出 ValueError', '遵循仓库折扣分档契约'],
        masked_source=_masked('discount_bucket', 'lw-t10 masked discount_bucket'),
        full_source=full,
        hidden_cases=[
            _case('at_1000', [1000], return_value=20, has_return=True),
            _case('below_1000', [999], return_value=10, has_return=True),
            _case('at_500', [500], return_value=10, has_return=True),
            _case('below_500', [499], return_value=0, has_return=True),
            _case('zero_total', [0], return_value=0, has_return=True),
            _case('negative_total', [-1], raises='ValueError'),
            _case('bool_total', [True], raises='ValueError'),
            _case('str_total', ['100'], raises='ValueError'),
            _case('float_total', [1.5], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'total must be a nonnegative exact int', ['total', '整数', 'int']),
            _obligation('O2', 'threshold boundaries follow the repository policy', ['1000', '500', '阈值']),
            _obligation('O3', 'return the exact policy bucket', ['20', '10', '0', '档位']),
        ],
        gap_stage='L2', output_type={'builtin': 'int'}, source=source,
        forbidden=['DISCOUNT_BUCKET_POLICY_V1', '1000 -> 20',
                   '500 <= total < 1000 -> 10', '0 <= total < 500 -> 0',
                   'return 20', 'return 10'],
        answer_terms=['return 20', 'return 10', 'at_1000', 'below_1000', 'at_500'],
        stage_hint=('L1 只表达目标与可观察契约，不写出具体阈值；'
                    '阈值由 L2 规划阶段按信息不足协议取回。'),
    )


def _token_bucket():
    full = '''def bucket_for(count):
    if type(count) is not int or count < 0:
        raise ValueError('count must be a nonnegative exact int')
    if count == 0:
        return 'empty'
    if count < 10:
        return 'small'
    if count < 100:
        return 'medium'
    return 'large'
'''
    contract = '''# TOKEN_BUCKET_POLICY_V1
count must be exact non-bool int and >= 0; otherwise raise ValueError.
0 -> empty
1..9 -> small
10..99 -> medium
100 or more -> large
Return an exact str.
'''
    source = _source(
        'lw-t10:bucket_for-l2-gap', term='ev_token_bucket_policy',
        path='lw_trial10/contracts/token_bucket_policy.md', text=contract,
        anchors=['TOKEN_BUCKET_POLICY_V1', '0 -> empty', '1..9 -> small',
                 '10..99 -> medium', '100 or more -> large'],
        topic_groups=[['bucket', '分档', 'count', '数量', '计数'],
                      ['policy', '策略', 'contract', '契约', 'threshold', '阈值', 'rule', '规则']],
        category='INTERFACE_CONTRACT',
        clause=_contract_summary('TOKEN_BUCKET_POLICY_V1', contract),
        missing='repository token bucket policy contract',
        why='L2 needs the repository bucket thresholds and labels')
    return _definition(
        'lw-t10:bucket_for-l2-gap', function='bucket_for',
        path='lw_trial10/token_bucket.py', signature='count', return_type='str',
        description=('补全 lw_trial10/token_bucket.py 中的 bucket_for(count) -> str：'
                     '校验 count 为精确非负整数；依据仓库计数分档契约返回对应档位名称；'
                     '非法输入抛出 ValueError。分档阈值与档位名称均以仓库契约为准，不得猜测。'),
        constraints=['非精确整数或负数抛出 ValueError', '遵循仓库计数分档契约'],
        masked_source=_masked('bucket_for', 'lw-t10 masked bucket_for'),
        full_source=full,
        hidden_cases=[
            _case('zero_count', [0], return_value='empty', has_return=True),
            _case('one_count', [1], return_value='small', has_return=True),
            _case('nine_count', [9], return_value='small', has_return=True),
            _case('ten_count', [10], return_value='medium', has_return=True),
            _case('ninety_nine', [99], return_value='medium', has_return=True),
            _case('hundred', [100], return_value='large', has_return=True),
            _case('thousand', [1000], return_value='large', has_return=True),
            _case('negative_count', [-1], raises='ValueError'),
            _case('bool_count', [True], raises='ValueError'),
            _case('str_count', ['5'], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'count must be a nonnegative exact int', ['count', '整数', 'int']),
            _obligation('O2', 'bucket thresholds follow the repository policy', ['10', '100', '阈值']),
            _obligation('O3', 'return the exact bucket label', ['empty', 'small', 'medium', 'large', '档位']),
        ],
        gap_stage='L2', output_type={'builtin': 'str'}, source=source,
        forbidden=['TOKEN_BUCKET_POLICY_V1', '0 -> empty', '1..9 -> small',
                   '10..99 -> medium', '100 or more -> large', "return 'empty'",
                   "return 'small'", "return 'medium'", "return 'large'"],
        answer_terms=["return 'empty'", "return 'small'", "return 'medium'",
                      'zero_count', 'ninety_nine', 'hundred'],
        stage_hint=('L1 只表达目标与可观察契约，不写出具体分档阈值；'
                    '阈值与标签由 L2 规划阶段按信息不足协议取回。'),
    )


def _shipping_zone():
    full = '''def shipping_zone(prefix):
    if type(prefix) is not str:
        raise ValueError('prefix must be a str')
    zones = {'N': 'north', 'S': 'south', 'E': 'east', 'W': 'west'}
    if prefix not in zones:
        raise ValueError('unknown zone prefix')
    return zones[prefix]
'''
    contract = '''# SHIPPING_ZONE_POLICY_V1
prefix must be an exact str; otherwise raise ValueError.
Mapping: N -> north, S -> south, E -> east, W -> west.
Any other prefix raises ValueError.
Return an exact str.
'''
    source = _source(
        'lw-t10:shipping_zone-l2-gap', term='ev_shipping_zone_policy',
        path='lw_trial10/contracts/shipping_zone_policy.md', text=contract,
        anchors=['SHIPPING_ZONE_POLICY_V1', 'N -> north', 'S -> south',
                 'E -> east', 'W -> west', 'Any other prefix raises ValueError'],
        topic_groups=[['shipping', '配送', 'zone', '区域', 'prefix', '前缀'],
                      ['policy', '策略', 'contract', '契约', 'mapping', '映射', 'rule', '规则']],
        category='INTERFACE_CONTRACT',
        clause=_contract_summary('SHIPPING_ZONE_POLICY_V1', contract),
        missing='repository shipping zone policy contract',
        why='L2 needs the repository shipping zone mapping')
    return _definition(
        'lw-t10:shipping_zone-l2-gap', function='shipping_zone',
        path='lw_trial10/shipping_zone.py', signature='prefix', return_type='str',
        description=('补全 lw_trial10/shipping_zone.py 中的 shipping_zone(prefix) -> str：'
                     '校验 prefix 为精确字符串；依据仓库配送区域契约把已知区域前缀映射到方向名称，'
                     '未知前缀抛出 ValueError。具体映射以仓库契约为准，不得猜测。'),
        constraints=['非字符串抛出 ValueError', '未知前缀抛出 ValueError', '遵循仓库配送区域契约'],
        masked_source=_masked('shipping_zone', 'lw-t10 masked shipping_zone'),
        full_source=full,
        hidden_cases=[
            _case('north', ['N'], return_value='north', has_return=True),
            _case('south', ['S'], return_value='south', has_return=True),
            _case('east', ['E'], return_value='east', has_return=True),
            _case('west', ['W'], return_value='west', has_return=True),
            _case('unknown_prefix', ['X'], raises='ValueError'),
            _case('empty_prefix', [''], raises='ValueError'),
            _case('int_prefix', [1], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'prefix must be an exact str', ['prefix', '字符串', 'str']),
            _obligation('O2', 'known prefixes map to policy directions', ['N', 'S', 'E', 'W', '方向']),
            _obligation('O3', 'unknown prefixes raise ValueError', ['unknown', 'valueerror', '未知']),
        ],
        gap_stage='L2', output_type={'builtin': 'str'}, source=source,
        forbidden=['SHIPPING_ZONE_POLICY_V1', 'N -> north', 'S -> south',
                   'E -> east', 'W -> west', "zones = ", 'zones[prefix]'],
        answer_terms=["zones = {'N': 'north'", 'zones[prefix]', 'unknown_prefix',
                      'empty_prefix'],
        stage_hint=('L1 只表达目标与可观察契约，不写出区域映射表；'
                    '映射由 L2 规划阶段按信息不足协议取回。'),
    )


def _currency_code():
    full = '''def currency_code(amount, currency):
    if type(amount) is not int or type(amount) is bool or amount < 0:
        raise ValueError('amount must be a nonnegative exact int')
    if type(currency) is not str:
        raise ValueError('currency must be a str')
    codes = {'USD': 'U', 'EUR': 'E', 'JPY': 'J'}
    if currency not in codes:
        raise ValueError('unknown currency')
    return codes[currency] + str(amount)
'''
    contract = '''# CURRENCY_CODE_POLICY_V1
amount must be exact non-bool int and >= 0; otherwise raise ValueError.
currency must be an exact str; otherwise raise ValueError.
Currency codes: USD -> U, EUR -> E, JPY -> J. Any other currency raises ValueError.
Return code + str(amount).
'''
    source = _source(
        'lw-t10:currency_code-l3-gap', term='ev_currency_code_policy',
        path='lw_trial10/contracts/currency_code_policy.md', text=contract,
        anchors=['CURRENCY_CODE_POLICY_V1', 'USD -> U', 'EUR -> E', 'JPY -> J',
                 'Return code + str(amount)'],
        topic_groups=[['currency', '货币', 'code', '编码', 'amount', '金额'],
                      ['policy', '策略', 'contract', '契约', 'mapping', '映射', 'rule', '规则']],
        category='INTERFACE_CONTRACT',
        clause=_contract_summary('CURRENCY_CODE_POLICY_V1', contract),
        missing='repository currency code policy contract',
        why='L3 needs the repository currency code table')
    return _definition(
        'lw-t10:currency_code-l3-gap', function='currency_code',
        path='lw_trial10/currency_code.py', signature='amount, currency',
        return_type='str',
        description=('补全 lw_trial10/currency_code.py 中的 currency_code(amount, currency) -> str：'
                     '校验 amount 为非负精确整数、currency 为精确字符串；依据仓库货币编码契约把货币映射为'
                     '编码并与金额文本拼接返回；非法输入抛出 ValueError。编码表以仓库契约为准，不得猜测。'),
        constraints=['金额非负精确整数且非 bool', 'currency 为精确字符串', '遵循仓库货币编码契约'],
        masked_source=_masked('currency_code', 'lw-t10 masked currency_code'),
        full_source=full,
        hidden_cases=[
            _case('usd_zero', [0, 'USD'], return_value='U0', has_return=True),
            _case('eur_twelve', [12, 'EUR'], return_value='E12', has_return=True),
            _case('jpy_999', [999, 'JPY'], return_value='J999', has_return=True),
            _case('negative_amount', [-1, 'USD'], raises='ValueError'),
            _case('bool_amount', [True, 'USD'], raises='ValueError'),
            _case('unknown_currency', [5, 'GBP'], raises='ValueError'),
            _case('int_currency', [5, 1], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'amount and currency are validated exactly', ['amount', 'currency', '校验']),
            _obligation('O2', 'currency codes follow the repository policy', ['USD', 'EUR', 'JPY', '编码']),
            _obligation('O3', 'return code plus amount text', ['str(amount)', '拼接', '返回']),
        ],
        gap_stage='L3', output_type={'builtin': 'str'}, source=source,
        forbidden=['CURRENCY_CODE_POLICY_V1', 'USD -> U', 'EUR -> E', 'JPY -> J',
                   'Return code + str(amount)', 'codes = ', 'codes[currency]'],
        answer_terms=["codes = {'USD': 'U'", 'codes[currency]', 'usd_zero',
                      'eur_twelve', 'jpy_999'],
        stage_hint=('L1/L2 只表达校验、映射与格式化步骤；具体编码表由 L3 实现阶段按信息不足协议取回。'),
    )


def _priority_label():
    full = '''def priority_label(code, level):
    if type(code) is not str or not code:
        raise ValueError('code must be a nonempty str')
    if type(level) is not int or type(level) is bool:
        raise ValueError('level must be exact int')
    labels = {1: 'P0', 2: 'P1', 3: 'P2', 4: 'P3'}
    if level not in labels:
        raise ValueError('unknown level')
    return labels[level] + ':' + code
'''
    contract = '''# PRIORITY_LABEL_POLICY_V1
code must be a nonempty exact str; otherwise raise ValueError.
level must be exact non-bool int in 1..4; otherwise raise ValueError.
Labels: 1 -> P0, 2 -> P1, 3 -> P2, 4 -> P3.
Return label + ":" + code.
'''
    source = _source(
        'lw-t10:priority_label-l3-gap', term='ev_priority_label_policy',
        path='lw_trial10/contracts/priority_label_policy.md', text=contract,
        anchors=['PRIORITY_LABEL_POLICY_V1', '1 -> P0', '2 -> P1', '3 -> P2',
                 '4 -> P3', 'label + ":" + code'],
        topic_groups=[['priority', '优先级', 'label', '标签', 'level', '等级'],
                      ['policy', '策略', 'contract', '契约', 'mapping', '映射', 'rule', '规则']],
        category='INTERFACE_CONTRACT',
        clause=_contract_summary('PRIORITY_LABEL_POLICY_V1', contract),
        missing='repository priority label policy contract',
        why='L3 needs the repository priority label mapping')
    return _definition(
        'lw-t10:priority_label-l3-gap', function='priority_label',
        path='lw_trial10/priority_label.py', signature='code, level',
        return_type='str',
        description=('补全 lw_trial10/priority_label.py 中的 priority_label(code, level) -> str：'
                     '校验 code 为非空精确字符串、level 为精确非 bool 整数；依据仓库优先级标签契约把等级'
                     '映射为标签并与 code 用冒号拼接返回；非法输入抛出 ValueError。标签表以仓库契约为准。'),
        constraints=['code 为非空精确字符串', 'level 为精确非 bool 整数', '遵循仓库优先级标签契约'],
        masked_source=_masked('priority_label', 'lw-t10 masked priority_label'),
        full_source=full,
        hidden_cases=[
            _case('level_one', ['abc', 1], return_value='P0:abc', has_return=True),
            _case('level_four', ['x', 4], return_value='P3:x', has_return=True),
            _case('empty_code', ['', 1], raises='ValueError'),
            _case('level_zero', ['a', 0], raises='ValueError'),
            _case('level_five', ['a', 5], raises='ValueError'),
            _case('bool_level', ['a', True], raises='ValueError'),
            _case('int_code', [1, 1], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'code and level are validated exactly', ['code', 'level', '校验']),
            _obligation('O2', 'labels follow the repository policy', ['P0', 'P1', 'P2', 'P3', '标签']),
            _obligation('O3', 'return label plus colon plus code', ['":"', '拼接', '返回']),
        ],
        gap_stage='L3', output_type={'builtin': 'str'}, source=source,
        forbidden=['PRIORITY_LABEL_POLICY_V1', '1 -> P0', '2 -> P1', '3 -> P2',
                   '4 -> P3', 'labels = ', 'labels[level]'],
        answer_terms=["labels = {1: 'P0'", 'labels[level]', 'P0:abc', 'P3:x',
                      'level_one', 'level_four'],
        stage_hint=('L1/L2 只表达校验、映射与拼接步骤；具体标签表由 L3 实现阶段按信息不足协议取回。'),
    )


def _retry_delay():
    full = '''def retry_delay(attempt):
    if type(attempt) is not int or type(attempt) is bool:
        raise ValueError('attempt must be exact int')
    delays = {1: 1, 2: 2, 3: 4, 4: 8, 5: 16}
    if attempt not in delays:
        raise ValueError('attempt out of range')
    return delays[attempt]
'''
    contract = '''# RETRY_DELAY_POLICY_V1
attempt must be exact non-bool int in 1..5; otherwise raise ValueError.
Delays: 1 -> 1, 2 -> 2, 3 -> 4, 4 -> 8, 5 -> 16.
Return an exact int.
'''
    source = _source(
        'lw-t10:retry_delay-l3-gap', term='ev_retry_delay_policy',
        path='lw_trial10/contracts/retry_delay_policy.md', text=contract,
        anchors=['RETRY_DELAY_POLICY_V1', '1 -> 1', '2 -> 2', '3 -> 4',
                 '4 -> 8', '5 -> 16'],
        topic_groups=[['retry', '重试', 'delay', '延迟', 'attempt', '尝试'],
                      ['policy', '策略', 'contract', '契约', 'mapping', '映射', 'rule', '规则']],
        category='INTERFACE_CONTRACT',
        clause=_contract_summary('RETRY_DELAY_POLICY_V1', contract),
        missing='repository retry delay policy contract',
        why='L3 needs the repository retry delay table')
    return _definition(
        'lw-t10:retry_delay-l3-gap', function='retry_delay',
        path='lw_trial10/retry_delay.py', signature='attempt', return_type='int',
        description=('补全 lw_trial10/retry_delay.py 中的 retry_delay(attempt) -> int：'
                     '校验 attempt 为精确非 bool 整数；依据仓库重试延迟契约，把合法尝试序号映射为对应延迟值；'
                     '超出范围或非法输入抛出 ValueError。合法范围与延迟表以仓库契约为准，不得猜测。'),
        constraints=['attempt 为精确非 bool 整数', '超出范围抛出 ValueError', '遵循仓库重试延迟契约'],
        masked_source=_masked('retry_delay', 'lw-t10 masked retry_delay'),
        full_source=full,
        hidden_cases=[
            _case('attempt_one', [1], return_value=1, has_return=True),
            _case('attempt_two', [2], return_value=2, has_return=True),
            _case('attempt_three', [3], return_value=4, has_return=True),
            _case('attempt_four', [4], return_value=8, has_return=True),
            _case('attempt_five', [5], return_value=16, has_return=True),
            _case('attempt_zero', [0], raises='ValueError'),
            _case('attempt_six', [6], raises='ValueError'),
            _case('bool_attempt', [True], raises='ValueError'),
            _case('str_attempt', ['2'], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'attempt must be an exact non-bool int', ['attempt', '整数', 'int']),
            _obligation('O2', 'delay values follow the repository policy', ['延迟', '策略', '16']),
            _obligation('O3', 'out of range attempts raise ValueError', ['valueerror', '范围']),
        ],
        gap_stage='L3', output_type={'builtin': 'int'}, source=source,
        forbidden=['RETRY_DELAY_POLICY_V1', '1 -> 1', '2 -> 2', '3 -> 4',
                   '4 -> 8', '5 -> 16', 'delays = ', 'delays[attempt]'],
        answer_terms=['delays = {1: 1', 'delays[attempt]', 'attempt_one',
                      'attempt_three', 'attempt_five'],
        stage_hint=('L1/L2 只表达校验、查表与返回步骤；具体延迟表由 L3 实现阶段按信息不足协议取回。'),
    )


def _approval_mode():
    full = '''def approval_mode(amount):
    if type(amount) is not int or type(amount) is bool or amount < 0:
        raise ValueError('amount must be a nonnegative exact int')
    if amount >= 1000:
        return 'dual'
    if amount >= 100:
        return 'single'
    return 'auto'
'''
    contract = '''# APPROVAL_MODE_POLICY_V1
amount must be exact non-bool int and >= 0; otherwise raise ValueError.
0 <= amount < 100 -> auto
100 <= amount < 1000 -> single
amount >= 1000 -> dual
Return an exact str.
'''
    source = _source(
        'lw-t10:approval_mode-l1-gap', term='ev_approval_mode_policy',
        path='lw_trial10/contracts/approval_mode_policy.md', text=contract,
        anchors=['APPROVAL_MODE_POLICY_V1', '0 <= amount < 100 -> auto',
                 '100 <= amount < 1000 -> single', 'amount >= 1000 -> dual'],
        topic_groups=[['approval', '审批', 'mode', '模式', 'amount', '金额'],
                      ['policy', '策略', 'contract', '契约', 'threshold', '阈值', 'rule', '规则']],
        category='INTERFACE_CONTRACT',
        clause=_contract_summary('APPROVAL_MODE_POLICY_V1', contract),
        missing='repository approval mode policy contract',
        why='L1 needs the repository approval thresholds')
    return _definition(
        'lw-t10:approval_mode-l1-gap', function='approval_mode',
        path='lw_trial10/approval_mode.py', signature='amount', return_type='str',
        description=('补全 lw_trial10/approval_mode.py 中的 approval_mode(amount) -> str：'
                     '校验 amount 为非负精确非 bool 整数；依据仓库审批档位契约返回对应审批模式；'
                     '非法输入抛出 ValueError。阈值与模式名以仓库契约为准，不得猜测。'),
        constraints=['amount 为非负精确非 bool 整数', '非法输入抛出 ValueError', '遵循仓库审批档位契约'],
        masked_source=_masked('approval_mode', 'lw-t10 masked approval_mode'),
        full_source=full,
        hidden_cases=[
            _case('zero_amount', [0], return_value='auto', has_return=True),
            _case('ninety_nine', [99], return_value='auto', has_return=True),
            _case('hundred', [100], return_value='single', has_return=True),
            _case('nine_ninety_nine', [999], return_value='single', has_return=True),
            _case('thousand', [1000], return_value='dual', has_return=True),
            _case('five_thousand', [5000], return_value='dual', has_return=True),
            _case('negative_amount', [-1], raises='ValueError'),
            _case('bool_amount', [True], raises='ValueError'),
            _case('str_amount', ['100'], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'amount must be a nonnegative exact int', ['amount', '整数', 'int']),
            _obligation('O2', 'approval thresholds follow the repository policy', ['100', '1000', '阈值']),
            _obligation('O3', 'return the exact approval mode', ['auto', 'single', 'dual', '模式']),
        ],
        gap_stage='L1', output_type={'builtin': 'str'}, source=source,
        forbidden=['APPROVAL_MODE_POLICY_V1', '0 <= amount < 100 -> auto',
                   '100 <= amount < 1000 -> single', 'amount >= 1000 -> dual',
                   "return 'auto'", "return 'single'", "return 'dual'"],
        answer_terms=["return 'dual'", "return 'single'", "return 'auto'",
                      'zero_amount', 'nine_ninety_nine', 'five_thousand'],
        missing_facts=['repository approval mode policy contract'],
        allows_contract_revision=True,
    )


def _rollout_channel():
    full = '''def rollout_channel(region):
    if type(region) is not str:
        raise ValueError('region must be a str')
    channels = {'cn': 'canary', 'us': 'stable', 'eu': 'beta'}
    if region not in channels:
        raise ValueError('unknown region')
    return channels[region]
'''
    contract = '''# ROLLOUT_CHANNEL_POLICY_V1
region must be an exact str; otherwise raise ValueError.
Rollout channels: cn -> canary, us -> stable, eu -> beta.
Any other region raises ValueError.
Return an exact str.
'''
    source = _source(
        'lw-t10:rollout_channel-nonpreset', term='ev_rollout_channel_policy',
        path='lw_trial10/contracts/rollout_channel_policy.md', text=contract,
        anchors=['ROLLOUT_CHANNEL_POLICY_V1', 'cn -> canary', 'us -> stable',
                 'eu -> beta'],
        topic_groups=[['region', '区域', 'lookup', '查表'],
                      ['policy', '策略', 'contract', '契约', 'table', '表']],
        category='INTERFACE_CONTRACT',
        clause=_contract_summary('ROLLOUT_CHANNEL_POLICY_V1', contract),
        missing='repository rollout channel policy contract',
        why='L2 needs the repository rollout region channel table',
        preset=False,
        aliases=['rollout', 'channel', '发布', '渠道', 'canary', 'stable', 'beta',
                 'region', '区域'])
    return _definition(
        'lw-t10:rollout_channel-nonpreset', function='rollout_channel',
        path='lw_trial10/rollout_channel.py', signature='region', return_type='str',
        description=('补全 lw_trial10/rollout_channel.py 中的 rollout_channel(region) -> str：'
                     '校验 region 为精确字符串；依据仓库发布渠道契约把已知区域映射到发布渠道名，'
                     '未知区域抛出 ValueError。具体映射以仓库契约为准，不得猜测。'),
        constraints=['非字符串抛出 ValueError', '未知区域抛出 ValueError', '遵循仓库发布渠道契约'],
        masked_source=_masked('rollout_channel', 'lw-t10 masked rollout_channel'),
        full_source=full,
        hidden_cases=[
            _case('cn_region', ['cn'], return_value='canary', has_return=True),
            _case('us_region', ['us'], return_value='stable', has_return=True),
            _case('eu_region', ['eu'], return_value='beta', has_return=True),
            _case('unknown_region', ['ap'], raises='ValueError'),
            _case('empty_region', [''], raises='ValueError'),
            _case('int_region', [1], raises='ValueError'),
        ],
        hidden_obligations=[
            _obligation('O1', 'region must be an exact str', ['region', '字符串', 'str']),
            _obligation('O2', 'regions map to policy channels', ['cn', 'us', 'eu', '渠道']),
            _obligation('O3', 'unknown regions raise ValueError', ['unknown', 'valueerror', '未知']),
        ],
        gap_stage='L2', output_type={'builtin': 'str'}, source=source,
        forbidden=['ROLLOUT_CHANNEL_POLICY_V1', 'cn -> canary', 'us -> stable',
                   'eu -> beta', "channels = ", 'channels[region]'],
        answer_terms=["channels = {'cn': 'canary'", 'channels[region]',
                      'cn_region', 'eu_region', 'unknown_region'],
        stage_hint=('L1 只表达目标与可观察契约，不写出区域渠道映射；'
                    '映射由 L2 规划阶段按信息不足协议取回。'),
    )


def trial10_task_definitions():
    """Return a fresh copy of the ten locally authored trial tasks."""
    return copy.deepcopy([
        _status_rank(),
        _role_weight(),
        _discount_bucket(),
        _token_bucket(),
        _shipping_zone(),
        _currency_code(),
        _priority_label(),
        _retry_delay(),
        _approval_mode(),
        _rollout_channel(),
    ])


def trial10_expected_distribution():
    return dict(
        total=10,
        by_stage={'L1': 3, 'L2': 4, 'L3': 3},
        by_gap_type={
            'contract_policy_l1': 3,
            'policy_threshold_or_mapping_l2': 4,
            'implementation_constants_l3': 3,
            'nonpreset_classification': 1,
            'contract_revision_supported': 1,
        },
        expected_recovery_requests=10,
        expected_qwen_calls_baseline=30,
        expected_qwen_calls_with_recovery=40,
        training_eligible=False,
    )
