# A+ 路线 P0 离线修复与门禁普查（2026-12-24）

## 结论

entry-06 的 D/T 四次 L3 严格失败均为 `PLAN_ACCOUNTABILITY_MISSING`。原始输出已经写了 `plan_fidelity`，但用 `step:1` / `step1` 等自造 ID；`lw_handoff_01` 的实际索引为 `s1`、`s2`……。统一提示词说该声明可选，D/T 投影却要求必填，且未显式下发 ID 清单。这是提示词、投影与 Validator 的工程不一致，不是四份补丁均无业务价值的证据。原始失败仍为失败，历史 Store 未改写。

修复后，Runtime 在 D/T 投影中提供确定性的 `accountability_ids`（与 `data_factory/l3_plan_handoff.py::_accountability_index` 同一 `sN` 编号），response schema 对声明 ID 给出同一清单的 enum，提示词明确要求模型自己逐项声明实际采用、适配或未采用；Runtime 不补写采用事实。N 组仍按其交接的可选口径。只对**唯一缺陷为声明整体缺席或步骤 ID 缺失**的严格拒绝输出，在移除无效声明的隔离副本上继续运行 Patch/FIM 门禁与独立业务断言；声明本身必须通过严格 JSON Schema 校验，显式 `null`、空对象和其他声明违规均不准入。隔离通过不追认原始声明、原始严格结果或训练资格。所有记录 `training_eligible=false`，正式训练导出仍关闭。

同时完成：自然语言副作用关键词不再授予写/网络权限，`data_factory/lightweight.py::expand_plan` 对外部写操作一律抛 `LIGHTWEIGHT_UNAUTHORIZED_EFFECT`；修复 entry-05 在探针未生成冻结投影时被误报为 `missing_mutually_exclusive_permissions` 的分类错误（改为单列 `probe_projection_unavailable`，门禁仍失败）；新增默认关闭的 `--probe-quality-report-only`，仅把系统性 Schema 质量失败从阻断改为报告，来源、权限、投影、关键事实、基础设施和预算门禁不变。

## 1. 原始四份 L3 归因

原始字节来自只读读取 `reports/data_factory/runs/lw-ndt-20261224-entry-06/{D,T}/index.sqlite` 的 `trace_calls.raw_ref` 与对应 `artifacts/<raw_ref>.json`。`data_factory/l3_plan_handoff.py::_accountability_index` 原文：`id='s' + str(ordinal)`；`validate_plan_fidelity` 原文：`violations.append(dict(code='PLAN_ACCOUNTABILITY_MISSING', missing=missing))`。`data_factory/l2_gap_experiment.py::l3_prompt_for_group` 原文：`plan_fidelity 是可选诊断记录`；`data_factory/l2_ndt_experiment.py::_ndt_l3_projection` 原文原为 `require_fidelity=True`。上述冲突直接复现，四份历史的 `layered-role-trajectory` 记录的 `error.details.code` 均为 `PLAN_ACCOUNTABILITY_MISSING`。

| 组/题 | 原始 L3 raw_ref | 模型声明 ID | 交接要求 ID | 严格结果 | 隔离业务回放 |
|---|---|---|---|---|---|
| D / ACL | `b063e7bf7c8581fbbcafdebc9bf8f19c5de351deccb9cd741c4240b8d847a72a` | `step:1`～`step:5` | `s1`～`s5` | `PLAN_ACCOUNTABILITY_MISSING` | FAIL，3/12 |
| D / FNV | `ef15bef2d5c621eac9dc98a036e89f3795277af7a3f346c8ee9e5d0553585846` | `step:1`～`step:4` | `s1`～`s4` | 同上 | PASS，11/11 |
| T / ACL | `dfad02eb6a170a259755321a3de88d4b906735b2c187cda6fc57350d087faaba` | `step1`～`step5`、`c7` | `s1`～`s5` | 同上 | FAIL，3/12 |
| T / FNV | `8b0b67ed1b21b02bc2ad778e64c12111272c079d8ce7532bd0f7ea49a78bafbf` | `step:1`～`step:7` | `s1`～`s7` | 同上 | PASS，11/11 |

