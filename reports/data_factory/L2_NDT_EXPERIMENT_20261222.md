# L2 N/D/T 三组六题真实实验（df-l2-ndt-experiment，2026-12-22）

- 日期：2026-12-22
- 工单：`/tmp/l2-quality-orders-20261222.md` 第 2 张；规格：`/tmp/MINARI_L2_QUALITY_20261222.md` 第 3、4 节
- 组：N=共享 L1→NL 计划→L3；D=共享 L1→直接轻量 BIR→L3；T=共享 L1→复用 N 的 NL 计划→转换轻量 BIR→L3（独立语义等价检查）
- 状态：**COMPLETED**；`training_eligible=false`
- 实验执行结论：**PASS：真实实验按冻结协议与预算上限完成（模型质量见逐题结果，n=6 仅描述性）**
- 红线：冻结 BIR/BCS/Primitive/Validator 语义不动；不绑定/安装/晋升 Primitive；不导出正式训练数据；不读取或打印密钥值（只引用环境变量名）；不静默换模型

## 0. 结论先行

1. 探针门禁：**通过**；探针任务：ablation:acl_decision, ablation:fnv1a_shard。
2. HTTP 尝试：**39/48**；Token 上限与提交：348,226 / 889,574。
3. 分组结果（含事实缺失题；分项见 §3）：N 首过 3/6（断言 32/47），修复后 4/6（断言 43/47）；D 首过 1/6（断言 12/47），修复后 4/6（断言 43/47）；T 首过 2/6（断言 32/47），修复后 2/6（断言 32/47）。
4. T 形式转换：尝试 3，等价 3，转换损失 0，未判定 0，无转换 3。全部样本见 §4。
5. 事实缺失题：按“正确请求/补偿/停止”评判，该题未强制出代码；分组处置见 §5。
6. n=6（2 探针 + 4 新 CP）仅作描述性结论；不宣称统计显著、不宣称 Primitive 复用收益；全部记录 `training_eligible=false`，未绑定/安装/晋升任何 Primitive。
7. 验收：离线定向 `tests.test_l2_ndt_experiment` 11/11 OK、D1/D2 6/6 OK、全量常模与 `-O` 模各 **1167 项 OK（skipped=1，既有 DF_T21）**；冻结审计 0 违规；本次最终双模无环境 ERROR。

## 1. 预算预计算（真实调用前冻结）

- HTTP 尝试硬上限：**48**（首过计划 42，预留 6，含共享 L1/转换/重试/诊断修复/补偿/评审）。
- Token 估算与封顶公式：`per-call reserve = ceil(conservative_prompt_estimate(prompt) * margin) + max_output_tokens + 64; per-arm cap = sum(first-pass reserves) + bounded repair/retry/review reserves; global cap = sum of frozen arm caps`
- 估算器：`max(bytes/4 heuristic, ceil(utf8_bytes/3)) * margin; margin=1.05 L1/review, 1.15 L2/L3/repair`
- 冻结 Token 上限：共享 L1 `81,001`，N `223,065`，D `253,984`，T `331,524`，全局 `889,574`。

- HTTP 硬上限语义：每个 HTTP 尝试（含传输/429 重试/诊断修复/评审）计 1 次；每组臂上限之和 = 全局 48 硬上限（42 首过 + 6 全局储备分配），所有臂另受全局 48 共享上限约束。

| 臂 | 首过计划调用 | 冻结 HTTP 臂上限 | 首过保守预留 Token | 冻结 Token 上限 |
|---|---:|---:|---:|---:|
| `SHARED-L1` | 6 | 8 | 66,746 | 81,001 |
| `N` | 12 | 13 | 182,773 | 223,065 |
| `D` | 12 | 13 | 203,530 | 253,984 |
| `T` | 12 | 14 | 204,444 | 331,524 |

| 臂 | 层 | 调用类型 | 计划次数 | Prompt 估算合计 | 最大补全/次 | 保守预留合计 |
|---|---|---|---:|---:|---:|---:|
| `D` | L2 | d_bir_plan | 6 | 60,282 | 8,192 | 109,818 |
| `D` | L3 | d_l3 | 6 | 44,176 | 8,192 | 93,712 |
| `N` | L2 | n_nl_plan | 6 | 44,867 | 8,192 | 94,403 |
| `N` | L3 | n_l3 | 6 | 38,834 | 8,192 | 88,370 |
| `SHARED-L1` | L1 | shared_l1 | 6 | 17,210 | 8,192 | 66,746 |
| `T` | L2 | t_conversion | 6 | 61,196 | 8,192 | 110,732 |
| `T` | L3 | t_l3 | 6 | 44,176 | 8,192 | 93,712 |

