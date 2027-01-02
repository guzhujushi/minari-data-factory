# Minari Data Factory 五包队列与共享接口冻结

2027-01-02 · 设计工单 · sol

**结论。** 五包保留审计的全部生产前验收要求。先冻结证据、Session、A6、独立验证和测量接口，再并行建设；按依赖串行集成并独立复验。运行时状态、队列、工件和语义复用由工厂与 Minari Runtime 共同维护。首期可用一个串行 Worker，领取对象仍由实际就绪状态、证据、权限与预算决定。真实校准放在另行授权的 D5。当前三开关 `training_eligible`、`production_enabled`、`formal_export` 均为 false。

本稿冻结可实施的接口边界和版本；§E 中涉及授权或真源仍有冲突的分支保持暂停。设计基线为工作树中的[过拟合与外部数据审计](../../reports/data_factory/OVERFIT_EXTERNAL_AUDIT_20270102.md) §4/5/9、[D4 四路对账](../../reports/data_factory/D4_FOUR_WAY_RECONCILIATION_20270102.md) §3–7，以及 [CI](CORE_INVARIANTS.md)、[CA](CORE_ACCEPTANCE.md)、[角色契约](CORE02_ROLE_CONTRACT.md)、[Schema 职责](SCHEMA_RESPONSIBILITY.md)和 [Runtime 架构](RUNTIME_ARCHITECTURE.md)。代码位置按当前工作树中的符号定位，历史行号仅作路标。

CORE10 的 CA-01..09 为**离线受守卫 9/9**。D4 仍有 **13 项 D5 阻断**；既有双模各 2282 项，常模 14F/8E/-O 15F/7E、各 1 skip，两模涉及同一批 22 条记录（含 subtest，环境 3、旧断言 6、真实集成缺陷 11、设计未实现/旧夹具冲突 2）。出处为 CORE10 §0、D4 §3–4 和 `runs/core10-fulldual-20270102/{normal,optimized}.log` 的 `Ran 2282 tests`。本稿是交接入口，所有下游票及验收仍待执行。

## A. 五包队列

包的职责分别是 P1 证据与训练语义底座、P2 Runtime 核心、P3 独立验证中心、P4 数据分布与测量、P5 训练表示与最终收口。下表每行有一个关单责任人；协作项必须提交可独立判定的证据，不能以包级通过覆盖单项。

### A.1 审计 M 项

| ID | 主票 / 协作 | 交付与独立关单证据（审计 §4.2–4.3） |
|---|---|---|
| M-01 | P5-03 | 两份审计对象、D1/D2、decisions 同口径；登记 C-01..06，历史报告只追加。核对 14 批准源/实际 13 库，60 候选/四缺件，15 次/10 题、CORE10 与 D4 双口径及现行模型选型。 |
| M-02 | P1-03 / P5-01/02 | 生产者与消费者执行逐目标 L1 门禁；autonomous + PASS 的分解/修订仍隔离，其他专业化目标逐证判断。 |
| M-03 | P1-01 / P2、P5 | 启动、调用、失败归因、DX 诊断与非成功分母与原件可重放，具备合规成功/失败配对及隔离诊断视图。 |
| M-04 | P4-01 | 8 意图和 8 行为维度带证据、UNKNOWN、空格及软目标，改变分布元数据不能锁定入口或拓扑。 |
| M-05 | P3-02 / P1-02 | 冻结评测 Primitive catalog 和 family；排序扰动、正确项降位、近名不兼容、多合法、无匹配、缺信息、未见组合；标签保持、排序表现可变、评测衍生不得进训练。 |
| M-06 | P4-02 / P1-01 | 三类测量摄取与重评可回放；离线证明机制，D5 实测校准、分层、缺证分母与适用边界。 |
| M-07 | P3-01 | 每题小型语义变异集；有语义错误仍过题测即拒收，等价变异及基础设施错误单列；由独立审查掌握反例。 |
| M-08 | P4-02 / P2、P3 | 教师/策略配置注入，报告温度、候选数、路径、来源、长度、模板及未选合法项；硬标签不受来源或顺序影响。真实多教师对照随 D5 授权。 |
| M-09 | P2-05 / P2-01..04、P3-04、P5-03 | Runtime 改动按 D4 逐项关单，含授权原子撤回、双模原始基线、精确义务及局部修订。 |
| M-10 | P3-03 | 独立 L2 行为/执行锚点最小集，含正向、逆向、状态追踪、等价/反例及未见组合；先固定预测再执行，留出与参考答案独立。 |
| M-11 | P1-02 / P3-02、P5-01 | 血缘、近重复、保留集、benchmark-only、粘性切分、历史用途迁移与读回；受信注册和独立验证。 |
| M-12 | P5-02 / P1-03 | P5-01 目标行接口与参考读回稳定后才定版；多基座 Normalizer、逐 token 掩码、原始 rollout 保留。 |
| M-13 | P5-01 / P1-00/03 | P1 先冻结 A6 Schema、版本登记、用途及证据约束；P5 迁移生产者和参考消费者，旧版本隔离，独立四路对账，formal 拒绝。 |
| M-14 | P4-03 / P3-01 | 含非 Python 或声称五语多形态时必做相应真实构造和独立证据；否则明示 Python 已验子集及空格，保持此项条件未触发。 |

E-05 补项由 **P1-01 冻结并落地 Session 身份与绑定**、**P2-04 实现跨需求轮推进及 BIR/BCS 语义复用**。验收必须是一条在同一授权仓库工作线上实际演进的轨迹，带可核验的前轮契约继承、版本变更、命中/失效/更新和历史读回。部署期 KV Cache 分级留在 Runtime 部署研究。

### A.2 D4 逐项关单

| ID | 阻断 D5 | 主票 / 协作 | 必须出示的关单记录（D4 §3–7） |
|---|---|---|---|
| D4-01 | 是 | P2-05 / P2-01 | 两个旧 runner 传根图真实义务 ID+需求；#9–18、#20 均回归，文本相同但 ID 错必须拒。 |
| D4-02 | 是 | P2-02 | RR:D-03 同键 ask 命中当前授权事实，记 `GAP_NOT_NEEDED`；错版、撤权、冲突及缺证仍走现行缺口路径。 |
| D4-03 | 是 | P3-04 / P2-02 | F-D2-07 独立正/负复验与仓内定点测试。无上游源码权限仍能消费已发布、同版本的依赖；原始输入/祖先原件、错版、无 release 或 provenance 越权拒绝。FIX3 实现者探针只计开发证据。 |
| D4-04 | 是 | P3-04 / P1、P2、P4 | G-02/03/06/07/08/09/10/11 逐条独立矩阵与仓内测试，见 A.3；D5 真实门禁单独登记。 |
| D4-05 | 是 | P2-01 | 所有仍可执行的基础和受守卫入口共用选择门禁，多合法、无策略、候选重排等对照均不能首项回退。 |
| D4-06 | 是 | P2-01 / P5-03 | 核对 CORE09C 的 07:38 裁决出处，登记 `STRATEGY_UNCOVERED`、选择凭证、责任和 FAIL/UNKNOWN 边界；缺原话则按 E-01 处理。 |
| D4-07 | 否 | P2-01 / P4-02 | `model.quality_score_assist.implemented=false`，任何 D5 分流与多样性指标都不能依赖它。 |
| D4-08 | 是 | P5-01 / P1-00 | NE:D-04/05 目标枚举和反馈引用、独立 reader、历史版本错配变异。 |
| D4-09 | 是 | P1-02 / P5-01 | 登记 benchmark-only、保留集、受信注册/读回、历史用途迁移与冲突隔离；独立证据使用受信注册快照。 |
| D4-10 | 是 | P5-03 / P2-01 | 五份设计/决议状态追加（CI、CA、角色契约、Schema 职责、decisions），逐项核 12 裁决、OR 登记、部分实现与独立复验范围；核对 Runtime 架构的共用边界。 |
| D4-11 | 是 | P5-03 | D1 追加 123 条（61/19/22/0/7/14）及 44 项（39/2/2/1/0）D4 口径；D2 追加 CA 和 F-D2 复验状态，保留原表、标注 D4 保守分类。 |
| D4-12 | 是 | P5-03 / P2-05、P3-04 | 留存 #1–22 新旧证据及处置：#4/5/8 固定环境，#1–3/7/19/21 旧断言按 E-03，#6/22 原子撤回与夹具按 E-03，#9–18/20 修真实缺陷；完整双模结算。 |
| D4-13 | 是 | P2-03 | L3 取消持久为 `CANCELLED`，Queue/Runtime/L3 一致、原取消原因和实耗保留；无反证业务 UNKNOWN，授权重派用新 work，旧记录只读。 |
| D4-14 | 是 | P2-04 / P2-03 | 有旧子节点的 retain/replace/append/remove，经真实 L1 接纳、差异原子发布、影响闭包与健康兄弟保留独立复验；在完成前继续拒绝。 |
| D4-15 | 否 | P1-01 / P2-03、P5-01 | 新证据信封及发布物显式三 false；旧内部 raw 缺键按历史版本审计，出边界前重验；分开扫描 true 与新记录缺键。 |
| D4-16 | 否 | P5-03 / P2-05 | 实际 discover 分母及基线差异，保留 460/564 等历史数字；新结果以实际运行计数。 |

