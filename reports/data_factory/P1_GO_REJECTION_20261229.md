# P1-01c Go 拒绝测试（2026-12-29）

## 结论（先行）

- **拒绝/负例测试已系统化落地**：新增 `tests/test_p1_go_rejection.py`（31 项，8 个测试类）与 `data_factory/language_adapters/go.py` 最小缺陷修复；所有负例均以显式拒绝（`ProfileRegistryError`）、`FAIL` 或 `UNKNOWN` 结束，**无任何伪造 PASS，也无任何语言回落**。正向对照在真实 `go1.22.2` 下为 `PASS/GO_TEST_PASSED`。
- **验收通过（定向双模，不跑全量）**：
  - 常模：`.venv-df/bin/python -B -m unittest tests.test_p1_go_rejection tests.test_p1_go_adapter -v` → `Ran 59 tests in 29.616s` → `OK`（本单 31 + Go 适配器 28）。
  - `-O` 模：`.venv-df/bin/python -B -O -m unittest tests.test_p1_go_rejection tests.test_p1_go_adapter -v` → `Ran 59 tests in 29.955s` → `OK`。
  - 本单单独常模：`.venv-df/bin/python -B -m unittest tests.test_p1_go_rejection -q` → `Ran 31 tests in 18.397s` → `OK`。
- **发现并最小修复 8 类适配器真缺陷**（全部只在 `data_factory/language_adapters/go.py` 内）：lone surrogate 未捕获 `UnicodeEncodeError`；`NaN/Inf` timeout 未捕获 `ValueError/OverflowError`；空/空白/NUL 源码未显式拒绝；超大源码、过多文件、超长文件名未设界（2MB 合法 Go 文件可 `PASS`，超长文件名抛未捕获 `OSError`）；`.hidden.go`/`_ignored.go`/`..go` 被 Go 静默忽略导致坏文件+好测试仍 `PASS`；源码声明包名与 `package` 参数不符仍 `PASS`；类型表 `nullable="false"`/`traits="abc"` 被静默强转；规则文件超大/过深未设界。详见下文。
- **永不回落其他语言**：Go 规则路径指向 Python 规则抛 `GO_TYPE_TABLE_MISSING`；Python 专属类型名（`str`/`float`/`list`/`dict`/`bytes`/`object`/`None` 等）抛 `GO_TYPE_UNKNOWN`；同一 Registry 注册 Python+Go 时选 Python 目标抛 `LANGUAGE_CONFLICT`；Go 绑定拒绝 Python `Selection`（`PROFILE_MISMATCH`）；空 Registry 选 Go 抛 `UNREGISTERED_PROFILE`；未知语义主题/规则抛 `GO_RULE_UNKNOWN`。
- **边界**：本单为定向验收，未跑全量 460 项、D1/D2 与冻结审计；不使用真实教师 API、不联网、不读 `.env`/密钥；`training_eligible=false` 保持，正式导出关闭，冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1 未动；未执行 `git add`/`commit`/`push`。

## 依据

