# CORE-02a 角色 Schema 职责表

`minari.role/2` 是 A2 定稿所定义的目标模型接口，由调用侧显式选用。L1 接收完整需求、全局约束和根契约，提出首层分解决策。L2 只接收一个节点的可见投影，提出局部动作。L3 实现已下发的局部行为，L0 处理当前缺口。模型提出语义决策，Runtime 负责结构编码、权限校验、工件与状态。原始载荷和适配后的载荷均可对账。

## 历史字段对比口径

本表记录 CORE-02a 对当时 `minari.role/1` 的比较，A2 字段以各角色分支正文为准。按声明的字段路径计数。数组项内字段各计一次，动态键名和值不算固定字段。总数字段合并各分支；必填数取单一分支最多的必填路径，含可选容器内声明为必填的属性。L2 展开旧 Schema 的 `payload` 实际字段，另列 `L2Reasoner` 提交协议，避免把原来未写入 JSON Schema 的校验遗漏。

| 角色 | 改前 总数 / 必填 | 改后 总数 / 必填 | 入口 |
|---|---:|---:|---|
| L1 | 37 / 37 | 19 / 11 | `rd09_trial.L1_SCHEMA` → `role_schema.L1_OUTPUT` |
| L2 | 17 / 7，Runtime 信封展开为 28 / 13 | 21 / 3 | `L2_RESPONSE_SCHEMA` 加 `l2_reasoner._validate_output` → `L2_OUTPUT`；新增停止和可选声明式引用字段，必填减少 |
| L3 | 3 / 3 | 3 / 1 | `rd09_trial.L3_RESPONSE_SCHEMA` → `L3_OUTPUT` |
| L0 | RD-09 无模型回包；事实回复 Runtime 参数为 9 / 8 | 3 / 1 | `L0Recovery.respond` 外新增 `L0_OUTPUT` |

分支键本身是一个必填决策。每次选择一个动作，字段类型由 Schema 校验，模型无需写类型标签或重复已有上下文。

## L1 · 需求与初始拆解

旧字段来源为 `rd09_trial.py::L1_SCHEMA` 的 `"required": ["children", "assignments"]` 和 `l1_decomposer.py::_child/_assign/_validate_interfaces`。输入由 `role_schema.l1_input(root, requirements=...)` 从任务需求和可信根契约生成，包含 `requirements`、`constraints`、`scope`、`inputs`、`outputs`、`obligations`。其中完整需求由调用方提供，根摘要可能不足以替代它。义务索引保留父级 `requirement` 和 `mode`，供选择责任归属。原 `_l1_visible_root/_l1_visible_recursive` 的 `required_structure` 是历史实验模板；新投影没有该模板。身份、限额和修订记录在 Runtime 侧；旧递归调用和反馈读自原记录。

| 旧字段 | 判定 | 理由及新位置 |
|---|---|---|
| `children` | 模型填 | `split` 的各条目代表模型选择的首层责任；Runtime 无法从根目标唯一决定责任数量或边界。 |
| `children[].node_id` | Runtime 推导 | 模型用 `split` 下的局部别名指代自己选择的责任。持久 ID 由任务、根节点、输入图版本、别名生成；`L1Decomposer._plan` 检查重名、分支归属和废弃 ID。 |
| `children[].goal` | 模型填 | `split.<别名>.goal` 表达局部目标。根需求不足以唯一确定每个子目标。 |
| `children[].scope` | 模型填 | 可选 `scope` 记录对授权范围的语义收窄，空缺意味着无额外读写声明。 |
| `children[].scope.reads` | 模型填 | 调用方提供父级授权，模型选择实际需要的读取子集。 |
| `children[].scope.writes` | 模型填 | 调用方提供父级授权，模型选择局部写入责任；图校验检查包含关系。 |
| `children[].constraints` | Runtime 推导 / 模型填 | Runtime 自动继承全部父约束；可选 `constraints` 仅填新产生的局部约束。局部约束涉及分解语义。 |
| `children[].inputs` | Runtime 推导 | 从选中的父输入 `inherits` 与依赖输入 `inputs` 自动登记。选择哪个输入及其语义来源仍由模型决定。 |
| `children[].inputs[].name` | Runtime 推导 | 从继承端口名或连线目的端口键直接取名；Runtime 检查同端口唯一来源。 |
| `children[].inputs[].kind` | Runtime 推导 | 从父契约或生产端口复用类型，避免两端分别填类型导致漂移。 |
| `children[].outputs` | 模型填 | `outputs` 是本节点产物的语义契约，Runtime 不能从自然语言目标唯一推断。 |
| `children[].outputs[].name` | 模型填 | `outputs` 的键声明供消费方选择的结果角色；持久端口登记由 Runtime 完成。 |
| `children[].outputs[].kind` | 模型填 | `outputs` 的值声明新结果的契约类型；其消费者的类型自动继承。 |
| `children[].dependencies` | Runtime 推导 / 模型填 | 依赖意图由模型写成目的端口到来源、所属义务和目的的映射；Runtime 生成实体边，经 `NodeGraph._validate_dependencies` 检查类型和环。 |
| `children[].dependencies[].producer_id` | Runtime 推导 | 由模型选择的 `from_child` 局部别名解析为持久 ID；生产者选择有业务语义。 |
| `children[].dependencies[].output_port` | 模型填 | `output` 选择消费哪个结果，一节点可有多个合法输出。 |
| `children[].dependencies[].input_port` | 模型填 | 目的端口键表达该结果在消费方的使用角色；Runtime 以同一键登记输入和建边。 |
| `children[].dependencies[].obligation_id` | 模型填 | `duty` 选择连线服务的已知父义务；Runtime 检查归属。 |
| `children[].dependencies[].acceptance_check` | Runtime 推导 | 从该义务中选取第一个声明使用此端口的检查引用；缺覆盖即拒绝。其他覆盖检查仍保存在义务的检查列表。 |
| `children[].dependencies[].purpose` | 模型填 / 继承规则待确认 | 显式兄弟连线由模型填 `purpose`。父级已有依赖的继承用途与义务选择见角色契约「L1 继承依赖（待确认）」。 |
| `children[].obligations` | 模型填 | `duties` 按父义务分组保留局部责任，可以为同一父义务声明多条局部义务。 |
| `children[].obligations[].obligation_id` | Runtime 推导 | 由子节点 ID、父义务 ID、局部义务位置生成。 |
| `children[].obligations[].requirement` | 模型填 | `duties.<父义务>[].requirement` 说明本节点负责哪部分，不能照抄父义务自动分配。 |
| `children[].obligations[].checks` | Runtime 推导 | 根据 `duties.<父义务>[].checks` 的嵌套位置产生该义务的检查 ID 列表。 |
| `children[].acceptance` | Runtime 推导 | 将各局部义务的检查展开生成旧列表；生成记录本身不代表检查已执行。 |
| `children[].acceptance[].check_id` | Runtime 推导 | 以局部义务 ID 和检查项位置生成，旧 `_acceptance` 保留唯一性检查。 |
| `children[].acceptance[].method` | 模型填 | `checks[].method` 是可核验的验收方法意图，Runtime 无法从目标唯一决定；实际结果由独立校验产生。 |
| `children[].acceptance[].input_ports` | Runtime 推导 / 模型填 | 从检查的可选 `uses` 语义选择解析已登记的端口。Runtime 校验集合及依赖覆盖；复杂检查使用哪些输入不能假定为全部。 |
| `children[].atomicity` | Runtime 推导 | `l1_child_evidence_key` 以任务、根、版本、别名、完整拆解提案绑定可信证据，连线生产端契约变化也会失效；适配产生兼容值，当前写入前按「L1 提案绑定与工件」核对可信凭证；四项裁决语义见待确认节。 |
| `children[].atomicity.local_responsibility` | Runtime 推导 | 从可信评估读取局部责任证据，目标文本存在本身只提供评估材料。 |
| `children[].atomicity.bounded_context` | Runtime 推导 | 从可信评估读取上下文边界证据；授权范围非空不能证明上下文充分。 |
| `children[].atomicity.separable_contract` | Runtime 推导 | 从可信评估读取可分离性证据；端口声明本身不证明可分离性。 |
| `children[].atomicity.independently_verifiable` | Runtime 推导 | 从可信评估读取可独立验收的证据；模型 `method` 只有提议效力。缺证的字段展开为 `null`。 |
| `assignments` | Runtime 推导 | 按每个子节点的 `duties` 反向汇总，原 `_assign` 继续检查全部义务及全部子节点覆盖。 |
| `assignments[].obligation_id` | Runtime 推导 | 由 `duties` 的父义务键取得，归属的语义决定由模型表达一次。 |
| `assignments[].mode` | Runtime 推导 | 读父级现行 AND/OR；该字段属于已授予的契约，提案无权改写。 |
| `assignments[].children` | Runtime 推导 | 汇总提交相同父义务的子节点 ID。 |
| 新 `direct` | 模型填 | 陈述初判可按一个局部契约处理的理由。适配器只传意图，Runtime 依据可信证据接纳和调度，详见「结构入口与条件 Schema」。 |

现有 `role_schema.l1_proposal/decomposition_proposal` 适配到原 `L1Decomposer.submit` 结构接口。原接口接收 `{children, assignments}`，每条 child 必含 `node_id/goal/scope/constraints/inputs/outputs/dependencies/obligations/acceptance/atomicity`，assignment 必含 `obligation_id/mode/children`。适配器从声明与快照生成这些字段；缺省读写分量填空数组，父约束按继承合并，缺少的独立原子性证据按现有契约登记为缺证。模型 Schema 禁止直接写入旧字段。目标入口及旧格式隔离见「结构入口与条件 Schema」。仍获准的历史兼容调用在其显式旧版入口执行并受「L1 提案绑定与工件」约束。

## L2 · 单节点局部推理

旧字段来自 `rd09_trial.py::L2_RESPONSE_SCHEMA` 的 `"required": ["kind", "payload"]` 和 `l2_reasoner.py::_validate_output`。新输入 `l2_input` 取 `L2Reasoner.project` 已校验的局部投影。可见 `goal`（契约、输入、输出、检查引用、局部义务）、`applicable_obligations`（仅当前分支必要义务）、`boundary`（含局部约束）、`dependencies`（就绪输入的真实工件引用）、`primitive_refs`（已允许候选）、`feedback`（该节点可见的前轮结果与恢复事实）和递归投影的 `local_results`。Runtime 保留 `target`。局部投影没有完整任务、全局树、层级和无关节点；输入引用用于选择语义对象。

| 旧字段 | 判定 | 理由及新位置 |
|---|---|---|
| `kind` | 模型填 | 通过七种单键动作选择局部决策，Runtime 无法替模型决定如何推进。 |
| `payload` | 删除 | 动作键直接承载内容；适配为原判别联合时重建该包装。 |
| `payload.behavior` | 模型填 | 递归 wire 的 `behavior` 给出结构化 BIR/BCS 候选，历史文本按旧入口解读。 |
| `payload.steps` | 模型填 | `plan` 是有次序的可验证局部步骤，依赖图不能推导步骤内容。 |
| `payload.steps[].action` | 模型填 | 实际推理或实现动作由模型提出。 |
| `payload.steps[].check` | 模型填 | 从局部检查中选择该步所服务的检查；Runtime 校验引用可见。 |
| `payload.outputs` | 模型填 | `bind` 用输出名选择结果归属并给出值；Runtime 校验全覆盖。 |
| `payload.outputs.*.kind` | Runtime 推导 | 从投影的输出端口取得类型；原标量校验仍执行。 |
| `payload.outputs.*.value` | 模型填 | `bind.<输出名>` 是局部计算结果，Runtime 不从形状猜值。 |
| `payload.goal` | 模型填 | `propose.goal` 是当前节点拟切出的局部责任，独立于 L1 首层提案。 |
| `payload.scope` | Runtime 推导 / 模型填 | 简写与契约变更的 `propose.scope` 为可选收窄声明，显式拆分使用每个部件的 `scope`。适配器补齐缺省读写列表。 |
| `payload.scope.reads` | 模型填 | 模型可选择局部子责任需要的读取子集。 |
| `payload.scope.writes` | 模型填 | 模型可选择局部子责任需要的写入子集，原授权边界继续生效。 |
| `payload.checks` | 模型填 | `propose.checks` 提供拟议子责任的检查意图，不能从标题推导。 |
| `payload.parts` | 模型填 | 显式拆分必填，契约变更可选，简写禁用；部件复用 L1 `split` Schema。 |
| `payload.contract_change` | 模型填 | `propose.contract_change` 描述有语义影响的修改；`_admit` 标记 `NEEDS_L1_CONFIRMATION`。 |
| `payload.question` | 模型填 | `ask.question` 描述缺失信息，Runtime 不能代替局部判断。 |
| `payload.input_port` | 模型填 | 可选 `ask.input_port` 选择关联的声明输入；Runtime 校验并给缺口绑定身份。 |
| `target` | Runtime 推导 | 从持久化的投影重建，`_admit` 对照有效版本。 |
| `target.task_id` | Runtime 推导 | 当前任务身份来自工单。 |
| `target.node_id` | Runtime 推导 | 当前节点身份来自工单。 |
| `target.revision` | Runtime 推导 | 读取工单的图版本。 |
| `target.node_version` | Runtime 推导 | 读取当前节点版本。 |
| `target.contract_ref` | Runtime 推导 | 取节点契约摘要。 |
| `dependencies` | Runtime 推导 / 模型填 | 可选 `uses` 表示模型声称使用的就绪端口；查表生成端口到真实工件引用，Runtime 不补写消费声明。 |
| `primitive_refs` | 模型填 | 可选 `primitives` 选择使用哪个已投影候选；候选准入仍由 Runtime 管理。 |
| `scope` | Runtime 推导 / 模型填 | 可选实际读写声明，缺失的分量展开为空列表。 |
| `scope.reads` | 模型填 | 只填本次实际需要声明的读取资源；Runtime 校验边界。 |
| `scope.writes` | 模型填 | 只填本次实际需要声明的写入资源；Runtime 校验边界。 |
| 新 `stop` | 模型填 | 描述不能继续的局部原因。适配为 `OutputKind.STOP`；该动作不能关闭节点，独立校验与 Runtime 决定实际终态。 |

`local_results` 为 `{本节点义务ID: [{输出端口: artifact_ref}]}`。递归投影必含该对象，历史非递归投影禁用。仅包含有分派子节点的本节点义务，尚无有效子产物的键保留空数组，未分派义务省略。不含检查、子节点身份和额外上下文。按该义务持久化的子节点顺序产生投影，去重依据子节点身份；两个不同子节点给出相同输出映射时分别保留。集合中所有工件均须绑定该投影的图版本和当时有效的子节点版本，且符合当前消费节点可见范围。Runtime 在内部保存子节点、端口与版本映射，并于接纳前复核版本及工件证据。旧 `ancestor_obligations` 映射为 `applicable_obligations`，`target` 留在 Runtime，其他同名字段沿用。待确认的 `initial_facts` 见角色契约。

