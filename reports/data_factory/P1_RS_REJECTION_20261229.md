# P1-02c Rust 拒绝测试（2026-12-29）

## 结论（先行）

- 本单新增 `tests/test_p1_rust_rejection.py`（18 项离线定向拒绝测试），并在测试暴露适配器真缺陷后，仅对 `data_factory/language_adapters/rust.py` 做最小修复；另新增本报告。未改其他既有代码、测试、配置或 `TODO.md`；未执行 `git add`/`commit`/`push`。
- 拒绝口径覆盖：真实 `rustc`/`cargo` 语法、类型、借用与测试失败；稳定错误码；类型表/未知类型/未证明 trait；edition、profile、类型 revision、工具链与 `Selection` 版本不符；工具链缺失、PATH 缺失、超时、不可解析、非法 UTF-8 输出与伪造退出 0；空输入、超长标识符/类型引用/版本/输出、超大畸形或深层 JSON、BOM/NUL/孤立代理项/非法 UTF-8；提案 §4.1 Rust 语义拒绝项；防伪造回执；无跨语言回落。
- 所有负例均显式抛出 `ProfileRegistryError`（带稳定 `code`/`message`/`details`），或返回 `UNKNOWN`/`FAIL`；没有负例变成 `PASS`，没有回落到 Python 或其他语言，没有伪造编译/测试成功。
- **验收数据（定向，按本单口径）**：
  - `.venv-df/bin/python -B -m unittest tests.test_p1_rust_rejection tests.test_p1_rust_adapter` → `Ran 28 tests in 5.128s`，`OK`（本单 18 + 原适配器 10）。
  - `.venv-df/bin/python -O -B -m unittest tests.test_p1_rust_rejection tests.test_p1_rust_adapter` → `Ran 28 tests in 5.103s`，`OK`（本单 18 + 原适配器 10）。
- 按任务口径**未运行**全量套件（460 项）、D1/D2 与冻结审计；上述只有定向双模结果，不冒充全量验收完成。合入前仍按 AGENTS.md 跑全量双模与 D1/D2。
- 本单未读取 `.env`/密钥，未调用真实教师/模型 API，无网络调用；`training_eligible=false`，正式导出关闭，BIR/BCS/Primitive/lw 冻结未动。测试中的假工具链脚本、mock 与临时 crate 只是拒绝测试夹具，不计正式生产。

## 依据与范围