### A.3 G 系列与审计 U 项

| 编号 | 归属 / 必交独立证据 |
|---|---|
| G-01 | P4-02：reported/estimated 计量和预算对账；D5 补真实 tokenizer/多后端。 |
| G-02 | P3-04 → P2/P4：C4 全 7 L2 动作（ask/propose/plan/behavior/bind/stop/typed hole 的登记投影）与 L1/L0 每批评分矩阵，核对评分动作原件和适用口径。 |
| G-03 | P3-04 → P2：低分反馈、重推与实际修订逐批因果，不能用局部 R3/L2-D18 替代全覆盖。 |
| G-04 | P2-05 → D5：live FIM/Git/隐藏 oracle 的合法真实执行，保留 NOT_RUN 直到取得证据。 |
| G-05 | P2-05 → D5：AI Review/G4/InstallationRegistry 真实门禁依各自批准执行；本稿不批准安装。 |
| G-06 | P3-04 → P1-02/P2-02：伪造许可/污染/授权/来源绑定矩阵；真实来源另由 D5 按已批准范围核验。 |
| G-07 | P3-04：`recursive_scoring.reconcile` 篡改 C4 决策、摘要或配对判红，含仓内定点。 |
| G-08 | P3-04 → P3-02：`export_recursive_retriever` 的 research_rows 双引用（`retrieval_evidence_ref/nomination_event_refs`）、隔离 scope 与读回。 |
| G-09 | P3-04 → P4-01：C7 `construct/start_offline/expansion_plan` 三个入站位置及 `checked_rules` 拒绝矩阵，含仓内定点。 |
| G-10 | P3-04 → P2-05：21 个旧模块逐一核标签，19 个 CLI 与 3 个程序化入口核对生产拒绝，保留旧入口真实身份。 |
| G-11 | P3-04 → P2-03：`RoleResponseSchemaError` / `PROTOCOL_SCHEMA` 分类、上下文脱敏与证据，含仓内定点。 |
| G-12 | P4-02/P5-03 → D5：真实调用、样本、预算与用途独立登记；正式训练/导出单独授权和验收。 |

| ID | 包 / 处置（审计 §9） |
|---|---|
| U-01 | P5-03 / P4-03：核心 M-01..13 全保留，五包依赖替代按成本排队；D5/正式的语言范围待 E-04。 |
| U-02 | P5-03 / P4-03：证据口径现可校正；需补审的实际目标范围随 E-04。 |
| U-03 | P1-03 / P5-01：用户补丁已明确双端硬门禁只针对分解/修订监督进入正式自主分解目标；L1 专业化逐目标判断。 |
| U-04 | P1-01 / P5-02：冻结 Store 关联审计记录与诊断配对；扩大为正式偏好监督须 E-05。 |
| U-05 | P1-02 / P3-02：沿 NE:D-13 保留内部非空 validation/test、外部只补充、历史冲突隔离；不引入替代或恢复方案。 |
| U-06 | P1-02 / P5-03：核心队列独立于外部路线；外部只读研究或另立试点见 E-07。 |
| U-07 | P1-02：外部逐源逐行权利与污染门禁、未知即隔离；外部首批范围随 E-07。 |
| U-08 | P3-01：维持逐题语义变异门禁，由审查者在实现前冻结可适用反例及阈值；抽样可用于补充监控。 |
| U-09 | P3-03 / P5-02：按现行模型真源开发 M-10 与 SFT 表示准备；真实训练/GRPO 的投入决定留到 E-08。 |

### A.4 可派工单

估算列为模型建议 / 万研发 token / 顺序工作日。每票交付可重放入口、定向双模、变异及审查交接，独立验收由与实现无关的审查者签发。文件域以仓库相对路径记；同文件跨票写入需先由责任票落地，另一票通过接口及 fixture 开发。

| 工单 | 范围及文件域 | 建议 / token / 日 |
|---|---|---|
| P1-00 | 共享冻结、版本登记与消费合同向量（B.1–B.6）；`docs/research`、`node_export` 的 NE:D-14 登记接口。以下为含冻结评审和派发向量的总计划。 | sol / 35–65 / 3–5 |
| P1-01 | Store 信封、Session 身份、失败分母/归因/诊断配对；`common/storage.py`、`failure_attribution.py`、`trace_ledger.py` 及同 Store 索引。P2 写运行事件时调用此接口。 | ds / 65–115 / 4–7 |
| P1-02 | 注册、迁移、切分、近重复与保留边界；`lineage_registry.py`、`contamination.py` 及历史只读扫描/定点测试。 | ds / 70–130 / 4–7 |
| P1-03 | 逐目标 L1 规则与测试向量；目标策略模块、`node_export` 双端接线交给 P5-01。 | sol / 30–55 / 2–4 |
| P2-01 | 统一 OR、禁首项、补设计登记；`or_selection.py`、`root_verification.py`、`l2_reasoner.py`/Runtime OR 接线、设计终态。 | ds / 65–120 / 4–7 |
| P2-02 | RR:D-03 同键 ask 和 L0 恢复/已验证依赖投影；`recursive_production.py`、`l0_recovery.py`、L2 缺口入口。 | ds / 50–90 / 3–5 |
| P2-03 | 任务/业务/工作/验证结算，取消、在途、协议失败及 L1-D03 授权撤回；`node_queue.py`、`node_rounds.py`、`l3_composition.py`、`l1_decomposer.py`。 | ds / 75–135 / 4–7 |
| P2-04 | Session 推进、现有子树修订、缓存与图/队列的原子失效；`recursive_{runtime,production}.py`、`node_graph.py`/Queue 接线。 | ds / 65–120 / 3–5 |
| P2-05 | runner 真实义务 ID、固定环境恢复、基础入口全覆盖；`rd09_trial.py`、`expansion_trial.py`、`legacy_entries.py`、相关测试和 22 项运行交接。 | qwen / 30–60 / 2–4 |
| P3-01 | 验证中心与题目变异/等价判断；复用 `verification_receipts.py`、`layered_harness.py`、C7 evaluate 适配及独立用例。 | ds / 55–100 / 3–5 |
| P3-02 | C5 catalog 冻结、排序与留出评测；`recursive_primitives.py`、`retrieval_v012.py`、`retriever.py`，消费 P1 注册接口。 | qwen / 45–80 / 3–5 |
| P3-03 | 独立 L2 行为题、预测提交与执行锚点、留出对照；C7/验证入口的 factory 任务域，复用 `role_schema.py` 已登记输出，不改 wire。 | ds / 80–150 / 5–8 |
| P3-04 | D4-03/04、L1-D03 独立探针与仓内测试、逐条复验；`tests`、`reports/data_factory` 与独立审查工件。 | ds（独立于实现） / 60–105 / 3–5 |
| P4-01 | 意图/行为分布与分母，C7 三处入站；`incompleteness.py`、`task_constructor.py` 及 factory 报告。 | qwen / 45–80 / 3–5 |
| P4-02 | 三类测量摄取、分层重评、教师与风格机制和 D5 校准方案；`requirement_origin.py`、`runtime_metrics.py`、`recursive_scoring.py`、教师注入边界。 | ds / 60–110 / 4–7 |
| P4-03 | 条件票，非 Python 已选范围的 C7 构造、隔离工具链与目标复核；`task_constructor.py`、`language_adapters`、目标工件。 | ds / 100–220 / 8–14 |
| P5-01 | A6 生产者/参考验证器/消费/旧版迁移与读回；`node_export.py`、`tests/test_node_export.py`。 | ds / 90–160 / 5–8 |
| P5-02 | M-12 语义分段、模板/tokenizer、逐 token 检查，多基座离线对照；`training_consumption.py`，部署形状留给模型适配器。 | ds / 65–115 / 4–7 |
| P5-03 | 最终集成、双模、D1/D2、冻结审计、D4 及审计对象状态同步和 D5 交接；`docs`、`reports/data_factory` 和验收脚手架。 | sol / 75–135 / 5–9 |

