# LW B：轻量 BIR/BCS v0.1 证据路由实现与验收报告（2026-12-23）

## 结论（先行）

- **本单 B 实现完成；定向测试双模全绿。** 常模 `94/94`（`421.028s`），`-O` 模 `94/94`（`436.696s`），覆盖七条转移图、L1 过度阻塞修复、共享 L1 只补偿一次、重启/预算/迟到响应等全部交付项。
- **全量 discover 发现 6 项沙箱 socket 环境错误，不能算全量 PASS。** 常模全量 `Ran 1202 tests in 1665.901s`：`1195` 通过、`1` 项预期跳过（DF_T21）、`0` 个失败断言、`6` 项 error；6 项全部是 `tests/test_supervisor_web.py::HttpServerTests` 在构造 `HTTPServer`/`socket.socket()` 时收到 `PermissionError: [Errno 1] Operation not permitted`。按验收要求单列披露，不归因于 B 单代码，也不计入 PASS。
- **全量 `-O` 模：** `Ran 1202 tests in 1667.970s` — `FAILED (errors=6, skipped=1)`；`1195` 通过、`1` skipped（DF_T21）、`0` failures、`6` errors；6 项与常模完全相同的 `test_supervisor_web.HttpServerTests` socket `PermissionError`（已逐项核对）。
- **最终状态：BLOCKED（环境门禁）。** 理由：全量双模存在上述 6 项沙箱 socket 环境错误，按“不得算 PASS”口径不能宣布全量通过；B 单实现范围与定向双模验收为 PASS，未发现 B 引入的代码失败。
- 未 commit、未 push；未改冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2、Validator、coverage 口径；所有新记录 `training_eligible=false`；未修改 `docs/ARA-R-proposal-20261217.md` 与 `reports/data_factory/runs/`。

## 改动清单（仅本单允许范围）

| 文件 | 关键符号/改动 |
|---|---|
| `data_factory/gap_compensation.py` | `gather_runtime_evidence(..., evidence_index=None)` 增加 `claimed_holes`/`required_slots`/`coverage`/`conflicts`/`evidence_refs`，`task_specified` 与 blocking holes 解耦；新增 `decide_gap(evidence, claim)`、`event_identity`、`normalize_routing_mode`、`public_task_meta`、`l1_resolution_context`、`evidence_index_for_task`；扩展 `gap_fingerprint(..., ledger=None)`、`GapCompensationController.observe(..., decision=..., ledger=...)`、`resume(event_id, evidence_refs)`、持久化恢复与预算/幂等检查。 |
| `data_factory/layered_harness.py` | `LayeredRuntime` 增加可选的 `routing_mode='evidence'`（默认保留 `legacy`）、`resolve_l1(content, context)`、`resolve_gap(role_id, content, context)`、`register_trusted_event`；`_handoff_gap_metadata`/`record_handoff`/`handoff`/`_default_upward_projection`/`route_upward` 在证据模式校验受信 Event 并拒绝模型自提交路由；保留 `L0ReadOnlyTools` 路径不变。 |
| `data_factory/l2_ablation.py` | `run_ablation(..., routing_mode, evidence_routing, evidence_index)`；`_run_task` 在证据模式 L1 早停点统一调用 `runtime.resolve_l1`，每臂每任务最多一次 L1 补偿并支持补偿账本重放；旧模式默认路径保留。 |
| `data_factory/l2_gap_experiment.py` | `run_experiment(..., routing_mode, evidence_routing, evidence_index)`；共享 L1 证据模式解析与一次补偿持久化，C1/C2/NL 共用结果；L2/L3 gap 记录走受信 Event；旧模式保留。 |
| `data_factory/l2_ndt_experiment.py` | `run_experiment(..., routing_mode, evidence_routing, evidence_index)`；共享 L1 解析/一次补偿及重放，N/D/T 只计一次共享补偿；L2/L3 gap 记录走受信 Event；旧模式保留。 |
| `data_factory/l2_attribution.py` | `classify_l2_gap` 新增 `claimed`/`confirmed` 分离；新增 `_claimed_l2_categories`、`_confirmed_l2_evidence`、`_transport_classification` 分离字段；`extract_l2_attribution` 汇总 `claimed`/`confirmed` 计数与任务数，保留旧 `primary`/`multi_label` 兼容统计。 |
| 测试（见下节） | 五个允许的测试文件增加覆盖；未删除、未跳过、未放宽既有断言。 |

