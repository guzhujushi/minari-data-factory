# RD-02 节点级队列实现报告（2026-12-29）

## 结论

RD-02 节点级队列已按 v0.2 递归分解 P0 子集落地：新增 `data_factory/node_queue.py`、`tests/test_node_queue.py` 与本报告；未修改任何既有代码、测试、TODO、冻结件、`node_graph.py`、`role_work` 或 `node_graph_*` 表结构。定向常模与 `-O` 模各 8/8 通过。队列只调度与持久化，不调用教师、不认证输出，`training_eligible = False`、`production_enabled = False`。

完整 v0.2 P0 尚未证实：本次按任务要求只跑定向测试，未跑全量双模、D1/D2、冻结审计；未实现 RD-03 多轮轮次、L1/L2/L3 局部执行、真实教师样本与正式训练导出。

## 改动清单

- 新增 `data_factory/node_queue.py`：`NodeQueue`，基于 `NodeGraph`/`NodeGraphStore` 的节点就绪、版本修订、义务闸门、领取/完成/失败状态机、SQLite 新表和事件记录。
- 新增 `tests/test_node_queue.py`：8 项定向测试，覆盖依赖就绪、STALE 精确唤醒、重复领取、AND/OR 父节点闸门、显式失败策略、DONE 与 VERIFIED 区分、SQLite 重开与旧表兼容。
- 新增 `reports/data_factory/RD02_NODE_QUEUE_20261229.md`：本报告。
- 未执行 `git add` / `git commit` / `git push`；未读取 `.env` 或任何密钥；未调用真实教师 API。

## 硬指标与原文证据

| 判据 | 代码位置与原文引用 | 定向测试与原文引用 |
|---|---|---|
| 依赖未就绪不派发，就绪后可派发 | `data_factory/node_queue.py` 的 `_dispatch_state`（L129）：`if not graph.dependencies_ready(node_id):` 与 `return "WAITING", "DEPENDENCIES", graph_status`；`_assert_dispatchable`（L410）：`if not graph.dependencies_ready(node_id):` 与 `raise ValueError("dependencies are not ready")`。 | `tests/test_node_queue.py` 的 `test_dependency_wait_then_ready_and_duplicate_claim_rejected`（L92）：`with self.assertRaisesRegex(ValueError, "dependencies are not ready"):`；写入叶子证据后 `consumer_work = queue.claim(worker="w3", task_id="task", node_id="consumer")` 成功。 |
| STALE 精确重新入队，无关节点不唤醒 | `data_factory/node_queue.py` 的 `_sync_db`（L240）：`if old["node_version"] != version:` 进入受影响节点重排，生成 `"STALE_REQUEUED" if base == "READY" else "STALE_WAITING"`；无关在途状态由 `if old["status"] == "CLAIMED":` 与 `if base == "READY":` 保留；未变化行不进入 `if (old["status"] != base or old["reason"] != reason` 更新分支。 | `test_stale_revision_requeues_affected_and_preserves_unrelated_claim`（L119）：`self.assertEqual(queue.get_node("task", "sibling"), sibling_before)` 与 `self.assertNotIn("sibling", {event["node_id"] for event in new_events})`；`test_external_graph_revision_is_detected_by_sync`（L171）断言外部修订后叶子行逐字段不变。 |
| 防重复领取 | `data_factory/node_queue.py` 的 `_assert_dispatchable`（L410）：`if item["status"] == "CLAIMED":` 与 `raise ValueError("node is already claimed")`；`SCHEMA` 的 `node_queue_work_claimed` 索引原文为 `WHERE status='CLAIMED';`，且 `claim`（L441）在 `BEGIN IMMEDIATE` 内检查并写入。 | `test_dependency_wait_then_ready_and_duplicate_claim_rejected`（L92）与 `test_sqlite_reopen_preserves_state_and_existing_tables`（L311）：`with self.assertRaisesRegex(ValueError, "already claimed"):`。 |
| 失败可重试或终态须显式 | `data_factory/node_queue.py` 的 `fail`（L600）：`def fail(self, work_item_id, *, error, retryable):`、`raise ValueError("retryable must be explicitly true or false")` 与 `status = "FAILED_RETRYABLE" if retryable else "FAILED_TERMINAL"`；`retry`（L643）：`raise ValueError("terminal failure cannot be retried")`；`finalize_failure`（L699）：`def finalize_failure(self, work_item_id, *, error=None):`。 | `test_failure_requires_explicit_retry_or_terminal`（L256）：`with self.assertRaises(TypeError):`（缺 `retryable`）、`queue.fail(work["work_item_id"], error="boom", retryable=True)`、`retryable=False,`、`self.assertEqual(terminal["status"], "FAILED_TERMINAL")`；`finalize_failure` 将可重试失败显式转终态。 |
| AND/OR 父节点不提前派发 | `data_factory/node_queue.py` 的 `_parent_obligations_ready`（L114）：`if not all(graph.evidence_for(child) is not None for child in obligation.children):` 与 `elif not any(graph.evidence_for(child) is not None for child in obligation.children):`；`_assert_dispatchable` 原文 `raise ValueError("parent obligations are not closed")`。父节点完成仍由 `data_factory/node_graph.py` 的 `NodeGraph.with_evidence`（L354）校验：`raise ValueError("each OR obligation requires one explicit selection")` 与 `raise ValueError("node obligations have not passed")`。 | `test_and_parent_waits_until_every_child_is_verified`（L190）与 `test_or_parent_waits_for_alternative_and_explicit_choice`（L224）：`with self.assertRaisesRegex(ValueError, "parent obligations are not closed"):` 与 `with self.assertRaisesRegex(ValueError, "explicit selection"):`；OR 完成证据提供 `choices=(("pick", "fast"),)` 后才 `VERIFIED`。 |
| SQLite 新表且不破坏旧表 | `data_factory/node_queue.py` 的 `SCHEMA` 仅新增 `CREATE TABLE IF NOT EXISTS node_queue_nodes (`、`CREATE TABLE IF NOT EXISTS node_queue_work (`、`CREATE TABLE IF NOT EXISTS node_queue_events (`；`NodeQueue.__init__` 使用 `db.executescript(SCHEMA)`。 | `test_sqlite_reopen_preserves_state_and_existing_tables`（L311）：`self.assertEqual(schemas_after, schemas_before)`、`self.assertEqual(role_count, (1,))`、`self.assertEqual(role_queue.get("job"), role_before)`、`self.assertEqual(graphs.load("task").revision, 1)`；重开后 `reopened.get(work["work_item_id"])["status"]` 仍为 `CLAIMED`。 |
| 训练与生产权限关闭 | `data_factory/node_queue.py` 的 `NodeQueue`（L144）原文 `training_eligible: ClassVar[bool] = False` 与 `production_enabled: ClassVar[bool] = False`；`_node_dict_from_row`、`_work_dict_from_row`、`_event_dict_from_row` 均写入 `False`。 | `test_done_is_not_verified_until_evidence_is_recorded`（L289）：`self.assertFalse(leaf["training_eligible"])` 与 `self.assertFalse(leaf["production_enabled"])`。 |

