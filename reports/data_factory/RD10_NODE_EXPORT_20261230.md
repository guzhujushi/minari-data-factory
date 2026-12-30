# RD-10 训练视图按节点导出（隔离导出）

- 日期：2026-12-30
- 基线：HEAD `275b05e`（RD-09 5/5，r5 四题 PASS + r6 git PASS；累计学校调用 104/120）
- 性质：**隔离导出**（`training_eligible=false`、`production_enabled=false`、`formal_export=false`、`formal_admission=not_performed`）。不是正式准入，不是正式训练资格，不表示正式导出已开放。零真实教师调用；未读 `.env`/密钥；未改冻结 BIR/BCS/Primitive、lw/0.1、oracle、校验器或既有导出模块；未改 `TODO.md`；未执行 `git add/commit/push`。

## 结论

RD-10 的按节点隔离训练视图已实现，并从两个真实 RD-09 Store 只读导出、由参考训练消费读取器读回校验：

- 导出 **46 行**：L1 **12**、L2 **26**、L3 **6**、L0 **2**；其中 44 行与 Store 的 44 次真实学校调用一一对账，2 行对应 2 次 L0 项目工件恢复；`reconcile_with_store` 26 项来源分母检查全部 `matched=true`，`ok=true`。
- 行标签：`positive_candidate` **32**、`negative_task_failure` **10**、`negative_local_failure` **3**、`diagnostic_gap` **1**、`quarantine` **0**。参考消费读取器只把 32 条正向候选行输出为正向训练行，其余 14 行按原因排除。
- r5 git FAIL 的 10 行全部保留为 `task_outcome=FAIL` / `negative_task_failure` / `positive_candidate=false`；r6 git 与 r5 另外四题按 PASS 轨迹标注；r5/r6 同一 root task 以 `run_id` 区分 lineage、以不同 `export_id` 并存，不合并覆盖。
- 6 条 L2 后轮全部引用前一轮真实 `validator_refs[0]`，且投影 `input.visible.feedback.ref` 与 `feedback_ref` 一致；6 条 L3 的 `feedback_ref` 全部命中同节点前序 L2 validator。
- 泄漏检查：46 行、231 次 token 扫描（FIM 13 个隐藏 token + git 7 个遮蔽 diff token），`matches=[]`，`status=PASS`；遮蔽 diff、FIM 隐藏答案正文、oracle 专属 marker 均未进入任何导出行的输入/元数据或任何非 L3 输出；L3 `output` 与 Store 中真实教师响应 artifact 完全一致。
- 已定位的未覆盖/缺口：L1 修订 0 行（`l1_decomp_feedback=0`）、L3 失败回流 0 行（`l3_comp_flows=0`）、L0 仅项目工件直查（无工具/ASK_USER 分支）、L0 缺 round/attempt/validator 列、L1 validator 引用为合成 ID、L1 `invocation_id` 与学校 `call_id` 的 `:f0:` 差异。详见“未覆盖/缺口清单”。

## 改动清单

仅新增三个文件：

1. `data_factory/node_export.py`（1594 行）
   - 只读 Store 访问：`_connect_readonly`（`sqlite3.connect(... + "?mode=ro", uri=True)` + `PRAGMA query_only=ON`）、`_read_artifact`（校验内容寻址 sha256）、`_StoreReader`；不实例化 `Store`（避免 `CREATE TABLE` 写入源 Store）。
   - 分层行构建：`_l1_rows`、`_l2_rows`、`_l3_rows`、`_l0_rows`、`build_rows`；最终标签由 `_finalize_row` 统一按 root 终态与 validator 机械判定。
   - 分组与切分：`group_id_for`（同一 root task 同组，跨 run 不拆组）、`split_for_group`（按 group 哈希确定性切分）、`group_plan`。
   - 对账：`store_denominators`、`reconcile_with_store`（导出计数对 `l1_decomp_events` / `l2_reason_submissions` / `l3_comp_work` / `l0_rec_requests` / `l0_rec_responses` / `node_round_items` / `rd09_school_calls`）。
   - 泄漏与证据：`leak_scan`（不输出 token 明文，只给 `token_digest`）、`verify_evidence`。
   - 参考训练消费读取器：`validate_node_row`、`consume_rows`、`NodeTrainingConsumer`（读回 `manifest.json` + `nodes.jsonl`，校验边界、sha256、schema、export_id 派生、分组、反馈链、证据、对账、泄漏；只输出完整正向候选行）；`export_node_views`、`main`。
