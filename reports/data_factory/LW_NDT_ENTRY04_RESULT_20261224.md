# 轻量 N/D/T 实验记录

## 结论

- 状态：`COMPLETED`；停止原因：`None`
- run_ids：`{'N': 'lw-ndt-20261224-entry-04-N', 'D': 'lw-ndt-20261224-entry-04-D', 'T': 'lw-ndt-20261224-entry-04-T'}`；共享 L1：`lw-ndt-20261224-entry-04-shared-L1`
- 任务版本：`lw-ndt-tasks-20261223-v1`；Store：`reports/data_factory/runs/lw-ndt-20261224-entry-04`
- view：`lw/0.1`；routing_mode：`evidence`；retrieval_policy：`core_v1`
- 付费修复：`DISABLED`；training_eligible：`false`
- 提示词：`lw-ndt-ensure-20261224-v1`；引用诊断开关：`True`

## 逐题结果

| 任务 | 组 | 状态 | L2 | L3 |
|---|---|---|---|---|
| `ablation:acl_decision` | N | BUSINESS_FAILED | l2_natural_plan | FAIL |
| `ablation:acl_decision` | D | SCHEMA_REJECTED | None | None |
| `ablation:acl_decision` | T | SCHEMA_REJECTED | None | None |
| `ablation:fnv1a_shard` | N | COMPLETED | l2_natural_plan | PASS |
| `ablation:fnv1a_shard` | D | STOPPED_MISSING_FACT | l2_behavior_plan_v2 | None |
| `ablation:fnv1a_shard` | T | STOPPED_MISSING_FACT | l2_behavior_plan_v2 | None |
| `cp:legacy_binding_counts` | N | L1_UPWARD_GAP | None | None |
| `cp:legacy_binding_counts` | D | L1_UPWARD_GAP | None | None |
| `cp:legacy_binding_counts` | T | L1_UPWARD_GAP | None | None |
| `cp:safe_relative` | N | SCHEMA_REJECTED | l2_natural_plan | None |
| `cp:safe_relative` | D | SCHEMA_REJECTED | None | None |
| `cp:safe_relative` | T | SCHEMA_REJECTED | None | None |
| `cp:longest_common_run` | N | COMPLETED | l2_natural_plan | PASS |
| `cp:longest_common_run` | D | STOPPED_MISSING_FACT | l2_behavior_plan_v2 | None |
| `cp:longest_common_run` | T | SCHEMA_REJECTED | None | None |
| `cp:exclusion_table_missing_fact` | N | MISSING_FACT_REQUESTED_L1 | None | None |
| `cp:exclusion_table_missing_fact` | D | MISSING_FACT_REQUESTED_L1 | None | None |
| `cp:exclusion_table_missing_fact` | T | MISSING_FACT_REQUESTED_L1 | None | None |

## 四类归因（独立计数）

| 组 | 推理遗漏代理 | 语义表达错误 | 引用声明错误 | 最终实现错误 |
|---|---:|---:|---:|---:|
| N | 2 | 0 | 0 | 1 |
| D | 2 | 0 | 1 | 0 |
| T | 1 | 1 | 0 | 0 |

推理遗漏是词项代理；语义表达错误是 T 等价检查信号。两者需逐条人工复核。
原始 L2 严格结果与引用覆盖见各任务 `l2_original_clause_coverage`；L3 结果见 `l3_compensation_outcome`，不倒判 L2。

## 预算与追溯

实际调用、共享 L1、冻结投影、F 视图关联与逐题验证见独立 Store 的 raw/ledger 记录。
- 实际预算：`{'groups': {'N': {'original_calls': 8, 'repair_calls': 0, 'review_calls': 0, 'logical_calls': 8, 'transport_retries': 0, 'total_http_attempts': 8, 'planned_first_pass': 12, 'planned_arm_http_limit': 13, 'token_cap': 221142, 'token_committed': 48206, 'preflight_planned_reserve': 180850, 'actual_tokens': 48206, 'virtual_full_chain_tokens': 64315}, 'D': {'original_calls': 6, 'repair_calls': 0, 'review_calls': 0, 'logical_calls': 6, 'transport_retries': 0, 'total_http_attempts': 6, 'planned_first_pass': 12, 'planned_arm_http_limit': 13, 'token_cap': 180938, 'token_committed': 21196, 'preflight_planned_reserve': 149086, 'actual_tokens': 21196, 'virtual_full_chain_tokens': 37305}, 'T': {'original_calls': 5, 'repair_calls': 0, 'review_calls': 1, 'logical_calls': 6, 'transport_retries': 0, 'total_http_attempts': 6, 'planned_first_pass': 12, 'planned_arm_http_limit': 14, 'token_cap': 230464, 'token_committed': 23302, 'preflight_planned_reserve': 150834, 'actual_tokens': 23302, 'virtual_full_chain_tokens': 63811}}, 'shared_l1': {'total_http_attempts': 7, 'token_cap': 81001, 'token_committed': 19012, 'planned_reserve': 66746, 'actual_tokens': 19012}, 'global_http_attempts': 27, 'global_http_hard_limit': 48, 'token_caps': {'shared_l1': 81001, 'groups': {'N': 221142, 'D': 180938, 'T': 230464}, 'global_cap': 713545}, 'token_snapshot': {'arm_caps': {'SHARED-L1': 81001, 'N': 221142, 'D': 180938, 'T': 230464}, 'arm_committed': {'SHARED-L1': 19012, 'N': 48206, 'D': 21196, 'T': 23302}, 'global_cap': 713545, 'global_committed': 111716, 'global_remaining': 601829, 'training_eligible': False}, 't_actual_vs_virtual': {'actual_group_only_tokens': 23302, 'virtual_full_chain_tokens': 63811, 'virtual_full_chain_includes': 'shared L1 + N NL plan (virtual reuse) + T conversion + T L3 + optional review/repairs', 'n_reused_plan_tokens': 24400, 'training_eligible': False}, 'training_eligible': False}`
正式训练导出保持关闭；本报告不赋予训练资格。
