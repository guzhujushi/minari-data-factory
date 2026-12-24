# lw/0.1 N/D/T entry-03 隔离诊断实验结果（2026-12-24）

## 结论

阶段1诊断模式已离线 PASS 并推送（`3b8356b`）：`--diagnostic-clause-coverage` 默认关，开启后仅 `LIGHTWEIGHT_UNCOVERED_ENSURE` / `LIGHTWEIGHT_DO_ACCEPTANCE` 两类引用覆盖降为诊断，其余硬门禁、严格默认、`lw_handoff_01` Schema 不变，`training_eligible=false`。

阶段2 entry-03（`lw-ndt-20261224-entry-03`，诊断开、付费修复关、上限 48）终局 **BLOCKED（probe_gate_blocked）**：探针门禁因 `systemic_schema_failure:T:L2`（T L2 2/2 Schema 失败）停机，只跑 2 道探针题，其余 4 题（含信息缺失题 `cp:exclusion_table_missing_fact`）`NOT_RUN_PROBE_GATE`，未自行重跑。

**模型口径异常（待用户拍板）**：summary 记 `models.school=deepseek-chat`（env default_model 为 `qwen3.8-27b`），entry-02 为 `qwen3.8-27b`。与「示范模型统一学校 Qwen3.8-27B、DeepSeek 只作兜底/修复」口径不符，本轮结果不能与 entry-02 作同模型对照；原因未查（不读密钥值），重跑与否等用户决定。

## 逐题（探针 2 题 x N/D/T）

| 任务 | N | D | T |
|---|---|---|---|
| `ablation:acl_decision` | BUSINESS_FAILED，首过断言 5/12 | SCHEMA_REJECTED：L2 `SCHEMA_TYPE`（`$.steps[0].checks[0]` 为对象非字符串） | SCHEMA_REJECTED：L2 转换 `LIGHTWEIGHT_UNCOVERED_EFFECT` |
| `ablation:fnv1a_shard` | COMPLETED，11/11 | SCHEMA_REJECTED：L2 严格校验通过（ensures 8/8 引用、无缺失），到 L3 后 `PLAN_ACCOUNTABILITY_MISSING` | SCHEMA_REJECTED：L2 转换 `LIGHTWEIGHT_UNCOVERED_EFFECT` |

首过：N 1/2（断言合计 16/23），D 0/2，T 0/2。

## 严格校验 vs 诊断放行

诊断放行实际触发 **0 次**：本轮 D/T 拒因（checks 类型错误、未覆盖 effect、L3 accountability）均属诊断范围外的硬门禁，照常阻断——隔离边界按设计生效，但 ensures 引用覆盖问题本轮未被测到。`l2_original` 仅 D/fnv 有完整记录（严格通过、missing_ensures=[]、do_without_acceptance=[]），其余 D/T 为严格拒因记录、clause_coverage 为 null；`l3_compensation_outcome.reached` 仅 D/fnv 为 true（status null，未形成补偿结论），其余 false。

## 四类错误统计

| 组 | 推理遗漏代理 | T 语义表达错误 | 引用声明错误 | L3 最终实现错误 |
|---|---:|---:|---:|---:|
| N | 1 | 0 | 0 | 1 |
| D | 0 | 0 | 0 | 0 |
| T | 0 | 0 | 0 | 0 |

D/T 的 Schema 拒因不计入四类；代理/信号需逐条人工归因。

## 预算

HTTP 11/48（共享 L1 2、N 4、D 3、T 2），无 429/基础设施事件，付费修复 DISABLED。Token 实际合计 56063（共享 L1 5190、N 28958、D 13077、T 8838）。`training_eligible=false`，正式导出关闭；runs/ 原始 Store 未提交。

## 待用户拍板

1. 模型为何为 deepseek-chat、是否修正后以 qwen3.8-27b 重跑 entry-03（新 run_id）。
2. T 两题同挂 `LIGHTWEIGHT_UNCOVERED_EFFECT`、D checks 类型与 L3 accountability 三处硬门禁失败，是否先做提示词/校验侧最小修复再跑。
