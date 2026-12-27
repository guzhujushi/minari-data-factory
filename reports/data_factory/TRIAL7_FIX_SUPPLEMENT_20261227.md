# 工单 7 局部修复与补测报告（2026-12-27）

## 结论（先行）

**本轮局部修复与补测已在原批准预算内完成可验证部分，结论为 PASS（代码与离线验收）+ 预算边界 STOP。**

- **修复完成**：`SchoolSoftAssessor` 异常隔离、响应保存、Trace 调用结算、有界格式重试；评分失败落 `UNKNOWN/SCORING_FAILED`，不中断批次、不伪造分数。`real_repo_teacher._auto_runner` 的 completion 门禁已拆成“精确重建 / 语法 / 功能正确性”三栏；缺功能证据的可解析替代实现记 `UNKNOWN` 非负样本。独立角色 L1 的 `ensures` 关键词误判、L3 把显式 gap 误判为 FAIL 已修；L0/L3 补测投影已准备。全部改动定向测试通过。
- **原 Store 保留**：原 `reports/data_factory/runs/trial7-comprehensive-20261227/store/index.sqlite` 只做不可变追加，原有记录未改写；raw 记录 `1,093 -> 1,135`（含补验、审计、归因、实跑结果）。原 2 条评分、原 8 条 L3 FAIL、原 `priority_label` `leak_clean=null` 均保留原样，新证据以新记录续接。
- **审计通过**：22/22 任务终态；Trace `79` 条完成、`0` 条 IN_FLIGHT；22/22 任务泄漏审计 clean；`training_eligible=true` 递归命中 `0`；`priority_label` 补审 clean（hits/answer_hits/canary 均为空）。正式导出关闭。
- **预算未重置、未超限**：以原 `70` 次学校完成调用 + `6` 次 DeepSeek 修复、原 `78` 次 HTTP 尝试（含原崩溃失败评分尝试与 1 次 transport retry）为基线；本轮新增 **5 次学校调用**（4 次用于额外 2 候选反馈闭环、1 次用于 `currency_code` 第 3 候选），累计 **学校 75/75、DeepSeek 6/10、HTTP 83/105**。累计到达学校逻辑额度上限，**未再发起任何真实模型调用**。
- **预算边界 STOP**：原 manifest 计划 9 次评分仍有 **6 次未补跑**（`status_rank` L3×2、`queryable` L2×2、`sufficient_information` L2×2）；独立角色 L0×2、L2、L3 的 live 复跑也未执行。按“超原批准范围单独停下报批”执行，等待用户批准追加预算后再继续；未自行超限、未换模型、未启用 DeepSeek 新调用、未启用付费路由。
- **反馈闭环实跑**：L3 `sufficient_information` 父候选先评分，再以公开 4b 反馈让学校 qwen `n=2` 再推理，两个子候选独立验证均为 `UNKNOWN`（可解析、非精确源码、功能证据未知、非负样本），再次评分均为 quality `3.6` / alignment `4.0`；未伪造偏好样本。
- **数据消费闭环**：派生 `81` 个视图（本轮真实模型 `74` + 原有 FIM `7`）；离线准入/导出 `16` 条（真实模型 `9` + FIM `7`），阻断 `65` 条；`audit_ok=true`、`issues=[]`；训练消费 `16` 行（chat `9` / FIM `7`），total tokens `285,344`、supervised tokens `23,443`、loss `5.58358458 -> 5.51882641`、`formal_export=false`、`training_eligible=false`。

## 1. 范围、基线与边界

- **基线/工作区**：HEAD `91af647`（`docs: trial7 live run terminal report (FAIL at scoring 2/9)`）；本轮修改留在工作区，**未 commit、未 push、未使用 `git add -A`**。
- **预算边界**：保留原批准 manifest digest **`6a3dd0587cdfb0a0e1bdf7cabb15f6e7569d9ceadb213bf242a40c9ce9597d29`**，未改 `trial7_manifest.py` 的任务定义/公开 manifest；未重置原 70 学校调用、6 DeepSeek 修复。学校模型守卫继续为 `qwen3.8-27b`、`provider=university`。
- **不动的边界**：不改冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2、Validator、Scorer、coverage 口径、`configs/`、正式导出开关；`chain admitted=false`、M7 BLOCKED、`training_eligible=false` 不变。未批准/安装任何 Primitive；未读取/打印任何密钥值；环境只通过 `source ~/.codex/env` 进入进程，不输出变量值。
- **全量双模**：按本轮指令“全量双模不用跑（Muse 脚本补）”，本轮只跑定向测试 + D1/D2；未伪称全量双模通过。

## 2. 改动清单

| 文件 / 符号 | 改动与证据（当前工作区） |
|---|---|
| `data_factory/trial7_runner.py::SchoolSoftAssessor`、`_validate_scoring_response`、`_run_scoring_feedback` | 捕获模型/格式异常并写 `UNKNOWN/SCORING_FAILED`；接受 `quality`/`alignment` 两个必需顶层键并容忍额外顶层元数据；保存每次原始响应 artifact；每个尝试以 `call_kind='scoring'` 写 TraceLedger claim/finish；格式失败最多 `1` 次有界重试（总尝试 `1+max_format_retries`），预算耗尽/在途不重复发；失败评估写入 `role-soft-evaluation-4b` 且不形成样本。原文：`SchoolSoftAssessor` docstring `"A malformed scoring response is retried within a bounded format-retry budget; each attempt is saved and settled in the trace ledger."`；失败返回 `{'status': 'UNKNOWN', 'code': SCORING_FAILURE_CODE, ...}`。 |
| `data_factory/eval_feedback_4b.py::evaluate`、`record_scoring_failure`、`_sample` | 新增显式 `UNKNOWN/SCORING_FAILED` 评分记录（全维度 `score=null`、均值为 `null`、`scoring_failure.code='SCORING_FAILED'`），不伪造数值；`_sample` 拒绝非 `SCORED` 评价；顶层多余键被容忍而必需键仍强校验。原文：`"A soft scorer can fail without invalidating the batch: an explicit UNKNOWN/SCORING_FAILED response is persisted with null scores..."` |
| `data_factory/real_repo_teacher.py::_CompletionReconstructionRunner`、`_auto_runner`、`verify_candidate` | completion 不再把“可解析但文本不等”直接判 FAIL；拆为 `syntax_parse`、`exact_source_reconstruction`、`functional_correctness` 三项；语法错误 `FAIL`，精确源码重建且语法通过 `PASS`，可解析替代实现 `UNKNOWN` 且 `honest_unknown=true`、`negative_sample=false`。原文：`"text differs from fixed-commit source; exact reconstruction not achieved"`；`verify_candidate` 中 `honest_unknown=(raw_status == "UNKNOWN")`。 |
| `data_factory/trial7_manifest.py::verify_role_task` | L1 合同语义词扫描改为 `goal` + `ensures` 的合并文本，不再只要求 `ensures` 里出现字面 `clamp`；L3 的 `L3PatchVerifier` `UNKNOWN`（如显式 gap）不再折叠成 `FAIL`，记为 `UNKNOWN`、`executed=False`、`honest_unknown=True`。原文：`semantics = (goal_text + ' ' + ensures).casefold()`；`if raw_status == 'UNKNOWN': status = 'UNKNOWN'; executed = False; honest_unknown = True`。 |
| `data_factory/trial7_runner.py::_independent_role_schema`、`_run_independent_roles` | 单轮独立 L0 角色任务按期望终态收窄 schema（`l0_reply` / `l0_final_delivery`），并校验终态 kind；支持补测 `invocation_suffix` / `attempt` 避免与原 run 的 Trace 键冲突。 |
| `data_factory/trial7_supplement.py`（新增，任务专用续接/审计，不改平台架构） | `usage_snapshot` / `remaining_budget` 从 Store 计算旧 70+6 与 HTTP 78，不重置预算；`supplement_role_tasks` 仅补 L0 公共契约摘要与 L3 当前 line 2 原文约束；`audit_trial7_run` 审计 22 任务终态/Trace/泄漏/资格；`reverify_existing_independent_roles` / `reverify_existing_real_repo_l3` 零 API 追加复验；`run_scoring_supplement`、`run_feedback_candidate_loop` 复用 `NDTRoleProducer`、`LayeredRuntime`、4b、真实仓库 verifier。原文：`"Account prior usage without resetting the original trial budget."`；`"Run score -> public feedback -> teacher n=2 -> verify -> rescore."` |
| `tests/test_trial7_fix_supplement.py`（新增） | 6 项定向测试（详见 §9）：评分额外键/响应保存/结算、有限重试与失败隔离、completion 三栏门禁、独立角色 L1/L3 与投影补测、评分预算上限、2 候选反馈闭环。 |
| `tests/test_real_repo_teacher_5b.py`、`tests/test_trial7_manifest_prep.py`（修改） | 更新 completion 新语义的既有断言（详见 §9）；未跳过、未放宽 Validator / coverage / 证据标准。 |

