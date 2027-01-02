# D1 · 结案矩阵终版（ds）

2027-01-01 · 工作区基线 `63f8357` 加既有未提交收敛改动 · 只读汇总，只新增本报告 · 零真实教师调用 · 不暂存/提交/推送

## 结论先行

1. **123 条设计问题全部逐条结案，无遗漏、无重复。** 分母为 `reports/data_factory/DESIGN_TRIAGE_MATRIX_20270101.md` 的 123 个唯一编号；本报告逐项矩阵共 123 行，编号集合与该分母完全相等。终局分布：**已定稿并实现 55、已定稿未实现 36、待用户-GPT 确认 11、实验验证待 D5 7、非问题（说明）14**，合计 **123**。
2. **A 阶段对账闭合。** A2–A6 的 109 条为 98 条定稿 + 11 条待确认；其中 98 条定稿在本矩阵拆为 **55 实现 + 36 未实现 + 7 实验验证待 D5**。余下 14 条为 A1 的“工程细节直接定”，本矩阵按**非问题（说明）**登记，但明确保留工程配置/协议登记欠账，不写成已定稿或已验收。
3. **44 项实现-设计不一致全部逐项结案并对账。** 审查原表实列 45 个标识（`L2-I10` 计入；`L3-I7` 是自述非设计反例的观察项，不计入 44）。按 44 口径：**修复 38、非缺陷 2、阻塞转交 2、待确认 2**，合计 **44**；`L3-I7` 单列为非缺陷观察项。与 B1–B4 各单计数逐项相加一致。
4. **C 阶段转交全部纳入附表。** C1 26 个旧入口处置为 2/17/4/2/1；13 项能力为已接通 6、部分接通 6、整项丢失 0、隔离保留 1。局部缺口 6（G-01..G-06）、跨阶段缺口 6（G-07..G-12）、FIM 正式未接通、正式准入/安装/发布/执行 0 均单列归属与阻塞级别；不把离线替身写成真实能力。
5. **12 项待裁决只登记、不替裁。** 11 条核心语义（`RR:D-03`、`R-D03`、`L3-D14`、`L2-D18`、`L0-D05`、`L3-D06`、`L3-D07`、`R-D06`、`L1-D03`、`NE:D-01`、`NE:D-13`）加 C2 现行根回执责任 P-01 共 12 项，均列出问题、影响面和确认人；未按任何推荐方案先行实现。
6. **D 阶段前置已列清单，未执行。** D2 独立复验输入、D3 全量双模范围、D4 四路对账输入、D5 试生产前置与额度报批信息只列清单；`training_eligible=false`、`production_enabled=false`、`formal_export=false` 维持，真实教师调用 0、真实新样本 0、正式 FIM/AI Review/G4 准入/安装/发布 0。
7. **对 BIR/BCS/Primitive/Validator/coverage 机制的改动：无。** 本单只新增本报告，不修改源码、测试、配置、`.env`、`runs/`、设计真源或冻结路径；不把离线测试、固定夹具、实现者自测或业务 PASS 写成独立 CA 验收。

## 0. 口径、状态与证据边界

### 0.1 终局状态定义

| 状态 | 判定口径 |
|---|---|
| 已定稿并实现 | A2–A6 有明确设计落点，且当前工作区存在可复核的实际入口/调用链/持久化或导出/定向测试证据，题述规则本身没有未闭合的关键跨模块缺段。仅覆盖该规则，不等于 CA/正式生产通过。 |
| 已定稿未实现 | 设计已定稿，但当前实际入口或调用链仍缺关键段、仍走旧 wire/旧状态、仅完成局部适配，或只是模块/函数存在；写明缺口归属。 |
| 待用户-GPT 确认 | 属于 11 条核心语义变更或由用户明确裁决的事项；当前只保留旧门禁、旧记录和暂停范围，不按推荐方案实现。 |
| 实验验证待 D5 | A1 判定“须集成实验验证”，或只能由真实/独立探针、独立审查、真实训练/试生产证明；当前仅有结构实现或开发证据，不冒充真实能力或 CA 通过。 |
| 非问题（说明） | 属 A1“工程细节直接定”的确定性约定、常量、编码或配置登记问题，不构成核心语义矛盾；不代表该工程登记已完成，相关欠账转入后续工程单/D5。 |

**证据口径。** “已实现”按实际入口 → 调用链 → 执行证据（开发/离线与真实分开）→ 持久化 → 导出/消费核对；“模块存在”“局部函数完成”“B 单范围内已修复”不自动升级为完整实现。C2/C4/C5/C6/C7 的 HTTP fixture、MockTransport、临时 Store、固定夹具均只记开发/离线证据；真实教师、真实新样本、真实 FIM、真实 AI Review、正式导出均为 0/false。CA-10 不在本轮。

### 0.2 123 条状态总分布与分组对账

| 原审查源（分母） | 已定稿并实现 | 已定稿未实现 | 待用户-GPT 确认 | 实验验证待 D5 | 非问题（说明） | 合计 |
|---|---:|---:|---:|---:|---:|---:|
| 01 recursive_runtime（17） | 10 | 4 | 1 | 2 | 0 | 17 |
| 02 role_schema（16） | 7 | 2 | 2 | 1 | 4 | 16 |
| 03 l1_decomposer（17） | 8 | 5 | 1 | 1 | 2 | 17 |
| 04 l2_reasoner（19） | 12 | 3 | 1 | 1 | 2 | 19 |
| 05 l0_recovery（17） | 9 | 4 | 1 | 0 | 3 | 17 |
| 06 l3_composition（22） | 8 | 8 | 3 | 1 | 2 | 22 |
| 07 node_export（15） | 1 | 10 | 2 | 1 | 1 | 15 |
| **合计（123）** | **55** | **36** | **11** | **7** | **14** | **123** |

**与 A2–A6 的交叉对账：** A2–A6 处理 109 条（98 定稿 + 11 待确认）。本矩阵中 98 条定稿对应 55 + 36 + 7 = 98；11 条待确认对应本矩阵“待用户-GPT 确认”11；余下 14 条为 A1 工程细节，对应“非问题（说明）”14。无交叉重计。

### 0.3 与 B 阶段“本单已修复”口径的差异说明

B1–B4 的“已修复”是各自工单范围内的局部修复计数（例如 B4 的 v2 Schema/适配器、B1 的行扫描与标签、B3 的 L3 输入规范化）。D1 按工单验收口径复核**当前实际入口/调用链/持久化/导出**后，凡仍有跨模块未接线、目标版本未落地或只在离线夹具生效者，归入“已定稿未实现”并写明归属。因此本矩阵的 55/36 是 D1 终局口径，**不能反推 B1–B4 各单计数错误**；两套口径分别保留、可逐项对上。

### 0.4 证据缩写映射（表内 `A2`、`B1`、`C3` 等均指以下仓库路径）

| 缩写 | 完整相对路径 |
|---|---|
| A2 | `reports/data_factory/A2_INTERFACE_SCHEMA_20270101.md` |
| A3 | `reports/data_factory/A3_STATE_SEMANTICS_20270101.md` |
| A4 | `reports/data_factory/A4_EVIDENCE_PERMISSION_20270101.md` |
| A5 | `reports/data_factory/A5_DECOMPOSITION_REVISION_20270101.md` |
| A6 | `reports/data_factory/A6_TRAINING_DATA_20270101.md` |
| B1 | `reports/data_factory/B1_RUNTIME_NODE_EXPORT_20270101.md` |
| B2 | `reports/data_factory/B2_L1_L2_20270101.md` |
| B3 | `reports/data_factory/B3_L0_L3_20270101.md` |
| B4 | `reports/data_factory/B4_ROLE_SCHEMA_20270101.md` |
| C2 | `reports/data_factory/C2_NEW_PRODUCTION_ENTRY_20270101.md` |
| C3 | `reports/data_factory/C3_MIGRATION_COMPLETENESS_20270101.md` |
| C4 | `reports/data_factory/C4_SCORING_MULTICANDIDATE_20270101.md` |
| C5 | `reports/data_factory/C5_PRIMITIVE_RETRIEVAL_NOMINATION_20270101.md` |
| C6 | `reports/data_factory/C6_INCOMPLETENESS_ROUTING_20270101.md` |
| C7 | `reports/data_factory/C7_TASK_CONSTRUCTOR_20270101.md` |

## 1. 123 条设计问题逐项结案矩阵

> 列说明：影响列来自 A1 分诊矩阵原行显式摘录；“结案结论”同时给出原问题落点与终局缺口/归属；“证据”列报告名均在仓库根目录相对路径下，代码符号用于复查实际入口。A1 原号中 `RR:D-xx` 与 `NE:D-xx` 继续消歧。

### 1.1 01 recursive_runtime（17 条）

| 编号 | 影响 CI/CA | 终局状态 | 结案结论（原问题落点、决定或缺口与归属） | 证据（报告路径 / 代码符号） |
|---|---|---|---|---|
| `RR:D-01` | CA-06、CI-08 | 已定稿并实现 | 结构化 behavior 进入冻结语义验证，旧自由文本仅保留 legacy 解码；受守卫入口按 role/2 拒绝字符串。 | A2 结案；B1/B2/B4；`recursive_runtime.py::RecursiveRuntime._check_behavior`「behavior requires a structured BIR/BCS bundle」、`l2_reasoner.py::_validate_frozen_behavior`；reports/data_factory/C2_NEW_PRODUCTION_ENTRY_20270101.md C1 能力表 |
| `RR:D-02` | CA-01、CA-05 | 已定稿并实现 | 基础设施中断单列为 `INTERRUPTED`，业务缺证仍为 `UNKNOWN`；中断结算、任务终态和 L0 放弃路径已落并测试。 | A3 结案；B1 `_settle_interruption`/`RecursiveRuntime.step`；`node_export.py::_finalize_row` 中断标签；B4 §5.4 |
| `RR:D-03` | CA-05、CI-05 | 待用户-GPT 确认 | 待用户/GPT 确认：递归 L2 首轮是否新增版本绑定 `initial_facts`、来源权限及同键恢复；当前不新增事实通道。 | A2 待确认；B1 §1.1、B2 §1.1、B4 §1.1、C3 §8.4 P-02；`role_schema.py::l2_input`、`l2_reasoner.py::L2Reasoner._projection` |
| `RR:D-04` | CA-01 | 已定稿未实现 | step/run 已补 `INTERRUPTED`/`STOPPED_NO_PROGRESS` 及流程/结算/业务分层，但 `PAUSED`/`RECONCILING`/`CANCELLED` 无对应入口；余段归 D2/后续 Runtime 接线。 | A3 结案；B1 §1.3 RR:D-04「已修复（范围内）」并登记剩余；B2 `node_queue.WORK_STATES` 仅补 `INTERRUPTED`；C3 G-12 |
| `RR:D-05` | CA-05、CI-10 | 已定稿未实现 | 模型/tokenizer 可信 token 计量未实现：预算结算仍用 canonical UTF-8 字节代理，provider usage 不写回 `NodeRounds`，缺失 usage 未标 estimated；归 D2/D5 前置。 | A3 结案；B1 §5.1、B2 §1.3「仍以 canonical 字节计量」；C3 G-01；`recursive_production.py::reported_usage`、`recursive_runtime.py::_call` |
| `RR:D-06` | CA-05、CI-06、CI-10 | 已定稿并实现 | 按节点版本比较可信状态指纹，连续无进展达阈值触发 `STOPPED_NO_PROGRESS`；Runtime 与 `NodeRounds._no_progress` 已接线并测试。 | A3 结案；B1 RR:D-06；B2 `node_rounds.py::NodeRounds._no_progress`；`recursive_runtime.py::_reason/step` |
| `RR:D-07` | CA-06、CI-08、CI-12 | 已定稿并实现 | `behavior+implement` 的意图由检查与权限派生 `READY`/`WAITING_FOR_EVIDENCE`/`FLOWBACK`/`STOPPED` 派发回执，不自动进入 L3。 | A3 结案；B1 RR:D-07；`recursive_runtime.py::RecursiveRuntime._reason/_implement`「IMPLEMENTATION_DISPATCH」 |
| `RR:D-08` | CA-06、CI-12 | 已定稿并实现 | 局检与后置接纳分别结算；缺证归 `REJECTED`/`EVIDENCE_UNVERIFIED`，输出绑定错配写 `OUTPUT_BINDING_REJECTED` 且 L3 work 失败，不写 DONE。 | A3 结案；B1 RR-I01/RR-I02/RR:D-08；`recursive_runtime.py::_evidence/_implement`；C2 忽略深层根反证 |
| `RR:D-09` | CA-05、CA-08、CI-05、CI-13 | 已定稿并实现 | 模型选择可信观察引用，Runtime 回注唯一原值；多来源冲突保留为缺口而不唤醒 L2；受守卫 L0 观察路径使用 v2。 | A2 结案；B1 RR:D-09、B3 L0-D01、B4 `l0_answer_v2`；`recursive_runtime.py::ProjectArtifacts.lookup`「conflicting project artifact facts」；reports/data_factory/C2_NEW_PRODUCTION_ENTRY_20270101.md |
| `RR:D-10` | CA-05 | 已定稿并实现 | 可见 tools 在投影前按节点读范围、阶段和 grant 过滤，无 project 读范围时不再列出 `project_artifact`；执行时重核。 | A4 结案；B1 RR-I03/R-D10；`recursive_runtime.py::_root_interaction/_recover`；C2 权限探针 1/6 变异判红 |
| `RR:D-11` | CA-06 | 已定稿未实现 | 已落实际绑定派生、显式选择严格同集、`provider_revision` 正整数与冻结校验；但 provider 身份、授权策略和准入登记快照未接通，归 D2/D5/后续 allowlist 工单。 | A4 结案；B1 §1.3 RR:D-11、B2 §1.3「授权登记转 B3/B4」；`recursive_runtime.py::_check_behavior`、`l2_reasoner.py::_validate_primitives`；reports/data_factory/C5_PRIMITIVE_RETRIEVAL_NOMINATION_20270101.md |
| `RR:D-12` | CA-01、CI-02、CI-04 | 已定稿并实现 | 合法 L1 `direct` 需可信原子性证据，写 `DIRECT` 事件并保持同一节点进入 L2，不造分解轮次或新图版本。 | A3 结案；B1 RR:D-12 非缺陷、L1-D02；`recursive_runtime.py::_initial_split/_advance`；B4 §7 仍记 v2 调用迁移边界 |
| `RR:D-13` | CA-03、CI-02、CI-03 | 已定稿并实现 | L2 propose 简写只委派模型明确提出的一项局部责任，机械继承端口/义务并走图门禁；简写、显式 parts 与契约变更分支已校验。 | A2 结案；B1 RR:D-13、B2 `_validate_parts`、B4 `L2_PROPOSAL_V2`；`recursive_runtime.py::_local_split`、`role_schema.py::decomposition_proposal` |
| `RR:D-14` | CA-05、CI-10 | 已定稿未实现 | 同任务恢复拒绝改变 `Limits`、提额须新建任务已实现；但“关联前次身份/预算差异”的显式关联入口仍未定义/实现，归 D2/后续 Runtime 工单。 | A3 结案；B1 §1.3 RR:D-14 非缺陷并登记关联入口未定义；`recursive_runtime.py::step`「resume requires the original budget limits」 |
| `RR:D-15` | CA-05 | 已定稿并实现 | 中断时在途派发被隔离且不重发，L0 请求 `abandon(retry=False)`，任务按 `INTERRUPTED` 结算；`NodeQueue.interrupt` 已补，但受守卫 Runtime 仍以 `FAILED_TERMINAL` 枚举 work，残留枚举统一归 D2。 | A3 结案；B1 RR:D-15、B2 `node_queue.WORK_STATES/NodeQueue.interrupt`；`recursive_runtime.py::_settle_interruption`；C2 中断/预算探针 |
| `RR:D-16` | CA-06 | 实验验证待 D5 | 冻结 gate、非空 `effective_view` 与可读 PASS 证据的局部检查已有；完整入口覆盖、独立权限/语义探针和真实模型执行未证实，留 D5 前实验与 D2 独立复核。 | A4 结案；B1 RR:D-16 局部；`recursive_runtime.py::_check_behavior/_verify_checks`；C2 §2、C3 §8.3 D2/D5 |
| `RR:D-17` | CA-05 | 实验验证待 D5 | 权限矩阵快照（身份/资源/阶段/grant 的 expected/actual）与审查端标记探针未实现；当前只有局部权限过滤测试，留 D5 前实验验证并由 D2 独立复验。 | A4 结案；B1 RR:D-17 阻塞/转交；`recursive_runtime.py::_insert_event` 无矩阵快照；C3 G-12、§8.3 D2/D5 |

