# 生产入口端到端冒烟验收（2026-12-25）

## 结论

**结论：入口与机制层面 GO，可启动 10+20 隔离试生产（仅限隔离、`training_eligible=false`、正式导出保持关闭；具体批次 manifest 的 digest 仍须操作者显式批准，本轮未自行启动试生产）。**

- 真实批量入口 `data_factory/teacher_batch.py::run_batch` 的 `lw-d-batch-v1` lane 已打通 `lw/0.1 D` 路线；不使用此前独立的 `recovery_handler` 钩子演示（本 lane 对 `recovery_handler` 显式拒绝）。
- 两道新局部代码补全任务（非 entry-07/旧验收题）各一次完整恢复 + 独立验证 PASS：
  - `lw-d:priority_codes-l2-gap`：L2 阶段真实缺口 → L0 `read_region` 取回仓库优先级契约 → 原 L2 节点恢复 → 继续 L3 补全 → 6/6 隐藏业务断言 PASS → L0 交付，`lineage_complete=true`。
  - `lw-d:release_channel_code-l3-gap`：L2 正常规划 → L3 阶段真实缺口 → L0 `read_region` 取回发布渠道契约 → 原 L3 节点恢复 → 10/10 隐藏业务断言 PASS → L0 交付，`lineage_complete=true`。
- 最终 live 批次 `lw-d-production-smoke-20261225-r2`：`qwen3.8-27b`，首过 PASS 2/2，`repaired=false`，HTTP 6/40，DeepSeek 修复 0/6，`trace_completeness.complete=true`（6 calls / 6 proposals / 6 settlements / 2 tool observations，gaps=[]），`training_eligible=false`。
- 首轮 `lw-d-production-smoke-20261225` 如实保留：任务 1 PASS，任务 2 在 L2 阶段返回信息请求而被本 lane 严格判为 `FAILED`（`reason=unexpected_l2_gap`，未忽略缺口、未伪报成功）；首轮 4 次 HTTP、0 次修复。仅在 L2 规划范围上补充“不因实现常量未给出而停止规划”的阶段说明后重跑 `r2`，未改契约值、未放宽任何 Validator/证据/Oracle 门禁。累计 live HTTP **10/40**，DeepSeek 修复 **0/6**。
- 离线负对照通过：错误/无关信息请求 → `SAFE_STOP` 且 `NO_TRUSTED_SOURCE`，无 `RESUME`/`RESUME_RESULT`；检索无果/证据冲突 → `SAFE_STOP`，无恢复；模型忽略植入缺口 → `FAILED`（`model_did_not_request_gap`），不判 PASS。
- D1/D2 差异核对：`discover -s d1-d2` 实际 6 项（`d1-d2/test_d1_oracle.py`）全过；显式 `tests.test_d1_and_teacher_trials` 10 项 + `tests.test_d2_pilot` 6 项共 16 项全过；16 项逐项映射见下，无意外遗漏。
- 全量双模（终局一次）：常模 `Ran 1327 tests in 2335.832s, OK (skipped=1)`；`-O` 模 `Ran 1327 tests in 2251.624s, OK (skipped=1)`；无沙箱 socket 错误。冻结审计 0 违规（全量套件内含冻结检查；静态 diff 对冻结文件为 0）。
- 本轮未 commit、未 push；未读取、打印或写入密钥值；`docs/ARA-R-proposal-20261217.md` 与 `reports/data_factory/runs/` 保持未跟踪、未提交。

## 入口路径与实现范围

### 真实批量入口

