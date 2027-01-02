# D4 四路对账报告（设计 / 实现 / 测试 / 报告）

2027-01-02 · D4 对账执行者（DeepSeek）· 基线 `3bc5a75` + 工作树未提交改动（修复单①–⑤、CORE07A、CORE07B、CORE09C）
只读对账；不修改实现代码、既有测试与既有报告；不暂存、不提交、不推送；未跑全量测试，只读既有日志与定向只读探针；不读密钥、不调用真实教师、不切代理节点。

## 1. 结论摘要

**总判定：四路未完全一致，D4 不通过；在 D4 不一致项收口前不得把当前状态写成「已全闭合」或直接作为 D5 放行依据。** 本轮只读对账基线为 `3bc5a75ca22ed33306d56786b705cdb2b527d488` + 工作树未提交改动（修复单①–⑤、A/B/C）；未修改实现或既有测试，未跑全量测试。

- **可确认的正面结论（限定在离线受守卫/独立复验范围）：** `CORE10_REVALIDATION_20270102.md:9-30` 所列 CA-01..CA-09 全部通过；CORE10 原始工件 `checks.json` 记录 42/42 场景、62 任务、213 次调用、CA-08 0 误差、13/13 变异判红；`CORE08-D01..D04` 均有缺陷→修复→独立探针→测试链；`training_eligible=false`、`production_enabled=false`、`formal_export=false` 在导出包/清单/受守卫角色包中 fail-closed；冻结路径 `git diff --exit-code` 为 0；CORE10 及全部既有 `recursive_tasks` 归档均位于 fix5/core* 离线证据目录，未发现真实教师归档。
- **不能确认的四路一致：** 现行全量双模日志是常模 `2282 tests, 14F/8E/1skip`、`-O 2282 tests, 15F/7E/1skip`（`runs/core10-fulldual-20270102/normal.log:259-261`、`optimized.log:262-264`），两模同一批 **22 条失败记录**（含 subtest）；CORE10 只对其中 2 条既有失败做了定向登记，其余 20 条未纳入其报告结论。
- **22 条失败的初步分类：** 环境问题 **3**（`/tmp/mi-pilot` 未克隆）；旧断言过时 **6**（反馈形状/缺证状态）；真实集成缺陷 **11**（`rd09_trial`/`expansion_trial` 仍把原始义务传成裸字符串，触发 L3-D14 精确 ID 门禁）；设计未实现/旧夹具冲突 **2**（原子节点回转须授权撤回，暴露 L1-D03 未接入旧路径/夹具）。明细见第 4 节。
- **报告链缺口：** FIX3 声称已修 F-D2-07，但 CORE06/CORE08/CORE10 没有复现「消费者无上游原始来源许可、只消费已发布依赖」的负例；FIX5 声称 G-02/G-03/G-06/G-07/G-08/G-09/G-10/G-11 已实现，但独立复验未覆盖相应机制，且 G-07/G-09/G-11 在 `tests/` 无专门测试。OR 工程质量评分辅助 `implemented=false`，只能记未覆盖。
- **状态文档滞后：** `CORE_INVARIANTS.md:34-44`、`CORE_ACCEPTANCE.md:65-75`、`CORE02_ROLE_CONTRACT.md:371-382`、`SCHEMA_RESPONSIBILITY.md:617-628`、`docs/decisions.md:93-104` 仍把多项写成「未实现/部分」，与后续修复单和 CORE10 离线结论不一致；D1 的 123 条原计数 55/36/11/7/14、44 项原计数 38/2/2/2 也已不反映当前工作树，更新计数见第 5 节。
- **D5：** 存在 13 项建议标为阻断 D5 的未收口项（见第 3、7 节）；本报告不报批任何额度数字，也不承诺 D5 可由本单放行。

## 2. 四路逐项对账表

