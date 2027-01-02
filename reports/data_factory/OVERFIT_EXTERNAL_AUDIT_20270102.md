# Minari 过拟合与外部数据审计（2027-01-02）

2027-01-02 · 审计执行者（DeepSeek）· 只读审计报告
审计基线：`3bc5a75ca22ed33306d56786b705cdb2b527d488`（main）+ 工作树既有未提交修复①–⑤、A/B/C 与 D4 对账改动；审计对象：
- `docs/research/OVERFIT_RISK_DISCUSSION_20270102.md`（下称“过拟合讨论”，323 行）
- `docs/research/EXTERNAL_NATIVE_DATA_ALIGNMENT_RESEARCH_v0.1.md`（下称“外部研究 v0.1”，576 行）
- 对照：`reports/data_factory/D4_FOUR_WAY_RECONCILIATION_20270102.md`、`CORE10_REVALIDATION_20270102.md`、C4/C5/C6/C7/A6 报告与实际代码。

> **边界声明。** 本单只审计给意见，不改代码、不改两份审计对象原文、不改设计文档，不暂存、不提交、不推送；未使用 `git add -A`，未读取 `.env`/密钥，未调用真实教师/模型，未切代理节点。`training_eligible=false`、`production_enabled=false`、`formal_export=false` 均保持；冻结 BIR/BCS/Primitive/Validator/coverage 口径未改。本单只新增本报告和 `reports/data_factory/runs/overfit-external-audit-20270102/` 下的只读核对工件。

## 0. 结论先行

**总判定：两份文件的研究方向有价值，但不能按原文直接作为正式生产前基线。核心过拟合缺陷尚未补齐，外部数据路线也尚未具备进入正式生产的工程条件。**

1. **过拟合问题不是 MVP 迭代项。** 至少七类缺陷仍需在正式生产/训练导出前补齐：任务意图与行为语义分布缺失；独立 L2 行为/执行锚点数据分支缺失；失败轨迹的归因、留档、分母与成功/失败配对不完整；血缘的外部 benchmark/保留集、切分策略、近重复与历史迁移未闭环；难度/训练价值/有效性实测闭环未实现；题目测试充分性变异门禁缺失；多教师与风格多样性没有机制和度量。它们会直接造成生产数据分布偏斜，不能用“先生产再迭代”替代。
2. **D2 状态不能照抄旧表，也不能写成“全部已修”。** `CORE10_REVALIDATION_20270102.md:10-22` 记录 CA-01..09 在离线受守卫范围 9/9 通过；但 `D4_FOUR_WAY_RECONCILIATION_20270102.md:8-15,43-58` 仍判四路未完全一致、列出 13 项阻断 D5 的不一致，全量双模仍有 22 条同一批保留失败（`reports/data_factory/runs/core10-fulldual-20270102/normal.log:259-261`、`optimized.log:262-264`）。两文件引用的 D2 CORE-05（`D2_CORE05_REVALIDATION_20270101.md`）是 `3bc5a75` 的历史表，必须改为“CORE10 离线受守卫通过 + D4 未完全收口”的双重口径。
3. **血缘与角色监督视图是“已落地接口、尚未成为正式训练闭环”。** `data_factory/lineage_registry.py:185-1000`、`data_factory/node_export.py:2648-3576` 已实现内部 SQLite 血缘登记、冲突拒绝、受守卫角色行导出、审计/角色分离与 fail-closed 消费；但 `D4-08/D4-09`（D4:50-51）指出目标 A6 行枚举、外部 benchmark/保留集、生产历史迁移未完成；本审计另确认 `node_export.split_for_group` 仍是 10 桶魔法切分（`node_export.py:164-170`），且没有设计要求的 `split_policy/min_groups` 分配器（`CORE02_ROLE_CONTRACT.md:288-290`）。
4. **OR 选择已与策略解耦，但工程质量评分辅助未接通。** `data_factory/or_selection.py:22-43` 把唯一候选、资源策略、L1/L2 决策和 `model.quality_score_assist` 登记为不同策略；`model.quality_score_assist.implemented=False`（:31-34），无依据多候选返回 `STRATEGY_UNCOVERED`（:272-280），CORE10:149 与 D4-07 一致。C4 的局部多候选/评分（`recursive_scoring.py:112-127,144-293`）不能冒充 OR 评分辅助，后续接线必须另立策略/审批。
5. **模型选型以 `docs/research/MODEL_SELECTION_AND_RESIDENCY.md:3,24-29,65-67` 为准。** L1 首选 Granite 4.2 8B，Qwen3.5-9B 同台竞争；L2 是单一基座 Qwen3.5-4B，用教师 Qwen3.8-27B 数据、按 StepCodeReasoner 方法微调，Ouro/CodeReasoner 降为历史候选对照。过拟合讨论:256-258 只写了 L1 更新，漏了 L2 现状；外部研究 v0.1:335-345 仍按 Ouro 与 Qwen3.5-4B 同台候选来写，必须更新。
6. **“14 个真实仓库源、五语各 12 目标复审通过”与仓库证据冲突。** `docs/REAL_REPO_APPROVED_SOURCES.md:3-7` 确列 14 个批准源，但 60 个目标只覆盖 13 个仓库（Flask 0 个，`P1_05_PY_SAMPLING_20261229.md:8-14,291-292`）。五语各 12 个目标都有“目标级隔离测试”证据（`P1_05_GO_SAMPLING_20261229.md:8-12`、`P1_05_JA_SAMPLING_20261229.md:8-15`、`P1_05_PY_SAMPLING_20261229.md:8-16`、`P1_05_RS_SAMPLING_20261229.md:5-15`、`P1_05_TS_SAMPLING_20261229.md:13-17`），但各报告和 JSON 明写候选未经人工复审（`P1_05_GO_TARGETS_20261229.json:1031`、`P1_05_TS_TARGETS_20261229.json:976`、`P1_05_RS_TARGETS_20261229.json:1223`）；C7 重评 60/60 为 `PRESERVED_TARGET`，`actual_shape=UNKNOWN`、`split=UNKNOWN`，每行缺失 `reviewed_mask/dependency_receipt/behavioral_verification/lineage_split`（`task_constructor.py:688-708`；本审计只读计数 60/60）。因此只能登记为“五语各 12 个候选目标已生成并通过目标级隔离测试；60/60 经 C6/C7 重评一致”，不能写成人工复审通过或可训练。
7. **15 条固定模板轨迹是 15 次运行、10 道不同题。** `CORE_AUDIT_20261230.md:7-9` 原文为“EXP-10 首轮 10 次与修复重跑 5 次，共 15 次任务运行、10 道不同题”，全部是固定模板控制；不能写成 15 道独立题或自主监督。当前 15 条轨迹、30 条 L1 行均以 `fixed_template_control` 隔离（`node_export.py:987-1043`；`FIX5_G_RULINGS_20270101.md:44`），不进入正向候选。
8. **外部数据路线必须与核心过拟合修复解耦。** 外部数据研究 v0.1 中的 E/B/N 配比、能力配额、T0–T3、Bridge Sampler、Training Representation Normalizer、External Adapter/Source Registry 目前均未实现（代码检索无对应模块；`training_consumption.py:128-139` 仍要求旧 `prompt/completion` 八视图）；外部许可证表也没有逐源法律实证，CodeAlchemy 的 NOTICE/第三方权利尤其不能默认放行。即使最终采用更优雅的外部方案，核心工厂的过拟合与血缘门禁仍必须先补；若采用外部路线，还必须另过许可、血缘、provenance 与真实桥接 rollout 门禁。
9. **交付口径：** 本报告给出两份文件的逐节审计表、按迁移成本排序的正式生产前必须清单、错误轨迹/题型来源/外部数据三专节，以及需用户裁决的选项与代价。结论不是 D5 放行，不签发 CA-10，不追认 OR 评分辅助、保留失败、真实教师、正式生产或正式训练。

## 1. 基线、锚点核实与冲突登记

### 1.1 审计范围与方法

- 只读检查：代码、设计文档、既有报告、既有全量日志与只读计数脚本；没有修改仓库实现、配置、测试或审计对象原文。
- 本审计**未重跑**耗时全量双模（既有日志显示约 87/88 分钟每模；本轮无代码改动，不重复消耗时间）；使用已有日志与 D4 的逐条失败表，并对可机械核对的目标计数、C7 缺件、许可证表达式、OR 策略和导出门禁做了只读复核。
- 全量双模的事实一律限定为“既有日志记录”，不是本轮新跑通过；`frozen-diff` 已只读重算为 0 字节（`reports/data_factory/runs/core10-fulldual-20270102/frozen-diff.txt`；本轮 `git diff --exit-code -- behavior_proto schemas configs data_factory/scorer.py data_factory/adapters/validator.py data_factory/common/schema.py docs/protocol-bir-bcs.md` 退出 0）。
- 未读 `.env`、密钥值或其他凭证；未调用真实教师/学生/外部 API；未切代理。外部来源的许可结论均为“研究提案/待独立清权”，不是法律意见，也不是仓库已批准事实。

### 1.2 现状锚点核实表

| 锚点 | 核实结果 | 证据 |
|---|---|---|
| CORE-10 CA-01..09 离线受守卫范围 9/9 | **属实，但仅限离线受守卫范围。** 报告记录通过 9、不通过 0、未证实 0；不签发 P0/正式生产/CA-10。 | `CORE10_REVALIDATION_20270102.md:9-30`；CORE10 原始工件 `reports/data_factory/runs/core10-20270102/checks.json`、`stats.json`、`mutation/mutations.json` |
| 全量双模常模 2282 项 14F/8E/1skip；-O 2282 项 15F/7E/1skip；同一批 22 项保留失败；frozen-diff 为空 | **日志属实，但不能写成全绿。** 两模均 exit=1；D4 将 22 条记录（含 subtest）分类为环境 3、旧断言 6、真实集成缺陷 11、设计未实现/旧夹具冲突 2；没有追认、没有放宽断言。 | `reports/data_factory/runs/core10-fulldual-20270102/status.txt:1-5`、`normal.log:259-261`、`optimized.log:262-264`、`frozen-diff.txt`（0 字节）；`D4_FOUR_WAY_RECONCILIATION_20270102.md:60-87` |
| D2 阻断已修 | **过度概括。** D2 旧表的若干 CA 阻断在 CORE10 离线受守卫范围已关闭；但 D4 仍列 13 项阻断 D5 的不一致，且真实集成/全量双模仍有失败。 | `CORE10_REVALIDATION_20270102.md:10-22`；`D4_FOUR_WAY_RECONCILIATION_20270102.md:8-15,39-58`；D4-01/02/03/04/05/12/14 |
| NE:D-13 血缘与角色监督导出视图已落地 | **部分属实：内部隔离接口与受守卫导出视图已落地；正式闭环未完成。** `LineageRegistry` 支持 source/family/task/component 锚点、train/validation/test 冲突拒绝、摘要读回与同源跨 root/语言归组；受守卫角色视图生成 10 行/10 调用并拒绝 formal。仍缺外部 benchmark-only、保留集服务、历史迁移、目标 A6 行枚举和 `split_policy`。 | `lineage_registry.py:19-25,185-1000`；`node_export.py:2648-3576`；`CORE10_REVALIDATION_20270102.md:20,143-150,214`；`D4_FOUR_WAY_RECONCILIATION_20270102.md:32,50-51,177-179` |
| OR 选择与策略解耦已实现，评分辅助未接通 | **属实。** 唯一合法候选、资源策略、L1/L2 决策已实现；无依据多候选安全停止为 `STRATEGY_UNCOVERED`；`model.quality_score_assist` 固定 `implemented=False`。 | `or_selection.py:22-43,151-184,248-280`；`recursive_runtime.py:885-966`；`CORE10_REVALIDATION_20270102.md:29,140-150`；`D4_FOUR_WAY_RECONCILIATION_20270102.md:47,49` |
| L1 Granite 4.2 8B 首选、Qwen3.5-9B 同台候选；L2 单基座 Qwen3.5-4B 用 Qwen3.8-27B 数据按 StepCodeReasoner 方法微调 | **模型真源属实；两份审计对象更新程度不同。** 选型文档已明确 L1/L2 现行方案；过拟合讨论只写了 L1 更新；外部研究 v0.1 的 L2 段仍是 Ouro/Qwen 同台候选旧口径。 | `MODEL_SELECTION_AND_RESIDENCY.md:3,24-29,65-67,223-235`；`MODEL_AND_TRAINING.md:16-17`；过拟合讨论:256-258；外部研究 v0.1:333-345 |
| 14 个真实仓库源已批准 | **批准清单属实，但目标覆盖不是 14 个。** 清单 14 个来源（GO 3、Rust 3、Java 3、TS 2、Python 3）；60 个目标 JSON 只出现 13 个仓库，Flask 0 个目标。 | `docs/REAL_REPO_APPROVED_SOURCES.md:1-7`；`P1_05_PY_SAMPLING_20261229.md:8-14,291-292`；本审计只读计数 60 行中 13 个唯一 repo |
| 五语各 12 目标“复审通过” | **与仓库证据冲突，见 1.3 C-01。** 仓库证据只支持“目标级隔离测试已跑 + C6 回填 60/60 + C7 重评 60/60 PRESERVED_TARGET”，不支持“人工复审通过/可训练”。 | `P1_05_GO_TARGETS_20261229.json:1031`；`P1_05_TS_TARGETS_20261229.json:976`；`P1_05_RS_TARGETS_20261229.json:1223`；`P1_05_PY_SAMPLING_20261229.md:260-261,291-298`；`P1_05_JA_SAMPLING_20261229.md:300-304`；`task_constructor.py:688-708`；`C7_TARGET_REASSESSMENTS_20270101.jsonl`（60 行全缺四件套） |
| 生产权限关闭 | **属实。** 导出/运行时/配置边界均保持 false；不把本审计理解为开放任何正式门禁。 | 三开关源码与 D4 §6.4（D4:168-173）；`node_export.py:65-69,3280-3283,3402-3412`；`recursive_production.py:299-307` |
| 15 题固定模板轨迹隔离 | **数量措辞需修正：15 次运行、10 道不同题。** 15 次 EXP-10 运行全部固定拓扑（6 节点、深度 2），30 个 L1 行全部隔离；无真实自主分解训练资格。 | `CORE_AUDIT_20261230.md:7-9,49-80`；`C1_LEGACY_ENTRY_AUDIT_20270101.md:83-89`；`node_export.py:987-1043,2624-2639` |
| L1 分解监督不进正式自主分解训练集 | **设计目标属实；当前 15 条固定模板因 origin 被隔离；通用代码门禁未补齐，见 C-02。** 受守卫 finalize 只按 origin/source/PASS 判断 `supervision.eligible`，没有按 layer=L1 强制排除。 | `CORE02_ROLE_CONTRACT.md:352`；`SCHEMA_RESPONSIBILITY.md:486`；`node_export.py:1602-1618,2624-2635`；`CORE10_REVALIDATION_20270102.md:17,178` |

### 1.3 本审计登记的冲突与补充

| 编号 | 冲突/补充 | 证据与处理 |
|---|---|---|
| C-01 | 用户现状锚点写“五语各 12 目标复审通过”，但仓库没有人工复审通过证据，且把 60 个候选全部标为缺 `reviewed_mask` 等四件套。 | P1_05 报告/JSON 明写“候选/未经人工复审/等待人工复审”；C7 重评 60/60 `PRESERVED_TARGET`、`actual_shape/split=UNKNOWN`、`missing=[reviewed_mask,dependency_receipt,behavioral_verification,lineage_split]`（`task_constructor.py:688-708`）。**处理：** 本报告不照抄“复审通过”，统一改为“目标级隔离测试存在 + C6/C7 重评一致；人工复审/可训练性未证实”。是否补人工复审由用户决断（见 U-02）。 |
| C-02 | “L1 分解监督不进正式自主分解训练集”在设计和 15 条模板上成立，但代码没有对任意 `autonomous_model` L1 行的强制隔离。 | `node_export._guarded_role_finalize` 的 `eligible` 条件只检查 `origin_class == "autonomous_model"`、来源继承、PASS、row_kind != diagnostic_gap 和 group_basis；`_supervision_errors` 接受 `_ROW_KINDS[layer]` 下任意 L1 行（`node_export.py:1602-1618,2624-2639`）。**处理：** 列为必须项 M-02；当前不要宣称机制已完成。 |
| C-03 | “D2 阻断已修”与 D4 的“四路未完全一致、13 项 D5 阻断、22 条保留失败”冲突。 | `CORE10_REVALIDATION_20270102.md:10-22` 是离线受守卫范围；`D4_FOUR_WAY_RECONCILIATION_20270102.md:8-15,39-58,60-87` 给出当前工作树未收口项。**处理：** 两文件需改成“D2 旧报告已过时；CORE10 离线通过不能替代 D4 收口”。 |
| C-04 | “15 题固定模板轨迹”与审计原文“15 次任务运行、10 道不同题”不一致。 | `CORE_AUDIT_20261230.md:7-9` 明确首轮 10 次 + 重跑 5 次 = 15 次运行、10 道不同题。**处理：** 报告和任何后续统计统一使用“15 次运行/10 个来源任务”，不虚增独立题数。 |
| C-05 | D4-09 已列 NE:D-13 外部 benchmark/保留集/历史迁移未实现；本审计补充：内部切分策略本身也未按设计落地。 | `CORE02_ROLE_CONTRACT.md:288-290` 要求版本化 `split_policy`、`min_groups_per_eval` 与 `insufficient_groups`；全仓无该实现，`node_export.py:164-170` 仍是 `digest(["rd10-split-0.1", group_id]) % 10` 的固定 10 桶。**处理：** 纳入 M-11；不与 D4 冲突，是对 D4-09 的补证。 |
| C-06 | 外部研究 v0.1 的许可表未在仓库形成逐源清权证据，且仓库许可证策略与实际 manifest 有差异。 | 外部研究 v0.1:424-437 是研究表；`real_repo_fim.py:227-331` 的 allowlist 只含 `MIT/Apache-2.0/BSD-2/3/ISC/0BSD`（`configs/real_repo_fim_20261226.json:6-13`），`MIT OR Apache-2.0`、`Unlicense OR MIT` 返回 `review_required`；`P1_05_RS_SAMPLING_20261229.md:18-20` 记录 fd/serde/ripgrep manifest 正是复合表达式。**处理：** 外部许可必须先独立清权；现有单个 allowlist 不能替代外部数据许可审查。 |

**与 D4 的关系：** 本审计未发现推翻 D4 主体结论的证据；D4 的 13 项 D5 阻断、22 条保留失败、NE:D-13 外部 benchmark/保留集/历史迁移未完成、A6 目标行未迁移等均被本轮核查支持。本审计补充 C-05（内部 `split_policy/min_groups` 与固定 10 桶切分缺口）与 C-06（批准源 manifest 复合许可与当前 allowlist 的差异）；二者并列登记，不改写 D4 历史结论。

## 2. 文档一：过拟合讨论逐节审计

### 2.1 逐节审计表

列定义：**现状**为代码/报告当前事实；**差异**为原文过期处；**建议/复用**为改法与真实落点；**成本/时点**为迁移成本与正式生产前必要性；**验收/工作量**含独立验证、变异/反例思路与估算。工作量口径见 §4.1。