- 任务书（TODO P1-01c Go 拒绝测试）：要求系统化拒绝/负例测试，覆盖错误代码、类型错误、版本不符、工具链缺失模拟、非法输入（空/超大/编码异常）、语义差异清单拒绝项；全部须显式拒绝或 `UNKNOWN`，永不伪造 `PASS`、永不回落其他语言。
- `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §4.1 Go 原文：`「Go，首选 go.mod 指定的 1.22+ 单版本，锁 toolchain、GOOS、GOARCH、tags、模块图」`；隔离条件原文：`「CGO、未锁 replace、build tags 未定、跨 goroutine 生命周期不明、目标不可运行」`。
- 同提案 §2.2 Go 列与 Go 专节 GO1–GO6 表：`GO1 map 查找`（缺键/已存零值/comma-ok）、`GO2 slice 写回`（cap 与共享底层）、`GO3 typed nil`、`GO4 defer 与首错`（LIFO/注册时求值/首错/关闭一次）、`GO5 确定顺序`（map 遍历顺序未指定，须显式排序并多插入序验证）、`GO6 构建标签`（绑定目标 tags，禁止写死平台值）。
- 适配器实现与契约：`data_factory/language_adapters/go.py`（`go_profile_description` / `register_go_profile` / `select_go` / `describe_go_type` / `check_go_*` / `evaluate_go_semantics` / `probe_go_toolchain` / `verify_go_package` / `bind_go_row` / `validate_go_row_binding` / `validate_go_batch`）、`data_factory/profile_registry.py`、`data_factory/profile_binding.py`、`data_factory/language_adapters/python.py`（仿照接口）。
- 本机真实工具链：`command -v go` → `/usr/bin/go`（`readlink -f` → `/usr/lib/go-1.22/bin/go`）；`go version` 原文：`go version go1.22.2 linux/amd64`。真实编译/类型/逻辑负例使用该 Go 1.22.2；工具链缺失/不可读/超时/版本不符同时用注入 fake `go` 与 mock 覆盖。

## 改动清单

本单只改三文件（其余并行 P1 工作或既有未跟踪文件未触碰）：

1. `data_factory/language_adapters/go.py`（已有文件，最小修复）：新增源码/规则大小与深度上限及显式参数、源码编码/NUL/空内容校验、Go 忽略文件名拒绝、有限 timeout 校验、包名声明校验、类型表条目严格类型校验。未改 BIR/BCS/lw/Validator/Scorer/coverage，未改其他语言适配器。
2. `tests/test_p1_go_rejection.py`（新增，31 项）：8 个测试类，离线确定性；真实 `go test` 仅用于编译/类型/逻辑负例与版本不符探测，fake `go` 仅作子进程/降级边界夹具；断言只用 `self.assert*`（`-O` 安全），无 `behavior_proto` 导入、无网络。
3. `reports/data_factory/P1_GO_REJECTION_20261229.md`（本报告，新增）。

未修改任何既有测试、配置、`TODO.md`、审批报告或历史报告；未执行 `git add`/`commit`/`push`。

## 适配器缺陷与最小修复

以下均为拒绝测试期间实测的适配器真缺陷；修复只在 `data_factory/language_adapters/go.py` 内，未触碰其他文件。

| # | 缺陷与修复前实测 | 最小修复（符号 + 关键原文） | 覆盖测试 |
|---|---|---|---|
| 1 | 源码含 lone surrogate（`"\ud800"`）：`verify_go_package` 在已验证工具链下 `write_text(..., encoding="utf-8")` 抛未捕获 `UnicodeEncodeError`，不是显式拒绝/UNKNOWN | `_validate_go_sources` 新增 `try: encoded = content.encode("utf-8") except UnicodeEncodeError: _reject("INVALID_FIELD", "Go source is not valid UTF-8 text", ...)` | `test_encoding_anomalies_rejected` |
| 2 | `timeout=float("nan")` / `float("inf")` 原校验只查 `timeout <= 0`，随后 `subprocess.run` 抛未捕获 `ValueError: cannot convert float NaN to integer` / `OverflowError` | 新增 `_require_positive_finite_timeout`：`not math.isfinite(timeout)` → `_reject("INVALID_FIELD", "timeout must be a positive finite number", field="timeout")`；`probe_go_toolchain` 与 `verify_go_package` 共用 | `test_nonfinite_and_invalid_timeouts_rejected` |
| 3 | 空/空白/NUL 源码原实现直接写临时目录交给 Go 编译器（实测返回 `GO_TEST_FAILED`，不是适配器显式拒绝） | `_validate_go_sources` 显式拒绝：`"\x00" in content` → `"Go source contains NUL bytes"`；`not content.strip()` → `"Go source content must be nonempty"`；均为 `INVALID_FIELD` | `test_empty_and_invalid_source_inputs_rejected`、`test_encoding_anomalies_rejected` |
| 4 | 2MB 合法 Go 源码 + `TestAdd` 实测返回 `PASS/GO_TEST_PASSED`；超长文件名（300 字符）`write_text` 抛未捕获 `OSError [Errno 36]` | 新增默认值/显式参数：`DEFAULT_MAX_SOURCE_BYTES = 262144`、`DEFAULT_MAX_TOTAL_SOURCE_BYTES = 1048576`、`DEFAULT_MAX_SOURCE_FILES = 64`、`DEFAULT_MAX_FILENAME_BYTES = 128`；`verify_go_package(..., max_source_bytes=None, max_total_source_bytes=None, max_source_files=None, max_filename_bytes=None)` 透传 `_validate_go_sources`；`_positive_limit` 拒绝 `0/-1/True/str` 限值 | `test_oversized_and_filename_limits_rejected` |
| 5 | `_GO_FILE` 原正则 `r"[A-Za-z0-9_.\-]+\.go\Z"` 允许 `.bad.go`/`_ignored.go`/`..go`；Go 工具忽略 `.`/`_` 开头文件，实测 `.bad.go`（非法 Go）+ 合法 `add_test.go` 仍 `PASS` | `_GO_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]*\.go\Z")`，要求首字符字母数字，拒绝 Go 会忽略的文件名；`_validate_go_sources` 拒绝时原文 `"Go source filename must be a compiled root-level .go file"` | `test_oversized_and_filename_limits_rejected` |
| 6 | 请求 `package="fixture"`、源码声明 `package other`（含测试文件同为 `other`）实测返回 `PASS/GO_TEST_PASSED`，`package` 参数未被核对 | 新增 `_declared_go_package`（跳过前导空白/`//`/`/* */` 注释后读取 `package <id>`）；`verify_go_package` 发现声明包名不在 `{package}`（`_test.go` 额外允许 `package + "_test"` 外部测试包）时 `_reject("GO_PACKAGE_MISMATCH", "Go source package differs from the verified package", ...)` | `test_wrong_package_clause_rejected_and_external_test_allowed` |
| 7 | 类型表条目 `nullable="false"` 被 `bool(...)` 强转为 `True`、`traits="abc"` 被 `list(...)` 拆成字符；错误类型未拒绝 | 新增 `_validate_type_entry`：`nullable` 必须严格 bool（`type(nullable) is not bool` → `"go type nullable must be boolean"`）；`traits` 必须为非字符串序列、元素为非空 str 且去重（`"go type traits must be distinct nonempty text"`）；`domain` 必须非空 str。`_validate_go_rule_tables` 与 `describe_go_type` 共用 | `test_type_table_entry_type_errors_and_unknown_python_names` |
| 8 | 2MB 合法规则 JSON（额外 `blob`）与 400 层嵌套额外字段原实现均被接受并注册 `go-1.22` | 新增 `DEFAULT_MAX_RULES_BYTES = 1048576`、`DEFAULT_MAX_RULES_DEPTH = 32`；`_validate_json_depth` 迭代检查（`"go rules nesting is too deep"`）；`_read_go_rules` 校验原始字节 `"go rules file exceeds byte limit"`；`max_rules_bytes`/`max_rules_depth` 透传到 `load_go_rules`/`go_profile_description`/`register_go_profile`/`describe_go_type`/`evaluate_go_semantics` | `test_oversized_deep_and_malformed_rules_rejected` |

