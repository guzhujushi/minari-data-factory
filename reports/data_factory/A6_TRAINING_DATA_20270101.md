# A6 · 训练数据规则定稿

2027-01-01 · 基线 `de5c4d7`，承接 A2–A5 工作区修订。

**结论。** sol 逐项复核 A1 的 13 条后修订两份设计真源。11 条定稿，2 条含核心语义待确认：`NE:D-01` 的隔离候选暴露继续暂停，`NE:D-13` 的正式评估切分例外与冲突组恢复从定稿降为待确认，确定性分组及隔离分配部分保留。A2–A6 合并待确认 11 条。全程维持 `training_eligible=false`、`production_enabled=false`、`formal_export=false`，CA-07/08/09/10 均未验证。

## 13 条逐条结案

「角色」指 [CORE02_ROLE_CONTRACT.md](../../docs/research/CORE02_ROLE_CONTRACT.md)，「职责」指 [SCHEMA_RESPONSIBILITY.md](../../docs/research/SCHEMA_RESPONSIBILITY.md)。机制标记按 A1 矩阵逐项抄录：`R` 为 Runtime 确定性机制，`C` 为 Schema 条件分支，`—` 为无该标记要求。

| 编号 | 决定摘要及受影响 CI/CA | 落点（文件＋章节） | 机制落实 | 状态 |
|---|---|---|---|---|
| NE:D-01 | 区分 `isolated_preview` 与 `formal_training` 两个 export scope；推荐隔离读回只经明确的预览候选入口，正式训练入口在 `training_eligible=false` 时 fail-closed，不再共用含糊的 `positive_rows`。CI-07/13，CA-07 | 角色「A6 训练数据与消费规则／隔离预览与正式训练 scope（NE:D-01，待确认）」；职责「A6 训练数据记录与导出 Schema／manifest、原子发布与消费者契约（NE:D-01、NE:D-08）」 | R+C（待批准）：Runtime 按权限、manifest 和行边界分支；方案 A 给出隔离、未来正式及拒绝的条件 Schema | 待确认 |
| NE:D-02 | 发布闭合标签枚举与作用域优先表；`quarantine` 最高，独立反证按本作用域生效，`UNKNOWN`、validator `UNKNOWN`、`NOT_RUN`/缺证、预算停止、基础设施中断及安全停止不作失败标签；根失败不传播到局部行。CI-07，CA-07 | 角色「标签决策表（NE:D-02）」；职责「标签、outcome 与校验分支（NE:D-02）」 | R+C：Runtime 按作用域、证据和生命周期派生标签；Schema 按 label 分支约束必填/禁用字段与布尔一致性 | 已定稿 |
| NE:D-03 | 行与 manifest 携带来源、题族、任务血缘、跨语言/变体和保留集依据；以无向可见血缘边求连通分量生成组键，同源跨运行/语言同组，缺证不得假作独立。CI-07/13，CA-07 | 角色「来源分组与切分（NE:D-03、NE:D-13）」；职责「分组依据与切分记录（NE:D-03、NE:D-13）」 | R：Runtime 机械建图、求连通分量、生成组键并校验 basis 完整性与冲突 | 已定稿 |
| NE:D-04 | 闭合角色/入口行，按接纳状态约束成功凭证，保留有证据的失败或历史排除；L1 自主分解训练继续隔离。CI-07，CA-07 | 职责「版本化角色监督行（NE:D-04）」；角色「A6 训练数据与消费规则」总则及「可见输入与监督边界（NE:D-12）」 | C：按 role/row_kind、来源与监督条件分支必填/禁用；参考验证器按同一 Schema 复核 | 已定稿 |
| NE:D-05 | 严格绑定同角色前驱与 cause；L3 分开核对前轮 L3 反证与最近合法 L2 修订验证，首次直入和无候选重领分别留入口凭证。CI-06/09，CA-04/07/08 | 角色「反馈链规则（NE:D-05）」；职责「反馈引用条件 Schema（NE:D-05）」 | R+C：Schema 按轮次/角色/change_kind 条件必填或禁用；Runtime 跨行核对前驱、作用域和类型 | 已定稿 |
| NE:D-07 | 统一 `row`/`exclusion` 记录与候选动作分母；每个候选动作恰有保留行或有据排除；`ok` 要求缺失/虚增/孤儿/串版/重复/未证实链接及额外 run 均为 0，CA-08 未解释孤儿可机械计算。CI-07/09，CA-08 | 角色「保留行、排除记录与四路对账（NE:D-07）」；职责「保留行、排除记录与分母对账 Schema（NE:D-07）」 | R：Runtime 按固定分母表配对并计算 `ok`；额外 run 与孤儿直接令 `ok=false` | 已定稿 |
| NE:D-08 | 规定记录 ID/包 ID 组成与唯一性、导出/发布/消费者三层重复拒绝、目标已存在不覆盖、临时目录完整校验后原子发布；`leak_check` 非 PASS 不发布可消费包。CI-09/13，CA-08，T8 | 角色「幂等、重复与原子发布（NE:D-08）」；职责「manifest、原子发布与消费者契约（NE:D-01、NE:D-08）」 | R：确定性 ID、去重、目标占用拒绝、临时目录校验及原子改名为默认机制 | 已定稿 |
| NE:D-09 | 建立显式入口→版本/指纹→解析器→行 Schema 注册表；RD09/EXP10 旧 schema、`minari.role/1`、`minari.role/2` 与导出 view 分层映射，不把旧 schema 等同 v2、不回填缺失字段；未知或同轨迹混合版本拒绝/隔离。CI-09/13，CA-07/08 | 角色「显式版本选择器（NE:D-09）」；职责「版本注册表与来源继承 Schema（NE:D-09、NE:D-10）」 | R：Runtime 按显式入口与版本选唯一解析器，未知/混合版本 fail-closed，不按数据形状猜测 | 已定稿 |
| NE:D-10 | 每个导出行承接 A4 的实际来源、许可/授权、污染、禁训与保留集信封并逐行门禁；boundary 三 false 仅是否定边界，不替代来源审核；隔离预览也先过发布/权限门禁。CI-07/13，CA-05/07 | 角色「来源继承与逐行消费门禁（NE:D-10）」；职责「版本注册表与来源继承 Schema（NE:D-09、NE:D-10）」 | R+C：Schema 按许可/权限/污染/禁训/保留集分支约束并禁用正监督字段；Runtime 逐行重核来源与门禁 | 已定稿 |
| NE:D-11 | L0 使用 request/step 专用映射：`round`/`attempt` 如实为空并写明原因，无法取得的字段不得补造；用真实 request/step/response 证据字段替代伪 `validator_refs`；Runtime 结果不冒充模型输出，只有实际 L0 模型动作可成监督行。CI-07，CA-07/08 | 角色「A6 训练数据与消费规则」总则；职责「L0 专用轮次与证据映射（NE:D-11）」 | R+C：Schema 对 L0 与 L1–L3 编译互斥字段/空值原因分支；Runtime 绑定真实请求、调用、步骤和响应 | 已定稿 |
| NE:D-12 | 目标行仅保存实际发送且当前获准发布的 system/visible/tools；历史按来源版本重放。system 和全部输入的损失权重为 0，当前监督段为空。CI-05/07/13，CA-05/07/08 | 角色「可见输入与监督边界（NE:D-12）」；职责「实际可见输入、输出与掩码（NE:D-12）」 | R+C：Runtime 记录原始请求快照与派生段；Schema 按 role 分支固化 input、output 与 `loss_policy`，system 恒掩码 | 已定稿 |
| NE:D-13 | 按完整分量、显式策略和粘性注册表确定性切分；历史冲突只登记建议归属并隔离；不足组仅作隔离对账。正式外部留出替代与冲突组恢复待批准。CI-07/13，CA-07/10 | 角色「来源分组与切分（NE:D-03、NE:D-13）」；职责「分组依据与切分记录（NE:D-03、NE:D-13）」 | R：Runtime 按证据与历史归属分派并记录冲突、历史用途与不足状态 | 部分定稿，正式例外待确认 |
| NE:D-15 | 只定范围归属：CA-07 正式消费交独立 Store 复核与授权消费者，CA-08 全量轨迹交独立 Store 四路对账，CA-09 独立变异交独立审查者，CA-10 训练效果交真实训练实验；本单不宣称通过。CI-07/13，CA-07/08/09/10 | 角色「范围归属与独立验收（NE:D-15）」；职责「A6 验收证据边界（NE:D-15）」 | —：仅归属和证据要求，不构成已验收声明 | 已定稿 |


