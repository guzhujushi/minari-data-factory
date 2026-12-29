# P1-01a Go 适配器 + 逐行证据绑定（2026-12-29）

## 结论（先行）

- 本单只新增三文件：`data_factory/language_adapters/go.py`、`tests/test_p1_go_adapter.py`、本报告。未修改任何既有代码、测试、配置、`TODO.md`、`python.py` 或 `lightweight.py`；未执行 `git add`/`commit`/`push`；未读 `.env`/密钥；未调用真实教师 API。
- **Go profile 注册**：`data_factory/language_adapters/go.py::go_profile_description` 从适配器内嵌的显式 Go 1.22 规则表构造 `ProfileDescription`（`profile_id="go-1.22"`, `revision=1`, `language="Go"`, `language_version="1.22"`, `adapter="GoAdapter"`, `rules_digest=SHA-256(原始规则字节)`），`register_go_profile` 必须显式传入 `Registry`；无隐式注册、无默认回落。
- **永不回落 Python**：`select_go` 固定以 Go 语言请求交给 `Registry.select`，并对返回的 `Selection` 再次检查 `selection.language == "Go"`；即使同一 `Registry` 同时注册了 Python 与 Go，选到 Python 目标或请求 `Python` 均以 `LANGUAGE_CONFLICT`/`PROFILE_MISMATCH` 拒绝。Go 类型表/规则表缺失抛 `GO_TYPE_TABLE_MISSING`/`GO_RULE_TABLE_MISSING`，未知类型抛 `GO_TYPE_UNKNOWN`，未命中规则或事实标为 `UNKNOWN`/拒绝，绝不猜。
- **Go 语义差异显式落地**：规则表 `types` 记录 Go §2.2 差异（`bool` 不同于 `int`、`int` 宽度依 GOARCH、`slice` 复制描述符并共享底层、`map` 遍历顺序未指定、`interface` typed nil 非 nil、`string` 字节/rune 区分等）；六个显式检查 `check_go_map_lookup`/`check_go_slice_writeback`/`check_go_typed_nil`/`check_go_defer_first_error`/`check_go_deterministic_order`/`check_go_build_tags` 对应提案 GO1–GO6，`evaluate_go_semantics` 对缺失事实返回 `UNKNOWN`，只有显式请求并全部通过时才 `PASS`。
- **Go 构建目标显式检查**：`validate_go_build_target` 要求 `goos`/`goarch`/`build_tags`/`cgo_enabled`/`replace_locked`/`toolchain_version` 全部显式存在；缺项抛 `MISSING_FIELD`（不默认 `False`/`[]`）；`cgo_enabled=True` 抛 `GO_CGO_UNSUPPORTED`；`replace_locked!=True` 抛 `GO_UNLOCKED_REPLACE`；工具链前缀与语言版本不符抛 `GO_TOOLCHAIN_MISMATCH`。
- **逐行证据绑定**：`bind_go_row(row, selection, trusted_snapshot)` 复用 `data_factory/profile_binding.py::bind_row` 写入 8 字段 `profile_binding` 并恒置 `training_eligible=False`，同时从受信快照派生 7 字段旁表 `go_evidence`（`selection_digest`/`goos`/`goarch`/`build_tags`/`cgo_enabled`/`replace_locked`/`toolchain_version`）。已有 `go_evidence` 一致则保留、冲突抛 `BINDING_CONFLICT`（不静默覆盖）；`validate_go_row_binding`/`validate_go_batch` 拒绝篡改、缺项、跨 Selection/跨快照与未绑定行。
- **工具链实测状态（本机）**：`command -v go` 无输出、`shutil.which("go")` 返回 `None`、`go` 命令不存在。因此默认门禁走显式降级：`probe_go_toolchain` 返回 `status="UNKNOWN", available=False, verified=False, code="GO_TOOLCHAIN_MISSING"` 并记录原因；`verify_go_package` 不写临时文件、不执行编译/测试，返回 `status="UNKNOWN", passed=False, code="GO_TOOLCHAIN_MISSING", command=(), event_count=0`。本机未进行任何真实 Go 编译或测试。
- **有工具链时的真实调用路径**：`probe_go_toolchain` 精确比对 `go version` 输出与锁定 `toolchain_version`；仅当 `verified=True` 时 `verify_go_package` 在临时目录写 `go.mod` 与源文件，以最小环境（`GOTOOLCHAIN=local`、`GOPROXY=off`、`GOSUMDB=off`、`CGO_ENABLED=0`、`GOOS`/`GOARCH`/`-tags`/`GOCACHE`/`GOPATH`/`GOMODCACHE`）调用 `go test -json -count=1 -run ^<TestName>$ <tags> .`；只有观测到该测试的显式 `"Action":"pass","Test":"<TestName>"` 事件才 `PASS`，退出码 0 但无该事件仍为 `UNKNOWN`。
- **版本不符/不可读**：`go version` 与预期不一致返回 `status="UNKNOWN", code="GO_TOOLCHAIN_VERSION_MISMATCH"` 并写明预期/实际，`verify_go_package` 不运行 `go test`；输出无法解析返回 `GO_TOOLCHAIN_UNREADABLE`。
- **验收（定向，不跑全量）**：本单 + P0-02b + P0-02c 共 54 项，常模与 `-O` 双模均 `OK (skipped=1)`；跳过项为需真实 `go` 安装的条件测试 `test_real_go_toolchain_when_installed`。按本单口径未跑全量套件、D1/D2 与冻结审计。

## 依据与证据

