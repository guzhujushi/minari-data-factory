# Lightweight 工单 E：交接与验证实现报告（2026-12-23）

## 结论

**BLOCKED（仅全量 discover 的沙箱 socket 环境复核；E 本体、D 接线、定向双模、D1/D2 均通过）**。

- `l3_plan_handoff.py::build_view_handoff` 与 `accountability` 已落地 `lw_handoff_01`，按版本校验、条款闭包、原始输入顺序与责任索引；静态调用、声明采用、执行收据、业务断言分列，改变契约仍须上行。
- `layered_harness.py` 已接入 `lw_handoff_01` 的 L3 投影校验、Runtime 自动建交接、消费记录与脱敏反例类别；`l2_ndt_experiment.py::_run_l3_stage` 已接收/记录逐条 Check 与偏差。
- D 报告的两项集成缺口已补：封闭 Schema 纳入 D `core_v1` 新字段且 legacy 形状保持兼容；NDT 冻结投影选择 `core_v1` 并在共享 L1 完成后记录分词扩展版本、目录摘要与权限。
- 定向测试常模与 `-O`、D1/D2、跨语言协议测试与相关检索/轻量测试均 OK。全量 discover 双模各跑 1245 项：`errors=6, skipped=1`，6 项全部是 `tests/test_supervisor_web.py::HttpServerTests` 创建本地 socket 时的沙箱 `PermissionError: [Errno 1] Operation not permitted`，没有其他失败或错误；这 6 项不计 PASS，未放宽/跳过测试，须守夜在沙箱外复核全量双模后关闭本报告的 BLOCKED 范围。实现层面未发现未修问题。

## 改动清单

