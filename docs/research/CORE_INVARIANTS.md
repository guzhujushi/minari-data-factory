# Minari 核心设计不变量

CORE-01 · 2026-12-30 · 仓库证据基线 `a4f2232`

设计依据为 [v0.9.1](archive/MINARI_PROPOSAL_v0.9.1.md)、[v0.10.0](MINARI_PROPOSAL.md)、[队列 P0 v0.2](TASK_QUEUE_PRODUCTION_BOUNDARY.md)、[模型与训练](MODEL_AND_TRAINING.md)、[Runtime](RUNTIME_ARCHITECTURE.md)，以及[模型选型](MODEL_SELECTION_AND_RESIDENCY.md)和[部署优化](DEPLOYMENT_OPTIMIZATION.md)的 2026-12-30 决策记录。验收见 [CORE_ACCEPTANCE.md](CORE_ACCEPTANCE.md)，历史及试跑证据见 [CORE_AUDIT_20261230.md](../../reports/data_factory/CORE_AUDIT_20261230.md)。

**状态口径。** 未实现表示当前没有找到达到目标的执行路径。部分表示有部件或子条件证据，整体未验证。实验性表示有隔离实跑或可运行研究路径，整体未通过独立验收。已验证需要在声明的范围内通过相应独立门槛。组件、业务测试和整题 PASS 可分别记录。P0 约束数据生产语义，研究与部署项约束设计方向及对应阶段的声明。部署优化保持原阶段边界。代码位置为当前证据入口，引用的符号或字段用于定位。

