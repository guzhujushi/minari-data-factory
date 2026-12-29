# P1-04a TypeScript 适配器与逐行绑定（2026-12-29）

## 结论（先行）

- 本单只新增 3 个文件：`data_factory/language_adapters/typescript.py`、`tests/test_p1_typescript_adapter.py`、本报告。**未修改**任何既有代码、测试、配置、`TODO.md`、`python.py`、`lightweight.py` 或历史报告；未执行 `git add`/`commit`/`push`；未读 `.env`/密钥；未调用真实教师 API。
- **TypeScript profile 显式注册与逐行证据绑定**已落地：复用 `profile_registry.Registry`/`Selection` 与 `profile_binding.bind_row`/`validate_row_binding`/`validate_batch`；`bind_typescript_row` 在委托通用绑定前强制检查 `Selection.language == "TypeScript"`，拒绝把 Python Selection 绑进 TS 行（`LANGUAGE_CONFLICT`）。所有行恒为 `training_eligible=false`，正式导出关闭，冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1 未动。
- **TypeScript 类型表永不回落 Python**：类型表必须由所选 build target 的 `types` 映射显式提供；缺表/空表抛 `MISSING_TYPE_TABLE`，未命中 ref 抛 `TYPE_UNMAPPED`，表项出现 `python*` 域或 `builtin`/`fallback` 键抛 `CROSS_LANGUAGE_FALLBACK`，裸 SHA-256 不具语义被 `INVALID_TYPE_TABLE` 拒绝。`validate_typescript_type_table` 返回的条目保留 `match`/`nullable`，`match="dynamic"` 且 `nullable=false` 不会被推断成非空。
- **语义差异按提案专节落地为显式检查/拒绝**：TS1–TS6 与 §4.1 TypeScript 行（`strictNullChecks` 开启、无 JSX、模块模式/别名/运行时入口、DOM/加载器、`any`/类型断言、安全整数、readonly 别名效果、判别联合 `code=0`）均有独立检查函数与稳定错误码；缺失证据在聚合评估中保持 `UNKNOWN`，不猜通过与失败。
- **工具链实测状态**：本机 `node --version` 为 `v20.20.2`（不符提案要求的 Node 22），`tsc` 不存在（`command -v tsc` 无结果）。`probe_typescript_toolchain()` 实测返回 `status="UNKNOWN"`、`degraded=true`，原因逐项记录为 `TOOLCHAIN_VERSION_MISMATCH`（node，20.20.2 vs Node 22.x）与 `TOOLCHAIN_MISSING`（typescript，TypeScript 5.x）。本机**没有执行任何真实 TS 编译或测试**，也没有伪造通过。
- **降级路径**：`select_typescript` 对快照记录的 `toolchain_version` 不符 TS 5.x + Node 22 抛 `TOOLCHAIN_UNSUPPORTED`；`probe_typescript_toolchain` 缺失/版本不符/探测失败返回 `UNKNOWN` 并记录 reasons；`run_typescript_validation` 在 probe 非 `AVAILABLE` 时直接返回整体与 compile/emit/test 全 `UNKNOWN`、`reason="INFRA_FAILURE"`、零命令执行；`check_module_run_evidence` 在缺 Node/工具链时按 TS6 返回 `UNKNOWN`（T），不记业务失败。工具链可用时才真实调用 `tsc --noEmit`、独立输出目录发射与显式测试命令，只有三步退出码全 0 且 probe 为 `AVAILABLE` 才给 `PASS`。
- **验收（定向，不跑全量）**：常模与 `-O` 双模均通过：本单 26 项 + P0-02b 12 项 + P0-02c 15 项，共 53 项，`OK`。未跑全量 460 项、D1/D2 与冻结审计（按本单验收口径）；不以定向结果冒充全量结果。

## 依据与边界

- 提案：`docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §4.1 TypeScript 行（锁定 TS 5.x + Node 22、记录 tsconfig 继承、lib、types、模块解析、包锁；本地 TypeScript Program/TypeChecker、`tsc --noEmit` 后独立目录发射、`node --test`；拒绝 `any`/断言掩盖、未解析路径别名、DOM/加载器、模块模式不明；首批只接 `strictNullChecks` 开启）、§8 TypeScript TS1–TS6、§5.1/§5.2（语言环境不可复用、不能借别的语言 formal 身份）、§3.1/§6.3（Selection 绑定、证据分域、不可伪造 PASS、UNKNOWN）与 §9.1 P1-04。
- 接口范本：`data_factory/language_adapters/python.py`（显式规则读取、`ProfileDescription` 构造/注册、受信快照校验、`Registry.select` 调用）、`data_factory/profile_binding.py`（`BINDING_FIELD`/`BINDING_FIELDS`/`bind_row`/`validate_row_binding`/`validate_batch`）、`data_factory/profile_registry.py`（`ProfileRegistryError`、`Selection.to_dict`）。
- 不可变范围：`behavior_proto/`、`data_factory/lightweight.py`、`data_factory/language_view.py`、`data_factory/eight_views.py`、`data_factory/protocol_assembly.py`、冻结 BIR/BCS/Primitive/lw、`configs/`、`TODO.md` 均未改动。`lightweight.py` 现有 Python 内置回落仍存在，本单按 §6.1“保持不动”不动它，只在 TS 适配器边界禁止回落并留证：`data_factory/lightweight.py:533` 原文 `# The compact builtins below belong only to the frozen Python profile.`。