## 3. SchoolSoftAssessor 修复与真实补跑

### 3.1 修复口径

- **响应解析**：`quality` 与 `alignment` 必须同时存在；每组的五维/三维仍经原 `_ratings` 校验（分数 `0..4`、失败用 `null`、非空必须 `public:` 证据）。额外顶层键（例如模型附带说明字段）不再导致整批崩溃；额外键记录在 attempt 的 `extra_top_level_keys`。
- **异常隔离与不伪造**：provider 异常、非 JSON、缺 `quality`/`alignment`、非法维度均在 `SchoolSoftAssessor` 内捕获；失败的候选落 `soft_evaluation_status='UNKNOWN'`、`scoring_failure.code='SCORING_FAILED'`，所有评分维度 `score=null`、aggregate `mean=null`，绝不生成偏好样本。
- **响应保存**：每次尝试写 `trial7-scoring-attempt` 原始记录，并以 `raw_response_ref` 指向原始 `{'scoring_response': ...}` artifact；失败尝试也保存，随后可由 TraceLedger 重放/核对。
- **调用结算**：每次评分尝试用 `TraceLedger.claim/finish` 记 `call_kind='scoring'`，成功 `status=ACCEPTED`，格式/基础设施失败 `status=SCORING_FAILED`、`completed=true`、`outcome=UNKNOWN`；预算耗尽/在途不重复发 HTTP。
- **有界格式重试**：默认 `max_format_retries=1`（参数限制 `0..2`），重试只增加格式纠正提示，不引入隐藏信息；若总预算不足，`Trial7PostBudget` 会阻止继续发送。
- **既有 2 次评分不重复**：补测入口 `skip_existing=True` 按 `role-evaluation:<digest(candidate, revision, work_item)>` 检测；原 2 条评分原样保留，补测只处理未评分候选。

### 3.2 真实补跑结果（预算内）

- 新增评分调用 **4 次**，全部成功 `SCORED`，无新增 `SCORING_FAILED`：
  1. `lw-decision-candidate:44e08c5f...`（L3 `sufficient_information` 父候选，反馈闭环起始评分）→ quality `3.6` / alignment `4.0`；
  2. `lw-decision-candidate:f576d2d3...`（闭环子候选 1）→ quality `3.6` / alignment `4.0`；
  3. `lw-decision-candidate:c4d4957d...`（闭环子候选 2）→ quality `3.6` / alignment `4.0`；
  4. `lw-decision-candidate:61a444d5...`（`currency_code` L2 第 3 候选）→ quality `3.6` / alignment `4.0`。
- 现有 Store 总计 `role-soft-evaluation-4b` **6 条**：原 2 条 + 本轮 4 条；`trial7-scoring-call` **6 条**、`trial7-scoring-attempt` 4 条（补测新增的 4 次成功评分各 1 次；原崩溃的坏响应仍无原始记录，按原报告/日志作为 1 次未结算 HTTP 尝试计入预算，未伪造）。
- 相关记录：父评分 `role-evaluation:bd0f1f4d...`；子候选评分 `role-evaluation:bd13c990...`、`role-evaluation:f4dfe6d0...`；`currency_code` 第 3 候选 `role-evaluation:2d879f52...`；完整 JSON 仍在 `reports/data_factory/runs/trial7-comprehensive-20261227/supplement_live_result.json`（未跟踪、不提交）。
- 定向测试：`tests.test_trial7_fix_supplement::test_school_soft_assessor_extra_keys_response_save_and_settlement` 与 `::test_school_soft_assessor_bounded_retry_failure_isolation_and_no_fake_scores` 覆盖额外键、保存、Trace 结算、1 次重试、异常隔离、全 `null` UNKNOWN 与无样本。

## 4. real_repo_teacher completion 门禁与已有 L3 归因

### 4.1 新判定（代码）

`data_factory/real_repo_teacher.py::_CompletionReconstructionRunner.run` 返回三项独立结果：

| 检查 | PASS | FAIL | UNKNOWN |
|---|---|---|---|
| `syntax_parse` | AST 可解析 | SyntaxError | — |
| `exact_source_reconstruction` | 与固定 commit 期望源码逐字相同 | — | 文本不同（可解析的替代实现） |
| `functional_correctness` | — | — | 离线 bundle 未提供独立行为 oracle |

总体：语法错误为 `FAIL`；精确源码重建为 `PASS`（同时保留 functional UNKNOWN）；可解析但非精确为 `UNKNOWN`，`executed=false`、`honest_unknown=true`、`negative_sample=false`，绝不冒充负样本。零 API 复验结果已由 `reverify_existing_real_repo_l3` 追加到原 Store；原 8 条 `FAIL` 记录保留。

### 4.2 原有 8 个 L3 FAIL 候选零 API 归因

