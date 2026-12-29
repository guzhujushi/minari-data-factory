# P1-02a Rust 适配器 + 逐行证据绑定（2026-12-29）

## 结论（先行）

- 本单新增 Rust 适配器旁路与逐行证据绑定骨架，未改任何既有代码、测试、配置、`TODO.md` 或历史报告；只新增 3 个文件：`data_factory/language_adapters/rust.py`、`tests/test_p1_rust_adapter.py`、本报告。
- `data_factory/language_adapters/rust.py` 复用 P0-02a/02b 的 `ProfileDescription`、`Registry`、`Selection`、`profile_binding.bind_row/validate_row_binding/validate_batch` 接口，显式注册 Rust profile（`rust-edition2021-safe`，edition 2021，`revision=1`），并把 `Selection` 身份逐行绑定为 `profile_binding`（8 字段）与 `training_eligible=False`；可选附带经校验的 `rust_verification` 证据。
- **缺表/未命中显式失败**：类型解析只接受显式 Rust 类型表；注册/选择/解析遇到缺失或空表抛 `MISSING_TYPE_TABLE`，未命中类型抛 `UNKNOWN_TYPE_REF`（`status=UNKNOWN`、`reason=TYPE_NOT_IN_TABLE`、列出 `available`），绝不回落 Python profile，绝不猜；类型域必须为 `rust2021:r<revision>:...`，Python 域或非 Rust 域抛 `PROFILE_MISMATCH`；`select_rust` 即使同 Registry 已注册 Python profile，也会拒绝非 Rust 的 `Selection`（`LANGUAGE_CONFLICT`）。
- **语义差异显式拒绝**：`unsafe`、`extern`/FFI、`proc_macro`、`no_mangle`/`export_name`/`link_section`、`include!`/`include_str!`/`include_bytes!`、`build.rs`、Cargo `proc-macro = true` 均显式拒绝（`UNSUPPORTED_RUST_CONSTRUCT`，`status=REJECTED`）；edition 非 2021、`panic` 非 `unwind/abort`、未显式 `features`、非布尔 `overflow_checks` 等显式拒绝。
- **工具链实测与降级**：本机实测 `rustc 1.75.0 (82e1608df 2023-12-21) (built from a source tarball)`、`cargo 1.75.0`。真调用 `rustc --edition=2021 -F unsafe_code` 编译/测试通过（`overflow_checks=(True, False)` 两组均 PASS，各 1 个测试通过）；离线 `cargo metadata/check/test --locked --offline` 通过（3 阶段 returncode 均为 0，1 个测试通过）；另手动验证 cargo 双溢出配置通过（on/off 两组 check/test 均 0）。工具链缺失、探测失败、版本未指定或版本不符时，状态显式降级为 `UNKNOWN` 并记录原因（`TOOLCHAIN_MISSING`/`TOOLCHAIN_VERSION_MISMATCH` 等），`configs`/`results` 为空，永不伪造编译/测试通过；`cargo test` 0 测试或 `rustc --test` 0 测试记 `FAIL/NO_TESTS_EXECUTED`。
- **验收（定向，按本单口径）**：本单测试 10 项在常模与 `-O` 均 OK；02b/02c 回归 27 项在常模与 `-O` 均 OK。按任务要求**未跑全量套件（460 项）、D1/D2 与冻结审计**，不冒充全量验收完成；合入前的全量双模仍按仓库规则执行。
- 本单未执行 `git add`/`commit`/`push`；未调用任何真实教师/模型 API；未读取 `.env`/密钥；`training_eligible=false`、正式导出保持关闭、冻结 BIR/BCS/lw 未动。

## 依据与分工边界

