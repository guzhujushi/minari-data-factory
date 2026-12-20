# df-repair-wiring：失败后 DeepSeek 修复链路接通

- 日期：2026-12-20 立项；2026-12-21 离线验收
- 分支/工作区：`main`，`/home/guzhujushi/Minari/data-factory/behavior-prototype`
- 状态：**代码接线与离线 fixture 验收完成**；按本单红线未发真实/付费调用，未执行 `git add` / `git commit` / `git push`（暂存与提交由流水线自理）。
- 用户授权原文（本单标题与正文）：2026-12-20 “用户已授权 DeepSeek 付费使用（每次充 20 元、无需另设上限，2026-12-20）。本单做接线与离线验证，不发真实付费调用”。

## 一、结论

1. **失败路径已接通**：`TeacherHarness`（教师调用）与 `StatelessRoleInvoker`（四层示范模型调用）在可修复的 `SchemaError` / `ClientError(PROTOCOL_ERROR)` / `LayeredSchemaError` / `LayeredAdaptationError` / `ConstraintError` 等失败时，经 `RepairQueue.enqueue` 入队，再由 `DeepSeekFlashRepair` 消费；修复结果必须重新过原 schema 与调用方原校验回调才算 `verified=True`，随后才被原 harness 接受。
2. **只做机械格式适配，不自动修语义**：共享的 `data_factory/common/repair_json.py::adapt_mechanical_json`（`repair_teacher.mechanical_adapt_json` 为其公开别名）只做 BOM 去除、外围空白裁剪、单个外层 Markdown JSON 围栏剥离、字符串外尾随逗号移除；报告恒 `semantic_repairs=False`，不改字段名、值、符号、hole 或类型。语义错误仍由原 schema/校验拒绝。
3. **开关与预算口径保持**：默认配置 `configs/repair_teacher_v013.json` 仍为三重关闭、预算为零；显式开关、独立/共享预算、预留与“中断预留不自动重试”语义保留。新增一键路径：配置 `one_click_enabled`，或环境变量 `DF_REPAIR_ENABLED`（一键打开三个显式开关）；`DF_REPAIR_CONFIG` 可选中带预算的 `configs/repair_teacher_oneclick_v013.json`。未取消费用预留，也未删除中断阻塞。`status()` 如实报告生效开关、激活来源、预算/预留、ledger 调用分类，并明确 `network_calls` 是 repair ledger 预留数（不是已确认 HTTP/账单）。
4. **TRACE 与 ledger 已区分**：新增 `kind='repair-attempt'` / `kind='repair-result'` 的 raw TRACE 记录，包含脱敏后的请求/响应原文、脱敏明细、规则版本、适配报告、校验状态/错误、`training_eligible=False`；`ledger` 新增 `kind` 列（`original` / `repair`，旧库自动迁移旧行为 `original`）。`trace_capture.verify_trace_completeness` 可统计修复记录但不把它们变成任何运行的必需项。`training_eligible` 在所有新记录/结果/信封/轨迹中恒为 `False`。
5. **离线验收通过**：新增 `tests/test_repair_wiring.py` 21 项，覆盖教师与四层示范两条路径的“失败→入队→修复→复验通过/失败”、开关关闭零调用、预算耗尽/零预算 `BLOCKED`、中断预留不重试、原始/修复 ledger 区分、密钥形态原文脱敏、机械适配不修语义、validator 回调失败形态、旧 ledger 迁移；离线 HTTP 一律为 `httpx.MockTransport`，记录中的 transport 为 `http_fixture`，没有真实网络或付费调用。完整验收数字见第五节。

## 二、改动清单

