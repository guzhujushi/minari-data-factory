# L2 轻量行为计划、缺失能力冷启动与行为族/变体 Sidecar（df-l2-lightweight-plan）

- 日期：2026-12-21
- 工单：`df-l2-lightweight-plan`（三张串行工单第 2 张；用户 2026-12-21 20:49 已批准，变体要做）
- 基线：`main` commit `00e4e62`（第 1 张 `df-l2-attribution-retrieval` 已 PASS 并推送）
- 状态：**结论 PASS（本单实现与离线验收）**；全量双模存在 6 项与改动无关的沙箱 loopback socket 环境错误，详见第 6 节，不能宣称全量套件全绿。

## 0. 结论总表

| 验收项 | 结论 | 关键证据 / 说明 |
|---|---|---|
| P0-2 `l2_behavior_plan_v1` 轻量计划 Schema | PASS | 新增关闭 Schema 与 L2 输出分支，与冻结 BIR 并存；局部逻辑 ID、外部符号来源、Primitive 授权/版本/变体、提案引用、依赖无环、阻塞缺口停止均已实现并有离线测试 |
| P0-2 L2 输出可走轻量计划路径 | PASS | `layered_harness._l2_output_schema` 的 `oneOf` 为 `[bir, bind, plan_message, behavior_plan, gap_message]`；`validate_role_output` 接入 `validate_behavior_plan`；`l2_ablation._l2_projection` 已提示该路径 |
| P0-3 缺失能力提案冷启动 | PASS | 复用 `primitive_suggestion` / `stage_suggestion` / `ingest`；空库与部分覆盖均可生成待实现行为并进入 L3 局部实现；候选反哺记录关联原提案、实现、FIM 差异、测试证据与来源；不绑定、不安装、不晋升 |
| P0-3 签名不被 Profile 接纳时处理 | PASS | `stage_plan_proposals` 与 `record_verified_local_implementation` 均保留为 `Suggestion`，不缩窄/伪造类型，不宣称正式验证通过 |
| 行为族/变体 Sidecar | PASS | 新增独立 `primitive_family_sidecar_v1` 关闭 Schema；`family_id`/`variant_id`/父 Primitive/差异/来源/审核状态/FIM 衍生字段齐全；相似不硬拒、契约不同为独立变体、硬门禁仍先执行 |
| 离线定向测试 | PASS | `tests/test_l2_lightweight_plan.py` 15/15；常模与 `-O` 均过；相关旧测试 20/20、43/43、12/12 均过 |
| 全量常模 | 环境类阻塞（代码 0 失败） | `Ran 1124 tests in 1314.571s — FAILED (errors=6, skipped=1)`；6 个错误全部是 `tests/test_supervisor_web.py::HttpServerTests` 绑定 loopback socket 的 `PermissionError: [Errno 1] Operation not permitted`，其余 1117 项通过 |
| 全量 `-O` | 环境类阻塞（代码 0 失败） | `Ran 1124 tests in 1358.443s — FAILED (errors=6, skipped=1)`；同样 6 个 socket 环境错误，0 个断言失败 |
| D1/D2 | PASS | `d1-d2` 实际发现 6 项，6/6 OK；`tests.test_d2_pilot` 6/6 OK（与 AGENTS 的 D1 10/10 描述有口径差异，按当前 checkout 实际结果披露） |
| 冻结语义与红线 | PASS | 未修改 `behavior_proto/`、`schemas/`、冻结 BIR/BCS/Primitive/Validator 或 `admitted`；`training_eligible=false` 不变；未绑定/安装/晋升 Primitive；未发真实/付费调用；未 commit/push；未用 `git add -A`；未触碰 `docs/ARA-R-proposal-20261217.md` |

红线核对：本单未 `commit`、未 `push`、未用 `git add -A`；未创建分支；未读取 `.env`、未打印密钥；未发真实/付费模型调用；未绑定、安装或晋升任何 Primitive；`training_eligible=false` 保持；未触碰未跟踪文件 `docs/ARA-R-proposal-20261217.md`。

