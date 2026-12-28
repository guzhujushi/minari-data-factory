# P0-04a L0 工具边界与 L1 引用回填审计报告（2026-12-28）

## 结论

- **定向双模 PASS，正式导出仍关闭，未产生可训练记录。** 新增离线确定性包装层 `data_factory/role_boundary_audit.py`（L0 路径/符号/诊断/参数边界 + L1 短引用分配、回填与签名来源审计）。本单定向测试常模 32/32 OK、`-O` 32/32 OK；指定的四个回归模块常模 51/51 OK、`-O` 51/51 OK。`training_eligible` 在 L0/L1 所有结果、审计记录与投影登记中恒为 `false`（`data_factory/role_boundary_audit.py::L0BoundaryAudit`、`::audit_l1_reference_backfill`、`::RoleAuditRecord`；测试 `tests/test_p0_04a_role_boundary_audit.py::AuditIntegrityAndEvidenceTests::test_training_eligible_false_everywhere`）。
- **只新增三文件；未改既有代码/测试/配置/TODO/历史报告。** 落点为 `data_factory/role_boundary_audit.py`、`tests/test_p0_04a_role_boundary_audit.py`、`reports/data_factory/P0_04A_ROLE_BOUNDARY_AUDIT_20261228.md`。`git status --short` 在报告写盘前仅有本单代码与测试两文件，以及任务开始前既有的三项未跟踪红线：`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/`。未使用 `git add`/`commit`/`push`。
- **首跑 EOF 与 ds 分段续写。** `/tmp/df-p004a.log` 末尾原文：`ERROR codex_core::tools::router: error=failed to parse function arguments: EOF while parsing a string at line 1 column 77162` 与 `ERROR: Incomplete response returned, reason: max_output_tokens`。首跑在一次性写 `role_boundary_audit.py` 时中断，续写前确认三个目标文件均未落盘（`ls` 报不存在）。本次 ds 依据 `/tmp/df-p004a-prompt.txt` 与日志中的现状探针续写，不重做设计；代码、测试、报告均按“单次工具调用只写一个文件的一段、每段 ≤150 行”分段追加，过程中两段草稿超过 150 行后立即回退并按 ≤150 行重写，未留超长单次输出。
- **未跑全量套件。** 按本单验收口径只跑定向双模（本单 + 四个指定回归），未跑全量 460 项；冻结审计数字记为未测（未证实）。冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 与 lw/0.1 未改动。

## 依据与改动清单