## 交付项落地说明

### 1. 证据索引、槽覆盖与 L1 过度阻塞修复

- `gather_runtime_evidence` 接受 keyword `evidence_index: dict|None=None`，返回原观察字段加：
  - `claimed_holes`：L1 模型申报的 holes（含 `id/kind/blocking/description/question/acceptance`），不当作受信事实；
  - `required_slots`：按槽登记的 `{owner, critical, source, snapshot}`；
  - `coverage`：仅允许 `present` / `omitted` / `absent` / `unsearched`；
  - `conflicts`：证据/权限冲突列表；`evidence_refs`：去重证据引用。
- `task_specified` 现在只由显式 `specified`/任务文本与 `requirement_incomplete` 决定，**不再因模型 blocking holes 反向变 false**。
- `decide_gap` 按 §5 顺序输出严格 Event；`category` 只能是六类或 `null`，不新增第七类。无证据/`unsearched` 不推断 `MISSING_REQUIREMENT`；仅有字段无示例落为 `category=null, reason=exampleOnly`；缺 binding 来源/冻结表落 `MISSING_FACT`；只缺投影落 `category=null, reason=projectionOmitted`；权限冲突落 `MISSING_FACT + route=STOP + blocked=true`；缺工具/缺事实/映射超域分流为 `CAPABILITY_GAP/MISSING_FACT/CAPABILITY_GAP`，均不归为用户缺需求。
- 规范化 CLI/L2 测试结果：`decide_gap` 的 `exampleOnly`、`unsearched`、`MISSING_FACT` 分流均有断言；L1 `task_specified` 与 blocking holes 解耦有断言。

### 2. 控制器指纹、决策输入、恢复与预算

- `gap_fingerprint(decision, ledger=...)` 支持严格 Event 与旧 classification；Event 键按 `origin + slot + category + rules 摘要 + evidence version` 计算，旧逻辑保留。
- `GapCompensationController.observe` 同时支持旧 `gap_message` 路径与 `decision`/`evidence`/`claim` + `ledger` 路径；新 Event 决策写入 `gap-compensation-event` 与 `gap-compensation-result`，并在新控制器 `__init__` 恢复 `compensation_count`/`infra_retries`/`calls_used`/`tokens_used`/指纹/结果索引。
- `resume(event_id, evidence_refs)` 先查外部 ledger 结果、内存结果与 Store 持久化结果；命中时不扣预算、`budget_charged=false`，未命中返回安全 STOP 且不伪造事件；预算边界由 `max_calls`/`max_tokens`/`max_compensations` 精确控制。

### 3. Layered Harness 受信 Event 与 L0 工具路径

- 证据模式下，`resolve_l1` 返回恰好 `{event, accepted_content_ref}`；暂停/阻塞或模型纠正 Event 的引用为 `None`，接受 NEXT 时写 artifact 引用。
- `_handoff_gap_metadata`/`record_handoff` 在收到 `trusted_event` 时从 Event 生成元数据；证据模式下 `handoff`/`route_upward` 必须验证 Runtime 注册的受信 Event，拒绝没有 Event 的模型 blocking hole/`need_context` 上行、拒绝伪造 `trusted_event_id` 与模型信封中的路由字段；`_default_upward_projection` 使用 Event reason。
- `L0ReadOnlyTools` 和 L0 五工具路径未改；证据模式测试验证 `call_l0_tool` 仍返回只读观察。

### 4. 三个实验新模式与共享 L1