- 提案：`docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md`
  - Go §4.1 表原文：「Go，首选 go.mod 指定的 1.22+ 单版本，锁 toolchain、GOOS、GOARCH、tags、模块图」「普通包函数，int32/int64、slice、map、struct、指针、error；取实际参与构建文件、方法集、nil 及 slice 别名」「go/packages + go/ast + go/types，检查包错误；离线 go test -json -count=1，固定包与测试名，禁止自动下载工具链」「CGO、未锁 replace、build tags 未定、跨 goroutine 生命周期不明、目标不可运行」。
  - §2.2 表 Go 列：类型转换「定义类型、接口方法集、显式转换」；空与缺失「零值、comma-ok、含类型的 nil 接口」；复制与写入「数组按值，slice 复制描述符，可共享底层」；所有权/资源「defer 在函数返回执行，关注注册时参数」；数值「int 宽度依目标，有符号溢出须按规范」；集合/惰性「map 遍历顺序未指定，range 语义依语言版本」；控制/错误「多返回 error，panic/recover 另算」；环境/API「go.mod、tags、GOOS/ARCH、CGO」；文本/偏移「字符串字节与 rune 分开」。
  - GO1–GO6 表（提案 Go 专节）逐条对应下文检查器。
- 仿照接口：`data_factory/language_adapters/python.py`（`load_python_rules` / `python_profile_description` / `register_python_profile` / `build_python_snapshot` / `select_python`）；`data_factory/profile_registry.py`（`Registry.register` / `Registry.select` / `ProfileRegistryError` / `_no_executable_config`）；`data_factory/profile_binding.py`（`bind_row` / `validate_row_binding` / `validate_batch` / `BINDING_FIELDS`）。
- 复核环境：Python `.venv-df/bin/python` 3.12.3；`go` 未安装（`command -v go` 空，`shutil.which("go") = None`）。

## 改动清单

1. `data_factory/language_adapters/go.py`（新增）：Go 规则表、Profile 构造/注册、受信快照与 Go 构建目标校验、类型表查询、GO1–GO6 语义检查、工具链探测与离线 `go test` 校验、逐行 Go 证据绑定。
2. `tests/test_p1_go_adapter.py`（新增）：27 项离线定向测试（含 1 项真实 Go 工具链条件测试）。
3. `reports/data_factory/P1_GO_ADAPTER_20261229.md`（新增）：本报告。

保持不动：`data_factory/language_adapters/python.py`、`data_factory/lightweight.py`、`data_factory/eight_views.py`、`profile_binding.py`、`profile_registry.py`、所有既有测试/配置/`TODO.md`、BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1 均未改。

## 接口与规则清单

