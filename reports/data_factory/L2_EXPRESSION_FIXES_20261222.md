# L2 表达式修正（df-l2-expression-fixes，离线）

- 日期：2026-12-22
- 工单：`/tmp/l2-quality-orders-20261222.md` 第 1 张（离线）；规格：`/tmp/MINARI_L2_QUALITY_20261222.md`
- 状态：**离线代码修正完成；定向与 D1/D2 通过；全量常模/-O 各 1156 项中 1149 OK、6 项沙箱 loopback socket 环境 ERROR、1 项既定 skip，沙箱外复核见 §7.1）**；未发真实 API 请求，未改 `docs/ARA-R-proposal-20261217.md`
- 训练资格：所有新增/修改记录保持 `training_eligible=false`；不进入正式训练导出

## 0. 结论先行

1. 已在无 API 调用下重读 `/tmp/minari-df-l2-gap-20261221` 的 C1/C2/NL 与共享 L1 Store，恢复六题原始 L2/L3 响应、失败字段、候选列表、投影与账本错误；原始 HTTP 请求头/完整 prompt 未在 Store 持久化，归因限制见 §0.3。
2. P0-1 已落地：Harness 确定性补全 `schema_version`/`target`/提案 `related_task`/唯一目录 `revision`/L3 `path`/`base_hash` 等上下文回显字段，完整记录 `harness_context_fill`，原始模型输出保留不变；不补 `return`、`proposal_ref`、依赖等语义字段。提案样板字段改为可选并由 Harness 规范化；L3 交接去重并压缩；独立 `behavior_plan_schema` 不再重复整段 BIR/BCS 文法；参考候选与正式候选使用互斥权限标志，C2 不再把检索到的参考候选自动写入 `primitives`。
3. P0-3 已落地：实验策略明确 `plan_fidelity_required=false`、首过冻结、修复前先冻结首过、至多一次可选诊断性修复单独统计；传输/429/402/5xx/中断分别归类；路由回退只允许同一模型，不一致则拒绝并留痕；L3 自报 `adopted` 不再当作已验证复用，新增确定性代码/编辑/行为契约证据审计，无法确认记 `unknown`。
4. P0-4 已落地：`source_refs` 原样完整携带（含真实 CP 的 `commit`/`git_blob`/`start_line`/`file_sha256` 等），缺失标 `PENDING_REVIEW`，合成夹具显式标 `EXPERIMENT_ONLY` 且不伪造 commit；`source_provenance.promotion_eligible=false` 时 `primitive_ingest.promote` 拒绝晋升；`reuse_value` 必须显式评估；整题 PASS 只作为 `whole_task_patch_context_only` 上下文，不能当作每个提案的独立测试证据；支持按行为子区域和父 Primitive/变体关联。
5. 验证结果（详见 §7）：定向测试全绿；D1/D2 6/6；全量常模与 `-O` 模均为 1156 项、1149 OK、6 项当前沙箱 loopback socket `PermissionError`、1 项既定 skip；冻结检查本身未报违规。双模“全绿”受环境阻塞，不能写成已完成。

## 1. Store 离线归因（无 API）

读取路径：`/tmp/minari-df-l2-gap-20261221/{C1,C2,NL,shared-L1}/index.sqlite` 及其 `artifacts/*.json`。未启动网络客户端、未调用模型、未改写 Store。

### 1.1 六题原始 L2/L3 失败与错误字段

