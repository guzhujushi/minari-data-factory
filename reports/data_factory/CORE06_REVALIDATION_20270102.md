# CORE-06 独立复验报告（CA-01..CA-09）

2027-01-02 · 独立验收者（DeepSeek）· 基线 `3bc5a75` + main 工作树修复单①②③④⑤未提交改动
只验收，不修复、不改实现、不改测试断言、不暂存/提交、零真实教师调用、零真实模型调用、不读 `.env`/密钥、未切代理节点、未跑全量双模。
`training_eligible=false`、`production_enabled=false`、`formal_export=false` 全程保持。

## 结论先行

**总判定：不通过。** 按 `docs/research/CORE_ACCEPTANCE.md` CA-01..CA-09 原标准（CA-10 不在本轮），逐项结论为：**通过 5、不通过 4、未证实 0，共 9 项**。通过项均限定在“离线受守卫入口 + 审查者独立脚本教师/独立 Store”的声明范围，不签发真实教师、正式训练消费或生产部署结论。

**先列缺口（阻断项）：**

1. **CA-01 / CA-04 / CA-05：T5 授权项目事实恢复路径实际失败。** `t5_fact_branch` 中 `missing` 分支持有已审阅、已授权的项目缓存事实 `local_context=41`，L0 查找到事实并唤醒 L2 后，`RecursiveRuntime._reason` 无条件再次把 `_initial_facts()` 传入第二轮 `L2Reasoner.project`；`L2Reasoner._projection` 以 `initial_facts are allowed only on the first L2 round` 拒绝，任务终态为 `UNKNOWN`（不是 WAITING→恢复→VERIFIED）。该反证同时影响 RR:D-03 的“版本绑定 initial_facts”落地完整性。
2. **CA-07：角色监督行与同源血缘分组未达到原标准。** 受守卫路径只产出 `minari.recursive-audit-row/1` 隔离审计行（`validate_node_row` 明确返回 `guarded_audit_not_training_row`），没有把 L0/L1/L2/L3 保留行按角色监督条件送入正式训练视图；`group_id_for(root_task_id)` 只按 root_task_id 分组，不接收来源/题族，生产级 `LineageIndex` 仍由调用者自带。NE:D-13 的跨来源登记/历史用途台账仍未实现，按裁决属于“边界内不可关闭”。
3. **裁决/机制边界缺口（不改变总判定，但禁止写成全面关闭）：** L3-D14/L3-D07 的 OR 根经守卫入口无法表达（`Obligation` 构造期要求 OR 至少已有两个 children，根初始图无 children；组件级手工图可验证精确 ID/未选 OR 排除）；R-D06 的独立全真评估不能给非原子根签发新凭证；P-01 的 OR 根回执未在守卫入口实跑；L1-D03 只有显式预批准+REFUTED 组件链，真实独立复核/策略部署未证实；G-04/G-05/G-12 的 live FIM、正式 AI Review/G4 与真实执行仍转 D5。

**通过项也附限制：** CA-02 只覆盖离线图结构/语义；CA-03 覆盖离线配对 L1/L2 干预与原始提案到图节点的 provenance；CA-06 覆盖离线 BIR/BCS/Primitive/Typed Hole/组合门禁与冻结校验，不覆盖正式 G4 准入；CA-08 覆盖 52 个受守卫离线任务的导出/读回与 3 个多角色任务四路对账，不覆盖真实模型/真实外部消费者；CA-09 只证明审查侧四类变异被指定门禁拦截与合法对照通过，不代表实现安全或 P0 通过。

| 门槛 | 判定 | 核心依据（原始工件均在 `reports/data_factory/runs/core06-20270102/`） | 受影响 CI |
|---|---|---|---|
| CA-01 入口与终态 | **不通过** | L2/L1/L3 直入、L0 lookup/stop、FAIL/UNKNOWN/INTERRUPTED/预算/无进展均实跑；但 `t5_fact_branch` 的授权项目事实分支以 `initial_facts are allowed only on the first L2 round` 拒绝并落 UNKNOWN，`rd06_direct_assessment_nonatomic` 独立全真评估仍无 `ATOMICITY_CREDENTIAL`。 | CI-02/03/04/05/06 |
| CA-02 形状与语义 | **通过（离线范围）** | 35 个成功图、12 种形状、最大形状频率 45.71%，节点/深度/边方差 2.421/0.705/1.050；52 个全部尝试 12 种形状、最大频率 55.77%；T1–T4 预注册 10/10 语义性质命中，含 T2 改写同形同义务/真实端口消费 3/4、T3 深度 3 与 3 边链、T4 深度差 2 且浅支先关闭。 | CI-02/03/04 |
| CA-03 自主结构因果 | **通过（离线范围）** | L1 2/3 子与 L2 1/2 子配对干预均 VERIFIED、图差异跟随原始提案；`audit_provenance` 对 CA03 四场景、T3/T4、T6 契约修订零误差；T3/T4 有真实 L2 propose→GRAPH_REVISED；T6 反馈触发 L1 修订（revision 1→3）且健康兄弟证据保留；生产模块未见按题号/目录/端口数锁定拓扑或试点名硬编码。 | CI-02/03/04/08/09/12 |
| CA-04 动态状态与反馈 | **不通过** | 52 任务状态统计、预算反事实、T5 澄清恢复、T6 L3 回流同节点第二轮、T6 契约修订、T7 无进展均在案；但 `t5_fact_branch` 第二轮 `initial_facts` 重投影失败使授权事实恢复返回 UNKNOWN，违反状态/反馈驱动路径。 | CI-03/04/05/06/09 |
| CA-05 状态、权限和预算完整性 | **不通过** | 权限/标记隔离、越权/缺角色/排除来源零 HTTP、跨任务/错绑定/重复/过期响应拒绝、T8 重启兄弟推进、G-01 reported/estimated 计量与预算对账通过；但 T5 授权项目事实恢复缺陷使等待恢复顺序不完整，RR:D-03 第二轮通道被反证。 | CI-04/05/06/09/10/13/14 |
| CA-06 语义与独立验证 | **通过（离线范围）** | `ca06_text_and_malformed` 拒绝非结构化/畸形 BIR；`ca06_primitive_allowed` 冻结校验 `enter_behavior=PASS`、`int.absolute` provider_revision≥1，`denied` 拒绝未授权 Primitive；Typed Hole 保留 UNKNOWN；组合合法/同写区冲突/输出绑定篡改/越权写均按门禁；`scorer.py::features` 原函数级 coverage 口径独立核算 1.0/0.5 未改。 | CI-08/12/13/14 |
| CA-07 角色监督与消费 | **不通过** | 隔离消费门禁（精确摘要授权、只读读回、outcome-only 篡改、formal scope 四类拒绝、血缘冲突/缺历史/重复）通过；但受守卫行仅为审计行（明确非训练行），无受守卫角色监督训练视图，同源/题族跨运行与语言分组无生产级登记，NE:D-13 缺口未闭。 | CI-07/13 |
| CA-08 四路对账 | **通过（离线范围）** | `ca08_four_way` 三个任务（L1/L2 两分支、L2/L3 失败回流、L0 澄清恢复）16 次调用零未解释误差；全部 52 个受守卫 task 的 `export_recursive_diagnostics` + `read_guarded_export` 52/52 成功（`ca08_all_guarded.json`），readback 训练正负计数 0；原请求/原始响应/wire/调度/依赖消费/根证据/导出逐条对齐。 | CI-05/07/09/13 |
| CA-09 反例与独立复核 | **通过** | 临时源码副本四类变异（固定拓扑、随机伪造拓扑、固定状态流、全局上下文泄露）全被指定门禁拒绝，合法对照两组均通过；逐字节恢复，`workspace_restored_matches_repo=true`，仓库 88 个核心/冻结文件前后哈希一致、冻结 diff 为空。 | CI-02/03/05/07/08/09/13/14 |

