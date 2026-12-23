# LW C：紧凑视图 lightweight.py / language_view.py / harness lw/0.1 / prompts 选版 / 往返无损（2026-12-23）

## 结论（先行）

- **C 工单允许范围内的实现已完成，定向双模全绿。** 常模与 `-O` 模各 `Ran 75 tests — OK`；D1/D2 `Ran 6 tests — OK`；冻结相关定向 `Ran 261 tests — OK`。
- **全量双模沙箱内 6 项 socket 环境 error，守夜沙箱外复核全绿。** 常模 `Ran 1230 tests in 1720.559s`、`-O` 模 `Ran 1230 tests in 1718.434s`，均为 `1223` 通过、`1` 预期跳过（DF_T21）、`0` 失败断言、`6` error；6 项全部是 `tests/test_supervisor_web.py::HttpServerTests` 在沙箱中创建 socket 被拒（`PermissionError: [Errno 1] Operation not permitted`）。守夜已在沙箱外复核 HttpServerTests 双模各 Ran 8 tests OK（含上述 6 项），与沙箱内全量 1223 通过/1 skipped/0 失败合并，全量双模实际全绿，最终状态 **PASS（ds 实现，守夜沙箱外复核）**。
- **旧版 legacy 默认完全不变。** 四个角色 legacy prompt 摘要、L0–L3 legacy 输出/投影 Schema 摘要逐项与改动前一致；L0/L1 输入在两种 view 下摘要一致；所有既有 legacy 断言保留。新增通道仅由显式 `view='lw/0.1'` 选择，不从解析失败猜版本。
- **红线遵守：** 未改冻结 BIR/BCS/Primitive/Validator、coverage 口径、`behavior_proto/`、`schemas/`、`configs/` 或 `.env`；未读密钥；未用 `git add -A`；由守夜精确暂存提交推送；`docs/ARA-R-proposal-20261217.md` 与 `reports/data_factory/runs/` 保持未跟踪且未改；所有新记录均 `training_eligible=false`。`TODO.md` C 项已打勾。

## 改动清单（仅 C 允许范围）

| 文件 | 改动 |
|---|---|
| `data_factory/lightweight.py`（新增） | 保存 §6 五根封闭 Schema；实现 `schema_for_view`、`project_bcs`、`expand_plan`、`validate_links`、受限 JSON 解码、条款分片、v1 无损/不可降级映射与 `project_plan`；v2 完整建议暂存助手。 |
| `data_factory/language_view.py`（新增） | `LanguageView(Protocol)` + `Python312View`；只读适配 `behavior_proto/profile.py` 与 `python-3.12.json`；实现 `describe`、`supports`、`to_body`；不扩展核心 BUILTINS/OPS。 |
| `data_factory/layered_harness.py` | 增加显式 `view` 贯穿生成/投影/校验；新增 L2 轻量投影与 `lw/0.1` 输出分支（Plan v2 替换 v1 分支，保留严格 BIR/bind/primitive_plan）；L3 保留 patch/FIM、原文锚点、`base_hash`、`plan_fidelity`；`fill_role_context_defaults` 在 lw 下冲突拒绝；`load_role_template` 选版；`StatelessRoleInvoker`/`LayeredRuntime` 选唯一 Schema/模板并保存原始与展开摘要；handoff 以 compact Plan/BCS 替代完整 upstream/handoff。 |
| `data_factory/l2_behavior_plan.py` | 保持 `behavior_plan_branch`/`behavior_plan_schema` 为 v1；新增 `plan_branch(view)` 分派；v2 计划只暂存完整 `primitive_suggestion`（不补样板、不伪造）；v1 legacy 路径原样保留。 |
| `data_factory/l2_ndt_experiment.py` | N/D/T/L3 实验提示函数支持显式 `view` 或按已加载模板选版；T 提示明确“不得补写 N 未提及语义”；默认 legacy 字符串摘要不变。 |
| `prompts/layered_harness/{L0,L1,L2,L3}.md` | 各追加 `lw/0.1` 版本段（L0 补槽并给出处；L1 区分样例与必要字段；L2 单块循环/无候选 do；L3 逐条回应偏差、禁止先规范化路径）；legacy 选择会剥离追加段，旧模板摘要固定。 |
| `tests/test_lightweight.py`（新增） | 16 项：§4、§6、JSON 限制、链接语义、条款分片、legacy lossless 往返、不可降级、v2 完整建议暂存。 |
| `tests/test_layered_harness.py` | 增加 `LightweightHarnessTests`（5 项）：轻量分支独立、错版本/回显漂移/越权字段、原 FIM/补丁边界、Runtime 选版与原始/展开摘要、prompt 版本与答案/双契约快照。 |
| `tests/test_l2_lightweight_plan.py` | 增加 `LightweightPlanV2Tests`（7 项）：单块连续段、同名输出、未定义回退、无建议局部义务、伪造版本、条件写冲突、compact 完整建议暂存。 |