回放调用 `data_factory/l2_ndt_experiment.py::_isolated_accountability_patch`，保留 `lw.diagnostic_clause_coverage(True)` 与原任务的 `HiddenAssertionRunner`。四份 `validate_plan_fidelity(..., enforce=False)` 的违规集合均**仅**为 `PLAN_ACCOUNTABILITY_MISSING`；严格副本校验 `validate_plan_fidelity(..., enforce=True)` 也仅以该错误码失败。隔离验证的 test copy 不含无效声明；其余 L3 Schema、源快照、base hash、行锚、Patch/FIM 与独立断言仍由 `layered_harness.py::L3PatchVerifier.verify` 执行。原 Store 采用 SQLite 只读 URI 与文件读取，未追加记录。

## 2. 修复清单与双轨口径

| 文件 / 符号 | 改动及硬边界 |
|---|---|
| `data_factory/l2_ndt_experiment.py::l3_ndt_prompt`、`_ndt_l3_projection`、`_evaluation_policy`、`_run_l3_stage` | D/T 轻量通道声明必填；投影的 `accountability_ids` 直接取 `handoff_mod.accountability(handoff)['index']` 的键；提示词要求模型自己从该清单逐项声明 adopted、adapted 或 not_adopted，原文 `id 必须原样抄写，理由必须对应实际代码`，Runtime 不代填。N 组仍保留 `plan_fidelity 是可选诊断记录`，不宣称 D/T 的必填口径；`_run_l3_stage` 按组传 prompt。`_evaluation_policy` 按组记 N 可选、D/T 必填；legacy 评估政策保持不变。 |
| `data_factory/layered_harness.py::_projection_schema`、`_l3_output_schema` | 闭合投影允许 `accountability_ids`；Patch/FIM 的 `plan_fidelity` 三组声明 ID 均以该清单作为 schema enum。`validate_role_output` 仍严格调用 `validate_plan_fidelity(..., enforce=True)`，严格默认不放宽。 |
| `data_factory/l2_ndt_experiment.py::_isolated_accountability_patch`、`_run_l3_stage` | 仅原始调用被严格拒绝且原始 raw 可读、交接 `require_fidelity=true` 时复核声明：声明整体缺席，或声明通过严格 schema 后唯一违规精确为 `PLAN_ACCOUNTABILITY_MISSING`；显式 `null`、空对象、额外 key/其他违规一律不准入。隔离 test copy 移除无效声明后仍跑完整 Schema/Patch/FIM 门禁与独立任务断言；记录 `original_raw_ref`、`strict_error_code`、`declaration_error_code`、`missing_ids`、独立验证状态；`declaration_rehabilitated=False`、`strict_result_rehabilitated=False`、`training_eligible=False`。严格任务仍为 `SCHEMA_REJECTED`。 |
| `data_factory/lightweight.py::_validate_plan_links`（由 `expand_plan` 调用） | 删除从 BCS 自然语言条款搜索“允许写/allow write”推断权限的逻辑。紧凑投影没有结构化外部写入授权；检测到 external write 调用（`requests/httpx` 写方法、`os.remove/unlink`、`subprocess.run`、写模式 `open`）一律抛 `LIGHTWEIGHT_UNAUTHORIZED_EFFECT`，无论诊断开关是否开启，也无论 BCS effects 文本如何写。 |
| `data_factory/gap_compensation.py::decide_gap` | 已确认投影缺席时返回 `missingProjection`、保持 STOP；关键事实确实缺失但无取回能力时记事实原因，不再落入 `permissionDenied`。`permissionDenied` 仍用于明确权限拒绝。该改动是同类分类收紧；entry-05 的持久化 Store/summary 中未查到 `permissionDenied` 事件（SQLite 只读扫描 0 命中），entry-05 实际误报见下条与 §3。 |
| `data_factory/l2_ndt_experiment.py::evaluate_probe_gate`、`_run_experiment_impl`、`main` | 新增 `--probe-quality-report-only`，默认关；显式开启时系统性 Schema 质量失败仍列入 `quality_reasons`，不阻断后续题；来源、权限、投影缺席、关键事实、基础设施和预算仍由原门禁阻断，`blocking_reasons` 与 `quality_reasons` 分列。同时修复 entry-05 误报：`evaluate_probe_gate` 对无/空 `_frozen_projection` 的探针单列 `projection_errors=[taskid:projection_unavailable]` 与 `probe_projection_unavailable`，不再伪报 `missing_mutually_exclusive_permissions`；只有冻结投影存在而互斥/来源证据确实缺失时才记 `permission_errors` 与 `probe_permission_evidence_missing`。两类均保持 `passed=false`，`quality_report_only=true` 也不豁免。 |

