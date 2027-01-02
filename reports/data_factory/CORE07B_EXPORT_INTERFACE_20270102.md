# CORE-07B 导出接口修复单（DeepSeek）

2027-01-02 · 基线 `3bc5a75` + 修复单①②③④⑤/A 未提交改动 · main 工作树
本单只建接口与离线隔离证据；不暂存、不提交、不推送、不跑全量双模、零真实教师调用、未读 `.env`/密钥、未切代理节点。
`training_eligible=false`、`production_enabled=false`、`formal_export=false` 全程保持。实现者探针与定向测试只计开发证据，不构成核心验收通过；独立复验在 B 之后另派（ds 独立复验 CA-01..09）。

## 结论先行

- **CA-07 缺口 1（受守卫角色监督训练视图）：接口已接通（开发证据，未宣称核心验收通过）。** `data_factory/node_export.py` 新增 `build_guarded_role_view` / `export_guarded_role_supervision` / `consume_guarded_role_supervision`，从受守卫 Store 的真实 L0/L1/L2/L3 调用与证据生成独立类型的角色监督视图行（`schema=minari.guarded-role-supervision-row/1`，与 `minari.recursive-audit-row/1` 审计行明确分离）。`b01_guarded_role_view` 单任务实跑 `VERIFIED`，Store/事件 `L0=2,L1=1,L2=5,L3=2` 与导出 10 行逐角色完全对账，覆盖 L1 分解、L2 多轮/缺口恢复/反馈修订与 L3 FAIL/PASS；`isolated_preview` 精确摘要授权读回 10 行一致、`positive_count=0`、`store_replayed=true`。`formal_training` 导出直接拒绝且不落盘，formal 消费 0 正行并保留 `FORMAL_TRAINING_NOT_ADMITTED` 等既有门禁；错摘要、篡改行/包（含只改 outcome）、重复 `export_id`、缺历史、审计行冒名消费均被拒（见下）。
- **CA-07 缺口 2（NE:D-13 生产血缘登记）：仓库内登记接口已落地（开发证据）。** 新增 `data_factory/lineage_registry.py::LineageRegistry`（SQLite 持久账本、事务守卫写入、事件摘要台账与状态摘要读回校验）；`group_id_for` 接收来源/题族/组件锚点（并可带语言元数据），同来源/题族跨 `run`、跨语言、不同 `root_task_id` 落同一组；同组件跨 split、train→test、跨 split 组件合并、已训题族转 test 均以 `lineage_split_conflict` 隔离拒绝并写入冲突账本；未登记用途历史仍由 `LineageIndex` 返回 `lineage_history_unverified`。`b02_lineage_registry` 写回/篡改读回与 3 次冲突拒绝通过；`b01` 两个受守卫 root 行与 `b03` OR 未选分支证据见下。
- **定向双模（常模 + `-O`，串行、仅定向）：** 两模式均 `Ran 82 tests`、`failures=2`、`errors=0`、`skipped=0`（常模 702.297s，`-O` 702.090s），同项同计数。2 项失败均为既有登记、非本单引入：`test_c6_missing_information_remains_unknown_without_authorized_fact`（③ F-D2-01 旧断言 `WAITING != UNKNOWN`）与 `test_t6_failed_child_local_revision_preserves_unaffected_evidence`（③ F-D2-02/⑤ L1-D03 原子撤回旧夹具，A 单已登记）；本单新增 3 项全部通过，未放宽/未跳过任何旧断言。
- **变异必拒：** `mutation-final2/mutations.json` `all_mutations_rejected=true`、`all_bytes_restored=true`、`workspace_restored_matches_repo=true`、`mismatches=[]`；5 类变异（formal scope 放行、group 退回 root-only、审计行可训练、冲突组不隔离、缺历史放行）全部判红，2 个合法对照通过。
- **未验证范围：** 正式训练消费/训练效果（CA-10 排除）、真实授权服务发放摘要、真实跨来源生产数据与历史包迁移、真实教师/模型/外部工具、全量 460 双模与 D1/D2（按用户 2027-01-02 01:57 指示停⑦，交 Muse 串行重跑）；以上仍归 D5 或后续复验。**转交独立复验：** CA-07 两缺口证据与变异复跑（见末节）。
- **边界：** 未修改冻结 BIR/BCS/Primitive/Validator/coverage 口径、权限/认证/证据/正式准入与 H1–H20；未开启正式导出/训练；未读 `.env`/密钥；未切代理节点；未暂存/未提交/未推送。