### 1.2 02 role_schema（16 条）

| 编号 | 影响 CI/CA | 终局状态 | 结案结论（原问题落点、决定或缺口与归属） | 证据（报告路径 / 代码符号） |
|---|---|---|---|---|
| `R-D01` | CA-06、CI-08 | 已定稿并实现 | `minari.role/1` 历史文本与 `minari.role/2` 结构化 behavior 按显式版本/入口分开解码；v2 不接受字符串，受守卫入口 `wire_version=VERSION_V2`。 | A2 结案；B4 R-D01/RR:D-01；`role_schema.py::VERSION_V2/OUTPUT_SCHEMAS_V2/validate_output`；`recursive_production.py::ProductionRuntime.wire_version` |
| `R-D02` | CA-06、CI-08 | 已定稿并实现 | L2 为七动作（含递归 `typed_hole`），L3 仅 `implement` 可带非空 notes；v2 用闭合 `oneOf` 限制动作及元字段。 | A2 结案；B2 L2-D01；B4 R-D02/L2-D01；`role_schema.py::L2_OUTPUT_V2/L3_OUTPUT` |
| `R-D03` | CA-03、CI-02、CI-08 | 待用户-GPT 确认 | 待用户/GPT 确认：继承依赖的唯一/多覆盖/零覆盖分支及模型 `duty/purpose` 表达；当前 `decomposition_proposal` 仍按首项兼容，不按推荐方案先行实现。 | A2 待确认；B1 §1.1、B4 `decomposition_proposal`/`_L1_CHILD`、C3 §8.4 P-03；reports/data_factory/A5_DECOMPOSITION_REVISION_20270101.md A2–A5 总表 |
| `R-D04` | CA-03、CI-02、CI-03 | 已定稿未实现 | v2 初拆/局部提案/L1 修订三类入口与适配器已建；但受守卫 Runtime 的初拆/修订仍调用 v1 `l1_input`/`l1_proposal`/`decomposition_proposal`，实际入图和接纳未切到 v2，归 D2/后续 Runtime 接线。 | A5 结案；B4 R-D04 与 §7「L1/NodeGraph 实际入图」；`recursive_runtime.py::_initial_split/_local_split`；reports/data_factory/C2_NEW_PRODUCTION_ENTRY_20270101.md |
| `R-D05` | CA-03、CI-02 | 已定稿未实现 | v2 `retain/replace/append/remove` 条件 wire 与适配器已建；`NodeGraph.Obligation` 仍不能表达无子节点 OR pending，L1 v2 修订未接入实际 L1Decomposer 入图，归 D2/后续 Graph 工单。 | A5 结案；B4 R-D05/RS-I02 §7；`role_schema.py::L1_REVISION_OUTPUTS`、`node_graph.py::Obligation.__post_init__` |
| `R-D06` | CA-01、CA-03、CA-06、CI-02 | 待用户-GPT 确认 | 待用户/GPT 确认：原子性裁决者、四项评估充分性、冲突处理及受影响入口；当前只保留绑定键和原可信门槛，不新增裁决政策。 | A4 待确认；B1 §1.1、B2 §1.1、B4 §1.1、C3 §8.4 P-09；`role_schema.py::l1_child_evidence_key`、`recursive_runtime.py::_assess` |
| `R-D07` | CA-05、CA-06、CI-08 | 已定稿并实现 | v2 按动作限制 `uses/primitives/scope/implement`：`ask/propose/stop/typed_hole` 禁用元字段，仅 `behavior` 可带 `implement`；受守卫 L2 输出走 v2。 | A2 结案；B2 R-D07 转交、B4 R-D07；`role_schema.py::L2_OUTPUT_V2/l2_output_schema`；`recursive_production.py::_l2_output` |
| `R-D08` | CA-05、CA-08、CI-05、CI-13 | 已定稿并实现 | v2 L0 分开 `requested_fact`/`observation_ref`/可信 `fact_value`/`source_refs`；受守卫入口使用 `l0_input_v2` 与 `l0_answer_v2` 回注观察。 | A2 结案；B3 L0-D01、B4 R-D08；`role_schema.py::L0_INPUT_V2/L0_OUTPUT_V2`；`recursive_production.py::_recovery_decision` |
| `R-D09` | CA-06、CA-08、CI-09、CI-13 | 已定稿并实现 | 明确适配器只做结构校验和机械转换，Runtime 做跨记录身份/版本/权限/证据与图门禁；受守卫 L2/L0 使用 v2，L1 当前仍走 v1 适配器但职责边界相同（v2 L1 接线见 R-D04）。 | A2 结案；B2/B3/B4；`role_schema.py::validate_output/OUTPUT_SCHEMAS_V2`；`recursive_runtime.py::_call/_admit_split/_reason` |
| `R-D10` | CA-05、CA-08、CI-05 | 已定稿并实现 | L0 输入为闭合 `question/requested_fact/lookup_status`；`found` 必填观察且禁 tools，非 found 按可用工具枚举条件投影；v2 已接生产入口。 | A2 结案；B1 R-D10、B4 R-D10；`role_schema.py::l0_input_v2/L0_INPUT_V2`；`recursive_production.py::_recovery_decision` |
| `R-D11` | CA-06、CI-08 | 非问题（说明） | 非问题（工程约定）：空白归一/Unicode 规范化不改变核心语义；当前 L1 目标比较用 NFC+casefold+空白折叠，属确定性工程规则，后续配置/协议登记即可。 | A1 分诊；B2 L1-D14；`l1_decomposer.py::_normalise_goal`；C3 §8.3 D5 工程登记 |
| `R-D12` | CA-06、CI-08、CI-09 | 非问题（说明） | 非问题（工程约定）：数组去重与重复项可由 Schema/机械规范化固定；当前闭合 Schema 用唯一数组与排序回显，不构成核心语义争议，保留工程登记。 | A1 分诊；B4 v2 Schema；`role_schema.py`、`l3_composition.py::_normalize_extra_inputs`；C3 §8.2 G-09 仅为后续规则入口校验 |
| `R-D13` | CA-05、CA-08、CI-05 | 已定稿并实现 | 请求事实名、观察选择引用与可信原值使用三个独立名称；`l0_answer_v2` 只回注可信 `fact_value`，不再让模型回填 `fact`。 | A2 结案；B4 R-D13/L0-D10；`role_schema.py::l0_answer_v2`；reports/data_factory/C2_NEW_PRODUCTION_ENTRY_20270101.md 受守卫 L0 路径 |
| `R-D14` | CA-05、CA-06、CI-05 | 实验验证待 D5 | `uses` 只作为就绪端口声明被校验，无法在单测证明实际消费；真实依赖需执行轨迹与独立检查，留 D5 前实验并由 D2 独立复验。 | A4 结案；B2 R-D14 非缺陷、B4 R-D14；`l2_reasoner.py::_validate_output`；C3 §8.3 D2/D5 |
| `R-D15` | CA-06、CA-08、CI-08、CI-09 | 非问题（说明） | 非问题（工程约定）：版本字面量与声明字段计数是仓库版本登记问题；当前已有 `minari.role/1`、`minari.role/2` 与显式版本路由，完整跨阶段注册表已在 NE:D-09 单列，不另造核心语义。 | A1 分诊；B4 `VERSION/VERSION_V2/SUPPORTED_VERSIONS`；C3 §8.2 G-09、B4 §7 |
| `R-D16` | CA-06、CA-08、CI-08、CI-09 | 非问题（说明） | 非问题（工程约定）：canonical、digest、JSON Schema 方言属仓库既有确定性惯例；当前统一使用 `canonical()`/SHA-256 与冻结 JSON Schema，跨语言复现文档后续登记，不构成本题独立语义。 | A1 分诊；`data_factory/common/schema.py` 既有 canonical；B4 v2 适配器确定性测试；C3 §8.2 G-09 |

### 1.3 03 l1_decomposer（17 条）

| 编号 | 影响 CI/CA | 终局状态 | 结案结论（原问题落点、决定或缺口与归属） | 证据（报告路径 / 代码符号） |
|---|---|---|---|---|
| `L1-D01` | CI-13、CA-08 | 已定稿并实现 | 拒绝提案与脱敏诊断分流：安全原件隔离可读、敏感提案只留脱敏形状，均有拒绝记录与重放/read 边界；已测试。 | A4 结案；B2 L1-I01/L1-D01；`l1_decomposer.py::L1Decomposer.submit/_store_artifact/get_rejected_proposal` |
| `L1-D02` | CI-02 | 已定稿并实现 | Runtime 依据可信原子性受理 `direct`，记录真实 L1 决策与 `DIRECT` 事件并直接进入 L2；不产生分解轮次或新图版本。 | A5 结案；B1 L1-D02、B2 L1-D02；`recursive_runtime.py::_initial_split/_advance`；B1 定向测试 |
| `L1-D03` | CI-02 | 待用户-GPT 确认 | 待用户/GPT 确认：已有效原子凭证能否在收到反馈后撤回、由谁独立复核/授权及版本失效后果；B2 仅落实批准前拒绝静默清除 `bounded_context`。 | A5 待确认；B2 §1.1、B4 §1.1、C3 §8.4 P-10；`l1_decomposer.py::L1Decomposer._plan/_apply` |
| `L1-D04` | CA-03、CA-06、CI-02、CI-08 | 已定稿未实现 | v2 `l1_v2_proposal`/`l1_revision_proposal` 与版本路由已在 role_schema；实际受守卫 Runtime 初拆与局部修订仍用 v1 `l1_input`/`l1_proposal`/`decomposition_proposal`，L1Decomposer 只收旧内部契约；归 D2/后续 Runtime 接线。 | A2 结案；B2 L1-D04、B4 L1-D04 与 §7；`recursive_runtime.py::_start/_initial_split/_local_split`；reports/data_factory/C2_NEW_PRODUCTION_ENTRY_20270101.md §2 |
| `L1-D05` | CI-06、CI-09 | 已定稿未实现 | 历史同键回执优先于当前过期检查已实现，但 A3/A4 要求的可信来源签名与逐来源继承信封仍缺；本地重放完成，来源门禁归 D2/D4/D5。 | A3 结案；B2 L1-I03/L1-D05「来源信封转 B3/B4」；`l1_decomposer.py::record_feedback`；B4 §7 |
| `L1-D06` | CI-10 | 非问题（说明） | 非问题（工程约定）：`max_depth`、负值、零 token 与恰好耗尽的边界属配置/常量默认；当前已有显式 limits/上限和预算测试，后续配置登记即可，不作核心语义变更。 | A1 分诊；`l1_decomposer.py::L1Decomposer.submit` 上限门禁、`node_rounds.py` 预算；C3 §8.3 D5 配置工程登记 |
| `L1-D07` | CI-10 | 已定稿并实现 | 预算终态 `STOPPED_BUDGET` 与拒绝事件在独立提交边界保留，不随图/轮次回滚消失；已由 savepoint + `restore_budget_rejection` 测试锁定。 | A3 结案；B2 L1-I05/L1-D07；`l1_decomposer.py::L1Decomposer.submit`、`node_rounds.py::restore_budget_rejection` |
| `L1-D08` | CI-02 | 已定稿未实现 | L1 已持久化 intent、按节点版本去重、提供 consume/cancel 并在图修订失效时取消；Runtime/NodeQueue 调度消费接线未完成，仍在图外等待，归 D2/后续调度工单。 | A5 结案；B2 L1-D08 与 §6；`l1_decomposer.py::l1_decomp_intents/intents/consume_intent/cancel_intent`；B4 §7 |
| `L1-D09` | CI-03 | 已定稿并实现 | `apply_local` 读取当前 L2 PROPOSED 输出与摘要，重建适配提案等值校验，记录局部接纳与图差异；不制造 L1 模型回轮。 | A4 结案；B2 L1-I04/L1-D09；`l1_decomposer.py::L1Decomposer.apply_local`；B2 定向测试 |
| `L1-D10` | CA-02、CA-03、CI-02、CI-12 | 已定稿并实现 | 结构检查区分真实端口边与独立/OR 分支，显式连线与义务归属可本地校验；真实读取消费仍归 L3/独立检查，不把声明当消费事实。 | A5 结案；B2 L1-D10 非缺陷、B4 L1-D10；`l1_decomposer.py::_validate_interfaces`；C2 两形状探针 |
| `L1-D11` | CA-01、CA-04 | 已定稿并实现 | 不可绑定信封与已绑定参数拒绝分流：不可绑定写 `l1_decomp_ingress_events`（无伪造身份），可绑定写 `l1_decomp_events`；已测试。 | A4 结案；B2 L1-D11；`l1_decomposer.py::_ingress_rejection`、`l1_decomp_ingress_events` |
| `L1-D12` | CA-08 | 已定稿并实现 | 输入、输出（含图差异）和 validator 物化为 `minari.l1/1` Store 工件，轮次引用可 `Store.read`，不再用摘要前缀冒充工件。 | A4 结案；B2 L1-I02/L1-D12；`l1_decomposer.py::_artifact_envelope/_persist_artifact/_apply` |
| `L1-D13` | CA-03、CA-06、CI-02、CI-13 | 已定稿未实现 | 旧 `atomicity` 字符串仍作兼容载荷，新的可读/许可原子性评估引用尚未由 Runtime/role_schema 传入 L1 接纳；该入口缺口与待确认 R-D06 分开，归 D2/后续证据工单。 | A4 结案；B2 L1-D13 阻塞转交、B4 §7；`l1_decomposer.py::_child` 仍解析字符串；`role_schema.py::l1_child_evidence_key` |
| `L1-D14` | CA-02、CA-03、CI-02 | 已定稿并实现 | 目标归一（NFC+casefold+空白折叠）、责任签名比较、同目标有效差异判断及 OR 至少两个结构候选已实现；语义等价仍由独立复核。 | A5 结案；B2 L1-D14；`l1_decomposer.py::_normalise_goal/_node_signature`、`node_graph.py::Obligation.__post_init__` |
| `L1-D15` | CA-06、CA-09、CI-08 | 实验验证待 D5 | 结构检查只证明方法声明和端口形状；方法可执行性、独立性和真实结果不能在 L1 单测证明，留 D5 前实验/独立检查并由 D2 复核。 | A4 结案；B2 L1-D15 非缺陷；`l1_decomposer.py::_acceptance`；C3 §8.3 D2/D5 |
| `L1-D16` | CI-13 | 已定稿未实现 | 反馈、提案与事件尚未继承逐来源许可/权限/污染/禁训信封；Store 无权威来源目录，B2 未伪造。归 D2/D4/D5 来源信封接线，不能作正式训练来源。 | A4 结案；B2 L1-D16 阻塞转交、B4 §7；`l1_decomposer.py::record_feedback`；C3 G-06/G-10 |
| `L1-D17` | CA-03、CA-08、CI-09 | 非问题（说明） | 非问题（工程约定）：节点 ID 不复用、历史身份保留与新建 run 的命名空间由现有 ID/版本规则确定；当前删除后不复用且图/事件带版本，属确定性工程规则，后续协议登记。 | A1 分诊；B2 L1-D08/L1-D14；`l1_decomposer.py` 意图/图版本绑定；C3 §8.3 D5 工程登记 |

### 1.4 04 l2_reasoner（19 条）

