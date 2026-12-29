# RD-08 硬指标离线验收（2026-12-29）

## 结论

以 `051e9f9` 为基线，使用同一套合成发票契约串联 RD-01 至 RD-07。每个场景使用独立临时 SQLite Store。离线已证根→小计→行金额的二级分解、节点独立领取、已验证端口解锁、义务闭合、同节点检查反馈重推、L1 修订与精确失效。L0 可精确唤醒，L3 可保存失败回流，组合可区分根未闭合的 UNKNOWN 和正常闭合的 PASS。

硬判据存在 FAIL。L2 与 L0 工单标识无法直接交接，L0 答复事实未进入下一轮 L2 投影。RD-05 无法读取 RD-06 发出的失败证据，失败链在重新推理之前停止。RD-06 还接受了与已验证生产者端口不一致的单个组合工件引用。各探针保留实际拒绝或接纳结果，双模测试结果与硬判据裁定分别记录。完整 P0 尚未通过。

定向常模与 `-O` 模各 5/5 通过。全部推理候选、事实来源及实现区域均为合成。检查器实际计算局部金额，L3 执行合成区域的加减运算并保存独立观察，根检查按原始数量、单价和费用重算应付额。真实教师调用 0 次，训练资格和生产权限均为 false，正式导出保持关闭。

## §4.1 静态与离线五条

下表逐条对应 `docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` v0.2 §4.1。测试符号均在 `tests/test_node_acceptance.py`，报告中的场景名按测试函数定位。

| 条款原文节选 | 裁定 | 离线证据 |
|---|---|---|
| 1.「有可追溯业务节点、父子关系、真实端口依赖以及节点独立工单」 | **离线已证**，调用端通过公开接口串联 | `test_recursive_invoice_routes_distinct_work_and_closes_every_obligation` 从根契约调用两次 L1，生成 5 个业务 Node（1 根、4 非根）和 2 条依赖边。消费者实际读取小计和费用两个整数端口。5 个节点有 5 个不同的队列工单 ID，根分解与递归分解各有一个独立 L1 轮次。证据来自 `l1_decomposer.py:L1Decomposer._apply` 的 `"decomposition_intents"` 与 `node_queue.py:NodeQueue.claim` 的 `"node-work:" + digest`。 |
| 2.「每个必要义务有责任节点和验收；依赖未就绪不能领取，图无无进展环；兄弟分解/合并/修订时传播失效，原始记录完整」 | **离线已证**：义务、依赖环、修订及历史；兄弟合并单独场景未覆盖 | 同上测试核对全部 5 项义务的责任节点、校验及终态，拒绝漏分配和双向依赖；`test_checked_l2_feedback_and_l1_revision_preserve_history` 将根拆解修订约束为已记录质疑，精确置根、小计、行金额、应付额为 STALE，保留费用节点的版本、证据及队列记录。受影响在途工单迟交被拒，重验行金额与小计后应付额重新 READY，历史快照与首个 L1 工单仍可读。对应 `node_graph.py:NodeGraph._validate_dependencies` 的 `"dependency cycle"`、`NodeGraph.revise` 的 `item.node_id not in affected` 及 `node_queue.py:NodeQueue._sync_db` 的 `"STALE_REQUEUED"` / `"STALE_WAITING"`。 |
| 3.「模拟上行、过期反馈、重启、反馈重放、在途调用、不足预算、失败传播、组合冲突、取消」 | **离线部分已证，交接和组合绑定 FAIL** | `test_gap_crosses_roles_and_only_exact_response_releases_wait` 覆盖上行、错任务/节点/工单/版本拒绝、权限继承、挂起时兄弟完成、唯一唤醒与重放；`test_restart_replay_budget_failure_and_local_io` 覆盖复开后仍 CLAIMED、重复领取拒绝、重放不增轮次或扣额、根 Token 不足，以及终态失败向下游传播为依赖阻塞。对照 `l0_recovery.py:L0Recovery.respond` 的 `"L0_WAKE_ACCEPTED"`、`node_rounds.py:NodeRounds._check_budget` 的 `"root_token_budget"` 和 `node_queue.py:NodeQueue._assert_dispatchable` 的 `"dependencies are not ready"`。组合重复端口冲突及同版本引用替换见下方缺口。取消及在途模型调用的隔离、对账与重新结算未证实。 |
| 4.「教师 I/O 的实际投影、候选和轮次证据均可重建；不能把整题代码或最终方案隐藏在某个初始工件/候选请求内」 | **L2 合成投影离线已证；全角色实际 I/O 待 RD-09** | `test_restart_replay_budget_failure_and_local_io` 复开后逐条核对两轮 L2 的 invocation、candidate、原始投影、候选、上一轮检查和产出绑定，递归检查整题字段及根目标文本，拒绝非原子根 L2、`final_solution` 投影字段、`final_code` 产出字段。跨层补查 L1 拆解拒绝最终方案字段和 L3 组合拒绝整题重写字段。对应 `l2_reasoner.py:L2Reasoner.project` 的 `self._put(db, "projection", {"input": visible, **cause})` 与 `L2Reasoner._admit` 的 `"validator"` 工件。 |
| 5.「分层数据导出、训练消费与原始 Trace/Store 对账」 | **未证实，仍待 RD-09 和分层消费链** | 测试核对 L2 轮次与工件、L0 请求/响应与队列事件、L3 工作/回流与组合单在同一临时 Store 的身份和引用。真实/参考训练读取、原始 Trace 对账、来源组隔离及非法/缺证/诊断行的实际消费门禁没有运行。 `node_rounds.py:NodeRounds` 明确 `training_eligible: ClassVar[bool] = False`，本次没有生成训练行。 |

