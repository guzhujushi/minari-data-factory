# C5 Primitive 检索、提名与反哺接线

2027-01-01 · 基线 `63f8357` 及工作区既有 C2/C4/C6/C7 改动

## 验收口径

在新入口用隔离 Store 和 HTTP fixture 核对候选分母、实际请求、角色回包、持久化和导出。合法无提名、UNKNOWN 未贴负标、超额未展示与硬冲突分别对照。提名和 FIM 修改进入待审记录，授权安装沿用 G4。晋升仅用独立证据与原权威。固定四项变异先判红再恢复。定向常模和 -O。正式训练和真实教师数单列。实现者探针计开发证据，独立 CA-06/07/08/09 仍需独立复验。

## 结论

新入口已接入词法 Top-N 检索、三值判定、原始候选与曝光对账、L1/L2 可选提名和独立 Retriever 隔离导出。离线 L3/FIM 受限编辑经过既有局检后可进入候选与待审流程。临时库的独立证据通过 HumanReviewer 接续到 Verified、Reusable 和正式准入待审。正式 FIM 入口、生产域 AI Review、G4 准入、安装后可见性和执行未获本单证明。

## 旧机制接线与 C1 结案

| 旧机制 | 结论与现场证据 |
| --- | --- |
| Top-N 查询与排序 | 已接通。 `ProductionRuntime.__init__` 默认配置 `PrimitiveCandidateProjector(PureExecution(store, {}))`，`RecursiveRuntime._reason` 在就绪 L2 路径触发 `PRIMITIVE_RETRIEVED`。资源计入现有调用预算。 `PrimitiveCandidateProjector.project` 继续使用 BM25，原分数与排名进入 `audit["candidates"]`，查询取当前节点合同。 |
| 三值与授权引用 | 已接通。 `PrimitiveCandidateProjector._candidate_compatibility` 调用 `executor.bind`，`recursive_primitives.retrieve` 仅让已有独立授权且兼容为 `PASS` 的曝光正式候选进入 `selectable_ids`。默认缺可信算子域时保留 UNKNOWN。选择仍受 `l2_output_schema` 和 `_validate_primitives` 检查。正式语义绑定另经 `_check_behavior`。 |
| 完整候选及证据 | 已接通。 `project` 分设 `filtered`、`top_n`、`context_budget`、`displayed`。原始召回保存在 Store。 `call_links` 核对真实请求与检索、提名引用。`export_recursive_retriever` 用独立 JSONL 视图导出并和 C4/C2 回执共用可信读取。 |
| 角色提名与候选暂存 | 已接通。 `role_schema._with_nomination` 在 L1 初拆/直入和 L2 七动作上加可选闭合字段，复用既有建议签名。 `new_capability` 禁用父引用，`related_state` 条件要求 `parent_ref`，Runtime 核实该父项已出现于本次可见候选。L1 此次入口可提新能力。没有可信父候选投影时相关状态分支拒绝。版本、权限、当前目标和来源由 `stage_nomination` 读取原调用，`normalize_plan_proposal → stage_suggestion → ingest` 走旧候选暂存持久化。 |
| AI Review 与独立晋升 | 离线接通，生产域未证实。 `queue_review` 分别存候选初检和可注入的 `review_candidate` 分析建议。后者 `requires_human_signoff=True`。 `promote_reviewed` 核验待审记录与 `HumanReviewer` 后走 `primitive_ingest.promote` 的独立测试、许可、污染、复用证据门禁。Reusable 建立 `AWAITING_EXTERNAL_APPROVAL` 交接记录，正式准入、安装、发布和执行分别挂账。 `InstallationRegistry._check` 继续要求 `admission not authorized by external trust root` 对应的外部授权。本单无有效发布记录。 |
| L3/FIM 反哺 | 部分接通。 `_implement` 在原 `submit_implementation` 局检成功后调用 `implementation_feedback`。离线批准运行器给出真实编辑、基快照及局部计划，旧 `L3PatchVerifier` 在临时副本应用后验收。Runtime 核对已验制品、节点可写范围与原快照，从实际变化构造 diff 和独立变体身份，再走 `record_verified_local_implementation` 与 `build_family_sidecar`。C2 的正式 FIM 未接通项余下获准运行器、来源许可与隐藏 Oracle 接入、根级独立验收及真实产物消费，转交 C3/D。 |