| 符号 | 行为 / 证据 |
|---|---|
| `LANGUAGE`, `LANGUAGE_VERSION`, `ADAPTER_ID`, `CAPABILITIES` | `"Go"`、`"1.22"`、`"GoAdapter"`、`("types", "scope", "build", "toolchain")`。 |
| `_EMBEDDED_GO_RULES_JSON` / `load_go_rules` | 显式 Go 1.22 规则 JSON：`id="go-1.22"`, `revision=1`, `toolchain`（`pin_prefix="go1.22"`, `auto_download=false`, `network=false`, `cgo=false`, `locked_replace=true`）, `types`, `semantics`；支持显式 `rules_path` 外部文件（原始字节 SHA-256；缺 `id`/`revision` 抛 `MISSING_FIELD`，非正整型/布尔/字符串版本抛 `INVALID_REVISION`，重复键/非有限数/坏 JSON 抛 `INVALID_FIELD`，`language`/`language_version` 与 Go 不符抛 `PROFILE_MISMATCH`）。 |
| `go_profile_description` / `register_go_profile` | 从规则实际内容构造 `ProfileDescription` 并显式注册；`rules_digest` 为规则原始字节 SHA-256，不规范化、不补默认；未注册即选择抛 `UNREGISTERED_PROFILE`，重复注册抛 `DUPLICATE_PROFILE`。 |
| `build_go_snapshot` | 复用 02a `_no_executable_config` 拒绝 `plugin`/`callable`/`module` 类键与可调用值；校验 `repo`/`commit`/`blobs`/`build_targets` 并复制为独立映射；缺项抛 `MISSING_FIELD`，类型错误抛 `INVALID_FIELD`。 |
| `validate_go_build_target` | 逐项检查 Go 构建锁；`goos`/`goarch` 非空文本，`build_tags` 必须为去重非空字符串序列（允许显式空列表表示无 tag，但缺字段不默认为空），`cgo_enabled` 必须为 `False`，`replace_locked` 必须为 `True`，`toolchain_version` 必须以 `go`+`language_version` 开头且后一位非数字。 |
| `select_go` | 先以 `effective_language="Go"`（或显式 `requested_language`）调用 `Registry.select`，再拒绝非 Go 的返回 Selection（`LANGUAGE_CONFLICT`），最后校验 Go 构建锁；接口选择后回查 `Selection.profile_ref`/`selection_digest` 自洽。 |
| `describe_go_type` / `_validated_rules` | 按显式 `types` 表返回 `{type, domain, match="strict", nullable, traits}`；未知类型 `GO_TYPE_UNKNOWN`；缺表 `GO_TYPE_TABLE_MISSING`；不读取 Python 类型表、不猜定义类型底层类型。 |
| `check_go_map_lookup`（GO1） | 要求 `has_comma_ok=True` 且不得 `uses_zero_value_for_existence=True`；否则 `GO1_ZERO_VALUE_EXISTENCE`/`GO1_COMMA_OK_MISSING`；缺事实 `GO_FACT_MISSING`。 |
| `check_go_slice_writeback`（GO2） | 要求保留底层数组别名、显式检查两种 cap、返回长度与共享效果分开；分别拒绝 `GO2_SLICE_ALIAS_LOST`/`GO2_CAPACITY_UNCHECKED`/`GO2_LENGTH_SHARING_CONFLATED`。 |
| `check_go_typed_nil`（GO3） | 禁止把底层 nil `*E` 折叠为 nil interface（`GO3_TYPED_NIL_COLLAPSED`）；缺动态类型证据返回 `UNKNOWN/GO3_DYNAMIC_TYPE_UNVERIFIED`。 |
| `check_go_defer_first_error`（GO4） | `defer_order="LIFO"`、参数注册时求值、首错前缀保留、`close_count=1`；分别拒绝 `GO4_DEFER_ORDER`/`GO4_DEFER_ARGS`/`GO4_ERROR_PREFIX`/`GO4_CLOSE_COUNT`。 |
| `check_go_deterministic_order`（GO5） | 禁止依赖 map 遍历顺序（`GO5_MAP_ORDER_ASSUMED`）；有确定顺序义务时必须显式排序（`GO5_SORT_REQUIRED`）且经多插入序验证（否则 `UNKNOWN/GO5_INSERTION_ORDERS_UNVERIFIED`）；无顺序义务且不依赖遍历序可 `PASS/GO5_NO_ORDER_OBLIGATION`。 |
| `check_go_build_tags`（GO6） | 绑定 tags 与目标 tags 集合必须一致（`GO6_TAG_MISMATCH`）；禁止写死平台值绕过目标（`GO6_PLATFORM_BYPASS`）；tags 缺失/非法 `UNKNOWN`。 |
| `evaluate_go_semantics` | 规则键、必需事实或事实类型不合规显式拒绝/`UNKNOWN`；未知规则/事实主题抛 `GO_RULE_UNKNOWN`；未提供规则事实返回 `GO_FACT_MISSING`；全部选中规则显式通过才 `PASS`。 |
| `probe_go_toolchain` | 解析 `go version` 精确匹配锁定版本；缺失/不可执行/超时/输出不可读/版本不符均返回 `GoToolchainStatus(status="UNKNOWN", verified=False, ...)` 并附原因；只有精确匹配为 `READY/verified=True`。 |
| `verify_go_package` | 仅在 `verified=True` 时离线运行 `go test -json -count=1 -run ^<TestName>$`（可选 `-tags`）；环境固定 `GOTOOLCHAIN=local`、`GOPROXY=off`、`GOSUMDB=off`、`CGO_ENABLED=0`、`GOOS`/`GOARCH`；只在该测试名出现显式 `pass` 事件时 `PASS`；退出 0 无事件 `UNKNOWN/GO_TEST_RESULT_UNVERIFIED`；非 0 为 `FAIL/GO_TEST_FAILED` 或 `GO_COMPILE_FAILED`。 |
| `bind_go_row` / `validate_go_row_binding` / `validate_go_batch` | 复用 `profile_binding` 的 8 字段 `profile_binding` + `training_eligible=False`，新增 7 字段 `go_evidence`；校验 Selection 语言、Selection 摘要/`profile_ref`、构建目标与 Selection 的 `profile_id`/`revision`/`language`/`language_version`/`build_digest`/`rules_digest`/`scope_ref`/`build_ref`/`toolchain_version` 一致；不一致抛 `GO_BINDING_MISMATCH`；写批前调用 `validate_batch` 再逐行校验 Go 证据。 |

## 工具链实测状态与降级路径

- **本机实测**：`command -v go` 无输出；`.venv-df/bin/python -c "import shutil; print(shutil.which('go'))"` 输出 `None`；`go version` 报 `go: command not found`。因此本机无法真实调用 `go/packages`、`go/ast`、`go/types` 或 `go test`，也未声称任何 Go 编译/测试通过。
- **默认缺失降级**：`probe_go_toolchain("go1.22.5")`（或任意锁定版本）在解析 `go` 失败时返回 `GoToolchainStatus`：`status="UNKNOWN"`, `available=False`, `verified=False`, `code="GO_TOOLCHAIN_MISSING"`, `reason` 含「go toolchain not found ...; no compile or test was run」。`verify_go_package` 在探测未 `verified` 时立即返回 `GoVerification(status="UNKNOWN", passed=False, code="GO_TOOLCHAIN_MISSING", reason="...; no compile or test was run", command=(), event_count=0)`。
- **版本不符降级**：若 `go` 存在但 `go version` 输出（如 `go1.23.0`）与锁定 `toolchain_version`（如 `go1.22.5`）不一致，`probe_go_toolchain` 返回 `status="UNKNOWN"`, `available=True`, `verified=False`, `code="GO_TOOLCHAIN_VERSION_MISMATCH"`, `actual_version=...`, `reason` 写明预期/实际并声明不编译/不测试；`verify_go_package` 返回 `UNKNOWN/passed=False` 且不调用 `go test`（测试已断言 fake 脚本日志不存在）。
- **其他不可用路径**：`go version` 超时 `GO_TOOLCHAIN_TIMEOUT`、不可执行 `GO_TOOLCHAIN_UNRUNNABLE`、输出无法解析 `GO_TOOLCHAIN_UNREADABLE`，均为 `status="UNKNOWN", verified=False`。
- **工具链存在时的真实调用**：`test_real_go_toolchain_when_installed` 使用 `shutil.which("go")` 条件跳过；安装 Go 后其执行：`probe_go_toolchain` 按实际 `go version` 核对 → `go env GOOS/GOARCH` → 写临时 `go.mod`/`go` 源文件 → 真实运行 `go test -json -count=1 -run ^TestAdd$`（通过样例期望 `PASS`，错误样例期望 `FAIL`）。
- **fixture 边界（不冒充真实编译）**：`tests/test_p1_go_adapter.py::make_fake_go` 创建的 shell 假 `go` 只验证子进程参数（`-json -count=1 -run ^TestAdd$ -tags taglocked .`）、最小环境（`linux|arm64|0|local|off|off`）、`go test -json` 事件解析与防伪造（退出 0 但无 `Test=TestAdd` 的 `pass` 事件 → `UNKNOWN/GO_TEST_RESULT_UNVERIFIED`；`build-fail` → `GO_COMPILE_FAILED`；测试失败 → `GO_TEST_FAILED`）。这些是子进程边界测试夹具，不构成真实 Go 编译/测试证据。

