# TRACE 持久化、Token 账本与修复四路分流实现/验收报告（df-trace-persist-ledger）

- 日期：2026-12-21
- 工单：`df-trace-persist-ledger`
- 结论先行：**本单离线实现与定向验收 PASS；全量双模在本沙箱内被本机 socket 权限阻塞，未能取得 1086/1086 全绿，整体不能标成全绿 PASS。**
- 说明：全程未发真实/付费模型调用；未修改 `configs/.env`；未写入任何密钥值；未提交、未推送；未触碰 `docs/ARA-R-proposal-20261217.md`。

## 结论

| 验收项 | 结论 | 依据 |
| --- | --- | --- |
| 1. 持久化 TRACE / Store 重开 / 跨进程 / 按 run_id 续跑 | PASS | `tests/test_trace_persist_ledger.py` 跨进程与续跑测试通过；`run_contrast` 无临时 Store 兜底 |
| 2. Token 成本账本（响应 usage 优先、缺失估算标记、聚合） | PASS | 账本记录 provider/model/layer/task/run_id/tokens/时间/状态；`aggregate(run_id)` 分层/分模型小计测试通过 |
| 3. 修复四路分流（格式/业务/UNKNOWN/环境） | PASS | 四路 fixture 路由测试与 TRACE 原始/修复区分测试通过 |
| 4. 示范模型默认 UNIVERSITY_* / qwen3.8-27b，DeepSeek 仅修复/兜底 | PASS | 代码/配置默认值、provider 状态与 CLI/request fixture 测试通过 |
| 定向新增测试 | PASS | `Ran 11 tests in 19.078s`，`OK` |
| D1/D2 命令 | PASS | `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`：`Ran 6 tests in 0.409s`，`OK`（实数见下） |
| 全量常模 | **FAIL（环境阻塞）** | `Ran 1086 tests in 1308.277s`，`errors=6`，`skipped=1`；6 项全部是 `test_supervisor_web` 本机 socket 绑定 `PermissionError [Errno 1]` |
| 全量 -O | **FAIL（环境阻塞）** | `Ran 1086 tests in 1364.579s`，`errors=6`，`skipped=1`；与常模完全相同的 6 项 socket 错误 |
| 冻结检查 | PASS（相关测试无失败） | 未改 `behavior_proto/`、`teacher_schema.py`、`schemas/`、`docs/` 或冻结报告；全量运行无冻结相关失败；`training_eligible=false` 保持 |

> 卡点原文：全量套件 6 个错误均在 `tests/test_supervisor_web.py::HttpServerTests` 调用 `socket.socket(...)` 时发生
> `PermissionError: [Errno 1] Operation not permitted`，尚未进入任何业务代码。独立复现 `socket.socket(); s.bind(('127.0.0.1', 0))`
> 同样得到 `PermissionError [Errno 1]`，确认是当前沙箱禁止本机 AF_INET socket，不是本单代码或断言失败。
> 按 AGENTS “全量双模都绿才算做完”，本报告不把这两次全量运行写成 PASS；需在允许本机回环端口的真机环境重跑。

## 改动清单

### 新增

- `data_factory/trace_ledger.py`
  - `TraceLedger`：SQLite `trace_calls` 账本表 + `Store.raw` 不可变 `trace-ledger-call` 记录，支持 `claim`/`abandon`/`finish`/`get`/`aggregate`/`budget_counts`/`record_route`/`route_summary`。
  - `normalize_token_usage`：优先采用响应 `usage`（`prompt_tokens`/`completion_tokens`/`total_tokens`，兼容 input/output 别名）；缺失字段用 UTF-8 字节数/4 上取整估算并写入 `estimated`、`token_source`、`estimated_fields`。
  - `classify_failure`：四类闭合分类 `SCHEMA_FORMAT` / `BUSINESS_SEMANTIC` / `UNKNOWN_INSUFFICIENT_INFO` / `ENVIRONMENT_INFRASTRUCTURE`，映射到 `REPAIR_FORMAT` / `REPAIR_BUSINESS` / `UPWARD_NO_REPAIR` / `ENVIRONMENT_REPORT_ONLY`。
