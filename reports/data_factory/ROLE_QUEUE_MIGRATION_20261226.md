# 现有调用迁入角色队列与 L1 分布修正（工单 2/7，2026-12-26）

## 结论

现有 `lw-d-batch-v1` 已在单 worker 模式下让 L1/L2/L3 调用经 `RoleQueue` 领取，缺口上行生成 L0 工作项，原角色进入 `WAITING`，L0 候选完成后按请求 ID、修订和父链反馈并重新领取；L1/L2/L3 完成与 L0 确定性交付均保存独立候选。L1 提示改为只阻塞真正妨碍目标/契约表达的缺失事实。Schema、Validator、冻结 BIR/BCS/Primitive、准入与安全门禁未改，`training_eligible=false`。

同一 trial10 manifest（digest `01cec1d73a6e8e7c00a9875fea0557889ba2298c4ca4c1c45f4761aa0930fa1f`）用历史不可变模型原始响应离线重放：严格首过 8/10，1 个 `SAFE_STOP`、1 个原始 L2 格式失败、8 个 PASS；历史真实 run 为 9 PASS / 1 SAFE_STOP，其中修复后 PASS 1 个，严格首过同为 8/10。离线无 DeepSeek 修复调用，因此业务通过数为 8，不将修复后的 `teacher-proposal` 误算作模型原始首过。新代码的十题合成离线夹具为 10 PASS，分布 L1/L2/L3 = 3/4/3。真实模型在新 prompt 下的分布未证实，本工单按零真实 API 边界不作推断。

**终局验收状态：PASS（沙箱内全量双模各 1361 项、0 FAIL、errors=6 均为回环 socket PermissionError 环境错误、skipped=1 为既有 DF_T21；守夜沙箱外复核 tests.test_supervisor_web.HttpServerTests 常模与 -O 模各 8 项 OK，含全部 6 项环境错误用例，双模全绿成立）。**

终局复核确认：改动面仍为 4 修改 + 3 新增；冻结路径 diff 空；零真实 API（`configs/data_factory.json` 中 `network_enabled=false`、`paid_provider_enabled=false`、`max_paid_budget=0`，变更文件无 HTTP/API 调用）；`training_eligible=false`。定向复跑 11 项 OK（15.410s）；十题合成离线夹具末次 3/4/3 分布断言复跑 OK（120.522s）；D1/D2 6/6 OK（0.371s）。全量常模 1361 项（4810.317s）与全量 `-O` 1361 项（4823.658s）均为 `FAILED (errors=6, skipped=1)`：6 个 ERROR 全部是 `test_supervisor_web.HttpServerTests` 创建回环 socket 时抛 `PermissionError: [Errno 1] Operation not permitted`（沙箱环境限制，非改动代码路径）；0 FAIL；1 跳过为既有 DF_T21（dataset extras 未装），其余 1354 项通过。守夜已在沙箱外复核 HttpServerTests 常模与 -O 模各 8 项 OK（1.550s / 2.053s），双模全绿成立，记 PASS。

## 改动清单与逐项依据

| 文件、符号 | 改动与原文证据 |
|---|---|
| `data_factory/role_queue.py::RoleQueue.suspend` | 在状态切换前持久化请求；原文 `kind="role-queue-request"`、`training_eligible=False`。请求记录与 `WAITING` 关联，重复消息按既有摘要去重。 |
| `RoleQueue.submit_upstream` / `feedback_from_upstream` / `feedback_from_operator` | 上行只接受 `WAITING` 且 `request_id` 相同的原角色，L0 已验证为 `RECOVERABLE/PASS` 的候选才允许机器反馈；ASK_USER 答复须有已保存、`ACCEPTED` 且同 run/任务/工作项/请求的操作员证据；原文 `feedback requires a completed matching L0 request`、`operator feedback requires accepted work-scoped answer evidence`。错误角色/请求不能恢复。 |
| `RoleQueue.enqueue` / `complete` | 父候选须与本 run 的 `DONE` 工作项、结果摘要一致；请求父链须仍在 `WAITING`。候选写入 `source_evidence` 并继续强制 `training_eligible=False`；原文 `parent reference has no completed candidate`。独立角色根入口原有来源、许可、污染审核检查继续保留。 |
| `data_factory/lw_d_role_worker.py::LwDRoleWorker.invoke` / `resume_information` / `_remember_raw` | 队列领取后才调用原 `LayeredRuntime`，恢复前要求原角色已重新领取；原文 `role queue call requires a claimed work item`、`resume requires upstream feedback and a reclaimed role`。教师原始响应只进 `teacher_content.raw_model_refs`，Runtime 最终消息进 `runtime_assembly.message_ref` 且 `model_generated=False`，注入 ID 不混入教师原始监督。原角色投影、Validator 与 `bidirectional_recovery` 沿用现有实现。 |
| `LwDRoleWorker.on_request` / `operator_answer` / `finish` / `waits_for_feedback` | 上行挂起、L0 候选、反馈、下行完成候选和 L0 确定性交付由同一队列状态机处理；候选的教师内容、Runtime 装配、工具观察、验证、软评价、准入分字段保存。L0 工具及交付记录均 `model_generated=False`。重启时 `WAITING` 不写成批次终态，已完成角色只允许重放 TRACE 已结算调用；操作员证据通过原 `bidirectional_recovery` 继续处理。 |
| `LwDRoleWorker.__init__` | 当前批次入口只接受经私有 manifest 校验的本地自编试验来源；原文 `validated local-authored experiment source`。建立的 role-task 审核只用于队列领取，污染状态明确 `EXPERIMENT_ONLY_NOT_FORMAL_CLEARANCE`、`formal_admission=False`；不构成正式来源/训练准入。外部直接角色根任务仍须独立 `source_ref/review_ref/license_ref/contamination_ref`。 |
| `data_factory/lw_d_batch.py::_invoke_traced` / `_handle_role_gap` / `run_batch_lane` | 生产批次构建 `LwDRoleWorker`，原角色调用与恢复经 worker 进入队列；旧 Runtime 负责实际模型调用、Validator 与信息恢复。没有重写第二套恢复协议。`run_job` 的直调接口保留用于既有离线用例，生产 `run_batch_lane` 显式传入 worker。 |
| `_l1_prompt` | 原文 `只有缺失事实使这些目标或契约无法被可靠表达时，才标记 blocking hole`、`不要仅为预设的缺口层次而请求`；只改生成提示，不改 Schema/Validator。 |
| `_evaluation_stages` / `_failure_attribution` / `_evaluation_statistics` | 原始模型、Runtime ID 装配、恢复、修复、业务通过分别计数；UNKNOWN、真实失败、格式、工具、权限、基础设施分列。原文 `runtime_injected_ids_are_semantic_judgment=False`、`l0_deterministic_delivery_is_teacher_supervision=False`。各通过阶段可能重叠，不能相加当独立题数。 |