## 逐行绑定字段

`bind_go_row` 输出恒含两个工厂内部旁表键（不进入冻结 BIR/BCS/lw wire）：

- `profile_binding`（复用 `data_factory/profile_binding.py::BINDING_FIELDS`）：`selection_digest`, `profile_ref`, `profile_id`, `revision`, `rules_digest`, `build_digest`, `scope_ref`, `build_ref`。
- `go_evidence`（`GO_EVIDENCE_FIELDS`）：`selection_digest`, `goos`, `goarch`, `build_tags`, `cgo_enabled`, `replace_locked`, `toolchain_version`。全部从 `Selection` 与受信快照目标行派生，不接受调用方裸传。
- 行不变式：`bind_go_row` 返回新行、不原地改输入；`training_eligible` 恒为 `False`；已有 `go_evidence` 一致则保留（复制其 `build_tags` 列表）、冲突抛 `BINDING_CONFLICT`；已有 `profile_binding` 冲突由 `bind_row` 拒绝（`BINDING_CONFLICT`，`cause` 为底层错误码）。
- `validate_go_row_binding(row, selection, trusted_snapshot=None)`：无快照时校验形状与 Selection 派生字段（`selection_digest`/`toolchain_version`），有快照时逐字段核对 `goos`/`goarch`/`build_tags`/`cgo_enabled`/`replace_locked`/`toolchain_version`；类型严格比较（`bool` 不冒充 `int`，`list` 不冒充 `tuple`）。
- `validate_go_batch`：先调用 `data_factory/profile_binding.py::validate_batch`（含 02a `assert_same_batch` 的 `profile_id`/`revision`/`rules_digest`/`build_digest` 同批检查），再逐行校验 Go 证据；失败带 `row_index`。

## 拒绝/降级错误码

| 错误码 | 产生位置 | 触发条件 |
|---|---|---|
| `MISSING_FIELD` | `go.py` / 02a | 规则缺 `id`/`revision`/`toolchain`；快照缺 `repo`/`commit`/`blobs`/`build_targets`；Go 目标缺 `goos`/`goarch`/`build_tags`/`cgo_enabled`/`replace_locked`/`toolchain_version`；行缺 `go_evidence` 字段。 |
| `INVALID_FIELD` | `go.py` / 02a | 坏 JSON/重复键/非有限数/非 UTF-8/非对象规则；非映射快照或目标；`build_tags` 非序列/含空项/重复；`cgo_enabled`/`replace_locked` 非布尔；非法 `type_name`/包名/测试名/文件名/源内容/超时；`facts` 非映射。 |
| `INVALID_REVISION` | `go.py` | 规则 `revision` 非正整数（含 `0`、`True`、字符串）。 |
| `INVALID_PROFILE` | `go.py` / 02a | `capabilities` 非标识符序列/为空/重复。 |
| `PROFILE_MISMATCH` | `go.py` / 02a | 规则 `language`/`language_version` 与 Go profile 不符；向 Go 绑定传入非 Go `Selection`；构建证据与已注册描述不符（如伪造语言/规则摘要）。 |
| `LANGUAGE_CONFLICT` | `go.py` / 02a | `select_go` 的目标或 `requested_language` 不是 Go；Go 选择绝不返回 Python Selection。 |
| `EXECUTABLE_CONFIG` | 02a `_no_executable_config` | 受信快照任意层出现 `plugin`/`callable`/`module`/`import_path`/`entry_point`/`adapter_path` 类键或可调用值（不执行）。 |
| `UNREGISTERED_PROFILE` / `DUPLICATE_PROFILE` / `TARGET_NOT_FOUND` / `EVIDENCE_INSUFFICIENT` | 02a `Registry` | 未显式注册/重复注册/目标不存在/无成员关系或证据为空；`.go` 扩展名不单独决定。 |
| `GO_TYPE_TABLE_MISSING` | `go.py` | 规则 `types` 缺失或为空；`describe_go_type` 不回落 Python 类型表。 |
| `GO_TYPE_UNKNOWN` | `go.py` | 类型名不在显式 `types` 表（大小写/定义类型/未知类型都不猜）。 |
| `GO_RULE_TABLE_MISSING` / `GO_RULE_UNKNOWN` | `go.py` | `semantics` 缺失或为空；缺少必需规则；未知规则/事实主题。 |
| `GO_CGO_UNSUPPORTED` | `go.py` | `cgo_enabled=True`。
| `GO_UNLOCKED_REPLACE` | `go.py` | `replace_locked` 不为 `True`。 |
| `GO_TOOLCHAIN_MISMATCH` | `go.py` | 构建目标的 `toolchain_version` 与 `language_version` 锁不匹配（如 `go1.23.0` 对 `1.22`）。 |
| `GO_FACT_MISSING` / `GO_FACT_INVALID` / `GO3_DYNAMIC_TYPE_UNVERIFIED` / `GO5_INSERTION_ORDERS_UNVERIFIED` | `go.py` | 语义事实缺失/类型错误或证据不足以判定（状态 `UNKNOWN`，不伪造通过）。 |
| `GO1_ZERO_VALUE_EXISTENCE` … `GO6_TAG_MISMATCH` | `go.py` | GO1–GO6 对应拒绝原因，详见接口表。 |
| `INVALID_SELECTION` / `INVALID_ROW` / `MISSING_BINDING` / `BINDING_MISMATCH` / `BINDING_CONFLICT` / `BATCH_MISMATCH` / `GO_BINDING_MISMATCH` | 02b `/` `go.py` | Selection 伪造/摘要不符；行非映射；缺旁表或字段；绑定/证据与 Selection/快照不符；已有证据冲突；批次混版/串构建；Go 目标与 Selection 不一致。 |
| `GO_TOOLCHAIN_MISSING` / `GO_TOOLCHAIN_VERSION_MISMATCH` / `GO_TOOLCHAIN_TIMEOUT` / `GO_TOOLCHAIN_UNRUNNABLE` / `GO_TOOLCHAIN_UNREADABLE` | `go.py` | 工具链缺失/版本不符/超时/不可执行/版本输出不可读；均为 `UNKNOWN` 降级并记录原因。 |
| `GO_TEST_TIMEOUT` / `GO_TEST_UNRUNNABLE` / `GO_TEST_RESULT_UNVERIFIED` / `GO_TEST_FAILED` / `GO_COMPILE_FAILED` / `GO_TEST_PASSED` | `go.py` | 仅在精确工具链就绪后运行 `go test -json`；无显式测试 `pass` 事件不判通过。 |