- 依据：`docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §2.2（五语默认语义差异）、§4.1 Rust 行（edition 2021 安全 Rust；拒绝 unsafe、FFI、未知过程宏、build.rs、复杂宏展开、未锁平台特性；`cargo check` 成功仍需可运行测试）、§5.1（语言环境不可复用）、§9.1 P1-02。
- 参照拒绝对照表：`reports/data_factory/P1_RS_ADAPTER_20261229.md`「语义差异与显式检查/拒绝」。
- 本单只改动三文件：`data_factory/language_adapters/rust.py`（最小修复）、`tests/test_p1_rust_rejection.py`（新增）、`reports/data_factory/P1_RS_REJECTION_20261229.md`（新增）。工作树中其他并发改动未触碰。

## 改动清单

1. `data_factory/language_adapters/rust.py`：修复非法编码/非有限超时/深层嵌套崩溃、非布尔构建标志放行、错误回执类型混淆、伪造工具链退出 0 无产物 PASS、Cargo 自定义 build script / 引号或内联 proc-macro 漏拒、非法 Cargo.toml 与 metadata 假成功、Rust 复杂宏定义（`macro_rules!`）漏拒、通配平台 target 放行；保留既有安全边界与 `training_eligible=false`。
2. `tests/test_p1_rust_rejection.py`：18 项离线定向拒绝测试，覆盖本单全部要求类别及原适配器拒绝面的补充；不修改、不跳过、不放宽任何既有测试。
3. `reports/data_factory/P1_RS_REJECTION_20261229.md`：本报告。

## 适配器真缺陷与最小修复

行号为当前工作树路标；以下符号与原文引用以实际符号定义为准。

| 缺陷 | 符号 / 位置 | 最小修复与原文证据 |
|---|---|---|
| 非法 UTF-8 工具输出抛 `UnicodeDecodeError`；修复时需避免替换字符让版本正则误判 | `_decode_argv_output` / `_run_argv` / `_probe_component`，`rust.py:651,662,725` | 子进程改为 `text=False`，严格 UTF-8 解码并记录标志；探测阶段见 `if run.get("stdout_decode_error"):` 即返回 `"reason": "TOOLCHAIN_UNPARSEABLE"`，不再崩溃或误判。 |
| `timeout=NaN/Infinity` 触发原始 `ValueError`/`OverflowError`；`require_cargo` 非布尔被当作真值 | `probe_rust_tooling`，`rust.py:810` | 增加 `type(timeout) not in (int, float) or timeout <= 0 or (type(timeout) is float and not math.isfinite(timeout))` → `INVALID_FIELD`；增加 `if type(require_cargo) is not bool:` → `INVALID_FIELD`；`_run_argv` 捕获 `(OSError, ValueError, OverflowError)`。 |
| 深层/循环规则或快照映射直接抛 `RecursionError` | `_detach_rules_mapping`，`rust.py:141`；`build_rust_snapshot`，`rust.py:524` | 捕获 `RecursionError` 并分别 `_reject("INVALID_FIELD", "rust rules nesting is too deep", ...)` / `"trusted snapshot nesting is too deep"`。 |
| 孤立代理项未拒绝、写临时文件时可能抛 `UnicodeEncodeError`；NUL 源码未拒绝；`macro_rules!` 复杂宏定义未拒绝 | `validate_rust_source`，`rust.py:373`；`_PROHIBITED_SOURCE`，`rust.py:66` | 增加 `source.encode("utf-8")` 失败 → `INVALID_FIELD`，`"\x00" in source` → `INVALID_FIELD`；新增 `(re.compile(r"\bmacro_rules\s*!"), "complex_macro_forbidden")`，抛出 `UNSUPPORTED_RUST_CONSTRUCT`。 |
| 非布尔安全标志（如 `unsafe: 1`）被静默放行；通配平台 target 未拒绝 | `validate_rust_build_evidence`，`rust.py:396`；`_cargo_selectors`，`rust.py:1154` | 增加 `if value is not None and type(value) is not bool:` → `INVALID_FIELD`；对 `"*"/"all"/"any"/"auto"/"host"/"native"` 或含逗号 target 抛 `PROFILE_MISMATCH`（`status=UNKNOWN`），非文本/空/带空白 target 抛 `INVALID_FIELD`。 |
| 畸形/不完整 `probe` 传 `check_rust_version` 会抛 `AttributeError`/`KeyError` | `check_rust_version`，`rust.py:846` | 非映射 probe → `INVALID_FIELD`；状态 `OK` 但缺 `rustc`/`version`/`numeric_version` → `INVALID_FIELD`，不再直接索引崩溃。 |
| 回执 `returncode=False` 因 `False == 0` 绕过成功校验；不可哈希 `stage` 崩溃；缺/非布尔 `run_tests` 可掩盖测试要求 | `validate_rust_receipt`，`rust.py:901` | `returncode` 改为 `type(...) is not int or ... != 0`；`stage` 必须为非空文本后再加入 `stages`；源回执 PASS 必须 `type(receipt.get("run_tests")) is bool`，存在时非布尔 → `INVALID_RECEIPT`。 |
| 伪造 `rustc` 退出 0 但不产出 `.rmeta`/测试二进制时仍可 PASS | `_nonempty_file`，`rust.py:1037`；`verify_rust_source`，`rust.py:1044` | 编译成功条件改为 `compile_run["returncode"] == 0 and _nonempty_file(metadata)`；测试编译成功同理要求非空二进制；缺产物时 `status=FAIL` 并记录 `artifact_error`（`missing_metadata`/`missing_test_binary`），`reason=RUSTC_VERIFICATION_FAILED`。 |
| `Cargo.toml` 自定义 `build = "gen.rs"`、引号/内联 `proc-macro=true` 漏拒；非法 TOML 未显式拒绝 | `_validate_crate_tree`，`rust.py:1192` | 用标准库 `tomllib.loads`（原文 `manifest_doc = tomllib.loads(manifest)`）解析；`TOMLDecodeError` → `INVALID_FIELD`；`lib.proc-macro/proc_macro` 为真或非布尔 → `UNSUPPORTED_RUST_CONSTRUCT`/`INVALID_FIELD`；`package.build` 非 `false` → `UNSUPPORTED_RUST_CONSTRUCT`（`reason="build_script_forbidden"`）。 |
| 伪造 `cargo` 退出 0 且无 metadata 输出仍可借伪造测试输出 PASS；多配置时总通过数掩盖单配置 0 测试 | `verify_rust_crate`，`rust.py:1258` | metadata 必须 `returncode == 0` 且 `metadata_text.lstrip().startswith("{")`，否则 `FAIL/CARGO_METADATA_FAILED`；每个配置的 `passed < 1` 立即 `FAIL/NO_TESTS_EXECUTED`。 |

## 覆盖矩阵（`tests/test_p1_rust_rejection.py`）

| 测试类 / 方法（当前行号） | 覆盖与拒绝断言 |
|---|---|
| `RustSourceCompileRejectionTests`（L185）：`test_real_rustc_rejects_syntax_type_and_borrow_errors_never_pass`（L186） | 真实 `rustc` 对语法错误、类型错误、move 后使用、未定义符号均返回 `FAIL/RUSTC_VERIFICATION_FAILED`，`compile.returncode != 0`，`stderr` 含 `error`，回执 `training_eligible=false`、`formal_export=false`，从不 `PASS`；无工具链时显式 `UNKNOWN` 且 `configs=[]`。 |
| `RustSourceCompileRejectionTests`：`test_forbidden_source_constructs_rejected_before_toolchain`（L220） | `unsafe`、`extern`/FFI、`proc_macro`、`no_mangle`/`export_name`/`link_section`、`include!`/`include_str!`/`include_bytes!`、`macro_rules!` 均 `UNSUPPORTED_RUST_CONSTRUCT` + `status=REJECTED`，且静态拒绝先于工具链探测（传入不存在 `rustc_path` 仍拒绝，不降级成 UNKNOWN/PASS）。 |
| `RustTypeRejectionTests`（L254）：`test_type_table_rejections_and_revision_domains`（L266） | 缺/空表 `MISSING_TYPE_TABLE`（`status=UNKNOWN`）；非映射/坏引用/超长>48标识符/非映射项/额外字段/非布尔 nullable/非法 traits `INVALID_TYPE_TABLE`；缺/空/带空白 domain `MISSING_FIELD`；Python domain/`r0`/空域 `PROFILE_MISMATCH`（`status=REJECTED`）；revision 不符/混版 `PROFILE_MISMATCH`；`match != exact` `UNSUPPORTED_TYPE_MATCH`（`status=UNKNOWN`）；非正整数 revision `INVALID_REVISION`。 |
| `RustTypeRejectionTests`：`test_unknown_type_and_unproven_trait_are_unknown_not_fallback`（L349） | 无表/空表 `MISSING_TYPE_TABLE`；`int`/`usize`/`Vec`/10000 字符 type_ref `UNKNOWN_TYPE_REF`（`status=UNKNOWN`、`reason=TYPE_NOT_IN_TABLE`、列出 `available`）；Python `ProfileDescription`/Python language `LANGUAGE_CONFLICT`、revision 不符 `PROFILE_MISMATCH`；仅表内 trait 可证明，`Send`/`Sync`/`Clone`/10000 字符 trait `UNKNOWN_TRAIT`（`reason=TRAIT_REQUIRES_COMPILER`）。 |
| `RustProfileSelectionRejectionTests`（L416）：`test_profile_and_selection_version_language_conflicts`（L417）、`test_python_registry_and_selection_never_fallback`（L517） | 规则缺 id/revision、空/带空白 id、非正整数 revision、edition 2018、缺/空 types、语言 Python、language_version 2018、非法 capabilities、规则文件与映射同传、非法 registry 均显式拒绝；目标 language_version/edition/rules_digest/features/types/language 冲突分别拒绝；同 Registry 注册 Rust+Python 时 `select_rust` 对 Python 目标抛 `LANGUAGE_CONFLICT`/`UNREGISTERED_PROFILE`，Python `Selection` 绑定/校验/批次抛 `LANGUAGE_CONFLICT`，非 `Selection` 抛 `INVALID_SELECTION`。 |
| `RustToolchainRejectionTests`（L577）：`test_toolchain_missing_and_probe_failures_are_unknown`（L578） | `rustc`/`cargo` 不存在、`shutil.which` 缺失且 `subprocess.run` 被断言绝不调用 → `UNKNOWN/TOOLCHAIN_MISSING`；Python 解释器冒充 `rustc` → `UNKNOWN/TOOLCHAIN_UNPARSEABLE`；退出 7 → `TOOLCHAIN_PROBE_FAILED`；非版本输出/非法 UTF-8 字节/10000 字符输出 → `UNKNOWN/TOOLCHAIN_UNPARSEABLE`（输出截断 `...[truncated]`，解码错误写入 details）；超时 → `UNKNOWN/TOOLCHAIN_TIMEOUT`；`verify_rust_source`/`verify_rust_crate` 降级时 `configs=[]`/`results=[]`，不伪造通过。 |
| `RustToolchainRejectionTests`：`test_fake_toolchain_exit_zero_without_evidence_never_passes`（L671）、`test_version_mismatch_unspecified_unparseable_and_bad_probe`（L723） | 伪造 `rustc` 匹配版本但编译退出 0 无 `.rmeta` → `FAIL/RUSTC_VERIFICATION_FAILED`（`missing_metadata`）；只产出 metadata 不产出测试二进制 → `FAIL`（`missing_test_binary`）；伪造 `cargo` 退出 0 无 metadata 但伪造测试输出 → `FAIL/CARGO_METADATA_FAILED`；版本不符 → `UNKNOWN/TOOLCHAIN_VERSION_MISMATCH` 且不执行编译（marker 不存在）；未指定/非文本版本 → `TOOLCHAIN_VERSION_UNSPECIFIED`；不可解析/超长版本 → `TOOLCHAIN_VERSION_UNPARSEABLE`；畸形 probe → `INVALID_FIELD`；非法 timeout/require_cargo → `INVALID_FIELD`；巨大整数 timeout + 缺失工具链 → `UNKNOWN` 不崩溃。 |
| `RustIllegalInputRejectionTests`（L828）：`test_rules_empty_oversized_deep_and_bad_encoding_rejected`（L829）、`test_source_and_argument_illegal_inputs_rejected`（L942） | 空/空白/坏 JSON/数组/数字/字符串/null/UTF-8 BOM/非法 UTF-8/NUL/重复键/NaN/±Infinity/64KB 畸形 JSON/20000 层嵌套 JSON → `INVALID_FIELD`；缺 id/revision/空 id → `MISSING_FIELD`；非法 revision → `INVALID_REVISION`；缺/空 types → `MISSING_TYPE_TABLE`；不存在/目录/非法类型 rules_path、规则映射与路径同传、直接深层/循环 mapping → 显式拒绝。空/空白/非文本/孤立代理项/NUL Rust 源码、非法 crate_name/run_tests/overflow_checks/temp_root/rustc_path/crate_dir/package/features/target 均 `INVALID_FIELD` 或 `PROFILE_MISMATCH`；超长类型/版本/工具输出按上述 `UNKNOWN` 或截断处理。 |
| `RustSemanticRejectionTests`（L1043）：`test_build_evidence_flags_features_panic_and_target_rejected`（L1044）、`test_crate_tree_build_scripts_proc_macros_and_bad_encoding_rejected`（L1149） | 构建证据非映射/非法 language/edition/features/panic/overflow_checks/cargo_lock/target 均显式拒绝；`unsafe/ffi/proc_macro/build_script` 为 `True` → `UNSUPPORTED_RUST_CONSTRUCT`，非布尔值（1/"true"/[]）→ `INVALID_FIELD`，`False` 容许；可执行配置键/回调 → `EXECUTABLE_CONFIG` 且回调不执行；crate 根 `build.rs`、自定义 `package.build`、`proc-macro=true`（普通/引号/内联）→ `UNSUPPORTED_RUST_CONSTRUCT`；非法 TOML/非布尔标志 → `INVALID_FIELD`；源码 `unsafe`/`macro_rules!` 与非法 UTF-8 Cargo.toml/源码显式拒绝。 |
| `RustReceiptRejectionTests`（L1250）：`test_forged_pass_receipts_and_type_confusion_rejected`（L1295）、`test_receipt_selection_binding_and_unknown_degradation`（L1410） | 非映射回执、非 `False` training 标志、非法 status、缺 reason 的 UNKNOWN、缺/坏 tooling/expected_checked/configs/results、`run_tests` 非布尔、`returncode=False`/1、不可哈希/空 stage、0/布尔/字符串 `test_passed`、缺阶段/缺 config 均 `INVALID_RECEIPT`；合法 UNKNOWN 带原因可校验并绑定且 `training_eligible=false`；`Selection.toolchain_version` 与回执 expected 不符 → `BINDING_MISMATCH`；非 `Selection` → `INVALID_SELECTION`。 |
| `RustEvidenceAndBindingRejectionTests`（L1467）：`test_snapshot_evidence_and_target_rejections`（L1468）、`test_binding_tamper_mixed_batch_and_conflict_rejected`（L1572） | 快照缺 repo/commit/blobs/build_targets、缺 blob、坏 blob/rules/build digest、缺 paths/evidence_refs、缺/歧义/不存在/非映射 target、空 requested_language、带空白 build_target 均按 `MISSING_FIELD`/`INVALID_FIELD`/`INVALID_RULES_DIGEST`/`EVIDENCE_INSUFFICIENT`/`AMBIGUOUS_TARGET`/`TARGET_NOT_FOUND` 拒绝；绑定缺字段/篡改 8 字段/training 非 false/既有冲突/混 build 批次/空批次/非映射行/长度不符均显式拒绝。 |
| `RustCrateCompileRejectionTests`（L1643）：`test_real_cargo_check_and_test_failures_never_pass`（L1644） | 真实离线 `cargo`：类型错误 crate → `FAIL/CARGO_CHECK_FAILED`；断言失败测试 → `FAIL/CARGO_TEST_FAILED`；0 测试 → `FAIL/NO_TESTS_EXECUTED`；均 `training_eligible=false`，绝不 PASS；无工具链时显式 `UNKNOWN` 且 `results=[]`。 |

## 测试改动清单

- **新增**：`tests/test_p1_rust_rejection.py`，18 项离线定向拒绝测试（9 个测试类，L185–L1709）。
- **修改/跳过/删除/放宽**：无。未修改 `tests/test_p1_rust_adapter.py` 或任何既有测试；原适配器 10 项作为定向回归原样通过（28 项合计无 skip）。
- 新测试中的真实 `rustc`/`cargo` 分支在本机实际执行（语法/类型/借用/测试失败均为真实工具链结果）；无工具链主机上退回显式 `UNKNOWN` 断言，不是跳过。假工具链脚本只存在于 `tempfile.TemporaryDirectory()` 测试夹具中，测试结束清理，不写仓库、不进入正式数据。

## 验收数据（定向）

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p1_rust_rejection tests.test_p1_rust_adapter` | `Ran 28 tests in 5.128s` → `OK`（常模；本单 18 + 适配器 10） |
| `.venv-df/bin/python -O -B -m unittest tests.test_p1_rust_rejection tests.test_p1_rust_adapter` | `Ran 28 tests in 5.103s` → `OK`（`-O`；本单 18 + 适配器 10） |
| 全量套件双模（460 项）、D1/D2、冻结审计 | **按本单要求未运行**；不冒充全量验收结果。 |

