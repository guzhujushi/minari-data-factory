# 真实仓库教师侧接线与 FIM 四类任务（工单 5后半/7，2026-12-27）

**结论先行：PASS（代码与离线验收；全量双模的沙箱 socket 环境错误如实列出，待守夜沙箱外复核）。** 基线 `7f85518`（5前半 `2038e11`、4b PASS）。本工单把 5前半的真实仓库 FIM 离线样本形态接到既有教师侧路径：`StatelessRoleInvoker`（4a 多候选与 `lw-decision-candidate`）、`RoleQueue`（claim/去重/恢复/预算）、`eval_feedback_4b`（软评价/样本/受控修订）与 `trace_capture.record_view`（自含输入/输出/监督证据）。四类任务（补全、修复、重构、续写）均由固定本地仓库样本确定性构造，各有公开上下文、隐藏目标、角色投影（L1/L2/L3）与独立验证；离线 fixture 教师验证全链，零真实 API、未克隆任何候选仓库、未改冻结 BIR/BCS/Primitive/Validator、未开正式导出。新增 9 项定向测试常模与 `-O` 模全部通过（9/9 各一次，63.043s / 62.818s）；含 4a/4b/队列/5前半的定向复核 46 项常模/`-O` 均 OK；历史不可变响应离线回放仍为 8/10（first_pass=8、business_pass=8、trace_complete=true、training_eligible=false）；D1/D2 6/6 OK；冻结路径 diff 为空。全量双模各运行一次：常模 `Ran 1393 tests in 5211.122s` — `FAILED (errors=6, skipped=1)`，0 FAIL；`-O` 模 `Ran 1393 tests in 5206.446s` — `FAILED (errors=6, skipped=1)`，0 FAIL。未 commit、未 push，按工单要求留守夜核验。

## 范围与边界

- 工单：2026-12-27 工单 5后半/7（真实仓库教师侧接线 + FIM 补全/修复/重构/续写）。
- 不提前做工单 6（八视图/训练消费）与工单 7（综合试生产），不改正式协议、认证、准入或 Primitive 目录。
- 所有新增任务、候选、验证、评价、样本与 view 记录均 `training_eligible=false`、`formal_admission="unchanged"`；`role-soft-evaluation-4b` 的 `admission.status="NOT_ADMITTED"`；正式导出继续关闭。
- 零真实 API：未创建/调用任何真实模型客户端，未发网络请求，未读取或打印 `.env`/密钥值；`configs/data_factory.json` 与 `configs/.env` 未改动。
- 来源口径不变：Llama 硬阻断、tqdm 复合许可不折叠、既有 `blocked 1 / 待审 3 / 无本地快照跳过 7 / 自有 1` 未改判；未克隆未批仓库。

## 改动清单

| 文件 | 变更 | 关键符号 |
|---|---|---|
| `data_factory/real_repo_teacher.py` | 新增真实仓库教师侧接线：四类任务构造、L1/L2/L3 投影、条件接线、独立验证、离线 producer 预算、RoleQueue/4a/4b/view 接线 | `build_tasks_from_bundle`、`_base_completion_task`、`_base_repair_task`、`_base_refactor_task`、`_base_continuation_task`、`run_real_repo_teacher`、`verify_candidate`、`verify_task_oracle`、`guard_public_projection`、`record_condition_observations`、`BudgetedProducer`、`_record_candidate_view` |
| `configs/real_repo_teacher_20261227.json` | 教师侧配置：主样本选择、角色列表、claim/教师调用预算、上下文分块、任务说明 | `primary_samples`、`max_claims`、`max_teacher_calls`、`chunk_chars`、`task_notes` |
| `configs/real_repo_source_expansion_20261227.json` | 来源扩充清单（只列不克隆）：既有口径期望、候选仓库许可/污染/规模/语言/固定 commit/待批标记 | `policy`、`existing_pool_verdicts_expected`、`candidates` |
| `tests/test_real_repo_teacher_5b.py` | 新增 9 项离线定向验收与负对照 | `RealRepoTeacher5BTests` |
| `reports/data_factory/REAL_REPO_TEACHER_5B_20261227.md` | 本报告 | — |

