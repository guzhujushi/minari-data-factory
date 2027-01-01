# A5 · 分解与修订协议定稿

2027-01-01 · 基线 `de5c4d7`，承接 A2–A4 工作区修订。

**结论。** A1 归属 A5 的 7 条全部结案，6 条定稿，1 条核心语义变更待确认。三类结构入口按 `minari.role/2` 分流；Runtime 复核版本、责任、证据与调度，模型保有自主提出结构的职责。L1-D03 的撤回权限保持暂停，R-D06 的原子性裁决权仍按 A4 单独待确认。本报告是设计定稿和现实现登记，独立验收及生产准入仍待既有门禁。

## 逐条结案

下表「角色」指 [CORE02_ROLE_CONTRACT.md](../../docs/research/CORE02_ROLE_CONTRACT.md)，「职责」指 [SCHEMA_RESPONSIBILITY.md](../../docs/research/SCHEMA_RESPONSIBILITY.md)。R 表示 Runtime 派生或把关，C 表示 Schema 条件必填或禁用。

| 编号 | 决定摘要及受影响 CI/CA | 落点 | A1 机制落实 | 状态 |
|---|---|---|---|---|
| R-D04 | 初始根拆解、L2 嵌套拆分、L1 局部修订使用分立入口；旧 wire 按原版隔离。CI-02/03/05/09，CA-03/05/08 | 角色「A5 分解与修订协议／三类入口」；职责「结构入口与条件 Schema」 | R+C：可信入口和版本绑定；按入口编译互斥分支 | 已定稿 |
| R-D05 | 显式保留、替换、追加、删除；原 AND/OR 模式沿用，按差异精确失效。CI-02/09/12/14，CA-03/05/06 | 角色「修订与责任继承」；职责「结构入口与条件 Schema」「图差异与失效」 | R+C：条件必填的操作分支；Runtime 派生责任和影响集 | 已定稿 |
| L1-D02 | Runtime 受理 direct，记真实决定和直入事件；无 L1 分解轮次或新图版本。CI-02/04，CA-01/03/05 | 角色「直入与后续分解」；职责「结构入口与条件 Schema」 | R：既有可信凭证、权限和就绪门禁，按状态派发 | 已定稿 |
| L1-D03 | 反馈可提交复核；推荐以独立反证及明确授权撤回当前凭证，批准前拒绝使可信原子节点失去原子性的提交。CI-02/03/06/09，CA-01/03/05/06 | 角色「原子性撤回（待确认）」；职责「图差异与失效」 | R：保留既有凭证、拒绝改写；拟议撤回门禁待批准 | 待确认 |
| L1-D08 | intent 持久化、按节点版本去重、按状态消费或取消；未受影响的子节点不重复派单。CI-02/03/04/09/10/14，CA-03/04/05/08 | 角色「分解意图与调度」；职责「分解意图记录」 | R：机械生成身份、重放、取消和消费回执 | 已定稿 |
| L1-D10 | 真实消费才要求端口边，区分聚合与独立分支，生产探针标准照常。CI-02/03/12，CA-02/03/06 | 角色「端口依赖与局部目标」；职责「依赖与目标判别」 | R+C：显式连线字段条件化；Runtime 复核接线和责任，审查者复核语义 | 已定稿 |
| L1-D14 | 机械归一目标和比较契约；同文允许有实际责任差异的窄范围，OR 至少两个有效结构候选。CI-02/12，CA-02/03/06 | 角色「端口依赖与局部目标」；职责「依赖与目标判别」 | R：结构去重和 OR 计数；语义等价由独立复核 | 已定稿 |

## 待用户/GPT 确认清单

**L1-D03 · 已有效原子凭证能否撤回（CI-02/03/06/09，CA-01/03/05/06，T1/T6/T8）。** 原规则见 `CORE_INVARIANTS.md::CI-02`「可重新领取非原子节点并按反馈修订」，及 `CORE_ACCEPTANCE.md::T1`「原子题实际单业务节点」。原始问题见 L1 审计 §6.1。当前 `L1Decomposer._plan` 在结构修订时清除 `bounded_context`；独立证据和撤回授权未证实。

