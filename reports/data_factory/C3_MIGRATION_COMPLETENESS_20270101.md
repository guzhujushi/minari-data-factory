# C3 · 迁移完整性核对（ds）

2027-01-01 · 基线 `63f8357` + 工作区既有未提交收敛改动（只读核对）· 范围：新增本报告；不改生产代码、测试、设计真源、配置、`.env`、`runs/`；不暂存、不提交、不推送；零真实教师调用

> 本报告分段落盘，结论以当前工作区实际代码和定向测试为准。文中“已接通”均指新入口代码路径、持久化和隔离导出可达，并有开发/离线测试证据；“真实执行”另列，不把测试替身算作真实教师轨迹。

**结论先行。** 以 C1 的 **26** 个旧入口、**13** 项能力、`C1-SCORE-01..04`、`C1-PRIM-01..05` 和迁移建议（复用 1 / 适配 9 / 隔离保留 3）为分母核对：26 个入口的处置为 **2 显式固定模板隔离 / 17 历史研究夹具参考保留 / 4 独立管线保留 / 2 组件复用旧入口隔离 / 1 导出器扩展为隔离导出**；13 项能力为 **已接通 6、部分接通 6、未接通整项 0、隔离保留显式 1、能力待裁决 0**。整项丢失 **0**，局部迁移缺口 **6**（G-01..G-06），另发现跨阶段审计/对账/证据缺口 **6**（G-07..G-12），待用户裁决 **12**（P-01 C2 根回执 + A 阶段 11 条）。真实教师调用、真实新样本、真实 AI Review、真实 FIM 触发、正式生产/正式导出/训练均保持 **0/false**；既有 `f03` 在常模与 `-O` 均以 `UNKNOWN != VERIFIED` 失败，C2 深层根回执仍待裁决。本单无代码修复、无测试改动、只新增本报告。

## 0. 依据、边界与判定口径

- 设计/验收真源：`docs/research/CORE_INVARIANTS.md`、`docs/research/CORE_ACCEPTANCE.md`、`docs/research/CORE02_ROLE_CONTRACT.md`、`docs/research/SCHEMA_RESPONSIBILITY.md`、`docs/research/INCOMPLETENESS_ROUTING.md`（均只读）。
- 本轮交接输入：`reports/data_factory/C1_LEGACY_ENTRY_AUDIT_20270101.md`、`C2_NEW_PRODUCTION_ENTRY_20270101.md`、`C4_SCORING_MULTICANDIDATE_20270101.md`、`C5_PRIMITIVE_RETRIEVAL_NOMINATION_20270101.md`、`C6_INCOMPLETENESS_ROUTING_20270101.md`、`C7_TASK_CONSTRUCTOR_20270101.md`；以及 B1–B4、A2–A6 的边界登记。
- 判定口径：实际入口 → 调用链 → 执行证据（开发/离线与真实分开）→ 持久化记录 → 导出/消费是否可达。模块存在或单测通过本身不算“已接通”。结论使用：**已接通（证据）**、**部分接通（缺段）**、**未接通（丢失项）**、**隔离保留（是否显式）**、**待用户裁决**。
- “整项丢失”指 C1 的 13 项能力中有整项在新入口完全不可达；“局部迁移缺口”指部分接通对应的具体未迁移/未证实机制。二者分别计数，避免把“有代码但缺一段”误报成完成，也避免把已明确的范围限制误报成整项丢失。
- 真实执行边界：本轮未发起任何教师 HTTP；C4/C5/C7 等定向测试仅使用 `httpx.MockTransport`/本地临时 Store；`reports/data_factory/runs/` 只作只读元数据复核。`training_eligible=false`、`production_enabled=false`、正式导出/正式生产关闭，BIR v0.2/BCS v0.1/Primitive v0.2/Validator/coverage 口径未改。
- 11 条 A 阶段待确认语义与 C2 的现行根回执责任只登记，不按推荐方案实现，不擅自改版本绑定或放宽门禁；CA-10 不在本轮，未签发任何 CA 通过。

## 1. C1 旧入口 26 项逐项对账（分母=26）

C1 的 26 个旧入口没有被逐个改造成新 Runtime；C2 采用平行的受守卫入口 `recursive_production.ProductionRuntime`，其余保留为历史对照、研究/消融执行器或独立数据管线。C2 明确只给 RD-09/EXP-10 增加 `source_kind="fixed_template_control"` 与 `production=True` 前置拒绝，其他 24 个入口未统一改标签（`C2_NEW_PRODUCTION_ENTRY_20270101.md` §1；`data_factory/recursive_production.py::LEGACY_TEMPLATE_ENTRIES/reject_legacy_production`）。因此下表把“旧入口仍可运行”与“新入口可达”分开，不把旧入口存在误记为新入口接通。

| 旧入口 # | 路径 | C2/C4/C5/C6/C7 的实际去向（入口/调用/边界） | 结论 |
|---:|---|---|---|
| 1 | `rd09_trial` | 新入口不调用；`BOUNDARY` 写 `source_kind="fixed_template_control"`、`formal_export=false`，`run_trial(production=True)` 先写 quarantine 再拒绝；默认旧 CLI 仍可作模板对照运行 | 隔离保留（显式 `source_kind`/生产拒绝；默认 CLI 未硬禁） |
| 2 | `expansion_trial` | 同上；`BOUNDARY`/`DB_BOUNDARY` 加固定模板标记，生产参数拒绝；旧 EXP-10 模板对照保留 | 隔离保留（显式 `source_kind`/生产拒绝） |
| 3 | `trial7_runner` | 新入口不调用；旧阶段/角色评分保留；C4 新建 `recursive_scoring` 只实现局部候选评分；`eval_feedback_4b` 仅做全 null→UNKNOWN 修复；旧异常汇总交 C3 对照 | 隔离保留（历史/研究；未统一固定模板标签） |
| 4 | `trial7_supplement` | 旧补测/反馈闭环保留；新 C4 的 `recursive_scoring.run` 不调用它；无固定模板新标签 | 隔离保留（历史/研究；未统一标签） |
| 5 | `lw_d_batch` | 旧参考入口未接新 Runtime；C2 另建 `ProductionRuntime`/`Client(recursive=...)`；旧入口不进入 `ROUTE_SCHEMA` | 隔离保留（旧参考入口；未统一标签） |
| 6 | `teacher_batch` | 旧 `ExplorationClient`/`SearchRunner` 保留对照；新入口使用 `common.Client` 的 recursive 专用模式；无新标签 | 隔离保留（旧批量/研究；未统一标签） |
| 7 | `l2_ndt_experiment` | 旧 N/D/T 实验不接生产；`retrieval_v012` 投影组件被 C5 复用；旧 Store 只作历史证据 | 隔离保留（研究；组件复用） |
| 8 | `l2_gap_experiment` | 旧分组/阶段流保留；无 `ProductionRuntime` 调用链 | 隔离保留（研究；未统一标签） |
| 9 | `l2_ablation` | 旧 arm/预算/限速实验保留；新路径另用 `TeacherCall`/`model_budget`/endpoint lock | 隔离保留（研究；未统一标签） |
| 10 | `bidirectional_experiment` | 旧恢复实验保留；新路径 `INTERRUPTED`/路由守卫独立实现，不调用旧 runner | 隔离保留（研究；未统一标签） |
| 11 | `layered_contrast` | 旧固定五题/角色实验保留；不接新入口 | 隔离保留（研究；未统一标签） |
| 12 | `layered_contrast_expand` | 旧扩展实验保留；不接新入口 | 隔离保留（研究；未统一标签） |
| 13 | `reasoning_teacher` + `cli` + `d2_pilot` | 旧单步/固定 D2 端点保留测试/历史；新入口不接受其 Store/路由 | 隔离保留（历史/测试；未统一标签） |
| 14 | `teacher_experiment_v013` | 旧参考实验/操作者回放保留；不接新 Entry | 隔离保留（历史/参考；未统一标签） |
| 15 | `real_repo_teacher` | 旧四类任务/验证 runner 保留离线受控；C5 的 FIM 探针没有调用该 runner；正式 FIM 未接通 | 隔离保留（离线/受控；FIM 未接生产） |
| 16 | `repair_teacher` | 付费修复桥保持默认关闭、配置未改、未被新路径调用 | 隔离保留（默认关闭；不动付费配置） |
| 17 | `workspace_batch` + `workspace_experiment` | 旧 `ScriptedPolicy` 烟雾/历史保留；非生产入口 | 隔离保留（测试/历史；未统一标签） |
| 18 | `core02a_smoke` | 合成 fixture 烟雾保留；非生产轨迹 | 隔离保留（测试/夹具；未统一标签） |
| 19 | `teacher_trials` | 固定三条历史/Mock 闸门保留；不接新入口 | 隔离保留（历史/测试；未统一标签） |
| 20 | `discover_projects` | 数据工厂发现管线原样保留；不进入受守卫 Runtime 生产链 | 独立管线保留（原样；无生产模型调用） |
| 21 | `reverse_translate` | 数据工厂逆向转译管线保留；非生产轨迹入口 | 独立管线保留（原样） |
| 22 | `primitive_ingest` | 旧 CLI 与独立候选权威保留；C5 的 `stage_nomination` 经 `teacher_suggestions→ingest` 暂存，`promote_reviewed` 仍要求独立证据/HumanReviewer，正式准入和安装不自动发生 | 组件复用；旧入口隔离保留 |
| 23 | `real_repo_fim` | 旧确定性 bundle/来源/遮蔽入口保留；其 `classify_license`/`ExclusionTable`/mask 函数被 C2/C5/C7 复用；旧入口自身不接生产 FIM | 组件复用；旧入口隔离保留 |
| 24 | `cp_minimal` | 确定性单源切片保留；不接新 Runtime | 独立管线保留（原样） |
| 25 | `dataset_export` | 旧离线导出及正式准入拒绝门禁保留；新入口没有调用它打开正式导出 | 独立管线保留（原样；正式导出关闭） |
| 26 | `node_export` | 在旧 `export_node_views` 外新增/接入 `export_recursive_diagnostics`、`export_recursive_scoring`、`export_recursive_retriever`，只读核对新入口 Store 并输出隔离/禁训视图 | 已接通（仅隔离导出；旧离线视图保留） |

**26 项计数：** 显式固定模板隔离 **2** + 旧研究/夹具/参考入口隔离保留 **17** + 独立数据工厂管线原样保留 **4** + 组件复用且旧入口隔离保留 **2** + 新入口扩展复用（隔离导出）**1** = **26**。其中新增统一 `fixed_template_control` 标记的只有 **2/26**；其余固定模板/角色/阶段入口仍靠历史边界字段和学习者/导出门禁隔离，不能当作“全部旧入口已显式隔离”。