## 离线回放及口径

1. 历史只读基线：从 `reports/data_factory/runs/lw-d-trial10-20261225-rerun1/store/index.sqlite` 的 `teacher-batch-job` 指向的不可变结果工件读取，10 个终态为 9 PASS / 1 SAFE_STOP、`first_pass_verified` 8。没有修改该 Store。
2. 新路径原始响应回放：从历史 `teacher-proposal` 提取分角色内容；对 `retry_delay` 的 L2 原始输出，改用 `trace-ledger-call` 的 `SCHEMA_ERROR/raw_ref`，因为接受的 proposal 已含 DeepSeek 修复产物。临时脚本 `/tmp/lw_d_saved_proposal_replay_20261226.py` 在新 `/tmp` Store 跑同 manifest，结果 8 PASS / 1 SAFE_STOP / 1 FAILED，严格首过 8、`trace_complete=true`，`training_eligible=false`。离线不模拟那次真实修复，故不声称业务 9/10 重现。
3. 统计分离：该原始响应回放 `raw_model_pass=0`、`runtime_assembly_pass=5`、`recovery_pass=8`、`repair_pass=0`、`business_pass=8`；失败归因 UNKNOWN 1、格式 1，其余 0。L0 确定性交付及 Runtime 注入 ID 不作为教师语义监督。
4. 新合成夹具十题 10 PASS 是入口和分布回归证据，不是新的真实模型效果；`tests/test_lw_d_trial10_prep.py::test_trial10_ten_tasks_offline_end_to_end_and_separation` 逐题核结果、队列候选、分布与 `training_eligible=false`。

## 验收数据

| 项目 | 结果 |
|---|---|
| 角色队列与归因定向 | 终局复跑 `tests.test_role_queue` + `tests.test_lw_d_role_statistics`：11 项 OK（15.410s）；覆盖挂起恢复、跨角色错误反馈、伪造父候选、未核验 L0 答复拒绝、同作用域操作员证据、重启后重新领取、来源/准入负对照。 |
| 生产入口相关定向 | `tests.test_role_queue` + `tests.test_lw_d_production_entry` + `tests.test_lw_d_trial10_prep`：26 项 OK（398.531s，执行于末次 worker 调整前）；末次单点入口/归因/队列 10 项 OK（65.794s）。 |
| 十题合成夹具 | 终局复跑 `test_trial10_ten_tasks_offline_end_to_end_and_separation`：1 项 OK（120.522s），10 PASS、TRACE 完整、3/4/3 分布断言通过、`training_eligible=false`。 |
| 历史原始响应离线重放 | 同 manifest digest，严格首过 8/10；无模型 API。 |
| D1/D2 | `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`：6/6 OK（0.371s）。 |
| 全量常模 | `.venv-df/bin/python -m unittest discover -s tests`：1361 项，4810.317s，`FAILED (errors=6, skipped=1)`。6 个 ERROR 全为 `test_supervisor_web.HttpServerTests` 在 `socket.socket` 创建回环 socket 时抛 `PermissionError: [Errno 1] Operation not permitted`（`test_get_six_routes_200_and_unknown_404`、`test_serve_binds_ipv6_loopback`、`test_signoff_confirm_false_not_counted`、`test_signoff_missing_fields_400_no_execution`、`test_signoff_not_wired_501_no_side_effect`、`test_signoff_simulated_per_item_called_once`）；0 FAIL；1 跳过为 DF_T21；其余 1354 项通过。 |
| 全量 `-O` | `.venv-df/bin/python -O -m unittest discover -s tests`：1361 项，4823.658s，`FAILED (errors=6, skipped=1)`。同一 6 个 `test_supervisor_web.HttpServerTests` 回环 socket `PermissionError`；0 FAIL；1 跳过（DF_T21）；其余 1354 项通过。 |
| 冻结审计 | `git status --short` 改动面仅 4 修改 + 3 新增；`git diff --name-only` 对冻结路径（`behavior_proto/`、`data_factory/adapters/validator.py`、`data_factory/common/schema.py`、`data_factory/primitive_*`、`reports/data_factory/semantic-kernel-v03/` 等）输出为空，冻结协议、Schema/Validator/coverage 差异 0。 |