| C1 编号 | 收口 |
| --- | --- |
| C1-PRIM-01 | 结案。 `reference_candidate` 中 UNKNOWN 可在预算内展示，`applicability` 原样保留，`negative_sample=False`。 |
| C1-PRIM-02 | 结案。 `primitive_candidates` 提供参考解释，`primitive_refs` 提供可选引用。参考项无计划绑定权限。 |
| C1-PRIM-03 | 结案。 `stage_suggestion` 既有 UNKNOWN Candidate 与仅 Suggestion 保持可区分。`queue_review` 即使无 Candidate ID 也能存待审，`promote_reviewed` 拒绝无候选晋升。离线探针实际产生 UNKNOWN Candidate，旧 Suggestion 回退路径用相关回归覆盖。 |
| C1-PRIM-04 | 结案。 `record_verified_local_implementation` 保存 `PENDING_INDEPENDENT_BEHAVIOR_TESTS`，局部整段编辑的 PASS 只作为编辑上下文。验证未过不生成已验证反哺，缺证不生成负例。 |
| C1-PRIM-05 | 结案。预算裁剪记录 `top_n/context_budget`，可信反证记录 `INCOMPATIBLE_CONTRACT`。没有展示或召回的条目没有教师拒绝标签。 |

### 对 BIR/BCS 机制的改动

冻结 BIR、BCS、Primitive、Validator、coverage 口径改动为 0。 `RecursiveRuntime._check_behavior` 仍调用 `validate_behavior(..., semantic_kernel=True)`，并核对行为所用 Primitive 与允许和声明集合。检索、提名、审核和发布待审记录均在运行审计面。 `training_eligible=false`，正式生产及训练导出关闭。G4 仍逐卷取用户决定，12 个候选的实际晋升仍等 HumanReviewer，P4.2 演示卷宗仍 `admitted=false`，M7 正例仍 BLOCKED。

### CI/CA 证据与未验证范围

| 保护项 | 证据及范围 |
| --- | --- |
| CI-04/05/06/09/10，CA-01/04/05 | `_reason` 随就绪工作触发检索并将查询绑定 `work_item_id/graph_revision/node_version`。 `call_links` 复核请求与候选显示。R0 和独立重排记录 NOT_RUN，R1 按实际召回检查，R2 为 BM25，R3/R4 按选择及局检实际事件记录。风险状态或预算切换的独立对照、跨版本交叉复验未证实。 |
| CI-02/03/08，CA-02/03/06 | `_with_nomination` 只增侧字段，L1/L2 主动作按原 Schema 和图门禁接纳。局部提名不创建业务拓扑。固定回包只证明机制，真实自主拓扑未证实。 |
| CI-12/13/14，CA-05/06 | `implementation_feedback` 要求编辑范围、制品与快照绑定。`promote` 读独立证据。`build_family_sidecar` 维持 `fim_adaptation / PENDING_REVIEW`。未验证正式 FIM、正式发行后的可见性或执行、独立根闭合、缓存失效和撤权后的重放。 |
| CI-07/13，CA-07/08/09 | `research_rows` 将适用性、证据状态、许可、权限、教师选择、复用成本和消费准入分别输出。原始教师决策、真实曝光与局检回执可独立读回。四路正式消费、同源切分、独立反例与留出、正式数据漏检审查未证实。CA-10 本轮无验收。 |

### 改动与定向验收范围

- 改动 `data_factory/role_schema.py`、`recursive_runtime.py`、`recursive_production.py`、`recursive_primitives.py`、`retrieval_v012.py`、`node_export.py`。候选暂存、Review、独立晋升、变体和冻结检查复用既有模块。
- 新增 `tests/test_recursive_primitives.py` 三个探针。覆盖 L1 提名与 L2 合法不提名、L2 四候选对账与隔离 AI Review/独立晋升、真实临时副本 FIM 与独立变体。既有测试未修改，无主动跳过或放宽断言。全量与 D1/D2 未列入本工单定向验收。
- 早期探针夹具曾误用未满足前置条件的种子、错误的 FIM 行内锚点及重复导出文件名。已修正夹具并重跑，旧门禁保持原样。
- A2 定稿只给出闭合分支与 Runtime 字段责任，没有给 Primitive 提名字段清单。本单按 HCM §6 及旧建议 Schema 补了可选字段和父引用条件。离线 L3 探针的计划由操作者提供，该计划不作为 L2 自主产出。
- Task Constructor 和需求构造 AI 保持数据工厂侧教师定位。未采集新样本、未扩题。后续任何衍生题沿 C6 六维及难度四分与 C7 五形态软分布及构造约束执行。

### 转交 C3 与待决