2. `tests/test_node_export.py`（468 行，10 项测试）
   - 覆盖只读不改 Store、边界与 manifest、分母对账、失败行与 run lineage、多轮反馈链、历史可见快照、泄漏检查、消费读取器与非法行排除、同源组隔离、静态无教师/密钥/只读约束。
3. `reports/data_factory/RD10_NODE_EXPORT_20261230.md`（本报告）。

## 导出结构与行可追溯字段

每个 JSONL 行（`schema_version="rd10-node-view-0.1"`）都包含：

- 身份与来源：`export_id`（由 run/layer/root_task/node/invocation/round/attempt 派生）、`run_id`、`source_store`（相对仓库路径）、`request_ref`、`response_ref`。
- 因果定位：`root_task_id`、`node_id`、`work_item_id`、`round`、`attempt`、`invocation_id`、`call_id`、`feedback_ref`、`feedback_evidence`、`change_kind`、`change_ref`。
- 工件引用：`input_refs`、`output_refs`、`validator_refs`。
- 历史条件快照：`input`（L1/L2/L3 取实际教师请求 artifact 的 `system` + `visible`；L0 取 `l0_rec_requests` 请求字段 + `l0_rec_steps` 步骤，不含事后结果）。
- 监督目标：`output`（L1/L2/L3 取实际教师响应 artifact 或 Store 持久化输出；L0 取 `l0_rec_responses` 的 facts）。
- validator 证据：`validator`（L1 来自 `l1_decomp_events` 的 ACCEPTED 状态 + `node_graph_revisions` 快照摘要；L2 来自 `l2_reason_artifacts` 的 `validator` 工件；L3 来自 `local_checks` 工件；L0 来自 `l0_rec_steps` 与响应）。
- 分类与边界：`outcome {task_outcome, label, positive_candidate, business_status, node_closed, validator_verdict, quarantine_reasons}`，以及 `training_eligible=false`、`production_enabled=false`、`formal_export=false`。

`manifest.json` 记录：源 Store 路径与 `index.sqlite` sha256、每 run `task_outcomes`、`row_count`、`layer_counts`、`label_counts`、`groups`、`reconciliation`、`leak_check`、`files["nodes.jsonl"]` sha256；顶层 `offline_only=true`、`isolation="rd10_per_node_isolated_export"`、`formal_admission="not_performed"`。

## 每层行数与 Store 对账分母

| run | L1 行 / 分母 | L2 行 / 分母 | L3 行 / 分母 | L0 行 / 分母 | 学校调用分母 |
| --- | --- | --- | --- | --- | --- |
| `rd09-trial-20261230-r5` | 10 / 10 | 20 / 20 | 5 / 5 | 1 / 1 | 35（L1 10 + L2 20 + L3 5） |
| `rd09-trial-20261230-r6` | 2 / 2 | 6 / 6 | 1 / 1 | 1 / 1 | 9（L1 2 + L2 6 + L3 1） |
| **合计** | **12 / 12** | **26 / 26** | **6 / 6** | **2 / 2** | **44 / 44** |

