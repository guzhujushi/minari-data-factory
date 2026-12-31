# TEST-AUDIT-01 · recursive_runtime.py 逐文件测试审查

2026-12-31 · 执行模型 DeepSeek（ds） · 零真实教师调用

- 源文件：`data_factory/recursive_runtime.py`
- 测试文件：`tests/test_recursive_runtime.py`
- 设计真源：`docs/research/CORE_INVARIANTS.md`（CI-01..14）、`docs/research/CORE_ACCEPTANCE.md`（CA-01..10、T1–T8）、`docs/research/SCHEMA_RESPONSIBILITY.md`、`docs/research/CORE02_ROLE_CONTRACT.md`，另核对 `docs/research/RUNTIME_ARCHITECTURE.md` §4/§4.1 与 `docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2。
- 边界：只改测试文件与本报告；未改源文件、设计书、冻结 BIR/BCS/Primitive、Validator、评分/coverage 口径或验收标准；未 `git add` / `commit` / `push`；未启用付费 API；无真实教师调用。临时变异与探针文件均在 `/tmp`，未落盘到仓库。

## 结论

1. **测试集改动**：删除 1 项已证明冗余的测试；新增 12 个独立测试方法；强化 5 个既有测试；跳过 0 项、放宽断言 0 项。测试数量由 **15 项增至 26 项**。
2. **定向双模**：常模 `Ran 26 tests in 360.339s`，`OK`；`-O` 模 `Ran 26 tests in 375.702s`，`OK`；两种模式均无 skip。
3. **删除**：仅删除 `test_t8_inflight_root_dispatch_settles_without_retry`，其“在途调用不重放、结算为中断、任务不冒充成功”与“根节点 `FAILED_TERMINAL` 映射 `UNKNOWN`”两部分已分别由 `test_f05_inflight_child_is_settled_and_ready_sibling_runs` 与 `test_t7_cycle_no_progress_and_node_budget` 覆盖（证明见第 2 节）。其余候选逐条核对后均保留，不做为删而删。
4. **发现 3 项实现与设计不一致**（不把 bug 锁成绿色断言，不改源文件；详见第 5 节）：
   - L3 独立检查证据缺失时，`RecursiveRuntime._implement` 的 `self.store.read(check["evidence_ref"])` 未包裹异常，实测抛出未捕获的 `FileNotFoundError`，绕过 `step` 的 `REJECTED` / 任务终态流程；L2 路径对同类问题会拦截。
   - L3 输出工件身份与已验 `artifact_ref` 不一致时，任务虽被正确拒绝为 `UNKNOWN`，但 L3 工作项已被 `submit_implementation` 记为 `DONE`，留下“局部行为已通过、产物却未守恒”的候选记录（违反 CI-12 四项守恒的完整表达）。
   - `project_artifact` 被原样放进模型可见 `tools`，即使节点 `scope.reads` 不含 `project`；`ProjectArtifacts.lookup` 的二次校验阻止了数据泄露（新增权限反面测试证实无标记泄露），但 CA-05 的可见快照权限矩阵仍存在投影层不一致。
5. **设计书问题**：共 17 条（D-01..D-17）：矛盾 2 条、不完整 4 条、歧义/假定知识 6 条、交叉归类 3 条、不可验证 2 条，另附完整性清单；逐条列于第 6 节；不自行改设计书。
6. **变异自检**：4 处手工变异全部被新增/强化测试抓住；每次变异后均从备份恢复源文件，恢复后 SHA-256 与原始哈希一致。

## 1. 审查基线与覆盖映射

### 1.1 文件与哈希

| 文件 | 审查前 | 审查后 | 说明 |
|---|---|---|---|
| `data_factory/recursive_runtime.py` | `5e93d545a8b856fe5fd5674f433366edd747d5b4739a4f4e348938a7622b8049` | 同左（`cmp` 与备份一致） | 本单未修改生产代码 |
| `tests/test_recursive_runtime.py` | `5237577dcb0ff4e5eb9021aa7f1b494d8eb7d9fff933ba63194577b8342d5f6e` | `a13f1cc723940182aafa2f7953d078c9656c347fe6ededf6dae574f098728241` | 删除 1、增 12、强化 5 |
| `reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md` | 不存在 | 本报告 | 仅审查报告 |

### 1.2 设计与测试覆盖总览

| 设计面 | 对应设计条款（真源原文要点） | 本文件测试覆盖入口 |
|---|---|---|
| 入口与直入原子性 | CORE02 角色契约开头；T1；CA-01 “原子与合法直入不强行走 L1” | `test_t1_atomic_direct_and_l1_direct_intent`、`test_t6_l3_failure_flows_back_and_retries_same_node`、新增 `test_start_admission_direct_atomicity_and_terminal_idempotence` |
| L1 拆分/义务/端口/修订 | CI-02/03；CORE02 L1 表；SCHEMA_RESPONSIBILITY L1 | `test_t2_t3_t4_state_driven_local_proposals`、`test_t6_failed_child_local_revision_preserves_unaffected_evidence`、新增 `test_t2_shorthand_propose_expands_local_part`、`test_t2_rewrite_preserves_graph_semantics` |
| L2 局部推理与动作 | CI-03/06；CORE02 L2 动作表；SCHEMA_RESPONSIBILITY L2 | T2/T3/T4、T5、T6、T7、F04、F08、新增 L2 stop/shorthand/wire 测试 |
| L3 有界实现与回流 | CI-12；CA-06；CORE02 L3 | `test_t6_l3_failure_flows_back_and_retries_same_node`、新增 `test_l3_stop_authorization_and_artifact_conservation` |
| L0 工件/工具/澄清/恢复 | CI-05；CA-05；T5/T8；CORE02 L0 | T5、T8、F01/F02、新增 `test_l0_lookup_order_permission_and_fact_integrity`、`test_l0_stop_settles_request_without_wakeup`、`test_t8_interrupted_l0_request_is_abandoned_without_replay` |
| 预算/深度/轮次/时限 | CI-10；CA-05；T7 “节点共享累计预算…拒绝越限调用” | 既有 T7；新增 `test_t7_shared_budget_round_and_depth_boundaries`、`test_t7_token_and_deadline_precall_rejection`、`test_t2_t3_t4...` 的逐步预算守恒断言 |
| 证据完整性/语义冻结 | CI-08；CA-06；F08 | `test_f08_frozen_bundle_and_primitive_gate_with_typed_hole`、新增 `test_independent_check_evidence_must_be_present_and_readable` |
| 角色监督/隔离导出 | CI-07/13；CA-07/08 | T5/T6/F05 既有导出断言；保持 `training_eligible=false` / `production_enabled=false` 边界，不改正式准入 |
| 权限与隐蔽上下文 | CI-05/13；CA-05 | F03、T5 `HIDDEN_MARKER`、新增 L0 scope/tool、L2 scope 越界、L3 无授权 |

## 2. 删除清单与冗余证明

### 2.1 删除项（1 项）

| 删除的测试 | 原覆盖行为 | 删除理由与保留覆盖证明 |
|---|---|---|
| `test_t8_inflight_root_dispatch_settles_without_retry` | 在 `entry="L2"`、原子根上让教师抛异常，重开后断言 `UNKNOWN`、一个 `SETTLED outcome=INTERRUPTED`、`INVOKED=1` | **已被 `test_f05_inflight_child_is_settled_and_ready_sibling_runs` 覆盖核心语义**：F05 同样中断正在进行的 L2 `_call`（同一 `step → _advance → _reason → _call` 路径）并断言未结算工单不再调用（`resumed == set(goals) - set(interrupted)`）、仅一个 `SETTLED outcome=INTERRUPTED`、任务不以成功冒充、未返回调用只计输入 token、导出标记 `interrupted_dispatch`。**根节点 `FAILED_TERMINAL → UNKNOWN` 终态映射**由 `test_t7_cycle_no_progress_and_node_budget`（L1 依赖环导致根 `FAILED_TERMINAL` → `UNKNOWN`）和 `test_terminal_independently_rejected_binding_is_business_fail`（根 `FAILED_TERMINAL` + 业务 `FAIL` → `FAIL`）覆盖。核对 `recursive_runtime.py::RecursiveRuntime._settle_interruption` 的 work-item 分支不含 root/child 特判，删除后无独立设计条款失去覆盖。 |

### 2.2 核对后保留的“疑似重复”候选

| 候选 | 为何不删 |
|---|---|
| `test_t1_interaction` vs `test_f01_f02_root_stop...` 的 `root-real` | 前者覆盖 `L0.clarify` 分支（无工具读取）；后者覆盖 `L0.lookup` 真实工具分支及 `stop`/假工具/空来源/伪造事实。分支不同，删除任一条会丢失一个合法/非法等价类。 |
| `test_t2_t3_t4...` 中的 unaffected sibling 断言 vs `test_t6_failed_child...` | 前者经过 L2 `propose` 的 `apply_local` 局部改图，后者经过 L1 `contract_change` 的 `submit` 修订；CI-14 的两条修订路径不同，不能互替。 |
| `test_t5_real_lookup...` vs `test_t8_pause...` | T5 覆盖项目工件 `ProjectArtifacts.lookup`、waiting 期间兄弟推进、依赖支阻塞与导出；T8 覆盖授权 `ToolGrant`、clarify、跨任务/错版本/错工单、幂等恢复与图修订后的新请求。工具路径与状态迁移不同。 |
| `test_t6_l3_failure...` 中 `l3-direct` 与 `l3-repair` | 前者走 `entry=L3` 的 `_advance` 直入路径，后者走 `L2 behavior+implement` 回流路径；均为 T1/T6 指定入口，不删除。 |
| `test_f08...` 中 `text`、`malformed`、`admitted`、`outside`、`hole` | 对应五个不同等价类（非对象、畸形对象、允许候选、越权候选、合法未决 Typed Hole），不是断言等价的重复。 |

**测试放宽与跳过清单**：无。删除 1 项（见上）；未跳过测试；未删除或放宽任何 Validator、证据、权限、准入相关断言。

## 3. 新增与强化测试清单

### 3.1 新增测试（12 项）

| 测试方法 | 对应设计条款 | 覆盖内容与防的回归 |
|---|---|---|
| `test_t7_shared_budget_round_and_depth_boundaries` | CI-10；CA-05；T7；CI-02/09 | 同一任务 L1+双子节点的共享 `max_calls`：3 次耗尽停、4 次完成；`max_nodes=2` 恰达值成功；`max_depth=1` 越界停、`max_depth=2` 成功；`max_node_rounds=2` 停、`max_node_rounds=3` 成功。防“拆分重置预算/边界 off-by-one”。 |
| `test_t7_token_and_deadline_precall_rejection` | CI-10；CA-05；T7；CA-01 | `max_tokens=1` 在调用前拒绝，`INVOKED=0`、教师调用 0；用可控时钟验证超过 `max_seconds` 时 0 调用停 `STOPPED_BUDGET`、界内正常完成。防“预算不足仍调用/超时后仍调用”。 |
| `test_start_admission_direct_atomicity_and_terminal_idempotence` | T1；CA-01；CI-02/04/09；CORE02 角色契约开头 | 拒绝未知入口；非原子根拒绝 L2/L3 直入；非原子 L1 `direct` 无外部原子性证据被拒且无 `DIRECT`；同 admission 重放不重复 `ADMITTED`；不同 admission 拒绝；终态 `run` 幂等且不追加事件/预算。防“直入绕过原子性/重复提交/终态再执行”。 |
| `test_role_wire_rejects_undeclared_fields_actions_bind_and_scope_escalation` | CORE02 角色契约开头（“JSON 对象拒绝未声明字段，分支动作互斥”）；SCHEMA_RESPONSIBILITY L1/L2；CA-05/06 | L1 同时 `direct`+`split` 被 Schema 拒绝；L2 未声明字段、互斥动作、`bind` 缺端口、错误标量类型、`propose.scope` 超出边界均拒绝且不发布证据/不改图。防“Schema 漂移/权限扩张”。 |
| `test_t2_shorthand_propose_expands_local_part` | CI-03；CORE02 L2 `propose` 行；“沿用 CORE-02a 简写” | 不带 `parts` 的 `propose {goal, checks}` 被接纳并生成带所提 goal 的子节点；图修订来源、父子关系、证据发布与最终 `VERIFIED` 可追溯。防简写适配路径被删/静默不建图。 |
| `test_t2_rewrite_preserves_graph_semantics` | CA-02 T2；CA-03 | 同语义两套改写（需求文本、别名、局部目标名变化）都得到 4 节点/2 真实依赖边图，结构化形状（父子度序列、依赖深度边、最大深度）相同；防“改写导致拓扑漂移或形状规则锁死”。 |
| `test_l0_lookup_order_permission_and_fact_integrity` | CI-05；CA-05；T5；CORE02 L0；SCHEMA_RESPONSIBILITY L0 | 提前 `clarify` 被拒并放弃请求；越权工具不在可用列表且不调用 `grant.read`；节点读范围无 `project` 时真实项目工件标记不进入模型可见载荷、只产生空来源 lookup；`fact` 与真实观察不一致被拒；`lookup.query.fact` 与请求事实不一致在调用工具前被拒。防权限旁路/伪事实/顺序违例。 |
| `test_l0_stop_settles_request_without_wakeup` | CI-05；CA-01；CORE02 L0 “`stop` 结算挂起请求” | L2 上行 L0 后 L0 返回 `stop`：请求被结算/放弃，无 `DOWNSTREAM_L2`、无 `EVIDENCE_PUBLISHED`，任务诚实为 `UNKNOWN`。防“stop 被当成功或悬挂请求”。 |
| `test_t8_interrupted_l0_request_is_abandoned_without_replay` | CI-09；CA-05；T8；CORE02 角色契约 | 在 L0 恢复调用中断：重启后该请求为 `ABANDONED`、无 pending、无重复调用（`INVOKED` 不增加），任务 `UNKNOWN`。覆盖 `_settle_interruption` 的 `request_id` 分支（既有 F05 只覆盖 work-item claim 分支）。 |
| `test_l2_stop_preserves_unknown_or_failure` | CI-06；CA-01/04；CORE02 L2 `stop` “保留已有失败证据或缺证状态” | L2 `stop` 在无失败证据时为 `UNKNOWN`，在一次独立 `FAIL` 后为 `FAIL`；两次 L2 轮次与不同候选均保留、无 `EVIDENCE_PUBLISHED`。防“stop 吞失败/丢前轮候选”。 |
| `test_l3_stop_authorization_and_artifact_conservation` | CI-12；CA-06；CORE02 L3 | 覆盖 L3 `stop`（工作项 `FAILED`、无证据发布）、无实现授权、直接 L3 无独立行为证据、检查输出工件不等于已验 `artifact_ref`、检查项覆盖不完整五种失败路径；均须 `UNKNOWN` 且不发布证据。防 L3 假成功/产物不守恒/缺授权实现。 |
| `test_independent_check_evidence_must_be_present_and_readable` | CA-06；CI-06/13；SCHEMA_RESPONSIBILITY L2/L3 证据职责 | 独立检查声明 `PASS` 但证据引用不存在，或证据工件字节被篡改（哈希不匹配）时，不得关闭节点或发布证据。防“无证据 PASS/损坏工件追认”。 |

### 3.2 强化既有测试（5 项）

| 既有测试 | 增补断言 | 设计依据 |
|---|---|---|
| `test_t2_t3_t4_state_driven_local_proposals` | 改为逐步 `step` 驱动；每一步核对 `used_invocations == len(INVOKED)`、`used_tokens == sum(RETURNED tokens)`、预算单调不减且不越限；终态核对 `GRAPH_REVISED` 从 1 连续递增到当前版本、`created` 并集等于全部非根节点、全部节点有图证据。 | CI-10/CA-05 预算守恒；CA-03/08 结构来源；CI-12/CA-06 每节点验证。防账目漏记、节点被静默插入、非根节点无证据。 |
| `test_t6_failed_child_local_revision_preserves_unaffected_evidence` | 核对两次图修订 `1→2→3` 与 `created` 覆盖全部非根节点；核对受影响节点在旧 `node_version=2` 的两条 L2 轮次（含失败候选）仍保留、新版本 3 有 L1 修订轮和后续 L2 轮、候选 ID 不重复。 | CI-06（候选/尝试/轮次/图修订分开）；T6 “变更前候选保留”；CA-04/08。防修订覆盖历史轮次或复用候选。 |
| `test_t8_pause_reopen_stale_cross_task_and_duplicate_response` | 增加“请求尚未进入 ASK_USER 即 `respond` 被拒”；拒绝错 `node_id`；拒绝多字段/缺字段事实；核对重复响应不追加 `DOWNSTREAM_L2`；图修订后新请求被有效事实唤醒为 `VERIFIED`；终态重入无新事件；终态后重复响应幂等。 | CI-09 精确恢复/回放幂等；T8 “仅有效响应唤醒同一任务/节点/工单/版本”；CA-05/08。防错唤醒、旧请求复活、重复导出事件。 |
| `test_f01_f02_root_stop_fabricated_and_real_lookup` | 增加根 L0 的 `project_artifact` 真实查询分支，断言 `TOOL_LOOKUP` 工具与来源为真实内容工件，终态 `INTERACTION_DONE`。 | CI-05/CA-05；T5；CORE02 L0 “项目工件查询…用 Store 读取并校验内容摘要”。防仅测试授权工具而漏掉根入口项目工件分支。 |
| `test_f08_frozen_bundle_and_primitive_gate_with_typed_hole` | 增加 `primitive_allowlist` 绑定在版本 2、实际节点版本为 1 的对照，要求 `UNKNOWN` 并记录 `REJECTED`。 | CA-06 “合法 Primitive 候选及准入版本”；CORE04 F08；SCHEMA_RESPONSIBILITY L2 版本绑定。防跨节点版本复用许可候选。 |

## 4. 技法逐项核对

### 4.1 等价类划分

- **查了什么**：入口（L0/L1/L2/L3、非法 entry）、原子性（atomic/non-atomic）、角色动作（ask/propose/plan/behavior/bind/stop/typed_hole/implement/stop）、L0 动作（lookup/fact/clarify/stop）、权限（授权/未授权/范围外）、证据（PASS/FAIL/UNKNOWN/缺失/损坏）、Primitive（允许/越权/错版本）、L3 判定（通过/停止/无授权/无证据/不完整/错产物）。
- **补了什么**：本节新增测试覆盖了此前没有代表的非法类：非法与冲突 admission、非原子直入、L1 `direct` 无原子证据、未声明字段/互斥动作、`bind` 端口缺失/类型错误、scope 越权、L2/L3 `stop`、L3 无授权/无行为证据/不完整检查、L0 提前澄清/未授权工具/范围外项目工件/事实不匹配/查询事实漂移、`respond` 未到 ASK_USER/错字段/错 node、Primitive 版本漂移、证据缺失与损坏。
- **无适用**：无。现有 15 项逐条核对后没有发现同一设计等价类内的重复独立测试；保留的近似测试均对应不同动作或不同修订路径（第 2.2 节）。

### 4.2 边界值

- **查了什么**：`max_calls`、`max_tokens`、`max_nodes`、`max_depth`、`max_node_rounds`、`max_seconds`、无进展轮次阈值的界内/界上/界外，以及共享预算在父/子节点之间的累计。
- **补了什么**：新增 `test_t7_shared_budget_round_and_depth_boundaries` 与 `test_t7_token_and_deadline_precall_rejection`：多节点共享 `max_calls` 3 vs 4、`max_nodes=2` 恰达、`max_depth` 1 vs 2、`max_node_rounds` 2 vs 3、`max_tokens=1` 调用前拒绝、时钟在/超 `max_seconds` 的对照。
- **未补与原因**：token 的精确“恰耗尽”边界未写死，因为设计书未定义 token 计量单位与输入/输出计费口径（D-05）；`max_no_progress_rounds` 的精确阈值/状态等价定义未写死，因为设计书只提“重复同一状态由轮次门禁终止”（D-06）；零/负/非整数 `Limits` 的拒绝属于实现入参校验，设计书未规定其错误契约，故未锁为设计断言，只记录 D-05 的边界缺口。

### 4.3 判定表

- **查了什么**：入口 × 原子性（L1/L2/L3/L0 × atomic/non-atomic）；L2 动作 × 是否关闭/是否请求 L3；L2 `stop` × 是否存在独立失败证据；L3 × 授权/证据/检查覆盖/输出身份；L0 阶段（未查工件/工具可用/观察值存在）× 动作（lookup/fact/clarify/stop）；Primitive 允许 × 节点版本。
- **补了什么**：新增测试覆盖上述已由设计书定义回答的格：start 原子性、L1 direct 无证据、L2 stop 有/无失败证据、L3 五种失败路径、L0 未耗尽工具即 clarify、project/authorized tool 范围外、事实/查询事实不一致、Primitive 版本漂移。
- **判定表空格（设计洞，不自行定预期）**：1）`behavior` 已给出但 `implement: true` 且局检为 UNKNOWN/FAIL/部分 PASS 时的重试或等待路径（D-07）；2）预算提高后同一任务恢复 vs 重新开任务（D-14）；3）中断工单是永久失败还是可重算（D-15）；4）空来源/多来源冲突项目工件的期望结果（D-09）；5）Primitive `selected` 省略、为子集或为超集时的判定（D-11）。这些在本报告第 6 节上报，不在测试里猜值。

### 4.4 状态迁移

- **查了什么**：合法迁移（L0 root clarify→INTERACTION_DONE；L2 ask→WAITING→respond→L2；L2 propose→图修订；L1 contract_change→新图版本；L3 fail→L2 回流再实现；在途中断→结算→兄弟继续）；非法迁移（未到 ASK_USER 就 respond、终态重复 respond、错 task/node/work/graph、过期修订请求、L0 stop 后复活、L2/L3 stop、无效角色回包、终态再调度）。
- **补了什么**：强化 T8 覆盖早期响应拒绝、错 `node_id`、事实精确匹配、重复响应只产生一次 `DOWNSTREAM_L2`、图修订后新请求唤醒新版本及终态重入；新增 L0 请求中断结算、L0 stop 结算、L2 stop 两种状态、L3 stop/失败、终态幂等与非法入口。
- **无适用**：不存在不经过本入口的迁移（本文件只审 `RecursiveRuntime.start/step/run/respond` 及其直接调用路径）；并发多进程内的状态转移不在本文件离线测试范围。

### 4.5 成对组合

- **查了什么**：高风险组合对：直入 × 原子性；共享预算 × 多节点；Primitive 许可 × 节点版本；L3 授权 × 独立证据 × 产物身份；L0 读范围 × 工具/项目工件；L2 停止 × 失败证据；中断 × 兄弟/L0 请求。
- **补了什么**：上述关键对均有专门子测试或断言（`test_start_admission...`、`test_t7_shared...`、`test_f08...` version-drift、`test_l3_stop...`、`test_l0_lookup_order...`、`test_l2_stop...`、F05 + 新增 L0 中断）。
- **未覆盖的组合**：两个根同时并发执行（现有 T8 为同进程顺序交错，不是物理并发）；跨进程锁竞争；真实模型/工具组合。前者属于并发压力/运行环境验证，后两者被工单的零真实教师范围排除。

### 4.6 错误猜测

- **查了什么**：空/缺字段、零/负/超长/特殊字符、重复提交、幂等键复用、身份冒用、版本漂移、并发重入、中断恢复、损坏工件。
- **补了什么**：新增空事实集合/多事实集合、错 node/task/work/graph、未声明字段、互斥动作、缺端口/错类型、无授权、缺/坏证据、损坏内容地址工件、重复 start/respond、终态重入、未结算 L0 调用、Primitive 版本漂移。
- **未补与原因**：超长字符串/特殊字符在角色 Schema 层已有 `safe()` / pattern 约束但设计书没有长度上限或字符集阈值，不能凭空定边界；零/负 `Limits` 的错误类型未由设计书规定（见 D-05）；并发重入的锁竞争未做随机压力测试，只覆盖了顺序重放幂等与中断。

### 4.7 属性与蜕变

- **补了什么（属性断言）**：`test_t2_t3_t4...` 每一步断言预算账本守恒（`used_invocations == len(INVOKED)`，`used_tokens == sum(RETURNED)`）、预算单调不减、不越上限；终态断言修订链连续、非根节点全部由 `GRAPH_REVISED.created` 引入、全部节点有证据。T8 断言终态重入无新事件、重复响应幂等且无额外 `DOWNSTREAM_L2`；T5 既有导出两次调用 manifest 相同的确定性断言保留。
- **补了什么（蜕变）**：`test_t2_rewrite_preserves_graph_semantics` 对同语义改写（需求文本、别名、局部目标名称改变）比较规范化图形状，要求保持父子度序列、依赖边深度结构和最大深度；这是 CA-02 的改写不变性。
- **无适用/限制**：没有引入随机生成器或第三方属性测试库；全部属性以确定性离线任务断言，未对真实模型输出分布作统计属性声称。

### 4.8 权限/隔离反面、预算与中断交互、失败路径与部分成功

- **权限/隔离反面**：F03（祖先义务可见、兄弟秘密被拒）、T5 `HIDDEN_MARKER`、新增 L0 范围外项目工件不泄露标记、范围外工具不调用 `grant.read`、L2 `propose.scope` 越界拒绝、L3 无实现授权拒绝。**发现未通过测试锁定的投影问题**：`project_artifact` 仍出现在无 `project` 读范围节点的可见 `tools` 中（第 5.3 节）。
- **预算与中断交互**：T5/F05 既有在途输入计量断言；新增逐步预算守恒、0 调用 token 拒绝、时钟超时前拒绝、L0 请求中断后放弃不重放；共享 `max_calls` 跨子节点。缺：token 超限响应（implementation 有 `teacher exceeded token or time budget` 分支）未加设计断言，因 token 计量单位未定义（D-05）；L3 在途 claim 的中断清理分支未单独测（F05 只中断 L2 claim），属于残余缺口。
- **失败路径与部分成功**：T6 保留健康兄弟证据与旧轮次；F05 兄弟 `VERIFIED` 而中断分支 `FAILED_TERMINAL`、任务 `UNKNOWN`；T8 过期请求 `ABANDONED` 后新请求恢复成功；L2 stop 保留失败/缺证；L3 失败回流新候选并保留旧候选。**实现边界问题**：L3 产物错配拒绝后 L3 工作项为 `DONE`（第 5.2 节），以及 L3 缺失证据抛出未捕获异常（第 5.1 节），均未写入绿色测试。

## 5. 实现与设计不一致（仅上报；本单不改源文件）

以下三项由离线探针复现。按照“实现与设计不一致时上报，不改预期凑绿”与“不改被测源文件”两项约束，本报告不把缺陷锁进通过断言，也不在本单修复。

### 5.1 L3 独立检查证据缺失会逃出状态机

- **设计依据**：`docs/research/CORE_ACCEPTANCE.md` CA-06：“故意错接、冲突和缺证候选被拦截…交付引用同一份经验证工件”；CA-01 要求异常不能被冒充为 PASS 或静默逃逸；`docs/research/SCHEMA_RESPONSIBILITY.md` L3：“`local_checks`、`local_passed`、`failure_class`、`failure_evidence_refs`、`responsible_node_id` 来自实际局部验证与定位。”
- **代码证据**：`data_factory/recursive_runtime.py::RecursiveRuntime._implement` 中：
  - `for check in checks.values(): self.store.read(check["evidence_ref"])` 没有像 `RecursiveRuntime.__init__` 的 `check_local` 那样捕获 `KeyError`/`OSError` 并转为 `ValueError`。
  - 实测（`/tmp/probe_rr8.py`，零 API）：让 L3 `implementation_check` 返回 `{"verdict": "PASS", "evidence_ref": "0"*64}`，`step` 抛出 `FileNotFoundError`，没有 `REJECTED`，没有 `TASK_TERMINAL`，任务卡在异常路径。
- **影响**：CA-01/CA-06 的“缺证候选被拦截、诚实终态”在该 L3 路径不成立；L2 同场景会被 `check_local` 转为 `"independent check evidence is unavailable"`（本单新增 `test_independent_check_evidence_must_be_present_and_readable` 已锁住 L2 侧），L3 侧没有通过断言（避免把未修复缺陷写成绿）。
- **建议**：另开修复单，将 L3 检查证据读取包成 `(KeyError, OSError)` → `ValueError("independent check evidence is unavailable")` 或统一证据读取函数，并补一条 L3 缺证回归测试。

### 5.2 L3 产物身份错配后工作项保留 `DONE`

- **设计依据**：`docs/research/CORE_INVARIANTS.md` CI-12：“目标、证据、责任、产物四项守恒”；`CORE_ACCEPTANCE.md` CA-06：“交付引用同一份经验证工件”。
- **代码证据**：`RecursiveRuntime._implement` 先调用 `self.l3.submit_implementation(...)` 并写 `IMPLEMENTATION_CHECKED`，随后才检查 `if ref != artifact_ref: raise ValueError("implementation output is not the verified artifact")`。实测（`/tmp/probe_rr3.py`）：任务终态为 `UNKNOWN` 且无 `EVIDENCE_PUBLISHED`，但 `runtime.l3.works("l3-mismatch")` 的状态为 `DONE`（不是 `FAILED`/取消）。
- **影响**：根任务没有冒充成功（新测试已锁住 `UNKNOWN`/无证据发布），但 L3 局部工单可能被下游读成已通过、其 `outputs` 与已验 `artifact_ref` 不守恒；这属于部分成功记录与产物守恒的边界缺陷。
- **建议**：在 `submit_implementation` 前先校验输出身份，或在拒绝时把该 L3 工作项标记为失败/取消并记录拒绝原因；同步补 L3 work 状态断言。

### 5.3 模型可见 `tools` 先于读范围过滤

- **设计依据**：`docs/research/CORE02_ROLE_CONTRACT.md` L0：“项目工件查询按任务、事实键和当前节点读范围授权…授权工具选择由同一读范围和显式注册的授权记录共同约束”；`CORE_ACCEPTANCE.md` CA-05：“逐调用以可见快照对照独立权限矩阵”。
- **代码证据**：`RecursiveRuntime._root_interaction` 中 `visible["tools"] = ["project_artifact", *(tool for ...)]`；`RecursiveRuntime._recover` 首步 `available = ["project_artifact"]`，两者均未先判断 `"project" in node.scope.reads`。实测（`/tmp/probe_rr4.py`）：子节点 `scope.reads=()` 时，第一次 L0 可见 `tools` 仍含 `project_artifact`；`ProjectArtifacts.lookup` 因授权检查返回空，未泄露 `NO_ACCESS_MARKER`。
- **影响**：无数据泄露（新增 `test_l0_lookup_order_permission_and_fact_integrity` 已锁住“无标记进入可见载荷、来源为空”），但模型可见投影包含未授权工具名，与 CA-05 的权限矩阵快照口径不一致，可能被误读为可用工具。
- **建议**：在构造 `visible["tools"]` 时按节点 `scope.reads` 统一过滤 `project_artifact`，或在设计书中明确“工具名可列出但查询二次拒权”的口径并同步权限矩阵。

## 6. 设计书问题

本节只提出建议，不改设计书。引用中的条款与原文来自 `docs/research/` 与 `docs/` 现行文件；行号为定位路标，符号/引用为准。

### 6.1 矛盾

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| D-01 | `CORE02_ROLE_CONTRACT.md` L2 动作表 vs `SCHEMA_RESPONSIBILITY.md` L2、CORE04 F08 | 矛盾 | CORE02 L2 表写“`behavior: string` 提交局部行为。可加 `implement: true` 请求 L3”；SCHEMA_RESPONSIBILITY L2 写“`payload.behavior` 模型填，behavior 给出局部中间行为”；冻结 BIR/BCS/F08 要求结构化 bundle | `test_f08...` 必须断言自由文本 `behavior` 为 `UNKNOWN`、结构化 bundle 才可能 `VERIFIED`；只读 CORE02 表会把字符串当合法行为 | 统一改为“`behavior` 为结构化 BIR/BCS bundle（旧字符串输入被冻结 Validator 拒绝）”，并列出合法 bundle 引用格式 |
| D-02 | `CORE_ACCEPTANCE.md` CA-01 / T8；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2 vs CORE04 实际约定 | 矛盾/优先级未定 | CA-01：“区分工作 DONE、业务 PASS、缺证 UNKNOWN、业务 FAIL 与基础设施中断。” TASK_QUEUE §2.2：“UNKNOWN 是缺证/未决，和 FAIL 及基础设施中断分别记录。” 但 T8/CA-05 又要求“暂停重启、在途隔离/重新结算”，CORE04 把根中断任务终态记为 `UNKNOWN`、只在 `SETTLED outcome=INTERRUPTED`/工单错误中保留中断 | 测试无法仅凭设计书决定中断根任务应返回 `UNKNOWN`、`INTERRUPTED` 还是新基础设施终态；F05/新增中断测试按事件与 `UNKNOWN` 断言 | 明确“基础设施中断在 task/work/event 哪一层记录、task 终态取值及优先级”，给出终态决策表 |

### 6.2 不完整与交叉项

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| D-03 | `CORE_ACCEPTANCE.md` T5 vs `CORE02_ROLE_CONTRACT.md` L2 输入字段 / `SCHEMA_RESPONSIBILITY.md` L2 | 不完整 | T5：“制作事实初始可用…的变体”“事实现成时不造缺口”；但 CORE02/SCHEMA 列出的 L2 输入只有 `goal`、`applicable_obligations`、`boundary`、`dependencies`、`primitive_refs`、`feedback`、`local_results`，没有“初始事实/观察”字段 | 无法用本入口构造“事实初始可用”且验证“不造缺口”的确定性测试；现有 T2/T5 只能把事实放在依赖工件或契约文本中 | 定义初始事实的输入通道（字段或“来自已就绪依赖工件”的显式映射），并定义 Runtime 如何确认“事实已可用” |
| D-04 | `CORE_ACCEPTANCE.md` CA-01；`CORE02_ROLE_CONTRACT.md` 开头/各 stop 行 | 不完整 | CA-01 要“READY/WAITING/FAILED/UNKNOWN 或安全终止按实际触发”“每项有入场、决策与验证事件”；CORE02 只说入口为 `start/step/run`，未定义 `step/run` 返回值集合及 L0/L1/L2/L3 stop、预算停、无进展停、业务 FAIL、缺证、中断到 task 终态的完整映射 | 测试必须读取实现才能知道 `PROGRESSED`/`WAITING`/`VERIFIED`/`STOPPED_BUDGET`/`STOPPED`/`INTERACTION_DONE`/`FAIL`/`UNKNOWN` 的取值和优先级；L2 stop 有/无失败证据的差别也缺设计表 | 在 CORE02 角色契约补充 API 返回状态与 task/node 终态映射表（含优先级、停止原因、事件） |
| D-05 | `CORE_INVARIANTS.md` CI-10；`CORE_ACCEPTANCE.md` CA-05/T7 | 不完整/假定知识 | CI-10：“调用、token、轮数、深度上限与耗尽终态”；T7：“节点共享累计预算，保留穷尽原因，拒绝越限调用”；均未定义 token 单位（模型 token 还是实现 canonical JSON UTF-8 字节）、是否计输入/输出、何时结算、越限响应如何处理 | T5/T7 的预算断言必须依赖实现字段；无法从设计书推导精确 token 边界与超限响应测试 | 明确 token 计数单位、输入/输出构成、预留/结算点、超限后是否落原始响应/是否重试，并写入预算测试矩阵 |
| D-06 | `CORE_INVARIANTS.md` CI-06/CI-10；`CORE02_ROLE_CONTRACT.md` L2 `plan`；`CORE_ACCEPTANCE.md` CA-05/T7 | 不完整/歧义 | CI-06：“独立失败或新事实触发…有界停止”；CORE02 L2：“重复同一状态由轮次门禁终止”；CA-05：“无进展停止”；未定义“同一状态”的等价判定、阈值 N 是连续 N 次还是总轮数、计数作用域（节点版本/图修订） | 已有 T7 只能检查默认配置最终停；无法推导 `max_no_progress_rounds` 的精确边界/计数语义，故本单未补边界断言 | 定义 no-progress 状态指纹、连续/累计语义、作用域与停止终态 |
| D-07 | `SCHEMA_RESPONSIBILITY.md` L2 `behavior`、CORE02 L2 `behavior+implement` | 不完整 | SCHEMA：“已验证行为、可信实现工单和写权限都满足后才能进入 L3”；未定义 `implement: true` 但独立检查为 FAIL/UNKNOWN/部分 PASS 时的 L2 后续动作与状态事件 | `RecursiveRuntime._reason` 对 FAIL/UNKNOWN 采用不同内部路径（`IMPLEMENTATION_WAITING_FOR_EVIDENCE` 仅非 FAIL），测试无法从设计书判定应等待、回流还是停止 | 给出 `implement × 检查结论` 判定表（含重试上限、是否保留 claim、事件与终态） |
| D-08 | `CORE_ACCEPTANCE.md` CA-06；`CORE_INVARIANTS.md` CI-12；`CORE02_ROLE_CONTRACT.md` L3 | 不完整 | CA-06 要求缺证/错接被拦截、交付引用同一已验证工件；未定义“局部实现校验通过后、根/输出绑定拒绝”时 L3 工单与候选的处置、源证据不可读时的统一错误映射 | 现状 L3 输出错配后任务 `UNKNOWN` 但 L3 work 仍 `DONE`（5.2），缺证时异常逃逸（5.1）；测试无法决定应断言 work `FAILED`、`CANCELLED` 还是保留 `DONE` | 定义拒绝后的 work/candidate 状态与部分成功保留规则，明确缺证/损坏证据的统一错误类型 |
| D-09 | `CORE02_ROLE_CONTRACT.md` L0；`SCHEMA_RESPONSIBILITY.md` L0；`role_schema.py::L0_OUTPUT` | 歧义 | CORE02：“模型用 `fact` 摘要/选择实际观测值，Runtime 比对真实来源和原始值后回注”；SCHEMA：“核对真实观察后生成可信事实信封”；实现 `l0_answer` 要求 `canonical(response["fact"]) == canonical(observed_facts[fact])`；未定义多来源冲突/空事实时的行为 | 无法从设计书判定 `fact` 是“原值”“摘要”还是“选择器”；多来源冲突（`ProjectArtifacts.lookup` 抛错）无判定依据，测试只用单来源原值 | 明确 `fact` 的 JSON 值与摘要/选择器语义、比较规则、冲突与空来源错误，并统一 `facts`/`fact` 命名 |
| D-10 | `CORE02_ROLE_CONTRACT.md` L0 读范围；`CORE_ACCEPTANCE.md` CA-05 可见快照 | 歧义 | CORE02：“授权工具选择由同一读范围和显式注册的授权记录共同约束”；未说明不可用工具是否可出现在模型可见 `tools` 列表、列出但查询拒绝是否允许；实现首步仍给 `project_artifact` | 权限反面测试只能断言“读不到数据”，不能从设计书决定是否应断言工具名不出现；5.3 的投影不一致因此卡在口径争议 | 规定可见 `tools` 的过滤规则与权限矩阵快照字段；明确“列出但拒读”是否合法 |

### 6.3 歧义与假定知识

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| D-11 | `SCHEMA_RESPONSIBILITY.md` L2 `primitive_refs`；`CORE_ACCEPTANCE.md` CA-06；CORE04 F08 | 歧义/假定知识 | SCHEMA：“可选 `primitives` 选择使用哪个已投影候选；候选准入仍由 Runtime 管理”；CORE04 F08 要求“版本绑定的节点 Primitive 候选和已验证 provider revision”，但四份设计真源未定义 `provider_revision` 字段及 `selected` 省略/子集/超集规则 | 无法从设计书判定省略 `primitives` 但 bundle 使用候选应允许还是拒绝；`provider_revision >= 1` 的语义是代码/报告假定；`test_f08...` 只能锁住“越权/错版本拒绝”和“显式精确匹配通过” | 定义 `selected` 与 bundle 实际使用集合的相等/子集判定表；说明 provider revision 的来源、校验和缺失拒绝 |
| D-12 | `SCHEMA_RESPONSIBILITY.md` L1 `direct` vs `CORE02_ROLE_CONTRACT.md` L1 输出表 | 歧义 | SCHEMA：“适配器只返回意图，当前接口未执行直入或重新拆解”；CORE02：“`direct` 单节点直入的局部契约理由。Runtime 检查已有外部原子性证据。” 未定义 L1 `direct` 被接纳后的后继（留在根走 L2？跳过 L1 到 L2？不允许拆？） | `test_t1_atomic_direct_and_l1_direct_intent` 只能按实现断言 `DIRECT` 事件后进入 L2；读者无法从契约判断 `direct` 是否真的“执行直入” | 明确 L1 `direct` 的准入、事件、后继角色与是否允许后续拆分 |
| D-13 | `CORE02_ROLE_CONTRACT.md` L2 `propose`；CORE-02a 引用 | 假定知识 | CORE02：“沿用 CORE-02a 简写；可用 `parts` 显式声明多个局部责任、检查和端口连线，成员记录复用上文的部件契约。” 未在现行四份真源展开简写（无 `parts` 时生成哪个子节点、端口/义务/检查如何继承） | 新增 shorthand 测试只能断言“提出 goal 的子节点被创建并完成”；精确契约需回读 CORE-02a/历史实现，违背“设计书可直接实现”的判据 | 在 CORE02 内联简写展开规则（或给出唯一版本化引用与示例） |
| D-14 | `CORE_ACCEPTANCE.md` T7 “提高额度后按实际状态选行动” vs CORE02/实现预算恢复 | 歧义 | T7：“低预算运行合法深层任务，再以够用预算对照”“提高额度后按实际状态选行动”；未说明是同一 `task_id` 恢复还是另起任务；实现 `step` 对 `task["limits"] != canonical(asdict(self.limits))` 抛 `"resume requires the original budget limits"` | 无法确定是否应新增“同任务提额恢复”测试；本单只测独立任务的高低预算对照（共享预算 3 vs 4） | 明确提额是新建任务/新运行还是同任务恢复；若要同任务恢复，定义剩余预算重算与终态重开规则 |
| D-15 | `CORE_ACCEPTANCE.md` T8/CA-05；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2；`CORE02_ROLE_CONTRACT.md` L3 | 不完整/歧义 | T8：“持久化身份、预算、工件和未决调用，回放幂等且无重复导出”；CA-05：“在途隔离/重新结算”；未定义中断的在途调用应永久失败、可重试、还是重新入队；实现将 work 标 `FAILED_TERMINAL`/L0 request `ABANDONED` | F05/新增 L0 中断测试只能按“不重放、任务 UNKNOWN”断言；另一套合法的“在途重新结算+重试”实现会被误判 | 明确在途中断后的 work 状态、可重试性、重试次数与 task 终态，并给恢复示例 |

### 6.4 不可验证

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| D-16 | `CORE02_ROLE_CONTRACT.md` L2/L3 “已验证行为”；`CORE_ACCEPTANCE.md` CA-06 | 不可验证（缺有限判定方法） | CORE02 L2：“已验证行为、可信实现工单和写权限都满足后才能进入 L3”；CORE02 L3 要求“已验证行为”；未指定用哪个校验器、哪些 gate（`enter_behavior`）和 `effective_view` 非空条件才叫“已验证” | 单读 CORE02 写不出“字符串 behavior 应拒绝、何种 bundle 才通过”的有限测试；本文件测试依赖冻结 `behavior_proto.validator.validate` 和具体 `primitive_bindings` 结构 | 在角色契约中明确“行为已验证”的判定器入口、必过 gate、空 effective_view 拒绝及版本化引用 |
| D-17 | `CORE_ACCEPTANCE.md` CA-05 “逐调用以可见快照对照独立权限矩阵” | 不可验证（缺矩阵工件） | CA-05 要求覆盖“原始请求、机械适配前后、重试诊断、工具反馈、持久化可见字段及导出输入”，放置审查端标记；但设计书未给权限矩阵的字段/资源维度、工具授权记录 schema 与允许/拒绝期望表 | 开发者单测只能覆盖局部标记（T5/F03/新 L0 scope），无法从设计书生成完整矩阵；独立验收也必须自行定义矩阵才能计算“0 越权” | 发布独立权限矩阵模板（资源、读/写、角色、节点范围、允许/拒绝、可见字段）并固定版本 |

### 6.5 完整性清单（相关设计面）

判据：实现者读到这里是否被迫猜。`SPECIFIED` = 可直接实现/测试；`VAGUE` = 提了但不可执行；`MISSING` = 没提；`N/A` = 给理由。

| 设计面 | 状态 | 依据与被迫猜点 | 影响 |
|---|---|---|---|
| L1 `direct`/`split` 输入输出、义务覆盖、端口类型、环校验 | PARTIAL（字段部分 SPECIFIED；`direct` 后继 VAGUE） | CORE02 L1 表、SCHEMA_RESPONSIBILITY L1；D-12 后继未定义 | 直入测试需按实现锁定 `DIRECT` 后走 L2 |
| L1 契约变化修订（反馈绑定、版本、健康兄弟） | SPECIFIED（修订主体） | CI-02/03；T6；CORE02 L1 “根契约修订的 L1 投影…”；局部“兼容拆分”细节略模糊 | T6 可测；复杂兼容映射需猜 |
| L2 ask/propose/plan/bind/stop/typed_hole | PARTIAL | CORE02 L2 动作表、SCHEMA_RESPONSIBILITY L2；stop 终态映射 D-04、shorthand D-13 | 暂停/停止测试需补状态映射 |
| L2 behavior/implement/Primitive | VAGUE | D-01、D-07、D-11、D-16 | 行为/实现门禁与候选选择无法只靠设计书推导 |
| L3 局部实现/授权/失败回流/停止 | PARTIAL | CI-12、CA-06、CORE02 L3；post-submit 处置 D-08、缺失证据 D-16/D-08 | 产物守恒与 work 状态存在边界缺陷 |
| L0 工件/工具/澄清/恢复/`respond` | PARTIAL（身份/顺序 SPECIFIED；fact/冲突/可见工具 VAGUE） | CORE02 L0 段落、SCHEMA_RESPONSIBILITY L0；D-03/D-09/D-10 | 权限矩阵与初始事实测试受限 |
| 预算（调用/token/轮次/深度/节点/时间） | VAGUE | CI-10、CA-05、T7 只给类别；D-05/D-06/D-14 | 精确 token/no-progress/提额恢复无法从设计书推导 |
| 状态/终态/中断/幂等 | PARTIAL/VAGUE | CI-09、T8、CA-01/05；D-02/D-04/D-15 | task 终态与中断重算口径未定 |
| 证据/冻结语义/coverage 边界 | PARTIAL | CI-08、CA-06、SCHEMA_RESPONSIBILITY；D-01/D-16；单测未覆盖完整冻结矩阵 | 需独立冻结校验与正式准入，不在本文件单测越权声明 |
| 显式组合/根级验收 | MISSING（本文件范围） | CI-12/CA-06 要求组合绑定真实端口与根验收；CORE02_ROLE_CONTRACT/`recursive_runtime.py` 无组合工单入口 | 本文件只验证单节点/根本地关闭；多实现组合未证实 |
| 跨 `run_id`/跨进程隔离 | VAGUE | SCHEMA 列 `run_id` 为 Runtime 身份；T8 只要求两个根，未定义 task_id 全局唯一性/跨 run 回放语义 | 未写跨跑测试，不擅自假定全局或局部命名空间 |
| 真实模型/异构引擎/CA-10 | N/A | CI-11/CA-10 属真实教师/引擎/训练实验；本单按工单零真实教师调用 | 本报告不签发真实能力/性能证据 |

## 7. 变异自检

方法：复制 `data_factory/recursive_runtime.py` 到 `/tmp/recursive_runtime.orig.py`；对每处手工变异先确认原 SHA-256，再在副本上替换精确片段、运行对应定向测试，随后无条件从备份恢复并校验 SHA-256。所有变异均为临时验证，不落盘到仓库。

| 编号 | 变异（原片段 → 变异后） | 运行测试 | 观察结果（红） | 恢复 |
|---|---|---|---|---|
| M1 | `RecursiveRuntime.start`：`if entry in ("L2", "L3") and not root.atomicity.is_atomic:` → `if False and entry in ("L2", "L3") and not root.atomicity.is_atomic:` | `test_start_admission_direct_atomicity_and_terminal_idempotence` | 2 个 subtest 失败：`invalid='non-atomic-l2'`、`invalid='non-atomic-l3'`，`AssertionError: ValueError not raised` | 恢复后 SHA-256 = `5e93d545...` |
| M2 | `RecursiveRuntime._implement`：`if ref != artifact_ref:` → `if False and ref != artifact_ref:` | `test_l3_stop_authorization_and_artifact_conservation` | `l3-wrong-output` 子测试返回 `VERIFIED`，断言 `'VERIFIED' != 'UNKNOWN'` 失败 | 同上 |
| M3 | `RecursiveRuntime._reason`：`if projection["feedback"] and self._cause(...)[...] == "independent_failure":` → 前面加 `False and` | `test_l2_stop_preserves_unknown_or_failure` | `l2-stop-fail` 返回 `UNKNOWN`，断言 `'UNKNOWN' != 'FAIL'` 失败 | 同上 |
| M4 | `RecursiveRuntime._settle_interruption`：`self.l0.abandon(request_id, reason=reason, retry=False)` → `pass # mutated` | `test_t8_interrupted_l0_request_is_abandoned_without_replay` | 重开后被中断的 L0 调用被再次调度，测试断言 `unsettled L0 call was repeated` 失败 | 同上 |

