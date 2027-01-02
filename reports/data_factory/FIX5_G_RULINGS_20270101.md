# 修复单⑤ C3 G-01..G-12、九项裁决与 R3 隔离

2027-01-01 · 基线 `3bc5a75` + 修复单①②③④未提交改动 · main 工作树 · 零真实教师调用 · 未暂存、未提交、未推送

## 结论

**开发证据结论先行。** 本单已在 `main` 工作树接通 G-01..G-11 的离线/受守卫机制与探针证据；G-04/G-05 的 live FIM、正式 AI Review/G4 与安装、G-12 的真实执行均在**边界内不可关闭**并明确转交 D5/⑥。R3 未验证需求已从正式排名、选择、采样/修订驱动中隔离，只保留 AUXILIARY 分数。九项裁决均有实现落点与正/反例；P-01/NE:D-01 已核对并由本单补齐相关接线，NE:D-13 的受信血缘登记/推导仍按边界登记。所有探针、变异与定向测试只是实现者开发证据，不宣称 CA/核心验收通过，不打开正式生产或训练。

## 边界与依据

- 设计依据：`docs/research/CORE02_ROLE_CONTRACT.md`、`docs/research/SCHEMA_RESPONSIBILITY.md` 的「2027-01-01 裁决登记（修复单①）」，以及 `reports/data_factory/C3_MIGRATION_COMPLETENESS_20270101.md` §8 的 G-01..G-12 与修复单④转交。
- 固定边界保持：`training_eligible=false`、`production_enabled=false`、`formal_export=false`；冻结 BIR v0.2/BCS v0.1/Primitive v0.2/Validator/coverage 口径不改；零真实教师调用；未读密钥文件；未切代理节点。
- 实现者探针与变异仅计开发证据；独立验收归⑥，真实执行/试生产前置归 D5。

## 本单改动清单（本单增量）

- 新模块：`data_factory/failure_attribution.py`（L3-D06 可信归因/独立诊断）、`data_factory/legacy_entries.py`（G-10 固定模板边界与生产拒绝，`ensure_not_production` 在未显式传 `argv` 时读取 `sys.argv[1:]`）。
- 计量与预算：`node_rounds.py`（`node_round_metering`、`settle_invocation(..., metering=...)`）、`recursive_runtime.py`（保留 provider/estimated metering 与 byte proxy）、`recursive_production.py`（`normalize_token_usage` 回写）。
- 多候选/C4/R3/对账：`recursive_scoring.py`（`run/verify/ranked/choose/reconcile`）、`recursive_production.py`（`_scoring_batch`、L1/L2/L0 接入、`frozen_requirements`）、`scoring_material.py`（`checked_pair` 同 task_id）、`node_export.py`（R3 AUXILIARY/decision_eligible、旧行 quarantine）。
- FIM/AI Review/来源许可：`recursive_primitives.py`（`implementation_feedback`、`ai_review_candidate`、`promote_reviewed`）、`recursive_production.py`（Mock oracle/root check 注入、`_source` 调 `training_admission.admit_view` 与 `production_policy.decide`、`fim_source_context`）。
- 规则/旧入口/Schema：`task_constructor.py`（`checked_rules` 入站 schema/gate）、`role_schema.py`、`recursive_runtime.py`（`RoleResponseSchemaError.category`、`REJECTED.category`）、21 个固定模板/研究入口的 `BOUNDARY`/生产拒绝接线。
- 九项裁决：`role_schema.py`、`l2_reasoner.py`（RR:D-03/R-D03/L2 投影）、`root_verification.py`、`l3_composition.py`（L3-D14/L3-D07）、`failure_attribution.py`（L3-D06）、`l1_decomposer.py`（L1-D03）、`l0_recovery.py`/`recursive_production.py`（L0-D05 核对并保留③实现）。
- 测试与证据：`tests/test_node_export.py`、`tests/test_l3_composition.py`、`tests/test_recursive_scoring.py`、`tests/test_l2_reasoner.py`、`tests/test_recursive_production.py`；`reports/data_factory/runs/fix5-20270101/` 探针、变异、SQLite/wire/JSONL 工件与定向日志；`FIX4_FD20809_20270101.md` 仅填实定向终局占位。

## ④证据收尾

