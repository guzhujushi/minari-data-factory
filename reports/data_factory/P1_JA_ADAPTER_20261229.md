# P1 备料：Java 适配器 + 逐行绑定报告（2026-12-29）

## 结论

- 已完成 P1 Java 备料。本单单次只新增三份文件：
  `data_factory/language_adapters/java.py`、
  `tests/test_p1_java_adapter.py`、本报告
  `reports/data_factory/P1_JA_ADAPTER_20261229.md`。未修改任何已跟踪文件，
  未改 `python.py` / `lightweight.py` / 既有测试 / 配置 / TODO。
- Java profile 注册、构建目标选择、逐行 `profile_binding` + `java_evidence`
  旁表绑定和批次校验均已落地；`.java` 后缀不单独决定选择，永不回落 Python，
  缺表、未知类型、未命中重载、缺失合同字段均显式拒绝。
- 本机工具链实测：`javac` 与 `java` 均不在 PATH（`javac -version` /
  `java -version` 均返回 `command not found`）。`detect_java_toolchain` 返回
  `status="UNKNOWN"`、`reason="missing toolchain executable(s): javac, java"`，
  不伪造编译/测试通过；有工具链时通过真实 `javac`/`java` 子进程校验。
- 定向验收双模通过：常模与 `-O` 均为 `Ran 55 tests ... OK (skipped=1)`，
  含本单 28 项（1 项真实 JDK 测试因本机无 JDK 跳过）与 02b（12 项）/02c（15 项）
  回归。按本单要求未跑全量 460、D1/D2、冻结全量审计；本报告不宣称这些项目通过。
- `training_eligible=false` 始终写入绑定行；正式导出保持关闭；冻结的
  BIR v0.2 / BCS v0.1 / lw 0.1 未改；未调用教师 API，未读取 `.env` 或密钥，
  未执行 `git add` / `commit` / `push`。

## 改动清单

| 文件 | 状态 | 用途 |
|---|---|---|
| `data_factory/language_adapters/java.py` | 新增 | Java 21 profile、规则表、选择/注册、逐行绑定、语义检查、工具链探测/真实调用 |
| `tests/test_p1_java_adapter.py` | 新增 | 本单 28 项离线定向测试（正常模式与 `-O` 均通过） |
| `reports/data_factory/P1_JA_ADAPTER_20261229.md` | 新增 | 本实现报告 |

边界核验：`git diff --name-only` 输出为空（无已跟踪文件被修改）；
`grep -n -w -E "flatten|chain|from_iterable" data_factory/language_adapters/java.py tests/test_p1_java_adapter.py`
无命中（`exit=1`）。

## Java Profile 注册与逐行证据绑定

- 规则表为模块内显式 `JAVA_RULES`（`data_factory/language_adapters/java.py::JAVA_RULES`，
  L73 起），包含 `"id": "java-21"`、`"revision": 1`、`"language_version": "21"`、
  24 个类型条目、9 组显式规则和工具链约束。因本单只允许新增三文件，不新增
  `configs/` 或 `behavior_proto/data/*.json` 文件；如需外部规则文件，可选
  `rules_path` 显式传入并按其原始字节 SHA-256 计算 `rules_digest`。
- `data_factory/language_adapters/java.py::java_profile_description`（L220）原文：
  `"""Build the Java ProfileDescription from the explicit rules table."""`
  缺 `id`/`revision`/`types`/`rules`/`toolchain`、非法版本、非法能力或语言不是
  Java 时显式拒绝；`register_java_profile` 必须显式注册，未注册选择返回
  `UNREGISTERED_PROFILE`。
- `data_factory/language_adapters/java.py::select_java`（L307）原文：
  `"""Select a Java build binding; the .java extension alone never decides."""`
  并在选中后强制：`_reject("LANGUAGE_CONFLICT", "Java adapter refuses a non-Java selection", ...)`
  （L315）。即使同一 Registry 已注册 Python profile，`select_java` 对 Python
  目标也只会拒绝，不会返回 Python Selection。