## 1. P0-2：`l2_behavior_plan_v1` 轻量计划 Schema

### 1.1 实现位置与 Schema 形态

- 新增模块 `data_factory/l2_behavior_plan.py`（只读/离线，无模型客户端）：
  - 版本常量：`BEHAVIOR_PLAN_SCHEMA = 'l2_behavior_plan_v1'`（第 28 行）、`BEHAVIOR_PLAN_KIND = 'l2_behavior_plan'`（第 29 行）。
  - 分支构造：`behavior_plan_branch`（第 180 行）；独立关闭 Schema：`behavior_plan_schema`（第 207 行，`additionalProperties: false` 贯穿顶层、步骤、提案、缺口与子对象）。
  - 字段覆盖工单要求：
    - 顶层：`kind`、可选 `schema_version`（const `l2_behavior_plan_v1`）、`target`、`goal_ref`、可选 `contract_ref`、`steps`（1..32）、`return`、可选 `proposals`（≤16）、可选 `gaps`、可选 `assumptions`。
    - `primitive_ref` 步骤：`id`、`primitive_id`、`revision`、`inputs`、`output`、`state`、`variant`、`depends_on`、`control`、`constraints`、`effects`、`verification_obligations`。
    - `implementation_obligation` 步骤：`proposal_ref`、`inputs`、`output`、非空 `constraints`、`allowed_effects`、非空 `verification_obligations`、`state`、`variant`、`depends_on`、`control`。
    - `proposals` 项直接复用现有 `teacher_schema.primitive_suggestion` 的完整关闭定义（`kind='primitive_suggestion'`，含 `inputs`/`output`/`requires`/`ensures`/`effects`/`applicability`/`validation_plan`/`related_task`/`related_failures`），不另造提案结构。
- 与 L2 输出 Schema 的接入（`data_factory/layered_harness.py`）：
  - `_l2_output_schema` 第 452–457 行：
    > `behavior_plan = behavior_plan_branch(target=node_id, allowed_primitives=allowed_for_plan, limits=limits)`
    > `return _schema_document({'oneOf': [bir, bind, plan_message, behavior_plan, gap_message], '$defs': defs})`
  - 仅合并 `core_defs()['profile_type']` 供提案复用；`bir_body`/冻结 `$defs` 不变。
  - `validate_role_output` 第 944–951 行对 `l2_behavior_plan` 分支调用 `validate_behavior_plan`，错误包装为 `LayeredSchemaError('L2', ...)` 以便现有失败分类/修复路由识别为 Schema 错误。
  - `L2` 角色描述补充轻量计划分支；`LayeredRuntime.stage_behavior_plan_proposals`（第 2459 行）提供受控的提案暂存入口。
- `data_factory/l2_ablation.py::_l2_projection` 第 819–827 行更新 L2 提示：
  > `' 现有能力不足或严格 BIR 表达负担过高时，可使用 l2_behavior_plan 轻量行为计划，'`
  > `' 待实现行为通过 proposals 中的 primitive_suggestion 提议（仅暂存待审，不代表绑定或安装）；'`
- 未修改 `prompts/layered_harness/L2.md`（本单 allowed 文件不含 `prompts/`，见第 8 节未尽事项）；分支通过 `response_schema` 对模型可见。

### 1.2 校验规则（结构 + 引用；不冒充 formal PASS）

`data_factory/l2_behavior_plan.py::validate_behavior_plan`（第 303 行）在 JSON Schema 关闭校验之后执行：

