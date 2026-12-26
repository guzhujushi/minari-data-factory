# 调用账本、完整检索与训练候选记录（工单 3/7，2026-12-26）

## 结论

本工单在工单 2 迁移 `138c34d` 的基础上完成 T1–T3 不可补回项，并让每次有效角色决策直接形成候选训练记录：

1. **T1 运行记录可复现**：每次 run 的 `lw-d` manifest 与 trace/ledger 现记录实际采样参数（`temperature` / `top_p` / `seed` / `candidate_count` / `supported_parameters` / `sent_parameters`）、教师模型配置版本与 provider 实际返回的模型版本、`repo_commit`、完整 `tool_definitions` 与 `visible_scope`，不再以 `UNKNOWN` 或硬编码占位。每次模型调用的原始可见输入也被内容寻址保存（`kind='layered-call-input'`），并写入 ledger 的 `input_ref` / `sampling` / `model_version`。
2. **T2 完整检索证据**：`_build_frozen_l2_projection` 现可在压缩前捕获完整投影；`lw-d-batch-v1` 调用 `_freeze_projection_record` 并落盘 `lw-d-primitive-projection` 摘要 + `ndt-frozen-retrieval-projection` 侧车。Top-K 召回、排序、过滤/拒绝原因、权限、omit、`catalog_digest`、`catalog_snapshot_version`、`cache_identity` 等全部可查；教师侧仍只看封闭 compact 投影（仅 5 个字段，不含 `primitive_projection`）。
3. **T3 跨层血缘**：L1→L2、L2→L3 通过既有 `LayeredRuntime.handoff` 形成真实 handoff 视图；L1/L2/L3 调用视图、恢复观察视图、L3 验证视图均写入 `parent` + `parent_refs`，view `versions.catalog` 使用真实 catalog digest 而非 placeholder。候选记录可沿 `parent`/`parent_refs` 回溯到 L1/L2/L3 调用、handoff、工具观察和验证。
4. **每次有效角色决策直接形成候选训练记录**：每次被 Validator 接受的 L1/L2/L3 调用（含 gap 请求、补偿恢复、修复成功输出）都在既有 `Store` raw 通道生成一条 `kind='lw-view-record'`、`purpose='candidate_training'` 的候选记录，内含自含输入/输出引用与摘要以及教师生成、Runtime 装配、工具观察、验证、软评价、准入的字段级分离；同时 `RoleQueue` 候选记录通过 `candidate_view_refs` 引用这些 view record，不新建存储表/JSONL。修复调用的原始输入与原始输出均保留在 ledger、`teacher-repair-call-io`、`teacher-visible-input` 和 repair candidate 中。

**验收结论：定向测试全部通过；历史不可变响应离线重放 8/10（strict first-pass 8、business pass 8）不退化；D1/D2 6/6 通过；冻结路径 diff 为空；零真实 API。** 全量双模在 Codex 沙箱内各运行 1366 项一次：常模 2835.693 秒、`-O` 模 2890.830 秒，均为 `FAILED (errors=6, skipped=1)`——6 个 ERROR 全部是 `test_supervisor_web.HttpServerTests` 在沙箱内创建回环 socket 的 `PermissionError: [Errno 1] Operation not permitted`（与本仓库前序工单相同环境限制），0 FAIL；1 skipped 为既有 `DF_T21`（datasets/pyarrow 未安装）。本报告按“不 commit、不 push、守夜核验”交付，未做任何 commit/push。

## 改动清单

