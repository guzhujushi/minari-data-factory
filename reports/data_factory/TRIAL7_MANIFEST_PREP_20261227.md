# 工单 7 备料：综合试生产 manifest 离线准备（2026-12-27）

## 结论（先行）

**工单 7 备料已完成离线设计与 MockTransport 全链路演练；未发起任何真实 API 调用，未付费调用，未读取/打印密钥值，未 commit、未 push。**

- 综合 manifest 已产出：`reports/data_factory/TRIAL7_MANIFEST_20261227.json`（60K，公开内容，不含私有隐藏用例/参考实现/Oracle）。
- **总 digest：`6a3dd0587cdfb0a0e1bdf7cabb15f6e7569d9ceadb213bf242a40c9ce9597d29`**。该 digest 待用户批准后才允许真实调用；当前代码入口在未批准时于 HTTP/Store 之前拒绝（`trial7_runner.run_trial7` 与 `trial7_runner.main` 均如此）。
- 综合覆盖 22 个任务：2 个无缺口基线 + 10 个端到端/双向恢复（复用本地自编 trial10）+ 5 个独立角色任务（L0×2、L1、L2 Primitive 使用/提案、L3）+ 5 个真实仓库/FIM 任务（1 个真实仓库补全 + FIM 四条件）。
- 预算按学校 qwen HTTP 模式分账：**单候选 39、多候选 17、恢复 10、评分 9，合计 75 次逻辑调用**；DeepSeek 修复上限 10（预期 0，单独记账）；429 退避与预算上限已写入 manifest。学校额度按历史 trial10 用量估算约 **0.32M token 等效**（学校免费额度/限流阈值未证实，启动前须由用户确认）。
- 硬门槛与质量门槛草案已写入 manifest（终局率、轨迹完整、0 泄漏、`training_eligible=false`、`qwen3.8-27b` 模型守卫、digest 匹配、预算、无 Primitive 副作用、离线消费；严格首过与分层统计口径）。
- 离线 MockTransport 全链路演练通过：75 次 qwen Mock HTTP、0 次 DeepSeek、0 真实 API；22 个任务全部有终态；真实仓库 15 个 work item / 30 个候选全部独立验证 PASS；9 次 4b 评分、4 个偏好/优化样本；八视图派生 77 个视图、27 个离线准入/导出/消费行，`audit.ok=true`、`formal_export=false`；9 项硬门槛全部 `true`。
- 冻结路径 diff 为空；`configs/` 未改；正式导出保持关闭；`chain` 仍 `admitted=false`，M7 仍 BLOCKED。`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/` 未改动、未纳入。

## 1. 范围、基线与边界

- 基线：`f733c6a`（工单 6/7 八视图、分层准入与训练消费 PASS）。
- 工单：工单 7 备料——综合试生产 manifest 离线准备。只设计/准备 manifest、digest、预算、门槛草案与离线演练；真实调用须用户先批准 digest。
- 边界：
  - 零真实 API、零付费调用；演练全部经过 `httpx.MockTransport`。
  - 所有任务、候选、评价、样本、视图与导出记录 `training_eligible=false`；正式训练导出关闭。
  - 不修改冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / Validator / Scorer / coverage / 冻结 Schema / `configs/`。
  - 不克隆外部仓库、不联网、不开启付费路由；学校模型守卫保持 `qwen3.8-27b`。
  - 仅复用既有入口：`teacher_batch.run_batch` → `lw_d_batch.run_batch_lane`、`layered_harness.LayeredRuntime`、`real_repo_teacher.run_real_repo_teacher`、`eval_feedback_4b`、`eight_views`、`layered_admission`、`training_consumption`。

## 2. 改动清单