没有改动冻结路径、既有测试文件、`data_factory/real_repo_fim.py`、`cp_minimal.py`、`trace_capture.py`、`role_queue.py`、`eval_feedback_4b.py`、`layered_harness.py`、`training_admission.py` 或 `dataset_export.py`；没有新增 Store 表/频道/并行存储。

## 复用与新增（先复用后补缺口）

| 既有机制 | 复用证据（文件 + 符号 + 原文） | 本工单补的缺口 |
|---|---|---|
| 5前半 FIM/来源/分组 | `data_factory/real_repo_fim.py::derive_offline_bundle`（`"Derive sources, raw FIM slices, history pairs and four condition shapes offline."`）、`verify_fim_sample`（返回 `{"consistent": not reasons, "reasons": ...}`）、`assign_groups`（`raise FIMReject("same_source_cross_set", ...)`）；`data_factory/real_repo_fim.py::build_condition_variants` | 从 bundle 派生四类任务，不重写遮蔽/哈希/分组 |
| 4a 多候选与调用账本 | `data_factory/layered_harness.py::StatelessRoleInvoker.invoke`：`candidate_id = 'lw-decision-candidate:' + digest([...])`、`kind='lw-decision-candidate'`、`verdict = dict(status='VALID', honest_unknown=is_unknown_outcome(candidate_message))`；`TraceLedger.claim`/`finish` 与 `idempotency_key` | 不新建候选表/轨迹通道；真实仓库投影与 response schema 直接走既有 `invoke` |
| 角色队列/预算/恢复 | `data_factory/role_queue.py::RoleQueue.complete`：`required = ("teacher_content", "runtime_assembly", "tool_observations", "verification", "soft_evaluation", "admission")`；`recover()`：`status = "NEEDS_RECONCILIATION" if calls else (...)`；`feedback()`：`raise ValueError("expired feedback")`；`enqueue` 冲突身份拒绝 | 通过 `BudgetedProducer` 增加显式教师调用上限；崩溃后按已完成 ledger attempt 重放，避免重复调用 |
| 4b 软评价/样本/修订 | `data_factory/eval_feedback_4b.py::evaluate`：`kind='role-soft-evaluation-4b'`、`admission=dict(status='NOT_ADMITTED', training_eligible=False)`；`form_sample`；`revise_offline`：`role-revision-claim-4b`、`state='IN_FLIGHT'`、`expires_at`、`duplicate feedback at another revision` | 用真实仓库独立验证记录作为 4b `verifier`/`verification`；不把软分当门禁 |
| view record / 自含证据 | `data_factory/trace_capture.py::record_view`（`VIEW_REQUIRED_FIELDS`、`parent`/`projection_ref`/`raw_ref`/`check_refs`、`return ...`）；`data_factory/training_admission.py::admit_view`（`purpose_not_admitted:<purpose>`） | 新增 `purpose='real_repo_teacher_candidate'` 的 view 行，字段级分离教师生成/Runtime 装配/工具观察/独立验证/软评价/准入 |
| 独立验证原语 | `data_factory/layered_harness.py::L3PatchSnapshot`、`L3PatchVerifier.verify`、`FixtureTestRunner`、`validate_role_projection`/`validate_role_output` | 真实仓库四类任务的 snapshot/region/base_hash 构造与自动确定性 runner；refactor/repair 注入离线行为 runner |
| 存储与安全 | `data_factory/common/storage.py::Store.append`（`conflicting immutable record ID`）、`safe`；`data_factory/teacher_tools.py::public` | 不建新存储；候选/验证/观察均走既有 `raw` 与 artifact |

新增模块版本常量：`VERSION = "df-real-repo-teacher-0.1"`；四类任务常量：`TASK_KINDS = ("completion", "repair", "refactor", "continuation")`；角色列表 `ROLES = ("L1", "L2", "L3")`。

## 四类任务接线

### 任务构造与角色投影

`build_tasks_from_bundle`（`data_factory/real_repo_teacher.py`）从 5前半 bundle 确定性生成 8 个任务：5 个补全（基础 + 4 条件变体）、1 个修复、1 个重构、1 个续写；每个任务都有 `role_projections` 的 L1/L2/L3 三个投影（共 24 个投影），全部经 `layered.validate_role_projection` 校验。

