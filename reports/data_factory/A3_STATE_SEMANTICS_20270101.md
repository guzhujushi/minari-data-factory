# A3 状态语义定稿

2027-01-01 · 基线 `de5c4d7`

33 条全部归档，29 条定稿，4 条核心语义变更待确认。模型动作、Runtime 生命周期、业务验收和训练映射分别记录。预算耗尽、中断、无进展与缺证均不会生成失败标签。目标角色 wire 仍为 `minari.role/2`，`training_eligible=false`，正式生产与导出关闭。

## 33 条结案表

「角色」为 `docs/research/CORE02_ROLE_CONTRACT.md`，「职责」为 `docs/research/SCHEMA_RESPONSIBILITY.md`。R 表示 Runtime 派生和跨记录门禁，C 表示内部记录或角色 wire 的条件 Schema，依所在边界实施。CI/CA 为关联不变量及验收，证据入口见后表。

| 原编号 | 决定摘要与关联 CI/CA | 落点 | 机制落实 | 状态 |
|---|---|---|---|---|
| RR:D-02 | 基础设施中断单列为运行终态；业务无证仍 UNKNOWN。CI-09、CA-01/05 | 角色「Runtime 生命周期与结算」 | R：结算与事件分别持久化 | 已定稿 |
| RR:D-04 | 统一 step/run 回执，分离流程状态、结算原因与业务状态。CI-04/06/10、CA-01/05 | 角色「Runtime 生命周期与结算」 | R：由可执行状态与证据派生 | 已定稿 |
| RR:D-05 | 用绑定模型的输入/输出 token，先预留、后结算；越限隔离。CI-10、CA-05 | 角色「预算、无进展与在途恢复」 | R：计量、预留和结算归账 | 已定稿 |
| RR:D-06 | 按节点版本比较可信状态，连续无进展达配置阈值结算。CI-06/10、CA-04/05 | 角色「预算、无进展与在途恢复」 | R：比较状态和累计次数 | 已定稿 |
| RR:D-07 | implement 是意图；检查和权限决定入队、等待、回流或停。CI-08/12、CA-06 | 职责「L2 关闭、实现意图与检查分支」 | R+C：动作及派发记录分支，复核工单凭证 | 已定稿 |
| RR:D-08 | 局检与后置接纳分别结算；拒绝候选保留诊断，无关闭效力。CI-12、CA-01/06 | 职责「L3 工作、候选与执行边界」 | R：按缺证、损坏、绑定拒绝及故障归类 | 已定稿 |
| RR:D-12 | 合法 L1 direct 保持本节点进入 L2，可因新事实提拆。CI-02/04、CA-01/03 | 角色「直入与后续分解」 | R：原子性门禁、事件、后继派发 | 已定稿 |
| RR:D-14 | 同任务恢复保留限额，提额另建关联任务。CI-10、CA-05 | 角色「预算、无进展与在途恢复」 | R：锁定预算快照 | 已定稿 |
| RR:D-15 | 未决派发隔离并重结算，禁止重发不可判定的调用。CI-09/10、CA-05 | 角色「预算、无进展与在途恢复」 | R：按持久派发凭证决定恢复 | 已定稿 |
| L1-D05 | 反馈由可信来源提交，历史同键回执优先于当前过期检查。CI-06/09/13、CA-04/08 | 职责「L1 反馈与后轮原因」 | R+C：来源分支、关联和重放校验 | 已定稿 |
| L1-D07 | 预算账、拒绝原因独立于图和轮次回滚。CI-10、CA-05 | 角色「预算、无进展与在途恢复」 | R：原子结算和预算状态归一 | 已定稿 |
| L2-D03 | 两模式显式非法 close 一致拒绝，父关闭须满足组合条件。CI-03/08、CA-04/06 | 职责「L2 关闭、实现意图与检查分支」 | R：Runtime 统一关闭权 | 已定稿 |
| L2-D18 | 建议 OR 显式绑定唯一有效替代，多证据保留并复核。CI-02/03、CA-02/04/06 | 职责「OR 选择与组合范围（待确认）」 | R：拟校验单一选择及冲突 | 待确认 |
| L2-D06 | 局检和业务判定独立，关闭前局检 PASS 仍可为 UNKNOWN。CI-03/06、CA-01/04 | 职责「L2 关闭、实现意图与检查分支」 | R：判定表及优先级 | 已定稿 |
| L2-D08 | 后轮 cause 必须基于实际变化和前轮绑定。CI-06/09、CA-04/05 | 职责「L1 反馈与后轮原因」 | R+C：cause 条件引用与跨版本复核 | 已定稿 |
| L2-D09 | 真实领取凭证是挂起前提；可替换队列须提供同等原子语义。CI-05/09/14、CA-05 | 职责「L0 缺口、调查与结算」 | R：核对领取和版本 | 已定稿 |
| L2-D13 | STOP/Typed Hole 不新跑 checker，保存既有证据与未执行原因。CI-08、CA-01/06 | 职责「L2 关闭、实现意图与检查分支」 | R+C：检查记录互斥分支 | 已定稿 |
| L0-D02 | 找到可信工件即可完成调查；未取得事实才继续。CI-05、CA-05 | 职责「L0 缺口、调查与结算」 | R：阶段推进由实际结果决定 | 已定稿 |
| L0-D04 | 放弃原请求不可逆；可重排是新领取，预算不足原子停止。CI-09/10、CA-01/05 | 职责「L0 缺口、调查与结算」 | R：结算、补偿及幂等 | 已定稿 |
| L0-D05 | 建议活跃请求继续严格绑版本；未受影响事实经独立复核才重绑定。CI-05/09/14、CA-05 | 职责「L0 图版本与精确失效（待确认）」 | R：拟比较影响集和授予范围 | 待确认 |
| L0-D06 | ABANDONED 是请求终态，诊断视图读同一事实源。CI-07/09、CA-01/07/08 | 职责「L0 缺口、调查与结算」 | R：主记录与视图同口径 | 已定稿 |
| L0-D07 | 先验身份和状态，再校验事实及来源。CI-05/09、CA-05/08 | 职责「L0 缺口、调查与结算」 | R：固定拒绝顺序与事件 | 已定稿 |
| L0-D12 | 工件聚合一次，工具串行有界，单个活跃澄清。CI-05/10、CA-05 | 职责「L0 缺口、调查与结算」 | R：约束推进与重复调查 | 已定稿 |
| L0-D13 | 纯等待保持；派发不明隔离，不可结算时放弃。CI-09/10、CA-05/08 | 职责「L0 缺口、调查与结算」 | R：按持久派发与请求状态恢复 | 已定稿 |
| L0-D14 | Runtime 在 L2 挂起前检查已有合法事实，L0 处理已挂起缺口。CI-05、CA-05 | 职责「L0 缺口、调查与结算」 | R：仅查原授权投影与绑定事实 | 已定稿 |
| L3-D01 | 局检通过的叶只可作部分结果，正式组合消费要求现行图证据。CI-12、CA-06 | 职责「L3 组合业务判定」 | R：区分局部证据展示与可消费性 | 已定稿 |
| L3-D02 | 取消是独立终态；失去效力的旧 work 不重领。CI-06/12、CA-01/06 | 职责「L3 工作、候选与执行边界」 | R：撤销、预算及诊断结算 | 已定稿 |
| L3-D05 | 根未闭合优先 UNKNOWN；闭合后按独立证据结算并保留全部定位。CI-12、CA-06/08 | 职责「L3 组合业务判定」 | R+C：结果分支与各自回流证据 | 已定稿 |
| L3-D06 | 建议采用可信归因分派；无法归因的根反证保留，暂停自动回流。CI-06/12、CA-04/08 | 职责「L3 回流责任（待确认）」 | R+C：拟分派表和证据分支 | 待确认 |
| L3-D16 | 执行适配器产候选，L3Composition 记录、校验与组合。CI-12、CA-06 | 职责「L3 工作、候选与执行边界」 | —：明确接口职责 | 已定稿 |
| L3-D07 | 建议组合按已选 OR 分支收集产物，授权从原契约和实际访问验证。CI-05/12、CA-06 | 职责「OR 选择与组合范围（待确认）」 | R+C：拟选择、端口及范围分支 | 待确认 |
| L3-D09 | 重试遵循前轮证据及真实修订；取消可重派但按是否已有候选分支。CI-06/09、CA-04/05 | 职责「L1 反馈与后轮原因」 | R+C：前轮、修订及重派依据分支 | 已定稿 |
| L3-D12 | 历史回执与现行执行分开；漂移后须显式读取旧版或新建工单。CI-09/14、CA-05/08 | 职责「L3 组合业务判定」 | R：按身份、版本和指纹回放 | 已定稿 |

