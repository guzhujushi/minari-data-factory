# C7 AI 衍生题构造离线验收

2027-01-01 · 基线 `63f8357`

## 结论

C7 的构造提案、确定性编辑、验证、隔离交接和分布监控已通过离线开发探针。Python 替身从临时 Git 仓库实际构造五种形态，含跨模块与 Git 回退叠加。五题均通过原版校验、遮蔽版预期失败、逐字节恢复后的原行为复验。跨函数题的每个缺口另有独立移除对照。通过守卫入口的一题实际发送了 L2 替身请求，并生成隔离诊断回执。

真实教师调用 **0**，真实新样本 **0**，教师和学生实测难度各 **0**。真实构造能力、校准效果、主要语言的实际多粒度覆盖、独立安全复核及生产 L3/FIM 闭环均未证实，等待获批试生产。Python 以外的构造请求保留 `UNKNOWN`。Task Constructor 和需求构造 AI 属于数据工厂云端教师角色，其轨迹仅供来源审计。Minari 产出为 L0–L3、Retriever、Quality、Alignment。构造轨迹训练资格、正式生产和正式导出均为 false。

## 实际入口与证据链

| 环节 | 源码符号与执行证据 |
|---|---|
| 构造请求 | `data_factory/task_constructor.py::TaskConstructor.construct` 将获审的固定 Git 快照、获审原始模块、可用首父及改动模块、目标难度、目标训练角色和当前分布传给 `ConstructorTeacher`。`PROPOSAL` 的分支要求 `PROPOSED` 带目标、解题工作区模块、遮蔽范围及依赖，`REFUSED/UNKNOWN` 带理由。微区域必填首尾行，历史回退必填父提交。离线替身实际消费请求，request/raw proposal 保存于私有 Store。 |
| 源与编辑 | `_read_source` 只取获审的 Git 常规 Python 文件，先筛许可、冻结排除身份和可读路径。 `_mask` 调 `real_repo_fim._mask_function_body`、`mask_region`、`restore_masked_region`，核对 `restored files differ from pinned source` 和函数签名。历史用 `_history_pair` 核对首父、实际修改、前后 blob，回退保持签名和 docstring。Build 回执保留原固定提交、区域模块和符号、行跨度、原始及遮蔽字节摘要、恢复数据和函数沿袭。此版保守支持顶层函数、直接调用和可验证范围。 |
| 依赖与验证 | `_dependency_receipt` 以固定源码的 AST、Python 作用域表和模块绑定核实提案中的调用边。未证实边拒绝为 `claimed dependency is absent from pinned source`。多符号范围必须连通。 `construct` 保存各对照输入摘要与检查原件，要求 `original/restored=PASS`、`masked=FAIL`，多区域还逐个遮蔽并要求各自触发可观察失败。 `CHECK` 要求已知结果带观察原件。校验器在验收中只执行手写受控 fixture。真实仓库隔离执行和检查充分性另需审查。 |
| 求解器边界 | `_guard` 检查闭合公开 Schema、复用 `guard_public_projection`、按 token 扫描遮蔽源码片段，并复核内容等于已检查 workspace。范围包含文件名、需求、可见源代码和注释。公开 workspace 只含获审需求和提案选定的工作区文件。探针在教师私有清单中加入额外模块，检查它没有进入估计器和求解器。构造私有分析、原答案、历史原文、独立验证原件与难度数据不进入模型可见工件。估计器独立接收公开 workspace。根契约及可见缺失事实也在交接时扫描。两 Store 不得共享或相互嵌套。公开需求须审查，结构约束和文本探针无法证明项目知识、变换编码或语义改写层面的非干涉。 |
| C6 接线与持久化 | `start_offline` 核对不可变构造记录、遮蔽摘要和公开需求，生成受限 `SourceGrant`，以 `c6.PACKET` 和结构化证据送入 `ProductionRuntime.start`。C6 路由包与授权工件分开。私库保存原件和交接关联，求解器库保存 C2 来源继承、C6 路由和调用。 `test_runtime_verification_persistence_and_wire` 检查实际序列化 HTTP body、私有引用不落求解器 Store，以及 `export_recursive_diagnostics` 的 `actual_path=["L2"]`、隔离标志和私有验证引用缺席。 `VERIFIED` 是替身求解器的绑定控制结果，C7 恢复证据是独立的三路行为对照。 |
| 难度四分 | `_assess` 使用 C6 `DIFFICULTIES` 和 Schema。 `target` 绑定操作者目标。`estimated` 绑定公开工作区和量规，独立估计可为 UNKNOWN。`teacher_measured`、`student_measured` 分别为 UNKNOWN。 `MEASUREMENT` 为将来的实测原件表达量规、执行引用、结果、耗时及可选的已知 token 使用，离线入口不接收实测。固定未完成度配对的估计 low/high 均到 L2。不同未完成度可同到 L2。保持 high 并改为缺事实时走 L0。难度值不限制入口或分解深度。实际难度差异的实证仍缺。 |
| 失败与隔离 | `finish` 区分 `REFUSED`、`UNKNOWN` 和 `CONSTRUCTED`。运行证据缺失保持 UNKNOWN。审计记录没有把构造拒绝、未执行或未选中标为训练负样本。生产入口仍使用 C2/C6 原门禁。 |

