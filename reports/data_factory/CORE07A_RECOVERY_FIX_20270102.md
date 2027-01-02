# CORE-07A 恢复修复单（DeepSeek）

2027-01-02 · 基线 `3bc5a75` + 修复单①②③④⑤未提交改动 · main 工作树
本单只做开发修复与开发证据探针；不暂存、不提交、不推送、不跑全量双模（用户 2027-01-02 01:57 停⑦全量测试）、零真实教师调用、未读 `.env`/密钥、未切代理节点。
`training_eligible=false`、`production_enabled=false`、`formal_export=false` 全程保持。实现者探针与定向测试只计开发证据，不构成核心验收通过；独立复验在 B 之后另派。

## 结论先行

- **CORE06-D01：技术上关闭（开发证据）。** 根因是 `data_factory/l2_reasoner.py::L2Reasoner._projection` 原先把 `initial_facts` 限定为首轮（`"initial_facts are allowed only on the first L2 round"`），而 `data_factory/recursive_runtime.py::RecursiveRuntime._reason` 在恢复轮仍重建并传入授权项目事实。现改为：首轮与恢复/后续轮次统一走版本绑定校验——每个事实必须携带 `binding_ref`，绑定精确匹配当前 `task_id/node_id/graph_revision/node_version/fact_key/fact_value_digest/source_refs`，且 `source_refs` 非空、必须来自当前节点 `L2` 角色与 `node.scope.reads` 命中的持久 route 授权源，源内容中的值与值摘要一致；冲突源直接拒绝而不取首项；首轮路径保持不变。`d01_recovery_positive` 经 `ProductionRuntime` 受守卫入口复刻 T5 形态，终态 `VERIFIED`：等待期兄弟先发布证据，L0 `lookup_status=found` 并唤醒，第二轮 L2 请求同时含 `feedback.kind="gap", fact_value=41` 与版本绑定到 `graph_revision=2/node_version=2` 的 `initial_facts.local_context=41`；原始 wire/Store 工件落盘。
- **CORE06-D02：守卫入口的 OR 根声明/分配/聚合已接通（唯一有效替代口径）；多有效替代的显式选择阻塞已登记，不宣称全面关闭。** `data_factory/node_graph.py::Obligation` 新增 `allocation="pending"`，允许无孩子根声明 `mode="OR"`、`checks` 非空且无 alternatives；`data_factory/l1_decomposer.py::_assign` 在 L1 拆分时把它编译为 `allocation="assigned"` 并要求至少两个唯一替代（`Obligation.__post_init__` 仍拦截单替代 OR）。`data_factory/l2_reasoner.py::_projection` 与 `role_schema.py::_L2_GOAL_V2/l2_input_v2` 向 L2 投影义务 `mode`。守卫入口探针 `d02_or_root_guarded` 实跑：根初始 `allocation=pending`，L1 拆分后为 `assigned` 且 children 为左右两支；左支 `VERIFIED`，右支保持 `WAITING`（无 `EVIDENCE_PUBLISHED`/无 `REJECTED`，不标错误），根回执 `original_obligations=["opaque-duty-7c1e"]`、`root_obligations[0].status="PASS"`、`selected_child=左支`、`contributing_nodes=[左支]`，`composition_contributors("root")=[左支]`。`d02_or_ambiguous_rejected` 证明两个替代都被验证时不会取首项，根被 `"composition requires one verified OR contribution"` 拒绝并落 `UNKNOWN`。**未接通边界：** 多个有效 OR 替代的“责任模型/批准策略显式选择”在现有 `minari.role/2` 中没有已批准的选择字段或凭证面（`SCHEMA_RESPONSIBILITY.md` 仍标注“生效选择的责任及凭证仍随本项待确认”）；本单不新增该协议/策略，登记为后续单/D5 阻塞与备选（新增 L2 选择字段或独立批准策略凭证），故不宣称 D02 全量关闭。
- **CORE06-D03：与 D01/D02 同面，按既有 R-D06 裁决接通（开发证据）。** `data_factory/recursive_production.py::ProductionRuntime._initial_split` 与 `data_factory/recursive_runtime.py::RecursiveRuntime._initial_split` 原先在独立评估四项全真后仍以 `"L1 direct has no trusted atomicity evidence"` 拒绝非原子根。现由 Runtime 基于独立评估工件（`direct_atomicity_assessment`，四项必须全真且绑定当前 task/node/revision/version/contract）签发 `trusted_atomicity` 凭证，记录 `ATOMICITY_ASSESSED → ATOMICITY_CREDENTIAL → DIRECT`，并只在 `l2_reasoner` 闭合、`NodeGraph.with_evidence`、`NodeQueue.complete`、`root_verification.verify_root` 对当前 node version/contract digest 的凭证匹配时允许非原子叶子闭合；无凭证或错凭证仍按原门禁拒绝。`d03_direct_nonatomic_verified` 实跑 `VERIFIED`、单节点、图 revision 1（无新图/节点版本）；`d03_missing_evidence_unknown` 证明 UNKNOWN/单失败准则均不签凭证、不造拆分。真实独立评估者身份/四项逐项证据引用与批准策略仍归 D5/独立复验，未证实。
- **定向双模（常模 + `-O`，串行，仅相关测试）：** 常模 `Ran 134 tests in 926.238s`，`failures=2`；`-O` `Ran 134 tests in 893.374s`，`failures=2`（两模式同项同计数；均为既有登记，非本单引入；本单新增 5 项全部通过）：① `test_t6_failed_child_local_revision_preserves_unaffected_evidence`（③ F-D2-02/⑤ L1-D03 原子撤回旧夹具，FIX3 报告已登记）；② `test_c6_missing_information_remains_unknown_without_authorized_fact`（③ 旧断言 `WAITING != UNKNOWN` 保留）。
- **变异必拒：** 5/5 被指定门禁判红，3/3 合法对照通过；全部临时副本逐字节恢复，`workspace_restored_matches_repo=true`。
- **未验证范围：** 全量 460 常模/`-O`、D1/D2 套件、冻结审计（均按用户 01:57 决定不在本单运行，交 Muse 全量脚本在 B 与独立复验后串行重跑）；真实教师/模型/外部工具/正式生产/训练导出均未运行；D02 多有效替代显式选择与 D03 真实独立评估者策略未验证。**转交：** B 导出接口；ds 独立复验 CA-01/04/05（并复核 D01/D02/D03）；Muse 全量双模重跑；D4 四路对账；D5 前报批试生产额度。