| 文件与符号 | 改动与原文证据 |
|---|---|
| `data_factory/l2_ablation.py::AblationRoleProducer.__init__` / `sampling_descriptor` / `_post_result` | 增加显式采样参数 `temperature` / `top_p` / `seed` / `candidate_count`（默认保持 `temperature=0`、其余不发送）。实际请求体使用 `temperature=self._temperature` 并 `body.update(self.sampling_body_fields())`；描述符原文 `'supported_parameters': [...]`、`'sent_parameters': sent`、`'not_sent': not_sent`、`'request_fields_digest': digest(body)`。 |
| `data_factory/l2_ndt_experiment.py::NDTRoleProducer._post_result` / `repair` | 请求体使用继承的实际采样参数；从 provider 响应提取 `payload.get('model')`，原文 `'model_version_source': ('provider_response' if served_model else 'configured')`、`'sampling': self.sampling_descriptor()`；repair 返回 `'request': {'system': system, 'visible': ..., 'response_schema': ...}` 供原始输入保留。 |
| `data_factory/trace_ledger.py::TraceLedger.finish` | 可选字段写入不可变调用记录：原文 `"sampling": sampling`、`"model_version": model_version`、`"model_version_source": model_version_source`、`"input_ref": input_ref`、`"input_digest": input_digest`、`"template_digest": template_digest`、`"schema_digest": schema_digest`；`record_call` 透传同名参数。 |
| `data_factory/layered_harness.py::StatelessRoleInvoker.invoke` | 每次模型调用前构造并保存可见输入 artifact（`kind='layered-call-input'`，含 projection、response_schema、role_definition、session_policy、模板/提示摘要），将 `input_ref` / `input_digest` / `sampling` / `model_version` 写入 ledger 与 `layered-role-trajectory`；原文 `public(call_input)`、`input_ref = self.store.artifact(call_input)`。 |
| `data_factory/lw_d_batch.py::_sampling_snapshot` / `_model_version_snapshot` / `_repo_commit` / `_tool_definitions_snapshot` / `_visible_scope_snapshot` | 生成 run manifest 的实际配置快照。原文包括 `'repo_commit'`（读取 `.git/HEAD`，40 位 hex）、`'l0_read_only_tools': l0_tools`、`'excluded': ['full_reference', 'hidden_cases', 'hidden_obligations', 'expected_semantics', 'answer_leak_terms', 'private_canary', 'recovery_sources_before_recovery']`、`'private_evaluator_refs_visible_to_teacher': False`、`'temperature': teacher_profile.get('temperature')`、`'candidate_count': ...`。 |
| `data_factory/lw_d_batch.py::run_batch_lane` | manifest 写入 `repo_commit` / `tool_definitions` / `visible_scope` / `sampling` / `model_version` / `model_version_source` / 非空 `config_digest`；`teacher-batch-input` 同步记录摘要；`LwTraceRecorder` 把 `reproducibility`（manifest/commit/tool/scope/sampling digest）带入每条 trace 记录；原文 `record_run_manifest(store, run_manifest)`。 |
| `data_factory/trace_capture.py::build_run_manifest` | 向后兼容新增 `sampling` / `model_version` / `model_version_source` / `unknown_reasons` 与 `sampling_digest` / `visible_scope_digest`；仍经 `redact_payload` 与 `_store_safe_manifest_view` 清洗，不改变旧调用默认 UNKNOWN 行为。 |
| `data_factory/l2_ndt_experiment.py::_build_frozen_l2_projection` / `_freeze_projection_record` | `_build_frozen_l2_projection` 新增可选 `capture`，在 compact 返回前保存 `capture['full_projection'] = copy.deepcopy(projection)`；`_freeze_projection_record` 补齐并落盘 `ranked_ids`、完整 `filtered`、`filtered_reasons`、`omitted_ids` / `omitted_count`、`top_n` / `max_chars`、`executor_snapshot_digest`、`catalog_snapshot_version`、`cache_identities`、`primitive_permissions`、完整 `projection.primitive_projection.evidence`。原文 `catalog_snapshot_version=snapshot_version`、`ranked_ids=ranked_ids`、`filtered=filtered_rows`、`omitted_ids=omitted_ids`、`cache_identities=cache_identities`。 |
| `data_factory/lw_d_batch.py::_run_job_flow` | L2 投影构建时传 `capture`，随后写 `lw-d-primitive-projection` 摘要、`ndt-frozen-retrieval-projection` 侧车和 frozen artifact；view `versions` 传入真实 `catalog` / `provider` / `catalog_snapshot` / `executor_snapshot`；L1→L2 / L2→L3 调用 `_record_handoff_view`（内部调用既有 `runtime.handoff`）；L3 验证通过 `_record_layered_verification` 写入 `layered-verification-result` 与对应 view。 |
| `data_factory/trace_capture.py::record_view` | 新增 `parent_refs` 校验与落盘：逐个 `_parent_reasons(store, ref)`，不合法时写入 quarantine 原因 `parent_refs[i]:...`；原文 `quarantine_reasons.append(f"parent_refs[{index}]:{reason}")`。兼容原有 `parent` 单值语义。 |
| `data_factory/layered_harness.py::LayeredTrajectory._record_invocation_view` / `_record_handoff_view` / `_record_verification_view` / `record_invocation` / `LayeredRuntime.invoke` / `LayeredRuntime.resume_information` | 视图写入 `parent` / `parent_refs`、角色/尝试/调用类型/模型生成标记/transport/template_digest/schema_digest/input_ref/sampling/model_version；handoff 视图记录 `from_role` / `to_role` / `direction` / `handoff_kind` / `message_digest`，`model_generated=False`、`runtime_assembled=True`；verification 视图从结果继承 `parent`/`parent_refs` 并记录 `run_id`（由 `_record_layered_verification` 注入），原文 `reasons.pop('parent', None)`。`StatelessRoleInvoker.invoke` 接收并透传 `parent` / `parent_refs`。 |
| `data_factory/bidirectional_recovery.py::resume` | 恢复调用透传 `parent` / `parent_refs` 到 `runtime.invoke`，使补偿调用的 invocation view 能挂到原缺口视图/恢复观察视图上。 |
| `data_factory/lw_d_batch.py::_record_handoff_view` / `_record_layered_verification` / `_record_repair_candidate_views` / `_record_missing_role_candidates` | handoff 视图记录失败时写 `lw-d-lineage-recording-fallback` 并继续（本次所有运行该 fallback 记录为 0）；`_record_repair_candidate_views` 对已验证 repair 调用生成候选 view；`_record_missing_role_candidates` 为直接 `run_job` 路径补齐候选 view（复用同一构造器）。 |
| `data_factory/layered_contrast.py::RoleRepairAdapter._repair_input` / `_repair_call_metadata` / `stage` / `_record_result` | 修复调用保存原始输入 artifact：原文 `kind='repair-call-input'`、`system_prompt_digest`、`visible`、`response_schema`、`failure`、`last_failed_candidate`；修复输出通过既有 `raw_ref` 落盘；ledger 记录 `input_ref` / `input_digest` / `sampling` / `model_version` / `model_version_source`；repair result 记录 `input_ref` / `raw_ref` / provider / model / sampling。 |
| `data_factory/lw_d_role_worker.py::record_role_decision_candidate` | 复用 `trace_capture.record_view` 写入自含候选 view：原文 `kind='lw-role-decision-input'`、`invocation='candidate:%s:%s' % (role, invocation_id)`、`purpose=purpose`、`training_eligible=False`、`negative_control=bool(negative_control)`；`supervision` 分 `input` / `output`，`separation` 固定六个字段 `teacher_generation` / `runtime_assembly` / `tool_observation` / `verification` / `soft_evaluation` / `admission`，并写入 `"admission": {"status": "NOT_ADMITTED", "training_eligible": False}`。 |
| `data_factory/lw_d_role_worker.py::LwDRoleWorker._record_decision_view` / `_candidate` / `invoke` / `resume_information` / `on_request` / `finish` | 每次 accepted `invoke` / `resume_information` 后立即生成候选 view；若 `message['transport']=='repair'` 则选用最新 repair ledger 行的输入/输出并标记 `label_scope='verified_repair_output'`；`_candidate` 将 `teacher_content`、`runtime_assembly`、`tool_observations`、`verification`、`soft_evaluation`、`admission` 分离，并追加 `candidate_view_refs` 与 `supervision`；L0 工具观察和确定性交付 candidate 明确 `model_generated=False`、`runtime_assembled=True`、`not_teacher_supervision=True`、`negative_control=False`。 |
| `data_factory/lw_d_batch.py::LwTraceRecorder` | `teacher-visible-input` / `teacher-model-settlement` 携带 `sampling` / `model_version` / `input_ref` / 模板与 schema 摘要；`record_ledger_calls` 为 repair 调用补齐 `teacher-visible-input`（`call_kind='repair'`）与 `teacher-repair-call-io`（input_ref/raw_ref/result_ref）；原文 `kind='teacher-repair-call-io'`。 |