源码中“受审”指由受信操作端提供来源和审核适配器。本单的适配器与来源均为离线夹具。正式许可、污染 clearance、真实模型调用策略与学生消费仍由原有独立门禁决定。

## 60 目标与扩量

`reassess_targets` 从五份 `P1_05_*_TARGETS_20261229.json` 重算 C6 回填，与既有 `C6_TARGET_ASSESSMENTS_20270101.jsonl` 逐行比较。一致 60/60。新审计清单保留原定位、摘要、仓库和 C6 六维记录，标记为 `PRESERVED_TARGET`。原批次和合法历史材料均保留，历史测试状态仍在原目标清单。C7 缺件逐行列为 `reviewed_mask`、`dependency_receipt`、`behavioral_verification`、`lineage_split`。实际形态和切分 60/60 UNKNOWN。历史隔离测试证据不升级为 C7 遮蔽复验。 [C7 逐目标复评](C7_TARGET_REASSESSMENTS_20270101.jsonl)

| 批次与语言 | 微区域 | 整函数体 | 多关联函数 | 跨模块 | Git 回退 |
|---|---:|---:|---:|---:|---:|
| 历史计划 Go | 0 | 12 | 0 | 0 | 0 |
| 历史计划 Java | 0 | 0 | 12 | 0 | 0 |
| 历史计划 Python | 0 | 12 | 0 | 0 | 0 |
| 历史计划 Rust | 0 | 12 | 0 | 0 | 0 |
| 历史计划 TypeScript | 0 | 12 | 0 | 0 | 0 |
| C7 离线实际 Python | 1 | 1 | 1 | 2 | 1 |
| C7 真实实际，五语言各自 | 0 | 0 | 0 | 0 | 0 |

历史计划合计 60 条，20/25 空格，语言和形态明显混杂。C7 离线五个唯一任务中，跨模块两条，回退一条与跨模块重叠。若按 C6 主形态单列，五类各 1 条。真实批次 25/25 为空，零分母的比例偏差为 UNKNOWN。没有设定真实采样权重。离线报告探针给回退软目标 0.40，实际 0.20，偏差 −0.20。Python 跨模块目标 0.20，实际 0.40，偏差 +0.20。Rust 微区域分母为 0，偏差 UNKNOWN。

`distribution_report` 接受操作端的全局形态与语言内形态软权重，返回实际联合计数、空单元格、历史重叠、六维分布、软目标偏差和终态计数。 `expansion_plan` 带 C6/C7 版本给每语种列缺项及当前构造器可用性。可用候选优先对照同语言多粒度，实测 Rust、Go、Java、TypeScript 依赖相应适配与审查。空格只作采样线索，未设固定每仓库数和笛卡尔积配额。 `assign_groups` 使用审查端声明的规范仓库血缘，仓库别名可指向同一血缘，跨版本、跨模块和回退复用同一个 train/validation/test 切分。切分登记不可变，历史切分冲突时拒绝构造。离线五题同属一个组、同一切分。跨仓库未知派生或克隆关系需来源审查，旧批次缺切分的行仍在隔离域。

补缺计划先用 Python 构造器试验同语言内整函数体与微区域的配对，再从同仓调用链寻找多关联函数及跨模块候选。历史回退只在真实首父变更与独立检查相符时叠加。Java 计划已有多符号定位，可从同批已知位置寻找单函数体与微区域对照。Go、Rust、TypeScript 计划已有单符号定位，可从其真实调用关系寻找多层粒度对照。每项都以来源和工程目标复核为进入条件，暂缺适配或原件的候选保留 UNKNOWN。

