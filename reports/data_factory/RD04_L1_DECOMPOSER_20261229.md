# RD-04 L1 分解器验收（2026-12-29）

RD-04 指定的离线硬指标子集通过，常模和 `-O` 模均为 9/9。合成提案通过结构校验后生成图 revision 和 L1 工单；拒绝原因写入 SQLite。定向测试覆盖二级递归、义务守恒、AND/OR 保持、精确 STALE、结构化最终答案字段拒绝、限额和复开重放。真实教师 API 调用 0 次，`training_eligible = False`、`production_enabled = False`，正式导出关闭。完整 v0.2 P0 尚未验收。

## 改动清单

- `data_factory/l1_decomposer.py` 的 `L1Decomposer.submit` 接收已登记在 `NodeGraphStore` 的根或子节点，按 `expected_revision` 校验合成 JSON 提案。提案含 `children` 和 `assignments`，分别记录局部契约与父义务分派。每项验收包括检查 ID、方法、消费的输入端口。
- `L1Decomposer.record_feedback` 把质疑或检查反馈绑定到运行、任务、节点和图 revision。它是隔离调用方提交证据的接口，合成测试覆盖绑定与时效；外部证据的真实性未证实。
- `L1Decomposer._apply` 在同一 SQLite 事务中复用 `NodeGraphStore._insert_revision` 和 `NodeRounds._submit_in_tx`。轮次绑定输出图版本，审计事件另存输入版本。后续轮的外部质疑通过 `change_ref` 和 `input_refs` 关联，只有引用与上一轮 validator 证据匹配时才填写 NodeRounds 的 `feedback_ref`。
- `L1Decomposer.submit` 使用 `SAVEPOINT proposal`。图、轮次及轮次预算的写入随失败回滚，L1 拒绝事件单独保留。新增表为 `l1_decomp_events` 和 `l1_decomp_feedback`。拆分意图以 `decomposition_intents` 持久化，供后续调度消费。图变更由既有 `NodeQueue.sync` 对账。
- 新增 `tests/test_l1_decomposer.py` 和本报告。既有代码、测试、TODO 与冻结件均未修改。未执行 git 暂存、提交或推送，未读取 `.env` 或凭证。

## v0.2 条款与证据

规范位置均在 `docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md`。代码符号位于 `data_factory/l1_decomposer.py`，测试符号位于 `tests/test_l1_decomposer.py`，另有注明的除外。

