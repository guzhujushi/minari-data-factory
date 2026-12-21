# 四层 harness 新任务真实对照（df-layered-contrast）

- 日期：2026-12-21
- 范围：5 个全新后端小任务，逐题 L1→L2→L3；示范模型为 DeepSeek，配置只读取环境变量名 `DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL`（值不落盘、不进报告）
- 训练资格：`training_eligible=false`
- 状态：**COMPLETED**

## 三数结果

1. **SchemaError 率（分层）**：总体 `0/15`（0.0%；较试生产下降，基线 `30/86` = 34.9%）；分层：L1 `0/5`，L2 `0/5`，L3 `0/5`。
2. **UNKNOWN 触发数**：`0` 次（有效 blocking hole/gap 按角色调用计，正确上行，不计错误）。
3. **修复复验通过率**：`0/0`（N/A）。

> 口径：分母为实际首次发出的 L1/L2/L3 调用；分子为 `adapt_role_output`/`validate_role_output` 拒绝的首次输出（含 `SchemaError`、`LayeredSchemaError`、`LayeredAdaptationError`）。修复重试单独计入修复复验，不与首次 SchemaError 混算。真实调用总上限 60 次，本次未超限。

## 每题终局

| 题目 | 终局 |
| --- | --- |
| `contrast:rate_limit_remaining` | L1→L2→L3 均通过结构与 schema 校验（未做业务执行验证） |
| `contrast:linear_backoff_seconds` | L1→L2→L3 均通过结构与 schema 校验（未做业务执行验证） |
| `contrast:nonempty_header_present` | L1→L2→L3 均通过结构与 schema 校验（未做业务执行验证） |
| `contrast:batch_failure_count` | L1→L2→L3 均通过结构与 schema 校验（未做业务执行验证） |
| `contrast:worker_capacity_excess` | L1→L2→L3 均通过结构与 schema 校验（未做业务执行验证） |