- `tests/test_trace_persist_ledger.py`：11 项离线 fixture 验收（详见“测试改动清单”）。

### 修改（生产代码）

- `data_factory/layered_harness.py`
  - `LayeredRuntime` 新增 `store_path`、`run_id`、`ledger` 参数；显式传入持久化 Store 路径时会创建持久化 `Store`，不再强制调用方临时构造。
  - `StatelessRoleInvoker.invoke` 在发请求前读取 `TraceLedger` 幂等键；命中的已完成调用从 `raw_ref` 重放，不消耗调用预算、不发 HTTP；`IN_FLIGHT` 拒绝重复发；`CallCapReached` 仅放弃未发出的占位，不记成完成调用。
  - `LayeredTrajectory` 持久化增加幂等保护（相同 record ID/相同载荷只加载、不重复写；载荷冲突拒绝），轨迹记录带 `run_id`/`attempt`/`call_kind`。
  - 成功、schema 失败、业务失败、UNKNOWN gap、基础设施失败均写失败路由 TRACE；业务/环境路径不调用模型修复。
- `data_factory/layered_contrast.py`
  - 示范 provider 改为学校 `UNIVERSITY_*`（`UniversityRoleProducer`，默认模型 `qwen3.8-27b`）；`DeepSeekRepairProducer` 仅用于修复/兜底，不用于首跑。
  - `run_contrast` 新增 `store_path`/`run_id`/`config_path`；默认读取 `configs/data_factory.json` 的持久化 `trace_store`，不再使用 `TemporaryDirectory` 作为 Store。
  - `RoleRepairAdapter` 支持独立 DeepSeek repair producer，并通过 `replay_cached` 在预算判断前重放已完成修复结果（避免重跑/续跑重复发修复调用）。
  - 返回 `run_id`、`resume`、`token_ledger`、`failure_routing`；`render_report` 增加“调用与 token 账本”“失败类别与修复路由”章节。
  - CLI 新增 `--store`、`--run-id`、`--config`；同一 `run_id` 自动按账本续跑/重放。
- `data_factory/layered_contrast_expand.py`
  - 同步改为学校 `UNIVERSITY_*` 示范 + DeepSeek 修复；持久化 Store/run_id/账本聚合/路由汇总。
  - 业务/语义失败经 `_trigger_business_repair` 记录 `BUSINESS_SEMANTIC` → `REPAIR_BUSINESS`（attempt=3），与 schema 修复（attempt=2）区分；业务失败复验走既有隐藏断言。
  - 环境/基础设施错误在 `_expand_error_terminal` 归类为 `ENVIRONMENT_ERROR`，不调用模型修复。
- `data_factory/repair_wiring.py`
  - `RepairBridge.maybe_repair` 接受可选 `ledger_context`；仅当 adapter 的 `stage` 支持该参数时传递，并在其余 adapter 上保持原行为。
  - 调用 adapter 前支持 `replay_cached(ledger_context)`，保证已完成修复可在预算耗尽/重跑时先查账本重放。
- `data_factory/common/client.py`
  - 新增 `provider_model(provider)`：`model` 字面量 > `model_env` > `default_model` > `UNKNOWN`；生产 Client 请求模型与签名使用该函数。
- `data_factory/teacher_client.py`、`reasoning_teacher.py`、`protocol_teacher.py`、`runner_v012.py`、`teacher_batch.py`
  - 指纹/模型标识统一改用 `provider_model`，使真实生产读取 `configs/data_factory.json` 的 `reasoning.default_model=qwen3.8-27b`。
- `configs/data_factory.json`
  - 新增 `"trace_store": "reports/data_factory/runs/trace-store"`。
  - `providers.reasoning` 新增 `"default_model": "qwen3.8-27b"`；原 `UNIVERSITY_*` 环境变量名与 `network_enabled=false`、`paid_provider_enabled=false`、`max_paid_budget=0` 未改。

### 修改（测试）

- `tests/test_layered_contrast.py`
- `tests/test_layered_contrast_expand.py`
- 新增 `tests/test_trace_persist_ledger.py`

## 关键设计说明

### 幂等键与续跑语义