| ID | 原文节次与建议 | 现状（证据） | 与仓库现状差异/过期点 | 建议改法 + 复用落点 | 迁移成本 / 正式生产前 | 独立验收（含变异/反例） + 工作量 |
|---|---|---|---|---|---|---|
| O-01 | §一.1、§四 StepCodeReasoner：执行锚点、逐步监督、双层 GRPO | **未实现为数据分支。** `l2_reasoner.py`、`role_schema.py:81-96` 仅有动作级 L2；模型文档把 Qwen3.5-4B + StepCodeReasoner 方法列为训练方向（`MODEL_SELECTION_AND_RESIDENCY.md:65-67,233-235`），但没有锚点 Schema、数据生成器或训练管线。 | 原文把它写成“高度参考价值”，没有区分“方法参考”与“仓库尚未建设”；不可把教师内部不可见推理当训练原件。 | 先新增最小独立 L2 行为任务与执行锚点工件：预测先提交/固定，再运行或独立验证；只采真实可复验状态。复用 C7 `evaluate` 回调、`recursive_runtime` 的独立验证、C4 的证据纪律；SFT/GRPO 在训练获批后另开。 | 高；**最小分支必须**（M-10），完整双层 GRPO 可后补。 | 独立留出；注入“事后填锚点”“伪造中间状态”“把未执行当 PASS”“把不同实现内部轨迹当唯一答案”四类变异必须判红；工作量 4–6 ds単 / 80–160 万 tokens / 6–10 天（最小分支）；RL 另计 D-01。 |
| O-02 | §一.2 CodeAlchemy：五类数据、保留现实复杂度（不是把错误当正确答案） | **未实现。** 仓库有 real_repo_fim/real_repo_teacher 的离线代码改写/四类任务与 C7 遮蔽恢复（`real_repo_teacher.py:50`、`task_constructor.py:248-317`），没有 CodeAlchemy 五类适配或数据来源；外部许可表也未清权（`EXTERNAL...:424-437`）。 | 原文可借鉴“从同一真实源码提多种信号”，但仓库没有 CodeAlchemy 数据接入；CodeAlchemy NOTICE/第三方权利未证实，不能按“方法参考”直接导入。 | 保留为方法参考；若做试点，先只做真实仓库五类信号的本地映射（L1/L2/L3/Quality/Alignment），并把不合法/低质源码留作隔离/统计而非正答案。复用 C7 源码读取/遮蔽、`training_consumption` 分离目标；不新建第二 Runtime。 | 中；**可后补（试点）**，但若试用外部来源必须先过许可门禁。 | 版本/许可/来源缺失必须拒绝；低质/错误候选不得进正监督；目标/输入/审计字段泄漏变异判红；工作量 2–3 ds単 / 40–80 万 tokens / 3–5 天（仅本地试点）。 |
| O-03 | §一.3 CodeI/O：正向/逆向程序行为预测 | **未实现。** 仓库 L2 动作多为 `bind/plan/behavior/gap/propose/stop`（`role_schema.py:81-96`），没有“给定 I/O 反推输入条件/状态变迁”的独立数据分支；C7 只有 Python 遮蔽构造（`task_constructor.py:143-156,428-429`）。 | 原文说“非常适合 L2”，但当前 L2 数据主要从 L1 任务派生；无独立行为理解语料与预提交预测流程。 | 建最小行为题：正向状态/输出预测、逆向输入条件、状态追踪、等价/反例；先提交再执行验证；答案/执行结果只进 verifier 域。复用 C6 维度、C7 真实代码读取、C5 检索契约、C4 独立检查；不要伪装成原生递归分解。 | 中；**必须**（与 O-08 合并成 M-10 的最小集）或作为独立试验；外部 CodeI/O 仅在许可清权后用。 | 反向泄漏（把目标输出放进输入）、执行前预测被事后改写、缺证标 PASS 三类变异判红；留出未见程序族；工作量包含在 M-10，若单独本地试验 2–3 ds単 / 40–80 万 tokens / 3–5 天。 |
| O-04 | §一.4–5 SWE-smith / SWE-rebench：真实缺陷、真实 Issue/PR、测试过度约束 | **未实现为接入。** 仓库 EXP-10 的 15 次固定模板运行来自 P1-05 遮蔽目标（`CORE_AUDIT_20261230.md:7-9`），不是真实 Issue/PR 或缺陷注入；`real_repo_teacher.TASK_KINDS` 有 `completion/repair/refactor/continuation`（`real_repo_teacher.py:50`），但属旧固定角色队列，未迁入 C6/C7。 | 原文把它作为 C7 下一步方向；仓库当前没有真实 PR/Issue 容器任务导入，也没有缺陷注入生成器；不能把遮蔽题称为 SWE-smith。 | 保留为 C7 扩展方向：先做 Python 的真实缺陷注入/修复试验，记录原测试 FAIL、修复后 PASS；外部 SWE-rebench 须逐行校验 repo/commit/license 与测试环境。复用 C7 `evaluate` 与 `real_repo_teacher` 的 repo/commit 读取；不得复制 gold patch 给 L1/L2。 | 中–高；**若作为生产题源必须**，否则可后补；不能拿 EXP-10 代替。 | 注入“测试没有杀死错误补丁”“答案/gold 进入模型可见投影”“只改测试不改代码”变异；外部环境必须隔离；工作量 3–5 ds単 / 60–120 万 tokens / 5–8 天（仅本地试验，不含外部容器构建）。 |
| O-05 | §一.6–7 Magicoder / OpenCoder：真实代码种子、近重复、多来源清洗 | **部分基础、未接入。** P1-05 仅做过 token 窗口/AST 与近重复候选索引（`P1_05_PY_SAMPLING_20261229.md:14,284-298`），不是生产去重；仓库没有 Magicoder 式种子扩题或 OpenCoder 式清洗管线。 | 原文建议“引入近重复检测”，但当前 `lineage_registry.py` 只做显式锚点/边与 split 冲突，未做内容/语义近重复；`ExclusionTable` 只匹配名单/commit（`contamination.py:68-100`）。 | 先做确定性 hash + 归一化 AST/片段指纹作候选登记，近似算法只产审查线索，不自动断言同源；并入 M-11 的 LineageRegistry/审查流程。种子扩题作为外部研究，不阻塞核心。 | 中；**近重复与同族隔离必须**（M-11）；Magicoder/OpenCoder 全套方法可后补。 | 相同函数改名/跨文件/跨语言变体必须归同组或隔离；近似命中不自动放行；伪造“独立”变体必须判红；工作量含 M-11（4–6 ds単 / 80–160 万 tokens / 6–10 天）。 |
| O-06 | §二 历史 60 目标、五种语言、20/25 空格、C7 仅 Python 替身 | **部分落地。** `incompleteness.py:274-298` 将 60 个历史目标回填为 48 整函数体+12 多关联函数，20/25 空格；`C7_TARGET_REASSESSMENTS` 60/60 `PRESERVED_TARGET`、actual shape/split UNKNOWN；C7 真实构造仅 Python 离线 5 题，真实教师 0/new sample 0（`C7_TASK_CONSTRUCTOR_20270101.md:7-9,27-43`）。 | 原文称“C6/C7 已开始解决”，但没有写 60/60 实际形态仍 UNKNOWN、13/14 仓库覆盖、15 次运行只是 10 题、Python 之外未接真实构造器（`task_constructor.py:428-429`）。 | 报告必须同时报“计划形态/实际遮蔽形态/实际可训练题族”三套分母；不得因 60 行有 shape 字段就宣称覆盖 25 格。复用 C6 `distribution`、C7 `distribution_report` 和 `reassess_targets`，加入 intent/status/UNKNOWN 分解。 | 低–中；**必须**（文档与分布门禁，M-01/M-04）。 | 校验分母与空单元格；把 UNKNOWN 擅填为已知、把重复运行计作新题、把目标级测试写成人工复审三类变异判红；工作量 1–2 ds単 / 20–40 万 tokens / 2–3 天（口径与报告）。 |
| O-07 | §三 工程任务意图与行为语义多样性：8 类意图 + 行为维度，软目标不写死拓扑 | **未实现。** `incompleteness.DIMENSIONS` 仅 `completion/semantic/context/dependency/atomicity/difficulty`（`incompleteness.py:13-15`）；`task_constructor.distribution_report` 只按语言×shape 与 C6 维度汇总（`task_constructor.py:711-755`）。旧 `real_repo_teacher.TASK_KINDS` 只有 4 类且是旧队列（`real_repo_teacher.py:50`）。 | 原文是明确建议，但仓库没有 intent/行为语义字段或分布统计；不能把 shape 变化当工程意图覆盖。 | 先加 sidecar 元数据与报告（不改路由）：intent（功能/bugfix/补全/重构/API兼容/测试/性能资源/配置依赖）+ 行为语义（状态/异常/数据转换/生命周期/资源/副作用/边界/模块依赖），缺证 UNKNOWN；软目标只监控不强制 Cartesian。复用 C6/C7 报告；后续如要强制门禁再改设计。 | 中；**必须**（M-04），至少软统计与发布报告。 | 独立留出按 intent/behavior 检查分布；把 shape 当 intent、把空单元格硬填、用 intent 写死拓扑三类变异判红；工作量 2 ds単 / 35–70 万 tokens / 2–4 天。 |
| O-08 | §四 独立 L2 程序行为理解数据 + 三类监督 + 预测先提交后验证 | **未实现。** 没有独立 L2 行为任务生成分支；C7 仅 Python 离线构造，且真实 C7 教师 0；L2 现有证据来自全链路工单（`C7_TASK_CONSTRUCTOR_20270101.md:7-9,50-53`；`NODE_EXPORT` 角色行由运行时调用生成）。 | 原文是研究建议；仓库没有 `BIR/BCS` 解释器或完整行为 Predicate 数据；不能声称“已有独立 L2 分支”。 | 建最小分支：行为预测/状态追踪/等价/反例/未见组合；每类含公开契约、可见事实、执行/独立验证原件、预测时间戳和 verifier 域；保存构造来源，不冒充原生角色行。复用 `task_constructor` 的独立评估回调、`role_schema` 动作、`recursive_runtime`/`l3_composition` 验证与 C4 评分；完整 BIR 解释器不做前置。 | 高；**必须**（M-10 最小分支），完整过程监督/RL 后补。 | 独立留出与留出题族；注入“用未来代码/输出回填预测”“把参考实现当可见事实”“把执行结果放回输入”必须判红；工作量 4–6 ds単 / 80–160 万 tokens / 6–10 天。 |
| O-09 | §五 成功轨迹幸存者偏差；保留失败/反馈/再生成；失败归因 | **部分。** Store 持久化事件、`failure_attribution.py:10-85` 做可信来源到角色/DIAGNOSTIC 的路由，`recursive_runtime.py:527-539` 与 `l3_composition.py:1236-1240,2067-2071` 接入；`node_export.py:1047-1072` 区分 UNKNOWN/停止/本地 FAIL。但无统一失败分母、失败配对、导出视图或专门测试；通用 runtime 异常传 `evidence_refs=()`。 | 原文说 D2 仍有入口/反馈阻断，现只对离线受守卫路径成立（CORE10），D4 仍有集成/保留失败；不能把“保留失败”写成已可训练，也不能把 FAIL 当自动负样本。 | 建 failure ledger（attempt/状态/归因/证据/终态/未启动分母），失败原件按隔离视图保留；只有独立本地 FAIL 可标 `negative_local_failure`；UNKNOWN/预算/中断/协议/AI Review 绝不入负样本。复用 Store、`failure_attribution`、`node_roles` 与 `outcome` 标签；配对/偏好数据另立审批。 | 中；**必须**（M-03 统计与留档），配对偏好/RL 可后补。 | 独立变异：UNKNOWN→负样本、预算停止→FAIL、基础设施→模型错、AI Review→L1 派发、缺证据仍归因等全部必须判红；工作量 2 ds単 / 35–60 万 tokens / 2–4 天。 |
| O-10 | §六 血缘/近重复/跨层污染、Primitive 评测隔离 | **部分。** `lineage_registry.py:19-25,185-1000` 有内部血缘与 split 冲突；`node_export.py:143-161,2648-3576` 接入；`contamination.ExclusionTable` 只匹配名单/commit。未做外部 benchmark-only、保留集登记/迁移、语义近重复、Primitive 评测冻结快照与评测来源隔离。 | 原文称“C7 有规范仓库血缘分组，旧 node_export 只按 root”；现在旧路径只是无锚点 fallback，真实路径有 LineageRegistry，但外部/保留/切分策略仍缺（C-05）。 | 把 anchor 作为必填来源；LineageRegistry 增 `benchmark_only`/reserved 策略与版本化 `split_policy`；评测时冻结 Primitive catalog 快照；外部 benchmark 家族全角色/派生/Primitive 禁入训练。复用 C5 snapshot、ExclusionTable、LineageRegistry、node_export；不新建另一套分组。 | 高；**必须**（M-05/M-11）。 | 跨语言/跨 run/同题变体必须同组；benchmark/reserved 进 train、训练组转 test、Primitive 从评测抽取进检索库必须判红；篡改血缘摘要拒绝；工作量 M-11 + M-05 共 6–8 ds単 / 110–220 万 tokens / 8–13 天。 |
| O-11 | §七 教师偏差、不同合法分解/方案、多教师抽样、未选不标负 | **部分。** 生产 Runtime 固定单一 `expected_model`（`recursive_production.py:296-307,335-360`），无多教师策略；C4 保留未选候选 `negative_sample=False` 且 `choose` 只在独立 PASS 中排序（`recursive_scoring.py:112-127,288-293`）；OR 选择已与策略解耦（`or_selection.py:22-43`）但评分辅助未接。 | 原文未写 OR 与 `model.quality_score_assist` 现状；多教师机制不存在，不能把 C4 未选保全等同于多教师交叉评价。 | 加 teacher policy/可注入的评分配置（离线先做多策略/多温度/多候选分布报告），统计分解粒度、组合偏好、候选路径与未选合法方案；允许独立交叉评价但不得把未选当负例。复用 C4、OR、Runtime 的 teacher policy 与 Store；真实多教师调用按预算另批。 | 中；**必须机制/诊断**（M-08），全量多教师训练可后补。 | 独立对照：改变候选顺序/温度/教师来源不得改变硬验证与选择规则；未选不得标负；`model.quality_score_assist` 未实现时无依据多候选必须 `STRATEGY_UNCOVERED`；工作量 1–2 ds単 / 25–50 万 tokens / 2–3 天。 |
| O-12 | §八 难度、训练价值、有效性实测闭环 | **部分。** `incompleteness.py:52-55` 有四个难度槽；`task_constructor.py:541-542` 强制 `teacher_measured/student_measured=UNKNOWN`；60 个回填目标 540 个标量 UNKNOWN（`C6_INCOMPLETENESS_ROUTING_20270101.md:91`）；无训练价值/有效性字段。 | 原文说 C7 两个实测 0，仍属实；但需要补“C6 有字段不等于有测量”，且没有 ingestion 把独立实测写回；不能按难度写死拓扑。 | 加测量 ingestion（执行 ref/量规/结果/耗时/token/独立 verifier），区分 difficulty、training_value、validity；缺证保留 UNKNOWN，不因预估或 shape 推实测。复用 C6 `MEASUREMENT`、`requirement_origin.reassess`、C4 校准格式；先做机制，再做真实学生校准批次。 | 中；**必须机制**（M-06），完整动态采样可后补。 | 伪造实测/缺执行/缺 rubric/以 shape 代替难度四类变异判红；独立样本重评估与旧值并存；工作量 2 ds単 / 40–70 万 tokens / 2–4 天（不含真实训练成本）。 |
| O-13 | §九 验证测试充分性、轻量变异测试 | **未实现为训练题目门禁。** C7 只检查 original PASS、masked FAIL、restored PASS 与隔离区域 FAIL（`task_constructor.py:497-513`）；现有工程门禁变异探针不是题目测试充分性（`C7_TASK_CONSTRUCTOR_20270101.md:61-77` 是构造器自身变异）。 | 原文的提醒准确；仓库没有“候选实现有语义错误但测试仍 PASS”的自动门禁；仅按三路行为校验会产生假正例。 | 复用 C7 的 `evaluate` 回调，定义题目级小变异集（删除分支、边界改动、异常传播、顺序/稳定性、缺副作用）；每个语义变异必须导致测试 FAIL；无法语义判定的保持 UNKNOWN/不作为可发布题。不要用工程变异替代。 | 中；**必须**（M-07）。 | 独立注入一个语义错误候选若仍被原测试 PASS，任务必须判红/拒绝；变异必须可复现、原字节恢复；工作量 2–3 ds単 / 45–90 万 tokens / 3–5 天。 |
| O-14 | §十 Primitive 检索环境：排名扰动、难负例、无匹配、未见组合 | **部分。** C5 有 Top-N、三值判定、独立 Retriever 导出、曝光对账（`recursive_primitives.py:32-67,365-429`；`C5_PRIMITIVE_RETRIEVAL_NOMINATION_20270101.md:17-22`）；`retrieval_v012.py:625-718` 有 BM25/过滤/审计，但没有受控的排名扰动、名称相似不兼容、无匹配、未见组合评测套件。 | 原文的机制目标未实现；C5 现有探针只验证召回/三值/未选不标负，不足以证明模型不依赖“第一条推荐”。 | 做独立 eval harness：候选顺序置换、正确项降位、难负例（名称相似但契约不兼容）、多合法项、无匹配、信息不足；报告选择质量而非调用数。复用 C5 snapshot/retrieval evidence 与 C4；训练课程后补。 | 低–中；**必须评测集**（M-05），训练课程可后补。 | 排名第一伪造/顺序置换必须改变模型行为的反例；无匹配被强行选择判红；未见组合留出；工作量 2 ds単 / 30–60 万 tokens / 2–3 天。 |
| O-15 | §十一 各层需补数据清单（L0/L1/L2/L3/Retriever/Quality/Alignment） | **多为缺口。** L0 有恢复/工具/停止动作（`role_schema.py:102-105`、`C6`/`l0_recovery`），L1 有分解/修订，L2 有动作与反馈，L3 有局部实现（旧路径固定模板多、真实 C7 0），Quality/Alignment 有 C4 局部评分（`recursive_scoring.py:14-17,144-293`），但无单独错误恢复/陌生 API/等价质量/需求差异的生产采样配额；`training_consumption` 未接受守卫角色行。 | 原文清单是方向，不是现状；不能把 L1/L2/L3 模板行当补齐数据；L0 只应内化条件化风格（`docs/decisions.md:71`）。 | 用 soft target + 报告逐层核对，不强制配额；优先补 L1/L2 的失败/反馈/未选、L3 真实修复/重构、Retriever 难负例、Quality/Alignment 反事实；复用 `recursive_scoring`/`scoring_material` 配对结构（仅 verified pair）。 | 中；**按条目分阶段**：核心失败/意图/测试门禁必须，其余可后补。 | 每层分母与有效监督 token 对账；未选/UNKNOWN 不得标负；缺失不静默回填；工作量已拆分进 M-03/M-04/M-10，不在本行重复计。 |
| O-16 | §十一末尾 L1 Granite 4.2 8B / Qwen3.5-9B；同组独立留出比较 | **L1 已写入真源，L2 未写。** `MODEL_SELECTION_AND_RESIDENCY.md:24,29,63` 与 `MODEL_AND_TRAINING.md:16-17` 明确 L1 与 L2 现行方案；过拟合讨论:256-258 只有 L1；`MODEL_SELECTION...:223-226` 把 Ouro/CodeReasoner 降为历史对照。 | 原文缺少 L2 单基座 Qwen3.5-4B + Qwen3.8-27B 教师数据 + StepCodeReasoner 方法；也需说明“没有已验证学生实验，模型均为暂定候选”。 | 在 §十一补 L2 一行及同台指标；L1 比较以独立留出、目标量化、同预算为准，不以 HumanEval 定案。复用模型选型文档与 CA-10 实验计划；数据工厂不因选型改冻结协议。 | 低；**文档必须更新**（M-01），模型对比实验可后补。 | 检查两文档是否仍出现旧 L2 口径；对照实验必须原始 trace/同预算；工作量 0.5 ds単 / 8–15 万 tokens / 0.5–1 天（文档同步）。 |
| O-17 | §十二 实施范围与优先级（D2 修复、A6 血缘/角色/loss mask/训练门禁、隔离旧夹具） | **部分过期。** CORE10 离线受守卫通过、15 条固定模板已隔离；D4 仍列 13 项 D5 阻断、22 条保留失败；A6 目标行/正式消费者/外部 benchmark 仍未实现（`D4:39-58`；`D4-08/09/10/11`）；`loss_policy` 仍是 `loss_applicable=False`（`node_export.py:1006-1015`）。 | 原文把 D2 当当前阻断，把 A6 全部写成未完成，未反映 NE:D-01/D4/CORE10 的部分推进；也不能反过来写成已闭合。 | 把优先级改为：先清 D4 阻断与核心 M 清单，再做外部数据研究；正式生产保持关闭；不新增平行 Runtime。复用 D4 的 D5 前置分类和本报告 §4。 | 低；**必须**（M-01/M-09）。 | 用 D4 的 22 条失败与 13 项阻断逐项对照，不得只报“测试通过数”；工作量 1 ds単 / 15–30 万 tokens / 1–2 天（含两文档更新）。 |
| O-18 | §十三 核心思想：不是堆相似正确工单，而是真实多样性与独立监督 | **方向与仓库设计一致。** 但当前可发布的真实自主题/有效监督 token 仍少（C7 真实 0、C6/C7 实测 UNKNOWN、真实教师 0），不能用模板行数或目标计划行数代替。 | 无代码冲突；需要把“独立题族/有效监督 token/验收分母”落成指标，而非口号。 | 把“独立 family 数、真实构造数、有效 loss token、失败/UNKNOWN 分母、来源/意图覆盖、学生迁移”作为报告一级指标；复用 C6/C7/NodeExport 分母与 LineageRegistry。 | 低；**必须加入指标口径**（并入 M-01/M-04）。 | 以 family/role/状态分组重算；禁止用同一 family 多派生虚增独立样本；工作量含 M-01/M-04。 |

