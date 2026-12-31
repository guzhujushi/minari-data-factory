# TEST-AUDIT-02 · `role_schema.py` 逐文件测试审查

2026-12-31 · 执行模型 DeepSeek（ds） · 零真实教师调用

- 源文件：`data_factory/role_schema.py`
- 测试文件：`tests/test_role_schema.py`（本单新建；审查前不存在）
- 设计真源：`docs/research/CORE_INVARIANTS.md`（CI-01..14）、`docs/research/CORE_ACCEPTANCE.md`（CA-01..10、T1–T8）、`docs/research/SCHEMA_RESPONSIBILITY.md`、`docs/research/CORE02_ROLE_CONTRACT.md`。
- 边界：只创建本单测试文件与本报告；未改 `data_factory/role_schema.py`、其他测试文件、设计书、冻结 BIR/BCS/Primitive、Validator、评分/coverage 口径或验收标准；未 `git add` / `commit` / `push`；未启用付费 API；无真实教师或网络调用。临时变异文件在 `/tmp`，未落盘到仓库。

## 结论

1. **测试文件改动**：新建 `tests/test_role_schema.py`，共 **16 个测试方法**；删除 0 项（原文件不存在）、跳过 0 项、放宽断言 0 项。既有其他测试文件只读，未修改。
2. **定向双模**：常模 `Ran 16 tests in 0.086s`，`OK`；`-O` 模 `Ran 16 tests in 0.084s`，`OK`；两模式 skipped=0。
3. **删除/冗余核对**：本单新建文件无可删除项；全仓没有 `data_factory.role_schema` 的直接测试文件，只有 `tests/test_recursive_runtime.py` 通过 Runtime 间接覆盖及一个直接导入（`l1_child_evidence_key`）。逐条核对既有测试后，没有发现可安全判定为“完全等价且应删除”的其他测试；候选重叠见第 2 节，未删其他文件。
4. **实现与设计不一致/边界（只上报，不改源文件）**：
   - 继承父依赖输入时，`role_schema.decomposition_proposal` 自造 `"Consume the declared inherited input."` 的 `purpose`，并在多个 duty/check 中取第一个，见第 5.1 节。
   - `decomposition_proposal` 拒绝已经有子节点的父节点，且 `NodeGraph.Obligation` 的 OR 义务在无子节点时不可构造，导致新的 `minari.role/1` 适配器不能表达已分解节点再分解与 OR 父义务，见第 5.2 节。
   - 适配器将部分设计校验留给 `L1Decomposer`/`L2Reasoner`；直接调用适配器可得到结构不完整提案（如漏父义务、未声明 `uses` 端口），见第 5.3 节。设计书对“适配器还是 Runtime 校验”表述不完整，见第 6 节 R-D09。
5. **设计书问题**：共 16 条（R-D01–R-D16），含矛盾 3 条（R-D01–R-D03）、不完整 7 条（R-D04–R-D10）、歧义 3 条（R-D11–R-D13）、不可验证/假定知识 3 条（R-D14–R-D16），另附完整性清单。均仅记录建议，不自行改设计书。
6. **变异自检**：5 处手工变异全部被新测试抓住（5/5 CAUGHT）；每次从备份恢复后源文件 SHA-256 与审查前一致（`14e32da0...`）。
7. **对 BIR/BCS 机制的改动**：无。未改 `behavior_proto/`、`schemas/`、冻结 BIR v0.2/BCS v0.1/Primitive v0.2、`data_factory/scorer.py` 或覆盖口径；测试只验证角色交换格式的 schema 与适配器，不批准任何 Primitive、不改变正式导出/训练准入。

## 1. 审查基线与覆盖映射

### 1.1 文件与哈希

| 文件 | 审查前 | 审查后 | 说明 |
|---|---|---|---|
| `data_factory/role_schema.py` | `14e32da005337271c06fa3c7f288e02bb66d50e7c50c698afb5bed71722042ad`（不计入本单改动） | 同左 | 生产文件未修改；变异后 `cmp`/SHA 校验一致 |
| `tests/test_role_schema.py` | 不存在 | `85a78839709e52da424256609a87db234ed7e457ca4d39064fcfe9a81bb46b34` | 本单新建，16 项 |
| `reports/data_factory/TEST_AUDIT_role_schema_20261231.md` | 不存在 | 本报告 | 仅审查报告 |

`data_factory/role_schema.py` 的关键符号：`VERSION`、`L1_INPUT/L1_OUTPUT/L2_OUTPUT/L3_OUTPUT/L0_OUTPUT`、`OUTPUT_SCHEMAS`、`validate_output`、`l1_input`、`l1_child_evidence_key`、`l1_proposal`、`decomposition_proposal`、`l2_input`、`l2_output`、`l3_input`、`l3_candidate`、`l0_input`、`l0_answer`。其对源文件的对应设计段落为 `SCHEMA_RESPONSIBILITY.md` 的 L1/L2/L3/L0 四表、跨角色字段与兼容策略，以及 `CORE02_ROLE_CONTRACT.md` 的“L1 初始分解决策”“L2 局部决策”“L0 本地工具”及开头“JSON 对象拒绝未声明字段，分支动作互斥”条款。

### 1.2 既有测试对 `role_schema` 的覆盖映射（全仓核对）

审查前 `grep` 全仓 `tests/` 对 `data_factory.role_schema` 的直接引用只有：

- `tests/test_recursive_runtime.py:22`：`from data_factory.role_schema import l1_child_evidence_key`；
- `tests/test_repair_wiring.py:434/475` 的测试名含 `role_schema` 字样，但实际调用的是 `layered_harness.StatelessRoleInvoker` 的 layered role schema，**不是** `data_factory.role_schema`；
- `tests/test_trial7_fix_supplement.py:259` 调用 `runner._independent_role_schema`，是 `trial7_runner` 的独立函数，**不是**本文件；
- `tests/test_p0_04a_role_boundary_audit.py:492` 的 `L1_OUTPUT_INVALID` 是 `role_boundary_audit` 审计错误码，**不是**本文件；
- `data_factory/core02a_smoke.py` 导入并演练全部适配器，但它是脚本（`python -m data_factory.core02a_smoke`），不被 `unittest discover` 收集，不计为测试套件覆盖。

`tests/test_recursive_runtime.py` 的间接覆盖映射：

