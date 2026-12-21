# L2 缺口六分类有界补偿、L3 计划保真交接与 C1/C2 对照实验（df-l2-gap-compensation）

- 日期：2026-12-22
- 工单：`df-l2-gap-compensation`（三张串行工单第 3 张；用户 2026-12-21 20:49 已批准）
- 状态：**FAIL（C2 六题回归未全通过）**；实验运行状态：`COMPLETED`
- 训练资格：所有记录保持 `training_eligible=false`；本实验不进入正式训练导出

## 0. 预算预计算（真实调用前写入）

- 任务数：6；组：C1, C2, NL；共享 L1 run_id：`df-l2-gap-20261221-shared-L1`。
- 全局真实调用硬上限：`112`（按每组配置计算合计 `112`，含共享 L1 修复/重试与每组修复/重试储备）。
- 说明：每个 HTTP 尝试（含传输/429 重试）计 1 次；共享 L1 每任务 1 次并复用给 C1/C2/NL，虚拟完整链路成本按每组各计一次 L1 用于对照；每组上限=实际 L2+L3 首过+补偿上限+修复上限+重试储备；全局硬上限另有约束。

| 组 | 每任务每层首过（虚拟） | 每任务每层实际 | 每任务补偿上限 | 修复上限 | 重试储备 | 实际硬上限 | 虚拟完整链路硬上限 |
|---|---|---|---:|---:|---:|---:|---:|
| `C1` | L1=1(复用), L2=1, L3=1 | L2=1, L3=1 | L2=1 | 6 | 6 | 30 | 36 |
| `C2` | L1=1(复用), L2=1, L3=1 | L2=1, L3=1 | L2=1 | 6 | 6 | 30 | 36 |
| `NL` | L1=1(复用), L2=1, L3=1 | L2=1, L3=1 | L2=1 | 6 | 6 | 30 | 36 |
| 共享 L1 | L1=6 | L1=6 | 0 | 6 | 10 | 22 | — |

- Token 上限：每组 `200000`，共享 L1 `100000`，全局 `700000`；目标口径为每次真实调用前核账。首次真实运行 C2 有一次越界调用，已在 8.1 节披露并修复调用前门禁。
- 续跑口径：同一 `run_id` 已完成的调用通过 TraceLedger 幂等键重放，不再次计数/不重发 HTTP；学校通道 429 按既有退避口径计数并在持续 429 时暂停，同 `run_id` 续跑，不无差别补跑。
- C0 不重跑：以历史 `/tmp/minari-df-l2-ablation-20261221/C` 作跨版本参考。

### 0.1 按组×层 Prompt Token 预估计（零 API；未含 L2/L3 实际输出）

| 组 | L1 估算（共享复用） | L2 估算 | L3 基础估算 | L2/L3 最大补全上限 |
|---|---:|---:|---:|---:|
| `C1` | 4,426（复用） | 25,540 | 14,674 | 49,152 |
| `C2` | 4,426（复用） | 48,510 | 14,674 | 49,152 |
| `NL` | 4,426（复用） | 14,778 | 14,036 | 49,152 |

## 1. 对照实验结果（n=6，仅描述性）

> 说明：n=6 为原消融开发回归题，样本小且题目已参与设计调整；以下数字只作描述性对照，不作统计显著性或泛化收益结论。C0 为历史跨版本参考，不重跑。

| 组 | 首过题通过 | 首过断言 | 修复后题通过 | 修复后断言 | 逻辑调用 | Token | 估算调用 | 传输/429 重试 | L2→L3 到达 | 计划保真 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `C1` | 5/6 | 61/73 | 5/6 | 64/73 | 14 | 139,532 | 1 | 0 | 6/6 | 6/6 |
| `C2` | 0/6 | 0/73 | 3/6 | 40/73 | 16 | 213,148 | 1 | 0 | 3/6 | 3/6 |
| `NL` | 5/6 | 64/73 | 6/6 | 73/73 | 13 | 89,545 | 0 | 0 | 6/6 | 6/6 |
| C0（历史，不重跑） | 0/6 | 0/73 | 0/6 | 0/73 | 12 | 50,190 | 1 | — | 0/6 | — |