1. C3 核对旧入口迁移完整性、历史异常、召回曝光分母和双引用对账，继续沿 C4 的未选中保全及 C6/C7 扩题要求。保留独立验证、FIM 源修订绑定与许可传递、真实触发后产物消费、真实教师预算和 C3/D 正式跑次的检查项。
2. C2 局部再拆分后的现行根回执责任待裁决。深层根闭合 UNKNOWN、既有 f03 失败沿 C2 原报告登记。本单没有修改版本绑定检查。
3. A 阶段 11 条继续登记 `RR:D-03`、`R-D03`、`L3-D14`、`L2-D18`、`L0-D05`、`L3-D06`、`L3-D07`、`R-D06`、`L1-D03`、`NE:D-01`、`NE:D-13`，按原定稿报告的暂停范围处理。C1 非 Primitive 边界继续按原分流。
4. 真实 FIM 与 AI Review 适配和源许可目前只有离线机制证据。G4 逐卷授权、12 候选晋升、安装后发布和验证仍待原权威。本单不产生替代授权。

## 完成计数

| 指标 | 计数与定位 |
| --- | --- |
| 旧机制结论 | 6 类，4 类接通、Review/晋升 1 类离线接通、L3/FIM 1 类部分接通。C1-PRIM-01..05 共 5/5 给出处置。 |
| 主检索探针 | 在 `test_retrieval_selection_nomination_and_human_promotion` 中，1 查询、4 召回和三值判定（PASS 1、FAIL 1、UNKNOWN 2）、曝光 2、选择声明 1。Top-N 省略 1，独立契约冲突 1，互斥。选择声明随独立局检证据保存，未测该候选的 provider 执行。 |
| 提名、反哺与审核 | L1、L2 各 1 个提名，另有合法无提名对照通过。L3 FIM 1 次，使用入站的受限编辑合同与临时副本验证，反哺 1 个候选及 1 个 `PENDING_REVIEW` 变体。三探针暂存 Candidate 共 3，Review 共 4 次（L1/L2/FIM 预审各 1，离线分析 1）。 |
| 晋升与发布 | 主检索探针的隔离 Candidate 独立测试、许可与污染证据通过后 Verified 1，独立复用证据通过后 Reusable 1，正式准入交接 1。拒绝模型权威 1、缺独立 PASS 1。正式准入、安装、发布、对应的实际 provider 执行均为 0。 |
| 独立 Retriever 导出 | 主探针 1 行，候选 4 项，2 个实际曝光。与主调用的 `retrieval_evidence_ref` 和 `nomination_event_refs`（各 1）对账。UNKNOWN 进入正负集合 0，未曝光被标教师拒绝 0，复用成本与正式消费保持 NOT_RUN。 |
| 四项变异 | 白名单外召回被丢弃由导出分母复核拒绝。UNKNOWN 标负和提名自动安装状态各被对应断言判红。FIM 改成 duplicate 被关系断言判红。4/4 判红，4/4 逐字节恢复。`recursive_primitives.py` 与 `primitive_variants.py` 的恢复 SHA-256 前 12 位为 `309a7ee8a9d5`、`28c292e6ba94`。安装变异覆盖错误的自动安装状态，安装事务本身沿既有独立门禁。 |
| 交接及未决 | C3 聚合检查 4 类（迁移与历史、证据、FIM、真实试跑与扩量约束）。A 阶段 11 条、C2 根回执责任 1 项继续待裁决。正式 G4 与 12 候选治理仍属原授权路径。 |
| 工作区与真实调用 | main 的 HEAD 为 `63f8357`，暂存、提交和推送 0。冻结路径静态差异 0，`git diff --check` 通过。真实求解教师、真实 AI Review、真实新样本均为 0。 |

C5 专项双模，常模 3/3、`-O` 3/3。最后收紧 FIM 回传与已核验写入范围及计划目标的对齐后，FIM 探针双模各复测 1/1；四项变异对最终字节重跑。验收只使用离线夹具，不对实际生产调度或正式数据发布签发通过。

补充旧入口回归扩大到 `test_recursive_runtime` 后，两种模式均复现已登记的 `test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected` 失败。按 C2 的现行根回执阻塞登记，原断言和版本门禁未动。扩大回归在该失败后中断，退出 130，不计双模通过。退出前两种模式各记录 C2 守卫入口测试 19 个通过。C5 关联的角色 Schema 定向另行完成，常模 27/27、`-O` 27/27。

其余定向结果两种模式相同。 `test_retriever` 8/8、`test_l2_attribution_retrieval` 14/14、`test_l2_lightweight_plan` 31/31、`test_recursive_scoring` 9/9，共 62/62。连同 C5 专项及角色 Schema，直接相关测试共 92/92，各模式无跳过。额外的 P4 历史回归各 10/12，两项环境错误为 `test_other_independent_oracles` 和 `test_take_locked_target_and_source_doctests`，本机缺 `/tmp/mi-pilot`。两种模式的合并命令各运行 74 项，退出 1（2 个 P4 环境错误）。P4 正式准入和安装未复验。