| 既有测试 | 间接覆盖的 `role_schema` 行为 | 不足（本单补测） |
|---|---|---|
| `RecursiveRuntimeTests::test_t1_atomic_direct_and_l1_direct_intent`；`test_start_admission_direct_atomicity_and_terminal_idempotence` | `l1_input` 的 `ROOT_ONLY_MARKER` 完整需求透传；`l1_proposal({"direct": ...})` 返回 `None` 且不建子节点；`direct` 无外部原子证据被 Runtime 拒绝 | 未直接断言 `l1_input` 精确六字段、AND/OR、空集合边界；未直接断言 `l1_proposal` 对非初始图的拒绝；未验证 `validate_output` 自身 |
| `test_t2_t3_t4_state_driven_local_proposals` | L1 `split` 经 `decomposition_proposal` 建多节点、端口边、多轮 L2 `propose`、`uses` | 未直接覆盖 `l1_child_evidence_key` 五维绑定与失效；未直接覆盖多 duty/多 check、继承父依赖、同一输入双来源等适配器拒绝类 |
| `test_t5_real_lookup_and_precise_resume`；`test_l0_lookup_order_permission_and_fact_integrity`；`test_f01_f02_root_stop_fabricated_and_real_lookup` | `l0_input`、`l2_output` 的 `ask/bind/uses`、`l0_answer` 的 `lookup/fact/clarify/stop`、事实不一致/伪造事实拒绝 | 未直接覆盖 L0 输出任意 JSON 标量边界、canonical 等价/类型区分、四字段身份信封；未覆盖 `clarify/stop` 在无观察到事实时的适配 |
| `test_t6_failed_child_local_revision_preserves_unaffected_evidence`；`test_t2_shorthand_propose_expands_local_part`；`test_role_wire_rejects_undeclared_fields_actions_bind_and_scope_escalation` | L1 修订 `split`、L2 `propose` 简写/`parts`、`scope`、空字段与互斥动作经 Runtime 拒绝 | 未直接覆盖 `L1_OUTPUT` 全部最小数量/空白/运行时字段拒绝；未覆盖 L2 每个 action 的适配映射与 metadata 规则 |
| `test_t6_l3_failure_flows_back_and_retries_same_node`；`test_l3_stop_authorization_and_artifact_conservation` | `l3_input`、`l3_candidate` 的 `implement`/`stop` 经 Runtime | 未直接断言 L3 输入八字段、`artifact_kind` 不可被模型覆盖、`notes` 可选及非法组合拒绝 |
| `test_f08_frozen_bundle_and_primitive_gate_with_typed_hole`；`test_l2_stop_preserves_unknown_or_failure` | `behavior` 对象 bundle、`primitives`、`typed_hole`、`stop` | 未直接覆盖 `behavior` 字符串/对象两分支、`implement: true` 约束、`close`/`business_status`/`PASS` 禁止字段、输出 `typed_hole` 映射 |
| `tests/test_l1_decomposer.py`（旧格式）、`tests/test_l2_reasoner.py`、`tests/test_l3_composition.py`、`tests/test_l0_recovery.py` | 下游 Runtime 接纳、旧 schema 提交协议、图门禁 | 不是 `role_schema` 适配器测试；旧格式提案与 `minari.role/1` 适配输出不是同一契约 |

结论：本模块的纯函数、Schema 边界和适配映射此前没有直接单元测试；新建测试承担该职责，不重复 Runtime 测试中的状态机/队列/预算测试。

## 2. 删除清单与冗余证明

### 2.1 本单测试文件删除项

| 删除项 | 理由 |
|---|---|
| 无 | `tests/test_role_schema.py` 审查前不存在；新建的 16 项均对应不同设计等价类或不同回归面（见第 3、4 节） |

### 2.2 核对后保留的既有疑似重复候选（其他文件只读，不删）

| 候选 | 为何不删 / 为何不是完全重复 |
|---|---|
| `test_recursive_runtime.py::test_role_wire_rejects_undeclared_fields_actions_bind_and_scope_escalation` vs 新 `test_wire_version_output_registry_and_closed_action_schemas`、`test_l2_output_bind_coverage_scalar_boundaries_and_forbidden_claims` | 前者验证 Runtime 拒绝后不发布证据、不改图、不记录 DECISION；新测试验证纯 Schema/适配器的精确分支与错误类。不同层，删除前者会丢失 Runtime 状态副作用断言；其他测试文件按工单只读。 |
| `test_recursive_runtime.py::test_f01_f02_root_stop_fabricated_and_real_lookup` vs `test_l0_lookup_order_permission_and_fact_integrity` vs 新 `test_l0_input_and_answer_enforce_observations_sources_and_identity` | 三者分别覆盖根 L0 入口的 stop/fake/empty/real 分支、下游缺失/权限/事实漂移、纯适配器输出与证据边界；不是同一条件表的重复格。 |
| `test_recursive_runtime.py::test_t1_atomic_direct_and_l1_direct_intent` vs `test_start_admission_direct_atomicity_and_terminal_idempotence` | 前者覆盖原子 L1/L2 正例直入并 `VERIFIED`，后者覆盖非原子拒绝、L1 `direct` 无外部证据拒绝、admission 幂等；正反等价类不同。 |
| `tests/test_l1_decomposer.py` 的旧格式提案测试 vs 新 `decomposition_proposal` 测试 | 前者覆盖 `L1Decomposer.submit` 的旧 wire 格式接纳/拒绝、版本修订与约束继承；新测试覆盖 `minari.role/1` 模型 wire 到旧提案的机械转换。两者之间没有等价替代关系。 |
| `test_repair_wiring.py:434/475` 名称中的 `role_schema` | 实际是 layered role schema/repair wiring 测试，不调用 `data_factory.role_schema`；不是本模块重复测试。 |

**放宽/跳过清单**：无。未删除、未跳过、未放宽任何断言；其他测试文件只读。

## 3. 新增测试清单与设计依据