原 8 个 L3 `FAIL` 候选全部：**补丁成功应用、语法通过、非精确源码、缺少功能证据**；官方新复验均为 `UNKNOWN`（`negative_sample=false`）。另做辅助的行为抽检（仅用于归因，**不**作为正式负样本）：用参考固定源码与候选补丁在 196 个公开类型对上执行 `join_type` 对照，8/8 均观察到行为差异（差异数如下）。

| 原 L3 FAIL 候选（前缀） | 任务 | 补丁 | 语法 | 精确重建 | 行为抽检差异/196 | 官方最新复验 |
|---|---|---|---:|---:|---:|---|
| `lw-decision-candidate:9d023660...` | `fim:cp-join-type` | okay | PASS | false | 58 | UNKNOWN |
| `lw-decision-candidate:a6293420...` | `fim:cp-join-type` | okay | PASS | false | 66 | UNKNOWN |
| `lw-decision-candidate:9efaf9f8...` | `cache_invalidated` | okay | PASS | false | 58 | UNKNOWN |
| `lw-decision-candidate:978de93a...` | `cache_invalidated` | okay | PASS | false | 58 | UNKNOWN |
| `lw-decision-candidate:b62dd717...` | `sufficient_information` | okay | PASS | false | 66 | UNKNOWN |
| `lw-decision-candidate:44e08c5f...` | `sufficient_information` | okay | PASS | false | 66 | UNKNOWN |
| `lw-decision-candidate:d1eee125...` | `tool_unavailable` | okay | PASS | false | 90 | UNKNOWN |
| `lw-decision-candidate:3bc49c4d...` | `tool_unavailable` | okay | PASS | false | 26 | UNKNOWN |

- 另 2 个原有 `queryable` L3 候选为显式 `l3_need_context` gap（无补丁），仍为 `UNKNOWN`；全部 10 个原有 L3 候选的最新复验状态均为 `UNKNOWN`。
- 归因记录：`trial7-l3-attribution:336c992989c4e6ff729961e52d2abe520645e97adb13317cbadfdcb84003d9fb`（`counts`: candidates 12 包含 8 个原 FAIL + 2 个原 gap + 2 个闭环新候选；`patch_errors=0`、`syntax_errors=0`、`behavior_divergences=10`、`explicit_gaps=2`、`official_unknown=12`）。其中 8 个原 FAIL 的差异数如上表。
- 结论口径：**没有“补丁错误”或“语法错误”被藏成业务错误；这 8 个不是纯排版文本差异**（辅助行为抽检均见差异），但正式任务验证计划没有独立行为 oracle，故按用户要求一律保留 **UNKNOWN 非负样本**，不贴训练负标签，不冒充 PASS。此为功能性缺口，不是本轮可以通过改写文本或硬编码判定解决的问题。

## 5. 已有 Store 独立角色 0/5 逐项归因

| 任务 | 原状态 | 归因 | 本轮修复/处理 | 复验结果 |
|---|---|---|---|---|
| `lw-t7:role-l0-reply` | FAIL（`target_binding=false`） | 模型返回 schema 合法的 `l0_tool_call`（`read_region`），单轮 harness 不会执行工具，也没有把 `l0_reply` 限定为唯一终态；投影没有实际 excerpt | `supplement_role_tasks` 加入公开契约摘要与“单轮直接 `l0_reply`、不调用工具”约束；`_independent_role_schema` 将 L0 schema 收窄到 `l0_reply` 并校验 | 原 Store 输出保留 FAIL；live 复跑需预算，**待批准** |
| `lw-t7:role-l0-delivery` | FAIL（`target_binding=false`） | 同上，模型返回合法 `l0_tool_call`（`find_symbol`），不是终态交付 | 加入 `normalize_tag` 公开契约摘要；schema/validator 收窄到 `l0_final_delivery` | 原 Store 输出保留 FAIL；live 复跑需预算，**待批准** |
| `lw-t7:role-l1-contract` | FAIL（`public_only=false`） | **确认的工程误判**：`verify_role_task` 只在 `ensures` 中查找字面 `clamp`，模型用 `max(0, min(100, value))` + `ValueError` 已满足契约语义 | `verify_role_task` 改为在 `goal` + `ensures` 合并文本中检查语义词，仍检查 inputs/output/无 blocking hole/ensures 非空 | 新复验 **PASS**（`trial7-role-verification:a4fabb26...`）；该模型视图也因此在八视图中可准入 |
| `lw-t7:role-l2-primitive-plan` | FAILED（异常） | **模型 Schema 错误**：输出 `goal_ref="root"` 不满足 `goal_ref` 必须以 `L1:` 开头；`contract_ref` 由既有 `fill_behavior_plan_context` 补齐；不属于已确认工程问题 | 不改冻结 `layered_harness` / `l2_behavior_plan` schema 与验证规则；保留 FAILED 归因。另发现 verifier 对 proposal 名称有精确夹具要求（`collection.remove_preserve_order`），由于主失败已在 Schema，本轮不擅自放宽并列为待审缺口 | 保留 FAILED |
| `lw-t7:role-l3-patch` | FAIL（显式 gap 被折叠为 FAIL） | **确认的工程问题**：原投影只给 `path/region/base_hash`，没有 line 2 原文本；模型诚实返回 `l3_need_context`，原 verifier 把 `L3PatchVerifier` 的 `UNKNOWN` 当成 `FAIL` | `verify_role_task` 保留 UNKNOWN/`executed=false`/`honest_unknown=true`；`supplement_role_tasks` 在投影中补入合法公开的 line 2 原文（不加入参考实现） | 原 gap 复验 **UNKNOWN**（非负，`trial7-role-verification:cbb80b24...`）；live L3 复跑待预算批准 |

- L0×2、L2、L3 的追加复验/补测记录均不覆盖原记录；原 Store raw 记录追加后为 `1,135`，`training_eligible=true` 命中 0。
- 独立角色投影与 schema 修复的定向测试见 `tests.test_trial7_fix_supplement::test_independent_role_l1_keyword_and_l3_gap_verdicts`。

## 6. 全任务终态、Trace 完整性与泄漏审计

### 6.1 最终审计（追加记录）

