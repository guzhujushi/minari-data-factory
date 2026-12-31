# CORE-01 核心设计差异审计

2026-12-30 · 审计基线 `a4f223296b3407e9c73902909bfb0ad172104227`

## 结论

**当前模板路径未通过核心验收。** EXP-10 首轮 10 次与修复重跑 5 次，共 **15 次任务运行、10 道不同题**，全部为 6 节点、深度 2、2 条业务依赖。模型确实返回了入图的节点名称和契约，然而请求与预检已锁定业务角色拓扑。对 15 道不同题另计算 RD-09 合并五题加 EXP-10 首轮十题，结果为 4 道 5 节点、11 道 6 节点，深度仍恒为 2。两批均违反 CA-02/03，固定阶段入口、未落实的 L2 递归及配对状态验证缺口另见下文。

RD-09 的局部验证、真实后轮、依赖 READY、L0 精确唤醒、EXP-10 的局部失败回流及 RD-10 的隔离读回均有证据。应保留这些组件或诊断证据的真实范围。15 次 EXP-10 轨迹按运行身份提出隔离，原件保留，已有业务结果及禁训边界沿用。**本单真实教师调用 0，零写入历史 Store，未改实现、测试与任何冻结件，未执行 git add/commit/push。**

| 结论组 | 结论 | 证据入口 |
|---|---|---|
| 扁平历史 | 角色通信在 12-27 前后具备；Trial7 的 17 个任务各只有 1 个 distinct `node_id`，旧批缺核心局部轨迹。 | `138c34d`、`lw_d_role_worker.py::before_invoke`、Trial7 `role_work.node_id` |
| 模板拓扑与调度 | RD-09 可用模板内的动态叶调度；模板明确预写根子角色、分析叶和依赖，EXP-10 沿用且每题带身份节点。 | `275b05e`、`a4f2232`；`rd09_trial.py::_guide_root/_guide_recursive/TrialRunner.run_task`、`expansion_trial.py::_expansion_guide_root` |
| 实验验证与数据 | RD-10 46 行只支持隔离视图的证据核对。对 EXP-10 内存重建 144 行，有两项 L3 分母不匹配，部分旧正向候选不满足核心监督条件。 | `c2dd1c3`、`node_export.py::build_rows/reconcile_with_store` |
| 专业化、显式状态与部署 | 企划保留独立模型、引擎、显式冻结语义与可调预算。当前数据试跑是单教师、局部计划/绑定和有界实验调度。 | `76f92d6`、`rd09_school_calls.served_model`、`node_round_task_budgets` |

## 企划基线与工单时间线