## 对 BIR/BCS 机制的改动

无。未修改 BIR v0.2、BCS v0.1、Primitive v0.2、lw 0.1 及任何冻结文件；`profile_binding` 与 `go_evidence` 均为工厂内部旁表，不写入冻结 wire；`training_eligible` 恒 `False`；正式导出保持关闭。

## 测试改动清单

- 新增 `tests/test_p1_go_adapter.py`：27 项测试；未修改、未跳过、未放宽任何既有测试（`test_p0_02b_python_adapter_binding.py` 与 `test_p0_02c_four_rejections.py` 原样回归通过）。
- 新增测试覆盖：规则身份/原始字节摘要/重复键与坏 JSON；缺类型表/规则表/规则项与 Python 规则文件不被回落；显式注册与永不回落 Python（含同 Registry 注册 Python+Go）；Go 构建锁缺失/CGO/未锁 replace/工具链前缀；类型表 strict 描述与未知类型；GO1–GO6 正反例与缺事实 `UNKNOWN`；`evaluate_go_semantics` 全通过/子集/空/缺项/多余事实/未知规则；工具链缺失/版本不符/不可读降级；fake `go` 的离线参数/环境/事件解析与退出 0 无事件防伪造（fixture，不冒充真实编译）；真实 Go 工具链条件测试；逐行绑定字段/不原地改/`training_eligible=False`/篡改/跨快照/跨批/缺 `go_evidence`/Python Selection 拒绝；隔离子进程阻断 `behavior_proto` 导入后选择、绑定、缺工具链降级。
- 跳过项：`test_real_go_toolchain_when_installed` 在本机因 `go` 未安装跳过（`skipped 'go toolchain not installed'`）；安装 Go 后会自动执行真实版本探测与通过/失败样例 `go test`。

## 验收数据（定向，按本单口径不跑全量）