| 文件与符号 | 改动与证据 |
|---|---|
| `data_factory/l3_plan_handoff.py::view_handoff_schema`、`VIEW_HANDOFF_SCHEMA` | 新增封闭 `lw_handoff_01` Schema；代码原文：`'schema': {'const': VIEW_HANDOFF_SCHEMA}`、`'require_fidelity': {'const': True}`。只允许 Plan 步骤、可达条款、返回与保真要求，v1 字段在 v2 标签下被封闭 Schema 拒绝。 |
| `data_factory/l3_plan_handoff.py::build_view_handoff` | 新增 `build_view_handoff(plan, bcs)`；代码原文：`'schema': VIEW_HANDOFF_SCHEMA`、`'steps': copy.deepcopy(plan['steps'])`、`'terms': terms`、`'return': plan['return']`、`'require_fidelity': True`。复调用 `report = accountability(handoff, plan=plan, bcs=bcs)`，不通过则 `VIEW_HANDOFF_INVALID`。可达条款来自 BCS `requires/ensures/effects` 闭包再合并步骤 `checks/rules/effects` 引用；缺项抛 `VIEW_HANDOFF_CLAUSE_MISSING`，不可达项不进入 `terms`。 |
| `data_factory/l3_plan_handoff.py::accountability`、`_accountability_v1`、`_accountability_v2` | 按 `schema` 分派：`if schema == HANDOFF_SCHEMA: return _accountability_v1(...)`、`if schema == VIEW_HANDOFF_SCHEMA: return _accountability_v2(...)`；未知版本原文：`unsupported handoff schema; refusing to coerce versions:`。v2 以步骤序号 `s1..sn` 建责任索引；违规码含 `HANDOFF_VERSION_MISMATCH`、`CLAUSE_CLOSURE_MISSING`、`CLAUSE_CLOSURE_UNREACHABLE`、`STEPS_DIFFER_FROM_PLAN`、`INPUT_ORDER_MISMATCH`。返回 `evidence_separation` 四桶（`static_calls`、`declared_adoption`、`execution_receipts`、`business_assertions`）与 `contract_change_requires_upward=True`。 |
| `data_factory/l3_plan_handoff.py::_accountability_index`、`validate_plan_fidelity` | v2 用 `id='s' + str(ordinal)` 构造责任索引；v1 保持原 `selected_primitives/pending_behaviors` 索引。`validate_plan_fidelity` 先调用 `handoff_report = accountability(handoff)`，失败在 `enforce=True` 时抛 `HANDOFF_ACCOUNTABILITY_INVALID`；既有 v1 断言兼容。 |
| `data_factory/l3_plan_handoff.py::audit_l3_reuse_evidence`、`audit_l3_plan_fidelity`、`plan_handoff_report` | 同时接受两种 handoff；原文：`if not isinstance(handoff, Mapping) or handoff.get('schema') not in SUPPORTED_HANDOFF_SCHEMAS:`。复用证据按 v1/v2 统一生成；返回 `evidence_buckets` 并在消费记录中写入 `accountability`、`evidence_separation`、`handoff_schema`。伪造采用仍是 `self_reported_adopted=True`、`reuse_verified=False`、`execution_verified=False`；v1 报告原有精确返回形状保留。 |
| `data_factory/layered_harness.py::_primitive_candidate_schema`、`_primitive_retrieval_evidence_schema` | 封闭 Schema 纳入 D `core_v1` 可选字段：`cache_identity`；`query` 的 `policy/core_terms`；`ranking` 的 `raw_count/filtered_reasons`；`injection` 的 `reference_count/plan_ref_count`。为保持 legacy 合法样本无漂移，新字段不进入 required：`schema['required'] = [key for key in schema['required'] if key != 'cache_identity']`（其余三处同样过滤）。 |
| `data_factory/layered_harness.py::_projection_schema`、`validate_role_projection`、`validate_role_output` | lw/0.1 L3 投影加入 `plan_handoff` 的 v1/v2 `oneOf`；校验时原文：`report = handoff_accountability(projection['plan_handoff'], plan=projection.get('plan'), bcs=projection.get('bcs'))`。`validate_role_output` 在 `require_fidelity` 且未附 handoff 时用 `build_view_handoff` 建立索引，要求 L3 按 `s1..sn` 声明 `plan_fidelity`；缺项、越界编辑、过期 base、`error_ignoring`、契约变更均被拒绝。 |
| `data_factory/layered_harness.py::LayeredRuntime.handoff`、`record_l3_plan_consumption`、`plan_handoff_status` | lw/0.1 的 L2→L3 真实交接自动调用 `build_view_handoff(plan, bcs)`；`schema` 按实际 handoff 版本写入 arrival/consumption，支持 `lw_handoff_01`。 |
| `data_factory/layered_harness.py::_counterexample_categories`、`_sanitized_test_result`、`L3PatchVerifier._result/verify` | 验证结果新增 `counterexample_categories`，仅含 `ASSERTION_FAILED`/`ASSERTION_UNKNOWN`/`CASE_EXCEPTION`/`TEST_FAILED` 等脱敏类别；lw/0.1 视图用 `_sanitized_test_result` 去掉隐藏 case 名、载荷与原因（原文：`'name': 'case_' + str(position)`、`'reason': None`）。legacy 既有反馈文本保持原样。 |
| `data_factory/l2_ndt_experiment.py::_build_frozen_l2_projection`、`_freeze_projection_record`、`_retrieval_tokenization_descriptor` | 冻结投影调用原文：`l1=l1_content, symbols=symbols, policy=retrieval_policy, language=LANGUAGE_PROFILE_ID`（默认 `RETRIEVAL_POLICY='core_v1'`）；冻结记录新增 `l1_completed`、`retrieval_policy`、`tokenization`（`version='bm25-bilingual-v1'`、`expansion_table_digest`、`expansion_count`）、`catalog_digest`、`provider_digest`、`query_digest`、`query_core_terms`、`raw_count`、`filtered_reasons`、`reference_count`、`plan_ref_count` 与权限，仍保持 `binding_authorized=False`、`executable=False`。共享 L1 完成后才调用冻结并写入 `shared-L1` Store 原始记录；未发模型调用。 |
| `data_factory/l2_ndt_experiment.py::_run_l3_stage`、`_l3_checks`、`_l3_deviations`、`_sanitized_verification`、`_l3_evidence_separation` | `_run_l3_stage(..., checks=None, deviations=None)` 接收并记录逐条 Check 与偏差；从 handoff 责任索引与业务验证生成 `checks`（`fidelity:<id>`、`business:case_N`），偏差来源为声明/运行时分类；验证摘要只输出脱敏反例类别与计数，不把隐藏 case 名/原因写入返回摘要；修复失败后不进行第二次业务修复。 |

## 验收实测数字