## 2. 逐题结果（首过/修复后/到达 L3/补偿与保真）

| 题目 | C1 状态/断言 | C2 状态/断言 | NL 状态/断言 | C1/C2/NL L2→L3 | C1/C2 计划保真 |
|---|---|---|---|---|---|
| `ablation:uvarint_cursor` | COMPLETED / 首过 14/14 / 修复后 14/14 | COMPLETED / 首过 0/14 / 修复后 14/14 | COMPLETED / 首过 14/14 / 修复后 14/14 | 是/是/是 | True/True |
| `ablation:canonical_csv_row` | COMPLETED / 首过 12/12 / 修复后 12/12 | COMPLETED / 首过 0/12 / 修复后 12/12 | COMPLETED / 首过 12/12 / 修复后 12/12 | 是/是/是 | True/True |
| `ablation:fnv1a_shard` | COMPLETED / 首过 11/11 / 修复后 11/11 | SCHEMA_REJECTED / 首过 0/11 / 修复后 0/11 | COMPLETED / 首过 11/11 / 修复后 11/11 | 是/否/是 | True/False |
| `ablation:acl_decision` | BUSINESS_FAILED / 首过 0/12 / 修复后 3/12 | SCHEMA_REJECTED / 首过 0/12 / 修复后 0/12 | COMPLETED / 首过 3/12 / 修复后 12/12 | 是/否/是 | True/False |
| `ablation:semver_bump` | COMPLETED / 首过 14/14 / 修复后 14/14 | COMPLETED / 首过 0/14 / 修复后 14/14 | COMPLETED / 首过 14/14 / 修复后 14/14 | 是/是/是 | True/True |
| `ablation:window_max` | COMPLETED / 首过 10/10 / 修复后 10/10 | SCHEMA_REJECTED / 首过 0/10 / 修复后 0/10 | COMPLETED / 首过 10/10 / 修复后 10/10 | 是/否/是 | True/False |

## 3. 账本、预算与实际调用

| 范围 | run_id | 首过逻辑调用 | 修复 | 账本逻辑调用 | 传输/429 重试 | 总 HTTP 尝试 | 硬上限 | 上游 Token | 补全 Token | 总 Token | 估算调用 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 共享 L1 | `df-l2-gap-20261221-shared-L1` | 9 | 0 | 9 | 6 | 15 | 22 | 16432 | 6289 | 22721 | 3 |
| `C1` | `df-l2-gap-20261221-C1` | 13 | 1 | 14 | 0 | 14 | 30 | 120887 | 18645 | 139532 | 1 |
| `C2` | `df-l2-gap-20261221-C2` | 10 | 6 | 16 | 0 | 16 | 30 | 187222 | 25926 | 213148 | 1 |
| `NL` | `df-l2-gap-20261221-NL` | 12 | 1 | 13 | 0 | 13 | 30 | 74085 | 15460 | 89545 | 0 |

- 虚拟完整链路 Token（含每组各自复用共享 L1 的虚拟成本）：`C1` 156,958；`C2` 230,574；`NL` 106,971。
- 账本防重复：同一 run_id/Store 续跑重放已完成调用，不重复计费/不重发；实际总 HTTP 尝试 `58` / 硬上限 `112`。
- 停止/暂停原因：`无`；持续 429/传输故障时按既有口径暂停，同 run_id 续跑只补失败调用，不无差别重跑。

## 4. 缺口六分类与补偿（P0-4）

| 组 | 补偿决策数 | 补偿调用 | 模型声称被拒 | 运行时确认 | 六分类分布 |
|---|---:|---:|---:|---:|---|
| `C1` | 0 | 0 | 0 | 0 | VERIFICATION_GAP=1 |
| `C2` | 0 | 0 | 0 | 0 | 无 |
| `NL` | 0 | 0 | 0 | 0 | VERIFICATION_GAP=1 |