| 规范原文 | 代码证据 | 定向测试证据 |
|---|---|---|
| §2.1 第 2 条「有局部目标、输入/输出契约、依赖边、验收办法的节点集合，继承必要全局约束」；§4.1「每个必要义务有责任节点和验收」 | `_assign` 检查 `assignments.keys() != originals.keys()` 和 `covered != child_ids`，通过 `replace(original, children=children)` 保留原义务文本及检查。`_child` 拒绝 `child must have an output port contract`；`_acceptance` 拒绝 `child must have an independent acceptance check`。既有 `data_factory/node_graph.py` 的 `NodeGraph._validate_tree` 检查 `set(node.constraints).issubset(child.constraints)`。 | `test_lost_obligation_fake_node_and_missing_acceptance_are_rejected` 用 `"every original parent obligation"`、`"output port contract"`、`"independent acceptance"`、`"inherit constraints"`、`"every child must own"` 和 `"distinct local goal"` 核对拒绝事件，并断言 revision 仍为 1。 |
| §1「父的 AND 义务在全部有效子结果和必要组合检查完成后才关闭；互斥候选为 OR」 | `_assign` 检查 `entry["mode"] != original.mode`。接受已有 AND/OR 的分派和修订，保留原模式；义务关闭继续由 `data_factory/node_graph.py` 的 `NodeGraph._obligation_passes` 判定。 | `test_and_or_modes_are_preserved` 双向拒绝模式转换，接受既有 OR 图的修订，并断言 `graph.nodes[0].obligations == (alternatives,)`。 |
| §4.1「真实端口依赖」及「依赖未就绪不能领取，图无无进展环」；§4.2「避免用无功能意义的假节点或硬凑边通过」 | `_child` 要求 `edge["input_port"]` 出现在指定验收检查的端口列表，`_validate_interfaces` 要求 `edge["obligation_id"]` 属于消费者，未接线输入须继承父端口。`data_factory/node_graph.py` 的 `NodeGraph._validate_dependencies` 检查 `dependency ports must exist and have matching kinds`，`NodeGraph._validate_progress` 检查 `no-progress cycle between dependencies and obligations`。 | `test_edges_require_consumer_contract_and_use_in_acceptance` 检查 `"exercised by its acceptance check"`、`"owned obligation"`、`"dependency ports"`、`"dependency cycle"` 等拒绝理由；合法图中断言 `graph.status("read") == "BLOCKED"`。领取流程和组合无进展环的专项场景未在 RD-04 重跑。 |
| §2.1 第 2 条「未能达成原子性时继续生成拆分工单」；同节「明确局部责任、充分但有限上下文、可分离契约及独立可执行/可核验验收方法」；§4.2「二级或更深真实递归（根→子→孙）」 | `_child` 用 `Atomicity(*(item is not None for item in evidence), rationale)` 记录四项证据，`_apply` 为尚无后代的非原子子节点产生 `decomposition_intents`。 | `test_recursive_split_records_distinct_l1_rounds_and_intent` 以缺少有限上下文证据的 `section` 生成意图，递归后断言 `graph.children_of("section") == ("leaf",)`、`graph.revision == 3`。这是合成递归链证据。 |
| §2.2「分解本身为可审计工单」及「记录 role、round/attempt、invocation/candidate、input/output 工件、前一轮 feedback、validator 证据」 | `_apply` 使用 `role="L1"`、`input_refs`、`output_refs`、`validator_refs` 调用 NodeRounds。L1 事件保存提案、输入与输出 revision、验证结论及工单 ID；修订另保留 `feedback_ref`。 | `test_recursive_split_records_distinct_l1_rounds_and_intent` 核对 `work["role"]`、图版本和三类工件引用；`test_revision_requires_bound_feedback_and_stales_only_affected_successors` 核对 `work["round"] == 2`、`work["change_ref"] == ref` 及反馈进入 `input_refs`。 |
| §2.2「修订新增图版本，旧证据保留；受影响后继置 STALE 并重验，非受影响兄弟继续」；§2.1 第 2 条「若发现冲突、遗漏、接口不明确，回到 L1 修订图、保留原始义务及版本」 | `_apply` 检查 `feedback[:3] != (task_id, node_id, graph.revision)` 并拒绝无证据的修订。`_plan` 调用 `graph.revise(nodes, invalidate=sorted(invalidate))`；`data_factory/node_graph.py` 的 `NodeGraph.revise` 沿新旧后继传播并保留 `item.node_id not in affected` 的有效证据。 | `test_revision_requires_bound_feedback_and_stales_only_affected_successors` 验证缺失、串节点和过期反馈均被拒绝，`scan → convert → deliver` 及根为 STALE，`side` 仍 VERIFIED，旧图与父义务可读。重验 `scan` 后断言 `dependency_outputs("convert") == {"incoming": "sample:new"}`，`convert` 仍须自身重验。 |
| §2.1 第 2 条「L1 不一次输出整题最终规格或代码」；§4.1「不能把整题代码或最终方案隐藏在某个初始工件/候选请求内」 | `_fields` 检查 `value.keys() != set(names)`，拒绝顶层和嵌套非声明字段。`submit` 对拒绝请求执行 `request.pop("proposal")`，保留原因和请求指纹。 | `test_final_code_and_whole_task_spec_fields_are_rejected` 在两层注入 `final_code`、`final_spec`，均触发 `"unsupported fields"`，图版本保持 1。 |
| §2.2「分解深度/数量」及「持久化工件和事件；恢复、重复消息幂等」 | `_plan` 检查 `max_children`、`max_nodes`、`max_depth`；`submit` 使用 `BEGIN IMMEDIATE`、以 `(run_id, invocation_id)` 为主键比较请求指纹。 | `test_depth_and_node_counts_reject_with_durable_events` 验证三种超限留事件。`test_sqlite_reopen_replays_outcomes_without_graph_or_round_changes` 验证复开后接受、拒绝均可重放，预算只扣一次，不同请求复用 invocation 被拒，既有节点表结构与队列行保持原样。`test_round_budget_rejection_rolls_back_graph_and_round` 验证轮次预算拒绝后没有 revision 3 和额外轮次。 |

## 验收数据与测试改动

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest discover -s tests -p test_l1_decomposer.py -v` | 9/9，OK |
| `.venv-df/bin/python -B -O -m unittest discover -s tests -p test_l1_decomposer.py -v` | 9/9，OK |

仅新增上表对照的 9 项测试，跳过 0 项，修改既有测试 0 项，放宽既有断言 0 项。全部使用合成结构、临时 SQLite 和合成验证引用。最终验收前修正了测试中 RD-03 返回元组和预算构造参数的两处接口用法。

## 未验收项

- §4.1 的实际教师 I/O 投影、自由文本夹带整题答案、上行唤醒、在途调用恢复、失败传播、组合冲突、取消及训练对账未验收。边和原子性校验检查声明的结构与引用，验收方法的真实执行和工程意义仍需独立验证。
- §4.2 真实隔离探针、真实 L2 多轮、L0 反馈及兄弟并行推进、L3 回流与组合、端到端生产安全，以及真实或参考训练消费未验收。拆分意图的自动派发和真实教师接入也未验收。
- 全量常模/-O、D1/D2、冻结审计未运行。

## 对 BIR/BCS 机制的改动

无。新增模块的图和轮次写入走原有存储接口；新增审计表使用 `l1_decomp_*`。如 `L1Decomposer` 类属性所示，`training_eligible = False` 与 `production_enabled = False`。冻结 BIR/BCS/Primitive、Validator、正式准入及正式导出入口均无改动。