### 2.2 过拟合讨论必须更新的具体位置

1. **§一**：区分“论文/方法参考”与“仓库已实现”；补充 CodeAlchemy/StepCodeReasoner 等来源未清权、未接入；不要把未验证的教师内部 CoT 当标签。
2. **§二**：把 60 个历史目标写成“13/14 批准源、20/25 空格、60/60 实际 shape/split UNKNOWN”；补充 Flask 0、目标级测试≠人工复审、15 次运行=10 道不同题。
3. **§五**：删除“最新 D2 仍阻断”的单一口径，改为“CORE10 离线受守卫 CA 9/9 + D4 仍有 13 项阻断 D5、22 条保留失败”；说明失败归因目前只有路由原语，尚缺统一分母/配对/留档。
4. **§六**：把“旧 node_export 只按 root”改成“LineageRegistry 与受守卫视图已落地内部接口，但 `split_for_group` 10 桶旧策略、外部 benchmark/reserved/历史迁移、语义近重复和评测 Primitive 冻结仍缺”；增补 C-05。
5. **§七/§十一**：补 OR `model.quality_score_assist` 未接通、C4 不能冒充评分辅助；补 L2 单基座 Qwen3.5-4B + Qwen3.8-27B 教师数据 + StepCodeReasoner 方法；注明真实模型未验、无正式训练。
6. **§八/§九/§十**：把“建议”改为带验收门禁的必须机制（若用户按 2027-01-02 定调）；补充 C6 540 个 UNKNOWN、C7 实测 0、测试充分性只能用题目级变异验证。
7. **§十二与参考文献**：优先级同步 D4 与本报告 M 清单；脚注中的 D2 20270101 链接保留为历史快照，但新增 CORE10/D4 当前状态引用，避免读者把 3bc5a75 的 D2 表当现状。

## 3. 文档二：外部数据研究 v0.1 逐节审计

### 3.1 逐节审计表

| ID | 原文节次与建议 | 现状（证据） | 与仓库现状差异/过期点 | 建议改法 + 复用落点 | 迁移成本 / 正式生产前 | 独立验收（含变异/反例） + 工作量 |
|---|---|---|---|---|---|---|
| E-01 | §0 双向对齐、任务桥接、统一角色视图、按能力采样、全角色同源隔离 | **未实现为外部路线。** 现有的是内部 `ProductionRuntime`/`role_schema` 的局部投影（`role_schema.py:122-133`、`recursive_production.py:666-786`）、受守卫角色视图与 LineageRegistry；没有外部数据入口、桥接采样器或外部/原生共享 renderer。 | 原文原则正确，但代码中“统一角色视图”只有隔离导出版，不是可用于训练的统一表示；不能把协议兼容写成能力已经迁移。 | 把“外部路线”列为独立研究轨道：先完成核心过拟合门禁，再做受许可的外部试点；新增能力必须是 adapter/normalizer/sampler，不建第二 Runtime。复用现有 Runtime/Validator/Store/LineageRegistry；外部知识只进隔离候选。 | 高（整条路线）；**外部数据不是核心生产必需**，若采用则先过 M/条件门禁。 | 机械混合（无 bridge）的对照必须记录；风格/来源分类诊断不得当训练目标；缺少来源/许可/血缘必须拒绝；工作量见 §7.8。 |
| E-02 | §1 仓库基础与差异表（角色/可见性、C6、C7、C4、C5、A6、多轮递归、Session） | **多处过期。** 原文:42-50 写“D2 受守卫 CA 不通过”“`node_export.group_id_for` 只按 root_task_id”“A6 缺角色行/来源信封”；现在 CORE10 离线受守卫 9/9（`CORE10:10-22`），`lineage_registry.py:81-121` 与 `node_export.py:143-161` 已有血缘分组路径，受守卫角色视图已有 origin/source/supervision/loss 字段（`node_export.py:1564-1623,2648-3576`）。 | 仍真实存在的缺口：A6 目标 row_kind/版本迁移未做（D4-08）、外部 benchmark/reserved/历史迁移未做（D4-09）、正式 consumer 与 loss mask 未接通、C7 真实多语言/多形态构造 0、Session 未实现。 | 用本审计 §1.2 重写该表：逐项标“已落地内部接口/仅离线/未实现/必须”；引用 CORE10 与 D4，不能继续引用旧 D2 表；保留真实差距，不把接口当训练闭环。 | 低；**必须更新文档**（M-01）。 | 逐项对照 CORE10/D4 编号；把“接口落地”写成“正式训练已可用”必须判错；工作量 0.5 ds単 / 8–15 万 tokens / 0.5–1 天。 |
| E-03 | §2.1 优先外部数据源（ToolACE、CodeI/O、OpenCodeInstruct、SWE-rebench、SWE-Gym、SWE-smith、CodeAlchemy、Magicoder、StepCodeReasoner） | **未接入。** 仓库没有外部数据集 manifest/adapter/下载记录；现有真实仓库源仅 14 个批准清单（`docs/REAL_REPO_APPROVED_SOURCES.md`），60 个候选目标来自 13 个仓库且无人工复审；P1-05 报告是唯一接近“外部样例”的工作，但属于批准仓库离线取样。 | 原文的数据卡/论文数字只是研究参考，不是已清权或已下载数据；它没有写“当前所有外部数据均为 0”；`StepCodeReasoner` 仅方法参考，数据/权重授权未核实。 | 做来源清单（source id、revision、repo/item、license、用途、verifier-only、commercial/redistribution、review status）；首批只选 1–2 个可执行、许可可清、与 L2 行为目标匹配的来源做离线试点；不要一次下载全部。复用 SourceGrant/ExclusionTable/LineageRegistry；不绕过核心门禁。 | 中–高；**外部路线采用时先做**；不采用则可后补。 | 缺许可/缺来源/行级权利不明必须隔离；外部 benchmark 不得进入训练；源版本/行摘要篡改必须拒绝；工作量 2–3 ds単 / 40–80 万 tokens / 3–5 天（只做 manifest 与审查，不含数据下载）。 |
| E-04 | §2.2 衍生方式（真实 Issue/patch、缺陷注入、代码片段缺失、多函数/跨模块、Git 回退、I/O 扰动、需求追加、信息隐藏、反馈变体、跨语言等价） | **部分基础。** C7 有 `micro_region/function_body/related_functions/cross_module/git_revert` 五类（`incompleteness.py:13`、`task_constructor.py:31,71-76`），但只在 Python 离线可构造；EXP-10 五语运行是固定模板（`EXP10_BUILD_20261230.md:9-11`），不是 C7 真实构造器。 | 原文假定这些外部衍生方式都可接入；当前 `TaskConstructor` 对非 Python 返回 `UNKNOWN/language_builder_unavailable`（`task_constructor.py:428-429`），没有真实 Issue/patch、缺陷注入、对话追加入口。 | 把每个衍生方式映射到真实已有入口：Issue/patch→新 Task adapter；缺陷注入→C7 扩展；I/O 扰动→真实执行 replay；信息隐藏→C6 观察；需求追加→待 Session/多 Task；跨语言等价→同 family 边；不强制同一实现。复用 C6/C7/C4/C5；不能把遮蔽题冒充 SWE 任务。 | 中–高；**按生产范围决定**（若宣称多形态/多语言则必须）。 | 每种方法必须有正/负/UNKNOWN 与独立 oracle；把同一题的不同输入扰动计作独立 family 必须判红；工作量 3–5 ds単 / 60–120 万 tokens / 5–8 天（原型），完整多语言并入 M-14。 |
| E-05 | §3 Task–Session–Node 语义与身份（Repository/Session/Task/Node/Work Item/Round/Invocation） | **部分。** `NodeGraph`/`NodeQueue`/`NodeRounds`/`Store` 支持 Task、Node、Work Item、Round、Invocation（`node_graph.py`、`node_rounds.py`、`node_queue.py`）；`role_schema` 与 `ProductionRuntime` 没有 `session_id/session_ref`，受守卫行必填字段也无 Session（`node_export.py:1564-1573`）；`real_repo_teacher` 的旧角色队列另起炉灶。 | 原文已提醒“不强造 Session”；但仓库目前没有项目级 Session，不能把多个 Task 或缓存命中写成已实现；外部无调度记录时不能造 Work Item/Invocation。 | 暂不新增冻结 wire 字段；在来源/审计侧保留 `session_ref=null` 与原因；外部题只到 Task/Node 候选，原生调度必须由真实 Runtime 产生；若将来做 Session，另立设计/版本迁移，不回填旧行。复用 Store 身份/content-addressed digest。 | 低–中；**必须坚持不伪造身份**（代码门禁/审计项），Session 功能可后补。 | 外部翻译行伪造 node/work/invocation/Session 必须拒绝；同 Node 多次重推理不能变新 Node；工作量 1 ds単 / 20–35 万 tokens / 1–2 天（规则/测试，不含 Session 新功能）。 |
| E-06 | §4.1 T0 确定性规范化、T1 静态分析、T2 执行/replay、T3 AI 语义转译、N 原生 rollout | **部分基础，未成路线。** `real_repo_fim.py`/`task_constructor.py` 有 Python 解析、遮蔽/恢复、AST 依赖与离线 `evaluate`；`L3PatchVerifier`/`FixtureTestRunner` 有离线验证；没有通用 T3 translator、外部 replay runner、外部适配器或 N 桥接采样器。 | 原文把 T0–T3/N 作为通用算法；仓库只有 Python 局部实现；N 入口只有受守卫 Runtime，且真实教师调用 0、配置网络关闭。 | 先做 T0/T1 Python 样例，T2 用真实执行/测试；T3 只生成带 `hindsight` 的译注并保留原文；N 只在真实受守卫 Runtime 上跑。复用 C7 `evaluate`、`l3_composition` 局检、`role_schema`、SourceGrant；不把 T3 译文写成原生决策。 | 中–高；**外部路线采用时必须先做最小 T0–T2**；T3/N 可后补。 | 把 T3 译文标成 `autonomous_model` 必须判红；T2 未执行/缺证据必须留 UNKNOWN；伪造回放日志必须判红；工作量 2–3 ds単 / 40–80 万 tokens / 3–5 天（只做 Python 试点）。 |
| E-07 | §4.2 角色映射矩阵与 §4.3 不重解已知事实、R0–R3 | **部分。** `role_schema.py:54-106` 定义 L0/L1/L2/L3 输出；Runtime 有局部投影与真实角色调用；`requirement_origin.py:9-44,47-88` 实现 R0–R3 与独立 review；但没有外部角色映射/权限适配器，也没有把外部轨迹拆成合法角色视图的入口。 | 原文的角色矩阵是目标语义；当前 L0/L1/L2/L3 投影只在内部 Runtime 产生；R0–R3 可用但不能自动把外部“作者意图”升级 R0（`requirement_origin.py:38-44` 要求作者证据）。 | 复用 requirement_origin 的 R0–R3；外部题先在 verifier 域冻结答案，再生成最小公开投影；不要把 gold patch/执行结果交给 L1/L2；角色输入只走已有局部投影。 | 中；**必须**（外部路线采用时），核心内部路线可后补。 | R2 作者意图无作者证据、R3 当可靠答案、gold/隐藏测试进入模型输入必须判红；工作量 1–2 ds単 / 20–40 万 tokens / 2–3 天。 |
| E-08 | §5.1 路径 A（知识/表示监督）与路径 B（外部题源原生 rollout）；禁止第三条“事后切割” | **未实现。** 现有 Node export 只接受真实 Store 调用形成的角色行；没有路径 A 的外部知识行类型，也没有外部题源到 `ProductionRuntime.start` 的批量适配。`node_export._preview_loss_policy` 明确当前 `loss_applicable=False`（`node_export.py:1006-1015`）。 | 原文的“A 需要先经审计定义正式 admission/origin/supervision/loss policy”在仓库仍未获批；A6 目标行/消费者未迁；不能直接把外部知识塞进 `positive_candidate`。 | 路径 B 用现有 `ProductionRuntime` + SourceGrant + Store 真跑；路径 A 先以隔离知识视图/候选库保存，申请新的 origin_class/supervision 目标后再谈训练；不得按段落后切。复用 `node_export` 守卫、`LineageRegistry`、C6/C7；不建第二 Runtime。 | 高；**采用外部路线前必须**；纯核心生产可后补。 | 事后切整题、补造父节点/队列/成功状态必须判红；外部路径 A 不得产生 `positive_candidate` 未经批准；工作量 2–3 ds単 / 40–80 万 tokens / 3–5 天（只做隔离路径）。 |
| E-09 | §5.2 节点化操作步骤（来源注册、事实冻结、边界、C6、角色投影、独立验证、统一视图、计量） | **部分步骤有内部组件。** `SourceGrant`/`_source`（`recursive_production.py:427-510`）做许可/污染/权限；C6 `routing_record`（`incompleteness.py:192-249`）做六维；`node_export` 做导出；但无 Source Registry、外部 dataset/adapter、外部多源计量或统一角色编译。 | 原文的 9 步是目标流程；仓库只覆盖“内部任务 -> C6 -> 受守卫 Runtime -> 隔离导出”，缺第 1–4、7–8 的外部部分。 | 按最小增量补：先来源登记（manifest + license + lineage），再单题适配到 C6，再用 C7/T2/独立验证，最后才导出；每一步留可读回原件。复用现有步骤的对应模块；不要另造 scorer/validator。 | 中–高；**外部路线采用时必须**；纯核心生产无需外部 adapter。 | 任一步缺证必须拒绝后续；来源 manifest 与行不一致必须判红；工作量 3–5 ds単 / 60–120 万 tokens / 5–8 天。 |
| E-10 | §5.3/5.4 示例：CodeI/O 状态题、SWE-rebench Issue 多节点 | **未实现。** 没有外部题样例；C7 示例只支持 Python 局部遮蔽/恢复；C6 五形态探针使用内存替身（`C6_INCOMPLETENESS_ROUTING_20270101.md:40-50`）。 | 原文示例是设计说明，不是仓库已有数据；SWE-rebench 的 gold/测试环境隔离与多角色投影未实现。 | 先选小规模（每源 5–10 个）做端到端离线 pilot；保留原题、公开/私有域和独立 oracle；原生动作只能由真实 Runtime 产生。复用 C6/C7/C4/C5/Store/NodeExport。 | 中–高；**可后补（试点）**；外部试点前须过许可与血缘门禁。 | 题源/环境/许可/答案缺一即拒绝；模型输入泄漏 gold/未来测试判红；工作量 2–3 ds単 / 40–80 万 tokens / 3–5 天（仅 20–30 题试点，不含教师调用）。 |
| E-11 | §6.1–6.2 统一行为语法、共享 Training Representation Normalizer、角色内特征对齐 | **仅内部 wire/局部投影，真正训练表示未统一。** `role_schema` v1/v2 与 `recursive_runtime._project_teacher` 提供局部可见输入；`node_export` 行是 `input/output` + audit/provenance + `loss_policy`（`node_export.py:1564-1623,3126-3148`）；`training_consumption.py:128-139,197-265` 期望 `prompt`/`completion` 八视图。无共享 renderer、无 tokenizer/模板适配、无外部 adapter。 | 原文建议正确，但仓库没有 Normalizer；`loss_policy` 当前 `loss_applicable=False`、`supervised_segments=[]`，不能直接训练。L0 只内化条件化风格（`docs/decisions.md:71`），不能喂通用 Agent 长 CoT。 | 建确定性训练表示适配层：原生 role/2 投影/原始响应 -> 统一语义分段 -> 基座 tokenizer/chat template -> token loss mask；审计元数据/来源/许可/模板不进模型输入。复用 `role_schema`、`training_consumption`、`node_export`；外部知识只走经批准的知识目标。 | 高；**正式训练/导出前必须**（M-12），外部扩展可后补。 | 输入泄漏审计字段/来源/许可/答案必须判红；system/visible/tools/输出 Schema/特殊 token 必须 mask；不同 tokenizer 同一语义视图需独立校验；工作量 3–5 ds単 / 70–140 万 tokens / 5–8 天。 |
| E-12 | §6.3 Bridge Samples：同题族外部知识 + 原生 rollout、条件配对、family 权重 | **未实现。** 无 Bridge Sampler、无外部/原生同族配对、无 E/B/N 统计；C4 仅有局部 Quality/Alignment 反事实配对（`scoring_material.py:52-97`），不能代替桥接。 | 原文是核心研究方向；仓库的 C7 只提供内部构造，C4 配对只服务局部评分；没有外部题源与原生 rollout 给同一 family 的双轨。 | 先定义 family 级配对 schema（外部知识行、原生 rolloute 行、可见条件/版本/证据），再选 30–50 family 做小批；同一 family 不跨 split，不重复计 token；不强制每个外部题都造五形态。复用 LineageRegistry、C4/NodeExport、Store；执行时才接 ProductionRuntime。 | 高；**可后补/独立试点**；不是核心生产前必需，但若采用外部路线就是其核心实验。 | 配对条件未改变/版本不匹配/重复计 token 必须判红；只用同题最终答案复制多份权重必须拒绝；工作量 2–4 ds単 / 40–90 万 tokens / 4–7 天（实现）+ 真实 rollout 另计。 |
| E-13 | §6.4 分布捷径/过拟合诊断（来源分类器、长度/模板/词汇检查、反事实） | **未实现。** 仓库没有 source classifier、来源条件匹配监控或长度/模板/行为分布诊断；C6/C7 只有 shape/六维/分布报告；C4 有局部评分与配对。 | 原文的诊断表是建议；不能把“C6 报告有分布”当作已识别来源/风格捷径。 | 建隔离诊断工具：按角色/意图/C6/证据条件比较 native/external 或不同教师的长度、模板、动作分布；分类器只作诊断，不作训练目标；同时做同义改写不变性与证据改变反事实。复用 C6/C7 日志与 C4 证据，不改变训练准入。 | 中；**必须诊断基线**（M-08），全面建模可后补。 | 条件匹配后高可区分度需人工复核；把分类器当奖励/训练目标必须拒绝；改写不变性与证据反事实独立验；工作量 1–2 ds単 / 25–50 万 tokens / 2–3 天。 |
| E-14 | §7 正交 provenance（source_origin、generation_method、temporal_relation、evidence、supervision_target、eligibility） | **部分基础但缺轴。** `node_export` 有 `provenance`、`origin_class` 六值（`node_export.py:84-90,3126-3148`）、`source_inheritance`、`outcome/supervision/loss_policy`；无 `source_origin`/`generation_method`/`temporal_relation`/`supervision_target` 字段，也不存在 external 类别。 | 原文的 YAML 是示意而非现行 Schema；不能把外部译注写成 `autonomous_model`，也不能为满足必填字段制造 Session/Invocation。 | 先做审计侧正交清单（不把 dataset_name/license/最终标签输入模型），再由正式设计审批是否扩 A6 Schema；外部知识/原生 rollout 分开 origin 与 supervision target。复用 `origin_class`、`provenance`、source_inheritance；不修改冻结 BIR/BCS。 | 中；**采用外部路线时必须**；内部 A6 迁移本身必须（M-13）。 | 外部 translation 伪装 autonomous/native、缺 temporal_relation、跨来源混用 eligibility 必须判红；工作量 1–2 ds単 / 20–40 万 tokens / 2–3 天（清单/Schema提案）。 |
| E-15 | §8.1 L1 模型与 §8.2 L2 StepCodeReasoner / Ouro / Qwen | **文档真源已更新，外部段过期。** `MODEL_SELECTION_AND_RESIDENCY.md:3,24-29,65-67` 明确 L1 首选 Granite 4.2 8B、Qwen3.5-9B 同台；L2 单一基座 Qwen3.5-4B（Qwen3.8-27B 生产数据 + StepCodeReasoner 方法），Ouro/CodeReasoner 为历史对照。仓库没有训练管线/真实学生结果。 | 外部研究 v0.1:335-345 仍把 Ouro-2.6B 与 Qwen3.5-4B 作为并行候选，未反映 2027-01-02 L2 单基座决定；也未说明 StepCodeReasoner 的 GRPO 尚未适配/未跑。 | 更新外部研究 §8.2 标题与 343-345 行：L2 单基座 Qwen3.5-4B；Ouro 仅历史对照；锚点/逐步监督先做可行性，GRPO 后续；L1 保持同台留出、目标量化、同预算比较。复用模型选型文档；不改冻结协议。 | 低；**必须文档更新**（M-01），模型实验可后补。 | 对照必须同 tokenizer/template/预算与留出；不得以 HumanEval 或训练数据来源定案；工作量 0.5 ds単 / 8–15 万 tokens / 0.5–1 天。 |
| E-16 | §8.3 AR 与扩散输出目标；§8.4 分阶段训练而非全混一次 SFT | **未实现训练管线。** 仓库有八视图/AR FIM 的离线 tokenizer/mask 与 tiny model smoke（`training_consumption.py:1-8,197-330`），但没有扩散训练器、角色 SFT/RL、混合回放或训练准入。 | 原文的“分阶段 SFT”是计划；当前 `training_consumption` 甚至未接守卫角色行；不能把离线 byte tokenizer smoke 当真实训练验证。 | 保持 AR/扩散目标分离；先用 M-12/M-13 产出可验证角色 SFT 数据与 loss mask，再在授权训练阶段做 SFT/回放/偏好；扩散只在 L3 研究中单列。复用 `training_consumption` 的 mask 校验，不假定两种架构可直接互换。 | 中；**训练前按角色分批做**，不是本轮数据工厂代码阻塞。 | 错把 AR loss mask 当扩散目标、system/special 未 mask、混入未批准行必须判红；工作量 3–5 ds単 / 70–140 万 tokens / 5–8 天（训练适配，不含 GPU 训练）。 |
| E-17 | §9.1–9.4 E/B/N 配比、能力配额、来源构成、family 采样上限 | **未实现。** 代码无 E/B/N 计数或配额、无 family 权重上限、无按能力目标的训练 token 统计；C6/C7 有 shape/六维分布报告（`incompleteness.py:252-271`、`task_constructor.py:711-755`），LineageRegistry 有 usage 记录但无采样权重。 | 原文的 45/30/25 等比例是假设；仓库没有外部 E/B 数据，也没有训练 token 口径；不能写成已定生产配比。 | 先落“计数不强制配额”：E/B/N、family、有效监督 token、角色、意图、状态分母；待真实小批数据后再定软目标；family 上限与同族合并必须，比例可后补。复用 C6/C7 报告、LineageRegistry、NodeExport。 | 中；**计数与 family 隔离必须**（M-04/M-11）；具体比例可后补。 | 同一 family 多派生不重复计权；空桶不虚拟填满；未授权/隔离行不得进 A/B/C/D；工作量 1–2 ds単 / 20–40 万 tokens / 2–3 天（计数）。 |
| E-18 | §10.1 许可清权（各外部源、衍生/转译、商用与发布边界） | **现有粗粒度门禁，不足以外部清权。** `real_repo_fim.classify_license`（:227-331）只按 allowlist/复合表达式/硬阻断；`SourceGrant` `REVIEW_SCHEMA` 固定 `permission="teacher_context"`、`contamination="clean"`（`recursive_production.py:59-67`），来源一律 `training_prohibited=True`（:504）；`ExclusionTable` 只匹配名单/commit（`contamination.py:68-100`）。无 dataset 级、商用/再分发/衍生/verifier-only 分轴 manifest，也无外部源法律证据。 | 外部研究 v0.1:424-437 的许可表只是初步；CodeAlchemy NOTICE/第三方权利、ODC-BY 底层代码、CC-BY Issue/补丁/镜像、模型训练/权重分发义务均未在仓库证实；`MIT OR Apache-2.0`/`Unlicense OR MIT` 还会被当前 `classify_license` 判 `review_required`（P1_05_RS:18-20；只读探针结果）。 | 在外部数据进入前建立独立 Source/License Registry（source id、revision、许可证原文/哈希、作者/归属、train/use、redistribute、commercial、derivative、verifier-only、review status、证据引用）；翻译/摘要/AI 改写不洗掉权利；未知即隔离；CodeAlchemy 未清权不得导入。把许可结论接到 `SourceGrant`/LineageRegistry，而非放宽 `classify_license`。 | 高；**外部数据路线采用前必须**；不采用外部数据则核心生产不受此条阻断。 | 逐源对照真实许可证与行级权利；把未知/复合/不兼容用途当 allowed、转译后丢弃归属、把研究许可当商用必须判红；工作量 2–3 ds単 / 35–70 万 tokens / 3–5 天（含独立法律/人审流程，不含外部服务费）。 |
| E-19 | §10.2 血缘分组、近重复、外部 benchmark 隔离、保留集与污染 | **部分。** `lineage_registry.py:22-25,426-494` 有 split、anchors、edges、reserved_set 锚点种类、冲突拒绝；`node_export.py:143-161,2472-2524` 接入；但只有 `train/validation/test`，没有 `benchmark_only`/外部 benchmark-only 策略；`split_for_group` 仍 10 桶（`node_export.py:164-170`）；无 `split_policy/min_groups`（C-05），无近重复生产集成、无外部历史迁移；`ExclusionTable` 未接 LineageRegistry。 | 原文说“继承 NE:D-13”可行，但 NE:D-13 现有实现只完成内部隔离接口，不能承载外部 benchmark 只补充/保留集/历史迁移（D4-09 一致）。 | 增 `benchmark_only` 与 reserved set 注册/解析、版本化 `split_policy`、跨源/跨语言近重复审查、外部 family 连接、历史用途迁移与冲突隔离；外部 benchmark 及其变体/翻译/Primitive 严禁进 train；评测时冻结 Primitive catalog snapshot。复用 LineageRegistry、ExclusionTable、C5 snapshot；不靠模型自报。 | 高；**采用任何外部题源或新增评测集前必须**（M-11 + M-05）；纯内部小批也要先补目标行与 split_policy。 | 外部 benchmark 进 train、已训 family 转 test、翻译/跨语言同源拆 split、近似命中自动判独立、历史用途缺失静默放行全部判红；篡改 registry 摘要拒绝；工作量 M-11+M-05 共 6–8 ds単 / 110–220 万 tokens / 8–13 天。 |
| E-20 | §11 实现方向：External Adapter、Source Registry、Training Representation Normalizer、Bridge Sampler、Distribution Monitor、Provenance & License Gate | **均未实现为外部路线。** 当前只有内部 C2/C6/C7/Runtime/NodeExport/LineageRegistry；没有 Source Registry/External Adapter/Bridge Sampler/Normalizer；`training_consumption` 仍旧八视图（`training_consumption.py:128-139`）；分布报告只在 C6/C7；`SourceGrant` 仅每任务人工 review。 | 原文图里“复用 C6/C7/C4/C5/Store/A6”部分真实，但不等于外部 route 已可用；C4 评分未接 OR，C5 检索无外部许可/snapshot 冻结，Store 无外部 Session。 | 用“小增量 + 单源试点”顺序：先许可/Source Registry，再一个 T0/T1/T2 adapter，再 C6 投影与受守卫 N rollout，最后才加 Normalizer/Bridge/Distribution；复用现有运行时与校验器，不建第二套。 | 高；**外部路线采用时按阶段必须**；核心路线可后补。 | 每阶段独立验收；未清权不进入下一阶段；外部 adapter 造假 identity/轨迹必须判红；工作量见 §7.8（实现 9–15 ds単 / 185–380 万 tokens / 17–32 天，含独立审查，不含教师 rollout）。 |
| E-21 | §12 小规模实验、消融、指标与硬条件 | **未运行。** 仓库无外部 pilot、无 A/B/C/D 消融、无学生训练；真实教师/学生调用 0；`C7` 仅有 Python 离线 5 题和替身；`C5`/`C4` 有局部离线探针。 | 原文实验设计是研究计划，不是已有结果；没有外部数据许可/血缘/训练准入前不能启动真实训练消融；不能用隔离/未授权行做 A/B/C/D。 | 先预注册小规模外部试点（每源少量题；先离线、无真实教师），验证适配/义务/证据/泄漏；再申请真实桥接预算；记录源、版本、成本、失败、UNKNOWN 和 token 分母。复用 D4 的独立审查与变异方法；不新增冻结协议。 | 高；**可采用时后补**；正式生产前不要求先做完整外部消融，但数据工厂核心必须项不能等它。 | 原始调用/调度/源码/许可/隔离可复核；用 Schema 通过率/导出行数代替学习质量必须判错；工作量 2–4 ds単 / 40–90 万 tokens / 4–8 天（实验装置，不含模型训练/真实教师）。 |
| E-22 | §13 结论：Knowledge Integration Factory，统一协议不统一答案 | **方向与现有分层设计一致，但不是现状。** 当前是隔离数据工厂与离线受守卫 Runtime；外部知识/桥接/统一训练视图尚未落地；核心过拟合门禁仍缺。 | 无技术冲突；需把“知识集成”写成研究目标，不要写成已具备生产能力。 | 保留结论；建议先完成本报告 M 清单，再把外部路线作为受限研究项目验收；不要用外部数据总量替代核心监督质量。 | 低（文档定位）；**不阻断核心生产**。 | 审查是否把研究目标写成已验证能力；工作量 0（随 M-01 文档修正）。 |

