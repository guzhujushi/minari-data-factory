# 数据工厂整体结构

> 状态快照：2026-12-20。 live 状态以 `TODO.md` 与最近提交为准，
> 本文件不记快照数字，只记结构与冻结口径。

## 这是什么

数据工厂（`data_factory/`）为行为模型生产训练数据：从真实项目发现素材，
生产 Primitive 候选，建设可信任务，跑示范模型轨迹试生产。正式训练导出保持关闭，
直到独立的数据准入与真实生产验收完成。

总原则（用户定）：数据工厂可以发现行为、生产证据、提出契约和准入候选，
但不能为提高数据生产效率，自行降低正式语义系统的正确性标准。

## 三条路线（2026-12-06 调整，见 `reports/data_factory/TODO_ADJUSTMENT_20261206.md`）

三条路线逻辑独立，仅保留真实技术依赖，不设全局等待；某条路线阻塞时，
继续安排其他不受影响的任务。不再把整个生产工作依赖于逆向转译器和
P4.2 的全部完成，改走“已有能力先生产、缺失能力继续开发、
正式准入标准保持不变”。

- **A 路线：素材发现与 Primitive 候选生产**——A1 项目发现小规模验收、
  A2 候选生产验收、A3 持续积累。
- **B 路线：语义能力与逆向转译开发**——B1 协议变更提案、B2 独立工程机制、
  B3 具体实施工单、B4 W5、B5 G4/M7 与 flatten 闭环、B6 逆向转译扩展、B7 工程缺口、
  B8 mapping-first（已决定）。
- **C 路线：可信任务建设与教师轨迹试生产**——C0 冷启动审计、C1 50 任务计划、
  C2 教师入口审计、C2a 批量入口接线、C3 首轮试生产、C4 冷启动扩量。

路线 B（2026-12-12 用户集中决策 D1–D7，见 `docs/decisions.md` 与
`reports/data_factory/DATA_FACTORY_UNBLOCKING_AND_PRODUCTION_ROADMAP_20261212.md`）：
保留三道门与一次建设验收 10 个可信任务，但门的完成范围收敛至首批任务实际需要的
版本化受审能力集合；不再要求 12 候选全部晋升或 chain/M7/flatten 完整闭环后才能开始
无关任务生产；chain/M7/flatten 为独立研究验收目标，原正确性标准与冻结分母不变。
实施优先：01 门1审核包 → 02 核心种子真实执行资格盘点 → 04 W5 最小聚合 →
07 C2a 离线入口 → 首批能力集合三门验收 → 08 C1 一次建 10 题 → 09 C2a/C3 真实教师试生产；
03/05/06/10/11 按真实依赖穿插。目标是尽快获得第一批真实、完整、可重放的教师推理轨迹。

## Store 与 Schema

- Store 通道：`projects`（项目候选）、`review`（审核事件，只追加）、
  `primitives`、`promotions`、`tasks`。记录不可变；`Store.append` 只追加，
  `Store.review` 只追加事件，不回写候选。
- 两份 Schema（`schemas/project_candidate.schema.json` 与
  `schemas/tools/save_project_candidate.schema.json`）均
  `additionalProperties: false`。改结构化字段 = 协议变更，须另批。
- `review_status` 枚举只有 `pending`（测试钉住）；`primitive_candidates`
  是字符串数组；`primitive_proposal.source_refs` 已含
  repo/commit/path/sha256/line/end_line。
- 导出（`dataset_export.py`）只读任务记录自身 quality；review 通道与
  `projects.jsonl` 无程序消费方，不改变导出资格。

## 双路规则（2026-12-06，见 `reports/data_factory/A1A2_DUAL_TRACK_ADJUSTMENT_20261206.md`）

Task Source 与 Primitive Source 分别评价、分别验收、分别计数。
收窄筛选只排除“两路都不适用”，不因任务路线不适用整体丢弃项目
（大型算法库、专业领域库、复杂框架可保留为 Primitive 挖掘来源）。
用途不匹配是软拒绝；许可禁止、冻结污染排除、来源安全是硬门禁，
不得经局部抽取绕过。已入库候选因记录不可变，按双路补评估，
结论写分路产物文件 + review 通道分路审核事件
（`project:<digest>:task` / `project:<digest>:primitive`），不动原记录。
A2 前置是“有经独立审核的 Primitive Source 可挖”，不再等 A1 任务路线。

## 四个脚本（见 `DATA_FACTORY_README.md`“四个脚本”一节）

`discover_projects`（发现）、`reverse_translate`（逆向转译）、
`primitive_ingest`（入库）、`reasoning_teacher`（教师）。
另有 `dataset_export`（导出，不属于四脚本）。
各脚本口径见 `scripts-decisions.md`。

## 冻结口径

- 全量双模 460 项（459 过 + DF_T21 跳过）；D1 10/10、D2 6/6；
  冻结审计 0 违规。`verify_release.py` 已过期（硬编码 335/350），不得用作验收门。
- coverage 口径冻结（函数级全有或全无）：flatten 0/7、chunked 0/56、first 0/16；
  收率 fully_lowerable 2/361。不许改口径提指标。
- BIR v0.2 / BCS v0.1 / Primitive v0.2 冻结（2026-11-27，企划基线 v0.8.5）。
- 污染排除表 `reports/data_factory/EXCLUSION_v0.1.md`（2026-11-28）冻结：
  4 个标杆项目（cosmic-python、click、requests、voluptuous）与公开评测集来源
  （CoderEval、BaxBench、BackendForge、HumanEval+/MBPP+/LiveCodeBench）。
  采候选前先查本表 + lineage/clone 分组。
- chain 仍 `admitted=false`；M7 正例 BLOCKED。

## 当前状态（2026-12-06，已核实）

