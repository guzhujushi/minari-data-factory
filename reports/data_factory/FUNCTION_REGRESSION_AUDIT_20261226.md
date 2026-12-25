# 正式生产前功能回归与分层数据生产审查（2026-12-26）

- 性质：只读审查 + 最小修改方案；本轮**未改代码、未改配置、未改冻结规范、未发真实模型 API、未写 Store、未 commit、未 push**。
- 用户指示：2026-12-26 工单《正式生产前功能回归与分层数据生产审查（用户2026-12-26批准先审查再决断）》；`training_eligible=false` 保持；不复活 ARA 工程；不实现远期直觉/神经 Scorer；不改准入与安全门禁；不降语义要求；不提交 `ARA-R` 与 `runs/`。
- 实际生产入口判定：**`data_factory/teacher_batch.py::run_batch` 的 `lw-d-batch-v1` 分派 → `data_factory/lw_d_batch.py::run_batch_lane` → `::run_job`**。不以模块存在或旧单测通过代替入口核对。
- 旧入口仍可达但**不是本工单的当前生产入口**：`teacher_batch.py::run_batch` 的 `c1-batch-v1` 分支（使用 `SearchRunner`/`Workspace`/`TeacherHarness`/`AssemblyPolicy`/`PureExecution`）。

---

## 0. 依据文件与路径核对（先报告找不到的路径）

按工单要求先查依据文件；检索范围包括仓库根目录、`docs/`、`reports/data_factory/`、`/home/guzhujushi/Minari/`、`/home/guzhujushi/文档/`、`/home/guzhujushi/下载/`、`/home/guzhujushi/桌面/`。

| 依据 | 找到的文件/位置 | 说明 |
|---|---|---|
| **v0.9.1 企划** | **未找到独立文档**。现存 v0.9.1 定案内容只在：`README.md` §“四层架构与示范模型（v0.9.1 企划，2026-12-20 定案）”；`docs/decisions.md` 2026-12-20 决议行；`docs/overview.md` §“四层示范 harness（2026-12-20）” | 在 `~/Minari`、仓库 `docs/`、`~/文档`、`~/下载`、`~/桌面` 未找到文件名含 0.9/0.9.1 或内容为完整 v0.9.1 企划正文的文件。**本报告以 README.md 与 docs/decisions.md 的 12-20 定案原文作为 v0.9.1 依据，并如实标注“无独立正文”**。 |
| **v0.8.5 企划** | **未找到独立文档**。可核记录：`docs/overview.md`：“BIR v0.2 / BCS v0.1 / Primitive v0.2 冻结（2026-11-27，企划基线 v0.8.5）”；`docs/protocol-bir-bcs.md` 同句；`/home/guzhujushi/Minari/docs/behavior-model-proposal-v0.8.6.md` 开头：“本版以 v0.8.5 原文为基础” | `~/下载/` 只有 `behavior-model-proposal-v0.8.1.md`、`v0.8.2.md`、`v0.8.4.md`；没有 v0.8.5 独立正文。v0.8.5 只作为“冻结基线版本号”可核。 |
| **v0.8.6 企划** | `/home/guzhujushi/Minari/docs/behavior-model-proposal-v0.8.6.md`（91 KB，2026-11-28） | 本报告引用 §5–§12、§16 等原文；旧“HTN/Beam/Scorer/FIM”设计依据主要在此。 |
| **CP** | `reports/data_factory/CP_MINIMAL_20261221.md`；`configs/cp_minimal_20261221.json`；`data_factory/cp_minimal.py`；样题 `reports/data_factory/cp_minimal_20261221/CP-20261221-001/` | CP 最小切片真实仓库遮蔽/隐藏判分/泄漏扫描/lineage 样题实现与验收报告。 |
| **ARA** | `docs/ARA-v0.1-trial-decision-report-20261218.md`；`docs/ARA-TRACE-first-ruling-20261218.md`；`reports/data_factory/ARA_TRACE_CAPTURE_20261218.md`；`docs/ARA-R-proposal-20261217.md`（**未跟踪、不提交、本轮未改**） | 按工单前提“ARA 整体已停，只核数据能力不复活 ARA 工程”；仓库可核的是 TRACE 先行裁决、ARA-2/ARA-3/INVALIDATION 后置、ARA-1/4/5/6/8 第二档后置。ARA-R 提案仍为未跟踪文件、未实施。 |
| **轻量 BIR/BCS 设计** | `/home/guzhujushi/文档/ChatGPT/Smart Small Language Model/MINARI_BIR_BCS_LIGHTWEIGHT_PYTHON_V0.1_PROPOSAL.md`；`reports/data_factory/LW_A_CP_SOURCE_20261222.md`、`LW_B_EVIDENCE_ROUTING_20261223.md`、`LW_C_COMPACT_VIEW_20261223.md`、`LW_C1_CROSS_LANGUAGE_20261223.md`/`LW_C1_REVERIFY_20261223.md`、`LW_D_RETRIEVAL_20261223.md`、`LW_E_HANDOFF_20261223.md`、`LW_F_TRACE_EXPORT_20261223.md` | 本报告引用 LW 提案 §3–§8、§11、§12 与 A–F 报告。 |
| **Training Readiness Audit 提案** | **未找到同名提案文件**。检索仓库 `docs/`、`reports/data_factory/`、`~/Minari`、`~/文档` 只找到 `reports/data_factory/READINESS_v0.1.md`（试产开工状态）与 `reports/data_factory/TRIAL_PRODUCTION_READINESS_20261213.md`（C1 试产就绪，Go/No-Go，不是训练消费就绪审计） | 按工单要求本报告**不重复立项**；在第 30 项把 Tokenizer/ChatTemplate/FIM 格式/LossMask/小批量训练消费测试与这两个 readiness 文件及 `dataset_export.py`/`training_admission.py` 合并核对。 |

**本轮只读核验补充（无模型调用、无写入）**：
- 读取现有报告：`reports/data_factory/TRIAL10_LIVE_20261225.md`、`reports/data_factory/TRIAL10_FIX_RERUN_20261225.md`、`reports/data_factory/PRODUCTION_ENTRY_SMOKE_20261225.md`、`reports/data_factory/BIDIRECTIONAL_RECOVERY_ACCEPTANCE_20261225.md`、`reports/data_factory/LW_NDT_ENTRY07_RESULT_20261224.md`、`reports/data_factory/LW_NDT_GATE_CENSUS_20261224.md`、`reports/data_factory/LW_A`–`LW_F`（2026-12-22/23）。
- 对未跟踪目录 `reports/data_factory/runs/lw-d-trial10-20261225-rerun1/store/index.sqlite` 做**只读 SQL**（`file:...?mode=ro`）：
  - 528 条 raw：`teacher-visible-input` 42、`teacher-proposal` 43、`teacher-model-settlement` 43、`teacher-tool-observation` 10、`layered-role-trajectory` 42、`lw-view-record` 42、`layered-information-recovery` 88 等；`experiment_summary.json`：`mode=school-live`、`route=lw/0.1-D`、`training_eligible=false`。
  - `ara-trace-run-manifest` 实际字段：`provider_id=university`、`model_id=qwen3.8-27b`、`search={"max_money":0}`、`harness_limits={"expected_school_model":"qwen3.8-27b","repair_limit":10,"total_http_limit":60}`、`repo_commit=UNKNOWN`、`tool_definitions=UNKNOWN`、`visible_scope=UNKNOWN`；**无 temperature/top_p/seed/max_tokens/candidate_count 字段**。
  - L2 `teacher-visible-input` 的 projection artifact 键为 `['bcs','candidates','node_id','symbol_scope']`；`candidates` 10 个；**无 `primitive_projection`**。
  - `lw-view-record` 样本：`purpose="layered_trace"`、`arm="layered"`、`versions.catalog` 为 `layered-harness` 占位摘要而非实际 Primitive 目录摘要；42 条均为角色 invocation 视图，均 `parent=null`（root）；无 handoff/verification 视图。
- 无写入、无网络的内存探针：调用 `l2_ndt_experiment._build_frozen_l2_projection(..., view='lw/0.1')` 返回键仅为 `bcs/candidates/node_id/symbol_scope`；同输入 legacy 视图有 `primitive_projection.evidence`（raw_count=23、filtered=2、injected=10、catalog digest 等）。这证明 **`lw/0.1` 生产入口在压缩时丢弃了检索证据**。
- 未跑全量测试套件（只读审查；现有最新提交 `2c2a3fb` 的测试结果见 `TRIAL10_FIX_RERUN_20261225.md`：常模/`-O` 各 `1339` 项 `OK (skipped=1)`，D1/D2 6/6，冻结 0 违规；本轮不冒充重新跑过）。

---

## 1. 结论（先行）

1. **当前生产入口可以跑通隔离试生产，但“跑通”不等于功能回归或训练数据生产已闭环。** `lw-d-batch-v1` 在 `qwen3.8-27b`、`training_eligible=false`、六项硬门槛全过条件下完成 10/10 终态（rerun1：9 PASS / 1 SAFE_STOP，严格首过 8/10）；但它是**单候选、线性 L1→L2→L3 + 缺口恢复**流程，旧 `SearchRunner`/`Workspace`/Beam/Scorer 全部被旁路。
2. **最优先的数据缺失（正式生产后不可低成本补回）是**：
   - **采样参数未入运行 manifest/调用记录**：`NDTRoleProducer._post_result` 硬编码 `temperature: 0`、`stream: False`，`max_tokens` 只在 CLI/Producer 内存中，run manifest 只有 `provider/model/code_version`；变体/候选数/seed/top_p 全无记录（第 2、31 项）。
   - **同状态多候选与未选中候选从未产生**：没有 Best-of-N/多采样，偏好/候选比较数据无法从单候选运行回补（第 1、5、9 项）；工单说明搜索/评分可选模式不强制，但若将来需要，必须现在决定是否启用，否则单候选生产不可回填。
   - **检索完整证据与正式库快照被压缩丢弃**：`lw-d-batch-v1` 只把 10 个 compact candidate 别名写入 projection；`primitive_projection.evidence`（排序、matched_terms、filtered reasons、omitted IDs、catalog/provider digest）和 `_freeze_projection_record` 未调用（第 10、11、12、31 项）。
   - **血缘链不完整**：42 条生产 `lw-view-record` 全部 `parent=null`；`lw-d-batch-v1` 不调用 `runtime.handoff()`/`runtime.verify_and_return_l3()`，因此没有 handoff/verification 视图；`versions.catalog` 是占位摘要；run manifest 的 `repo_commit/tool_definitions/visible_scope` 为 UNKNOWN（第 11、31、32 项）。
   - **新提议/局部实现/FIM 变体未捕获**：`stage_behavior_plan_proposals`/`record_verified_local_implementation`/`build_family_sidecar` 只在 `l2_gap_experiment`/实验路径被调用，`lw_d_batch.run_job` 未调用；LW D 的 L2 prompt 明令“不得输出……proposals”（第 13、14、24 项）。原始 `teacher-proposal` 仍保存，若模型输出包含 `suggest`/编辑内容，可离线补救提取，但完整 FIM/提案字段若未产出不可回补。
   - **L1 过度阻塞导致分层分布失真**：`_l1_prompt` 明写“缺少仓库策略常量时用 blocking hole 请求”，trial10 首跑 9/9 进入模型的任务都在 L1 提出 blocking hole；rerun1 仍 10/10 走 L1 gap，L3 gap 0 次（设计分布 L1 3 / L2 4 / L3 3）。这使 L2/L3 原始监督分布严重偏斜（第 17、18、37 项）。
3. **正式训练数据生产链尚未建立**：八种训练视图无生成器；`lw-view-record` 只是关联记录不是训练样本，且 `purpose='layered_trace'` 不在 `TRAINING_ALLOWED_PURPOSES`；`dataset_export` 仅支持旧 `task_record` JSONL/Parquet 骨架，`token_count=None`、`token_method="NOT_RUN: training tokenizer not selected"`，`loss_mask` 仅字符串约定，无 tokenizer/chat template/FIM 格式/真实 loss mask/小批量训练消费测试（第 28、29、30、32 项）。
4. **当前十题试生产覆盖范围有限**：`lw_d_trial10.py` 明确 `SOURCE_KIND='local_authored_trial10'`、`LICENSE='local_authored_internal'`，是本地自编单函数遮蔽 stub + 仓库策略文本，不是真实仓库切片、无 Git 历史配对、无 FIM 上下文、无真实来源许可/污染准入；`CP` 与 `reverse_translate` 能力存在但未接入 `lw-d-batch-v1`。报告已如实限定其“只作诊断/隔离试生产证据”，**不等于全功能验收**（第 23、24、25、37 项）。
5. **必须保留、且目前做得好的部分**：append-only Store/内容寻址、`teacher-visible-input`/`teacher-proposal`/`teacher-model-settlement`/`teacher-tool-observation`、`trace-ledger` 原始响应、`lw-d-l1-ref-provenance`（模型自声明 vs Runtime 注入分列，`injection_does_not_rehabilitate_model_declaration=true`）、双轨诊断不追认（`diagnostic_only=True, strict_result_rehabilitated=False`）、模型守卫、DeepSeek 仅修复且单独记账、防泄漏硬门禁、独立隐藏断言、L3 临时副本原子验证、`training_eligible=false` 全量保持。

### 1.1 试生产阻塞项（下一批真实调用前必须处理；按数据丢失优先）

| 编号 | 阻塞项 | 对应项 | 性质 |
|---|---|---|---|
| T1 | **运行记录不可复现**：采样参数（temperature/top_p/seed/max_tokens/candidate_count）、解码配置、候选数未写入 manifest/trace；`repo_commit/tool_definitions/visible_scope` 为 UNKNOWN | #2、#31 | P0 数据保留；不修则下一批真实调用不可复现 |
| T2 | **检索证据/正式库快照未落盘**：`lw-d-batch-v1` 压缩丢弃 `primitive_projection.evidence`，未调 `_freeze_projection_record`，无 catalog/provider digest，拒绝原因/omit/ranking 丢失 | #10、#11、#12 | P0 数据保留（确定性重算仅在同一 catalog/code 下可用，无法保证） |
| T3 | **分层血缘/视图不完整**：42 条 view record 全 root、无 handoff/verification 视图、`versions.catalog` 占位摘要；role invocation 仅 per-call 无跨层 parent 链 | #11、#31、#32 | P0 低成本接线 |
| T4 | **L1 过度阻塞使分层分布失真**：`_l1_prompt` 强制 blocking hole，10/10 初始 L1 gap，L3 gap 0；若试生产要验证/采集 L1–L3 分层数据，必须先调整提示/任务设计（不放宽 Validator） | #17、#18、#37 | P0 实验分布（非安全门禁） |
| T5 | **新提议/局部实现/FIM 变体未捕获**：`stage_behavior_plan_proposals`/`record_verified_local_implementation`/`build_family_sidecar` 未在 `lw_d_batch` 调用；LW D prompt 禁止 proposals | #13、#14、#24 | P1 数据采集（若下一批要收集此类数据则为 P0） |

> 说明：当前六项硬门槛（泄漏/越权副作用/training_eligible/预算/digest/模型守卫）在 rerun1 全过；**没有发现必须立即停掉模型的硬门禁回归**。T1–T5 是“继续跑会造成不可补数据损失或分布失真”的试生产前置项。

### 1.2 正式生产阻塞项

| 编号 | 阻塞项 | 对应项 | 性质 |
|---|---|---|---|
| F1 | **八种训练视图无生成器；每层独立生产/采样/扩量/导出未建立**；必须复用 `record_view`/角色投影/`dataset_export`，不能另建重复 JSONL 存储 | #28、#29、#32 + 分层方向 | P0 正式训练数据生产 |
| F2 | **训练消费链缺失**：Tokenizer、ChatTemplate、FIM 格式、真实 LossMask、小批量训练消费测试未做；legacy JSONL 导出无法承接 `lw` 视图；按工单与既有 Training Readiness Audit 提案合并，不另立项 | #30 | P0 正式训练就绪 |
| F3 | **分层视图未正式准入**：`purpose='layered_trace'` 不在 `TRAINING_ALLOWED_PURPOSES`；无 `lw-view-record -> task_record` 导出路径；真实来源许可/污染/来源索引/同源分组未接入 `lw-d-batch-v1`（trial10 为本地自编任务，未走许可/污染门禁） | #23、#32、#36 | P0 正式准入 |
| F4 | **模型生成 vs Runtime 确定性装配必须导出层强制过滤**：L0 交付是 `operator-verified-projection` 的确定性装配；L1 最终含 Runtime 注入 refs；有 provenance 记录但无 exporter `model_generated` 字段/过滤，存在把 Runtime 装配误当监督的风险 | #22、#16 | P0 监督纯度 |
| F5 | **真实仓库/FIM/逆向覆盖缺失**：trial10 只用本地自编 stub；CP 真实切片/遮蔽/Git 历史与 `reverse_translate` 均未接入 `lw-d-batch-v1`；FIM 分支存在但无生产 FIM 样本；若正式数据要覆盖这些类型，必须先接线 | #23、#24、#25 | P1 正式数据覆盖（范围需用户/计划确认） |
| F6 | **L0 模型调用缺失**：当前 L0 只作为只读工具面 + Runtime 确定性交付，无 L0 模型交互；若正式要训练“L0 只内化条件化风格”，需增加 L0 作为独立角色/视图的生产路径 | #16 | P1 正式范围决策（v0.9.1 写明 L0 不着急） |
| F7 | 若 T1–T3 未在下一批修，正式生产同样阻断（采样参数/候选保留/血缘不可补） | #2、#10、#11、#12、#31、#32 | P0 不可补数据 |

### 1.3 可延期项（非当前试生产/正式训练阻塞；但必须保留其原始数据）

- **Best-of-N / 旧 Beam Search / 候选排序 / Scorer**（#1、#3）：工单明确“搜索评分可选模式不强制”；旧实现保留在 `c1-batch-v1`/`SearchRunner` 路径，不恢复重量级搜索。注意：若保持单候选，未选中候选/偏好不可回补，需在计划中接受。
- **同状态偏好数据**（#5、#9 的未选中部分）：`scorer.progress_preference` 只在同状态且有独立执行证实时成立；当前生产无候选对，不产出偏好。
- **教师多维评分 / Quality 与 Alignment 独立评价**（#6、#7）：ARA-1/ARA-3 第二档/后置；不实现神经 Scorer、不复活 ARA 工程；原始验证/工具/源码证据保留即可。
- **Workspace 逐步回溯（HTN/DFS/Beam）**（#4）：v0.8.6 §7.3 是“首版有限 DFS/回溯……发现瓶颈再评估 best-first/beam”，旧 `Workspace/SearchRunner` 保留在旧入口；`lw-d-batch-v1` 线性分层流程可先用。
- **仓库缓存过期失效的生产接线**（#20）：`read_cache` 已支持 `EXPIRED`/`UNTRUSTED`/`INVALID` 与 revision 键；生产入口未传 `expires_at`，可后补。
- **逆向转译 BIR/BCS 扩展**（#25）：B6 已定 mapping-first（基线 3/361 结构、0/361 语义），可离线随时跑，不阻塞当前分层生产。
- **ARA 多视图/对齐/评分偏好**（#27）：ARA 整体已停，只保留 TRACE 与逐层原始/视图基础；不复活 ARA 工程。
- **L0 模型交互/人格内化**（#16）：v0.9.1 明确 L0 训练不着急，只内化条件化风格；当前可延期。

---

## 2. 37 项结论总表（状态 + 阻塞级别 + 一句话证据）

> 状态取值限定为：`已保留`、`已替换`、`被旁路`、`主动延期`、`未实现`、`未证实`；混合情况以主状态 + 括号缺口表示。每条完整依据、旧/新位置、训练数据类型、后补判断与最小方案见第 3 节。