- 最终定向常模：`reports/data_factory/runs/fix4-20270101/final-targeted-normal.log`（26 项，9 通过、9 失败、8 错误，退出码 1）。
- 最终定向 `-O`：`reports/data_factory/runs/fix4-20270101/final-targeted-optimized.log`（26 项，9 通过、9 失败、8 错误，退出码 1）。
- 较宽定向 `-O` 因额度中断未形成终局，已由最终定向替代并登记；④探针与变异证据未重跑、未改写结论。

## G-01..G-12 逐项处置表

| ID | 处置（已实现 / 边界内不可关闭 / 非缺陷） | 机制证据与确证 | 未验证范围/归属 |
|---|---|---|---|
| G-01 | 已实现 | `node_rounds.py::NodeRounds.settle_invocation` 新增 `metering` 分支，写入 `node_round_metering` 表并按 `budget_tokens` 结算；`recursive_production.py::ProductionRuntime._call_metering` 用 `normalize_token_usage` 返回 `"token_source"`、`"estimated_fields"`、`"budget_tokens"`，缺失 usage 由 `prompt_text`/`completion_text` 估算并标 `estimated=true`；`recursive_runtime.py::_call` 同时保存 `byte_proxy` 与 `metering`，`diagnostic_receipt` 校验 `"NodeRounds budget does not match provider metering"`。探针 `g01-metering`：有 usage 时 `budget_tokens=16`、`byte_proxy=407`、`token_source=response`、预算 `used_tokens=16`；缺 usage 时 `token_source=estimated`、`estimated=true`、`provider_usage=null`、预算结算为估算值 103。 | 真实 tokenizer/多后端真实 usage 样本未验证；真实预算/付费行为仍为 D5/独立验收。 |
| G-02 | 已实现 | `recursive_scoring.py::run` 增加 `verify`/`same_action`/`required_checks` 与 `decision_eligible`；`recursive_production.py::_local_candidate` 的 L2 动作集合扩为 `("ask","propose","plan","behavior","bind","stop","typed_hole")`，L3 保留 `implement`；`ProductionRuntime._initial_split` 与需 L1 确认的 `_local_split`（契约修订）走 `_scoring_batch`；L2 非确认 `propose` 的候选即 L2 动作批本身，不另开 L1 批；L0 `_recovery_decision`（lookup/observation_ref/clarify/stop）也走同批路径，无静默动作排除。探针：`g02-l1-batch`（L1 初拆进入 C4_BATCH/SCORE/CHOICE）、`g02-l2-actions`（ask/propose/stop/typed_hole 四个受守卫动作均进入 C4_BATCH/SCORE/CHOICE）、`g03-l0-batch`（L0 clarify 进入 C4_BATCH/SCORE/CHOICE）。 | plan/behavior/bind 的既有 C4 路径保留；模型对某些动作的候选仍需 Runtime 硬门禁（如 atomic `propose` 要求撤回），这是门禁而非静默缩小覆盖；真实教师多候选未验证。 |
| G-03 | 已实现 | 同一 `recursive_scoring.run` 在通用批路径上统一产生 `C4_CANDIDATE/C4_SCORE/C4_CHOICE/C4_FEEDBACK/C4_REVERIFIED/C4_EXPOSURE/C4_SELECTED`；`recursive_scoring.scoring_input` 对 L1/L0 增加 requirements/constraints/requested_fact/question/observation 等公开投影键；Quality/Alignment 两视图独立评分、低分触发样本/修订，`ranked` 硬性要求 `verification == "PASS"`。探针 G-02/G-03 + `r3`（R3 不触发采样/修订）+ `g07-reconcile`（事件对账）。 | L1 修订的完整受守卫发布路径沿用①既有探针；真实评分调用与多模型稳定性未验证（D5/⑥）。 |
| G-04 | 边界内不可关闭 | 离线接线已实现：`ProductionRuntime.__init__` 仅允许 Mock 下注入 `fim_oracle`/`root_independent_check`；`recursive_primitives.py::implementation_feedback` 将 `fim_oracle` 结果、`root_check`、`source_inheritance_ref/source_refs/license/exclusion_matches` 写入 FIM 反馈；`ProductionRuntime._independent_root_check` 记录 `ROOT_INDEPENDENT_CHECK`。探针 `g04-fim`：L3 FIM 经 Mock 跑至 `VERIFIED`，hidden oracle PASS、root check PASS、来源继承存在、L3 请求含 `frozen_requirements`。 | 真实 FIM runner、真实 Git/隐藏 oracle、真实触发与来源审核为 D5 门禁；不宣称 G-04 关闭。 |
| G-05 | 边界内不可关闭 | 离线正式调用路径已接通：`recursive_primitives.py::ai_review_candidate` 经 Runtime `_call(purpose="primitive_review")` 发起受守卫 AI Review（`TeacherCall` 使用 `PRIMITIVE_REVIEW_SCHEMA`），`promote_reviewed(..., ai_review_ref=...)` 将审查记录纳入晋升历史并在 Reusable 交接写明 `formal_admission="AWAITING_EXTERNAL_APPROVAL"`、`installation="NOT_RUN"`、`retrieval_visibility="NOT_PUBLISHED"`、`execution="NOT_RUN"`。探针 `g05-ai-review`：自动/受守卫调用、评审记录、Verified→Reusable 证据链与 handoff 全部核对，handoff 带 `ai_review_ref`。 | G4 准入是用户决定，安装/可见性/执行保持 NOT_RUN/AWAITING_EXTERNAL_APPROVAL；真实 AI Review/G4 为 D5/用户门禁。 |
| G-06 | 已实现 | `ProductionRuntime._source` 要求 `license_evidence_ref/contamination_evidence_ref/permission_receipt_ref`，调用 `training_admission.admit_view`（manifest 记录 `license_evidence`/`contamination_evidence`/`exclusion_table_sha256`）并调用 `production_policy.decide(..., production_enabled=False)`，返回 `training_admission_reasons`、`production_policy_code`、`source_admission_ref`；`ProductionRuntime.fim_source_context` 与 `implementation_feedback` 将 Runtime 的 license/source_inheritance_ref/exclusion 结果继承给 FIM 候选。探针 `g06-source-gate`：正向 `PRODUCTION_CLOSED` 且 `training_admission_reasons=[]`；伪造 denied license evidence 在 HTTP 前拒绝（wire=0）。 | 真实许可/污染/隐私来源审核与正式训练资格仍 D5；没有读密钥或外网。 |
| G-07 | 已实现 | `recursive_scoring.py::reconcile` 校验每批唯一 `C4_CHOICE` 的 `candidate_id` 与 `choose()` 期望及 `basis`、必需 `C4_SELECTED`/`C4_EXPOSURE` 集合、`C4_FEEDBACK` 与 `C4_REVERIFIED` 关系、`C4_SELECTED` 为 CHOICE 经接受修订的可达后代；`scoring_material.checked_pair` 要求 Alignment 反事实两侧同 `task_id`；`recursive_production._project_teacher` 对根 L3 注入 `frozen_requirements`。探针 `g07-reconcile`：合法批次 17 个 C4 事件/3 候选；改 `basis` 拒绝、删 CHOICE 拒绝、Alignment 跨 task 拒绝；`g04-fim` 验证根 L3 请求有 frozen_requirements。 | 独立 Store 全量四路对账归⑥/D2/D4；当前为受守卫 Mock 与合成对照。 |
| G-08 | 已实现 | `recursive_primitives.py::research_rows` 每行新增 `"nomination_event_refs"`（来自 call 的 C5 links），与 `retrieval_evidence_ref` 同文件落盘；`call_links` 保持 retrieval/nomination 与原始 response/decision 对账。探针 `g08-retriever`：独立 JSONL 1 行，`nomination_event_refs` 非空且逐项等于 receipt call 的 C5 扩展。 | 主库真实 Retriever 调用/多轮 nomination 仍未真实执行；独立验收归⑥。 |
| G-09 | 已实现 | `task_constructor.py::checked_rules` 对入站 `rules`/`version` 做 closed schema 与常量 gate（`RULES_SCHEMA`/`VERSION_SCHEMA`）；`construct` 校验 `distribution`/显式 `rules`/`version`，`start_offline` 校验 accepted result 的 `rules`/`version`，`expansion_plan` 校验 report 入站规则；`distribution_report` 输出 `version` 与 `rules`。探针 `g09-rules`：三处错误入站均 `CannotConstruct`，合法 report/plan 保留规则。 | 真实 C7 扩量运行/真实构造不在本单范围；上层工单 Schema 仍按既有 C7 约束。 |
| G-10 | 已实现 | 新增 `legacy_entries.py::FIXED_TEMPLATE_ENTRIES/legacy_boundary/reject_production/ensure_not_production`，21 个固定模板/研究模块统一 `BOUNDARY.source_kind="fixed_template_control"`；19 个带 `main` 的入口在解析前拒绝 `--production`/`--formal-export`（`argv=None` 时校验 `sys.argv[1:]`），3 个程序化入口（`real_repo_teacher`、`teacher_experiment_v013`、`repair_teacher`）拒绝 `production=True`；`rd09_trial`/`expansion_trial`/`real_repo_teacher` 的 CLI 与 runner 拒绝已补齐；`recursive_production.LEGACY_TEMPLATE_ENTRIES` 接入同一注册表；`node_export._finalize_row` 对无来源标记的旧 RD-10 行赋 `fixed_template_control`、行级 `quarantine_reasons=["fixed_template_control"]`，`_outcome_label` 优先 quarantine，manifest/consumer 增加 `formal_training_admitted=false` 与 scope separation。探针 `g10-legacy`：21 个模块标签齐全、19 个 CLI 与 3 个程序化拒绝均发生在 HTTP 前（wire=0）；受守卫 Runtime 旧入口拒绝；`test_node_export` 25 项含旧行 quarantined 回归。 | C1 #20–#25 独立管线按其原边界保留，不伪装成固定模板；旧历史包及正式血缘登记仍归数据治理/⑥；真实试生产入口未启用。 |
| G-11 | 已实现 | `recursive_runtime.py::RoleResponseSchemaError` 带 `category="PROTOCOL_SCHEMA"`；`_call` 把普通角色 `validate_output` ValidationError 转为该异常；`step` 在 `REJECTED` 事件写入 `category=self._failure_category(error)`，`diagnostic_receipt` execution_path 保留 category。探针 `g11-schema`：非法 `bind` 回包终态 UNKNOWN，`REJECTED.category == "PROTOCOL_SCHEMA"`。 | 历史 trial7 `FAILED` 汇总没有细分字段，按原记录保留，不伪造回填（映射边界见 C3 §3.1）；真实异常样本未验证。 |
| G-12 | 边界内不可关闭 | 只读核对 `reports/data_factory/runs/`（历史运行与 SQLite）并确认：本单全部新增 `recursive_tasks` 仅来自 `runs/fix5-20270101/evidence-*` 的离线探针 Store，历史真实 `runs/` 没有新 `ProductionRuntime` 归档；真实教师调用/真实新样本/正式导出保持 0/false。D5 前置清单仍含真实教师独立决策与预算、P-01 完整跨节点验证、正式 FIM/AI Review/G4/InstallationRegistry、来源许可、C7 live 派生和模板隔离的正式入口审查。 | 本单零真实调用，不关闭 G-12；转交 D5 与⑥独立验收。 |

