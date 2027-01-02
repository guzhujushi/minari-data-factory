# CORE-10 独立复验报告（CA-01..CA-09）

2027-01-02 · 独立复验者（DeepSeek）· 基线 `3bc5a75` + 工作树修复单①–⑤、A（CORE07A）、B（CORE07B）、C（CORE09C）未提交改动
只验收、不修实现、不改既有测试断言、不暂存/提交/推送；零真实教师/模型调用（全部 `httpx.MockTransport`，配置仅本地读取并把基址设为无效域名）；不读 `.env`/密钥、不切代理节点；未跑全量 460 双模（按本单要求只跑 CA 相关定向双模，常模与 `-O` 串行）。
`training_eligible=false`、`production_enabled=false`、`formal_export=false` 全程保持；`boundary-scan.json` 扫描 3696 个 JSON 工件，非故意负向探针之外无 true 命中（仅 D02 的 `boundary_true` 负例工件与 D03 的 `tampered-training_eligible` 负例 manifest 两处故意置 true）。
本轮工件根（相对仓库根）：`reports/data_factory/runs/core10-20270102/`。上一轮只读沙箱结束后临时工件已丢失；本轮在 workspace-write 环境中按同一独立探针重新生成，未修改实现代码、既有测试或冻结文件。

## 结论先行

**总判定：通过（离线受守卫范围，CA-01..CA-09 全部通过；不签发 P0、正式生产或 CA-10）。** 逐项复验结果为：**通过 9、不通过 0、未证实 0（限定在下列离线范围）**。CORE09C 修复单的 D02/D03/D04/OR 四项均由独立探针复核；CORE08-D01/D02/D03/D04 在本轮关闭。定向双模为 **23 项中 21 通过、2 项既有保留失败**，两项失败原样登记、不追认、未放宽断言；本报告不把定向结果写成测试全绿。

| 门槛 | 判定 | 核心独立取证（`reports/data_factory/runs/core10-20270102/` 下） | 限定/未验证范围 |
|---|---|---|---|
| CA-01 入口与终态 | **通过（离线受守卫范围）** | T1 三类直入均 VERIFIED 且不强走 L1；L0 lookup `INTERACTION_DONE`、stop `STOPPED`；T2–T8 终态与工作状态区分；`probe_core10.py::t1_*..t8_*`、`stats.json::ca04` | 真实教师/真实用户入口、正式生产入口 |
| CA-02 形状与语义 | **通过（离线受守卫范围）** | 成功图分母 42（VERIFIED 39 + INTERACTION_DONE 3），12 形状，最大频率 17/42=40.48%，节点/深度/边总体方差 2.0068/0.61/0.7851；全部尝试 62，12 形状，最大 31/62=50.00%；预注册语义 10/10；`summarize_core10.py::ca02_stats`、`stats.json::ca02` | 真实模型结构分布、长尾跨语言形状 |
| CA-03 自主结构因果 | **通过（离线受守卫范围）** | L1 2/3 配对节点 3 vs 4、L2 1/2 配对节点 3 vs 4，`audit_provenance` 误差均为空；T3 深度 3、端口链 3 边、2 次 L2 propose；T4 深度差 2 且浅支先关闭；T6 修订 revision 3、健康兄弟保留；`evidence/ca03_*` | 真实模型提案、复杂多级/OR 拓扑 |
| CA-04 动态状态与反馈 | **通过（离线受守卫范围）** | 62 任务、状态/转移/驻留/角色轮次统计；8 组反事实全部成立；T5 等待中兄弟推进、T6 L3 回流 L2、T7 预算/无进展、T8 重启/响应矩阵；`stats.json::ca04` | 真实模型时延、真实故障时序 |
| CA-05 状态、权限和预算完整性 | **通过（T5/T7/T8 离线范围）** | 标记隔离 0 泄漏、排除身份/缺角色 0 新 wire、计量对账一致、等待/重启/过期/跨任务/重复拒绝；`evidence/ca05_permission_markers`、`t5_*`、`t7_*`、`t8_*` | 真实工具/用户撤权、多执行器与外部服务 |
| CA-06 语义与独立验证 | **通过（离线受守卫范围）** | 冻结校验/授权 Primitive/Typed Hole/组合写冲突/输出绑定篡改/越权写/coverage 原口径通过；D02 凭证全字段与三处门禁通过；`evidence/ca06_semantics`、`d02_credential_binding` | 真实 BIR/BCS 产出、G4 准入、全局最终验收 |
| CA-07 角色监督与消费 | **通过（离线隔离读回范围）** | 受守卫角色行/审计行分离、逐角色对账、隔离预览精确摘要读回、formal 拒绝、行/包/outcome/重复/缺历史/审计冒名/合成正例对照；D03 NOT_RUN 与 D04 manifest 篡改全部拒绝；LineageRegistry 跨 root/语言同组、冲突与篡改读回通过；`evidence/ca07_*`、`d03_d04_export_gates` | 正式训练消费/训练效果、真实授权服务、外部 benchmark/保留集、旧 row_kind 到目标枚举迁移 |
| CA-08 四路对账 | **通过（离线受守卫范围）** | 62 任务、213 次调用、62 个受守卫诊断/角色包读回、0 未解释误差；1 次中断调用与 1 次预算前未发送调用有理由；依赖工件、原始请求/响应、决策、轮次、工单、Store 重放逐实体核对；`stats.json::ca08` | 真实网络鉴权、正式消费者与历史正式包 |
| CA-09 反例与独立复核 | **通过** | 临时副本 13 项变异（4 项原标准必拒 + 9 项本轮重点门禁）全部判红；合法基线整包探针 returncode=0；逐字节恢复、workspace 与仓库目标文件一致、仓库未变；`mutation/mutations.json` | 不证明实现本身对所有对抗环境安全；真实环境变异另论 |

**重点修复闭合摘要（独立实测，不引用实现者结论）：**