## 待用户/GPT 确认清单

### A6 待确认（2 条）

**NE:D-01 · 隔离预览能否向参考消费者暴露正向候选，以及 `training_eligible=false` 时正式入口如何拒绝（CI-07/13，CA-07，T8；原问题见 A1 矩阵与 `TEST_AUDIT_node_export_20261231.md::D-01`）。** 原规则同时写有 CA-07“禁训……明确不可作正监督”“正式数据消费、隔离读回与训练效果分别验收”和隔离导出 `training_eligible=false`；现实现 `NodeTrainingConsumer.positive_examples()` 仍在所有行禁训时返回 32 条正向行，测试也锁定这一结果，且正式准入与隔离预览共用含糊的 `positive_rows` 名称。该问题决定信息隔离边界及训练资格门禁，不能由文档自行放行。

| 可选定法 | 影响与代价 |
|---|---|
| **A（推荐）** 新增独立的审查权限，隔离候选入口返回只读、`review_only=true` 且 `training_eligible=false` 的行；拟定正式入口返回 `FORMAL_TRAINING_NOT_ADMITTED` 且零行。 | 能逐行核对候选并验证拒绝；新增接口、manifest/记录分支、权限审计、拒绝回执与测试。暴露范围扩大到明示授权的参考审查者，须按当下发布许可和 A4 扫描逐行核对，验证候选不能流入训练入口；旧包和旧判定留存。 |
| **B** 禁训时消费者返回零候选，已授权审查者通过只读审计路径追踪原件和排除回执。 | 候选面更小，需改造现有 `positive_examples()` 读回和对应测试；需要受控审查端逐行回执来覆盖 CA-07 隔离读回，T8 仍复核重跑去重。既有 32 条候选的读回仅保留为旧版开发证据。 |

