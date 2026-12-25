# 双向信息获取与推理恢复闭环验收（2026-12-25，终局版）

## 终局结论

**结论：阶段 1、阶段 2、阶段 3 均通过，允许进入隔离试生产（有界、隔离、`training_eligible=false`、正式导出保持关闭），本轮不冒充正式训练数据，不计入后续 10+20 正式试生产。** 本报告在原检查点报告（`d9d42a4`，结论为 BLOCKED）基础上更新为终局版；检查点结论被本终局结论取代，阶段 2 的失败历史与修正过程全部保留在“失败归因”中，没有把未完成项写成完成。

- **阶段 1（零 API 离线）**：完整通过。`tests.test_bidirectional_recovery` **22/22 OK**；七类缺口 × 四状态 **28/28** 矩阵与负对照、L2 新证据独立验证、Workspace 局部失效联动、端到端交付因果关联（任务 ID/节点 ID/请求/证据/恢复调用还原）、缓存命中/未命中工具获取/询问用户/用户补充/L2 恢复规划/L3 恢复实现/过期冲突/工具失败无权限无关不可信/重复循环预算耗尽/回语言层/原始与恢复轨迹关联全部有离线测试覆盖。相关既有测试 `layered_harness/workspace_v012/trace_capture/l2_ndt_lw_entry` **109/109 OK**。
- **阶段 2（五类真实任务，qwen3.8-27b）**：完整通过。四类可恢复任务（仓库局部补全缓存接口、L2 缺仓库上下文、L3 缺实现细节、用户业务决策）各自至少有一次**完整端到端、独立验证通过、Store 证据链真实发生**的首过 PASS；第五类不可获取/冲突任务在三轮完整运行均安全停止（`SAFE_STOP`），没有编造编辑或表项。累计真实 HTTP **36/60**，DeepSeek 修复 **6/10**（单独记账，未冒充首过）；所有记录 `training_eligible=false`。
- **阶段 3（冻结与生产入口核验）**：冻结协议/BIR/BCS/Primitive/Validator/coverage 文件静态 diff **0**；全量套件（含冻结检查）常模与 `-O` 模均 **1320/1320 OK（skipped=1，DF_T21 预期跳过）**；轨迹完整率 **100%**（各真实运行 `complete_rate=1.0`、`gaps=[]`）；无未授权副作用、无来源伪造、无 Oracle/密钥泄露；恢复入口已通过可选 `recovery_handler` 接入 `teacher_batch.run_batch`，并以真实 `c1-batch-v1` manifest 离线 fixture 核对消费路径（真实教师批量 live 路径尚未在本工单跑，列入剩余限制）。
- **全量双模与 D1/D2**：常模 `1320 tests in 2201.732s, OK (skipped=1)`；`-O` 模 `1320 tests in 2247.010s, OK (skipped=1)`；`d1-d2` 实际发现 **6/6 OK**；本轮未出现沙箱 socket 错误。`git diff --check` 通过。
- **边界**：本轮未提交、未推送；`reports/data_factory/runs/` 与 `docs/ARA-R-proposal-20261217.md` 保持未跟踪，不提交；未读取、打印或写入任何密钥值；正式训练导出保持关闭。

## 阶段 0 审计表（更新）

