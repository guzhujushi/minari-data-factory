# P1 拒绝测试：Java（2026-12-29）

## 结论（先行）

- 已完成 P1-03c Java 拒绝测试。本单只改三份文件：
  `data_factory/language_adapters/java.py`（最小修复）、
  `tests/test_p1_java_rejection.py`（新增 22 项）、
  本报告 `reports/data_factory/P1_JA_REJECTION_20261229.md`。未改任何其他既有代码、
  测试、配置、`TODO.md`、冻结文件或历史报告；未执行 `git add`/`commit`/`push`。
- 拒绝测试覆盖错误代码、静态类型错误、版本不符、工具链缺失模拟、非法输入
  （空/超大/编码异常）以及语义差异清单中的拒绝项。所有负例均显式抛出
  `ProfileRegistryError`（稳定错误码）或返回 `UNKNOWN`/`FAILED`，绝不返回
  `PASSED`，绝不回落 Python 或其他语言；所有绑定/回执保持
  `training_eligible=false`。
- 本单在适配器内发现并最小修复了 10 个与拒绝/防伪造直接相关的缺口，最关键的
  两项是：伪造的 `AVAILABLE` 工具链报告可在版本字段为 17 时继续执行并返回
  `PASSED`；`javac` 退出 0 但未产生 `.class` 时，整体虽为 `UNKNOWN`，子字段
  `compile.status` 仍为 `PASSED`。两者均已关闭并补充定向回归测试。
- 定向验收双模通过（不跑全量）：
  `.venv-df/bin/python -m unittest tests.test_p1_java_adapter tests.test_p1_java_rejection`
  与 `-O` 模式均为 `Ran 54 tests ... OK`（新增 22 + 既有 Java 适配器 32，无 skip）。
  按本单要求未运行全量 460、D1/D2 或冻结全量审计；本报告不宣称这些项目通过。
- 本机真实工具链为 JDK 21（`javac 21.0.13.1`、`java 21.0.13.1`，路径
  `/usr/bin/javac`、`/usr/bin/java`）；真实语法错误与类型错误均返回
  `status="FAILED"`、`compile.status="FAILED"`，未伪造通过。未读取 `.env`/密钥，
  未调用真实教师 API，`training_eligible=false`，正式导出关闭，冻结 BIR v0.2 /
  BCS v0.1 / Primitive v0.2 / lw 0.1 未改。

## 依据与边界