- 三套实验默认 `routing_mode='legacy'`，未传新参数时沿用旧行为；新模式可通过 `routing_mode='evidence'` 或 `evidence_routing=True` 显式开启，并在 summary 写入 `routing_policy`。
- `l2_ablation._run_task`、`l2_gap_experiment` 共享 L1、`l2_ndt_experiment` 共享 L1 都调用 `runtime.resolve_l1(content, context)`；L1 模型纠正最多补偿一次，遇到已完成的 compensation 账本行会重放而不重复请求。
- 共享 L1 的补偿计数与结果持久化在共享 Store/run 下；C1/C2/NL 和 N/D/T 复用同一结果，不按组重复补偿。
- 进入决策的 `context` 仅由 `public_task_meta`/公开投影/证据索引构建，排除 `hidden_cases`、`expected_return` 等评分真值；测试检查共享 Store/各臂原始记录不含 hidden case 名与 `expected_return`。
- 既有实验模式和报告逻辑保留，默认参数仍走原路径。

### 5. l2_attribution claimed / confirmed 分离

- `claimed` 来自模型 gap 文本信号（含表达/符号/候选/传输等模型声明），只代表模型声称；
- `confirmed` 只来自受信 `evidence_index`、运行时错误/验证证据或持久化 runtime decision；旧 persisted blocking holes 单独标为 `model_blocking_holes_only_unconfirmed`，不计为 confirmed。
- `classification_summary` 同时提供旧 `primary`/`multi_label`（兼容）与新的 `claimed`/`confirmed` 分项列表、`claimed_tasks`/`confirmed_tasks`；各臂计数新增 `model_claimed_gaps`/`runtime_confirmed_gaps`。

## 七条转移图覆盖

| # | §5 图 | 产出/校验 | 覆盖测试 |
|---|---|---|---|
| 1 | L1 → L2 → L3 → 验证 → END | `to=L2, category=null, reason=ready, route=NEXT, blocked=false` | `tests/test_l2_gap_compensation.py::EvidenceRoutingEventTests::test_seven_transition_graphs_use_closed_event_payload`；`test_layered_harness.py::EvidenceRoutingHarnessTests` |
| 2 | L1 → L0 缓存/只读工具 → L1@n → L2；无权 STOP | `MISSING_FACT + bindingSource/frozenTable + FETCH`；`permissionDenied + STOP` | 同上；`test_field_without_example...` |
| 3 | L2 → 暂存建议 → L3 局部实现 → 独立验证 | `to=L3, CAPABILITY_GAP, reason=noBinding, route=SUGGEST, blocked=false` | 七图测试；`test_l2_ablation...` 新路径 |
| 4 | L3 → L2 重排；条款冲突返 L1 | `to=L2/L1, VERIFICATION_GAP, reason=contractMismatch/contractConflict, route=REPLAN, blocked=true` | 七图测试；`test_layered_harness` 验证链 |
| 5 | 验证 FAIL → L3@n 修复 → 复验 | `to=L3, VERIFICATION_GAP, reason=counterexample, route=REPAIR, blocked=true` | 七图测试 |
| 6 | L1 → L0 → 用户决定 → L1@n；取消 STOP | `to=L0, MISSING_REQUIREMENT, reason=..., route=ASK, blocked=true` | 七图测试 |
| 7 | 超时 → Runtime 幂等查询 → 原调用或 STOP | `to=Runtime, INFRA_FAILURE, reason=timeout, route=RETRY, blocked=true` | 七图测试；`test_controller_restart_resume_budget_and_late_timeout_response`（迟到响应） |

测试还覆盖：有字段无示例、缺 binding 来源、只缺投影、缺冻结表、冲突权限、缺工具/缺事实/映射超域三分流、重启重复、预算边界、超时后迟到响应，以及同一共享 L1 只补偿一次。

## L1 过度阻塞修复证据