| 测试方法（`RoleSchemaContractTests`） | 对应设计条款（原文要点） | 覆盖与防的回归 |
|---|---|---|
| `test_wire_version_output_registry_and_closed_action_schemas` | `SCHEMA_RESPONSIBILITY.md` 开头“`minari.role/1` 是显式选用的模型接口”；`CORE02_ROLE_CONTRACT.md` 开头“JSON 对象拒绝未声明字段，分支动作互斥”“身份、权限、工单、验证状态与预算由 Runtime 持有”；`SCHEMA_RESPONSIBILITY.md` 跨角色“`role_schema.VERSION` 由调用侧登记” | 验证 `VERSION=="minari.role/1"`、四个角色 schema 为合法 Draft 2020-12、动作恰选一项、空对象/双动作拒绝、各角色拒绝一个运行时身份/权限/状态字段；防 Schema 漂移或模型伪造 Runtime 字段 |
| `test_validate_output_quarantines_non_json_and_sensitive_payloads` | `CORE_INVARIANTS.md` CI-13“安全、来源、授权和准入全程继承”；`SCHEMA_RESPONSIBILITY.md` “原始载荷和适配后的载荷均可对账”；`role_schema.validate_output` 原文 `safe(response)` | 验证 `NaN/Infinity` 与 `password`/Bearer 风格载荷在 Schema 校验前被 `safe` 拒绝；防非 JSON 或凭证进入 raw/adapted 工件 |
| `test_l1_input_projects_caller_requirements_and_trusted_root_contract` | `SCHEMA_RESPONSIBILITY.md` L1：“输入由 `l1_input(root, requirements=...)` 从任务需求和可信根契约生成，包含 `requirements`、`constraints`、`scope`、`inputs`、`outputs`、`obligations`。其中完整需求由调用方提供，根摘要可能不足以替代它”；`CORE02_ROLE_CONTRACT.md` L1 输入表 | 精确六字段；`requirements` 取调用方参数而非 `root.contract`；约束/范围/端口/AND/OR 义务透传；空集合合法；空/空白 requirements 拒绝 |
| `test_l1_input_rejects_malformed_trusted_root_fields` | `CORE02_ROLE_CONTRACT.md` L1 输入表：“非空字符串数组”“端口名须含非空白字符”“`mode: "AND" \| "OR"`” | 对空白约束、空白 scope 项、空白端口名/类型、非法模式、空白义务要求逐类拒绝；防恶意/损坏根契约被静默投影 |
| `test_l1_output_enforces_split_minimums_and_runtime_derived_fields` | `CORE02_ROLE_CONTRACT.md` L1：“输出须选择恰好一项”“输出映射、义务映射、义务项和检查列表都至少一项”；`SCHEMA_RESPONSIBILITY.md` L1：“`node_id`/`acceptance`/`atomicity` Runtime 推导”“`inputs[].kind` Runtime 推导” | 合法最小 split/direct；拒绝空/空白 direct、空 split/输出/义务/检查、空白别名/类型、模型伪造 `node_id`/`acceptance`/`atomicity`、link 自带 `kind`；防运行时派生字段被模型接管 |
| `test_l1_proposal_direct_is_intent_only_and_split_is_initial_root_only` | `SCHEMA_RESPONSIBILITY.md` L1：“适配器只返回意图，当前接口未执行直入或重新拆解”；跨角色：“初次拆解适配器只收根提案” | `direct` 返回 `None` 且不改图；初始根 split 返回提案；已有子节点的图调用 `l1_proposal` 被拒绝；双动作先被 Schema 拒绝 |
| `test_decomposition_proposal_encodes_semantics_and_derives_runtime_fields` | `CORE02_ROLE_CONTRACT.md` L1：`split` 记录、端口复用、继承/连线、全部义务；`SCHEMA_RESPONSIBILITY.md` L1 字段表（`node_id`、`constraints`、`inputs`、`acceptance`、`assignments`） | 多子节点、多 duty、多 check、父子约束合并、scope 收窄、输入类型由父/生产者复用、依赖 `producer_id`/`acceptance_check`/`purpose` 映射、assignments AND/子节点汇总、ID 唯一、字典重排确定性 |
| `test_decomposition_proposal_rejects_conflicting_or_uncovered_wiring` | `CORE02_ROLE_CONTRACT.md` L1：“同名输入只有一个来源，继承端口须存在于父契约；连线复用生产端类型，检查须实际声明使用该端口”；`SCHEMA_RESPONSIBILITY.md` L1 义务/输入表 | 未知父义务、`inherits` 与 `inputs` 同名冲突、继承父契约外端口、未知子节点、未知输出端口、依赖端口未被该 duty 的任何 check 使用，六类均拒绝 |
| `test_inherited_parent_dependency_preserves_real_producer_and_requires_check_use` | `SCHEMA_RESPONSIBILITY.md` L1 `inputs`/`dependencies` 表：“从选中的父输入 `inherits` 与依赖输入 `inputs` 自动登记”“继承端口须存在于父契约”“检查须实际声明使用该端口”；`CORE02_ROLE_CONTRACT.md` 同段 | 嵌套父节点的既有父依赖：子节点保留真实 `producer_id`/`output_port`/`input_port` 和检查引用；未在本地 check 使用该继承端口时拒绝 |
| `test_l1_child_evidence_key_binds_exact_contract_and_rejects_stale_evidence` | `SCHEMA_RESPONSIBILITY.md` L1：`l1_child_evidence_key` “以任务、根、版本、别名、完整拆解提案绑定可信证据，连线生产端契约变化也会失效”；`children[].atomicity` “缺证的字段展开为 `null`” | 验证默认/显式 parent_id 一致、字典重排不变，task/revision/parent/label/完整 split（含生产者输出类型变化）任一变化使键变化；证据只应用于精确子契约；部分证据保留已知/其余 null；过期键全 null |
| `test_l2_input_exposes_only_local_projection_and_optional_local_results` | `CORE02_ROLE_CONTRACT.md` L2：`l2_input` 投影 `goal`、`applicable_obligations`、`boundary`、`dependencies`、`primitive_refs`、`feedback`、`local_results`， “原始角色信封和任务身份留在 Runtime”；`SCHEMA_RESPONSIBILITY.md` L2 同段 | 精确输出字段与映射；`ancestor_obligations` 映射到 `applicable_obligations`；过滤 `target`/兄弟答案/独立 oracle/任务身份标记；无 `local_results` 时字段不出现 |
| `test_l2_output_adapts_every_action_and_optional_wire_metadata` | `SCHEMA_RESPONSIBILITY.md` L2 旧字段表：`behavior -> intermediate_behavior`、`plan -> local_plan(steps)`、`bind -> outputs`、`propose -> child_proposal` 补空 scope、`ask -> gap`、`stop -> reason`；`typed_hole` 对应 `L2Reasoner.OutputKind.TYPED_HOLE` 及 CI-08/CA-06；`uses`/`primitives`/`scope` 为可选逻辑字段 | 七个 action 逐一断言 `kind`/`payload`/`target`；字符串与对象 `behavior` 均透传；`bind` 解析投影输出类型；`propose.scope` 缺失补空读写；`uses` 查表生成真实工件引用、`primitives` 生成 `primitive_refs`、`scope` 生成补齐后的 scope |
| `test_l2_output_bind_coverage_scalar_boundaries_and_forbidden_claims` | `CORE02_ROLE_CONTRACT.md` L2：`bind` “覆盖本节点全部输出”；`SCHEMA_RESPONSIBILITY.md` L2：“模型回包没有 `close`、`business_status` 或 PASS”；“`implement: true` 请求 L3”；`CORE02` top 分支互斥 | 零/负/浮点/布尔/null/空串 JSON 标量均保留；多端口缺/多键拒绝；非标量拒绝；零输出 `{}` 合法；`uses` 越出就绪投影拒绝；`implement: false`、绑定加 `implement`、自报 `close`/`business_status`/`PASS`、空 plan/缺字段 plan、错误 action 载荷类型均拒绝 |
| `test_l3_input_and_candidate_conserve_trusted_artifact_kind` | `SCHEMA_RESPONSIBILITY.md` L3：“输入由 `l3_input` 接收可信的 `goal`、已验证 `behavior`、局部读写 `boundary`、目标 `artifact_kind`、就绪 `dependencies`、可公开 `local_checks`、必要 `implementation_contract` 和局部 `feedback`”“`artifact_kind` Runtime 推导”“模型无法用响应声称权限、替代实际补丁检查或直接判 PASS”；`CORE02_ROLE_CONTRACT.md` L3 `stop` | 输入八字段与可选默认值；无 task/node 身份；`implement`/`notes` 候选与 `stop` 候选；模型不能覆盖 `artifact_kind`、空实现/空 stop、`implement+stop`、`stop+notes` 均拒绝 |
| `test_l0_input_and_answer_enforce_observations_sources_and_identity` | `SCHEMA_RESPONSIBILITY.md` L0：“`l0_input` 仅有 `question`、`fact`、`observation`”“`l0_answer`…校验 canonical…有证据才封装事实”“`source_refs` 只能由受信调查路径提供”；`CORE02_ROLE_CONTRACT.md` L0：“`lookup` 只能查询当前事实和 Runtime 提供的工具”“Runtime 同时核对任务、节点、工单、图版本与节点版本” | 输入精确三字段且无 request 身份；`lookup/clarify/stop` 无需事实证据；`fact` 输出精确四身份字段 + 单一 requested_fact + source_refs；任意 JSON 值（含 null/false/0/空串/空数组/空对象）一致即可；dict 键序不影响 canonical 等价；缺失观察/无来源/值不符/类型混淆（`1` vs `true`）/空 requested_fact 拒绝；恶意/畸形 lookup、共存动作、伪造 task_id 拒绝 |
| `test_adapters_are_deterministic_and_do_not_mutate_inputs` | `SCHEMA_RESPONSIBILITY.md` 开头：“原始载荷和适配后的载荷均可对账”；CI-09/CA-08 的回放/对账语义 | 对 10 个适配入口各调用两次，检查输出 canonical 相等、输入深拷贝前后不变；防适配器隐式改写原提案/投影或引入非确定性 |

**设计依据补充说明**：所有新增预期均从设计书字段/职责/角色契约推导，未把当前实现的偶然错误固化成断言。特别是 `decomposition_proposal` 在父节点已有子节点或父义务未全覆盖等设计书未授权行为处，仅测试设计明确要求的拒绝类；不把“适配器漏校验”写成正确行为。

## 4. 技法逐项核对

### 4.1 等价类划分

- **查了什么**：L0/L1/L2/L3 输出动作等价类（L1 direct/split；L2 ask/propose/plan/behavior/bind/stop/typed_hole；L3 implement/stop；L0 lookup/clarify/stop/fact）；输入字段有效/无效类（空、空白、缺字段、额外字段、错类型、错误父义务/来源）；身份类（Runtime 字段 vs 模型字段）；证据类（有/无/部分/过期/冲突）。
- **补了什么**：新测试为每个动作与上述无效类各选了代表；`test_l2_output_adapts_every_action...`、`test_l2_output_bind_coverage...`、`test_l1_output_enforces...`、`test_l0_input_and_answer...`、`test_l3_input_and_candidate...` 等覆盖。
- **无适用/已上报**：设计书未定义的变体不自行定预期：L2 metadata 跨 action 组合（R-D07）、空/空白字符串对部分 action 的精确规则（R-D11）、数组去重规则（R-D12）。