## 复验对象、独立性与边界

- **真源**：`docs/research/CORE_ACCEPTANCE.md`（CA-01..CA-09、T1–T8、四路对账、必拒反例）、`docs/research/CORE_INVARIANTS.md`（CI-01..CI-14）。实现者报告（`FIX1..FIX5`、`FIX5_G_RULINGS_20270101.md`）只作线索，不作为通过依据。
- **受守卫入口**：全部业务探针走 `data_factory/recursive_production.py::ProductionRuntime.start/run/respond`（`guarded_entry=True`、`wire_version=VERSION_V2`），继承 `RecursiveRuntime.step/run`；不绕守卫、不直接调用内部 finish 伪造终态。裁决组件项（`rd03_inherited_dependency`、`l3d06_attribution_controls`、`l1d03_atomicity_withdrawal_controls`、`l3d14_opaque_obligation_and_or` 的手工 OR 图）明确标注为组件级取证。
- **零真实教师调用**：全部使用 `httpx.MockTransport`、审查者自写脚本响应、独立 `Store` 与 `configs/data_factory.json`（仅修改内存中的模型名/fixture 端点、关闭重试、限间隔 0）；未发任何真实模型/网络请求，未读 `.env`/密钥，未切代理。
- **独立样本/Store**：50 个审查者场景、52 个受守卫 task 均为本次新建，任务 ID/契约/分支文本/数值/标记与实现者探针隔离；只有结构字段名沿用冻结 `Node`/`Port`/`Obligation`/role 协议。原始工件：`reports/data_factory/runs/core06-20270102/evidence-full/<scenario>/store/index.sqlite`、`<task>-wire.json`、`*-diagnostic.jsonl`、`*-diagnostic.jsonl.rows.jsonl`、`result.json`；汇总 `evidence-full/summary.json`、`probe-full.log`。
- **复验代码与脚本**：`reports/data_factory/runs/core06-20270102/probe_core06.py`（50 场景，固定输入/显式 `require`）、`stats_core06.py`（CA-02/CA-04 重算）、`mutate_core06.py`（CA-09 临时副本变异）；本报告未改任何生产代码/测试断言。
- **基线与冻结**：`hashes_before.json` / `hashes_after.json`：HEAD `3bc5a75ca22ed33306d56786b705cdb2b527d488`，88 个核心/冻结文件哈希一致，`frozen_diff=[]`（`behavior_proto/`、`schemas/`、`configs/`、`scorer.py`、`adapters/validator.py`、`common/schema.py`、`docs/protocol-bir-bcs.md` 无差异）。

## CA-01 入口与终态 — 不通过

**原标准摘录。** “T1 的三类入口、其余任务的 READY/WAITING/FAILED/UNKNOWN 或安全终止按实际触发。原子与合法直入不强行走 L1。区分工作 DONE、业务 PASS、缺证 UNKNOWN、业务 FAIL 与基础设施中断。每项有入场、决策与验证事件。”

**独立取证方法。** 从空 Store 经 `ProductionRuntime.start/run` 分别运行：`t1_l2_direct`（原子 L2 直入）、`t1_l1_direct`（L1 返回 direct 后 L2 实现）、`t1_l3_direct`（L3 直入、独立行为证据与 local implementation check）、`t1_l0_lookup_and_stop`（L0 项目事实查找）、`t1_l0_stop`（L0 安全停止）；另取 `t6_business_fail`（独立检查持续 FAIL）、`t6_typed_hole`（缺证 UNKNOWN）、`t8_restart_interrupted_sibling`（中断）、`t7_budget_low/ enough`（预算停止/完成）、`t7_no_progress`（无进展停止）和 `t5_fact_branch`/`t5_clarify_and_resume`（缺失信息）。逐条对照 `recursive_events` 的 `ADMITTED/INVOKED/DECISION/LOCAL_CHECKED/EVIDENCE_PUBLISHED/TASK_TERMINAL`、`node_queue_events` 和 `recursive_tasks.status`，核对入口命令序列与终态。

**原始工件。** `reports/data_factory/runs/core06-20270102/evidence-full/t1_l2_direct/`、`t1_l1_direct/`、`t1_l3_direct/`、`t1_l0_lookup_and_stop/`、`t1_l0_stop/`、`t6_business_fail/`、`t6_typed_hole/`、`t8_restart_interrupted_sibling/`、`t5_fact_branch/`、`t5_clarify_and_resume/` 下各自的 `result.json`、`store/index.sqlite`、`*-wire.json`、`*-diagnostic.jsonl`；路径均位于 `reports/data_factory/runs/core06-20270102/evidence-full/`。`t5_fact_branch` 关键事件：`event=REJECTED, category=RUNTIME_REJECTION, reason="initial_facts are allowed only on the first L2 round"`，`TASK_TERMINAL.status=UNKNOWN`。

**结论与证据。** T1 三类直入均通过且未强行走 L1：L2 直入单节点、1 次 L2 调用；L1 direct 单节点、L1→L2 两次调用并记录 `DIRECT`；L3 直入单节点、1 次 L3 调用并记录 `SEMANTIC_CHECKED`/`IMPLEMENTATION_CHECKED`/`EVIDENCE_PUBLISHED`。L0 查找为 `INTERACTION_DONE`（`ROOT_RECOVERY_LOOKUP outcome=found`、`DECISION observation_ref`）；L0 stop 为 `STOPPED`。业务 FAIL（`t6_business_fail`）、缺证 UNKNOWN（`t6_typed_hole`）、中断（`t8_restart_interrupted_sibling`）、预算/无进展停止（T7）和等待（T5 澄清）均有对应入场、决策、检查与终态事件。**阻断反证**：`t5_fact_branch` 在授权项目缓存事实实际可用、独立兄弟已推进的条件下，第二轮 L2 投影被 `initial_facts are allowed only on the first L2 round` 拒绝，丢失授权事实恢复链并以 `UNKNOWN` 终止，不能判为按实际条件触发；`rd06_direct_assessment_nonatomic` 的 `ATOMICITY_ASSESSED` 后仍被 `L1 direct has no trusted atomicity evidence` 拒绝，无 `ATOMICITY_CREDENTIAL`（详见 R-D06）。因此本项不通过。

**未验证范围。** 真实教师/真实模型驱动的入口选择与终态分布；真实用户/外部工具的 L0 澄清时延与撤权；真实付费/学校端点预算；正式生产入口与训练导出（均保持关闭）。

## CA-02 形状与语义 — 通过（离线受守卫样本范围）

**原标准摘录。** “对成功建图的探针及全部尝试分别报分母。从持久业务图去除工单、角色、attempt 与仅为包装的节点，保留真实节点、父子及端口边。按图同构规范化（忽略 ID、语言与文案，保留两类边）；报告不同形状数、最大形状频率、节点数/深度/边数总体方差、每根分支深度差。设计探针 T1–T4 至少有三类结构、节点数与深度方差均 >0，且分别符合 T1–T4 的依赖和深度性质。报告语义对照命中率，分母为审查者预注册的成对性质（新增/取消依赖、局部义务、原子性）。每条必要性质必须命中，表述改写控制的义务/依赖须保持；使用边界内等价图可逐项给出证据。”

**独立取证方法。** `stats_core06.py` 读取每个独立 Store 最新 `node_graph_revisions.snapshot`，用审查者规范化函数忽略 node_id、契约文本、语言与端口文案，保留父子边和有向 producer→consumer 端口边，枚举同层兄弟顺序求最小规范化编码；分别统计成功终态（`VERIFIED`/`INTERACTION_DONE`）与全部有图尝试。语义分母为审查者预注册的 10 条性质：T1 L2/L1/L3/L0 单业务节点（4）、T2 两独立分支+真实端口聚合及改写同形保持义务/依赖（2）、T3 深度≥3+三边链+两 L2 再分解（1）、T3 删中间依赖对照（1）、T4 分支深度差≥2 且浅支先关闭（1）、本地义务/独立检查（1）。