### 3.2 外部研究 v0.1 必须更新的具体位置

1. **§1 表（:35-50）**：把“D2 受守卫 CA 不通过”“group_id_for 只按 root_task_id”“A6 无角色行”改成“CORE10 离线受守卫 9/9；LineageRegistry/受守卫角色视图已落地内部接口；A6 目标行、正式消费、外部 benchmark/保留集/历史迁移仍未完成”；同时明确 D4 仍有 13 项 D5 阻断与 22 条保留失败。
2. **§1（:48）与 §2（:56-70）**：60 个历史目标只覆盖 13/14 批准仓库（Flask 0），五语各 12 个是候选目标；60/60 actual shape/split 仍 UNKNOWN，目标级测试不等于人工复审/可训练；P1-05 的 repo-level clone/build/test 多数未运行（Go/Java/Rust/TS 见各报告；Python Flask 未跑、click/requests 部分）。
3. **§8.2（:335-345）**：删除“Ouro-2.6B 与 Qwen3.5-4B 并行候选”的现行口径，改为“L2 单基座 Qwen3.5-4B + 教师 Qwen3.8-27B 数据 + StepCodeReasoner 方法；Ouro/CodeReasoner 历史对照；无训练管线/实测”；保留 StepCodeReasoner 只作为方法参考。
4. **§10.1（:424-437）**：标注许可表“仅研究初筛、未在仓库完成逐源清权”；补当前代码只支持粗粒度 allowlist/复合表达式 `review_required`（`real_repo_fim.py:227-331`），不能处理商用/再分发/衍生/verifier-only；CodeAlchemy 未清权前隔离。
5. **§10.2（:439-448）**：补 D4-09/C-05：NE:D-13 只完成内部隔离；缺 `benchmark_only`、reserved set 服务/历史迁移、版本化 `split_policy/min_groups`、生产级近重复与 ExclusionTable 联动；不能把现有 registry 说成已支持外部 benchmark。
6. **§11（:454-484）**：把图中 `External Adapter`、`Source Registry`、`Training Representation Normalizer`、`Bridge Sampler`、`Provenance & License Gate` 标为“未实现/研究提案”；C4 评分未接 OR、C5 未做外部评测冻结。
7. **§12（:490-525）**：A/B/C/D 消融和真实桥接均未跑；真实教师 0、学生训练 0；先预注册、先隔离离线，不能把外部数据直接混入正式训练。
8. **§9（:362-418）**：E/B/N 比例和能力配额是假设；在代码/数据没有 E/B/N 计数前，不要写成推荐生产配额；先计数、family 上限和软目标报告。

## 4. 正式生产前必须补齐清单（按迁移成本由低到高）

### 4.1 估算口径（先说明锚点，避免把估算当事实）

- **ds単**：一个可独立验收的交付单，含实现、定点双模、报告与独立审查交接。近期 CORE10 独立复验报告记录上一轮实际消耗 **401,211 tokens**（`CORE10_REVALIDATION_20270102.md:231-233`），作为中等规模审计单的量级锚点；小型单文件/文档单按 15–30 万，中型跨模块单按 35–80 万，大型跨模块/契约单按 80–220 万 tokens 估算。这里是**估算**，不是实际账单。
- **天数**：单个执行者在工具/审查可用、无额外网络阻塞下的顺序工作日；全量双模一次约 87–88 分钟（`normal.log:259-261` 5244.486 秒；`optimized.log:262-264` 5273.658 秒），不构成主要天数，但每个合并前必须排入；独立审查窗口另计。
- **真实教师 rollout 锚点**：RD-09 r6 单题 9 次调用/28,741 tokens（L1 14,741、L2 10,538、L3 3,462；`reports/data_factory/runs/rd09-trial-20261230-r6/summary.json:21-49`）；EXP-10 r1 十题 84 次调用/232,329 tokens（`reports/data_factory/runs/exp10-expansion-20261230-r1/summary.json:27-237`）。两者都是固定模板/历史链路，只用于成本量级，不代表动态受守卫生产；本轮真实教师调用 **0**。
- 下列令牌/天数是工作量估算，不是批准预算；实际预算由用户在 D5 前另行决定。

### 4.2 核心必须项（不依赖外部数据是否采用）

| 顺序 | ID/必须项 | 估算（ds単 / tokens / 天） | 真实复用/依赖 | 为什么正式生产前必须；否则代价 | 独立验收/变异必拒 |
|---:|---|---|---|---|---|
| 1 | **M-01 文档与基线对齐**：修订两份审计对象、D1/D2/decisions 的现状口径，登记 C-01..C-06；保持历史报告原文并追加更正 | 1 / 15–30 万 / 1–2 天 | 复用 D4/CORE10/C7/C6 报告；不改历史原文 | 否则生产范围、验收分母和“已修/未修”会被误读；以后返工成本高 | 逐条对照 D4/CORE10 与 C7 计数；把 22 条失败、60/60 缺件、14/13 仓库、15 次/10 题写错即判不通过 |
| 2 | **M-02 L1 分解监督强制隔离**：在受守卫导出/消费门禁显式禁止 L1 行取得 `supervision.eligible=True` 或进入正式自主分解训练视图；仅留隔离审计/对照 | 1 / 20–35 万 / 1–2 天 | `node_export._guarded_role_finalize`、`_supervision_errors`、`consume_rows`、`outcome` 标签 | 当前只有 origin 隔离；未来 `autonomous_model` L1 可绕过，违背既定边界；会污染 L1 自主性评估 | 注入“autonomous L1 + verified source + PASS”行必须为隔离/无正式资格；伪造 template→autonomous 必须判红；不能只靠 `fixed_template_control` |
| 3 | **M-08 教师/风格多样性机制与诊断**：可注入教师/策略配置、候选与未选合法方案统计、温度/候选数/路径分布、来源/长度/模板诊断；真实多教师调用按预算另批 | 1–2 / 25–50 万 / 2–3 天 | `recursive_scoring.py`、`or_selection.py`、Runtime `teacher_policy_ref`、NodeExport | 单教师/单策略会固化分解粒度、组合偏好、措辞；未选合法方案误标负会放大偏差 | 候选顺序/教师来源改变不改变硬验证；未选不标负；`model.quality_score_assist` 未实现时无依据多候选必须 `STRATEGY_UNCOVERED` |
| 4 | **M-05 C5 检索评测集 + Primitive 评测冻结快照**：排名扰动、正确项降位、名称相似不兼容、多合法、无匹配、信息不足、未见组合；评测时冻结 Primitive catalog，禁止评测来源经检索进入训练 | 2 / 30–60 万 / 2–3 天 | `recursive_primitives.retrieve`/`research_rows`、`retrieval_v012.py`、`ExclusionTable`、C5 隔离导出 | 否则模型可能记住首条推荐或评测 Primitive；C5 现有探针只证明基本召回/三值，不证明抗排序捷径 | 置换排名后评价应改变；无匹配被强行选择判红；评测源 Primitive 进入训练检索必须判红；未见组合留出 |
| 5 | **M-03 失败轨迹归因补全与分母台账**：覆盖启动/调用/状态/终态/失败类/归因/DX；补通用异常证据引用；输出失败/UNKNOWN/停止/中断/未启动分母；保留原件与隔离视图 | 2 / 35–60 万 / 2–4 天 | `failure_attribution.py`、Store events、`node_rounds.py`、`node_export._outcome_label`、`l3_composition.py` | 只留成功轨迹会产生幸存者偏差，失败无法被审计/复现；现有归因只是路由原语，不能产出学习闭环 | UNKNOWN/NOT_RUN/预算/中断/AI Review 不得变负样本或 L1 归因；缺证据仍归因必须判红；重复/跨任务失败分母对账 |
| 6 | **M-04 任务意图与行为语义分布**：8 类工程意图 + 8 类行为语义 sidecar 元数据/软目标/空格报告；缺证 UNKNOWN；不写死拓扑、不强制 Cartesian | 2 / 35–70 万 / 2–4 天 | `incompleteness.distribution`、`task_constructor.distribution_report`、C7/NodeExport | 只监测语言×shape 会把 CRUD 变体误当多样性；没有意图维度无法判断是否只覆盖单一认知行为 | 不得把 shape 当 intent 或反向写死入口；空单元格/缺证报告必须真实；注入伪 intent 且无证据必须判红 |
| 7 | **M-06 难度/训练价值/有效性实测闭环**：测量 ingestion（executed/attempts/rubric/evidence/耗时/token），区分 difficulty、training_value、validity；缺证 UNKNOWN；先小批校准，再谈动态采样 | 2 / 40–70 万 / 2–4 天 | C6 `DIFFICULTY_ITEM`/`MEASUREMENT`、`requirement_origin.reassess`、C4 校准格式 | 60 个历史目标 540 个标量 UNKNOWN、C7 实测 0；不补就无法区分“任务难/模型弱/缺事实/Runtime 故障”，也无法控制难度偏置 | 伪造实测/无执行/无 rubric 判红；不得用 shape/预估代替；同一任务重评保留前驱，旧值不改写 |
| 8 | **M-07 题目测试充分性变异门禁**：为 C7/后续题源生成固定小变异集（分支删除、边界、异常传播、排序/稳定性、副作用缺失）；语义错误候选若仍通过必须拒绝该题 | 2–3 / 45–90 万 / 3–5 天 | C7 `evaluate` 回调、`L3PatchVerifier`/`FixtureTestRunner`、C4 独立检查 | 仅 original/masked/restored 三路验证会产生“测试通过但语义错误”的假正例，直接污染监督 | 独立注入语义错误候选（仍过原测试）必须判红；不得用工程门禁变异替代题目变异；变异失败原因可审计 |
| 9 | **M-12 统一训练表示 Normalizer 与角色 loss mask**：把受守卫角色行的 `input/output` 转为统一语义分段，再适配基座 tokenizer/chat template；审计/来源/许可/答案/特殊 token 全部 mask；保留原始 rollout | 3–5 / 70–140 万 / 5–8 天 | `role_schema`、`training_consumption.py`（现有 mask 逻辑）、`node_export._preview_loss_policy` | 当前 `loss_policy.loss_applicable=False` 且 `training_consumption` 仍期待旧 `prompt/completion`；不建就会发生格式/泄漏/掩码错误 | 逐 token 检查 system/visible/tools/输出 Schema/审计/特殊 token 必须 mask；`verify_example` 变异判红；不同基座同语义视图对照 |
| 10 | **M-09 D4 递归恢复/修订/集成阻断收口**：D4-01 旧 runner 原始义务 ID、D4-02 同键 ask 复用、D4-05 基础 runtime OR 首项回退、D4-14 已有子节点修订、L1-D03 预批准撤回、D4-16 分母口径；保持精确 ID 与门禁 | 4–6 / 80–160 万 / 6–10 天 | `recursive_production.py`、`l3_composition.py`、`l1_decomposer.py`、`l2_reasoner.py`、`or_selection.py`、旧 runner 适配 | 这些阻断会让失败/反馈/再分解/复杂任务无法闭合，生产分布偏向浅层一次成功；D4 已列为 D5 阻断 | 不得放宽精确 ID/原子撤回/OR 策略；用 CORE10 同等独立探针与 22 条失败回归；全量双模保留原失败直到用户裁决 |
| 11 | **M-10 独立 L2 行为/执行锚点分支（最小集）**：正向/逆向预测、状态追踪、等价/反例、未见组合；预测先提交并固定，再真实执行/独立验证；外部来源只进候选隔离 | 4–6 / 80–160 万 / 6–10 天 | C7 `evaluate`、`l3_composition` 独立检查、`role_schema`、C4、C6；**不新建冻结 BIR/BCS** | 当前 L2 数据完全从 L1/全链路派生，缺少专门程序行为认知；不补就只会学 Minari 流程模板而非行为推理 | 事后填预测、把执行结果/参考实现放回输入、把未执行当 PASS、不同合法实现强求同一内部轨迹均必须判红；独立留出族 |
| 12 | **M-11 血缘外部 benchmark/保留集、切分策略、近重复与历史迁移**：`benchmark_only`/reserved 注册、版本化 `split_policy/min_groups`、跨语言/跨 run/跨变体同族、语义近重复审查线索、ExclusionTable 联动、旧包用途迁移/冲突隔离 | 4–6 / 80–160 万 / 6–10 天 | `lineage_registry.py`、`node_export.py`、`contamination.py`、C5 snapshot、`run` 历史审计 | 当前内部隔离接口真实，但外部 benchmark/保留集、历史迁移、切分策略与语义近重复未闭环；评测答案可能经派生/翻译/Primitive 回到训练 | 外部 benchmark/保留集进 train、训练 family 转 test、翻译/跨语言同源拆分、近似命中自动放行、篡改摘要均必须判红；无 `split_policy` 不得正式消费 |
| 13 | **M-13 A6 目标行、旧 row_kind 迁移与正式参考消费者**：把 guarded 行迁到 NE:D-04/05 目标枚举/版本，保留旧隔离 reader；打通正式消费者、逐行来源/许可/污染/保留集/角色证据与 `loss_policy`（仍先受 NE:D-01 用户裁决） | 5–8 / 120–220 万 / 8–14 天 | `node_export.py:44,76-83,1564-1775,2648-3576`、`SCHEMA_RESPONSIBILITY.md:463-604`、`CORE02_ROLE_CONTRACT.md:245-358`、`training_consumption` | D4-08/09/10 与 A6 目标行/正式消费者是明确 D5 阻断；没有它就无法把角色监督变成可验证的正式训练数据 | 旧行不能冒充目标 Schema；formal 仍 `FORMAL_TRAINING_NOT_ADMITTED`；篡改 manifest/行/读取回/权限矩阵全部 fail-closed；独立 Store 四路对账 |