| 编号 | 影响 CI/CA | 终局状态 | 结案结论（原问题落点、决定或缺口与归属） | 证据（报告路径 / 代码符号） |
|---|---|---|---|---|
| `L2-D01` | CA-06、CI-08 | 已定稿并实现 | `typed_hole` 为递归局部未决动作，必须给原因并禁用关闭字段；非递归 v2 不暴露该动作，受守卫 L2 使用 v2 输出。 | A2 结案；B2 L2-D01、B4 v2 Schema；`role_schema.py::L2_OUTPUT_V2`、`l2_reasoner.py::L2Reasoner._admit` |
| `L2-D02` | CA-06、CI-08 | 已定稿并实现 | 递归 behavior 只收结构化对象并强制冻结校验；旧自由文本仅保留非递归 legacy 入口，受守卫生产入口走 v2。 | A2 结案；B1/B2/B4；`l2_reasoner.py::_validate_frozen_behavior`、`recursive_production.py::ProductionRuntime.wire_version=VERSION_V2` |
| `L2-D03` | CI-03 | 已定稿并实现 | 两种模式对不合法的 `close=True` 统一拒绝 `CLOSE_NOT_ADMISSIBLE`，不再递归静默降级或改写状态字段；已测试。 | A3 结案；B2 L2-I02/L2-D03；`l2_reasoner.py::L2Reasoner._admit` |
| `L2-D18` | CA-02、CA-04、CA-06、CI-02、CI-03 | 待用户-GPT 确认 | 待用户/GPT 确认：多个 OR 替代同时有证据时谁选择、何时生效、冲突/失效如何处理；当前仍取首个已验替代，不按推荐方案实现。 | A3 待确认；B2 L2-I07/L2-D18、B4 §1.1、C3 §8.4 P-05；`l2_reasoner.py::L2Reasoner.closure_choices` |
| `L2-D04` | CA-04、CA-08、CI-03、CI-05 | 已定稿并实现 | `local_results` 形状、排序/绑定在 L2 校验；v2 `l2_input_v2` 投影 `applicable_obligations` 并闭合 goal/boundary，受守卫 L2 输入已使用 v2。 | A2 结案；B2 L2-D04、B4 `l2_input_v2`；`role_schema.py::l2_input_v2`、`recursive_production.py::_l2_visible` |
| `L2-D05` | CA-03、CA-06、CI-02、CI-03 | 已定稿并实现 | `parts` 在 L2 本地做闭合校验并区分简写/显式 parts/契约变更；`L1Decomposer.apply_local` 再核对原 L2 提案与图差异。 | A2 结案；B2 L2-I05/L2-D05、B4 `L2_PROPOSAL_V2`；`l2_reasoner.py::_validate_parts`、`l1_decomposer.py::apply_local` |
| `L2-D06` | CA-01、CA-04、CI-03、CI-06 | 已定稿并实现 | 局检结果与业务状态分离：FAIL 保留业务 FAIL，非关闭 PASS/UNKNOWN 不自动关闭，关闭由完整独立 PASS + 图门禁派生。 | A3 结案；B2 L2-D06 非缺陷；`l2_reasoner.py::L2Reasoner._admit`；B1 定向测试 |
| `L2-D07` | CA-06 | 已定稿并实现 | 递归入口核对 PASS/FAIL 可读证据、闭合时完整适用检查键，不再接受不可读伪造引用；旧非递归注入路径保留为迁移边界。 | A4 结案；B2 L2-D07；`l2_reasoner.py::_verify_checked_evidence`、`recursive_runtime.py::_verify_checks` |
| `L2-D08` | CA-04、CI-06、CI-09 | 已定稿并实现 | 后轮要求真实前轮绑定、FAIL 使用 `independent_failure`、gap_expired 需已结算 L0 请求，L1 反馈读取真实 proposal/output/validator；递归主路径已实现。 | A3 结案；B2 L2-I04/L2-I06/L2-D08、B1 `_cause`；`l2_reasoner.py::_feedback/_gap_settled/_l1_continuation_feedback` |
| `L2-D09` | CA-05、CI-05、CI-09、CI-14 | 已定稿并实现 | 挂起前必须有真实领取凭证；默认核对 `node_queue` CLAIMED 与图/节点版本，可注入替代 verifier，缺证报 `CLAIM_REQUIRED`。 | A3 结案；B2 L2-I09/L2-D09；`l2_reasoner.py::_claimed_gap_work/gap_claim_verifier` |
| `L2-D10` | CA-05、CA-08、CI-05、CI-13 | 已定稿未实现 | 投影不再虚构 `l2_structure`、反馈保留观察、阈值显式化；但 `L2Reasoner` 仍产出旧 `{ref,checks}` 等反馈形状，尚未闭合到 v2 五分支，归 D2/后续 L2 反馈接线。 | A4 结案；B2 L2-D10、B4 §7「L2-D10 目标反馈生产」；`l2_reasoner.py::_projection/_feedback`、`role_schema.py::L2_FEEDBACK_SCHEMA` |
| `L2-D11` | CA-06 | 已定稿未实现 | 本地已核对节点版本、显式/派生 Primitive 选择及 `provider_revision`；完整候选授权/准入快照与刷新失效结构未接通，归 D2/D5/后续 allowlist 接线。 | A4 结案；B2 L2-D11「授权登记转 B3/B4」；`l2_reasoner.py::_validate_primitives/_validate_frozen_behavior`；C3 G-05 |
| `L2-D12` | CA-08 | 已定稿未实现 | L2 摘要工件可 `read_artifact` 校验，事件有基本 task/node/ref；统一 schema_version/entrypoint/stage 工件信封及完整 invocation/candidate 事件列缺失，归 D2/D4 对账接线。 | A4 结案；B2 §1.3 L2-D12 阻塞转交、B4 §7；`l2_reasoner.py::_artifact_ref/_event`；C3 G-07/G-12 |
| `L2-D13` | CA-06、CI-08 | 已定稿并实现 | STOP/typed_hole 不调用 checker，保存 `check_execution=NOT_RUN`、原因和空 checks；保留轮次/前轮诊断，不伪造 PASS/FAIL。 | A3 结案；B2 L2-I02/L2-D13；`l2_reasoner.py::L2Reasoner._admit` |
| `L2-D14` | CA-04、CA-06、CI-03、CI-08 | 已定稿并实现 | 有输出端口时 `bind` 必须覆盖全部声明端口并禁止额外键，behavior 不得冒充输出绑定；Runtime 关闭前复核图证据。 | A2 结案；B2 L2-D14、B4 `l2_output_schema`；`l2_reasoner.py::_admit`、`recursive_runtime.py::_complete` |
| `L2-D15` | CA-06、CA-08、CI-08、CI-09、CI-10 | 非问题（说明） | 非问题（工程约定）：超长/零/负/布尔/Unicode/嵌套深度属边界常量与规范化约定；当前已用显式正整数/长度校验与 `hidden_match_min_length`，具体阈值后续配置登记。 | A1 分诊；B2 L2-I08；`l2_reasoner.py::L2Reasoner.__init__/_local_text`；C3 §8.3 D5 |
| `L2-D16` | CA-01、CA-08 | 已定稿并实现 | 可绑定投影/提交拒绝写 `PROJECTION_REJECTED`/`SUBMISSION_REJECTED`，不可绑定信封写 `l2_reason_ingress_events` 且不伪造 task/node 身份；异常带 ingress_id。 | A4 结案；B2 L2-I10/L2-D16；`l2_reasoner.py::project/submit/_ingress_rejection` |
| `L2-D17` | CI-06 | 非问题（说明） | 非问题（工程约定）：attempt 默认/显式正整数/重试递增由调用账本与 Schema 固定；当前已有显式正整数校验和 NodeRounds 轮次/尝试记录，后续配置文档化即可。 | A1 分诊；B2 `l2_reasoner.py::_validate_output`、`node_rounds.py`；C3 §8.3 D5 |
| `L2-D19` | CA-05、CA-06、CI-05 | 实验验证待 D5 | 已保留字段/已知跨节点内容结构防御与显式阈值；自然语言语义泄漏、整题答案与隐藏 Oracle 隔离不能由单测证明，必须由 D5 前独立语义探针并由 D2 复核。 | A4 结案；B2 L2-I08/L2-D19；`l2_reasoner.py::_local_text/_FORBIDDEN_FIELDS`；C3 §8.3 D2 |

### 1.5 05 l0_recovery（17 条）

| 编号 | 影响 CI/CA | 终局状态 | 结案结论（原问题落点、决定或缺口与归属） | 证据（报告路径 / 代码符号） |
|---|---|---|---|---|
| `L0-D01` | CA-05、CA-08、CI-05、CI-13 | 已定稿并实现 | 所有受理经 `_response_payload` 统一校验请求事实、已记录观察值、来源与步骤元数据；受守卫入口仅接受受信项目工件观察并走 `l0_answer_v2`，直接旧 API 仍 fail-closed。 | A4 结案；B3 L0-I01/L0-D01、B4 `l0_answer_v2`；`l0_recovery.py::_response_payload`、`recursive_production.py::_recovery_decision` |
| `L0-D02` | CI-05 | 已定稿并实现 | “项目工件→授权工具→澄清”顺序固定；找到可信工件即可答复，未取得事实才继续；单请求项目检索和活跃澄清各限一次已测试。 | A3 结案；B1 L0-D02、B3 L0-D02；`l0_recovery.py::_append_step_in_tx/_response_payload`、`recursive_runtime.py::_recover` |
| `L0-D03` | CA-05、CA-08、CI-05、CI-09 | 已定稿未实现 | v2 wire 已表达 lookup/observation/tools/outcome 条件；内部 L0 步骤 payload 的 `observation_refs` 与工具 grant 字段仍待 Runtime/L0 目标接线，归 D2/后续 L0 工单。 | A2 结案；B3 L0-D03「目标 payload 字段转交 B4」、B4 L0-D03 与 §7；`l0_recovery.py::_prepare_step`、`role_schema.py::l0_input_v2` |
| `L0-D04` | CA-01、CA-05、CI-09、CI-10 | 已定稿并实现 | 放弃不可逆，重排是重新领取；预算/重排拒绝时原子转 `FAILED_TERMINAL` 并写 `L0_RETRY_BLOCKED`，不留下 `FAILED_RETRYABLE` 卡死。 | A3 结案；B3 L0-I03/L0-D04；`l0_recovery.py::L0Recovery.abandon`、`node_queue.py::finalize_failure` |
| `L0-D05` | CI-05、CI-09、CI-14 | 待用户-GPT 确认 | 待用户/GPT 确认：活跃请求遇图版本变化时是否允许跨版本重绑定、未受影响事实如何独立复核复用；当前仍严格拒绝旧版本，不新增重绑定。 | A3 待确认；B1/B2/B3/B4 §1.1、C3 §8.4 P-06；`recursive_runtime.py::step`、`l0_recovery.py::_validate_response` |
| `L0-D06` | CA-01、CA-07、CA-08 | 已定稿并实现 | `ABANDONED` 作为请求终态：公开读接口叠加 abandonment 事实，导出 `node_export._l0_rows` 读同一来源输出 stopped/原因，不再误标未唤醒。 | A3 结案；B1 L0-D06、B3 L0-I04；`l0_recovery.py::get_request/abandon`、`node_export.py::_l0_rows` |
| `L0-D07` | CA-05、CA-08、CI-05、CI-09 | 已定稿并实现 | 拒绝优先级固定为请求存在→身份/绑定→回放冲突→状态→版本→查询存在→payload/来源/事实；已有身份/状态先于坏 payload 的反例测试。 | A3 结案；B3 L0-D07；`l0_recovery.py::L0Recovery._validate_response` |
| `L0-D08` | CI-05、CI-13 | 已定稿未实现 | 本地已要求工具来源 metadata 逐项继承、禁止项目来源自附许可/权限；但权威来源目录、完整许可/污染/禁训信封与冲突目录仍缺，归 D5/后续来源工单。 | A4 结案；B3 L0-I02/L0-D08；`l0_recovery.py::_response_payload/_inherit_source_metadata`；C3 G-06 |
| `L0-D09` | CA-05、CA-08、CI-05、CI-09 | 非问题（说明） | 非问题（工程约定）：L2→L0 gap 前缀、receipt 与 payload 键名属实现约定；当前 `l0_rec_requests/responses/steps` 与摘要引用固定且可重放，后续协议登记即可。 | A1 分诊；B3 §1.6；`l0_recovery.py::request_gap/respond`、`node_export.py::_l0_rows`；C3 §8.3 D5 |
| `L0-D10` | CI-05 | 已定稿并实现 | L0 回包收紧为闭合非空事实对象，递归拒绝结论/答案包装；v2 只接受 `observation_ref`/受信动作并由 Runtime 重建事实信封。 | A2 结案；B3 L0-I02/L0-D10、B4 `L0_OUTPUT_V2`；`l0_recovery.py::_normalise_facts/_check_factual_keys`、`role_schema.py::l0_answer_v2` |
| `L0-D11` | CA-05、CI-13 | 已定稿未实现 | L0 API 只有字符串 `tool_ref/authorization_ref/source_refs`，无权威 grant 目录、读范围与内容摘要实体；受守卫入口有路由 grant，但完整步骤授权/摘要绑定未落，归 D5/后续来源目录。 | A4 结案；B3 L0-D11 阻塞转交、B4 §7；`l0_recovery.py::record_authorized_tool_result`、`recursive_production.py::_source`；C3 G-06 |
| `L0-D12` | CI-05 | 已定稿并实现 | 阶段不可回退、项目聚合一次、单个活跃澄清上限和工具串行已实现；工具枚举具体上界仅由预算/调用链约束，属后续配置登记，不影响当前状态机。 | A3 结案；B3 L0-D12；`l0_recovery.py::_append_step_in_tx`；B3 §7 配置残余 |
| `L0-D13` | CA-05 | 已定稿并实现 | 纯等待保持，中断时在途请求 `abandon(retry=False)` 为 ABANDONED，不重放不可判定调用；由 B1 运行时与 B3 L0 状态测试共同锁定。 | A3 结案；B1 RR:D-15、B3 L0-D13 非缺陷；`recursive_runtime.py::_settle_interruption`、`l0_recovery.py::abandon` |
| `L0-D14` | CI-05 | 已定稿未实现 | 挂起前检查已授权投影/绑定事实并在同键可信事实存在时记录 `GAP_NOT_NEEDED` 的跨模块接口未实现；不得借待确认 RR:D-03 开启新事实通道，归 D2 联合 L2/Runtime 接线。 | A3 结案；B1 §5.1、B2 §1.3、B3 L0-D14 阻塞转交；`l2_reasoner.py::_claimed_gap_work`、`recursive_runtime.py::_reason`；reports/data_factory/C3_MIGRATION_COMPLETENESS_20270101.md §8.3 |
| `L0-D15` | CI-05、CI-09 | 非问题（说明） | 非问题（工程约定）：图/节点版本生成规则由 `NodeGraph` 统一产生并随修订递增；当前已作精确版本绑定，属确定性工程机制，后续协议文档化。 | A1 分诊；`node_graph.py::NodeGraph.revise`、B2/B3 版本绑定测试；C3 §8.3 D5 |
| `L0-D16` | CA-05、CI-09 | 非问题（说明） | 非问题（工程约定）：invocation 命名空间、canonical 等价与响应字段顺序由现有 ID/摘要/回放规则固定；当前同 invocation 重放/冲突测试已锁定，后续配置文档化。 | A1 分诊；B3 L0-D16；`l0_recovery.py::respond/_validate_response`；C3 §8.3 D5 |
| `L0-D17` | CA-05、CA-08、CI-05、CI-13 | 已定稿并实现 | 响应强制只含当前 `requested_fact`，并比对已记录观察值的 canonical 等值；v2 回包只提交 observation ref，由 Runtime 重建 `facts`。 | A4 结案；B3 L0-D17、B4 `l0_answer_v2`；`l0_recovery.py::_response_payload`、`role_schema.py::L0_OUTPUT_V2` |

### 1.6 06 l3_composition（22 条）