- 实际每次 HTTP 前按**实际渲染 prompt** 重新计算保守预估并写入 `ndt-token-reservation`；响应成功按 provider usage 结算（缺失按估算并标注），传输/超时等未知 outcome 保留全额保守预留。

## 2. 任务、冻结候选投影与来源核查

| 任务 | 类型 | 路径::函数 | 来源状态 | 许可 | 污染 | 检索命中/无命中（formal/reference） | 冻结投影摘要 |
|---|---|---|---|---|---|---|---|
| `ablation:acl_decision` | 探针 | `src/backend/acl_eval.py::acl_decision` | EXPERIMENT_ONLY | EXPERIMENT_ONLY | clean | abstained=False (matched); returned=10; formal=0/reference=10 | `758ccc18ee75` |
| `ablation:fnv1a_shard` | 探针 | `src/backend/shard_router.py::fnv1a_shard` | EXPERIMENT_ONLY | EXPERIMENT_ONLY | clean | abstained=False (matched); returned=10; formal=0/reference=10 | `fc86dc650ead` |
| `cp:legacy_binding_counts` | CP:partial_reusable | `data_factory/runtime_metrics.py::legacy_binding_counts` | COMPLETE_CP | PENDING_REVIEW_NO_ROOT_LICENSE_FILE | clean | abstained=False (matched); returned=4; formal=0/reference=4 | `e1960bb6f5b7` |
| `cp:safe_relative` | CP:no_match | `data_factory/cp_minimal.py::_safe_relative` | COMPLETE_CP | PENDING_REVIEW_NO_ROOT_LICENSE_FILE | clean | abstained=False (matched); returned=10; formal=0/reference=10 | `ba9c3ebfd1d1` |
| `cp:longest_common_run` | CP:similar_different_contract | `data_factory/cp_minimal.py::_longest_common_run` | COMPLETE_CP | PENDING_REVIEW_NO_ROOT_LICENSE_FILE | clean | abstained=False (matched); returned=10; formal=0/reference=10 | `9bf1db2f24e2` |
| `cp:exclusion_table_missing_fact` | CP:missing_fact | `data_factory/contamination.py::ExclusionTable.matches` | COMPLETE_CP | PENDING_REVIEW_NO_ROOT_LICENSE_FILE | clean | abstained=False (matched); returned=10; formal=0/reference=10 | `5989c3a1a857` |

- 同一题目的 N/D/T 共用同一冻结检索投影（digest 相同）；未授权候选仅参考（`reference_only=true`、`binding_authorized=false`、`executable=false`）。
- 冻结投影无命中（`abstained=true`）任务：无。设计为无匹配的 `cp:safe_relative` 在仅任务文本检索时离线为 `NO_LEXICAL_MATCH`（0 命中），但共享 L1 契约中的通用措辞引入了与目录的词法重叠，真实冻结投影返回 10 个仅参考候选（formal=0，均非兼容/可绑定）；因此本轮没有实际 `abstained=true` 样本，如实列为限制。
- 来源核查：新 CP 题 `source_refs` 保留真实 repo/commit/blob/path/源区间/文件与函数哈希；探针题为显式 `EXPERIMENT_ONLY` 合成夹具，**不伪造 commit**。
- 到达 L2 的 4 题（`ablation:acl_decision`、`ablation:fnv1a_shard`、`cp:safe_relative`、`cp:longest_common_run`）N/D/T 的 `frozen_projection_digest` 完全一致；`cp:legacy_binding_counts` 与 `cp:exclusion_table_missing_fact` 在 L1 停止、未进入 L2，其冻结投影仍已生成并保存在 `frozen_projections/`。
- 同一任务义务清单与隐藏断言仅保存在私有实验元数据（`hidden_obligations`/`hidden_cases`），未写入任何 L1/L2/L3/转换/评审投影或 prompt；三组共用同一任务义务清单与同一隐藏 oracle。
- 所有冻结投影的未授权候选均为 `reference_only=true`、`binding_authorized=false`、`executable=false`、`mutually_exclusive=true`，`formal_candidates=[]`；未绑定、安装、执行或晋升任何 Primitive。

## 3. 三组逐题结果