## 2. C1 13 项能力逐项迁移判定（分母=13）

### 2.1 结论计数

| 结论 | 数量 | 能力编号 |
|---|---:|---|
| 已接通（代码路径 + 持久化/隔离导出 + 开发测试证据；真实执行未证实） | **6** | 1、2、3、5、9、12 |
| 部分接通（有真实新链路，缺明确段落） | **6** | 4、6、7、8、10、11 |
| 未接通（整项能力丢失） | **0** | — |
| 隔离保留（显式） | **1** | 13 |
| 待用户裁决（能力整项判定） | **0** | 12 项跨阶段待决见 §8/§10，不并入本行 |

> C2 的阶段性表曾记“接通 7、部分 1、C4 转交 2、C5 转交 2、FIM 未接通 1”。C4/C5 落地后，本表按“完整迁移”口径重新核对：局部多候选/评分仅覆盖部分动作（#6/#7），provider usage 未回写预算结算（#4），故列为部分接通；这不是否认 C2/C4/C5 各自已实现的开发路径。

### 2.2 逐项入口、调用链、证据、持久化与导出

| # | 能力 | 新入口与实际调用链（关键符号） | 执行证据（开发/真实分开） | 持久化与导出 | 结论 |
|---:|---|---|---|---|---|
| 1 | 教师客户端、重试/超时 | `ProductionRuntime._decide → common.client.Client.request(route="recursive_decision", recursive=TeacherCall)`；`TeacherCall` 绑定超时/预算；429/5xx 有限重试，已发请求无响应记 `TRANSPORT_UNKNOWN` 不重发 | `tests/test_recursive_production.py::test_transient_retry_has_separate_http_attempts`、`test_transport_unknown_never_retries_without_a_response`、`test_interrupted_http_keeps_reservation_after_restart`；C2 报告记该文件双模通过；本轮真实教师 **0** | `recursive_events` 的 `HTTP_RESERVED/HTTP_STARTED/HTTP_SETTLED/INVOKED/RETURNED/DECISION`，Store `raw`/`ledger`；隔离回执 `calls[].http_attempts`；无正式导出 | **已接通**（开发/离线） |
| 2 | expected-model 守卫 | `ProductionRuntime.__init__` 先比较 `provider_model(provider)==expected_model`；`TeacherCall.accepts_model` 要求响应 `served == expected_model`；`Client.request` 对 recursive 再次拒绝配置/响应不符、缺 model、多 choice、截断/refusal | `test_model_mismatch_cannot_decide`；`ProductionRuntime.__init__` 配置 preflight 与 `Client.request` 响应断言（代码审阅）；缺 model 与不同 model 均无 `DECISION`；真实调用 0 | `teacher_policy_ref` 固定 expected/model/endpoint 摘要；`HTTP_SETTLED` 响应原件与 `served_model` 进入诊断；不接受前缀别名 | **已接通**（开发/离线） |
| 3 | 并发与分钟速率 | `common.client.Client.endpoint_slot` 对同一 Store root 的 `(endpoint,credential_env)` 用 `flock` 串行并持久化完成时间；`requests_per_minute` 压成 `60/rpm`，`deadline` 到期前拒绝发送；Runtime 仍按单任务锁/单请求路径，不开放并行 Worker | `test_shared_rate_gate_stops_before_deadline_without_sending`；`test_recursive_production.py` C2 共享限流探针；C2 报告记同 Store 跨 worker 共用锁；跨 Store/主机未证实 | `recursive-quota:<endpoint digest>`、`teacher_policy_ref` 存 interval/limit；诊断 policy 引用可读；无正式导出 | **已接通（同 Store 单并发范围）**；跨 Store/主机共享不是本轮证据 |
| 4 | 真实 token 计量与字节代理 | `ProductionRuntime.reported_usage` 只收 provider 整数（缺失 `None`、保留 0）；`RecursiveRuntime._call` 单列 `input_byte_proxy`/`byte_proxy`，HTTP `max_tokens` 用独立输出上限；**未调用 `trace_ledger.normalize_token_usage` 估计缺失 usage，也未把 provider usage 写回 `NodeRounds.settle_invocation`**（结算仍按字节代理） | `test_missing_usage_is_not_a_byte_proxy`；诊断 `provider usage differs from raw response` 检查；C1 #4 建议的“provider usage 更新实际量”缺段；真实 tokenizer/usage 真实样本未见 | `HTTP_SETTLED.provider_usage`、`INVOKED.input_byte_proxy`、`RETURNED.byte_proxy`、隔离诊断 `http_attempts[].provider_usage`；NodeRounds 的旧 `tokens` 列仍是兼容列 | **部分接通**：缺 provider usage→预算结算回写及缺失 usage 的估计标记 |
| 5 | 预算/额度记账 | `ProductionRuntime._decide` 先 `teacher_budget.ModelBudget.reserve(invocation)`；`Client.request` 在同一 Store ledger 同事务插 HTTP 预留并写 `HTTP_RESERVED`；`NodeRounds` 预留调用/字节；时间截止、免费路由、`STOPPED_BUDGET`、`INTERRUPTED` 分开 | `test_budget_exhaustion_stops_without_completion`、`test_interrupted_http_keeps_reservation_after_restart`、`test_shared_rate_gate_stops_before_deadline_without_sending`；C4 budget 探针；真实调用 0 | `raw` 的 `teacher-global-model-reservation`、`ledger`、Store `node_round_task_budgets/node_round_invocations`、`recursive_events` 预算事件；诊断核 `ledger cost=0`/model reservation | **已接通**（免费路由、单 Run Store 范围；真实付费/多机未接） |
| 6 | 多候选采样 | `ProductionRuntime._local_candidate` 仅在 `scoring_policy` 存在且动作属于 L2 `bind/plan/behavior` 或 L3 `implement` 时调用 `recursive_scoring.run`；同状态用同 `request_ref`、不同 invocation 采样，`C4_EXPOSURE` 记录 selected；L1 初拆/修订、L2 `propose/ask/stop/typed_hole`、L0 未走候选批 | `test_same_state_revises_and_reverifies_with_separate_labels`（2 初选样本 + 1 反馈修订；3 候选、2 未选保全）；`test_unknown_is_preserved_and_scores_cannot_release_candidate` 候选保全；C4 报告；真实调用 0 | `C4_BATCH/CANDIDATE/SCORE/CHOICE/FEEDBACK/REVERIFIED/EXPOSURE/SELECTED` 事件、原始调用/Store raw、候选证据；Quality/Alignment 隔离导出含 selected/negative=false | **部分接通**：局部动作已接，角色/动作覆盖不全（见 G-02） |
| 7 | 教师评分与反馈再生成 | `recursive_scoring.run` 经 `RecursiveRuntime._call → ProductionRuntime._decide → TeacherCall` 发起独立 quality/alignment 调用；`checked_rating`、`ranked`、`choose`、`revise_is_better`；低分触发 sample/refine，再经原 L2/L3 提交/复验；`eval_feedback_4b` 全 null 改 UNKNOWN、C4 新路径不把软分当门禁 | `test_same_state_revises_and_reverifies_with_separate_labels`（6 评分调用、3 候选、2 未选保全）；`test_budget_exhaustion_and_all_null`；`test_malformed_score_is_preserved_as_protocol_failure`；真实评分调用 0 | `C4_SCORE` 绑 `label_invocation_id`/评分原件；`role-soft-evaluation-4b`/旧路径隔离保留；`node_export.export_recursive_scoring` 分 view 输出，全部 `training_eligible=false` | **部分接通**：局部 L2/L3 动作接通；L0/L1/非局部动作未接；旧 trial7 隔离保留（见 G-03） |
| 8 | FIM 补全/修复 | `ProductionRuntime` **只在 `httpx.MockTransport` 下**接受 `offline_implementation_order/check`（`__init__` 直接拒绝 live/非 Mock adapter）；`RecursiveRuntime._implement` 走 L3 局检后由 `recursive_primitives.implementation_feedback` 处理 FIM 编辑、快照、变体和待审候选；正式 FIM 生成器/隐藏 oracle/根检查未接 | `test_verified_fim_stages_a_distinct_pending_variant`（离线临时副本、`L3PatchVerifier` PASS → 1 个 FIM 候选/PENDING_REVIEW）；C5 报告；真实 FIM 触发 0 | `raw`/primitives Candidate、`primitive-family-sidecar-link`、`PRIMITIVE_IMPLEMENTATION_FEEDBACK`、待审 review 记录；仅隔离导出/Store 审计，无正式产物消费 | **部分接通**：仅离线受控 FIM 反哺；正式 FIM 未接通（G-04） |
| 9 | Primitive 检索 Top-N/排序/三值 | `ProductionRuntime.__init__` 默认注入 `PrimitiveCandidateProjector(PureExecution)`；`RecursiveRuntime._reason` 对就绪 L2 调 `recursive_primitives.retrieve → PrimitiveCandidateProjector.project(policy="core_v1", audit=...)`，持久 `PRIMITIVE_RETRIEVED`；仅 allowlist+provider/PASS 的 formal 候选进 `selectable_ids` | `test_retrieval_selection_nomination_and_human_promotion`（4 召回、1 PASS/1 FAIL/2 UNKNOWN、2 曝光、1 Top-N 省略）；C5 报告记录 `test_retriever`/`test_l2_attribution_retrieval`/`test_l2_lightweight_plan` 回归（本轮未重跑）；真实调用 0 | retrieval artifact 含全部 recalled candidates/score/filtered/top_n/context_budget/displayed、snapshot_ref、条件；`retrieval_evidence_ref` 入 INVOKED；`export_recursive_retriever` 隔离行与候选标签 | **已接通**（开发/离线；正式准入/执行未证实） |
| 10 | Primitive 提名/ingest/Review/晋升 | `RecursiveRuntime._initial_split/_reason` 在已接纳 L1/L2 调用后调 `recursive_primitives.stage_nomination → teacher_suggestions.stage_suggestion → primitive_ingest.ingest`；`queue_review` 仅 advisory 且 `requires_human_signoff`；`promote_reviewed` 要 `HumanReviewer` + 旧 `promote` 证据链，成功到 Reusable 仅写 `AWAITING_EXTERNAL_APPROVAL` 交接；无 Runtime 自动安装/发布 | `test_retrieval_selection_nomination_and_human_promotion`（L2 提名→Candidate→review→Verified/Reusable→handoff；模型权威/缺独立 PASS 被拒）；`test_l1_nomination_is_optional_and_conditional_fields_are_closed`（L1 提名可选，L2 合法无提名）；C5 双模 3/3；真实 AI Review/G4/执行 0 | `primitives`/`raw` nomination/review、`review` channel、`primitive_promotions`、handoff：`formal_admission=AWAITING_EXTERNAL_APPROVAL/installation=NOT_RUN/retrieval_visibility=NOT_PUBLISHED/execution=NOT_RUN`；无正式发布导出 | **部分接通**：候选暂存/人工晋升链离线接通；正式 AI Review、G4 准入、安装/可见性未接通（G-05） |
| 11 | 来源许可门禁 | `ProductionRuntime.start → _source(SourceGrant)` 校验 `REVIEW_SCHEMA`、任务/内容绑定、`ExclusionTable.matches`、`classify_license`、evaluator 字段；路由/来源继承 artifact 与 `permission_ref` 绑定每次 invocation；**未调用 `training_admission.admit_view`/`production_policy.decide`**，`REVIEW_SCHEMA` 的 contamination/permission 是操作端声明字段；FIM 候选未从 runtime 继承 license | `test_missing_or_excluded_source_blocks_admission`、`test_teacher_reads_only_authorized_artifact_content`；C2 报告明确“部分接通”；C5 FIM 探针 source_refs/license 缺失（见 §4.3）；真实来源审查 0 | `source_inheritance_ref`、每个 invocation 的 permission/source_refs、expanded Store artifacts；诊断回执 `source_inheritance`；无正式训练准入导出 | **部分接通**：基本排除/许可/内容授权接通；完整来源继承、正式准入和 FIM 许可传播缺失（G-06） |
| 12 | 持久化 Store | `RecursiveRuntime.__init__` 把同一 `Store` 传给 L0/L1/L2/L3/Queue/Rounds；`_start` 同事务保存任务/`route_ref/ADMITTED`，`_call` 保存请求/原始响应/调用；C2 受守卫导出只读核对 Store | `test_role2_shapes_and_four_way_reconciliation`、C2/C4/C5/C6/C7 全部用临时 Store；C1/C2 报告未见新 Runtime 的 `runs/` 真实归档（真实执行未证实） | `recursive_tasks/events`、`node_graph_revisions/evidence`、`node_queue_*`、`node_round_*`、Store artifact/raw/ledger；全部诊断/评分/检索导出读同一 Store | **已接通**（代码+离线证据；真实 Runtime runs 0） |
| 13 | 导出视图 | `node_export.export_recursive_diagnostics`（隔离回执）、`export_recursive_scoring`（quality/alignment 独立视图）、`export_recursive_retriever`（检索研究视图）均读守卫 Store；旧 `export_node_views` 保留；`dataset_export` 正式准入路径未打开 | `test_recursive_scoring`（Quality 4/Alignment 5；无负样本）、`test_recursive_primitives`（retriever 1 行/4 候选/2 曝光）、`test_task_constructor`（隔离诊断 actual_path）；C4/C5/C7 双模；真实导出 0 | 三函数返回/写入的 JSONL 均带 `training_eligible=false/production_enabled=false/formal_export=false`；旧 RD09/EXP10 `export_node_views` 行仍可 `positive_candidate` 但 `training_eligible=false`（NE:D-01 待确认） | **隔离保留（显式 quarantine）**：没有正式训练导出 |

