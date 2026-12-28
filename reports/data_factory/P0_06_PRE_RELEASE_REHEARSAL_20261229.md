# P0-06 发布前演练（2026-12-29）

## 结论

**PASS（仅演练）。** 本单只实现并验证离线、内存内的发布前 `rehearsal/dry-run` 层，不构成正式发布批准。规格来源已按原文核对：`docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` 第 409 行 P0-06 行，及第 333 行迁移顺序、第 330 行撤回口径。

**演练边界声明：** `production_enabled=false`、`formal_export_enabled=false`、`training_eligible=false` 在所有路径与结构化记录中恒成立；未开启正式生产、正式导出或训练消费，未调用任何真实教师/模型/API，未读取 `.env` 或密钥。

## 逐项演练结果

| 项目 | 演练结果 | 关键实现与拒绝口径 |
|---|---|---|
| 旧数据只读迁移 | 通过 | `migrate_legacy_rows` 先深拷贝旧行，经 P0-02 `bind_row` 绑定；逐桶计数支持 P0-01 五桶（旧版可用 2、仅重投影 1、待复验 2、需重采 1、隔离 1）。输入对象保持不变，派生对象单独可变。 |
| 金样重放与幂等 | 通过 | 金样行逐项比较原数字段（可见事实、计划、标签、证据、监督区间等）、原文摘要及重算内容键；二次迁移同一输入得到相同 `content_key` 与相同派生行。内容键由 `common.schema.digest` 稳定导出。 |
| 逐行导出再消费 | 通过 | `build_dry_run_manifest` 为每行生成含 `row_digest`、`manifest_digest`、profile 绑定摘要和关闭开关的 dry-run manifest；`serialize_dry_run_manifest` 输出 JSONL，`consume_dry_run_manifest` / `consume_dry_run_jsonl` 逐行回读校验。正例 7/7 行通过。 |
| 单行篡改隔离 | 通过 | 篡改单行内容、行摘要或 manifest 摘要只拒绝该行（6 通过/1 拒绝）；翻转 `training_eligible` 拒绝该行为 `TRAINING_ELIGIBLE_FORBIDDEN`；翻转 `production_enabled` 或 `formal_export_enabled` 拒绝该行为 `FORMAL_SWITCH_FORBIDDEN`；其余行判定不受影响。 |
| profile 绑定校验 | 通过 | 消费逐行复用 `profile_binding.validate_row_binding`；篡改绑定即使重算摘要也以 `PROFILE_BINDING_MISMATCH` 拒绝该行。 |
| 撤回演练 | 通过 | `ReleaseLedger.retract_release` / `retract_row` / `retract` 记录撤回事件但不删除发布清单、行或历史记录；撤回后消费对应清单或行显式 `REJECT` 并保留原始撤回原因。未知清单、未知行、未知目标及跨版本歧义目标均显式拒绝，不猜测。 |
| 回退上一版本 | 通过 | `rollback_previous` 沿 `previous_release_id` 查找仍有有效证据且未被撤回的上一版本；上一版本 `evidence_valid=false` 时不选，返回 `NO_VALID_FALLBACK`。有效上一版本消费 7/7 通过。 |
| 成本账 | 通过 | `reconcile_cost_ledger` 按五桶与执行流水线（`pipeline`：completion/repair）汇总样本数、prompt/completion/total token 与 `token_cost`，输出 `by_bucket`、`by_pipeline`、`by_bucket_pipeline` 与总额；总额与逐项之和对账一致（fixture 数字：samples=4、prompt=21、completion=9、total=30、token_cost=6）。声明总额不一致返回 `COST_TOTAL_MISMATCH`；负数返回 `NEGATIVE_COST`；未知桶返回 `UNKNOWN_BUCKET`。成本数字全为本地 fixture，`network_calls=0`、`teacher_calls=0`。 |
| 人审门 | 通过 | 无人工审批记录时 `evaluate_human_review` 返回 `PENDING_HUMAN_REVIEW`，演练结构化记录 `terminal=PENDING`、`conclusion=PENDING_HUMAN_REVIEW`、`reasons=["PENDING_HUMAN_REVIEW"]`，开关保持关闭。传入演练审批记录时只记 `REHEARSAL_APPROVED` / `effective_production_approval=false`，`production_enabled`、`formal_export_enabled`、`training_eligible` 仍恒为 `false`；审批记录自身试图翻转正式开关时显式 `REJECT`。 |
| 结构化演练记录 | 通过 | `run_rehearsal` 输出 `migration_bucket_counts`、`migration_content_key`、`golden_replay`、`manifest_summary`、`consumption_results`、`retraction`、`rollback`、`fallback_consumption`、`cost_ledger`、`human_review`、`terminal`（PASS/PENDING/REJECT）、`conclusion`、`reasons`、`stage_errors` 与关闭开关；全记录 JSON 可序列化。未知桶、未知撤回清单/行均进入显式 `REJECT`，不猜测。 |

## 双模验收数字

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -m unittest tests.test_p0_06_pre_release_rehearsal` | 16/16 OK（0.072s，skipped=0） |
| `.venv-df/bin/python -O -m unittest tests.test_p0_06_pre_release_rehearsal` | 16/16 OK（0.071s，skipped=0） |

按本单验收口径只跑定向测试常模与 `-O` 双模，均全过；未跑全量套件、D1/D2 或独立冻结审计（由 Muse 在 12 单完成后串行执行）。

## 测试改动清单

- 仅新增 `tests/test_p0_06_pre_release_rehearsal.py`（936 行，16 个离线确定性测试）：覆盖五桶迁移计数、输入深拷贝隔离、金样重放、二次执行内容键一致、逐行 manifest/JSONL 导出消费全过、单行摘要篡改与 manifest 摘要篡改隔离、profile 绑定篡改、`training_eligible`/正式开关翻转拒绝、清单与行撤回及历史保留、上一有效版本回退、未知/歧义撤回对象拒绝、成本账对账与总额不一致/负成本/未知桶拒绝、无人审 PENDING 且开关关闭、演练审批仍关闭开关、结构化撤回与回退记录。
- 未修改、跳过、删除或放宽任何既有测试；新测试无 `skip`、无 Python `assert` 语句，期望值全部写死，常模与 `-O` 双模结果一致。
- 生产代码自查：新增模块无 `flatten` / `chain` / `from_iterable` 等试点名；未改任何既有生产代码、配置、冻结件或 coverage 口径。

## 对 BIR/BCS 机制的改动

**无。** 本单仅新增离线演练编排层，不写入或修改 BIR v0.2、BCS v0.1、Primitive v0.2、`lw/0.1`、Validator、Scorer、认证或正式准入语义，不改冻结 wire 结构。

## 三文件清单

- `data_factory/pre_release_rehearsal.py`（新建，1841 行）：`migrate_legacy_rows`、`build_dry_run_manifest`、`serialize_dry_run_manifest`、`consume_dry_run_manifest`、`consume_dry_run_jsonl`、`ReleaseLedger`、`reconcile_cost_ledger`、`evaluate_human_review`、`run_rehearsal`。
- `tests/test_p0_06_pre_release_rehearsal.py`（新建，936 行）：16 个本地 fixture 定向测试，零真实 API/教师调用。
- `reports/data_factory/P0_06_PRE_RELEASE_REHEARSAL_20261229.md`（新建，本报告）。

## 边界与终态

- 未执行 `git add`、`git commit`、`git push`；未触碰 `docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/`；未读 `.env`/密钥；未启用付费 API。
- **终态：PASS（仅演练）。正式生产开关未开启，正式导出未开启，`training_eligible` 恒为 `false`。**