| # | 审查项 | 状态 | 阻塞分类 | 一句话结论（文件/符号） |
|---:|---|---|---|---|
| 1 | 同状态多候选 Best-of-N | 被旁路 | 可延期（单候选不可补） | 旧 `runner_v012.SearchRunner`（`beam_width=2, candidates_per_state=2`）保留在 `c1-batch-v1`；`lw-d-batch-v1::run_job` 单角色单次调用，无多候选 |
| 2 | 温度/候选数/采样参数可配置 | 未实现 | 试生产阻塞 T1 | `NDTRoleProducer._post_result` 硬编码 `temperature: 0`、`stream: False`；run manifest 无 sampling params；CLI 无 temperature/seed/N |
| 3 | 旧 Beam Search/候选排序/Scorer | 被旁路 | 可延期 | 旧 `runner_v012.SearchRunner`/`scorer.rank_progress`/`progress_preference` 在 `c1-batch-v1`/`workspace_batch` 保留；新入口无 beam/scorer |
| 4 | Workspace 逐步决策分解查询验证反馈回溯 | 被旁路 | 可延期（旧路径保留） | 旧 `workspace_v012.Workspace`+`SearchRunner` 在 `c1-batch-v1`；`lw-d-batch-v1` 线性 L1→L2→L3 + 缺口恢复，无 Workspace 回溯 |
| 5 | 同状态候选比较与可验证正负偏好数据 | 未实现 | 可延期（需要多候选） | `scorer.progress_preference` 仅可计算，无生产候选对/无偏好记录；`dataset_export` 无 view 偏好生成 |
| 6 | 教师多维评分（可行性/复杂度/内存/工程质量/安全） | 主动延期 | 可延期 | ARA-1 第二档；无多维度评分 Schema/prompt/实现；`scorer` 仅启发式且 `success_probability=None` |
| 7 | Quality 与 Alignment 独立评价 | 主动延期 | 可延期（ARA-3 后置） | TRACE 先行裁决将 ARA-3 后置；无 Alignment Artifact 生成/独立评价 |
| 8 | 按低分项/失败证据再推理优化重验证 | 已替换 | 试生产需保真 | `lw-d-batch-v1` 失败走 `_business_repair`/`_l1_resume_repair` 并复验，`first_pass_verified` 排除修复；无低分维度，L3 失败不回到 L2 重规划 |
| 9 | 保留优化前后/未选中候选及验证证据不覆盖原始 | 已保留 | 试生产保护 | 原始/补偿/最终 L1 分列 `lw-d-l1-ref-provenance`；append-only；未选中候选因无多候选不存在（旧 `workspace_events` 保留） |
| 10 | Top-K 检索及完整候选记录 | 被旁路 | 试生产阻塞 T2 | `_build_frozen_l2_projection` 计算 `primitive_projection` 但 lw 返回仅 compact；`lw_d_batch` 未调 `_freeze_projection_record`；实际 Store 无 `primitive_projection` |
| 11 | 正式库快照版本关联（非长期消融固定环境） | 未实现 | 试生产阻塞 T2/T3 | `_catalog_digests`/`cache_identity` 存在，但 `lw-d-batch-v1` 不传 expected digest/不保存；`lw-view-record.versions.catalog` 为 `layered-harness` 占位摘要 |
| 12 | 候选排序/实际选择/权限验证/拒绝原因 | 被旁路 | 试生产阻塞 T2 | `PrimitiveCandidateProjector` 排序/过滤/权限标志存在；生产 compact 只留 10 个 candidate 别名，filtered/ranked/omit 原因丢失；trial10 全 reference，无实际选择 |
| 13 | 使用/组合/FIM 修改/新提议数据捕获 | 被旁路 | 试生产阻塞 T5 | `l2_gap_experiment` 调 `stage_behavior_plan_proposals`/`record_verified_local_implementation`；`lw_d_batch.run_job` 不调用；LW D prompt 禁止 proposals |
| 14 | 相似功能不同状态前置区分 | 被旁路 | 正式生产（多状态库） | `primitive_variants.contract_identity` 含 `state`；`retrieval_v012._candidate` 有 contracts/preconditions/state；compact 丢字段，生产未用 sidecar |
| 15 | 提议与晋升安装独立教师不自认证 | 已保留 | 红线 | `teacher_suggestions.stage_suggestion` 只落 Candidate；`primitive_ingest.promote` 需 `TrustedProgram`/`HumanReviewer`；模型无权 promote/install |
| 16 | L0 语言过滤/日志裁剪/人格/工具选择/拒绝/问询/交付 | 已保留 | 正式范围 F6 | L0 schema 有 5 工具/`l0_reply`/`l0_triage`(含 DECLINE)/`l0_final_delivery`；L0 prompt 有日志/人格；但 `lw-d-batch-v1` 不调用 L0 模型，交付为 Runtime 确定性 |
| 17 | L1 低负担形式化/义务提取/UNKNOWN/上行 | 已替换 | 试生产阻塞 T4 | `lw_d_batch.run_job` live L1 + `_inject_l1_resume_refs`；`_l1_prompt` 强制 blocking hole → 10/10 L1 gap，分布失真 |
| 18 | L2 轻量 BIR/BCS/组合/Primitive 匹配/局部逆向/缺口判断 | 已替换 | 试生产阻塞 T4 | `lightweight` Plan v2/BCS/链接校验 + `_ndt_l2_validator`；不产物代码逆向，局部逆向不在 L2；L1 阻塞掩盖 L2 分布 |
| 19 | L3 局部补全/FIM/受限修改/验证/结构化返回 | 已替换 | 试生产可用；FIM 未覆盖 | `L3PatchVerifier.verify` 快照/base_hash/原文/FIM 锚/临时副本/独立测试；生产 trial10 全 patch（无 FIM 样本） |
| 20 | 缓存优先/仓库工具/缺失获取/过期失效 | 已保留 | 可延期（过期接线） | `bidirectional_recovery.read_cache`/`request` 有 CACHE→tool/ask；`L0ReadOnlyTools` 5 工具；生产未设 `expires_at`/STALE 传播 |
| 21 | 双向反馈补偿恢复/无工具问用户/安全停止 | 已替换 | 维持 | `bidirectional_recovery.request/resume` + `gap_compensation` + `_handle_role_gap`；rerun1 10/10 L1_RESUME、1 SAFE_STOP；五类 live 验收 PASS |
| 22 | 区分真实教师决策与 Runtime 确定性装配不冒充监督 | 已保留 | 正式生产 F4 | `lw-d-l1-ref-provenance` 分 `model_declared`/`runtime_injected`；L0 delivery `transport='operator-verified-projection'`；无导出层强制过滤字段 |
| 23 | 真实仓库切片/遮蔽/Git 历史配对/子任务派生 | 被旁路 | 正式生产 F5 | `cp_minimal` 有 `mask_function`/`evolution_chain`/`lineage_group`/`enforce_same_source_split`；`lw-d-batch-v1` trial10 是本地自编 stub，未接入 CP |
| 24 | FIM 前后文/修改范围/源码快照/依赖上下文 | 未实现 | 正式生产 F5 | L3 schema/`_patched_l3_text` 支持 `mode='fim'`；生产任务只有 2 行 masked stub、无 FIM 样本/前后文/依赖上下文 |
| 25 | 源码逆向与 BIR/BCS 表达 | 被旁路 | 可延期（B6） | `reverse_translate.analyze_slices/reverse` 保留但 `lw-d-batch-v1` 不调用；B6 基线结构 3/361、语义 0/361 |
| 26 | Agent 原始与过滤信息/真实工具调用观察 | 已替换 | 维持 | `trace_capture`/`TraceLedger`/`LwTraceRecorder` 存 raw/adapted/tool 观察；rerun1 42 visible/43 proposal/43 settlement/10 tool |
| 27 | ARA 多视图/逐层监督/失败恢复/评分偏好 | 主动延期 | 可延期（ARA 已停） | 仅 TRACE/逐层基础保留；ARA-6 多视图/对齐/Review 偏好未实现；按工单不复活 ARA |
| 28 | 八种训练视图生成能力 | 未实现 | 正式生产 F1 | 无 INTERACTION/GROUNDING/REASONING/IMPLEMENTATION-FIM/REVERSE_TRANSLATION/RECOVERY/DELIVERY/REVIEW-PREFERENCE 生成器 |
| 29 | 每层独立获取不需训练器重构 TRACE | 已保留 | 正式生产 F1 | 每层 invocation 有独立 role trajectory + view record + artifacts；缺按角色视图导出生成器 |
| 30 | 正式准入/JSONL 导出/Tokenizer/ChatTemplate/FIM/LossMask/小批量消费 | 未实现 | 正式生产 F2 | `dataset_export` 仅 legacy `task_record` JSONL/Parquet 骨架；`token_count=None`/`token_method=NOT_RUN`；无 tokenizer/chat template/FIM/loss mask/小批量测试；未找到同名 Training Readiness Audit 提案 |
| 31 | 原始候选/采样参数/教师版本/运行证据/状态变化/血缘保存 | 已保留（部分缺失） | 试生产阻塞 T1/T3 | raw/ledger/settlement/view 已存；采样参数、未选中候选、父链、catalog 摘要、repo_commit/tool_definitions/visible_scope 缺失 |
| 32 | 同源切片派生分组防污染重复监督 | 已保留（层状未接） | 正式生产 F1/F3 | 旧 `dataset_export.groups`/`admit_view`/CP `enforce_same_source_split` 保留；分层视图无导出/分组，生产 view parent root |
| 33 | 旧 SearchRunner 等是否被新入口旁路 | 被旁路 | 口径确认 | `teacher_batch.run_batch` `lw-d-batch-v1` 分派到 `lw_d_batch.run_batch_lane`；不创建 `SearchRunner`/`Workspace`/`TeacherHarness`/`PureExecution` |
| 34 | entry-07 严格/诊断双轨完整保留不追认 | 已保留 | 红线维持 | `lw_d_batch` `diagnostic_only=True, strict_result_rehabilitated=False`；`LW_NDT_ENTRY07` 严格 L2 1/8 保留；`diagnostic_clause_coverage(False)` |
| 35 | 区分 Schema/语义/UNKNOWN/环境/基础设施失败 | 已保留 | 维持 | `trace_ledger.classify_failure` 四类路由；`gap_compensation` 六类+INFRA；`run_batch_lane` 兜底粗分类；trial10 失败归因分列 |
| 36 | 模型守卫/修复隔离记账/安全权限/来源许可/污染防护/独立验收 | 已保留 | 维持（真实来源需接 F3） | `preflight`/`run_batch_lane` 守卫；DeepSeek repair 单独记账；`_hard_leak_gate`/`_leak_audit`；`admit_view`/`ExclusionTable`；rerun1 6 硬门槛全过 |
| 37 | 十题试生产覆盖范围不等于全功能验收 | 已保留 | 试生产口径 T4 | `lw_d_trial10` 本地自编单函数 stub；L1 10/10 gap、L3 0 gap；不含真实仓库/FIM/Best-of-N/多视图/正式导出，报告已限定非全功能验收 |

---

## 3. 37 项完整逐项矩阵

> 每项固定字段：状态 / 企划依据 / 旧实现位置 / 新实现与实际入口 / 训练数据类型与缺失证据 / 正式生产后能否低成本补回 / 最小修改方案与优先级。
> 引用格式：`文件::符号` + 原文；行号只作路标，按符号定位。`lw-d-batch-v1` 入口链固定为 `teacher_batch.run_batch → lw_d_batch.run_batch_lane → run_job`。

### A. 教师推理搜索（1–9）

#### A1 同状态多候选 Best-of-N
- **状态**：`被旁路`。
- **企划依据**：v0.8.6 §7.3 原文：“首版单任务串行、有限 DFS/回溯与简单邻接表；不用分布式状态或多 Agent 调度。发现搜索效率瓶颈再评估 best-first/beam、候选排序或 Value Model。”；v0.8.6 §11.3 要求保留“输入、必要检索候选、动作、实际观察、下一状态、接受/拒绝结果、后续验收和成本”。题面同时注明“搜索评分可选模式不强制”。
- **旧实现位置**：`data_factory/runner_v012.py::SearchRunner`：默认 `beam_width=2, candidates_per_state=2, rollout_depth=12, max_verifications=10`，`run()` 对同 `comparison` 状态的 siblings 逐候选采样并 `rank_progress`；`data_factory/teacher_harness.py` 亦有 `max_candidates=6` 及 `state['candidate_keys']`；`data_factory/workspace_batch.py::main` 记录 `best_of_n=config['search']['candidates_per_state']`；`data_factory/teacher_batch.py::run_batch` 的 `c1-batch-v1` 分支确有 `runner = SearchRunner(...)`。
- **新实现与实际入口**：`data_factory/teacher_batch.py::run_batch` 对 `manifest['version'] == 'lw-d-batch-v1'` 直接 `return lw_d_batch.run_batch_lane(...)`；`data_factory/lw_d_batch.py::run_job` 按 L1→L2→L3 每角色调用一次（修复/缺口恢复除外），不构造 `SearchRunner`、不产生同状态多候选。原文：`if isinstance(manifest, dict) and manifest.get('version') == 'lw-d-batch-v1': ... return lw_d_batch.run_batch_lane(...)`；`run_batch_lane` 创建 `producer = teacher`（或 `ScriptedLWProducer`）后直接 `result = run_job(...)`。
- **训练数据类型与缺失证据**：旧路径有 `workspace_events` 每候选记录（before/after/snapshot/features/outcome、`comparison` digest、`automatic_negative=False`）；新路径没有候选集合，只有单次 `teacher-proposal`/`layered-role-trajectory`。`lw-d-trial10-20261225-rerun1/store/index.sqlite` 实测：42 条 `teacher-visible-input`、43 条 `teacher-proposal`，无多候选事件。
- **正式生产后能否低成本补回**：**不能**。同状态未选中候选（及其验证/成本）只能通过再次调用模型生成（新模型 API，非低成本且不可复现同分布）。若正式生产保持单候选，须明确接受该数据缺失。
- **最小修改方案与优先级**：优先级 **中（可延期）**。不在 `lw-d-batch-v1` 恢复重量级 Beam；若需要 Best-of-N，作为显式可选模式在 `run_job` 外层对同一 projection 采样 N 次（独立验证、全部保留），仍保持 `training_eligible=false`，不改变冻结 Schema/Validator。

#### A2 温度/候选数/采样参数可配置
- **状态**：`未实现`（对 `lw-d-batch-v1`；旧路径部分配置）。
- **企划依据**：v0.8.6 §10.3 要求实际探测 context/结构化/采样限制，§11.1 要求“记录实际行为策略概率或使用对应训练方法，不混用不同采样分布”；ARA TRACE §3.1 Run Manifest 要求“模型：Provider、模型 ID、可获得的版本、生成参数”；工单优先“采样参数”不可补数据。
- **旧实现位置**：`data_factory/common/client.py::Client.request` 使用 `provider.get("temperature", 0)` 并可选 `seed`；`data_factory/runner_v012.py::WorkspacePolicy` provider 配置含 `temperature`，`SearchRunner` 配置含 `beam_width/candidates_per_state/rollout_depth`；`data_factory/l2_ablation.py::DEFAULT_TEMPERATURE = 0`。
- **新实现与实际入口**：`data_factory/l2_ndt_experiment.py::NDTRoleProducer._post_result` 原文：`'temperature': 0, 'stream': False, 'response_format': {'type': 'json_object'}, 'max_tokens': self._max_output_tokens`（硬编码）。`data_factory/lw_d_batch.py::main` 只透传 `harness_limits={'total_http_limit': total_http_limit, 'repair_limit': repair_limit, 'expected_school_model': args.expected_school_model}` 与 `search={'max_money': 0}`；`run_batch_lane` 的 `config_digest` 仅有 `digest({'provider': 'university', 'model': expected_model})`；`NDTRoleProducer` 的 `max_output_tokens` 通过 `_make_live_producers` 注入（默认 8192），**未写入 manifest/settlement**。实际 manifest 无 temperature/top_p/seed/max_tokens/candidate_count。
- **训练数据类型与缺失证据**：每次调用的 `teacher-model-settlement` 有 `provider/model/prompt_tokens/completion_tokens/total_tokens/transport/status`，无解码参数；`trace-ledger-call` 也未记录 decoding params。`temperature=0` 可从 `code_version`（实际 `968bb6…`）推断，但 `max_output_tokens`、未来温度/seed/top_p、候选数、实际请求参数快照不可从 Store 恢复；`config_digest` 不覆盖它们。
- **正式生产后能否低成本补回**：**不能**（尤其 `max_output_tokens`、候选数、未来采样变体）；若未来改代码，旧调用参数也无从核对。应在生产前立即冻结记录。
- **最小修改方案与优先级**：优先级 **最高（P0）**。只在 `lw_d_batch._make_live_producers`/`run_batch_lane`/`NDTRoleProducer._post_result` 增加一个纯记录字典（`decoding`），写入 `build_run_manifest(...)` 与每次 `trace-ledger-call`/`teacher-model-settlement`；同时将 `max_output_tokens`、`timeout_seconds`、`min_interval_seconds`、`max_transport_retries`、`provider.model`/endpoint 标识（不含凭证值）纳入 manifest。若保持单候选/温度 0，明确写 `candidate_count=1, temperature=0, top_p='not_sent', seed='not_sent'`；不改生成语义、不读密钥值。

#### A3 旧 Beam Search/候选排序/Scorer
- **状态**：`被旁路`。
- **企划依据**：v0.8.6 §7.3（首版不强制 Beam/排序/Value Model，后续按瓶颈评估）；§11.4（Scorer 可选，`L_Q` 是候选训练方法，不表示首版实现）；§8.2（排序初期简单规则，可选 `Score(p|s)`）。
- **旧实现位置**：`data_factory/runner_v012.py::SearchRunner.run` 使用 `ordered = rank_progress(siblings)`、`comparison_groups`、`chosen` 到 `beam_width`；`data_factory/scorer.py::features/rank`（`lexicographic-0.1`）、`::progress_features/rank_progress/progress_preference`（`workspace-progress-0.1.2`；`success_probability=None`，注释 `Unexplored, pending, tool errors and honest UNKNOWN never become negatives.`）；`workspace_batch.py`、`workspace_experiment.py`、`teacher_experiment_v013.py`、`protocol_suite.py` 均保留 `SearchRunner` 调用。
- **新实现与实际入口**：`lw_d_batch.run_job` 不导入/不调用 `SearchRunner`、`Workspace`、`scorer`；L2 规划输出由 `lightweight` 链接校验与 `l2_ndt_experiment._ndt_l2_validator` 校验，无候选排序或学习 Scorer。引用：`lw_d_batch.py::run_job` 只构造 `LayeredRuntime`、`NDTRoleProducer`、`ndt._build_frozen_l2_projection`、`ndt._verify_ndt_business`。
- **训练数据类型与缺失证据**：旧路径可产生 `workspace_events` siblings 与 `comparison_groups`（用于离线计算 `progress_preference`，但 `progress_preference` 未被 runner/export 自动调用）；新路径没有排序/偏好/Scorer 训练样本。旧路径与 `c1-batch-v1` 仍是可运行的兼容路径（`tests/test_workspace_v012.py` 等覆盖），但非当前生产入口。
- **正式生产后能否低成本补回**：**不能从新单候选路径回补**；旧路径数据是历史/兼容数据，不能冒充新入口数据。若不需要排序/Scorer 训练，可不补。
- **最小修改方案与优先级**：优先级 **低/可延期**。不恢复神经 Scorer 或重量级 Beam；若未来需要偏好/排序数据，独立作为可选实验模式挂接旧 `SearchRunner`/`scorer.progress_preference`，保留同状态约束和“UNKNOWN/未运行不标负”规则，不改新主入口默认路径。

#### A4 Workspace 逐步决策分解查询验证反馈回溯
- **状态**：`被旁路`。
- **企划依据**：v0.8.6 §5（Reasoning Workspace、Context Slice、Hole）、§6（接受/失效/恢复/UNKNOWN）、§7.1–7.3（HTN-inspire 动态层次规划、首版有限 DFS/回溯）；v0.9.1 只明确四层无状态会话 + 双向缺口消息，未规定 Workspace 图回溯。
- **旧实现位置**：`data_factory/workspace_v012.py::Workspace`（`BIND/IMPLEMENT/VERIFY/CLOSE`、`_query/_decompose/_perform`、`_invalidate_changed`、`fork/restore/snapshot`）；`runner_v012.SearchRunner`（frontier、round、pool、beam 回溯、checkpoint/replay）；`data_factory/adaptive/execution_v012.py::PureExecution` 作为独立执行；`teacher_batch.py` 的 `c1-batch-v1` 分支仍组装这四者。
- **新实现与实际入口**：`lw_d_batch.py::run_job` 的步骤是 L1（合同）→ `ndt._build_frozen_l2_projection`/L2（轻量 Plan）→ `ndt._ndt_l3_projection`/L3（单 patch/FIM）→ `ndt._verify_ndt_business`；信息缺口经 `runtime.request_information`/`resume_information` 回到同一角色/节点（`bidirectional_recovery`）；没有 Workspace 节点树、没有多分支 frontier/rollback/跨节点重验，也没有 L3 失败后自动回到 L2 重新规划（L3 失败只走 `_business_repair` 的 DeepSeek 修复）。引用：`lw_d_batch.run_job` 中 `task = dict(... candidates={}, primitives=[], training_eligible=False)`，`l2_projection = ndt._build_frozen_l2_projection(...)`，`handoff, l3_projection = ndt._ndt_l3_projection(...)`。
- **训练数据类型与缺失证据**：旧 `workspace_events`/`workspace_runs` 有 before/after/snapshot/feedback/比较组；新入口只有 `layered-role-trajectory`、`lw-view-record`、`l1/l2/l3` 消息投影与恢复链。`lw-d-trial10-rerun1` 实测无 workspace 事件；3 个 L2 gap 任务走恢复，1 个 L2 SAFE_STOP，没有回溯替代方案。
- **正式生产后能否低成本补回**：**不能**。单次线性调用/失败记录无法还原未探索的分解/回溯分支；需要重新设计任务/多轮调用并重跑。旧 Workspace 数据只在旧入口可得。
- **最小修改方案与优先级**：优先级 **中（可延期）**。先明确正式数据是否必须包含 Workspace/回溯轨迹；若必须，应复用 `workspace_v012`/`SearchRunner` 作为独立实验/生产支线（不塞进 `lw-d-batch-v1` 的紧凑分层协议）；若不必须，在数据分布报告中明确排除，不冒充已覆盖。

#### A5 同状态候选比较与可验证正负偏好数据
- **状态**：`未实现`（仅旧模块有可计算函数；新入口无候选比较/偏好记录）。
- **企划依据**：v0.8.6 §11.3 原文：“保留输入、必要检索候选、动作、实际观察、下一状态、接受/拒绝结果、后续验收和成本。一个状态可有多个合理 Method，不能将所有非教师选项标负。”并给出同状态排序损失 `L_rank = -log sigma(z_theta(W,a^+) - z_theta(W,a^-))`；§11.4 强调 `UNKNOWN/NOT_RUN/INFRA_ERROR` 不产生负标签。ARA-6 列表含“同状态候选偏好”。
- **旧实现位置**：`data_factory/scorer.py::preference`（要求 `context` 六个 `COMPARABILITY` 相同、`gate=PASS`、`terminal` 为 PASS/FAIL 且不同）、`::progress_preference`（只允许 `verified_success`/`business_counterexample` 两种 outcome，注释 `Unexplored, pending, tool errors and honest UNKNOWN never become negatives.`）；`runner_v012.SearchRunner` 记录 `comparison` digest 与 `comparison_groups`。**但**`progress_preference` 在 runner/导出代码中没有调用点（grep 仅测试/定义）。
- **新实现与实际入口**：`lw-d-batch-v1` 无同状态多候选，不记录 comparison group；`data_factory/dataset_export.py::export` 虽接受 `task_type in ('reasoning_action','recovery','preference','scorer')` 分支，但没有 `preference`/`scorer` 行的生成器，且需 `M3Admission` 审核 + `M3` 轨迹复现证据；`lw-view-record` 非训练样本，`admit_view` 只做拒绝门禁。
- **训练数据类型与缺失证据**：缺失同状态正/负候选对（`chosen`/`rejected`）、对应真实工具/验证结果和 `scope`；`lw-d-trial10-rerun1` 无任何偏好或 scorer 记录。已有 `progress_features`/`progress_preference` 只是可调的离线函数，不是已产数据。
- **正式生产后能否低成本补回**：**不能**。偏好需要同状态替代候选与独立执行证据；单候选生产没有 `a^-`，事后无法合成（合成会被视为伪造负例）。若只保留 `scorer.features` 历史，也缺对照。
- **最小修改方案与优先级**：优先级 **中（可延期；若训练目标含排序/偏好则升为高）**。在明确启用多候选时，记录 `comparison` digest、全部候选的 `before/after/verification/outcome/cost`，用独立执行证据生成 `preference` 记录（禁止把未运行/UNKNOWN/基础设施故障标负）；复用现有 `scorer.progress_preference` 与 `dataset_export` 的 `preference` 分支，不新建存储。

#### A6 教师多维评分（可行性/复杂度/内存/工程质量/安全）
- **状态**：`主动延期`。
- **企划依据**：`docs/ARA-v0.1-trial-decision-report-20261218.md` §5（ARA-1）：“第二档：试生产后确定细节”“建议每个适用维度以 0–4 离散评分……另设 UNKNOWN 与 NOT_APPLICABLE”“发现项单独记录目标节点/源码位置、问题类型、证据、严重性与修复建议”；`docs/ARA-R-proposal-20261217.md` §3.4“不合成单一总分……每个维度独立记录判定、严重度、证据引用与 UNKNOWN”。v0.8.6 §11.4 Scorer 是可选概率预测，并非教师多维评分。
- **旧实现位置**：无多维度教师评分器。`data_factory/scorer.py::features` 只有 `checks/pass/fail/unknown/required_count/unresolved_rate/contract_coverage/tokens/calls/seconds/terminal/success_probability=None`（启发式，不是教师评分）；`l2_ndt_experiment` 有 T 组“语义等价审查”六维（义务/分支/异常/依赖/状态/副作用），但不是可行性/复杂度/内存/工程质量/安全评分。
- **新实现与实际入口**：`layered_harness` 的 L1–L3 输出 Schema 没有评分字段；`lw_d_batch` 不请求/不保存多维评分；`ARA-1` 按 TRACE-first 裁决后置（第二档，不作为试生产前置）。
- **训练数据类型与缺失证据**：缺 `dimension/score/severity/evidence/UNKNOWN/NOT_APPLICABLE` 记录；现有只有 L3 隐藏断言结果、L1/L2 验证反馈和 token/时间成本。若将来做评分校准，需要额外教师评审或人工标注，不能从当前轨迹凭空得到。
- **正式生产后能否低成本补回**：**原轨迹/源码/工具证据保留可支持事后评分**，但“教师多维评分”本身需新教师调用或人工标注（有成本）；不会因单次运行自动存在。若只保留 raw/TRACE，可后补评分实验，但不是零成本。
- **最小修改方案与优先级**：优先级 **低（可延期）**。按工单不实现神经 Scorer、不强制评分模式；保留 L1/L2/L3 投影、真实验证、成本、工具观察与源码快照即可（已基本具备）；若启动 ARA-1 校准，另立受控标注实验，先做 10–20 条小校准，不阻塞生产。

#### A7 Quality 与 Alignment 独立评价
- **状态**：`主动延期`。
- **企划依据**：`docs/ARA-v0.1-trial-decision-report-20261218.md` §1（ARA-3 Alignment Artifact）：E0–E4 证据等级、`alignment_edges` 多对多、`unresolved`；“参考对齐程度与候选正确性分开评价；正确的替代实现仍可保留为正样本”；`docs/ARA-TRACE-first-ruling-20261218.md`：“ARA-2、ARA-3、INVALIDATION 后置”。ARA-R §3.1/3.2 区分独立合理性评价与需求一致性评价。
- **旧实现位置**：无 Alignment Artifact 生成/校验器；`data_factory/training_admission.py` 的 `quality` 指 `sensitive/license/contamination/review/structural` 等准入质量，不是 ARA 质量/对齐评分；`scorer.progress_preference` 只依据执行结果，不记录对齐；`l2_ndt_experiment` 的 T 等价审查只覆盖 T 转换语义，不是通用 Quality/Alignment。
- **新实现与实际入口**：`lw_d_batch.run_job` 不生成 `alignment_edges`/`source_regions`/`ir_regions`/证据分级；`lw-view-record` 只有关联引用与版本，无对齐评分字段；`training_eligible=false` 全保持。
- **训练数据类型与缺失证据**：缺 ARA-3 对齐工件（E0–E4、source/ir/reasoning 映射、独立 `unresolved`）、缺“正确替代实现”与“结构不一致但正确”的分离标签；已有的是 L3 独立业务断言与部分验证摘要（可作为以后对齐的 E4 原料，但未生成对齐边）。
- **正式生产后能否低成本补回**：**可后补但非自动低成本**。原始模型响应/投影/工具/验证/源码若保留，可按 ARA-3 事后定位与人工/规则标注；但需新增对齐工程与可能的人工复核（ARA 已停，按工单不复活）。所以应**保存原料、不承诺现有运行已有对齐数据**。
- **最小修改方案与优先级**：优先级 **低（可延期）**。保持 TRACE 原始输入/输出、工具观察、验证证据、源码快照与版本；不在本轮建 Alignment Artifact 生成器；如果将来重启，使用独立的 `alignment-artifact.v0.1` 工件和显式 E0–E4，不改 BIR/BCS wire。