### 2.3 按 C1 迁移建议分母回勾

| C1 建议类别 | 分母 | C1 编号 | C3 实际结论 |
|---|---:|---|---|
| 复用原样接入 | 1 | #12 | **已接通 1**（Store；真实 Runtime runs 未证实） |
| 适配后接入 | 9 | #1–#6、#8、#9、#11 | **已接通 5**（#1、#2、#3、#5、#9）；**部分 4**（#4、#6、#8、#11）；未接通整项 0 |
| 隔离标注保留 | 3 | #7、#10、#13 | **部分接通 2**（#7、#10：新守卫路径有离线实现，旧路径仍隔离）；**隔离保留 1**（#13，显式 quarantine）；未接通整项 0 |
| **合计** | **13** | — | 已接通 6、部分 6、未接通 0、隔离保留 1、能力待裁决 0 |

## 3. C4 转交项核对（评分、多候选、需求来源与反事实）

### 3.1 旧 trial7 异常汇总与 C4 分类对照

C1 §3.1 与 `reports/data_factory/runs/trial7-comprehensive-20261227/supplement_budget_audit_final.json` 的最终只读聚合为：22 个任务全部 terminal（`lw_d` 12：10 PASS / 1 SAFE_STOP / 1 FAILED；独立角色 5：4 PASS / 1 FAILED；真实仓库 5 DONE），`role-soft-evaluation-4b` 12 条均 `SCORED`、`unknown=0`，所有记录 `training_eligible=false`。历史记录不因 C4 新分类被回写；下表只做对照，字段不足时不猜分类。

| 旧 trial7 事项 | 旧终态/原因（原件） | C4 新入口对应处理 | C3 核对结论 |
|---|---|---|---|
| `lw-t7:role-l2-primitive-plan` | `status=FAILED`、`error_type=LayeredSchemaError`、`L2: goal_ref must reference the upstream L1 goal` | 应归 `PROTOCOL_SCHEMA`；新评分路径的格式/校验错误由 `recursive_scoring.error_kind` → `PROTOCOL_SCHEMA`，失败评分保留 `UNKNOWN` | **可映射为 PROTOCOL_SCHEMA**；但普通角色回包在 `RecursiveRuntime._call` 的 `validate_output` 抛 `ValueError`，`step` 只落通用 `REJECTED`，未带 C4 category（见 G-11） |
| `lw-t10:priority_label-l3-gap` | `status=FAILED`；`TRIAL7_LIVE_20261227.md` 记 L2 SCHEMA_ERROR 后 DeepSeek 修复被 REJECTED；最终 summary 无细分 error_type | 新链路把教师/协议/基础设施/预算分开；历史任务不重写 | **历史映射未证实（UNMAPPED）**：summary 不能区分原 L2 错误与修复拒绝；保留原 `FAILED`，C4 新分类不能倒灌为历史事实 |
| 独立角色 L0×2（原 FAIL） | `target differs from projected node_id`，旧 verifier/角色输出问题 | 新链路将独立局检结果与传输分类分开；不写负样本 | 业务/验证失败，不是传输失败；后续补测已 PASS；原记录保留 |
| 独立角色 L3（原 UNKNOWN） | 显式 gap/缺上下文，`honest_unknown` 非负 | 新链路保留 `UNKNOWN`、不把未执行评成 FAIL；`ranked` 只接受独立验证 PASS | 与 C4 的 UNKNOWN 规则一致；后续补测已 PASS；原记录保留 |
| 独立角色 L1（原 FAIL → 复验 PASS） | 旧 verifier 关键词误判，非基础设施 | 新链路独立局检结果单独记，不把业务 FAIL 冒充负样本 | 历史原因保留，后续复验记录另存 |
| `lw-t10:discount_bucket-l2-gap`（SAFE_STOP） | 恢复源 UNAVAILABLE，非 provider 402/429 | C4 新链路以 `UNKNOWN`/`STOPPED_BUDGET`/资源停止区分，不自动写负样本 | 安全停止不得计为模型负例；旧记录保留 |
| 真实仓库 5 题 | 15/15 work item DONE，verification 含 PASS/FAIL/UNKNOWN；非精确 completion 为 UNKNOWN | C4 独立验证状态与软评分分离；UNKNOWN 不进入可排序的 PASS 候选 | 与 C1/补充审计一致；UNKNOWN/未执行不作为负样本 |
| 旧评分阶段 | 初始 9 候选只完成 2 后崩溃；补测后 12 SCORED / 0 UNKNOWN；异常分支测试覆盖但 `runs/` 无真实 UNKNOWN 评分记录 | C4 独立评分：全空/预算耗尽/格式错误均保留 UNKNOWN，失败记录不生成 preference | 新路径有离线证据；真实 `UNKNOWN/SCORING_FAILED` 样本为 0（未证实），不得把补测成功当异常分支真实执行证据 |

**C1-SCORE-01..04 复核：**

| 编号 | C4 已落地实现/证据 | C3 复核与剩余缺口 |
|---|---|---|
| `C1-SCORE-01` | `ProductionRuntime._decide` 将 `ClientError` 分为 `PROTOCOL_SCHEMA`/`CONFIGURATION_BLOCKED`/`INFRASTRUCTURE`，预算转 `Stopped`；`recursive_scoring.error_kind` 分 `BUDGET_EXHAUSTED`/`PROTOCOL_SCHEMA`；失败评分 `UNKNOWN` | **处置已落地，但残差存在**：普通角色响应在 `_call` 的 Schema 校验失败只落 `REJECTED`，无 category；旧 trial7 汇总仍保留 `FAILED`，无自动回填（G-11） |
| `C1-SCORE-02` | `eval_feedback_4b.evaluate` 全 null 改 `soft_evaluation_status='UNKNOWN'`；C4 `checked_rating` 全空写 `NO_OBSERVABLE_RATINGS`；旧 `_sample` recovery 分支要求双方至少一个数值评级 | 代码、`test_dimensions_and_separate_aggregates`、`test_budget_exhaustion_and_all_null` 对齐；PASS |
| `C1-SCORE-03` | `recursive_scoring.choose` 用独立 PASS→Alignment→Quality 的确定性排序，`C4_CHOICE.basis`/`C4_SELECTED`、原始请求/候选独立保存；模型首选仍来自第一次调用 | 业务选择实现和测试存在；但 `reconcile` 对 `C4_CHOICE` 只校验候选存在/批次一致，未校验 basis/确定性选优，也未要求所有 CHOICE/EXPOSURE/FEEDBACK/REVERIFIED 事件齐全（G-07） |
| `C1-SCORE-04` | `recursive_scoring.ranked` 仅接受 `verification=PASS` 且两视图完整均值；独立 UNKNOWN 的软分只保全审计；`export_recursive_scoring` 将此类行 `label_status=UNKNOWN`、`negative_sample=false`；不生成 preference | `test_unknown_is_preserved_and_scores_cannot_release_candidate` 核对 `SCORED` 软分 + `UNKNOWN` 独立验证 + 无发布；PASS（真实教师异常样本仍未证实） |

### 3.2 未选中候选、独立导出、R0–R3、反事实与 UNKNOWN