## CA-07 两缺口处置表

| CA-07 缺口 | 原标准 / 裁决依据 | 本单处置 | 证据工件（`reports/data_factory/runs/core07b-20270102/`） | 结论 |
|---|---|---|---|---|
| 受守卫路径只产出 `minari.recursive-audit-row/1` 审计行，无角色监督训练视图 | CA-07；NE:D-01 分离 `isolated_preview`/`formal_training`；NE:D-02 标签政策；NE:D-10 来源继承 | 新增受守卫 `build_guarded_role_view` / `export_guarded_role_supervision` / `consume_guarded_role_supervision`；逐调用产出/排除含角色/监督标签/loss 政策/来源/血缘引用/行摘要的监督行；审计行分文件保留原类型；formal 导出/消费保持拒绝；精确摘要 + registry `trusted_index()` 消费 | `evidence-final/b01_guarded_role_view/role-view/{rows.jsonl,exclusions.jsonl,audit-receipt.jsonl,audit-rows.jsonl,manifest.json}`、`result.json`、`store/`；`b03_or_unselected_not_positive/` | **接口已接通（开发证据）**：离线受守卫来源按 NE:D-02 为 quarantine/不可正监督，但角色/证据/中间态按条件分类并可隔离读回；正式训练消费未开启 |
| `group_id_for(root_task_id)` 仅按 root_task_id；生产 `LineageIndex` 由调用者自带，无历史用途台账 | CA-07；NE:D-03/NE:D-13 同源/题族跨运行/语言同组、冲突组隔离、已训题族不得转测试 | 新增仓库持久 `LineageRegistry`：来源/题族/组件登记 + train/validation/test 用途台账 + 事务冲突隔离 + 摘要读回；`group_id_for` 接收来源/题族/组件；`trusted_index()` 只由已验证读回构造；缺历史仍 fail-closed | `evidence-final/b02_lineage_registry/{lineage-registry.sqlite,lineage-registry-readback.json,lineage-registry-tampered.sqlite,result.json}`；`b01` 跨 root 行同组证据 | **接口已落地（开发证据）**：真实跨来源生产数据、历史包迁移与正式评估切分仍 D5；不得以 fixture 索引替代生产登记 |

## 改动清单（本单增量，未暂存/未提交）

