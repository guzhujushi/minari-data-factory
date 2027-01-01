# A4 证据与权限定稿

2027-01-01 · 实现取证基线 `de5c4d7` · 生产前设计一致性收敛

**结论。** 33 条逐项结案，其中 32 条定稿、1 条核心语义待确认。定稿约束覆盖可信证据链、最小权限投影、来源继承、拒绝对账和存储禁训；R-D06 的拟议原子性裁决规则涉及 CI-02 的决策责任，批准前保持现有严格入口。此处的状态是设计结论。核心试验、生产、训练和正式导出没有因此获得准入。

依据为 [A1 分诊矩阵](DESIGN_TRIAGE_MATRIX_20270101.md)、[A2](A2_INTERFACE_SCHEMA_20270101.md)、[A3](A3_STATE_SEMANTICS_20270101.md)、[核心不变量](../../docs/research/CORE_INVARIANTS.md)、[核心验收](../../docs/research/CORE_ACCEPTANCE.md)和 [TEST_AUDIT 总报告](TEST_AUDIT_SUMMARY_20261231.md)及其七份分报告。表中「角色」指 `docs/research/CORE02_ROLE_CONTRACT.md`，「职责」指 `docs/research/SCHEMA_RESPONSIBILITY.md`，后接准确小节名。R 表示 Runtime 确定性机制，C 表示 Schema 的字段条件；「—」沿用 A1 的无标记。

## 33 条结案表

