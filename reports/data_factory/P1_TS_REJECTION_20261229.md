# P1-04c TypeScript 拒绝测试（2026-12-29）

## 结论（先行）

- 本单写入范围仅 3 个文件：新增 `tests/test_p1_typescript_rejection.py`、新增本报告、对 `data_factory/language_adapters/typescript.py` 做最小缺陷修复。未修改其他既有代码/测试/`TODO.md`/配置；未执行 `git add`/`commit`/`push`；未读 `.env`/密钥；未调用真实教师 API；`training_eligible=false`、`formal_export` 保持关闭，冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1 未动。
- 新增 **26 项**拒绝/负例测试（含表驱动子用例），系统覆盖：真实语法/类型错误、运行时测试失败、版本不符、工具链缺失模拟、非法输入（空/超大/深层/编码异常/NUL）、跨语言不回落，以及语义差异清单 TS1–TS6 与提案 §4.1 的全部拒绝项。每条负例均要求稳定错误码、`FAIL` 或 `UNKNOWN`，没有伪造 `PASS`。
- 发现并仅在本适配器内最小修复 6 类真实缺口：规则/profile 的语言与版本不一致未拒绝；规则文件/映射无大小限制且深层嵌套会 `RecursionError`；非法 UTF-8 工具输出会崩溃而不是 `UNKNOWN`；伪造/不一致 `probe` 可被当作 `AVAILABLE` 产生假 `PASS`；非法 UTF-8 TS 源码会被真实 `tsc` 当作替换字符而返回 `PASS`；路径/命令 NUL、布尔字段与路径别名键类型混淆未显式拒绝。修复均附原文引用于下。
- 验收（按本单口径，只跑本单 + 该语适配器，不跑全量）：常模与 `-O` 均为 **56 项全部 `OK`**（本单 26 + 适配器既有 30；无 skip，无放宽断言）。真实工具链探测实测：`probe_typescript_toolchain()` 返回 `status="AVAILABLE"`、`toolchain_version="TypeScript 5.9.3 / Node 22.24.0"`、`training_eligible=false`。

## 依据与边界

