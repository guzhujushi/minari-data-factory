# C4 多候选与 Quality / Alignment 评分接线恢复

## 结论

C4 接入 C2 守卫式递归入口。Runtime 按同一节点、工单、图版本和可见投影采样，独立局检后用独立的 Quality 与 Alignment 教师调用形成软评分。低分可在预算内触发替代采样或带证据的再生成，候选仍经原有提交与验证链发布。评分和配对素材可按视图隔离导出。经 C7 独立审核的 R2 合成需求在解题前冻结并绑定 C6 六维观察，需求构造轨迹只进来源审计。当前证据来自离线开发探针，真实教师执行和正式产出未证实。

## 旧机制逐项核查

| 机制 | 原路径与执行证据 | C4 结论及证据 |
|---|---|---|
| 教师多维评分 | C1 §3.1.1 记录 trial7_runner._run_scoring_feedback 调 SchoolSoftAssessor、eval_feedback_4b.evaluate，trial7 补验记录 12 条「SCORED」。C2 #7 原挂点「scoring_event_refs」为空。 | 已接通开发路径。recursive_scoring.run/evaluate 经 RecursiveRuntime._call → ProductionRuntime._decide → 守卫式 Client。test_same_state_revises_and_reverifies_with_separate_labels 核对「C4_SCORE」及实际 HTTP。 |
| Quality / Alignment 独立评价 | eval_feedback_4b._evaluation_record 已保留两个聚合视图，trial7_runner._validate_scoring_response 要求同一响应的「quality」与「alignment」。C1 §3.1.1 所列 12 条是旧合并评分。 | 局部双视图已接通开发路径。DIMENSIONS 分别定义「reasoning/code_quality/complexity」与「contract/constraints/boundary」，独立调用、独立 Schema、独立「label_invocation_id」。scoring_material.record_root_review 保存根用户需求审核，绑定仍有效的发布产物，隔离导出单独收录「root_requirements」。真实终审未证实。 |
| 低分反馈、再生成与复验 | 旧 eval_feedback_4b.revise_offline 是 4b 专用离线入口。旧 trial7_supplement 两个反馈子候选独立验证均为 UNKNOWN，无偏好配对。 | 已接通受支持的局部动作。run 保存「C4_FEEDBACK」、新调用、父候选和「C4_REVERIFIED」。修订至少一项改善且两视图均不退化，所选产物仍由 _reason 或 _implement 提交复验。 |
| 同状态多候选、选择与曝光 | StatelessRoleInvoker.invoke 的旧「mode='best_of_n'」取首结构合法。C2 #6 只收一个响应 choice。 | 已接通开发路径。独立调用使用同一「request_ref」、不同「invocation_id」，替代采样温度来自策略。choose 对独立通过且评级齐全的同类候选按 Alignment、Quality 排序，评级缺证时使用独立通过证据。模型首选缺口、再拆分、停止等动作沿原路径执行。「C4_EXPOSURE.negative_sample=false」，未选中保留原始请求、响应、适配、局检和评分。 |

### C1-SCORE-01 至 04

| 编号 | 处置与可复核证据 |
|---|---|
| C1-SCORE-01 | 新入口结案。ProductionRuntime._decide 和 recursive_scoring.error_kind 区分「PROTOCOL_SCHEMA」「CONFIGURATION_BLOCKED」「INFRASTRUCTURE」「BUDGET_EXHAUSTED」，失败评分为「UNKNOWN」，独立检查给出业务结果。旧 trial7_runner._run_independent_roles 汇总使用「FAILED」的历史口径交 C3 对照。 |
| C1-SCORE-02 | 结案。eval_feedback_4b.evaluate 全空评级为「UNKNOWN」，_sample 的 recovery 分支要求双方各至少有一项数值评级，并沿用独立 PASS/FAIL。C4 两视图各自记录「NO_OBSERVABLE_RATINGS」。 |
| C1-SCORE-03 | 结案。recursive_scoring.choose 是 Runtime 明示的确定性决策，持久化「C4_CHOICE.basis」。初始动作由模型给出。「C4_SELECTED」和独立复验状态分别记账。 |
| C1-SCORE-04 | 结案。ranked 只接受独立验证「PASS」的候选。独立 UNKNOWN 的软分仅保全审计，导出「label_status=UNKNOWN」，不进入偏好和评分反馈优化。 |

## 实现、持久化和导出