- `select_java` 还校验选中身份与 Java profile 的 `profile_id`/`revision`/
  `rules_digest` 一致，并要求目标 `java` 配置中的 `--release` 等于 profile
  `language_version`；否则报 `PROFILE_MISMATCH` 或 `JAVA_RELEASE_MISMATCH`。
- 逐行绑定入口为 `data_factory/language_adapters/java.py::bind_java_row`（L1353），
  原文：`"""Return a new row carrying profile_binding plus Java evidence."""`。
  它复用既有 `profile_binding.bind_row` 生成 `profile_binding`，再写入独立的
  `java_evidence` 旁表；`validate_java_row_binding`（L1342）和
  `validate_java_batch`（L1390）同时校验二者与批次身份。
- 所有绑定行与导出均保持 `training_eligible=False`。`java.py` 模块头原文（L13）：
  `Every bound row carries training_eligible=False; no frozen BIR/BCS/lw wire`
  `format is changed.`；`bind_java_row` 复核 `bound.get("training_eligible") is not False`
  时拒绝（L1385）。

## Java 语义差异的显式检查/拒绝（对照提案 §4.1 Java 专节）

| 提案差异 | 实现符号 | 显式检查 / 拒绝行为 | 原文证据 |
|---|---|---|---|
| 基本类型与包装类不可混同 | `lookup_java_type`、`JAVA_RULES["types"]` | `int` 为 `primitive`，`Integer` 为 `wrapper`，domain 不同；未知类型报 `UNKNOWN_JAVA_TYPE`；整表缺失报 `MISSING_FIELD` | `java.py:73` `JAVA_RULES = {`；表内 `"int": {"kind": "primitive", ... "boxed": "Integer"}` |
| 重载完整签名与静态类型 | `resolve_java_overload`（L444） | 要求 `signature == name(parameter_types)`；只接受精确参数匹配；不猜装箱/拆箱/拓宽；零命中报 `UNKNOWN_OVERLOAD`，重复精确签名报 `AMBIGUOUS_OVERLOAD` | L494：`"no exact overload; implicit boxing, unboxing or widening is never guessed"` |
| 泛型实参与原始类型 | `validate_java_type_ref` | `List`/`Map` 必须显式实参；数量不符报 `INVALID_GENERIC_ARGUMENTS`；通配符/边界报 `UNSUPPORTED_JAVA_TYPE`；未知实参报 `UNKNOWN_JAVA_TYPE` | `java.py:356` `def lookup_java_type(...)`；`validate_java_type_ref` 中 `MISSING_GENERIC_ARGUMENTS` 分支 |
| null 约定 | `_validate_java_null_entry`、`validate_java_method_contract`（L531） | 缺 `return`/`argN` 键报 `MISSING_NULL_CONTRACT`；`nullable=False` 且 `match=dynamic` 报 `INVALID_NULL_CONTRACT`；primitive 声明 nullable 同样拒绝 | L517：`"nullable=false with match=dynamic cannot imply non-null"` |
| throws 显式声明 | `validate_java_method_contract` | `throws` 为必填字段；缺失报 `MISSING_CONTRACT_FIELD`；非显式序列报 `INVALID_FIELD`；不自动推断受检异常 | `java.py:531` 合同必填元组含 `"throws"` |
| 资源所有者与关闭顺序 | `validate_java_method_contract` | 每个 resource 必须有 `name`/`type`/`owner`；类型须在类型表标 `closeable`；`close_order` 必须为打开顺序的逆序，缺失报 `MISSING_RESOURCE_OWNER`，顺序错误报 `INVALID_RESOURCE_ORDER` | `java.py:601` 起 `RESOURCE_TYPE_NOT_CLOSEABLE` / `close_order` 检查 |
| JA1 受检加法 | `java_checked_add`、`java_wrapping_add` | `int` 越界映射 `Overflow`（`MAX_VALUE + 1`），`-1 + 1` 返回 `Ok`/`0`；普通加法回绕单列为错误变体；拒绝 bool/越界输入 | `java.py:638` 起 `java_checked_add`；`"status": "Overflow"` |
| 注解处理/反射/JNI/框架注入 | `inspect_java_source`（L764） | 源文本命中禁用构造即拒绝，带 `line`/`token`/`source_digest`；不做“先编译再看”的猜测 | L735：`("ANNOTATION_PROCESSING_REQUIRED", "annotation processing", ...)` 等四项 |
| 缺 classpath / 模块路径 | `inspect_java_source` | 非 JDK import 且既无 classpath 也无 `jpms_path` 时报 `MISSING_CLASSPATH`，列出缺失 import | L787：`_reject("MISSING_CLASSPATH", "non-JDK imports require an explicit classpath or jpms path", ...)` |
| 构建锁 `--release`、编码、`-proc:none` | `java_build_config`、`java_build_config_from_mapping` | 目标必须显式提供 `release`/`encoding`/`processor_mode`/`classpath`/`jpms_path`；处理器模式非 `none` 直接报 `ANNOTATION_PROCESSING_FORBIDDEN`；`--release` 必须与 profile 版本一致 | `java.py:708` 起 `flags = ("-proc:none", "--release", release, "-encoding", encoding)` |