- 4/4 变异全部被抓；未发现等价变异（选中的都是改变状态路由、删校验或翻转判断）。
- 变异前 SHA-256：`5e93d545a8b856fe5fd5674f433366edd747d5b4739a4f4e348938a7622b8049`；全部恢复后 `FINAL_SHA` 与原始一致，`cmp` 通过。

## 8. 双模结果与改动清单

### 8.1 测试运行结果

| 模式 | 命令（仓库根目录 `.venv-df`） | 结果 |
|---|---|---|
| 审查前基线常模 | `PYTHONPATH=tests:. .venv-df/bin/python -m unittest -v test_recursive_runtime` | `Ran 15 tests in 202.587s`，`OK` |
| 最终常模 | `PYTHONPATH=tests:. .venv-df/bin/python -m unittest -v test_recursive_runtime` | `Ran 26 tests in 360.339s`，`OK`，skipped=0 |
| 最终 `-O` | `PYTHONPATH=tests:. .venv-df/bin/python -O -m unittest -v test_recursive_runtime` | `Ran 26 tests in 375.702s`，`OK`，skipped=0 |

全部为离线 `OfflineTeacher` / 临时 `Store`；无网络调用、无真实教师调用；`configs/.env` 未触碰；未提交或暂存。

### 8.2 测试文件改动清单（无瞒报）

