# 旧数据审查（v0.2 递归分解口径）2026-12-29

范围：48 个 Store（reports/data_factory/runs/** 与 tmp/** 的 index.sqlite），共 4786 条 records；仅 trial7 有 role_work（73 项 / 17 任务）。

## 鉴定结论
- 全部既有轨迹为扁平 L0→L1→L2→L3 整题交接：抽查 trial7 每任务 distinct node_id 恒为 1，无子节点、无依赖边、无同节点多轮 L2。
- 按 docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md v0.2 §4 旧数据鉴定：统一标记 missing_local_trace，不用于核心递归分解/多轮推理/节点恢复正监督；整题 PASS 不补足此缺口。
- 可保留用途：题源与契约/证据材料（重新生产时实际执行新分解链路）、门禁与验证机制回归、教师单步能力对照基线。禁止事后切割冒充推理轨迹。
- training_eligible=false 全程未变，无已准入训练数据被污染。

## 数量分布（records）
- trial7-comprehensive-20261227/store: 1179（role_work 73，任务 17）
- tmp/trial-production-20261220/store: 1022
- lw-d-trial10 两跑: 528 + 321
- bidirectional-recovery 四跑: 134 + 122 + 131 + 28
- lw-ndt entry-01~07（D/N/T/shared-L1）: 合计约 1100
- l2-ndt-20261222: 265；lw-d-production-smoke 两跑: 123
- 其余 private/vault 空库: 0