## D01 / D02 / D03 处置表

| 编号 | 现象 / 依据 | 本单处置 | 证据工件 | 结论 |
|---|---|---|---|---|
| CORE06-D01 | `t5_fact_branch` 第二轮 L2 投影被 `initial_facts are allowed only on the first L2 round` 拒绝，终态 `UNKNOWN`；RR:D-03 版本绑定 | 后续轮次允许 `initial_facts`，但必须通过当前版本绑定 + route 角色/读范围授权 + 源值/冲突校验；首轮行为保持 | `runs/core07a-20270102/evidence/d01_recovery_positive/`、`d01_*` | **已关闭（开发证据）** |
| CORE06-D02 | `Obligation` 构造期要求 OR 至少两个 children，根初始图无 children，守卫入口无法表达 OR 根；L3-D14/L3-D07 | 新增 `allocation="pending"` 无孩子 OR 根；L1 拆分分配 >=2 替代为 `assigned`；L2 投影 `mode`；根回执精确原 ID + 唯一有效替代派生；未选分支 WAITING 不计入贡献且不标错误；多有效替代按 L2-D18 拒绝取首项 | `evidence/d02_or_root_guarded/`、`d02_or_ambiguous_rejected/`、`d02_or_component_exclusion/` | **部分接通；多有效显式选择阻塞登记，不宣称全面关闭** |
| CORE06-D03 | 非原子根 + L1 direct + 独立评估四项全真，原仍报 `L1 direct has no trusted atomicity evidence`；R-D06 | 同面修复：Runtime 基于独立评估签发 `trusted_atomicity` 凭证并接通 L2 闭合/图证据/根回执；缺证/失败准则仍 UNKNOWN 不签凭证 | `evidence/d03_direct_nonatomic_verified/`、`d03_missing_evidence_unknown/` | **已按 R-D06 接通（开发证据）**；真实独立评估策略归 D5/复验 |

## 改动清单（本单增量）