- 提案：`docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §4.1 TypeScript 行（TS 5.x + Node 22、无 JSX `.ts`、strictNullChecks、拒绝 `any`/断言掩盖、未解析路径别名、DOM/加载器、模块模式不明）与 §8 TypeScript TS1–TS6；并沿用 `reports/data_factory/P1_TS_ADAPTER_20261229.md` 的真实工具链修正与错误码约定。
- 不改变既有业务/准入标准：拒绝测试只验证适配器边界，不把任何结果标为正式训练来源；`training_eligible=false`、`formal_export=false` 为测试断言。

## 改动清单

1. `data_factory/language_adapters/typescript.py`：最小修复规则/profile 身份与版本校验、规则与项目输入大小/UTF-8 预检、子进程输出编码容错、probe 内部一致性校验、NUL/类型混淆拒绝；不改变既有错误码主路径与 BIR/BCS wire。
2. `tests/test_p1_typescript_rejection.py`：新增 26 项离线定向拒绝测试（4 个测试类 + 共享基类），不读写 `.env`/密钥/网络/教师 API/`reports/data_factory/runs/`。
3. `reports/data_factory/P1_TS_REJECTION_20261229.md`：本报告。

## 适配器缺陷与最小修复（文件 + 符号 + 原文引用）

### 1) profile/rules 语言与版本不一致未拒绝

- 文件/符号：`data_factory/language_adapters/typescript.py::typescript_profile_description`。
- 原文：`if language != LANGUAGE: _reject("LANGUAGE_CONFLICT", "typescript profile description must be TypeScript", requested_language=language, registered=LANGUAGE)`；以及 `if language_version != LANGUAGE_VERSION: _reject("PROFILE_MISMATCH", "typescript profile requires the locked language version", field="profile.language_version", expected=LANGUAGE_VERSION, actual=language_version)`。
- 文件/符号：`typescript.py::_rules_identity`，原文（节选）：`if "language" in data and data["language"] != language: _reject("PROFILE_MISMATCH", "typescript rules language differs from profile", ...)` 与 `if "language_version" in data and data["language_version"] != language_version: _reject("PROFILE_MISMATCH", ...)`。
- 证据：修复前 `typescript_profile_description(language="Python")` 可返回 `language="Python"`，`language_version="4.9"` 可返回 ts 4.9，rules 内的 `language`/`language_version` 被静默忽略；修复后分别拒绝 `LANGUAGE_CONFLICT`/`PROFILE_MISMATCH`。对应测试 `test_wrong_language_and_version_profile_rules_rejected`。

### 2) 规则文件/映射超大与深层嵌套

- 文件/符号：`typescript.py::DEFAULT_MAX_RULES_BYTES`、`_read_rules_file`、`_rules_and_digest`。
- 原文：`DEFAULT_MAX_RULES_BYTES = 1024 * 1024`；`if size > max_bytes: _reject("INVALID_FIELD", "typescript rules file exceeds size limit", field="typescript_rules", reason="INPUT_TOO_LARGE", max_bytes=max_bytes, actual_bytes=size)`；`except (TypeError, ValueError, RecursionError): _reject("INVALID_FIELD", "typescript rules are not canonically serializable", field="typescript_rules")`；`except RecursionError: _reject("INVALID_FIELD", "typescript rules are too deeply nested", field="typescript_rules")`。
- 证据：修复前 2 MiB 合法 JSON 规则文件被接受，2000 层规则映射抛 `RecursionError`；修复后分别抛 `INVALID_FIELD`（`INPUT_TOO_LARGE`）或深层拒绝。对应测试 `test_oversized_rules_file_mapping_and_deep_nesting_rejected`。

### 3) 项目 TS 源码/tsconfig 超大与非法 UTF-8

- 文件/符号：`typescript.py::DEFAULT_MAX_SOURCE_BYTES`、`_project_input_problem`、`run_typescript_validation`。
- 原文（节选）：`DEFAULT_MAX_SOURCE_BYTES = 1024 * 1024`；`if size > max_bytes: return {"reason": "INPUT_TOO_LARGE", ...}`；`raw.decode("utf-8")` / `except UnicodeDecodeError: return {"reason": "INPUT_ENCODING_INVALID", "path": str(path)}`；`problem = _project_input_problem(root, config, out, max_source_bytes)`；问题命中时返回 `status="UNKNOWN"`、`reason=problem["reason"]`、`commands=[]`，不创建输出目录。
- 证据：修复前真实 `tsc` 对源码字节 `"\\xff"` 返回 `PASS`（把非法字节替换后编译），会造成假通过；修复后 `test_invalid_utf8_source_never_reaches_tsc_or_pass` 断整体 `UNKNOWN`、`INPUT_ENCODING_INVALID`、`commands=[]`、无 `dist/`。`max_source_bytes` 为显式关键字参数（默认 1 MiB），测试同时用 `max_source_bytes=64` 验证超限 `INPUT_TOO_LARGE`（`test_validation_oversized_and_bad_encoding_inputs_unknown_before_run`）。

### 4) 工具链输出编码异常导致崩溃

- 文件/符号：`typescript.py::_run_process`。
- 原文（节选）：`subprocess.run(..., text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False, shell=False, env=env)`；以及 `except ValueError as exc: return {"returncode": None, "reason": "INVALID_COMMAND", "error": type(exc).__name__}`（runner 与真实子进程分支均有）。
- 证据：修复前模拟工具输出非法 UTF-8 字节会抛 `UnicodeDecodeError`；修复后 `probe_typescript_toolchain` 返回 `status="UNKNOWN"`、`degraded=true`，逐工具记录 `TOOLCHAIN_VERSION_UNPARSEABLE`，不崩溃。对应测试 `test_invalid_utf8_tool_output_degrades_unknown_not_crash`。

### 5) 伪造/不一致 probe 可产生假 PASS

- 文件/符号：`typescript.py::_probe_tool_ok`、`run_typescript_validation`。
- 原文：`if (probe.get("degraded") is True or not _probe_tool_ok(ts_tool, TS_MAJOR) or not _probe_tool_ok(node_tool, NODE_MAJOR)):` 后返回 `status="UNKNOWN"`、三个步骤 `TOOLCHAIN_UNAVAILABLE`、`commands=[]`；`_probe_tool_ok` 要求 `tool.get("status") == "OK"`、非空 `binary`、`_parse_version(tool.get("version"))` 主版本等于 `TS_MAJOR`/`NODE_MAJOR`。
- 证据：修复前 `probe={"status":"AVAILABLE","degraded":true,"tools":{...status:"UNKNOWN"...}}` 配 `/bin/true` 会走三步返回 `PASS`；修复后 `test_validation_probe_unavailable_forged_or_mismatch_never_pass` 覆盖 unavailable、degraded、工具状态 UNKNOWN、TS 4.9.5、Node 20.20.2、无 binary，全部 `UNKNOWN` 且 `commands=[]`、runner 零调用。

### 6) NUL、布尔值与路径别名键的类型混淆

- 文件/符号：`typescript.py::check_tsconfig_evidence`，原文（节选）：`if not (jsx is False or jsx is None or jsx == "none"): _reject("TS_CONFIG_UNSUPPORTED", ...)`；修复前 `jsx=0` 因 Python `0 == False` 被错误接受。
- 文件/符号：`typescript.py::check_readonly_alias_evidence`，原文（节选）：`elif assertion is not False and assertion is not None: _reject("TS_ASSERTION_MASK", ...)`；`check_no_any_or_assertion_masking` 新增 `if "masks_key_fact" in item and type(item["masks_key_fact"]) is not bool: _reject("INVALID_FIELD", ...)`。
- 文件/符号：`typescript.py::check_module_run_evidence`，原文（节选）：`if not isinstance(alias, str) or not alias.strip() or "\\x00" in alias: _reject("INVALID_FIELD", ...)`；`if "node_missing" in evidence and type(evidence["node_missing"]) is not bool: _reject("INVALID_FIELD", ...)`；`if any("\\x00" in part for part in command): _reject("INVALID_FIELD", "runtime command must not contain NUL bytes", ...)`。
- 文件/符号：`typescript.py::run_typescript_validation`，原文（节选）：`if (not isinstance(value, (str, Path)) or not str(value).strip() or "\\x00" in str(value)): _reject("INVALID_FIELD", "path must be nonempty without NUL bytes", ...)`；`timeout`/`max_source_bytes` 也要求正数（拒绝 `0`、`-1`、`True`、字符串）。
- 文件/符号：`typescript.py::resolve_typescript_type`，原文：`if not isinstance(ref, str) or not _ID.fullmatch(ref): _reject("INVALID_FIELD", "type ref must be a short inert identifier", field="type_ref")`；修复前巨型 type ref 在未命中前不做类型表边界检查，修复后显式 `INVALID_FIELD`/`INVALID_TYPE_TABLE`。

## 既有不回退保证（原文引用）

- 类型表跨语言拒绝：`typescript.py::validate_typescript_type_table` 原文 `if language != LANGUAGE: _reject("CROSS_LANGUAGE_FALLBACK", "TypeScript type table cannot be resolved under another language", expected=LANGUAGE, actual=language, profile_id=profile_id)`；未命中 ref 为 `_reject("TYPE_UNMAPPED", "type ref not present in explicit typescript table; no Python fallback", ref=ref, available=sorted(table), profile_id=profile_id)`。
- 绑定跨语言拒绝：`typescript.py::_require_typescript_selection` 原文 `if selection.language != LANGUAGE: _reject("LANGUAGE_CONFLICT", "TypeScript binding requires a TypeScript selection", expected=LANGUAGE, actual=selection.language, profile_id=selection.profile_id, evidence_refs=list(selection.evidence_refs))`。
- 聚合不猜：`typescript.py::evaluate_typescript_semantics` 原文 `if "FAIL" in statuses: overall = "FAIL"; elif statuses == {"PASS"}: overall = "PASS"; else: overall = "UNKNOWN"`；缺失证据为 `{"status": "UNKNOWN", "reason": "EVIDENCE_MISSING"}`，返回恒含 `training_eligible=False`、`formal_export=False`。
- 工具链缺失/版本不符：`typescript.py::probe_typescript_toolchain` 对任何非 Node 22.x + TS 5.x 返回 `status="UNKNOWN"`、`degraded=True`、`toolchain_version=None`；`run_typescript_validation` 对不可用 probe 返回 `status="UNKNOWN"`、`reason="INFRA_FAILURE"`、`commands=[]`。

## 拒绝矩阵（本单测试）

| 要求 | 测试文件/方法 | 显式结果 |
|---|---|---|
| 错误代码（语法错误） | `tests/test_p1_typescript_rejection.py::TypeScriptRealToolchainRejectionTests.test_malformed_code_rejected_by_real_tsc` | 真实 `tsc` 报 `error TS1109`；整体 `FAIL`，`compile=FAIL`、`emit/test=NOT_RUN`、命令数 1；`training_eligible=false`、`formal_export=false` |
| 类型错误 | 同文件 `test_type_error_rejected_by_real_tsc` | 真实 `tsc` 报 `error TS2322`；整体 `FAIL`，后续步骤 `NOT_RUN`，命令数 1 |
| 运行时测试失败 | 同文件 `test_runtime_test_failure_never_faked_as_pass` | `compile=PASS`、`emit=PASS`、`test=FAIL`、整体 `FAIL`；输出含 `# fail 1`；命令数 3，绝不伪造 `PASS` |
| 版本不符 | `TypeScriptToolchainRejectionTests.test_version_mismatch_labels_and_probe_degrade_unknown`；`TypeScriptInvalidInputRejectionTests.test_wrong_language_and_version_profile_rules_rejected`；`TypeScriptToolchainRejectionTests.test_validation_probe_unavailable_forged_or_mismatch_never_pass` | `check_toolchain_label` 为 `UNKNOWN`；选择期 `TOOLCHAIN_UNSUPPORTED`；profile/rules 为 `LANGUAGE_CONFLICT`/`PROFILE_MISMATCH`；伪造/旧版本 probe 为 `UNKNOWN` 且 `commands=[]` |
| 工具链缺失模拟 | `TypeScriptToolchainRejectionTests.test_missing_toolchain_simulation_degrades_unknown`、`test_validation_missing_config_and_missing_binary_are_unknown`、`test_module_run_infrastructure_failure_is_unknown` | 清空 PATH/HOME/NVM 后 probe 为 `UNKNOWN`、`degraded=true`、`TOOLCHAIN_MISSING`；缺配置 `TS_CONFIG_MISSING`；缺二进制 `compile=UNKNOWN`/`TOOLCHAIN_MISSING`、`emit/test=NOT_RUN`；模块缺 Node/工具链为 `UNKNOWN`/`INFRA_FAILURE` |
| 非法输入：空 | `TypeScriptInvalidInputRejectionTests.test_empty_and_invalid_encoding_rules_rejected`、`test_empty_and_oversized_type_tables_and_refs_rejected`、`test_empty_and_nul_paths_commands_and_limits_rejected` | 空规则文件/空白文件 `INVALID_FIELD`；空类型表 `MISSING_TYPE_TABLE`；空 type ref/空命令/空路径 `INVALID_FIELD`；空规则文件无默认回落 |
| 非法输入：超大 | 同文件 `test_oversized_rules_file_mapping_and_deep_nesting_rejected`、`test_empty_and_oversized_type_tables_and_refs_rejected`；`TypeScriptToolchainRejectionTests.test_validation_oversized_and_bad_encoding_inputs_unknown_before_run` | 超过 1 MiB 规则文件/映射 `INVALID_FIELD` + `INPUT_TOO_LARGE`；2000 层嵌套 `INVALID_FIELD`；1 MiB type ref `INVALID_TYPE_TABLE`/`INVALID_FIELD`；超过 1 MiB TS 源码 `UNKNOWN` + `INPUT_TOO_LARGE`、`commands=[]`；显式 `max_source_bytes=64` 复核 |
| 非法输入：编码异常 | 同文件 `test_empty_and_invalid_encoding_rules_rejected`、`test_validation_oversized_and_bad_encoding_inputs_unknown_before_run`；`TypeScriptToolchainRejectionTests.test_invalid_utf8_tool_output_degrades_unknown_not_crash`；`TypeScriptRealToolchainRejectionTests.test_invalid_utf8_source_never_reaches_tsc_or_pass` | 非法 UTF-8 规则 `INVALID_FIELD`；非法 UTF-8 工具输出 `UNKNOWN`/`TOOLCHAIN_VERSION_UNPARSEABLE`（不崩溃）；非法 UTF-8 TS 源码/tsconfig `UNKNOWN`/`INPUT_ENCODING_INVALID`、`commands=[]`、无 `dist/` |
| 语义差异：TS1/TS2 | `TypeScriptSemanticDifferenceRejectionTests.test_ts1_presence_states_and_ts2_nullish_defaults_rejected` | 四态合并、`==`/`!=`/truthiness/logical_or/`\|\|` → `TS_NULLISH_COLLAPSE`；默认逻辑或 → `TS_ZERO_COLLAPSED`；非 `??`/默认值/观测值错 → `TS_DEFAULT_RULE_VIOLATION`；缺四态 → `MISSING_FIELD` |
| 语义差异：TS3 | 同文件 `test_ts3_safe_integer_policy_and_overflow_rejected` | `bigint` 交换/`return_type_changed` → `TS_BIGINT_RETURN_SWAP`；非 checked → `TS_NUMERIC_POLICY_UNSUPPORTED`；边界错误/仅 `Number.isFinite` → `TS_SAFE_INTEGER_UNCHECKED`；接受 `MAX_SAFE_INTEGER+1` → `TS_SAFE_INTEGER_OVERFLOW_ACCEPTED`；错上限 → `TS_SAFE_INTEGER_BOUND` |
| 语义差异：TS4 | 同文件 `test_ts4_readonly_alias_effect_and_assertion_rejected` | `as`/non-null/readonly cast/断言掩盖 → `TS_ASSERTION_MASK`；缺效果测试 → `TS_READONLY_EFFECT_MISSING`；原地 sort → `TS_INPLACE_MUTATION`；别名/结果被改 → `TS_ALIAS_MUTATED`；缺字段 → `MISSING_FIELD` |
| 语义差异：TS5 | 同文件 `test_ts5_discriminated_union_truthiness_and_coverage_rejected` | `code`/truthiness 分支或 `ok=false, code=0` 选错 → `TS_TRUTHINESS_BRANCH`；缺零代码用例/空 cases → `TS_BRANCH_COVERAGE_MISSING`；非法值/代码/标签 → `INVALID_FIELD` |
| 语义差异：TS6 | 同文件 `test_ts6_module_alias_target_and_command_rejected` | 模块模式 unknown/none/auto/空 → `TS_MODULE_UNKNOWN`；别名 unresolved/空 → `UNRESOLVED_PATH_ALIAS`；配置与运行入口不同 → `TS_MODULE_TARGET_MISMATCH`；空命令/NUL → `MISSING_FIELD`/`INVALID_FIELD`；缺 Node/工具链 → `UNKNOWN`（T） |
| 提案 §4.1 拒绝项 | 同文件 `test_tsconfig_dom_loader_jsx_any_and_assertion_rejected` | strictNullChecks 关/JSX 开/JSX=0 → `TS_CONFIG_UNSUPPORTED`；模块模式不明 → `TS_MODULE_UNKNOWN`；DOM/loader/未解析别名 → `TS_DOM_RUNTIME_DEPENDENCY`/`TS_LOADER_DEPENDENCY`/`UNRESOLVED_PATH_ALIAS`；缺必需开关 → `MISSING_FIELD`；`any` 绕过 → `TS_ANY_BYPASS`；断言掩盖 → `TS_ASSERTION_MASK` |
| 聚合不猜 | 同文件 `test_aggregate_semantics_fail_wins_and_missing_stays_unknown` | 任一 `FAIL` 压过缺失 `UNKNOWN`；缺证据保持 `UNKNOWN`/`EVIDENCE_MISSING`；结果恒 `training_eligible=false`、`formal_export=false` |
| 不回落其他语言 | `TypeScriptInvalidInputRejectionTests.test_cross_language_selection_and_binding_never_fallback`、`test_empty_and_oversized_type_tables_and_refs_rejected`、`test_wrong_language_and_version_profile_rules_rejected` | Python profile/rules/selection/域在 TS 边界分别 `LANGUAGE_CONFLICT`/`PROFILE_MISMATCH`/`CROSS_LANGUAGE_FALLBACK`；`int`/`ty_int`/`Missing` 为 `TYPE_UNMAPPED`；仅既有 `profile_binding` 校验拒绝篡改/`training_eligible=true`（`BINDING_MISMATCH`） |
| 工具链伪造/假 PASS | `TypeScriptToolchainRejectionTests.test_validation_probe_unavailable_forged_or_mismatch_never_pass`、`test_validation_missing_config_and_missing_binary_are_unknown`；真实工具链三项 | probe 不可用/降级/版本旧/无 binary 均 `UNKNOWN`、`commands=[]`；真实编译错误/运行时失败为 `FAIL`，不返回 `PASS` |

