# Lightweight BIR/BCS 真实实验入口接线实现报告（2026-12-23）

## 结论

**本单范围的离线接线验收 PASS**：N/D/T 实验入口已支持显式 `view`、`routing_mode`、`retrieval_policy` 三个变量；`lw/0.1` 已接入 D/T Runtime、真实投影、输出 Schema、提示词、语义校验、L3 handoff、修复与预算预估；D/T 实际输出 `l2_behavior_plan_v2`；新 run_id/共享 L1 run_id/task_version/Store/报告路径均与 2026-12-22 旧结果隔离；付费修复默认关闭，仅学校免费模型；MockTransport 端到端验收覆盖 D/T 交付、L3 局部补全、证据补偿、真实缺失信息停止和修复路径；实际请求的 Schema/提示词/版本与预算生成路径一致；F 视图关联可追溯且正式准入全部拒绝、无正式导出记录。

- 本报告不宣称真实模型实验或全量 discover 已执行；本单只做离线 MockTransport 与 preflight，未调用真实模型/API、未启用付费调用。
- 按要求未 `git add`、未 commit、未 push；`docs/ARA-R-proposal-20261217.md` 未触碰；`reports/data_factory/runs/` 保持未跟踪。
- `training_eligible=false` 贯穿摘要、分组结果、handoff、验证、拒绝与预算记录；`binding_authorized=false`、`executable=false`，未绑定/安装任何 Primitive，未生成正式训练导出。

## 改动清单