### 4.2 边界值

- **查了什么**：最少数量 0/1（L1 输入空集合、split 空对象、输出/义务/检查/plan 空；零输出 bind `{}`；单/双端口）；标量边界 `0`、负整数、浮点、`False`、`None`、空串；`NaN`/`Infinity` 非 JSON；requirements/tool/query/alias/port 的空串与纯空白；证据部分字段（0/1/4 个 criteria）。
- **补了什么**：`test_l1_input_projects...`（空根契约）、`test_l1_output_enforces...`（最小 1 vs 空）、`test_decomposition_proposal_encodes...`（多 duty/多 check/多子节点）、`test_l1_child_evidence_key...`（部分/完整证据）、`test_l2_output_bind_coverage...`（JSON 标量与零输出）、`test_l3_input...`（空实现/空 stop）、`test_l0_input_and_answer...`（0/false/null/空串/空容器）、`test_validate_output...`（NaN/Inf）。
- **未补与原因**：没有数值长度上限/最大字符串长度/最大子节点数出现在设计书角色 Schema 段落（子节点上限属于 `L1Decomposer` 的 `max_children`，不是本文件 schema），不臆造“超长”预期；`NaN` 归属按 JSON 非有限数拒绝。`max_*`/预算/重试边界不属于本文件，见第 4.4、4.8 节。

### 4.3 判定表

- **查了什么**：角色 × 输出动作（必须恰选一项）；L1 输入来源（inherits/incoming/两者冲突/未知父端口/未知兄弟/未知输出/未用端口）；L2 动作 × 可选 metadata；L2 `bind` × 端口覆盖 × 端口类型；L3 implement/stop × 可选 notes/artifact_kind/模型伪造字段；L0 动作 × 事实观察/来源/请求身份；Schema × 额外运行时字段。
- **补了什么**：第 3 节对应测试覆盖设计书已回答的格；测试里明确拒绝的只是设计书有明确规则的条件。
- **判定表空格（设计洞，不自行定预期）**：R-D01（behavior 字符串/对象）、R-D07（uses/primitives/scope 是否允许用于所有 L2 action）、R-D03（继承输入多 duty/check 时选哪个）、R-D05（已分解节点修订/OR）、R-D08（L0 多来源/空事实/来源形状）。均列入第 6 节，不在测试中强行断言。

### 4.4 状态迁移

- **查了什么**：本文件为无状态 Schema 校验与确定性适配器，不持有 Task/Node/WorkItem/Round 状态；唯一“迁移”是 L1 `direct` → 返回 `None`（不改图）、`split` → 生成提案，以及 L0 结果到旧恢复回包形状。
- **补了什么**：`test_l1_proposal_direct...` 核对 `direct` 不改图且不生成 split；`test_adapters...` 核对重复调用结果稳定、输入不变。
- **无适用**：终态再事件、重复事件、乱序事件、过期工单回执属于 `L1Decomposer`/`L2Reasoner`/`NodeQueue`/`RecursiveRuntime`，本文件不实现状态机；不在此重复测试，亦不声称覆盖。相关既有测试在 `tests/test_recursive_runtime.py`、`tests/test_l1_decomposer.py` 等。

### 4.5 成对组合

- **查了什么**：高风险配对：`direct` × `split`；`bind` × 投影输出集合；`uses` × 就绪依赖集合；`prepare/behavior` × `implement`；L1 `inherits` × `inputs`；L3 `implement` × `stop` × `notes`；L0 `fact` × 观察 × 来源 × 请求身份；输入/输出 × Runtime 身份字段。
- **补了什么**：上述配对均在 `test_l1_output...`、`test_l2_output...`、`test_l3_input...`、`test_l0_input...` 中正反成对覆盖；`test_wire_version...` 覆盖四角色 × 代表性 Runtime 字段。
- **未回答组合**：L2 metadata × 非 plan/behavior/propose 动作（R-D07）；L1 已分解父节点再拆分/OR（R-D05）；L0 多来源冲突（R-D08）——上报不猜。

### 4.6 错误猜测

- **查了什么**：空对象/空字符串/纯空白；缺必需字段；额外未声明字段；错误类型/非标量；重复动作；伪造 Runtime 身份、`close`/`business_status`/`PASS`/权限字段；非法父义务/来源/输出端口；未使用的依赖；过期/部分/错误绑定证据；非 JSON `NaN/Infinity` 与敏感字段/secret-like 文本；重复调用确定性/输入副作用。
- **补了什么**：见第 3 节第 1、2、4、5、6、8、9、12、13、14、15 项；`test_validate_output...` 负责安全载荷和非 JSON。
- **未做/已上报原因**：并发/重入/幂等键复用/中断恢复不属于本文件（无状态纯函数）；“超长”无设计上限；重复数组项是否合法设计未定（R-D12）。

### 4.7 属性与蜕变

- **查了什么**：可写成不变量的性质：适配器确定性（同输入同 JSON canonical 输出）、无输入突变；L1 证据键对字典键重排不变、对任一绑定维度漂移变化；键顺序对 `l1_proposal` 结果不变；L0 `fact` 对 JSON 对象键序 canonical 等价；L3 `artifact_kind` 守恒（只信 Runtime 参数）；L2 `bind` 端口 kind 守恒（来自投影）；L0 事实信封身份守恒（只复制请求四字段）。
- **补了什么**：`test_adapters_are_deterministic_and_do_not_mutate_inputs`、`test_l1_child_evidence_key...`、`test_decomposition_proposal...`（重排等价）、`test_l0_input_and_answer...`（canonical 等价/身份守恒）、`test_l2_output...`（输出 kind 来自投影）、`test_l3_input...`（artifact_kind 来自可信参数）。
- **说明**：契约没有规定摘要算法或 JSON 规范化细节（R-D16），故不断言具体 digest 值，只测等价/漂移关系。

### 4.8 权限/隔离的反面、预算与中断交互、失败路径与部分成功

- **权限/隔离反面**：`test_l2_input...` 检查 `SIBLING_MARKER`/`ORACLE_MARKER`/`target`/任务身份不进入局部输入；`test_l1_output...` 拒绝模型提供 `node_id`/`acceptance`/`atomicity` 与 link `kind`；`test_wire...` 拒绝各角色 Runtime 字段；`test_validate_output...` 拒绝敏感载荷；`test_l3_input...` 拒绝模型提供 `artifact_kind`。本文件不做实际资源权限矩阵（Runtime 层负责），未声称验证权限门禁。
- **预算与中断交互**：本文件不接收/输出预算、深度、尝试、重试或工单字段，无交互路径；N/A，相关边界在 `RecursiveRuntime`/`NodeRounds` 测试，不重复也不冒充。
- **失败路径与部分成功**：`test_validate_output...` 非 JSON/敏感载荷不产生适配结果；`test_l1_child_evidence_key...` 缺/部分证据保留 `null` 而不伪造原子性；`test_l0...` 观察缺失/来源缺失/不匹配整体拒绝，不返回部分事实信封；`test_l2_output...` 非法 `bind`/未就绪 `uses` 整体拒绝，不返回部分绑定；`test_l3...` `stop` 不携带 `artifact_kind`/`content`，不冒充实现候选；`test_l1_proposal...` 非法输出先校验拒绝。

## 5. 实现与设计不一致/接口边界（只上报，不改源文件）

### 5.1 继承输入自动生成的 `purpose` 与“模型填”冲突