- v0.8 至 v0.9.0 的本地证据口径来自 `docs/research/archive/MINARI_PROPOSAL_v0.9.1.md` 附录 A 的历史索引。v0.8 的“动态原语”“跨语言迁移”，v0.8.1/2 的“Workspace、正交状态”“Rust-first、可替换 Provider”，v0.8.4 的“先证据后训练”，v0.8.5 的“查询回流、增量修复、最终 Schema 包装”，v0.8.6 的“安全义务、冻结语义”，以及 v0.9.0 的“双系统四职责、窄 Schema”均可在该索引定位。早期完整企划原件在本工作树缺失，尤其 v0.8.6 无法逐字独立核对，本次只引用有据的继承项。
- v0.9.1 §2.3–2.4、§5.2、§6–9、§11–14保留自适应路径、渐进分解、双向 Schema、局部节点、冻结语义、分层训练及独立评估。队列 v0.1 着重角色通信。v0.10.0 / P0 v0.2（`b02929d`）明确“既有角色队列不等于局部推理”，把业务节点 DAG、真实多轮、恢复及组合纳入生产前。原通信成果与 P0 的差距在此被明文确认。
- 工单 **1/7、2/7**（`a4858f9`、`138c34d`）落角色队列和旧 worker；**3/7、4a/7**（`9aa66b9`、`472ada1`）补检索与候选；**7/7**（`fe9275c`）准备综合试生产。`692b61e` 的旧数据报告在 12-29 对既有扁平样本归档。当前证据把扁平实现定位到这些前置工单；未证实 12-29 又曾另有一笔提交把已可运行的自主递归改成扁平链。
- **RD-01–08**（`2b37cdf`、`cf4e888`、`b3b8495`、`17f1c60`、`2ac208c`、`2d850a7`、`051e9f9`、`2cd0fae/8a74910/cb0ff82`）建立图、队列、轮次、分解/推理、组合与恢复等部件。RD-08 的 `test_recursive_invoice_routes_distinct_work_and_closes_every_obligation` 证明离线组件接线。它给出“5 个业务 Node”“2 条依赖边”，范围为该用例。
- **RD-09**（`275b05e`）是当前分支可定位的模板 runner 首次合入。12-29 的 r3 Store 已出现根模板和递归叶限制，见 `RD09_TRIAL_GUIDE_FIX_R2_20261230.md` 的 `required_children[implement].depends_on` 与叶子预检记录。12-30 guide 修正字段、schema 与反馈接线，r4–r6 继续以模板完成业务试验。该提交聚合多轮续写，无法把每次未提交编辑精确归到独立提交，也未发现此前有通过的无模板 runner。
- **RD-10**（`c2dd1c3`）对上述 Store 作角色隔离导出。**EXP-10**（`a4f2232`）继承 `ExpansionRunner(rd09.TrialRunner)`，扩到五语言，并补传公开契约、诊断和编译反馈。业务汇总 8 PASS / 2 FAIL 是首轮与重跑合并后的十题结果。结构回判保留 15 次运行，两种分母均有意义。
- 模型选型与动态驻留 `2e32487`、部署优化 v0.3 `1dfc812`、两份文件末尾决策记录 `76f92d6` 补充独立专业化模型、同角色轻重 L2、可选 AR/扩散、引擎能力与按需驻留等方向。决策原文“共享基座仅作消融对照组，不作默认架构”“收益必须由实验验证”。这些是研究/部署目标，工厂可以使用获准单教师；按原决议确定阶段边界。

## 逐项对账

下表用 CI 编号对应 [CORE_INVARIANTS](../../docs/research/CORE_INVARIANTS.md)。路径简写指仓库相对路径，Store 名指 `reports/data_factory/runs/<名>/index.sqlite`。函数名和引文是定位依据。