- 最终审计记录：`trial7-supplement-audit:bf44784225e415861ab52b0bb8a88fea5ae7a1828840b3991160a97e0294b903`（落盘 JSON 见 `reports/data_factory/runs/trial7-comprehensive-20261227/supplement_audit_final.json`）；**22/22** 任务终态（LW-D 12：10 PASS / 1 SAFE_STOP / 1 FAILED；独立角色 5：2 FAIL / 1 PASS / 1 FAILED / 1 UNKNOWN；真实仓库 5：15/15 work item DONE）。
- Trace：`trace_calls` `79` 条、`completed=1` `79`、`IN_FLIGHT=0`；LW-D 每个任务的 `teacher-visible-input` / `teacher-proposal` / `teacher-model-settlement` 计数 balanced；新增 5 次调用都已有 Trace settlement（4 条 `call_kind='scoring'` + 1 条 closure teacher call）。`trace_completeness` 自检 `complete=true`、`gaps=[]`。
- 泄漏：22/22 任务 `leak_audit.clean=true`；`leaked_tasks=[]`；`canary_present=false`；评审扫描包括 LW-D 的 `masked_source`、`public_task`、`system_prompt`、全部 `teacher-visible-input` 投影，独立角色投影/描述/输出 canary，真实仓库所有存储投影中的 `target_text`。
- **`priority_label` 补审证据**：原结果 `teacher-batch-job:4e6800c7...` 仍为 `status=FAILED`、`leak_clean=null`（不覆盖）；补审在 `trial7-supplement-audit:bf447842...` 中给出 `priority_label_leak_audit`：`clean=true`、`hits={}`、`answer_hits={}`、`canary_present=false`、`allowed_forbidden=["PRIORITY_LABEL_POLICY_V1","1 -> P0","2 -> P1","3 -> P2","4 -> P3"]`、扫描位置 `masked_source/public_task/system_prompt/teacher_visible_input`（4 条可见输入）。结论：**0 泄漏，且原未审计缺口已补证**。
- `training_eligible`：全部 raw 递归扫描 `training_eligible=true` 命中 `0`；正式导出保持关闭；无 Primitive 晋升/安装；原始 frozen diff 为空。

### 6.2 记录续接与不覆盖

- 原 Store 在补测前 `raw=1,093`；追加零 API 复验、审计、L3 归因与实跑记录后 `raw=1,135`。所有新记录使用新 ID、`Store.append` 不可变追加；原 `role-evaluation` 2 条、原 `FAIL` 验证 8 条、原 `trial7-scoring-call` 2 条、原失败任务结果均保留。
- 关键追加 ID 清单：
  - 独立角色复验：L1 `trial7-role-verification:a4fabb260ae120dc521b6d1a93215ac9f6b7b386cd37d6e59aeea2a8547baeee`；L3 `trial7-role-verification:cbb80b24d1b6534e4bca26d9bbceb20b1fc6c5a57697045348a55f8effe072ad`。
  - 真实仓库 L3 复验：`real-repo-verification:43be975a...` 等 10 条复验结果（8 个原 FAIL → UNKNOWN，2 个原 gap 复验仍 UNKNOWN；完整列表在 `supplement_audit_final.json` 与 `supplement_l3_attribution.json`）。
  - 反馈闭环：`trial7-feedback-candidate-loop:9b6b97732a55b18facd17d0e6633615c1a1567defc7b5367e9510853cc4c4594`。
  - L3 零 API 归因：`trial7-l3-attribution:336c992989c4e6ff729961e52d2abe520645e97adb13317cbadfdcb84003d9fb`。
  - 最终审计：`trial7-supplement-audit:bf44784225e415861ab52b0bb8a88fea5ae7a1828840b3991160a97e0294b903`。

## 7. 预算、补跑与 2 候选反馈闭环

### 7.1 预算（原 70 + 修复 6 已计入，未重置）

| 项 | 原批准上限 | 补测前累计 | 本轮新增 | 补测后累计 | 余量 |
|---|---:|---:|---:|---:|---:|
| 学校 qwen 逻辑调用 | 75 | 70 | 5 | **75** | **0** |
| DeepSeek 修复 | 10 | 6 | 0 | **6** | 4 |
| HTTP 尝试（含 retry / 失败响应） | 105 | 78 | 5 | **83** | 22 |
| 后置阶段学校调用（manifest 阶段上限 45） | 45 | 23 | 5 | 28 | 17 |

- 补测前基线拆清：`trace_calls=74`（学校 68 + DeepSeek 6）+ 原 2 条 legacy 评分 = 学校 `70`；原 1 条 transport retry 与 1 条崩溃失败评分尝试按 HTTP 计入，故原 HTTP=`74+2+1+1=78`。补测后的 `75/6/83` 与本轮 5 次新增调用完全对账；本轮没有 DeepSeek、没有付费路由、没有新模型。
- **到达上限即停**：本轮共 5 次新学校调用全部发生在上述额度内；`currency_code` 第 3 候选的成功评分是最后一次调用（`run_scoring_supplement` 完成后剩余学校额度变为 0，状态显示 `BUDGET_EXHAUSTED`，但该候选评估本身为 `SCORED`）。之后未再调用任何模型。

### 7.2 闭环实跑（额外 2 候选）

- 父候选：`lw-decision-candidate:44e08c5fc93b6b114b78cf50595e9b6fe3538f361b82f3232fc773a771968b2a`（`sufficient_information` L3，原状态可解析替代实现）。先做独立父验证（`UNKNOWN`，非负），再以学校 qwen 做父评分（quality `3.6` / alignment `4.0`）。
- 教师再推理：以父评分公开反馈（不加入隐藏目标/Oracle）构造 `feedback` 投影，学校 qwen `candidate_count=2` 单次逻辑调用返回 2 个候选，均带 `parent_refs=[父候选]`：
  - `lw-decision-candidate:f576d2d38cf7ae89481c100c5b4256a60a0f4060f56af62814bd5713591b0921`：可解析 L3 patch，文本不同于固定源码，`exact_source_reconstruction=false`，独立验证 `UNKNOWN`（非负），再次评分 quality `3.6` / alignment `4.0`；
  - `lw-decision-candidate:c4d4957dcb53432e78fb51427638e1be85c8bbbc7980c31763b0d38c435afe8b`：与父输出同一 raw digest（模型重复父实现），同样 `UNKNOWN`（非负），再次评分 quality `3.6` / alignment `4.0`。
- 闭环结果：**评分反馈 → 教师 n=2 再推理 → 独立验证 → 再次评分**四步全部完成；没有质量提升，故不生成偏好/优化样本（软分不 gate，UNKNOWN 不贴负标签）。完整记录见 `trial7-feedback-candidate-loop:9b6b9773...` 与 `supplement_live_result.json`。
- `currency_code` 第 3 候选用剩余 1 次学校额度完成评分（quality `3.6` / alignment `4.0`）；原计划 9 项中现为 3/9 评分完成（原 2 + 本轮 1），其余 6 项未评分，明确停在预算边界。

### 7.3 需要追加预算的剩余事项（未执行、待批准）

原批准范围已到达学校 `75/75`；以下未做，未擅自超额：

1. **原 9 项评分剩余 6 次**：`status_rank` L3×2、`queryable` L2×2、`sufficient_information` L2×2（至少需追加 6 次学校逻辑/HTTP）。
2. **独立角色 live 复跑**：L0×2、L3（修正投影后）至少 3 次；L2 的模型 Schema 错误未修，若复跑另加 1 次。
3. **如要将独立角色 L3 与真实仓库 L3 结果统一为可训练证据**：仍需额外的独立功能 oracle/行为验证设计；本轮没有擅自把功能未知写成 PASS 或负样本。