- 自查：`git diff --check -- data_factory/language_adapters/rust.py` 通过；`rust.py` 中无 `flatten`/`from_iterable` 试点名，`chain` 仅命中既有 `toolchain_version` 字段（`rust.py:937,941`），未针对试点函数硬编码。
- 本单未执行 `git add`/`commit`/`push`；未改配置、`TODO.md`、Validator、coverage、认证或正式数据准入；未读取 `.env`/密钥；未调用教师 API；无网络访问。

## 对 BIR/BCS 机制的改动

**无。** 未改动冻结 BIR v0.2、BCS v0.1、Primitive v0.2、lw 0.1 及 `data_factory/scorer.py`/Validator/coverage 口径；没有新增 wire 字段、没有启用正式导出、没有产出可训练记录。`rust_verification` 与 `profile_binding` 仍只是工厂内部旁表，所有回执与绑定行恒为 `training_eligible=false`，编译/测试回执另为 `formal_export=false`。

## 边界与未覆盖项

- 「超大」输入按可验证边界覆盖：超长惰性标识符（>48）、10000 字符类型引用/trait/版本、10000 字符工具输出截断、64KB 畸形 JSON、20000 层 JSON 与 2000 层直接 mapping、10**1000 超时整数；均显式拒绝或 `UNKNOWN`。提案未规定源码字节配额，故本单未擅自新增任意源码大小上限，避免改变既有合法输入范围。
- 本单只做拒绝/负例与适配器最小修复，不实现 P1-02d 的 RS1–RS6 验收集、不接生产首链、不开放新语言 strict 后端或正式训练导出。
- 假工具链只验证「不伪造 PASS / 显式降级」，不证明真实编译器安全性或认证；真实 `rustc`/`cargo` 验证仍由现有适配器路径与后续首链验收承担。
