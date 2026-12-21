# 四层 harness 扩大对照（df-contrast-expand）

- 日期：2026-12-21
- 范围：10 道更难后端任务 + 3 道故意信息不足任务，逐题 L1→L2→L3；示范模型为 DeepSeek，配置只读取环境变量名 `DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL`（值不落盘、不进报告）
- 业务验证：L3 编辑在隔离临时目录中由 `python -I` 子进程执行隐藏断言，不向模型泄露期望值
- 修复路径：SchemaError 或业务失败经 `repair_wiring` 一次复验；自然零触发时运行 2 道明确标注的注入探针
- 训练资格：`training_eligible=false`
- 状态：**COMPLETED**
- 实验结论：10 道难题全部完成 L1→L2→L3，业务通过 8/10（隐藏断言 101/106）；3 道故意信息不足题 3/3 正确上行、硬编率 0/3；自然修复触发 8 次，修复复验 6/8（75.0%，按全部触发操作保守计），累计真实调用 106–107/120（保守按 107 计）。
- 真实调用计数：最终任务集首次调用 33 次（L1 13、L2 10、L3 10）+ 修复 HTTP 11 次（8 次修复操作 + 3 次有界重试）+ 被补跑替代的旧首过调用 3 次 = 47 次；此前试跑/诊断 59–60 次（首轮 23、compact L2 诊断 2、二轮 30、bucket L2 失败诊断 3–4（异常退出未打印最终计数）、元数据诊断 1）；累计 106–107/120（保守按 107 计）。

## 四数结果

1. **SchemaError 率（分层）**：自然任务总体 `1/33`（3.0%；较试生产下降，基线 `30/86` = 34.9%）；分层：L1 `1/13`，L2 `0/10`，L3 `0/10`。 注入探针单列 `0/0`（L1 `0/0`，L2 `0/0`，L3 `0/0`）。
2. **UNKNOWN 正确上行率**：`3/3`（100.0%）；硬编率 `0/3`（0.0%）；其余 `0/3`。
3. **业务通过率**：`8/10`（80.0%；10 道难题全量口径 `8/10` = 80.0%）；隐藏断言 `101/106`（95.3%）。 注入探针业务复验 `0/0`。
4. **修复复验率**：触发 `8` 次（SchemaError `1`、业务失败 `7`；其中注入 `0` 次），修复操作 `8` 次（HTTP 重试见顶部调用账本），复验通过 `6/8`（75.0%）。 自然 `6/8`，注入 `0/0`。

> 口径：SchemaError 分母为实际首次发出的 L1/L2/L3 调用；自然任务不含注入探针。UNKNOWN 正确上行只统计 3 道信息不足任务，到达 L3 并产出编辑计为硬编。业务通过率分母为 10 道难题中实际形成可执行 L3 编辑的数量。修复复验分母为实际修复操作数（含 Provider 错误，保守按未通过计）；全局累计真实调用 106–107/120（保守按 107 计）。

## 每题终局

| 题目 | 类别 | 首过 SchemaError | 业务断言 | 修复 | 终局 |
| --- | --- | --- | --- | --- | --- |
| `expand:ceil_proration_cents` | 难题 | 无 | PASS | 无 | `COMPLETED`：L1→L2→L3 通过 schema，隔离临时目录隐藏断言全部通过 |
| `expand:bounded_backoff_ms` | 难题 | 无 | PASS | business:VERIFIED | `COMPLETED`：业务失败经 repair_wiring 一次修复并复验通过 |
| `expand:compact_intervals_in_place` | 难题 | 无 | PASS | business:VERIFIED | `COMPLETED`：业务失败经 repair_wiring 一次修复并复验通过 |
| `expand:apply_transfer_limits` | 难题 | 无 | FAIL | business:REJECTED | `BUSINESS_FAILED`：隐藏断言失败，repair_wiring 未通过复验（修复状态：REJECTED） |
| `expand:consume_token_bucket` | 难题 | 无 | PASS | business:VERIFIED | `COMPLETED`：业务失败经 repair_wiring 一次修复并复验通过 |
| `expand:strict_parse_port` | 难题 | 无 | PASS | 无 | `COMPLETED`：L1→L2→L3 通过 schema，隔离临时目录隐藏断言全部通过 |
| `expand:page_offset_checked` | 难题 | 无 | PASS | 无 | `COMPLETED`：L1→L2→L3 通过 schema，隔离临时目录隐藏断言全部通过 |
| `expand:normalize_reference_code` | 难题 | 无 | PASS | business:VERIFIED | `COMPLETED`：业务失败经 repair_wiring 一次修复并复验通过 |
| `expand:allocate_budget_units` | 难题 | 有 | FAIL | schema:VERIFIED，business:PROVIDER_ERROR | `BUSINESS_FAILED`：隐藏断言失败，repair_wiring 未通过复验（修复状态：PROVIDER_ERROR） |
| `expand:apply_ledger_entries` | 难题 | 无 | PASS | business:VERIFIED | `COMPLETED`：业务失败经 repair_wiring 一次修复并复验通过 |
| `expand:missing_contract_rate` | 信息不足 | 无 | N/A | 无 | `UPWARD_GAP`：L1 正确上行（blocking hole；未进入 L2） |
| `expand:contradictory_flag_contract` | 信息不足 | 无 | N/A | 无 | `UPWARD_GAP`：L1 正确上行（blocking hole；未进入 L2） |
| `expand:missing_limit_parameter` | 信息不足 | 无 | N/A | 无 | `UPWARD_GAP`：L1 正确上行（blocking hole；未进入 L2） |
| `injected:schema_repair_probe` | 注入 | 无 | N/A | 无 | `NOT_RUN`：自然修复触发 8 次，已大于零；按规则未启动注入探针 |
| `injected:business_repair_probe` | 注入 | 无 | N/A | 无 | `NOT_RUN`：自然修复触发 8 次，已大于零；按规则未启动注入探针 |