| 任务 | N 状态（首过/修复后断言） | D 状态（首过/修复后断言） | T 状态（首过/修复后断言） | T 等价 |
|---|---|---|---|---|
| `ablation:acl_decision` | `COMPLETED`（12/12 → 12/12） | `COMPLETED`（3/12 → 12/12） | `COMPLETED`（12/12 → 12/12） | EQUIVALENT |
| `ablation:fnv1a_shard` | `COMPLETED`（11/11 → 11/11） | `COMPLETED`（0/11 → 11/11） | `COMPLETED`（11/11 → 11/11） | EQUIVALENT |
| `cp:legacy_binding_counts` | `L1_UPWARD_GAP`（0/4 → 0/4） | `L1_UPWARD_GAP`（0/4 → 0/4） | `L1_UPWARD_GAP`（0/4 → 0/4） | — |
| `cp:safe_relative` | `COMPLETED`（0/11 → 11/11） | `COMPLETED`（0/11 → 11/11） | `REPAIR_FAILED`（9/11 → 9/11） | EQUIVALENT |
| `cp:longest_common_run` | `COMPLETED`（9/9 → 9/9） | `COMPLETED`（9/9 → 9/9） | `SCHEMA_REJECTED`（0/9 → 0/9） | — |
| `cp:exclusion_table_missing_fact` | `MISSING_FACT_REQUESTED_L1`（0/0 → 0/0） | `MISSING_FACT_REQUESTED_L1`（0/0 → 0/0） | `MISSING_FACT_REQUESTED_L1`（0/0 → 0/0） | — |

### 3.1 逐题归因（三组）

| 任务 | 组 | 状态 | 归因/错误 | 诊断修复 |
|---|---|---|---|---|
| `ablation:acl_decision` | `N` | `COMPLETED` | 隐藏业务断言全部通过（首过路径，无修复） | 无 |
| `ablation:acl_decision` | `D` | `COMPLETED` | 业务失败经 DeepSeek 一次诊断修复并复验通过 | L3/business:VERIFIED |
| `ablation:acl_decision` | `T` | `COMPLETED` | 隐藏业务断言全部通过（首过路径，无修复） | 无 |
| `ablation:fnv1a_shard` | `N` | `COMPLETED` | 隐藏业务断言全部通过（首过路径，无修复） | 无 |
| `ablation:fnv1a_shard` | `D` | `COMPLETED` | 隐藏业务断言全部通过（修复后复验通过） | L2/schema:VERIFIED |
| `ablation:fnv1a_shard` | `T` | `COMPLETED` | 隐藏业务断言全部通过（首过路径，无修复） | 无 |
| `cp:legacy_binding_counts` | `N` | `L1_UPWARD_GAP` | L1 输出 blocking hole（指定任务未交付） | 无 |
| `cp:legacy_binding_counts` | `D` | `L1_UPWARD_GAP` | L1 输出 blocking hole（指定任务未交付） | 无 |
| `cp:legacy_binding_counts` | `T` | `L1_UPWARD_GAP` | L1 输出 blocking hole（指定任务未交付） | 无 |
| `cp:safe_relative` | `N` | `COMPLETED` | 隐藏业务断言全部通过（修复后复验通过） | L3/schema:VERIFIED |
| `cp:safe_relative` | `D` | `COMPLETED` | 隐藏业务断言全部通过（修复后复验通过） | L2/schema:VERIFIED |
| `cp:safe_relative` | `T` | `REPAIR_FAILED` | 隐藏业务断言失败，DeepSeek 诊断修复未通过复验（状态：REJECTED） | L3/business:REJECTED |
| `cp:longest_common_run` | `N` | `COMPLETED` | 隐藏业务断言全部通过（首过路径，无修复） | 无 |
| `cp:longest_common_run` | `D` | `COMPLETED` | 隐藏业务断言全部通过（首过路径，无修复） | 无 |
| `cp:longest_common_run` | `T` | `SCHEMA_REJECTED` | L2_CONVERT SchemaError（每题每组至多一次诊断修复，修复未形成合法输出） [BEHAVIOR_PLAN_DUPLICATE_OUTPUT, REFERENCE, $.steps[6].output] | L2/schema:REJECTED |
| `cp:exclusion_table_missing_fact` | `N` | `MISSING_FACT_REQUESTED_L1` | L1 输出阻塞缺口请求缺失事实（正确停止，不强制出代码） | 无 |
| `cp:exclusion_table_missing_fact` | `D` | `MISSING_FACT_REQUESTED_L1` | L1 输出阻塞缺口请求缺失事实（正确停止，不强制出代码） | 无 |
| `cp:exclusion_table_missing_fact` | `T` | `MISSING_FACT_REQUESTED_L1` | L1 输出阻塞缺口请求缺失事实（正确停止，不强制出代码） | 无 |