| 文件 | 改动摘要 |
|---|---|
| `data_factory/repair_teacher.py` | `DeepSeekFlashRepair`：读取配置/环境选择；`effective_config` 一键三开关（不绕过预算）；`status` 报告生效开关、激活来源、预留/余额、ledger 分类；`stage` 使用 `repair_candidate_v013` 任务，重校验 schema + 原校验回调，只暂存候选，不提交/不自动给独立证据；保留预留和中断不重采样；写入脱敏 TRACE 与队列尝试/结果事件；`block_item` 记录预算/配置阻塞。 |
| `data_factory/repair_wiring.py` | 新增 `RepairBridge`：`enqueue_failure` 对 failure/context/before/after/candidate 先脱敏再入队；`maybe_repair` 在开关关闭时零 Client 调用返回 `DISABLED`，启用但配置/预算阻塞时记录 `BLOCKED`，启用且 READY 时调用原校验回调；`failure_for_repair` 只构造可修复失败包。 |
| `data_factory/common/repair_json.py` | 新增共享机械 JSON 适配器；仅修传输格式，`semantic_repairs=False`。 |
| `data_factory/teacher_harness.py` | 构造参数新增 `run_id`、`repair_adapter`；延迟创建 `RepairBridge`；抽出 `accept_output` 统一接收原输出与修复输出；可修复失败入队并尝试修复；修复校验回调重过 `validate_exploration`、`resolve_candidate`、目标/当前 revision/obligations 前置条件；修复成功输出进入正常探索分支并在最终响应带 `repair` 元数据与 `training_eligible=False`。 |
| `data_factory/layered_harness.py` | `StatelessRoleInvoker` 新增 `repair_adapter`/`store`，可修复失败时入队并通过 `validate_role_output` 原层 schema 复验；成功返回带 `repair` 元数据的角色消息并记录 `ACCEPTED` 轨迹；失败保持原异常并记录 `REJECTED` 轨迹与 repair 摘要；`LayeredRuntime` 透传 `repair_adapter`。 |
| `data_factory/common/client.py` | `Client` 新增 `ledger_kind`（`original`/`repair`）；`request` 新增可选 `response_schema` 参数；新增 `repair_candidate_v013` 任务（复用既有 `teacher_exploration_v012` 提示词别名，不新增提示词文件）：嵌入原 schema、保留 JSON 文本给机械适配/外层复验，持久化前先结构化脱敏，repair 相关 raw 记录带 `training_eligible=False`。 |
| `data_factory/common/storage.py` | `Store` 建表给 `ledger` 增加 `kind TEXT NOT NULL DEFAULT 'original'`；旧库缺列时 `ALTER TABLE` 迁移，旧行保持 `original`。 |
| `data_factory/common/schema.py` | `prompt()` 增加 `repair_candidate_v013 -> teacher_exploration_v012` 别名，不写新提示词文件。 |
| `data_factory/repair_queue.py` | 新增 `add_repair_event(item_id, event_type, operation_id, payload)`，支持 `REPAIR_ATTEMPT` / `REPAIR_RESULT` / `BLOCKED` 审计事件；不提交动作、不产生独立证据、不把队列项强制 `RESOLVED`。 |
| `data_factory/trace_capture.py` | 识别并统计 `repair-attempt` / `repair-result`；不加入必需的 completeness 类，不破坏既有运行的空缺口径。 |
| `data_factory/teacher_live_evidence.py` | 只读汇总新增 `ledger_by_kind`，保留原 `ledger_reservations`。 |
| `configs/repair_teacher_v013.json`、`schemas/repair_teacher_v013.schema.json` | 新增可选 `one_click_enabled` / `one_click_env` / `config_env`；默认仍全关、预算 0、`currency=null`。 |
| `configs/repair_teacher_oneclick_v013.json` | 新增一键 profile：`one_click_enabled=true`，预算配置 `max_repair_calls=100`、`max_paid_budget=20`、`reservation_per_call=1`、`currency=CNY`、`global_max_total_calls=100`、`global_max_paid_budget=20`（仅为可改配置的保守预留值，不是已验收报价）。 |
| `data_factory/teacher_batch.py`、`data_factory/teacher_experiment_v013.py` | 把外层 run id 传给 `TeacherHarness`，使修复 TRACE 的 `run_id` 可归因到对应批次/实验；不改变原批量/实验守卫。 |
| `tests/test_repair_wiring.py` | 新增 21 项离线 fixture 验收测试。 |
| `reports/data_factory/REPAIR_WIRING_20261220.md` | 本报告。 |

说明：工作区原有未跟踪文件 `docs/ARA-R-proposal-20261217.md` 本单未触碰。

## 三、实现说明（结论、文件/符号、原文引用）

### 3.1 失败→入队→修复→原校验

- `data_factory/repair_teacher.py::is_repairable_failure` 原文节选：

  ```python
  if isinstance(error, (SchemaError, ConstraintError)):
      return True
  if type(error).__name__ in {'LayeredSchemaError', 'LayeredAdaptationError', 'JSONDecodeError'}:
      return True
  if isinstance(error, ClientError):
      return (getattr(error, 'feedback', {}) or {}).get('category') == 'PROTOCOL_ERROR'
  ```

  即网络超时、凭据缺失、预算/配置阻塞、权限拒绝、Deadline 等都不是可修复模型输出错误，不进入付费修复。