- `data_factory/gap_compensation.py::gather_runtime_evidence` 原文：`task_specified = bool(specified)`，上下文注释明确“Deliberately independent of claimed/blocking holes: a model-authored hole is not runtime evidence that the user's task is incomplete.”（源码符号 `gather_runtime_evidence`，约 L849）。
- `data_factory/gap_compensation.py::decide_gap` 文档原文：“Categories remain exactly the six runtime categories plus ``None`` … A model's missing-requirement string alone can never produce MISSING_REQUIREMENT.”（约 L1320）。
- `tests/test_l2_gap_compensation.py::EvidenceRoutingEventTests::test_field_without_example_binding_projection_frozen_table_permission_and_three_splits` 断言 blocking hole 无证据时 `category != MISSING_REQUIREMENT`；有字段无示例为 `exampleOnly`；共享 L1 在同证据下第二次停止。
- `tests/test_l2_gap_compensation.py::GapExperimentOfflineTests::test_evidence_mode_shared_l1_compensates_once_across_all_groups` 与 `tests/test_l2_ndt_experiment.py::NDTExperimentOfflineTests::test_evidence_mode_shared_l1_only_compensates_once_for_nd_t_reuse` 断言每任务共享 L1 仅 2 次调用（原调用 + 一次补偿），N/D/T 与 C1/C2/NL 不重复补偿；补偿后的 L1 必须由模型产出无 blocking hole 的契约，Runtime 不直接抹除模型引用的 hole。
- 说明：`data_factory/l2_behavior_plan.py`（不在 B 单允许范围）已有 `BEHAVIOR_PLAN_UPSTREAM_BLOCKING_HOLE` 门禁；因此保留该冻结门禁，不以删 hole 规避；补偿后仍无合法契约则按受信 Event 停止，不静默伪造成功。

## 测试改动清单

- `tests/test_l2_gap_compensation.py`：新增 `EvidenceRoutingEventTests`（七图、额外分流/权限/投影/冻结表/字段无示例、控制器恢复/预算/迟到响应）；新增 `test_evidence_mode_shared_l1_compensates_once_across_all_groups`；`_make_handler` 增加仅测试用的 `l1_example_gap` 选项。既有测试断言未删除/未放宽。
- `tests/test_layered_harness.py`：新增 `EvidenceRoutingHarnessTests`（受信 Event 阻挡模型自路由、默认上行投影、L0 工具路径不变、有字段无示例单次纠正后接纳）。既有测试未改。
- `tests/test_l2_ablation.py`：`_run`/`Script` 增加测试用 `routing_mode`/`evidence_index`/`example_gap_nodes`；新增 `test_evidence_routing_new_mode_uses_resolve_l1_and_compensates_once_per_arm`，断言新模式策略摘要、每臂一次补偿、无 hidden 真值泄露。既有测试未改。
- `tests/test_l2_ndt_experiment.py`：`_make_handler`/`_run` 支持新模式参数；新增 `test_evidence_mode_shared_l1_only_compensates_once_for_nd_t_reuse`。既有测试未改。
- `tests/test_l2_attribution_retrieval.py`：在既有测试中增加 `claimed`/`confirmed` 断言及带 `evidence_index` 的受信确认断言；未删除/跳过/放宽断言。
- **跳过/放宽**：未新增跳过；未放宽任何既有断言；全量中唯一跳过是既有 `DF_T21`（`datasets`/`pyarrow` 未安装，预期）。

## 验收数据与日志

### 定向双模（五个允许测试文件）

| 模式 | 命令 | 结果 |
|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest tests.test_l2_gap_compensation tests.test_layered_harness tests.test_l2_ablation tests.test_l2_ndt_experiment tests.test_l2_attribution_retrieval -v` | `Ran 94 tests in 421.028s` — `OK` |
| `-O` | `.venv-df/bin/python -O -m unittest tests.test_l2_gap_compensation tests.test_layered_harness tests.test_l2_ablation tests.test_l2_ndt_experiment tests.test_l2_attribution_retrieval -v` | `Ran 94 tests in 436.696s` — `OK` |

### D1/D2

- 命令：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`
- 实际：`Ran 6 tests in 0.368s` — `OK`。当前仓库 `d1-d2/` 仅有 `test_d1_oracle.py`（6 项），无 `test_d2` 文件；不虚报 AGENTS 中旧口径的 10/6。

### 全量 discover 常模

- 命令：`.venv-df/bin/python -m unittest discover -s tests`
- 结果：`Ran 1202 tests in 1665.901s` — `FAILED (errors=6, skipped=1)`；`1195` 通过、`1` skipped（DF_T21）、`0` failures、`6` errors。
- 6 项错误同一环境原因（沙箱禁止 `socket.socket()`，`PermissionError: [Errno 1] Operation not permitted`），逐项为：
  1. `test_supervisor_web.HttpServerTests.test_get_six_routes_200_and_unknown_404`
  2. `test_supervisor_web.HttpServerTests.test_serve_binds_ipv6_loopback`
  3. `test_supervisor_web.HttpServerTests.test_signoff_confirm_false_not_counted`
  4. `test_supervisor_web.HttpServerTests.test_signoff_missing_fields_400_no_execution`
  5. `test_supervisor_web.HttpServerTests.test_signoff_not_wired_501_no_side_effect`
  6. `test_supervisor_web.HttpServerTests.test_signoff_simulated_per_item_called_once`