| 对账项 | 设计真源（文件:行） | 实现 / 代码证据 | 测试 / 独立探针证据 | 报告结论对照 | 判定 |
|---|---|---|---|---|---|
| P-01 根回执与版本 | `CORE_INVARIANTS.md:33`、`CORE02_ROLE_CONTRACT.md:371` | `root_verification.py:10-169` 按当前图/原义务/依赖/证据闭包重算；`recursive_runtime.py:1203-1292` 由当前证据重签并在 `step` 复核；`node_graph.py:519-548` 精确失效 | `test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected` 已不在全量失败集；CORE10 CA-03/04/06/08 与 `t6_contract_revision` | FIX1/CORE06 写「部分」；CORE10 离线通过 | **离线核心一致；文档状态滞后；已有子节点 retain/replace/remove 仍拒绝** |
| RR:D-03 initial_facts | `CORE02_ROLE_CONTRACT.md:66-68`、`CORE_INVARIANTS.md:34` | `recursive_production.py:383-425` 每次 L2 投影重建版本绑定；`l2_reasoner.py:693-746` 校验 task/node/revision/version/digest/source_refs/授权源/冲突 | `test_l2_reasoner.py:1328-1432`、`test_recursive_production.py:616-670`；CORE10 `t5_fact_recovery`、`d01_gates` | CORE07A:9 声明 D01 关闭；CORE08:192-196 与 CORE10:76 仅离线范围确认 | **部分：版本绑定已实现；同键 ask 先复用/GAP_NOT_NEEDED 未实现（见 D4-02）** |
| R-D03 继承依赖 | `CORE02_ROLE_CONTRACT.md:26-30`、`CORE_INVARIANTS.md:35` | `role_schema.py:166-236` 拒绝歧义并要求显式 `duty/purpose`，零覆盖拒绝；单边仍只写一个 `obligation_id` | CORE10 `rulings_checks.R-D03`（歧义/零覆盖/显式映射）；无复杂多层/同依赖多义务运行测试 | FIX5:53、CORE06:152、CORE08:214 均写有限/组件级 | **部分（组件级落点）** |
| L3-D14 原始义务 ID | `SCHEMA_RESPONSIBILITY.md:134-148`、`CORE_INVARIANTS.md:36` | `root_verification.py:37-57,110-167`；`l3_composition.py:561-588` 接受对象/字符串但字符串无 ID；`:1901-1937` 只按非空 ID 精确匹配 | CORE10 `rulings_checks` 组件通过；但 `expansion_trial.py:3872`、`rd09_trial.py:4215` 仍传 `(spec.root_requirement,)`，导致全量 11 条 FAIL | FIX5:54 声称实现，未报告旧 runner 断裂 | **部分/集成不一致（见 D4-01）** |
| L2-D18 / OR 多有效选择 | `CORE_INVARIANTS.md:37`、`CORE02_ROLE_CONTRACT.md:219` | 新增 `or_selection.py:22-348`；`node_graph.py:413-444`、`recursive_runtime.py:885-966` 接入；`or_selection.py:31-34` 明确 quality assist 未实现 | CORE10 `d02_or_unique`、`or_strategy_uncovered`、注入 L1/L2、资源策略、非法决策；`test_recursive_production.py:1008-1230` 等 | CORE09C:24-32/68-95 与 CORE10:29/143-150 一致说明策略边界 | **部分：受守卫路径符合；基础 runtime 仍首项回退，评分辅助未覆盖（D4-05/D4-07）** |
| L0-D05 错版重绑定 | `CORE_INVARIANTS.md:38`、`SCHEMA_RESPONSIBILITY.md:280-282` | `recursive_production.py:1105-1125` 逐步核对图/契约/依赖/问题一致性；`:1127-1194` 权限复查后 `rebind_ref` | CORE10 `l0d05_rebind_allowed`、`l0d05_rebind_affected_rejected`；`tests/` 无 `rebind_from` 专门单测 | FIX3:14/49 与 CORE08:217、CORE10:75 对齐 | **离线实现一致；仓内单测缺项** |
| L3-D06 反证归因 | `CORE_INVARIANTS.md:39` | 新增 `failure_attribution.py:10-85`；`l3_composition.py:1236,2067` 与 `recursive_runtime.py:527-543` 接入；未知/AI Review 记 `DIAGNOSTIC` | CORE10 `rulings_checks.L3-D06`、`t6_l3_failure_rework` | FIX5:57、CORE08:218 一致 | **离线实现一致；无专门仓内单测** |
| L3-D07 组合/OR 贡献 | `CORE_INVARIANTS.md:40`、`CORE02_ROLE_CONTRACT.md:219` | `node_graph.composition_contributors`、`l3_composition.create_composition_order` 实际端口/写区/授权/未选 OR排除；`recursive_production.py:964-965` 仍拒已有子节点局部修订 | CORE10 `ca06_semantics`、`d02_or_unique`、`or_injected_*`；`test_l3_composition` 通过 | FIX2:13-16、FIX5:58、CORE10:29/147 | **部分：限定形状一致，完整共享/已有子节点修订未实现** |
| R-D06 原子性凭证 | `CORE_INVARIANTS.md:41`、`CORE02_ROLE_CONTRACT.md:379` | `recursive_runtime.py:687-813` 独立评估四项全真才签 `trusted_atomicity`；`node_graph.py:164-230`、`root_verification.py:17-31`、`l2_reasoner.py:901-926` 三处校验 | CORE10 `d02_credential_binding` 11 类错配全拒、缺证/单 false；`test_node_graph.py:225+`、`test_l2_reasoner.py:90+`、`test_recursive_production.py:673,840+` | FIX1/FIX5「部分」→ CORE09C/CORE10 离线关闭 | **离线实现一致；真实独立评估者/策略待 D5** |
| L1-D03 原子撤回 | `CORE_INVARIANTS.md:42`、`CORE02_ROLE_CONTRACT.md:221-225` | `l1_decomposer.py:332-360,554-585` 要求预批准策略+独立 REFUTED+当前凭证；`recursive_production.py:970-977` 默认拒绝 | CORE10 `rulings_checks.L1-D03` 默认拒绝组件；CORE10:214 明确预批准撤回未独立重跑；T6 旧测试仍 UNKNOWN | FIX1/FIX5 声明部分；CORE10 仍列为未证实 | **部分；默认拒绝已落地，预批准路径未独立验证** |
| NE:D-01 隔离预览/正式 | `CORE_INVARIANTS.md:43`、`CORE02_ROLE_CONTRACT.md:245-260` | `node_export.py:3262-3375` 导出仅 `isolated_preview`，`formal_training` 抛 `FORMAL_TRAINING_NOT_ADMITTED`；`:3380-3578` 消费门禁、NOT_RUN/manifest 校验；`_l3_rows` 等隔离 | CORE10 `d03_d04_export_gates`、`ca07_role_view`（10 行/10 调用、review_rows=10、positive=0、formal=0）；tests 见 `test_recursive_production.py:756,914` | FIX4/B/C + CORE10 一致，正式训练保持关闭 | **离线受守卫范围实现一致** |
| NE:D-13 血缘/切分 | `CORE_INVARIANTS.md:44`、`CORE02_ROLE_CONTRACT.md:282-293` | `lineage_registry.py:185-1000` 持久注册、source/family/component、train/validation/test 冲突、摘要读回；`node_export.py:143-164,1790-1833` 接入 | CORE10 `ca07_lineage_registry`（17 events/2 usages/3 conflicts、cross-root/跨语言同组、篡改拒绝）；`test_node_export.py:1451+` | CORE07B:20-21 写「接口已落地」；CORE08-D05/CORE10:214 明示外部 benchmark/保留集/迁移未验证 | **部分：内部隔离接口一致；外部 benchmark 仅补充与生产历史迁移未实现** |
| OR 工程质量评分辅助 | `CORE09C_FIX_20270102.md:68-70` 的 2027-01-02 裁决口径 | `or_selection.py:31-34` `implemented=False`；`:272-280` 仅在未覆盖清单回报 | CORE10:29/213 明确「仅接口登记、未接通」 | CORE09C:30、CORE10:213 一致，不得追认 | **未覆盖（已如实登记）** |
| 角色监督导出视图 | `CORE02_ROLE_CONTRACT.md:239-360`、`SCHEMA_RESPONSIBILITY.md:463-604` | `node_export.py:2648-3260` 生成角色视图；`:3262-3578` 导出/消费；审计行仍 `minari.recursive-audit-row/1`；`:76-83` 仍用旧 `row_kind` 枚举 | CORE10 `ca07_role_view` 10/10 逐角色行；`validate_node_row`/formal/摘要/篡改测试 | CORE07B:20/47-50、CORE10:17/214 说明离线视图与未迁移边界 | **接口与隔离离线一致；NE:D-04 目标枚举未迁移（D4-08）** |
| 恢复第二轮 initial_facts | `CORE02_ROLE_CONTRACT.md:66-68` | `recursive_production.py:1026-1029` 每轮传入重建的版本绑定 facts；`l2_reasoner.py:693-746` 不再首轮限定；`:763-790` 授权源集合 | `test_initial_facts_binding_authorization_and_recovery_rounds`、`test_initial_facts_recovery_round_projects_version_bound_fact` 均在全量失败集之外（通过）；CORE10 `t5_fact_recovery` | CORE07A/CORE08/CORE10 一致 | **实现与测试对齐（限项目缓存源；同键 ask 预检仍缺）** |
| 三开关与零真实调用 | 根 `AGENTS.md` 正式门禁；CORE10:5/229 | `node_export.py:65-69` 三 false；`:3410-3412` 消费强制；`recursive_runtime.py:32` 仅两开关（见 D4-15）；`recursive_production.py:287-307,325-353` 仅允许 MockTransport/免费配置 | CORE10 `boundary-scan.json` 3696 JSON、仅 2 个故意 true 负例；CORE10 全 MockTransport；本地 `configs/data_factory.json` `network_enabled=false/paid_provider_enabled=false/max_paid_budget=0` | 所有既有 `recursive_tasks` 归档只在 fix5/core* 离线证据目录（只读 SQLite 复核 524 个库，437 个有该表，全部命中上述目录） | **无 true 赋值；导出路径 fail-closed；内部 raw 缺 `formal_export` 键需登记** |
| 冻结面 | 根 `AGENTS.md` 冻结清单 | 本轮 `git diff --exit-code -- behavior_proto schemas configs data_factory/scorer.py data_factory/adapters/validator.py data_factory/common/schema.py docs/protocol-bir-bcs.md` 退出 0 | CORE10 `frozen-diff.txt` 为空；`boundary-scan` 仅故意负例 | CORE10:5/229、各修复单一致 | **一致** |

## 3. 不一致登记表