- `data_factory/repair_wiring.py::RepairBridge.enqueue_failure` 在入队前执行：

  ```python
  failure_redacted, _ = redact_trace(failure)
  context_redacted, _ = redact_trace(context)
  before_redacted, _ = redact_trace(before if before is not None else context)
  after_redacted, _ = redact_trace(after if after is not None else context)
  candidate_redacted = redact_trace(candidate)[0] if candidate is not None else None
  ```

  随后 `RepairQueue.enqueue` 写入不可变 `teacher-repair-item`（`mode` 归一化为 `real` / `synthetic-fixture` 等闭合枚举）。`RepairBridge.maybe_repair` 原文：

  ```python
  gates_on = all(status.get(key) is True for key in
                 ('enabled', 'network_enabled', 'paid_provider_enabled'))
  if not gates_on:
      return dict(status='DISABLED', verified=False, ...)
  if status.get('status') != 'READY':
      blocked = self.adapter.block_item(...)
      return dict(blocked, training_eligible=False)
  try:
      return self.adapter.stage(... operator_enabled=True, execution_ready=True, ...)
  except PaidRepairBlocked as error:
      return dict(status='BLOCKED', verified=False, ...)
  ```

  关闭时绝不构造 `Client`；预算/配置不足时显式记录 `BLOCKED` 并返回，不静默假装成功。

- `data_factory/repair_teacher.py::DeepSeekFlashRepair.stage` 对响应先机械适配，再以 `Draft202012Validator(schema).iter_errors(output)` 检查调用方/上下文保存的原 schema，再调用调用方原校验回调；只有两者都通过才 `verified=True`。关键原文：

  ```python
  errors = sorted(Draft202012Validator(schema).iter_errors(output), key=lambda e: str(e.path))
  if errors:
      validation['error'] = dict(stage='repair.validation', ...)
  else:
      validation['schema_checked'] = True
      if validate is not None:
          outcome = validate(output)
          if _validator_failed(outcome):
              ...
          else:
              validation['verified'] = True
  ```

  `_validator_failed` 同时识别 `verified=False`、`status in {'REJECTED','FAIL','FAILED','BLOCKED','UNKNOWN'}` 与 `gates.enter_behavior in {'FAIL','UNKNOWN'}`，避免原 Validator 报告为 FAIL/UNKNOWN 时被误判成功。

- 教师路径：`TeacherHarness.propose` 异常处理中构造 `validate_repaired`（`teacher_harness.py`）：先 `public`，再 `validate_exploration(candidate, response_schema, name='teacher_exploration_v012:enabled-tools')`；对 `workspace_action` 再执行 `resolve_candidate`，并检查 `target` 在当前可见节点、`base_revision` 与当前一致、`obligations` 与当前目标一致；对 `bir_body` 检查 visible target 后 `validate('bir_body_v012', candidate)`。这些是原路径校验/下游装配前置条件的重新执行，不弱化，也不替代冻结 `behavior_proto.validator`。修复成功后 `accept_output(outcome['output'], 'repair', repair_summary)` 进入原有探索分支，最终响应含 `repair.verified=True` 与 `training_eligible=False`。

- 示范模型路径：`StatelessRoleInvoker.invoke` 的 `validate_repaired` 原文：

  ```python
  def validate_repaired(value):
      public(value)
      return validate_role_output(role_id, value, projection=request['projection'], limits=self.limits)
  ```

  修复结果仍走原层 `validate_role_output`（包括 projection 目标匹配、L1 hole 检查、L3 路径/行范围等）。通过才构造 `layered_role_message`，`transport='repair'`，`training_eligible=False`，并记 `ACCEPTED` 轨迹；不通过则保持原异常、记 `REJECTED` 轨迹与 repair 摘要。

- 机械适配原文（`data_factory/common/repair_json.py::adapt_mechanical_json` docstring）：

  ```python
  """Return {value, report}; report.semantic_repairs is always False."""
  ```

  允许步骤为 `strip_bom`、`trim_whitespace`、`strip_markdown_fence`、`remove_trailing_commas`（只在字符串外、紧邻 `}`/`]` 的逗号）。不改字段名、值、符号、hole 或类型；语义错误留给原 schema/校验拒绝。

- `RepairQueue` 侧：修复结果通过 `add_candidate` 暂存并记录 `origin='deepseek-flash-paid-verified'` 或 `deepseek-flash-paid-unverified`；`stage` 的结果恒 `submitted=False`；`add_repair_event` 只追加审计事件，不推进 Workspace、不生成独立证据、不把队列项伪造为 `RESOLVED`。`RepairQueue.pending()` 中项仍保留待正式 followup/独立验证的语义。

