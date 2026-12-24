# lw/0.1 N/D/T 引用覆盖隔离诊断实施（2026-12-24）

## 结论

已加显式、默认关闭的 `--diagnostic-clause-coverage`。它只将 `LIGHTWEIGHT_DO_ACCEPTANCE` 和 `LIGHTWEIGHT_UNCOVERED_ENSURE` 两类 BCS ensures 引用覆盖拒因降为诊断；Plan 结构、其他链接、效果、关键事实、L2 后续展开、Runtime、L3 交接与验证仍在原路径执行。严格模式不变。诊断数据不能作正式 PASS 或训练准入，所有结果 `training_eligible=false`。本次只有离线验证，未调用真实 API，未启动六题实验，未 commit/push。

## 改动清单与依据

| 文件 / 符号 | 改动与原文证据 |
|---|---|
| `data_factory/lightweight.py::diagnostic_clause_coverage`、`_validate_plan_links` | `ContextVar(..., default=False)` 将开关限于单次实验调用；仅两处引用覆盖 `raise` 增加 `and not _diagnostic_clause_coverage.get()`。两处之外的原校验顺序保留，未捕获首个异常后直接放行。`clause_coverage_diagnostics` 从原始 `checks` 算未引用 ensures 和逐步 do 缺验收，不改写 plan。 |
| `data_factory/l2_ndt_experiment.py::run_experiment`、`_original_clause_record`、`_run_plan_stage` | 实验入口作用域显式开关；被诊断放行的原始 L2 Plan 在严格模式下重跑 `lw.expand_plan`，保存 `strict_validation` 首个原始拒因及独立 `reference_coverage`；其他原始拒绝也保存首个严格错误码。D/T 逐题保存 `l2_original_clause_coverage`、`l2_original_strict_validation`，L3 独立保存 `l3_compensation_outcome`。`lw_handoff_01` Schema 原样，`_ndt_l3_projection` 仍把完整 BCS 与原 plan 分别投影给 L3。 |
| `data_factory/l2_ndt_experiment.py::d_l2_prompt`、`t_conversion_prompt`、`_lw_prompt_suffix` | 复用投影已有 bcs 条款 ID；明确 ensures 必须在有语义依据的相应 checks 引用，rules/effects 不代替；`when` 只取前序布尔 out，简单条件写 `do`；T 不补写 N 未表达行为，内部转换失败不得冒充外部事实。L3 提示核对完整 `bcs.ensures`，不追认 L2。 |
| `data_factory/l2_ndt_experiment.py::_run_plan_stage` | 指定任务的 T 转换 `l2_need_context` 记为 `T_INTERNAL_CONVERSION_FAILURE`，`confirmed_by_runtime=False`，不当作用户外部事实。真正冻结缺事实题仍按既有路由处理。 |
| `data_factory/l2_ndt_experiment.py::_group_metrics`、`render_report` | 四类独立列：推理遗漏词项代理、T 转换语义表达错误信号、引用声明错误、L3 最终实现错误。代理与信号需逐条人工归因，不冒充语义定论。报告单列原始 L2 严格结果和 L3 补偿，后者不倒判前者。 |

归因起点：`reports/data_factory/LW_NDT_ENSURE_ATTRIBUTION_20261224.md` 的“最小修改建议”原文“每条 `bcs.ensures` 均要在相应 `checks` 引用”，以及“不得自动补 `checks`、改 `do` 或把 `rules` 挪入 `checks`”。entry-02 的 19/32 引用覆盖和 29–30/32 可证实语义仅为历史对照；本轮没有改写该报告或 Store。

## 离线验收