角色 Schema 首先验证 `propose` 的分支与 `parts` 部件形状。L2Reasoner 使用同一结构校验拒绝非法内部回包，登记的 `PROPOSED` 只是候选。Runtime 将原始候选与适配载荷绑定，`L1Decomposer.apply_local` 接纳前核对原提案、图版本、端口/义务/检查覆盖和边界，契约变更另需 L1 确认。L2 允许的元字段组合、`typed_hole`、行为及带输出关闭条件见角色契约「L2 局部决策」。模型回包禁用 `close`、`business_status` 与 PASS 声明，队列只根据独立检查和图门禁发布完成证据。

## L3 · 局部实现

旧字段来自 `rd09_trial.py::L3_RESPONSE_SCHEMA` 的 `"required": ["artifact_kind", "content", "notes"]`。输入由 `l3_input` 接收可信的 `goal`、已验证 `behavior`、局部读写 `boundary`、目标 `artifact_kind`、就绪 `dependencies`、可公开 `local_checks`、必要 `implementation_contract` 和局部 `feedback`。原 `_run_l3` 的 `public_local_cases`、`trial_implementation_contract`、`previous_public_check` 分别落在这三个局部字段；`verified_checks` 的可信工件引用仍由 `claim_implementation` 绑定。任务身份、节点身份和内部校验信封在 Runtime 一侧。

| 旧字段 | 判定 | 理由及新位置 |
|---|---|---|
| `artifact_kind` | Runtime 推导 | `l3_candidate(..., artifact_kind=...)` 用获准实现工单的固定型别登记候选；实际内容仍需通过对应类型的检查。 |
| `content` | 模型填 | `implement` 是有界实现内容，可有多个合法实现。 |
| `notes` | 模型填 | 可选 `notes` 保留有价值的实现说明，纯实现没有附注时可省略。 |
| 新 `stop` | 模型填 | 必须由模型描述为什么不能按现有工单实现；适配为 `reason`，当前只表达停止意图。 |

原 `L3Composition.submit_implementation` 的 `writes` 来自实际补丁/授权范围核对，`patch_refs` 和 `artifact_refs` 来自 Runtime 保存的产物，`local_checks`、`local_passed`、`failure_class`、`failure_evidence_refs`、`responsible_node_id` 来自实际局部验证与定位。`reason` 保留验证诊断或模型停止说明的出处。`tokens_used`、`candidate_id`、`change_kind`、`change_ref`、`feedback_ref` 由运行计量与前轮记录绑定。模型无法用响应声称权限、替代实际补丁检查或直接判 PASS。

### L3 组合工单

组合 wire 是 Runtime 内部的闭合 JSON 对象，模型的 L3 实现分支无权提交。以下文本、标识及引用均须含非空白字符；版本为正整数。数组可为空的情形在表中列明。

| 字段 | Schema 与默认 |
|---|---|
| `task_id`、`invocation_id` | 必填字符串，由可信工单与调用记录取得。 |
| `graph_revision` | 可选。缺省使用创建工单事务中的当前版本；确定后将版本与规范化输入一同持久化。显式版本须与当前快照一致。 |
| `artifacts` | 必填对象数组，可为空。每项必含 `node_id`、`port`、`artifact_ref`；可含 `port_version`、`graph_revision`、`reads`、`writes`。引用字段为字符串，范围为唯一字符串数组，缺省空数组。版本缺省分别取生产节点的有效端口版本和工单图版本，显式值须匹配。 |
| `global_verification` | 有独立检查结果时必填，无结果时禁用。内部和提交网关用可信检查记录选择 Schema 分支。有结果用 `{passed: boolean, check_refs: string[], responsible_node_id?: string}`，必须有非空且唯一的检查引用。仅 `passed: false` 可带定位节点，缺省由 Runtime 归到根。 |
| `extra_inputs` | 可选 `{局部补充资料名: artifact_ref}`，可空。Runtime 校验已登记、同次组合可见的资料，规范化后保留在工单输入对账；该字段没有端口连线、重写或授权效力。 |
| `original_obligations` | 现有历史解码规则由轨迹版本决定；当前可信输入定法见下节待确认项。 |

可选字段不接受 `null`。Runtime 解析版本和范围默认后按 `(node_id, port)` 去重，完全相同记录折叠，引用、版本或规范化范围有歧义时拒绝。空 `artifacts` 仍须满足当前端口契约和独立检查，缺失必要产物不得通过。Runtime 校验图、工件摘要、声明端口、实际读写冲突和独立检查证据。已提交记录重放的事务政策由 A3 接续。

### L3 原始义务（待确认）

`L3-D14` 建议 Runtime 从固定的可信根契约生成必填的 `original_obligations: [{obligation_id, requirement, mode}]`，ID 唯一，`mode` 为 `AND|OR`，真实根契约无义务时才允许 `[]`。以原始 ID 和已登记的局部责任连线核对覆盖，`requirement` 用于对账。跨节点义务沿既有 AND/OR 和独立局部证据聚合。建议输出每项 `{obligation_id, status, ...}`，其中 `PASS` 与 `FAIL` 分支必填责任节点和独立 `evidence_refs`，`UNKNOWN` 分支必填未映射或缺证的原因，可附已知责任节点和已核实的部分证据。已证实漏分配或独立检查反证可报 FAIL；无法确认映射或证据时保留 UNKNOWN。工单根未闭合时按下一节优先表达 UNKNOWN，局部义务的反证保留。该建议涉及原始义务守恒及判定口径，**待确认**。

### L3 部分结果

根未闭合时，工单返回 `overall_status: "UNKNOWN"`、`root_business_pass: false`，并要求 `partial_result`，其中 `status` 固定为 `UNKNOWN`，`reason` 固定为 `root_not_closed`。根闭合的分支禁用该原因，允许既有的整体验证缺证分支。根是否闭合由同一图快照的有效根证据及全部根义务关闭决定。局部成功和局部反证都保留在记录与相应证据中。已有组合冲突仍走冲突拒绝，未受理的工单无部分结果。

| `partial_result` 其他必填字段 | 形状与分母 |
|---|---|
| `terminal_nodes` | 非根节点 ID 的唯一排序数组，可空。分母为受理工单当前图中全部非根节点，包含已满足组合合法终态门禁的节点。内部非叶须有现行图验证证据，叶须有现行图验证证据或现行版本独立通过的 L3 实现证据。 |
| `pending_nodes` | 唯一排序数组，根未闭合分支为 `[root_id]`；分母为本工单待闭合的根。未通过局部终态门禁的非根属于未受理情形，队列挂起与失败保留其原状态。 |
| `local_outputs` | `{terminal_node_id: {端口: artifact_ref}}`，键集合精确等于 `terminal_nodes`，无输出节点用空对象。 |
| `unclosed_obligations` | 当前图未关闭义务记录，可空，按节点 ID、义务 ID 排序。每项含 `node_id`、`obligation_id`、`requirement`、`mode`、`children`、`checks`、`closed: false`、`responsible_node_id`。`children` 与 `checks` 为唯一字符串数组。 |
| `root_business_pass` | 固定为 `false`，与外层一致。 |

## L0 · 缺口恢复

RD-09 `TrialRunner._resolve_pending_l0` 先 `record_project_artifact_lookup`，再 `respond`，历史回包由 Runtime 写入。新目标模型输入与输出分支见[角色契约](CORE02_ROLE_CONTRACT.md)「L0 本地工具」。历史 `fact` 在请求中表示事实名、在回包中表示值，只在显式历史解码器中使用。

| 旧事实回复字段 | 判定 | 理由及新位置 |
|---|---|---|
| `request_id` | Runtime 推导 | 从挂起缺口绑定原请求，作为 `L0Recovery.respond` 的第一个参数。 |
| `invocation_id` | Runtime 推导 | 由调用系统生成；关联本次回复与重放。 |
| `task_id` | Runtime 推导 | 从持久化请求读取。 |
| `node_id` | Runtime 推导 | 从持久化请求读取。 |
| `work_item_id` | Runtime 推导 | 从持久化请求读取。 |
| `graph_revision` | Runtime 推导 | 从持久化请求读取，恢复时与当前图核对。 |
| `facts` | Runtime 推导 | 根据模型选定的 `observation_ref`、请求中的 `requested_fact` 和可信原值生成兼容内部载荷。 |
| `source_refs` | Runtime 推导 | 从实际检索/授权查询步骤绑定，回包无权编造工件来源。 |
| `source_metadata` | Runtime 推导 | 从实际调查或可信答复继承，受理边界按「L0 步骤凭证与事实复核」验证。 |
| 新 `clarify` | 模型填 | 请求必要澄清的措辞包含具体语义。适配为 `question`，由 `L0Recovery.ask_user` 管理顺序和授权。 |
| 新 `stop` | 模型填 | 记录缺证/无法继续的具体原因，当前只表达停止意图，不触发唤醒。 |

### L0 事实信封

上行请求的 `description`、`requested_fact` 对应 L2 的问题和输入选择；`gap_key` 从 L2 挂起记录产生。可信观察记录使用闭合形状 `{observation_ref, requested_fact, fact_value, source_refs}`。引用与事实名为非空字符串，`source_refs` 为非空、去重且按原字符串排序的真实来源引用数组。调查记录单独保存 `source_metadata`，按「来源信封与消费门禁」闭合分支表达；旧兼容视图可使用 `[{source_ref, license?, permissions?}]`，不作权威凭证。实际生效权限由可信来源与当前读范围交集决定。

Runtime 只从已授权调查或同一请求绑定的可信人工答复读取该事实名。对投影候选及每份来源读取的 `fact_value` 使用 `data_factory/common/schema.py::canonical` 比较，保留数组顺序，按键排序对象，保留序列化后的标量类型与值。来源中的重复 JSON 键、无效 JSON 或未通过安全投影的记录拒绝。至少有一个可读可信来源并且已观察到的值全相等时，生成唯一观察，缺少该键的来源不计证据。无符合条件的值时保留缺口；不同值并存时记录冲突，禁用 `observation_ref` 回包，保留缺口等待既有授权链提供受信核定。

回包只容许角色契约中的动作分支。Runtime 按原请求、图版本、节点版本、工单及调用快照重新绑定观察引用。历史版本回送原值时，同样与可信原值比较。未绑定、来源不可用、版本过期或值不相等分别记录 `observation_unbound`、`source_unverified`、`observation_stale`、`fact_value_mismatch`；拒绝记录保留审计原因，均不回注、不唤醒。回注值只取 Runtime 可信原值。事实数据内部按登记的事实值形状和权限递归校验，嵌套字段仅作为该声明类型的字面数据。包装字段与每层已声明对象遵循闭合形状；开放字典只有已注册的值类型规则允许时存在。缺少可核验事实定义或无法隔离的数据不释放。名称黑名单不承担事实准入。

### L0 调查步骤

每步由 Runtime 登记 `stage`、`outcome`、`seq`（正整数）、`source_refs` 和闭合的 `payload`。引用为非空字符串，引用数组元素唯一；仅 `ASK_USER` 的 `source_refs` 可空。分支按 `stage + outcome` 选定。

| 阶段与 outcome | 分支字段条件 | 后续动作资格 |
|---|---|---|
| `PROJECT_ARTIFACT / found` | `payload.artifact_refs` 必填且非空。禁用工具字段。 | 有一致观察时可回注；冲突走下行分支。 |
| `PROJECT_ARTIFACT / not_found` | `payload.reason` 必填，值为 `absent\|conflict`，禁用 `artifact_refs` 与工具字段。 | 保持缺口，进入授权工具资格复核。 |
| `AUTHORIZED_TOOL / completed` | `tool_ref`、`authorization_ref` 必填，`payload.observation_refs` 必填且可空。可带来自授权记录的 `license`、`permissions`。 | 已证实可用时可回注；无可用事实时按需澄清或停止。 |
| `AUTHORIZED_TOOL / unavailable\|denied\|error` | `tool_ref`、`authorization_ref` 必填，指实际工具和已登记的授权判定；`payload` 可空对象，可含非空 `reason`，禁用观察引用。可带已有许可证和权限记录。 | 未取得事实。拒绝授权不可调用该工具；无可用合法调查路径时按需澄清或停止。错误本身不自动形成终态。 |
| `ASK_USER / asked` | `payload.question` 必填，`question_ref` 可选，禁用工具字段。 | 等待可信回复，按现行版本绑定走 `respond`，或按状态机结算。 |

工具字段包括 `tool_ref`、`authorization_ref`、`license`、`permissions`。调查审计中的 `authorization_ref` 引用实际授权判定，拒绝记录没有授予调用权限的效力。Runtime 对照持久化调查顺序与授权证据；是否重试、停留或结算由 A3 状态政策决定，授权、许可和证据链按「L0 步骤凭证与事实复核」执行。

## 跨角色的 Runtime 字段与兼容策略

- `run_id`、`task_id`、`node_id`、`parent_id`、`work_item_id`、`round_work_item_id`、`invocation_id`、`candidate_id`、`request_id`、`response_id`、`event_id`、`step_id`、`projection_ref`、`contract_ref`、`artifact_ref` 都由运行记录、调度及工件登记生成。对已存在的语义对象，模型可以选择收到的局部键，无需创建持久身份。
- `revision`、`graph_revision`、`node_version`、`port_version`、`attempt`、轮次、`tokens_used`、`created_at`、`resolved_at`、`status`、`response_kind`、`node_closed`、`business_status`、`training_eligible`、`production_enabled` 来自 Runtime 的快照、验证器、生命周期及准入。`NodeQueue.claim/complete/fail`、`NodeRounds._submit_in_tx`、`L0Recovery.respond` 负责状态更新。
- 旧 RD-09/EXP-10 历史原始响应仍按 `rd09_trial.*_SCHEMA` 解读；`node_export.py` 继续读 `rd09_school_calls` 原记录，旧 Store 使用 `NodeQueue.graphs.load`、`L1Decomposer.get`、`L2Reasoner.read_artifact`、`L3Composition.get_work`、`L0Recovery.get_request/get_response`。按轨迹入口及显式版本选择解析器，无需迁移 SQLite 表、篡改原判定或反向猜测缺失信息。
- 调用侧在轨迹信封登记角色版本和入口模式，按其选择唯一解析器。A2 的目标 `minari.role/2` 与已记录的 `minari.role/1` 保持版本隔离。按角色适配后交 `L2Reasoner.submit`、`L0Recovery.respond`、`L3Composition.submit_implementation`；A5 结构入口按目标分支适配，再交相应接纳方。反向重放从旧记录读旧字段，保留历史图的持久 ID、原子性原文、详尽验收方法与 `notes`。
- 新旧字段映射以各表为准。目标轨迹应保存实际可见输入、原始输出、适配输出和身份；证据脚本的 `ScriptedTeacher.call` 用独立内容摘要保存两种载荷，正常 RD-09/EXP-10 模型调用仍走原入口。新增动作不改变旧动作的提交规则。训练导出保持关闭，模拟记录明确标记禁训。
- 冻结 BIR v0.2、BCS v0.1、Primitive v0.2 是下游语义工件协议，由原验证链处理。`local_plan`、候选文本、节点完成和接口回执的语义仍与 BIR/BCS 校验证据分开。无可信原子性证据时标记缺失，独立通过的判定仍落在原验证器和 Runtime。