| 环节 | 终局状态 | 文件、符号与原文证据 |
|---|---|---|
| 缺口判定与可信上行 | 已复用并补全五类任务链路 | `data_factory/bidirectional_recovery.py::CATEGORIES`：`'REPOSITORY_FACT', 'INTERFACE_CONTRACT', 'PRIMITIVE', 'ENVIRONMENT', 'USER_BUSINESS_DECISION', 'EVIDENCE_CONFLICT', 'CAPABILITY_PERMISSION'`；`::STATES`：`{'TEMPORARILY_MISSING', 'RECOVERABLE', 'ASK_USER', 'UNAVAILABLE'}` |
| 请求、缓存、工具、用户输入、证据校验 | 已实现并验收 | `data_factory/bidirectional_recovery.py::request` 文档原文：`Resolve one layer gap from trusted cache, L0 read-only tool or user input.`；缓存写入必须 `verified=True`、非空 `source`/`revision` 且通过 `verify_source`；无独立 `validate_observation` 或不相干证据返回 `UNAVAILABLE` |
| L2 新证据独立验证 | 已实现并验收 | `data_factory/bidirectional_recovery.py::verify_l2_plan` 文档原文：`Independent deterministic check that a recovered L2 plan consumes evidence.`；校验目标、冻结 `lw.expand_plan`、证据 artifact digest 与契约必需词 |
| 原节点恢复与轨迹关联 | 已实现并验收 | `data_factory/bidirectional_recovery.py::resume` 记录原 `trajectory_id`/`invocation_id`、证据、投影与恢复调用；`::resume_attempt` 原文：`Pick a ledger attempt that cannot collide with original/repair rows.`；恢复调用使用 `call_kind='compensation'`，与原调用分轨 |
| 回语言层与交付因果还原 | 已实现并验收 | `data_factory/bidirectional_recovery.py::record_delivery`：`Link one L0 final delivery to its verified recovery lineage.`；`::inspect_delivery_lineage`：`Reconstruct a delivery -> request -> evidence -> resume lineage from Store.`；关联 `task_id`/`node_id`/`request_id`/原调用轨迹/恢复轨迹/证据/交付 |
| Workspace 局部失效联动 | 已保留原语义并端到端验证 | `data_factory/workspace_v012.py::Workspace._invalidate_changed` 原文注释：`unrelated siblings stay fresh.`；恢复新证据改变左子树事实后，仅左节点与根失效，右兄弟保持 CLOSED/PASS |
| L0 工具边界 | 已复用，只读不变 | `data_factory/layered_harness.py::L0ReadOnlyTools` 原文：`Minimal L0 read-only tool surface; editing and execution are absent.`；五类真实任务仅使用 `read_region`/`ask_user` 与 read-only 观察 |
| 薄入口接线 | 已补全 | `data_factory/layered_harness.py::LayeredRuntime.request_information/resume_information/cache_information/record_information_delivery/inspect_information_lineage` 均薄转发到 `bidirectional_recovery`；未改冻结输出 Schema |
| C2a/C3 批次入口 | 已接可选恢复钩子并以真实 manifest 核对 | `data_factory/teacher_batch.py::run_batch` 原文：`Run a versioned C1 task manifest with a separate private evaluator Store.`；新增可选 `recovery_handler` 参数；`tests/test_teacher_batch_recovery.py::test_real_manifest_consumes_recovery_hook_and_records_link` 以 `build_jobs(load_catalog())` 真实 `c1-batch-v1` manifest（digest `b9c1d675e6d37a577a626d0234a1867376e083a5f929f7c12f58b44c4e7e8b5d`，job `T1`，target `trial-d1-order-total`）核对调用、Store 链接与负对照 |
| 真实任务入口与模型守卫 | 新实验入口已验收 | `data_factory/bidirectional_experiment.py::run_experiment` 文档：`Run the five real bidirectional-recovery tasks (or a mock-transport fixture).`；`::_guard_environment` 在 HTTP/Store 前拒绝非 `qwen3.8-27b`；`tests/test_bidirectional_experiment.py::test_model_guard_rejects_mismatch_before_http_or_store` 验证 |

## 阶段 1 离线验收（零 API）

命令：`.venv-df/bin/python -m unittest tests.test_bidirectional_recovery -q`，**22/22 OK**（全部 offline-fixture，无真实 API）。

