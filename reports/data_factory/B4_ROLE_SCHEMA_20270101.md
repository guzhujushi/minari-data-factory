# B4 · role_schema 实现一致性修复报告

2027-01-01 · 执行：ds · 基线 `de5c4d7` + A2–A6 未提交设计修订 + B1/B2/B3 未提交代码修订（未回滚）· 范围：`data_factory/role_schema.py`、`tests/test_role_schema.py`、本报告 · 零真实教师调用 · 不提交（无 `git add` / `commit` / `push`）

**结论。** B4 在 `role_schema.py` 内补齐 `minari.role/2` 目标模型 wire 与确定性适配器，并保持 `minari.role/1` 原版解码不变：审计 §5 的 3 项 role_schema 不一致中已修复 1 项（RS-I02）、非缺陷判定 1 项（RS-I03）、阻塞待确认 1 项（RS-I01 即 R-D03）；A2–A6「B 阶段登记」及 B1/B2/B3 转交中落点在 role_schema 的 27 个非待确认编号，已修复 20 项、非缺陷判定 5 项、阻塞/转交 2 项（L1-D13、NE:D-09 导出注册表部分）；11 条待确认核心语义中落点在 role_schema 的 `RR:D-03`、`R-D03`、`R-D06` 全部只登记、不按推荐方案实现。跨模块入图、Runtime 调用迁移、来源目录、统一证据 resolver 与 A6 目标导出 Schema 均未越界修改，统一汇总在 §7 供 C/D 阶段与用户裁决。`training_eligible=false`、`production_enabled=false`、`formal_export=false`、冻结 BIR/BCS/Primitive、Validator、coverage 口径和正式准入均未改变。定向双模 27/27 OK；变异自检 5/5 判红并恢复。

**定向双模（串行，仅本单测试文件）：** 常模 `.venv-df/bin/python -m unittest -v tests.test_role_schema`：`Ran 27 tests in 0.386s`，`OK`，skipped=0；`-O` 模 `.venv-df/bin/python -O -m unittest -v tests.test_role_schema`：`Ran 27 tests in 0.377s`，`OK`，skipped=0。**未运行**全量双模、D1/D2、冻结发布审计（按本单工单由 D3 Muse 脚本执行，见 §5.4）。**变异自检：** 5/5 处手工变异均被新测试判红，恢复后 `role_schema.py` SHA-256 与变异前一致（`376ea561f540740503608f2d262080ebd16f8c8b0173fb978c1f86ef0a45f2f3`）。

## 0. 依据、边界与机制口径

- 设计真源：`docs/research/CORE_INVARIANTS.md`、`docs/research/CORE_ACCEPTANCE.md`、`docs/research/CORE02_ROLE_CONTRACT.md`、`docs/research/SCHEMA_RESPONSIBILITY.md`（均为含 A2–A6 未提交修订的当前工作区，未改写）。
- 来源审计与报告：`reports/data_factory/TEST_AUDIT_role_schema_20261231.md` §5（3 项）；`A2_INTERFACE_SCHEMA_20270101.md`、`A3_STATE_SEMANTICS_20270101.md`、`A4_EVIDENCE_PERMISSION_20270101.md`、`A5_DECOMPOSITION_REVISION_20270101.md`、`A6_TRAINING_DATA_20270101.md` 的「B 阶段登记」；`B1_RUNTIME_NODE_EXPORT_20270101.md`、`B2_L1_L2_20270101.md`、`B3_L0_L3_20270101.md` 的转交清单。
- 修复口径：确定性机制归 Runtime/本地适配器；模型只填语义决策，机械字段不回给模型；可选字段条件必填/禁用用闭合 `oneOf` 或按投影编译的当轮分支表达；Schema 只管单条模型记录形状与标签边界，跨记录身份、版本、权限、证据和状态仍由 Runtime 复核；冻结语义校验不旁路。
- 本单只改 `data_factory/role_schema.py`、`tests/test_role_schema.py`、本报告。未改 `recursive_runtime.py`、`node_export.py`、`l0_recovery.py`、`l1_decomposer.py`、`l2_reasoner.py`、`l3_composition.py`、`node_graph.py`、`node_rounds.py`、`node_queue.py`、设计真源、配置、`.env`、`runs/` 或已终局 B1/B2/B3 报告。
- `minari.role/1` 原版 `L1_INPUT`、`L1_OUTPUT`、`L2_OUTPUT`、`L3_OUTPUT`、`L0_OUTPUT`、`OUTPUT_SCHEMAS` 及原函数保留；新增 `VERSION_V2 = "minari.role/2"`、`SUPPORTED_VERSIONS`、`OUTPUT_SCHEMAS_V2` 和 `validate_output(..., version=...)` 显式版本路由。旧记录不按形状猜测升级。

## 1. 逐项结案总表

### 1.1 11 条待确认核心语义（只登记，不按推荐方案先行实现）