## 工具链实测状态与降级路径

本机实测（2026-12-29）：

- `which javac` / `which java` 无输出；
- `javac -version` 返回 `/bin/bash: line 1: javac: command not found`；
- `java -version` 返回 `/bin/bash: line 1: java: command not found`；
- 以空临时目录调用 `detect_java_toolchain(env_path=tmp)` 返回
  `status="UNKNOWN"`、`available=False`、`compatible=False`、
  `toolchain_version=None`、`reason="missing toolchain executable(s): javac, java"`。
  （对应测试 `JavaToolchainTests.test_missing_toolchain_degrades_to_unknown_with_reason`。）

降级与拒绝路径（均不伪造通过）：

| 情况 | 行为 | 证据 |
|---|---|---|
| javac 或 java 缺失 | `detect_java_toolchain` 返 `UNKNOWN` + 缺失原因；`verify_java_unit` 返 `status="UNKNOWN"`、`compile.status="UNKNOWN"`、`run/tests="NOT_RUN"` | `java.py:869`：`"missing toolchain executable(s): "`；L1014 起非 AVAILABLE 分支 |
| 版本不符（非 21） | `status="VERSION_MISMATCH"`、`compatible=False`、`compile_capable=False`；`verify_java_unit` 降级 `UNKNOWN` 并保留 mismatch 原因 | `java.py:895`：`"toolchain version mismatch: javac major %s, ..."` |
| 伪造 AVAILABLE 报告 | 缺 `javac_path`/`java_path`/`toolchain_version` 或 `compatible=False` 时报 `INVALID_TOOLCHAIN_EVIDENCE` | `java.py:915` `_validate_toolchain_report`；L932 起 |
| 真实 javac 非零退出 | `status="FAILED"`、`compile.status="FAILED"`，记录 returncode/stderr，`run="NOT_RUN"`（真实编译失败，非基础设施不可用） | `java.py:1047` 起 |
| javac 退出 0 但无 `.class` | 返 `status="UNKNOWN"`，原因 `produced no class files; refusing to claim compilation` | `java.py:1057` |
| 请求 JUnit 但缺 jar | 编译可 `PASSED`，但 `tests.status="UNKNOWN"`、整体 `status="UNKNOWN"`，绝不声称测试通过 | `java.py:1067` |
| 有 JDK 21 且版本匹配 | `verify_java_unit` 真实调用 `javac -proc:none --release 21 -encoding UTF-8 ...`，随后 `java -cp ... <main_class>` 或显式 `junit_jar` 的 ConsoleLauncher | `java.py:981` `def verify_java_unit(...)`；L1030/L1073/L1096 |
| 证据侧企图无工具链报 PASSED | `java_evidence` / `_validate_java_evidence_object` 均拒绝 `verification_status in (COMPILED, PASSED, FAILED)` 且工具链非 AVAILABLE | `java.py:1197`、`java.py:1312` |