## 交付项落地说明

### 1. §3/§6：Schema、规范化与链接校验

- `schema_for_view(name)` 返回 §6 的 `Fact/BCS/Plan/Check/Event` 根对象（含共享 `$defs`），`root` 返回五根 `oneOf`；对象封闭、`Id/Text/数组` 上限、Plan 的 `use`/`do` 互斥、`when/otherwise` 依赖、`suggest` 仅 `do` 均在 Schema 层约束。
- `project_bcs(l1, snapshot)` 把 legacy L1 目标/契约投影为 BCS；保留目标义务到 `ensures`、保留假设为 `ASSUMED` 事实、保留 `type_ref`/快照类型语义；未决 blocking hole、未决效果、关键非 `KNOWN` 事实拒绝物化；长条款按 512 字分片且不截断。
- `validate_links(record, snapshot)` 在 Schema 后检查三组条款互斥且覆盖、类型/事实/作用域/Profile 引用、`KNOWN` 来源、重复/遮蔽输出、未投影/参考候选 `use`、前向/循环依赖、`when`/`otherwise` 同型与来源、状态/变体冲突、每个 `do` 验收、ensures/effects 覆盖、PASS 收据、ASK 模型 hole、未决关键事实下 NEXT。
- `parse_json`/`validate_json_limits` 在解码前限制字节与嵌套，并拒绝重复键、NaN/Infinity；lw 调用路径已接入。

### 2. §4：语言视图

- `Python312View.describe` 只从冻结 Profile 与 `python-3.12.json` 取语义，返回 `{domain,match,nullable,traits}`；`int`/`bool`/`str`/`none` 精确域分离，`dict/set/custom` 默认 `dynamic`，不把 BUILTINS/OPS 之外能力自动加入。
- `supports` 仅在直线、已批准正式模板、精确类型与效果匹配时返回 `strict`；同步局部行为返回 `local`；异步、动态绑定、自定义/协议类型、生成器等返回 `unknown`。
- `to_body` 只在完整批准映射存在时按输入位置代入，缺映射/坏 Schema/无效模板返回 `None`；可由 `body_schema`、可选 `validate`、`protocol_assembly.assemble` 与 `ValidatorAdapter.check` 钩子复核，绝不返回半个 body。

### 3. Harness 轻量分支与版本边界

- `role_output_schema`/`role_projection_schema`/`validate_role_projection`/`validate_role_output` 统一接受 `view='legacy'` 默认值和显式 `view='lw/0.1'`；`normalize_view` 对未知 view 直接拒绝。
- lw L2 投影封闭为 `{node_id,bcs,symbol_scope,candidates,feedback}`（候选为 `:677` 受限字段的别名索引）；lw L3 投影保留 `path/region/base_hash` 等区域字段，并以 `bcs`+`plan` 替代 `plan_handoff`；L0/L1 投影与输出不变。
- lw L2 输出 Schema 保留严格 `bir_body`/`l2_primitive_bind`/`l2_primitive_plan`，仅用 `l2_behavior_plan_v2` Plan 分支替换旧 `l2_behavior_plan`；模型发送旧 v1 或 legacy 收到 v2 都拒绝。
- `StatelessRoleInvoker` 在发请求前按 Runtime `view` 选唯一角色模板与 Schema；lw L2 Plan 先 wire 校验、再 `expand_plan`、再链接语义校验；Runtime 记录原始与展开摘要，不把 Plan 传给严格 BIR 校验器。
- `fill_role_context_defaults` 在 lw 下只补缺失的确定性回显，冲突抛 `LAYERED_ECHO_CONFLICT`；legacy 仍保持原有回填行为。
- `stage_behavior_plan_proposals` 对 lw Plan 仅暂存完整 `primitive_suggestion`；不完整建议不补样板、不伪造；v1 原路径保留。

