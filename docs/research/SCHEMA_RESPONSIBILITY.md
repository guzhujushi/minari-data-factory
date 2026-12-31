# CORE-02a 角色 Schema 职责表

`minari.role/1` 是显式选用的模型接口。L1 接收完整需求、全局约束和根契约，提出首层分解决策。L2 只接收一个节点的可见投影，提出局部动作。L3 实现已下发的局部行为，L0 处理当前缺口。模型提出语义决策，Runtime 负责结构编码、权限校验、工件与状态。原始载荷和适配后的载荷均可对账。

## 对比口径

按声明的字段路径计数。数组项内字段各计一次，动态键名和值不算固定字段。总数字段合并各分支；必填数取单一分支最多的必填路径，含可选容器内声明为必填的属性。L2 展开旧 Schema 的 `payload` 实际字段，另列 `L2Reasoner` 提交协议，避免把原来未写入 JSON Schema 的校验遗漏。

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
| `children[].dependencies[].purpose` | 模型填 | `purpose` 解释为何要消费该结果，图形或端口名无法确定目的。 |
| `children[].obligations` | 模型填 | `duties` 按父义务分组保留局部责任，可以为同一父义务声明多条局部义务。 |
| `children[].obligations[].obligation_id` | Runtime 推导 | 由子节点 ID、父义务 ID、局部义务位置生成。 |
| `children[].obligations[].requirement` | 模型填 | `duties.<父义务>[].requirement` 说明本节点负责哪部分，不能照抄父义务自动分配。 |
| `children[].obligations[].checks` | Runtime 推导 | 根据 `duties.<父义务>[].checks` 的嵌套位置产生该义务的检查 ID 列表。 |
| `children[].acceptance` | Runtime 推导 | 将各局部义务的检查展开生成旧列表；生成记录本身不代表检查已执行。 |
| `children[].acceptance[].check_id` | Runtime 推导 | 以局部义务 ID 和检查项位置生成，旧 `_acceptance` 保留唯一性检查。 |
| `children[].acceptance[].method` | 模型填 | `checks[].method` 是可核验的验收方法意图，Runtime 无法从目标唯一决定；实际结果由独立校验产生。 |
| `children[].acceptance[].input_ports` | Runtime 推导 / 模型填 | 从检查的可选 `uses` 语义选择解析已登记的端口。Runtime 校验集合及依赖覆盖；复杂检查使用哪些输入不能假定为全部。 |
| `children[].atomicity` | Runtime 推导 | `l1_child_evidence_key` 以任务、根、版本、别名、完整拆解提案绑定可信证据，连线生产端契约变化也会失效；适配后仍由 `_child` 依据证据非空生成四个布尔值。 |
| `children[].atomicity.local_responsibility` | Runtime 推导 | 从可信评估读取局部责任证据，目标文本存在本身只提供评估材料。 |
| `children[].atomicity.bounded_context` | Runtime 推导 | 从可信评估读取上下文边界证据；授权范围非空不能证明上下文充分。 |
| `children[].atomicity.separable_contract` | Runtime 推导 | 从可信评估读取可分离性证据；端口声明本身不证明可分离性。 |
| `children[].atomicity.independently_verifiable` | Runtime 推导 | 从可信评估读取可独立验收的证据；模型 `method` 只有提议效力。缺证的字段展开为 `null`。 |
| `assignments` | Runtime 推导 | 按每个子节点的 `duties` 反向汇总，原 `_assign` 继续检查全部义务及全部子节点覆盖。 |
| `assignments[].obligation_id` | Runtime 推导 | 由 `duties` 的父义务键取得，归属的语义决定由模型表达一次。 |
| `assignments[].mode` | Runtime 推导 | 读父级现行 AND/OR；该字段属于已授予的契约，提案无权改写。 |
| `assignments[].children` | Runtime 推导 | 汇总提交相同父义务的子节点 ID。 |
| 新 `direct` | 模型填 | 陈述初判可按一个局部契约处理的理由。Runtime 从可信证据另行判断是否可直入。适配器只返回意图，当前接口未执行直入或重新拆解。 |

## L2 · 单节点局部推理

旧字段来自 `rd09_trial.py::L2_RESPONSE_SCHEMA` 的 `"required": ["kind", "payload"]` 和 `l2_reasoner.py::_validate_output`。新输入 `l2_input` 取 `L2Reasoner.project` 已校验的局部投影。可见 `goal`（契约、输入、输出、检查引用、局部义务）、`applicable_obligations`（仅当前分支必要义务）、`boundary`（含局部约束）、`dependencies`（就绪输入的真实工件引用）、`primitive_refs`（已允许候选）和 `feedback`（该节点可见的前轮结果与恢复事实）。Runtime 保留 `target`。局部投影没有完整任务、全局树、层级和无关节点；输入引用用于选择语义对象。