## 改动清单

1. `data_factory/language_adapters/typescript.py`：新增 TypeScript 适配器（profile 规则/描述/显式注册、受信快照、类型表校验与严格解析、TS 语义检查、工具链探测/验证、逐行绑定包装）。
2. `tests/test_p1_typescript_adapter.py`：新增 26 项离线定向测试（常模与 `-O` 双模通过），不含 02b/02c 既有测试的复制。
3. `reports/data_factory/P1_TS_ADAPTER_20261229.md`：本报告。

## 接口清单（`data_factory/language_adapters/typescript.py`）

| 符号 | 契约 / 证据 |
|---|---|
| `LANGUAGE="TypeScript"`、`LANGUAGE_VERSION="5.8"`、`ADAPTER_ID="TypeScriptAdapter"`、`CAPABILITIES=("types","scope")` | 与提案锁定 TS 5.x 一致；语言版本与 `toolchain_version` 分离，后者只来自构建证据。行 42–45 原文：`LANGUAGE = "TypeScript"` / `LANGUAGE_VERSION = "5.8"` / `ADAPTER_ID = "TypeScriptAdapter"`。 |
| `DEFAULT_RULES` + `DEFAULT_RULES_PATH=None` | 内置版本化规则（`id="typescript-5.8"`、`revision=1`、TS 5.x/Node 22、strictNullChecks/JSX/module/DOM 约束、TS1–TS6 规则摘要）；因本单仅允许新增三文件，未新增第四个规则 JSON；显式 `rules_path`/`rules` 可覆盖，`rules_digest` 为规则原始字节（文件）或 canonical JSON 字节（内置/mapping）的 SHA-256。 |
| `load_typescript_rules(rules_path=None, *, rules=None)` | 严格读取 JSON（UTF-8、重复键/非有限数/非对象拒绝）并校验 `id`/`revision` 后返回规则副本；不执行仓库代码。 |
| `typescript_profile_description(*, rules_path=None, rules=None, language=LANGUAGE, language_version=LANGUAGE_VERSION, capabilities=CAPABILITIES)` | 构造冻结 `ProfileDescription`；`profile_id`/`revision` 取规则 `id`/`revision`，缺失抛 `MISSING_FIELD`，非正整数/布尔 `revision` 抛 `INVALID_REVISION`；无 `or "typescript-5.8"` 式默认回落。 |
| `register_typescript_profile(registry, *, ...)` | 要求显式 `Registry`，构造描述后调用 `registry.register(description)` 并返回；重复注册按 02a 抛 `DUPLICATE_PROFILE`；适配器无全局隐式注册表。 |
| `build_typescript_snapshot(trusted_snapshot)` | 先复用 `profile_registry._no_executable_config(trusted_snapshot, "trusted_snapshot")`，再校验并复制 `repo`/`commit`/`blobs`/`build_targets` 四项；缺项 `MISSING_FIELD`，类型错误 `INVALID_FIELD`，不补默认值、不改输入。 |
| `select_typescript(registry, trusted_snapshot, target_path, build_target=None, requested_language=None)` | 调用 `registry.select(...)`；额外校验选择语言为 TypeScript、所选 build target 的 `types` 非空且合法、记录的工具链标签属于 TS 5.x + Node 22，否则显式拒绝；`.ts` 扩展名不参与决定。 |
| `validate_typescript_type_table(types, *, language=LANGUAGE, profile_id=None)` | 强制显式非空类型表；拒绝非 TS 语言/域、`builtin`/`fallback`/`python_builtin`、裸 SHA-256、非 `exact|dynamic`；保留 `nullable`/`match`，不推断非空。 |
| `resolve_typescript_type(ref, types, *, language=LANGUAGE, profile_id=None)` | 只查显式 TS 表；未命中抛 `TYPE_UNMAPPED`（带 `ref`/`available`），不查 Python 内置表。 |
| `check_toolchain_label(toolchain_version)` | 解析快照记录的工具链标签；无法解析/版本不符返回 `UNKNOWN` 与 reasons；`select_typescript` 据此抛 `TOOLCHAIN_UNSUPPORTED`。 |
| `check_tsconfig_evidence` / `check_presence_nullish_evidence` / `check_safe_integer_evidence` / `check_readonly_alias_evidence` / `check_discriminated_union_evidence` / `check_no_any_or_assertion_masking` / `check_module_run_evidence` | TS1–TS6 与 §4.1 的显式检查器，违规抛稳定错误码；缺失字段显式拒绝；`check_module_run_evidence` 在缺 Node/工具链时返回 `UNKNOWN`（T），不记业务 FAIL。 |
| `evaluate_typescript_semantics(evidence, toolchain=None)` | 聚合上述 7 个维度：任一 `FAIL` → `FAIL`，全部 `PASS` → `PASS`，否则 `UNKNOWN`（缺失证据不猜）；返回 `training_eligible=false`、`formal_export=false`。 |
| `probe_typescript_toolchain(*, node_path=None, tsc_path=None, runner=None, timeout=10)` | 探测本机 `node --version` / `tsc --version`（无 shell，无网络）；仅 Node 22.x + TS 5.x 返回 `AVAILABLE`，否则 `UNKNOWN`、`degraded=true` 并记录 reasons；永不返回 PASS。 |
| `run_typescript_validation(*, project_root, tsconfig_path, test_command, out_dir, runner=None, probe=None, timeout=120)` | 工具链不可用直接降级 `UNKNOWN`（compile/emit/test 均 UNKNOWN，零命令执行）；可用时按序真实调用 `tsc --noEmit -p <tsconfig>`、`tsc -p <tsconfig> --outDir <out_dir>`、显式 `test_command`；退出码非 0 为 FAIL，超时/OS/缺失为 UNKNOWN，仅三步全 0 且 `probe=AVAILABLE` 才 `PASS`。 |
| `bind_typescript_row` / `validate_typescript_row_binding` / `validate_typescript_batch` | 先强制 TypeScript Selection（非 Selection 抛 `INVALID_SELECTION`，非 TypeScript 抛 `LANGUAGE_CONFLICT`），再委托 `profile_binding` 的 `bind_row`/`validate_row_binding`/`validate_batch`；批量校验必须显式给 Selections。 |