### A.5 依赖与串行验收

```text
P1-00 接口冻结 + 独立审查者封存探针/阈值/留出
  ├─ P1-01 / 02 / 03 → P5-01 → P5-02 ───────────┐
  ├─ P2-01 → P2-02 → P2-03 → P2-04 → P2-05 ──┤
  └─ P3-01 → P3-02、P3-03；P4-01 → P4-02 ─────┤
       P1-01 → P2-04；P1-02 → P3-02 真实读回   │
       P2/P3/P4 证据 → P3-04 独立复验 ──────────┤
       三路工件/对账齐备 → P5-03 串行验收 ←─────┘
             → D4 关单 + 明示待授权范围 → D5 真实测量
```

冻结后 P1/P2 与 P3、P4 可以按合同向量并行开发。P3-02 的快照/检索实验可先用受控注册向量，正式读回等 P1-02；P4-02 的摄取可先用回执向量，真实校准须等 D5；P5-01 可先在冻结向量上实现，实际绑定等 P1、P2；M-12 只在 P5-01 参考读回稳定后定版。Runtime 共用文件由 P2 依序落地，其他包通过既定接口提交接线；`node_export.py` 由 P5-01 集中接线。并行指开发与验证准备，可分配三名执行者/独立文件域，按现行仓库治理做主线串行交接。

1. **先验收设计。** 独立审查者冻结 CA T1–T8、四类必拒变异、测试口径、应有证据分母和 D4 正/负对照，并保管 oracle、留出及反例。重跑保留原件，对失败与缺证逐项签发。
2. **按生产和消费依赖串行集成。** 先 Store/Lineage/Session，后 Runtime 队列/状态/恢复/修订，再对接独立验证、分布及测量读回，最后 A6 与 Normalizer。每站检查上游拒绝语义继续起效，再放下一站：身份/权限/失效 → 因果/状态 → 独立结论 → 行/排除/读回/掩码。
3. **独立结算。** 按 CA-08 从实际请求响应、调度、持久轨迹到导出与消费者回执逐动作对账。原失败保留；红仍失败，证据不足记未证实。定向通过须再跑最终 discover 全量双模、D1/D2（期望 10/10 与 6/6）、冻结审计 0 违规。记录实际数、exit、skip 与原因、测试改动清单及运行证据。D4 13 项逐项签收，22 条逐条处置，设计和历史报告追加状态。P-01 还须证明根义务覆盖、依赖和实际验证均绑定当前图并由独立验证者签发；对照拒绝旧凭证改绑，不以补传义务 ID 代替这一证据。
4. **D5 交接。** 串行验收结束后才提交真实范围、provider/路由、批次、限额、停止/恢复、数据用途和审批回执。D5 取得真实校准和 G 实测，正式候选/消费与 CA-10 的专业化、部署实验仍按各自证据和权限另行验收。

## B. 共享接口冻结

新接口版本为本节所列字面量，闭合对象，字段默认必填，`?` 为可省略或条件字段；无须此实体时字段缺席，按对应类型附原因，已知但缺证使用明确的 UNKNOWN 分支。统一采用 A4 的 `common/schema.py::canonical/digest` 与 Store 工件 ID，版本与 kind 分域；时间用于审计，因果靠已提交事件序号与前驱引用。稳定业务索引按各接口列出的绑定键去重，同键同载荷重试返回原回执、同键异载荷拒绝；内容摘要相同也不能跳过权限/版本/主体验证。读回经受信索引定位 Store，再核摘要、生产者、当前权限、作用域、快照及因果。无已登记解析器拒绝；旧记录只读，新分支/字段语义用新版本和显式适配器。三开关作为新信封的三个顶层常量，旧记录不补值，包遵循 A6 原有边界。

### B.1 统一证据信封和失败审计（P1 → P2/P3/P4/P5）

`minari.evidence/1` 以 A4 的 `schema_version/kind/binding/producer/payload` 为核心，增加下列共用块；引用的原始记录仍由各自 Schema 解释。

| 块 | 字段、语义及责任 |
|---|---|
| 身份 `binding` | `source_store_id/run_id/task_id`（任务分支）；`node_id/graph_revision/node_version`（节点分支）；按实际阶段携带 `work_item_id/request_id/round/attempt/invocation_id/candidate_id/action_ref`，真实根使用根节点。Session 关联 `session_id/session_turn_id/repository_snapshot_ref` 三者同有，否则 `session_absence_reason`（例如历史无证/非原生/单轮未绑定）。未启动/外部候选只带已登记来源或已接受任务身份，禁填未产生的身份，以 `identity_status/missing_identity_reasons` 声明。 |
| 来源与生产者 | `producer={kind,id,version,authority_ref}`，由接纳入口验证。 `source={source_refs,source_snapshot_refs,permission_ref,as_of_ref,inheritance_ref?,input_refs?}`，派生必含输入引用及 A4 继承；既有权限、许可、污染、禁训、发布及保留集均由受信来源/继承原件决定。 |
| 血缘 `lineage` | `status,registry_snapshot_ref?,component_id?,group_id?,group_basis_ref?,split_policy_ref?,group_split?,usage_class,reason_codes`。`usage_class` 为 `internal/benchmark_only/reserved/quarantine/unknown`，与三值 split 正交；评测补充与保留记录禁止分派到训练，未知或冲突禁止作有效评估组。 |
| 证据 `payload` 与链接 | `kind` 由 A4 和本稿登记分支决定，如请求、原响应、适配、状态事件、检查、接纳、差异、缓存事件、归因、资格、测量；`payload` 用各分支的闭合对象或对应 `artifact_ref/media_type/byte_length` 字节描述符。`evidence_refs,causal_refs` 有序因果保留顺序，集合类排序去重，禁止自引、循环和未来引用。独立检查引用 B.4，推测只作为咨询。 |
| 训练用途 `training_use` | `origin_class,target_ids,eligibility_refs,reason_codes`；A6 原生角色来源枚举沿真源，外部转译在外部来源分支，禁止升级为原生。`target_ids` 只列已执行资格评估的用途，资格由 B.3/B.6 派生。 |
| 准入 `admission` | `scope,status,decision_ref?,reason_codes`；scope 为 `runtime_use/isolated_audit/review_only/formal_training`，分别记录受理/隔离/拒绝/缺证，不跨 scope 传递许可。formal 在本期一律 `not_admitted`。 |
| 测量 `measurement` | `status,measurement_refs,missing_reason?`（有 B.5 回执才记录引用，否则注明尚无/不适用）；训练行和 Runtime 判断不得从信封摘要推测指标。三个 false 不由测量、收益或标签覆盖。 |

