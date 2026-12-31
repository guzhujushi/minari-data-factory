# TEST-AUDIT-03 · `l1_decomposer.py` 逐文件测试审查

2026-12-31 · 执行模型 DeepSeek（ds） · 零真实教师调用

- 源文件：`data_factory/l1_decomposer.py`
- 测试文件：`tests/test_l1_decomposer.py`
- 设计真源：`docs/research/CORE_INVARIANTS.md`（CI-01..14）、`docs/research/CORE_ACCEPTANCE.md`（CA-01..10、T1–T8、四路对账）、`docs/research/SCHEMA_RESPONSIBILITY.md` L1 字段表与跨角色策略、`docs/research/CORE02_ROLE_CONTRACT.md` L1/L2、`docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §1/§2.1/§2.2/§4.1/§4.2。
- 边界：只改 `tests/test_l1_decomposer.py` 与本报告；未改被测源文件、其他测试文件、设计书、冻结 BIR/BCS/Primitive、Validator、评分/coverage 口径或验收标准；未执行 `git add` / `commit` / `push`；未启用付费 API、未发真实教师调用；探针、临时备份与变异文件均在 `/tmp`，未落盘到仓库。
- 审查基线说明：`data_factory/l1_decomposer.py` 在本次审查前已有 CORE-02a 的未提交 `apply_local` 代码（不属于本单改动）；本单按当前工作树审查，源文件审查前后 SHA-256 均为 `fbe19ec29051957eb2d450255f439d4cea514fc5bc3ab2fa97afe976df1e7555`。

## 结论

1. **测试集改动**：删除整项测试 **0** 项；新增独立测试方法 **11** 项；强化既有测试 **4** 项及共享 `reject` 辅助断言；跳过 **0** 项。测试数量由 **9 项增至 20 项**。
2. **定向双模**：常模 `Ran 20 tests in 49.280s`，`OK`，skipped=0；`-O` 模 `Ran 20 tests in 49.383s`，`OK`，skipped=0。均为离线 `Store`/合成 checker，无真实教师调用。
3. **冗余核对**：逐条检查既有 9 项及本文件候选重叠后，未发现可以证明“完全等价且删后不丢设计语义”的整项测试，故不删除；核对后的保留候选及理由见第 2 节。旧 `reject` 辅助中对 `proposal` 不存在的断言与 CA-04“已接受和被拒绝的提案均可查”冲突，已移除该单条反设计断言（未丢弃任何测试，详见第 5、8 节）。
4. **发现 6 项实现与设计不一致/高风险边界（只上报，不改源文件，见第 5 节）**：
   - 拒绝事件和 `get` 载荷不保存被拒提案；与 CA-04 四路对账“已接受和被拒绝的提案均可查”冲突。
   - `artifact_ref`/`input_refs`/`output_refs`/`validator_refs` 是 `l1-decomp:<digest>/...` 合成命名空间，未通过 `Store.artifact` 物化为可读工件。
   - `record_feedback` 在图版本推进后重放同一反馈回执抛出“graph revision has advanced”，不满足持久化重复消息幂等口径。
   - `apply_local` 只检查 L2 回执状态为 `PROPOSED`，不校验实际提案与回执原始 `output_ref`/提案内容一致；探针证明可用同一 invocation 接纳不同子节点。
   - 预算越限导致 `submit` 回滚后，任务/节点预算行的 `status` 恢复为 `ACTIVE`、`remaining_invocations` 为 0；耗尽原因只在 L1 拒绝事件中留下，和“耗尽终态”口径存在未定边界。
   - L1 修订轮次对直接登记的 `record_feedback` 反馈只在 `change_ref`/`input_refs` 留痕，`NodeRounds` 行的 `feedback_ref` 为 `None`；设计未明确它是否只允许前轮 validator 引用。
5. **设计书问题**：共登记 **17** 条（L1-D01..L1-D17，含矛盾/优先级、不完整、歧义、假定知识、不可验证），另附相关设计面完整性清单。均只给建议，不修改设计书。
6. **变异自检**：5 处临时手工变异全部被测试集抓住（5/5）；每次从 `/tmp` 备份恢复后源文件 `cmp` 相同、SHA-256 与审查前一致。

## 1. 审查基线与覆盖映射

### 1.1 文件与哈希

| 文件 | 审查前 | 审查后 | 说明 |
|---|---|---|---|
| `data_factory/l1_decomposer.py` | `fbe19ec29051957eb2d450255f439d4cea514fc5bc3ab2fa97afe976df1e7555` | 同左 | 未修改生产文件；已有 CORE-02a `apply_local` 工作树内容按只读对象审查 |
| `tests/test_l1_decomposer.py` | `f375a12ade74267bfbcfb5022fdce2f05277f9f80c1e4256c04170c5ce3d4b84` | `888474696bb8d95fb991d3a93f027ad04ff1402d93bbcb6ffa7541eb34f00e2a` | 9 项增至 20 项；删除 0 项；强化 4 项及 `reject` helper |
| `reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md` | 不存在 | 本报告 | 仅审查报告 |

### 1.2 设计与测试覆盖总览

| 设计面 | 设计条款（真源原文要点） | 既有/新增覆盖入口 |
|---|---|---|
| L1 拆分、节点契约、局部目标与输出 | P0 §2.1 第 2 条“将单元拆为有局部目标、输入/输出契约、依赖边、验收办法的节点集合，继承必要全局约束”；CI-02；CORE02 L1 表；SCHEMA L1 | `test_lost_obligation_fake_node_and_missing_acceptance_are_rejected`、`test_proposal_and_nested_contract_shapes_are_rejected`、`test_inherited_ports_constraints_and_scope_are_conserved` |
| 义务/AND-OR/分派守恒 | P0 §1“父的 AND 义务...全部有效子结果...互斥候选为 OR”；§2.1“每个必要义务有责任节点和验收”；SCHEMA `assignments` | `test_lost_obligation_fake_node_and_missing_acceptance_are_rejected`、`test_and_or_modes_are_preserved`、`test_multi_obligation_assignments_are_complete_and_order_independent` |
| 端口依赖、验收检查、环与越权 | P0 §2.1“依赖边...验收办法”；§4.1“每个必要义务有负责节点和验收；依赖未就绪不能领取，图无无进展环”；CA-05 | `test_edges_require_consumer_contract_and_use_in_acceptance`、`test_inherited_ports_constraints_and_scope_are_conserved`、`test_and_or_modes_are_preserved` |
| 反馈修订、版本失效与健康兄弟 | CI-06/CI-14；T6；P0 §2.2“修订新增图版本，旧证据保留；受影响后继置 STALE 并重验，非受影响兄弟继续” | `test_revision_requires_bound_feedback_and_stales_only_affected_successors`、`test_child_identity_retired_ids_removal_and_obligation_preservation`、`test_revision_requires_real_change_and_historical_replay_is_stable` |
| 递归分解、深度/数量限额、意图 | CI-02/CI-10；T3/T4；P0 §2.1“未能达成原子性时继续生成拆分工单” | `test_recursive_split_records_distinct_l1_rounds_and_intent`、`test_depth_and_node_counts_reject_with_durable_events`、`test_shared_task_budget_across_recursive_l1_rounds` |
| 身份、版本、幂等、冲突与跨任务隔离 | CI-09；T8；CA-05；P0 §2.2“恢复、重复消息幂等” | `test_sqlite_reopen_replays_outcomes_without_graph_or_round_changes`、`test_invocation_replay_is_canonical_conflict_safe_and_cross_task_isolated`、`test_stale_revision_unknown_target_and_invalid_request_fields_are_rejected` |
| 反馈引用绑定与登记幂等 | CA-04/CA-08；P0 §2.2“前一轮 feedback、validator 证据”；CORE02 L1“根契约修订...绑定该版本的局部提案及独立检查” | `test_revision_requires_bound_feedback_and_stales_only_affected_successors`、`test_feedback_binding_idempotency_conflict_and_cross_task_binding` |
| L2 本地拆分与契约变化确认 | CI-03；CORE02 L2 `propose`“契约变化意图交 L1”；SCHEMA 跨角色“子提案仍由现行接口记录” | `test_apply_local_requires_current_proposed_l2_round_and_rolls_back`；`tests/test_recursive_runtime.py::test_t2_shorthand_propose_expands_local_part` 只读核对 |
| 权限、敏感材料、安全与训练边界 | CI-13；CA-05/CA-07/CA-08；P0 §2.2“安全、来源与准入”；CORE02 开头“身份、权限、工单、验证状态与预算由 Runtime 持有” | `test_inherited_ports_constraints_and_scope_are_conserved`、`test_sensitive_rejection_is_quarantined_without_echo`；所有接收测试断言 `training_eligible=false`/`production_enabled=false` |

只读核对的其他测试文件：`tests/test_recursive_runtime.py`（通过 Runtime 间接覆盖 L1 拆分、T2/T3/T4/T6/T7、L2 `propose`、预算与原子根拒绝）、`tests/test_node_acceptance.py`（发票递归、L1 反馈修订与 `NodeQueue` 对账）。本单未修改这些文件，也不把其测试重复搬到本文件。

## 2. 删除清单与冗余证明

### 2.1 删除项（0 项）

| 删除项 | 理由 |
|---|---|
| 无 | 既有 9 项各对应不同设计等价类或不同修订/恢复路径；未发现删后行为仍有等价覆盖且不降低设计语义的整项测试 |

### 2.2 核对后保留的疑似重复候选

| 候选 | 为何不删 |
|---|---|
| `test_lost_obligation_fake_node_and_missing_acceptance_are_rejected` vs `test_proposal_and_nested_contract_shapes_are_rejected` | 前者覆盖**义务覆盖、约束继承、假输出、无验收、未归属子节点、镜像根目标**等语义拒绝；后者的无效类主要是**字段/容器类型、空白值、重复端口/检查、错误枚举类**。同一个错误类不重复，删除任一都会丢失至少一个设计等价类。 |
| `test_sqlite_reopen_replays_outcomes_without_graph_or_round_changes` vs `test_invocation_replay_is_canonical_conflict_safe_and_cross_task_isolated` | 前者验证**跨 Store 重新打开**、SQLite schema/队列不被 L1 改动、重启后 accepted/rejected 重放；后者验证**同进程规范键序、cross-task 冲突、rejected 重放/冲突、历史结果稳定**。二者复用的只有“重放”机制，不构成等价覆盖。 |
| `test_round_budget_rejection_rolls_back_graph_and_round` vs `test_shared_task_budget_across_recursive_l1_rounds` | 前者是 `max_invocations=1` 的单节点拒绝与图/轮次回滚；后者是 `max_invocations=2` 下根与子节点的**共享预算、精确耗尽、同任务多子分支不能重置**。边界与状态路径不同。 |
| `test_edges_require_consumer_contract_and_use_in_acceptance` vs `test_recursive_runtime.py::test_t7_cycle_no_progress_and_node_budget` | 前者核对 L1 拒绝事件、图保持、依赖端口/验收覆盖；后者核对 Runtime 对环/无进展的终态。不同层，后者不能替代 L1 持久拒绝事件断言。 |
| `test_and_or_modes_are_preserved` vs `test_multi_obligation_assignments_are_complete_and_order_independent` | 前者核对已有 AND/OR 双向模式改写拒绝、OR 修订接受及单替代边界；后者核对多父义务、未知/重复/缺失分派、空/未知责任子节点。 |
| `test_final_code_and_whole_task_spec_fields_are_rejected` vs 新增 `test_proposal_and_nested_contract_shapes_are_rejected` | 前者直接对应 P0 §2.1“不一次输出整题最终规格或代码”；后者覆盖嵌套契约的字段类型/空白/重复等通用无效类，不测试整题答案字段。 |

### 2.3 断言放宽/移除记录（无瞒报）

- 未跳过测试；未放宽任何 Validator、证据、权限、准入断言。
- 旧共享 `reject` helper 中曾有 `self.assertNotIn("proposal", event)`。它与 CA-04 四路对账第 2 条“已接受和被拒绝的提案均可查”冲突，且会把当前实现丢弃提案的行为锁成正确；本单已移除该断言，改为核对拒绝事件的 `task_id/node_id/invocation_id/candidate_id/input_revision` 与 `training_eligible=false`/`production_enabled=false`。拒绝事件缺少提案的实现问题仍在，见第 5.1 节。

## 3. 新增与强化测试清单

### 3.1 新增测试（11 项）

| 测试方法（`L1DecomposerTests`） | 对应设计条款（原文要点） | 覆盖内容与防的回归 |
|---|---|---|
| `test_proposal_and_nested_contract_shapes_are_rejected` | P0 §2.1 L1 拆解；CORE02 开头“JSON 对象拒绝未声明字段”；SCHEMA L1 字段表 | 覆盖非对象/缺键/空 children/children 类型、缺子字段、重复输出/输入端口、重复/未声明验收检查与端口、空方法、空义务/未知检查/空白义务 ID、空白 scope/constraints/atomicity、错误 atomicity 类型、空白目标、规范化后兄弟目标相同、重复子 ID；每个无效类有代表且图保持 revision=1。防结构漂移与错误字段静默接纳。 |
| `test_inherited_ports_constraints_and_scope_are_conserved` | P0 §2.1“继承必要全局约束”；§2.2“子节点不能丢弃父约束”；CI-02/CA-05；SCHEMA L1 inputs/scope/constraints | 合法子节点继承父输入类型、缩窄读写范围并追加局部约束；越界读、越界写、丢弃父约束、父端口类型错配、未声明父端口均拒绝。防权限扩张、类型漂移和约束丢失。 |
| `test_multi_obligation_assignments_are_complete_and_order_independent` | P0 §1 AND/OR 与义务守恒；§4.1“每个必要义务有责任节点和验收”；SCHEMA assignments | 多父义务下重复/未知/缺失分派、空 responsible children、未知/未覆盖 child 均拒绝；合法输入倒序 assignments 仍按父义务原顺序产出，保留 requirement/mode/checks。防漏派、重复分派与顺序依赖实现细节。 |
| `test_child_identity_retired_ids_removal_and_obligation_preservation` | CI-02/CI-09/CI-14；T6；SCHEMA L1 `node_id`“检查重名、分支归属和废弃 ID”；P0 §2.2 旧证据保留 | 重复 child ID、盗用别支/根 ID、保留子节点改义务均拒绝；移除 branch 时级联移除 leaf、side 保持 VERIFIED/证据不变、旧 revision 仍可读、revision 4 后 branch ID 不可复用。防身份复用、孤儿失效与历史覆盖。 |
| `test_revision_requires_real_change_and_historical_replay_is_stable` | CI-06/CI-14；T6；P0 §2.2 修订与旧证据保留；CI-09 幂等 | 同提案+新反馈产生“no graph changes”拒绝；真实变更产生新 revision；旧 invocation 在后续 revision 重放仍返回原结果且不改当前图、轮次、预算。防空修订和回放复活旧图。 |
| `test_invocation_replay_is_canonical_conflict_safe_and_cross_task_isolated` | CI-09；T8；CA-05/CA-08；P0 §2.2 重复消息幂等 | 同请求仅 JSON 键序变化可重放；同 invocation 改 candidate/跨 task 冲突；拒绝结果可重放且改请求冲突；SQLite 只保留一条拒绝事件；跨任务图和轮次不变。防键序敏感、串单和拒绝重放覆盖。 |
| `test_stale_revision_unknown_target_and_invalid_request_fields_are_rejected` | CI-02/CI-09；CA-04/CA-05；CORE02“身份...由 Runtime 持有” | 过期 revision、未知目标节点、未知 task 产生持久拒绝；revision 0/负/bool/float/字符串/null 与空白 task/node/invocation/candidate/feedback_ref 在提交前拒绝；图和预算/轮次不变。防错版消费与非法身份进入图。 |
| `test_feedback_binding_idempotency_conflict_and_cross_task_binding` | CA-04/CA-08；CORE02 L1 根修订绑定；P0 §2.2 feedback/validator；T8 幂等 | 反馈 revision 边界与空白字段拒绝；同 ref/同绑定重复登记不增行；同 ref 改 summary/task 冲突；同 summary 不同 ref 可登记；跨 task 反馈不能授权当前修订。防反馈错绑、串任务和重复行。 |
| `test_shared_task_budget_across_recursive_l1_rounds` | CI-10；T7“节点共享累计预算，保留穷尽原因，拒绝越限调用”；P0 §2.2“新子工单继承剩余预算，不能靠拆分规避总限” | `max_invocations=2` 下根 split + 左支 split 用尽 2 次；右支越限拒绝并回滚图/轮次；验证 used=2/remaining=0。防拆分重置预算和越界写入。 |
| `test_sensitive_rejection_is_quarantined_without_echo` | CI-13；CA-08；P0 §2.2“安全、来源与准入”；CORE02 开头安全边界 | 合成 bearer 敏感值在持久化前拒绝，拒绝事件只留原因、不含标记，无轮次/图变化。防敏感材料进入事件或日志。 |
| `test_apply_local_requires_current_proposed_l2_round_and_rolls_back` | CI-03；CORE02 L2 `propose`“契约变化意图交 L1”；SCHEMA 跨角色“子提案仍由现行接口记录”；`L1Decomposer.apply_local` 对象约束 | 无 L2 当前提案轮、L1 invocation、坏提案（空 assignments）均拒绝并回滚；合法 L2 `PROPOSED` 接纳为 revision 3 且不造 L1 轮次；`NEEDS_L1_CONFIRMATION` 契约变化不得走本地快路径；原子父节点拒绝本地拆分。防虚构 L1 round、绕过 L1 确认和脏图。 |

### 3.2 强化的既有测试（4 项及共享 helper）

| 既有测试/辅助 | 强化内容 | 理由 |
|---|---|---|
| `L1DecomposerTests.reject`（共享 helper） | 移除与 CA-04 冲突的 `assertNotIn("proposal", event)`；新增身份字段、revision、两个 `training_eligible`/`production_enabled` 为 false 断言；用实际 `engine.rounds` 查无轮次 | 拒绝事件必须可对账且不得冒充可训练/可生产；同时不把当前丢提案行为锁成正确 |
| `test_edges_require_consumer_contract_and_use_in_acceptance` | 新增依赖输入端口类型与生产者输出类型不匹配的拒绝子例 | 防止端口类型漂移仅靠 producer 名称/端口名通过 |
| `test_and_or_modes_are_preserved` | 新增 OR 父义务只分配给一个替代的边界拒绝（`OR obligations require at least two alternatives`） | 边界值与互斥候选语义 |
| `test_sqlite_reopen_replays_outcomes_without_graph_or_round_changes`、`test_round_budget_rejection_rolls_back_graph_and_round` | 重放/冲突后预算 usage 仍为 1；预算拒绝后 used=1、remaining=0 | 防止 replay/冲突或回滚误扣/误退预算；不把当前 `status=ACTIVE` 边界锁成正确 |

## 4. 技法逐项核对

### 4.1 等价类划分

- **查了什么**：合法/无效提案形态（对象、数组、字段、空白、重复端口/检查、错误 atomicity 类型）；身份（task/node/invocation/candidate/feedback）；版本（过期、未知、正 revision）；义务（AND/OR、多义务、缺失/重复/未知分派、空/未知/未覆盖子节点）；输入来源（父继承同类型、错类型、未知端口、依赖同类型/错类型）；权限（scope reads/writes 越界、约束丢弃）；L2 本地票（PROPOSED/NEEDS_L1_CONFIRMATION/原子父）。
- **补了什么**：新增 11 项中按上述等价类各选代表；既有测试保留的语义类不重复添加。每条拒绝同时断言持久 `status/reason`、无轮次、图/预算不变（或显式约定）。
- **无适用/已上报**：数值上限的合法范围（0 是否允许）和字符串长度上限设计书未定义，见 L1-D06/L1-D17，不自行设预期。

### 4.2 边界值

- **查了什么**：`max_children` 1 vs 2、`max_nodes` 2 vs 3、`max_depth` 1 vs 2（既有）；`max_invocations` 1/2 的恰耗尽与下一次拒绝（既有+新增）；revision 0/负/bool/float/字符串/null（新增）；空 children/空 assignments/空 obligations/空 acceptance/空 responsible children（既有+新增）；OR 最少两个替代（新增）；预算剩余 0（新增断言）。
- **补了什么**：`test_shared_task_budget_across_recursive_l1_rounds`、`test_proposal_and_nested_contract_shapes_are_rejected`、`test_stale_revision...`、`test_and_or_modes...` 单替代拒绝。
- **无适用/已上报**：`RoundBudget`/`max_depth`/`max_children`/`max_nodes` 默认值与允许区间、字符串长度和嵌套深度上限没有设计数字；见 L1-D06，不把实现默认值当设计真源。

### 4.3 判定表

- **查了什么**：父义务模式（AND/OR）× 分派（全/缺/多/错）与子节点覆盖；scope 读/写 × 父边界；继承端口 × 依赖绑定 × 类型；L2 回执状态（PROPOSED/NEEDS_L1_CONFIRMATION）× 父原子性 × 当前轮；invocation × 请求内容（同/异/跨任务/拒绝重放）。
- **补了什么**：`test_multi_obligation_assignments...`、`test_inherited_ports...`、`test_apply_local...`、`test_invocation_replay...`。
- **判定表空格（设计洞，不自行定预期）**：原子节点收到反馈后是否允许 L1 重新判定为非原子、OR 单替代是否永远是非法、普通多子节点何时必须有端口边、反馈在图推进后的重放语义，均无明确设计表；见 L1-D03/L1-D10/L1-D14/L1-D05。

### 4.4 状态迁移

- **查了什么**：首次拆分（rev1→rev2）→ 递归（rev2→rev3）→ 反馈修订（rev3→rev4）→ 移除分支/过期 ID 重用；已接受/已拒绝重放；过期 revision/未知目标；反馈绑定到 task/node/revision；`apply_local` 从 L2 PROPOSED→图新版本、从 NEEDS_L1_CONFIRMATION/无当前轮拒绝。
- **补了什么**：`test_child_identity...`、`test_revision_requires_real_change...`、`test_invocation_replay...`、`test_feedback...`、`test_apply_local...`；既有 `test_revision_requires_bound_feedback...` 保留健康兄弟 VERIFIED。
- **N/A/缺口**：本文件同步 SQLite 入口，无在途模型调用、暂停/恢复、取消或后台 worker 状态；T8 的在途隔离由 `recursive_runtime`/`node_rounds` 路径承担，不在本文件伪造异步测试。`record_feedback` 图推进后的重复回执已实测不幂等，见第 5.3 节。

### 4.5 成对组合

- **查了什么**：配置/限额（depth × children × nodes；task budget × 分支拆分）；角色/入口（L1 submit × L2 local apply）；权限（reads × writes × constraints）；模式（AND/OR × 单/多替代）；身份（同 invocation × 同/异 candidate/task/request）。
- **补了什么**：覆盖高风险对：`max_invocations × 多分支拆分`、`父 scope × 子 scope`、`L2 回执状态 × 父 atomicity`、`invocation × 跨任务`。
- **未定组合**：`max_depth`/`max_children`/`max_nodes` 的完整笛卡尔积中多项互相遮蔽，现有既有测试已覆盖各自越界和组合上限；未把无设计依据的默认配置组合写成新断言。

### 4.6 错误猜测

- **查了什么**：空/零/负/bool/float/字符串/null、纯空白、重复 ID/端口/检查、重复 invocation/candidate/跨任务、未知 task/node、过期 revision、反馈错绑/重复、敏感 bearer 值、废弃 ID、空提案、跨 branch ID。
- **补了什么**：`test_proposal_and_nested_contract_shapes...`、`test_stale...`、`test_invocation_replay...`、`test_feedback...`、`test_sensitive...`、`test_child_identity...`。
- **未适用/设计洞**：超长字符串/超大嵌套拒绝规则未定义（L1-D06）；并发写由 SQLite `BEGIN IMMEDIATE` 与事务回滚承接，本文件未做并发线程测试（设计没有明确并发入口契约）；`record_feedback` 图推进后的重复回执是已发现的失败路径（第 5.3 节），没有把错误结果写成绿色预期。

### 4.7 属性与蜕变

- **查了什么/补了什么**：`canonical` 键序重排不改变同一请求指纹与重放结果；assignment 列表倒序不改变父义务输出顺序；含真实改动的修订才产生新版本，无变化修订被拒；历史 revision 可读且旧 invocation 重放不改变当前图；同 ref 同绑定反馈登记幂等（同一 revision）。
- **未写属性**：提交后随机变更多少节点/边、图同构方差、CA-02 形状统计需要独立验收夹具，超出本单零 API 单文件测试；没有用随机实现细节替代语义测试。

### 4.8 权限/隔离反面、预算与中断交互、失败路径与部分成功

- **权限/隔离反面**：新增 scope 读/写越界、约束丢弃、跨 task invocation/feedback 冲突、敏感材料不落事件、L2 契约变化需 L1 确认；防止子节点越权、跨任务串单和本地拆分绕过确认。
- **预算/失败**：既有 max_children/nodes/depth 与新增共享 task budget、回滚后 used 不退；`apply_local` 坏提案回滚；`revision` 无变化拒绝；移除分支后健康兄弟证据保留、旧 revision 仍可读。
- **中断/在途**：本文件无真实模型/异步调用，N/A；L1 SQLite 事务失败的回滚已覆盖，不能据此宣称 T8 全链路中断已验收。

## 5. 实现与设计不一致/接口边界（只上报，不改源文件）

以下均以当前工作树文件与符号定位；探针脚本在 `/tmp`，不属于仓库测试。

### 5.1 被拒提案在持久事件和 `get` 中不可查

- **设计依据**：`docs/research/CORE_ACCEPTANCE.md` §四路对账第 2 条（约 42 行）：“记录实际领取、等待、反馈、恢复、状态触发理由、预算扣减、失效传播。已接受和被拒绝的提案均可查。”；CI-09 要求持久化 Request/Revision 与重放去重。
- **代码证据**：`data_factory/l1_decomposer.py::L1Decomposer.submit` 在异常分支执行 `# Rejected material can contain forbidden fields. Keep its fingerprint only.` 后 `request.pop("proposal")`（约 408–413 行）；随后 `result = {**request, **outcome, ...}`，数据库 payload 只有 `task_id/node_id/invocation_id/candidate_id/input_revision/feedback_ref/status/reason/flags`，`L1Decomposer.get` 只返回该 payload。`data_factory/l1_decomposer.py::SCHEMA` 也仅保存 `fingerprint` 与无提案 payload。
- **实测**：`/tmp/probe_l1.py` 拒绝 `outputs=[]` 后，`get("bad")` 键集不含 `proposal`；接受事件则保留规范化后的请求（含提案），但被拒提案内容不可重建。
- **影响**：CA-04 四路对账第 2 条、CA-08“缺失原始工件即未证实”和拒绝提案复核无法满足；旧测试曾断言 `proposal` 不存在，等于把缺陷锁成正确（本单已移除该断言）。
- **建议**：不要把敏感材料直接写入普通事件；增加受控的隔离/脱敏提案工件（可存内容摘要、原始请求 hash、脱敏正文/reason 与权限标记），让 `get`/审计按权限读取。先由设计明确脱敏字段和保留期限，再改实现。