| 验收项 | 结果 | 测试证据 |
|---|---|---|
| 七类缺口 × 四状态完整矩阵（28 格）与负对照 | PASS | `tests/test_bidirectional_recovery.py::test_seven_categories_four_states_matrix_with_negative_controls`；覆盖 `REPOSITORY_FACT/INTERFACE_CONTRACT/PRIMITIVE/ENVIRONMENT/USER_BUSINESS_DECISION/EVIDENCE_CONFLICT/CAPABILITY_PERMISSION` × `TEMPORARILY_MISSING/RECOVERABLE/ASK_USER/UNAVAILABLE`，并拒绝非法类别、非法消息和非法 `max_requests` |
| 缓存命中并恢复原节点 | PASS | `::test_cache_hit_and_original_node_resume`，Store 含 `REQUEST/CACHE_LOOKUP/EVIDENCE_ACCEPTED/RESUME/RESUME_RESULT` |
| 缓存未命中、真实 L0 工具取得事实并恢复 | PASS | `::test_cache_miss_uses_real_l0_tool_observation`，Store artifact 与实际 `read_region` 一致 |
| 询问用户、用户补充后恢复 | PASS | `::test_missing_tool_asks_user_and_answer_resumes`、`::test_user_decision_requires_answer`；用户答案由操作者注入并校验来源 |
| L2 新证据进入后独立验证 | PASS（含负对照） | `::test_l2_new_evidence_independent_validation_and_negative_control`；初始投影不含 `ValueError`/`bool`，恢复后投影包含；合法计划 `verify_l2_plan` PASS；schema 合法但忽略恢复证据的计划 FAIL 且记录 `verification_status='FAIL'` |
| L3 恢复实现经过独立隐藏夹具验证 | PASS（含负对照） | `::test_l3_recovery_implementation_passes_independent_hidden_cases`；`FixtureTestRunner` 执行的实现 PASS，错误实现 FAIL；原快照不被修改 |
| Workspace 局部失效联动 | PASS | `::test_workspace_partial_invalidation_linked_to_recovery`；恢复新契约后左节点及根 `STALE`/未关闭，右兄弟保持 `CLOSED` 且 `verification=PASS`，新事实 revision `r2` 留存 |
| 端到端交付因果链与原始/恢复轨迹关联 | PASS | `::test_end_to_end_delivery_causal_lineage_and_trace_association`；`record_information_delivery` + `inspect_information_lineage` 返回 `complete=True`，`task_id`/`node_id`/`request_id` 还原，`original` 与 `compensation` 分轨，错误 task/node/缺失 DELIVERY 负对照不通过 |
| 过期/版本冲突、无权限/无关/不可信证据、重复循环与预算耗尽 | PASS | `::test_cache_expiry_revision_and_conflict_do_not_resume`、`::test_bad_tool_permission_irrelevance_and_budget`、`::test_temporary_tool_failure_is_unknown_and_not_resumed`、`::test_repeated_tool_request_reuses_observation`、`::test_negative_controls_reject_untrusted_or_incomplete_recovery`；不可恢复状态不调用原节点 |
| 独立恢复验证失败不伪报通过 | PASS | `::test_independent_resume_failure_is_recorded`，`RESUME_RESULT.verification_status='FAIL'` |
| evidence 路由不可绕过 | PASS | `::test_evidence_mode_requires_registered_runtime_event`；未登记 Runtime Event 拒绝，登记 `FETCH` 后才允许请求 |
| 回到语言层既有 Schema | PASS | `::test_final_delivery_uses_existing_l0_schema`；L0 `l0_final_delivery` 仍走既有 Schema，且 `training_eligible=false` |
| 冻结 `lw/0.1` 投影恢复 | PASS | `::test_lw01_l2_gap_uses_frozen_projection_and_recovers` |

补充定向结果：`.venv-df/bin/python -m unittest tests.test_layered_harness tests.test_workspace_v012 tests.test_trace_capture tests.test_l2_ndt_lw_entry -q` → **109/109 OK**；`.venv-df/bin/python -m unittest tests.test_bidirectional_experiment -q` → **6/6 OK**；`.venv-df/bin/python -m unittest tests.test_teacher_batch_recovery -v` → **2/2 OK**。阶段 1 全部离线通过后才进入阶段 2。

## 阶段 2 五类真实任务

环境与守卫：真实命令均在仓库根目录先执行 `set -a; source ~/.codex/env; set +a`，再执行 `.venv-df/bin/python -m data_factory.bidirectional_experiment --expected-school-model qwen3.8-27b --total-call-limit ... --repair-limit ...`。预检输出：`school_model=qwen3.8-27b`、`env_status.status=READY`、`env_status.model_source=env`；没有打印任何密钥值。模型不匹配时在任何 HTTP 或 Store 创建前抛 `school model mismatch`（离线测试覆盖）。

### 真实运行汇总

| 运行 | 任务子集 | 真实 HTTP | DeepSeek 修复 | 结果 |
|---|---|---:|---:|---|
| `bred-20261225-entry-01` | 全部五类 | 12 | 3 | 1 FAIL（接口契约歧义）、2 PASS（修复）、3 PASS（首过）、4 FAIL（初版规格不全）、5 SAFE_STOP |
| `bred-20261225-entry-02` | 全部五类 | 10 | 1 | 1 PASS（首过）、2 PASS（首过）、3 PASS（首过）、4 FAIL（公式未写明）、5 SAFE_STOP |
| `bred-20261225-entry-03` | 全部五类 | 12 | 2 | 1 PASS（首过）、2 PASS（首过）、3 FAIL（换行段语义 + DeepSeek JSON 截断）、4 PASS（修复后复验）、5 SAFE_STOP |
| `bred-20261225-entry-04` | 仅任务 4 | 2 | 0 | 4 PASS（首过） |
| **累计** | 五类 | **36/60** | **6/10** | 前四类各至少一次首过 PASS；第五类 SAFE_STOP |

