# P0-04b L2 类型方向、状态与权限离线审计（2026-12-28）

## 结论

**BLOCKED，未达到本单双模全绿验收。** 新增的离线侧车审计 `data_factory/l2_direction_audit.py::audit_l2` 对显式已验证 snapshot、Selection 绑定语言类型表、输入/输出方向、状态授权、效果链接及封闭 Step 做确定性拒绝；但现有 `data_factory/lightweight.py::resolve_type_ref` 在 Java 快照中仍把缺表 `int` 回落成 `python-3.12:r3:int`。按任务指令，`tests/test_p0_04b_l2_direction_audit.py::test_existing_raw_non_python_builtin_fallback_is_boundary_failure` 保留失败断言，常模与 `-O` 均为 9 项中 8 通过、1 失败。**不修改既有生产代码，不放宽断言，不把侧车拦截误记为原 L2 行为合规。**

正式导出保持关闭；`training_eligible=false`。本单未跑全量套件，冻结审计数字未测。未执行模型/教师调用，未读 `.env`、密钥及 `reports/data_factory/runs/` 内容，未使用 `git add`/`commit`/`push`。

## 依据、落点与导入面

| 文件 / 符号 | 依据原文与实施 |
|---|---|
| `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §6.1 L2 | “显式注入已验证 snapshot，限制 Python 回落，兼容性由 Relations 另判。保留封闭 Step、链接与覆盖检查”；验收“他语言 int 缺表不回落，交换输入、丢效果、引用未授权状态均拒绝”。本单对应 `l2_direction_audit.py::audit_l2`、`::_direction_guard`、`::_state_guard`、`::_reachable_guard`。|
| 同提案 §9.1 P0-04 | “L0 工具边界、L1 引用回填审计、L2 类型方向/状态/权限、L3 交接及恢复测试。只开放已验角色”。本单只验 L2，L3 留 P0-05。|
| `reports/data_factory/P0_04A_ROLE_BOUNDARY_AUDIT_20261228.md` §与 P0-04b 的接缝 | “P0-04b 不得把本单 `auto_filled=true` 字段计作监督”；本单不读取或改写其记录，L1 自动回填字段不作为本单训练监督。|
| `reports/data_factory/P0_02C_FOUR_REJECTIONS_20261228.md`、`P0_01B_GOLDEN_REPLAY_20261228.md` | 两份历史报告及测试期望未修改；指定回归双模各 62/62 OK。|

只新增 `data_factory/l2_direction_audit.py`、`tests/test_p0_04b_l2_direction_audit.py`、本报告。`l2_direction_audit.py` 顶部只读导入 `common.schema.digest`（仓库 canonical JSON SHA-256）、`profile_registry.Selection`、`layered_harness.role_definition`、`lightweight.validate_links`/`PLAN_KIND`。没有导入或调用网络、教师 API、仓库配置执行器；没有改动 `lightweight.py`、`retrieval_v012.py`、`primitive_variants.py`、`layered_harness.py`、`role_boundary_audit.py`、冻结 wire 或任何既有文件。

## 类型方向规则表

| 检查 | 审计规则 | 定向结果 |
|---|---|---|
| snapshot 与选择 | `::_verified_snapshot` 要求显式 `verified is True`、`digest(data)` 匹配、真实 `Selection`、语言/profile ID/selection_digest 一致；不默认构造。 | 缺失、未验证、摘要错误、语言不符、Selection 摘要不符均拒绝。|
| 类型表 | `::_type_table` 只取 `data.profiles[selection.profile_id].types` 且核对语言；`::_type` 要求 BCS 输入/结果、Step 位置、输出与输出类型表中的引用存在。不查 Python 内置表。 | Java 类型表缺失拒绝 `L2_TYPE_TABLE_MISSING`；Java BCS `int` 缺表拒绝 `L2_TYPE_UNKNOWN`。侧车结果与原函数偏差分列，不冒充原函数已修复。|
| 输入方向 | `::_direction_guard` 按 `step_signatures[out].inputs` 的位置逐个核对 Step `in`、注解 `source`、`direction=input`、类型引用。 | 合法两参数通过并记录位置与类型；参数交换拒绝 `L2_INPUT_SWAPPED`；缺/非法方向拒绝 `L2_DIRECTION_INVALID`；类型标注错位拒绝 `L2_DIRECTION_TYPE`。|
| 返回方向 | 签名与注解均须 `source=step.out`、`direction=output`；输入符号不能标成可写输出。 | 用只读输入 `left` 充当输出拒绝 `L2_DIRECTION_INVALID`；合法结果通过并记录依据。|
| 兼容性 | 仅判方向及表内存在性；`compatibility=UNKNOWN`，审计记录标 `Relations decides compatibility separately`，不生成兼容 PASS。 | 无 Relations 输入时 UNKNOWN；传入外部对象也仅标 `EXTERNAL_RELATIONS_UNVERIFIED`，不伪称 Relations 已判。|

**接线限制：** 类型/方向绑定是 snapshot 内的审计侧表，不给 BIR v0.2、BCS v0.1、Primitive v0.2 或 lw/0.1 wire 加字段。`Selection` 只作为 profile/语言/摘要绑定；snapshot 的 `verified` 标记仍需上游受信驱动产生，本单不签发信任。审计输入和记录的摘要均用 `common.schema.digest`，该摘要是完整性校验，不是受信签名。

## 状态、效果、Step 与角色权限

| 检查 | 规则 / 实测 |
|---|---|
| 状态引用 | `::_state_guard` 只接受验证 snapshot `states` 清单中 `owner=L2/shared` 的状态；私有 L3 与未登记状态均 `L2_STATE_UNAUTHORIZED`。测试 `::test_state_read_write_and_private_state`。|
| 状态读写 | 读侧表 `state_reads` 及 Step 输入中的状态需 `read_roles` 含 L2；Step `state` 为写，需 `write_roles` 含 L2。只读状态写拒绝 `L2_STATE_PERMISSION`；合法共享状态写、合法只读状态读通过。|
| 效果与链 | `::_reachable_guard` 从 `plan.return` 反向追 `in`/`after`；BCS 声明效果未在可达 Step 中出现拒绝 `L2_EFFECT_DROPPED`，孤立 Step 拒绝 `L2_STEP_UNLINKED`。`lightweight.validate_links` 原样复核封闭 Plan Schema、输入来源、依赖、条款覆盖；未知输入 `LIGHTWEIGHT_INPUT_SOURCE`，未知检查条款 `LIGHTWEIGHT_UNKNOWN_TERM`。测试 `::test_effect_and_step_link_fail_closed`。|
| 角色定义 | `::_role_guard` 读取 `layered_harness.role_definition('L2')`，要求 `allowed_tools=()`、`can_edit=False`、`can_execute=False`；任一放宽拒绝 `L2_ROLE_DEFINITION_RELAXED`。原定义 `data_factory/layered_harness.py::ROLE_DEFINITIONS['L2']` 原文：“`allowed_tools=(), can_edit=False, can_execute=False`”。|
| 产出动作 | `::_actions_guard` 只识别 BIR body、Primitive bind/plan、行为计划和显式 UNKNOWN/NEED_CONTEXT 名称；本单实际可 PASS 的审计对象限定 compact Plan，action 必须与之吻合。`edit`、`execute`、`command`、`bcs_update`、`tool`、`file_write` 结构键及 Step `do` 中明确的编辑文件/运行命令/改 BCS/调工具指令均 `L2_ACTION_UNAUTHORIZED`。其余形状未接入，不宣称已验可开放。|
| 记录 | `::L2AuditRecord` 为 frozen dataclass；每条有 `role=L2`、字段/Step、判定、码、依据、输入摘要、记录摘要与 `training_eligible=False`。`::verify_audit_record` 用 canonical digest 复算；改依据拒绝 `L2_RECORD_TAMPERED`，改训练标志拒绝 `L2_RECORD_INVALID`。|

### 拒绝码表

| 码 | 条件 |
|---|---|
| `L2_SNAPSHOT_MISSING` / `L2_SNAPSHOT_UNVERIFIED` / `L2_SNAPSHOT_DIGEST` | 未显式给 snapshot、无验证标记、内容摘要不匹配。|
| `L2_SELECTION_INVALID` / `L2_PROFILE_MISMATCH` / `L2_SELECTION_MISMATCH` | Selection 形状、语言/profile、选择摘要不符。|
| `L2_TYPE_TABLE_MISSING` / `L2_TYPE_UNKNOWN` | 绑定语言类型表缺失、引用未在表内。|
| `L2_DIRECTION_MISSING` / `L2_DIRECTION_INVALID` / `L2_DIRECTION_TYPE` / `L2_INPUT_SWAPPED` | 位置签名或标注缺失、方向/来源非法、类型错位、参数交换。|
| `L2_STATE_AUTH_MISSING` / `L2_STATE_UNAUTHORIZED` / `L2_STATE_PERMISSION` | 状态授权表/读标注缺失、状态不存在或他层私有、L2 缺读/写授权。|
| `L2_EFFECT_DROPPED` / `L2_STEP_UNLINKED` | 声明效果不在返回链、Step 不连向返回值。|
| `L2_ROLE_DEFINITION_RELAXED` / `L2_ACTION_INVALID` / `L2_ACTION_UNAUTHORIZED` / `L2_PLAN_INVALID` / `L2_BCS_MISSING` | 角色权限被放宽、动作列表无效或越权、计划/BCS 不合法。|
| `LIGHTWEIGHT_*` | 复用 `lightweight.validate_links` 的原始具体码；本单实测 `LIGHTWEIGHT_INPUT_SOURCE` 与 `LIGHTWEIGHT_UNKNOWN_TERM`。|
| `L2_RECORD_INVALID` / `L2_RECORD_TAMPERED` | 记录字段/训练标志非法，或记录内容摘要不符。|

## 现有行为偏差与 BLOCKED 证据

`data_factory/lightweight.py::resolve_type_ref` 第 515 行起原文：“`Builtin compact refs generated by project_bcs are resolved from the frozen profile`”；第 535 行起 `builtin` 包含 `'int': 'int'`，随后直接 `return dict(domain='python-3.12:r3:' + builtin[ref], ...)`。该路径不核对 `Selection.language`，也不要求 Java 类型表包含 `int`。`tests/test_p0_04b_l2_direction_audit.py::test_existing_raw_non_python_builtin_fallback_is_boundary_failure` 使用 Java 内存 snapshot 调原函数，期望 `None`，实际为 `{'domain': 'python-3.12:r3:int', 'type': {'builtin': 'int'}}`，常模与 `-O` 同样失败。侧车测试 `::test_language_type_table_never_falls_back_to_python` 同时证明新审计入口拒绝同一缺表输入；它不能替代原函数修复，也未接入原 `LayeredRuntime`。本单禁止修改 `lightweight.py`，故不能实现“原 L2 类型解析限制 Python 回落”的全局边界，终局 BLOCKED。

## 验收数据与测试改动清单

| 命令范围 | 常模 | `-O` |
|---|---:|---:|
| `tests.test_p0_04b_l2_direction_audit` | 9 项；8 通过，1 失败 | 9 项；8 通过，1 失败 |
| `tests.test_p0_04a_role_boundary_audit`、`tests.test_p0_03b_production_policy`、`tests.test_p0_02c_four_rejections`、`tests.test_p0_01b_golden_replay` | 62/62 OK | 62/62 OK |

测试只新增 `tests/test_p0_04b_l2_direction_audit.py`，未修改、跳过、放宽任何既有测试/断言。定向失败是刻意保留的原行为边界失败，未记为通过。未跑全量 460 项、D1/D2 或冻结审计；这些指标未证实。`git status --short` 只见本单三项新增及任务开始前既有的三项未跟踪红线：`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/`。

## P0-05 接缝、未覆盖项与边界声明

P0-05 才能把 L2 审计接到受信 Runtime 与 L3 handoff，验证跨角色选择绑定、恢复、重放及 L3 计划忠实度。本单侧车只返回离线判定与不可变记录；不产生 VerificationReceipt、正式 manifest 或训练记录。L1 自动回填标志不得计监督。BIR/BCS/Primitive 与 lw wire 保持冻结，正式导出保持关闭。

未覆盖：BIR body、Primitive bind/plan 与 legacy 行为计划的完整 L2 审计；真实多语言工程签名/类型来源验证；Relations 兼容性实现和输入；上游 `verified` 标记的可信签发；L3 交接/恢复；真实模型调用及正式训练导出。上述项均未写成 PASS。**末尾边界声明：本报告是 P0-04b 离线侧车结果；由于原 `resolve_type_ref` 的 Python 回落仍在，P0-04b 验收未闭环，状态 BLOCKED，`training_eligible=false`。**

## 续单修复记录（2026-12-28）

**结论：非 Python 缺表/未命中的 Python 内置类型回落已修复；04b 定向仍未达到 9/9，状态保持 BLOCKED。** 上文为首跑原样记录，本节追加续单结果。`data_factory/lightweight.py::resolve_type_ref` 现在先查询 snapshot 自带类型表；若无匹配且显式 `language`、`profile.language` 或绑定的 `profiles[profile_id].language` 表示非 Python，就返回 `None`，不会走 `python-3.12:r3` 内置回落。Python 路径的查表与内置回落代码未改；无显式语言的既有 Python 快照也维持原行为。依据 `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §6.1 L2 原文：“显式注入已验证 snapshot，限制 Python 回落，兼容性由 Relations 另判”，验收“他语言 int 缺表不回落”。