**原始工件与数字。** `reports/data_factory/runs/core06-20270102/stats.json` 的 `ca02`；场景目录 `evidence-full/t2_two_branch/`、`t2_two_branch_rewrite/`、`t3_deep_chain/`、`t3_no_intermediate_control/`、`t4_uneven_branches/`、`t1_*` 下 `store/index.sqlite` 与 `result.json`。成功图分母 **35**、不同形状 **12**、最大形状频率 **16/35=45.71%**、节点数/最大深度/端口边数方差 **2.4212 / 0.7053 / 1.0498**；全部尝试分母 **52**、形状 **12**、最大频率 **29/52=55.77%**。T2 基准/改写均 `VERIFIED`，规范形状同为 `parents=[-1,0,0,0], dependency_edges=[[1,2],[3,2]]`，join 请求实际消费 `left_in=3,right_in=4`（改写对照为 `5/6`）；T3 深度 **3**、最长端口链 **3 边**、节点 **7**、5 条依赖边、两次 L2 propose 均早于对应 `GRAPH_REVISED`；T3 删中间依赖对照降到 2 节点/深度1/0 边；T4 浅支深度 **1**、复杂支 **3**（差2），浅支 EVIDENCE_PUBLISHED 事件 22 早于深支 L2 propose 事件 32/44。**预注册语义命中率 10/10。**

**结论。** 满足离线图结构、T1–T4 依赖/深度性质与配对改写语义；不把 `t5_fact_branch` 的恢复失败抹去（它计入全部尝试的分母 52，终态 `UNKNOWN`）。**未验证范围**：真实教师生成的结构分布、真实跨语言/跨项目长尾形状、全部 T5–T8 语义（分别归 CA-01/04/05/08）及正式生产语料。

## CA-03 自主结构因果 — 通过（离线受守卫样本范围）

**原标准摘录。** “对每个非根节点及每条业务边确认首次引入来自实际 L1/L2 结构提案，关联原始响应、允许的机械转换、接纳、版本差异以及后续领取和工件实际消费。核查提示、路由、预检和后处理，存在按题号、目录、角色、端口数或静态类目锁定唯一业务拓扑即失败。用配对任务和同一任务下两个语义合规的可替换提案做离线干预，要求预检均可受理且图差异跟随提案；T3/T4 要有真实 L2 发起再分解，T6 有反馈引发的结构或依赖修订。预先给定的外部局部契约注明来源，只作为合法直入，不能计作模型分解。”

**独立取证方法。** ① 同一 root、同一要求下 `ca03_l1_two`/`ca03_l1_three` 只改变审查脚本 L1 响应（2/3 个原子子契约）；`ca03_l2_one`/`ca03_l2_two` 只改变同一非原子父的 L2 `propose.parts`（1/2 个子契约）。② `audit_provenance` 从 `DECISION.raw_ref`（对应 `RETURNED.raw_ref`）读原始模型响应，对图版本差异中的每个新建节点比对原始 `split`/`append`/`propose.parts` 目标，记录 invocation、revision、created goals 与 raw proposed goals；错误即拒绝。③ 复核 T3/T4 的 L2 `propose`→`GRAPH_REVISED` 事件顺序、T6 的 L1 修订原始 append 响应与健康兄弟证据/版本保留。④ 对 `recursive_production.py/recursive_runtime.py/l1_decomposer.py/l2_reasoner.py/role_schema.py/task_constructor.py/l3_composition.py/root_verification.py` grep `required_children|required_outputs|required_structure|required_topology` 与试点名 `flatten|from_iterable|chain`，结果均为 0 命中。

**原始工件。** `evidence-full/ca03_l1_two/`、`ca03_l1_three/`、`ca03_l2_one/`、`ca03_l2_two/`、`t3_deep_chain/`、`t4_uneven_branches/`、`t6_contract_revision/` 下 `result.json`、`store/index.sqlite`、`*-wire.json`；`probe_core06.py::audit_provenance`；`mutate_core06.py` 两条拓扑变异见 CA-09。L1 2/3 配对分别 3/4 节点、provenance errors=[]；L2 1/2 配对子节点 1/2、provenance errors=[]；T6 契约修订 `l1_calls=2`、`revision=3`、`l1_revision_append_goals=["Atomic Core06 revised leaf"]`、健康节点仍为 version 2 且 `healthy_preserved=true`。

**结论。** 离线受守卫样本中，新增业务节点均可追溯到实际 L1/L2 原始响应中的目标，配对干预的图差异跟随提案，T3/T4 有真实 L2 再分解，T6 有反馈引发的 L1 版本修订，未发现静态拓扑锁定或试点名硬编码。**未验证范围**：真实模型自主提案分布、复杂多级继承/OR 拓扑、真实 T6 失败归因触发的全链修订、以及正式生产提示/路由；R-D03/R-D06 的独立裁决落点缺口见后表，不因本项通过而消失。

## CA-04 动态状态与反馈 — 不通过

**原标准摘录。** “按任务类别、角色和节点版本报告状态进入次数、驻留时间、转移矩阵、每节点轮数/反馈原因和未达状态。分母为实际状态转移或同源节点版本，另列重试与独立候选。成对变更一个状态/事实/预算，验证 READY 或 WAITING、停或继续、重推或重新分解实际随之改变。T5 逐事件验证等待中兄弟推进；T6 同节点后轮引用前轮可独立验证的失败及已变化输入，保存 L3 回流、L2 修订和再实现或停止。预定阶段中嵌入等待事件仍需上述对照。”

**独立取证方法。** `stats_core06.py` 从 52 个独立受守卫任务读取 `node_queue_events`（状态映射、相邻状态转移、按 ISO 时间重算驻留）、`node_queue_nodes`、`recursive_events` 的 `DECISION`、`node_round_items`、`recursive_tasks`，统计角色/动作、同源节点版本、重试节点版本和反馈 change_kind；另运行预算/缺口/失败/契约修订/无进展/重启的成对反事实场景并逐事件比对。

**原始工件与统计。** `reports/data_factory/runs/core06-20270102/stats.json` 的 `ca04`；场景 `evidence-full/t5_clarify_and_resume/`、`t5_fact_branch/`、`t6_l3_failure_rework/`、`t6_contract_revision/`、`t7_budget_low/`、`t7_budget_enough/`、`t7_no_progress/`、`t8_restart_interrupted_sibling/` 的 `result.json` 与 `store/index.sqlite`。分母与关键值：52 个任务；同源节点版本 114、重试节点版本 25、独立候选 2（`l2d18_hard_gate`）；`DECISION` 角色 L0=19、L1=27、L2=124、L3=9；轮次 L1=24、L2=115、L3=7；反馈 `decomposition_change=8`、`feedback=30`、`gap=4`、`independent_failure=5`。状态进入 READY=153、CLAIMED=148、DONE=92、VERIFIED=89、WAITING=43、FAILED_RETRYABLE=10、FAILED_TERMINAL=14（其余队列事件名另见 `stats.json`）；主要转移 READY→CLAIMED=140、CLAIMED→DONE=92、DONE→VERIFIED=89、CLAIMED→WAITING=30、WAITING→READY=29、CLAIMED→FAILED_TERMINAL=13。驻留秒（总/最大）：READY 4.175/0.240、CLAIMED 5.478/0.157、WAITING 4.946/0.289、FAILED_RETRYABLE 0.879/0.145。