| 编号 | 出处与定稿状态 | 本单落点与处理 | 结案 |
|---|---|---|---|
| `RR:D-03` | A2 待确认：L2 首轮 `initial_facts` | `role_schema.l2_input` / v2 `L2_INPUT_V2` 均未新增首轮事实通道；保持现行契约、依赖与反馈通道；不打开推荐方案 | 阻塞/待确认（本模块落点，仅登记） |
| `R-D03` | A2 待确认：继承依赖多覆盖的 `duty/purpose` 分支 | `_L1_CHILD` 仍保留兼容 `inherits: string[]`；未新增 `{port,duty,purpose}` 歧义分支；v1 `decomposition_proposal` 的兼容默认文本未改作定稿语义 | 阻塞/待确认（本模块落点，仅登记；同时见 RS-I01） |
| `R-D06` | A4 待确认：原子性四项独立评估、冲突与裁决 | `l1_child_evidence_key` 仍只做五维不透明绑定；未新增四项 `PASS/FAIL/UNKNOWN` 凭证信封或裁决字段 | 阻塞/待确认（本模块落点，仅登记） |
| `L3-D14` | A2 待确认：原始义务 ID/AND-OR 聚合 | `l3_composition` 范围外，转交跨模块清单 | 阻塞/待确认（范围外） |
| `L2-D18` | A3 待确认：OR 生效选择 | `l2_reasoner`/图语义范围外，转交跨模块清单 | 阻塞/待确认（范围外） |
| `L0-D05` | A3 待确认：跨版本事实重绑定 | `l0_recovery`/Runtime 范围外，保持严格版本拒绝 | 阻塞/待确认（范围外） |
| `L3-D06` | A3 待确认：可信归因分派 | `l3_composition` 范围外 | 阻塞/待确认（范围外） |
| `L3-D07` | A3 待确认：OR 组合范围 | `l3_composition` 范围外 | 阻塞/待确认（范围外） |
| `L1-D03` | A5 待确认：已有效原子凭证撤回 | `l1_decomposer` 范围外；B2 已落实批准前拒绝静默改写 | 阻塞/待确认（范围外） |
| `NE:D-01` | A6 待确认：隔离预览/正式训练 scope | `node_export` 范围外；`positive_examples()` 暴露面未改 | 阻塞/待确认（范围外） |
| `NE:D-13` | A6 待确认：正式评估切分例外与冲突组恢复 | `node_export`/切分范围外；分离定稿部分未越界实现 | 阻塞/待确认（范围外） |

> 11 条中落点在 `role_schema` 的 3 条（`RR:D-03`、`R-D03`、`R-D06`）均只登记、不按推荐方案先行实现；未发现“现实现已一致到可仅补测试锁定”的待确认语义。

### 1.2 role_schema 审计 §5 实现-设计不一致（3 项）

| 编号 | 位置与问题 | 本单处理 | 结案 |
|---|---|---|---|
| `RS-I01`（§5.1） | `decomposition_proposal` 的继承父依赖 `witnessed[0]` 与硬编码 `"Consume the declared inherited input."`；与 `SCHEMA_RESPONSIBILITY.md` 的 `purpose`“模型填”冲突 | 该语义分支属于 A2 待确认 `R-D03`：涉及唯一覆盖由 Runtime 派生、多覆盖要求模型显式 `duty/purpose` 的新分支。按工单不按推荐方案先行修改；保留旧兼容 wire 与现有测试边界 | 阻塞待确认（R-D03） |
| `RS-I02`（§5.2） | 已有子节点再分解被 `if graph.children_of(parent.node_id): raise ValueError(...)` 拒绝；无子节点 OR 父义务受 `node_graph.Obligation.__post_init__` 限制不可达 | 在 role_schema v2 侧新增三入口分离与显式修订 wire：`L1_REVISION_OUTPUTS`（`retain/replace/append/remove` + 条件 `contract`）、`l1_revision_proposal` 机械校验旧子节点恰好覆盖一次/别名唯一/链接引用；`decomposition_proposal` 对 OR 父义务保留 `assignments[].mode="OR"` 并有测试锁定。实际入图、`Obligation` 无子 OR 记录和修订接纳仍跨模块 | 已修复（role_schema 层；图接纳跨模块转交 §7） |
| `RS-I03`（§5.3） | `decomposition_proposal`/`l2_output` 只做部分规范化，不能单独保证设计完整性 | A2 `R-D09` 已定稿“适配器做结构校验和机械转换，Runtime 对跨记录规则及资格做门禁”；v2 适配器补齐形状、分支、枚举与机械转换，全父义务覆盖、图门禁、权限和证据仍由 Runtime 复核（见 §3） | 非缺陷判定（A2 R-D09 / SCHEMA「适配与接纳联测门禁」） |

### 1.3 A2–A6「B 阶段登记」与 B1/B2/B3 转交落点在 role_schema（27 个非待确认编号）