### 双轨口径

| 轨道 | 原始/严格结果 | 隔离诊断结果 | 训练与导出 |
|---|---|---|---|
| 严格轨 | 保留原始响应与 `SCHEMA_REJECTED`/`PLAN_ACCOUNTABILITY_MISSING`；不回写、不追认。 | 不改变严格结果；`strict_result_rehabilitated=false`。 | `training_eligible=false`；正式训练导出关闭。 |
| 隔离诊断轨 | 仅在唯一缺陷为声明整体缺席或步骤 ID 缺失时进入；test copy 移除无效声明。 | 统一经由 `layered_harness.py::L3PatchVerifier.verify` 与 `l2_ndt_experiment.py::_verify_ndt_business` 的独立 `HiddenAssertionRunner`；记录 `original_raw_ref`、`strict_error_code`、`declaration_error_code`、`missing_ids` 与独立验证状态。 | 隔离 PASS 不追认原始声明，`declaration_rehabilitated=false`；`training_eligible=false`。 |

`data_factory/l2_ndt_experiment.py::_verify_ndt_business` 原文 `L3PatchVerifier({task['path']: task['source']})` 与 `HiddenAssertionRunner(task)` 保证隔离验证仍用独立任务断言。`data_factory/layered_harness.py::L3PatchVerifier.verify` 原文 `validate_role_output('L3', edit, projection=projection` 先于临时副本与测试，`training_eligible=False` 固定。此机制只提供业务诊断，不能补造“采用了哪些步骤”的声明。

## 3. 门禁普查表

样本横跨历史 Store 原始 L3 四份与双步骤 `tests/test_lw_ndt_p0.py::NdtP0Tests`；下表的其他触发点由既有定向测试实际调用对应验证入口。单步骤 MockTransport 的理想输出不作为本次 accountability 通过证据。