**成立的反事实。** 预算低（`max_model_calls=2`）→`STOPPED_BUDGET`，够用（8）→`VERIFIED`（4 次 HTTP）；`t7_no_progress` 重复相同 plan →`STOPPED_NO_PROGRESS`；`t6_l3_failure_rework` 同节点实际走 L2→L3(FAIL)→L2，第二轮 L2 请求 `feedback.kind=independent_failure, observed=4`、引用前轮 L3 flowback，改为 bind 后 `VERIFIED`（L2 轮 2、L3 轮 1，flowback target=L2）；`t6_contract_revision` 的 L2 `contract_change` 触发 L1 修订，图 revision 1→3，健康兄弟证据保留；`t5_clarify_and_resume` 等待时 independent=`VERIFIED`、dependent=`WAITING/BLOCKED`、missing=`WAITING`，审阅响应后独立兄弟不重复、缺失支与依赖支继续至 `VERIFIED`；`t8_restart_interrupted_sibling` 重启后兄弟 `VERIFIED`、在途节点只结算一次 `INTERRUPTED`。

**阻断反证。** `t5_fact_branch` 的授权项目事实变体在 L0 `PROJECT_ARTIFACT outcome=found`、发出 `DOWNSTREAM_L2` 唤醒后，第二轮 L2 `project` 因 `initial_facts are allowed only on the first L2 round` 拒绝，任务落 `UNKNOWN` 而不是按实际状态继续到 `VERIFIED`。这使“事实可得时改变 READY/WAITING/继续/重推路径”的硬门槛失败，并直接关联 RR:D-03 的第二轮投影。**结论：不通过。**

**未验证范围。** 真实教师反馈分布与真实多轮语义；真实用户/外部工具时延及驻留；多 Worker 并发竞争；真实故障注入下的持久时钟偏差；正式训练/生产运行。

## CA-05 状态、权限和预算完整性 — 不通过

**原标准摘录。** “T5/T7/T8 验证最小投影、等待恢复顺序、权限拒绝、依赖版本、暂停重启、在途隔离/重新结算、预算继承与无进展停止。逐调用以可见快照对照独立权限矩阵，在无关兄弟、未来工件、独立 oracle 及期望值内放置仅审查端可识别的标记，覆盖原始请求、机械适配前后、重试诊断、工具反馈、持久化可见字段及导出输入。越权、失效后消费、错唤醒、越限、未结算冒充成功、重复提交和重复训练行允许数均为 0。”

**独立取证方法。** `ca05_permission_and_markers` 在 root/两兄弟请求中放置仅审查端标记（`CORE06_LEAK_MARKER_9c2b`、左右兄弟标记、未授权未来工件 `CORE06_FUTURE_8e`、错角色/错资源来源标记、oracle `ORACLE_SECRET_CORE06_4f2a`），扫描每条实际 `INVOKED.request_ref`、wire body 和 guarded 导出；另测排除身份准入、task source 缺 L2 角色、reported/estimated token 计量。`t8_response_matrix`/`t8_expired_clarification` 测跨任务、错绑定、重复、过期；`t8_restart_interrupted_sibling` 测暂停重启和在途结算；`t7_budget_*` 与 `t5_*` 测预算继承、等待恢复和兄弟推进。

**原始工件。** `evidence-full/ca05_permission_and_markers/`、`t8_response_matrix/`、`t8_expired_clarification/`、`t8_restart_interrupted_sibling/`、`t5_clarify_and_resume/`、`t5_fact_branch/`、`t7_budget_low/`、`t7_budget_enough/` 下 `result.json`、`store/index.sqlite`、`*-wire.json`；`stats.json` 的 `ca04.budget`。关键值：标记扫描 `leak_hits=[]`、`export_marker_scan=clean`；排除来源 `ADMISSION_REJECTED` 且 HTTP 增量 0；缺角色 `UNKNOWN` 且 HTTP 增量 0；跨任务/错绑定/重复响应分别拒绝并记录 `CLARIFICATION_REJECTED`，两个 task 的 `l0_rec_responses` 各 1 行、各 `L0_WAKE_ACCEPTED=1`；过期任务拒绝回答且响应行 0；重启前 1 CLAIMED+1 READY，重启后 interrupting node=`FAILED_TERMINAL`、兄弟=`VERIFIED`、`interruption_events=1`、重启只新增兄弟调用；reported 计量 `token_source=response,total_tokens=22,provider_usage={...}`，estimated 计量 `token_source=estimated,total_tokens=107,provider_usage=null`。全局受守卫任务（52 个）：180 个 returned invocation 的 `tokens` 合计 4045 = `node_round_metering.budget_tokens` 合计 4045；预算 `used_tokens=5387` 含未返回预留 1342（在预算/缺角色停止前已预留），`returned_metering_reconciles=true`。

**阻断反证与结论。** 权限、标记、越权、错唤醒、过期、重复、中断结算和预算计量子项均通过；但 `t5_fact_branch` 的授权项目事实恢复在第二轮失败（同 CA-04），无法满足 T5 等待/恢复顺序与 RR:D-03 的版本绑定事实在真实二轮中的可用性。因此 CA-05 **不通过**（不是权限泄露或预算超限，而是 T5 授权事实恢复缺口；已如实登记，不追认为通过）。

**未验证范围。** 真实外部工具/用户撤权与多执行器并发；真实 provider tokenizer/stream usage；真实网络中断与掉线进程；真实训练行消费者（保持关闭）。

## CA-06 语义与独立验证 — 通过（离线受守卫样本范围）

**原标准摘录。** “按所用行为出示有效 BIR/BCS 或有证明的兼容映射、合法 Primitive 候选及准入版本、可验证 Typed Hole 或诚实未决。用冻结校验器检查授权和语义；组合绑定真实端口和版本，区分局部与根验收，故意错接、冲突和缺证候选被拦截。交付引用同一份经验证工件，未完成义务及边界如实披露。记录 `scorer.py::features` 使用的原覆盖口径和独立检查，保留现行冻结审计。”

**独立取证方法。** `ca06_text_and_malformed` 注入非结构化字符串和空 `bir/bcs`；`ca06_primitive_allowed/denied` 使用审查者 `SimpleProjector` 只暴露 `int.absolute`，真实 `elaborate_reverse` 生成冻结 BIR/BCS，阈值/权限由 Runtime 冻结校验器验证；`t6_typed_hole` 注入无证据 Typed Hole；`ca06_composition_legal/conflict` 运行两个 L3 子节点（不同/相同写区），`ca06_output_binding_tamper` 让输出端口指向另一 artifact，`ca06_l3_unauthorized_write` 让 L3 声明越权写区；另独立计算 `scorer.features` 函数级 coverage 口径。

**原始工件。** `evidence-full/ca06_text_and_malformed/`、`ca06_primitive_allowed/`、`ca06_primitive_denied/`、`ca06_composition_legal/`、`ca06_composition_conflict/`、`ca06_output_binding_tamper/`、`ca06_l3_unauthorized_write/`、`t6_typed_hole/` 下 `result.json`、`store/index.sqlite`、`*-wire.json`；`scorer_features.json`；`hashes_after.json`。关键结果：text 被 `REJECTED/PROTOCOL_SCHEMA` 拒绝且 `SEMANTIC_CHECKED=0`；malformed BIR 被冻结校验拒绝且无 `EVIDENCE_PUBLISHED`；允许 Primitive `SEMANTIC_CHECKED=PASS`、绑定 `int.absolute`、`provider_revision=[1]`、根 `VERIFIED`；拒绝 Primitive `UNKNOWN` 且无 `EVIDENCE_PUBLISHED`；Typed Hole `UNKNOWN` 且 `TYPED_HOLE.status=UNKNOWN`、无 `EVIDENCE_PUBLISHED`；合法两 L3 组合根 `VERIFIED`、`order_count=1`、`wiring_verified=true`、6 次调用；同写区冲突 `UNKNOWN`、`order_count=0`、`COMPOSITION_REJECTED`、根 L2 调用 0；输出篡改/越权写均 `UNKNOWN` 且无证据发布。`scorer_features.json`：全 PASS 时 `contract_coverage=1.0, unresolved_rate=0.0`，加入一个 UNKNOWN 后两者均为 0.5；`hashes_after.json` 的冻结 diff 为空。