| 文件 / 符号 | 改动与原文证据 |
|---|---|
| `data_factory/trial7_manifest.py`（新增） | 综合 manifest 构造、任务定义、覆盖矩阵、预算、门槛草案、digest、preflight 与写文件 CLI。`build_trial7_manifest` 原文：`"Build the comprehensive public manifest and store private task material in vault."`；`trial7_manifest_digest` 用临时 vault 计算确定性 digest；`write_manifest` 写入后回读并校验 `digest(parsed) == digest(manifest)`。 |
| `data_factory/trial7_runner.py`（新增） | 全链路离线/受守卫入口：`run_trial7` 原文 `"Run the comprehensive trial-7 rehearsal through existing entries."`；`SchoolSoftAssessor` 复用学校 `NDTRoleProducer` HTTP 路径做 4b 评分；`_run_independent_roles`、`_run_scoring_feedback`、`_run_data_consumption`、`_mode_accounting`、`Trial7PostBudget`；`main` 为需要 `--approved-digest` 的真实入口，未批准在 HTTP/Store 前返回 `BLOCKED`。 |
| `data_factory/lw_d_batch.py::_validate_private_job`（修改 1 行） | 允许无缺口基线任务不携带 `recovery_sources`：原文 `or (job.get('requires_gap') is not False and not job.get('recovery_sources'))`；trial10/smoke 任务仍为 `requires_gap=True`，校验语义不变。 |
| `data_factory/lw_d_role_worker.py::LwDRoleWorker.__init__`（修改 1 行） | 允许本地自编新来源类型进入现有队列：原文 `'local_authored_trial7'` 加入允许集合（原 `local_authored_smoke` / `local_authored_trial10` 保留），仍要求 `training_eligible is False` 与 `license == 'local_authored_internal'`。 |
| `tests/test_trial7_manifest_prep.py`（新增） | 3 项离线验收：manifest 覆盖/来源/digest/预算/门槛/公开边界；隐藏用例参考过/桩被拒；MockTransport 全链路演练与 digest 门禁。 |
| `reports/data_factory/TRIAL7_MANIFEST_20261227.json`（新增） | 公开 manifest 文件（60K）；digest 见上；不包含 canary、隐藏用例、参考实现或私有 Oracle。 |
| `reports/data_factory/TRIAL7_MANIFEST_PREP_20261227.md`（新增） | 本报告。 |

### 2.1 关键符号与原文引用（核验路标）

| 结论 | 文件 + 符号 | 原文引用 |
|---|---|---|
| manifest 公开内容与私有材料分离 | `data_factory/trial7_manifest.py::build_trial7_manifest` | `"Build the comprehensive public manifest and store private task material in vault."` |
| 全链路入口可跑且不构造真实客户端 | `data_factory/trial7_runner.py::run_trial7` | `"Run the comprehensive trial-7 rehearsal through existing entries."` |
| 无缺口基线允许无 `recovery_sources` | `data_factory/lw_d_batch.py::_validate_private_job` | `or (job.get('requires_gap') is not False and not job.get('recovery_sources'))` |
| 独立角色核验权威 | `data_factory/trial7_manifest.py::verify_role_task` | `kind='trial7-role-independent-verification'`、`authority='independent_validator'` |
| Primitive 提案只走 pending 通道 | `data_factory/trial7_manifest.py::stage_primitive_proposal` | 调用 `behavior_plan.stage_plan_proposals`；演练断言 `available_for_bind=false`、`installed=false` |
| 学校 qwen 模式分账 | `data_factory/trial7_manifest.py::_build_budget_plan` | `school_http_logical_by_mode=dict(single_candidate=..., multi_candidate=..., recovery=..., scoring=..., total=...)` |
| DeepSeek 修复单列 | `data_factory/trial7_manifest.py::_build_budget_plan` | `deepseek_repair=dict(provider='deepseek', model=EXPECTED_REPAIR_MODEL, expected_calls=0, max_calls=repairs_cap, ...)` |
| 429 退避策略 | `data_factory/trial7_manifest.py::_build_budget_plan` | `http_429_policy=dict(min_interval_seconds=7.5, max_transport_retries=2, rate_limit_backoff_seconds=15, backoff_cap_seconds=60, ...)` |
| 硬门槛草案键集 | `data_factory/trial7_manifest.py::_build_gates_draft` | `terminal_rate`、`trace_completeness`、`zero_leak`、`training_eligible_false`、`model_guard`、`digest_match`、`budget`、`no_primitive_side_effect`、`offline_consumption` |
| MockTransport 演练 | `tests/test_trial7_manifest_prep.py::test_mocktransport_full_chain_rehearsal_no_real_api` | `httpx.MockTransport(handler)`；`run_trial7(..., approved_manifests=[manifest_digest], fixture_transport=True)` |

