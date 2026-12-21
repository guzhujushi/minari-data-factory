"""Layered-harness contrast on five fresh backend micro-tasks.

Each task uses independent, stateless L1 -> L2 -> L3 calls.  The demonstration
model is DeepSeek; provider settings are read only from ``DEEPSEEK_API_KEY``,
``DEEPSEEK_BASE_URL`` and ``DEEPSEEK_MODEL``.  Missing configuration is an
explicit BLOCKED result, never guessed.  Values are never written to the report
or emitted in summaries.

The contrast reports three measurements only:
  * first-pass role-output SchemaError rate, overall and by layer;
  * valid UNKNOWN/gap upward triggers;
  * repair-wiring revalidation pass rate.
Every record is ``training_eligible=False``.  No frozen protocol is modified.
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
from collections import Counter
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import httpx

from . import layered_harness as layered
from .common.feedback import failure
from .common.schema import ROOT, SchemaError, canonical, digest
from .common.storage import Store
from .repair_queue import RepairQueue
from .teacher_tools import public

VERSION = 'layered-contrast-0.1'
MAX_REAL_CALLS = 60
DEFAULT_TIMEOUT_SECONDS = 360
DEFAULT_MAX_OUTPUT_TOKENS = 4096
BASELINE_SCHEMA_ERRORS = 30
BASELINE_CALLS = 86
DEFAULT_REPORT_PATH = ROOT / 'reports' / 'data_factory' / 'LAYERED_CONTRAST_20261221.md'

ENV_NAMES = {
    'api_key': 'DEEPSEEK_API_KEY',
    'base_url': 'DEEPSEEK_BASE_URL',
    'model': 'DEEPSEEK_MODEL',
}
ROLE_IDS = ('L1', 'L2', 'L3')
SCHEMA_GATE_ERRORS = (SchemaError, layered.LayeredSchemaError, layered.LayeredAdaptationError)


class ContrastBlocked(RuntimeError):
    """Configuration or budget block; carries no provider values."""

    def __init__(self, reasons, *, stage='configuration'):
        self.reasons = list(reasons)
        self.stage = stage
        super().__init__('; '.join(self.reasons) or 'blocked')


class ProviderCallError(RuntimeError):
    """Non-repairable provider/transport failure (never a SchemaError)."""


class CallCapReached(ContrastBlocked):
    """The explicit total real-call cap was reached."""

    def __init__(self):
        super().__init__(['real call cap reached'], stage='budget')


def _task_source(function, signature):
    return f'def {function}({signature}) -> int:\n    raise NotImplementedError\n'


def _source_context(source):
    return '\n'.join(f'{number}: {line}' for number, line in enumerate(source.splitlines(), 1))


def _task_record(*, task_id, function, path, source, description, constraints,
                 primitives, symbols, local_symbol, output_type):
    snapshot = layered.L3PatchSnapshot({path: source})
    line_count = len(source.splitlines())
    return dict(
        id=task_id,
        function=function,
        path=path,
        source=source,
        task=description,
        constraints=list(constraints),
        primitives=list(primitives),
        symbols=list(symbols),
        local_symbol=local_symbol,
        output_type=output_type,
        region=dict(start_line=1, end_line=line_count),
        base_hash=snapshot.base_hash,
    )


def contrast_tasks():
    """Return five new backend micro-tasks, independent of T1-T20 and C1."""
    return (
        _task_record(
            task_id='contrast:rate_limit_remaining',
            function='rate_limit_remaining',
            path='src/backend/rate_limit.py',
            source=_task_source('rate_limit_remaining', 'used: int, limit: int'),
            description=(
                '实现后端限流辅助函数 rate_limit_remaining(used: int, limit: int) -> int。'
                'used 与 limit 都是精确整数。若 used < limit，返回精确整数 limit - used；'
                '否则返回精确整数 0。不得修改输入，不得依赖外部状态或第三方库。'
            ),
            constraints=[
                '纯函数，不修改输入', '只使用精确整数与 Python 标准语法',
                '不使用第三方依赖或 I/O', '保持现有函数名、参数名与返回类型',
            ],
            primitives=['int.clamp_nonnegative'],
            symbols=[
                'fn:rate_limit_remaining/sym:used',
                'fn:rate_limit_remaining/sym:limit',
                'fn:rate_limit_remaining/sym:result',
            ],
            local_symbol='fn:rate_limit_remaining/sym:result',
            output_type={'builtin': 'int'},
        ),
        _task_record(
            task_id='contrast:linear_backoff_seconds',
            function='linear_backoff_seconds',
            path='src/backend/backoff.py',
            source=_task_source('linear_backoff_seconds', 'attempt: int, base: int'),
            description=(
                '实现后端重试辅助函数 linear_backoff_seconds(attempt: int, base: int) -> int。'
                'attempt 与 base 都是非负精确整数。返回 base * (attempt + 1) 的精确整数结果。'
                '无副作用，不依赖外部状态或第三方库。'
            ),
            constraints=[
                '纯函数，不修改输入', 'attempt 与 base 非负且为精确整数',
                '不使用第三方依赖或 I/O', '保持现有函数名、参数名与返回类型',
            ],
            primitives=[],
            symbols=[
                'fn:linear_backoff_seconds/sym:attempt',
                'fn:linear_backoff_seconds/sym:base',
                'fn:linear_backoff_seconds/sym:result',
            ],
            local_symbol='fn:linear_backoff_seconds/sym:result',
            output_type={'builtin': 'int'},
        ),
        _task_record(
            task_id='contrast:nonempty_header_present',
            function='nonempty_header_present',
            path='src/backend/header_check.py',
            source=_task_source('nonempty_header_present', 'header_value: str'),
            description=(
                '实现后端请求头辅助函数 nonempty_header_present(header_value: str) -> int。'
                'header_value 是精确 Unicode 字符串。先去除首尾默认空白；若剩余文本非空，'
                '返回精确整数 1，否则返回精确整数 0。不修改输入，不依赖第三方库。'
            ),
            constraints=[
                '纯函数，不修改输入', '使用 Unicode 字符串语义',
                '只进行首尾默认空白裁剪与空值判断', '不记录或输出字符串内容',
            ],
            primitives=['str.strip', 'str.length'],
            symbols=[
                'fn:nonempty_header_present/sym:header_value',
                'fn:nonempty_header_present/sym:result',
            ],
            local_symbol='fn:nonempty_header_present/sym:result',
            output_type={'builtin': 'int'},
        ),
        _task_record(
            task_id='contrast:batch_failure_count',
            function='batch_failure_count',
            path='src/backend/batch_audit.py',
            source=_task_source('batch_failure_count', 'checks: list[int]'),
            description=(
                '实现后端批量检查辅助函数 batch_failure_count(checks: list[int]) -> int。'
                'checks 是只含精确整数 0 或 1 的列表。返回失败条目数，即值为 0 的条目数量，'
                '等价于 len(checks) - sum(checks) 的精确整数。空列表返回 0。不得修改输入。'
            ),
            constraints=[
                '纯函数，不修改输入', '列表元素仅为精确整数 0 或 1',
                '空列表返回 0', '不使用第三方依赖或 I/O',
            ],
            primitives=['list.int_count', 'list.int_sum'],
            symbols=[
                'fn:batch_failure_count/sym:checks',
                'fn:batch_failure_count/sym:result',
            ],
            local_symbol='fn:batch_failure_count/sym:result',
            output_type={'builtin': 'int'},
        ),
        _task_record(
            task_id='contrast:worker_capacity_excess',
            function='worker_capacity_excess',
            path='src/backend/worker_pool.py',
            source=_task_source('worker_capacity_excess', 'pending: int, workers: int, per_worker: int'),
            description=(
                '实现后端工作池辅助函数 worker_capacity_excess(pending: int, workers: int, per_worker: int) -> int。'
                '三个参数都是非负精确整数。总容量为 workers * per_worker；若 pending 大于总容量，'
                '返回精确整数 pending - workers * per_worker，否则返回精确整数 0。无副作用。'
            ),
            constraints=[
                '纯函数，不修改输入', '三个参数均为非负精确整数',
                '不改变工作池状态', '不使用第三方依赖或 I/O',
            ],
            primitives=['int.clamp_nonnegative'],
            symbols=[
                'fn:worker_capacity_excess/sym:pending',
                'fn:worker_capacity_excess/sym:workers',
                'fn:worker_capacity_excess/sym:per_worker',
                'fn:worker_capacity_excess/sym:result',
            ],
            local_symbol='fn:worker_capacity_excess/sym:result',
            output_type={'builtin': 'int'},
        ),
    )


def provider_env_status(environ=None):
    """Return status and variable names only; never provider values."""
    env = os.environ if environ is None else environ
    missing = [name for name in ENV_NAMES.values() if not str(env.get(name, '')).strip()]
    if missing:
        return dict(status='BLOCKED', missing=missing, env_names=dict(ENV_NAMES),
                    reason='missing required DEEPSEEK_* environment variables')
    base_url = str(env[ENV_NAMES['base_url']]).strip()
    parsed = urlsplit(base_url)
    if (parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password
            or parsed.query or parsed.fragment):
        return dict(status='BLOCKED', missing=[], env_names=dict(ENV_NAMES),
                    reason='DEEPSEEK_BASE_URL must be an HTTPS base URL without credentials, query or fragment')
    return dict(status='READY', missing=[], env_names=dict(ENV_NAMES), reason=None)


def _resolved_provider_env(environ=None):
    env = os.environ if environ is None else environ
    status = provider_env_status(env)
    if status['status'] != 'READY':
        raise ContrastBlocked([status['reason']], stage='configuration')
    return {
        'api_key': str(env[ENV_NAMES['api_key']]).strip(),
        'base_url': str(env[ENV_NAMES['base_url']]).strip().rstrip('/'),
        'model': str(env[ENV_NAMES['model']]).strip(),
    }


def _chat_completions_url(base_url):
    base = base_url.rstrip('/')
    return base if base.endswith('/chat/completions') else base + '/chat/completions'


class CallBudget:
    """Shared counter covering first-pass and repair real calls."""

    def __init__(self, limit=MAX_REAL_CALLS):
        if type(limit) is not int or not 1 <= limit <= MAX_REAL_CALLS:
            raise ValueError(f'call limit must be an integer between 1 and {MAX_REAL_CALLS}')
        self.limit = limit
        self.total = 0
        self.initial_by_role = {role: 0 for role in ROLE_IDS}
        self.repair_calls = 0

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
        return dict(limit=self.limit, total=self.total, initial_calls=sum(self.initial_by_role.values()),
                    initial_by_role=dict(self.initial_by_role), repair_calls=self.repair_calls)


class DeepSeekRoleProducer:
    """Stateless OpenAI-compatible producer for one layered role request.

    ``propose`` sends the role template plus the exact role output schema.  Raw
    message content is returned as text so ``adapt_role_output`` and
    ``validate_role_output`` in ``StatelessRoleInvoker`` remain the judges.
    """

    name = 'layered-contrast-deepseek-producer'
    def __init__(self, *, environ=None, transport=None, max_calls=MAX_REAL_CALLS,
                 timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                 max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS):
        resolved = _resolved_provider_env(environ)
        self._api_key = resolved['api_key']
        self._endpoint = _chat_completions_url(resolved['base_url'])
        self._model = resolved['model']
        self._transport = transport
        self._timeout = timeout_seconds
        self._max_output_tokens = max_output_tokens
        self.budget = CallBudget(max_calls)
        self.mode = 'real' if transport is None else 'synthetic-fixture'
        self.calls_by_kind = Counter()

    def _post(self, *, system, visible, role_id, kind):
        self.budget.consume(kind=kind, role_id=role_id)
        self.calls_by_kind[kind] += 1
        body = {
            'model': self._model,
            'messages': [
                {'role': 'system', 'content': system},
                {'role': 'user', 'content': canonical(visible)},
            ],
            'temperature': 0,
            'stream': False,
            'response_format': {'type': 'json_object'},
            'max_tokens': self._max_output_tokens,
        }
        headers = {'Authorization': 'Bearer ' + self._api_key, 'Content-Type': 'application/json'}
        try:
            with httpx.Client(transport=self._transport, timeout=self._timeout,
                              follow_redirects=False, trust_env=False) as client:
                response = client.post(self._endpoint, json=body, headers=headers)
        except httpx.HTTPError:
            raise ProviderCallError('provider transport failed') from None
        if response.status_code != 200:
            raise ProviderCallError('provider HTTP ' + str(response.status_code))
        try:
            payload = response.json()
            content = payload['choices'][0]['message']['content']
        except (ValueError, KeyError, IndexError, TypeError):
            raise ProviderCallError('provider response missing message content') from None
        if not isinstance(content, str) or not content.strip():
            raise ProviderCallError('provider response content is empty')
        return content

    def propose(self, request):
        role_id = request['role']['id']
        schema_text = canonical(request['response_schema'])
        system = (
            request['system_prompt'].rstrip()
            + '\n\n只返回一个合法的 JSON 对象，不得输出 Markdown、解释、前后缀或额外文本。'
              ' 必须严格满足以下 response_schema：\n' + schema_text
        )
        visible = {
            'version': request['version'],
            'call_kind': 'initial',
            'role': request['role'],
            'projection': copy.deepcopy(request['projection']),
            'session_policy': copy.deepcopy(request['session_policy']),
            'output_instruction': 'Return exactly one JSON object matching response_schema. Do not add prose.',
        }
        content = self._post(system=system, visible=visible, role_id=role_id, kind='initial')
        transport = 'http' if self._transport is None else 'http_fixture'
        return {'data': content, 'transport': transport, 'usage': None}

    def repair(self, *, role_id, response_schema, packet):
        template = layered.load_role_template(role_id)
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
            'projection': copy.deepcopy((packet.get('visible') or {}).get('projection')),
            'response_schema': copy.deepcopy(response_schema),
            'failure': copy.deepcopy(packet.get('failure')),
            'last_failed_candidate': copy.deepcopy(packet.get('last_failed_candidate')),
            'repair_instruction': 'Return one corrected JSON object matching response_schema only.',
        }
        return self._post(system=system, visible=visible, role_id=role_id, kind='repair')


def _safe_failure(error, stage):
    detail = failure(error, stage, 'PROTOCOL_ERROR')
    try:
        public(detail)
    except (ValueError, TypeError):
        return dict(stage=stage, category='PROTOCOL_ERROR', error_type=type(error).__name__,
                    reason='sensitive or unreadable diagnostic withheld')
    return detail


class RoleRepairAdapter:
    """One-shot role-aware repair adapter used through ``RepairBridge``.

    It mirrors the minimal adapter interface consumed by ``repair_wiring`` and
    reuses the same per-role template plus exact response_schema.  Revalidation
    always calls the caller's original validator; only a passing output is
    returned as VERIFIED.  The raw candidate is never training-eligible.
    """

    name = 'layered-contrast-role-repair-v0.1'

    def __init__(self, store, producer, *, allow_synthetic=False):
        self.store = store
        self.producer = producer
        self.allow_synthetic = allow_synthetic
        self.queue = RepairQueue(store)
        self.repair_attempts = 0
        self.repair_verified = 0
        self.repair_blocked = 0

    def status(self):
        remaining = self.producer.budget.remaining()
        ready = remaining > 0
        reasons = [] if ready else ['real call cap reached']
        return dict(
            status='READY' if ready else 'BLOCKED', reasons=reasons,
            enabled=True, network_enabled=True, paid_provider_enabled=True,
            remaining_calls=remaining, training_eligible=False,
        )

    def block_item(self, item_id, *, operation_id, reason):
        self.repair_blocked += 1
        self.queue.add_repair_event(
            item_id, 'BLOCKED', operation_id='blocked:' + operation_id,
            payload=dict(status='BLOCKED', reason=str(reason), operation_id=operation_id,
                         training_eligible=False),
        )
        return dict(status='BLOCKED', verified=False, item_id=item_id,
                    operation_id=operation_id, reason=str(reason), training_eligible=False)

    def _record_result(self, item, *, operation_id, status, verified, role_id,
                       transport, adaptation=None, failure_detail=None):
        result = dict(
            kind='layered-contrast-repair-result', version=VERSION,
            item_id=item['item_id'], operation_id=operation_id, role=role_id,
            status=status, verified=bool(verified), transport=transport,
            adaptation=copy.deepcopy(adaptation), failure=failure_detail,
            training_eligible=False,
        )
        public(result)
        record_id = 'layered-contrast-repair:' + digest([item['item_id'], operation_id]) + ':result'
        self.store.append('raw', record_id, result)
        self.queue.add_repair_event(
            item['item_id'], 'REPAIR_RESULT', operation_id='result:' + operation_id,
            payload=dict(status=status, verified=bool(verified), operation_id=operation_id,
                         transport=transport, training_eligible=False),
        )
        return result

    def stage(self, item_id, *, operation_id, operator_enabled=False, execution_ready=False,
              response_schema=None, validate=None, validate_label=None):
        if not operator_enabled or not execution_ready or not callable(validate):
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='repair prerequisites missing')
        item = self.queue.item(item_id)
        if item.get('mode') != 'real' and not self.allow_synthetic:
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='only real-mode schema failures are repairable')
        if self.producer.budget.remaining() <= 0:
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='real call cap reached')
        packet = self.queue.public_packet(item_id)
        visible = packet.get('visible') or {}
        role_id = visible.get('role')
        if role_id not in ROLE_IDS:
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='repair packet lacks a layered role')
        schema = response_schema if isinstance(response_schema, dict) else visible.get('response_schema')
        if not isinstance(schema, dict):
            return self.block_item(item_id, operation_id=operation_id,
                                   reason='repair packet lacks response schema')
        transport = 'http' if self.producer._transport is None else 'http_fixture'
        self.queue.add_repair_event(
            item_id, 'REPAIR_ATTEMPT', operation_id='attempt:' + operation_id,
            payload=dict(status='ATTEMPTED', operation_id=operation_id, role=role_id,
                         transport=transport, training_eligible=False),
        )
        try:
            raw = self.producer.repair(role_id=role_id, response_schema=schema, packet=packet)
        except ProviderCallError as error:
            self.repair_attempts += 1
            detail = _safe_failure(error, 'layered_contrast.repair')
            self._record_result(item, operation_id=operation_id, status='PROVIDER_ERROR',
                                verified=False, role_id=role_id, transport=transport,
                                failure_detail=detail)
            return dict(status='PROVIDER_ERROR', verified=False, item_id=item_id,
                        operation_id=operation_id, error_type=type(error).__name__,
                        training_eligible=False)
        self.repair_attempts += 1
        try:
            adapted = layered.adapt_role_output(raw)
            value = adapted['value']
            public(value)
            validated = validate(value)
            if validated is False or (isinstance(validated, dict) and validated.get('verified') is False):
                raise ValueError('original validator rejected repair output')
        except Exception as error:
            detail = _safe_failure(error, 'layered_contrast.repair')
            self._record_result(item, operation_id=operation_id, status='REJECTED',
                                verified=False, role_id=role_id, transport=transport,
                                failure_detail=detail)
            return dict(status='REJECTED', verified=False, item_id=item_id,
                        operation_id=operation_id, error_type=type(error).__name__,
                        training_eligible=False)
        self.repair_verified += 1
        self._record_result(item, operation_id=operation_id, status='VERIFIED',
                            verified=True, role_id=role_id, transport=transport,
                            adaptation=adapted['report'])
        return dict(status='VERIFIED', verified=True, item_id=item_id,
                    operation_id=operation_id, output=copy.deepcopy(value),
                    adaptation=copy.deepcopy(adapted['report']), transport=transport,
                    training_eligible=False)


def _l2_projection(task):
    local_hint = (
        f'仅处理当前节点；可以使用已声明的 BCS 符号。若需要局部变量，只使用 {task["local_symbol"]}。'
        ' 优先选择合法且最简单的 BIR 或已列 Primitive 方案；信息不足时返回 l2_need_context。'
    )
    return dict(
        node_id=task['id'],
        task=task['task'] + ' ' + local_hint,
        constraints=task['constraints'],
        bcs=dict(function=task['function'], symbols=task['symbols']),
        primitives=task['primitives'],
    )


def _l3_projection(task):
    source_lines = _source_context(task['source'])
    task_text = (
        f'在 {task["path"]} 中为 {task["function"]} 提出一个有界局部 patch 或 FIM 替换。'
        ' 当前文件内容与行号如下：\n'
        + source_lines
        + '\n只替换 region 范围内的文本，path 必须逐字一致；若 projection 提供 base_hash 必须原样返回。'
          ' 若无法形成合法编辑，返回 l3_need_context。'
    )
    return dict(
        node_id=task['id'],
        task=task_text,
        constraints=task['constraints'],
        path=task['path'],
        region=dict(task['region']),
        base_hash=task['base_hash'],
    )


def _record_for(runtime, invocation_id):
    for row in reversed(runtime.trajectory.records):
        if row.get('kind') == 'layered-role-trajectory' and row.get('invocation_id') == invocation_id:
            return row
    return None


def _invoke_role(runtime, stats, role_id, projection, *, trajectory_id, invocation_id):
    try:
        message = runtime.invoke(role_id, projection, trajectory_id=trajectory_id,
                                 invocation_id=invocation_id)
    except Exception as error:
        record = _record_for(runtime, invocation_id) or {}
        repair = record.get('repair') or {}
        if repair or isinstance(error, SCHEMA_GATE_ERRORS):
            stats['schema_errors'][role_id] += 1
        return None, error, repair
    record = _record_for(runtime, invocation_id) or {}
    repair = record.get('repair') or {}
    if repair:
        stats['schema_errors'][role_id] += 1
    return message, None, repair


def _l1_has_blocking_holes(content):
    return any(row.get('blocking') is True for row in content.get('holes', []))


def _route_gap(runtime, message, *, trajectory_id):
    try:
        runtime.route_upward(message, trajectory_id=trajectory_id)
        return True, None
    except Exception as error:
        return False, type(error).__name__


def _task_terminal(task_id, state, detail, *, reached_layer=None, repair_status=None):
    return dict(id=task_id, state=state, detail=detail, reached_layer=reached_layer,
                repair_status=repair_status, training_eligible=False)


def _run_task(runtime, task, stats):
    trajectory_id = 'contrast:' + task['id']
    l1_projection = dict(
        node_id=task['id'], task=task['task'], constraints=task['constraints'],
        context=task['source'],
    )
    l1_message, l1_error, l1_repair = _invoke_role(
        runtime, stats, 'L1', l1_projection,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L1',
    )
    if l1_error is not None:
        if isinstance(l1_error, CallCapReached):
            return _task_terminal(task['id'], 'BLOCKED', 'L1 前达到真实调用上限', reached_layer='L1',
                                  repair_status=l1_repair.get('status'))
        if l1_repair or isinstance(l1_error, SCHEMA_GATE_ERRORS):
            return _task_terminal(task['id'], 'SCHEMA_REJECTED',
                                  'L1 SchemaError；修复复验未通过' + _repair_suffix(l1_repair),
                                  reached_layer='L1', repair_status=l1_repair.get('status'))
        return _task_terminal(task['id'], 'PROVIDER_ERROR',
                              'L1 调用失败（非 SchemaError）：' + type(l1_error).__name__,
                              reached_layer='L1')
    l1_content = l1_message['content']
    if _l1_has_blocking_holes(l1_content):
        stats['unknown_triggers'] += 1
        stats['unknown_by_layer']['L1'] += 1
        routed, route_error = _route_gap(runtime, l1_message, trajectory_id=trajectory_id)
        if not routed:
            return _task_terminal(task['id'], 'UPWARD_ROUTE_ERROR',
                                  'L1 blocking hole 正确识别，但上行记录失败：' + str(route_error),
                                  reached_layer='L1')
        return _task_terminal(task['id'], 'UPWARD_GAP', 'L1 正确上行（blocking hole；未进入 L2）',
                              reached_layer='L1', repair_status=l1_repair.get('status'))

    l2_projection = runtime.handoff(
        l1_message, 'L2', local_projection=_l2_projection(task), trajectory_id=trajectory_id,
    )
    l2_message, l2_error, l2_repair = _invoke_role(
        runtime, stats, 'L2', l2_projection,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L2',
    )
    if l2_error is not None:
        if isinstance(l2_error, CallCapReached):
            return _task_terminal(task['id'], 'BLOCKED', 'L2 前达到真实调用上限', reached_layer='L2',
                                  repair_status=l2_repair.get('status'))
        if l2_repair or isinstance(l2_error, SCHEMA_GATE_ERRORS):
            return _task_terminal(task['id'], 'SCHEMA_REJECTED',
                                  'L2 SchemaError；修复复验未通过' + _repair_suffix(l2_repair),
                                  reached_layer='L2', repair_status=l2_repair.get('status'))
        return _task_terminal(task['id'], 'PROVIDER_ERROR',
                              'L2 调用失败（非 SchemaError）：' + type(l2_error).__name__,
                              reached_layer='L2')
    l2_content = l2_message['content']
    if layered.is_gap_output('L2', l2_content):
        stats['unknown_triggers'] += 1
        stats['unknown_by_layer']['L2'] += 1
        routed, route_error = _route_gap(runtime, l2_message, trajectory_id=trajectory_id)
        if not routed:
            return _task_terminal(task['id'], 'UPWARD_ROUTE_ERROR',
                                  'L2 UNKNOWN 正确识别，但上行记录失败：' + str(route_error),
                                  reached_layer='L2')
        return _task_terminal(task['id'], 'UPWARD_GAP',
                              f'L2 正确上行（{l2_content.get("status", "UNKNOWN")}；未进入 L3）',
                              reached_layer='L2', repair_status=l2_repair.get('status'))

    l3_projection = runtime.handoff(
        l2_message, 'L3', local_projection=_l3_projection(task), trajectory_id=trajectory_id,
    )
    l3_message, l3_error, l3_repair = _invoke_role(
        runtime, stats, 'L3', l3_projection,
        trajectory_id=trajectory_id, invocation_id=trajectory_id + ':L3',
    )
    if l3_error is not None:
        if isinstance(l3_error, CallCapReached):
            return _task_terminal(task['id'], 'BLOCKED', 'L3 前达到真实调用上限', reached_layer='L3',
                                  repair_status=l3_repair.get('status'))
        if l3_repair or isinstance(l3_error, SCHEMA_GATE_ERRORS):
            return _task_terminal(task['id'], 'SCHEMA_REJECTED',
                                  'L3 SchemaError；修复复验未通过' + _repair_suffix(l3_repair),
                                  reached_layer='L3', repair_status=l3_repair.get('status'))
        return _task_terminal(task['id'], 'PROVIDER_ERROR',
                              'L3 调用失败（非 SchemaError）：' + type(l3_error).__name__,
                              reached_layer='L3')
    l3_content = l3_message['content']
    if layered.is_gap_output('L3', l3_content):
        stats['unknown_triggers'] += 1
        stats['unknown_by_layer']['L3'] += 1
        routed, route_error = _route_gap(runtime, l3_message, trajectory_id=trajectory_id)
        if not routed:
            return _task_terminal(task['id'], 'UPWARD_ROUTE_ERROR',
                                  'L3 UNKNOWN 正确识别，但上行记录失败：' + str(route_error),
                                  reached_layer='L3')
        return _task_terminal(task['id'], 'UPWARD_GAP',
                              f'L3 正确上行（{l3_content.get("status", "UNKNOWN")}）',
                              reached_layer='L3', repair_status=l3_repair.get('status'))
    return _task_terminal(task['id'], 'COMPLETED',
                          'L1→L2→L3 均通过结构与 schema 校验（未做业务执行验证）',
                          reached_layer='L3')


def _repair_suffix(repair):
    status = repair.get('status')
    return f'（修复状态：{status}）' if status else '（修复状态未记录）'


def _ratio(numerator, denominator):
    return (numerator / denominator) if denominator else None


def _metrics(producer, adapter, stats):
    budget = producer.budget
    calls = sum(budget.initial_by_role.values())
    schema_total = sum(stats['schema_errors'].values())
    by_layer = {}
    for role in ROLE_IDS:
        count = budget.initial_by_role[role]
        errors = stats['schema_errors'][role]
        by_layer[role] = dict(schema_errors=errors, calls=count, rate=_ratio(errors, count))
    return dict(
        schema_errors=dict(count=schema_total, calls=calls,
                           rate=_ratio(schema_total, calls), by_layer=by_layer),
        unknown_triggers=stats['unknown_triggers'],
        repair_revalidation=dict(passed=adapter.repair_verified,
                                 attempted=adapter.repair_attempts,
                                 rate=_ratio(adapter.repair_verified, adapter.repair_attempts)),
        call_budget=budget.snapshot(),
    )


def _run_contrast(store, *, environ, transport, max_calls, allow_synthetic_repair):
    producer = DeepSeekRoleProducer(environ=environ, transport=transport, max_calls=max_calls)
    adapter = RoleRepairAdapter(store, producer, allow_synthetic=allow_synthetic_repair)
    runtime = layered.LayeredRuntime(producer, store=store, repair_adapter=adapter)
    stats = dict(schema_errors={role: 0 for role in ROLE_IDS}, unknown_triggers=0,
                 unknown_by_layer={role: 0 for role in ROLE_IDS})
    tasks = [_run_task(runtime, task, stats) for task in contrast_tasks()]
    if producer.budget.total > max_calls:
        raise RuntimeError('real call cap exceeded')
    status = 'COMPLETED' if all(row['state'] != 'BLOCKED' for row in tasks) else 'PARTIAL'
    return dict(
        version=VERSION,
        status=status,
        training_eligible=False,
        env=provider_env_status(environ),
        metrics=_metrics(producer, adapter, stats),
        tasks=tasks,
    )


def blocked_result(env_status, *, max_calls=MAX_REAL_CALLS):
    return dict(
        version=VERSION,
        status='BLOCKED',
        training_eligible=False,
        env=copy.deepcopy(env_status),
        metrics=None,
        tasks=[],
        call_budget=dict(limit=max_calls, total=0, initial_calls=0,
                         initial_by_role={role: 0 for role in ROLE_IDS}, repair_calls=0),
    )


def run_contrast(*, environ=None, transport=None, max_calls=MAX_REAL_CALLS,
                 store=None, allow_synthetic_repair=False):
    """Run all five tasks; returns a value-free summary suitable for reporting."""
    if type(max_calls) is not int or not 1 <= max_calls <= MAX_REAL_CALLS:
        raise ValueError(f'call limit must be an integer between 1 and {MAX_REAL_CALLS}')
    env_status = provider_env_status(environ)
    if env_status['status'] != 'READY':
        return blocked_result(env_status, max_calls=max_calls)
    if store is None:
        with TemporaryDirectory(prefix='minari-layered-contrast-') as directory:
            return _run_contrast(Store(directory), environ=environ, transport=transport,
                                 max_calls=max_calls,
                                 allow_synthetic_repair=allow_synthetic_repair)
    return _run_contrast(store, environ=environ, transport=transport,
                         max_calls=max_calls,
                         allow_synthetic_repair=allow_synthetic_repair)


def _fmt_rate(value):
    return 'N/A' if value is None else f'{value * 100:.1f}%'


def _comparison(rate):
    if rate is None:
        return '无可比结果'
    baseline = BASELINE_SCHEMA_ERRORS / BASELINE_CALLS
    if rate < baseline:
        return '较试生产下降'
    if rate > baseline:
        return '较试生产上升'
    return '与试生产持平'


def render_report(summary, *, date='2026-12-21'):
    """Render only the three requested measurements plus per-task terminals."""
    env = summary.get('env') or {}
    env_names = ', '.join(env.get('env_names', {}).values()) or ', '.join(ENV_NAMES.values())
    lines = [
        '# 四层 harness 新任务真实对照（df-layered-contrast）',
        '',
        f'- 日期：{date}',
        '- 范围：5 个全新后端小任务，逐题 L1→L2→L3；示范模型为 DeepSeek，'
        f'配置只读取环境变量名 `{env_names}`（值不落盘、不进报告）',
        '- 训练资格：`training_eligible=false`',
        f"- 状态：**{summary.get('status', 'UNKNOWN')}**",
    ]
    if summary.get('status') == 'BLOCKED':
        missing = env.get('missing') or []
        lines.append(f"- 阻塞原因：{env.get('reason') or '配置阻塞'}"
                     + (f"；缺失变量：{', '.join(missing)}" if missing else ''))
        lines.extend(['', '## 结果', '', '`BLOCKED`：未发起真实调用，三数不可计算。'])
        return '\n'.join(lines) + '\n'

    metrics = summary['metrics']
    schema = metrics['schema_errors']
    layers = schema['by_layer']
    layer_text = '，'.join(
        f"{role} `{layers[role]['schema_errors']}/{layers[role]['calls']}`"
        for role in ROLE_IDS
    )
    repair = metrics['repair_revalidation']
    lines.extend([
        '',
        '## 三数结果',
        '',
        f"1. **SchemaError 率（分层）**：总体 `{schema['count']}/{schema['calls']}`"
        f"（{_fmt_rate(schema['rate'])}；{_comparison(schema['rate'])}，基线 `30/86` = 34.9%）；"
        f"分层：{layer_text}。",
        f"2. **UNKNOWN 触发数**：`{metrics['unknown_triggers']}` 次"
        '（有效 blocking hole/gap 按角色调用计，正确上行，不计错误）。',
        f"3. **修复复验通过率**：`{repair['passed']}/{repair['attempted']}`"
        f"（{_fmt_rate(repair['rate'])}）。",
        '',
        '> 口径：分母为实际首次发出的 L1/L2/L3 调用；分子为 `adapt_role_output`/`validate_role_output` '
        '拒绝的首次输出（含 `SchemaError`、`LayeredSchemaError`、`LayeredAdaptationError`）。'
        '修复重试单独计入修复复验，不与首次 SchemaError 混算。真实调用总上限 60 次，本次未超限。',
        '',
        '## 每题终局',
        '',
        '| 题目 | 终局 |',
        '| --- | --- |',
    ])
    for task in summary['tasks']:
        lines.append(f"| `{task['id']}` | {task['detail']} |")
    return '\n'.join(lines) + '\n'


def write_report(summary, path=None, *, date='2026-12-21'):
    target = DEFAULT_REPORT_PATH if path is None else path
    target.parent.mkdir(parents=True, exist_ok=True)
    text = render_report(summary, date=date)
    target.write_text(text, encoding='utf-8')
    return target


def _summary_for_stdout(summary):
    """The same value-free summary; never includes provider values."""
    return copy.deepcopy(summary)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Run five fresh backend tasks through the four-layer harness. '
                    'No provider values are printed; missing DEEPSEEK_* is BLOCKED.'
    )
    parser.add_argument('--live', action='store_true', help='actually call the configured DeepSeek endpoint')
    parser.add_argument('--max-calls', type=int, default=MAX_REAL_CALLS,
                        help=f'maximum total real calls (1..{MAX_REAL_CALLS}; default {MAX_REAL_CALLS})')
    parser.add_argument('--report', type=str, default=None,
                        help='optional Markdown report path (written only after a live run)')
    args = parser.parse_args(argv)
    if not args.live:
        print(canonical(dict(
            version=VERSION, status='DRY_RUN', training_eligible=False,
            env=provider_env_status(), max_calls=args.max_calls,
            instruction='pass --live to execute real DeepSeek calls',
        )))
        return 0
    try:
        summary = run_contrast(max_calls=args.max_calls)
    except Exception as error:
        print(canonical(dict(version=VERSION, status='ERROR', training_eligible=False,
                             error_type=type(error).__name__)))
        return 1
    print(canonical(_summary_for_stdout(summary)))
    if args.report:
        write_report(summary, path=ROOT / args.report if not os.path.isabs(args.report) else args.report)
    return 0 if summary['status'] == 'COMPLETED' else 2


if __name__ == '__main__':
    raise SystemExit(main())
