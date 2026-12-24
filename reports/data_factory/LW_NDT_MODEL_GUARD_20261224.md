# lw/0.1 N/D/T 学校模型守卫与 entry-04 重跑准备（2026-12-24）

## 结论

entry-03 的实验命令误 `source configs/.env`，其陈旧 `UNIVERSITY_MODEL=deepseek-chat` 导致学校模型偏离预定的 `qwen3.8-27b`。用户已批准改用 `~/.codex/env` 并以新 run ID 重跑 entry-04。本次只改实验入口模型守卫、离线测试和本报告；未修改 `configs/.env`，未发真实模型请求，未启动 entry-04，未提交或推送。守夜核验代码推送后，按文末命令启动。

## 改动清单与证据

| 文件 / 函数或符号 | 原文证据与改动 |
|---|---|
| `data_factory/layered_contrast.py::load_trace_defaults` | 默认模型来自 `reasoning.get('default_model')`，缺失时为 `DEFAULT_DEMO_MODEL`；本次未改。 |
| `data_factory/l2_ablation.py::_public_model_name` | 学校模型解析原文：`str(env.get(base.DEMO_ENV_NAMES['model'], '')).strip() or default_model`。`data_factory/layered_contrast.py::_resolved_provider_env` 的实际 provider 使用同一 env/default 规则。 |
| `data_factory/l2_ndt_experiment.py::_run_experiment_impl` | 新增可选 `expected_school_model`，按实际学校模型解析结果比对；不一致抛 `ValueError('school model mismatch: ...; no model calls made')`。检查位于 `ndt_tasks`、预算、Store 和 producer 创建之前；未传参数仍走原路径。摘要 `models.school` 复用这一解析结果。 |
| `data_factory/l2_ndt_experiment.py::main` | 新增 `--expected-school-model` 并传给实验入口；其他 CLI 默认值不变。 |
| `tests/test_l2_ndt_lw_entry.py::test_expected_school_model_rejects_mismatch_before_http_or_store`、`test_expected_school_model_matching_preflight_and_cli` | 离线覆盖 `deepseek-chat` 与预期 Qwen 不一致时拒绝、HTTP 数为零、Store 不创建、CLI 参数生效；一致时 preflight 通过且 `training_eligible=false`。未跳过测试、未放宽断言。 |

## 验收数据

定向双模：`.venv-df/bin/python -m unittest tests.test_l2_ndt_lw_entry -v`，10 项 OK（73.629 秒）；`.venv-df/bin/python -O -m unittest tests.test_l2_ndt_lw_entry -v`，10 项 OK（73.787 秒）。两项新增测试在两种模式下均通过。此前启动的扩大范围（另含 `tests.test_l2_ndt_experiment`）双模运行因耗时中断，不计通过；没有失败结论。`git diff --check` 通过。全量双模、D1/D2 本次未执行；因此不声明全量或冻结审计通过。未读取密钥值，未调用真实 API。

## 对 BIR/BCS 机制的改动

无。冻结 BIR/BCS/Primitive、正式 Validator、coverage 口径、提示词与诊断模式均未改；所有实验记录仍 `training_eligible=false`，正式训练导出保持关闭。`legacy` 默认路径未传期望参数时行为不变。

## 守夜 entry-04 完整实验命令（核验推送后执行）

本命令会发起真实学校模型 API；本次未执行。`configs/.env` 为陈旧配置，本实验命令禁用它。`--expected-school-model` 会在调用前拒绝任何非 `qwen3.8-27b` 的学校模型。使用现存 `.venv-df/bin/python`。entry-04 延续 entry-03 的实验逻辑、提示词、诊断模式与其余参数；新的 run ID、Store、报告路径用于隔离结果。`--disable-paid-repair` 保持付费修复关闭；原始 Store 不提交。

```bash
cd ~/Minari/data-factory/behavior-prototype/
set -a
source ~/.codex/env
set +a
.venv-df/bin/python -m data_factory.l2_ndt_experiment \
  --view lw/0.1 \
  --routing-mode evidence \
  --retrieval-policy core_v1 \
  --task-version lw-ndt-tasks-20261223-v1 \
  --run-id lw-ndt-20261224-entry-04 \
  --shared-l1-run-id lw-ndt-20261224-entry-04-shared-L1 \
  --store-root reports/data_factory/runs/lw-ndt-20261224-entry-04 \
  --report-path reports/data_factory/LW_NDT_ENTRY04_RESULT_20261224.md \
  --expected-school-model qwen3.8-27b \
  --diagnostic-clause-coverage \
  --disable-paid-repair \
  --total-call-limit 48
```