- 模型提报与运行时确认分离：每条补偿记录同时保存 `model_reported`（模型 gap 字段/信号）与 `runtime_evidence`/`confirmed_by_runtime`（projection、候选、验证、错误类型）；未获运行时确认的模型声称不自动获得失败类别或绕过安全。
- `INFRA_FAILURE` 仅由运行时传输/429/服务错误确认，按有界重试计数且 `counts_as_reasoning_error=false`；充分指定任务上模型声称缺需求/缺事实会被拒绝（`EVASION_REJECTED_TASK_FULLY_SPECIFIED`），相关记录 `supervision_label=evasion_not_training_positive`、`training_eligible=false`。

## 5. L3 计划保真交接（P0-6）

| 组 | 到达 L3 | 计划保真（faithful） | 接口已验证 | 采用 | 改造 | 未采用 | 偏离分类 |
|---|---:|---:|---:|---:|---:|---:|---|
| `C1` | 6/6 | 6/6 | 6/6 | 18 | 0 | 0 | 无 |
| `C2` | 3/6 | 3/6 | 3/6 | 9 | 0 | 0 | 无 |
| `NL` | 6/6 | 6/6 | 6/6 | 54 | 0 | 0 | 无 |

- 交接结构 `l3_plan_handoff_v1`：L1 目标/契约/约束、L2 计划、所选 Primitive 精确 ID/revision/契约摘要、待实现行为与 proposals、CP 编辑区域/base_hash、真实源码上下文、约束到验证项映射。
- 无 L3 到达记录时 `plan_handoff_report` 返回 `l3_arrived=false`、`interface_verified=false`，不宣称 L2→L3 接口已验证；需要改契约时 L3 必须上行，运行时拒绝静默改需求。

## 6. 失败路由与修复

| 组 | 路由数 | 修复尝试 | 修复复验通过 | 修复复验率 | 路由分布 |
|---|---:|---:|---:|---:|---|
| `C1` | 1 | 1 | 1 | 100.0% | category={'SCHEMA_FORMAT': 1}, route={'REPAIR_FORMAT': 1} |
| `C2` | 7 | 6 | 4 | 66.7% | category={'SCHEMA_FORMAT': 7}, route={'REPAIR_FORMAT': 7} |
| `NL` | 1 | 1 | 1 | 100.0% | category={'BUSINESS_SEMANTIC': 1}, route={'REPAIR_BUSINESS': 1} |

## 7. 结论与限制

- 本报告数字来自真实学校 Qwen 通道调用（仅 DeepSeek 作失败修复兜底），逐题轨迹/账本/Token 保存在 `/tmp/minari-df-l2-gap-20261221` 各 Store 的 SQLite/artifacts 与共享 L1 Store 中；均为 `training_eligible=false`。
- n=6 仅描述性：不宣称统计显著、不宣称对目标小模型的泛化收益；原六题已参与设计调整，不是无偏最终评测；C0 为历史跨版本参考。
- 本单未绑定、安装、晋升任何 Primitive；C2 的 Top-N 候选仅作计划参考（`binding_authorized=false`、`executable=false`），未修改冻结 `behavior_proto/` 目录或 `admitted` 字段。


## 8. 结论先行的更正与证据（2026-12-22 接续）