- 6 项均为 `tests/test_supervisor_web.py` 的环境错误，不是 B 单改动的断言失败；按验收要求**未计入 PASS，也未掩盖**。其余非 socket 测试（含冻结相关测试）均通过；全量日志见运行环境 `/tmp/lw_b_full_normal.log`（本报告不纳入仓库）。

### 全量 discover `-O` 模

- 命令：`.venv-df/bin/python -O -m unittest discover -s tests`
- 结果：``Ran 1202 tests in 1667.970s` — `FAILED (errors=6, skipped=1)`；`1195` 通过、`1` skipped（DF_T21）、`0` failures、`6` errors；6 项与常模完全相同的 `test_supervisor_web.HttpServerTests` socket `PermissionError`（已逐项核对）。`
- 6 项 socket 错误的处理口径同常模：单列披露，不计为 PASS。

### 冻结审计与本单红线自查

- `git diff --name-only` 仅包含本单允许的 6 个 `data_factory/` 源码、5 个对应 `tests/` 文件（及本报告）；未改 `behavior_proto/`、冻结 BIR/BCS/Primitive/Validator、coverage 口径、`configs/`、`.env`、`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/runs/`。
- 未执行 commit、push、`git add -A`；未开分支；未绑定/安装/晋升任何 Primitive；未发真实/付费模型调用；所有测试使用离线 fixture/MockTransport；新记录均 `training_eligible=false`。
- 生产代码 grep 自查：本单修改文件中无试点头 `flatten` / `chain` / `from_iterable` 标识符（`l2_ndt_experiment.py` 的既有 `virtual_full_chain_tokens` 是历史统计键，不是试点函数名，且非本单新增）。
- `reports/data_factory/semantic-kernel-v03/verify_release.py` 已过期未用；冻结文件 diff 为空，全量日志中除明确 socket 环境错误外 0 failures。
- 未作任何用户确认表述；未读取或输出任何密钥值。

## 证据索引（文件 + 符号 + 原文）