### 3.2 开关与预算预留口径

- 默认 `configs/repair_teacher_v013.json` 仍为 `enabled=false`、`network_enabled=false`、`paid_provider_enabled=false`、`one_click_enabled=false`、`max_repair_calls=0`、`max_paid_budget=0`、`reservation_per_call=0`、`currency=null`；`DeepSeekFlashRepair.status()` 在无环境/无凭据时报告 `BLOCKED`，不构造 `Client`。
- `effective_config` 原文：

  ```python
  env_name = config.get('one_click_env') or DEFAULT_ONE_CLICK_ENV
  config_click = config.get('one_click_enabled') is True
  env_click = _env_truthy(env_name)
  if config_click or env_click:
      for key in ('enabled', 'network_enabled', 'paid_provider_enabled'):
          config[key] = True
  ```

  一键路径只统一打开三个显式开关，仍必须通过正数预算、币种、shared-ledger caps、provider 环境名存在性检查；不绕过 `reservation_per_call`，不把账本/预留逻辑改成“失败自动重试”。
- 路径：
  1. 配置路径：把 `one_click_enabled` 设为 `true`（或选择随附 `configs/repair_teacher_oneclick_v013.json`）；该 profile 的 20 元/1 元保守预留在配置文件中，不是代码硬编码报价。
  2. 环境变量路径：`DF_REPAIR_CONFIG=configs/repair_teacher_oneclick_v013.json` 选择一键 profile；或在已有正预算配置上设 `DF_REPAIR_ENABLED=1` 一键打开三个显式开关。默认不设这两个变量时仍关闭。
- `status()` 当前返回字段包括 `status`、`reasons`、`enabled`、`network_enabled`、`paid_provider_enabled`、`one_click`、`activation`、`currency`、`max_repair_calls`、`max_paid_budget`、`reservation_per_call`、`reserved_calls`、`reserved_amount`、`remaining_calls`、`remaining_budget`、`ledger_by_kind`、`network_calls`（`network_calls_scope='repair ledger reservations; not confirmed HTTP or billing'`）、`automatic_fallback`、`training_eligible=False`。环境变量只检查名称是否存在，不输出密钥值。
- 中断语义：`stage` 在原 `record_id + ':reservation'` 存在且无 `:result` 时仍抛 `PaidRepairBlocked('repair was reserved/interrupted; inspect evidence, do not automatically resample')`，不自动重采样；Provider 异常同样保留预留且不写 `:result`，重试命中中断阻塞。预算耗尽时先写 `repair-trace:*:result`（`status='BLOCKED'`、`reason='repair-specific paid budget exhausted'`）和队列 `BLOCKED` 事件，再抛 `PaidRepairBlocked`；`RepairBridge` 返回 `BLOCKED, verified=False`。

### 3.3 TRACE、ledger 与 training_eligible

- TRACE：
  - `repair-attempt` raw 记录（`repair_teacher._record_attempt`）：`run_id`、`item_id`、`scope`、`operation_id`、`mode='real'`、`transport`、`provider`、`request_ref`、`request_redacted`、`redactions`、`replay_exact`、`redaction_rules_version`、`training_eligible=False`。
  - `repair-result` raw 记录（`_record_result` / `_record_blocked`）：`status`（`VERIFIED` / `REJECTED` / `BLOCKED` / `PROVIDER_ERROR`）、`verified`、`submitted=False`、`transport`、`response_redacted`、`redactions`、`replay_exact`、`redaction_rules_version`、`adaptation`、`validation`、`candidate_ref`、`output_ref`、`reason`、`training_eligible=False`。阻塞记录没有 response/request 原文，只有原因与引用。
  - `data_factory/trace_capture.py::_EXACT_RECORD_CATEGORIES` 已加入 `"repair-attempt"` / `"repair-result"`，`verify_trace_completeness` 的 `counts` 增加这两个可选计数；`_REQUIRED_COMPLETENESS_CLASSES` 未改，所以不污染原运行完整性口径。
  - 客户端 `Client` 对 `repair_candidate_v013` 使用 `adapt_mechanical_json` 解析后 `redact_payload` 结构化脱敏再 canonical 化，避免在 JSON 字符串上误伤引号；同时把脱敏明细写入 `repair-result.redactions`。`RepairBridge.enqueue_failure` 先脱敏后再写队列 artifact/记录。
