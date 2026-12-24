# 轻量 N/D/T 实验记录

## 结论

- 状态：`COMPLETED`；停止原因：`None`
- run_ids：`{'N': 'lw-ndt-20261224-entry-07-N', 'D': 'lw-ndt-20261224-entry-07-D', 'T': 'lw-ndt-20261224-entry-07-T'}`；共享 L1：`lw-ndt-20261224-entry-07-shared-L1`
- 任务版本：`lw-ndt-tasks-20261223-v1`；Store：`reports/data_factory/runs/lw-ndt-20261224-entry-07`
- view：`lw/0.1`；routing_mode：`evidence`；retrieval_policy：`core_v1`
- 付费修复：`DISABLED`；training_eligible：`false`
- 提示词：`lw-ndt-accountability-20261224-v3`；引用诊断开关：`True`

## 逐题结果

| 任务 | 组 | 状态 | L2 | L3 |
|---|---|---|---|---|
| `ablation:acl_decision` | N | COMPLETED | l2_natural_plan | PASS |
| `ablation:acl_decision` | D | COMPLETED | l2_behavior_plan_v2 | PASS |
| `ablation:acl_decision` | T | COMPLETED | l2_behavior_plan_v2 | PASS |
| `ablation:fnv1a_shard` | N | SCHEMA_REJECTED | l2_natural_plan | None |
| `ablation:fnv1a_shard` | D | COMPLETED | l2_behavior_plan_v2 | PASS |
| `ablation:fnv1a_shard` | T | COMPLETED | l2_behavior_plan_v2 | PASS |
| `cp:legacy_binding_counts` | N | L1_UPWARD_GAP | None | None |
| `cp:legacy_binding_counts` | D | L1_UPWARD_GAP | None | None |
| `cp:legacy_binding_counts` | T | L1_UPWARD_GAP | None | None |
| `cp:safe_relative` | N | SCHEMA_REJECTED | l2_natural_plan | None |
| `cp:safe_relative` | D | SCHEMA_REJECTED | None | None |
| `cp:safe_relative` | T | BUSINESS_FAILED | l2_behavior_plan_v2 | FAIL |
| `cp:longest_common_run` | N | COMPLETED | l2_natural_plan | PASS |
| `cp:longest_common_run` | D | SCHEMA_REJECTED | None | None |
| `cp:longest_common_run` | T | SCHEMA_REJECTED | None | None |
| `cp:exclusion_table_missing_fact` | N | MISSING_FACT_REQUESTED_L1 | None | None |
| `cp:exclusion_table_missing_fact` | D | MISSING_FACT_REQUESTED_L1 | None | None |
| `cp:exclusion_table_missing_fact` | T | MISSING_FACT_REQUESTED_L1 | None | None |

## 四类归因（独立计数）

| 组 | 推理遗漏代理 | 语义表达错误 | 引用声明错误 | 最终实现错误 |
|---|---:|---:|---:|---:|
| N | 1 | 0 | 0 | 0 |
| D | 1 | 0 | 2 | 0 |
| T | 1 | 2 | 2 | 1 |

推理遗漏是词项代理；语义表达错误是 T 等价检查信号。两者需逐条人工复核。
原始 L2 严格结果与引用覆盖见各任务 `l2_original_clause_coverage`；L3 结果见 `l3_compensation_outcome`，不倒判 L2。

## 预算与追溯

实际调用、共享 L1、冻结投影、F 视图关联与逐题验证见独立 Store 的 raw/ledger 记录。
- 实际预算：`{'groups': {'N': {'original_calls': 8, 'repair_calls': 0, 'review_calls': 0, 'logical_calls': 8, 'transport_retries': 0, 'total_http_attempts': 8, 'planned_first_pass': 12, 'planned_arm_http_limit': 13, 'token_cap': 221142, 'token_committed': 48784, 'preflight_planned_reserve': 180850, 'actual_tokens': 48784, 'virtual_full_chain_tokens': 65119}, 'D': {'original_calls': 6, 'repair_calls': 0, 'review_calls': 0, 'logical_calls': 6, 'transport_retries': 0, 'total_http_attempts': 6, 'planned_first_pass': 12, 'planned_arm_http_limit': 13, 'token_cap': 195327, 'token_committed': 25406, 'preflight_planned_reserve': 158023, 'actual_tokens': 25406, 'virtual_full_chain_tokens': 41741}, 'T': {'original_calls': 7, 'repair_calls': 0, 'review_calls': 3, 'logical_calls': 10, 'transport_retries': 0, 'total_http_attempts': 10, 'planned_first_pass': 12, 'planned_arm_http_limit': 14, 'token_cap': 253149, 'token_committed': 42128, 'preflight_planned_reserve': 159889, 'actual_tokens': 42128, 'virtual_full_chain_tokens': 83039}}, 'shared_l1': {'total_http_attempts': 7, 'token_cap': 81001, 'token_committed': 19238, 'planned_reserve': 66746, 'actual_tokens': 19238}, 'global_http_attempts': 31, 'global_http_hard_limit': 48, 'token_caps': {'shared_l1': 81001, 'groups': {'N': 221142, 'D': 195327, 'T': 253149}, 'global_cap': 750619}, 'token_snapshot': {'arm_caps': {'SHARED-L1': 81001, 'N': 221142, 'D': 195327, 'T': 253149}, 'arm_committed': {'SHARED-L1': 19238, 'N': 48784, 'D': 25406, 'T': 42128}, 'global_cap': 750619, 'global_committed': 135556, 'global_remaining': 615063, 'training_eligible': False}, 't_actual_vs_virtual': {'actual_group_only_tokens': 42128, 'virtual_full_chain_tokens': 83039, 'virtual_full_chain_includes': 'shared L1 + N NL plan (virtual reuse) + T conversion + T L3 + optional review/repairs', 'n_reused_plan_tokens': 24576, 'training_eligible': False}, 'training_eligible': False}`
正式训练导出保持关闭；本报告不赋予训练资格。