## 对 BIR/BCS 机制的改动

无。未修改 `behavior_proto/`、`data_factory/adapters/validator.py`、`data_factory/common/schema.py`、`data_factory/primitive_*`、`reports/data_factory/semantic-kernel-v03/`、`schemas/` 或冻结的 BIR/BCS/Primitive/Validator/coverage 口径；未新增 Primitive 准入、未改变 `training_eligible=false` 与正式导出关闭状态。本工单仅增加调用/视图/候选证据记录与 lineage 接线。

## 验收数据

### 1. 定向离线验收（全部零真实 API）

| 验收集 | 结果 |
|---|---|
| 新增 `tests/test_lw_d_ledger_candidates.py`（5 项：T1 实时 mocktransport manifest/trace/ledger、schema repair 原始输入输出与候选、T2 检索证据/冻结快照、T3 跨层血缘与因果链重构、T4 每次有效角色决策候选与装配/负对照分离） | `Ran 5 tests in 44.655s — OK` |
| `tests.test_lw_d_production_entry`（7 项，含离线双任务、schema repair、安全停止、守卫） | `Ran 7 tests in 95.833s — OK` |
| `tests.test_lw_d_trial10_prep`（12 项，含十题离线端到端、L1 契约修订、L1/L2 修复与防泄漏） | `Ran 12 tests in 399.008s — OK` |
| `tests.test_role_queue` + `tests.test_lw_d_role_statistics`（11 项） | `Ran 11 tests in 17.159s — OK` |
| `tests.test_repair_wiring` + `tests.test_layered_contrast`（38 项） | `Ran 38 tests in 177.899s — OK` |
| `tests.test_bidirectional_recovery` + `tests.test_l2_attribution_retrieval` + `tests.test_l2_ndt_lw_entry`（49 项） | `Ran 49 tests in 140.741s — OK` |
| `tests.test_l2_ndt_experiment` + `tests.test_l2_ablation`（39 项） | `Ran 39 tests in 545.345s — OK` |
| `tests.test_trace_capture` + `tests.test_view_lineage`（48 项，含新增视图/redaction/准入对照） | `Ran 48 tests in 21.723s — OK` |
| 历史不可变原始响应离线重放（`/tmp/lw_d_saved_proposal_replay_20261226.py`，只读历史 Store、无 DeepSeek 修复调用） | manifest digest `01cec1d73a6e8e7c00a9875fea0557889ba2298c4ca4c1c45f4761aa0930fa1f`；8 PASS / 1 SAFE_STOP / 1 FAILED；`first_pass=8`、`business_pass=8`、`trace_complete=true`、`training_eligible=false`；`stage_counts` 与工单 2 一致：raw 0 / assembly 5 / recovery 8 / repair 0 / business 8 |
| D1/D2（`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`） | `Ran 6 tests in 0.420s — OK`（按当前 `d1-d2` 实际发现数；前序报告同为 6/6） |