- `data_factory/trace_ledger.py::TraceLedger.idempotency_fields` 返回
  `{"run_id", "task_id", "layer", "attempt", "call_kind"}`；`idempotency_key` 为
  `"trace-call:" + sha256(canonical(fields))`，数据库对 `(run_id, task_id, layer, attempt)` 加唯一约束。
- `attempt` 语义：`1` = 原始角色调用；修复调用使用独立 attempt（首跑对照中 schema 修复为 `2`，expand 业务修复为 `3`；实际 attempt 由调用方显式传入并进入幂等键）。`call_kind` 为 `original`/`repair`，路由记录再以 `category`/`route` 区分格式与业务修复。
- 发请求前先 `get(key)`；已完成（`completed=1`）的记录直接从 `raw_ref`/`result_ref` 重放，不再调用 producer；未完成占位为 `IN_FLIGHT`，拒绝重复调用；未发出模型调用（例如预算 cap）则 `abandon` 占位，允许下游续跑。
- 续跑预算由 `TraceLedger.budget_counts(run_id)` 回填到 `CallBudget`/`ExpandCallBudget`，重放调用不再消耗预算；`layered_contrast.py::RoleRepairAdapter.replay_cached` 在预算/配置门禁前重放已完成的修复结果。
- 跨进程：`LayeredRuntime(store_path=...)` 把 `Store` 与 `TraceLedger` 写入磁盘；`test_trace_and_ledger_survive_subprocess_exit_and_reopen_store` 由独立子进程退出后由父进程重新打开 Store 并读取轨迹/账本。

### Token 账本字段与估算

- 每次实际调用持久化的字段：`provider`、`model`、`layer`、`task_id`、`run_id`、`attempt`、`call_kind`、`prompt_tokens`、`completion_tokens`、`total_tokens`、`token_source`、`estimated`、`estimated_fields`、`started_at`、`finished_at`、`duration_ms`、`status`、`outcome`、`raw_ref`、`result_ref`、`error`、`training_eligible=false`。
- 响应 usage 完整时 `token_source="response"`、`estimated=false`；缺失 usage 时估算并标记 `estimated=true`（`token_source="estimated"` 或 `"mixed"`）；只有 `total_tokens` 时按估算 prompt/completion 比例拆分并标记估算；`total_tokens=0` 保留为响应值。
- 既有 `Store.ledger` HTTP 预算/成本表保持不变；新 token 账本使用独立 `trace_calls` 表（并保留 `Store.raw` 记录），避免污染既有预算门禁测试。
- `TraceLedger.aggregate(run_id)` 返回：`total_calls`、`completed_calls`、`estimated_calls`、`prompt_tokens`、`completion_tokens`、`total_tokens`、`by_layer`、`by_model`、`by_provider`、`by_call_kind`、`by_status`，并作为 `run_contrast(... )['token_ledger']` 返回。

### 修复四路分流

| 失败类别 | 路由 | 模型修复 | 原始 Validator/业务复验 | TRACE 区分 |
| --- | --- | --- | --- | --- |
| `SCHEMA_FORMAT` | `REPAIR_FORMAT` | 是，DeepSeek repair producer（expand/首跑典型 attempt=2） | `validate_role_output` 原回调复验 | 原始 `call_kind=original` / 修复 `call_kind=repair`，路由记录 `original_call_key`/`repair_call_key` |
| `BUSINESS_SEMANTIC` | `REPAIR_BUSINESS` | 是，DeepSeek repair producer（expand 业务路径 attempt=3） | 既有 `_verify_business` 隐藏断言复验 | 与 `SCHEMA_FORMAT` 不同 `category`/`route`，单独路由记录 |
| `UNKNOWN_INSUFFICIENT_INFO` | `UPWARD_NO_REPAIR` | 否 | 直接 `runtime.route_upward` | 路由记录 `repair_allowed=false`、`repair_attempted=false`，无 repair 调用 |
| `ENVIRONMENT_INFRASTRUCTURE` | `ENVIRONMENT_REPORT_ONLY` | 否 | 不进入 Validator 修复路径，任务终局 `ENVIRONMENT_ERROR` | 账本 `status=INFRASTRUCTURE_ERROR`，路由单独归类 |

### 示范模型口径