#### A8 按低分项/失败证据再推理优化重验证
- **状态**：`已替换`（失败证据修复/复验已承接；低分项多维优化未实现）。
- **企划依据**：v0.8.6 §6.2–6.4（Failure Record、责任节点、局部修复/重验）、§11.3（错误修复训练用失败前状态、错误动作、Failure Record、合法修复动作）；ARA-R §3.5（按 Review 问题重验）；工单“按低分项/失败证据再推理优化重验证”。
- **旧实现位置**：`data_factory/teacher_harness.py` + `repair_queue.py`/`repair_teacher.py`/`repair_wiring.py`（`RepairBridge`、`maybe_repair`、`repair_attempts`、`first_pass` 分离）；旧 `runner_v012` 的失败反馈（`History`/`feedback`、`recovery`）。旧 `scorer` 没有低分项循环。
- **新实现与实际入口**：
  - `lw_d_batch._business_repair`：L3 独立验证 FAIL 时通过 `RepairBridge.maybe_repair(... ledger_context=dict(..., layer='L3', call_kind='repair', route='REPAIR_BUSINESS'))` 调 DeepSeek，修复后用 `ndt._verify_ndt_business` 复验；`first_pass_verified` 明确 `not repaired`。
  - `lw_d_batch._l1_resume_repair`：L1_RESUME 原 Validator/注入失败时走 `call_kind='repair', route='REPAIR_L1_RESUME'`，复验仍用原 L1 Validator + 证据注入检查。
  - 缺口侧：`bidirectional_recovery` 将证据送回原节点/角色并独立复验（`RESUME_RESULT.verification_status`）；`lw-d-trial10-rerun1` 实际 10/10 L1_RESUME PASS、1 次 DeepSeek L2 repair（`repaired=true, first_pass_verified=false`）。
  - **缺口**：没有“低分项”维度（A6/A7 未实现）；`lw-d-batch-v1` 的 L3 失败不回到 L2 重新规划（仅修复 L3 输出）；NDT 实验的 `_append_feedback`/N/D/T L2 反馈不经过 `lw-d-batch-v1`。
- **训练数据类型与缺失证据**：已有 failure→repair→revalidate 记录、`teacher-repair-item`/`teacher-repair-event`/settlement、`lw-d-l1-ref-provenance`；缺低分项驱动的多轮优化轨迹（例如多维低分→改计划→重跑 L2→重验），也缺同任务多次优化前后成对数据。
- **正式生产后能否低成本补回**：失败证据修复链已在生产前可用且可保留；**未发生的低分项优化/多次迭代无法从单次修复轨迹补回**，需要新增评分与迭代调用。修复证据本身若保留 raw/repair 记录则可复现。
- **最小修改方案与优先级**：优先级 **中**。保持现有失败修复/复验记账（已实现），不要放宽 `first_pass_verified`；若需要“再推理优化”，可在 `run_job` L3 FAIL 分支增加一次、有预算上限的 L3→L2 feedback/replan（复用 `l2_gap_experiment._append_feedback`/`LayeredRuntime` 语义，不新造协议），并在结果中单独标 `optimized`/`first_pass_verified=false`。低分项循环等 A6/A7 后再做。

#### A9 保留优化前后/未选中候选及验证证据不覆盖原始
- **状态**：`已保留`（已发生的原始/补偿/修复不被覆盖；未选中候选因无多候选而不存在）。
- **企划依据**：v0.8.6 §7.3：“实际采样的动作记录可重放，但重新向模型采样不保证相同结果”；§11.3：“保留输入、必要检索候选、动作、实际观察、下一状态、接受/拒绝结果、后续验收和成本”；ARA TRACE §3.3“原始轨迹不可变”；LW F “原始记录与正式导出隔离”；old `SearchRunner` 注释：“Pruned and failed candidates retain their full snapshots and never become auto-negatives.”。
- **旧实现位置**：`data_factory/runner_v012.SearchRunner._candidate` 保存 `before_ref/after_ref/snapshot_ref`、`comparison`、`outcome`、`automatic_negative=False`、`sha256`；`workspace_v012.Workspace` 的 `history`、`quarantine`、失败/回滚保留；`Store.append` 内容寻址不可变。
- **新实现与实际入口**：
  - `Store` 为 append-only（`Store.artifact` 内容寻址；`trace-ledger` 记录 `raw_ref`/`result_ref`）。
  - `lw_d_batch._record_l1_ref_provenance` 存 `compensation_content_ref`（模型原始补偿输出）与 `final_content_ref`（注入/修复后复验内容），两套 provenance；`injection_does_not_rehabilitate_model_declaration=True`；`lw-d-l1-ref-provenance` 10 条（rerun1）。
  - `LwTraceRecorder` 存 `teacher-visible-input`、`teacher-proposal`、`teacher-model-settlement`、`teacher-tool-observation`；`trace_calls` 保留原始响应与错误。
  - **缺口**：`lw-d-batch-v1` 没有多候选，故没有“未选中候选”；`lw-d-trial10-rerun1` 的 42 条 view record 只覆盖 invocation，无 handoff/verification view（但 `layered-role-trajectory` 记录状态与 `bidirectional-independent-verification` 单独保存在 raw）。
- **训练数据类型与缺失证据**：已保存原始 response、补偿前后、验证结果、失败/修复、重试；缺失未选中候选（仅启用多候选时才有）、缺失跨层 parent view 链（见 #31）。旧路径的 `workspace_events` 仍保留完整候选快照，但仅旧入口产生。
- **正式生产后能否低成本补回**：**已保存的原始证据不会被覆盖**，可复用；未选中候选不可从单候选回补（需重采样）。若代码未来改动覆盖格式，仍应保留旧内容寻址 artifact。
- **最小修改方案与优先级**：优先级 **高（保护性）**。保持 append-only、每次修复/注入都引用原始内容、禁止就地 UPDATE/DELETE；在 #31 的 view/exporter 中显式区分 original/compensation/final/repaired/unselected；若启用多候选，全部候选快照与独立验证都必须保留，不能只保留选中者。

### B. Primitive（10–15）

#### B10 Top-K 检索及完整候选记录
- **状态**：`被旁路`（检索和 compact 候选存在；完整检索证据在 `lw-d-batch-v1` 被压缩丢弃）。
- **企划依据**：v0.8.6 §8.2：“先使用稳定 ID、标签、SQLite/FTS5/BM25 和结构化元数据过滤……只有实测检索召回不足时才加 embedding/ANN/reranker”；“适用性是三值谓词 `H(s,p)∈{PASS,FAIL,UNKNOWN}`；FAIL 排除；UNKNOWN 可以作为待查询候选，不能作为已满足硬约束的绑定”；LW 提案 §7 D/§12.2 要求 `core_v1` 查询与投影策略、raw_count/filtered_reasons/reference_count/plan_ref_count、目录摘要；ARA TRACE §3.2 要求实际工具/检索观察与可复现引用。
- **旧实现位置**：`data_factory/retrieval_v012.py::CompatibleRetriever.for_node`（`selected = accepted[:self.top_k]`，返回 `eligible/returned/abstained/rejected`）；`::PrimitiveCandidateProjector.project`（`raw_ranked`、`filtered`、`retained`、`selected`、`omitted_top_n`、`max_chars` 预算裁剪）；`_project` 生成 `primitive_projection` 的 `evidence`（`query`、`catalog`、`providers`、`ranking`、`injection`、`binding_authorized=false`、`execution_eligible=false`、`score_is_evidence=false`）；`l2_ndt_experiment._freeze_projection_record` 将完整投影/摘要写入 Store（NDT 实验路径）。
- **新实现与实际入口**：`data_factory/lw_d_batch.py::run_job` 调用 `l2_ndt_experiment._build_frozen_l2_projection(task, l1_content=l1_content, retrieval_policy='core_v1', view=lw.LIGHTWEIGHT_VIEW)`；该函数先 `projection['primitive_projection'] = projector.project(...)`，但对 `lw/0.1` 最后构造并 `return compact`，其中仅有 `node_id`、`bcs`、`symbol_scope`、`candidates`（每项仅 `id/revision/candidate_class/description/permission/binding_authorized/executable/runtime_revalidation_required`，最多 64 个）。`lw_d_batch` 没有调用 `_freeze_projection_record`。
- **实际只读验证**：`lw-d-trial10-20261225-rerun1` 的 L2 projection artifact 键仅为 `['bcs','candidates','node_id','symbol_scope']`，`candidates` 数 10，无 `primitive_projection`；同一只读探针 legacy 视图有 `primitive_projection.evidence`（`raw_count=23`、`filtered=2`、`injected_ids` 10、`formal_ids=[]`、`reference_ids` 10、`catalog.count=26`、`providers.count=24`）。即：**Top-K 实际执行了，但完整候选记录/排序/过滤/省略/快照摘要不落盘**。
- **训练数据类型与缺失证据**：已有 10 个候选别名的 id/revision/class/description/permission 标志（可作为“模型看到过哪些候选”的最小证据）；缺失 `score/rank/matched_terms`、`preconditions/postconditions/contracts/effects`、`filtered_reasons`、`omitted_ids`、`raw_count`、query/expanded digest、catalog/provider digest、`cache_identity`。在 trial10 中检索执行器 `l2_ablation._retrieval_executor()` 为 `PureExecution(None, {}, {})`，`bind` 一律 UNKNOWN，故所有候选都是 `reference_candidate`、`plan_reference_allowed=False`；没有实际 Primitive 选择/绑定。
- **正式生产后能否低成本补回**：**有条件可以重算，但不能保证**。若 `task`/L1 输出、code version 与 catalog 目录仍未变，可离线重跑 `PrimitiveCandidateProjector` 重建；但生产 run 未保存 catalog/provider 快照摘要，catalog 一变就无法证明重算对应当时版本；且被省略的 `ranking/filtered` 依赖当时输入与 `max_chars`。因此应视为**生产前必须落盘**。
- **最小修改方案与优先级**：优先级 **高（P0 试生产/正式生产）**。在 `lw_d_batch.run_job` 构造 L2 投影后，保留完整 legacy/内部投影对象（或调用 `l2_ndt_experiment._freeze_projection_record(task, full_projection, l1_digest=digest(l1_content))`）并 append 到 raw/artifact；在 compact projection 生成前不要丢弃 `primitive_projection`；把 catalog/provider/query digest 写入 manifest 与 view record versions。纯记录，不改冻结 Schema/Validator。

#### B11 正式库快照版本关联（非长期消融固定环境）
- **状态**：`未实现`（`lw-d-batch-v1` 未关联正式库快照；模块/NDT 实验有部分能力）。
- **企划依据**：v0.8.6 §8.1–8.2：“外部可增长的版本化行为知识；L0 摘要、可选 L1 结构、实现提供者和证据”“动态库更新只影响相关绑定与检索结果，负查询也有库版本”；LW 提案 §5/§7 D：“`cache_identity` 摘要纳入语言、目录版本、族、状态、签名及提供者环境摘要”；ARA TRACE §3.1 Run Manifest 要求“Primitive Library：固定快照、实际使用的 Primitive 版本”，且“版本号不能替代内容哈希”；CP/EXCLUSION 要求固定来源与快照。
- **旧实现位置**：`data_factory/retrieval_v012.py::PrimitiveCandidateProjector._catalog_digests`（`digest(catalog)`、`len(catalog)`、`digest(providers)`、`len(providers)`、`snapshot_digest`）；`::project` 接受 `expected_catalog_digest/expected_provider_digest/expected_language` 并生成 `CATALOG_SNAPSHOT_DRIFT/PROVIDER_SNAPSHOT_DRIFT/REVISION_DRIFT/LANGUAGE_DRIFT`；`::_candidate` 在 `core_v1` 生成 `cache_identity = digest({language, catalog_version, family, state, signature, environment_digest})`；`l2_ndt_experiment._freeze_projection_record` 保存 `catalog_digest/provider_digest/query_digest/retrieval_policy/tokenization/catalog/providers`。
- **新实现与实际入口**：`lw_d_batch.run_job` 调 `_build_frozen_l2_projection(... retrieval_policy='core_v1' ...)` 但**不传** `expected_catalog_digest`/`expected_provider_digest`，不调用 `_freeze_projection_record`；compact candidate 只保留 `revision`，无 `catalog_version`/`cache_identity`；run manifest 没有 catalog/provider 摘要；`layered_harness.LayeredTrajectory._view_versions` 的 `catalog` 缺省是占位摘要 `digest({'catalog': 'layered-harness', 'version': LAYERED_VERSION})`。实际 rerun1 的 `lw-view-record.versions.catalog` 为占位摘要（不是 `875f25…` 那个 catalog digest）。
- **训练数据类型与缺失证据**：缺失“当时可见 Primitive 库内容/版本”的正式关联：没有 catalog digest、providers digest、catalog version、语言/环境摘要、cache identity、expected snapshot（漂移时无法判断是检索失败还是库变了）。已有 candidate revision 只覆盖被展示的那 10 条，且未附带库整体摘要。
- **正式生产后能否低成本补回**：**不能保证**。code version 可定位仓库代码与内置 catalog 版本，但如果正式库可变/追加或跨版本生产，没有快照摘要就无法还原当时的目录；即便能重算，也无法证明缓存/权限判定用了同一快照。必须在生产时记录。
- **最小修改方案与优先级**：优先级 **高（P0）**。把 `catalog.digest/count`、`providers.digest/count`、`query.digest`、`tokenization`、`retrieval_policy` 写入每次 L2 的 frozen projection record + run manifest；在 `LayeredTrajectory._view_versions` 允许从 projection 的 `catalog_digest` 覆盖占位摘要（`entry.get('catalog_digest') or ...` 已留接口，需要传入）；`expected_*` 从 manifest/`configs` 读取做漂移守卫。仅记录/守卫，不改冻结协议。

#### B12 候选排序/实际选择/权限验证/拒绝原因
- **状态**：`被旁路`（排序/权限模块存在；生产 compact 丢拒绝原因；trial10 实际无 Primitive 选择）。
- **企划依据**：v0.8.6 §8.2：三值适用性、FAIL 排除、UNKNOWN 不是已满足硬约束；排序初期简单规则，`Score(p|s)` 可选；§8.4 生命周期与“存在、适用、值得复用是三个不同条件”；LW 提案 §7 D 的 `formal_candidate` / `reference_only` / `plan_reference_allowed` 权限分离；ARA TRACE §3.2 要保存实际观察和证据。
- **旧实现位置**：`data_factory/retrieval_v012.py::permission_flags` 原文 `'binding_authorized': False, 'executable': False, 'mutually_exclusive': True`；`::_candidate` 设置 `candidate_class = 'formal_candidate' if formal else 'reference_candidate'`、`permission=dict(permission_flags(candidate_class), plan_reference_allowed=(policy == 'core_v1' and formal))`、`binding_authorized=False, executable=False, runtime_revalidation_required=True`；`::project` 的 `filtered` 记录 `NO_CORE_TERM_MATCH`、`REVISION_DRIFT`、`NO_REGISTERED_PROVIDER`、`EFFECT_NOT_ALLOWED`、`STALE_EXECUTOR_SNAPSHOT` 等 reasons；`lightweight.py::_validate_plan_links`/`_check_use` 对 `use` 检查 formal/plan_reference_allowed（reference-only use 拒绝）；`l2_behavior_plan.py::candidate_permission`/`apply_candidate_permissions` 保持权限字段。
- **新实现与实际入口**：`lw_d_batch.run_job` 的 L2 projection 使用 `PrimitiveCandidateProjector` 排名/过滤后只保留 10 个 compact candidate（含 `candidate_class` 与 `permission`），`binding_authorized/executable` 固定 false；但 `filtered` 列表与 `ranking` evidence 不进 Store。trial10 实际用 `ablation._retrieval_executor()`（`PureExecution(None, {}, {})`），注释原文 `No operator contract is granted here: every bind check is UNKNOWN, so retrieval can only produce formal/reference observations, never executable bindings.`，因此全部 `bind` UNKNOWN → 全 `reference_candidate`、`plan_reference_allowed=False`；L2 只能输出 `do` 行为步骤，无 `use`。
- **训练数据类型与缺失证据**：已有候选权限标志（`binding_authorized=false/executable=false/reference_only=true`）和 10 个被展示候选的 id/revision/class/description；缺失：原始 BM25 排名与分数、为什么被拒绝（filtered reasons）、被 Top-N/上下文裁掉的候选（omitted）、实际选择/未选择理由（因为生产无选择）、permission→选择的对应证据。`lw-d-trial10-rerun1` 无 Primitive 使用/绑定记录。
- **正式生产后能否低成本补回**：排名/拒绝原因可只在同一 catalog/code/输入下重算；**实际选择/拒绝行为**若无多候选/多记录分叉则无法事后补；若生产需要 Primitive 使用/组合监督，当前 trial10 根本不产生，会形成数据空洞。
- **最小修改方案与优先级**：优先级 **中—高（与 #10/#11 同批）**。在保存 full projection evidence 时保留 `ranking.ranked_ids/filtered/kept_count/injected_ids/omitted_ids` 与每个候选的 permission 快照；在每次 L2 输出中记录 `use` 选中/未选中及拒绝原因（如 `plan_reference_allowed=false`、`UNKNOWN`、`hard_blocker`）；若生产要促进 Primitive 数据，应为任务提供显式受审 `allowed_primitives`/contracts（例如 `PureExecution` 的 `contracts` 而非空 `{}`），仍保持 `binding_authorized=false`/`executable=false` 直到独立授权。

#### B13 使用/组合/FIM 修改/新提议数据捕获
- **状态**：`被旁路`。
- **企划依据**：v0.8.6 §8.4（先保存成功程序与结构化 Method 轨迹，再参数化/契约提取/独立验证）、§9.1（FIM 局部实现）、§11.6（`L_FIM`，`c` 为 Hole 局部接口/契约/父约束/直接依赖）；LW 提案 §7 D（FIM 保存 diff/patch_digest，拒绝变契约；`primitive_variants.build_family_sidecar`）、§7 F（新提议只进 Candidate/审核区）；`docs/ARA-v0.1...` §9（LOCAL_IMPLEMENTATION 后续 FIM 数据来源）。
- **旧实现位置**：`data_factory/l2_behavior_plan.py::stage_plan_proposals`（docstring 原文 `This never binds, installs, promotes or writes a trusted catalog entry.`）和 `::record_verified_local_implementation`（docstring 原文 `This helper never binds, installs, promotes or modifies the frozen catalog.`）已在 `l2_gap_experiment.py`（`runtime.stage_behavior_plan_proposals(...)`、`bp.record_verified_local_implementation(...)`）使用；`teacher_harness.py::propose` 调 `stage_suggestion`；`primitive_variants.build_family_sidecar` 支持 `relation='fim_adaptation'`、`patch_digest=digest(diff)`；`l2_behavior_plan._stage_compact_plan_proposals` 要求 `projection.get('proposals')` 中有完整 `primitive_suggestion_v012`。
- **新实现与实际入口**：`lw_d_batch.run_job` 没有调用 `stage_behavior_plan_proposals`/`stage_suggestion`/`record_verified_local_implementation`/`build_family_sidecar`；L2 使用 `l2_ndt_experiment.d_l2_prompt(view=lw/0.1)`，其原文明确：`不得输出 v1 的 target、goal_ref、contract_ref、schema_version、proposals`；lw Plan 的 `suggest` 只是 `Id` 引用（行为族名），不是完整 `primitive_suggestion`；compact projection 也不含 `proposals`（实测 keys 仅 4 个）。L3 schema 支持 `mode='fim'` 且 `_patched_l3_text` 会校验 prefix/suffix，但 trial10 全为 2 行 masked stub + patch，没有 FIM 输出样本，也没有 FIM variant sidecar。
- **训练数据类型与缺失证据**：已有 L2 输出（Plan v2/expanded digest）与 L3 编辑/验证——可在 raw 中找到 `do`/`patch`/`FIM` 结果；缺失：`primitive_suggestion` 完整提议（capability id、needs、providers、validation plan、provenance）、`record_verified_local_implementation` 的本地实现证据/FIM diff/patch digest/复用评估、sidecar 的 family/variant 关系。若模型按 prompt 没写 `proposals`/FIM 模式，则这些字段根本未产生，无法事后补全。
- **正式生产后能否低成本补回**：**部分可补、部分不可补**。raw `teacher-proposal` 仍保存（若未来 prompt 允许产 `proposals` 或输出 `suggest`），可离线跑 staging；但当前 LW D prompt 明确禁止 proposals、trial10 全 patch，所以**新提议/FIM 变体数据当前并未产生，无法回补**；若正式生产需要这些训练类型，必须改 prompt/Schema 接收面（不降低 Validator）并在生产时捕获。
- **最小修改方案与优先级**：优先级 **高（若试生产/正式要收集新提议、组合、FIM 数据）**。最小改动：在 `lw_d_batch.run_job` 的 L2/L3 处理后调用现有 `runtime.stage_behavior_plan_proposals(...)` 与 `bp.record_verified_local_implementation(...)`（保留其结果 `approval='pending'`/`available_for_bind=False`）；为 compact projection 提供受控 `proposals` 字典（仅受审建议，非授权）；FIM 任务在 `lw_d_trial10`/CP 任务中提供真实 prefix/suffix 上下文；不要绕过 `ingest`/`promote`。

#### B14 相似功能不同状态前置区分
- **状态**：`被旁路`（模块有状态/前置区分；生产入口 compact 未暴露）。
- **企划依据**：v0.8.6 §8.1–8.2（Primitive 的适用性硬约束：类型/权限/必要契约/效果；相似度不能抵消硬冲突）；LW 提案 §9.1 原文“Primitive 状态：同名函数、同输出类型即可复用（反例）；族描述共享行为，state 区分 checked/wrapping、原地/复制等可观察差异；variant 选择已登记实现；状态不等于实现就绪”；§7 D `primitive_variants` sidecar（语义/环境/实现/FIM 变体）。
- **旧实现位置**：`data_factory/primitive_variants.py::contract_identity` 包含 `'state': copy.deepcopy(state)` 及 `inputs/output/requires/ensures/effects/errors`；`build_family_sidecar` 在同契约不同实现/环境/状态时给出 `implementation_variant`/`environment_variant`/`semantic_variant`，相似只召回不硬拒；`retrieval_v012._candidate` 的 candidate 含 `preconditions/postconditions/contracts/state/variant`，`_candidate_compatibility` 用 `executor.bind`/`binding_contracts`/`allowed_primitives`/`effects` 检查。
- **新实现与实际入口**：`lw_d_batch.run_job` 的 L2 compact `candidates` 仅保留 `id/revision/candidate_class/description/permission/binding_authorized/executable/runtime_revalidation_required`，不向 L2 投影暴露 `preconditions/postconditions/state/variant/contracts`；`l2_ablation._retrieval_executor` 空 contracts 使所有兼容性为 UNKNOWN；`primitive_variants.build_family_sidecar` 未在 `lw_d_batch` 调用。L2 Plan 的 `state`/`variant` 字段在 `lightweight` 里存在，但语义校验要求引用 BCS terms；生产中 BCS 未为每个候选提供状态区分。
- **训练数据类型与缺失证据**：缺失同一功能族内不同状态/前置的候选对比与选择理由（checked/wrapping、原地/复制、别名/所有权等）；缺失 `semantic_difference/environment_difference/implementation_difference`、sidecar relation 与 family_id；生产中未暴露状态前置给教师，无法验证其是否真的区分。
- **正式生产后能否低成本补回**：**不能**从当前 compact 投影/单候选输出恢复“教师看到过状态并区分”的监督；模块 catalog 若有 state 元数据可重算 sidecar（离线），但教师是否按状态选择需要新采样。若未来正式 Primitive 库包含同族多状态，必须在投影/检索阶段接线，否则数据缺失。
- **最小修改方案与优先级**：优先级 **中（正式库启用/多候选时升为高）**。在 `_build_frozen_l2_projection` 的 compact candidate 中按受控字段加入 `state`/`preconditions`/`postconditions`/`variant`（或把 sidecar 摘要写进 full evidence 而不暴露给教师直到需要）；在检索/Plan 校验中保留“状态/前置不兼容即 FAIL/UNKNOWN”语义；把 `primitive_variants` 生成/校验接入真实 Primitive 来源审核（不是自动绑定）。