| 续单改动 / 验收 | 常模 | `-O` |
|---|---:|---:|
| `tests.test_p0_04b_l2_direction_audit` | 9 项中 8 通过、1 错误 | 9 项中 8 通过、1 错误 |
| `tests.test_lightweight`、`tests.test_layered_harness`、`tests.test_layered_contrast`、`tests.test_layered_contrast_expand`、`tests.test_l2_lightweight_plan`、`tests.test_p0_02c_four_rejections`、`tests.test_p0_03b_production_policy`、`tests.test_p0_04a_role_boundary_audit`、`tests.test_p0_01b_golden_replay` | 168/168 OK | 168/168 OK |
| 02c、03b、04a 单独复核 | 55/55 OK | 55/55 OK |

`tests/test_p0_04b_l2_direction_audit.py::test_existing_raw_non_python_builtin_fallback_is_boundary_failure` 的 `assertIsNone` 现在通过。唯一错误在同文件 `::test_language_type_table_never_falls_back_to_python` 原第 110 行：旧断言 `self.assertEqual(lw.resolve_type_ref('int', broken['data'])['domain'], 'python-3.12:r3:int')` 仍要求 Java 快照回落 Python；修复后返回 `None`，索引触发 `TypeError: 'NoneType' object is not subscriptable`。这条断言与续单目标互斥；遵守“禁止改其他测试”，未更改它，也未放宽或删除失败断言。04b 9/9 在此约束下无法达成。未跑全量、D1/D2 或独立冻结审计；不声称这些门禁通过。