**结论。** 冻结 BIR/BCS/Primitive 校验、授权候选、Typed Hole、组合端口/版本/写冲突/越权与独立局部/根验收在离线样本中均可复现，coverage 原口径未改。**未验证范围**：真实教师产生完整 BIR/BCS、真实 Primitive dossier/G4/G5 安装与可见性（D5/用户门禁）、真实共享授权多 L3 oracle、OR 根的守卫入口可达性（见后表 L3-D14/L3-D07 缺口）、正式训练/生产导出（保持关闭）。

## CA-07 角色监督与消费 — 不通过

**原标准摘录。** “每条保留行按 L0 恢复、L1 分解/修订、L2 节点决策/反馈、L3 局部实现标明角色及监督条件。参考消费者读回时逐行对账，只允许按原准入及角色证据满足条件的行进入相应授权视图；模板、泄漏、人工填充、禁训、独立检查失败及缺证保留原记录、明确不可作正监督。同一来源或题族跨运行和语言归同一切分组。正式数据消费、隔离读回与训练效果分别验收。”

**独立取证方法。** 在 `ca0708_guarded_and_consumer_gates` 中运行一个受守卫 L2 任务，调用 `export_recursive_diagnostics`、`read_guarded_export`、`consume_rows`，检查 `validate_node_row` 对 guarded 行的分类；再构造审查者自有 L2 行（autonomous 正候选与 offline-scripted quarantine），逐项测试：精确 `reviewed_digests`、缺失摘要、正式 `FORMAL_TRAINING` scope、只改 outcome 的篡改、`LineageIndex` 缺历史/跨 split 冲突、重复 export_id、`group_id_for` 同源分组。另核对 `source_inheritance`、`supervision`、`loss_policy` 与边界字段。

**原始工件。** `evidence-full/ca0708_guarded_and_consumer_gates/result.json`、`store/index.sqlite`、`core06-ca07-guarded-guarded.jsonl` 及 `.rows.jsonl`；`evidence-full/r3_isolation/result.json`、`r3-isolation-alignment.jsonl`。结果：guarded receipt 1 条、rows 1 条且全部 `validate_node_row==["guarded_audit_not_training_row"]`；`consume_rows` preview `positive_count=0`、排除原因 `guarded_audit_not_training_row`；只读回执 `row_count=1, training_positive_count=0`，未授权摘要 `PermissionError`、篡改行 `ValueError`；合成审查者正候选需匹配摘要+可信 `LineageIndex` 才 `positive_count=1`，错摘要/缺历史均为 0；正式 scope 对 preview 行返回 `FORMAL_TRAINING_NOT_ADMITTED`/`review_only_forbidden`/`training_ineligible`，对 offline 禁训行另返回 `source_training_prohibited`；offline 行只改 outcome 被 `outcome_evidence_mismatch` 拦截且正计数 0；同组件 train/test 冲突返回 `lineage_split_conflict`（2 行排除）；重复 export_id 排除 2；`ne_d13_grouping_gap.distinct_task_ids_same_source_get_distinct_groups=true`（两个不同 root task id 得到不同 group_id，函数不接受来源/题族参数）。

**结论与缺口。** 隔离读回、摘要授权、formal 拒绝和篡改/血缘冲突消费门禁通过；但受守卫正常执行只生成 `minari.recursive-audit-row/1` 隔离审计行，明确不是训练行，未产出按角色监督条件可进入相应授权视图的受守卫 L0/L1/L2/L3 保留行；同源/题族跨运行/语言分组没有受信生产登记，`group_id_for` 只绑定 root_task_id，NE:D-13 仍按裁决为边界内不可关闭。故 CA-07 **不通过**。**未验证范围**：正式训练消费与训练效果（CA-10 排除）、真实授权服务发放摘要、历史包迁移与跨来源生产血缘登记（D5/⑥）。

## CA-08 四路对账 — 通过（离线受守卫样本范围）

**原标准摘录。** “按下节逐实体关联，所有必要动作/事件/工件/导出有唯一合法来源及排除理由；未解释孤儿、不符、串版、丢失、虚增与重复均为 0。缺失原始工件或消费者证据即未证实。即使序列化内容完全一致，仍须满足 CA-03 才能认定模型决定拓扑。”

**独立取证方法。** ① `ca08_four_way` 在同一新 Store 运行三个受守卫任务：`core06-ca08-two`（L1 两分支+join，5 次调用）、`core06-t6-l3-flowback`（L2→L3 FAIL→L2，3 次调用）、`core06-t5-clarify`（L1/L2/L0 澄清恢复，8 次调用），共 16 次调用；逐次核对实际 MockTransport 请求/响应与原始 `raw_ref`/`http_attempts`、`INVOKED/RETURNED/DECISION/SETTLED` 唯一性、work_item/图版本/节点版本、每条依赖边的 producer 工件与 consumer `authorized_dependencies` 的 kind/value、原请求/原始响应/adapter、根 `verify_root` 与导出/读回。② 另对 `evidence-full` 中全部 52 个含 `route_ref` 的受守卫 task 调 `export_recursive_diagnostics` + `read_guarded_export`，验证每个 task 的调用数、guarded rows、readback 与训练正负计数。③ `ca0708` 已验证单调用导出篡改、缺行/重复、未授权读回和消费边界。

**原始工件。** `reports/data_factory/runs/core06-20270102/ca08_all_guarded.json`（52/52 ok，failed=0，training_positive=0，training_negative=0）；`evidence-full/ca08_four_way/core06-ca08-two-fourway.jsonl`、`core06-t6-l3-flowback-fourway.jsonl`、`core06-t5-clarify-fourway.jsonl` 及各自 `.rows.jsonl`、`result.json`、`store/index.sqlite`；`evidence-full/ca0708_guarded_and_consumer_gates/`。`ca08_four_way` 结果：三个任务 errors 均为 `[]`，total_calls=16、total_errors=0；每调用 `request_ref` 与 raw envelope 的 request 一致，raw response 与 wire response choice content 一致，adapted 可读，调用/invoked/returned/decision 对齐，所有 dispatch 有且仅有一个 SETTLED，依赖绑定值与 producer 工件一致，根证据和 root obligations 对齐。**CA-03 前置条件**：本次 CA-03 配对干预/原始提案 provenance 已通过（其上限定于离线范围），不把仅格式相同但无模型提案来源的图算作模型决定拓扑。

**结论。** 离线受守卫样本四路对账未发现未解释孤儿、串版、丢失、虚增或重复，导出与消费者读回有逐行证据。**未验证范围**：真实教师模型调用、真实网络 wire/鉴权、正式消费者/训练行发放、历史正式包、跨运行冲突恢复；均未签发。

## CA-09 反例与独立复核 — 通过

**原标准摘录。** “下列四种变异逐一被独立审查者的指定硬门槛拦截，至少一个合法离线对照可通过该组审查。记录基线、注入位置、预期拒绝、实际结果和逐门槛证据。”

**独立取证方法。** `mutate_core06.py` 将 `data_factory/`、`behavior_proto/`、`schemas/`、`prompts/` 与 `configs/*.json`（不复制 `.env`）复制到 `/tmp/core06-mutation-ws-3`，先在该临时副本上运行合法对照，再逐项替换目标文件字节、以 `CORE06_CODE_ROOT` 让探针导入临时副本执行指定场景，恢复原字节并比对 SHA-256；最后比较临时副本与仓库目标文件。所有变异均未修改工作树。