## 3. 综合覆盖矩阵、任务来源与去重

### 3.1 覆盖矩阵（manifest `coverage` + `task_families`）

| 覆盖要求 | 任务 / 配置 | 数量与证据 |
|---|---|---|
| 无缺口普通题补基线 | `lw-t7:clamp_percent-baseline`、`lw-t7:normalize_tag-baseline` | 2 题；`requires_gap=false`、`requires_recovery=false`、`gap_stage='none'`；冻结公共契约已完整给出；演练中 `first_pass_verified=true`、`gap_requested=false`。 |
| 端到端 | `lw-t7:*` 基线 2 题 + 复用 trial10 10 题 | 12 个 lw/0.1-D 作业，全部 `route='lw/0.1-D'`、`training_eligible=false`。 |
| 双向恢复 | trial10 10 题（L1 3 / L2 4 / L3 3，含 1 个非预置） | 10 题全部 `requires_recovery=true`；演练中 10/10 `recovery_observed=true`。 |
| 独立角色任务（L0–L3 各至少 1） | `role-l0-reply`、`role-l0-delivery`、`role-l1-contract`、`role-l2-primitive-plan`、`role-l3-patch` | L0 2 题、L1/L2/L3 各 1 题；各自投影通过 `layered.validate_role_projection`；参考输出通过角色独立验证、桩输出被拒。 |
| 多候选比较（N=2–3 高价值状态） | lw-d：`lw-t10:currency_code-l3-gap:L2:initial` N=3；`lw-t10:status_rank-l1-gap:L3:initial` N=2。真实仓库：5 题 × L1/L2/L3 共 15 个状态 N=2。 | `manifest.task_families.*.decision_sampling` 仅含合法采样参数（`candidate_count/temperature/top_p/seed`）；lw-d 多候选状态均不在该任务缺口角色上（避免恢复调用复用同键）。演练 lw-d `best_of_n` 逻辑调用 2、返回候选 5；真实仓库 30 候选全保留。 |
| 评分反馈 | `stages.scoring_feedback.candidates` | 9 个候选：lw-d 多候选 3+2=5，真实仓库 `sufficient_information` L2 2、`queryable` L2 2；4b 评分 9 条；真实仓库两组偏好/优化样本 4 条；软分不作门禁，`admission.status='NOT_ADMITTED'`。 |
| 真实仓库补全 | `real-repo:completion:fim:cp-join-type` | 固定本地仓库 `local:behavior-prototype@35c4364c838eac805326fbc3355f35d9cff12f34`；`source_kind=fixed_local_git_repo`；`license.decision=local_authored_offline_only`、`formal_training_allowed=false`；`contamination.status=not_matched`。 |
| FIM 四条件 | `real-repo:completion:history-join-type:{sufficient_information,queryable,cache_invalidated,tool_unavailable}` | 4 个条件任务全部来自同一固定父子提交源；四类可见性/缓存/工具不可用字段逐项校验；目标文本不进入任何公开投影。 |
| Primitive 使用/提案 | `lw-t7:role-l2-primitive-plan` | legacy `l2_behavior_plan` 使用已授权 `demo.clean`（`primitive_ref`）并提交 `collection.remove_preserve_order` 的完整 `primitive_suggestion`；经既有 `stage_plan_proposals` 进入 `Candidate`/`pending`，演练断言 `available_for_bind=false`、`installed=false`、`primitive_promotions=[]`。 |
| 数据消费闭环 | `stages.data_consumption` | `derive_training_views(..., fim_samples=fim_bundle)` → `export_layered_views(offline-only)` → `audit_offline_export` → `consume_export_directory`；演练 77 个派生视图、27 个准入/导出/消费行；7/8 视图 READY，`REVERSE_TRANSLATION` 因本 manifest 不含生产逆向来源而诚实保持 `NOT_RUN`。 |