| 题目 | C1 L2 | C2 L2 首过 | C2 修复/服务端 | C2 L3 / 终局 |
|---|---|---|---|---|
| `ablation:uvarint_cursor` | ACCEPTED | `SCHEMA_ERROR`：`$.return` 为逗号连接的两个符号，不匹配单引用 pattern | DeepSeek 修复 `VERIFIED` | L3 ACCEPTED；COMPLETED |
| `ablation:canonical_csv_row` | ACCEPTED | `SCHEMA_ERROR`：`proposal_ref` `prop_validate_input_types` 未在 `proposals` 声明 | 修复 `VERIFIED` | L3 ACCEPTED；COMPLETED |
| `ablation:fnv1a_shard` | ACCEPTED | `SCHEMA_ERROR`：`proposal_ref` `prop_validate_key` 未声明 | 修复 `PROVIDER_ERROR`：`provider HTTP 402`（账本估算 Token 12,617） | 无有效 L3；`SCHEMA_REJECTED` |
| `ablation:acl_decision` | attempt1 `INFRASTRUCTURE_ERROR`（`InterruptedCall`，结果/用量 unknown）；attempt2 `SCHEMA_ERROR`：提案 `related_task` 写成了中文任务描述而非 `ablation:acl_decision`；修复 `VERIFIED` | `SCHEMA_ERROR`：`$.return` 逗号连接四个符号 | 修复 attempt2 `REJECTED`：`proposal_ref` `prop_validate_top_level` 未声明 | 无有效 L3；`SCHEMA_REJECTED` |
| `ablation:semver_bump` | ACCEPTED | `SCHEMA_ERROR`：`proposal_ref` `prop_validate_semver` 未声明 | 修复 `VERIFIED` | L3 ACCEPTED；COMPLETED |
| `ablation:window_max` | ACCEPTED | `SCHEMA_ERROR`：`proposal_ref` `prop_validate_values` 未声明 | 修复 `VERIFIED` | L3 `SCHEMA_ERROR`：`$.base_hash` 输出 72 位，投影上下文为 64 位 `4de1a544...0dcee`；无有效消费记录 |

补充确定性事实：

- C2 六题 L2 投影的候选列表都是 `formal_candidates=[]`、`reference_candidates=10`；原代码 `_prepare_l2_projection` 把这两类候选一起放进 `projection['primitives']`（每方 10 个），使“仅参考”候选事实上获得了 `primitive_ref` 许可。依据：旧 C2 projection artifacts 中 `primitives` 与 `reference_candidates` 均为 10 个 ID，且候选行均为 `binding_authorized=false`、`executable=false`。
- C2 六题原始 L2 输出中 4/6 省略 `schema_version`（`uvarint_cursor`、`fnv1a_shard`、`semver_bump`、`window_max`）；`acl_decision`/`canonical_csv_row` 显式给了 `schema_version`。依据：C2 artifacts 原始响应。
- C2 L2 窄输出 Schema 每题为 8,179–8,208 字符；`behavior_plan_schema()` 基线为 16,351 字符，其中 5 个 `$defs` 包含轻型计划未使用的完整 BIR `expression`/`statement`/`body` 文法（仅 `profile_type` 为 903 字符）。依据：`data_factory/l2_behavior_plan.py` 的 `behavior_plan_schema` 与旧投影 Schema 物化。
- 共享 L1 账本/Store 记录到 6 次重试事件（4 次 `transport`、2 次 `rate_limit`）和 2 次同模型免费路由回退；旧报告将“传输/429 重试”合并展示，未细分 402 与 429。依据：`shared-L1` Store 的 `l2-ablation-retry-attempt`、`l2-gap-route-fallback` 与 `trace_calls`。
- `window_max` 旧 L3 投影 30,398 字符、`plan_handoff` 22,197 字符；旧 handoff+投影中按规范化义务文本统计 87 次提及、39 个唯一项（48 次额外重复）。依据：旧 C2 L3 projection artifact 与其 `plan_handoff`。

### 1.2 原始失败与语义错误的分工

- 以下属于格式/回显字段，可由 Harness 确定性补齐并留痕：缺失 `schema_version`、错误回显 `target`、提案 `related_task`、唯一目录 `revision`、L3 `target`/`path`/`base_hash`。
- 以下属于语义或引用错误，未自动修复：逗号连接的 `return`（多返回值需要先定义局部输出 ID，不能偷改语义）、未声明的 `proposal_ref`（模型写了 `prop_*` 但 proposal 名为 `*`）、L3 输出与投影 `base_hash` 冲突（本次已由上下文回显字段策略覆盖并记录冲突，不改变代码语义）。
- 402 是修复提供方（DeepSeek）的服务端错误，不是模型推理错误；429/传输/中断同样不计入推理错误。