## 待用户/GPT 确认清单

以下 4 项维持原 CI/CA、旧记录和已有门禁。建议条款只适用于获准后的目标版本。批准应记录明确原话、日期、版本及范围，现存轨迹按历史口径重放，受影响路径在独立复验前继续暂停；已通过原有门禁的其他工作照常判定。

| 原编号与核心边界 | 可选定法及影响 | 推荐、恢复条件 |
|---|---|---|
| **L2-D18**。CI-02 将义务归属和依赖交给 L1；队列 P0 §2.1 写明“互斥候选为 OR，不把所有候选都当成已完成子节点”。多替代独立通过时由谁选择尚未验证。 | **A** 唯一可用时 Runtime 派生；多可用时要求现有授权的显式选择凭证，未选记录保留用于审计。允许保留多个可行替代，但依赖真实选择流程。**B** 图接纳时要求唯一激活替代，转换须经修订；消费更直接，可保留候选证据，但缩小可执行探索空间，并提高切换成本。 | **A**。保留候选能力和单一闭合语义。复验候选交换顺序、零/一/多个证据、双选择、选择失效，确认实际选择来源和独立反例。选择入口归 A5。 |
| **L0-D05**。CI-05 要求缺口绑定任务/节点/工单/版本并精确恢复，CI-14 要求“未受影响的合法工件可复用”。何时可以跨图版本承接事实涉及旧许可的解释。 | **A** 旧请求不会直接唤醒当前图；证明不受影响并复验权限后向新请求或当前输入重新绑定已有事实。留下版本承接凭证，额外账本有成本。**B** 旧活跃请求继续等待或唤醒，只要节点版本和依赖/授权指纹证明语义等价；减少重挂起，扩大旧信封的可接受范围和错唤醒审查负担。 | **A**。沿用 T8 原版本绑定条件，同时满足合法工件复用。须独立覆盖无关兄弟修订、直接和传递依赖变化、权限撤回、在途旧答复和重复投递；不能证明影响范围则保持严格拒绝。 |
| **L3-D06**。CI-12 要求“目标、证据、责任、产物四项守恒”，CA-04 要验证真实失败回流。全局反证位置与责任类别可能不同，自动派发范围未验证。 | **A** 依据实际归因映射 behavior/requirement/context，未归因根反证不自动派给角色；缺口走已绑定请求，故障走 Runtime。保留定位和隔离，未归因工作等待人工或可信审查。**B** 未归因全局反证默认发给根 L1 复核，后由 L1 归责；路由更快，但扩大 L1 默认责任，必须独立核对可见诊断和误派风险。 | **A**。防止夹具或基础设施问题变成角色失败或越权投影。复验行为误差、义务漏分配、可信缺口、夹具故障、混合反证和无法定位反例，核查根定位与派发证据分离。 |
| **L3-D07**。CI-05 要求只见可信就绪依赖，CI-12 要求按显式端口和读写组合；OR 非贡献分支的产物和接线共享范围缺乏独立对照。 | **A** 仅收集选中贡献节点和有证据的依赖闭包；真实接线且局部授权匹配才允许写读重叠，未选 OR 分支只履行独立被消费的端口义务。需要更精确的贡献/访问记录。**B** 收集所有候选的完整工件并拒绝组合节点写读重叠，除显式定义的只读交付外均靠隔离物化；较易做静态隔离，但可能增加额外产物义务、重复工作或拒绝合法依赖。 | **A**。保留 OR 与端口依赖语义。复验选中/未选、未选但另有显式依赖、成对接线/不接线、跨版本、写写碰撞和未授权工件访问；需要 L2-D18 的选择证据、A4 权限对账与 A5 结构对账。 |