| 任务 | 构造与公开上下文 | 遮蔽/隐藏目标 | 独立验证方式 | 角色映射 |
|---|---|---|---|---|
| 补全 `completion`（基础 + `sufficient_information` / `queryable` / `cache_invalidated` / `tool_unavailable`） | 复用 5前半 `model_visible`（prefix/suffix/edit_region/dependencies/public_contract 或条件字段）经分块 constraints 注入；额外提供 `operational_anchor.current_masked_line` 作为有界 patch 锚点（非目标） | 目标 `private.target_text` 不进入公开上下文/投影；base snapshot 为 masked source，region 为 mask 行，`base_hash = digest({path: masked_source})` | `L3PatchVerifier` + 自动 `FixtureTestRunner`：base_hash 匹配、补丁应用、`snapshot_match`（patched == fixed-commit source）、`ast.parse` | `L3` 实现（patch 或 gap）；`L1` 合同形化（`l1_formal_goal_contract`）；`L2` 行为/BIR 规划（`bir_body` 或 gap） |
| 修复 `repair` | 复用历史父子提交真实修改（父 `69be281d` 的 `join_type` 旧体 → 子 `86d6afd9` 的新体）；以子版本文件为底、把真实旧体回填到子版本目标位置构造自含回归快照；公开 `revision_context`、`buggy_region`、当前函数源码、依赖与公开契约及 `repair_goal`（配置提供） | 子版本目标体隐藏；基础快照 = 回归快照，region = 回填后的 buggy 区间 | `L3PatchVerifier` + `repair_runner` 行为对照（在临时副本中抽取函数并比较预期子版本行为）或自动函数等价检查；`ast.parse`；`verify_task_oracle` 复核父子 commit/文件哈希/区间 | 同上；L3 输出限定在 buggy 区间替换，返回 gap 视为 UNKNOWN（非负样本） |
| 重构 `refactor` | 取 `fim:cp-join-type` 固定提交函数；公开原实现、完整函数源码、依赖与公开契约，要求保持行为/签名/文档/依赖 | 新重构实现不在公开上下文中（`hidden_target` 标记为 `new_refactored_implementation_absent_from_public_context`）；原实现按设计可见 | `L3PatchVerifier` + 注入的 `FixtureTestRunner` 行为等价探针（原实现 vs 重构成品在多个类型输入上结果一致）+ 编译解析 + 实现必须变化（原样返回失败）；无 runner 时只到 UNKNOWN 不作负样本 | L1 合同、L2 行为规划、L3 有界 patch；重构任务不要求精确匹配唯一答案 |
| 续写 `continuation` | 取历史代码区域新增块（子版本 `86d6afd9` 第 119–174 行）；公开子版本前缀（1–118 行）、依赖与目标 AST 中提取的必需函数签名（`finite_member`/`union_type`/`element_type`/`instantiate_type`），不公开目标体和隐藏后缀 | 目标 56 行新增块与隐藏后缀；base snapshot = 前缀 + mask 行，region 为 mask 行 | `L3PatchVerifier` + 自动 runner：patched 前缀 + 隐藏后缀 == 子版本完整源码、`ast.parse`、必需签名存在；`verify_task_oracle` 复核历史哈希与区间 | L1 合同（含前缀摘要）、L2 行为规划、L3 有界 patch/gap |

字段级分离与组装接口：

- 4a 候选：每个 `StatelessRoleInvoker.invoke` 多候选响应被保存为 `kind='lw-decision-candidate'`（原样保留未选项、`validation.status`、`selected`、`raw_ref`/`raw_output`，全部 `training_eligible=false`、`negative_control=false`、`evaluation.status='UNSCORED'`）。
- 独立验证：每个 `VALID` 且非 gap 的候选由 `verify_candidate` 生成 `kind='real-repo-independent-verification'`（含 `authority='independent_validator'`、`executed`、`status`、`checks`、`evidence_ref`、`training_eligible=false`），并通过持久化 evidence artifact 供 4b/下游读取。
- 4b 软评价：`run_real_repo_teacher(..., assessor=...)` 对有效候选调用既有 `eval_feedback_4b.evaluate`（`work_item_id` 关联队列项），产生 `role-soft-evaluation-4b`；评价错误被记录为 `soft_evaluation.status='ERROR'` 但不阻断候选完成（软分不作门禁）。
- 角色候选与 view：`RoleQueue.complete` 保存包含六类字段的 `role-candidate`；同时 `trace_capture.record_view` 保存 `lw-view-record`（`purpose='real_repo_teacher_candidate'`）、`projection_ref`（`layered-call-input` artifact）、`raw_ref`（候选输出）、`check_refs`（独立验证 evidence artifact）、`soft_evaluation` 引用与 `source_refs`；`supervision.self_contained_input_output=true`。样本不依赖训练器回溯 TRACE 表即可读取输入、输出、验证与评价引用（测试逐项读回验证）。
- 4b 偏好/恢复样本：`form_real_repo_sample` 直接复用 `eval_feedback_4b.form_sample`；`make_candidate_verifier` 把真实仓库独立验证映射为 4b `verifier` 供 `revise_offline` 使用。4b 软分只影响排序/采样/再推理，不改变 `admission` 或 `training_eligible`。