### 1.3 Store 证据缺口

- TraceLedger 持久化了原始响应体、失败摘要、投影、调用状态与 Token；没有持久化完整 HTTP 请求体、请求头或服务端原始错误正文。因此本报告能确认 `provider HTTP 402` 等账本摘要，不能还原服务端原始 JSON 错误正文。
- C1 `acl_decision` L2 attempt1 为 `interrupted-unknown-outcome`，Store 只能确认原进程退出且用量未知；账本中的 `total_tokens=0` 只是占位，不代表零成本。

## 2. P0-1：降低表达负担，保留行为语义

### 2.1 Harness 上下文回显填充（可追踪）

- 新增 `data_factory/l2_behavior_plan.py::fill_behavior_plan_context` 与 `data_factory/layered_harness.py::fill_role_context_defaults`。原文契约：
  - `fill_behavior_plan_context`: “Only uniquely determined fields are touched: schema version, target, missing L1 references, proposal target echo, and unique catalog revisions. Semantic choices (return shape, dependencies, states, constraints and behavior steps) are never repaired here.”
  - `fill_role_context_defaults`: “Fill deterministic, context-owned echo fields before validation. ... Semantic choices are never repaired.”
- 实际填充字段：
  - L2 `l2_behavior_plan`：`schema_version`、`target`、缺失的 `goal_ref`/`contract_ref`（上游 L1 存在时）、每个 proposal 的 `related_task`、授权且非 reference-only 的 `primitive_ref.revision`（投影中该 ID 的唯一 revision）。
  - L2 `l2_natural_plan`：`schema_version`、`target`。
  - L3 `l3_local_edit`：`target`、`path`、`base_hash`（来自 projection 或 `plan_handoff.edit_boundary`）。
- 可追踪性：每次填充产生 `{field, action, value_digest[, previous_digest]}`；`StatelessRoleInvoker.invoke` 将其写入 `layered-role-trajectory.harness_context_fill` 与返回 envelope 的 `harness_context_fill`（`traceable=true`）。原始模型输出仍保存在 `raw_ref`，不会被覆盖；`adapted_ref`/`message_ref` 才含填充后的值。
- 不补语义：`return`、`proposal_ref`、`inputs`/`output`、依赖、约束、行为状态、`contract_change` 等不被自动修正。上述 C2 `uvarint_cursor`/`acl_decision` 的逗号 `return` 仍会失败，且现在返回具体 `$.return` 与 hint。

### 2.2 常量提案去重复描述与 Schema 压缩

- `data_factory/l2_behavior_plan.py::_proposal_schema` 将必需字段缩到 `kind/name/needed_function/inputs/output/requires/ensures/effects`；`normalize_plan_proposal` 只补确定性样板字段（`use_case`/`applicability`/`gap_reason`/`possible_providers`/`validation_plan`/`related_task`/`related_failures`），并在 `stage_plan_proposals` 的 `harness_normalization` 中留痕。原文：“The original plan proposal is not rewritten. Semantic fields (name, inputs/output, contracts, effects) are never invented.”
- `behavior_plan_schema` 仅保留 `profile_type` 作为 `$defs`，不重复 BIR 表达式/语句文法；独立 Schema 从 16,351 降至 7,943 字符。
- `l2_gap_experiment.structured_l2_prompt`、`nl_l2_prompt`、`l3_prompt_for_group` 改为实验专用精简 prompt，不再把原通用 L2 中不存在的 BIR/bind/plan 分支与大段要求重复追加。
- `data_factory/l3_plan_handoff.py::build_l3_plan_handoff`：
  - 对 L1 契约/目标义务、任务约束、待实现行为义务与 proposal ensures 做规范化去重；`deduplication` 字段记录 `duplicate_obligations_removed`、`plan_compacted`、`proposal_descriptions_compacted`。
  - `l2_plan.plan` 只保留结构骨架（步骤的输入/输出/控制/依赖/引用，不对实现义务重复 constraints/verification）；`pending_behaviors.proposal` 只保留必要契约字段，不重复完整 14 字段建议样板。
  - `_build_handoff_and_l3_projection` 不再把 `non_droppable_constraints` 再次拼接到 L3 projection `constraints`（该字段已由 `plan_handoff` 承载）。
  - 同一份 C2 `window_max` 保存计划离线重建：`plan_handoff` 22,197 → 17,807 字符；等价 L3 投影 30,398 → 23,087 字符；规范化义务/约束提及 87 → 44 次（唯一项 39，额外重复 48 → 5）；`l2_plan.plan` 4,064 → 801 字符；pending proposals 2,057 → 1,245 字符。此为静态重建测量，不代表真实模型 Token 重新计费。