- `data_factory/node_export.py`
  - 新增 `GUARDED_ROLE_VIEW_SCHEMA = "minari.guarded-role-supervision-row/1"` 与 `GUARDED_ROLE_EXPORT_SCHEMA = "minari.guarded-role-export/1"`；审计行仍为 `minari.recursive-audit-row/1`，`validate_node_row` 继续返回 `["guarded_audit_not_training_row"]`，不改名、不混载为训练行。
  - 新增 `build_guarded_role_view` / `export_guarded_role_supervision` / `consume_guarded_role_supervision`：从受守卫 Store 的 `recursive_events`、`node_round_items`、`l2_reason_artifacts`、`l3_comp_work`、`l0_rec_*` 与原始 role/2 请求/响应工件逐调用构造 L0/L1/L2/L3 角色监督视图行；行含 `layer/role/row_kind`、`outcome`（监督标签/审计快照）、`supervision`、`loss_policy`、`source_inheritance`、`group_basis`、`lineage_refs`、`row_digest`、三项否定边界。
  - 角色分类覆盖 L1 `decomposition_root/revision/decision`、L2 `initial_judgment/diagnostic_gap/l0_feedback_revision/independent_failure_revision/feedback_revision`、L3 `local_implementation`（FAIL/PASS 均保留）、L0 `l0_upward_ask_recovery`；缺 round/validator/return/decision 的调用出有据 exclusion，不伪造训练行。
  - `export_guarded_role_supervision(..., export_scope="formal_training")` 直接 `PermissionError("FORMAL_TRAINING_NOT_ADMITTED")` 且不落盘；`isolated_preview` 包只写 `formal_admission={"status":"not_admitted"}`、`formal_training_admitted=false`。`consume_guarded_role_supervision` 校验 manifest/文件摘要/receipt/行摘要/分组/对账/只读 Store 重放。
  - `validate_node_row` 对角色监督行校验 `row_digest`、`lineage_refs`、`group_basis`（`basis_complete=false` 禁止正向候选）；无 `group_basis` 的既有行仍按原 `group_id_for(root_task_id)`/`split_for_group` 校验，旧契约不放宽。
  - `LineageIndex` 增加可选 `group_id_by_task/group_basis_by_task/registry_digest`；空/缺历史统一 `lineage_history_unverified`，组不一致 `lineage_group_mismatch`，跨 split `lineage_split_conflict`。
  - `group_plan` 仅在完整 `group_basis` 且 `group_id` 可复算时允许同一血缘组跨 `root_task_id`；旧行同组异 root 仍拒（`test_15` 原断言保留）。
  - `consume_rows` 的反馈前驱校验支持受守卫多角色交错（L3 失败回流 L2、L2 后轮在 L3 前/后），仍要求 `feedback_ref` 精确命中同节点最近前驱 validator。
  - `_origin_for_source` 将 `autonomous_model` 映射为正向来源；`_outcome_label` / `_finalize_row` 保持 NE:D-02 优先级与 loss 固定关闭。
- `data_factory/lineage_registry.py`（新文件）
  - 持久 `LineageRegistry`（SQLite，`minari.lineage-registry/1`）：来源/题族/`run/task`/组件锚点与 train/validation/test 用途台账；所有写入 `BEGIN IMMEDIATE`、先校验既有事件摘要台账与状态摘要再写，冲突写入隔离冲突/拒绝账本并抛 `LineageConflictError`。
  - `readback()` 重算事件摘要序列、`head_digest` 与状态摘要，原始表被改即 `lineage_registry_integrity_error`；`trusted_index()` 只在读回校验通过后构造 `LineageIndex`。
  - `group_id_from_basis` / `group_id_for(root_task_id, source_ref=..., family_ref=..., component_ref=..., language=...)` 由排序后的非 root 来源/题族/组件锚点与边确定性派生；语言保存在 `group_basis.languages` 元数据但不区分组；无血缘参数旧调用保留原 `rd10-root-group-0.1` id。
  - `register_source/register_family/register_task/record_usage/resolve_group`：同源/同题族跨 run、跨语言、不同 `root_task_id` 同组；同组件跨 split、train→test、跨 split 组件合并、已训题族转 test 均 `lineage_split_conflict` 隔离拒绝；未登记历史仍 `lineage_history_unverified`。
- 未修改冻结 BIR/BCS/Primitive/Validator/coverage 口径、权限/认证/证据/正式准入与 H1–H20；未读 `.env`/密钥，未切代理节点。

## 受守卫离线探针与证据（`probe_core07b.py`，常模）

`probe-normal.log`：**3/3 场景通过**（`evidence-final/summary.json`：`passed=3, failed=0`）；全部使用 `ProductionRuntime(guarded_entry=True, wire_version=V2)` + `httpx.MockTransport` + 新 Store + 仓库 `LineageRegistry`，零真实教师/网络调用。最终证据目录：`reports/data_factory/runs/core07b-20270102/evidence-final/`。