## 来源扩充清单（只列不克隆）

配置 `configs/real_repo_source_expansion_20261227.json` 规定 `clone_allowed=false`、`network_calls_allowed=false`、`fixed_commit_required=true`、`user_approval_required=true`。`check_source_expansion` 核对既有 12 条来源判定未变：`sources_total=12`、`selected_local_authored=1`、`skipped_no_local_snapshot=7`、`skipped_license_review_required=3`、`blocked_license=1`。

### 既有来源口径（未改判）

| 判定 | 数量 | 来源 | 证据 |
|---|---:|---|---|
| `selected_local_authored` | 1 | `local:behavior-prototype@35c4364c…` | 仅离线 fixture；`formal_training_allowed=false`、`training_eligible=false`（5前半 `real_repo_fim.py::select_repository_sources`） |
| `blocked_license` | 1 | `meta-llama/llama-models@0e0b8c51…` | `hard_block=true`、`reason=license_hard_block`；当前 Llama 3 范围限制不因抽取小函数绕过 |
| `skipped_license_review_required` | 3 | `tqdm/tqdm`（`MPL-2.0 AND MIT`，`compound=true`、`decision=review_required`，不折叠）、`donnemartin/gitsome`、`mahmoud/boltons` | 5前半许可结论原样保留 |
| `skipped_no_local_snapshot` | 7 | streamlink、more-itertools、PyCQA/isort、watchdog、tushare、cookiecutter、Gymnasium | 许可 permissive 但无本地 checkout；不联网抓取，记录跳过 |

### 新增候选来源（待用户批准，未克隆、零网络）

| 候选仓库 | 语言 | 许可（证据） | 污染状态 | 规模 | 固定 commit 要求 | 待批标记 |
|---|---|---|---|---|---|---|
| `pallets/click` | Python | BSD-3-Clause（`reports/data_factory/df2-screening/README.md`） | `EXCLUDED_BY_EXCLUSION_V0_1`（同文件 `exclusion_match=True`） | 179 files（screening audit，未克隆） | 是；已有 screening commit `08b803cf…` 但阻断不采用 | `BLOCKED_CONTAMINATION_NOT_CLONED` |
| `Z3Prover/z3` | C++/Python | MIT 见路线报告备注；仍需在固定 commit 本地复核 LICENSE | `UNKNOWN_PENDING_REVIEW` | 待固定 commit checkout 后统计 | 是；当前无本地快照 | `PENDING_USER_APPROVAL_NOT_CLONED` |
| `pschanely/CrossHair` | Python | MIT 含 Apache/PSF 例外（路线报告备注）；待本地许可细目复核 | `UNKNOWN_PENDING_REVIEW` | 待固定 commit checkout 后统计 | 是；当前无本地快照 | `PENDING_USER_APPROVAL_NOT_CLONED` |
| `python/cpython` | C/Python | PSF License Version 2（`reports/data_factory/a1-followup-20261206/08-third-party-provenance.json` 本地片段）；范围/体量需审 | `UNKNOWN_PENDING_REVIEW` | 大型仓库，待批准后评估切片 | 是；当前无本地快照 | `PENDING_USER_APPROVAL_NOT_CLONED` |

测试 `test_source_expansion_list_pending_no_clone_and_existing_verdicts_unchanged` 断言以上候选 `clone_performed=false`、`network_calls=0`、固定 commit 要求为真、状态仅 `PENDING_*`/`BLOCKED_*`，并核对 `data/review/projects.jsonl` 与生产 Store 哈希未变。

## FIM 四条件与防泄漏