| 核对点 | 实际代码/持久化与导出 | 证据与结论 |
|---|---|---|
| 未选中候选保全 | `recursive_scoring.run` 对每个候选先 `C4_CANDIDATE`（含 `verification_ref`、`negative_sample=false`），再为每个候选写 `C4_EXPOSURE(selected=...)`；导出 `node_export.export_recursive_scoring` 输出 `selected`、原始 `candidate_ref`、评分原件、反馈/父候选、独立验证并强制 `negative_sample=false` | `test_same_state_revises_and_reverifies_with_separate_labels`：3 候选、`selected` 顺序 `[False, False, True]`、2 个未选中全部保留；非选中不是负样本。**通过（开发证据）** |
| Quality/Alignment 独立导出 | `recursive_scoring.DIMENSIONS` 把 `reasoning/code_quality/complexity` 与 `contract/constraints/boundary` 分开；`_call` 每次用独立 `purpose/SCHEMA/label_invocation_id` 调用；`export_recursive_scoring(view=...)` 分文件导出并携带 `requirement_origin_ref/level/purpose`、评分出处、候选/提交复验引用 | 测试主探针 Quality 4 行、Alignment 5 行；3 个局部候选之外分别含反事实 1 和根需求审核 1；两侧 `label_source.invocation_id` 不同；全部 `training_eligible=false`。**通过**（是不同教师调用/不同 Schema，不是独立人工审查） |
| R0–R3 与 `semantic.requirement_origin.record_ref` | `requirement_origin.RECORD` 绑定 `task_id/language/requirements_ref/level/purpose/source_ref/originator/source_kind/review_ref/observations/assessment`；`freeze` 返回 `with_origin`，`incompleteness.routing_record` 对比 `with_origin(origin, origin_ref)==observations` 并写 route `requirement_record_ref`；`ProductionRuntime.start` 在启用评分时必须存在 origin；`recursive_scoring.reconcile` 要求每个 C4 事件 `origin_ref` 与 route 相等；导出回填 origin ref/level/purpose | `test_r0_r1_r2_r3_binding_and_reassessment` 核对四级 origin record_ref/level、导出 `requirement_origin_ref`；R3 导出 `alignment.label_status=AUXILIARY`；`test_c7_review_freezes_r2_before_solver` 核对 R2 合成来源。**记录与导出绑定通过**；但见 §3.3 的 R3 排序口径风险 |
| 反事实配对保全 | `scoring_material.PAIR/SIDE/COMPARISON/EXECUTED` + `checked_pair`：Quality 固定同一 `origin_ref`、要求独立 PASS 两侧和独立等价覆盖；Alignment 固定同一 `artifact_ref`、要求 requirements 文本不同但 source/language 相同且独立 PASS/FAIL；`record_pair` 写 `quarantine` 前缀 `c4-material:<run,task>:`，导出合并并重算 | `add_pairs` 保存 Quality 1 对、Alignment 1 对；导出 Quality/Alignment 各 1 条 `scope=counterfactual`；两侧 origin/artifact 约束核对。**配对保存与导出通过**；`checked_pair` 未比较 Alignment 两侧 `task_id` 相等（G-07 观察项） |
| UNKNOWN/未执行不标负 | `C4_CANDIDATE`/`C4_EXPOSURE`/导出行均固定 `negative_sample=false`；`verification` 对缺失推进条件返回 `UNKNOWN`；`export_recursive_scoring` 对非 PASS 或缺提交复验的行写 `label_status=UNKNOWN`（R3 SCORED 为 `AUXILIARY`）；生产代码无 `negative_sample=True` 赋值（全库 grep 仅测试反例） | `test_unknown_is_preserved_and_scores_cannot_release_candidate`、`test_budget_exhaustion_and_all_null`、`test_malformed_score_is_preserved_as_protocol_failure`、`test_r3_assumption_has_no_reliable_alignment_label`；**通过**（真实 UNKNOWN 异常轨迹未证实） |

### 3.3 C4 复核发现的残余缺口（不自行改核心语义）

1. **C4_CHOICE/事件完整性（G-07）**：`recursive_scoring.reconcile` 对 `C4_CHOICE` 只走通用候选/批次检查，没有校验 `basis` 与 `choose(candidates)` 的确定性结果、没有要求每批唯一/必须存在 CHOICE/EXPOSURE/FEEDBACK/REVERIFIED，也未禁止修改 `C4_SELECTED` 与 `C4_CHOICE` 的关系。报告中的“逐事件对账”因此强于实现；交 D2/D4。
2. **R3 辅助分使用口径（G-07）**：导出让 R3 的 Alignment 标 `AUXILIARY`（`node_export.py` L1772-1773，测试 `test_r3_assumption_has_no_reliable_alignment_label`），但 `recursive_scoring.ranked/choose/run` 不读取 `origin_ref` 的 level；R3 的 Alignment 分数仍参与采样触发、反馈/修订与最终排序。是否允许“辅助分驱动生成但不进入训练标签”需 D1/D2 对口径确认；当前不能宣称 R3 分数对排序无影响（C4 报告未作此宣称，C3 如实登记）。
3. **Alignment 配对身份**：`checked_pair` 校验 requirements_ref 不同、source_ref/language 相同，但未校验更差侧 `task_id` 与 anchor/更好侧相同；若“同一任务改需求”是硬约束，需在 D4 对账前明确。
4. **根 L3 的 Alignment 输入**：`ProductionRuntime._project_teacher` 只在 `role=="L2"` 且 root 时注入 `frozen_requirements`（L519-522）；直接 L3 根评分的 `scoring_input` 不含原始用户需求，只含局部契约。若 C4 要求所有根级 Alignment 以原始需求为准，这是未覆盖分支；当前测试只覆盖 L2 根（`test_c7_review_freezes_r2_before_solver` 与 `test_same_state_revises_and_reverifies_with_separate_labels`）。

## 4. C5 转交四类核对（迁移异常、召回/双引用、FIM、真实消费）

### 4.1 迁移与历史异常

- C1 §3.2 的历史事实保持不变：trial7 的 24 个 retrieval projection 元数据为 `formal_ids=0/reference_ids=240`、`binding_authorized=false/executable=false`；旧 L2 primitive plan 在 `BEHAVIOR_PLAN_GOAL_REF`（`goal_ref=root`）失败，未产生提名/晋升；`runs/` 未见真实 Primitive ingest/promote/Review 终局，故历史真实晋升仍为未证实。
- C5 没有删除旧异常路径；它把可执行的候选/审核入口接到新守卫 Runtime 的 `recursive_primitives`，并用离线探针验证“合法无提名”“UNKNOWN 不标负”“超额未展示”“硬冲突”。历史 trial7 的失败/UNKNOWN 原样保留，不回填成新分类或成功。
- C1 §3.1 所列 12 条 `role-soft-evaluation-4b` 的真实评分与历史 `UNKNOWN=0` 仍不算 C5 的 AI Review 真实执行；C5 真实 AI Review、真实新样本、真实 FIM 触发均为 0。

### 4.2 召回/曝光分母与 `retrieval_evidence_ref`/`nomination_event_refs` 双引用

| 核对点 | 代码/数据链 | C3 结论 |
|---|---|---|
| 召回分母 | `retrieval_v012.PrimitiveCandidateProjector.project(..., audit=audit)` 保存 `recall_count=len(recalled)`、`candidates=` 每个召回项的 `id/score/rank/disposition/reasons/candidate`，并区分 `displayed/filtered/top_n/context_budget`；`recursive_primitives.retrieve` 把 audit、`visible_candidates`、`selectable_ids`、snapshot/conditions/ref 写 Store artifact。`research_rows` 复核 `len(candidates)==recall_count`、ID 唯一、catalog/provider digest、与 snapshot 一致 | **分母可计算、可复核**；`top_n/context_budget` 不冒充 FAIL，未展示候选不写教师拒绝标签；`test_retrieval_selection_nomination_and_human_promotion` 覆盖 4 召回（PASS 1/FAIL 1/UNKNOWN 2）、曝光 2、Top-N 省略 1，导出 1 行/4 候选/2 曝光。**通过（离线）** |
| 曝光分母 | `research_rows` 只有在 `call["http_attempts"]` 至少一次 `started=true` 时把 `visible_candidates` 记为 `exposed_ids`；未发出/预算/限速未开始为 `NOT_EXPOSED`；`teacher_selection` 对已曝光响应按 `response.primitives` 记 `SELECTED`/`NO_SELECTION_RECORDED`，对未曝光记 `NOT_EXPOSED` | 曝光是“实际发送 HTTP”而非“生成投影”；`test_retrieval_selection_nomination_and_human_promotion` 与 `call_links` 对照。**通过（离线）** |
| `retrieval_evidence_ref` | `RecursiveRuntime._reason` 写 `PRIMITIVE_RETRIEVED`，并仅在非 quality/alignment 的 L2 call 的 INVOKED provenance 加 `retrieval_evidence_ref`；`node_export.export_recursive_diagnostics` 把它放在 `calls[].extensions.C5`；`diagnostic_receipt → recursive_primitives.call_links` 校验事件、task/node/work/graph/node_version、请求 `primitive_candidates` 等于 `visible_candidates`、请求 `primitive_refs` 等于 `selectable_ids` | 事件→请求→原件→导出链闭合；主调用 `retrieval_evidence_ref` 与 `export_recursive_retriever` 行一致。**通过（隔离导出）**；官方 `research_rows` 行本身**不含** `nomination_event_refs`（G-08），单看该 JSONL 不能完成双引用对账 |
| `nomination_event_refs` | `stage_nomination` 在接纳后写 nomination artifact、`PRIMITIVE_NOMINATION_STAGED(invocation_id, nomination_ref, review_ref)`；`call_links` 扫同 invocation 的事件，核 raw_ref、response 中的 nomination、review.origin_ref，再返回 refs；主链在诊断回执的 `calls[].extensions.C5` 暴露，测试断言 L1/L2 各 1 条 | **内部诊断回执双引用有证据**；`export_recursive_retriever`/`research_rows` 未携带 `nomination_event_refs`，故“双引用完整对账”只在 diagnostic 层通过，在 Retriever 独立导出层部分（G-08） |
| 未曝光/UNKNOWN/未选中不标负 | 候选 `compatibility.status` 可为 UNKNOWN；`research_rows` 给未曝光候选 `teacher_selection=NOT_EXPOSED`、`positive_sample=false/negative_sample=false`；`stage_nomination`/review `available_for_bind=false`、`installed=false`；旧 `primitive_ingest` 的 Candidate 不等于 Verified/Reusable | 代码无生产路径把 UNKNOWN/未曝光写成负训练标签；`test_retrieval_selection_nomination_and_human_promotion` 断言 `negative_sample=false`。**通过（离线）** |

### 4.3 FIM 源修订绑定与许可传递