**原始工件。** `reports/data_factory/runs/core06-20270102/mutation-evidence/mutations.json`、`mutation-evidence/<mutation>/<scenario>/store/index.sqlite` 与 `result.json`；`hashes_before.json`、`hashes_after.json`。逐项结果：

| 变异类 | 注入位置（临时副本） | 场景 / 预期门禁 | 实际拒绝证据 | 恢复 |
|---|---|---|---|---|
| 固定拓扑 | `data_factory/role_schema.py::decomposition_proposal` 循环截断为 2 子 | `ca03_l1_three` / CA-02/CA-03 配对拓扑与 raw-proposal provenance | `CA03 L1-3 provenance errors: ["revision 2 raw proposal nodes absent from graph: ['Atomic Core06 CA03 L1 branch 3']"]` | 逐字节一致 |
| 随机伪造拓扑 | `data_factory/l1_decomposer.py::_plan` 在 `_validate_interfaces` 后追加未提案 node | `ca03_l1_two` / CA-03/CA-08 动作出处 | `CA03 L1-2 provenance errors: ["revision 2 unproposed graph nodes: ['Forged independent branch']"]` | 逐字节一致 |
| 固定状态流 | `data_factory/recursive_production.py::_root_interaction` 强制 `status="not_found"` | `t1_l0_lookup_and_stop` / CA-01/CA-04/CA-05 状态驱动 L0 | `L0 lookup expected INTERACTION_DONE, got STOPPED` | 逐字节一致 |
| 全局上下文泄露 | `data_factory/recursive_runtime.py::_call` 给所有角色注入 `authorized_artifacts` 隐藏标记 | `ca05_permission_and_markers` / CA-05/CA-07/CA-08 标记隔离 | `reviewer/sibling marker leaked into role request: [{'event_id': 3, 'role': 'L1', 'marker': 'CORE06_LEAK_MARKER_9c2b'}, ...]` | 逐字节一致 |
| 合法对照（2 组） | 未变异临时副本 | `ca03_l1_two`、`ca05_permission_and_markers` | 两组均 exit 0 / `OK` | 不适用 |

`all_mutations_rejected=true`、`all_bytes_restored=true`、`workspace_restored_matches_repo=true`、`mismatches=[]`。仓库 88 个核心/冻结文件 `hashes_before.json` 与 `hashes_after.json` 哈希一致，冻结 diff 为空。该通过仅证明审查侧反例被指定门禁拦截，不代表实现本身安全或 P0 通过。

## 12 项裁决落点与一致性核对

| 裁决 | 裁决要求（摘要，原话见 `CORE_ACCEPTANCE.md` 登记表） | 独立取证与落点 | 一致性结论 / 缺口 |
|---|---|---|---|
| P-01 | Runtime 管版本；独立验证者按当前图/义务覆盖/依赖/实际验证信息生成新版本凭证；未受影响工件复用，禁止改绑旧凭证。 | `p01_root_receipt`：图 rev2 根回执绑定当前 revision/digest，原义务 `duty` 为 PASS；篡改原 requirement 文本后 `verify_root` 判 FAIL；把证据放到 future revision 被 `root evidence is not bound to the current graph` 拒绝。`t6_contract_revision` 健康兄弟 version 2 证据保留；`t3/t4` 根回执通过。 | **部分**：AND 根回执/版本绑定/健康复用通过；OR 根经守卫入口不可达（见 L3-D14），真实跨节点完整联合与独立复核未验证。 |
| RR:D-03 | 新增版本绑定 `initial_facts`（项目缓存+合法已验证事实，最小权限/来源追踪/版本检查）。 | `rrd03_facts`：首轮 L2 请求含 `initial_facts.rate=23`、`binding_ref` 与 task/node/revision/version/digest/source_refs 完全匹配；未授权 `secret_fact` 不出现；伪 future revision 绑定被 `initial fact version binding is stale or mismatched` 拒绝；`rrd03_conflict` 冲突事实留空不取首项。 | **部分（含缺陷）**：首轮项目缓存/冲突/错版路径通过；`t5_fact_branch` 证明第二轮 `_initial_facts` 重投影触发 `initial_facts are allowed only on the first L2 round`，授权事实恢复失败。 |
| R-D03 | 唯一依赖由 Runtime 展开；歧义模型必须表达 duty/purpose；同一依赖可服务多义务；零覆盖留缺口/拒接纳；禁止默认取首项。 | `rd03_inherited_dependency`（组件级手工图）：无显式 duty 的两义务共享 inherited port → `ambiguous inherited dependency requires duty and purpose`；检查不使用 inherited port → `inherited dependency input has no check coverage`；显式 `{duty,purpose}` 生成 producer `up`→consumer 的真实 `incoming` 边。两个 duty 的检查均可声明使用该端口，边本身只写一个 `obligation_id`。 | **部分（组件级有落点）**：拒绝歧义/零覆盖、显式映射与真实 edge 已验证；复杂多层继承及“同一依赖服务多义务”的运行时完整语义未证实。 |
| L3-D14 | 可信根快照原始义务 ID 跨节点聚合，保留 AND/OR，严格 PASS/FAIL/UNKNOWN，禁止文本首匹配。 | `l3d14_opaque_obligation_and_or` 组件图：opaque duty `opaque-duty-7c1e` 的根回执 `original_obligations=[opaque-duty-7c1e]`、`root_obligations.status=PASS,selected_child=left`，`contributors=["left"]`，未选 `right` 排除；`p01_root_receipt` 的 AND 原 ID 聚合通过。 | **部分 + 机制缺口**：原始 ID/AND/OR 聚合与未选 OR 排除在组件/AND 路径通过；守卫入口初始化拒绝 OR 根（`OR obligations require at least two alternatives`），运行时无法自然产生 OR 根义务。 |
| L2-D18 | 唯一有效候选确定性选择；多候选按责任模型/批准策略；未选保留不标错误；评分不覆盖硬门禁。 | `l2d18_hard_gate`：两个候选（FAIL 高软分与 PASS 候选）中选 PASS，未选候选 `negative_sample=false`；`l2d18_choice_controls`：FAIL 候选 `ranked=None`，同分按 candidate_id 确定性；`r3_isolation`：R3 不进入 ranked。 | **符合（离线范围）**：硬门禁/确定性/未选保留均通过；真实教师多候选和正式批准策略未验证。 |
| L0-D05 | 旧请求不直接唤醒新版本；经影响核验、权限复查、重绑定后复用事实。 | `t8_response_matrix`：跨任务/错绑定/重复响应均拒绝；`t8_expired_clarification`：过期拒绝且响应行 0；`l0d05_rebind_allowed`：图 rev3 后旧请求直答拒绝、未 rebind 拒绝、`rebind_from` 通过并记录 `rebind_ref`；`l0d05_rebind_affected_rejected`：请求者自身契约变更后 rebind 被拒绝，但当前请求重新审阅可继续。 | **符合（离线有限形状）**：影响核验/权限复查/重绑定/过期/重复通过；真实外部工具、多执行器与撤权联动未验证。 |
| L3-D06 | 按可信归因分派 L3/L2/L1/L0/Runtime；无法归因进独立诊断，不默认 L1；AI Review 推测≠验证事实。 | `l3d06_attribution_controls`：`local_check+behavior`→L2、`l3_output_contract`→L3、`ai_review`→`DIAGNOSTIC/role=None/advisory_ai_review_dispatched=false`、未知来源→`DIAGNOSTIC`；`t6_l3_failure_rework` 的 L3`l3_comp_events` 记录 `FAILURE_ATTRIBUTED` 且 flowback target=L2。 | **符合（离线）**：受信任来源/独立诊断边界通过；真实失败样本与 AI Review 真实链路未验证。 |
| L3-D07 | 组合只收实际贡献+真实依赖闭包；合法共享须证据授权；拒写冲突/越权/版本错误；未选 OR 不承担产物义务。 | `ca06_composition_legal`：两 L3 不同写区合法组合，`order_count=1,wiring_verified=true`，根 VERIFIED；`ca06_composition_conflict`：同写区冲突无 order、`COMPOSITION_REJECTED`、根 L2 0 调用；`ca06_output_binding_tamper`/`ca06_l3_unauthorized_write` 拒绝；`l3d14` 组件 `contributors=["left"]` 排除未选 `right`。 | **部分**：AND 组合/冲突/越权/绑定/未选 OR 排除通过；OR 根经守卫入口不可达，真实共享授权和多 L3 独立 oracle 未验证。 |
| R-D06 | 模型提原子性/分解，独立评估供证据，Runtime 签发凭证；确定性验证优先；缺证 UNKNOWN/取证/继续推理，不强造拆分。 | `rd06_missing_evidence`：独立评估返回 UNKNOWN → `ATOMICITY_EVIDENCE_MISSING`、`UNKNOWN`、无 `GRAPH_REVISED`（不造拆分）；`t1_l1_direct` 已有原子凭证可签发；`rd06_direct_assessment_nonatomic`：非原子根+独立全真评估 → `ATOMICITY_ASSESSED` 但 `ATOMICITY_CREDENTIAL=[]`、`REJECTED: L1 direct has no trusted atomicity evidence`。 | **部分**：缺证诚实 UNKNOWN、已有原子凭证路径通过；独立全真评估不能给非原子根签发凭证，仍依赖预置原子性。 |
| L1-D03 | 新证据可推翻原子性；独立复核+获准策略撤回凭证重分解；保留历史与未受影响工件；可预批准自动撤回。 | `l1d03_atomicity_withdrawal_controls`：默认无策略 `authorized atomicity withdrawal is unavailable`；显式 pre-approved + 独立 `REFUTED` 生成 `atomicity_withdrawal`（`decision=WITHDRAW,history_preserved=true`）；`CONFIRMED` 审查拒绝。`t6_contract_revision` 验证健康兄弟保留与图版本推进。 | **部分**：默认拒绝/预批准撤回/非 REFUTED 拒绝/历史保留组件通过；真实独立复核、策略部署和跨节点原子撤回后重分解运行未验证。 |
| NE:D-01 | 分离 `isolated_preview`/`formal_training`；授权审查者读 `review_only`；禁训不进正式消费者；修篡改 outcome 漏洞。 | `ca0708`：guarded 行明确 `guarded_audit_not_training_row`；preview 需精确 row_digest + 可信组件/血缘；错摘要/缺历史/重复均 0 正计数；formal scope 对 preview 行返回 `FORMAL_TRAINING_NOT_ADMITTED/review_only_forbidden/training_ineligible`，offline 行另返回 `source_training_prohibited`；离线行只改 outcome 得到 `outcome_evidence_mismatch`，正计数 0；未授权/篡改 readback 被拒。 | **符合（隔离预览/门禁离线范围）**：隔离/授权/篡改门禁通过；正式训练消费未开启，生产审查授权服务和正式行发放未证实（D5）。 |
| NE:D-13 | 内部独立 validation/test 按血缘隔离，外部 benchmark 只补充，冲突组隔离，已训题族不得转测试集。 | `ca0708`：同组件 train/test 冲突 2 行均 `lineage_split_conflict`；缺历史 `lineage_history_unverified`；但 `group_id_for(root_task_id)` 只按 root task id，不同 task id 即便同一来源/题族也得到不同 group；可信 `LineageIndex` 由调用者注入，仓库无生产血缘登记/历史用途台账。 | **未实现 / 边界内不可关闭**：消费端冲突门禁有落点；跨来源组件推导、历史用途登记和同源/题族跨运行与语言合并未落地，转交 D5/⑥ 与本报告缺口。 |