## 测试改动清单

- **新增** `tests/test_p1_typescript_rejection.py`：26 个测试方法，分为 `TypeScriptInvalidInputRejectionTests`（8）、`TypeScriptToolchainRejectionTests`（7）、`TypeScriptRealToolchainRejectionTests`（4）、`TypeScriptSemanticDifferenceRejectionTests`（7）；另含共享基类 `TypeScriptRejectionBase` 和夹具 `valid_semantics()`/`available_probe()`。
- **未修改**既有 `tests/test_p1_typescript_adapter.py` 或其他测试文件；**未跳过**任何测试（无 `skip`/`skipUnless`）；**未放宽**任何既有断言。新增真实工具链测试无跳过条件，在本机实际执行。
- 新增测试只在临时目录写规则/tsconfig/TS 源码/测试 JS，不写仓库运行目录，不读 `.env`/密钥，不访问网络，不调用教师 API。

## 验收数据（定向，不跑全量）

执行环境：仓库根目录，`.venv-df/bin/python`；本机 `probe_typescript_toolchain()` 实测 `status="AVAILABLE"`、`degraded=false`、`toolchain_version="TypeScript 5.9.3 / Node 22.24.0"`、`training_eligible=false`。

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -m unittest tests.test_p1_typescript_rejection tests.test_p1_typescript_adapter -v` | `Ran 56 tests in 3.811s`，`OK`（本单 26 + 既有适配器 30；rc=0，无 skip） |
| `.venv-df/bin/python -O -m unittest tests.test_p1_typescript_rejection tests.test_p1_typescript_adapter -v` | `Ran 56 tests in 4.390s`，`OK`（同上；rc=0，无 skip） |

按本单验收口径**未运行全量 460 项、D1/D2 16 项与冻结审计**；不把定向 56 项写作全量通过。本单只验证 TypeScript 拒绝边界，不改变任何正式准入/覆盖口径。

## 对 BIR / BCS 机制的改动

- **无**。冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1 未改；未新增/改名 wire 字段；未改 `behavior_proto/`、`data_factory/lightweight.py`、`language_view.py`、`eight_views.py`、`protocol_assembly.py`、`profile_registry.py`、`profile_binding.py`、`scorer.py`、Validator、coverage 口径、认证或正式数据准入标准。
- `run_typescript_validation` 成功/失败/降级结果均恒带 `training_eligible=False` 与 `formal_export=False`（原文（节选）：`result = {"toolchain": dict(probe), "training_eligible": False, "formal_export": False, ...}`）；本单没有启用任何正式导出入口，冻结未动。

## 未覆盖项与如实说明

- 本单按任务口径只跑定向双模，不跑全量、D1/D2、冻结审计；不把定向结果冒充全量。
- 空 `.ts` 源码与空 `tsconfig.json`（`{}`）在 TypeScript 语义上并非非法（`tsc` 可正常处理空源/默认配置，现有适配器测试也使用 `{}` 配合注入 runner），因此不把它们当作“空非法输入”强行拒绝；本单拒绝的是空规则/空类型表/空 type ref/空命令/空路径等非法边界。超限阈值（规则/源码默认 1 MiB）通过显式 `max_rules_bytes`/`max_source_bytes` 参数可调，未改配置（受本单只允许三文件约束）。
- `_project_input_problem` 采用保守预检：读取 tsconfig 与项目根下 `.ts/.tsx/.mts/.cts` 文件（跳过 `out_dir`、`node_modules`、`.git`），不解析 `tsconfig` 的 include/exclude 语义；它用于阻止编码/超大输入进入 `tsc` 造成假 PASS，不替代真实 `tsc` 编译。
- 未读 `.env`/密钥，未调用真实教师/模型 API，未联网，未执行 `git add`/`commit`/`push`。