| 编号 | 决定与受影响门禁 | 落点 | 机制落实 | 状态 |
|---|---|---|---|---|
| RR:D-10 | 可见工具名也须经任务、节点、阶段、grant 和读范围过滤。CI-05/13，CA-05 | 角色「角色与资源权限矩阵」 | R：枚举前授权，执行时重核 | 已定稿 |
| RR:D-11 | 冻结有效绑定派生实际使用；显式选择严格同集，核对实际 provider revision。CI-08/14，CA-06 | 职责「Primitive 选择与冻结行为」 | R+C：选择分支，冻结绑定和登记版本核对 | 已定稿 |
| RR:D-16 | 冻结语义 gate、非空 effective view、独立检查分层判定。CI-08/12，CA-06 | 职责「Primitive 选择与冻结行为」 | R：核验指定入口、有效视图及独立证明 | 已定稿 |
| RR:D-17 | Runtime 快照矩阵按身份、资源、阶段、grant 开列预期与实际；独立探针复验。CI-05/13，CA-05 | 角色「权限快照与独立探针」 | R：同一决策生成投影和权限快照 | 已定稿 |
| R-D06 | 定义证据信封和绑定；四项评估的裁决权、冲突和接纳规则待确认。CI-02/08，CA-01/03/06 | 职责「原子性裁决（待确认）」 | R+C：拟四键结果分支、核对独立出处并派生门槛 | 待确认 |
| R-D14 | uses 为声明，真实依赖另取轨迹/独立证据。CI-05/08，CA-05/06 | 职责「检查、实际消费与 L3 证据」 | —：声明和事实分别取证 | 已定稿 |
| L1-D01 | 合法原件与脱敏诊断隔离；登记拒绝、保留和可重放程度。CI-09/13，CA-03/08 | 职责「拒绝事件与保留」 | R：先分类脱敏，持久审计和访问控制 | 已定稿 |
| L1-D09 | 接纳绑定真实 L2 提案及适配摘要，审计图差异。CI-02/03/09，CA-03/08 | 职责「L1 提案绑定与工件」 | R：回执、内容、快照等值；保持原角色 | 已定稿 |
| L1-D11 | 区分不可绑定信封和已绑定参数拒绝。CI-09/13，CA-01/04/08 | 职责「拒绝事件与保留」 | R：入口分类、事件隔离 | 已定稿 |
| L1-D12 | 原提案、输出、validator 由 Runtime 物化为可读工件。CI-07/09，CA-08 | 职责「工件信封与引用」「L1 提案绑定与工件」 | R：写入、校验后发布引用 | 已定稿 |
| L1-D13 | 旧 atomicity 字符串仅兼容载荷；新接纳重查可信引用。CI-02/08/13，CA-03/06 | 职责「L1 提案绑定与工件」 | R：历史只读、当前拒绝裸字符串证明 | 已定稿 |
| L1-D15 | L1 查方法声明和端口；可执行性、独立性和结果另行验证。CI-02/08，CA-06/09 | 职责「检查、实际消费与 L3 证据」 | —：材料与独立结果分层 | 已定稿 |
| L1-D16 | 提案、接纳、反馈及事件绑定继承信封。CI-13，CA-05/08 | 职责「来源信封与消费门禁」 | R+C：记录分支要求来源及授权证明，Runtime 重核 | 已定稿 |
| L2-D07 | Checker 分支、适用键集合与 PASS/FAIL 可读证据门槛。CI-06/08，CA-04/06 | 职责「检查、实际消费与 L3 证据」 | R+C：执行/判定分支，可信制品核对 | 已定稿 |
| L2-D10 | 版本化局部投影和反馈白名单；无虚构检查。CI-05/13，CA-05/08 | 角色「L2 投影与反馈分支」 | R：从现行快照编译投影和反馈 | 已定稿 |
| L2-D11 | 可信 allowlist、显式筛选、节点/授权版本失效。CI-08/14，CA-06 | 职责「Primitive 选择与冻结行为」 | R+C：登记及投影分支，重核授权版本 | 已定稿 |
| L2-D12 | L2 工件及统一事件按调用绑定、可读且可对账。CI-07/09，CA-08 | 职责「工件信封与引用」「拒绝事件与保留」 | R：物化摘要与事件归属 | 已定稿 |
| L2-D16 | 投影/提交拒绝按能否绑定入口分流、脱敏记录。CI-09/13，CA-01/08 | 职责「拒绝事件与保留」 | R：先鉴权绑定，再处理内容及记账 | 已定稿 |
| L2-D19 | 结构防御覆盖字段和已知标记；语义隔离独立验收。CI-05/13，CA-05/06 | 角色「结构防御与扫描」 | —：按两层分别取证 | 已定稿 |
| L0-D01 | 唤醒所有入口均经同一 Runtime 事实门禁。CI-05/13，CA-05/08 | 职责「L0 步骤凭证与事实复核」 | R：收口可信值和来源 | 已定稿 |
| L0-D08 | 来源元数据逐项继承，缺许可/授权按用途阻断；冲突隔离。CI-05/13，CA-05/08 | 职责「来源信封与消费门禁」「L0 步骤凭证与事实复核」 | R+C：来源状态分支与值一致性复核 | 已定稿 |
| L0-D11 | 项目检索及工具步骤持久化范围、grant、摘要和实际结果。CI-05/13，CA-05 | 职责「L0 步骤凭证与事实复核」 | R+C：阶段条件字段并校验实际授权 | 已定稿 |
| L0-D17 | 回复严格等于当前事实名及可信原值。CI-05/13，CA-05/08 | 职责「L0 步骤凭证与事实复核」 | R+C：动态唯一键，事实来源逐项核对 | 已定稿 |
| L3-D03 | 局检和工件引用由可信生产路径发出；接纳先核版本、补丁和产物。CI-12/13，CA-06 | 职责「检查、实际消费与 L3 证据」 | R：显式核对候选、局检和端口绑定 | 已定稿 |
| L3-D10 | L2 回流使用闭合公开诊断和受限句柄。CI-05/06/13，CA-05 | 角色「L2 投影与反馈分支」「结构防御与扫描」 | R+C：诊断分支、核权限和扫描 | 已定稿 |
| L3-D11 | L3 各入口拒绝参与统一审计；事件追加且不可变。CI-09/13，CA-01/05/08 | 职责「拒绝事件与保留」 | R：幂等、最小事件及不可变写入 | 已定稿 |
| L3-D13 | 存储拒绝禁训/禁生产标志翻转，旧记录按原版审计。CI-07/12/13，CA-07/08 | 职责「存储准入」 | R：写入约束及读回门禁 | 已定稿 |
| L3-D15 | 整体验证使用独立根检查回执；判定从真实 check_refs 派生。CI-12，CA-06 | 职责「检查、实际消费与 L3 证据」 | R+C：执行/未执行分支，根工件与检查绑定 | 已定稿 |
| L3-D18 | 证据型引用须可读、验摘要、对身份和版本；审计句柄另行授权。CI-08/12，CA-06/08 | 职责「工件信封与引用」「检查、实际消费与 L3 证据」 | R：统一证据解析和跨任务拒绝 | 已定稿 |
| L3-D19 | 独立语义探针覆盖局检反馈及旁路。CI-05/12/13，CA-05/06 | 角色「结构防御与扫描」 | —：结构覆盖与语义探针分别取证 | 已定稿 |
| L3-D21 | Runtime 提供冻结行为凭证，L3 领取核对绑定及现行适用性。CI-08/12，CA-06 | 职责「Primitive 选择与冻结行为」 | R：默认核证后领取，失效时经原门禁重验 | 已定稿 |
| L3-D22 | 领取、候选、组合、交付消费继承最窄权限及来源限制。CI-12/13，CA-05/06/07 | 职责「来源信封与消费门禁」 | R+C：证据型记录要求继承信封，重核版本与权限 | 已定稿 |
| NE:D-06 | 全字段、manifest、L3 输出纳入规范化扫描；NOT_RUN 禁止消费。CI-05/07/13，CA-05/07/08 | 角色「结构防御与扫描」 | R：任务与全局标记合并，按输出实际内容重查 | 已定稿 |