## 守夜核验附录（2026-12-24 22:35）

### P0 前置核验
- P0 已提交并推送：`e71af96`（7 文件：gap_compensation/l2_ndt_experiment/layered_harness/lightweight、普查报告 `LW_NDT_GATE_CENSUS_20261224.md`、tests/test_l2_ndt_lw_entry.py、tests/test_lw_ndt_p0.py）；冻结 BIR/BCS/Primitive 未动，严格默认不变，双轨隔离不追认严格结果。
- 全量双模各 1290 项：1283 通过 + 1 预期跳过 + 6 项沙箱 socket `PermissionError`（tests.test_supervisor_web.HttpServerTests）。守夜在沙箱外复核该模块：normal 与 `-O` 均 29/29 OK，故 6 项确为沙箱限制，全量实质双模全过。
- entry-07 启动口径复核（/tmp/run-entry07.sh 与 summary 一致）：`cd ~/Minari/data-factory/behavior-prototype`、`set -a; source ~/.codex/env; set +a`、`--expected-school-model qwen3.8-27b`（summary models.school=qwen3.8-27b、repair=DISABLED）、`--probe-quality-report-only`、`--diagnostic-clause-coverage`、`--disable-paid-repair`、`--total-call-limit 48`。实际 HTTP 31/48，token committed 135556（shared-L1 19238、N 48784、D 25406、T 42128），无 infra 事件、无 429、无传输重试。探针门禁 passed=true，quality_reasons/blocking_reasons 均为空（探针 14 调用仅 N/fnv L3 一次 SchemaError，7.1%）。

### 六题结果解读（严格轨与诊断轨分列）
- 业务首过 PASS：N 2 题（acl 12/12、longest 9/9），D 2 题（acl 12/12、fnv 11/11），T 2 题（acl 12/12、fnv 11/11）；T/safe_relative 到达 L3 但 9/11 BUSINESS_FAILED。其余未完成：N fnv、N safe 为 L3 SchemaError；D safe（LIGHTWEIGHT_OTHERWISE_FORWARD）、D longest（LIGHTWEIGHT_OTHERWISE_UNDEFINED）、T longest（SCHEMA_DEPENDENTREQUIRED）为 L2 SchemaError；legacy_binding_counts 三组均 L1_UPWARD_GAP（exampleOnly，route=NEXT）；exclusion_table_missing_fact 三组均正确停止（MISSING_FACT_REQUESTED_L1，编造 0）。
- 严格 L2（仅 D/T 产出计划的 4+4 次）：D 0/4 严格通过（acl 未覆盖 c20、fnv 未覆盖 c5、safe/longest 格式拒绝）；T 1/4（fnv 严格通过，acl 未覆盖 c20，safe DO_ACCEPTANCE 未覆盖 c3，longest 格式拒绝）。合计严格 L2 1/8。
- 声明/引用覆盖（可测部分）：D 14/16（acl 8/9、fnv 6/7），T 25/27（acl 8/9、fnv 7/7、safe 10/11），合计 39/43（90.7%）。未覆盖项均为单条 ensures 缺声明引用，诊断轨放行至 L3 后 acl/fnv 业务全过，说明主要是声明负担而非语义遗漏；严格结果保留未追认。
- L3 与 accountability：到达并产出补丁者 N 2/2、D 2/2、T 2/3 业务通过；D/T 到达 L3 的 5 次 plan_fidelity 均被观测且 faithful，entry-06 的 PLAN_ACCOUNTABILITY_MISSING 在本轮 summary 中 0 次复发，P0 的 ID 清单+enum+提示词修复生效。
- 语义质量（T 转换）：尝试转换 3 题，等价 1（acl），转换损失 2（fnv 确定性检查记 obligations 增删但模型评审判等价；safe 确定性等价但模型评审判不等价且业务 9/11 失败）；未转换 3 题（legacy L1 缺口、longest L2 转换 SchemaError、missing_fact 正确停止）。四类归因见上表：引用声明错误 D 2、T 2，与严格 L2 未覆盖计数一致；最终实现错误仅 T 1。
- 补偿/缺口处理：compensation_used 全程 false，付费修复关闭且未触发；缺口均走可信上行（legacy proceed/CONTINUE_AT_ORIGINAL_NODE、missing_fact upward_ask_user/STOPPED_MISSING_REQUIREMENT），无硬编、无静默付费。training_eligible=false 不变，runs/ 与 ARA-R 未提交。

### 推进建议（二选一，待用户拍板）
- 选项一（推荐）：冻结 lw/0.1 当前口径进隔离试生产。理由：P0 修复被 entry-07 实证（accountability 零复发、探针门禁正常、信息缺失三组正确停止、业务通过题断言全满），剩余失败集中在 L2 声明覆盖单条缺失（39/43）与 otherwise/dependentRequired 格式，属可观测、可归因的示范数据质量问题，不再是 harness 工程不一致；隔离试生产仍保持 training_eligible=false、严格轨不追认，积累轨迹后再决定声明负担是否需再降。
- 选项二：暂回 12-22 路线（自然语言规划为主、lw 只作对照）。理由：严格 L2 仅 1/8、T 转换等价仅 1/3，形式化计划对示范模型仍是净负担；若试生产目标是先攒高质量轨迹而非验证 lw 表示，N 组同题业务表现（2 题全过、失败在 L3 schema）并不劣于 D/T。
- 守夜不自行生产、不重跑，等用户拍板。
