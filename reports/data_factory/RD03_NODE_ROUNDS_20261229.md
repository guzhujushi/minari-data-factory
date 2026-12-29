# RD-03 节点多轮轮次机制实现报告（2026-12-29）

## 结论

RD-03 指定的 v0.2 硬指标子集已落地并通过定向双模：新增 `data_factory/node_rounds.py`、`tests/test_node_rounds.py` 与本报告；常模 7/7、`-O` 模 7/7 通过。实现基于既有 `NodeGraph`/`NodeGraphStore` 的节点身份与版本，使用 `node_round_*` 新表保存多轮独立 Work Item、预算和事件，未修改 `node_graph.py`、`node_queue.py`、`role_work`、TODO、冻结件或任何既有测试。

本次只验收任务指定的多轮、预算、无进展停止、SQLite 重开与幂等子集，不宣称完整 v0.2 P0 通过。零真实教师 API 调用，测试仅使用合成引用与临时 SQLite；`training_eligible = False`、`production_enabled = False`，正式导出保持关闭。

## 改动清单

- 新增 `data_factory/node_rounds.py`：`NodeRounds`、`RoundBudget`、`ROUND_CHANGE_KINDS` 及拒绝异常；`submit` 追加轮次，`sync_budget`/`budget`/`node_state` 查询继承预算与状态，`rounds`/`events`/`get`/`get_by_invocation` 提供审计读取。
- 新增 SQLite 表 `node_round_task_budgets`、`node_round_nodes`、`node_round_items`、`node_round_events`；`node_round_items` 的 `BEFORE UPDATE`/`BEFORE DELETE` 触发器强制只追加（`data_factory/node_rounds.py` L173-L212）。
- 新增 `tests/test_node_rounds.py`：7 项定向测试，全部使用合成引用和临时 Store。
- 新增本报告 `reports/data_factory/RD03_NODE_ROUNDS_20261229.md`。
- 未执行 `git add` / `git commit` / `git push`；未读取 `.env` 或任何密钥；未调用真实教师 API。

## 逐条对照 v0.2 硬指标