## 待用户/GPT 确认清单

**R-D06 · 原子性裁决权、四项证据充分性及冲突处理（CI-02/08，CA-01/03/06）。** 原规则见 `CORE_INVARIANTS.md::CI-02`「L1 自主判断原子性、拆分粒度、节点契约、义务归属及依赖」，及职责表原 `children[].atomicity` 对「可信评估」的引用。角色模型的原始决定、独立评估与工单接纳需分别保留。

| 选项 | 影响 |
|---|---|
| A（推荐）：独立登记方逐项产生 PASS/FAIL/UNKNOWN 证据，Runtime 核四项齐全、一致且可读才给当前原子凭证，L1 仍提交真实决定。 | 统一直入和子工单的证据充分性判断，防止非空文本、部分评估或矛盾信号取得原子凭证；需批准评估者与 L1 的裁决边界，证据不全时相应入口挂起或诚实结算，不强造拆分。 |
| B：L1 有权作最终语义判断，独立方核准依据和反证，Runtime 只执行已批准的证据底线与准入门禁。 | 保留更宽的粒度裁量；须额外批准由谁裁决相互冲突的评估、哪些入口可继续，确保缺证和非独立评估仍不能代替现行门槛。 |

推荐 A，因为它把可复查的凭证充分性同原始语义选择分开，四项条件可做成有限探针。批准范围限于评估者资格、四项充分性、冲突处理和所影响的原子凭证路径；A5 的 L1-D03 原子性撤回及重新分解仍按其本单边界。历史图、旧判定、冻结工件及原许可保留。批准前保持现有可信证据门禁，新增裁决政策暂停；B 阶段仅登记且独立审查应在实现前固定 T1、T8 的正反控制及替代分解入口，并按原 CA-03/06 验证出处、错版和缺证拒绝。恢复须取得上述明确批准，记录原话/日期/范围/版本并独立复验；本轮无该路径通过声明。

**合并去重。** 以受影响的核心规则、实际改变的责任/信息边界和具体批准范围为键，重合时合并条目并保留原问题编号、历次状态和出处。A2 的 RR:D-03、R-D03、L3-D14 和 A3 的 L2-D18、L0-D05、L3-D06、L3-D07 均原样引用。R-D06 的裁决边界与这七个编号的批准范围不同。L1-D13 定稿的是可信证据入口；如以后同一审批同时覆盖 R-D06 与 A5 的 L1-D03，仍须分别列原编号及确切获准范围。

## 与 A5/A6 的边界交接

| 后续工单 | A4 给定的证据与权限面 | 留待后续定稿 |
|---|---|---|
| A5 分解修订 | L1-D09 原 L2 提案、适配、回执及图差异绑定；L1-D12/13/15/16 工件、可信入口、独立检查和来源；R-D06 的裁决建议保持待确认。A3 的 L2-D18/L3-D07 选择和组合范围仍待确认。 | R-D04/05、L1-D02/03/08/10/14 的分解/直入入口、局部接纳和 intent 生命周期、替换与撤回、必要结构边及 OR 替代。A4 的审计记录不授权修改拓扑。 |
| A6 训练数据 | NE:D-06 扫描、隔离/消费阻断；L1-D16、L3-D13/22 与 L0-D08 的来源/许可/污染/禁训和存储边界；L2-D07/L3-D15 的证据资格及 R-D14 的真实消费口径。 | NE:D-01/02/03/04/05/07/08/09/10/11/12/13/15 的监督、标签、导出行/消费和对账、来源分组、分发形状与验证。NE:D-10 的行字段与读回对账必须承接本单继承信封。正式生产、训练、导出仍关闭；CA-10 排除在本轮。 |