## 九项裁决落点表

| 裁决 | 实现落点（文件/符号） | 探针证据 | 未验证范围 |
|---|---|---|---|
| RR:D-03 | `role_schema.py::_L2_INITIAL_FACT_V2/l2_input_v2`、`l2_reasoner.py::_projection`（首轮-only、`binding_ref` 校验）、`recursive_production.py::_initial_facts`（仅最小权限 L2 项目缓存、冲突留缺、版本绑定） | `rrd03-facts`：首轮 L2 请求含 `initial_facts` 且不含旧/未授权事实；伪造 `graph_revision+1` binding 拒绝为 `initial fact version binding is stale or mismatched`。 | 真实教师首轮事实恢复/工具来源未验证；独立 CA-05 归⑥。 |
| R-D03 | `role_schema.py::_L1_INHERITS/decomposition_proposal`、`l2_reasoner.py::_validate_parts` 与 `l2_reasoner.py::_validate_l2_parts_v2`（支持显式 duty/purpose，唯一依赖 Runtime 展开） | `rulings-structural.R-D03`：两义务使用同一 inherited port 且无 duty/purpose 时拒绝 `"ambiguous inherited dependency requires duty and purpose"`；零覆盖拒绝 `"inherited dependency input has no check coverage"`；显式映射产生真实 producer/edge/purpose。 | 复杂多层继承与真实教师提案未执行；CA-03/08 独立复核归⑥。 |
| L3-D14 | `root_verification.py::verify_root` 产生 `root_obligations`（原始义务 ID 精确聚合、AND/OR、PASS/FAIL/UNKNOWN、checks/children）；`recursive_runtime.py::_root_verification_basis` 对非 PASS 原义务拒绝；`l3_composition.py::_create_order_in_tx` 删除文本首匹配，只按 `obligation_id` 映射并写 `mapping_basis="exact_obligation_id"` | `g01-metering` 根回执 `root_obligations` 均 PASS 且带原 ID；`g07-l3-d07` 验证唯一 OR/未选 OR/精确 ID；旧 `test_l3_composition` 逐项改 fixture 为 ID 映射后通过。 | 真实深层多节点根回执、f03 根路径仍归⑥/D2；不宣称 CA-03/06 通过。 |
| L2-D18 | `recursive_scoring.py::ranked/choose`（独立 PASS 硬门禁、Alignment→Quality→candidate_id 确定性策略、R3 不进入 ranked；`revise_is_better` 只在双方 ranked） | `r3-isolation`：`choice_control` 选择 R0 低分候选而拒绝 R3 高分；FAIL 高软分 `ranked=None`；同分按 candidate_id 确定性；未选 `negative_sample=false` 由既有 C4 探针/测试保持。 | 真实多候选教师选择/批准策略未验证；R3/R0 混合真实采样归⑥。 |
| L0-D05 | ③ `recursive_production.py::respond/_verify_clarification_rebind` 与 `l0_recovery.py::_wake_reviewed` 既有路径；本单复核未回退 | 重绑定探针落盘 `evidence-l0d05/rebind`，日志 `l0d05-rebind.log`：`VERIFIED`，10 calls/10 responses/6 queue work；旧请求影响核验、权限复查与 rebind 记录保留。 | 真实外部工具/多执行器/权限撤回未验证；③与⑥继续复核。 |
| L3-D06 | 新增 `failure_attribution.py::attribute_failure`（可信来源→L3/L2/L1/L0/Runtime；AI Review/未知来源→独立 DIAGNOSTIC）；`l3_composition.py` 本地/组合失败写 `FAILURE_ATTRIBUTED`，`recursive_runtime.step` 未归因拒绝写 `FAILURE_ATTRIBUTION` 不默认 L1；AI Review 只作 advisory | `rulings-structural.L3-D06`：`local_check` behavior→L2，`l3_output_contract`→L3，`ai_review`→role None/`DIAGNOSTIC` 且 `advisory_ai_review_dispatched=false`。 | 真实失败归因/独立反证链与 CA-04/08 由⑥独立验证。 |
| L3-D07 | `l3_composition.py` 组合按实际义务/依赖闭包选贡献，`contributions` 记录 nodes/closure/excluded，未选 OR 不承担产物/义务，共享仅真实端口依赖+授权证据；`original_obligations` 精确 ID | `g07-l3-d07`（组合测试并落 Store）与 `targeted` 的 `test_l3_composition` 断言未选 OR excluded、写冲突/越权/错版本拒绝；②原有门禁保留。 | 真实共享授权/多 L3 工件/独立组合 oracle 未验证；CA-05/06/08 归⑥。 |
| R-D06 | ① `_atomicity_credential`/`_apply` 入口保留；本单 `recursive_runtime._assess_direct` 与 `ProductionRuntime.assess_direct` 支持 Runtime 独立评估、缺证 UNKNOWN、不强制拆分；`_initial_split` 记 `ATOMICITY_EVIDENCE_MISSING`/`ATOMICITY_ASSESSED`/`ATOMICITY_CREDENTIAL` | `rd06_direct`：缺证时 UNKNOWN 且无 GRAPH_REVISED；独立评估全真时 VERIFIED、有 `ATOMICITY_ASSESSED` 与 `ATOMICITY_CREDENTIAL`。 | 真实独立评估者/四项充分性政策与 CA-01/03/06 独立复核归⑥/D5。 |
| L1-D03 | ① `check_atomicity_withdrawal` 保留；本单新增 `l1_decomposer.AtomicityWithdrawalPolicy`（预批准 `auto_withdraw`、当前 binding、独立 `REFUTED` 证据与历史保留），并保留默认未授权拒绝 | `rulings-structural.L1-D03`：合法批准+REFUTED 生成 `atomicity_withdrawal` 并能通过检查；无批准实例仍报 `"authorized atomicity withdrawal is unavailable"`；同探针 `replan`：普通原子拆分被 `"trusted atomic node requires authorized withdrawal before decomposition"` 拒绝，撤回后提交被 ACCEPTED，图 revision 1→2，根 `is_atomic=false`、目标变更为 `"Revised atomic root goal"`、`children=["leaf"]`。 | 真实独立复核/政策绑定/跨节点撤回恢复未验证；CA-03/04/05 归⑥。 |
| P-01（①核对） | ① `root_verification.py::verify_root` 现行图/原约束/原义务闭包；本单增加 `root_obligations` 汇总，所有原始义务非 PASS 不签根回执 | `g01-metering`、`g04-fim`、`g07-reconcile` 根回执核对；①历史探针保留 | f03 旧断言仍按既有记录；独立复核归⑥。 |
| NE:D-01（④核对/本单补齐） | ④ `node_export.py` role/1 来源隔离/审查摘要/受守卫读回保留；本单补旧 `export_node_views` 行级 quarantine、manifest `formal_training_admitted=false`、consumer `formal_training` fail-closed 与旧 fixture 迁移 | `targeted-final-normal.log` 的 `test_node_export` 25/25；`g10-legacy` 旧模板标签/拒绝 | 正式训练消费仍关闭；⑥独立复核授权服务/真实样本。 |
| NE:D-13（④核对/边界登记） | ④ `LineageIndex.row_errors` 与 `consume_rows` 对 trusted component/history 冲突 fail-closed；本单旧 fixture 提供可信组件/历史索引并验证旧行不越过隔离；组件推导/历史用途注册仍需受信外部台账 | `test_node_export` lineage fixture、`g07-reconcile`/`g10-legacy`；④原定向日志保留 | **边界内不可关闭**：真实跨来源血缘登记/发放与历史包迁移归 D5/⑥，不能以 fixture 索引冒充生产登记。 |