四条件由 5前半 `build_condition_variants` 派生，教师侧仍以 `completion` 任务接入，且逐项保留原可见性边界：

- `sufficient_information`：初始可见 `prefix/suffix/masked_source/dependencies/public_contract/source_metadata/edit_region`；无 `query_catalog`/`cache`。
- `queryable`：初始投影仅含 `prefix/suffix/source_metadata/edit_region/query_catalog/query_protocol`，不含 `dependencies`/`public_contract`/`runtime_fixtures`；`record_condition_observations` 在运行时单独写 `kind='real-repo-tool-observation'`（`source='offline_runtime_fixture'`、`teacher_generated=false`、`runtime_observed=true`、`training_eligible=false`），候选记录的 `tool_observations` 单独引用，不混入教师生成。
- `cache_invalidated`：公开 `cache.status='INVALIDATED'`、旧/新 revision、前后文件哈希不同、`must_refresh`、`stale_cached_answer_is_not_authoritative=true`；负对照用旧版本体作为候选替换，独立验证判 `FAIL`（`executed=true`）且不产生训练资格；陈旧答案不被当作权威。
- `tool_unavailable`：公开 `repository_query.status='UNAVAILABLE'`、`error_code='TOOL_UNAVAILABLE'`、失败回执与可见 fallback；含 `claim_query_success` 之类越权/伪造键的候选在教师侧被拒绝为 `REJECTED`（4a 结构拒绝），诚实 `l3_need_context` gap 输出经独立验证为 `UNKNOWN`、`executed=false`，不作负样本；从可见 fallback 完成的有效候选正常 PASS。

其它防泄漏/稳定性验证：

- 目标不可见：`guard_public_projection` 检查投影不含 `feedback4b.BLOCKED` 键、不含目标文本（同时检查原始字符串与 JSON 转义后的字符串）与完整私有源码快照；全部 8 个任务 × 3 投影通过。负对照把目标注入投影字符串被 `FIMReject("target_leak")` 检出（含转义形式）。
- 快照篡改：`verify_task_oracle` 复核 `fim.verify_fim_sample`、base/expected 哈希、base_hash 与历史父子 commit/文件哈希/区间；篡改 base 快照/目标/历史触发 `SnapshotTamperError`（`verify_candidate` 不发出 PASS/FAIL），`verify_fim_sample` 亦返回不一致。
- 同组跨 split：`assign_groups` 对同 `source_group_id` 跨 `validation`/`test` 以及对既有分组的冲突均抛 `FIMReject("same_source_cross_set")`；5前半 `grouping` 的 2 组、6 条同组记录仍只有 1 个独立监督，条件任务保留 5前半 `supervision_key`/`source_group_id`/`split`，不把条件变体计成独立监督。

## 独立验证与样本规则

- 补全/修复/重构/续写候选都必须经独立验证：`verify_candidate` 对 L3 使用 `L3PatchSnapshot` + `L3PatchVerifier`，包括 base_hash 快照匹配、在私有临时副本中原子应用补丁、`ast.parse`，再由自动/注入的 `FixtureTestRunner` 做等价确定性检查（补全/续写快照重建+签名检查；修复目标函数/行为测试；重构行为等价与“必须变化”检查）。
- L1/L2 候选使用确定性输出/目标绑定/公开泄漏/引用检查（`validate_role_output` 已在调用前与验证中各执行一次）；不声称语义证明，只作为结构/引用等价检查。
- 软分不作门禁：4b 评分 0 分、评价器抛错（`soft_evaluation.status='ERROR'`）均不改变独立验证结果与队列完成；`admission.status` 恒 `NOT_ADMITTED`、`training_eligible` 恒 `false`。
- 未执行/UNKNOWN 不作负样本：诚实 gap/`l3_need_context`、blocking hole、无行为 runner 的重构、未执行检查均记录 `UNKNOWN` 且 `executed=false`，不形成 4b 偏好/恢复样本；`form_sample` 对 honest_unknown/UNKNOWN/FAIL 验证返回 `None`（测试覆盖）。
- 4b 修订复用：`revise_offline` 对真实仓库候选先失败后通过产生恢复样本；`max_revisions`、`budget`、反馈去重、过期与 producer 中断后的 claim 防重复均复用 4b 原机制（测试覆盖）。
- 正式导出关闭：view 记录 `purpose='real_repo_teacher_candidate'`，`build_view_source_index` + `admit_view` 返回 `purpose_not_admitted:real_repo_teacher_candidate` 且无 `forged_training_eligible`；所有记录 `training_eligible=false`。