### 适配与接纳联测门禁

| 层级 | 责任与联测断言 |
|---|---|
| Schema / 适配器 | 用当轮投影编译可判定的字段分支、枚举及端口键。拒绝非法形状和无法解析的本地键。机械转换须能映射回原始动作；出适配器的对象只表示候选。 |
| Runtime 接纳 | 复核调用及图身份、scope 子集、已登记输入与用途、父义务/子节点/检查的完整覆盖、依赖可读性、环与越权、原始提案回执及实际独立检查证据。正常入口联测须包括形状合法但漏义务、未登记输入、越权、错版及缺证的反例。 |
| 持久化与下游 | 适配前后、接纳或拒绝及证据按调用快照对账，能解释任何机械变换；未通过门禁的候选不可建图、唤醒、关闭或导出。检查冻结行为及实际来源的版本和权限。 |

[CORE-02a 实现与验收报告](../../reports/data_factory/CORE_02A_IMPLEMENTATION_20261230.md)

## A3 状态记录与条件 Schema

以下枚举和字段属于目标 Runtime 记录或入口信封；角色模型回包继续按 `minari.role/2` 闭合动作分支校验。除明确可选外，各分支列出的字段均必填，未列出的分支字段禁用。以闭合 `oneOf` 或 `if/then/else` 表达条件，字符串须非空白，引用集合非空且唯一（明确允许为空的除外）。动态约束按可信快照选择或编译 Schema，Runtime 在同一接纳事务复核跨记录身份、版本、权限、账本、证据和重放。待确认分支只描述目标建议。

### L2 关闭、实现意图与检查分支

覆盖 RR:D-07、L2-D03、L2-D06、L2-D13。内部 API 的 `close=true` 是断言请求：旧模式和递归模式遇到任何关闭前提不满足时均以 `CLOSE_NOT_ADMISSIBLE` 拒绝本次关闭事务，保留拒绝回执，不静默降级；候选及已发生的独立检查按原出处保存。普通模型入口没有 `close`；先登记动作与独立检查，再由 Runtime 自动尝试关闭。显式 `close=false` 的旧内部调用只登记结果。原子叶须满足可信局部契约、全部独立检查及全部输出绑定；已有子节点的父须满足现行子结果、义务组合、权限和父自身检查，缺任一项拒绝关闭；非原子无子节点不能依靠 L2 局部 PASS 关闭。

| 本轮动作 / 独立检查 | 关闭与本作用域业务判定 |
|---|---|
| `ask` / `propose` / `plan` | 保存缺口、结构候选或计划，不能凭此关闭。已有适用的独立反证保留，否则 UNKNOWN。反馈变化另按后轮规则。 |
| `behavior`（无 implement）/ `bind`，完整 PASS | 有合法关闭且完成图门禁才为 PASS。带输出的 `behavior` 先验行为，等待可信绑定；显式不关闭、权限不足、未完成义务或绑定均保留 UNKNOWN，拒绝另有原因。 |
| `behavior` / `bind`，有适用独立 FAIL | 当前候选 FAIL，保留反证并调度有依据的回流或停止，禁止关闭。有 PASS 或 UNKNOWN 并存时仍保留各项检查和作用域，单项反证不得推导根 FAIL。 |
| `behavior` / `bind`，其余检查组合 | 缺证、部分 PASS、未执行及证据不可验证均 UNKNOWN，禁止关闭；有合法证据来源时等待或切换可执行后继，路径穷尽时停止。 |
| `stop` / `typed_hole` | 都不因此新跑 checker，不创建关闭、产物绑定或实现派发。对其自身未验证动作写 UNKNOWN；已有适用独立 FAIL 仍保留在所判候选/业务快照，STOP 只在该反证适用于最终结算范围时携带该业务 FAIL。Typed Hole 作为冻结语义对象的合法性另核，不能从未决理由推定。 |

检查信封使用 `check_execution=EXECUTED` 或 `NOT_RUN`。执行分支要求 `checks` 为非空的检查键映射，每项 `verdict=PASS/FAIL` 要求 `evidence_ref`，`UNKNOWN` 要求 `reason` 且可附可验证的诊断引用，禁用 `evidence_ref` 充作 PASS/FAIL 证明。未执行分支要求 `reason_code`，`checks` 固定为空对象，禁用新验证证据及新检查 observation，可附经过授权的 `prior_validator_refs` 和已有的可见诊断引用。STOP 和 TYPED_HOLE 固定用 NOT_RUN，要求动作自身的原因。已有检查可复用其原记录，不能假记成该动作的执行。

`behavior+implement` 的动作分支保持结构化 bundle 且 `implement=true`。可信处理回执要求动作/版本绑定及以下一项，其他 L2 动作禁用实现派发字段。

| 派发回执 | 条件与必填字段 |
|---|---|
| `READY` | 完整、现行独立行为 PASS 且冻结验证通过，已有可信获准的实现工单。必含 `behavior_ref`、`semantic_ref`、`validator_refs`、`implementation_order_ref`、`authorization_ref`；Runtime 在同一快照重核节点契约、写范围与预算再领取 L3。此回执本身不关闭节点。 |
| `FLOWBACK` | 有适用的独立 FAIL；必含 `failure_evidence_refs`，仅挂接已批准的责任边与具有实际变化可能的后续工作。路径不可执行时结算该候选 FAIL。 |
| `WAITING_FOR_EVIDENCE` | 缺证或部分 PASS，且确有可等待的有效证据工作；必含 `reason_code`、`pending_evidence_ref`，可保留已通过的局部 `validator_refs`。 |
| `STOPPED` | 无合法后继，缺少可等待证据、可信工单、授权或可用预算；必含 `reason_code`，可附已合法保留的检查诊断。除已有适用反证外业务 UNKNOWN；预算停止按生命周期独立记录。 |

### L1 反馈与后轮原因

覆盖 L1-D05、L2-D08、L3-D09（CI-06/09/13，CA-04/05/08）。反馈写入仅接受已授权来源。Runtime 生成的反馈信封绑定 `task_id/node_id/work_item_id/invocation_id/graph_revision/node_version`、`source_kind/source_ref/permission_ref`、`summary`；`independent_check` 分支必含 `validator_ref`，`reviewed_proposal` 分支必含提案引用及审查记录，后者的摘要不作反证。外部来源按登记的认证策略提供已核验的身份凭证，登记要求签名时 `signature_ref` 必填，内部可信生产路径使用已登记的内部身份，禁用外部签名字段。实际来源、权限和独立验证仍由现有门禁复核，投影只保留可公开诊断。

先认证调用者并验证请求身份，再按原身份和规范化内容核对重放；完全相同返回历史回执（即使图已推进），内容不同报 `REPLAY_CONFLICT`；无旧回执的过期提交报 `STALE_FEEDBACK`。历史回执只读，当前消费另查当下权限、绑定和版本。新登记只保存反馈与因果链，实际 L1 修订接纳属 A5。

首轮禁用前轮 cause 三字段及前轮引用；同一节点后轮采用闭合分支，始终要求持久的前轮记录引用、`change_kind`、`change_ref`，其中前轮引用必须定位实际已接受的适用一轮。跨角色首次调用可有合法上游的实现工单或入场证据，其来源字段与同角色历史 cause 分开。

| `change_kind` | 前轮与变化的必要条件 | `feedback_ref` |
|---|---|---|
| `independent_failure` | L2 或 L3 独立检查确有可核验 FAIL；`change_ref` 指向该前轮 validator 或绑定该 validator 的回流，当前节点可见且能定位反证。 | 必填，指前轮反证的 validator。 |
| `feedback` | 前轮 L1/L2/L3 有合法诊断或审查，且相关输入或义务状态已有实质变化；检验未关闭时可追加。全 PASS 的原样 local plan 重放、合成诊断和无变化重采样均拒绝。真实独立 FAIL 使用上一分支。 | 必填，指前轮可信反馈；`change_ref` 指向能证明变化的记录。 |
| `gap` | 前轮确有 L2 缺口，`change_ref` 是同一请求实际受理的可信 L0 答复与精确唤醒凭证。 | 禁用。 |
| `gap_expired` | 前一缺口已持久结算为失效，`change_ref` 是失效回执，必须确有影响当前节点的版本/契约变化。只允许重新投影、重判或重新提出缺口，过期事实不消费。 | 禁用。 |
| `decomposition_change` | 前轮 L1 或 L2 所依契约/依赖受到已接纳图修订的实际影响。`change_ref` 指被接纳修订及前后差异，Runtime 复核图和受影响节点版本。 | 禁用；可见诊断随正常投影另取。 |

不满足表中分支则拒绝后轮。L3 局部实现反证回 L2 时，L3 再领取须引用前轮反证、真实 L2 修订后的已验证行为与新获准工单；涉及契约修订或事实恢复的，另须对应合法 L1 修订或 L0 答复及现行实现门禁。L3 后轮内部 Schema 对有前候选的重派要求前候选/回执、合法 cause 和变更后的工单依据。取消且未形成候选可在明确授权恢复、当前仍可执行且预算允许时另建 work，必含取消回执与重派授权，禁用伪造的失败/反馈引用；有前候选时必须满足真实变更分支，取消原因自身不构成后轮证据。

### L0 缺口、调查与结算

覆盖 L2-D09、L0-D02、L0-D04、L0-D06、L0-D07、L0-D12、L0-D13、L0-D14。Runtime 在 L2 ask 接纳前查看当前已授权投影与已绑定事实；若同键唯一可信事实已经可用，记录 `GAP_NOT_NEEDED` 并用既有投影继续，不创建缺口。该判定不打开 A2 的待确认 `initial_facts` 通道（RR:D-03）。L0 只消费已经合法挂起的缺口。挂起必须绑定真实且当前已领取的 L2 work、对应节点、图和节点版本，由拥有状态事务的队列适配器同时写请求与 WAITING。没有等价领取/持久挂起能力时拒绝 `CLAIM_REQUIRED`；等待中的 work 不能重复新挂起，完全相同的已受理提交只读回执。替换调度器须维持该语义，存储表结构由后续实现决定。

| 调查阶段 | 转移与边界 |
|---|---|
| `PROJECT_ARTIFACT` | 同一 request 一次聚合检索，使用 A2 调查步骤及事实信封。找到唯一可信值即可直接按现有观察/答复分支结算。未找到、冲突且未消解或其他无可采纳值状态，才进入合法工具候选检查。 |
| `AUTHORIZED_TOOL` | 有授权才执行，单请求同一时间最多一个在途。按配置与总预算串行枚举不同的合法工具/查询，同一规范化调用只返回回执，不重复调查。获得可采纳值可立即答复；拒绝、不可用、错误或冲突本身不是业务 FAIL。已无合法工具能补足时进入必要澄清或停止。 |
| `ASK_USER` | 确需人工事实且合法路径已穷尽时可建一个活跃澄清，等待合法答复。重复递交同一澄清只回原回执，不追加同阶段问题；有实质新缺口才另起合法请求。无澄清权限、拒绝答复或无法继续时诚实停止。 |

阶段不可回退。答复只接受已登记可信事实，实际提供值的来源不全、检查冲突或未授权时不能 WOKEN。A2 的观察、步骤、来源元数据条件继续适用。请求的持久状态为 `WAITING -> WOKEN` 或 `WAITING -> ABANDONED`，后两者为终态。WOKEN 与精确唤醒、事实回执同事务，ABANDONED 与放弃事件、后继结算同事务。审计/诊断视图读同一权威状态及原因；ABANDONED 不显示为活跃未答复，也不等于业务 FAIL。

`abandon(request_id, reason, retry)` 和 L0 `stop` 经 Runtime 结算原请求 ABANDONED，写 `L0_ABANDONED`。模型 stop 默认不重排。授权的 `retry=true` 仅表示请求一次重排：先核对现行节点与预算，有资格才将现行节点重排为 READY，用新 work 和后续新 request；旧 work 终止，失效版本不再领取。无额度时原子结算并记预算阻断；无权限、版本失效或无新路径时只保留放弃与停止原因。已用额度不会回退。事务失败时保持 WAITING 和原 work 可恢复，重试按同一规范化请求；同身份同内容回原回执，冲突或已 WOKEN 拒绝，未知请求拒绝且无状态变更。并发答复和放弃只能一个提交。

`respond` 先校验最小路由信封（字段类型、身份字段和调用鉴权）。随后按以下顺序返回首个适用拒绝；未授权或未知身份向外使用统一拒绝，审计只记录合法诊断元数据。

| 顺序 | 门禁与拒绝 |
|---|---|
| 1 | 核对请求存在、调用权限和 task/node/work 绑定。路由形状不合法为 `INVALID_ENVELOPE`，其余拒绝为 `REQUEST_NOT_ACCESSIBLE`。 |
| 2 | 以原调用身份和规范化载荷核对历史回执。同值重放只读返回，换内容 `REPLAY_CONFLICT`，无旧回执且请求已 WOKEN/ABANDONED 则 `REQUEST_RESOLVED`。 |
| 3 | 核对提交版本与挂起快照、当前使用资格和等待状态；失败 `STALE_OR_NOT_WAITING`。 |
| 4 | 严格校验事实信封、字段和键，缺失、未知字段或不合法空载荷 `INVALID_FACT_PAYLOAD`；可信来源确实给出的空 JSON 值按 A2 接受。 |
| 5 | 校验实际调查步骤或答复、来源许可、值一致性与权限范围，失败 `UNVERIFIED_FACT_SOURCE`。成功后才提交原请求、原工单与现行版本的唯一唤醒。 |

拒绝写 `L0_RESPONSE_REJECTED` 与上述原因码，授权前不暴露请求状态。恢复时，纯 WAITING（包括已发送澄清且确认仍等人工答复）保留请求及原阶段、节点和工单，独立兄弟仍可推进。在途且有持久提交回执则重放；有原可信结果则原身份结算后重查唤醒门禁；确证未发时只可恢复原派发一次，版本或权限失效则不恢复。不明在途先隔离，原调用零自动重发，超结算期限不能恢复则请求 ABANDONED、work INTERRUPTED；必需路径无替代时任务按中断结算。隔离、放弃或只等待的记录仅有诊断边界，无失败标签效力。