| 定法 | 影响 |
|---|---|
| A（推荐）：允许发起复核；由独立审查核出推翻凭证前提的新事实或反证，明确获准的撤回授权方签核，Runtime 按版本执行撤回。 | 同任务可保留前后因果，旧凭证及历史判定存档，受影响路径失效，后续是否拆分由合法工单、现行状态和原始提案决定。需要独立授权记录与错误拒绝、重启复核。 |
| B：可信凭证在该节点版本不可撤回。矛盾进入隔离、等待或诚实结算；依据另审契约通过已有合法入场重新开始。 | 当前版本的原子性稳定，恢复可能需要另立任务并重新验证，既有预算和历史不能靠换任务清零或事后改写。合法新事实不能在原节点版本内转为非原子结构。 |

推荐 A，因为它能在同任务中保全局部双向恢复和独立证据之间的因果，又可拒绝以反馈文字强造拆分。**批准范围**为已有效凭证的撤回发起者、独立复核方、授权方、反证要求、撤回事件及影响到的节点/证据/工单版本；R-D06 的评估者、四项充分性与冲突裁决属于另一项授权。现行凭证受冲突、错版或权限变化时仍按 A4 隔离。批准前，拒绝结构入口静默改判，受影响的撤回及其后继路径暂停，历史凭证和原判定保留。恢复须记录明确批准原话、日期、范围和版本，独立复验有证撤回、反馈无反证、错误主体、跨版本、重放及健康兄弟保留；再按原 CA 核对。未受影响的合法修订继续使用原门禁。

## A2–A5 待确认总汇总

按「核心规则及批准范围」去重，保留原编号与出处。下表只引用 A2–A4 的推荐。L2-D18 与 L3-D07 可联审，选择与组合的批准范围分别记录；R-D06 与 L1-D03 即使同次审批，也须分别给出裁决和撤回的批准范围。按此口径共 9 项。

| 编号 | 出处单 | 核心规则 | 批准范围 | 推荐方案 |
|---|---|---|---|---|
| RR:D-03 | [A2](A2_INTERFACE_SCHEMA_20270101.md) | CI-05 局部可见性，CA-05/T5 | 递归 L2 首轮新增事实通道、来源权限及同键恢复 | 使用现行版本绑定且已核验来源的 `initial_facts`。 |
| R-D03 | [A2](A2_INTERFACE_SCHEMA_20270101.md) | CI-02/08 义务归属和依赖，CA-03 | 继承依赖的唯一、多覆盖和零覆盖分支，消费义务及用途表达 | 唯一覆盖由 Runtime 派生，多义务覆盖须显式声明 `duty/purpose`。 |
| L3-D14 | [A2](A2_INTERFACE_SCHEMA_20270101.md) | CI-12 原始义务守恒，CA-03/06/08 | 根义务身份和跨节点聚合及缺证、失配和反证的判定 | 按可信根义务 ID 和原 AND/OR 聚合。 |
| L2-D18 | [A3](A3_STATE_SEMANTICS_20270101.md) | CI-02/03 OR 互斥闭合，CA-02/04/06 | OR 的生效选择来源、授权责任、唯一性和失效 | 唯一有效时 Runtime 派生，多有效时要求授权选择凭证。 |
| L0-D05 | [A3](A3_STATE_SEMANTICS_20270101.md) | CI-05/09/14 精确恢复与合法复用，CA-05 | 活跃请求错版处理及未受影响的事实重新绑定 | 保留请求严格绑版本，已有事实经独立复核后显式重绑定。 |
| L3-D06 | [A3](A3_STATE_SEMANTICS_20270101.md) | CI-06/12 反证回流和责任守恒，CA-04/08 | 归因来源、自动责任分派及未归因根反证处置 | 按可信证据分派，未归因根反证保留并暂停自动回流。 |
| L3-D07 | [A3](A3_STATE_SEMANTICS_20270101.md) | CI-05/12 显式端口与读写组合，CA-06 | OR 组合贡献集合、依赖闭包及共享产物授权 | 只收集已选贡献和有现行证据的真实依赖闭包。 |
| R-D06 | [A4](A4_EVIDENCE_PERMISSION_20270101.md) | CI-02/08 原子决策和可信证据，CA-01/03/06 | 评估者资格、四项证据充分性、冲突裁决及受影响凭证路径 | 独立评估逐项登记，Runtime 核验齐全、一致和有效。 |
| L1-D03 | A5 本报告 | CI-02/03/06/09 已有效凭证与反馈修订，CA-01/03/05/06 | 已有效凭证的撤回主体、反证、授权、版本和失效后果 | 独立复核反证、获准方签核后追加撤回记录，再按状态判断后继。 |