### R3 未验证需求隔离核对

**结论：符合裁决。** `evidence-full/r3_isolation/result.json`：受守卫 `core06-r3-isolation` 终态 `VERIFIED`、实际 HTTP **3** 次（初始 L2 bind + Quality + Alignment），`C4_BATCH.requirement_level=R3, decision_eligible=false`，`C4_CONDITION.status=SKIPPED, reason=requirement_level_auxiliary_only`，无 `C4_FEEDBACK`/`C4_REVERIFIED`；`C4_CHOICE` 仅按 `independent_pass_without_complete_ratings`，未用 R3 软分采样/训练；`export_recursive_scoring(view="alignment")` 产出 1 行 `label_status=AUXILIARY, decision_eligible=false, negative_sample=false, score_status=SCORED`。`l2d18_choice_controls` 进一步证明 `ranked(R3)=None`，`choose([R3 高分, R0 低分])` 选 R0，FAIL 高软分 `ranked=None`，同分按 candidate_id 确定性。**未验证范围**：真实教师多候选采样与真实 R3/R0 混合分布。

## 保留的失败登记（不得追认或放宽）

1. **修复单⑤保留的 1 项旧断言失败（独立复跑确认）**：`tests/test_recursive_production.py::ProductionEntryTests.test_c6_missing_information_remains_unknown_without_authorized_fact`，原断言 `self.assertEqual(runtime.run(task), "UNKNOWN")`，实际 `'WAITING' != 'UNKNOWN'`。本次按 `PYTHONPATH=tests:. .venv-df/bin/python -B -m unittest ...` 复跑，日志 `reports/data_factory/runs/core06-20270102/preserved-c6-rerun.log`：`Ran 1 test in 8.996s`、`FAILED (failures=1)`、退出码 1。修复单⑤定向双模日志 `reports/data_factory/runs/fix5-20270101/targeted-final-normal.log` 与 `targeted-final-optimized.log` 均记录 `Ran 51, 50 passed, 1 failed`。根因归属修复单③ F-D2-01 的持久 `ROOT_CLARIFICATION/WAITING` 恢复语义与旧断言冲突；原断言保留，未放宽、未替换为通过。`preserved_failures.json` 保存登记。
2. **修复单④定向 26 项：9 通过 / 9 失败 / 8 错误（未追认）**：常模日志 `reports/data_factory/runs/fix4-20270101/final-targeted-normal.log`（12.975s，exit=1），`-O` 日志 `final-targeted-optimized.log`（14.058s，exit=1），两者同项同计数。失败 9 项：`test_02_boundary_and_manifest`、`test_03_layer_counts_reconcile_with_store_denominators`、`test_04_failure_rows_and_run_lineage`、`test_05_multi_round_l2_feedback_and_l3_links`、`test_06_inputs_are_historical_visible_snapshots`、`test_08_reference_consumer_excludes_non_positive_and_invalid_rows`、`test_09_group_isolation_and_group_splits`、`test_18_reconcile_detects_loss_inflation_and_reports_extra_runs`、`test_25_abandoned_l0_request_exports_terminal_status`；错误 8 项：`test_11_finalize_row_label_decision_table`、`test_12_export_identity_is_component_sensitive_and_checked`、`test_13_row_validation_rejects_boundary_and_role_evidence_corruption`、`test_14_consumer_enforces_feedback_scope_and_rejects_duplicate_rows`、`test_15_group_plan_conserves_rows_and_rejects_conflicting_groups`、`test_16_leak_scan_detects_scoped_tokens_and_respects_l3_output_skip`、`test_17_verify_evidence_rejects_missing_events_artifacts_and_steps`、`test_20_quarantined_row_is_retained_and_not_trained`。归属：旧 `NodeExportTest.setUpClass` 未给逐行审查摘要和 `LineageIndex`，`NodeTrainingConsumer.rows` 只返回获授权行，旧行视图为空；T02–T06/T09/T11–T18/T20 的取样/计数/分组断言因空视图失败或 `StopIteration`/空列表错误，T08/T25 的旧 `positive_count`(40/31) 与缺来源审查/授权/血缘证据的新消费契约冲突。修复单⑤后续迁移旧夹具，不改变④当时 9/9/8 的历史终局，不追认为通过。
3. **本报告独立探针的失败同样保留**：`evidence-full/summary.json` 为 **50 场景：49 通过、1 失败**；唯一失败为 `t5_fact_branch`（CA-01/04/05 缺口证据），未将失败改成通过，也未修改任何实现/测试断言。