## 核心设计与独立验收范围

| CI / CA | 本单证据与未验证范围 |
|---|---|
| CI-01、CI-11 / CA-10 | `ConstructorTeacher` 是工厂教师接口，`source_kind=offline_fixture`。未调用真实云端教师，未验证学生模型、异构引擎或部署。 |
| CI-02、CI-03、CI-04 / CA-01、CA-02、CA-03、CA-04 | C6 真入口配对走 `ProductionRuntime.start`，基础诊断核到 L2 单次调用。C7 形态来自区域与沿袭。自主拆分、局部再分解、图形及多轮反事实仍沿独立验收。 |
| CI-05、CI-10、CI-13 / CA-05、CA-06、CA-08、CA-09 | `_guard`、公开工件许可、Git 原件、两库核查和四种变异提供开发证据。全权限矩阵、真实 API 预算、撤权与独立 oracle 审查未证实。 |
| CI-06、CI-08、CI-12、CI-14 / CA-03、CA-04、CA-06 | `_restore` 与行为对照核验离线构造。正式 L3/FIM 受授权写入、局部及根独立验收、增量修订与 Primitive 准入未验证。 |
| CI-07、CI-09 / CA-05、CA-07、CA-08 | 构造 request/response、受审投影、路径和隔离导出关联在各自 Store。血缘分组拒绝已有切分冲突。正式监督消费及全重启对账未验证。 |

以上为实现者离线证据，未签发任何 CA 独立门槛通过。A 阶段 11 条语义继续登记待用户裁决：`RR:D-03`、`R-D03`、`L3-D14`、`L2-D18`、`L0-D05`、`L3-D06`、`L3-D07`、`R-D06`、`L1-D03`、`NE:D-01`、`NE:D-13`。C1 的评分 C4 与 Primitive C5 转交、C2 深层根回执待裁决及 C6 的 C4 requirement origin 转交沿原报告。本单完成 C6 给 C7 的两项离线接线，真实交付取舍和试生产批准由用户决定。

### 对 BIR/BCS 机制的改动

无。冻结 BIR、BCS、Primitive、Validator、coverage 及排除表静态差异为空。既有准入边界和隔离规则照旧。

## 测试与变异

新增 `tests/test_task_constructor.py`，覆盖真实 Git 父子对象、实际编辑与恢复、五形态及重叠、契约检查、C6 路由、C2 实际 wire 与隔离导出、历史 60 行、Schema 条件必填、来源限制、切分冲突和三个不同失败终态探针。既有测试修改 0，跳过 0，放宽 0。两种模式串行，只运行本单定向文件，未运行全量、D1/D2 或全量冻结审计。`git diff --check` 通过。

| 定向模式 | 命令 | 结果 |
|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests -p test_task_constructor.py -v` | 11/11，52.851 秒，跳过 0 |
| 优化 | `.venv-df/bin/python -O -m unittest discover -s tests -p test_task_constructor.py -v` | 11/11，41.407 秒，跳过 0 |

| 变异 | 临时副本注入与拒绝证据 |
|---|---|
| 泄漏答案 | `_guard` 跳过格式归一化片段拒绝，含答案的需求从 `REFUSED` 变为 `CONSTRUCTED`，测试判红。 |
| 伪造依赖 | `_dependency_receipt` 跳过提案边对照，反向伪造边从拒绝变为构造，测试判红。 |
| 配额造假题 | `construct` 跳过行为对照门禁，无可观察缺口的候选在补缺分布请求下被构造，测试判红。 |
| 预估难度写死入口 | `incompleteness.decide` 按估计强制 L3，守卫持久入口预期 L2，测试判红。 |

四个变异各有一条断言失败、零运行错误。每次恢复临时文件并与注入前及工作区逐字节比较，4/4 一致。恢复的 SHA-256 为 `task_constructor.py` `2dd95c80dc806af6560fe16a40228f29d9d4fdd9931e20e7fe683c3756e38fc2`，`incompleteness.py` `9344b2fd9d15b0b0e35b6b2924a04825d3d2d7bc597a0d2df130f832458a16e0`。

改动清单为新增 `data_factory/task_constructor.py`、`tests/test_task_constructor.py`、C7 逐目标复评与本验收报告。现有 A/B/C1/C2/C6 工作区改动保留。HEAD 为 `63f8357`，无暂存、提交或推送。