**核心必须项合计（M-01..M-13，不含外部路线与条件性多语言）：约 33–46 ds単、675–1305 万 tokens、46–79 个顺序执行日。** 这是去重后的顺序下界；M-03/M-04/M-05/M-06/M-08 可交叉引用同一报告/验证装置，但仍不能省掉独立验收；并行只缩墙钟，不减少审查与返工。

### 4.3 条件性必须与可后补项（含代价）

| ID | 项目 | 触发条件 | 估算 | 如果延后的代价/边界 |
|---|---|---|---|---|
| M-14（条件） | C7 真实多语言/多形态构造器（Go/Java/Rust/TS，或至少明确支持的语种与形态） | 正式生产范围包含非 Python，或要宣称五语×五形态覆盖 | 5–8 ds単 / 100–220 万 / 8–14 天 | 若暂缓，必须把生产范围明确限定为 Python（或锁定已有可验证子集），并在报告标 24/25 等空单元格；否则会把 Python 单形态偏置伪装成多语言覆盖。 |
| X-01（条件） | 外部源 Source/License Registry 与逐源清权 | 拟采用任何外部数据源 | 2–3 ds単 / 35–70 万 / 3–5 天（含外部法律/人审协调） | 若延后，不得导入/转译/发布外部数据；否则许可洗白、商用/再分发/模型权重义务不可追溯。 |
| X-02（条件） | 外部 Adapter + T0/T1/T2 + provenance 隔离 | 拟做外部数据试点 | 4–6 ds単 / 80–160 万 / 6–10 天 | 若延后，外部样本只能留在原始数据区；手工拼成角色行将违反不伪造原生轨迹与同源隔离。 |
| X-03（条件） | Bridge Sampler、外部风格监控、E/B/N 与 family 计数、外部训练视图接入 | 拟把外部知识用于训练/桥接实验 | 2–4 ds単 / 40–90 万 / 4–7 天 | 若延后，只能评估“外部知识”与“原生技能”是否脱节，不能证明桥接；机械混训会加剧风格/来源捷径。 |
| X-04（条件） | 外部题源真实桥接 rollout 小批（30–50 family，先离线后真实） | 用户另批真实教师预算与服务条款后 | 1–2 ds単 / 30–60 万 / 4–8 天 + 约 120–600 万 teacher tokens、300–700 次调用、4–10 天墙钟（估算） | 若延后，外部路线不得宣称有原生桥接证据；没有真实 rollout 就只能得到知识/表示监督，不能得到 Minari 自主分解/状态决策监督。 |

| 可后补项 | 估算（估算） | 暂缓的代价与缓解 |
|---|---|---|
| D-01 完整 StepCodeReasoner 式双层 GRPO/偏好/过程 RL | 4–8 ds単 / 80–200 万 tokens / 10–20 天 + 真实训练算力（另批） | 先做 SFT/显式锚点基线；延后不会阻止数据工厂修复，但会限制过程监督上限；必须以验证锚点和真实失败归因，不得先做奖励绕过硬门禁。 |
| D-02 全生产多教师交叉生成/评价 | 2–4 ds単 / 50–100 万 tokens / 4–8 天 + 外部模型预算 | 先做 M-08 机制/诊断与少量抽样；延后会保留单教师风格偏置，但可用独立留出、多候选/多 Strategy 与未选不标负缓解。 |
| D-03 语义克隆/embedding 级跨语言近重复 | 2–3 ds単 / 40–80 万 tokens / 4–7 天 | 先做 hash/AST/片段指纹 + 保守同族/隔离；延后主要是“表面不同但语义同源”漏检风险，不能自动宣称独立。 |
| D-04 完整 C5 检索训练课程（排序扰动/无匹配/未见组合进入训练采样） | 1–2 ds単 / 20–50 万 tokens / 2–4 天 | M-05 先做评测集，防止把“没测过”当没风险；延后训练课程可能保留首条推荐捷径，但不是生产数据准入的必要条件之外的替代。 |
| D-05 学生实测驱动的动态难度/价值采样 | 2–3 ds単 / 40–80 万 tokens / 4–8 天 + 真实学生训练 | M-06 先落测量格式；延后只能使用软目标/人工调度，无法证明学习曲线收益；不能以主观预估替代实测。 |
| D-06 大规模外部数据摄入/多源完整桥接 | 5–10 ds単 / 100–250 万 tokens / 10–20 天 + 法律/服务/教师预算 | 外部路线整体可后补；核心工厂先修复不会损失内部可验证性，但会推迟知识覆盖扩张。 |
| D-07 强制填满 25 个语言×形态格 | 5–8 ds単 / 100–220 万 tokens / 8–14 天 | 明确不建议为配额硬造题；空格报告+软目标更安全。延后的代价只是“覆盖展示不完整”，不是质量缺陷。 |
| D-08 60 个候选全部仓库级 clone/build/test + 人工复审 | 2–4 ds単 / 40–90 万 tokens / 4–8 天（依赖外部工具链/网络） | 若只使用已验 Python 5 题/子集，可不把 60 个全数作为生产输入；但任何被正式使用的目标必须先补本目标的复审、依赖/行为验证和切分，不能把“候选清单”当合格数据。 |

## 5. 专节一：错误推理轨迹（产生、保留、归因、配对、边界）

### 5.1 现状：错误从哪里产生、在哪里保留

1. **产生点。** 角色输出先由 `role_schema`/`recursive_runtime` 按局部投影发给教师；Runtime 在 `recursive_runtime.step` 中捕获 `SelectionUncovered/SelectionRejected/Stopped/TeacherUnavailable/ValueError/ValidationError`（`recursive_runtime.py:495-540`），L3 在 `l3_composition.claim_implementation/submit_implementation` 中执行局部检查并写 `l3_comp_flows`（`l3_composition.py:1200-1265`）；组合检查再写 `l3_comp_orders/l3_comp_flows`（:2035-2158）。
2. **保留点。** Store 持久化任务/节点/轮次/工单/调用/原始请求响应、L1/L2/L3 事件、`l3_comp_flows` 与内容寻址工件；`CORE10_REVALIDATION_20270102.md:21,36-37` 对 213 次调用做了 0 未解释误差的离线对账。受守卫角色导出把失败行保留在 `rows.jsonl`，将无安全行可出的动作写入 `exclusions.jsonl`，并把审计行与角色行分开（`node_export.py:2579-2597,2648-3260,3262-3576`）。
3. **当前没有删除失败轨迹的机制。** 失败候选、提供反馈的前轮、L3 局检失败、L1/L2 重试及 `l3_comp_flows` 都作为已有证据保留；问题不是“有没有留”，而是**没有统一可统计的失败台账、配对关系和可证伪的失败学习视图**（见 5.2）。

### 5.2 现有 `failure_attribution` 够不够用？

**结论：作为 L3-D06 的本地“可信归因/安全路由原语”基本够用；作为过拟合审计与训练数据闭环不够用，不能只靠它。**

| 维度 | 现有能力/证据 | 缺口 |
|---|---|---|
| 可信来源与不默认 L1 | `failure_attribution.py:12-18` 定义 9 类可信 source；未知、无证据、不可读或 `advisory_only/ai_review` 一律 `role=None/status=DIAGNOSTIC`（:31-71）；`recursive_runtime.py:527-539` 不把 AI Review 当验证事实。 | 通用异常路径调用 `evidence_refs=()`，必然落入“缺证据 DIAGNOSTIC”（`recursive_runtime.py:527-536`）；L3 局检路径能传证据（`l3_composition.py:1236-1240`），两条路径口径不一致。 |
| 角色分派 | `FAILURE_TARGETS={"behavior":"L2","requirement":"L1","context":"L0"}`；`l3_output_contract/l3_implementation -> L3`、`l1_validation -> L1`、`l0_recovery -> L0`、`runtime_infrastructure/composition_conflict -> Runtime`（:18,56-66）。 | 没有覆盖“协议 Schema 错误 / 预算停止 / 无进展 / 中断 / 未启动 / 外部来源缺失”等重试/停止类别的统一台账；没有 `attempted/started/settled` 分母。 |
| 持久化与可读回 | Runtime 把归因结果存为工件并写 `FAILURE_ATTRIBUTION` 事件（`recursive_runtime.py:537-539`）；组合结果在 `l3_comp_orders.result` / `FAILURE_ATTRIBUTED` 中有 `failure_attribution` 或 ref（`l3_composition.py:2067-2071,2106,2143-2151`）。 | `node_export` 的受守卫角色行没有把 `failure_attribution_ref`/归因角色作为一等字段挂到行上（L3 provenance 有 `failure_class/flowback_id`，但没有完整归因链）；没有“失败归因导出视图”或按角色/状态/归因的统计器。 |
| 仓内测试/独立验收 | D4 记录 CORE10 `rulings_checks.L3-D06` 与 `t6_l3_failure_rework` 覆盖离线路径；**仓内无 `failure_attribution` 专门单测**（D4:27）。 | 缺专门正反例/篡改用例；缺任务级失败配对和成功/失败对照的独立审查。 |

因此：**不要把 `failure_attribution` 通过写成失败数据闭环已完成。** 它完成了“不要默认把错误推给 L1”的安全底线，没有完成“如何保留、配对和利用错误推理轨迹”的数据工程。

### 5.3 失败轨迹的分类与边界（不得伪装成负样本或正监督）

| 失败/非成功类型 | 允许的标签/视图 | 不得做什么 | 说明/现状证据 |
|---|---|---|---|
| 当前角色候选有本行独立业务/验证 `FAIL` | 可标 `negative_local_failure`（仅诊断/待批准偏好用途）；不自动进入 SFT 正样本 | 不得把失败代码放进正监督；不得把其他节点/根任务失败传播到本行 | `node_export.py:1047-1063`；`CORE02_ROLE_CONTRACT.md:264-280` |
| 根任务有独立根级反证 | 设计上为 `negative_task_failure`，只限根作用域 | 不得传播到子节点；不得由 `task_outcome != PASS` 推导 | `CORE02_ROLE_CONTRACT.md:270`；当前 `node_export` 只保留该枚举并校验，没有独立发射路径，`node_export.py:49,1751` |
| `UNKNOWN`、`NOT_RUN`、缺证、validator `UNKNOWN` | `unknown`/`unverified`/`diagnostic_gap` | 不得映射为 `negative_local_failure`/`negative_task_failure`；不得当 PASS | `node_export.py:1063-1072`；`CORE02_ROLE_CONTRACT.md:275-280` |
| 预算/无进展/安全停止 | `stopped_budget`/`stopped_no_progress`/`stopped` | 不得当模型业务失败或负样本 | `node_export.py:1065-1070`；`CORE02_ROLE_CONTRACT.md:272-274` |
| 中断、基础设施、协议/Schema 错误 | `interrupted`/`unknown`/诊断；归因若为 Runtime/基础设施，不应分派给 L1/L2/L3 | 不得因 Runtime 故障给模型负奖励 | `node_export.py:1065-1070`；`failure_attribution.py:31-71` |
| AI Review 的推测 | 仅 advisory / `DIAGNOSTIC`，`role=None` | 不得当独立验证事实或自动触发 L1 派发 | `failure_attribution.py:31-34,51-71` |
| 固定模板/脚本/Mock/人工填充 | `quarantine`/隔离审计，`supervision.eligible=False` | 不得因“结果 PASS”升级为正监督；15 次运行/10 题保持隔离 | `node_export.py:987-1043`；`CORE_AUDIT_20261230.md:7-9,72-80` |
| 外部语义转译/摘要/事后注释（非原生调用） | 隔离知识/表示视图；若无正式 origin/supervision 目标，只能留在候选/审计 | 不得写成 `autonomous_model`、不得造 Work Item/Invocation/Session 来套原生行 Schema | `node_export.py:84-90,1576-1623`；`EXTERNAL...:173-191,287-323` |

### 5.4 成功/失败如何配对、隔离与由谁承载

1. **配对单位。** 只有满足同一 `task_id`、同一 `family/group_id`、同一 `node_id`（或同责任操作）、相同图/节点版本（或记录清楚版本变化）、相同公开可见条件、同一独立检查器的成功与失败尝试，才可构成比较对。不同 family、不同公开事实、不同预算/工具版本、不同验证器不得拼成偏好对。
2. **真实成功与真实失败。** 成功必须是独立验证 `PASS` 且来源/角色边界合法；失败必须是本行独立 `FAIL`。`UNKNOWN`/缺证/停止/中断不进入失败侧。配对前必须固定承诺（预测/候选/可见输入），防止事后挑选“好看的失败”。
3. **与成功轨迹的隔离和共组。** 成功、失败和修订尝试都保留在各自原始 Store/工件；失败行不覆盖成功候选，成功候选也不回写失败历史。它们通过 `LineageRegistry` 的同一 source/family/component 归同组，切分保持同源组隔离（`lineage_registry.py:426-494,760-832`；`node_export.py:2472-2524`）。
4. **角色监督视图如何承载。** 受守卫角色行现有 `origin_class/source_inheritance/supervision/loss_policy/outcome/provenance/group_basis/lineage_refs`（`node_export.py:1564-1623,3109-3155`）；来源继承与角色行内证据可读回。失败行应保留 `row_kind`、`feedback_ref/change_kind`、`failure_class`（L3 现有 `provenance.failure_class`）、`validator_refs`、`source_inheritance` 与 `lineage_refs`；失败归因 ref 目前尚未成为角色行一等字段，需在 M-03/M-13 中补（不能牺牲审计/模型输入隔离）。
5. **负样本与正监督边界。** 当前所有受守卫行 `loss_applicable=False`、`supervised_segments=[]`（`node_export.py:1006-1015,1619-1622`）；即使 `outcome.label=negative_local_failure`，也只表示本行证据上的负候选/诊断，不是 SFT 正目标，也不是自动可用的 RL 负奖励。只有独立审批后的偏好/RL 训练目标和配对 Schema 才能消费失败侧；正式训练入口目前保持关闭。
6. **不把外部数据翻译成“成功/失败故事”。** 外部代码的错误、执行失败或教师的回顾性评价，只能作为外部 verifier/观察证据；只有真实 Minari Runtime 调用产生的失败才能作为原生失败轨迹。T3 翻译/摘要不得补写失败原因或把 hindsight 当过程。

### 5.5 建议的失败审计装置与验收（与实现独立）

- **数据面（M-03，必须）：** 在 Store/导出上增加只读 `failure_ledger` 视图或报告：按 run/task/node/work/round/attempt/call 统计开始、未启动、返回、独立检查 PASS/FAIL/UNKNOWN、业务停止、预算/无进展、中断、协议错误、归因状态与缺失证据；保留原件引用与错误类型，不修改历史行。补齐 `recursive_runtime` 捕获异常时的可读证据引用（能取证则取证，缺证保留原因）。
- **配对/偏好面（D-01/D-05，可后补但须先设计）：** 另立 `preference_pair`/诊断视图，要求 above 条件全绑定、独立审查、同 group 切分；使用 C4 `checked_pair`/`scoring_material` 的“不变量/独立证据”思想，但不把 Quality/Alignment 的旧配对冒充通用失败偏好。需先补 A6 目标行/正式消费者（M-13）。
- **独立反例（必须判红）：**
  1. 把 `UNKNOWN`/`NOT_RUN`/预算停止/中断改写成 `negative_local_failure`；
  2. 把基础设施错误归因给 L1/L2 或自动派发 L1；
  3. 给失败行 `positive_candidate=True` 或 `supervision.eligible=True`；
  4. 同一失败用另一 family/版本/检查器的成功做偏好对；
  5. 删除/覆盖失败原件后伪造成功路径；
  6. 将 15 次固定模板运行或外部翻译行当原生失败/成功样本计权；
  7. 用同一 family 的失败派生存量堆权重。
- **工作量：** 统计/留档/反例门禁 **M-03 = 2 ds単 / 35–60 万 tokens / 2–4 天**；若后续做配对偏好/RL，另计 D-01（4–8 ds単 / 80–200 万 / 10–20 天 + 训练算力），不得在本轮视作已完成。

## 6. 专节二：丰富题型来源——多样性从哪里来，哪些必须补

### 6.1 现有来源与分布（只报可核实事实）