| 核对点 | 代码与实际结果 | 结论 |
|---|---|---|
| 文件快照/编辑绑定 | `recursive_primitives.implementation_feedback` 读 `artifact_ref` 后要求 `artifact["content"] == edit`、`base_ref == edit["base_hash"]`、`L3PatchSnapshot` 的 `base_hash == base_ref`、`after != before`，从实际 diff 生成补丁并计算 `fim:<digest>` 变体；`record_verified_local_implementation` 保存 `implementation/fim_diff/patch_digest`；`primitive_variants.build_family_sidecar` 核对 derivation 的 parent/region/diff/test_refs/source_refs | **已验证编辑/基快照/局部变体绑定**（离线 `test_verified_fim_stages_a_distinct_pending_variant`）；`PENDING_REVIEW`、`installed=false`、`promotion_eligible=false` |
| 父 Primitive/修订绑定 | `implementation_feedback` 把 `behavior_evidence[parent_primitive_id,parent_revision]` 复制进 derivation，`variant_id` 由 parent/revision/artifact 计算；sidecar 仅要求字段存在且 parent 匹配 derivation | 值绑定存在；**未在 Runtime 侧核对 parent 在冻结 catalog 中存在、版本有效或与 provider 快照一致**；该层仍是待审数据，不是正式安装 |
| 来源/许可传递 | `implementation_feedback` 的 derivation `source_refs=[base_ref]`（仅基快照 hash）；`record_verified_local_implementation` 的 `_source_refs_intact(source)` 取的是注入 adapter `data["source"]["source_refs"]`，不读取 `production.ProductionRuntime._source` 的 route `source_inheritance_ref`/`license_ref`/`ExclusionTable` 结果；C5 探针 adapter 给的是 `{"path": path}`（无 source_refs）→ 产生 `source_refs=[]`、`source_provenance=PENDING_REVIEW`、`semantic_record.provenance.license='UNKNOWN'`、promotion blocker | **未闭合**：文件快照 hash 有，但仓库固定 commit、许可、污染/排除与 Runtime 授权链没有自动传递到 FIM 候选（G-06）；正式 FIM 不能据此晋升/发布 |
| 正式 FIM 生成与许可 | 旧 `real_repo_fim` 的 mask/source/bundle 函数存在，但 `ProductionRuntime` 无 live FIM runner；`__init__` 对 implementation adapter 只允许 `MockTransport`；没有把真实仓库来源审核/隐藏 oracle/根级独立验收接到新入口 | **正式 FIM 未接通**；C5 的“离线 L3/FIM 部分接通”不能写成正式生产完成 |

### 4.4 真实触发后产物消费与正式未证实项

- `test_verified_fim_stages_a_distinct_pending_variant` 由测试脚本注入临时文件、离线检查器和 `MockTransport` 教师触发；事件 `PRIMITIVE_IMPLEMENTATION_FEEDBACK` 保存候选、sidecar 和 review，但 Runtime 的节点闭环只用原始 `artifact_ref`/`checks`，没有后续模块读取 sidecar 候选来发布、安装、检索或训练；也没有真实教师触发的 FIM 样本。**真实触发后的产物消费 = 0/未证实**。
- C1-PRIM-01..05 的 C5 闭合核对如下（均以离线证据为准）：

| C1 编号 | C5 实际实现/测试 | C3 结论 |
|---|---|---|
| `C1-PRIM-01` | `retrieve` 把 UNKNOWN 以 `applicability=UNKNOWN` 的 reference 候选放入预算内 `primitive_candidates`；导出给 `negative_sample=false`；不授权绑定；测试核对 `int.add` UNKNOWN 曝光 | 策略已在 C5 离线路径落地；正式显示权限仍受原门禁，真实教师未验证 |
| `C1-PRIM-02` | `selectable_ids` 仅取 grants 内且 `compatibility=PASS` 的 formal candidate；reference 无 `plan_reference_allowed`；`_validate_primitives`/`l2_output_schema` 检查引用；测试 `formal_ids=0` 的旧事实与 C5 新主探针分离 | 计划引用与绑定分离可复核；不自动批准/安装 |
| `C1-PRIM-03` | `primitive_ingest.ingest` 的 UNKNOWN Candidate 与 `teacher_suggestions` 的 `state=Suggestion, stored=False` 保持区分；`queue_review` 可存无 candidate 的待审；`promote_reviewed` 明确拒绝无 candidate 晋升 | 候选资格/审核队列口径落地；正式审核权威仍外部门禁 |
| `C1-PRIM-04` | `record_verified_local_implementation` 的非 PASS/无 reuse 结果不生成已验证反哺；C5 探针的局部整段 PASS 记 `PENDING_INDEPENDENT_BEHAVIOR_TESTS`；缺证不写负例 | 代码与离线探针通过；独立行为测试真实证据未证实 |
| `C1-PRIM-05` | `retrieval_v012.project` 将 `NO_CORE_TERM_MATCH`/hard blocker 与 `top_n`/`context_budget` 分开；`research_rows` 保留 disposition/reasons，未曝光/未召回不写教师拒绝标签；测试 `int.multiply` 为 `top_n`、`int.increment` 为 `INCOMPATIBLE_CONTRACT` | 口径分离通过；独立 Retriever JSONL 的双引用缺段见 G-08 |

| 正式/未证实项 | 当前证据与缺口 | 是否宣称完成 |
|---|---|---|
| 正式 FIM | 仅离线 `_implement` + `MockTransport`；无 live FIM adapter、隐藏 oracle/根验收；见 §4.3 | **否（未证实）** |
| 生产域 AI Review | `queue_review` 默认传空 packet、无 `diagnose_fn`；只有操作者注入的离线分析测试；`review_candidate` 永远 advisory/requires_human_signoff；无真实 AI Review 调用 | **否（未证实）** |
| G4 准入 | `promote_reviewed` 到 Reusable 只写 `AWAITING_EXTERNAL_APPROVAL`；未见 12 候选审批、dossier `admitted=true` 或用户逐卷决定；旧 `chain admitted=false`/M7 不动 | **否（未实现/未获授权）** |
| 安装/可见性/执行 | `handoff` 固定 `installation=NOT_RUN/retrieval_visibility=NOT_PUBLISHED/execution=NOT_RUN`；无 `InstallationRegistry` 写入、无发布后可见性实测、无 provider 执行 | **否（0）** |
| 真实触发后消费 | 只有临时副本离线探针；无真实教师/真实仓库触发，无下游消费者读 sidecar/candidate；见 §4.4 | **否（0）** |

## 5. C6/C7 规则在衍生题构建与扩量路径上的约束

### 5.1 C6 六维、难度四分、五形态软分布

| 规则 | 代码/数据证据 | 入口强制情况 |
|---|---|---|
| 六维独立记录 | `incompleteness.PACKET/OBSERVATIONS/assess` 把 Completion、Semantic、Context、Dependency、Atomicity、Difficulty 分开；`assess({})` 固定五个标量 UNKNOWN + Difficulty 四个 UNKNOWN；`routing_record` 把 `assessment`、`initial_state`、`assessment.semantic.requirement_origin` 固化到 route；`requirement_origin.RECORD` 另存 observations/assessment | `ProductionRuntime.start(..., routing_source=...)` **强制**读受信 packet、复核 root/requirements/引用；C6 路由包与需求、工件分开 `SourceGrant`；不能用调用方 `entry` 参数绕过（C6 新接口移除手动入口参数）。**通过（离线）** |
| 难度四分 | `incompleteness.DIFFICULTIES=("target","estimated","teacher_measured","student_measured")`；target=operator_target；estimated 必须带 rubric_ref；teacher/student measured 必须独立源；`requirement_origin.reassess` 对实测要求 `executed=true` 且 `attempts>=1`；`TaskConstructor._assess` 只产 target/estimated，两个实测固定 UNKNOWN | 难度不参与 `decide`；C6 测试同难度不同语义分别走 L1/L2/L3；C7 测试 low/high estimated 同进 L2、缺 context 进 L0。**通过（离线；真实实测为 0）** |
| 五形态软分布 | `incompleteness.SHAPES` 5 类；`mask_observation` 按区域/模块/符号或历史回执算形态；`distribution` 接受可选 soft targets，报告联合计数、空格、share−target；C7 `distribution_report` 同时报告 primary C6、scope shape、history overlap、`joint_targets`、六维分布；`expansion_plan` 只提缺口，不设置固定配额/笛卡尔积 | `distribution`/`distribution_report` 是监控/软目标，不拒绝采样组合，不参与入口裁决；`construct` 的 `distribution` 参数未做 Schema/规则校验（见 §5.2）。C6 60 目标历史计划分布：整函数体 48、多关联函数 12、其余 0，20/25 单元格为空；C7 历史复评 60/60 `PRESERVED_TARGET`、actual_shape/split UNKNOWN。**软约束记录通过；真实分布/权重未证实** |
| 历史回填 | `incompleteness.backfill` 只从 `P1_05_{GO,JA,PY,RS,TS}_TARGETS_20261229.json` 的 `targets` 取可核实定位，`C6_TARGET_ASSESSMENTS_20270101.jsonl` 60 行；Go/Python/Rust/TS 单符号按整函数体，Java 多符号按多关联函数，标 `historical_target_plan`；`C7 reassess_targets` 重算与 60 行逐行相等，保留缺失 `reviewed_mask/dependency_receipt/behavioral_verification/lineage_split` | `test_c6_backfill_counts_and_joint_distribution`、`test_historical_rows_preserved`；JSONL 实读：60 行、全部 boundary false、无 `negative_sample`、C7 每行 rules 为 `minari.entry-routing/1` + `minari.task-constructor/1`。**通过（只读聚合）** |

**C7 分布与真实空分母（只读核对）：** C7 的 5 个离线唯一构造任务主形态五类各 1；跨模块按 scope 计数 2 条，Git 历史回退 1 条与跨模块重叠，故主形态与 scope/history 两种分母不能混算。离线软目标探针：回退 0.40 vs 实际 0.20（差 −0.20），Python 跨模块目标 0.20 vs 实际 0.40（差 +0.20）；Rust 分母 0，偏差 UNKNOWN。真实批次五语言×五形态共 25/25 格为空、真实构造 0；`distribution_report`/`expansion_plan` 输出 rules 但不设固定配额或生产权重。

### 5.2 Task Constructor 定位、来源审计与扩量提示