| 编号 | 严重度 | 四路不一致与证据 | 建议处置（不在本单执行） | 阻断 D5 |
|---|---|---|---|---|
| D4-01 | 高 | **旧 runner 未迁到 L3-D14 精确原始义务 ID。** `expansion_trial.py:3872` 与 `rd09_trial.py:4215` 向 `create_composition_order` 传 `original_obligations=(spec.root_requirement,)`；`l3_composition.py:561-588` 将裸字符串归一为 `obligation_id=None`，`:1901-1937` 只按非空 ID 精确匹配，原始义务恒 `mapped=false`，`:1934-1996` 判 `original_closed=false` 并返回 `FAIL`。全量 11 条 composition 失败（`normal.log:107-216`、`optimized.log:90-199`）与此一致。 | 修 `rd09_trial`/`expansion_trial` 调用点，传图根义务的真实 `obligation_id` 与 requirement；不得放宽 `l3_composition` 的精确 ID 门禁。 | **是** |
| D4-02 | 高 | **RR:D-03 只落版本绑定，未落「同键 ask 复用/无需造缺口」。** 设计原文要求同键 ask 复用已可用的可信事实（`CORE02_ROLE_CONTRACT.md:68`；D1 的 L0-D14 亦记 `GAP_NOT_NEEDED` 未实现，`D1_CLOSURE_MATRIX_20270101.md:178`）。实现仅在 `recursive_runtime.py:1026-1030` 先投影 `initial_facts`，随后 L2 返回 `ask` 时 `:1076-1084` 无条件建缺口；全仓检索无 `GAP_NOT_NEEDED`。 | 在 L2 `ask` 接纳前核对当前已授权、版本绑定的同键事实；命中时记录 `GAP_NOT_NEEDED` 并沿用投影，未命中才走 L0。补正/负测试。 | **是** |
| D4-03 | 高 | **F-D2-07 报告称已修，只有实现者探针，无独立复验。** FIX3 第 14/17/55–57 行称消费者仅消费已验证依赖、无需上游原始 `source_refs`，证据只指向 `runs/FIX3_FD201020507_20270101/probe.py:273-327`（`raw-denied`/`ancestor-denied`）。CORE06/08/10 的探针均无该拒绝对照；CORE10 的 42 场景列表无此负例，且 harness 默认给多角色项目授权（`runs/core10-20270102/core10_harness.py:438-463`）。 | 由独立审查者补「消费者无上游原始读权限、仅拿已发布依赖」正/负探针，并观察 release 绑定 provenance 与拒绝原因；在此之前不得把 F-D2-07 计为独立闭环。 | **是** |
| D4-04 | 高 | **G-02/G-03/G-06/G-07/G-08/G-09/G-10/G-11 的「已实现」缺独立复验，部分无仓内单测。** FIX5:35-45 逐项称已实现；CORE10 只独立覆盖 R3/L2-D18 等局部（CORE10:29/213），CORE06/08/10 没有全动作 C4 矩阵、`recursive_scoring.reconcile` 篡改、`research_rows`、C7 `checked_rules`、21 个旧入口拒绝或 `PROTOCOL_SCHEMA` 归类的复验。`tests/` 全文检索 `reconcile(`、`C4_CHOICE`、`checked_rules`、`RoleResponseSchemaError` 均 0 命中；G-10 仅有 2 个旧入口的仓内测试（`test_recursive_production.py:465-477`），G-08 有单测（`test_recursive_primitives.py:92,176`）但无独立探针。 | 按 G 编号补独立探针和仓内单测：全 7 L2 动作 C4、C4 对账篡改、C7 三处入站、21 模块标签/拒绝、协议错误分类、research_rows 双引用；未补前只记开发证据。 | **是** |
| D4-05 | 高 | **OR 首项回退仍留在基础 runtime。** 受守卫 `ProductionRuntime` 以 `scoped_composition=True` 使用选择凭证，但 `RecursiveRuntime.__init__` 把 `scoped_composition=self.guarded_entry`（`recursive_runtime.py:175-177`；基类 `guarded_entry=False` 见 `:133-135`）。`l2_reasoner.py:1075-1089` 在 `not self.scoped_composition and not selections` 时仍直接取 `next(child for ... verified)`，违反 L2-D18「禁默认取首项」在基础入口的语义。 | 明确基础入口退役/仅作历史用途，或把同一 OR 选择门禁接入所有入口；不得仅以受守卫 CA 探针掩盖基类回退。 | **是** |
| D4-06 | 中 | **OR 新协议/终态未回流设计真源。** 代码新增 `STRATEGY_UNCOVERED`（`recursive_runtime.py:499,931-938`）、`minari.or-selection/1` 与凭证/资源策略（`or_selection.py:17-43,151-184`）；CORE09C:68-79 记「用户 2027-01-02 07:38 裁决口径」，CORE10:29/143/50 将其作为终态统计。`CORE02_ROLE_CONTRACT.md:117-126` 终态表、`CORE_ACCEPTANCE.md`、`SCHEMA_RESPONSIBILITY.md` 均无 `STRATEGY_UNCOVERED` 和该选择协议。 | 把该裁决的原文、范围、终态/凭证 Schema、与 FAIL/UNKNOWN 的边界正式补入设计/验收文档；在此之前只可称离线实现，不可称设计已登记一致。 | **是** |
| D4-07 | 中 | **工程质量评分辅助仅接口登记、未接通。** `or_selection.py:31-34` 明写 `implemented: False`，`:272-280` 仅在未覆盖清单回报；CORE09C:30 与 CORE10:29/213 都称未覆盖/未追认。 | 保持未覆盖状态；若 D5/D6 需要质量差异选择，另立策略/模型/审批实现工单，当前不得计入「已实现」。 | 否（不得依赖） |
| D4-08 | 中 | **NE:D-04/(NE:D-05) 目标角色行未对齐。** `node_export.py:76-83` 的 `_ROW_KINDS` 仍是 `decomposition_root`/`initial_judgment`/`local_implementation` 等旧枚举；guarded 行构造 `:2865-3060` 继续写入这些枚举，且 `manifest.role_row_schema_version` 仍写 `SCHEMA_VERSION="rd10-node-view-0.1"`（`:44,3330-3331`）。CORE08:252、CORE10:17/214 明记旧 `row_kind` 到 `l1_split`/`l2_ask` 迁移未验证；NE:D-05 的 `predecessor_ref`/`revised_l2_ref` 也未落地。 | 在正式导出 Schema 工单中把 guarded 行迁到 NE:D-04 目标枚举/版本，并保留旧行隔离 reader；不得把 guarded 行直接标成 A6 目标行。 | **是** |
| D4-09 | 中 | **NE:D-13 只完成内部血缘隔离，未完成外部 benchmark/保留集与生产历史迁移。** `lineage_registry.py:22-25` 仅有 splits 和 anchors（含 `reserved_set`），无「外部 benchmark 只补充」策略接口、保留集组件登记或生产历史用途台账；CORE08:252、CORE10:214 明示未验证，CORE07B:21 限定接口落地。 | 维持内部隔离/冲突门禁结论；D5 前补外部 benchmark-only、保留集与历史迁移的受信登记/审计方案，不能以探针 SQLite 冒充生产台账。 | **是** |
| D4-10 | 中 | **设计文档状态列滞后于后续修复。** `CORE_INVARIANTS.md:34-44` 与 `CORE_ACCEPTANCE.md:65-75` 仍把 RR:D-03/R-D03/L3-D14/L2-D18/L0-D05/L3-D06/L3-D07/NE:D-01/NE:D-13 写「未实现」、R-D06/L1-D03 写「部分」；`CORE02_ROLE_CONTRACT.md:367-382`、`SCHEMA_RESPONSIBILITY.md:613-628`、`docs/decisions.md:89-104` 同样未反映 FIX5/A/B/C 与 CORE10 的后续结论；`CORE02_ROLE_CONTRACT.md:26-30,66-68,221-225,245-260` 仍标「待确认」。 | 由文档维护者在历史原表后追加「后续实现/复验状态」段（不改原文结论），统一状态口径与本报告第 5 节。 | **是** |
| D4-11 | 中 | **D1/D2 结论与计数未追加更新。** D1 原 123 条为 55/36/11/7/14（`D1_CLOSURE_MATRIX_20270101.md:29-40`），44 项为 38/2/2/2（`:247-254,311-319`）；文末只追加 12 项裁决及「未实现/部分」（`:533-550`），未记录 FIX1–5/A/B/C 的关闭与反证。D2 仍以 2 通过/5 不通过/1 未证实/1 待裁决（`D2_CORE05_REVALIDATION_20270101.md:36-43,437-450`）为正文结论，只有裁决追加（`:453-470`），未追加 CORE06/08/10 后的状态变化。 | 保留历史正文；分别追加更正记录，列明本报告第 5 节的新计数、已关闭项、未关闭项与反证/待复验项。 | **是** |
| D4-12 | 高 | **全量双模 22 条失败未进入报告口径。** `normal.log:259-261` 为 2282 tests、14F/8E/1skip，`optimized.log:262-264` 为 15F/7E/1skip；两模共同 22 条记录。CORE10:203-205 只登记其定向 23 项中的 2 条保留失败，未覆盖 11 条 composition 真实失败、3 条环境失败和其余断言/夹具冲突。 | 将第 4 节 22 条分类作为后续修复/裁决清单；原失败记录保留，不把 CORE10 的「2 条保留失败」误写成全量只剩 2 条。 | **是** |
| D4-13 | 中 | **L3 取消终态仍是 FAILED 而非定稿 CANCELLED。** 设计 `CORE02_ROLE_CONTRACT.md:125` 列 `CANCELLED`；`l3_composition.py:914-929` 仍把取消写成 `status='FAILED'`，`tests/test_l3_composition.py:1061-1065` 断言旧 `FAILED`；D1 明确登记 L3-I10/L3-D02 阻塞（`D1_CLOSURE_MATRIX_20270101.md:188,294`）。 | 由用户裁决并统一 Queue/Runtime/L3 的取消枚举与旧测试迁移；不得通过改写断言把取消伪装成业务失败或直接追认通过。 | **是** |
| D4-14 | 中 | **已有子节点的守卫局部修订仍不可达。** 设计允许 `retain/replace/append/remove`（`CORE02_ROLE_CONTRACT.md:202,210-215`）；`recursive_production.py:964-965` 直接抛 `guarded contract revision of existing child assignments is unavailable`，只支持无子节点契约变更。D1 的 R-D05/L1-D04 仍为未实现/部分；CORE10:80 只验证了单子节点无旧子的追加形态。 | 保留当前诚实拒绝，不得通过改测试宣称全结构修订可用；补齐已有子节点修订或明确列为 D5 排除范围。 | **是** |
| D4-15 | 低 | **内部 raw/事件未统一显式携带 `formal_export`。** 全仓无任何代码把三开关赋值为 true（检索 0 命中），导出包/清单/评估/OR 凭证显式三 false；但 `recursive_runtime.py:32` 的 `BOUNDARY` 只有 `training_eligible/production_enabled`，`_call` 的 raw 工件 `:349-351` 因而缺 `formal_export` 键；`l3_composition.py:465-485` 的 work/order 也仅锁前两开关，只有 scoped 结果在 `:2109` 补 `formal_export=False`。CORE10 `boundary-scan.json` 只检查 true 命中，不检查字段缺失。 | 在口径文档中明确「禁止 true」与「必须显式三 false」的适用范围；若要求所有持久化/raw 工件显式三 false，补统一边界字段并重新扫描。 | 否 |
| D4-16 | 低 | **测试分母口径落后。** `AGENTS.md:30-31` 仍写 460 项、`TODO.md:21` 写 564 项；CORE07A/B/C 与 CORE10 多处以 460 为分母（如 CORE10:4,176,216，CORE07A:14，CORE07B:97），实际全量日志为 2282 项（normal:259、optimized:262）。 | 后续只沿用实际 discover 数 2282 并更新验收模板/报告引用；历史报告保留原数。 | 否 |