## §4.2 隔离实跑判据表

所有行的真实实跑均留待 RD-09。本次用一个普通非原子发票契约构造多个隔离离线实例。模型探针分母为 0，真实普通题分解率及原子题占比无可报告值。

| §4.2 判据 | 离线裁定与证据 |
|---|---|
| 普通任务真实分解 | **仅合成等价**。递归场景有 5 个业务 Node、2 条真实数据流边；第一个独立工单或父任务状态不能绕过依赖。对应 §4.1 第 1 条的 L1、Graph、Queue 工单证据。 |
| 多轮与递归 | **仅合成等价**。L1 有 2 层分解和 1 次受质疑修订。行金额第 1 轮得到实算观察 `observed 400, expected 1200`，第 2 轮凭同一 validator 工件修订为 1200；candidate、invocation、work item ID 均独立。经图修订后再产生第 3 轮重验。见 `test_checked_l2_feedback_and_l1_revision_preserve_history` 及 `L2Reasoner._feedback` 的 `"feedback must reference the immediately preceding round's validator"`。 |
| 节点上行与兄弟继续 | **挂起与唤醒仅合成等价，原生 L2→L0→L2 交接 FAIL**。费用挂起期间，行金额与其父小计独立完成，应付额节点在答复前后均无法提前消费。答复只恢复费用节点，重复响应无额外唤醒或轮次。缺口见 G1/G2。 |
| L3 失败回流与组合 | **独立检查、诚实停止、独立组合工单仅合成等价；修订后再实现和组合工件绑定 FAIL**。减费用的局部结果是 1075，独立检查的期望值是 1325；失败证据指向应付额和 L2，后续 L2 投影被拒。独立成功场景用加法产生 1325，根证据缺失时组合 UNKNOWN，根独立验证和义务齐备后合法接线的组合 PASS。见 `test_local_l3_failure_probe_and_separate_composition_verification` 与 G3/G4。 |
| 教师单节点调用 | **仅合成等价**。复开的两轮 L2 原始工件与候选可重放，正常路径的 L1 仅拆解、L3 组合仅接线；真实模型请求的全样本审计待 RD-09。见 §4.1 第 4 条。 |
| 独立训练视图 | **仍待 RD-09 和分层消费链**。本轮只对临时 Store 的节点、角色轮次、反馈、回流、组合 ID 对账；无训练视图行，也无实际消费分母。见 §4.1 第 5 条。 |
| 恢复与安全 | **仅合成等价，生产安全未证实**。尝试串单以及工具许可/权限提升均被拒，唯一响应复开重放不二次结算或唤醒。测试区分 L3 `FAILED/FAIL`、根 `UNKNOWN`、正常根 `PASS`。真实预算结算、跨源准入、取消及组合引用绑定仍有未证或 FAIL。 |

## FAIL 与责任定位