### L0 图版本与精确失效（待确认）

L0-D05（CI-05/09/14，CA-05，T5/T8）。**待确认建议**：活跃请求及其答复继续核对原图版本、节点版本和领取身份。节点或其依赖、有效权限、义务和端口变化时失效；无关兄弟变更后可将无影响且重新通过来源、权限与依赖核对的事实重新绑定到新请求或当前合法输入，保留原历史身份和跨版本承接凭证。不能借旧请求直接唤醒当前图；不能证明无影响时走现有过期拒绝，再按当前状态决定重排。批准前继续原严格版本检查，未独立复验的跨版本恢复路径暂停。

### L3 工作、候选与执行边界

覆盖 RR:D-08、L3-D02、L3-D16（CI-12，CA-01/06）。L3Composition 领取可信局部工单、登记和核对制品/证据、按可信端口组合。实际 FIM 或确定性 lowering 由获准执行适配器承担。两条路径沿用既有冻结行为凭证、局部范围和同等独立验收；确定性 lowering 不伪造模型回包。执行信封绑定 task、node、work、invocation、图/节点版本、行为与语义凭证、实施工件类型和授权引用。FIM 记录受限编辑区域、真实输入快照和补丁；lowering 记录已登记的 lowering 身份/版本、行为输入摘要和生成产物。候选记真实写入范围、工件/补丁引用和原调用关联；独立检查另记校验器身份、实际被检工件及证据。适配器只产候选；本模块记录或接受已有执行证据，不构成实际执行已验证的声明。

| 后置情况 | L3 work、候选及业务视图 |
|---|---|
| 独立检查及局部工单的现行版本/输出绑定均通过 | Runtime 在最终接纳时才提交 work DONE、候选 ACCEPTED。该绑定确认产物就是受检且符合本工单的产物；现行图证据发布、上层接线及根验收仍由各自门禁决定。 |
| 可读可信局检 PASS，但根/节点输出绑定错配或接纳拒绝 | 保留原局检 PASS，work FAILED、候选 REJECTED、原因 `OUTPUT_BINDING_REJECTED`；该候选不可消费。仅有绑定拒绝时上层 UNKNOWN。局部合格记录固定，不能当成当前接纳完成；接纳下游独立历史复查的拒绝也不改写已提交的旧快照。 |
| 缺证、无法验证摘要或证据损坏 | 统一登记 `EVIDENCE_UNVERIFIED`，细分 missing / invalid；work FAILED，候选 QUARANTINED，业务 UNKNOWN。可确认是基础设施在途不可用时按恢复账先隔离，无法结算走 INTERRUPTED，不能伪造业务反证。 |
| 有可信独立业务 FAIL | work FAILED，候选 REJECTED；局部 FAIL 和真实证据分别保留，沿已有获准的责任路径回流。 |
| 未执行取消或模型 stop | work CANCELLED，记取消来源及原因与已发生实耗；无前候选时不创建候选、局检或后轮；已有未接纳候选只保留诊断并撤出当前消费。没有独立反证则 UNKNOWN，不创建失败回流。授权重派另用新 work，满足「L1 反馈与后轮原因」。 |

局检状态、候选接纳和工单结算均用各自的持久回执；终态保留原历史。候选可经历 `RECORDED -> ACCEPTED/REJECTED/QUARANTINED`，接受后若版本推进由当前视图判失效。L3 局部验证结束与根组合是两次门禁，组合拒绝不倒改已提交的独立局部验证。

### L3 组合业务判定

覆盖 L3-D01、L3-D05、L3-D12。既有「L3 部分结果」里的合法局部终态可展示同版且已独立通过的 L3 叶证据；该叶的 `local_outputs` 须来自同一已核验工件。没有现行图验证证据时该叶产物不可作为组合接线的输入或根关闭的依据。合法局检叶可以出现在根未闭合的部分结果中；若要求实际接线消费该产物，拒绝该组合输入。CANCELLED、未验收 DONE 或无可信证据不满足局部终态门禁。受理前的越权、错接、版本不符、作用域冲突等按既有门禁拒绝。

| 已受理组合的根门禁 | 整体验证 | 原始义务核对 | 业务结果与后续 |
|---|---|---|---|
| 未闭合 | 任意 | 任意 | UNKNOWN，要求既有 `partial_result`，根原因为 `root_not_closed`；分别保存现有反证及未关闭义务。 |
| 已闭合 | 独立 FAIL | 任意 | FAIL，以整体验证反证为主要结算原因；已有义务反证同时保留。 |
| 已闭合 | 独立 PASS 或缺证 | 有独立 FAIL | FAIL，以对应原始义务反证作为主要依据。 |
| 已闭合 | 独立 PASS | 所有原始义务核对通过 | PASS，`root_business_pass=true`。 |
| 已闭合 | 缺证且无反证，或独立 PASS | 其余组合（含任一必要门禁缺证） | UNKNOWN，分别记录缺整体验证、缺原始义务证据或两者，根未闭合专用部分结果字段禁用。 |

本表对核对端实际产出的结果排序；`L3-D14` 的目标义务 ID/聚合方案仍待 A2 确认，历史不完备映射不能补成 PASS，也不能当作独立反证。组合结果使用按 `overall_status` 的闭合 Schema：PASS 必含可信根、整体验证与义务核对引用，禁用失败和缺证分支；FAIL 必含 `primary_failure` 与非空 `failures`，每条按 `global`（引用该全局检查及其证据）或 `original_obligation`（引用对应义务、核对记录及该义务独立证据）选择分支。各分支必填可信责任定位和本项证据引用，`global` 缺定位按 A2 默认根，义务定位由当前契约和核对记录提供。UNKNOWN 必含缺证原因，根未闭合分支仍可携带已证明的局部反证供诊断。允许记录多条结论，回流不能借用其他分支的证据。是否能自动派发回流按现行责任授权，新增归因政策见待确认节。

组合以任务、调用、固定图版本和规范化输入识别幂等回执。先鉴权、查已有调用；无旧记录走当前版本默认和校验。已有记录且当前图仍为原版本时，完全相同只读重放；内容不同冲突拒绝。当前图已变时，省略版本或试图用旧调用当前执行均返回 `STALE_COMPOSITION`，新执行须新调用并按现行版本重验。鉴权后显式请求原版本（含原调用与相同规范化载荷）可查看历史回执，必须标记历史，只用于对账，禁止更新当前图、结算、依赖就绪或导出。显式原版本的输入冲突仍拒绝。

### L3 回流责任（待确认）

L3-D06（CI-06/12，CA-04/08）。**待确认建议**：内部回流用闭合 `failure_class` 分支，目标由 Runtime 派生。局部行为独立反证用 `behavior -> L2`；可证实是义务划分或契约失配用 `requirement -> L1`；已证实缺少可合法取得的上下文用 `context -> L0`，业务仍按证据判 UNKNOWN，前置 L2/Runtime 实际挂起缺口才可派 L0。夹具故障、工具/基础设施故障和授权拒绝分别诊断，不直接映射为业务反证或 context。每分支必填 `responsible_node_id`、`source_work_ref`、版本、相应非空 `failure_evidence_refs`；context 另须有效缺口引用，其证据证明缺口而非业务失败。局部回流指当前工作节点；只有可信检查能定位契约责任时才可指其可达责任节点或祖先。组合反证按经核实的原因分类，无法归因保留原业务反证和诊断定位（整体验证无定位时记录根），暂停自动派给任一角色。批准前沿用现有门禁和已证实的局部回流，禁止扩大责任或投影边界。

### OR 选择与组合范围（待确认）

L2-D18（CI-02/03，CA-02/04/06）和 L3-D07（CI-05/12，CA-06）。**待确认建议**分两部分。

- 选择：OR 义务关闭时，在当前图版本有且只有一个已明确接纳的有效替代。Runtime 发现零个有效替代时保留未闭合；唯一有效时从可信图与证据派生，多个有效但没有已授权选择，或同时声明多个生效选择时，拒绝关闭并保留各候选及独立验证记录。有符合门禁的单一选择时，其他候选仍保留各自历史证据，无当前 OR 完成或消费效力。A5 定义候选的结构出处与修订失效边界；生效选择的责任及凭证仍随本项待确认，禁止按第一个证据或列表顺序选。
- 组合：贡献集合为必需 AND 分支、每项 OR 的已选择分支及其真实端口依赖闭包中所需且有现行证据的节点。未选替代不要求供应该 OR 的产物；若该节点另有已验证、已授权且现行的实际依赖消费，仍须履行那条边的产物义务。可信组合 Schema 中 OR 关闭分支要求 `selected_child_id` 与图/证据引用，未决分支禁用有效选择字段并要求原因；实际贡献端口清单由 Runtime 编译为必需工件键，未参与的 OR 产物只可作为历史诊断保存。对每个节点，有效读/写集合分别为现行节点声明的范围与可信工件实际访问并集，且分别受原局部契约和继承授权约束；对两个贡献节点，写写交集拒绝，写读交集只有被真实端口依赖绑定、匹配生产工件及版本且读方获准时才允许（两方向均复查）。依赖闭包提供可追溯边，不能自行授予权限。实际访问与工件声明不符则拒绝。

批准前，歧义选择及依赖共享或替代产物义务的新增组合规则保持暂停。既有授权和证据按本文件 A4 章节复核，结构及修订按 A5 条款，原 AND/OR 义务和独立验收继续生效。

## A4 证据、继承与审计

下列为目标 Runtime 内部信封，沿用 A2 角色 wire 与 A3 生命周期。信封对象闭合；分支按 `kind`、动作/阶段和状态用互斥 Schema 表达，引用、枚举、必填和禁用项在写入时检查。跨记录来源、版本、权限、等值和状态由 Runtime 在实际消费前复核。下文「独立」沿用 CA-06/09 的隔离和审查要求。

### 工件信封与引用

| 类型 | 生产者和校验责任 |
|---|---|
| `request/projection`、`raw_output`、`adapted_proposal`、`output`、`graph_diff` | Runtime 记录真实发送和接收载荷，适配器提供版本和转换映射，接纳者核对原回包、适配载荷、所接纳输出和版本差异。模型只产候选内容。 |
| `validator`、`checker` | 冻结验证器或已登记独立 checker 生成实际结果；Runtime 负责由受信执行路径物化、核身份、检查范围、被检摘要及 verdict，门禁消费时再检适用性。 |
| `observation/source_inheritance/authorization` | 已登记项目来源、获准调查适配器或经授权事实提供者产原件，可信授权方产 grant；Runtime 从可读记录派生观察和继承决议，核查真实权限与范围。 |
| `implementation/patch/composition/delivery` | 获准执行适配器产生真实制品；Runtime 绑定执行输入、候选及图快照，L3/组合接纳在提交前核对引用、实际端口和范围。 |

工件以 `schema_version, kind, binding, producer, payload` 为最小信封；`binding` 必含 `run_id/task_id/node_id/graph_revision/node_version`，涉及工单或调用时分别必含 `work_item_id/invocation_id`，形成候选时必含 `candidate_id`，请求分支必含 `request_id`。根工件使用真实根节点。派生工件必含非空 `input_refs` 和 `inheritance_ref`；原始入口使用已核实的来源/权限登记，不能填伪造上游。检查工件还须满足下节的检查信封。 `producer` 记录已验证的生产者类别、身份和版本，检查、适配及外部来源按所属分支记录可复核的执行、登记或认证凭证；有版本的执行入口不可省略版本。

JSON 工件使用 `data_factory/common/schema.py::canonical/digest`：拒绝重复键及非有限数，键排序、无多余空白、保留数组顺序且按原 Unicode 字段和值（UTF-8，孤立 surrogate 按现有转义），对完整规范化信封计算 SHA-256 小写 64 位十六进制。散列用途靠信封版本和 kind 区分；摘要不授予读权。已登记的非 JSON 字节制品经授权制品读取器取得原始字节并核对其登记 SHA-256、长度和媒体类型；信封规范化摘要另存。新证据引用使用可由受控 Store 解析的工件 ID，L1/L2 接纳在索引/事件中登记 kind、ref 和绑定。当前证据入口不以 `l1-decomp:<digest>/...`、`l2:<digest>` 的前缀或任意 URI 代替读取验证；历史解析器可核历史格式，缺上下文不得当现行证明。

消费者先用可信目录和调用权限约束读取，再比较种类、摘要、可信生产者、原生产绑定、当前获准使用路径与版本。串任务始终拒绝；同任务跨节点只允许显式批准且现行的依赖等引用路径，按原生产者端口和当前消费工单核对，历史记录不用于当前消费。引用无法读取、损坏、越权或错绑定时，接纳失败，适用业务按 A3 保留 UNKNOWN；已有独立反证按其原绑定保存。诊断句柄、证据 ID 和检查定位作用分开。发布工件引用与状态/事件在同一提交边界对账，失败不得留下可消费的半写记录，重试按原身份回执。

### L1 提案绑定与工件

L1 的输入投影、原始提案、机械适配输出、接纳结果和结构 validator 分别物化。结构 validator 绑定实际检查、结果和提案摘要，不代表业务验收。接纳输出附前后快照与真实差异；拒绝保留当时上下文、阶段化拒绝原因、可保留原件/脱敏回执。 `apply_local` 核对已受理 L2 `PROPOSED` 的可读原始提案和适配结果、真实 L2 调用/候选、父节点和现行图/节点版本；所提交内容必与同版机械适配结果规范化等值，契约变更须满足现有 L1 确认。记录 Runtime 接纳事件与图差异（前后版本、节点/边/义务变动及提案工件），不能为 L2 局部提案补造 L1 模型回包或轮次。局部接纳只应用契约范围内的新拆分；契约变更及已有结构修订由 A5 的 L1 修订入口接纳。

新入口的 legacy atomicity 字符串/null 仅为从可信评估派生给兼容处理器的适配字段，原始提交无权填充可信证据。旧接口如仍可参与当前图写入，限经过认证的内部适配入口，且须绑定可读且许可使用的原子性证据或明确缺证；裸字符串由接纳者不得作为可信证明。历史轨迹照原规则读取、保留原判定。该证据门禁与下节待确认的评分/裁决语义分别处理。

### 原子性裁决（待确认）

R-D06 · CI-02/08、CA-01/03/06。**待确认建议**：L1 提出拆分、原子性与职责判断，独立登记的评估方为四项提供可核对证据，Runtime 机械裁定当前入口是否满足证据充分性。四项是 `local_responsibility`（单一局部责任与义务覆盖）、`bounded_context`（所需事实/读范围可界定）、`separable_contract`（可单独陈述并组合的端口及依赖）、`independently_verifiable`（可执行或可独立核验的方法）。候选的文字说明只能作评估材料。