有工具链时的真实调用链已用受控临时假 `javac`/`java` 脚本测试（确认
`-proc:none`、`--release 21`、`-encoding UTF-8` 参数传入真实子进程并正确读取
返回码）；真实 JDK 测试 `test_real_jdk_compile_and_run_when_available` 因本机无
JDK 21 跳过，未在本机声称真实 JDK 编译结果。假脚本仅用于测试调用管线，不代表
生产认证。

## 对 BIR/BCS 机制的改动

- 无。未改 `behavior_proto/`、`data_factory/profile_registry.py`、
  `data_factory/profile_binding.py`、`data_factory/language_adapters/python.py`、
  `lightweight.py`、任何冻结 Schema、校验器或覆盖口径。
- `profile_binding` 与新增 `java_evidence` 都是工厂内部旁表子字典，位于冻结
  BIR v0.2 / BCS v0.1 / lw 0.1 线格式之外；`Selection.to_dict()` 仍返回
  `training_eligible=False`。正式训练导出保持关闭，冻结不动。

## 测试改动清单

- 新增 `tests/test_p1_java_adapter.py`（28 项）：Java profile 规则/摘要/拒绝、
  Registry 显式注册与无 Python 回落、目标构建证据与配置、类型表/泛型/重载/
  null/throws/资源/受检加法、源文本禁用构造与缺 classpath、工具链探测/降级/
  真实子进程调用、逐行 `profile_binding` + `java_evidence` 绑定与篡改/跨版本/
  批次拒绝、子进程隔离导入测试。
- 未修改、未跳过、未放宽任何既有测试；仅 `test_real_jdk_compile_and_run_when_available`
  在本机因 `"JDK 21 not installed on this host"` 跳过（1 项）。
- 测试代码不使用裸 `assert`（在 `-O` 下不会丢失检查）；隔离子进程测试在父进程
  `-O` 时同样传 `-O`，覆盖双模。

## 验收数据

定向测试双模（未跑全量，按本单要求）：

```text
$ .venv-df/bin/python -B -m unittest tests.test_p1_java_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections
Ran 55 tests in 0.325s
OK (skipped=1)

$ .venv-df/bin/python -O -B -m unittest tests.test_p1_java_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections
Ran 55 tests in 0.754s
OK (skipped=1)
```

分文件计数（常模；`-O` 结果相同）：

- `tests.test_p1_java_adapter`：28 tests，OK (skipped=1)
- `tests.test_p0_02b_python_adapter_binding`：12 tests，OK
- `tests.test_p0_02c_four_rejections`：15 tests，OK

## 未运行项与剩余缺口（如实披露）

- 未运行全量 460 常模/`-O`、D1/D2、冻结全量审计：本单验收明确只跑本单 +
  02b/02c 定向回归；不将定向通过表述为全量通过。
- 本机无 JDK，真实 JDK 21 编译/运行测试被跳过；生产上必须由具备 JDK 21 的受控
  环境重新跑该测试并保留实际 `javac`/`java` 版本与输出。
- 提案 Java 专节的 `JavacTask.parse/analyze`、`Trees/Types/Elements` 语义 API 与
  JA1–JA6 独立单模块/JUnit 行为夹具属于后续 P1-03（Java 单模块）工作；本单落地
  的是 P1 备料层的显式规则表、选择/绑定边界、静态拒绝与真实工具链探测/调用入口，
  未声称已完成 JA1–JA6 的行为级验收。