| 入口 / 原文符号 | 触发样本证据 | 阻断条件与结果 |
|---|---|---|
| L1 合同与事实，`layered_harness.py::validate_role_output` / `Runtime.resolve_l1` | `tests/test_layered_harness.py::test_l1_hole_negative_cases_and_no_string_hole_fallback`、`test_resolve_l1_trusted_event_gates_upward_and_handoff`；`tests/test_l2_ndt_lw_entry.py::test_l1_missing_fact_does_not_stop_next_task` | 非法 hole/缺失关键事实不能下发；可信 Event 决定停/继续，单题事实缺失不阻断下一题。 |
| L2 闭合 Schema 与语义校验，`l2_ndt_experiment.py::_ndt_l2_validator` / `lightweight.py::expand_plan` | entry-06 D/T 两道探针 L2 为 ACCEPTED；`tests/test_l2_ndt_lw_entry.py::test_compact_l2_validator_matches_sent_closed_branches` | 非 `l2_behavior_plan_v2`/`l2_need_context`、非法引用、未授权 `use`、副作用写操作阻断。 |
| L2 引用覆盖诊断，`lightweight.py::clause_coverage_diagnostics` | `tests/test_l2_ndt_lw_entry.py::test_lw_gap_slots_and_three_coverage_scopes`；entry-06 `l2_original_clause_coverage` | 原始严格结果与诊断覆盖分列；缺 checks/effects 不由 L3 追认。 |
| 交接闭包/顺序，`l3_plan_handoff.py::build_view_handoff` / `accountability` | `tests/test_layered_harness.py::test_view_handoff_closure_input_order_and_version_guard`；本次双步骤样本 `s1,s2` | 缺可达条款、输入顺序变动、版本不符拒绝交接。 |
| L3 声明，`l3_plan_handoff.py::validate_plan_fidelity` / `layered_harness.py::validate_role_output` | entry-06 四份原始 raw_ref；`tests/test_lw_ndt_p0.py::test_prompt_projection_schema_and_validator_agree_on_step_ids` | ID 缺失/错写、适配无理由、契约变更未上行均严格拒绝；Schema enum 与交接索引一致；N 仍可选、D/T 必填。 |
| Patch/FIM 结构与锚，`layered_harness.py::L3PatchVerifier.verify` | `tests/test_layered_harness.py::test_l3_patch_and_fim_boundaries_and_original_anchors_remain`、`test_l3_patch_snapshot_base_hash_and_original_mismatch_are_rejected`；本次坏 base hash 双步骤样本 | 路径、region、base hash、original/prefix/suffix 不符拒绝，业务测试不运行。 |
| 隔离业务验证，`l2_ndt_experiment.py::_isolated_accountability_patch` / `L3PatchVerifier.verify` | 历史四份回放 D/T ACL=3/12、D/T FNV=11/11；`tests/test_lw_ndt_p0.py::test_isolated_patch_tests_business_without_rehabilitating_declaration`（含显式 null、空对象、额外违规、坏 base hash） | 只有单一声明缺失且声明 shape 合法可进；断言 FAIL 保留，PASS 也不改严格结果；原始 raw 不被修改。 |
| 反馈与上行，`l2_ndt_experiment.py::_append_feedback` / `layered_harness.py::L3PatchVerifier._upward_gap` | `tests/test_layered_harness.py::test_l3_verification_failure_returns_gap_and_feedback_to_l2`、`test_bounds_stale_base_and_sanitized_counterexample_feedback` | 反馈限界且清洗；失败走可信上行，不泄露隐藏 case 内容。 |
| Store 原始证据与重放，`common/storage.py::Store.read` / `layered_harness.py::Runtime.invoke` | entry-06 `trace_calls.raw_ref` 四份及 `layered-role-trajectory.projection_ref`；`tests/test_l2_ndt_experiment.py::test_probe_gate_stops_remaining_tasks_on_systemic_schema_failure` | 内容寻址校验、防重复、原始严格调用保留；本次回放用只读 URI/只读文件，不改历史。 |
| 探针质量/来源/预算，`l2_ndt_experiment.py::evaluate_probe_gate` | `tests/test_lw_ndt_p0.py::test_probe_quality_switch_does_not_disable_source_or_budget_gates` 与既有 systemic schema 样本 | 默认质量失败阻断；显式仅报告可继续；来源缺失、预算超限及基础设施暂停仍阻断。`quality_report_only` 默认 `False`。 |
| 未执行/投影缺席与权限误报，`l2_ndt_experiment.py::evaluate_probe_gate` | entry-05 `experiment_summary.json::probe_gate`（`source_errors=['ablation:fnv1a_shard:missing_mutually_exclusive_permissions']`、`frozen_projections` 仅含 acl、`stop_reason='infra_pause'`）；`tests/test_lw_ndt_p0.py::test_unexecuted_probe_is_projection_unavailable_not_permission_denial` | 无/空冻结投影记 `probe_projection_unavailable`（`projection_errors`），不伪报权限违规；真实互斥证据缺失记 `probe_permission_evidence_missing`（`permission_errors`）；均阻断，报告开关不豁免。 |
| 投影缺席/权限，`gap_compensation.py::decide_gap` / `lightweight.py::expand_plan` | `tests/test_lw_ndt_p0.py::test_absent_projection_is_not_reported_as_executed_permission_violation`（含 required slot absent 分支）、`test_effect_clause_words_never_grant_operation_authority`；`tests/test_l2_ndt_lw_entry.py::test_diagnostic_effect_reference_is_not_effect_authorization` | 投影缺席独立 STOP；事实缺失无取回能力不伪报权限违规；无结构化授权的外部写入始终拒绝，关键词不能授予权限。 |
| 导出准入，`training_admission.py::admit_view` / `view_lineage.py` 相关测试 | `tests/test_view_lineage.py::test_formal_export_rejects_cross_language_chain_with_zero_rows`、`test_debug_export_is_separate_and_never_training` | `training_eligible=false` 不转为正式训练；debug 导出与正式准入分离。 |