## R3 未验证需求隔离

- 实现：`data_factory/recursive_scoring.py::ranked` 对 `"requirement_level" == "R3"` 直接返回 `None`；`run` 将 `decision_eligible = requirement_level != "R3"` 写入批次/候选，R3 不再触发 `C4_CONDITION` 采样条件、不回写 `C4_FEEDBACK`/`C4_REVERIFIED`，只保留两个视图的评分/曝光/选择审计记录。`choose` 的正式候选只从 `ranked` 非空的已验证候选产生，并以 `(alignment, quality, candidate_id)` 确定性排序；未选候选继续保留且 `negative_sample=false`。
- 导出：`data_factory/node_export.py::export_recursive_scoring` 对 R3 的所有 SCORED 视图写 `label_status="AUXILIARY"`、`decision_eligible=false`，不产生可训练/正式 Alignment 标签。
- 探针（`evidence-normal-final7/r3-isolation.json` 与 `evidence-optimized-v7/r3-isolation.json`）：R3 低分受守卫任务终态 `VERIFIED`，原始调用恰为 3 次（初始 L2 + Quality + Alignment），无 `C4_FEEDBACK`/`C4_REVERIFIED`，条件理由为 `requirement_level_auxiliary_only`；Alignment 导出 1 行且 `label_status=AUXILIARY`。策略对照 `choose([r3_high, r0_low])` 选中 `candidate:r0`，`ranked(r3_high)=None`，FAIL 高软分候选 `ranked=None`，同分按 candidate_id 确定性选择。