拟议信封使用 `l1_child_evidence_key` 的 SHA-256（以 `canonical` 计算 `[task_id,parent_id,graph_revision,alias,完整 split]`），并单独绑定父节点版本、提案工件、评估者身份和评估方法版本。必含四个上述键；每键按 `verdict` 分支，PASS/FAIL 必有可读且绑定该判据的 `evidence_ref`，UNKNOWN 必有 `reason_code`，禁用 PASS/FAIL 证明字段。唯一无冲突的适用 PASS 齐四项才可作为可信原子凭证；部分/无证、过期、值冲突不能取得当前原子凭证，冲突保留原记录并隔离，不能据缺证推出业务反证或强制拆分。自主粒度、局部直入和后续修订语义沿既有门禁；直入的根原子证据绑定原根契约，不能复用不相关的子证据。

备选是 L1 判断具有语义决策效力，独立方只逐项核准外部证据与反证；此法保留更多 L1 裁量，但需要明定矛盾时哪类入口可继续，且仍须满足全部既有独立门槛。推荐前一方案是为了使证据充分性有限可判定，同时保留 L1 作为原始决定的出处。两种方案均需明确 CI-02 的批准范围。批准前不启用新四项裁决、强制分解或新增拒绝/直入政策，继续执行现有可信原子性门禁和兼容边界。A5 的结构接纳和另行待确认的 L1-D03 撤回权限见下文。

### Primitive 选择与冻结行为

Runtime 持有可信 allowlist，使用任务、节点、节点版本定位；记录还绑定生效授权/策略版本和准入登记快照。每个候选键唯一，对应现行已准入的 Primitive、获准 provider 身份、正整数 `provider_revision` 和可读授权/准入记录。候选未知、重复、准入缺失、授权或版本错配时拒绝登记/使用。版本从冻结 linker 的可信 provider 登记取值并与实际绑定精确比对；只有正整数或非空值不足以证明授权。未启用的候选、演示安装、缺少已验证 revision 的绑定不能取得该路径的行为凭证。此约束不更改冻结对象或准入决议。

Runtime 可将全部当前允许候选或受信调用方显式请求的唯一子集投影，未知或越权的请求显式拒绝，模型只能选择实投影枚举，禁用模型自填 provider 或 revision。 `plan/behavior/bind` 可带唯一列表 `primitives`，其余动作禁用。 `behavior` 省略时由冻结有效视图派生实际集合；显式出现（含空数组）时要求与实际使用精确同集，并在授权/投影集合内。 `plan/bind` 的列表只作候选声明，消费需由真实绑定或独立证据另证。可信验证回执要求 `selection_mode=derived|declared`；两分支必含实际使用、provider 绑定和准入快照引用，显式分支另必含 `selected_primitives`，派生分支禁用该字段。图修订不自动延续授权，重用时复核节点版本、当前准入和 provider；任何相关变化须刷新投影和验证。

Runtime 在 `RecursiveRuntime._check_behavior` 所属边界调用冻结 `behavior_proto.validator.validate(bundle, allowed_writes=现行授权写范围, semantic_kernel=True)`，只接收结构化 bundle，要求 `gates.enter_behavior == "PASS"`、`effective_view` 非空、现行 Primitive/权限核对通过。保存 bundle 和冻结报告信封及其绑定。独立业务检查另按已批准工单完成，语义 PASS 只作为其前置凭证。L3 领取时读取 `behavior_ref/semantic_ref/validator_refs`、接纳回执和授权工单，核对绑定、冻结验证版本、适用检查及权限；现行证明仍有效时引用原报告，不能确认时经同一冻结门禁重验或拒绝。冻结 BIR/BCS/Primitive 内容、兼容解释与覆盖口径均沿原标准。

### 检查、实际消费与 L3 证据

L1 只验证方法声明、检查身份及端口/义务引用形状。NodeGraph 校对结构、责任和边；L2/L3 和独立检查适配器对实际方法的可核验性、执行和判定取证。 `uses` 为候选声明，未声明不证明未使用。Runtime 保留原声明，从可信执行轨迹、冻结可判定绑定或独立检查取得实耗端口、生产制品摘要和版本；实际消费须对应现行授权边，与声明冲突拒绝。静态形状、计划文本及只声明了就绪端口都不能证明真实消费。要求消费证据的门禁缺证时不通过。

沿用 A3 的 `check_execution`、`checks` 和 STOP/TYPED_HOLE 条件。独立适配器为每个检查结果记录登记的 checker 身份/版本、执行标识及环境引用、实际被检输入/产物摘要、有效工单/节点/图和检查键；Runtime 认证产出路径，逐条读证明并匹配被检工件、判定及适用范围。 `evidence_ref` 在 PASS/FAIL 分支必填且须解析为有真实执行结果的工件，UNKNOWN 要求原因且只可引用可核实诊断。工具调用失败、不可读引用或摘要/权限不符不能作为业务 FAIL。Runtime 从现行契约编译适用键集；未知、重复、伪造检查或错绑定拒绝接纳为可信结果。缺少必要键、检查为空或仅部分 PASS 时不能关闭或派实现；可核实的适用 FAIL 按 A3 回流，无独立反证时 UNKNOWN。NOT_RUN 不创建新检查引用。现行独立证据与历史诊断可以同时保留，消费效力分别核验。

L3 领取及提交均经 Runtime 证据解析门禁，直接调用组件同样必须使用该门禁或由受信内部路径提供现行已核回执。下列引用具证据效力，须实际可读、匹配信封及权限：`behavior_ref/semantic_ref/behavior_evidence_refs`、实现工单与 `authority_ref`、基础制品/补丁/实际执行产物及 `artifact_refs`、局部和根 `check_refs`、validator/组合接纳及交付引用。补丁分支核实对授权基础制品和范围应用所得产物；lowering 核对已登记执行者、输入行为和实际产物。局检绑定该次候选与受检产物，在接纳提交前按当前节点 `NodeEvidence.outputs` 的发布规则对齐同一产物与端口；现行图发布/组合时再次核查。失败回流只引用适用独立反证。纯展示或历史诊断句柄可不解析底层私有工件，由受限登记联接；无证据、关闭或执行权。

根整体验证由获准且独立于生成者的执行者对实际被组合根工件运行，绑定组合工单/图版本、贡献端口与工件摘要、实际根产物摘要及检查集。Schema 按 A3 的执行分支表达：EXECUTED 要求非空 `check_refs`、可读检查回执及根绑定；NOT_RUN 要求原因、禁用新 `check_refs/passed`。内部汇总若保留 `passed` 字段，只可在 EXECUTED 分支由 Runtime 派生，true 要求全部适用根检查有可信 PASS，false 对应已核实的适用 FAIL；其余用 UNKNOWN 并禁用该布尔。 `local_passed/global_passed` 调用参数和形如 `checker:...` 的引用不具独立证据效力。根义务、根判定与回流继续按 A2/A3，L3-D14 和 L3-D06 保持待确认。

### 来源信封与消费门禁

Runtime 生成 `source_inheritance` 工件；每个消费或派生记录绑定 `inheritance_ref`，并保存实际使用的 `source_refs`（非空、去重、原字符串排序）及生效权限判定引用。内部 `source_metadata` 逐条覆盖每个实际来源且键唯一。 `source_ref` 由可信目录在来源域内唯一登记，当前记录包含其类别、受控读取入口及不可变版本/摘要；相同内容摘要不能替代来源身份。信封如下。

| 分支或字段 | 条件 |
|---|---|
| 每个来源 | 必填 `source_ref, source_kind, source_snapshot_ref, license_status, permission_status, contamination_status, training_prohibited`；来源快照及原禁训决议必须可追溯。 |
| 许可/授权已登记 | 相应状态为 `recorded` 时分别必填原登记值 `license`、`permissions` 和各自依据引用；值类型沿用登记定义。 `missing` 禁用对应字段。可审核地确定限制时按原限制执行；无合法用途/许可或无法确定权限时不得用该来源供事实、执行或发布。 |
| 污染 | 状态为 `clear`、`restricted` 或 `unknown`，有已登记判定的前两项须有 `contamination_ref`。保留集、污染、禁训和不可公开限制沿原来源传播；缺证或冲突不得作为已清洁。 |
| 派生与诊断 | 可消费分支必含 `inheritance_ref`、非空 `source_refs`、已生效的 `permission_ref`。拒绝/无可采纳来源分支要求原因，禁用可消费证书；可记仅用于审计的查询/授权拒绝回执。 |

来源沿实际使用的输入、工具、人工答复、提案/反馈、实现和检查证据保留，不根据产物内容猜测血缘。每个派生工件核对来源与直接可信输入的关系；权限按当前角色/用途、父范围和各来源有效授权交集，许可约束全部保留并逐一检查，授权不能由结果自行扩大。污染与禁训限制取任何一上游的禁止或隔离结果；已存在的历史限制不得清除。重复来源且同一快照和同一元数据可合并；同一来源的元数据、许可或权限冲突须登记并隔离，得到登记方可核的新决议才可用于新记录；旧记录及理由保留。无源或许可冲突时暂停受影响消费，报告未知或隔离缘由。

L1 提案、已受理输出、反馈及相关事件记录该信封或其经核引用；Runtime 按真实生产路径注入、复核来源及现行接纳/读范围，必要时只投影公开诊断。L3 在领取、局部候选接纳、组合绑定及交付前逐层查工单授权、行为、输入、执行/检查制品与输出信封的来源和限制，合并实际读写与合法契约范围，组合不自行赋权。隔离导出发布端与参考消费者逐行对账实际工件、历史可见快照与当下发布授权、来源/许可/污染及禁训继承；导出行承载方式和监督/分组规则交 A6（NE:D-10 等）。缺祖先证据的历史按原版存档，诊断不能补出训练资格。

### L0 步骤凭证与事实复核

`l0_answer` 仅负责模型 Schema 与观察选择的规范化。 `L0Recovery.respond` 是受理及唤醒边界，必须通过同一 Runtime 权威验证服务完成来源、grant 和真值核验；直调亦不能绕过。A2 的步骤形状按以下条件加固，A3 的顺序、拒绝码与事务继续适用。

- 每步绑定实际 request、task、node、work、调用与图/节点版本、事实名、事实类型、实际查询范围、策略/授权决议引用和真实结果回执。项目工件 `found` 须记录登记源、可读工件及摘要、可用事实/观察引用；`not_found` 只记录合法查询证据与原因，诊断引用不当作事实来源。鉴权先于读取。
- 工具完成分支必含工具身份及版本、真实 grant 引用、已验授权判定、规范化查询摘要、限定 scope、实际结果回执/摘要及对应观察引用列表。可回注分支列表非空且绑定实际源；无有效观察时禁用可消费引用。拒绝、不可用、错误仍记录合法的授权判定与审计原因，无实际执行时禁用执行结果/观察。工具结果只能继承登记的许可和权限。
- 人工答复须对应已登记且获准的澄清及原请求，绑定经认证的答复来源、原载荷摘要及事实键。未答复禁用观察和执行证明。观察的 `source_metadata` 由实际步骤或同一请求的可信人工答复投影，禁止通过调用参数覆盖；兼容字段若提供，须与派生原值严格一致。没有可用来源拒绝回注。

事实受理分支要求非空来源及继承凭证。 `facts` 是仅含 `requested_fact` 一键的闭合对象（由当前快照编译）；键下的值可为其登记允许的任意合法 JSON。要求至少一个许可可用且可读的真实来源，按 A2 canonical 比较已验证观察和提交值，采用一致的可信原值。同一查询有多个可信值冲突即保留缺口。未知键、缺失键或非法形状走 A3 的 `INVALID_FACT_PAYLOAD`；伪造来源、未绑定观察、许可/值不匹配走 `UNVERIFIED_FACT_SOURCE`，内部可记 A2 细因；过期按 A3 先拒绝。各拒绝均不写有效事实、不唤醒。

### 拒绝事件与保留

最小入口校验顺序为路由类型及身份形状、认证与能否绑定可信入口、A3 既定重放/时效判定、动作形状和证据/业务门禁。能绑定的调用即使内容非法也应有拒绝事件；业务/工单状态按各自门禁结算。调用前的 L2 投影拒绝绑定已存在的可信准备记录或 work，不虚构模型 invocation。L1 `REJECTED`、L2 `PROJECTION_REJECTED/SUBMISSION_REJECTED`、L3 `L3_REJECTED/COMPOSITION_REJECTED` 和 L0 A3 拒绝在其各自接口持久可查。所有绑定事件以 Runtime 派生的 `event_id, schema_version, recorded_at, entrypoint, stage, event_kind, decision, reason_code, run_id, task_id, node_id, graph_revision, node_version` 为最小字段，按实际角色、工单、调用、候选、请求增加 `role/work_item_id/invocation_id/candidate_id/request_id`；可信历史调用指向原绑定。已有工件和来源时记录相应可读引用、输入摘要、证据及许可快照引用。

不可认证或不能绑定可信入口的信封拒绝后进入隔离入口审计，持久保存 Runtime 生成的 ingress 关联 ID、时间、入口、阶段、拒绝类和安全计数，禁用 task/node/work/invocation 的假造键及用户原值。此类事件计入口拒绝分母，与绑定提案分母分别对账。对外按鉴权规则统一拒绝，避免泄露存在性。真实绑定的结构拒绝或证据拒绝事件须记录 `retention_status`：合法可保留原件分支要求隔离原件引用和范围受限的原始摘要、许可及保留策略引用；只可保留脱敏件时要求脱敏工件、其摘要、转换/省略理由及受限保留策略引用；无法安全保留内容时仅登记原因、分支与合法可留字段。按 A3 重放规则，完全相同的已受理记录返回原回执，身份冲突有拒绝审计，不能覆盖旧回执或重复计为独立模型决定。脱敏摘要仅可重放合法的脱敏载荷，不能追认原文完整对账。

原文、摘要和诊断按敏感级别隔离。原文只有已有授权的独立审查或证据管理域按任务、用途和许可读取；模型、运行诊断公开通道和导出消费者不能取原文审计件。凭证值、禁留内容和私有 oracle 不复制到 Runtime 日志或脱敏工件；必要时只保留审查域已有原件的受限定位或合法最小记录。保留期限/访问策略由显式可信配置或现行制度登记，并纳入证据清单；没有合法保留规则时仅保留合法最小事件，原文对账缺证按 CA-08 未证实。受验收或调查保留要求约束的原件须在合法期限内供授权审查；到期依既有治理流程处理、追加到期/撤权证明，不覆盖历史，不由该路径自动删除。拒绝记录保持可查；仅有摘要时缺少的原文、不可重放的部分和原因明示。