| 文件与符号 | 改动与代码证据 |
|---|---|
| `data_factory/l2_ndt_experiment.py::run_experiment` | 显式新增 `view`、`routing_mode`、`retrieval_policy`、`run_id`、`shared_l1_run_id`、`task_version`、`allow_paid_repair` 参数。lw/0.1 分支：`run_id = run_id or ('l2-ndt-lw-' + uuid.uuid4().hex[:12])`、`shared_l1_run_id = shared_l1_run_id or (run_id + '-shared-L1')`、`if task_version is None: raise ValueError('lw/0.1 requires an explicit task_version')`、默认 Store `ROOT / 'reports' / 'data_factory' / 'runs' / run_id`、默认报告 `Path(store_root) / 'preflight_report.md'`；`allow_paid_repair is None` 时 `allow_paid_repair = view == layered.LEGACY_VIEW`，因此 lw 默认 `False`、legacy 默认保持 `True`。摘要记录 `view`、`routing_mode`、`retrieval_policy`、`task_version`、`run_ids`、`shared_l1_run_id`，lw 另记录 `report_path`；`models.repair` 在关闭时原文 `'DISABLED'`。 |
| `data_factory/l2_ndt_experiment.py::run_experiment` / `_build_ctx` | 实验路径通过 `runtime_options` 接入 lw：D/T 传 `view=LIGHTWEIGHT_VIEW`、`arm=group`、`versions={'experiment': VERSION, 'mode': view, 'task_version': task_version or VERSION}`；N 与共享 L1 保持 `legacy` 视图。legacy 运行不传 `runtime_options`，恢复基线构造参数。lw 下将学校 producer 的初始提示词共享给修复 producer：`repair_producer._initial_prompts = school_producer._initial_prompts`。 |
| `data_factory/l2_ndt_experiment.py::d_l2_prompt`、`t_conversion_prompt`、`t_equivalence_review_prompt`、`l3_ndt_prompt` | lw/0.1 的 D 提示词原文：`你是 Minari D 组行为规划教师（轻量通道 lw/0.1）。只输出符合 response_schema 的 JSON：l2_behavior_plan_v2 或 l2_need_context`，并明确禁用 v1 的 `target`/`goal_ref`/`contract_ref`/`schema_version`/`proposals`；T 提示词原文：`仅编码 N 计划已写出的语义，不得自行补写 N 未提及的义务、分支、异常、依赖、状态或副作用`；独立等价审查按 `view` 选择 `l2_behavior_plan_v2`；L3 复用轻量后缀。legacy 分支字符串与摘要保持不变（`test_versioned_prompts_keep_legacy_digests_and_do_not_leak_answers` 通过）。 |
| `data_factory/l2_ndt_experiment.py::_build_frozen_l2_projection` | 传入 `retrieval_policy` 到真实检索：`policy=retrieval_policy`；lw 视图先完成同一份检索投影，再把候选压成有界别名 `p1..` 并构造封闭紧凑投影 `node_id`、`bcs`、`symbol_scope`、`candidates`，最后调用 `layered.validate_role_projection('L2', compact, view=layered.LIGHTWEIGHT_VIEW)`。检索证据仍在冻结记录中，`binding_authorized=False`、`executable=False`。 |
| `data_factory/l2_ndt_experiment.py::_ndt_l2_schema`、`_ndt_l2_validator`、`score_plan_semantics` | D/T 实际下发 Schema 原文：`'oneOf': [lw.plan_branch(limits=resolved), layered._gap_message_schema('L2', target, resolved)]`，只含 `l2_behavior_plan_v2`/`l2_need_context` 两支，不包含 v1 或严格 BIR/Primitive 分支；validator 在 `layered.validate_role_output(... view=view)` 后再次调用 `layered._validate_against('L2', document, validated)` 强制与线上 Schema 同封闭集；语义统计对 lw 步骤使用 `after` 与 `effects` 字段。 |
| `data_factory/l2_ndt_experiment.py::_ndt_l3_projection`、`_verify_ndt_business`、`_record_plan_handoff` | lw D/T 的 L3 投影原文：`handoff = handoff_mod.build_view_handoff(l2_content, l2_projection['bcs'])`、`plan_handoff=handoff`、`require_fidelity=True`，再校验 `view=view`；业务验证调用 `layered.L3PatchVerifier(...).verify(..., view=view)`；handoff 记录写 `handoff_schema`（实测 `lw_handoff_01`）、`l2_plan_kind` 与 `l2_plan_digest`。 |
| `data_factory/l2_ndt_experiment.py::NDTRoleProducer.propose`、`repair`、`_repair_request_material`、`_estimate_repair_call` | lw 的修复请求使用该角色最近一次初始系统提示词（保存于 `_initial_prompts`）而不是回退到旧模板：`system, visible = _repair_request_material(role_id, projection, response_schema, system_prompt=prompt, view=self.view)`；修复沿用实际 `response_schema` 并向 DeepSeek 路径发送同一 lw 提示词/Schema；预算修复估算同步传 `view` 与 `system_prompt`。付费关闭时 `repair_disabled_reason='paid repair disabled'`，不会发起付费调用。 |
| `data_factory/l2_ndt_experiment.py::precompute_budget` | 新增 `retrieval_policy`、`view` 预算输入；lw 用占位 L1 构造紧凑本地投影与 D/T Schema/提示词；legacy 局部投影保留 `l1_content=None`，实测默认 `precompute_budget(ndt_tasks())` 与基线 263b05c 完全相等（含全部 caps）。 |
| `data_factory/l2_ndt_experiment.py::_projection_summary`、`run_experiment` 冻结/配对摘要 | 投影摘要接收显式 `retrieval_policy`，lw 紧凑投影不再回落为 `legacy`；冻结元数据写 `projection_digest`（检索全投影）与 `model_projection_digest`（D/T 紧凑模型投影），`paired` 同时保存两者并区分组内摘要；`view` 写入冻结记录与 summary。 |
| `data_factory/l2_ndt_experiment.py::write_preflight_report`、`main` | lw preflight 报告单独渲染并放入独立 Store 路径，报告明确“零真实 API 调用”、三变量、学校模型、`付费修复：DISABLED`、`training_eligible：false`、预算与边界；CLI 提供 `--view`、`--routing-mode`、`--retrieval-policy`、`--run-id`、`--shared-l1-run-id`、`--task-version`、`--disable-paid-repair`；legacy 默认报告路径保持原行为。 |

## 验收实测