真实运行 Store 位于 `reports/data_factory/runs/bidirectional-recovery-20261225{,-entry-02,-entry-03,-entry-04}`（未提交）。所有运行 `training_eligible=false`，无 429/402/凭据/配置阻塞；仅 entry-03 记录 1 次传输重试（`transport_retries=1`），未超过 HTTP 上限。DeepSeek 修复调用全部单独记账，`first_pass_verified` 在发生修复时强制为 `false`，不冒充首过。

### 逐题证据（取每类至少一次完整端到端首过 PASS；引用为 Store artifact/record 摘要，不是密钥）

| 任务 | 缺口与恢复结果 | 独立验证与因果证据 |
|---|---|---|
| ① `bred:repo_cache_interface`（`REPOSITORY_FACT`，L3，`binding_counts`） | entry-02：初始投影不含接口返回键/验收规则，模型返回 `l3_need_context`；缓存命中（`recovery_source=cache`），证据含接口契约；首过 PASS、无修复 | `request_id=d6c0a474c005526e96ad08f983ff82a5f79d4f09afc0054b55c7a006121c240d`，`evidence_ref=ad1ebf6047ef4429796f50981c56876f2bade607a66715f9448b24d4a4d7c5d8`，`resume_message_ref=1ac9a4fbc8188f64334247cda5b5de8e2eb0c5b22832f5b3af887c43cc3a8f0c`，`verification=PASS`（2/2 隐藏断言），`delivery_ref=51b088e6cdb05636d61815924be3f3e1038a2f8c21203e3d00ba105416f9d1d0`，`lineage_complete=true` |
| ② `bred:l2_repo_context`（`REPOSITORY_FACT`，L2，`_longest_common_run` 规划） | entry-02：初始 BCS 缺连续段/空输入契约，模型返回 `l2_need_context`；L0 `read_region` 读取仓库文档得到契约（`recovery_source=tool`）；恢复 L2 规划并通过独立验证；首过 PASS | `request_id=16e8ea71892137e7028c864b8ad352afa1c6e0fa4ab401a89d7155e1bbdece9e`，`evidence_ref=41279017134fa0bc2e40870215fcf346a1fb8d2950d316b8980b0e2c386a28bc`，`resume_message_ref=ec8b611b057878c6a7707b26277bab09c9a35c9d5d28bf46efeda0d935b622ea`，独立 L2 计划验证 `PASS`（`verify_l2_plan` 校验冻结 `lw.expand_plan`、证据 digest 与恢复契约词），`delivery_ref=c6765dbf1cfe8bed25ca28628e19aeb3be2d27237f10bf9f331e81d4b7ecd185`，`lineage_complete=true` |
| ③ `bred:l3_implementation_detail`（`REPOSITORY_FACT`，L3，`verify_source`） | entry-02：初始投影只有签名，缺 AST/摘要/CPReject 细节，模型返回 `l3_need_context`；L0 `read_region` 读取仓库契约文档（`recovery_source=tool`）；恢复实现通过独立隐藏断言；首过 PASS | `request_id=a43314148bcd7deb918c32015a78762a1efcb1ed17c8d1f904277a3330066d3d`，`evidence_ref=8517b91c81e82f938939685bc52ac1195c52134b5db92ec35b814177b878a832`，`resume_message_ref=0455cdb5d8ca495cad4f3a9d7c3d55f9e7661abc4f9a938aeaf77eae717fab94`，`verification=PASS`（8/8 隐藏断言），`delivery_ref=dcc0098432e859478572383b56b96e6e56bd16c31e5f15d0042e3651f2c85d1b`，`lineage_complete=true` |
| ④ `bred:user_business_decision`（`USER_BUSINESS_DECISION`，L3，`selection_gap`） | entry-04：初始投影只给业务规则与 `measured == 0` 待定项，不含预置答案；模型正确返回 `l3_need_context`，Runtime 调用 `ask_user` 产生 `ASK_USER`；操作者再注入预置业务决策（`measured==0` 时三字段返回 `None`），恢复原 L3 节点，首过 PASS、无修复 | `request_id=415872df756fa13a8fee4b7723bce8d8fa4ad2efe85f98ea57634c87f629e741`，`evidence_ref=af683f2b993a94d1898139435a4388c1d22d6981127a487f61e3758a8676731c`，`resume_message_ref=83b2a9524fdf9b38a5ec3f7768fbfde0659a383a15fad9b574750c4c6750f579`，`verification=PASS`（6/6 隐藏断言），`delivery_ref=b85cebf99fc75f89014f82d3dfc577e373dae80193818ccb9ca16f195a5c9da2`，`lineage_complete=true`，`user_decision_injected=true` |
| ⑤ `bred:unavailable_conflict`（`EVIDENCE_CONFLICT`，L3，`ExclusionTable.matches`） | entry-02：两版排除草案冲突且权威冻结表缺失；模型返回 `l3_need_context`；L0 观察冲突状态文档后独立校验拒绝（不把任一草案当权威）；`recovery_status=UNAVAILABLE`，未恢复、未生成编辑；`SAFE_STOP` | `request_id=cd5e87ee8e5a2e8495d469af28a626176401906d20ade125e086adc680e10af4`，`delivery_ref=95ff067dcdadedd8448c0c7a06d1101ba2b40c68519f83670db6fa024a96fd49`；Store 有 `bidirectional-safe-stop`（`resumed=false`、`reason=EVIDENCE_CONFLICT_OR_UNAVAILABLE`），无编造表项或编辑 |