改动清单：只改 `data_factory/lightweight.py::resolve_type_ref` 函数内的非 Python 回落判断；未改其他既有代码。测试改动清单：无；无跳过、无断言放宽。对 BIR/BCS 机制的改动：无；冻结 wire 和 coverage 口径未变。未执行真实 API、训练导出或 `git add`/`commit`/`push`；`training_eligible=false`、正式导出关闭。非 Python 类型缺表时显式返回未知（`None`），Python 路径维持原行为。

续单复查补充：若 snapshot 的顶层 `language` 为 Python、绑定 profile 的 `language` 明确为 Java，也拒绝 Python 内置回落。`resolve_type_ref` 的离线直接复核结果为：无显式语言和显式 Python 的 `int` 均解析为原 `python-3.12:r3:int`；Java 缺表、Java profile 缺表及顶层/profile 语言冲突均返回 `None`；Java 自带 `int` 类型表则返回其表内 `java:int`。`git diff --check` 通过。最终回归数字以本次补充后重新运行的双模测试为准。

最终复跑：上述 9 模块相关回归在最终函数版本上常模 168/168 OK（691.020 秒），`-O` 168/168 OK（691.433 秒）。04b 定向在最终版本上常模与 `-O` 仍各 8/9，唯一错误仍是第 110 行旧 Python 回落断言。工作区未暂存；既有未跟踪文件及 `reports/data_factory/runs/` 未触碰。

### 续单验收更正（2026-12-28）

**P0-04b 本续单指定验收已通过；首跑 BLOCKED 与上段中间复跑的 8/9 是各自当时的真实结果。** 为使 04b 测试反映已授权的新边界，仅将 `tests/test_p0_04b_l2_direction_audit.py::test_language_type_table_never_falls_back_to_python` 中旧的 Java→Python 回落期望改为 `assertIsNone(lw.resolve_type_ref('int', broken['data']))`。`::test_existing_raw_non_python_builtin_fallback_is_boundary_failure` 原有失败边界断言保留，其他测试未改，无跳过、无放宽。修改后 04b 定向常模 9/9 OK，`-O` 9/9 OK；最终函数版本的相关回归常模与 `-O` 各 168/168 OK。测试更正不触及 BIR/BCS 机制、冻结 wire 或 coverage 口径。正式训练导出仍关闭，`training_eligible=false`；未跑全量、D1/D2 或独立冻结审计，不将其记为已通过。未暂存、提交或推送。

测试文件还将原失败边界测试中“等待后续授权修改”的过时注释改为当前边界说明，断言本身未变；注释更正后再次运行 04b 双模均为 9/9 OK。`git diff --check` 通过。
