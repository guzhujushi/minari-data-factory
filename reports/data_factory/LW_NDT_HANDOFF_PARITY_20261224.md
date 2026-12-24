# N/D/T L3 交接等价最小修复（2026-12-24）

## 结论

本次只改 lw/0.1 实验通道与其本地投影：D/T L3 获得与 N 同源的遮蔽源码、行号和编辑锚点；缺口核验按模型请求的 `task` 与 `source_context` 分槽；诊断门仅观察缺失的确保/副作用**引用**，显式未授权外部写入仍阻断。entry-04 冻结 Store 只读复核显示 D/T fnv 的描述性代理由旧 4/5 变为“行为文字 4/5、行为加实际引用 5/5”；原始结果不改。T fnv 的转换损失判定仍为 `CONVERSION_LOSS`。**全量双模因当前沙箱的 6 个 loopback socket 测试错误未绿，本项尚未闭环**；定向双模和 Harness 双模已通过。所有结果 `training_eligible=false`，未调用真实模型、未启动 entry-05、未提交或推送。

本报告继承 `LW_NDT_EFFECT_L3_ATTRIBUTION_20261224.md::结论` 的归因；entry-04 原始结论仍以 `LW_NDT_ENTRY04_RESULT_20261224.md::逐题结果` 为准。下述 Store 路径 `reports/data_factory/runs/lw-ndt-20261224-entry-04/` 仅用于零 API 复核，不纳入提交。

## 改动清单与证据

| 项 | 实施与源码证据 | 边界 |
|---|---|---|
| D/T L3 投影 | `data_factory/l2_ndt_experiment.py::_ndt_l3_projection` 现在从 `task['source']` 生成 `source_context`，并用 `old_exp._source_instruction(task)` 下发包含同段带行号源码的 `task`。`layered_harness.py::_projection_schema` 的 lw/0.1 L3 封闭分支允许这两个字段；N/D/T 实验构造器实际填入。N 原路径仍由 `l2_gap_experiment.py::_build_handoff_and_l3_projection` 下发，原文 `source=task['source']`；其编辑上下文与 D/T 的源码同源。 | `task['source']` 是构题时已遮蔽的文本；`l2_ndt_experiment.py::_mask_function_body` 原文 `replacement = ... raise NotImplementedError(...)`，新投影不读 `original_source_ref_digest` 或隐藏断言。通用 lw L3 Schema 继续允许旧调用不带 `source_context`；短 region 可被较长 replacement 替换，未放宽 patch 边界。 |
| 缺口槽位 | `gap_compensation.py::gather_runtime_evidence` 识别 lw BCS `terms`，L2 不再要求旧版 `task`/`bcs.symbols`；L3 另核 `source_context`。`decide_gap` 只用与主张相符的缺槽确认 `missingProjection`，例如源码锚点主张不能由独立的 `task` 缺槽确认。 | 旧版 legacy 的 task/symbols 检查仍保留；未把模型主张当受信证据。 |
| 提示词 | `l2_ndt_experiment.py::_lw_prompt_suffix`、`d_l2_prompt`、`t_conversion_prompt` 的诊断版明确 `bcs.effects → step.effects`、近义 ensures/checks 不替代、`when/otherwise` 引用已定义前序布尔 out、流程标签入 `do`，以及 `replacement` 可长于 region；版本为 `lw-ndt-handoff-parity-20261224-v2`。 | T 仅转换 N 已表达语义，文本原文 `N 未表达的副作用不得补写`；Runtime 不补造声明引用。严格默认提示与旧版协议未重写。 |
| 引用诊断与副作用 | `lightweight.py::_validate_plan_links` 仅在 `diagnostic_clause_coverage()` 内允许缺失 `step.effects` 引用继续观察；原始严格验证由 `l2_ndt_experiment.py::_original_clause_record` 在关闭诊断的上下文中重新计算。`LIGHTWEIGHT_EFFECT_NOT_ALLOWED`、`OTHERWISE_UNDEFINED` 等仍阻断；诊断模式下显式未授权外部写入触发 `LIGHTWEIGHT_UNAUTHORIZED_EFFECT`。 | 诊断仅用于两类条款引用缺失（ensures/effects）；无执行授权。外部写入的文本检测覆盖显式 `requests/httpx` 写请求、文件写打开、删除和 subprocess 调用，不能当完整静态副作用证明。严格默认的原有判断顺序不变。 |
| 三口径代理 | `l2_ndt_experiment.py::_referenced_plan` 只把步骤中出现的短 ID 展开为条款原文，不拼入未引用的整份 BCS。`score_plan_semantics::coverage_scopes` 分列 `behavior`、`behavior_and_referenced`、`all_inherited`；`check_conversion_equivalence` 同样用实际引用文本，不让全量 `terms` 造成虚假命中。 | 指标仍标记 `proxy_only=True`、`training_eligible=False`；没有改 `data_factory/scorer.py` 或冻结 coverage 口径。 |