- 新增显式错误码：`GO_PACKAGE_MISMATCH`（`verify_go_package`）。其余修复复用既有 `INVALID_FIELD` / `MISSING_FIELD` / `GO_RULE_UNKNOWN` 等码，未放宽任何既有错误码或断言。
- 已按 AGENTS「历史报告只追加、不重写」：既有 `reports/data_factory/P1_GO_ADAPTER_20261229.md` 未改写；本报告单独记录 P1-01c 的拒绝测试与缺陷修复。
- 所有体积/深度阈值都有显式常量默认值和可选参数（缺失走默认），未写死路径/端口；源码大小、总大小、文件数、文件名长度、规则大小、规则深度均可在调用处覆盖。

## 拒绝/负例覆盖矩阵

### 1. 错误代码与真实 Go 编译/测试负例

| 测试（`tests/test_p1_go_rejection.py`） | 构造 / 输入 | 期望与实际结果 |
|---|---|---|
| `GoWrongCodeRejectionTests::test_real_go_wrong_code_type_and_logic_never_pass` | 真实 `go1.22.2`：正例 `Add(2,3)==5`；语法错误；`a + "bad"` 类型错误；未定义标识符；断言期望错误值 | 正例 `PASS/GO_TEST_PASSED`；语法/类型/未定义均 `FAIL/GO_COMPILE_FAILED`；逻辑错 `FAIL/GO_TEST_FAILED`；所有负例 `passed is False` |
| `GoWrongCodeRejectionTests::test_fake_go_requires_exact_pass_event_to_pass` | fake `go`：退出 0 无 `TestAdd` pass 事件；`pass` 事件 `TestOther`；fail 事件但 rc=0；垃圾 JSON；pass 事件但 rc=1；`build-fail`；fail rc=1；合法 pass | 前四者 `UNKNOWN/GO_TEST_RESULT_UNVERIFIED`；rc=1 的 pass 仍 `FAIL/GO_TEST_FAILED`；build-fail → `GO_COMPILE_FAILED`；fail → `GO_TEST_FAILED`；仅显式 `TestAdd` pass 且 rc=0 才 `PASS` |
| `GoWrongCodeRejectionTests::test_wrong_package_clause_rejected_and_external_test_allowed` | 声明 `package other` 对 `package="fixture"`；`_test.go` 外部 `package fixture_test`；注释后 `package fixture`；非 `_test.go` 写 `package fixture_test` | 前者与最后者 `GO_PACKAGE_MISMATCH`（且 fake 工具链日志不存在，未运行 `go test`）；允许项在缺失工具链下仅 `UNKNOWN/GO_TOOLCHAIN_MISSING` |

### 2. 类型错误