| 编号 | 影响 CI/CA | 终局状态 | 结案结论（原问题落点、决定或缺口与归属） | 证据（报告路径 / 代码符号） |
|---|---|---|---|---|
| `L3-D01` | CA-06 | 已定稿并实现 | 局检通过的叶仅可作为 `partial_result` 局部展示；被依赖边消费的生产节点必须当前图已验证，否则 `unverified_input_artifact`；未验证叶不参与接线。 | A3 结案；B3 L3-D01；`l3_composition.py::_create_order_in_tx`；B3 定向测试 |
| `L3-D02` | CA-01、CA-06、CI-06、CI-12 | 已定稿未实现 | A3 定稿要求独立 `CANCELLED` 终态，但 B1 终局与 `test_recursive_runtime` 仍以 `FAILED`+NULL 锁定取消；当前保留 `FAILED`/`L3_CANCELLED`，跨 Runtime/Queue/测试迁移归 D2。 | A3 结案；B3 I10/L3-D02 阻塞转交；`l3_composition.py::cancel_implementation`；reports/data_factory/C3_MIGRATION_COMPLETENESS_20270101.md §8.3 |
| `L3-D03` | CA-06、CI-12 | 已定稿未实现 | Store/L2 产物引用可读门禁已落；行为引用、补丁基础制品、执行适配器身份的完整可信信封仍依赖统一证据 resolver，归 D2/D4 证据接线。 | A4 结案；B3 L3-D03「统一证据信封转交 B4」、L3-D21；`l3_composition.py::_evidence_is_readable/submit_implementation`；B4 §7 |
| `L3-D04` | CA-05 | 已定稿未实现 | 当前内部组合输入已规范化（空值拒绝、重复折叠/冲突拒绝、global_verification 与 extra_inputs 闭合）；版本化 wire、严格 PASS 禁用定位字段的跨调用方迁移仍未完成，归 D2/后续 B4。 | A2 结案；B3 L3-D04/L3-I11；`l3_composition.py::_normalize_artifact/_normalize_global_verification/_normalize_extra_inputs`；B4 §7 |
| `L3-D05` | CA-06、CA-08、CI-12 | 已定稿并实现 | 根未闭合优先 `UNKNOWN` 并给出非根部分结果/未决义务；FAIL 分支区分 `primary_failure`/`failures`，requirement 回流只用未满足原始义务证据；已测试。 | A3 结案；B3 L3-D05/L3-D17/I4；`l3_composition.py::_create_order_in_tx` |
| `L3-D06` | CA-04、CA-08、CI-06、CI-12 | 待用户-GPT 确认 | 待用户/GPT 确认：全局/混合反证如何可信归因、是否自动分派角色、未归因根反证是否暂停自动回流；当前保留既有 global/requirement 分支，未采纳推荐分派。 | A3 待确认；B1/B3/B4 §1.1、C3 §8.4 P-07；`l3_composition.py::FAILURE_CLASSES/FAILURE_TARGETS` |
| `L3-D14` | CA-03、CA-06、CA-08、CI-12 | 待用户-GPT 确认 | 待用户/GPT 确认：原始义务身份、根快照、AND/OR 跨节点覆盖与缺证/失配/反证判定；当前仍按 ID/文本首匹配，未改为可信根 ID 清单。 | A2 待确认；B3 L3-D14、B4 §1.1、C3 §8.4 P-04；`l3_composition.py::_normalize_original_obligations/_create_order_in_tx` |
| `L3-D15` | CA-06 | 已定稿未实现 | `global_verification.check_refs` 已可读门禁，但独立根检查回执、`check_execution`/root 工件绑定与 verdict 派生 Schema 尚未实现；仍接受调用方 `passed`，归 D2/D4。 | A4 结案；B3 L3-D15「根检查回执 Schema 转 B4」；`l3_composition.py::_normalize_global_verification/_create_order_in_tx`；B4 §7 |
| `L3-D16` | CI-12 | 已定稿并实现 | A3 定稿职责边界已落：执行适配器产候选，L3Composition 负责领取、登记、局检与组合门禁；当前接口分工一致。真实 FIM/lowering 执行器未接通另由 G-04/D5 记录，不把边界实现写成真实能力。 | A3 结案；B1 RR:D-16/L3-D16、B3 L3-D16；`l3_composition.py::claim_implementation/submit_implementation`、`recursive_runtime.py::_implement`；C3 G-04 |
| `L3-D21` | CA-06、CI-08 | 已定稿未实现 | L3 领取只核对调用方行为引用/布尔和形状，无法本地核冻结行为凭证、provider/授权版本及现行适用性；统一行为/validator 证据 resolver 未建，归 D2/后续 B4。 | A4 结案；B3 L3-D21 阻塞转交、B4 §7；`l3_composition.py::_claim_in_tx`；C3 G-07/G-12 |
| `L3-D22` | CA-05、CA-06、CA-07、CI-13（原行 CA-13 不存在） | 已定稿未实现 | L3 表有 authority_ref 与写范围核对，但 Store 无权威来源目录/许可/污染/禁训继承信封；当前只守住授权写范围，不伪造来源，完整来源门禁归 D5/后续来源工单（同 NE:D-10）。 | A4 结案；B3 L3-D22、B4 §7；`l3_composition.py::_claim_in_tx`；C3 G-06 |
| `L3-D07` | CA-06、CI-05、CI-12 | 待用户-GPT 确认 | 待用户/GPT 确认：OR 组合收集哪些贡献、未选分支义务、真实依赖闭包与共享产物授权；当前保留 `_producer_closure`/required_outputs 既有行为。 | A3 待确认；B1/B3/B4 §1.1、C3 §8.4 P-08；`l3_composition.py::_producer_closure/_create_order_in_tx` |
| `L3-D08` | CI-10 | 非问题（说明） | 非问题（工程约定）：L3 `max_claims` 默认值与重领边界是显式参数/配置，不改变业务语义；当前参数默认 3、可显式覆盖并由测试锁定，后续配置登记。 | A1 分诊；B3 §1.6/L3-D08；`l3_composition.py::claim_implementation`；C3 §8.3 D5 |
| `L3-D09` | CI-06 | 已定稿未实现 | 当前后轮 cause/前轮绑定/取消后可新领由 NodeRounds 与 L3 透传测试锁定；取消回执与重派授权的新目标 Schema 字段未落，归 D2/D4 后续 Schema 迁移。 | A3 结案；B3 L3-D09「取消回执/重派授权字段转 B4」；`node_rounds.py::_validate_round_links`、`l3_composition.py::_submit_in_tx` |
| `L3-D10` | CA-05、CI-05、CI-13 | 已定稿并实现 | 失败回流仅投影闭合公开标量 `observed`、过滤私有值并给受限句柄，拒绝旧版/整题重写；结构/tests 已落，独立语义旁路探针仍属 CA-05/06 未签收范围。 | A4 结案；B3 L3-D10/L3-D19 非缺陷；`l3_composition.py::read_l2_failure/public_failure_observation`；reports/data_factory/C3_MIGRATION_COMPLETENESS_20270101.md §9 |
| `L3-D11` | CA-01、CA-05、CA-08 | 已定稿并实现 | 已绑定 L3 拒绝统一写 `L3_REJECTED`/`COMPOSITION_REJECTED`，事件表加 append-only 触发器；不可绑定信封仍在绑定前拒绝，不伪造身份。 | A4 结案；B3 L3-I06/I9/L3-D11；`l3_composition.py::reject/_log_event`、`SCHEMA` no_update/no_delete |
| `L3-D12` | CI-14 | 已定稿并实现 | 组合单按当前图版本重放；图变更时无新版本报 `L3StaleComposition`，显式旧版本只返回 `historical=True` 只读回执；已测试。 | A3 结案；B3 L3-D12；`l3_composition.py::create_composition_order/_create_order_in_tx` |
| `L3-D13` | CI-07、CI-12、CI-13 | 已定稿并实现 | L3 work/flow/order 表用 NOT NULL DEFAULT 0 + CHECK 禁止 `training_eligible`/`production_enabled` 置 1，读回强制 false；直接 SQL 反例测试已锁定。 | A4 结案；B3 L3-D13；`l3_composition.py::SCHEMA`、`_work_dict/_flow_dict/_order_dict` |
| `L3-D18` | CA-06 | 已定稿未实现 | 本地可读门禁已覆盖 patch/artifact/local_checks/failure/global check 引用；统一证据解析器、跨任务 ACL、摘要/版本完整绑定和统一信封未实现，归 D2/D4；B3 只证明本地可读。 | A4 结案；B3 L3-D18「统一 ACL/信封解析转交 B4」、B4 §7；`l3_composition.py::_evidence_is_readable` |
| `L3-D19` | CA-05、CA-06、CI-05、CI-13 | 实验验证待 D5 | 结构启发式和合成标记测试已落；语义级私有 Oracle 泄漏与隐藏答案隔离无法由结构测试判定，必须由 D5 前独立语义探针并由 D2 复核。 | A4 结案；B3 L3-D19 非缺陷声明；`l3_composition.py::contains_private_failure_value`；C3 §8.3 D2 |
| `L3-D20` | CA-05、CA-06、CI-10、CI-12 | 非问题（说明） | 非问题（工程约定）：超长/超大/超时与默认限额属于配置常量，不是核心正确性规则；当前有显式参数/上限并由调用方预算约束，具体阈值后续配置登记。 | A1 分诊；B3 §1.6/L3-D20；`l3_composition.py`、`recursive_runtime.py::Limits`；C3 §8.3 D5 |
| `L3-D17` | CA-01、CA-06、CI-12 | 已定稿并实现 | 根未闭合固定 `overall_status=UNKNOWN`、`root_not_closed`、非根 terminal_nodes 与精确 local_outputs；根闭合缺整体验证仍 UNKNOWN，已测试。 | A2 结案；B3 L3-D17；`l3_composition.py::_create_order_in_tx`；C2 深层根反证仍由 P-01 单列 |

### 1.7 07 node_export（15 条）

| 编号 | 影响 CI/CA | 终局状态 | 结案结论（原问题落点、决定或缺口与归属） | 证据（报告路径 / 代码符号） |
|---|---|---|---|---|
| `NE:D-01` | CA-07、CI-07、CI-13 | 待用户-GPT 确认 | 待用户/GPT 确认：隔离预览是否可向授权审查者暴露 `review_only` 正向候选，以及 `training_eligible=false` 时正式入口如何 fail-closed；当前 `positive_examples()` 暴露面未改。 | A6 待确认；B1 §1.1、B4 §1.1、C3 §8.4 P-11；`node_export.py::NodeTrainingConsumer.positive_examples/BOUNDARY` |
| `NE:D-02` | CA-07、CI-07 | 已定稿并实现 | 闭合标签决策表已落 `_finalize_row`：quarantine > 本行独立 FAIL > 完整角色 PASS > 已受理结算 > unverified > diagnostic_gap > unknown；根 FAIL 不向局部行传播，预算/中断非负标签已测试。 | A6 结案；B1 NE-I01/NE:D-02；`node_export.py::ROW_LABELS/_finalize_row/validate_node_row`；B1 标签探针 |
| `NE:D-03` | CA-07、CI-07 | 已定稿未实现 | A6 要求来源/题族/跨语言血缘图、连通分量、`group_basis` 与多 root 同组审计；当前 `group_id_for` 仍只摘要 root_task_id，Store 缺血缘登记，归 D4/D5/后续导出 Schema。 | A6 结案；B1 NE-I02/NE:D-03 阻塞转交；`node_export.py::group_id_for/group_plan`；C3 G-10 |
| `NE:D-04` | CA-07 | 已定稿未实现 | 目标是版本化闭合角色监督行与参考验证器；当前 `validate_node_row` 只查通用字段与 input 非空 dict，缺 role/row_kind/origin_class/supervision/loss/audit 分支及 `NE:D-14` 版本字面量，归 D4/D5/后续 A6 导出版本。 | A6 结案；B1 NE:D-04 阻塞转交；`node_export.py::_REQUIRED_ROW_FIELDS/validate_node_row`；B4 §7 |
| `NE:D-05` | CA-04、CA-07、CI-06、CI-07 | 已定稿未实现 | B1 已收紧 L2 首轮禁 feedback、L3 只认本节点最新 L2 validator；但 A6 目标 `feedback.predecessor_ref`/`revised_l2_ref`/五 change_kind 分支与前轮/直入/无候选重领专用行尚未落，归 D4/D5 目标导出 Schema。 | A6 结案；B1 NE:D-05「范围内修复并登记目标行」；`node_export.py::_feedback_evidence/_l2_rows/_l3_rows/validate_node_row`；B4 §7 |
| `NE:D-06` | CA-05、CA-07、CI-13 | 已定稿未实现 | 行列/manifest 已做字面与 NFKC/casefold/空白折叠双扫描，但默认仍跳过 `L3` 输出且 `NOT_RUN` 可存在；A6 全字段、L3 输出、manifest/策略消费 fail-closed 未完成，归 D4/D5。 | A6 结案；B1 NE-I05/NE:D-06「范围内」；`node_export.py::leak_scan/export_node_views`、`NodeTrainingConsumer._validate`；C3 G-10 |
| `NE:D-07` | CA-08 | 已定稿未实现 | B1 已补八类 `unexplained_orphans`、把额外 run 纳入 `ok=False`、补 L0/L1/L3 表级分母；统一 `row`/`exclusion` 记录 Schema、逐记录消费回执与完整分母闭环未落，归 D4。 | A6 结案；B1 NE-I04/NE:D-07「范围内」；`node_export.py::store_denominators/reconcile_with_store`；C3 G-07/G-11 |
| `NE:D-08` | CA-08 | 已定稿未实现 | 导出构造已用临时目录、逐行校验、对账/扫描 PASS 后原子改名且目标已存在拒绝，重复 export_id 在消费侧 fail-closed；A6 的 bundle_id、独立 exclusion_id、跨包重复与统一 row/exclusion 拒绝层未落，归 D4/D5。 | A6 结案；B1 NE-I03/I08/NE:D-08「其剩余登记」；`node_export.py::export_node_views/consume_rows/NodeTrainingConsumer`；B4 §7 |
| `NE:D-09` | CA-07、CA-08、CI-09、CI-13 | 已定稿未实现 | `node_export` 已拒绝未知 `raw["schema"]`，role_schema 有 v1/v2 路由；RD09/EXP10 旧指纹、v1/v2/rd10-view/a6 的显式注册表与混合版本隔离未建，归 D4/D5/后续版本注册表工单。 | A6 结案；B1 NE-I06/NE:D-09、B4 NE:D-09 阻塞转交；`node_export.py::SOURCE_SCHEMA_VERSIONS/export_recursive_diagnostics`；C3 G-09 |
| `NE:D-10` | CA-07、CI-13 | 已定稿未实现 | 行与消费者仍无逐来源许可/授权/污染/禁训/保留集继承信封，BOUNDARY 三 false 不是来源审核；A4 真信封需 l0/l3/role 跨模块生成，归 D5/后续来源门禁，正式训练保持关闭。 | A6 结案；B1 NE:D-10 阻塞转交、B3 L0-D08/L3-D22；`node_export.py::validate_node_row/consume_rows`；C3 G-06/G-10 |
| `NE:D-11` | CA-07 | 已定稿未实现 | B1 已补 L0 round/attempt=null 及 null_reasons、真实 `l0` 对象/step_refs，移出伪 validator refs 并取消诊断导出合成轮次；纯 Runtime 事实回复应出排除、真实 request_ref/response_ref 仍缺，归 D4/D5 A6 目标行。 | A6 结案；B1 NE:D-11「范围内并登记剩余」；`node_export.py::_l0_rows/verify_evidence/export_recursive_diagnostics`；C3 §7.3 |
| `NE:D-12` | CA-08 | 已定稿未实现 | 行 `input` 仍按各层私有形状组装，旧 Store 请求无 tools，未分 `audit`/`output.raw/adapted` 与 `loss_policy`/system=0 掩码；正式训练适配未批准，归 D5/后续 A6 目标 Schema。 | A6 结案；B1 NE:D-12 阻塞转交；`node_export.py::_l1_rows/_l2_rows/_l3_rows/_l0_rows/export_recursive_diagnostics`；B4 §7 |
| `NE:D-13` | CA-07、CI-07 | 待用户-GPT 确认 | 待用户/GPT 确认：正式评估例外、外部留出替代与冲突组恢复；当前只保留确定性分组/隔离分配部分，正式例外未启用。 | A6 待确认；B1 §1.1/NE:D-13 阻塞待确认、C3 §8.4 P-12；`node_export.py::split_for_group/group_plan` |
| `NE:D-14` | CA-07、CA-08、CI-07、CI-08 | 非问题（说明） | 非问题（工程约定）：目标导出版本字面量、canonical/digest 编码、路径和标签常量序列化只是版本命名与编码登记；当前尚未形成 A6 目标版本常量，属 NE:D-04/D-09/D-12 的前置工程单，不是核心语义待裁决。 | A1 分诊；B1 §5.1 NE:D-14「后续工程单」；`node_export.py::SCHEMA_VERSION/ROW_LABELS`；C3 G-09 |
| `NE:D-15` | CA-07、CA-08、CA-09、CA-10、CI-07、CI-13 | 实验验证待 D5 | CA-07 正式消费、CA-08 全量轨迹四路对账、CA-09 独立变异、CA-10 真实训练效果均不能用固定 46 行夹具签收；当前是范围归属与未验收声明，留 D5 前真实/独立验证并由 D2 复核。 | A6 结案；B1 NE:D-15 非代码项；`tests/test_node_export.py` 固定夹具；C3 §8.3 D2/D4/D5 |

## 2. 44 项实现-设计不一致逐项结案

### 2.1 分母对账：44 项与 45 个原始标识