| 命令（仓库根目录） | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p1_go_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections -v` | `Ran 54 tests in 0.250s` → `OK (skipped=1)`（P1-01a 27 项 + 02b/02c 27 项）。 |
| `.venv-df/bin/python -B -O -m unittest tests.test_p1_go_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections -v` | `Ran 54 tests in 0.648s` → `OK (skipped=1)`。 |

- 未执行全量套件、D1/D2 与冻结审计（本单明确只跑定向 + 02b/02c 回归）；不以定向结果冒充全量结果。
- `python -m py_compile data_factory/language_adapters/go.py tests/test_p1_go_adapter.py` 通过；`grep -nE '\b(flatten|chain|from_iterable)\b' data_factory/language_adapters/go.py` 无命中。
- `git status --short` 显示本单三文件为未跟踪新增；无已跟踪文件修改；未执行 `git add`/`commit`/`push`；未读 `.env`/密钥；未调用教师 API。仓库中其他未跟踪 P1 适配器/测试文件为并行备料产物，本单未触碰。


---

## 更正记录：P1-01b 真实工具链切换实测（2026-12-29）

> 依 AGENTS.md「历史报告只追加、不重写」，以上 P1-01a 原文保留；本段记录 Go 1.22 工具链安装后的复核与切换结果，并取代上文「本机 `go` 未安装、真实工具链项跳过」的当时状态。

### 真实工具链版本与实测结果

- **本机真实工具链**：`command -v go` / `shutil.which("go")` → `/usr/bin/go`（`readlink -f /usr/bin/go` → `/usr/lib/go-1.22/bin/go`）；`go version` 原文：`go version go1.22.2 linux/amd64`；`go env GOOS/GOARCH` → `linux` / `amd64`。
- **真实 probe**：`.venv-df/bin/python -B` 调用 `probe_go_toolchain("go1.22.2")`（未显式传 `go_binary`）返回原文：
  `{"status": "READY", "available": true, "verified": true, "code": "GO_TOOLCHAIN_READY", "reason": "exact toolchain version match", "expected_version": "go1.22.2", "actual_version": "go1.22.2", "binary": "/usr/bin/go"}`。
- **真实编译/类型检查/测试**：`verify_go_package` 在临时目录写 `go.mod` 与源码后真实调用 `go test -json -count=1 -run ^TestAdd$ .`（`GOTOOLCHAIN=local`、`GOPROXY=off`、`GOSUMDB=off`、`CGO_ENABLED=0`、`GOOS=linux`、`GOARCH=amd64`）。实测结果：
  - 通过样例 `GO_PASS_FILES` → `status="PASS", passed=true, code="GO_TEST_PASSED", event_count=8`（仅出现显式 `{"Action":"pass","Test":"TestAdd"}` 才判通过）。
  - 断言失败样例 `GO_FAIL_FILES` → `status="FAIL", passed=false, code="GO_TEST_FAILED", event_count=9`。
  - 类型错误样例 `GO_TYPE_ERROR_FILES`（`return a + "bad"`）→ `status="FAIL", passed=false, code="GO_COMPILE_FAILED", event_count=3`；实测真实编译与类型检查失败不会进入测试通过判定。
- **版本不符降级（真实二进制）**：`probe_go_toolchain("go1.22.99", go_binary="/usr/bin/go")` 返回 `status="UNKNOWN", available=true, verified=false, code="GO_TOOLCHAIN_VERSION_MISMATCH", actual_version="go1.22.2", reason="expected go1.22.99, got go1.22.2; refusing to compile or test"`；`verify_go_package` 同样返回 `UNKNOWN/GO_TOOLCHAIN_VERSION_MISMATCH`，`command=(), event_count=0`，不执行 `go test`。
- **缺失降级（注入/模拟保留）**：`go_binary="/nonexistent/p1-go-toolchain"`、`mock.patch.object(go_adapter.shutil, "which", return_value=None)`、`env_path=""` 与空搜索目录均返回 `UNKNOWN/GO_TOOLCHAIN_MISSING`，`reason` 含 `no compile or test was run`；`reason` 同时记录 `searched go_binary=...` 或 `searched PATH=...`（空路径为 `PATH=<empty>`），不伪造通过。
- **PATH 稳健定位**：`_resolve_go_binary`/`probe_go_toolchain` 在未传 `go_binary` 时按当前 `PATH` → `os.defpath` → `$GOROOT/bin` 合并查找（过滤空项），并支持显式 `env_path` 参数；`_tool_env` 给子进程 `PATH` 保留该回退并固定 `GOENV=off`、`GOTOOLCHAIN=local`、`GOPROXY=off`、`GOSUMDB=off`。在仅设置 `PATH=~/.nvm/versions/node/v22.24.0/bin` 的非交互环境中实测：
  `probe_go_toolchain("go1.22.2")` → `status="READY", binary="/bin/go"`（`/bin` 指向 `/usr/bin`，同一 `/usr/lib/go-1.22/bin/go`），不依赖 node。
- **测试切换**：`tests/test_p1_go_adapter.py` 的 `test_real_go_toolchain_when_installed` 已移除 `@unittest.skipUnless` 与 `self.skipTest`，本机有 Go 时强制实测真实版本、真实通过/断言失败/类型错误编译失败与真实版本不符降级；若本机无 Go 1.22 则明确 `self.fail`，不再静默跳过。新增 `test_probe_uses_explicit_path_and_defpath_fallback` 覆盖 `env_path` 与 `os.defpath` 回退；缺失/不可读/版本不符/离线参数/防伪造路径继续由 fake `go` 与 mock 注入覆盖。

### 验收数据（定向，双模；不跑全量）

| 命令（仓库根目录） | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p1_go_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections -v` | `Ran 55 tests in 11.561s` → `OK`（`test_real_go_toolchain_when_installed ... ok`，`skipped=0`；P1-01 28 项 + 02b/02c 27 项）。 |
| `.venv-df/bin/python -B -O -m unittest tests.test_p1_go_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections -v` | `Ran 55 tests in 12.078s` → `OK`（`test_real_go_toolchain_when_installed ... ok`，`skipped=0`）。 |
| `env -i HOME="$HOME" PATH="$HOME/.nvm/versions/node/v22.24.0/bin" .venv-df/bin/python -B -m unittest tests.test_p1_go_adapter -v` | `Ran 28 tests in 11.428s` → `OK`（纯 nvm PATH 下真实工具链项仍 `ok`）。 |

- 按本单口径未跑全量 460 项、D1/D2 与冻结审计；不以定向结果冒充全量结果。
- `python -m py_compile data_factory/language_adapters/go.py tests/test_p1_go_adapter.py` 通过；`grep -nE '\b(flatten|chain|from_iterable)\b' data_factory/language_adapters/go.py` 无命中。
- 本单只修改 `data_factory/language_adapters/go.py`、`tests/test_p1_go_adapter.py` 与 `reports/data_factory/P1_GO_ADAPTER_20261229.md` 本追加段；未执行 `git add`/`commit`/`push`；未读 `.env`/密钥；未调用真实教师 API；`training_eligible` 保持 `false`，正式导出保持关闭。

