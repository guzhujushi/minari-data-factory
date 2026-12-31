# TEST-AUDIT-05 · `l0_recovery.py` 逐文件测试审查

2026-12-31 · 执行模型 DeepSeek（ds） · 零真实教师调用

- 源文件：`data_factory/l0_recovery.py`
- 测试文件：`tests/test_l0_recovery.py`
- 设计真源：`docs/research/CORE_INVARIANTS.md`（CI-01..14）、`docs/research/CORE_ACCEPTANCE.md`（CA-01..10、T1–T8、四路对账）、`docs/research/SCHEMA_RESPONSIBILITY.md` L0 字段表与跨角色策略、`docs/research/CORE02_ROLE_CONTRACT.md` L0 本地工具，以及 `docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1/§2.2/§4.1/§4.2。
- 边界：只修改 `tests/test_l0_recovery.py` 与本报告；未改被测源文件、其他测试文件、设计书、冻结 BIR/BCS/Primitive、Validator、评分/coverage 口径或验收标准；未执行 `git add` / `commit` / `push`；未启用付费 API、未发真实教师调用；变异、探针与备份均在 `/tmp`，未落盘到仓库。
- 审查基线说明：`data_factory/l0_recovery.py` 在审查前已有 CORE-02a 的未提交 `abandon`/`l0_rec_abandonments` 工作树改动（`git diff` 为 `52 insertions(+), 6 deletions(-)`，不属于本单改动）；本单按当前工作树只读审查，源文件审查前后 SHA-256 均为 `c592050ec97b112f01fe3c3c18179b60545afbbe60a4b514e41e4914cf57906c`。

## 结论

1. **测试集改动**：删除整项测试 **0** 项；新增独立测试 **10** 项；强化既有测试 **5** 项；跳过 **0** 项、放宽断言 **0** 项。测试数量由 **6 项增至 16 项**。
2. **定向双模**：常模 `Ran 16 tests in 67.076s`，`OK`；`-O` 模 `Ran 16 tests in 66.953s`，`OK`；两模式 skipped=0。全部使用临时 `Store`、合成图/工件/工具结果与合成 `NodeEvidence`，零真实教师调用。
3. **删除核对**：既有 6 项均覆盖不同设计等价类或不同恢复/持久化路径，没有发现可以证明“完全等价且删后不降设计覆盖”的整项测试，故 **不删除**；候选重叠与保留理由见第 2 节。跨文件重复候选只上报，未改其他测试文件。
4. **发现 4 项实现与设计不一致/高风险边界（只上报，不改源文件，见第 5 节）**：
   - 响应 `source_refs` 只校验非空/唯一，未校验其来自已记录的检索/授权调查步骤；合成的 `forged:source` 可以被接受并落为事实来源，违反 `SCHEMA_RESPONSIBILITY.md` “`source_refs` Runtime 推导……回包无权编造工件来源”。
   - 响应 `source_metadata` 对非工具来源可接受调用方伪造的 `license`/`permissions`；只有已记录且带工具许可/权限的条目被锁定，违反 CI-13 与本文件“工具结果不自行赋权 / Runtime 推导”的边界。
   - `abandon(..., retry=True)` 在 `claim_count >= max_claims` 时先写 `ABANDONED` 与事件，再调用 `queue.retry` 抛出的 `ValueError("claim budget exhausted")` 未回滚或转终态，留下 pending 为空、request ABANDONED、work/node `FAILED_RETRYABLE` 且不可再领取的卡死节点。
   - `abandon` 不把 `l0_rec_requests.status` 改为 `ABANDONED`（该列 CHECK 仅允许 `WAITING`/`WOKEN`），而是另写 `l0_rec_abandonments` 并由公开读取接口叠加 `ABANDONED`；`node_export._l0_rows` 直接读原始 `status`，会把同一请求导出为 `WAITING`/`l0_not_woken`。这是状态口径与四路对账风险，详见 5.4。
5. **设计书问题**：共登记 **17** 条（L0-D01..L0-D17），涵盖矛盾/优先级、不完整（含判定表空格）、歧义、假定知识、不可验证；另附 L0 相关设计面完整性清单。所有条目只给建议，不修改设计书。
6. **变异自检**：5 处非等价手工变异全部被定向测试抓住（5/5）；另有一次等价探针（绕过 `found` 分支首个空 `artifact_refs` 检查，因 `_source_refs(artifact_refs)` 再次拒绝空值而未改变行为）如实记为等价变异。每次变异后从 `/tmp` 备份恢复，恢复后源文件 SHA-256 与审查前一致（`cmp`/`RESTORED=True`）。
7. **对 BIR/BCS 机制的改动**：无。本单未修改 `behavior_proto/`、`schemas/`、冻结 BIR v0.2/BCS v0.1/Primitive v0.2、`data_factory/scorer.py`、覆盖口径或正式准入/导出入口；所有测试均保持 `training_eligible=false`、`production_enabled=false`。

## 1. 审查基线与覆盖映射

### 1.1 文件与哈希

| 文件 | 审查前 | 审查后 | 说明 |
|---|---|---|---|
| `data_factory/l0_recovery.py` | `c592050ec97b112f01fe3c3c18179b60545afbbe60a4b514e41e4914cf57906c` | 同左（`cmp`/`RESTORED=True`） | 未修改生产文件；已有 CORE-02a 工作树改动按只读对象审查 |
| `tests/test_l0_recovery.py` | `38b407913c5428eb67bdb13ecc8629d901cfa889059f2e42b64ded265b34276e` | `45eb541eaca4c0926463b950deb9c84a5ca3d62d4973a356905254a0506e50ee` | 新增 10 项、强化 5 项；删除 0 项 |
| `reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md` | 不存在 | 本报告 | 仅审查报告 |

### 1.2 设计与测试覆盖总览

| 设计面 | 设计条款（真源原文要点） | 既有/新增覆盖入口 |
|---|---|---|
| 缺口请求绑定、WAITING 投影与查询顺序 | CI-05“缺口绑定任务/节点/工单/版本，先工件，再授权工具，再必要澄清”；P0 §2.1“收到缺口时先查有效项目工件，再调用授权工具，最后 ASK_USER”；§2.2 节点上行挂起 | 既有 `test_gap_request_waits_and_query_order_is_enforced_with_events`；强化 `nodes()` 投影；新增 `test_gap_request_rejects_invalid_envelope_and_unbound_work`、`test_request_hold_failure_rolls_back_and_allows_retry`、`test_lookup_steps_validate_outcomes_sources_and_authorization` |
| 事实响应、来源/许可/权限与禁止替节点作答 | P0 §2.1“返回事实和来源而不是替节点推理出答案”；§2.2“工具结果不自行赋权”；SCHEMA L0 `facts`/`source_refs`/`source_metadata`；CI-13 | 既有 `test_response_requires_facts_sources_and_forbids_node_answers`；新增 `test_response_requires_project_lookup_and_valid_fact_metadata`、`test_respond_envelope_boundaries_and_unknown_request_are_rejected`；未验证的伪造来源/权限缺口见第 5 节 |
| 精确唤醒、版本门禁与兄弟隔离 | CI-05“答复精确向下恢复”“错版响应唤醒节点”禁止；CI-09“精确失效、恢复、过期拒绝和重放去重”；T8“仅有效响应唤醒同一任务/节点/工单/版本” | 既有 `test_exact_wake_rejects_cross_node_task_and_work_item`、`test_stale_revision_response_is_rejected_without_waking`、`test_sibling_continues_dependency_waits_and_duplicate_response_is_idempotent`；新增 `test_two_tasks_with_same_node_id_wait_and_wake_independently`、`test_abandon_settles_request_without_response_and_frees_node` |
| 查询步骤幂等、冲突与终态冻结 | CI-09“重复消息幂等”；CA-05“重复提交……允许数均为 0”；CA-08 四路对账 | 新增 `test_stage_regression_step_replay_conflict_and_post_wake_freeze`；强化 `test_sqlite_reopen_restores_waiting_steps_and_idempotent_invocations` |
| L2 缺口答复精确交接 | CI-05、T5、CA-05；`resolved_l2_gap`“按同一 run、请求、任务、节点、队列工单、图修订连接请求与答复，另核对节点版本、缺口键及 `request.status='WOKEN'`” | 新增 `test_resolved_l2_gap_requires_exact_woken_identity_and_blocks_sibling_leak`；跨文件只读核对 `tests/test_node_acceptance.py` 的 `test_gap_crosses_roles_and_only_exact_response_releases_wait` |
| 持久化、重开恢复与既有表边界 | CI-09“异步逻辑队列持久化……恢复、过期拒绝和重放去重”；T8“持久化身份、预算、工件和未决调用，回放幂等” | 既有 `test_sqlite_reopen_restores_waiting_steps_and_idempotent_invocations`；强化冲突事件、WOKEN 请求重放与关闭权限断言 |
| 停止/放弃结算与失败路径 | CORE02 L0“`stop` 结算挂起请求”；CA-01“READY/WAITING/FAILED/UNKNOWN 或安全终止”；CI-10 有界停止 | 新增 `test_abandon_settles_request_without_response_and_frees_node`、`test_request_hold_failure_rolls_back_and_allows_retry`；`abandon(retry=True)` 预算耗尽卡死问题见 5.3、L0-D04 |
| 权限隔离与训练/生产边界 | CI-13“安全、来源、授权和准入全程继承”；P0 §2.2“节点 PASS 不自动获得训练资格”；SCHEMA L0“`l0_answer` 本身没有工具权限或对外发送能力” | 既有与新增测试的工具授权、来源元数据、跨任务/跨 Store 检查；各表/事件 `training_eligible=false`/`production_enabled=false` 断言 |

## 2. 删除清单与冗余证明

### 2.1 删除项（0 项）

| 删除项 | 理由 |
|---|---|
| 无 | 既有 6 项分别覆盖：挂起与查询顺序（第 1 项）、事实响应与许可继承（第 2 项）、跨 node/task/work 精确唤醒（第 3 项）、revision/node version 过期拒绝（第 4 项）、兄弟并进/依赖阻塞/重复响应（第 5 项）、SQLite 重开/冲突/既有表不破坏（第 6 项）。没有发现删除后该行为仍被等价覆盖且不降低核心设计语义的整项测试。 |

### 2.2 核对后保留的疑似重复候选

| 候选 | 为何不删 |
|---|---|
| `test_gap_request_waits_and_query_order_is_enforced_with_events` vs `test_gap_request_rejects_invalid_envelope_and_unbound_work` | 前者是合法请求→WAITING→三阶段顺序→步骤来源的正向状态流；后者是请求信封/图/节点/工单绑定/工作状态/类型边界的拒绝类。新增测试没有重复正向顺序断言，删前者会丢失合法查询链和投影验证。 |
| `test_response_requires_facts_sources_and_forbids_node_answers` vs `test_response_requires_project_lookup_and_valid_fact_metadata` | 前者覆盖空来源、顶层禁止字段、`facts.node_answer`、工具权限/许可篡改及合法工具来源继承；后者覆盖“没有项目工件查询不得 respond”、facts 空值/列表、未知/嵌套禁止字段、无绑定元数据及合法 facts 列表。两者是不同的输入等价类，非等价断言。 |
| `test_sibling_continues_dependency_waits_and_duplicate_response_is_idempotent` vs `test_sqlite_reopen_restores_waiting_steps_and_idempotent_invocations` | 两者都检查重复响应幂等，但前者首次响应的 `request/response` 位于同一运行上下文并验证兄弟完成、依赖阻塞、尝试次数与 `L0_WAKE_REJECTED_ALREADY_RESOLVED`；后者验证重开新 `Store` 后仍恢复到 WOKEN、请求/响应冲突事件及既有 6 张表不变。重复的是安全不变量，不是同一实验路径；保留两者能分别抓住内存态与持久化态回归。 |
| `test_stale_revision_response_is_rejected_without_waking` vs 新增的 stale step/request 断言 | 未新增独立重复测试；直接在既有 stale 测试中补充“图修订后不得追加工具步骤”“旧工单不能用新 revision 重新造请求”的状态一致性检查，行为面从单一 respond 扩展到步骤/请求，不构成重复。 |
| `test_sqlite_reopen_restores_waiting_steps_and_idempotent_invocations` vs `tests/test_node_acceptance.py::test_gap_crosses_roles_and_only_exact_response_releases_wait` | 后者是 L2→L0 跨角色交接，覆盖 L2 缺口键绑定、`resolved_l2_gap` 进入 L2 后轮与重领；前者是 L0 表自身的重开和幂等。不同层，且后者按工单只读，不删除。 |
| `tests/test_recursive_runtime.py::test_l0_stop_settles_request_without_wakeup`、`test_t8_interrupted_l0_request_is_abandoned_without_replay` vs 新增 `test_abandon_settles_request_without_response_and_frees_node` | 前者从 Runtime 入口验证 stop/中断后的任务终态与事件，后者直接验证 `L0Recovery.abandon` 对 request、pending、node 与 work 的结算、重试/终态路径和二次 abandon 拒绝。直接 API 的状态/失败路径未在 Runtime 测试中完整覆盖，保留两者。 |
| `test_recovery_rejects_queue_bound_to_different_run_or_store` vs 既有 `setUp` 单 Store 测试 | 前者是构造器隔离反面（run_id/store mismatch），后者是单 Store 正常路径；删除前者会丢失跨 run/store 绑定防串单检查。 |

### 2.3 断言放宽/跳过记录（无瞒报）

- **未跳过测试；未放宽任何 Validator、证据、权限、来源、准入或身份断言；未修改既有测试的预期以凑绿。**
- 新增了对既有测试的更强断言（见第 3.2 节），没有移除原有断言。
- 发现实现与设计不一致处未写入“期望当前错误行为为 PASS”的绿色断言；只新增设计可推导的合法/非法类，并把不一致单列于第 5 节。

## 3. 新增与强化测试清单

### 3.1 新增测试（10 项）

| 测试方法（`L0RecoveryTests`） | 对应设计条款（原文要点） | 覆盖内容与防的回归 |
|---|---|---|
| `test_gap_request_rejects_invalid_envelope_and_unbound_work` | CI-05“缺口绑定任务/节点/工单/版本”；CI-09“持久化身份”；CA-05“错唤醒=0”；CORE02 L0“Runtime 同时核对……” | 覆盖空白/非字符串身份、非正/布尔/浮点/字符串/空 revision、空白/非字符串 `requested_fact` 的类型边界；覆盖未知 task、非当前 graph revision、未知 node、缺失 work、把 sibling work 绑给 target、失败重试态 work 不能新建 gap，全部不产生 request/不改变目标节点；语义拒绝落 `L0_REQUEST_REJECTED` 事件。防非法身份或错误工单把节点挂起。 |
| `test_request_hold_failure_rolls_back_and_allows_retry` | CI-09“恢复/持久化”；CA-05“未结算冒充成功允许数=0”；CA-08 无孤儿；P0 §2.2 有界恢复 | 暂时替换 `queue.fail` 使其抛出，验证 `request_gap` 回滚已插入 request、写 `L0_REQUEST_REJECTED(queue hold failed)`、不写 `L0_GAP_REQUESTED`、保持 work/node CLAIMED；恢复后可同 invocation 成功重试并进入 WAITING。防“队列未挂起却留下幽灵 WAITING 请求”或失败后 invocation 永久卡住。 |
| `test_lookup_steps_validate_outcomes_sources_and_authorization` | CI-05“先工件，再授权工具，再必要澄清”；CI-13 授权/来源；T5“拒绝授权变体”；SCHEMA L0“stage/outcome/source_refs/tool_ref/authorization_ref/license/permissions 来自实际查询和已存在的授权” | 覆盖 PROJECT_ARTIFACT 非法 outcome、`found` 无 artifact_ref、空/重复 source_ref；AUTHORIZED_TOOL 非法 outcome、空 tool_ref、缺 authorization_ref、空 source_ref；`denied` 工具结果仍可进入 ASK_USER（不同结果类）且问题为空被拒；合法链的 stage/outcome/source_refs/权限字段落盘。防伪造成果、无授权工具、空来源与顺序旁路。 |
| `test_stage_regression_step_replay_conflict_and_post_wake_freeze` | CI-05“查询顺序”；CI-09“重复消息幂等、过期拒绝、重放去重”；CA-05“重复提交=0”；CA-08 原始记录 | 三阶段完成后禁止回退追加 artifact/tool（`query order regression`）；同 invocation 同 payload 重放返回同步骤且不新增事件；同 invocation 不同 payload 报 `L0InvocationConflict` 并记 `L0_STEP_CONFLICT`；同 invocation 被另一请求复用时拒绝；WOKEN 后旧步骤重放仍幂等、新步骤被拒且步骤数不变。防重复/冲突提交追加证据、查询顺序回退和终态篡改。 |
| `test_response_requires_project_lookup_and_valid_fact_metadata` | CI-05“先工件……”；P0 §2.1“返回事实和来源而不是替节点推理出答案”；P0 §2.2“工具结果不自行赋权”；SCHEMA L0 `facts`/`source_refs`/`source_metadata` | 无任何 `PROJECT_ARTIFACT` 步骤时 `respond` 被拒且不唤醒；覆盖空 facts（none/{}/[]）、列表空对象/标量、重复 source_ref、未知顶层字段、嵌套/规范化禁止字段、无绑定 metadata、非集合 metadata、缺 source_ref；合法 facts 列表可落库并唤醒。防无调查来源的事实响应、结构非法事实、结论字段绕过与元数据错绑。 |
| `test_respond_envelope_boundaries_and_unknown_request_are_rejected` | CI-09/T8“身份/版本绑定”；CA-05“错唤醒=0”；CORE02 L0“Runtime 同时核对任务、节点、工单、图版本与节点版本” | 覆盖 `request_id`/`invocation_id`/`task_id`/`node_id`/`work_item_id` 空白与非字符串、revision 0/负/bool/float/string/None 的拒绝前校验；未知 request_id 抛 `KeyError`；拒绝后无响应、原请求仍 WAITING、步骤不变。防非法身份或边界版本进入唤醒事务。 |
| `test_abandon_settles_request_without_response_and_frees_node` | CORE02 L0“`stop` 结算挂起请求”；CA-01“READY/WAITING/FAILED/UNKNOWN 或安全终止”；CI-09 恢复；P0 §2.2 状态区分 | `retry=True` 后 request 公开为 ABANDONED、`pending_requests` 清空、无响应、无 `L0_WAKE_ACCEPTED`、步骤不变、节点 READY；对已放弃请求再 respond 被拒、二次 abandon 与未知 request 被拒；重领 attempt=2 后可建新 gap；`retry=False` 最终置 work/node `FAILED_TERMINAL` 且不可领取。防“停止请求伪造事实响应”或悬空可唤醒请求。 |
| `test_two_tasks_with_same_node_id_wait_and_wake_independently` | T8“两个根……含同名节点及不同版本；仅有效响应唤醒同一任务/节点/工单/版本”；CI-09“精确恢复”；CI-05“兄弟答案不串入” | 同一 `run_id` 下两个 task 都含 `target`，分别挂起、分别记录 artifact；响应 task-1 后仅 task-1 READY，task-2 保持 WAITING 且无 response；拿 task-1 的 work item 冒充 task-2 被 `L0_WAKE_REJECTED_WORK_ITEM_MISMATCH` 拒绝；task-2 自己的有效响应才唤醒。防同名节点/同 gap_key 串单与错误兄弟唤醒。 |
| `test_resolved_l2_gap_requires_exact_woken_identity_and_blocks_sibling_leak` | CI-05“答复精确向下恢复”；T5；CA-05；RD-08 G2 `resolved_l2_gap` 精确实体连接 | 响应前后 `resolved_l2_gap` 的可见性变化；精确 `run/task/node/work/revision/node_version/gap_key` 才返回原响应；7 个维度任一错配返回 `None`；第二个 task 使用相同 gap_key 且已 WOKEN 时，两个 task 各自只读自己的 response。防旧版/跨任务/跨节点/同键兄弟答复泄漏进 L2 后轮。 |
| `test_recovery_rejects_queue_bound_to_different_run_or_store` | T8“持久化身份、预算、工件和未决调用”；CI-09 身份隔离；Context CORE02 开头“身份、权限、工单、验证状态与预算由 Runtime 持有” | 用不同 `run_id` 的 `NodeQueue`、以及不同 Store 但同 `run_id` 的 `NodeQueue` 构造 `L0Recovery.queue=`，均被 `ValueError` 拒绝。防 L0 读写与队列不属于同一运行/存储时串账。 |

### 3.2 强化既有测试（5 项）

| 既有测试 | 增补断言 | 设计依据 |
|---|---|---|
| `test_gap_request_waits_and_query_order_is_enforced_with_events` | 用 `queue.nodes("task")` 断言 target 投影为 `WAITING`/`L0_RECOVERY`/`l0_request_id`，sibling 仍 READY | P0 §2.2 可观测性；CI-05 兄弟可继续；防只修 `get_node` 而漏列表投影。 |
| `test_response_requires_facts_sources_and_forbids_node_answers` | 断言 4 个 `L0_RESPONSE_REJECTED` 事件的 `training_eligible` 与 `production_enabled` 均为 false | CI-13、P0 §2.2 节点 PASS/诊断不自动获得训练资格；防拒绝路径泄露权限标志。 |
| `test_stale_revision_response_is_rejected_without_waking` | 图修订后追加工具步骤被 `L0RecoveryError("...stale")` 拒绝且步骤数不变；用旧 work + 新 revision 新建请求被拒且 pending 不变 | CI-09“节点版本变化后消费旧证据”禁止；CI-05 错版拒绝；防旧请求在图修订后继续采集/重建。 |
| `test_sibling_continues_dependency_waits_and_duplicate_response_is_idempotent` | 延迟响应的不同 invocation 被拒时，断言 `L0_WAKE_REJECTED_ALREADY_RESOLVED` 恰为 1 条 | CI-09 过期/重复消息可查；CA-08 事件对账；防重复醒来无审计事件。 |
| `test_sqlite_reopen_restores_waiting_steps_and_idempotent_invocations` | 断言请求冲突事件 `L0_REQUEST_CONFLICT` 的内容；WOKEN 后原请求 invocation 重放仍返回 WOKEN 不增事件；响应冲突事件 `L0_RESPONSE_CONFLICT` 恰 1 条且请求仍 WOKEN；所有 steps/events 的 `training_eligible`/`production_enabled` 为 false | CI-09 重放/冲突幂等；CA-05/08 对账；CI-13 禁训边界；防重开/冲突路径覆盖历史或重复唤醒。 |

## 4. 技法逐项核对

### 4.1 等价类划分

- **查了什么**：请求身份（task/node/work/gap/description/invocation）、版本（`graph_revision` 合法/非正/错类型）、可选 `requested_fact`、图/节点/工单绑定状态、查询阶段（PROJECT_ARTIFACT/AUTHORIZED_TOOL/ASK_USER）、阶段 outcome（artifact `found`/`not_found`，tool `completed`/`unavailable`/`denied`/`error`，ask `asked`）、事实形状（dict/list/空/标量/嵌套禁止键）、来源与 metadata（空/重复/未绑定/非集合/权限升级）、唤起身份（task/node/work/revision/node_version/run）、请求状态（WAITING/WOKEN/ABANDONED/不存在）、队列状态（CLAIMED/FAILED_RETRYABLE/READY/FAILED_TERMINAL）。
- **补了什么**：新增 10 项对上述每个合法/无效类至少一个代表（见 3.1）；既有 6 项保留其已覆盖的正例；响应“合法列表 facts”与“缺失 artifact 查询”为既有未覆盖的合法/非法等价类。每条拒绝同时断言请求/响应/步骤或 node 状态没有被错误推进。
- **无适用/已上报**：工具 outcome 的完整取值集合与“artifact found 后是否必须继续工具/ASK_USER”在设计书未定义（L0-D02、L0-D03）；未把实现常量逐值锁成设计预期，只覆盖设计 T5 明确提到的 denied 变体。

### 4.2 边界值

- **查了什么**：`graph_revision` 0、-1、bool、float、string、None；空/纯空白身份和问题；facts 空 `{}`/`[]`/None；`max_claims` 恰耗尽时 `abandon(retry=True)`；WOKEN 后、ABANDONED 后、未知 request；任务同名节点跨两个 task；`node_version` 与 `graph_revision` 同时变化后的 stale。
- **补了什么**：`test_gap_request_rejects_invalid_envelope_and_unbound_work`、`test_lookup_steps_validate_outcomes_sources_and_authorization`、`test_response_requires_project_lookup_and_valid_fact_metadata`、`test_respond_envelope_boundaries_and_unknown_request_are_rejected`；在既有 stale 测试中补步骤/重建请求边界。
- **未补与原因**：`abandon(retry=True)` 恰耗尽预算的边界未写成绿色断言，因为实测它会留下卡死状态（5.3）；按工单不把 bug 锁成正确，改上报。`request_gap` 排队等待检查的“已有一个 WAITING”分支在公开 API 下先被 work 状态检查拦截，单独可达性不足，未人为改 DB 造测试；设计状态表见 L0-D04/D06。

### 4.3 判定表

- **查了什么**：阶段（artifact/tool/ask）× outcome（found/not_found × completed/unavailable/denied/error × asked）；artifact × tool fields；tool × missing tool_ref/authorization_ref；请求状态（WAITING/WOKEN/ABANDONED）× 响应类型/身份；task × node × work × revision × node_version；`retry` 布尔 × 队列状态。
- **补了什么**：新增查询步骤拒绝表、响应缺失 artifact 表、跨任务真实 work 串单表、`resolved_l2_gap` 七维错配表、`abandon` retry/terminal 表（后者对设计空白处仅按其参数可观察语义测试，详见 L0-D04）。
- **判定表空格（设计洞，不自行定预期）**：artifact `found` 后是否必须执行 tool/ASK_USER（L0-D02）；同阶段重复调用是否合法（L0-D12）；响应同时存在坏 payload、错身份、已结算时的错误优先级（L0-D07）；`abandon` 的 retry 类型与失败补偿（L0-D04）；图修订只影响其他节点时旧请求失效粒度（L0-D05）。

### 4.4 状态迁移

- **查了什么**：合法迁移：请求创建 `WAITING`→`WOKEN`（响应）/`ABANDONED`（放弃）；节点 `READY→CLAIMED→WAITING→READY`、`WAITING→FAILED_TERMINAL`；步骤 artifact→tool→ask；队列重试 `attempt 1→2`；重开 `WAITING/WOKEN` 恢复。非法迁移：未 artifact 即响应、WOKEN 后追加步骤/重复响应、ABANDONED 后响应、stale 后步骤/响应、跨 task/node/work/revision、未到达阶段先 tool/ask、阶段回退、non-claim work 请求、hold 失败。
- **补了什么**：新增 `test_stage_regression...`、`test_response_requires_project_lookup...`、`test_abandon...`、`test_two_tasks...`、`test_resolved_l2_gap...`；既有 stale 测试增加步骤/请求迁移断言。
- **未覆盖/上报**：`abandon(retry=True)` 的失败迁移未定义且存在 5.3 的部分成功问题；在途调用中断与 L0 请求恢复的状态口径见 L0-D13。

### 4.5 成对组合

- **查了什么**：高风险对：`WAITING` × sibling READY；artifact/tool outcome × authorization/license/permissions；task/node/work/revision × wake；WOKEN/ABANDONED × response invocation；两个 task 同名 node × same gap_key；claim budget × abandon(retry=True)；图 revision × stale step/wake；`facts` × forbidden key × metadata。
- **补了什么**：新增 `test_two_tasks...`（同名节点高风险隔离对）、`test_abandon...`（预算/停止对，暴露出 5.3）、`test_lookup_steps...`（denied × ASK_USER）、`test_stage...`（重放/冲突 × WOKEN）、`test_request_hold_failure...`（队列失败 × 回滚重试）。
- **无适用**：真实并发线程/多进程重入不在本文件零 API 单测范围；仅以交错调用和重开 Store 模拟可见顺序。

### 4.6 错误猜测

- **查了什么**：空/空白/非字符串身份与问题、零/负/bool/float/string/null revision、缺失/错误 task/node/work、错误 outcome、缺失 tool_ref/authorization_ref、空/重复 source_refs、空/嵌套/规范化禁止 facts、未知响应字段、未绑定 metadata、未知 request_id、重复/冲突 invocation、二次 abandon、跨 task 同名节点、跨 run/store 队列。
- **补了什么**：同上新增方法及既有强化断言；`test_request_hold_failure...` 覆盖外部队列写入中断后的补偿恢复。
- **未写绿色断言**：伪造 `source_refs`、伪造非工具 metadata 与预算耗尽 abandon 的真实错误行为（第 5 节），以免把当前 bug 锁成正确。

### 4.7 属性与蜕变

- **查了什么**：执行幂等（同 invocation 同 payload 重放不新增步骤/事件/响应）、冲突不覆盖原记录（改 payload 报 conflict，计数保持）、跨重开一致性（Store 重开后 request/steps/projections 与原值相同）、精确连接不变性（`resolved_l2_gap` 在多 task 同 gap_key 下不串值）、终态冻结（WOKEN/ABANDONED 后不允许新步骤/新响应改变状态）、训练/生产权限关闭不变性。
- **补了什么**：新增 `test_stage_regression...`、`test_sqlite_reopen...` 强化、`test_resolved_l2_gap...`、`test_abandon...`、`test_request_hold_failure...`；这些是属性/蜕变断言，不只是单例返回值。
- **无适用**：没有为任意 JSON 顺序另写纯 `canonical` 属性测试；`_json_value` 的 canonical/安全序列化由 `common/storage` 及既有其他文件负责，本文件只验证持久化重放等价性。

### 4.8 权限/隔离反面、预算与中断交互、失败路径与部分成功

- **查了什么**：授权工具字段不得出现在 artifact/ask 步骤；工具 `denied`/缺失授权；工具许可/权限不得升级；响应来源/元数据继承；跨 task 同节点与跨 run/store 队列隔离；`abandon(retry=True/False)`；请求 hold 失败的删除回滚；预算耗尽 × abandon（发现 5.3）。
- **补了什么**：新增 `test_lookup_steps...`、`test_response...`、`test_two_tasks...`、`test_abandon...`、`test_request_hold_failure...`、`test_recovery_rejects_queue...`。
- **失败路径未修问题**：5.1–5.4 的实现/设计差异均只上报；`abandon` 的失败补偿建议单独修复单处理，本单未改源文件。

## 5. 实现与设计不一致 / 高风险发现（只上报，不修源文件）

以下探针均使用临时 `TemporaryDirectory`/`Store`，未启用网络或真实教师。探针只用于确认当前工作树行为，未把错误行为写成新测试的绿色预期。

### 5.1 L0-I01：响应 `source_refs` 未绑定到实际调查步骤

- **位置**：`data_factory/l0_recovery.py::_validate_response`（`refs_value = _source_refs(source_refs)`，约 1061 行）；设计原文见 `docs/research/SCHEMA_RESPONSIBILITY.md` L127 “`source_refs` | Runtime 推导 | 从实际检索/授权查询步骤绑定，回包无权编造工件来源”与 L132 “`observed_facts`、`source_refs` 只能由受信调查路径提供”。
- **实测**：对同一 request 仅记录 `PROJECT_ARTIFACT` 步骤 `source_refs=("project:x",)` 后，调用 `respond(... source_refs=("forged:source",))` 被接受并写入 `response_id`；实现没有检查 `set(refs_value) <= recorded_step_source_refs`。
- **影响**：CI-05、CA-05、CA-08；模型/L0 回复可以伪造未发生检索的来源，四路对账会得到无源事实；也会使“兄弟答案/隐藏来源”经来源字段进入后续 L2 `gap_response`。
- **建议**：在写入响应前计算该 request 已记录步骤的 source_refs 并集（按 stage/授权约束），拒绝任何未记录的响应来源；必要时要求工具/用户澄清的最小来源集合。

### 5.2 L0-I02：非工具来源的 `source_metadata` 可被响应调用方写入伪造许可/权限

- **位置**：`data_factory/l0_recovery.py::_validate_response`（约 1066–1082 行）只检查 `meta_refs.issubset(set(refs_value))` 及 `_inherit_source_metadata` 返回的工具条目原样相等；对没有工具权限的 artifact/用户来源，`inherited_metadata` 为空，因而允许任意 license/permissions；`_normalise_source_metadata` 只要求 `source_ref` 非空及 `safe` JSON。
- **实测**：仅记录 `PROJECT_ARTIFACT`（`source_refs=("project:x",)`）后，`respond(... source_refs=("project:x",), source_metadata=({"source_ref":"project:x","license":"FAKE","permissions":["write"]},))` 被接受，返回响应保存 `license="FAKE"`、`permissions=["write"]`。
- **影响**：CI-13 与 P0 §2.2“工具结果不自行赋权”；SCHEMA L0 L128 规定 `source_metadata` 由 `L0Recovery._inherit_source_metadata` 继承调查步骤记录，响应不应新增许可/权限；下游消费者可能把该 metadata 当作真实授权。
- **建议**：忽略或拒绝调用方传入的 `source_metadata` 中除已记录步骤继承值外的所有权限字段，按步骤生成唯一投影；增加伪造/缺权/多工具冲突反例。

### 5.3 L0-I03：`abandon(retry=True)` 在重试预算耗尽时留下不可领取的 `FAILED_RETRYABLE` 节点

- **位置**：`data_factory/l0_recovery.py::L0Recovery.abandon`（约 1331–1352 行）先提交 `l0_rec_abandonments` 与 `L0_ABANDONED`，退出事务后才 `self.queue.retry(...)`；`data_factory/node_queue.py::NodeQueue.retry`（约 666–671 行）在 `node["claim_count"] >= self.max_claims` 时抛 `ValueError("claim budget exhausted")`。
- **实测**：`max_claims=1`，claim target、创建 request 后调用 `abandon(..., retry=True)`：抛出 `ValueError("claim budget exhausted")`；随后 `get_request` 为 `ABANDONED`、`pending_requests` 为空、`queue.get(work)` 与 `queue.get_node(target)` 均为 `FAILED_RETRYABLE`、再次 `claim` 抛 `node is not dispatchable: FAILED_RETRYABLE (FAILED_RETRYABLE)`。
- **影响**：CI-10“有界停止/耗尽终态”、CA-01“安全终止”、CA-05“未结算冒充成功=0”；节点既不是可重试也不是终态，pending 又消失，恢复调用可能永远收不到该节点结果。
- **建议**：把请求结算与队列状态迁移放入同一补偿协议；若 `retry` 被队列拒绝，明确转为有原因的安全终态（或保留可重试状态并返回可重查错误），不得只留下半结算。

### 5.4 L0-I04：ABANDONED 只在侧表叠加，原始状态与导出视图不一致

- **位置**：`data_factory/l0_recovery.py::SCHEMA` L207 `status TEXT NOT NULL CHECK(status IN ('WAITING','WOKEN'))`；`abandon` L1340 只插入 `l0_rec_abandonments`；`_get_request` L478–479 读取时叠加 `value["status"] = "ABANDONED"`；`data_factory/node_export.py::_l0_rows` L741–773 读取原始 `l0_rec_requests` 并以 `request_row.get("status") != "WOKEN"` 标记 `l0_not_woken`，L826 起的 `input.request.status` 也写原始 `WAITING`。
- **影响**：CA-01/CA-07/CA-08 的持久状态与导出对账出现双口径：公开 API 看到 ABANDONED，导出输入看到 WAITING 且只进入缺省 exclusion，无法从行内明确区分“停止/放弃”与“尚未答复”。本单不擅自改 schema，亦不把该差异藏掉。
- **建议**：为 request 定义单一权威状态（或在导出层显式解析 abandonment 并输出 `abandoned`/reason 字段），固定 WAITING/WOKEN/ABANDONED/UNKNOWN 的导出映射与分母。

### 5.5 额外需要澄清的实现边界（非单独 bug）

- 图修订只改 sibling 而 target 的 `node_version` 不变时，`_append_step_in_tx` L891–892 仍因 `graph.revision != request["graph_revision"]` 判 stale，`respond` L1146–1150 也按 request graph revision 拒绝；旧 request 在 `L0Recovery` 中保持 WAITING，只有 `RecursiveRuntime` L297–300 负责 `abandon`。这与 CI-14“未受影响的合法工件可复用”存在张力，见 L0-D05，不能在本单自行决定粒度。
- `_validate_response` 先做 facts/source/metadata 校验，再检查 request 是否 WOKEN、task/node/work 是否匹配；同一调用同时“坏 payload + 已结算/错身份”时返回哪种异常与事件没有设计优先级，见 L0-D07。

## 6. 设计书问题（只建议，不落盘修改）

### 6.1 矛盾与优先级未定

| 编号 | 条款位置 | 问题类型 | 证据（原文引用/位置） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| L0-D01 | `CORE02_ROLE_CONTRACT.md` L43；`SCHEMA_RESPONSIBILITY.md` L116、L126–132；`data_factory/l0_recovery.py::respond` | 矛盾/职责边界 | CORE02：“模型用 `fact` 摘要/选择实际观测值，Runtime 比对真实来源和原始值后回注”；SCHEMA：“`facts` Runtime 推导 / 模型填……Runtime 以请求中的 `requested_fact` 作为键，核对真实观察后生成可信事实信封”“`source_refs` Runtime 推导……回包无权编造工件来源”；但 `respond` 直接接收调用方的 `facts/source_refs/source_metadata`，同时 `role_schema.l0_answer` 又自行比较观察值。 | 无法判定伪造来源/权限应由 `role_schema` 还是 `L0Recovery.respond` 拒绝；当前出现 5.1/5.2；直接 L0 测试与 Runtime 测试可能互相补洞。 | 明确分层契约：模型 wire/观察校验收口于 `role_schema` 或 `L0Recovery.respond` 中的唯一层；`respond` 对来源/权限做 Runtime 推导或要求受信证据句柄，禁止接受未记录来源。 |
| L0-D02 | `CORE_ACCEPTANCE.md` T5；`CORE_INVARIANTS.md` CI-05；`SCHEMA_RESPONSIBILITY.md` L132；`l0_recovery.py::_validate_response` | 歧义/判定表空格 | T5：“制作事实初始可用、可由授权工具取得、必须澄清及拒绝授权的变体”“事实现成时不造缺口”；CI-05：“先工件，再授权工具，再必要澄清”；SCHEMA：“Runtime 保留先查项目工件、再走授权工具、最后才请求澄清的顺序。”未说明 `PROJECT_ARTIFACT` 为 `found` 后是否必须继续 tool/ask，还是可立即 `respond`。 | 现有 `test_exact_wake...`/`test_stale...` 在只记录 artifact 后成功 `respond`，但读者无法从设计书推导这是合法早停还是遗漏；新测试无法覆盖“found 后立即答复”的正反边界。 | 补阶段判定表：artifact found 即可 answer；not_found/部分命中才进 tool；tool denied/error/unavailable 才进 ASK_USER；每格记录跳过原因与事件。 |

### 6.2 不完整 / 判定表空格 / 输出契约缺失

| 编号 | 条款位置 | 问题类型 | 证据（原文引用/位置） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| L0-D03 | `SCHEMA_RESPONSIBILITY.md` L132；`CORE02_ROLE_CONTRACT.md` L43；`l0_recovery.py::_ARTIFACT_OUTCOMES/_TOOL_OUTCOMES/_prepare_step` | 不完整（枚举未定义） | SCHEMA 只说 stage/outcome 来自实际查询；CORE02 只列 `lookup/clarify/stop`；代码采用 `found/not_found`、`completed/unavailable/denied/error`、`asked`，设计书未给出集合、必填字段与转移结果。 | 新增测试只能按实现常量选 `denied` 等代表；无法判断 `denied`/`unavailable` 是否必须继续 ASK_USER、`error` 是否终态、`found` 是否必须带 artifact_refs。 | 在 L0 Schema 明确 outcome 枚举及每类下一步/必需证据；把 `artifact_refs`、`tool_ref`、`authorization_ref` 的合法性条件写成表。 |
| L0-D04 | `CORE02_ROLE_CONTRACT.md` L43；`l0_recovery.py::abandon`；`recursive_runtime.py` L297–300/L394–396 | 不完整（停止/放弃 API 与状态） | CORE02 仅说“`stop` 结算挂起请求”；设计未定义 `abandon(request_id, *, reason, retry)`、`L0_ABANDONED`、ABANDONED 状态、`retry` 布尔语义、node/work 终态、幂等与失败补偿。 | 直接测试无法推导 `retry=True` 应回 READY 还是保持错误、`retry=False` 是否必须 `FAILED_TERMINAL`；5.3 的预算边界无参照；`abandon` 重入/未知请求的错误契约未定。 | 定义 stop/settle 状态迁移表：WAITING→ABANDONED，`retry` 合法值与类型、各队列状态下的结果、失败补偿、事件与导出字段；明确二次调用/已 WOKEN 调用。 |
| L0-D05 | `CORE_INVARIANTS.md` CI-05/CI-09/CI-14；`l0_recovery.py` L660、L891–892、L1146–1150；`recursive_runtime.py` L297–300 | 矛盾/不完整（失效粒度） | CI-09 禁止“节点版本变化后消费旧证据”，CI-14 要求“未受影响的合法工件可复用”；代码把所有 `graph.revision` 变化都视为请求/步骤/响应 stale，即使 target `node_version` 未变；`L0Recovery` 自身不自动 abandon，Runtime 在下一次 step 才做。 | 无法写“改 sibling 后 target 的旧 L0 请求应继续还是过期”的测试；现有 stale 测试只覆盖 target 自身被修订；可能造成无关修订扩大失效。 | 明确 request 绑定 graph revision 与 node_version 的失效比较规则；区分“只影响节点版本”与“图整体 revision”，定义自动过期/由谁 abandon 及事件。 |
| L0-D06 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2“状态及终态”；`SCHEMA_RESPONSIBILITY.md` L137；`l0_recovery.py` SCHEMA L207/L214/L478–479；`node_export.py` L741–773 | 不完整/优先级未定（状态口径） | P0 列 READY/CLAIMED/WAITING/DONE/FAILED/UNKNOWN，未列 L0 request 的 ABANDONED；SCHEMA 说 `L0Recovery.respond` 负责状态更新；实现 request 原列只允许 WAITING/WOKEN，ABANDONED 靠侧表叠加，而导出读原始列。 | 5.4 的双口径导致无法在 CA-01/CA-07/CA-08 判定 ABANDONED 请求应作为 UNKNOWN、排除行还是独立状态；`l0_not_woken` 原因无法区分未答复与已放弃。 | 统一 request 状态枚举与持久列（含 ABANDONED/reason/resolved_at），或规定导出层解析侧表并输出明确 exclude_reason 与分母。 |
| L0-D07 | `SCHEMA_RESPONSIBILITY.md` L132；`l0_recovery.py::_validate_response` L1043–1178 | 不完整（校验优先级） | 设计列出 response 的精确门禁，但未规定同一请求同时存在未知字段、空 facts、无绑定 metadata、已 WOKEN、错 task/node/work/book revision 时的检查顺序与事件类型。 | 新负例只能锁定当前实现的优先级（payload 先于身份/状态），未来修复可能改变异常类型；`already resolved` 与 `bad payload` 的测试预期无法从设计书推出。 | 在 L0 契约给出校验顺序表（信封/类型→来源/权限→幂等冲突→终态→身份→版本→项目查询→唤醒）及各格错误码/事件。 |
| L0-D08 | `CORE_INVARIANTS.md` CI-05/CI-13；P0 §2.2“安全、来源与准入”；`SCHEMA_RESPONSIBILITY.md` L127–128、L132；`l0_recovery.py::_normalise_source_metadata`/`_inherit_source_metadata` | 不完整（来源信封） | 设计只说“真实 source_refs、许可、污染、权限和禁训决议”“source_metadata由 `_inherit_source_metadata` 继承”，未给 `source_ref` 命名空间/唯一性、metadata 字段、多个工具同源冲突、缺权/空来源、显式 metadata 与继承值不一致时的规则；实现只对工具继承做精确比较。 | 5.1/5.2 的伪造来源/权限无法单测拦截；也不确定多工具同源 license 不同应合并、拒绝还是保留两条；`facts` 允许 list 还是仅 object 没有设计表。 | 定义 L0 response 信封 schema：来源引用集合来自步骤、metadata 为步骤投影、冲突/缺失策略、facts 形状与禁止答案字段的语义规则。 |
| L0-D09 | `CORE02_ROLE_CONTRACT.md` L43；`SCHEMA_RESPONSIBILITY.md` L132；`l0_recovery.py` L23、L675–678、`_matches_l2_gap` | 假定知识 | CORE02/SCHEMA 只说“`gap_key` 从 L2 挂起记录产生”；实现硬编码 `L2_GAP_PREFIX = "l2-gap:"` 并通过 `json_extract(receipt, '$.request.request_id')`、`work_item_id`、`revision`、`round_work_item_id IS NOT NULL` 验证回执。设计未写前缀、receipt JSON 路径或绑定字段。 | 无法仅按设计写 L2 gap 的合法/非法键测试，跨语言/独立实现也不知道必须遵守前缀与 receipt 结构；测试容易锁死实现细节。 | 将 L2→L0 缺口绑定写成版本化 wire/envelope（或声明 `gap_key` 不透明，由 Runtime 回执映射校验），列出必需字段与缺失/错配拒绝。 |
| L0-D10 | `CORE_INVARIANTS.md` CI-05；`SCHEMA_RESPONSIBILITY.md` L116、L126–132；`l0_recovery.py` `_EXACT_FORBIDDEN_KEYS`/`_is_forbidden_key`/`_normalise_facts` | 歧义/不可验证（事实字段语义） | 设计要求“返回事实和来源而不是替节点推理出答案”，但未定义 facts 允许 object/list、空对象/列表、嵌套字段、键大小写/连字符规范化、哪些 token 构成“答案/推理”；实现使用名称黑名单和规范化，可能漏掉同义字段或误拒正当事实。 | 无法从设计书推导禁止字段完整性；`facts={"node_answer":...}` 与嵌套 `final_answer` 的测试依赖代码黑名单；独立模型可能输出未知但合法的推理字段。 | 区分“事实值/观测值”与“答案字段”的结构 schema，定义允许的 provenance/fact keys 和数据形状、递归禁止规则或要求模型只返回受信观测引用。 |
| L0-D11 | `CORE02_ROLE_CONTRACT.md` L43；P0 §2.1/§2.2；`l0_recovery.py::request_gap/_prepare_step` | 不完整（权限/摘要绑定归属） | CORE02：“项目工件查询按任务、事实键和当前节点读范围授权，用 Store 读取并校验内容摘要。授权工具选择由同一读范围和显式注册的授权记录共同约束。”但 L0Recovery API 只接收字符串 `tool_ref/authorization_ref/source_refs`，无 task fact、读取范围、内容摘要或 grant 实体；测试使用任意合成字符串。 | 在本文件无法证明 CA-05/CI-13 的可见权限矩阵、摘要校验、越权拒绝；可能出现只验证“有授权字段”而不验证实际 grant 的假覆盖。 | 明确项目工件/授权工具校验属于哪个 Runtime adapter，以及 L0Recovery 步骤必须持久化的摘要/grant/scope 字段；给出允许/拒绝矩阵与读取失败证据格式。 |
| L0-D12 | `CORE_INVARIANTS.md` CI-05；`SCHEMA_RESPONSIBILITY.md` L132；`l0_recovery.py` `_STAGE_RANK`/`_append_step_in_tx` L908–916 | 歧义（阶段重复） | 设计只说“先查项目工件、再走授权工具、最后才请求澄清”，未说明每阶段可否调用多次、允许多工具/多轮澄清、重复同阶段是否合法；实现禁止回退但允许同 rank 重复。 | 无法决定第二个 tool/ask 是合法补充还是应拒；新增/既有测试都不能覆盖同阶段重复（只测回退）。 | 定义阶段状态机与重复规则：每阶段次数上限、允许的并行/顺序查询、何时可进入下一阶段、何时必须 respond/stop。 |
| L0-D13 | `CORE_ACCEPTANCE.md` T8/CA-05；`CORE02_ROLE_CONTRACT.md` L43；`l0_recovery.py::abandon`；`recursive_runtime.py` L297–300/L394–396 | 矛盾/歧义（中断与放弃） | T8/CA-05 要“WAITING/在途调用时停进程”“在途隔离/重新结算”，CORE02 只说 `stop` 结算挂起；实现把中断调用/超版请求转 `ABANDONED`（`retry=False`）或 `retry=True` 重排，设计未规定何时保留 WAITING、何时 ABANDONED、在途调用是否重放。 | 本文件不能单独确定中断后的 pending/response 状态；跨层测试可能把“重算”与“不可重放”都当合法而无法对账。 | 给中断状态矩阵：pending/in-flight、task/node/work/request 状态、是否可重试/最大次数、已发生工具调用的隔离与导出标记。 |
| L0-D14 | `CORE_ACCEPTANCE.md` T5；`CORE_INVARIANTS.md` CI-05；`l0_recovery.py::request_gap` | 不可验证（职责错层） | T5：“事实现成时不造缺口”；CI-05：“先工件……再必要澄清”；`request_gap` 没有“初始事实是否已可用”的输入或检查，直接接受新 gap；设计未指定由 L2/模型还是 L0 拒绝。 | 无法在 `L0Recovery` 单元测试中证明“事实现成时不造缺口”，只能依赖上层 `RecursiveRuntime`/模型投影测试；容易把 L0 当责任层。 | 明确前置事实可用性由 L2 `ask`/Runtime 判定并产出证据；L0 只处理已挂起缺口；若要求 L0 校验，则补输入字段和判定表。 |
| L0-D15 | `CORE_INVARIANTS.md` CI-05/CI-09；`CORE_ACCEPTANCE.md` T8；`l0_recovery.py` L660、L891–892、L1146–1150 | 假定知识（版本来源） | 设计要求绑定 graph revision/node version，但未说明 `NodeGraph.revise` 是否每次图编辑都增 graph revision、哪些编辑增 node_version、node_version 与图 revision 的比较优先级；代码/测试直接依赖当前 `NodeGraph` 行为。 | 测试只能以当前实现的版本变化构造 stale，无法判断“仅 sibling 修改”是否应使 target 请求过期，也无法独立实现同一规则。 | 把 revision/node_version/port_version 的生成、递增、失效作用域写入设计；规定 L0 绑定比较字段和未变节点复用条件。 |
| L0-D16 | `CORE_INVARIANTS.md` CI-09；`CORE_ACCEPTANCE.md` T8/CA-05；`l0_recovery.py` SQL UNIQUE/`_same_request`/`_same_step`/`_same_response` | 不完整（幂等命名空间） | CI-09/T8 只说“重复消息幂等/回放去重”，未定义 invocation 的作用域（run/task/request）、JSON 键序规范化、同 invocation 跨请求复用、冲突事件的保留、拒绝后重试是否可复用 invocation；实现按 `run_id` 唯一并比较 canonical 后的字段。 | 无法从设计书决定“同 invocation 用于另一个 request 是 replay 还是 conflict”，也无法判定响应字段顺序/None 归一化是否等价；测试只能按实现行为锁边界。 | 明确 request/step/response invocation 的作用域、幂等键规范化算法、冲突/重试/拒绝记录语义与跨 run/task 隔离。 |
| L0-D17 | `SCHEMA_RESPONSIBILITY.md` L126、L132；`CORE02_ROLE_CONTRACT.md` L43；`l0_recovery.py::respond`/`role_schema.l0_answer` | 不完整/不可验证（事实真值校验归属） | SCHEMA 说“Runtime 以请求中的 `requested_fact` 作为键，核对真实观察后生成可信事实信封”；CORE02 说 Runtime 比较真实来源和原始值；但 `L0Recovery.respond` 接收任意 `facts`，没有 `requested_fact` 或 `observed_facts` 参数，实际比较在 `role_schema.l0_answer`。 | 直接调用 `L0Recovery.respond` 可接受与 `requested_fact` 无关的 facts；测试无法知道哪一层必须拒绝“事实值漂移/缺失 requested_fact 键”，也容易在两层之间漏掉验证。 | 明确 `L0Recovery.respond` 是受信 Runtime 传输还是也负责事实观察校验；列出必须以 `requested_fact` 为键的 facts schema、观察比对规则及错误类型。 |

### 6.3 完整性清单（L0Recovery 相关设计面）

判据：实现者读到这里是否被迫猜。`SPECIFIED` = 可直接实现/测试；`VAGUE` = 提了但不可执行；`MISSING` = 没提；`N/A` = 给理由。

| 设计面 | 状态 | 依据与被迫猜点 | 影响 |
|---|---|---|---|
| 缺口请求身份、任务/节点/工单/图修订绑定 | PARTIAL / SPECIFIED（身份证主体明确，版本语义见 L0-D15） | CI-05、CI-09、T8；CORE02/SCHEMA 精确门禁 | 可测拒绝/接受；不能从设计推导非目标节点变更的失效粒度 |
| 查询阶段顺序与阶段次数 | VAGUE | CI-05、SCHEMA L132；L0-D02/L0-D03/L0-D12 | 可测已知三阶段，不能判断提前结束、重复同阶段、各 outcome 后续 |
| 项目工件/授权工具/人工澄清的输入与输出 Schema | VAGUE / MISSING（枚举与信封未闭合） | SCHEMA L132；CORE02 L43；L0-D03/L0-D08/L0-D11 | 测试依赖实现常量和字符串；不能证明摘要/读范围/grant |
| 事实 payload、禁止推理/答案字段、来源与 metadata | VAGUE | P0 §2.1/§2.2、SCHEMA L126–128、CI-05/13；L0-D01/L0-D08/L0-D10/L0-D17 | 可实现部分拒绝；无法完整证明无伪造/无结论/无权限升级 |
| 精确唤醒与版本门禁 | PARTIAL | CI-05/CI-09/T8；代码与测试覆盖 task/node/work/graph/node version | 正例/已测错配可测；与图整体 revision 和未变节点冲突见 L0-D05 |
| 幂等、冲突、重放命名空间 | PARTIAL / VAGUE | CI-09/T8；L0-D16；代码按 run_id 唯一 | 已测同请求重放/冲突；不能从设计推导跨 request scope 与规范化细节 |
| 停止/放弃、失败和部分成功 | VAGUE | CORE02 L43、CA-01/05/10；L0-D04/L0-D06/L0-D13；5.3/5.4 | 可测当前 abandon 正例；预算失败/补偿/导出状态未定义且存在卡死 |
| L2 缺口回执绑定与后轮反馈 | PARTIAL / VAGUE | `resolved_l2_gap`、G2 报告；L0-D09/D17 | 可测精确连接；固定 `l2-gap:`/JSON receipt 属实现假定 |
| 持久化、重开、原始记录保留 | PARTIAL | CI-09/T8/CA-08；既有重开测试；事件是否 append-only 未写 | 已测重开/冲突/既有表不变；ABANDONED 原始列与导出口径见 5.4 |
| 权限、来源、许可、污染、训练/生产关闭 | PARTIAL | CI-13、P0 §2.2、CA-05/07；测试断言 flags=false；读范围/摘要归属未见 L0 API | 可测当前 `training_eligible=false`/`production_enabled=false`；不能证明完整权限矩阵 |
| CA-01..10、T5/T8 独立验收 | N/A（本单范围） | 需要独立审查、真实模型/工具/隔离实跑、完整轨道与根 oracle；本单零真实调用且仅审 `l0_recovery.py` 定向测试 | 本报告只计开发测试证据，不签发核心验收 |

## 7. 变异自检

方法：将 `data_factory/l0_recovery.py` 备份到 `/tmp/l0_recovery.audit_backup.py`；每处用手工精确片段替换一个核心判断，运行定向单测；无论成功失败均在 `finally` 中恢复备份并核对 SHA-256/字节相等。所有变异仅临时验证，未落盘。

| 编号 | 手工变异（原片段 → 变异后） | 运行测试 | 观察结果 |
|---|---|---|---|
| M1 | `_validate_response` 的 `elif task_id != request["task_id"]:` → `elif False and task_id != ...:` | `test_exact_wake_rejects_cross_node_task_and_work_item` | `rc=1`，`AssertionError: L0WakeRejected not raised`；跨 task 响应被误接收，抓到 |
| M2 | `_append_step_in_tx` 的 `if _STAGE_RANK[stage] < max_rank:` → `if False and ...:` | `test_stage_regression_step_replay_conflict_and_post_wake_freeze` | `rc=1`，`AssertionError: 0 != 2`（`FAILED (failures=3)`）；阶段回退不再拒绝，抓到 |
| M3a | `_prepare_step` 的 `if not isinstance(artifact_refs, list) or not artifact_refs:` → `if False and (...)` | `test_lookup_steps_validate_outcomes_sources_and_authorization` | `rc=0`；**等价变异**：紧随其后的 `_source_refs(artifact_refs)` 仍对空列表抛 `source_refs must be nonempty`，故未改变可观察行为；不计入抓取数 |
| M3b | `_normalise_facts` 的 `if not isinstance(value, (dict, list)) or not value:` → `if not isinstance(value, (dict, list)):` | `test_response_requires_project_lookup_and_valid_fact_metadata` | `rc=1`，`AssertionError: 11 != 13`（空 facts 被误接收）；抓到 |
| M4 | `_validate_response` 的 `if not any(item["stage"] == "PROJECT_ARTIFACT" for item in steps):` → `if False and not any(...):` | `test_response_requires_project_lookup_and_valid_fact_metadata` | `rc=1`，`AssertionError: L0ResponseRejected not raised`；未查工件也可响应，抓到 |
| M5 | `_validate_response` 的 `if (graph_revision != request["graph_revision"] ...` → `if (False and graph_revision != ...`（仍保留 current graph 检查） | `test_stale_revision_response_is_rejected_without_waking` | `rc=1`，`AssertionError: L0WakeRejected not raised`；错误响应 revision 被误接收，抓到 |

恢复结果：源文件 SHA-256 审查前 `c592050ec97b112f01fe3c3c18179b60545afbbe60a4b514e41e4914cf57906c`，全部变异恢复后同值；备份与源文件字节相等（`RESTORED=True`）。非等价变异 **5/5** 均被抓；M3a 已说明为等价变异。

## 8. 双模结果与改动清单

### 8.1 测试运行结果

| 模式 | 命令（仓库根目录，`.venv-df`） | 结果 |
|---|---|---|
| 审查前基线常模 | `.venv-df/bin/python -B -m unittest -v tests.test_l0_recovery` | `Ran 6 tests in 25.458s`，`OK` |
| 最终常模 | `.venv-df/bin/python -B -m unittest -v tests.test_l0_recovery` | `Ran 16 tests in 67.076s`，`OK`，skipped=0 |
| 最终 `-O` | `.venv-df/bin/python -B -O -m unittest -v tests.test_l0_recovery` | `Ran 16 tests in 66.953s`，`OK`，skipped=0 |

全部为离线 `TemporaryDirectory`/`Store`、合成工件/工具结果与合成 `NodeEvidence`；无网络调用、无真实教师调用、未读取或修改 `configs/.env`、未暂存/提交/推送。按工单只跑本文件定向双模；全仓 460 项套件、D1/D2 与冻结审计未在本单重跑，不声称这些门禁通过。

### 8.2 测试文件改动清单（无瞒报）

- **删除**：无整项测试（证明见第 2 节）。
- **新增 10 项**：`test_gap_request_rejects_invalid_envelope_and_unbound_work`、`test_request_hold_failure_rolls_back_and_allows_retry`、`test_lookup_steps_validate_outcomes_sources_and_authorization`、`test_stage_regression_step_replay_conflict_and_post_wake_freeze`、`test_response_requires_project_lookup_and_valid_fact_metadata`、`test_respond_envelope_boundaries_and_unknown_request_are_rejected`、`test_abandon_settles_request_without_response_and_frees_node`、`test_two_tasks_with_same_node_id_wait_and_wake_independently`、`test_resolved_l2_gap_requires_exact_woken_identity_and_blocks_sibling_leak`、`test_recovery_rejects_queue_bound_to_different_run_or_store`。
- **强化 5 项**：`test_gap_request_waits_and_query_order_is_enforced_with_events`（`nodes()` 列表投影）、`test_response_requires_facts_sources_and_forbids_node_answers`（拒绝事件关闭标志）、`test_stale_revision_response_is_rejected_without_waking`（修订后步骤/重建请求拒绝）、`test_sibling_continues_dependency_waits_and_duplicate_response_is_idempotent`（`ALREADY_RESOLVED` 事件）、`test_sqlite_reopen_restores_waiting_steps_and_idempotent_invocations`（冲突事件、WOKEN 重放、响应冲突与关闭标志）。
- **跳过/放宽**：0 项；未跳过、未删除、未放宽任何 Validator、证据、权限、准入或身份断言；未修改既有断言预期以凑绿。
- **新增导入/辅助**：`L0RecoveryError`、`resolved_l2_gap`、`NodeQueue`；无 `test_` 级辅助新增测试项。

### 8.3 对 BIR/BCS 机制的改动

**无。** 未改动 `behavior_proto/`、`schemas/`、冻结 BIR v0.2/BCS v0.1/Primitive v0.2、`data_factory/scorer.py`、覆盖口径、Validator、认证、证据等级、正式训练资格或导出入口。本单测试的 L0 表/事件/响应全部保持 `training_eligible=false`、`production_enabled=false`；不批准任何 Primitive，不改变 H1–H20、Oracle 或正式数据准入边界。

## 9. 未验证范围与后续建议

- **后续另开修复单**：第 5 节的 L0-I01（伪造 `source_refs`）、L0-I02（伪造 `source_metadata` 许可/权限）、L0-I03（预算耗尽 `abandon` 卡死）与 L0-I04（ABANDONED 原始状态/导出不一致）均需要先明确设计口径再修复；本单只记录并保留反例，未改 `data_factory/l0_recovery.py`。
- **未验证**：全仓 460 项双模、D1/D2、冻结发布审计、真实教师/真实工具/真实 JAccount/网络、物理并发与崩溃窗口、真实模型自主缺口判断及 CA-01–CA-10 独立验收；本报告只提供单文件离线开发测试证据，不签发核心验收通过。
- **建议下一步**：先由维护者确认 L0-D01/L0-D02/L0-D03/L0-D04/L0-D05/L0-D08/L0-D11/L0-D15/L0-D16/L0-D17 等口径；再按修复单收紧 `respond` 来源/元数据、补齐 `abandon` 原子补偿与 ABANDONED 统一状态/导出，随后复跑本文件 16 项双模及全量合入门禁。