## 受守卫入口离线探针与原始工件

- 受守卫场景入口为 `ProductionRuntime`（`httpx.MockTransport` 或受守卫离线注入）与 `Test` 假教师；裁决结构对照另直接通过组件 API/Test 夹具运行；均零真实教师调用、零网络、零密钥读取。场景遍历：G-01 计量、G-02 L1/L2 动作矩阵、G-03/L0 批、G-04 FIM、G-05 AI Review/晋升、G-06 来源门禁、G-07 C4/对齐反事实、G-08 Retriever、G-09 C7 规则、G-10 旧入口隔离、G-11 Schema 分类、R3、RR:D-03、R3/R-D03/L3-D14/L3-D06/L1-D03 结构探针与 R-D06 直接评估；另含③的 L0-D05 `rebind` 受守卫复测。
- 常模最终全场景：`reports/data_factory/runs/fix5-20270101/evidence-normal-final7/summary.json`（各 `g0*.json`、`r3-isolation.json`、`rrd03-facts.json`、`rd06-direct.json`、`rulings-structural.json`）；`-O` 对应 `evidence-optimized-v7/summary.json`（断言已用显式 `require()`，不依赖 Python `assert`）。
- 原始对账材料：每个场景的 `*-wire.json` 保存实际 Mock HTTP `request/response` 及内容摘要引用，`stores/<scenario>/index.sqlite` 与 `artifacts/` 保存 SQLite 工单、轮次、事件、HTTP 台账、原始响应和内容工件；`*-diagnostic.jsonl` 与 `*.rows.jsonl` 保存隔离诊断回执/审计行；`g08-retriever.jsonl` 保存独立 Retriever 行；`g05-ai-review.json` 保存晋升/交接链；`evidence-l0d05/rebind/` 与 `l0d05-rebind.log` 保存 ③ 重绑定证据。
- 关键对账数字（常模；`-O` 同结构通过）：G-01 `reported` 预算 16/byte 407、`missing` 估算 103/byte 407；G-04 hidden oracle/root check 均 PASS 且 L3 请求含 `frozen_requirements`；G-05 handoff `AWAITING_EXTERNAL_APPROVAL/NOT_RUN/NOT_PUBLISHED/NOT_RUN`；G-07 合法批 17 个 C4 事件/3 候选，三类篡改（basis/缺 CHOICE/跨 task 对齐）均拒；G-08 1 行、1 个 nomination ref 与 call C5 逐项相等；G-09 三处错误入站均拒；G-10 21 个模块标签、19 个 CLI 与 3 个程序化 production 拒绝、受守卫 Runtime 拒绝且 wire=0；G-11 `REJECTED.category=PROTOCOL_SCHEMA`；R3 3 次调用、无反馈修订；L0-D05 `VERIFIED/10 calls/10 responses/6 queue work`；L1-D03 `replan` 普通拆分被拒、批准 REFUTED 撤回后 ACCEPTED（图 rev 1→2、根 `is_atomic=false`、`children=["leaf"]`）。
- 独立复核：以上全部为实现者离线开发证据，原始请求/响应/Store/导出行需由⑥在独立样本、授权和 Store 上复验，不计 CA 通过。