## 逐项证据与 B 阶段登记

证据索引中 RR、R、L1、L2、L0、L3、NE 分别对应 `TEST_AUDIT_recursive_runtime_20261231.md`、`TEST_AUDIT_role_schema_20261231.md`、`TEST_AUDIT_l1_decomposer_20261231.md`、`TEST_AUDIT_l2_reasoner_20261231.md`、`TEST_AUDIT_l0_recovery_20261231.md`、`TEST_AUDIT_l3_composition_20261231.md`、`TEST_AUDIT_node_export_20261231.md`。按原编号查各报告设计问题表，L3 在 §5，其余在 §6；现实现另以表内符号与原文定位。L3-D22 原审计引用「CA-13」；`CORE_ACCEPTANCE.md::硬门槛与可计算指标` 的 CA 编号止于 CA-10，该行继承原则按 CI-13，消费和权限门禁按 CA-05/06/07 核。B 登记包含已观察的差距、已具备的局部控制及独立证据缺口，历史审计结果仍保留。

| 编号 | 现实现定位与原文 | B 阶段登记 |
|---|---|---|
| RR:D-10 | `data_factory/recursive_runtime.py::RecursiveRuntime._recover` 初步直接赋 `available = ["project_artifact"]`，之后才按 `grant.resource in node.scope.reads` 过滤部分工具。 | 投影前编译完整阶段/资源/事实 grant 权限，执行重查。 |
| RR:D-11 | `data_factory/recursive_runtime.py::RecursiveRuntime._check_behavior` 用 `selected is not None and used != set(selected)`，对版本仅 `not binding.get("provider_revision")`。 | 保留同集检查，新增 provider 身份、revision 与准入快照精确绑定。 |
| RR:D-16 | `data_factory/recursive_runtime.py::RecursiveRuntime._check_behavior` 已有 `report["gates"]["enter_behavior"]` 与 `not report["effective_view"]` 拦截。 | 对照现有 gate，核所有可投入 L3/关闭的入口都有可读冻结报告及独立门禁；完整入口覆盖未证实。 |
| RR:D-17 | `data_factory/recursive_runtime.py::RecursiveRuntime._insert_event` 只插 `recursive_events` 事件及 payload，未给出设计所需字段/资源维度快照。 | 权限决策快照、分母和独立 T5/T8 探针。 |
| R-D06 | `data_factory/role_schema.py::l1_child_evidence_key` 计算 `digest([graph.task_id, parent_id or graph.root_id, graph.revision, label, split])`；`RecursiveRuntime._assess` 返回 `self.assess_parts(graph, node, specs)`。 | **待确认，仅登记**。候选绑定已有基础，评估者凭证、四项可信结论和冲突规则缺证。 |
| R-D14 | `data_factory/l2_reasoner.py::_validate_output` 只比对 `visible["dependencies"][port] != ref`。 | 保留声明并核对可信轨迹、端口和版本，语义实际使用由独立检查另证。 |
| L1-D01 | `data_factory/l1_decomposer.py::L1Decomposer.submit` 拒绝分支注释 `Keep its fingerprint only`。 | 建立隔离可查提案/脱敏工件、可合法保留的级别及 CA-08 缺证分母。 |
| L1-D09 | `data_factory/l1_decomposer.py::L1Decomposer.apply_local` 检查 `intent["status"] != "PROPOSED"`，后续使用入参 proposal。 | 等值核原件和适配，关联图差异及接纳事件，避免 L1 伪轮次。 |
| L1-D11 | `data_factory/l1_decomposer.py::L1Decomposer.submit` 在事务之前抛 `"expected revision must be a positive integer"`。 | 入口审计和绑定拒绝分流，查明应持久拒绝的参数错误。 |
| L1-D12 | `data_factory/l1_decomposer.py::L1Decomposer._apply` 生成 `"l1-decomp:" + digest([self.run_id, invocation_id])`。 | 工件 Store 物化、接纳及 validator 的可读引用与摘要。 |
| L1-D13 | `data_factory/l1_decomposer.py::_child` 使用 `Atomicity(*(item is not None for item in evidence), rationale)`。 | 当前写入入口须验证可信凭证；不启用 R-D06 待确认裁决。 |
| L1-D15 | `data_factory/l1_decomposer.py::_acceptance` 调用 `_text(raw["method"], "acceptance method")`。 | 形状检查有基础，实际方法在独立检查边界取证，可执行性未证实。 |
| L1-D16 | `data_factory/l1_decomposer.py::L1Decomposer.record_feedback` 写 `INSERT INTO l1_decomp_feedback VALUES (?, ?, ?, ?, ?, ?)`。 | 反馈和提案/事件绑继承凭证，导出核对。 |
| L2-D07 | `data_factory/l2_reasoner.py::_checked_results` 对结果只用 `_string(result["evidence_ref"])`；`RecursiveRuntime._verify_checks` 在完成前读 PASS 证据。 | 所有进入有效验证链的判定统一核证；缺证、错键/跨任务及虚报 FAIL 的反例。 |
| L2-D10 | `data_factory/l2_reasoner.py::L2Reasoner._projection` 用 `checks or ["l2_structure"]`，`_feedback` 输出 `{"ref": ref, "checks": feedback["checks"]}`。 | 按版本及模式编译闭合投影/反馈，禁用虚构业务检查。 |
| L2-D11 | `data_factory/l2_reasoner.py::L2Reasoner._validate_primitives` 从 `(task_id, node_id, node_version)` 取候选。 | 增加候选授权快照、刷新/失效及选择分支重验。 |
| L2-D12 | `data_factory/l2_reasoner.py::_artifact_ref` 为 `"l2:" + digest([kind, payload])`；`L2Reasoner._event` 仅写 `run_id,task_id,node_id,event,reason,ref`。 | 当前版采用可信工件信封、完整事件绑定；保留旧解析。 |
| L2-D16 | `data_factory/l2_reasoner.py::L2Reasoner.submit` 事务前规范化 task/node，拒绝事件为 `"SUBMISSION_REJECTED", str(error)`。 | 区分不可绑定入口与真实 invocation/work，脱敏保留并对账。 |
| L2-D19 | `data_factory/l2_reasoner.py::_local_text` 依赖已知外部材料和字符串匹配，原审计 L2-D19 指出固定子串阈值。 | 独立标记及语义旁路探针；结构启发式结果不签发语义验收。 |
| L0-D01 | `data_factory/l0_recovery.py::L0Recovery._validate_response` 接收 `facts, source_refs, source_metadata` 并分别规范化；观察值比较在 `role_schema.py::l0_answer`。 | 在受理边界收口实际来源、权限和观察校验，覆盖直接调用。 |
| L0-D08 | `data_factory/l0_recovery.py::L0Recovery._inherit_source_metadata` 按 `step["source_refs"]` 匹配并添加 license/permissions。 | 权威源/许可/污染信封、缺权和冲突关闭，不接受自行附会的 metadata。 |
| L0-D11 | `data_factory/recursive_runtime.py::RecursiveRuntime._recover` 将 `grant.authority_ref` 传给 `record_authorized_tool_result`，结果源仅 `self.store.read(ref)`。 | 登记步骤真实授权判定、任务事实/读范围、查询及源摘要绑定。 |
| L0-D17 | `data_factory/recursive_runtime.py::RecursiveRuntime.respond` 有 `set(facts) != {request["requested_fact"]}`；`l0_recovery.py::L0Recovery._validate_response` 只做 `_normalise_facts(facts)` 等检查。 | 所有唤醒路径统一动态键、可信值等值和已绑定事实证据。 |
| L3-D03 | `data_factory/l3_composition.py::L3Composition.submit_implementation` 接受 `local_passed = implementation.get("local_passed")` 及 `_refs` 解析的补丁/制品。 | 在真实候选接纳前读取基础制品、补丁、结果、独立局检与输出绑定。 |
| L3-D15 | `data_factory/l3_composition.py::L3Composition._create_order_in_tx` 用 `global_verification["passed"]` 与 `bool(global_verification["check_refs"])` 派生 `global_passed`。 | 接收独立执行回执，核实际根产物与检查集，区分缺证与反证。 |
| L3-D21 | `data_factory/l3_composition.py::L3Composition._claim_in_tx` 只先做 `behavior_ref = _identifier("behavior_ref", behavior_ref)` 与 `type(behavior_verified) is not bool` 等检查。 | L3 核现行行为 bundle、冻结报告、授权工单与独立证据；过期重新过原门禁。 |
| L3-D22 | `data_factory/l3_composition.py::l3_comp_work` 记录 `authority_ref`，`L3Composition._claim_in_tx` 将入参授权的 `authorization.authority_ref` 持久化。 | 领取、提交、组合、交付与消费各自核来源/许可/污染及继承的有效权限。 |
| L3-D10 | `data_factory/l3_composition.py::public_failure_observation` 仅取已过滤的 `return {"observed": observed}`；`read_l2_failure` 参与失败回流。 | 按闭合诊断分支和句柄最小披露，单独存私有证据。 |
| L3-D11 | `data_factory/l3_composition.py::L3Composition._log_event` 写 `l3_comp_events(run_id,task_id,node_id,event,detail,created_at)`；`submit_implementation` 的 `"implementation requires patch_refs or artifact_refs"` 直接抛错。 | 补绑定拒绝事件、隔离入口审计与 append-only 存储验证。 |
| L3-D13 | `data_factory/l3_composition.py::l3_comp_work/l3_comp_flows/l3_comp_orders` 已有 `training_eligible INTEGER NOT NULL DEFAULT 0 CHECK(training_eligible=0)` 及生产对应检查，`_work_dict` 将返回字典置 false。 | 保留既有检查，复核其他持久入口、回放/旧读回和正式导出门禁；跨入口一致性未证实。 |
| L3-D18 | `data_factory/l3_composition.py::_normalize_artifact` 以 `_identifier` 接受 `artifact_ref`，`_verified_artifact_conflict` 主要比对登记字符串。 | 引用分类、ACL、摘要、版本和跨任务失败的统一解析验证。 |
| L3-D19 | `data_factory/l3_composition.py::contains_private_failure_value` 用 `("expected", "oracle", "sealed")` 匹配私有键。 | 增加已知标记防御和独立语义旁路复核，连同重试和导出对账。 |
| NE:D-06 | `data_factory/node_export.py::leak_scan` 用 `text = canonical(scrubbed)` 匹配原 token，默认 `skip_output_layers = ("L3",)`；`export_node_views` 无标记时返回 `"NOT_RUN"`。 | 全发布内容解码与规范化扫描、关联 manifest 与策略、消费 fail-closed，含引号/换行、任务和全局标记正反控。 |