P1 在原 Store 的工件和索引上登记，NodeGraph/NodeQueue/NodeRounds 仍是状态与身份真源，LineageRegistry 仍是血缘和用途的受信登记。复用 `Store.artifact/read`，发布索引在对应状态事务中提交，只读者以已提交索引为入口。原件先持久化再提交索引，崩溃残留的未引用文件无消费效力。跨注册表更新用预期快照加幂等回执；Store 证明提交完成前维持待对账状态，读回时发现注册表头或用途冲突重新核对。无第二个 Store 或队列。

P1-02 以 `register_source/register_family/register_task/record_usage/resolve_group/readback` 扩展受信索引；登记事件带来源/版本/证据/用途/前驱摘要。执行 A6 粘性组件分派：安全默认 80/10/10、`min_groups_per_eval=1`、`seed=minari-split-v1`；先锁历史连通分量，再按版本化排序、配额余数和 tie-break 分派。评估组不足显式阻断，历史用途缺证维持隔离。近重复评分只是审查线索，语义同源合并须受信证据；以 ExclusionTable 将同源/保留/评测衍生挡在训练检索外。迁移产出旧包摘要/旧用途/证据/组件/冲突/处置/新快照，保留旧行原样。

失败审计使用 `minari.failure-event/1` 的 `subject_ref,event_seq,stage,status,category,reason_code,execution_ref?,diagnostic_ref?,attribution_ref?,predecessor_ref?` 和 `minari.failure-pair/1` 的 `pass_ref,fail_ref,task_id,node_or_duty_ref,component_id,comparison_basis_ref,temporal_relation,review_ref,training_eligible=false`。任务、工单、调用、轮次各用独立分母：从接受任务及实际计划/调度事件数未启动，按真实 invocation 统计开始、返回、未结算、执行 PASS/FAIL/UNKNOWN/NOT_RUN、停止、中断，逐项附原引用；无调用不造 invocation。Runtime 记录通用异常与 DX 诊断证据（原调用/工作、失败阶段、脱敏错误、`PROTOCOL_SCHEMA` 等类别及可用回执）；`attribute_failure` 只按独立可信反证路由，推测/缺证停在诊断。配对先固定比较条件，在同 task、family、节点责任、可见条件及同一独立检查器下匹配真实 PASS/本地 FAIL；版本变化须有对应证明，训练保持关闭。P2 写事件，P1 重放，P4 报分布，P5 消费诊断引用；根反证仅保留根范围。

**必拒变异。** 换 Store/版本/身份、漏原件、调包生产者、扩大可见权限、发布半写条目、真值开关或新信封漏开关、将 benchmark/保留/已训族迁入正式训练或独立评估、跨 family 配对、以 UNKNOWN/AI Review 作独立 FAIL、覆盖前轮或按重试重复计数，一律判红。

### B.2 Session 与语义缓存（P1 身份，P2 执行）

| 对象 / 版本 | 字段与不变量 |
|---|---|
| `minari.session/1` | `session_id,repository_id,workspace_binding_ref,initial_snapshot_ref,created_event_ref`。Runtime 创建、持久化并发号；同仓库可有多个 Session。同一 Session 绑定同一授权仓库工作线。仓库快照含 `repository_id,revision_id,tree_digest,worktree_overlay_ref?,parents,authority_ref`；工作树增量须可追溯至基版本及真实 overlay 摘要。稳定 repo ID 来自项目登记，目录名、题号、相似文本都不能派生 Session。 |
| `minari.session-turn/1` | `session_id,turn_id,turn_seq,previous_turn_ref?,expected_head_ref,request_ref,task_binding,repository_input_snapshot_ref,inheritance_ref,accepted_event_ref`。首次禁用前驱；稳定 `task_binding={source_store_id,run_id,task_id}`，同轮内部 node/round/attempt 保持各自身份。首次/后续需求各有其真实 Task 绑定；内部重试和恢复沿同一绑定。任务结束记录 `turn_ref,repository_output_snapshot_ref?,contract_state_ref,business_snapshot_ref,settlement_ref`；有效输出基于授权提交，未写入沿用当前输入快照。 |
| 契约继承工件 | `previous_turn_ref,previous_contract_state_ref,repository_snapshot_ref,retained_refs,expired_refs,changed_refs,dependency_diff_ref,authority_ref,validation_refs,reason_codes`。后续需求继承适用义务、端口、事实和契约；投影只含当前责任和最小权限。父契约/原始需求/全局约束变化才重调 L1；局部差异走当前 L2/L3 及现行修订门禁。涉及新节点版时由独立验证者签新凭证，旧凭证不改绑。 |
| `minari.semantic-cache-event/1` | `session_id,turn_id,task_binding,node_binding,kind,key_basis_ref,event_seq,previous_entry_ref?,entry_ref?,validation_refs,authority_ref,reason_codes`。`kind=HIT/MISS/INVALIDATE/UPDATE`。键依据含仓库身份/快照、冻结 BIR/BCS/Primitive 目录及 Validator 版本、归一契约/义务、依赖摘要、生产作用域与授权；记录原语义工件引用。索引命中只是候选，必须核当前适用性与读取权限；快照改变时须显式核增量影响，保留可重用工件并发新版本回执。语义变更或撤权使相关后继失效，刷新追加 UPDATE。重启从已提交事件恢复。 |

接受新需求使用 `advance_session(session_id, expected_head_ref, request_ref, repository_snapshot_ref)`：校验真实前驱、当前仓库和授权后原子登记新 turn 与任务绑定，重复提交读回原 turn，竞争写入必须用新头重提。首期同 Session 顺序推进需求接受/提交，工单调度仍按真实状态；针对一个暂停的 Session，其他 READY 工单/Session 可以继续。跨任务使用旧轮工件仅能走显式继承与新轮授权投影，旧引用留在原位置；不得调用 A4 同任务引用的捷径。P2 写 Session/图/缓存事件；Runtime、P3 重放、P4 分母及 P5 审计按引用读，A6 v1 通过动作/Store 反查 Session，无须扩展闭合行。旧 Task 无法证明 Session 时如实声明原因，不能由导出器反推。

**必拒变异。** 拼接两个独立题、假造下一轮、跨 repo/overlay 错链、旧头争用覆盖、复用撤权或陈旧 BCS、改写历史、把刷新缓存记为模型动作、固定先执行 L1 再执行其他角色、正例命中却跳过重新验证有效性，均判红。正例至少覆盖同一工作线的两次真实需求接受：第一轮建立并独立验证契约；第二轮合法继承一项、变更另一项并触发其依赖闭包失效，未受影响兄弟继续；重启回放还能读到原轮和新轮。D5 前验证此机制，真实教师与真实使用分布仍待 D5。

### B.3 M-13 A6 目标行及 Normalizer 输入（P1-00 → P5-01 → P5-02）

按 NE:D-14 登记行 `minari.a6-role-row/1`、排除 `minari.a6-exclusion/1`、清单 `minari.a6-bundle/1`。闭合 Schema 直接编译《Schema 职责》A6（NE:D-01..15），使用该节的条件表与字段，不从当前 `_ROW_KINDS` 推断。公共字段为：