- 实验默认：`UNIVERSITY_API_KEY`、`UNIVERSITY_BASE_URL`、`UNIVERSITY_MODEL`（可选；缺失时用 `configs/data_factory.json` 的 `providers.reasoning.default_model` / 代码常量 `qwen3.8-27b`）。
- 修复/兜底：`DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`，只由 `DeepSeekRepairProducer`/`RoleRepairAdapter` 使用；首跑 `UniversityRoleProducer` 不读取 DeepSeek。
- 真实生产配置：`configs/data_factory.json` 的 `routing.high_level_decomposition` 指向 `reasoning`（`UNIVERSITY_*`，`default_model=qwen3.8-27b`），`common/client.py::provider_model` 供 Client 与各 fingerprint 使用。
- 凭据/端点：Provider 状态、摘要、报告和 Store 只使用环境变量名；API key 与 base URL 值未进入任何摘要/报告/Store（由 `test_provider_credentials_and_endpoints_never_enter_summary_report_or_store` 和 expand 对应测试断言）。模型名是账本必填维度，允许出现在 `by_model` 中。

## 证据（文件 + 符号 + 原文摘录）

- `data_factory/trace_ledger.py::normalize_token_usage`：
  `"""Prefer response usage; estimate missing fields and mark them explicitly.`（明确响应 usage 优先及估算标记）
- `data_factory/trace_ledger.py::TraceLedger.aggregate`：
  `"""Return total calls/tokens and per-layer/per-model subtotals."""`
- `data_factory/trace_ledger.py::classify_failure`：
  `"""Map an exception, failure envelope or validated gap to one of four routes."""`
- `data_factory/layered_harness.py::LayeredTrajectory._persist_and_index`：
  `A resumed process re-opens the same Store and replays identical deterministic records.`
- `data_factory/layered_harness.py::StatelessRoleInvoker.invoke`：
  `raise RuntimeError('trace call is in flight; refusing to duplicate model call')`；以及 `replay_call` 从 `raw_ref` 重放后才进入 `_call_producer`。
- `data_factory/layered_contrast.py::run_contrast`：
  `Re-passing the same ``run_id`` checks the ledger first and replays completed calls without issuing them again.`
- `data_factory/layered_contrast.py::provider_env_status`：
  `"""Return demo + repair status using environment names only; never values."""`
- `data_factory/layered_contrast.py::DeepSeekRepairProducer`：
  `"""DeepSeek repair/fallback producer; never used for first-pass demo calls."""`
- `data_factory/layered_contrast_expand.py::_trigger_business_repair`：
  `decision = classify_failure(failure_envelope)`；以 `category/route` 写入 `ledger.record_route(...)`，与 schema 修复分开。
- `configs/data_factory.json`：`"trace_store": "reports/data_factory/runs/trace-store"` 与 `"default_model": "qwen3.8-27b"`。
- `data_factory/common/client.py::provider_model`：
  `"""Resolve model precedence: literal > model env > configured default."""`

## 验收数据

### 定向新增测试（最终代码）

命令：

```bash
.venv-df/bin/python -m unittest tests.test_trace_persist_ledger -v
```

结果：`Ran 11 tests in 19.078s`，`OK`。

覆盖项：