- 位置：`data_factory/role_schema.py::decomposition_proposal`（约 176–187 行）与 `docs/research/SCHEMA_RESPONSIBILITY.md` L1 表（约 43 行）、`CORE02_ROLE_CONTRACT.md` L1（约 24 行）。
- 原文：实现代码：
  > `witnessed = [(duty, checks[0]) for (duty, port), checks in coverage.items() if port == name and checks]`
  > `purpose: "Consume the declared inherited input.",`
  设计要求：
  > `children[].dependencies[].purpose`：**模型填**，“`purpose` 解释为何要消费该结果，图形或端口名无法确定目的。”
  > `split.<别名>` 的 `inherits: string[]` 只有端口名列表，没有 purpose/duty。
- 影响：模型无法为继承父依赖的输入选择/说明 purpose；多个 duty/check 使用同一继承端口时，`witnessed[0]` 的选择仅由字典插入顺序决定；`purpose` 是运行时硬编码的固定文本。当前新测试只验证继承源 producer/端口/acceptance_check，没有把这段硬编码文本锁为正确预期。设计书未定义该组合，列为 R-D03；实现侧建议改为明确输入字段或显式运行时默认规则，并要求测试能区分“模型填入”与“运行时默认”。
- 建议：见 R-D03；另加一个确定性规则测试（列首/列中/多 duty），在设计回答前不自行改源文件。

### 5.2 已有子节点再分解与 OR 父义务不可达

- 位置：`data_factory/role_schema.py::decomposition_proposal`（约 122–123 行）：
  > `if graph.children_of(parent.node_id): raise ValueError("role/1 L1 adapter expects initial decomposition")`
  与 `data_factory/node_graph.py::Obligation.__post_init__`：
  > `if self.mode not in ("AND", "OR") or (self.mode == "OR" and len(self.children) < 2): raise ValueError("OR obligations require at least two alternatives")`
  以及 `CORE_INVARIANTS.md` CI-02：
  > “可重新领取非原子节点并按反馈修订；合法局部契约可直入。”
  `CORE_ACCEPTANCE.md` CA-03/T6 要求结构修订；`SCHEMA_RESPONSIBILITY.md` L1 表说 `assignments[].mode` “读父级现行 AND/OR；该字段属于已授予的契约，提案无权改写”。
- 影响：`minari.role/1` 的 `decomposition_proposal` 只能处理没有子节点的父节点；一个有子节点的父节点不能在 role/1 路径中通过 `split` 追加/替换/重排子节点。另一方面，无子节点的父节点无法合法持有 OR 义务（`NodeGraph` 要求 OR 至少两个 alternatives），因此设计要求的“AND/OR 原样继承”在 role/1 新拆解路径中不可表达。既有 `tests/test_l1_decomposer.py::test_and_or_modes_are_preserved` 使用的是旧 proposal 格式，不能覆盖该新接口限制。
- 影响测试：本单未把“已分解父节点可再拆分”或“OR 新拆解”写成通过断言，因为设计书未明确修订是否必须使用新接口；按 R-D04/R-D05 上报。建议明确 role/1 修订是保留旧入口还是扩展 `decomposition_proposal`，以及 OR 父义务的输入载体。

### 5.3 适配器只做部分规范化，不能单独保证设计完整性

- 位置：`data_factory/role_schema.py::decomposition_proposal`（119–204 行）只检查未知父义务、继承/连线冲突、依赖覆盖；未检查 `assignments` 是否覆盖全部父义务、检查 `uses` 是否都为已声明端口、子 scope 是否包含于父 scope、依赖/义务环路。`l2_output`（217–246 行）只做字段映射和 `uses`/bind 覆盖；`primitives` 子集、`scope` 边界、`ask.input_port` 归属、标量类型由 `L2Reasoner._validate_output` 校验。`SCHEMA_RESPONSIBILITY.md` L1 51/41 行明确把“Runtime 校验集合及依赖覆盖”归 Runtime。
- 实测边界（临时运行，不改源文件）：对父义务 `o1/o2` 只提交 `o1` 且检查 `uses: ["not_an_input"]` 的 spec，`decomposition_proposal` 返回一个含未覆盖义务和未登记端口的提案；随后由 `L1Decomposer.submit` 的 `_assign`/`_acceptance` 拒绝。
- 判断：这不是确认的实现 bug（设计把最终图门禁归 Runtime），但“适配器调用者必须继续经过下游门禁”未在角色契约中写成明确前提；直接以 `decomposition_proposal` 返回值判断合法性会误判。本单测试选择验证适配器的机械映射与它自己声明的错误，不把漏校验锁为设计正确；下游 `L1Decomposer` 测试已有旧格式门禁覆盖，建议补 role_schema 输出直通下游的集成测试（见第 9 节）。

## 6. 设计书问题

### 6.1 矛盾

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议，不落盘） |
|---|---|---|---|---|---|
| R-D01 | `CORE02_ROLE_CONTRACT.md` L2 表（约 35 行）；`CORE_INVARIANTS.md` CI-08；`CORE_ACCEPTANCE.md` CA-06；`SCHEMA_RESPONSIBILITY.md` L2（约 71 行）；`role_schema.py::_L2_ACTIONS`（57 行） | 矛盾（同一字段两种合法形态） | CORE02：`behavior: string \| 提交局部行为`；CI-08：“BIR、BCS、Primitive 承载显式行为、契约、状态和可组合知识”；CA-06：“按所用行为出示有效 BIR/BCS 或有证明的兼容映射”；实现：`"behavior": ("intermediate_behavior", {"type": ["object", "string"]})` | `l2_output` 同时接受 string 与 object；`RecursiveRuntime._check_behavior` 对非 dict 行为拒绝，旧 `L2Reasoner` 路径仍接受 string；测试无法判断 string 是合法语义行为还是仅旧接口兼容形态 | 明确 minari.role/1 中 string 与 object 各自的适用入口和门禁；若要保留旧 string，唯一标注为 legacy/非语义关闭 |
| R-D02 | `SCHEMA_RESPONSIBILITY.md` L2（约 69 行）、`CORE02_ROLE_CONTRACT.md` L2 表（30–37 行）、L3 表（105–110 行）；`CORE_INVARIANTS.md` CI-08；`CORE_ACCEPTANCE.md` CA-06；`role_schema.py::_L2_ACTIONS`/`L3_OUTPUT`（56–73 行） | 矛盾/不完整（动作数量与字段清单不一致） | SCHEMA：“通过六种单键动作选择局部决策”；CORE02 L2 表只有 `ask/propose/plan/behavior/bind/stop` 六行；CI-08/CA-06 提“合法 Typed Hole”；实现 `_L2_ACTIONS` 有七个键（含 `typed_hole`）。CORE02 L3 表无 `notes`，SCHEMA 109 行称“可选 `notes`”，实现 `L3_OUTPUT` 有 `notes` | `test_f08...` 依赖 `typed_hole`，但读者按 CORE02 六种动作无法知道其合法性；`L3` 测试无法从 CORE02 判断 `notes` 是否允许；文档字段总数表也可能随之失真 | 将 `typed_hole` 正式加入 CORE02/SCHEMA L2 动作表并修正“六种”为七种（或明确列 legacy）；在 CORE02 L3 表补 `notes` 可选声明 |
| R-D03 | `CORE02_ROLE_CONTRACT.md` L1（约 24 行）；`SCHEMA_RESPONSIBILITY.md` L1 表（42–43 行）；`role_schema.py::decomposition_proposal`（176–187 行） | 矛盾/不完整（继承输入无输入字段却称 purpose 模型填） | CORE02 `inherits: string[]` 不含 purpose/duty；SCHEMA：`purpose` “模型填…图形或端口名无法确定目的”；实现自动写入 `"Consume the declared inherited input."`，并取 `witnessed[0]` | 模型无法表达继承输入的消费目的/所属义务；多个 duty/check 时选择无设计依据；测试只能锁定 producer/acceptance，不锁 purpose | 在 `inherits` 或 link 中增加显式 purpose/duty（或明确运行时默认文案与选择规则），写入角色契约后再测试 |