1. **目标一致**：`target` 必须等于投影 `node_id`；若 upstream 为 L1，L1 `target` 也必须一致。
2. **上游目标/契约引用**：upstream L1 存在时，`goal_ref` 必须以 `L1:` 开头；若 L1 有契约对象，`contract_ref` 必须以 `L1:` 开头（第 489–497 行）。
3. **阻塞需求仍须停止**：任何 `gaps[].blocking=true` 被拒绝；upstream L1 含 blocking holes 时拒绝计划，必须走 `l2_need_context`。
4. **局部逻辑 ID 与外部符号**（承接第 1 张 `symbol_scope` 口径）：
   - 外部符号只来自 `projection.symbol_scope.external`（BCS/签名证据）或 `projection.bcs.symbols`，接受完整符号 ID 或对应的参数名；
   - 步骤输出可创建新的局部逻辑 ID；输入/返回必须引用前面步骤的输出或已声明外部符号；
   - 局部输出不得遮蔽外部符号；禁止引用步骤 ID 代替输出 ID；
   - 依赖图做 DFS 环检测，随后拒绝前向引用；错误含明确 `BEHAVIOR_PLAN_CYCLE` / `BEHAVIOR_PLAN_FORWARD_REFERENCE` 代码。
   - 严格 BIR 路径未改动，仍只接受 BCS 外部符号（见第 4 节及测试 `test_primitive_authorization_revision_variant_and_contract_checks`）。
5. **Primitive 精确授权与状态**：
   - `primitive_id` 的 Schema enum 仅来自 `projection.primitives`（实际授权列表；检索候选不会因为出现在 `primitive_projection` 中而自动可绑定）；投影有 `primitives` 键但为空时 enum 为空；
   - `revision` 必须与 `primitive_projection` 中同 ID 候选的 revision 匹配（版本漂移拒绝）；
   - 声明 `variant.variant_id` 时必须与投影候选 variant 匹配；候选兼容性全为 `FAIL` 时拒绝；
   - `state` 限于有界对象，随步骤与计划持久化。
6. **待实现行为与提案**：
   - `implementation_obligation.proposal_ref` 必须解析到本计划 `proposals` 中的 `name`（支持 `proposal:<name>` 前缀）；
   - 每个提案以现有 `primitive_suggestion_v012` 再校验；`related_task` 必须等于计划 `target`；提案名不得重复；
   - 不可在提案中添加 `installed`/`approval` 等越权字段（关闭 Schema 拒绝）。
7. **验证范围显式区分**：`behavior_plan_validation_report`（第 501 行）返回：
   > `'semantic_validation': 'STRUCTURAL_AND_REFERENTIAL_ONLY',`
   > `'formal_proof': 'NOT_APPLIED',`
   > `'formal_pass': False,`
   > `'execution_verified': False,`
   > `'binding_authorized': False,`
   > `'available_for_bind': False,`
   > `'training_eligible': False,`
   轻量计划不会获得虚假的 formal PASS；执行/业务验证仍由 L3 独立验证与任务测试承担。

### 1.3 P0-2 验收测试

- `tests/test_l2_lightweight_plan.py::BehaviorPlanSchemaTests` 5 项测试覆盖：
  - 关闭 Schema 与冻结 BIR 并存、`formal_pass=False`、BIR/CATALOG 摘要不变；
  - 局部 ID 链、外部符号证据、遮蔽/前向引用/重复输出/步骤 ID 引用/依赖环；
  - Primitive 授权列表、revision/variant 漂移、FAIL 候选拒绝、严格 BIR 仍拒绝局部符号；
  - L1 阻塞 hole / 计划 blocking gap 必须走 `l2_need_context`、`goal_ref`/`contract_ref` 保真；
  - 提案引用存在、`related_task` 一致、提案关闭（不可添加 `installed`）。

## 2. P0-3：缺失能力提案冷启动与 L3 局部实现

### 2.1 复用既有提案链路（不另造系统）