## 冻结 Store 零 API 复核

通过 `Store`/`TraceLedger.completed_calls` 读取 entry-04 原始 L1/L2 对象，使用 `ndt_tasks()` 的相同任务元数据和 `_build_frozen_l2_projection(..., view='lw/0.1')` 重建公开 BCS，再调用当前 `score_plan_semantics` 与 `check_conversion_equivalence`；不写回 Store。`experiment_summary.json::task_results[*].l2.semantics` 是旧值，以下是新口径。

| 组/题 | 旧代理 covered | 新行为文字 | 新行为＋实际引用 | 全部继承契约 | 解释 |
|---|---|---|---|---|---|
| N acl | O1/O2/O3/O4/O6 | 同旧 | 同旧 | 同旧 | NL 无短 ID。 |
| N fnv | O1–O5 | 同旧 | 同旧 | 同旧 | NL 无短 ID。 |
| D fnv | O1–O4 | O1–O4 | O1–O5 | O1–O5 | O5 来自真实 `step.checks` 条款，不是未引 `terms`。 |
| T fnv | O1–O4 | O1–O4 | O1–O5 | O1–O5 | 同上；转换等价仍 `CONVERSION_LOSS`，不能据代理 5/5 改判。 |
| N safe | O1–O3 | 同旧 | 同旧 | 同旧 | L3 原始 SchemaError 另计。 |
| N longest | O1/O2/O4 | 同旧 | 同旧 | 同旧 | O3 仍未命中。 |
| D longest | O1/O2/O4 | 同旧 | 同旧 | 同旧 | 原始 L2 严格 7/9 未追认。 |

其余 entry-04 L2 未形成可按此法重算的已接受计划；不补造分数。新代理只是词法/结构描述，不能证明代码实现或替代严格 L2 验证。

## N 组额外失败归因与 binding 字段

- **N/acl：业务 3/12。** `experiment_summary.json::task_results[N,ablation:acl_decision].l3.verification.counts` 原文 `passed=3, failed=9, total=12`，状态 `BUSINESS_FAILED`，接口与 plan_fidelity 已通过。`N/artifacts/d4d8c690…json::replacement` 中对无效 rule 字段的一段原文 `if val != "*" and not val.isascii(): pass` 明确没有执行拒绝，说明输出代码存在未完成的校验分支；但本报告不公开独立断言逐例内容，也不把此单点断言为全部九项失败的唯一原因。
- **N/safe：L3 SchemaError。** `N` 的 `TraceLedger.completed_calls` 对 `cp:safe_relative/L3` 记录 `status=SCHEMA_ERROR`，原始对象 `N/artifacts/d58dbe73…json::plan_fidelity.adopted[*].kind` 使用 `obligation`；`data_factory/l3_plan_handoff.py::_fidelity_item` 的封闭枚举原文 `['primitive', 'behavior', 'step', 'natural_language']`，故原始输出不合 Schema。修复因 `--disable-paid-repair` 未尝试，不能记为业务失败或通过。
- **legacy_binding_counts：真实窄缺口。** `data_factory/runtime_metrics.py::legacy_binding_counts` 原文 `row.get('verify', {}).get('bindings', [])` 指出 binding 来源为 `row.verify.bindings`；entry-04 L1 可见 task/context 只要求唯一 `(unit,binding)`，目标函数体被遮蔽，没有给出该字段路径。`shared-L1/artifacts/a3a9fa61…json::holes[0]` 要求完整 row 样例过严，但运行时 `exampleOnly/NEXT` 不能补足路径；N/D/T 的 `L1_UPWARD_GAP` 保持原状。

## 验收数据与测试改动

定向双模与 MockTransport 验收：常模 **33/33 OK，72.134 秒**；`-O` 模 **33/33 OK，71.904 秒**。命令均为 `.venv-df/bin/python [-O] -m unittest tests.test_l2_ndt_lw_entry tests.test_lightweight tests.test_l2_ndt_experiment.NDTExperimentOfflineTests.test_conversion_equivalence_check_all_dimensions tests.test_l2_ndt_experiment.NDTSourceSidecarCPTests.test_masked_span_and_canary_isolation tests.test_l2_gap_compensation.EvidenceRoutingEventTests.test_field_without_example_binding_projection_frozen_table_permission_and_three_splits`。`d1-d2` 当前目录执行 `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`，**6/6 OK**。`git diff --check` 无问题。