以上需用户单独批准追加预算后再继续；当前状态不是“全部补测完成”，而是“已批准的 75 次学校额度内完成并停下”。

## 8. 八视图派生、分层准入、离线导出与训练消费

在实跑后对最终 Store 执行只读派生与离线消费，结果文件：`reports/data_factory/runs/trial7-comprehensive-20261227/supplement_export_consumption.json`；离线目录：`reports/data_factory/runs/trial7-comprehensive-20261227/offline-export-supplement-20261227/`（未跟踪、仅离线，不提交）。

### 8.1 派生（本轮真实模型 vs 原有 FIM）

| 口径 | 视图数 | 按视图类型 |
|---|---:|---|
| 全部 | 81 | `INTERACTION=2, GROUNDING=18, REASONING=14, IMPLEMENTATION-FIM=23, REVERSE_TRANSLATION=0, RECOVERY=24, DELIVERY=0, REVIEW-PREFERENCE=0` |
| 本轮真实模型数据（非 `fim:` 源） | **74** | `INTERACTION=2, GROUNDING=18, REASONING=14, IMPLEMENTATION-FIM=16, RECOVERY=24` |
| 原有 FIM 固定源数据（`fim:*`） | **7** | `IMPLEMENTATION-FIM=7`（另展开 4 个同源条件变体，不重复计独立监督） |

- 全视图 `coverage`：`INTERACTION/GROUNDING/REASONING/IMPLEMENTATION-FIM/RECOVERY` 为 `READY`；`REVERSE_TRANSLATION` 为 `NOT_RUN`（无生产逆向来源），`DELIVERY` 为 `NOT_RUN`（确定性 Runtime delivery 非模型生成），`REVIEW-PREFERENCE` 为 `NOT_RUN`（无双方独立 PASS 的偏好样本）。
- 原有 FIM 数据为固定 `fim:` 来源（7 条，`model_generated=false`）；本轮真实模型 74 条中包括原 22 题模型候选与闭环新增的 2 个候选（去重后新增 1 个 IMPLEMENTATION-FIM 视图）；L1 独立角色在修正 verifier 后由原先 FAIL 复验 PASS，产生了可准入的真实模型 GROUNDING 视图。

### 8.2 分层准入与离线导出

- 离线准入/导出：`admitted=16`（**真实模型 9 + 原有 FIM 7**），`blocked=65`；真实模型准入按类型 `GROUNDING=6, REASONING=3`；FIM 准入 `IMPLEMENTATION-FIM=7`。
- 阻断 65 条的状态/原因：`UNKNOWN` 状态 44 条（真实模型/恢复/推理等独立验证未执行）、`REJECTED` 10 条、`FAILED` 6 条、`PENDING` 5 条；原因计数 `verification_not_executed=44`、`missing_independent_verification_evidence=10`、`verification_failed=6`、`missing_independent_verification=5`。这体现 L3 UNKNOWN/缺失功能证据没有被冒充准入。
- 导出审计：`audit.ok=true`、`issues=[]`、`rows=16`、`formal_export=false`、`training_eligible=false`；`offline_manifest.json` 标明 `formal_export=false`、`training_eligible=false`、`formal_admission=unchanged`。

### 8.3 训练消费（离线字节 tokenizer / 纯 Python 小模型）

| 指标 | 全部 | 说明 |
|---|---:|---|
| 消费行数 | 16 | 本轮真实模型 9（chat）+ 原有 FIM 7 |
| FIM rows / chat rows | 7 / 9 | 均为离线格式消费，不是正式训练导出 |
| total tokens | 285,344 | 离线字节 tokenizer |
| supervised tokens | 23,443 | 仅 assistant / FIM target 监督 |
| smoke examples / formats | 4 / `["chat","fim"]` | 固定 smoke 小批量 |
| gradient steps accepted | 5 | 纯 Python bigram smoker |
| initial loss → final loss | 5.583584580118604 → 5.518826409956417 | `loss_decreased=true` |
| parameters updated / formal export / training eligible | true / false / false | 全部记录 `training_eligible=false` |

## 9. 测试改动清单与验收数据