与 A2 合并按「核心规则及批准范围」去重，保留每个原编号。A3 的 L0-D14 依赖 A2 **RR:D-03** 的投影边界，A3 的 L3-D05 依赖 A2 **L3-D14** 的义务判定边界，均不另设确认项。A2 **R-D03** 的继承依赖选择与 A3 **L2-D18** 的 OR 生效选择是不同批准事项。A3 的 L2-D18 与 L3-D07 可共同审查，分别记录「谁选择、何时生效」和「组合收什么、怎样授权」的批准范围。按此口径 A2 的 3 项和 A3 的 4 项合计 7 项。

## 与 A4–A6 的边界交接

| 后续工单 | 本单留下的状态面 | 接续编号与范围 |
|---|---|---|
| A4 证据权限 | RR:D-07/08、L1-D05、L2-D13、L0-D07、L3-D05/16 已明确状态与条件证据信封；L0-D05、L3-D06/07 的待确认部分仍受原隔离边界。 | RR:D-10/11/16/17、R-D06/14、L1-D01/09/11/12/13/15/16、L2-D07/10/11/12/16/19、L0-D01/08/11/17、L3-D03/10/11/13/15/18/19/21/22、NE:D-06。证据物化、实际权限、原子性凭证、范围及来源证明由 A4 复核。 |
| A5 分解修订 | RR:D-12、L1-D05、L2-D08、L3-D09 明确直入、反馈、后轮和重领条件；L2-D18 与 L3-D07 的状态建议保留待确认。 | R-D04/05、L1-D02/03/08/10/14。修订入口、原子性重判、部分结构接纳、选择来源与图版本差异由 A5 明确。 |
| A6 训练数据 | RR:D-02/04/15、L0-D06/13、L2-D06/13、L3-D01/02/05/12 提供持久状态、缺证/隔离/历史边界和标签映射限制。 | NE:D-01/02/03/04/05/07/08/09/10/11/12/13/15。训练行规范、去重、实际标签、切分及消费资格由 A6 按 CA-07/08 接续，`training_eligible=false`。 |