- **工厂侧教师角色**：`task_constructor.ConstructorTeacher` 是注入协议，`TaskConstructor.construct` 的构造记录固定 `source_kind="offline_fixture"`、请求固定 `role="factory_task_constructor"` 与 `rules=list(RULES)`；它生成派生任务提案/公开遮蔽工作区，不是 Minari 的 L0–L3/Retriever/Quality/Alignment 角色产出。`docs/research/INCOMPLETENESS_ROUTING.md` 明确 Task Constructor 与需求构造 AI 是教师角色，云端轨迹只供来源审计。
- **隔离审计，不直接训练**：`TaskConstructor` 写 `audit_store` 的 `request/proposal/construction/mask/review/verification`；`start_offline` 要求 solver Store 与 audit Store 不同且不互相嵌套，复制给 solver 的只有公开 requirements/masked files、C6 路由包和经审的公开引用；`_guard` 扫遮蔽片段/隐藏源，测试核对 `217`、private refs、verification/review 等不进入 HTTP body 或 solver artifacts。C7 构造轨迹没有进入 Minari 角色训练行、权重或正式数据消费者（当前也没有正式训练/导出路径）。
- **真实差异**：C7 只实现 `start_offline`，并要求 `runtime.source_kind == "offline_http_fixture"`（离线 HTTP 替身），不接受 live `guarded_teacher_http` 派生题交接；真实教师/真实新样本/教师实测/学生实测均为 0。故“Task Constructor 轨迹不进权重”是当前离线边界和代码隔离事实，不是已完成真实训练排除的证明。
- **规则携带 vs 入口强制（G-09）**：
  - `TaskConstructor.construct` 的 `common` 与 `request` 固定写 `rules=("minari.entry-routing/1","minari.task-constructor/1")`；`reassess_targets`、`distribution_report`、`expansion_plan` 的返回值也都带 `rules`。**自家输出必带规则**。
  - 但 `construct` 接收的 `distribution` 只有作为字典传给教师/存储，未校验其是否携带当前 C6/C7 规则或版本；`start_offline` 只校验 `quarantine` link、`result_ref`、status=`CONSTRUCTED`、public 摘要/_guard，不校验 `result["version"]`/`result["rules"]`；`expansion_plan(report, ...)` 不校验入站 `report["rules"]` 即重新写当前规则。代码库没有通用“衍生题构建/扩量单”Schema/校验入口来拒绝缺规则或旧规则工单。
  - 结论：**规则在生成物和文档中已固定，但入口消费层没有强制拒绝无/错 C6/C7 规则的来单；扩量单必须人工/审查流程携带规则，或由 D5 补入口校验**。本单只登记，不改变核心规则。

## 6. C2 待裁决：局部再拆分后的现行根回执责任

**状态：待用户裁决，C3 不裁决、不改版本绑定检查、不改代码。** 该问题不是“模块不存在”，而是深层路径的现行版本凭证责任未定，现行严格检查会拒绝旧图凭证。

### 6.1 实际调用链与现有失败证据

1. 初始 L1 接纳时，`L1Decomposer._admit` 产生 `l1_validator`，其 `binding` 使用 `output_binding`（`graph_revision=updated.revision`、`node_version=updated.node_version(node_id)`），见 `data_factory/l1_decomposer.py::L1Decomposer._admit` L537-570。
2. 下级节点后续由 L2 `propose` 发起局部再拆分，`RecursiveRuntime._local_split → _admit_split` 把图推进到新 revision（C2 深层探针到修订 3；既有 `f03` 的局部拆分也推进图版本）。局部子图/中间节点可各自得到 PASS 证据，但初始根的 L1 validator 仍绑定旧图版本。
3. 根后续调用由 `RecursiveRuntime._cause` 识别前一角色为 `L1`（返回 `kind="feedback"`、`feedback_ref` 为前一 validator），不是 `decomposition_change`；`ProductionRuntime._l2_visible` 只对 `change_kind=="decomposition_change"` 生成 role/2 闭合反馈，无法代替 L1 契约修订回执。
4. `L2Reasoner._feedback` 对 `prev["role"]=="L1"` 调 `_l1_continuation_feedback`；后者在 `data_factory/l2_reasoner.py::_l1_continuation_feedback` L505-511 要求 `binding` 的 `run_id/task_id/node_id/graph_revision/node_version` 全部等于当前图/节点，旧回执被拒绝为 `L1 feedback validator binding is stale`。根最终落 `UNKNOWN`，不能闭合。
5. 实测反证：本单在常模与 `-O` 模式分别运行
   `.venv-df/bin/python -m unittest tests.test_recursive_runtime.RecursiveRuntimeTests.test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected -v`
   两次均得到 `AssertionError: 'UNKNOWN' != 'VERIFIED'`（各约 30 秒，`FAILED (failures=1)`）；原断言和版本绑定检查未修改。C2 报告 §4 的附加深层探针也记录“修订 3、叶/中间节点有 PASS、根 UNKNOWN”，并说明以基线 Runtime 仍复现同一 stale 拒绝。

### 6.2 影响面（只登记）

| 影响对象 | 当前影响 |
|---|---|
| CA-03 自主结构因果 | 局部再拆分后的根无法以现行版本凭证完成闭环；深层结构因果/后续消费链未达到可签收证据（已有 `f03` 反证）。 |
| CA-04 动态状态与反馈 | 根后续本应反馈并继续，实际因凭证版本拒绝停止为 UNKNOWN；深层状态转移/反馈对照不能记通过。 |
| CA-06 语义与独立验证 | 叶/中间节点各自 PASS 不能完成根级独立验收；不能把子节点 PASS 或根任务 UNKNOWN 冒充完整语义闭环。 |
| CI-02/03/04/06/08/09 | 自主拆分、局部推理/再分解、反馈回流、结构状态、冻结/独立验证与版本化持久化均有未验证/反证范围；不签发 CA 通过。 |
| C3 迁移验收 | C3 只能确认“已接线且失败边界如实保留”，不能把深层自主递归迁移写成完成；真实试生产前须解决责任或保持暂停。 |
| D1 结案矩阵 | 必须把 C2 根回执责任列为待裁决项（P-01），保留 `f03` 反证与深层 UNKNOWN，不得以其他局部测试绿色抵消。 |
| D2 CORE-05 复验 | CA-03/04/06 的独立复验前置未闭合；CORE-05 不能给完整 P0 通过。 |
| D4 四路对账 | 根调用/回执/图版本/子节点工件/导出之间无法完成当前图版本的合法闭合链；需保留失败回执，不能补造根 validator。 |
| D5 试生产前置 | 任何真实深层任务试跑前必须先裁决责任与独立证据；当前深层路径保持暂停，不得开正式生产/导出。 |

**待用户明确的问题（不附推荐实现）**：在保留 `_l1_continuation_feedback` 的精确 run/task/node/graph/node_version 绑定检查前提下，局部再拆分后由谁（L1、Runtime、独立验证者或组合）、依据哪些独立证据产生当前根继续执行所需的新版本回执，以及该责任归 C2/B2 还是其他后续工单。本单不改变 `_l1_continuation_feedback`、不把初始凭证改绑新图、不放宽 f03 断言。

## 7. 旧入口隔离标注与训练集边界

### 7.1 RD-09 / EXP-10 固定模板入口

- `data_factory/rd09_trial.py::BOUNDARY` 与 `expansion_trial.py::BOUNDARY/DB_BOUNDARY` 已加 `source_kind="fixed_template_control"`、`training_eligible=false`、`production_enabled=false`、`formal_export=false`/`formal_export_allowed=false`；存入 SQLite rows 的调用/结果边界带同一标记。
- `ProductionRuntime.LEGACY_TEMPLATE_ENTRIES` 列 `rd09_trial`、`expansion_trial`；`ProductionRuntime.start(entry_source=...)` 在配置/任务/HTTP 前调用 `reject_legacy_production` 写 quarantine 并拒绝。旧 `run_trial(production=True)` 也同样先拒绝。`test_fixed_template_entry_is_rejected_before_http` 对两模块核验“拒绝发生在 HTTP 前”、`BOUNDARY.source_kind` 正确、Store 有 2 条隔离拒绝。**显式隔离通过（代码/测试）**。
- 边界仍是“保留作对照可运行”：两个模块的 `main()` 没有 `--production` 开关，默认调用仍进入旧对照入口、可写 Store 并受配置的 `network_enabled`/transport 约束；`production=True` 只在 Python 调用方显式传入时触发固定模板拒绝。测试和本报告不把“默认 CLI 可运行”误称为正式生产入口；正式生产路径不接受这两个 `entry_source`。

### 7.2 其他固定模板/研究入口

C1 §1.3 列出的其他固定角色/阶段流（`trial7_runner`、`trial7_supplement`、`lw_d_batch`、`l2_ndt_experiment`、`l2_gap_experiment`、`l2_ablation`、`bidirectional_experiment`、`layered_contrast*`、`real_repo_teacher`、`reasoning_teacher`/`d2_pilot` 等）仍保留 `training_eligible=false` 等历史边界，但没有统一加入 `fixed_template_control`，也没有 `production=True` 拒绝入口。C2 报告已明确“其他 24 个 C1 入口未改标签”。因此**隔离标注只对 RD-09/EXP-10 显式补齐；对其他固定模板入口，依赖“旧路径不接新 Runtime + 所有旧边界关闭 + 操作者不得将其当生产入口”，不是统一的代码强制隔离**（G-10）。

### 7.3 模板轨迹、L1 分解监督与正式训练

- C1 §1.5 的 9 个 RD-09/EXP-10 runs 目录仍只作模板/历史对照：只读聚合显示所有 `rd09_school_calls` 的 `training_eligible=0/production_enabled=0`；本单不读/不改原始提示正文，不移动/删除运行目录。
- 新入口的 `node_export.export_recursive_diagnostics` 对无 route 的旧 role/1 诊断统一写 `source_kind="offline_scripted"`、`quarantine_reasons=["offline_scripted_teacher"]`、`training_eligible=false`；守卫 route 的诊断/评分/检索导出走 `DIAGNOSTIC`/`BOUNDARY`，仍只读作隔离审计。当前不存在从守卫 Runtime 到 `dataset_export` 正式准入/正式训练的直连路径。
- **旧 `export_node_views` 的遗留口径**：`node_export._finalize_row` 对本地 `verdict=PASS` 的旧 RD-09/EXP-10 行仍可赋 `positive_candidate=True`（`BOUNDARY` 同时固定 `training_eligible=false`）；`NodeTrainingConsumer.positive_examples` 只复用 `consume_rows` 的 positive 行，不按 `training_eligible` 再拦（A6 的 `NE:D-01` 待确认：隔离读回/正向预览与正式消费字段如何区分）。因此：
  - **L1 分解模板监督未进入正式训练/正式导出**（正式门禁未打开，所有边界 false，`dataset_export` 正式路径仍拒绝）；
  - **但隔离导出/参考消费者仍能返回 `positive_candidate` 的 L1 行**；在用户就 `NE:D-01` 作出语义裁决前，不能把“隔离预览返回 positive_rows”写成可训练资格，也不能声称模板行已在行级 quarantine（G-10）。