事件存储以 append-only 强制禁止已提交记录 UPDATE/DELETE，重复主键只返回完全一致的历史或拒绝冲突；授权变更、纠正、停用另写引用原事件的记录。成功状态与事件一起提交；拒绝不因业务事务回滚而遗失，拒绝回执与事件持久登记后返回。基础设施事故做到可对账，不能改写判定补事件。事件不可变不改变依法另行管理的隔离原件保留政策。

### 存储准入

本轮可信工件和持久的工作、候选、回流、组合及导出视图携带明确边界；`training_eligible=false`、`production_enabled=false`、正式导出关闭。JSON Schema 对实际使用的边界字段要求 `const:false`，记录写入层约束其不得为 true、null 或缺省成可训练/生产；已有列用等价 NOT NULL/CHECK 或受控事务写入约束，迁移、回放和直接写入均受约束，读视图覆写 false 不能代替存储验证。持久读回按原版本及真实边界值复核，出现缺失、冲突或历史没有足够准入证据只可隔离审计。兼容靠明确版本读取或追加当前受审凭证，旧记录保持原状；禁止通过迁移或复制补出训练资格。本轮扫描与隔离读回状态不是正式启用开关。

## A5 结构接纳与差异记录

### 结构入口与条件 Schema

R-D04、R-D05、L1-D02。目标模型 wire 统一为 `minari.role/2`。下表是对角色契约「三类入口」的编译规则；所有对象闭合。调用信封由 Runtime 绑定运行、任务、目标节点、工单、调用、候选、入口、图版本、节点版本、契约及投影引用。模型只看授权投影中的语义对象和局部引用。Runtime 依 A4 核验原始工件与机械适配等值，提交时对目标快照比对并交换，过期提交拒绝；经认证的同身份同内容重放返回原回执，内容冲突拒绝。历史回执的有效性与当前消费的版本、证据及权限分别复核。

| 入口 | 条件 Schema 与接纳产物 |
|---|---|
| 初始根拆解 | 模型输出闭合 `oneOf`，恰有 `split`（非空部件映射）或 `direct`（非空理由）。无修订字段；结构接纳回执必有提案、图差异及前后版本。 |
| 嵌套局部拆分 | 沿用 A2 的二种非变更 `propose` 分支。简写必含 `goal/checks`，可有 `scope`，禁用 `parts/contract_change`；显式分支必含非空 `parts`，禁用简写字段及 `contract_change`。局部接纳必有原 L2 提案、同版 PROPOSED 回执及其适配工件，禁用 L1 调用引用。A2 的第三种契约变更 `propose` 只产生待 L1 审核的记录。 |
| 契约或结构修订 | L1 输出恰有 `split`，载荷为下述修订对象，禁用 `direct` 和初拆部件映射形状。可信请求按触发原因分支。L2 契约变更必有已认证反馈、L2 提案、受理回执和 A3/A4 审查依据；独立结构反馈必有已认证反馈及绑定旧结构的现行检查引用；合法分解意图必有该意图的消费回执、原委派提案和现行非原子分解依据，目标必须是仍无孩子的已有委派子节点。后两支禁用 L2 提案字段，意图分支禁用反馈字段。接纳产物必有 L1 决定引用、原触发引用及图差异。 |

修订对象的 `retain`、`replace`、`append`、`remove` 四个分量均必填，可为空。 `retain` 为别名到旧孩子局部引用的映射；`replace` 为新别名到 `{child_ref, part}` 的映射，两字段必填；`append` 为新别名到部件的映射；`remove` 为唯一旧孩子局部引用列表。部件复用 L1 部件 Schema。三张映射共用别名命名空间，连线可以指向保留的生产者或同次修订中的新部件；保留子节点的原语义和接线由 Runtime 从快照载入。无旧孩子时涉及旧节点的操作 `retain/replace/remove` 必须为空，`append` 仍可用。旧引用及可选义务、端口、连线别名从有效局部投影编译其允许集合；Runtime 复查旧子节点覆盖恰好一次、别名无冲突、目标真的有权变更。子身份及版本均由 Runtime 分配，旧节点局部引用不能作为新身份。

修订对象的非空 `contract` 收窄补充键限 `goal`（细化目标）、`scope`（收窄读写）、`constraints`（新增约束）、`checks`（按原义务 ID 增补检查）。可信信封触发分支为契约变更时 `contract` 必填，纯结构反馈和分解意图分支禁用该字段；同时修结构可由同一契约变更分支提交。成员仍使用现行目标、范围、约束及检查形状；`scope` 未给分量沿用本节点原分量。Runtime 检查新增约束和检查与原契约相容，原义务、外部端口及授权边界守恒。重新分配或改变子节点内部接口用部件操作表达；触及目标外部可见端口或上层责任时只能交其拥有者在获准作用域内提出变更，未获合法接纳前拒绝本次提交。只有规范化后存在实质差异才推进图。

无子节点时，可信父契约的义务分支可用 `mode=OR`、`allocation=pending` 表达原始要求未分配，必有原义务 ID、要求和原检查引用列表，禁用替代清单及生效选择。这是 Runtime 的未分配契约记录，对模型仍投影为义务的要求与模式；保持未闭合，禁止直接当成已建图的 `Obligation.children`。结构接纳时，Runtime 依据保留映射和 `duties` 编译 `allocation=assigned` 记录，OR 必含至少两个唯一的当前替代引用，AND 必含所有分配的责任引用；禁用模型写入组合模式、分配状态或生效选择。原本由本节点承担的 AND 义务保持原有合法本地义务分支。重复、缺项和虚占义务按「依赖与目标判别」复查。L2 简写只能生成一个候选，遇待分配 OR 时须提交满足 OR 下限的显式部件。

`direct` 受理回执引用原决定和现行可信原子凭证；拒绝回执含原因，等待依赖的记录含阻断项，二者禁用成功接纳字段。合法外部入口引用实际来源及其可信契约或实现证据，禁用虚构的 L1 调用。Runtime 重查可见范围、依赖就绪、权限、工单和 A4 原子凭证，随后按角色契约直入。该处只消费既有凭证，R-D06 的拟议裁决算法及 L1-D03 的撤回机制均待确认。

旧 `minari.role/1` 和 RD-09/EXP-10 更早的 `{children, assignments}` wire 保留在明确标版的历史读取与既有隔离兼容入口。目标 wire 禁用这些旧键、未知版本和解析失败后的回退。保留同名内部结构或函数仅作机械接纳边界，输入须由唯一目标适配器和可信快照生成；旧回包不能混入目标修订或作为当前接纳证据。A4 的原始载荷、适配载荷、拒绝和版本证据继续留存。

### 图差异与失效

R-D05。Runtime 从被接纳的前后快照记录增删、替换对应、保留、责任与端口变化、受影响节点与工单及原因。当前图原子发布完整差异并登记必要失效，消费者在差异未结清时不得使用旧证据。新节点按证据与依赖进入当前状态，旧子树退出当前图，遗留工件和判定保留在原版本。沿真实端口依赖和责任关系重算消费闭包，含旧边及新边；校验、绑定、选择、候选、关闭证据及组合工件在影响范围内失去当前消费资格，受影响业务视图重新为 UNKNOWN，直到当前证据足够。受影响的活跃工作按 A3 记 STALE 或在授权撤销时记 CANCELLED，在途投递须结算并隔离旧结果；已结束工作保留当时结果。未受影响且节点版本、依赖、权限及证据仍有效的兄弟可继续，证据可在现有门禁下复用；过期的 L0 请求不因保留子树而恢复，L0-D05 的跨版本承接方案待确认。失效和复用都必须有快照证据。

L1-D03。批准前修订产物禁含执行撤回的状态字段；Runtime 遇到需要撤回当前可信原子凭证的提案，返回带原因的拒绝。待确认建议另用独立授权记录绑定目标契约、图和节点版本、原凭证、反证与授权者、审查方法和适用范围，撤回的接纳事件必须引用该记录及其差异和失效结果。撤回与后续接受拓扑分别验证；现有证据冲突按 A4 隔离，不把任何布尔位的原值改为撤回回执。

### 分解意图记录

L1-D08。Runtime 持久化 `intent_id`、运行/任务/节点身份、`node_version`、动作、创建时 `graph_revision`、来源接纳引用和当前状态。去重键为运行、任务、节点、节点版本和动作，创建图版本用于审计；父图推进后 Runtime 用现行版本和权限检查继续执行资格。该记录不进模型输出。

| 状态 | 状态相关字段及消费 |
|---|---|
| `PENDING` | 禁用结算字段和消费工单引用，可等待；恢复时再按当前快照核对。 |
| `CONSUMED` | 必含唯一工单引用、消费事件及当时现行图版本，禁用取消原因；终态只读。 |
| `CANCELLED` | 必含原因、触发事件或差异引用及结算时图版本，禁用消费工单引用；终态只读，保留原创建身份。 |

同一事务或等效可恢复提交内登记唯一工单绑定和 `CONSUMED` 回执；在重启恢复前有未决写入时先对账。取消与消费竞争按当前快照和已提交回执裁决。已消费的工作若再失效，仅更新工作与当前业务视图，意图保留已消费事实。

### 依赖与目标判别

L1-D10。部件输入以无兄弟消费、继承父输入、显式端口连线表达；没有兄弟消费时允许省略 `inputs`，有兄弟消费时相应目的端口的闭合记录四键 `from_child/output/duty/purpose` 必填。相同目的端口不可同时继承和连线；声明兄弟连线时，编译允许的生产者别名、生产端口和义务，并要求检查的 `uses` 覆盖该目的端口。父级聚合的读入按已声明组合端口绑定，条件要求消费端、生产端口与对应义务；允许完全独立的候选间缺省兄弟连线。Runtime 复核源端类型、目标输入、检查引用、权限、真实版本和无环性；实际读取后以独立执行或组合证据核对声明。继承边有多义务歧义仍依 R-D03 的待确认边界处理。虚构消费、用父子关系代替端口边、用未选择分支的产物充作已选替代的证明，均不能通过对应检查。

L1-D14。目标比较采用 Unicode NFC、完整大小写折叠、再次 NFC、首尾空白移除并折叠连续 Unicode 空白为单个空格；保留原文，标点与词序不改写，也不做跨语言翻译。按归一目标比较父子及同一父下的兄弟。Runtime 用有效读写范围集合、继承约束、端口与原义务的实际映射比较责任，忽略别名、索引、显示顺序和候选检查措辞。同文且有效责任相同直接拒绝；同文允许可核验的范围收窄或职责差异，范围必须在原授权内，且差异实际参与端口、义务或独立检查，单纯改路径名或枚举顺序不足。兄弟间可重叠的范围仍须通过真实接线、冲突和权限门禁。OR 从结构去重后至少有两个有效候选；同义改写、同文但伪造差异、虚假节点或替代无法独立成立由独立语义审查识别。结构检查通过仅说明声明可受理，语义缺证保留未证实。

## A6 训练数据记录与导出 Schema

本节是独立于 `minari.role/2` 的训练数据记录契约，不替代角色 wire，也不把现实现 `rd10-node-view-0.1` / `rd10-node-export-0.1` 的字段当成设计真源。以下对象均闭合；未列分支字段禁用，条件必填用互斥 `oneOf` 或等价 `if/then/else` 表达，跨记录/跨实体状态再由 Runtime 复核。A6 目标 Schema 的确切字面版本号、canonical/digest 编码、路径与标签常量的序列化登记由 `NE:D-14` 工程细节固定；本单规定其字段、分支、唯一性及不可变语义。当前所有导出行仍 `training_eligible=false`、`production_enabled=false`、`formal_export=false`，正式训练/生产/导出关闭。

### 版本化角色监督行（NE:D-04）

A6 目标保留行是闭合对象，公共必填字段为：`schema_version`、`record_kind="row"`、`export_id`、`bundle_id`、身份作用域（`run_id`、稳定 `source_store_id`、`root_task_id`、`node_id`、`graph_revision`、`node_version`、`work_item_id`）、角色动作身份（`role`、`row_kind`、`round`、`attempt`、`invocation_id`、`call_id`、`candidate_id`、`action_ref`）、分组（`group_id`、`group_split`、`group_basis`）、实际记录（`input`、`output`、条件 `feedback`、`validator`、`validator_refs`、`evidence_refs`、`source_inheritance`）、监督与结论（`origin_class`、`supervision`、`loss_policy`、`outcome`）、`audit` 与三个否定边界。`audit` 只放运行/模型/模板/tokenizer/版本/摘要/时间等审计字段，不进入 `input` 或损失目标。

`role` 与 `row_kind` 使用闭合互斥枚举：L0 为 `l0_lookup`/`l0_observation_ref`/`l0_clarify`/`l0_stop`（旧 `l0_fact` 只在历史解析器识别，Runtime 事实回复归排除）；L1 为 `l1_split`/`l1_direct`/`l1_revision`；L2 为 `l2_ask`/`l2_propose`/`l2_plan`/`l2_behavior`/`l2_bind`/`l2_stop`/`l2_typed_hole`；L3 为 `l3_implement`/`l3_stop`。`action_ref` 绑定真实调用/输出工件，`candidate_id` 在存在真实模型候选时必填，不能由导出器新造；没有实际模型动作的 Runtime 恢复记录只能作为排除记录（`no_role_model_output`）及其证据，不得伪装成角色模型行。

各行恰有与 role 对应的 `l0/l1/l2/l3` 闭合对象。以下表中未标为可选或条件的字段必填。L1–L3 的 `round/attempt` 为正整数，L0 按专节；无法核验公共身份且无历史专用分支时写排除。行的 `row_kind` 由登记 wire 动作及入口共同派生，不能由 Runtime 候选或运行阶段反推模型动作。

| 角色对象 | 字段与可执行条件 |
|---|---|
| L0 | 见专节；`validator.kind="l0_recovery_trace"`。 |
| L1 | `entry`、`projection_ref`、`raw_decision_ref`、`decision_receipt_ref`、`decision_status`（`accepted/rejected/waiting`）。`initial_root` 只配 split/direct；`revision` 只配 revision，必填 `trigger_ref` 指 A5 对应入口回执。有实际适配才必填 `adapted_ref`。接纳 split/revision 必须同时有 `graph_before_ref/graph_after_ref/graph_diff_ref`，接纳 direct 必填 `atomicity_ref`；其余分支禁用上述成功字段。 |
| L2 | `projection_ref/contract_ref/projection_digest/projection_mode`，模式取 `recursive/non_recursive`；前者要求 `input.visible.local_results`，后者禁用。独立检查有 PASS/FAIL 时 `validator_refs` 非空，NOT_RUN 可为空并记录原因。关闭、业务状态和验证结论均由 Runtime 复核原证据。 |
| L3 | `implementation_order_ref/behavior_ref/artifact_kind/authority_ref/read_scope/write_scope`。实际产生候选时 `candidate_ref` 必填；存在实际产物时按已登记工件类型要求 `patch_refs` 或 `artifact_refs`，停止且无产物时禁用。局部检查执行时以 `validator_refs` 绑定原记录。重实现及首次直入按反馈章节分支。 |

