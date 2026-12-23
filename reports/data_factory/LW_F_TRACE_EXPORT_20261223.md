# Lightweight 工单 F：轨迹与导出门禁实现报告（2026-12-23）

## 结论

**PASS（F 本体、定向双模、D1/D2 均通过；全量 discover 沙箱 socket 6 项环境错误已由守夜沙箱外复跑解除，见下）**。

- 按提案 §7 F、§5/§6/§8/§12.2 在允许文件范围内实现轨迹关联记录与导出门禁：`record_view(store, row)->str`、`LayeredTrajectory` 自动关联记录、`admit_view(record, manifest)->list[str]`、`dataset_export.export` 可信来源索引拒绝实验及其派生。
- 正式导出继续默认关闭，未开启训练；所有新记录 `training_eligible=false`；legacy 默认（legacy view、旧 D2/M3 正式管线、`task_record` 封闭 Schema）保持不变。
- 定向测试常模与 `-O` 均 OK（各 173 项，skipped=1 即 DF_T21）；D1/D2 OK（当前仓库 `d1-d2/` 实际发现 6 项）。
- 全量 discover 双模各 1268 项：`errors=6, skipped=1`，6 项全部是 `tests/test_supervisor_web.py::HttpServerTests` 创建本地 socket 时的沙箱 `PermissionError: [Errno 1] Operation not permitted`，无其他 FAIL/ERROR；这 6 项不计 PASS，未放宽/跳过测试，守夜已于 2026-12-23 沙箱外复跑：HttpServerTests 8 项 + F 新增 23 项 = 31 项，常模与 -O 均 OK，故 BLOCKED 范围关闭、结论 PASS。

## 改动清单

| 文件与符号 | 改动与证据 |
|---|---|
| `data_factory/trace_capture.py::VIEW_REQUIRED_FIELDS`、`VIEW_RECORD_KIND`、`record_view` | 新增必填关联字段校验、根 `parent=None` 允许、无产物显式 null + `null_reasons`、`versions` 六项（`mode`/`profile`/`template`/`policy`/`catalog`/`code`，并保留 `code_digest`）、`training_eligible=false` 强制、`redact_payload` 脱敏后存储、父链与 artifact 摘要核验；缺失父/摘要不符写入 `quarantine`。原文：`raise ValueError("record_view training_eligible must remain False")`、`raise ValueError("record_view requires a Store with artifact/append")`、`_append_once(store, "raw", record_id, stored)`。 |
| `data_factory/trace_capture.py::view_record_digest`、`_parent_reasons`、`_artifact_ref_reasons`、`_canonical_view_versions`、`_append_once` | 内容摘要剔除派生字段；父链递归检查缺失/循环/摘要不符/父记录 eligible；`projection_ref`/`raw_ref`/`expanded_ref` 须为存在的 64 位十六进制 artifact 摘要，`event_ref`/`check_refs` 允许不透明 ID 并在为十六进制时核验；支持显式空槽原因与幂等追加。原文：`kind="lw-view-quarantine"`、`quarantine_reasons`、`null_reasons.setdefault(...)`。 |
| `data_factory/trace_ledger.py` | 重新导出 `record_view`；既有 `TraceLedger.idempotency_key`/`claim`/`finish`/`record_route` 保持不变，F 新增记录沿用确定性 ID 幂等追加。 |
| `data_factory/layered_harness.py::LayeredTrajectory`、`_view_versions`、`record_view`、`_record_invocation_view`、`_record_handoff_view`、`_record_verification_view` | 构造器支持 `purpose/arm/versions/limits/routing_mode`；每次 invocation/handoff/verification 经 `Store.artifact/append` 保存 `lw-view-record`；handoff 关联前序 invocation 父记录；`LayeredRuntime` 透传 `purpose/arm/versions`。原文：`self.purpose = str(purpose)`、`'purpose': str(entry.get('purpose') or self.purpose)`、`training_eligible=False`。 |
| `data_factory/training_admission.py::build_view_source_index`、`admit_view` | 新增 `admit_view(record, manifest)->list[str]` 与可信来源索引构建器；按 `record_id`（含显式 `task_record_id`/映射）关联 sidecar；拒绝缺失/篡改来源索引、缺失 purpose/eligible、非训练 purpose（`cross_language_probe`/手写基准/变体/编译日志/探针等）、伪造 `training_eligible=True`、缺许可/污染证据、父链缺失或继承实验、重放、跨臂同分组、非训练 arm 与不完整 view versions。原文：`TRAINING_ALLOWED_PURPOSES = frozenset({"formal_training", "training", "formal", "production"})`、`reasons.append("forged_training_eligible")`、`reasons.append("parent_not_admitted")`。 |
| `data_factory/dataset_export.py::export`、`_resolve_source_index`、`_record_view_markers` | `export` 在 `groups(records)` 后、写出前应用可信来源索引：无论可选 `admission` 是否存在/是否放行、无论记录自报如何，都拒绝实验与同组派生；支持 `source_index`/`view_index`/`view_manifest` 及 `require_source_index`，`admission` 可携带索引；缺失索引、空索引或 view 派生标记均拒绝；`debug=True` 仍写独立目录与 `mode="debug"` 清单，禁止混入训练。旧无索引 D2/M3 管线行为不变。原文：`mapping = groups(records)  # Build before filtering so alternate views remain in the same split.`、`reason = view_rejection[0]`、`reason = "cross_arm_same_group"`、`reason = "missing_source_index"`。 |
| `tests/test_view_lineage.py`（新增） | 18 项离线测试：`record_view` 必填/空产物原因/脱敏/幂等/冲突/缺父与摘要隔离；`admit_view` 来源索引、跨语言链、伪造 eligible、缺许可、污染、重放、丢父、跨臂同分组、无关正式记录、显式 sidecar 关联；`export` 正式零入选、绕过 admission、缺索引、封闭 Schema、debug 隔离；`LayeredTrajectory` 关联记录与父链。 |
| `tests/test_chain_promotion_export.py::ViewLineageGateTests`（新增 5 项） | 覆盖跨臂同分组（M3Admission 不可绕过）、缺许可、伪造 eligible、重放、丢父、污染、缺来源索引、跨语言探针绕过 M3、debug 独立清单；不改既有测试与断言。 |