- `b01_guarded_role_view`（`evidence-final/b01_guarded_role_view/`）
  - 单个受守卫多角色任务 `core07b-guarded-multirole` 终态 `VERIFIED`；Store `INVOKED` 计数 `L0=2,L1=1,L2=5,L3=2`；导出 `role-view/rows.jsonl` 角色行 `L0=2,L1=1,L2=5,L3=2`（10 行）、`call_count=10`、`exclusion_count=0`、`audit_row_count=10`，`reconciliation.ok=true`。`role_kinds` 实含 `L1:decomposition_root:PASS`、`L2:diagnostic_gap:UNKNOWN`、`L2:initial_judgment:PASS`、`L2:l0_feedback_revision:PASS`、`L2:independent_failure_revision:PASS`、`L2:feedback_revision:PASS`、`L3:local_implementation:FAIL`、`L3:local_implementation:PASS`、`L0:l0_upward_ask_recovery:PASS/UNKNOWN`。
  - `role-view/` 落盘 `rows.jsonl`（`schema=minari.guarded-role-supervision-row/1`）、`exclusions.jsonl`、`audit-receipt.jsonl`（`minari.recursive-diagnostic/1`）、`audit-rows.jsonl`（全部 `minari.recursive-audit-row/1` 且 `validate_node_row==["guarded_audit_not_training_row"]`）、`manifest.json`（`export_scope=isolated_preview`、`formal_admission={"status":"not_admitted"}`、`training_eligible/production_enabled/formal_export=false`）。每行 `row_digest` 自校验通过、`supervision={"eligible":false}`、`loss_policy.loss_applicable=false`、`outcome.positive_candidate=false`、`source_inheritance.training_prohibited=true`。
  - 精确摘要读回：`consume_guarded_role_supervision` 校验文件摘要、receipt、行摘要、分组、对账并从未改 Store 重建 10 行一致；`review_rows=10`、`positive_count=0`、`training_positive_count=0`、`store_replayed=true`。`role-view-second/` 为另一 `root_task_id`（同来源/题族，`Chinese` 语言标记）的受守卫任务；两包 `group_id` 同为 `rd10-group:a80f0a2e...`、split 同为 `train`，`group_plan` 一组保留两个 root，合并消费无 lineage 拒绝。
  - 反例：`formal_training` 消费 0 正行且含 `FORMAL_TRAINING_NOT_ADMITTED/review_only_forbidden/training_ineligible/source_training_prohibited`；formal 导出抛 `PermissionError("FORMAL_TRAINING_NOT_ADMITTED")` 且不建目标；错摘要 10 行全 `preview_review_not_authorized`；缺 LineageIndex 与无 usage 历史均为 `lineage_history_unverified`；只改 `outcome` 得 `row_digest_mismatch`/`outcome_evidence_mismatch`，重算 `row_digest` 仍得 `outcome_evidence_mismatch` 且消费 0；包文件篡改报 `guarded role export file digest mismatch: rows.jsonl`；重复 `export_id` 得 `duplicate_export_id`；审计行消费得 `guarded_audit_not_training_row`，改 `schema` 冒名后 invalid 且 0 正行。
  - 合法对照：取真实受守卫 L2 PASS 行改为审查者自主正候选并重算 `row_digest`；`isolated_preview` + 精确摘要 + registry `trusted_index()` 得 `positive_count=1`、`training_positive_count=0`；`formal_training` 得 `positive_count=0` 且含 `FORMAL_TRAINING_NOT_ADMITTED`。
- `b02_lineage_registry`（`evidence-final/b02_lineage_registry/`）
  - `registry.sqlite` + `lineage-registry-readback.json`：`readback.ok=true`、`event_count=17`、`usage_count=2`、`conflict_count=3`。两个 `root_task_id`（`core07b-root-a`/`core07b-root-b`，语言 `Python`/`Chinese`）登记后 `group_id` 相同 `rd10-group:a80f0a2e...`，`basis_complete=true`，`languages=["Chinese","Python"]`；`group_id_for` 同参数也相同。
  - 三次冲突均以 `lineage_split_conflict` 隔离拒绝并写入冲突账本：同组件 train→test、跨 split 组件合并、已训题族经新来源转 test；未登记 usage 任务经 `trusted_index().row_errors` 返回 `lineage_history_unverified`。篡改副本 `lineage-registry-tampered.sqlite` 读回报 `lineage_registry_integrity_error: state digest mismatch`。
- `b03_or_unselected_not_positive`（`evidence-final/b03_or_unselected_not_positive/`）
  - 受守卫 OR 根任务终态 `VERIFIED`，`composition_contributors(root)==[left]`；未选右支状态 `L0_RECOVERY/WAITING`（非 VERIFIED/FAILED_TERMINAL），其角色行 `L2:diagnostic_gap:quarantine`、`positive_candidate=false`、`supervision.eligible=false`；全任务 `positive_count=0`、`reconciliation.ok=true`，与 A 单 D02 处置一致。