- 每个 run 的分母交叉核对同源表：`l1_decomp_events` = `node_round_items.role=L1` = `rd09_school_calls.role=L1`；`l2_reason_submissions` = `node_round_items.role=L2` = `rd09_school_calls.role=L2`；`l3_comp_work` = `node_round_items.role=L3` = `rd09_school_calls.role=L3`；`l0_rec_requests` = `l0_rec_responses`；`l0_rec_steps` 各 run 均为 1（步骤数，不等于行数）。
- 多轮分母：r5 `l2_multi_round_rows=4`、r6 `l2_multi_round_rows=2`，导出 L2 `round>1` 行 4 + 2 = 6，全部匹配。
- L1 修订分母：r5/r6 `l1_revision_rows=0`、`l1_decomp_feedback=0`，导出 L1 带 `feedback_ref` 行 0。
- 学校调用对账：L1+L2+L3 行 44 = 44 次真实学校调用；L0 2 行不对应学校调用（`PROJECT_ARTIFACT` 本地查找）。
- `reconcile_with_store` 输出 `ok=true`、`exported_rows=46`、`school_call_backed_rows=44`、`school_call_denominator=44`，26 项检查全 `matched=true`。

## 失败行处理与 run lineage

`data_factory/node_export.py::_finalize_row` 的机械判定顺序：

1. 有 `quarantine_reasons` → `quarantine`，`positive_candidate=false`；
2. `task_outcome != "PASS"` → `negative_task_failure`，`positive_candidate=false`；
3. 诊断行（`row_kind="diagnostic_gap"` 或 `output_kind="gap"`）→ `diagnostic_gap`，`positive_candidate=false`；
4. `validator.verdict != "PASS"` → `negative_local_failure`，`positive_candidate=false`；
5. 其余 → `positive_candidate`，`positive_candidate=true`。

本批真实导出（`quarantine=0`）：

| 来源 | 行数 | task_outcome | 行标签分布 | 说明 |
| --- | --- | --- | --- | --- |
| r5 其余四题（fim / uvarint / csv / acl） | 26 | PASS | 24 positive_candidate + 2 negative_local_failure | 2 条本地 FAIL：`fim leaf-comma_facts r1`、`uvarint leaf-decode_facts r1` |
| r5 git（`rd09:git-masked-projection-gate`） | 10 | **FAIL** | **10 negative_task_failure** | 独立验收 6/7 FAIL 的整条轨迹，全部保留为负向/失败行，无一进入正向训练行 |
| r6 git（`rd09:git-masked-projection-gate`） | 10 | PASS | 8 positive_candidate + 1 diagnostic_gap + 1 negative_local_failure | diagnostic=`identity r1 gap`；local FAIL=`leaf-gate_facts r1` |
| **合计** | **46** | 5 PASS root + 1 FAIL root | 32 positive / 10 neg_task / 3 neg_local / 1 diagnostic | 本地 validator FAIL 共 4 行（含 r5 git 的 leaf-gate r1） |

- 同一题 r5 FAIL 与 r6 PASS 均实际导出：r5 git 10 行 `run_id=rd09-trial-20261230-r5`、r6 git 10 行 `run_id=rd09-trial-20261230-r6`，`export_id` 无交集，未合并覆盖；两者同属 `rd10-group:5d6d7247...`（同一 root task），保证按组切分时不会把同一题拆到不同 split。
- 8 条 multi-round 待定项见下节；L2 `implement` 计划行（`local_plan`）共 6 行：5 行在 PASS 轨迹为 `positive_candidate`，1 行在 r5 git 轨迹为 `negative_task_failure`；6 行 `business_status=UNKNOWN`、`node_closed=false`、validator PASS 均原样保留（代码节点由 L3 关闭，不伪造成业务 PASS）。

## L2 多轮反馈（6 条后轮均引用真实前轮 validator）

| run | root task | node | round | change_kind | feedback_ref（前轮 validator） | 前轮 verdict | 本轮 verdict / 标签 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| r5 | `rd09:fim-trailing-comma` | `leaf-comma_facts` | 2 | feedback | `l2:4e3b869d...` | FAIL | PASS / positive_candidate |
| r5 | `rd09:ablation:uvarint_cursor` | `leaf-decode_facts` | 2 | feedback | `l2:01389052...` | FAIL | PASS / positive_candidate |
| r5 | `rd09:git-masked-projection-gate` | `leaf-gate_facts` | 2 | feedback | `l2:3c4de6e1...` | FAIL | PASS / negative_task_failure |
| r5 | `rd09:git-masked-projection-gate` | `identity` | 2 | gap | `l2:91d4c4a1...` | UNKNOWN | PASS / negative_task_failure |
| r6 | `rd09:git-masked-projection-gate` | `leaf-gate_facts` | 2 | feedback | `l2:5f03c7e6...` | FAIL | PASS / positive_candidate |
| r6 | `rd09:git-masked-projection-gate` | `identity` | 2 | gap | `l2:c01552ef...` | UNKNOWN | PASS / positive_candidate |