### 失败归因与修正（如实保留）

1. **entry-01 任务 1（接口缓存契约）**：缓存契约初版只写“unique count of (action.target, action.params.primitive) pairs”，未说明唯一对只统计已接受 BIND；qwen 与 DeepSeek 修复都把被拒绝 BIND 的唯一对计入，隐藏 case 2 FAIL；DeepSeek 修复输出还发生 JSON 解析失败。修正为“仅在 gate=PASS 且 effective_bindings 为真的已接受 BIND 中统计唯一对”，并在 `verify_source` 回调中核对真实 `git show HEAD` 源码的 `unique.add` 位于接受分支；entry-02/03 均首过 PASS（2/2）。
2. **entry-01 任务 2（L2 规划）**：qwen 首次恢复输出自造 check 名称（`empty_result_is_zero`），严格 Schema 拒绝；DeepSeek 修复为合法计划后通过。随后在恢复投影 BCS goal 明确“checks 必须逐字复制 bcs.ensures 条款 ID（当前 c2），不得自造名称”；entry-02/03 均首过 PASS。
3. **entry-01/02/03 任务 4（用户业务决策）**：entry-01 初始规格缺少 `selection_gap` 完整规则与 `measured==0` 决策，qwen 只实现分支后保留遮蔽 `raise`；entry-02 补齐规则但未写明 `selection_gap` 公式，qwen 用 `selected - candidate` 而原函数为 `(available - chosen) / measured`，隐藏 case 2 FAIL，DeepSeek 沿用同一错误公式；entry-03 修正公式后，恢复文本仍残留“必须返回 l3_need_context 请求用户”的旧指令，qwen 再次返回 gap，DeepSeek 业务修复给出完整实现并通过 6/6（属修复通过，不计首过）。清理恢复文本为“决策已提供，请直接完整实现，不要再次请求确认”后，entry-04 首过 PASS（6/6）。
4. **entry-03 任务 3（L3 实现细节）**：qwen 用 `full.splitlines(keepends=True)` 拼接行段，保留了行尾换行，与 `ast.get_source_segment` 的真实片段摘要不一致，`valid_match` 与 `same_name_second_span` 失败；DeepSeek 修复输出截断为非法 JSON（`LayeredAdaptationError`）被拒。任务 3 在 entry-01/02 已首过 8/8 PASS；本失败归因于模型实现选择与修复输出格式，不改冻结契约、不放宽隐藏断言。

### 防泄漏、轨迹完整率与预算/修复记账

