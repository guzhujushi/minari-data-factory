# A2 角色接口与 Schema 边界定稿

2027-01-01 · 基线 `de5c4d7`

A1 归入 A2 的 23 条均已审阅，20 条定稿，3 条核心语义变更待确认。定稿用于后续实现和独立验收。候选接口仍处于设计阶段，`training_eligible=false`，正式生产和导出关闭。

## 23 条结案表

落点中的 **角色**指 `docs/research/CORE02_ROLE_CONTRACT.md`，**职责**指 `docs/research/SCHEMA_RESPONSIBILITY.md`。R 表示 Runtime 确定性机制，C 表示 Schema 分支条件。行中 CI/CA 指受影响的不变量和验收门槛。

| A1 编号 | 决定及关联 CI/CA | 落点（文件与章节） | 机制落实 | 状态 |
|---|---|---|---|---|
| RR:D-01 | 结构化 bundle 才进入冻结语义验证。CI-08、CA-06 | 角色「L2 局部决策」 | C：递归 behavior 仅对象，旧文本单独解码 | 已定稿 |
| RR:D-03 | 建议首轮按当前节点投影已校验事实，涉及 L2 可见范围。CI-05、CA-05 | 角色「L2 初始事实（待确认）」 | R：建议 Runtime 依据可信来源和绑定确认可用性 | 待确认 |
| RR:D-09 | 模型选观测引用，Runtime 回注唯一可信原值，冲突保留缺口。CI-05/13、CA-05/08 | 角色「L0 本地工具」，职责「L0 事实信封」 | R+C：仅有观察的分支可选引用，Runtime 验证来源和相等性 | 已定稿 |
| RR:D-13 | 简写只委派模型明确提出的一项局部责任，继承当前契约并走图门禁。CI-02/03、CA-03 | 角色「L2 局部提案」 | R：机械生成别名、端口、义务映射和检查记录 | 已定稿 |
| R-D01 | 分开历史文本和当前结构化行为的解码及关闭资格。CI-08、CA-06 | 角色「L2 局部决策」，职责「跨角色的 Runtime 字段与兼容策略」 | C：按入口版本及模式选 Schema | 已定稿 |
| R-D02 | L2 七动作，L3 仅 implement 可带 notes。CI-08、CA-06 | 角色「L2 局部决策」「L3 局部实现」 | C：两角色均用闭合互斥动作分支 | 已定稿 |
| R-D03 | 建议多义务歧义由模型明确选择，派生字段交给 Runtime。CI-02/08、CA-03 | 角色「L1 继承依赖（待确认）」，职责「L1 · 需求与初始拆解」 | C：建议按普通继承、唯一依赖、歧义依赖选择字段分支 | 待确认 |
| R-D07 | 明列 L2 元字段的动作适用性。CI-08、CA-05/06 | 角色「L2 局部决策」 | C：逐动作限制 uses、primitives、scope、implement | 已定稿 |
| R-D08 | 区分 requested_fact、observation_ref、fact_value，来源单独绑定。CI-05/13、CA-05/08 | 角色「L0 本地工具」，职责「L0 事实信封」 | R+C：分支形状、冲突和比较失败均可判定 | 已定稿 |
| R-D09 | 适配器做结构校验和机械转换，Runtime 对跨记录规则及资格做门禁。CI-09/13、CA-06/08 | 职责「跨角色的 Runtime 字段与兼容策略」 | R：明确投影、适配、图与证据门禁及联测点 | 已定稿 |
| R-D10 | 定义闭合 L0 输入和可见工具、查询状态。CI-05、CA-05/08 | 角色「L0 本地工具」 | C：按 lookup_status 约束 observation，tools 按候选存在条件投影 | 已定稿 |
| R-D13 | 请求事实名、选择引用与事实原值使用三个名称。CI-05、CA-05/08 | 角色「L0 本地工具」，职责「L0 事实信封」 | C：请求、选择和可信值分别按角色及记录 Schema 校验 | 已定稿 |
| L1-D04 | 角色 wire 先经适配，submit 只收旧内部契约。CI-02/08、CA-03/06 | 职责「L1 · 需求与初始拆解」 | R+C：显式版本路由，旧必填对象由 Runtime 派生 | 已定稿 |
| L2-D01 | typed_hole 是递归局部未决动作，保留冻结工件的合法性门禁。CI-08、CA-06 | 角色「L2 局部决策」 | C：模式选分支，必填原因，禁止关闭字段 | 已定稿 |
| L2-D02 | 文本仅 legacy，结构化候选在递归入口经冻结验证。CI-08、CA-06 | 角色「L2 局部决策」 | C：按版本与模式限制类型，验证成功另取证据 | 已定稿 |
| L2-D04 | 定义 local_results 容器、排序、去重、图版本绑定和字段映射。CI-03/05、CA-04/08 | 职责「L2 · 单节点局部推理」 | C：递归投影要求 local_results，旧投影禁用新字段 | 已定稿 |
| L2-D05 | parts 复用 L1 部件 Schema，分开显式、简写与契约变更分支。CI-02/03、CA-03/06 | 角色「L2 局部提案」，职责「L2 · 单节点局部推理」 | C：部分契约及分支层拒绝非法组合，接纳再走 Runtime | 已定稿 |
| L2-D14 | 有输出端口时通过 bind 交齐产物，behavior 可先验证。CI-03/08、CA-04/06 | 角色「L2 局部决策」 | C：按投影端口集合定 bind Schema，Runtime 复核独立验收 | 已定稿 |
| L0-D03 | 定义阶段、outcome、字段规则及后续动作资格。CI-05/09、CA-05/08 | 职责「L0 调查步骤」 | R+C：Runtime 记录实际结果，按阶段和 outcome 判必填、禁用 | 已定稿 |
| L0-D10 | 用闭合信封和观测引用白名单约束回包。CI-05/13、CA-05/08 | 职责「L0 事实信封」 | R：以可信原值重建，递归拒绝非契约包装及越权数据 | 已定稿 |
| L3-D04 | 定义可信组合输入、版本默认、重复条目和扩展输入的形状。CI-09/12/13、CA-05/06 | 职责「L3 组合工单」 | C：版本、整体验证及扩展字段按分支校验 | 已定稿 |
| L3-D14 | 建议按可信根义务 ID 聚合覆盖，缺证、失配和反证分别表达。CI-12、CA-03/06/08 | 职责「L3 原始义务（待确认）」 | R+C：建议派生完整义务清单，按映射与证据分支决定字段 | 待确认 |
| L3-D17 | 根未闭合返回 UNKNOWN 和部分结果，定义两个节点集合。CI-12、CA-01/06 | 职责「L3 部分结果」 | R+C：按根门禁生成分支，限制部分结果与业务状态 | 已定稿 |