| 判据 | v0.2 原文引用 | 代码符号与原文引用 | 定向测试证据 |
|---|---|---|---|
| 每轮独立 Work Item，记录角色、轮次/尝试、调用/候选、可见输入、输出、前轮 feedback、validator 证据 | `docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` L21：“节点上某角色某轮的一次可调度工作；有独立可见输入、候选、调用、反馈、预算、状态和证据。相同 Node 可以经历多轮 L1/L2、L0 查询、L3 实现及校验，不能覆盖历史。”；L45：“节点与工单身份独立；记录 role、round/attempt、invocation/candidate、input/output 工件、前一轮 feedback、validator 证据。” | `data_factory/node_rounds.py` 的 `SCHEMA`（L173-L200）声明 `work_item_id`、`graph_revision`、`node_version`、`role`、`round`、`attempt`、`invocation_id`、`candidate_id`、`input_refs`、`output_refs`、`feedback_ref`、`change_kind`、`change_ref`、`validator_refs`、`state_ref`、`tokens_used`；`NodeRounds._submit_in_tx`（L718-L733）以 `work_item_id = "node-round:" + digest([self.run_id, task_id, node_id, invocation_id])` 写入，并以 `next_round = node_budget["round_count"] + 1` 追加轮次。 | `tests/test_node_rounds.py` 的 `test_same_node_rounds_append_real_feedback_and_preserve_history`（L95）：同一 `solo` 节点写入第 1、2 轮，断言 `second["feedback_ref"] == "validator:fail:1"`、`second["change_kind"] == "feedback"`、`rounds.get(first["work_item_id"]) == first`；对 `node_round_items` 的 `UPDATE`/`DELETE` 均触发 `sqlite3.DatabaseError`（L155-L161）。 |
| 历史不可覆盖、不可改写，只能追加 | 同上 L21：“不能覆盖历史”；L51：“不覆盖父记录”。 | `data_factory/node_rounds.py` 的 `SCHEMA`（L203-L212）原文 `SELECT RAISE(ABORT, 'node_round_items is append-only');`；模块没有更新或删除轮次行的 API，后轮只写新行并自动递增 `round`。 | `test_same_node_rounds_append_real_feedback_and_preserve_history`（L155-L162）直接验证数据库 UPDATE/DELETE 失败且历史对象仍等于原行；`test_round_two_rejects_resampling_without_real_cause`（L165）在多次拒绝后断言 `len(...) == 1` 且原行不变。 |
| 第 2 轮起必须引用实际反馈/缺口/分解变化/独立失败；仅多采样/无引用重跑拒绝 | L45：“再推理必须引用实际反馈、缺口、分解变化或独立失败，不能仅多采样就声称多遍推理。”；L109：“后遍引用前遍真实检查反馈……不同候选不是不同轮次。” | `data_factory/node_rounds.py` 的 `ROUND_CHANGE_KINDS`（L24-L26）显式枚举 `"feedback", "gap", "decomposition_change", "independent_failure"`；`NodeRounds._validate_round_links`（L515-L548）原文 `"round 2+ requires an explicit change_kind"`、`"round 2+ requires a change_ref"`、`"candidate or invocation id is not a change cause"`、`"feedback_ref must reference previous-round validator evidence"`、`"decomposition change requires a newer graph revision"`、`"independent failure must reference previous-round validator evidence"`。 | `test_round_two_rejects_resampling_without_real_cause`（L165）：缺 cause、伪造 feedback、拿 candidate 当 cause 均抛出 `RoundCauseRejected`，行数保持 1，随后真实引用前轮 `validator:fail:1` 才成功追加第 2 轮；`test_gap_decomposition_change_and_independent_failure_are_explicit`（L229）覆盖 `gap`、图 revision 未变化时拒绝 `decomposition_change`、修订后接受、以 `validator:3` 接受 `independent_failure`（L251-L290）。 |
| 根级累计调用/Token 限额、单节点轮次上限、子节点继承剩余预算、拆分不能规避总限、超限拒绝并留事件 | L50：“根级累计调用/Token 限额及节点轮次、分解深度/数量、局部预算；限制重试与无进展循环。新子工单继承剩余预算，不能靠拆分规避总限。持久化工件和事件”。 | `data_factory/node_rounds.py` 的 `NodeRounds._check_budget`（L470-L483）原文 `"root_invocation_budget"`、`"root_token_budget"`、`"node_round_budget"`、`"inherited_invocation_budget"`、`"inherited_token_budget"`；`_ensure_budget_path`（L413-L426）以 `inherited_inv = min(task_inv, parent_inv)` 与 `inherited_tok = min(task_tok, parent_tok)` 继承；`_budget_rejection`（L570-L613）设置 `STOPPED_BUDGET`、记录 `event="BUDGET_REJECTED"` 并抛出带 `event_id` 的 `RoundBudgetExceeded`；`submit`（L796-L812）在事务提交事件后于 `with` 外抛出。 | `test_root_budget_and_child_inheritance_prevent_split_bypass`（L292）：根预算 3、根先消耗 1 后 `left`/`right` 的 `inherited_invocations == 2`（L311-L313），左消耗 1 后右的实时 `remaining_invocations == 1`（L323-L325），总消耗到 3 后左第 2 轮被 `root_invocation_budget` 拒绝、事件为 `BUDGET_REJECTED`、总行数仍 3（L341-L366）；`test_root_token_limit_and_node_round_limit_reject_with_events`（L371）分别验证 Token 60+41 超 100 被 `root_token_budget` 拒绝、节点轮次上限 2 被 `node_round_budget` 拒绝且留事件（L385-L437）。 |
| 无进展循环检测并显式停止 | L50：“限制重试与无进展循环”；L49：“DONE 是工作结束而非业务 PASS；UNKNOWN 是缺证/未决……”（本次以独立终态记录停止，不冒充业务 PASS）。 | `data_factory/node_rounds.py` 的 `NodeRounds._no_progress`（L485-L504）以既有全部 `output_refs`/`validator_refs` 判断 `new_evidence`，以 `node_version` 和 `state_ref` 判断 `state_changed`，原文 `return not (new_evidence or state_changed)`；`_submit_in_tx`（L711-L716）计算连续 `no_progress_count >= node_budget["max_no_progress_rounds"]`，L747 写入 `"STOPPED_NO_PROGRESS"`，L762-L770 记录 `STOPPED_NO_PROGRESS` 事件；后续提交在 L661-L672 以 `RoundStopped("node is STOPPED_NO_PROGRESS")` 拒绝。 | `test_no_progress_limit_stops_node_and_blocks_more_rounds`（L440）：连续两轮重复证据和状态后第 3 轮被接受并令节点状态为 `STOPPED_NO_PROGRESS`（L468-L476），第 4 轮被 `RoundStopped` 拒绝（L478-L484）；`reset` 任务证明新证据会清零连续计数（L487-L509）。 |
| SQLite 新表、重开恢复预算与历史、同一 invocation 幂等 | L50：“持久化工件和事件；恢复、重复消息幂等”；L21：“不能覆盖历史”。 | `data_factory/node_rounds.py` 的 `SCHEMA`（L139-L224）只新增 `node_round_*` 四表及触发器；`NodeRounds._submit_in_tx`（L618-L640）先按 `(run_id, invocation_id)` 查已有行，`_same_payload`（L551-L568）匹配时直接返回原行，不消耗预算；不匹配时记录 `INVOCATION_CONFLICT` 并抛 `RoundInvocationConflict`；`NodeRounds.__init__` 持久化 `node_round_task_budgets` 后以库内限额为准。 | `test_sqlite_reopen_restores_history_budget_and_idempotent_replay`（L511）：重开后 `rounds` 历史与预算累计 2 次/70 Token 恢复，重开时换 99 限额也不重置库内 5 限额（L593-L604）；重放同 invocation 返回原行且预算不变（L605-L609）；不同 payload 抛 `RoundInvocationConflict` 且无新行（L613-L617）；`role_work`、`node_graph_*`、`node_queue_*` 结构与行快照保持不变（L622-L638）。 |
| 候选不等于轮次；不虚构反馈/偏好 | L51：“同状态候选独立编号、验证、评分。重试、反馈再生成、独立候选和图修订不混淆，不覆盖父记录、不虚构偏好标签。” | `data_factory/node_rounds.py` 的 `ROUND_CHANGE_KINDS` 与 `_validate_round_links`（L515-L548）拒绝仅换 `candidate_id` 的无 cause 重跑，也拒绝把当前或前轮 `candidate_id`/`invocation_id` 当作 cause；`feedback_ref` 必须命中前轮 `validator_refs`。 | `test_round_two_rejects_resampling_without_real_cause`（L176-L195）断言换候选但无 cause 被拒、伪造 feedback 被拒、以 `cand-as-cause` 作为 `gap` 被拒（`"not a change cause"`），只有真实前轮 validator 引用才产生第 2 轮。 |
| 安全与生产边界关闭 | 见 `docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` L114 的“恢复与安全”（真实隔离实跑要求仍属未验收项）；任务明确要求 `training_eligible=false`、生产权限关闭。 | `data_factory/node_rounds.py` 的 `NodeRounds`（L266-L267）声明 `training_eligible: ClassVar[bool] = False`、`production_enabled: ClassVar[bool] = False`；`node_round_items`（L194-L195）对两列设 `CHECK(...=0)`；所有返回字典由 `_round_dict`/`_event_dict`/`_task_dict`/`_node_dict` 注入 `False`；无导出入口。 | `test_same_node_rounds_append_real_feedback_and_preserve_history`（L117-L118）断言两字段为 `False`；`test_sqlite_reopen_restores_history_budget_and_idempotent_replay`（L579-L581）验证新表存在且 SQL schema 兼容。 |