## 定向双模

最终冻结源码后的相关定向串行双模（51 项，范围：`test_node_export`、`test_recursive_production` 关键入口/计量/来源/旧模板/缺路由、`test_recursive_primitives`、`test_recursive_scoring` 关键 C4/R3、`test_l3_composition` 组合/OR/回流/重放、`test_l1_decomposer`、`test_l2_reasoner`、`test_role_schema`、`test_task_constructor`）：

| 模式 | 结果 | 耗时 | 日志 |
|---|---:|---:|---|
| 常模 `python -B -m unittest ... -v` | Ran **51**，**50 通过**，**1 失败**，**0 错误**，**0 跳过** | 223.121s | `reports/data_factory/runs/fix5-20270101/targeted-final-normal.log` |
| `-O` `python -B -O -m unittest ... -v` | Ran **51**，**50 通过**，**1 失败**，**0 错误**，**0 跳过** | 222.047s | `reports/data_factory/runs/fix5-20270101/targeted-final-optimized.log` |

- 唯一保留失败（两模式同项、非本单引入）：`tests/test_recursive_production.py::ProductionEntryTests.test_c6_missing_information_remains_unknown_without_authorized_fact`，原断言 `runtime.run(task) == "UNKNOWN"`，实得 `"WAITING"`。这是修复单③ F-D2-01 将缺信息恢复改为持久 `ROOT_CLARIFICATION`/`WAITING` 后保留的旧断言，已有③报告登记；本单没有改该断言，也没有放宽或追认其为通过。
- 补充较宽常模回归（非双模）：`targeted-normal.log`，**173 项，172 通过，1 失败（同一旧断言）**，0 错误/0 跳过；覆盖 9 个相关测试文件；未跑全量 460 项。未运行 D1/D2 独立套件或过期 `verify_release.py`；`git diff --check` 通过，冻结目录无差异（见下）。
- **本单无新增失败**；所有失败均已按归属登记。定向与探针只作开发证据，不替代⑥独立验收。