- `data_factory/l2_reasoner.py`
  - `L2Reasoner._projection`：移除“仅首轮”拒绝；对所有轮次校验 `initial_facts` 形状、非空 `source_refs`、`binding_ref` 与当前 `task_id/node_id/graph_revision/node_version/fact_key/fact_value_digest/source_refs` 精确匹配、授权源内容值与摘要一致、冲突源拒绝；保留 `initial_facts` 在投影 artifact 与 wire 请求中可查。
  - `L2Reasoner._authorized_fact_sources`：从持久 `recursive_tasks.route_ref → source_inheritance_ref.sources[1:]` 计算当前节点 `L2` 角色且 `resource ∈ node.scope.reads` 的已授权快照集合；缺失 route 时拒绝 `initial_facts`。
  - `L2Reasoner._atomicity_credential` / `submit(..., atomicity_credential_ref=None)` / `_admit`：校验 Runtime 签发的 `trusted_atomicity` 凭证（run/task/node/node_version/contract_digest/四项全真），允许凭证匹配的非原子叶子闭合，并传给 `graph.with_evidence`；无凭证时保持 `CLOSE_NOT_ADMISSIBLE: closure requires an atomic node and a local result`。
- `data_factory/recursive_runtime.py`
  - `_initial_split`（基类）与 `_atomicity_credential`：支持独立评估四项全真时为非原子根签发绑定当前契约/图/节点版本与 `assessment_ref`、`proposal_invocation_id` 的 `trusted_atomicity` 凭证；发出 `ATOMICITY_CREDENTIAL` 与 `DIRECT`。
  - `_current_atomicity_credential_ref` / `_current_atomicity_credential`：按事件与当前节点版本、契约摘要复核当前凭证。
  - `_reason`、`_complete`、`_root_verification_basis`、`_current_root_receipt`：将当前凭证传给 `l2.submit`、`queue.complete`、`verify_root`。
- `data_factory/recursive_production.py`
  - `_initial_split`（受守卫入口）：与基类一致的直接原子性评估凭证签发（四项全真才签，缺失/非全真保持 UNKNOWN/不签）；保留 `assessment_ref` 与 `ATOMICITY_ASSESSED`、`ATOMICITY_CREDENTIAL`、`DIRECT` 事件链。
- `data_factory/node_graph.py`
  - `Obligation` 新增 `allocation: str = "assigned"`（仅允许 `assigned|pending`；`pending` 必须是 `OR` 且无 children；`assigned OR` 仍需 `>=2` children）；`NodeGraph._validate_tree` 拒绝已有孩子的节点保留 pending；`_validate_progress` 忽略未分配 pending 义务；`with_evidence(..., atomicity_credential=None)` + `_atomicity_credential_matches` 接受匹配当前 task/node/version/contract_digest 的 Runtime 凭证；`NodeGraphStore.record_evidence` 透传凭证。
- `data_factory/l1_decomposer.py`
  - `_assign`：拆分接纳把原义务编译为 `children=..., allocation="assigned"`（OR 下限仍由 `Obligation` 校验）；`_graph_diff` 纳入 `allocation` 变化。
- `data_factory/node_queue.py`
  - `record_evidence`、`complete` 新增可选 `atomicity_credential` 透传到 `NodeGraphStore`。
- `data_factory/root_verification.py`
  - `verify_root(..., atomicity_credential=None)` 将凭证用于当前图证据接纳；既有 OR 唯一验证贡献/原 ID 聚合/未选分支排除逻辑保持。
- `data_factory/role_schema.py`
  - `_L2_GOAL_V2` 允许义务项携带 `mode`（`AND|OR`）；`l2_input_v2` 在有值时透传 `mode`（不引入新必填字段，历史投影兼容）。
- 测试：`tests/test_l2_reasoner.py`、`tests/test_l1_decomposer.py`、`tests/test_recursive_production.py` 新增针对性测试；详见“测试改动清单”。
- 报告/工件：`reports/data_factory/CORE07A_RECOVERY_FIX_20270102.md`、`reports/data_factory/runs/core07a-20270102/`（`probe_core07a.py`、`mutate_core07a.py`、`evidence/`、`mutation/`、`probe-normal.log`、`mutation.log`、`targeted-normal.log`、`targeted-optimized.log`）。

## 验收数据（开发证据）

### 受守卫离线探针（`probe_core07a.py`，常模，`probe-normal.log`）