- recursive_runtime.py 中的 _call 与 recursive_production.py 中的 TeacherCall、_local_candidate 复用 C2 的模型、HTTP、时间、节点/任务预算和调用原件。ScoringPolicy 显式配置候选上限、修订上限、低分阈值和采样温度。无策略时沿用现行调用行为。评分使用 Python、TypeScript 或通用语言约束及 1–5 锚点。工具观测存为证据。
- l2_reasoner.py 中的 check_alternative 复用 _validate_local_output 和 _run_local_checks，覆盖局部绑定、计划和行为。行为候选保留是否请求实现的原决策。L3 先取得原授权工单，替代候选在同一授权范围做独立检查。切换到选中候选仍由 claim_implementation 检查授权和版本，并由 submit_implementation 复验。C2 的 L3 适配器及 C7 的端到端探针受原离线门禁约束。
- requirement_origin.py 中的 RECORD、checked、freeze 保留 R0 显式、R1 确定性派生、R2 审核通过的 AI 需求、R3 假设。R2「recover_author_intent」须另有作者证据，「synthetic_task」独立标记和统计。独立审核绑定需求版本和来源，逐项记录答题泄漏、约束覆盖、明确性和可解决性。TaskConstructor.construct/start_offline 的独立审阅可查原实现，并经 _guard 扫描已遮蔽片段。求解侧仅收许可的公开需求和已遮蔽工件。C7 审核者的判断和测试回执分别保留。旧 C7 离线控制可无 C4 审核运行。启用 C4 时强制要求冻结来源。
- incompleteness.routing_record 对照「requirement_record_ref」、Semantic 的「requirement_origin.record_ref」、同一任务、需求文本摘要及冻结时的六维观察。六维评估照常保留 UNKNOWN。根 L1 使用原公开需求，直接进入根 L2 的工单附带「frozen_requirements」，子节点继续用获准的父义务和本地契约投影。requirement_origin.reassess 从新证据生成新评估，可选「previous_ref」链接旧版。实测难度要求有实际尝试的记录，评分原件不能单独作为测量。
- recursive_scoring.reconcile 对照「C4_BATCH/CANDIDATE/SCORE/CHOICE/FEEDBACK/REVERIFIED/EXPOSURE/SELECTED」、调用原件和局检证据。node_export.export_recursive_scoring 按指定视图读回，记录 R0–R3、活动版本、候选曝光、评分出处、缺证原因和提交复验引用。scoring_material.checked_pair 要求 Alignment 改需求并固定代码，Quality 固定需求且具备成对独立通过及等价证据。配对和根审核均处于隔离范围，「training_eligible=false」「production_enabled=false」「formal_export=false」。

## 对 BIR/BCS 机制的改动

C4 对冻结 BIR、BCS、Primitive、Validator、映射覆盖口径的改动为 0。L2 的候选试验与正常提交共用 _validate_frozen_behavior，L3 保留 _check_behavior 和原权限校验。C4 把评分、偏好与构造轨迹留在运行和隔离导出记录。对照范围为 behavior_proto/、schemas/、configs/ 与 data_factory/scorer.py，另核查本单改动文件未出现试点函数名。全量冻结套件依工单未执行。

## CI/CA 证据与未验证范围

| 编号 | 本单证据与未证实范围 |
|---|---|
| CI-02、CI-03 / CA-02、CA-03 | ProductionRuntime._local_candidate 在模型选完动作后才启用评分，支持「bind」「plan」「behavior」「implement」的局部候选。拓扑和分解决策留给原入口。自主拓扑的完整对照及深层根闭合仍未证实。 |
| CI-04、CI-06、CI-10 / CA-01、CA-04、CA-05 | C4_CONDITION 区分可追加、低分不足、候选上限。C4_ATTEMPT_STOPPED 区分实际预算停止和协议问题。低分探针出现独立采样、父反馈、归档、局检和提交复验。缺证探针保留 UNKNOWN。真实负载与独立调度复核未证实。 |
| CI-05、CI-09、CI-14 / CA-05、CA-08 | _project_teacher 延续来源权限。reconcile 绑定「node_version」「graph_revision」「work_item_id」「candidate_group」和原始请求，反馈只携带候选与公开评分。独立 oracle、私有轨迹及完整跨进程中断覆盖未证实。 |
| CI-07、CI-13 / CA-07、CA-08 | export_recursive_scoring 隔离读回独立标签来源、R0–R3、根审核及双类配对，全部禁训。真实配对质量、跨语言、消费者准入及学生训练未证实。 |
| CI-08、CI-12 / CA-06 | _check_behavior 与 submit_implementation 沿原独立验证。R2 审核和同一产物局检分记，UNKNOWN 对照阻止发布。C2 根回执的版本责任和真实 FIM 验收待后续。 |
| CA-09 | 本单六个变异属于实现者开发证据。独立审查由审查者使用其留出、oracle 和反例另行签发。 |

## 测试改动清单

- 新增 tests/test_recursive_scoring.py 的 ScoringTests，覆盖 C2/C6/C7 入口、L2/L3 局部评分、独立评分调用、低分反馈复验、UNKNOWN 与预算、异常评分、冻结需求、R3、配对和根审核。
- tests/test_recursive_production.py 的 test_c6_five_shapes_run_guarded_routing 改用正式形状的 R1 冻结引用与独立需求审核，保留原有路径、对账和调用次数断言。
- tests/test_eval_feedback_4b.py 的 test_dimensions_and_separate_aggregates 增加全空评级的「UNKNOWN」断言。本单没有删除、跳过或放宽测试断言。按工单采用相关测试的常模与 -O 模，全量套件和 D1/D2 不属于本单验收。未使用已过期 verify_release.py。

## 转交与待裁决