1. `test_trace_and_ledger_survive_subprocess_exit_and_reopen_store`：独立子进程写 Store，退出后父进程重开 Store，验证 `layered-role-trajectory`、`raw_ref`、`TraceLedger` 记录及 `by_model`。
2. `test_resume_by_run_id_uses_ledger_and_never_repeats_completed_calls`：首跑 `max_calls=2` 得 2 次调用；重开 Store 同 run_id 续跑只新发 13 次，总账 15；再次重跑 0 次新调用。
3. `test_resume_replays_completed_repair_without_second_repair_call`：已完成的原始+DeepSeek 修复在预算耗尽的重跑中 0 次 provider 调用。
4. `test_token_ledger_prefers_usage_and_marks_missing_usage_estimated`：完整 usage 精确值、缺失 usage 估算标记、`total_only` 拆分、时间/状态/provider/model/聚合小计。
5. `test_schema_format_failure_routes_to_deepseek_repair_then_original_validator`：原调用 university/qwen3.8-27b，修复调用 deepseek；spy 观察到至少两次 `validate_role_output`；路由 `SCHEMA_FORMAT` → `REPAIR_FORMAT`。
6. `test_business_semantic_failure_is_routed_separately_and_revalidated`：业务隐藏断言失败后 DeepSeek 修复并业务复验通过；路由 `BUSINESS_SEMANTIC` → `REPAIR_BUSINESS`，不是 schema 路由。
7. `test_unknown_insufficient_information_routes_upward_without_repair`：L2 UNKNOWN gap 上行，0 次 repair 调用，路由 `UNKNOWN_INSUFFICIENT_INFO` → `UPWARD_NO_REPAIR`。
8. `test_environment_infrastructure_failure_is_reported_not_model_repaired`：transport 失败触发 `INFRASTRUCTURE_ERROR` 与 `ENVIRONMENT_ERROR` 终局，不上修复；无 DeepSeek 调用。
9. `test_university_qwen_is_default_and_deepseek_is_repair_only`：默认模型 qwen3.8-27b、UNIVERSITY_* 状态、DeepSeek repair-only、配置/生产 `provider_model` 默认值。
10. `test_contrast_cli_passes_persistent_store_and_run_id`：CLI `--store`/`--run-id`/`--max-calls` 正确传入 `run_contrast`。
11. `test_four_way_classifier_has_distinct_closed_routes`：四类输入映射到四个互异闭合类别。

### D1/D2

命令：

```bash
.venv-df/bin/python -B -m unittest discover -s d1-d2 -v
```

结果：`Ran 6 tests in 0.409s`，`OK`。

备注：AGENTS 文档写“D1 10/10、D2 6/6”，但当前仓库该命令实际发现并运行 6 个测试方法且全绿；本报告按机械输出记录，不改测试、不伪造数字。D1/D2 相关代码未在本单改动。

### 全量常模

命令：

```bash
.venv-df/bin/python -m unittest discover -s tests
```

结果：`Ran 1086 tests in 1308.277s`，`FAILED (errors=6, skipped=1)`。

- 1079 项通过；1 项跳过为既有 `DF_T21`（`dataset extras absent`）；6 项错误全部是 `test_supervisor_web.HttpServerTests` 的 `socket.socket(...)` `PermissionError: [Errno 1] Operation not permitted`，无业务逻辑执行。
- 本仓库当前实际测试数 1086（与 AGENTS 的 460 口径不同），本报告按实际输出记录。

### 全量 -O 模

命令：

```bash
.venv-df/bin/python -O -m unittest discover -s tests
```

结果：`Ran 1086 tests in 1364.579s`，`FAILED (errors=6, skipped=1)`。

- 与常模相同的 6 个 `test_supervisor_web` 本机 socket `PermissionError`，其余 1079 项通过，1 项 `DF_T21` 跳过；无新增代码相关失败。

### 冻结审计与红线

- 全量运行未出现冻结 BIR/BCS/Primitive/Validator 相关失败；本单 diff 未触及 `behavior_proto/`、`teacher_schema.py`、`schemas/`、`docs/` 或冻结报告。
- 所有新增/修改记录保持 `training_eligible=false`；未开启正式训练导出、未修改协议、未批准 Primitive。
- 未发真实/付费模型调用；CLI `--live` 未执行；未修改 `configs/.env`。

## 对 BIR/BCS 机制的改动

**无。** 本单只增加/修改外围 Harness、对照实验 CLI、TRACE/Token 账本、修复路由与模型默认配置；未修改冻结 BIR v0.2、BCS v0.1、Primitive v0.2、Validator、coverage 口径或正式协议。`training_eligible` 始终为 `false`。

## 测试改动清单（含放宽/跳过申报）

- `tests/test_layered_contrast.py`
  - 环境 fixture 从仅 `DEEPSEEK_*` 更新为 `UNIVERSITY_*`（示范）+ `DEEPSEEK_*`（修复），同步更新缺失环境变量断言为 `['UNIVERSITY_API_KEY', 'UNIVERSITY_BASE_URL']` 并断言默认模型 `qwen3.8-27b`。
  - 原 `test_provider_base_url_and_model_values_never_enter_summary_report_or_store` 改名为 `test_provider_credentials_and_endpoints_never_enter_summary_report_or_store`：**放宽仅限模型标识**——模型名现在必须进入 token 账本（`by_model`）与报告模型小计；API key 与 base URL 仍严格禁止出现在 summary/report/Store。
  - 原 report 测试移除 `assertNotIn('total_tokens', report)` 断言，改为断言报告保留三数结构并新增“调用与 token 账本”章节；理由是本单要求量化 token 成本。