剩余已知可触发阻断：L1 关键事实缺失、L2 非法闭合 Schema/引用、交接条款或顺序缺失、L3 本人声明仍不全、声明 shape 非法或其他声明违规、Patch/FIM 锚不匹配、隐藏业务断言失败、探针未生成投影、探针真实权限证据缺失、来源或预算冲突、学校模型/基础设施失败、HTTP/Token 预算超限、正式导出准入失败。以上均为门禁正常拒绝条件，entry-07 可能观察到；不得为通过而放宽。

## 4. 对 BIR/BCS 机制的改动

无协议、目录、认证或准入变动，BIR v0.2 / BCS v0.1 / Primitive v0.2 冻结不变。`data_factory/lightweight.py::_validate_plan_links` 只收紧实验紧凑计划中的外部写操作权限判断（BCS effects 是行为条款，不授予操作权限）；coverage 口径冻结，未改。`data_factory/l2_ndt_experiment.py` 新增的是实验投影字段、提示词与报告开关，不改变正式协议或 Primitive 安装/晋升状态。

## 5. 验收与边界

### 红线与默认值核验

- **严格默认不变**：`data_factory/l2_ndt_experiment.py::EVALUATION_POLICY` 与 `PROBE_GATE_POLICY` 常量未改；legacy view 的 `_evaluation_policy` 仍返回原评估政策；lw D/T 的 `require_fidelity` 继续为 `true`（本次只让提示词和 Schema enum 与既有投影一致）；探针门禁默认 `quality_report_only=False` 时 `passed` 仍要求质量与阻断原因全部为空；`lightweight.py` 写操作检查由“仅诊断模式”收紧为始终拒绝，未放宽任何门禁。
- **`training_eligible=false`**：`l2_ndt_experiment.py::evaluate_probe_gate`、`_isolated_accountability_patch`、`_evaluation_policy`、`_run_task_group` 与 preflight 返回均固定 `training_eligible=False`；修改文件内无 `training_eligible=True` 写入；隔离验证的 `declaration_rehabilitated=false`、`strict_result_rehabilitated=false`。
- **未授权副作用硬门禁**：`data_factory/lightweight.py::_validate_plan_links` 原文 `if write_call: raise LightweightError('do contains an unauthorized external side effect', code='LIGHTWEIGHT_UNAUTHORIZED_EFFECT', ...)`；`expand_plan` 在展开前无条件调用该函数；测试同时覆盖 `diagnostic_clause_coverage(False/True)`。
- **副作用权限禁关键词**：已删除 `authorized_effects` / `write_allowed` 及 `允许写`、`allow write`、`允许网络` 等关键词授权分支；`data_factory/` 生产代码 grep 0 命中。BCS effects 仅作行为条款，不授予外部操作权限。
- **entry-05 误报分类**：entry-05 `experiment_summary.json::probe_gate` 原文 `source_errors=["ablation:fnv1a_shard:missing_mutually_exclusive_permissions"]`，但 `frozen_projections` 仅含 `ablation:acl_decision`，fnv 未执行且无投影；修复后该情形记 `projection_errors=["ablation:fnv1a_shard:projection_unavailable"]` 与 `probe_projection_unavailable`，不再伪报权限违规，门禁仍 `passed=false`。真实互斥证据缺失另记 `permission_errors` 与 `probe_permission_evidence_missing`。
- **探针开关默认关**：`evaluate_probe_gate(..., quality_report_only=False)`、`_run_experiment_impl(..., probe_quality_report_only=False)`；CLI `--probe-quality-report-only` 为 `action='store_true'`；仅显式开启时质量原因不阻断，且 `blocking_reasons` 与 `quality_reasons` 分列。

### 验收数据