## 断点、去重与预算

- **claim/去重**：每个 `(run_id, task_id, role, revision)` 对应唯一 `RoleQueue` work item；重复 enqueue 同身份返回既有项，冲突身份抛 `ValueError`；每个 `(run_id, task_id, role, attempt, original)` 对应唯一 `TraceLedger` 幂等键，完成调用直接由 ledger `raw_ref` 重放，不再次调用 producer（测试中 `producer.calls` 保持 1）。
- **中断恢复**：崩溃发生在 ledger 已完成后、`RoleQueue.complete` 之前时，`recover()` 将 `CLAIMED` 安全退回 `READY`；`run_real_repo_teacher` 的 `_select_attempt` 找到已完成 attempt 并重放，不重复调用教师；已在 ledger 中 `IN_FLIGHT` 的调用，`recover()` 将 work item 置为 `NEEDS_RECONCILIATION`，`claim` 不再返回该项，必须提供 `role-call-settlement` 证据才能 `resolve_uncertain`。
- **预算上限**：`BudgetedProducer` 在任何新 producer 调用前检查显式 `max_teacher_calls`（配置默认 24），超限抛 `TeacherBudgetExceeded` 并记录失败项而不调用 producer；队列 `max_claims` 限制重试次数。离线预算测试设置 `max_teacher_calls=1` 对两个工作项，实际 producer 调用恰为 1，另一项失败且记录 `TeacherBudgetExceeded`。
- **过期**：队列 `feedback()` 对过期反馈抛 `expired feedback`；4b `revise_offline` 对 `expires_at`/`now` 过期反馈抛 `ValueError`（均有测试）。

## 测试与验收数据（实测）

### 1. 新增定向测试（本工单）

- 命令：`.venv-df/bin/python -B -m unittest tests.test_real_repo_teacher_5b -v`
- 常模：**Ran 9 tests in 63.043s — OK**（`ELAPSED=63.23`）。
- `-O` 模：`.venv-df/bin/python -B -O -m unittest tests.test_real_repo_teacher_5b -v`：**Ran 9 tests in 62.818s — OK**（`ELAPSED=63.37`）。

9 项测试覆盖：

1. `test_four_task_types_public_context_hidden_targets_and_role_projections`：四类任务构造、公开上下文/遮蔽目标、L1/L2/L3 投影合法性、目标不可见与 oracle 一致。
2. `test_offline_fixture_chain_reuses_4a_4b_queue_view_and_keeps_fields_separate`：四类任务 × 三角色离线 fixture 教师全链：4a 多候选（3 候选/工作项，36 候选）、4b 24 条评价、12 个队列候选、12 条 view、自含输入/输出/验证引用、字段分离、`admit_view` 拒绝、无目标泄漏、无私有 oracle 持久化、全记录 `training_eligible=false`。
3. `test_four_fim_conditions_teacher_wiring_visibility_and_negative_controls`：四条件可见性边界、queryable 工具观察分离、cache 失效/stale 负对照、tool_unavailable 越权候选拒绝与 UNKNOWN 非负样本、四条件 L3 教师接线。
4. `test_snapshot_tamper_cross_split_and_duplicate_supervision_not_degraded`：快照/目标/历史篡改检出、同组跨 split 拒绝、同组/重复监督统计不退化。
5. `test_verification_soft_score_not_gate_and_4b_samples`：四类任务验证正反例（含无 runner 的 UNKNOWN、no-op 重构 FAIL）、软分 0 不作门禁、坏评价器、4b 偏好/恢复样本、honest_unknown 不生成样本、`revise_offline` 失败→通过恢复、预算/过期/去重/中断 claim 防重复。
6. `test_breakpoint_recovery_budget_dedup_and_no_duplicate_teacher_calls`：ledger 完成后崩溃重放不重复调用、IN_FLIGHT 隔离、预算上限、队列去重与过期反馈。
7. `test_source_expansion_list_pending_no_clone_and_existing_verdicts_unchanged`：来源扩充清单未克隆/零网络/待批、既有 12 条口径未改判、生产 Store/来源注册表哈希未变、新模块无网络/密钥客户端引用。
8. `test_conditionized_teacher_rejects_tool_claim_and_stale_cache_candidates`：通过教师路径验证 cache 陈旧候选 FAIL、tool_unavailable 非法 claim 拒绝、gap 为 UNKNOWN，且仅对有效非 gap 候选做 4b 评价。
9. `test_single_candidate_and_failed_assessor_do_not_fake_4a_or_gate`：单候选响应不伪造 4a 候选、坏评价器不阻断验证/完成/准入。

