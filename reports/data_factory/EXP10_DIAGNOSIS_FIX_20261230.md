# EXP-10 失败归因与修复（2026-12-30）

JA01、TS-ZOD-01、TS-ZOD-02 的六份历史 L3 候选均复现公开编译失败。JA02、PY-01 的历史候选通过公开检查，独立 oracle 分别复现 9/10、12/13。已补齐实现 guide 和公开反馈路径。TS-ZOD-01 对已提示命名空间的重复误用是本次的模型执行信号，修复后的真实教师表现待实测。本次真实教师调用 **0**，`training_eligible=false`。

## 逐题归因

下表的响应编号为 Store 工件 SHA-256 前 12 位。R1 指 [首轮 summary](runs/exp10-expansion-20261230-r1/summary.json)，R2 指 [TS-ZOD-02 编码修复后 summary](runs/exp10-ts-zod-02-20261230-surrogate-r2/summary.json)。以相应目录 `index.sqlite::rd09_school_calls` 的 `request_ref`、`raw_ref` 和 `response_ref` 对照 L3 请求、原始 HTTP 响应和适配后的 Stage 输出，核验八组工件摘要与响应内容一致。失败检查以 `rd09_events::L3_LOCAL_FAILURE_FLOWBACK` 的 `check_ref` 核对。

| 题目 | 历史结果 | 归因与修复 |
|---|---|---|
| JA01 | R1 两轮 0/4。原始响应 `7e0ea1c515a9`、`f15ca250a621`。 | **guide 缺口，兼有候选实现偏离。** 首轮 L2 plan 与 L3 都写了 `NumberLimits.isStrictlyValidJsonNumber`，但 `expansion_trial.py::_JAVA_SUPPORT_NUMBER_LIMITS` 的可用静态接口是 `parseBigDecimal`、`parseBigInteger`。第二轮请求 `636213885bdd` 已带 `previous_public_check`，候选移除了该调用，却把新增的双参构造器设为 `private`。原 `TARGET_CATALOG["JA01"].code_contract` 只写了 “both constructors”。新 guide 明确两种构造器均为公开接口、延迟解析以及可用的依赖接口，并明确字符串比较和序列化语义。 |
| TS-ZOD-01 | R1 两轮 0/6。原始响应 `4f52cc5cbadb`、`92a3e72306f6`。 | **源码定位不足，另有模型执行信号。** 首轮 `TS2304: Cannot find name 'nanoidOfLength'` 指向拼装后的 `schemas.ts`。第二轮请求 `2aef7ab42888` 已带该诊断，guide 原来也写了 “regexes.nanoidOfLength”。模型仍用裸函数名，并新增 `core.$ZodStringFormat`。新 guide 明确 `TypeScriptValidator.validate` 的文件边界、命名空间导入、本地初始化入口和原 `def` 对象的交接。两轮实际都止于编译。另经离线对照，只调换等价字符范围顺序，`_TS_RUNNER_ZOD01` 的 `source === String(item.pattern)` 会使 6 项变为 4 项通过。guide 提示 `RegExp.source` 是可观察量，保留现有规则。 |
| TS-ZOD-02 | R1 编码失败，L3 调用 0。R2 两轮 0/7，原始响应 `a51b2886fbf0`、`eb600ad5052d`。 | **guide 和诊断接线缺口，兼有修订偏离。** R2 首轮把 `_whenHasLength` 当成注册回调的函数。第二轮请求 `3d7ac056149c` 包含 `checks.ts(23,24): error TS2554: Expected 1 arguments, but got 2.`；修订计划把它解释成构造器初始化回调的参数个数，候选又引入 `inst._def`。`expansion_trial.py::_TS_ZOD02_CHECKS_PRELUDE` 实际定义 `_whenHasLength(payload)`，并由 `$ZodCheck.init` 建立 `inst._zod`。新 guide 给出这组接口边界，诊断附实际出错行及段内行列。既有孤立代理编码修复已让 R2 到达 L3。 |
| JA02 | R1 公开 5/5，oracle 9/10。原始响应 `f2c79f1a08c3`。 | **已公开语义未传到实现节点。** `TARGET_CATALOG["JA02"].behavior_contract` 原有 “Number has unsupported scale: ” 和原始字符串规则。L3 请求 `f3a6b892e7a5` 的实现契约及经验证计划仅写了拒绝的边界。候选确实抛出异常，但拼入了计算后的 scale，违背已有消息契约。向实现 guide 补传通用异常契约。未证实这是独立的模型能力缺口。 |
| PY-01 | R1 公开 6/6，oracle 12/13。原始响应 `928ec3600646`。 | **已公开语义未传到实现节点。** `TARGET_CATALOG["PY-01"].behavior_contract` 原有 “If no standard stream is attached, it returns without raising.” L3 请求 `4a5863cfe521` 的实现契约及经验证计划缺这条。候选拿到空流后调用 `write`，离线重放复现 `NoneType` 异常。向实现 guide 补传默认流缺失时直接返回的规则。未证实这是独立的模型能力缺口。 |

