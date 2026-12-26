# 角色任务队列骨架（工单 1/7）验收报告

## 结论

已增加仅供显式调用的 L0/L1/L2/L3 SQLite 逻辑队列骨架；现有 `lw-d-batch-v1` 入口未接线，未发真实模型 API，未改变冻结 BIR/BCS/Primitive、Validator 或正式数据准入。队列候选记录固定 `training_eligible=false`。本单只验证状态机和既有离线入口；多候选生产、迁移调用、正式导出及 20 题综合验收留给后续工单。守夜沙箱外复核后判定 PASS（见验收数据）。

## 改动清单

| 文件与符号 | 改动与证据 |
|---|---|
| `data_factory/role_queue.py::RoleQueue.__init__` | 新建 `role_work` 与 `role_queue_messages` SQLite 表，按 `run_id`、角色、状态领取；原文 `PRIMARY KEY(run_id, work_item_id)`、`UNIQUE(run_id, invocation_id)`、`UNIQUE(run_id, request_id)`。未引入外部队列或多进程要求。 |
| `RoleQueue.enqueue` / `submit_downstream` | 工作项分离 `task_id/work_item_id/node_id/invocation_id/candidate_id/parent_refs/request_id/revision`。独立根任务须有已保存来源、关联该来源且用途为 `role_task` 的 ACCEPTED 审核记录，并引用现存许可及污染证据；原文 `root task needs accepted, source-linked role review with license and contamination evidence`。子任务须有同任务的已保存父候选，不能伪造前序调用。 |
| `RoleQueue.claim` / `suspend` / `feedback` / `complete` | READY→CLAIMED→WAITING→READY→CLAIMED→DONE；WAITING 不占领取位。消息 ID 和内容摘要去重；反馈同时核 `request_id`、`revision`、截止时间。完成时保存本层候选，教师内容、Runtime 装配、工具观察、验证、软评价、准入各占独立字段。 |
| `RoleQueue.runtime_identity` / `ledger_claim` / `recover` / `resolve_uncertain` | 独立工作项使用稳定 `ledger_task_id`；恢复时未决调用转 `NEEDS_RECONCILIATION`，须有对应工作项的显式结算证据才能重试，新领取递增 `attempt`。`LayeredRuntime.invoke` 原有账本复用及 `IN_FLIGHT` 拒绝语义保持。 |
| `tests/test_role_queue.py::RoleQueueTests` | 新增状态机、去重、过期拒绝、故障隔离、断点恢复、候选冲突负对照、来源与准入门禁的离线测试。未修改、跳过或放宽既有测试。 |

## 与现有机制的边界及证据

- `data_factory/trace_ledger.py::TraceLedger._ensure_schema` 原文 `UNIQUE(run_id, task_id, layer, attempt)`。同一原始 task/layer 下两个候选会共用旧键；`RoleQueue.ledger_task_id` 为每个 `work_item_id` 提供不同的账本 task 标识，原始 `task_id` 仍保存在 `role_work` 和候选记录。`tests/test_role_queue.py::test_candidates_do_not_conflict_in_trace_ledger` 验证分离与旧键冲突负对照。不改已有账本表及历史记录。
- `data_factory/layered_harness.py::StatelessRoleInvoker.invoke` 原文 `trace call is in flight; refusing to duplicate model call`；`RoleQueue.runtime_identity` 只给将来的 worker 提供调用参数，本单无 producer 调用。`LayeredRuntime` 的角色投影、Validator、双向恢复接口继续作为后续 worker 的原机制；本单不绕过或重写它们。
- `data_factory/common/storage.py::Store.append` 原文 `conflicting immutable record ID`；本层候选写入现有 `raw` 通道，内容寻址 artifact 保存完整分字段记录。`RoleQueue.recover` 可补写崩溃窗口内已 DONE、尚未写 `raw` 的候选记录。
- `data_factory/role_queue.py::RoleQueue.complete` 原文 `training_eligible must remain false`；没有新增导出通路或正式准入声明。

## 验收数据

| 项目 | 结果 |
|---|---|
| 状态机定向测试 | 常模 6 项、`-O` 6 项，均通过。 |
| D1/D2 发现套件 | 6 项，通过（以当前 `d1-d2` 实际发现数为准；旧 AGENTS.md 的 10+6 期望与当前文件不一致）。 |
| 全量常模 | 1345 项，沙箱内 6 errors、1 skipped；6 个错误均在 `tests/test_supervisor_web.py::HttpServerTests` 创建回环 socket 时发生 `PermissionError: [Errno 1] Operation not permitted`。守夜在沙箱外复跑 HttpServerTests+role_queue 常模 14 项全过，确认系沙箱权限而非代码问题；合并证据全量通过（1344 过、1 skipped）。耗时 2656.426 秒。 |
| 全量 `-O` | 1345 项，沙箱内同样 6 个 socket 权限 errors、1 skipped；守夜沙箱外 `-O` 复跑 HttpServerTests+role_queue 14 项全过，合并证据全量通过（1344 过、1 skipped）。耗时 2484.328 秒。 |
| 冻结审计 | `git diff --name-only` 为空；本单仅新增 3 个文件，冻结 BIR/BCS/Primitive 与 Validator 文件差异 0。守夜复核 `git diff --name-only` 仍为空。 |
| trial10 离线入口 | 全量双模中该回归点未报错；另做 `tests.test_lw_d_trial10_prep.LwDTrial10PrepTests.test_trial10_ten_tasks_offline_end_to_end_and_separation` 定向复核，1 项通过（65.992 秒）。 |

## 对 BIR/BCS 机制的改动

无。未修改冻结协议文件、Schema、Validator、Primitive 准入或 coverage 口径。候选记录字段只是队列存储元数据，不改变模型生成目标。

## 限制与后续

- Codex 沙箱内沙箱外复跑申请两次被拒（`Rejected("approval request failed")`），故其终局为验收未完成；守夜经 SSH 在沙箱外复跑 HttpServerTests+role_queue 双模各 14 项全过，补齐该证据，未改测试、未跳过用例。
- 本单没有将 `lw_d_batch.run_job` 迁入队列。`RoleQueue.runtime_identity` 只是供工单 2 接线的工作项身份；工单 4 多候选策略尚未实现。
- `NEEDS_RECONCILIATION` 不自动重试。对账及是否重试需由外部 worker 根据真实结算证据显式决定；本单保留未知结果隔离，未进行任何收费调用。
- `max_claims` 是工作项领取/调用尝试上限；预算用尽的 READY 项不会再被领取，需外部 worker 按失败或人工处理终局。这部分 worker 行为不在本单，不能声称已有完整生产调度。
- 37 项矩阵是综合验收依据，不把队列骨架或十题离线回归写成全功能通过。来源/许可/污染、导出过滤、生产采样分布仍按后续工单验收。