### 4. Prompts 选版

- 四个 `prompts/layered_harness/*.md` 的 legacy 部分字节未改，新增段以 `<!-- minari:view lw/0.1 begin/end -->` 标记；`load_role_template(..., view=...)` 统一选版。
- L0 只补指定槽并给出处；L1 区分样例与必要字段；L2 示范单块循环与无候选 `do`；L3 逐条回应偏差、禁止先规范化路径。
- NDT `n_l2_prompt`/`d_l2_prompt`/`t_conversion_prompt`/`l3_ndt_prompt` 支持显式 `view` 或从已加载模板识别 `lw/0.1`；T 提示明确不得补写 N 缺失语义；默认 legacy 摘要均保持不变。

## 验收数据

### 定向双模（C 核心三文件）

| 模式 | 命令 | 结果 |
|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest tests.test_lightweight tests.test_layered_harness tests.test_l2_lightweight_plan -q` | `Ran 75 tests in 34.643s — OK` |
| `-O` | `.venv-df/bin/python -O -m unittest tests.test_lightweight tests.test_layered_harness tests.test_l2_lightweight_plan -q` | `Ran 75 tests in 33.402s — OK` |

### D1/D2

- 命令：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`
- 结果：`Ran 6 tests in 0.416s — OK`（仓库当前 `d1-d2/` 仅 6 项 D1，无 D2 测试文件；按实际数字报告）。

### 冻结相关定向复核

- 命令：`.venv-df/bin/python -m unittest tests.test_semantic_kernel_v03 tests.test_p4_primitive_admission tests.test_p41_stateful_certification tests.test_protocol_direction_v012 tests.test_supervisor_actions tests.test_bir_replay_v012 -q`
- 结果：`Ran 261 tests in 37.480s — OK`。

### 全量 discover