批准范围限候选暴露权限、scope 字段和消费者契约。受影响的旧包、测试及调用方需列清单；现阶段沿用获准隔离审计与正式禁训。获批后记录原话、日期、范围及版本，由独立审查者以禁训、无授权、撤销、扫描 FAIL/NOT_RUN、重复与篡改包，以及授权隔离读回的配对反例复验。A/B 均不授予正式训练或导出许可，不改变模板、来源、保留集限制。

**NE:D-13 · 正式评估切分例外与旧冲突组恢复（CI-07/13，CA-07/10）。** CA-07 原文为“同一来源或题族跨运行和语言归同一切分组”，CA-10 要求“固定任务族/权限/评价”。ds 草稿允许“另有批准的独立留出集”替代非空 validation/test，同时要求跨 split 合并一律取最严格级别。后者可能把已训练的家族转作评估，前者需要决定正式评估的独立集合与分母。两者在同一正式隔离门禁联审，作为一个 A1 编号；保留组分配和冲突审计规则，例外暂停。

| 可选定法 | 影响与证据要求 |
|---|---|
| **A（推荐）** 保持本数据集独立非空 validation/test；跨 split 受影响分量隔离，允许经独立审查的新版本恢复未污染用途。 | 评估口径直接且可重放；小数据集可能等待新增独立组，已有组合的汇总结果须标记涉及冲突血缘的范围。 |
| **B** 允许独立审查者预注册外部留出集并明示替代的 validation/test 职责；可在新数据版本为冲突组重定用途。 | 须证明跨库来源/题族去重、组数与分母充分、历史训练及调参用途完整可查；历史已用于训练或用途缺证的组不得转作独立评估。旧包留存，受影响模型与报告另做可追溯复验。 |

批准范围仅及正式评估集的替代、冲突分量恢复条件、对应数据集和模型版本。批准前禁止以外部集合代替本数据集门禁，禁止把冲突组计入正式消费或评估。完成独立 Store 复核，包括跨语言迟发现血缘、已训练组接入评估组、历史用途缺证、外部留出重叠和合法独立对照，才可按原 CI/CA 恢复获批范围；CA-10 效果仍需独立训练实验。

### 与 A2–A5 待确认清单的合并去重

沿用 [A5 报告](A5_DECOMPOSITION_REVISION_20270101.md)「A2–A5 待确认总汇总」的 9 项，原编号、核心规则与批准范围全部保留，不在本单重开或改写：

- A2（3）：`RR:D-03`、`R-D03`、`L3-D14`；
- A3（4）：`L2-D18`、`L0-D05`、`L3-D06`、`L3-D07`；
- A4（1）：`R-D06`；
- A5（1）：`L1-D03`。

A6 的 `NE:D-01` 涉及信息暴露与训练资格，`NE:D-13` 涉及正式评估独立性与历史用途；两项的批准范围彼此不同，也不覆盖 A2–A5 的任何待确认范围。**A2–A6 合并去重后共 11 项**（原 9 项、NE:D-01 和 NE:D-13）。

## A 阶段收尾对账

以 [A1 分诊矩阵](DESIGN_TRIAGE_MATRIX_20270101.md)「归属 × 优先级」表为准，123 条设计问题的归属与 A2–A6 处理结果如下：

| 归属 | A1 条数 | 已定稿 | 待确认 | 本阶段状态 |
|---|---:|---:|---:|---|
| A2 接口 Schema | 23 | 20 | 3 | 已结案，3 项转后续确认 |
| A3 状态语义 | 33 | 29 | 4 | 已结案，4 项转后续确认 |
| A4 证据权限 | 33 | 32 | 1 | 已结案，1 项转后续确认 |
| A5 分解修订 | 7 | 6 | 1 | 已结案，1 项转后续确认 |
| A6 训练数据 | 13 | 11 | 2 | 2 项涉及核心语义，待用户明确批准 |
| A2–A6 小计 | **109** | **98** | **11** | **A 阶段设计队列已处理 109 条** |
| 工程细节直接定 | 14 | — | — | 未纳入 A2–A6；含 `NE:D-14` 等，留 B1/B4 工程登记 |
| 合计 | **123** | — | — | **109 已处理，14 条工程细节剩余** |