JA01 有一处额外的隔离问题。`JavaValidator.validate` 的 `harness = _JAVA_HARNESS.replace(...).replace(...)` 在公开模式也把完整 harness 交给 javac。R1 第二轮存档的诊断因此回显了独立检查的生成源码。它出现在第二轮响应后的校验工件，没有第三轮 L3 请求。现有编译门槛保留，教师侧反馈仅保留公开 API 编译提示。

## 改动与验收

- `data_factory/expansion_trial.py::TARGET_CATALOG` 补齐五题的实现契约，L1 实现节点 guide、L2 规划和 L3 继续使用同一份 `code_contract`。补齐两个 TypeScript 遮蔽骨架漏掉的段闭合标记。教师根据公开语义与输入生成实现。
- `TypeScriptValidator.validate` 与 `_ts_candidate_locations` 使用同一份分段和预置源码映射，给出编译器文件、行列、段名、段内行号和出错的候选源码行。`ExpansionRunner._run_l3` 将筛选后的检查证据落入现有公开检查工件，L2 回流和第二轮 L3 读取同一份证据。完整的失败结果留在本地事件中。
- `_public_case_inputs` 只投影公开用例输入。`_public_check_evidence` 保留判定、用例状态和可见诊断，隔离 Java 生成检查片段及 Python 失败日志中的期望值。`ExpansionRunner._check_l2` 复用既有检查结果，将绑定修订反馈限制为需要补齐、移除或重算的字段。
- `tests/test_expansion_trial.py` 新增三项回归。公开失败编排覆盖 Java 私有构造器和两种 TypeScript 编译错误，并检查回流接线、段内位置和无答案投影。两个近失变体保留原公开通过和 oracle 失败分数。Python 运行期失败保留实际输出。既有代理字符测试改为核对传输中的公开输入与本地期望值各自完整，既有十题编排测试追加 L2 无答案反馈断言。跳过 0 项，放宽 0 项。

| 模式 | 命令 | 结果 |
|---|---|---|
| 常模 | `.venv-df/bin/python -B -m unittest -v tests.test_expansion_trial` | 13 项通过，386.227 秒 |
| `-O` | `.venv-df/bin/python -B -O -m unittest -v tests.test_expansion_trial` | 13 项通过，386.017 秒 |

### 对 BIR/BCS 机制的改动

本次改动均在 EXP-10 试验 runner 与回归测试。BIR、BCS、Primitive、RD-09 冻结文件及历史运行工件没有变更。公开和独立 oracle 的用例与判定规则保留。本次验收范围为定向双模和只读候选重放。全量双模、D1/D2 及独立冻结审计未运行。

## 重跑预计调用

| 目标 | L1 | L2 | L3 | 预计合计 |
|---|---:|---:|---:|---:|
| JA01、TS-ZOD-01、TS-ZOD-02（各题） | 2 | 5–6 | 1–2 | 8–10 |
| JA02、PY-01（各题） | 2 | 5 | 1 | 8 |
| 五题合计 | 10 | 25–28 | 5–8 | **40–46** |

基准来自 R1、R2 的 `school_usage.by_role_task`，假定 L1/L2 常规路径开销相同。校验或响应重试会增加调用。若按现有 `PER_TASK_SCHOOL_CALL_LIMIT=12` 为五题保留完整配额，总硬上限为 **60**。这次离线验收未消耗该预算，训练与正式导出保持关闭。