| 编号 | 缺口及最小复现 | 责任接口与原文 |
|---|---|---|
| G1 | 将 RD-05 缺口的 `work_item_id` 直接交给 RD-07，收到 `work item does not exist`。离线驱动用该节点真实队列领取的 ID 请求 L0，并以 `gap_key` 保留原 L2 request ID。这个显式关联是场景编排。 | RD-05 `data_factory/l2_reasoner.py:L2Reasoner._admit` 将 `"work_item_id": work_id` 指向 L2 轮次；RD-07 `data_factory/l0_recovery.py:L0Recovery.request_gap` 执行 `work = self.queue.get(work_item_id)`，只接收处于 CLAIMED 的 RD-02 工单。 |
| G2 | 精确答复前后用同一 gap 原因请求 L2 投影，所得内容及投影 ID 完全相同，事实、来源和响应 ID 未进入调用上下文。测试停在费用节点重新领取，依赖方继续阻塞。 | RD-05 `L2Reasoner._feedback` 的 gap 分支取 `change_ref = request["request_id"]`，投影仅有 `"feedback": feedback` 及图依赖；RD-07 `L0Recovery.respond` 保存 facts/source_refs 并调用 `self.queue.retry(work_item_id)`。缺少读取、核对并投影已解决事实的接口。 |
| G3 | RD-06 的失败证据能从 Store 读出，且已进入上一 L3 轮次的 `validator_refs`。交给 L2 的 `independent_failure` 投影后收到 `unknown L2 artifact reference`；失败场景只有 L2、L3 两轮，没有修订后的 L2/L3。 | RD-06 `data_factory/l3_composition.py:L3Composition.submit_implementation` 将 `*failure_evidence_refs` 纳入 `round_validator_refs`；RD-05 `L2Reasoner._feedback` 固定 `self._read(db, ref, "validator")`，只查询 `l2_reason_artifacts`。用 `NodeRounds.submit` 直接补写轮次不能证明 L2 实际读到反馈。 |
| G4 | 重复提交同一节点端口的冲突条目会被拒。只提交一个同版本替换引用时，原小计端口可被应付额工件替换，组合仍接受旧的整体验证引用并返回 PASS。该 PASS 作为反例记录。 | RD-06 `L3Composition._create_order_in_tx` 检查 `expected_version` 和 `if key in index`，后续用 `"artifact_ref": art["artifact_ref"]` 接线；未核对当前 `NodeEvidence.outputs` 的同端口引用，整体验证也未绑定此次接线清单。 |
| G5 | 终态失败让后继保持依赖阻塞，依赖异常原因未上卷为显式的根或下游失败终态。复开能够保留 CLAIMED，图修订能够隔离过期提交；取消、真实在途调用隔离和重新结算均未证实。 | RD-02 `data_factory/node_queue.py:NodeQueue.fail` 记录当前节点 `"FAILED_TERMINAL"`；依赖就绪投影仍由 `_dispatch_state` 的 `"WAITING", "DEPENDENCIES"` 给出。真实调用和结算还需要角色调用端和 RD-09 证据。 |
| G6 | 现有角色边车提供不同粒度的回读。L1 保存提案与图版本，轮次使用 `/input`、`/output`、`/validator` 引用；L3 保存组合及实现记录。实际角色请求、Trace/Store 和分层训练消费对账仍缺。 | RD-04 `L1Decomposer._apply` 写 `input_refs = [ref + "/input"]`，`L1Decomposer.get` 返回 `l1_decomp_events` 的载荷；RD-06 `L3Composition.get_order` 读取组合工单。训练视图需要负责聚合、导出和消费验证的调用端。 |

## 改动与验收范围

- `data_factory/node_acceptance.py` 提供公开接口驱动、合成发票与独立检查。`publish_local` 明确把 L2 的校验工件映射到队列证据。`L2Reasoner._admit` 原文为 “Validate against the RD-01 closure rules without publishing graph evidence”。本验收的显式编排不证明生产入口自动派发或发布证据。
- `tests/test_node_acceptance.py` 新增 5 组测试；跳过 0，既有测试修改 0，既有断言放宽 0。FAIL 探针精确断言已复现的边界行为，未伪造反馈、回流后轮、模型调用或训练行。
- 仅执行 RD-08 定向双模。全量、D1/D2、冻结审计未运行。未修改既有文件、TODO 或任何已冻结工件；未暂存、提交或推送；未访问环境配置或凭证。

| 验收命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest discover -s tests -p test_node_acceptance.py -v` | 5/5，OK，98.779 秒 |
| `.venv-df/bin/python -B -O -m unittest discover -s tests -p test_node_acceptance.py -v` | 5/5，OK，98.774 秒 |

## 对 BIR/BCS 机制的改动

无。验收通过既有节点图、队列和角色边车接口，持久化仅发生在临时 Store。冻结 BIR/BCS/Primitive、正式准入和正式导出入口均无改动。