- **10/10 场景通过**，`summary.json`: `passed=10, failed=0, scenario_count=10`；全部使用 `ProductionRuntime`（`guarded_entry=True`, `wire_version=V2`）+ `httpx.MockTransport` + 独立新 Store，零真实教师/网络/.env/密钥调用，未切代理。
- `d01_recovery_positive`：`status="VERIFIED"`；事件计数 `INVOKED=8, TOOL_LOOKUP=1, DOWNSTREAM_L2=1, ROOT_VERIFIED=1, TASK_TERMINAL=1`；缺失支先写 `FAILED_RETRYABLE`（`detail.error="L0_WAITING:l0-request:..."`，队列视图投影 WAITING），独立兄弟 `EVIDENCE_PUBLISHED` 先于 `DOWNSTREAM_L2`；L0 两次调用中第二次 `lookup_status="found"` 且 `observation.fact_value=41`；第二轮 L2 请求 `feedback={"kind":"gap","fact_key":"local_context","fact_value":41}`，`initial_facts.local_context.fact_value=41`，`binding_ref` 对应 `task_id="core07a-d01-recovery"`, `node_id=缺失支`, `graph_revision=2`, `node_version=2`, `fact_key="local_context"`, `fact_value_digest=digest(41)`, 非空 `source_refs`（源工件可读）；两轮 L2 请求及 wire 均无未授权 `secret_fact`；落盘 `evidence/d01_recovery_positive/{result.json,store/index.sqlite,store/artifacts/,core07a-d01-recovery-wire.json}`。
- `d01_unauthorized_fact`：`VERIFIED`；项目缓存 `rate=23` 进入 L2 `initial_facts`，`L1` 角色授权源中的 `secret_fact=99` 不出现在 initial_facts 与任何 wire；`secret_fact_visible=false`。
- `d01_binding_negative`：在 L1 拆分后的 `graph_revision=2` 未闭合子节点上直接调用 `l2.project`：合法当前绑定成功投影；`wrong_task`/`wrong_node`/`stale_revision=1`/`wrong_node_version=1`/`wrong_digest` 全部被 `"initial fact version binding is stale or mismatched"` 拒绝；空 `source_refs` 被 `"initial fact requires source references"` 拒绝。
- `d01_conflict_absent`：两个 L2 授权源 `rate=23/24` 冲突时，投影 initial_facts 为空（`initial_facts={}`），伪造单值/单源绑定被 `"initial fact conflicts with authorized sources"` 拒绝；运行 `VERIFIED`。
- `d01_first_round_rrd03`：首轮 `rrd03_facts` 形态不回归：`VERIFIED`，L2 请求含 `initial_facts.rate=23`、无 `secret_fact`，绑定精确匹配 `task/node/graph_revision=1/node_version=1/digest(23)/source_refs`；伪造 future revision 绑定被 `"initial fact version binding is stale or mismatched"` 拒绝。
- `d02_or_root_guarded`：守卫入口实跑 OR 根：初始根 `Obligation(mode="OR", allocation="pending", children=())`，L1 拆分后 `allocation="assigned"`、children 为左右两支；`VERIFIED`；L2 根投影 `goal.obligations[0].mode="OR"`；根回执 `original_obligations=["opaque-duty-7c1e"]`，`root_obligations[0]` 为 `mode="OR", status="PASS", selected_child=左支, contributing_nodes=[左支]`（`contributing_children` 保留左右两支结构），`composition_contributors("root")=[左支]`；右支 `node_state.status="WAITING", reason="L0_RECOVERY"`，无 `EVIDENCE_PUBLISHED`/无 `REJECTED`，不被标错误。
- `d02_or_ambiguous_rejected`：左右两支都验证后，不取首项：根 `REJECTED reason="composition requires one verified OR contribution"`，`TASK_TERMINAL status="UNKNOWN"`，无 `ROOT_VERIFIED`。
- `d02_or_component_exclusion`（组件对照）：左右两支均有证据、根显式 `choices=((duty,"left"),)` 时，`contributing_nodes=["left"]`、`composition_contributors=["left"]`，未选 `right` 排除；用于与守卫入口互补证明聚合排除规则（非守卫入口替代）。
- `d03_direct_nonatomic_verified`：L1 `direct` + 独立评估四项全真，非原子根 `VERIFIED`；`graph_revision=1`, `nodes=1`（无拆分/无新图版本）；事件含 `ATOMICITY_ASSESSED=1, ATOMICITY_CREDENTIAL=1, DIRECT=1, ROOT_VERIFIED=1`；`trusted_atomicity` 凭证绑定 `task_id/node_id/root/graph_revision=1/node_version=1/contract_digest=digest(asdict(root))`、`assessment_ref`（四项全真、`independent=true`）、`training_eligible=false/production_enabled=false/formal_export=false`。
- `d03_missing_evidence_unknown`：评估 UNKNOWN 时 `ATOMICITY_EVIDENCE_MISSING` + `UNKNOWN`，无 `ATOMICITY_CREDENTIAL`/`DIRECT`/`GRAPH_REVISED`/L2 调用；单项 `bounded_context=false` 时 `ATOMICITY_NOT_ESTABLISHED` + `UNKNOWN`，同样无凭证/无 L2 调用。