已通过 `.venv-df/bin/python -m unittest tests.test_lightweight tests.test_l2_ndt_experiment -q`：42 项 OK；`.venv-df/bin/python -O -m unittest tests.test_lightweight tests.test_l2_ndt_lw_entry -q`：25 项 OK；新增两项用例常模与 `-O` 各 2 项 OK；最终增加的严格拒因记录、完整 BCS/`lw_handoff_01` 断言常模与 `-O` 各 1 项 OK。`py_compile` 与 `git diff --check` 通过。测试改动：`tests/test_lightweight.py::test_isolated_clause_diagnostic_keeps_later_hard_gates` 覆盖两类诊断、严格模式恢复、后续 when/effect/关键事实硬拒；`tests/test_l2_ndt_lw_entry.py::test_mock_transport_diagnostic_records_both_clause_errors` 用 `httpx.MockTransport` 对照 D/T 严格拒与诊断到 L3、原始拒因记录、完整 BCS 和 `lw_handoff_01`、训练资格恒 false。未跳过测试、未放宽断言。未跑真实 API。按本工单只跑定向双模，未跑全量双模与 D1/D2，故不能声明全量验收通过。

## 实验变量与 entry-02 差异

| 变量 | entry-02 | entry-03 |
|---|---|---|
| run ID | `lw-ndt-20261224-entry-02` | `lw-ndt-20261224-entry-03` |
| D/T 提示词 | 原 lw/0.1 版本 | 开关启用时为 `lw-ndt-ensure-20261224-v1`；强调 checks/when/T 语义边界；默认严格模式沿用原提示词 |
| 引用诊断 | 关闭，首个引用错误阻断 | 显式 `--diagnostic-clause-coverage`，两类引用错误记录后继续其余硬门禁 |
| 其他门禁 / 付费修复 / 训练 | 原严格门禁；付费修复关；训练关 | 同前；诊断结果仅取实验数据 |

`run_experiment` 目前只在**同一 Store 根与 run ID**下恢复已有 ledger/调用；没有只读导入另一 run 的 L1/N 工件入口。把 entry-02 run ID 直接传给新 Store 不能复用工件，把旧 Store 路径直接当新 Store 会污染冻结结果。因此守夜命令从新 run 重新执行 L1/N，并在本 run 内让 T 复用 N。若另做跨 run 复用，最小改法是新增显式 `source_store_root/source_run_id` 参数，只读校验任务版本、投影摘要和 L1/N 工件哈希后复制到新 Store 的独立 lineage 记录，并将复用调用与新调用分别计费；本轮不引入未验收的复制入口。来源 run：entry-02 `reports/data_factory/runs/lw-ndt-20261224-entry-02/`；本轮未将其工件作为新结果。

## 对 BIR/BCS 机制的改动

无。`data_factory/lightweight.py::_validate_plan_links` 只在隔离实验作用域调整两类引用覆盖拒因；BCS 条款集合、Plan wire Schema、`lw_handoff_01`、冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2、正式 Validator、coverage 口径与正式生产/安全/授权/导出门禁均未改变。原始严格校验结果保留；L3 即使补偿成功也不能把 L2 原始缺失改为通过。

## 守夜六题实验命令（核验推送后执行）

以下命令会发起真实学校模型 API；本次未执行。`source` 只装载环境变量，不显示密钥值。运行前应确认本次代码已核验并推送到天逸 main。`--total-call-limit 48` 是 HTTP 尝试硬上限，`--disable-paid-repair` 关闭付费修复。

```bash
cd ~/Minari/data-factory/behavior-prototype
set -a
source configs/.env
set +a
.venv-df/bin/python -m data_factory.l2_ndt_experiment \
  --view lw/0.1 \
  --routing-mode evidence \
  --retrieval-policy core_v1 \
  --task-version lw-ndt-tasks-20261223-v1 \
  --run-id lw-ndt-20261224-entry-03 \
  --store-root reports/data_factory/runs/lw-ndt-20261224-entry-03 \
  --report-path reports/data_factory/runs/lw-ndt-20261224-entry-03/experiment_report.md \
  --diagnostic-clause-coverage \
  --disable-paid-repair \
  --total-call-limit 48
```

Store 的 `experiment_summary.json` 和各组 raw/ledger 是逐题及四类 metrics 的真源。`experiment_report.md` 仅为本 run 可读摘要；诊断结果不可用于正式训练导出。