| 旧字段 | 判定 | 理由及新位置 |
|---|---|---|
| `kind` | 模型填 | 通过六种单键动作选择局部决策，Runtime 无法替模型决定如何推进。 |
| `payload` | 删除 | 动作键直接承载内容；适配为原判别联合时重建该包装。 |
| `payload.behavior` | 模型填 | `behavior` 给出局部中间行为，可有不同有效表述或方案。 |
| `payload.steps` | 模型填 | `plan` 是有次序的可验证局部步骤，依赖图不能推导步骤内容。 |
| `payload.steps[].action` | 模型填 | 实际推理或实现动作由模型提出。 |
| `payload.steps[].check` | 模型填 | 从局部检查中选择该步所服务的检查；Runtime 校验引用可见。 |
| `payload.outputs` | 模型填 | `bind` 用输出名选择结果归属并给出值；Runtime 校验全覆盖。 |
| `payload.outputs.*.kind` | Runtime 推导 | 从投影的输出端口取得类型；原标量校验仍执行。 |
| `payload.outputs.*.value` | 模型填 | `bind.<输出名>` 是局部计算结果，Runtime 不从形状猜值。 |
| `payload.goal` | 模型填 | `propose.goal` 是当前节点拟切出的局部责任，独立于 L1 首层提案。 |
| `payload.scope` | Runtime 推导 / 模型填 | `propose.scope` 是可选的收窄声明，适配器补齐空读写列表。 |
| `payload.scope.reads` | 模型填 | 模型可选择局部子责任需要的读取子集。 |
| `payload.scope.writes` | 模型填 | 模型可选择局部子责任需要的写入子集，原授权边界继续生效。 |
| `payload.checks` | 模型填 | `propose.checks` 提供拟议子责任的检查意图，不能从标题推导。 |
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

`bind` 和 `behavior` 可以表达可供验收的局部结果。模型回包没有 `close`、`business_status` 或 PASS。Runtime 只在现行 `_admit` 的原子性、证据和绑定门禁全部通过后关闭，随后队列另行发布图证据。子提案仍由现行接口记录，接纳为新节点和动态领取属于 CORE-02b。

## L3 · 局部实现

旧字段来自 `rd09_trial.py::L3_RESPONSE_SCHEMA` 的 `"required": ["artifact_kind", "content", "notes"]`。输入由 `l3_input` 接收可信的 `goal`、已验证 `behavior`、局部读写 `boundary`、目标 `artifact_kind`、就绪 `dependencies`、可公开 `local_checks`、必要 `implementation_contract` 和局部 `feedback`。原 `_run_l3` 的 `public_local_cases`、`trial_implementation_contract`、`previous_public_check` 分别落在这三个局部字段；`verified_checks` 的可信工件引用仍由 `claim_implementation` 绑定。任务身份、节点身份和内部校验信封在 Runtime 一侧。

| 旧字段 | 判定 | 理由及新位置 |
|---|---|---|
| `artifact_kind` | Runtime 推导 | `l3_candidate(..., artifact_kind=...)` 用获准实现工单的固定型别登记候选；实际内容仍需通过对应类型的检查。 |
| `content` | 模型填 | `implement` 是有界实现内容，可有多个合法实现。 |
| `notes` | 模型填 | 可选 `notes` 保留有价值的实现说明，纯实现没有附注时可省略。 |
| 新 `stop` | 模型填 | 必须由模型描述为什么不能按现有工单实现；适配为 `reason`，当前只表达停止意图。 |

原 `L3Composition.submit_implementation` 的 `writes` 来自实际补丁/授权范围核对，`patch_refs` 和 `artifact_refs` 来自 Runtime 保存的产物，`local_checks`、`local_passed`、`failure_class`、`failure_evidence_refs`、`responsible_node_id` 来自实际局部验证与定位。`reason` 保留验证诊断或模型停止说明的出处。`tokens_used`、`candidate_id`、`change_kind`、`change_ref`、`feedback_ref` 由运行计量与前轮记录绑定。模型无法用响应声称权限、替代实际补丁检查或直接判 PASS。

## L0 · 缺口恢复

RD-09 `TrialRunner._resolve_pending_l0` 先 `record_project_artifact_lookup`，再 `respond`，历史回包由 Runtime 写入。新模型输入 `l0_input` 仅有 `question`（缺口语义）、`fact`（绑定键）、`observation`（合法可见事实）。L0 所选事实须与 Runtime 可信观察一致。