| 测试 | 构造 / 输入 | 期望与实际结果 |
|---|---|---|
| `GoTypeErrorRejectionTests::test_build_target_type_errors_rejected` | `goos=123/空/带空格`、`build_tags="tag"/[1]/重复/空项/带空格`、`cgo_enabled=1/"false"/True`、`replace_locked=1/False`、`toolchain_version=122`、`language_version=1.22/True/"1.22.5"`、必需字段为 `None`、目标非映射 | 类型错 `INVALID_FIELD`；CGO `GO_CGO_UNSUPPORTED`；未锁 replace `GO_UNLOCKED_REPLACE`；缺字段 `MISSING_FIELD` |
| `GoTypeErrorRejectionTests::test_semantic_fact_type_errors_return_unknown` | GO1–GO6 事实给 `1`/`"false"`/`"yes"`/`True` 当 close_count/字符串当 tags 等；各 checker 不传事实 | 类型不合规 `UNKNOWN/GO_FACT_INVALID`；缺失 `UNKNOWN/GO_FACT_MISSING`；永不 `PASS` |
| `GoTypeErrorRejectionTests::test_type_table_entry_type_errors_and_unknown_python_names` | 自定义规则条目 `nullable="false"/1/None`、`traits="abc"/[1]/重复/空/{}`、`domain="" /1/缺`；Python 专属类型名；非法 `type_name` | 条目错 `INVALID_FIELD`（外部规则文件加载与 `describe_go_type` 均拒绝）；`str/float/list/dict/tuple/bytes/object/None/Int32/BOOL` → `GO_TYPE_UNKNOWN`；非法类型名 `INVALID_FIELD` |

### 3. 版本不符

| 测试 | 构造 / 输入 | 期望与实际结果 |
|---|---|---|
| `GoVersionMismatchRejectionTests::test_real_go_version_mismatch_degrades_unknown_without_test` | 真实 `/usr/bin/go`（`go1.22.2`）探测锁定 `go1.22.99`；用不匹配 `toolchain_version` 调 `verify_go_package` | probe `UNKNOWN/GO_TOOLCHAIN_VERSION_MISMATCH`（`available=True`、`verified=False`、记录 expected/actual、`"refusing to compile or test"`）；verify `UNKNOWN`、`command=()`、`event_count=0`、`passed=False` |
| `GoVersionMismatchRejectionTests::test_build_target_rules_and_fake_version_mismatch_rejected` | 构建目标 `go1.23.0/go1.220/go1.2/1.22.5`；`go1.22.5 ` 带空格；快照 `language_version=1.23`；规则 `language=Python/Rust`、`language_version=1.23/1.22`；fake `go` 输出 `go1.23.0` | 前缀不符 `GO_TOOLCHAIN_MISMATCH`；带空格 `INVALID_FIELD`；快照/规则版本或语言不符 `PROFILE_MISMATCH`；fake 版本不符 `UNKNOWN/GO_TOOLCHAIN_VERSION_MISMATCH`，`command=()`、fake 日志不存在 |
| `GoVersionMismatchRejectionTests::test_identity_revision_and_registration_rejections` | 缺/空 `id`、带空格 `id`、缺 `revision`、`0/-1/True/"1"/1.0`；重复注册；空 Registry 选择；目标 revision=2 未注册；非法 `capabilities` | `MISSING_FIELD` / `INVALID_FIELD` / `INVALID_REVISION` / `DUPLICATE_PROFILE` / `UNREGISTERED_PROFILE` / `INVALID_PROFILE` |

### 4. 工具链缺失模拟

| 测试 | 构造 / 输入 | 期望与实际结果 |
|---|---|---|
| `GoToolchainMissingRejectionTests::test_missing_toolchain_paths_degrade_unknown_without_compile` | `go_binary="/nonexistent/p1-go-toolchain"`；`mock shutil.which→None`；`env_path=""`；空目录 `env_path`；verify 用不存在二进制 | 全部 `UNKNOWN/GO_TOOLCHAIN_MISSING`，`available=False`、`verified=False`，reason 含 `"no compile or test was run"`；verify `command=()`、`event_count=0`、`passed=False` |
| `GoToolchainMissingRejectionTests::test_unreadable_nonzero_timeout_and_unrunnable_probe_degrade` | fake `go` 输出非版本行；版本命令 exit 2；版本命令 sleep（`timeout=0.05`）；非可执行文件；mock `subprocess.run` 抛 `OSError` | `GO_TOOLCHAIN_UNREADABLE` / `GO_TOOLCHAIN_UNRUNNABLE` / `GO_TOOLCHAIN_TIMEOUT` / `GO_TOOLCHAIN_UNRUNNABLE`，均为 `UNKNOWN`、`verified=False` |
| `GoToolchainMissingRejectionTests::test_test_execution_timeout_and_unrunnable_degrade_unknown` | fake `go` 版本正常但 `go test` sleep（`timeout=0.05`）；mock 第一次版本成功、第二次 `OSError` | `UNKNOWN/GO_TEST_TIMEOUT`、`UNKNOWN/GO_TEST_UNRUNNABLE`；`passed=False`、`event_count=0` |
| `GoToolchainMissingRejectionTests::test_invalid_toolchain_arguments_rejected` | `expected_version="" / " go1.22.5" / 123 / None`；`go_binary="" / " go" / 123`；`env_path=123`；verify 传 `go_binary=123`/`env_path=123` | 全部 `INVALID_FIELD` |