## 4. 全量双模 22 项保留失败分类表

口径：以下 22 行为 `runs/core10-fulldual-20270102/normal.log`（14F/8E）与 `optimized.log`（15F/7E）同一批测试记录，含 subtest；除第 8 项为常模 ERROR、-O FAIL 外，其余两模同为 ERROR 或同为 FAIL。分类合计：**环境问题 3、旧断言过时 6、真实缺陷 11、设计未实现/旧夹具冲突 2**。不建议任何放宽断言的处置。

| # | 失败记录（测试/目标） | 模式 | 直接原因与证据 | 分类 | 处置建议 / 归属 |
|---:|---|---|---|---|---|
| 1 | `Exp10ExpansionTrialTests.test_public_compile_feedback_reaches_l2_and_l3`（JA01） | 两模 E | `tests/test_expansion_trial.py:467` 读 `flow["facts"]["result"]`；现行 L3 失败反馈脱敏为 `public_failure_observation` 的公开标量（`l3_composition.py:430-438`），无完整 `facts.result`（normal:6、opt:5）。 | 旧断言过时 | **修测试口径须用户裁决**：改为断言公开标量/不泄露，不得恢复私有 facts；归属测试契约迁移。 |
| 2 | 同 test（TS-ZOD-01） | 两模 E | 同上（normal:15、opt:14）。 | 旧断言过时 | 同上。 |
| 3 | 同 test（TS-ZOD-02） | 两模 E | 同上（normal:24、opt:23）。 | 旧断言过时 | 同上。 |
| 4 | `AdmissionEvidence.test_other_independent_oracles` | 两模 E | `reports/data_factory/p4-primitive-admission/other_oracle.py:20-24` 调 `git -C /tmp/mi-pilot rev-parse`；当前 `/tmp/mi-pilot` 不存在（normal:33、opt:32）。 | 环境问题 | 恢复固定 `aa9977...` 的既有 `/tmp/mi-pilot` 夹具后重跑；不得改准入断言/跳过门槛。归属环境/运行人。 |
| 5 | `AdmissionEvidence.test_take_locked_target_and_source_doctests` | 两模 E | `tests/test_p4_primitive_admission.py:170-172` 同样依赖缺失的 `/tmp/mi-pilot`（normal:56、opt:55）。 | 环境问题 | 同上。 |
| 6 | `Rd09TrialRunnerTests.test_atomic_analysis_audit_feedback_names_null_fix` | 两模 E | `tests/test_rd09_trial.py:1170` 进入 `rd09_trial._ensure_decomposition`；`:3394-3405` 试图分解被夹具标为 atomic 的 analysis 节点；`l1_decomposer.py:525-527` 新门禁拒绝「trusted atomic node requires authorized withdrawal before decomposition」（normal:70、opt:69）。 | 设计未实现/旧夹具冲突 | **修测试或旧 runner 须用户裁决**：保留 L1-D03 撤回门禁；要么给旧夹具合法撤回/非原子证据，要么把旧 rd09 固定模板路径标为已退役。归属 L1-D03/旧 runner 兼容。 |
| 7 | `Rd09TrialRunnerTests.test_r4_csv_replay_exposes_public_failure_to_l2_and_l3` | 两模 E | `tests/test_rd09_trial.py:923` 读取 `feedback.independent_failure.facts.result`；现行受守卫投影只给公开 `observed` 标量/隐藏私有 facts（`l3_composition.py:430-438`；normal:82、opt:81）。 | 旧断言过时 | **修测试口径须用户裁决**：改断言公开观察与脱敏；不得把完整事实塞回 L2 线。 |
| 8 | `W3Iterator.test_real_documents_contexts_drivers_and_other_pilots` | 常 E / -O F | `tests/test_w3_p1_iterator.py:88-90,200-206` 在子进程调用依赖 `/tmp/mi-pilot` 的真实验收；目录缺失导致 git exit 128（normal:91、opt:242-260）。 | 环境问题 | 恢复固定夹具 checkout 后重跑；不删测试、不放宽断言。归属环境/运行人。 |
| 9 | `Exp10...test_ten_target_offline_pipeline_end_to_end`（GO-01） | 两模 F | `tests/test_expansion_trial.py:786-787` 要 composition status=PASS；`expansion_trial.py:3872` 传裸 `spec.root_requirement`，被 `l3_composition.py:561-588,1901-1937` 的精确 ID 规则判映射失败（normal:107、opt:90）。 | 真实缺陷 | **修代码**：旧 runner 传根义务 `obligation_id`+requirement；保留 L3-D14 精确 ID 校验。归属 rd09/expansion 兼容修复。 |
| 10 | 同 test（GO-02） | 两模 F | 同上（normal:118、opt:101）。 | 真实缺陷 | 同上。 |
| 11 | 同 test（JA01） | 两模 F | 同上（normal:129、opt:112）。 | 真实缺陷 | 同上。 |
| 12 | 同 test（JA02） | 两模 F | 同上（normal:140、opt:123）。 | 真实缺陷 | 同上。 |
| 13 | 同 test（PY-01） | 两模 F | 同上（normal:151、opt:134）。 | 真实缺陷 | 同上。 |
| 14 | 同 test（PY-02） | 两模 F | 同上（normal:162、opt:145）。 | 真实缺陷 | 同上。 |
| 15 | 同 test（RS-FD-01） | 两模 F | 同上（normal:173、opt:156）。 | 真实缺陷 | 同上。 |
| 16 | 同 test（RS-FD-02） | 两模 F | 同上（normal:184、opt:167）。 | 真实缺陷 | 同上。 |
| 17 | 同 test（TS-ZOD-01） | 两模 F | 同上（normal:195、opt:178）。 | 真实缺陷 | 同上。 |
| 18 | 同 test（TS-ZOD-02） | 两模 F | 同上（normal:206、opt:189）。 | 真实缺陷 | 同上。 |
| 19 | `NodeAcceptanceTests.test_local_l3_failure_probe_and_separate_composition_verification` | 两模 F | `tests/test_node_acceptance.py:354-364` 断言完整 `facts=evidence` 并读取 `bindings/expected`；现行 L3-D10 公开标量/不透明反馈只保留 `observed`（`l3_composition.py:375-438`；normal:217、opt:200）。 | 旧断言过时 | **修测试口径须用户裁决**：改断言公开标量与审查字段隔离；不得恢复完整私有 facts。 |
| 20 | `Rd09TrialRunnerTests.test_offline_five_real_specs_drive_real_public_interfaces` | 两模 F | `tests/test_rd09_trial.py:998` 要 composition PASS；`rd09_trial.py:4215` 传裸 root requirement，触发与 #9-18 相同的精确原始义务 ID 失败（normal:226、opt:209）。 | 真实缺陷 | **修代码**：同 D4-01；不得改 composition 精确 ID 口径。 |
| 21 | `ProductionEntryTests.test_c6_missing_information_remains_unknown_without_authorized_fact` | 两模 F | `tests/test_recursive_production.py:420` 旧断言 `UNKNOWN`；当前设计/实现把有效根澄清录入持久队列并返回 `WAITING`（`recursive_production.py:640-658`；CORE10:203 R01；normal:237、opt:220）。 | 旧断言过时 | **修测试口径须用户裁决**：在持久 `WAITING` 与新终态语义之间做正式契约同步；不得把 WAITING 追认为 UNKNOWN。 |
| 22 | `RecursiveRuntimeTests.test_t6_failed_child_local_revision_preserves_unaffected_evidence` | 两模 F | `tests/test_recursive_runtime.py:328` 期待 `VERIFIED`；运行到第二轮后因原子节点无授权撤回，`REJECTED reason="trusted atomic node requires authorized withdrawal before decomposition"`（`l1_decomposer.py:525-527`；CORE10:204 R02；normal:248、opt:231）。 | 设计未实现/旧夹具冲突 | **修测试或实现须用户裁决**：保留原子撤回门禁；补 L1-D03 预批准撤回的受守卫路径与独立复验，或更新旧夹具。不得追认 `VERIFIED`。 |