- A1 两路 HOLD，不勾选、不扩量、不进 A2：Task 4 待审 / 5 拒绝，
  Primitive 8 待审 / 1 拒绝（Llama 3 当前范围硬阻断）；Store projects 11、review 94。
- BackendForge 56 个与 CoderEval 53 个原始上游 revision 均无法证实；
  区域验证 8 目标 121/121 通过；LiveCodeBench 冻 v6（1055 题）。
- B1 架构方向及范围约束获原则同意，具体实施范围待独立审批；B3 工单规划已形成，未启动。
- C0 审计：可计入的新独立合格任务数为 0，首阶段目标 ≥10 个。
- 细目与出处见 `decisions.md`；验收证据见各轮报告。

### A1 lineage 剩余风险表（2026-12-06，供验收）

每来源一行：已清到哪、缺什么、残留风险。这里只汇总既有证据，不新增
“有界证据即可通过”的验收口径；两路保持 HOLD，A1 验收判由用户按既有口径拍板。
逐行核验与一页验收版见 [A1_LINEAGE_RISK_TABLE_20261206.md](../reports/data_factory/A1_LINEAGE_RISK_TABLE_20261206.md)。

| 来源 | 已清到哪 | 缺什么 | 残留风险 |
|---|---|---|---|
| BackendForge 56 上游 | 发布方 PKU-ASE-RISE/BackendForge 的固定目录恢复 56 个归属地址；55 个稳定身份核实，TomBurworthy/kitchenowl 地址 404；9 个原新增候选与已核实身份/已声明 fork 的比对命中 0（见恢复报告 §2 及 [身份比对记录](../reports/data_factory/a1-recovery-region-20261206/backend-source-identity-comparison.json)） | 56 个原始上游 revision 全部无法证实；1 个上游身份不可核实；归属不等于可复现源码 | 身份零命中只覆盖上述 9 候选/55 身份；不能排除复制、改名或未知历史版本污染，不能写成“候选即上游已全部排除” |
| CoderEval 53 项 | Python 43 + Java 10 的身份字段逐项核对；作者说明未保存逐仓 commit；gopad 历史版本仅旁证；镜像 96 Range / 12 MiB / 1175 tar 头，仅遇到 atmosphere 目录、git refs 0；已对公开 Python 230 个函数作有限 AST 指纹比对，命中 0（见 lineage 审查 §2、恢复报告 §3） | 原始 checkout revision 已证实 0/53；Java、完整上游源码与完整克隆族/语义克隆排除未完成 | 不能说“克隆族比对全未做”，也不能说已完整清除；共享镜像有界扫描不等于 53 项 git refs 都查过 |
| LiveCodeBench | release_v6 固定 runner/托管 SHA；六文件流式 SHA256 与 LFS 一致，1055 个唯一题目身份及版本成员白名单固定（8505651；冻结报告 §1–2） | 模型身份、有效训练截止日依据及时间精度/时区策略待定，最终时间窗白名单 BLOCKED；解答/语义克隆完整排除未完成 | 截止日未知，不能判断哪些题在其之前或之后；版本成员清单不能直接当最终评测名单，也不能代表来源无污染 |
| 10 候选自身 vs 指定标杆/公开输入 | 对 4 个固定标杆：1,538 个 ≥200B Python blob 对 143 blob，命中 0；另对 5 份公开数据输入：15,791 函数节点对 2,017 节点（未去重），命中 0；1,659 个候选解析文件与原 commit blob 一致（lineage 审查 §2） | cosmicpython/code 纯 URL 名称别名缺口只记录、未改匹配器；5 文件解析失败、1 文件超 AST 上限；其他版本/改写/语义克隆未覆盖 | 只能说所覆盖的固定输入及方法未命中；不能推广为“标杆级直接复制已排除”或 10 候选无污染 |
| 许可证 | 4 项特殊许可范围已作审查：tqdm 复合 MPL-2.0 AND MIT，不改 MIT-only；gitsome 自有目标文件有 Apache-2.0 头；boltons 三条件 BSD 风格文本，原 UNKNOWN 不改；Llama 3 当前范围硬阻断（许可审查 §3、区域依赖/许可账本） | 具体使用/修改/分发范围和必要依赖的义务仍随来源审核，不能将文本/身份识别算作训练用途批准；原 UNKNOWN 保持 | tqdm 复合义务、gitsome 自有文件与 vendored 范围、boltons 原措辞差异不能抹平；Llama 3 不因纯函数抽取、换名或重划范围解除阻断 |
| 目标区域证据 | 8 目标 121/121、0 fail/skip：tqdm 12、cookiecutter 11、tushare 16、gymnasium 37、streamlink 19、gitsome 7、watchdog 9、isort 10；57 个实际加载项目源码文件与固定 blob 一致（恢复报告 §5） | 完整来源/版本与克隆排除、正式独立 Oracle/准入仍未闭环；任意动态输入/可选配置/平台未获证明 | 只证明声明范围的隔离执行行为；原模块直载与函数闭包包装不同，不扩写为整仓/全输入支持或来源清除 |

## 四层示范 harness（2026-12-20）

双系统四层 L0 语言 / L1 转译 / L2 推理 / L3 实现，示范模型与米娜同环境同接口，
每层独立无状态会话、跨层只经 Runtime 结构化消息，交接双向（UNKNOWN 上行），
L3 补丁走快照匹配→临时副本原子应用→独立测试→结果回传的验证闭环。
实现 `data_factory/layered_harness.py`，提示词 `prompts/layered_harness/L0-L3.md`。
首轮十题试生产已结束（2 PASS / 4 BLOCKED / 4 BUDGET），只作诊断证据；
先改善 harness 降每层压力，M6 真实诊断后拖，正式训练导出仍关闭。