- `test_05_multi_round_l2_feedback_and_l3_links` 逐行断言：`feedback_ref == 前一轮 validator_refs[0]`、`input.visible.feedback.ref == feedback_ref`、`feedback_evidence.prior_validator_verdict == 前轮 verdict`；round 1 行 `feedback_ref=null`、`feedback_evidence=null`、`input.visible.feedback=null`。
- `gap` 变更的 identity r2 行，其 `input.visible.feedback.gap_response` 含真实 L0 `request_id`/`response_id`/`facts`；`test_06` 断言其 `facts` 与同一 run 的 L0 行 `output.facts` 相等（`commit_id=2add41a55bde...`）。
- 6 条 L3 的 `feedback_ref` 全部命中同节点前序 L2 行的 `validator_refs`（`test_05` 断言）；无 L3 失败回流行（`l3_comp_flows=0`），不捏造。

## L3 局部实现与 L0 上行询问/恢复

- L3 共 6 行（r5 5 + r6 1），每行 `work_item_id` 为 `node-round:...`，并在 `provenance.l3_work_item_id` 保留 `l3-work:...`、`behavior_ref`、`behavior_evidence_refs`、`authority_ref`、`authorized_reads/writes`、`dependency_bindings`、`local_check_refs`、`patch_refs`；`output` 与 Store 中真实教师响应 artifact 完全一致；validator 聚合 `local_checks` 工件。r5 git 的 L3 虽本地公开检查 PASS，但 root 终态 FAIL，故该行保持 `negative_task_failure`（不因本地 PASS 追认整体通过）。
- L0 共 2 行（r5 1 + r6 1），均为 git 题 `identity` 节点的 `PROJECT_ARTIFACT` / `found` 查找：输入为 `l0_rec_requests` 的 `request_id`、`gap_key`、`description`、`requested_fact`、`work_item_id`、`graph_revision`、`node_version` 与 `l0_rec_steps` 步骤；输出为 `l0_rec_responses` 的 `facts` + `source_refs`；`validator_refs` 为 `l0_rec_steps:<id>`；`provenance.triggered_by_l2` 记录触发该 L0 的 L2 invocation/round。
- L0 行没有 `round`/`attempt`（`l0_rec_requests`、`l0_rec_steps`、`l0_rec_responses` 三表均无该列），导出时如实置 `null`，未用相邻 L2 轮次冒充 L0 attempt；详见缺口清单。

## 泄漏检查结果

- 隐藏 token 来源（与 RD-09 runner 可见性审计同源）：`data_factory/rd09_trial.py::_masked_fim_spec` 的 13 个 FIM 隐藏 token；`data_factory/rd09_trial.py::_task_git` 的 7 个遮蔽 diff token。
- `data_factory/node_export.py::leak_scan` 对 46 行扫描 231 次 token 匹配（`checked_rows=46`、`checked_tokens=231`），`status="PASS"`、`matches=[]`。扫描范围：每行除 L3 `output` 外的全部字段（含 `input.system`、`input.visible`、`validator`、`feedback_evidence`、`provenance`、`outcome`）；L3 `output` 是模型生成的局部实现 completion（监督目标），不当作输入；另在 `test_07` 中验证 `hidden_body` 全文不出现在任何 `input` 或 L3 非 output 字段。
- oracle 细节检查：`test_07` 用 `leak_scan(..., skip_output_layers=())` 对全部字段扫描 oracle 专属 marker（`computes_acceptance`、`digest_none_when_skipped`、`guards_compact_projection`、`rd09-independent-hidden-oracle`、`oracle_ref`），`matches=[]`；并断言任何导出行与 manifest 文本中不出现 `oracle` 字样、不出现 oracle 检查名。导出只携带 root `task_outcome` 标签（PASS/FAIL），不携带 summary 中的 `oracle` / `oracle_ref` 详情。
- FIM 隐藏答案正文（937 字符）不出现在任何行输入/元数据；git 7 个遮蔽 diff token 不出现在任何 git 行输入；L3 `output` 与 Store 唯一候选响应 artifact 逐字段相等（`test_07` 断言），非从 oracle 复制。
- 二次证据：两个 run 的 `summary.json` 中 `visibility_audit` 均为 `status=PASS`、`matches=[]`（r5 git `checked_payloads=15`、r6 git `checked_payloads=15`）；RD-10 导出又在其上增加了导出侧独立扫描。