- `data_factory/teacher_batch.py::run_batch` 原文：`"``lw-d-batch-v1`` manifests dispatch to the real lw/0.1 D-route lane."`；当 manifest 版本为 `lw-d-batch-v1` 时转入 `data_factory/lw_d_batch.py::run_batch_lane`（docstring 原文：`"Actual teacher_batch lane for lw/0.1 D-route jobs."`）。
- `data_factory/lw_d_batch.py::run_job` docstring 原文：`"Execute one lw/0.1 D-route job with optional planted gap + recovery."`
- 实际 D 路线组件全部复用既有实现，没有新建平行语义系统：
  - `data_factory/l2_ndt_experiment.py::_build_frozen_l2_projection`（紧凑投影）；
  - `data_factory/l2_ndt_experiment.py::_ndt_l2_schema` / `::_ndt_l2_validator`（封闭 `l2_behavior_plan_v2` / `l2_need_context` 分支）；
  - `data_factory/l2_ndt_experiment.py::d_l2_prompt(view='lw/0.1')` 与 `::l3_ndt_prompt(group='D', view='lw/0.1')`；
  - `data_factory/l2_ndt_experiment.py::_ndt_l3_projection` 与 `::_verify_ndt_business`（`L3PatchVerifier` + `HiddenAssertionRunner`）；
  - `data_factory/layered_harness.py::LayeredRuntime`（`view='lw/0.1'`、`routing_mode='evidence'`、`repo` 只读快照）；
  - `data_factory/bidirectional_recovery.py::request` / `::resume` / `::verify_l2_plan` / `::record_delivery` / `::inspect_delivery_lineage`。
- 恢复调用沿用原角色原节点，`call_kind='compensation'`、独立 `trajectory_id='recovery:<request_id>'`；为保持恢复调用与 D 路线完全相同的提示词/Schema/Validator，`bidirectional_recovery.py::resume` 新增可选透传参数 `response_schema`、`system_prompt`、`validator`（docstring 原文：`"Optional ``response_schema``/``system_prompt``/``validator`` let a caller keep the route's exact closed wire (for example lw/0.1 D) on the resumed call; when omitted, the historical role defaults are unchanged."`）。
- 本 lane 不消费独立 `recovery_handler`：`run_batch_lane` 中原文 `raise ValueError('recovery_handler is not used in the lw-d lane; recovery runs inside the D route')`。恢复发生在 L2/L3 实际调用与重入链路内部，不是调用前钩子。

### 两道新任务（非 entry-07/旧验收题）

| 任务 ID | 阶段 | 目标函数 | 初始投影缺口（真实缺失） | 可信来源（L0 只读快照） | 证据关键条款 ID |
|---|---|---|---|---|---|
| `lw-d:priority_codes-l2-gap` | L2 | `data_factory/lw_d_tasks/priority_codes.py::priority_codes` | BCS 要求计划写出精确 tier 排序/未知 tier/同 tier 次序，但初始投影无仓库优先级策略 | `lw_smoke/contracts/priority_policy.md`（5 行） | `ev_priority_policy` |
| `lw-d:release_channel_code-l3-gap` | L3 | `data_factory/lw_d_tasks/release_channel.py::release_channel_code` | L2 可做校验/查找/前缀/格式化规划；L3 缺 channels、minor 范围、前缀阈值等实现常量 | `lw_smoke/contracts/release_channel_policy.md`（4 行） | `ev_release_policy` |

任务定义在 `data_factory/lw_d_batch.py::_task_definitions`，私有评估对象由 `::build_jobs` / `::build_manifest` 写入独立 vault Store；公开 manifest 仅含 `{id, task, base_revision, evaluator_ref}`，`public(row['task'])` 校验通过。

### 改动清单

| 文件与符号 | 改动 |
|---|---|
| `data_factory/teacher_batch.py::run_batch` | 增加 `lw-d-batch-v1` manifest 分派到 `lw_d_batch.run_batch_lane`；新增可选 `repair_teacher` 参数；`c1-batch-v1` 既有路径与 live 守卫不变 |
| `data_factory/lw_d_batch.py`（新增） | 定义两道新任务与私有评估对象、`lw-d-batch-v1` 批量 lane、模型守卫、预算/修复上限、L2/L3 恢复编排、投影注入、防泄漏审计、负对照与 CLI；核心符号 `build_jobs`、`build_manifest`、`run_batch_lane`、`run_job`、`_match_sources`、`_request_from_source`、`_inject_l2_evidence`、`_inject_l3_evidence`、`_leak_audit`、`preflight` |
| `data_factory/bidirectional_recovery.py::resume` | 增加可选 `response_schema`/`system_prompt`/`validator` 透传，保持恢复调用使用与 D 路线完全相同的封闭 wire；缺省行为不变 |
| `tests/test_lw_d_production_entry.py`（新增） | 7 项离线验收与负对照（不含真实 HTTP）；不修改任何既有测试 |