### 5. 非法输入（空 / 超大 / 编码异常 / 规则结构）

| 测试 | 构造 / 输入 | 期望与实际结果 |
|---|---|---|
| `GoIllegalInputRejectionTests::test_empty_and_invalid_source_inputs_rejected` | `files={}`/`None`/`[]`/字符串；内容 `""`/空白；`package="" / 带空格 / bad-name / 123 / None`；`test_name="" / Add / 带空格 / 123 / None` | 全部 `INVALID_FIELD` |
| `GoIllegalInputRejectionTests::test_oversized_and_filename_limits_rejected` | 超过 `DEFAULT_MAX_SOURCE_BYTES`；显式小限值；恰好等于限值；超总字节限值；超 64 文件；文件名超 128 字节；`x.txt`/`sub/x.go`/`../x.go`/`x.go/..`/`.hidden.go`/`_ignored.go`/`..go`/`-flag.go`/NUL 文件名/非 ASCII 文件名/空文件名；隐藏坏文件+合法测试；非法限值 `0/-1/True/"10"` | 超限/非法文件名/隐藏文件组合均 `INVALID_FIELD`；恰好等于单文件限值通过校验并在缺工具链时 `UNKNOWN/GO_TOOLCHAIN_MISSING`（不伪造 `PASS`）；非法限值 `INVALID_FIELD` |
| `GoIllegalInputRejectionTests::test_encoding_anomalies_rejected` | 源码含 NUL / lone surrogate `"\ud800"` / bytes / None / 123；规则文件空 / 非法 UTF-8 `b"\xff\xfe\x00"` / surrogatepass 字节 / 坏 JSON | 全部 `INVALID_FIELD`；无未捕获 `UnicodeEncodeError` |
| `GoIllegalInputRejectionTests::test_rules_structural_and_json_anomalies_rejected` | 缺规则文件；目录；`rules_path=123`；重复键；`NaN`/`Infinity`；JSON 列表；缺/空/列表 `types`；坏类型条目；缺/空/列表 `semantics`；缺 `GO4`；缺/列表 `toolchain` | `MISSING_FIELD` / `INVALID_FIELD` / `GO_TYPE_TABLE_MISSING` / `GO_RULE_TABLE_MISSING` / `GO_RULE_UNKNOWN` 按语义精确命中 |
| `GoIllegalInputRejectionTests::test_oversized_deep_and_malformed_rules_rejected` | 规则 >1MiB；显式 `max_rules_bytes=64`；嵌套 >32 层；循环引用；空白/BOM/NUL/`-Infinity`/数字/字符串/`null`/65536 个 `[`；非法规则限值 | 全部 `INVALID_FIELD`；超大详情含 `limit`/`actual` |
| `GoIllegalInputRejectionTests::test_nonfinite_and_invalid_timeouts_rejected` | `timeout=0/-1/True/False/"10"/None/NaN/Inf/-Inf`（probe 与 verify） | 全部 `INVALID_FIELD`；无未捕获 `ValueError`/`OverflowError` |

### 6. 语义差异清单拒绝项（GO1–GO6）

- `GoSemanticDifferenceRejectionTests` 逐项覆盖 GO1–GO6 的全部拒绝码与证据不足 `UNKNOWN` 分支，并验证 `evaluate_go_semantics` 聚合时 **`REJECT` 优先于 `UNKNOWN`、且从不把缺失/未知事实合并成 `PASS`**。完整码表见下节。

### 7. 永不回落其他语言、绑定与批次拒绝