### 定向双模（串行；只跑相关 6 个测试模块，未跑全量 460）

| 模式 | 命令（仓库根） | 结果 | 日志 |
|---|---|---|---|
| 常模 | `PYTHONPATH=tests:. .venv-df/bin/python -B -m unittest tests.test_l2_reasoner tests.test_l1_decomposer tests.test_node_graph tests.test_node_queue tests.test_recursive_runtime tests.test_recursive_production -v` | Ran **134**，**132 通过，2 失败，0 错误，0 跳过**，耗时 **926.238s** | `runs/core07a-20270102/targeted-normal.log` |
| `-O` | 同上加 `-O` | Ran **134**，**132 通过，2 失败，0 错误，0 跳过**，耗时 **893.374s**（与常模同项同计数） | `runs/core07a-20270102/targeted-optimized.log` |

**失败逐项归属（均为既有，非本单引入；新增 5 项全部通过，未放宽/未跳过任何旧断言）：**
1. `tests/test_recursive_runtime.py::test_t6_failed_child_local_revision_preserves_unaffected_evidence`：原期望 `VERIFIED`，实际 `UNKNOWN`；本轮 traceback 原因为 `REJECTED reason="trusted atomic node requires authorized withdrawal before decomposition"`（旧夹具原子节点未提供 L1-D03/R-D06 撤回资格）。已在 `reports/data_factory/FIX3_FD201020507_20270101.md` 第37行及 `reports/data_factory/runs/core06-20270102/codex.log`（626/1003 行）登记（③ F-D2-02 / ⑤ L1-D03）。本单未改其断言/夹具。
2. `tests/test_recursive_production.py::ProductionEntryTests.test_c6_missing_information_remains_unknown_without_authorized_fact`：原断言 `runtime.run(task) == "UNKNOWN"`，实际 `'WAITING' != 'UNKNOWN'`；为修复单③ F-D2-01 持久 `ROOT_CLARIFICATION/WAITING` 语义与旧断言冲突，CORE06 复验报告 `preserved_failures.json` 已登记保留，本单未放宽或追认。

### 冻结与边界检查

- `git diff --name-only -- behavior_proto schemas configs data_factory/scorer.py data_factory/adapters/validator.py data_factory/common/schema.py docs/protocol-bir-bcs.md` 输出为空（无冻结 BIR/BCS/Primitive/Validator/coverage 改动）。
- `git diff --check` 退出码 0（已清除新增测试文件尾部多余空行）。
- 生产改动文件 grep `flatten|chain|from_iterable` 零命中；未读 `.env`/密钥；未切代理节点；未暂存、未提交、未推送、未使用 `git add -A`。
- 本单未运行全量 460 双模、D1/D2、过期 `verify_release.py` 与正式冻结审计（按用户 2027-01-02 01:57 指示停⑦，交后续串行重跑）。
- 机器汇总核对：`runs/core07a-20270102/checks.json`（HEAD `3bc5a75ca22ed33306d56786b705cdb2b527d488`、冻结 diff 空、`git_diff_check_exit=0`、探针/变异/定向双模数字）。

## 变异结果（`mutate_core07a.py`，临时源码副本）

`reports/data_factory/runs/core07a-20270102/mutation/mutations.json`：`all_mutations_rejected=true`、`all_bytes_restored=true`、`workspace_restored_matches_repo=true`、`mismatches=[]`；3 个合法对照（`d01_recovery_positive`、`d02_or_root_guarded`、`d03_direct_nonatomic_verified`）均 `legal_control_passed=true`。