## 5. D1 矩阵状态更新计数

### 5.1 123 条设计问题（原表为历史口径，D4 复核后状态）

**原计数已不成立：** D1 原表为 已定稿并实现 **55** / 已定稿未实现 **36** / 待用户-GPT 确认 **11** / 实验验证待 D5 **7** / 非问题 **14**（`D1_CLOSURE_MATRIX_20270101.md:29-40`）。FIX1–5 与 A/B/C 已把原 11 条待确认全部转出；后续代码/探针又关闭了 2 条原「已定稿未实现」，并把 12 条原「已定稿未实现」推进到**部分实现**（现有 D1 五类没有「部分实现」栏，不能把部分实现算作完整已实现）。

| 状态（D4 复核口径） | D1 原计数 | D4 当前计数 | 变化来源（按编号） |
|---|---:|---:|---|
| 已定稿并实现（不越过离线/受守卫范围） | 55 | **61** | 原待确认转实现：`L0-D05,L3-D06,R-D06,NE:D-01`（4）；原因未实现转实现：`RR:D-05,NE:D-03`（2） |
| 部分实现（D4 新增显式栏，不冒充实现） | 0 | **19** | 原待确认：`RR:D-03,R-D03,L3-D14,L2-D18,L3-D07,L1-D03,NE:D-13`（7）；原因未实现：`R-D04,R-D05,L1-D04,L2-D10,NE:D-04,NE:D-05,NE:D-06,NE:D-07,NE:D-08,NE:D-10,NE:D-11,NE:D-12`（12） |
| 已定稿未实现 | 36 | **22** | 原 36 中扣除上列 2 个实现、12 个部分实现 |
| 待用户-GPT 确认 | 11 | **0** | 11 项均已有 2027-01-01 裁决；未完成的是实现/独立证据，不是待确认 |
| 实验验证待 D5 | 7 | **7** | 保持：`RR:D-16,RR:D-17,R-D14,L1-D15,L2-D19,L3-D19,NE:D-15` |
| 非问题（说明） | 14 | **14** | 未变 |
| **合计** | **123** | **123** | 61 + 19 + 22 + 0 + 7 + 14 |

若严格沿用 D1 的五类、把 19 条「部分实现」暂归「已定稿未实现」（因为这些条目的跨模块/独立验收尚未完全闭合），则五类为 **61 / 41 / 0 / 7 / 14**；不要把 19 条部分实现提前计作完成。按原模块的当前 D4 分类为：`recursive_runtime 11/1/3/0/2/0`、`role_schema 8/3/0/0/1/4`、`l1_decomposer 8/2/4/0/1/2`、`l2_reasoner 12/2/2/0/1/2`、`l0_recovery 10/0/4/0/0/3`、`l3_composition 9/2/8/0/1/2`、`node_export 3/9/1/0/1/1`（每行依次为 实现/部分/未实现/待确认/待 D5/非问题）。

原 11 条「待确认」裁决去向：**4 条离线实现**（L0-D05、L3-D06、R-D06、NE:D-01）、**7 条部分实现**（RR:D-03、R-D03、L3-D14、L2-D18、L3-D07、L1-D03、NE:D-13）。因此不能把 D1 的「11 待确认」继续原样保留，也不能仅凭裁决把 11 条都改成「实现」。

### 5.2 44 项实现-设计不一致

D1 原 44 项为 已修复 **38** / 非缺陷判定 **2** / 阻塞转交 **2**（`L3-I10,NE-I02`）/ 待确认 **2**（`RS-I01,L2-I07`）（`D1_CLOSURE_MATRIX_20270101.md:247-254,309-319`）。当前 D4 复核为（`NE-I02` 仅推进到部分实现：组键/血缘接口已落地，但原条目要求的 A6 目标行 Schema 仍未迁移，不能记作完全修复）：