`supervision` 必填 `eligible`；仅正向候选要求 `target="output.raw"`，其余分支 `eligible=false` 且禁用目标。这里的 eligible 表示角色证据可描述为候选，当前 `training_eligible=false`，不决定候选的对外可见性。

`validator` 是闭合条件对象：`kind` 取值 `l1_decomposition_admission`、`l2_independent_checks`、`l3_independent_local_checks`、`l0_recovery_trace`；`verdict` 只能是 `PASS`、`FAIL`、`UNKNOWN`、`NOT_RUN`。`PASS`/`FAIL` 必填非空 `evidence_refs`，绑定本动作/版本；`UNKNOWN` 必填 `reason_code` 和执行回执 `execution_ref`，可有获准诊断引用，禁用作为 PASS/FAIL 的 `evidence_refs`；`NOT_RUN` 必填 `reason_code` 并禁用本次检查证据。L1/L2/L3 分别约束到同角色 validator.kind。评估者/验证器身份与独立性随引用或 `audit` 保存。L0 恢复 trace 的 `PASS` 只表示实际恢复链与动作绑定通过核验，不冒充 L1–L3 独立业务验证器。

监督条件同时满足时才可令 `supervision.eligible=true`、`outcome.label="positive_candidate"`、`outcome.positive_candidate=true`：无隔离条件；`origin_class="autonomous_model"` 且确为模型实际输出；历史 `input` 与原始请求工件一致、`output.raw` 与原始响应一致；角色必填证据与独立 validator/接纳/关闭条件齐全；反馈链合法；来源继承满足逐行限制；不属于固定模板控制、脚本/Mock、人工填充、Runtime 确定性值或保留集。`origin_class` 闭合枚举为 `autonomous_model`、`deterministic_runtime`、`fixed_template_control`、`scripted_or_mock`、`human_filled`、`unknown`。正候选分支在 Schema 内强制该枚举、`validator.verdict="PASS"`、`source_inheritance.status="verified"`、`group_basis.basis_complete=true` 及角色证据分支；独立性、实际绑定与授权由 Runtime 复核。仅 `autonomous_model` 可进入正向候选；固定模板对照（含 15 题固定模板轨迹）与其余来源保留作隔离审计/对照，不生成正向监督；L1 分解和修订监督保留为隔离证据，禁止进入正式自主分解训练集。固定拓扑、固定状态流、事后拼装与整题 PASS 均不能满足角色自主出处。

参考验证器（A6 reference validator）必须只读地校验：闭合字段与行 Schema 版本；role/row_kind 分支；各角色必填与条件禁用/必填；round/attempt、前驱反馈与 `change_kind` 一致性；`label`/`positive_candidate`/`supervision.eligible` 双向一致；输入/审计/掩码、来源继承、分组 basis/split、ID 重算及唯一性；与 manifest、分母对账、扫描证明的交叉一致性。验证器返回机器可读错误列表，不修补、不补齐、不降级字段；结构校验通过不等于语义正确，业务/角色语义须由独立证据另行验证。参考验证器对 `training_eligible=false` 的记录只验证隔离审计包；候选读回另受 NE:D-01 的待确认范围约束。

### 标签、outcome 与校验分支（NE:D-02）

`outcome` 为闭合对象，必填 `label`、`positive_candidate`、`reason_codes`、`scope`（`role_action` 或 `root_task`）。`label` 取值与优先级固定为：`quarantine` > 本作用域独立 `FAIL`（根作用域行可为 `negative_task_failure`，其余为 `negative_local_failure`）> 完整角色 `PASS` 的 `positive_candidate` > 无角色结论时按 A3 已受理结算映射（`STOPPED_BUDGET → stopped_budget`、`STOPPED_NO_PROGRESS → stopped_no_progress`、`STOPPED/CANCELLED → stopped`、`INTERRUPTED → interrupted`） > `unverified` > `diagnostic_gap` > `unknown`。优先规则只用于同一作用域同时满足多类证据时的确定性归类；已有完整独立角色结论不因后续任务停止/中断被覆盖，根任务结论不传播到局部行。

| label 分支 | Schema 条件 |
|---|---|
| `positive_candidate` | `positive_candidate=true`、`scope="role_action"`、`reason_codes=[]`；`validator.verdict="PASS"` 且角色监督/来源条件全通过；`supervision.eligible=true`；`loss_policy.loss_applicable` 当前预览分支固定 `false`，正式分支仅在另行准入后可为真。 |
| `negative_local_failure` | `positive_candidate=false`、`scope="role_action"`；`validator.verdict="FAIL"` 且有本行独立反证 `evidence_refs` 非空、原因码非空；禁止用根失败/任务非 PASS 补证。 |
| `negative_task_failure` | `positive_candidate=false`、`scope="root_task"`；仅限根任务作用域行，必须绑定独立根级反证及本行适用的 `validator.evidence_refs`，且 `validator.verdict="FAIL"`；不得作为子节点或同任务其他行的默认标签。 |
| `quarantine` | `positive_candidate=false`、`reason_codes` 非空且为该分支登记的原因码（来源/许可/污染/禁训/保留集、越权、扫描、版本、完整性、模板/脚本/人工填充、证据冲突等）；其他正监督标志禁用或为 false。 |
| `stopped_budget`/`stopped_no_progress`/`stopped`/`interrupted` | `positive_candidate=false`；必填对应 `stop_reason_code` 与 `stop_evidence_ref`，禁用业务 `FAIL` 证据；预算/无进展/普通停止/中断互斥。 |
| `diagnostic_gap`/`unverified`/`unknown` | `positive_candidate=false`；`diagnostic_gap` 必填实际缺口凭证与原因，`unverified` 必填 `NOT_RUN`/缺失/不可读/未独立复核原因，`unknown` 必填已执行 `UNKNOWN` 或部分结果原因；三者均禁用 `FAIL` 结论字段。 |

`outcome.task_outcome` 可保留为审计快照（`PASS/FAIL/UNKNOWN/NOT_APPLICABLE`），但不触发标签分支。`positive_candidate=true` 当且仅当 `label="positive_candidate"`；无效组合由参考验证器拒绝。`quarantine` 行仍保留原始动作与证据，供隔离审计和 CA-08 分母，不计入预览正候选或正式训练。所有非正候选行即使结构完整，也不得被映射为负训练标签或强行补损失。

### 实际可见输入、输出与掩码（NE:D-12）

`input` 是只含模型实际可见内容的闭合对象，必填 `system`、`visible`、`tools`：`system` 是实际渲染并发送的完整 system 字符串（若输出 Schema 被拼入 system，也算入其中）；`visible` 是该次请求实际发送的角色可见语义对象；`tools` 是实际展示给模型的工具定义列表，无工具时为空数组。除此之外 `input` 无字段：模型/后端/任务/节点/图版本/工单/调用/tokenizer/模板版本/输出 Schema 单独摘要/请求与响应工件引用/时间/token 计量全部放在 `audit`，不得进入模型输入或作为模型监督。`audit` 必填真实 `request_ref/response_ref`、请求与响应摘要、来源 registry 项及版本或指纹、可见权限快照引用及发布回执。模型、后端、模板、tokenizer 若有记录使用真值；历史缺失则记原因，不补造。独立传递的输出 Schema 在原请求工件及获准审计引用中核查，存在即要求对应引用及摘要，没发送则禁用。原件或权限缺证不能发布完整行。

以下目标 wire 形状按 A2/A5 入口编译；历史请求按来源注册项的原始形状校验及保留，缺字段不得补写。各分支仅接受授权且实际发送的字段。

| 角色 `visible` 闭合键 | 条件与禁止项 |
|---|---|
| L1 | 初拆为 `requirements/constraints/scope/inputs/outputs/obligations`；A5 修订为当次局部契约、可操作旧引用/回退与合法反馈。不得含全局树、隐藏答案、相邻分支内部资料或事后才取得的字段。 |
| L2 | `goal/applicable_obligations/boundary/dependencies/primitive_refs`，按分支出现 `feedback`，递归模式必填 `local_results`、非递归模式禁用；不得含完整需求、全局图、无关兄弟、过期/未来工件或私有 oracle。 |
| L3 | `goal/behavior/boundary/artifact_kind/dependencies/local_checks`，按条件出现 `implementation_contract` 与合法 `feedback`；不得含根方案、隐藏测试、无关兄弟产物或超出实现工单的上下文。 |
| L0 | `question/requested_fact/lookup_status` 始终必填；`found` 必填 `observation` 并禁用 `visible.tools`；`pending/not_found/conflict/denied/unavailable/error` 禁用观察，实际有可选合法工具时必填非空唯一的 `visible.tools`；不得含未授权工具名、拒绝详情、其他节点事实或 Runtime 内部 grant 字段。 |

`output` 为闭合对象 `{raw, adapted?}`：`raw` 是实际原始模型响应（闭环解析后的等价值，附原始响应引用可核对），`adapted` 是机械适配输出，只能作对账，不得替代 `raw` 成为监督目标。有目标描述的候选行，其 `supervision.target` 固定指向 `output.raw` 中模型生成的动作/文本；`evidence_refs`、`audit`、validator 结论、工具观察、Runtime 生成的结构或 L0 确定性事实答复都不能成为模型标签。

`loss_policy` 闭合且必填 `policy_version/system_masked/special_tokens_masked/masked_segments/supervised_segments/loss_applicable`。当前所有保留行固定 `system_masked=true`、`special_tokens_masked=true`、`loss_applicable=false`、`supervised_segments=[]`，禁用 token 掩码产物引用；排除记录禁用整个对象。`masked_segments` 为固定集合 `system/visible/tools/output_schema/audit/validator/template_wrapper/special_tokens`，这些内容缺席时不生成占位 token。未来训练获准后，适用损失的分支须有 `supervision.target="output.raw"`、`supervised_segments=["output.raw"]`，并条件必填实际模板/tokenizer 版本与掩码派生引用；消费者只对获准原始模型生成段施加损失。

### 分组依据与切分记录（NE:D-03、NE:D-13）

`group_basis` 是闭合对象，必填 `basis_version`、`anchors`（已有可信锚点时非空；有据排除且无可信锚点时可空）、`lineage_edges`（可为空数组）、`basis_complete`、`languages`；`basis_complete=false` 必填 `reason_codes`，禁用正向候选。锚点项为 `{kind, ref, snapshot_ref?, evidence_ref}`，`kind` 闭合为 `task_origin`、`source_item`、`family`、`reserved_set`、`same_root`；血缘边为 `{kind, from_ref, to_ref, evidence_ref}`，`kind` 闭合为 `translation`、`paraphrase`、`variant`、`fork`、`clone`、`duplicate`、`same_source`、`same_family`。引用不得为空或由导出器猜测；`same_root`/来源/题族/语言边把行连成无向连通分量，`group_id` 由排序后的锚点和边确定性派生。`basis_complete=false` 的行必须保守合并且不得成为正向候选；manifest 的组条目保留完整 anchors/edges、成员及 `basis_digest`，同一分量不得出现两个 split。

manifest 必填 `split_policy`，字段为 `policy_version/seed/ratios/min_groups_per_eval/assignment_method/registry_version/status/conflicts`。默认比例 80/10/10、每评估 split 最少 1 个独立组及种子 `minari-split-v1` 均须写入清单。比例是非负整数百分数且总和 100，种子非空，最少组数为正整数。Runtime 先保留可核验的注册表归属；新增分量按 `(hash(seed,group_id),group_id)` 排序，再按版本化配额分配。策略版本必须给出整数配额和并列规则（余数从大到小，以 `test/validation/train` 打破并列），先满足已声明且可达到的评估最少组数；同一版本的新增分派不能挪动旧组。固定十桶仅可作显式声明的算法候选，固定魔数和历史夹具分布不构成合规。

`status` 取 `complete/insufficient_groups/insufficient_groups_train_only`；后者须核验没有已锁定的评估归属且全部为 train。冲突条目必须含 `merged_group_id/former_groups/trigger_edge_ref/proposed_split/historical_use_refs/policy_version/audit_ref`，`former_groups` 至少两项并含 `group_id/split`。按角色契约计算最严格建议归属，旧包不改写并阻断受影响正式消费。已训练或用途缺证组不计入独立评估。**NE:D-13 待确认**只涵盖外部留出集替代正式切分和冲突分量恢复正式资格；目前两个不足状态与冲突分量都不能用于该正式路径。

### 反馈引用条件 Schema（NE:D-05）

实际同角色后轮须有闭合 `feedback={predecessor_ref,change_kind,change_ref,feedback_ref?}`。用 role、实际轮次/入口和重领分支的 `oneOf` 拆开首轮、后轮、无候选取消重领；首轮和无候选重领禁用整个 `feedback`。无候选重领所需取消回执和重派授权独立记录，L1 首次修订的合法入口触发与 L3 首次授权分别登记在角色对象。L0 始终禁用该信封。

| 合法 cause | Schema 条件及 Runtime 证据 |
|---|---|
| `independent_failure` | `feedback_ref` 必填，指实际前轮独立 FAIL 的 validator；`change_ref` 为同反证或绑定回流。 |
| `feedback` | `feedback_ref` 必填，绑定前轮可信反馈；`change_ref` 必须指已生效的变更。 |
| `gap` / `gap_expired` | 禁用 `feedback_ref`，按 A3 对应缺口或失效分支要求真实受理及唤醒或失效回执。 |
| `decomposition_change` | 禁用 `feedback_ref`，`change_ref` 指已接纳且影响本节点的修订差异。 |

Runtime 核验同 run/task/业务节点、严格先于当前动作、已受理及现行版本或合法承接。L2 后轮必须绑定 `round=n-1`。有候选的 L3 重实现须记录前一 L3 候选回执及新获准实现工单，因果引用按上表独立验证；`l3.revised_l2_ref` 必填并核对领取前最近的同节点适用 L2 修订验证，只有经既有授权直接进入 L3 且无 L2 修订时才使用直入凭证分支。稳定拒绝原因包含 `feedback_first_round_forbidden/feedback_not_immediate_predecessor/l3_feedback_not_latest_predecessor_l2/feedback_kind_mismatch`。例：L3 前候选 FAIL 加最新 L2 已验证修订是合法链；改用更早 L2 验证、把最新 L2 PASS 填作前候选反证或跳过 L2 第 n−1 轮均拒绝。

### L0 专用轮次与证据映射（NE:D-11）