### 2.3 候选权限互斥与未授权参考

- `data_factory/retrieval_v012.py::permission_flags` 为每个候选生成显式互斥字段：`formal_candidate`、`reference_only`、`plan_reference_allowed`、`binding_authorized=false`、`executable=false`、`mutually_exclusive=true`。原文：“Retrieval itself never grants plan or binding authorization.”
- `data_factory/l2_behavior_plan.py::apply_candidate_permissions` 只有“formal candidate 且存在于 projection.primitives 显式授权列表”时 `plan_reference_allowed=true`；`projection.primitive_permissions` 汇总 `authorized_plan_refs`、`formal_candidate_ids`、`reference_only_ids`、`plan_reference_allowed_ids`。
- `data_factory/l2_gap_experiment.py::_prepare_l2_projection` 的 C2 不再将检索候选写入 `primitives`，原文注释：“Do not copy them into projection.primitives: that would silently authorize reference candidates merely because they appeared in the candidate list.”
- `validate_behavior_plan` 对 reference-only 的 `primitive_ref` 报 `BEHAVIOR_PLAN_PRIMITIVE_REFERENCE_ONLY`，`field=$.steps[i].primitive_id`、`error_class=AUTHORIZATION`；不再仅因 ID 在候选列表里而允许计划绑定。
- L3 handoff 的 `selected_primitives` 携带 `permission`、`reference_only`、`plan_reference_allowed`，并固定 `binding_authorized=false`、`executable=false`；L3 prompt 明确参考候选可局部实现/适配，不得声称调用已认证 Primitive。

### 2.4 格式与语义错误分离

- `BehaviorPlanError` 增加 `code`/`field`/`error_class`（`FORMAT`/`AUTHORIZATION`/`REFERENCE`/`SEMANTIC`）；`LayeredSchemaError` 透传这些诊断字段，不再把 BehaviorPlanError 压成无字段的通用 `L2: ...`。
- `_best_jsonschema_error` 对步骤 `oneOf` 按 `kind` 深挖具体字段；`layered_harness._selected_kind_branch` 对 L3 `oneOf` 按 `kind` 选分支并报告内部错误。旧 `window_max` L3 原始输出经新校验可确定命中 `$.base_hash` 的 `const` 期望/实际，而非泛化的 “not valid under any of the given schemas”。
- `l2_gap_experiment._error_diagnostics` 将错误码、字段、错误类写入任务结果（`failure_error_code`、`failure_field`、`failure_error_class`）；`l3_summary`/`l2_summary` 保留校验阶段结果。仍只允许每题每组一次可选修复，不无限重试。

## 3. P0-3：统一评价与修复政策

### 3.1 同一任务级义务与可选自证