- C5 接续保留的「retrieval_evidence_ref」「nomination_event_refs」。C1-PRIM-01 至 05 和授权/准入原门禁按 C5 工单处理。
- C3 对照旧 trial7 的异常汇总与 C4 的分类，扩量沿 C6 六维与 C7 来源/遮蔽/独立复核规则，按来源级别及合成范围独立统计。复杂反事实生成策略与 Quality/Alignment 评分网络训练可另立项。教师调用与评分素材目前均为开发证据。
- A 阶段待定 11 条为 RR:D-03、R-D03、L3-D14、L2-D18、L0-D05、L3-D06、L3-D07、R-D06、L1-D03、NE:D-01、NE:D-13。登记保留原状态。
- C2 局部再拆分后的现行根回执责任保留待裁决，深层根闭合为 UNKNOWN，既有 f03 失败。C1 其他边界沿各自原工单处理，没有由 C4 批准或开放 FIM、Primitive 准入及正式训练导出。

## C4 定向变异

每项修改独立临时副本，正常入口或导出断言判红后恢复文件。逐字节对照注入前、恢复后及工作区，6/6 一致。UNKNOWN 变异首轮由导出多出一行触发解包错误，补上对持久候选状态的直接断言后复跑，明确报出「['FAIL', 'FAIL'] != ['UNKNOWN']」。

| 变异 | 注入位置 | 结果 |
|---|---|---|
| 未选中标成负样本 | node_export.py 的 export_recursive_scoring 把未选中行的「negative_sample」改成 true | test_same_state_revises_and_reverifies_with_separate_labels 检出「True is not false」。 |
| UNKNOWN 标成失败 | recursive_scoring.py 的 verification 把 UNKNOWN 纳入 FAIL | test_unknown_is_preserved_and_scores_cannot_release_candidate 检出原 UNKNOWN 被标 FAIL，且错误地触发附加采样。 |
| 评分替代独立验证 | recursive_runtime.py 的 _implement 和 _verify_checks 模拟经评分后跳过独立验证 | 同一 UNKNOWN 探针检出「VERIFIED != UNKNOWN」。 |
| 解题后改写需求 | recursive_runtime.py 的 _start 在重复身份冲突时覆盖输入和路由 | test_frozen_requirement_cannot_be_replaced_after_solving 检出写入没有报错。 |
| R2 泄漏实现路径 | requirement_origin.py 的 checked 忽略独立答题泄漏审查的 FAIL | test_r2_review_rejects_implementation_leak 检出错误冻结。 |
| R3 冒充可靠标签 | node_export.py 的 export_recursive_scoring 跳过 R3 辅助标记 | test_r3_assumption_has_no_reliable_alignment_label 检出「EVIDENCE_BACKED != AUXILIARY」。 |

恢复文件 SHA-256 前 12 位为 node_export.py「129fdbf49ce5」、recursive_scoring.py「2bc69e47cf55」、recursive_runtime.py「09b0534ce412」、requirement_origin.py「15aec3c83123」。

## 完成计数

| 指标 | 计数与范围 |
|---|---|
| 旧评分及多候选机制 | 四类均接入离线开发路径。真实调用证据为 0。 |
| C1-SCORE-01..04 | 新入口 4/4 给出处置结论。另有旧试跑异常汇总口径 1 项转交 C3。 |
| 主探针 | 同状态候选 2、带反馈修订 1、候选总数 3。评分调用 6（Quality 3、Alignment 3），初选 1、反馈 1、修订复验 1、最终选择 1，独立局检总调用 4。两个未选中候选均完整保留且负样本标记为 false。主探针 HTTP 替身调用总计 9。 |
| 条件计算对照 | 1 个独立 UNKNOWN 候选保留软分和 UNKNOWN 标签，未发布。1 个受预算限制的任务耗尽评分预算，保留全空评级 UNKNOWN 及未发出的另一项评分。1 个格式不合法的评分响应保留原件并记 PROTOCOL_SCHEMA。 |
| 主探针独立导出 | Quality 4 行（局部评分 3、反事实 1），Alignment 5 行（局部评分 3、反事实 1、根需求审核 1）。L2 根交接探针单独核对冻结用户需求进入求解及 Alignment 评分投影。 |
| 冻结 R0–R3 与反事实 | 四级对照各 1，C7 端到端另有 R2 合成来源 1，R3 辅助标签另有 1 个守卫反例。重评估 1 条，旧版可读。反事实配对 2（固定需求的 Quality 1、固定代码的 Alignment 1）。真实配对、真实新样本、真实教师调用各 0。 |
| 六项变异 | 6/6 最终以断言判红，6/6 逐字节恢复。 |
| 冻结与工作区 | 冻结路径静态差异 0，git diff --check 通过，main 的 HEAD 为 63f8357。既有工作区改动保留，本单无暂存、提交或推送。 |
| 转交及待决 | C5 保留两个接线点和 C1 五项 Primitive 边界。C3 继承旧试跑异常对照、C6/C7 扩量规则和真实试跑门禁。A 阶段 11 项、C2 根回执责任 1 项继续待决。 |