## 定向双模（常模 + `-O`，串行；只跑定向，未跑全量 460）

命令（仓库根）：`PYTHONPATH=tests:. .venv-df/bin/python -B [-O] -m unittest tests.test_node_export tests.test_recursive_production tests.test_recursive_runtime -v`

| 模式 | 结果 | 耗时 | 日志 |
|---|---|---|---|
| 常模 | `Ran 82 tests`，**80 通过、2 失败、0 错误、0 跳过**（`FAILED (failures=2)`，exit=1） | 702.297s | `runs/core07b-20270102/targeted-normal.log` |
| `-O` | `Ran 82 tests`，**80 通过、2 失败、0 错误、0 跳过**（同项同计数，exit=1） | 702.090s | `runs/core07b-20270102/targeted-optimized.log` |

**失败逐项归属（均为既有、非本单引入；新增 3 项全部通过；未放宽/未跳过/未追认）：**

1. `tests/test_recursive_production.py::ProductionEntryTests.test_c6_missing_information_remains_unknown_without_authorized_fact`：原断言 `runtime.run(task) == "UNKNOWN"`，实际 `WAITING != UNKNOWN`；属修复单③ F-D2-01 持久 `ROOT_CLARIFICATION/WAITING` 与旧断言冲突，CORE06 复验与 A 单均已登记保留。本单未改其断言/夹具。
2. `tests/test_recursive_runtime.py::RecursiveRuntimeTests.test_t6_failed_child_local_revision_preserves_unaffected_evidence`：原期望 `VERIFIED`，实际 `UNKNOWN`；traceback 原因 `REJECTED reason="trusted atomic node requires authorized withdrawal before decomposition"`（③ F-D2-02/⑤ L1-D03 原子撤回旧夹具），`FIX3_FD201020507_20270101.md` 与 A 单已登记保留。本单未改其断言/夹具。

**本单新增/扩展测试：**
- `tests/test_node_export.py`：新增 `LineageExportInterfaceTests.test_lineage_registry_cross_root_grouping_conflicts_and_readback` 与 `test_guarded_role_view_consumer_gates_and_row_digest`（跨 root/语言同组、`group_id_for` 血缘参数、train→test/跨 split 合并/已训题族冲突、缺历史、SQLite 篡改读回、角色行 `row_digest`/审计行/formal/错摘要/重复/缺历史门禁）。
- `tests/test_recursive_production.py`：新增 `ProductionEntryTests.test_guarded_role_supervision_export_and_readback`（真实 ProductionRuntime+MockTransport 受守卫小任务导出/读回/审计行/formal 门禁）。
- 未删除、跳过或放宽任何既有断言；既有失败原样保留。

## 变异结果（`mutate_core07b.py`，临时源码副本）

最终工件 `reports/data_factory/runs/core07b-20270102/mutation-final2/mutations.json`（`mutation.log`）：`all_mutations_rejected=true`、`all_bytes_restored=true`、`workspace_restored_matches_repo=true`、`mismatches=[]`；2 个合法对照（`b01_guarded_role_view`、`b02_lineage_registry`）均 `legal_control_passed=true`（exit 0）。变异只改 `/tmp` 代码副本，判红后恢复目标文件原始字节并比对 SHA-256。