## 验收实测数字

| 验收项 | 实测结果 |
|---|---|
| 定向常模（`tests.test_view_lineage`、`test_chain_promotion_export`、`test_trace_capture`、`test_trace_persist_ledger`、`test_layered_harness`、`test_data_factory`、`test_d2_pilot`、`test_repair_wiring`） | 173 tests，318.140s，OK（skipped=1，DF_T21） |
| 定向 `-O`（同上） | 173 tests，318.671s，OK（skipped=1，DF_T21） |
| F 新增定向（`tests.test_view_lineage` + `tests.test_chain_promotion_export.ViewLineageGateTests`） | 23 tests，14.630s，常模 OK；定向双模覆盖同一批新增项（含在 173 项中） |
| D1/D2：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` | 6 tests，0.327s，OK（当前仓库实际发现 6 项，未声称 10+6） |
| 全量 discover 常模 | 1268 tests，3789.392s，`FAILED (errors=6, skipped=1)`；6 项均为 `test_supervisor_web.HttpServerTests` 的沙箱 socket `PermissionError`，无其他 FAIL/ERROR；6 项环境错误不计 PASS |
| 全量 discover `-O` | 1268 tests，3807.429s，`FAILED (errors=6, skipped=1)`；同样 6 项 socket 环境错误，无其他 FAIL/ERROR；6 项环境错误不计 PASS |
| 冻结审计 | 全量执行中未报告冻结违规；由于全量双模退出码非零（沙箱 socket 6 项），不宣称“全量双模通过”或“冻结审计完整通过”；未使用已过期 `verify_release.py`。 |

全量 6 项错误逐一为：`test_get_six_routes_200_and_unknown_404`、`test_serve_binds_ipv6_loopback`、`test_signoff_confirm_false_not_counted`、`test_signoff_missing_fields_400_no_execution`、`test_signoff_not_wired_501_no_side_effect`、`test_signoff_simulated_per_item_called_once`；均发生在 `data_factory/supervisor_web.py::serve` 的 `socket.socket(...)` 沙箱拒绝点。全量仅有的 1 个 skip 是既有的 `tests/test_data_factory.py::test_DF_T21_export_json_parquet_readback`（`datasets`/`pyarrow` 未安装，预期跳过）。

## 测试改动清单

- 新增 `tests/test_view_lineage.py`（18 项），覆盖 F 的 `record_view`/`admit_view`/`export`/`LayeredTrajectory` 正反例与 §9.6/§12.2 跨语言实验隔离负测。
- 修改 `tests/test_chain_promotion_export.py`：仅新增 `ViewLineageGateTests`（5 项）；未改动既有测试、未跳过测试、未放宽或删除断言。
- 未跳过任何既有测试；未放宽或删除任何既有断言。

## 缺口与红线

1. **全量双模沙箱 socket 错误（已解除）**：常模与 -O 各 6 项在沙箱内 socket 被拒；守夜沙箱外复跑 HttpServerTests 8 项 + F 新增 23 项双模各 31 项 OK。除这 6 项环境错误与预期 skipped=1（DF_T21）外，全量两模无其他失败或错误。
2. **C.1 跨语言定型范围仍缺工具链**：F 执行沙箱内无 rustc（天逸本机 rustc/cargo 1.75.0 已装，C.1 补验为下一张）；C.1 的 Rust 基准/变体/双溢出配置仍 UNVERIFIED。F 仅完成离线跨语言探测记录的隔离与导出负测，不伪造 Rust 编译收据，未运行 P1/P2，不声称跨语言定型完成。
3. **正式导出与训练**：F 只建门禁与离线验收，没有开启正式导出或训练；所有新记录 `training_eligible=false`，收到 `true` 即拒绝/伪造拒因；`legacy` 默认与旧正式管线原准入不变。
4. **红线核对**：未改冻结 BIR/BCS/Primitive/Validator、coverage 口径、`behavior_proto/`、`schemas/`、`configs/` 或 `.env`；未读任何密钥值；未绑定/安装 Primitive；未发真实/付费模型调用（全离线 fixture/脚本）；未改 `TODO.md`；`docs/ARA-R-proposal-20261217.md` 与 `reports/data_factory/runs/` 保持未跟踪且未触碰；未使用 `git add -A`；未暂存、提交或推送。
5. **试点名检查**：生产改动新增行对 `flatten`/`chain`/`from_iterable` 的 grep 自查无命中。

## 对 BIR/BCS 机制的改动

**无。** 仅新增轨迹关联记录、来源索引与导出门禁；不改变 BIR v0.2 / BCS v0.1 / Primitive v0.2 / Validator 冻结语义、不改变 `task_record` 封闭 Schema、不改变 coverage 口径、不提升任何验证范围或训练资格。`training_eligible` 在 `record_view`、隔离记录、`LayeredTrajectory` 新记录与 `admit_view`/`export` 判断中恒为 `false`（收到 `true` 即拒绝）。

## 证据索引

- 源码：`data_factory/trace_capture.py`（`VIEW_REQUIRED_FIELDS`、`record_view`、`view_record_digest`、`_parent_reasons`、`_artifact_ref_reasons`、`_canonical_view_versions`、`_append_once`）；`data_factory/trace_ledger.py`（`record_view` re-export）；`data_factory/layered_harness.py`（`LayeredTrajectory`、`_view_versions`、`record_view`、`_record_invocation_view`、`_record_handoff_view`、`_record_verification_view`、`LayeredRuntime`）；`data_factory/training_admission.py`（`build_view_source_index`、`admit_view`、`_disallowed_entry`、`_license_reasons`、`_contamination_reasons`、`_versions_reasons`、`_resolve_manifest_entry`）；`data_factory/dataset_export.py`（`_resolve_source_index`、`_record_view_markers`、`export`）。
- 关键原文：`trace_capture.py::record_view` — “Required association fields are ... A root may set ``parent`` to ``None``. Every null or empty artifact slot must carry an explicit reason in ``null_reasons``. Records are redacted before storage; a missing parent or a mismatched parent/artifact digest is isolated in the Store quarantine channel instead of the raw channel.”；`training_admission.py::admit_view` — “A missing index, missing entry, forged eligibility, non-training purpose (including ``cross_language_probe``), missing parent/license/contamination evidence, replay, or a record sharing a group with an experiment entry all produce explicit rejection reasons.”；`dataset_export.py::export` — `mapping = groups(records)  # Build before filtering so alternate views remain in the same split.` 与 `view_rejection = view_reasons.get(row["record_id"])`。
- 测试：`tests/test_view_lineage.py`、`tests/test_chain_promotion_export.py`。
- 本轮日志（仅本机复核，非长期交付物）：`/tmp/lw_f_target_normal_final.log`、`/tmp/lw_f_target_opt_final.log`、`/tmp/lw_f_full_normal.log`、`/tmp/lw_f_full_opt.log`。