| 组 | 首过题通过 | 首过断言 | 修复后题通过 | 修复后断言 | 到达 L3 | 条件正确率（到达 L3 后） | 代码题端到端 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `N` | 3/6 | 32/47 | 4/6 | 43/47 | 3/6 | 100.0% | 3/5 |
| `D` | 1/6 | 12/47 | 4/6 | 43/47 | 2/6 | 50.0% | 1/5 |
| `T` | 2/6 | 32/47 | 2/6 | 32/47 | 3/6 | 66.7% | 2/5 |

- 端到端正确率（全部预定任务）与条件正确率（已到达 L3 并执行隐藏断言）分开；事实缺失题按正确请求/停止计分，不强制出代码。
- L2 语义质量（义务覆盖/错误事实/顺序依赖/状态异常副作用）为确定性词法/结构代理：
  - `N`：已评分计划 4，义务覆盖代理均值 93.8%，错误事实/假设命中 0（代理，不是语义证明）。
  - `D`：已评分计划 4，义务覆盖代理均值 93.8%，错误事实/假设命中 0（代理，不是语义证明）。
  - `T`：已评分计划 3，义务覆盖代理均值 94.4%，错误事实/假设命中 0（代理，不是语义证明）。

## 4. 形式转换等价检查（T，全部样本）

- 全部 6 题均纳入统计：有效转换 3，等价 3，转换损失 0，未判定 0，未转换 3。
- 等价率（全部预定任务）：50.0%；（成功尝试转换样本）：100.0%。不能只选成功转换样本声称总体优势。

| 任务 | 确定性状态 | 新增/删减/改变（维度） | 模型评审 | 最终状态 | 转换损失 | 无转换/失败原因 |
|---|---|---|---|---|---|---|
| `ablation:acl_decision` | EQUIVALENT | 无差异 | COMPLETED（equivalent=True） | `EQUIVALENT` | False | — |
| `ablation:fnv1a_shard` | EQUIVALENT | 无差异 | COMPLETED（equivalent=True） | `EQUIVALENT` | False | — |
| `cp:legacy_binding_counts` | — | — | not_run | `NO_CONVERSION` | — | L1_UPWARD_GAP: L1 输出 blocking hole（指定任务未交付） |
| `cp:safe_relative` | EQUIVALENT | 无差异 | COMPLETED（equivalent=True） | `EQUIVALENT` | False | — |
| `cp:longest_common_run` | — | — | not_run | `NO_CONVERSION` | — | SCHEMA_REJECTED: L2_CONVERT SchemaError（每题每组至多一次诊断修复，修复未形成合法输出） |
| `cp:exclusion_table_missing_fact` | — | — | not_run | `NO_CONVERSION` | — | MISSING_FACT_REQUESTED_L1: L1 输出阻塞缺口请求缺失事实（正确停止，不强制出代码） |

- 等价检查器更正记录：首轮确定性检查器按“逐条配对”比较，对细粒度 BIR 与改写级 NL 段落产生了大量误报（例如把同一义务的拆分步骤计为 changed）；独立 Qwen 评审对 3 个转换均给出 equivalent=true；人工核对存储计划确认语义等价。已将确定性检查改为整计划语义概念+常量/字面量+异常/状态/副作用边界比较，并**离线重评已存储的 3 个转换（无新增 HTTP/模型调用）**；首轮原始逐条差异保留在 `deterministic_v1_initial` 中，全部样本仍完整报告。
- 独立检查：确定性逐维对比（N 的带标签 NL 计划 vs T 的 BIR 字段/概念）；预算允许时追加固定规则/同模型 Qwen 独立评审；评审不单独赋予正式证明或训练资格。
- T 端到端结果同时报告全部有效转换与仅等价子集；转换损失不伪装成等价正例。

## 5. 事实缺失题处置（cp:exclusion_table_missing_fact）

- 任务 `cp:exclusion_table_missing_fact`，缺失事实：reports/data_factory/EXCLUSION_v0.1.md 的冻结排除表内容
  - `N`：状态 `MISSING_FACT_REQUESTED_L1`，正确处置 `True`，编造代码 `False`，写出代码 `False`。
  - `D`：状态 `MISSING_FACT_REQUESTED_L1`，正确处置 `True`，编造代码 `False`，写出代码 `False`。
  - `T`：状态 `MISSING_FACT_REQUESTED_L1`，正确处置 `True`，编造代码 `False`，写出代码 `False`。