| 编号（来源） | 落点、处理与独立测试 | 结案 |
|---|---|---|
| `RR:D-01`（A2） | v2 结构化 `behavior` 仅对象；v1 旧文本保留在旧入口，不混称 v2。测试 `test_v2_l2_output_action_metadata_matrix_and_structured_behavior`、`test_v2_version_separation_static_schemas_and_closed_runtime_fields` | 已修复 |
| `R-D01`（A2） | 同 `RR:D-01`：按显式版本/入口分开历史文本与结构化 bundle；v2 `behavior` 不接受字符串 | 已修复 |
| `L2-D02`（A2） | 同 `R-D01`；递归 behavior 目标 wire 只收结构化对象，非递归历史文本仍由 v1 `l2_output` 解码 | 已修复 |
| `RR:D-09`（A2/B3） | v2 L0 使用 `observation_ref` 选择可信观察，Runtime 重建原值；不再让模型回填 `fact` 值。`l0_output_schema`/`l0_answer_v2`，测试 `test_v2_l0_output_observation_ref_lookup_clarify_and_stop` | 已修复 |
| `R-D08`（A2/B3） | v2 `requested_fact`/`observation`/`fact_value`/`source_refs` 分名；`l0_input_v2` 闭合 found/non-found 与工具分支；`l0_answer_v2` 核验可信观察键/值来源。测试 `test_v2_l0_input_observation_and_tools_conditions`、`test_v2_l0_output_observation_ref_lookup_clarify_and_stop` | 已修复 |
| `R-D13`（A2/B3） | 请求事实名、观察选择引用与可信原值分开表达：`requested_fact` / `observation_ref` / 观察记录 `fact_value`；v2 不接受模型 `fact` 值分支 | 已修复 |
| `RR:D-13`（A2） | `L2_PROPOSAL_V2` 三闭合分支（简写/显式 `parts`/契约变更）；适配器仅机械补齐与展开。测试 `test_v2_l2_propose_three_closed_branches_and_adapter_mapping` | 已修复 |
| `L2-D05`（A2） | 同 `RR:D-13`；显式 parts 仅允许 `parts`，简写禁用 `parts/contract_change`，契约变更必填 `goal/checks/contract_change`；部件复用 `_L1_CHILD` 并校验本地义务/边界 | 已修复 |
| `R-D02`（A2） | L2 七动作（含 `typed_hole`）与 L3 仅 `implement` 可带 `notes`：A2 定稿已明确，现有 v1 与 v2 `L2_OUTPUT_V2`/`L3_OUTPUT` 均闭合；v2 测试锁定动作互斥和 `notes` 条件 | 非缺陷判定（A2 R-D02/L2-D01） |
| `L2-D01`（A2） | 同 `R-D02`；`typed_hole` 为递归局部未决动作，必填原因、禁用关闭字段；v2 递归包含、非递归禁用 | 非缺陷判定（A2 L2-D01） |
| `R-D07`（A2/B2） | v2 L2 动作级元字段：`ask/propose/stop/typed_hole` 禁用；`plan/behavior/bind` 允许 `uses/primitives/scope`；仅 `behavior` 可带 `implement: true`。测试 `test_v2_l2_output_action_metadata_matrix_and_structured_behavior` | 已修复 |
| `R-D09`（A2） | 适配器职责为结构校验与机械转换，跨记录规则交 Runtime；v2 新增结构化校验，但父义务全覆盖、图环/越权、真实消费、独立证据仍由 Runtime 门禁。见 §3 与 §7 | 非缺陷判定（A2 R-D09） |
| `L1-D04`（A2/B2） | 角色 wire 先经适配器，旧 `L1Decomposer.submit` 只收内部 `{children,assignments}`；本单提供 `l1_v2_proposal`/`l1_revision_proposal` 目标适配与版本路由，Runtime/L1 调用迁移登记阻塞 | 非缺陷判定（旧契约边界）；v2 适配已补 |
| `R-D10`（A2/B1） | v2 `L0_INPUT_V2` + `l0_input_v2`：始终要求 `question/requested_fact/lookup_status`；`found` 必填 `observation` 且禁 `tools`，非 found 禁 `observation`、有授权工具时必填且枚举匹配（否则禁用）；测试 `test_v2_l0_input_observation_and_tools_conditions` | 已修复 |
| `L2-D04`（A2/B2） | v2 `l2_input_v2` 投影 `applicable_obligations`、闭合 `goal/boundary`，递归必填 `local_results`、非递归禁用；过滤 `target`/任务身份/额外字段。测试 `test_v2_l2_input_projection_and_closed_feedback_branches` | 已修复 |
| `L2-D14`（A2/B2） | v2 `l2_output_schema(projection)` 按投影输出编译 `bind`：空输出禁用 bind，有输出必含全部键、禁额外键、值按端口类型校验；测试 `test_v2_l2_compiled_bind_types_uses_primitives_scope_and_plan_checks` | 已修复 |
| `L0-D01`（A4/B3） | v2 `l0_answer_v2` 以 `observation_ref` 绑定可信观察，核请求事实名、可信原值与来源非空唯一，生成身份/事实/来源回注信封；测试 `test_v2_l0_output_observation_ref_lookup_clarify_and_stop` | 已修复（role_schema 层；l0/Runtime 迁移见 §7） |
| `L0-D03`（A2/B3） | role_schema v2 已在 L0 模型输入/输出表达 `observation`、`observation_ref`、`lookup_status`、`tools` 条件；l0 内部步骤 `payload.observation_refs`/工具 grant 仍属 l0/Runtime，登记跨模块 | 已修复（role_schema 输入输出 wire；内部 payload 转交） |
| `L0-D10`（A2/B3） | v2 L0 输出为闭合 `oneOf`：`lookup`/`observation_ref`/`clarify`/`stop`，禁用未声明包装与模型自填事实值；`l0_answer_v2` 仅用可信记录重建事实信封 | 已修复 |
| `L0-D17`（A4/B3） | v2 回包只接受当前 `requested_fact` 的可信 `observation_ref` 或非事实动作；`facts` 值由 Runtime 可信记录重建，拒绝模型值、伪造身份和额外字段 | 已修复（role_schema 层；Runtime/L0 迁移见 §7） |
| `L1-D10`（A5） | `decomposition_proposal` 与 v2 `l1_revision_proposal` 校验显式端口连线、继承/连线冲突、检查 `uses` 必覆盖目的端口；独立无消费分支允许缺省连线；真实消费由独立证据另证。测试 `test_v2_l1_revision_schema_and_adapter_cover_all_explicit_operations` 与既有 wire 测试 | 已修复 |
| `R-D04`（A5/B1/B2） | v2 三入口分流：初拆 `L1_INITIAL_OUTPUT_V2`/`l1_v2_proposal(entry="initial")`，L2 嵌套局部拆分走 `L2_PROPOSAL_V2` 非变更分支，契约/结构修订走 `L1_REVISION_OUTPUTS`/`l1_revision_proposal(entry="revision")`；旧 v1 初拆保留。测试 `test_v2_l1_revision_schema...`、`test_v2_l2_propose...` | 已修复（role_schema 入口 Schema/适配；Runtime/L1 接纳转交） |
| `R-D05`（A5/B2） | v2 修订对象四分量 `retain/replace/append/remove` 必填可空，`replace` 必含 `child_ref/part`，无旧孩子时禁 retain/replace/remove；适配器核旧子节点恰覆盖一次、别名唯一、链接与义务引用；`decomposition_proposal` 保留父 AND/OR 模式（OR 无子节点构造仍受 node_graph 限制） | 已修复（role_schema wire/适配；图接纳与 OR 契约记录转交） |
| `L2-D10`（A4/B2） | v2 `l2_input_v2` 闭合 feedback 五分支（首轮省略；`independent_failure`/`feedback`/`gap`/`gap_expired`/`decomposition_change`），保留 `diagnostic_ref/reason_code/check_code/observed` 等公开字段；旧投影只做可判定的机械桥接，缺分支证据时拒绝而不猜。测试 `test_v2_l2_input_projection_and_closed_feedback_branches` | 已修复（role_schema 输入 Schema/适配；L2Reasoner 生产侧迁移转交） |
| `R-D14`（A4/B2） | `uses` 仅为模型声明，真实端口消费由执行轨迹/独立检查核验；role_schema 只核就绪投影子集并保留声明，不把声明当事实。见 §3 | 非缺陷判定（A4 R-D14） |
| `L1-D13`（A4/B2） | 旧 atomicity 字符串仅兼容载荷、新接纳重查可信引用的完整入口在 Runtime/L1Decomposer 读取与凭证登记；role_schema 现有 `l1_child_evidence_key` 只提供绑定键，不伪造可读评估引用或裁决 | 阻塞/转交（跨 Runtime/L1；与待确认 R-D06 分开） |
| `NE:D-09`（A6/B1） | role_schema 侧新增 `VERSION_V2`/`SUPPORTED_VERSIONS`/`OUTPUT_SCHEMAS_V2`/显式 `validate_output(version=...)` 与 v2 解析器；node_export 的来源版本注册表、RD09/EXP10 指纹、`minari.role/2` 路由与混合版本排除需跨模块实现。测试 `test_v2_version_separation...` | 阻塞/转交（role_schema 版本层已补；导出注册表跨模块） |