## TypeScript 类型表与「永不回落 Python」

- **缺表显式失败**：`select_typescript` 在 `registry.select` 后取 `snapshot["build_targets"][selection.build_target]`，调用 `validate_typescript_type_table(row.get("types"), ...)`；`types` 缺失或 `{}` 时 `validate_typescript_type_table` 抛 `MISSING_TYPE_TABLE`（details 含 `location="build_target.types"`、`missing=["types"]`）。行 372–393 原文：`row = snapshot["build_targets"][selection.build_target]` / `validate_typescript_type_table(row.get("types"), language=selection.language, profile_id=selection.profile_id)`。
- **未命中显式失败**：`resolve_typescript_type` 行 340–350 原文：`if ref not in table: _reject("TYPE_UNMAPPED", "type ref not present in explicit typescript table; no Python fallback", ref=ref, available=sorted(table), profile_id=profile_id)`。测试用 `int`/`ty_int`/`Missing` 三个 ref 断言 `TYPE_UNMAPPED`，证明不回落 `lightweight.py` 的 `ty_int`/Python 内置表。
- **禁止 Python 域与内置回落**：`validate_typescript_type_table` 行 302–315 原文：`_reject("CROSS_LANGUAGE_FALLBACK", "type entry must not declare Python/builtin fallback", ref=ref)`、`if lowered.startswith("python") or ":python" in lowered: _reject("CROSS_LANGUAGE_FALLBACK", "typescript type entry must not use a Python domain", ref=ref, domain=domain)`、`if not lowered.startswith("typescript"): _reject("INVALID_TYPE_TABLE", "type domain must be typescript-scoped", ...)`。另外 `language != "TypeScript"` 直接抛 `CROSS_LANGUAGE_FALLBACK`。
- **裸 hash 不具语义**：`validate_typescript_type_table` 对 `description`/`value` 为 64 位十六进制（`_BARE_HASH`）的条目抛 `INVALID_TYPE_TABLE`；非 mapping 条目（如 `{"Num": "aaaa..."}`）同样拒绝。原文：`if (isinstance(entry.get(bare_field), str) and _BARE_HASH.fullmatch(entry[bare_field])): _reject("INVALID_TYPE_TABLE", "bare hash does not carry type semantics", ...)`。
- **不猜非空**：条目规范化返回 `{"ref", "domain", "match", "nullable", "nullable_present", "traits", "non_null_inferred": False}`（行 328–336）；测试 `test_dynamic_nullable_false_not_inferred_non_null` 断言 `match="dynamic"`、`nullable=False` 时 `non_null_inferred is False`，不把 `nullable=false` 与 `match=dynamic` 推出非空。
- **类型表必须显式、与 build target 绑定**：`select_typescript` 拒绝非 TypeScript 语言（`PROFILE_MISMATCH`）与超范围工具链（`TOOLCHAIN_UNSUPPORTED`），不提供任何默认类型表；`DEFAULT_RULES` 只含规则与约束，不含 `types`。

## 语义差异的显式检查与拒绝（提案 §2.2、§4.1、§8 TS1–TS6）