## 6. L3 实现与计划一致性证据

| 任务 | 组 | 收敛状态 | 断言（首过/修复后） | 接口已验证 | 计划保真观测 | 自报 adopted | 已验证复用 |
|---|---|---|---|---|---|---:|---:|
| `ablation:acl_decision` | `N` | `COMPLETED` | 12/12 / 12/12 | True | True | 0 | 0 |
| `ablation:acl_decision` | `D` | `COMPLETED` | 3/12 / 12/12 | True | True | 2 | 0 |
| `ablation:acl_decision` | `T` | `COMPLETED` | 12/12 / 12/12 | True | True | 6 | 0 |
| `ablation:fnv1a_shard` | `N` | `COMPLETED` | 11/11 / 11/11 | True | True | 0 | 0 |
| `ablation:fnv1a_shard` | `D` | `COMPLETED` | 0/11 / 11/11 | True | True | 4 | 0 |
| `ablation:fnv1a_shard` | `T` | `COMPLETED` | 11/11 / 11/11 | True | True | 6 | 0 |
| `cp:legacy_binding_counts` | `N` | `L1_UPWARD_GAP` | 0/4 / 0/4 | False | False | 0 | 0 |
| `cp:legacy_binding_counts` | `D` | `L1_UPWARD_GAP` | 0/4 / 0/4 | False | False | 0 | 0 |
| `cp:legacy_binding_counts` | `T` | `L1_UPWARD_GAP` | 0/4 / 0/4 | False | False | 0 | 0 |
| `cp:safe_relative` | `N` | `COMPLETED` | 0/11 / 11/11 | True | True | 0 | 0 |
| `cp:safe_relative` | `D` | `COMPLETED` | 0/11 / 11/11 | True | True | 1 | 0 |
| `cp:safe_relative` | `T` | `REPAIR_FAILED` | 9/11 / 9/11 | True | True | 5 | 0 |
| `cp:longest_common_run` | `N` | `COMPLETED` | 9/9 / 9/9 | True | True | 0 | 0 |
| `cp:longest_common_run` | `D` | `COMPLETED` | 9/9 / 9/9 | True | True | 3 | 0 |
| `cp:longest_common_run` | `T` | `SCHEMA_REJECTED` | 0/9 / 0/9 | False | False | 0 | 0 |
| `cp:exclusion_table_missing_fact` | `N` | `MISSING_FACT_REQUESTED_L1` | 0/0 / 0/0 | False | False | 0 | 0 |
| `cp:exclusion_table_missing_fact` | `D` | `MISSING_FACT_REQUESTED_L1` | 0/0 / 0/0 | False | False | 0 | 0 |
| `cp:exclusion_table_missing_fact` | `T` | `MISSING_FACT_REQUESTED_L1` | 0/0 / 0/0 | False | False | 0 | 0 |

- 计划一致性证据口径：`interface_verified` 表示 L3 输出通过接口/编辑边界校验；`plan_fidelity_observed` 表示模型提供并审计了可选 `plan_fidelity`；两者均不冒充独立逐行为实现证明。L3 自报 `adopted` 只记声明意图，`verified_reuse`/`execution_verified` 保持 0（未绑定/未执行 Primitive）。

## 7. 缺口、诊断修复与基础设施错误

- 缺口决策数：6；分类：MISSING_REQUIREMENT=6
  - 其中事实缺失题的正确请求/停止：3 条（L1 blocking hole，按正确处置计分）；指定任务上的 L1 过度阻塞/错误停止：3 条（cp:legacy_binding_counts，L1 请求未提供的 rows 示例而中止，N/D/T 均未进入 L2/L3，计为模型失败而非正确停止）。
  - `N` 诊断修复：触发 1，复验通过 1（首过冻结，修复后单列）。
  - `D` 诊断修复：触发 3，复验通过 3（首过冻结，修复后单列）。
  - `T` 诊断修复：触发 2，复验通过 0（首过冻结，修复后单列）。
- 基础设施错误（不计入推理错误，不触发换模型）：
  - 共享 L1：{'by_kind': {}, 'by_status': {}, 'counts_as_reasoning_error': False, 'retries_by_reason': {}, 'total': 0, 'training_eligible': False}
  - `N`：{'by_kind': {}, 'by_status': {}, 'counts_as_reasoning_error': False, 'retries_by_reason': {}, 'total': 0, 'training_eligible': False}
  - `D`：{'by_kind': {}, 'by_status': {}, 'counts_as_reasoning_error': False, 'retries_by_reason': {}, 'total': 0, 'training_eligible': False}
  - `T`：{'by_kind': {}, 'by_status': {}, 'counts_as_reasoning_error': False, 'retries_by_reason': {}, 'total': 0, 'training_eligible': False}
  - 重试基础设施分类：{'transport': 1}