1. **D02 / CORE08-D02：关闭。** 受守卫入口四项全真 → 独立评估 + Runtime 凭证 → `VERIFIED`；缺证与单项失败 → `UNKNOWN + ATOMICITY_EVIDENCE_MISSING / ATOMICITY_NOT_ESTABLISHED`，不签凭证、不拆分、不调 L2。用 NodeGraphStore 载入的 run-bound 图复核：11 类错配凭证（错 run/task/node/version/graph_revision/contract_digest、失败准则、缺 run_id/assessment_ref/invocation、边界 true）在 `NodeGraph.with_evidence`、`verify_root`、`L2Reasoner._atomicity_credential` 三处全部拒绝；无 run 绑定裸图拒绝。结论定位：`data_factory/node_graph.py::atomicity_credential_errors`（`"graph lacks a run binding"`、`"credential run_id mismatch"`、`"credential graph_revision mismatch"`）、`NodeGraph.with_evidence`（`requires_credential and not self._atomicity_credential_matches(...)`）、`data_factory/root_verification.py::verify_root`（`"atomicity credential is stale or mismatched"`）、`data_factory/l2_reasoner.py::L2Reasoner._atomicity_credential`（`_reject("atomicity credential is stale or mismatched")`）。边界：NodeGraph 无 Store，不能读评估工件内容；篡改评估工件内容被 `verify_root` 与 L2 拒绝，`with_evidence` 只验字段/引用（见未验证边界）。
2. **D03 / CORE08-D03：关闭。** `leak_check.status="NOT_RUN"` 包（带/不带 `forbidden_tokens`）消费均拒绝、零可消费行；即使去掉 `consumable` 标记并重算 `bundle_id`，消费端仍以 `"guarded role export leak_check is not PASS"` 拒绝；正常 PASS 包精确摘要读回不回归，`formal_training` 的消费 0 行且导出抛 `PermissionError("FORMAL_TRAINING_NOT_ADMITTED")`。结论定位：`data_factory/node_export.py::export_guarded_role_supervision`（`**({"non_consumable_reason": "leak_check_not_run"} ...)`、`"consumable": leak.get("status") == "PASS"`）、`consume_guarded_role_supervision`（`if manifest.get("consumable") is False`、`if not isinstance(leak, dict) or leak.get("status") != "PASS"`）。
3. **D04 / CORE08-D04：关闭。** 正常 PASS 包（1 行）`store_replayed=True` 精确读回；19 类 manifest 单项篡改（含 `bundle_id`、`layer_counts`、`label_counts`、`formal_admission`、`formal_training_admitted`、边界、`row_count`/`exclusion_count`/`call_count`、`reconciliation`、`leak_check`、`decision_evidence_counts`、`groups`/`lineage`/`files`/`receipt_digest`、`export_scope`）全部拒绝；行 outcome 篡改重算文件摘要后仍被行校验拒绝。结论定位：`node_export.py::consume_guarded_role_supervision`（`"guarded role export bundle_id mismatch"`、`"guarded role export layer counts mismatch"`、`"guarded role export formal admission is not closed"`、`"guarded role export differs from read-only Store"`）。
4. **OR 双 VERIFIED：关闭。** 唯一合法候选由 Runtime 确定性选择，凭证归属 `runtime`；无依据双 VERIFIED 安全停止 `STRATEGY_UNCOVERED`（非 FAIL/UNKNOWN、不取首项、不随机、0 持久化凭证）；注入 L1/L2 决策记对应归属证据；资源策略齐备时按 `min_cost_then_latency_then_node_id` 确定性选择，缺字段 `STRATEGY_UNCOVERED`；非法候选、旧图/节点版本/义务/候选集/已选集合凭证全部拒绝且不改绑。结论定位：`data_factory/or_selection.py::POLICY_REGISTRY`（`"model.quality_score_assist" ... "implemented": False`）、`resolve_selection`（`STRATEGY_UNCOVERED_STATUS`）、`_credential`（`"role_supervision_row": False, "training_supervision": False`）、`validate_selection_credential`（`"or selection credential candidate set changed"` 等）；`recursive_runtime.py::RecursiveRuntime._resolve_or_selections` 与 `step` 的 `OR_SELECTION_STRATEGY_UNCOVERED`/`OR_SELECTION_REJECTED` 分支。工程质量评分辅助仅接口/登记，未接通，如实记策略未覆盖。

**缺陷登记。** 本轮新增实现反证缺陷：**0**；CORE08-D01/D02/D03/D04 已由独立探针复核关闭。两项既有测试失败原样登记、不追认（见下）。未验证项不写成已通过，集中列于“未验证范围”。

## 复验对象、独立性与边界

- **标准真源：** `docs/research/CORE_ACCEPTANCE.md`（CA-01..CA-09 原标准）、`docs/research/CORE_INVARIANTS.md`；CORE09C 修复报告仅作定位线索，不作通过依据。
- **独立样本与装置：** 本轮在 `probe_core10.py` 中自建 42 个受守卫场景（T1–T8、D01–D04、OR、CA-03/05/06/07/08/09 支撑探针），使用全新 `core10-*` 任务/节点/数值/标记，全部通过 `ProductionRuntime.start/run/respond`（`guarded_entry=True`，`minari.role/2`）、每场景独立 `Store` 与 `httpx.MockTransport` 假教师；由 `core10_harness.py` 提供审查者检查器/授权与独立证明工件。共 **62 个任务、213 次受守卫调用**（含 1 次中断调用、1 次预算前未发送调用）。
- **独立结果目录：** `evidence/summary.json` 记录 42/42 场景探针完成（`ok=true`）；各场景原始 `store/index.sqlite`、`wire.json`、`wire-map.json`、`result.json`、导出包与 `ca08-exports` 保留在目录内；`stats.json` 由 `summarize_core10.py` 从原始 Store 重算；`mutation/mutations.json` 与 `mutation/cases/<name>/result.json` 保留变异结果。
- **零真实调用：** `configs/data_factory.json` 只读载入，`base_url` 改为 `https://core10.invalid/v1`；无学生/教师真实网络请求；未读取 `.env` 或密钥；未切代理。

## 重跑一致性登记

上一轮只读沙箱中的临时工件在会话环境重置后丢失，本轮使用同一独立探针重建并重跑。重跑后：42/42 探针场景、62 任务、213 次调用、CA-02 42/12/10-of-10、CA-08 0 误差、13/13 变异判红、定向 23 项 21 通过/2 失败均与上一轮一致；唯一差异是定向双模墙钟耗时（上一轮临时区 3.183s/3.189s，本轮落盘环境 232.402s/251.367s），计数与失败项相同，不因此改判或放宽容忍标准；本报告采用本轮实际落盘日志的耗时。

## CA-01..CA-09 逐项独立取证

### CA-01 入口与终态 — 通过（离线受守卫范围）