## 实现口径与边界

- **身份与版本**：`NodeRounds` 复用 `NodeQueue.graphs`（或传入 `NodeGraphStore`）；`submit` 在同一 SQLite 事务中加载当前 `NodeGraph`，核对 `task_id`/`node_id` 存在后记录 `graph_revision` 与 `node_version`。节点身份是 `(task_id, node_id)`，`round` 在节点身份上跨图修订单调追加；`work_item_id` 由 `run_id/task_id/node_id/invocation_id` 摘要生成。
- **每轮完整性**：每次 `submit` 必须携带非空 `input_refs`、`output_refs`、`validator_refs`；`feedback_ref`、`change_kind`、`change_ref` 在 `node_round_items` 中独立保存，`candidate_id` 与轮次因果分离。`attempt` 可显式给出，缺省取当前 `round`。
- **预算控制**：`RoundBudget` 为显式参数（缺省 `DEFAULT_BUDGET`，可覆盖）；任务预算写入 `node_round_task_budgets`，在任务生命周期内权威生效，重开不重置。`_ensure_budget_path` 以 `min(task remaining, parent remaining)` 为子节点登记继承上限；`_check_budget` 同时检查根级累计调用/Token、单节点 `round_count` 及祖先继承上限。超限时状态置 `STOPPED_BUDGET`，事件 `BUDGET_REJECTED` 与 `RoundBudgetExceeded.event_id` 先提交后抛出；重复提交同一 invocation 在预算/终态检查之前幂等返回。
- **无进展循环**：`_no_progress` 只把新增 `output_refs`/`validator_refs` 或 `(node_version, state_ref)` 变化视为进展；仅换候选或引用反馈但无新证据/状态变化不计进展。连续无进展计数达到 `max_no_progress_rounds` 时记录触发轮、把节点状态置为 `STOPPED_NO_PROGRESS`、写 `STOPPED_NO_PROGRESS` 事件；后续提交由 `_submit_in_tx` 显式以 `RoundStopped` 拒绝。新证据/状态变化会将计数清零。
- **权限**：`NodeRounds` 类属性、持久化列 `CHECK` 约束及返回字典都保持 `training_eligible = False`、`production_enabled = False`；本模块不提供训练或正式导出入口。