### 5.2 L1 的 `artifact_ref` 与 round 引用不是可读 Store 工件

- **设计依据**：`CORE_ACCEPTANCE.md` CA-08（35 行）“全部必要动作/事件/工件/导出有唯一合法来源……缺失原始工件或消费者证据即未证实”；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（45 行）“记录 role、round/attempt、invocation/candidate、input/output 工件、前一轮 feedback、validator 证据”；`SCHEMA_RESPONSIBILITY.md` 跨角色（约 139 行）“原始载荷和适配后的载荷均可对账”。
- **代码证据**：`L1Decomposer._apply`（约 321–329 行）合成 `ref = "l1-decomp:" + digest([self.run_id, invocation_id])`，写入 `input_refs=[ref+"/input"]`、`output_refs=(ref+"/output",)`、`validator_refs=(ref+"/validator",)`，随后直接 `_submit_in_tx`；没有调用 `Store.artifact`，也没有把该合成 ref 存成可读 blob。
- **实测**：`/tmp` 探针中 `Store.read(r["artifact_ref"])` 抛 `ValueError("invalid artifact ID")`，Store 根目录没有 `artifacts/`；既有 `test_recursive_split_records_distinct_l1_rounds_and_intent` 只检查这些字符串的前缀形状。
- **影响**：CA-08/四路对账无法用 Store 工件核验 L1 提案、输出和 validator；审计只能依赖事件 payload（且被拒提案已被丢弃）。这不是本单自行修改设计或实现的授权范围。
- **建议**：在 `L1Decomposer` 或明确的上层 Runtime 中为规范化请求、输出和 validator 记录调用 `Store.artifact`，并让 round refs 指向真实内容摘要；同时明确谁负责 rejected/quarantined 工件。