- `data_factory/l2_gap_experiment.py::EVALUATION_POLICY` 原文：`'same_task_obligations': True`、`'same_hidden_oracle': True`、`'first_pass_frozen': True`、`'diagnostic_repair_excluded_from_first_pass': True`、`'plan_fidelity_required': False`。
- `_build_handoff_and_l3_projection` 对 C1/C2/NL 统一传 `require_fidelity=False`；`l3_prompt_for_group` 不再按组要求 C1/C2 额外逐项自证。`plan_handoff.verification_mapping` 仍保留同一任务级 L1/任务/计划义务映射，隐藏业务断言仍是同一套。
- `l3_plan_handoff.audit_l3_plan_fidelity` 对未提供可选 `plan_fidelity` 的情况返回 `faithful=None`、`plan_fidelity_observed=False`、`consumption_classification='not_observed'`；不会把“未观测”写成“已核实”。原文：“Do not call plan adherence verified; task-level correctness is judged by the shared hidden verification.”
- `interface_verified` 与 `plan_consumption_verified` 分开：前者表示 L3 输出通过接口/编辑边界校验并到达，后者只表示显式自报经审计无违规；均不冒充复用执行证据。

### 3.2 自报 adopted 与证据核查分离

- `data_factory/l3_plan_handoff.py::audit_l3_reuse_evidence` 原文：“L3 self-reported ``adopted`` is recorded as declared intent. A static call site may be identified deterministically, but primitive binding/execution is never claimed; unconfirmed reuse is marked ``unknown``.”
- 证据核查包括：编辑前后的 `code_change`（patch/fim 差异、digest）、L3 替换代码静态调用点（AST/正则；若同名被本地定义则记为 `local_implementation_shadow`）、`behavior_contract` 隐藏验证结果（明确 `independent_behavior_evidence=false`）、计划状态仅记 `plan_declared_only_not_execution_verified`。
- `reuse_summary` 分开统计 `declared_adopted`、`static_call_evidence`、`local_implementation`、`unknown`、`verified_reuse=0`、`execution_verified=0`；报告“采用”列使用声明口径，并单列证据口径。

### 3.3 首过独立冻结、诊断性修复单列

- `_run_group_task` 在 L2/L3 层记录 `first_pass_clean`/`l3_first_pass_clean`：一旦 L2 或 L3 发生 Schema 修复，首过停止计入业务断言与到达记录，修复后结果只进入 `post_repair`；`finish` 将 `first_pass.frozen=true`。
- `diagnostic_repair` 显式记录 `{policy: {optional: true, max_per_task_group: 1, excluded_from_first_pass: true, diagnostic_only: true}, triggered, events, verified, post_repair_business_pass}`；组指标与报告单列，不混入首过。
- 回归测试 `test_first_pass_frozen_when_l2_repair_succeeds_and_diagnostic_reported` 覆盖：L2 首过 Schema 失败、修复成功、L3 后业务通过时，首过仍为 0，修复后为通过，诊断性修复单列。

### 3.4 基础设施错误分类与不静默换模型

- `classify_infrastructure_error` 将 `transport`、`rate_limit_429`、`insufficient_balance_402`、`provider_5xx`、`empty_or_malformed_response`、`interrupted_unknown_outcome`、`budget_cap`、`other_infrastructure` 分开；`_infra_breakdown` 按任务/组/全局汇总并保持 `counts_as_reasoning_error=false`。原文：“Separate transport, 429, 402 and other infra failures deterministically.”
- `RouteFallbackProducer` 增加 `fallback_same_model` 检查；模型不一致时不回退，写 `l2-gap-route-fallback-blocked`（`reason=fallback_model_must_match_primary_model`），不计 `fallback_calls`；同模型免费路由仍保留原日志与 `paid_fallback_allowed=false` 标记。没有新增付费模型或静默升级路径。

## 4. P0-4：候选来源、复用价值与证据粒度

### 4.1 source_refs 完整携带与来源门禁