- T1 三类直入：`t1_l2_direct` `VERIFIED`、角色 `["L2"]`、1 节点；`t1_l1_direct` `VERIFIED`、角色 `["L1","L2"]`、记录 `DIRECT`、1 节点；`t1_l3_direct` `VERIFIED`、角色 `["L3"]`、1 节点，均未强走无关层。
- L0：`t1_l0_lookup` `INTERACTION_DONE`（`ROOT_RECOVERY_LOOKUP/DECISION/INTERACTION_RECORDED/TASK_TERMINAL`）；`t1_l0_stop` `STOPPED`；`t5_clarify_resume` 与 `t8_response_matrix` 首轮 `WAITING`，恢复后分别 `VERIFIED`/`INTERACTION_DONE`。
- 终态区分：`stats.json::ca04.terminal_statuses` 为 `VERIFIED=39, UNKNOWN=11, INTERACTION_DONE=3, STOPPED_BUDGET=2, STOPPED=1, STOPPED_NO_PROGRESS=1, FAIL=1, INTERRUPTED=1, STRATEGY_UNCOVERED=2, ACTIVE=1`。`t6_business_fail` 的独立检查 FAIL 后无 `EVIDENCE_PUBLISHED`；`t6_typed_hole` 为 `UNKNOWN` 且有 `TYPED_HOLE`；`t7_budget_low` 为 `STOPPED_BUDGET`；`t8_restart_interrupted_sibling` 为 `INTERRUPTED`。每个场景的入场/决策/验证/终态事件见各 `result.json` 与原始 Store；入口/调度实现符号：`data_factory/recursive_production.py::ProductionRuntime.start/run/respond`、`data_factory/recursive_runtime.py::RecursiveRuntime.step`。

### CA-02 形状与语义 — 通过（离线受守卫范围）

**方法：** `summarize_core10.py::shape_code/graph_metrics/ca02_stats` 从各独立 Store 的最新 `node_graph_revisions.snapshot` 去除工单/角色/attempt/纯包装，仅保留真实节点、父子边与端口依赖边，忽略 id/文案/语言，求同构规范形状；预注册 10 条 T1–T4 语义性质，逐条对照原始 `result.json`。

**数字：**

- 成功图分母 **42**（39 `VERIFIED` + 3 `INTERACTION_DONE`）：12 个规范形状，最大形状频率 **17/42=40.48%**；节点数/最大深度/端口边数总体方差 **2.0068 / 0.61 / 0.7851**。
- 全部尝试分母 **62**：12 个形状，最大形状频率 **31/62=50.00%**，节点/深度/边方差 **1.7804 / 0.5276 / 0.5528**。
- 语义对照命中 **10/10**（`stats.json::ca02.semantic_properties`）：T1 四类直入/交互；T2 两分支实际聚合消费 `left_in=3, right_in=4` 与改写对照同形、同义务（`5/6`）；T3 深度/三边链/两次 L2 propose 与删除中间依赖对照（2 节点、深度 1、0 端口边）；T4 浅支深度 1、复杂支深度 3、差 2 且浅支先关闭；T1–T4 至少 3 形状且节点/深度方差非零。
- 原始证据：`evidence/t1_*`、`t2_two_branch`、`t2_two_branch_rewrite`、`t3_deep_chain`、`t3_no_intermediate`、`t4_uneven_branches` 的 `result.json` 与 Store；汇总 `stats.json::ca02`。

### CA-03 自主结构因果 — 通过（离线受守卫范围）

- `evidence/ca03_l1_pair/result.json`：仅改变审查脚本 L1 提案，2/3 子契约对应最终图节点 3 vs 4，双向 `audit_provenance` 均为 `errors=[]`；`ca03_l2_pair`：L2 1/2 子契约对应节点 3 vs 4，`errors=[]`。
- `evidence/t3_deep_chain/result.json`：7 节点、终节点根距 3、最长端口依赖链 3 边、2 次 L2 `DECISION action=propose` 均早于对应 `GRAPH_REVISED`；`t4_uneven_branches`：浅支深度 1、复杂支深度 3，浅支 `EVIDENCE_PUBLISHED` 索引 22 早于深支 L2 propose 索引 32/44。
- `evidence/t6_contract_revision/result.json`：2 次 L1 调用、图 revision 3、健康兄弟节点版本/证据保留（`healthy_preserved=true`），原始 L1 `split.append` 的 goal 精确等于新增 `Atomic Core10 revised leaf`。
- 静态自查：`pilot-name-grep.txt` 对 12 个核心生产文件（`node_graph/node_export/recursive_runtime/recursive_production/l1_decomposer/l2_reasoner/l3_composition/or_selection/root_verification/lineage_registry/role_schema/failure_attribution`）无 `flatten/from_iterable/chain` 命中，未发现按题号/目录/角色/端口数/静态类目锁定唯一业务拓扑；实现符号：`data_factory/role_schema.py::decomposition_proposal`、`data_factory/l1_decomposer.py::L1Decomposer.submit`、`data_factory/l2_reasoner.py::L2Reasoner.submit`。

### CA-04 动态状态与反馈 — 通过（离线受守卫范围）

**统计分母：** 62 个任务；`stats.json::ca04`：终态分布见 CA-01；队列状态进入次数 `READY=141, CLAIMED=179, WAITING=72, DONE=114, VERIFIED=108, STALE_REQUEUED=38, STATE_UPDATED=7, FAILED_TERMINAL=11, INTERRUPTED=1`；状态转移 22 类、驻留统计完整（如 `WAITING->READY=46, mean=0.0112s`；`CLAIMED->WAITING=50, mean=0.0281s`）；角色 `INVOKED: L0=20, L1=36, L2=147, L3=10`；轮次 `L1=32, L2=135, L3=8`；重试 55；独立候选 `C4_CANDIDATE=3`；反馈 `decomposition_change=8, feedback=37, gap=5, independent_failure=5`。

**8 组反事实（全部 true）：**