## 待用户/GPT 确认清单

以下三项沿用现行 CI/CA。获准时应记录用户明确批准的条款、范围和版本，再进入 B 阶段及独立复验。批准前保留旧记录和原判定，相关路径依原门禁暂停。

| 原问题、现有规则及未验证项 | 可选定法与影响 | 推荐 |
|---|---|---|
| **RR:D-03**。CI-05 要求“局部投影仅给当前责任节点及必要祖先义务、可信就绪依赖、合法可见上下文”，CA-05/T5 要求“事实现成时不造缺口”。既有 L2 初始通道只有契约与依赖等投影，首轮事实可见性和合法兄弟推进尚未独立验证。 | **A** 在递归首轮提供版本绑定的 `initial_facts`，Runtime 建立可用性和同键去重，可直接验证 T5，新增首轮可见字段，须单独复核来源隔离。**B** 继续用已声明输入端口和合法工件依赖承载事实，仅强化其中已就绪事实的识别。投影边界维持原样；没有端口的本地上下文仍走既有入口，T5 探针须明确走哪一类输入。 | **A**。可独立控制同一局部契约下事实是否可用，以判别真实状态响应。恢复条件是独立权限快照、跨版本和未授权来源的反例均通过；旧轨迹按原可见字段重放。 |
| **R-D03**。CI-02 将“义务归属及依赖”交给模型，CA-03 要求“原始响应、允许的机械转换”可追溯。现有 `inherits` 只表达端口，多个 duty/check 下直接取首项的语义证据不足。 | **A** 唯一覆盖由 Runtime 派生，多义务时条件要求显式 `duty/purpose`；歧义选择有原始证据，目标 wire 增加条件分支。**B** 只允许机械继承原上游边语义，无法唯一落到当前局部义务时拒绝继承，要求另提交显式连线或复核提案；保留简单字段，合法多覆盖提案可能需要重提。 | **A**。把确定性派生留在 Runtime，同时保有模型表达真实责任的能力。恢复条件是独立复核唯一、多覆盖、零覆盖及义务换序的反例；旧轨迹不得补写模型选择。 |
| **L3-D14**。CI-12 要求“目标、证据、责任、产物四项守恒”，P0 §2.1 要求“原始义务核对”。当前支持文本首个匹配及空集合，缺少原始身份与跨节点覆盖的独立证据。 | **A** 由可信根快照生成 ID 清单，沿责任连线和原 AND/OR 聚合，按反证与缺证区分 FAIL 和 UNKNOWN；须对齐原始义务版本与证据来源。**B** 保留受控旧标识/文本作为迁移输入，要求独立签核的显式映射后再聚合；能利用有映射证据的历史记录，迁移成本高，无签核的旧记录保持缺证。 | **A** 作为目标 wire。它允许重名或改写文本且能核查各责任节点。恢复条件是同名异义务、多节点 AND/OR、真空集和漏映射均经独立验收；既有历史结果留存原判定。 |