## 变异结果

六类变异均采用进程内独立场景，只在临时源码副本替换目标锚点，运行后恢复原字节。完成 G-10 补全、L1-D03 replan 探针与红线措辞清理后，按最终源码复跑：常模 `reports/data_factory/runs/fix5-20270101/mutation-normal/mutations.json` 6/6 `rejected`，`-O` `mutation-optimized-v2/mutations.json` 6/6 `rejected`，每个 `restored_byte_equal=true` 且当前源码 SHA-256 与 `original_sha256` 逐项一致。早期一次 `-O` 运行因探针使用 Python `assert` 被 `-O` 忽略而出现空过，已改为显式 `require()` 并以 `mutation-optimized-v2` 重跑，旧空过记录不追认为有效变异证据。

| 变异 | 目标文件/门禁 | 判红结果（常模 / `-O`） |
|---|---|---|
| R3 重新进入正式排名 | `recursive_scoring.ranked` 去掉 R3 返回 None | 均 `rejected`，探针 `probe_r3_isolation` 失败 |
| 去掉 C4_CHOICE basis 校验 | `recursive_scoring.reconcile` 去掉 `basis != expected_basis` | 均 `rejected`，`probe_g07_reconcile` 失败 |
| 绕过旧入口标签/生产拒绝 | `legacy_entries.reject_production` 改为返回 | 均 `rejected`（`probe_g10_legacy` 退出码 2/1） |
| 切断 FIM 来源许可继承 | `implementation_feedback` 将 `source_context={}` | 均 `rejected`，`probe_g04_fim` 失败 |
| R-D03 歧义取首项 | `role_schema.decomposition_proposal` 多 duty 时取 `witnessed[0]` | 均 `rejected`，`probe_rulings_structural` 失败 |
| 移除 L1-D03 撤回凭证门禁 | `l1_decomposer.check_atomicity_withdrawal` 提前返回 | 均 `rejected`，`probe_rulings_structural` 失败 |

