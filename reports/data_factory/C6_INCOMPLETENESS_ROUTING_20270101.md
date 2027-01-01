# C6 · 未完成度分级与入口路由

## 结论与边界

C6 在 C2 守卫入口计算并持久化六维评估与入口裁决。评估和实际角色执行分别对账。历史目标清单的回填只采可核实的记录，正式生产、正式导出及训练资格关闭。此报告的测试只作开发证据，独立审查未签发。

Task Constructor 与需求构造 AI 是数据工厂教师角色，云端轨迹只供来源审计。Minari 的产出是 L0–L3 与 Retriever、Quality、Alignment。C6 只做规则、评估接口、路由和离线探针，C7 承担真实衍生题生产。

## 实现与证据

| 范围 | 证据落点 |
|---|---|
| 分级与条件 Schema | `data_factory/incompleteness.py::PACKET/assess` 分离六维。缺失上下文由 `requested_fact` 条件必填。缺证分支保留 `UNKNOWN`。Semantic 的 `requirement_origin` 记录 R0–R3 与 C4 工件引用。 |
| 难度 | 同文件 `DIFFICULTIES` 为 `target`、`estimated`、`teacher_measured`、`student_measured`。预估只接收带独立量规引用的等级。没有真实测量的主观预估、遮蔽、假教师和测试统计均不能成为实测。 |
| 入口 | `data_factory/recursive_production.py::ProductionRuntime.start` 接收 `routing_source`，`incompleteness.py::decide` 依信息和局部就绪状态裁决，比较建议的动作在裁决之后。C2 的 `route_ref`、`ADMITTED` 和任务同源状态沿用。 |
| 局部恢复 | `recursive_production.py::_root_interaction` 从原工单读取 `requirements`，按 `requested_fact` 查询受授权项目工件并用 role/2 恢复。恢复动作与业务完成分别记账，缺外部事实时保留未解状态。 |
| 隔离对账 | `recursive_production.py::checked_route/diagnostic_receipt` 校验 `persisted route differs from Runtime arbitration`，诊断中 `suggestion`、`ruling`、`actual_path`、`result` 可独立读回，另列事件、队列与图版本。 |

## 对 BIR/BCS 机制的改动

无。复用 `RecursiveRuntime._check_behavior` 中的 `validate_behavior(..., semantic_kernel=True)`。冻结协议、Primitive 审批、Validator、coverage、保留集与 B2 精确版本绑定保持原门禁。

## 历史目标回填

[逐目标记录](C6_TARGET_ASSESSMENTS_20270101.jsonl) 由 `incompleteness.py::backfill` 读取五份 `P1_05_{GO,JA,PY,RS,TS}_TARGETS_20261229.json` 内的 `targets` 生成，每行包含源记录位置和摘要。Go、Python 用 `symbol`，Rust 用 `function`，TypeScript 用 `source_locations` 定位主目标。Rust 的 `related_symbols` 和 TypeScript 的支撑定位没有升级为同一衍生题的多缺口。Java 的 `symbols` 明示多符号范围。按工单给定的历史遮蔽口径，单符号归为整函数体，Java 多符号归为多关联函数，行内标注 `historical_target_plan`。这是历史目标形态分布，实际 mask、依赖闭合和上下文完整性未按 C6 重验，也未重跑各语验证。上游测试、隔离测试和 `NOT_EXECUTED` 保留其原口径，未从标题、通过数、文本覆盖或遮蔽范围推断难度。

| 语言 | 微小区域 | 整个函数体 | 多关联函数 | 跨模块 | Git 回退 | 形态 UNKNOWN | 合计 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Go | 0 | 12 | 0 | 0 | 0 | 0 | 12 |
| Java | 0 | 0 | 12 | 0 | 0 | 0 | 12 |
| Python | 0 | 12 | 0 | 0 | 0 | 0 | 12 |
| Rust | 0 | 12 | 0 | 0 | 0 | 0 | 12 |
| TypeScript | 0 | 12 | 0 | 0 | 0 | 0 | 12 |
| 合计 | 0 | 48 | 12 | 0 | 0 | 0 | 60 |

同一语言的历史目标只有一种形态，多关联函数只来自 Java，25 个形态×语言单元格有 20 个空。离线交叉输入允许 Python 三种、TypeScript 两种形态；两语配对的真实分布、语言效应及难度效应未证实。接口接受外部软目标，未选定生产权重。