| 测试 | 构造 / 输入 | 期望与实际结果 |
|---|---|---|
| `GoNoOtherLanguageFallbackTests::test_go_rules_and_types_never_fall_back_to_python` | 指向 `behavior_proto/data/python-3.12.json`；`language="Python"/"Rust"/"Java"/"TypeScript"`；Python 专属事实主题；未知 Go 类型 | Python 规则抛 `GO_TYPE_TABLE_MISSING`（注册、加载、描述均同）；语言不符 `PROFILE_MISMATCH`；未知事实主题 `GO_RULE_UNKNOWN`；未知类型 `GO_TYPE_UNKNOWN` |
| `GoNoOtherLanguageFallbackTests::test_select_and_bind_never_return_or_accept_python_selection` | 同 Registry 注册 Python+Go，选 Python 目标；Go 目标显式请求 `Python`；空 Registry；Go 目标冒用 `language=Python`；用 Python `Selection` 调 `bind_go_row`/`validate_go_row_binding`；把 Selection 转成 dict | `LANGUAGE_CONFLICT` / `UNREGISTERED_PROFILE` / `PROFILE_MISMATCH` / `INVALID_SELECTION`，不返回/不接受非 Go Selection |
| `GoNoOtherLanguageFallbackTests::test_go_selected_rows_stay_false_training_and_non_go_never_passes` | 已有 `training_eligible=True` 的行绑定 Go | 绑定后恒为 `False`，`cgo_enabled=False`、`replace_locked=True`，`Selection.to_dict()["training_eligible"] is False` |
| `GoBindingRejectionTests::test_select_go_rejects_missing_ambiguous_and_incomplete_targets` | 缺 `build_target`、未知目标、`paths=[]`、`evidence_refs=[]`、缺 blob、同名两目标、缺快照字段、非映射快照、可执行配置 | `MISSING_FIELD` / `TARGET_NOT_FOUND` / `EVIDENCE_INSUFFICIENT` / `AMBIGUOUS_TARGET` / `EXECUTABLE_CONFIG` |
| `GoBindingRejectionTests::test_row_and_batch_binding_rejections` | 非映射行、原始 dict Selection、伪造 `profile_id`、非 Go Selection、缺目标、缺快照字段、冲突 `go_evidence`、缺 `go_evidence`、`training_eligible=True`、逐字段篡改 `go_evidence`、多余字段、空批、Selections 数不符、dict Selection、混构建批、同批 tags 篡改 | `INVALID_ROW` / `INVALID_SELECTION` / `PROFILE_MISMATCH` / `TARGET_NOT_FOUND` / `MISSING_FIELD` / `BINDING_CONFLICT` / `MISSING_BINDING` / `BINDING_MISMATCH` / `GO_BINDING_MISMATCH` / `INVALID_BATCH` / `BATCH_MISMATCH`；批错误带 `row_index` |

### GO1–GO6 语义差异拒绝码表（实测）

| 规则 | 拒绝输入（`status="REJECT"` 与码） | 证据不足/类型错（`status="UNKNOWN"`） | 正向对照 |
|---|---|---|---|
| `GO1_map_lookup` | `uses_zero_value_for_existence=True` → `GO1_ZERO_VALUE_EXISTENCE`；`has_comma_ok=False` → `GO1_COMMA_OK_MISSING` | 缺事实 → `GO_FACT_MISSING`；非 bool → `GO_FACT_INVALID` | `PASS/GO1_OK` |
| `GO2_slice_writeback` | 不保留底层别名 → `GO2_SLICE_ALIAS_LOST`；未考虑 cap → `GO2_CAPACITY_UNCHECKED`；长度与共享效果未分开 → `GO2_LENGTH_SHARING_CONFLATED` | 缺事实 → `GO_FACT_MISSING`；非 bool → `GO_FACT_INVALID` | `PASS/GO2_OK` |
| `GO3_typed_nil` | 把底层 nil 指针折叠成 nil interface → `GO3_TYPED_NIL_COLLAPSED` | 动态类型证据 false → `GO3_DYNAMIC_TYPE_UNVERIFIED`；缺事实 → `GO_FACT_MISSING` | `PASS/GO3_OK` |
| `GO4_defer_first_error` | `defer_order != "LIFO"` → `GO4_DEFER_ORDER`；参数未注册时求值 → `GO4_DEFER_ARGS`；未保留首错 → `GO4_ERROR_PREFIX`；`close_count != 1`（0 或 2）→ `GO4_CLOSE_COUNT` | 缺 `close_count` → `GO_FACT_MISSING`；`close_count=True`（bool 非 int）→ `GO_FACT_INVALID` | `PASS/GO4_OK` |
| `GO5_deterministic_order` | 依赖 map 遍历序（无论是否有顺序义务）→ `GO5_MAP_ORDER_ASSUMED`；有顺序义务但无显式排序 → `GO5_SORT_REQUIRED` | 仅单插入序 → `GO5_INSERTION_ORDERS_UNVERIFIED`；缺事实 → `GO_FACT_MISSING` | `PASS/GO5_OK`；无顺序义务且不依赖遍历序 → `PASS/GO5_NO_ORDER_OBLIGATION` |
| `GO6_build_tags` | 写死平台值绕过目标 → `GO6_PLATFORM_BYPASS`；绑定 tags 与目标 tags 集合不一致 → `GO6_TAG_MISMATCH` | tags 缺失 → `GO_FACT_MISSING`；tags 非序列/含非文本或空项、`hardcoded_platform_value` 非 bool → `GO_FACT_INVALID` | `PASS/GO6_OK` |

聚合语义（`GoSemanticDifferenceRejectionTests::test_evaluate_go_semantics_reject_and_unknown_precedence`）：