- **FAIL（六题对照质量门禁）**：实验调用已完成，C1 5/6、C2 3/6、NL 6/6；C2 的 `fnv1a_shard`、`acl_decision` 停在 L2 Schema/修复，`window_max` 已调用 L3 但输出 Schema 失败，且每题一次修复额度已用。依据：本报告第 1、2 节；`data_factory/l2_gap_experiment.py` 的 `_run_group_task` 原文 `if l2['error'] is not None:` 与 `if l3['error'] is not None:`。C0 是跨版本历史参考，n=6 只描述，不作统计显著性或泛化结论。
- **补偿路径本批未触发模型 gap**：第 4 节的补偿决策和调用均为 0；C1/NL 各有 1 次业务验证缺口分类。离线测试覆盖六分类及边界，不把未触发记为真实场景通过。依据：`data_factory/gap_compensation.py` 的 `classify_gap`、`GapCompensationController.decide`；`tests/test_l2_gap_compensation.py` 的 `test_six_categories_runtime_confirmation_and_model_distinction`、`test_bounded_compensation_duplicates_budgets_and_infra_retries`。
- **L3 接口证据**：C1/NL 各 6/6、C2 3/6 有有效 L3 消费与保真记录；C2 另有 `window_max` 的 L3 调用，但 Schema 失败，不能算接口验证。第 1、2、5 节的“L2→L3 到达”采用**有效消费记录**口径，若只数实际 L3 调用则 C2 是 4/6。依据：`data_factory/l3_plan_handoff.py` 的 `plan_handoff_report` 无消费记录分支原文 `reason='NO_L3_ARRIVAL_RECORD'`、`interface_verified=False`；`data_factory/layered_harness.py` 的 `record_l3_plan_consumption` 写入 `l3-plan-arrival` 和 `l3-plan-consumption`。

### 8.1 续跑账本与阻断事实

- 接续前 C1 `acl_decision` L2 original attempt=1 为 `IN_FLIGHT`，原进程已终止，无法确认服务端是否完成或计费。核对无存活实验进程后，将该 claim 记为 `INFRASTRUCTURE_ERROR`、`interrupted-unknown-outcome`，Token 记为**未知**（账本数值 0 仅是无 usage 占位，不能解释为免费），计入一次 HTTP 尝试；attempt=2 为新调用。依据：`data_factory/trace_ledger.py` 的 `TraceLedger.claim` 原文 `return {"state": "in_flight"...}`、`TraceLedger.finish`；`data_factory/layered_harness.py` 的 `StatelessRoleInvoker.invoke` 原文 `refusing to duplicate model call`；C1 Store 的 `trace_calls`。
- C2 `fnv1a_shard` L2 repair attempt=2 原有 `PROVIDER_ERROR`，来源为 `/tmp/df-l2-gap.log` 中 DeepSeek `402 Payment Required: Insufficient Balance`。该已完成调用按键重放，未重发同一次修复；任务保持 `SCHEMA_REJECTED`。C2 `acl_decision` 的 L2 修复为 `REJECTED`；`window_max` 的 L2 修复为 `VERIFIED`，随后 L3 Schema 失败，第二次修复被每题上限阻止。依据：C2 Store 的 `trace_calls`；`data_factory/repair_wiring.py` 的 `RepairBridge.maybe_repair` 原文 `status='PROVIDER_ERROR', verified=False`。
- v2 上限为全局 112、共享 L1 22、每组 30 次；真实累计 58 次（15+14+16+13），按所有历史及接续调用计算。接续时修复了 `data_factory/l2_gap_experiment.py` 的 `run_experiment` 全局预算恢复：原 `GlobalAttemptBudget.restore` 只枚举旧 A/B/C，现显式恢复 `SHARED-L1`、C1、C2、NL；`tests/test_l2_gap_compensation.py::test_resume_replays_completed_calls_with_zero_new_http` 增加全局总数等于各组之和的断言。原报告自动渲染的 22 是接续新增调用数，已更正为 58。第 3 节每组表为累计数。
- 接续重放发现同一题的中断 attempt 后接 Schema 失败且修复成功时，`_resolve_layer_attempt` 会错误回到中断 attempt；已改为重放后一 attempt，新增 `test_resume_replays_schema_failure_after_interrupted_attempt`。`run_experiment` 还在真实 HTTP 预算 `consume` 处通过 `ExperimentBudget.consume` 检查每组与全局 Token，上限后允许已完成调用重放、阻止新请求。修复后同 run_id 复验为 `COMPLETED`，C1/C2/NL 新 HTTP 尝试各 0，全局累计仍为 58。依据：`/tmp/df-l2-gap-replay-verified-20261222.log` 的 `status`、`resume.new_http_attempts`、`actual_budget.global_http_attempts`。
- 已记录 Token 累计 464,946。**预算违规**：C2 `window_max` 的 L2 修复完成后累计已为 201,023，超过每组 200,000；旧逻辑只在每题开始检查，仍发出了该题 L3（12,125 Token），最终为 213,148。新 `ExperimentBudget.consume` 已将检查移到每次 HTTP 预留处；已有越界调用保留在账本，不抹除、不重计费，也不把它算成合规预算内证据。第 3 节的 1 次 C2 估算调用包含 402 的缺失 usage；中断调用未知用量未计入。全局已记录 Token 低于 700,000。依据：`data_factory/l2_gap_experiment.py` 的 `ExperimentBudget.consume` / `run_experiment`；C2 Store `trace_calls` 按 `started_at` 累计。