| 域 | 冻结字段或条件 |
|---|---|
| 身份 | `schema_version,record_kind="row",export_id,bundle_id,run_id,source_store_id,root_task_id,node_id,graph_revision,node_version,work_item_id,role,row_kind,round,attempt,invocation_id,call_id,candidate_id,action_ref`；角色条件使用真源规定，真实候选才有候选身份，L0 专节核 `request/action_seq/steps/response/wake`，缺可信身份出排除。 |
| 切分/来源 | `group_id,group_split,group_basis,source_inheritance`；保留 A6 verified/denied_or_unverified 两支，禁止以摘要或历史已用取代当前发布权。 |
| 载荷/判定 | `input={system,visible,tools}`、`output={raw,adapted?}`、`feedback?`、`validator,validator_refs,evidence_refs,origin_class,supervision,loss_policy,outcome,audit` 及三 false；`audit` 保留实际请求响应、来源登记、权限/发布回执及原件摘要。只允一份对应 `l0/l1/l2/l3` 角色对象，L0 确定性回复仅作证据。 |
| 枚举 | L0 `l0_lookup/l0_observation_ref/l0_clarify/l0_stop`；L1 `l1_split/l1_direct/l1_revision`；L2 `l2_ask/l2_propose/l2_plan/l2_behavior/l2_bind/l2_stop/l2_typed_hole`；L3 `l3_implement/l3_stop`。按登记实际 wire+入口映射，已有 role v1 受理映射不改称 v2。 |
| 反馈 | 后轮 `{predecessor_ref,change_kind,change_ref,feedback_ref?}`；`independent_failure/feedback` 必含可信反馈；`gap/gap_expired/decomposition_change` 禁用 feedback_ref，用真实唤醒/失效/变更回执；首轮、无候选重领和 L0 禁用反馈信封。L2 必是本节点 n−1 轮；L3 重实现含前候选、新工单和最新合法 `l3.revised_l2_ref` 或 A6 明确的合法直入分支。 |
| 标签 | A6 优先级为 quarantine → 本作用域独立 FAIL → 完整角色 PASS 正候选 → 真实停止/中断 → unverified → diagnostic_gap → unknown；同作用域判定，不向子行传播根 FAIL/PASS。 `supervision.eligible` 与 `outcome.positive_candidate` 双向一致，B.6 所禁 L1 分解/修订在发布目标预览中保持隔离。 `loss_applicable=false,supervised_segments=[]`；正式训练关闭。 |
| 排除/发布 | 每个实际动作恰一条主记录（保留行含隔离，或排除）；排除有 `exclusion_id/reason_code/action_origin/detail/missing_identity_reasons` 及 A6 原有共享字段，禁用载荷/损失；无发布权只出可授权最小回执，连回执都不能读则拒包。包只含 `rows.jsonl/exclusions.jsonl/manifest.json`；manifest 有 A6 完整版本、来源快照/只读证明、各表分母、`split_policy`、对账、泄漏扫描和文件摘要。 |

接口为 `build_a6(snapshot, registry_snapshot, policy) → bundle`、`verify_a6(bundle, trust_context) → errors/readback_receipt`、`consume_a6(bundle, scope, authority, target_id?) → audit_records_or_denial`。A6 参考验证先查包/版本/摘要/对账/扫描/唯一性，再查授权、逐行继承、角色因果、目标资格及切分；任一完整性失败整包零候选，formal 返回 `FORMAL_TRAINING_NOT_ADMITTED`。基础隔离审计读回沿用现有权限；额外 `review_only` 候选 API 按 E-02。导出 ID 与 bundle ID 按 A6 NE:D-08 域分隔和内容计算，同输入重放稳定，重复跨包拒绝；独立目录完成验证且扫描 PASS 后原子发布，目标已存在即拒绝。Source registry 按 A6 NE:D-09 显式覆盖 RD-09、EXP-10、role v1/v2 与旧 rd10；旧 guarded 行、A6 目标行各由自己的版本解析。可重导的历史动作从原件按真实可证字段派生，历史输出保持原判定，缺件只读隔离或出排除。Session/配对/测量等走 B.1 引用关联，避免改变 A6 闭合行或向包添加第四文件。

P5-02 输入即 P5-01 读回的已验证行和授权用途回执。输出 `minari.normalized-segments/1` 的 `row_ref,target_id,representation_version,segments,template_ref,tokenizer_ref,source_digest`；每段有 `kind,text,origin_ref,loss_eligible=false`，分段 kinds 以 A6 `masked_segments` 加 `output.raw` 为闭集。保留实际 rollout，审计、许可、独立答案/验证等禁止加入模型串；模板包装、输出 Schema、可见输入、工具与特殊 token 一律屏蔽。预览只提供离线结构和拒绝证据；逐 token 验证用隔离 fixture 计算目标段映射并证明无授权时优化器得到零样本。不同 tokenizer/chat template 的语义分段相同，模板有歧义或 token 跨边界无法安全归属时拒绝。版本绑定原模板/tokenizer/策略，不把旧八视图 `prompt/completion` 静默提升为 A6。

**必拒变异。** 旧枚举改版本、按阶段捏造动作、同包重复或串版、伪造 PASS/tamper manifest/NOT_RUN 扫描、跳前驱或填更旧 L2 修订、把保留族或无权限记录变正例、根 PASS 覆盖局部判断、工具/审计/答案/包装/特殊 token 进入 loss、正式入口回落预览或把预览授权用于训练，均判红。

### B.4 独立验证中心（P3，Runtime 与工厂共享执行/证据口径）

共用工具排队和回执语义；独立审查者控制预注册、oracle 与变异，用分离账户/权限执行验证。生成者不能创建可信验证授权、读取私有期望或给自己签 PASS。执行器先确定性检查；该中心复用现有 Store、`verification_receipts.py::build_receipt/validate_receipt`、`layered_harness.py::IndependentTestRunner/L3PatchVerifier`、C7 evaluate 与 Runtime 独立检查入口。验证中心引用已执行的原件，继续使用现行 Validator/准入。

| 次序 / API | `minari.independent-verification/1` 子记录与条件 |
|---|---|
| 1 `freeze_input(subject, checker_policy, authority)` | 独立审查者登记 `evaluation_id,subject_binding,family_and_split_ref,repository_snapshot_ref,public_input_ref,visible_permission_ref,validator_and_profile_ref,environment_ref,rubric_ref,execution_budget_ref,fixture_kind,frozen_event_ref`；检索任务还冻结 `catalog_snapshot_ref`、合法集合/三值判定规则、查询族及扰动策略。审查域另存 `oracle_ref,holdout_ref,mutation_plan_ref`，生成端只拿公开输入授权投影和评测句柄。冻结后改变输入、oracle、阈值或环境必须新评测版本，原结论保留。 |
| 2 `submit_candidate(evaluation_id, candidate, invocation_binding)` | Runtime 将 `submission_id,candidate_digest,candidate_ref,visible_input_digest,generator_id,invocation_binding,submitted_event_ref` 固定到 Store；身份来自实际调用/授权外部候选入口。L2 行为题必须含明确预测/逆向约束/状态断言及观测位置定义，已有公开样例可引用，提交后禁止补答案。重复提交同一身份返回原回执，变更构成新候选与新序号。 |
| 3 `execute_verification(freeze_ref, submission_ref, verifier_grant)` | 校验同 snap/作用域、角色分离、提交序号先于首次对候选运行或揭露结果，执行真实独立检查；产 `execution_id,checker_id,checker_version,execution_status,verdict,executed_case_refs,observation_refs,started_event_ref?,settled_event_ref,reason_codes`。PASS/FAIL 仅由适用的已执行独立依据签发；执行后仍不足报 UNKNOWN；未执行报 NOT_RUN；基础设施失败独立归类。 |
| 4 `persist_evidence(execution_receipt)` / `read_verdict(evaluation_id, submission_id, scope)` | 绑定冻结/提交/实际执行、被验对象摘要、权限快照、结论和私有原件的受控引用，产不可变 B.1 信封；`public_feedback_ref?` 只给经授权的真实最小观察，oracle/参考实现/隐匿标记留在审查域。普通 Runtime 读合法经绑定 verdict/反馈，P3 审查读原件，P4/B.5 引执行回执，P5 仅取已授权证据。 |

M-07 每题在预注册计划中选至少三类适用的关键语义扰动并逐个检出，类别从分支删除、边界、异常传播、顺序/稳定性、副作用缺失等选择；不足适用实例时列证据，交独立审查补齐适用反例后才收题。运行合法原版/等价对照。独立审查先给 `semantic_error/equivalent/unresolved` 分类与证据；语义错且原测试放行即题目失败，等价变异存活不扣分，等价性未证、变异构造或环境失败不计为成功检出，保留缺证分母。M-05 的合法性标签由冻结语义规则确定，置换排名、降位与近名干扰只改变排名表现，未选合法项保持合法；无匹配和信息不足保留独立结果。M-10 的观测锚点只用可外部复验的状态/输出/条件；允许满足同一语义的不同内部实现路径，独立执行发生在预测固定之后。