| 旧事实回复字段 | 判定 | 理由及新位置 |
|---|---|---|
| `request_id` | Runtime 推导 | 从挂起缺口绑定原请求，作为 `L0Recovery.respond` 的第一个参数。 |
| `invocation_id` | Runtime 推导 | 由调用系统生成；关联本次回复与重放。 |
| `task_id` | Runtime 推导 | 从持久化请求读取。 |
| `node_id` | Runtime 推导 | 从持久化请求读取。 |
| `work_item_id` | Runtime 推导 | 从持久化请求读取。 |
| `graph_revision` | Runtime 推导 | 从持久化请求读取，恢复时与当前图核对。 |
| `facts` | Runtime 推导 / 模型填 | 模型用 `fact` 选择反馈内容，Runtime 以请求中的 `requested_fact` 作为键，核对真实观察后生成可信事实信封。 |
| `source_refs` | Runtime 推导 | 从实际检索/授权查询步骤绑定，回包无权编造工件来源。 |
| `source_metadata` | Runtime 推导 | 由 `L0Recovery._inherit_source_metadata` 继承调查步骤的来源、许可证和权限记录。 |
| 新 `clarify` | 模型填 | 请求必要澄清的措辞包含具体语义。适配为 `question`，由 `L0Recovery.ask_user` 管理顺序和授权。 |
| 新 `stop` | 模型填 | 记录缺证/无法继续的具体原因，当前只表达停止意图，不触发唤醒。 |

上行请求的 `description`、`requested_fact` 是 L2 的问题和可选输入选择；`gap_key` 从 L2 挂起记录产生。L0 的查询 `stage`、`outcome`、`seq`、`source_refs`、`payload`、`tool_ref`、`authorization_ref`、`license`、`permissions` 来自实际查询和已存在的授权，分别落到 `record_project_artifact_lookup`、`record_authorized_tool_result`、`ask_user`。Runtime 保留先查项目工件、再走授权工具、最后才请求澄清的顺序。恢复直接调用 `respond` 的精确关联门禁，比较任务、节点、工单、图版本和节点版本。`observed_facts`、`source_refs` 只能由受信调查路径提供；`l0_answer` 本身没有工具权限或对外发送能力。

## 跨角色的 Runtime 字段与兼容策略

- `run_id`、`task_id`、`node_id`、`parent_id`、`work_item_id`、`round_work_item_id`、`invocation_id`、`candidate_id`、`request_id`、`response_id`、`event_id`、`step_id`、`projection_ref`、`contract_ref`、`artifact_ref` 都由运行记录、调度及工件登记生成。对已存在的语义对象，模型可以选择收到的局部键，无需创建持久身份。
- `revision`、`graph_revision`、`node_version`、`port_version`、`attempt`、轮次、`tokens_used`、`created_at`、`resolved_at`、`status`、`response_kind`、`node_closed`、`business_status`、`training_eligible`、`production_enabled` 来自 Runtime 的快照、验证器、生命周期及准入。`NodeQueue.claim/complete/fail`、`NodeRounds._submit_in_tx`、`L0Recovery.respond` 负责状态更新。
- 旧 RD-09/EXP-10 历史原始响应仍按 `rd09_trial.*_SCHEMA` 解读；`node_export.py` 继续读 `rd09_school_calls` 原记录，旧 Store 使用 `NodeQueue.graphs.load`、`L1Decomposer.get`、`L2Reasoner.read_artifact`、`L3Composition.get_work`、`L0Recovery.get_request/get_response`。按轨迹入口及显式版本选择解析器，无需迁移 SQLite 表、篡改原判定或反向猜测缺失信息。
- `role_schema.VERSION` 由调用侧登记在轨迹信封。按角色调用适配函数后，再交原 `L1Decomposer.submit`、`L2Reasoner.submit`、`L0Recovery.respond`、`L3Composition.submit_implementation`。初次拆解适配器只收根提案；旧递归与修订保留旧入口。已有历史图的持久 ID 无需映射为新 ID。反向重放从旧记录读旧字段，保留旧记录中存在的原子性原文、详尽验收方法与历史 `notes`。
- 新旧字段映射以各表为准。新轨迹应保存实际可见输入、原始输出、适配输出和身份；证据脚本的 `ScriptedTeacher.call` 用独立内容摘要保存两种载荷，正常 RD-09/EXP-10 模型调用仍走原入口。新增动作不改变旧动作的提交规则。训练导出没有接入 `minari.role/1`，模拟记录明确标记禁训。
- 冻结 BIR v0.2、BCS v0.1、Primitive v0.2 是下游语义工件协议，由原验证链处理。`local_plan`、候选文本、节点完成和接口回执的语义仍与 BIR/BCS 校验证据分开。无可信原子性证据时标记缺失，独立通过的判定仍落在原验证器和 Runtime。

[CORE-02a 实现与验收报告](../../reports/data_factory/CORE_02A_IMPLEMENTATION_20261230.md)