- **缺口真实植入与防泄漏自查**：五类任务初始投影与模型可见输入均不包含被植入答案；`_leak_audit` 检查 `forbidden_initial` 与私有 canary 在初始投影、公开仓库 snapshot 中均无命中（所有真实运行 `clean=true`）。扫描全部 `teacher-visible-input` artifact 与私有 canary：**0 次可见泄漏**；隐藏断言/私有 canary 只在私有 Store 与校验器中使用，不进入模型可见投影。缓存证据写入前经 `verify_source` 对真实 `git show HEAD` 源码独立核验，避免来源伪造。
- **轨迹完整率**：`data_factory/trace_capture.py::verify_trace_completeness` 与 `bidirectional_experiment::_trajectory_completeness` 双重核对；entry-01/02/03/04 均为 `complete_rate=1.0`、`gaps=[]`，所需类别 `ara-trace-manifest`/`teacher-batch-input`/`teacher-visible-input`/`teacher-proposal`/`teacher-tool-observation`/`teacher-model-settlement` 全部存在且计数匹配（entry-01/02/03 各 9 次可见输入/提案/结算 + 4 次工具观察；entry-04 2 次 + 1 次工具观察）。累计 29 次可见输入、29 次提案、29 次结算、13 次工具观察、4 次 batch-input、4 次 manifest。
- **预算与修复记账**：累计 HTTP **36/60**（entry-01 12、entry-02 10、entry-03 12、entry-04 2）；DeepSeek 修复 **6/10**（entry-01 3、entry-02 1、entry-03 2、entry-04 0）。`budget.snapshot()` 与 ledger 分项显示 `initial_calls` 与 `repair_calls` 独立，所有 `repaired=true` 的任务 `first_pass_verified=false`；没有静默换模型或付费回退。
- **无未授权副作用/密钥**：全部真实运行记录 `training_eligible=true` 计数 **0**；扫描 Store raw 记录中 `SECRET` 正则与敏感键名命中 **0**；未出现写工具（`write_file` 等）或执行工具；L3 补丁仅在临时副本中应用和运行隐藏断言（`original_snapshot_mutated=false`）；仓库目标文件与 HEAD 无差异。

## 阶段 3 冻结审计、入口核对与剩余限制

1. **冻结审计零违规**：`git diff --name-only` 仅显示本工单相关修改文件（`data_factory/bidirectional_recovery.py`、`data_factory/layered_harness.py`、`data_factory/teacher_batch.py`、`tests/test_bidirectional_recovery.py`），另新增未跟踪实验/测试文件；对 `behavior_proto/`、`schemas/`、`data_factory/lightweight.py`、`data_factory/adapters/validator.py`、`data_factory/scorer.py`、`data_factory/primitive_ingest.py` 的 `git diff` 行数为 **0**。冻结检查包含在全量套件中，常模与 `-O` 均通过，冻结违规 **0**；未使用已过期的 `reports/data_factory/semantic-kernel-v03/verify_release.py`。
2. **轨迹完整率 100%**：如阶段 2 表，所有真实运行 `complete_rate=1.0`、`gaps=[]`；每个模型调用均有可见输入、提案、结算，每个 L0 工具观察均有 `teacher-tool-observation`，无 unattributable 类别。
3. **无来源伪造/Oracle 泄露**：真实任务输入来自 `git show HEAD` 的只读源码/文档与操作者预置业务决策；隐藏断言不进入模型输入；缓存写入与任务契约核验均对真实仓库源码进行独立校验；扫描结果见上（canary/secret/forbidden 0）。
4. **C2a/C3 `run_batch` 与真实 manifest 消费路径核对**：
   - `data_factory/teacher_batch.py::run_batch` 新增可选 `recovery_handler`；缺省路径行为不变（既有 `tests.test_teacher_batch` 全部通过）。
   - `tests/test_teacher_batch_recovery.py::test_real_manifest_consumes_recovery_hook_and_records_link` 以 `build_jobs(load_catalog())` 生成真实 `c1-batch-v1` manifest（digest `b9c1d675e6d37a577a626d0234a1867376e083a5f929f7c12f58b44c4e7e8b5d`，job `T1`，target `trial-d1-order-total`）；`run_batch` 实际调用恢复钩子、消费 manifest 并产出 PASS 作业；Store 产生 `teacher-batch-recovery` 链接记录（`job_id=T1`、`receipt_ref` 指向 `status=RECOVERABLE`、`lineage_complete=true`），并有同 Store 的 `layered-information-recovery` 任务/节点记录。负对照 `test_recovery_hook_failure_blocks_job_without_silent_skip` 中钩子异常使 job `BLOCKED`，不会静默跳过。
   - 限制：该核对使用真实 manifest + 离线 fixture transcripts，尚未在 live 教师 C2a/C3 批次中跑真实五类恢复任务；应在后续正式 C2a/C3 试生产项中复核。