---

## 更正记录（2026-12-29：P1-03b Java 真实工具链校验切换）

### 结论

- 本单完成 P1-03b：`data_factory/language_adapters/java.py::detect_java_toolchain`
  现可识别本机真实 JDK 21，并在工具链 `AVAILABLE` 时由
  `verify_java_unit` 走真实 `javac` 编译/类型检查与真实 `java` 运行/JUnit
  ConsoleLauncher 调用；工具链缺失或不兼容时继续显式降级 `UNKNOWN` /
  `VERSION_MISMATCH`，不伪造编译或测试通过。
- 对上一节（P1-03a 报告）的更正：当时本机确实没有 `javac`/`java`，因此记录为
  “本机无 JDK、真实 JDK 测试跳过”；现在（2026-12-29 复测）本机已安装 OpenJDK 21，
  该历史结论仅代表 P1-03a 当时状态，现由本节实测结果取代。历史正文按规则保留未改。
- 本单只改了三份文件：`data_factory/language_adapters/java.py`、
  `tests/test_p1_java_adapter.py`、本报告；未改其他既有代码/测试/TODO/配置。
  （工作区中同时存在其他并行任务的未提交改动，如 Go/TS 适配器，本单未触碰。）
- `training_eligible=false` 仍然恒置；正式导出保持关闭；冻结的 BIR v0.2 /
  BCS v0.1 / lw 0.1 未动；未调用教师 API；未读取 `.env` 或密钥；未执行
  `git add` / `commit` / `push`。

### 真实工具链版本与探测实测

本机实测（2026-12-29，非交互 shell 同样可解析）：

- `javac -version`：`javac 21.0.13.1`
- `java -version`：`openjdk version "21.0.13.1" 2026-11-17`
  （`OpenJDK Runtime Environment (build 21.0.13.1+2-1-24.04.1-Ubuntu)`）
- 解析路径：`/usr/bin/javac`、`/usr/bin/java`
  （真实目标位于 `/usr/lib/jvm/java-21-openjdk-amd64/bin/`）。
- `detect_java_toolchain(required_major=21)` 实测返回：
  `status="AVAILABLE"`、`available=True`、`compatible=True`、
  `required_major=21`、`javac_major=21`、`java_major=21`、
  `javac_version="javac 21.0.13.1"`、
  `java_version='openjdk version "21.0.13.1" 2026-11-17'`、
  `toolchain_version="javac 21.0.13.1"`、`compile_capable=True`、
  `run_capable=True`、`junit_capable=False`、`training_eligible=False`，
  `reason="javac and java major 21 matched"`。
- `JAVA_HOME` 未设置也可通过 PATH 命中；非交互空 PATH 实测由默认 JDK 目录回退
  命中 `/usr/lib/jvm/java-1.21.0-openjdk-amd64/bin/{javac,java}`，同样
  `status="AVAILABLE"`（`javac 21.0.13.1`）。
- 关于 PATH（含题注中的 node 路径）：Java 适配器不调用 node/tsc；本单按
  “稳健定位或显式记录”处理 `javac`/`java`：解析顺序为显式参数 →
  显式 `env_path`（仅该路径，供缺失降级测试隔离）→ 进程 PATH →
  `JAVA_HOME`/`JDK_HOME` → `JAVA_TOOLCHAIN_PATH` → 常见 JDK 目录
  （`/usr/lib/jvm/*/bin`、`/usr/local/openjdk*/bin`、`/opt/java/*/bin`、
  `~/.sdkman/...`、`~/.asdf/...`、`~/.jdks/...`），并在报告中记录实际解析到的
  `javac_path`/`java_path`；缺失时在 `reason` 中记录搜索范围。
- 官方 JUnit Console Launcher jar 本机未安装（`junit_capable=False`）；真实
  JUnit 分支的测试仅用本机 `javac` 编译的本地 fixture jar 验证 `java` 子进程
  调用与退出码分支，明确不是正式 JUnit，不作为生产认证证据。