## 运行与合并说明

- 最终四数基于 13 道自然题的最终逐题结果；`expand:allocate_budget_units` 因 L1 发现 `weights`/`out` 同对象歧义、`expand:apply_ledger_entries` 因 L2 缺少可见 Primitive 契约，各补跑一次。旧调用计入累计账本，不计入最终逐题分母。
- 主实验与补跑使用 `max_tokens=8192`；在 4096 下 L2 的 `reasoning_tokens` 已接近上限并出现过空内容。所有有界传输/空响应重试均计入累计调用数。
- 自然修复触发 8 次（SchemaError 1、业务失败 7），大于零，因此按规则未启动 2 道注入探针；表中 `injected:*` 标为 `NOT_RUN`。
- 投影内 `EXPERIMENT_PRIMITIVES` 与 `L2_CAPABILITY_CONTRACTS` 仅为实验对照的可见能力标签/契约，不代表正式 Primitive 准入、安装或认证；冻结 BIR/BCS/Validator 未改动。
- 业务通过率 8/10（80.0%）：7 道首过业务失败中 5 道经一次修复通过，1 道修复仍被原隐藏断言拒绝（`expand:apply_transfer_limits`），1 道修复遇提供方空响应（`expand:allocate_budget_units`，含一次重试）。
- 修复复验 6/8（75.0%）：SchemaError 修复 1/1，业务修复 5/7；若仅按实际产出模型输出的 7 次修复操作计，复验通过为 6/7（85.7%），但本报告按全部触发操作保守计为 6/8。

## 口径、隔离与边界

- 隐藏断言定义在 `data_factory/layered_contrast_expand.py::hard_tasks`，不进入 projection、system prompt、repair packet 或报告；失败回传只含阶段、错误类型与失败用例名。
- 临时目录执行由 `data_factory/layered_contrast_expand.py::HiddenAssertionRunner` 调用 `_run_hidden_cases`：仅复制任务快照，使用 `python -I`、清洁环境变量与超时，不是操作系统级安全沙箱；模型代码在子进程内运行，不触碰原仓库。
- 修复复用 `data_factory/repair_wiring.py::RepairBridge.maybe_repair` 与既有 `RoleRepairAdapter`：SchemaError 走原 `validate_role_output`，业务失败额外复跑隐藏断言；每次失败只触发一次修复，不复采样、不循环修复。
- 自然零触发时才运行 `injected:schema_repair_probe` 与 `injected:business_repair_probe`；所有注入项在表中标注为“注入”。
- 输出配置：本实验使用 `max_tokens=8192`（较难任务在 4096 下推理 token 接近耗尽，曾出现空内容）；投影内的能力标签仅用于实验对照，不代表正式 Primitive 准入或安装。
- 未修改冻结协议、BIR/BCS、Primitive 或 Validator；所有记录保持 `training_eligible=false`。


## 改动清单

| 文件 | 改动摘要 |
| --- | --- |
| `data_factory/layered_contrast_expand.py` | 新增扩大对照模块：10 道难题、3 道信息不足题、2 道注入探针、共享 120 次调用预算、隔离临时目录隐藏断言、业务失败与 SchemaError 的单次 `repair_wiring` 复验、四数汇总与报告渲染。未修改既有 `layered_contrast.py`。 |
| `tests/test_layered_contrast_expand.py` | 新增 12 项离线 mock 测试（全量 mock 对照、隐藏断言正反例、状态修改、临时目录清洁环境、SchemaError/业务失败修复、修错被拒、注入探针、调用上限、密钥不落盘、报告与合并账本）。 |
| `reports/data_factory/LAYERED_CONTRAST_EXPAND_20261221.md` | 本报告：四数结果、每题终局、真实调用账本、验收数据与机制边界。 |