- T5 事实恢复 `evidence/t5_fact_recovery/result.json`：独立兄弟发布索引 22 < 缺失支 `DOWNSTREAM_L2` 索引 55 < 依赖支发布索引 80；第二轮 L2 请求含 `feedback={"kind":"gap","fact_key":"local_context","fact_value":58}` 与版本绑定 `initial_facts.local_context`（`task_id/core10-t5-fact-recovery, node_id, graph_revision=2, node_version=2, fact_value_digest, source_refs` 逐项核对）；L1-only 未授权事实未进入 L2/wire；`queue_wait_event` 存在。
- T5 澄清恢复 `evidence/t5_clarify_resume/result.json`：首轮 `WAITING`，独立兄弟 `VERIFIED`、依赖支 `WAITING`；L0-only 权限源被拒（`clarification source is outside current role permissions`），有效 L0+L2 源恢复为 `VERIFIED`。
- T6 L3 失败回流 `evidence/t6_l3_failure_rework/result.json`：L2 2 轮、L3 1 轮，第二轮 L2 反馈为 `{"kind":"independent_failure","observed":4,"check_code":"implementation_check"}`；`l3_comp_flows` 记录 `L2 OPEN`，无 Oracle 标记泄漏。
- T6 契约修订 `evidence/t6_contract_revision/result.json`：见 CA-03，健康兄弟保留。
- T7 低/够预算 `evidence/t7_budget_low`（`STOPPED_BUDGET`，2 次 wire）与 `t7_budget_enough`（`VERIFIED`，4 次 wire）；`t7_no_progress`（`STOPPED_NO_PROGRESS`，4 次 wire）。
- T8 重启与响应矩阵：`t8_restart_interrupted_sibling` 中断前 1 `CLAIMED`+1 `READY`，重启后分别 `FAILED_TERMINAL`/`VERIFIED`、最终 `INTERRUPTED`、wire=2、持久保留 5 条 reservation；`t8_response_matrix` 两任务均 `INTERACTION_DONE`，跨任务/错绑定/重复均拒绝，过期请求被拒并落 `STOPPED_BUDGET`（0 response 行）。

**代码定位：** `data_factory/node_queue.py::NodeQueue.claim/events`、`data_factory/node_rounds.py::NodeRounds`、`data_factory/recursive_runtime.py::RecursiveRuntime.step`（按可执行状态/等待/恢复调度）；`recursive_production.py::ProductionRuntime.run/respond`。

### CA-05 状态、权限和预算完整性 — 通过（T5/T7/T8 离线范围）

- `evidence/ca05_permission_markers/result.json`：独立检查 oracle、泄漏标记、兄弟标记、未来工件标记、错角色/错资源授权标记在所有角色请求、wire、诊断导出、受守卫角色包中 0 命中（`leak_hits=[]`、`export_marker_scan="clean"`、`role_view_marker_scan="clean"`）。
- 排除身份在 dispatch 前拒绝（`source is excluded or license permission is unresolved`），无新 wire；缺 L2 角色授权任务终态 `UNKNOWN` 且无新 wire；上报 usage 与估计 metering 分别记录（reported `token_source=response, budget_tokens=30`；estimated `token_source=estimated, provider_usage=null, budget_tokens=112`），`node_round_metering` 与 `node_round_task_budgets` 对账为 6 行/262 tokens。
- T5/T7/T8 分别覆盖最小投影、先工件后 L0、精确恢复、预算继承与越限停止、重启在途隔离与重新结算、跨任务/错绑定/重复/过期响应拒绝；原始证据见 `t5_*`、`t7_*`、`t8_*` 的 `wire.json`/`result.json` 与 Store。实现定位：`recursive_runtime.py::_project_teacher`、`l2_reasoner.py::_projection`、`recursive_production.py::_root_interaction/respond`。

### CA-06 语义与独立验证 — 通过（离线受守卫范围）

- 结构化/非结构化拦截：文本行为被 `PROTOCOL_SCHEMA` 拒绝且未进语义校验（`UNKNOWN`）；空冻结 `{"bir":{},"bcs":{}}` 被拒并 `UNKNOWN`；`evidence/ca06_semantics/result.json::text/malformed`。
- 合法 Primitive 候选：`int.absolute` 在审查者显式 allowlist/projector 下语义通过，有效视图绑定 `int.absolute` 且 provider_revision=1；冻结校验报告 `enter_behavior="PASS"`、`workspace_commit="PASS"`（`final_acceptance="UNKNOWN"` 是冻结校验器该阶段的既有状态，未把它冒充全局最终验收）；未授权候选（无 allowlist）`UNKNOWN` 且无发布；实现位置 `data_factory/l2_reasoner.py::_validate_primitives`、`data_factory/layered_harness.py`（冻结校验器）。
- 组合：合法双 L3 组合生成 1 个 order、`wiring_verified=true`、终态 `VERIFIED`；同写区冲突 `UNKNOWN`、0 个 order、`COMPOSITION_REJECTED`、根 L2 调用 0；输出绑定篡改与越权写均 `UNKNOWN` 且无 `EVIDENCE_PUBLISHED`。
- Typed Hole：`t6_typed_hole` `UNKNOWN`、`TYPED_HOLE` 1 次、无发布；D02 独立评估凭证绑定三处门禁通过（详见下节）。
- 覆盖口径：`scorer.features` 半覆盖 `0.5`/全覆盖 `1.0`，`scorer.VERSION="lexicographic-0.1"` 未变；`evidence/ca06_semantics/result.json::scorer_coverage`。

### CA-07 角色监督与消费 — 通过（离线隔离读回范围）

- `evidence/ca07_role_view/result.json`：多角色受守卫任务 `VERIFIED`，`INVOKED` 与保留行按角色严格对账：`L0=2, L1=1, L2=5, L3=2`（共 10 行），`audit-rows` 10 行、receipt calls 10；每行 `outcome.positive_candidate=false`、`supervision.eligible=false`、`loss_policy.loss_applicable=false`、`source_inheritance.training_prohibited=true`（离线预览不伪作正监督）；L3 FAIL/PASS 行均保留，L0/L2 多轮/恢复行存在。
- 精确摘要读回 `consume_guarded_role_supervision`：`row_count=10, positive_count=0, training_positive_count=0, store_replayed=True, review_only=True`；错误摘要/缺血缘/缺 usage 历史均 0 正例且给 `preview_review_not_authorized`/`lineage_history_unverified`；包行篡改报 `guarded role export file digest mismatch: rows.jsonl`；重复 export_id、审计行、改名审计行全部拒绝；合成合法正例仅在隔离预览计 1、正式范围计 0。正式消费给 5 类拒绝（`FORMAL_TRAINING_NOT_ADMITTED/quarantined/review_only_forbidden/source_training_prohibited/training_ineligible`）；正式导出被 `PermissionError` 拒绝且目标不存在；配置泄漏标记导出直接拒绝且不建目标。
- 血缘账本 `evidence/ca07_lineage_registry/result.json`：同一 source/family 跨 root/语言（Python/Chinese）同 `group_id`，group_basis 语言元数据完整；3 类冲突（`same_component_train_to_test`、`cross_split_component_merge`、`trained_family_to_test`）全部记录拒绝；缺历史/未登记 usage fail-closed；`tasks/evidence_ref`、`usages/split`、`events/payload`、`meta/state_digest` 四类 SQLite 篡改读回均报 `lineage_registry_integrity_error`。
- D03/D04 专项：见下节；NOT_RUN 与 19 类 manifest 篡改+行篡改全部拒绝，正常 PASS 包不回归。实现定位：`data_factory/node_export.py::export_guarded_role_supervision/consume_guarded_role_supervision/validate_node_row`、`data_factory/lineage_registry.py::LineageRegistry.readback`、`data_factory/node_export.py::group_id_for`。