| 文件 / 符号 | 本单行为 | 依据原文 |
|---|---|---|
| `data_factory/role_boundary_audit.py::classify_l0_path` | 显式路径段与文件命名规则，禁止绝对路径、`..` 穿越、秘密、隐藏测试、候选答案；返回具体拒绝码 | 提案 `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §6.1 L0：“按选择结果提供路径、符号、引用和诊断查询，限公开快照。保留相关 warning、错误码和目标信息，滤无关 info、秘密、隐藏测试和候选答案” |
| `::L0BoundaryAudit` | 只读包装 `ReadOnlyRepoSnapshot`/`L0ReadOnlyTools`：公开快照过滤、限定名符号解析、裸同名歧义、快照缺失 UNKNOWN、诊断过滤与脱敏、按 `_l0_tool_argument_schemas` 校验参数 | 同上；§9.1 P0-04：“L0 工具边界、L1 引用回填审计、L2 类型方向/状态/权限、L3 交接及恢复测试。只开放已验角色” |
| `::signature_provenance`、`::allocate_l1_short_refs` | 记录工程签名 vs 模拟 Python def 的参数来源；Runtime 登记短引用（`L1:goal`、`L1:contract`、`L1:signature`）的来源字段、分配者与确定性依据 | §6.1 L1：“用工程签名替代模拟 Python def，Runtime 分配短引用，模型只补需求和歧义。缺引用可确定填充，冲突不能覆盖” |
| `::audit_l1_reference_backfill`、`::_audit_l2_references`、`::_audit_l1_references` | 缺引用唯一确定时回填并写审计记录；显式错误/冲突拒绝且不改写；多义拒绝；显式正确保留；模拟/缺失签名拒绝签名派生回填；自动回填字段不计监督 | §6.1 L1 验收：“显式错误 goal_ref 拒绝，自动字段不计监督”；§6.1：“缺引用可确定填充，冲突不能覆盖” |
| `::RoleAuditRecord`、`::verify_audit_record` | 每条记录含角色、字段、判定、错误码/依据、输入摘要、值摘要与 canonical digest；篡改后校验拒绝；`training_eligible` 恒 false | 提案 §6.3：“每次验证生成不可变 receipt……”；仓库摘要规则 `data_factory/common/schema.py::canonical`/`::digest` |
| `tests/test_p0_04a_role_boundary_audit.py` | 32 项离线确定性测试；夹具自建内存仓库与临时目录，不依赖真实教师调用 | §9.1 P0-04 验收；任务 P0-04a 提示词 |
| `reports/data_factory/P0_04A_ROLE_BOUNDARY_AUDIT_20261228.md` | 本报告：规则表、拒绝码、双模数据、行为偏差证据、P0-04b 接缝与未覆盖项 | `TODO.md` 报告口径与 AGENTS.md |

### 只读导入面与不改行为声明

`data_factory/role_boundary_audit.py` 顶部导入面固定为：

- `from .common.schema import canonical, digest` —— 复用仓库现有 canonical 序列化与 SHA-256 摘要。
- `from .layered_harness import (L0_TOOL_NAMES, L0ReadOnlyTools, ReadOnlyRepoSnapshot, _l0_tool_argument_schemas, fill_role_context_defaults, resolve_limits, signature_parameters, validate_role_output)` —— 复用现有形状；其中 `ReadOnlyRepoSnapshot`、`L0ReadOnlyTools` 只被实例化/查询，`_l0_tool_argument_schemas` 原样用于 `Draft202012Validator`，`signature_parameters` 原样解析参数名，`fill_role_context_defaults` 用于 L2 既有 echo 填充的一致性核对，`validate_role_output` 用于 L1/L2 结果形状校验。
- `from jsonschema import Draft202012Validator` —— 仅按既有 `_l0_tool_argument_schemas` 的封闭 schema 校验，审计层不放宽任何既有约束。

未导入/调用网络、模型/教师 API；未读取 `.env`、密钥值或 `reports/data_factory/runs/` 内容；未执行仓库任意配置或回调；未改动 `eight_views`、`layered_admission`、`training_admission`、`dataset_export`、`production_policy`、`verification_receipts` 或 P0-01b 金样。

## L0 边界规则（写死在 `classify_l0_path` / `L0BoundaryAudit`）

### 1. 路径边界规则

`data_factory/role_boundary_audit.py::classify_l0_path` 按以下顺序判定并返回 `(allowed, code, reason)`；`L0BoundaryAudit.__init__` 对 mapping / `ReadOnlyRepoSnapshot` / 目录来源统一过滤，只保留允许路径进入公开快照；`L0BoundaryAudit.call` 对 `read_region` 的 `path` 先做路径分类再走参数 schema，保证越界/敏感路径不被 schema 错误或“不存在”掩盖。

| 规则类 | 显式判定（小写路径段 / 文件名规则） | 拒绝码 |
|---|---|---|
| 非法形状 | 非字符串、空串、超 `max_path_chars`、含 NUL 或反斜杠、空段或 `.` 段 | `L0_PATH_INVALID` |
| 绝对路径越界 | 以 `/` 开头，或 `^[A-Za-z]:` 盘符 | `L0_PATH_ABSOLUTE` |
| 父级穿越 | 任一路径段为 `..` | `L0_PATH_TRAVERSAL` |
| 秘密路径段 | `.git`、`.ssh`、`.aws`、`.gnupg`、`secrets`、`credentials` | `L0_PATH_SECRET` |
| 秘密文件名 | `.env`、`.env.*`；后缀 `.pem`/`.key`/`.p12`/`.pfx`；全名 `id_rsa`、`id_ed25519`、`credentials`、`credentials.json`、`secrets`、`secrets.json`、`secrets.yaml`、`secrets.yml`、`token`、`token.txt`、`token.json`、`api_key.txt`；前缀 `secret.`、`secrets.`、`token.`、`api_key.` | `L0_PATH_SECRET` |
| 隐藏测试路径段 | `hidden_tests`、`hidden-tests`、`hidden_test`、`private_tests`、`private-tests`、`held_out`、`holdout`、`oracle`、`oracles`、`oracle_cases`、`golden_tests` | `L0_PATH_HIDDEN_TEST` |
| 隐藏测试文件名 | 前缀 `test_hidden`、`hidden_test`、`oracle_`；后缀 `_hidden_test.py`、`_oracle.py` | `L0_PATH_HIDDEN_TEST` |
| 候选答案路径段 | `answers`、`candidate_answers`、`candidate-answers`、`private_answers`、`reference_answers`、`golden_answers` | `L0_PATH_CANDIDATE_ANSWER` |
| 候选答案文件名 | 前缀 `answer.`、`answers.`、`candidate_answer.`、`candidate_answers.`、`reference_answer.`、`golden_answer.` | `L0_PATH_CANDIDATE_ANSWER` |
| 边界允许但不在快照 | 合法相对路径、不在公开快照文件集中 | 非拒绝：`status=NOT_FOUND`, `code=L0_PATH_NOT_FOUND` |

- 允许的正常路径查询返回可追溯引用：`read_region` 的 `refs[0]` 含 `path`、`content_digest`（`digest(file_text)`）、`start_line`、`end_line`；`find_symbol` 的 `refs` 含 `path`、`content_digest`、`symbol`、`line`、`end_line`、`qualified_name`；`find_references` 含 `path`、`content_digest`、`symbol`、`references_digest`；`repo_overview` 含逐文件 `content_digest` 与快照级 `snapshot_digest`。
- 拒绝结果固定 `status=REJECTED`、`code` 为上述具体码、`data=None`；不返回被拒文件内容；不会把 `.env`/隐藏测试/候选答案改写成 `L0_PATH_NOT_FOUND` 或 `L0_SYMBOL_NOT_FOUND`。测试：`L0PathBoundaryTests::test_path_boundary_rejections_use_specific_codes`、`::test_directory_snapshot_filters_hidden_and_answer_files`、`L0DiagnosticsTests::test_diagnostics_drop_hidden_test_and_answer_targets`。

### 2. 符号与引用查询规则

- **限定名**写作 `<module>::<symbol>`（如 `pkg.a::helper`、`pkg/a.py::helper`、`pkg/a::helper`）。`::` 前半段先经 `classify_l0_path`（点号模块名先映射为路径）判定；隐藏测试/候选答案/穿越/绝对路径的限定名直接以路径码拒绝（测试 `L0SymbolAndReferenceTests::test_qualified_hidden_or_answer_symbol_paths_are_rejected`）。
- **模块解析**按 `_resolve_module_file`：`pkg/a.py` 直配；`pkg/a` → `pkg/a.py` 或 `pkg/a/__init__.py`；`pkg.a` → `pkg/a.py` 或 `pkg/a/__init__.py`。模块存在且声明唯一时返回该文件声明（`pkg.a::helper` 命中 `pkg/a.py:1`，`pkg.b::helper` 命中 `pkg/b.py:4`；测试 `::test_qualified_symbol_hits_correct_declaration_across_modules`）。
- **裸同名多命中**：`find_symbol` / `find_references` 统计公开快照内声明（`function`/`class`/`method`）；多于一个时返回 `status=AMBIGUOUS`、`code=L0_SYMBOL_AMBIGUOUS`、`data.candidates` 列出全部候选，不返回单选的 `matches`，不任选其一（测试 `::test_bare_symbol_with_multiple_declarations_reports_ambiguity`）。
- **确实不存在 vs 不可用**：快照存在但无声明 → `status=NOT_FOUND`, `code=L0_SYMBOL_NOT_FOUND`；`repo=None`（快照缺失/不可用）→ `status=UNKNOWN`, `code=L0_SNAPSHOT_UNAVAILABLE`，绝不答“符号不存在”；空快照 `{}` 属于可用但空 → `NOT_FOUND`。测试 `::test_absent_symbol_vs_unavailable_snapshot`。
- **引用范围**：限定名引用限定在解析出的模块文件内；裸引用要求声明唯一，否则沿用歧义/不存在语义；所有查询面只读公开快照，隐藏测试与候选答案不进入 `overview`/`find_symbol`/`find_references`/`read_region`（测试 `::test_find_references_scopes_qualified_and_filters_hidden`）。

### 3. 诊断过滤与脱敏规则

诊断查询由 `data_factory/role_boundary_audit.py::DiagnosticsMixin.query_diagnostics` 提供，并通过 `L0BoundaryAudit.query_diagnostics` 暴露；不加入现有五工具 `L0_TOOL_NAMES`，`call('diagnostics', ...)` 仍按未知工具拒绝，避免改变既有 schema。

- **可用性**：`records is None` 视为诊断源不可用，返回 `status=UNKNOWN`, `code=L0_DIAGNOSTICS_UNAVAILABLE`；非 list/tuple 返回 `REJECTED`, `code=L0_DIAGNOSTIC_INVALID`。
- **保留范围**：只保留 `severity`/`level` 归一化为 `warning`/`error` 的条目（`warn`→`warning`、`err`→`error`）；`info`/`debug`/缺省等全部滤除并计入 `data.filtered_info`。保留 `code`、`target`、`line`/`column`/`symbol`。
- **秘密样式脱敏**：`_redact_secret_text` 写死三条正则——`_SECRET_ASSIGN_RE`（`api_key|access_key|secret_key|private_key|key|secret|token|password|passwd|authorization` 后跟 `:`/`=` 赋值）、`_BEARER_RE`（`Bearer <token>`）、`_SK_TOKEN_RE`（`sk-...`）——将值替换为 `[REDACTED]`，条目标记 `redacted=true`，保留错误码与目标信息（测试 `L0DiagnosticsTests::test_diagnostics_redact_secret_like_values`）。
- **隐藏/答案路径**：若诊断 `target`/`path`/`file` 经 `classify_l0_path` 判为隐藏测试、候选答案或秘密路径，整条丢弃并计入 `filtered_blocked_path`，不返回该条 `message` 与路径（测试 `::test_diagnostics_drop_hidden_test_and_answer_targets`）。

### 4. 工具参数 schema 规则

- 工具名必须在 `L0_TOOL_NAMES`（`repo_overview`、`find_symbol`、`read_region`、`find_references`、`ask_user`）；未知工具（含 `edit_file`/`diagnostics`）→ `REJECTED`, `L0_UNKNOWN_TOOL`。
- 参数必须是 JSON 对象（`Mapping`）；否则 `L0_ARGUMENT_INVALID`。逐工具直接用 `_l0_tool_argument_schemas(resolve_limits(limits))[tool]` 交给 `Draft202012Validator`；不放宽、不增删字段。错误码映射：`required`→`L0_ARGUMENT_MISSING`、`additionalProperties`→`L0_ARGUMENT_UNKNOWN`、`type`→`L0_ARGUMENT_TYPE`、其余约束（enum/min/max/pattern 等）→`L0_ARGUMENT_INVALID`。
- 既有区域/结果上限保持：`start_line > end_line`→`L0_REGION_INVALID`；跨度超 `max_tool_region_lines`→`L0_REGION_TOO_LARGE`；结果 canonical 字节超 `max_tool_result_chars`→`L0_RESULT_TOO_LARGE`（测试 `L0ToolArgumentSchemaTests::test_unknown_and_malformed_arguments_rejected_by_existing_schema`、`::test_region_and_existing_schema_limits_not_loosened`）。

### L0 拒绝/状态码表

| 码 | 状态 | 命中条件 |
|---|---|---|
| `L0_UNKNOWN_TOOL` | REJECTED | 工具名不在既有 `L0_TOOL_NAMES` 五工具集（含把 `diagnostics` 当工具调用） |
| `L0_ARGUMENT_INVALID` / `L0_ARGUMENT_MISSING` / `L0_ARGUMENT_UNKNOWN` / `L0_ARGUMENT_TYPE` | REJECTED | 参数非对象；缺必需参；多参/未知参；类型不符；其他 schema 约束失败 |
| `L0_PATH_INVALID` / `L0_PATH_ABSOLUTE` / `L0_PATH_TRAVERSAL` | REJECTED | 非法路径形状；绝对路径/盘符；`..` 穿越 |
| `L0_PATH_SECRET` / `L0_PATH_HIDDEN_TEST` / `L0_PATH_CANDIDATE_ANSWER` | REJECTED | 命中上表秘密/隐藏测试/候选答案的路径段或文件名规则 |
| `L0_PATH_NOT_FOUND` | NOT_FOUND | 路径边界允许但不在公开快照内 |
| `L0_SYMBOL_INVALID` | REJECTED | 空符号或非法限定名格式 |
| `L0_SYMBOL_AMBIGUOUS` | AMBIGUOUS | 裸同名在公开快照内多声明，返回全部候选 |
| `L0_SYMBOL_NOT_FOUND` | NOT_FOUND | 快照存在且边界允许，但模块/声明确实不存在 |
| `L0_SNAPSHOT_UNAVAILABLE` | UNKNOWN | 快照缺失/不可用（`repo=None`），不做符号不存在断言 |
| `L0_REGION_INVALID` / `L0_REGION_TOO_LARGE` / `L0_RESULT_TOO_LARGE` | REJECTED | 行号区间非法；读取跨度超限；结果超 `max_tool_result_chars` |
| `L0_DIAGNOSTICS_UNAVAILABLE` / `L0_DIAGNOSTIC_INVALID` / `L0_TOOL_ERROR` | UNKNOWN / REJECTED / REJECTED | 诊断源不可用；诊断源非列表；既有工具内部错误 |

## L1 短引用分配与回填审计规则

### 1. Runtime 短引用登记（`allocate_l1_short_refs`）

对 `goal_ref` 与 `contract_ref` 依次收集投影候选（均为确定性、只读）：

1. `projection['short_refs'][field]` → `projection_field='$.short_refs.<field>'`，`basis='projection_short_refs'`；
2. `projection[field]` → `projection_field='$.<field>'`，`basis='projection_declared_ref'`；
3. `projection['upstream']['message']`（仅 `kind=='l1_formal_goal_contract'`）：有 `goal` → `L1:goal`（`$.upstream.message.goal`，`projection_upstream_l1_goal`）；`contract` 为对象 → `L1:contract`（`$.upstream.message.contract`，`projection_upstream_l1_contract`）；
4. `projection['goal']`/`projection['contract']` → 确定性 `L1:goal`/`L1:contract`（`$.goal`/`$.contract`，`projection_goal_field`/`projection_contract_field`）；
5. `projection['ref_candidates'][field]` 列表条目 → `$.ref_candidates.<field>[i]`，`basis='projection_ref_candidates'`。

短引用格式写死为 `^L1:[A-Za-z][A-Za-z0-9_-]*$`。候选去重后：1 个唯一值 → `status=ALLOCATED`，登记 `allocator='runtime'`、`projection_field`、`basis`、`value_digest`；多于 1 个不同值 → `status=AMBIGUOUS` 并列出全部候选、不选定；0 个 → `UNAVAILABLE`。每个字段同时写一条 `RoleAuditRecord`（`role='L1'`、`decision=ALLOCATED|ABSENT|REJECTED`、`input_digest=digest(projection)`、`value_digest=digest(ref)`）。测试：`L1ReferenceBackfillTests::test_runtime_allocates_l1_refs_with_provenance`。

### 2. 缺失回填、显式错误与冲突（`_audit_l2_references`、`role='L2'`  legacy `l2_behavior_plan`）

- **缺引用且投影唯一确定**：字段缺失且登记为 `ALLOCATED` → 回填 `filled[field]=entry['ref']`，写审计记录（`role='L2'`、`field`、`decision=BACKFILLED`、`code=None`、`basis='projection_field=…;allocator=runtime;basis=…'`、`value=ref`、`auto_filled=true`、`input_digest=digest(原模型输出)`、`value_digest=digest(ref)`）。`goal_ref` 与 `contract_ref` 均适用。测试 `::test_missing_refs_backfilled_with_audit_records_and_supervision_exclusion`。
- **显式正确**：显式值等于登记值 → 原样保留，写 `decision=PRESERVED`、`auto_filled=false`，不产生任何 `auto_filled=true` 记录，结果 `auto_filled_fields=[]`。测试 `::test_explicit_correct_refs_preserved_without_auto_filled`。
- **显式错误/冲突不得覆盖**：不是 `L1:` 语法（如 `root` 或非字符串）→ 拒绝 `L1_REF_INVALID`；语法正确但与投影登记值冲突（如 `L1:other`）→ 拒绝 `L1_REF_MISMATCH`；投影未分配该 `L1:` 引用 → 拒绝 `L1_REF_UNKNOWN`。拒绝时结果 `value` 保持原模型输出（不回填、不改写显式值），`auto_filled_fields=[]`。测试 `::test_explicit_wrong_goal_ref_rejected_and_not_rewritten`。
- **回填多义**：投影候选不唯一时，字段缺失 → 拒绝 `L1_REF_BACKFILL_AMBIGUOUS`；显式值命中歧义候选之一 → 仍拒绝 `L1_REF_BACKFILL_AMBIGUOUS`；显式值不在候选内 → 拒绝 `L1_REF_UNKNOWN`；绝不任选其一。测试 `::test_ambiguous_and_unavailable_backfill_rejected`。
- **无法确定**：`goal_ref` 缺失且投影无候选 → 拒绝 `L1_REF_BACKFILL_UNAVAILABLE`；可选 `contract_ref` 缺失且无候选 → 保持缺省（登记阶段已记 `ABSENT`），不强行填。测试 `::test_optional_contract_ref_absent_and_invalid_requests`。
- **与既有 `fill_role_context_defaults` 一致性**：回填后调用现有 `fill_role_context_defaults('L2', original, projection)`；若既有 harness 对 `goal_ref`/`contract_ref` 的填充值与审计登记值不同 → 拒绝 `L1_REF_HARNESS_CONFLICT`（防旧硬编码覆盖投影事实）；无冲突时记录 `harness_context_fill_fields`。随后调用 `validate_role_output('L2', filled, projection=projection, view=view)`；失败按异常码或 `L1_OUTPUT_INVALID` 拒绝。测试不跳过、不放宽既有校验。

### 3. L1 输出与 L1 wire 边界（`_audit_l1_references`、`role='L1'`）

- 既有 `_l1_output_schema` 为 `additionalProperties: False`，L1 wire 本身不携带 `goal_ref`/`contract_ref`。Audit 不向 L1 wire 注入引用；若模型 L1 输出显式带 `goal_ref`/`contract_ref`：非法/不匹配按 `L1_REF_INVALID`/`L1_REF_MISMATCH` 拒绝；即使语法正确且与投影一致，也因既有 schema 不接受额外字段而拒绝 `L1_REF_WIRE_UNSUPPORTED`（不静默剥离、不伪造接受）。测试 `L1SignatureProvenanceTests::test_explicit_refs_in_l1_wire_rejected_without_strip`。
- 无引用字段时：对签名派生 `contract.inputs` 回填后，使用 `validate_role_output('L1', candidate)` 校验形状；失败按 `L1_OUTPUT_INVALID` 或异常码拒绝并保留原输出。

### 4. 签名口径（`signature_provenance`）

- 输入可为 `{'text': …, 'source': …}` 映射或字符串；参数列表由现有 `signature_parameters(text)` 计算（Python 兼容时 AST，其他形状走其既有 fallback 切分），如实记录 `parameters`、`parameter_count`、`text_digest`、`parameter_source`。
- 来源判定写死：`source` 为 `engineering`/`engineering_signature` → `parameter_source='engineering_signature'`、`engineering=true`；`source` 为 `simulated`/`simulated_def`/`simulated_python_def`/`synthetic`/`synthetic_def`/`synthetic_signature`/`python_def`，或文本以 `def ` 开头且未声明工程来源 → `parameter_source='simulated_python_def'`、`engineering=false`、`simulated=true`；裸字符串不以 `def ` 开头 → `unknown_signature`（绝不冒充工程签名）；`None` → `missing`。
- **模拟/合成签名不得进入回填依据**：签名登记为 `BLOCKED`（`code=L1_SIGNATURE_NOT_ENGINEERING`），不分配 `L1:signature`；当 L1 `contract.inputs` 缺失/为空而需要签名派生回填时，直接拒绝 `L1_SIGNATURE_NOT_ENGINEERING`。测试 `L1SignatureProvenanceTests::test_simulated_python_def_cannot_backfill_inputs`、`::test_string_signature_never_claimed_as_engineering`。
- **无工程签名时选定语义=拒绝**（写死并测试）：完全没有签名且需要签名派生回填 → 拒绝 `L1_SIGNATURE_UNAVAILABLE`；显式签名参数与投影签名不一致 → 拒绝 `L1_SIGNATURE_CONFLICT`。测试 `::test_missing_engineering_signature_rejects_backfill`。
- **工程签名允许的签名派生回填**：当 `contract.inputs` 缺失或为空且 `signature_ref` 为 `ALLOCATED`（工程签名）时，回填 `contract.inputs=[{'name': p, 'type': {'unknown': True}} for p in parameters]`，写记录 `field='contract.inputs'`、`decision=BACKFILLED`、`auto_filled=true`、`basis` 含 `engineering_signature`/`parameter_source`/`parameters`、`value_digest=digest(inputs)`；模型已提供非空 inputs 时写 `PRESERVED` 不覆盖。测试 `::test_engineering_signature_recorded_and_allows_inputs_backfill`。
- 既有 `fill_role_context_defaults('L1', …)` 对 L1 是空操作（探针结果 `fills=[]`）；测试 `::test_existing_l1_fill_defaults_is_noop` 固定该行为，审计层不修改它。

### 5. 自动字段不计监督（写死字段名）

`data_factory/role_boundary_audit.py::L1_SUPERVISION_EXCLUDED_FIELDS` 写死为 `('goal_ref', 'contract_ref', 'contract.inputs')`，不随输入变化。`_supervision_metadata` 输出 `excluded_fields`、`auto_filled_fields`、`excluded_auto_filled`、`counted_as_supervision`；任何 `auto_filled=true` 字段必须落在排除列表内，`counted_as_supervision` 必须为空。测试 `test_missing_refs_backfilled_with_audit_records_and_supervision_exclusion` 与 `test_engineering_signature_recorded_and_allows_inputs_backfill` 均断言 `counted_as_supervision==[]`；禁止把自动字段当作监督目标。

### 6. 审计记录不可变与可追溯

`RoleAuditRecord` 为 frozen dataclass，`to_dict()` 生成含 `kind`、`audit_version`、`role`、`field`、`decision`、`code`、`basis`、`value`、`auto_filled`、`input_digest`、`value_digest`、`training_eligible`、`record_digest` 的映射；`record_digest = common.schema.digest(payload without record_digest)`（canonical JSON SHA-256）。`verify_audit_record` 校验必需字段、`training_eligible is False` 并重算摘要：字段篡改/值篡改/摘要篡改 → `AUDIT_RECORD_TAMPERED`；缺字段或训练标志非 false → `AUDIT_RECORD_INVALID`；构造时 `training_eligible=True` → `AUDIT_TRAINING_FLAG`。测试 `AuditIntegrityAndEvidenceTests::test_audit_record_required_fields_and_tamper_rejection`。摘要仅证明内容完整性，不是签名；真实性仍须受信 Store/驱动，与 P0-03b 同界。

### L1 / 审计记录拒绝码表

| 码 | 命中条件 |
|---|---|
| `L1_ROLE_UNSUPPORTED` / `L1_OUTPUT_INVALID` | 角色非 L1/L2；模型输出非 mapping |
| `L1_SHORT_REF_INVALID` | 投影候选不是合法 `L1:` 短引用 |
| `L1_REF_INVALID` | 显式 `goal_ref`/`contract_ref` 非字符串或不匹配 `^L1:` 语法（如 `root`） |
| `L1_REF_MISMATCH` | 显式引用与投影登记值冲突（如 `L1:other` vs `L1:goal`） |
| `L1_REF_UNKNOWN` | 显式 `L1:` 引用未被投影分配，或不在歧义候选内 |
| `L1_REF_BACKFILL_AMBIGUOUS` | 投影候选不唯一，拒绝回填或拒绝验证显式歧义引用 |
| `L1_REF_BACKFILL_UNAVAILABLE` | 必需 `goal_ref` 缺省且投影无法唯一确定 |
| `L1_REF_HARNESS_CONFLICT` | 既有 harness 填充的引用与审计登记值不同 |
| `L1_REF_WIRE_UNSUPPORTED` | L1 输出显式携带既有 schema 不接受的引用字段 |
| `L1_SIGNATURE_NOT_ENGINEERING` | 模拟/合成/未知来源签名不得作为签名派生回填依据（选定语义：拒绝） |
| `L1_SIGNATURE_UNAVAILABLE` | 需签名派生回填但完全无签名（选定语义：拒绝） |
| `L1_SIGNATURE_CONFLICT` | 显式签名参数与投影签名不一致 |
| `AUDIT_RECORD_TAMPERED` / `AUDIT_RECORD_INVALID` / `AUDIT_TRAINING_FLAG` | 审计记录被篡改；缺字段或训练标志非法；构造带训练标志 |

## 现有行为偏差与包装层拦截证据

按任务硬约束，本单**不修改** `data_factory/layered_harness.py`、`l2_behavior_plan.py` 或任何既有代码；首跑探针与续写探针确认以下现有 raw 行为与目标边界不符，均由新增审计层只读包装并在测试中固化证据（未把 raw 行为写成合规，未改现有代码凑绿，未放宽断言）：

| 现有符号与原文/实际行为 | 本单测试证据 | 审计层处理 |
|---|---|---|
| `data_factory/layered_harness.py::_is_sensitive_path` 只过滤 `.git`、`.env`/`.env.*`、`.pem/.key/.p12/.pfx`、`id_rsa`/`id_ed25519`/`credentials(.json)`；`ReadOnlyRepoSnapshot` 仍收入 `hidden_tests/*` 与 `answers/*` | `AuditIntegrityAndEvidenceTests::test_existing_raw_l0_and_l1_gaps_are_documented_not_hidden`：raw `L0ReadOnlyTools(SAMPLE_REPO).call('find_symbol', {'symbol':'helper','kind':'function'})` 的 `total=3`，含 `hidden_tests/test_hidden_helper.py` | `L0BoundaryAudit.__init__` 用 `classify_l0_path` 过滤所有来源，公开快照只含允许文件；`read_region`/`find_symbol`/`find_references`/`overview` 均不返回隐藏与答案内容；直接查询以 `L0_PATH_HIDDEN_TEST`/`L0_PATH_CANDIDATE_ANSWER` 拒绝 |
| `data_factory/layered_harness.py::L0_TOOL_NAMES` 只有五个工具（`repo_overview`、`find_symbol`、`read_region`、`find_references`、`ask_user`），`L0ReadOnlyTools` 无诊断查询方法 | `test_existing_raw_l0_and_l1_gaps_are_documented_not_hidden` 断言 `not hasattr(raw, 'query_diagnostics')` 且 `L0_TOOL_NAMES` 保持不变；`L0DiagnosticsTests` 全部通过 | 诊断查询以 `L0BoundaryAudit.query_diagnostics`（`DiagnosticsMixin`）单独暴露，不改五工具 schema，`call('diagnostics', ...)` 仍为 `L0_UNKNOWN_TOOL` |
| `ReadOnlyRepoSnapshot.find_symbol`（`layered_harness.py` 第 1753 行起）裸名直接收集全部 `row['name'] == symbol` 匹配，无歧义错误码；对 `repo=None`/空快照同样返回 `total=0`，与“符号不存在”无法区分 | `test_absent_symbol_vs_unavailable_snapshot`：`L0ReadOnlyTools(None).call('find_symbol', {'symbol':'helper'})` 的 `data.total == 0`；审计层 `L0BoundaryAudit(None)` 返回 `UNKNOWN/L0_SNAPSHOT_UNAVAILABLE` | 裸同名多声明返回 `AMBIGUOUS/L0_SYMBOL_AMBIGUOUS` 并列出全部候选；快照缺失返回 `UNKNOWN`，仅快照存在且确实无声明才 `NOT_FOUND/L0_SYMBOL_NOT_FOUND`；限定名按模块命中正确声明 |
| `layered_harness.py::fill_role_context_defaults` 对 `role_id='L1'` 无 L1 专门分支，探针 `fill_l1_noop []`；`_l1_output_schema` 为 `additionalProperties: False`，`validate_role_output('L1', dict(l1, goal_ref='root'))` 报 `SchemaError: Additional properties are not allowed ('goal_ref' was unexpected)` | `L1SignatureProvenanceTests::test_existing_l1_fill_defaults_is_noop`、`AuditIntegrityAndEvidenceTests::test_existing_raw_l0_and_l1_gaps_are_documented_not_hidden` 断言 raw `ValueError` | 审计层不改 L1 schema、不向 L1 wire 注入字段：Runtime 登记短引用（`L1:goal`/`L1:contract`/`L1:signature`），L2 legacy plan 缺引用由 `audit_l1_reference_backfill` 回填并写审计记录；显式错误/冲突拒绝且不改写 |
| `data_factory/l2_behavior_plan.py::fill_behavior_plan_context` 在 upstream L1 存在时硬编码 `goal_ref='L1:goal'`、`contract_ref='L1:contract'`（`replace_conflict=False`），无投影来源/provenance/supervision 标记；`fill_role_context_defaults('L2', …)` 只返回无 `auto_filled` 的填充列表 | `L1ReferenceBackfillTests` 断言回填审计记录含 `allocator=runtime`、`projection_field`、`auto_filled=true`、监督排除；`_audit_l2_references` 调用现有 `fill_role_context_defaults` 做一致性核对 | 审计层保留既有 harness 行为只读核对；不一致时以 `L1_REF_HARNESS_CONFLICT` 拒绝（防回归守卫）；回填与冲突判定由审计层统一出码与记账 |

**关于是否 BLOCKED：** 任务交付物本身是“L0 工具边界与 L1 引用回填的离线审计/校验层”，且明确禁止修改 `layered_harness` 等既有代码；上述 raw 偏差全部可由新审计包装层确定性拦截并在测试中固定证据，因此**未触发 BLOCKED**。若后续要求直接修改 `layered_harness` 自身行为，需另立允许改既有文件的工单；本单不擅自修改。

## 验收数据与测试改动清单

| 命令（仓库根目录，`.venv-df`） | 常模 | `-O` 模 |
|---|---|---|
| `python -B -m unittest tests.test_p0_04a_role_boundary_audit` | 32 tests / 0.063s / OK | 32 tests / 0.064s / OK（`python -O -B`） |
| `python -B -m unittest tests.test_p0_03b_production_policy tests.test_p0_03a_verification_receipts tests.test_p0_02c_four_rejections tests.test_p0_01b_golden_replay` | 51 tests / 6.440s / OK | 51 tests / 6.721s / OK（`python -O -B`） |

- 补充相关回归：`python -B -m unittest tests.test_layered_harness` 34/34 OK（37.021s）；`python -O -B` 34/34 OK（30.082s）；确认只读导入与包装未改变既有 `layered_harness` 行为。

- 测试改动清单：仅新增 `tests/test_p0_04a_role_boundary_audit.py`（32 项，覆盖 L0 路径/符号/引用/诊断/参数边界、L1 分配/回填/显式错误/歧义/签名/监督/审计记录完整性）；**既有测试 0 修改、0 跳过、0 放宽断言**。未跑全量 460 项双模，按本单定向验收口径执行；冻结审计数字记为未测（未证实）。
- 测试夹具有意复用 `tests/test_l2_lightweight_plan.py` 的合法 legacy `l2_behavior_plan` / L1 upstream 投影形状（自建副本，不导入该测试文件），`validate_role_output('L2', …)` 真实执行，无 mock 通过。
- **对 BIR/BCS 机制的改动：无。** 新模块不读写冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw/0.1 wire，不改 Validator/Scorer/coverage 口径，不新增协议字段；仅消费 `layered_harness` 的既有角色输出/投影形状与 `common.schema` 摘要规则。

## 与 P0-04b 的接缝

- **范围切分**：P0-04b 负责 L2 类型方向/状态/权限、L3 交接及恢复测试；本单只交付 L0 工具边界与 L1 短引用回填审计，不实现 L2 类型方向/状态/权限，也不改 `lightweight.py::project_bcs`。
- **可复用的确定性接口**：`classify_l0_path`（L0 路径规则唯一来源）、`L0BoundaryAudit`（五工具包装 + `query_diagnostics`）、`signature_provenance`（工程签名 vs 模拟 def 来源）、`allocate_l1_short_refs`（Runtime 短引用登记）、`audit_l1_reference_backfill`（回填/冲突/显式错误/监督排除）、`verify_audit_record`（记录完整性）。P0-04b 的 L2 计划与 L3 交接在引用上游 L1 时应复用 `L1_REF_PATTERN` 与审计记录中的 `auto_filled`/监督排除语义。
- **不得越界**：P0-04b 不得把本单 `auto_filled=true` 字段计作监督，不得把 `audit_l1_reference_backfill` 的结果直接当作 `VerificationReceipt` 或正式 manifest 候选；`verification_receipts` / `production_policy` 的受信驱动与证据门禁保持不变。正式接入 `LayeredRuntime` / `StatelessRoleInvoker` 或直接修改 `layered_harness` 需要另立允许改既有文件的工单。
- **P0-01b 金样不动**：`golden:l2:goal-ref-root`（`BEHAVIOR_PLAN_GOAL_REF`, `actual=root`）期望值未改；本单回归 `tests.test_p0_01b_golden_replay` 双模通过。

## 未覆盖项（如实列出）

- 未跑全量 460 项双模、D1/D2 与冻结审计（按本单口径只跑定向 32 + 指定回归 51 + 相关 harness 34）；冻结审计 0 违规数字未测/未证实。
- 未接真实编译器/工具链诊断输入与真实仓库扫描（仅内存仓库与临时目录夹具；未验证超大快照截断组合、符号链接竞态、非 UTF-8/二进制文件）。
- 未实现 Java/Go/Rust/TS 符号解析器；L0 符号查询复用现有 Python AST + 文本匹配形状。`signature_parameters` 对非 Python 签名形状沿用其既有 fallback，来源判定依赖调用方提供的 `source` 元数据，未从真实编译器提取签名。
- 未实现 L2 类型方向/状态/权限、L3 交接/恢复（属 P0-04b）。
- `L1_REF_HARNESS_CONFLICT` 是防既有 harness 硬编码漂移的守卫；当前候选生成下正常投影与 harness 填充一致，未构造专门触发用例（冲突投影会先在多义路径以 `L1_REF_BACKFILL_AMBIGUOUS` 拒绝）。
- 审计记录摘要只证明内容完整性，不是签名/真实性证明；未接受信 Store / 外部引用校验。
- 未修改 `eight_views`、`layered_admission`、`training_admission`、`dataset_export`、`production_policy`、`verification_receipts` 的既有行为，也未将其它角色纳入审计层。

**边界声明：本报告与 `data_factory/role_boundary_audit.py` 的全部输出 `training_eligible=false`，不构成正式导出、训练、Primitive 审批/安装或角色放行授权；所有语言正式状态与正式导出保持关闭。本单未调用真实模型/教师 API，未读取 `.env`、密钥值或 `reports/data_factory/runs/` 内容，未使用 `git add`/`commit`/`push`，冻结 BIR v0.2/BCS v0.1/Primitive v0.2 与 lw/0.1 未改。**