- 旧 `_source_refs_from` 原文要求 `required = {'repo', 'commit', 'path', 'sha256', 'line', 'end_line'}` 且 `if set(row) != required: continue`；C2 实验夹具缺少 `commit`，会在过滤中被整体丢弃。新 `data_factory/l2_behavior_plan.py::_source_refs_intact` 原样 `deepcopy` 列表，不再按旧白名单丢弃真实 CP source_refs；`source_provenance_summary` 只做分类，不改写字段。
- 分类：
  - `COMPLETE_CP`：repo、真实 Git commit（40/64 位 hex）、path、`git_blob`/`blob`、源区间（`start_line`/`line` 与 `end_line`）、内容 hash（`sha256`/`file_sha256`/`function_sha256`）。
  - `EXPERIMENT_ONLY`：显式 `experiment_source=true` 或 `source_kind='synthetic_experiment'`（不要求、也不会伪造 commit）。
  - `PENDING_REVIEW`：其他缺字段/非法来源。
- `record_verified_local_implementation` 将 `source_refs` 原样写入 evidence、proposal 与 link；`source_provenance` 记录 `status`、`promotion_eligible`、`review_required`、`missing_fields`、`per_ref` 与 digest。
- `data_factory/primitive_ingest.py::promote` 增加门禁：`source_provenance.promotion_eligible is not True` 时抛出 `candidate source provenance is pending review or experiment-only; promotion is blocked: ...`；含 `experiment_source=true`/`source_kind=synthetic_experiment` 的 `source_refs` 同样拒绝晋升。没有放宽 license/contamination/independent test 门禁。
- `schemas/primitive_proposal.schema.json` 增加可选 `source_provenance` 结构并扩展 `source_refs` 项以承载真实 CP 字段；现有无 `source_provenance` 的旧测试候选行为不变。

### 4.2 显式复用价值评估

- `record_verified_local_implementation` 的 `reuse_value` 默认值从 `True` 改为 `None`；必须显式传入 `{assessed: true, has_reuse_value: bool, scope: str, rationale: str}`。缺失返回 `reuse_value_assessment_required`；`has_reuse_value=false` 返回 `no_reuse_value`，不生成候选。
- `l2_gap_experiment._task_reuse_value_assessment` 对整题消融夹具给出 `scope='task_local_only'`、`has_reuse_value=false`、`generic_candidate=false` 的显式评估，避免把任务内行为批量标成通用候选；该结果写入 `l3.local_candidate_feedback`。

### 4.3 子区域、父 Primitive/变体与证据粒度

- `record_verified_local_implementation` 新增 `behavior_evidence` 参数，可按 proposal name/ref（或 step id）提供：`source_region`、`independent_test`（`status=PASS` 且 `independent=true` 或带有效 `evidence_ref`）、`parent_primitive_id`/`parent_revision`、`family_id`/`variant_id`。有独立证据时记录 `verification_scope='independent_behavior_test'`；否则 `whole_task_patch_context_only`。
- 整题验证 PASS 只写入 `whole_task_verification_context_only=true`、`shared_patch_context=true`、`shared_patch_behavior_count`，不会写成各 proposal 的独立函数测试。证据状态区分 `INDEPENDENT_BEHAVIOR_TEST_DECLARED` 与 `PENDING_INDEPENDENT_BEHAVIOR_TESTS`。
- 若提供 family/variant/父 Primitive 关系，记录到 evidence/link 并尝试通过既有 `build_family_sidecar`/`attach_candidate_sidecar` 关联；sidecar 失败只记录诊断，不绕过既有硬门禁。
- 回归测试 `test_one_patch_for_two_behaviors_is_whole_task_context_not_independent_evidence` 覆盖一份补丁对应两个行为：两个候选共享同一 `patch_digest`，均 `independent_evidence=false`、`verification_scope=whole_task_patch_context_only`、`promotion_eligible=false`；`test_behavior_subregion_and_family_variant_evidence_are_supported` 覆盖独立子区域与 family/variant。

## 5. 改动清单

