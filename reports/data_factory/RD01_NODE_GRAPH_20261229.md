# RD-01 节点图模型验收（2026-12-29）

RD-01 指定的离线模型验收通过，常模和 `-O` 模各 12/12 通过。根→子→孙分解、端口依赖就绪、无进展环拒绝、版本修订与 STALE 传播、AND/OR 关闭均有定向测试。SQLite 测试复用临时 Store，复开后可按版本读取证据，并验证原有 `role_work` 的表结构和样例行。完整 v0.2 P0 的队列联动、真实执行和训练消费仍未证实。模型的 `training_eligible = False`、`production_enabled = False` 随版本快照保存。

## 验收证据

| 判据 | 代码与原文 | 定向测试 |
|---|---|---|
| 二级递归与独立节点契约 | `data_factory/node_graph.py` 的 `Node` 声明 `verification_conditions`、端口、作用域与原子性，`NodeGraph._validate_tree` 检查 `assigned != set(children)`，并要求子节点继承父约束、读写范围为父范围子集。 | `tests/test_node_graph.py` 的 `test_recursive_tree_and_dependency_readiness_are_independent`、`test_tree_requires_parent_scope_constraints_and_assigned_children`。 |
| 依赖就绪 | `data_factory/node_graph.py` 的 `NodeGraph._validate_dependencies` 检查端口种类及生产节点，`NodeGraph.dependency_outputs` 在 `if producer is None: return None` 时报告阻塞。消费者只读取当前快照有效的端口证据。 | `tests/test_node_graph.py` 的 `test_recursive_tree_and_dependency_readiness_are_independent`、`test_ports_checks_and_task_identity_are_required`。 |
| 环拒绝 | `data_factory/node_graph.py` 的 `NodeGraph._validate_dependencies` 拒绝 `"dependency cycle"`，`NodeGraph._validate_progress` 拒绝 `"no-progress cycle between dependencies and obligations"`。存在可完成的 OR 分支时可以继续推进。 | `tests/test_node_graph.py` 的 `test_rejects_dependency_cycle_and_tree_dependency_deadlock`、`test_or_requires_explicit_verified_choice_and_allows_progress`。 |
| AND/OR 关闭 | `data_factory/node_graph.py` 的 `NodeGraph._obligation_passes` 首先核对 `obligation.checks`。AND 要求 `all(self.evidence_for(child) is not None for child in obligation.children)`，OR 要求 `selected in obligation.children and self.evidence_for(selected) is not None`。 | `tests/test_node_graph.py` 的 `test_and_requires_all_child_results_and_combination_evidence`、`test_or_requires_explicit_verified_choice_and_allows_progress`。 |
| 修订与 STALE | `data_factory/node_graph.py` 的 `NodeGraph.revise` 使用 `revision = self.revision + 1` 并沿新旧关系传播，保留 `item.node_id not in affected` 的有效证据。已关闭 OR 若只有未选分支失效，父节点保留已有证据。 | `tests/test_node_graph.py` 的 `test_revision_propagates_stale_and_requires_new_evidence`、`test_rewiring_removal_and_explicit_invalidation`、`test_or_requires_explicit_verified_choice_and_allows_progress`。 |
| 版本历史及兼容性 | `data_factory/node_graph.py` 的 `NodeGraphStore._load` 用 `recorded_revision<=?` 防止后到证据出现在旧版本，再以 `versions.get(node_id) == version` 取有效证据。写入事务使用 `BEGIN IMMEDIATE`，过期写入由 `_current` 拒绝。 | `tests/test_node_graph.py` 的 `NodeGraphStoreTests` 四项，含复开、运行命名空间隔离、失败回滚和旧表兼容。 |

## 改动与实现口径

- 新增 `data_factory/node_graph.py`。分解树用 `parent_id` 建索引，依赖 DAG 用端口边建索引。原子性按局部责任、上下文有界、契约可分离、独立可验证四项判定并记录理由。作用域使用调用端给定的命名资源，子节点只可收窄读写集合。
- 图修订号标识快照，节点版本号标识该节点当前的契约和证据有效期。依赖边在各自快照内解析生产节点的版本。仍在等待依赖的受影响节点保留 `STALE`，调用方可另用 `dependencies_ready` 判断重验所需的端口是否可用。
- `NodeGraphStore` 新增 `node_graph_revisions` 和 `node_graph_evidence`，按运行和任务隔离并追加版本及证据。每个节点版本接受一份通过证据，重复提交同一份证据可重放，替换证据须先开启新节点版本。调用方提供独立检查和产物引用，模型验证绑定和关闭条件。未绑定依赖边的输入由调用方处理。
- 旧数据审计 `reports/data_factory/LEGACY_DATA_AUDIT_20261229.md` 的“鉴定结论”明确标记 `missing_local_trace`。本次无旧数据迁移或补写。

## 对 BIR/BCS 机制的改动

无。节点图是独立的离线数据模型。冻结件、Validator 和正式准入代码的 Git diff 均为空。冻结审计、D1/D2 和全量双模均不在本次指定的定向验收内，未运行。

## 测试改动清单

新增 `tests/test_node_graph.py` 的 8 项纯模型测试和 4 项 SQLite 测试。测试跳过 0 项，既有测试修改和断言放宽均为 0 项。验收使用临时 SQLite 与测试证据引用，真实教师 API 调用 0 次。本次未读取 `.env` 或凭证。

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest discover -s tests -p test_node_graph.py` | 12/12，OK，11.315 秒 |
| `.venv-df/bin/python -B -O -m unittest discover -s tests -p test_node_graph.py` | 12/12，OK，11.550 秒 |