## 验收数据

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest discover -s tests -p test_node_rounds.py -v` | 7/7，OK，38.968 秒 |
| `.venv-df/bin/python -B -O -m unittest discover -s tests -p test_node_rounds.py -v` | 7/7，OK，39.653 秒 |

- 按任务要求只跑上述定向常模与 `-O` 模；未运行全量 460 项、D1/D2 或冻结审计，也未与正在运行的全量 `-O` 并行抢 CPU。
- 提交前 grep 检查 `data_factory/node_rounds.py` 与 `tests/test_node_rounds.py` 的 `flatten|from_iterable|chain` 试点名为 0 命中。
- 未执行 `git add` / `git commit` / `git push`；未读取 `.env`；真实教师 API 调用 0 次。

## 未验收项（不宣称完整 v0.2 P0 通过）

- `docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` L102：“### 4.2 隔离实跑（training_eligible=false；本次不是正式准入）”。本次没有真实教师/隔离探针样本，没有真实 L1 分解或修订、根→子→孙递归、真实 L2 ≥2 轮检查反馈、L0 精确唤醒与兄弟继续、L3 失败回流与组合验证、真实 UNKNOWN/FAILED/PASS 区分或独立训练视图消费；已有轮次测试均使用合成引用，不能替代该节的真实实例验收。
- L45/L50 中属于执行与全局运行的其他语义未在 RD-03 实现或验收：角色 Prompt 实际局部投影与可重放内容、上行挂起及精确唤醒、分解深度/数量限额与独立局部预算、在途调用隔离与重新结算、候选评分/偏好标签、真实组合工单和根级整体验证。
- `gap` 原因当前校验显式非空引用且不得是候选/调用 ID；`feedback`/`independent_failure` 会命中前轮 `validator_refs`，`decomposition_change` 会要求图 revision 前进。仓库尚无独立 gap 工件表，gap 引用的外部来源真实性未在本项证明。
- `NodeRounds` 只向 `node_round_*` 写入轮次记录，不创建或修改 `node_queue_work` 行；轮次 Work Item 与 `NodeQueue` 实际领取/执行/验证的联动执行链未在本项验收。
- 全量常模/-O 套件、D1/D2、冻结审计未按任务约束运行，不能报告 460 项或 0 违规等全量结论。`training_eligible = False`、生产权限关闭、正式导出关闭的边界已由本模块保持，但不等于完成正式准入。

## 对 BIR/BCS 机制的改动

无。新增模块只读取 `NodeGraph`/`NodeGraphStore` 的图版本、节点版本与树关系，不导入或修改 BIR/BCS、Validator、Primitive 准入、正式数据准入、冻结件、`data_factory/node_graph.py`、`data_factory/node_queue.py`、`data_factory/role_queue.py`、TODO.md 或既有测试。SQLite 仅新增 `node_round_*` 表及对应触发器/索引；`role_work`、`node_graph_*`、`node_queue_*` 的结构和既有行由定向测试保持不变。

## 测试改动清单

- 新增 `tests/test_node_rounds.py`，共 7 项：
  1. `test_same_node_rounds_append_real_feedback_and_preserve_history`：同节点 2 轮、真实前轮 validator 反馈引用、字段/版本记录、历史只读与 UPDATE/DELETE 触发器拒绝；
  2. `test_round_two_rejects_resampling_without_real_cause`：缺 cause、伪造 feedback、candidate 冒充 cause 均拒绝，真实引用后才追加；
  3. `test_gap_decomposition_change_and_independent_failure_are_explicit`：`gap`、图修订前后的 `decomposition_change`、`independent_failure` 显式枚举与引用；
  4. `test_root_budget_and_child_inheritance_prevent_split_bypass`：根调用限额、子节点继承剩余预算、兄弟消耗后的实时剩余、超限事件与幂等重放；
  5. `test_root_token_limit_and_node_round_limit_reject_with_events`：根 Token 累计限额与单节点轮次上限的拒绝、状态和事件；
  6. `test_no_progress_limit_stops_node_and_blocks_more_rounds`：连续无进展达到上限进入 `STOPPED_NO_PROGRESS`、后续拒绝、进展清零；
  7. `test_sqlite_reopen_restores_history_budget_and_idempotent_replay`：SQLite 重开恢复历史/预算/状态、换预算参数不重置库内限额、同 invocation 幂等、不同 payload 冲突、旧表结构与行不变。
- 已有测试修改：0 项；跳过：0 项；断言放宽：0 项。
- 测试全部使用临时 SQLite、合成 `NodeGraph`/`NodeEvidence` 和合成工件引用；未调用真实教师 API，未读取 `.env` 或密钥。
