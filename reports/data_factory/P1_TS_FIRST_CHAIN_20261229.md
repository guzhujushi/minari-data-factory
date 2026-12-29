# P1-04e TypeScript 首链与发布前演练

**PASS。** Completion 与 repair 均通过本地单包验证及发布前演练。常模 23/23，`-O` 23/23，均零跳过。本次使用本地 fixture，真实教师和 API 调用均为 0。训练资格、生产和正式导出开关始终为 false。

| 门禁 | 结果与代码证据 |
|---|---|
| Profile 身份与绑定 | `data_factory/typescript_first_chain.py` 的 `_select_profile` 使用 `requested_language=ts.LANGUAGE` 和 `validate_typescript_row_binding`。非 TS 返回 `LANGUAGE_CONFLICT`，伪造 Profile 返回 `UNREGISTERED_PROFILE`。 |
| 双链判据 | 同文件 `_check_criterion` 用 `criteria.get(chain)` 取本链判据。分别删去 completion 或 repair 判据，两种情况下均只有对应链返回 `CHAIN_CRITERION_MISSING`，另一链通过。 |
| TS1–6 | 同文件 `_check_acceptance` 调用 `acceptance.check_acceptance`。六例正向验证通过，六种可执行错误变体均命中预期差异。六种删证返回 `TS_EVIDENCE_MISSING`，未知项返回 `UNKNOWN_CASE` 或 `UNKNOWN_EVIDENCE`，模拟缺 Node 返回 `TOOLCHAIN_UNAVAILABLE`。 |
| 本地仓库验证 | 同文件 `_check_repository` 调用 `ts.run_typescript_validation`。TypeScript 5.9.3 和 Node 22.24.0 实跑，两链各自编译、发射、独立 Node 测试均通过。修复前能编译、发射且回归测试失败，源摘要漂移返回 `REPO_BINDING_MISMATCH`。仓库身份使用本地包内容摘要，也验证了遮蔽区域可恢复。 |
| 泄漏与隔离 | 同文件 `_check_isolation` 调用 `table.matches` 和 `fim.assign_groups`。目标答案进入可见上下文、同源区间跨 split、命中排除表，分别返回 `ANSWER_LEAK`、`ISOLATION_CONFLICT`、`EXCLUSION_MATCH`。 |
| 生产策略 | 同文件 `run_chain` 调用 `production_policy.decide(..., production_enabled=False)`，返回 `PRODUCTION_CLOSED`，正式清单为空。强行打开生产开关返回 `FORMAL_SWITCH_FORBIDDEN`。 |

| 演练项 | 结果与代码证据 |
|---|---|
| 只读迁移 | `data_factory/typescript_first_chain.py` 的 `run_rehearsal` 记录 `migration_replay`。旧版可用、仅重投影、待复验、需重采、隔离各 1 行，原输入不变，两次内容键相同，2 个金样相符，未知桶返回 `UNKNOWN_BUCKET`。 |
| 逐行消费 | `consume_dry_run_jsonl` 调用同名 P0-06 接口。正常 5/5，改一行后 4/5 且该行返回 `ROW_DIGEST_MISMATCH`，未知清单格式也只拒绝该行。 |
| 撤回与回退 | `data_factory/pre_release_rehearsal.py` 的 `ReleaseLedger.retract_release` 和 `rollback_previous` 返回 `RELEASE_RETRACTED`、`ROLLBACK_SELECTED`。撤回版拒绝 5/5，历史保留，回退到上一有效版本后消费 5/5，未知撤回目标返回 `UNKNOWN_RELEASE`。 |
| 成本与人审 | 同文件 `reconcile_cost_ledger` 返回 `COST_RECONCILED`，固定账为 5 个样本、输入 15 token、输出 5 token、成本 10 fixture 单位，申报成本 11 返回 `COST_TOTAL_MISMATCH`。同文件 `evaluate_human_review` 无审批返回 `PENDING_HUMAN_REVIEW`，演练审批返回 `REHEARSAL_APPROVED`，三个正式开关仍为 false。 |

## 验收与改动范围

- `.venv-df/bin/python -B -m unittest tests.test_p1_typescript_first_chain`，23 项通过，175.902 秒。
- `.venv-df/bin/python -B -O -m unittest tests.test_p1_typescript_first_chain`，23 项通过，178.637 秒。
- 新增 `data_factory/typescript_first_chain.py` 与 `tests/test_p1_typescript_first_chain.py`。测试文件的 `FirstChainTests` 14 项、`RehearsalTests` 9 项。未修改、放宽或跳过既有测试。本单仅执行定向双模，未运行全量、D1/D2 或冻结审计。

## 对 BIR/BCS 机制的改动

无。首链复用 `data_factory/ts1_6_acceptance.py` 的 `check_acceptance` 和原有交接。BIR、BCS、Primitive 与 lw/0.1 冻结内容均无改动。
