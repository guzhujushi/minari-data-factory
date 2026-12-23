# 轻量 N/D/T 实验入口 preflight

## 结论

零真实 API 调用；仅冻结任务、视图、路由、检索、请求预算与独立路径。 这不是模型实验结果。

- run_id：`{'N': 'lw-ndt-20261223-entry-01-N', 'D': 'lw-ndt-20261223-entry-01-D', 'T': 'lw-ndt-20261223-entry-01-T'}`；共享 L1：`lw-ndt-20261223-entry-01-shared-L1`
- Store：`reports/data_factory/runs/lw-ndt-20261223-entry-01`；报告：`reports/data_factory/LW_NDT_ENTRY_PREFLIGHT_20261223.md`
- 任务版本：`lw-ndt-tasks-20261223-v1`；任务：`['ablation:acl_decision', 'ablation:fnv1a_shard', 'cp:legacy_binding_counts', 'cp:safe_relative', 'cp:longest_common_run', 'cp:exclusion_table_missing_fact']`
- view：`lw/0.1`；routing_mode：`evidence`；retrieval_policy：`core_v1`
- 学校模型：`qwen3.8-27b`；付费修复：`DISABLED`；training_eligible：`false`
- HTTP 硬上限：`48`；首过计划：`42`；Token 全局上限：`714669`

## 逐臂预算

| 臂 | HTTP 上限 | Token 上限 |
|---|---:|---:|
| SHARED-L1 | 8 | 81001 |
| N | 13 | 224046 |
| D | 13 | 180142 |
| T | 14 | 229480 |

## 验收边界

提示词与 Schema 由同一实验配置生成；正式请求仍在每次发送前按实际渲染文本预留 Token。
N 为自然语言对照；D/T 使用 lw/0.1 紧凑 BCS/Plan 与 L3 局部交接。
未执行真实模型调用，未生成正式训练导出。