## 与 A6 的边界交接

| A5 已定的运行面及边界 | A6 后续范围（按 A1 编号） |
|---|---|
| R-D04/R-D05 的真实入口、可见快照、原始提案、机械适配、图差异和保留/替换因果。 | NE:D-04/05/07/09/12 决定角色行 Schema、反馈链、保留行与排除对账、版本和输入掩码。旧 wire 保留其历史形状，修订前后的可见内容按实投影。 |
| L1-D02 的真实直入、调用及工作结算，L1-D08 的意图去重与取消；L1-D03 批准前仅有拒绝或复核记录。 | NE:D-01/02/08/11 决定隔离读回、状态标签、导出幂等及 L0 行映射。直入、取消、过期、结构拒绝及缺证保留实际作用域，不能凭记录存在生成标签或补造 L1 轮次。 |
| L1-D10/L1-D14 的局部职责、真实端口因果、独立复核依据，R-D05 的证据失效和许可继承。 | NE:D-03/10/13/15 决定来源分组、行级继承、切分及独立消费证据；NE:D-06 是 A4 扫描门禁，NE:D-14 是 A1 工程细节。本单保持禁训，CA-10 排除。 |

工程边界还包括 L1-D06 配置限额、L1-D17 身份命名空间及 L0-D15 版本生成，本单仅使用既有身份、版本及预算约束。R-D11/R-D12 的通用规范化问题不作裁决；L1-D14 的归一仅用于局部目标比较。

## 逐项证据与 B 阶段登记

基线证据按代码符号定位。以下为实现对照或缺证项；L1-D03 批准前只登记。各项对应的独立反例须由审查者在 B 阶段实现修改前固定。原始问题索引见 [A1 矩阵](DESIGN_TRIAGE_MATRIX_20270101.md)、[总审计](TEST_AUDIT_SUMMARY_20261231.md)、[角色 Schema §6](TEST_AUDIT_role_schema_20261231.md)、[L1 §6](TEST_AUDIT_l1_decomposer_20261231.md)。