## 逐项证据与 B 阶段登记

以下引文定位基线的决定、缺口或需复核的现实现入口。分组保留每个 A3 编号；“一致”仅指引文对应的局部行为。B 阶段需按已定稿门禁和授权范围复核；待确认条目在批准前只登记。

| A3 编号 | 基线文件、符号和原文 | B 阶段落点 |
|---|---|---|
| RR:D-02、RR:D-04、RR:D-15、L0-D13 | `data_factory/recursive_runtime.py::step` 对已结算任务 `return task["status"]`，根无证返回 `"UNKNOWN"`；`_settle_interruption` 记录 `outcome="INTERRUPTED"`，L0 调用 `abandon(..., retry=False)`。 | `RecursiveRuntime.step/run/_settle_interruption` 与队列账、解释旧状态和待办恢复。 |
| RR:D-05、L1-D07 | `data_factory/recursive_runtime.py::_call` 以 `len(canonical(visible).encode())` 计算输入量；`data_factory/node_rounds.py::reserve_invocation` 写 `"token budget exhausted"`，同一事务会受外层异常回滚影响。L1 审计 §6 L1-D07 记 `status=ACTIVE, remaining_invocations=0`。 | `RecursiveRuntime._call`，`NodeRounds.reserve_invocation/settle_invocation`，`L1Decomposer.submit`。 |
| RR:D-06 | `data_factory/node_rounds.py::NodeRounds._no_progress` 比较 `state_ref != prev["state_ref"]` 和新增工件引用。 | `NodeRounds._no_progress` 与 `RecursiveRuntime._reason` 的连续计数及停止。 |
| RR:D-07 | `data_factory/recursive_runtime.py::_reason` 在 `receipt["business_status"] != "FAIL"` 才写 `"IMPLEMENTATION_WAITING_FOR_EVIDENCE"`。 | `RecursiveRuntime._reason/_implement`，行为检查及派发信封。 |
| RR:D-08 | `data_factory/recursive_runtime.py::_implement` 先 `submit_implementation`，再拒绝 `"implementation output is not the verified artifact"`；Runtime 审计 §5.1 记缺证读取异常逃出状态机。 | `RecursiveRuntime._implement/_complete`，`L3Composition.submit_implementation`。 |
| RR:D-12、RR:D-14 | `data_factory/recursive_runtime.py::_initial_split` 对无可信证据写 `"L1 direct has no trusted atomicity evidence"`，合法时记录 `"DIRECT"`；`step` 写 `"resume requires the original budget limits"`。 | `RecursiveRuntime._initial_split/_advance/step`。直入保持同节点与恢复必须原限额已有局部对应；入场、合法后提拆和提额关联待复核。 |
| L1-D05 | `data_factory/l1_decomposer.py::record_feedback` 先 `self.graphs._current(db, task_id, expected_revision)` 再 `self._feedback(db, ref)`。 | `L1Decomposer.record_feedback`，反馈信封及历史回执优先级。 |
| L2-D03、L2-D06、L2-D13 | `data_factory/l2_reasoner.py::_admit` 中 `if self.recursive and close` 重新赋值；`business_status = "FAIL" if "FAIL" in verdicts else "UNKNOWN"`，关闭后置 PASS；`TYPED_HOLE` 用 `checks = {}`，STOP 落到 checker 通用分支。 | `L2Reasoner._admit/submit` 与 `RecursiveRuntime._reason`，统一关闭及未执行检查记录。 |
| L2-D18 | `data_factory/l2_reasoner.py::closure_choices` 使用 `next(child for child in duty.children` 取首个有证据的替代。 | 待确认。闭合选择、`NodeGraph.with_evidence`、L3 消费和 A5 选择责任。 |
| L2-D08、L3-D09 | `data_factory/recursive_runtime.py::_cause` 对前轮 L1 赋 `kind = "feedback"`；`data_factory/l2_reasoner.py` 产生 `"The prior request version expired. Reassess the local missing fact."`；`data_factory/node_rounds.py::_validate_round_links` 要求 `"round 2+ requires an explicit change_kind"`。 | `NodeRounds._validate_round_links`、`RecursiveRuntime._cause`、`L3Composition.claim_implementation/submit_implementation`，复核后轮因果与重派信封。 |
| L2-D09、L0-D14 | `data_factory/l2_reasoner.py::_admit` 在 GAP 时调用 `self._claimed_gap_work(db, graph, node_id)`，该方法查询 `node_queue_work`；`data_factory/recursive_runtime.py::_reason` 按 `if receipt["request"]` 调用 `self.l0.request_gap`。 | `L2Reasoner._claimed_gap_work`、`RecursiveRuntime._reason`、`L0Recovery.request_gap`，核对可替换队列与挂起前合法事实。 |
| L0-D02、L0-D12 | `data_factory/recursive_runtime.py::_recover` 用 `"clarification requires exhausted authorized lookup"` 约束澄清；`data_factory/l0_recovery.py::_append_step_in_tx` 检查 `"query order regression"`。 | `RecursiveRuntime._recover`、`L0Recovery._append_step_in_tx`。工件取得后直接进入事实回复已有审计用例，阶段唯一性、工具与人工边界仍须对照。 |
| L0-D04、L0-D06 | `data_factory/l0_recovery.py::abandon` 先 `INSERT INTO l0_rec_abandonments` 再 `self.queue.retry`；L0 审计 §5.4 记导出仍读原始 `status`。 | `L0Recovery.abandon/get_request`、`NodeQueue.retry` 和 `node_export._l0_rows`。 |
| L0-D05 | `data_factory/recursive_runtime.py::step` 在 `request["graph_revision"] != graph.revision` 时以 `"request graph revision superseded"` 放弃。 | 待确认。保留严格拒绝，审批后核对跨版本证据重绑定及继承授权。 |
| L0-D07 | `data_factory/l0_recovery.py::_validate_response` 在 `elif extra` 即拒绝，随后才处理绑定、状态和事实来源。 | `L0Recovery.respond/_validate_response`，确定拒绝优先级、外部错误码及内部事件。 |
| L3-D01、L3-D07 | `data_factory/l3_composition.py::_create_order_in_tx` 的 `legal_terminal = verified or l3_terminal`，并用 `_producer_closure` 和 `required_outputs` 实施现有接线/工件判断。 | L3-D01 对照局部展示与现行图接线双门槛；L3-D07 待确认后对照组合范围及 OR 工件条件。 |
| L3-D02 | `data_factory/l3_composition.py::cancel_implementation` 写 `status='FAILED'`，事件为 `L3_CANCELLED`。 | `L3Composition.cancel_implementation`，终态和重派资格。 |
| L3-D05、L3-D06 | `data_factory/l3_composition.py::_create_order_in_tx` 在 `elif not original_closed` 写 FAIL，回流可能统一取 `global_verification["check_refs"]`；未过全局检查时默认 `flow_class = "behavior"`。 | 判定和证据绑定按 L3-D05 对照；L3-D06 拟改的责任归因待确认。 |
| L3-D12 | `data_factory/l3_composition.py::create_composition_order` 重放时加载 `existing["graph_revision"]` 并可 `return existing`。 | 入口显式区分历史读取和本图重验。 |
| L3-D16 | `data_factory/l3_composition.py::claim_implementation/submit_implementation` 登记工单/证据；`data_factory/recursive_runtime.py::_implement` 调用 `self._call` 与 `self.implementation_check`。 | 记录与执行接口已有分工证据；FIM/确定性 lowering 的实际调用与证据格式未证实。 |