## 对 BIR/BCS 机制的改动（P1-01b 复核）

无。未修改 BIR v0.2、BCS v0.1、Primitive v0.2、lw 0.1 及任何冻结文件、配置或 `TODO.md`；`profile_binding` 与 `go_evidence` 仍为工厂内部旁表，不写入冻结 wire；`training_eligible` 恒为 `False`。

---

## 更正记录：P1-05a Go 1.26 版本口径与 ~/.local/go/bin 探测加固（2026-12-29）

> 依 AGENTS.md「历史报告只追加、不重写」，以上 P1-01a / P1-01b 原文保留；本段记录 P1-05a 对 Go 适配器版本口径和工具链定位的更新与验收结果，取代上文「Go 1.22 profile / 仅 PATH+defpath+GOROOT 查找」的当时状态。

### 改动清单

1. `data_factory/language_adapters/go.py`
   - 版本口径：`LANGUAGE_VERSION = "1.22"` → `"1.26"`；内嵌规则 `_EMBEDDED_GO_RULES_JSON` 的 `id="go-1.26"`、`language_version="1.26"`、`toolchain.pin_prefix="go1.26"`；模块 docstring 与 `GO_CGO_UNSUPPORTED` 文案同步为 Go 1.26。
   - 搜索目录：新增 `_search_dirs(env_path=None)`。显式 `env_path` 仍只使用该值（保持隔离，不回退主机目录）；默认顺序为 `PATH` → `~/.local/go/bin`（`Path.home() / ".local" / "go" / "bin"`）→ `$GOROOT/bin` → `os.defpath` → 可选 `GO_TOOLCHAIN_PATH`，按规范路径去重。
   - 探测候选：新增 `_go_binary_candidates(go_binary, env_path=...)`。显式 `go_binary` 只解析该二进制；未显式传入时逐目录 `shutil.which("go", path=dir)` 收集去重候选。
   - 版本匹配：`probe_go_toolchain` 遍历候选并执行 `<candidate> version`，取第一个与 `expected_version` 精确匹配者返回 `READY`（记录实际 binary）；全部不匹配时返回首个 `GO_TOOLCHAIN_VERSION_MISMATCH`，否则返回首个超时/不可执行/不可读错误，无候选则 `GO_TOOLCHAIN_MISSING` 并在 reason 记录搜索路径。显式 `go_binary` 时行为仍是单候选精确比对，不静默改选其他 Go。
   - `_tool_env` 的 PATH 保留上述回退；`verify_go_package` 仍只在 `verified=True` 时离线运行 `go test -json -count=1`，未放宽任何认证/证据门禁。
2. `tests/test_p1_go_adapter.py`
   - 同步版本断言：`go-1.22` → `go-1.26`，工具链夹具 `go1.22.5`/`go1.22.6` → `go1.26.0`/`go1.26.1`，`LANGUAGE_VERSION`/构造目标/选择/绑定断言统一为 `1.26`；错误工具链用例改为 `go1.25.0`、`go1.27.0`、`go1.260`、`1.26.5`，以及 fake `go1.25.0` 与 `go1.26.0` 不匹配。
   - 真实工具链测试：新增 `GoToolchainTests.find_installed_go`，按 `~/.local/go/bin/go`、`PATH`、`os.defpath`、`$GOROOT/bin` 顺序找满足 `LANGUAGE_VERSION` 的真实 Go；`test_real_go_toolchain_when_installed` 断言本机 Go 1.26.0、probe `READY` 且解析到该二进制，并继续真实执行通过/断言失败/类型错误编译失败与版本不符降级。
   - 新增 `test_probe_finds_user_local_go_when_path_points_elsewhere`：临时 `HOME/.local/go/bin/go=go1.26.0`、`PATH` 指向 fake `go1.22.2` 时，未传 `go_binary` 的 probe 必须选中 `~/.local/go/bin/go`；显式 `env_path=sysbin` 仍报版本不匹配（证明显式隔离生效）。
   - `test_probe_uses_explicit_path_and_defpath_fallback` 用临时 `HOME` 隔离主机 `~/.local/go`，继续验证 `os.defpath` 回退与空目录缺失；`test_missing_toolchain_*` 继续覆盖显式不存在路径、`shutil.which` 返回 None、`env_path=""` 的 `GO_TOOLCHAIN_MISSING`，未跳过或放宽断言。
3. `tests/test_p1_go_rejection.py`
   - 同步版本断言：规则 id/版本、`go_build_facts`、`make_go_target`、fake `go` 默认版本改为 `go1.26.0` / `1.26`；拒绝列表改为 `go1.25.0`、`go1.27.0`、`go1.260`、`go1.2`、`1.26.5`；规则/快照错误版本改为 `1.27`/`go1.27.0`；真实工具链发现 `find_real_go` 增加 `~/.local/go/bin/go` 并按 `LANGUAGE_VERSION` 选择 Go 1.26。
   - 所有原有拒绝断言保持：错误代码、类型错误、版本不符、非法输入、工具链缺失/不可读/超时/不可运行、永不伪造 PASS、永不回落 Python。未新增跳过、未放宽断言。
4. `reports/data_factory/P1_GO_ADAPTER_20261229.md`（本追加段）

### 工具链实测与探测结果