- 定向 `tests.test_lw_ndt_p0`（normal 与 -O 均 `Ran 6 tests ... OK`（normal 0.846s，-O 0.919s，EXIT=0））。
- 相关定向（normal 模式 `tests.test_lw_ndt_p0`、`tests.test_l2_ndt_lw_entry`、`tests.test_l2_ndt_experiment`、`tests.test_l2_gap_compensation`、`tests.test_lightweight`、`tests.test_l2_lightweight_plan`、`tests.test_layered_harness` 共 `Ran 154 tests in 578.051s`，**OK**；-O 由全量套件覆盖）。
- 全量双模：本仓实际 **1290 项**（非 AGENTS.md 旧记的约 460 项），两模式均无 failure；普通模式 `Ran 1290 tests in 4117.039s`，`FAILED (errors=6, skipped=1)`（EXIT=1，1283 通过 + 1 预期跳过）；-O 模式 `Ran 1290 tests in 4132.991s`，`FAILED (errors=6, skipped=1)`（EXIT=1，1283 通过 + 1 预期跳过）。跳过项为 `tests.test_data_factory.FactoryTests.test_DF_T21_export_json_parquet_readback`（DF_T21，预期）。6 项 error 全部是 `tests.test_supervisor_web.HttpServerTests` 在 `socket.socket(...)` 处的 `PermissionError: [Errno 1] Operation not permitted`，属于工作区沙箱对 socket 的系统级拒绝，不是断言失败。
- D1/D2（`-B -m unittest discover -s d1-d2 -v`：`Ran 6 tests in 0.383s`，OK（该目录仅 `test_d1_oracle.py`）；按 AGENTS 期望的 D1 10 + D2 6 显式运行 `tests.test_d1_and_teacher_trials` 与 `tests.test_d2_pilot`：`Ran 16 tests in 19.277s`，**OK**，EXIT=0）。
- 冻结审计：冻结检查包含在全量套件中；除上述 6 项沙箱 socket error 外，其余 1283 项（含冻结检查）全部通过，未见冻结违规。`reports/data_factory/semantic-kernel-v03/verify_release.py` 已过期（硬编码 335/350），按项目指令未用它做验收。
- 沙箱 socket 类错误与沙箱外复核：守夜已于 2026-12-24 21:05 在沙箱外（SSH 直连本机）复核 supervisor_web 双模均 Ran 29 tests OK，6 项 socket error 确认为沙箱限制，全量双模实际 1289 通过 + 1 预期跳过。
- 测试改动清单：新增 `tests/test_lw_ndt_p0.py` 六个测试（双步骤 ID 提示词/投影/Schema/Validator 一致性及 N 可选口径；隔离 Patch 门禁、独立业务验证与显式 null/空对象/其他违规/坏 base hash 拒绝；自然语言 effects 不授予外部操作；探针质量开关默认严格且不影响来源/预算；entry-05 未执行/投影缺席与真实权限缺失分类；投影缺席分类）。既有 `tests/test_l2_ndt_lw_entry.py` 只将提示词版本断言由 `lw-ndt-handoff-parity-20261224-v2` 更新为 `lw-ndt-accountability-20261224-v3`。跳过测试：无；放宽断言：无；coverage 口径：未改。
- 未运行真实模型实验 entry-07；未读取密钥值、未修改 `configs/.env`；未提交 `ARA-R` 或 `runs/`；未 commit/push。

## 6. entry-07 完整命令（仅供守夜核验推送后执行；本次未运行）

```bash
cd ~/Minari/data-factory/behavior-prototype
set -a
source ~/.codex/env
set +a
.venv-df/bin/python -m data_factory.l2_ndt_experiment \
  --view lw/0.1 \
  --routing-mode evidence \
  --retrieval-policy core_v1 \
  --task-version lw-ndt-tasks-20261223-v1 \
  --run-id lw-ndt-20261224-entry-07 \
  --shared-l1-run-id lw-ndt-20261224-entry-07-shared-L1 \
  --store-root reports/data_factory/runs/lw-ndt-20261224-entry-07 \
  --report-path reports/data_factory/LW_NDT_ENTRY07_RESULT_20261224.md \
  --diagnostic-clause-coverage \
  --disable-paid-repair \
  --expected-school-model qwen3.8-27b \
  --total-call-limit 48 \
  --probe-quality-report-only
```