- 依据：`docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §3.1（Runtime 旁表与 `pRust21` 示例）、§4.1 Rust 行（edition 2021 安全 Rust、锁 rustc/Cargo.lock/target/features/panic/overflow-checks、`cargo metadata --format-version 1 --locked --offline`、`cargo check` 与 `cargo test` 同包同 features 同 target、溢出敏感题两组显式配置、拒绝 unsafe/FFI/已知过程宏/build.rs/复杂宏）、§5.1（语言环境不可复用源语言授权）、§6.1（拟新增 `language_adapters/rust.py` 与保持不动清单）、§9.1 P1-02。
- 参照实现：`data_factory/language_adapters/python.py`（规则读取、无默认回落、显式注册、`build_*_snapshot`、`select_*`）、`data_factory/profile_binding.py`（8 字段旁表、`training_eligible=false`、同批一致性）、`data_factory/profile_registry.py`（`Registry.select`、`Selection`、`assert_same_batch`）。
- 本单只新增三文件；`python.py`、`lightweight.py`、`profile_binding.py`、`profile_registry.py`、`behavior_proto/`、测试、配置、`TODO.md` 全部未改。并行存在的其他语言未跟踪文件（Go/Java/TS 与本单无关）未触碰。

## 改动清单

1. `data_factory/language_adapters/rust.py`：Rust profile 显式注册、类型表校验与解析、Rust 语义拒绝、受信快照与选择、逐行绑定、rustc/cargo 探测与真实编译/测试校验、回执防伪校验。
2. `tests/test_p1_rust_adapter.py`：10 项离线定向测试（常模与 `-O` 双模通过），覆盖注册/规则身份、缺表/未命中、无跨语言回落、选型证据、语义拒绝、逐行绑定与批次、隔离导入与可执行配置拒绝、工具链降级、真实 rustc/cargo 校验、回执防伪。
3. `reports/data_factory/P1_RS_ADAPTER_20261229.md`：本报告。

## 接口清单（`data_factory/language_adapters/rust.py`）

| 符号 | 契约 / 证据 |
|---|---|
| `LANGUAGE="Rust"`, `LANGUAGE_VERSION="2021"`, `ADAPTER_ID="RustAdapter"`, `CAPABILITIES=("types","scope","tooling")` | 语言版本（edition 2021）与 `Selection.toolchain_version`（rustc 版本）分离；`CAPABILITIES` 为惰性标识符。 |
| `DEFAULT_RULES_PATH` | `configs/language_profiles/rust-edition2021-safe.json`。因本单只允许新增三文件，该配置当前不存在；缺失时使用 `_baseline_rules()`（提案 §3.1 的 Rust 基线：`I32`/`Outcome` 两个类型域），显式 `rules`/`rules_path` 可覆盖；无 Python 回落。 |
| `load_rust_rules(rules_path=None, *, rules=None)` | 严格读取 JSON（UTF-8、拒绝重复键/非有限数/非对象）、校验 `id`/`revision`/edition 与类型表；文件模式 `rules_digest=SHA-256(原始字节)`，映射/基线模式 `rules_digest=digest(规范化 JSON)`。 |
| `rust_profile_description(...)` / `register_rust_profile(registry, ...)` | 从显式规则构造冻结 `ProfileDescription` 并显式注册；缺 `id`/`revision` 抛 `MISSING_FIELD`、非正整数 revision（含 bool/字符串）抛 `INVALID_REVISION`、非 Rust 语言/edition 抛 `LANGUAGE_CONFLICT`/`PROFILE_MISMATCH`；不自动注册。 |
| `validate_rust_type_table(types, *, revision=None, location=...)` | 缺表/空表 `MISSING_TYPE_TABLE`；非映射 `INVALID_TYPE_TABLE`；域必须匹配 `rust2021:r<正整数>:...` 且与 profile revision 一致；`match` 只允许 `exact`，否则 `UNSUPPORTED_TYPE_MATCH`（`status=UNKNOWN`）；`nullable` 必须 bool，`traits` 必须是去重非空文本序列；混合 revision 拒绝。 |
| `resolve_rust_type_ref(type_ref, *, profile=None, types=None, revision=None)` | 只从显式 Rust 类型表解析。无表/空表 `MISSING_TYPE_TABLE`；未命中 `UNKNOWN_TYPE_REF`（`details` 带 `type_ref`、`available`、`status=UNKNOWN`、`reason=TYPE_NOT_IN_TABLE`）；非 Rust profile `LANGUAGE_CONFLICT`；返回 `training_eligible=False` 的绑定结果。 |
| `require_rust_trait(type_ref, trait, ...)` | 只信任类型表显式 `traits`；未列出时抛 `UNKNOWN_TRAIT`（`status=UNKNOWN`、`reason=TRAIT_REQUIRES_COMPILER`），Copy/借用/trait 选择交编译器，不猜。 |
| `validate_rust_source(source)` / `validate_rust_build_evidence(row)` | 显式检查安全子集与 Rust 构建事实（edition/features/panic/overflow_checks/cargo_lock），禁用构造与能力抛 `UNSUPPORTED_RUST_CONSTRUCT`（`status=REJECTED`）。 |
| `build_rust_snapshot(trusted_snapshot)` / `select_rust(...)` | 复用 02a 的受信快照与 `_no_executable_config`；复制 `repo/commit/blobs/build_targets`；显式 `build_target` 决定目标，`.rs` 扩展名不参与；选择后强制 `selection.language=="Rust"` 且构建目标含非空显式 `types` 表（缺失/空表 `MISSING_TYPE_TABLE`）。 |
| `probe_rust_tooling(...)` / `check_rust_version(...)` | 固定 argv 子进程探测 `rustc --version`/`cargo --version`；缺失/超时/失败/无法解析均 `status=UNKNOWN` 并记录原因；版本锁定不匹配 `TOOLCHAIN_VERSION_MISMATCH`，未提供锁 `TOOLCHAIN_VERSION_UNSPECIFIED`。 |
| `verify_rust_source(...)` | 真实调用 `rustc --edition=2021 --crate-type=lib --emit=metadata -F unsafe_code -C overflow-checks=on/off`；`run_tests=True` 时再 `rustc --edition=2021 --test` 并运行测试二进制；PASS 需实际 returncode=0 且至少 1 个测试通过，0 测试记 `FAIL/NO_TESTS_EXECUTED`。 |
| `verify_rust_crate(crate_dir, ...)` | 先拒绝 `build.rs`/proc-macro/不安全源码，再真实调用 `cargo metadata --format-version 1 --locked --offline`、`cargo check --locked --offline`、`cargo test --locked --offline`（同 package/features/target，测试 `--test-threads=1`）；PASS 需三阶段全 0 且至少 1 个测试通过；`overflow_checks` 可显式跑 on/off 两组（经 `RUSTFLAGS=-C overflow-checks=...`）。 |
| `validate_rust_receipt(receipt, *, selection=None)` | PASS/FAIL 回执必须 `training_eligible=False`、tooling 与版本检查均 OK；PASS 必须具备真实成功编译/测试记录与正数 `test_passed`；crate PASS 必须含 metadata/check/test 三阶段；UNKNOWN 必须带原因；与 `Selection.toolchain_version` 不符抛 `BINDING_MISMATCH`。 |
| `bind_rust_row(row, selection, *, verification=None)` / `validate_rust_row(...)` / `validate_rust_batch(...)` | 要求真实 Rust `Selection`（否则 `LANGUAGE_CONFLICT`/`INVALID_SELECTION`）；委托 `profile_binding.bind_row` 生成精确 8 字段 `profile_binding` 并恒置 `training_eligible=False`；可选 `rust_verification` 先经回执校验；批次委托 `validate_batch` 拒绝混合 profile/build 与非 Rust 选择。 |

## 语义差异与显式检查/拒绝

| 情况 | 检查/拒绝 | 行为与证据 |
|---|---|---|
| 注册/选择/解析缺类型表或空表 | `MISSING_TYPE_TABLE` | `rust_profile_description` 原文 `_reject("MISSING_TYPE_TABLE", "Rust rules must declare an explicit type table", ...)`；`validate_rust_type_table` 空表同码；`select_rust` 在 `Registry.select` 之后检查目标行 `"types"`，缺失或空表同码，绝不回落到 Python 或内置猜测。 |
| 类型未命中 | `UNKNOWN_TYPE_REF` | `resolve_rust_type_ref` 原文 `_reject("UNKNOWN_TYPE_REF", "type_ref is not in the Rust type table; no fallback or guessing", type_ref=type_ref, available=sorted(normalized), status=STATUS_UNKNOWN, reason="TYPE_NOT_IN_TABLE")`；例如 `int` 在 `{I32, Outcome}` 表中失败并列出可用项。 |
| 类型域非 Rust / revision 不一致 / 混版 | `PROFILE_MISMATCH` | `validate_rust_type_table` 正则 `rust2021:r([1-9][0-9]*):[^\s]+`；Python 域（如 `python-3.12:r3:int`）即拒绝（`field="domain"`）；同表混 revision 拒绝。 |
| `match` 非 `exact` | `UNSUPPORTED_TYPE_MATCH`（`status=UNKNOWN`） | 首批 Rust profile 只收 exact；`dynamic` 等不猜非空/兼容关系。 |
| 未显式证明 trait（Copy/借用等） | `UNKNOWN_TRAIT`（`status=UNKNOWN`） | `require_rust_trait` 原文 `reason="TRAIT_REQUIRES_COMPILER"`；仅类型表显式 `traits` 可证明，Copy/借用/trait 选择交编译器。 |
| 非 Rust `Selection` / 非 Rust profile | `LANGUAGE_CONFLICT` | `select_rust` 原文 `if selection.language != LANGUAGE: _reject("LANGUAGE_CONFLICT", "select_rust refuses a non-Rust Selection; no fallback", ...)`；即使同 Registry 已注册 Python profile 也不会返回 Python Selection。`bind_rust_row`/`validate_rust_row`/`validate_rust_batch` 同样拒绝非 Rust Selection。 |
| 不安全子集 | `UNSUPPORTED_RUST_CONSTRUCT`（`status=REJECTED`） | `validate_rust_source` 拒绝 `unsafe`、`extern`（FFI）、`proc_macro`、`no_mangle`/`export_name`/`link_section`、`include!`/`include_str!`/`include_bytes!`；`_validate_crate_tree` 拒绝 `build.rs` 与 Cargo `proc-macro = true`；`verify_rust_source` 另以 `-F unsafe_code` 交 rustc 双重禁止。 |
| 非 edition 2021 / 非法构建事实 | `PROFILE_MISMATCH` / `INVALID_FIELD` | `validate_rust_build_evidence` 检查 `edition=="2021"`、`panic in ("unwind","abort")`、`features` 显式去重序列、`overflow_checks` 严格布尔、`cargo_lock` 非空文本、`unsafe/ffi/proc_macro/build_script` 标志不为真；`select_rust` 在 `Registry.select` 之后调用。 |
| 缺失快照/构建证据/目标 | `MISSING_FIELD` / `EVIDENCE_INSUFFICIENT` / `AMBIGUOUS_TARGET` / `TARGET_NOT_FOUND` | 复用 `Registry.select` 语义；`.rs` 扩展名不参与选择，未显式 `build_target` 且多候选时 `AMBIGUOUS_TARGET`；同名异目标分别选择得到不同 `build_digest`，同批 `BATCH_MISMATCH`。 |
| 可执行配置 | `EXECUTABLE_CONFIG` | `build_rust_snapshot` 与 `_detach_rules_mapping` 调用 02a `_no_executable_config`，拒绝 `plugin`/`callable`/`module`/`import_path`/`entry_point`/`adapter_path` 键与可调用值，不执行。 |

错误码统一来自 `data_factory/profile_registry.py::ProfileRegistryError`（`code`/`message`/`details`）。回执状态只用 `PASS`/`FAIL`/`UNKNOWN`；工具/版本类问题为 `UNKNOWN`，业务编译/测试失败为 `FAIL`，不把基础设施失败记成业务负例。

## 工具链实测状态与降级路径

- 本机工具链：`rustc 1.75.0 (82e1608df 2023-12-21) (built from a source tarball)`（`rustc --version`）、`cargo 1.75.0`（`cargo --version`）。语言版本 `language_version="2021"` 与编译器版本 `toolchain_version` 分离；本单测试夹具用 `toolchain_version="rustc 1.75.0"`，实测则动态取宿主版本。
- 真实 `rustc` 校验（有工具链时）：`verify_rust_source` 对含 `checked_add` 与 `#[cfg(test)]` 的临时源码以 `overflow_checks=(True, False)`、`run_tests=True` 运行，实际返回 `PASS`，两个配置的 `compile`、`test_compile`、`test_run` 返回码均为 0，各 `test_passed=1`；不满足的源码实际返回 `FAIL/RUSTC_VERIFICATION_FAILED` 且 stderr 含 rustc error；无测试源码实际返回 `FAIL/NO_TESTS_EXECUTED`。`verify_rust_source` 固定参数原文含 `rustc, "--edition=2021", "--crate-type=lib", "--emit=metadata", "-F", "unsafe_code", "-C", "overflow-checks=" + flag_text`。
- 真实 `cargo` 校验（有工具链时）：在临时离线 crate（先 `cargo generate-lockfile --offline` 生成锁）上运行 `verify_rust_crate`，实际返回 `PASS`，`results` 三阶段 `metadata`/`check`/`test` 返回码均为 0，`test_passed=1`；每条 argv 均含 `--locked` 与 `--offline`。命令原文：`[cargo, "metadata", "--format-version", "1", "--locked", "--offline"]`、`[cargo, "check", "--locked", "--offline", *selectors]`、`[cargo, "test", "--locked", "--offline", *selectors, "--", "--test-threads=1"]`。手动补充探测双溢出配置（`overflow_checks=(True, False)`）也实际返回 `PASS`（metadata + 两组 check/test 共 5 条结果均 0，`test_passed=2`）。
- 降级路径（永不伪造通过）：