- A2–A6 已处理 **109/123**，剩余 **14** 条属“工程细节直接定”（A1 归属，不由 A2–A6 伪造定稿，也不转为用户核心语义待确认）；`NE:D-14` 明确不在本单处理，只引用边界。
- A6 自身 13 条中：已定稿 **11** 条、含待确认 **2** 条。机制按 A1：`R` 5 条（`NE:D-03/07/08/09/13`）、`C` 1 条（`NE:D-04`）、`R+C` 6 条（`NE:D-01/02/05/10/11/12`）、`—` 1 条（`NE:D-15`）。
- 范围边界：`NE:D-06` 属 A4 扫描门禁、`NE:D-14` 属工程细节，均未在本单重定；本单不宣称 CA-07/08/09/10 已验证，不开始正式训练导出。

## 逐项证据与 B 阶段登记

以下均按基线 `de5c4d7` 的文件、符号与短原文定位，供 B1（Runtime/接口与 Schema）与 B4（导出/消费/训练隔离）修复；NE:D-01 及 NE:D-13 的正式例外待确认，批准前只登记相应范围。证据索引为 [导出审计 §6](TEST_AUDIT_node_export_20261231.md)、[A1 矩阵](DESIGN_TRIAGE_MATRIX_20270101.md) 及 [A4/A5 边界](A5_DECOMPOSITION_REVISION_20270101.md)。当前实现仍保持 `training_eligible=false`，下列差异不是已修复声明。

