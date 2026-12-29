# P1-01e Go 首链与发布前演练验收

**PASS。** 常模 22/22（74.716 秒），`-O` 22/22（73.527 秒），两轮均无跳过。Go 1.22.2 运行本地单包 fixture；网络与教师调用均为 0。演练记录始终为 `training_eligible=false`、`production_enabled=false`、`formal_export_enabled=false`。

## 逐门结果

|门|结果与代码证据|
|---|---|
|身份绑定|两链均通过。 `data_factory/go_first_chain.py::_profile_gate` 返回 `PROFILE_BOUND`，拒绝非 Go、失配和非 Selection 输入。|
|链判据|同文件 `_chain_criterion_gate` 返回 `CONTINUATION_CRITERION_MISSING` 或 `REPAIR_CRITERION_MISSING`，对应链 PENDING，另一链实跑通过。|
|GO1–6|同文件 `_evaluate_go_acceptance` 返回 `GO1_6_ACCEPTED`。六例的八个确定错误变体均为 `GO1_6_VARIANT_REJECTED`，六种删证均为 `GO_EVIDENCE_REMOVED`，未执行相应探针。未知链、案例、证据和候选键显式拒绝。|
|本地包与源码|同文件 `_real_repo_gate` 核对快照 blob，复用 `data_factory/language_adapters/go.py::verify_go_package`。指定测试实跑得到 `GO_TEST_PASSED`，错误偏移得到 `GO_TEST_FAILED`，工具链缺失得到 `GO_TOOLCHAIN_MISSING`（PENDING）。源码摘要失配被拒。|
|泄漏与隔离|同文件 `_leakage_isolation_gate` 验出 `ANSWER_LEAK`、`EXCLUSION_MATCH` 和 `ISOLATION_CONFLICT`。|
|生产策略|同文件 `_production_gate` 核验 `PRODUCTION_CLOSED`，尝试打开正式开关返回 `FORMAL_EXPORT_FORBIDDEN`。|

## 演练结果

- `data_factory/go_first_chain.py::migrate_legacy_rows` 对旧版可用、仅重投影、待复验、需重采、隔离各得到 1 条，原输入未变，二次迁移内容键相同。未知桶返回 `UNKNOWN_BUCKET`。
- 同文件 `consume_dry_run_jsonl` 消费 5/5，篡改后 4 通过、1 条 `ROW_DIGEST_MISMATCH`。未知清单字段由 `consume_dry_run_manifest` 返回 `RELEASE_INVALID`。
- 同文件 `run_rehearsal` 撤回后拒绝 5 行（`RELEASE_RETRACTED`），保留 3 条历史事件，回退 `go-v1` 后消费 5/5。未知撤回目标返回 `UNKNOWN_RELEASE`。
- 同文件 `run_rehearsal` 对账 2 样本、20 输入 token、5 输出 token、合计 25 token、3 fixture 成本单位。金额不一致返回 `COST_TOTAL_MISMATCH`。缺审批为 `PENDING_HUMAN_REVIEW`，演练批准为 `REHEARSAL_APPROVED`，正式开关仍关闭。

## 对 BIR/BCS 机制的改动

无。GO1–6 沿用 `data_factory/go1_6_acceptance.py::check_acceptance` 的既有交接。按本单范围仅运行定向双模，未跑全量、D1/D2 或单独冻结审计。

新增 `tests/test_p1_go_first_chain.py` 的 22 项测试。首轮排除表 fixture 缺少 `## 排除` 标题，补齐后重跑双模，原拒绝断言保留。无既有测试改动、跳过或断言放宽。