- `data_factory/l2_behavior_plan.py::stage_plan_proposals`（第 532 行）：
  - 先 `validate_behavior_plan`；对每个 `proposals[]` 调用现有 `teacher_suggestions.stage_suggestion`，内部继续走现有 `primitive_ingest.ingest` 与 `Candidate → Verified → Reusable` 资格链；
  - 仅允许当前计划 `target` 在 `visible['nodes']` 中（默认只暴露该节点），沿用 `stage_suggestion` 的权限与 failure 引用检查；
  - 追加 `l2-behavior-plan-suggestion` 关联记录（含 `task_id`、`trajectory_id`、`plan_ref`/`plan_digest`、`proposal_ref`/`proposal_digest`、`suggestion_ref`、`capability_id`、`candidate_id`、`state`、`stored`、`ingest_state`、`approval`、`available_for_bind`、`installed`、`formal_pass` 等）；
  - 固定输出（第 586–592 行）：
    > `'approval': 'pending',`
    > `'available_for_bind': False,`
    > `'installed': False,`
    > `'formal_verification': False,`
    > `'training_eligible': False,`
    > `'formal_pass': False,`
  - 不调用 `promote`、不修改 `CATALOG`/`PROVIDERS`、不注册 provider、不产生绑定。
- 签名暂不被 Profile 接纳：`stage_suggestion` 捕获 `ingest` 的配置/类型错误并保留 `state='Suggestion', stored=False`；本单测试同时验证 `stage_plan_proposals` 与任务验证后的 `record_verified_local_implementation` 均不缩窄 `proposed_type`、不伪造成功状态，并保留诊断。
- `LayeredRuntime.stage_behavior_plan_proposals`（`data_factory/layered_harness.py` 第 2459 行）封装同样的暂存入口，供分层运行时直接使用。

### 2.2 L3 局部实现与任务验证后候选反哺

- 轻量计划消息可作为 `L2 -> L3` 结构化 handoff 的 `upstream` 内容（`LayeredRuntime.handoff` 已校验 `l2_behavior_plan` 非 gap 输出），L3 不需要等待 Primitive 晋升即可在受限 edit region 内输出 `l3_local_edit`（patch/FIM）；本单端到端离线测试使用 FIM 路径并由 `L3PatchVerifier` + `FixtureTestRunner` 验证 PASS。
- `data_factory/l2_behavior_plan.py::record_verified_local_implementation`（第 693 行）在任务验证 **PASS** 后：
  - 若非 PASS 或 `reuse_value` 未确认，返回 `recorded=False`，不产生正例候选；
  - 为每个 `implementation_obligation` 生成独立证据 artifact（`l2_local_implementation_evidence_v1`），关联：
    - 原提案：`proposal_ref`、`proposal_name`、`proposal_digest`、`suggestion_ref`、`suggestion_capability_id`；
    - 实际实现：`implementation`（mode/path/line/base_hash/原文本或 prefix/suffix/replacement）；
    - FIM 差异：`fim_diff`（模式、路径、行区间、base_hash、replacement/original 或 prefix/suffix 摘要）及 `fim_diff_digest`；
    - 测试证据：`verification` 摘要（status/attempt_id/trajectory_id/用例数/verification_digest）；不把原始隐藏用例内容复制进候选；
    - 来源：`source` + 通过 `primitive_proposal` 结构校验的 `source_refs`；
    - 固定 `approval='pending'`、`available_for_bind=False`、`installed=False`、`formal_verification=False`、`binding_authorized=False`、`training_eligible=False`。
  - 以 `operation='needs_review'`、`provenance.license='UNKNOWN'`、`optional_body_ref=evidence_ref` 组成 `primitive_proposal`，交给现有 `ingest` 暂存为独立 Candidate（受原排除表门禁约束）；`link_record`（`l2_local_implementation_candidate_v1`）记录 `candidate_id`、`evidence_ref`、`suggestion_ref`、`fim_diff_digest` 与全部 false 标志。
  - 返回值固定（第 933–937 行）：
    > `'promoted': False,`
    > `'installed': False,`
    > `'binding_authorized': False,`
    > `'available_for_bind': False,`
    > `'training_eligible': False,`