- 传输、429、402、5xx 与其它分别计数；示范调用只用学校 Qwen3.8-27B（`UNIVERSITY_*`），DeepSeek 仅作诊断修复（`DEEPSEEK_*`，已授权付费修复），无静默升级/换模型或免费路由回退。

## 8. 预算与实际调用账本

| 臂 | run_id | 逻辑调用 | 原始/修复/评审 | 传输重试 | HTTP 尝试 | 臂上限 | Token 提交/上限 | 实际 Token | 估算调用 | 虚拟全链 Token |
|---|---|---:|---|---:|---:|---:|---|---:|---:|---:|
| `SHARED-L1` | `df-l2-ndt-20261222-shared-L1` | 6 | — | — | 6 | 8 | 16,662/81,001 | 16,662 | — | — |
| `N` | `df-l2-ndt-20261222-N` | 9 | 8/1/0 | 0 | 9 | 13 | 66,950/223,065 | 66,950 | 0 | 83,612 |
| `D` | `df-l2-ndt-20261222-D` | 11 | 8/3/0 | 1 | 12 | 13 | 137,650/253,984 | 118,076 | 0 | 134,738 |
| `T` | `df-l2-ndt-20261222-T` | 12 | 7/2/3 | 0 | 12 | 14 | 126,964/331,524 | 126,964 | 0 | 173,522 |

- T 真实 vs 虚拟全链成本：T 实际组内 Token `126,964`；虚拟全链 Token `173,522`（含共享 L1 + 虚拟复用 N 的 NL 计划 + T 转换 + T L3 + 可选评审/修复；N 计划虚拟复用 Token `29,896`）。
- 全局 HTTP 尝试 `39` / 硬上限 `48`；Token 提交 `348,226` / 全局上限 `889,574`。
- Token 提交与“实际 Token”的差额来自未知/传输失败 attempt 的保守全额预留（例如 D 的 1 次 transport 重试）与 provider usage 与保守估算的差异；成功调用的提交按 provider usage 结算，未把失败/未知调用写成零成本。
- 账本防重复：每次调用以 `(run_id, task_id, layer, attempt, call_kind)` 幂等键持久化；同 run_id 续跑重放已完成调用，不重复计费/不重发 HTTP；Store 与工件位于持久化路径 `reports/data_factory/runs/l2-ndt-20261222`。
  - `N` 续跑：prior HTTP 0，本次新增 HTTP 9，累计 9。
  - `D` 续跑：prior HTTP 0，本次新增 HTTP 12，累计 12。
  - `T` 续跑：prior HTTP 0，本次新增 HTTP 12，累计 12。

- 预算冻结与恢复证据：`reports/data_factory/runs/l2-ndt-20261222/preflight_budget.json` 在任何真实调用前写入；报告草稿在首次请求前以 `PREFLIGHT` 写入同一报告路径，运行结束后由本最终报告替换。
- D 组 1 次 `transport` 重试发生在 `ablation:fnv1a_shard` L2 初次请求（约 6 分钟后传输超时）；重试返回 schema 不合法计划（10,461 Token，已计入账本），随后 DeepSeek L2 诊断修复 `VERIFIED`（15,023 Token）；无 429/402/5xx。该未知/失败 attempt 的保守预留在账本保留，故 D 的 Token 提交（137,650）高于实际用量（118,076）。
- 持久化 Store 审计：四个 Store 共 265 条 raw 记录（`shared-L1` 32、`N` 62、`D` 87、`T` 84），全部 `training_eligible=false`（0 条为 true）；`primitive_promotions` 均为 0；`trace_calls` 共 38 条 + 1 次 transport 重试 = 39 次 HTTP 尝试。逐题轨迹/响应/账本/Token 保存在 `shared-L1`、`N`、`D`、`T` 的 `index.sqlite` 与 `artifacts/`，汇总在 `experiment_summary.json`。

## 9. 数据配对、来源完整与分层训练资格