## 与 A3–A6 的边界交接

| 接续工单 | A2 接口面 | 语义接续的 A1 编号 |
|---|---|---|
| A3 状态语义 | `R-D02`、`L2-D01`、`L2-D14` 的动作与关闭资格，`L0-D03` 的结果记录和后续动作资格，`L3-D04`、`L3-D17` 的组成输入与 UNKNOWN 部分结果。 | `RR:D-04`、`L2-D03`、`L2-D06` 接续停止与关闭的状态政策。 `L0-D02`、`L0-D04`、`L0-D12` 接续实际调查的提前结算、异常和次数。 `L3-D02`、`L3-D12` 接续组合状态优先级、幂等与版本漂移。 |
| A4 证据权限 | `RR:D-09`、`R-D08`、`R-D10`、`R-D13`、`L0-D03`、`L0-D10` 的受信观察、动作和来源信封，`R-D09`、`L3-D04` 的接纳门禁；`RR:D-03` 的新可见通道待确认。 | `RR:D-10`、`RR:D-11`、`RR:D-17`、`R-D06`、`L0-D01`、`L0-D08`、`L0-D11`、`L0-D17`、`L3-D03`、`L3-D13`、`L3-D18` 接续权限矩阵、事实来源、工件物化及验证。 |
| A5 分解修订 | `RR:D-13`、`R-D09`、`L1-D04`、`L2-D05` 的分支、机械展开和接纳接口；`R-D03` 和 `L3-D14` 的责任选择和原始义务核对待确认。 | `R-D04`、`R-D05`、`L1-D02`、`L1-D03`、`L1-D08`、`L1-D10`、`L1-D14` 接续 OR、原子性、结构提案与修订政策。 |
| A6 训练数据 | `L1-D04` 的角色 wire 版本、`L2-D04` 的可见输入、`L0-D03` 的调查记录和 `L3-D17` 的部分结果可供后续对账。 | `NE:D-01`、`NE:D-02`、`NE:D-04`、`NE:D-05`、`NE:D-09`、`NE:D-11`、`NE:D-12` 接续行 Schema、版本、反馈、状态标签和消费资格，按 CA-07/08 独立验收。 |

## 逐项证据与 B 阶段落点

下表按共享证据合并行，保留 A1 原编号。引号内为基线代码中的短片段，按符号定位。B 阶段列只登记待对照的现实现入口；待确认项在批准前保持待确认。