L0 不套用 L1–L3 的轮次语义。保留的 L0 模型动作行必须满足：`role="L0"`、`round=null`、`attempt=null`，并必填 `null_reasons` 对象 `{round:"l0_role_has_no_round", attempt:"l0_role_has_no_attempt"}`；该空值分支仅对 L0 开放，L1–L3 出现 `null` 或该对象即 Schema 拒绝。每次 L0 实际模型调用按同 request 内正整数 `action_seq` 排序，不能用 `round`/`attempt` 伪装步骤序号；`candidate_id` 有真实模型候选时必填，仅历史记录确实未保存时允许 `null` 且 `null_reasons.candidate_id="not_recorded"`（新目标轨迹必须记录，不得以空充数）。

`l0` 闭合对象必填：`request_id`、`request_invocation_id`、`action_seq`、`request_ref`、`step_refs`（可空，逐步按 Store 因果绑定唯一归属）、有实际响应时 `response_id/response_ref` 同时必填，有实际唤醒时 `wake_ref` 必填并要求响应对；对应事件不存在则禁用这些字段；`output.raw` 必须是实际模型动作，目标 wire 的单键 `lookup/observation_ref/clarify/stop` 分别派生 `row_kind=l0_lookup/l0_observation_ref/l0_clarify/l0_stop`，原载荷不加前缀。Runtime 的确定性事实值、工具结果、授权查询结果和最终 fact 回复仅以已获发布授权的 `evidence_refs` 交叉引用，绝不放进 `output.raw` 冒充模型生成。没有实际 L0 模型调用的请求只能生成 `no_role_model_output` 排除记录并附真实 request/step/response 证据，不得生成正向行或合成轮次。

L0 的验证分支 `validator.kind="l0_recovery_trace"`，必填 `request_id`、`step_refs`、`verdict` 与对应证据；`PASS` 仅在动作确为真实模型输出、请求/调用/步骤顺序和状态一致、所需 response/wake 证据可读且绑定同请求时成立。`l0_rec_steps:<id>` 这类步骤定位只能放 `evidence_refs`/`step_refs` 并注明来自真实 Store 行，禁止塞进 `validator_refs` 冒充独立 validator；没有独立验证器时 `validator_refs` 为空并把原因记在 `audit`。L0 行的 `feedback` 及其引用字段一律禁用；L0 回到 L2 的唤醒因果由 L2 行的 `gap` 分支和本行 `response_id/wake_ref` 共同核对。

### 保留行、排除记录与分母对账 Schema（NE:D-07）

`row` 与 `exclusion` 共享必填 `record_kind/schema_version/bundle_id/run_id/source_store_id/root_task_id/role/action_ref/group_basis/source_inheritance/evidence_refs` 及三个否定边界。存在真实来源和归属时，排除回执的 `group_id/group_split` 按相同分组派生并纳入 manifest；无可核验锚点的排除禁用组键和 split，列入未归组分母。其余身份字段按记录分支：row 按角色监督行全量要求；exclusion 按可独立定位的来源动作/事件类型保留实际存在的身份，未取得节点/轮次/调用/候选身份时禁止合成，必填结构化 `missing_identity_reasons`。exclusion 必有 `exclusion_id/reason_code/action_origin/detail`，禁用整个 `outcome/supervision/loss_policy/input/output`；`reason_code` 取 `no_role_model_output/not_role_supervision_target/unbound_invocation/missing_source_artifact/corrupt_artifact/unsupported_source_version/mixed_source_version/invalid_row_schema/duplicate_action_identity/quarantined_not_representable/unsupported_action`。不能安全定位来源动作/事件或发布排除回执时拒绝包。

每个候选动作/事件只能命中一个主记录：能安全建立身份时保留 `row`（`quarantine` 仍是保留行），无法成行才用 `exclusion`；同一 `action_ref` 同时出现 row 与 exclusion、或重复生成多个 ID，均拒绝整包。Store 分母按表分别核对，不把不同表相加当作一个总量：

| 来源表/账本 | 分母关系 |
|---|---|
| 角色调用账本（`rd09_school_calls` 或目标 Runtime 的实际调用账本） | 每个受审角色调用按真实身份归属一条主记录（缺原响应亦含在分母）；无调用却虚增的行计 unbacked。 |
| `node_round_items` | 每个记录必须绑定唯一同身份行/排除；L0 无轮次项时由 request/step 映射核对，不补造 round。 |
| `l1_decomp_events` | 每个事件要么是唯一 L1 行/排除的主动作，要么被且仅被一条记录引用为证据；无归处即孤儿。 |
| `l1_decomp_feedback` | 每条反馈必须绑定唯一同 run/节点的 L1/L2 记录或作为排除有据登记；未绑定即孤儿。 |
| `l2_reason_submissions` | 每次提交对应唯一 L2 保留行或排除，`round/attempt` 与轮次项一致。 |
| `l3_comp_work` | 每个工单对应唯一 L3 保留行或排除，候选/检查/授权引用可核。 |
| `l3_comp_flows` | 每条回流绑定其 L3 work 记录或被且仅被一条因果记录引用；无归处即孤儿。 |
| `l0_rec_requests` / `l0_rec_responses` | 每个请求至少一条对应保留行或排除（并按实际模型调用拆行），响应只归属原请求；无请求的响应、无记录的动作均为孤儿。 |
| `l0_rec_steps` | 每步归属于且仅归属于一个同请求主动作或有据排除，其他行可引用其回执以复核因果，保留 `step_id/seq/stage/outcome` 可读；不得产生无主步骤。 |

`manifest.reconciliation` 为闭合对象，必填 `ok`、`denominators_by_run`、`checks`（每项含 run、表/关系、expected、retained、exclusion、matched、缺失/额外引用；各计数为非负整数，matched 是布尔值）、`unexplained_orphans`（按类别计数并列出 ID/引用，字段为 `total` 和分类计数及 ID 清单，分类至少含 `unbacked_export_records`、`unaccounted_store_actions`、`orphan_l0_steps`、`orphan_l1_feedback`、`orphan_l3_flows`、`missing_expected_records`、`duplicate_action_identities`、`version_or_identity_mismatches`）、`extra_run_ids_in_export`、`unverified_links` 与 `leak_check`。按 core 规则，只有 `unexplained_orphans.total=0`、全部表级/关系检查 `matched=true`、`extra_run_ids_in_export=[]`、`unverified_links=0`、`leak_check="PASS"` 时 `ok=true`；`unexplained_orphans.total` 为列出的分类计数之和，跨分类重叠允许用于诊断，额外 run 单独检查。任一额外 run、孤儿、丢失、虚增、串版、重复或原件缺证都应为 false，并给出可定位的失败项。

例如 L0 纯 Runtime 请求的主动作出一条 `no_role_model_output`，真实步骤逐个归入其证据，响应绑定原请求；删除步骤关联即出现 `orphan_l0_steps`，增加未声明 run 即使所有计数相等也使 `ok=false`。消费回执逐记录核对 ID、摘要、处置或排除原因，缺回执时独立 CA-08 判未证实。

### manifest、原子发布与消费者契约（NE:D-01、NE:D-08）

标准包只含 `rows.jsonl`、`exclusions.jsonl` 与 `manifest.json`（文件名可由工程版本登记；不得二者混载）。manifest 为闭合对象，至少含：`schema_version`、确定性 `bundle_id`、`generated_by`/版本、`source_stores`（每项 `run_id`、稳定 `store_id`、快照摘要、只读证明、来源 schema 版本/注册项）、`row_count`、`exclusion_count`、`layer_counts`、`label_counts`、`groups`、`split_policy`、`reconciliation`、`leak_check`、`files`（实际文件摘要与大小）、以及当前为 false 的 `training_eligible`/`production_enabled`/`formal_export` 边界。清单不得自引用未计算的摘要；泄漏扫描覆盖全部待发布行/排除及 manifest 本身，只记录 `PASS`/`FAIL`/`NOT_RUN` 与证据摘要，不回显原令牌。

`export_id` 使用稳定域分隔与行 Schema 版本、源 Store 身份、run/task/node/work/invocation/candidate、role、round/attempt、动作身份及 `record_kind` 确定性计算；不含时间、目标路径和 scope，因此同一逻辑记录重导保持同 ID，可被识别为重复而不能二次计数。`exclusion_id` 使用独立域；`bundle_id` 覆盖清单 Schema、排序后的行/排除 ID 与内容摘要（排除 `bundle_id`）、来源快照摘要、有效策略/种子/注册表版本。导出与消费者遵循以下闭合契约：

- 目标已存在（含空目录、旧包、部分失败残留）即拒绝，不覆盖/合并；重跑另建目标，旧行与旧判定原样保留。相同内容重放产生相同 ID/摘要，不虚增为新动作。
- 发布前在同一文件系统中、独立于最终路径的临时目录完成全部构造、参考验证、唯一性/对账、文件摘要与 A4 扫描；仅当 `leak_check="PASS"` 且所有门禁通过后一次原子且不覆盖目标的改名到最终路径。构建/校验失败、`FAIL` 或 `NOT_RUN` 不得留下可消费最终目录，也不得在最终路径先写行后写 manifest；失败审计若保留须在明确非消费的隔离位置。
- 重复在导出构造、manifest 发布和消费者三层拒绝：同包重复、row/exclusion 冲突、跨输入包重复记录 ID 或动作身份均 fail-closed。校验失败不返回任何消费候选。
- **NE:D-01 待确认，以下为方案 A 草案。** 包与记录编译互斥分支：`export_scope="isolated_preview"` 时 manifest 必含 `formal_admission={status:"not_admitted"}`，行和包的三个否定边界均为 false；记录 scope 必须与 manifest 一致。获授权的 `preview_candidates()` 响应只包含通过角色及来源门禁的 `positive_candidate`，响应项固定 `review_only=true/training_eligible=false`。未来 `formal_training` 分支要求独立正式准入凭证、逐行 `training_eligible=true`；当前 Schema 禁用该分支，新增正式入口的拟定返回为 `FORMAL_TRAINING_NOT_ADMITTED` 且零行。方案 B 不提供候选响应，只允许授权审计读回。决定前二者均不改变现行授权或接口；NE:D-10 的来源限制先于任何读回。

### 版本注册表与来源继承 Schema（NE:D-09、NE:D-10）

版本注册表项为闭合对象 `{registry_entry, source_entry, source_version, schema_digest?, parser, adapter, output_row_schema, status}`；`status` 为 `active`、`legacy_read_only` 或 `rejected`。当前必须登记的键如下（目标版本字面量由 `NE:D-14` 注册，不在此自造常量）：

| `registry_entry` | 来源/显式版本 | `parser` 与角色 wire 层级 | 允许输出与限制 |
|---|---|---|---|
| `rd09-role-calls` | `rd09_trial.L1_SCHEMA` / `L2_RESPONSE_SCHEMA` / `L3_RESPONSE_SCHEMA` 的 canonical schema 指纹 | RD-09 历史解析器；原样读出旧动作，不标成 `minari.role/2`，也不把它等同后出的 `minari.role/1`。 | 经显式兼容适配器产出隔离旧 `rd10-node-view-0.1` 或 A6 目标行；缺失新版字段不得回填，仅能按实际证据判标签。 |
| `exp10-role-calls` | 复用上述三份 `rd09_trial` 常量（`expansion_trial` 入口） | 同 RD-09 历史解析器，入口身份单独登记以便对账。 | 同上；跨语言 EXP-10 运行必须显式连接到同源分组。 |
| `minari-role-v1` | `role_schema.VERSION = "minari.role/1"` | `role_schema` v1 及既有机械适配器（L1/L2/L3/L0）。 | 只映射实际存在字段；可经已登记适配器到 A6 目标行，不补写 A2 新增字段，不进入 v2 分支。 |
| `minari-role-v2` | `minari.role/2`（A2/A5 目标） | A2 角色 Schema + A5 入口互斥分支的 v2 解析器/适配器。 | 映射至 A6 目标监督行；旧记录不经迁移改称 v2。 |
| `rd10-export-v0.1` | `rd10-node-view-0.1` / `rd10-node-export-0.1` | 只读旧导出 reader/legacy consumer。 | 仅隔离预览/历史对账；不得作为 A6 目标 Schema 或正式训练输入。 |
| `a6-node-export` | A6 目标行/清单 Schema 显式版本（`NE:D-14` 登记） | A6 参考验证器 + 隔离预览/正式分支 reader。 | 当前只用于隔离审计；候选入口待 NE:D-01，正式准入保持关闭。 |

解析器选择按角色契约同名节；登记必须明确角色以及可匹配的版本/指纹。以下为 B 阶段最低测试向量：EXP-10 正确旧指纹命中 EXP-10 历史入口，标签和快照维持原版本；v1 不走 v2 解析器；v2 声明配旧 `children/assignments`、未知版本（即便载荷像 v2）均排除；同一 run 的同一链掺入不兼容 v1/v2 记 `mixed_source_version`；两个各自一致的已登记 run 可同包逐 run 对账。原 Store 和旧判定原样保留。

`source_inheritance` 复用 A4「来源信封与消费门禁」，导出层按 `status` 编译两个互斥分支：

- `verified` 必填 `inheritance_ref/source_refs/permission_ref/source_metadata/reserved_set_refs/effective_gate`；`source_refs` 非空、排序去重，metadata 逐来源覆盖。每项的许可/权限为 `recorded` 时必填原值及各自依据，未登记时禁用对应值；污染为 `clear/restricted` 必填 `contamination_ref`，未知不充作已清洁。任何来源禁训、污染限制/未知、保留集（含 H1–H20）、许可或用途受限均禁止正候选及正式训练。来源限制不消失；保留行仍须通过当前发布授权。
- `denied_or_unverified` 必填非空原因、已授权的最小拒绝或缺证回执引用，禁用可消费凭证和正监督。无发布权或不能证明历史快照完整时，只能出不含原载荷的获准 exclusion；连最小回执也不可公开时拒绝包。

`effective_gate` 在已核验分支记录 Runtime 重算的 `audit_read_allowed/formal_training_allowed/reason_codes`。当前 `formal_training_allowed` 固定 false；来源受限时按支路强制非正向，授权失败或伪造 gate 使消费者拒绝。NE:D-01 若批准 A，预览候选资格另由 Runtime 计算并由响应分支校验；来源信封本身从不授予候选 API 访问权。

### A6 验收证据边界（NE:D-15）

A6 的文档定稿和参考验证器只提供开发证据，不签发核心验收。后续证据须分别保存：CA-07 的隔离读回、正式消费（未来获批后）与训练效果三份独立回执；CA-08 由独立 Store 复核的全量候选动作→行/排除/理由、四路对账与分组切分证据；CA-09 由独立审查者在实现前固定的变异、阈值、合法对照和实际结果；CA-10 由独立训练实验保存的 checkpoint、角色监督记录、真实预算/设备、完成率/成本与留出评估。`training_eligible=false`、正式生产/导出关闭及冻结 BIR/BCS/Primitive/Validator/coverage 口径不变；未取得上述独立证据的范围保持未证实，不以固定夹具数字或隔离预览通过替代。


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