#### B15 提议与晋升安装独立教师不自认证
- **状态**：`已保留`（独立性/门禁完整；但生产入口不自动调用 staging，见 #13）。
- **企划依据**：v0.8.6 §8.4：“Promote 是离线知识晋升提议，不是在线模型直接把候选写进可信库”；§8.4 生命周期 `Candidate → Verified → Reusable（可选 Preferred）→ Deprecated/Invalidated`；`docs/primitive-decisions.md` 与 `TODO.md` 红线（不自动批准 Primitive 安装/晋升）。
- **旧实现位置**：`data_factory/teacher_suggestions.py::stage_suggestion` docstring `Suggestions are untrusted candidates, reusing the existing ingest/review lane.`，返回 `approval='pending', training_eligible=False, available_for_bind=False`；`data_factory/primitive_ingest.py::ingest` docstring `Validate and stage exactly one Candidate; a proposal can never promote itself.`；`::_authority_record` 原文 `raise TypeError("promotion requires TrustedProgram or HumanReviewer; model input cannot promote")`；`::promote` 逐级 `Candidate→Verified→Reusable`、需要独立证据/exclusion table/bounded approvals、写 `primitive_promotions`；`primitive_variants.stage_variant_candidate` 先跑 `ingest` 硬门禁，sidecar `approval='pending'`、`available_for_bind=False`。
- **新实现与实际入口**：`lw_d_batch` 只输出/记录候选与验证，不调用 `promote`、不绑定/安装 Primitive；`chain admitted=false`、M7 BLOCKED 未变；`training_eligible=false`。若未来把 `stage_behavior_plan_proposals` 接回（#13），仍只进 Candidate/审核区，不自动晋升。
- **训练数据类型与缺失证据**：若 staging 被调用，可产出 `primitive-suggestion-candidate`、`teacher-suggestion-occurrence`、`primitive_promotions`（仅人工/TrustedProgram）；当前生产 trial10 没有 proposal 数据（#13）。缺失不影响独立性要求本身。
- **正式生产后能否低成本补回**：建议/晋升的独立性无需补；但如果正式数据需要“提议→审核→晋升”的证据链，生产时必须调用 staging 才能保存（raw 保存了模型输出可离线提取，但需确认输出含完整 suggestion；当前 LW D prompt 不要求）。
- **最小修改方案与优先级**：优先级 **维持红线**。保持 `ingest`/`promote`/`stage_variant_candidate` 授权边界；不把 `TrustedProgram`/`HumanReviewer` 暴露给模型；不在 production lane 自动 promote/install；若要收集建议，按 #13 接 staging，结果仍 `pending`/`available_for_bind=false`。

### C. 分层（16–22）

#### C16 L0 语言过滤/日志裁剪/人格/工具选择/拒绝/问询/交付
- **状态**：`已保留`（Schema、工具、提示词与交付路径保留；生产 `lw-d-batch-v1` 当前不调用 L0 模型）。
- **企划依据**：v0.9.1（`README.md`）原文：“**L0 语言层**（入口/澄清/交付，工具最小集只读查询 + ask_user，编辑/执行不给 L0；训练不着急，只内化条件化风格——编程克制、用户有情绪时可爱）”；“L0 另有纯自然语言回复、非编程分流与最终交付三类输出。”；v0.8.6 §10.2 教师/语言角色分离；ARA TRACE 决策 2（不要求在试生产前新增结构化决策输出）。
- **旧实现位置**：`data_factory/layered_harness.py::ROLE_DEFINITIONS['L0']`（`can_edit=False, can_execute=False`，`allowed_tools=L0_TOOL_NAMES`）；`::_l0_output_schema` 九个分支：5 个 `l0_tool_call`（`repo_overview`/`find_symbol`/`read_region`/`find_references`/`ask_user`）、`l0_handoff`、`l0_reply`、`l0_triage`（`request_class=NON_PROGRAMMING`，`route ∈ ANSWER_IN_L0|ASK_USER|DECLINE`）、`l0_final_delivery`（`status ∈ DELIVERED|PARTIAL|BLOCKED`）；`::L0ReadOnlyTools` docstring 原文 `Minimal L0 read-only tool surface; editing and execution are absent.`；`::ReadOnlyRepoSnapshot.read_region/find_references/ask_user` 有 `max_tool_region_lines`/`max_tool_result_chars`/`max_array_items`/`find_references` 等上限。
- **新实现与实际入口**：`prompts/layered_harness/L0.md` 原文：“你是 Minari（米娜璃）的 L0 只读交互教师”“保留原始标识符、版本、失败输入、首个相关异常和必要调用链。合并重复日志，不能按 INFO 等级盲删影响因果判断的信息”“业务选择不能从事实推出，或必要上下文无法取得且用户可以提供时，用 ask_user 工具”；lw/0.1 段要求“只补当前 projection 明确指定的槽，并为每个补齐值给出处”。工具实现 `L0ReadOnlyTools.call` 返回 `kind='l0_tool_observation', read_only=True, authority='observation-only'`。
  - **实际生产调用**：`lw_d_batch.run_job` 的 `L0` 只在 `_safe_stop`/`_apply_l1_recovery`/`record_information_delivery` 中作为结构化交付/观察角色；没有 `runtime.invoke('L0', ...)`；trial10 rerun1 的 42 条 `teacher-visible-input` 全为 L1/L2/L3（L1 20、L2 13、L3 9），**无 L0 模型调用**；10/10 工具观察为只读 `read_region`。
- **训练数据类型与缺失证据**：已有 L0 闭 Schema、5 工具定义/观察、`l0_final_delivery` 结构化记录；缺 L0 模型生成的 `l0_reply`/`l0_triage`（含 DECLINE/ASK_USER）/`l0_handoff` 样本，缺 L0 人格/日志裁剪/工具选择真实监督；`lw-d-batch-v1` 的最终交付是 Runtime 构造的 `transport='operator-verified-projection'`，不是模型输出（见 #22）。若正式训练 L0，需新增 L0 角色生产。
- **正式生产后能否低成本补回**：**不能**从当前运行补出 L0 模型输出（没有调用）；L0 工具观察/交付字段可复用；若将来只需“条件化风格”，可另起独立 L0 生产，不影响 L1–L3 数据。
- **最小修改方案与优先级**：优先级 **中/可延期（v0.9.1 明说 L0 训练不着急）**。若需要 L0 数据：在 `LayeredRuntime` 已具备 L0 schema/工具基础上，显式增加 L0 入口/会话（只读工具+非编程分流+最终交付），保持 `can_edit=False/can_execute=False`，不把 L0 模型写入 L1–L3 主链；导出时单独标识 `role='L0'`/`model_generated=True`。

#### C17 L1 低负担形式化/义务提取/UNKNOWN/上行
- **状态**：`已替换`（新分层 L1 已在生产入口 live；但 L1 提示导致分布失真，见 #37）。
- **企划依据**：v0.9.1（`README.md`）：“L1 转译层（自然语言转形式化契约，可带较大的 hole）”；`docs/decisions.md` 12-20：“L1 转译（形式化可带大 hole）”；v0.8.6 §5.1/5.2/6.4（Goal/Contract/Hole、UNKNOWN 动态调度、信息不足上行）；LW 提案 §3/§4/§6/§7 B（`project_bcs`、`l1` 任务槽证据、UNKNOWN 上行）。
- **旧实现位置**：`data_factory/reasoning_teacher.py`（单步 Policy/Mock replay）与旧 `teacher_harness`/`protocol_assembly` 的 L1 形式化路径；旧 `runner_v012.Workspace._decompose` 有任务分解，但旧架构不是四层无状态 L1；现在 `c1-batch-v1` 仍保留这些旧实现。
- **新实现与实际入口**：`data_factory/layered_harness.py::_l1_output_schema`（`kind='l1_formal_goal_contract'`，`goal`/`contract`/`holes`，`hole_def` 含 `blocking`/`question`/`acceptance`）；`validate_role_output('L1', ...)`；`LayeredRuntime.resolve_l1`（`routing_mode='evidence'` 下只有受信 Event 能决定上行/继续）；`data_factory/lw_d_batch.py::run_job` 的 live L1 调用（`_invoke_traced(..., role='L1', ...)`），`_apply_l1_recovery`，`_inject_l1_resume_refs`，`_l1_resume_repair`。
- **实际数据（rerun1）**：10 题全部初始 L1 output 含 blocking hole（L1 20 次调用 = 10 original + 10 L1_RESUME）；L1_RESUME 10/10 PASS（5 题模型自声明 refs、5 题 Runtime 注入；`ref_track` 公开 `model_declared_ref_coverage=4/9` 还是 `5/10` 取决于汇总口径，Store `lw-d-l1-ref-provenance` 10 条完整）；`lw-d-l1-ref-provenance` 记录 `compensation_content_ref`（模型原始）与 `final_content_ref`（注入/修复后）。`_l1_prompt()` 原文：“`缺少仓库策略常量时用 blocking hole 请求，不猜测具体值。`”——这是 10/10 L1 gap 的直接原因。
- **训练数据类型与缺失证据**：已有 L1 原始合同、blocking hole、补偿合同、Runtime 注入 refs（provenance 分列）、L1 validator 结果；缺 L1 直接通过（无 hole）样本与 L2/L3 初始缺口样本（因 L1 全拦）。缺跨层 L1→L2 的正式 parent 视图（见 #31）。
- **正式生产后能否低成本补回**：**L1 数据本身可保留**；但当前单次运行不会产生“L1 无 hole → L2/L3 缺口”的分布；若将来需要这种分布，必须调整提示/任务并重新调用模型（不能事后合成）。
- **最小修改方案与优先级**：优先级 **高（P0 试生产分布）**。最小调整 `_l1_prompt`：只有真正影响本节点目标/契约/可行性的外部常量缺失时才要求 blocking hole，L1 不应预先要求所有仓库策略常量；L1 对“可能由 L2/L3 在实现阶段确认的具体常量”保持显式未知/非阻塞 hole 或记录为 downstream gap；不改 `_l1_output_schema`/Validator，不放宽 L1 语义。重跑 `trial10` 验证 L1/L2/L3 分布同时仍保持 `first_pass_verified`/硬门槛。

#### C18 L2 轻量 BIR/BCS/组合/Primitive 匹配/局部逆向/缺口判断
- **状态**：`已替换`（新 L2 轻量 Plan/BCS 已在生产入口；不产物代码逆向，且受 L1 分布掩盖）。
- **企划依据**：v0.9.1（`README.md`）：“L2 推理层（严格 BIR/BCS + Primitive，分步细化到形式化输入/输出）”；LW 提案 §3（BCS 条款/事实/类型）、§4（语言视图）、§6（Plan v2/Fact/Check/Event）、§7 C（`lightweight.py`）、§11（组合结构反例）；v0.8.6 §7–8（DECOMPOSE 优先、Primitive 硬约束、UNKNOWN）。
- **旧实现位置**：`data_factory/l2_behavior_plan.py`（v1 `behavior_plan`、`stage_plan_proposals`、`record_verified_local_implementation`）；`data_factory/l2_ndt_experiment.py`/`l2_gap_experiment.py`/`l2_ablation.py` 的 N/D/T 实验；旧 `runner_v012` 的 BIR/Workspace 推理。当前 `lw-d-batch-v1` 复用 `ndt._build_frozen_l2_projection`/`_ndt_l2_schema`/`_ndt_l2_validator`。
- **新实现与实际入口**：`data_factory/lightweight.py`（`PLAN_KIND='l2_behavior_plan_v2'`、`schema_for_view` 五根 Fact/BCS/Plan/Check/Event、`project_bcs`/`validate_links`/`expand_plan`）；`layered_harness._l2_lightweight_output_schema`（`oneOf`：`bir_body`、`l2_primitive_bind`、`l2_primitive_plan`、`l2_behavior_plan_v2`、`l2_need_context`）；`lw_d_batch.run_job` L2 live 调用 + `is_gap_output('L2', ...)`；`ndt._ndt_l2_validator` 先 run Schema/链接校验；`lw.expand_plan` 的返回原文：`'strict_validation': 'NOT_APPLIED', 'formal_pass': False, 'binding_authorized': False, 'executable': False, 'training_eligible': False`。
  - **局部逆向**：L2 不读取/逆向 Python 源码，只做轻量 Plan/BCS 推理；`reverse_translate` 是独立脚本（见 #25），未接入 `lw-d-batch-v1`。`Lightweight` Plan 的 `use` 只允许 `formal_candidate + plan_reference_allowed`；生产检索全为 `reference_candidate`，所以 trial10 全走 `do` 步骤，无实际 Primitive 绑定/组合。
- **实际数据（rerun1）**：L2 13 次调用（10 original + 3 L2_RESUME）；L2 gap 3 题（`discount_bucket`/`bucket_for`/`shipping_zone` 恢复 PASS）+ `role_weight` L2 SAFE_STOP（`PRIMITIVE/NO_TRUSTED_SOURCE`）；L2 严格/诊断双轨 6 条，`diagnostic_only=True, strict_result_rehabilitated=False`；`retry_delay` 1 次 L2 DeepSeek repair。L2 的 `metadata`/`expanded_summary` 保存原始/展开 digest，但不等于 formal BIR pass。
- **训练数据类型与缺失证据**：已有 L2 输入 projection（compact BCS/candidates/symbol_scope）、Plan v2/need_context、展开 digest、严格/诊断结果、缺口恢复链；缺 L2 `use`/Primitive 选择（因无 formal candidate）、`suggest`/proposals（LW D prompt 禁止）、BCS 自然语言条款的完整语义评审标注、真实 BIR body 样本（若有 `bir_body` 分支但 trial10 未用）、源码逆向 BIR/BCS（见 #25）。
- **正式生产后能否低成本补回**：L2 原始输出/投影已保存，可离线提取；但**未生成的 L2 gap/use/BIR 类型**不能从现有数据补回（需要新的任务/提示/候选授权与前向调用）；`expanded_summary` 只保留 digest 与 lossless 标记，完整 expanded 结构可以由 `lw.expand_plan` 从原始 plan 重算（若代码/投影一致）。
- **最小修改方案与优先级**：优先级 **中—高（与 #17/#24/#13 联动）**。保持 L2 严格 Validator；先修 #17 分布与 #10/#11 full retrieval/candidate 权限；对需要 Primitive 组合的数据提供显式受审 `allowed_primitives`（不是自动批准）；保留 `lw.expand_plan` 的 `strict_validation='NOT_APPLIED'` 诚实标记，不将其算 formal BIR PASS；如需源码逆向，另在 CP/reverse 数据流接，不塞进 L2 紧凑规划器。

#### C19 L3 局部补全/FIM/受限修改/验证/结构化返回
- **状态**：`已替换`（L3 已在生产入口；FIM 分支支持但生产无 FIM 样本）。
- **企划依据**：v0.9.1（`README.md`）：“L3 实现层（叶子节点局部 patch，快照匹配、临时副本原子应用、独立测试、结果回传）”；v0.8.6 §9.1（行为优先复用、局部 Coder/FIM）、§9.2（安全边界）、§11.6（FIM）；LW 提案 §7 E（`lw_handoff_01`、步骤责任索引、`plan_fidelity`、L3 复验）；ARA TRACE §3.2（验证事件/失败记录）。
- **旧实现位置**：`data_factory/l2_ndt_experiment._verify_ndt_business`（`L3PatchVerifier({task['path']: task['source']})` + `HiddenAssertionRunner(task)`）；`data_factory/l2_gap_experiment._run_l3_stage`/`_l3_checks`/`_l3_deviations`；`data_factory/l3_plan_handoff.py`（`build_view_handoff`/`accountability`/`validate_plan_fidelity`）；旧 `runner_v012` 的 IMPLEMENT/VERIFY 与 `PureExecution`（c1-batch-v1 保留）。
- **新实现与实际入口**：`data_factory/layered_harness.py::_l3_output_schema`（`oneOf`：`patch`、`fim`、`l3_need_context`；`patch` 需 `original`、`fim` 需 `prefix/suffix`；可有 `base_hash`/`plan_fidelity`）；`::L3PatchSnapshot`（`base_hash=digest(files)`）、`::_patched_l3_text`（`ORIGINAL_MISMATCH`/`FIM_CONTEXT_MISMATCH`）、`::L3PatchVerifier.verify`（临时目录、`_atomic_write_bytes`、`IndependentTestRunner` 必需、`_sanitized_test_result`、失败转 `l3_need_context`）；`l3_plan_handoff.py::build_view_handoff`（`schema='lw_handoff_01'`, `'require_fidelity': True`，缺失可达条款拒绝）、`::accountability`（`schema == VIEW_HANDOFF_SCHEMA: return _accountability_v2(...)`）、`validate_plan_fidelity`。
  - `lw_d_batch.run_job`：`ndt._ndt_l3_projection`、`l3_validator = validate_role_output('L3', ...)`、`ndt._verify_ndt_business`、`_business_repair`；`_record_verification` 在 `lw_d_batch` 本地写 `bidirectional-independent-verification` raw（不是 `LayeredTrajectory.record_verification` 视图，见 #31）。
- **实际数据（rerun1）**：L3 9 次调用，9 个 `teacher-proposal` 均为 `l3_local_edit/patch`；**FIM 0**（只读核验）；9 个 PASS 任务 `lineage_complete=true`/有 delivery；`_verify_ndt_business` 隐藏断言通过（用例数 7/9/9 等）。`role_weight` 未到 L3（L2 SAFE_STOP）。
- **训练数据类型与缺失证据**：已有 L3 projection（task/source_context/bcs/plan/candidates/symbol_scope/path/region/base_hash/plan_handoff/accountability_ids）、patch 编辑、base_hash/原文匹配、独立隐藏断言 PASS/FAIL、脱敏反例类别；缺 FIM 前后文样本、边界/失败恢复补丁样本、依赖上下文（多文件）、L3→L2 重新规划循环（见 #8）、`record_verification` view 记录（见 #31）。
- **正式生产后能否低成本补回**：已有 patch 样本可复用；**FIM 样本/多文件依赖补丁无法从单行 stub 运行补回**；需要新的 FIM 任务/源码上下文并重跑。L3 patch 的验证证据完整，可直接作为 IMPLEMENTATION/RECOVERY/DELIVERY 视图原料（经 #28 生成器）。
- **最小修改方案与优先级**：优先级 **中**。保留现有 `L3PatchVerifier` 与 `l3_plan_handoff` 严门禁；若要 FIM 数据，在 `lw_d_trial10`/CP 任务提供真实多行源上下文（`source_context` + `region` + prefix/suffix 目标），生成 FIM 样本；把 `runtime.record_verification`/`runtime.handoff` 接回生产入口以产生完整 view/血缘（见 #31）。

#### C20 缓存优先/仓库工具/缺失获取/过期失效
- **状态**：`已保留`（缓存优先/只读工具/缺口获取已接生产；过期失效未在生产入口配置）。
- **企划依据**：v0.9.1：“L0 工具最小集只读查询 + ask_user，编辑/执行不给 L0”；ARA-2（`repo_list`/`repo_search`/`repo_read` 三个只读工具，后置）；LW 提案 §5/§7 B（`decide_gap`、覆盖/冲突、缓存/工具/问用户/停止）；ARA TRACE §3.1（可见范围/快照）；v0.8.6 §6.4/8.2（UNKNOWN 动态调度/缓存版本）。
- **旧实现位置**：`data_factory/bidirectional_recovery.py::put_cache`（要求 `verified=True`、非空 `source`/`revision`、`verify_source` 独立核验通过）、`::read_cache`（`HIT`/`MISS`/`UNTRUSTED`/`EXPIRED`/`INVALID`；`expires_at` 比较）、`::request`（顺序：`REQUEST`→`CACHE_LOOKUP`→`EVIDENCE_ACCEPTED` 或 `TOOL_OBSERVATION`/`ASK_USER`/`UNAVAILABLE`，`EVIDENCE_REJECTED`、`CYCLE_STOP`/`BUDGET_STOP`）、`::resume`；`data_factory/workspace_v012.Workspace._invalidate_changed`（旧 Workspace 的失效联动）；`data_factory/layered_harness.L0ReadOnlyTools`/`ReadOnlyRepoSnapshot`（`repo_overview`/`find_symbol`/`read_region`/`find_references`/`ask_user`）。
- **新实现与实际入口**：`lw_d_batch._request_from_source` 对每个 gap 调 `runtime.request_information(...)`，传 `cache_key=source['cache_key']`、`revision=source['revision']`（策略文本 digest）、`tool='read_region'`、`arguments=...`、`validate_observation=_observation_validator(source)`；`now=None`（未设置 `expires_at`）；`_handle_role_gap` 在 source 为 None 且 `USER_BUSINESS_DECISION` 时走 ask_user，否则 `SAFE_STOP`；`L0ReadOnlyTools.call` 仅允许 5 个只读工具，返回 `authority='observation-only'`。`ReadOnlyRepoSnapshot` 有 `max_tool_region_lines`/`max_tool_result_chars`/`max_scan_files` 等上限，无写/执行工具。
  - **缺口**：生产入口未配置缓存 TTL/`expires_at`；仓库/Profile/契约变化后的 STALE 传播只在旧 `workspace_v012` 与 `cache_identity`（被 compact 丢弃）中有；ARA-2 的 `repo_list/repo_search/repo_read` 未建（ARA 已停/后置，L0 现有 5 工具不是 ARA-2 三工具）；`lw-d-batch-v1` `public_repo` 是每个 job 的内存合成 dict（masked source + policy text），不是真实仓库快照。
- **训练数据类型与缺失证据**：已有 `layered-information-recovery`（REQUEST/CACHE_LOOKUP/TOOL_OBSERVATION/EVIDENCE_ACCEPTED/INJECTION/RESUME_RESULT）、`layered-information-tool` 观察引用、`teacher-tool-observation`、`layered-information-cache`（实际 10 条）；缺失：缓存 TTL/失效事件（过期、revision 冲突、源变更 STALE）、真实仓库工具（repo_list/search/read）观察、多文件工具轨迹、工具权限拒绝样本（当前只有只读 read_region）。`lw-d-trial10-rerun1` 10 个工具观察全为 `read_region`，无 `ask_user`（用户业务决策仅在 `bidirectional_experiment` live 中验证）。
- **正式生产后能否低成本补回**：缓存/工具观察已保存的可复用；**未发生的过期失效/仓库工具/用户决策样本不可补**，需要新任务/新运行（或真实仓库 agent 任务）；`read_cache`/`Workspace._invalidate_changed` 能力在代码中，接线不需要重写。
- **最小修改方案与优先级**：优先级 **中/可延期**（对试生产非阻塞；正式生产若要求过期失效/真实仓库工具则升为高）。在 `_request_from_source` 为需要时效的仓库/策略事实设置显式 `expires_at`（配置/参数，不硬编码），并在 `lw_d_batch` 记录缓存来源/失效证据；接入 `ReadOnlyRepoSnapshot` 的版本/文件摘要到 `cache_identity` 与 `versions`；保持只读工具最小集，不把编辑/执行给 L0。

#### C21 双向反馈补偿恢复/无工具问用户/安全停止
- **状态**：`已替换`（旧单向/修复队列由新分层双向恢复取代；旧 `repair_queue` 保留）。
- **企划依据**：v0.9.1（`README.md`）：“交接双向：L3→L2 实现缺口、L2→L1 契约/信息缺口、L1→L0 外部信息上行；信息不足走 UNKNOWN/NEED_CONTEXT 分支，不许硬编。”；LW 提案 §5（七条转移图与完整 Event 载荷）；`docs/ARA-TRACE-first-ruling-20261218.md`（事实/信息缺口必须显式保存）；v0.8.6 §6.3–6.4（依赖/失效/UNKNOWN）。
- **旧实现位置**：`data_factory/layered_harness.LayeredRuntime.handoff/route_upward`（`ALLOWED_HANDOFFS` 双向六条边；`UPWARD_TARGETS`；拒绝非 gap 上行）；`bidirectional_recovery.request/resume/verify_l2_plan/record_delivery/inspect_delivery_lineage`；`gap_compensation.decide_gap`/`GapCompensationController`/`classify_gap`；`repair_queue.py`/`repair_teacher.py`（旧修复队列，保留）。
- **新实现与实际入口**：`lw_d_batch._handle_role_gap`：`_classify_and_match`（7 类：REPOSITORY_FACT/INTERFACE_CONTRACT/PRIMITIVE/ENVIRONMENT/USER_BUSINESS_DECISION/EVIDENCE_CONFLICT/CAPABILITY_PERMISSION）→ `_request_from_source` → `runtime.request_information`；无源/冲突/用户未回答 → `SAFE_STOP`；`_record_unresolved`；`runtime.resume_information` 原角色/节点恢复并独立验证；`_inject_l1/l2/l3_evidence` 注入证据；`verify_l2_plan` 验证 L2 真正消费证据；`record_information_delivery`/`inspect_information_lineage` 关联 delivery。`LayeredRuntime` 在 `routing_mode='evidence'` 下只接受受信 Event；`register_trusted_event` 记录 `layered-trusted-event`。
- **实际数据**：rerun1：10/10 L1_RESUME PASS；3 个 L2 gap 恢复；1 个 `role_weight` L2 SAFE_STOP；`layered-information-recovery` 88 条、`bidirectional-independent-verification` 22 条、`layered-trusted-event` 20 条；`BIDIRECTIONAL_RECOVERY_ACCEPTANCE_20261225.md`：五类真实任务（缓存命中、L2 仓库上下文、L3 实现细节、用户业务决策 ask_user+operator answer、EVIDENCE_CONFLICT SAFE_STOP）累计真实 HTTP 36/60、各至少一次首过 PASS、第五类 SAFE_STOP、无伪造。
- **训练数据类型与缺失证据**：已有完整恢复链（REQUEST→CACHE/TOOL/ASK→EVIDENCE_ACCEPTED→RESUME→RESUME_RESULT→DELIVERY）和原始/恢复双轨；缺 `lw-d-batch-v1` 的 handoff/verification view 记录（`runtime.handoff` 未调用，见 #31）；缺恢复后再次多轮迭代（当前每次恢复/一次修复）；无工具/用户回答样本需真实任务触发（`bidirectional_experiment` 有 live 证据，trial10 只有 read_region）。
- **正式生产后能否低成本补回**：恢复过程已记录，可复用；未发生的用户决策/冲突/多轮恢复需新任务/运行，不能伪造；`SAFE_STOP` 是真实负/停止信号，不应被当成训练负例（可作停止策略/失败恢复数据）。
- **最小修改方案与优先级**：优先级 **维持/高保护**。保持双向恢复与 `EVIDENCE_CONFLICT`/`SAFE_STOP` 语义；在 `lw_d_batch` 调用 `runtime.handoff(...)`/`record_verification` 以产生完整 handoff/verification 视图（不改变冻结 Schema）；导出时把 `model_authored` 与 Runtime 恢复记录分列；不要把 `SAFE_STOP` 标成模型语义失败。