## 离线入口与状态对账

`tests/test_recursive_production.py::test_c6_five_shapes_run_guarded_routing` 调用同一守卫入口与诊断导出。四类遮蔽使用 `real_repo_fim.mask_region` 实际产生替换区，Git 父子对对照走 `real_repo_fim._history_pair`，父指针和 blob 读取经内存替身，未创建真实历史提交。探针与源码定位只供开发。各探针的角色轨迹引用均有界，假教师应答不计真实教师或学生实测。

| 形态 | 语言 | Runtime 入口与实际角色调用 | 终态 |
|---|---|---|---|
| 微小区域 | Python | L3，提交获准的局部实现工件，使用现有行为验证和局部工件校验 | VERIFIED |
| 完整函数体 | Python | L2。独立 L0 替身建议 L3，`advice_comparison=differs`，实际仅调用 L2 | VERIFIED |
| 多关联函数 | TypeScript | L1 → L2 → L2 → L2，两个子节点有一条依赖，最后 L2 返回根的局部决策 | VERIFIED |
| 跨模块 | TypeScript | L0 唯一调用，原工单绑定的 `module_owner` 从已审核的项目工件恢复 | INTERACTION_DONE |
| Git 历史回退 | Python | L2 唯一调用 | VERIFIED |

额外反例 `test_c6_missing_information_remains_unknown_without_authorized_fact` 保存原工单缺信息和澄清问题，得到 `ROOT_RECOVERY_UNRESOLVED` 与 `UNKNOWN`，隔离结果无负样本标签。已恢复的根事实会留在原工单的工件和事件引用。继续执行需要结构化事实的审核与重新评估。C2 的受信人工答复回注门禁尚未接通，根交互完成不能计为业务通过。

## CI／CA 证据与未验证范围

| CI／CA | 开发证据及独立验收缺口 |
|---|---|
| CI-02／03／04，CA-01／02／03／04 | `incompleteness.py::decide` 用根原子性、语义、上下文与依赖接纳四层直入。对照固定难度再改变证据，入口随证据变化。`RecursiveRuntime._advance` 的后续业务节点仍由已接纳角色动作及队列确定。C6 五种是衍生题形态，CA-02 自主图形分布门槛另计。真实多轮、独立可替换图和深层根闭合未证实。 |
| CI-05／09／10，CA-05／08 | `ProductionRuntime._source/_lookup_project` 只使用有授权的原工单工件。持久化 `ADMITTED`、`INVOKED`、HTTP 收发、图及队列事件可读回。C2 原有预算及在途回归随定向测试执行。独立权限矩阵、撤权及外部用户回复仍未证实。 |
| CI-06／08／12／14，CA-04／06 | mock L3 走 `_implement` 和 `_check_behavior` 的现有冻结校验，核对通过检查的工件。真实生产 FIM、当前根回执、复杂修订后独立根检查与增量收益未证实。 |
| CI-01／07／11／13，CA-07／08／09 | `record_l0_advice` 把语义建议的身份、轨迹与原需求绑定，`diagnostic_receipt` 的 `l0_routing_example` 隔离建议、裁决、实际角色和结果。C6 只做开发反例，未验证正式训练消费者、真实跨语言配对和教师能力。CA-10 排除在工单之外。 |

## 改动与测试清单

- 新增 `data_factory/incompleteness.py`、[接口文档](../../docs/research/INCOMPLETENESS_ROUTING.md) 和 60 行回填。
- 接入 `data_factory/recursive_production.py`，新准入改收 `routing_source`；C2 的手动入口参数不再接受，已持久化的 C2 历史诊断格式继续可读。
- `tests/test_recursive_production.py` 的 C2 公共准入夹具改用带证据的调用，历史初始状态断言更新为核对 `root_atomic`、`requirements_ref` 和显式未知覆盖率。新增 C6 回填及分布、未知及难度 Schema、固定难度对照、五形态实际路由、来源绑定及禁止硬传入口、建议冲突、无授权事实七个用例。跳过 0，放宽 0。
- 本单定向范围为该测试文件。全量套件及 D1/D2 未运行，因此仅有冻结路径静态差异检查。工作区原有收敛改动保持现状，未暂存、提交或推送，HEAD 仍为 `63f8357`。

## 变异