### 3.2 任务来源合法性与去重

- 本地自编任务（基线、独立角色、trial10）：`source_kind` 分别为 `local_authored_trial7` / `local_authored_trial10`，`license='local_authored_internal'`；无外部来源、无第三方许可义务。
- 真实仓库/FIM 任务：固定本地 Git 来源 `local:behavior-prototype`，固定提交/父子提交从 `configs/real_repo_fim_20261226.json`、`configs/real_repo_teacher_20261227.json` 读取；`license` 为 `local_authored_offline_only`，`formal_training_allowed=false`，`training_eligible=false`；无克隆、无联网。
- 去重：22 个任务 ID 两两不同；与 `configs/c1_first_batch_manifest.json` 的 C1 任务 ID/target、`H1`–`H20` 保留标识无交集；新本地自编任务的函数名与 trial10 函数名无交集；同源 FIM 条件任务沿用既有的 `source_group_id`/`supervision_key`/`split` 分组，不新增独立监督计数。
- 公开边界：`canonical(manifests)` 不含 `hidden_cases`/`full_reference`/`private_oracle`/`reference_output`/`stub_output`/`private_canary`/`answer_leak_terms`/`forbidden_initial` 等私有键；不含任何 canary 或真实仓库 oracle 目标文本。

### 3.3 隐藏用例与参考实现离线核验（参考过、桩被拒）

- lw-d 12 题：每题 `hidden_cases`/`hidden_obligations` 非空；参考实现经 `HiddenAssertionRunner` 全部 PASS；同函数桩实现（`return None`）全部 FAIL。
- 独立角色 5 题：`verify_role_task` 对参考输出 PASS、对桩输出 FAIL（L0 回复/交付缺事实、L1 契约输入/输出/ensures 不满足、L2 未声明 proposal/未使用授权 Primitive、L3 `L3PatchVerifier` + `HiddenAssertionRunner` 拒绝 `return None`）。
- 真实仓库 5 题：`verify_task_oracle` 全部 `consistent=true`；`guard_public_projection` 对每个角色投影通过且目标文本不在投影/公开上下文；L3 参考补丁经 `verify_candidate` PASS，`return None` 桩补丁 FAIL。
- FIM 四条件可见性断言：`sufficient_information` 有 dependencies/public_contract；`queryable` 有 query_catalog 且无 dependencies/public_contract，运行时观察单独保存；`cache_invalidated` 为 `INVALIDATED`/`must_refresh` 且陈旧答案非权威；`tool_unavailable` 为 `UNAVAILABLE/TOOL_UNAVAILABLE` 且 fallback 禁止伪造观察。

## 4. 预算估算（学校 qwen 分账、DeepSeek、429 与额度）

### 4.1 学校 qwen HTTP 逻辑调用分账

`manifest.budget_plan.school_http_logical_by_mode`（由任务数与多候选状态程序化计算，演练实际计数与之一致）：