| 状态 | 原 | 当前 | 说明 |
|---|---:|---:|---|
| 已修复 | 38 | **39** | `RS-I01` 由待确认转为显式 duty/purpose 实现；其余 38 项未被后续改动推翻 |
| 非缺陷判定 | 2 | **2** | `RS-I03,L1-I06` 未变 |
| 部分实现 | 0 | **2** | `L2-I07`：受守卫路径已改选择凭证，但 `l2_reasoner.py:1075-1089` 的基础路径仍首项回退（D4-05）；`NE-I02`：`LineageRegistry`/`group_id_for` 已补跨 root/语言接口与测试，但原条目同时要求的 A6 目标行 Schema（NE:D-04/05）仍未迁移（D4-08），不得计为完全修复 |
| 阻塞转交 | 2 | **1** | `L3-I10` 仍未修复：`l3_composition.py:914-929` 仍写 `FAILED`，`tests/test_l3_composition.py:1061-1065` 仍断言旧值（D4-13） |
| 待确认 | 2 | **0** | `RS-I01,L2-I07` 均已由后续裁决/实现推进；L2-I07 尚余部分问题，不留在待确认栏 |
| **合计** | **44** | **44** | 39 + 2 + 2 + 1 + 0 |

结论：D1/CURRENT 状态**不能原地改写**；应在 D1 原文后追加更正记录（历史结论保留），并同步 D2 的 CA-01..09 历史表与 F-D2 缺陷状态。D2 原表只对 2027-01-01 裁决追加了状态，未追加 CORE06/CORE07A/B/CORE08/CORE09C/CORE10 之后的复验结果（`D2_CORE05_REVALIDATION_20270101.md:437-470`）。

## 6. 关键专项核验

### 6.1 CORE06/CORE08 缺陷 → 修复报告 → 复验探针 → 测试

| 缺陷 | 原登记 | 修复报告/代码 | 独立复验探针 | 仓内测试 | 闭环判定 |
|---|---|---|---|---|---|
| CORE06-D01 | CORE06:177（第二轮 initial_facts 被拒） | CORE07A:9/20；`l2_reasoner.py:693-746`、`recursive_production.py:383-425` | CORE08:192-196 `t5_fact_recovery/d01_gates`；CORE10:76、`d01_gates` | `test_l2_reasoner.py:1328-1432`、`test_recursive_production.py:616-670` | **关闭（离线）** |
| CORE06-D02 / CORE08-D01 | CORE06:178；CORE08:248（OR 多有效替代被 UNKNOWN） | CORE07A:10；CORE09C:12/68-95；`or_selection.py:22-348`、`recursive_runtime.py:885-966` | CORE10 `d02_or_unique`、`or_strategy_uncovered`、`or_injected_l1/l2`、`or_resource_policy`、`or_illegal_decision` | `test_recursive_production.py:705,1008-1230`、`test_node_graph.py` OR 测试 | **受守卫/离线关闭；基础 runtime 首项回退和 quality assist 另记 D4-05/D4-07** |
| CORE06-D03 / CORE08-D02 | CORE06:179；CORE08:249（run_id/revision 凭证错配） | CORE07A:11；CORE09C:9/34-47；`node_graph.py:164-230`、`l2_reasoner.py:901-926`、`root_verification.py:17-31` | CORE10 `d02_credential_binding`（11 类错配三处全拒；缺证/单 false UNKNOWN） | `test_node_graph.py:225+`、`test_l2_reasoner.py:90+`、`test_recursive_production.py:673,840+` | **关闭（离线）** |
| CORE08-D03 | CORE08:250（NOT_RUN 包可消费） | CORE09C:10/49-53；`node_export.py:3421-3431` | CORE10 `d03_d04_export_gates::not_run_*` | `test_recursive_production.py:914+` | **关闭（离线）** |
| CORE08-D04 | CORE08:251（manifest 篡改可消费） | CORE09C:11/55-66；`node_export.py:3432-3565` | CORE10 `d03_d04_export_gates::tamper_results` 19 类全拒 | 同上 | **关闭（离线）** |
| CORE08-D05 | CORE08:252（row_kind 旧枚举、外部 benchmark/保留集、L1-D03 预批准、真实训练未验证） | 无后续关闭报告 | CORE10:17/214 明确仍未验证 | 无对应目标 Schema/外部 benchmark 测试 | **未关闭（边界/未证实；D4-08/D4-09）** |

### 6.2 F-D2-01..09 终局核对

| 缺陷 | 修复 | 独立复验 | 测试 | 当前判定 |
|---|---|---|---|---|
| F-D2-01 | FIX3:13-14（持久 ROOT_CLARIFICATION/WAITING、stop/respond） | CORE10 `t1_l0_lookup/t1_l0_stop/t5_clarify_resume/t8_response_matrix`；CORE08:49 | 基础 L0 测试通过；guarded C6 旧断言仍 FAIL（#21） | 关闭（离线）；旧测试口径待用户裁决 |
| F-D2-02 | FIX3:15（persist failed L2 round, business FAIL） | CORE10 `t6_business_fail`、`t6_l3_failure_rework`；CORE10:50 有 FAIL=1 | `test_terminal_independently_rejected_binding_is_business_fail` 不在失败集 | 关闭（离线） |
| F-D2-03 | FIX1:33；`role_schema.py:577-605`、`recursive_production.py:1198-1227` | CORE10 `t6_l3_failure_rework`（二轮 L2 + observed=4）；CORE08:89-96 | 基础 T6 L3 flow 测试通过；`test_node_acceptance` 旧断言仍 FAIL（#19） | 关闭（离线）；旧断言待裁决 |
| F-D2-04 | FIX1:34；`recursive_production.py:960-1010` | CORE10 `t6_contract_revision`（L1 calls=2/rev=3/healthy preserved）；CORE08/06 同 | **无通过的仓内专门测试**；`test_t6_failed...` 仍因 L1-D03 失败（#22） | 目标缺陷关闭（离线），单测链缺项、已有子节点修订仍拒（D4-14） |
| F-D2-05 | FIX3:16（settle in-flight, continue sibling） | CORE10 `t8_restart_interrupted_sibling`（兄弟 VERIFIED、重启新增调用只给兄弟） | `test_f05_inflight_child_is_settled_and_ready_sibling_runs` 不在失败集 | 关闭（离线） |
| F-D2-06 | FIX2:13-16；`l3_composition.py:1322-2160`、`recursive_runtime.py:968-1014` | CORE10 `ca06_semantics` 合法/冲突/越权/绑定；CORE08:121 | `test_l3_composition.py` 组合/冲突/端口/重放测试通过 | 关闭（离线）；旧 runner original_obligations 集成失败另记 D4-01 |
| F-D2-07 | FIX3:14/17；`recursive_production.py:666-781` | **无独立正/负复验**；仅 FIX3 `probe.py:273-327` 开发探针 | 无 `upstream input permission` 专门仓内单测 | **开发证据；独立链不完整（D4-03）** |
| F-D2-08 | FIX4:15-17；`node_export.py:1576-1623,1866-1950` | CORE10 `ca07_role_view` outcome-only/摘要/审计行/隔离门禁；CORE08:138-142 | `test_node_export.py` 在失败集外；新增 lineage/role 测试通过 | 关闭（离线） |
| F-D2-09 | FIX4:19；`node_export.py:2172-2231,3380-3578` | CORE10 `d03_d04_export_gates`、`ca07_role_view` readback/store_replayed；CORE08:137-144 | `test_recursive_production.py:756,914`、`test_node_export.py` 通过 | 关闭（离线） |