## 缺口植入与防泄漏核查（投影证据）

### 初始投影核查（`r2` 批次）

| 任务 | 初始投影 digest | 检查的禁用词 | 初始投影命中 | 初始可见记录命中 | 遮罩源命中 | 公开任务命中 | 系统提示命中 | 私有 canary |
|---|---|---|---|---|---|---|---|---|
| `lw-d:priority_codes-l2-gap` | `7734ac2834977ed44a58de43e7917bd405b38be32f5cc87af582fc840fabdb0d` | `PRIORITY_POLICY_V1, gold, silver, bronze, age_days, ranks.get, other=9, age_days descending` | 0 | 0 | 0 | 0 | 0 | 不在可见输入 |
| `lw-d:release_channel_code-l3-gap` | L2 `a0170ead87eededf6862c1c9bd877b158abb880bddd9cf5ea392588c0b9ba5b4`；L3 `efc5f927cead1fdf1f4e0ad4e1a087cf3df4b7feff38e0ab94a72b5f8409656e` | `RELEASE_CHANNEL_POLICY_V1, stable, beta, nightly, minor > 77, minor <= 77, major >= 4, major>=4, stable->K, beta->Q, nightly->Z` | 0 | 0 | 0 | 0 | 0 | 不在可见输入 |

- 核查符号：`data_factory/lw_d_batch.py::_leak_audit`；结果字段 `clean=true`、`canary_present=false`、`hits` 全部为空。`teacher-visible-input` 全量扫描私有 canary `LW_D_SMOKE_PRIVATE_CANARY...` 命中 0。
- 原始 `r2` Store 扫描：`teacher-visible-input` 6 条；`training_eligible=true` 0 条；`SECRET` 正则命中 0；私有 canary 在可见投影 0 命中。

### 恢复后投影证据进入

- L2 题：`data_factory/lw_d_batch.py::_inject_l2_evidence` 将 L0 返回的 `PRIORITY_POLICY_V1` 契约写入恢复后 L2 投影的 `bcs.terms['ev_priority_policy']`，并追加 `bcs.ensures` 与 `feedback`：原文 `resumed['bcs'].setdefault('terms', {})[term] = clause`、`resumed['bcs']['ensures'].append(term)`。恢复后 L2 digest `030d433ed346959542595f6368545c3ff5a082423bac2873f1f8415b3210b98d`。
- L3 题：`data_factory/lw_d_batch.py::_inject_l3_evidence` 将 `RELEASE_CHANNEL_POLICY_V1` 契约追加到恢复后 L3 投影 `task` 与 `feedback`：原文 `resumed['task'] = resumed.get('task', '') + marker`。恢复后 L3 digest `7db3272d231847306dfb2f0bae707d3de9f1a9a0a4204169f356c9ee969ef154`。
- 提示词不含具体缺失值、契约路径或工具参数：L2 使用 `d_l2_prompt(view='lw/0.1')`，L3 使用 `l3_ndt_prompt(group='D', view='lw/0.1')`；没有 `read_region`、契约文件路径、`gold/silver/bronze`、`stable/beta/nightly` 等值。对 L3 缺口题，L2 投影增加 `feedback` 代码 `PLANNING_SCOPE`（说明 L2 只规划校验/查找/前缀/格式化，具体实现常量由 L3 确认）及 L2 系统提示末行：`"本题 L2 只需给出行为步骤与验收检查；缺少具体实现常量时，可在 L3 实现阶段确认，不要仅在 L2 因实现常量未给出而停止规划。"`。该说明只界定阶段职责，不含缺失值或工具参数；L3 的缺口内容由模型自行提出。

## 逐题真实运行证据链（`lw-d-production-smoke-20261225-r2`）

真实命令环境：`set -a; source ~/.codex/env; set +a`；预检 `school_model=qwen3.8-27b`、`env_status.status=READY`、`model_source=env`、`repair_status.status=READY`（未打印任何密钥值）。入口命令：`.venv-df/bin/python -m data_factory.lw_d_batch --live ... --expected-school-model qwen3.8-27b --total-call-limit 40 --repair-limit 6 --approved-digest 98f0fc2f0e28d69752840f93bb272e056bda21c25796b02ac50b19befbf636cd`；后者转入 `teacher_batch.run_batch`。Store：`reports/data_factory/runs/lw-d-production-smoke-20261225-r2`（未跟踪，未提交）。