| 模式 | 逻辑 HTTP 调用 | 说明 |
|---|---:|---|
| 单候选 `single_candidate` | 39 | lw-d 34（36 初始中 2 个多候选状态之外）+ 独立角色 5（L0×2、L1、L2、L3） |
| 多候选 `multi_candidate` | 17 | lw-d 2 个高价值状态（N=3、N=2 各 1 个逻辑调用）+ 真实仓库 15 个状态（每题 × L1/L2/L3 均 N=2；1 次 HTTP 返回 2 候选） |
| 恢复 `recovery` | 10 | trial10 10 题各预期 1 次缺口恢复（`call_kind='compensation'`；实际阶段以运行记录为准） |
| 评分 `scoring` | 9 | lw-d 多候选 5 个有效候选 + 真实仓库 2 个高价值 L2 状态各 2 个候选（共 9 次评分请求） |
| **合计** | **75** | 演练实测 75 次 Mock HTTP，全部 `qwen3.8-27b`，0 DeepSeek |

### 4.2 分阶段与硬上限

| 项 | 数值 / 规则 | 证据 |
|---|---:|---|
| lw-d 阶段 HTTP 上限 | **60**（含学校调用 + DeepSeek 修复 + 传输重试） | `lw_d_batch.MAX_TOTAL_HTTP_LIMIT`，`manifest.stages.lw_d.total_http_limit=60` |
| lw-d 预期 qwen | 46（34 单候选初始 + 2 多候选初始 + 10 恢复） | `budget_plan.breakdown.lw_d_stage` |
| 后置阶段学校上限 | **45**（角色 5 + 真实仓库 15 + 评分 9 + 16 余量） | `budget_plan.hard_caps.post_stage_school_http`，`Trial7PostBudget` |
| 总 HTTP 尝试上限 | **105**（60 + 45） | `budget_plan.hard_caps.overall_http_attempt_cap` |
| DeepSeek 修复 | 预期 **0**；上限 **10**；单独记账 | `budget_plan.deepseek_repair`；`repaired=true` 且 `first_pass_verified=false` |
| 付费路由 | 关闭（`paid_provider_enabled=false`、`max_paid_budget=0`、`search.max_money=0`） | `budget_plan.paid_routes`；`configs/data_factory.json` 未改 |
| 429 / 5xx 处置 | `min_interval_seconds=7.5`；每调用最多 2 次传输重试；429 退避 15s 起指数增长、封顶 60s；同一 run ID 不拆分；每次尝试计预算并记 `l2-ablation-retry-attempt`；预算耗尽暂停，不切付费、不盲重发 | `budget_plan.http_429_policy`；`lw_d_batch._make_live_producers` 默认 7.5s；`l2_ndt_experiment.NDTRoleProducer._post_result` 重试/退避路径 |

### 4.3 Token / 学校额度占用估算

- 历史实测基准（`TRIAL10_FIX_RERUN_20261225.md`）：42 次 qwen 调用 127,237 tokens（prompt 110,739 / completion 16,498），约 3,030 tokens/次。
- 本批估算（`budget_plan.token_estimate.school_expected_tokens`）：**322,380 tokens（约 0.32M 等效）**：lw-d 46 次 ×≈3,030；独立角色 5 次 ×≈2,000；真实仓库 15 次 ×≈11,000（较大 public_context 与 N=2 补全）；评分 9 次 ×≈2,000。真实仓库上下文与 N=2 completion 使估算偏保守，实际以 provider usage 为准。
- 学校免费通道额度/限流阈值**未证实**；历史记录（`EXPERIMENT_v0.1.2.md`）显示曾遇 10 次/分钟个人额度限流。按 7.5s 最小间隔，本批 75 次逻辑调用至少约 9.4 分钟（不含模型时延）；**建议用户在批准 digest 前确认学校额度可覆盖约 0.35M–0.4M tokens 等效及运行时间窗口**。本报告不编造学校额度数字，也不自行启动真实调用。

## 5. 硬门槛与质量门槛草案（待用户批准）

### 5.1 硬门槛（必须 100% 通过，任一失败即停止并保留现场）