### 6.3 G-01..G-12 闭环核对

| ID | 修复报告/代码落点 | 独立复验 | 测试/仓内证据 | 判定 |
|---|---|---|---|---|
| G-01 | FIX5:35；`node_rounds.py:559-601`、`recursive_production.py:121-135,512-532` | CORE06/08/10 的 `metering` 检查（reported/estimated 与预算对账） | `test_trace_persist_ledger.py:352-404` 覆盖 normalizer；CORE10 直接探针覆盖计量 | 实现/独立离线通过；真实 tokenizer/多后端待 D5 |
| G-02 | FIX5:36；`recursive_production.py:823-836,888-958,1047-1075,1231-1246` | CORE10 未复核全 7 L2 动作/ L1/L0 每一批；仅局部 C4 | `tests/` 无全 7 动作矩阵测试 | **开发证据完整度不足（D4-04）** |
| G-03 | FIX5:37；`recursive_scoring.py:144-293` | CORE10 只独立覆盖 R3/L2-D18；无完整低分反馈/修订独立复核 | `test_recursive_scoring.py` 部分；无 `reconcile` 篡改单测 | **开发证据；独立链不完整（D4-04）** |
| G-04 | FIX5:38；`recursive_production.py:276-290,802-821`、`recursive_primitives.py:180-291` | CORE06:182、CORE08:258、CORE10:210 明示 live FIM/Git/隐藏 oracle 未运行 | 只有 Mock/offline | **边界内未关闭（D5）** |
| G-05 | FIX5:39；`recursive_primitives.py:117-177,294-334` | CORE06/08/10 明示正式 AI Review/G4/安装 NOT_RUN/AWAITING | 仅有 offline probe；无正式门禁测试 | **边界内未关闭（D5）** |
| G-06 | FIX5:40；`recursive_production.py:427-510`、`recursive_primitives.py:180-208` | CORE10 CA-05 有 excluded identity/missing role；未独立复核全部伪造 license/contamination 变体 | `test_recursive_production.py` source grant 夹具通过 | **开发证据；独立覆盖不完整（D4-04）** |
| G-07 | FIX5:41；`recursive_scoring.py:296-497`、`scoring_material.py:52-97` | CORE06/08/10 未调 `recursive_scoring.reconcile` 篡改探针 | `tests/` 检索 `reconcile(`/`C4_CHOICE` 0 命中 | **无独立/仓内测试闭环（D4-04）** |
| G-08 | FIX5:42；`recursive_primitives.py:337-429` | CORE10 未调 `export_recursive_retriever`/核对 research_rows 行 | `test_recursive_primitives.py:92,176` 有 nomination_event_refs 单测 | **开发+单测；无独立复验（D4-04）** |
| G-09 | FIX5:43；`task_constructor.py:37-61,389,588,762` | CORE10 未复核 C7 三处入站规则拒绝 | `tests/test_task_constructor.py` 无 `checked_rules` 断言 | **开发证据；无独立/仓内单测闭环（D4-04）** |
| G-10 | FIX5:44；`legacy_entries.py:13-68`、各旧入口 BOUNDARY/ensure_not_production | CORE10 未复核 21 模块联合拒绝；只有局部受守卫拒绝 | `test_recursive_production.py:465-477` 仅测 rd09/expansion 两模块 | **开发证据；21 模块独立/单测覆盖不完整（D4-04）** |
| G-11 | FIX5:45；`recursive_runtime.py:119-122,367-376,525-541` | CORE10 未独立复核协议错误 category 矩阵 | `tests/` 检索 `RoleResponseSchemaError` 无命中 | **开发证据；无独立/仓内单测闭环（D4-04）** |
| G-12 | FIX5:46；真实教师/样本/导出均关闭 | CORE10:209/215、CORE08:258 明示真实调用 0 | 无真实执行测试；本轮 SQLite 只读扫描无历史新增 `recursive_tasks` 于离线证据外 | **边界内未关闭（D5）** |

### 6.4 三开关、零真实调用与冻结面

- **代码检索：** `data_factory/`、`behavior_proto/`、`schemas/` 中未发现把 `training_eligible`、`production_enabled`、`formal_export` 赋为 `true` 的代码；`node_export.py:65-69` 定义三 false，`:3323-3327`/`:3410-3412`/`:3659-3661` 对导出包和消费端 fail-closed；`or_selection.py:56-58,345-347`、`recursive_primitives.py:12,172,328`、`recursive_runtime.py:731,781,1261,1284` 等也固定边界 false（注意 D4-15 的缺键口径）。
- **配置/网络守卫：** 只读解析 `configs/data_factory.json` 得 `network_enabled=false`、`paid_provider_enabled=false`、`max_paid_budget=0`；`recursive_production.py:287-307` 只接受 `httpx.MockTransport` 或空 transport，`:345-353` 把 fixture 来源标为 `offline_http_fixture`；`common/client.py:167-170` 网络关闭即 `ClientError("network disabled")`。CORE10 与 CORE06/08 全部走 MockTransport/无效域，未发现真实教师调用证据；**结论限定于仓库/工件可审计范围，不等同外部网络取证。**
- **归档实测：** 只读遍历 `reports/data_factory/runs/**/index.sqlite` 共 524 个库，437 个含 `recursive_tasks`，全部落在 `fix5-20270101` 与 `core06/core07a/core07b/core08/core09c/core10` 离线证据目录；其他目录 0 行。无真实 `ProductionRuntime` 归档。
- **冻结：** 当前 `git diff --exit-code -- behavior_proto schemas configs data_factory/scorer.py data_factory/adapters/validator.py data_factory/common/schema.py docs/protocol-bir-bcs.md` 退出 0；CORE10 `frozen-diff.txt` 0 字节；`boundary-scan.json` 扫描 3696 个 JSON，仅在 D02 的 `boundary_true` 与 D03 的 `tampered-training_eligible` 两个故意负例出现 true。

### 6.5 血缘登记、角色监督导出视图、恢复轮 initial_facts 对齐

- **NE:D-13 / LineageRegistry：** `lineage_registry.py:185-1000` 实现 SQLite 注册、事件/状态摘要、train/validation/test 冲突拒绝、跨 root/语言同组；`CORE07B:52-56` 与 CORE10 `ca07_lineage_registry`（17 events/2 usages/3 conflicts、跨 root/语言同组、篡改读回拒绝）与 `test_node_export.py:1451+` 对齐。仍未覆盖外部 benchmark 只补充/保留集、受信生产登记服务与历史迁移（D4-09）。
- **角色监督导出视图：** `node_export.py:2648-3260` 生成 `minari.guarded-role-supervision-row/1`，`3262-3575` 导出/消费；CORE10 `ca07_role_view` 实测 `invoked_by_role={L0:2,L1:1,L2:5,L3:2}` 与 `role_rows` 同数（10=10），`row_count=call_count=10`，`exclusion_count=0`，`review_rows=10`、`positive_count=0`，`FORMAL_TRAINING_NOT_ADMITTED` 与 NOT_RUN/manifest 篡改均拒绝；报告所称逐角色对账与读回数字一致。`role_kind` 仍是旧枚举（D4-08），不能把该离线读回归为 NE:D-04 目标 Schema 已完成。
- **恢复路径第二轮 initial_facts：** `recursive_production.py:1026-1029` 每轮重建 `_initial_facts`，`l2_reasoner.py:693-746` 对首轮与恢复轮统一做 binding/task/node/revision/version/digest/source_refs/授权源/冲突检查，不再有「仅首轮」拒绝；`tests/test_l2_reasoner.py:1328-1432`、`tests/test_recursive_production.py:616-670` 通过且 CORE10 `t5_fact_recovery` 在 `graph_revision=2/node_version=2` 核对首轮之外恢复轮。与 CORE07A/CORE08/CORE10 的报告一致；同键 ask 预检仍未实现（D4-02）。