| A1 编号 | 现场证据（文件、符号与原文） | B 阶段落点 |
|---|---|---|
| RR:D-01、R-D01、L2-D02 | `data_factory/role_schema.py::_L2_ACTIONS` 的 `"type": ["object", "string"]`；`data_factory/recursive_runtime.py::RecursiveRuntime._check_behavior` 写明 `"behavior requires a structured BIR/BCS bundle"`。 | B1 · `role_schema.L2_OUTPUT`、`l2_reasoner._validate_output`、`RecursiveRuntime._check_behavior` |
| RR:D-03 | `data_factory/role_schema.py::l2_input` 读取 `projection["feedback"]`，仅条件透传 `"local_results"`；`CORE_ACCEPTANCE.md::T5` 要求“事实现成时不造缺口”。 | 待确认 · `role_schema.l2_input`、`L2Reasoner._projection` |
| RR:D-09、R-D08、R-D13 | `data_factory/role_schema.py::l0_answer` 以 `canonical(response["fact"])` 比对可信值；`data_factory/recursive_runtime.py::ProjectArtifacts.lookup` 遇到 `"conflicting project artifact facts"` 抛错。 | B1/B3 · `role_schema.L0_OUTPUT/l0_answer`、`ProjectArtifacts.lookup`、`RecursiveRuntime._recover` |
| RR:D-13、L2-D05 | `data_factory/recursive_runtime.py::RecursiveRuntime._local_split` 用 `parts = {"local": {` 展开简写；`data_factory/role_schema.py::_L2_PROPOSAL` 将 `parts=_named(_L1_CHILD, 1)` 放在同一分支；`data_factory/l2_reasoner.py::_validate_output` 的 `"contract_change", "parts"` 为允许字段。 | B1 · `role_schema._L2_PROPOSAL`、`L2Reasoner.submit`、`RecursiveRuntime._local_split`、`L1Decomposer.apply_local` |
| R-D02、L2-D01 | `data_factory/role_schema.py::_L2_ACTIONS` 有 `"typed_hole": ("typed_hole", TEXT)`，`L3_OUTPUT` 有 `_object({"implement": TEXT}, notes=TEXT)`；`data_factory/l2_reasoner.py::L2Reasoner._admit` 有 `"typed holes require a recursive runtime"`。 | B1 · `role_schema.L2_OUTPUT/L3_OUTPUT`、`L2Reasoner._admit`。L3 notes 分支与定稿一致。 |
| R-D03 | `data_factory/role_schema.py::decomposition_proposal` 以 `duty, check = witnessed[0]` 选首项，写入 `"Consume the declared inherited input."`。 | 待确认 · `role_schema._L1_CHILD/decomposition_proposal` |
| R-D07 | `data_factory/role_schema.py::L2_OUTPUT` 所有动作共用 `uses=_array(TEXT, unique=True), primitives=_array(TEXT, unique=True)` 与 `scope=_SCOPE`。 | B1 · `role_schema.L2_OUTPUT/l2_output` |
| R-D09、L1-D04 | `data_factory/role_schema.py::decomposition_proposal` 返回 `"children": children`；`data_factory/l1_decomposer.py::_fields` 用 `value.keys() != set(names)` 检查旧形状，`CHILD_FIELDS` 列有 `"node_id", "goal", "scope"`。 | B1 · `role_schema.l1_proposal/decomposition_proposal/l2_output`、`L1Decomposer.submit/apply_local`、`L2Reasoner.submit` |
| R-D10 | `data_factory/role_schema.py::l0_input` 返回 `"question": request["description"], "fact": request["requested_fact"]` 与 `"observation": observation`。 | B1 · `role_schema.l0_input`、`RecursiveRuntime._recover` |
| L2-D04 | `data_factory/l2_reasoner.py::L2Reasoner._projection` 用 `dict(graph.evidence_for(child).outputs)` 构建子结果，旧义务键为 `"ancestor_obligations"`；`data_factory/role_schema.py::l2_input` 改为 `"applicable_obligations"`。 | B1 · `L2Reasoner._projection`、`role_schema.l2_input` |
| L2-D14 | `data_factory/l2_reasoner.py::L2Reasoner._admit` 写明 `"closure requires all declared output bindings"`；`data_factory/role_schema.py::l2_output` 比较 `value.keys() != ports.keys()`。 | B1 · `role_schema.L2_OUTPUT/l2_output`、`L2Reasoner._admit`、`RecursiveRuntime._implement` |
| L0-D03 | `data_factory/l0_recovery.py::_TOOL_OUTCOMES` 列 `("completed", "unavailable", "denied", "error")`；`L0Recovery._prepare_step` 写明 `"found project artifact lookup requires artifact_refs"`。 | B1/B2 · `L0Recovery._prepare_step/record_authorized_tool_result`、`RecursiveRuntime._recover` |
| L0-D10 | `data_factory/l0_recovery.py::_normalise_facts` 调用 `_check_factual_keys(value)`；`_check_factual_keys` 在嵌套字段检查 `_is_forbidden_key(key)`。 | B1/B3 · `role_schema.l0_answer`、`L0Recovery.respond`、`_normalise_facts/_normalise_source_metadata` |
| L3-D04 | `data_factory/l3_composition.py::_normalize_global_verification` 要求 `"global_verification.passed must be explicit true or false"`；`L3Composition.create_composition_order` 允许 `extra_inputs` 为任意 `Mapping`。 | B1/B3 · `_normalize_artifact/_normalize_global_verification`、`L3Composition.create_composition_order/_create_order_in_tx` |
| L3-D14 | `data_factory/l3_composition.py::L3Composition._create_order_in_tx` 使用 `elif record["requirement"] == item["requirement"]:`，匹配后 `break`；`_normalize_original_obligations` 对 `None` 返回 `[]`。 | 待确认 · `_normalize_original_obligations`、`L3Composition._create_order_in_tx` |
| L3-D17 | `data_factory/l3_composition.py::L3Composition._create_order_in_tx` 根未闭合时写入 `overall_status = "UNKNOWN"`，并按 `result["legal_terminal"]` 生成部分结果节点。 | B1/B2 · `L3Composition._create_order_in_tx` |