### 6.2 不完整与接口边界

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议，不落盘） |
|---|---|---|---|---|---|
| R-D04 | `SCHEMA_RESPONSIBILITY.md` 跨角色（约 139 行）；`CORE02_ROLE_CONTRACT.md` L1（约 24 行）；`recursive_runtime.py::_local_split`；`role_schema.py::l1_proposal`/`decomposition_proposal` | 歧义（修订入口与格式） | SCHEMA：“初次拆解适配器只收根提案；旧递归与修订保留旧入口”；CORE02：“根契约修订的 L1 投影用局部契约替代完整需求，并附上绑定该版本的局部提案及独立检查”；实现 `l1_proposal` 只允许根初始拆解，`decomposition_proposal` 被 Runtime 用于嵌套局部拆解/L1 修订 | 无法从设计书确定 L1/L2 修订是否应走 role/1 `split` 还是旧 proposal 格式；无法判断已有子节点的修订应由谁接收 | 明确“初始根拆解/嵌套局部拆解/契约修订”三类各自适配器、输入 schema 与是否允许替换子节点 |
| R-D05 | `CORE_INVARIANTS.md` CI-02；`CORE_ACCEPTANCE.md` CA-03/T6；`node_graph.py::Obligation.__post_init__`；`role_schema.py::decomposition_proposal`（122–123 行、202–203 行） | 不完整/实现限制 | CI-02：“可重新领取非原子节点并按反馈修订”；CA-03/T6 要反馈引发结构修订；实现 `if graph.children_of(parent.node_id): raise ValueError("role/1 L1 adapter expects initial decomposition")`；`Obligation` 的 `mode=="OR"` 要求 `len(self.children) >= 2` | role/1 新适配器无法对已有子节点的父节点做替换/追加，也无法为无子节点父节点表达 OR 义务；“AND/OR 原样继承”在新路径不可达，现有测试只覆盖旧格式 OR | 定义修订的保留/替换/删除子节点语义与 ID 稳定性；定义无子节点时的 OR 父义务如何由 L1 输出携带（或明确新接口只允许 AND 初拆） |
| R-D06 | `SCHEMA_RESPONSIBILITY.md` L1（52–56 行）；`CORE02_ROLE_CONTRACT.md` L1（24 行）；`role_schema.py::l1_child_evidence_key`（101–103 行） | 不完整/假定知识（可信原子性证据契约） | SCHEMA：`l1_child_evidence_key` “以任务、根、版本、别名、完整拆解提案绑定可信证据…缺证的字段展开为 null”；四 criteria 的“理由”为 Runtime 读取；未定义证据值类型、产生者、四项是否必须全有、冲突/部分评估的处理；`l1_child_evidence_key` 的 digest 算法也未在契约写明 | 测试只能断言键变化与 null/透传；无法从设计书构造合法/非法受信证据，也无法验证“缺失即非原子”的最终布尔判断（由 `L1Decomposer._child` 承担） | 发布可信原子性评估 envelope/字段表、四项判据及部分/冲突规则，并写明摘要只作不透明绑定或指定算法 |
| R-D07 | `SCHEMA_RESPONSIBILITY.md` L2（92–96 行）；`role_schema.py::L2_OUTPUT`（65–68 行） | 不完整（L2 可选字段 × 动作判定表） | SCHEMA 只说明 `uses`、`primitives`、`scope` 可选及各自含义，未列哪些动作允许；实现每个 `oneOf` 分支都允许 `uses/primitives/scope`；`implement` 只在 `behavior` 分支允许；设计也未定义 `stop`/`typed_hole` 携带 `scope`/`uses` 的语义 | 无法决定 `{"stop":"...","scope":{...}}`、`{"bind":...,"uses":[...]}`、`{"ask":...,"primitives":[...]}` 等组合应允许、忽略还是 Schema 拒绝；测试只测 plan/behavior/propose 的已说明字段 | 在 L2 动作表补充 `uses/primitives/scope/implement` 的适用动作与拒绝规则，或规定为全局可选元数据及其消费规则 |
| R-D08 | `CORE02_ROLE_CONTRACT.md` L0（约 43 行）；`SCHEMA_RESPONSIBILITY.md` L0（116、126、132 行）；`role_schema.py::L0_OUTPUT`（74–78 行）、`l0_answer`（273–289 行） | 不完整/歧义（事实值、观察与来源） | CORE02：“模型用 `fact` 摘要/选择实际观测值，Runtime 比对真实来源和原始值后回注”；SCHEMA：“`fact`（绑定键）”与“`facts` 模型用 `fact` 选择反馈内容”；`L0_OUTPUT` 的 `fact={}` 接受任意 JSON，`l0_answer` 用 `canonical` 比较且只检查 `source_refs` 真值；未定义多来源冲突、空观察、来源字段形状、比较失败后的具体错误契约 | 测试只能用单来源、完全相等的 JSON 值；无法从设计书推出多来源/空来源/部分观察的期望；`fact` 同时表示键和值，易误读（与 TEST-AUDIT-01 D-09 交叉） | 统一 `fact` 命名词（如 `requested_fact`/`fact_value`），明确定义 JSON 值类型、等价比较、冲突/空来源处理及 `source_refs` 结构 |
| R-D09 | `CORE02_ROLE_CONTRACT.md` L1（24 行）；`SCHEMA_RESPONSIBILITY.md` L1（51 行）及 L2（92–96 行）；`role_schema.py::decomposition_proposal`/`l2_output` | 不全（适配器 vs Runtime 校验职责） | CORE02：“全部原义务和子节点须被覆盖…图校验拒绝依赖环、越权与无进展环”；SCHEMA `acceptance[].input_ports`：“Runtime 校验集合及依赖覆盖”；实现 `decomposition_proposal` 只在自身检查未知义务/来源/依赖覆盖，未检查全父义务/uses 已登记/scope 包含；`l2_output` 将 `primitives` 子集/scope 边界留给 `L2Reasoner` | 直接调用 `decomposition_proposal` 可得到设计上非法提案；测试无法仅从该函数决定是否应拒绝，只能依赖下游；集成边界未定 | 明确“适配器只负责机械转换，所有输出必须经 Runtime 门禁”为规范前置条件，并在测试指南中列出必须联测的下游 gate；或把全部结构校验前移到验证入口 |
| R-D10 | `CORE02_ROLE_CONTRACT.md` L0（43 行）；`SCHEMA_RESPONSIBILITY.md` L0（116 行）；`role_schema.py::l0_input`（268–270 行） | 不完整（L0 输入契约） | CORE02 说 L0 接收 `question`、`fact`、`observation`，以及可选 `tools` 和 `lookup_status`；SCHEMA 说 `l0_input` 只有 `question`、`fact`、`observation`；实现 `l0_input` 只有 `safe`，无 `L0_INPUT` schema，也不验证空白 question/fact/observation 类型 | 无法确定 L0 输入空值/错类型/额外 `tools`、`lookup_status` 的责任边界；新测试只能验证 `l0_input` 精确三字段与透传，不能写 L0 输入无效类 | 定义 `L0_INPUT` schema 或声明它由 Runtime 预验证；明确 `tools`/`lookup_status` 放在 Runtime 信封还是模型可见输入 |