| 不变量与历史依据 | 出现偏离的工单、当前替代与证据 |
|---|---|
| CI-01 · v0.9.1 §11；v0.10.0 H1/H11；12-30 专业化决议 | RD-09/EXP-10 的 `data_factory/rd09_trial.py::SchoolNodeClient.call` 保存 `served_model`，成功调用均为同一个 `qwen3.8-27b`。这是同教师角色示范。未见独立学生训练、切换或异构对照，也未找到将正式独立学生架构撤销的工单。 |
| CI-02 · v0.9.1 §4、§5.2；P0 §2.1 | RD-04 的 `l1_decomposer.py::L1Decomposer.submit` 接收 `proposal`。RD-09 `rd09_trial.py::_guide_root` 下发 `required_children`，`_guide_recursive` 要求 “exactly one leaf per required_outputs port”。`_precheck_root/_precheck_analysis` 同时固定根角色/边和分析叶原子性。EXP-10 `expansion_trial.py::_expansion_guide_root/_expansion_guide_recursive` 继承，`build_expansion_specs` 路径指定 `has_identity=True`。r1 和后续重跑的 30 个 L1 响应全部进入接纳记录；接受模型填空没有恢复模型的拓扑选择。 |
| CI-03 · v0.9.1 §5.1–5.2；P0 §2.1 | RD-05 `l2_reasoner.py::_validate_output` 支持 `OutputKind.CHILD_PROPOSAL`；RD-09 `TrialRunner._ensure_decomposition` 先拆唯一 analysis 阶段，`_call_l2_once` 对代码节点要求 `kind=local_plan`。EXP-10 15 次运行的 80 个真实 L2 响应为 46 binding、15 gap、19 local_plan，0 child_proposal；RD-09 r5/r6 26 个为 18 binding、2 gap、6 local_plan。局部推理组件实跑，L2 自主发起再分解及调度未证实。 |
| CI-04 · v0.9.1 §2.3；v0.10.0 §3.5 | 扁平历史在 2/7；RD-02 加真实依赖选择；RD-09 `TrialRunner.run_task` 首先 `self._ensure_decomposition(spec)`，再以 `code` 输出端口决定 L3 路径、优先 identity，实际领取需 `status == "READY"`。EXP-10 GO-01 事件 5→8/11→14 为 identity 等待、兄弟先完成、准确唤醒。存在局部状态调度，但所有根先走固定两阶段 L1；无合法原子/直入与根工单动态路径证据。 |
| CI-05 · v0.8.5 经 v0.9.1 §6；P0 §2.2 | RD-05/07 `l2_reasoner.py::_projection` 按 `ancestor_obligations/dependencies` 投影；`l0_recovery.py::respond` 绑定 `task_id,node_id,work_item_id,graph_revision`。RD-09 `TrialRunner._resolve_pending_l0` 只由 `spec.l0_project_fact` 与 `l0_artifact_value` 直查；`_call_l2_once` 强制缺预设事实即 `L2 must emit kind=gap`。EXP-10 15/15 发生预置 identity 请求及本地恢复。EXP-10 诊断修复报告另记历史 JA01 诊断含独立检查源码，未发现该诊断进入下一次教师请求；该报告所述滤除修复不能证明全链无泄漏。 |
| CI-06 · v0.9.1 §7、§11；P0 §4.2 | RD-03 增 `node_rounds.py::NodeRounds`；RD-08 `cb0ff82` 接 L3 失败到 L2；RD-09 r6 Git 事件 7/8/9 是绑定失败后的真实反馈与再推。EXP-10 首轮 4、重跑 2 次 `L3_LOCAL_FAILURE_FLOWBACK`。15 次最新图 revision 全为 3，`l1_decomp_feedback` 无修订；r4 虽有 2 次 `L1_FEEDBACK_RECORDED`，应单独保留其实际修合同证据，结构修订的 P0 门槛仍未验证。 |
| CI-07 · v0.9.1 §11–12；P0 §4.2 | 旧 7/7 是角色级，RD-10 `node_export.py::_finalize_row` 有 `positive_candidate`、`negative_local_failure` 等标签；`_l1_rows` 对 template graph 没有自主性门槛。RD-10 报告的 46 行中 L1 12、L2 26、L3 6、L0 2，参考消费 32 条正向候选；对账通过不支持自主分解标签。EXP-10 内存重建另见下节。 |
| CI-08 · v0.8.6 经 v0.9.1 §8；v0.10.0 §4 | 冻结核既有 `layered_harness.py::_workspace_plan_schema/_primitive_projection_schema`；RD-05 `_validate_primitives` 检查投影 allowlist。RD-09/EXP-10 的试跑以 `binding/local_plan/gap` 及目录题约束交接，`TrialRunner._check_l2` 有 `local plan steps` 结构检查。未取得每个节点通过冻结 BIR/BCS 和受权 Primitive 端到端闭合证据。未见冻结设计被本路径改版。 |
| CI-09 · v0.9.1 §7.5；P0 §2.2 | 2/7 角色级 `lw_d_role_worker.py::before_invoke` 复用任务级身份；Trial7 每任务 1 个 `node_id`。RD-01/02 `node_graph.py::dependencies_ready` 与 `node_queue.py::claim` 落真实图/工单；EXP-10 读取 `node_queue_work.work_item_id` 和实际 READY/WAITING 证据。跨重启和在途调用的全链复现、版本去重经独立审查未证实。 |
| CI-10 · v0.9.1 §10.7；部署优化 §2 | RD-03 `node_rounds.py::RoundBudget`；RD-09 `SchoolNodeClient._reserve`；EXP-10 `plan_task_allocation` 的单题上限和额度滚动均是实现基础。r4 摘要 ACL 记 `NOT_RUN_BUDGET`；这支持有界停止信号。现有试跑无配对的预算变化与语义路径因果证据，L2-Lite/Deep、用户质量—成本模式未实测。 |
| CI-11 · v0.8.2/provider；模型选型 §5、部署优化 §6 | RD-09 通过 `TrialRunner.__init__` 注入教师，`SchoolNodeClient.call` 为单教师协议。12-30 两份决策另要求 RoleRegistry、ModelManager 与 BackendAdapter 边界；当前未找到能够交付这些异构能力的工单，EXP-10 多语言工具链不构成推理引擎差异。 |
| CI-12 · v0.8.5/v0.9.1 §2.4、§6.3；v0.10.0 §3.5 | RD-06 `l3_composition.py::create_composition_order` 有显式组合。RD-09/EXP-10 保留 `COMPOSITION_RECORDED` 和独立 oracle；每题只有一个 code 实现节点，analysis 为事实摘要，不能证明独立多实现工件接线、冲突处理或最终用户语言交付。r5 Git 局检 5/5 后独立验收 FAIL 的反差见其修复报告。 |
| CI-13 · v0.8/v0.9.1 §8、§12–13；v0.10.0 H8–H10 / §9 | EXP-10 `ToolchainRegistry` 与 `_public_check_evidence` 支持五语言工具及公开/独立检查区分，历史诊断风险见 CI-05。业务 8/10 无配对跨语义迁移、独立留出及资源可比的实验。RD-10 `verify_evidence/leak_scan` 和原冻结门禁仍各自负责证据与准入。 |
| CI-14 · v0.8.4 证据后增长；v0.10.0 H4/H5/H12、部署优化 §3–5 | RD-01/02 的 `node_graph.py::revise` 包含 `invalidate`，RD-08 有离线失效接线。RD-09/EXP-10 主样本固定至 revision 3，无受影响后继和健康兄弟在真实结构修订后并行验证的实例。Primitive 自动安装未见；模型驻留、分层存储、I/O 重叠及增量成本收益未证实。 |