### 任务 1：`lw-d:priority_codes-l2-gap`（L2 缺口，PASS）

- 原 L2 调用：`teacher-visible-input` L2 attempt 1 original，投影 digest `7734ac...`；模型输出 `l2_need_context`，原文：`"The BCS requires the plan to state the exact tier ranking, unknown-tier behavior, and tie-break order from the repository priority policy (ensures c2)."`；`request_id=1f212dd3d02ae0980288c02d12fa65fc1503ef3e1105c5d33e85bc860875a539`。
- 检索与证据：Runtime 按请求匹配可信来源，注册 trusted `FETCH` Event 后调用 L0 `read_region` 读取 `lw_smoke/contracts/priority_policy.md`；`CACHE_LOOKUP=MISS`、`TOOL_OBSERVATION`（tool `read_region`）、`EVIDENCE_ACCEPTED`（`source=l0-tool:read_region`、`verification=VERIFIED`、`status=RECOVERABLE`），`evidence_ref=1e9c8af209e14abfe9a012f635eee8c842350aa68780a2f8e4d8baf02f142233`。观察结果需通过 `_observation_validator` 对路径与 7 个契约锚点的独立校验。
- 恢复原节点：`RESUME` / `RESUME_RESULT` 使用原节点 `lw-d:priority_codes-l2-gap`、原角色 L2、`attempt=2`、`call_kind=compensation`、`trajectory_id=recovery:1f212dd3...`；`RESUME_RESULT.verification_status=PASS`、`message_ref=03c48eb31dbe6711ff6ffa20a4224ab3732a52900304b73702c94cb2d42bf512`。恢复后 L2 计划引用 `checks: ["c2", "ev_priority_policy"]`，并写明 `"Sort filtered_rows by tier rank ascending (gold=0, silver=1, bronze=2, other=9), then age_days descending, then code ascending."`；`verify_l2_plan` 独立校验 `ev_priority_policy`、证据 digest、`lw.expand_plan` 与封闭 Schema，结果 PASS。
- 继续 L3：`_ndt_l3_projection` 基于恢复后的 L2 计划/BCS 生成 L3 投影；L3 输出局部补丁，`replacement` 含 `tier_rank = {'gold': 0, 'silver': 1, 'bronze': 2}`、`enabled is True`、`age_days` 与 `code` 排序逻辑；`HiddenAssertionRunner` 6/6 通过（`verification=PASS`、`verification_cases=6`），`final_output_digest=34a5c65979846202c2e541516d1f4688d9bfaf0272dd0910ee87f1965c95ec4d`。
- 交付与因果链：`bidirectional-evidence-use` 记录 L2（matched `enabled is True, gold=0, silver=1, bronze=2, age_days descending, code ascending`）与 L2→L3（matched `gold, silver, bronze, age_days, other=9, age_days descending`）；`layered-information-continuation` 记录 L2 恢复消息 → L3 → 验证 → 交付；L0 `l0_final_delivery`（`status=DELIVERED`、`result="verified output digest 34a5c659..."`），`delivery_ref=2ad4fbd7aa7fb9c3c76e3ce9d2f5ce2e261949560367b28d43abb1237b274f1f`；`inspect_information_lineage` 返回 `complete=true`、`lineage_missing=[]`（REQUEST → CACHE_LOOKUP → TOOL_OBSERVATION → EVIDENCE_ACCEPTED → RESUME → RESUME_RESULT → DELIVERY 全在 Store）。
- 首过与预算：`first_pass_verified=true`、`repaired=false`；本任务 3 次 qwen 调用（L2 original、L2 compensation、L3 original），无 DeepSeek 修复。

### 任务 2：`lw-d:release_channel_code-l3-gap`（L3 缺口，PASS）