### 2. 相关既有定向复核

命令：`.venv-df/bin/python -B -m unittest tests.test_real_repo_teacher_5b tests.test_real_repo_fim tests.test_eval_feedback_4b tests.test_multi_candidate_4a tests.test_role_queue -q`
结果：**Ran 46 tests in 107.363s — OK**（常模）；`-O` 模同集 **Ran 46 tests in 211.339s — OK**（`-O` 运行时与离线回放并行，耗时含资源竞争；全部通过）。

### 3. 历史不可变响应离线回放（口径不变）

`PYTHONPATH=. .venv-df/bin/python -B /tmp/lw_d_saved_proposal_replay_20261226.py`：

- manifest digest：`01cec1d73a6e8e7c00a9875fea0557889ba2298c4ca4c1c45f4761aa0930fa1f`；
- 10 题状态：`PASS` 8、`SAFE_STOP` 1、`FAILED` 1；`first_pass=8`、`business_pass=8`、`trace_complete=true`、`training_eligible=false`；
- `stage_counts`: `raw_model_pass=0`、`runtime_assembly_pass=5`、`recovery_pass=8`、`repair_pass=0`、`business_pass=8`；`failure_attribution`: `UNKNOWN_INSUFFICIENT_INFO=1`、`FORMAT_ERROR=1`；仅只读历史 Store、离线 transcripts，零真实 API。

### 4. D1/D2

`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`：**Ran 6 tests in 0.919s — OK**（按当前 `d1-d2/` 实际 discover 数）。

### 5. 全量双模（终局各运行一次）

两模各运行一次（同机后台并行，各 1393 项；正常模式日志 `/tmp/real_repo_teacher_5b_full_normal.log`，`-O` 模日志 `/tmp/real_repo_teacher_5b_full_optimized.log`）：

