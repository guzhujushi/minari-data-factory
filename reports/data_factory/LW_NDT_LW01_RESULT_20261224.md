# 轻量 N/D/T 实验记录

## 结论

- 状态：`BLOCKED`；停止原因：`probe_gate_blocked`
- run_ids：`{'N': 'lw-ndt-20261224-entry-02-N', 'D': 'lw-ndt-20261224-entry-02-D', 'T': 'lw-ndt-20261224-entry-02-T'}`；共享 L1：`lw-ndt-20261224-entry-02-shared-L1`
- 任务版本：`lw-ndt-tasks-20261223-v1`；Store：`reports/data_factory/runs/lw-ndt-20261224-entry-02`
- view：`lw/0.1`；routing_mode：`evidence`；retrieval_policy：`core_v1`
- 付费修复：`DISABLED`；training_eligible：`false`

## 逐题结果

| 任务 | 组 | 状态 | L2 | L3 |
|---|---|---|---|---|
| `ablation:acl_decision` | N | COMPLETED | l2_natural_plan | PASS |
| `ablation:acl_decision` | D | SCHEMA_REJECTED | None | None |
| `ablation:acl_decision` | T | SCHEMA_REJECTED | None | None |
| `ablation:fnv1a_shard` | N | COMPLETED | l2_natural_plan | PASS |
| `ablation:fnv1a_shard` | D | SCHEMA_REJECTED | None | None |
| `ablation:fnv1a_shard` | T | SCHEMA_REJECTED | None | None |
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

## 预算与追溯

实际调用、共享 L1、冻结投影、F 视图关联与逐题验证见独立 Store 的 raw/ledger 记录。
- 实际预算：`{'groups': {'N': {'original_calls': 4, 'repair_calls': 0, 'review_calls': 0, 'logical_calls': 4, 'transport_retries': 0, 'total_http_attempts': 4, 'planned_first_pass': 12, 'planned_arm_http_limit': 13, 'token_cap': 221142, 'token_committed': 28366, 'preflight_planned_reserve': 180850, 'actual_tokens': 28366, 'virtual_full_chain_tokens': 33903}, 'D': {'original_calls': 2, 'repair_calls': 0, 'review_calls': 0, 'logical_calls': 2, 'transport_retries': 0, 'total_http_attempts': 2, 'planned_first_pass': 12, 'planned_arm_http_limit': 13, 'token_cap': 180142, 'token_committed': 7375, 'preflight_planned_reserve': 148362, 'actual_tokens': 7375, 'virtual_full_chain_tokens': 12912}, 'T': {'original_calls': 2, 'repair_calls': 0, 'review_calls': 0, 'logical_calls': 2, 'transport_retries': 0, 'total_http_attempts': 2, 'planned_first_pass': 12, 'planned_arm_http_limit': 14, 'token_cap': 229480, 'token_committed': 8687, 'preflight_planned_reserve': 150030, 'actual_tokens': 8687, 'virtual_full_chain_tokens': 29358}}, 'shared_l1': {'total_http_attempts': 4, 'token_cap': 81001, 'token_committed': 27121, 'planned_reserve': 66746, 'actual_tokens': 5537}, 'global_http_attempts': 12, 'global_http_hard_limit': 48, 'token_caps': {'shared_l1': 81001, 'groups': {'N': 221142, 'D': 180142, 'T': 229480}, 'global_cap': 711765}, 'token_snapshot': {'arm_caps': {'SHARED-L1': 81001, 'N': 221142, 'D': 180142, 'T': 229480}, 'arm_committed': {'SHARED-L1': 27121, 'N': 28366, 'D': 7375, 'T': 8687}, 'global_cap': 711765, 'global_committed': 71549, 'global_remaining': 640216, 'training_eligible': False}, 't_actual_vs_virtual': {'actual_group_only_tokens': 8687, 'virtual_full_chain_tokens': 29358, 'virtual_full_chain_includes': 'shared L1 + N NL plan (virtual reuse) + T conversion + T L3 + optional review/repairs', 'n_reused_plan_tokens': 15134, 'training_eligible': False}, 'training_eligible': False}`
正式训练导出保持关闭；本报告不赋予训练资格。