| 提案项 | 检查函数（`typescript.py`） | 显式拒绝码 / 缺失证据行为 | 测试 |
|---|---|---|---|
| TS1 四态属性 / TS2 空值默认 | `check_presence_nullish_evidence`（行 485） | 四态不全 → `MISSING_FIELD`；标签合并/重复、`==`/`truthiness` → `TS_NULLISH_COLLAPSE`；`||`/truthiness 默认 → `TS_ZERO_COLLAPSED`；非 `??` → `TS_DEFAULT_RULE_VIOLATION`；0 未保留或 null/undefined 非 9 → `TS_DEFAULT_RULE_VIOLATION` | `test_presence_four_states_and_nullish_default` |
| TS3 安全整数 | `check_safe_integer_evidence`（行 553） | 仅 `Number.isFinite` 无安全整数守卫 → `TS_SAFE_INTEGER_UNCHECKED`；边界/溢出输入不符 → `TS_SAFE_INTEGER_UNCHECKED`；`MAX_SAFE_INTEGER+1` 被接受 → `TS_SAFE_INTEGER_OVERFLOW_ACCEPTED`；隐式换 `bigint` → `TS_BIGINT_RETURN_SWAP`；其他策略 → `TS_NUMERIC_POLICY_UNSUPPORTED` | `test_safe_integer_policy` |
| TS4 readonly 与别名 | `check_readonly_alias_evidence`（行 612） | 原地 sort → `TS_INPLACE_MUTATION`；缺效果测试 → `TS_READONLY_EFFECT_MISSING`/`MISSING_FIELD`；原数组或第二别名被改、结果非新对象/未排序 → `TS_ALIAS_MUTATED`；类型断言掩盖 → `TS_ASSERTION_MASK` | `test_readonly_alias_effect` |
| TS5 判别联合 | `check_discriminated_union_evidence`（行 658） | 用 `code`/truthiness 分支 → `TS_TRUTHINESS_BRANCH`；`ok=false, code=0` 选出 success → `TS_TRUTHINESS_BRANCH`；缺 `ok=false, code=0` 用例 → `TS_BRANCH_COVERAGE_MISSING` | `test_discriminated_union_zero_code` |
| TS6 模块与实跑 | `check_module_run_evidence`（行 739） | 模块模式未知 → `TS_MODULE_UNKNOWN`；别名未解析 → `UNRESOLVED_PATH_ALIAS`；配置目标与运行入口不一致 → `TS_MODULE_TARGET_MISMATCH`；缺 Node/工具链 → `UNKNOWN` + `INFRA_FAILURE`（T，不是业务 FAIL） | `test_module_run_resolution_and_node_missing` |
| §4.1 tsconfig / DOM / 加载器 | `check_tsconfig_evidence`（行 395） | `strictNullChecks != true` 或 JSX 开启 → `TS_CONFIG_UNSUPPORTED`；缺 `exactOptionalPropertyTypes`/`noUncheckedIndexedAccess` → `MISSING_FIELD`；模块模式不明 → `TS_MODULE_UNKNOWN`；DOM → `TS_DOM_RUNTIME_DEPENDENCY`；运行时加载器 → `TS_LOADER_DEPENDENCY`；未解析别名 → `UNRESOLVED_PATH_ALIAS` | `test_tsconfig_checks` |
| §4.1 `any` / 断言掩盖 | `check_no_any_or_assertion_masking`（行 711） | `any` 掩盖关键事实 → `TS_ANY_BYPASS`；断言 `masks_key_fact=true` → `TS_ASSERTION_MASK` | `test_any_and_assertion_masking` |
| 聚合与不猜 | `evaluate_typescript_semantics`（行 804） | 缺任一维度 → 该维度 `UNKNOWN` + `EVIDENCE_MISSING`；任一 FAIL → 总 `FAIL`；全 PASS → `PASS`；否则 `UNKNOWN`；返回 `training_eligible=false`、`formal_export=false` | `test_evaluate_semantics_never_guesses` |

## 逐行证据绑定（复用 `profile_binding.py`，不修改它）

- `profile_binding.py` 恒置 `training_eligible=False` 原文（行 158）：`bound["training_eligible"] = False`；`validate_row_binding` 要求该值 `is False`（行 103）：`if row.get("training_eligible") is not False:`。
- `typescript.py::bind_typescript_row`（行 1045）先调 `_require_typescript_selection`，再 `return bind_row(row, selection)`；`_require_typescript_selection`（行 1034）原文：`if selection.language != LANGUAGE: _reject("LANGUAGE_CONFLICT", "TypeScript binding requires a TypeScript selection", expected=LANGUAGE, actual=selection.language, profile_id=selection.profile_id, evidence_refs=list(selection.evidence_refs))`。
- 测试 `test_python_selection_cannot_bind_typescript_row` 使用真实 `data_factory/language_adapters/python.py` 的 `select_python` 生成 Python Selection，再传入 `bind_typescript_row` 与 `validate_typescript_row_binding`，断言均为 `LANGUAGE_CONFLICT`；证明不会把 Python 绑定当作 TypeScript 证据。
- 逐行绑定字段仍为 `data_factory/profile_binding.py:18` 的 `BINDING_FIELDS = ("selection_digest", "profile_ref", "profile_id", "revision", "rules_digest", "build_digest", "scope_ref", "build_ref")`，全部由 `Selection` 属性派生；已有 `profile_binding` 不静默覆盖的规则由 `bind_row` 原样执行（测试 `test_tampered_binding_batch_mismatch_and_missing_selection` 验证篡改抛 `BINDING_MISMATCH`、混合 build 抛 `BATCH_MISMATCH`）。
- `Selection.to_dict()` 恒带 `training_eligible=False`：`data_factory/profile_registry.py:100` 原文 `result["training_eligible"] = False`；本单测试 `test_bind_and_validate_row` 与 `test_explicit_registration_and_extension_never_decides` 断言该字段为 `False`。

## 工具链实测状态与降级路径

### 实测状态（2026-12-29，本机仓库环境）

- 命令 `node --version` 输出 `v20.20.2`；`command -v node` 为 `/home/guzhujushi/.nvm/versions/node/v20.20.2/bin/node`。
- 命令 `command -v tsc` 无输出（`tsc` 未安装；`tsc --version` 在 PATH 中不可用）。
- 调用 `data_factory.language_adapters.typescript.probe_typescript_toolchain()` 的实测结果（原样）：
  `{"degraded": true, "reasons": [{"actual": "20.20.2", "expected": "Node 22.x", "reason": "TOOLCHAIN_VERSION_MISMATCH", "tool": "node"}, {"expected": "TypeScript 5.x", "reason": "TOOLCHAIN_MISSING", "tool": "typescript"}], "status": "UNKNOWN", "toolchain_version": null, "tools": {"node": {"binary": "/home/guzhujushi/.nvm/versions/node/v20.20.2/bin/node", "expected": "Node 22.x", "reason": "TOOLCHAIN_VERSION_MISMATCH", "status": "UNKNOWN", "version": "20.20.2"}, "typescript": {"binary": null, "expected": "TypeScript 5.x", "reason": "TOOLCHAIN_MISSING", "status": "UNKNOWN"}}, "training_eligible": false}`