## 同源组隔离与切分

- 组 ID：`rd10-group:` + `digest(["rd10-root-group-0.1", root_task_id])`；**同一 root task 跨 run 同组**，不同 root 不同组；每行 `group_split` 由 `split_for_group(group_id)` 确定性生成（`test=0`、`validation=1`、其余 `train`）。
- 共 5 组（本批哈希落点均为 `train`）：

| root task | 行数 | split | run_ids | 标签分布 |
| --- | --- | --- | --- | --- |
| `rd09:fim-trailing-comma` | 7 | train | r5 | 6 positive + 1 negative_local_failure |
| `rd09:ablation:uvarint_cursor` | 7 | train | r5 | 6 positive + 1 negative_local_failure |
| `rd09:git-masked-projection-gate` | 20 | train | r5, r6 | 8 positive + 10 negative_task + 1 diagnostic_gap + 1 negative_local_failure |
| `rd09:ablation:canonical_csv_row` | 6 | train | r5 | 6 positive |
| `rd09:ablation:acl_decision` | 6 | train | r5 | 6 positive |

- 参考读取器 `NodeTrainingConsumer.by_group()` / `select_split()` 只能按整组选择；`test_09` 断言组内 split 唯一、组间 root 唯一、三类 split 合计 46 行；r5 git 与 r6 git 在同一组中可分别按 `run_id` 与标签过滤。

## 参考训练消费读取器（消费验证）

`data_factory/node_export.py::NodeTrainingConsumer` 从导出目录读回 `manifest.json` + `nodes.jsonl`：

- 校验 manifest 边界（三个 false、`offline_only=true`、`formal_admission=not_performed`）、`nodes.jsonl` sha256、`row_count`、`layer_counts`、`groups`、重复 `export_id`；
- 每行 `validate_node_row`：必填字段、schema 版本、layer/role 一致、边界三 false、`export_id` 确定性派生、`group_id`/`group_split` 派生、validator verdict、L2 round>1 必须有 `feedback_ref`、positive 与 task/validator/quarantine 的一致性；
- `verify_evidence`：46 行证据引用全部可解析（`ok=true`、`checked_rows=46`、`errors=[]`、`synthetic_l1_validator_refs=12`）；
- `reconcile_with_store`：对回 Store 实际调用/轮次分母，`ok=true`；
- `consume_rows`：仅当 schema 合法、未 quarantine、`label="positive_candidate"`、`task_outcome="PASS"`、`validator.verdict="PASS"`、输入/输出/validator 证据齐全、且 L2/L3 反馈链可交叉验证时，才产出正向训练行；本批 **32 条正向、14 条排除**：
  - `label:negative_task_failure` 10、`label:negative_local_failure` 3、`label:diagnostic_gap` 1。
- `test_08` 额外注入 5 类非法/缺证/诊断行验证不会自动纳入正向行：缺 `validator_refs`、positive 但 validator FAIL、positive 但 task FAIL、positive 但带 quarantine、round-2 篡改 `feedback_ref`（`invalid_feedback_link`）；并验证篡改 `nodes.jsonl` 后 sha256 校验失败。

## 对照 v0.2 §4.2「独立训练视图」与 §2.2「分层消费与追溯」