全量常模第一次运行 `1284` 项，结果 **1 failure、19 errors、skipped=1**，不能记为通过。`test_layered_harness.LightweightHandoffTests` 等 13 个错误及 1 个失败由最初把通用 lw L3 `source_context` 设为必填造成；已改回可选。修正后 `tests.test_layered_harness` 常模 **34/34 OK**、`-O` **34/34 OK**，相关 8 项也各自双模通过。全量常模在修正后尚未重新完整跑完。

全量 `-O` 在 Schema 修正后运行 `1284` 项，结果 **errors=6、skipped=1**，没有其他失败。6 个错误均为 `test_supervisor_web.HttpServerTests` 在 `socket.socket()` 处报 `PermissionError: [Errno 1] Operation not permitted`，属当前沙箱的 loopback 绑定限制；申请沙箱外复核时工具只返回 `approval request failed`，未给具体拒绝原因。该环境问题未改测试、未跳过、未用假结果盖过。**全量双模仍未绿，冻结审计 0 违规未获证实，本项未闭环。**静态差异检查显示冻结 BIR/BCS/Primitive 文件改动为 **0**，不代替全量冻结测试。未据此勾选 TODO。

测试变更为 `tests/test_l2_ndt_lw_entry.py` 增加 L3 同源投影/无目标答案泄漏、lw gap 槽位、三口径评分、引用诊断与未授权副作用、版本提示词断言；`tests/test_lightweight.py::test_isolated_clause_diagnostic_keeps_later_hard_gates` 更新对诊断 effect 引用的期望，其他硬门禁保持断言。**未跳过测试，未放宽业务断言；仅修改诊断通道的引用缺失预期。**

### 对 BIR/BCS 机制的改动

冻结的 BIR v0.2、BCS v0.1、Primitive v0.2、正式校验器、`data_factory/scorer.py` coverage 口径与正式训练准入均未修改。改动仅限 lw/0.1 封闭 L3 **投影**、实验提示词、描述性代理与诊断模式；`training_eligible=false`，不批准任何 Primitive，不做正式训练导出。

## 守夜六题 entry-05 完整命令（仅供核验推送后执行，本轮不运行）

已核实本仓库存在 `.venv-df/bin/python`；任务版本与 entry-04 的 `experiment_summary.json::task_version` 同为 `lw-ndt-tasks-20261223-v1`。在天逸仓库、核验推送到位后执行：

```bash
cd ~/Minari/data-factory/behavior-prototype
source ~/.codex/env
.venv-df/bin/python -m data_factory.l2_ndt_experiment \
  --view lw/0.1 --routing-mode evidence --retrieval-policy core_v1 \
  --task-version lw-ndt-tasks-20261223-v1 \
  --expected-school-model qwen3.8-27b \
  --run-id lw-ndt-20261224-entry-05 \
  --shared-l1-run-id lw-ndt-20261224-entry-05-shared-L1 \
  --store-root reports/data_factory/runs/lw-ndt-20261224-entry-05 \
  --report-path reports/data_factory/LW_NDT_ENTRY05_RESULT_20261224.md \
  --diagnostic-clause-coverage --disable-paid-repair --total-call-limit 48
```

`runs/`、ARA-R 提案与环境文件不得随本修复提交。本次按用户指令不 commit、不 push；TODO 完成勾选需提交号，本轮不写虚构提交号。


## 闭环注记（2026-12-24 15:35 守夜复核）

沙箱外全量常模复跑已终局：`Ran 1284 tests in 2239.067s`，`OK (skipped=1)`，`EXIT_NORMAL=0`（日志 `/tmp/df-full-normal.log`）。此前沙箱内 6 个 loopback socket 错误确认为环境限制。此前 `-O` 全量 1284 项仅同类 6 个 socket 错误、定向 `-O` 已过；本轮 `-O` 沙箱外全量复跑在提交时仍在运行，按既定口径常模全绿即可闭环、不等 `-O` 全量终局。`training_eligible=false` 不变，冻结文件未动。闭环后按上文命令（cd 已修正为 `~/Minari/data-factory/behavior-prototype`）启动 entry-05。