- **删除**：`test_t8_inflight_root_dispatch_settles_without_retry`（证明见第 2 节）。
- **新增 12 项**：`test_t7_shared_budget_round_and_depth_boundaries`、`test_t7_token_and_deadline_precall_rejection`、`test_start_admission_direct_atomicity_and_terminal_idempotence`、`test_role_wire_rejects_undeclared_fields_actions_bind_and_scope_escalation`、`test_t2_shorthand_propose_expands_local_part`、`test_t2_rewrite_preserves_graph_semantics`、`test_l0_lookup_order_permission_and_fact_integrity`、`test_l0_stop_settles_request_without_wakeup`、`test_t8_interrupted_l0_request_is_abandoned_without_replay`、`test_l2_stop_preserves_unknown_or_failure`、`test_l3_stop_authorization_and_artifact_conservation`、`test_independent_check_evidence_must_be_present_and_readable`。
- **强化 5 项**：`test_t2_t3_t4_state_driven_local_proposals`、`test_t6_failed_child_local_revision_preserves_unaffected_evidence`、`test_t8_pause_reopen_stale_cross_task_and_duplicate_response`、`test_f01_f02_root_stop_fabricated_and_real_lookup`、`test_f08_frozen_bundle_and_primitive_gate_with_typed_hole`（增补内容见第 3.2 节）。
- **跳过**：0 项；**放宽断言**：0 项；**修改既有断言预期**：0 项；**新增 helper**：`recovery_script`（非 `test_` 方法，仅构造离线 L0 恢复脚本，不产生新测试项）。
- 未修改 `data_factory/recursive_runtime.py`；其 SHA-256 在审查与变异前后保持一致。