| v0.2 要求（原文判据） | RD-10 证据与结果 | 结论 |
| --- | --- | --- |
| §4.2「L1 分解和修订、L2 单节点初判及反馈修订、L3 局部实现、L0 及各层上行询问均实际导出并成功由真实/参考训练消费读取」 | `export_node_views` 输出 46 行（L1 12 / L2 26 / L3 6 / L0 2）；`NodeTrainingConsumer` 读回 schema 校验通过、证据校验通过、消费出 32 条正向行（L0 1 / L1 10 / L2 16 / L3 5）。L1 修订 0 行、L3 失败回流 0 行见缺口清单（Store 真实分母为 0，未捏造）。 | 已导出/已消费；修订与回流场景未覆盖 |
| §4.2「同源组隔离」 | 5 个 group_id 按 root task 生成；同一 root 的所有行同组同 split；git 题 r5 FAIL 与 r6 PASS 同组、不同 `run_id`/`export_id`；`by_group()`/`select_split()` 按整组切分。 | 成立 |
| §4.2「历史条件不被后见信息覆盖」 | L1/L2/L3 的 `input` 逐字段等于调用时持久化的教师请求 artifact（`system` + `visible`），并校验 `request_digest`；L2 `visible` 同时等于 `l2_reason_artifacts.projection.input`；round-1 输入不含后续输出/反馈；r6 git 修订后的 guide 文本不在任何 r5 行输入中出现。 | 成立 |
| §4.2「训练消费与原始 Trace/Store 对账，非法/缺证/诊断行不被自动纳入训练」 | `reconcile_with_store` 26 项检查全部 matched：L1/L2/L3 行 = 对应表 = `node_round_items` = `rd09_school_calls`；L0 行 = `l0_rec_requests` = `l0_rec_responses`；44 个学校调用行 = 44 次真实调用。`consume_rows` 排除全部负向/诊断/非法行，注入非法行测试均排除。 | 成立 |
| §4.2「禁止事后捏造分解、多轮或反馈」 | 全部行由 Store 现存表逐行构建；L1 修订、L3 回流缺失如实列为 0 行；不构造任何 Store 中不存在的轮次；L2 后轮必须命中 `node_round_items` 前轮 `validator_refs`。 | 成立 |
| §2.2「分层消费与追溯：L1 分解/修订、L2 推理/多轮、L3 局部实现、L0 信息恢复及各层缺口分别导出」 | 每层独立成行并以 `layer` 区分；每行含 `root_task_id`/`node_id`/`work_item_id`/`round`/`attempt`/`feedback_ref`/`validator_refs`/`export_id`/`run_id`/`source_store`/`request_ref`/`response_ref`；缺口（L1 修订、L3 回流、L0 工具/ASK_USER 分支）在报告单列并在 `row_kind`/`outcome` 保留原态。 | 成立（缺口已列明） |
| §2.2「任何行能回溯整个相关节点因果链，输入只含当时可见事实」 | 行内 `input` 为调用时请求快照；`feedback_evidence` 记录前轮 validator 结果或 gap_response；`provenance` 记录源调用、L1 事件、L2 projection/output/validator、L3 工作项/行为/权限绑定、L0 请求/步骤/响应与触发它的 L2 轮次；`verify_evidence` 46/46 可解析。 | 成立 |
| §4.1 第五条「分层数据导出、训练消费与原始 Trace/Store 对账…禁止事后捏造分解、多轮或反馈」 | 本报告给出 46 行与 Store 实际分母、失败行处理、泄漏结果、6 条真实多轮反馈和缺口清单；未改动源 Store/JSONL（`test_01` 对源目录全部文件做 size/mtime/sha256 前后比对一致）。 | 成立 |

## 未覆盖/缺口清单（如实列出，未捏造）