#### C22 区分真实教师决策与 Runtime 确定性装配不冒充监督
- **状态**：`已保留`（原始/注入/装配已分记录；导出层尚无强制 `model_generated` 过滤）。
- **企划依据**：`docs/ARA-TRACE-first-ruling-20261218.md` 决策 1：`Teacher Harness 显式推理及响应：脱敏后保存原文`、`模型内部未公开推理：不要求记录`；决策 2：不新增结构化决策输出；v0.8.6 §11.1/§11.3：“只对模型生成的动作求策略梯度，Runtime 确定性提交、工具观察不作为模型 action token”；`docs/ARA-v0.1...` §3.3“不能获得的内部推理不要求、不猜测、不事后补写”。
- **旧实现位置**：`data_factory/layered_harness.LayeredTrajectory.record_invocation`：`entry` 含 `raw_digest/adapted_digest/message_digest/template_digest/schema_digest`、`adaptation`、`harness_context_fill`、`expanded_summary`、`transport`（`'repair'`/`'mock'`/`'http'` 等）、`session_policy='stateless-single-role'`、`training_eligible=False`；`_remember` 把 `raw`、`adapted`、`message`、`projection` 分别 artifact 化；`fill_role_context_defaults` 在 lw 下只补缺失确定性回显、冲突抛 `LAYERED_ECHO_CONFLICT`。
- **新实现与实际入口**：
  - `lw_d_batch._record_l1_ref_provenance` 明确分 `compensation_content_ref`（模型原始补偿）与 `final_content_ref`（注入/修复后），并记 `model_declared_ref_coverage`/`runtime_injected_refs`/`injection_does_not_rehabilitate_model_declaration=True`；`layered-information-injection` 记 `refs_policy='deterministic_runtime_refs'`。
  - `lw_d_batch.run_job` 的最终 L0 交付为 Runtime 构造：`transport='operator-verified-projection'`，`summary='lw/0.1 D-route completion with independently verified recovery.'`，`content` 经 `validate_role_output('L0', ...)`；它**不是模型生成**，但被写为 `role='L0'` 的 `layered_role_message`。
  - `trace_capture.record_view` 必填字段只有关联字段，不含 `transport`/`model_generated`/`authorship`；`lw-view-record` purpose=`layered_trace`，输出无 `model_generated` 标记；`training_admission.admit_view` 也不检查 `transport`。
- **训练数据类型与缺失证据**：已有 `teacher-proposal`（模型内容）vs `layered-information-injection`/`lw-d-l1-ref-provenance`（Runtime 注入）vs `lw-view-record`/`layered-role-trajectory`（视图/轨迹）；缺导出层的强制 `model_generated` 字段与过滤规则、缺对 `operator-verified-projection` 交付的显式“非监督”标记。若未来视图生成器直接把 `role='L0'` 记录导出，会把 Runtime 装配误当 L0 模型监督。
- **正式生产后能否低成本补回**：**可从现有 raw 派生**（`transport`/`projection`/`raw`/`message`/`lw-d-l1-ref-provenance` 已在 Store），但事后若原始 `transport` 丢失或有人仅按 role 拼接会污染监督；应在生成视图时显式过滤/标记，成本低。
- **最小修改方案与优先级**：优先级 **高（P0 正式生产监督纯度）**。在 `record_view`（或其上游 `_record_invocation_view`）增加 `model_generated: bool`/`authorship`/`transport`/`original_ref`/`injected_by_runtime` 字段（不改变冻结 BIR/BCS）；视图生成器默认只接受 `model_generated=True` 且 `purpose` 在受审允许集合的调用；Runtime 构造的 L0 交付、Runtime 注入的 refs、expanded/adapted 结果必须与模型原始输出分列（`final_content_ref` vs `compensation_content_ref` 已有）。不加新存储，复用 `record_view`/`dataset_export`。

### D. 数据训练（23–32）

#### D23 真实仓库切片/遮蔽/Git 历史配对/子任务派生
- **状态**：`被旁路`（CP 能力完整存在于离线工具与 NDT 实验任务；`lw-d-batch-v1` 未使用）。
- **企划依据**：v0.8.6 §12.2（真实项目固定 commit/源码行列/测试/工具版本/逆向 bundle）；`reports/data_factory/CP_MINIMAL_20261221.md`（固定提交 `35c4364…`、`join_type` 遮蔽/25 隐藏用例/lineage）；ARA-4a（裁剪闭包，后置）与 ARA-6（同源分组）；`docs/decisions.md` 12-20（v0.9.1 路径为双层/四层概念，不替代真实仓库切片要求）。
- **旧实现位置**：`data_factory/cp_minimal.py`：`mask_function`（保留装饰器/签名/docstring，函数体替换为 `raise NotImplementedError('df-cp-minimal masked target: ...')`，AST 复核签名不变）；`evolution_chain`（`git rev-list --reverse <commit> -- <path>` + AST 规范化摘要，记录 introduced/changed/blob）；`lineage_group`（`grouping_key: ['repo','path','symbol','function_evolution_chain']`）；`enforce_same_source_split`（冲突抛 `CPReject('same_source_cross_set', ...)`）；`discover_evidence`（`git grep` 调用方/行为测试）；`derive`（真实仓库样例生成）；`reverse_translate.analyze_slices`（依赖安全函数切片）。`l2_ndt_experiment._cp_tasks(repo_root, commit)` 用 CP 生成 `cp:safe_relative`/`cp:longest_common_run` 等 NDT 实验任务。
- **新实现与实际入口**：`data_factory/lw_d_trial10.py::_definition` 原文：`SOURCE_KIND = 'local_authored_trial10'`、`LICENSE = 'local_authored_internal'`，每个任务源是 `masked_source = ('def %s(%s):\n    raise NotImplementedError(%r)\n' % ...)`；`lw_d_batch._private_job` 构造 `public_repo` 仅 `{job['path']: job['source'], recovery_sources[*].path: source['text']}`，不是真实仓库快照，没有 commit/Git 历史/子任务派生。`lw-d-trial10-rerun1` 10 题均为本地自编单函数 stub，无真实项目来源。
- **训练数据类型与缺失证据**：已有 CP 离线样题（真实 `join_type` 函数、25 隐藏用例、SOURCE.json、lineage group、leak scan）；`lw-d-batch-v1` 缺失真实仓库切片、Git 历史配对、真实函数遮蔽、调用方/依赖切片、真实来源许可/污染链（见 #32/#36）；生产数据主要是 10 个本地自编单函数任务。`lw-d-trial10` 的 `source_kind`/`license` 明确标注本地自编，不能冒充真实仓库。
- **正式生产后能否低成本补回**：**工具能力可离线重跑 CP（无模型调用）**，真实仓库切片本身不需要“事后从旧运行补”；但当前生产运行没有产生这些样本，若正式训练要真实仓库数据，需在正式生产前**接入 CP 生产任务**（或单独数据流），不能把本地自编 trials 当作真实仓库覆盖。旧运行里的模型响应只属于 trials，无法补成真实仓库任务。
- **最小修改方案与优先级**：优先级 **中—高（正式生产数据覆盖）**。在 `lw_d_trial10` 之外增加受审的 CP 任务源（`cp_minimal.derive` 固定 commit → `mask_function` → hidden cases → `lineage_group` → `enforce_same_source_split`），将公开遮蔽包/私有判分包注入 `lw-d-batch-v1` 的 vault；保持 `training_eligible=false`、正式准入关闭；正式生产前把真实来源许可/污染/同源分组接上（#32/#36）。不改冻结协议、不重新引入重量级形式化。

#### D24 FIM 前后文/修改范围/源码快照/依赖上下文
- **状态**：`未实现`（L3 Schema/校验支持 FIM；`lw-d-batch-v1` 生产数据 0 FIM 样本，无真实前后文/依赖上下文）。
- **企划依据**：v0.8.6 §11.6 `L_FIM=-sum log p_psi(y_j | c, y_<j)`，`c` 是 Hole 局部接口、契约、父约束、直接依赖；§9.1（局部实现用小 Coder/FIM）；LW 提案 §7 D（FIM 保存从 diff 计算的 `patch_digest`、拒绝不一致摘要/变契约）；`reports/data_factory/LW_C_COMPACT_VIEW_20261223.md` L3 “保持 patch/FIM、原文锚点、base_hash”。
- **旧实现位置**：`data_factory/layered_harness.py::_l3_output_schema` 支持 `mode='fim'`（`prefix`/`suffix`/`replacement`，字段互斥）；`::_patched_l3_text` 对 fim 校验 `selected_body.startswith(prefix)`/`endswith(suffix)`，不符抛 `PatchVerificationError('FIM_CONTEXT_MISMATCH', ...)`；`L3PatchVerifier.verify` 做 base_hash/临时副本/独立测试；`data_factory/primitive_variants.build_family_sidecar` 支持 `derivation.kind='fim'`，`actual_patch_digest = digest(derivation['diff'])`，`derivation['patch_digest'] = actual_patch_digest`，`relation='fim_adaptation'`；`data_factory/l2_behavior_plan.record_verified_local_implementation` 保存 `fim_diff`（`replacement_digest`/`edit_digest`/`prefix_digest`/`suffix_digest`）但不自动触发。
- **新实现与实际入口**：`lw_d_batch._private_job` 每个任务 `region=dict(start_line=2, end_line=2)`、`base_hash=digest({path: masked_stub})`、`public_repo` 只有 masked stub + policy contract 文本；没有真实函数前后文、调用者/依赖上下文或完整源码快照。rerun1 的 9 个 L3 `teacher-proposal` 全部 `kind=l3_local_edit, mode=patch`（只读统计），FIM 0 次；`record_verified_local_implementation` 未调用，故无 FIM diff/patch_digest/family sidecar。
- **训练数据类型与缺失证据**：缺失 `prefix`/`suffix`、修改范围（start/end line）、完整源码快照、直接依赖/导入/调用上下文、FIM 输出、FIM patch digest 与 variant 关系；现有仅有 2 行 masked stub 的单行替换 patch，无法支撑 IMPLEMENTATION-FIM 视图。
- **正式生产后能否低成本补回**：**不能**。FIM 输入上下文在调用时必须可见并保存；单行 stub 的 patch 运行不可能事后变成 FIM。`cp_minimal` 可提供真实多行源码，但需要新建 FIM 任务并在生产时调用模型（新采样）。
- **最小修改方案与优先级**：优先级 **高（若正式训练含 IMPLEMENTATION-FIM；否则明确标记 FAIL 不声称覆盖）**。用 CP/真实源码切片构造带 `region` 的多行目标与前后文/依赖上下文，公开投影只给允许的 context/prefix/suffix；在 L3 prompt/schema 中要求 `mode='fim'`（或同时允许 patch/fim 并记录选择）；生产时调用 `primitive_variants`/`record_verified_local_implementation` 保存 FIM diff/patch digest；保持 `_patched_l3_text` 严格锚点校验，不放宽。

#### D25 源码逆向与 BIR/BCS 表达
- **状态**：`被旁路`（旧逆向转译离线管线保留；`lw-d-batch-v1` 不走源码逆向；B6 收率低）。
- **企划依据**：v0.8.6 §12.2（逆向数据管线、Source Map、bundle/coverage/unknowns）；`docs/decisions.md` D6（2026-12-12）：维持 mapping-first，361 函数复测基线“结构落入 3/361、语义 coverage 0/361”，补充持久化逐函数结果/固定输入/摘要/分类证据；B6（TODO）仍开放；LW 提案 §3/§4（轻量 BCS 是模型视图，不替代源码逆向）。
- **旧实现位置**：`data_factory/reverse_translate.py::analyze_slices`（依赖安全切片/unsupported/fallback-full）、`::reverse`（`elaborate_reverse` → `ValidatorAdapter.check` → `bundle_ref/validation/inventory/translation/source_ref/input_domain/coverage/syntax_coverage/slicing/target_ids`）；`data_factory/adapters/validator.py`（v0.2 ValidatorAdapter）；`data_factory/cp_minimal.py` 的 source/lineage 记录可在逆向中复用。当前 `lw-d-batch-v1` 不 import `reverse_translate`。
- **新实现与实际入口**：`lw_d_batch.run_job` 不用源码→BIR/BCS；它用 `lightweight.project_bcs(l1_content)` 从 L1 合同生成任务局部轻量 BCS（`bcs` 是 L1 合同投影，不是源码逆向结果）；L2 的 `bir_body` 分支存在但 trial10 未产生（L2 全 Plan）；无 `source_map`/`reverse` validation 证据。
- **训练数据类型与缺失证据**：已有 `reverse_translate` 离线 bundle/BCS/BIR/source_map/validation/coverage/unsupported/unknowns（B6 实验可复现）、CP source/lineage；生产 `lw-d-batch-v1` 缺失源码→BIR/BCS 样本、逐函数逆向摘要/固定输入/分类证据、逆向覆盖分布；语言层 BCS（L1 投影）与源码逆向 BIR/BCS 不是同一数据来源，不能混记为逆向数据。
- **正式生产后能否低成本补回**：**可离线重跑 reverse_translate（不调用模型）**，不产生 API 成本；但有效产出极低（B6 3/361 结构、0/361 语义），且正式生产运行不自动产生逆向样本。若正式训练需要逆向视图，需把 `reverse_translate` 接入正式任务/数据流并接受低收率/补齐依赖，不能从 L1 轻量 BCS 冒充。
- **最小修改方案与优先级**：优先级 **中/可延期（B6 mapping-first 已定）**。保持 `reverse_translate`/CP 离线；在正式数据计划中把“源码逆向 BIR/BCS”与“L1 轻量 BCS”分开列；若要提高 B6 收率，按 B6 既有路线投工单（31 个名称解析 + 20+10 外部契约阻塞），不把 L1 规划当逆向样本。

#### D26 Agent 原始与过滤信息/真实工具调用观察
- **状态**：`已替换`（新分层入口与 TRACE 记录已承接；旧 `teacher_harness` 轨迹保留）。
- **企划依据**：`docs/ARA-v0.1-trial-decision-report-20261218.md` §3（Run Manifest/Event Ledger/教师原文/工具三层）、`docs/ARA-TRACE-first-ruling-20261218.md`（TRACE 先行裁决：保存脱敏实际请求/响应/工具观察/Workspace 变化/验证/失败/成本）；v0.8.6 §12.4（推理探针/行为探针/采样 log-prob）；LW F（脱敏 `record_view`）。
- **旧实现位置**：`data_factory/trace_capture.py::build_run_manifest`、`::redact_payload`（`REDACTION_RULES_VERSION='ara-trace-redaction-v2'`、凭证占位符/URL 凭证脱敏）、`::record_run_manifest`、`::verify_trace_completeness`；`data_factory/trace_ledger.py::TraceLedger.claim/finish/record_route`（`raw_ref`/`result_ref`/usage/error/status/transport）；`data_factory/layered_harness.LayeredTrajectory.record_invocation`（`raw_ref`/`adapted_ref`/`projection_ref`/`message_ref`/`adaptation`/`harness_context_fill`）；`LwTraceRecorder.visible_input/proposal_and_settlement/record_tools`。
- **新实现与实际入口**：`lw_d_batch.run_job` 通过 `LayeredRuntime`/`NDTRoleProducer` 调模型；`run_batch_lane` 写 `teacher-batch-input`、`ara-trace-run-manifest`；每次调用由 `TraceLedger` 记 `IN_FLIGHT`→`finish`，`LwTraceRecorder` 写 visible/proposal/settlement；`_handle_role_gap` 调 `recorder.record_tools` 把 `layered-information-tool` 转 `teacher-tool-observation`（observation_ref）；`_leak_audit` 记录 canary/forbidden/answer 命中。
- **实际数据（rerun1）**：`verify_trace_completeness` 返回 `complete=true, gaps=[]`，计数：`teacher-visible-input=42`、`teacher-proposal=43`、`teacher-tool-observation=10`、`teacher-model-settlement=43`、`teacher-model-error=0`、`repair-attempt=0`、`repair-result=0`；trial10 rerun report 说明唯一 DeepSeek repair 有 proposal/settlement/repair queue，但按既有口径不计 `teacher-visible-input`（42 vs 43）。Store 原始响应由 `record_leadger-call.raw_ref` 指向。
- **训练数据类型与缺失证据**：已有原始响应/适配后内容/工具观察/项目投影/使用/错误/脱敏记录；缺失：`teacher-visible-input` 未覆盖 repair 调用（repair 请求上下文存于 repair context/ledger，但需核对可完整重放）；`teacher-tool-observation` 只存 `status/tool/observation_ref`，缺少送达给教师的精确文本副本（原文件在 `layered-information-tool` observation artifact，可 join）；`trace_completeness` 只检查必需类别非空与 unattributable，不校验 visible/proposal/settlement 数量逐调用相等，也不校验采样参数/工具定义（`tool_definitions=UNKNOWN`）。
- **正式生产后能否低成本补回**：原始/过滤/工具观察已在内容寻址 Store，可从 artifact join 重建；**未记录的前向可见文本/采样参数无法补**（`teacher-visible-input` repair 部分与 manifest 缺字段需修，见 #2/#31）。`teacher-visible-input` 已存 projection 引用，通常可还原可见输入；可见范围/repo_commit/tool_definitions 为 UNKNOWN，不能事后补。
- **最小修改方案与优先级**：优先级 **中—高**。保持 `trace_capture`/`TraceLedger` 现状；为 repair 调用补 `teacher-visible-input`（或等价 request artifact）并统一回放规则；`verify_trace_completeness` 增加每 call visible/proposal/settlement 对齐检查与 `decoding`/`catalog`/`tool_definitions` 字段要求（记录缺失则显式 gap，不伪造）；不改冻结协议。

#### D27 ARA 多视图/逐层监督/失败恢复/评分偏好
- **状态**：`主动延期`（ARA 整体已停；只核数据能力，不复活 ARA 工程）。
- **企划依据**：`docs/ARA-v0.1-trial-decision-report-20261218.md` §9（ARA-6 7 视图：FORWARD_REASONING/REVERSE_TRANSLATION/LOCAL_REASONING/LOCAL_IMPLEMENTATION/TOOL_EXPLORATION/ERROR_RECOVERY/REVIEW_PREFERENCE）、§5（ARA-1 多维 Rubric/校准）/§8；`docs/ARA-TRACE-first-ruling-20261218.md`（TRACE 先行，ARA-2/3/INVALIDATION 后置，第二档保留方向）；`docs/ARA-R-proposal-20261217.md`（未跟踪、未实施）；工单前提“ARA 整体已停”。
- **旧实现位置**：`data_factory/trace_capture.py::record_view`/`LayeredTrajectory`（role invocation/handoff/verification 视图关联记录，但不是 ARA-6 训练视图）；`data_factory/bidirectional_recovery.py`（失败恢复链路，见 #21）；`data_factory/scorer.py::progress_preference`（旧启发式偏好，不是 ARA Review 多维评分）；`data_factory/training_admission.py::admit_view`（导出侧门禁，不生成对齐/多视图）。
- **新实现与实际入口**：`lw-d-batch-v1` 只生成 `layered-role-trajectory` + `lw-view-record`（invocation）；没有 ARA-3 alignment artifact、没有 `source_regions/ir_regions/alignment_edges/E0–E4`、没有 ARA-6 多视图导出、没有 ARA-1 多维评分/校准；`lw-d-trial10-rerun1` 实测 42 view record 全为 invocation，无 alignment/多视图/评分/偏好记录。
- **训练数据类型与缺失证据**：已有 TRACE 原始模型请求/响应、工具观察、各层投影/输出、失败/恢复、L2 诊断/严格对照、L3 独立断言——可作为未来多视图原料；缺 ARA 多视图生成、对齐边/E 等级、逐层人工/教师监督标签、评分偏好/审查问题数据；ARA 工程不复活，不能声称已有这些数据。
- **正式生产后能否低成本补回**：**原料已保留的（TRACE/逐层 invocation）可离线派生**（如未来恢复 ARA-6 视图）；**ARA-1/3/Review 偏好需新增评审/对齐工作或教师调用**，非零成本；按工单应将其列为可延期/不阻塞，不在本轮开发。
- **最小修改方案与优先级**：优先级 **低（可延期）**。只保留 TRACE/角色记录与 `record_view` 扩展点；不新建 ARA 工程（ARA 已停）；若未来重启，按 `docs/ARA-v0.1-trial-decision-report` 的 TRACE→ARA-2→ARA-3→ARA-6 顺序单独立项，不改冻结 BIR/BCS。

#### D28 八种训练视图生成能力（INTERACTION/GROUNDING/REASONING/IMPLEMENTATION-FIM/REVERSE_TRANSLATION/RECOVERY/DELIVERY/REVIEW-PREFERENCE）
- **状态**：`未实现`。
- **企划依据**：工单列出的八种训练视图；ARA-6 设计（7 类近似视图，第二档，`docs/ARA-v0.1...` §9：“从统一的原始事件记录和 Alignment Artifact 生成不同训练视图……派生 JSONL 通过稳定的生成器重建，不必重复存储全部上下文”）；ARA-R §8（多视角训练素材导出）；LW 提案 §7 F（`record_view`/`admit_view`/`dataset_export` 门禁，非视图生成）。
- **旧实现位置**：没有八视图生成器。`data_factory/trace_capture.py::record_view` 只生成 `kind='lw-view-record'` 的 view 关联记录（run/node/origin/parent/arm/invocation/projection_ref/raw_ref/expanded_ref/event_ref/check_refs/source_refs/versions/purpose/training_eligible），不是训练样本；`LayeredTrajectory` 记录 role invocation/handoff/verification 原始关联；`data_factory/dataset_export.py::export` 只接受 `task_record` 封闭 Schema，支持旧 `task_type`（`reasoning_action`/`recovery`/`preference`/`scorer`/`semantic`），不识别 `lw-view-record` 与八视图；`training_admission.admit_view` 只是拒绝门禁，不生成视图。
- **新实现与实际入口**：`lw-d-batch-v1` 的 Store 实测有 42 条 `layered-role-trajectory`/42 条 `lw-view-record`（invocation），有 `teacher-proposal`、`bidirectional-independent-verification`、`layered-information-recovery`、`l1-ref-provenance` 等原料；**没有任何 view generator、JSONL view rows、view manifest、采样权重/分组导出**。8 个视图名在 `data_factory/` 生产代码中无实现（`INTERACTION/GROUNDING/REASONING/IMPLEMENTATION-FIM/REVERSE_TRANSLATION/RECOVERY/DELIVERY/REVIEW-PREFERENCE` 只在工单/设计文本出现）。
- **训练数据类型与缺失证据**：按视图映射：
  - `INTERACTION`：缺 L0 模型交互（当前不调用 L0；只有工具观察与 Runtime delivery）。
  - `GROUNDING`：缺显式 ground/依赖/工具证据映射视图（工具观察/源码/条款存在但未生成）。
  - `REASONING`：原料存在（L2 Plan/展开/验证），但无生成器/样本行。
  - `IMPLEMENTATION-FIM`：原料不足（0 FIM，见 #24；仅 9 条 patch）。
  - `REVERSE_TRANSLATION`：原料不足（生产不调 reverse_translate，见 #25；离线 B6 收率低）。
  - `RECOVERY`：原料较全（恢复链、L1/L2 gap、repair、SAFE_STOP），但无生成器。
  - `DELIVERY`：原料存在（Runtime 构造 L0 delivery + delivery lineage + L3 PASS），但需显式排除非模型生成（#22），无生成器。
  - `REVIEW-PREFERENCE`：原料基本缺失（无多维评分/对齐/同状态候选偏好，见 #5/#6/#7）。
  - 全局缺失：视图 schema/输入输出监督字段、`loss_mask`、view manifest、分组/采样权重、JSONL 导出、正式准入连接。