### 8.2 改动与允许文件

- 允许文件：`data_factory/gap_compensation.py`、`data_factory/l3_plan_handoff.py`、`data_factory/l2_gap_experiment.py`、`data_factory/layered_harness.py`、`tests/test_l2_gap_compensation.py`、`prompts/layered_harness/L2.md`、`prompts/layered_harness/L3.md`、本报告。`docs/ARA-R-proposal-20261217.md` 未触碰；未暂存、未提交、未推送。
- `data_factory/gap_compensation.py` 的 `classify_gap` / `GapCompensationController.decide` 实现模型提报与运行时确认分离、六分类、预算/重复检测/结束状态；`data_factory/l3_plan_handoff.py` 的 `build_l3_plan_handoff` / `audit_l3_plan_fidelity` 实现结构化交接及采用记录；`data_factory/layered_harness.py` 的 `StatelessRoleInvoker.invoke` / `LayeredRuntime.record_l3_plan_consumption` 接入校验、轨迹与 L3 消费；`data_factory/l2_gap_experiment.py` 的 `run_experiment` / `render_report` 执行对照并修复接续账本；两层 prompt 同步模型输出要求。
- **对 BIR/BCS 机制的改动：无。** 原严格路径和冻结语义未修改；轻量计划与保真字段只用于 Teacher Harness。`data_factory/l2_gap_experiment.py` 的 `_record_plan_handoff` 原文 `binding_authorized=False, executable=False, training_eligible=False`；本轮没有 Primitive 绑定、安装或晋升。

### 8.3 测试改动与验收

- 测试改动：新增 `tests/test_l2_gap_compensation.py` 19 项，覆盖六分类、补偿上限与重复、L3 交接/保真、C1/C2/NL fixture、同 run_id 重放与 429；接续时加全局预算恢复断言、中断后 Schema 修复重放用例、Token 调用前预留门禁用例。未跳过本单测试，未放宽断言。
- 最终定向 **19/19 OK**（`/tmp/df-l2-gap-target-acceptance-20261222.log`）；D1/D2 **6/6 OK**（`/tmp/df-l2-gap-d1d2-20261222.log`，本仓库该命令当前总计 6 项）。最终全量常模 **1143 项 OK、skipped=1**，`-O` **1143 项 OK、skipped=1**，均退出码 0（`/tmp/df-l2-gap-full-normal-acceptance-20261222.log`、`/tmp/df-l2-gap-full-opt-acceptance-20261222.log`）。全量套件内的冻结检查未报违规，按仓库规则记 **0 违规**；本轮未出现 `test_supervisor_web` socket/PermissionError。跳过数与仓库既定 DF_T21 口径一致。补丁前的 1141 项双模通过记录不作最终验收数字。

### 8.4 未尽事项

- C2 的三题 Schema/修复失败需要归因、修正后另轮实验；本次不无限重试，不以 NL 或 C1 的成功代替 C2 成功。
- 本批只有原六题开发回归；规格第 6 节建议的真实 CP 新样本及独立评测尚未运行，因此不能据此认定扩大生产门禁通过。
- `/tmp` Store 和日志可能随重启消失；正式保存前须按来源及脱敏规则归档，本轮未做正式训练导出。