## 对 BIR/BCS 机制的改动

**无 BIR/BCS 机制改动。** 未修改 `behavior_proto/`、`schemas/`、Primitive v0.2、Validator、认证/证据/coverage 口径；`git diff --check` 无错误。所有新增输出保持 `training_eligible=false`、`production_enabled=false`、`formal_export=false`。

## 测试与 fixture 改动清单

仅因 G-06/④新门禁及本单显式 ID 规则迁移夹具，不跳过用例、不放宽断言：

- `tests/test_recursive_production.py::ProductionEntryTests.grant`：增加 `license_evidence_ref`、`contamination_evidence_ref`、`permission_receipt_ref` 三个受审证据工件；既有来源/责任断言不变。
- `tests/test_l3_composition.py`：`original_obligations` 由文本字符串改为精确 `{"obligation_id": ..., "requirement": ...}`；OR 场景只提交实际被选中贡献的产物并新增 `contributions.unselected_or_excluded == ["slow"]` 断言；原 `original-obligation:Missing requirement` 证据定位改为精确 ID `original-obligation:missing`。未删除任何原有门禁断言。
- `tests/test_recursive_scoring.py::add_pairs`：Alignment 反事实的 `other` origin 改用同一 task_id（仅变需求文本），与新 `checked_pair` 同 task_id 门禁一致；其余评分/未选/未标负断言不变。
- `tests/test_node_export.py`：`NodeExportTest.setUpClass` 向消费者提供逐行摘要授权与 `LineageIndex`（组件+历史切分）；旧 RD-09 固定模板行改为断言行级 `quarantine`、`fixed_template_control` 原因及 `positive_count=0`（同时保留分母/层数/对账/血缘断言）；验证/破坏性测试使用 `_synthetic_positive_row` 合成已审阅自主行，仍逐项断言原错误码；T20 的 quarantine 计数改为整批 r6 行数（更强，而非放宽）。
- `tests/test_l2_reasoner.py::test_l1_continuation_feedback_reads_bound_proposal_and_check_artifacts`：将 fixture 的 `work_item_id` 改为 `NodeRounds` 实际计算的 `node-round:<digest>`，使 L1 validator binding 与①绑定规则一致；原断言不变。

## 未验证范围与转交⑥/D5

- **未运行**：全量常模/`-O` 460 项、D1/D2 独立套件、过期 `verify_release.py`、真实教师/FIM/AI Review、正式导出/训练。仅运行相关定向与离线探针；不把定向结果写成核心验收通过。
- **G-04**：live FIM runner、真实 Git/隐藏 oracle、真实触发与来源审核仍 D5；**G-05**：G4 用户准入、安装/可见性/执行、真实 AI Review 仍 D5/用户门禁；**G-12**：历史 `runs/`（除本单 fix5 证据外）29 个运行目录、55 个 `index.sqlite` 中 `recursive_tasks` 行数为 0，真实执行仍 0。
- **NE:D-13**：本单把消费端 LineageIndex/旧 fixture 接线复核并隔离旧行，但跨来源组件推导与历史用途台账仍需受信外部登记服务，不能以探针索引冒充正式血缘。
- **⑥**：在独立样本、授权与 Store 上复核 CA-01..CA-09；保留既有 f03/旧反馈断言边界，不追认历史失败。
- **冻结与工作树**：未改 `behavior_proto/`、`schemas/`、`configs/`、`data_factory/scorer.py`、`data_factory/adapters/validator.py`、`data_factory/common/schema.py`；未读 `.env` 或密钥；未暂存、提交、推送；所有探针保持 `training_eligible=false/production_enabled=false/formal_export=false`。