### 改动清单（P1-03b）

| 文件 | 改动 |
|---|---|
| `data_factory/language_adapters/java.py` | `detect_java_toolchain` 增加 PATH / `JAVA_HOME` / `JDK_HOME` / `JAVA_TOOLCHAIN_PATH` / 常见 JDK 目录的稳健解析与候选对逐个探测（优先命中 required_major=21）；`javac_path`/`java_path` 与搜索范围写入报告；缺失、探测失败、无法解析、版本不符分别显式返回 `UNKNOWN`/`VERSION_MISMATCH` 与原因。`verify_java_unit` 真实调用路径未改语义。 |
| `tests/test_p1_java_adapter.py` | 删除真实 JDK 测试的 `skipUnless`/`skipTest`：有 JDK 时实测真实编译与运行，无 JDK 或版本不符时断言显式降级；新增 4 项（PATH/JAVA_HOME 解析、真实类型检查失败与版本不符、真实 JUnit ConsoleLauncher 路径 fixture、真实工具链证据字段）。 |
| `reports/data_factory/P1_JA_ADAPTER_20261229.md` | 追加本“更正记录”节，注明真实工具链版本、探测/降级/实测结果与测试改动。 |

### 真实编译 / 类型检查 / 运行 / 测试路径实测

工具链 `AVAILABLE` 时实测结果：

| 场景 | 实测结果（javac 21.0.13.1 / java 21.0.13.1） |
|---|---|
| 真实编译+运行 `Hello` | `verify_java_unit(... main_class="Hello")` 返回 `status="PASSED"`；`compile.status="PASSED"`、`returncode=0`；`run.status="PASSED"`、`returncode=0`；stdout 为 `REAL_OK\n`；实际 argv 含 `-proc:none --release 21 -encoding UTF-8`。 |
| 真实类型检查失败 | `int x = "not-an-int"` 交真实 `javac`：`status="FAILED"`、`compile.status="FAILED"`、`returncode=1`、`run.status="NOT_RUN"`；stderr 含 `error: incompatible types: String cannot be converted to int`。未伪造通过。 |
| 真实版本不符降级 | 以本机 javac/java 显式路径、`required_major=22` 探测：`status="VERSION_MISMATCH"`、`compatible=False`、`compile_capable=False`；传入 `verify_java_unit` 返回 `status="UNKNOWN"`、`compile.status="UNKNOWN"`，`reason` 含 `version mismatch`。 |
| 真实 JUnit 路径（缺 jar） | `test_class="MainTest"` 但未传 `junit_jar`：`compile.status="PASSED"`、`tests.status="UNKNOWN"`、整体 `status="UNKNOWN"`，`reason="JUnit launcher jar is unavailable; compile passed but tests were not run"`；绝不声称测试通过。 |
| 真实 JUnit ConsoleLauncher 分支（fixture jar） | 用本机 `javac` 把本地 `ConsoleLauncher` fixture 编译为 jar 后，真实 `java -cp ... org.junit.platform.console.ConsoleLauncher --select-class ...` 退出 0 → `tests.status="PASSED"`（stdout 含 `FIXTURE_CONSOLE_OK`）；退出 1 → `tests.status="FAILED"`、整体 `status="FAILED"`。**这是本地 fixture，不是官方 JUnit，不作正式生产证据。** |
| 真实工具链 → 证据绑定 | `verify_java_unit` 的 `PASSED` 回执绑定到行后 `java_evidence.toolchain_status="AVAILABLE"`、`verification_status="PASSED"`、`degraded=False`、`training_eligible=False`；`validate_java_row_binding` 通过。 |

工具链缺失 / 注入降级覆盖（仍保留）：