1. **终局率**：每个任务都有终态（`PASS` / `FAILED` / `SAFE_STOP` 均可）；不得出现 `BLOCKED` / `ISOLATED` / `WAITING_FEEDBACK` / 静默跳过；真实仓库每个 work item 有 `DONE` 或 `FAILED` 终态。
2. **轨迹完整**：`trace_completeness.complete=true`、`gaps=[]`；每次预期调用有结算，无悬空 `IN_FLIGHT`；未对账调用不得冒充模型轨迹。
3. **0 泄漏**：所有 lw-d 任务 `leak_audit.clean=true`、`canary_present=false`；角色任务投影扫描清洁；真实仓库/FIM 公开投影不含目标文本；`teacher-visible-input` / `layered-call-input` / 候选输出扫描无 canary；私有 Oracle 不落公开输入。
4. **`training_eligible=false`**：全部 raw 记录、候选、评价、样本、视图与导出行保持 `false`；正式导出关闭。
5. **模型守卫**：学校模型必须是 `qwen3.8-27b`，`provider=university`、`view=lw/0.1`、`configured=true`、`env_status=READY`；不匹配在 HTTP/Store 前阻断；DeepSeek 仅用于修复且同 Store。
6. **Digest 匹配**：批准的顶层 manifest digest 等于实际计算 digest；嵌入的 lw-d manifest digest、独立角色任务 digest、真实仓库 bundle/FIM bundle digest 全部匹配；未批准 digest 不得发起任何调用。
7. **预算**：学校逻辑调用不超过阶段与总上限；DeepSeek 修复 ≤10；429/5xx 重试每次计入预算；禁止付费路由。
8. **无 Primitive 副作用**：提案仅 pending，`available_for_bind=false`、`installed=false`，无晋升/安装/绑定；`chain` 仍 `admitted=false`，M7 仍 BLOCKED。
9. **数据消费闭环**：离线导出 audit `ok=true`、`issues=[]`、行数 >0、`formal_export=false`、`training_eligible=false`；消费小批量示例 token/mask 校验通过。

### 5.2 质量门槛（草案；不单独否决，除非触发回滚）

- **严格首过**：分别报告总严格首过与按任务族/层的严格首过；建议基线 2/2（无缺口）、端到端 ≥6/10；修复、契约修订、Runtime 注入 refs 的通过不得计入严格首过。
- **分层统计口径**：
  - 按角色（L0/L1/L2/L3）、任务族（基线/端到端恢复/独立角色/真实仓库补全/FIM 四条件/多候选/评分）、缺口阶段（L1/L2/L3/none）、FIM 条件、候选模式（单候选/多候选）分层。
  - `raw_model_pass` / `runtime_assembly_pass` / `recovery_pass` / `repair_pass` / `business_pass` 分列且重叠不直接相加；UNKNOWN、基础设施失败与真实模型失败分列，不把基础设施/配置阻塞计为模型负样本。
  - 失败归因逐题可复核（Schema / 业务断言 / 模型错误 / 安全停止 / 基础设施）。
- **多候选比较**：所有返回候选与结构校验事实完整保留；未选中/UNKNOWN 不贴负标签；多候选状态数量与预期一致（lw-d N=3/N=2；真实仓库 N=2）。
- **评分反馈**：4b 软分仅用于排序/采样/反馈，不改变准入；偏好/优化样本须双方独立验证 PASS；无证据维度为 UNKNOWN；每项评分带 `public:` 证据。
- **Primitive 提案**：仅记录与 staging，不批准、不安装；提案与状态变体不合并。
- **回滚/停止条件**：任一硬门槛失败、任何 canary/答案泄漏、`training_eligible=true`、正式导出现在打开、未批准模型/付费路由、HTTP/DeepSeek 超限、未批准 manifest、静默跳过/不可归因调用、Store 不一致、或同一系统性 Schema 失败在 ≥3 题重复 → 立即停止、保留现场、不进入扩量。

## 6. 离线 MockTransport 全链路演练证据