## 实现口径与范围边界

- 图与证据真源仍是未修改的 `NodeGraph`/`NodeGraphStore`。`NodeQueue.create_graph`、`revise_graph`、`record_evidence` 仅委托 `NodeGraphStore` 后调用 `_sync_db`；外部直接修订 `NodeGraphStore` 时，`sync` 或下一次 `claim` 先对账（`test_external_graph_revision_is_detected_by_sync`）。
- 队列节点状态为 `WAITING`、`READY`、`CLAIMED`、`DONE`、`FAILED_RETRYABLE`、`FAILED_TERMINAL`、`VERIFIED`、`REMOVED`；`node_queue_nodes.graph_status` 保留 `NodeGraph.status()` 的 `BLOCKED`/`STALE`/`READY`/`VERIFIED` 投影。`DONE` 只表示工作结束，不等于业务 `VERIFIED`：`test_done_is_not_verified_until_evidence_is_recorded` 断言 `self.assertEqual(leaf["status"], "DONE")` 且 `self.assertIsNone(queue.graphs.load("task").evidence_for("leaf"))`。
- 领取只发生在 `READY` 且当前节点版本、依赖端口、父义务闸门都满足时；`claim` 在 `BEGIN IMMEDIATE` 内重算，避免只信缓存的 `status` 列。每个节点版本有显式 `max_claims` 预算，修订后新节点版本重新计数，旧工作项保留在 `node_queue_work` 历史中；在途版本冲突由状态检查与唯一索引共同拦截。
- 修订时 `_sync_db` 依据 `NodeGraph.node_version` 变化识别受影响节点（更改节点、依赖后继、父节点和显式 invalidation）；受影响但依赖/义务未就绪的节点进入 `WAITING`，就绪后以 `STALE_REQUEUE` 进入 `READY`。无关节点不更新行、不产生事件。
- 本次不包含多轮角色轮次、全局预算继承、L1 分解器、L2/L3 执行、真实教师调用、训练视图导出（分别属于 RD-03 及后续任务）。冻结 BIR/BCS/Primitive、Validator、正式准入与协议均未改动。

## 验收数据

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest discover -s tests -p test_node_queue.py -v` | 8/8，OK，47.860 秒 |
| `.venv-df/bin/python -B -O -m unittest discover -s tests -p test_node_queue.py -v` | 8/8，OK，34.551 秒 |

按任务要求只跑上述定向测试；没有并行启动全量套件、D1/D2 或冻结审计，因此不报告全量 460 项、D1 10 项或 D2 6 项结果。

## 对 BIR/BCS 机制的改动

无。新增模块不导入或修改 BIR/BCS 协议、Validator、Primitive 准入、正式数据准入、冻结件和既有 `node_graph.py`。SQLite 写入仅限新建的 `node_queue_*` 表；`role_work` 与 `node_graph_*` 的结构和既有数据由定向测试保持不变。

## 测试改动清单

- 新增 `tests/test_node_queue.py` 的 `NodeQueueTests` 共 8 项。
- 已有测试修改：0 项；跳过：0 项；断言放宽：0 项。
- 测试使用临时 SQLite 目录、合成 `NodeEvidence` 和临时 `Store`，未调用真实教师 API，未读取 `.env` 或密钥。