证据索引为 [A1 分诊矩阵](DESIGN_TRIAGE_MATRIX_20270101.md) 与 [TEST_AUDIT 总报告](TEST_AUDIT_SUMMARY_20261231.md)。编号原文见 [Runtime §6](TEST_AUDIT_recursive_runtime_20261231.md)、[角色 Schema §6](TEST_AUDIT_role_schema_20261231.md)、[L1 §6](TEST_AUDIT_l1_decomposer_20261231.md)、[L2 §6](TEST_AUDIT_l2_reasoner_20261231.md)、[L0 §6](TEST_AUDIT_l0_recovery_20261231.md)、[L3 §5](TEST_AUDIT_l3_composition_20261231.md)；[导出审计](TEST_AUDIT_node_export_20261231.md)用于 A6 交接。

## 验收范围

本次验收限于文档契约和编号对账。上述 CI/CA 的实现符合性、实际调用快照、独立检查及四路对账均未复验，继续为未证实。冻结 BIR/BCS/Primitive 及 coverage 口径无改动。零真实教师调用，未运行测试套件，未提交、暂存或推送。

## 完成核对

- 已定稿 20 条，待确认 3 条；待用户/GPT 确认清单 3 条。
- 编号覆盖自检 23/23，缺失 0、重复 0、越范围 0。机制逐项对齐 A1（R 4 条、C 13 条、R+C 6 条）。证据覆盖、待确认清单、章节落点、A3–A6 归属及 Markdown 链接通过核对。
- wire 决定：为字段改名和闭合分支采用目标版本 `minari.role/2`，已记录的 `minari.role/1` 按原版本解析。
- 会话未提供可核验的执行模型与推理档位回执。
- 改动文件 3 份
  - `docs/research/CORE02_ROLE_CONTRACT.md`
  - `docs/research/SCHEMA_RESPONSIBILITY.md`
  - `reports/data_factory/A2_INTERFACE_SCHEMA_20270101.md`