**必拒变异。** 同一主体生成和认证、事后写预测或补造运行、交换候选/环境、原始暗标泄漏、无执行的 PASS、把等价变异计检出或让存活语义错误题过门、排名决定标签、用评测 catalog 派生正式训练、把实现内部步骤强作唯一答案，均判红。P3-04 用此接口跑各自独立的 D4 反例，它们与 M-07 题测反例分别记账。

### B.5 测量 ingestion（P4 写，P1/P3 提供引用，P2/P5 消费合法视图）

`ingest_measurement(record) → measurement_ref` 使用 `minari.measurement/1`，字段如下。测量读回不能直授训练资格、派发权限或图拓扑。

| 字段 | 冻结语义 |
|---|---|
| `measurement_key,kind,subject_ref,environment_ref,rubric_ref,observer_ref,previous_ref?,cohort_ref` | kind 为 `difficulty/training_value/validity`，绑定 task/family/保留集与实际授权范围、提交的代码/图/策略版本及 rubric。重评同 dimension 与 subject，显式前驱/证据变更；模拟实验与真实校准 cohort 独立。 |
| `status,executed,attempts,attempt_refs,execution_refs,evidence_refs,reason_codes` | `status=MEASURED/UNKNOWN/NOT_RUN`，`executed` 为是否有已完成实际执行，attempts 为唯一实际尝试数且等于引用数；未启动为 0。失败/中断可保留已发生实耗但不造结论。MEASURED 必须 executed=true、适用执行与独立证据非空、rubric 有效；证据缺失/执行结论不定用 UNKNOWN，未执行用 NOT_RUN 并说明原因。 |
| `actor_class,model_ref?,adapter_version?,policy_ref,tokenizer_ref?,workload_class,time_ms?,usage?,value?` | actor 区分 teacher/student/tool/fixture，真实性由调用/执行原件证实；耗时非负、可缺但说明原因；`usage` 按输入/输出/总 token 和 `reported/estimated/unavailable` 分列，注明 tokenizer/估算器版本，未知量不写 0；只在 MEASURED 携带 rubric 定义的 value/单位。 |
| `comparison_ref?` | training_value 实测必填，含对照、目标指标、评估 family、任务/预算/权限对齐与效果分母。difficulty 区分 C6 target/estimated 与 teacher/student measured，只有本接口可产生后两类真值；validity 来自独立测试/变异/行为检查，禁止由难度或高评分替代。 |

P4-01 把八类意图（功能新增、修复调试、补全、行为保持重构、API 兼容、测试、性能资源、配置依赖）与八类行为（状态管理、异常、数据转换、生命周期、资源、副作用、边界、模块依赖）作为两个证据分类集合，按版本存 `subject_ref,dimension,tags,evidence_refs,status`；无证 UNKNOWN，统计 repo/family/task/node/有效监督 token、每格空缺和挂起/失败等状态分母。P4-02 同样登记 `teacher_policy_ref`、provider/model、模板、温度、合法候选/未选数、路径和长度分布；R3 等未验证材料只作诊断。真实校准时预注册风险及独立分层、基线、预算一致的对照，先记录小批次执行/缺证/不可用和重复性再讨论采样策略。许可、调用和正式训练范围未授权时保留相应未测值；如 D5 当期不允许训练实验，training_value 的实际训练收益依旧未证实。

**必拒变异。** 用 shape/估计或 Mock 代实测、缺 rubric/attempt/执行来源却填 MEASURED、篡改时间与 token 来源、抹去前次评估、以相同 family 跨 split 声称独立、变更教师或排名后改硬标签、用监控配额锁拓扑，均判红。P4 将字段映射到 C6 难度槽和 `requirement_origin.reassess` 版本链，保留原评估。

### B.6 L1 逐训练目标资格（P1-03 策略，P5 双端执行）

`evaluate_l1_eligibility(subject_ref, target_id, evidence_context, policy_version) → eligibility_ref` 产 `minari.l1-target-eligibility/1`，闭合字段 `row_or_subject_ref,target_id,policy_version,origin_class,source_inheritance_ref,role_evidence_refs,objective_evidence_refs,decision,reason_codes,review_only,training_eligible=false`。 decision 为 `ISOLATE/INSUFFICIENT/REVIEW_CANDIDATE`；review_only 仅在候选决定时为真，API 可见性仍按当前授权。目标登记闭合，初始含 `autonomous_decomposition/requirement_recognition/formalization/contract_construction`，其他另注册并冻结证据条件后受理。所有非禁止目标先核实际动作、可见输入、来源分组、许可、禁训、污染、独立角色结论、是否与目标作用域一致；满足这些仍需下表证据。

| 目标 | 特定资格规则 |
|---|---|
| 自主分解 | L1 split/revision 的分解、分配、改结构/修订监督强制 ISOLATE，包括真实 autonomous + 独立 PASS。按实际目标内容核验，拆分动作改名或把修订输出裁片伪装成专业化也不得放行。 |
| 需求识别 | 真实已记录的需求识别目标与原始可见内容，每项目标/遗漏有独立判断，前轮或根级 PASS 无法替代。 |
| 形式化 | 实际形式化产出，现行授权/Validator、语义覆盖及适用的独立证据，禁止以事后 BIR 转译冒充模型监督。 |
| 契约构造 | 独立证明实际输出与义务、范围、端口、约束对齐，目标证据须能与拆分/修订动作独立定位；原件只支持分解监督时仍隔离。 |

写入/读取都由同一版本策略重算。A6 角色行标签表示现有动作证据；被隔离的 L1 分解/修订行保持审计且 `supervision.eligible=false`，逐目标结果用 B.1 引用链接。若一段实际专业化原始输出可由独立证据证明，资格接口能记 REVIEW_CANDIDATE；没有登记的 A6 动作和目标表示时只存资格诊断，禁止合成角色行、把隔离行变成正向 A6 行或开正向训练入口。这保留 L1 专业化研究空间和本次明确的自主分解隔离。

**必拒变异。** 任意 L1 分解/修订行注入 autonomous/PASS 或在消费者改写 eligibility；把同一拆分输出改名为需求识别；以根 PASS 或审计注释填目标证据；把其他合格目标混入自主分解集；用统一 layer=L1 拦掉真实、合法且目标证据齐备的需求识别对照。前四种是错误放行，最后一种是误拒。

## C. Teacher harness 与部署 Runtime 的共享边界

Runtime 架构 §4 允许单 Worker 的逻辑队列，§6 区分语义与引擎内部状态，§9 给出了历史模块映射。这里以当前持久节点链为共同核心，harness 接入同一核心，部署入口独立传各自的授权、工作区和模型适配器。

