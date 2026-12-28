# P0-01a 旧证据库存清单与五桶分桶（2026-12-28）

> 只读库存报告；落点仅本文件。依据：`docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §7.3（重加工决策表/迁移顺序）与 §9.1（P0-01）。
> 数据来源：`/tmp/df-p001a.log`（qwen 盘点日志；qwen 完成数据盘点后，写报告时工具调用 EOF）。日志缺失的少量数字/路径只做只读定向补查，未重跑盘点。

## 结论（先行）

- `reports/data_factory/` 顶层共 **268** 项：**211** 个文件 + **57** 个子目录；全目录共 **5,902** 个文件，其中 `runs/` 占 **2,509** 个，`runs/` 之外 **3,393** 个。顶层文件含 **169** 个 `.md`、**27** 个 `.json`、**3** 个 `.py`、**12** 个 `.txt`。
- 169 份顶层 `.md` 的原日志分类：**trial 11、审计 9、工单 73、对照实验 17、其他（未归入四类）59**。本报告保持原日志计数，不重跑或强行重判。
- `reports/data_factory/runs/` 共 **18** 个 Store/实验目录，目录结构计数合计 **2,509** 个文件；最大为 `trial7-comprehensive-20261227/`（**997** 文件：`store/` 962、`private/` 23、`offline-export-supplement-20261227/` 5、顶层 7）。
- 八视图/分层准入核心代码为 `data_factory/eight_views.py`（1,970 行）与 `data_factory/layered_admission.py`（813 行）；直接相关测试 9 个文件、102 项测试方法（另有 `tests/test_trial7_fix_supplement.py` 9 项与 trial7 supplement 链相关）。
- 按 §7.3 五桶口径：**旧版可用**（Trial7 旧离线准入 16 条：真实模型 9 + FIM 7；其中 FIM 7 按 fixed_source_integrity 缺口转入待复验）；**仅重投影**（Trial7 81 个派生视图、16 条离线导出行可重放重投影；逐样本数未统计）；**待复验**（Trial7 65 个 blocked 视图 + Trial7 L3 归因 12 个候选 + FIM 7 个固定源视图等；profile 缺失逐条数未统计）；**需重采**（已证 0 条；潜在 Trial7 L2 role 1 题及 LW-NDT 新提示词/交接实验）；**隔离**（已证隔离的已发布样本 0 条；source_mismatch 隔离文件 4 个；Store quarantine 条数未统计）。
- 预检问题已定位：缺父提交（`real_repo_fim.py::_direct_parent`、`trace_capture.py::record_view`、`training_admission.py::admit_view`）、缺 profile 记录（`eight_views.py::_source_versions` 缺省回落）、默认 Python 绑定（`eight_views.py:88`、`lightweight.py:540-553,626-634`、`protocol_assembly.py:59`），另有 completion 缺独立功能 oracle、Trial7 L2 role Schema 错误与旧 `/tmp` 消融 Store 不可用等缺口。

## 1. 证据资产盘点

### 1.1 `reports/data_factory/` 报告分类计数

原日志（`/tmp/df-p001a.log`）统计：

| 类别 | 数量 | 说明 / 例子 |
|---|---:|---|
| trial（试生产/试跑） | 11 | `TRIAL7_*`（3）、`TRIAL10_*`（3）、`TRIAL_3_UNITS_v0.1.md`、`TRIAL_PRODUCTION_READINESS_20261213.md`、`PRODUCTION_ENTRY_SMOKE_20261225.md`、`C2A_TEACHER_BATCH_ACCEPTANCE_20261213.md`、`CORE_SEED_EXECUTION_20261213.md` |
| 审计（audit） | 9 | `A0_PRODUCTION_ENTRY_AUDIT_20261206.md`、`A1_LINEAGE_LICENSE_REVIEW_20261206.md`、`A1_LINEAGE_RISK_TABLE_20261206.md`、`C0_COLDSTART_DATA_AUDIT_20261206.md`、`C2_TEACHER_ENTRY_AUDIT_20261206.md`、`DATA_FACTORY_AUDIT.md`、`FUNCTION_REGRESSION_AUDIT_20261226.md`、`GATE1_CANDIDATE_PROMOTION_AUDIT_20261211.md`、`P42_CAPABILITY_AUDIT_20261205.md` |
| 工单（实现/修复/验收/规划） | 73 | `EIGHT_VIEWS_ADMISSION_6_20261227.md`、`REAL_REPO_FIM_PIPELINE_20261226.md`、`BIDIRECTIONAL_RECOVERY_ACCEPTANCE_20261225.md`、`L2_*`、`LW_*`、`P1_*`/`P2_*`/`P3_*`/`P4*`、`GATE1_*`/`GATE3_*`、`G2_*` 等 |
| 对照实验（experiment） | 17 | `BIR_REPLAY_EXPERIMENT_v0.1.2.md`、`EXPERIMENT_v0.1.2.md`、`L2_ABLATION_20261221.md`、`L2_NDT_EXPERIMENT_20261222.md`、`LAYERED_CONTRAST_20261221.md`、`LAYERED_CONTRAST_EXPAND_20261221.md`、`LW_C1_CROSS_LANGUAGE_20261223.md`、`LW_C1_REVERIFY_20261223.md`、`EVAL_FEEDBACK_4B_20261227.md`、`MULTI_CANDIDATE_4A_20261226.md`、`LW_NDT_ENTRY03–07_RESULT`、`LW_NDT_LW01_RESULT` 等 |
| 其他（未归入上述四类） | 59 | 提案/规划/快照/评审/验收/状态类，如 `CP_MINIMAL_20261221.md`、`TRACE_PERSIST_LEDGER_20261221.md`、`REAL_REPO_TEACHER_5B_20261227.md`、`G4_CHAIN_ADMISSION_PREP_20261205.md`、`L2_GAP_COMPENSATION_20261221.md`、`SUPERVISOR_M0`–`M6` 等；原日志未并入四类，本报告不擅自重判 |
| **合计 `.md`** | **169** | 与顶层 `.md` 总数一致 |

其他顶层文件：

- 非 `.md` 共 42 个：`.json` 27、`.py` 3、`.txt` 12（其中原日志分类脚本枚举了 41 个非 `.md`，未枚举 `acceptance-first.txt` 1 个；27+3+11=41，另加该文件合计 42）。
- 目录：顶层 57 个子目录；全目录文件 5,902；`runs/` 以外 3,393。
- 分类方法为原日志的文件名前缀/关键词归类 + 抽查边界报告标题；**不重跑盘点，不改变原日志计数**。

### 1.2 `reports/data_factory/runs/` Store 清单与文件数（仅目录结构计数）

`reports/data_factory/runs/` 顶层无文件；18 个目录及子目录文件数如下（全部来自原日志结构计数，未读取 Store 内容）：

| 目录（相对 `reports/data_factory/runs/`） | 文件总数 | 子目录 / 顶层分布 |
|---|---:|---|
| `bidirectional-recovery-20261225/` | 83 | artifacts 78；顶层 5 |
| `bidirectional-recovery-20261225-entry-02/` | 75 | artifacts 72；顶层 3 |
| `bidirectional-recovery-20261225-entry-03/` | 80 | artifacts 76；顶层 4 |
| `bidirectional-recovery-20261225-entry-04/` | 18 | artifacts 16；顶层 2 |
| `l2-ndt-20261222/` | 141 | D 39、N 30、T 39、frozen_projections 6、shared-L1 25；顶层 2 |
| `lw-d-production-smoke-20261225/` | 32 | private 3、store 28；顶层 1 |
| `lw-d-production-smoke-20261225-r2/` | 47 | private 3、store 43；顶层 1 |
| `lw-d-trial10-20261225/` | 176 | private 11、store 164；顶层 1 |
| `lw-d-trial10-20261225-rerun1/` | 279 | private 11、store 267；顶层 1 |
| `lw-ndt-20261223-entry-01/` | 11 | D 1、N 1、T 1、frozen_projections 1、shared-L1 6；顶层 1 |
| `lw-ndt-20261224-entry-02/` | 63 | D 15、N 19、T 15、frozen_projections 2、shared-L1 11；顶层 1 |
| `lw-ndt-20261224-entry-03/` | 70 | D 21、N 19、T 15、frozen_projections 2、shared-L1 11；顶层 2 |
| `lw-ndt-20261224-entry-04/` | 158 | D 37、N 39、T 36、frozen_projections 6、shared-L1 35、source_sidecars 4；顶层 1 |
| `lw-ndt-20261224-entry-05/` | 18 | D 1、N 8、T 1、frozen_projections 1、shared-L1 6；顶层 1 |
| `lw-ndt-20261224-entry-06/` | 87 | D 27、N 19、T 27、frozen_projections 2、shared-L1 11；顶层 1 |
| `lw-ndt-20261224-entry-07/` | 174 | D 37、N 41、T 50、frozen_projections 6、shared-L1 35、source_sidecars 4；顶层 1 |
| `trial7-comprehensive-20261227/` | 997 | offline-export-supplement-20261227 5、private 23、store 962；顶层 7 |
| **合计** | **2,509** | 与 `reports/data_factory/runs/` 总文件数一致 |

补充定位（仅目录/文件名，不展开内容）：

- `trial7-comprehensive-20261227/` 顶层 7 个文件为 `supplement_audit_final.json`、`supplement_budget_audit_final.json`、`supplement_budget_roles_result.json`、`supplement_budget_scoring_result.json`、`supplement_export_consumption.json`、`supplement_l3_attribution.json`、`supplement_live_result.json`。
- `trial7-comprehensive-20261227/offline-export-supplement-20261227/` 为 5 个文件；`store/` 为 962 个文件；`private/` 为 23 个文件。

### 1.3 `eight_views` / `layered_admission` 相关代码与测试清单

代码（核心与直接相关）：

| 文件 | 关键符号 / 角色 | 行数 |
|---|---|---:|
| `data_factory/eight_views.py` | `derive_training_views`、`sample_views`、`expand_views`、`view_to_task_record`、`export_layered_views`、`audit_offline_export`、`LAYER_FOR_VIEW`、`DEFAULT_TASK_VERSIONS`、`_source_versions` | 1,970 |
| `data_factory/layered_admission.py` | `VIEW_TYPES`、`ADMISSION_STATES`、`ADMISSION_TRANSITIONS`、`DEFAULT_LAYER_POLICIES`、`admit_layered_view`、`admit_layered_views`、`LayeredAdmission`、`scan_training_input` | 813 |
| `data_factory/training_admission.py` | `admit_view`、`build_view_source_index`（被 `layered_admission` 复用） | 652 |
| `data_factory/training_consumption.py` | `OfflineByteTokenizer`、`build_chat_example`、`verify_example`、`TinyBigramModel`、`consume_export_directory` | 613 |
| `data_factory/dataset_export.py` | `export`（显式 `offline_only=True` + `layered_admission` 分支）、`groups`、`FEATURES` | 317 |
| `data_factory/trace_capture.py` | `VIEW_REQUIRED_FIELDS`、`VIEW_RECORD_KIND`、`record_view`、`view_record_digest` | 1,343 |
| `data_factory/real_repo_fim.py` | `build_condition_variants`、`verify_fim_sample`、`assign_groups`、`to_view_record_row` | 2,063 |
| `data_factory/trial7_manifest.py` | 综合 manifest、`verify_role_task`、`stage_primitive_proposal`、`_build_budget_plan` | 1,195 |
| `data_factory/trial7_runner.py` | `run_trial7`、`SchoolSoftAssessor`、`_run_independent_roles`、`_run_data_consumption`、`_mode_accounting` | 1,285 |

测试（原日志 `grep -rln` 直接命中 9 个文件；测试方法数为只读定向补查）：

| 测试文件 | 测试方法数 | 说明 |
|---|---:|---|
| `tests/test_eight_views_admission_6.py` | 11 | 八视图派生、L0–L3 分层准入、离线导出与消费主测试 |
| `tests/test_real_repo_fim.py` | 11 | 固定源 FIM、历史父子对、来源许可与同组隔离 |
| `tests/test_real_repo_teacher_5b.py` | 9 | 真实仓库教师侧接线、completion 三栏、四条件与负对照 |
| `tests/test_view_lineage.py` | 18 | view-lineage 记录与受信导出 gating |
| `tests/test_chain_promotion_export.py` | 21 | 链式晋升/导出门禁 |
| `tests/test_role_queue.py` | 8 | 角色队列/claim/恢复与预算 |
| `tests/test_lw_d_ledger_candidates.py` | 5 | 账本与候选记录 |
| `tests/test_l2_ndt_lw_entry.py` | 13 | L2 NDT / lw 投影入口 |
| `tests/test_d2_pilot.py` | 6 | D2 pilot 对照 |
| **直接命中合计** | **102** | 9 个文件 |
| `tests/test_trial7_fix_supplement.py` | 9 | 额外相关：评分隔离、completion 三栏、独立角色补验与反馈闭环（TRIAL7_FIX_SUPPLEMENT §9） |

## 2. 提案 §7.3 五桶分类

§7.3 原文迁移顺序（`docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md`）：“先做只读库存并按缺因分桶，抽取旧 Trial7 的 FIM、精确/非精确 completion、L2 错引用及一对恢复记录作金样；重放旧投影，再写新派生，逐项比较原文摘要、可见事实、计划、标签、证据和监督区间。……按旧版可用、仅重投影、待复验、需重采、隔离五桶报告样本数和实际 token 成本。”

| 桶 | 归入依据（§7.3 / 报告 / 代码） | 当前可得数量（拿不到写未统计） |
|---|---|---|
| **旧版可用** | §7.3 “Profile 修正了未触及规则：凭规则依赖索引证明无影响后沿用；缺依赖索引则复验”“无需重调教师”。旧版离线口径下已通过独立验证且暂未发现语言事实/泄漏问题的记录可先回放沿用 | Trial7 旧离线准入 **16 条**（真实模型 9：`GROUNDING=6`、`REASONING=3`；原有 FIM 7）。其中按 §7.3“旧 FIM 只有 fixed_source_integrity”需补独立测试，FIM 7 条转入待复验；旧版可直接沿用候选暂为 **9 条**。其他 run 逐样本数**未统计**；正式训练可用 **0 条**（正式导出关闭、`training_eligible=false`） |
| **仅重投影** | §7.3 “序列化、短 ID 无损映射、模板或 tokenizer：重投影、重算引用/掩码，校验往返与可见语义”“无需；若截断丢失关键上下文，先恢复原文” | Trial7 **81** 个派生视图（真实模型 74 + 原有 FIM 7）及 **16** 条离线导出/消费行可先重放重投影；其中 65 条阻断视图仍须按待复验处理，重投影本身不提升准入。全库逐样本需重投影数**未统计**（需逐条读 Store/导出记录；本单 runs/ 只列结构计数） |
| **待复验** | §7.3 “旧 FIM 只有 fixed_source_integrity，或 completion 仅有 exact：从原快照还原候选，补独立测试。无判据留池”“编译器、依赖、目标、规则或验证器变化：按影响范围重新构建、测试和准入”“缺 profile 或旧默认 Python：由当时 blob、配置、解释器记录重建并附来源，歧义则挂起”“Profile 修正未触及规则但缺依赖索引则复验” | Trial7 **65** 个 blocked 视图（`UNKNOWN=44`、`REJECTED=10`、`FAILED=6`、`PENDING=5`）；Trial7 真实仓库 L3 归因 **12** 个候选（8 个原 FAIL→UNKNOWN、2 个原 gap→UNKNOWN、2 个闭环新候选→UNKNOWN，全部 official UNKNOWN）；Trial7 FIM 固定源 **7** 视图需补独立测试；缺 profile/旧默认 Python 的逐条数**未统计**（需逐条读 Store/导出记录）；其他 17 个 run 的样本级数量**未统计** |
| **需重采** | §7.3 “提示泄漏、私有答案混入或任务契约变更：受污染的模型决策须重采”“新增必需行为判断且无法由旧记录唯一恢复：冻结旧版原意，生成新任务版本；只重采确实缺失的 L1/L2/L3”“Primitive 状态变化…需要重新选行为或改变原决策时仅重跑相应角色” | 已证因泄漏/污染/契约变更必须重采的已发布样本 **0 条**（Trial7 22/22 `leak_clean=true`、`leaked_tasks=[]`、`training_eligible=true` 命中 0；正式导出关闭）。潜在需新 run 重采：Trial7 L2 role `lw-t7:role-l2-primitive-plan` **1 题**（模型 Schema 错误，若未来仍需合格 L2）；LW-NDT 提示词/Runtime 交接变量变更按报告须新 run，数量**未统计** |
| **隔离** | §7.3 “提示泄漏、私有答案混入或任务契约变更：撤回受影响发布行，重建干净公开输入并按组复核”“Primitive 状态变化、Provider 撤销：按绑定反查并隔离”；§7.1 正式出口要求 Runtime 自动字段、工具结果、私有参考、非目标角色及 prompt 的损失掩码为零 | 已证因泄漏/污染隔离的已发布样本/视图 **0 条**（Trial7 最终审计 22/22 `leak_clean=true`、`leaked_tasks=[]`、`canary_present=false`）；Trial7 65 个 blocked 视图属于未准入而非污染隔离，分开计。`source_mismatch_isolation_20261222/` 有 **4** 个隔离相关文件，样本数**未统计**；Store quarantine 条数**未统计**（未读 Store 内容） |

### 2.1 五桶归入依据与证据位置

1. **旧版可用**
   - `reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md` §8.2：离线准入/导出 `admitted=16`（真实模型 9 + 原有 FIM 7）、`blocked=65`、`audit.ok=true`、`issues=[]`、`rows=16`、`formal_export=false`、`training_eligible=false`；真实模型准入按类型 `GROUNDING=6, REASONING=3`。
   - `reports/data_factory/EIGHT_VIEWS_ADMISSION_6_20261227.md` §3：`ADMITTED` 仅表示离线验证导出准入；`training_eligible=False`、`formal_export_allowed=False`、`formal_admission="unchanged"`。
   - `reports/data_factory/BIDIRECTIONAL_RECOVERY_ACCEPTANCE_20261225.md`：4 个真实运行目录（256 文件）、阶段 1 离线 22/22、阶段 2 累计真实 HTTP 36/60、DeepSeek 6/10；逐样本数未统计。

2. **仅重投影**
   - §7.3 第 1 行原文（见上表）；`reports/data_factory/EIGHT_VIEWS_ADMISSION_6_20261227.md` §2：八视图 `INTERACTION / GROUNDING / REASONING / IMPLEMENTATION-FIM / REVERSE_TRANSLATION / RECOVERY / DELIVERY / REVIEW-PREFERENCE`；`data_factory/eight_views.py::derive_training_views` 原文为 `"""Read existing Store records and derive all eight training-view families."""`，只读派生、不写 Store。
   - `reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md` §8.1：最终派生 **81** 视图（真实模型 74 + 原有 FIM 7）；§8.3：消费 **16** 行（chat 9 / FIM 7）、总 token 285,344、监督 token 23,443。
   - 重投影需校验往返与可见语义；Trial7 阻断 65 条属于证据未过闸，不能靠重投影变成准入。

3. **待复验**
   - `reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md` §8.2：65 blocked = `UNKNOWN` 44（`verification_not_executed=44`）、`REJECTED` 10（`missing_independent_verification_evidence=10`）、`FAILED` 6（`verification_failed=6`）、`PENDING` 5（`missing_independent_verification=5`）。
   - 同报告 §4.1–4.2：`_CompletionReconstructionRunner.run` 把 completion 拆为 `syntax_parse`、`exact_source_reconstruction`、`functional_correctness`；`functional_correctness` 因离线 bundle 无独立行为 oracle 返回 `UNKNOWN`；原 8 个 L3 `FAIL` 复验均为 `UNKNOWN`、`negative_sample=false`；原 2 个 `queryable` L3 gap 仍 `UNKNOWN`；归因记录 `trial7-l3-attribution:336c992989c4e6ff729961e52d2abe520645e97adb13317cbadfdcb84003d9fb` 含 12 个候选（8 + 2 + 2）。
   - `reports/data_factory/EIGHT_VIEWS_ADMISSION_6_20261227.md` §3：L3 层 `fixed_git_snapshot` / `fixed_source_integrity` 只允许固定 Git 源完整性；候选模型输出仍要求独立验证。故 Trial7 FIM 7 个固定源视图按 §7.3 需补独立测试。
   - 缺 profile / 旧默认 Python：`data_factory/eight_views.py::_source_versions` 在 `versions` 缺失或不完整时回落到 `{"profile": "python-3.12:r3", ...}`（第 88 行）；`data_factory/lightweight.py::resolve_type_ref` 第 540–553 行和 `_kind_domain` 第 626–634 行写死 `python-3.12:r3`；`data_factory/protocol_assembly.py::assemble` 第 59 行写 `profile='python-3.12'`。逐条缺 profile 数量**未统计**。
   - 其他旧 run（`lw-ndt-20261224-entry-01`–`07`、`l2-ndt-20261222`、`lw-d-trial10-20261225`、`...-rerun1`、`lw-d-production-smoke-20261225{,-r2}`）如规则/验证器/提示词变化均须按影响范围复验；样本级数量未统计。

4. **需重采**
   - `reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md` §6.1/A5：最终审计 `leak_audit.clean=true`、`tasks=22`、`leaked_tasks=[]`、`canary_present=false`、`training_eligible_audit.clean=true`、`true_records=[]`；`priority_label` 补审 `clean=true`、`hits={}`、`answer_hits={}`。已证需重采 **0 条**。
   - 同报告 §A3：`lw-t7:role-l2-primitive-plan` 复跑仍 `FAILED`，`error.category=SCHEMA_ERROR`、`details.code=BEHAVIOR_PLAN_GOAL_REF`、`details.field=$.goal_ref`、`details.actual=root`；未改冻结 schema/verifier，未触发 DeepSeek。若未来要取得可用 L2 结果，需新 run/新预算重采（当前保留原 `FAILED`，不计 PASS/负样本）。
   - `reports/data_factory/LW_NDT_EFFECT_L3_ATTRIBUTION_20261224.md` 与 `LW_NDT_ENSURE_ATTRIBUTION_20261224.md`：修改 L2 提示词或 Runtime 交接变量必须新版本/新 run，不能追改 `entry-02`/`entry-04` 原始输出；该“新版本重采”范围的数量**未统计**。

5. **隔离**
   - `reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md` §6.1/A5：最终审计 `leak_audit.clean=true`、`leaked_tasks=[]`、`canary_present=false`；`training_eligible=true` 命中 0；正式导出关闭。因此**已证隔离的已发布样本为 0**。
   - `data_factory/trace_capture.py::record_view` 原文：`a missing parent or a mismatched parent/artifact digest is isolated in the Store quarantine channel instead of the raw channel`（`reports/data_factory/LW_F_TRACE_EXPORT_20261223.md` §证据索引）；`data_factory/training_admission.py::admit_view` 原文：`missing parent/license/contamination evidence ... produce explicit rejection reasons`。Store quarantine 条数**未统计**（未读 Store 内容）。
   - `data_factory/layered_admission.py::scan_training_input` 拒绝 Runtime 装配、未来信息、验证答案、评价原文与目标泄漏字段；负对照在 `tests/test_eight_views_admission_6.py`（`runtime_assembly_leak / future_information_leak / verification_answer_leak / evaluation_text_leak / target_leak`）。
   - `reports/data_factory/source_mismatch_isolation_20261222/` 目录结构：4 个文件（`README.md`、`cp_longest_common_run_correction.json`、`cp_safe_relative_correction.json`、`isolation_manifest.json`）；样本/条目数量**未统计**（未读文件内容）。
   - Trial7 65 条 blocked 视图为未准入/证据未过闸，不是污染隔离；不在隔离桶重复计数。

### 2.2 已得实际 token 成本（§7.3 要求，能取到的部分）

| 实验 / 报告 | 实际 token（provider usage / 离线消费） | 证据 |
|---|---|---|
| Trial7 原运行 | 学校 qwen 333,904（prompt 293,670 / completion 40,234，trace 内 68 次）；评分成功 2 次另 6,276；DeepSeek 36,204（30,644 / 5,560） | `TRIAL7_LIVE_20261227.md` §2 |
| Trial7 追加补跑 | 学校新增 10 次合计 55,838（prompt 50,210 / completion 5,628）；累计学校 85/90、DeepSeek 6/10、HTTP 93/120 | `TRIAL7_FIX_SUPPLEMENT_20261227.md` 追加 A4 |
| Trial10 首轮 | 全量 77,025（qwen 65,632 + DeepSeek 11,393） | `TRIAL10_LIVE_20261225.md` 结论段 |
| Trial10 修复重跑 | 全量 133,663（qwen 127,237 + DeepSeek 6,426） | `TRIAL10_FIX_RERUN_20261225.md` 结论段 |
| LW-NDT entry-04 | `global_committed=111,716`（SHARED-L1 19,012、N 48,206、D 21,196、T 23,302） | `LW_NDT_ENTRY04_RESULT_20261224.md` |
| Trial7 离线训练消费 | total tokens 285,344；supervised tokens 23,443（离线字节 tokenizer，不是教师调用成本） | `TRIAL7_FIX_SUPPLEMENT_20261227.md` §8.3 |
| 双向恢复及各 LW-NDT 其余 entry | **未统计**（原日志未汇总；需打开对应运行报告/摘要，本单不读 Store 内容） | — |

## 3. P0-01b 金样候选路径（只给路径，不展开内容）

| 金样类型 | 文件 / Store 路径 | 定位说明（不展开内容） |
|---|---|---|
| **Trial7 FIM** | `reports/data_factory/real_repo_fim_20261226/offline_bundle.json`；`configs/real_repo_fim_20261226.json`；`configs/real_repo_teacher_20261227.json`；`reports/data_factory/TRIAL7_MANIFEST_20261227.json`；`reports/data_factory/runs/trial7-comprehensive-20261227/`（`store/`、`private/`、`offline-export-supplement-20261227/`）；`reports/data_factory/TRIAL7_MANIFEST_PREP_20261227.md`；`reports/data_factory/REAL_REPO_FIM_PIPELINE_20261226.md`；`reports/data_factory/REAL_REPO_TEACHER_5B_20261227.md` | `offline_bundle.json` 为 3 个 FIM 固定源样本 / 2 个 history pair / 4 个条件变体的离线 bundle；Trial7 manifest 含 1 个真实仓库 completion + 4 个 FIM 条件任务；Store 仅按目录计数读取（997 文件） |
| **精确 / 非精确 completion** | `reports/data_factory/runs/trial7-comprehensive-20261227/store/`；`reports/data_factory/runs/trial7-comprehensive-20261227/supplement_l3_attribution.json`；`.../supplement_audit_final.json`；`.../supplement_live_result.json`；`reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md` §4.1–4.2；`data_factory/real_repo_teacher.py::_CompletionReconstructionRunner`；`tests/test_real_repo_teacher_5b.py`；`tests/test_trial7_fix_supplement.py` | 精确/非精确 completion 候选在 Trial7 Store 原始记录；8 个原 L3 FAIL、2 个 gap 与 2 个闭环候选的归因在 `supplement_l3_attribution.json`；固定源在 `real_repo_fim_20261226/offline_bundle.json` |
| **L2 错引用** | Trial7 角色 L2：`reports/data_factory/runs/trial7-comprehensive-20261227/store/`、`reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md` §5/A3、`.../supplement_budget_audit_final.json`；LW-NDT effect：`reports/data_factory/LW_NDT_EFFECT_L3_ATTRIBUTION_20261224.md`、`reports/data_factory/runs/lw-ndt-20261224-entry-04/`；LW-NDT ensure：`reports/data_factory/LW_NDT_ENSURE_ATTRIBUTION_20261224.md`、`reports/data_factory/runs/lw-ndt-20261224-entry-02/`；规则/旧归因：`reports/data_factory/L2_LIGHTWEIGHT_PLAN_20261221.md`、`reports/data_factory/L2_EXPRESSION_FIXES_20261222.md`、`reports/data_factory/L2_ATTRIBUTION_RETRIEVAL_20261221.md`、`reports/data_factory/L2_ATTRIBUTION_RETRIEVAL_20261221.json` | Trial7 `goal_ref` 错引用在 Store 原始轨迹；LW-NDT effect/ensure 引用缺口在对应 Store 的 `D/`、`T/`、`N/`、`shared-L1/` 与 `experiment_summary.json`；原 `/tmp/minari-df-l2-ablation-20261221` 在盘点时已不存在，仅保留报告/JSON |
| **一对恢复记录** | `reports/data_factory/BIDIRECTIONAL_RECOVERY_ACCEPTANCE_20261225.md`；`reports/data_factory/runs/bidirectional-recovery-20261225/`、`...-entry-02/`、`...-entry-03/`、`...-entry-04/`（各 `artifacts/`）；Trial7：`reports/data_factory/runs/trial7-comprehensive-20261227/`（`store/`、`supplement_export_consumption.json`、`supplement_live_result.json`）；Trial10：`reports/data_factory/runs/lw-d-trial10-20261225/`、`...-rerun1/`；冒烟：`reports/data_factory/runs/lw-d-production-smoke-20261225/`、`...-r2/` | 双向恢复 4 个目录共 256 文件，报告含五类恢复证据路径；Trial7 派生 RECOVERY 视图 24 条（见 supplement_export_consumption.json）；所有 Store 仅列目录结构计数，未读内容 |

## 4. 预检发现的问题（证据位置）

### 4.1 缺父提交

- **要求**：提案 §9.1 P0-01 原文：“保存只读基线、错误引用样例、四类任务和八视图清单；**缺父提交须在预检报出**；历史记录摘要不变”。
- **代码路径**：
  - `data_factory/real_repo_fim.py::_direct_parent`（约 106–117 行）原文：`raise FIMReject("missing_parent_commit", "child commit has no first parent", child_commit=child_commit)`；随后 `_require_commit(parent, "parent_commit")`。
  - `data_factory/real_repo_fim.py::_history_pair`、`history_function_sample`、`history_region_samples` 均校验 `actual_parent != parent_commit`；`data_factory/real_repo_teacher.py` 的 `build_*` / `verify_task_oracle` 同样核对父提交。
  - `data_factory/trace_capture.py::record_view` 原文：`a missing parent or a mismatched parent/artifact digest is isolated in the Store quarantine channel instead of the raw channel`（`reports/data_factory/LW_F_TRACE_EXPORT_20261223.md` §证据索引）。
  - `data_factory/training_admission.py::admit_view` 原文：`missing parent/license/contamination evidence ... produce explicit rejection reasons`。
- **测试**：`tests/test_real_repo_fim.py`（11 项）含错误父提交拒绝（`not_direct_parent`；`REAL_REPO_FIM_PIPELINE_20261226.md` §10 “错误父提交拒绝”）。
- **当前状态**：Trial7 FIM 的 child commit `86d6afd97999cd4150d23081ca6d7d33fff1426f` 的父提交 `69be281de87e30b7323b537cf3c37edb4fdfd2e1` 在本地存在（git 只读检查）；日志中未发现已存在的缺父提交样例。P0-01 预检必须显式输出缺失父提交（不得静默当作根提交或自动补空）。

### 4.2 缺 profile 记录

- **要求**：提案 §7.3 原文：“缺 profile 或旧默认 Python｜由当时 blob、配置、解释器记录重建并附来源，歧义则挂起｜缺证先补证，禁止用新模型推测历史”；§7.2 要求 `profile / build` 字段组（语言、语言版本、`profile_id`、revision、规则摘要、adapter、编译器/运行时精确版本、目标三元组、关键开关、依赖锁/解析图、隔离镜像摘要）；§0 第 1 条：“先固定项目快照、语言配置与证据引用。缺项必须可追溯，不能猜。”
- **代码证据**：
  - `data_factory/eight_views.py::_source_versions`（约 74–95 行）要求源视图 `versions` 含 `mode/profile/template/policy/catalog/code` 六项；当源视图无 `versions` 或任一项缺失/为空时，直接返回内置默认：
    ```python
    return {
        "mode": "eight-views/0.1",
        "profile": "python-3.12:r3",
        ...
    }
    ```
    即历史记录缺 profile 时会被默认 Python profile 掩盖，而不是预检报缺。
  - `data_factory/language_view.py::LANGUAGE_PROFILE_ID`（第 21 行）：`LANGUAGE_PROFILE_ID = str(python_profile.PROFILE.get('id') or 'python-3.12')`，缺 id 时回落 `python-3.12`。
  - `data_factory/real_repo_teacher.py:1716` 的 `"profile": "real-repo-fim-teacher-v0.1"` 与 `data_factory/real_repo_fim.py:1817` 的 `"profile": "real-repo-fim-source-v0.1"` 属于来源/教师侧 profile，不能替代语言/构建 profile 绑定。
- **数量**：逐条缺 profile 的记录数**未统计**（需逐条读取 Store/导出记录；本单不允许读取 Store 内容细节）。

### 4.3 默认 Python 绑定

- **要求/风险**：提案 §0 第 1 条原文：“**语言身份会丢失。** 类型表缺项时能回落到 Python，导出时也有 Python 默认值。先固定项目快照、语言配置与证据引用。缺项必须可追溯，不能猜。” §1.1 亦指出 `behavior_proto/profile.py` 固定读取 `python-3.12.json`，`data_factory/lightweight.py` 内置回落写死 `python-3.12:r3`。
- **代码证据（本单只读核对）**：
  - `data_factory/eight_views.py::_source_versions` 第 88 行：`"profile": "python-3.12:r3"`（默认版本字典）。
  - `data_factory/lightweight.py::resolve_type_ref` 第 540–553 行：`if ref in builtin: return dict(domain='python-3.12:r3:' + builtin[ref], type={'builtin': builtin[ref]})`；`ty_unknown` 返回 `domain='python-3.12:r3:dynamic'`；`ty_list_` / `ty_optional_` 前缀同样写死 `python-3.12:r3`。
  - `data_factory/lightweight.py::_kind_domain` 第 626–634 行：`if 'builtin' in kind: return 'python-3.12:r3:' + str(kind['builtin'])`；list/optional/unknown 同样写死。
  - `data_factory/protocol_assembly.py::assemble` 第 59 行：`bundle = dict(version='prototype-0.2', profile='python-3.12', bcs=bcs, bir={fid: rows}, source_map={})`。
  - `data_factory/l2_ndt_experiment.py:2333`：`bcs = lw.project_bcs(l1_for_view, {'scope': 'ndt', 'profile': 'python312r3'})`。
- **预检要求**：非 Python 目标不得经这些路径自动绑定 Python profile；P0-02 的“非 Python 空类型表、伪 profile、同名异目标、旧默认四组拒绝”（提案 §9.1）需要这些位置作为阻断/拒绝证据；缺 profile 或来源歧义必须显式挂起，不能默认回落。

### 4.4 其他预检发现（与 §7.3 / P0-01 相关）

- **completion 缺独立功能 oracle**：`data_factory/real_repo_teacher.py::_CompletionReconstructionRunner` 原文 `"no independent behavioral oracle supplied for completion reconstruction"`；`TRIAL7_FIX_SUPPLEMENT_20261227.md` §4.2：8 个原 L3 FAIL 复验为 `UNKNOWN`、`negative_sample=false`；§12 说明这是能力缺口，不能重采补 oracle、不能把 UNKNOWN 当负样本或 PASS。
- **Trial7 L2 角色模型 Schema 错误未修**：`lw-t7:role-l2-primitive-plan` 复跑 FAILED，`goal_ref=root`、`BEHAVIOR_PLAN_GOAL_REF`；`TRIAL7_FIX_SUPPLEMENT_20261227.md` §5/A3；未改冻结 `layered_harness` / `l2_behavior_plan` schema 与 verifier。
- **旧 L2 消融原始 Store 已不存在**：`reports/data_factory/L2_ATTRIBUTION_RETRIEVAL_20261221.md` §1.1 曾记录原始 Store `/tmp/minari-df-l2-ablation-20261221/`；原日志只读检查 `ls -d /tmp/minari-df-l2-ablation-20261221` 返回 `No such file or directory`。目前仅保留 `L2_ATTRIBUTION_RETRIEVAL_20261221.md` 与 `.json`，P0-01 固定旧证据前需确认是否另有备份或记录为缺失。
- **视图覆盖缺口（非实现错误，需在清单中明示）**：`TRIAL7_FIX_SUPPLEMENT_20261227.md` §8.1：最终 81 视图按类型 `INTERACTION=2, GROUNDING=18, REASONING=14, IMPLEMENTATION-FIM=23, REVERSE_TRANSLATION=0, RECOVERY=24, DELIVERY=0, REVIEW-PREFERENCE=0`；`REVERSE_TRANSLATION`/`DELIVERY`/`REVIEW-PREFERENCE` 为 `NOT_RUN`，原因是无生产逆向来源、Runtime 确定性交付非模型生成、无双方独立 PASS 的偏好样本。
- **资格与正式导出红线**：全量 raw/候选/评价/样本/视图保持 `training_eligible=false`、正式导出关闭（`TRIAL7_FIX_SUPPLEMENT_20261227.md` §6.1/A5、§8.2；`EIGHT_VIEWS_ADMISSION_6_20261227.md` §4）；P0-01 回放与 P0-01b 金样不得触碰正式导出或历史记录摘要。

## 5. 续写与边界声明

- 本报告的数据盘点由 **qwen** 完成（日志 `/tmp/df-p001a.log`）；qwen 完成盘点后在写报告时工具调用 EOF；本报告由 **ds 依日志续写整理**。日志缺失的少量数字/路径（代码行数、测试方法数、LW-NDT 报告对应 Store 路径）仅做了只读定向补查，未重跑盘点。
- 本单**未修改任何代码、测试、配置或 `TODO.md`**；**未调用任何真实模型 API**；未读取 `.env` 或任何密钥文件；未改动任何历史记录摘要。
- 未执行 `git add`、`git commit`、`git push`；`git status` 只新增本报告文件；既有未跟踪项 `docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/` 保持未动。