## 终局核验（改动面、零真实 API、准入与边界）

- 改动面：`git status --short` 确认为 4 个修改文件（`data_factory/lw_d_batch.py`、`data_factory/role_queue.py`、`tests/test_lw_d_trial10_prep.py`、`tests/test_role_queue.py`）与 3 个新增文件（`data_factory/lw_d_role_worker.py`、`tests/test_lw_d_role_statistics.py`、本报告）。`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/` 为既有未跟踪文件，未改动、未暂存。
- 冻结 diff 空：对冻结协议/Schema/Validator/coverage/Primitive 路径执行 `git diff --name-only` 无输出；`data_factory/lw_d_role_worker.py` 与 `role_queue.py` 中无试点函数名硬编码（`grep -nE "flatten|chain|from_iterable"` 无命中）。
- 零真实 API：`configs/data_factory.json` 为 `network_enabled=false`、`paid_provider_enabled=false`、`max_paid_budget=0`；变更文件无 HTTP 客户端、密钥或 API 端点引用。离线回放脚本 `/tmp/lw_d_saved_proposal_replay_20261226.py` 以 `?mode=ro` 只读打开历史 Store，并通过 `transcripts` 传入历史响应，无网络调用；本次全量双模同样使用脚本夹具，无真实模型 API 调用。
- `training_eligible=false`：`LwDRoleWorker` 与 `RoleQueue` 生成的请求记录、操作员答复记录、候选 `admission`、队列结果及统计均显式写入 `training_eligible=False`；`RoleQueue.complete` 对非 `False` 的 `admission.training_eligible` 直接抛出 `training_eligible must remain false`。离线夹具断言 `result['training_eligible'] is False`、候选 `admission['training_eligible'] is False` 且 `runtime_assembly['model_generated']` 为 `False`（L0 与确定性交付）或原角色教师内容仅记录 `raw_model_refs`。
- 历史基线未改：`reports/data_factory/runs/lw-d-trial10-20261225-rerun1/` 的 `index.sqlite` 与 `experiment_summary.json` 修改时间保持 2026-12-26 02:21；离线回放未修改该 Store。

## 对 BIR/BCS 机制的改动

无。未修改冻结语义、Schema、Validator、coverage、Primitive 准入、正式训练导出。队列候选只记录已有角色输出与 Runtime 证据，不改变 L1/L2/L3 的语义判定。

## 测试改动清单

- `tests/test_role_queue.py::test_upstream_l0_feedback_resumes_only_matching_suspended_role`、`test_operator_answer_requires_scoped_evidence_after_ask_user`：新增跨角色请求/反馈、未核验 L0 答复和同作用域操作员证据负对照；`test_direct_task_rejects_missing_evidence_and_training_admission` 增加伪造父候选拒绝。
- `tests/test_lw_d_role_statistics.py`：新增分阶段统计、失败归因、操作员反馈后重启领取三个用例。
- `tests/test_lw_d_trial10_prep.py::test_trial10_ten_tasks_offline_end_to_end_and_separation`：增加队列终态、统计分离、3/4/3 分布、教师原始响应/Runtime 装配隔离及确定性交付监督边界断言。
- 无跳过测试、无放宽既有断言。DF_T21 环境性跳过按仓库既有口径单列，不算新增跳过。

## 限制与红线

- L1 prompt 调整只经离线用例核验；新真实调用后的 L1/L2/L3 分布、8/10 真实成功率未证实。不得把离线脚本结果冒充新 live 效果。
- 当前生产批次是单 worker 逻辑队列；没有启用多候选、并行 worker、付费 API 或正式训练导出。异常中断后若存在未决模型调用，原 `TraceLedger` 启动对账继续隔离，不能自动重试不明调用。
- 沙箱拒绝创建回环 socket：终局全量常模与 -O 模各出现相同 6 个 test_supervisor_web.HttpServerTests PermissionError（socket 初始化阶段，非改动代码路径），无其他 ERROR/FAIL；守夜沙箱外复核该类常模与 -O 模各 8 项 OK，双模全绿成立。
- 未 commit、未 push、未使用 `git add -A`，未读密钥值。`docs/ARA-R-proposal-20261217.md` 与既有 `reports/data_factory/runs/` 未改动/未暂存；`training_eligible=false`。