> 上表定向测试在开发过程中执行；最终代码状态以第 2 节全量双模（两模各 1366 项）为准，全量运行中除 6 个沙箱 socket 环境错误与 1 个既有 DF_T21 跳过外全部通过。

### 2. 全量双模终局一次（代码冻结后各运行一次）

| 模式 | 项数 | 耗时 | 结果 |
|---|---|---|---|
| 常模 `.venv-df/bin/python -m unittest discover -s tests` | 1366 | 2835.693 秒 | `FAILED (errors=6, skipped=1)`；0 FAIL；1359 项通过；6 个 ERROR 全为 `test_supervisor_web.HttpServerTests` 的沙箱回环 socket `PermissionError: [Errno 1] Operation not permitted`（`test_get_six_routes_200_and_unknown_404`、`test_serve_binds_ipv6_loopback`、`test_signoff_confirm_false_not_counted`、`test_signoff_missing_fields_400_no_execution`、`test_signoff_not_wired_501_no_side_effect`、`test_signoff_simulated_per_item_called_once`）；1 skipped 为既有 `DF_T21` |
| `-O` 模 `.venv-df/bin/python -O -m unittest discover -s tests` | 1366 | 2890.830 秒 | 同样 `FAILED (errors=6, skipped=1)`；0 FAIL；1359 项通过；同样 6 个 `test_supervisor_web.HttpServerTests` 回环 socket `PermissionError`；1 skipped 为 `DF_T21` |