### CA-08 四路对账 — 通过（离线受守卫范围）

- `stats.json::ca08`：**62 个任务、213 次调用、62 个受守卫导出/读回成功、0 个未解释误差**；1 次中断调用（有 `HTTP_STARTED/SETTLED outcome=INTERRUPTED` 理由）、1 次预算前未发送调用（无 `HTTP_STARTED`/无返回，预算停止理由）。
- `summarize_core10.py::audit_four_way` 对每个 Store 任务逐项核对：原始 `INVOKED` 请求与 `wire.json` 可见输入精确相等；`raw_ref` 的 request/response 与 wire 及 `RETURNED`/`DECISION` 相符；`candidate_id`、`adapted_ref`、角色、`node_round_items`、`node_queue_work` 绑定；每个 `DISPATCH` 恰好一次 `SETTLED`；依赖生产者输出引用被消费者请求 `dependencies[in_port]` 实际消费；每个受守卫任务都有诊断/角色包 Store 重放读回，训练正/负计数为 0。
- D04 交叉一致性与 OR `decision_evidence` 计数/归属在消费端复核（见下节）；实体级无孤儿、重复、串版或虚增。实现定位：`data_factory/recursive_runtime.py::_event/_call/_root_verification_basis`、`node_export.py::build_guarded_role_view/export_recursive_diagnostics/read_guarded_export`。

### CA-09 反例与独立复核 — 通过

临时副本（`/dev/shm` 唯一前缀目录，仓库本身未改）上执行 **13 项**变异：4 项原标准必拒 + 9 项本轮重点门禁；每项先跑合法基线对照（整包探针 returncode=0），再注入、运行指定场景并判红、逐字节恢复、比对仓库源文件；最终 workspace 与仓库目标文件全等、仓库未变、临时目录清理。详见下节与 `mutation/mutations.json`。

## D02 / D03 / D04 / OR 重点复核明细

### D02 原子凭证全字段绑定（CORE08-D02）

- **正向受守卫入口：** `evidence/d02_credential_binding/result.json`：`status="VERIFIED"`、单业务节点、图 revision=1、`run_id="core10-d02_credential_binding"`、`ATOMICITY_ASSESSED→ATOMICITY_CREDENTIAL→DIRECT→ROOT_VERIFIED`；凭证绑定 run/task/node/node_version=1/graph_revision=1/contract_digest/四项全真/assessment_ref/proposal_invocation_id，三边界均 false；独立评估 `kind=direct_atomicity_assessment, independent=true` 且带 `run_id`。
- **缺证/单项失败控制：** `d02_credential_binding/result.json::controls`：`missing` 为 `UNKNOWN` + `ATOMICITY_EVIDENCE_MISSING`；`one_false` 为 `UNKNOWN` + `ATOMICITY_NOT_ESTABLISHED`；均无 `ATOMICITY_CREDENTIAL`/`DIRECT`/`GRAPH_REVISED`/L2 `INVOKED`。
- **三处门禁（Store 载入图，带 run_id）：** `gates` 中 `valid` 三处均 accepted=true；`wrong_run, wrong_task, wrong_node, wrong_node_version, wrong_graph_revision=99, wrong_contract_digest, failed_criterion, missing_run_id, missing_assessment_ref, missing_invocation, boundary_true` 共 11 类，`NodeGraph.with_evidence`、`verify_root`、`L2Reasoner._atomicity_credential` 全部 accepted=false。裸 `NodeGraph(...)` 无 run_id 时 `with_evidence` 报 `node needs decomposition or independent verification conditions`、`verify_root` 报 `atomicity credential is stale or mismatched`，均 fail-closed。
- **评估工件内容篡改：** 将评估工件 `graph_revision` 改为 77 并放进凭证 `assessment_ref`：`verify_root` 报 `atomicity assessment is stale or mismatched`、L2 报 `atomicity credential is stale or mismatched`；`NodeGraph.with_evidence` 因接口无 Store reader 仅校验引用字段（`accepted=true`），属 C 修复报告已披露的组件边界，不构成三处错配字段门禁失败，但不得据此宣称单靠 NodeGraph 可验证评估内容。
- **符号/原文：** `node_graph.py::atomicity_credential_errors`（`"graph lacks a run binding"`、`"credential run_id mismatch"`、`"credential graph_revision mismatch"`）；`NodeGraph.with_evidence`（`requires_credential and not self._atomicity_credential_matches(...)->ValueError("node needs decomposition or independent verification conditions")`）；`root_verification.py::verify_root`（`"atomicity credential is stale or mismatched"`、`"atomicity assessment is stale or mismatched"`）；`l2_reasoner.py::_atomicity_credential`；`recursive_runtime.py::_atomicity_credential/_current_atomicity_credential`。

### D03 NOT_RUN 包消费拒绝（CORE08-D03）

- `evidence/d03_d04_export_gates/result.json`：正常 PASS 包导出与消费精确读回 `row_count=1, positive_count=0, review_rows=1, store_replayed=true, review_only=true`；`formal_training` 消费 `positive_count=0`，5 类拒绝原因均出现（`FORMAL_TRAINING_NOT_ADMITTED` 等）；formal 导出抛 `PermissionError` 且不落目录。
- NOT_RUN 包：`not_run_manifest.leak_check.status="NOT_RUN"`、`consumable=false`、`non_consumable_reason="leak_check_not_run"`；`not_run_probes.without_tokens` 与 `with_tokens` 均 `consume_accepted=false, error="guarded role export is explicitly non-consumable"`（零可消费行）。
- 绕过检查：复制 NOT_RUN 包、去掉 `consumable` 标记、改 `leak_check.status="NOT_RUN"` 并重算 `bundle_id` 后，带/不带 tokens 仍均 `consume_accepted=false, error="guarded role export leak_check is not PASS"`；证明消费端不依赖导出端标记，始终要求 `leak_check.status=="PASS"` 与计数/证据。
- 符号/原文：`node_export.py::export_guarded_role_supervision` 写 `"consumable": leak.get("status") == "PASS"` 与 `"non_consumable_reason": "leak_check_not_run"`；`consume_guarded_role_supervision` 先拒 `consumable is False`，再拒 `leak_check is not PASS`/`checked_rows != len(rows)`。