| 编号 | 基线证据（文件/符号/原文） | 与 A6 定稿的差异 | B 阶段修复/登记 |
|---|---|---|---|
| NE:D-01 | `data_factory/node_export.py::BOUNDARY` 固定三 false；manifest 原文 `"formal_admission": "not_performed"`；`NodeTrainingConsumer.positive_examples` 原文 `rows = list(self.consumption["positive_rows"])`；`tests/test_node_export.py::test_08_reference_consumer_excludes_non_positive_and_invalid_rows` 以 `positive_ids = {row["export_id"] for row in self.consumer.positive_examples()}` 锁定消费。 | 隔离导出中全行 `training_eligible=false`，却共用 `positive_rows` 输出正向候选；没有 `export_scope`/独立预览与正式入口，现有共用接口不能表达禁训下的正式拒绝。 | **待确认，仅登记。** B4 定位 `export_node_views`、`consume_rows`、`NodeTrainingConsumer.positive_examples` 及 `test_08_reference_consumer_excludes_non_positive_and_invalid_rows`。按最终批准范围实施 A 的权限、分支和拒绝回执，或 B 的候选阻断及受控读回；保留旧包与判定。 |
| NE:D-02 | `node_export.py::ROW_LABELS` 只有 `positive_candidate/negative_task_failure/negative_local_failure/diagnostic_gap/quarantine`；`_finalize_row` 原文 `elif task_outcome != "PASS": label, positive = "negative_task_failure", False`，随后 `elif verdict != "PASS": label, positive = "negative_local_failure", False`。 | 缺 `unknown/unverified/stopped_budget/stopped_no_progress/stopped/interrupted`；任意非 PASS 任务/验证被归为失败，违反 A3 与 NE:D-02 决策表；根失败还会传播到局部行。 | B4/B2：替换 `_finalize_row` 为按本行作用域和证据优先级的闭合分类；从 `task_outcome` 审计字段与 validator `UNKNOWN/NOT_RUN` 解耦；补标签/优先级/根失败不传播反例，保留旧行原判定。 |
| NE:D-03 | `node_export.py::group_id_for` 原文 `return "rd10-group:" + digest(["rd10-root-group-0.1", root_task_id])`；`group_plan` 原文 `if entry["root_task_id"] != root or entry["split"] != row["group_split"]: raise ValueError("same group has conflicting root or split")`。 | 组键只取 root；行/清单无来源、题族、跨语言血缘和 basis；`group_plan` 反而不允许同组多 root，不能表达同源跨 run/语言同组。 | B4：按 NE:D-03 实现无向血缘图/连通分量与 `group_basis`，行和 manifest 写入 anchors/edges/完整性，`group_plan` 支持多 root 同分量并存冲突审计；补同源跨 root、跨语言、缺证/冲突反例。 |
| NE:D-04 | `node_export.py::_REQUIRED_ROW_FIELDS` 仅通用行字段；`validate_node_row` 对输入只查 `if not isinstance(row.get("input"), dict) or not row.get("input"): errors.append("missing_input")`，不校验 role/row_kind 分支、监督条件或 `origin_class`。 | 现实现 `rd10-node-view-0.1` 被当作行 Schema 来源；无法判定 L0–L3 各角色必填、条件空值、固定模板/脚本隔离和参考验证职责。 | B1/B4：以职责表「版本化角色监督行」为设计真源实现闭合 A6 行 Schema 与参考验证器（版本字面量由 NE:D-14 决定），`role_schema`/`node_export` 对齐；提供跨实现合规夹具而非只断言现字段。 |
| NE:D-05 | `node_export.py::validate_node_row` 仅写 `elif round_no > 1 and not row.get("feedback_ref"): errors.append("multi_round_missing_feedback_ref")`，不禁止 L2 round 1 带反馈；`consume_rows` 对 L3 原文 `l2_validators = [ref for item in by_l2_node.get(key, []) for ref in (item.get("validator_refs") or [])]`，接受该节点任意更早 L2 validator。 | 首轮反馈未禁用；L3 未绑定严格前驱/最近受理 L2 轮；`change_kind` 与引用类型未在 Schema/消费侧统一核对。 | B1/B4：在 `_feedback_evidence`、`_l2_rows`、`_l3_rows`、`validate_node_row` 与 `consume_rows` 绑定真实前轮、已变更输入及 L3 最新获准 L2 修订；加入跳轮、跨 run/节点、旧 L2 validator 和前 L3 反证与新 L2 PASS 混用的反例。 |
| NE:D-07 | `node_export.py::store_denominators` 统计 `l1_decomp_feedback`、`l3_comp_flows`、`l0_rec_steps`，但 `reconcile_with_store` 的 `pairs` 未配对这三类；其返回 `"extra_run_ids_in_export": sorted(set(exported) - set(denominators))` 未参与 `ok`；无统一 exclusion 记录。 | 额外 run 不改 `ok`；步骤/反馈/flow 无逐项归处，无法机械给出 CA-08 `unexplained_orphans=0`；保留行与排除两套形状不一致。 | B4/B2：在 `store_denominators`、`reconcile_with_store` 与 `export_recursive_diagnostics` 统一主动作各表分母和排除回执；把额外 run 纳入失败，记录孤儿/缺失/虚增/串版/重复，消费回执与独立 Store 逐 ID 对账。 |
| NE:D-08 | `node_export.py::export_node_views` 先执行 `(directory / "nodes.jsonl").write_text(nodes_text, encoding="utf-8")`，之后才扫描并写 manifest；`consume_rows` 对通过局部验证的行直接 `positive.append(...)`；`NodeTrainingConsumer.positive_examples` 不检查 `validation["ok"]`；`export_id_for` 未含来源 Store/候选维度。 | 重复行仍在 positives；先写行/后 manifest、非原子目录、`leak_check=FAIL`/`NOT_RUN` 仍落盘；目标目录存在时没有统一拒绝与稳定 bundle ID，重放可重复计数。 | B4/B2：在 `export_id_for`、`export_node_views`、`export_recursive_diagnostics` 及 `NodeTrainingConsumer._validate` 实施确定性记录/包 ID、同文件系统原子无覆盖及三层拒绝；覆盖目标竞争、跨包行/排除冲突和扫描失败。具体候选 API 继续受 NE:D-01 约束。 |
| NE:D-09 | `data_factory/role_schema.py::VERSION = "minari.role/1"` 是单一常量，无版本注册表；`node_export.py::export_recursive_diagnostics` 只记 `"adapter": raw["schema"]`，随后仍写 `schema_version=SCHEMA_VERSION`，未比对兼容版本；`rd09_trial.L1_SCHEMA/L2_RESPONSE_SCHEMA/L3_RESPONSE_SCHEMA` 被 `expansion_trial` 复用。 | 未知版本（如 `minari.role/other`）可被标成当前行；RD09/EXP10 旧 schema、`minari.role/1`、`minari.role/2` 和导出 view 没有显式注册与拒绝/隔离策略。 | B1/B4：建立角色入口→版本/指纹→解析器→行 Schema 注册表与适配器，`role_schema`/`node_export` 显式路由；未知/混合版本 fail-closed，不回填缺失字段；补 RD09/EXP10、v1/v2、未知/混合版本测试向量。 |
| NE:D-10 | `node_export.py::_REQUIRED_ROW_FIELDS` 只有 `source_store` 等通用字段；`BOUNDARY` 仅 `training_eligible/production_enabled/formal_export`；`NodeTrainingConsumer._validate` 不检查 `source_refs`、许可/权限、污染、禁训或保留集。 | 导出行无逐来源继承信封，消费者无法按 A4 许可/权限/污染/禁训门禁过滤；三 false 容易被误当成来源审核。 | B3/B4：`_StoreReader` 与四个角色行构造函数接入 A4 真信封；`validate_node_row` 编译核验/拒绝分支，`NodeTrainingConsumer._validate`、`consume_rows` 逐行重核；测试缺批准、受限载荷最小排除、冲突、污染、禁训、H1–H20 与固定模板。候选入口仅登记。 |
| NE:D-11 | `node_export.py::_l0_rows` 写 `"round": None, "attempt": None`、`validator_refs = ["l0_rec_steps:" + str(step["step_id"]) for step in steps]`，并把 Runtime 响应写入 `output`；`export_recursive_diagnostics` 在无轮次时写 `round_no = round_item["round"] if round_item else attempts[count_key]` 与 `attempt = round_item["attempt"] if round_item else attempts[count_key]`。 | L0 无专用条件空值原因；步骤定位被塞入 `validator_refs` 冒充 validator；诊断导出用计数器合成 round/attempt；Runtime fact 回复与模型动作混淆。 | B4/B2：按 NE:D-11 实现 L0 request/action/step 专用映射，`round/attempt=null` 配 `null_reasons`、真实 `l0` 证据字段和 `l0_recovery_trace`；删除伪 validator refs/合成 round；无模型动作只出排除。同步 `_l0_rows`、诊断导出和 `validate_node_row`。 |
| NE:D-12 | `node_export.py::_l1_rows/_l2_rows/_l3_rows` 使用 `"input": {"system": system, "visible": visible}`；`_l0_rows` 使用 `"input": {"request": request_input, "steps": step_payloads}`；`export_recursive_diagnostics` 使用 `"input": request`；行无 `loss_policy`；`training_consumption._prompt_messages` 要求 `row.get("prompt")`，与节点导出形状不同。 | 各层 input 形状不统一，`audit` 未与模型可见内容分离，未声明 system 掩码及监督目标范围；训练消费器不能从一份规范重建。 | B1/B4：`_l1_rows/_l2_rows/_l3_rows/_l0_rows/export_recursive_diagnostics` 以原请求、响应及权限快照构造行；`validate_node_row` 核对字段和空监督段。只登记 `training_consumption._prompt_messages` 的现有形状差异，正式训练适配须另行批准。 |
| NE:D-13 | `node_export.py::split_for_group` 原文 `selector = int(digest(["rd10-split-0.1", group_id])[:8], 16) % 10`，`selector == 0` 为 test、`1` 为 validation、其余 train；`group_plan` 遇不同 split 直接 `raise ValueError("same group has conflicting root or split")`。 | 切分是未声明 10 桶魔法数，无比例/最少样本/稳定种子/注册表；冲突不合并或审计；全落 train 是否合格未定义。 | B4：在 `split_for_group`、`group_plan` 和 `export_node_views` 写入确定性分配、粘性组注册及 `split_policy.status`；测试已锁定评估组、追加同源导致组键变化、跨 split 冲突与样本不足。外部留出替代和冲突组恢复只登记，批准前阻断。 |
| NE:D-15 | `tests/test_node_export.py` 的 22 项测试主要使用固定 RD10 46 行与合成局部夹具；`TEST_AUDIT_node_export_20261231.md::D-15` 原文记“当前 `node_export` 单测只验证固定 RD10 46 行与合成局部夹具，不能证明任意真实轨迹的 0 孤儿、跨语言题族归组或学生训练增益”。 | 本单没有正式 CA-07 消费、CA-08 任意轨迹全量对账、CA-09 独立变异或 CA-10 训练实验证据；若把固定夹具绿色写成核心验收通过即越权。 | **不登记代码修复；保留独立验收归属。** B 阶段之后由独立 Store 复核者执行 CA-07 正式消费/CA-08 全量对账，独立审查者执行 CA-09 变异，真实训练实验执行 CA-10；本单与 B 修复测试均不替代。 |