状态到标签的现实现差异另记在 A6 边界：`data_factory/node_export.py::_finalize_row` 的 `task_outcome != "PASS"` 导向 `negative_task_failure`，`verdict != "PASS"` 导向 `negative_local_failure`。按 NE:D-11/12 和 A3 四套状态的映射边界在后续复核，当前禁训。

来源为 [A1 分诊矩阵](DESIGN_TRIAGE_MATRIX_20270101.md)、[A2 边界](A2_INTERFACE_SCHEMA_20270101.md)、[总审计](TEST_AUDIT_SUMMARY_20261231.md)，以及逐项原文 [Runtime §6](TEST_AUDIT_recursive_runtime_20261231.md)、[角色 Schema §6](TEST_AUDIT_role_schema_20261231.md)、[L1 §6](TEST_AUDIT_l1_decomposer_20261231.md)、[L2 §6](TEST_AUDIT_l2_reasoner_20261231.md)、[L0 §6](TEST_AUDIT_l0_recovery_20261231.md)、[L3 §5](TEST_AUDIT_l3_composition_20261231.md) 和 [导出审计](TEST_AUDIT_node_export_20261231.md)。

## 验收与未验证范围

本次验收限文档与编号自洽。实际状态转移、真实预算计量、证据回流、权限隔离与独立 CA-01 至 CA-09 尚未复验。CA-10 不在本轮。冻结 BIR/BCS/Primitive、独立验收、coverage 及正式准入标准保持原口径。代码、测试与配置无改动，零真实教师调用，未运行测试套件，未暂存、提交或推送。会话未提供可核验的 `sol medium` 执行档位回执。

## 完成核对

- 33 条中已定稿 **29 条**，核心语义变更待确认 **4 条**；待用户/GPT 确认清单 **4 条**。
- 编号覆盖 **33/33**，缺漏、重复和越范围均为 0。机制与 A1 逐项一致（R 24 条、R+C 8 条、无标记 1 条）。33 个证据登记、4 个确认项、章节落点、A4–A6 的 53 个交接编号及报告链接通过核对；两份设计文档中的 A2 工作区内容逐字节保留。
- 改动文件共 3 份
  - `docs/research/CORE02_ROLE_CONTRACT.md`
  - `docs/research/SCHEMA_RESPONSIBILITY.md`
  - `reports/data_factory/A3_STATE_SEMANTICS_20270101.md`