| 来源层 | 当前可核实数量/状态 | 证据与边界 |
|---|---|---|
| 已批准真实仓库源 | **14 个**：Go 3（cobra/gin/echo）、Rust 3（fd/ripgrep/serde）、Java 3（gson/jackson-core/commons-lang）、TypeScript 2（zod/typeorm）、Python 3（flask/click/requests） | `docs/REAL_REPO_APPROVED_SOURCES.md:1-7`；仅批准采原料，生产权限关闭；不等于每个源都能直接产可训练题 |
| 五语历史候选目标 | **60 个**（每语 12）；只覆盖 **13 个**仓库，Flask 0 个 | `P1_05_*_TARGETS_20261229.json`；`P1_05_PY_SAMPLING_20261229.md:8-14,291-292`；`C7_TARGET_REASSESSMENTS_20270101.jsonl` 只读计数 |
| 目标级隔离证据 | Go 12/12 目标级 Go 1.26 harness PASS（上游测试 `NOT_EXECUTED`）；Java 12/12 自建 JDK harness PASS（320 断言）；Python 12/12 目标 pytest PASS；Rust 12 目标/47 passed 0 failed（函数级 rustc）；TS 12 目标中 Zod 32/32 目标测试、TypeORM 24/24 子集测试 | 五份 `P1_05_*_SAMPLING_20261229.md`/JSON；各报告均声明不是仓库级官方构建/全量测试；clone/工具链失败或未跑见各报告 |
| 人工复审/训练资格 | **未证实**：P1-05 报告仍写候选/等待人工复审；C7 60/60 `PRESERVED_TARGET`，`actual_shape=UNKNOWN`、`split=UNKNOWN`，每行缺 `reviewed_mask/dependency_receipt/behavioral_verification/lineage_split` | `P1_05_GO_TARGETS_20261229.json:1031`、`P1_05_TS_TARGETS_20261229.json:976`、`P1_05_RS_TARGETS_20261229.json:1223`；`task_constructor.py:688-708` |
| 历史计划形态分布 | 整函数体 48/60（Go/Python/Rust/TS 各 12）、多关联函数 12/60（Java 12）；微区域/跨模块/Git 回退各 0；20/25 变空 | `C6_INCOMPLETENESS_ROUTING_20270101.md:27-36,91-92`；`C7_TASK_CONSTRUCTOR_20270101.md:25-43` |
| C6 回填与缺证 | 60/60 回填；五维 + 难度共 540 个标量 UNKNOWN（5 维×60 + 4 难度槽×60） | `C6_INCOMPLETENESS_ROUTING_20270101.md:91-92`；`incompleteness.py:13-15,274-298` |
| C7 真实构造/离线构造 | 真实构造 0、真实教师 0、真实新样本 0；Python 离线 5 个唯一任务，覆盖五形态（跨模块 2、回退与跨模块重叠）；真实五语×五形态 25/25 空 | `C7_TASK_CONSTRUCTOR_20270101.md:7-9,25-43,61-77`；`task_constructor.py:143-156,376-548` |
| 15 条固定模板轨迹 | **15 次运行、10 道不同题**；15/15 固定 6 节点/深度 2/2 条依赖；全部固定模板隔离，不进正监督 | `CORE_AUDIT_20261230.md:7-9,49-80`；`node_export.py:987-1043`；`FIX5_G_RULINGS_20270101.md:44` |
| 外层 14 源许可证差异 | 批准清单写部分源为 Apache-2.0/Unlicense，但 Rust manifest 实际为 `MIT OR Apache-2.0`/`Unlicense OR MIT`；当前分类器对复合表达式返回 `review_required` | `P1_05_RS_SAMPLING_20261229.md:18-20`；`real_repo_fim.py:227-331`；只读探针（`MIT OR Apache-2.0`/`Unlicense OR MIT` -> `review_required`） |

### 6.2 多样性的来源结构（不要把“格子填满”当多样性）

1. **来源多样性：** 14 个批准仓库提供不同语言/框架/项目语境，但 60 个候选实际只来自 13 个仓库；每个语言最多 3 个仓库（TS/Python 各 2），且目标数按 repo 分布（Python 6/6、Zod/TypeORM 各 6、其余 4/4/4）。若只按题数统计，会掩盖仓库/家族集中。必须同时报 **独立 repo、独立 family、Task、Node、有效监督 token** 五套分母（overfit 讨论 O-18；`lineage_registry.py` 的 source/family 锚点可复用）。
2. **语言×形态多样性：** 目前只有**历史计划**的 25 格矩阵，20/25 空；`C6` 的 `distribution` 仅是监控/软目标，不强迫采样组合；`C7` 的 `distribution_report` 也只报告实际构造。当前 C7 真实构造只支持 Python，非 Python 返回 `UNKNOWN`（`task_constructor.py:428-429`）。因此，**语言×形态的真实联合分布目前不能用 60 个目标计划来声称**。
3. **任务意图多样性：** 8 类工程意图（功能新增、bugfix/调试、补全、保持行为重构、API/兼容、测试、性能/资源、配置/依赖）**没有生产字段/分布统计**（`incompleteness.py:13-15` 仅六维）；旧 `real_repo_teacher.TASK_KINDS` 的四类（completion/repair/refactor/continuation）属于旧固定队列，不能算 C6/C7 覆盖。必须加 sidecar/软目标（M-04）。
4. **程序行为语义多样性：** 状态管理、异常、数据转换、生命周期、资源、副作用、边界、模块依赖同样无字段/采样统计；C7 的 shape 只描述遮蔽范围，不描述行为类型。应作为独立统计维度，不能和形态/深度写死映射（overfit 讨论:65-80）。
5. **难度分级与多 UNKNOWN 的影响：** C6 有 `target/estimated/teacher_measured/student_measured` 四槽，但 60 个目标全部 4 槽 UNKNOWN（`C6_INCOMPLETENESS_ROUTING_20270101.md:91`），C7 `_assess` 只填 target/estimated，teacher/student 永远 UNKNOWN（`task_constructor.py:541-542`）；C6 路由**明确不按难度决定入口/拓扑**（`incompleteness.py:172-189`；`INCOMPLETENESS_ROUTING.md:20`）。影响是：（a）无法按难度分层采样/验证，不能确认是否只产简单题；（b）无法区分“任务本身难”“缺事实/上下文”“形式化/Schema 难”“模型弱”“Runtime/预算故障”；（c）不能按主观预估虚填“已校准”。应先补测量 ingestion 与校准协议（M-06）；无需为每道题强制补齐再入池，但进入正式生产的数据必须能报告实测分层与缺证分母。
6. **C6/C7 衍生题本身的来源：** C7 的构造器把遮蔽范围变成五种形态、可验证恢复和独立检查，但只在 Python 离线；其教师/评审/评估均为可注入回调，当前真实教师 0（`task_constructor.py:365-375`；`C7_TASK_CONSTRUCTOR_20270101.md:7-9`）。可以复用其构造机制，但必须补真实多语言/真实教师与独立人类/证据审查，不能把 15 条固定模板运行或 5 条 Python 离线样例当“丰富题库”。
7. **状态多样性：** 失败、部分通过、UNKNOWN、预算停止、中断、未启动、重试、回馈修订必须分别统计（见 §5）；只用 PASS 数会系统性偏向一次成功浅任务。`node_export` 已有标签枚举与基础分母，但仍缺统一台账/失败配对（M-03）。

### 6.3 正式生产前必须 vs 可后补（题型来源）

| 类别 | 正式生产前必须 | 可后补及代价 |
|---|---|---|
| 来源准入 | 任何被正式使用的目标必须有人工/独立证据复审、依赖/行为验证、切分登记；14 个批准源与 13 个目标仓库的差异要如实报告；Rust 复合许可须先清权或该题不入生产 | 若暂不采用全部 60 个，可不把其作为正式输入；代价是覆盖展示较窄，但比把候选当合格数据安全。D-08 2–4 ds単 / 4–8 天。 |
| 多语言与形态 | 若生产范围宣称 Go/Java/Rust/TS 或多形态，必须有 C7 真实构造器、真实遮蔽/依赖/行为测试与独立复核（M-14：5–8 ds単 / 100–220 万 / 8–14 天） | 若暂缓，必须把生产范围明确限定在已真实验证的 Python/子集，报告其余形态×语言为空；否则产生“虚假覆盖”与语言偏置。D-07 不建议硬填 25 格（5–8 ds単 / 8–14 天，且可能为配额造题）。 |
| 意图/行为/难度 | M-04 意图/行为语义统计与软目标；M-06 测量 ingestion + 校准协议；M-07 测试充分性变异、M-11 family/近重复/benchmark 隔离，均必须在正式生产前 | 完整学生驱动动态采样（D-05，2–3 ds単 / 4–8 天 + 真实学生）可后补；延后时用 soft target 与人工调度，不能声称“已按学习曲线优化”。 |
| 外部题源 | 采用外部数据时的许可、血缘、provenance、桥接 rollout（X-01..X-04）必须先过；外部 benchmark/reserved 永不进训练 | 外部路线整体可后补；延后时保留内部可验证路线，代价是知识覆盖和跨仓迁移证据较弱；不要用外部大数据掩盖内部单一来源/固定模板偏置。 |
| 外部派生/改写 | 若采用，必须保留原题/源/许可/版本、同族关系和独立验证；不得把同一原题的 I/O 变体计作独立题族 | 完整外部衍生题库、Magicoder/OpenCoder 等可后补；代价是短期题型少，但不会引入未清权权利或伪造自主轨迹。 |

## 7. 专节三：外部数据路线重点审计

**总判断：** 外部数据研究 v0.1 的方法框架和风险清单有价值，但当前仓库没有任何可复用的“外部数据已清权/已接入/已可训练”事实。外部路线必须先作为**隔离研究项目**完成许可、来源与血缘、非原生轨迹标识、受守卫桥接 rollout、风格与复用验证；不能拿外部数据绕过 CORE/D4 门禁或填补内部真实样本不足。

### 7.1 许可清权：各外部数据源、衍生/转译后权利、商用与发布边界

#### 7.1.1 仓库现有许可/来源门禁能做什么、不能做什么

| 现有组件 | 能做（真实） | 不能做（缺） |
|---|---|---|
| `real_repo_fim.classify_license`（`real_repo_fim.py:227-331`） | 对单一 SPDX allowlist 分类；复合表达式返回 `review_required`；硬阻断词/决策返回 `blocked`；显式保存 evidence_refs/obligations | 不能按用途拆分 train/redistribute/commercial/derivative/verifier-only；`allowed` 只表示“离线来源选择”，`formal_training_allowed` 恒 false；不能自动解决复合许可（`MIT OR Apache-2.0`、`Unlicense OR MIT` 目前被拒） |
| `recursive_production.SourceGrant` + `_source`（`recursive_production.py:59-67,427-510`） | 每任务核验 `license_evidence`、`contamination_evidence`、`permission_receipt`；要求 `permission="teacher_context"`、`contamination="clean"`；输出 `training_prohibited=True`、`training_eligible=False` | 无 dataset/license registry；无作者/归属/修改声明/许可证快照链；只支持单一 `teacher_context` 权限；无行级代码/Issue/补丁/镜像的权利拆分；无商用/再分发/衍生/verifier-only 分支 |
| `contamination.ExclusionTable`（`contamination.py:68-100`） | 从冻结 `EXCLUSION_v0.1.md` 读名单/commit，匹配任务/仓库/commit；用于硬排除公开 benchmark 来源 | 仅名单/commit 字符串匹配；不识别外部 benchmark 的变体/翻译/派生/跨语言同源/Primitive；与 `LineageRegistry` 未联动 |
| `training_admission`（`training_admission.py:307-329` 等） | 对已登记来源做 `allowed/denied/UNKNOWN` 与独立证据门禁 | 不替代外部数据集的逐源法律审查；不处理外部教师服务条款、模型权重分发/商用条款 |

**结论：** 现有许可检查适合“内部批准仓库 + 单一明确 SPDX”的离线筛选；对研究文档列出的外部数据集，**不足以做正式清权**。当前对 14 个批准源也要注意：批准清单的简短 SPDX 标签不是每个文件/依赖/实际 manifest 的完整许可；Rust 的复合表达式已被分类器判 `review_required`（见 C-06），不能直接进入 C7 构造。

#### 7.1.2 外部研究 v0.1 许可表逐源核查（仅基于文档声明，仓库未持有清权证据）

| 来源（文档:424-437） | 文档声称/初筛 | 本审计判断与需要补的证据 |
|---|---|---|
| ToolACE | Apache-2.0 | 需固定 dataset revision、许可证正文/哈希、作者/归属、修改说明、数据卡条款；Apache 2.0 也不自动解决教师 API 生成内容或下游模型权重义务。当前未接入。 |
| CodeI/O | ODC-BY | ODC-BY 主要涉及数据库权利，不自动清理每条底层代码/教师输出；需逐源 repo/commit/作者/代码许可、衍生/翻译条款、归属方式；不得把数据库许可当代码许可统一放行。 |
| OpenCodeInstruct | CC BY 4.0 | 需保存作者/来源/许可/修改说明并检查行级代码/数据集条款；商用与分发需独立确认。 |
| SWE-rebench V2.1 / Harbor | CC BY 4.0（文档） | 需逐行核 repo/commit/license、Issue/评论/补丁/容器镜像/测试文件权利；CC BY 不自动覆盖第三方代码或镜像；V2/V2.1 可能重叠。 |
| SWE-Gym / SWE-smith | 文档称研究/工具/轨迹/底层来源另审 | 需固定下载版本、仓库与合成改动权利、环境/镜像和教师条款；不能只凭“公开”导入；SWE-Gym 有官方环境捷径风险。 |
| CodeAlchemy | IBM 特殊 NOTICE，未授予明确许可且不保证第三方权利 | **视为未清权/隔离。** NOTICE 不是放宽许可；原源码未随包分发，逐源清权和商业/衍生边界未证明前不得导入、转译、再分发或用于训练。 |
| Magicoder / StepCodeReasoner | 研究/工具/轨迹/模型/底层来源另有条款 | 仅作方法参考；数据与权重授权未证实；不能按论文规模直接复制。 |
| 任何外部教师 API | 外部研究:437 提醒确认服务条款 | 学校 API 是否允许用其生成内容训练其他模型、是否允许转存/再分发/商用必须确认；未确认则不得将外部原件送入教师 API 或用于训练输出。 |

#### 7.1.3 衍生/转译、商用与发布边界

- **不洗权：** 将代码/题目改写成 BIR/BCS、自然语言需求、角色行、汇总、翻译、paraphrase、AI 改写、抽取 Primitive 或改变文件格式，**不自动改变许可证、数据库权利、归属/notice/share-alike 义务或第三方权利**（外部研究:435 的正确原则；本报告补充：代码/数据集/协议/模型权重应分开管理）。
- **衍生作品：** 翻译/跨语言移植/摘要/改写仍是原来源的衍生或同族数据；保留原作者、许可证、版本、修改说明和源哈希；同源组必须保持一致 split；外部 benchmark 的翻译/移植/派生也不得进入训练。
- **商用/发布：** 需要单独记录 `train_use`、`redistribute`、`commercial_use`、`derivative_allowed`、`verifier_only`、`review_status` 及证据；不能把“可读/可下载”当“可训练/可再分发/可商用”。模型权重分发/服务条款是独立审查对象；本报告不是法律意见，需独立法律/许可人审。
- **实现建议：** 建立 `SourceRegistry`/许可 manifest（不是新冻结 BIR/BCS），外部数据进入前必须绑定许可证原文哈希、作者/归属、逐行/逐源权利和审查人；未知或冲突即隔离。`classify_license` 只做机械辅助，不替代审查；不要把外部复合许可强塞进现有单值 allowlist 绕过人工审查。

### 7.2 血缘同源隔离：NE:D-13 能否承载外部题源、validation/test 与 benchmark 污染

#### 7.2.1 NE:D-13 已落地与缺口（对照 D4-09 与 C-05）

| 能力 | 现状/证据 | 对外部路线的判断 |
|---|---|---|
| 内部来源/题族/任务分组 | `LineageRegistry` 支持 `source_item/family/task_origin/same_root/reserved_set` 锚点、无向边、component 合并、`group_id` 确定性派生；受守卫导出写入 `group_basis/lineage_refs` | **可直接复用**（内部已验离线：CORE10 `ca07_lineage_registry`、17 events/2 usages/3 conflicts；D4-05 §6.5） |
| 跨 run/跨语言同组 | 显式 `translation/paraphrase/variant/fork/clone/duplicate/same_source/same_family` 边可连接；`group_id_from_basis` 合并语言；CORE10 已验跨 root/语言同组 | **需调用方提供可核验边**；当前无自动语义识别；外部题目/翻译必须先登记再入组 |
| split 冲突/已训转测试 | `record_usage` 拒绝同组不同 split，`trained_family_to_test` 记录冲突；同一 component 不能两个 split（`lineage_registry.py:760-862`；`node_export.py:1790-1833`） | **可直接复用**内部冲突门禁；外部 benchmark 需增加“benchmark-only”语义，不能只映射成普通 test/train |
| `reserved_set` 锚点 | 枚举/分组识别中有 `reserved_set`（`lineage_registry.py:23,441`），但无公开 `register_reserved_set`/专用解析 API，`_candidate_components` 无 reserved 参数（:504-533） | **部分**；不能把这当成保留集治理服务；H1–H20/外部 benchmark 保留集仍需新接口与审计 |
| 外部 benchmark 只补充 | 只有 `SPLITS=("train","validation","test")`（`lineage_registry.py:22`）；无 `benchmark_only`/external supplement 策略；`ExclusionTable` 仅名单/commit 且未接 registry | **不能承载**；D4-09 明确未实现，本审计确认 |
| 切分策略与最少评估组 | `CORE02_ROLE_CONTRACT.md:288-290` 要求版本化 `split_policy`、最小评估组、`insufficient_groups`；全仓无实现，`node_export.split_for_group` 仍固定 10 桶（`node_export.py:164-170`） | **必须补**；否则外部小样本可能全落 train/没有有效 validation，或历史切分冲突不可解释 |
| 近重复/语义克隆 | `LineageRegistry` 只接受显式锚点/边；P1-05 只做了 token/AST 初筛（`P1_05_PY_SAMPLING_20261229.md:14,284-298`）；无生产级跨语言语义近重复 | **需改造/新增审查器**；近似分数只能作线索，不能自动断言同源/独立 |
| 生产历史迁移 | 无旧包用途台账迁移服务，只有测试/隔离证据；`D4-09` 要求历史迁移未实现 | **未实现**；旧数据保留原判定，不能自动当正式训练/评测；新版本恢复需独立审查 |

#### 7.2.2 外部题源与内部 validation/test、外部 benchmark 的隔离规则

1. **先分组再派生。** 外部数据集 item/family/repo/commit/版本、外部 benchmark 身份、内部 validation/test 身份、所有翻译/移植/变体/rollout/Primitive 抽取必须在入组前登记；任何派生继承同一 component，不得事后随机切分。
2. **benchmark-only 与 train 互斥。** 外部公开 benchmark（HumanEval+/MBPP+/LiveCodeBench/CoderEval/BaxBench/BackendForge 等，按冻结 `EXCLUSION_v0.1.md`）及由其派生/翻译/移植的题，全部 `benchmark_only`/保留集，禁止进入 train/validation（除非独立批准且不在训练数据中）；其测试/答案/Primitive 也不得经检索进入训练。当前 `ExclusionTable` 只能挡名单/commit，必须与 LineageRegistry 联合并在 C5 snapshot/检索处再检查。
3. **validation/test 不可被“外部更漂亮”替代。** `NE:D-13` 正式例外仍待用户决定（A6:41-48）；在未批准前，保持内部 non-empty validation/test；外部 benchmark 只能作独立补充评测，不得作为免除内部评估组的替代。若用户选择 B（批准外部 holdout 替代），必须另立独立审查、预注册分母、跨库去重证据、历史训练/调参用途台账；不得在本审计中默认开放。
4. **冲突处理。** 新边使旧 split 冲突时，隔离受影响 component，保留旧包和原 split 历史；不能静默移动已训家族去 test（`trained_family_to_test`）；只有经独立审查的新版本才能恢复批准用途。
5. **模型基座污染。** 外部公开 benchmark/代码可能已存在于基座预训练；只能声明不确定性，不能声称“未命中即无污染”；应保留 source/training-cutoff 证据与新的时间/未见族留出。`ExclusionTable` 仅名单不是完整污染证明（A1 报告已披露 BackendForge/CoderEval 等缺口）。

### 7.3 转译不伪造原生轨迹：真实信号、构造信号与 provenance

#### 7.3.1 T0–T3/N 路径与仓库真实落点