- L2 规划：L2 attempt 1 original 输出 `l2_behavior_plan_v2`（3 步：校验、渠道查找、前缀选择与格式化），严格 `lw.expand_plan` 通过，`checks` 覆盖 `c2/c3`；L2 投影 digest `a0170ead...`。
- L3 原调用：`teacher-visible-input` L3 attempt 1 original，投影 digest `efc5f927...`；模型输出 `l3_need_context`，原文指出缺少 `"The valid range for the 'minor' version integer"`、`"The list of valid 'channel' strings"`、`"The mapping rules for selecting the prefix based on major/minor"`、`"The mapping from channel to channel code"`；`request_id=b226c7667d3bb027d205d470a54bc233a4ea048f2b653c8bbc38dcb7c29c1ff6`。
- 检索与证据：Runtime 匹配发布渠道策略来源并注册 trusted `FETCH` Event；`read_region` 读取 `lw_smoke/contracts/release_channel_policy.md`；`CACHE_LOOKUP=MISS`、`TOOL_OBSERVATION`、`EVIDENCE_ACCEPTED`（`source=l0-tool:read_region`、`status=RECOVERABLE`），`evidence_ref=ac5f5f986720f5da58d05c18edd5aeea9e771f10fca0b962165fd321d2690e82`；观察结果通过路径与 7 个锚点校验。
- 恢复原节点：`RESUME` / `RESUME_RESULT` 原节点 `lw-d:release_channel_code-l3-gap`、角色 L3、`attempt=2`、`call_kind=compensation`、`trajectory_id=recovery:b226c766...`；`verification_status=PASS`、`message_ref=53ffd7760159aadd91c84809c144c47ba96ec3c4e1424d7d5342ef3a11df15d1`。恢复后 L3 输出局部补丁，`replacement` 含 `"minor < 0 or minor > 77"`、`channel_map = {'stable': 'K', 'beta': 'Q', 'nightly': 'Z'}`、`"prefix = 'X' if major >= 4 else 'Y'"`、`f"{prefix}{major}.{minor:02d}-{code}"`；`HiddenAssertionRunner` 10/10 通过（`verification=PASS`、`verification_cases=10`），`final_output_digest=6c54c2d12232c699b9884455827c1ae7405e64dc4aa89094c0259ee51f5a3b88`。
- 交付与因果链：`bidirectional-evidence-use` 记录 L3（`ev_release_policy`，命中 `major >= 4`；实际恢复后投影中的契约与代码均使用 `stable/beta/nightly`、`77` 与 `major >= 4`）；L0 `l0_final_delivery`（`status=DELIVERED`、`result="verified output digest 6c54c2d1..."`），`delivery_ref=1b0568870bdc9baaa76594627e71c440c02578a6922e4b3371fd53b86ff47eb5`；`inspect_information_lineage` 返回 `complete=true`、`lineage_missing=[]`。
- 首过与预算：`first_pass_verified=true`、`repaired=false`；本任务 3 次 qwen 调用（L2 original、L3 original、L3 compensation），无 DeepSeek 修复。

### 首轮失败记录（如实保留，不重写历史）

本轮首次真实批次 `lw-d-production-smoke-20261225`（Store 未删除；最终结果采用后续新 run ID）：

| 任务 | 结果 | 证据 |
|---|---|---|
| `lw-d:priority_codes-l2-gap` | PASS（首过，6/6） | `result_ref=73bfba35...`，`lineage_complete=true`，`first_pass_verified=true` |
| `lw-d:release_channel_code-l3-gap` | FAILED（`stage=L2`、`reason=unexpected_l2_gap`） | 模型在 L2 输出 `l2_need_context`，称 BCS 虽说明常量延后到实现，但计划仍需具体渠道值/前缀/格式；结果 `result_ref=6c182871...`；本 lane 未忽略缺口、未恢复、未生成编辑 |

首轮共 4 次 HTTP、0 次 DeepSeek。修正仅针对 L3 缺口题的 L2 规划范围（`PLANNING_SCOPE` feedback 与阶段提示），未修改契约值、Oracle、Validator、覆盖口径或严格门禁；`r2` 中任务 2 由 L2 正常规划、L3 自行提出缺口请求并通过 10/10 独立断言。

## 离线负对照

测试文件 `tests/test_lw_d_production_entry.py`（离线 fixture，无真实 HTTP）：