- 全部六条事实合法且全选 → `PASS/GO_SEMANTICS_OK`（唯一正向对照，`checked=6`、`unchecked=[]`）。
- 空 facts → `UNKNOWN/GO_FACT_MISSING`；缺规则事实 → `UNKNOWN/GO_FACT_MISSING`；事实非映射/多余键 → `UNKNOWN/GO_FACT_INVALID`。
- 同时出现 `GO3` 未知与 `GO5` 拒绝 → `status="REJECT"`、`code="GO5_MAP_ORDER_ASSUMED"`；再叠加 `GO1` 拒绝 → `REJECT/GO1_ZERO_VALUE_EXISTENCE`（拒绝优先且按规则顺序取首个拒绝）。
- 未知规则 ID/事实主题 → `GO_RULE_UNKNOWN`；`rules=[]`、`rules="GO1_map_lookup"`、facts 非映射 → `INVALID_FIELD`。
- 自定义规则表新增无检查器的 `GO9_unknown` 并在 facts 提供事实 → `GO_RULE_UNKNOWN`（`"no checker for go semantic rule"`），绝不 `PASS`；`required_facts=[]` 的畸形规则 → `INVALID_FIELD`。
- 规则子集只选 `GO1` 且提供事实 → `PASS`，`unchecked` 明确列出其余五条；只选 `GO1` 但 facts 未提供 → `UNKNOWN/GO_FACT_MISSING`，`checked` 仍列出所选规则。
- 提案 §4.1 的跨 goroutine 生命周期不明没有在 GO1–GO6 规则表中建模；任何未建模语义主题都会以 `GO_RULE_UNKNOWN` 拒绝，不猜测、不回落其他语言规则。

## 验收数据（定向双模，按本单口径不跑全量）