| 变异 | 目标文件/符号 | 判红场景 | 实际拒绝 |
|---|---|---|---|
| 恢复第二轮 `initial_facts` 无条件拒绝（D01 复发） | `l2_reasoner.py::_projection` 在 `initial_facts` 校验前重插 `if prev is not None or feedback is not None or change_kind is not None: _reject("initial_facts are allowed only on the first L2 round")` | `d01_recovery_positive` | 退出码 1，探针 `D01 recovery expected VERIFIED, got UNKNOWN` |
| 去掉版本绑定校验放行错版事实 | `l2_reasoner.py::_projection` 仅保留 `isinstance(binding, dict)` 检查 | `d01_binding_negative` | 退出码 1，探针 `wrong_task binding was silently accepted` |
| 未授权事实进入投影 | `recursive_production.py::_initial_facts` 去掉 `L2` 角色与 `node.scope.reads` 过滤（`if False: continue`） | `d01_unauthorized_fact` | 退出码 1，未授权事实被 L2 授权源门禁拒绝，探针 `unauthorized fact control expected VERIFIED, got UNKNOWN` |
| OR 未选分支计入聚合 | `root_verification.py::verify_root` 将 `contributing_nodes` 改为全部 `contributing_children`（不按当前证据过滤） | `d02_or_root_guarded` | 退出码 1，探针 `OR aggregation wrong`（未选右支进入 contributing_nodes） |
| 多有效 OR 取首个替代 | `node_graph.py::contributing_children` 在多个已验证替代时 `return verified[:1]` | `d02_or_ambiguous_rejected` | 退出码 1，探针 `ambiguous OR rejection reason missing`（未按 L2-D18 拒绝） |

每项变异后均恢复目标文件原始字节并逐字节复核，`workspace_restored_matches_repo=true`。

## 对 BIR/BCS 机制的改动

**无 BIR/BCS 机制改动。** 未修改 `behavior_proto/`、`schemas/`、Primitive v0.2、冻结 Validator、认证/证据/coverage 口径；所有新增工件与凭证保持 `training_eligible=false`、`production_enabled=false`、`formal_export=false`。

## 测试改动清单

未删除、跳过或放宽任何既有断言/测试；仅新增回归测试与扩展测试辅助参数的默认值（不改变既有调用语义）：

- `tests/test_l2_reasoner.py`：新增 `test_initial_facts_binding_authorization_and_recovery_rounds`，覆盖首轮+第二轮 `initial_facts` 版本绑定、错 task/node/revision/version/digest 拒绝、未授权源拒绝、冲突源拒绝。
- `tests/test_l1_decomposer.py`：新增 `test_pending_or_root_allocates_two_alternatives`，覆盖 pending OR 根声明、两替代分配为 assigned、单替代仍被 `at least two alternatives` 拒绝。
- `tests/test_recursive_production.py`：新增 `test_initial_facts_recovery_round_projects_version_bound_fact`、`test_direct_nonatomic_requires_full_assessment_for_credential`、`test_or_root_pending_allocation_and_unselected_branch_exclusion`；`ProductionEntryTests.start` 仅增加可选参数 `task_roles=("L1","L2"), node=None`（既有调用默认值不变）。
- 保留未改：`tests/test_recursive_runtime.py::test_t6_failed_child_local_revision_preserves_unaffected_evidence`、`tests/test_recursive_production.py::test_c6_missing_information_remains_unknown_without_authorized_fact`（上述既有失败登记）。

## 未验证范围与转交

- **未在本单运行：** 全量常模/`-O` 460 项、D1/D2 独立套件、现行冻结审计（全量通过时含冻结检查）、真实教师/模型/外部工具/网络/预算、正式导出/训练、`verify_release.py`。用户 2027-01-02 01:57 已停⑦全量测试；本单只交开发证据。
- **交 B：** 导出接口（按 B 单范围）；本单新增 `trusted_atomicity` 凭证/`initial_facts` 恢复投影/OR 根 `allocation` 字段均为内部 Runtime 工件/Graph 快照增量，导出与读回须在 B 与 D4 复核，不得把开发证据当正式训练行。
- **交 ds 独立复验（B 之后）：** CA-01/04/05 原标准与 CORE06-D01 正反例复跑（独立样本、独立 Store、正式入口）；核对 D02 的守卫入口 OR 根唯一有效替代/未选分支 WAITING 与组件显式 choice 对照；核对 D03 凭证签发与缺证拒绝；注意 D02 多有效替代显式选择仍需用户批准新协议/策略，不冒称关闭。
- **交 Muse 脚本：** 全量双模 460 项串行重跑（常模 + `-O`）、D1/D2、现行冻结审计；保留上述 2 项既有失败归属，新增 5 项若在全量中行为不同需回报。
- **交 D4/D5：** D4 四路对账；D5 前报批试生产额度；真实独立评估者/四项逐项证据引用/批准策略（R-D06）、真实 OR 多替代选择权限/凭证（L2-D18）、真实跨版本事实恢复/L0 重绑定、真实多执行器与外部工具仍为未证实，不得用本次离线夹具追认。