- 结论：本机工具链不满足提案 §4.1 TypeScript 行（TS 5.x + Node 22），因此**真实 `tsc`/`node --test` 编译测试未运行、未宣称通过**。`test_real_host_probe_never_fabricates_pass` 在本机实测该路径：`probe_typescript_toolchain()` 返回 `UNKNOWN`（不返回 PASS），并以该实测 probe 调用 `run_typescript_validation`，断言整体 `UNKNOWN` 且 `commands == []`。

### 降级路径（按进入顺序）

1. **快照证据标签选择阶段**：`select_typescript` 调 `check_toolchain_label(selection.toolchain_version)`（行 352/380）；标签解析不出 TS 5.x + Node 22（如 `TypeScript 4.9.5 / Node 22.14.0`、`TypeScript 5.8.3 / Node 20.20.2`、`tsc unknown`）时抛 `TOOLCHAIN_UNSUPPORTED`，details 带 `toolchain_version` 与 `reasons`。测试 `test_toolchain_label_mismatch_rejected_at_selection` 覆盖。
2. **主机探测阶段**：`probe_typescript_toolchain`（行 870）对 `shutil.which("node")`/`shutil.which("tsc")` 缺失记 `TOOLCHAIN_MISSING`；版本探测非 0 记 `TOOLCHAIN_PROBE_FAILED`；版本号解析失败记 `TOOLCHAIN_VERSION_UNPARSEABLE`；主版本不符记 `TOOLCHAIN_VERSION_MISMATCH`；任何一项非 `OK`，整体 `status="UNKNOWN"`、`degraded=true`、`toolchain_version=null`，并保留逐工具 `reasons`（含 `expected`/`actual`）。永不返回 PASS。
3. **验证阶段**：`run_typescript_validation`（行 928）在 `probe.get("status") != "AVAILABLE"` 时直接返回 `status="UNKNOWN"`、`reason="INFRA_FAILURE"`、`compile/emit/test` 均 `{"status":"UNKNOWN","reason":"TOOLCHAIN_UNAVAILABLE"}`、`commands=[]`，且不调用任何编译/测试子进程（测试 `test_validation_degrades_unknown_without_running_when_probe_unavailable` 断言 `runner` 零调用、`training_eligible=false`、`formal_export=false`）。
4. **模块/实跑检查**：`check_module_run_evidence`（行 739）在传入的 `toolchain.status != "AVAILABLE"` 或 `evidence["node_missing"] is True` 时返回 `{"status":"UNKNOWN","reason":"INFRA_FAILURE",...}`，按提案 TS6 把“仅缺 Node”归为 T，不记业务失败；测试 `test_module_run_resolution_and_node_missing` 覆盖。
5. **编译/发射/测试步骤**：仅当 probe 为 `AVAILABLE` 才执行 `[tsc, "--noEmit", "-p", tsconfig]`、`[tsc, "-p", tsconfig, "--outDir", out_dir]`、显式 `test_command`（不经 shell，不联网，不使用 `shell=True`）。编译/发射非 0 时后续步骤 `NOT_RUN` 且总状态 `FAIL`；测试非 0 为 `FAIL`；超时或 OSError 为 `UNKNOWN`（`_step_result` 行 919）；三步全 0 且 probe 为 `AVAILABLE` 才 `PASS`（行 1025–1031）。返回体注明 `evidence_limit="exit status only; case selection needs the trusted driver"`，不把仓库进程自报 PASS 当独立业务通过。
6. **有工具链时的真实调用**：`probe_typescript_toolchain` 使用 `subprocess.run(..., capture_output=True, text=True, timeout=..., check=False, shell=False)`（`_run_process` 行 834）；`run_typescript_validation` 仅在 `AVAILABLE` 下执行真实 `node`/`tsc` 子进程。若未来环境提供 Node 22 + tsc 5.x（或显式传入可用二进制路径），该路径直接可用；本机未安装 `tsc` 且 Node 为 20，故未执行真实编译。测试 `test_validation_real_commands_drive_pass_or_fail` 仅用注入 runner 验证退出码分支（全 0 / 编译失败 / 发射失败 / 测试失败 / 超时），**不构成真实工具链通过，也不作为生产证据**。

## 验收数据（定向，不跑全量）