- 验收测试（`tests/test_l2_lightweight_plan.py::CapabilityColdStartTests` 4 项）：
  - 空库计划暂存提案：Candidate/pending/不可绑定/不晋升/CATALOG 不变/可见范围权限；
  - Profile 不接纳签名：`Suggestion`/`stored=False`/类型不篡改，任务验证后的同路径也保持 Suggestion；
  - 完整 `L1→L2(计划)→stage proposals→L3(FIM)→验证 PASS→候选反哺`：上游交接、验证、证据/FIM/来源/候选关联与无晋升验证；
  - 验证非 PASS 不反哺；L1 blocking hole 必须走 `l2_need_context`。

## 3. 行为族/变体 Sidecar

### 3.1 实现与字段

新增独立模块 `data_factory/primitive_variants.py`：

- `SIDECAR_SCHEMA = 'primitive_family_sidecar_v1'`（第 23 行）；`sidecar_schema()`（第 95 行）为关闭 JSON Schema，不修改冻结 Primitive wire schema。
- 必需字段：
  - `primitive_id`、`revision`；
  - `family_id`（可空）、`variant_id`；
  - `parent_primitive_id`、`parent_revision`（可空；FIM 衍生必填且与 derivation 一致）；
  - `semantic_difference`、`environment_difference`、`implementation_difference`；
  - `source_refs`（有界、去重、保留全部来源）；
  - `relation`：`duplicate` / `implementation_variant` / `semantic_variant` / `environment_variant` / `fim_adaptation` / `ungrouped`；
  - `relation_review_status`：`UNGROUPED` / `PENDING_REVIEW` / `REVIEWED` / `REJECTED`；
  - `contract_digest`、`implementation_digest`、`environment_digest`（可空）；
  - 可选 `derivation`（`kind='fim'` 时要求 `parent_primitive_id`、`parent_revision`、`changed_region`、`diff`、`applicability`、非空 `test_refs` 与非空 `source_refs`）；
  - `notes`；固定 `approval='pending'`、`training_eligible=false`、`available_for_bind=false`。
- `validate_sidecar`（第 227 行）执行关闭 Schema + 关系一致性检查：
  - `semantic_variant` 必须有非空 `semantic_difference`；`environment_variant` / `implementation_variant` 同理；
  - 已知关系必须有非空 `family_id` 且不得标 `UNGROUPED`；无 family 的 ungrouped 候选必须为 `UNGROUPED`；
  - FIM 衍生缺任一父/差异/适用范围/测试/来源字段即拒绝；
  - `training_eligible` 或 `available_for_bind` 非 false 即拒绝。
- `build_family_sidecar`（第 341 行）按确定性证据判定关系：
  - 契约（类型/前后置/effects/errors/state）摘要不同 → `semantic_variant`（同一行为族下的独立语义变体，`semantic_difference` 记录差异字段）；
  - 契约相同、环境摘要不同 → `environment_variant`；
  - 契约/环境相同、实现摘要不同 → `implementation_variant`；
  - 契约/实现/环境均相同 → `duplicate`，并合并保留双方 `source_refs`（不自动合并/晋升能力记录）；
  - FIM 衍生 → `fim_adaptation`，记录父 Primitive 与差异证据；
  - 缺少可确定证据 / 无 family / 无法判断 → `ungrouped`（无 family 时 `UNGROUPED`），禁止假定等价。
  - `existing` 可为候选记录或已有 sidecar（支持链式变体归族）。
- `stage_variant_candidate`（第 521 行）先执行 `outcome = ingest(copy.deepcopy(proposal), store)`（第 530 行），硬门禁优先；若结果为 `Excluded`/未存储，返回 `hard_gate_preserved: True` 且 `sidecar: None`，不因改名或归族改变拒绝/隔离结果。仅在 Candidate 已存储后构建并附加 sidecar。
- `attach_candidate_sidecar`（第 558 行）只写 artifact 与 `raw` 关联记录（`primitive-family-sidecar-link`），不修改 `primitives` 候选内容、不写 `primitive_promotions`、不改 `CATALOG`；`family_sidecars`（第 603 行）按 family_id 查询。

