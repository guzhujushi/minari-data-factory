# 轻量 N/D/T 实验记录

## 结论

- 状态：`BLOCKED`；停止原因：`probe_gate_blocked`
- run_ids：`{'N': 'lw-ndt-20261224-entry-06-N', 'D': 'lw-ndt-20261224-entry-06-D', 'T': 'lw-ndt-20261224-entry-06-T'}`；共享 L1：`lw-ndt-20261224-entry-06-shared-L1`
- 任务版本：`lw-ndt-tasks-20261223-v1`；Store：`reports/data_factory/runs/lw-ndt-20261224-entry-06`
- view：`lw/0.1`；routing_mode：`evidence`；retrieval_policy：`core_v1`
- 付费修复：`DISABLED`；training_eligible：`false`
- 提示词：`lw-ndt-handoff-parity-20261224-v2`；引用诊断开关：`True`

## 逐题结果

| 任务 | 组 | 状态 | L2 | L3 |
|---|---|---|---|---|
| `ablation:acl_decision` | N | BUSINESS_FAILED | l2_natural_plan | FAIL |
| `ablation:acl_decision` | D | SCHEMA_REJECTED | l2_behavior_plan_v2 | None |
| `ablation:acl_decision` | T | SCHEMA_REJECTED | l2_behavior_plan_v2 | None |
| `ablation:fnv1a_shard` | N | COMPLETED | l2_natural_plan | PASS |
| `ablation:fnv1a_shard` | D | SCHEMA_REJECTED | l2_behavior_plan_v2 | None |
| `ablation:fnv1a_shard` | T | SCHEMA_REJECTED | l2_behavior_plan_v2 | None |
| `cp:legacy_binding_counts` | N | NOT_RUN_PROBE_GATE | None | None |
| `cp:legacy_binding_counts` | D | NOT_RUN_PROBE_GATE | None | None |
| `cp:legacy_binding_counts` | T | NOT_RUN_PROBE_GATE | None | None |
| `cp:safe_relative` | N | NOT_RUN_PROBE_GATE | None | None |
| `cp:safe_relative` | D | NOT_RUN_PROBE_GATE | None | None |
| `cp:safe_relative` | T | NOT_RUN_PROBE_GATE | None | None |
| `cp:longest_common_run` | N | NOT_RUN_PROBE_GATE | None | None |
| `cp:longest_common_run` | D | NOT_RUN_PROBE_GATE | None | None |
| `cp:longest_common_run` | T | NOT_RUN_PROBE_GATE | None | None |
| `cp:exclusion_table_missing_fact` | N | NOT_RUN_PROBE_GATE | None | None |
| `cp:exclusion_table_missing_fact` | D | NOT_RUN_PROBE_GATE | None | None |
| `cp:exclusion_table_missing_fact` | T | NOT_RUN_PROBE_GATE | None | None |

## 四类归因（独立计数）

| 组 | 推理遗漏代理 | 语义表达错误 | 引用声明错误 | 最终实现错误 |
|---|---:|---:|---:|---:|
| N | 0 | 0 | 0 | 1 |
| D | 1 | 0 | 1 | 0 |
| T | 1 | 2 | 2 | 0 |

推理遗漏是词项代理；语义表达错误是 T 等价检查信号。两者需逐条人工复核。
原始 L2 严格结果与引用覆盖见各任务 `l2_original_clause_coverage`；L3 结果见 `l3_compensation_outcome`，不倒判 L2。

## 预算与追溯

实际调用、共享 L1、冻结投影、F 视图关联与逐题验证见独立 Store 的 raw/ledger 记录。
- 实际预算：`{'groups': {'N': {'original_calls': 4, 'repair_calls': 0, 'review_calls': 0, 'logical_calls': 4, 'transport_retries': 0, 'total_http_attempts': 4, 'planned_first_pass': 12, 'planned_arm_http_limit': 13, 'token_cap': 221142, 'token_committed': 30089, 'preflight_planned_reserve': 180850, 'actual_tokens': 30089, 'virtual_full_chain_tokens': 35784}, 'D': {'original_calls': 4, 'repair_calls': 0, 'review_calls': 0, 'logical_calls': 4, 'transport_retries': 0, 'total_http_attempts': 4, 'planned_first_pass': 12, 'planned_arm_http_limit': 13, 'token_cap': 194908, 'token_committed': 19391, 'preflight_planned_reserve': 157596, 'actual_tokens': 19391, 'virtual_full_chain_tokens': 25086}, 'T': {'original_calls': 4, 'repair_calls': 0, 'review_calls': 0, 'logical_calls': 4, 'transport_retries': 0, 'total_http_attempts': 4, 'planned_first_pass': 12, 'planned_arm_http_limit': 14, 'token_cap': 252742, 'token_committed': 21547, 'preflight_planned_reserve': 159462, 'actual_tokens': 21547, 'virtual_full_chain_tokens': 42698}}, 'shared_l1': {'total_http_attempts': 3, 'token_cap': 81001, 'token_committed': 16487, 'planned_reserve': 66746, 'actual_tokens': 5695}, 'global_http_attempts': 15, 'global_http_hard_limit': 48, 'token_caps': {'shared_l1': 81001, 'groups': {'N': 221142, 'D': 194908, 'T': 252742}, 'global_cap': 749793}, 'token_snapshot': {'arm_caps': {'SHARED-L1': 81001, 'N': 221142, 'D': 194908, 'T': 252742}, 'arm_committed': {'SHARED-L1': 16487, 'N': 30089, 'D': 19391, 'T': 21547}, 'global_cap': 749793, 'global_committed': 87514, 'global_remaining': 662279, 'training_eligible': False}, 't_actual_vs_virtual': {'actual_group_only_tokens': 21547, 'virtual_full_chain_tokens': 42698, 'virtual_full_chain_includes': 'shared L1 + N NL plan (virtual reuse) + T conversion + T L3 + optional review/repairs', 'n_reused_plan_tokens': 15456, 'training_eligible': False}, 'training_eligible': False}`
正式训练导出保持关闭；本报告不赋予训练资格。