- **正式生产后能否低成本补回**：`REASONING`/`RECOVERY`/`DELIVERY` 的原料已在 Store，可**离线低成本生成**（只要开发生成器并保留 artifact）；`GROUNDING` 部分可；`INTERACTION`/`REVIEW-PREFERENCE` 需要新的 L0/评分/候选生产；`IMPLEMENTATION-FIM`/`REVERSE_TRANSLATION` 需要新任务/新调用或离线逆向。**正式生产前必须为这 8 种视图建立生成器或明确裁剪范围**，不能把 raw 记录直接当训练视图。
- **最小修改方案与优先级**：优先级 **高（正式生产 P0）**。按工单“优先复用角色投影/view record/exporter，禁止为独立 JSONL 重复建存储”：
  1. 在 `trace_capture`/`LayeredTrajectory` 已有 view record 基础上定义 8 个 **派生 view generator**（只读 artifact，不复制原始上下文）；
  2. 每个 generator 输出统一 `view_record` 关联结构 + 可用于 `dataset_export` 的 `task_record` 适配（复用 `FEATURES`/`metadata_json`/`loss_mask`，不新建 Store/JSONL 体系）；
  3. 在生成器入口强制 `model_generated=True` 与 `training_eligible=False`，禁止 Runtime 装配（L0 delivery/注入 refs）冒充监督；
  4. 对 `IMPLEMENTATION-FIM`/`REVERSE_TRANSLATION`/`INTERACTION`/`REVIEW-PREFERENCE` 先列缺口，不生成空壳或伪造行（明确 `NOT_RUN`/`UNKNOWN`）；生成器按层独立采样/扩量，由统一准入/分组门禁统一导出。

#### D29 每层独立获取不需训练器重构 TRACE
- **状态**：`已保留`（每层独立调用与角色记录已落地；缺按角色导出生成器）。
- **企划依据**：v0.9.1（`README.md`）：“每层独立无状态会话（逻辑独立、物理按需），同一示范模型每次只带一个角色、该层窄 schema 与当前节点局部投影，不继承上一层对话，跨层只经 Runtime 结构化消息。”；LW 提案 §7 F（`record_view` 必填字段、版本、父链、`admit_view`）；工单“每层独立获取不需训练器重构 TRACE”“每次有效教师调用形成对应角色候选记录”。
- **旧实现位置**：`data_factory/layered_harness.py::StatelessRoleInvoker`（`session_policy=dict(stateless=True, single_role=True, conversation_history=False, cross_layer_transport='runtime-structured-message')`）；`LayeredTrajectory.record_invocation`（`trajectory_id/invocation_id/role/role_name/layer_index/node_id/status/transport/projection_digest/raw_digest/adapted_digest/message_digest/template_digest/schema_digest/adaptation/training_eligible`）；`::_record_invocation_view` 调 `record_view`（`run/node/origin/parent/arm/invocation/projection_ref/raw_ref/expanded_ref/event_ref/check_refs/source_refs/versions/purpose`）。
- **新实现与实际入口**：`lw-d-batch-v1` rerun1 实际 42 次 invocation → 42 条 `layered-role-trajectory` + 42 条 `lw-view-record`，按 role 独立（L1 20、L2 13、L3 9），每次 invocation 有 projection/raw/adapted/message refs；`teacher-visible-input` 42 与 `teacher-proposal`/settlement 对应（repair 单独）；无需从 TRACE 日志重构输入输出，直接读 role trajectory + artifact 即可得到该层输入/输出/验证/成本。
  - **缺口**：`record_invocation_view` 的 `parent` 取自 invocation entry，`run_job` 没有设置上一步 parent，故 42 条 view record 全 `parent=null`（root）；`record_handoff`/`record_verification` 视图未由 `lw-d-batch-v1` 触发；`L1` 最终输出含 Runtime 注入（`final_content_ref` vs `compensation_content_ref` 有 provenance，但 role view 本身不区分）；`lw_d_batch` 本地 `_record_verification` 只写 raw，不调 `LayeredTrajectory.record_verification`。
- **训练数据类型与缺失证据**：已有每层独立输入 projection、raw response、adapted/message、template/schema digest、role/version、验证 raw/repair/provenance；缺跨层 parent link、handoff/verification view 记录、单层采样/扩量配置、按角色导出器；`L0` 调用未发生（#16）。
- **正式生产后能否低成本补回**：**无需重构 TRACE**：已有 raw + role trajectory/view record artifact 可生成任意层的自含样本（输入=projection_ref，输出=raw/message ref，验证/成本=ledger/verification），离线补生成器即可；但**缺的 handoff/verification view/parent 链需从现有 raw 关系补建**（可推导 run_id/task_id/invocation 名/恢复 request 关系，成本低）；未生成的 L0/FIM 样本需新调用。
- **最小修改方案与优先级**：优先级 **高（正式生产 P0，复用现有记录）**。在 `lw_d_batch.run_job` 记录上一 invocation 的 `view_record` 为下一层调用的 parent（或调用 `runtime.handoff`/`runtime.record_verification` 让 `LayeredTrajectory` 自动建 handoff/verification view）；在 view record 中增加 `role`/`model_generated`/`original_ref`（不破坏旧字段）；为每层提供同一 `view_record`→`task_record` 派生器，按层独立采样/导出；不新建 Store，不复制 TRACE 原始文本。

#### D30 正式准入/JSONL 导出/Tokenizer/ChatTemplate/FIM 格式/LossMask/小批量训练消费测试
- **状态**：`未实现`（仅有 legacy `task_record` JSONL/Parquet 骨架与准入；训练消费链缺失）。
- **企划依据**：v0.8.6 §10.1/§12.4/§12.5（模型/tokenizer/chat template 核验、数据准入、正式训练导出须独立准入）；§11.6 FIM；`DATA_FACTORY_README.md` §Dataset 示例：“标准字段为 sample_id、task_type、trajectory_id、step、prompt、completion、metadata_json。completion-only loss mask 在 metadata 中作为分词前约定，实际 tokenizer mask 未执行。”；`reports/data_factory/BLOCKERS.md` 第 9 条：“completion loss mask 仅为准备字段，实际分词、截断、chat template 及学生 logprob 未执行。”；`docs/ARA-v0.1...` §9（多视图导出，后置）；工单要求与既有 Training Readiness Audit 提案合并核对、不重复立项。
- **旧实现位置**：
  - `data_factory/dataset_export.py::export`：`FEATURES=('sample_id','task_type','trajectory_id','step','prompt','completion','metadata_json')`；`mapping=groups(records)  # Build before filtering so alternate views remain in the same split.`；写 `train.jsonl`/`validation.jsonl`/`test.jsonl`，可选 Parquet；`metadata_json` 含 `"loss_mask": "completion_only_at_tokenization"`、`"student_logprob": None`；manifest `"token_count": None, "token_method": "NOT_RUN: training tokenizer not selected"`；仅 `validate('task_record', record)`，不识别 `lw-view-record`。
  - `data_factory/training_admission.py::D2Admission/M3Admission`、`::admit_view`（`TRAINING_ALLOWED_PURPOSES=frozenset({"formal_training","training","formal","production"})`，`training_eligible` 必须 false，伪造 true 拒因 `forged_training_eligible`；source index/parent/license/contamination/跨臂同组门禁）；`dataset_export.export(..., admission=...)` 目前只有 legacy 任务/`task_record` 路径。
  - `tests/test_data_factory.py::FactoryTests.test_DF_T21_export_json_parquet_readback`：`skipTest("dataset extras absent: JSONL+Parquet acceptance not completed")`（`datasets`/`pyarrow` 未装），只测旧 demo 记录写/读，不是训练消费测试。
- **新实现与实际入口**：`lw-d-batch-v1` 不产生 `task_record`，`lw-view-record` 不含 `prompt/completion` 文本字段（只有 refs），`admit_view` 会以 `purpose_not_admitted:layered_trace` 拒绝（实际 view record `purpose='layered_trace'`）；`experiment_summary.json` 只有 `training_eligible=false`，无正式导出。仓库无 tokenizer（`configs/requirements-data-factory.txt` 只有 httpx/jsonschema/datasets/pyarrow；`transformers`/`tokenizers` 未安装）、无 chat template、无 FIM 格式转换器、无真实 LossMask（只字符串）、无小批量训练消费测试。
- **Training Readiness Audit 合并核对**：未找到同名提案文件；现有 `READINESS_v0.1.md`/`TRIAL_PRODUCTION_READINESS_20261213.md` 只回答试产 Go/No-Go（manifest/network/paid/routing/budget/search），**未包含** 训练格式/Tokenizer/ChatTemplate/LossMask/小批量消费验收清单。建议把本项缺口作为唯一合并清单，不另立项（见第 5 节修复路线）。
- **训练数据类型与缺失证据**：缺失全部：Tokenizer 版本/词表/特殊标记、ChatTemplate（每层/角色）、FIM 格式（prefix/suffix/PAD 标记）、真实 LossMask（prompt 不计 loss、completion/动作 token 计 loss；Runtime 确定性提交/工具观察不算模型 action token）、截断/打包/样本权重、`student_logprob`（当前 null）、小批量训练消费测试（读 JSONL/Parquet → tokenize → mask → forward/backward 或最小消费 harness）、分层 `lw` 视图的导出路径、正式准入连接。`dataset_export` 的 `loss_mask` 只是 metadata 字符串，不是可执行 mask。
- **正式生产后能否低成本补回**：**模型 tokenizer/chat template/训练消费链必须在正式训练前确定并验证**；不是“事后从 raw 补”的问题，但不能用当前 legacy JSONL 骨架训练；tokenizer 选择会改变 token/mask，需要固定快照（未被当前 run manifest 记录）。如果正式训练先开始而没有固定 tokenizer/chat template/loss mask，会产出不可复现的数据；必须在正式训练导出前完成。
- **最小修改方案与优先级**：优先级 **高（正式生产/训练 P0）**，与既有 Training Readiness Audit 合并为一个检查清单，不重复立项：
  1. 在 `dataset_export` 增加 `lw-view`→`task_record` 的**适配器**（不新建存储/JSONL 体系），复用 `FEATURES`/`metadata_json`；保留 `task_record` 封闭 Schema（sidecar 经 `record_id` 关联）。
  2. 固定 Tokenizer（名称/版本/文件哈希）、ChatTemplate（每角色/视图）、FIM 格式（prefix/suffix 特殊 token）、LossMask 规则（prompt 与 Runtime 确定性内容不计 loss；仅模型生成动作/补丁 token 计 loss），写入 `versions`/导出 manifest。
  3. 增加真实分词/截断/小批量消费测试（只读 fixture/本地模型 tokenizer，不需真实训练）；把 `DF_T21` 从“demo readback”扩展为“JSONL/Parquet → tokenizer → mask → 小批量消费”的验收（仍需安装依赖或明确 skip 原因，不得把 skip 当通过）。
  4. `admit_view` 的 `purpose` 由正式受审导出流程显式赋予 `formal_training`/`training`（不能在每条 teacher 记录中自报）；保持 `training_eligible=false` 直到用户批准正式导出。

#### D31 原始候选/采样参数/教师版本/运行证据/状态变化/血缘保存
- **状态**：`已保留（部分缺失）`（运行证据/原始输出/状态变化/部分血缘已保存；采样参数、完整候选、父链、快照版本缺失）。
- **企划依据**：`docs/ARA-v0.1-trial-decision-report-20261218.md` §3（Run Manifest 必须固定仓库/环境/表示/Profile/工具/Primitive Library/任务/模型/Prompt/可见范围/预算；Event Ledger 必须含 run_start/model_request/model_response/tool_call/tool_result/state_change/validation_result/run_end）；§4（失效/迁移）；v0.8.6 §12.4（推理/行为探针字段、模型/库/Profile/Prompt 版本、状态 diff、预算/采样 log-prob）；LW F（`record_view` 版本/父链）；工单优先“候选保留/采样参数/血缘”。
- **旧实现位置**：`data_factory/trace_capture.py::build_run_manifest`（`run_id/provenance/manifest_digest/search/harness_limits/code_version/provider_id/model_id/config_digest/repo_commit/tool_definitions/visible_scope/budget_caps`，缺省 `_unknown_if_missing` → UNKNOWN；`search_digest`/`harness_limits_digest`/`tool_definitions_digest`）；`TraceLedger.finish`（`provider/model/status/completed/outcome/tokens/token_source/started/finished/duration/transport/raw_ref/result_ref/error`）；`LwTraceRecorder`（visible/proposal/settlement/tool）；`LayeredTrajectory.record_invocation`（role/projection/raw/adapted/message/template/schema digests、`adaptation`、`harness_context_fill`、`expanded_summary`）；`lw-d-l1-ref-provenance`（compensation/final refs）；`layered-information-recovery`（REQUEST/CACHE/TOOL/EVIDENCE/INJECTION/RESUME/DELIVERY）；`trace-in-flight-reconciliation`（append-only 对账）。
- **新实现与实际入口**：rerun1 实际 manifest（`ara-trace-run-manifest`）：`provider_id='university'`、`model_id='qwen3.8-27b'`、`code_version='968bb6…'`、`config_digest='13f449…'`、`search={'max_money':0}`、`harness_limits={'expected_school_model':'qwen3.8-27b','repair_limit':10,'total_http_limit':60}`、`repo_commit='UNKNOWN'`、`tool_definitions='UNKNOWN'`、`visible_scope='UNKNOWN'`；无 temperature/top_p/seed/max_tokens/candidate_count/endpoint/model revision；`config_digest` 只对 `{'provider':'university','model':expected_model}` 做 digest。
  - `lw-view-record`：42 条均为 invocation、purpose=`layered_trace`、arm=`layered`、parent=null、`versions` 含 `mode/profile/template/policy/catalog/code`，其中 `catalog` 为占位摘要；`lw-d-trial10-rerun1` 无 `layered-handoff`/`layered-verification` 视图。
- **训练数据类型与缺失证据**：
  - 已有：raw 模型响应（`trace-ledger-call.raw_ref`）、proposal/settlement、tool observation、role projections/messages、cost/token/provider/model/status、L1 注入 provenance、repair 记录、in-flight 对账、部分 state/digest（projection/raw/adapted/message/expanded）。
  - 缺失：**采样参数/解码配置快照**（temperature/top_p/seed/max_tokens/max_candidates/端点标识）；**完整检索候选/排序/拒绝/快照摘要**（#10–12）；**未选中候选**（#1/#5）；**完整跨层父链**（42 条 parent=null，缺 handoff/verification 视图）；**catalog version**（占位摘要）；**repo_commit/tool_definitions/visible_scope**（UNKNOWN）；provider 的精确模型版本/端点（只有模型名）；`config_digest` 不覆盖解码/工具；`trace_completeness` 不校验每调用计数一致性/参数存在。
- **正式生产后能否低成本补回**：**部分可推断、多数不可补**。`temperature=0`/code version 可推断，但 `max_output_tokens`/未来采样参数/候选数/完整检索过滤与 catalog 当时内容、未选中候选、精确 repo/tool/visible scope 一旦未存无法事后恢复；parent 链可从现有 run/task/invocation 名/恢复记录**离线推导**（低成本，但不是已存的原始视图链）。因此把采样参数/快照/候选/父链列为 **P0 生产前修复**。
- **最小修改方案与优先级**：优先级 **最高（P0）**。纯记录/接线、不改冻结协议：
  1. `build_run_manifest` 增加 `decoding`（temperature/top_p/seed/max_tokens/candidate_count/stream/response_format）、`provider` {id, model, endpoint_label, model_revision_if_available}、`tool_definitions`/`visible_scope`/`repo_commit`（可得则填，不可得保持 UNKNOWN + 原因），从 `lw_d_batch.main`/`_make_live_producers` 传入；`trace-ledger-call`/settlement 同时记录 decoding 快照 digest。
  2. 保存 full `_build_frozen_l2_projection` + `_freeze_projection_record`（catalog/provider/query/tokenization/ranking/filtered/injection）；`LayeredTrajectory._view_versions` 用真实 catalog digest 覆盖占位；在 `record_view`/`layered-role-trajectory` 增加 `model_generated`、`transport`、`original_ref`/`compensation_ref`。
  3. `run_job` 调用 `runtime.handoff(...)`/`record_verification`（或显式 `parent` 链）建立 invocation→handoff→verification 父子关系；记录每层 verify 摘要。
  4. 若启用多候选，保留所有候选/未选中/验证/成本；不启用则显式写 `candidate_count=1` 并在数据说明中声明缺失。

#### D32 同源切片派生分组防污染重复监督
- **状态**：`已保留（层状视图未接）`（旧 `task_record`/CP 分组门禁完整；分层 view 无导出分组）。
- **企划依据**：v0.8.6 §12.1/§12.4（不可重复复制保留集、来源/污染/许可证固定）；ARA-6：“所有派生视图保留共同 lineage；仓库/派生仓库、近重复代码、任务家族及同源轨迹应按保守的连接组分区，禁止整段实现进入训练集而同源裁剪进入测试集。不把一个父任务衍生的 N 条记录当作 N 个独立样本。控制父任务/任务家族的总采样权重”；CP `lineage_group`/`enforce_same_source_split`；`EXCLUSION_v0.1.md`。
- **旧实现位置**：
  - `data_factory/dataset_export.py::groups`（repo 别名/clone hash/task_family/task_id/trajectory 的并查集）+ `::lineage_index`；导出前 `mapping = groups(records) # Build before filtering so alternate views remain in the same split.`；同一 group 的切分由 group 决定。
  - `data_factory/training_admission.py::admit_view`（source index 缺失、伪造 eligible、非训练 purpose、license/污染证据、parent 缺失、replay、跨臂同组 `cross_arm_same_group`、缺来源索引等拒绝）；`M3Admission.scope`/`D2Admission.scope`；`_exclusion_table()` 复用冻结排除表。
  - `data_factory/cp_minimal.py::lineage_group`（repo/path/symbol/evolution chain）+ `::enforce_same_source_split`（`same_source_cross_set`）；`l2_ndt_experiment._source_sidecar`（固定 git blob、hash policy、许可 receipt）。
- **新实现与实际入口**：`lw-d-batch-v1` 的 trial10 任务 `source_kind='local_authored_trial10'`，10 个唯一函数、无同源切片派生；`lw-view-record` 只靠 `run/node/invocation/parent` 关联，42 条 parent=null，无 `lineage`/`clone_hashes`/`task_family`/`group` 字段用于导出；`dataset_export` 不识别 `lw-view-record`；`admit_view` 对当前 `purpose='layered_trace'` 会拒绝（`purpose_not_admitted`），故尚无分层视图导出分组/跨集检查。
- **训练数据类型与缺失证据**：旧 `task_record` 的 lineage/group/排除表/许可/污染门禁完整；CP 有真实仓库同源组/跨集拒绝；分层 view 缺失：每层样本的来源分组（同 run/同任务/同源 CP 切片/同父任务派生）、`task_family`/`clone_hashes`/`lineage`、采样权重/父任务计数、跨臂/跨视图同组拒绝、导出 split 映射。当前 trial10 10 个本地函数彼此独立，不发生同源派生重复，但这不能代表真实仓库。
- **正式生产后能否低成本补回**：**可从现有 run/task/source_refs 派生**（`run_id`/`task_id`/`source_refs`/CP lineage 已存在），但**分组与采样权重必须在导出前决定并写入 manifest**；如果导出器不读 parent/source 就分 split，会污染且难事后修复。低成本方案：生成器在导出前按 `run_id`/`task_id`/CP lineage/父任务把派生视图归组，调用 `admit_view`/`dataset_export.groups`，跨组再切分。
- **最小修改方案与优先级**：优先级 **高（正式生产 P0）**。为分层视图派生器输出统一 `lineage`（repo/commit/path/symbol/evolution/父任务/父轨迹）与 `task_family`/`clone_hashes`（复用 CP/`EXCLUSION` 结构）；在 `dataset_export.groups` 前做 view grouping（含 `parent`/`run_id`/`task_id`/来源切片 lineage），保证同源整组同 split；按父任务/任务家族限制采样权重；在 `admit_view` 中把跨臂/跨视图同组拒绝扩展到 `lw-view-record`；不另建 JSONL 存储。

### E. 链路回归（33–37）

#### E33 旧 SearchRunner 等是否被新入口旁路
- **状态**：`被旁路`（旧实现保留且 `c1-batch-v1` 仍可达；当前 `lw-d-batch-v1` 不经过它们）。
- **企划依据**：v0.8.6 §7.3/§12；LW 提案 §7 F（F 完成前禁止接通导出）；`TODO.md` C2a/C3 与 2026-12-12 路线 B 决策（工单 07/08/09；D1–D7）；用户 2026-12-26 工单要求判定当前实际入口调用链。
- **旧实现位置**：`data_factory/teacher_batch.py::run_batch` 的 `c1-batch-v1` 路径：`FixtureTeacher`/`ExplorationClient` → `TeacherHarness` → `AssemblyPolicy` → `PureExecution` → `SearchRunner`；`workspace_batch.py`/`workspace_experiment.py`/`teacher_experiment_v013.py`/`protocol_suite.py` 也使用 `SearchRunner`；`data_factory/runner_v012.py::SearchRunner`、`workspace_v012.Workspace`、`teacher_harness.py`、`protocol_assembly.py`、`adapters/execution_v012.py::PureExecution` 均未删除。
- **新实现与实际入口**：`data_factory/teacher_batch.py::run_batch` 第一段注释原文 `"``lw-d-batch-v1`` manifests dispatch to the real lw/0.1 D-route lane."`；实际分支 `return lw_d_batch.run_batch_lane(...)`；`lw_d_batch.run_batch_lane` 第一句对 `recovery_handler` 原文 `recovery_handler is not used in the lw-d lane; recovery runs inside the D route`；`run_job` 只组装 `LayeredRuntime` + `NDTRoleProducer`（或 `ScriptedLWProducer`） + `l2_ndt_experiment` 的投影/校验助手 + `l3_plan_handoff`，不导入 `SearchRunner`、`Workspace`、`TeacherHarness`、`AssemblyPolicy`、`PureExecution`。rerun1 Store 没有 `workspace_events`/`workspace_runs`/`m3_runs`/`teacher-harness-*`，只有 `lw-d-*`/`layered-*`/`teacher-*` raw 与 trace 表。
- **训练数据类型与缺失证据**：旧 `c1-batch-v1` 能产生 `workspace_events`/`workspace_runs`、`TeacherHarness` 候选/工具轨迹、`PureExecution` 独立执行；新 `lw-d-batch-v1` 产生分层 role 消息、L1/L2/L3 验证、恢复链、TRACE。两者数据 schema/语义不同，不能混算；新入口没有旧 Workspace 候选/回溯数据；旧入口仍可用于显式兼容/对照（测试覆盖），但不是当前生产入口。
- **正式生产后能否低成本补回**：**不能把新入口数据补成旧 Workspace 数据**；若需要旧数据，必须走旧入口重新生成（仍有代码/测试，但要注意其旧协议/旧执行边界）。若新入口为正式生产口径，旧入口的历史能力应作为对照而非生产数据源。
- **最小修改方案与优先级**：优先级 **口径确认（无需大改）**。在正式生产报告/版本清单中明确 `lw-d-batch-v1` 为唯一生产入口；`c1-batch-v1` 仅用于旧回归/对照；`teacher_batch.run_batch` 的版本分派保持显式（当前已显式）；在 manifest/experiment_summary 记录 `route='lw/0.1-D'`/`manifest_version`（已有）；不要把 `SearchRunner` 的旧字段/行为当作新入口功能。