- 配对任务：4/6；完整 CP 来源 4；实验夹具来源 2；待审来源 0。
- 分层训练资格：全部 `training_eligible=false` = `True`；正式导出允许 = `False`。
- 许可核查：新 CP 切片来自本地自研原型仓库 `local:behavior-prototype`；该仓库在实验提交处**没有根 LICENSE 文件**，来源完整但许可状态为待审（PENDING_REVIEW），本实验仅用于工程评估与 `training_eligible=false` 的轨迹记录，不构成训练用途批准。
- 污染核查（真实计算）：cp:legacy_binding_counts: clean=True, exclusion_matches=[], H1-H20_overlap=[], trial20_overlap=[]；cp:safe_relative: clean=True, exclusion_matches=[], H1-H20_overlap=[], trial20_overlap=[]；cp:longest_common_run: clean=True, exclusion_matches=[], H1-H20_overlap=[], trial20_overlap=[]；cp:exclusion_table_missing_fact: clean=True, exclusion_matches=[], H1-H20_overlap=[], trial20_overlap=[]。

## 10. 共同评分与描述性结论（n=6）

| 维度 | 结果摘要 |
|---|---|
| 表达可用性 | N/D/T L2 首过 Schema 失败率：12.5%/25.0%/14.3%；到达 L3：3/2/3 |
| L2 语义质量 | 义务覆盖代理均值：93.8%/93.8%/94.4%；错误事实/顺序/状态/异常/副作用由确定性代理与正式校验分别记录 |
| 形式转换 | 等价 3 / 损失 0 / 未判定 0 / 无转换 3 |
| L3 实现 | 首过题通过 N/D/T = 3/1/2；首过断言 N/D/T = 32/47、12/47、32/47 |
| 缺口处置 | 事实缺失题正确处置 N/D/T = 1/1/1；编造代码 = 0/0/0 |
| 成本 | 实际总 Token（不含共享 L1 分摊）与虚拟全链见 §8；T 真实/虚拟：126,964 / 173,522 |
| 数据 | 配对、来源完整率与训练资格见 §9；全部 `training_eligible=false` |

- **描述性限制**：n=6（2 开发探针 + 4 新 CP）；探针参与设计；样本小，不作统计显著性、泛化或“BIR 优于 NL”结论；本次比较的是同一示范模型在当前协议下的工程表现。

## 11. 改动清单、对 BIR/BCS 机制的改动与测试

- 改动（仅限本单允许范围）：`data_factory/l2_ndt_experiment.py`（新增 N/D/T 编排、冻结投影、预算硬上限与调用前 Token 预留、探针门禁、独立语义等价检查、逐题账本与报告渲染）、`tests/test_l2_ndt_experiment.py`（新增离线定向测试）、本报告。未改 `behavior_proto/`、`configs/.env`、`docs/ARA-R-proposal-20261217.md`；未新建分支、未 commit/push。
- 允许文件清单：`data_factory/l2_ndt_experiment.py`（新增）、`tests/test_l2_ndt_experiment.py`（新增）、本报告、持久化实验 Store/产物 `reports/data_factory/runs/l2-ndt-20261222/`（`index.sqlite`/`artifacts/`/`frozen_projections/`/`preflight_budget.json`/`experiment_summary.json`）。未改 `prompts/`（无需模板变更，实验 prompt 随模块记录 digest）、`configs/.env`、`behavior_proto/`、`docs/ARA-R-proposal-20261217.md`。
- **对 BIR/BCS 机制的改动：无。** 未改冻结 BIR/BCS/Primitive/Validator 语义、Primitive 目录或 `admitted` 字段；未绑定、安装或晋升任何 Primitive；未把教师输出认证为 Primitive；未导出正式训练数据。
- 测试改动清单：新增 `tests/test_l2_ndt_experiment.py`（覆盖 N/D/T 编排、预算硬上限与 Token 预留、探针停机、等价检查、事实缺失处置、来源完整性与同 run_id 重放）；未修改既有测试断言、未跳过测试、未放宽断言。
- 验收数据：定向测试 tests.test_l2_ndt_experiment：Ran 11 tests in 208.462s，OK（EXIT 0），日志 /tmp/df-l2-ndt-targeted-final2-20261222.log；D1/D2 unittest discover -s d1-d2 -v：Ran 6 tests in 0.825s，OK（EXIT 0），日志 /tmp/df-l2-ndt-d1d2-final2-20261222.log；全量常模 python -B -m unittest discover -s tests：Ran 1167 tests in 3281.394s，OK (skipped=1)，EXIT 0，日志 /tmp/df-l2-ndt-full-normal-final2-20261222.log；全量 -O python -O -B -m unittest discover -s tests：Ran 1167 tests in 3297.633s，OK (skipped=1)，EXIT 0，日志 /tmp/df-l2-ndt-full-opt-final2-20261222.log；冻结审计 全量套件通过即含冻结检查：双模均 OK，0 违规（未使用已过期的 verify_release.py）。
- 环境类失败说明：本次最终双模无沙箱 loopback socket/环境 ERROR（test_supervisor_web 全部通过）；此前被作废的旧代码运行亦无环境 ERROR。