| 条件 | 结果 | 记录 |
|---|---|---|
| `rustc`/`cargo` 不存在或显式路径无效 | `probe_rust_tooling` → `status=UNKNOWN`，`reason=TOOLCHAIN_MISSING` | `rustc`/`cargo` 子结果均 `UNKNOWN`；`verify_rust_source`/`verify_rust_crate` 返回 `status=UNKNOWN`、`configs=[]`/`results=[]`，不执行编译或测试。 |
| `--version` 超时 / 启动失败 / 输出不可解析 | `status=UNKNOWN`，`reason=TOOLCHAIN_TIMEOUT` / `TOOLCHAIN_PROBE_FAILED` / `TOOLCHAIN_UNPARSEABLE` | `commands` 保留实际 argv 与截断 stderr；`details` 记录路径/错误。 |
| 未提供 `expected_version` | `status=UNKNOWN`，`reason=TOOLCHAIN_VERSION_UNSPECIFIED`（工具链存在时） | `check_rust_version` 不拿任意版本充当锁定版本。 |
| 版本不符 | `status=UNKNOWN`，`reason=TOOLCHAIN_VERSION_MISMATCH` | 详情记录 `expected`、`actual`（含完整版本输出）、`numeric_version` 与 `expected_numeric`；`verify_*` 不进入编译阶段，`configs/results` 为空。 |
| `cargo` 缺锁/锁过期/check/test 失败 | `status=FAIL`，`reason=CARGO_METADATA_FAILED` / `CARGO_CHECK_FAILED` / `CARGO_TEST_FAILED` | 保留每条 `argv`/`returncode`/截断 stdout·stderr；不把 check 成功当测试通过。 |
| 0 个测试被执行 | `status=FAIL`，`reason=NO_TESTS_EXECUTED` | `rustc --test` 与 `cargo test` 都解析 `test result: ... N passed`，`N<1` 记 FAIL。 |