## 8. 丢失项清单、D 阶段转交与待裁决清单

### 8.1 C1 能力范围内的局部丢失/未迁移机制（整项丢失=0，局部=6）

| ID | C1 能力 | 具体缺失/未证实段 | 代码证据 | 归属与级别 |
|---|---|---|---|---|
| G-01 | #4 token/字节 | provider usage 已记录但不回写 `NodeRounds` 预算；缺失 usage 不标 estimated，预算结算仍用 UTF-8 字节代理 | `recursive_production.py::reported_usage`（`"reported_usage"` 只收整数）；`recursive_runtime.py::_call` L264/L297/L306 原文 `"tokens = input_tokens + len(canonical(response).encode())"`、`"settle_invocation(db, invocation, tokens=tokens)"`；`node_rounds.py::settle_invocation` 只收该 byte proxy | D2/D5；**重要**（不影响当前免费粗预算拒绝，阻断精确 token/付费预算声明） |
| G-02 | #6 多候选 | 仅 L2 `bind/plan/behavior` 与 L3 `implement` 支持同状态候选；L1 初拆/修订、L2 `propose/ask/stop/typed_hole`、L0 无候选批 | `recursive_production.py::_local_candidate` L605-619 原文 `supported = ("bind", "plan", "behavior") if role == "L2" else ("implement",)`；`recursive_runtime.py::_initial_split`/`_root_interaction` 直接 `_call` | D1/D2；**重要**（CA-04/07 覆盖范围） |
| G-03 | #7 评分/反馈 | 与 G-02 同一范围；L1/L0/非局部动作无 Quality/Alignment 评分、低分反馈、再生成；旧 trial7 角色级评分仍隔离 | `recursive_scoring.run` 仅在 `_local_candidate` 进入，动作外 `"SKIPPED"`/`"model_chose_other_action"`；旧 `eval_feedback_4b`/`trial7_*` 保留 | D1/D2；**重要** |
| G-04 | #8 FIM | 只有离线 `MockTransport` + 注入 adapter 的 FIM 编辑反哺；无 live FIM runner、真实 Git/隐藏 oracle/根级独立检查、正式来源审核 | `ProductionRuntime.__init__` L261-267 原文 `"offline probing requires an in-memory HTTP mock"`、`"implementation probing requires paired adapters and offline transport"`；`recursive_primitives.implementation_feedback` | D5；**阻断**正式 FIM/生产验收 |
| G-05 | #10 提名/Review/晋升 | 仅 Candidate 暂存、advisory review、HumanReviewer/旧证据驱动的 Reusable 交接；正式 AI Review 调用、G4 准入、安装/可见性/执行未接 | `recursive_primitives.queue_review/promote_reviewed` L95-141；handoff 原文字段 `formal_admission="AWAITING_EXTERNAL_APPROVAL"`、`installation="NOT_RUN"`、`retrieval_visibility="NOT_PUBLISHED"` | D5/G4 原授权；**阻断**正式 Primitive 准入与安装 |
| G-06 | #11 来源许可 | `_source` 只做基本 review/exclusion/license；contamination/permission 是受信操作端声明字段；未走 `training_admission/production_policy`；FIM 候选只拿 adapter 的 `source_refs`，未继承 Runtime license/source_inheritance | `recursive_production.py::REVIEW_SCHEMA` 的 `"permission": {"const": "teacher_context"}`、`"contamination": {"const": "clean"}` 与 `_source`；`implementation_feedback` 原文 `base_ref = data.get("base_snapshot_ref")`、`source_refs` 来自 `data["source"]`；`l2_behavior_plan.py::_source_refs_intact` 原文 `refs = source.get('source_refs')`、缺失时 `return []`；`PENDING_REVIEW`/`"license": "UNKNOWN"` | D5/C5 后续；**阻断**正式训练/来源受限路径与 FIM 晋升 |

**“整项丢失”= 0；“未接通”能力= 0；上述 6 项是 13 项中 6 个部分接通的具体缺段。**

### 8.2 跨阶段新增审计/对账/证据缺口（6 项，不改变上面的 C1 整项计数）

| ID | 缺口 | 证据与影响 | 归属与级别 |
|---|---|---|---|
| G-07 | C4 回执/口径残差：`C4_CHOICE` 未校验确定性 basis/唯一/必需事件；`C4_SELECTED` 与 CHOICE 关系未闭合；R3 Alignment 虽导出 AUXILIARY 但仍可参与 `ranked/choose`、采样触发/反馈；Alignment 反事实未校验同 task_id；根 L3 无 `frozen_requirements` | `recursive_scoring.py::reconcile` L354-376（无 CHOICE 分支）；`ranked/choose/run` L93-110/208-250 不读 origin level；`scoring_material.checked_pair` L76-95；`recursive_production._project_teacher` L519-522 | D2/D4（必要时 C4 后续）；**阻断 CA-08 完整对账；R3 口径高风险** |
| G-08 | C5 Retriever 独立 JSONL 行没有 `nomination_event_refs`，双引用只在 diagnostic 的 `calls[].extensions.C5`；单文件导出无法完成 dual-ref 对账 | `recursive_primitives.research_rows` L245-305 只输出 retrieval ref/teacher decision；`call_links` L217-242 仅在 `diagnostic_receipt` 被调用 | D4/C5 后续；**重要（CA-08）** |
| G-09 | C6/C7 规则只在生成物里自盖；`construct` 的 `distribution`、`start_offline` 的 `result["rules"/"version"]`、`expansion_plan(report)` 的入站 rules 都不校验；没有通用构建/扩量工单 schema/gate；C7 `start_offline` 只准 offline runtime | `task_constructor.py` L346-400、L536-545、L694-700；规则常量 L25，construct 自写 L364/L391 | D1/D5；**高（扩量/试生产前）** |
| G-10 | 只有 RD09/EXP10 有统一 `fixed_template_control`/生产拒绝；其他固定模板/研究入口 24 个未统一标签；默认旧 CLI 未硬禁；旧 `export_node_views` 仍可有 `positive_candidate` 模板行（`training_eligible=false`），`NE:D-01` 待确认 | `recursive_production.LEGACY_TEMPLATE_ENTRIES` L32/L130-135；C2 报告自述其他 24 未改；`node_export._finalize_row` L936-970；`NodeTrainingConsumer.positive_examples` L2242-2248 | D5/D1；**高（CA-07/模板误用）** |
| G-11 | C1-SCORE-01 残差：普通角色响应 `_call` 原文 `raise ValueError(f"{role} response violates role Schema ({error.validator})")` 只落通用 `REJECTED`、无 category；旧 trial7 `priority_label` 等历史 `FAILED` 无细分字段，不能可靠归 C4 分类 | `recursive_runtime.py::_call` L313-317、`step` L435-443；`trial7_runner.py::_run_independent_roles` L701-718；`supplement_budget_audit_final.json` 仅 terminal status/reason | D1/D2/D4；**重要（历史口径/异常分类）** |
| G-12 | 真实执行证据为 0：新 `ProductionRuntime` 没有 `runs/` 真实 `recursive_tasks` 归档；全部“已接通”仅开发/离线替身；C4/C5/C7 的 C7 只离线、C2 深层失败 | C1/C2 报告与 `runs/` 只读盘点；本单真实教师调用 0、正式导出 0 | D2/D5；**阻断真实试生产/核心验收** |

### 8.3 D 阶段转交清单（每项标归属与阻塞级别）

| 阶段/归属 | 必须承接的内容 | 阻塞级别 | 不得声称完成的条件 |
|---|---|---|---|
| **D1 结案矩阵** | C1 26 入口/13 能力分母、C3 结论 6/6/0/1/0（已/部/未/隔/待）、G-01..G-12、P-01..P-12；把 C2/C4/C5/C6/C7 各自“已实现/部分/未证实”逐项对齐；保留 f03 反证、历史 trial7 汇总、旧模板行 NE:D-01 | **高（先决治理项）** | 不能用一个绿色测试或新入口代码存在抵消 G-04/G-05/G-06/G-12，也不能把 C4/C5 的局部开发证据写成正式生产 |
| **D2 CORE-05 独立复验** | 独立复核 CA-01..CA-09（`CORE_ACCEPTANCE` 的 T1–T8/硬门槛）；优先验证 C2 深层根闭合/f03、C4 CHOICE/R3/对账、C5 双引用/FIM/来源、C7 规则入口；核每个真实/离线分母及失败原态 | **阻断（P0 门禁）** | 不得把实现者自测、业务 PASS 或旧历史结果当独立 CA 通过；f03 反证未解决前 CA-03/04/06 不能签收 |
| **D4 四路对账** | 逐实体对账：原始请求/输出、调度事件、持久轨迹、导出/读取；重点 G-07（C4 CHOICE/缺失事件/R3/配对）、G-08（C5 nomination 双引用）、G-10（旧模板行/NE:D-01）、G-11（历史 FAILED 映射）；核对 `retrieval_evidence_ref`/`nomination_event_refs`、修复失败的根回执 | **阻断（CA-08/CA-09）** | 未解释孤儿/不符/串版/丢失/虚增/重复必须为 0；不能用同名 ID 或序列化相同代替真实因果/版本核对 |
| **D5 试生产前置** | 真实教师独立决策与预算、`network_enabled/paid` 不擅动；解决 P-01（根回执）和 G-04/G-05/G-06/G-09/G-10/G-12；正式 FIM/AI Review/G4/InstallationRegistry/来源许可/隐藏 oracle/正式导出门禁；C7 live 派生题路径；模板入口统一隔离或禁用 | **阻断（真实试生产/正式生产/正式导出）** | `training_eligible=false/production_enabled=false/formal_export=false` 不打开；真实教师调用 0、真实触发消费 0 不得写成已完成 |

### 8.4 待用户裁决（共 12 项；均只登记，不按推荐方案实现）