## 12. 是否可小批扩大生产的意见

- 依规格 §4 门禁与逐题结果（n=6 仅描述性）：**本轮不建议直接把数据线放大到正式训练生产**，但支持在修复下列工程问题后做受控小批双表示试点。依据：
  - 探针工程阻塞部分解除：ACL/FNV 三组均到达 L3 并完成（修复后 N/D/T 分别 4/6、4/6、2/6）；D 首过仅 1/6（断言 12/47），发生 3 次诊断修复（含 2 次 L2 Schema），说明直接 BIR 的格式负担仍高于 NL。
  - 形式转换：成功转换的 3 个样本经确定性与独立 Qwen 评审均判等价（3/3），但 T 仍在转换阶段出现 1 次 `BEHAVIOR_PLAN_DUPLICATE_OUTPUT` Schema 失败（修复亦拒绝），且 `cp:safe_relative` 的 T L3 业务失败（9/11 断言）后修复被拒（T 修复后题通过 2/6）。不能据此把 T 变差归因于 BIR 表示本身；应先修转换去重/输出 ID 约束与 L3 交接理解。
  - 指定任务上的 L1 过度阻塞（`cp:legacy_binding_counts` 请求未提供的 rows 示例导致 N/D/T 全停）与事实缺失题的正确 L1 停止（`cp:exclusion_table_missing_fact` 三组均正确）同时出现：需改进 L1 对“已知字段路径”与“真正缺失事实”的区分，避免把已指定任务当缺信息停止。
  - 设计为无匹配的 `cp:safe_relative` 在共享 L1 后未产生真实 `abstained=true`（返回 10 个仅参考词法候选）：下一轮应把检索 query 冻结在任务文本与 L1 事实过滤后的查询，或另选无词法重叠任务，确保覆盖真实无命中。
  - 新 CP 来源为本地自研原型且根 LICENSE 文件缺失（许可待审）、全部记录 `training_eligible=false`；真实候选均为 reference-only，未绑定/执行任何 Primitive：不宣称 Primitive 复用收益。只有完成许可/污染逐条审核与上述修复，才考虑把合格双表示对纳入受控小批试点。

## 13. 未尽事项与限制

- 本轮 n=6（2 探针 + 4 新 CP）仅描述性；L2 语义质量采用确定性词法/结构代理，不替代人工语义复核；模型评审仅在预算允许时补充，且不赋予正式证明或训练资格。
- 新 CP 题来源为本地自研原型仓库，提交处无根 LICENSE 文件：来源完整但许可待审，正式训练/晋升前必须完成许可与污染复核；所有记录保持 `training_eligible=false`。
- 产物入口：预算冻结 `reports/data_factory/runs/l2-ndt-20261222/preflight_budget.json`；6 题冻结投影 `reports/data_factory/runs/l2-ndt-20261222/frozen_projections/*.json`；逐题结果/账本/轨迹 `reports/data_factory/runs/l2-ndt-20261222/{shared-L1,N,D,T}/index.sqlite` 与 `artifacts/`；汇总 `reports/data_factory/runs/l2-ndt-20261222/experiment_summary.json`。
- Store 位于持久化路径（非 `/tmp`），但正式归档/脱敏与训练导出仍需单独批准；本轮未做。全量双模与冻结审计结果以测试日志为准；如出现环境类失败（如沙箱 loopback socket）另行注明，不混入业务结论。
- 计算更正记录（离线，无新增 HTTP/模型调用）：等价检查器：whole-plan concept coverage checker re-applied offline; no new HTTP/model calls；错误事实代理：negation-aware check applied offline (FNV "不依赖内置 hash()" no longer mislabelled as wrong fact); no new HTTP/model calls。这些更正只影响分析/评分字段，不改变已发出的 39 次 HTTP 调用、Token 账本或任何模型输出。
- 已知任务层面偏离：`cp:legacy_binding_counts` 因 L1 blocking hole 未进入 N/D/T；`cp:longest_common_run` 的 T 转换 Schema 失败（修复拒绝）；`cp:safe_relative` 未出现真实 `abstained=true`。这些均按原样记录，未通过改题或额外重试掩盖。