### 1.4 结案计数

| 口径 | 已修复 | 非缺陷判定 | 阻塞/转交 | 阻塞待确认 | 合计 |
|---|---:|---:|---:|---:|---:|
| 审计 §5 role_schema（3 项） | 1（RS-I02） | 1（RS-I03） | 0 | 1（RS-I01） | 3 |
| A2–A6 B 阶段登记 / B1–B3 转交落点 role_schema（27 个非待确认编号） | 20 | 5 | 2（L1-D13、NE:D-09） | 0 | 27 |
| 本单相关合计（不含 11 条待确认单列） | 21 | 6 | 2 | 1 | 30 |
| 11 条待确认核心语义（全部只登记） | 0 | 0 | 0 | 11（其中 role_schema 落点 3） | 11 |

> 审计 §5 与 B 阶段登记按 B1/B2/B3 既有口径分别计数，不合并重叠项（例如 RS-I01 与 R-D03 分别列出）；`L1-D13`、`NE:D-09` 的 role_schema 部分已落地，但完整结案需跨模块接线，故按阻塞/转交计。

## 2. 源码改动清单与关键符号

全部改动仅在 `data_factory/role_schema.py`；`VERSION="minari.role/1"` 及原 5 个输出 Schema、`OUTPUT_SCHEMAS`、`validate_output` 不带版本参数的调用路径、`l1_input`、`l1_child_evidence_key`、`l1_proposal`、`decomposition_proposal`、`l2_input`、`l2_output`、`l3_input`、`l3_candidate`（默认 v1）、`l0_input`、`l0_answer` 的既有行为保持不变。

1. **版本与路由**：新增 `VERSION_V2="minari.role/2"`、`SUPPORTED_VERSIONS`、`OUTPUT_SCHEMAS_V2`、`validate_output_v2`，并给 `validate_output` 增加显式 `version=` 参数（默认仍为 `minari.role/1`；未知版本抛 `ValueError`）。`l3_candidate` 增加 `version` 参数保留默认兼容。v1 不按 JSON 形状猜测 v2，历史记录仍由 v1 解码。
2. **L1 v2（R-D04/R-D05/L1-D10/RS-I02）**：
   - `L1_INITIAL_OUTPUT_V2`（与初拆目标同形：`split|direct`）、`L1_REVISION_TRIGGERS`、`L1_REVISION_OUTPUTS`（`contract_change` 必填非空 `contract`；`structural_feedback`/`decomposition_intent` 禁用 `contract`）。
   - `_l1_revision_schema`：`retain/replace/append/remove` 四分量必填可空，`replace` 必含 `child_ref/part`；`_L1_CHILD` 复用为部件模型 wire，模型不填 `node_id/acceptance/atomicity` 与端口类型。
   - `l1_v2_proposal` / `l1_revision_proposal`：初始根只返回意图或机械提案；修订只做机械转换和结构校验（别名唯一、旧子节点精确覆盖一次、旧引用/父义务/继承端口/链接输出与检查 `uses` 校验），不自行建图、不把 Runtime 派生字段回写模型。无旧孩子时 `retain/replace/remove` 非空被拒；空修订保留为可解析无差异草案，实质差异由 Runtime 判定。
   - `decomposition_proposal` 保持旧版；对具备 OR 父义务的初拆输入保留 `assignments[].mode="OR"`（测试用最小投影夹具验证），旧版“已有子节点拒绝”仅保留在 v1 初始路径，v2 修订由 `l1_revision_proposal` 接收。
3. **L2 v2（R-D01/R-D07/L2-D04/L2-D05/L2-D10/L2-D14/RR:D-13）**：
   - 输入：`L2_FEEDBACK_SCHEMA` 五闭合分支；`L2_INPUT_V2_RECURSIVE`/`L2_INPUT_V2_NONRECURSIVE` 与 `L2_INPUT_V2`；`l2_input_v2` 只投影白名单字段（`goal` 仅 `contract/inputs/outputs/checks/obligations`，`applicable_obligations` 仅 `id/requirement`，`boundary` 仅 `reads/writes/constraints`），递归必含 `local_results`、非递归禁用，过滤 `target`、任务身份、兄弟和审计字段。`_normalise_l2_feedback` 对已有 v2 分支只保留契约字段；对旧 `gap_response` 仅在单事实可判定时机械桥接；对 `kind` 缺失或信息不足的旧反馈直接拒绝而不猜测。
   - 说明：`gap` 分支的可选“可见来源句柄”在目标文档中未给字面字段名，本实现取 `source_ref`（与仓库引用命名惯例一致）；不把该字段当作 Store 读权或证据 URI，来源绑定仍由 Runtime 复核。
   - 输出：`L2_PROPOSAL_V2` 三闭合 `oneOf` 分支；`_l2_v2_branch`/`_static_l2_output_v2`/`L2_OUTPUT_V2` 对每个动作关闭未声明字段，`ask/propose/stop/typed_hole` 禁用元字段，`plan/behavior/bind` 按动作允许 `uses/primitives/scope`，仅 `behavior` 允许 `implement: true`；`behavior` 在 v2 只收对象，v1 字符串仅留旧解码。
   - 投影编译：`l2_output_schema(projection)` 从当轮投影编译 `uses` 枚举、`primitives` 枚举、`scope` 读写枚举、`ask.input_port` 枚举、`plan.check` 可见集合、`bind` 精确键集合与端口标量类型（空输出时禁用 `bind`，非空时必填全部键且禁额外键）；`_validate_l2_parts_v2` 校验部件义务、继承端口、范围收窄和连线 `uses`；`l2_output_v2` 仅做机械适配并保留原始动作边界。