- 本机有效 Go 1.26.0：`/home/guzhujushi/.local/go/bin/go`，`go version` 原文 `go version go1.26.0 linux/amd64`；系统 `/usr/bin/go` 仍为 `go version go1.22.2 linux/amd64`。
- 在 `env -i PATH=/usr/bin:/bin` 下实测：
  `probe_go_toolchain("go1.26.0")` →
  `{"status": "READY", "available": true, "verified": true, "code": "GO_TOOLCHAIN_READY", "reason": "exact toolchain version match", "expected_version": "go1.26.0", "actual_version": "go1.26.0", "binary": "/home/guzhujushi/.local/go/bin/go"}`。
  同一环境下 `probe_go_toolchain("go1.22.2")` 仍可精确匹配 `/usr/bin/go`（按候选版本匹配，不硬编码路径）。
- `verify_go_package` 在真实 Go 1.26.0 下用临时 `go.mod`（`go 1.26`）与 `GOENV=off GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off CGO_ENABLED=0` 实测：通过样例 `PASS/GO_TEST_PASSED`、断言失败 `FAIL/GO_TEST_FAILED`、类型错误 `FAIL/GO_COMPILE_FAILED`，版本不符时不调用 `go test`（`command=(), event_count=0`）。
- 探测仍拒绝缺失/不可读/非零退出/超时/不可运行工具链；`env_path=""`、`env_path=<empty>`、显式不存在 `go_binary` 均返回 `GO_TOOLCHAIN_MISSING`；未因 `~/.local/go/bin` 回退绕过显式隔离。

### 验收数据（Go 定向双模，含 env -i PATH=/usr/bin:/bin）

| 命令（仓库根目录） | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p1_go_adapter tests.test_p1_go_rejection -q` | `Ran 60 tests in 40.343s` → `OK`（常模，0 fail/0 error/0 skip） |
| `.venv-df/bin/python -B -O -m unittest tests.test_p1_go_adapter tests.test_p1_go_rejection -q` | `Ran 60 tests in 40.726s` → `OK`（`-O` 模，0 fail/0 error/0 skip） |
| `env -i PATH=/usr/bin:/bin .venv-df/bin/python -B -m unittest tests.test_p1_go_adapter tests.test_p1_go_rejection -q` | `Ran 60 tests in 40.568s` → `OK`（无 HOME 环境、PATH 仅 /usr/bin:/bin，真实工具链项经 ~/.local/go/bin 定位 Go 1.26.0） |
| `env -i PATH=/usr/bin:/bin .venv-df/bin/python -B -O -m unittest tests.test_p1_go_adapter tests.test_p1_go_rejection -q` | `Ran 60 tests in 40.766s` → `OK`（`-O` 模同场景） |
| `.venv-df/bin/python -B -m unittest tests.test_p1_go_acceptance -q`（附加回归，非本单验收必需） | `Ran 22 tests in 5.496s` → `OK`（Go 1.26.0 跑 GO1–GO6 本地 fixture） |

- 按本单用户验收口径只跑 Go 定向双模；未跑全量 460 项、D1/D2 与单独冻结审计，不宣称它们通过。定向套件从原 59 项增至 60 项（新增 `test_probe_finds_user_local_go_when_path_points_elsewhere`）。
- `python -m py_compile data_factory/language_adapters/go.py tests/test_p1_go_adapter.py tests/test_p1_go_rejection.py` 通过；`grep -nE '\b(flatten|chain|from_iterable)\b' data_factory/language_adapters/go.py` 无命中。

### 测试改动清单（改过/新增/跳过/放宽）

- **改过**：`tests/test_p1_go_adapter.py`、`tests/test_p1_go_rejection.py`（均为本单允许改的测试文件）。
  - 版本夹具/断言由 `1.22`、`go1.22.5`、`go-1.22` 同步为 `1.26`、`go1.26.0`、`go-1.26`；错误版本断言同步为 1.25/1.27/1.260/1.2/1.26.5 等不匹配值。
  - `tests/test_p1_go_adapter.py` 新增 `find_installed_go` 与 `test_probe_finds_user_local_go_when_path_points_elsewhere`；`test_probe_uses_explicit_path_and_defpath_fallback` 增加临时 `HOME` 隔离，防止宿主 `~/.local/go` 干扰 defpath/缺失断言；`test_missing_toolchain_*` 保留原缺失断言，未放宽。
  - `tests/test_p1_go_rejection.py` 的 `find_real_go` 增加 `~/.local/go/bin/go` 并只返回满足 `LANGUAGE_VERSION=1.26` 的真实 Go；原有拒绝/降级/不伪造 PASS 断言全部保留。
- **未跳过**：两份测试文件均无 `skip`/条件跳过；真实工具链项无条件要求本机 Go 1.26。
- **未放宽**：未放宽 Validator/认证/证据/准入；未改变任何错误码语义；未降低断言强度。
- **已知未同步（按用户文件白名单，未改）**：`tests/test_p1_go_first_chain.py::make_profile` 仍硬编码 `"language_version": "1.22"`，与本单切换后的 Go 1.26 profile 不匹配；按用户「只允许改」清单本单未修改该文件，也未运行/宣称它通过。若后续跑全量，需要另单把该文件同步到 1.26（或按任务批准范围处理）。
- **未改**：`TODO.md`、`python.py`/其他语言适配器、BIR/BCS/Primitive/lw 冻结文件、配置、`.env`/密钥、教师 API。

## 对 BIR/BCS 机制的改动（P1-05a 复核）

无。未修改 BIR v0.2、BCS v0.1、Primitive v0.2、lw 0.1 及任何冻结文件；`profile_binding` 与 `go_evidence` 仍是工厂内部旁表，不写入冻结 wire；`training_eligible` 恒为 `False`；生产权限与正式导出保持关闭；未执行 `git add`/`commit`/`push`。