| 验收项 | 实测结果 |
|---|---|
| `tests/test_layered_harness.py`（常模） | 34 tests，23.071s，OK |
| `tests/test_layered_harness.py`（`-O`） | 34 tests，57.157s，OK |
| `tests/test_l2_ndt_experiment.py`（常模） | 25 tests，358.802s，OK |
| `tests/test_l2_ndt_experiment.py`（`-O`） | 25 tests，367.162s，OK |
| `tests/test_l2_gap_compensation.py`（常模 / `-O`） | 27 tests，171.861s / 179.895s，均 OK |
| 相关定向（`test_lightweight`、`test_l2_lightweight_plan`、`test_l2_attribution_retrieval`、`test_retriever`，常模 / `-O`） | 各 68 tests，45.560s / 45.013s，均 OK |
| `tests/cross_language` 协议测试（常模 / `-O`） | 各 5 tests，0.101s / 0.101s，均 OK |
| D1/D2：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` | 6 tests，1.103s，OK；`-O` 6 tests，0.364s，OK。当前仓库 `d1-d2/` 实际发现 6 项，未声称 10+6。 |
| 全量 discover 常模 | 1245 tests，1791.756s，`FAILED (errors=6, skipped=1)`；6 项均为 `test_supervisor_web.HttpServerTests` 的沙箱 socket `PermissionError: [Errno 1] Operation not permitted`，无其他 FAIL/ERROR；6 项环境错误不计 PASS |
| 全量 discover `-O` | 1245 tests，2040.939s，`FAILED (errors=6, skipped=1)`；同样 6 项 socket 环境错误，无其他 FAIL/ERROR；6 项环境错误不计 PASS |

全量冻结检查随 discover 一起执行，未报告冻结违规；由于全量退出码非零（沙箱 socket 错误），本报告不宣称“全量双模通过”或“冻结审计完整通过”，未使用已过期 `verify_release.py`。`test_supervisor_web` 的 6 项分别是 `test_get_six_routes_200_and_unknown_404`、`test_serve_binds_ipv6_loopback`、`test_signoff_confirm_false_not_counted`、`test_signoff_missing_fields_400_no_execution`、`test_signoff_not_wired_501_no_side_effect`、`test_signoff_simulated_per_item_called_once`。

## D 接线证据

1. **封闭 Schema 接入 D `core_v1` 新字段且 legacy 兼容**：`data_factory/layered_harness.py::_primitive_retrieval_evidence_schema` 现含 `query.policy/core_terms`、`ranking.raw_count/filtered_reasons`、`injection.reference_count/plan_ref_count`；`_primitive_candidate_schema` 含 `cache_identity`。所有新字段可选，legacy 投影仍通过同一封闭 Schema 且不出现 `cache_identity/raw_count/policy`；测试 `LightweightHandoffTests.test_core_v1_projection_validates_under_closed_schema_and_legacy_has_no_drift` 与 `NDTExperimentOfflineTests.test_frozen_projection_uses_core_v1_and_records_freeze_metadata` 双模验证。原 D 报告缺口 1 关闭。
2. **NDT 冻结投影选择 `core_v1` 并标注冻结元数据**：`l2_ndt_experiment.py::_build_frozen_l2_projection` 传 `policy=retrieval_policy`（默认 `core_v1`）与 `language=LANGUAGE_PROFILE_ID`；`_freeze_projection_record` 保存 `retrieval_policy`、`tokenization`（版本/扩展表摘要/数量）、`catalog_digest`、`provider_digest`、`query_digest`、`query_core_terms`、`raw_count/filtered_reasons`、`reference_count/plan_ref_count`、`primitive_permissions`、`l1_completed` 与 `l1_content_digest`。共享 L1 完成后才冻结：`run_experiment` 在 `l1_outcomes` 处理后调用冻结并写入 `shared-L1` Store；`frozen_metadata` 与共享 Store 记录携带相同摘要和权限。原 D 报告缺口 2 关闭。
3. **权限与红线**：冻结投影仍设 `projection['primitives'] = []` 并经 `bp.apply_candidate_permissions`；实测 `primitive_permissions['binding_authorized'] is False`、`executable is False`、`mutually_exclusive is True`，核心候选 `binding_authorized/executable` 均 False。未发真实/付费模型调用，未读密钥值，未安装/绑定 Primitive。

## 测试改动清单

- `tests/test_layered_harness.py` 新增 `LightweightHandoffTests` 6 项：`test_view_handoff_closure_input_order_and_version_guard`（可达条款、缺失拒发、输入重排、v2 冒充 v1 拒绝），`test_fake_adoption_omitted_step_ignored_exception_and_contract_upward`（假采用不升格、遗漏责任、空 checks、`error_ignoring`、契约变更上行），`test_bounds_stale_base_and_sanitized_counterexample_feedback`（越界编辑、过期 base、脱敏反例类别），`test_s1_to_s6_real_handoff_reverification`（S1–S6 真实 `build_view_handoff`/`accountability`/L3 复验，含 S6 三状态摘要不同），`test_runtime_builds_view_handoff_and_records_step_indexed_consumption`（Runtime 自动建 handoff 与 `s1` 责任消费），`test_core_v1_projection_validates_under_closed_schema_and_legacy_has_no_drift`（D Schema 兼容）。
- `tests/test_l2_ndt_experiment.py` 新增 `test_frozen_projection_uses_core_v1_and_records_freeze_metadata`、`test_l3_stage_receives_checks_and_sanitized_counterexamples_and_stops_after_failed_repair`、以及 `NDTCPSemanticRegressionTests` 3 项：`test_safe_relative_covers_ndt_eleven_plus_dotted_repeated_and_verbatim_return`（NDT 原 11 例 + `pkg/mod.v1.py`/`src/foo.bar.py`/`a/.hidden` 等合法含点文件名、`a//b`/`a///b` 重复分隔符、原样返回 `assertIs`），`test_longest_common_run_empty_duplicates_broken_subsequence_and_exhaustive_small_domain`（空序列、重复、断开子序列、小域穷举对照与不修改输入），`test_legacy_binding_counts_repeated_cross_unit_missing_verdict_long_rationale_no_mutation`（重复绑定、跨 unit、缺裁决、长 rationale、不修改输入）。`_make_handler` 仅新增离线夹具选项 `repair_wrong_nodes`，用于验证修复失败停止。
- `tests/cross_language/test_protocol.py` 将原手写预期交接改为调用真实 `handoffs.build_view_handoff(plan, bcs)` 并校验 `accountability(handoff, plan=plan, bcs=bcs)`；保留手写义务表作为独立对照，不再以 C.1 替身代签 E。
- 未跳过测试；未放宽或删除既有断言。legacy 既有反馈文本断言仍保留并通过；新增 `counterexample_categories` 为附加字段。