## 改动清单

- 修改 `docs/research/CORE02_ROLE_CONTRACT.md`：保留 A2–A5 既有内容，在文末新增「A6 训练数据与消费规则」及 10 个子节，覆盖 scope、标签、分组/切分、反馈、对账、幂等发布、版本选择、来源继承、可见输入/掩码和 CA 验收归属。
- 修改 `docs/research/SCHEMA_RESPONSIBILITY.md`：保留 A2–A5 既有内容（含 A4/A5 未提交修订），在文末新增「A6 训练数据记录与导出 Schema」及 10 个子节，给出闭合行 Schema、角色必填、标签分支、input/output/掩码、group/split、反馈、L0、row/exclusion、manifest/消费者、版本注册表/来源继承和验收边界。
- 新增 `reports/data_factory/A6_TRAINING_DATA_20270101.md`：本报告，含 13 条结案、待确认清单、A 阶段收尾对账、逐项证据/B 阶段登记、改动与自检。
- 未改代码、测试、配置、`.env`、`runs/`、冻结协议或其它报告；未暂存、提交、推送。工作区原有的 A2–A5 未提交设计修订/报告与其它未跟踪文件保持原样（其中 `runs/` 未触碰，`.env` 未读取）。

## 对 BIR/BCS 机制的改动