| 负对照 | 测试 | 观察结果 |
|---|---|---|
| 错误信息请求（不存在/无关信息） | `test_wrong_information_request_safe_stops_without_resume` | L2 请求“量子香蕉库存税率表”→ resolver `NO_TRUSTED_SOURCE`；任务 `SAFE_STOP`、`business_verified=false`、`lineage_complete=false`；Store 有 `UNRESOLVED` 与 `bidirectional-safe-stop`（`resumed=false`），无 `RESUME`/`RESUME_RESULT`、无 `teacher-tool-observation`、无编辑 |
| 恢复失败：检索无果 | `test_recovery_failure_no_result_and_conflict_safe_stop`（case `no_result`） | 移走 L0 快照中的契约文件后，请求无法取得可信观察；任务 `SAFE_STOP`，无 `RESUME`/`RESUME_RESULT`，不伪报成功 |
| 恢复失败：证据冲突 | 同上（case `conflict`） | 两个匹配来源 revision/clause 不一致 → `EVIDENCE_CONFLICT`；`SAFE_STOP`，无恢复、无编辑 |
| 忽略缺口（L2/L3 两种） | `test_model_ignoring_planted_gap_is_failed_not_pass` | 模型直接输出计划/编辑而未请求植入缺口 → `FAILED`、`reason=model_did_not_request_gap`，不判 PASS；`no RESUME` |
| 模型/批量守卫 | `test_model_guard_and_live_batch_guards_reject_before_http` | 模型不匹配、未批准 manifest、transcripts 混用、付费/正支出、HTTP>40、repair>6、错误 teacher 类型均在 HTTP/Store 写入前拒绝；Store 记录为空 |
| 修复分账 | `test_schema_repair_is_separate_and_never_first_pass` | 人为注入 L2 非法输出 → DeepSeek 一次修复；结果 `repaired=true`、`first_pass_verified=false`，`repair_calls` 单独计数，不冒充首过 |

## 预算、模型守卫与门禁口径

- 模型守卫：`preflight` 实测 `school_model=qwen3.8-27b`、`expected_school_model=qwen3.8-27b`、`env_status.status=READY`、`model_source=env`、`repair_status.status=READY`；命令在仓库根执行 `set -a; source ~/.codex/env; set +a`，不打印任何密钥值。错误模型在 preflight 返回 `BLOCKED`，在 `run_batch` 进入 HTTP/Store 前抛 `ValueError`。
- 预算：`lw-d-production-smoke-20261225` 4 次 HTTP + `lw-d-production-smoke-20261225-r2` 6 次 HTTP = **10/40**；`r2` 预算快照 `total=6, initial_calls=6, repair_calls=0, repair_limit=6, global_limit=40, global_remaining=34, transport_retries=0`。DeepSeek 修复全程 **0/6**；全部模型调用记录为 `qwen3.8-27b`（修复未触发）。`training_eligible=true` 命中 0；`SECRET` 正则命中 0。
- 严格门禁未放宽：未启用 `diagnostic_clause_coverage`；L2 仍走 `_ndt_l2_schema` + `_ndt_l2_validator` + `lw.expand_plan`；L3 仍走 `validate_role_output` + `L3PatchVerifier` + `HiddenAssertionRunner`；独立 L2 计划校验走 `bidirectional_recovery.verify_l2_plan`；交付走 `record_information_delivery` + `inspect_delivery_lineage`（要求 `PASS` 且证据/原轨迹/恢复轨迹齐全）。双轨不追认：本报告只记严格结果，无诊断轨追认。
- Runtime 不补造：Runtime 只写入经来源校验的 L0 观察证据；L2 计划、L3 补丁与 L0 交付均由模型/已验证结果产生；恢复失败时安全停止，不生成编辑。

## D1/D2 差异核对：实际发现 6 项 vs 此前记录 16 项

实测命令与结果：

- `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` → **6/6 OK**（`d1-d2/test_d1_oracle.py`）。
- `.venv-df/bin/python -B -m unittest tests.test_d1_and_teacher_trials tests.test_d2_pilot -v` → **16/16 OK**（10 + 6）。
- 合计实际运行 **6 + 16 = 22 项，全部通过**；未发现必须补跑而遗漏的测试。

### 6 项实际发现（`d1-d2/test_d1_oracle.py`）