## 7. D5 前置清单

以下只列 D5 前应完成/裁决/补证的事项，不报批任何额度数字，也不预先承诺 D5 日期或范围；D4 之外的真实执行、独立验收和用户门禁继续生效。

- [ ] **D5-01 先收口 D4 阻断项**：按第 3 节处理 13 项标「是」的不一致，尤其是 D4-01 旧 runner 的原始义务 ID、D4-12 全量 22 条失败、D4-02 同键 ask 预检、D4-05 基础 runtime OR 回退。
- [ ] **D5-02 测试口径裁决**：对 6 条旧断言（#1–3、#7、#19、#21）和 2 条原子撤回旧夹具/未实现路径（#6、#22）取得用户明确裁决；只允许在不放宽门禁的前提下同步契约，不能改断言把失败写成通过。
- [ ] **D5-03 环境夹具**：恢复固定 `aa9977...` 的 `/tmp/mi-pilot` 或等价受控只读环境后重跑 #4–5、#8；该环境不得作为代码修改的替代。
- [ ] **D5-04 代码集成**：修 `rd09_trial.py:4215`/`expansion_trial.py:3872` 的原始义务 ID 传递并重跑全量双模；保留 L3-D14 精确 ID、原失败和冻结约束。
- [ ] **D5-05 独立证据补全**：独立复验 F-D2-07（无上游原始权限的依赖消费）、G-02/G-03/G-06/G-07/G-08/G-09/G-10/G-11；补 G-07/G-09/G-11 及 F-D2-07 的仓内定点测试；独立重跑 L1-D03 预批准撤回路径。
- [ ] **D5-06 语义/协议缺口**：RR:D-03 同键 `ask` 复用与 `GAP_NOT_NEEDED`、OR 基础入口首项回退、OR 新终态/凭证的正式设计登记、NE:D-04 目标 `row_kind`/版本迁移、L3-D02 `CANCELLED`、已有子节点 `retain/replace/remove` 修订（或明确排除出 D5 范围）。
- [ ] **D5-07 血缘与外部数据治理**：NE:D-13 外部 benchmark「只补充」、保留集登记、生产 LineageRegistry 服务、历史包用途迁移和独立验证；另按用户顺序完成紧随 D4 的 **ds 过拟合 + 外部数据审计单**，不得跳过。
- [ ] **D5-08 文档与报告更正**：在 D1 原表后追加 123 条新计数与 44 项新计数，D2 追加 CA/F-D2 后续状态，设计五文档追加 12 项裁决与 OR 终态登记；将测试分母统一为实际 2282（保留历史 460/564 原数）；不得改写历史报告原文。
- [ ] **D5-09 真实门禁仍关闭**：G-04 live FIM/Git/隐藏 oracle、G-05 正式 AI Review/G4/InstallationRegistry、G-06 正式来源许可/污染/权限、G-12 真实教师样本与预算、正式训练/导出（CA-10）均保持未批准/关闭；OR `model.quality_score_assist` 保持未覆盖，不得追认。
- [ ] **D5-10 用户报批**：在以上清单与紧随其后的 ds 审计完成后，另行向用户提交真实试生产范围、provider/路由、任务批次、调用/费用上限、停止/恢复/数据用途和审批回执字段；本报告不填额度数字、不代替用户决定。

## 8. 证据索引与复核口径

- **本轮唯一新增文件：** `reports/data_factory/D4_FOUR_WAY_RECONCILIATION_20270102.md`。未改 `data_factory/`、`tests/`、`docs/`、`configs/`、既有报告或冻结文件；未暂存/提交/推送；未使用 `git add -A`；未读 `.env`/密钥；未切代理；未跑全量测试；未调用真实教师。
- **设计/真源证据：** `docs/research/CORE_INVARIANTS.md:9-44`、`CORE_ACCEPTANCE.md:17-75`、`CORE02_ROLE_CONTRACT.md:24-30,66-68,117-126,198-225,239-260,360-382`、`SCHEMA_RESPONSIBILITY.md:463-604,617-628`、`TASK_QUEUE_PRODUCTION_BOUNDARY.md:25-52,92-116,134-152`、`docs/decisions.md:87-104`。
- **报告缩写对应：** `FIX1`=`reports/data_factory/FIX1_P01_FD20304_20270101.md`，`FIX2`=`FIX2_FD206_20270101.md`，`FIX3`=`FIX3_FD201020507_20270101.md`，`FIX4`=`FIX4_FD20809_20270101.md`，`FIX5`=`FIX5_G_RULINGS_20270101.md`；`CORE06`=`CORE06_REVALIDATION_20270102.md`，`CORE07A`=`CORE07A_RECOVERY_FIX_20270102.md`，`CORE07B`=`CORE07B_EXPORT_INTERFACE_20270102.md`，`CORE08`=`CORE08_REVALIDATION_20270102.md`，`CORE09C`=`CORE09C_FIX_20270102.md`，`CORE10`=`CORE10_REVALIDATION_20270102.md`（均在 `reports/data_factory/` 下）。
- **实现证据（关键入口）：** `data_factory/recursive_runtime.py`、`recursive_production.py`、`node_graph.py`、`node_export.py`、`role_schema.py`、`lineage_registry.py`、`failure_attribution.py`、`legacy_entries.py`、`scoring_material.py`、`task_constructor.py`、`recursive_scoring.py`、`recursive_primitives.py`、`or_selection.py`、`root_verification.py`；具体行号见第 2、3、6 节。
- **测试/双模日志：** `reports/data_factory/runs/core10-fulldual-20270102/normal.log:259-261`、`optimized.log:262-264`、`status.txt`（两模 exit=1，2027-01-02 09:36–12:32 +08:00）、`frozen-diff.txt`（0 bytes）。定向/复验：`runs/core10-20270102/checks.json`、`targeted-normal.log`、`targeted-optimized.log`、`mutation/mutations.json`、`evidence/`（42 场景、4160 个文件、约 48 MiB）、`runs/core06-20270102/`、`core07a-20270102/`、`core07b-20270102/`、`core08-20270102/`、`core09c-20270102/`、`fix5-20270101/`。
- **报告链证据：** `D1_CLOSURE_MATRIX_20270101.md`（原表 29-40、44 项 247-254/311-319、裁决追加 533-550）、`D2_CORE05_REVALIDATION_20270101.md`（36-43、437-470）、`FIX1..FIX5`、`CORE06..CORE10`；CORE10 结论的限定范围见其 9-30、203-233 行。
- **只读辅助核对：** 本轮对当前冻结路径执行 `git diff --exit-code`（exit 0）；对 3 个三开关做源码 `rg`（无 true 赋值）；以只读 SQLite 扫描 524 个 `index.sqlite`（437 个含 `recursive_tasks` 的库全部位于 fix5/core* 离线证据目录）；对 CORE10 的 `t1_l2_direct` Store 在 `/tmp` 只读生成一次诊断导出（`receipt_count=1,row_count=1,calls=1`，三开关 false），未改仓库文件。
- **统计口径限制：** 22 条失败以 unittest 的逐条 FAIL/ERROR 记录（含 subtest）计；若按唯一测试方法名折叠则为 11 个方法。D1 的「部分实现」是本报告新增的显式区分，不修改 D1 原表；D4 计数是当前工作树的保守对账结果，不等于独立审查者已签发 123/44 新矩阵。所有「通过」均限定于报告载明的离线/受守卫范围，未签发正式生产、训练资格或 CA-10。