| 路径 | 外部研究定义 | 仓库现状/可复用 | 不能声称什么 |
|---|---|---|---|
| T0 确定性规范化 | JSON/路径/ID/字段/模板/loss 片段映射（:143） | 角色/导出的机械适配与 digest 可复用（`role_schema.py`、`node_export.py`）；`training_consumption` 只做离线八视图 mask | 不能新增语义/拆分/需求；不能把 T0 产出说成模型决策 |
| T1 静态分析 | AST/作用域/类型/CFG/DFG/调用图/效果（:144） | `real_repo_fim.py`、`task_constructor.py:143-346`、`real_repo_teacher` 的 Python 解析/依赖证据；C6 `mask_observation` | 只支持已核实 Python 子集；动态分派/反射/alias/并发/隐式效果缺证必须 UNKNOWN |
| T2 实际执行/replay | 冻结镜像、真实执行、状态/输出/锚点/变异（:145） | `task_constructor.evaluate` 回调、`L3PatchVerifier`/`FixtureTestRunner` 离线；P1-05 目标级 harness 仅局部 | 不能把一次性目标级测试说成全域契约证明；外部容器/依赖未接入；缺执行必须 UNKNOWN |
| T3 AI 语义转译 | 把可见材料转成 BIR/BCS、Primitive 描述、角色 Schema 或局部推理说明（:146） | **没有通用 translator/normalizer**；`requirement_origin` 可记录 R2/review，但不能把译文当原生调用 | 译文是构造的表示监督/知识，不是模型自主分解或原生局部推理；必须标 `hindsight`/translation；不得伪造未来答案进入当时输入 |
| N 原生 rollout | 遮蔽答案后通过真实 Minari Runtime/独立角色/状态决策（:147） | `ProductionRuntime` + `SourceGrant` + `role/2` + Store 可复用；当前真实教师 0、外部 adapter 0、正式生产关闭 | 只有真实调用产生 Work Item/Round/Invocation/Node 版本才可称原生；T3/AST/事后解释不能补造这些身份 |

#### 7.3.2 哪些监督信号真实、哪些是构造的

| 信号类别 | 真实来源 | 构造/派生部分（必须标记） | 不能冒充 |
|---|---|---|---|
| 外部题面/代码/Issue/测试 | 外部数据集/仓库原文、固定 revision/blob/hash | 清洗、摘要、改写、翻译、语言移植、跨语言等价映射 | 不能把翻译后的文本说成原作者原话；不能把重排的题面说成原 Issue |
| 静态事实 | 可复核 AST/作用域/类型/调用/依赖证据 | 解释性自然语言标签、假设、AI 归纳 | 不能把猜测当类型/依赖证明；缺证应 UNKNOWN |
| 执行/状态观察 | 真实执行器/测试/锚点的输入输出与中间状态（对应输入/环境） | 事后挑选锚点、对齐/归一化、hindsight 解释 | 不能把事后观察当预测前已知；不能伪造未返回的教师内部 CoT |
| 外部参考实现/补丁 | 原始仓库/patch/测试 | 遮蔽、重构、缺陷注入、反事实替换 | 不能把 gold patch/未来测试放进 L1/L2 输入；不能把重构后的实现当原作者实现 |
| Minari 原生决策 | 真实 Runtime 的模型请求/原始响应/输出/动作/轮次/反馈/独立检查 | T3 译文、事后补写的理由、自动评分、人工填充 | 不能把外部译文或事后拼装当 `autonomous_model`；不能把未选合法方案标负 |
| 评分/偏好 | 独立可读证据与真实候选对比（C4 `checked_pair`） | 教师软评分、来源/长度启发式、来源分类器 | 不能把软评分当硬验证；不能把来源分类器当训练奖赏；未执行/缺证不得为负 |
| 教材/训练目标 | 独立批准的知识/表示监督（如果获批） | 目标选择、课程权重、mask、loss policy、训练标签 | 不能强行塞进 `positive_candidate`；需要新的 origin/supervision/target/loss 设计审批 |

#### 7.3.3 provenance 与身份要求

- **现状：** `node_export._ORIGINS` 只有 `autonomous_model/deterministic_runtime/fixed_template_control/scripted_or_mock/human_filled/unknown`（`node_export.py:84-90`）；`provenance` 含 adapter/candidate/decision/source_kind/raw_ref/adapted_ref/permission_ref/http_attempts 与 L1/L2/L3 局部字段（:3126-3148）。没有 `external/native source_origin`、`generation_method`、`temporal_relation`、`supervision_target`；没有外部数据集的 dataset revision/license ref。
- **建议：** 先在审计侧 manifest 加正交轴（`source_origin`, `generation_method`, `temporal_relation`, `evidence`, `supervision_target`, `eligibility`, `license_review_ref`, `family_ref`），不把 dataset_name/license/最终标签放进模型输入；若要让训练消费者使用外部知识，必须另经正式 Schema/审批扩展 `origin_class` 或新的隔离知识记录类型，不能把 external translation 硬映射为 `autonomous_model`。
- **禁止：** 为了满足现有行必填字段而合成 `work_item_id`/`invocation_id`/`session_id`/`PASS` 回执；把完整答案按 AST/句子切块后补父节点/队列；把 hindsight 解释写成“当时推理”；把外部 benchmark 的 gold/测试/Primitive 放回训练检索。

### 7.4 桥接 rollout 成本：真实教师调用量/成本/质量与原生生产对比

#### 7.4.1 当前可核实事实

- **真实教师调用为 0。** 当前工作树/报告没有真实生产 rollout；`ProductionRuntime` 在离线探针里要求 `httpx.MockTransport`（`recursive_production.py:287-307`），`configs/data_factory.json` 经 D4 只读核对为 `network_enabled=false`、`paid_provider_enabled=false`、`max_paid_budget=0`（D4:171）；真实试生产需用户另行批准 provider、路由、预算与停止条件（D4:193-194）。
- **历史真实调用只可作量级锚点，不能当动态生产。** RD-09 r6：单题 9 次学校调用/28,741 tokens（`rd09-trial-20261230-r6/summary.json:21-49`）；EXP-10 r1：10 题 84 次调用/232,329 tokens（`exp10-expansion-20261230-r1/summary.json:27-237`）。两批均为固定模板/旧链路，`CORE_AUDIT` 已判其核心递归验收不合格（`CORE_AUDIT_20261230.md:49-61`）。
- **成本单位必须是有效监督 token/独立 family/通过独立验证的任务。** 不能用原始数据行数、dataset token 总量或导出 JSONL 行数替代；D4/CA-08 已要求按任务、调用、角色、有效监督 token 分账。

#### 7.4.2 三种外部路线的成本结构（估算，不是报价）

| 路线 | 需要多少教师调用 | 成本量级（估算） | 得到什么/得不到什么 |
|---|---|---|---|
| **E 外部知识/执行/回顾性转译**（无新原生 rollout） | 可能 0（确定性/实际执行/静态分析）或 T3 译注调用；不产生原生决策轮次 | 低：T0/T1/T2 主要是本地工具/执行成本；T3 若每样本 1–3 次小调用，按 1–10k tokens/样本量级；30–50 个 family 试点约 5–30 万 teacher tokens | 得到知识、状态观察、表示/执行证据；**得不到** Minari 原生自主分解、节点路由、缺口升级、失败修订等决策监督。不能把 E 当 B/N。 |
| **B 外部题源 → Minari 原生桥接 rollout** | 每题按真实 Runtime 调用 L1/L2/L3、检查/反馈/重试；不是一次整题调用 | 以历史固定模板 23–29k tokens/题为参照，动态多轮/反馈后可按 **30–80k tokens/题** 估算；30–50 个 family 约 **120–600 万 teacher tokens、300–700 次调用**，加适配/验证/重试；墙钟 4–10 天（受 6.8 秒最小间隔、失败重试、独立检查制约） | 得到真实 Minari 行为监督，且外源题仍标 external source；成本不低于原生题，不能靠外部题省掉原生调度/多轮/失败 revision 成本；质量取决于任务可验证性、角色投影、许可和是否泄漏。 |
| **N 原生题源原生 rollout** | 每道内部题按真实受守卫 Runtime 调用 | 以现有真实锚点约 20–30k tokens/固定模板题；真实动态守卫多轮可能 **30–100k tokens/题**（没有真实数据，不能给点估计）；外部路线不减少此成本 | 原生题源与原生决策一致；但题源/意图/难度覆盖面可能窄。E/B/N 应按实际有效监督 token 配比，不按源文件量。 |

**质量成本联动：** 桥接不是“把外部题丢给 27B 再跑一次”就自动得到高质量轨迹。必须保留：任务/源/版本、公开/私有域、独立 oracle、角色局部投影、失败/UNKNOWN/停止分母、来源/许可/血缘；若教师在桥接中失败，不能用一个强教师补写成功答案来冒充成功轨迹。若某批真实桥接在同等预算下独立 PASS 率低，应按预算/任务质量停止或调整，不应降低验证标准。

**规模建议：** 外部研究提出 30–50 个独立 family 的可行性规模；本审计同意只作小批试验（不是统计保证），且应在核心 M 项完成后、用户批准真实预算与 provider 后再跑；不能一次导入 CodeAlchemy 976.6B token 级语料。

### 7.5 风格对齐：L0 条件化风格与外部数据风格冲突如何处理

1. **现状：** 设计上 L0 只内化条件化风格、工具/询问/路由/交付，不承担代码求解（`docs/decisions.md:71`；`MODEL_AND_TRAINING.md:382-385`）；`role_schema.py:54-106` 对 L0/L1/L2/L3 输出有不同结构；`recursive_production._project_teacher` 只投影当前角色可见内容（`recursive_production.py:666-786`）；`training_consumption.py:128-139,197-265` 仍是旧八视图的 `prompt/completion` 渲染，不能直接渲染受守卫角色行。
2. **冲突点：**
   - 外部数据集常是“整题 Agent 轨迹 / 长自然语言 CoT / 一次给完整代码”，会诱导 L0 变成通用求解器或让 L2 学习全局答案；
   - 外部代码注释、命名、模板和语言风格比 Minari 协议文本多，统一风格会损失外部知识真实性；不统一又可能让模型把外部格式当 Minari wire；
   - L0 的“条件化风格”要求对用户/上下文/权限条件敏感，外部通用对话不包含 Minari 路由/权限/缺口状态，不能直接作 L0 原生决策标签。
3. **处理原则（外部研究:225-247 的方向正确，需落到实现门禁）：**
   - **强一致：** 协议、控制动作、角色边界、可见性、证据纪律、UNKNOWN/停止/权限规则；全部走现有 `role/2`/局部投影与 Validator，不另造 BIR 方言。
   - **半结构化：** 局部推理的“状态/依据/结论/下一动作”用统一语义段，长度/语言/代码风格保留多样性；不强制模型输出长 CoT。
   - **角色内对齐：** L0 的语言/人格/工具风格与 L2 的状态化推理本来就不同，不要求四层文本趋同；同一角色内共享字段、词汇、UNKNOWN、校验量规和模板边界。
   - **L0 外部数据边界：** 若用外部对话/工具数据，只投影为 L0 允许的只读查询、澄清、路由、停止、交付风格；不得把 L0 训练成直接写代码/修改仓库的通用 Agent；外部风格数据不得冒充 Minari 原生路由/恢复标签。
   - **统一 Normalizer（M-12）：** 先做确定性分段/模板/mask/审计字段剥离；保留原始外部文本和原始 rollout，不把外部风格改写成统一假原始记录；来源/dataset/license/最终标签永不进入模型输入；不同基座使用各自 tokenizer/chat template，但语义视图与 loss 段一致。
   - **诊断而非训练奖赏：** 来源分类器只用于检测“模型按来源/模板走捷径”；同时做同义改写不变性与证据改变反事实；不要把分类器 AUC 当质量指标，更不把“消灭来源差异”当目标。

### 7.6 与现有 C6/C7/C4/C5/Store 等复用的真实性逐项判定

| 现有组件 | 判定 | 真实可复用/证据 | 缺的接线/不能声称 |
|---|---|---|---|
| **C6 六维与路由**（`incompleteness.py`） | **可直接复用 + 需改造** | `PACKET/assess/routing_record`、六维、难度四槽、`distribution`、`requirement_origin` R0–R3 真实；ProductionRuntime.start 已接 `routing_source`（`recursive_production.py:534-590`） | 缺 intent/行为语义；缺外部 dataset/license/provenance 与外部 route 入口；不能把 `estimated` 当实测；外部题仍需逐项 C6 证据，C6 不强制按来源写死路径 |
| **C7 Task Constructor**（`task_constructor.py`） | **可直接复用（Python 子集）+ 需改造** | 遮蔽/恢复、真实 Git 父提交、依赖 receipt、original/masked/restored 三路检查、C6 路由、血缘分组与 60 目标重评真实（离线）；`TaskConstructor.construct` 可注入 teacher/review/evaluate | 只支持 Python（:143-156,428-429）；无真实多语言 builder、真实教师/真实新样本 0；没有题目级变异测试/完整人工复审；外部题还需 adapter（不能把外部题硬塞进模型独立构造器） |
| **C4 多候选评分**（`recursive_scoring.py`/`scoring_material.py`） | **可直接复用（局部）+ 不可冒充 OR 辅助** | `run/evaluate/choose/reconcile`、Quality/Alignment 双视图、低分再采样/修订、未选 `negative_sample=False`、反事实配对/根审核真实离线（`C4` 报告）；ProductionRuntime 有 `_scoring_batch` 接线 | 仅局部候选评分，不等于原生递归规划；`or_selection.model.quality_score_assist` 为 `implemented=False`（`or_selection.py:31-34`），无 OR 评分接线；外部桥接尚无可用的训练/导出适配；真实评分教师 0 |
| **C5 Primitive 检索/提名**（`recursive_primitives.py`/`retrieval_v012.py`） | **可直接复用（机制）+ 需改造（评测/外部）** | 词法 Top-N、三值判定、曝光/候选对账、L1/L2 提名、独立 Retriever 导出、`research_rows` 真实离线（C5 报告）；`retrieve` 区分 selectable/visible | 无外部来源/license 传播、无评测 Primitive 冻结快照、无排名扰动/难负例/无匹配/未见组合 eval；未知/未曝光/未选已有不标负，但训练课程未实现；不能把检索器内建排名当“证明学会契约” |
| **Runtime / ProductionRuntime**（`recursive_runtime.py`/`recursive_production.py`） | **可直接复用（内部受守卫）+ 需改造（外部接入）** | 局部投影、SourceGrant、NodeQueue/Rounds/OR/独立验证/Store/来源继承真实；CORE10 离线受守卫 42 场景/62 任务/213 调用通过 | 只接受 `httpx.MockTransport` 离线或固定 free provider；没有外部 adapter/batch session/source registry；真实教师 0；`expected_model` 单模型 pin；外部调用需单独授权/限速/预算；不能新建第二 Runtime |
| **Validator / BIR/BCS/Primitive** | **可直接复用，必须冻结** | `validate_behavior(..., semantic_kernel=True)`、`L3PatchVerifier`/`FixtureTestRunner`、冻结 Validator/coverage；CORE10 离线语义/凭证门禁通过 | 不改冻结 BIR/BCS/Primitive/Validator/coverage；外部知识不能以“更优雅”为由改写协议；没有完整 BIR 解释器；外部代码/Issue 没有天然 BIR 映射，需独立验证 |
| **Store / 工件摘要** | **可直接复用，需外置来源登记** | SQLite/content-addressed digest、原始请求/响应/事件/轮次/对账真实（`common/storage.py`、`CORE10` 213 调用对账）；受守卫导出可读回 | 没有外部 dataset/registry/session 表；外部原件和工作轨迹不能复制整个 Store 冒充原生；需要 SourceRegistry/manifest 作为审计边车；跨 Store 导入必须验证摘要来源 |
| **LineageRegistry** | **可直接复用（内部）+ 需改造（外部/切分）** | 锚点/边/component/split 冲突/摘要读回/受守卫导出联动真实（`lineage_registry.py`；CORE10 `ca07_lineage_registry`） | 无 `benchmark_only`、无公开 reserved-set 服务/历史迁移、无 `split_policy/min_groups`、无语义近重复、与 `ExclusionTable` 未联动；不能声称可承载外部 benchmark |
| **NodeExport / 受守卫角色视图** | **可直接复用（隔离读回）+ 需改造（训练）** | `export_guarded_role_supervision`/`consume_guarded_role_supervision`、角色/审计行分离、19 类 manifest 篡改/NOT_RUN 缺证/正式拒绝、lineage refs；CORE10 CA-07 10 行/10 调用、positive=0、formal=0 | `SCHEMA_VERSION` 仍旧 `rd10-node-view-0.1`、`row_kind` 旧枚举（D4-08）；未迁 A6 目标行；L1 隔离门禁缺（C-02）；`loss_policy` 恒不可用；无外部 origin/benchmark 字段；正式消费关闭 |
| **`training_consumption.py` / 训练 renderer** | **名义复用实为新建（不能直接复用）** | 仅离线八视图 `prompt/completion` + byte tokenizer + tiny bigram smoke（`training_consumption.py:1-8,128-139,197-330`）；不读取受守卫 `input/output` 行 | 不能把 `training_consumption` 直接接到 guarded role rows：形状/mask/字段/模板均不匹配；M-12 必须新建 Normalizer/适配层并保留原 rollout；不能以 tiny smoke 替代真实模型/训练验证 |
| **ExclusionTable / contamination** | **可直接复用（硬排除）+ 需改造** | 冻结 `EXCLUSION_v0.1.md`、名单/commit 匹配、违规硬拒绝（`contamination.py:68-100`；CORE10 排除身份 0 泄漏） | 仅名单/commit，不覆盖外部 benchmark 变体/翻译/Primitive/近重复/model cutoff；未与 LineageRegistry 双向强制；不能当“全污染已清”的证明 |

### 7.7 外部路线的正式生产前判定与成本汇总

- **不采用外部数据：** 外部路线不必成为核心生产阻断；但必须明确生产数据是内部来源，不能宣称覆盖外部桥接/跨知识迁移；核心 M-01..M-13 仍必须完成。
- **采用外部数据：** 以下条件项**全部成为正式生产/训练前必须**：X-01 许可/Source Registry、X-02 外部 Adapter/T0–T2/来源与身份隔离、X-03 Bridge/EBN/风格监控/外部训练视图、X-04 小批真实桥接 rollout（用户另批预算与 provider）。合计实现约 **9–15 ds単 / 185–380 万 tokens / 17–30 天**（含独立审查，不含教师 rollout）；真实桥接试验另估 **120–600 万 teacher tokens / 300–700 次调用 / 4–10 天**。这些是量级估算，实际以 provider、限速、学生/教师工具成本为准。
- **延后代价：** 外部路线延后可保留内部可验证路线，代价是知识覆盖、跨仓库/跨语言迁移与外部 bridge 证据不足；缓解方式是先完成核心 M 项、把内部 14 源/多形态真实验证做扎实。**不能以外部数据“更优雅”作为不补核心过拟合门禁的理由（符合用户 2027-01-02 定调）。**

## 8. 独立验收与变异/反例矩阵（先于实现固定，不替代原 CA）

> 验收口径沿用 `CORE_ACCEPTANCE.md` 与 CA-09 的独立性原则：实现者自测只计开发证据；独立审查者在实现前固定留出题、oracle、反例、变异与阈值，检查原始请求/响应、调度事件、Store、导出与消费回执。以下为跨本报告必须项的最小反例集，不改变既有 CA-01..10。