## 15 次运行回判

本节主集为 EXP-10 `exp10-expansion-20261230-r1` 与 `exp10-expansion-20261230`。后者由 Store 的 `TASK_TERMINAL` 核对，没有依赖缺失的 summary 文件。精确身份为 `(run_id, task_id, graph_revision)`。首轮十题为 GO-01、GO-02、JA01、JA02、PY-01、PY-02、RS-FD-01、RS-FD-02、TS-ZOD-01、TS-ZOD-02；重跑为 JA01、JA02、PY-01、TS-ZOD-01、TS-ZOD-02。单题代理字符中途复跑 `exp10-ts-zod-02-20261230-surrogate-r2` 单独保留，避免重计。r1 有三题提前失败，summary 缺节点数，本次对所有运行读取 `node_graph_revisions.snapshot` 的最新图。

| 回判 | 结果与原始证据 |
|---|---|
| CA-01 | **失败。** 15/15 都依次出现 `ROOT_CREATED → L1_ACCEPTED(root) → L1_ACCEPTED(analysis)` 后才有叶活动；`run_task` 固定入口没有 T1 直入对照。实际业务终态分布首轮 5 PASS、2 FAIL、3 FAILED，重跑 3 PASS、2 FAIL。 |
| CA-02 | **失败。** 最新图 15/15 有 6 节点，深度 2，业务依赖 2，非叶分支度为 2、3，根到叶深度差 1。父子/依赖规范形状数 1、最大形状频率 100%，节点/深度/边数总体方差均为 0。分析叶内容随题变化，控制代码仍强制共享形状。语义配对探针未预注册于历史批，命中率不虚填。若改按 RD-09 合并 5 + EXP-10 r1 10 共 15 个不同任务计算，形状数 2、最大形状频率 11/15，节点和边数方差均为 44/225、深度方差 0；区别由预设 identity 分支解释。 |
| CA-03 | **失败。** r1 GO-01 二级调用 `exp10:GO-01:L1:analysis:analysis:r2:f0:a1` 的 request/raw/response 前缀为 `a53f6fbed32b/85ef6f611d1d/f1a30b93c2ff`。请求的 `required_structure.required_outputs` 给出两叶，预检只接受逐端口的原子叶。抽查用 `l1_decomp_events.payload.proposal` 对应输出版本 `snapshot.nodes[].parent_id`；全量 30/30 原文 JSON 与适配后响应相等，30/30 适配响应与接纳 proposal 相等，30/30 图的直接子节点 ID 集与 proposal 相等。该链证明已接受有效载荷进入图。请求/预检锁定角色与边、L2 再分解 0/80、模型引起的结构修订 0/15，构成自主性反证。 |
| CA-04 | **失败，局部证据保留。** r1 GO-01 事件 5、8、11、14 验证等待/兄弟完成/唤醒；r1 与重跑共有 6 次真实 L3 失败回流。15/15 都被指定 identity gap；无已具足够事实的反事实分流与 T6 结构修订。由 `node_queue_nodes.status` 取最新状态，r1 为 VERIFIED 52、WAITING 3、CLAIMED 1、FAILED_TERMINAL 4，重跑 VERIFIED 28、FAILED_TERMINAL 2。分布保留了真实变化；固定的是根阶段和缺口编排。 |
| CA-05、06 | **未证实全项。** 有精确项目工件唤醒、局检、独立 oracle 与预算上限；缺 T7/T8 的循环、重启、在途重新结算、错单回放全套对照，以及真实工具/用户恢复、完整局部权限投影、显式语义与多实现节点组合。历史 JA01 诊断隔离缺口单列；未证实真实教师见到独立检查内容。 |
| CA-07、08 | **失败。** 144 条是只读内存重建视图，L0/L1/L2/L3 各 15/30/80/19。`verify_evidence` 通过，但 `reconcile_with_store` 为 24/26，r1 `l3_comp_work` 产生 12 行，`node_round_items.L3` 与 `rd09_school_calls.L3` 各 11；一条缺实际调用及轮次引用的记录已进入隔离标签，并非真实教师行。旧标记有 40 条 `positive_candidate`（L0 5、L1 10、L2 20、L3 5），不能凭其标签获取核心监督资格。EXP-10 无历史同批消费签收可据；RD-10 原 46 行对账 26/26 亦不能反证模板来源。 |
| CA-09、10 | **未证实。** 本单制定但未执行独立留出和四种注入试验。固定拓扑、固定根流程在当前代码和存档中已构成反证；随机拓扑与全局泄露需独立变异执行。单教师历史不是独立学生或异构引擎实验。 |