`reports/data_factory/TEST_AUDIT_SUMMARY_20261231.md` 结论写 44，但各单正文实列 45 个标识：`l2_reasoner` 结论/总表误记 9，其实 §5 表列 `L2-I01..L2-I10` 十项；`l3_composition` 的 `I7`（本报告规范作 `L3-I07`）自述为“实现冗余守卫，非设计反例”。本报告按 44 项口径计入 `L2-I10`，不把 `L3-I07` 计入 44，但单列保留观察项，确保不丢编号。

| 来源单 | 原表实列 | 计入 44 | 不计入 | 标识口径 |
|---|---:|---:|---:|---|
| recursive_runtime §5 | 3 | 3 | 0 | `RR-I01..RR-I03` |
| role_schema §5 | 3 | 3 | 0 | `RS-I01..RS-I03` |
| l1_decomposer §5 | 6 | 6 | 0 | `L1-I01..L1-I06` |
| l2_reasoner §5 | 10 | 10 | 0 | `L2-I01..L2-I10`（修正 9 项漏计） |
| l0_recovery §5 | 4 | 4 | 0 | `L0-I01..L0-I04` |
| l3_composition §4 | 11 | 10 | 1 | `L3-I01..L3-I06`、`L3-I08..L3-I11`；`L3-I07` 为观察项 |
| node_export §5 | 8 | 8 | 0 | `NE-I01..NE-I08` |
| **合计** | **45** | **44** | **1** | 与 Triage 矩阵及 B1–B4 正文逐项对齐 |

| 阶段报告（原始口径） | 已修复 | 非缺陷判定 | 阻塞转交 | 阻塞待确认 | 原始合计 |
|---|---:|---:|---:|---:|---:|
| B1（recursive_runtime + node_export，11） | 10 | 0 | 1 | 0 | 11 |
| B2（l1 + l2，16） | 14 | 1 | 0 | 1 | 16 |
| B3（l0 + l3，15） | 13 | 1（`L3-I07` 观察项） | 1 | 0 | 15 |
| B4（role_schema，3） | 1 | 1 | 0 | 1 | 3 |
| 原始合计（45 标识） | 38 | 3 | 2 | 2 | 45 |
| 扣除 `L3-I07` 观察项后（44 口径） | **38** | **2** | **2** | **2** | **44** |

### 2.2 44 项逐项结案表

| 编号 | 来源单 | 结案类型（44 口径） | 结案结论与证据路径 |
|---|---|---|---|
| `RR-I01` | recursive_runtime §5.1 | 已修复 | 缺证读取由 `RecursiveRuntime._evidence` 统一捕获并转 `EVIDENCE_UNVERIFIED`/`REJECTED`，L3 work 失败、任务 `UNKNOWN`；`B1_RUNTIME_NODE_EXPORT_20270101.md` §1.2/§2.1、`recursive_runtime.py::_evidence/_implement/_verify_checks`。 |
| `RR-I02` | recursive_runtime §5.2 | 已修复 | 输出身份比对前移到 `submit_implementation` 之前；错配写 `OUTPUT_BINDING_REJECTED`、取消工作、不写 DONE；`B1` §1.2/§2.1、`recursive_runtime.py::RecursiveRuntime._implement`。 |
| `RR-I03` | recursive_runtime §5.3 | 已修复 | `visible["tools"]` 按节点读范围、阶段和 grant 投影，无 project 读范围不列 `project_artifact`；`B1` §1.2/§2.1、`recursive_runtime.py::_root_interaction/_recover`。 |
| `RS-I01` | role_schema §5.1 | 待确认（R-D03） | 继承依赖硬编码 purpose/取首项的语义属待确认 `R-D03`；B4 保留旧兼容 wire、不先行改分支；`B4_ROLE_SCHEMA_20270101.md` §1.2、`role_schema.py::decomposition_proposal/_L1_CHILD`；待用户/GPT。 |
| `RS-I02` | role_schema §5.2 | 已修复 | v2 增补三入口、`retain/replace/append/remove` 修订 wire、旧子节点精确覆盖与别名/引用校验；实际图接纳仍受 NodeGraph OR 限制，跨模块另记 B4 §7；`B4` §1.2、`role_schema.py::l1_revision_proposal`。 |
| `RS-I03` | role_schema §5.3 | 非缺陷判定 | A2 `R-D09` 定稿职责是适配器结构校验、Runtime 跨记录/资格门禁；适配器不替代图与权限接纳；`B4` §1.2/§3、`SCHEMA_RESPONSIBILITY.md`「适配与接纳联测门禁」、`role_schema.py`。 |
| `L1-I01` | l1_decomposer §5.1 | 已修复 | 拒绝提案写隔离 `l1_rejected_proposal`/脱敏元数据与 `l1_decomp_rejections`，安全原件可读、敏感不回显；`B2_L1_L2_20270101.md` §1.2、`l1_decomposer.py::L1Decomposer.submit/_store_artifact`。 |
| `L1-I02` | l1_decomposer §5.2 | 已修复 | 输入/输出含图差异/validator 物化为 `minari.l1/1` Store 工件并登记，轮次引用可读、不再用摘要前缀；`B2` §1.2、`l1_decomposer.py::_artifact_envelope/_persist_artifact/_apply`。 |
| `L1-I03` | l1_decomposer §5.3 | 已修复 | `record_feedback` 先按 `(run_id, ref)` 查历史回执并核四元绑定，再做当前 revision 检查；重放幂等、冲突可判；`B2` §1.2、`l1_decomposer.py::L1Decomposer.record_feedback`。 |
| `L1-I04` | l1_decomposer §5.4 | 已修复 | `apply_local` 读取 L2 PROPOSED 输出工件/摘要、重建等效适配并比对提案，写 `l1_local_admissions` 与图差异，不造 L1 模型轮次；`B2` §1.2、`l1_decomposer.py::L1Decomposer.apply_local`。 |
| `L1-I05` | l1_decomposer §5.5 | 已修复 | 预算拒绝在图/轮次回滚之外调用 `restore_budget_rejection` 保留 `STOPPED_BUDGET`/`BUDGET_REJECTED`；`B2` §1.2、`l1_decomposer.py::L1Decomposer.submit`、`node_rounds.py::restore_budget_rejection`。 |
| `L1-I06` | l1_decomposer §5.6 | 非缺陷判定 | A3 的 `decomposition_change` 分支禁用 `feedback_ref`、以 `change_ref` 与输入工件保留外部反馈；`B2` §1.2、`SCHEMA_RESPONSIBILITY.md`「L1 反馈与后轮原因」、`l1_decomposer.py::_apply`。 |
| `L2-I01` | l2_reasoner §5 | 已修复 | 递归 dict behavior 强制调用冻结 `behavior_proto.validator.validate(..., semantic_kernel=True)`，核对 gate/effective_view/Primitive 绑定与 provider_revision；`B2` §1.2、`l2_reasoner.py::_validate_frozen_behavior`。 |
| `L2-I02` | l2_reasoner §5 | 已修复 | 两模式非法 `close=True` 统一 `CLOSE_NOT_ADMISSIBLE`，移除递归静默降级；`B2` §1.2、`l2_reasoner.py::L2Reasoner._admit`。 |
| `L2-I03` | l2_reasoner §5 | 已修复 | 递归反馈保留已过滤 `observation`，不再裁剪到仅 verdict/evidence_ref；`B2` §1.2、`l2_reasoner.py::L2Reasoner._feedback`。 |
| `L2-I04` | l2_reasoner §5 | 已修复 | `_gap_settled` 查 L0 请求已 `WOKEN`/`ABANDONED` 才给 `gap_expired`，等待中旧缺口继续拒绝；`B2` §1.2、`l2_reasoner.py::_gap_settled`。 |
| `L2-I05` | l2_reasoner §5 | 已修复 | `_validate_parts` 对 parts 闭合校验并区分简写/显式/契约变更分支；`B2` §1.2、`l2_reasoner.py::_validate_parts/_validate_output`。 |
| `L2-I06` | l2_reasoner §5 | 已修复 | 递归 L1 反馈读取真实 `minari.l1/1` validator/proposal/output 工件并核对绑定，不再合成“local child results are ready”；`B2` §1.2、`l2_reasoner.py::_l1_continuation_feedback`。 |
| `L2-I07` | l2_reasoner §5 | 待确认（L2-D18） | OR 多证据选取/唯一选择凭证属待确认 `L2-D18`；`closure_choices` 仍取首个已验替代，不按推荐方案先改；`B2` §1.2/§1.1、`l2_reasoner.py::closure_choices`。 |
| `L2-I08` | l2_reasoner §5 | 已修复 | 投影删除虚构 `["l2_structure"]`，`hidden_match_min_length` 显式参数化并保留结构防御；自然语言隔离另计 CA-05/06；`B2` §1.2、`l2_reasoner.py::_projection/_local_text`。 |
| `L2-I09` | l2_reasoner §5 | 已修复 | 增加 `gap_claim_verifier` 可替换队列，默认核对 CLAIMED+版本，缺证 `CLAIM_REQUIRED`；完整替代队列事务属外部适配器；`B2` §1.2、`l2_reasoner.py::_claimed_gap_work`。 |
| `L2-I10` | l2_reasoner §5 | 已修复 | 不可绑定信封写 `l2_reason_ingress_events`，可绑定拒绝沿用 PROJECTION/SUBMISSION_REJECTED；修正总报告“9 项”漏计；`B2` §1.2、`l2_reasoner.py::project/submit/_ingress_rejection`。 |
| `L0-I01` | l0_recovery §5.1 | 已修复 | `_response_payload` 要求响应 source_refs 是已记录步骤来源子集（ASK_USER 答复按澄清门允许），伪造来源拒绝且不写响应；`B3_L0_L3_20270101.md` §1.2、`l0_recovery.py::L0Recovery._response_payload`。 |
| `L0-I02` | l0_recovery §5.2 | 已修复 | 来源 metadata 仅允许步骤继承投影，工具许可/权限不得新增或篡改，无许可项目来源禁止附会，未知键/重复 ref 拒绝；`B3` §1.2、`l0_recovery.py::_inherit_source_metadata/_response_payload`。 |
| `L0-I03` | l0_recovery §5.3 | 已修复 | `abandon(retry=True)` 遇队列重试上限拒绝时原子转 `FAILED_TERMINAL`、写 `L0_RETRY_BLOCKED`，不留在 `FAILED_RETRYABLE`；`B3` §1.2、`l0_recovery.py::L0Recovery.abandon`。 |
| `L0-I04` | l0_recovery §5.4 | 已修复 | B1 导出层读 `l0_rec_abandonments` 叠加 ABANDONED/原因，不再误标未唤醒；B3 统一公开读口径并测试锁定，未迁移原 CHECK 列；`B1` NE:D-06/§1.3、`B3` §1.2、`node_export.py::_l0_rows`、`l0_recovery.py::get_request/pending_requests`。 |
| `L3-I01` | l3_composition §4 I1 | 已修复 | `_claim_matches` 比较调用方 `behavior_verified`，同 invocation 布尔不一致报 `INVOCATION_CONFLICT`；`B3` §1.3、`l3_composition.py::_claim_matches`。 |
| `L3-I02` | l3_composition §4 I2 | 已修复 | 终态重放比对 `node_round_items.tokens_used`，同载荷不同用量报冲突；`B3` §1.3、`l3_composition.py::submit_implementation`。 |
| `L3-I03` | l3_composition §4 I3 | 已修复 | 提交前重查 `graph.evidence_for(node_id) is None`，节点已被独立验证时拒绝并落 `L3_REJECTED`；`B3` §1.3、`l3_composition.py::submit_implementation`。 |
| `L3-I04` | l3_composition §4 I4 | 已修复 | requirement 回流改引用未满足原始义务，不再借用 `global_verification.check_refs`；FAIL 结果分开 primary/failures 分支证据；`B3` §1.3、`l3_composition.py::_create_order_in_tx`。 |
| `L3-I05` | l3_composition §4 I5 | 已修复 | 轮次/预算改走 `NodeRounds._submit_in_tx`，与 L3 work/flow/事件同 `BEGIN IMMEDIATE` 事务，崩溃回滚无孤儿；`B3` §1.3、`l3_composition.py::submit_implementation`、`node_rounds.py::_submit_in_tx`。 |
| `L3-I06` | l3_composition §4 I6 | 已修复 | 已绑定提交错误统一 `reject()` 写 `L3_REJECTED`，组合规范化错误写 `COMPOSITION_REJECTED`，绑定前信封错误保留异常边界；`B3` §1.3、`l3_composition.py::reject/create_composition_order`。 |
| `L3-I08` | l3_composition §4 I8 | 已修复 | `extra_inputs` 缺省/键值校验/排序回显，重复完全一致 artifact 折叠、引用/版本/范围冲突仍拒；`B3` §1.3、`l3_composition.py::_normalize_extra_inputs/_normalize_artifact`。 |
| `L3-I09` | l3_composition §4 I9 | 已修复 | `l3_comp_events` 增加 no_update/no_delete 触发器，UPDATE/DELETE 报 sqlite3 错，历史追加不可变；`B3` §1.3、`l3_composition.py::SCHEMA`。 |
| `L3-I10` | l3_composition §4 I10 | 阻塞转交 | A3 定稿取消应独立 `CANCELLED`，但 B1 终局与 Runtime 测试仍断言 `FAILED`；B3 保留 `FAILED`+NULL+`L3_CANCELLED` 并登记跨 B1/B3 迁移，归 D2/后续联合工单。`B3` §1.3/§7.2、`l3_composition.py::cancel_implementation`、`tests/test_recursive_runtime.py`。 |
| `L3-I11` | l3_composition §4 I11 | 已修复 | 对照 A2 L3-D04 收紧闭合输入：显式 null 拒绝、PASS 忽略定位字段、global_verification/extra_inputs 规范化；版本化 wire 与其余分支转 B4/D2（见 123 条 `L3-D04`）；`B3` §1.3、`l3_composition.py::_normalize_artifact/_normalize_global_verification`。 |
| `NE-I01` | node_export §5 I-01 | 已修复 | `_finalize_row` 改闭合优先级表，任务快照不传播根 FAIL，新增 unknown/unverified/stopped_budget/stopped_no_progress/stopped/interrupted 标签；`B1` §1.2、`node_export.py::_finalize_row/ROW_LABELS`。 |
| `NE-I02` | node_export §5 I-02 | 阻塞转交 | 组键仍需来源/题族/跨语言血缘锚点、`group_basis` 与目标行 Schema；当前只摘要 root_task_id，Store 无血缘登记；B1 登记转 B4/D4，归 D4/D5/后续导出 Schema。`B1` §1.2/§5.1、`node_export.py::group_id_for/group_plan`；对应 123 条 `NE:D-03`。 |
| `NE-I03` | node_export §5 I-03 | 已修复 | 重复 `export_id` 使 `consume_rows` 整包 fail-closed，篡改/无效校验时 `positive_examples()` 返回空；`B1` §1.2、`node_export.py::consume_rows/NodeTrainingConsumer._validate/positive_examples`。 |
| `NE-I04` | node_export §5 I-04 | 已修复 | 额外 run 令 `ok=False` 并计入 `unaccounted`，补 L0/L1/L3 表级分母与八类 `unexplained_orphans`；`B1` §1.2、`node_export.py::reconcile_with_store/store_denominators`。 |
| `NE-I05` | node_export §5 I-05 | 已修复 | leak_scan 对字符串含键做原值与 NFKC/casefold/空白折叠双扫描，覆盖引号/换行，manifest 也扫描；默认跳过 L3 与 NOT_RUN 仍留 A6 剩余；`B1` §1.2、`node_export.py::leak_scan/_token_matches/_manifest_leak_matches`。 |
| `NE-I06` | node_export §5 I-06 | 已修复 | 诊断导出拒绝不在 `SOURCE_SCHEMA_VERSIONS` 的 `raw["schema"]` 且不落盘；完整 v1/v2/RD09/EXP10 注册表留 B4/NE:D-09；`B1` §1.2、`node_export.py::export_recursive_diagnostics`。 |
| `NE-I07` | node_export §5 I-07 | 已修复 | 行校验补 L1/L2/L3 round/attempt 正整数、L2 首轮禁 feedback、label/positive 双向一致、负标签/隔离原因条件；`B1` §1.2、`node_export.py::validate_node_row/consume_rows`。 |
| `NE-I08` | node_export §5 I-08 | 已修复 | 导出先逐行校验、对账 ok、行列/manifest 扫描 PASS，再临时目录原子改名；目标已存在拒绝，泄漏 FAIL 不创建目标；bundle/exclusion 目标版本另记；`B1` §1.2、`node_export.py::export_node_views`。 |