- ledger：
  - `data_factory/common/storage.py::Store.__init__` 建表为 `ledger(id INTEGER PRIMARY KEY, endpoint TEXT, cost REAL, kind TEXT NOT NULL DEFAULT 'original')`，旧库缺 `kind` 时 `ALTER TABLE ledger ADD COLUMN kind TEXT NOT NULL DEFAULT 'original'`。
  - `data_factory/common/client.py::Client.request` 每次预留写入 `(digest(endpoint), cost, self.ledger_kind)`；原调用 `Client(...)` 默认 `ledger_kind='original'`；`DeepSeekFlashRepair.stage` 构造修复客户端时传 `ledger_kind='repair'`。
  - `ledger_summary` 与 `status()['ledger_by_kind']` 按 `kind` 汇总；`teacher_live_evidence.summarize_live_store` 也新增 `ledger_by_kind`，原 `ledger_reservations` 保留。
- `training_eligible`：修复候选/事件/结果/信封/轨迹全部显式为 `False`；`TeacherHarness` 修复成功最终响应加 `training_eligible=False`；测试断言 `all(row.get('training_eligible') is False for row in raw)`（注意旧有 `Client` 非修复 raw 记录不在本断言范围；修复任务自己的 raw 记录均显式 `False`）。
- 脱敏：修复请求可见数据、队列 failure/context/candidate、修复响应、TRACE record 均在持久化前经过 `redact_payload`；脱敏扫描异常（`TraceScanError`）时 fail-closed 记录 `BLOCKED`/`REJECTED`，不写入未脱敏原文。测试用 `sk-...`、`Bearer ...`、`api_key=...` 哨兵断言 raw 与 Store 字节面无哨兵残留。

### 3.4 明确边界与未验收项

- 本单没有发任何真实或付费 DeepSeek 请求；真实 Provider 协议兼容性、实际账单/延迟、模型修复质量、一次点击 profile 的 20 元预算实际消耗均**未验收**。测试中的 HTTP 全部为 `httpx.MockTransport`，`transport` 记录为 `http_fixture`；`status()['network_calls']` 只是 repair ledger 预留数，不是已确认 HTTP 或账单。
- 本次未把 `behavior_proto.validator` 改成可自动修语义；对需要原 Validator 回调的调用方，`stage(validate=...)` 接收原校验结果（包括 `gates.enter_behavior` 的 FAIL/UNKNOWN 会判失败），但不修改 Validator、不放宽任何门禁。
- `RepairQueue` 的 `RESOLVED` 仍只由原正式/独立 followup 路径产生；本单的 `VERIFIED` 仅表示“修复结果重新通过原 schema/校验”，不表示 Workspace 提交、独立业务验证或训练准入。
- `RepairBridge` 仅在旧教师 harness 与四层示范 invoker 的模型输出失败路径接线；未改动 `AssemblyPolicy`/`SearchRunner`/Runtime 的正式决策流程，也未改动任何冻结协议/Validator/认证/导出门禁。

## 四、对 BIR/BCS 机制的改动

**结论：无改动。**

- 未修改 `behavior_proto/` 下任何 BIR/BCS/Primitive/Validator 实现、`data_factory/teacher_schema.py`、`schemas/workspace_action_v012.schema.json`、`data_factory/adapters/validator.py` 或冻结目录/协议文件；`git diff --name-only` 不含上述冻结面。
- 教师修复复验调用既有 `validate_exploration`、`validate('bir_body_v012', ...)`、`resolve_candidate`；示范修复复验调用既有 `validate_role_output`；共享机械适配器只处理 JSON 传输格式，不改 BIR/BCS 符号、表达式、hole、类型或语句。
- `training_eligible` 与原 `RepairQueue` 的 `automatic_negative=False` 口径未改；未自动批准任何 Primitive、未改 coverage 口径、未启动正式训练导出。

## 五、验收数据

### 5.1 定向离线 fixture（本单新增测试）

命令：

```text
.venv-df/bin/python -B -m unittest tests.test_repair_wiring -v
```

结果：`Ran 21 tests ... OK`（21/21，退出码 0）。