## 缺口与红线

1. **全量双模沙箱 socket 错误**：常模与 `-O` 各 6 项 `test_supervisor_web.HttpServerTests` 本地 socket 创建均被沙箱拒绝（`PermissionError: [Errno 1] Operation not permitted`）。未计入 PASS，未放宽或跳过；须守夜在沙箱外复核全量双模。除这 6 项环境错误与预期 `skipped=1`（DF_T21）外，全量两模无其他失败或错误。
2. **Rust 跨语言定型范围仍缺工具链**：本环境无 `rustc`；C.1 的 Rust 基准/变体/双溢出配置仍 UNVERIFIED。本轮 S1–S6 复验的是真实 Python/H/E 交接与结构断言，没有伪造 Rust 编译收据，也未声称跨语言定型完成。
3. **冻结与权限红线**：未改 BIR/BCS/Primitive/Validator 冻结协议；`training_eligible=False` 贯穿 handoff、消费、验证与 NDT 记录；`binding_authorized/executable` 保持 False，未绑定/安装 Primitive，未改 coverage 口径，未启用付费/真实模型调用，未读密钥值。
4. **工作区红线**：未改 `TODO.md`；未触碰 `docs/ARA-R-proposal-20261217.md` 与 `reports/data_factory/runs/`；未用 `git add -A`；未暂存、未提交、未推送。生产改动中未出现试点函数名硬编码（对 `flatten`/`chain`/`from_iterable` 的 grep 无命中）。

## 对 BIR/BCS 机制的改动

无。只新增轻量交接/责任索引、验证回传脱敏、D 冻结接线与对应测试；不改变 BIR/BCS/Plan/Primitive/Validator 冻结语义，不提升任何验证范围或训练资格。

## 证据索引

- 源码：`data_factory/l3_plan_handoff.py`（`view_handoff_schema`、`build_view_handoff`、`accountability`、`validate_plan_fidelity`、`audit_l3_reuse_evidence`、`audit_l3_plan_fidelity`、`plan_handoff_report`）；`data_factory/layered_harness.py`（`_primitive_candidate_schema`、`_primitive_retrieval_evidence_schema`、`_projection_schema`、`validate_role_projection`、`validate_role_output`、`L3PatchVerifier`、`LayeredRuntime.handoff/record_l3_plan_consumption/plan_handoff_status`）；`data_factory/l2_ndt_experiment.py`（`_build_frozen_l2_projection`、`_freeze_projection_record`、`_run_l3_stage`、`_l3_checks`、`_sanitized_verification`）。
- 测试：`tests/test_layered_harness.py`、`tests/test_l2_ndt_experiment.py`、`tests/cross_language/test_protocol.py`。
- 本轮日志（本机复核用，非长期交付物）：`/tmp/lw_e_harness_normal.log`、`/tmp/lw_e_harness_opt.log`、`/tmp/lw_e_ndt_normal.log`、`/tmp/lw_e_ndt_opt.log`、`/tmp/lw_e_gap_normal.log`、`/tmp/lw_e_gap_opt.log`、`/tmp/lw_e_related_normal.log`、`/tmp/lw_e_related_-O.log`、`/tmp/lw_e_d1d2.log`、`/tmp/lw_e_full_normal.log`、`/tmp/lw_e_full_opt.log`。

## 守夜沙箱外复核（2026-12-23 14:35）

守夜在天逸沙箱外复跑 tests.test_supervisor_web.HttpServerTests：常模 8/8 OK、-O 8/8 OK（含全量中 6 项 socket 环境错误）。BLOCKED 范围解除，E 终局 **PASS**（ds 实现）。