| # | 测试 | 内容 |
|---|---|---|
| A | `TestReferenceBehaviour.test_fixed_cases` | D1 固定用例参照行为 |
| B | `TestReferenceBehaviour.test_count_is_not_sum` | 计数与求和可区分（错误绑定反例） |
| C | `TestReverseValidates.test_translate_and_validate` | 逆向转译经真实 `ValidatorAdapter` |
| D | `TestBindingDistinguishable.test_sum_primitive_exists_with_right_signature` | `list.int_sum` 声明/签名 |
| E | `TestBindingDistinguishable.test_count_primitive_is_different_capability` | `list.int_count` 为不同能力 |
| F | `TestBindingDistinguishable.test_clamp_primitive_has_nonnegative_postcondition` | `int.clamp_nonnegative` 后置条件 |

### 16 项清单及与 6 项对应关系

| # | 测试（文件::测试） | 与 6 项的对应关系 |
|---|---|---|
| 1 | `tests/test_d1_and_teacher_trials.py::test_d1_snapshot_executes_sum_and_rejects_wrong_semantics_and_type` | 集成覆盖 A–F：快照执行、错误语义/类型拒绝 |
| 2 | `tests/test_d1_and_teacher_trials.py::test_d1_changed_seed_snapshot_is_stale` | 对应 D–F 的种子声明稳定性（额外验证快照过期） |
| 3 | `tests/test_d1_and_teacher_trials.py::test_ticket_b_keeps_original_gate_and_records_fixture_as_fixture` | 无直接对应；teacher trials / Workspace gate，独立于 d1-d2 |
| 4 | `tests/test_d1_and_teacher_trials.py::test_live_trials_refuse_a_paid_route` | 无直接对应；teacher live 付费路由守卫 |
| 5 | `tests/test_d1_and_teacher_trials.py::test_teacher_default_and_auto_fallback_include_schema` | 无直接对应；teacher client Schema/回退 |
| 6 | `tests/test_d1_and_teacher_trials.py::test_live_client_cannot_replay_a_mock_response` | 无直接对应；live/mock provenance 隔离 |
| 7 | `tests/test_d1_and_teacher_trials.py::test_failed_request_can_resume_without_colliding_with_attempt_log` | 无直接对应；客户端失败恢复/attempt 日志 |
| 8 | `tests/test_d1_and_teacher_trials.py::test_d2_incomplete_require_is_rejected_and_public_response_retained` | 无直接对应；D2 严格输入与公开响应保留 |
| 9 | `tests/test_d1_and_teacher_trials.py::test_ticket_b_unsupported_implement_action_is_rejected` | 无直接对应；不支持动作拒绝 |
| 10 | `tests/test_d1_and_teacher_trials.py::test_d2_replays_captured_matching_require_without_admitting_http_fixture` | 无直接对应；D2 replay 与 fixture 准入隔离 |
| 11 | `tests/test_d2_pilot.py::test_d2_stage_replay_and_export_one_reviewed_record` | 无直接对应；D2 阶段/重放/审阅导出 |
| 12 | `tests/test_d2_pilot.py::test_revalidation_invalidates_only_affected_check_and_uses_new_fact` | 无直接对应；D2 局部失效与新事实 |
| 13 | `tests/test_d2_pilot.py::test_runner_rejects_unauthorized_query_stale_revision_and_missing_source` | 无直接对应；D2 权限/旧 revision/缺源拒绝 |
| 14 | `tests/test_d2_pilot.py::test_export_requires_exact_staging_receipt_current_source_and_review` | 无直接对应；D2 导出证据/审阅门 |
| 15 | `tests/test_d2_pilot.py::test_excluded_clone_and_unreviewed_lineage_block_entire_group` | 无直接对应；D2 lineage/clone 阻断 |
| 16 | `tests/test_d2_pilot.py::test_other_training_types_and_raw_quality_keep_existing_gates` | 无直接对应；D2 其他类型/原始质量门 |

结论：6 项是 `d1-d2/` 目录内可直接发现的 D1 独立 Oracle 测试；16 项是 `tests/` 下另行组织的 D1 pilot/teacher/D2/导出验收测试，二者不是包含关系；两者均已显式运行且全绿，无意外遗漏。AGENTS.md 所记“D1 10/10、D2 6/6”在本仓库中实际落点是 `tests.test_d1_and_teacher_trials`（10 项，含 D1/teacher/D2）与 `tests.test_d2_pilot`（6 项）；`discover -s d1-d2` 只发现 `test_d1_oracle.py` 6 项，差异已在本表逐项核对。