### 四路数据定位

- **原始输出。** 读取 `rd09_school_calls.request_ref/raw_ref/response_ref` 与对应 artifacts；L1 按可逆的 `call_id` 与 `invocation_id` 映射（去掉 stage 内的 `:f0:` 或相应反馈标志段，保留 attempt）核对已接纳记录。该范围只证明此次 JSON 及直接子节点 ID 的一致性。
- **调度事件。** `rd09_events` 的 `L1_ACCEPTED`、`node_queue_events` 的 `CLAIMED/COMPLETED`、`node_queue_work.work_item_id` 和 `node_round_items.role/round` 定位发起、领取与反馈；已有身份映射，尚未完成所有调度事件与全部依赖工件的字段级因果验证。
- **轨迹。** `node_graph_revisions.snapshot` 以最新版本重建形状；`l2_reason_submissions` 与 `l3_comp_flows` 为轮次与实际回流的证据入口；独立验收及编译失败按各历史报告留原判定。
- **导出。** 本次在内存运行 `data_factory.node_export::build_rows/reconcile_with_store/verify_evidence`，不创建训练文件。原 RD-10 读回结果引用其历史报告，EXP-10 只报告重建结果和分母缺口。

## 历史数据处置清单

处置为审计侧清单方案。按 `run_id + task_id + graph_revision`（行级另加 `layer + node_id + invocation_id/export_id`，缺该身份时标缺证）建立外置隔离记录，含 `audit=CORE-01`、`reason`、`excluded_core_views`、`retained_use`、`source_store`、原始业务终态和来源/权限/禁训。建议原因 `template_topology`、`scripted_recovery`、`missing_local_trace`、`missing_or_unbound_evidence` 可并存，均为侧车原因。主集 15 个运行键全部拟标 `template_topology`，全部 identity 恢复加 `scripted_recovery`。另沿用原禁训并记录回流诊断的隔离疑点。报告本身是处置清单；未写入 Store、改标签、删除工件或启动生产。