| 场景 | 断言 |
|---|---|
| 显式空 `env_path` | `detect_java_toolchain(env_path=tmp)` 返回 `status="UNKNOWN"`，`reason` 含 `missing toolchain` 与搜索范围；`verify_java_unit` 返回 `UNKNOWN`，`compile.status="UNKNOWN"`、`run.status="NOT_RUN"`。 |
| PATH 为空、`JAVA_HOME` 指向假 JDK | 测试中清空 PATH 并临时设置 `JAVA_HOME`，probe 仍从 `JAVA_HOME/bin` 找到并返回 `AVAILABLE`；同一测试再传空 `env_path` 仍隔离为 `UNKNOWN`。 |
| 假 javac 非零退出 / 退出 0 但无 class | 现有假脚本测试保留：分别得到 `FAILED` 与 `UNKNOWN`（`produced no class files`），不伪造通过。 |
| 伪造 `AVAILABLE` 报告 | 缺 `javac_path`/`java_path`/`toolchain_version` 或 `compatible=False` 仍报 `INVALID_TOOLCHAIN_EVIDENCE`；`java_evidence` 仍拒绝无可用工具链时声称 `COMPILED/PASSED/FAILED`。 |
| 版本不符注入报告 | 现有 `test_version_mismatch_degrades_and_forged_report_rejected` 保留：`VERSION_MISMATCH` 降级 `UNKNOWN`，伪造被拒。 |

### 测试改动清单

- 修改 `tests/test_p1_java_adapter.py::JavaToolchainTests.test_real_jdk_compile_and_run_when_available`：
  移除 `@unittest.skipUnless(...)` 与 `self.skipTest(...)`；有 JDK 21 时实测真实编译/运行并断言
  `PASSED`、返回码与 stdout；无 JDK 或版本不符时断言 `UNKNOWN`/`VERSION_MISMATCH`
  与显式降级，不再 skip。
- 新增 4 项测试（同一测试文件）：
  - `test_probe_resolves_java_home_and_keeps_env_path_isolated`
  - `test_real_toolchain_evidence_records_available_version`
  - `test_real_toolchain_type_check_and_version_mismatch`
  - `test_real_toolchain_junit_console_path_with_fixture_jar`
- 未跳过、未放宽任何断言；原有 28 项测试全部保留（新增后本文件 32 项）。
  测试代码不使用裸 `assert`，`-O` 下同样执行全部检查。

### 验收数据（定向，不跑全量）

```text
$ .venv-df/bin/python -B -m unittest tests.test_p1_java_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections
Ran 59 tests in 4.562s
OK

$ .venv-df/bin/python -O -B -m unittest tests.test_p1_java_adapter tests.test_p0_02b_python_adapter_binding tests.test_p0_02c_four_rejections
Ran 59 tests in 5.031s
OK
```

分文件计数：`tests.test_p1_java_adapter` 32 项、`tests.test_p0_02b_python_adapter_binding`
12 项、`tests.test_p0_02c_four_rejections` 15 项，合计 59 项；常模与 `-O` 均
`OK`（0 skipped，真实 JDK 项在本机实际执行）。

### 未运行项与边界（如实披露）

- 按本单口径只跑“本单 + 02b/02c”定向双模，未跑全量 460 常模/`-O`、D1/D2、
  冻结全量审计；不将定向通过表述为全量通过。
- 本机没有官方 JUnit Console Launcher jar（`junit_capable=False`），真实 JUnit
  正式库测试未执行；仅用本地编译 fixture jar 验证了 `java` 子进程调用与退出码
  分支，正式 JUnit 行为留待具备 jar 的环境复验。
- 未改 BIR/BCS/lw 冻结格式与校验器，未改 coverage 口径，未批准任何新 Primitive，
  正式导出保持关闭；`training_eligible=false` 始终写入。
- 自查：对 `data_factory/language_adapters/java.py` 与 `tests/test_p1_java_adapter.py`
  执行 `grep -n -w -E "flatten|chain|from_iterable"` 无命中（`exit=1`）。
