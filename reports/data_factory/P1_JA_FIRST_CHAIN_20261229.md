# P1-03e Java 首链与发布前演练（2026-12-29）

**PASS。** 常模 20/20（43.545 秒），`-O` 20/20（86.320 秒），两模均为 0 失败、0 跳过。验收使用 `.venv-df/bin/python -B [-O] -m unittest tests.test_p1_java_first_chain`，范围为本单定向套件。全部数据为本地夹具，教师和真实 API 调用均为 0。训练资格、正式生产和正式导出三个开关均为 `false`。

| 门禁或演练 | 结果与依据 |
|---|---|
| Profile 身份 | `data_factory/java_first_chain.py` 的 `select_fixture_profile` 复用已注册 Java 选择，`run_chain` 调用行绑定。拒绝非 Java、伪 profile、错误规则摘要和冲突行绑定，门禁记录 `PROFILE_BOUND` 或具体拒因。 |
| 两链与 JA1–6 | `_criterion_gate` 按链返回 `CONTINUATION_CRITERION_MISSING` 或 `REPAIR_CRITERION_MISSING`，另一链照常通过，符合提案 P0-05「续写缺判据只关续写」。`_ja_gate` 复用 `ja1_6_acceptance.check_acceptance`。JA5 续写、JA4 修复通过，6/6 错误变体拒绝，6/6 删证为 `JA_EVIDENCE_MISSING`，未知链、用例、证据和候选显式拒绝。JA5 编译器解析的重载签名进入 L3 交接。 |
| 本地仓库与工具链 | `_fixture_objects` 从临时 Git tree/blob 回读夹具。该 tree 作为夹具快照标识，`_repo_gate` 核对绑定后用真实 JDK 21.0.13.1 编译。行为由独立 JA Probe 验证，范围限于依赖闭合的夹具。对象不符为 `FIXTURE_BINDING_MISMATCH`，缺工具为 `JAVA_TOOLCHAIN_UNAVAILABLE`，结论为 `PENDING`。 |
| 泄漏、隔离和策略 | `_leakage_gate` 拒绝答案出现在可见上下文、跨 split 同源及排除表命中。`_production_gate` 调用 `production_policy.decide` 得到 `PRODUCTION_CLOSED`，尝试开关返回 `FORMAL_EXPORT_FORBIDDEN`。 |
| 只读迁移 | `migrate_legacy_rows` 复用 P0-06「旧数据只读迁移」。五桶各 1 条，金样回放 1/1，两次执行的逐行与批次内容键相同，输入一致，未知桶为 `UNKNOWN_BUCKET`。 |
| 导出、撤回、回退 | `consume_dry_run_jsonl` 消费 5/5，改一行时通过 4、拒绝 1（`ROW_DIGEST_MISMATCH`）。未知或证据失效清单拒绝。`ReleaseLedger` 保留两个版本与四条事件，撤回版本 5/5 拒绝，回退版本 5/5 可消费。 |
| 成本和人审 | `reconcile_cost_ledger` 对出 3 条成本样本、13 输入 token、5 输出 token、7 个夹具成本单位，声明错账为 `COST_TOTAL_MISMATCH`。无审批为 `PENDING_HUMAN_REVIEW`，演练审批为 `REHEARSAL_APPROVED`，正式开关始终关闭。 |

## 对 BIR/BCS 机制的改动

BIR、BCS、Primitive 与 lw/0.1 零改动。`_ja_gate` 使用既有 `l3_handoff` 记录。

## 测试改动清单

仅新增 `tests/test_p1_java_first_chain.py` 的 20 项，既有测试零改动、断言零放宽。首轮修正语言名断言为注册表字面值 `Java`。并跑时常模曾在到达泄漏门前返回一次 `PENDING`，原因未证实，单项复跑和常模串行整组复跑均通过。