- 生产代码：
  - `data_factory/l2_behavior_plan.py`：上下文填充、提案规范化、权限校验、错误分类与字段、来源完整携带、复用评估、子区域/独立证据与反例门禁。
  - `data_factory/layered_harness.py`：角色上下文填充与轨迹留痕、按 kind 分支的字段级诊断、错误码透传、候选 permission/primitive_permissions Schema。
  - `data_factory/retrieval_v012.py`：候选互斥权限标志。
  - `data_factory/l3_plan_handoff.py`：权限/实现字段传递、计划与义务去重压缩、证据化复用审计、可选 `plan_fidelity` 语义。
  - `data_factory/l2_gap_experiment.py`：统一策略、首过冻结、诊断修复单列、基础设施分类、同模型回退门禁、精简 prompt、实验夹具显式合成来源。
  - `data_factory/layered_contrast.py`、`data_factory/l2_ablation.py`：`ProviderCallError` 携带 HTTP 状态/类型，供 402/429/5xx/transport 分类。
  - `data_factory/primitive_ingest.py`：来源 provenance 晋升门禁。
  - `schemas/primitive_proposal.schema.json`：`source_refs` 原样承载与可选 `source_provenance`。
- 测试：
  - `tests/test_l2_lightweight_plan.py`：新增 9 项 `ExpressionFixRegressionTests`；既有候选记录用例改为显式 `reuse_value`，并补充真实 CP 需要的 `git_blob`。
  - `tests/test_l2_gap_compensation.py`：更新 C2 参考候选/权限与可选 `plan_fidelity` 断言；新增 4 项回归（首过冻结、基础设施与模型不一致回退、L3 自报复用审计、可选 fidelity）。
- 报告：`reports/data_factory/L2_EXPRESSION_FIXES_20261222.md`。
- 未触碰：`behavior_proto/` 冻结协议、`configs/.env`、`docs/ARA-R-proposal-20261217.md`；未创建分支、未 commit/push。

## 6. 测试改动说明（全部披露）

- 修改的既有断言及理由：
  - `tests/test_l2_lightweight_plan.py` 中两处 `record_verified_local_implementation` 调用原来依赖默认 `reuse_value=True`；现在按 P0-4 显式传入评估对象。该文件的既有候选记录用例补充 `git_blob`，使测试 source_ref 成为 `COMPLETE_CP`，并新增对来源/证据范围的断言。
  - `tests/test_l2_gap_compensation.py::test_c2_real_topn_projection_is_reference_only_and_handoff_carries_exact_contract`：旧断言要求参考候选可从 `primitive_ref` 绑定、`projection['primitives']` 非空；按 P0-1 改为参考候选只可见、`primitives=[]`、计划只能走 `implementation_obligation`，handoff 的 `pending_behaviors` 为非空。该修改是收紧而非放宽。
  - `tests/test_l2_gap_compensation.py::test_c1_c2_nl_run_shared_l1_compensation_handoff_and_ledgers`：旧断言要求未自报 `plan_fidelity` 时 `plan_faithful=true`；按 P0-3 改为 `plan_fidelity_observed=0`、`faithful=None`、`interface_verified=1`。没有把未观测冒充已核实。
  - 同文件 `_make_handler` 的“空 Primitive 先返回 gap”条件增加“且无 reference_candidates”，使 C2 的 Top-N 参考可见性不被误判为 C1 空库；C1/NL 仍走本地符号补偿路径。
- 跳过的测试：无。
- 新增测试：共 13 项（`tests/test_l2_lightweight_plan.py` 9 项、`tests/test_l2_gap_compensation.py` 4 项），覆盖 Harness 填充/留痕、参考权限互斥、紧凑提案、真实 Git CP source_refs、合成来源禁止晋升、一补丁多行为反例、子区域/family/variant、首过冻结、基础设施 402/429/transport/5xx、模型不一致回退拒绝、L3 自报≠已验证复用、可选 fidelity 不伪造。
- 未修改但相关的既有测试仍通过：`test_l2_attribution_retrieval.py`、`test_l2_ablation.py`、`test_layered_contrast.py`、`test_layered_harness.py`、`test_repair_wiring.py`。
- 未放宽 Validator/认证/证据/正式数据准入标准；没有新增 Primitive 批准或正式训练导出。

## 7. 验收数据