### 2.3 不计入 44 的观察项

- `L3-I07`（原报告写 `I7`/`L3-I7`，一般）：`B3_L0_L3_20270101.md` §1.3 判定为**非缺陷判定（观察项）**；`L3Composition._claim_in_tx` 的 `if not node.verification_conditions` 与 `submit_implementation` 的 `if unauthorized:` 在当前公开 API 不可达，属于冗余防御守卫，不是实现-设计反例。保留防御并说明不可达，不计入 44。

### 2.4 44 项终局计数与对账

| 终局类型 | recursive_runtime | role_schema | l1 | l2 | l0 | l3 | node_export | 合计 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 已修复 | 3 | 1 | 5 | 9 | 4 | 9 | 7 | **38** |
| 非缺陷判定 | 0 | 1 | 1 | 0 | 0 | 0 | 0 | **2** |
| 阻塞转交 | 0 | 0 | 0 | 0 | 0 | 1 | 1 | **2** |
| 待确认 | 0 | 1 | 0 | 1 | 0 | 0 | 0 | **2** |
| **合计（44）** | **3** | **3** | **6** | **10** | **4** | **10** | **8** | **44** |

结论：44 项无遗漏、无重复；与 TEST_AUDIT 原文 44 口径一致，与 Triage 揭示的“45 原始标识、扣除 `L3-I07`”差异来源一致，与 B1–B4 原始计数相加可逐项还原。修复 38 项是 D1 对“实现-设计不一致”的结案；它们不改变 123 条设计问题中“已定稿未实现 36”的终局，因为后者看的是跨阶段目标版本/实际入口完整接线，而非局部不一致已修。

## 3. C 阶段转交项纳入矩阵附表

### 3.1 C1 分母：26 个旧入口与 13 项能力

**26 个旧入口处置：** 显式固定模板隔离 **2**（`rd09_trial`、`expansion_trial`）+ 历史研究/夹具/参考入口隔离保留 **17** + 独立数据工厂管线原样保留 **4** + 组件复用且旧入口隔离 **2** + 新入口扩展隔离导出 **1** = **26**。只有 **2/26** 新增统一 `fixed_template_control` 与 `production=True` 拒绝；其余 24 个未统一标签（G-10），不能写成“全部旧入口已显式隔离”。证据：`C3_MIGRATION_COMPLETENESS_20270101.md` §1、§7；`recursive_production.py::LEGACY_TEMPLATE_ENTRIES/reject_legacy_production`。

**13 项能力迁移口径：** C2 阶段表曾记“接通 7、部分 1、C4 转交 2、C5 转交 2、FIM 未接通 1”；C4/C5 落地后，C3 按“完整迁移”重核为 **已接通 6（#1、#2、#3、#5、#9、#12）、部分接通 6（#4、#6、#7、#8、#10、#11）、整项丢失 0、隔离保留显式 1（#13）、能力待裁决 0**。这是口径收敛，不否认 C2/C4/C5 已落地的局部开发路径。

| # | C1 能力 | C3 终局 | 缺段/边界（逐项） | 归属与阻塞级别 | 证据 |
|---:|---|---|---|---|---|
| 1 | 教师客户端、重试/超时 | 已接通（开发/离线） | 429/5xx 有限重试、无响应 `TRANSPORT_UNKNOWN` 不重发；仅 `MockTransport` 证据，真实教师调用 0 | D2 独立复核；真实调用归 D5（阻断真实试生产） | `C3` §2.2 #1；`common/client.py::Client.request`、`recursive_production.py::TeacherCall` |
| 2 | expected-model 守卫 | 已接通（开发/离线） | 配置与响应精确等值、缺 model/错 model 无 DECISION；真实模型未验证 | D2 独立复核；D5 真实调用前置 | `C3` §2.2 #2；`ProductionRuntime.__init__`、`TeacherCall.accepts_model` |
| 3 | 并发与分钟速率 | 已接通（同 Store 单并发范围） | 同 Store `(endpoint,credential)` flock+持久间隔；跨 Store/主机共享限流与强制中止流未证实 | D2 复验范围界定；跨机扩展归后续 | `C3` §2.2 #3；`common/client.py::Client.endpoint_slot` |
| 4 | 真实 token 计量与字节代理 | **部分接通** | provider usage 已记录但不回写 `NodeRounds.settle_invocation`；缺 usage 不标 estimated，预算仍按 canonical UTF-8 字节代理 | D2/D5；**重要**（G-01） | `C3` §2.2 #4、G-01；`recursive_production.py::reported_usage`、`recursive_runtime.py::_call`、`node_rounds.py::settle_invocation` |
| 5 | 预算/额度记账 | 已接通（免费路由、单 Run Store） | ModelBudget/HTTP ledger/NodeRounds 分账与 STOPPED_BUDGET/INTERRUPTED 已接；真实付费/多机不接 | D2/D5；付费另行审批，不在本轮 | `C3` §2.2 #5；`ProductionRuntime._decide`、`recursive_production.py::ModelBudget` |
| 6 | 多候选采样 | **部分接通** | 仅 L2 `bind/plan/behavior` 与 L3 `implement` 进 C4 同状态候选；L1 初拆/修订、L2 `propose/ask/stop/typed_hole`、L0 无候选批 | D2/后续工单；**重要**（G-02） | `C3` §2.2 #6、G-02；`recursive_production.py::_local_candidate`、`recursive_scoring.py::run` |
| 7 | 教师评分与反馈再生成 | **部分接通** | 局部 L2/L3 动作有独立 Quality/Alignment 与反馈复验；L0/L1/非局部动作未接，旧 trial7 隔离保留 | D2/后续工单；**重要**（G-03） | `C3` §2.2 #7、G-03；`recursive_scoring.py::run/evaluate/revise_is_better`、`eval_feedback_4b.py` |
| 8 | FIM 补全/修复 | **部分接通，正式 FIM 未接通** | 仅离线 `MockTransport` + 注入 adapter 的局部编辑反哺；无 live FIM runner、真实 Git/隐藏 Oracle/根独立检查、正式来源许可，真实产物消费 0 | D5/后续；**阻断**（G-04、G-06） | `C3` §2.2 #8、§4.3、G-04；`recursive_production.py::ProductionRuntime.__init__`「offline probing…」、`recursive_primitives.py::implementation_feedback` |
| 9 | Primitive 检索 Top-N/排序/三值 | 已接通（开发/离线） | BM25、三值、曝光分母、隔离导出已接；正式准入/发布后可见性/真实 provider 执行未证实 | D5/G4 原授权；正式执行 0 | `C3` §2.2 #9；`recursive_primitives.py::retrieve`、`retrieval_v012.py::PrimitiveCandidateProjector.project` |
| 10 | Primitive 提名/ingest/Review/晋升 | **部分接通** | Candidate 暂存、advisory review、HumanReviewer/旧证据驱动的 Reusable 交接；正式 AI Review、G4 准入、安装/可见性/执行未接 | D5/G4 原授权；**阻断**（G-05） | `C3` §2.2 #10、G-05；`recursive_primitives.py::queue_review/promote_reviewed` |
| 11 | 来源许可门禁 | **部分接通** | 排除表/许可基本门已接；contamination/permission 为操作端声明，未走 `training_admission/production_policy`；FIM 候选未继承 Runtime license/source_inheritance | D5/后续来源工单；**阻断**（G-06） | `C3` §2.2 #11、G-06；`recursive_production.py::REVIEW_SCHEMA/_source`、`recursive_primitives.py::implementation_feedback` |
| 12 | 持久化 Store | 已接通（代码+离线证据） | 同一 Store 持久任务/路由/事件/图/队列/轮次/工件；新入口真实 `runs/` 归档 0 | D2 复验；真实归档归 D5（G-12） | `C3` §2.2 #12；`recursive_runtime.py::_start/_call`、`node_export.py::export_recursive_diagnostics` |
| 13 | 导出视图 | 隔离保留（显式 quarantine） | 诊断/评分/检索均隔离且 `training_eligible=false`；旧 `export_node_views` 仍可 positive_candidate 但禁训（NE:D-01 待裁）；正式导出未开 | D4/D5；NE:D-01 用户裁决 | `C3` §2.2 #13、§7.3；`node_export.py::export_recursive_diagnostics/scoring/retriever`、`NodeTrainingConsumer.positive_examples` |

### 3.2 局部缺口 6（G-01..G-06）与跨阶段缺口 6（G-07..G-12）

| ID | 缺口摘要（当前实际边界） | 归属 | 阻塞级别 | 证据 |
|---|---|---|---|---|
| G-01 | provider usage 不回写预算；缺 usage 未标 estimated；`NodeRounds` 仍以 UTF-8 字节代理结算 | D2/D5（精确 token/付费预算声明前必须解决） | 重要（免费粗预算可继续，不阻断当前静态收敛） | `C3` §8.1；`recursive_production.py::reported_usage`、`recursive_runtime.py::_call`、`node_rounds.py::settle_invocation` |
| G-02 | 多候选只覆盖 L2 bind/plan/behavior 与 L3 implement；L1/L0/非局部动作无候选批 | D2/后续工单 | 重要（CA-04/07 覆盖范围） | `C3` §8.1；`recursive_production.py::_local_candidate` |
| G-03 | 评分/低分反馈/再生成同 G-02 范围缺口；旧 trial7 角色评分仍隔离 | D2/后续工单 | 重要 | `C3` §8.1；`recursive_scoring.py::run`、`eval_feedback_4b.py` |
| G-04 | 正式 FIM 未接通：只有离线 MockTransport+adapter；缺 live runner、真实 Git/隐藏 Oracle/根独立检查、正式来源许可 | D5/后续经审定 C3/D 路径 | **阻断**正式 FIM/生产验收 | `C3` §8.1、§4.3；`recursive_production.py::__init__`、`recursive_primitives.py::implementation_feedback`、`C5` §4.3 |
| G-05 | 正式 AI Review、G4 准入、安装、发布后可见性/执行未接；Reusable 仅 `AWAITING_EXTERNAL_APPROVAL` | D5/G4 原授权/用户逐卷决定 | **阻断**正式 Primitive 准入与安装 | `C3` §8.1、§4.4；`recursive_primitives.py::queue_review/promote_reviewed`「installation=NOT_RUN」 |
| G-06 | 权威来源继承信封与正式准入未接；`REVIEW_SCHEMA` 的 permission/contamination 为操作端声明；FIM 候选不继承 Runtime license/source_inheritance | D5/后续来源工单 | **阻断**正式训练/来源受限路径与 FIM 晋升 | `C3` §8.1、§4.3；`recursive_production.py::REVIEW_SCHEMA/_source`、`recursive_primitives.py::implementation_feedback`、`l2_behavior_plan.py::_source_refs_intact` |
| G-07 | C4 对账残差：`C4_CHOICE` 未校 basis/唯一/必需事件，`C4_SELECTED` 与 CHOICE 未闭合；R3 Alignment 仍参与 ranked/choose/采样；Alignment 反事实未校同 task_id；根 L3 无 `frozen_requirements` | D2/D4（必要时 C4 后续） | **阻断** CA-08 完整对账；R3 口径高风险 | `C3` §3.3、§8.2；`recursive_scoring.py::reconcile/ranked/choose`、`scoring_material.py::checked_pair`、`recursive_production.py::_project_teacher` |
| G-08 | C5 Retriever 独立 JSONL 无 `nomination_event_refs`；双引用只在 diagnostic `calls[].extensions.C5` | D4/C5 后续 | 重要（CA-08） | `C3` §4.2、§8.2；`recursive_primitives.py::research_rows/call_links` |
| G-09 | C6/C7 规则只在生成物自盖；`construct.distribution`、`start_offline` 入站 rules/version、`expansion_plan(report)` 不校验；C7 只准 offline runtime | D5/后续入口校验工单 | 高（扩量/试生产前） | `C3` §5.2、§8.2；`task_constructor.py::construct/start_offline/expansion_plan` |
| G-10 | 仅 RD09/EXP10 有统一 `fixed_template_control`；其他 24 个旧入口未统一标签、默认旧 CLI 未硬禁；旧导出仍可有 positive_candidate（NE:D-01 待裁） | D5/D4 + 用户（NE:D-01） | 高（CA-07/模板误用） | `C3` §7、§8.2；`recursive_production.py::LEGACY_TEMPLATE_ENTRIES`、`node_export.py::_finalize_row`、`NodeTrainingConsumer.positive_examples` |
| G-11 | C1-SCORE-01 残差：普通角色响应 Schema 错误只落通用 REJECTED、无 category；旧 trial7 FAILED 无细分字段不可可靠回填 | D2/D4 | 重要（历史口径/异常分类） | `C3` §3.1、§8.2；`recursive_runtime.py::_call/step`、`trial7_runner.py::_run_independent_roles` |
| G-12 | 真实执行证据 0：新入口无真实 `recursive_tasks` 归档；全部“已接通”仅开发/离线；C2 深层根失败、f03 反证仍在 | D2/D5 | **阻断**真实试生产/核心验收 | `C3` §8.2/§9；`C2` 深层阻塞、`recursive_runtime.py`、`recursive_production.py`；真实教师 0 |

### 3.3 正式能力、FIM 与 C4/C5/C6/C7 转交状态

| 事项 | 当前终局计数/状态 | 边界与归属 | 证据 |
|---|---|---|---|
| 正式 FIM | **未接通（0）** | 只有离线 MockTransport+adapter 的局部编辑反哺；无 live FIM runner、真实仓库/隐藏 Oracle/根级独立验收、正式来源审核与真实产物消费。归 D5/后续，阻断正式 FIM/生产验收；不得把 C5 离线 FIM 探针写成正式 FIM | `C3` §4.3/§4.4/§8.1 G-04；`C2` §3；`C5` §3；`recursive_production.py::__init__`、`recursive_primitives.py::implementation_feedback` |
| 把 FIM 候选晋升/发布 | 0/未证实 | 只有临时副本构造 Candidate + `PENDING_REVIEW` 变体；`source_refs` 仅基快照 hash、license UNKNOWN、不继承 Runtime 许可；无下游发布/安装/检索/训练消费 | `C3` §4.3/§4.4；`C5` §3「正式 FIM、生产域 AI Review、G4 准入、安装后可见性和执行未获本单证明」；G-04/G-06 |
| 生产域 AI Review | 0（未调用） | `queue_review` 默认空 packet/无 diagnose_fn；离线注入分析仅 advisory、`requires_human_signoff=true`；无真实 AI Review | `C3` §4.4；`recursive_primitives.py::queue_review`；`C5` 完成计数「真实 AI Review 0」 |
| G4 正式准入 | 0（未授权） | Reusable 只写 `AWAITING_EXTERNAL_APPROVAL`；12 候选实际正式晋升/准入等 HumanReviewer 与用户逐卷决定，`chain admitted=false`、M7 BLOCKED 不动 | `C3` §4.4/§8.3；`recursive_primitives.py::promote_reviewed`；`C5` 完成计数；`TODO.md` 现状 |
| 正式安装 / 发布后可见性 / provider 执行 | **0 / 0 / 0** | handoff 固定 `installation=NOT_RUN`、`retrieval_visibility=NOT_PUBLISHED`、`execution=NOT_RUN`；无 `InstallationRegistry` 写入、发布后可见性或执行实测 | `C3` §4.4；`recursive_primitives.py::promote_reviewed`；`C5` 完成计数 |
| 真实触发后 FIM 产物消费 | **0（未证实）** | 只有离线临时副本探针；Runtime 节点闭环只消费原 artifact/checks，无下游读取 sidecar/candidate 发布/安装/检索/训练 | `C3` §4.4；`recursive_primitives.py`；`C5` 完成计数 |
| C4 多候选/评分 | 离线开发路径已接；真实 0 | C1-SCORE-01..04 已给处置，4/4 新入口有离线证据；但 G-07（CHOICE/R3/配对/根 L3）与 G-11（普通角色错误分类）未闭，真实评分调用 0 | `C4_SCORING_MULTICANDIDATE_20270101.md` 完成计数；`C3` §3/§8.2；`recursive_scoring.py`、`node_export.py::export_recursive_scoring` |
| C5 Primitive 检索/提名/审核 | 离线开发路径已接；正式 0 | C1-PRIM-01..05 5/5 处置；临时 Store 中有 Verified 1 / Reusable 1 / 准入交接 1 的机制探针，但正式准入/安装/发布/执行均 0，G-08 双引用导出缺段；真实 AI Review/新样本/检索调用 0 | `C5_PRIMITIVE_RETRIEVAL_NOMINATION_20270101.md` 完成计数；`C3` §4/§8.1–8.2；`recursive_primitives.py` |
| C6 未完成度/路由 | 离线 5 形态探针 5/5；真实 0 | 六维历史 60/60（Completion/Semantic/Context/Dependency/Atomicity 各 60 UNKNOWN；Difficulty 60×4 槽均 UNKNOWN，合计展开 540 个标量 UNKNOWN），五形态探针 4 VERIFIED + 1 INTERACTION_DONE；真实教师/新样本 0，C6 规则入站强制缺 G-09 | `C6_INCOMPLETENESS_ROUTING_20270101.md` 完成计数；`C3` §5/§8.2；`incompleteness.py::assess/decide` |
| C7 AI 衍生题构造 | 离线 Python 5 形态 5/5；真实 0 | 临时 Git 五形态（含跨模块/回退重叠）离线构造/恢复/验证通过；历史 60/60 PRESERVED_TARGET，真实五语言×五形态 25/25 空；只准 `start_offline`，真实新样本/实测难度 0，规则入口缺 G-09 | `C7_TASK_CONSTRUCTOR_20270101.md` 结论/完成表；`C3` §5/§8.2；`task_constructor.py::TaskConstructor.construct/start_offline` |
| 固定模板入口隔离 | 2/26 显式，其余 24 未统一标签 | RD09/EXP10 有 `fixed_template_control` 与生产拒绝；其他旧模板/研究入口仍靠旧边界与操作者不误用，旧导出仍可 positive_candidate，NE:D-01 未裁 | `C3` §1/§7、G-10；`recursive_production.py::LEGACY_TEMPLATE_ENTRIES`、`rd09_trial.py::BOUNDARY`、`expansion_trial.py::BOUNDARY` |
| C2 深层根闭合 / 既有 f03 | **失败/UNKNOWN（未闭）** | 附加深层探针图推进到修订 3、叶/中间 PASS，根因旧图 L1 validator 绑定过期报 `L1 feedback validator binding is stale`，根 `UNKNOWN`；`test_f03...` 在常模/-O 均 `UNKNOWN != VERIFIED`，属 P-01 待裁，不作为通过抵消 | `C2` §4「深层闭合阻塞」；`C3` §6/§9.1；`l2_reasoner.py::_l1_continuation_feedback`；`tests/test_recursive_runtime.py::test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected` |
| 真实教师 / 新样本 / AI Review / FIM 触发 / 正式训练导出 | **0 / 0 / 0 / 0 / 0** | 全部“已接通”仅为离线 Store/fixture 开发证据；`training_eligible=false`、`production_enabled=false`、`formal_export=false`；正式训练与导出关闭，CA-10 不在本轮 | `C3` §9.2/§10；`C2` §5；`C4`/`C5`/`C6`/`C7` 完成计数 |