1. **L1 分解修订行 0 条**：`runs/rd09-trial-20261230-r5/index.sqlite` 与 `r6` 的 `l1_decomp_feedback` 均 0 行；所有 `l1_decomp_events.payload.feedback_ref` 与 `node_round_items`（role=L1）的 `feedback_ref` 均为 `null`。Store 字段支持修订记录，但真实 run 未触发“L1 被质疑并修订”，因此导出 L1 修订行 0 条，不补造。
2. **L3 失败回流行 0 条**：两个 Store 的 `l3_comp_flows` 均 0 行；6 条 `l3_comp_work` 全部 `status=DONE`、`local_verification=PASS`、`failure_class=null`、`flowback_id=null`。不存在“L3 局部失败 → 回 L2 修订”的真实轨迹，导出 L3 回流行 0 条。
3. **L0 只有项目工件直查分支**：2 条请求（r5/r6 git `identity`）的 `l0_rec_steps` 均为 `stage=PROJECT_ARTIFACT`、`outcome=found`；无 `AUTHORIZED_TOOL`/`ASK_USER` 步骤，无 `WAITING` 未决请求。`l0_rec_requests`/`l0_rec_steps`/`l0_rec_responses` 三表没有 `round`、`attempt`、`validator_refs` 列——导出时 `round=null`、`attempt=null`，`validator_refs` 使用 `l0_rec_steps:<step_id>` 行引用，validator 证据来自步骤与响应本身，而不是独立 validator 工件。
4. **L1 validator 引用为合成 ID**：`node_round_items.validator_refs`（L1）形如 `l1-decomp:<digest>/validator`，并非内容寻址 artifact；实际准入证据在 `l1_decomp_events`（`status=ACCEPTED`、`fingerprint`、`input_revision`/`output_revision`）与 `node_graph_revisions` 快照。导出在 `validator.evidence_ref` 记录 `l1_decomp_events:<invocation_id>`、在 `validator.graph_snapshot_digest` 记录图快照摘要，`verify_evidence` 统计 `synthetic_l1_validator_refs=12` 并校验 L1 事件存在。
5. **L1 事件/轮次 ID 与学校调用 ID 不一致**：`l1_decomp_events.invocation_id` 与 `node_round_items.invocation_id` 形如 `...:L1:root:root:r1:a1`（无 `:f0:`），而 `rd09_school_calls.call_id` 形如 `...:L1:root:root:r1:f0:a1`。`_match_l1_call` 按 task/node/revision/attempt 派生匹配；12/12 唯一命中，且教师响应与 `l1_decomp_events.proposal` 完全一致（`test_04` 断言无 quarantine）。
6. **L2 `local_plan` 行语义**：6 条 L2 implement 计划行（r5 5 + r6 1）validator 检查 `PASS`，但 `receipt.business_status=UNKNOWN`、`node_closed=false`（代码节点要到 L3 才关闭）；导出保留这两个字段原值，按“validator PASS + task PASS + 非 gap”归为正向候选（5 条为 positive_candidate，r5 git 1 条为 negative_task_failure）。消费读取器同时保留 `business_status`/`node_closed` 供下游按需收紧。
7. **组合阶段未作为独立层行导出**：`l3_comp_orders`（5+1 行 `WIRING_COMPOSITION`）与 `node_graph_evidence`（25+6）不在 RD-10 要求的 L1/L2/L3/L0 四层内；本导出仅使用其 `task_outcome` 之外的 summary 终态生成标签，不复制 oracle 细节。
8. **本批 5 个 group 的哈希 split 均为 `train`**：`split_for_group` 为确定性 10 分桶（0=test、1=validation、其余=train），本批 5 个 root task 恰好全落 `train`；组隔离与按组切分能力已由 `test_09` 验证，但本批不含 validation/test 行，不伪造抽样。
9. **L2 `parent`/`sibling` 图版本细节**：行内保留 `provenance.projection_change_kind`、`change_ref`、`node_round_items.graph_revision/node_version` 未单独展开为顶层字段；如需按图 revision 追溯，可从 `l2_reason_artifacts.projection` 与 `node_graph_revisions` 回查（两者均在源 Store 原样保留，未修改）。

## 对 BIR/BCS 机制的改动

零。`node_export.py` 只读 RD-09 Store 并生成独立离线 JSONL；未改动冻结 BIR v0.2、BCS v0.1、Primitive v0.2、lw/0.1、oracle、Validator、公开局检、既有 `dataset_export.py`/`eight_views.py`，也未改 `rd09_trial.py`。