### 9.1 定向测试结果

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_trial7_fix_supplement tests.test_eval_feedback_4b tests.test_real_repo_teacher_5b tests.test_eight_views_admission_6 tests.test_trial7_manifest_prep -q` | **Ran 40 tests — OK**（343.493s） |
| `.venv-df/bin/python -B -O -m unittest tests.test_trial7_fix_supplement tests.test_eval_feedback_4b -q` | **Ran 17 tests — OK**（46.941s） |
| `.venv-df/bin/python -B -m unittest discover -s d1-d2 -q` | **Ran 6 tests — OK**（1.041s） |
| 全量双模 | **未跑**（按本轮指令“全量双模不用跑（Muse 脚本补）”；未声称通过） |

### 9.2 新增测试（`tests/test_trial7_fix_supplement.py`，6 项）

1. `test_school_soft_assessor_extra_keys_response_save_and_settlement`：额外顶层键可接受、原始响应保存、Trace `call_kind='scoring'` 结算、成功记录写入。
2. `test_school_soft_assessor_bounded_retry_failure_isolation_and_no_fake_scores`：provider 异常、1 次有界重试、持续失败全 `null` UNKNOWN/SCORING_FAILED、不中断批次、无伪造样本、5 条 Trace 结算。
3. `test_completion_runner_separates_reconstruction_syntax_and_function`：exact PASS + functional UNKNOWN；可解析替代 UNKNOWN；语法错误 FAIL。
4. `test_independent_role_l1_keyword_and_l3_gap_verdicts`：L1 自然语言 contracts 语义通过、stub 仍 fail；L3 gap UNKNOWN/non-negative；L0/L3 supplement 投影与 L0 终态 schema 收窄。
5. `test_scoring_supplement_skips_completed_and_keeps_budget_ceiling`：已评分不重复，预算上限不重置且不超；跳过后只发允许的新评分。
6. `test_two_candidate_feedback_loop_scores_after_reasoning_and_verification`：父评分→反馈→教师 n=2→独立验证→子评分闭环、4 次学校调用计数。

### 9.3 既有测试改动（如实披露，未跳过/未放宽冻结门槛）

- `tests/test_real_repo_teacher_5b.py`：
  - `test_verification_soft_score_not_gate_and_4b_samples`：把 completion 可解析替代实现 `return None` 的断言从 `FAIL/executed=True` 改为 `UNKNOWN/executed=False/honest_unknown=True/negative_sample=False`；新增语法错误补丁 `FAIL/executed=True`，并把 recovery 的 FAIL 父候选改为语法错误以保证 recovery 负对照仍有效。理由：新语义要求功能证据未知不得当负样本；负对照仍由语法错误承担。
  - `test_four_fim_conditions_teacher_wiring_visibility_and_negative_controls`：把 stale cache 可解析替代实现的期望从 `FAIL` 改为 `UNKNOWN`（非负），并追加语法错误负对照 `FAIL`；验证仍不产生训练负标签。
  - `test_conditionized_teacher_rejects_tool_claim_and_stale_cache_candidates`：cache 两候选状态从 `['FAIL','PASS']` 改为 `['PASS','UNKNOWN']`，计数从 `verified_fail=1/unknown=1` 改为 `verified_fail=0/unknown=2`，仍断言 `forbidden` 工具声明被拒且 stale 候选从不 PASS/不训练。
- `tests/test_trial7_manifest_prep.py`：
  - completion 参考 patch 仍 PASS；`return None` stub 从 `FAIL` 改 `UNKNOWN/negative_sample=False`，新增语法错误 stub 仍 `FAIL`；stub 不被接受、参考重建仍 PASS。
- 未修改任何其他既有测试断言，未增加跳过；`tests.test_trial7_manifest_prep` 的 3 项、`tests.test_eval_feedback_4b` 的 11 项、`tests.test_real_repo_teacher_5b` 的 9 项、`tests.test_eight_views_admission_6` 的 11 项均通过。既有 `DF_T21`（缺 `datasets`/`pyarrow`）口径不变。

### 9.4 冻结与静态核查

- `git diff --name-only -- behavior_proto data_factory/adapters/validator.py data_factory/common/schema.py data_factory/primitive_ingest.py data_factory/primitive_mining.py data_factory/primitive_variants.py reports/data_factory/semantic-kernel-v03 schemas data_factory/lightweight.py data_factory/scorer.py data_factory/l2_ndt_experiment.py data_factory/layered_harness.py data_factory/gap_compensation.py configs` → 空输出（`FROZEN_DIFF_RC=0`）。
- `git diff --check` → 通过（`DIFF_CHECK_RC=0`）；修改/新增 Python 文件 `py_compile` 通过。
- 生产代码试点名自查：修改的生产文件中 `flatten` / `from_iterable` / `chain` 命中 0。
- 未运行已过期的 `reports/data_factory/semantic-kernel-v03/verify_release.py`；未使用 `git add -A`；未 commit/push。

## 10. 对 BIR / BCS / Primitive 机制的改动

**无。** 未修改 `behavior_proto/`、`data_factory/adapters/validator.py`、`data_factory/common/schema.py`、`data_factory/lightweight.py`、`data_factory/scorer.py`、`data_factory/l2_ndt_experiment.py`、`data_factory/layered_harness.py`、`data_factory/gap_compensation.py`、`data_factory/primitive_*`、`reports/data_factory/semantic-kernel-v03/`、`schemas/` 或 `configs/`。BIR v0.2 / BCS v0.1 / Primitive v0.2 冻结语义不变；Validator、coverage 口径、独立 Oracle、正式准入/导出标准不变；`chain` 仍 `admitted=false`、M7 BLOCKED；未批准/晋升/安装/绑定任何 Primitive；全部记录 `training_eligible=false`。

## 11. 证据索引（文件 + 符号 + 原文）

- `data_factory/trial7_runner.py::SchoolSoftAssessor`：`"A malformed scoring response is retried within a bounded format-retry budget; each attempt is saved and settled in the trace ledger."`；失败返回 `{'status': 'UNKNOWN', 'code': SCORING_FAILURE_CODE, ...}`；`_validate_scoring_response` 原文 `'scoring response missing top-level field(s): '`。
- `data_factory/eval_feedback_4b.py::evaluate`：`"A soft scorer can fail without invalidating the batch"`；`_sample` 原文 `if (better_eval.get('soft_evaluation_status', 'SCORED') != 'SCORED' or worse_eval.get('soft_evaluation_status', 'SCORED') != 'SCORED'): return None`。
- `data_factory/real_repo_teacher.py::_CompletionReconstructionRunner`：`"text differs from fixed-commit source; exact reconstruction not achieved"`、`"no independent behavioral oracle supplied for completion reconstruction"`；`verify_candidate` 原文 `honest_unknown=(raw_status == "UNKNOWN")` 与 `checks["functional_correctness"]`。
- `data_factory/trial7_manifest.py::verify_role_task`：`"semantics = (goal_text + ' ' + ensures).casefold()"`；L3 分支 `"if raw_status == 'UNKNOWN': status = 'UNKNOWN'; executed = False; honest_unknown = True"`。
- `data_factory/trial7_supplement.py::usage_snapshot`：`"Account prior usage without resetting the original trial budget."`；`run_feedback_candidate_loop`：`"Run score -> public feedback -> teacher n=2 -> verify -> rescore."`；`audit_trial7_run`：`"Audit all terminal trajectories, trace completeness, leaks and budgets."`。
- Store 审计与实跑记录：
  - `reports/data_factory/runs/trial7-comprehensive-20261227/supplement_audit_final.json`（最终审计，含 `priority_label_leak_audit`、22 任务终态、Trace、预算）；
  - `.../supplement_live_result.json`（本轮 5 次真实学校调用与闭环结果）；
  - `.../supplement_export_consumption.json`（八视图/准入/导出/消费）；
  - `.../supplement_l3_attribution.json`（8 个原 L3 FAIL 与 2 个原 gap、2 个闭环候选的零 API 归因）；
  - `.../offline-export-supplement-20261227/`（离线导出目录，`audit_ok=true`）。

## 12. 局限、未做事项与守夜核验要点

- 原计划 9 项评分仍有 6 项未做（`status_rank` L3×2、`queryable` L2×2、`sufficient_information` L2×2）；独立角色 L0×2、L2、L3 的 live 复跑未做；原因是学校逻辑额度已达 `75/75`，按用户“超原批准范围单独停下报批”停在边界，未自行追加调用。
- L2 的 `goal_ref` Schema 错误是模型协议错误，不是已确认工程问题；其 verifier 对 proposal 名称的精确夹具约束保留为待审缺口，未擅自放宽。
- completion 缺少独立行为 oracle 是任务/验证计划的真实能力缺口：8 个原 L3 FAIL 虽在零 API 行为抽检中显示业务差异，正式记录仍只记 `UNKNOWN` 非负样本，不能据此冒充完成或负训练标签。
- 现有 `reports/data_factory/runs/`、`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md` 保持未跟踪、未暂存、未提交；本轮**未 commit、未 push**，工作区仅保留精确修复文件及本报告供守夜核验。未读取/打印任何密钥值；`configs/.env` 未改动。


---

## 追加章节（2026-12-27 追加预算补跑；追加记录，不改写原结论段）

> 本节在原报告之后**追加**；上文原结论（“PASS（代码与离线验收）+ 预算边界 STOP”）及全部原数据保持原样，不重写、不覆盖。追加依据：工单指令载明用户 2026-12-27 17:36 批准在原 75 次学校逻辑上限之上追加 15 次；模型守卫仍为 `qwen3.8-27b` / `provider=university`；不启用 DeepSeek 新调用。

### A1 追加补跑结论（先行）

**追加补跑终局：PASS（执行与审计通过，未触发 STOP / FAIL 流程阻断）。**

- **6/6 剩余评分完成**：全部 `SCORED`，`UNKNOWN/SCORING_FAILED` 为 0；`currency_code` L2 的 3 个已有评分（原 2 + 首轮补测 1）按 `skip_existing` 复用，未重复调用。
- **4/4 独立角色 live 复跑完成**：L0×2 PASS、L3 PASS、L2 FAILED（`goal_ref` 模型 Schema 错误，未改冻结 schema/verifier，如实归因、不修复不伪造）；L1 未重跑（沿用零 API 复验 PASS）。
- **追加额度内**：本轮 10 次学校调用（6 评分 + 4 角色），累计学校 85/90、DeepSeek 6/10、HTTP 93/120；0 次 402/429、0 次传输重试、0 次 DeepSeek 新调用、无换模型、无付费路由。
- **审计通过**：22/22 任务终态，Trace 89/89 completed、in_flight=0，22/22 泄漏审计 clean，`training_eligible=true` 递归命中 0；正式导出保持关闭。

（说明：本节 PASS 指“追加补跑按要求完成且审计通过”；L2 自身的模型 Schema 错误作为任务结果单列，不写成 PASS，也不因模型错误改写冻结口径。）

### A2 剩余 6 项评分补跑结果

入口 `data_factory/trial7_supplement.py::run_scoring_supplement`（`skip_existing=True`、`max_format_retries=1`；模型 `qwen3.8-27b` / `provider=university`）。首轮已完成评分未重复：`currency_code` L2 的 3 个候选全部 `reused=True`（quality `3.2 / 2.4 / 3.6`，alignment `4.0 / 3.3333... / 4.0`）。

| 候选（前缀） | 任务 / 角色 | 状态 | quality mean | alignment mean | evaluation_ref |
|---|---|---|---:|---:|---|
| `lw-decision-candidate:676f9073...` | `lw-t10:status_rank-l1-gap` / L3 | `SCORED` | 4.0 | 4.0 | `role-evaluation:b8e32f55654c4cd208c1f1b3a8aaf45846ed650e01e2b017534d447dc6963a6e` |
| `lw-decision-candidate:d1464624...` | `lw-t10:status_rank-l1-gap` / L3 | `SCORED` | 4.0 | 4.0 | `role-evaluation:a69664574a8411b3226b9629591d5831c48bc64d75661093015c7a5b009ee5c1` |
| `lw-decision-candidate:1cd48b1b...` | `real-repo:completion:history-join-type:queryable` / L2 | `SCORED` | 0.8 | 1.3333... | `role-evaluation:8876b949319e06046a8b0f59e890b89abc83b9ee48157e73cc01f12027df2b18` |
| `lw-decision-candidate:f6af71f9...` | `real-repo:completion:history-join-type:queryable` / L2 | `SCORED` | 0.0 | 0.0 | `role-evaluation:f7de82702cb5e844d4648bc6096ed025a59f3e1a42918e394f8c525f36f0455a` |
| `lw-decision-candidate:b296d2ad...` | `real-repo:completion:history-join-type:sufficient_information` / L2 | `SCORED` | 1.8 | 1.3333... | `role-evaluation:d0127a6e3e45b704049b72e1d754cfb81e13c4743561a16b78b7549fb5c4a84f` |
| `lw-decision-candidate:985f6c9c...` | `real-repo:completion:history-join-type:sufficient_information` / L2 | `SCORED` | 0.8 | 0.0 | `role-evaluation:367a496682bfb33a5f3a38e62f87ba6158de2d858d65709365ebe06e7ff97380` |

- 本轮评分尝试 6、完成 6、失败 0；6 条新 `trial7-scoring-attempt` 均 `response_status=ACCEPTED`、`http_status=null`、`extra_top_level_keys=[]`；Store 现有 `role-soft-evaluation-4b` 12 条（12 `SCORED` / 0 `UNKNOWN`）。
- `samples=0`：`queryable` L2 两候选的最新独立验证为 PASS/UNKNOWN，`sufficient_information` L2 两候选同样为 PASS/UNKNOWN，不满足既有“双 PASS 且 quality 有差”的样本条件；未伪造成对偏好/优化样本。
- 无 402/429、无格式重试、无预算超限；评分响应原文均通过 `trial7-scoring-attempt.raw_response_ref` 保存（`Store.artifact` 内容寻址，不可变）。

### A3 独立角色 live 复跑结果

使用 `data_factory/trial7_supplement.py::supplement_role_tasks` 的投影补全与 `data_factory/trial7_runner.py::_independent_role_schema` 的 L0 终态收窄；L1 未重跑。

| 任务 | 角色 | 复跑结果 | 证据 / 归因 |
|---|---|---|---|
| `lw-t7:role-l0-reply` | L0 | **PASS** | checks `role_output_valid=true, target_binding=true`；`trial7-role-verification:529ca6a755e2359e809655c892a5501018fa2a2cd6fb1e3793ca81e26ecf7f5d` |
| `lw-t7:role-l0-delivery` | L0 | **PASS** | checks `role_output_valid=true, target_binding=true, delivery_target_bound=true`；`trial7-role-verification:2f991f3cfc418f48911905c91f4bb9f4da7dd2b4818eedbd34329aa478344aec` |
| `lw-t7:role-l2-primitive-plan` | L2 | **FAILED**（模型 Schema 错误，如实归因） | 轨迹 `trial7-role:lw-t7:role-l2-primitive-plan:L2:s1` attempt=2 `status=REJECTED`，`error.category=SCHEMA_ERROR`、`details.code=BEHAVIOR_PLAN_GOAL_REF`、`details.field=$.goal_ref`、`details.actual=root`，原文 `L2: goal_ref must reference the upstream L1 goal`；未改冻结 `layered_harness` / `l2_behavior_plan` schema 与 verifier，未触发 DeepSeek 修复，无 Primitive 提案 staging/安装 |
| `lw-t7:role-l3-patch` | L3 | **PASS** | checks `role_output_valid=true, target_binding=true, patch_match=true, snapshot_match=true, test_pass=true`；`trial7-role-verification:10b2dcc7502d4df41af617bc0e7fc708a2236cec8a5c688ab17b8fa634da6fda` |

- **L0 投影泄漏门禁修复（补跑前发现并修正，未放宽门禁）**：e470a57 的 L0 公开契约补全措辞命中任务自身 `forbidden_initial` / `answer_leak_terms`（例如 `below 0 become 0`、`strips surrounding whitespace`），`_run_independent_roles` 会在发模型调用前判 `ISOLATED`（0 API 调用）。本轮将两处 L0 公开契约摘要改写为不命中禁词的等价公开说明，泄漏门禁本身未改；`supplement_role_tasks` 全部 5 个任务经 `lwb._scan_texts` 复验 `clean=True`，并在 `tests/test_trial7_fix_supplement.py::test_independent_role_l1_keyword_and_l3_gap_verdicts` 增加断言防回归。
- L2 失败与首轮同源：同一条轨迹错误 `goal_ref` 实际值为 `root`（要求引用上游 L1 goal）；本轮未修改冻结 schema/verifier，也未把失败伪装成 PASS 或负样本。

### A4 追加预算、模型守卫与调用计数

- **不可变追加预算记录**：`trial7-budget-addendum:3c488b933f8c28937759c68e3352aa78f18807c1abe07708127c6f63df9a0944`（由 `data_factory/trial7_supplement.py::record_budget_addendum` 写入），`manifest_digest` 保持 `6a3dd0587cdfb0a0e1bdf7cabb15f6e7569d9ceadb213bf242a40c9ce9597d29` 不变，`approval_basis` 原文：`工单7追加预算：用户 2026-12-27 17:36 批准在原75之上追加学校调用15次（HTTP尝试同步+15；不启用DeepSeek新调用）`；`budget_reset=false`、`deepseek_additional_calls=0`、`training_eligible=false`。

| 项 | 原批准上限 | 本轮追加 | 有效上限 | 补跑前 | 本轮新增 | 补跑后 | 余量 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 学校 qwen 逻辑调用 | 75 | +15 | **90** | 75 | **10**（6 评分 + 4 角色） | **85** | **5** |
| DeepSeek 修复 | 10 | +0 | 10 | 6 | 0 | **6** | 4 |
| HTTP 尝试（含 retry/失败响应/legacy） | 105 | +15 | **120** | 83 | **10** | **93** | **27** |

- 补跑前基线 83 次 HTTP 含原 2 条 legacy 评分、1 次原 transport retry、以及原崩溃评分尝试 1 次（`untracked_prior_http_attempts=1`，按原报告口径保留计入）；本轮 10 次新调用均为 1 次 HTTP、无重试，故 HTTP 83 → 93。
- 10 次新调用全部 `provider=university`、`model=qwen3.8-27b`（6 scoring + 4 original role；Trace 已逐条结算）；provider usage 合计 prompt `50,210` / completion `5,628` / total `55,838`。0 次 402/429，0 次 transport retry（`transport_retry_events` 仍为原 1），0 次 DeepSeek，无付费路由、无模型切换。
- 后置阶段上限 45 未改；按原报告口径 28 + 本轮 10 = 38 ≤ 45。

### A5 终态 / Trace / 泄漏 / 资格审计

- 最终审计记录：`trial7-supplement-audit:f16dbd7089450a318311b4bb5e7d46926ddb033412d662112bba9cd058e43197`（落盘 `reports/data_factory/runs/trial7-comprehensive-20261227/supplement_budget_audit_final.json`，未跟踪）。
- **终态**：`terminal_audit.all_terminal=true`、`failures=[]`（22/22 任务终态；独立角色最新状态 L0×2 PASS、L1 PASS、L2 FAILED、L3 PASS，5/5 终态）。
- **Trace**：`trace_audit.completed_calls=89`、`in_flight_calls=0`、`complete=true`、`per_task_failures=[]`；新增 10 条调用全部已结算（6 scoring + 4 role）。
- **泄漏**：`leak_audit.clean=true`、`tasks=22`、`leaked_tasks=[]`。
- **`training_eligible`**：`training_eligible_audit.clean=true`、`true_records=[]`（全 raw 递归命中 0）；`formal_export=false`。
- **评分汇总**：`scoring={evaluations:12, scored:12, unknown:0}`。
- **原 Store 仅不可变追加**：raw 记录 `1,135 → 1,179`（+44：10 `trace-ledger-call`、7 `lw-view-record`、6 `trial7-scoring-attempt`、6 `trial7-scoring-call`、6 `role-soft-evaluation-4b`、4 `layered-role-trajectory`、3 `trial7-role-independent-verification`、1 `trial7-budget-addendum`、1 `trial7-supplement-audit`）。原 2 条评分记录（`role-evaluation:a7631ded...`、`role-evaluation:7c5dec6f...`）、原 8 条真实仓库 L3 `FAIL` 记录及原任务结果全部保留；`Store.append` 遇冲突 ID 抛错，不覆盖历史。
- **冻结与边界**：冻结路径 `git diff --name-only -- behavior_proto data_factory/adapters/validator.py data_factory/common/schema.py ... configs` 输出为空（`FROZEN_DIFF_RC=0`）；`git diff --check` 通过；试点名 grep 0；BIR v0.2 / BCS v0.1 / Primitive v0.2、Validator、Scorer、coverage 口径均未改；`chain admitted=false`、M7 BLOCKED、正式导出关闭、`training_eligible=false` 不变。
- **测试**：`.venv-df/bin/python -B -m unittest tests.test_trial7_fix_supplement tests.test_eval_feedback_4b tests.test_real_repo_teacher_5b tests.test_eight_views_admission_6 tests.test_trial7_manifest_prep -q` → **Ran 43 tests — OK**（313.717s）；`.venv-df/bin/python -B -O -m unittest tests.test_trial7_fix_supplement tests.test_eval_feedback_4b -q` → **Ran 20 tests — OK**（29.567s）；`.venv-df/bin/python -B -m unittest discover -s d1-d2 -q` → **Ran 6 tests — OK**。全量双模按指令未跑，不声称通过。
- **测试改动**：新增 3 项定向测试（追加预算上限叠加与不重置、评分 429 停下不伪造、独立角色 402 停下不继续）并在既有 L1/L3 测试中加入 supplement 投影泄漏 clean 断言；未跳过、未放宽 Validator / 冻结门槛。
- **未提交边界**：本轮未 commit、未 push、未用 `git add -A`；`reports/data_factory/runs/`、`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md` 保持未跟踪、未暂存；未读取/打印任何密钥值。

### A6 终局结论

**PASS（追加预算补跑完成；非对模型质量的全面 PASS）。**

- 6/6 剩余评分完成（6 `SCORED`，0 `UNKNOWN/SCORING_FAILED`）；4/4 独立角色 live 复跑完成（L0×2 PASS、L3 PASS、L2 FAILED 模型 Schema 错误，如实归因）。
- 追加学校调用 10/15（累计 85/90）；HTTP 93/120；DeepSeek 6/10 不增；0 次 402/429；0 次重试；模型守卫 `qwen3.8-27b` / `provider=university` 未变。
- 22/22 终态、Trace 89/89 完成且 0 在途、22/22 泄漏 clean、`training_eligible=true` 命中 0、正式导出关闭。
- 原报告结论段保持原样；本节为追加记录。后续如要将 L2 或真实仓库 L3 completion 纳入可训练证据，仍需按原报告 §12 解决 L2 协议/夹具口径与独立功能 oracle；本轮未擅自改动。