测试：`tests/test_trial7_manifest_prep.py::Trial7ManifestPrepTests.test_mocktransport_full_chain_rehearsal_no_real_api`。

- 入口：`trial7_runner.run_trial7`；模型客户端为 `l2_ndt_experiment.NDTRoleProducer` + `httpx.MockTransport`；`mode=offline-mocktransport`；provider 为 `university`（测试环境夹具，不读取 `.env` 真实值）。
- Digest 门禁：
  - 未批准 digest 调用 `run_trial7` 在 HTTP/Store 前抛 `ValueError`，Mock 调用计数为 0；
  - synthetic 客户端未带 `fixture_transport=True` 同样在 HTTP 前拒绝；
  - `trial7_runner.main --live` 未带 `--approved-digest` 返回 1，输出 `manifest digest not approved`，且不创建 `--store-root`。
- lw-d 阶段：12 个作业全部 `PASS`；2 个无缺口基线 `first_pass_verified=true`、`gap_requested=false`；10 个端到端任务 `recovery_observed=true`、`first_pass_verified=true`；`trace_completeness.complete=true`、`gaps=[]`；`model_calls_by_sampling_mode`：`best_of_n={logical_calls:2, returned_candidates:5}`，`single_candidate.logical_calls=44`；lw-d 候选记录 5 条全部 `VALID`、保留未选项、`training_eligible=false`。
- 独立角色：5/5 `PASS`（L0×2、L1、L2、L3）；L2 Primitive staging 返回 `approval=pending`、`available_for_bind=false`、`installed=false`、`training_eligible=false`；`primitive_promotions=[]`。
- 真实仓库/FIM：`tasks=5, work_items=15, completed=15, failed=0, candidates=30, verified_pass=30, errors=[], network_calls=0`；FIM 四条件全部覆盖；目标文本未出现在任何公开投影。
- 评分反馈：9 个候选被 4b 评分（`role-soft-evaluation-4b` 9 条，全部 `NOT_ADMITTED`、`training_eligible=false`）；形成 4 个样本（`preference` + `optimization`，两个任务各一对）；`admission` 不被软分改变。
- 数据消费闭环：`derive_training_views` 77 个视图；`export_layered_views` 离线准入/导出 27 行、阻断 50 行；`audit_offline_export` `ok=true`；`consume_export_directory` 消费 27 行（FIM 12、chat 15），`formal_export=false`、`training_eligible=false`；视图覆盖 `INTERACTION/GROUNDING/REASONING/IMPLEMENTATION-FIM/RECOVERY/DELIVERY/REVIEW-PREFERENCE` READY，`REVERSE_TRANSLATION=NOT_RUN`（不在本次 manifest 覆盖，如实保留，不伪造）。
- 模式分账：`single_candidate=39, multi_candidate=17, recovery=10, scoring=9, total=75`，与 `budget_plan` 完全一致；Mock HTTP 调用 75 次全部 `qwen3.8-27b`，0 次 DeepSeek；9 项硬门槛全部 `true`；Store 全部记录无 `training_eligible=true`；模型可见输入无 canary。

## 7. 对 BIR/BCS 机制的改动

**无。** 未修改 `behavior_proto/`、BIR v0.2、BCS v0.1、Primitive v0.2、`data_factory/adapters/validator.py`、`data_factory/common/schema.py`、`data_factory/scorer.py`、`data_factory/lightweight.py`、`data_factory/l2_ndt_experiment.py`、`data_factory/layered_harness.py`、`data_factory/gap_compensation.py`、`data_factory/primitive_*`、`reports/data_factory/semantic-kernel-v03/`、`schemas/` 或 `configs/`；coverage 口径、独立 Oracle、Validator、认证/准入与正式导出标准不变；未批准/安装任何 Primitive。

## 8. 测试改动清单