### 5.3 `record_feedback` 在图版本推进后重放不幂等

- **设计依据**：`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（50 行）“持久化工件和事件；恢复、重复消息幂等”；`CORE_INVARIANTS.md` CI-09（19 行）“精确失效、恢复、过期拒绝和重放去重”；`CORE_ACCEPTANCE.md` T8（22 行）“回放幂等”。
- **代码证据**：`L1Decomposer.record_feedback`（约 220–236 行）先执行 `graph = self.graphs._current(db, task_id, expected_revision)`（约 227 行），再查 `existing = self._feedback(db, ref)`（229 行）；`_current` 在 `node_graph.py::NodeGraphStore._current` 中遇到 revision 不等于当前值抛 `ValueError("graph revision has advanced")`。
- **实测**：`/tmp/probe_l1_more.py` A：先在 revision 1 登记 `fb`，成功修订到 revision 2，再用完全相同 `(task_id,node_id,expected_revision=1,ref,summary)` 重放，抛 `ValueError("graph revision has advanced")`，而不是幂等返回。
- **影响**：网络/调用重试、进程恢复后重复投递同一反馈会被当成错误；无法保证反馈登记消息的 at-least-once 幂等。现有 `test_feedback_binding_idempotency_conflict_and_cross_task_binding` 只在当前 revision 重放，未锁该错误；第 5 节不将其写为绿色断言。
- **建议**：在修订检查前按 `(run_id, ref)` 查已有反馈：绑定完全一致则返回幂等成功；绑定不同才报冲突；然后对**新** ref 才检查当前 revision。若设计要求过期反馈回执必须拒绝，应在设计书明确状态机和幂等优先级。

### 5.4 `apply_local` 只校验回执状态，未绑定被接纳提案与 L2 原始提案

- **设计依据**：CA-03（30 行）“每条业务边确认首次引入来自实际 L1/L2 结构提案，关联原始响应、允许的机械转换、接纳、版本差异以及后续领取和工件实际消费”；CI-03（13 行）“发现还需分解时提出子节点，契约变化经 L1 确认”；CORE02 L2 `propose`（33 行）“契约变化意图交 L1……重新走正常图校验”。
- **代码证据**：`L1Decomposer.apply_local`（约 349–370 行）查 `l2_reason_submissions` 后只判断 `if not intent or intent["status"] != "PROPOSED"`（363 行），随后 `updated, _ = self._plan(db, graph, parent, proposal)`（368 行）直接使用调用方传入的 `proposal`，没有比较 `proposal` 与 L2 receipt 的 `output_ref`/payload/摘要。
- **实测**：`/tmp/probe_apply_local.py` 中 L2 回执的提案目标为 `"Chosen child"`，调用方传入不同子节点 `"different"`，`apply_local` 仍接纳为 revision 3。
- **影响**：L2 invocation 的因果出处与实际图变更可被分离，违反 CA-03/CA-08 的可重放轨迹；现有 `recursive_runtime` 的正例只走匹配路径，测试未覆盖不一致输入。
- **建议**：在 L2 receipt 中保存可核验的规范化提案摘要/`output_ref`（或在 `apply_local` 读 L2 output artifact），`apply_local` 校验提案相等后写图版本差异；同时明确本地拆分是否需要独立审计事件。

### 5.5 预算越限回滚后预算行状态仍为 `ACTIVE`

- **设计依据**：`CORE_INVARIANTS.md` CI-10（20 行）“调用、token、轮数、深度上限与耗尽终态”；`CORE_ACCEPTANCE.md` T7（21 行）“节点共享累计预算，保留穷尽原因，拒绝越限调用”；P0 §2.2（50 行）“有界预算与恢复”。
- **代码证据**：`L1Decomposer.submit` 在 `SAVEPOINT proposal` 内调用 `_apply`，捕获 `ValueError` 后 `ROLLBACK TO proposal`（约 404–413 行）；`NodeRounds._budget_rejection`（`node_rounds.py` 643–680 行）虽写 `status='STOPPED_BUDGET'` 和 `BUDGET_REJECTED`，但这些写入位于被回滚的 savepoint 中。
- **实测**：`/tmp/probe_l1.py` 第 3 项：`max_invocations=1` 第一次拆分后 `used_invocations=1`、`remaining_invocations=0`、`status=ACTIVE`；第二次越限回滚后仍是 `status=ACTIVE`、`remaining_invocations=0`，原因只在 `l1_decomp_events` 的 `root_invocation_budget` 拒绝事件。
- **影响**：若消费方以 `rounds.budget(...)["status"]` 判断“耗尽终态”，会看到仍 `ACTIVE`；若设计意图是保持图/轮次回滚但保留预算耗尽终态，当前事务边界违背该意图。测试只断言 usage/remaining，不把 `ACTIVE` 锁成正确。
- **建议**：明确预算终态与图/轮次回滚的事务边界（将 STOPPED_BUDGET 和 BUDGET_REJECTED 放在独立持久事务或提交后写），或明确 `ACTIVE + remaining=0` 是唯一合法表示并在消费方统一判断。

### 5.6 L1 修订轮次的外部反馈没有进入 `feedback_ref`

- **设计依据**：P0 §2.2（45 行）“记录 role、round/attempt、invocation/candidate、input/output 工件、前一轮 feedback、validator 证据”；CORE02 L1（24 行）“根契约修订的 L1 投影……附上绑定该版本的局部提案及独立检查”。
- **代码证据**：`L1Decomposer._apply`（约 325–334 行）构造 `feedback_ref=(feedback_ref if previous_round and feedback_ref in previous_round["validator_refs"] else None)`，同时 `change_ref=feedback_ref if previous_round else None`、`input_refs` 加入 `feedback_ref`。
- **实测**：`/tmp/probe_l1.py` 第 4 项：先登记 `record_feedback(ref="fb")` 再提交修订，返回的 L1 work 行 `feedback_ref=None`、`change_ref="fb"`，`input_refs` 包含 `"fb"`。
- **影响**：下游按 `feedback_ref` 查“前一轮 feedback”的记录会漏掉外部登记的反馈；现有 `test_revision_requires_bound_feedback_and_stales_only_affected_successors` 只断言 `change_ref` 和 `input_refs`，没有覆盖该字段语义。
- **建议**：设计明确 `feedback_ref` 是“仅前轮 validator 引用”还是“本轮采纳的反馈引用”；若为后者，应在 `_apply` 对外部 `record_feedback` 也填写，或新增 `feedback_cause_ref` 字段并同步导出/消费方。

## 6. 设计书问题（仅建议，不改设计书）

### 6.1 矛盾与优先级

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| L1-D01 | `CORE_ACCEPTANCE.md` 四路对账第 2 条 vs `CORE_INVARIANTS.md` CI-13 / `SCHEMA_RESPONSIBILITY.md` 跨角色安全策略 | 矛盾（未定义优先级/脱敏） | CORE_ACCEPTANCE：“已接受和被拒绝的提案均可查。”；CI-13：“安全、来源、授权和准入全程继承”；SCHEMA：“原始载荷和适配后的载荷均可对账” | 测试无法同时要求“拒绝提案原文可查”和“敏感/禁字段不落盘”；当前实现选择只留指纹、丢提案（5.1），既有测试曾锁该行为 | 规定 rejected proposal 的隔离/脱敏存储格式、访问权限、保留期与可重放摘要；明确敏感字段替换/拒绝与“可查”的边界 |
| L1-D02 | `CORE_INVARIANTS.md` CI-02、`CORE_ACCEPTANCE.md` T1 vs `SCHEMA_RESPONSIBILITY.md` L1 末行/新 `direct` | 矛盾/优先级未定 | CI-02：“合法局部契约可直入”；T1：“具备局部契约的任务可直接 L2”；SCHEMA L1：“`direct` 单节点直入的局部契约理由……适配器只返回意图，当前接口未执行直入或重新拆解。” | 单测无法判定 `L1Decomposer.submit` 是否应处理 `direct`、直入后是否产生 L1 轮次/图版本；本文件只能测试旧 `children/assignments` 路径 | 明确 `direct` 的 API、Runtime 校验证据、是否修改图/产生轮次及后继角色（L2/L3）；把 L1Decomposer 与适配器的职责边界写成状态图 |
| L1-D03 | `CORE_INVARIANTS.md` CI-02、`CORE_ACCEPTANCE.md` T1/T6 vs `L1Decomposer._plan` 的原子复开逻辑 | 矛盾/不完整 | CI-02：“可重新领取非原子节点并按反馈修订”；T1：“原子题实际单业务节点”；`_plan` 对 `atomicity.is_atomic` 在反馈后执行 `replace(... bounded_context=False, rationale="Reopened for decomposition after recorded feedback")`（约 271–274 行） | 测试无法确定原子节点收到反馈是否可被 L1 改为非原子；当前实现会在无设计授权下清除 `bounded_context`，可能为原子题强造节点 | 明确“可信 atomicity 是否可由 L1 反馈撤回”、可撤回证据/审批/图版本规则；不可撤回时应在 `_plan` 拒绝而非静默改布尔值 |

### 6.2 不完整与接口边界

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| L1-D04 | `CORE02_ROLE_CONTRACT.md` L1 `split` vs `SCHEMA_RESPONSIBILITY.md` L1 旧字段表 / `l1_decomposer.CHILD_FIELDS` | 不完整（两套 wire 接口未在一处闭合） | CORE02：“`split.<别名>` 记录必含 `goal`、`outputs`、`duties`……可选 `scope`、`constraints`、`inherits`、`inputs`”；SCHEMA L1：“旧字段来自 `L1_SCHEMA`……`children[].node_id` Runtime 推导”；`l1_decomposer.py::CHILD_FIELDS` 固定要求 `node_id/goal/scope/constraints/inputs/outputs/dependencies/obligations/acceptance/atomicity` | 无法从 L1 真源判断 `L1Decomposer.submit` 是否应直接接受 `minari.role/1` 输出，还是必须经过 `role_schema` 适配；缺少 `scope` 的新模型输出直接调用会被 `_child` 拒绝 | 明确写出“模型输出先经 `role_schema`，`L1Decomposer.submit` 只接受 legacy wire”；列出 legacy wire 必填字段和适配器缺省值 |
| L1-D05 | `CORE_INVARIANTS.md` CI-06/CI-09、T8；`CORE02_ROLE_CONTRACT.md` L1 根修订；`L1Decomposer.record_feedback` | 不完整 | P0 §2.1：“若发现冲突、遗漏、接口不明确，回到 L1 修订图、保留原始义务及版本”；`record_feedback` API 只有 `expected_revision/ref/summary`，没有来源、独立检查、work item/validator 绑定；T8：“回放幂等” | 无法推导外部反馈的材料来源和重复回执优先级；当前出现 5.3 的图推进后重放失败；单测只能核对绑定字符串 | 定义反馈记录 schema（source_ref、许可/权限、关联 work item/validator、摘要/原文引用）与重放/过期状态表；明确外部问题是否可作为“前一轮反馈” |
| L1-D06 | P0 §2.2（50 行）、CI-10（20 行）vs `L1Decomposer.__init__`/`RoundBudget` 默认值 | 假定知识/歧义 | P0：“根级累计调用/Token 限额及节点轮次、分解深度/数量、局部预算”；代码默认 `max_depth=4, max_children=8, max_nodes=64`、`RoundBudget(32, 200000, 8, 3)`；设计未给数字来源、合法范围、`max_nodes` 是否含根 | 测试只能引用实现 docstring/默认值；无法判断 `max_depth=0`、负值、0 token、是否允许恰好耗尽；配置调整可能破坏未写入设计的边界 | 把默认数字、单位、允许范围、是否含根、按调用/累计计数写入设计或配置 schema；明确“0”是禁用还是非法 |
| L1-D07 | CI-10、T7、P0 §2.2 vs `L1Decomposer.submit` + `NodeRounds._budget_rejection` | 不完整 | CI-10：“耗尽终态”；T7：“保留穷尽原因，拒绝越限调用”；实测回滚后 `status=ACTIVE, remaining_invocations=0`，仅 L1 拒绝事件留原因 | 测试无法决定应断言预算行 `STOPPED_BUDGET`、`ACTIVE` 还是消费方只看 remaining；无法保证回滚时 BUDGET_REJECTED 事件是否必须持久 | 定义预算状态迁移表及事务边界（图/轮次回滚 vs 预算终态/事件保留），并说明消费方判定条件 |
| L1-D08 | CI-02/T3/T4；P0 §2.1“未能达成原子性时继续生成拆分工单” vs `L1Decomposer._apply` 返回 `decomposition_intents` | 不完整 | 代码对每个“非原子且无子节点”的提案子节点返回 intent；设计未定义修订时未变化子节点是否重复产生 intent、谁消费、如何去重/取消、终态如何记录 | 现有测试只断言首次 intent 与递归无 intent；无法写“同节点重复修订不重复派发”或“修订取消旧 intent”的验收测试 | 定义 intent 的身份/版本/去重与消费生命周期，纳入修订/取消状态迁移 |
| L1-D09 | CI-03、CORE02 L2 `propose`、SCHEMA 跨角色 vs `L1Decomposer.apply_local` | 不完整 | CORE02：“契约变化意图交 L1，以兼容局部契约的拆分回包重新走正常图校验”；SCHEMA：“子提案仍由现行接口记录，接纳为新节点和动态领取属于 CORE-02b”；代码只查 L2 回执 `status == "PROPOSED"`，不绑定 proposal 内容 | 5.4 的错配无法被单测判为非法；无法确定 local split 是否需要独立 L1 审计事件/图差异 artifact，还是 L2 receipt + 图 revision 足够 | 定义 L2 提案回执与 `apply_local` 入参的必等关系（摘要/`output_ref`）、local split 审计记录与无伪造 L1 round 的口径 |
| L1-D10 | P0 §4.2（108 行）、T2（16 行）vs P0 §1“互斥候选 OR” / `test_and_or_modes` | 歧义 | P0 §4.2：“普通非原子任务……至少一条真实依赖边”；T2：“两种独立输入各有可单测变换，之后聚合……至少一条真实依赖”；但 OR 互斥替代/独立分支可没有端口消费边，`L1Decomposer` 接受多子节点零依赖 | 不能写“任意多子节点拆分必须至少一条边”的通用测试（会误杀合法 OR/独立分支）；也无法据此发现无功能意义的独立假节点 | 按任务形态/义务模式定义边必要性（例如有聚合输出/AND 组合时必须消费端口，纯 OR/独立分支除外），并给反例 |
| L1-D11 | CA-01“每项有入场、决策与验证事件”、CA-04 四路对账 vs `L1Decomposer.submit` 预校验 | 不完整/优先级未定 | `submit` 在事务前对空白 identity、非正 `expected_revision`、`feedback_ref` 空白、`safe(identity)` 抛普通 `ValueError`，不写 `l1_decomp_events`；语义拒绝才有持久 `REJECTED` | 无法判断格式非法请求是否也必须可查；测试不能同时断言“无事件”与“所有 rejected 均可查”；影响审计分母与冲突检测 | 区分“请求信封非法（不可绑定身份）”与“已绑定 invocation 的提案拒绝”，明确哪些必须落事件、是否分配拒绝 ID |
| L1-D12 | P0 §2.2（45/50 行）、CA-08（35 行）vs `L1Decomposer._apply` 合成 ref | 不完整/假定知识 | 代码返回 `l1-decomp:<digest>/input|output|validator`，未调用 `Store.artifact`；设计未说明 L1 工件应由 L1Decomposer 还是上层 Runtime 落盘、格式为何 | 既有测试只检查字符串前缀（5.2）；无法从设计书写“输出工件可被 `Store.read`/导出消费”的有限测试 | 指定 L1 提案/输出/validator 工件的内容、摘要算法、存储归属与 `input_refs/output_refs` 约定 |
| L1-D13 | `SCHEMA_RESPONSIBILITY.md` L1 atomicity 行（52–56 行）vs `L1Decomposer._child` | 不完整/假定知识 | SCHEMA：“`children[].atomicity` Runtime 推导……从可信评估读取局部责任证据”；`_child` 直接接收调用方 `atomicity` 字符串并执行 `Atomicity(*(item is not None for item in evidence), rationale)`（约 101–128 行） | 直接旧 wire 的调用方可自报四个字符串使节点被标成 atomic，测试只需传字符串；无法按设计证明“可信评估”来源 | 明确 legacy wire 的 `atomicity` 是否必须携带受信证据引用/签名、由谁生成；或将 legacy `submit` 标注为仅受信内部入口并加证据门禁 |

### 6.3 歧义与容易被迫猜的规则

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| L1-D14 | P0 §2.1 局部目标/OR；`l1_decomposer._validate_interfaces`、`node_graph.Obligation` | 歧义 | 设计只说 L1 拆出“有局部目标的节点集合”“互斥候选为 OR”；代码规定目标按 `casefold().split()` 归一化后不得与父/兄弟相同，且 OR 替代必须 ≥2，设计未列规则 | `test_lost...` 镜像目标、OR 单替代拒绝的测试依据部分来自实现/NodeGraph；无法判断合法重述父目标的窄 scope 子节点是否允许 | 明确“distinct local goal”的比较规则（大小写、空白、语言/归一化）、是否允许与父目标同文不同 scope，以及 OR 最小替代数 |
| L1-D15 | P0 §2.1“独立可执行/可核验验收方法”；`SCHEMA_RESPONSIBILITY` L1 `method` 行 | 不可验证/不完整 | 设计：“节点须有……独立可执行/可核验验收方法”；SCHEMA：“`method` 是可核验的验收方法意图……实际结果由独立校验产生”；`_acceptance` 只要求非空字符串 | 在 L1 层无法写有限测试证明方法真的可执行/独立；测试只能查字符串非空和端口引用。若把语义验证放 L1 会误把文本当验证 | 明确 L1 只做结构检查、执行核验归属 NodeGraph/L2/L3/Validator，并列哪些检查由哪个阶段负责；为方法格式给版本化引用或明确不限制文本 |
| L1-D16 | P0 §2.2（52 行）、CI-13 vs `l1_decomp_events`/`l1_decomp_feedback` schema | 不完整 | P0：“上下游继承真实 source_refs、许可、污染、权限和禁训决议”；`record_feedback`/事件仅存文本字段，未定义 source/license/permission 承载字段 | 不能在本文件写来源/许可继承验收；当前 `safe` 只挡敏感内容，不能证明权限/许可沿 L1 feedback/proposal 传递 | 定义 L1 事件/反馈的 source metadata 信封或明确由 Runtime 外层统一注入并在导出前校验，补对应审计字段 |
| L1-D17 | SCHEMA L1 `node_id`（25 行）、`_plan` 废弃 ID 检查 | 假定知识 | SCHEMA：“`L1Decomposer._plan` 检查重名、分支归属和废弃 ID”；设计未解释“废弃 ID”何时产生（被移除节点及其后代？跨 revision？跨 run？）也未给 ID 字符/长度/大小写规则 | `test_child_identity...` 只能把“删除后历史 ID 不可复用”当实现规则；无法判断新任务/新 run 是否允许同名 ID 或合法重建 | 显式定义 ID 命名空间（run/task 作用域）、字符/长度、废弃条件与跨版本复用规则 |

### 6.4 完整性清单（L1Decomposer 相关设计面）

判据：实现者读到这里是否被迫猜。`SPECIFIED` = 可直接实现/测试；`VAGUE` = 提了但不可执行；`MISSING` = 没提；`N/A` = 给理由。

| 设计面 | 状态 | 依据与被迫猜点 | 影响 |
|---|---|---|---|
| L1 拆分字段（children/assignments/局部契约） | PARTIAL/SPECIFIED（旧 wire 语义清楚；新 `minari.role/1` 与旧 wire 关系见 L1-D04） | P0 §2.1、CORE02 L1、SCHEMA L1；适配器前/后必填字段需明确 | 旧格式测试可写；直接接受新 wire 的预期不能写 |
| 子节点目标、scope、约束、输入/输出端口 | PARTIAL（scope/约束越界规则由 NodeGraph 明确；目标归一化规则见 L1-D14；继承端口类型规则由代码/NodeGraph 实现） | SCHEMA L1；P0 §2.1/§2.2；CORE02 L1 | 可测越界/类型；目标语义与输入长度无设计边界 |
| 义务覆盖、AND/OR、分派 | SPECIFIED（核心覆盖/模式保持明确；OR ≥2 与边必要性 VAGUE） | P0 §1/§2.1/§4.1；SCHEMA assignments；L1-D10/L1-D14 | 可测缺失/重复/模式；不能推出所有多子任务必须有边 |
| atomicity 与 direct | VAGUE | CI-02/T1、SCHEMA atomicity/direct、L1-D02/L1-D03/L1-D13；可信证据来源和复开权限未定 | 不能测试可信原子性/直入/复开正确性，只可测结构字段 |
| 修订、失效、反馈绑定 | PARTIAL/VAGUE | CI-06/14、T6、P0 §2.2；L1-D05/L1-D06/L1-D07；feedback 来源与 replay 规则未定 | 可测当前 revision/健康兄弟；不能测完整反馈 provenance/replay |
| 递归 intents 与状态机 | VAGUE | CI-02/T3/T4；L1-D08；intent 消费/去重/取消未定 | 只可测直接返回列表，不可测长期状态机 |
| L2 `apply_local` / 契约变化 | VAGUE | CI-03、CORE02 L2、SCHEMA 跨角色；L1-D09；raw receipt ↔ proposal 绑定未定 | 可测 guard status/rollback；不能证明 CA-03 causal identity |
| 额度、轮次、深度、预算 | VAGUE | CI-10/T7、P0 §2.2；L1-D06/L1-D07；默认值/边界/终态未定 | 可测已实现越界，不能以设计决定数值或状态 |
| 身份、版本、幂等、冲突 | PARTIAL | CI-09/T8/CA-04；L1-D11/L1-D05；错信封是否落事件/反馈回放顺序未定 | 可测正例/常见冲突；无法完整满足 rejected 可查/幂等 |
| 工件与四路对账 | MISSING/VAGUE | CA-08、P0 §2.2；L1-D12；L1 无真实 Store artifact 物化规则 | 不能验证 CA-08 工件可读/可重放 |
| 权限、安全、来源、训练边界 | PARTIAL | CI-13、CA-05/07/08、P0 §2.2；L1-D16；敏感 `safe` 可测，来源/权限元数据未定 | 可测敏感拒绝与 flags；不能签发来源/准入链通过 |
| CA-01..10、T1–T8 独立验收 | N/A（本文件） | CORE_ACCEPTANCE 要求独立审查、真实教师/隔离探针/根级 oracle；本单为零真实调用、单文件离线测试 | 本报告只提供开发测试证据，不签发核心验收 |

## 7. 变异自检

方法：将 `data_factory/l1_decomposer.py` 复制到 `/tmp/l1_decomposer.audit_backup.py`；每个变异仅临时替换一个核心判断，运行对应定向测试，退出后无条件恢复并校验 `cmp`/SHA-256。所有变异均不落盘。

| 编号 | 手工变异（原片段 → 变异后） | 运行测试 | 观察结果 |
|---|---|---|---|
| M1 | `_plan` 子节点数边界：`if len(raw_children) > self.max_children:` → `>=` | `test_depth_and_node_counts_reject_with_durable_events` | `rc=1`，`FAILED (errors=1)`；合法 `max_children=1` 被误拒，测试抓到 |
| M2 | `_child` 依赖验收约束：`if edge["input_port"] not in acceptance.get(...):` → `if False and ...:` | `test_edges_require_consumer_contract_and_use_in_acceptance` | `rc=1`，`FAILED (failures=3)`；未验收端口/错误验收类被抓 |
| M3 | `_plan` 废弃 ID：`if node_id not in previous and db.execute(` → `if False and node_id not in previous and db.execute(` | `test_child_identity_retired_ids_removal_and_obligation_preservation` | `rc=1`，`FAILED (failures=1)`；rev4 后 branch 复用被抓 |
| M4 | `_plan` 无变化检查：`if dict(previous) == {...}:` → `if False and dict(previous) == {...}:` | `test_revision_requires_real_change_and_historical_replay_is_stable` | `rc=1`，`FAILED (failures=1)`；相同提案被误接纳抓 |
| M5 | `apply_local` 回执门禁：`if not intent or intent["status"] != "PROPOSED":` → `if not intent:` | `test_apply_local_requires_current_proposed_l2_round_and_rolls_back` | `rc=1`，`FAILED (failures=1)`；`NEEDS_L1_CONFIRMATION` 被误走本地路径抓 |

恢复结果：`source.read_bytes() == backup.read_bytes()` 为 `True`；恢复后 SHA-256 `fbe19ec29051957eb2d450255f439d4cea514fc5bc3ab2fa97afe976df1e7555` 与审查前一致。5/5 变异均被抓，未发现等价变异。

## 8. 双模结果与改动清单

### 8.1 测试运行结果

| 模式 | 命令（仓库根目录 `.venv-df`） | 结果 |
|---|---|---|
| 审查前基线常模 | `.venv-df/bin/python -B -m unittest -v tests.test_l1_decomposer` | `Ran 9 tests in 21.133s`，`OK` |
| 最终常模 | `.venv-df/bin/python -B -m unittest -v tests.test_l1_decomposer` | `Ran 20 tests in 49.280s`，`OK`，skipped=0 |
| 最终 `-O` | `.venv-df/bin/python -B -O -m unittest -v tests.test_l1_decomposer` | `Ran 20 tests in 49.383s`，`OK`，skipped=0 |

全部为离线临时 `Store`、合成提案和离线 L2 checker；无网络、无真实教师、未触碰 `configs/.env`、未提交/暂存。全仓全量套件、D1/D2 与冻结审计未在本单重新运行（本单仅修改测试文件与审查报告，工单要求定向常模/-O 双模；生产代码未改）。

### 8.2 测试文件改动清单（无瞒报）

- **删除**：无整项测试。
- **新增 11 项**：`test_proposal_and_nested_contract_shapes_are_rejected`、`test_inherited_ports_constraints_and_scope_are_conserved`、`test_multi_obligation_assignments_are_complete_and_order_independent`、`test_child_identity_retired_ids_removal_and_obligation_preservation`、`test_revision_requires_real_change_and_historical_replay_is_stable`、`test_invocation_replay_is_canonical_conflict_safe_and_cross_task_isolated`、`test_stale_revision_unknown_target_and_invalid_request_fields_are_rejected`、`test_feedback_binding_idempotency_conflict_and_cross_task_binding`、`test_shared_task_budget_across_recursive_l1_rounds`、`test_sensitive_rejection_is_quarantined_without_echo`、`test_apply_local_requires_current_proposed_l2_round_and_rolls_back`。
- **强化 4 项**：`test_edges_require_consumer_contract_and_use_in_acceptance`（端口类型错配）、`test_and_or_modes_are_preserved`（OR 单替代边界）、`test_sqlite_reopen_replays_outcomes_without_graph_or_round_changes`（冲突后预算不变）、`test_round_budget_rejection_rolls_back_graph_and_round`（used/remaining 断言）。
- **共享 helper 强化/修正**：`reject` 去掉与 CA-04 冲突的 `assertNotIn("proposal", event)`，增加拒绝事件身份/flags/无轮次断言；理由见 2.3 与 5.1。
- **跳过/放宽 Validator/证据/权限/准入断言**：无。未删除或放宽 Validator、认证、证据、权限或正式准入断言。

### 8.3 对 BIR/BCS 机制的改动

无。未改 `behavior_proto/`、`schemas/`、冻结 BIR v0.2/BCS v0.1/Primitive v0.2、`data_factory/scorer.py`、覆盖口径、正式准入/安装或导出入口。`L1Decomposer` 与测试事件仍保持 `training_eligible=false`、`production_enabled=false`；本报告不批准任何 Primitive、不改变正式训练资格。

## 9. 未验证范围与后续建议

- **后续另开单处理**：第 5 节的 6 项实现/验收差异（拒绝提案可查与隔离、L1 工件物化、反馈重放幂等、L2 local proposal 绑定、预算耗尽事务状态、L1 `feedback_ref` 语义）均需先确认设计口径再由单独修复单处理；本单未实施修复。
- **未验证**：真实教师响应与 L1 模型自主拓扑（CA-03/T2–T4 实跑）、完整 L2/L3/L0 组合链、CA-02 形状/语义统计、D1/D2、全量常模/-O、冻结审计、跨进程并发/中断和正式训练准入。离线合成测试只证明当前 L1Decomposer 结构/持久化/拒绝路径的开发证据，不等同于核心验收通过。
- **建议下一步**：先由维护者确认 L1-D01/L1-D03/L1-D04/L1-D09/L1-D14 等口径，再修复第 5 节实现差异；修复后补相应失败路径测试，并回归本文件 20 项与全仓双模。
