# TEST-AUDIT-04 · `l2_reasoner.py` 逐文件测试审查

2026-12-31 · 执行模型 DeepSeek（ds） · 零真实教师调用

- 源文件：`data_factory/l2_reasoner.py`
- 测试文件：`tests/test_l2_reasoner.py`
- 设计真源：`docs/research/CORE_INVARIANTS.md`（CI-01..14）、`docs/research/CORE_ACCEPTANCE.md`（CA-01..10、T1–T8、四路对账）、`docs/research/SCHEMA_RESPONSIBILITY.md` L2 段落与跨角色策略、`docs/research/CORE02_ROLE_CONTRACT.md` L2/L0 与跨角色规则、`docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §1/§2.1/§2.2/§4.1/§4.2。
- 历史背景（非设计真源）：`reports/data_factory/RD05_L2_REASONER_20261229.md`、`reports/data_factory/CORE02_BUILD_20261230.md`、`reports/data_factory/CORE04_FIX_20261231.md`。
- 边界：只改 `tests/test_l2_reasoner.py` 与本报告；未改被测源文件、其他测试文件、设计书、冻结 BIR/BCS/Primitive、Validator、评分/coverage 口径或验收标准；未执行 `git add` / `commit` / `push`；未启用付费 API、未发真实教师调用；临时备份与变异均在 `/tmp`，未落盘到仓库。
- 基线说明：`data_factory/l2_reasoner.py` 在本次审查前已有 CORE-02a 的未提交改动（`recursive` 模式、`STOP`/`TYPED_HOLE`、`local_results`、`closure_choices` 等），本单按当前工作树只读审查；主分支提交与本单动作无关。

## 结论

1. **测试集改动**：删除整项测试 **0** 项；新增独立测试方法 **10** 项；强化/修改既有测试 **0** 项；跳过 **0** 项、放宽断言 **0** 项。测试数量由 **12 项增至 22 项**。
2. **定向双模**：常模 `.venv-df/bin/python -B -m unittest -v tests.test_l2_reasoner` → `Ran 22 tests in 87.210s`, `OK`，skipped=0；`-O` 模 `.venv-df/bin/python -B -O -m unittest -v tests.test_l2_reasoner` → `Ran 22 tests in 86.653s`, `OK`，skipped=0。全部离线 `Store`/合成 checker，零真实教师调用。
3. **冗余核对**：逐条检查既有 12 项及跨文件重叠后，没有发现“断言完全等价且删后不丢设计语义”的整项测试，故不删除。保留候选与跨文件重叠（只上报、不删除其他测试文件）见第 2 节。
4. **补缺口**：围绕 L2 动作与边界、独立 checker 结果与关闭门禁、轮次原因、Primitive 版本白名单、STOP/TYPED_HOLE、递归父节点义务与 `local_results`、预算恰耗尽/无进展、跨节点身份与调用复用、脱敏/工件摘要、输出形状与持久拒绝事件，新增 10 项测试（第 3 节）。
5. **发现 9 项实现与设计不一致/高风险边界（只上报，不改源文件，见第 5 节）**：
   - 递归模式接受任意 dict `behavior`，`L2Reasoner.submit` 本身不复核冻结 BIR/BCS，直接调用可绕过运行时 `_check_behavior`。
   - 递归模式 `close=True` 在非全 PASS 时静默降级为 `close=False`，与非递归模式拒绝 `close=True` 的行为不一致。
   - 递归模式反馈只保留 verdict/evidence_ref，剥掉 `observation` 诊断（CA-04/T6 要求真实诊断回送）。
   - 递归模式 `gap_expired` 在图版本推进后以反馈旁路旧缺口，未核对旧 L0 请求是否已结算/放弃。
   - `propose.parts` 在 `L2Reasoner._validate_output` 中仅允许字段名，不校验 CORE02 部件契约；非法 `parts` 可被记录为 `PROPOSED`。
   - 前一角色为 L1 时递归 `_feedback` 返回合成 reason，不读取/核对 L1 提案与检查工件。
   - OR 义务多个替代均已有证据时 `closure_choices` 取第一个，未定义排他/择优规则。
   - `goal.checks` 为空时合成 `["l2_structure"]`，`_local_text` 使用 8 字符子串阈值，均为无设计依据的魔法值。
   - L2 gap 提交额外要求 `node_queue_nodes`/`node_queue_work` 的当前 `CLAIMED` 行；设计未规定该门禁由 L2Reasoner 持有，换调度器或 `L0NodeQueue` 状态时可能被非设计原因拒绝。
6. **设计书问题**：共登记 **19** 条（L2-D01..L2-D19，含矛盾/优先级、不完整、歧义、假定知识、不可验证），另附 L2 设计面完整性清单；均只给建议，不落盘改设计书。
7. **变异自检**：5 处临时手工变异全部被测试集抓住（5/5）；每次从 `/tmp` 备份恢复后源文件字节一致、SHA-256 与审查前一致。

## 1. 审查基线与覆盖映射

### 1.1 文件与哈希

| 文件 | 审查前 | 审查后 | 说明 |
|---|---|---|---|
| `data_factory/l2_reasoner.py` | `79065951eae028150221724089e56226caaa84fb5b926189fab17169fb3f6da0` | 同左 | 未修改生产文件；按当前工作树（含 CORE-02a 未提交改动）只读审查 |
| `tests/test_l2_reasoner.py` | `3fdadd2cb164f39753b18127ab6b8e7ecb65f6bb9dbdd953f11be579e5054ac5` | `35c851b3b82d686549cfd4a2bc1c1ba82873f2b950d7a24b9e6621dd7aba8d54` | 12 项增至 22 项；删除 0、新增 10、既有测试修改 0 |
| `reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md` | 不存在 | 本报告 | 仅审查报告 |

### 1.2 设计与测试覆盖总览

| 设计面 | 设计条款（真源原文要点） | 既有/新增覆盖入口 |
|---|---|---|
| L2 单节点局部投影与回放 | P0 §2.2（L46）“包含局部目标、必要祖先义务、允执边界、真实就绪依赖/工具观察、合法候选及上一轮反馈；无无关兄弟答案、未来信息、私有 Oracle 或教师隐藏参考。记录实际发送内容或可重放引用”；CI-05；SCHEMA L2（L65） | `test_projection_is_replayable_and_only_shows_local_provenance`、`test_hidden_fields_and_unvetted_primitives_are_rejected_without_recording_payload`、`test_local_output_scope_ports_and_ready_dependencies_are_enforced` |
| L2 动作与输出形状 | SCHEMA L2（L69–97）六种单键动作表；CORE02 L2（L30–37）ask/propose/plan/behavior/bind/stop；CI-08（合法 Typed Hole） | `test_proposal_and_gap_are_explicit_and_do_not_revise_the_graph`、`test_local_plan_must_reference_a_local_verification_condition`、`test_intermediate_behavior_pass_alone_does_not_authorize_another_round`、新增 `test_stop_and_typed_hole_are_nonclosing_outcomes`、`test_invalid_output_shapes_reject_with_durable_events` |
| 节点契约、端口、依赖与 Primitive | CI-03/CI-08；CA-06；P0 §2.1（L31）；SCHEMA `primitive_refs`（L93） | `test_local_output_scope_ports_and_ready_dependencies_are_enforced`、新增 `test_primitive_allowlist_is_node_and_version_bound` |
| 同节点多轮、真实反馈与独立失败 | CI-06；P0 §2.2（L45）“记录 role、round/attempt、invocation/candidate、input/output 工件、前一轮 feedback、validator 证据。再推理必须引用实际反馈、缺口、分解变化或独立失败”；CA-04；T6 | `test_actual_failed_check_causes_second_l2_round_and_no_feedback_repeat_is_rejected`、`test_intermediate_behavior_pass_alone_does_not_authorize_another_round`、新增 `test_round_change_causes_and_independent_failure_are_gated` |
| 单轮关闭、独立检查与终态 | CI-03/CI-06；CA-01/CA-06；SCHEMA L2（L99）“Runtime 只在现行 `_admit` 的原子性、证据和绑定门禁全部通过后关闭”；P0 §2.2（L49）DONE≠业务 PASS | `test_one_round_closure_requires_all_independent_checks_without_publishing_graph_pass`、新增 `test_independent_checker_results_and_closure_gates_are_enforced` |
| 子节点提案与缺口上行 | CI-03/CI-05；P0 §2.1（L31）/§2.2（L47）；CORE02 L2 `propose`（L33）/`ask`（L32）；SCHEMA L2（L78–85） | `test_proposal_and_gap_are_explicit_and_do_not_revise_the_graph`；已解析缺口/`gap_response` 由 `tests/test_node_acceptance.py` 只读覆盖（见 2.4） |
| 递归父节点、本地子结果与义务就绪 | CI-03/CI-05/CI-14；CA-04/CA-05；CORE02 L2（L28）“按当前义务附已验收的 `local_results`”；P0 §1（L23）AND/OR | 新增 `test_recursive_parent_waits_for_obligations_and_rejects_stale_local_results`；`tests/test_recursive_runtime.py` 只读间接覆盖 |
| 预算、轮次、无进展与恢复 | CI-09/CI-10；T7；P0 §2.2（L50）“根级累计调用/Token 限额及节点轮次…限制重试与无进展循环”；CORE02 `plan`（L34）“重复同一状态由轮次门禁终止” | `test_reopen_restores_gap_projection_and_idempotency_even_after_revision`、`test_node_round_budget_rejection_does_not_persist_output_or_request`、新增 `test_budget_exhaustion_and_no_progress_stop_are_bounded` |
| 身份、版本、幂等与并发 | CI-05/CI-09；T8；CA-05；P0 §2.2（L45/50） | `test_reopen_restores_gap_projection_and_idempotency_even_after_revision`、`test_concurrent_replay_does_not_create_duplicate_rounds_or_requests`、`test_round_admission_and_l2_artifacts_commit_together`、新增 `test_cross_node_projection_and_invocation_reuse_are_rejected`、`test_noncallable_checker_and_submit_argument_boundaries_reject_before_round` |
| 安全、脱敏、工件与对账 | CI-13；CA-05/CA-08；P0 §2.2（L52）“安全、来源与准入”；CA-06（交付引用同一份经验证工件） | `test_hidden_fields_and_unvetted_primitives_are_rejected_without_recording_payload`、新增 `test_sensitive_payloads_and_tampered_artifacts_are_rejected_without_rounds` |

只读核对的其他测试文件：`tests/test_recursive_runtime.py`（通过 RecursiveRuntime 间接覆盖 L2 `stop`、`typed_hole`、递归 `local_results`、L1 修订后 L2 续跑、无进展与预算）、`tests/test_node_acceptance.py`（发票场景下的 L2 两轮反馈、已解析 L0 缺口、L3 失败回流的 `independent_failure`、重启/预算/输出过滤）、`tests/test_l1_decomposer.py`（经 L2 产生 PROPOSED/NEEDS_L1_CONFIRMATION 的 `apply_local`）、`tests/test_role_schema.py`（`L2_OUTPUT` 与 `l2_input`/`l2_output` 适配）。本单未修改这些文件，也不把其测试搬到本文件重复实现。

## 2. 删除清单与冗余证明

### 2.1 删除项（0 项）

| 删除项 | 理由 |
|---|---|
| 无 | 既有 12 项各对应不同设计等价类或不同状态/恢复路径；未发现删后行为仍有等价覆盖且不降低设计语义的整项测试 |

### 2.2 核对后保留的疑似重复候选

| 候选 | 为何不删 |
|---|---|
| `test_projection_is_replayable_and_only_shows_local_provenance` vs `test_node_acceptance.py::assert_no_whole_task` | 前者核对精确可见键集合、祖先义务、依赖、Primitive、边界和 `read_artifact` 往返；后者只对生成载荷做整题字段黑名单检查，不能替代投影语义断言。 |
| `test_hidden_fields_and_unvetted_primitives_are_rejected_without_recording_payload` vs `test_local_output_scope_ports_and_ready_dependencies_are_enforced` | 前者覆盖**投影阶段**的 4 个隐藏字段名、非原子根、跨节点契约重写和拒绝事件不落载荷；后者覆盖**输出阶段**的目标/依赖/Primitive/scope/绑定/文本泄漏。两个阶段和等价类不同。 |
| `test_actual_failed_check_causes_second_l2_round_and_no_feedback_repeat_is_rejected` vs `test_one_round_closure_requires_all_independent_checks_without_publishing_graph_pass` | 前者是多轮失败→反馈→修复与因果引用；后者是单轮关闭门禁、证据不足拒绝及关闭后拒绝再开轮；无重叠断言可互替。 |
| `test_reopen_restores_gap_projection_and_idempotency_even_after_revision` vs `test_concurrent_replay_does_not_create_duplicate_rounds_or_requests` | 前者验证跨 Store 重开、图版本推进后的回放/冲突/旧投影拒绝/预算不变；后者验证 SQLite 并发事务下同一 invocation 只产生一轮一请求。并发与重开是两个不同恢复维度。 |
| `test_round_admission_and_l2_artifacts_commit_together` vs `test_node_round_budget_rejection_does_not_persist_output_or_request` | 前者是“写入中途异常 → 事务全回滚（仅投影保留）”；后者是“NodeRounds 预算拒绝 → 不落输出/请求但保留拒绝事件”。失败原因与事务范围不同。 |
| `test_local_plan_must_reference_a_local_verification_condition` vs `test_intermediate_behavior_pass_alone_does_not_authorize_another_round` | 前者是 `local_plan` 的步骤检查引用必须在局部契约内；后者是 `intermediate_behavior` 的 PASS 不构成再推理原因。动作类型与状态迁移不同。 |
| 已解析缺口端到端测试 vs `test_node_acceptance.py::test_gap_crosses_roles_and_only_exact_response_releases_wait` | 本次**未新增**已解析缺口端到端测试；仅补了 `gap` 原因缺少前置请求等直接门禁，避免重复 `test_node_acceptance.py` 的 L0 响应/唤醒链。 |

### 2.3 断言放宽/跳过记录（无瞒报）

- 未跳过测试；未删除或放宽任何 Validator、独立检查、证据、权限、准入、预算或敏感性断言。
- 既有 12 项的断言未修改；新增测试的预期均从设计书条款（见第 3 节）和既有设计语义推导，不从实现反推。

### 2.4 其他测试文件中的重叠（只读上报，不删除）

| 文件/测试 | 与本文件重叠 | 处理 |
|---|---|---|
| `tests/test_node_acceptance.py::test_gap_crosses_roles_and_only_exact_response_releases_wait` | 覆盖 L2 gap → L0 请求 → 精确 respond → `gap_response` → L2 续轮，与本文件 `test_proposal_and_gap...` 的 gap 请求字段有部分重叠 | 不删本文件测试（本文件是 L2 单元门禁，不依赖 L0 全链）；也未新增重复的已解析缺口测试。 |
| `tests/test_node_acceptance.py::test_checked_l2_feedback_and_l1_revision_preserve_history`、`test_restart_replay_budget_failure_and_local_io` | 覆盖 L2 两轮反馈、重放、token 预算、禁训标记与输出过滤，与本文件既有 4/7/8/9/10 有行为重叠 | 只读上报；其余文件包含 L1 修订、Store 重开、队列/组合集成，不删除本文件或该文件的测试。 |
| `tests/test_recursive_runtime.py::test_t6_failed_child_local_revision_preserves_unaffected_evidence`、`test_l2_stop_preserves_unknown_or_failure`、`test_f08_frozen_bundle_and_primitive_gate_with_typed_hole`、`test_t7_cycle_no_progress_and_node_budget` | 间接覆盖递归 L2 的 `local_results`、`stop`、`typed_hole`、无进展/预算 | 只读上报；新增直接 L2 单元测试补的是 `L2Reasoner` 自身门禁（AND/OR 义务就绪、陈旧 `local_results`、allowlist 版本、关闭/checker 契约），不是重复 Runtime 端到端断言。 |
| `tests/test_l1_decomposer.py::test_apply_local_requires_current_proposed_l2_round_and_rolls_back` | 通过真实 L2 `child_proposal` 覆盖 PROPOSED/NEEDS_L1_CONFIRMATION 与 `apply_local` 拒绝 | 只读上报；本文件既有 `test_proposal_and_gap...` 只覆盖 contract_change + scope；未重复新增 PROPOSED 测试。 |

## 3. 新增与强化测试清单

### 3.1 新增测试（10 项）

| 测试方法（`L2ReasonerTests`） | 对应设计条款（原文要点） | 覆盖内容与防的回归 |
|---|---|---|
| `test_noncallable_checker_and_submit_argument_boundaries_reject_before_round` | SCHEMA L2（L65/99）独立 checker 与 Runtime 门禁；CI-06（候选、尝试、轮次、图修订分开）；CI-09/CA-05；P0 §2.2（L45）记录 round/attempt/invocation/candidate | 非 callable checker；`close` 非 bool；`attempt` 0/-1/bool/float；`tokens_used` 负/bool/float；空白 `projection_ref`/`invocation_id`/`candidate_id` 均在落轮前拒绝；显式 `attempt=2` 与 `tokens_used=0` 边界可接受且与 `round=1` 分离；同一 invocation 以重排 JSON 键序重放返回原回执且不增轮。防参数漂移、零/负值绕过、轮次与尝试混淆、键序敏感重复轮。 |
| `test_independent_checker_results_and_closure_gates_are_enforced` | CI-06/CI-08；CA-06；SCHEMA L2（L99）；CORE02 L2（L36/39） | checker 返回非法 verdict、空白 `evidence_ref`、非法 observation、未知检查键、非对象结果、禁用字段键均拒绝并落 `SUBMISSION_REJECTED`；`intermediate_behavior` 关闭有输出端口的节点被拒；非原子叶子关闭被拒；两项独立条件只报一项时关闭被拒；无输出原子节点以 `intermediate_behavior` + PASS 关闭成功且不发布图证据。防缺证/伪造证据关闭、非原子关闭、端口绑定漏项。 |
| `test_round_change_causes_and_independent_failure_are_gated` | CI-06；CA-04；T6；P0 §2.2（L45）；CORE02 L2（L39） | 首轮引用 prior feedback/cause 被拒；后续未知 `change_kind="resample"` 被拒；无前置请求的 `gap` 原因被拒；真实 FAIL 反馈可用 `independent_failure` 进入第二轮；PASS 反馈不能再用 `independent_failure` 或 `feedback` 强制重复。防仅再采样、无因果多轮、把 PASS 当失败。 |
| `test_primitive_allowlist_is_node_and_version_bound` | CI-08；CA-06（合法 Primitive 候选及准入版本）；CORE02 L2（L28）；SCHEMA L2（L93） | 按 `(task,node,node_version)` 的白名单只对当前节点版本生效；错版本/错节点/错任务拒绝；allowlist 中重复/空白/非列表引用在构造时拒绝；图修订使节点版本从 1 升到 2 后旧白名单失效，新版本白名单可用；投影候选去重排序。防 Primitive 越权/跨版本复用。 |
| `test_stop_and_typed_hole_are_nonclosing_outcomes` | CI-08（保留 UNKNOWN、合法 Typed Hole）；CA-01/CA-06；SCHEMA L2（L97）；CORE02 L2（L37） | `STOP` 记录 `business_status=UNKNOWN`、`node_closed=False`、无图证据；即使有反馈也不能用 `STOP` 关闭；递归模式 `TYPED_HOLE` 记录 UNKNOWN、不关闭、不生成虚假检查、无图证据。防停止/洞被当作成功或伪造成 PASS。 |
| `test_recursive_parent_waits_for_obligations_and_rejects_stale_local_results` | CI-03/CI-05/CI-14；CA-04/CA-05；CORE02 L2（L28）`local_results`；P0 §1（L23）AND/OR | 递归父节点在 OR 无已验证替代/AND 未全验证时拒绝投影；验证后 `local_results` 只含当前义务的已验收子结果；OR 新增替代证据后旧投影提交被 `stale local child results` 拒绝；新投影覆盖两个子结果；父节点关闭产生显式 OR choice 且指向已验子节点。防父节点早跑、消费陈旧子证据、OR 选择缺失。 |
| `test_budget_exhaustion_and_no_progress_stop_are_bounded` | CI-06/CI-10；T7（节点共享累计预算、耗尽终态、拒绝越限）；CA-05；P0 §2.2（L50）；CORE02 `plan`（L34） | `max_invocations=1` 恰耗尽后第二轮 `RoundBudgetExceeded` 且不留输出/轮次、预算 used=1/remaining=0；`max_tokens=5` 恰好用满接受、再多 1 token 拒绝且不留轮次；重复同一 FAIL 输出触发 `no_progress=true`、`STOPPED_NO_PROGRESS`，下一轮 `RoundStopped` 且轮次保持在 2。防预算重置/off-by-one/无进展无限重试。 |
| `test_cross_node_projection_and_invocation_reuse_are_rejected` | CI-05/CI-09；T8；CA-05；P0 §2.2（L45/50） | 跨节点投影被拒；已有图证据的已关闭节点拒绝再投影；旧非递归路径拒绝已分解节点；未知 task/node 拒绝；L1 已使用的 invocation 不能再给 L2 新轮；同一 invocation 仅 JSON 键序变化可重放；同一 invocation 改 `close` 冲突被拒。防串单、跨角色复用 invocation、错版重放。 |
| `test_sensitive_payloads_and_tampered_artifacts_are_rejected_without_rounds` | CI-13；CA-05/CA-06/CA-08；P0 §2.2（L52）安全、来源与准入 | bearer 合成敏感值在持久化前拒绝，事件 ID 可定位且事件不含明文；篡改 `l2_reason_artifacts` 投影载荷后 `read_artifact` 与提交均报摘要不匹配；未知 ref 拒绝；拒绝后无轮次、无预算初始化。防敏感内容落盘/回显、工件篡改被消费。 |
| `test_invalid_output_shapes_reject_with_durable_events` | SCHEMA L2（L69–97）字段表；CORE02 L2（L32–37）；CA-01（每项有入场、决策与验证事件）；CA-08 | 非对象输出、额外顶层字段、缺 payload、未知 kind、空 plan、空白 plan action、缺绑定输出、空 proposal checks、空白 contract_change、gap 缺/空白 question、stop 缺/空白 reason 共 14 类无效输出均在落轮前拒绝，持久 `SUBMISSION_REJECTED` 事件带同一 event_id、不回显载荷、无轮次与预算残留。防结构漂移与拒绝不可对账。 |

### 3.2 既有测试强化（0 项）

无既有测试方法被修改或强化；仅新增 import（`json`、`RoundStopped`）和夹具辅助 `passing_checker`/`pipeline`（不新增测试项）。既有 12 项保持原文断言。

## 4. 技法逐项核对

### 4.1 等价类划分

- **查了什么**：动作与输出种类（`binding`/`local_plan`/`intermediate_behavior`/`child_proposal`/`gap`/`stop`/`typed_hole`）；输入合法性（对象/非对象、必填/可选/额外字段、空白/非字符串/布尔整数混用）；检查结果（PASS/FAIL/UNKNOWN、缺失/非法证据引用、未知/禁用键）；轮次原因（首轮/后续、无因果/未知kind/独立失败/缺口/分解变化/PASS 反馈）；Primitive 白名单（允许/未允许/错节点/错任务/错版本/非法列表）；模式（非递归/递归、原子/非原子、AND/OR）；状态（开放/关闭/已有图证据/陈旧投影/陈旧子结果）。
- **补了什么**：新增 10 项对上述每个未覆盖类选至少一个代表，并在同一类内避免重复添加；每个拒绝同时断言不落轮、预算不变或仅留存明确投影，事件与异常 event_id 对齐。
- **无适用/已上报**：字符串/数组长度上界、输出/计划步数上限、未知 kind 校验的 schema 归属等在设计中无数字或归属，见 L2-D15/L2-D05，不自行设预期。

### 4.2 边界值

- **查了什么**：`attempt` 0/1/2/负/bool/float；`tokens_used` 0/正/负/bool/float；`max_invocations` 1（恰耗尽后拒绝）；`max_tokens` 5（恰耗尽接受、越 1 拒绝）；`max_no_progress_rounds` 1（首次重复即停）；轮次 1→2→3（终止后拒绝）；原子节点输出端口 0/1 个；node_version 1→2（旧白名单失效）；`local_results` 子结果 0/1/2 个；OR 替代 1/2 个；关闭检查项 1/2 个（部分提供拒绝）；空白/空串字段。
- **补了什么**：`test_noncallable_checker_and_submit_argument_boundaries_reject_before_round`、`test_budget_exhaustion_and_no_progress_stop_are_bounded`、`test_recursive_parent_waits_for_obligations_and_rejects_stale_local_results`、`test_independent_checker_results_and_closure_gates_are_enforced`、`test_primitive_allowlist_is_node_and_version_bound`、`test_invalid_output_shapes_reject_with_durable_events`。
- **未补与原因**：输出大小/字符串长度/嵌套深度/超时阈值设计未给，见 L2-D15；当前实现在 `_submit_in_tx` 对 0 token 与 `reserve_invocation` 对恰耗尽 0 token 的口径差异未写入设计，未用测试锁定，见第 5、6 节。

### 4.3 判定表

- **查了什么**：`kind` × payload 合法性 × `close` × 节点原子性/是否有子节点 × 是否有输出端口 × 递归模式；checker 结果 × 是否关闭；前轮 verdict（PASS/FAIL/UNKNOWN）× 新 `change_kind`（feedback/independent_failure/gap/decomposition_change/未知）；Primitive 白名单 × task/node/version；父义务 AND/OR × 已验证子节点数；预算剩余（调用/Token）× 提交阶段。
- **补了什么**：上述已定义格由新增测试覆盖（尤其 `test_independent_checker_results_and_closure_gates_are_enforced` 与 `test_round_change_causes_and_independent_failure_are_gated`）。
- **判定表空格（设计洞，不自行定预期）**：`close` 由谁提供、递归静默降级还是拒绝（L2-D03）；非全 PASS 时 `business_status` 与 STOP/TYPED_HOLE 的状态映射（L2-D06）；`behavior` 以 string 还是 BIR/BCS dict 表达、dict 是否可关闭（L2-D02/D14）；`propose.parts` 由哪层校验（L2-D05）；`gap_expired` 与 L1 续跑的 cause 语义（L2-D08）；OR 多替代同时有证据时的选择（L2-D18）。

### 4.4 状态迁移

- **查了什么**：合法迁移：首轮→FAIL→`feedback`→PASS 关闭；FAIL→`independent_failure`→第二轮；FAIL→重复同输出→`STOPPED_NO_PROGRESS`；gap 请求→`requests` 持久化→重开读取；图修订→`decomposition_change` 新轮；递归父节点无子证据→有子证据→可投影→子证据变化→旧投影失效；STOP/TYPED_HOLE 终态不关闭；关闭后再投影被拒（含提交表和已有图证据两条路径）。非法迁移：首轮引用原因、未知原因、首轮/后续虚假反馈、候选冒充原因、预算越限、终止后提交、已关闭节点再提交、跨节点投影、跨角色复用 invocation。
- **补了什么**：`test_round_change_causes_and_independent_failure_are_gated`、`test_recursive_parent_waits_for_obligations_and_rejects_stale_local_results`、`test_budget_exhaustion_and_no_progress_stop_are_bounded`、`test_cross_node_projection_and_invocation_reuse_are_rejected`；既有 7/8/9/10 覆盖重开、并发、事务与预算回滚。
- **未覆盖与原因**：`L2Reasoner` 内不直接实现 L0 精确唤醒/在途调用中断，相关状态迁移由 `L0Recovery`/`RecursiveRuntime` 负责，本文件未重复测试；`gap_expired` 状态因设计未定义（L2-D08）只上报。

### 4.5 成对组合

- **查了什么**：高风险对：递归模式 × 父义务 AND/OR；`node_version` × Primitive 白名单；`close` × 动作种类 × 节点原子性 × 输出端口；前轮 verdict × 新 cause；预算上限 × 调用/Token/无进展；投影节点 × 提交节点/任务；`behavior` × 输出端口；checker 结果 × 关闭门禁。
- **补了什么**：上述组合均有专门子例或独立测试；`test_recursive_parent...` 对 OR 子证据新增后的旧投影失效、`test_primitive...` 对版本漂移、`test_independent_checker...` 对关闭×输出/原子性/部分检查、`test_cross_node...` 对节点/角色身份隔离、`test_budget...` 对预算×无进展。
- **无适用/已上报**：`behavior` 类型 × 模式（L2-D02）、`typed_hole` × 非递归模式（L2-D01）、`close` × 递归非原子父节点（L2-D03）设计未定义，未锁预期。

### 4.6 错误猜测

- **查了什么**：空串/纯空白；0/负/bool/float 数字；重复引用；非列表 allowlist；空 plan/空 checks/空 outputs；未知 kind/检查键/原因；禁用字段（嵌套与大小写/下划线归一化）；敏感 bearer 值；篡改工件；错节点/错任务/错版本投影；已关闭节点/已有图证据；跨角色复用 invocation；同 invocation 改载荷；并发重放；JSON 键序变化；无前置请求的 gap；无进展重复终态。
- **补了什么**：`test_noncallable_checker...`、`test_invalid_output_shapes...`、`test_sensitive_payloads_and_tampered_artifacts...`、`test_cross_node...`、`test_primitive...`、`test_budget...`、`test_round_change_causes...`；既有 2/3/4/6/7/8/9/10 继续覆盖隐藏字段、事件载荷、重开、并发、事务回滚。
- **无适用/未锁定**：并发多进程 vs 单进程 SQLite 锁的边界（当前仅线程并发，设计允许单 Worker 逻辑并发）；恶意超长输入/Unicode 归一化语义设计未定（L2-D15）。

### 4.7 属性与蜕变

- **查了什么**：重放一致性（同 invocation、同语义不同 JSON 键序 → 同回执且轮次/预算不增）；预算单调性（used 只增、remaining 不为负、越限不落轮）；`local_results` 随已验证子证据单调增加但旧投影必须失效；允许候选排序与去重；投影/输出/validator 工件摘要可复算；OR/AND 义务就绪的门槛性质；敏感/损坏工件不被消费。
- **补了什么**：新增测试覆盖键序不变重放（`test_noncallable...` 与 `test_cross_node...`）、预算/无进展边界（`test_budget...`）、`local_results` 陈旧拒绝（`test_recursive_parent...`）、候选排序与版本隔离（`test_primitive...`）、工件摘要篡改（`test_sensitive...`）。
- **未形成通用属性测试的原因**：现有仓库测试风格为定向 `unittest`，无 Hypothesis 依赖；对有限状态机用表驱动子例替代性质枚举；未改依赖。

### 4.8 权限/隔离反面、预算与中断、失败路径与部分成功

- **查了什么**：权限/隔离反面：隐藏字段/禁止字段/跨节点契约文本/未就绪依赖/越界 scope/未进 allowlist 的 Primitive/跨节点投影/跨角色 invocation；预算与中断：`test_round_admission_and_l2_artifacts_commit_together` 注入 `_put` 异常验证轮次/输出/预算回滚且投影保留，`test_node_round_budget_rejection...` 与新增预算测试验证拒绝不落输出/请求但保留事件；失败路径/部分成功：checker 部分检查拒绝关闭、FAIL 保留、STOP/TYPED_HOLE 诚实 UNKNOWN、无进展停止保留前轮。
- **补了什么**：新增 `test_sensitive...`（安全反面）、`test_budget...`（预算边界与无进展终态）、`test_independent_checker...`（部分检查/非原子/端口绑定）、`test_recursive_parent...`（父义务未就绪/子结果陈旧）、`test_cross_node...`（身份/隔离反面）。
- **未覆盖**：L2Reasoner 不负责授权工具/用户澄清/在途调用结算（由 L0/Runtime 负责，见第 9 节）。

## 5. 实现与设计不一致/高风险边界（只上报，不改源文件）

| 编号 | 位置（实现/设计） | 事实与证据 | 影响/建议 |
|---|---|---|---|
| L2-I01 | `data_factory/l2_reasoner.py::_validate_output`（L197–200）、`_admit`（L580–600）；`recursive_runtime.py::_check_behavior`（L649–672）；CI-08（`CORE_INVARIANTS.md` L18）、CA-06（`CORE_ACCEPTANCE.md` L33） | 递归模式 `behavior` 只要求是 `dict`，`L2Reasoner.submit` 不调用冻结 BIR/BCS 校验或 `_check_behavior`；直接构造 `L2Reasoner(..., recursive=True)` 并用合成 checker 返回 PASS，可将任意 dict 行为标记 `node_closed=true`/`business_status=PASS`。运行时入口会先校验，但 `L2Reasoner` 自身作为公开提交门禁时无保护。 | 违反“CI-08/CA-06 以冻结校验器检查行为语义”；建议在 L2 层拒绝未带可信语义校验证据的 dict 行为，或明确 `L2Reasoner` 只允许内部调用并强制 checker/validator 绑定。测试不应把该旁路锁为合法（本单未新增此路径的关闭测试）。 |
| L2-I02 | `data_factory/l2_reasoner.py::_admit`（L575–588）；SCHEMA L2（L99）；CORE02 L2（L36）；既有 `test_one_round_closure...` | 非递归模式 `close=True` 无全 PASS 直接 `L2Rejected`（“closure requires independent PASS evidence”）；递归模式先执行 `close = verdicts == {"PASS"} and (node.atomicity.is_atomic or bool(graph.children_of(node_id)))`，无 PASS 或非原子父节点时静默把 `close` 改为 `False` 并继续落轮；`state_ref` 使用降级后的 close（L610）。设计只说模型无 `close`、Runtime 使门禁通过后关闭，未定义两种模式及“拒绝 vs 静默”的选择。 | 会让调用方误以为已请求关闭却被静默降级；非原子父节点有子节点时允许 L2 关闭与 SCHEMA 的原子性门禁表述存在张力；需先定口径，再统一行为并补对应测试。 |
| L2-I03 | `data_factory/l2_reasoner.py::_feedback`（L383–385）；CA-04（`CORE_ACCEPTANCE.md` L31）、T6、CORE02 L2（L34/39） | 递归模式把 `visible["checks"]` 重建为仅 `{verdict, evidence_ref}`，丢掉 `observation`；非递归保留完整 `checks`。运行时 `check_local` 的证据引用通常是 Store 摘要，模型不可直接读取；CA-04/T6 要求“实际诊断回送 L2”/“前轮可独立验证的失败”被后轮引用。 | 递归 L2 可能只看到 FAIL 和不可读哈希，缺少修复所需诊断；应先明确 `observation` 是否可见、或要求持久化工件引用在模型侧可解析，并更新设计与测试。 |
| L2-I04 | `data_factory/l2_reasoner.py::_feedback`（L390–394）；CI-05（L15）、T8、`CORE04_FIX_20261231.md` F 项 | 递归模式下前轮有 gap request 且 `request["revision"] < graph.revision` 且 `kind=="feedback"` 时，直接给 `visible["gap_expired"]` 并允许新轮，不检查旧 L0 请求是否已 `ABANDONED`/结算，也不要求新的缺口响应；非递归同场景仍拒绝。 | 存在旧缺口未结算即绕过的风险，和“精确唤醒/过期拒绝”口径冲突；建议明确旧请求结算状态与 `gap_expired` 合法迁移，再由修复单补状态检查与测试。 |
| L2-I05 | `data_factory/l2_reasoner.py::_validate_output`（L222–229）、`_admit`（L628–635）；CORE02 L2（L33）；`role_schema.py::_L1_CHILD`（L38） | `_validate_output` 对 `parts` 仅做允许字段名处理，不校验其成员结构；`_admit` 生成 `proposal` 只关心 `contract_change` 是否存在；旧 `L2Reasoner` 路径不消费 `parts`。`parts` 的契约只在 `role_schema` 适配层校验。 | 直接调用 `L2Reasoner` 可把非法 `parts` 记录成 `PROPOSED`，下游可能才发现或丢弃；需明确 L2 层是否必须校验 `parts`、旧接口是否允许 `parts`，并统一错误归属。 |
| L2-I06 | `data_factory/l2_reasoner.py::_feedback`（L363–366）；CORE02 L1（L24）、L2（L28/39）、T6 | `self.recursive and prev["role"] == "L1"` 时只检查 `kind=="feedback"` 与 `graph.children_of(node)`，随后返回 `{"ref": ref, "reason": "local child results are ready"}`，不读取/核对 L1 轮次的提案、检查或工件内容。 | 与“根契约修订附绑定该版本的局部提案及独立检查”不一致，L2 续跑可能看不到真实 L1 修订诊断；需定义 L1→L2 的反馈载荷/绑定格式与验证责任。 |
| L2-I07 | `data_factory/l2_reasoner.py::closure_choices`（L647–651）；P0 §1（L23）“互斥候选为 OR”；`node_graph.py::with_evidence`（L377–381） | OR 义务有多个已验子节点时 `next(child for child in duty.children if evidence_for(child) is not None)` 取第一个，不校验是否只有一个替代被选中；NodeGraph 允许各替代独立写入证据。 | 可能把并非模型选择的 OR 替代作为闭合 choice；需定义 OR 恰好一个/多选时的排序与拒绝规则（L2-D18）。 |
| L2-I08 | `data_factory/l2_reasoner.py::_projection`（L462）、`_FORBIDDEN_FIELDS`（L80–86）、`_local_text`（L150–159）；SCHEMA L2（L65）、P0 §4.1（L99） | 无检查时 `goal.checks` 合成 `["l2_structure"]`，这不是节点契约中的检查引用；字段黑名单和 `len(item) >= 8` 的子串匹配均为实现常量；自然语言改写/未知泄漏未被验证。 | 投影可能出现伪检查名，泄漏检测边界不可从设计推导，且不能证明“无整题/隐藏答案”；需定义检查缺省语义和泄漏检测责任/规则，或明确只做结构化标记防御。 |
| L2-I09 | `data_factory/l2_reasoner.py::_claimed_gap_work`（L420–436）；P0 §2.2（L47）、CORE02 L0（L43）、SCHEMA L2（L85） | L2 gap 提交额外查 `node_queue_nodes` 与 `node_queue_work`，要求节点/工单均 `CLAIMED` 且 graph_revision/node_version 匹配；设计只规定缺口绑定 task/node/work item/revision，并未规定 L2Reasoner 自己强制队列表结构或必须在 `CLAIMED` 状态。 | 换用 `L0NodeQueue`（等待态）或不同调度器时，合法 gap 可能被该内部门禁拒绝；直接 L2 测试也必须先手工 `claim`。需明确该要求是通用 L2 前置条件还是仅旧 RD-05 调用约束。 |
| L2-I10 | `data_factory/l2_reasoner.py::project`（L498）、`submit`（L656）与事务内校验（L502–508、L660–671）；CA-01（`CORE_ACCEPTANCE.md` L28）、CA-08（L42） | 空白 task/node 在进入事务前抛出 `L2Rejected`，不落 `PROJECTION_REJECTED`/`SUBMISSION_REJECTED` 事件；同一 API 的其余非法参数（close/attempt/tokens/空白 ref）在事务内校验并落事件。 | CA-01“每项有入场、决策与验证事件”与 CA-08 拒绝可查的分母不一致；需区分信封级无效请求与已绑定 invocation 的拒绝并给出一致事件契约。 |

## 6. 设计书问题

### 6.1 矛盾与优先级未定

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议，不落盘） |
|---|---|---|---|---|---|
| L2-D01 | `SCHEMA_RESPONSIBILITY.md` L2（L69、L97）；`CORE02_ROLE_CONTRACT.md` L2（L30–37）；`CORE_INVARIANTS.md` CI-08（L18）；`CORE_ACCEPTANCE.md` CA-06（L33）；`role_schema.py::_L2_ACTIONS`；`l2_reasoner.py` L33/L230/L564–566 | 矛盾/不完整（动作表与角色实现不一致） | SCHEMA：“通过**六种**单键动作选择局部决策”（动作表只有 behavior/plan/bind/propose/ask/stop）；CORE02 动作表同样六种；CI-08 要求“保留 UNKNOWN、合法 Typed Hole”，CA-06 要求“可验证的 Typed Hole 或诚实未决”；`role_schema.L2_OUTPUT` 与 `l2_reasoner.OutputKind` 实际有第七种 `typed_hole`，且仅递归模式允许。 | 无法从设计书判断 `typed_hole` 是非法动作、仅递归动作还是通用动作；测试不能决定旧模式应拒绝还是接受，也无法确定 Typed Hole 的检查/状态字段。 | 在 SCHEMA 与 CORE02 的 L2 动作表补 `typed_hole` 行，写清适用模式、payload、检查器是否运行、`business_status`/`node_closed` 规则及旧模式拒绝理由。 |
| L2-D02 | `CORE02_ROLE_CONTRACT.md` L2（L35）；`SCHEMA_RESPONSIBILITY.md` L2（L71、L99）；`CORE_INVARIANTS.md` CI-08（L18）；`CORE_ACCEPTANCE.md` CA-06（L33）；`role_schema.py::_L2_ACTIONS`；`l2_reasoner.py` L197–200 | 矛盾（`behavior` 类型与语义） | CORE02：“`behavior: string` | 提交局部行为”；SCHEMA：“`payload.behavior` … 局部中间行为，可有不同有效表述或方案”“`bind` 和 `behavior` 可以表达可供验收的局部结果”；CI-08 要求 BIR/BCS 显式行为；`role_schema` 允许 `object` 或 `string`；`l2_reasoner` 旧模式强制字符串、递归模式允许 dict 且不验证。 | 无法判断字符串行为是否可关闭、dict 行为在旧模式/新模式的合法类型及校验归属；测试只能锁当前模式分支。 | 拆分“自由文本行为候选”和“已验证 BIR/BCS 行为包”两个字段/类型，或明确同一字段在各模式的合法类型、校验器和关闭规则。 |
| L2-D03 | `SCHEMA_RESPONSIBILITY.md` L2（L99）；`CORE02_ROLE_CONTRACT.md` L2（L36）；`CORE_INVARIANTS.md` CI-03（L13）；`l2_reasoner.py` L575–588 | 矛盾/优先级未定（关闭权与模式差异） | SCHEMA：“模型回包没有 `close`、`business_status` 或 PASS。Runtime 只在现行 `_admit` 的原子性、证据和绑定门禁全部通过后关闭”；CORE02：“`bind` … 关闭由独立检查及图门禁决定”；实现旧模式 `submit(close=True)` 在无 PASS 时拒绝，递归模式却静默把 `close` 降为 `False`，且允许有子节点的非原子父节点关闭。 | 测试无法从设计推导 `close=True` 在非 PASS/STOP/非原子父节点时应“拒绝”还是“降级”；旧/递归 API 语义冲突会掩盖调用错误。 | 明确 `close` 是否为内部请求标志、两模式一致的拒绝/降级规则、非原子但有已验证子节点的父节点是否可由 L2 关闭，以及关闭失败应记录哪种状态。 |
| L2-D18 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §1（L23）“互斥候选为 OR”；`l2_reasoner.py::closure_choices`（L647–651）；`node_graph.py::with_evidence`（L377–381） | 矛盾/歧义（OR 互斥与多证据） | P0：“互斥候选为 OR，不把所有候选都当成已完成子节点”；NodeGraph 只要求 OR 选择一个 child 的 choice，不阻止多个 OR 子节点各自写入证据；`closure_choices` 取第一个有证据的子节点，没有排他/冲突检验。 | 当多个 OR 替代均有证据时，闭合选谁、是否应拒绝、是否保留历史替代无定义；测试只能避免断言具体被选项。 | 规定 OR 子节点唯一有效/多个同时验证时的拒绝或优先级，并在闭合门禁检查“恰好一个已验替代”或明确保留多候选策略。 |

### 6.2 不完整与接口边界

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议，不落盘） |
|---|---|---|---|---|---|
| L2-D04 | `CORE02_ROLE_CONTRACT.md` L2（L28）；`SCHEMA_RESPONSIBILITY.md` L2（L65）；`role_schema.py::l2_input`（L207–214）；`l2_reasoner.py::_projection`（L444–479） | 不完整/歧义（`local_results` 与字段命名） | CORE02：“`role_schema.l2_input` 投影 `goal`…`applicable_obligations`、`boundary`、`dependencies`、`primitive_refs`、`feedback`，并按当前义务附已验收的 `local_results`。依赖和子结果使用工件引用。” SCHEMA 的 L2 可见字段列表只写 `applicable_obligations`，未写 `local_results`；`L2Reasoner.project` 实际返回 `ancestor_obligations`，由 `role_schema` 改名。 | 无法确定 `local_results` 的精确形状（obligation_id → 列表？只含 outputs 还是 checks？顺序/去重？空义务是否出现键）、旧投影/新 wire 的规范字段名；直接 L2 测试无法据此构造精确期望。 | 补 `local_results` 的 JSON 结构、仅已验子结果、顺序/版本绑定规则；统一投影与模型 wire 的字段名或明确适配映射表。 |
| L2-D05 | `CORE02_ROLE_CONTRACT.md` L2（L33）；`SCHEMA_RESPONSIBILITY.md` L2（L69–97）；`role_schema.py::_L1_CHILD`；`l2_reasoner.py` L223 | 不完整（`parts` 契约缺失与校验归属） | CORE02：“`propose: {goal, checks, scope?, contract_change?, parts?}` … 可用 `parts` 显式声明多个局部责任、检查和端口连线，成员记录复用上文的部件契约”；SCHEMA L2 字段表没有 `parts`，只描述 `goal/scope/checks/contract_change`；`L2Reasoner` 只允许 `parts` 字段存在但不检查内容，旧模式也不消费它。 | 测试无法决定非法 `parts` 应在 `role_schema`、`L2Reasoner` 还是 `L1Decomposer.apply_local` 被拒绝；当前可在 L2 记录任意 `parts` 为 PROPOSED。 | 在 SCHEMA L2 补 `parts` 行并引用 L1 部件契约；明确适配器与 `L2Reasoner.submit` 的校验职责、旧模式是否允许 `parts`、`parts` 与 `goal/checks` 的优先级。 |
| L2-D06 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（L49）；`SCHEMA_RESPONSIBILITY.md` L2（L97/99）；`CORE02_ROLE_CONTRACT.md` L2（L36–39）；`l2_reasoner.py` L573–600 | 不完整（业务状态判定表） | P0：“DONE 是工作结束而非业务 PASS；UNKNOWN 是缺证/未决，和 FAIL 及基础设施中断分别记录”；SCHEMA 只规定关闭门禁与 `stop` 不能关闭；CORE02 `bind` 关闭由独立检查/图门禁决定、`stop` 保留失败或缺证状态；设计没有定义 `(verdicts × kind × close × atomicity/children) → business_status` 的完整表（尤其 PASS 检查但 `close=False` 当前为 UNKNOWN）。 | 无法推导未关闭但检查 PASS、STOP 在 FAIL/UNKNOWN 后、递归非原子父节点等组合的 `business_status`；测试只能锁当前实现，可能把状态语义当成正确。 | 增加业务状态判定表：明确 round work_status、business_status、node_closed 在各动作/verdict/close 组合下的值，区分“检查通过”与“节点关闭”。 |
| L2-D07 | `SCHEMA_RESPONSIBILITY.md` L2（L65）；`CORE02_ROLE_CONTRACT.md` L2（L39）；`CORE_ACCEPTANCE.md` CA-06（L33）；`l2_reasoner.py` L242–256/569 | 不完整/假定知识（独立 checker 契约与证据校验） | CORE02 只说“独立检查失败或补足事实后，Runtime 走同一 L2 输入输出 Schema。适用检查失败、缺口事实、修订后的局部产物分别由持久工件提供”；CA-06 要求“用冻结校验器检查授权和语义…交付引用同一份经验证工件”；设计未定义 checker 返回对象的键集合、verdict 枚举（PASS/FAIL/UNKNOWN）、`evidence_ref` 是否非空即可、是否必须存在于 Store/可读、是否必须覆盖全部 `goal.checks`、失败时错误契约。实现只做形状/枚举校验，不读 `evidence_ref`。 | 无法写“伪造/不可读 evidence_ref 必须被 L2 拒绝”的设计测试；当前直接 L2Reasoner 可接受不存在的证据引用（运行时 wrapper 只对 PASS 读 Store）。 | 给 checker 返回 schema、裁决枚举、证据引用可解析/摘要校验责任方及部分覆盖规则；明确 L2Reasoner 是否只信任注入 checker。 |
| L2-D08 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（L45）；`CORE02_ROLE_CONTRACT.md` L2（L34/39）；`l2_reasoner.py` L348–418 | 不完整/歧义（反馈原因迁移矩阵） | P0：“再推理必须引用实际反馈、缺口、分解变化或独立失败，不能仅多采样”；CORE02 plan：“优先保留检查诊断，重复同一状态由轮次门禁终止”；实现额外有：`feedback` 在 PASS 时拒绝，但递归 local_plan 例外；`independent_failure` 必须含 FAIL；`gap` 必须前一请求+精确响应；`decomposition_change` 必须图/节点版本推进；递归 L1 续跑返回合成 reason；递归 `gap_expired` 在图推进后允许 feedback。设计没有完整 cause 表。 | 无法判断 PASS+local_plan 重复是否合法、`gap_expired` 是否可消费、L1 修订后应使用何种 cause/可见字段、`feedback` 与 `independent_failure` 的区分；测试无法覆盖未定义格。 | 定义前轮角色/verdict/请求/版本 × 新 `change_kind` 的表格及预期可见 `feedback`；明确过期缺口结算、L1 续跑的 cause 种类和“PASS 计划”是否有进展判据。 |
| L2-D09 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（L47）；`CORE02_ROLE_CONTRACT.md` L0（L43）；`SCHEMA_RESPONSIBILITY.md` L2（L85）；`l2_reasoner.py` L420–436 | 不完整（缺口队列前置条件） | P0：“同一节点提出缺口 request，绑定 task/node/work item/revision”；CORE02 L0：“Runtime 同时核对任务、节点、工单、图版本与节点版本”；SCHEMA 只写 `input_port` 可选、Runtime 校验并绑定身份；`L2Reasoner._claimed_gap_work` 额外要求 `node_queue_nodes`/`node_queue_work` 两张表存在，节点与工单均 `CLAIMED` 且版本匹配，否则拒绝。 | 测试无法从设计判断无队列表、`L0NodeQueue` 等待态、直接 L2 调用时 gap 是否应合法；需要手工 `claim` 才能写 gap 测试，且替换调度器可能被拒。 | 明确 gap 提交的前置条件（由谁 hold/claim、是否仅 legacy 路径）、无 `node_queue_*` 表时的行为，以及 L0 挂起后重新领取时的版本/状态要求。 |
| L2-D10 | `SCHEMA_RESPONSIBILITY.md` L2（L65）；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §4.1（L99）；`l2_reasoner.py` L80–86/150–159/462/473–488 | 不完整/歧义（投影清单、反馈变体与泄漏策略） | SCHEMA 列出可见 `goal/applicable_obligations/boundary/dependencies/primitive_refs/feedback`（Runtime 保留 `target`）；实现额外有 `ancestor_obligations`、`local_results`，`feedback` 有多种形状（`checks`、`prior_plan`、`gap_response`、`gap_expired`、`independent_failure`、`reason`），并存在 `goal.checks` 为空时合成 `["l2_structure"]`、8 字符子串泄漏阈值和固定 `_FORBIDDEN_FIELDS` 列表。 | 无法从设计写出精确投影 schema/反馈变体测试；无法判断合成 `l2_structure` 是否合法、哪些子串/字段算泄漏；测试可能把实现魔法值当设计。 | 给出各模式投影 JSON schema 与 `feedback` 各变体字段表；定义泄漏检测责任（L2 vs 适配器/validator）及阈值依据；禁止/说明合成检查名。 |
| L2-D11 | `CORE_ACCEPTANCE.md` CA-06（L33）；`SCHEMA_RESPONSIBILITY.md` L2（L93）；`l2_reasoner.py` L262–264/278–281/343–346 | 不完整/歧义（Primitive 白名单与版本） | CA-06：“合法 Primitive 候选及准入版本”；SCHEMA：“`primitive_refs` … 可选 `primitives` 选择使用哪个已投影候选；候选准入仍由 Runtime 管理”；docstring 写 `primitive_allowlist` 映射 `(task,node,node_version)` 且“已列候选只有请求时才可见”；设计没有定义 allowlist 输入格式、由谁持有、投影应暴露全部允许还是子集、重复/未知处理及节点版本变化时的失效规则。 | 无法推导白名单构造非法类、投影可见候选集合及版本漂移测试；实现“仅请求才可见”可能与 SCHEMA“已允许候选”读法不同。 | 定义 allowlist 的所有者/格式/校验、投影暴露策略（全部允许 vs 请求子集）、版本绑定与失效规则、以及 `primitives` 与实际使用的一致性要求。 |
| L2-D12 | `CORE_ACCEPTANCE.md` CA-08（L35/41–44）；`SCHEMA_RESPONSIBILITY.md` 跨角色（L138）；`l2_reasoner.py` L43–73/285–316 | 假定知识/不完整（L2 工件、摘要与事件 schema） | 跨角色只写旧 Store 使用 `L2Reasoner.read_artifact`；CA-08 要求逐实体关联、所有必要动作/事件/工件有唯一合法来源；设计未说明 `l2:<digest>` 引用格式、三张表 schema、摘要算法、事件名/字段（`PROJECTED`/`PROJECTION_REJECTED`/`SUBMISSION_REJECTED`）、保留期与拒绝事件绑定规则。 | 只能按实现假设写工件篡改/摘要测试；若独立实现按设计书重做，无法判断引用/事件是否符合 CA-08；测试只能测不变量。 | 在角色契约中补充 L2 工件信封、引用/摘要标准（或声明不透明）、事件最小字段与拒绝持久化规则。 |
| L2-D13 | `CORE_INVARIANTS.md` CI-08（L18）；`CORE_ACCEPTANCE.md` CA-06（L33）；`SCHEMA_RESPONSIBILITY.md` L2（L97）；`CORE02_ROLE_CONTRACT.md` L2（L37）；`l2_reasoner.py` L564–568 | 不完整（STOP/TYPED_HOLE 的检查与 validator 语义） | SCHEMA 只写 `stop` “不能关闭节点，独立校验与 Runtime 决定实际终态”；CORE02 只写 `stop` “保留已有失败证据或缺证状态”；CI-08/CA-06 要求保留合法 Typed Hole/UNKNOWN；实现中 `TYPED_HOLE` 跳过 checker、`checks={}`，`STOP` 仍调用 checker，二者都写 validator 工件；设计未规定这类动作是否必须运行 checker、validator checks 形状与业务状态。 | 无法推导 STOP/TYPED_HOLE 的 validator 期望、是否允许/要求 observation、业务状态；测试只能锁当前分支。 | 规定 stop/typed_hole 的检查器调用策略、validator 工件内容、状态映射（是否保留前轮 FAIL、UNKNOWN）及与运行时终态的交接。 |
| L2-D14 | `SCHEMA_RESPONSIBILITY.md` L2（L75、L99）；`CORE02_ROLE_CONTRACT.md` L2（L35）；`l2_reasoner.py` L581–588 | 不完整（behavior 与输出端口关闭） | SCHEMA 写 `bind` 用输出名选择结果归属并校验全覆盖，同时写“`bind` 和 `behavior` 可以表达可供验收的局部结果”；实现关闭门禁规定 `node.outputs and kind is not BINDING` 时拒绝 `behavior` 关闭。设计未说明有输出端口的节点能否以 `behavior` 直接关闭或必须再 `bind`。 | 无法从设计写出 behavior 关闭有输出节点的预期；现有测试只覆盖无输出 `behavior` 与有输出 `bind`。 | 明确 `behavior` 与 `bind` 的闭合条件：有声明的输出端口时 `behavior` 是否可关闭、是否产生输出绑定，或必须后续 `bind`。 |
| L2-D15 | 全篇；`l2_reasoner.py` L93–111/170–174/660–665；`role_schema.py` L14/53–60 | 假定知识/不完整（数值、长度与规范化） | 设计未给输出大小、plan 步数、`goal.checks` 数量、evidence_ref/observation 长度、`attempt`/`tokens_used` 上界、超时；实现使用非空/去重/正整数/非负整数约束及 canonical JSON 排序（摘要/指纹）与 8 字符泄漏阈值，但算法/限额未在角色契约声明。 | 无法推导超长/零/负/布尔值/Unicode/嵌套深度边界；测试只能采用仓库 canonical 惯例与实现当前 errno。 | 把限额（或明确“不设上限，仅非空/非负”）写入设计/配置 schema；注明 canonical JSON/摘要标准（或声明不透明）并解释/移除魔法阈值。 |
| L2-D16 | `CORE_ACCEPTANCE.md` CA-01（L28）、CA-08（L42）；`l2_reasoner.py` L498/502–508/656/660–671 | 不完整（无效信封与拒绝事件） | CA-01：“每项有入场、决策与验证事件”；CA-08：“已接受和被拒绝的提案均可查”；实现中空白 task/node 在事务前拒绝（无事件），其他非法参数在事务内记录 `SUBMISSION_REJECTED`，投影非法字段记录 `PROJECTION_REJECTED`；设计未区分“无法绑定身份的请求”与“可绑定 invocation 的拒绝”，也未规定拒绝事件保留原始载荷/摘要。 | 测试无法一致断言每个拒绝都有持久事件或哪些必须无事件；CA-08 对账分母和拒绝可查性有歧义。 | 定义请求信封校验顺序与事件落点，明确拒绝事件字段/是否保存脱敏提案摘要，补齐 CA-01/CA-08 的拒绝对账口径。 |
| L2-D17 | `CORE_INVARIANTS.md` CI-06（L16）；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（L45）；`node_rounds.py` L797；`l2_reasoner.py` L662–663 | 不完整/歧义（attempt 语义与默认） | CI-06：“候选、尝试、轮次、图修订分开”；P0 要求记录 `round/attempt`；实现 `attempt=None` 时由 NodeRounds 默认 `next_round`（`effective_attempt = attempt if attempt is not None else next_round`），设计未定义 attempt 是重试序号、候选尝试还是调用尝试，也未定义默认值和上限。 | 测试无法断言默认 attempt 或重试递增规则；只能测显式正整数和非法值。 | 定义 attempt 的语义、默认值、与 round/candidate 的关系和边界，并在输入 schema 中声明可选/默认规则。 |

### 6.3 歧义、假定知识与不可验证

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议，不落盘） |
|---|---|---|---|---|---|
| L2-D19 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1（L31/§4.1 L99）；`CORE_INVARIANTS.md` CI-05（L15）；`l2_reasoner.py` L80–86/150–159 | 不可验证（自然语言泄漏） | P0：“不把整个任务、全部兄弟任务或隐藏答案塞给一个 L2 调用”“不能把整题代码或最终方案隐藏在某个初始工件/候选请求内”；实现只能做禁用字段名归一化、已知跨节点契约/证据字符串或 ≥8 字符子串匹配，无法验证语义改写、同位语或编码隐藏。 | 无法写出有限成本、可判定“无隐藏答案/整题代码”的 L2 单测；现有测试只能放合成标记，不能签发 CA-05/CA-06 的隔离通过。 | 明确语义泄漏由独立审查/工具链/受控标记探针验收，L2 层只承诺结构化字段与已知引用防御；在设计中区分结构防泄漏与语义不可验证边界。 |

### 6.4 完整性清单（L2Reasoner 相关设计面）

判据：实现者读到这里是否被迫猜。`SPECIFIED` = 可直接实现/测试；`VAGUE` = 提了但不可执行；`MISSING` = 没提；`N/A` = 给理由。

| 设计面 | 状态 | 依据与被迫猜点 | 影响 |
|---|---|---|---|
| L2 单节点投影字段与回放 | PARTIAL（主字段 SPECIFIED，反馈变体/`local_results`/合成检查名未定，见 L2-D04/D10） | SCHEMA L2 L65、CORE02 L28；`ancestor_obligations` vs `applicable_obligations`、`local_results` 形状、`goal.checks` 缺省 | 可测既有字段与隐藏标记；无法从设计生成完整投影 schema |
| L2 动作与输出形状（含 stop/typed_hole/behavior） | PARTIAL/VAGUE（动作名称清楚，类型/模式/`parts`/关闭规则见 L2-D01/D02/D05/D14） | SCHEMA L2 L69–97、CORE02 L30–37；`behavior` string vs dict、typed_hole 缺表、`parts` 无行 | 可测既有动作形状与拒绝；无法判定模式分支和合法关闭组合 |
| 独立检查、证据与关闭门禁 | PARTIAL/VAGUE（门禁存在，checker schema/证据存在性/业务状态判定表见 L2-D06/D07） | CA-06、SCHEMA L99、CORE02 L39；checker 返回键/verdict/evidence 规则未写 | 可测形状/枚举/关闭拒绝；无法证明证据真实可读与完整状态映射 |
| 多轮反馈、原因与缺口恢复 | PARTIAL/VAGUE（原因集合出现，迁移矩阵与过期/L1 续跑规则见 L2-D08/D09） | P0 L45/47、CORE02 L28/39；`gap_expired`、PASS plan、L1→L2 原因未定义 | 可测 FAIL→反馈与精确响应；无法判断未定义组合 |
| Primitive 候选与版本 | PARTIAL/VAGUE（白名单实现存在，契约见 L2-D11） | CA-06、SCHEMA L93；白名单格式/可见性/版本失效未写 | 可测当前白名单正反例；不能从设计推导接口 |
| 工件、事件、四路对账 | VAGUE/假定知识（见 L2-D12/D16） | CA-08、SCHEMA L138；表 schema/摘要/事件字段/拒绝留存未写 | 只能测不变量（摘要匹配/不泄载荷）；无法签发 CA-08 |
| 权限、隔离、安全与泄漏 | PARTIAL（结构化隐藏/scope/allowlist 可测；语义泄漏不可验证，见 L2-D10/D19） | CI-05/13、CA-05；P0 L46/99；标记探针只能证明当前载荷无标记 | 可测结构化越权；不能证明自然语言无隐藏答案 |
| 预算、无进展、终止与恢复 | PARTIAL（NodeRounds 行为可测；L2 状态/关闭映射见 L2-D06/D15） | CI-09/10、T7、P0 L50；预算/无进展数字与业务状态映射未完全写入设计 | 可测边界与拒绝；无法从设计确定所有终态映射 |
| CA-01..10 / T1–T8 独立验收 | N/A（本文件） | CORE_ACCEPTANCE 要求独立审查者、真实教师/隔离探针、根级 oracle 与完整证据链；本单是零真实调用、单文件离线测试 | 本报告只提供开发测试证据，不签发核心验收 |

## 7. 变异自检

方法：审查前复制 `data_factory/l2_reasoner.py` 到 `/tmp/l2_reasoner.audit_backup.py`；逐处替换一个核心判断，运行对应定向测试，随后无条件恢复原始字节并比对 SHA-256。全部变异仅临时存在，不落盘。

| 编号 | 手工变异（原片段 → 变异后） | 对应测试 | 结果 | 恢复 |
|---|---|---|---|---|
| M1 | `_validate_output` 目标比较：`if canonical(output["target"]) != canonical(visible["target"]):` → `if False and ...:` | `test_local_output_scope_ports_and_ready_dependencies_are_enforced` | CAUGHT（rc=1，`FAILED (failures=14)`；跨任务/节点/契约/过期目标不再被拒） | 恢复后 byte 相等 |
| M2 | `_feedback` 首轮因果门禁：`if kind is not None or ref is not None:` → `if False and (...)` | `test_round_change_causes_and_independent_failure_are_gated` | CAUGHT（rc=1，`FAILED (failures=1)`；首轮伪造 feedback 被放行） | 恢复后 byte 相等 |
| M3 | `_admit` 关闭检查：`if verdicts != {"PASS"}:` → `if False and ...:` | `test_one_round_closure_requires_all_independent_checks_without_publishing_graph_pass` | CAUGHT（rc=1，`FAILED (failures=1)`；FAIL 也可关闭） | 恢复后 byte 相等 |
| M4 | 递归陈旧子结果：`if duty.children and current != visible["local_results"][duty.obligation_id]:` → `if False and ...:` | `test_recursive_parent_waits_for_obligations_and_rejects_stale_local_results` | CAUGHT（rc=1，`FAILED (failures=1)`；OR 新证据后旧投影被错误接纳） | 恢复后 byte 相等 |
| M5 | Primitive 白名单：`if not set(primitive_refs) <= set(allowed):` → `if False and ...:` | `test_primitive_allowlist_is_node_and_version_bound` | CAUGHT（rc=1，`FAILED (failures=4)`；未授权/错版候选被放行） | 恢复后 byte 相等 |

恢复结果：`source.read_bytes() == backup.read_bytes()` 为 `True`；恢复前后 SHA-256 均为 `79065951eae028150221724089e56226caaa84fb5b926189fab17169fb3f6da0`，5/5 变异均被抓，未发现等价变异。

## 8. 双模结果与改动清单

### 8.1 测试运行结果

| 模式 | 命令（仓库根目录 `.venv-df`） | 结果 |
|---|---|---|
| 审查前基线常模 | `.venv-df/bin/python -B -m unittest -v tests.test_l2_reasoner` | `Ran 12 tests in 43.786s`，`OK` |
| 最终常模（定向） | `.venv-df/bin/python -B -m unittest -v tests.test_l2_reasoner` | `Ran 22 tests in 87.210s`，`OK`，skipped=0 |
| 最终 `-O`（定向） | `.venv-df/bin/python -B -O -m unittest -v tests.test_l2_reasoner` | `Ran 22 tests in 86.653s`，`OK`，skipped=0 |

全部为离线临时 `Store`、合成图/输出及确定性本地 checker；无网络、无真实教师调用、未触碰 `configs/.env`、未提交/暂存。全仓全量套件、D1/D2 与冻结审计未在本单重新运行（本单只改测试文件与审查报告，且工单要求定向常模/-O 双模；生产代码未改）。

### 8.2 测试文件改动清单（无瞒报）

- **删除**：无整项测试。
- **新增 10 项**：`test_noncallable_checker_and_submit_argument_boundaries_reject_before_round`、`test_independent_checker_results_and_closure_gates_are_enforced`、`test_round_change_causes_and_independent_failure_are_gated`、`test_primitive_allowlist_is_node_and_version_bound`、`test_stop_and_typed_hole_are_nonclosing_outcomes`、`test_recursive_parent_waits_for_obligations_and_rejects_stale_local_results`、`test_budget_exhaustion_and_no_progress_stop_are_bounded`、`test_cross_node_projection_and_invocation_reuse_are_rejected`、`test_sensitive_payloads_and_tampered_artifacts_are_rejected_without_rounds`、`test_invalid_output_shapes_reject_with_durable_events`。
- **既有测试修改/强化**：0 项；既有 12 项断言保持原样。
- **辅助/导入**：新增 `import json`、`from data_factory.node_rounds import RoundStopped`，以及测试类内 `passing_checker`/`pipeline` 夹具；未改变生产接口或依赖。
- **跳过/放宽 Validator/证据/权限/准入断言**：无。未删除或放宽独立检查、证据、权限、预算、脱敏或正式准入相关断言。

### 8.3 对 BIR/BCS 机制的改动

**无。** 未改动 `behavior_proto/`、`schemas/`、冻结 BIR v0.2/BCS v0.1/Primitive v0.2、`data_factory/scorer.py`、校验器、认证、证据等级、coverage 口径或正式数据准入。新增测试只检查 `L2Reasoner` 对局部输出、独立检查、轮次、Primitive 白名单、工件摘要与预算的边界行为，不批准任何 Primitive，不改变 BIR/BCS 的验证或导出路径。

### 8.4 红线自查

- 未执行 `git add` / `git commit` / `git push`；未改被测源文件（审查前后 SHA-256 一致）；未改其他测试文件或设计书。
- 生产代码未新增 `flatten` / `chain` / `from_iterable` 等试点名（本单未改生产代码）。
- 未泄露独立 Oracle、未触碰 H1–H20 保留集、未启用付费 API、未打印密钥或 `.env`、未发真实教师调用。

## 9. 未验证范围与后续建议

- **后续另开单处理**：第 5 节 10 项实现/设计差异（递归 dict behavior 语义校验、递归 close 静默降级、递归反馈丢 observation、`gap_expired` 绕过、`parts` 未校验、L1 续跑合成反馈、OR tie-break、合成检查名/泄漏阈值、gap 队列 CLAIMED 前置、信封级拒绝无事件）均需先由维护者确认设计口径，再单独修复；本单未实施修复、未修改源文件。
- **未验证**：真实教师响应与 L2 模型自主决策（CA-03/T3/T4）、真实 BIR/BCS 冻结校验与语义工件（CA-06 仅通过既有 `test_recursive_runtime.py` 只读覆盖，不在本单签发）、完整 L0/L1/L2/L3 组合链、CA-02 形状/语义统计、D1/D2、全仓常模/-O 与冻结审计、跨进程并发/中断恢复和正式训练准入。离线合成测试只证明当前 `L2Reasoner` 结构/检查/轮次/预算/拒绝路径的开发证据，不等同于核心验收通过。
- **建议下一步**：先确认 L2-D01/D02/D03/D06/D08/D10/D14/D18 的设计口径，再修复第 5 节实现差异；修复后补相应失败路径与模式一致性测试，并回归本文件 22 项及全仓双模。