### 6.3 歧义与假定知识

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议，不落盘） |
|---|---|---|---|---|---|
| R-D11 | `CORE02_ROLE_CONTRACT.md` L1 输入表（11–14 行）；`role_schema.py::TEXT`（12 行） | 歧义（非空、含非空白、trim） | CORE02 同时用“非空字符串”“非空字符串数组”“端口名须含非空白字符”，而 `split.<别名>.goal`/check `method` 等只写 `string`；实现所有字符串统一 `pattern: r"\\S"`，拒绝纯空白但保留首尾空白，不 trim | 可接受/拒绝“空串、纯空白、前后带空白、内部多空白、Unicode 归一化”的测试无法仅按设计写明；目前测试只覆盖明确的空/纯空白及 `\S` 类 | 统一写成“非空（至少一个非空白字符）”或给出 `minLength`/trim 规则，并规定是否需要规范化 |
| R-D12 | `CORE02_ROLE_CONTRACT.md` L1（24 行）；`role_schema.py::_SCOPE`、`_L1_CHECK`、`L1_INPUT`/`L1_OUTPUT`（38–51 行） | 歧义（数组去重与层级不一致） | CORE02 只说 `scope`/`constraints`/`inherits`/`uses` 为字符串数组；实现 `L1_OUTPUT` 的 `_SCOPE`/`constraints`/`inherits`、`_L1_CHECK.uses`、`L2_OUTPUT` 的 `uses/primitives/scope` 使用 `unique=True`，而 `L1_INPUT` 的 `constraints`/`scope`数组没有 `unique=True`；下游 `NodeGraph.Scope`/`Node.constraints` 要求唯一 | 模型提交重复项是否合法未定义；根投影与子提案的唯一性语义不同；测试不能决定重复输入应接受/归一化/拒绝 | 明确所有数组的唯一性规则并统一 `L1_INPUT`/`L1_OUTPUT`；若去重，规定是在输入 Schema 还是 Runtime 规范化 |
| R-D13 | `CORE02_ROLE_CONTRACT.md` L0（43 行）；`SCHEMA_RESPONSIBILITY.md` L0（116、126 行）；`role_schema.py::L0_OUTPUT`（75–78 行） | 歧义（同一名字两个概念） | `l0_input` 的 `fact` 是“绑定键”/请求事实名；`L0_OUTPUT` 的 `fact` 是模型返回的实际观测值/摘要；`lookup.query.fact` 又是请求事实名；设计未用不同字段名区分 | 测试/实现容易混淆“键”和“值”；`fact={}` 接受任意 JSON，而 `lookup.query.fact` 是 `TEXT`，两者合法性不同 | 在文档和 wire 中区分键与值（如 `requested_fact` 与 `fact_value`），给出示例 |
| R-D14 | `SCHEMA_RESPONSIBILITY.md` L2（92 行）；`role_schema.py::l2_output`（237–246 行） | 不可验证（实际使用声明） | SCHEMA：“可选 `uses` 表示模型声称使用的就绪端口；查表生成端口到真实工件引用，Runtime 不补写消费声明”；未定义如何核对“声称实际使用”与行为/计划真实依赖是否一致 | `l2_output` 只能检查 `uses` 是就绪端口的子集；无法用有限 Schema 测试证明计划/行为确实使用或未使用某依赖；需要执行追踪/独立检查器才能判定 | 明确 `uses` 仅是“声明引用”而非“已核实实际使用”，或给出检查器/轨迹字段的可验证规则 |
| R-D15 | `SCHEMA_RESPONSIBILITY.md` L2（69 行）及对比表（9–14 行）；`role_schema.py::VERSION`（11 行） | 假定知识/不可验证（版本与声明字段计数） | 对比表给出总数/必填数（如 L1 19/11、L2 21/3），但设计书只给计数口径说明，未提供可执行清单；`VERSION` 是常量，跨角色说明“由调用侧登记在轨迹信封…按轨迹入口及显式版本选择解析器”，本文件没有版本字段或选择器 | 无法用本文件测试核对计数表或版本漂移解析；测试只能检查常量值与 Schema 结构有效性 | 增加机器可读的字段清单/计数检查脚本，或把计数表标为说明性指标；明确版本选择器所在模块与负例 |
| R-D16 | `SCHEMA_RESPONSIBILITY.md`（全篇未规定方言/哈希）；`role_schema.py`（5–9、101–103 行） | 假定知识（JSON Schema 方言、canonical、digest、CRITERIA） | 实现使用 `jsonschema.Draft202012Validator`、`canonical`、`digest` 与从 `l1_decomposer` 导入的 `CRITERIA`；设计书只说 Schema、`canonical` 对标、`l1_child_evidence_key` 绑定，未声明 JSON Schema 方言、SHA-256/规范化算法标准及四项 criteria 的规范名称/定义 | 实现者必须知道仓库惯例才能实现相等/摘要；测试只能断言关系不变量，不能断言摘要具体值；跨语言/独立实现有歧义 | 在角色契约中注明 RFC/方言、canonical JSON 规则与摘要标准（或声明摘要不透明），并列出 `CRITERIA` 名称与布尔聚合规则 |

### 6.4 完整性清单（相关设计面）

判据：实现者读到这里是否被迫猜。`SPECIFIED` = 可直接实现/测试；`VAGUE` = 提了但不可执行；`MISSING` = 没提；`N/A` = 给理由。

| 设计面 | 状态 | 依据与被迫猜点 | 影响 |
|---|---|---|---|
| L1 初始输入字段与完整需求投影 | SPECIFIED（字段集合/来源明确） | CORE02 L1 表、SCHEMA L1；`l1_input` 六字段与 caller requirements 明确 | 可直接测试；R-D11 的空白规则仍需补 |
| L1 split 字段、最小数量、端口类型复用、义务覆盖 | PARTIAL（字段与主要约束 SPECIFIED；全义务/uses/scope 校验归属 VAGUE） | CORE02 L1、SCHEMA L1；适配器 vs L1Decomposer 分工未写清（R-D09）；继承输入 purpose/duty MISSING（R-D03） | 适配器测试可覆盖映射，非法结构提案的拒绝位置需下游集成 |
| L1 direct 意图 | SPECIFIED（返回意图、不自动直入） | SCHEMA 61 行；Runtime 外部原子证据检查在 `RecursiveRuntime` | 可测 `l1_proposal` 返回 `None` 与 Runtime 负例 |
| L1 原子性可信证据 | VAGUE | SCHEMA 52–56 行只说 key 绑定/缺证 null/布尔派生，无证据 schema、四项判据、冲突处理；R-D06 | 无法从设计书生成受信证据正反例，只能测绑定与 null |
| L1 修订/已分解节点再拆分/OR 义务 | VAGUE/MISSING | CI-02/CA-03/T6 要修订；SCHEMA 139 行说旧入口保留修订；实现 `decomposition_proposal` 拒绝已有子节点，OR 义务另一处限制（R-D04/R-D05） | 新 role/1 修订与 OR 初拆无法确定实现/测试 |
| L2 局部输入投影与 local_results | SPECIFIED（字段/过滤职责明确） | CORE02 L2、SCHEMA L2；`l2_input` 字段映射、target 留 Runtime | 可测白名单过滤和可选字段 |
| L2 动作（ask/propose/plan/behavior/bind/stop） | PARTIAL（六个动作主要字段 SPECIFIED；metadata×动作、behavior 形态、实现门禁 VAGUE） | CORE02 L2 表、SCHEMA L2；R-D01/R-D07；`implement` × 检查结论见既有 RUNTIME D-07 | 适配器动作映射可测；语义关闭门禁由 Runtime/冻结校验负责，未在本文件验证 |
| L2 `typed_hole` | MISSING/矛盾 | CI-08/CA-06 提 Typed Hole，`role_schema` 有 `typed_hole`，但 CORE02/SCHEMA 动作表未列（R-D02） | 现有 `test_f08` 可作为证据，但无法从角色契约动作表推导 |
| L3 输入与候选（implement/stop/notes/artifact_kind） | SPECIFIED（除 notes 文档遗漏） | SCHEMA L3、CORE02 L3；R-D02 的 notes 遗漏；artifact_kind Runtime 固定 | 可测字段/候选守恒/stop |
| L0 输入/工具/观察/事实恢复 | PARTIAL（三输入/动作/精确身份 SPECIFIED；fact 值/来源/冲突/输入 schema VAGUE） | CORE02 L0、SCHEMA L0；R-D08/R-D10/R-D13 | 可测单来源 canonical 事实与身份信封；多来源/错误契约未定义 |
| Schema 版本、字段计数与跨版本兼容 | VAGUE/假定知识 | SCHEMA 对比表 + `VERSION` 常量；跨角色说轨迹显式版本选择但本文件无 selector（R-D15/R-D16） | 只能测常量与 schema 有效性，无法验证版本漂移 |
| 权限/隔离与安全反面 | PARTIAL（局部白名单/敏感载荷 SPECIFIED；完整权限矩阵不在本文件） | CI-05/CI-13、CA-05；`l2_input` 只透传校验后投影，Runtime 负责边界 | 本单只测输入白名单、字段封闭、敏感载荷；不声称完整权限矩阵 |
| 预算、状态迁移、中断恢复、幂等重放 | N/A（本文件无状态/预算） | `role_schema.py` 纯 schema/适配器；预算/状态/重放由 `RecursiveRuntime`、`NodeRounds`、`L1Decomposer` 管理等 | 不在本文件重复断言，未验证范围见第 9 节 |
| 冻结 BIR/BCS/Primitive 语义与正式准入 | N/A（下游协议） | SCHEMA 141 行：“冻结 BIR v0.2、BCS v0.1、Primitive v0.2 是下游语义工件协议，由原验证链处理” | 本单不改不签发；`l2_output` 只透传 behavior/primitives 形状，独立验证由 Runtime/Validator 负责 |