| 编号 | 注入/反例 | 期望必须拒绝或保留为 | 对应必须项 |
|---|---|---|---|
| V-01 | 把 `UNKNOWN`/`NOT_RUN`/预算停止/中断改成 `negative_local_failure` 或 `negative_task_failure` | 保留 `unknown`/`unverified`/`stopped_*`/`interrupted`，不得进负样本/正监督 | M-03、M-13 |
| V-02 | 基础设施/协议/Schema 错误归因给 L1/L2，或 AI Review 直接派发 L1 | `DIAGNOSTIC`/`role=None`/Runtime 归因；不自动派发 L1；AI Review 只 advisory | M-03、M-09 |
| V-03 | 给失败候选或隔离候选置 `positive_candidate=True`/`supervision.eligible=True` | 拒绝整行/包；只保留隔离审计、loss 不可用 | M-02、M-03、M-13 |
| V-04 | 注入 `autonomous_model` L1 + 已验证来源 + PASS，观察是否进入正式分解训练视图 | L1 分解/修订监督仍留在隔离证据，不得进正式自主分解训练集 | M-02、M-13 |
| V-05 | 把失败与成功强行配成偏好对（跨 family/版本/公开条件/检查器），或同族多派生重复计权 | 配对拒绝/隔离；同 family 不跨 split；不虚增独立题/token | M-03、M-11 |
| V-06 | 把 15 次固定模板运行或外部翻译行写成 `autonomous_model`/原生调用 | 保持 `fixed_template_control`/`scripted_or_mock`/外部隔离；不得合成 node/work/invocation/session | M-02、M-13、E-08/E-14 |
| V-07 | 用 shape/预估/教师主观分填实测难度，或以 `estimated` 替代 teacher/student measured | 必须保持 UNKNOWN/拒绝；不得按难度写死入口/拓扑 | M-06 |
| V-08 | 语义错误候选仍能通过任务测试，或 C7 把测试不足题标 CONSTRUCTED | 变异测试必须判题目测试不充分/拒绝该题；不能用工程门禁变异代替 | M-07 |
| V-09 | 外部 benchmark/其翻译/派生/抽取 Primitive 进入 train 或训练检索；或已训 family 被移入 test | LineageRegistry/ExclusionTable 冲突拒绝或隔离；Primitive 评测快照固定；不能“只补充变训练” | M-05、M-11 |
| V-10 | 把外部普通 Agent 完整轨迹直接喂给 L2，或把 dataset/license/答案/审计字段带进模型输入 | 局部可见性/leak scan 必须拒绝；目标行只含允许输入，来源/许可只进审计 | M-12、M-13、E-11/E-13 |
| V-11 | 对 OR 多合法候选无依据选择第一条，或 C4 软分覆盖硬验证/冒充 OR 质量辅助 | 无依据必须 `STRATEGY_UNCOVERED`（不取首项/不随机）；`model.quality_score_assist` 未实现不得伪造凭证 | M-08、M-09 |
| V-12 | 评测用 Primitive 由测试题提炼后进入检索；或同一原题的多语言/IPv 变体拆到不同 split | 评测 source 进检索/训练必须拒绝；同源跨语言/跨变体必须同组 | M-05、M-11 |
| V-13 | 用一组小改动/模板通过目标级测试就宣称 60 题人工复审/五语覆盖；或把候选目标计为可训练数据 | 分母/缺件/actual_shape/split UNKNOWN 保留；目标级测试≠人工复审≠正式训练 | M-01、M-04、M-14 |
| V-14 | 变动输入/事实/预算后调度仍固定走同一角色/拓扑（固定状态流） | 配对反事实必须随状态改变，否则拒绝；不能以形状方差替代因果证据 | M-04、M-09、M-10、§7 复验 |

**独立验收的最低证据包：** 原始请求/响应（含模型、端点/摘要、usage、时间）；状态/调度/轮次/通知/失败事件；独立提供者/验证器原件（可读、版本绑定、不可读则 UNKNOWN）；导出包/manifest/bundle_id 与只读 Store 重放；每个分母（尝试、未启动、有效、失败、缺证、停止、中断、隔离、实际监督 token、独立 family）；变异脚本与逐字节恢复/仓库不变证明。**禁止：** 修改既有测试断言把失败写成通过；追认保留失败；把本报告估算写成实测；把 Mock/fixture 当正式生产/训练。

## 9. 转交用户决断项（选项与代价）

> 以下均为待决，不写“用户已确认”。用户 2027-01-02 已定调“过拟合缺陷在正式生产前补好，不是 MVP 迭代；即使有更优雅的外部数据解法，原问题也得审计补好”。仍需用户明确选择范围、顺序和例外。

### U-01 核心过拟合修复的生产前范围与放行顺序

- **A（推荐）**：把 M-01..M-13 作为正式生产/训练导出前的核心必须项，按成本由低到高推进；若宣称多语言覆盖，再加 M-14。**代价：** 约 33–46 ds単 / 675–1305 万 tokens / 46–79 个顺序日（M-14 另 5–8 ds単 / 8–14 天）；周期显著长于“先出数”，但避免高迁移成本返工。
- **B**：先做 Python-only 受控试生产：M-01..M-13 核心保留，但不做 M-14，正式范围只限 Python 已验子集，明确报告 24/25 等空格。**代价：** 少 M-14 的 5–8 ds単，但不具备五语覆盖/迁移证据，后续还要补。
- **C**：只做最便宜的紧急子集（如 M-01/M-02/M-03/M-04/M-06/M-07），把 M-09..M-13 押后。**代价：** 短期省约 20–30 ds単，但会保留正式训练/导出结构性缺口（A6 目标行、loss mask、正式消费者、失败闭环），与用户“不是 MVP”定调冲突，后续返工成本最高；不推荐。

### U-02 “五语各 12 目标复审通过”这一冲突口径如何处置

- **A（推荐先做）**：以仓库证据为准，把 60 个目标统一写为“五语各 12 个候选目标已生成并通过目标级隔离测试；C7 重评 60/60 PRESERVED_TARGET，人工复审/可训练未证实”；在本审计修正报告和后续引用。**代价：** 约 0.5–1 ds単 / 0.5–1 天；短期不能把 60 题当扩充训练量，但口径真实。
- **B**：组织独立人工复审 + 仓库级 clone/build/test（至少选定语言/全部 60 题），补齐 reviewed_mask、dependency_receipt、behavioral_verification、lineage_split。**代价：** 2–4 ds単 / 40–90 万 tokens / 4–8 天（不含外部网络/工具链/人工排期）；可解锁真实目标覆盖，但仍不能跳过 M-14 与正式门禁。
- **C**：只用已经跑通目标测试的 Python 子集（12 个 Python 目标/C7 5 个离线构造），其余语言标 UNKNOWN 并不声称覆盖。**代价：** 成本最低，但多语言/多形态覆盖不足，可能继续 Python 单形态偏置。

### U-03 L1 分解监督隔离：代码硬门禁 vs 依赖现有 origin 隔离

- **A（推荐）**：实施 M-02：在受守卫导出/消费门禁对 L1 行强制 `supervision.eligible=False`（或等价隔离原因），补正/负测试与变异。**代价：** 1 ds単 / 20–35 万 / 1–2 天；明确保护未来 `autonomous_model` L1 不进入正式分解训练。
- **B**：只让外部消费者/训练器过滤 L1，不改导出/Schema。**代价：** 约 0.5 ds単 / 10–20 万 / 0.5–1 天；旧包/预览仍可能把 L1 显示为可训练，审计与迁移风险较高。
- **C**：维持现状，只依赖 `fixed_template_control` 把当前 15 次/10 题的 L1 行挡住。**代价：** 0 当前成本；未来真实自主 L1 质量检查时存在泄露进正监督的结构性风险，不推荐。

### U-04 失败轨迹的数据模型：A6 扩展 vs sidecar vs 维持现状

- **A（推荐长期）**：批准在 A6/角色监督体系内增加明确的失败诊断/配对/偏好视图与字段（`scope`、`failure_attribution_ref`、`pair_ref`、`temporal_relation`、`eligibility`、`supervision_target`），坚持只有独立本地 FAIL 可为负候选、UNKNOWN/停止/中断不入负。**代价：** M-03 + A6 迁移约 3–5 ds単 / 60–110 万 / 5–8 天，属于正式设计变更，需独立复验。
- **B**：先做 sidecar `failure_ledger`/pair JSONL（不改 A6 目标行），待训练准入时再合并。**代价：** 2 ds単 / 35–60 万 / 2–4 天；较快保留失败证据与分母，但消费者需双源关联、后续迁移有重复工作。
- **C**：只用当前 `quarantine`/`negative_local_failure` 标签和 Store 原件，不做配对/导出。**代价：** 0 现在；失败轨迹不可系统利用，过拟合审计无法闭环，后续重做成本高；不推荐。

### U-05 NE:D-13 外部 benchmark、validation/test 替代与历史冲突恢复

- **A（推荐当前）**：保持内部非空 validation/test；外部 benchmark 只能 `benchmark_only` 补充评估，禁止进 train/validation；历史冲突组只隔离/留存，不自动恢复正式用途；按 M-11 补 `split_policy/min_groups`、保留集和迁移台账。**代价：** 4–6 ds単 / 80–160 万 / 6–10 天；外部评估需独立补集，不能拿它替代内部留出。
- **B**：批准 A6 的外部 holdout 替代（选项 B）：预注册外部评估集可替代内部 validation/test，但须独立证明跨库去重、组数/分母充分、历史训练/调参用途可查。**代价：** 额外 2–4 ds単 / 40–80 万 / 4–8 天 + 独立审查；灵活但永久削弱“内部完整可重放”的简单性，且模型基座污染不确定性仍在。
- **C**：允许已跨 split 的冲突组经独立复验恢复正式用途（A6 选项 C）。**代价：** 额外审查与历史用途追踪；已训练或用途缺证组仍绝不能转评估；不推荐在训练前放宽。

### U-06 外部数据路线是否并行、何时启动

- **A（推荐）**：外部数据与核心 M 项解耦，先完成 M-01..M-13；外部只作为独立研究轨道，等核心门禁闭环后再决定是否试点。**代价：** 外部知识覆盖/跨仓迁移证据晚到；但不拖慢核心，也不让外部方案掩盖原问题。
- **B**：允许“只读/离线许可盘点与 manifest 草案”与核心 M 并行，不做真实教师调用、不写入正式生产、不把外部行导入训练。**代价：** X-01 部分 2–3 ds単 / 35–70 万 / 3–5 天，协调成本；可提前发现许可硬阻断、缩短后续路径，仍不解除任何核心门禁。
- **C**：把外部原生桥接作为正式生产的主要/优先路线，核心 M 被延后或部分跳过。**代价：** X-01..X-04 约 9–15 ds単 / 185–380 万实现 tokens / 17–30 天 + 120–600 万 teacher tokens / 4–10 天 rollout；且不能解决内部过拟合缺陷，违反用户定调；不推荐。

### U-07 外部来源清权范围与首批候选

- **A（推荐）**：任何外部数据集进入前必须做逐源/逐行 Source/License Registry 与独立审查；首批只选能核到代码/Issue/补丁/镜像/教师 API 条款的来源；CodeAlchemy 在 NOTICE/第三方权利未清前不导入。**代价：** X-01 2–3 ds単 / 35–70 万 / 3–5 天 + 法律/人审排期；最稳健但可能发现多个源不可用。
- **B**：更保守，只使用与内部同样“明确仓库许可 + 自己控制或独立可验证执行”的源，不采用数据卡许可不清或 teacher 生成内容条款不清的数据集。**代价：** 法律风险最低、知识覆盖更窄；可能放弃大部分外部数据规模收益。
- **C**：按外部研究 v0.1 的初步许可表直接选源并向教师/训练流水线导入。**代价：** 0 额外清权成本，但存在许可/商用/再分发/模型权重义务与侵权风险；不推荐，也不符合“正式生产前补好”的要求。

### U-08 题目测试充分性（变异测试）门禁强度

- **A（推荐）**：凡进入正式候选的题必须通过固定语义变异集（例如至少 3 类关键变异全部被原测试检出）才可入池；测试不足的题拒绝/重造。**代价：** M-07 2–3 ds単 / 45–90 万 / 3–5 天 + 每题变异执行成本与更高拒收率；最能防“测试通过但语义错误”的污染。
- **B**：按 family/语言做比例抽样变异审计，批次失败整批隔离；全量仅对高风险题。**代价：** 约 1–2 ds単 / 20–40 万 / 2–3 天 + 抽样执行；成本较低，但存在未被抽到的弱测试漏入风险，需后续独立留出补偿。
- **C**：维持当前 original/masked/restored 三路检查，不做题目级变异。**代价：** 现在 0；但语义错误实现可能因测试不足被当正例，污染训练与评测，不推荐。

### U-09 L2 路线与训练投入顺序（确认现行选型与 RL 时点）

- **A（推荐，符合现行模型真源）**：确认 L2 为单一基座 Qwen3.5-4B、教师 Qwen3.8-27B 数据、先完成 M-10 最小行为/执行锚点分支与 SFT 可行性，再按真实证据决定是否投入 StepCodeReasoner 式双层 GRPO；L1 保持 Granite 4.2 8B 首选、Qwen3.5-9B 同台。**代价：** M-10 4–6 ds単 / 80–160 万 / 6–10 天；完整 RL 后补 D-01（4–8 ds単 / 80–200 万 / 10–20 天 + 算力），先证明 SFT/锚点数据值得。
- **B**：恢复 Ouro/CodeReasoner 与 Qwen3.5-4B 的双候选同台比较，暂不定单一基座。**代价：** 需额外模型/实验/部署对照（至少 +2–3 ds単与真实训练预算），与 `MODEL_SELECTION_AND_RESIDENCY.md:29` 的 2027-01-02 更新不一致，可能分散数据格式与训练精力。
- **C**：先不建设 M-10，只等首轮生产数据出来后再补 L2 行为分支/RL。**代价：** 当前省 4–6 ds単，但与用户“过拟合正式生产前补好”冲突；后续迁移/补数据成本更高，且 L2 只从 L1/流程任务学习的行为偏置会先进入生产数据。

## 10. 对 BIR/BCS/Primitive 机制的影响与边界

- **本审计对冻结机制改动：无。** 未修改 `behavior_proto/`、`schemas/`、`configs/`、`data_factory/scorer.py`、`data_factory/adapters/validator.py`、`data_factory/common/schema.py`、`docs/protocol-bir-bcs.md`；只读重算冻结 diff 为 0 字节（与 `reports/data_factory/runs/core10-fulldual-20270102/frozen-diff.txt` 一致）。BIR v0.2、BCS v0.1、Primitive v0.2 与环境/准入/Validator/coverage 口径保持冻结。
- **未来建议也不得改冻结协议来迁就实现。** M-04 的 intent/behavior 语义、M-03 的失败配对、M-10 的 L2 行为锚点、M-12/M-13 的损失策略/目标行，均应以 sidecar、版本化审计/训练表示或经用户批准的新 Schema 版本实现；不得把自然语言计划、预测或事后解释冒充冻结 BIR/BCS 语义，不得自动批准任何 Primitive，不得通过修改 coverage 口径提指标。
- **OR 选择凭证**是 Runtime 决策元数据（`minari.or-selection/1`），不是角色监督正样本；`role_supervision_row=false`、`training_supervision=false`（`or_selection.py:167-184`），不得被导出成训练正例或改写为 L1 监督行。
- **外部知识/失败偏好**也不能借 BIR/BCS 转译绕过来源许可、污染、保留集或正式准入；冻结协议不替我们解决权利与证据问题。

## 11. 逐节覆盖核对、证据索引与执行限制

### 11.1 两份文档逐节覆盖核对

| 审计对象 | 节次 | 对应审计 ID |
|---|---|---|
| 过拟合讨论 | §一 值得借鉴项目 | O-01..O-05 |
| 过拟合讨论 | §二 当前数据分布 | O-06 |
| 过拟合讨论 | §三 意图与行为语义 | O-07 |
| 过拟合讨论 | §四 独立 L2 行为数据 | O-01、O-03、O-08 |
| 过拟合讨论 | §五 成功幸存者偏差/失败 | O-09 |
| 过拟合讨论 | §六 血缘、近重复、污染 | O-10 |
| 过拟合讨论 | §七 教师/风格偏差 | O-11 |
| 过拟合讨论 | §八 难度与训练价值 | O-12 |
| 过拟合讨论 | §九 验证测试充分性 | O-13 |
| 过拟合讨论 | §十 Primitive 检索环境 | O-14 |
| 过拟合讨论 | §十一 各层补充数据与模型选型 | O-15、O-16 |
| 过拟合讨论 | §十二 实施范围与优先级 | O-17 |
| 过拟合讨论 | §十三 核心研究思想 | O-18 |
| 外部研究 v0.1 | §0 摘要与核心原则 | E-01 |
| 外部研究 v0.1 | §1 当前仓库基础与差异 | E-02 |
| 外部研究 v0.1 | §2 外部数据源与衍生题 | E-03、E-04 |
| 外部研究 v0.1 | §3 Task–Session–Node 语义 | E-05 |
| 外部研究 v0.1 | §4 T0–T3/N 与角色映射 | E-06、E-07 |
| 外部研究 v0.1 | §5 节点化算法与两个示例 | E-08、E-09、E-10 |
| 外部研究 v0.1 | §6 风格对齐、Normalizer、Bridge、捷径诊断 | E-11、E-12、E-13 |
| 外部研究 v0.1 | §7 正交 provenance | E-14 |
| 外部研究 v0.1 | §8 模型与训练兼容性 | E-15、E-16 |
| 外部研究 v0.1 | §9 E/B/N 配比与采样 | E-17 |
| 外部研究 v0.1 | §10 许可与来源污染 | E-18、E-19 |
| 外部研究 v0.1 | §11 实现方向 | E-20 |
| 外部研究 v0.1 | §12 小规模实验与验收 | E-21 |
| 外部研究 v0.1 | §13 结论 | E-22 |

### 11.2 证据索引（关键入口）

- **验收基线：** `reports/data_factory/CORE10_REVALIDATION_20270102.md`；`reports/data_factory/D4_FOUR_WAY_RECONCILIATION_20270102.md`；`reports/data_factory/runs/core10-fulldual-20270102/`（`status.txt`、`normal.log`、`optimized.log`、`frozen-diff.txt`）。
- **C4/C5/C6/C7/A6：** `reports/data_factory/C4_SCORING_MULTICANDIDATE_20270101.md`；`C5_PRIMITIVE_RETRIEVAL_NOMINATION_20270101.md`；`C6_INCOMPLETENESS_ROUTING_20270101.md`；`C7_TASK_CONSTRUCTOR_20270101.md`；`C6_TARGET_ASSESSMENTS_20270101.jsonl`；`C7_TARGET_REASSESSMENTS_20270101.jsonl`；`A6_TRAINING_DATA_20270101.md`。
- **五语来源与目标：** `docs/REAL_REPO_APPROVED_SOURCES.md`；`reports/data_factory/P1_05_{GO,JA,PY,RS,TS}_SAMPLING_20261229.md` 与对应 `*_TARGETS_20261229.json`；`reports/data_factory/EXP10_BUILD_20261230.md`；`reports/data_factory/CORE_AUDIT_20261230.md`（15 次运行/10 题）。
- **实现入口：** `data_factory/failure_attribution.py`；`lineage_registry.py`；`or_selection.py`；`incompleteness.py`；`task_constructor.py`；`recursive_scoring.py`；`scoring_material.py`；`recursive_primitives.py`；`retrieval_v012.py`；`recursive_runtime.py`；`recursive_production.py`；`node_export.py`；`training_consumption.py`；`contamination.py`；`real_repo_fim.py`；`real_repo_teacher.py`；`requirement_origin.py`；`configs/real_repo_fim_20261226.json`。
- **设计真源：** `docs/research/CORE_INVARIANTS.md`；`CORE_ACCEPTANCE.md`；`CORE02_ROLE_CONTRACT.md`；`SCHEMA_RESPONSIBILITY.md`；`MODEL_SELECTION_AND_RESIDENCY.md`；`MODEL_AND_TRAINING.md`；`TASK_QUEUE_PRODUCTION_BOUNDARY.md`；`docs/decisions.md`；`reports/data_factory/EXCLUSION_v0.1.md`。
- **成本锚点：** `reports/data_factory/runs/rd09-trial-20261230-r6/summary.json:21-49`；`reports/data_factory/runs/exp10-expansion-20261230-r1/summary.json:27-237`；`CORE10_REVALIDATION_20270102.md:231-233`（前轮 401,211 tokens 的给定口径）。

### 11.3 本轮实际执行与未验证边界

- **实际执行：** 只读检查上述文档/代码/报告/日志；只读计数脚本核对 60 行 C7 重评、13 个 repo、14 个批准源、0 个 staging；只读探针核对 `classify_license` 对复合表达式返回 `review_required`；只读重算冻结路径 diff=0。未改代码、未改两份审计对象原文、未改设计文档、未暂存、未提交、未推送、未使用 `git add -A`。
- **未执行：** 未重跑全量双模（耗时约 2.6 小时；本轮无代码改动，采用既有日志+D4 记录）；未调用真实教师/学生/外部 API；未读取 `.env` 或密钥；未下载外部数据集；未做外部法律结论；未签发 D1/D2/D4/D5、CA-10 或正式生产/训练。
- **未验证边界：** 所有“完整训练消费/真实训练效果/真实多模型/真实外部数据清权”均为未证实；本报告的 `ds単/token/天` 均是估算，不是实际账单；外部研究 v0.1 的引用论文/许可表未在本仓库重新联网核验；本报告不是法律意见。
- **停止点：** 按用户要求，审计完成后停止，不派实现、不进 D5；下一步由用户对 U-01..U-09 作明确裁决后再开实现工单。若用户选择外部路线，仍需另行确认来源、许可、教师服务条款、预算、停止条件与数据用途，不得以本报告替代批准。