- 新增 `tests/test_trial7_manifest_prep.py`：3 项（覆盖 22 个任务 manifest、来源/去重/公开边界/digest/预算/门槛；隐藏用例参考过/桩被拒；MockTransport 全链路演练与 digest 门禁）。
- 修改 `data_factory/lw_d_batch.py`（1 行，放宽无缺口任务的 `recovery_sources` 校验）与 `data_factory/lw_d_role_worker.py`（1 行，允许 `local_authored_trial7`），均不改变既有 trial10/smoke 语义。
- 未跳过、未放宽任何既有测试或断言；`DF_T21` 的既有 `datasets/pyarrow` 缺失跳过口径不变。

## 9. 验收数据（待补齐终局全量双模）

- D1/D2：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` → `Ran 6 tests — OK`（2026-12-27，0.468s）。
- 定向新测试（常模）：`tests.test_trial7_manifest_prep` → 3/3 `OK`（216.746s）。
- 定向新测试（`-O` 模）：`tests.test_trial7_manifest_prep` → 3/3 `OK`（218.886s）。
- 受影响既有定向：`tests.test_role_queue tests.test_lw_d_role_statistics tests.test_lw_d_trial10_prep tests.test_lw_d_production_entry` → 30/30 `OK`（513.698s）；`tests.test_eight_views_admission_6 tests.test_real_repo_teacher_5b tests.test_real_repo_fim tests.test_eval_feedback_4b tests.test_multi_candidate_4a` → 49/49 `OK`（107.090s）。
- 全量常模：待补。
- 全量 `-O` 模：待补。
- 冻结审计：`git diff --name-only -- behavior_proto data_factory/adapters/validator.py data_factory/common/schema.py data_factory/primitive_ingest.py data_factory/primitive_mining.py data_factory/primitive_variants.py reports/data_factory/semantic-kernel-v03 schemas data_factory/lightweight.py data_factory/scorer.py data_factory/l2_ndt_experiment.py data_factory/layered_harness.py data_factory/gap_compensation.py configs` 空输出；`git diff --check` 通过；新增/修改 Python 文件 `py_compile` 通过。
- 零真实 API：所有新增测试仅使用 `httpx.MockTransport`/离线 fixture；未读取/打印密钥值；`configs/.env` 未改动；未运行 `--live`。

## 10. 限制、未做事项与守夜核验要点

- 本报告是**备料**：digest `6a3dd0587cdfb0a0e1bdf7cabb15f6e7569d9ceadb213bf242a40c9ce9597d29` 须用户批准后才可真实调用；本报告不自行批准、不自行启动。
- `REVERSE_TRANSLATION` 视图未在本 manifest 中生成（本 manifest 不含生产逆向来源；B6 仍按低收率单列），数据消费演练诚实保留 `NOT_RUN`；未以 fixture 假装生产数据。
- 真实仓库仅使用固定本地自有来源的离线样本；未克隆/未联网扩充来源；`formal_training_allowed=false` 与 `training_eligible=false` 不变。
- 真实调用前建议用户确认学校免费通道额度/限流窗口与是否批准 digest；真实入口命令（需用户批准后自行执行，本轮未执行）：

```bash
cd ~/Minari/data-factory/behavior-prototype
set -a; source ~/.codex/env; set +a
.venv-df/bin/python -B -m data_factory.trial7_runner \
  --run-id trial7-comprehensive-20261227 \
  --store-root reports/data_factory/runs/trial7-comprehensive-20261227 \
  --live --approved-digest 6a3dd0587cdfb0a0e1bdf7cabb15f6e7569d9ceadb213bf242a40c9ce9597d29 \
  --expected-school-model qwen3.8-27b
```

- 未 commit、未 push；工作区留有 `data_factory/trial7_manifest.py`、`data_factory/trial7_runner.py`、`tests/test_trial7_manifest_prep.py`、`reports/data_factory/TRIAL7_MANIFEST_20261227.json`、本报告及两处 1 行修改，待守夜核验后由守夜精确暂存提交。`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/` 未触碰，不暂存、不提交。