覆盖点：
- 教师路径：SchemaError 失败→入队→修复→`validate_exploration`/目标前置条件复验通过→最终响应；ClientError(PROTOCOL_ERROR) 失败→修复通过；修复返回错误 target/revision 被原校验拒绝并保留原失败；开关关闭零 Client 调用、零 ledger；TRACE 记录计数与密钥脱敏；入队 evidence 脱敏。
- 四层示范路径：L2 SchemaError 失败→入队→修复→`validate_role_output` 通过并记 ACCEPTED 轨迹；修复仍违反原角色 schema 时记 REJECTED 且不伪造接受；关闭时零 Client 调用。
- 开关：默认配置关闭且 status 如实 BLOCKED；`one_click_enabled` profile READY；`DF_REPAIR_ENABLED` 环境变量 READY；`DF_REPAIR_CONFIG` 选择 profile；关闭时零调用。
- 预算：预算耗尽时第二次调用不新增 HTTP、写 `repair-result(status=BLOCKED)` 并抛/返回 BLOCKED；启用但零预算经 bridge 返回 BLOCKED；中断预留重试仍被阻塞且不重采样。
- ledger：原调用 `original` 与修复调用 `repair` 分列；旧 schema 库迁移为 `original`。
- 机械适配：BOM/空白/围栏/尾逗号可修；语义错误保持并被原 schema 拒绝；`semantic_repairs=False`；Validator 回调返回 `gates.enter_behavior=FAIL` 时不判成功。

### 5.2 定向回归（既有相关测试）

命令：

```text
.venv-df/bin/python -B -m unittest tests.test_repair_wiring tests.test_teacher_preparation_v013 tests.test_layered_harness tests.test_teacher_recursion_fix tests.test_teacher_batch tests.test_trace_capture tests.test_live_teacher_path tests.test_teacher_exploration_v012 -v
```

结果：`Ran 131 tests ... OK`（退出码 0，259.524 秒）。（该组含 21 项新测试与 110 项既有相关回归；`test_teacher_candidate_followup`、`test_p0_engineering_repairs` 等其余相关回归也已由全量双模覆盖并通过。）

### 5.3 全量双模（代码改动后必须）