### D04 manifest 篡改交叉一致性（CORE08-D04）

- 正常包不回归：`d03_d04_export_gates/result.json::normal_readback` 与末尾 `final_readback_row_count=1`。
- manifest 19 类单项篡改（除 `bundle_id` 外均按测试方式重算 `bundle_id`，验证非仅靠 bundle 自摘要）全部 `consume_accepted=false`：`layer_counts` → `layer counts mismatch`；`label_counts` → `label counts mismatch`；`bundle_id` → `bundle_id mismatch`；`formal_admission` → `formal admission is not closed`；`formal_training_admitted` → `formal boundary mismatch`；`training_eligible` → `boundary violation`；`row_count/exclusion_count/call_count` → 行/调用计数不匹配；`reconciliation*` → `reconciliation cross-check failed/not ok`；`leak_not_run/checked_rows` → leak 门禁；`decision_evidence_counts` → `decision evidence counts mismatch`；`groups/lineage_group/files_rows/receipt_digest/export_scope` 均拒。
- 行篡改：改 `rows.jsonl` 首行 `outcome.business_status="TAMPERED"`、同步改 `manifest.files["rows.jsonl"]` 并重算 `bundle_id` 后，消费端报 `guarded role row 0 invalid: ['row_digest_mismatch']`。
- 符号/原文：`node_export.py::consume_guarded_role_supervision` 的 `bundle_id != digest(bundle_body)`、按行重算 `layer_counts/label_counts`、`group_plan(rows) != manifest.get("groups")`、`reconciliation cross-check`、`guarded role export differs from read-only Store`；`validate_node_row` 逐行校验 digest/outcome/evidence。

### OR 多替代选择机制（2027-01-02 裁决口径）

- **唯一合法 Runtime 选择：** `evidence/d02_or_unique/result.json`：终态 `VERIFIED`；OR 义务原 ID `core10-duty-opaque-unique-6f31`；凭证 `decided_by/decision_owner="runtime"`、`policy="runtime.unique_legal_candidate"`、`decision_evidence_kind="runtime_decision"`、`role_supervision_row=false`、`training_supervision=false`；根回执 `selected_child=左支`、`contributing_nodes=[左支]`、`contributing_children` 保留两支；`composition_contributors` 仅左支；未选右支 `WAITING`、无 REJECTED/无 EVIDENCE_PUBLISHED；角色导出 `decision_evidence_counts={"runtime":1,"L1":0,"L2":0}`、L1 行数=1 等于 L1 INVOKED=1（不伪造 L1 监督行）、右支行为 `quarantine`/非正监督；精确读回 4 行成功。
- **无依据安全停止：** `evidence/or_strategy_uncovered/result.json`：双分支均 `VERIFIED`，任务终态 `STRATEGY_UNCOVERED`（不是 FAIL/UNKNOWN），事件 `OR_SELECTION_STRATEGY_UNCOVERED` 1 次、候选 2 个、`status="STRATEGY_UNCOVERED"`、`uncovered_tiers=[{"tier":"model_score_assist","policy":"model.quality_score_assist","implemented":false}]`；无 `OR_SELECTION/ROOT_VERIFIED/REJECTED`、根无证据、`recursive_or_selections` 0 行、无 FAILED_TERMINAL；component `resolve_selection` 重复两次同返回 `STRATEGY_UNCOVERED`、credential=null、同 candidate_set_digest（确定性、不取首项/不随机）。
- **注入 L1 决策：** `evidence/or_injected_l1/result.json`：`decided_by/owner="L1"`、`decision_evidence_kind="L1_role_decision_evidence"`、`policy="L1.global_tradeoff_decision"`、`basis.decision_ref` 精确绑定→`VERIFIED`；`decision_evidence_counts={"runtime":0,"L1":1,"L2":0}`、条目 role/training supervision 均 false；L1 实际 INVOKED=1、L1 行=1（无额外 L1 监督行）；两替代均 VERIFIED、未选不标 REJECTED；读回成功。
- **注入 L2 决策：** `evidence/or_injected_l2/result.json`：`L2`/`L2.local_behavior_decision`/`L2_role_decision_evidence`→`VERIFIED`；计数 `{"runtime":0,"L1":0,"L2":1}`；同样无伪 L1 行。
- **失效与禁止改绑：** 两个注入场景分别对 10 类变化全部拒绝：图 revision、候选集（去一支证据）、被选节点版本、根节点版本、义务 requirement、义务 children、selected 改换、unselected 改换、run_id、决策 owner 错配；每场景旧凭证持久化 1 行、按新 revision 读取为 0 行、按候选集变化读取不返回旧选择；`verify_root` 缺选择凭证报 `root verification OR selection credential is missing`、篡改选择凭证被拒、有效凭证返回 `VERIFIED`。
- **资源策略：** `evidence/or_resource_policy/result.json`：cost/latency 齐备（4/1 vs 2/3）选成本更低支（cost=2）且策略 `runtime.resource_policy`、规则 `min_cost_then_latency_then_node_id`；同成本/延迟（5/2 vs 5/2）按 node_id 字典序确定性选择；直接 `resolve_selection` 两次返回相同凭证；`or_resource_incomplete` 缺 `latency` → `STRATEGY_UNCOVERED`、0 凭证。
- **非法候选：** `evidence/or_illegal_decision/result.json`：注入选 `node:missing` → 任务 `UNKNOWN`、`OR_SELECTION_REJECTED`、0 持久化凭证；组件四类非法决策（缺候选、空依据、坏 owner、非 mapping）均被拒。
- **策略登记与未接通：** `or_selection.POLICY_REGISTRY` 中 `runtime.unique_legal_candidate/runtime.resource_policy/L1.global_tradeoff_decision/L2.local_behavior_decision` 为 implemented=true；`model.quality_score_assist` 为 `implemented=false` 且由未覆盖结果如实携带；本轮未接通评分模型辅助，未将其当成已实现。
- **符号/原文：** `or_selection.py::resolve_selection`（无候选/无决策/无齐备 profiles 时返回 `STRATEGY_UNCOVERED_STATUS`）；`_credential`（`"decided_by"`、`"decision_owner"`、`"decision_evidence_kind"`、`"role_supervision_row": False`、`"training_supervision": False`）；`validate_selection_credential`（run/task/node/version/revision/obligation/candidate/selected/unselected/policy/boundary 校验）；`recursive_runtime.py::_resolve_or_selections` 与 `step` 的 `OR_SELECTION_STRATEGY_UNCOVERED`/`OR_SELECTION_REJECTED`；`node_export.py::build_guarded_role_view` 的 `decision_evidence_counts`。