| 编号 | 设计语义 | 禁止的替代实现 | 代码位置 | 验收证据 | 实现状态 |
|---|---|---|---|---|---|
| CI-01 | 独立专业化模型是核心研究目标。L0–L3 有各自职责、监督和可独立替换的模型；按职责比较容量、精度、生成机制及设备。共享基座用于消融；统一的获准教师可为多角色示范。 | 以同一学生 checkpoint 加角色 prompt 当作独立专业化部署，或以教师角色名充当独立模型身份。 | `data_factory/rd09_trial.py::SchoolNodeClient.call` 的 `served_model`；`TrialRunner._call_l1` 使用 `self.teacher.call`。 | CA-10 独立模型身份、角色训练记录、预算匹配的共享/直接对照及真实资源曲线。 | 未实现。已见同一学校教师的角色调用，独立学生与异构实测缺证。 |
| CI-02 | L1 自主判断原子性、拆分粒度、节点契约、义务归属及依赖。可重新领取非原子节点并按反馈修订；合法局部契约可直入。队列 P0 §2.1。 | 请求或预检指定唯一业务节点集合、固定业务角色拓扑或每端口一个叶；合法的不同拆分被形状规则拒绝；为原子题强造节点。 | `data_factory/l1_decomposer.py::L1Decomposer.submit` 的 `proposal`；`data_factory/rd09_trial.py::_guide_root/_guide_recursive/_precheck_root/_precheck_analysis` 的 `required_children/required_outputs`。 | CA-01、02、03、08，原子直入、不同任务语义导致不同图、反馈触发真实版本修订、原始提案决定图。 | 部分。提交、义务校验、版本修订有证据，现行 runner 限制业务拓扑。 |
| CI-03 | L2 围绕单节点显式状态局部推理、逐步消除黑盒；证据充分时关闭，发现还需分解时提出子节点，契约变化经 L1 确认。v0.9.1 §5.1–5.2，P0 §2.1。 | 预先由 L1 或脚本造齐所有叶，再让 L2 只填绑定/计划；把再采样、增轮或计划文字当新增业务节点。 | `data_factory/l2_reasoner.py::project/submit`；`data_factory/rd09_trial.py::_ensure_decomposition/_call_l2_once` 及 `L2_RESPONSE_SCHEMA` 的 `local_plan`。 | CA-02、03、04；L2 自主提出更深工作，从原始响应到独立子工单可追溯。 | 部分。局部绑定、计划和缺口实跑；自主再分解执行链未证实。 |
| CI-04 | 调度按可执行状态、依赖、权限、反馈及预算选行动；可直入、跳层、挂起、反馈回流、提前停止。v0.10.0 §3.5、§6。 | 同形工单始终通过固定角色/节点序列；仅在固定阶段内检查 READY 并宣称全程动态；缺证仍推进。 | `data_factory/node_queue.py::NodeQueue.claim`；`data_factory/rd09_trial.py::TrialRunner.run_task` 先 `_ensure_decomposition`，后按 `code` 端口分流。 | CA-01、04、05，合法跳过、依赖阻塞、兄弟并进、角色重入与状态反事实。 | 部分。叶内真实就绪和等待有证据，根入口、分解路径和角色选择受 runner 流程约束。 |
| CI-05 | 局部投影仅给当前责任节点及必要祖先义务、可信就绪依赖、合法可见上下文；缺口绑定任务/节点/工单/版本，先工件，再授权工具，再必要澄清，答复精确向下恢复。 | 全局上下文、兄弟答案、隐藏参考或独立 oracle 通过请求、诊断、重试或导出进入模型；错版响应唤醒节点；固定题目门卡冒充模型自主缺口判断。 | `data_factory/l2_reasoner.py::_projection` 的 `ancestor_obligations/dependencies/feedback`；`data_factory/l0_recovery.py::request_gap/_validate_response`；`TrialRunner._resolve_pending_l0`。 | CA-04、05、08；实际发送请求、带差异的权限/缺失对照、错版/串单拒绝，且合法兄弟继续。 | 实验性。局部投影和项目工件唤醒有实跑，真实工具/用户链和全链路隔离未验证。 |
| CI-06 | 独立检查的真实失败或新事实触发同节点再推、修订或有界停止；有效单轮可关闭。候选、尝试、轮次、图修订分开。 | 固定两轮、同输入多采样、预写反馈或将事后结果作为历史输入来充当多轮推理。 | `data_factory/node_rounds.py::NodeRounds`；`TrialRunner._l2_with_projection`；`data_factory/l3_composition.py::submit_implementation`。 | CA-04、05、08；实际失败证据、前轮引用、输入变化、新决定和修复或真实停止。 | 实验性。RD-09 实际 L2 后轮和 EXP-10 实际 L3 回流有证据；模型触发结构修订的闭环缺证。 |
| CI-07 | 每个角色有独立监督目标及历史可见条件，身份、工件、标签和来源可追溯；候选和负例按本层证据判定，切分保持同源组隔离。 | 事后切割整题当节点监督；以根 PASS 或导出行数追认有效角色标签；将诊断、禁训或模板拓扑监督送入训练。 | `data_factory/node_export.py::_l1_rows/_l2_rows/_l3_rows/_l0_rows/_finalize_row` 的 `positive_candidate`，`NodeTrainingConsumer`。 | CA-07、08、10；隔离导出与参考消费者逐行重放，区分角色数据有效性与实际训练结果。 | 实验性。RD-10 有隔离 46 行与参考消费；自主拓扑监督、完整覆盖及学生训练缺证。 |
| CI-08 | BIR、BCS、Primitive 承载显式行为、契约、状态和可组合知识，保留 UNKNOWN、合法 Typed Hole、候选选择与准入证据；运行控制状态独立表达。v0.9.1 §5.6、§8–9，v0.10.0 §4。 | 用文本计划/绑定或队列 DONE 冒充已验证 BIR/BCS；模型自报 PASS；将缺证候选当已准入 Primitive；改冻结格式迁就 runner。 | `data_factory/layered_harness.py::_workspace_plan_schema/_primitive_projection_schema`；`data_factory/l2_reasoner.py::_validate_primitives`；`rd09_trial.py::L2_RESPONSE_SCHEMA`。 | CA-06，冻结协议一致性、真实语义工件/版本与校验证据、允许和拒绝的 Primitive 对照。 | 部分。已有冻结协议及候选边界；试跑主要为绑定/局部计划，逐节点语义闭环缺证。 |
| CI-09 | 异步逻辑队列持久化 Task/Node/Work Item/Invocation/Candidate/Request/Revision 及端口依赖，精确失效、恢复、过期拒绝和重放去重。单 Worker 可满足逻辑并发。 | 角色名、调用 attempt 或父工单 DONE 当业务节点或依赖就绪；重启换身份或重复提交；节点版本变化后消费旧证据。 | `data_factory/node_graph.py::dependencies_ready/revise`；`data_factory/node_queue.py::claim`；`node_queue_work.work_item_id`。 | CA-03、05、08；重启时 WAITING 与 READY 并存，精确恢复、失效传播、重复消息和在途重结算。 | 部分。队列、真实 ID 和依赖工作可查；完整重启/在途/消费链未独立验证。 |
| CI-10 | 条件计算根据节点状态、风险、证据和预算追加计算或终止；子任务继承全局剩余预算。后续部署比较可调质量/速度、自适应分配与轻重 L2；预算变化保留同一验证标准。 | 固定每题角色/轮数或事后估算冒充条件计算；分解重置预算；预算不足时把 UNKNOWN 降格为 PASS。 | `data_factory/node_rounds.py::RoundBudget`；`rd09_trial.py::SchoolNodeClient._reserve`；`data_factory/expansion_trial.py::plan_task_allocation`。 | CA-04、05、10；调用、token、轮数、深度上限与耗尽终态；部署阶段用同风险/权限和门禁比较策略成本。 | 部分。有隔离预算与配额；状态驱动资源策略及用户模式无实测。 |
| CI-11 | Runtime 负责语义工单、权限、工件与调度；引擎负责模型能力、生命周期及架构专属状态，支持 AR/扩散等适配、明确可选能力和不兼容缓存边界。模型选型 §5.1。 | 将单一 HTTP 教师接口当作完整异构引擎；强制扩散走 AR KV/流式语义；跨不兼容模型复用内部状态。 | `data_factory/rd09_trial.py::SchoolNodeClient.call` 及 `TrialRunner.__init__` 的教师注入，可作为当前对照入口。 | CA-10，跨候选同工单协议回放、能力缺失/状态不兼容拒绝、可替换检查点和性能实测。 | 未实现。未见职责完整的 Model Manager 与异构引擎实现证据。 |
| CI-12 | 有界 L3 实现/FIM 或确定性 lowering 按已验证行为和授权执行；端口、版本、读写冲突经显式组合与根级验收。目标、证据、责任、产物四项守恒；L0 据验证工件真实交付。 | 给 L3 根任务重做；组合重生成整题；让公开检查替代独立局部/根级检查；交付润色重写已验证代码。 | `data_factory/l3_composition.py::claim_implementation/submit_implementation/create_composition_order`；`TrialRunner._finalize_root_and_compose`；`lw_d_role_worker.py::finish`。 | CA-03、04、06；授权局部实现，冲突和失败定位、验证工件到交付身份守恒，保留部分/UNKNOWN。 | 实验性。隔离局检、oracle 及组合有例；多实现节点组合与真实交付链未证实。 |
| CI-13 | 安全、来源、授权和准入全程继承；独立评估、语言无关语义和来源可审计的跨语言对照支撑可证伪研究。v0.9.1 §8、§12–13，v0.10.0 §2、§9。 | 以多语言题数宣称迁移，以结构或诊断放行追认严验，把独立用例泄给模型、用禁训或保留集生成训练监督。 | `data_factory/expansion_trial.py::ToolchainRegistry/_public_check_evidence`；`node_export.py::leak_scan/verify_evidence`；`scorer.py::features`。 | CA-06、07、08、10；独立复核、源组切分、权限与污染反例、配对跨语言及预算匹配消融。 | 部分。有五语言隔离验收和导出筛查；迁移、完整来源/权限和独立设计门槛未验证。 |
| CI-14 | 增量工作按显式依赖使受影响后继失效；未受影响的合法工件可复用。学习型 Primitive 增长须独立准入，热/冷存储、原生缓存、预取、计算与 I/O 重叠的收益另测。v0.10.0 H4/H5/H12，部署优化 §3–6。 | 以结果缓存替代可核验状态、在证据或权限变动后命中、全量无条件重算却声称增量收益、自动批准候选。 | `data_factory/node_graph.py::revise` 的 `invalidate`；`data_factory/node_queue.py::revise_graph`；`behavior_proto/primitive.py`。 | CA-05、06、10；修订前后失效范围和合法复用、候选未授权拒绝，同正确性下实测成本。 | 部分。版本失效与冻结库已有基础；试跑增量收益及部署优化未验证。 |