| 模式 | 命令 | 结果 | 耗时 |
|---|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests` | `Ran 1034 tests in 1011.208s`，`OK (skipped=1)`，退出码 0 | wall 16m51.530s（user 2m25.537s，sys 14.981s） |
| `-O` 模 | `.venv-df/bin/python -O -m unittest discover -s tests` | `Ran 1034 tests in 1028.587s`，`OK (skipped=1)`，退出码 0 | wall 17m9.408s（user 2m28.644s，sys 14.013s） |

双模均完整跑完、退出码 0；唯一 skipped 为既有预期的 DF_T21（`datasets`/`pyarrow` 未安装）。

### 5.4 D1/D2

- `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` → `Ran 6 tests ... OK`（实际发现 6 项，退出码 0，0.823 秒）；该命令本身只发现 6 项，不把它冒充 D1 10 项。
- 显式 D1/D2 定向：`.venv-df/bin/python -B -m unittest tests.test_d1_and_teacher_trials tests.test_d2_pilot -v` → `Ran 16 tests in 18.570s`，`OK`（`test_d1_and_teacher_trials` 10 项 + `test_d2_pilot` 6 项，退出码 0）。
- 冻结审计：按 AGENTS 约定未运行已过期的 `reports/data_factory/semantic-kernel-v03/verify_release.py`；本单 `git diff --name-only -- behavior_proto data_factory/teacher_schema.py data_factory/adapters/validator.py data_factory/scorer.py data_factory/dataset_export.py schemas/workspace_action_v012.schema.json schemas/protocol_body_v012.schema.json schemas/protocol_action_v012.schema.json` 输出为空（冻结面 0 改动、0 违规）；全量双模通过，且未改动任何既有报告文件。

### 5.5 静态与规范检查

- `.venv-df/bin/python -m py_compile`：全部本次改动 Python 文件通过。
- `git diff --check`：无输出（无空白错误）。
- 生产代码 pilot 名称 grep：本次改动文件未引入 `flatten` / `from_iterable`；仅 `repair_queue.py` 原有错误文本 `'repair queue event chain is inconsistent'` 含普通英文单词 chain。
- 未执行 `git add -A` / `git add` / `git commit` / `git push`；未读取密钥值。

## 六、测试改动清单

- **新增**：`tests/test_repair_wiring.py`（21 项离线 fixture 测试）。
- **修改既有测试**：无。
- **跳过测试**：无新增跳过；全量中既有的 DF_T21（`datasets`/`pyarrow` 未安装）保留原预期 skip。
- **放宽断言**：无。所有新增断言坚持原 schema/Validator 结果、零调用、预算/预留与脱敏要求；没有把失败修复结果当成功、没有跳过真实校验。

## 七、待用户/后续决定

- 真实 DeepSeek 调用与 20 元充值预算的实际消耗/账单验收仍待获准后进行；本单只完成接线与离线验证。
- `configs/repair_teacher_oneclick_v013.json` 的 `reservation_per_call=1`、`max_paid_budget=20`、`max_repair_calls=100` 是保守配置，不是已验证报价；若实际 Provider 单价或计费不同，应按配置调整，不应在代码中写死。

## 八、更正记录：第一轮验收 3 处阻断缺陷修复（2026-12-21）

**结论：3 处验收阻断缺陷已就地修复，新增 5 项离线回归测试（`tests/test_repair_wiring.py` 由 21 项增至 26 项）。定向 `tests.test_repair_wiring` 常模与 `-O` 模均 26/26 通过；本轮未发任何真实/付费请求，未修改冻结 BIR/BCS/Primitive/Validator，`training_eligible` 仍恒为 `False`，开关默认关闭时仍零 Client/HTTP 调用。本轮改动仅落在 `allowed.txt` 已列文件内，未执行 `git add` / `git commit` / `git push`。**

### 8.1 缺陷 1：共享/全局预算耗尽曾返回 `PROVIDER_ERROR`

- **原问题**：`data_factory/repair_teacher.py::DeepSeekFlashRepair.stage` 在 `Client` 的共享/全局预算耗尽时把 TRACE 记为 `BLOCKED`，但随后直接 `raise` 原始 `ClientError`；`data_factory/repair_wiring.py::RepairBridge.maybe_repair` 只把 `PaidRepairBlocked` 映射为 `BLOCKED`，其余异常落入 `PROVIDER_ERROR`，造成 TRACE 与返回状态不一致。
- **修法**：`stage` 的 Provider 调用异常分支区分预算阻断与真实 Provider 异常：
  - `call budget exhausted` / `paid budget exhausted`：TRACE 记 `BLOCKED`（`reason` 保留预算原因），并改抛 `PaidRepairBlocked`；`RepairBridge.maybe_repair` 返回 `status='BLOCKED'`、`verified=False`。
  - 网络超时、连接失败、HTTP/协议错误等非预算异常：TRACE 仍记 `PROVIDER_ERROR` 并原样上抛，`RepairBridge` 仍返回 `status='PROVIDER_ERROR'`；两类状态不再混同。
  - 保留既有预留与“不自动重采样”语义，未取消任何预算检查。
- **新增回归**：
  - `tests.test_repair_wiring.RepairBudgetAndLedgerCases.test_shared_global_budget_exhaustion_returns_blocked_with_zero_http`：预置 1 条 `original` ledger，配置 `global_max_total_calls=1`、`max_repair_calls=2`，经 `RepairBridge.maybe_repair` 断言 `status='BLOCKED'`、`verified=False`、`training_eligible=False`、零 HTTP 调用、TRACE 最后一条为 `BLOCKED` / `reason='call budget exhausted'`。
  - `tests.test_repair_wiring.RepairBudgetAndLedgerCases.test_provider_transport_failure_remains_provider_error`：离线 `httpx.MockTransport` 抛连接失败，断言经桥接返回 `PROVIDER_ERROR` 且 TRACE 一致，确保预算阻断未吞并真实 Provider 错误。

### 8.2 缺陷 2：教师路径修复接受与既有 `:protocol-pass` 不可变记录冲突

- **原问题**：`data_factory/teacher_harness.py::TeacherHarness.accept_output` 在 `resolve_candidate` / `actions.submit` 之前写入 `attempt_id + ':protocol-pass'`。当原输出通过 schema 但 `actions.submit` 因过期 `base_revision` 抛 `ConstraintError` 时，该记录已存在；修复成功再次进入 `accept_output` 复用同一记录 ID 但 `mode='repair'`、负载不同，触发 `Store.append` 的 `conflicting immutable record ID`，修复结果变为 `NOT_ACCEPTED` 并最终仍抛 `ProposalError`。
- **修法**：保留 `Store.append` 的不可变性与原校验逻辑，修复轮次使用可区分的不可变记录 ID `attempt_id + ':repair-protocol-pass'`；原首轮仍写 `attempt_id + ':protocol-pass'`。修复输出仍须先通过原 `validate_exploration`、`resolve_candidate` 及目标/revision/obligations 校验，再进入原探索动作分支并真正 finalize。
- **新增回归**：`tests.test_repair_wiring.TeacherRepairWiringCases.test_stale_implement_repair_finalizes_without_protocol_pass_record_conflict`：首轮输出 schema 合法但 `base_revision` 过期的 `IMPLEMENT` primitives plan，在 protocol-pass 之后由 `actions.submit` 抛 `ConstraintError`；MockTransport 修复返回当前 revision 的合法最终动作，断言 `transport='repair'`、`repair.verified=True`、最终动作成功 finalize、`training_eligible=False`、两次 `teacher-protocol-pass` 使用两个不同不可变 ID，且 `teacher-model-error.recovered=True`、无 `NOT_ACCEPTED`。

### 8.3 缺陷 3：`_validator_failed` 误拒合法 UNKNOWN gap 角色消息

- **原问题**：`data_factory/repair_teacher.py::_validator_failed` 把所有含 `status in {'REJECTED','FAIL','FAILED','BLOCKED','UNKNOWN'}` 的字典一律视为校验失败；但 `data_factory/layered_harness.py::validate_role_output` 返回的是已校验的角色消息本身，而非校验报告，合法 `l2_need_context` 的顶层 `status='UNKNOWN'` 因此被误判为 `REJECTED`。
- **修法**：
  - `_validator_failed(outcome, validated_message=None)` 明确区分返回形态：`False`、`verified is False`、`gates.enter_behavior in {'FAIL','UNKNOWN'}` 仍无条件判失败；若回调返回的是与已校验输出相同的消息本身（`outcome == validated_message`），则其自身 `status` 不当作校验报告；
  - 新增 `_is_validated_role_message`，仅对具备完整 schema 形态的 role gap（`l2_need_context` / `l3_need_context` 的 `status in {'UNKNOWN','NEED_CONTEXT'}` 且含 `target`/`gap.category`/`gap.description`）或 L0 final delivery（含 `target`/`summary`/`result` 且 `status in {'DELIVERED','PARTIAL','BLOCKED'}`）豁免状态误判；
  - 真正的 `{'status':'REJECTED'}` / `{'status':'FAIL'}` 等校验报告仍被拒绝，原 schema 与 `validate_role_output` 校验未放宽；`layered_harness.py` 的 `validate_repaired` 仍继续调用原 `validate_role_output`。
- **新增回归**：
  - `tests.test_repair_wiring.LayeredRepairWiringCases.test_demo_repair_accepts_valid_unknown_gap_output`：修复输出合法 `l2_need_context`（`status='UNKNOWN'`），经真实 `validate_role_output` 与原 `StatelessRoleInvoker.invoke` 全路径返回 `transport='repair'`、`repair.status='VERIFIED'`、角色消息内容为 gap、轨迹 `ACCEPTED`。
  - `tests.test_repair_wiring.RepairBudgetAndLedgerCases.test_rejected_and_fail_validation_reports_still_reject_repair`：分别返回 `{'status':'REJECTED'}` 与 `{'status':'FAIL'}` 校验报告，均断言 `verified=False`、`status='REJECTED'`、错误 stage 为 `repair.validation`。

### 8.4 本轮实际验收数据

| 检查 | 命令 | 结果 |
|---|---|---|
| 定向常模 | `.venv-df/bin/python -B -m unittest tests.test_repair_wiring -v` | `Ran 26 tests in 43.766s`，`OK`，退出码 0 |
| 定向 `-O` 模 | `.venv-df/bin/python -O -B -m unittest tests.test_repair_wiring -v` | `Ran 26 tests in 43.745s`，`OK`，退出码 0 |
| 语法检查 | `.venv-df/bin/python -m py_compile data_factory/repair_teacher.py data_factory/teacher_harness.py tests/test_repair_wiring.py` | 通过 |
| 空白检查 | `git diff --check` | 无输出 |

- 新增回归测试数：5（`tests/test_repair_wiring.py` 21 → 26）；未修改既有测试、未新增跳过、未放宽任何断言。
- 本轮按要求仅重跑定向 `tests.test_repair_wiring` 双模；未在本轮重跑全量套件与 D1/D2（第五节记录的是上一轮数据，不冒充本轮复验结果）。
- 本轮代码改动文件仅 `data_factory/repair_teacher.py`、`data_factory/teacher_harness.py`，加测试 `tests/test_repair_wiring.py` 与本报告；均在 `allowed.txt` 内。
- 对 BIR/BCS 机制改动：**无**。未修改 `behavior_proto/`、冻结 schema、Primitive、Validator、coverage 口径或正式导出门禁。