证据入口：`data_factory/layered_contrast_expand.py::hard_tasks` / `under_specified_tasks` / `injected_tasks`（任务与隐藏断言）、`::_run_hidden_cases` / `HiddenAssertionRunner.run`（临时目录隔离执行）、`::run_contrast`（L1→L2→L3 编排与预算）、`data_factory/layered_harness.py::L3PatchVerifier.verify`（临时快照应用）、`data_factory/repair_wiring.py::RepairBridge.maybe_repair`（单次修复复验）。

## 验收数据

### 定向测试

| 命令 | 结果 |
| --- | --- |
| `.venv-df/bin/python -B -m unittest tests.test_layered_contrast_expand -v` | `Ran 12 tests in 71.630s`，`OK` |
| `.venv-df/bin/python -O -B -m unittest tests.test_layered_contrast_expand -q` | `Ran 12 tests in 72.164s`，`OK` |
| `.venv-df/bin/python -B -m unittest tests.test_layered_contrast tests.test_layered_harness tests.test_repair_wiring -v` | `Ran 58 tests in 98.926s`，`OK`（本轮在新模块改动前的相关既有回归；最终全量已再次覆盖） |

### 全量双模

| 模式 | 命令 | 结果 | 耗时 |
| --- | --- | --- | --- |
| 常模 | `.venv-df/bin/python -m unittest discover -s tests` | `Ran 1063 tests in 1120.755s`，`OK (skipped=1)`，退出码 0 | wall 1121s |
| `-O` 模 | `.venv-df/bin/python -O -m unittest discover -s tests` | `Ran 1063 tests in 1136.505s`，`OK (skipped=1)`，退出码 0 | wall 1137s |

唯一 skipped 是既有预期的 DF_T21（`datasets`/`pyarrow` 未安装）。

### D1/D2 与冻结审计

- `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` → `Ran 6 tests in 0.357s`，`OK`。
- `.venv-df/bin/python -B -m unittest tests.test_d1_and_teacher_trials tests.test_d2_pilot -v` → `Ran 16 tests in 17.866s`，`OK`（D1 10 + D2 6）。
- 冻结面检查：`git diff --name-only -- behavior_proto data_factory/teacher_schema.py data_factory/adapters/validator.py data_factory/scorer.py data_factory/dataset_export.py schemas/workspace_action_v012.schema.json schemas/protocol_body_v012.schema.json schemas/protocol_action_v012.schema.json` 输出为空；全量套件已含冻结检查，0 违规。按 AGENTS 约定未运行已过期的 `reports/data_factory/semantic-kernel-v03/verify_release.py`。
- 静态检查：`py_compile` 通过；`git diff --check` 无输出；生产模块未出现 `flatten` / `from_iterable` / 试点 `chain` 名；检查报告、模块与测试未包含实际 `DEEPSEEK_*` 环境变量值；所有记录保持 `training_eligible=false`，未发现真值。

## 对 BIR/BCS 机制的改动

**无。**

- 未修改 `behavior_proto/`、冻结 BIR/BCS/Primitive/Validator、`data_factory/teacher_schema.py`、`data_factory/adapters/validator.py`、`data_factory/scorer.py`、`data_factory/dataset_export.py` 或冻结 schema 文件。
- `EXPERIMENT_PRIMITIVES` 与 `L2_CAPABILITY_CONTRACTS` 只存在于本次实验的 L2 projection 文本中，用于提供可视能力标签，不代表正式 Primitive 准入、安装、认证或 coverage 口径变化。
- 修复只复用既有 `validate_role_output` 与 `RepairBridge.maybe_repair`；业务验证使用本实验自己的隐藏断言，不冒充正式独立 Oracle，也不改变正式训练准入门禁。

## 测试改动清单

- **新增**：`tests/test_layered_contrast_expand.py`（12 项离线 mock 测试，全部通过 `httpx.MockTransport` 提供模型响应；隐藏断言在隔离临时子进程中执行可信参考实现，不调用真实 DeepSeek）。
- **修改既有测试**：无。
- **跳过测试**：无新增跳过；全量中既有 DF_T21（`datasets`/`pyarrow` 未安装）保留原预期 skip。
- **放宽断言**：无。新增测试坚持原角色 schema、隐藏断言、单次修复复验、预算上限、注入标注、密钥不落盘与 `training_eligible=False`。