## 2027-01-01 裁决登记（修复单①）

18:38 用户转达 GPT 裁决。P-01 单列，其余 11 项采用 A 方案。以下归属依修复序列；现行验收门槛及正式门禁继续生效。状态针对本次裁决的实现范围。 设计原文见 [角色契约](CORE02_ROLE_CONTRACT.md)。本节更新对应条目的待确认状态，独立验收沿用原门槛。

| 裁决 | 用户原话 | 审批来源 | 实施归属 | CI / CA | 实现状态 |
|---|---|---|---|---|---|
| P-01 | Runtime 管版本，独立验证者依当前图/义务覆盖/依赖/实际验证结果生成新版本凭证，未受影响工件复用，仅父契约/原始需求/全局约束变更才重调 L1，禁止改绑旧凭证，优先修 f03。 | 用户 2027-01-01 批准、GPT 裁决转达 | ① | CI-02/03/04/06/08/09/14 · CA-03/04/05/06/08 | 部分 |
| RR:D-03 | 新增版本绑定 initial_facts（项目缓存+合法已验证事实，最小权限/来源追踪/版本检查）。 | 用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | CI-05 · CA-05 | 未实现 |
| R-D03 | 唯一依赖 Runtime 展开，歧义模型表达 duty/purpose，同一依赖可服务多义务，零覆盖留缺口/拒接纳，禁默认取首项。 | 用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | CI-02/08 · CA-03 | 未实现 |
| L3-D14 | 可信根快照原始义务 ID 跨节点聚合，保留 AND/OR，严格 PASS/FAIL/UNKNOWN，禁文本首匹配。 | 用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | CI-12 · CA-03/06/08 | 未实现 |
| L2-D18 | 唯一有效候选确定性选择，多候选责任模型/批准策略选择，未选保留不标错误，评分不覆盖硬门禁。 | 用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | CI-02/03 · CA-02/04/06 | 未实现 |
| L0-D05 | 旧请求不直接唤醒新版本，经影响核验+权限复查+重绑定后复用事实。 | 用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | CI-05/09/14 · CA-05 | 未实现 |
| L3-D06 | 按可信归因分派 L3/L2/L1/L0/Runtime，无法归因进独立诊断不默认 L1，AI Review 推测≠验证事实。 | 用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | CI-06/12 · CA-04/08 | 未实现 |
| L3-D07 | 组合只收实际贡献+真实依赖闭包，合法共享须证据授权，拒写写冲突/越权/版本错误，未选 OR 不承担产物义务。 | 用户 2027-01-01 批准、GPT 裁决转达 | ②（组合门禁）、⑤（完整裁决） | CI-05/12 · CA-06 | 未实现 |
| R-D06 | 模型提原子性/分解，独立评估供证据，Runtime 签发凭证，确定性验证优先，缺证 UNKNOWN/取证/继续推理不强造拆分。 | 用户 2027-01-01 批准、GPT 裁决转达 | ①（入口衔接）、⑤（完整裁决） | CI-02/08/13 · CA-01/03/06 | 部分 |
| L1-D03 | 新证据可推翻原子性，独立复核+获准策略撤回凭证重分解，保留历史与未受影响工件，可预批准自动撤回。 | 用户 2027-01-01 批准、GPT 裁决转达 | ①（入口衔接）、⑤（完整裁决） | CI-02/03/09 · CA-03/04/05 | 部分 |
| NE:D-01 | 分离 isolated_preview/formal_training，授权审查者读 review_only，禁训不进正式消费者，修篡改 outcome 漏洞。 | 用户 2027-01-01 批准、GPT 裁决转达 | ④（篡改及隔离缺陷）、⑤（完整裁决） | CI-07/13 · CA-07 | 未实现 |
| NE:D-13 | 内部独立 validation/test 按血缘隔离，外部 benchmark 只补充，冲突组隔离，已训题族不得转测试集。 | 用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | CI-07/13 · CA-07/10 | 未实现 |