## 变异必拒（CA-09 与重点门禁）

脚本 `mutate_core10.py` 在 `/dev/shm/core10-mutation-*` 临时副本中复制实现/协议/配置/探针，先跑完整基线（returncode=0），再逐项注入、只跑目标场景判红、恢复原字节并比对仓库 sha256；最终 `mutation/mutations.json`：`workspace_restored_matches_repo=true`、`workspace_mismatches=[]`、`repo_unchanged=true`、`workspace_cleaned=true`、`ok=true`。

| 变异 | 目标文件::符号 | 目标场景 | 结果 | 观察摘要 |
|---|---|---|---|---|
| remove_run_id_check | `node_graph.py::atomicity_credential_errors` | d02_credential_binding | 红 | wrong_run/missing_run_id 被接受，探针失败 |
| remove_graph_revision_check | 同上 | d02_credential_binding | 红 | wrong_graph_revision=99 被接受 |
| not_run_package_admitted | `node_export.py::consume_guarded_role_supervision` | d03_d04_export_gates | 红 | NOT_RUN 带/不带 tokens 均被接受（row_count=1） |
| remove_bundle_id_check | 同上 | d03_d04_export_gates | 红 | bundle_id 篡改被接受 |
| remove_layer_counts_check | 同上 | d03_d04_export_gates | 红 | 重算 bundle 的 layer_counts 篡改被接受 |
| or_no_basis_picks_first | `or_selection.py::resolve_selection` | or_strategy_uncovered | 红 | 无依据双 VERIFIED 变 `VERIFIED`（取首项） |
| runtime_selection_disguised_as_l1_supervision | `or_selection.py::decision_evidence` | d02_or_unique | 红 | 计数变 `{"runtime":0,"L1":1,"L2":0}`，伪装被拒 |
| or_stale_revision_accepted | `or_selection.py::validate_selection_credential` | or_injected_l2 | 红 | graph_revision 旧凭证 accepted=true |
| remove_or_candidate_set_binding | 同上 | or_injected_l2 | 红 | candidate_set 旧凭证 accepted=true |
| fixed_topology | `role_schema.py::decomposition_proposal` | ca03_l1_pair | 红 | 原始 L1 第 3 子节点不在图：provenance 报错 |
| random_fabricated_topology | `l1_decomposer.py::_plan` | ca03_l1_pair | 红 | 未提案伪造节点被 provenance 拒绝 |
| fixed_state_flow | `recursive_production.py::_root_interaction` | t1_l0_lookup | 红 | L0 lookup 期望 INTERACTION_DONE，实际 STOPPED |
| global_context_leak | `recursive_runtime.py::_call` | ca05_permission_markers | 红 | 审查者泄漏标记进入角色请求，隔离断言失败 |

全部 13 项 `probe_red=true`、`restored_identical=true`、`restored_matches_repo=true`；这说明指定硬门禁能拦截注入反例，不替代真实环境对抗验证。

## 定向双模测试（常模与 -O 串行）

命令（仓库根，常模与 `-O` 分两次串行执行，只跑 23 项 CA 相关测试，未跑全量 460 项）：
`PYTHONPATH=tests:. PYTHONDONTWRITEBYTECODE=1 .venv-df/bin/python -B [-O] -m unittest -v <23 个测试名>`
对象：`test_node_graph` 3 项（凭证全字段/OR 显式选择/Store 回环）、`test_l2_reasoner` 3 项（凭证门禁/递归父等待/initial_facts 绑定）、`test_l1_decomposer` 1 项（pending OR）、`test_node_export` 2 项（血缘/消费者门禁）、`test_recursive_production` 13 项（initial_facts、direct 凭证、OR 根/唯一选择/多 VERIFIED 安全停止/注入 L1/L2/资源策略/非法决策、受守卫导出与 NOT_RUN/篡改门禁 + 保留 C6）、`test_recursive_runtime` 1 项（保留 T6）。

| 模式 | 计数 | 日志 |
|---|---|---|
| 常模 | `Ran 23 tests in 232.402s`，21 通过 / **2 失败** / 0 错误 / 0 跳过，exit=1 | `targeted-normal.log` |
| `-O` | `Ran 23 tests in 251.367s`，21 通过 / **2 失败** / 0 错误 / 0 跳过，exit=1 | `targeted-optimized.log` |

**两项既有保留失败原样登记（未改断言、未跳过、未放宽、不追认）：**

1. `tests.test_recursive_production.ProductionEntryTests.test_c6_missing_information_remains_unknown_without_authorized_fact`：`self.assertEqual(runtime.run(task), "UNKNOWN")` 实际 `'WAITING' != 'UNKNOWN'`；流程语义为持久 `ROOT_CLARIFICATION/WAITING`，与旧断言冲突；未追认为通过。
2. `tests.test_recursive_runtime.RecursiveRuntimeTests.test_t6_failed_child_local_revision_preserves_unaffected_evidence`：`self.assertEqual(runtime.run("repair"), "VERIFIED", ...)` 实际 `'UNKNOWN' != 'VERIFIED'`；事件原因为 `REJECTED: trusted atomic node requires authorized withdrawal before decomposition`；默认无授权撤回策略下拒绝，未追认为通过。

本单未引入新的定向失败（21 通过、两失败与上一轮同名同因）；本报告不将定向结果写成双模全绿，也不以全量替代本单定向。

## 冻结边界与 BIR/BCS