无。BIR v0.2、BCS v0.1、Primitive v0.2、Validator、冻结验收/coverage 口径和安装准入规则均未改动，也未批准任何 Primitive。A6 只定义训练导出的记录、标签、分组、来源继承和消费/对账语义；`training_eligible=false`、`production_enabled=false`、正式生产/导出关闭和零真实教师调用保持不变。

## 测试与验收自检

本单无代码或测试改动，按工单红线未运行全量套件、-O 套件、D1/D2 或真实教师调用；只做文档/编号自洽检查。检查范围与结果如下：

- 编号覆盖：A1 归属 A6 的 13 个唯一编号（`NE:D-01/02/03/04/05/07/08/09/10/11/12/13/15`）在结案表和 B 登记表中各出现一次，缺漏 0、重复 0、越范围 0；`NE:D-06`（A4）与 `NE:D-14`（工程细节）仅作边界引用，不纳入本单结案。
- 机制对账：按 A1 矩阵，A6 为 R 5 条（`NE:D-03/07/08/09/13`）、C 1 条（`NE:D-04`）、R+C 6 条（`NE:D-01/02/05/10/11/12`）、— 1 条（`NE:D-15`），与报告结案表和设计真源章节逐项一致。
- 状态对账：A6 13 条中 11 条定稿，NE:D-01 和 NE:D-13 含待确认范围；合并 A2–A5 的 9 条后共 11 条；A2–A6 已处理 109 条（98 定稿 + 11 含待确认），余 14 条工程细节。
- 章节/引用检查：报告所列两份真源的 10 个 A6 子节标题均存在；两份真源保留原有 A2–A5 文本，修订限于 A6 章节；关键术语（`training_eligible=false`、`isolated_preview`、`formal_training`、`positive_candidate`、`quarantine`、`feedback_ref`、`group_basis`、`export_id`、`L0` 空值原因、`system` 不进损失掩码）在角色契约和职责表中一致。
- 红线检查：未读取密钥或 `.env`，未修改 `runs/`，未使用 `git add -A`，未暂存/提交/推送；未宣称 CA-07/08/09/10、正式训练/导出或任何 Primitive/冻结验收已通过。

## 独立验收与未验证范围

本次仅完成设计文档与编号自洽检查。CA-07 的正式数据消费/逐行独立复放、CA-08 的任意真实轨迹全量四路对账、CA-09 的独立变异与阈值复核、CA-10 的真实训练效果均**未验证**；当前隔离导出/参考消费与固定夹具测试只算开发证据，不替代独立 Store 复核或真实训练实验。`NE:D-01` 未获批准前仅登记、不实现正式/预览入口变更；NE:D-13 正式例外同样只登记。其余 B 阶段修复须在独立审查者固定变异与测试向量之后实施，再按原 CI/CA 和准入门禁独立复验。全部 `training_eligible=false`、正式生产/正式导出关闭、冻结 BIR/BCS/Primitive/Validator/coverage 口径不变。

## 完成报告

- 13 条中 **11 条定稿**，**2 条含待确认范围**（NE:D-01、NE:D-13）。
- A6 待确认 **2 条**；A2–A6 合并去重共 **11 条**。
- 改动文件清单（仅以下 3 份，均未提交）：
  - `docs/research/CORE02_ROLE_CONTRACT.md`
  - `docs/research/SCHEMA_RESPONSIBILITY.md`
  - `reports/data_factory/A6_TRAINING_DATA_20270101.md`
- 编号覆盖自检：`NE:D-01/02/03/04/05/07/08/09/10/11/12/13/15` 共 **13/13** 齐全，结案表与 B 登记均无缺失、无重复、无越范围；未包含 `NE:D-06`/`NE:D-14`。

## sol 审查修订

**结论。** 修订后，11 条设计规则通过文档审查，另有 2 条含核心语义待确认。NE:D-01 维持待确认，NE:D-13 的正式例外从定稿降为待确认。A2–A6 合并去重 **11 条**。本结论仅适用于文档。CA-07 的正式消费及独立隔离读回、CA-08 的全量四路对账、CA-09 的独立变异和 CA-10 的真实训练效果均未验证。