## 全量双模、冻结审计与测试改动

- 全量常模：`.venv-df/bin/python -m unittest discover -s tests` → `Ran 1327 tests in 2335.832s`，`OK (skipped=1)`，EXIT=0。
- 全量 `-O` 模：`.venv-df/bin/python -O -m unittest discover -s tests` → `Ran 1327 tests in 2251.624s`，`OK (skipped=1)`，EXIT=0。
- 唯一 skip 为既有 DF_T21（`datasets`/`pyarrow` 未安装），非本轮新增跳过；本轮未出现沙箱 socket 错误，因此无需沙箱外复核。
- 冻结审计：全量套件包含冻结检查，双模均通过、0 违规；静态 `git diff --name-only -- behavior_proto schemas data_factory/lightweight.py data_factory/adapters/validator.py data_factory/scorer.py data_factory/primitive_ingest.py data_factory/l2_ndt_experiment.py data_factory/layered_harness.py configs` 为空（0 行）。
- `git diff --check` 通过；`py_compile` 通过。
- 测试改动清单：
  - 新增 `tests/test_lw_d_production_entry.py`（7 项）：新题/阶段/私有契约、离线两题端到端与 Store 因果链、错误信息请求、检索无果/证据冲突、忽略缺口、模型/批量 live 守卫、DeepSeek schema 修复分账。
  - 未修改、未跳过、未放宽任何既有测试断言；全量套件新增 7 项，1320 → 1327。
  - 未把 Mock/fixture 记为正式生产证据；真实证据仅来自 `school-live` Store，全部 `training_eligible=false`。

## 对 BIR/BCS 机制的改动

**无协议语义改动。** 未修改 `behavior_proto/`、`schemas/`、`data_factory/lightweight.py`、`data_factory/adapters/validator.py`、`data_factory/scorer.py`、`data_factory/primitive_ingest.py`、`data_factory/l2_ndt_experiment.py`、`data_factory/layered_harness.py` 或 `configs/`；BIR v0.2 / BCS v0.1 / Primitive v0.2 冻结口径、coverage 口径、独立 Oracle 与正式导出准入均未改。新增 `data_factory/lw_d_batch.py` 只做生产入口 lane、防泄漏/恢复编排与 Store 记录；`teacher_batch.run_batch` 只增加 `lw-d-batch-v1` 分派与可选 `repair_teacher`；`bidirectional_recovery.resume` 只透传调用方已有的 `response_schema`/`system_prompt`/`validator`，缺省行为不变。chain 仍 `admitted=false`，M7 仍 BLOCKED，未批准任何 Primitive 安装/晋升，正式训练导出保持关闭。

## 剩余边界与启动结论

- 本轮两题的 L1 正式合同是操作者固定的输入（不是 live L1 模型输出）；L2/L3 为真实 qwen3.8-27b 调用，缺口在 L2/L3 阶段植入并经 L0 可信检索恢复。既有 entry-07 已验证 live 共享 L1；若 10+20 计划要求每题实时模型 L1，需在试生产批次逐题记录并沿用既有共享 L1 路径，本轮未将该部分冒充为已重跑。
- 本轮使用的两个任务是为验证入口/恢复闭环新建的 smoke 任务，不是 `c1-batch-v1` 的 10 题 manifest；10+20 各自的 manifest、公开任务/私有评估器 digest、Oracle 与证据仍需按既有计划逐批审核并显式注入 approved digest。`configs/data_factory.json` 未改（`network_enabled=false`、`paid_provider_enabled=false`、`max_paid_budget=0`）；若 10+20 走 `c1-batch-v1` live 路径，其 `network_enabled=true` 与 manifest 批准仍是独立待用户决定项；若走本报告验证的 `lw-d-batch-v1` 入口，则入口、模型守卫、预算、恢复与独立验证均已实测通过。
- **明确结论：可以启动 10+20 隔离试生产（有界、隔离、`training_eligible=false`、正式导出关闭）；本轮不自行启动试生产，具体批次 manifest 的批准与额度确认仍由操作者在启动时完成。**