### 3.2 验收测试与行为

`tests/test_l2_lightweight_plan.py::BehaviorFamilySidecarTests` 6 项：

- 关闭 Schema、必需字段、禁止 `installed`/`training_eligible=true`/`available_for_bind=true`；
- 功能相似但契约不同（保序 vs 非保序）：两份候选均被 `ingest` 正常接收为 Candidate，不被相似性硬拒；sidecar 关系为 `semantic_variant`，variant_id 独立、`semantic_difference` 指明 `ensures` 差异、`contract_digest` 不同；用 `PrimitiveCandidateProjector` 证明两者可分别检索/投影，且 operator contract 仅允许保序候选时另一候选 `executor.bind` 返回 `UNKNOWN`（不能无条件互换）；
- 同契约/同实现/同环境不同来源：`duplicate`，合并保留双方 source_refs，不自动晋升；同契约不同实现 → `implementation_variant`；同契约/实现不同环境 → `environment_variant`（明确环境差异）；
- 无法确定关系 → `ungrouped`/无 family/`UNGROUPED`；FIM 衍生要求父 Primitive、变更区域、diff、适用范围、测试和来源，缺任一项拒绝；
- 硬 ExclusionTable 门禁：改名/归族候选先被 `ingest` 判 Excluded，`store.records('primitives')` 为空、quarantine 记录存在、无 sidecar、无晋升；
- candidate_id 与 sidecar `primitive_id` 不一致时 `attach_candidate_sidecar` 拒绝且不修改 catalog。

## 4. 对 BIR / BCS / Primitive / Validator 机制的改动

**无冻结语义改动。**

- 未修改 `behavior_proto/` 下任何文件；BIR grammar、BCS、Primitive Catalog、Validator、`admitted` 字段全部保持原样。
- 严格 BIR 仍只接受 BCS 外部符号：本单在 `data_factory/l2_behavior_plan.py::validate_behavior_plan` 中仅对 `l2_behavior_plan` 应用局部逻辑 ID 规则；`layered_harness._l2_output_schema` 的 `bir_body` 分支和 `#/$defs/expression` 的 `ref` enum 未改（测试 `test_primitive_authorization_revision_variant_and_contract_checks` 断言 `local:scratch` 在严格 BIR 仍被拒绝）。
- L2 输出 Schema 仅新增并行分支 `l2_behavior_plan`（`data_factory/layered_harness.py::_l2_output_schema` 返回 `[bir, bind, plan_message, behavior_plan, gap_message]`）；原 `l2_primitive_bind`/`l2_primitive_plan` 的 primitive enum 仍仅取投影授权列表，检索候选不进入绑定 enum。
- 未新增或修改任何 Primitive；未调用 `primitive_ingest.promote`；`primitive_promotions` 在全部测试中保持为空；`CATALOG`/`PROVIDERS` 摘要测试前后一致。
- `training_eligible=false` 在轻量计划验证报告、提案暂存链接、L3 局部实现证据、候选链接、sidecar 与所有返回结构中固定；未把 Mock/fixture/演示认证写成正式生产证据。
- 行为族/变体信息只进入独立 sidecar artifact 与 `raw` 链接记录，不进入冻结 Primitive wire schema，不自动合并可信目录。

## 5. 改动清单与 allowed 文件清单

实际改动仅限以下 6 个文件（均在本次允许范围内）：

| 文件 | 类型 | 内容 |
|---|---|---|
| `data_factory/l2_behavior_plan.py` | 新增 | `l2_behavior_plan_v1` 关闭 Schema/分支、引用与循环校验、验证范围报告、提案暂存、L3 局部实现证据与候选反哺 |
| `data_factory/primitive_variants.py` | 新增 | 独立行为族/变体 sidecar Schema、关系判定、FIM 衍生校验、硬门禁前置的候选暂存与 sidecar 附加/查询 |
| `data_factory/layered_harness.py` | 修改 | L2 输出 Schema 新增行为计划分支、`validate_role_output` 接入、`L2` 角色描述、`LayeredRuntime.stage_behavior_plan_proposals` |
| `data_factory/l2_ablation.py` | 修改 | `_l2_projection` 提示补充轻量行为计划与待审提案路径（不改变臂/预算/调用逻辑） |
| `tests/test_l2_lightweight_plan.py` | 新增 | 15 项离线验收测试（P0-2、P0-3、行为族/变体 sidecar） |
| `reports/data_factory/L2_LIGHTWEIGHT_PLAN_20261221.md` | 新增 | 本报告 |

