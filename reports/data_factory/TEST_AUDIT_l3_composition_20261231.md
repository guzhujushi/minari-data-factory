# TEST-AUDIT-06 · `l3_composition.py` 逐文件测试审查

2026-12-31 · 执行模型 DeepSeek（ds） · 零真实教师调用

- 源文件：`data_factory/l3_composition.py`
- 测试文件：`tests/test_l3_composition.py`（本单只改此测试文件与本报告）
- 设计真源：`docs/research/CORE_INVARIANTS.md`（CI-01..14）、`docs/research/CORE_ACCEPTANCE.md`（CA-01..10、T1–T8）、`docs/research/SCHEMA_RESPONSIBILITY.md` L3 段落（L101–112）与跨角色策略（L138–141）、`docs/research/CORE02_ROLE_CONTRACT.md` L2/L3/L0 与跨角色规则（L26–45）、`docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §1、§2.1（L32–33）、§2.2（L45–52）。
- 历史背景（非设计真源）：`reports/data_factory/RD06_L3_COMPOSITION_20261229.md`、`reports/data_factory/RDFIX_G3_20261229.md`、`reports/data_factory/RDFIX_G4_20261229.md`、`reports/data_factory/CORE02_BUILD_20261230.md`、`reports/data_factory/CORE04_FIX_20261231.md`。
- 边界：只改 `tests/test_l3_composition.py` 与本报告；未改被测源文件、其他测试文件、设计书、冻结 BIR/BCS/Primitive、Validator、评分/coverage 口径或验收标准；未执行 `git add` / `commit` / `push`；未启用付费 API、未发真实教师调用；临时备份与变异均在 `/tmp`，未落盘到仓库。
- 基线说明：`data_factory/l3_composition.py` 在本次审查前已有 CORE-02a 的未提交改动（`cancel_implementation`、`_claim_in_tx`、`read_l2_failure` 的公开观察过滤等），本单按当前工作树只读审查；主分支提交与本单动作无关。

## 结论

1. **测试集改动**：删除整项测试 **0** 项；新增独立测试方法 **8** 项；强化既有测试 **1** 项（仅在 `test_composition_overall_verification_obligations_and_root_pass_boundaries` 增加 4 条原始义务闭合断言）；跳过 **0** 项、放宽断言 **0** 项。测试数量由 **8 项增至 16 项**。辅助函数 `composite`/`_stack`/`_claim` 仅增加可选参数（默认值保持旧调用等价），未改变既有测试语义。
2. **定向双模**：常模 `.venv-df/bin/python -B -m unittest tests.test_l3_composition` → `Ran 16 tests in 76.859s`, `OK`；`-O` 模 `.venv-df/bin/python -B -O -m unittest tests.test_l3_composition` → `Ran 16 tests in 81.095s`, `OK`。全部临时 SQLite + 合成工件/离线构造，零真实教师调用。
3. **冗余核对**：逐条检查既有 8 项及跨文件重叠后，没有发现“断言完全等价且删后不丢设计语义”的整项测试，故不删除。保留候选与跨文件重叠（只上报、不删除其他测试文件）见第 2 节。
4. **补缺口**：围绕 L3 领取/重领/取消生命周期、并发重放与跨任务 invocation 隔离、提交中断恢复与预算耗尽、参数边界与授权等价类、失败反馈脱敏与陈旧绑定拒绝、组合冲突类与读写 scope 接线、存储层禁训/禁生产约束，新增 8 项测试（第 3 节）。
5. **发现 11 项实现与设计不一致/高风险边界（只上报，不改源文件；其中 4 项已用临时脚本复现，见第 4 节）**：
   - 已 finalized 的 claim 重放忽略 `behavior_verified` 变化（传入 `False` 仍返回原 CLAIMED）。
   - 已 finalized 的 submit 重放忽略 `tokens_used` 变化（不同 token 用量仍静默返回原 DONE）。
   - 节点在 claim 后被独立证据验证为 VERIFIED 后，L3 仍可提交并写 DONE/PASS（未重新检查 `evidence_for`）。
   - 组合的原始义务失败回流在存在 global check refs 时，`flow_evidence` 取 global check refs 而非未满足的原始义务引用（要求 `requirement→L1` 却携带全局验证引用）。
   - 另有 7 项：NodeRounds 提交在 L3 事务之外的竞态/部分提交窗口、若干非法输入走裸 `ValueError` 不落拒绝事件、claim 阶段后两条当前不可达守卫、`extra_inputs` 仅参与摘要不参与结果、`l3_comp_events` 无追加防改触发器、相同重复 artifact 静默去重、取消记录 `FAILED` 但无 `local_verification`/flowback 的语义歧义。
6. **设计书问题**：共登记 **22** 条（L3-D01..L3-D22，含矛盾/优先级、不完整、歧义、假定知识、不可验证），另附 L3 设计面完整性清单；均只给建议，不落盘改设计书。核心问题集中在：组合输入形状/状态判定表/原始义务与整体验证契约缺失；L3 重试 cause/取消/预算契约缺失；失败反馈脱敏只有原则无格式；组合是否接受 L3 DONE 未验证终态存在歧义。
7. **变异自检**：5 处临时手工变异全部被测试集抓住（5/5）；每次从 `/tmp` 备份恢复后源文件字节一致、SHA-256 与审查前一致（`16b8d8371ecfc53adc44336eff60f11115ef81aca09d138a5ac7b06affa99481`）。

## 1. 审查基线与覆盖映射

### 1.1 文件与哈希

| 文件 | 审查前 | 审查后 | 说明 |
|---|---|---|---|
| `data_factory/l3_composition.py` | `16b8d8371ecfc53adc44336eff60f11115ef81aca09d138a5ac7b06affa99481` | `16b8d8371ecfc53adc44336eff60f11115ef81aca09d138a5ac7b06affa99481` | 未修改生产文件；按当前工作树（含 CORE-02a 未提交改动）只读审查 |
| `tests/test_l3_composition.py` | `65176fb800827ef9d2d5d647d912d90d032d169b1a3c5b3d5c9bf4e7d059ee96` | `d0813f50df482a1fcea4c6c11fc683e739209aac08a1d2e18bbedb42602cdde3` | 8 项增至 16 项；删除 0、新增 8、强化既有 1 |
| `reports/data_factory/TEST_AUDIT_l3_composition_20261231.md` | 不存在 | 本报告 | 仅审查报告 |

### 1.2 设计条款与测试覆盖总览

| 设计面 | 设计条款（真源原文要点） | 既有/新增覆盖入口 |
|---|---|---|
| L3 领取资格与授权边界 | P0 §2.1（L32）“只领取具有足够契约、可信依赖和授权的已验证局部行为”；CI-12“有界 L3 实现/FIM 或确定性 lowering 按已验证行为和授权执行”；CA-05 权限拒绝/越权为 0 | `test_l3_claim_rejects_unverified_unready_parent_and_authorization_gaps`；新增 `test_l3_input_boundaries_authorization_and_role_eligibility` |
| L3 提交、局部验收与独立轮次 | CI-06“候选、尝试、轮次、图修订分开”；SCHEMA L3（L112）“`writes` 来自实际补丁/授权范围核对，`patch_refs` 和 `artifact_refs` 来自 Runtime 保存的产物……`tokens_used`、`candidate_id`、`change_kind`、`change_ref`、`feedback_ref` 由运行计量与前轮记录绑定”；P0 §2.2（L45–49） | `test_l3_implementation_acceptance_records_region_evidence_and_l3_round`；新增 `test_l3_submit_atomic_recovery_and_budget_exhaustion`、`test_submit_and_composition_argument_equivalence_classes` |
| L3 失败回流与再推理 | CI-06；CA-04；P0 §2.1（L32）“局部验证失败带真实证据回 L2；若是需求或上下文缺口则回 L1/L0”；P0 §2.2（L45）“再推理必须引用实际反馈……不能仅多采样” | `test_l3_local_failure_routes_behavior_requirement_context_with_evidence`；新增 `test_failed_claim_reclaim_boundary_and_cancel_semantics` |
| L3 重领、取消、幂等与并发 | CI-09“精确失效、恢复、过期拒绝和重放去重”；CA-05“重复提交……允许数均为 0”；T8“回放幂等且无重复导出”；CORE02_BUILD（实现报告）`cancel_implementation` | 既有 `test_sqlite_reopen_restores_l3_records_and_invocations_are_idempotent`；新增 `test_failed_claim_reclaim_boundary_and_cancel_semantics`、`test_claim_concurrent_replay_and_cross_task_invocation_conflict` |
| 预算、耗尽与无进展 | CI-10“条件计算根据节点状态、风险、证据和预算追加计算或终止……预算不足时把 UNKNOWN 降格为 PASS”为禁止项；CA-05 越限为 0；T7 节点共享累计预算、保留穷尽原因、拒绝越限 | 既有 `test_l3_implementation_acceptance...`（一调用预算）；新增 `test_failed_claim_reclaim_boundary_and_cancel_semantics`（claim 预算边界）、`test_l3_submit_atomic_recovery_and_budget_exhaustion`（零预算/中断恢复） |
| 失败反馈可见性与隔离 | CI-05“局部投影仅给当前责任节点……隐藏参考或独立 oracle……不进入模型”；CI-13“安全、来源、授权和准入全程继承……不把独立用例泄给模型”；CA-05 脱敏/隔离；CORE04 F06 | 既有 `test_node_acceptance.py::test_local_l3_failure_probe_and_separate_composition_verification`（只读交叉覆盖）；新增 `test_read_l2_failure_projection_redacts_private_oracle_and_rejects_stale_bindings` |
| 显式确定性组合与冲突定位 | CI-12“端口、版本、读写冲突经显式组合与根级验收……保留部分/UNKNOWN”；P0 §2.1（L33）“显式组合工单按端口、依赖、版本、读写范围拼装……失败定位责任节点并回流；根任务未闭合时报告部分结果或 UNKNOWN”；CA-06 故意错接/冲突/缺证被拦截 | `test_composition_wires_ports_dependencies_and_scopes_and_rejects_rewrite`、`test_composition_conflicts_identify_responsible_nodes`、`test_composition_binds_verified_artifacts_to_their_individual_ports`；新增 `test_composition_conflict_classes_and_scope_wiring` |
| 整体验证、原始义务与根 PASS 边界 | P0 §2.1（L33）“组合后执行整体验证和原始义务核对”；P0 §2.2（L48–49）“不以根业务 PASS 追认每个局部输出”；CA-06 区分局部/根验收 | `test_composition_overall_verification_obligations_and_root_pass_boundaries`（强化 4 条原始义务闭合断言） |
| 持久化、重开与禁训/禁生产 | P0 §2.2（L50）“持久化工件和事件；恢复、重复消息幂等”；P0 §2.2（L52）“节点 PASS 不自动获得训练资格”；CI-07/CI-12/CI-13；CA-07 | `test_sqlite_reopen_restores_l3_records_and_invocations_are_idempotent`；新增 `test_storage_constraints_keep_training_and_production_closed` |
| L3 实际 FIM/lowering 执行与 BIR/BCS 语义校验 | CI-08/CA-06“用冻结校验器检查授权和语义”；P0 §2.1（L32）“生成指定区域的实现/补丁，或由确定性 Provider/lowering 执行” | 本文件测试只覆盖合成结构化记录与组合，不覆盖真实 FIM/lowering 调用或 BIR/BCS 解析（见第 5 节 L3-D16/L3-D21；无真实教师调用） |

只读核对的其他测试文件：`tests/test_node_acceptance.py`（`test_local_l3_failure_probe_and_separate_composition_verification`、`test_l3_failure_feedback_rejects_wrong_node_and_stale_node_version`、`test_restart_replay_budget_failure_and_local_io`：经由真实场景覆盖 L3 失败回流、组合、重启与工件校验）、`tests/test_recursive_runtime.py`（`test_t6_l3_failure_flows_back_and_retries_same_node`、`test_l3_stop_authorization_and_artifact_conservation`：覆盖运行时调用 `L3Composition` 的失败脱敏、停止/无授权/错误输出/证据不完整）。本单未修改这些文件，也不把其测试搬到本文件重复实现。

## 2. 删除清单与冗余证明

### 2.1 删除项（0 项）

| 删除项 | 理由 |
|---|---|
| 无 | 既有 8 项各对应不同设计等价类或不同状态/恢复路径；未发现删后行为仍有等价覆盖且不降低设计语义的整项测试 |

### 2.2 核对后保留的疑似重复候选

| 候选 | 为何不删 |
|---|---|
| `test_l3_claim_rejects_unverified_unready_parent_and_authorization_gaps` vs `test_l3_input_boundaries_authorization_and_role_eligibility` | 前者覆盖核心领取资格与提交越界（未验证、无证据、依赖未就绪、父节点、授权写缺口、契约字段修改、整题重写、领取后契约变更）；后者新增读取授权缺口、`expected_graph_revision`、已验证/非原子节点、参数类型/重复引用/排序等价类。两组失败条件和测试桩不同，不能互替。 |
| `test_l3_implementation_acceptance_records_region_evidence_and_l3_round` vs `test_submit_and_composition_argument_equivalence_classes` | 前者验证成功路径的字段守恒、不伪造业务 PASS、L3 轮次与调用幂等；后者验证非法输入等价类（嵌套禁改字段、空写集、空检查、布尔/负数 token、PASS 携带失败字段）与 artifact-only 合法等价路径。断言目标不同。 |
| `test_composition_conflicts_identify_responsible_nodes` vs `test_composition_conflict_classes_and_scope_wiring` | 前者覆盖缺失输入、端口版本、产物图版本、请求图版本、叶写-写 scope 重叠；后者覆盖未知节点/端口、重复冲突 artifact、整体验证未知责任节点、产物越出节点区域、缺失叶输出、未接线写-读重叠与依赖接线后允许重叠。不重复。 |
| `test_composition_binds_verified_artifacts_to_their_individual_ports` vs 组合冲突测试 | 前者专门防止同一节点不同端口共享引用被替换（RDFIX G4 回归）并验证旧记录重放拒绝；后者验证其他冲突类别与 scope 接线。防的回归不同。 |
| `test_sqlite_reopen_restores_l3_records_and_invocations_are_idempotent` vs 新增 `test_l3_submit_atomic_recovery_and_budget_exhaustion` / `test_claim_concurrent_replay_and_cross_task_invocation_conflict` | 前者是跨 Store 重开、既有表不变、触发器；后两者是提交中断后的轮次/事务重结算、并发同 invocation、跨任务 invocation 隔离。三个恢复维度不同。 |
| 既有失败回流测试 vs `test_failed_claim_reclaim_boundary_and_cancel_semantics` | 前者覆盖三类 failure_class 路由与证据绑定；后者覆盖失败后重领、第 2 轮 cause 门禁、claim 预算恰耗尽、取消不伪造证据与终态冲突。无等价断言。 |

### 2.3 断言放宽/跳过/既有测试修改记录（无瞒报）

- 未跳过测试；未删除或放宽任何 Validator、独立检查、证据、权限、准入、预算或敏感性断言。
- 既有 8 项的断言未删除、未放宽；仅对 `test_composition_overall_verification_obligations_and_root_pass_boundaries` 增加 4 条 `original_obligations` 闭合断言（见 3.2）。
- 辅助函数改动：`composite` 增加可选 `reads=("source",)`；`_stack` 增加可选 `max_claims=3, budget=None`；`_claim` 增加可选 `reads=("source",)`。所有默认值与旧调用一致。
- 新增测试的预期均由设计书条款（见第 3 节）和既有设计语义推导；第 4 节列出与实现不一致但未写入测试的发现，避免把 bug 锁成绿灯。

### 2.4 其他测试文件中的重叠（只读上报，不删除）

| 文件/测试 | 与本文件重叠 | 处理 |
|---|---|---|
| `tests/test_node_acceptance.py::test_local_l3_failure_probe_and_separate_composition_verification` | 覆盖 L3 失败回流、L2 二次推理、工件校验、组合根 PASS 与替换端口拒绝 | 只读上报；本文件保留单元级覆盖，新增测试只补直接门禁（脱敏、陈旧绑定、组合冲突等价类），不复制场景级全链。 |
| `tests/test_node_acceptance.py::test_l3_failure_feedback_rejects_wrong_node_and_stale_node_version` | 覆盖 L2 侧经 `read_l2_failure` 对错误节点/旧版本的拒绝 | 只读上报；本文件新增测试直接测 `read_l2_failure` 的 render/redaction/stale/ref 绑定，属于更低层入口，不重复 L2 投影。 |
| `tests/test_node_acceptance.py::test_restart_replay_budget_failure_and_local_io` | 覆盖重启、重放、预算与 L3 集成 | 只读上报；本文件 `test_sqlite_reopen...` 与其断言角度不同（表/触发器/幂等字段），不删除。 |
| `tests/test_recursive_runtime.py::test_t6_l3_failure_flows_back_and_retries_same_node` | 经 `RecursiveRuntime` 覆盖 L3 失败后修复与反馈脱敏 | 只读上报；本文件直接测试 `L3Composition`/`read_l2_failure` 的边界，不重复端到端教师脚本。 |
| `tests/test_recursive_runtime.py::test_l3_stop_authorization_and_artifact_conservation` | 覆盖运行时取消/拒绝 L3、无授权、错误输出与证据不完整 | 只读上报；本文件新增取消/claim 边界/存储约束，不复制运行时调度。 |

## 3. 新增与强化测试清单

### 3.1 新增测试（8 项）

| 测试方法（`L3CompositionTests`） | 对应设计条款（原文要点） | 覆盖内容与防的回归 |
|---|---|---|
| `test_failed_claim_reclaim_boundary_and_cancel_semantics` | CI-06“候选、尝试、轮次、图修订分开……有界停止”；CI-10/T7 预算与耗尽原因；CI-12 保留部分/UNKNOWN；CA-01/CA-04/CA-05/CA-08；P0 §2.1（L32）“局部验证失败带真实证据回 L2”；P0 §2.2（L45/50）再推理引用实际反馈、持久化恢复 | 失败 work 保留；同节点新 invocation 重领成功；第 2 轮 L3 无 `change_kind` 等 cause 被 `RoundCauseRejected` 拒绝且工作仍 CLAIMED/无新轮；带前轮失败证据的 `independent_failure` 可完成第 2 轮并保留两条 L3 历史；`max_claims=2` 恰在第二次领取后耗尽并落 `L3_REJECTED`、detail 带 `claim_count/max_claims`；取消仅允许 CLAIMED、置 FAILED 且 `local_verification/flowback_id` 为空、无轮次/回流、落 `L3_CANCELLED`；取消后 submit 拒绝为终态冲突、重复取消/取消已完成/不存在均 ValueError；取消释放 active claim 槽。防无限重试、无 cause 多轮、取消伪造证据、预算 off-by-one。 |
| `test_claim_concurrent_replay_and_cross_task_invocation_conflict` | CI-09“精确失效、恢复、过期拒绝和重放去重”；CA-05“重复提交……允许数均为 0”；T8“持久化身份……回放幂等” | 两线程同 invocation 同 payload 仅产生 1 条 work、1 条 `L3_CLAIMED`，结果相同；同节点 active 时不同 invocation 被 `already has claimed` 拒绝；相同 invocation 换 task_id 被 `L3InvocationConflict` 拒绝且目标任务无 work、落 `INVOCATION_CONFLICT`。防并发双领、跨任务串单、identity spoofing。 |
| `test_l3_submit_atomic_recovery_and_budget_exhaustion` | CI-09“恢复……重放去重”；CI-10“预算不足时把 UNKNOWN 降格为 PASS”为禁止项；CA-01/CA-05；T7“保留穷尽原因，拒绝越限调用”；T8 中断恢复 | 用 patch 让 L3 在 NodeRounds 轮次提交后、自身事务提交前崩溃：work 保持 CLAIMED、无 `round_work_item_id`/无 flowback、恰有 1 条已提交轮次与 1 次预算；重试成功且复用同轮次、预算仍为 1；零预算任务首次 submit 抛 `RoundBudgetExceeded`，work 保持 CLAIMED、无轮次/回流/图证据、任务预算为 `STOPPED_BUDGET`。防部分提交重复计费/重复轮次、预算耗尽降格 PASS。 |
| `test_l3_input_boundaries_authorization_and_role_eligibility` | CI-12“按已验证行为和授权执行”；CA-05“权限拒绝……越权……为 0”；T1“已有合法行为的修补可直入 L3”；T8 身份/版本 | 构造器 `run_id`/`max_claims`（0/-1/True/2.0）与 queue/rounds `run_id` 不匹配拒绝；`L3Authorization` 空 authority、字符串 reads、重复/空白 refs 拒绝，reads/writes 排序；授权读取缺口单独拒绝；worker/task/node/invocation/behavior_ref 空白、非 bool `behavior_verified`、重复证据 refs、非正整数 `expected_graph_revision` 拒绝；`expected_graph_revision=2` 拒绝而 =1 接受；授权超集可领取并记录排序；已验证节点、非原子节点拒绝。防授权只查写不查读、bool 当 int、版本漂移与已验节点被重做。 |
| `test_submit_and_composition_argument_equivalence_classes` | CI-12“不以修改契约迁就代码”“组合……不重写已验证结果”；CA-06“故意错接、冲突和缺证候选被拦截”；CA-05 非法输入/越界为 0；CI-09 身份与重放 | submit：非 mapping、空白 work id/change_kind、嵌套 `contract`/`final_code`、空 writes、重复 writes、缺 patch+artifact、空 local_checks、非 bool `local_passed`、负/布尔 token、空白 candidate/reason、PASS 携带 failure_class 全部拒绝且工作仍 CLAIMED/无轮次；artifact-only + `tokens_used=0` 合法接受并映射为 L3 轮次单一输出；composition：空/非法 task/invocation、artifacts 非集合/缺字段/未知字段/端口版本 0 与 bool/reads 字符串与重复、graph_revision 0 与 bool、global_verification 非 mapping/非 bool passed/空 check_refs/未知字段、original_obligations 字符串/空 identity/未知字段、extra_inputs 非 mapping 均在落单前拒绝且无组合记录。防非法输入绕过门禁、PASS 携带失败证据、契约/整题改写夹带。 |
| `test_read_l2_failure_projection_redacts_private_oracle_and_rejects_stale_bindings` | CI-05“无无关兄弟答案、未来信息、私有 Oracle 或教师隐藏参考”；CI-13“安全、来源、授权和准入全程继承……把独立用例泄给模型”为禁止项；CA-05/CA-06/CA-08；T6 实际诊断回送；CORE04 F06 脱敏修复 | 构造含 `observed/expected/sealed_oracle/nested.oracle_value` 的 Store 工件；`read_l2_failure` 只返回 `{"observed": ...}` 且输出不含秘密；`opaque_ref=True` 返回 `l3-feedback:` 句柄且不等于原 ref；`public_failure_observation` 对非 dict/非标量/与 expected 相等或含 sealed 子串的观察值返回 `{}`，`contains_private_failure_value` 对类型严格性验证；错误 ref、篡改轮次 `state_ref`、图版本/节点版本陈旧、whole-task 字段工件、缺失 Store 工件、缺 RD-06 表均拒绝。防 oracle/expected 泄露、陈旧/串轮失败消费、缺表 fail-open。 |
| `test_composition_conflict_classes_and_scope_wiring` | CI-12“端口、版本、读写冲突经显式组合与根级验收”；CI-14 未受影响合法工件复用；CA-06“故意错接、冲突和缺证候选被拦截”；CA-05；T2“聚合读取实际工件，至少一条真实依赖”；T6 健康兄弟证据保留 | 未知节点/未知端口、同端口冲突 artifact、整体验证未知责任节点、artifact 写入越出节点区域、缺叶输出 artifact 均以对应 conflict_type/责任节点拒绝；两叶共享资源但无依赖连线时 `scope_overlap`（writer/reader 定位）；加真实 x→y 依赖后允许共享读写并绑定 `node_inputs`/`bindings`，根未闭合仍报 UNKNOWN 而非 PASS。防未接线读写冲突漏报、依赖合法复用被误杀、未知/缺失产物被静默接受。 |
| `test_storage_constraints_keep_training_and_production_closed` | CI-07“候选和负例按本层证据判定”；CI-12“保留部分/UNKNOWN”；CI-13 准入继承；P0 §2.2（L52）“节点 PASS 不自动获得训练资格，诊断放行不追认严格通过”；CA-07 | 在组合 FAIL 记录（含 order、flowback）生成后，对 `l3_comp_work`/`l3_comp_flows`/`l3_comp_orders` 克隆插入 `training_eligible=1` 与 `production_enabled=1`，SQLite CHECK 均抛 `IntegrityError`；返回的 order/flowback 字典显式 `False`。防存储层被改为可写入训练/生产资格、PASS 追认。 |

### 3.2 强化既有测试（1 项，仅增加断言）

- `test_composition_overall_verification_obligations_and_root_pass_boundaries`：在已闭合 `closed` 分支增加 `original_obligations[0]["mapped"] is True`、`closed is True`、`matched_obligation_id == "all"`、`node_id == "root"` 四条断言，覆盖 P0 §2.1（L33）“原始义务核对”的正向闭合路径（原测试只断言了未映射/未闭合及 status PASS）。

### 3.3 技法逐项核对（查了什么 / 补了什么 / 无适用）

| 技法 | 查了什么 | 补了什么 | 无适用/上报 |
|---|---|---|---|
| 等价类划分 | claim 资格无效类（未验证/缺证据/父节点/非原子/无非空验证条件/已验证/依赖未就绪/读或写授权缺口/预算耗尽/active 重复）；submit 无效类（非 mapping、契约/重写字段、空写集、缺产物、空检查、非 bool、负/布尔 token、空白 id、PASS 带失败字段）；composition 冲突类与输入无效类 | 读取授权缺口、已验证/非原子、expected_graph_revision、重复 refs/空白 id、bool 冒充 int、artifact-only/零 token 合法等价类、未知节点/端口、重复冲突 artifact、未知 gv 责任、产物越界、缺叶输出、未接线/已接线 scope；空白/超长/特殊字符未测（设计无限额，见 L3-D20） | “节点契约缺少 verification conditions”与“submit writes 超授权”在当前公开入口下不可达（见 I7），不上报为测试缺口；已由既有/新增等价类覆盖 |
| 边界值 | 数值/计数/集合边界：max_claims 0/-1/True/2.0 与恰为 2；`max_invocations=0`；tokens 0/负数/bool；revision/port_version 0/负数/bool/恰匹配/不匹配；空 writes/patch/artifact/local_checks/artifacts；空 original_obligations | 新增 `max_claims=2` 恰耗尽、零预算、`tokens_used=0` 与负/bool、`expected_graph_revision=1` 恰匹配/2 不匹配、artifact 端口版本 0/bool、空集合等边界；空 `original_obligations` 语义未定义，未写断言（L3-D05/L3-D14） | 超长字符串/超大集合/超时阈值设计未定义，无适用（L3-D20） |
| 判定表 | claim 资格条件组合、submit 本地 PASS/FAIL × failure 字段 × 验证条件、组合状态（root_closed × global provided × global passed × original mapped/closed）、失败回流类 × 责任节点 | 覆盖了已定义单元格：FAIL 后重领、PASS 带 failure 拒绝、三类失败路由、global fail 优先于 original、root 未闭合 UNKNOWN、OR 不追认；对未定义组合（global fail 与 original fail 同时发生、root 未闭合且 global fail、gv 无 responsible 的默认责任、空 original 列表）不擅自定预期，登记为 L3-D05 | 未定义判定表空格按“上报设计洞、不补设计”处理 |
| 状态迁移 | work：无→CLAIMED→DONE/FAILED（submit 成功/失败、cancel）；终态再 submit/claim/cancel；active 重复 claim；失败后重领→DONE；预算 STOPPED_BUDGET；图/节点版本变化后旧 claim；跨任务同 invocation；并发同 invocation | 新增取消→再领、失败→重领（第 2 轮 cause）、终态重放冲突、ZERO 预算 stop、中断后重试、并发重放与跨任务冲突；陈旧 bindings 对 `read_l2_failure` 的拒绝 | 取消后是否应仍为 CLAIMED/允许 submit、取消是否落 flowback 设计未定义（L3-D02/L3-D10），仅锁当前 CORE02_BUILD 约定 |
| 成对组合 | 授权 reads × writes × node scope；`max_claims` × active/terminal 状态；wired/unwired × 读写共享；training/production 开关 × work/flow/order 表；L3 DONE × composition 终态 | 补充 reads/writes 超集与缺口成对、`max_claims=2` × 失败/成功状态、wired/unwired 共享资源成对、双开关 × 三表、L3-only 终态 × 组合 UNKNOWN | 配置开关矩阵（queue/rounds/budget/authorization）未做全笛卡尔积；设计无组合表，按高风险对覆盖 |
| 错误猜测 | 空/零/负/bool/空白 id、重复引用、嵌套契约/重写字段、缺失/不可读工件、缺表、whole-task 内容、篡改轮次状态、错误节点/旧版本、跨任务 invocation、并发、中断重试、幂等键复用 | 新增构造器/授权/claim 参数边界、嵌套禁改字段、重复/空集、unreadable/缺表/whole-task、篡改 round state、跨任务 invocation、同 invocation 并发、崩溃恢复、取消与重复取消；超长/特殊字符未测（设计无限额） | 未覆盖真实工件内容语义验证（无教师/Validator 边界，L3-D15/L3-D18） |
| 属性与蜕变 | 幂等：claim/submit/order 重放返回原记录；守恒：target/evidence/responsibility/artifact 与 flags；脱敏：private 值/子串不可出现；恢复：中断后不双计轮次/预算 | 新增并发幂等、终态重放冲突、崩溃后单轮次/单预算、`max_claims` 精确计数、伪私有值过滤、training/production 恒 0 存储约束；没有可用的数值单调指标，未写错误率/延迟属性 | 换序不变仅涉及 refs 排序（已有授权/轮次断言）；真实跨语言/模型语义属性无适用 |
| 权限/隔离反面、预算与中断交互、失败与部分成功 | 授权读/写缺口、跨任务串单、失败分类责任节点、非法/陈旧证据、预算耗尽、部分提交、组合不追认局部输出、未映射原始义务 | 新增读授权缺口、跨任务 invocation 冲突、读取失败反馈陈拒绝、零预算与崩溃重试、取消无证据、组合 FAIL 回流与 OR 既有测试不追认、未知 gv 责任/artifact 越界/未接线 scope | 真实多 Worker/物理中断/权限来源许可未验证（无真实执行环境，§4.2 不在本单） |

## 4. 实现与设计不一致 / 高风险边界（只上报，不改源文件）

> 以下条目均未写成失败测试，避免把与设计不一致的现有行为锁成正确，也避免本单改动源文件。已复现项给出临时脚本的实测结果。

| 编号 | 位置（文件/符号，原文引用） | 现象/证据 | 设计依据与影响 |
|---|---|---|---|
| I1 | `data_factory/l3_composition.py::L3Composition._claim_matches`（L650–660）“`and existing["behavior_verified"] is True`”，函数未接收调用方 `behavior_verified` | 临时脚本：同 invocation 先以 `behavior_verified=True` 领取，再以 `behavior_verified=False` 重放，实测返回原 `CLAIMED`（`claim replay behavior_verified=False -> CLAIMED`），未抛 `L3InvocationConflict` | CI-09/T8 要求重放去重与身份/payload 一致；同一幂等键的未验证行为请求不应被当作成功领取。建议 `_claim_matches` 比较调用方 `behavior_verified`（或明确幂等仅看已记录 payload）并补测试。 |
| I2 | `L3Composition.submit_implementation` 终态匹配块（L962–984）比较 writes/patch/artifact/local_checks/error/round 字段，未比较 `tokens_used` | 临时脚本：同一 DONE work 以 `tokens_used=5` 提交后再以 `999` 重放，实测返回同一 DONE（`replay different tokens -> same? True`） | CI-06/P0 §2.2（L45）要求记录真实调用/Token 并区分尝试；CA-05 要求重复提交行为为 0。建议终态匹配纳入 `tokens_used`（以及 `work` 行可回溯字段）冲突检查。 |
| I3 | `L3Composition.submit_implementation` 在 claim 后只检查 `node_contract_hash`/`graph_revision`/`node_version`，未再检查 `graph.evidence_for(node_id) is None`；claim 检查见 `_claim_in_tx` L747 | 临时脚本：claim 后对 leaf 调用 `queue.record_evidence` 使图 VERIFIED（同版本），再 submit 返回 `DONE/PASS`（`submit after verified -> DONE graph verified: True`） | CI-12/CA-06 要求 L3 只实现未验证局部行为且交付引用同一经验证工件；已独立验证的节点不应被 L3 后写 DONE 追认。建议 submit 复核节点未验证或明确允许的历史并发策略。 |
| I4 | `L3Composition._create_order_in_tx` 生成 `flowback`（L1637–1653）：`if global_verification["check_refs"]: flow_evidence = tuple(sorted(set(global_verification["check_refs"])))` 在 `not global_passed` 与 `not original_closed` 两个分支共用 | 临时脚本：根已闭合、global passed=True + check_refs=("global:1",)、original_obligations=("Missing req",) 时，`status=FAIL, flow_class=requirement` 但 `flow_evidence=('global:1',)`，未携带未满足原始义务引用 | P0 §2.1（L33）“失败定位责任节点并回流”；CA-08 要求实体/证据可追溯。建议 requirement 失败使用未满足 original obligation 的稳定引用（或与 global check refs 合并）并定义格式（另见 L3-D05/L3-D14）。 |
| I5 | `L3Composition.submit_implementation` 在自身 SQLite 事务前调用 `self.rounds.submit(...)`；随后才 `BEGIN IMMEDIATE` 读 `current["status"]` 并返回当前值（L1044–1051/L1075–1078） | 代码顺序可见：若两并发提交或 cancel 与 submit 交错，可能先提交 NodeRounds 轮次/扣预算，再发现 work 已非 CLAIMED 而返回原状态，留下孤儿 L3 轮次；同 invocation 不同 payload 时冲突类型也可能是 `RoundInvocationConflict` 而非 `L3InvocationConflict`、且无 `L3_REJECTED` | CI-09/CA-05 要求“在途隔离/重新结算”“重复提交为 0”；建议把轮次与 L3 行放入同一事务/补偿协议，或明确并发重入协议并加并发测试。 |
| I6 | `L3Composition.submit_implementation` 混合使用 `reject()`（落 `L3_REJECTED` 持久事件）与裸 `raise ValueError(...)`：非 mapping、缺 patch/artifact、`local_checks` 非法、`local_passed` 非 bool、负/bool token、空白 candidate/reason、PASS 带 failure 字段等位置直接 `raise`（L857–930 附近；见 `_mapping_refs`/`_identifier`） | 现有 `test_l3_claim_rejects...` 只断言 `L3_REJECTED` 对某一条拒绝存在；新增测试暴露同一 API 内不同非法输入的持久事件策略不一致；源文件未落事件 | CA-01“每项有入场、决策与验证事件”、CA-08“已接受和被拒绝的提案均可查”。建议设计定义哪些是“无法绑定身份的请求”无事件、哪些必须落脱敏拒绝事件，并统一实现（另见 L3-D11）。 |
| I7 | `L3Composition._claim_in_tx` 的 `if not node.verification_conditions`（L744）与 `submit_implementation` 的 `if unauthorized:`（L1018–1022）在当前公开 API 下不可达：`Node` 构造器对 atomic 节点强制非空 verification_conditions，claim 已保证 `node.scope.writes ⊆ authorization.writes` 且 submit 检查 `writes ⊆ node.scope.writes` | 代码路径互斥/子集关系可见；测试无法从公开入口构造该拒绝（不写锁死内部实现细节的测试） | 属于实现冗余守卫，非设计反例；建议保留防御时在报告中注明不可达原因，或设计明确是否允许节点 scope 在 claim 后被修订绕过。 |
| I8 | `L3Composition.create_composition_order` 接收 `extra_inputs`，经 `safe(dict(extra_inputs))` 放入 `payload` 参与 `canonical(payload)`，但 `result` 不返回 `extra_inputs`（L1179–1204）；`_normalize_artifact` 对完全相同的重复 `(node_id, port)` 静默 `continue`（L1338–1341） | 代码引用可见；无公开测试断言 `extra_inputs` 被消费或相同重复 artifact 被拒 | P0 仅要求组合工单有输入工件/图版本/冲突检查/整体验证/结果，未定义 `extra_inputs` 与重复输入；建议设计明确是否允许重复以及 `extra_inputs` 的语义/回显（L3-D04/L3-D15）。 |
| I9 | `SCHEMA` 中 `l3_comp_work` 有 `final_immutable`、`l3_comp_flows`/`l3_comp_orders` 有 `no_update`/`no_delete` 触发器，`l3_comp_events` 仅建表和索引（L311–321、L584–596） | 直接 SQL 可更新/删除 `l3_comp_events`；现有测试只验证 work/flows/orders 的触发器（`test_sqlite_reopen...` 未测 events） | CI-09 持久化历史与 CA-08 可追溯/可查；若事件是可审计历史，应加 append-only 触发器；若允许清理应写明保留策略（L3-D11）。 |
| I10 | `L3Composition.cancel_implementation`（L833–847）只允许 CLAIMED，置 `status='FAILED'`、`error=reason`，不写 `local_verification`、不写 `l3_comp_flows`、不建 `node_round_items` | 新增测试按当前 `CORE02_BUILD` 约定断言；源文件引用与返回值可见 | P0 §2.2 定义 DONE/FAILED/UNKNOWN 语义但设计真源未规定“取消”如何落状态/证据；可能让下游把“取消”误读为“局部验证失败但缺 flowback”。建议设计新增取消状态或明确 FAILED+NULL 组合语义（L3-D02/L3-D10）。 |
| I11 | `L3Composition._normalize_artifact`/`_normalize_global_verification`/`_normalize_original_obligations` 是唯一输入契约（L469–545），设计书未定义这些对象的键、类型、必填、空集合语义 | 新增测试为了验证 fail-closed 边界锁定了当前 API 非法类；尚无设计条款可独立判定“合法输入形状” | CA-06/CI-12 只能约束语义；独立实现无法按设计书构造/核对这些参数。建议在 L3 章节补 JSON schema/字段表（L3-D04）。 |

## 5. 设计书问题

### 5.1 矛盾与优先级未定

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议，不落盘） |
|---|---|---|---|---|---|
| L3-D01 | `CORE_ACCEPTANCE.md` CA-06（L33）“组合绑定真实端口和版本，区分局部与根验收，故意错接、冲突和缺证候选被拦截”；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1（L33）“合法节点终态后，显式组合工单按端口、依赖、版本、读写范围拼装……根任务未闭合时报告部分结果或 UNKNOWN”；`l3_composition.py::_create_order_in_tx`（L1363–1381）“`legal_terminal = verified or l3_terminal`” | 矛盾/歧义（未验证 L3 DONE 能否作为组合输入） | 设计说 CA-06 拦截“缺证候选”，又说合法节点终态可组合且根未闭合报 UNKNOWN；实现允许仅有 `L3 DONE/PASS`、图未 VERIFIED 的叶作为 legal_terminal（既有测试 `test_composition_wires...` 与新 wired 测试都依赖）。 | 无法从设计判断组合是否必须拒绝无 `NodeEvidence` 的 L3 输出，还是允许其进入 UNKNOWN 部分结果；不同读法导致 `not_terminal` 测试相反。 | 明确 L3 `DONE/PASS` 是否可作为组合输入的“合法终态”；若可，明确未 VERIFIED 叶组合只能产出 UNKNOWN/partial 且不得进入根 PASS；若不可，明确 requires `NodeEvidence` 并按缺证拒绝。 |
| L3-D02 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（L49）“DONE 是工作结束而非业务 PASS；UNKNOWN 是缺证/未决，和 FAIL 及基础设施中断分别记录”；`CORE02_BUILD_20261230.md`（L18）仅实现报告称“结算缺证、拒绝或停止的实现工单”；`l3_composition.py::cancel_implementation`（L833–847） | 矛盾/不完整（取消算哪类终态） | 取消把 `status='FAILED'` 但 `local_verification=NULL`、无 flowback/round；设计真源未出现取消终态规则。 | 卡住取消后是否应重领、是否应落回流、下游如何区分“局部验证 FAIL”与“未执行取消”；新测试只能锁当前实现报告约定。 | 在 P0/SCHEMA 增加取消语义：状态枚举、是否可重领、是否消耗预算/claim、是否允许 flowback、对组合终态的影响；不要让唯一依据停留在实现报告。 |
| L3-D03 | `CORE_INVARIANTS.md` CI-12（L22）“目标、证据、责任、产物四项守恒”；`SCHEMA_RESPONSIBILITY.md` L3（L112）“`writes` 来自实际补丁/授权范围核对，`patch_refs` 和 `artifact_refs` 来自 Runtime 保存的产物……`tokens_used`、`candidate_id`、`change_kind`、`change_ref`、`feedback_ref` 由运行计量与前轮记录绑定”；`submit_implementation` 实际只校验 caller 传入值与节点区域 | 矛盾/假定知识（校验责任归属） | 设计称来自实际/运行时绑定，但 L3 模块接收字符串引用与 caller 布尔 `local_passed`，未读取 Store 工件内容或校验补丁真实存在；`artifact_refs` 与图 `NodeEvidence.outputs` 的关系直到组合才校验。 | 无法决定这些字段应由 L3Composition 校验内容/摘要，还是调用方（RecursiveRuntime）负责；测试无法写出独立“伪造 artifact_ref 必须被 L3 拒绝”的预期（现有测试可放合成引用）。 | 明确 L3 输入信任边界：哪些字段必须由 Runtime/Store 自证（如 artifact_ref 可读、digest 匹配、check_ref 可验证），哪些允许不透明引用；将职责写入 SCHEMA L3/CA-06。 |
| L3-D04 | `CORE_ACCEPTANCE.md` CA-05（L32）“权限拒绝、依赖版本、暂停重启、在途隔离/重新结算……重复提交……允许数均为 0”；无需其他条款；`l3_composition.py::create_composition_order`（L1136）参数 `artifacts`、`global_verification`、`original_obligations`、`extra_inputs`、`graph_revision` | 不完整（组合输入契约缺失） | 设计只给概念“组合工单有输入工件、图版本、冲突检查、整体验证和结果”，未给这些对象的键、类型、必填、空集合、默认版本规则；实现自定 `_normalize_*`。 | 独立实现无法按设计构造/核对输入；不同实现对重复 artifact、`extra_inputs`、global_verification 的 `passed` 类型/check_refs 空集、original obligation 匹配键都会给出不同期望，卡住组合正确性验收。 | 在 L3/SCHEMA 或 P0 增加组合工单输入 JSON schema：字段、必填、空值、默认 `graph_revision`/`port_version`、重复项冲突规则、`extra_inputs` 用途与回显。 |
| L3-D05 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1（L33）“组合后执行整体验证和原始义务核对。失败定位责任节点并回流；根任务未闭合时报告部分结果或 UNKNOWN”；`l3_composition.py::_create_order_in_tx`（L1604–1626）仅实现优先级 `root_closed → global provided → global passed → original_closed` | 不完整（组合状态判定表缺失） | `root_closed × global provided × global passed × original mapped/closed` 的完整表未写；global fail 与 original fail 同时发生谁优先、gv 无 responsible 时默认责任节点、原始义务匹配失败时 `flow_evidence` 选什么（现取 global check refs）。 | 无法判定组合 status/responsible/flowback 在未列出组合下应为何值；I4 已实测 requirement flowback 带 global 证据，可能被错误验收为符合设计。 | 给出组合状态判定表（优先级、每格 status/responsible_node_id/partial_result/flowback class 与 evidence 选取），并定义空 `original_obligations` 与 gv 缺 responsible 的默认。 |
| L3-D06 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1（L32）仅散文“行为/需求/上下文回 L2/L1/L0”；`SCHEMA_RESPONSIBILITY.md` L3（L112）只列 `failure_class`/`failure_evidence_refs`/`responsible_node_id` 字段名；没有枚举/映射/组合失败映射 | 不完整（失败分类与责任约定） | 设计未给出 `behavior|requirement|context → L2|L1|L0` 的正式枚举与边界（例如“上下文缺口”是否含测试夹具错误、工具失败），未规定组合 global fail 用哪类、`responsible_node_id` 必须为当前节点还是可见祖先/根、failure evidence refs 最少字段。 | 无法为未定义 failure_class 写测试；新测试只能锁实现常量 `FAILURE_CLASSES`/`FAILURE_TARGETS`；独立实现可能与设计意图不同。 | 在 SCHEMA/P0 补正式失败分类枚举、目标角色映射、责任节点范围、证据最小结构，以及组合级失败采用哪条映射。 |
| L3-D14 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1（L33）“原始义务核对”；`l3_composition.py::_normalize_original_obligations`/`original_records`（L517–545、L1529–1567）自行支持字符串或 `{obligation_id, requirement}`，匹配先 id 后 requirement，空列表 `all([])=True` | 不完整/假定知识（原始义务语义） | 设计未定义原始义务是文本、ID、比例、集合，匹配是否必须精确；未定义未匹配是 FAIL 还是 UNKNOWN、一个原义务跨多节点时如何报告、空列表是否等于无义务核对。 | 无法写独立于实现的“原始义务核对”正反例；新测试只使用字符串匹配，不能证明语义正确。 | 定义 original_obligations 的数据结构和覆盖判定（映射、多节点聚合、空集、未匹配状态与责任节点），并说明是否需要由 L1 原始契约快照生成而非 caller 自报。 |
| L3-D15 | `CORE_ACCEPTANCE.md` CA-06（L33）“用冻结校验器检查授权和语义；组合绑定真实端口和版本……交付引用同一份经验证工件”；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1（L33）“整体验证”；`l3_composition.py::create_composition_order` 接收 caller `global_verification={"passed": bool, "check_refs": [...]}` 且不读取检查内容 | 不完整（整体验证可信来源） | 设计说“执行整体验证”，实现只记录 caller 的布尔与引用，不验证 ref 是否在 Store 可读、是否由独立检查产生、是否绑定当前工件；组合 `global_passed` 只是 `provided and passed and bool(check_refs)`。 | 无法验证“伪造 global passed 或不存在 check_ref”是否应在该层拒绝；CA-06 的独立验证可能被调用方自报穿透；新测试无法写出真实整体验证预期。 | 明确整体验证由谁执行、check_refs 的来源/可读性/摘要绑定、`passed` 与冻结 Validator 结果的关系；若由上层 Runtime 负责，在 L3 契约中声明信任边界与禁止 caller 自报的门禁。 |
| L3-D16 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1（L32）“L3 有界实现/FIM……或由确定性 Provider/lowering 执行”；`SCHEMA_RESPONSIBILITY.md` L3（L103）模型输入与输出字段；`l3_composition.py` 模块 docstring“Implementation outputs are structured synthetic records (no teacher call here)” | 歧义/范围缺口（模型执行 vs 记录接口） | 设计把“L3 实现/FIM”与“确定性 lowering”并列，但未说明 L3Composition 是记录/门禁层还是实际执行层，也未定义 FIM/lowering 工件类型、调用身份与证据格式；本模块完全没有教师/Provider 调用。 | 本文件测试只能覆盖记录与组合门禁，不能证明 CI-12 的“FIM/lowering”实际路径；容易被误读为 L3 已实现全量执行。 | 在设计/架构中明确 L3Composition vs L3 执行适配器（FIM/deterministic lowering）的边界、输入输出工件合同与调用回归；测试分层标注。 |
| L3-D21 | `CORE_INVARIANTS.md` CI-08（L18）“BIR、BCS、Primitive 承载显式行为、契约、状态和可组合知识”；`CORE_ACCEPTANCE.md` CA-06（L33）“按所用行为出示有效 BIR/BCS……用冻结校验器检查授权和语义”；`l3_composition.py::claim_implementation` 只接收 `behavior_ref: str` 与 `behavior_evidence_refs` | 不完整（BIR/BCS 校验归属） | `l3_composition.py` 不导入冻结 BIR/BCS、不解析 `behavior_ref`、不验证 `behavior_ref` 内容；设计未说明由上游 Runtime/L2 保证还是 L3 必须再验。 | 无法判断直接调用 `claim_implementation` 传任意字符串是否违反 CA-06；本文件测试只能验证引用字符串传递，不能签发语义验收。 | 在 L3/角色契约中写明 `behavior_ref` 必须是已冻结校验的工件、由谁验证、L3 是否复核摘要/类型；补一条“未验证行为工件被拒”的入口契约。 |
| L3-D22 | `CORE_INVARIANTS.md` CI-13（L23）“安全、来源、授权和准入全程继承”；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（L52）“上下游继承真实 source_refs、许可、污染、权限和禁训决议”；`l3_comp_work` 仅有 `authority_ref` 列（L202–245） | 不完整（来源/许可继承字段与验证） | 表结构未保存/核对 source_refs、license、contamination、权限来源的继承证明；`authority_ref` 仅为调用方字符串；设计没有定义 L3 层的来源/许可继承检查点。 | 无法写出“来源/许可缺失或污染工件进入 L3 被拒”的测试；CA-07/CA-13 可能只能在上游验证。 | 明确来源/许可/污染继承在哪一层落表或引用、L3 是否需要核对上游准入凭据、禁止 L3 单独赋权的最小字段。 |

### 5.2 不完整与接口边界

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议，不落盘） |
|---|---|---|---|---|---|
| L3-D07 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1（L33）“按端口、依赖、版本、读写范围拼装”；§1（L23）“互斥候选为 OR，不把所有候选都当成已完成子节点”；`l3_composition.py::_create_order_in_tx` 的 scope 检查（L1386–1455）与 required_outputs（L1457–1485） | 不完整（scope 规则与 OR 组合） | 设计未规定：被依赖接线允许的读写共享（producer closure）是否合法；artifact 级 reads/writes 是否并入节点 scope；非选中 OR 替代是否必须有输出 artifact；多个 OR 候选均有证据时组合选谁。实现却强制所有叶 outputs 必须有 artifact，且允许 wired closure 共享。 | 现有 OR 测试与新增 wired/unwired 测试只能锁实现规则；独立验收无法区分“OR 未选中 branch 缺 artifact”是冲突还是允许；可能把 OR 候选误当完成。 | 明确 composition 的 scope 方程组（节点、artifact、依赖闭包、叶/根）、OR 未选中替代的 artifact 义务、重复/冲突输入的合并规则。 |
| L3-D08 | `CORE_INVARIANTS.md` CI-10（L20）“根据节点状态、风险、证据和预算追加计算或终止；子任务继承全局剩余预算”；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（L50）“根级累计调用/Token 限额及节点轮次……局部预算”；`l3_composition.py::L3Composition.__init__(max_claims=3)`、`_claim_in_tx` count 查询 | 假定知识/不完整（L3 claim 预算） | 设计提到“局部预算/限制重试”，但未定义 `max_claims` 这个每节点版本计数、默认 3、失败/取消是否计入、图修订后是否重置、耗尽时是否应落持久状态/事件；实现自定。 | 无法判断重领预算边界与默认值是否符合设计；本单只能显式传 `max_claims=2` 测边界，不能验证默认 3 的合法性。 | 将 L3 claim/retry 预算写入设计或配置 schema（计数对象、是否跨版本重置、取消/失败计入、耗尽事件/状态），不要以模块默认魔法数为准。 |
| L3-D09 | `CORE_INVARIANTS.md` CI-06（L16）“真实失败或新事实触发同节点再推、修订或有界停止；候选、尝试、轮次、图修订分开”；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（L45）“再推理必须引用实际反馈、缺口、分解变化或独立失败”；`CORE02_ROLE_CONTRACT.md` L3（L33/L35）只定义 `implement`/`stop`，未定义 L3 重领的 cause 字段 | 不完整（L3 重试 cause 契约） | 本模块把 `change_kind/change_ref/feedback_ref` 透传 NodeRounds；新测试发现失败后重领的第二次 L3 提交若无 cause 会被 `RoundCauseRejected` 拒绝，需 `independent_failure`+前轮 validator 引用；设计未写 L3 的 cause 表/是否必须 L2 修订后才可重试。 | 无法确定 L3 失败后直接重领是否合法、应引用哪条前轮证据、取消后重试是否需 cause；测试只能锁 NodeRounds 的通用规则。 | 在 L3/角色契约中写清 L3 重领的合法 cause 枚举、引用目标、与 L2 修订的先后关系、取消后重试规则。 |
| L3-D10 | `CORE_INVARIANTS.md` CI-05（L15）“隐藏参考或独立 oracle……不进入模型”；CI-13（L23）“不把独立用例泄给模型”；`CORE_ACCEPTANCE.md` CA-05（L32）权限/脱敏；`l3_composition.py::read_l2_failure`/`public_failure_observation`（L356–444） | 不完整/假定知识（失败反馈格式与脱敏算法） | 设计只给禁止泄露原则，未定义 L2 可见反馈是完整 facts、仅标量 observed、还是另一 schema；未定义 opaque 句柄格式、允许 key 白名单、私有标记算法（实现用 `expected/oracle/sealed` 子串 + 单标量启发式）。 | 无法写出独立于实现的脱敏边界测试；新测试锁定实现“只保留 observed、命中私有标记丢弃”的启发式，不能证明无任意命名 Oracle 泄露。 | 在角色契约定义失败反馈 JSON schema、允许字段白名单、引用句柄和最小脱敏规则；明确启发式不是语义保证，语义泄露由独立审查/受控标记探针负责。 |
| L3-D11 | `CORE_ACCEPTANCE.md` CA-01（L28）“每项有入场、决策与验证事件”；CA-08（L35）“已接受和被拒绝的提案均可查”；CA-05（L32）“重复提交……为 0”；`l3_composition.py` 的 `_log_event`/`_record_event`、`SCHEMA`（L311–321） | 不完整（拒绝事件策略与事件不可变性） | 实现中部分非法输入落 `L3_REJECTED`/`COMPOSITION_REJECTED`，另一部分直接 `ValueError`（无事件）；`l3_comp_events` 无 append-only 触发器；设计未区分信封级/参数级拒绝，也未规定事件 schema、保留期/防改。 | 无法一致断言每个拒绝都有事件，无法验证历史事件不被篡改；测试只能分别断言部分路径（见 I6/I9）。 | 定义所有入口的校验顺序、哪些错误落持久拒绝事件及最小字段（脱敏载荷/摘要）、事件是否 append-only；补 L3 事件 schema 与检查。 |
| L3-D12 | `CORE_INVARIANTS.md` CI-14（L24）“在证据或权限变动后命中”为禁止项；`CORE_ACCEPTANCE.md` T8（L22）“投递过期、跨任务、重复和有效响应……回放幂等”；`create_composition_order` 重放分支（L1209–1234） | 不完整（组合重放与版本漂移） | 对同 invocation 已有 PASS 订单，重放时按旧 `existing["graph_revision"]` 重载图并只校验已 graph_verified 的 artifact；若图已修订但调用方省略 `graph_revision`，payload 相同仍返回旧 PASS；设计未规定历史回执幂等与当前版本失效的优先级。 | 无法判断过期组合单是否应返回历史回执、拒绝为 stale，还是要求显式旧 revision；测试很难写出稳定预期。 | 明确组合工单回执回放的时间语义（历史只读回执 vs 当前图重验），以及图修订后未指定 `graph_revision` 是否拒绝；补版本漂移测试条款。 |
| L3-D13 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2（L52）“节点 PASS 不自动获得训练资格，诊断放行不追认严格通过”；`CORE_INVARIANTS.md` CI-07/CI-12/CI-13；`l3_comp_work`/`l3_comp_flows`/`l3_comp_orders` 的 `training_eligible`/`production_enabled` CHECK 与 `_work_dict` 固定 `False` | 不完整（存储层准入契约未写） | 设计说禁训/禁生产，但未规定是否必须在表内保存列与 `CHECK` 约束/触发器、是否允许历史行迁移；实现用列默认 0 + `CHECK=0` + 返回字典强制 `False`，本单新增测试以直接 SQL 插入 1 验证。 | 无法从设计判断仅返回值过滤是否足够，还是必须数据库层拒绝；不同实现可能出现旧记录/测试绕过。 | 在准入/存储契约中写清 L3 记录必须持久化禁训/禁生产标志且在写入层拒绝 1，说明迁移/审计只读要求与事件/导出联动。 |
| L3-D18 | `CORE_ACCEPTANCE.md` CA-06（L33）“交付引用同一份经验证工件，未完成义务及边界如实披露”；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1（L33）“最终由语言系统真实交付，代码通过 Schema/工件引用返回”；本模块测试全部使用合成 ref | 不完整（合成引用与真实工件验证边界） | 设计要求交付引用经验证工件，但未规定 L3Composition 是否必须 `store.read` 每个 ref、校验摘要/存在性；现有测试及本单新增测试均使用合成字符串 ref（如 `artifact:a:value`、`validator:fail:*`）。 | 无法从设计写“引用不存在/摘要不匹配/跨任务工件必须被 L3 拒绝”的测试；当前 L3 只检查字符串形状（`behavior_evidence_refs` 等），与 CA-06 有潜在落差。 | 明确哪些层负责工件存在性/摘要验证（Store/Validator/Runtime/L3），在 L3 契约列出必须读取验证的 ref 类别，区分可审计引用与合成测试桩。 |
| L3-D19 | `CORE_INVARIANTS.md` CI-05（L15）、CI-13（L23）；`CORE_ACCEPTANCE.md` CA-05（L32）禁止隐藏 oracle/独立标记进入模型可见字段 | 不可验证（语义级泄漏） | `contains_private_failure_value` 只能识别 key 名含 `expected/oracle/sealed` 的值及其子串；任意键名/编码/改写无法有限成本检测；设计没有有限可判定标准。 | 无法证明“无私有 Oracle 泄露”在语义层面成立；测试只能放合成标记探针，不能签发 CA-05/CA-06 的隔离通过。 | 将语义泄漏验证归到独立审查/受控标记探针（类似 CA-05 审查端标记），L3/反馈层只承诺结构化字段白名单与已知引用防御；补充允许/禁止字段 schema。 |
| L3-D20 | 全篇 L3/P0；`l3_composition.py` 默认 `max_claims=3`、`tokens_used` 非负整数、`port_version/graph_revision` 正整数、`RoundBudget(30,20_000,8,4)` 等 | 假定知识/魔法数字 | 设计未给出领取次数上限、tokens 上限、字符串长度、超时、默认预算数值的来源；实现/测试用固定常数（本单测试显式参数 2/0，未依赖默认 3）。 | 无法推导超长/超大/超时边界，也无法判断默认值是否满足真实生产预算；独立实现会选不同常量。 | 将可配置限额写入配置/角色契约并注明来源与继承规则；无限制的字段明确写“仅非空/非负”，避免把实现默认当设计。 |
| L3-D17 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1（L33）“根任务未闭合时报告部分结果或 UNKNOWN”；`l3_composition.py` 固定 `overall_status="UNKNOWN"` + `partial_result`（L1590–1608） | 歧义（“部分结果或 UNKNOWN”） | “或”未区分：根未闭合是否总为 UNKNOWN、partial_result 本身状态是否可为 PASS/FAIL、partial_result 字段表/分母是什么、terminal/pending 节点如何计算。 | 无法从设计写出根未闭合时 partial_result 的精确期望；测试只能锁当前结构，可能把实现选择当规范。 | 明确根未闭合时的状态优先级、partial_result schema、terminal/pending/unclosed_obligations 定义与是否允许局部 PASS。 |

### 5.3 完整性清单（L3Composition 相关设计面）

判据：实现者读到这里是否被迫猜。`SPECIFIED` = 可直接实现/测试；`VAGUE` = 提了但不可执行；`MISSING` = 没提；`N/A` = 给理由。

| 设计面 | 状态 | 依据与被迫猜点 | 影响 |
|---|---|---|---|
| L3 领取：契约、已验证行为/证据、依赖、父/原子性、授权读写 | SPECIFIED（主体）/ VAGUE（claim 预算、expected revision） | P0 §2.1（L32）与 CI-12 可直接推出拒绝类；`max_claims`、`expected_graph_revision` 未写（L3-D08） | 可直接测基础领取；默认预算与重领上限无法从设计判定 |
| L3 提交：本地验证、产物/补丁引用、失败分类、证据/责任、轮次绑定 | VAGUE | SCHEMA L3（L112）只列字段来源，无 JSON schema、必填组合、非法输入是否落事件、引用是否需可读校验（L3-D03/L3-D11/L3-D18） | 测试只能锁当前 API 形状；独立实现会分歧 |
| L3 失败分类与回流枚举（behavior/requirement/context → L2/L1/L0） | VAGUE | P0 散文提到目标，无正式枚举/映射/组合失败映射/责任节点范围（L3-D06） | 测试锁 `FAILURE_CLASSES` 等实现常量，不能证明设计一致 |
| L3 取消/结算未实现工单 | MISSING（设计真源）/ 仅实现报告有 | 设计真源无 cancel；`CORE02_BUILD` 报告有描述，新测试只能按实现报告锁状态/无证据语义（L3-D02/L3-D10） | 无法从 CI/CA/P0 推导取消后的可领取性与状态 |
| L3 重试/多轮 cause 与反馈引用 | VAGUE | CI-06/P0 要求实际反馈/独立失败，但 L3 章节未给 `change_kind/change_ref/feedback_ref` 的合法组合、前轮引用目标（L3-D09） | 新测试发现无 cause 会被 NodeRounds 拒绝，但无法判断是否应有 L3 专用重试规则 |
| 组合输入（artifacts、图版本、original_obligations、global_verification、extra_inputs） | MISSING | 仅 P0 一句话列概念；无字段表/类型/必填/默认版本/重复规则（L3-D04） | 无法独立实现组合入口或写设计驱动输入测试 |
| 组合终态、端口/版本/scope/依赖冲突与责任定位 | VAGUE | P0 列出拼装类别，无判定表、wired closure 规则、OR 未选替代 artifact 义务、responsibility 优先级（L3-D01/L3-D05/L3-D07） | 测试只能枚举实现已定义的 conflict_type；未定义组合格无法验证 |
| 组合整体验证与原始义务核对 | VAGUE/MISSING | “执行整体验证/原始义务核对”无输入形状、检查执行者、匹配键、空集、失败 evidence、与冻结 Validator 关系（L3-D05/L3-D14/L3-D15） | PASS/FAIL/UNKNOWN 与回流证据可能不同实现不一致 |
| 组合重放与版本失效 | VAGUE/MISSING | T8/CI-14 讲一般版本失效，L3 未写组合订单重放历史语义（L3-D12） | 无法判断图修订后同一 invocation 的 PASS 回执是否过期 |
| 失败反馈给 L2 的可见性与脱敏 | VAGUE/不可验证 | CI-05/13 给原则，无反馈 JSON schema/允许字段/脱敏算法；启发式无法语义保证（L3-D10/L3-D19） | 测试只能做合成标记探针，不能签发隔离验收 |
| 持久化身份、幂等、并发、恢复 | SPECIFIED（一般）/ VAGUE（L3 细节） | CI-09/CA-05/T8 明确回放幂等、重复提交/越限为 0、持久化恢复；但未写 L3 与 NodeRounds 的跨表事务/崩溃窗口（I5）、claim budget 默认（L3-D08） | 可测已定义幂等/并发边界；崩溃窗口靠实现细节处理 |
| 训练/生产资格关闭 | SPECIFIED（语义） | P0 §2.2（L52）+ CI-07/12/13：节点 PASS 不自动获训练资格、诊断放行不追认；`training_eligible=False`/`production_enabled=False` | 可通过返回字段与存储 CHECK 验证；具体触发器/表列未写但语义明确 |
| 来源/许可/污染/权限继承 | VAGUE/MISSING（L3） | CI-13/P0 §2.2 要求全程继承，但 L3 表/入口只有 `authority_ref`，无 source/license/contamination 检查点（L3-D22） | 无法在 L3 层写来源/许可/污染拒绝测试 |
| 真实 FIM/lowering 执行与 BIR/BCS 冻结校验 | MISSING（本模块）/ 由上游负责未写 | 设计把 L3 实现/FIM/lowering 与 BIR/BCS 校验作为目标，但本模块只记录合成结构；未写边界（L3-D16/L3-D21） | 本文件测试不能证明实际 FIM/lowering 或 BIR/BCS 语义验收 |
| 数值/长度/超时限额与预算默认值 | VAGUE/MISSING | 仅一般预算原则，无 `max_claims=3`、token/字符串/超时上限来源（L3-D20） | 无法设计边界值/超时/超长测试；本单仅显式传参测边界 |
| 设计者要求的可观察事件（每个入场/决策/验证） | VAGUE | CA-01/CA-08 给出目标，但未定义 L3 事件名、字段、拒绝事件策略、不可变性（L3-D11） | 测试只能抽样断言事件存在，无法做完整事件对账 |

- 完整性清单 N/A 说明：部署优化收益（CI-14 热/冷存储、原生缓存、预取、I/O 重叠）、学习型 Primitive 增长准入、跨语言对照与迁移收益（CI-01/CI-11/CI-13 的对应部署/研究面）不属于 `l3_composition.py` 的职责；本文件不为其提供设计条款或测试，不意味着这些 CI/CA 已通过。

## 6. 变异自检

方法：对 `data_factory/l3_composition.py` 做 5 处临时单点变异（仅内存/磁盘临时改，`/tmp/l3_composition.py.audit-backup` 备份），逐一运行对应定向测试，确认变红；每次恢复后校验 SHA-256 与审查前一致。未落盘任何变异。

| 变异 | 位置与改动 | 触发测试 | 结果 |
|---|---|---|---|
| M1 | `_claim_in_tx` 的 `if count >= self.max_claims:` → `if count > self.max_claims:`（claim 预算 off-by-one） | `test_failed_claim_reclaim_boundary_and_cancel_semantics` | 红：`AssertionError: L3EligibilityRejected not raised`（当前第 1035 行） |
| M2 | `_claim_in_tx` 授权检查把 `not set(node.scope.reads) <= set(authorization.reads)` 前加 `False and`（删除读取授权缺口检查） | `test_l3_input_boundaries_authorization_and_role_eligibility` | 红：`AssertionError: L3AuthorizationRejected not raised`（当前第 1201 行） |
| M3 | `public_failure_observation` 的 `if contains_private_failure_value(observed, facts):` → `if False and ...`（关闭私有值过滤） | `test_read_l2_failure_projection_redacts_private_oracle_and_rejects_stale_bindings` | 红：`AssertionError: {'observed': 11} != {}` |
| M4 | `_create_order_in_tx` 的 writer/reader scope 循环把 `if not shared: continue` → `if True: continue`（跳过未接线读写冲突） | `test_composition_conflict_classes_and_scope_wiring` | 红：`AssertionError: CompositionConflict not raised`（当前第 1630 行） |
| M5 | `read_l2_failure` 把 `or round_item["state_ref"] != f"l3:{work_id}:FAIL"` → `or False`（忽略轮次状态绑定） | `test_read_l2_failure_projection_redacts_private_oracle_and_rejects_stale_bindings` | 红：`AssertionError: L3FlowbackRejected not raised`（当前第 1439 行） |

恢复校验：审查前/变异后恢复的 `data_factory/l3_composition.py` SHA-256 均为 `16b8d8371ecfc53adc44336eff60f11115ef81aca09d138a5ac7b06affa99481`，字节一致。5/5 变异被抓住。

## 7. 验收命令与结果

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_l3_composition` | `Ran 16 tests in 76.859s`，`OK`（常模；跳过 0） |
| `.venv-df/bin/python -B -O -m unittest tests.test_l3_composition` | `Ran 16 tests in 81.095s`，`OK`（`-O` 模；跳过 0） |
| 变异自检（5 处临时变异 + 恢复） | 5/5 变红；恢复后源文件 SHA-256 与审查前一致 |