## 逐行绑定与不变式

- `bind_rust_row` 先校验 `selection` 是真实 `Selection` 且 `selection.language=="Rust"`，再调用 `profile_binding.bind_row(row, selection)`；`profile_binding.py::bind_row` 原文 `bound["training_eligible"] = False`，并写入精确 8 字段 `profile_binding`（`selection_digest/profile_ref/profile_id/revision/rules_digest/build_digest/scope_ref/build_ref`）。
- 输入行不原地修改；已有 `profile_binding` 一致则保留，不一致 `BINDING_CONFLICT`（不静默覆盖）；任一字段篡改/缺失/类型不符 `BINDING_MISMATCH`/`MISSING_BINDING`；缺 `profile_binding` 的行 `MISSING_BINDING`；`training_eligible` 非精确 `False`（`True`/`0`/缺失）`BINDING_MISMATCH`。
- `validate_rust_batch` 委托 `validate_batch`/`assert_same_batch`：同 `Selection` 多行通过；混合 `build_digest` 等多版本批 `BATCH_MISMATCH`（带 `index`/`row_index`/`changed`）；任一 `selections` 非 Rust（如 Python `Selection`）`LANGUAGE_CONFLICT`（带 `row_index`）。
- 可选 `rust_verification` 只有在 `validate_rust_receipt` 通过后才随 `bind_rust_row` 写入；UNKNOWN 降级回执（带原因）可绑定，伪造 PASS（无工具链/版本不匹配/无成功命令/0 测试）`INVALID_RECEIPT`，与 `Selection.toolchain_version` 不符 `BINDING_MISMATCH`。
- `Selection.to_dict()` 与所有回执均 `training_eligible=False`；`verify_*` 回执另带 `formal_export=False`；不写正式导出、不产生可训练记录。