| A1 编号 | 审查证据与本次修订 |
|---|---|
| NE:D-01 | `CORE_ACCEPTANCE.md::CA-07` 要求“正式数据消费、隔离读回与训练效果分别验收”。真源将 scope、候选 API 与拒绝响应的 R+C 分支全部标为待确认；报告列出 A/B 对授权、旧包、回执及 T8 的影响。既有 32 行只作历史证据。 |
| NE:D-02 | 角色契约 A3「Runtime 生命周期与结算」规定“先核对在途与授权撤销”。标签表改用已受理结算原因，保留同作用域独立结论、A3 原状态与旧映射，统一未验证/缺口优先级，并把未裁决的证据冲突归隔离。 |
| NE:D-03 | `CORE_ACCEPTANCE.md::CA-07` 要求“同一来源或题族跨运行和语言归同一切分组”；`node_export.py::group_id_for` 只摘要 `root_task_id`。补齐血缘不完整的保守分组、原因和隔离，新增组键仍按可信锚点查注册表，因此同源追加不用重新抽签。 |
| NE:D-04 | `node_export.py::validate_node_row` 只对输入判“非空 dict”；职责表 A5「结构入口与条件 Schema」规定“拒绝回执含原因”。拆分目标行的角色/动作及接纳条件，分开角色证据资格、训练资格和掩码。固定模板和脚本隔离，L1 分解及修订监督不进入正式自主分解训练集。 |
| NE:D-05 | 职责表 A3 后轮分支要求“前轮反证、真实 L2 修订后的已验证行为与新获准工单”。纠正把最近 L2 validator 当成 L3 前轮反证的写法，补首轮、真正后轮、无候选重领、首次合法直入及反例，分别核对前驱、变更和授权。 |
| NE:D-07 | `CORE_ACCEPTANCE.md`「四路对账」要求“对每个候选动作计算应出行、隔离行或无资格理由”。统一排除记录的缺失身份原因和载荷禁用规则，逐表保留 L0 step、L1 feedback、L3 flow 的归属；额外 run 单独令 `ok=false`，补逐记录消费回执。 |
| NE:D-08 | `CORE_ACCEPTANCE.md::T8` 要求“回放幂等且无重复导出”。包 ID 纳入记录内容摘要，避免相同记录 ID 掩盖不同载荷；同文件系统原子无覆盖发布，跨包按动作与记录身份拒重。完整性校验前不产候选，具体消费 API 仍待 NE:D-01。 |
| NE:D-09 | 职责表 A5「结构入口与条件 Schema」明确“目标模型 wire 统一为 `minari.role/2`”。区分旧 RD09/EXP10 指纹、v1、A2/A5 的 v2 与独立导出版本，补已知、未知、混合和分 run 的测试向量。 |
| NE:D-10 | 职责表 A4「来源信封与消费门禁」规定拒绝分支“禁用可消费证书”。复用 A4 许可/授权依赖条件，将无权发布的行转为获准的最小排除回执或阻断；去掉会预先赋予候选权限的字段。三项 false 继续只是边界。 |
| NE:D-11 | `node_export.py::_l0_rows` 把 `l0_rec_steps:` 放入 validator refs。保留真实步骤证据，按 L0 请求/动作记录条件空值及响应/唤醒的成对引用；纯 Runtime 答复走排除，不生成模型标签或合成轮次。 |
| NE:D-12 | `CORE_ACCEPTANCE.md::CA-05` 要求“逐调用以可见快照对照独立权限矩阵”。按 A2/A5 入口和 A4 发布授权复核历史可见内容，原件无法核验或发布时给有据排除。system 与输出 Schema 损失权重为 0，当前有效监督段为空。 |
| NE:D-13 | `CORE_ACCEPTANCE.md::CA-07/CA-10` 要求同源切分隔离及“固定任务族/权限/评价”。补组键变更的粘性、排序、配额和不足状态；跨 split 合并只记录建议归属，历史用途参与独立复核。外部留出替代和冲突组恢复正式用途降为待确认。 |
| NE:D-15 | `CORE_ACCEPTANCE.md`「必拒反例与审查职责」规定“实现者自写测试只计开发证据”。隔离、正式消费、全量轨迹、独立变异和真实训练分别留证。15 题固定模板轨迹仅隔离对照；固定拓扑、固定状态流、整题 PASS 不计自主或状态驱动证据。 |

复核了 A5 总汇总里的九项，RR:D-03、R-D03、L3-D14、L2-D18、L0-D05、L3-D06、L3-D07、R-D06、L1-D03 均保持原审批范围。A1 的 NE:D-06 仍由 A4 管扫描，NE:D-14 仍留工程登记。A1 归属 A6 的 13 项均在结案及 B 登记中逐项出现，机制计数为 R 5、C 1、R+C 6、无标记 1。待确认分支只登记。B 阶段按表中实际函数和入口推进，涉及训练适配须另行批准。

本次只做文档自洽、编号/待确认状态、A2–A5 正文比对及 Git 差异检查。零真实教师调用，未跑测试套件，未暂存、提交或推送。三项否定边界和冻结验收标准维持原样。

**改动文件清单**

- `docs/research/CORE02_ROLE_CONTRACT.md`
- `docs/research/SCHEMA_RESPONSIBILITY.md`
- `reports/data_factory/A6_TRAINING_DATA_20270101.md`