明确未触碰：

- `behavior_proto/`、`schemas/`、`configs/`、`prompts/`、其他未列出的 `data_factory/` 与测试文件；
- `docs/ARA-R-proposal-20261217.md`（原有未跟踪文件，保持未跟踪、不提交）；
- `configs/.env`（未读取、未打印）；
- 未创建分支、未 commit、未 push、未使用 `git add -A`。

## 6. 测试与验收数字

### 6.1 离线定向测试（全部为本地 fixture/mock，无网络/无真实模型调用）

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -m unittest tests.test_l2_lightweight_plan -v` | `Ran 15 tests — OK` |
| `.venv-df/bin/python -O -m unittest tests.test_l2_lightweight_plan -v` | `Ran 15 tests — OK` |
| `.venv-df/bin/python -m unittest tests.test_layered_harness -v` | `Ran 20 tests in 32.987s — OK` |
| `.venv-df/bin/python -m unittest tests.test_l2_attribution_retrieval tests.test_teacher_exploration_v012 tests.test_primitive_mining -v` | `Ran 43 tests in 76.846s — OK` |
| `.venv-df/bin/python -m unittest tests.test_l2_ablation -v` | `Ran 12 tests in 152.172s — OK` |
| `.venv-df/bin/python -O -m unittest tests.test_l2_lightweight_plan tests.test_layered_harness tests.test_l2_attribution_retrieval -v` | `Ran 46 tests in 27.723s — OK` |

### 6.2 D1/D2

- `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`：`Ran 6 tests in 0.316s — OK`。
  - 当前 checkout 的 `d1-d2/` 实际只有 `test_d1_oracle.py`（6 个方法）；AGENTS 写的是 D1 10/10、D2 6/6，这是目录内容/说明口径差异，不是本单代码失败（与第 1 张报告一致披露）。
- `.venv-df/bin/python -m unittest tests.test_d2_pilot -v`：`Ran 6 tests in 9.796s — OK`（D2 6/6）。

### 6.3 全量双模（如实记录环境类失败）

| 模式 | 命令 | 结果 |
|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests` | `Ran 1124 tests in 1314.571s — FAILED (errors=6, skipped=1)` |
| `-O` | `.venv-df/bin/python -O -m unittest discover -s tests` | `Ran 1124 tests in 1358.443s — FAILED (errors=6, skipped=1)` |

环境类失败明细（两种模式完全一致，`grep '^FAIL:'` 均为 0）：

- 6 项全部位于 `tests/test_supervisor_web.py::HttpServerTests`：
  - `test_get_six_routes_200_and_unknown_404`
  - `test_serve_binds_ipv6_loopback`
  - `test_signoff_confirm_false_not_counted`
  - `test_signoff_missing_fields_400_no_execution`
  - `test_signoff_not_wired_501_no_side_effect`
  - `test_signoff_simulated_per_item_called_once`