- `frozen-diff.txt` 为空：`behavior_proto/`、`schemas/`、`configs/`、`data_factory/scorer.py`、`data_factory/adapters/validator.py`、`data_factory/common/schema.py`、`docs/protocol-bir-bcs.md` 无工作树差异。
- `data_factory/*.py` 的 12 个本轮核心实现文件对 `flatten|from_iterable|chain` 自查无命中（`pilot-name-grep.txt` 为空），未针对试点函数硬编码。
- C 修复对 BIR/BCS 机制的改动：**无**；`trusted_atomicity` 与 `minari.or-selection/1` 是 Runtime 独立验证/决策元数据，不改写冻结 BIR/BCS、Primitive 准入字段、scorer coverage 口径、validator 或配置。`configs/data_factory.json` 未被修改，`.env` 未读取。
- `status.txt` 记录 69 行（初始 68 行 + 新增报告路径；`reports/data_factory/runs/` 原已为未跟踪目录）；未暂存、未提交、未推送；`hashes_after.json` 记录 270 个核心/测试/协议文档文件 SHA-256 与 HEAD `3bc5a75...`，供后续 Muse 全量串行复核对照。目录内既有 `ds-session.log`、`ds-session-resume.log` 未被覆盖。

## 缺陷与保留失败登记

| 编号 | 类型 | 证据（工件/符号） | 影响/交接 |
|---|---|---|---|
| CORE10-R01 | 既有保留失败（旧断言冲突，不追认） | `targeted-normal.log`/`targeted-optimized.log`：`test_c6_missing_information_remains_unknown_without_authorized_fact`，`tests/test_recursive_production.py` 断言 `UNKNOWN`，实际 `WAITING` | CA-01/04/05 测试面；保持原失败记录，交由后续夹具/语义归属单处理；不降低现行 CA 探针标准 |
| CORE10-R02 | 既有保留失败（默认无撤回策略，不追认） | `targeted-normal.log`/`targeted-optimized.log`：`test_t6_failed_child_local_revision_preserves_unaffected_evidence`，`tests/test_recursive_runtime.py` 断言 `VERIFIED`，实际 `UNKNOWN`，拒绝原因 `trusted atomic node requires authorized withdrawal before decomposition` | CA-04/06/L1-D03 预批准撤回路径未证实；默认拒绝不等于撤回能力已验收 |
| 新增阻断缺陷 | 无 | 独立探针 42/42、D02/D03/D04/OR 反例均被拒、CA-08 0 误差、CA-09 13/13 判红 | 不签发正式生产/CA-10；不视为全量双模已完成 |

## 未验证范围与后续交接

- 真实教师/真实模型/网络鉴权、真实用户与外部工具的权限撤回/多执行器并发；本轮全部假教师 `MockTransport` 与离线审查样本。
- 真实冻结 BIR/BCS 生产工件、G4 Primitive 正式准入、真实独立评估者与真实审批服务；本轮只验证离线受守卫组件与合成正反例。
- D04 的信任根边界：恶意主体若同时重算全部摘要且不提供 `store_root`，消费端只能做内部摘要/交叉一致性，不能替代 Store/授权信任根；本轮 19 类单项篡改与行篡改均已拒。
- D02 `NodeGraph.with_evidence` 无 Store reader，不能读取评估工件正文；内容校验在 `verify_root` 与 L2 入口；需要所有调用方走受守卫根验证或 L2 准入，不能仅凭组件 API 宣称全局已验证。
- OR：真实在线 L1/L2 决策与批准策略、语义等价判定/真实成本延迟 provider、评分模型辅助（接口登记、未接通）、多执行器审批未验证；本轮验证 Runtime 唯一/资源策略确定性、离线注入 L1/L2、未覆盖安全停止、非法与旧凭证拒绝。
- L1-D03 预批准原子撤回路径未独立重跑（默认无策略拒绝已复核）；历史 Store 缺 `run_id` 的旧原子性评估工件按 P-01 不改绑、不迁移未验证；NE:D-13 外部 benchmark 只补充/保留集及旧 `row_kind` 到目标枚举迁移未验证。
- 正式训练消费、训练效果、专业化和部署比较（CA-10）不在本轮范围；CA-07 的正式范围仍拒绝，`training_eligible/production_enabled/formal_export` 仍关闭。
- 未跑全量 460 项双模、D1/D2；按用户要求交 Muse 全量串行重跑，并保留两项既有失败归属。

## 工件、脚本与复跑

- 独立脚本：`core10_harness.py`（MockTransport、Store、审查者检查器/授权）、`probe_core10.py`（42 场景）、`summarize_core10.py`（CA-02/CA-04/CA-08 重算/四路对账）、`mutate_core10.py`（13 项临时副本变异）。
- 原始证据：`evidence/<场景>/store/index.sqlite`、`wire.json`、`wire-map.json`、`result.json`、角色/诊断导出包与 `ca08-exports`；`evidence/summary.json`；`stats.json`；`boundary-scan.json`。
- 变异：`mutation/mutations.json`、`mutation/baseline-summary.json`、`mutation/cases/<name>/result.json` 与 `wire.json`、`mutation.log`。
- 定向日志：`targeted-normal.log`、`targeted-optimized.log`；探针日志 `probe-full.log`；汇总日志 `summarize.log`；`checks.json`、`status.txt`、`frozen-diff.txt`、`pilot-name-grep.txt`、`hashes_after.json`。
- 复跑（仓库根，需对工件目录有写权限；本单不改动实现/测试）：
  - 探针：`PYTHONPATH=reports/data_factory/runs/core10-20270102:. .venv-df/bin/python -B reports/data_factory/runs/core10-20270102/probe_core10.py --out <新目录>`
  - 汇总：`.venv-df/bin/python -B reports/data_factory/runs/core10-20270102/summarize_core10.py --evidence <新目录> --repo . --out <stats.json>`
  - 变异：`.venv-df/bin/python -B reports/data_factory/runs/core10-20270102/mutate_core10.py <临时副本输出目录>`（脚本自身只在临时目录复制/变异并在判红后恢复）
  - 定向双模：按上节 23 个测试名，常模与 `-O` 串行分别运行，输出到两个日志。
- 边界保持：未修改实现/既有测试/冻结 BIR/BCS/Primitive/Validator/coverage 口径；未暂存/提交/推送；未读 `.env`/密钥；未切代理；无真实教师/模型调用。

## 实际 token 消耗

上一轮实际 token 消耗为 **401211**（用户给定口径）；本轮工具环境未提供可读的会话 token 计量字段，因此本轮实际 token 消耗**不可知**，两轮累计**不可知**，不将 401211 冒充两轮合计、不作估算。
