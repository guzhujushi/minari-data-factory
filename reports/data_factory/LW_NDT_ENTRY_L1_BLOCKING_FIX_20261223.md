# LW N/D/T 入口 L1 阻塞缺口小修（2026-12-23）

## 结论

**定向双模 PASS。** L1 受信决议未产生 `accepted_content_ref` 时，`lw/0.1` 实验入口保留冻结检索及缺口证据，但不调用紧凑 BCS 投影。任务级真实信息缺口不再因 `lightweight.project_bcs` 异常误升为全局 `projection_error`；后续正常题可继续完成。未执行真实 API 调用、全量双模或正式训练导出；本轮未提交、未推送。

## 改动清单与证据

| 文件与符号 | 代码原文与作用 |
|---|---|
| `data_factory/l2_ndt_experiment.py::run_experiment.run_task` | `l1_resolution = outcome.get('l1_resolution')`，`l1_accepted = (l1_resolution.get('accepted_content_ref') is not None ... )`：直接复用现有 L1 接收判定；无受信决议的 legacy 路由按已有 blocking hole 语义判定。 |
| 同上 | `if view == layered.LIGHTWEIGHT_VIEW and l1_accepted else legacy_frozen`：未接收时仍构造 legacy 冻结检索投影并记录其证据，不执行紧凑 BCS 投影。`model_projection_digest` 在 lw 未接收时置空，避免声称生成了紧凑模型投影；legacy 的摘要路径保持原值。 |
| 同上 | 原有 `resolve_l1`、补偿、`_run_task_group` 的 `MISSING_FACT_REQUESTED_L1` / `L1_UPWARD_GAP` 分支未改；未接收的任务不再进入投影异常分支，因此 `global_stopped` 不会被这类正常缺口置真。 |

## 验收数据

| 项目 | 结果 |
|---|---|
| `.venv-df/bin/python -m unittest tests.test_l2_ndt_lw_entry -v` | 7 tests，102.426s，OK |
| `.venv-df/bin/python -O -m unittest tests.test_l2_ndt_lw_entry -v` | 7 tests，102.018s，OK |
| 新回归最终断言的独立双模复核 | 常模 1 test，22.798s，OK；`-O` 1 test，23.151s，OK |
| `git diff --check` | 退出 0 |
| 全量双模、D1/D2、冻结审计 | 未执行；本轮按小修要求只做定向双模，不能据此宣称全量或冻结审计通过。 |

`tests/test_l2_ndt_lw_entry.py::test_l1_missing_fact_does_not_stop_next_task` 使用 `httpx.MockTransport` 串行运行两道 probe：第一题 `l1_gap_nodes` 产生真实 blocking hole，第二题正常。断言第一题 N/D/T 均为 `MISSING_FACT_REQUESTED_L1`、`correct_handling=True`、保留 `gap_decisions`，且 `layered-l1-resolution.accepted_content_ref is None`；第一题 `model_projection_digest is None`、仍有 `core_v1` 冻结检索记录；第二题 N/D/T 均为 `COMPLETED` 且模型投影摘要存在；`stop_reason is None`、probe gate 通过、无第一题 L2/L3 请求。测试检查结果与冻结记录 `training_eligible=False`，无 `training-export` 记录。

## 测试改动清单

- 新增上述 1 项回归；既有 6 项保持原断言。
- 未跳过测试，未放宽任何断言。编写时曾把正常终态误写为 `DELIVERED`，依据实际结果改成 `COMPLETED`；曾读取不存在的 `summary.global_stopped`，改为核验公开的 `stop_reason`。最终测试全部通过。

## 对 BIR/BCS 机制的改动

无。`data_factory/lightweight.py`、BIR/BCS 规范、教师提示词、Validator、正式准入与 coverage 口径均未修改。`training_eligible=false`；无 Primitive 授权/安装及正式导出。

## 边界

本报告只补记 `LW_NDT_ENTRY_IMPLEMENTATION_20261223.md` 之后的小修，不改写历史报告。测试仅使用 MockTransport；未读取密钥值。`docs/ARA-R-proposal-20261217.md` 与 `reports/data_factory/runs/` 未纳入改动或提交。