## 4. 待裁决总表（12 项，只登记不裁决）

> 本表不推荐方案、不按任一选项实现，不改变旧记录、旧门禁或历史判定。11 条核心语义来自 `A6_TRAINING_DATA_20270101.md`「与 A2–A5 待确认清单的合并去重」；P-01 来自 `C2_NEW_PRODUCTION_ENTRY_20270101.md` §4 与 `C3_MIGRATION_COMPLETENESS_20270101.md` §8.4。获批时应记录用户明确原话、日期、版本、适用范围，再对受影响路径独立复验。

| 编号 | 一句话问题 | 影响面 | 等谁确认 |
|---|---|---|---|
| `RR:D-03` | 递归 L2 首轮是否新增版本绑定的 `initial_facts`，以及来源权限和同键恢复由谁确认。 | CI-05、CA-05/T5；L2 首轮可见事实、C2/C5/C6 初始事实与隔离反例。 | 用户/GPT（当前未裁决，保持既有投影边界） |
| `R-D03` | 继承依赖在唯一、多覆盖、零覆盖时如何表达 `duty/purpose`，哪些派生值必须由 Runtime 生成。 | CI-02/08、CA-03；L1 初始/局部契约、多义务归属和依赖选择。 | 用户/GPT（当前未裁决，旧 wire 仅兼容） |
| `L3-D14` | 原始义务是否按可信根快照 ID 与 AND/OR 跨节点聚合，缺证、失配、反证如何分别判定。 | CI-12、CA-03/06/08；L3 根独立验证、原始义务守恒和深层闭环。 | 用户/GPT（当前未裁决，首匹配规则保留） |
| `L2-D18` | 多个 OR 替代均有证据时由谁作生效选择、如何授权、冲突与失效如何处理。 | CI-02/03、CA-02/04/06；图闭合与 L3 消费；不等同 C4 软评分候选选择。 | 用户/GPT（当前未裁决，仍取首个已验替代） |
| `L0-D05` | 活跃 L0 请求遇无关兄弟/图版本变化时能否跨版本重绑定既有事实，以及需要哪些独立证据。 | CI-05/09/14、CA-05；精确恢复、合法复用、旧答复/错唤醒边界。 | 用户/GPT（当前未裁决，严格版本拒绝保留） |
| `L3-D06` | 全局/混合反证如何可信归因到 behavior/requirement/context，未归因根反证是否暂停自动回流。 | CI-06/12、CA-04/08；失败反馈、责任守恒、误派风险。 | 用户/GPT（当前未裁决，既有回流分支保留） |
| `L3-D07` | OR 组合应收集哪些贡献节点、未选分支义务和真实依赖闭包，哪些写读重叠允许共享授权。 | CI-05/12、CA-06；多分支组合、共享产物权限与未选分支处理。 | 用户/GPT（当前未裁决，既有 OR/范围规则保留） |
| `R-D06` | 原子性四项证据由谁裁决、何为充分/冲突，Runtime 如何据此给当前原子凭证。 | CI-02/08、CA-01/03/06；L1 direct/结构信任与直入凭证路径。 | 用户/GPT（当前未裁决，旧可信证据门禁保留） |
| `L1-D03` | 已有效原子凭证在收到反馈后能否撤回、谁独立复核与授权、版本失效后果如何。 | CI-02/03/06/09、CA-01/03/05/06；原子节点结构入口与撤回后继；批准前仅拒绝静默改写。 | 用户/GPT（当前未裁决，撤回机制暂停） |
| `NE:D-01` | 隔离预览是否可向授权审查者暴露 `review_only` 正向候选，以及禁训时正式入口如何拒绝。 | CI-07/13、CA-07；export scope、`positive_rows`/`positive_examples()`、旧模板行与消费者隔离。 | 用户/GPT（当前未裁决，暴露面未改） |
| `NE:D-13` | 正式评估是否允许经独立审查的外部留出替代本数据集 validation/test，冲突组何时可恢复正式用途。 | CI-07/13、CA-07（CA-10 不在本轮）；切分例外、跨语言血缘与评估独立性。 | 用户/GPT（当前未裁决，正式例外关闭） |
| `P-01`（C2 根回执） | 局部再拆分推进图版本后，谁依据哪些独立证据产生当前根继续执行所需的受信回执，责任归哪个工单。 | CA-03/04/06、CI-02/03/04/06/08/09；C2 深层根 UNKNOWN、既有 `f03` 失败、C3 深层验收、D2/D4/D5；不得改绑旧凭证或放宽 f03。 | 用户明确裁决，并指定实施归属（当前未裁决，严格绑定与失败保留） |

**汇总：** 11 条核心语义 + 1 条 C2 现行根回执责任 = **12 项**。C3 的 `P-02..P-12` 即上表 11 条的别名编号，不另外增加分母；“只登记不裁决”也适用于 C2/C3/C4/C5/C6/C7 报告中重复出现的同一项目。

## 5. D 阶段前置清单（只列清单，不执行）

### 5.1 D2：CORE-05 独立复验输入

| 输入 | 必须提供/固定 | 不得替代或越权 |
|---|---|---|
| 审查快照与职责 | 冻结 `63f8357` + 当前未提交收敛改动的完整工作区快照（含文件摘要/补丁清单）；确认独立审查者、实现者与运行者分离；独立审查者事先保管留出、oracle、权限标记和反例 | 实现者自测、B/C 阶段定向绿色、业务 PASS、历史结果均不得签成 CA 通过；不得事后改阈值/删探针/改 oracle |
| 设计与验收真源 | `docs/research/CORE_INVARIANTS.md`（CI-01..CI-14）、`CORE_ACCEPTANCE.md`（T1–T8、CA-01..CA-09、四路对账、必拒反例）、本 D1 矩阵的 55/36/11/7/14 状态与 12 项未决 | CA-10 排除，不把本轮写成 CI-01/CI-11/CA-10 通过；不把待确认项按推荐方案当作已批准 |
| 实际入口与代码清单 | `recursive_production.py::ProductionRuntime.start/run/_decide`、`recursive_runtime.py::RecursiveRuntime._*`、`role_schema.py::validate_output/VERSION_V2`、`l1/l2/l0/l3`、`node_export.py`、`recursive_scoring.py`、`recursive_primitives.py`、`task_constructor.py` 的当前入口与调用链 | 只看模块存在/单测文件存在不签“已实现”；需核 v2 真实接线：L1 初拆/修订仍走 v1 适配、L2 反馈旧形状、L0 内部 observation_refs/grant、导出目标 Schema 的未闭段 |
| CA-01..CA-04/T1–T8 输入 | 审查者独立构造/保管的 T1 原子直入、T2 多分支、T3 深层依赖、T4 分支深度差、T5 信息缺失恢复、T6 失败返工/重分、T7 循环预算、T8 暂停恢复身份的成对输入与属性 oracle；核原始调用、调度、图版本、回执 | 不得使用预写/固定业务拓扑或模板监督充作自主递归；P-01 未裁时深层根闭合/f03 反证必须先列为失败/未证实 |
| CA-05/CA-06/CA-08 权限与证据 | 独立权限矩阵（身份、资源、阶段、grant、expected/actual）、可见快照/请求/适配/重试/持久化/导出标记；独立根检查与语义 oracle；原始请求/响应/工件可读性、版本、摘要和跨任务拒绝反例 | 不把实现者合成标记探针当 0 越权；不把结构启发式当语义无泄漏；任何缺失原件/消费者证据记未证实 |
| CA-07/CA-09 | 独立 Store 复核者执行正式消费/逐行读回（当前仍须保持禁训，除非单独获批）；独立审查者执行固定拓扑/随机伪造拓扑/固定状态流/全局上下文泄露等必拒反例及 CA-09 变异 | 当前隔离导出、参考消费者、固定 46 行夹具只算开发证据；不得打开 `training_eligible`、正式训练或正式导出 |
| 已知反证与缺口包 | C2 深层根 UNKNOWN + `f03` 两模式 `UNKNOWN != VERIFIED`；C3 G-01..G-12、P-01..P-12；`test_node_acceptance` 既有断言不匹配（B3 §7.2）作为已知失败/待同步项；B1–B4 定向与变异仅作开发证据 | 不用其他局部测试绿色抵消 f03、G-04/G-05/G-06/G-12；未解决 P-01 前 CA-03/04/06 不能签收 |
| D2 交付 | 逐 CA/CI 的 PASS / FAIL / 未证实、原始证据位置、重启/失败原态、未覆盖分母、独立审查者签名与快照日期；不修改正式标准，若需变更按 AGENTS 提案停受影响路径等用户批准 | 不自行批准任何待确认语义或 Primitive；不签发正式生产/训练/导出资格 |

### 5.2 D3：全量双模范围

| 范围/门禁 | 清单 | 验收口径与已知风险 |
|---|---|---|
| 常模全量 | 仓库根：`.venv-df/bin/python -m unittest discover -s tests`（后台/长超时，不把耗时长当卡死） | 以实际收集数与完成结果记录；AGENTS 写“460 项”、TODO 现状写“564 项”，两者不一致，D3 必须报实际 discover 数并说明差异，不得沿用旧数字冒充结果；若未跑完/被中断不算通过 |
| `-O` 全量 | 仓库根：`.venv-df/bin/python -O -m unittest discover -s tests` | 两种模式都须完整跑完并逐项核对；不能只跑改动文件或跳过失败项。当前 f03 已知两模式失败，`test_node_acceptance` 有 1 项既有不匹配（B3 §5.2），修复/用户裁定前不得宣称双绿 |
| 相关专项/边界 | 必须覆盖 B1–B4、C2、C4–C7、RD-09/EXP-10/角色 Schema 相关测试文件，含既有与新增：`tests/test_recursive_runtime.py`、`test_node_export.py`、`test_role_schema.py`、`test_l1_decomposer.py`、`test_l2_reasoner.py`、`test_l0_recovery.py`、`test_l3_composition.py`、`test_node_queue.py`、`test_node_rounds.py`、`test_eval_feedback_4b.py`、`test_recursive_production.py`、`test_recursive_scoring.py`、`test_recursive_primitives.py`、`test_task_constructor.py`、`test_node_acceptance.py` | 本轮新增/修改测试不得被跳过、删项或放宽；逐项列明改动文件、测试数前后、跳过/放宽清单和理由；B1–B4 的定向/变异只是开发证据，不能代替全量双模 |
| d1-d2 测试套件（非 D1/D2 工单） | `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`（期望 D1 10/10、D2 6/6，按当前仓库实际收集） | 与全量套件分开报；不把 d1-d2 数字混入 unittest 460/564 口径 |
| 冻结与红线审计 | 全量套件应含冻结检查，期望 0 违规；另核相对 HEAD 的冻结路径差异：`behavior_proto/`、`schemas/`、`configs/`、`data_factory/scorer.py`、`data_factory/adapters/validator.py`、`data_factory/common/schema.py` 为空 | 不使用已过期 `reports/data_factory/semantic-kernel-v03/verify_release.py`（硬编码 335/350）做验收；不修改 coverage 口径、Validator、认证/证据/准入标准或冻结路径 |
| 工作区/过程 | 固定 D3 开始与结束快照；只用精确路径；不 `git add -A`；不触碰 `runs/` 原始内容；不读取/打印密钥或 `.env`；零真实教师调用；不改变 `network_enabled=false`、`paid_provider_enabled=false`、`max_paid_budget=0`、`training_eligible=false`、正式导出关闭 | 失败结果、原断言、测试输出与修复记录全部保留；P-01 未裁、C3 G-04/G-05/G-06/G-12 未闭前，D3 绿色也不能替代 D2/D4/D5 或正式准入 |

### 5.3 D4：四路对账输入

| 对账路/实体 | 输入材料 | 必须核对的关系与门槛 |
|---|---|---|
| 第一路：原始请求与输出 | 每次实际发送的 request、raw response、adapted output、角色、模型/后端、schema/入口版本、invocation/candidate ID、请求/响应摘要；C2/C4/C5/C6/C7 的离线 HTTP 捕获与 Store 原件 | 机械转换可从原始响应回放；不得把适配器补写的义务/节点/边归给模型；缺失原件即未证实；按 CA-03/CA-08 区分“内容相同”与“模型自主决定拓扑” |
| 第二路：调度事件 | `recursive_events`、`node_queue_events`、`ADMITTED/INVOKED/RETURNED/DECISION`、`C4_*`、`PRIMITIVE_RETRIEVED/PRIMITIVE_NOMINATION_STAGED`、`IMPLEMENTATION_*`、`L3_*`、图版本与节点版本事件 | 每条动作/事件绑定 task/node/graph revision/node version/work item/round/attempt/invocation/candidate；核对领取、等待、反馈、恢复、预算扣减、失效传播；G-11 的普通角色错误分类与历史 trial7 FAILED 不得猜填归因 |
| 第三路：持久轨迹 | Store artifacts/raw/ledger、图修订与 `NodeEvidence`、队列/轮次/预算、候选/流/订单/方案、评分与需求来源、Primitive 检索/提名/审阅记录 | 按最早引入版本对齐边、端口生产/消费、已验证工件、责任独立性；核 P-01 根回执旧图->现行图链与 f03/深层 UNKNOWN 原态；G-07 C4_CHOICE/C4_SELECTED/EXPOSURE/FEEDBACK/REVERIFIED/R3 与 Alignment task_id；G-04/G-06 FIM 基快照/父版本/许可/source_refs |
| 第四路：导出与读取 | `export_recursive_diagnostics`、`export_recursive_scoring`、`export_recursive_retriever`、旧 `export_node_views`、消费回执/隔离读回、C6/C7 JSONL 回填/复评文件、manifest 与 exclusion 记录 | 逐候选动作应有保留行或完整排除理由；核对 export_id/group/split/来源继承/loss policy/negative_sample=false；G-08 Retriever JSONL 缺 `nomination_event_refs`（当前双引用只在 diagnostic `calls[].extensions.C5`）；G-10 旧模板 positive_candidate 与 NE:D-01 待裁；G-09 C6/C7 规则入站强制 |
| 身份/版本映射与控制 | 独立审查者控制的 task/family/language/source lineage、graph revision、node version、work/round/attempt/candidate/invocation 映射表；离线与真实运行分开编号 | 不得用同名 ID 或序列化一致代替真实因果/版本对账；同一来源/题族跨运行/语言须同组；未知/缺失映射记未证实，不按形状猜 |
| 失败/反例/未验证分母 | 被拒绝提案、预算停止、UNKNOWN、基础设施中断、重复/串版/跨任务/错唤醒反例、跨进程恢复与在途重结算记录；另列 C1/C3/C4/C5/C6/C7 的模板/固定夹具与真实运行分母 | 未解释孤儿、不符、串版、丢失、虚增、重复必须为 0；缺失原始工件或消费者证据即未证实；不得把离线 fixture、固定 46 行、历史 trial7 补测或实现者变异算作正式全量对账 |
| D4 输出 | 按实体（动作/边/工件/导出行）对账表、唯一来源/排除理由、未解释项计数、原始文件/Store 路径、失败原态、独立复核签名 | 未闭合 G-07/G-08/G-10/G-11、P-01、G-04/G-06 或真实运行 0 时，D4 只能记 FAIL/未证实，不签 CA-08/CA-09；不得补造缺失事件或根 validator |