| 变异 | 注入位点及实际拒绝 |
|---|---|
| 等级写死入口 | `incompleteness.decide` 强制所有已知目标难度进 L3；同等级本应按证据分别进 L1/L2/L3，前两项断言判红。 |
| 预估冒充实测 | `incompleteness.assess` 将估计项写入教师实测；教师实测必须是 UNKNOWN 的断言判红。 |
| 建议绕过 Runtime | `ProductionRuntime.start` 在裁决后用建议的 L3 覆盖实际提交入口；首次调度前拒绝 `route identity does not match task`。 |
| UNKNOWN 被填实 | `incompleteness.assess` 把缺证上下文填为 `sufficient`；独立 UNKNOWN 断言判红。 |

四个变异各自在临时副本注入，恢复后与注入前及工作区逐字节比较。SHA-256：`incompleteness.py` 为 `9344b2fd9d15b0b0e35b6b2924a04825d3d2d7bc597a0d2df130f832458a16e0`，`recursive_production.py` 为 `2f5cf65ab07a6f83e5eabe508d1e2055864514025aa1a5b5bae61a32e57c838f`。

## 转交与待裁决

- **C7，2 项。** 真实构建须提交可审核的遮蔽区域、模块与符号、历史沿袭、依赖和验证原件，并使用 C6 Schema。扩量须带 C6/C7 规则，报告形态×语言实际联合分布、空格与软目标偏差。执行落点见 [C6 接口文档](../../docs/research/INCOMPLETENESS_ROUTING.md) 的「C7 构建与扩量」。
- **C4，1 项。** 接通 R0–R3 的 `requirement_origin.record_ref` 与 C4 六维需求构造记录。教师构造及辅助轨迹按来源审计。
- **A 阶段 11 条语义。** `RR:D-03`、`R-D03`、`L3-D14`、`L2-D18`、`L0-D05`、`L3-D06`、`L3-D07`、`R-D06`、`L1-D03`、`NE:D-01`、`NE:D-13`。依据 [A6 合并清单](A6_TRAINING_DATA_20270101.md) 和 [B4 未决关系](B4_ROLE_SCHEMA_20270101.md)，相关路径继续按既有门禁隔离。C6 不借恢复或分级事件回填首轮可见事实、变动根义务或签发正式监督资格。
- **C1 的 9 条边界。** `C1-SCORE-01..04` 交 C4，`C1-PRIM-01..05` 交 C5。[C1 §3](C1_LEGACY_ENTRY_AUDIT_20270101.md) 保留各项原判。C6 未签发评分、偏好或候选准入。
- **C2 的 1 条根回执责任。** 继续登记 [C2 深层闭合阻塞](C2_NEW_PRODUCTION_ENTRY_20270101.md)。`L2Reasoner._l1_continuation_feedback` 的 `L1 feedback validator binding is stale` 保留，既有 f03 反证和深层根 UNKNOWN 沿原报告。需裁定谁据何种独立证据生成当前版本的根回执。

## 完成计数

| 指标 | 结果 |
|---|---|
| 六维回填覆盖与缺证 | 60/60。Completion、Semantic、Context、Dependency、Atomicity 各 60 UNKNOWN。Difficulty 维的 60 条均保留四个 UNKNOWN，合计 360 个维度缺证，展开四个难度槽后共 540 个标量 UNKNOWN。 |
| 60 目标形态×语言 | Go、Python、Rust、TypeScript 各 12 条整函数体，Java 12 条多关联函数。形态 UNKNOWN 0，整函数体 48／60，多关联函数 12／60，其余三类各 0，空单元格 20／25。 |
| 五形态探针 | 5/5。8 次内存替身执行调用，1 次独立 L0 建议与 Runtime 裁决不同，实际执行与裁决一致。4 个 VERIFIED，1 个 INTERACTION_DONE。额外缺证对照为 UNKNOWN。 |
| 变异 | 4/4 判红，全部逐字节恢复。 |
| 生产边界 | 真实教师调用 0，训练资格、正式生产、正式导出均为 false。静态冻结路径差异为空，`git diff --check` 通过。 |
| 后续归属 | C7 两项，C4 一项。待裁决 21 项，包括 A 阶段 11 条、C1 9 条和 C2 根回执 1 条。 |
| 定向双模 | 常模 19/19（444.587 秒），-O 19/19（443.663 秒），均跳过 0。命令分别为 `.venv-df/bin/python -m unittest discover -s tests -p test_recursive_production.py -v` 和相同命令加 `-O`。 |