- 错误均为 `PermissionError: [Errno 1] Operation not permitted`，发生在 `data_factory/supervisor_web.py::serve` 创建 `HTTPServer`/`_Loopback6HTTPServer` 绑定 loopback socket 时（`socket.socket(...)`）；属于当前执行沙箱禁止 socket 的环境限制，与本单改动的行为计划/提案/sidecar 代码无关，不写成代码失败。
- 其余 1117 项通过（含本单新增 15 项测试、冻结语义断言与全部相关旧测试）；1 项 skipped 为既有 `tests/test_data_factory.py::test_DF_T21_export_json_parquet_readback`（依赖未安装的 `datasets`，按 AGENTS 为预期跳过）。
- 当前 checkout 的 `unittest discover -s tests` 实际发现 1124 项（第 1 张基线 1109 项 + 本单新增 15 项），与 AGENTS 记录的 460 项不同；本报告以实际命令结果为准，不据旧数字回填。
- 冻结审计：全量套件包含冻结检查；BIR/CATALOG 摘要与冻结相关断言均通过，无冻结违规失败；按 AGENTS 未使用已过期的 `verify_release.py` 作为验收。
- 因该 6 项无法在当前沙箱取得 loopback socket 权限，不能把全量结果写成“全绿”；需在允许本机回环 socket 的正式验收环境重跑全量双模。

## 7. 测试改动清单

- 新增 `tests/test_l2_lightweight_plan.py`（15 项，常模与 `-O` 均通过）：
  - `BehaviorPlanSchemaTests` 5 项：关闭 Schema/冻结 BIR 并存与验证范围报告；局部 ID/外部符号/遮蔽/前向/循环；Primitive 授权/revision/variant/FAIL 候选与严格 BIR 限制；L1 阻塞 hole / plan blocking gap / goal/contract 保真；提案引用、任务一致与关闭形态。
  - `CapabilityColdStartTests` 4 项：空库暂存提案且不绑定/不晋升；不支持的 prospective type 保持 Suggestion 且不缩窄（含验证后路径）；完整 L1→L2 轻量计划→L3 FIM 本地实现→PASS 验证→候选反哺/证据关联；非 PASS 不反哺及真实缺失需求停止。
  - `BehaviorFamilySidecarTests` 6 项：sidecar 关闭 Schema 与 false 标志；契约不同独立变体（不硬拒、可分别检索/契约检查）；重复/实现变体/环境变体；未知关系未归族与 FIM 衍生必填证据；硬 ExclusionTable 门禁保持；candidate_id 不匹配拒绝。
- **未修改任何既有测试文件**；**未跳过任何测试**；**未放宽任何既有断言**。既有跳过仅 `DF_T21`（环境依赖）继续存在。

## 8. 未尽事项与后续建议

1. **真实模型与 C1/C2 对照实验尚未运行**：本单禁止真实/付费调用，且 C1/C2 属第 3 张工单 `df-l2-gap-compensation`；本单只证明确定性 Schema、提案链路、L3 本地实现与 sidecar 的离线正确性，不能据此宣称真实 L2 通过率提升。
2. **L2 prompt 模板未改**：`prompts/layered_harness/L2.md` 不在本单 allowed 文件范围；目前轻量计划分支通过 L2 `response_schema` 与 `l2_ablation._l2_projection` 提示可见。后续允许修改 prompts 时，应把轻量计划/待审提案规则同步进模板并做版本记录。
3. **轻量计划不提供 formal proof**：`behavior_plan_validation_report` 固定 `formal_proof='NOT_APPLIED'`、`formal_pass=False`、`execution_verified=False`；它只做关闭 Schema、目标/引用/来源/环/契约引用和提案结构校验，不能替代严格 BIR Validator 或独立执行验证。
4. **行为族合并需人工复核**：sidecar 首版对 `duplicate` 记录合并保留全部 `source_refs`，但不自动合并可信候选/目录记录、不自动改变状态或晋升；`relation_review_status` 保持 `PENDING_REVIEW`/`UNGROUPED`，需独立审核确认。
5. **全量套件环境项**：`tests/test_supervisor_web.py` 6 项 loopback socket 绑定在当前沙箱被 `PermissionError` 拦截；建议在允许本机回环 socket 的正式验收环境重跑全量常模与 `-O`（预期 1124 项全绿或按届时仓库测试总数核对），无需修改业务代码。
6. **提交状态**：按本单要求未 commit、未 push；等待守夜按流程处理。