### 5.4 D5：试生产前置与额度报批所需信息

#### 5.4.1 试生产前置（全部未完成/未批准前保持关闭）

| 前置门 | 必须满足/提交 | 当前状态 |
|---|---|---|
| 待裁决与批准范围 | 12 项待裁决按受影响路径逐项获得用户明确原话、日期、版本、适用范围；P-01 必须先裁并指定实施归属；未获批项保持旧门禁/暂停，不按推荐方案先行实现 | 12 项全部待裁；P-01 导致深层根 UNKNOWN、f03 两模式失败 |
| 独立复验与全量门禁 | D2 对受影响 CA-01..CA-09 给 PASS/FAIL/未证实，P-01 修复后重跑 f03/深层；D3 常模与 `-O` 全量、D1/D2、冻结检查全绿；D4 四路对账未解释项为 0 | 本轮 D2/D3/D4 未执行；当前已知 f03/深层根失败与 `test_node_acceptance` 既有不匹配 |
| 试生产任务与数据边界 | 冻结版本化任务清单/manifest（任务 ID、来源/血缘/切分、独立 Oracle/公开契约隔离、正反例、Runtime smoke）；明确是否复用 C1 10 题及不可复制 H1–H20/冻结开发集；来源许可/污染/排除表有效 | C1/C7 有离线任务/构造证据，真实新样本 0；正式来源继承 G-06 未闭，模板入口 G-10 未统一隔离 |
| 正式 FIM/L3/组合路径 | 若试生产覆盖 L3/FIM：live 受审 adapter、真实 Git 基快照/隐藏 Oracle、局检与根独立验收、真实产物消费、许可/source_refs 继承；否则明确排除该类任务 | 正式 FIM 0（G-04/G-06）；L3 取消/证据 resolver/原始义务等待闭；C2 深层根未闭 |
| Primitive 与 Review 门禁 | 若使用 Primitive/AI Review：正式 AI Review 策略、HumanReviewer/G4 逐卷准入、InstallationRegistry、发布后可见性/执行与来源审计；否则保持 0 且不冒充已安装 | 正式 AI Review 0、G4 准入 0、安装/发布/执行 0；12 候选实际晋升等待原治理链；`chain admitted=false`、M7 BLOCKED 不变 |
| 来源/许可与导出边界 | 完整来源信封、`training_admission/production_policy`、保留集/污染/禁训检查、FIM 许可传递；隔离诊断/评分/检索导出与正式导出分开；`NE:D-01/NE:D-13` 获批前不打开预览/正式消费或切分例外 | `training_eligible=false`、`production_enabled=false`、`formal_export=false` 保持；G-06/G-10 未闭；正式训练/导出 0 |
| 教师/网络/预算与故障隔离 | 显式免费教师配置、模型/端点 guard、单批预算与账本、限速/超时/重试、中断/恢复、失败隔离、原始证据落盘、零付费；真实调用由用户另行批准 | `network_enabled=false`、`paid_provider_enabled=false`、`max_paid_budget=0` 不动；真实教师调用 0；RR:D-05/G-01 精确 token 计量未闭（免费粗预算可用性需在申请中说明） |
| C6/C7 规则与扩量 | 试生产若含 AI 衍生题：C7 仅离线 `start_offline`，需另接通受审 live 构造/来源/许可/独立复核；C6 六维与 C7 五形态规则入站强制（G-09）、真实测量/难度/分布与 0 分母处理明确 | C7 真实构造 0；历史 60/60 PRESERVED_TARGET、真实五语言×五形态 25/25 空；G-09 未闭 |
| 回滚/记录与合规 | 保留旧失败/UNKNOWN/隔离记录；中断后不能自动重发未知 HTTP；正式导出/训练继续关闭；零真实教师调用与真实轨迹数分开记账；不读取/打印密钥 | 当前所有 C 阶段报告与 D1 均为离线/静态证据；无真实 `runs/` 新入口归档（G-12） |

#### 5.4.2 额度报批所需信息（由用户审批，不由本报告设定数值）

| 报批字段 | 需填写内容 | 当前/注意 |
|---|---|---|
| 批准原话、日期、范围、版本 | 用户明确批准的试生产问题/路径/模型/任务批次/版本/有效期；未批准项继续暂停 | 当前无试生产批准；不得写“用户已确认”；待裁 12 项不得混入默认批准 |
| Provider / 路由 / 模型身份 | provider ID、路由名、expected model（精确字符串）、endpoint 环境变量名（只填名称不填值）、免费/付费属性；是否只用学校免费模型 | 现行要求免费教师、`provider_model==expected_model`、响应 `served==expected_model`；付费需另批，本轮不启用 |
| 任务批次与采样预算 | 任务 manifest/IDs/数量（是否复用 C1 10 题）、每题次数/多候选数、反馈/修订上限、总候选与复验上限 | 先给明确分母；不把离线五形态/固定夹具冒充真实批次；C4 当前仅局部动作候选，G-02/G-03 未全接 |
| 调用额度与并发 | `max_model_calls`、`max_http_calls`、`max_retries`、`max_total_calls`/批次上限、并发 worker 数、每分钟/端点间隔、截止时间窗口 | 当前单 Store 单并发/endpoint flock；跨 Store/主机未证实；不得超出现有免费额度或未经批准的付费预算 |
| 超时、输出与 token 计量 | 每请求超时（含学校免费教师默认 360 秒的现行口径）、`max_output_tokens`、输入/输出 token 预算、provider usage 处理与缺 usage 标记、字节代理边界 | RR:D-05/G-01 未闭：provider usage 不回写 NodeRounds；需在报批中声明是粗字节/调用预算还是有界 token 方案，不得冒充精确 tokenizer 计量 |
| 费用与免费额度证据 | 预计调用数/上限、免费额度余量及来源证据、付费开关与最大付费预算（当前必须 0，除非用户另行逐项批准）、无隐藏付费 API | 不打印密钥/额度凭证；`network_enabled=false`/`paid_provider_enabled=false`/`max_paid_budget=0` 不改；付费 API 不得擅自启用 |
| 停止/暂停/恢复/降级规则 | 预算耗尽、限速、超时/未知响应、连续基础设施失败、权限撤销、证据缺失、无进展时的停止/隔离规则；重启恢复是否重试、预算继承、人工接管 | 未知发送/中断不得自动重发；`STOPPED_BUDGET`/`INTERRUPTED`/`UNKNOWN` 分开；不把基础设施故障写负训练样本；G-04/G-05/G-06/G-12 未闭前受阻路径暂停 |
| 记录、隔离与数据用途 | 原始请求/响应、调度/轨迹/导出存储位置与保留期、独立 Oracle/权限标记、模板/离线/真实来源标注、是否允许正式导出/训练及审批边界 | `training_eligible=false`、正式导出关闭；C2/C4/C5/C6/C7 离线记录不得升级为正式轨迹；正式数据消费须另行批准并走 A6/CA-07/08 |
| 审批回执与复验触发 | 批准回执编号/摘要、适用快照、执行前/后真实调用数、失败/UNKNOWN 原态、人工中止点、触发 D2/D4 复验的条件 | 未取得明确批准前不执行任何真实教师/网络调用；D1 本报告零真实调用 |

## 6. 验收、编号核对方法与红线记录

### 6.1 编号与计数核对（可复跑方法）

核对方法：用 Python 标准库读取本报告 Markdown 表格、`reports/data_factory/DESIGN_TRIAGE_MATRIX_20270101.md`、`reports/data_factory/TEST_AUDIT_SUMMARY_20261231.md` 及 B1–B4 的编号口径；只解析数据行，不把正文引用/附表提及混入分母；同时校验每张 Markdown 表列数一致。核对结果如下：

| 核对项 | 结果 |
|---|---|
| 123 分母来源 | Triage 设计问题表唯一编号 **123**（recursive_runtime 17、role_schema 16、l1 17、l2 19、l0 17、l3 22、node_export 15） |
| 本报告 123 逐项矩阵 | 表格行 **123**、唯一编号 **123**、缺失 **0**、越范围 **0**、重复 **0** |
| 123 状态分布 | 已定稿并实现 **55**、已定稿未实现 **36**、待用户-GPT 确认 **11**、实验验证待 D5 **7**、非问题（说明）**14**；合计 **123**，与 0.2 节和正文逐行一致 |
| A2–A6 交叉核对 | 98 定稿 = 55 + 36 + 7；11 待确认 = 本表 11；14 A1 工程细节 = 本表非问题 14；109 + 14 = 123 |
| 44 分母来源 | TEST_AUDIT 七单原始实列 45 个实现-不一致标识；按口径纳入 `L2-I10`，扣除观察项 `L3-I07`（原写 `I7`/`L3-I7`）后 **44** |
| 本报告 44 逐项矩阵 | 表格行 **44**、唯一编号 **44**、缺失 **0**、越范围 **0**、重复 **0**；观察项 `L3-I07` 单列且不混入 44 |
| 44 状态分布 | 已修复 **38**、非缺陷判定 **2**、阻塞转交 **2**、待确认 **2**；合计 **44**（另 `L3-I07` 为非缺陷观察项，原始 45 口径下非缺陷为 3） |
| B1–B4 原始计数还原 | 45 原始标识：38 修复 + 3 非缺陷 + 2 阻塞转交 + 2 待确认 = 45；扣除 `L3-I07` 后为 44 口径 |
| 待裁决表 | 12 行、12 个唯一项：11 条核心语义 + `P-01`（C2 根回执）；未替裁、未按推荐方案实现 |
| C 附表关键编号 | G-01..G-12 全部出现；13 项能力、26 个旧入口、FIM 正式未接通、正式准入/安装/发布/执行 0 与 C3 正文计数逐项对齐 |
| Markdown 结构 | 表格列数不一致（inconsistent tables）**0**；表格未终止行 **0** |

### 6.2 落盘分段与文件大小

本报告按“先骨架、后分段追加、每段核大小”落盘；累计字节记录如下（`wc -c` 实测）：

| 追加段 | 累计字节 |
|---|---:|
| 骨架（结论、口径、总分布） | 6,242 |
| 1.1 recursive_runtime 17 条 | 12,723 |
| 1.2 role_schema 16 条 | 18,873 |
| 1.3 l1_decomposer 17 条 | 24,994 |
| 1.4 l2_reasoner 19 条 | 31,564 |
| 1.5 l0_recovery 17 条 | 37,958 |
| 1.6 l3_composition 22 条 | 46,246 |
| 1.7 node_export 15 条 | 52,530 |
| 44 项对账与前 22 行 | 59,834 |
| 44 项其余 22 行、观察项与计数 | 67,063 |
| C3 13 能力与 G-01..G-12 | 76,882 |
| 正式能力/FIM/C4–C7 状态 | 81,911 |
| 12 项待裁决表 | 86,187 |
| D2/D3 前置 | 92,343 |
| D4/D5 前置与额度报批字段 | 102,358 |
| 证据缩写映射与局部措辞校正 | 103,611 |
| 本节追加前 | 103,611（468 行） |

### 6.3 工作区、冻结与零真实调用记录

- **基线/工作区：** HEAD=`63f8357`；开始时已有的 25 个已跟踪未提交修改和未跟踪收敛文件全部保留；D1 没有回退、暂存、提交或推送，也没有 `git add -A`。目标报告当前状态为 `?? reports/data_factory/D1_CLOSURE_MATRIX_20270101.md`，是 D1 唯一新增文件。
- **差异检查：** `git diff --check` 退出码 **0**；`git diff --name-only HEAD -- behavior_proto schemas configs data_factory/scorer.py data_factory/adapters/validator.py data_factory/common/schema.py` 输出行数 **0**（冻结路径相对 HEAD 无改动）。
- **源码/测试/配置：** D1 未修改 `data_factory/`、`tests/`、`configs/`、`docs/`、`behavior_proto/`、`schemas/`、`.env`、`runs/` 或历史报告；只读审查与临时 `/tmp` 脚本用于汇总核对，未把临时脚本纳入仓库。
- **对 BIR/BCS/Primitive/Validator/coverage 机制的改动：无。** 未改 BIR v0.2、BCS v0.1、Primitive v0.2、冻结校验器、认证/证据门槛、coverage 口径、排除表或准入决议；不批准任何 Primitive；`chain admitted=false`、M7 BLOCKED 不动。
- **零真实调用：** 真实教师 HTTP/模型调用 **0**、真实 AI Review **0**、真实 FIM 触发 **0**、真实新样本 **0**、真实 provider 执行 **0**、正式导出/正式训练 **0**；未读取或打印密钥/`.env`；`training_eligible=false`、`production_enabled=false`、`formal_export=false` 保持。
- **未冒充测试验收：** D1 未运行全量常模/-O、d1-d2 套件或独立冻结发布审计（本单只做汇总与静态/编号核对）；未使用已过期的 `reports/data_factory/semantic-kernel-v03/verify_release.py`；本报告不宣称全量双模通过、D1/D2 测试通过或任何核心 CA 已签收。

### 6.4 未验证范围与后续入口

1. **未签发任何 CA：** CA-01..CA-09 的独立复验未执行；CA-10 不在本轮。55 条“已定稿并实现”仅指题述设计规则在当前入口/证据层面的结案，不等于独立审查者已签发 CA，也不等于真实教师能力/正式生产/训练准入。
2. **未解决项保持原态：** 12 项待裁决（含 P-01）未获用户/GPT 明确批准；C3 G-01..G-12、FIM 正式未接通、正式准入/安装/发布/执行 0、f03 反证和 C2 深层根 UNKNOWN 均保留；不得用本报告抵消。
3. **D 阶段尚未执行：** D2 独立复验、D3 全量双模、D4 四路对账、D5 试生产与额度审批均只列输入/范围/前置；任何真实试生产调用须先取得用户明确批准并满足第 5.4 节，当前真实教师调用仍为 0。
4. **不确定事项写法：** 未取得原始执行/独立证据的事项记“未证实”；未批准事项不写成已批准；未实现/局部实现不写成完成；历史文件保留原样，本报告只新增本文件。


**最终落盘：** 109,632 bytes / 530 lines。


## 2027-01-01 裁决登记（修复单①）

原矩阵及原判定保留。本追加记录更新对应条目的裁决状态，独立复验归⑥。

| 裁决 | 裁决状态 | 实施归属 | 当前实现状态 |
|---|---|---|---|
| P-01 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ① | 部分 |
| RR:D-03 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| R-D03 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| L3-D14 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| L2-D18 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| L0-D05 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| L3-D06 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| L3-D07 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ②（组合门禁）、⑤（完整裁决） | 未实现 |
| R-D06 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ①（入口衔接）、⑤（完整裁决） | 部分 |
| L1-D03 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ①（入口衔接）、⑤（完整裁决） | 部分 |
| NE:D-01 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ④（篡改及隔离缺陷）、⑤（完整裁决） | 未实现 |
| NE:D-13 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |

[设计真源及裁决原文](../../docs/research/CORE02_ROLE_CONTRACT.md)。
