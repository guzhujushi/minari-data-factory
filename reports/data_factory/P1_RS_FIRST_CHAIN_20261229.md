# P1-02e Rust 首链与发布前演练

**PASS。** Rust completion 与 repair 均通过本地离线夹具验收。常模 **20/20**，耗时 72.352 秒。优化模 **20/20**，耗时 72.334 秒。双模均为 0 失败、0 错误、0 跳过。演练审批只在夹具中模拟，`training_eligible`、`production_enabled`、`formal_export_enabled` 均为 `false`。真实 API 与教师调用为 0。

依据为 `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §6.2、§8 Rust 和 §9.1 的 P0-05、P0-06、P1-02。下表符号均位于 `data_factory/rust_first_chain.py`，断言见 `tests/test_p1_rust_first_chain.py`。

| 门禁或演练 | 验收证据 |
|---|---|
| Profile 绑定 | `_profile_gate` 返回 `PROFILE_BOUND`。其他语言、伪 profile、规则摘要不符分别返回 `LANGUAGE_CONFLICT`、`UNREGISTERED_PROFILE`、`PROFILE_MISMATCH`。 |
| 两链独立 | `_chain_criterion_gate` 对缺续写或修复判据分别返回 `CONTINUATION_CRITERION_MISSING`、`REPAIR_CRITERION_MISSING`，相应链为 `PENDING`，另一链通过。 |
| RS1–6 | `_rs_acceptance_gate` 复用 `data_factory/rs1_6_acceptance.py::check_acceptance`。六组错误变体均被拒，逐项删证均返回 `RS_EVIDENCE_MISSING`，无工具链返回 `RS_TOOLCHAIN_UNAVAILABLE`，未知链名、用例、证据和候选均显式拒绝。 |
| 仓库与工具链 | `_real_repo_gate` 只读核对 `37c9c88` 中的 Git blob 和字节区间，用该片段组装临时无依赖 crate。rustc/Cargo 1.75.0 在 `x86_64-unknown-linux-gnu` 执行锁定离线 metadata/check/test。补全原版在双溢出配置通过，修复原版在两配置均复现独立测试失败。两条候选各通过 2 次独立测试。错误候选和 blob 不符分别返回 `CARGO_TEST_FAILED`、`REPO_BINDING_MISMATCH`。 |
| 泄漏与隔离 | `_leakage_isolation_gate` 通过 `LEAKAGE_ISOLATION_CLEAR`，并检出 `ANSWER_LEAK`、`EXCLUSION_MATCH`、`ISOLATION_CONFLICT`。 |
| 策略 | `_production_gate` 复用 `data_factory/production_policy.py::decide`，返回 `PRODUCTION_CLOSED`，正式清单为 `None`。申请打开开关返回 `FORMAL_SWITCH_FORBIDDEN`。 |
| 迁移与导出消费 | `migrate_legacy_rows` 各桶 1 条、合计 5 条，原输入未改，第二次内容键相同，金样 1/1。JSONL 消费 5/5。篡改一行后 4 通过、1 拒绝，原因 `ROW_DIGEST_MISMATCH`。未知桶、未知清单字段和畸形行均拒绝。 |
| 撤回与回退 | `run_rehearsal` 复用 `data_factory/pre_release_rehearsal.py::ReleaseLedger`。内存历史保留，撤回版本 5/5 拒绝消费，回退后上一有效版本 5/5 可消费。 |
| 成本与人审 | `run_rehearsal` 对账 5 个样本、18 个输入 token、12 个输出 token、13 个夹具成本单位。多报 1 个 token 得 `COST_TOTAL_MISMATCH`。无审批得 `PENDING_HUMAN_REVIEW`，模拟审批得 `REHEARSAL_APPROVED`，正式开关仍关闭。 |

## 对 BIR/BCS 机制的改动

`_rs_acceptance_gate` 读取既有 RS 交接结果和义务。BIR、BCS、Primitive、lw/0.1 机制及冻结文件未改动。

## 改动与验证范围

新增 Rust 首链模块、定向测试和本报告。测试文件新增 20 项，既有测试未修改，未跳过或放宽断言。按本工单只运行 `.venv-df/bin/python -B -m unittest tests.test_p1_rust_first_chain` 及其 `-O` 模式，全量、D1/D2 和冻结审计未运行。结论限于受信本地夹具与内存发布演练。