说明：本沙箱禁止创建回环 socket，6 个错误均发生在 `tests/test_supervisor_web.py::HttpServerTests._start` → `data_factory/supervisor_web.py::serve` 的 `socket.socket` 初始化阶段，不在本工单改动路径；与前序工单 1/2 报告记录的环境限制一致。本工单按“不 commit、不 push、守夜核验”交付，请守夜在沙箱外完成该 6 项双模复核并据此记最终双模全绿；本报告不将沙箱内 6 个环境错误写成通过。

### 3. 冻结 diff 与红线自查

- `git diff --name-only -- behavior_proto data_factory/adapters/validator.py data_factory/common/schema.py data_factory/primitive_ingest.py data_factory/primitive_mining.py data_factory/primitive_variants.py reports/data_factory/semantic-kernel-v03 schemas`：**空输出**。
- 变更面：9 个 `data_factory` 源文件 + 1 个新增测试文件 `tests/test_lw_d_ledger_candidates.py`；未修改 `docs/ARA-R-proposal-20261217.md`、`reports/data_factory/runs/`、未跟踪基线文件，未暂存。
- 零真实 API：全量验收使用离线 transcript 与 `httpx.MockTransport`；`configs/data_factory.json` 保持 `network_enabled=false`、`paid_provider_enabled=false`、`max_paid_budget=0`；未读取/打印 `.env` 或密钥值；未调用付费 API。
- `training_eligible=false`：manifest、trace、ledger call、frozen projection、所有 role-candidate 与 candidate_training view 均显式 `training_eligible=false`；`RoleQueue.complete` 仍拒绝非 false 的准入。候选 view 通过现有 `build_view_source_index` + `admit_view` 复核时返回 `purpose_not_admitted:candidate_training`，正式训练准入/导出仍未开启。
- 未使用 `git add -A`；未 commit、未 push。

## 测试改动清单

- 新增 `tests/test_lw_d_ledger_candidates.py`（5 项）：
  - `test_manifest_trace_and_ledger_keep_actual_sampling_model_and_scope`：mocktransport 实际发送与 manifest/ledger/settlement/trace 逐项核对；
  - `test_schema_repair_keeps_raw_input_output_and_repair_candidate`：修复调用原始 input/output、visible input、repair trace 与候选 view；
  - `test_retrieval_evidence_and_formal_catalog_snapshot_are_persisted`：完整检索证据、frozen sidecar、compact 投影不丢证据、catalog 快照版本；
  - `test_cross_layer_lineage_and_causal_chain_are_reconstructable`：handoff/verification/recovery 视图 parent/parent_refs 与候选因果链；
  - `test_every_valid_role_decision_forms_candidate_evidence_and_not_negative`：每次 accepted 角色调用对应候选、自含 input/output、字段级分离、Runtime 装配不冒充教师监督/负对照、exporter gate 拒绝未准入候选。
- 未修改、未跳过、未放宽任何既有测试或断言；`DF_T21` 仍为既有 `datasets`/`pyarrow` 缺依赖跳过（非本工单新增）。
- 全量测试数由工单 2 的 1361 项增至 1366 项（正好 +5 新增测试）；未删改其他测试。

## 限制与后续

- 全量双模在沙箱内各有 6 个 `test_supervisor_web.HttpServerTests` 回环 socket 环境错误，已如实列出；守夜需在沙箱外复核这 6 项（前序工单已同类复核通过），本报告未把它们写成通过。
- 采样参数默认仍保持 temperature=0，`top_p`/`seed`/`n` 默认不发送并在 `not_sent` 中说明原因；如未来启用多候选（`candidate_count>1`）需由上层正式模式/工单显式配置，本工单不改变单候选试生产范围。
- 候选记录是 `purpose='candidate_training'` 的 `lw-view-record`，`training_eligible=false`；正式 exporter 的 `lw-view-record→task_record` 适配与训练准入仍按审计 Step 8/9 的后续工单处理，本工单未越权开启正式导出或训练准入。
- 本次未发生需要跳过的功能阻塞；handoff/lineage 记录 fallback 在全部定向和离线运行中为 0 条。