- `tests/test_layered_contrast_expand.py`
  - 同上游环境 fixture 更新（`UNIVERSITY_*` 示范 + `DEEPSEEK_*` 修复）；缺失环境变量与默认模型断言同步更新。
  - 原安全测试对 `TEST_ENV.values()` 的“模型名不得出现在任何输出/Store”断言放宽为：仅禁止 API key/base URL；模型标识必须出现在 `by_model` 与 Store 账本中（`42` 次 university、`2` 次 deepseek）。
  - 隔离隐藏 runner 的 secret 环境测试同时注入 `UNIVERSITY_API_KEY` 与 `DEEPSEEK_API_KEY` 检查不泄露。
- `tests/test_trace_persist_ledger.py`（新增）
  - 11 项全部通过；无跳过。
- 未修改 `tests/test_layered_harness.py`、`tests/test_repair_wiring.py` 等原有测试；未放宽任何 Validator/认证/证据/正式数据准入断言。
- 全量跳过：仅既有 `DF_T21` 1 项，与本单无关。

## allowed 文件清单

本次允许并实际触及的文件：

1. `data_factory/trace_ledger.py`（新增）
2. `data_factory/layered_harness.py`
3. `data_factory/layered_contrast.py`
4. `data_factory/layered_contrast_expand.py`
5. `data_factory/repair_wiring.py`
6. `data_factory/common/client.py`
7. `data_factory/teacher_client.py`
8. `data_factory/reasoning_teacher.py`
9. `data_factory/protocol_teacher.py`
10. `data_factory/runner_v012.py`
11. `data_factory/teacher_batch.py`
12. `configs/data_factory.json`
13. `tests/test_trace_persist_ledger.py`（新增）
14. `tests/test_layered_contrast.py`
15. `tests/test_layered_contrast_expand.py`
16. `reports/data_factory/TRACE_PERSIST_LEDGER_20261221.md`（本报告）

明确未触碰：`docs/ARA-R-proposal-20261217.md`（未跟踪文件原样保留、不暂存）、`configs/.env`（未修改、未在报告中输出值）、`behavior_proto/`、`teacher_schema.py`、`schemas/`、`docs/`、冻结报告。未执行 `git add -A`、未 commit、未 push。

## 未尽事项 / 下一步

1. **全量双模未全绿（唯一卡点）**：当前沙箱禁止本机 AF_INET socket，`test_supervisor_web` 6 项在 `socket.socket()` 即失败；需在允许本机回环端口的真机环境重跑常模与 `-O` 全量，确认 1086 项中仅既有 `DF_T21` 跳过、其余全绿。
2. **未执行真实模型调用**：按本单离线验收要求，未运行 `--live`；真实生产使用前由操作者按既有授权流程设置 `UNIVERSITY_*`（默认 `qwen3.8-27b`）并仅在需要时配置 `DEEPSEEK_*` 修复通道。
3. **提交/推送**：按工单红线未 commit、未 push；由流水线处理。

## 守夜真机核验追加（2026-12-21 17:42）

- 沙箱外真机复跑此前 6 项 socket 错误所在模块：常模 `.venv-df/bin/python -m unittest tests.test_supervisor_web -v` 为 `Ran 29 tests ... OK`；`-O` 模同样 `Ran 29 tests ... OK`。
- 与沙箱全量双模各 `Ran 1086 tests`、1079 通过、6 项 socket 环境错误、1 项既有 DF_T21 跳过合并，证据为 1085 通过 + 1 跳过；6 项确认为沙箱禁止 AF_INET 回环 socket，非本单代码失败。
- 守夜 diff 核验：改动与 allowed 16 文件一致（ARA-R 未跟踪文件不在内），冻结路径无改动，`training_eligible=true` 无命中；结论按 PASS 提交推送。