### 8.3 对 BIR/BCS 机制的改动

**无。** 未修改 `behavior_proto/`、`schemas/`、冻结 BIR v0.2/BCS v0.1/Primitive v0.2、`data_factory/scorer.py` 或覆盖口径；新增测试只通过现有 `RecursiveRuntime._check_behavior` 调用冻结 `behavior_proto.validator.validate`，验证既有 bundle 准入、Typed Hole、版本绑定/越权候选拒绝，不批准任何新 Primitive，也不改变正式导出或训练准入。

## 9. 未验证范围与后续建议

- 本单按工单只运行 `test_recursive_runtime` 定向常模与 `-O` 双模；未运行全仓库 460 项套件、D1/D2 或冻结发布审计，不声称这些门禁通过。
- 真实教师/真实工具/真实 JAccount/网络、物理并发与跨进程崩溃窗口、真实模型能力与部署成本（CI-01/CI-11/CA-10）未验证；所有探针均为零 API 脚本教师。
- CI-12/CA-06 的多实现组合与正式根级组合验收在本文件中没有入口，未验证；正式导出/训练消费仍保持原隔离边界。
- 5.1–5.3 的实现/设计不一致属于后续修复单：建议先补 L3 证据读取异常映射与 work/candidate 处置（5.1/5.2），并明确/修正 `project_artifact` 可见工具过滤（5.3），再由独立验收复跑 4 处反例与双模。
- 第 6 节 D-01..D-17 是设计书改进建议，本单不落盘修改；其中 D-03（初始事实输入）、D-05（token 单位）、D-06（无进展状态）、D-14（提额恢复）与 D-15（中断重算）直接卡住后续更强边界测试的可推导预期。