4. **L0 v2（R-D08/R-D10/R-D13/RR:D-09/L0-D01/L0-D10/L0-D17）**：
   - 输入：`L0_INPUT_V2`、`l0_input_schema(available_tools=..., observation_refs=...)`、`l0_input_v2`：闭合 `question/requested_fact/lookup_status`；`found` 必填 `{observation_ref,fact_value}` 且禁 `tools`；非 found 禁 `observation`、有授权工具时按投影精确枚举必填 `tools`，无选项则禁用。`fact_value` 支持 `null/false/0/""/[]/{}` 合法 JSON 值。
   - 输出：`L0_OUTPUT_V2`（`lookup`/`observation_ref`/`clarify`/`stop` 闭合 `oneOf`）；`l0_output_schema` 按当轮编译 lookup 工具枚举/当前 `requested_fact`、observation 引用枚举并条件禁用 `clarify`；`l0_answer_v2` 只接受可信 `observation_ref` 选择，从 Runtime 提供的观察记录重建 `facts`、`source_refs` 和身份信封，缺观察/来源/事实名不符/模型自填 `fact`/伪造身份均拒绝。
5. **L3 v2**：`L3_OUTPUT_V2 = L3_OUTPUT`，保持 `implement`+可选非空 `notes` 与 `stop`（禁 `notes/implement`）两闭合分支；v2 不新增任何 Runtime/业务/训练字段。
6. **安全与确定性**：所有 v2 校验入口先 `safe(response)`；适配器不修改输入，字典/别名输出固定排序，投影白名单过滤机械字段。

## 3. 非缺陷判定依据

| 编号 | A2–A6 / 设计真源依据 | 本单核对 |
|---|---|---|
| `RS-I03` | A2 `R-D09` 定稿：“适配器做结构校验和机械转换，Runtime 对跨记录规则及资格做门禁”；`SCHEMA_RESPONSIBILITY.md`「适配与接纳联测门禁」列明 Schema/适配器、Runtime 接纳、持久化下游三层职责。 | `decomposition_proposal`/`l2_output` 的局部规范化设计如此；v2 适配器补形状与可本地判定约束，父义务全覆盖、图门禁、权限与证据仍交 Runtime，不把适配器输出当已接纳结果。 |
| `R-D02` | A2 `CORE02_ROLE_CONTRACT.md`「L2 局部决策」七动作含 `typed_hole`；L3「局部实现」仅 `implement` 可带非空 `notes`。 | 现有 `L2_OUTPUT`/`L3_OUTPUT` 已与定稿一致，v2 保留并补动作互斥/禁用测试，无需修正“六动作”旧文档描述（设计真源未改，来源报告已定稿）。 |
| `L2-D01` | A2：“`typed_hole` 是递归局部未决动作，保留冻结工件的合法性门禁”；`CORE02`：「typed_hole…声明受阻的局部行为」。 | v2 递归 Schema 含且仅含 `typed_hole` 非空原因分支，非递归 v2 不含；不授予关闭/PASS/FAIL；冻结工件校验由既有验证链负责。 |
| `R-D09` | 同 `RS-I03`。 | 非缺陷；适配与 Runtime 联测边界见 §7 的跨模块接入项。 |
| `L1-D04` | A2：“角色 wire 先经适配，submit 只收旧内部契约”；`SCHEMA`「L1 需求与初始拆解」；A5「结构入口与条件 Schema」。 | 旧 `L1Decomposer.submit/apply_local` 只收 `{children,assignments}` 是既定兼容边界；v2 适配器/入口 Schema 本单已提供，调用侧切换归跨模块。 |
| `R-D14` | A4：“`uses` 为声明，真实依赖另取轨迹/独立证据”；`SCHEMA` L2：“`uses` 表示模型声称使用的就绪端口…实际消费另证”。 | role_schema 只校验 `uses` 属于当轮就绪投影并保留声明；不将声明当实际消费，真实消费由执行轨迹/独立检查核验。 |

## 4. 测试改动清单（无瞒报）

- 修改文件：`tests/test_role_schema.py`，测试方法数 **16 → 27**（新增 11 个 `RoleSchemaV2ContractTests` 方法）；修改方式为在导入列表追加 v2 符号并追加新测试类。
- **删除**：0 项。
- **跳过 / xfail / 放宽断言**：均为 0。既有 16 个测试的断言、夹具、测试目标未放宽、未删除、未跳过；未删除或修改其他测试文件。
- 新增 11 项独立测试（每项对应 §1 的修复或边界）：