## 验收数据（定向，按本单口径）

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p1_rust_adapter` | `Ran 10 tests`，`OK`（本机含真实 rustc/cargo 路径，耗时约 1.8s） |
| `.venv-df/bin/python -O -B -m unittest tests.test_p1_rust_adapter` | `Ran 10 tests`，`OK`（约 1.9s） |
| `.venv-df/bin/python -B -m unittest tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections` | `Ran 27 tests`，`OK`（约 0.15s） |
| `.venv-df/bin/python -O -B -m unittest tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections` | `Ran 27 tests`，`OK`（约 0.31s） |

- 本单**没有运行**全量套件（常模 460 项、`-O` 460 项）、D1/D2（D1 10/10、D2 6/6）与冻结审计；以上只有定向结果，不冒充全量验收完成。合入前仍须按 AGENTS.md 跑全量双模与 D1/D2。
- 定向测试在本机工具链存在分支真正调用了 `rustc`/`cargo`（见“工具链实测状态与降级路径”）；在无工具链主机上同一测试会走显式 `UNKNOWN` 分支并断言不等于 `PASS`，不是跳过。
- 自查（不修改既有文件）：`git diff --stat` 为空；`git status --short` 中本单新增仅 `data_factory/language_adapters/rust.py`、`tests/test_p1_rust_adapter.py`、`reports/data_factory/P1_RS_ADAPTER_20261229.md`（其余未跟踪文件为并行任务/既有产物，本单未触碰）。`rust.py` 中无 `flatten`/`from_iterable` 试点名；唯一 `chain` 子串命中是 `Selection` 既有字段 `toolchain_version`（`checked.get("expected") != selection.toolchain_version`），非试点函数名。未读 `.env`/密钥、未调用教师 API、未执行 `git add`/`commit`/`push`。

## 对 BIR/BCS 机制的改动

**无。** 未改动冻结 BIR v0.2、BCS v0.1、Primitive v0.2、lw 0.1，未向封闭 wire 增加字段；未改 `data_factory/scorer.py`、Validator、coverage 口径、认证或正式数据准入标准。`profile_binding`/`rust_verification` 仅为工厂内部旁表，`training_eligible=false` 恒定；正式导出保持关闭，不产生可训练记录。无真实模型/教师 API 调用，无网络调用。

## 测试改动清单

- **新增**：`tests/test_p1_rust_adapter.py`，10 项离线定向测试（常模与 `-O` 均 OK）。
  - 覆盖：`rust_profile_description`/`register_rust_profile` 零默认与规则身份/原始字节摘要/重复键/非有限数拒绝；显式 `rules` 覆盖与重复注册；类型表缺失/空表/非 Rust 域/revision 混版/`match=dynamic` 拒绝；`resolve_rust_type_ref` 未命中 `UNKNOWN_TYPE_REF` 与 `require_rust_trait` `UNKNOWN_TRAIT`；受信快照缺项/缺 blob/无成员/无证据/歧义目标/缺目标拒绝与同名异目标混批 `BATCH_MISMATCH`；`select_rust` 拒绝 Python 目标（即使同时注册 Python profile 也不回落）；禁用源码/构建事实拒绝；逐行绑定 8 字段/篡改/缺失/`training_eligible` 非 false/已有绑定冲突/批次混版；隔离进程阻断 `behavior_proto` 导入且可执行配置不执行；工具链缺失与版本不符降级 `UNKNOWN`；真实 rustc 编译/测试双溢出配置 PASS、编译错误 FAIL、0 测试 FAIL；真实离线 cargo metadata/check/test PASS、缺锁 FAIL、`build.rs`/proc-macro 拒绝；回执防伪与 `Selection` 版本绑定校验。
- **修改/跳过/放宽**：无。未修改、跳过、删除或放宽任何既有测试；`tests/test_p0_02a_profile_registry.py`、`test_p0_02b_python_adapter_binding.py`、`test_p0_02c_four_rejections.py`、`test_p0_01b_golden_replay.py` 均未改，02b/02c 回归按原断言通过。
- 新测试中真实工具链分支是条件执行（有则真实调用并断言 PASS/FAIL，无则断言显式 `UNKNOWN` 降级），没有 `skip` 或放宽断言。

## 未覆盖项与边界

- 未接任何生产路径：`lightweight.py`、`eight_views.py`、`protocol_assembly.py`、`language_view.py`、`behavior_proto/` 均未改；本单是 P1 备料适配器与逐行绑定旁路，不开放新语言 strict 后端或正式导出。
- 未新增 `configs/language_profiles/rust-edition2021-safe.json`（三文件限制）；默认基线在 `rust.py::_baseline_rules` 中，显式 `rules`/`rules_path` 优先；如后续落地配置，`DEFAULT_RULES_PATH` 会自动优先读取。
- `verify_rust_crate` 只以 cargo 退出码与 `test result` 通过数判定，未进一步解析 cargo metadata JSON 的包/目标/特性图，也未把 cargo JSON 诊断分类到业务/基础设施细因（原始 stdout/stderr 已截断记录 2000 字符）；`cargo check`/`test` 使用同 package/features/target 与 `--locked --offline`，不自动下载工具链或依赖。
- 真实执行发生在系统临时目录（`tempfile.TemporaryDirectory`，可用 `temp_root` 指定）；本单不提供操作系统级沙箱隔离。运行不可信候选测试前仍应放入受控隔离环境。
- 不安全构造扫描为保守词法拒绝（不区分注释/字符串）；宁可拒绝合法注释中的 `unsafe` 等词，也不放过真实不安全代码。`rustc` 另以 `-F unsafe_code` 强制拒绝 unsafe。
- `verify_rust_crate` 的 `overflow_checks` 通过 `RUSTFLAGS=-C overflow-checks=...` 实现双配置；不修改项目 `Cargo.toml`。`rustc`/`cargo` 仅支持显式路径或 `PATH` 查找，不读取仓库 `plugin`/回调。
- 按本单口径未跑全量双模、D1/D2 与冻结审计；定向结果不冒充全量结果。

## 边界声明

- 只新增 `data_factory/language_adapters/rust.py`、`tests/test_p1_rust_adapter.py`、`reports/data_factory/P1_RS_ADAPTER_20261229.md` 三个文件；未改既有代码/测试/配置/`TODO.md`（含 `python.py`、`lightweight.py`、`profile_binding.py`、`profile_registry.py`）；未执行 `git add`/`commit`/`push`。
- 未读取 `.env`/密钥；未调用真实教师/模型 API；无网络调用；`training_eligible=false`，正式导出关闭，冻结不动。
- 本单未声称用户已确认任何未确认事项。