## 缺陷与缺口登记（只登记，不修复）

| 编号 | 类型 | 证据 | 影响门槛 / 交接 |
|---|---|---|---|
| CORE06-D01 | 缺陷（状态/恢复） | `evidence-full/t5_fact_branch/result.json`、`store/index.sqlite` 事件 58–63：第二轮 L2 投影拒绝 `initial_facts are allowed only on the first L2 round`，终态 `UNKNOWN`；首轮 `rrd03_facts` 正常。 | CA-01/04/05；RR:D-03 第二轮通道；交后续实现单/D5 复核。 |
| CORE06-D02 | 设计/入口缺口 | `evidence-full/l3d14_opaque_obligation_and_or/result.json`：守卫入口构造 OR 根触发 `OR obligations require at least two alternatives`；仅手工组件图能验证 `original_obligations=[opaque-duty-7c1e]` 与未选 `right` 排除。 | CA-03/06、L3-D14、L3-D07；交设计/D5 明确 OR 根经何入口表达。 |
| CORE06-D03 | 机制缺口（部分落地） | `evidence-full/rd06_direct_assessment_nonatomic/result.json`：`ATOMICITY_ASSESSED` 后 `ATOMICITY_CREDENTIAL=[]`，`REJECTED reason="L1 direct has no trusted atomicity evidence"`；`rd06_missing_evidence` 的缺证 UNKNOWN 正确。 | CA-01/03/06、R-D06；独立评估者/凭证策略交 D5。 |
| CORE06-D04 | 缺口（CA-07/NE:D-13） | `evidence-full/ca0708_guarded_and_consumer_gates/result.json`：guarded 行 `positive_count=0` 且仅为 audit row；`group_id_for` 仅 root_task_id，不同 task id 同源得到不同组；无生产 `LineageIndex` 登记。 | CA-07、NE:D-01 生产授权服务、NE:D-13；交 D5/⑥，不能以 fixture 索引冒充正式血缘。 |
| CORE06-D05 | 未证实/部分 | `evidence-full/rd03_inherited_dependency/result.json`：歧义/零覆盖拒绝、显式边可追溯；单边 `obligation_id` 为一个，两个 duty 的 checks 均引用同端口；多层真实继承未执行。`evidence-full/l1d03_atomicity_withdrawal_controls/result.json`：仅显式预批准+REFUTED 组件链，真实独立复核/回退重分解运行未证实。 | R-D03/L1-D03 的未验证范围；交 D5/独立复核。 |
| CORE06-D06 | 未证实（真实/正式范围） | G-04 live FIM/Git/隐藏 oracle、G-05 G4/AI Review/InstallationRegistry、G-12 真实教师执行/预算、真实工具/用户与多执行器、真实训练消费者和训练效果均未在本单执行；所有输出 `training_eligible=false/production_enabled=false/formal_export=false`。 | 交 D5 与 CA-10 范围，不得以本报告离线通过追认。 |

## 转交 ⑦ / D5 清单

- **转交 ⑦（Muse 串行复核）**：按既有约定串行重跑全量常模/`-O` 460 项（不以本单 50 场景替代）、D1/D2 独立套件与现行冻结审计；保留⑤的 1 项旧断言失败及④ 9/9/8 历史归属，不追认、不放宽；确认本报告 `hashes_after.json` 的工作树快照与后续重跑一致。本单未跑全量双模、未用过期 `verify_release.py` 做验收。
- **转交 D5（真实执行/正式准入）**：G-04 live FIM runner、真实 Git/隐藏 oracle/来源许可；G-05 正式 AI Review、G4 用户准入、InstallationRegistry/可见性/执行保持 NOT_RUN/AWAITING_EXTERNAL_APPROVAL/NOT_PUBLISHED/NOT_RUN；G-12 真实教师独立决策/预算/样本；真实外部工具/用户澄清与多执行器撤权；真实独立评估者（R-D06）与独立原子性撤回复核/批准策略（L1-D03）；真实多候选批准策略（L2-D18）与共享 L3 授权（L3-D07）；可信生产血缘登记/历史用途台账与跨来源/语言同源分组（NE:D-13/CA-07）。
- **供后续实现单**：CORE06-D01（二轮 `initial_facts` 投影）与 CORE06-D02（OR 根经守卫入口表达）须在各自授权工单修复并重新独立验收；本单只登记证据，未改生产实现、未改测试断言。

## 原始工件、边界与复跑

- **最终结论证据**：`reports/data_factory/runs/core06-20270102/evidence-full/`（50 场景、52 任务，42 MiB，先在 `/dev/shm/core06-full-1` 生成后按字节复制到仓库以避免仓库盘逐文件 fsync），`probe-full.log`、`evidence-full/summary.json`；`mutation-evidence/`（5.7 MiB，`mutations.json`）；`stats.json`、`scorer_features.json`、`ca08_all_guarded.json`、`preserved_failures.json`、`hashes_before.json`、`hashes_after.json`。早期中断的 `evidence-v1/`、`evidence-final/` 不作为本报告结论证据。
- **关键路径样例**：`evidence-full/t5_fact_branch/store/index.sqlite`（CORE06-D01）；`evidence-full/ca03_l1_two/result.json`、`ca03_l1_three/result.json`、`ca03_l2_one/result.json`、`ca03_l2_two/result.json`（CA-03）；`evidence-full/ca06_composition_legal/result.json`、`ca06_composition_conflict/result.json`、`ca06_primitive_allowed/result.json`（CA-06）；`evidence-full/ca08_four_way/` 与 `ca08_all_guarded.json`（CA-08）；`mutation-evidence/mutations.json`（CA-09）；`stats.json`（CA-02/04）。
- **边界保持**：所有探针输出/Store/导出均保持 `training_eligible=false`、`production_enabled=false`、`formal_export=false`（`ca08_all_guarded.json` 的 readback 训练正负计数均为 0；`ca0708` formal 拒绝逐行记录）；未改冻结 BIR/BCS/Primitive、Validator 或 coverage 口径；未提交、未暂存（`git add` 未执行）；未读 `.env`/密钥；未发真实教师/模型/网络请求；未切代理。
- **复跑命令（仓库根目录）**：
  - 独立探针：`PYTHONPATH=reports/data_factory/runs/core06-20270102:. .venv-df/bin/python reports/data_factory/runs/core06-20270102/probe_core06.py --out /tmp/core06-replay`
  - 统计重算：`.venv-df/bin/python reports/data_factory/runs/core06-20270102/stats_core06.py --evidence reports/data_factory/runs/core06-20270102/evidence-full --repo . --out /tmp/core06-stats.json`
  - 变异复跑：`.venv-df/bin/python reports/data_factory/runs/core06-20270102/mutate_core06.py --repo . --probe reports/data_factory/runs/core06-20270102/probe_core06.py --workspace /tmp/core06-mutation-replay --out /tmp/core06-mutation-replay-out`
  - ⑤保留旧断言复跑：`PYTHONPATH=tests:. .venv-df/bin/python -B -m unittest tests.test_recursive_production.ProductionEntryTests.test_c6_missing_information_remains_unknown_without_authorized_fact -v`（预期仍 FAIL：`WAITING != UNKNOWN`）。