- 全量 460 项常模/`-O`、D1/D2、冻结审计未在本单运行（本单按工单要求做定向双模；未修改生产源文件及其他测试文件，故不宣称全量/正式验收通过）。
- 本单只动 `tests/test_l3_composition.py` 与本报告；未修改 `data_factory/l3_composition.py`，未改设计书、冻结 BIR/BCS/Primitive、Validator、coverage 口径、验收标准或其他测试；未执行 `git add` / `commit` / `push`。
- 零真实教师 API 调用、零付费 API 调用、未读取或打印 `.env`/密钥。临时备份位于 `/tmp/l3_composition.py.audit-backup`，不在仓库内。

## 8. 未验证范围与建议的下一步（仅列做什么，不代用户决定）

1. 由用户/独立审查者确认第 5 节 L3-D01..D22 的设计口径，尤其是组合输入形状（L3-D04）、状态判定表（L3-D05）、失败反馈脱敏 schema（L3-D10）与 L3 是否接受未 VERIFIED 的 L3 DONE 输出（L3-D01）；在这些口径落盘前，不应把本文件测试当作 CA-06/CA-05 的独立验收。
2. 修复第 4 节 I1–I4 前，坚持“实现与设计不一致只上报”：若确认 I1/I2/I3/I4 为 bug，另开实现工单修改 `data_factory/l3_composition.py`，同时补对应回归测试（claim/payload 冲突、terminal replay token 冲突、节点已验证后拒绝提交、requirement flowback 证据引用）；本单不写失败测试锁 bug。
3. 若后续决定允许取消（CORE02_BUILD 现有行为）或正式化组合/重试语义，先在 `docs/research/` 补设计条款（L3-D02/L3-D08/L3-D09/L3-D12），再按新条款增补取消/重试/版本漂移测试。
4. 需要真实教师/FIM/lowering、BIR/BCS 冻结校验、Store 工件可读性/来源许可继承与 §4.2 隔离实跑时，另开实跑/验收工单；本单合成引用测试只计开发证据，不替代独立验收。