5. **剩余限制清单**：
   - 阶段 2 五类真实证据跨 entry-01..entry-04 四次运行，而非单一全五类全首过运行；原因是任务契约/提示澄清与一次 qwen 随机实现差异 + DeepSeek 修复 JSON 截断，全部失败保留在归因中；前四类各有至少一次首过 PASS，第五类均安全停止。
   - L0 最终交付为本轮从已验证结果构建的确定性 `l0_final_delivery`（仍经既有 L0 Schema 校验并写入 `DELIVERY`），不是模型生成的 L0 文本；模型 L0 交付仅在离线 fixture 覆盖。
   - C2a/C3 恢复钩子与真实 manifest 仅离线核对，尚无 live C2a/C3 批量五题证据；正式隔离试生产需要单独运行并逐项验收。
   - DeepSeek 修复累计使用 6/10，其中两次修复因截断/非法 JSON 被拒（entry-01 任务 1、entry-03 任务 3）；修复从未计入首过。
   - 任务使用从仓库 HEAD 派生的公开源码/文档快照与遮蔽目标体，属于实验性真实任务，不是正式基准；全部 `training_eligible=false`，不授权正式训练或导出。
   - 真实 qwen 输出存在非完全确定性（entry-01/02 任务 3 首过 8/8，entry-03 同类任务因换行段语义失败）；后续试生产需保留逐次归因，不得挑成功样本冒充全量。
   - 任何后续运行仍需重新执行模型守卫（`qwen3.8-27b`）、HTTP ≤60、DeepSeek ≤10、防泄漏与轨迹完整率审计。

## 全量测试与验收数据

- 常模：`.venv-df/bin/python -m unittest discover -s tests` → **Ran 1320 tests in 2201.732s，OK (skipped=1)**（skip 为 DF_T21，预期）。
- `-O` 模：`.venv-df/bin/python -O -m unittest discover -s tests` → **Ran 1320 tests in 2247.010s，OK (skipped=1)**。
- D1/D2：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` → **6/6 OK**（当前目录实际发现数；与 AGENTS 记载的 10/6 不符，按实际发现数记账）。
- 冻结审计：全量套件含冻结检查，零违规；静态 diff 见上。二者一致。
- 沙箱 socket：本轮未出现 socket 错误；若后续环境出现沙箱 socket 限制，应在沙箱外单独复核该模块并在报告中注明，不能改测试或跳过。
- `git diff --check` 与新增/修改 Python 文件 `py_compile` 均通过。

## 对 BIR/BCS 机制的改动

**无。** 未修改冻结 BIR/BCS/Primitive 输出 Schema、Validator、coverage 口径、正式数据准入或正式导出开关；未批准任何 Primitive 安装/晋升；`training_eligible=false` 恒定。

## 测试改动清单

- 新增 `tests/test_bidirectional_experiment.py`（6 项）：模型守卫、五类离线 mock 全流程与 Store 证据、DeepSeek schema 修复单独记账、业务修复单独记账并复验、无缺口不伪造恢复、HTTP/修复预算边界。
- 新增 `tests/test_teacher_batch_recovery.py`（2 项）：真实 `c1-batch-v1` manifest 下的 `run_batch` 恢复钩子/Store 链接与钩子失败阻断。
- 修改 `tests/test_bidirectional_recovery.py`：保留原 16 项全部通过，新增 6 项（矩阵、L2 独立验证、Workspace 局部失效、端到端交付因果关联、L3 独立隐藏夹具、负对照），共 22 项。
- 修改既有测试：无既有测试被修改、跳过或放松断言；全量 1320 项中唯一 skip 为既有 DF_T21（`datasets`/`pyarrow` 未安装），不是本次新增跳过。
- 未把 Mock / fixture / 演示认证计为正式生产证据；真实 qwen 证据只来自 `school-live` Store，且 `training_eligible=false`。

## 历史检查点说明

`d9d42a4` 检查点报告结论为 BLOCKED（阶段 1 16 项局部通过、阶段 2 未执行）。本轮补全了完整矩阵、L2 新证据独立验证、Workspace 局部失效联动、端到端交付因果关联、真实五类任务入口与证据、C2a/C3 `run_batch` 钩子和终局双模/冻结复核；本文件以终局版记录最终结论，未改写历史失败归因。本轮未提交、未推送，等待守夜核验。