| 验收项 | 实测结果 |
|---|---|
| 定向双模主回归（常模） | `.venv-df/bin/python -m unittest tests.test_l2_ndt_lw_entry tests.test_l2_ndt_experiment -v`：31 tests，700.153s，OK；日志 `/tmp/df-lw-final-normal.log` |
| 定向双模主回归（`-O`） | `.venv-df/bin/python -O -m unittest tests.test_l2_ndt_lw_entry tests.test_l2_ndt_experiment -v`：31 tests，700.830s，OK；日志 `/tmp/df-lw-final-opt.log` |
| 相关回归（常模） | `test_lightweight`、`test_l2_lightweight_plan`、`test_layered_harness`、`test_view_lineage`、`test_trace_capture`：129 tests，72.258s，OK；日志 `/tmp/df-lw-related-normal.log` |
| 相关回归（`-O`） | 同上 129 tests，69.569s，OK；日志 `/tmp/df-lw-related-opt.log` |
| D1/D2（常模） | `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`：6 tests，0.409s，OK |
| D1/D2（`-O`） | 6 tests，0.448s，OK |
| Preflight（零真实 API） | `.venv-df/bin/python -m data_factory.l2_ndt_experiment --preflight --view lw/0.1 --routing-mode evidence --retrieval-policy core_v1 --run-id lw-ndt-20261223-entry-01 --task-version lw-ndt-tasks-20261223-v1 --disable-paid-repair --store-root reports/data_factory/runs/lw-ndt-20261223-entry-01 --report-path reports/data_factory/LW_NDT_ENTRY_PREFLIGHT_20261223.md`：退出 0，返回 `status=PREFLIGHT`、`training_eligible=false`；日志无真实 API；报告 `reports/data_factory/LW_NDT_ENTRY_PREFLIGHT_20261223.md` |
| Preflight 预算 | 6 题，HTTP 硬上限 48、首过计划 42；逐臂 HTTP `{SHARED-L1:8, N:13, D:13, T:14}`；Token caps `{shared_l1:81001, N:224046, D:180142, T:229480, global:714669}`；Store 预算 `reports/data_factory/runs/lw-ndt-20261223-entry-01/preflight_budget.json` |
| Legacy 默认对照 | 当前 `precompute_budget(ndt_tasks())` 与基线 `263b05c` 的结果完全相等（`legacy_precompute_equal True`；legacy caps `shared_l1=81001, N=224046, D=255287, T=334406, global=894740`）；legacy 预检测试亦通过 |
| 测试规模与跳过 | 新增 `tests/test_l2_ndt_lw_entry.py` 6 项；既有两个定向模块合计 31 项；未跳过（skip）任何测试，未放宽既有断言 |
| 真实模型实验 | **未执行**（本单不启动真实实验）；MockTransport 离线验收通过，preflight 为唯一预算产物 |

MockTransport 验收覆盖：D/T 成功交付（`tests/test_l2_ndt_lw_entry.py::test_d_t_deliver_compact_wire_l3_edit_and_f_lineage`，D/T 输出 `l2_behavior_plan_v2`、L3 `lw_handoff_01` 局部 patch 通过）；证据补偿（`test_evidence_compensation_and_real_missing_fact_stop`，共享 L1 仅两次调用）；真实缺失信息停止（L2 缺口与 T 继承停止，不调用 L3）；付费修复路径（`test_lw_repair_uses_compact_prompt_schema_and_paid_override`，MockTransport 的 DeepSeek 修复请求仍带 lw 提示词/Schema）；零 HTTP preflight 与三变量独立（`test_lightweight_preflight_zero_http_and_explicit_three_variables`，`transport` 若被调用即抛断言）；CLI 独立 Store 与报告路径（`test_cli_preflight_defaults_lw_report_inside_isolated_store`）；封闭分支校验（`test_compact_l2_validator_matches_sent_closed_branches`）。

实际请求一致性证据：`test_d_t_deliver...` 从 MockTransport 请求体解析线上 system 提示词与 JSON Schema，断言 D/T L2 请求 Schema 恰为 `_ndt_l2_schema(..., view='lw/0.1')` 的 `[l2_behavior_plan_v2, l2_need_context]` 两支，D/T L2 提示词分别以 `d_l2_prompt(view='lw/0.1')` / `t_conversion_prompt(view='lw/0.1')` 开头且不含 `l2_behavior_plan_v1`，D/T L3 提示词以 `l3_ndt_prompt(view='lw/0.1')` 开头、投影 `plan_handoff.schema == 'lw_handoff_01'`，全部 `visible.version == layered.LAYERED_VERSION`；同时断言每条发送前 `reserve` 的 `prompt_estimate == conservative_token_estimate(system + '\n' + canonical(visible))` 且 `reserved_tokens == prompt_estimate + completion_max + TOKEN_OVERHEAD`。