| 编号 | 决定依据与基线原文 | B 阶段登记 |
|---|---|---|
| R-D04 | `CORE_ACCEPTANCE.md::CA-03` 要求「关联原始响应、允许的机械转换、接纳、版本差异」。`data_factory/role_schema.py::L1_OUTPUT` 为 `_actions(split=_named(_L1_CHILD, 1), direct=TEXT)`，`RecursiveRuntime._local_split` 走 `decomposition_proposal(graph, node_id, parts`。 | `data_factory/role_schema.py::L1_OUTPUT/l1_proposal/decomposition_proposal`、`data_factory/recursive_runtime.py::RecursiveRuntime._initial_split/_local_split/_admit_split`、`data_factory/l1_decomposer.py::L1Decomposer.apply_local/submit`。当前初拆与修订没有各自的目标 wire 分支，局部 L1 投影以 `requirements=node.contract` 复用初拆形状；核对独立适配、严格版本及兼容入口隔离。 |
| R-D05 | `CORE_ACCEPTANCE.md::T6`「受影响后继失效，健康兄弟证据保留」。`data_factory/role_schema.py::decomposition_proposal` 报 `"role/1 L1 adapter expects initial decomposition"`；`data_factory/node_graph.py::Obligation.__post_init__` 报 `"OR obligations require at least two alternatives"`。 | `L1Decomposer._plan` 用 `old_ids` 与提案 ID 比较，将未出现项退场，缺少明确操作与替换对应。`data_factory/node_graph.py::NodeGraph.revise` 已按 `affected` 传播失效，`data_factory/node_queue.py::NodeQueue._sync_db` 已有 `"STALE_REQUEUED"`；核对待分配 OR 的表达、原模式守恒、完整操作分组和提交边界内的证据/工作失效。 |
| L1-D02 | `CORE_ACCEPTANCE.md::CA-01`「原子与合法直入不强行走 L1」。`data_factory/recursive_runtime.py::RecursiveRuntime._initial_split` 使用 `"L1 direct has no trusted atomicity evidence"`，并从节点 `asdict(node.atomicity)` 生成事件依据；`_advance` 检索同一 `node_id` 的 `"DIRECT"`。 | `RecursiveRuntime.start/_initial_split/_advance`。已有直入分支，无需另造分解轮次；当前该分支以成员布尔状态和节点名为主要判断，需核对可信原凭证及当前图、节点版本、依赖与权限，再核对等待、拒绝、L2 后继和独立 L3 入口。 |
| L1-D03 | `CORE_INVARIANTS.md::CI-02`「可重新领取非原子节点并按反馈修订」。`data_factory/l1_decomposer.py::L1Decomposer._plan` 写 `bounded_context=False`，理由 `"Reopened for decomposition after recorded feedback"`。 | **待确认，仅登记。** `L1Decomposer._plan/_apply` 与 `RecursiveRuntime._local_split`。禁止把静默改判作为已授权行为；独立撤回、授权和版本后果待原范围批准后核对。 |
| L1-D08 | `CORE_INVARIANTS.md::CI-09` 要求「精确失效、恢复、过期拒绝和重放去重」。`data_factory/l1_decomposer.py::L1Decomposer._apply` 返回 `"decomposition_intents"`，按 `if not child.atomicity.is_atomic and not updated.children_of(child.node_id)` 生成；`RecursiveRuntime._admit_split` 取 `receipt["output_revision"]`。 | `L1Decomposer._apply/apply_local`、`RecursiveRuntime._admit_split/_advance` 与 `NodeQueue._sync_db/claim`。当前返回列表未覆盖持久化消费/取消及相同节点版本去重。按真实依据登记，核对无变化、失效、重启及竞争消费，已有 L2 局部提案链须继续可用。 |
| L1-D10 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md::§1`「依赖边表达节点何时可计算、消费哪个端口及版本」；`CORE_ACCEPTANCE.md::T2`「聚合读取实际工件，至少一条真实依赖」。`data_factory/l1_decomposer.py::_validate_interfaces` 目前复核 `"dependency must serve an owned obligation"`。 | `_validate_interfaces`、`role_schema.decomposition_proposal`、`data_factory/l3_composition.py::L3Composition._create_order_in_tx`；已有局部接线检查，缺真实消费与无功能节点的独立对照。区分可接纳零兄弟边的独立责任、漏真实聚合边、伪造无消费边及未授予 OR 产物消费。 |
| L1-D14 | `CORE_ACCEPTANCE.md::CA-02`「任务文本变了、叶名换了或随机形状变多均不足以命中」。`data_factory/l1_decomposer.py::_validate_interfaces` 用 `" ".join(parent.contract.casefold().split())` 并对重名报 `"each child must have a distinct local goal"`；`Obligation.__post_init__` 只查 OR 子引用数。 | `_validate_interfaces`、`Obligation.__post_init__`。按归一目标及有效责任配对；同文真实收窄、无实际差异、仅改名及单替代均须独立对照。 |

交叉证据分别来自 [Runtime 审计 §6](TEST_AUDIT_recursive_runtime_20261231.md) 的 D-12/D-13（入口）、[L2 审计 §6](TEST_AUDIT_l2_reasoner_20261231.md) 的 L2-D05/L2-D18（局部分解和选择）、[L0 审计 §6](TEST_AUDIT_l0_recovery_20261231.md) 的 L0-D05（版本）、[L3 审计 §5](TEST_AUDIT_l3_composition_20261231.md) 的 L3-D07（组合），以及 [导出审计 §6](TEST_AUDIT_node_export_20261231.md) 的 D-04/D-05/D-12（A6 监督边界）。这些引用按符号和原编号定位，历史行号不作为当前设计段落的位置承诺。

## 独立验收对照与未验证范围

沿用 [CORE_ACCEPTANCE](../../docs/research/CORE_ACCEPTANCE.md) 的探针、分母及失败/未证实判法。结构和调度的独立验证仍未执行，以下为设计准则。

- CA-01/03，T1/T3/T4：比较合法直入、原始 L1 初拆及真实 L2 局部再分，要求从原始响应追到接纳差异和子工单。对同一任务输入两个等价而形状不同的合规提案，均可受理且持久图跟随提案；预检固定节点数、名称、深度、树形或固定唯一角色序列即失败。实际请求只投影当前角色需要的材料。
- CA-02/03/06，T2/T6：将同一语义配对成独立可验分支、有真实聚合读取、移除真实依赖、伪造边、镜像节点、同文但范围真实收窄、OR 替代和虚构第二替代。按真实义务与端口消费判定；保持原 P0 §4.2 普通非原子任务生产抽查门槛和 T2 聚合控制。T6 保留旧候选及证据，核对受影响消费者精确失效、健康分支继续。
- CA-04/05/08，T5/T6/T7/T8：只改变事实、依赖就绪、权限、预算或反馈中的一项，观测直入、等待、继续、修订和撤销是否相应变化。原节点等待时独立兄弟可领取；旧版回包和跨节点引用拒绝，合法答复精确恢复。配对核对修订原子提交、意图与工单消费幂等、在途失效、重启对账和无关兄弟不重复派发。固定流程中插入状态事件、预写拓扑、模板回包和整题 PASS 留作反例。
- CA-06/08/09：独立审查者保存私有 oracle、替代提案和权限/污染反例，布置在正常入口、适配前后、反馈和读回；保留独立验证者的原始证据及失败或缺证。CA-07 的训练行映射交 A6，CA-10 排除。所有受影响的生产路径仍依原门禁关闭。

## 改动与自检

- 改动文件共 3 个，`docs/research/CORE02_ROLE_CONTRACT.md`、`docs/research/SCHEMA_RESPONSIBILITY.md`、`reports/data_factory/A5_DECOMPOSITION_REVISION_20270101.md`。
- 对 BIR/BCS 机制的改动为零。BIR v0.2、BCS v0.1、Primitive v0.2、冻结验收和 coverage 口径沿用现行规则，`training_eligible=false`，正式生产与导出关闭。
- 代码与测试改动、跳过或放宽断言均为零。本单仅作静态文档检查，未跑常模、-O、D1/D2 和独立冻结审计；教师真实调用 0 次，未暂存、提交或推送。
- 7 条中定稿 **6 条**，待确认 **1 条**。A5 待确认清单 **1 条**；A2–A5 合并总表 **9 条**。
- 编号覆盖自检 **7/7**，结案和 B 登记缺漏、重复、越范围均为 0；机制符合 A1（R 4 条、R+C 3 条）。总表保留前序 8 个原编号，并分别列明 R-D06 与 L1-D03 的批准范围。