| 变异类 | 目标文件/符号 | 判红场景 | 实际拒绝证据 | 恢复 |
|---|---|---|---|---|
| formal scope 放行 preview 行 | `node_export.py::_formal_denials` 返回 `[]` | `b01_guarded_role_view` | `ProbeFailure: formal denial reason missing: FORMAL_TRAINING_NOT_ADMITTED: {'quarantined': 10}` | 逐字节一致 |
| group 推导退回只按 root_task_id | `node_export.py::group_id_for` 固定返回旧 root 域哈希 | `b02_lineage_registry` | `ProbeFailure: group_id_for still depends on root_task_id or language` | 逐字节一致 |
| 审计行可作训练行消费 | `node_export.py::validate_node_row` 对 `GUARDED_ROW_SCHEMA` 返回 `[]` | `b01_guarded_role_view` | `ProbeFailure: guarded audit rows are no longer explicitly non-training` | 逐字节一致 |
| 冲突组不隔离 | `lineage_registry.py::record_usage` 跳过 `history and split not in history` 拒绝 | `b02_lineage_registry` | `ProbeFailure: train component accepted a test usage` | 逐字节一致 |
| 缺历史放行 | `node_export.py::LineageIndex.row_errors` 仅检查 `not component` | `b02_lineage_registry` | `ProbeFailure: missing history was not rejected by trusted index: {}` | 逐字节一致 |

## 对 BIR/BCS 机制的改动

**无 BIR/BCS/Primitive 机制改动。** 未修改 `behavior_proto/`、`schemas/`、冻结 Validator、认证/证据/coverage 口径、Primitive v0.2 与正式准入/导出红线；所有新增/导出工件保持 `training_eligible=false`、`production_enabled=false`、`formal_export=false`。

## 未验证范围与转交

- **未在本单运行 / 未证实：** 正式训练消费、正式训练效果（CA-10 排除）、真实授权服务发放逐行摘要、真实跨来源生产血缘数据与历史包迁移（D5）、真实教师/模型/网络/外部工具/预算（本单只跑离线 `MockTransport` 与 `offline_http_fixture` 来源）、真实 `guarded_teacher_http` 来源路径、全量 460 常模/`-O`、D1/D2 独立套件与现行冻结审计（按用户 2027-01-02 01:57 停⑦，交 Muse 在 B 与独立复验后串行重跑）；过期 `verify_release.py` 未用于验收。上述范围仍归 D5 或后续复验，不得以本单开发证据追认。
- **交 ds 独立复验（B 之后，CA-01..09）：** 独立样本/独立 Store 复跑 `evidence-final/b01_guarded_role_view`（逐角色行与 Store/事件对账、`rows.jsonl` 原始工件、审计行/训练行类型分离、精确摘要读回、formal 拒绝、错摘要/篡改/outcome-only/重复/缺历史/审计行冒名、L3 FAIL 与 OR 未选分支非正监督）；复跑 `b02_lineage_registry`（守卫写入/读回、同源/题族跨 root/语言同组、三次冲突隔离、缺历史 fail-closed、SQLite 篡改读回）；复核 `mutation-final2` 五类变异与合法对照、逐字节恢复。实现者探针与定向测试只计开发证据，不代签核心验收通过；CA-07 的两个缺口是否在独立复验中关闭由独立审查者另行判定。
- **交 Muse 脚本：** 全量双模 460 项串行重跑（常模 + `-O`）、D1/D2、现行冻结审计；保留上述 2 项既有失败归属（`test_c6_missing_information_remains_unknown_without_authorized_fact`、`test_t6_failed_child_local_revision_preserves_unaffected_evidence`），新增 3 项若在全量中行为不同需回报。
- **交 D4/D5：** D4 四路对账复核新导出包/行摘要/组账本；D5 前报批试生产额度；真实生产血缘登记/历史用途迁移、真实审查授权服务与正式训练消费仍保持关闭。

## 工件与边界核对

- 报告：`reports/data_factory/CORE07B_EXPORT_INTERFACE_20270102.md`
- 运行工件：`reports/data_factory/runs/core07b-20270102/`（`probe_core07b.py`、`mutate_core07b.py`、`evidence-final/`、`mutation-final2/`、`probe-normal.log`、`mutation.log`、`targeted-normal.log`、`targeted-optimized.log`、`checks.json`）。
- 静态/边界：`git diff --name-only -- behavior_proto schemas configs data_factory/scorer.py data_factory/adapters/validator.py data_factory/common/schema.py docs/protocol-bir-bcs.md` 为空；`git diff --check` 退出 0；生产文件 `node_export.py`/`lineage_registry.py` 不含试点函数名 `flatten|chain|from_iterable`（grep 0 命中）；未读 `.env`/密钥；未暂存、未提交、未推送、未使用 `git add -A`。