| 模式 | 命令 | 项数 | 耗时 | 结果 |
|---|---|---:|---:|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests` | 1393 | 5211.122s（`ELAPSED=5211.49`） | `FAILED (errors=6, skipped=1)`；**0 FAIL**；6 个 ERROR 全部为既有 `tests/test_supervisor_web.py::HttpServerTests` 在 `data_factory/supervisor_web.py::serve` 第 796 行 `HTTPServer((host, port), handler)` → `socket.socket` 时报 `PermissionError: [Errno 1] Operation not permitted`；1 个 skipped 为既有 `DF_T21`（`tests/test_data_factory.py`：`dataset extras absent: JSONL+Parquet acceptance not completed`） |
| `-O` 模 | `.venv-df/bin/python -B -O -m unittest discover -s tests` | 1393 | 5206.446s（`ELAPSED=5207.23`） | `FAILED (errors=6, skipped=1)`；**0 FAIL**；与常模完全相同的 6 个 `HttpServerTests` 回环 socket 环境 ERROR 与 1 个 `DF_T21` 跳过 |

6 个环境 ERROR 用例名（两模一致）：

1. `test_supervisor_web.HttpServerTests.test_get_six_routes_200_and_unknown_404`
2. `test_supervisor_web.HttpServerTests.test_serve_binds_ipv6_loopback`
3. `test_supervisor_web.HttpServerTests.test_signoff_confirm_false_not_counted`
4. `test_supervisor_web.HttpServerTests.test_signoff_missing_fields_400_no_execution`
5. `test_supervisor_web.HttpServerTests.test_signoff_not_wired_501_no_side_effect`
6. `test_supervisor_web.HttpServerTests.test_signoff_simulated_per_item_called_once`

上述 6 项错误均发生在 `socket.socket` 创建阶段（`PermissionError: [Errno 1] Operation not permitted`），与本工单改动路径无关，属于当前沙箱禁止本地回环 socket 的环境错误；**不记作代码通过，也不记作代码失败**。本工单新增的 9 项测试包含在这两次全量中并通过。按工单要求，此处如实区分环境 error 与代码失败，全量双模“退出码绿色”待守夜在无沙箱环境复核 `tests.test_supervisor_web.HttpServerTests` 后补证。

### 6. 冻结 diff 与零真实 API 核查

- 冻结 diff：`git diff --name-only -- behavior_proto data_factory/adapters/validator.py data_factory/common/schema.py data_factory/primitive_ingest.py data_factory/primitive_mining.py data_factory/primitive_variants.py reports/data_factory/semantic-kernel-v03 schemas` → **空输出（FROZEN_DIFF_RC=0）**。
- 零真实 API：`grep -nE 'httpx|requests|urllib|socket|http\.client|api_key|Authorization|Bearer|openai|deepseek|qwen|\.env' data_factory/real_repo_teacher.py` → 无命中；新增模块不导入网络/客户端库，测试全部使用内存 `FixtureTeacher`/临时 `Store`；未读取/打印密钥值，`configs/.env` 未改动。
- 试点红名自查：`grep -nE 'flatten|chain|from_iterable' data_factory/real_repo_teacher.py` → 无命中。
- `training_eligible`：新增/受检 Store 记录中未出现 `"training_eligible":true`；所有准入保持 `NOT_ADMITTED`/`formal_admission="unchanged"`。

## 测试改动清单

- 新增 `tests/test_real_repo_teacher_5b.py`（9 项，见上）。
- 未修改、未跳过、未放宽任何既有测试或断言；`DF_T21` 的既有缺依赖跳过口径不变。
- 未改动 `tests/test_supervisor_web.py`；全量中的 6 个该文件 ERROR 仍是沙箱禁止本地回环 socket 的既有环境错误（详见全量节）。

## 对 BIR/BCS 机制的改动

**无。** 未修改 `behavior_proto/`、`data_factory/adapters/validator.py`、Scorer、coverage 口径、`data_factory/common/schema.py`、`primitive_*`、`reports/data_factory/semantic-kernel-v03/`、`schemas/` 或冻结的 BIR v0.2 / BCS v0.1 / Primitive v0.2 / Validator 协议；未批准/安装任何 Primitive；未更改正式准入或训练导出开关。本工单仅在既有冻结形状之上增加教师侧任务投影与候选/验证/观察证据接线。

## 未做、限制与缺口

- 未做工单 6（八视图/训练消费）与工单 7（综合试生产）；未做真实教师 API 调用、真实外部仓库克隆/抓取、正式训练导出或正式来源登记。
- 未把 5前半 pending 来源记录写入生产 `data/index.sqlite`/`data/review/projects.jsonl`；测试只在临时 Store 验证既有注册/队列/view 机制，生产 Store 与来源表哈希未变。
- 修复任务为避免“父快照缺少 `element_type` 等辅助函数导致行为测试不可执行”，采用“子提交文件 + 真实父提交目标体回填”的自含回归快照；历史事实、父子 commit/文件/区间哈希仍由真实 Git 固定提交复核，报告中已明确标注 `snapshot_kind="child_file_with_parent_target_body_regression"`。
- 重构/修复的独立行为测试由离线 `FixtureTestRunner` 注入（测试内提供类型探针）；生产调用方未注入 runner 时只做快照/编译/目标函数检查，重构返回 `UNKNOWN`（不伪造 PASS/FAIL，也不作负样本）。
- L1/L2 验证是确定性结构/目标绑定/公开引用检查，不等同于语义证明；代码级独立验证由 L3 的 snapshot/apply/test 承担。
- 单候选 producer 响应不会伪造 4a 候选（遵守 4a 既有语义），view 记录仍会保存为 `NO_4A_CANDIDATE_BATCH`；4b 评价入口要求 4a `lw-decision-candidate`。
- 全量双模在沙箱中出现既有 `test_supervisor_web.HttpServerTests` 回环 socket 权限错误；代码失败为 0，但“全量双模退出码绿色”仍须守夜在无沙箱环境复核。

## 结论

**PASS（代码与离线验收；全量双模的 6 个沙箱 socket 环境 ERROR 已如实列出，待守夜沙箱外复核补证）。** 本工单在基线 `7f85518` 上完成工单 5后半的实现与定向验收，未 commit、未 push，留守夜最终核验与精确暂存提交。