| 共用组件 / 语义 | 已有代码锚点（现状） | 实施边界 |
|---|---|---|
| 状态机与任务/局部入口 | `recursive_runtime.py::RecursiveRuntime.start/step/_advance/_finish`；`recursive_production.py::ProductionRuntime.start/_project_teacher` | 共享按事件和就绪状态派发及四套结算（生命周期、任务终态、工单结果、独立业务判定），保留 L0/L2/L3 合法直入、L1/L2 实际结构提案、预算、停与反馈。生产工厂来源和审批适配留在外层。 |
| 节点、队列、工单与轮次 | `node_graph.py::NodeGraph.revise/dependencies_ready` 与 `NodeGraphStore`；`node_queue.py::NodeQueue.claim/complete/revise_graph/interrupt`；`node_rounds.py::NodeRounds/RoundBudget` | 一套持久 Graph/Queue/Rounds；历史 `role_queue.py` 仅作旧入口兼容。领取事务检查当前图和依赖；等待、并列 READY、恢复、精确唤醒、失效与幂等在两入口同义。 |
| Worker / 适配器 | `RecursiveRuntime.step/run/_settle_interruption/_decide`；`recursive_production.py::TeacherCall/ProductionRuntime._decide`；`layered_harness.py::StatelessRoleInvoker`；`teacher_harness.py::TeacherHarness.propose` | 首期 Worker 按 claim → dispatch → settle 驱动公共队列，单线程也要在客户等待时运行其他 READY 项。异步预留请求/响应关联：`dispatch(work_ref,expected_graph_revision,node_version,invocation_id,deadline,budget_ref)` 与 `settle(invocation_id,result_ref,dispatch_ref)`；当前同步 adapter 走同合同。取消/重启/迟到结算检查持有者、版本、dispatch ID 与累计实耗，旧响应只审计。未来 Model Manager 和引擎适配器复用协议，模型加载、并发/驻留和设备管理有各自生命周期。 |
| 权限、L0 与 L3 局部工作 | `recursive_production.py::_initial_facts/_project_teacher/respond`；`recursive_runtime.py::ProjectArtifacts.lookup`；`l3_composition.py::claim_implementation/create_composition_order/cancel_implementation`；`root_verification.py::verify_root` | 共用真实依赖发布、最小投影、同键 ask、原义务校验、取消/授权重派与实际交付同工件；独立 verifier 和真实工作区授权由入口注入。 |
| 证据/回放/计量 | `common/storage.py::Store.artifact/read`；`RecursiveRuntime._call/_event`；`trace_ledger.py::TraceLedger/normalize_token_usage`；`recursive_production.py::diagnostic_receipt`；`failure_attribution.py::attribute_failure` | 共用 B.1 身份和事件、计量状态、独立凭证与审计权限。工厂历史 TraceLedger 可经适配读回，统一运行语义以实际 invocation 与 NodeRounds 为准。 |
| Session/仓库演进及 BIR/BCS 语义缓存 | `NodeGraphStore.load/revise`、`NodeQueue.revise_graph`、`ProjectArtifacts.lookup`、`ProductionRuntime._initial_facts`、`l2_reasoner.py` 的 initial_facts 版本核查 | 当前可复用增量、工件和事实投影基础；按 E-05 缺口补 B.2。Runtime 才是语义状态/工件引用权威，权重/KV/张量由引擎管理。KV 分级、驻留/预取、物理并行、跨引擎实测仍留在部署研究。 |
| OR、BIR/BCS 与 Primitive 消费 | `or_selection.py::resolve_selection/validate_selection_credential`；`node_graph.py::composition_contributors`；`recursive_primitives.py::retrieve`；`data_factory/adapters/validator.py` | 共享硬验证、合法候选/受权策略和现行冻结目录。策略未覆盖是安全结算，未选分支保留证据；评价辅助未接通。 |

| 工厂专用 | 现有位置与隔离边界 |
|---|---|
| 教师数据采集/试生产 | `teacher_harness.py::TeacherHarness` 的 sample receipt、去重与 repair bridge，`teacher_batch.py`、`teacher_budget.py`、`ProductionRuntime._source`、MockTransport 和课堂教师预算。保留在工厂入口，提取调用及状态共用层。 |
| 数据治理、构造与实验 | `lineage_registry.py::LineageRegistry` 的训练/评估用途台账、`contamination.py::ExclusionTable`、`task_constructor.py::distribution_report`、`requirement_origin.py::reassess`、`recursive_scoring.py::reconcile`。Runtime 消费权限或语义校验凭证；工厂持有任务采样、历史训练用途、独立 benchmark/留出与教师策略诊断。 |
| 训练行、评分学习与训练发布 | `node_export.py::build_guarded_role_view/consume_guarded_role_supervision`、`dataset_export.py`、`training_consumption.py::build_chat_example/verify_example`。部署不承载 A6 合包、loss、训练器或正式发布；独立 oracle/答案不会随共享执行适配器进入部署模型视野。 |

## D. 工单、研发 token 与墙钟估算

| 范围 | 工单 | 研发 token | 顺序工作日 | 三路墙钟 |
|---|---:|---:|---:|---:|
| 审计 §4.2 基线，M-01..13 | 33–46 | 675–1,305 万 | 46–79 | 审计未给三路值 |
| 本设计必做，含 Session、D4 补证、集成 | 18（P1 4、P2 5、P3 4、P4 2、P5 3） | 1,060–1,925 万 | 64–110 | 30–52 工作日 |
| 若触发 M-14，五语建设的条件增量 | 1 个协调工单，实施规模约为审计 5–8 个可独立验收单 | +100–220 万 | +8–14 | 若占关键路径 +8–14；工具链或独立人审等待另计 |

可复算排程取保守同步点：先 P1-00 3–5 日；三路并行分别为 P2-01..05（16–28 日）、P1-01..03 再 P5-01/02（19–33 日）、P3-01..03 再 P4-01/02（18–30 日）。第三路的 P3-02 可先用冻结向量做排序实验，受信快照端到端读回留在同步点后；第二路的 P5 先用已固定合同接线并把实际 Runtime Store 四路读回留在集成阶段。并行段取 max=19–33 日；共同独立复验 P3-04 3–5 日，最终 P5-03 5–9 日。因此合计 30–52。假设三路执行和独立审查者可按时到位、共享文件按 A.5 串行交接，每票日数含定向双模和通常返工。既有全量日志每模约 87–88 分钟，最终双模串行一轮约 3 小时，包含在 P5-03；重跑、固定夹具、人审和审批等超额等待可能延长墙钟。研发 token 包括独立复验与评审，非实测，也不代表经费额度。D5 教师 token、等待和真实测量、外部清权/桥接、正式训练与部署实验另算。

减少的是重复搭建信封/Store 对账、验证夹具、切分登记及训练 adapter，以及把相关变更合为有明确边界的交付票。18 对 33–46 的票数包含更粗的切法，单个跨模块票仍含多个独立签收点，无法据此计算节省率。并行缩短等待，仍需逐一证明冻结、源权限、独立验证、动态调度、D4 13 项、22 条失败以及新 Session 验收。工程量估算高于审计基线，主要增加 D4 未覆盖的独立矩阵/集成、Session 的仓库推进与语义失效、工厂和 Runtime 共享合同。审计区间原始范围和本稿不同，区间重叠也无法证明已节省具体研发 token。

## E. 用户裁决及与真源的冲突登记

现有强制门槛持续生效。可逆工程选择已定，包括沿用 canonical、版本化闭合 A6、同 Store 关联审计、所有仍可运行入口共用 OR 门禁和三 false 的新信封规则。下列事项只在触发条件达到而既有授权不足时等待用户拍板。