## 测试改动与验收

- 新增 `tests/test_node_export.py`（10 项，未改既有测试，跳过 0 项，放宽断言 0 项）。
- 测试内容：
  1. `test_01_source_stores_unchanged_read_only`：导出前后源 Store 全部文件（`index.sqlite`、`summary.json`、`artifacts/*.json`）size/mtime/sha256 快照逐项一致。
  2. `test_02_boundary_and_manifest`：三 false 边界、manifest 字段、46 行/各层与标签计数、无重复 `export_id`。
  3. `test_03_layer_counts_reconcile_with_store_denominators`：r5/r6 各层行数与独立只读 SQL 查询的 Store 分母一致；`reconcile_with_store` 全匹配；每行可追溯字段齐全。
  4. `test_04_failure_rows_and_run_lineage`：r5 git 10 行全负向、r6 git 8 正向 + 1 诊断 + 1 本地失败；r5 其余四题 24 正向 + 2 本地失败；r5/r6 git 同组不同 run、`export_id` 不重叠；L1 `:f0:` 连接 12/12、无 quarantine。
  5. `test_05_multi_round_l2_feedback_and_l3_links`：6 条 L2 后轮逐条命中前轮 validator、投影 feedback ref 一致、gap_response 存在；L3 feedback 命中 L2 validator；r5 git multi-round 保持负向。
  6. `test_06_inputs_are_historical_visible_snapshots`：L1/L2/L3 输入等于实际请求 artifact（含 `request_digest` 校验），L2 输入等于 projection artifact；round-1 输入不含后轮输出/反馈；r6 修订 guide 文本不在 r5 行中；L0 facts 流入 identity r2 gap_response。
  7. `test_07_leak_check_no_masked_diff_or_oracle_or_hidden_answer`：FIM/git 隐藏 token 扫描 `PASS`（46 行 / 231 次）；完整 FIM 隐藏正文不在任何输入/非 L3 输出；oracle 专属 marker 全字段 0 命中；行与 manifest 不含 `oracle` 字样；L3 `output` 等于 Store 响应 artifact。
  8. `test_08_reference_consumer_excludes_non_positive_and_invalid_rows`：参考读取器只输出 32 条正向行、排除 14 条；L2 `local_plan` 行保留 `business_status=UNKNOWN`/`node_closed=false`；5 类非法/缺证/诊断注入行被排除；篡改 `nodes.jsonl` 触发 sha256 失败。
  9. `test_09_group_isolation_and_group_splits`：5 组、组内 split 唯一、git 组含 r5+r6 的 20 行、`select_split` 合计 46。
  10. `test_10_static_no_teacher_credentials_or_mutable_store`：导出模块源码不含 `httpx`/`SchoolNodeClient`/`.env`/`UNIVERSITY_`/`api_key`/`environ`/`Store(`/试点函数名（`flatten`/`chain`/`from_iterable`），无 `assert` 语句（`-O` 安全）；导出产物存在。
- 验收命令与结果（只跑定向，未跑全量，按任务指令）：
  - `.venv-df/bin/python -B -m unittest tests.test_node_export -v` → **Ran 10 tests，OK（10/10）**，用时 0.304s。
  - `.venv-df/bin/python -B -O -m unittest tests.test_node_export -v` → **Ran 10 tests，OK（10/10）**，用时 0.309s。
- 本轮未运行全量套件、D1/D2、冻结审计（任务明确只跑定向双模）；不宣称全量验收。

## 边界重述

- `training_eligible=false`、`production_enabled=false`、`formal_export=false`、`formal_admission=not_performed`；本导出是隔离离线视图，不是正式训练数据准入结论，不表示正式生产或正式导出已开放。
- 零真实教师调用；未读取 `.env`/密钥；未改冻结 BIR/BCS/Primitive、lw/0.1、oracle、校验器；未改 `TODO.md`；未执行 `git add/commit/push`；未修改 `runs/` 源 Store/JSONL，也未提交 `runs/`、`ARA-R`、`LW01` 相关文件。