| 角色/材料 | 主集分母与处置 |
|---|---|
| L1 | 30 行/30 实际调用全部隔离自主分解和修订正监督。保留请求/响应作为模板填充与 gate 诊断对照。 |
| L2 | 80 行/80 实际调用，核心递归/自主缺口监督隔离。局部绑定或真实验证反馈可做诊断；后续只按当时可见投影、真实反馈、来源及独立局检逐行复核单节点素材，未核准可用行数。 |
| L0 | 15 行/15 本地恢复，无 L0 学校调用。保留项目工件准确唤醒的工程证据；预设 identity 流不进入自主上行/恢复正监督。既有 L0 交互、工具或风格另按真实输入输出与授权逐行鉴定。 |
| L3 | 19 条工单视图、18 次学校调用。区分 12/11 首轮与 7/7 重跑。保留可单独复核的局部 FIM 候选和编译反馈、真实失败；工件边界、独立局检、授权及遮蔽都须复核。缺调用/轮次的行继续隔离。 |
| 题源、契约、对照与失败 | 15 次同源任务反复运行按十个任务来源组归并分割，原版本和结果并存。合法题源可用于经授权的真实重产；禁止从成品事后切图补写历史监督。 |

### 其他存档筛查

只读扫描 `reports/data_factory/**/index.sqlite`、`tmp/**/index.sqlite`、`data/**/index.sqlite`，合计 **78 库**，其中 69 个无 `node_graph_revisions`，9 个有节点表。旧 `runs` 与 `tmp` 分别为 46 库/3,764 条 `records`、2 库/1,022 条，复核旧报告的 48 库/4,786 条。旧 `reports` 其余 20 库/2,647 条，`data` 1 库/117 条。这里是记录和库的分母，可能包含同源、复跑和跨库重复。除已列直接证据外，库表缺失只支持“缺节点级持久证据”，不推断每条响应都扁平。范围外机器、外部库和未定位的独立导出未证实。

| 其他来源 | 同类偏差及处置 |
|---|---|
| Trial7 `trial7-comprehensive-20261227/store` | `role_work` 73 项 / 17 根，L0/L1/L2/L3 为 24/17/17/15；17/17 根 distinct `node_id=1`。旧 `LEGACY_DATA_AUDIT_20261229.md` 的 `missing_local_trace` 成立。保留历史角色局部可能用途、禁训和原始数据。 |
| 其余旧库 | 缺业务图表，范围包括 LW-NDT、L2 NDT、训练试验、双向恢复、旧公开 acceptance；无证据供核心递归监督。以 `missing_local_trace` 隔离相应核心视图；独立 FIM/L0/Primitive 证据和合法源单独复核，旧库所有训练资格未在本次逐条重判。 |
| RD-09 r1–r3 | 最近图分别为 4 根未拆、5 根未拆、4 根未拆加 1 个 3 节点深度 1 的半成图。保留基础设施中断、预检拒绝和 guide 修复前证据；其残缺图不能算原子能力或有效形状方差。 |
| RD-09 r4/r5/r6 | r4 和 r5 各 4 个 5 节点与 1 个 6 节点，r6 1 个 6 节点，均深度 2。隔离拓扑监督；r4 的真实反馈、r5 Git FAIL 和 r6 Git PASS 保留各自运行身份。 |
| RD-10 隔离视图 | r5/r6 46 行及既有报告均保留。12 条 L1 行均来自固定 guide；L2/L3/L0 的可复用性逐行核对，32 条旧正向候选不直接迁为核心训练。 |
| EXP-10 单题中途 r2 | TS-ZOD-02 一次运行，6 节点深度 2，10 次历史调用、2 次 L3 失败回流及一次 L0 唤醒。单独隔离模板监督，保留编码修复和失败诊断。 |

## 缺口与下一步

1. 用独立留出探针验证自由拓扑、原子直入、L2 提议子节点、依赖与状态变更引发的图修订。保持局部作用域、独立校验与已有消费门禁。
2. 复核所有工单生命周期和完整的原始输出/事件/轨迹/消费关系，区分实调用、未调用和结构派生记录。用四种独立变异核验门槛。
3. 将历史隔离清单接入受控视图，按角色核定可保留的诊断或独立素材。学生、异构引擎和质量—成本实验分别按对应阶段与权限评估。

## 审计执行范围

常模和 `-O` 模各做了临时只读 SQLite/JSON 盘点，以及使用现有隔离导出函数的内存对账，两模式结果一致。按实际符号和数据库列定位，历史 r3 报告中行号对应旧 runner，未以旧行号替代当前符号核对。临时检查未加入仓库；文档单没有代码变更，全量测试和独立变异未运行。