| 命令（仓库根目录） | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p1_go_rejection tests.test_p1_go_adapter -v` | `Ran 59 tests in 29.616s` → `OK`（本单 31 + Go 适配器 28；skipped=0） |
| `.venv-df/bin/python -B -O -m unittest tests.test_p1_go_rejection tests.test_p1_go_adapter -v` | `Ran 59 tests in 29.955s` → `OK`（skipped=0） |
| `.venv-df/bin/python -B -m unittest tests.test_p1_go_rejection -q` | `Ran 31 tests in 18.397s` → `OK` |
| `.venv-df/bin/python -B -m py_compile data_factory/language_adapters/go.py tests/test_p1_go_rejection.py` | 通过（无输出） |
| `grep -nE '\b(flatten|chain|from_iterable)\b' data_factory/language_adapters/go.py tests/test_p1_go_rejection.py` | 无命中（无试点函数名独立词） |

- 本机真实 Go：`/usr/bin/go`（`readlink -f` → `/usr/lib/go-1.22/bin/go`），`go version go1.22.2 linux/amd64`。真实 `go test` 仅用于正例对照、语法/类型/未定义/逻辑错误负例与版本不符探测；fake `go` 脚本只验证子进程参数、事件解析与降级路径，不冒充真实编译证据。
- 按本单口径未跑全量 460 项、D1/D2 与冻结审计；不以定向结果冒充全量验收。

## 对 BIR/BCS 机制的改动

**无。** 未修改 BIR v0.2、BCS v0.1、Primitive v0.2、lw 0.1 及任何冻结文件；未向冻结 BIR/BCS/lw wire 增加字段；未改动 Validator、Scorer、coverage 口径、认证或正式数据准入标准。`profile_binding` 与 `go_evidence` 仍为工厂内部旁表；Go 选择/绑定的 `training_eligible` 恒为 `False`；正式导出保持关闭，不产生可训练记录。未调用真实教师 API、未联网、未读取 `.env` 或任何密钥文件。

## 测试改动清单

- **新增**：`tests/test_p1_go_rejection.py`，31 项，8 个测试类：
  - `GoWrongCodeRejectionTests`（3）：真实 Go 语法/类型/未定义/逻辑负例；fake `go` 事件解析与精确 `TestAdd` pass 事件门槛；包名声明不符与外部 `_test` 包。
  - `GoTypeErrorRejectionTests`（3）：构建目标字段类型错；类型表条目严格类型与 Python 专属类型名；GO1–GO6 事实类型错/Python 缺失。
  - `GoVersionMismatchRejectionTests`（3）：真实版本不符探测与拒绝测试；构建目标/规则/fake 版本不符；规则身份、revision、注册与 capabilities。
  - `GoToolchainMissingRejectionTests`（4）：缺失二进制/空 PATH/空目录/mock；不可读、非零退出、超时、不可执行与 OSError；`go test` 超时与 OSError；非法工具链参数。
  - `GoIllegalInputRejectionTests`（6）：空/非法源码输入；超大/文件名/隐藏文件限值；编码异常；规则结构/JSON 异常；规则超大/过深/循环/畸形；非有限与非法 timeout。
  - `GoSemanticDifferenceRejectionTests`（7）：GO1–GO6 各自拒绝码与 `UNKNOWN` 分支 + `evaluate_go_semantics` 聚合优先级、未知规则/事实、畸形 `required_facts`、无检查器规则。
  - `GoNoOtherLanguageFallbackTests`（3）：Go 规则/类型不回落到 Python；选择与绑定拒绝 Python/language conflict/空 Registry；绑定行恒 `training_eligible=False`。
  - `GoBindingRejectionTests`（2）：选择缺失/歧义/证据不足/可执行配置；逐行与批次绑定篡改、冲突、混批、`row_index`。
- **修改/跳过/放宽**：未修改、未跳过、未删除、未放宽任何既有测试（包括 `tests/test_p1_go_adapter.py` 的 28 项）；未改 `TODO.md`、配置或历史报告。
- **开发期对新增文件自身的自校正（如实披露）**：
  1. 初版把带空格 `"go1.22.5 "` 期望为 `GO_TOOLCHAIN_MISMATCH`；实际 `validate_go_build_target` 的文本校验先行命中 `INVALID_FIELD`。已在新增测试内改为对带空格值断言 `INVALID_FIELD`，并保留其余四个版本前缀错误断言 `GO_TOOLCHAIN_MISMATCH`；未放宽任何现有测试。
  2. 初版在 `describe_go_type` 未知类型处误写期望 `GO_RULE_UNKNOWN`，实际适配器语义为 `GO_TYPE_UNKNOWN`；已在新增测试内更正为 `GO_TYPE_UNKNOWN`，与既有适配器测试及实际码一致。
- 实现代码改动仅 `data_factory/language_adapters/go.py` 的上述 8 类最小修复；未触碰其他语言适配器（工作区中 java/rust/ts 的改动属于并行 P1 任务，本单未修改/暂存/提交）。

## 未覆盖项与边界

- **验收范围**：本单只做定向常模 + `-O` 双模（59 项，含 Go 适配器 28 项）与 `py_compile`/试点名 grep 自查；未跑全量 460 项、D1/D2、冻结审计。合入前仍须按 AGENTS 跑全量双模与 D1/D2。
- **包名声明扫描器边界**：`_declared_go_package` 只跳过前导空白、`//` 行注释和 `/* */` 块注释后读取 `package <id>`；若源码没有可识别的 `package` 子句，交由真实 Go 编译器判 `FAIL/GO_COMPILE_FAILED`（无工具链则 `UNKNOWN`），不会伪造 `PASS`。`_test.go` 允许 `package <pkg>_test` 外部测试包，这是 Go 合法语义。
- **构建标签选择边界**：`verify_go_package` 把锁定 `build_tags` 通过 `-tags` 传给 Go；Go 自身按 build constraint 选择文件。适配器未重写或解释每个文件的 `//go:build` 约束；GO6 检查绑定 tags 与目标 tags、禁止写死平台值，`check_go_build_tags` 对缺失/类型错保持 `UNKNOWN`。若文件被 Go 构建约束主动排除，属于 Go 工具语义而非适配器静默忽略（详见本报告缺陷 5 对 `.`/`_` 忽略文件名的显式拒绝）。
- **真实工具链覆盖**：真实 `go test` 使用本机 Go 1.22.2 linux/amd64；fake `go` 与 mock 覆盖缺失、不可读、非零退出、超时、非可执行、版本不符、事件缺失/伪造，不构成真实跨平台编译证据。
- **限值边界**：源码限值（单文件 256KiB、总 1MiB、64 文件、文件名 128 字节）与规则限值（1MiB、32 层）为可覆盖的显式默认参数；直接传给 `describe_go_type(rules=...)` 的内存映射只做 32 层深度检查（不计算 JSON 字节数），文件路径输入同时做字节数与深度检查。限值用于拒绝非法输入，不替代受信驱动的项目策略。
- **错误码**：新增 `GO_PACKAGE_MISMATCH` 仅用于源码声明包与请求包不一致；没有改其他语言错误码，也没有把未知/缺证映射成 `PASS`。
- **并行工作区**：`git status --short` 可见 java/rust/ts 适配器及对应 P1-03c/P1-02c/P1-04c 文件由并行任务产生；本单只新增/修改本报告、`tests/test_p1_go_rejection.py` 与 `data_factory/language_adapters/go.py` 三文件，未执行 `git add`/`commit`/`push`。

## 边界声明

- 本单只改 `data_factory/language_adapters/go.py`、新增 `tests/test_p1_go_rejection.py`、新增 `reports/data_factory/P1_GO_REJECTION_20261229.md`；未修改其他既有代码、测试、配置、`TODO.md` 或历史报告。
- 未执行 `git add`、`git commit`、`git push`；未调用真实教师 API；未联网；未读取 `.env`/密钥；未读 `reports/data_factory/runs/` 内容。
- `training_eligible=false` 保持，正式导出关闭，冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1 未动。
- 本单为定向验收，定向结果只证明 Go 拒绝测试与 Go 适配器测试在指定常模/`-O` 命令下通过，不冒充全量验收完成。