| 模式 | 命令 | 结果 |
|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests` | `Ran 1230 tests in 1720.559s — FAILED (errors=6, skipped=1)`；1223 通过 / 1 skipped（DF_T21）/ 0 failures / 6 errors |
| `-O` | `.venv-df/bin/python -O -m unittest discover -s tests` | `Ran 1230 tests in 1718.434s — FAILED (errors=6, skipped=1)`；1223 通过 / 1 skipped（DF_T21）/ 0 failures / 6 errors |

6 项 error 在双模中完全同集合，均为 `test_supervisor_web.HttpServerTests` 的 `socket.socket()` 沙箱 `PermissionError`：

1. `test_get_six_routes_200_and_unknown_404`
2. `test_serve_binds_ipv6_loopback`
3. `test_signoff_confirm_false_not_counted`
4. `test_signoff_missing_fields_400_no_execution`
5. `test_signoff_not_wired_501_no_side_effect`
6. `test_signoff_simulated_per_item_called_once`

这些用例在沙箱内单独运行也会在同一 socket 构造点失败；本单未改 `supervisor_web.py`。全量日志位于运行环境 `/tmp/lw_c_full_normal.log`、`/tmp/lw_c_full_O.log`（不在仓库内）。按“全量双模都绿才算做完”的验收口径，**不把本次全量运行计为 PASS**；当前会话的沙箱外升级复核未获批准，未取得沙箱外新证据。

### 冻结/旧版摘要自查

- `load_role_template(role, view='legacy')` 摘要：L0 `736265…2a50`、L1 `2b6a15…92b3`、L2 `8ec3f8…0ed4`、L3 `28f28e…e320`，与改动前一致；`lw/0.1` 均只多出版本段。
- `role_output_schema(role, view='legacy')` 与 `role_projection_schema(role, view='legacy')` 四个角色摘要逐项与改动前一致。
- NDT `n_l2_prompt`/`d_l2_prompt`/`t_conversion_prompt`/`l3_ndt_prompt` 默认 legacy 摘要与改动前一致。
- `git diff --name-only` 只含本单允许的 `data_factory/`、`prompts/layered_harness/`、`tests/` 与本报告；`behavior_proto/`、`schemas/`、`configs/`、`docs/ARA-R*`、`reports/data_factory/runs/` 无 tracked diff。
- 生产代码新增行无试点头 `flatten`/`from_iterable` 等硬编码（`git diff` grep 为空）。
- `training_eligible` 在新增 Plan/envelope/expanded summary/staging outcome 中均为 `false`；`formal_pass` 为 `false`，`binding_authorized`、`executable`、`available_for_bind` 均为 `false`。

## 对 BIR/BCS 机制的改动（单列）

- **无对冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 的改动。** `behavior_proto/`、`schemas/`、冻结 Validator、coverage 口径、正式数据准入与 Primitive 认证/安装状态均未修改。
- 新增的是显式 `lw/0.1` 外层视图：`lightweight.py` 的紧凑 BCS/Plan/Fact/Check/Event 与链接校验、`language_view.py` 的语言边界适配、`LayeredRuntime` 的 lw 分支与 `l2_behavior_plan.plan_branch` 分派。旧 `l2_behavior_plan_v1` 及 legacy harness 默认路径原样保留。
- 严格 BIR 分支在 lw L2 Schema 中保留；lw Plan 只做 wire/链接与展开，标记 `strict_validation='NOT_APPLIED'`、`formal_pass=False`，不传给严格 BIR Validator，不据此颁发严格 PASS 或绑定授权。

## 测试改动清单

- 新增 `tests/test_lightweight.py`：16 项，覆盖 `Python312View`（域/匹配/nullable/traits、strict/local/unknown、to_body 不半成品）、§6 五根正反例与 JSON 边界、BCS 投影/条款分片/假设/类型引用/blocking hole/effect hole、BCS/Plan/Check/Event 链接语义、v1 无损往返与 v2 不可降级、v2 完整建议暂存。
- 修改 `tests/test_layered_harness.py`：仅新增 `LightweightHarnessTests` 5 项（未改既有 23 项断言）；测试 lw 投影/输出分支独立、错版本/回显漂移/越权字段、FIM/补丁原文锚点、Runtime 原始/展开摘要、prompt 版本与无答案/无双契约快照。
- 修改 `tests/test_l2_lightweight_plan.py`：仅新增 `LightweightPlanV2Tests` 7 项（未改既有 24 项断言）；覆盖单块连续段、同名输出、未定义回退、无建议局部义务、伪造版本、条件写冲突、完整建议暂存。
- **未跳过任何既有测试、未放宽任何既有断言、未删除任何既有夹具。** 全量唯一 skip 是既有的 `test_DF_T21_export_json_parquet_readback`（`datasets`/`pyarrow` 未安装，按预期跳过）。

## 证据索引（文件 + 符号 + 原文）

| 文件:符号 | 原文/证据 |
|---|---|
| `data_factory/lightweight.py::schema_for_view` | `def schema_for_view(name: str) -> dict:`；`Return one standalone Draft 2020-12 schema selected by root name.` |
| `data_factory/lightweight.py::project_bcs` | `Blocking holes, unresolved effects and critical non-KNOWN facts cannot be` / `materialized into a complete BCS; they remain an L1 draft/upstream gap.` |
| `data_factory/lightweight.py::validate_links` | `Structural JSON Schema checks run first. Semantic checks then reject` … `reference-only use, duplicate/shadowed outputs, cycles, undefined fallback` … `NEXT with unresolved critical facts.` |
| `data_factory/lightweight.py::expand_plan` | `The returned record always remains l2_behavior_plan_v2. legacy_v1` / `is populated only when every step maps without inventing proposals or` / `dropping control; otherwise it stays None (no downgrade).` |
| `data_factory/lightweight.py::parse_json` | `Decode bounded JSON, rejecting duplicate keys and non-finite values.` |
| `data_factory/language_view.py::LanguageView` | `class LanguageView(Protocol):`；`describe(type_ref, scope)`, `supports(step, scope) -> Literal['strict','local','unknown']`, `to_body(plan, approved) -> list | None` |
| `data_factory/language_view.py::Python312View` | `The view interprets a language profile without extending its frozen capability table.`；`It never modifies those files, never executes candidate code, and never emits a strict body unless every mapping is supplied by an approved template.` |
| `data_factory/layered_harness.py::normalize_view` | `Select an explicit wire view; never guess from parse failure.` |
| `data_factory/layered_harness.py::fill_role_context_defaults` | `In legacy mode existing replacement behaviour is retained byte-for-byte; in` / `lw/0.1 mode only missing deterministic echo fields are filled and any` / `conflicting echo is rejected instead of silently rewritten.` |
| `data_factory/layered_harness.py::_projection_schema` | lw L2 分支 `'required': ['node_id','bcs','symbol_scope','candidates']`，属性含 `bcs/symbol_scope/candidates/feedback`；lw L3 分支保留 `path/region/base_hash/require_fidelity` 并含 `bcs/plan`。 |
| `data_factory/layered_harness.py::_l2_lightweight_output_schema` | lw L2 `oneOf` 为 `bir_body`、`l2_primitive_bind`、`l2_primitive_plan`、`l2_behavior_plan_v2`、`l2_need_context`；严格分支保留。 |
| `data_factory/layered_harness.py::_select_prompt_view` / `load_role_template` | `Legacy selection removes all <!-- minari:view ... begin/end --> blocks; because the blocks are appended after the original prompt, the legacy text (and its digest) stays identical...` |
| `data_factory/layered_harness.py::StatelessRoleInvoker` / `LayeredRuntime` | `self.view = normalize_view(view)`；`_expanded_summary` 保存 `original_digest`/`expanded_digest`/`lossless_v1`，`training_eligible=False`；lw handoff 注释 `The compact projection replaces the full upstream/handoff blob.` |
| `data_factory/l2_behavior_plan.py::plan_branch` | `Dispatch the closed plan branch by explicit Runtime view.`；`legacy` 返回 v1，`lw/0.1` 返回 §6 Plan v2。 |
| `data_factory/l2_behavior_plan.py::_stage_compact_plan_proposals` | `Stage only complete primitive_suggestion records for a lw/0.1 Plan.`；不完整建议仅跳过，不补样板。 |
| `data_factory/l2_ndt_experiment.py::_lw_prompt_suffix` | T 组后缀原文：`仅编码 N 计划已写出的语义；N 未提及的义务、分支、异常、数据依赖、状态或副作用不得自行补写，必要时返回 l2_need_context。` |
| `prompts/layered_harness/L2.md`（lw/0.1 段） | `单块遍历/累积写成一个 do，不要拆成跨块状态循环；无候选时直接写 do，不写 use，也不要求 suggest`。 |
| `prompts/layered_harness/L3.md`（lw/0.1 段） | `按 bcs terms 与 plan steps 逐条回应偏差并说明对应关系；保留原 path、region 与 original/prefix/suffix 锚点，禁止先把路径规范化、改写或折叠后再匹配。` |
| `tests/test_lightweight.py::RoundTripTests` | `test_legacy_v1_wire_roundtrip_keeps_exact_digest`、`test_lossless_v1_compact_v1_and_reverse_roundtrip`、`test_compact_plan_expands_but_never_downgrades_without_complete_support`。 |
| `tests/test_layered_harness.py::LightweightHarnessTests` | 错版本、回显漂移、越权字段、原 FIM/补丁锚点、Runtime 原始/展开摘要、prompt 版本快照。 |
| `tests/test_l2_lightweight_plan.py::LightweightPlanV2Tests` | 单块连续段、同名输出、未定义回退、无建议局部义务、伪造版本、条件写冲突、完整建议暂存。 |

## 红线与待用户处理

- 守夜精确暂存提交推送（未用 git add -A、未开分支）；改动仅在上表所列文件、TODO.md 及本报告。
- `docs/ARA-R-proposal-20261217.md` 保持未跟踪，未提交；`reports/data_factory/runs/` 未改未提交。
- `.env` 未读取；报告与代码中无密钥值。
- 未把任何未获用户原话确认的事项写成已确认；未把未完成全量双模写成完成。
- 守夜沙箱外复核已补齐（HttpServerTests 双模 8/8 OK），C 判定 PASS 并提交推送，队列自动接续 C.1。