| 裁决 | 选项与代价 |
|---|---|
| E-01 OR 裁决凭据（D4-06） | 优先从原始授权材料核对 CORE09C §OR 所记 07:38 口径，带出处入册；若只有二手转述，请明确批准相同责任/终态/凭证范围后登记，或维持现有暂停范围、继续关闭无策略路径。后者保留 D4-06 阻断。质量评分辅助如果以后成为业务需要，另选可独立验证的策略、模型和授权，须额外实测。 |
| E-02 NE:D-01 预览可见性 | 若后续附录裁决及原话足以覆盖明确的获授权候选 API，按 `review_only` 接口闭合；如未覆盖，需选 A 授权审查者仅见验证过的预览候选（增加发布、泄漏与读回独验），或 B 只提供既有授权审计读回、训练消费者零行（少一个暴露面，减少候选批量审查便利）。formal 两者都关闭。 |
| E-03 D4 旧断言与原子撤回的迁移范围 | D4 §4 明示需裁决 #1–3/7/19/21 与 #6/22。可批准语义等价或更严地同步为脱敏反馈和持久 WAITING，并补授权、独立复核的预批准撤回来恢复 #6/22；代价是受控夹具与独立链新增。历史模板路径也可显式归档并用同等合法入口保持其测试义务，代价是历史兼容入口调整和双轨对账。完整双模仍须通过；继续等待则保留失败。固定环境 #4/5/8 与精确 ID 修复可先行。 |
| E-04 实际语言/目标覆盖（U-01/02） | 若 D5 选已验 Python 子集，则列足其他语言/各形态空格，区分历史候选矩阵 20/25 空格与 Python-only 已验证子集可能出现的 24/25 空格，按实际数据报告，逐个补计划使用目标的复审四件套；若选非 Python，则启用 P4-03 及相应工具链、目标复审，五语建设增量见 D。60 个候选全数独立复审另计约 4–8 日，并受工具链和人审排期影响。 |
| E-05 失败诊断用途（U-04） | 当前用 Store 诊断和配对，闭合 A6 v1 无需改动。若以后选正式偏好监督，需批准目标、可见性、负例与因果规则及新 Schema 或独立正式视图，审计 U-04 给出的扩展方案总量级为 5–8 日，实际增量需按复用后的范围复估；继续仅审计可保留全部证据，正式训练用量仍为零。 |
| E-06 D5 真实执行授权 | 在串行收口后，按任务域批准低风险小批或扩大语言/教师/后端的对照批，明确 provider/路由、调用及费用上限、授权任务、停止/恢复、证据用途。小批便于控制预算但测量分层可能不足；扩大覆盖增加协调和预算。无授权则相关实测为 NOT_RUN，正式三开关不变。 |
| E-07 外部路线启动/用途（U-06/07） | 保留独立研究，或另批准只读清权/manifest 试盘点（审计 3–5 日量级及法律/人审），再决定是否启用 X-01..04 的外部适配和桥接；首批可限定权利明确且可独立执行的源，代价是规模收窄。无论路线，未知清权保持隔离，CodeAlchemy NOTICE/第三方权利缺证不能导入；外部 benchmark 不替代内部评估，禁借用外部轨道关闭核心票。 |
| E-08 真实 SFT/RL 研究（U-09） | 按现行选型完成最小 L2 数据机制和 SFT 表示，后续可批准受限 SFT 可行性验证，或在 SFT/锚点质量达到既定证据门槛后另批双层 GRPO（审计 D-01 估 10–20 日另加算力）；恢复其他基座对比须立模型决策、预算和独立对照。现阶段仍为 L1 Granite 4.2 8B 首选、Qwen3.5-9B 对照；L2 Qwen3.5-4B 基座与 Qwen3.8-27B 教师数据。 |

| 真源 / 原文定位 | 冲突、处理与 CI/CA 证据 |
|---|---|
| CORE_INVARIANTS `CI-04/09/10`，原文「异步逻辑队列…单 Worker 可满足逻辑并发」；RUNTIME_ARCHITECTURE §4「初期复用…单 Worker 逻辑队列」 | 命中缓存、固定轮数或顺序模板不能作状态驱动证据。P2 要跑条件干预、等待时兄弟运行、恢复和多 Session，涉及 CA-01/03/04/05/08/09；部署异构与性能 CA-10 未证实。 |
| CORE02_ROLE_CONTRACT「Runtime 生命周期与结算」；SCHEMA_RESPONSIBILITY「L3 工作、候选与执行边界」原文「work CANCELLED」；`l3_composition.py::cancel_implementation` 仍写 FAILED | D4-13 属实现与设计冲突，按现行取消语义对齐；若迁移涉及 D4 已标待裁决的历史测试，以保护既定语义为前提登记。CI-04/06/09/12，CA-01/04/05/08/09 待复验。 |
| CORE02_ROLE_CONTRACT 终态表和 SCHEMA_RESPONSIBILITY「OR 选择与组合范围」原文「禁止按第一个证据或列表顺序选」；CORE09C §OR 与 `or_selection.py::resolve_selection` | 首项回退须关闭；`STRATEGY_UNCOVERED` 是已实现的安全任务终态，任务可 SETTLED，缺证业务 UNKNOWN，已有独立业务快照保留，既不写选择凭证也不标业务 FAIL 或把合法未选标错。证据责任唯一合法/等价资源归 Runtime、局部意义归 L2、全局取舍归 L1；非法决策按拒绝处理。凭证登记沿 CORE09C `minari.or-selection/1` 的 run/task/revision/node/version、义务、候选集合摘要、选/未选、负责者/策略/版本/依据与三 false。E-01 核原话后追加至角色契约、CA、职责和决议；未核对时 D4-06 保持未关闭。CI-02/03/05/08/12，CA-02/04/06/08/09。 |
| CORE02_ROLE_CONTRACT A6 NE:D-01 正文「待用户明确批准」与附录裁决「分离 isolated_preview/formal_training」；SCHEMA_RESPONSIBILITY NE:D-04/05/14；`node_export.py::_ROW_KINDS` | 正文候选权限与历史裁决的覆盖范围需按 E-02 核对；A6 工程版本及闭合枚举可先冻结，旧枚举未迁移仍是缺口。角色原 wire 及既有准入不因 A6 字面版本而变。CI-07/13，CA-07/08/09；正式消费与效果 CA-10 缺证。 |
| CORE02_ROLE_CONTRACT A6 原文「L1 分解与修订监督…不进入正式自主分解训练集」；SCHEMA_RESPONSIBILITY A6 的 `supervision.eligible` 是角色候选标志 | 审计 M-02 易被读为全 L1 永禁。本设计按 B.6 实现指定目标隔离和独立专业化证据规则；A6 正候选/实际训练/预览权限沿各自门禁。CI-01/02/07/13，CA-03/07/08/09，专业化效果 CA-10 待实测。 |
| SCHEMA_RESPONSIBILITY A4「串任务始终拒绝」和 A5「失效和复用都必须有快照证据」；RUNTIME_ARCHITECTURE §6「Runtime 管理语义缓存和缓存引用」 | Session 跨需求只通过新增继承记录、新轮最小授权投影及独立验证新凭证，原证据继续受原作用域限制，A4 的普通消费仍拒串任务。关于多会话、异构引擎与缓存性能的生产结论继续未证实。CI-02/03/05/06/08/09/10/11/14，CA-03/04/05/06/08/09/10。 |
| CORE_INVARIANTS `CI-07/13`、CORE_ACCEPTANCE `CA-06/07/08/09`，角色契约 NE:D-13「外部 benchmark 只补充」及切分「禁止拆组」 | P1/P3/P4 共享工具、分布统计和排序实验都保留独立性、有效内部分组和冻结覆盖。D4 独立矩阵、真实来源、历史迁移、非 Python 实测仍需对应证据。CI-07/08/12/13，CA-06/07/08/09/10。 |
| CORE_INVARIANTS 与 CORE_ACCEPTANCE 的 2027-01-01 附录状态列；D1/D2 历史报告 | D4-10/11 列出的后续离线/部分实现与正文冲突，P5-03 追加证据和状态、保留历史原表。CA-01..09 的 CORE10 受守卫记录仅在原作用域，D4 待阻断与证据缺口逐行登记。 |

### 对 BIR/BCS/Primitive 机制的改动

本单只新增设计文档。BIR v0.2、BCS v0.1、Primitive v0.2、冻结 Validator 与函数级 coverage 继续沿用；Session、语义缓存和测量只持有版本化工件及权限引用，训练表示保持独立。Primitive 准入、独立 oracle、H1–H20 与正式导出边界维持现有保护。

### 自检清单

- [x] M-01..14、D4-01..16、U-01..09 各有逐项主责；D4 13 项阻断、22 条原失败、F-D2-07、G 系列、L3 CANCELLED、OR 终态和历史报告同步都有单独签收条件。
- [x] E-05 已补 P1/P2，冻结真实 Session/仓库身份、契约继承与命中/失效/更新，保留旧轨迹。L1 判定按用途，分解/修订隔离。
- [x] 六类接口均写明字段、生产/消费、版本、正反例与门禁；M-13 在 M-12 前，独立验证先承诺后执行、留出独立、正确性标签不随排序变化。
- [x] 共同 Runtime 状态、队列、证据、缓存与适配器均有代码锚点；开发并行和验收串行的依赖、顺序与估算可复算。
- [x] 核心真源冲突、CI/CA 及证据范围均登记；不放行 D5 或正式训练。文档静态核对之外的全量、D1/D2 与独立探针仍属后续实施验收。
- [x] 本单无代码、配置、测试、冻结协议或历史报告改动，无暂存/提交、真实教师调用或开关变更。