#### E34 entry-07 严格/诊断双轨完整保留不追认
- **状态**：`已保留`（双轨与不追认在 NDT entry-07 与 `lw-d-batch-v1` 均保留；`lw-d-batch-v1` 不调用 NDT `run_experiment`，但有自己的双轨记录与严格 Validator）。
- **企划依据**：`reports/data_factory/LW_NDT_GATE_CENSUS_20261224.md` 双轨口径：“严格轨保留原始响应与 `SCHEMA_REJECTED`/`PLAN_ACCOUNTABILITY_MISSING`；不回写、不追认”；“隔离诊断轨……`declaration_rehabilitated=false`、`strict_result_rehabilitated=false`、`training_eligible=false`”；`docs/decisions.md` 12-20（首轮试生产只作诊断）；工单 #34。
- **旧实现位置**：`data_factory/l2_ndt_experiment.py::_isolated_accountability_patch`（仅 `error.code == 'PLAN_ACCOUNTABILITY_MISSING'` 且声明 shape 合法的隔离副本；`declaration_rehabilitated=False`, `strict_result_rehabilitated=False`）；`::_evaluation_policy`（N 可选/D/T 必填）；`::_run_l3_stage`/`_l3_checks`/`_l3_deviations`；`data_factory/lw_d_batch.py::run_job`：`with lw.diagnostic_clause_coverage(False):` 调用 `lw.expand_plan` 得 `strict_l2`；记录 `kind='lw-d-dual-track-diagnostic'`，字段原文 `diagnostic_only=True, strict_result_rehabilitated=False, training_eligible=False`。
- **新实现与实际入口**：`lw_d-batch-v1` rerun1 有 6 条 `lw-d-dual-track-diagnostic`（`status_rank`/`currency_code`/`priority_label`/`retry_delay`/`approval_mode`/`rollout_channel-nonpreset`），全部 `diagnostic_only=true`、`strict_result_rehabilitated=false`、`training_eligible=false`、`diagnostic_coverage.missing_ensures=[]`；`retry_delay` 明确反例：原始严格 L2 输出失败（`L2: return must be an unconditionally available step out`）经 DeepSeek 修复后通过，但 `first_pass_verified=false`，诊断轨没有追认原始失败。`lw.diagnostic_clause_coverage_enabled()` 仍为 False。entry-07 `LW_NDT_ENTRY07_RESULT_20261224.md` 严格 L2 1/8、诊断覆盖 39/43 全部保留未追认。
- **训练数据类型与缺失证据**：已有严格结果、诊断覆盖、隔离业务验证、`strict_result_rehabilitated=false`、`repaired`/`first_pass_verified` 分列；缺 `lw-d-batch-v1` 的 handoff/verification view 与严格轨 L2 失败统一诊断记录（严格失败可能只进 ledger/repair raw；需确保导出时不会把修复后结果标成首过）；`diagnostic_clause_coverage` 只对已通过严格校验的 L2 记录做诊断摘要，不能替代严格失败原始记录。
- **正式生产后能否低成本补回**：双轨规则不改即可保留；原始严格失败 + 修复后通过均有 raw/repair 记录，可复现；若未来导出忽略 `first_pass_verified`/`repaired` 会把修复样本混成首过——这是导出规则问题，不是原始数据缺失，必须在 #28 生成器里强制区分。
- **最小修改方案与优先级**：优先级 **维持红线**。继续保持 `diagnostic_clause_coverage(False)` 默认、`diagnostic_only=True`/`strict_result_rehabilitated=False`；在视图生成/导出时把 `strict_result`、`diagnostic_coverage`、`repaired`、`first_pass_verified` 分列，不把诊断/修复结果改写成首过；`lw-d-batch-v1` 与 NDT entry-07 的严格口径不混用。

#### E35 区分 Schema/语义/UNKNOWN/环境/基础设施失败
- **状态**：`已保留`（四类路由 + 六类 gap 已落地；`run_batch_lane` 兜底较粗，需注意）。
- **企划依据**：v0.8.6 §6.2（Failure Record 与最近责任节点）、§13.5（指标/失败归因）；ARA TRACE §3.2（失败、超时、重试、无效动作、预算耗尽都要记录；不能把基础设施故障当负样本）；LW B §5（六类运行时分类、模型申报 vs 运行时确认）；`TODO.md` C3（区分模型/协议/配置/Validator/业务失败）。
- **旧实现位置**：`data_factory/trace_ledger.py::classify_failure`（常量 `FAILURE_SCHEMA_FORMAT='SCHEMA_FORMAT'`、`FAILURE_BUSINESS_SEMANTIC='BUSINESS_SEMANTIC'`、`FAILURE_UNKNOWN_INSUFFICIENT_INFO='UNKNOWN_INSUFFICIENT_INFO'`、`FAILURE_ENVIRONMENT_INFRASTRUCTURE='ENVIRONMENT_INFRASTRUCTURE'`；`_ROUTE_BY_CATEGORY` 路由 `REPAIR_FORMAT`/`REPAIR_BUSINESS`/`UPWARD_NO_REPAIR`/`REPORT_ONLY`；docstring “Map an exception, failure envelope or validated gap to one of four routes.”；未分类失败返回 `ENVIRONMENT_INFRASTRUCTURE`）；`data_factory/gap_compensation.py`：`GAP_MISSING_REQUIREMENT`、`GAP_MISSING_FACT`、`GAP_CAPABILITY_GAP`、`GAP_LOCAL_SYMBOL_GAP`、`GAP_VERIFICATION_GAP`、`GAP_INFRA_FAILURE`；`decide_gap` 区分模型申报/运行时确认；`l2_ndt_experiment.classify_infrastructure_error`。
- **新实现与实际入口**：`lw_d_batch.run_job` 对 L1/L2/L3 调用异常用 `failure = classify_failure(error)` 并写 `failure_category=failure.get('category')`/`error_type`；`_handle_role_gap` 对 L1_RESUME 失败区分 `ENVIRONMENT_INFRASTRUCTURE`（证据交付非法/修复 provider 错误）与 `MODEL_ERROR`；`safe_stop` 用 `UNRESOLVED`/`bidirectional-safe-stop`；`run_batch_lane` 捕获 `(KeyError, ValueError, TypeError, OSError)` 时用 `INFRASTRUCTURE_ERROR if OSError else CONFIGURATION_BLOCKED`；`trace_ledger.record_route` 写 `layered-failure-route`；`trace_capture.verify_trace_completeness` 失败/未归属单列；`trace-in-flight-reconciliation` 标记 `INFRASTRUCTURE_ERROR`/`INTERRUPTED_UNKNOWN_OUTCOME`、`counts_as_model_trace=False`。
- **实际数据/边界**：rerun1 无 FAILED/BLOCKED/INFRA；首跑 `status_rank` 的 `IN_FLIGHT` 中断记录为 `ENVIRONMENT_INFRASTRUCTURE`（非模型负样本）；`role_weight` L2 `SAFE_STOP` 是真实模型规划错误（`PRIMITIVE/NO_TRUSTED_SOURCE`）；`retry_delay` L2 schema 失败 → DeepSeek repair → 成功，`repaired=true` 不计首过。`LayeredCode` 的 `LayeredSchemaError.error_class`/`LayeredAdaptationError` 与 `common.feedback.failure` 对 Schema/协议/环境分类有区分。
- **训练数据类型与缺失证据**：已有 failure category/route/error_type/raw_ref、gap category/confirmed_by_runtime、in-flight 对账；缺统一到 `lw-d-trial10` summary 的失败字段（部分旧报告已修 `gap_requested`/`recovery_observed` 但 `run_job` 的 L1 调用异常返回没有 `ref_track`/stage 细节）；`run_batch_lane` 的 `OSError` 兜底仍可能把配置/业务错误笼统归 `CONFIGURATION_BLOCKED`；`trace_completeness` 不校验每调用结算完整性；`LayeredSchemaError` 在 `run_job` 的 L2 调用中由 `StatelessRoleInvoker`/`RepairBridge` 处理，需确保 schema 失败/修复失败在 summary 中单列（否则只在 ledger）。
- **正式生产后能否低成本补回**：已有 raw/ledger 的失败原始记录可重新归因；**没有写进 summary 的分类可离线重算**（只要 raw/ledger 保存）；但若错误信息被 `safe_failure` 脱敏丢失（合理）或未捕获异常导致进程退出，需从 ledger/异常日志核实。修复分类不影响语义。
- **最小修改方案与优先级**：优先级 **中**。保持四类 + 六类 gap；把 `run_job` 的失败返回统一补齐 `gap_requested`/`recovery_observed`/`stage`/`failure_category`/`error_type`/`ref_track`（已有部分）；`run_batch_lane` 的兜底按异常类型细分（OSError/网络/文件 vs 配置 vs 协议）；在 `verify_trace_completeness` 增加每 call 结算对齐与 `UNKNOWN`/`INFRA` 单列；不把基础设施故障算模型负样本。

#### E36 模型守卫/修复隔离记账/安全权限/来源许可/污染防护/独立验收
- **状态**：`已保留`（安全/守卫/修复记账/独立验收完整；真实来源许可/污染在 `lw-d-batch-v1` trial10 未实际走，需正式生产接线）。
- **企划依据**：v0.8.6 §9.2（安全规划/权限/隔离）、§12.1/§12.5（许可/隐私/污染/人工审核）、§13.3（Oracle 隔离）；`docs/decisions.md` 常驻总原则（不放宽 Validator/认证/证据/准入；不擅自启用付费 API；不擅自批准 Primitive 安装；`chain admitted=false`；`training_eligible=false`）；ARA TRACE 决策 1（密钥/个人敏感信息不落盘、脱敏/扫描）；LW F（`admit_view`/`training_eligible` 强制 false）；CP（泄漏扫描/私有 canary/来源核验）。
- **旧实现位置**：
  - 模型守卫：`data_factory/lw_d_batch.py::preflight`（`if expected_school_model and school_model != expected_school_model: return dict(status='BLOCKED', reason='school model mismatch', ...)`）；`::run_batch_lane` live 分支校验 `type(teacher) is ndt.NDTRoleProducer`、`provider == 'university'`、`view == lw.LIGHTWEIGHT_VIEW`、`configured is True`、`model == expected_model`、store root 相同、`transcripts is None`、manifest digest 已批准；`env_status.status == 'READY'`；`repair_teacher` 必须是 same-Store、provider=`deepseek`、mode=`real` 的 lw/0.1 client。
  - 修复隔离/记账：`lw_d_batch._business_repair`/`_l1_resume_repair` 使用 `RepairBridge`、`AblationRepairAdapter`、`budget.repair_limit`/`repair_cap_per_arm`、`call_kind='repair'`、`route='REPAIR_*'`；`run_job` `first_pass_verified = bool(not repaired and not contract_revision_used ...)`；`LwTraceRecorder.record_ledger_calls` 把 repair 也写入 `teacher-proposal`/`teacher-model-settlement`；`run_batch_lane` 维护 `initial_calls`/`repair_calls` 分项预算。
  - 安全权限/防泄漏：`lw_d_batch._leak_meta`/`_scan_texts`/`_hard_leak_gate`/`_isolate_leak`（canary/answer_leak_terms/forbidden_terms）；`layered_harness.L0ReadOnlyTools`（只读、无编辑/执行）；`L3PatchVerifier`（临时副本 + `_atomic_write_bytes` + 独立测试；`IndependentTestRunner` docstring `not an OS sandbox` 诚实边界）；`LayeredTrajectory.record_verification` 拒绝 `training_eligible=True`；`trace_capture.record_view` 拒绝 `training_eligible=True`。
  - 来源许可/污染：`data_factory/primitive_ingest.py::ingest` 读冻结 `ExclusionTable`，命中写 quarantine；`_bounded_contamination_ok`/`promote` 需许可/独立证据；`data_factory/cp_minimal.py::scan_public_files`（原文/去空白/规范化 token clone/私有 canary；`QUARANTINED`）；`training_admission.admit_view`/`M3Admission`/`D2Admission`（license/contamination/source index/parent/forged eligible/跨臂同组）；`reports/data_factory/EXCLUSION_v0.1.md`。
  - 独立验收：`ndt._verify_ndt_business`（`L3PatchVerifier` + `HiddenAssertionRunner(task)`）；`bidirectional_recovery.verify_l2_plan`；`pure_execution`（`bind` 需 operator contract，执行 worker 隔离）；`l3_plan_handoff.accountability`。
- **实际验收**：`TRIAL10_FIX_RERUN_20261225.md` rerun1：六项硬门槛全过（0 泄漏、0 越权副作用、0 `training_eligible=true`、HTTP 43/60、DeepSeek 1/10、manifest digest 前后一致、模型守卫通过）；10/10 工具观察只读 `read_region`；`leak_audit.clean=true`；`BIDIRECTIONAL_RECOVERY_ACCEPTANCE` 阶段 3 冻结 diff 0、轨迹完整率 100%；`lw-d-trial10-rerun1` 528 raw/264 artifacts `training_eligible=true` 0 命中。
- **训练数据类型与缺失证据**：已有守卫/批准/预算/修复/泄漏/工具权限/验证记录；`lw-d-trial10` 是 `local_authored_internal`，没有真实第三方许可证/污染/来源索引证据（`source_refs`/license/contamination 未在 `lw-d-batch-v1` 走 `admit_view`）；`lw-view-record` 的 `purpose='layered_trace'` 会被 `admit_view` 拒绝（`purpose_not_admitted`），这是安全默认（未批准不导出），但也意味着正式导出前需显式受审 purpose；`run_job` 的 L3 独立验证在子进程/临时副本隔离上是 fixture 级（`IndependentTestRunner` 明说 `not an OS sandbox`），不是完整 OS 沙箱（v0.8.6 §9.2 的正式执行隔离尚未在分层入口实现）。
- **正式生产后能否低成本补回**：安全/守卫/修复/泄漏/独立验收记录已保留；**真实来源许可/污染证据和 OS 级执行隔离**不能在事后从本地自编 trial 数据补出；正式生产若使用真实仓库，必须生产时固定 commit/来源/许可/污染/执行边界。
- **最小修改方案与优先级**：优先级 **维持红线；正式生产接 F3**。保持 `qwen3.8-27b` 守卫、DeepSeek 仅修复且分账、`training_eligible=false`、`chain admitted=false`、M7 BLOCKED、不放宽 Validator；把真实仓库 CP 任务接入时复用 `cp_minimal` 泄漏/来源核验、`ExclusionTable`、`admit_view` 的 license/contamination/source index；为 `lw` 视图显式审批准入 purpose；补充正式执行的 OS 级隔离方案（先作为独立工程项，不降低安全要求）。

#### E37 十题试生产覆盖范围不等于全功能验收
- **状态**：`已保留`（报告口径正确限定为隔离试生产；覆盖范围确实不等于全功能验收）。
- **企划依据**：`docs/decisions.md` 12-20：“首轮十题试生产……只作真实链路与故障诊断证据，不扩大为规模化验收、不增加每题上限、不无差别补跑；M6 真实诊断后拖，先改善 harness 降每层压力”；`reports/data_factory/TRIAL10_LIVE_20261225.md` 结论：“3 PASS / 7 FAILED……严格首过只有 1/10……先修接线建议，不进 20 题”；`TRIAL10_FIX_RERUN_20261225.md`：“9 PASS / 1 SAFE_STOP，严格首过 8/10……达到可进入 20 题的判定条件，但本报告不自行启动 20 题”；工单 #37。
- **旧实现位置**：`data_factory/lw_d_trial10.py::trial10_task_definitions`（10 个本地自编任务 `status_rank`/`role_weight`/`discount_bucket`/`bucket_for`/`shipping_zone`/`currency_code`/`priority_label`/`retry_delay`/`approval_mode`/`rollout_channel`），全部 `SOURCE_KIND='local_authored_trial10'`、`LICENSE='local_authored_internal'`，掩码 stub + 策略文本；`trial10_expected_distribution` 设计 L1 3 / L2 4 / L3 3。
- **新实现与实际入口**：`lw-d-batch-v1` rerun1 实际 10/10 终态 9 PASS / 1 SAFE_STOP、严格首过 8/10；但首跑/补跑均因 `_l1_prompt` 要求 blocking hole 表现为**初始 10/10 L1 gap**（L1 20 次调用），L2 13 次（10 original + 3 resume），L3 9 次；L3 gap 0（设计 L3 3 未触发），L2 gap 4 左右（3 恢复 + 1 SAFE_STOP）；无 FIM、无真实仓库切片、无 Best-of-N、无多维评分、无八视图、无正式导出/Tokenizer/小批量训练消费。报告明确 `training_eligible=false`、隔离试生产、非规模化验收。
- **训练数据类型与缺失证据**：trial10 提供的是本地自编单函数 L1–L3 链路 + 缺口恢复 + 严格/诊断/repair 证据；缺失（按本报告清单）：真实仓库/CP（#23）、FIM（#24）、逆向 BIR/BCS（#25）、Best-of-N/偏好（#1/#5）、多维评分/对齐（#6/#7）、L0 模型（#16）、八视图/Tokenizer/正式导出（#28/#30）、完整采样/血缘（#2/#31）。**不能把 10 题结果写成全功能验收**。
- **正式生产后能否低成本补回**：十题数据已保存；**十题未覆盖的功能不能从这 10 题回补**，需要按正式生产范围补充任务/入口/调用；如果正式生产先按 10+20 扩量，应明确 20 题是否仍是本地自编任务、是否修 #17 分布、是否接 CP/FIM。试生产结果只能作为链路/诊断证据，不能替代真实数据准入。
- **最小修改方案与优先级**：优先级 **高（口径与范围）**。在正式生产/扩量前做一张“数据覆盖矩阵”（层 × 任务类型 × 来源 × 验证 × 导出），确认 10/20/50 任务中真实仓库/合成任务比例、L1/L2/L3/缺口分布、FIM/逆向/多视图是否在范围内；若需要，按 #17/#23/#24/#25/#28/#30 补齐；不要把 trial10 指标当作正式生产验收。保持 `training_eligible=false` 直到独立准入。

---

## 4. 分层数据生产方向核对（工单要求）

| 方向要求 | 当前实际（文件/符号/证据） | 结论/缺口 | 最小修改（复用优先） |
|---|---|---|---|
| **每层独立生产/验证/采样/扩量/导出** | `LayeredRuntime`/`StatelessRoleInvoker` 以 `role_id` 单独调用，L0–L3 各有 `ROLE_DEFINITIONS`/输出 schema；`lw-d-batch-v1` rerun1 有 L1 20/L2 13/L3 9 次独立调用及 42 role trajectory；每次调用有各自 projection/raw/message/verification。但生产入口 `lw-d-batch-v1` 是 L1→L2→L3 串行编排；L0 模型未调用；无每层采样/扩量配置（固定单次，temperature=0）；无按层导出器。 | **部分具备**：独立调用/投影/验证/原始记录已有；缺独立层生产入口、采样/扩量、按层导出；L0 缺失 | 在 `lw_d_batch` 外层增加按角色调度/采样参数（可选）；用同一 `LayeredRuntime`/view record 做每层生产；不新建存储 |
| **不要求每任务跑满 L0–L3** | `lw-d-batch-v1` `run_job` 总是尝试 L1→L2→L3（失败/SAFE_STOP 除外）；L0 不作为模型层（仅工具/交付）；`LayeredRuntime` 支持按角色单次调用，NDT 实验有 N/D/T 分支；v0.9.1 原文“每层独立无状态会话（逻辑独立、物理按需）”。 | **部分具备**：没有模型 L0，方向对；但当前生产 lane 没有“按任务选择层/跳过层”的显式调度/配置；trial10 用 `requires_gap`/`requires_recovery` 强制缺口 | 在任务 manifest 中显式 `layers`/`gap_stage`/采样策略（数据/配置，不硬编码）；不要求每任务跑满；保持层间 Runtime 消息与独立验证 |
| **每次有效教师调用形成对应角色候选记录** | `StatelessRoleInvoker.invoke` 每次成功/拒绝都写 `layered-role-trajectory`（`record_invocation`）并触发 `_record_invocation_view`；`LwTraceRecorder` 写 `teacher-visible-input`/`teacher-proposal`/`teacher-model-settlement`；rerun1 42 invocations→42 role records+42 view records（L1 20/L2 13/L3 9），43 proposal/settlement（含 1 repair）。DeepSeek repair 走 `RepairBridge` 直接调用，记录 repair item/event/proposal/settlement，**不写 role trajectory/view**。 | **基本具备**：正常教师调用均有角色记录；repair 调用只有 repair/ledger 记录，不是 role 候选记录（若要“每次有效教师调用”含 repair，需补统一候选视图） | 把 repair 输出也映射为带 `role`/`call_kind='repair'`/`original_ref` 的候选 view（复用 `trace_capture.record_view`/`LayeredTrajectory` 结构）；不要重复存储 |
| **样本自含输入输出监督证据不依赖回溯 TRACE** | `LayeredTrajectory.record_invocation` 存 `projection_ref`、`raw_ref`、`adapted_ref`、`message_ref`、`template_digest`、`schema_digest`；`teacher-visible-input` 有 `projection_ref`，`teacher-proposal` 有 `proposal_ref`，`trace-ledger-call` 有 `raw_ref`；`lw-view-record` 关联这些 refs。每层样本可直接读取投影+模型输出+验证+成本，不依赖从 TRACE 重放。 | **基本具备**：原始 artifact 关联已在；但 `lw-view-record` 自身不内嵌 `prompt/completion` 文本，缺标准 sample 适配器；`lw-view-record` 的 `expanded_ref` 对 L2 仅 digest/`expanded_summary`，完整 expanded 可从原始+投影重算；`model_generated` 未标 | 复用 `record_view`+artifacts 生成自含 view 样本（输入 projection/输出 raw 或 message/验证/成本），不改 Trace；把 `compensation_content_ref`/`final_content_ref`/`original_ref` 明确写入样本 |
| **TRACE 作审计复现血缘** | `build_run_manifest`/`record_run_manifest`/`TraceLedger`/`LwTraceRecorder`/`verify_trace_completeness` 已建；rerun1 `teacher-visible-input=42`、`teacher-proposal=43`、`teacher-tool-observation=10`、`teacher-model-settlement=43`、`complete=true`；`trace-in-flight-reconciliation` append-only；`layered-role-trajectory` 与 `lw-view-record` 关联 run/task/invocation。 | **基本具备但缺参数/完整性**：manifest 缺 `decoding`/`repo_commit`/`tool_definitions`/`visible_scope`；`trace_completeness` 只查类别非空，不校验每调用 visible/proposal/settlement 对齐；repair 无 `teacher-visible-input`；view parent 全 root/#31 | 按 #2/#31 补 manifest/trace 字段与每调用对齐检查；`runtime.handoff`/`record_verification` 接回生成 handoff/verification view；不重写 TRACE |
| **共用来源/污染/验证器/Store/准入** | 复用 `common.storage.Store`、`adapters/validator`/`L3PatchVerifier`/`HiddenAssertionRunner`、`gap_compensation`/`bidirectional_recovery`、`training_admission.admit_view`、`contamination.ExclusionTable`、`cp_minimal`；`lw-d-batch-v1` 全部记录 `training_eligible=false`；`admit_view` 对 `purpose='layered_trace'` 拒绝（`purpose_not_admitted`）；`lw-d-trial10` 为本地自编无第三方来源。 | **结构共用已具备**：Store/验证器/准入框架共用；但生产 trial10 未走真实许可/污染/来源索引；`record_view` purpose 未进入允许集合；`dataset_export` 不接 `lw-view-record`；分层视图无导出分组 | 保持共用 Store/准入；为真实来源任务接 `ExclusionTable`/`cp_minimal` 来源核验/许可证据；为 `lw-view-record` 增加 `task_record` 适配与受审 purpose；不要另建 JSONL 存储 |
| **保留端到端检验接口补偿分布** | `lw-d-batch-v1` 有端到端 10 题与隐藏断言；`bidirectional_experiment` 有五类真实端到端；`l2_ndt_experiment` 有 N/D/T 对照；但无每层独立评估接口、无视图采样权重/分布补偿、无按层覆盖率/失败率统计。 | **部分具备**：端到端接口已保留；缺分层独立验证/采样权重/分布校正接口 | 在 `lw_d_batch` 旁保留端到端检验入口；按层/任务族定义采样权重与 minimum coverage；用 `dataset_export`/`training_admission` 的统一 manifest 控制分布；不替换端到端验证 |
| **优先复用角色投影/view record/exporter，禁止为独立 JSONL 重复建存储** | 已用 `lightweight` 投影、`LayeredTrajectory`/`record_view`、`dataset_export` 的 `FEATURES`/`groups`/`manifest`；没有为 `lw` 视图另建独立存储/JSONL；但还没有把 view record 接入 exporter（见 #28/#30）。 | **当前符合“不重复建存储”**；复用路径尚未完成（缺 view 适配器/生成器） | 在 `dataset_export` 增加 `lw-view-record`/8 视图适配器，输出仍走既有 JSONL/Parquet/lineage/manifest 与准入；不新建第二套存储/导出 |

**分层数据生产方向结论**：方向本身正确（v0.9.1 四层独立无状态会话、Runtime 结构化消息、每层独立输出/验证 + 双向恢复；现有 `LayeredRuntime`/`LayeredTrajectory`/`record_view`/`admit_view` 已具备骨架）；**当前缺口不是“要不要分层”，而是“分层数据采集/视图生成/导出/训练消费”未闭环**：L0 未调用、FIM/真实仓库/逆向未接、采样参数/检索证据/血缘不完整、8 视图无生成器、无 tokenizer/loss mask/小批量消费。按工单优先补齐“不可补数据”和“复用现有 view record/exporter”，不新建平行存储、不改冻结规范。