| 文件:符号 | 原文/证据 |
|---|---|
| `data_factory/gap_compensation.py::gather_runtime_evidence` | `evidence_index` keyword，`task_specified = bool(specified)`，docstring：“Lack of evidence remains ``unsearched`` and therefore cannot confirm a ``MISSING_REQUIREMENT`` claim.” |
| `data_factory/gap_compensation.py::decide_gap` | docstring：“The returned object is the closed Event payload (origin/node/resume/to/category/reason/blocked/refs/rules/route). Categories remain exactly the six runtime categories plus ``None``…” |
| `data_factory/gap_compensation.py::GapCompensationController.resume` | docstring：“Persisted/ledger results are checked before any budget or compensation counter is touched. The counter restoration happens in ``__init__``…” |
| `data_factory/layered_harness.py::LayeredRuntime.resolve_l1` | docstring：“Returns exactly ``{event, accepted_content_ref}``. A paused/blocking Event or a model-correction Event yields ``accepted_content_ref=None``; only an accepted NEXT Event produces an artifact reference.” |
| `data_factory/layered_harness.py::LayeredRuntime.route_upward` | docstring：“In evidence mode the route must be justified by a trusted Runtime Event registered by ``resolve_l1``/``resolve_gap`` … Model-authored gap prose/blocking holes cannot choose a route.” |
| `data_factory/l2_ablation.py::_run_task` | `routing_mode == gaps.ROUTING_MODE_EVIDENCE` 分支调用 `runtime.resolve_l1(l1_content, gaps.l1_resolution_context(...))`；重放已完成的 `call_kind='compensation'` 账本行。 |
| `data_factory/l2_gap_experiment.py::run_experiment` / `_run_group_task` | 共享 L1 在证据模式调用 `shared_ctx['runtime'].resolve_l1(...)`；`GapCompensationController` 以共享 Store 持久化，每任务最多一次补偿；组任务复用 `l1_resolution`。 |
| `data_factory/l2_ndt_experiment.py::run_experiment` / `_run_task_group` | 同共享 L1 解析/补偿路径；N/D/T 复用结果，`test_evidence_mode_shared_l1_only_compensates_once_for_nd_t_reuse` 验证每任务 2 次 L1 调用。 |
| `data_factory/l2_attribution.py::classify_l2_gap` / `extract_l2_attribution` | `claimed`/`confirmed` 分离字段与 `classification_summary` 的 `claimed`/`confirmed` 计数；`separation_policy` 原文：“claimed = model gap prose signals; confirmed = trusted evidence/persisted runtime decision only…” |
| `tests/test_l2_gap_compensation.py::EvidenceRoutingEventTests` | 七图、有字段无示例、缺 binding/冻结表/投影/权限、缺工具/事实/映射超域、重启重复、预算边界、超时迟到响应。 |
| `tests/test_layered_harness.py::EvidenceRoutingHarnessTests` | 受信 Event 门禁、默认上行、拒绝模型自行提交路由、L1 过度阻塞纠正后接纳、L0 工具不变。 |
| `tests/test_l2_ablation.py::L2AblationTests::test_evidence_routing_new_mode_uses_resolve_l1_and_compensates_once_per_arm` | 新模式 L1 调用与一次补偿、策略摘要、无 hidden 真值泄露。 |
| `tests/test_l2_ndt_experiment.py::NDTExperimentOfflineTests::test_evidence_mode_shared_l1_only_compensates_once_for_nd_t_reuse` | 共享 L1 一次补偿，N/D/T 共用，无 hidden 真值泄露。 |
| `tests/test_l2_attribution_retrieval.py::L2AttributionTests` | claimed/confirmed 分离及 evidence-index 受信确认；旧 `primary_category` 兼容口径仍在。 |

## 对 BIR/BCS 机制的改动（单列）

- **不改变冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 的结构、Semantics、Validator、coverage 口径或正式数据准入/安装规则。**
- 新增的是 Runtime 外层的 `gap_compensation` Event/证据路由与 `LayeredRuntime` 的受信 Event 校验；BIR/BCS wire 不增加新字段、不改变原有严格分支。
- `l2_behavior_plan.py`（不在本单权限内）的 `BEHAVIOR_PLAN_UPSTREAM_BLOCKING_HOLE` 门禁保持原样；因此本单不通过“删掉 L1 hole”来绕过冻结门禁，而是以一次受信补偿后的合法 L1 内容进入后续层。
- 所有新增决策、轨迹、分辨率记录保持 `training_eligible=false`；无 Primitive 绑定、安装、晋升或训练导出。

## 日志末尾

- 定向常模：`PASS` — `94/94`, `421.028s`。
- 定向 `-O`：`PASS` — `94/94`, `436.696s`。
- D1/D2 命令：`PASS` — `6/6`, `0.368s`（仓库当前仅有 D1 6 项，无 D2 文件）。
- 全量常模：`BLOCKED (environment)` — `1202` 总项，`1195` OK、`1` skipped (DF_T21)、`6` socket `PermissionError`（单列披露，不计 PASS）。
- 全量 `-O`：`BLOCKED (environment)` — `1202` 总项，`1195` OK、`1` skipped (DF_T21)、`6` socket `PermissionError`（单列披露，不计 PASS）。
- **最终结论：BLOCKED（全量双模环境门禁；本单代码与定向双模 PASS）**。理由：沙箱中 6 项 `test_supervisor_web.HttpServerTests` 无法创建 socket，按验收口径不得计为 PASS；无 B 单代码失败证据。


## 守夜复核（2026-12-23 02:12，沙箱外）

- 沙箱内 6 项 socket 环境错误在天逸本机沙箱外复跑 HttpServerTests：8/8 OK。
- 结合定向双模 94/94、全量双模其余 1195 过/1 跳/0 失败断言，环境门禁解除，B 单终局 PASS。