F 关联与正式导出证据：`tests/test_l2_ndt_lw_entry.py::test_d_t_deliver_compact_wire_l3_edit_and_f_lineage` 对 D/T Store 逐条校验 `lw-view-record` 的必需字段、`arm`、`versions.mode == 'lw/0.1'`、`versions.task_version == 'fixture-v1'`、`training_eligible is False`、`view_digest == view_record_digest(view)`，并要求至少一条 `parent` 指向同 Store 的视图记录；构建 `build_view_source_index(views)` 后对每条视图调用 `admit_view(view, manifest)`，断言命中 `arm_not_admitted:D/T`（正式准入拒绝）。同时断言所有 raw 记录 `training_eligible` 不为 True、无 `training-export` 记录，`data_pairing.tiered_training_eligibility.formal_export_allowed is False`、`all_training_eligible_false is True`。

## 测试改动清单

- 新增 `tests/test_l2_ndt_lw_entry.py`，6 项离线验收（全部 HTTP 为 `httpx.MockTransport`，无真实网络）：
  1. `test_d_t_deliver_compact_wire_l3_edit_and_f_lineage`
  2. `test_evidence_compensation_and_real_missing_fact_stop`
  3. `test_lightweight_preflight_zero_http_and_explicit_three_variables`
  4. `test_cli_preflight_defaults_lw_report_inside_isolated_store`
  5. `test_lw_repair_uses_compact_prompt_schema_and_paid_override`
  6. `test_compact_l2_validator_matches_sent_closed_branches`
- 未修改、未跳过、未放宽 `tests/test_l2_ndt_experiment.py`、`tests/test_layered_harness.py`、`tests/test_view_lineage.py` 等既有测试。相关回归中发现并修正 lw D/T 提示词缺版本标记/缺“不得自行补写”文案，既有 `test_versioned_prompts_keep_legacy_digests_and_do_not_leak_answers` 保持原断言并通过。
- 未运行全量 discover（本工单范围为定向双模与相关回归，且按要求不提交/不合并）；全量双模仍应在后续提交前执行。未使用已过期的 `verify_release.py`。

## 对 BIR/BCS 机制的改动

无。本轮只修改 `data_factory/l2_ndt_experiment.py` 并新增 `tests/test_l2_ndt_lw_entry.py`；未修改 `data_factory/lightweight.py`、`data_factory/layered_harness.py`、`data_factory/l3_plan_handoff.py`、BIR/BCS/Plan/Primitive 冻结协议、核心 Schema、认证规则或已验收 A–F 机制。实验记录始终 `training_eligible=false`，无正式训练导出，无授权/执行中的 Primitive。

## 红线与交接状态

1. **未 commit/push**：未执行 `git add -A`，未暂存任何文件，未 commit、未 push；`docs/ARA-R-proposal-20261217.md` 未动，`reports/data_factory/runs/` 保持未跟踪（其中 `preflight_budget.json` 为 preflight 产物）。
2. **真实 API 为零**：preflight 路径在发送前返回；单测用 `MockTransport(forbidden)` 证明零 HTTP。付费修复默认关闭，MockTransport 修复仅用测试夹具验证 lw 接线，未触发真实付费调用。
3. **密钥**：未读取/打印 `.env` 或任何密钥值；preflight 报告与预算中未出现密钥模式。
4. **未完成范围**：未启动真实 N/D/T 模型实验；未跑全量双模；无新增 Primitive 准入/安装动作。

## 证据索引

- 源码：`data_factory/l2_ndt_experiment.py`（`run_experiment`、`_build_ctx`、`d_l2_prompt`、`t_conversion_prompt`、`t_equivalence_review_prompt`、`l3_ndt_prompt`、`_build_frozen_l2_projection`、`_ndt_l2_schema`、`_ndt_l2_validator`、`_ndt_l3_projection`、`_verify_ndt_business`、`NDTRoleProducer.repair`、`precompute_budget`、`_projection_summary`、`write_preflight_report`、`main`）。
- 测试：`tests/test_l2_ndt_lw_entry.py`；既有回归 `tests/test_l2_ndt_experiment.py`、`tests/test_layered_harness.py`、`tests/test_lightweight.py`、`tests/test_l2_lightweight_plan.py`、`tests/test_view_lineage.py`、`tests/test_trace_capture.py`；D1/D2 `d1-d2/`。
- Preflight 报告：`reports/data_factory/LW_NDT_ENTRY_PREFLIGHT_20261223.md`；预算：`reports/data_factory/runs/lw-ndt-20261223-entry-01/preflight_budget.json`。
- 本机测试日志：`/tmp/df-lw-final-normal.log`、`/tmp/df-lw-final-opt.log`、`/tmp/df-lw-related-normal.log`、`/tmp/df-lw-related-opt.log`。