## 7. 变异自检

方法：复制 `data_factory/role_schema.py` 到 `/tmp/role_schema.before_mutations.py`；逐处用精确片段替换制造变异，运行对应新测试确认变红，最后无条件从原始字节恢复并校验 SHA-256。全部为临时验证，未落盘。

| 编号 | 手工变异（原片段 → 变异后） | 对应测试 | 结果 | 恢复 |
|---|---|---|---|---|
| M1 | `l2_output`：`if value.keys() != ports.keys():` → `if False and value.keys() != ports.keys():` | `test_l2_output_bind_coverage_scalar_boundaries_and_forbidden_claims` | CAUGHT（exit=1，缺/多端口不再拒绝） | 恢复后 SHA 一致 |
| M2 | `l2_output`：`if not set(response["uses"]) <= projection["dependencies"].keys():` → `if False and ...:` | `test_l2_output_bind_coverage_scalar_boundaries_and_forbidden_claims` | CAUGHT（exit=1，未就绪端口不再被拒绝） | 恢复后 SHA 一致 |
| M3 | `l0_answer`：`if canonical(response["fact"]) != canonical(observed_facts[fact]):` → `if ... == ...:` | `test_l0_input_and_answer_enforce_observations_sources_and_identity` | CAUGHT（exit=1，事实相等/不相等判断反转） | 恢复后 SHA 一致 |
| M4 | `decomposition_proposal`：`if set(incoming) & set(inherited):` → `if False and ...:` | `test_decomposition_proposal_rejects_conflicting_or_uncovered_wiring` | CAUGHT（exit=1，双来源不再拒绝） | 恢复后 SHA 一致 |
| M5 | `l1_child_evidence_key`：`digest([graph.task_id, parent_id or graph.root_id, graph.revision, label, split])` → 将 `graph.revision` 改为 `1` | `test_l1_child_evidence_key_binds_exact_contract_and_rejects_stale_evidence` | CAUGHT（exit=1，修订版本漂移不再使证据键失效） | 恢复后 SHA 一致 |

- 变异前 SHA-256：`14e32da005337271c06fa3c7f288e02bb66d50e7c50c698afb5bed71722042ad`；全部恢复后 SHA-256 相同，`cmp` 通过。
- 5/5 均被抓住；未发现等价变异（M1–M5 均为改变校验/比较/绑定语义，不是格式等价改写）。

## 8. 双模结果与改动清单

### 8.1 测试运行结果

| 模式 | 命令（仓库根目录，`.venv-df`） | 结果 |
|---|---|---|
| 常模（定向） | `.venv-df/bin/python -m unittest -v tests.test_role_schema` | `Ran 16 tests in 0.086s`，`OK`，skipped=0 |
| `-O`（定向） | `.venv-df/bin/python -O -m unittest -v tests.test_role_schema` | `Ran 16 tests in 0.084s`，`OK`，skipped=0 |

全部离线：只用内存中的 `NodeGraph`/字典 fixture 与 `TemporaryDirectory` 无关的纯适配器构造，无网络调用、无真实教师调用、无 Store/API 副作用；`configs/.env` 未触碰。

### 8.2 测试文件改动清单（无瞒报）

- **新增**：`tests/test_role_schema.py`，共 16 个 `test_*` 方法（第 3 节）；无 `skip`、无 `xfail`、无放宽断言、无修改既有断言。
- **删除**：0 项（审查前文件不存在）。
- **修改既有测试/源文件**：0 项；`data_factory/role_schema.py` 未修改，其他测试文件只读。
- **辅助函数**：`make_root`、`child_spec`、`link`、`l2_projection`、`l0_request` 仅为夹具构造，不增加测试项。

### 8.3 对 BIR/BCS 机制的改动

**无。** 未改动 `behavior_proto/`、`schemas/`、冻结 BIR v0.2/BCS v0.1/Primitive v0.2、`data_factory/scorer.py`、校验器、认证、证据等级、coverage 口径或正式数据准入。新增测试只检查 `role_schema` 的模型 wire 校验、字段适配与身份/来源边界，不批准任何 Primitive，不改变 BIR/BCS 的验证或导出路径。

### 8.4 提交与红线自查

- 未执行 `git add` / `git commit` / `git push`；工作区仅有本单新增测试与报告（源文件原本为未跟踪工作区文件，未改动字节）。
- 生产代码未新增 `flatten` / `chain` / `from_iterable` 等试点名（`role_schema.py` grep 0 命中）。
- 未泄露独立 Oracle、未触碰 H1–H20 保留集、未启用付费 API、未打印密钥或 `.env`。

## 9. 未验证范围与后续建议

- 本单按工单只运行 `tests.test_role_schema` 定向常模与 `-O`；未运行全仓 460 项套件、D1/D2 或冻结发布审计，不声称这些门禁通过。全量双模仍须由后续合入流程执行。
- 本文件职责限于 `minari.role/1` 的 schema 与纯适配器；未验证真实模型、网络、教师身份、并发/崩溃恢复、预算耗尽或无进展状态（由 `RecursiveRuntime`/`NodeRounds`/`L1Decomposer` 及其测试负责）。
- 未验证 role_schema 输出与下游 `L1Decomposer`/`L2Reasoner`/`L0Recovery`/`L3Composition` 的全部错误路径集成；现有下游测试主要使用旧 proposal/projection 形状。建议下一步在独立工单中增加“role_schema 适配输出 → 下游提交门禁”的端到端负例（未覆盖父义务、未声明 uses、scope 越权、重复/过期原子证据），前提是先回答 R-D09 的职责归属。
- 建议先处理设计书问题并明确实现决策：R-D01/R-D02（behavior 与 typed_hole/notes 动作表）、R-D03/R-D04/R-D05（继承输入、修订入口、已分解节点与 OR）、R-D06（原子性证据契约）、R-D08（L0 fact/来源）后再扩展更强的角色契约测试；本单不修改设计书或源文件。