## 验收与未验证范围

对照 `CORE_ACCEPTANCE.md::四路对账`「已接受和被拒绝的提案均可查」「比较完整证据而非同名 ID」。本单核对设计到 A1 的 33 条映射、既有 A2/A3 待确认项目和代码登记；批准、真实调用、状态/权限反例、存储强制、逐行回放及独立验收证据均需后续执行。CI-02/03/05/06/07/08/09/12/13/14 与 CA-01/03/04/05/06/07/08/09 的受影响范围按结案表。独立 CA-05/06 结构及语义探针、CA-07 消费、CA-08 四路完整对账和 CA-09 独立反例均未在本单验证。R-D06 待确认路径及其他尚未独立验证的受影响生产路径保持暂停。

**对 BIR/BCS 机制的改动**：无。BIR v0.2、BCS v0.1、Primitive v0.2、Validator、安装准入和覆盖口径沿 `TASK_QUEUE_PRODUCTION_BOUNDARY.md`「冻结 BIR/BCS/Primitive」约束。新增设计只指明现有入口、门禁和引用所需证据。测试文件改动、跳过及断言放宽清单均为空；未运行全量双模、D1/D2 或冻结执行审计。本单零真实教师调用，禁训/禁生产/正式导出边界保持关闭。

## 完成核对

- 总计 33 条，已定稿 32 条，待确认 1 条；待用户/GPT 确认清单共 1 条（R-D06）。
- 改动文件为 `docs/research/CORE02_ROLE_CONTRACT.md`、`docs/research/SCHEMA_RESPONSIBILITY.md` 和本报告 `reports/data_factory/A4_EVIDENCE_PERMISSION_20270101.md`。使用本会话执行，未从本会话切换模型档位。未暂存、提交或推送。
- 编号覆盖自检：结案表及 B 登记各 33 个唯一编号，与 A1 的 A4 归属完全相同，A1 机制标记逐项一致；落点章节均存在，A2/A3 待确认编号保留。