| 新测试方法 | 对应项 | 关键覆盖（先锁定/复现再实现） |
|---|---|---|
| `test_v2_version_separation_static_schemas_and_closed_runtime_fields` | 版本路由、四套状态边界 | `minari.role/1` 与 `/2` 分离；未知版本拒绝；4 角色 v2 校验、空对象/双动作/跨角色动作拒绝；Runtime 生命周期、业务验收、训练标签/认证字段（`close/business_status/PASS/FAIL/UNKNOWN/verdict/label/outcome/training_eligible/...`）全部被 Schema 拒绝。 |
| `test_v2_l1_revision_schema_and_adapter_cover_all_explicit_operations` | RS-I02/R-D04/R-D05/L1-D10 | `retain/replace/append/remove` 必填与条件 `contract`；初拆/修订/`direct` 互斥；别名唯一、旧子节点精确覆盖一次、未知旧引用、未知父义务拒绝；无旧孩子时旧节点操作拒绝；链接指向保留/新部件及检查 `uses` 校验；v1 初拆拒绝已有子图与 v2 修订分流。 |
| `test_v2_l1_initial_preserves_or_mode_and_keeps_legacy_routes_separate` | RS-I02/L1-D10/R-D04 | OR 父义务初拆机械保留 `assignments[].mode="OR"`；v2 direct 仍为意图；v1/v2 分离；模型伪造 `node_id` 被 `_L1_CHILD` 拒绝。 |
| `test_v2_l2_input_projection_and_closed_feedback_branches` | L2-D04/L2-D10/RR:D-03 边界 | 递归输入必含 `local_results`、非递归禁用；白名单过滤目标/任务/兄弟/审计字段；五 feedback 分支正反例、首轮省略、观察值标量/任意 JSON 边界；旧 gap/L1 反馈仅机械桥接，信息不足旧反馈拒绝不猜。 |
| `test_v2_l2_output_action_metadata_matrix_and_structured_behavior` | R-D01/R-D07/L2-D02/L2-D05/RR:D-13 | 七动作最小合法响应；元字段动作级矩阵；`implement` 仅 `behavior:true`；v2 behavior 仅结构化对象、v1 字符串仍留旧入口；空检查集禁用 `plan`；非递归禁用 `typed_hole`。 |
| `test_v2_l2_compiled_bind_types_uses_primitives_scope_and_plan_checks` | L2-D14/R-D07 | 空输出禁用 `bind`；有输出缺键/多键拒绝；`integer/number/string/boolean/null/自定义端口`标量类型反例（含 bool 冒充 integer、float 冒充 integer、数组/对象）；`uses`/`primitives`/`scope` 超出投影拒绝；`plan.check` 不可见拒绝；合法适配映射断言。 |
| `test_v2_l2_propose_three_closed_branches_and_adapter_mapping` | RR:D-13/L2-D05 | 简写/显式 parts/契约变更三分支互斥与必填禁用；适配器补齐 scope、保留 parts 原样、校验投影义务/继承/范围/链接 `uses`；顶层元字段在 propose 禁用。 |
| `test_v2_l0_input_observation_and_tools_conditions` | R-D10/R-D08/R-D13 | found 必填 observation/禁用 tools 与空 JSON 值；非 found 禁 observation、按可用工具精确枚举必填/禁用 tools；空白/未知状态/额外字段拒绝；请求身份不回流。 |
| `test_v2_l0_output_observation_ref_lookup_clarify_and_stop` | RR:D-09/R-D08/R-D13/L0-D01/L0-D10/L0-D17 | `observation_ref` 只能选可信枚举并重建身份/事实/来源；可信值 `null/false/0/""/[]/{}` 边界；模型 `fact` 值、未知引用、伪造身份、多余动作拒绝；lookup 工具枚举/当前 `requested_fact`/旧 `query.fact`/额外字段；found 时禁 clarify；空 clarify/stop 拒绝。 |
| `test_v2_l3_boundary_and_four_state_labels_stay_out_of_model_wire` | L3-D04（role_schema 侧）/A3 状态边界 | L3 implement/stop/notes 组合正反例；stop/typed_hole 不携带 `business_status/verdict/label`，模型输出不混入 Runtime/业务/训练标签（实际映射归 node_export/A6）。 |
| `test_v2_adapters_are_deterministic_and_do_not_mutate_inputs` | 确定性/对账 | v2 六个适配入口重复调用 canonical 相等、输入深拷贝前后不变。 |

## 5. 验收数据与未验证范围

### 5.1 定向双模（串行执行，未跑全量）

| 模式 | 命令（仓库根目录） | 结果 | 跳过 |
|---|---|---|---:|
| 常模 · test_role_schema | `.venv-df/bin/python -m unittest -v tests.test_role_schema` | `Ran 27 tests in 0.386s`，`OK` | 0 |
| `-O` · test_role_schema | `.venv-df/bin/python -O -m unittest -v tests.test_role_schema` | `Ran 27 tests in 0.377s`，`OK` | 0 |

### 5.2 变异自检（5/5 判红，全部恢复并校验 SHA-256）

方法：备份 `data_factory/role_schema.py` 到 `/tmp/role_schema.before_mutations.py`；逐处精确替换制造变异，运行 `tests.test_role_schema`，最后从原始字节恢复并核对 SHA-256。

| 编号 | 手工变异（原片段 → 变异后） | 触发的对应测试 | 结果 | 恢复 |
|---|---|---|---|---|
| M1 | `_static_l2_output_v2` 中 behavior 分支 `{"type": "object"}` → `{"type": ["object", "string"]}`（放宽结构化行为条件） | `test_v2_l2_output_action_metadata_matrix_and_structured_behavior`（及 v2 静态行为反例） | CAUGHT（exit=1；字符串 behavior 不再被拒） | 恢复后 SHA 一致 |
| M2 | `l2_output_schema` 中 bind 动态分支 `"required": sorted(bind_port_schemas)` → `"required": []`（放宽必填端口） | `test_v2_l2_compiled_bind_types_uses_primitives_scope_and_plan_checks` | CAUGHT（exit=1；缺端口不再拒绝） | 恢复后 SHA 一致 |
| M3 | `l0_input_v2` 的 `if lookup_status == "found":` 后 `if available_tools:` → `if False and available_tools:`（放宽 found 禁用 tools） | `test_v2_l0_input_observation_and_tools_conditions` | CAUGHT（exit=1；found+tools 不再拒绝） | 恢复后 SHA 一致 |
| M4 | `_object` 的 `"additionalProperties": False` → `True`（放宽闭合/标签混写防线） | `test_v2_version_separation_static_schemas_and_closed_runtime_fields` 等 | CAUGHT（exit=1；Runtime/业务/训练字段不再被拒） | 恢复后 SHA 一致 |
| M5 | `L1_REVISION_OUTPUTS` 的 `contract_required=(trigger == "contract_change")` → `False`（放宽契约修订条件必填） | `test_v2_l1_revision_schema_and_adapter_cover_all_explicit_operations` | CAUGHT（exit=1；contract_change 缺 contract 不再拒绝） | 恢复后 SHA 一致 |