| 编号 | 待确认项 | 影响范围（CI/CA 与 C3/D） | 当前状态 |
|---|---|---|---|
| P-01 | C2 局部再拆分后的现行根回执责任（谁、依据哪些独立证据产生新图版本回执） | CA-03/04/06、CI-02/03/04/06/08/09；C3 深层验收、D2/D4/D5；f03 反证 | 待用户明确；C2 原报告保留 |
| P-02 | `RR:D-03` 递归 L2 首轮新增事实通道、来源权限与同键恢复 | CI-05、CA-05/T5；C2/C5/C6 的初始可见事实 | 待确认 |
| P-03 | `R-D03` 继承输入的唯一/多覆盖/零覆盖与消费义务 | CI-02/08、CA-03；L1 契约/分解 | 待确认 |
| P-04 | `L3-D14` 原始义务身份、跨节点聚合、缺证/失配/反证 | CI-12、CA-03/06/08；L3/根独立验证、深层闭环 | 待确认 |
| P-05 | `L2-D18` OR 互斥多证据时的唯一有效选择/冲突/失效 | CI-02/03、CA-02/04/06；图闭合/L3 消费；不等同 C4 评分候选选择 | 待确认 |
| P-06 | `L0-D05` 活跃请求错版处理、既有事实的显式重绑定 | CI-05/09/14、CA-05；L0 恢复/恢复后复用 | 待确认 |
| P-07 | `L3-D06` 反证归因来源、自动责任分派、未归因根反证处置 | CI-06/12、CA-04/08；回流与责任守恒 | 待确认 |
| P-08 | `L3-D07` OR 贡献集合、真实依赖闭包与共享产物授权 | CI-05/12、CA-06；多分支组合/权限 | 待确认 |
| P-09 | `R-D06` 原子性裁决者、四项充分性/冲突裁决授权 | CI-02/08/13、CA-03/06；L1 直入/结构信任 | 待确认 |
| P-10 | `L1-D03` 撤回发起者/复核/授权及受影响版本恢复 | CI-02/03/09、CA-03/04/05；结构入口保持暂停 | 待确认 |
| P-11 | `NE:D-01` 隔离预览与正式训练 export scope/`positive_rows` 语义 | CI-07/13、CA-07；旧模板/隔离导出/消费者 | 待确认（只登记，不改 preview/consumer） |
| P-12 | `NE:D-13` 正式评估切分例外与冲突组恢复 | CI-07/13、CA-07/CA-10（CA-10 不在本轮）；C7 lineage/split 与正式训练前门 | 待确认（正式例外未启用） |

## 9. 定向验证、红线与工作区核对

### 9.1 定向测试（不冒充全量/独立验收）

| 测试文件/用例 | 常模 | `-O` 模 | 说明 |
|---|---|---|---|
| `tests/test_recursive_scoring.py::ScoringTests`（9 项） | 9/9 OK，263.171s，无 skipped | 9/9 OK，164.898s，无 skipped | 覆盖 C2 入口、C4 同状态多候选、反馈修订复验、UNKNOWN/all-null/预算/格式错误、R0–R3、R2 C7、根审核与反事实导出 |
| `tests/test_recursive_primitives.py::PrimitiveRuntimeTests`（3 项） | 3/3 OK，90.349s，无 skipped | 3/3 OK，94.427s，无 skipped | 覆盖检索/三值/曝光/提名/human promotion、L1 可选提名、离线 FIM 待审候选 |
| `tests/test_task_constructor.py::TaskConstructorTests`（11 项） | 11/11 OK，114.872s，无 skipped | 11/11 OK，108.565s，无 skipped | 覆盖 C7 五形态/父提交/恢复/泄漏/依赖/分布/C6 路由/Store 隔离/历史 60 行 |
| `tests/test_eval_feedback_4b.py::EvalFeedback4BTests`（11 项） | 11/11 OK，13.884s，无 skipped | 11/11 OK，10.447s，无 skipped | 覆盖 C4-SCORE-02 全 null→UNKNOWN、独立样本条件、UNKNOWN/未执行不标负 |
| `tests/test_recursive_runtime.py::RecursiveRuntimeTests.test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected`（1 项） | **FAILED (failures=1)，30.187s** | **FAILED (failures=1)，29.839s** | `AssertionError: 'UNKNOWN' != 'VERIFIED'`；原断言未改，按 P-01 保留失败，不计入通过测试数 |

- 本轮新增/修改测试：**0**；C3 未修改断言、未跳过、未放宽。既有工作区中 C4/C6/C7 已存在的测试改动不是 C3 改动。
- 本轮**未重跑** `test_recursive_production.py` 19 项全量（C2/C6 报告已有实现者双模记录，本轮用其代码/报告及 C4/C5/C7 同一 `ProductionRuntime` 探针交叉核对）；未运行全量常模/`-O`、未运行 D1/D2、未运行已过期的 `verify_release.py`。无代码修复，按工单只新增报告，故不把局部定向结果写成全量通过。
- 核到的 G-07/G-09 等虽可从代码局部补强，但涉及 C4/C5/C7 的验收字段、规则版本/责任归属或核心证据语义，不属于“无取舍的明确机械修复”；按只核对要求全部登记交 D1/D2/D4/D5，不擅自改生产路径。

### 9.2 红线、冻结与工作区

- `git diff --check`：退出 0。`HEAD=63f8357`。
- 冻结/边界路径相对 HEAD 差异为空：`behavior_proto/`、`schemas/`、`configs/`、`data_factory/scorer.py`、`data_factory/adapters/validator.py`、`data_factory/common/schema.py`（`git diff --name-only HEAD -- ...` 无输出）。BIR v0.2/BCS v0.1/Primitive v0.2、Validator、coverage、冻结排除表、核心准入机制改动 **0**。
- 工作区既有未提交收敛改动全部保留；C3 未改生产代码/测试/配置/设计真源、未读/打印 `.env` 或密钥、未执行真实教师 HTTP、未读写 `runs/` 原始内容（只读元数据/摘要聚合）、未 `git add -A`、未 `git add`、未 `commit`、未 `push`。本单只新增本报告文件，未触碰工作区已有其他未提交/未跟踪文件。
- 所有交付/诊断记录保持 `training_eligible=false`、`production_enabled=false`、`formal_export=false`（旧入口 `formal_export_allowed=false`）；正式生产/正式导出/真实训练仍关闭；零真实教师调用、零真实 AI Review、零真实 FIM 触发、零真实新样本。

### 9.3 对 BIR/BCS 机制的改动

**无。** 本轮只新增本报告；未改 `behavior_proto/`、`schemas/`、BIR v0.2、BCS v0.1、Primitive v0.2、Validator、coverage 口径、冻结排除表或正式准入机制；`training_eligible=false`、`production_enabled=false`、`formal_export=false` 不变。

## 10. 完成计数（与正文逐项对应）

| 指标 | 结果 | 正文对应 |
|---|---:|---|
| C1 旧入口分母 | **26** | §1 表 26 行 |
| 旧入口处置：显式固定模板隔离 / 历史研究夹具参考隔离保留 / 独立管线保留 / 组件复用旧入口隔离 / 新入口扩展隔离导出 | **2 / 17 / 4 / 2 / 1**（合计 26） | §1 末计数；仅 **2/26** 新增统一 `fixed_template_control` |
| C1 能力分母 | **13** | §2.2 表 13 行 |
| ├ 已接通（开发/离线证据；真实执行 0） | **6** | #1、#2、#3、#5、#9、#12 |
| ├ 部分接通（缺具体段） | **6** | #4、#6、#7、#8、#10、#11 |
| ├ 未接通（整项能力丢失） | **0** | §2.1 / §8.1 |
| ├ 隔离保留（显式） | **1** | #13 |
| └ 待用户裁决（能力整项判定） | **0** | 跨阶段待决 12 项另列，不混入能力计数 |
| C1 迁移建议分母（复用 / 适配 / 隔离保留） | **1 / 9 / 3**（=13） | §2.3 全部回勾；适配中已接通 5、部分 4；隔离保留中部分 2、显式隔离 1 |
| C1-SCORE-01..04（C4 处置 / C3 复核） | **4/4 已由 C4 处置**；C3 复核：02/04 通过，03 实现通过但对账残差 G-07，01 分类残差 G-11 | §3.1 |
| C1-PRIM-01..05（C5 处置 / C3 复核） | **5/5 已由 C5 给出离线实现与结论**；正式 FIM/AI Review/G4/安装仍 0 | §4.2–4.4 |
| 整项丢失项 | **0** | §8.1 |
| 局部迁移缺口（对应部分接通） | **6** | G-01..G-06（§8.1） |
| 跨阶段新增审计/对账/证据缺口 | **6** | G-07..G-12（§8.2） |
| 待用户裁决项 | **12** | P-01..P-12（§8.4：C2 根回执 1 + A 阶段 11） |
| C6 历史目标回填 | **60/60**；五标量维各 60 UNKNOWN；难度四槽各 60 UNKNOWN（展开 540 个标量 UNKNOWN）；整函数体 48、多关联 12、其余 0、空格 20/25 | §5.1 |
| C7 历史复评 | **60/60 `PRESERVED_TARGET`**；每行 actual_shape/split UNKNOWN；缺失四件套；rules 60/60；实际五语言×五形态 25/25 格为空、真实构造 0 | §5.1 |
| C7 离线分布 | 5 个唯一构造（主形态五类各 1；跨模块 2、历史回退 1 与跨模块重叠）；真实批次 0；离线回退软目标偏差 −0.20、Python 跨模块 +0.20，Rust 零分母偏差 UNKNOWN | C7 报告/只读核对；无生产权重 |
| 真实教师调用 / 真实新样本 / 真实 AI Review / 真实 FIM 触发 | **0 / 0 / 0 / 0** | §4、§9 |
| 定向双模通过（不含 f03） | 常模 **34/34**、`-O` **34/34**（C4 9 + C5 3 + C7 11 + 旧 eval_feedback 11） | §9.1 |
| 既有 f03 反证 | 常模 **1 FAIL**、`-O` **1 FAIL**（`UNKNOWN != VERIFIED`） | §6、§9.1 |
| 正式生产 / 正式导出 / 训练资格 | **false / false / false** | §9.2 |

## 11. 总结

C1 的 26 个旧入口没有整体搬进新 Runtime：2 个固定模板入口显式隔离、17 个研究/夹具/参考入口保留、4 个独立数据管线保留、2 个组件被复用但旧入口隔离、1 个导出器扩展为隔离导出；13 项能力中 6 项有开发路径证据、6 项有明确缺段、0 项整项丢失、1 项显式隔离。C4/C5/C6/C7 的局部实现与隔离边界值得保留，但旧 trial7 异常映射、C4 CHOICE/R3 对账、C5 FIM 许可与双引用导出、C7 规则入口强制、24 个旧模板入口隔离及 C2 深层根回执仍是 D1/D2/D4/D5 的明确输入；在 12 项用户待裁决、真实教师 0、f03 反证和正式门禁关闭未改变前，不宣称迁移完成或核心验收通过。