---

## 5. 结论分项与最短修复路线

### 5.1 试生产阻塞项（下一批真实教师调用前）

> 当前 rerun1 的六项硬门槛（泄漏/越权副作用/`training_eligible=true`/预算/digest/模型守卫）均通过；以下是**继续真实调用会产生不可补数据损失或使试生产分布失真**的前置项，不冒充已触发的硬门禁失败。

| 优先级 | 项 | 文件/落点 | 最小动作（不改冻结规范） | 验收/停止条件 |
|---|---|---|---|---|
| P0-1 | 采样/解码参数、运行配置快照未入 manifest/trace（#2、#31） | `lw_d_batch.main`/`_make_live_producers`/`run_batch_lane`；`trace_capture.build_run_manifest`；`trace_ledger.finish`；`NDTRoleProducer._post_result` | 记录 `temperature/top_p/seed/max_tokens/candidate_count/stream/response_format`、provider/model/endpoint 标识、timeout/retries、检查执行的 snapshot digest；不放宽语义 | 新 run manifest/settlement 含完整参数；固定夹具重放能逐项核对；不输出密钥值；旧历史不动 |
| P0-2 | 检索完整证据/正式库快照未落盘（#10、#11、#12） | `l2_ndt_experiment._build_frozen_l2_projection` / `_freeze_projection_record`；`lw_d_batch.run_job` | 在 compact 前保存 full projection + frozen record（catalog/provider/query digest、ranking/filtered/omitted、cache identity）；把 catalog digest 写入 view versions | 新 run Store 有 `primitive_projection`/frozen 记录，candidate 排名/拒绝原因可查；无 `training_eligible=true` |
| P0-3 | 跨层血缘/视图不完整（#31、#32） | `lw_d_batch.run_job`；`layered_harness.LayeredRuntime.handoff/record_verification`；`LayeredTrajectory` | 在 L1→L2→L3 之间建立 `parent` 链；调用 `runtime.handoff`/`record_verification` 或显式记录 handoff/verification view；用真实 catalog digest 覆盖占位；记录 model_generated/transport | view record 有非 root parent、handoff/verification 记录；run manifest 明确 `repo_commit/tool_definitions/visible_scope`（可得或 UNKNOWN+原因）；不覆盖旧记录 |
| P0-4 | L1 过度阻塞使分层分布失真（#17、#18、#37） | `lw_d_batch._l1_prompt`；`lw_d_trial10` 任务/`stage_hint` | 仅在缺真正影响本节点目标/契约/可行性的外部事实时要求 blocking hole；允许 L1 表达非阻塞未知并让 L2/L3 缺口路径发生；不改 L1 Schema/Validator | 夹具/重跑中 L1/L2/L3 初始缺口覆盖符合预期分布；`first_pass_verified`/硬门槛不退化；如实记录真实分布 |
| P1-5 | 新提议/局部实现/FIM 变体未捕获（#13、#14、#24） | `lw_d_batch.run_job`；`layered_harness.LayeredRuntime.stage_behavior_plan_proposals`；`l2_behavior_plan.record_verified_local_implementation`；`primitive_variants.build_family_sidecar` | 当 L2/L3 输出含完整建议/FIM 时调用现有 staging/record 助手；compact projection 提供受控 proposals；保持审批 pending、不绑定/不晋升 | staging 结果 `approval='pending'`/`available_for_bind=false`；FIM 有 patch digest/父版本；原始/最终不互相覆盖 |

### 5.2 正式生产阻塞项

| 优先级 | 项 | 文件/落点 | 最小动作（不改冻结规范） | 验收/停止条件 |
|---|---|---|---|---|
| F0 | T1–T3 未修则正式生产阻断（#2、#10、#11、#12、#31、#32） | 同上 | 与 5.1 P0 同批；正式生产前必须完成 | 同 5.1 P0 验收 |
| P0-F1 | 八种训练视图无生成器、无分层采样/扩量/导出（#28、#29、#32） | 新增只读派生器（复用 `trace_capture.record_view`、`LayeredTrajectory`、`lightweight` 投影、`dataset_export`） | 对 INTERACTION/GROUNDING/REASONING/IMPLEMENTATION-FIM/REVERSE_TRANSLATION/RECOVERY/DELIVERY/REVIEW-PREFERENCE 做统一 view generator 协议：输入/输出/验证/来源/版本/父链/模型生成标记；先实现原料已具备的 REASONING/RECOVERY/DELIVERY，其余缺料标 `NOT_RUN`/`UNKNOWN`，不伪造 | 生成器不新建独立存储/JSONL；每个视图可追溯原始 artifact；未生成的视图不产出空壳样本；采样/扩量/分组参数显式 |
| P0-F2 | 训练消费链缺失（#30） | `dataset_export.py`、`training_admission.py`、新只读 tokenizer/mask 消费测试；与既有 Training Readiness Audit 提案合并 | 增加 `lw-view-record`→`task_record` 适配（sidecar 经 `record_id`）；固定 Tokenizer/ChatTemplate/FIM 格式/LossMask（prompt 与 Runtime 内容不计 loss）；小批量消费测试；manifest 写 tokenizer/template/mask 版本；不重复立项 | 小批量测试真实执行（依赖缺失则明确 BLOCKED/skip，不冒充通过）；`DF_T21` 不被当作训练消费验收；JSONL/Parquet 与 mask 对齐；`training_eligible=false` |
| P0-F3 | 分层视图正式准入/真实来源/污染/分组未接（#23、#32、#36） | `training_admission.admit_view`/`make_admission`；`dataset_export.export`；`cp_minimal`/`ExclusionTable` | `purpose` 仅由人工/受审导出流程赋 `formal_training`/`training`（不信任记录自报）；`lw` 视图走 source index、license/contamination、parent/admitted 链、跨臂/跨视图同组拒绝；真实仓库用 CP 固定 commit/来源核验/同源 split；视图 lineage/权重导出前分组 | `admit_view` 对未批准 purpose/缺来源/污染/同组跨集/缺父拒绝且有原因；正式导出在未获批准前 0 行；组内不跨 split；记录 `training_eligible=false` 不转正 |
| P0-F4 | 模型生成 vs Runtime 装配导出过滤（#22、#16） | `record_view`/`LayeredTrajectory`/view generator/`dataset_export` | 在 view 记录和生成器强制 `model_generated`/`transport`/`original_ref`/`compensation_ref`/`final_ref`；Runtime L0 delivery、注入 refs、expanded/adapted 不作为模型监督；模型原始/注入后/修复后分列 | fixture：Runtime 装配/注入的样本不会被导出为模型 target；模型生成与最终内容可区分；不改变冻结 BIR/BCS |
| P1-F5 | 真实仓库切片/FIM/逆向数据覆盖（#23、#24、#25） | `cp_minimal`、`lw_d_trial10` 任务源、`lw_d_batch` vault、`reverse_translate` | 用 CP 固定 commit/遮蔽/隐藏判分/lineage 替换/补充本地自编任务；为 FIM 提供多行源码上下文与依赖；逆向 BIR/BCS 走 B6 离线/独立数据流并接受低收率，明确不冒充 L1 轻量 BCS | 任务 manifest 记录来源 commit/路径/哈希/许可；FIM 样本含 prefix/suffix/依赖；逆向有逐函数结果/unsupported/coverage；`training_eligible=false` 直到准入 |
| P1-F6 | L0 模型交互/条件化风格数据（#16） | `LayeredRuntime` L0 入口；`L0ReadOnlyTools` | 如需 L0 训练：显式增加 L0 独立角色生产（只读工具 + 非编程分流/拒绝/问询/交付），不把 L0 写入 L1–L3 主链；保持 `can_edit=False/can_execute=False` | L0 模型调用有 role/view 记录与 `model_generated=true`；`l0_final_delivery` 模型生成与 Runtime 装配可区分；可延期执行 |

### 5.3 可延期项（明确不阻塞当前试生产/正式训练前置）

| 项 | 说明 | 延期条件/注意 |
|---|---|---|
| #1 Best-of-N / #3 Beam/Scorer / #5 偏好 / #9 未选中候选 | 工单写明搜索评分可选模式不强制；v0.8.6 §7.3 首版不强制 Beam/Value Model | 若保持单候选，需在数据范围中明确“未选中候选/偏好不可补”；若后续启用，再在独立可选模式中保留全部候选 |
| #4 Workspace 逐步回溯 | 旧 `workspace_v012`/`SearchRunner` 在 `c1-batch-v1` 保留；新分层流程线性 | 不把它冒充新入口能力；需要时作为独立实验支线复用旧代码 |
| #6 多维评分 / #7 Quality-Alignment | ARA-1/ARA-3 第二档/后置；ARA 已停；不实现神经 Scorer | 保留原始投影/工具/验证/源码证据供将来事后评分；不合成单一总分、不伪造标签 |
| #16 L0 人格/日志裁剪模型交互 | v0.9.1“L0 训练不着急，只内化条件化风格” | 当前 L0 仅工具/交付；需要时独立生产，不阻塞 L1–L3 |
| #20 过期失效生产接线 | `read_cache` 支持 `expires_at`/`EXPIRED`/`UNTRUSTED`/`INVALID`；`Workspace._invalidate_changed` 有旧失效联动 | 当前生产未设 TTL；正式仓库/缓存任务前再配置显式参数，不硬编码 |
| #25 逆向转译扩展 | B6 mapping-first，基线 3/361 结构、0/361 语义 | 离线可重跑，不阻塞分层生产；不把低覆盖逆向数据冒充正式样本 |
| #27 ARA 多视图/对齐/Review 偏好 | ARA 整体已停，只核数据能力；TRACE 先行 | 不复活 ARA 工程；原始 TRACE/角色记录保留，未来按 ARA 决策另立项 |
| #37 十题试生产口径 | 只作隔离试生产/诊断证据，不是全功能验收 | 在扩量/正式生产报告中明确覆盖矩阵，不用 10 题指标替代正式准入 |

### 5.4 按依赖排序的最短修复路线

> 以下路线只列“做什么”，不等于批准/不批准；每一步均保持 `training_eligible=false`、正式导出关闭、不改冻结协议/Validator/准入安全门禁、不实现神经 Scorer/不复活 ARA。

1. **Step 1（无协议变更的纯记录，P0）**：在 `lw_d_batch`/`trace_capture`/`trace_ledger` 补采样/解码参数、provider/model/endpoint 标识、`repo_commit`/`tool_definitions`/`visible_scope`（可得或 UNKNOWN+原因）到 run manifest、settlement、view versions；`NDTRoleProducer._post_result` 的参数与实际发送值一致并留 digest。验收：新 run manifest/trace 完整；无密钥值。
2. **Step 2（检索与快照保留，P0）**：在 `lw_d_batch.run_job` 保存 full `primitive_projection`/`_freeze_projection_record`（catalog/provider/query/ranking/filtered/omitted/injection/cache_identity），在 compact 投影前后都不丢失；在 `LayeredTrajectory._view_versions` 写入真实 catalog digest。验收：Store 能查到候选排序/拒绝/省略与目录摘要；无 `training_eligible=true`。
3. **Step 3（血缘与视图，P0）**：把 L1→L2→L3 的 `parent` 链接与 `runtime.handoff`/`record_verification` 接回（或等价显式 view），确保 42 条 invocation 不再全 root；增加 `model_generated`/`transport`/`original_ref`/`compensation_ref`/`final_ref`；修复 repair 调用无角色视图的问题（至少记录 repair 候选）。验收：view 图完整、Runtime 装配不冒充模型输出。
4. **Step 4（L1/L2/L3 分布，P0 试生产）**：调整 `_l1_prompt`/任务 stage hint，使 L1 仅在真正缺目标/契约/可行性时阻塞，让 L2/L3 gap 路径发生；不改 L1/L2/L3 Schema/Validator。验收：离线夹具/新 run 的初始缺口分布接近设计并如实报告；首过/硬门槛不退化。
5. **Step 5（新提议/局部实现/FIM 捕获，P0/P1）**：在 `lw_d_batch.run_job` 对 L2/L3 完整输出调用 `stage_behavior_plan_proposals`/`record_verified_local_implementation`/`build_family_sidecar`（仅 pending，不绑定/不晋升）；为 compact 投影提供受控 proposals；FIM 任务提供真实 prefix/suffix 上下文。验收：staging 结果 `available_for_bind=false`；FIM patch digest/父版本可核。
6. **Step 6（真实来源/CP/逆向，P1 正式）**：接入 `cp_minimal` 真实仓库固定 commit/遮蔽/隐藏判分/lineage/same-source split 与 `ExclusionTable`/许可/污染；如需 FIM，使用多行源码上下文与依赖；如需逆向，独立走 `reverse_translate` B6 流并注明低收率。验收：真实任务 manifest 有 commit/哈希/许可；同源不跨 split；FIM/逆向样本各自来源清楚。
7. **Step 7（八视图生成器，正式 P0）**：复用 `record_view`/`LayeredTrajectory`/`lightweight` 投影与 `dataset_export`，实现 8 视图只读派生器；先做原料具备的 REASONING/RECOVERY/DELIVERY（+GROUNDING 可行部分），缺料视图标 `NOT_RUN`/`UNKNOWN`；强制 `model_generated` 过滤与训练 purpose 受审；不新建存储/JSONL。
8. **Step 8（对准入/导出/分组，正式 P0）**：`dataset_export` 增加 `lw-view-record`→`task_record` 适配（sidecar/`record_id`），接入 `admit_view`（purpose/许可/污染/source index/parent/跨臂同组），在 `groups()` 前按父任务/来源 lineage 分组并保持同组同 split；`lw-d-batch-v1` 记录不直接自报 `formal_training`；正式导出在获批前保持 0 行。
9. **Step 9（训练消费链，正式 P0）**：固定 Tokenizer/ChatTemplate/FIM 格式/LossMask（prompt/Runtime 内容不计 loss）；把 `DF_T21` 从 demo readback 扩为实际 JSONL/Parquet→tokenize→mask→小批量消费测试；manifest 记录 tokenizer/template/mask/versions；与既有 Training Readiness Audit 提案合并，不重复立项。
10. **Step 10（可选/延期）**：在以上基础完成后再评估 Best-of-N/Beam/Scorer/偏好、多维评分、Alignment、L0 独立交互；任何启用都要保留全部候选/原始/验证、符合 ARA/工单边界，否则维持单候选并在数据说明中披露不可补项。

---

## 6. 缺口清单（按“正式生产后是否不可低成本补回”排序）

| 缺口 | 影响项 | 现状证据 | 事后能否从现有原始低成本补 | 最小修复点 |
|---|---|---|---|---|
| 采样/解码参数、`max_output_tokens`、候选数、seed/top_p 未入 manifest/trace | #2、#31、#30 | rerun1 manifest 无 decoding 字段；`NDTRoleProducer._post_result` 硬编码 temperature=0；`config_digest` 只含 provider+model | **不能**（最多 code version 推 temperature=0；max_tokens/变体/未来参数不可） | `build_run_manifest`/`trace_ledger.finish`/`run_batch_lane` 记录 decoding 快照；不改生成语义 |
| 同状态多候选/未选中候选/偏好未产生 | #1、#5、#9 | `lw-d-batch-v1` 单候选；Store 无 comparison/候选对；旧 `progress_preference` 未被 runner 调用 | **不能**（需新模型采样/多候选；单候选无 `a^-`） | 可选多候选模式或明确接受单候选并披露；保留全部候选/验证；不要伪造负例 |
| 完整检索证据/排序/拒绝原因/正式库快照未落盘 | #10、#11、#12 | L2 artifact 仅 4 键；无 `primitive_projection`；无 `_freeze_projection_record`；view catalog 占位摘要 | **有条件重算**（同 catalog/code/输入可离线重建；catalog 变化/缺快照则不可证明） | 保存 full projection+frozen record+catalog/provider/query digest+cache identity |
| 跨层父链/handoff/verification 视图/真正 catalog 版本/`repo_commit`/`tool_definitions`/`visible_scope` 缺失 | #11、#31、#32 | rerun1 42 view 全 root；无 handoff/verification view；manifest 3 项 UNKNOWN；purpose=`layered_trace` | **部分可推导**（run/task/invocation 关系可从 raw 推；UNKNOWN 的外部值/占位 catalog 不能事后恢复） | `runtime.handoff`/`record_verification`/parent 链/真实 catalog digest/manifest 字段；view 记录 model_generated/transport |
| L1 过度阻塞导致 L2/L3 初始缺口分布缺失 | #17、#18、#37 | `_l1_prompt` 强制 blocking hole；rerun1 10/10 L1 gap、L3 0 gap；设计 L1 3/L2 4/L3 3 | **不能**（未发生的 L2/L3 初始缺口需新任务/调用；不能伪造） | 调整 `_l1_prompt`/任务 stage hint（不改 Schema/Validator）；重跑并如实报告分布 |
| 新提议/局部实现/FIM 变体未捕获 | #13、#14、#24 | `lw_d_batch` 未调 `stage_behavior_plan_proposals`/`record_verified_local_implementation`/`build_family_sidecar`；LW D prompt 禁 proposals；9/9 L3 patch 0 FIM | **部分**（raw 保存了输出/编辑，若含 `suggest` 可离线 stage；当前 prompt 不产 proposals/FIM → 无字段可补） | 生产时调 staging/record helper；提供受控 proposals；FIM 多行上下文任务 |
| 八视图无生成器；分层采样/扩量/导出/准入未接 | #28、#29、#32、#30 | 无 view generator；`dataset_export` 只收 task_record；`purpose='layered_trace'` 被 `admit_view` 拒；无 view manifests/weights | **部分**（REASONING/RECOVERY/DELIVERY 原料在 raw/role records，可离线派生；INTERACTION/IMPLEMENTATION-FIM/REVERSE/REVIEW 缺料） | 复用 `record_view`/role projection/`dataset_export` 实现 8 view generators + 适配 + 分组/采样；缺料标 NOT_RUN |
| Tokenizer/ChatTemplate/FIM 格式/真实 LossMask/小批量训练消费测试缺失 | #30 | `dataset_export` 仅 metadata 字符串；`token_count=None`；`token_method=NOT_RUN`；`student_logprob=None`；无相关依赖/测试；未找到 Training Readiness Audit 提案 | **不是事后补样本的问题**：正式训练前必须确定并测试；否则训练消费不可复现/可能 mask 错误 | 与既有 readiness 合并：固定 tokenizer/template/FIM/mask；`lw-view`→task_record 适配；小批量消费测试；manifest 版本 |
| 真实仓库切片/CP/FIM/逆向生产覆盖缺失 | #23、#24、#25 | trial10 全部 `local_authored_trial10` stub；CP 样题离线存在；reverse B6 3/361/0/361；无生产 FIM/逆向行 | **不能**从 trial 运行补；CP/reverse 可离线重新生成任务，但需接入生产并调用模型 | CP 任务源/隐藏判分/lineage/same-source split/许可污染；FIM 多行任务；逆向独立流 |
| L0 模型交互/人格/日志裁剪数据缺失 | #16、#22 | `lw-d-batch-v1` 无 L0 invocation；42 visible 全 L1–L3；L0 delivery 是 Runtime 构造 | **不能**（必须调用 L0 模型；当前只生成工具观察/Runtime 交付） | 独立 L0 生产入口/角色调用（若正式训练 L0；v0.9.1 可延期） |
| 多维评分/Quality-Alignment/Review 偏好缺失 | #6、#7、#27 | ARA-1/ARA-3 后置，无 schema/生成器；`scorer` 仅启发式；无 alignment/review preference | **部分**（TRACE/工具/源码/验证原料保留可后补；评分/对齐需新教师/人工） | 保留原料，按 ARA 决策未来单独立项；不复活 ARA、不实现神经 Scorer |
| TRACE 完整性检查/失败分类/repair 可见输入细节缺口 | #26、#31、#35 | `verify_trace_completeness` 只查必需类别非空；repair 无 `teacher-visible-input`（42 vs 43）；`run_batch_lane` 兜底 `OSError` 粗分类 | **可从 raw/ledger 重算/补齐**（除未记录的前向 prompt/参数） | 补 repair visible/proposal/结算对齐；完善 failure summary；manifest/trace 参数/快照字段；不改冻结协议 |

---

## 7. 验收边界、红线核对与“未证实”清单

### 7.1 本轮做了什么/没做什么
- **只读审查**：阅读代码/报告/设计文档，对未跟踪 `runs/lw-d-trial10-20261225-rerun1/store/index.sqlite` 做只读 SQL；执行一个**无写入、无模型调用**的内存投影探针（`_build_frozen_l2_projection`）核对 compact 与 legacy 返回键；未修改任何代码/配置/冻结协议/测试/Store；未发真实/付费模型 API；未读/打印任何密钥值。
- **未跑全量套件**：本轮不冒充重新执行全量；引用最新已提交/已报告结果：`TRIAL10_FIX_RERUN_20261225.md` 记载 `2c2a3fb` 后常模/`-O` 各 `1339` 项 `OK (skipped=1)`、D1/D2 6/6、冻结 0 违规；`TRIAL10_FIX_RERUN` 的 rerun1 live 结果 9 PASS/1 SAFE_STOP、严格首过 8/10、六硬门槛通过。若本报告实施后代码变更，仍须按 `AGENTS.md` 跑全量双模再验收。
- **红线**：未使用 `git add -A`；未 commit/push；未新建分支；`docs/ARA-R-proposal-20261217.md` 与 `reports/data_factory/runs/` 未改/未提交；不改冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / Validator / coverage / 准入与安全门禁；`training_eligible=false`、`chain admitted=false`、M7 BLOCKED、付费关闭、正式导出关闭保持。

### 7.2 本次审查未证实/待决事项（不猜）
1. **v0.9.1 独立企划正文未找到**：只找到 `README.md`/`docs/decisions.md` 的 12-20 定案摘要；如需按完整 v0.9.1 条文逐条核对，需用户提供正文路径（当前报告按已找到的 README/decisions 原文执行，并已在 §0 报告）。
2. **v0.8.5 独立正文未找到**：只有冻结基线与 v0.8.6 对 v0.8.5 的引用；本报告按 v0.8.6 全文 + v0.8.5 冻结基线口径。
3. **Training Readiness Audit 提案文件未找到**：本报告按工单要求与现有 `READINESS_v0.1.md`/`TRIAL_PRODUCTION_READINESS_20261213.md`、`dataset_export.py`/`training_admission.py` 合并核对，不重复立项；若该提案另有路径请补充。
4. **搜索/评分是否进入正式生产目标**：工单写“搜索评分可选模式不强制”，因此 #1/#3/#5/#6/#7/#9 归可延期；若正式训练目标明确需要 Best-of-N/偏好/多维评分，它们会升级为正式生产阻塞项（特别是单候选无法回补未选中候选/偏好）。
5. **正式生产是否要求真实仓库/FIM/逆向覆盖**：`lw-d-batch-v1` 当前 trial10 是本地自编单函数 stub；CP/`reverse_translate` 工具存在但未接入。若正式训练要覆盖这些数据类型，需在正式生产前按 §5.2 F5 接线；若不需要，应在数据范围中明确排除、不得用 trial10 冒充。
6. **是否继续把 `c1-batch-v1` 作为旧兼容入口**：目前旧 `SearchRunner`/Workspace/TeacherHarness 代码仍在且测试保留；建议明确其仅作旧回归/对照，不作为正式生产数据来源，避免两套口径混算。
7. **Provider 精确模型版本/端点/工具定义**：当前只记录 `model_id=qwen3.8-27b`、`provider=university`；实际 endpoint/模型 revision/tool definitions 未记录，本报告不声称已知。
8. **repair 调用 `teacher-visible-input` 的完整可重放性**：rerun1 `visible=42` 而 `proposal/settlement=43`（1 次 DeepSeek repair），现有报告说明 repair 有 proposal/settlement/repair queue，但本报告未逐字节核对其请求 prompt 是否可完全重放；列为 #26/#31 待补项，不猜测。

### 7.3 最终结论（一句话）
**当前 `lw-d-batch-v1` 可以继续作为隔离试生产入口（已通过六项硬门槛），但在把下一批真实调用作为正式数据之前，必须先补齐“采样/解码参数、完整检索证据与正式库快照、跨层血缘/视图、L1 过度阻塞分布、新提议/FIM 捕获”这些不可补/易失真项；正式训练数据生产前还必须补齐八视图生成器、统一 view→task_record 导出与准入、真实来源/CP/FIM/逆向覆盖、Tokenizer/ChatTemplate/FIM 格式/真实 LossMask/小批量消费测试。搜索/Best-of-N/多维评分/Alignment/ARA 多视图等按工单可延期，但单候选下未选中候选/偏好不可回补，需在正式数据范围中明确接受或另启可选模式。**