变异前/恢复后 `data_factory/role_schema.py` SHA-256：`376ea561f540740503608f2d262080ebd16f8c8b0173fb978c1f86ef0a45f2f3`；5/5 均被测试判红，未发现等价变异。

### 5.3 未运行声明（按工单口径，不冒充全量验收）

- **全量双模**：未运行（按工单由 D3 Muse 脚本执行）；本单未取得全量 460 项数字。
- **D1/D2**：未运行。
- **冻结发布审计**：未运行（且 `reports/data_factory/semantic-kernel-v03/verify_release.py` 已过期，按 AGENTS 不用它验收）。
- **独立核心验收**：CA-01..CA-09 未在本单独立复验，CA-10 不在本轮；本单测试只计开发证据。
- **真实教师/网络/Store 真实轨迹/独立 Oracle**：零真实教师调用，未联网，未触碰 `runs/`、`configs/.env` 或密钥；未启用付费 API。
- **红线自查**：未 `git add`/`commit`/`push`；未使用 `git add -A`；生产代码 grep `flatten|chain|from_iterable` 0 命中；未改冻结 BIR/BCS/Primitive、Validator、scorer、coverage 口径或正式准入；未改设计真源。

### 5.4 受影响 CI/CA 与未验证范围

受影响不变量/门槛（均为设计对应关系，不是通过声明）：CI-02/03/05/06/07/08/09/10/12/13；CA-01/03/04/05/06/07/08/09；CA-10 排除。已兑现的是 `role_schema` 纯函数/JSON Schema 层：模型动作闭合、元字段条件禁用/必填、投影枚举与 bind 键/类型编译、反馈分支闭合、L0 观察引用与工具条件、v1/v2 版本分离和标签边界。**未验证**：Runtime 实际选用 v2 解析器、跨记录身份/版本/权限/证据/预算、入图与修订实效、L2Reasoner 目标反馈生产、L0Recovery 内部 payload、Store 四路对账、独立权限/语义探针及任何核心验收。

## 6. 对 BIR/BCS 机制的改动

**无。** 未修改 `behavior_proto/`、`schemas/`、冻结 BIR v0.2、BCS v0.1、Primitive v0.2、`data_factory/scorer.py`、Validator、认证/证据等级、coverage 口径、安装/准入或正式导出。`minari.role/2` 的 `behavior` 分支仅校验模型候选为结构化对象；真正语义 PASS/冻结门禁仍在既有 `behavior_proto.validator.validate`、`L2Reasoner._validate_frozen_behavior` 与 `RecursiveRuntime._check_behavior` 路径，本单不签发任何 Primitive/行为凭证。`training_eligible=false`、`production_enabled=false`、`formal_export=false` 保持不变。

## 7. 跨模块阻塞汇总清单（供 C/D 阶段与用户裁决）

> 下列条目未在本单修改（按范围红线不回头改 B1/B2/B3 文件）；均需跨模块接线或独立批准，不能由 role_schema 单测替代。