执行环境：仓库根目录，`.venv-df/bin/python`；按本单口径只跑本单 + 02b/02c 回归。

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -m unittest tests.test_p1_typescript_adapter` | `Ran 26 tests ... OK`（rc=0） |
| `.venv-df/bin/python -O -m unittest tests.test_p1_typescript_adapter` | `Ran 26 tests ... OK`（rc=0） |
| `.venv-df/bin/python -m unittest tests.test_p0_02b_python_adapter_binding` | `Ran 12 tests ... OK`（rc=0） |
| `.venv-df/bin/python -m unittest tests.test_p0_02c_four_rejections` | `Ran 15 tests ... OK`（rc=0） |
| `.venv-df/bin/python -m unittest tests.test_p1_typescript_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections` | `Ran 53 tests ... OK`（rc=0，常模） |
| `.venv-df/bin/python -O -m unittest tests.test_p1_typescript_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections` | `Ran 53 tests ... OK`（rc=0，`-O` 模） |

说明：按本单验收口径**未跑全量 460 项、D1/D2 与冻结审计**；本报告不把定向 53 项写作全量通过。冻结文件未改动，`training_eligible` 在 `Selection.to_dict()`、绑定行、语义结果与工具链结果中均为 `false`；正式导出保持关闭（`formal_export=false` 仅作显式标记，未启用任何导出入口）。

## 测试改动清单

- 新增 `tests/test_p1_typescript_adapter.py`（26 项，5 个测试类）：`TypeScriptProfileRegistrationTests`（规则/描述/显式注册/无默认回落）、`TypeScriptSelectionAndTableTests`（快照守卫、扩展名不决定、工具链标签、类型表缺表/未命中/Python 域/裸 hash/动态非空不推断）、`TypeScriptSemanticCheckTests`（TS1–TS6 + tsconfig + any/断言 + 聚合不猜）、`TypeScriptToolchainTests`（注入 runner 的探测/降级/编译/发射/测试/超时分支 + 本机真实 probe 不伪造 PASS）、`TypeScriptBindingTests`（逐行绑定、Python Selection 不可绑定、篡改/混批拒绝、隔离子进程阻断 `behavior_proto` 导入）。
- **未修改、未跳过、未放宽**任何既有测试或断言；未改 02b/02c 测试文件；未改 `configs/`、`TODO.md`。
- 新增测试仅在本地临时目录写临时规则/tsconfig/out_dir，不写仓库运行目录，不读 `.env`/密钥，不访问网络，不调用教师 API。

## 对 BIR / BCS 机制的改动

- **无**。冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1 未改；`data_factory/lightweight.py`、`language_view.py`、`eight_views.py`、`protocol_assembly.py`、`behavior_proto/` 未改；`profile_binding` 旁表仍位于冻结 wire 之外。`data_factory/profile_binding.py` 的 8 字段绑定与 `training_eligible=false` 语义直接复用，没有新增或改名 wire 字段。
- 本单没有启用任何正式导出入口；所有输出记录 `training_eligible=false`，仅作工厂内部离线定向备料。

## 未覆盖项与如实说明

- 本机无 `tsc` 且 Node 为 v20.20.2（非 22.x），因此**未在本机做真实 TypeScript 编译或执行**；`run_typescript_validation` 的真实可用路径仅通过代码审查与注入 runner 的分支测试验证，不能当作真实编译/测试通过证据。待部署 Node 22 + TypeScript 5.x 后再做真实编译复验。
- TS 语义检查针对显式结构化证据（tsconfig 解析结果、类型表、效果测试、分支用例、类型断言记录等），不是 TypeScript 源码解析器；没有引入 Tree-sitter/TS Compiler API，也不对仓库源码做静态推断。缺证据时返回 `UNKNOWN`/拒绝，不猜。
- 未改 `lightweight.py` 的旧 Python 内置类型回落；本单只在 TypeScript 适配器边界禁止它。旧默认路径的冲突仍按提案 §6.1 留待后续接入项，不在本单擅改。
- 未读 `.env`/密钥，未调用真实教师 API，未跑全量双模，未执行 `git add`/`commit`/`push`。

---

## 更正记录（2026-12-29，P1-04b 真实工具链切换）

> 本节追加于 P1-04b。上文 P1-04a 阶段“本机 Node 为 v20.20.2、无 `tsc`、未执行真实编译”的记录是当时环境快照，保留不改；当前工具链与实测结果以本节为准。

### 结论（先行）

- 本单只修改允许的三个文件：`data_factory/language_adapters/typescript.py`、`tests/test_p1_typescript_adapter.py`、本报告。未改任何其他既有代码/测试/配置/`TODO.md`；未读 `.env`/密钥；未调用真实教师 API；未执行 `git add`/`commit`/`push`；`training_eligible=false`、正式导出关闭、冻结 BIR/BCS/Primitive/lw 未动。
- **探测已切换为真实工具链配对**：`probe_typescript_toolchain()` 不再只取单个 `shutil.which("node")` / `shutil.which("tsc")` 结果，而是按「显式路径 → `NVM_BIN` → 全部 `PATH` 目录 → `NVM_DIR`/`~/.nvm/versions/node/*`」顺序收集候选，逐个执行 `--version` 并校验 Node 22.x + TypeScript 5.x；选中 Node 22 后优先在它的同目录查找 `tsc`，并在探测 `tsc --version` 时把该 Node 目录前置到子进程 `PATH`。找不到或不匹配时仍显式 `UNKNOWN`，逐工具记录 `TOOLCHAIN_MISSING` / `TOOLCHAIN_VERSION_MISMATCH` 等原因，永不返回 `PASS`。
- **真实编译/类型检查/测试路径已实际跑通**：`run_typescript_validation` 使用 probe 返回的 `tsc` 与 `node`，通过 `_node_env(node_bin)` 把选中 Node 的 bin 目录前置到子进程 `PATH`（原文：`env["PATH"] = node_dir + (os.pathsep + current if current else "")`），随后依次执行 `tsc --noEmit -p <tsconfig>`、`tsc -p <tsconfig> --outDir <out_dir>`、显式测试命令（本单真实测试为 `node --test test/math.test.js`）。`tsc` 的 `#!/usr/bin/env node` shebang 与 `node --test` 都由同一个 Node 22 执行，避免非交互 shell 的旧 Node 抢先命中。仍只有 probe 为 `AVAILABLE` 且三步退出码全 0 才 `PASS`；probe 非 `AVAILABLE` 时保持显式降级 `UNKNOWN` 且零命令执行。
- **本机工具链版本（实测）**：`~/.nvm/versions/node/v22.24.0/bin/node --version` 为 `v22.24.0`；同一目录 `tsc --version` 为 `Version 5.9.3`；`probe_typescript_toolchain()` 实测返回 `status="AVAILABLE"`、`degraded=false`、`toolchain_version="TypeScript 5.9.3 / Node 22.24.0"`。在非交互环境人为移除 `NVM_BIN`/`NVM_DIR` 且把 `PATH` 收窄为 `/usr/bin:/bin` 后，探测仍经 `~/.nvm/versions/node/v22.24.0/bin` 定位成功（`source="nvm_versions"`）；若上述位置均无匹配工具链，则返回 `UNKNOWN` 并在 `reasons` 中逐项记录缺失。
- **真实实测结果**：本单新增/改写的真实工具链测试在常模与 `-O` 下均实际执行且为 `ok`（非 skip）：真实 `tsc --noEmit` 类型检查（PASS）、真实 `tsc` 发射到独立目录（PASS，生成 `dist/math.js`）、真实 `node --test`（PASS，`# fail 0`，测试内断言 `process.versions.node` 匹配 `^22\.`）；真实类型错误（`const bad: number = "not a number"`）由 `tsc` 报出 `error TS2322`，`compile=FAIL`、`emit=NOT_RUN`、`test=NOT_RUN`、命令数 1。
- **降级路径保留注入/模拟覆盖**：缺失工具链、Node 版本不符、TypeScript 主版本不符、探测退出非 0、probe 非 `AVAILABLE` 零命令、编译/发射/测试失败与超时分支均由注入 `runner`/`probe`、临时 fake 可执行文件或 `mock.patch.dict` 环境覆盖；没有用 mock 冒充真实工具链通过。

### 生产代码改动（`data_factory/language_adapters/typescript.py`）

- 新增 `_node_env`、`_nvm_bin_dirs`、`_discovery_bin_dirs`、`_bin_dir_hint`、`_tool_candidates`、`_probe_tool_candidates` 辅助函数；`probe_typescript_toolchain` 在显式参数、`PATH` 各目录、`NVM_BIN`、`NVM_DIR` 默认 `~/.nvm` 中查找，并按 `NODE_MAJOR` / `TS_MAJOR` 选配对。关键原文：`key = os.path.normcase(os.path.normpath(found))`、`source` 记录 `"NVM_BIN"` / `"PATH"` / `"nvm_versions"` / `"explicit"` / `"sibling"`、成功条目含 `attempts`，失败条目含 `attempts` 或 `candidates` 列表及逐候选原因。
- `_run_process` 增加可选 `env=None` 并传入 `subprocess.run(..., env=env)`；`run_typescript_validation` 增加 `node_bin` 必须存在检查，任何 probe `AVAILABLE` 但缺 Node/tsc 的伪造/不完整输入仍返回 `UNKNOWN`、`TOOLCHAIN_UNAVAILABLE`，不执行命令。
- `probe_typescript_toolchain` 返回结构兼容旧字段（`status`/`degraded`/`tools`/`reasons`/`toolchain_version`/`training_eligible`），工具条目新增 `source`，失败时保留 `expected`、`actual`、`candidates` 以便显式记录；`training_eligible` 恒为 `False`。

### 测试改动清单（`tests/test_p1_typescript_adapter.py`）

- 测试总数从 26 增至 30；本单新增/改写的真实工具链项**没有 `skip`/`skipUnless`**，本机实测均执行并通过。
- **改写** `test_real_host_probe_never_fabricates_pass` → `test_real_host_probe_and_validation_actual_toolchain`：原测试在 probe `UNKNOWN` 时允许仅断言降级，现按 P1-04b 要求改为无条件实测真实 probe 为 `AVAILABLE`、版本匹配 `22.x`/`5.x`、用真实 `toolchain_version` 走 `select_typescript`，并在临时 TS 工程真实执行 `tsc --noEmit`、`tsc --outDir`、`node --test`，断言整体/三步均 `PASS`、生成 `dist/math.js`、Node 测试输出 `# fail 0` 且 JS 内断言 Node 22。理由：本机已装 Node 22 + tsc 5.9，真实工具链项不得再用条件分支掩盖未实测。
- **新增** `test_real_host_type_error_fails_typecheck`：真实类型错误必须 `compile=FAIL`、`emit/test=NOT_RUN`、仅执行 1 条命令，断言 `error TS2322`，证明没有伪造通过。
- **新增** `test_probe_scans_path_dirs_for_compatible_pair`：在 `PATH` 中先放 v20 假 node、再放 v22+tsc 假工具，断言扫描继续到匹配候选（`attempts=2`）并返回 `AVAILABLE`；提供跨 PATH 目录定位的确定性覆盖。
- **新增** `test_probe_finds_nvm_install_when_path_has_no_node`：`PATH` 无 node、`NVM_BIN` 为空时，从 `HOME/.nvm/versions/node/v22.24.0/bin` 找到 Node 22 + tsc 5.9.3，断言 `source="nvm_versions"`；覆盖非交互 shell 读不到 nvm PATH 的场景。
- **新增** `test_probe_records_missing_toolchain_explicitly`：清空 `PATH`/`HOME`/nvm 变量后断言 probe `UNKNOWN`、`degraded=true`、两工具均 `TOOLCHAIN_MISSING`、`reasons` 明确记录 `node` 与 `typescript`。
- **增强** `test_probe_missing_and_mismatched_degrade_to_unknown`：补充 `tsc` 主版本不符（4.9.5 vs TS 5.x）与显式缺失 `/no/such/tsc` 的记录断言；原有 Node 20 不符、探测退出非 0 用例保留。
- **保留**注入 `runner`/`probe` 的其余工具链分支测试（可用注入、probe 不可用零命令、编译/发射/测试失败与超时），未跳过、未放宽任何断言；02b/02c 测试文件未改。

### 实测记录（工具链与真实执行）

- 本机有效工具链：`node v22.24.0`（`~/.nvm/versions/node/v22.24.0/bin/node`）、`tsc Version 5.9.3`（同目录 `tsc`）。当前非交互 shell 的 `PATH` 首个 `node` 仍是 `v20.20.2`，因此 `shutil.which("node")` 单点查找会误判；新 probe 通过 `NVM_BIN` / 全 `PATH` 目录 / nvm 版本目录扫描并按版本过滤后选中 Node 22。
- `probe_typescript_toolchain()` 实测返回（节选）：`status="AVAILABLE"`、`degraded=false`、`toolchain_version="TypeScript 5.9.3 / Node 22.24.0"`、`tools.node={"binary": ".../v22.24.0/bin/node", "status": "OK", "version": "22.24.0", "source": "NVM_BIN"}`、`tools.typescript={"binary": ".../v22.24.0/bin/tsc", "status": "OK", "version": "5.9.3", "source": "sibling"}`、`training_eligible=false`。
- 去 PATH 复测：`env -u NVM_BIN -u NVM_DIR -u NVM_INC PATH=/usr/bin:/bin .venv-df/bin/python -c '...probe_typescript_toolchain()...'` 返回 `status="AVAILABLE"`、`toolchain_version="TypeScript 5.9.3 / Node 22.24.0"`、`tools.node.source="nvm_versions"`；同一环境下不显式传 probe 调用 `run_typescript_validation(..., probe=None)`，仍返回整体/compile/emit/test 均 `PASS`、`commands` 长度 3。说明 `~/.nvm/versions/node/v22.24.0/bin` 在非交互 shell 读不到 PATH 时仍能稳健定位并真实执行。
- 真实 TS 工程（临时目录，不使用网络）：`tsconfig.json` 开启 `strict`、`exactOptionalPropertyTypes`、`noUncheckedIndexedAccess`、`module/moduleResolution=NodeNext`、`lib=["ES2022"]`；`src/math.ts` 为无 JSX 纯函数；`test/math.test.js` 用 `node:test` 导入发射后的 `dist/math.js` 并断言 Node 主版本 22。`run_typescript_validation` 返回 `PASS`、`compile=PASS`、`emit=PASS`、`test=PASS`、`commands` 长度 3，`dist/math.js` 实际生成；类型错误版本由真实 `tsc` 报 `error TS2322`，返回 `FAIL` 且后续步骤 `NOT_RUN`。

### 验收数据（定向，不跑全量）

执行环境：仓库根目录，`.venv-df/bin/python`；按本单口径只跑本单 + 02b/02c 回归，**未跑全量 460 项、未跑 D1/D2、未跑冻结审计**；不把定向结果写成全量通过。

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -m unittest tests.test_p1_typescript_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections` | `Ran 57 tests in 1.351s`，`OK`（本单 30 + 02b 12 + 02c 15；真实工具链测试实际执行，无 skip） |
| `.venv-df/bin/python -O -m unittest tests.test_p1_typescript_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections` | `Ran 57 tests in 1.686s`，`OK`（含真实工具链实测，无 skip） |

### 对 BIR / BCS 机制的改动

- **无**。冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1 未改；未向冻结 wire 增加字段；未改 `behavior_proto/`、`lightweight.py`、`language_view.py`、`eight_views.py`、`protocol_assembly.py`、`scorer.py`、Validator、coverage 口径、认证或正式数据准入标准。`training_eligible=false` 与 `formal_export=false` 保持不变，正式导出仍关闭。

### 边界与未覆盖项

- 本单只改三文件；未改 `TODO.md`、`configs/`、`python.py`、Go/Java/Rust 适配器、02b/02c 测试或历史报告前文（仅在本报告末尾追加更正记录）。
- 未读 `.env`/密钥，未调用真实教师/模型 API，无网络调用；未执行 `git add`/`commit`/`push`。
- `tsc`/`node` 路径来自显式参数、`PATH`、`NVM_BIN`、`NVM_DIR`/`~/.nvm` 与同目录提示，不硬编码具体版本路径；若主机没有 Node 22 + TS 5.x，probe 显式返回 `UNKNOWN` 及逐工具原因，真实编译测试会在无工具链主机上失败（本机已实测非 skip；这是为避免把未实测误报为通过）。