- 提案 `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §4.1 Java 行
  原文拒绝条件：`注解处理生成代码、反射、JNI、框架注入、缺 classpath。禁用处理器
  若改变语义则拒绝，不能声称编译失败由模型造成`。
- 提案 §8 Java 语义差异表（`JA1`–`JA6`）的拒绝/错误变体是本单对照清单；本单
  只验证适配器已实现的显式拒绝规则与 `JA1` 受检加法，`JA2`/`JA3`/`JA6` 行为夹具
  按计划属于 P1-03d（下述“未覆盖项”如实列出，不冒充完成）。
- 本单验收口径来自任务原文：只跑本单拒绝测试 + `tests/test_p1_java_adapter.py`
  的定向常模与 `-O` 双模；不跑全量套件、不跑 D1/D2、不跑冻结全量审计。
- 测试与适配器均只处理调用方传入的受信快照/结构化规则，不加载仓库可执行配置，
  不执行除本地 `javac`/`java` 探测/编译外的命令；测试临时文件只写系统
  `tempfile.TemporaryDirectory()`，不写 `reports/data_factory/runs/`。

## 改动清单

| 文件 | 状态 | 改动 |
|---|---|---|
| `data_factory/language_adapters/java.py` | 修改（最小修复） | 补上空/超大/编码异常输入拒绝、编码锁、目标工具链版本锁、工具链报告一致性校验、无 class 时子状态降级、无效 UTF-8 工具链输出与非法 timeout/路径/导入输入处理 |
| `tests/test_p1_java_rejection.py` | 新增 | 22 项离线负例测试（5 个测试类）；全部用 `unittest` 断言，`-O` 下不丢检查 |
| `reports/data_factory/P1_JA_REJECTION_20261229.md` | 新增 | 本报告 |

边界自查：本单实际只写入/修改了 `data_factory/language_adapters/java.py`、
`tests/test_p1_java_rejection.py` 与本报告三份文件。工作区同时存在其他并行任务的
改动（Go/Rust/TypeScript 适配器及其拒绝测试），本单未触碰。

## 发现并最小修复的适配器缺陷

| # | 文件与符号 | 修复前行为（缺陷） | 最小修复 / 证据原文 |
|---|---|---|---|
| 1 | `java.py::inspect_java_source`（L793） | 空字符串/纯空白源码被当作 `INSPECTED`，未显式拒绝 | 增加 `_reject("EMPTY_SOURCE", "Java source must be nonempty text", field="source")` |
| 2 | `java.py::inspect_java_source`、`verify_java_unit`（L793/L1172） | 源码大小无显式上限，超大输入直接进入后续处理 | 新增 `DEFAULT_MAX_SOURCE_BYTES = 524288` 与显式参数 `max_source_bytes`；超限抛 `JAVA_SOURCE_TOO_LARGE`，详情含 `actual_bytes`/`max_source_bytes` |
| 3 | `java.py::inspect_java_source` | 含孤立代理项（lone surrogate）的源码触发原始 `UnicodeEncodeError` | 捕获 `UnicodeEncodeError` 并抛 `INVALID_SOURCE_ENCODING`（“Java source must be valid UTF-8 text without lone surrogates”） |
| 4 | `java.py::java_build_config`（L709） | 编码未锁定为 UTF-8，`UTF-16`/非法编码可通过配置 | 增加 `if encoding != DEFAULT_ENCODING: _reject("JAVA_ENCODING_MISMATCH", ...)`，与规则表 `-encoding UTF-8` 一致 |
| 5 | `java.py::select_java`（L314） | 目标 `toolchain_version` 文本未校验，`javac 17.0.1` 仍可选中 Java 21 profile | 用 `_JAVA_TOOLCHAIN_LABEL` 解析并校验主版本；不符抛 `JAVA_TOOLCHAIN_MISMATCH`（“target toolchain version does not match Java profile major”） |
| 6 | `java.py::_validate_toolchain_report`（L1080）、`java_evidence`、`_validate_java_evidence_object`（L1423） | 伪造 `AVAILABLE` 报告若保留路径/版本文本但 `javac_major`/`java_major`/`required_major` 为 17，可继续执行并返回 `PASSED`；降级证据还可标记 `compatible=true` | 对 `AVAILABLE` 强制正整数 `required_major`/`javac_major`/`java_major` 并与期望主版本一致，能力标志若存在必须为 true；`java_evidence` 传入期望主版本；降级证据拒绝 `compatible=true`（“degraded evidence cannot be compatible”） |
| 7 | `java.py::verify_java_unit`（L1253） | `javac` 退出 0 但无 `.class` 时，整体 `UNKNOWN` 但 `compile.status` 仍为 `PASSED`（伪造子状态 PASS） | 在无 class 分支先置 `base["compile"]["status"] = "UNKNOWN"`，保留 “javac exited 0 but produced no class files; refusing to claim compilation” |
| 8 | `java.py::_run_version`（L875）、`_run_process`（L1162） | 工具链输出非 UTF-8 字节时 `text=True` 抛原始 `UnicodeDecodeError` | `except` 增加 `UnicodeError`，探测失败返回 `UNKNOWN`，编译输出异常返回 `UNKNOWN`（不伪造 PASS） |
| 9 | `java.py::detect_java_toolchain`（L983）、`verify_java_unit` | `NaN`/`inf`/布尔/字符串 timeout 触发原始 `ValueError`/`OverflowError`/`TypeError` 或误当成有效值 | 统一校验 `timeout_seconds` 为正有限数，非法抛 `INVALID_FIELD` |
| 10 | `java.py::_string_sequence`、`_executable_file`、`inspect_java_source`（imports）、`verify_java_unit`（source_name） | NUL/控制字符可导致原始 `ValueError` 或绕过预期拒绝路径 | 路径/导入拒绝 NUL；`_executable_file` 对 NUL 返回 `None`（工具链缺失 -> `UNKNOWN`）；`source_name` 拒绝控制字符（`INVALID_FIELD`） |

以上修改均在 `java.py` 内，不改变规则表 `JAVA_RULES`、不改变选择/绑定字段、不改变
任何冻结协议；每项均有对应测试（见下节覆盖矩阵）。

## 语义与防伪造核心行为（既有契约复核）

- 永不回落其他语言：`java.py::select_java`（L321）原文
  `_reject("LANGUAGE_CONFLICT", "Java adapter refuses a non-Java selection", ...)`；
  `_selection_is_java` 原文 `_reject("LANGUAGE_CONFLICT", "Java binding requires a Java Selection", ...)`。
- 缺失/不符工具链永不伪造 PASS：`java.py::verify_java_unit`（L1213 起）只有
  `toolchain.get("status") == "AVAILABLE"` 才进入 `javac` 子进程；否则返回
  `status="UNKNOWN"` 且 `compile="UNKNOWN"`、`run/tests="NOT_RUN"`。证据层
  `java_evidence`（L1395）原文 `cannot claim compile/test result without an available toolchain`。
- 行绑定恒为 false：`java.py::bind_java_row`（L1591–1593）原文
  `if bound.get("training_eligible") is not False: _reject("INVALID_JAVA_EVIDENCE", "bound row must carry training_eligible=false")`；
  模块头（L15–16）原文 `Every bound row carries training_eligible=False; no frozen BIR/BCS/lw wire format is changed.`。

## 拒绝测试覆盖矩阵

| 任务要求 | 测试位置（`tests/test_p1_java_rejection.py`） | 覆盖的拒绝/降级断言 |
|---|---|---|
| 错误代码 | `JavaCodeAndTypeRejectionTests.test_syntax_error_fails_or_degrades_never_passes` | 真实 `javac` 有工具链时 `FAILED`；无工具链时 `UNKNOWN`；`run="NOT_RUN"`；`assert_never_pass` |
| 类型错误 | `JavaCodeAndTypeRejectionTests.test_type_error_fails_or_degrades_never_passes`、`test_primitive_wrapper_overload_and_generic_mismatches_rejected`、`test_null_throws_resources_and_integer_boundaries_rejected` | `int`/`Integer` domain 分离；装箱/拓宽不猜（`UNKNOWN_OVERLOAD`）；`List` 缺实参/通配符/未知类型拒绝；null/throws/资源顺序/越界整型拒绝 |
| 版本不符 | `JavaVersionAndToolchainRejectionTests.test_version_mismatch_rejected_at_profile_selection_and_evidence`、`test_target_toolchain_label_mismatch_rejected`、`test_forged_available_toolchain_reports_rejected` | `PROFILE_MISMATCH`、`JAVA_RELEASE_MISMATCH`、`JAVA_TOOLCHAIN_MISMATCH`、`VERSION_MISMATCH` 降级 `UNKNOWN`、伪造 `AVAILABLE` 报告 `INVALID_TOOLCHAIN_EVIDENCE`、非可用工具链声称 `COMPILED`/`PASSED`/`FAILED` 报 `INVALID_JAVA_EVIDENCE` |
| 工具链缺失模拟 | `test_missing_and_partial_toolchain_degrade_unknown`、`test_probe_failure_and_invalid_toolchain_output_degrade_unknown`、`test_compile_failure_empty_output_and_failed_run_never_pass` | 空目录/只有 `javac`/只有 `java` 均 `UNKNOWN`；版本命令非零/不可解析/非 UTF-8 字节/超时均 `UNKNOWN`；假 `javac` 非零退出 `FAILED`；无 `.class` 时整体与 `compile.status` 均 `UNKNOWN`；缺 JUnit jar `tests="UNKNOWN"`；运行失败 `FAILED` |
| 非法输入（空/超大/编码异常） | `JavaIllegalInputRejectionTests.test_empty_whitespace_and_non_text_source_rejected`、`test_oversized_source_rejected_with_explicit_limit`、`test_source_and_encoding_anomalies_rejected`、`test_invalid_source_names_class_names_and_paths_rejected`、`test_invalid_rules_files_rejected`、`test_invalid_timeout_values_rejected` | 空/空白 `EMPTY_SOURCE`；超 `DEFAULT_MAX_SOURCE_BYTES` 或自定义上限 `JAVA_SOURCE_TOO_LARGE`（按 UTF-8 字节数）；孤立代理项 `INVALID_SOURCE_ENCODING`；NUL/控制字符/路径穿越/非法类名/非法规则文件/非有限 timeout `INVALID_FIELD`；非文本源码拒绝 |
| 语义差异拒绝项 | `JavaSemanticDifferenceRejectionTests.test_forbidden_java_features_rejected`、`test_external_imports_require_explicit_classpath`、`test_build_lock_rejects_processor_release_and_encoding_changes` | 注解处理/反射/JNI/框架注入分别报 `ANNOTATION_PROCESSING_REQUIRED`、`REFLECTION_FORBIDDEN`、`JNI_FORBIDDEN`、`FRAMEWORK_INJECTION_FORBIDDEN`；外部 import 缺 classpath 报 `MISSING_CLASSPATH`；非 `none` 处理器报 `ANNOTATION_PROCESSING_FORBIDDEN`；release/encoding 锁定 |
| 永不伪造 PASS | `JavaVersionAndToolchainRejectionTests.test_forged_available_toolchain_reports_rejected`、`test_compile_failure_empty_output_and_failed_run_never_pass`、`JavaCrossLanguageAndBindingRejectionTests.test_forged_pass_and_training_flag_rejected_in_evidence_and_binding` | 所有负例经 `assert_never_pass` 或显式状态断言；`verification_status="PASSED"` 在无可用工具链时拒绝；篡改 `training_eligible=True`/语言/字段均拒绝；未知批次保持 false |
| 永不回落其他语言 | `JavaCrossLanguageAndBindingRejectionTests.test_no_python_fallback_on_types_selection_and_bindings` | Python Selection 进 `select_java`/`java_evidence`/`bind_java_row`/`validate_java_row_binding`/`validate_java_batch` 均 `LANGUAGE_CONFLICT`；`lookup_java_type("str")`/`List<str>` 不查 Python 表，报 `UNKNOWN_JAVA_TYPE` |

## 语义差异清单对照（提案 §4.1 Java 行与 §8 JA1–JA6）

| 项 | 适配器符号 / 行为 | 本单测试状态 |
|---|---|---|
| §4.1 注解处理、反射、JNI、框架注入、缺 classpath | `inspect_java_source` / `_SOURCE_REJECTIONS` / `_IMPORT_RE` | 已覆盖；命中即拒绝并带 `line`、`token`、`source_digest` |
| 基本类型/包装类、泛型实参、重载完整签名、null、throws、资源所有者/关闭顺序 | `lookup_java_type`、`validate_java_type_ref`、`resolve_java_overload`、`validate_java_method_contract` | 已覆盖；缺项、歧义、不匹配均显式拒绝 |
| `JA1` 受检加法（`MAX_VALUE + 1` -> `Overflow`；普通加法回绕单列错误变体） | `java_checked_add`、`java_wrapping_add` | 已覆盖（含 bool/越界输入 `INVALID_JAVA_INT`） |
| `JA4` 资源失败清理 | `validate_java_method_contract` 的资源 owner/close_order 检查 | 已覆盖资源所有者与逆序关闭的结构拒绝；完整“主体异常 + 两次关闭失败/suppressed 时序”行为夹具未在本单声称完成，留待 P1-03d |
| `JA5` 重载续写 | `resolve_java_overload` 的静态类型精确匹配 | 已覆盖 `int` vs `Integer` 不猜装箱/拆箱；续写行为夹具留待 P1-03d |
| `JA2` Map 缺键/null/0 三态、`JA3` ArrayList 复制与 subList 视图、`JA6` 流短路 | 适配器当前没有对应的行为执行器/事实检查 | **未覆盖，未证实**：这三项属于提案 §8 的行为继续任务，不能靠拒绝测试冒充完成；留待 P1-03d |
| `--release`、classpath、模块路径、编码、`-proc:none` 锁定 | `java_build_config`、`java_build_config_from_mapping`、`select_java`、`verify_java_unit` | 已覆盖：release 锁定（`JAVA_RELEASE_MISMATCH`）、编码锁定（`JAVA_ENCODING_MISMATCH`）、处理器禁用（`ANNOTATION_PROCESSING_FORBIDDEN`）、缺 classpath（`MISSING_CLASSPATH`） |

## 真实工具链实测与降级路径

本机实测（2026-12-29）：

- `detect_java_toolchain(required_major=21)` 返回
  `status="AVAILABLE"`、`available=True`、`compatible=True`、`required_major=21`、
  `javac_major=21`、`java_major=21`、`javac_version="javac 21.0.13.1"`、
  `java_version='openjdk version "21.0.13.1" 2026-11-17'`、
  `javac_path="/usr/bin/javac"`、`java_path="/usr/bin/java"`、`training_eligible=False`；
  原文原因 `"javac and java major 21 matched"`。
- 真实 `javac` 编译语法错误 `public class Broken { void f( { }`：`status="FAILED"`、
  `compile.status="FAILED"`、`returncode=1`、`run.status="NOT_RUN"`；
  真实类型错误 `int x = "not-an-int"` 同样 `FAILED`，stderr 含
  `error: incompatible types: String cannot be converted to int`。
- 缺失模拟（空 `env_path`、仅 `javac`、仅 `java`）、版本不符（fake `javac/java` 21
  对 `required_major=22`）、探测失败（非零/不可解析/非 UTF-8 字节/超时）全部返回
  `UNKNOWN` 或 `VERSION_MISMATCH`；`verify_java_unit` 对不可用工具链保持
  `compile="UNKNOWN"`、`run/tests="NOT_RUN"`。假工具链仅用于验证控制流与拒绝分支，
  不代表正式生产认证。

## 验收数据（定向，不跑全量）

执行目录：仓库根目录；Python：`.venv-df/bin/python`。

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -m unittest tests.test_p1_java_adapter tests.test_p1_java_rejection` | `Ran 54 tests ... OK`（rc=0；32 既有 + 22 新增，无 skip） |
| `.venv-df/bin/python -O -m unittest tests.test_p1_java_adapter tests.test_p1_java_rejection` | `Ran 54 tests ... OK`（rc=0；`-O` 下全部断言仍执行） |

说明：上表是本单 + 该语适配器的定向双模验收；按任务要求**未运行**全量 460 常模/
`-O`、D1/D2 与冻结全量审计，不能将定向 54 项通过表述为全量通过。

## 测试改动清单

- 新增 `tests/test_p1_java_rejection.py`（22 tests，5 个测试类）：
  - `JavaCodeAndTypeRejectionTests`（4）：语法错误、类型错误、原始/包装/泛型/重载、null/throws/资源/整型边界；
  - `JavaSemanticDifferenceRejectionTests`（3）：禁用 Java 特性、外部 import/classpath、构建锁（含编码）；
  - `JavaVersionAndToolchainRejectionTests`（7）：版本链路、目标工具链标签、缺失/部分工具链、伪造 `AVAILABLE` 报告、探测失败/非 UTF-8 输出、编译/运行/JUnit 失败、非法 timeout；
  - `JavaIllegalInputRejectionTests`（5）：空/非文本、超大（字节上限）、编码异常、文件/类名/路径非法、规则文件非法；
  - `JavaCrossLanguageAndBindingRejectionTests`（3）：Python Selection 回落拒绝、伪造 PASS/篡改/`training_eligible=True` 拒绝、未知批次保持 false。
- 未修改、未跳过、未放宽任何既有测试或断言；`tests/test_p1_java_adapter.py` 的 32 项原样通过。
- 新增测试不使用裸 `assert`，不调用网络、教师 API、不读 `.env`/密钥；临时文件只写系统临时目录。

## 对 BIR / BCS 机制的改动

- **无**。未改 `behavior_proto/`、`data_factory/profile_registry.py`、
  `data_factory/profile_binding.py`、`data_factory/language_adapters/python.py`、
  `data_factory/lightweight.py`、任何冻结 Schema/校验器/覆盖口径，也未改
  `TODO.md` 或 `configs/`。
- `profile_binding` 与 `java_evidence` 是工厂内部旁表，位于冻结 BIR v0.2 / BCS v0.1 /
  lw 0.1 线格式之外；`java.py` 模块头（L15–16）原文
  `Every bound row carries training_eligible=False; no frozen BIR/BCS/lw wire format is changed.`；
  `bind_java_row`（L1591–1593）原文
  `if bound.get("training_eligible") is not False: _reject("INVALID_JAVA_EVIDENCE", "bound row must carry training_eligible=false")`。
- 所有绑定行、证据、工具链回执与选择记录保持 `training_eligible=false`；正式训练导出
  继续保持关闭；未审批任何 Primitive 安装。

## 未运行项与如实说明

- 未运行全量 460 常模/`-O`、D1/D2、冻结全量审计：按本单验收口径仅跑本单 +
  `tests/test_p1_java_adapter.py` 定向双模；不声称全量通过。
- `JA2`/`JA3`/`JA6` 的行为执行夹具与 `JA4`/`JA5` 的完整失败/续写行为未在本单实现，
  属于 P1-03d 工作；本单只声明适配器现有拒绝/降级规则的测试结果，不把未实现的行为
  写成已完成。
- 未调用真实教师 API，未读取 `.env`/密钥，未执行 `git add`/`commit`/`push`，未修改
  `TODO.md` 或本单三文件之外的任何文件；工作区中其他并行任务文件未触碰。