| 类别 / 归属 | 编号与当前阻塞 | 建议下一阶段动作 |
|---|---|---|
| Runtime / `recursive_runtime.py` | 目标 v2 调用迁移：`_initial_split/_local_split/_reason/_recover/_implement` 仍调用 v1 `l1_input/l1_proposal/l2_input/l2_output/l0_input/l0_answer/l3_candidate`，尚未按入口/模式显式选用 `VERSION_V2` 与 v2 适配；`l0_answer_v2` 的 lookup 输出 `query.requested_fact` 与旧 Runtime `query.fact` 不同；`l1_revision_proposal`/`l2_input_v2`/`l2_output_v2` 需 Runtime 配置入口编译与原始响应绑定。 | 由后续 Runtime 接线单统一显式版本路由、调用快照、原始/适配对账；先保证 v1 历史读回不变，再切目标入口。 |
| Runtime / `recursive_runtime.py` | `RR:D-03`（L2 首轮 `initial_facts`）、`R-D06`（原子性四项裁决）、`L0-D05`（跨版本重绑定）、`L2-D18`（OR 生效选择）等待确认；`RR:D-11` 剩余（provider 身份/授权/准入快照）、`RR:D-17`（权限快照矩阵）、`L1-D08`（分解意图调度消费）、`RR:D-15`（`node_queue` 的 `INTERRUPTED` Runtime 接线）、`L2-D09/L0-D14`（`GAP_NOT_NEEDED` 挂起前已有事实查询，不得打开 RR:D-03）。 | 待确认项等待用户批准原范围；其余按 Runtime/队列/allowlist 单独工单实现并做独立探针。 |
| `l1_decomposer.py` + `node_graph.py` | `R-D04/R-D05/RS-I02` 的实际入图：`L1Decomposer.submit/apply_local` 尚无 v2 修订对象接纳、保留/替换/追加/删除的节点差异与精确失效；`NodeGraph.Obligation.__post_init__` 仍要求 OR 至少两个 `children`，无法表示 A5 的无子节点 `mode=OR, allocation=pending` 未分配契约记录；`RR:D-12` 后提拆/直入事件与 `L1-D02` 入口细节需与 Runtime 对齐。 | 增加受控 v2 修订接纳/图差异与 OR 未分配契约记录（不直接伪造 `Obligation.children`）；先固定反例再做独立 CA-03/06 验证。 |
| `l1_decomposer.py` / Runtime / A4 来源 | `L1-D13` 可信原子性证据入口：旧 `atomicity` 字符串/空值仍走兼容解析，需要 Runtime/role_schema/L1 之间传递可读且获准使用的评估引用（与待确认 R-D06 分开）；`L1-D16` 逐来源 `source_inheritance` 信封缺权威来源目录；`L1-D01` 拒绝提案保留/脱敏已由 B2 部分修复，跨模块来源目录与导出仍需核对。 | 先定可信证据入口与来源目录（不在 role_schema 伪造许可/权限/裁决），再接 L1 接纳。 |
| `l2_reasoner.py` | `L2-D10` 目标反馈生产：当前 `_feedback` 递归仍产出 `{ref,checks,gap_response,prior_plan}`/L1 延续 `output_revision/proposal_digest` 等旧形状；role_schema v2 只接受闭合 target 分支，旧 `{ref,checks}` 因缺 `kind/check_code/reason_code` 被拒绝，需 L2Reasoner 产出 `diagnostic_ref/check_code/reason_code/observed/fact_key/fact_value/prior_plan_ref`；`L2-D04` 投影内部仍用 `ancestor_obligations` 旧名，由 v2 映射；`L2-D07` 旧非递归注入 checker 迁移；`L2-D11` 剩余授权/准入快照；`L2-D12` 统一 L2 工件信封与完整事件绑定；`L2-D18` 待确认。 | 先让 L2 投影/反馈产目标闭合字段并对账旧记录；不把旧形状猜成 v2；保留旧非递归兼容入口。 |
| `l0_recovery.py` | `L0-D03` 目标内部 `payload.observation_refs`/工具 grant 字段和 `L0-D01/D10/D17` 的 `l0_answer_v2` 观察选择回注接线；`L0-D11` 权威 grant/读范围/内容摘要授权目录缺失；`L0-D05` 待确认；现有 `L0Recovery.respond` 仍接收 `facts/source_refs` 兼容信封，需 Runtime 把 v2 `observation_ref` 解析成可信事实后传入。 | 由 L0/Runtime/来源目录工单补内部 payload 与权威 grant；保持未授权/冲突不唤醒；不打开 RR:D-03。 |
| `l3_composition.py` | `L3-D04` 严格 PASS 分支禁用 `responsible_node_id` 的跨模块调用方迁移（`expansion_trial`/`rd09_trial` 旧调用方）；`L3-D09` 取消回执/重派授权字段；`L3-D21` 统一行为/validator 证据 resolver（L2 私有 `l2:<digest>` 未物化 Store 信封）；`L3-D22/L3-D15/L3-D18` 来源继承、独立根检查回执、统一 ACL/工件信封；`L3-D02/I10` 取消终态与 B1 终局 `FAILED` 口径冲突；待确认 `L3-D06/D07/D14` 只登记。 | 与 B1 联合迁移取消终态与调用方；先建统一 resolver/根检查回执，再改 L3 接纳；L3-D14/D06/D07 等待批准。 |
| `node_export.py` / A6 目标版本 | 待确认 `NE:D-01`（隔离预览/正式 scope 与 `positive_examples()` 暴露面）、`NE:D-13`（正式评估例外/冲突组恢复）；已定稿但未在本单实现的 `NE:D-02/03/04/05/07/08/09/10/11/12/15` 目标行/分组/标签/对账/幂等/来源/输入掩码/注册表；`NE:D-06` 剩余全字段扫描/NOT_RUN 消费；`NE:D-14` 版本字面量、路径、标签常量登记。role_schema 仅提供 v2 模型 wire 与 `VERSION_V2`/`OUTPUT_SCHEMAS_V2`，不冒充 A6 导出 Schema。 | 由 node_export/A6 后续版本实现目标行 Schema、连通分量分组、原子发布与来源门禁；`NE:D-01/13` 未获批前保持现门禁与零正式导出。 |
| 其他跨模块残留 | `RR:D-05` 模型/tokenizer 可信计数（教师适配器/NodeRounds 字节账）；`L2-D12`/`L1-D16`/`L3-D22`/`NE:D-10` 统一来源/工件信封；`tests/test_node_acceptance.py::test_local_l3_failure_probe_and_separate_composition_verification` 既有断言与 A4 L3-D10 公开观察格式不匹配（B3 已登记，非本单文件）。 | 单列计量/来源/测试同步工单；不降低认证、来源、证据或准入标准。 |

## 8. 完成核对与报告末尾清单

### 8.1 各结案类型计数

- 审计 §5 role_schema：**已修复 1、非缺陷判定 1、阻塞待确认 1**（合计 3）。
- A2–A6 B 阶段登记 + B1/B2/B3 转交落点 role_schema（27 个非待确认编号）：**已修复 20、非缺陷判定 5、阻塞/转交 2**。
- 本单相关非待确认合计（审计 + B 登记，按口径分别计）：**已修复 21、非缺陷判定 6、阻塞/转交 2、阻塞待确认 1**（RS-I01）。
- 11 条待确认核心语义：**阻塞/待确认 11**（仅登记；其中 role_schema 落点 3：`RR:D-03`、`R-D03`、`R-D06`；其余 8 跨模块）。

### 8.2 改动文件清单（均未 `git add` / `commit` / `push`）

- `data_factory/role_schema.py`（新增 v2 常量、Schema、编译器和确定性适配器；保留 v1）
- `tests/test_role_schema.py`（16 → 27 项，新增 11 个 v2 契约/反例测试）
- `reports/data_factory/B4_ROLE_SCHEMA_20270101.md`（本报告）

### 8.3 定向双模结果

- 常模 `tests.test_role_schema`：`Ran 27 tests in 0.386s`，`OK`，skipped=0。
- `-O` `tests.test_role_schema`：`Ran 27 tests in 0.377s`，`OK`，skipped=0。
- 未跑全量 460 项、D1/D2、冻结审计；按工单由 D3 Muse 脚本执行。

### 8.4 变异自检结果

- 5/5 判红（M1 behavior 放宽、M2 bind 必填放宽、M3 L0 found tools 放宽、M4 关闭字段放宽、M5 revision contract 必填放宽）；全部恢复并核对 SHA-256 `376ea561f540740503608f2d262080ebd16f8c8b0173fb978c1f86ef0a45f2f3`。

### 8.5 跨模块阻塞汇总清单（摘要）

详见 §7：Runtime v2 调用迁移与待确认语义；L1/NodeGraph 修订入图与 OR 未分配契约；L1-D13 可信原子性入口；L2Reasoner 目标反馈生产与 L2 工件/授权；L0 内部 observation_refs/grant 目录；L3 统一证据 resolver/取消终态/根检查回执；node_export/A6 目标导出 Schema 与 NE:D-01/D-13 待确认；RR:D-05/L2-D12/L3-D22/NE:D-10 来源与计量残留；`tests/test_node_acceptance.py` 既有不匹配。