- D1/D2：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` → **6/6 OK**（日志：`/tmp/df-l2-expression-d1d2-20261222.log`）。
- 定向：
  - `tests.test_l2_lightweight_plan tests.test_l2_attribution_retrieval tests.test_layered_harness` → **55 tests OK**。
  - `tests.test_l2_gap_compensation` → **23 tests OK**。
  - `tests.test_l2_ablation` → **12 tests OK**。
  - `tests.test_layered_contrast tests.test_repair_wiring` → **38 tests OK**。
- 全量常模：1156 项，**1149 OK、6 ERROR、skipped=1**。6 个 ERROR 全部是 `test_supervisor_web` 在当前沙箱绑定 loopback socket 的 `PermissionError: [Errno 1] Operation not permitted`，不是本次改动断言失败；1 个 skip 是既定 DF_T21。日志：`/tmp/df-l2-expression-full-normal-20261222.log`。
- 全量 `-O` 模：1156 项，**1149 OK、6 ERROR、skipped=1**。6 个 ERROR 同样是 `test_supervisor_web` 在 `socket.socket` 构造时被沙箱拒绝的 `PermissionError`；1 个 skip 是既定 DF_T21。日志：`/tmp/df-l2-expression-full-opt-20261222.log`。
- 冻结审计：全量套件通过即含冻结检查；本报告记录 **0 违规（除上述 6 项沙箱 socket 环境错误外，无失败；冻结检查本身通过）**。未使用已过期的 `verify_release.py` 作为验收依据。
- 验收口径：以 `data_factory/scorer.py` 机械量 + 校验器为准，未改 coverage 口径；本次离线修正不跑新的真实 token/模型实验，也不宣称统计显著性。

### 7.1 全量双模未全绿的环境阻塞

- 常模与 `-O` 模各 1156 项均在 `tests/test_supervisor_web.py::HttpServerTests` 出现相同的 6 个 ERROR；堆栈在 `data_factory/supervisor_web.py::serve` → `socketserver.TCPServer.__init__` → `socket.socket` 处报 `PermissionError: [Errno 1] Operation not permitted`，发生在创建 loopback 监听 socket 时，尚未进入业务断言。
- 已尝试通过受控升级请求在允许 loopback socket 的环境运行，但审批请求失败；按权限红线未绕过沙箱、未修改或跳过 `test_supervisor_web`。因此本报告不把全量双模写成通过；需在允许本机 loopback socket 的环境重跑常模与 `-O` 模，守夜沙箱外复核 HttpServerTests 8/8 OK、定向47项 OK，6项ERROR确认为沙箱环境问题（未重跑全量双模）。

## 8. 对 BIR/BCS 机制的改动

- **无。** 未修改 `behavior_proto/`、BCS 符号文法、严格 BIR 分支、冻结 Validator 语义、Primitive 目录或 `admitted` 字段。
- 新增的 `LayeredSchemaError`/`BehaviorPlanError` 诊断字段和 `primitive_proposal.source_provenance` 只作用于 Teacher-Harness/候选审核路径；`promote` 仅增加来源完备性门禁，未放宽任何原有认证或准入条件。
- 所有新记录保持 `training_eligible=false`、`binding_authorized=false`、`available_for_bind=false`、`installed=false`；未绑定、安装、晋升任何 Primitive。

## 9. 已知限制与未做的下一步

- 本次严格离线：未运行下一张工单 `df-l2-ndt-experiment` 的 N/D/T 真实实验，未调用任何模型/API，未产生真实轨迹或 Token 账本。
- Store 中未保存完整原始 HTTP 请求与响应头，无法逐字节复原服务端写入前内容；§1.3 已列明。
- `source_refs` 的 JSON Schema 为承载真实 CP 字段和合成标记而扩展为可保留额外 provenance 字段；来源完整性判定以 `source_provenance` 与 `promote` 门禁为准，而不是由 Schema 单方面放行晋升。
- 下一张工单应在冻结候选投影、共享 L1、三组预算和逐题义务清单后运行；本报告不替代维护者对 N/D/T 的任务/预算冻结。
