# 123 条设计问题分诊矩阵（工单 A1）

2027-01-01 · 执行：ds · 基线：`de5c4d7` · 工单状态：用户已批准（2027-01-01 02:36，工单原文） · 零真实教师调用 · 不提交

## 结论

1. **123 条设计书问题全部逐条落表，无遗漏，作用域内无重号。** 保留各单原号；`recursive_runtime` 与 `node_export` 都使用 `D-xx`，报告表中以 `RR:D-xx`、`NE:D-xx` 消歧，原号本身不变。
2. **分诊分布：** 设计矛盾 17、接口契约缺失 84、可配置工程细节 15、须集成实验验证 7；阻断生产 57、重要 53、一般 13；归并为 15 个同源组。
3. **两项默认机制原则已逐项标出：** `[R]`（确定性逻辑交 Runtime/默认机制）涉及 100 条；`[C]`（某动作/状态下条件必填/禁用须在 Schema 层表达）涉及 48 条；同时涉及两类 34 条。
4. **实现-设计不一致的 44 项口径已对账。** 审查总报告写 44，但各单 §5 实际列出 45 个标识：`l2_reasoner` §5 表有 `L2-I01..I10` 十项（结论/总表误记 9），`l3_composition` 的 `I7` 自述“属于实现冗余守卫，非设计反例”。为保证不遗漏编号，本报告列出全部 45 项；按任务 44 项口径，计入 `L2-I10`，将 `L3-I7` 标为“不计入（观察项）”。
5. **所有条目只分诊，不改设计、不改代码、不批准 Primitive、不放宽验收。** 本报告未运行全量套件；无真实教师调用；无 `git add/commit/push`。

## 分诊口径

### 分类（每项取主分类）

| 分类 | 判定 |
|---|---|
| 设计矛盾 | 两处规范对同一语义/形态/优先级给出不相容要求，必须先统一。 |
| 接口契约缺失 | 字段、枚举、判定表、状态迁移、责任边界或验证入口未定义，独立实现会分歧。 |
| 可配置工程细节 | 默认值、限额、归一化、ID/编码格式或命名等确定性规则，可由配置/Schema 固定。 |
| 须集成实验验证 | 单靠文档/单元测试不能判定，须冻结校验器、真实 Store、工具链或独立审查/实验补证。 |

### 优先级

| 优先级 | 判定 |
|---|---|
| 阻断生产 | 未定会直接导致错误通过、越权/伪造来源、训练素材污染、不可追溯或核心入口无法实现/验收。 |
| 重要 | 影响状态稳健性、修订/恢复完整性、跨实现兼容或关键边界，正式生产前必须收口。 |
| 一般 | 文档澄清、默认值/格式统一或局部工程细节，不直接破坏核心正确性或数据准入。 |

### 归属

| 归属 | 范围 |
|---|---|
| A2 接口Schema | 角色/动作/字段 Schema、适配边界、条件必填、命名与 wire 格式。 |
| A3 状态语义 | 调度、轮次、关闭/停止/中断/取消、预算、队列、幂等与事务语义。 |
| A4 证据权限 | 权限矩阵、来源/许可继承、工件物化、校验证据、拒绝审计与泄漏边界。 |
| A5 分解修订 | L1/L2 拆分、修订、OR/原子性、结构化 intent 与图版本。 |
| A6 训练数据 | 导出行、标签、分组/切分、消费者、训练资格与隔离。 |
| 工程细节直接定 | 可由配置/常量/Schema 固定且不改变核心设计语义的确定性细节。 |

> **B1–B4 口径说明：** 工单未在仓库中展开 B1–B4 的定义；为可执行分诊，本报告固定修复归属为：**B1 接口/Schema/门禁校验**、**B2 状态/事务/幂等/预算**、**B3 证据/来源/权限/审计**、**B4 导出/消费/训练隔离**。若主队列使用不同展开，可按该列整体重映射。

### 机制标记

| 标记 | 含义 | 分诊要求 |
|---|---|---|
| `R` | 确定性交 Runtime / 增强默认机制 | 能在 Runtime 机械判定或给出安全默认的，不交给模型自报或调用方自觉；默认值必须可配置、可审计。 |
| `C` | 条件必填/禁用须在 Schema 层表达 | 某动作、轮次、状态或 outcome 下由可选变必填/禁止的字段，写在 Schema 的 `oneOf`/`if-then-else` 或等价分支；跨记录状态再由 Runtime 复核。 |
| `R+C` | 两项同时涉及 | 同时按上述两条处置。 |
| `—` | 不涉及 | 无这两类机制要求（仍可能有其他设计/实验要求）。 |

## 总量对账

| 源报告 | 问题原号范围 | 条数 | 说明 |
|---|---|---:|---|
| TEST_AUDIT_recursive_runtime | `D-01..D-17` | 17 | 矩阵写作 `RR:D-01..D-17` |
| TEST_AUDIT_role_schema | `R-D01..R-D16` | 16 | — |
| TEST_AUDIT_l1_decomposer | `L1-D01..L1-D17` | 17 | — |
| TEST_AUDIT_l2_reasoner | `L2-D01..L2-D19` | 19 | 含 L2-D18 |
| TEST_AUDIT_l0_recovery | `L0-D01..L0-D17` | 17 | — |
| TEST_AUDIT_l3_composition | `L3-D01..L3-D22` | 22 | — |
| TEST_AUDIT_node_export | `D-01..D-15` | 15 | 矩阵写作 `NE:D-01..NE:D-15` |
| **合计** | — | **123** | 与审查总报告一致 |

### 分类 × 优先级

| 分类 | 阻断生产 | 重要 | 一般 | 合计 |
|---|---:|---:|---:|---:|
| 设计矛盾 | 13 | 4 | 0 | 17 |
| 接口契约缺失 | 40 | 42 | 2 | 84 |
| 可配置工程细节 | 0 | 4 | 11 | 15 |
| 须集成实验验证 | 4 | 3 | 0 | 7 |
| **合计** | **57** | **53** | **13** | **123** |

### 归属 × 优先级

| 归属 | 阻断生产 | 重要 | 一般 | 合计 |
|---|---:|---:|---:|---:|
| A2 接口Schema | 8 | 15 | 0 | 23 |
| A3 状态语义 | 12 | 20 | 1 | 33 |
| A4 证据权限 | 24 | 9 | 0 | 33 |
| A5 分解修订 | 3 | 3 | 1 | 7 |
| A6 训练数据 | 10 | 3 | 0 | 13 |
| 工程细节直接定 | 0 | 3 | 11 | 14 |
| **合计** | **57** | **53** | **13** | **123** |

### 机制标记统计

| 标记 | 条数 |
|---|---:|
| `R` | 66 |
| `C` | 14 |
| `R+C` | 34 |
| `—` | 9 |

## 设计书问题逐条分诊

列说明：每行保留原号、分类、同源组、优先级、归属、机制标记与一句处置；“证据（原文引用）”沿用对应审查单的原文证据，并附审查报告位置、原行显式给出的 CI/CA/T 条款；原行未单列时按该行语义补足 CI/CA/T 索引。

### 01 recursive_runtime（17 条）

| 编号 | 问题摘要 | 证据（文件/符号/原文） | 分类 | 同源组 | 优先级 | 归属 | 机制 | 建议处置 |
|---|---|---|---|---|---|---|---|---|
| `RR:D-01` | 矛盾；`test_f08...` 必须断言自由文本 `behavior` 为 `UNKNOWN`、结构化 bundle 才可能 `VERIFIED`；只读 CORE02 表会把字符串当合法行为 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-01；受影响：CA-06、CI-08；CORE02 L2 表写“`behavior: string` 提交局部行为。可加 `implement: true` 请求 L3”；SCHEMA_RESPONSIBILITY L2 写“`payload.behavior` 模型填，behavior 给出局部中间行为”；冻结 BIR/BCS/F08 要求结构化 bundle | 设计矛盾 | G01 | 阻断生产 | A2 接口Schema | C | 统一为结构化 BIR/BCS bundle，旧字符串只标 legacy 且不得关闭节点。 |
| `RR:D-02` | 矛盾/优先级未定；测试无法仅凭设计书决定中断根任务应返回 `UNKNOWN`、`INTERRUPTED` 还是新基础设施终态；F05/新增中断测试按事件与 `UNKNOWN` 断言 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-02；受影响：CA-01、CA-05、T8；CA-01：“区分工作 DONE、业务 PASS、缺证 UNKNOWN、业务 FAIL 与基础设施中断。” TASK_QUEUE §2.2：“UNKNOWN 是缺证/未决，和 FAIL 及基础设施中断分别记录。” 但 T8/CA-05 又要求“暂停重启、在途隔离/重新结算”，CORE04 把根中断任务终态记为 `UNKNOWN`、只在 `SETTLED outcome=INTERRUPTED`/工单错误中保留中断 | 设计矛盾 | G03 | 阻断生产 | A3 状态语义 | R | 定义基础设施中断在 task/work/event 的落点、优先级与终态映射。 |
| `RR:D-03` | 不完整；无法用本入口构造“事实初始可用”且验证“不造缺口”的确定性测试；现有 T2/T5 只能把事实放在依赖工件或契约文本中 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-03；受影响：CA-05、CI-05、T2、T5；T5：“制作事实初始可用…的变体”“事实现成时不造缺口”；但 CORE02/SCHEMA 列出的 L2 输入只有 `goal`、`applicable_obligations`、`boundary`、`dependencies`、`primitive_refs`、`feedback`、`local_results`，没有“初始事实/观察”字段 | 接口契约缺失 | G04 | 重要 | A2 接口Schema | R | 定义 L2 初始事实通道及 Runtime 确认“事实已可用”的机制。 |
| `RR:D-04` | 不完整；测试必须读取实现才能知道 `PROGRESSED`/`WAITING`/`VERIFIED`/`STOPPED_BUDGET`/`STOPPED`/`INTERACTION_DONE`/`FAIL`/`UNKNOWN` 的取值和优先级；L2 stop 有/无失败证据的差别也缺设计表 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-04；受影响：CA-01；CA-01 要“READY/WAITING/FAILED/UNKNOWN 或安全终止按实际触发”“每项有入场、决策与验证事件”；CORE02 只说入口为 `start/step/run`，未定义 `step/run` 返回值集合及 L0/L1/L2/L3 stop、预算停、无进展停、业务 FAIL、缺证、中断到 task 终态的完整映射 | 接口契约缺失 | G03 | 阻断生产 | A3 状态语义 | R | 补全 step/run 返回与各 stop/预算/失败/中断到 task 终态的映射表。 |
| `RR:D-05` | 不完整/假定知识；T5/T7 的预算断言必须依赖实现字段；无法从设计书推导精确 token 边界与超限响应测试 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-05；受影响：CA-05、CI-10、T5、T7；CI-10：“调用、token、轮数、深度上限与耗尽终态”；T7：“节点共享累计预算，保留穷尽原因，拒绝越限调用”；均未定义 token 单位（模型 token 还是实现 canonical JSON UTF-8 字节）、是否计输入/输出、何时结算、越限响应如何处理 | 接口契约缺失 | G11 | 重要 | A3 状态语义 | R | 明确 token 单位、构成、预留/结算点与越限响应，由 Runtime 统一计量。 |
| `RR:D-06` | 不完整/歧义；已有 T7 只能检查默认配置最终停；无法推导 `max_no_progress_rounds` 的精确边界/计数语义，故本单未补边界断言 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-06；受影响：CA-05、CI-06、CI-10、T7；CI-06：“独立失败或新事实触发…有界停止”；CORE02 L2：“重复同一状态由轮次门禁终止”；CA-05：“无进展停止”；未定义“同一状态”的等价判定、阈值 N 是连续 N 次还是总轮数、计数作用域（节点版本/图修订） | 接口契约缺失 | G11 | 重要 | A3 状态语义 | R | 定义无进展状态指纹、连续/累计语义、作用域与停止终态。 |
| `RR:D-07` | 不完整；`RecursiveRuntime._reason` 对 FAIL/UNKNOWN 采用不同内部路径（`IMPLEMENTATION_WAITING_FOR_EVIDENCE` 仅非 FAIL），测试无法从设计书判定应等待、回流还是停止 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-07；受影响：CA-06、CI-08、CI-12；SCHEMA：“已验证行为、可信实现工单和写权限都满足后才能进入 L3”；未定义 `implement: true` 但独立检查为 FAIL/UNKNOWN/部分 PASS 时的 L2 后续动作与状态事件 | 接口契约缺失 | G01 | 重要 | A3 状态语义 | R+C | 给出 behavior+implement × 检查结论的状态表并约束对应必填字段。 |
| `RR:D-08` | 不完整；现状 L3 输出错配后任务 `UNKNOWN` 但 L3 work 仍 `DONE`（5.2），缺证时异常逃逸（5.1）；测试无法决定应断言 work `FAILED`、`CANCELLED` 还是保留 `DONE` | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-08；受影响：CA-06、CI-12；CA-06 要求缺证/错接被拦截、交付引用同一已验证工件；未定义“局部实现校验通过后、根/输出绑定拒绝”时 L3 工单与候选的处置、源证据不可读时的统一错误映射 | 接口契约缺失 | G03 | 阻断生产 | A3 状态语义 | R | 定义后置拒绝时 L3 work/candidate 状态及缺证/损坏证据的统一错误映射。 |
| `RR:D-09` | 歧义；无法从设计书判定 `fact` 是“原值”“摘要”还是“选择器”；多来源冲突（`ProjectArtifacts.lookup` 抛错）无判定依据，测试只用单来源原值 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-09；受影响：CA-05、CA-08、CI-05、CI-13；CORE02：“模型用 `fact` 摘要/选择实际观测值，Runtime 比对真实来源和原始值后回注”；SCHEMA：“核对真实观察后生成可信事实信封”；实现 `l0_answer` 要求 `canonical(response["fact"]) == canonical(observed_facts[fact])`；未定义多来源冲突/空事实时的行为 | 接口契约缺失 | G04 | 阻断生产 | A2 接口Schema | R+C | 明确 fact 的选择器/原值语义、比较规则与冲突处理并统一字段命名。 |
| `RR:D-10` | 歧义；权限反面测试只能断言“读不到数据”，不能从设计书决定是否应断言工具名不出现；5.3 的投影不一致因此卡在口径争议 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-10；受影响：CA-05；CORE02：“授权工具选择由同一读范围和显式注册的授权记录共同约束”；未说明不可用工具是否可出现在模型可见 `tools` 列表、列出但查询拒绝是否允许；实现首步仍给 `project_artifact` | 接口契约缺失 | G06 | 阻断生产 | A4 证据权限 | R | 规定可见 tools 的 Runtime 过滤规则并纳入权限矩阵快照。 |
| `RR:D-11` | 歧义/假定知识；无法从设计书判定省略 `primitives` 但 bundle 使用候选应允许还是拒绝；`provider_revision >= 1` 的语义是代码/报告假定；`test_f08...` 只能锁住“越权/错版本拒绝”和“显式精确匹配通过” | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-11；受影响：CA-06；SCHEMA：“可选 `primitives` 选择使用哪个已投影候选；候选准入仍由 Runtime 管理”；CORE04 F08 要求“版本绑定的节点 Primitive 候选和已验证 provider revision”，但四份设计真源未定义 `provider_revision` 字段及 `selected` 省略/子集/超集规则 | 接口契约缺失 | G07 | 阻断生产 | A4 证据权限 | R+C | 定义 primitives 与实际使用集合的判定及 provider revision 来源与拒绝规则。 |
| `RR:D-12` | 歧义；`test_t1_atomic_direct_and_l1_direct_intent` 只能按实现断言 `DIRECT` 事件后进入 L2；读者无法从契约判断 `direct` 是否真的“执行直入” | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-12；受影响：CA-01、CI-02、CI-04；SCHEMA：“适配器只返回意图，当前接口未执行直入或重新拆解”；CORE02：“`direct` 单节点直入的局部契约理由。Runtime 检查已有外部原子性证据。” 未定义 L1 `direct` 被接纳后的后继（留在根走 L2？跳过 L1 到 L2？不允许拆？） | 接口契约缺失 | G08 | 重要 | A3 状态语义 | R | 明确 L1 direct 的准入、事件、后继角色及是否允许后续拆分。 |
| `RR:D-13` | 假定知识；新增 shorthand 测试只能断言“提出 goal 的子节点被创建并完成”；精确契约需回读 CORE-02a/历史实现，违背“设计书可直接实现”的判据 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-13；受影响：CA-03、CI-02、CI-03；CORE02：“沿用 CORE-02a 简写；可用 `parts` 显式声明多个局部责任、检查和端口连线，成员记录复用上文的部件契约。” 未在现行四份真源展开简写（无 `parts` 时生成哪个子节点、端口/义务/检查如何继承） | 接口契约缺失 | G02 | 重要 | A2 接口Schema | R | 在 CORE02 内联 L2 propose 简写展开规则或给出唯一版本化引用。 |
| `RR:D-14` | 歧义；无法确定是否应新增“同任务提额恢复”测试；本单只测独立任务的高低预算对照（共享预算 3 vs 4） | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-14；受影响：CA-05、CI-10、T7；T7：“低预算运行合法深层任务，再以够用预算对照”“提高额度后按实际状态选行动”；未说明是同一 `task_id` 恢复还是另起任务；实现 `step` 对 `task["limits"] != canonical(asdict(self.limits))` 抛 `"resume requires the original budget limits"` | 接口契约缺失 | G11 | 一般 | A3 状态语义 | R | 明确提额属于新建运行还是同任务恢复，并由 Runtime 固定预算重开语义。 |
| `RR:D-15` | 不完整/歧义；F05/新增 L0 中断测试只能按“不重放、任务 UNKNOWN”断言；另一套合法的“在途重新结算+重试”实现会被误判 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-15；受影响：CA-05、T8；T8：“持久化身份、预算、工件和未决调用，回放幂等且无重复导出”；CA-05：“在途隔离/重新结算”；未定义中断的在途调用应永久失败、可重试、还是重新入队；实现将 work 标 `FAILED_TERMINAL`/L0 request `ABANDONED` | 接口契约缺失 | G03 | 阻断生产 | A3 状态语义 | R | 定义在途中断后的 work 状态、可重试性、次数与 task 终态。 |
| `RR:D-16` | 不可验证（缺有限判定方法）；单读 CORE02 写不出“字符串 behavior 应拒绝、何种 bundle 才通过”的有限测试；本文件测试依赖冻结 `behavior_proto.validator.validate` 和具体 `primitive_bindings` 结构 | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-16；受影响：CA-06；CORE02 L2：“已验证行为、可信实现工单和写权限都满足后才能进入 L3”；CORE02 L3 要求“已验证行为”；未指定用哪个校验器、哪些 gate（`enter_behavior`）和 `effective_view` 非空条件才叫“已验证” | 须集成实验验证 | G01 | 阻断生产 | A4 证据权限 | R | 明确“行为已验证”的冻结校验入口、必过 gate 与空视图拒绝规则。 |
| `RR:D-17` | 不可验证（缺矩阵工件）；开发者单测只能覆盖局部标记（T5/F03/新 L0 scope），无法从设计书生成完整矩阵；独立验收也必须自行定义矩阵才能计算“0 越权” | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §6 D-17；受影响：CA-05、T5；CA-05 要求覆盖“原始请求、机械适配前后、重试诊断、工具反馈、持久化可见字段及导出输入”，放置审查端标记；但设计书未给权限矩阵的字段/资源维度、工具授权记录 schema 与允许/拒绝期望表 | 须集成实验验证 | G06 | 阻断生产 | A4 证据权限 | R | 发布 Runtime 权限矩阵快照模板并用独立标记探针验收零越权。 |

### 02 role_schema（16 条）

| 编号 | 问题摘要 | 证据（文件/符号/原文） | 分类 | 同源组 | 优先级 | 归属 | 机制 | 建议处置 |
|---|---|---|---|---|---|---|---|---|
| `R-D01` | 矛盾（同一字段两种合法形态）；`l2_output` 同时接受 string 与 object；`RecursiveRuntime._check_behavior` 对非 dict 行为拒绝，旧 `L2Reasoner` 路径仍接受 string；测试无法判断 string 是合法语义行为还是仅旧接口兼容形态 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D01；受影响：CA-06、CI-08；CORE02：`behavior: string \| 提交局部行为`；CI-08：“BIR、BCS、Primitive 承载显式行为、契约、状态和可组合知识”；CA-06：“按所用行为出示有效 BIR/BCS 或有证明的兼容映射”；实现：`"behavior": ("intermediate_behavior", {"type": ["object", "string"]})` | 设计矛盾 | G01 | 阻断生产 | A2 接口Schema | C | 区分 legacy 自由文本与 BIR/BCS 结构化 behavior 的入口、校验和关闭权限。 |
| `R-D02` | 矛盾/不完整（动作数量与字段清单不一致）；`test_f08...` 依赖 `typed_hole`，但读者按 CORE02 六种动作无法知道其合法性；`L3` 测试无法从 CORE02 判断 `notes` 是否允许；文档字段总数表也可能随之失真 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D02；受影响：CA-06、CI-08；SCHEMA：“通过六种单键动作选择局部决策”；CORE02 L2 表只有 `ask/propose/plan/behavior/bind/stop` 六行；CI-08/CA-06 提“合法 Typed Hole”；实现 `_L2_ACTIONS` 有七个键（含 `typed_hole`）。CORE02 L3 表无 `notes`，SCHEMA 109 行称“可选 `notes`”，实现 `L3_OUTPUT` 有 `notes` | 设计矛盾 | G02 | 重要 | A2 接口Schema | C | 把 typed_hole 正式加入动作表并补 L3 notes 的可选字段声明。 |
| `R-D03` | 矛盾/不完整（继承输入无输入字段却称 purpose 模型填）；模型无法表达继承输入的消费目的/所属义务；多个 duty/check 时选择无设计依据；测试只能锁定 producer/acceptance，不锁 purpose | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D03；受影响：CA-03、CI-02、CI-08；CORE02 `inherits: string[]` 不含 purpose/duty；SCHEMA：`purpose` “模型填…图形或端口名无法确定目的”；实现自动写入 `"Consume the declared inherited input."`，并取 `witnessed[0]` | 设计矛盾 | G08 | 重要 | A2 接口Schema | C | 为继承输入增加显式 purpose/duty 字段或明确唯一 Runtime 默认规则。 |
| `R-D04` | 歧义（修订入口与格式）；无法从设计书确定 L1/L2 修订是否应走 role/1 `split` 还是旧 proposal 格式；无法判断已有子节点的修订应由谁接收 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D04；受影响：CA-03、CI-02、CI-03、T6；SCHEMA：“初次拆解适配器只收根提案；旧递归与修订保留旧入口”；CORE02：“根契约修订的 L1 投影用局部契约替代完整需求，并附上绑定该版本的局部提案及独立检查”；实现 `l1_proposal` 只允许根初始拆解，`decomposition_proposal` 被 Runtime 用于嵌套局部拆解/L1 修订 | 接口契约缺失 | G08 | 阻断生产 | A5 分解修订 | R+C | 明确初始根拆解、嵌套拆分、契约修订三类入口、Schema 与替换语义。 |
| `R-D05` | 不完整/实现限制；role/1 新适配器无法对已有子节点的父节点做替换/追加，也无法为无子节点父节点表达 OR 义务；“AND/OR 原样继承”在新路径不可达，现有测试只覆盖旧格式 OR | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D05；受影响：CA-03、CI-02、T6；CI-02：“可重新领取非原子节点并按反馈修订”；CA-03/T6 要反馈引发结构修订；实现 `if graph.children_of(parent.node_id): raise ValueError("role/1 L1 adapter expects initial decomposition")`；`Obligation` 的 `mode=="OR"` 要求 `len(self.children) >= 2` | 接口契约缺失 | G08 | 阻断生产 | A5 分解修订 | R+C | 定义已分解节点的保留/替换/删除与 OR 父义务表达，保证修订可达。 |
| `R-D06` | 不完整/假定知识（可信原子性证据契约）；测试只能断言键变化与 null/透传；无法从设计书构造合法/非法受信证据，也无法验证“缺失即非原子”的最终布尔判断（由 `L1Decomposer._child` 承担） | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D06；受影响：CA-01、CA-03、CA-06、CI-02；SCHEMA：`l1_child_evidence_key` “以任务、根、版本、别名、完整拆解提案绑定可信证据…缺证的字段展开为 null”；四 criteria 的“理由”为 Runtime 读取；未定义证据值类型、产生者、四项是否必须全有、冲突/部分评估的处理；`l1_child_evidence_key` 的 digest 算法也未在契约写明 | 接口契约缺失 | G08 | 阻断生产 | A4 证据权限 | R+C | 发布可信原子性评估 envelope、四项判据、部分/冲突规则与摘要约定。 |
| `R-D07` | 不完整（L2 可选字段 × 动作判定表）；无法决定 `{"stop":"...","scope":{...}}`、`{"bind":...,"uses":[...]}`、`{"ask":...,"primitives":[...]}` 等组合应允许、忽略还是 Schema 拒绝；测试只测 plan/behavior/propose 的已说明字段 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D07；受影响：CA-05、CA-06、CI-08；SCHEMA 只说明 `uses`、`primitives`、`scope` 可选及各自含义，未列哪些动作允许；实现每个 `oneOf` 分支都允许 `uses/primitives/scope`；`implement` 只在 `behavior` 分支允许；设计也未定义 `stop`/`typed_hole` 携带 `scope`/`uses` 的语义 | 接口契约缺失 | G02 | 重要 | A2 接口Schema | C | 在 L2 动作表列清 uses/primitives/scope/implement 的适用动作与条件拒绝。 |
| `R-D08` | 不完整/歧义（事实值、观察与来源）；测试只能用单来源、完全相等的 JSON 值；无法从设计书推出多来源/空来源/部分观察的期望；`fact` 同时表示键和值，易误读（与 TEST-AUDIT-01 D-09 交叉） | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D08；受影响：CA-05、CA-08、CI-05、CI-13；CORE02：“模型用 `fact` 摘要/选择实际观测值，Runtime 比对真实来源和原始值后回注”；SCHEMA：“`fact`（绑定键）”与“`facts` 模型用 `fact` 选择反馈内容”；`L0_OUTPUT` 的 `fact={}` 接受任意 JSON，`l0_answer` 用 `canonical` 比较且只检查 `source_refs` 真值；未定义多来源冲突、空观察、来源字段形状、比较失败后的具体错误契约 | 接口契约缺失 | G04 | 阻断生产 | A2 接口Schema | R+C | 统一 requested_fact/fact_value 等命名并定义值类型、比较与来源信封。 |
| `R-D09` | 不全（适配器 vs Runtime 校验职责）；直接调用 `decomposition_proposal` 可得到设计上非法提案；测试无法仅从该函数决定是否应拒绝，只能依赖下游；集成边界未定 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D09；受影响：CA-06、CA-08、CI-09、CI-13；CORE02：“全部原义务和子节点须被覆盖…图校验拒绝依赖环、越权与无进展环”；SCHEMA `acceptance[].input_ports`：“Runtime 校验集合及依赖覆盖”；实现 `decomposition_proposal` 只在自身检查未知义务/来源/依赖覆盖，未检查全父义务/uses 已登记/scope 包含；`l2_output` 将 `primitives` 子集/scope 边界留给 `L2Reasoner` | 接口契约缺失 | G02 | 重要 | A2 接口Schema | R | 明确适配器只做机械转换、全部输出必须经 Runtime 门禁，并列出联测 gate。 |
| `R-D10` | 不完整（L0 输入契约）；无法确定 L0 输入空值/错类型/额外 `tools`、`lookup_status` 的责任边界；新测试只能验证 `l0_input` 精确三字段与透传，不能写 L0 输入无效类 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D10；受影响：CA-05、CA-08、CI-05；CORE02 说 L0 接收 `question`、`fact`、`observation`，以及可选 `tools` 和 `lookup_status`；SCHEMA 说 `l0_input` 只有 `question`、`fact`、`observation`；实现 `l0_input` 只有 `safe`，无 `L0_INPUT` schema，也不验证空白 question/fact/observation 类型 | 接口契约缺失 | G02 | 重要 | A2 接口Schema | C | 定义 L0_INPUT schema 或明确 Runtime 预验证及 tools/lookup_status 所在层。 |
| `R-D11` | 歧义（非空、含非空白、trim）；可接受/拒绝“空串、纯空白、前后带空白、内部多空白、Unicode 归一化”的测试无法仅按设计写明；目前测试只覆盖明确的空/纯空白及 `S` 类 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D11；受影响：CA-06、CI-08；CORE02 同时用“非空字符串”“非空字符串数组”“端口名须含非空白字符”，而 `split.<别名>.goal`/check `method` 等只写 `string`；实现所有字符串统一 `pattern: r"\S"`，拒绝纯空白但保留首尾空白，不 trim | 可配置工程细节 | G12 | 一般 | 工程细节直接定 | — | 统一“至少一个非空白字符”与 trim/Unicode 规范化规则并写入 Schema。 |
| `R-D12` | 歧义（数组去重与层级不一致）；模型提交重复项是否合法未定义；根投影与子提案的唯一性语义不同；测试不能决定重复输入应接受/归一化/拒绝 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D12；受影响：CA-06、CI-08、CI-09；CORE02 只说 `scope`/`constraints`/`inherits`/`uses` 为字符串数组；实现 `L1_OUTPUT` 的 `_SCOPE`/`constraints`/`inherits`、`_L1_CHECK.uses`、`L2_OUTPUT` 的 `uses/primitives/scope` 使用 `unique=True`，而 `L1_INPUT` 的 `constraints`/`scope`数组没有 `unique=True`；下游 `NodeGraph.Scope`/`Node.constraints` 要求唯一 | 可配置工程细节 | G12 | 一般 | 工程细节直接定 | R | 统一所有字符串数组的唯一性规则，并由 Schema 或 Runtime 确定性规范化。 |
| `R-D13` | 歧义（同一名字两个概念）；测试/实现容易混淆“键”和“值”；`fact={}` 接受任意 JSON，而 `lookup.query.fact` 是 `TEXT`，两者合法性不同 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D13；受影响：CA-05、CA-08、CI-05；`l0_input` 的 `fact` 是“绑定键”/请求事实名；`L0_OUTPUT` 的 `fact` 是模型返回的实际观测值/摘要；`lookup.query.fact` 又是请求事实名；设计未用不同字段名区分 | 接口契约缺失 | G04 | 重要 | A2 接口Schema | C | 在 wire 与文档中用不同字段名区分事实键和事实值。 |
| `R-D14` | 不可验证（实际使用声明）；`l2_output` 只能检查 `uses` 是就绪端口的子集；无法用有限 Schema 测试证明计划/行为确实使用或未使用某依赖；需要执行追踪/独立检查器才能判定 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D14；受影响：CA-05、CA-06、CI-05；SCHEMA：“可选 `uses` 表示模型声称使用的就绪端口；查表生成端口到真实工件引用，Runtime 不补写消费声明”；未定义如何核对“声称实际使用”与行为/计划真实依赖是否一致 | 须集成实验验证 | G13 | 重要 | A4 证据权限 | — | 明确 uses 仅表示声明引用，真实使用由执行追踪或独立检查器核验。 |
| `R-D15` | 假定知识/不可验证（版本与声明字段计数）；无法用本文件测试核对计数表或版本漂移解析；测试只能检查常量值与 Schema 结构有效性 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D15；受影响：CA-06、CA-08、CI-08、CI-09；对比表给出总数/必填数（如 L1 19/11、L2 21/3），但设计书只给计数口径说明，未提供可执行清单；`VERSION` 是常量，跨角色说明“由调用侧登记在轨迹信封…按轨迹入口及显式版本选择解析器”，本文件没有版本字段或选择器 | 可配置工程细节 | G12 | 一般 | 工程细节直接定 | — | 把字段计数改为说明性指标并补版本选择器位置与漂移负例。 |
| `R-D16` | 假定知识（JSON Schema 方言、canonical、digest、CRITERIA）；实现者必须知道仓库惯例才能实现相等/摘要；测试只能断言关系不变量，不能断言摘要具体值；跨语言/独立实现有歧义 | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §6 R-D16；受影响：CA-06、CA-08、CI-08、CI-09；实现使用 `jsonschema.Draft202012Validator`、`canonical`、`digest` 与从 `l1_decomposer` 导入的 `CRITERIA`；设计书只说 Schema、`canonical` 对标、`l1_child_evidence_key` 绑定，未声明 JSON Schema 方言、SHA-256/规范化算法标准及四项 criteria 的规范名称/定义 | 可配置工程细节 | G12 | 重要 | 工程细节直接定 | R | 注明 JSON Schema 方言、canonical JSON/摘要标准及 CRITERIA 名称与聚合规则。 |

### 03 l1_decomposer（17 条）

| 编号 | 问题摘要 | 证据（文件/符号/原文） | 分类 | 同源组 | 优先级 | 归属 | 机制 | 建议处置 |
|---|---|---|---|---|---|---|---|---|
| `L1-D01` | 矛盾（未定义优先级/脱敏）；测试无法同时要求“拒绝提案原文可查”和“敏感/禁字段不落盘”；当前实现选择只留指纹、丢提案（5.1），既有测试曾锁该行为 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D01；受影响：CI-13；CORE_ACCEPTANCE：“已接受和被拒绝的提案均可查。”；CI-13：“安全、来源、授权和准入全程继承”；SCHEMA：“原始载荷和适配后的载荷均可对账” | 设计矛盾 | G09 | 阻断生产 | A4 证据权限 | R | 定义 rejected proposal 的隔离脱敏工件、访问权限、保留期与可重放摘要。 |
| `L1-D02` | 矛盾/优先级未定；单测无法判定 `L1Decomposer.submit` 是否应处理 `direct`、直入后是否产生 L1 轮次/图版本；本文件只能测试旧 `children/assignments` 路径 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D02；受影响：CI-02、T1；CI-02：“合法局部契约可直入”；T1：“具备局部契约的任务可直接 L2”；SCHEMA L1：“`direct` 单节点直入的局部契约理由……适配器只返回意图，当前接口未执行直入或重新拆解。” | 设计矛盾 | G08 | 重要 | A5 分解修订 | R | 明确 L1Decomposer 是否处理 direct、是否产生轮次/图版本及后继角色。 |
| `L1-D03` | 矛盾/不完整；测试无法确定原子节点收到反馈是否可被 L1 改为非原子；当前实现会在无设计授权下清除 `bounded_context`，可能为原子题强造节点 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D03；受影响：CI-02、T1、T6；CI-02：“可重新领取非原子节点并按反馈修订”；T1：“原子题实际单业务节点”；`_plan` 对 `atomicity.is_atomic` 在反馈后执行 `replace(... bounded_context=False, rationale="Reopened for decomposition after recorded feedback")`（约 271–274 行） | 设计矛盾 | G08 | 阻断生产 | A5 分解修订 | R | 规定可信原子性是否可由反馈撤回及审批规则，不可撤回时拒绝而非改写。 |
| `L1-D04` | 不完整（两套 wire 接口未在一处闭合）；无法从 L1 真源判断 `L1Decomposer.submit` 是否应直接接受 `minari.role/1` 输出，还是必须经过 `role_schema` 适配；缺少 `scope` 的新模型输出直接调用会被 `_child` 拒绝 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D04；受影响：CA-03、CA-06、CI-02、CI-08；CORE02：“`split.<别名>` 记录必含 `goal`、`outputs`、`duties`……可选 `scope`、`constraints`、`inherits`、`inputs`”；SCHEMA L1：“旧字段来自 `L1_SCHEMA`……`children[].node_id` Runtime 推导”；`l1_decomposer.py::CHILD_FIELDS` 固定要求 `node_id/goal/scope/constraints/inputs/outputs/dependencies/obligations/acceptance/atomicity` | 接口契约缺失 | G02 | 重要 | A2 接口Schema | R+C | 明确模型输出先经 role_schema 适配、旧 submit 只收 legacy wire 及必填字段。 |
| `L1-D05` | 不完整；无法推导外部反馈的材料来源和重复回执优先级；当前出现 5.3 的图推进后重放失败；单测只能核对绑定字符串 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D05；受影响：CI-06、CI-09、T8；P0 §2.1：“若发现冲突、遗漏、接口不明确，回到 L1 修订图、保留原始义务及版本”；`record_feedback` API 只有 `expected_revision/ref/summary`，没有来源、独立检查、work item/validator 绑定；T8：“回放幂等” | 接口契约缺失 | G05 | 重要 | A3 状态语义 | R+C | 定义反馈记录来源、关联 work/validator、签名/许可及重放与过期状态表。 |
| `L1-D06` | 假定知识/歧义；测试只能引用实现 docstring/默认值；无法判断 `max_depth=0`、负值、0 token、是否允许恰好耗尽；配置调整可能破坏未写入设计的边界 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D06；受影响：CI-10；P0：“根级累计调用/Token 限额及节点轮次、分解深度/数量、局部预算”；代码默认 `max_depth=4, max_children=8, max_nodes=64`、`RoundBudget(32, 200000, 8, 3)`；设计未给数字来源、合法范围、`max_nodes` 是否含根 | 可配置工程细节 | G11 | 重要 | 工程细节直接定 | R | 把默认数字、单位、合法范围、是否含根及 0 值语义写入配置 Schema。 |
| `L1-D07` | 不完整；测试无法决定应断言预算行 `STOPPED_BUDGET`、`ACTIVE` 还是消费方只看 remaining；无法保证回滚时 BUDGET_REJECTED 事件是否必须持久 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D07；受影响：CI-10、T7；CI-10：“耗尽终态”；T7：“保留穷尽原因，拒绝越限调用”；实测回滚后 `status=ACTIVE, remaining_invocations=0`，仅 L1 拒绝事件留原因 | 接口契约缺失 | G11 | 重要 | A3 状态语义 | R | 规定预算终态与图/轮次回滚的事务边界，并由 Runtime 单一口径判定耗尽。 |
| `L1-D08` | 不完整；现有测试只断言首次 intent 与递归无 intent；无法写“同节点重复修订不重复派发”或“修订取消旧 intent”的验收测试 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D08；受影响：CI-02、T3、T4；代码对每个“非原子且无子节点”的提案子节点返回 intent；设计未定义修订时未变化子节点是否重复产生 intent、谁消费、如何去重/取消、终态如何记录 | 接口契约缺失 | G08 | 重要 | A5 分解修订 | R | 定义 decomposition_intent 的身份、版本、去重、取消与消费生命周期。 |
| `L1-D09` | 不完整；5.4 的错配无法被单测判为非法；无法确定 local split 是否需要独立 L1 审计事件/图差异 artifact，还是 L2 receipt + 图 revision 足够 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D09；受影响：CI-03；CORE02：“契约变化意图交 L1，以兼容局部契约的拆分回包重新走正常图校验”；SCHEMA：“子提案仍由现行接口记录，接纳为新节点和动态领取属于 CORE-02b”；代码只查 L2 回执 `status == "PROPOSED"`，不绑定 proposal 内容 | 接口契约缺失 | G09 | 阻断生产 | A4 证据权限 | R | 定义 L2 回执与 apply_local 入参的等值绑定、审计记录及无伪造 L1 轮次口径。 |
| `L1-D10` | 歧义；不能写“任意多子节点拆分必须至少一条边”的通用测试（会误杀合法 OR/独立分支）；也无法据此发现无功能意义的独立假节点 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D10；受影响：CA-02、CA-03、CI-02、CI-12、T2；P0 §4.2：“普通非原子任务……至少一条真实依赖边”；T2：“两种独立输入各有可单测变换，之后聚合……至少一条真实依赖”；但 OR 互斥替代/独立分支可没有端口消费边，`L1Decomposer` 接受多子节点零依赖 | 接口契约缺失 | G08 | 重要 | A5 分解修订 | R+C | 按 AND/聚合与 OR/独立分支定义边必要性，并补无功能假节点反例。 |
| `L1-D11` | 不完整/优先级未定；无法判断格式非法请求是否也必须可查；测试不能同时断言“无事件”与“所有 rejected 均可查”；影响审计分母与冲突检测 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D11；受影响：CA-01、CA-04；`submit` 在事务前对空白 identity、非正 `expected_revision`、`feedback_ref` 空白、`safe(identity)` 抛普通 `ValueError`，不写 `l1_decomp_events`；语义拒绝才有持久 `REJECTED` | 接口契约缺失 | G09 | 重要 | A4 证据权限 | R | 区分不可绑定信封与已绑定 invocation 的拒绝，明确哪些必须持久落事件。 |
| `L1-D12` | 不完整/假定知识；既有测试只检查字符串前缀（5.2）；无法从设计书写“输出工件可被 `Store.read`/导出消费”的有限测试 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D12；受影响：CA-08；代码返回 `l1-decomp:<digest>/input\|output\|validator`，未调用 `Store.artifact`；设计未说明 L1 工件应由 L1Decomposer 还是上层 Runtime 落盘、格式为何 | 接口契约缺失 | G09 | 阻断生产 | A4 证据权限 | R | 指定 L1 提案/输出/validator 工件格式、摘要、存储归属与 refs 约定。 |
| `L1-D13` | 不完整/假定知识；直接旧 wire 的调用方可自报四个字符串使节点被标成 atomic，测试只需传字符串；无法按设计证明“可信评估”来源 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D13；受影响：CA-03、CA-06、CI-02、CI-13；SCHEMA：“`children[].atomicity` Runtime 推导……从可信评估读取局部责任证据”；`_child` 直接接收调用方 `atomicity` 字符串并执行 `Atomicity(*(item is not None for item in evidence), rationale)`（约 101–128 行） | 接口契约缺失 | G08 | 阻断生产 | A4 证据权限 | R | 要求 legacy atomicity 带可信证据引用/签名或标注仅受信内部入口并加门禁。 |
| `L1-D14` | 歧义；`test_lost...` 镜像目标、OR 单替代拒绝的测试依据部分来自实现/NodeGraph；无法判断合法重述父目标的窄 scope 子节点是否允许 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D14；受影响：CA-02、CA-03、CI-02；设计只说 L1 拆出“有局部目标的节点集合”“互斥候选为 OR”；代码规定目标按 `casefold().split()` 归一化后不得与父/兄弟相同，且 OR 替代必须 ≥2，设计未列规则 | 可配置工程细节 | G08 | 一般 | A5 分解修订 | R | 明确局部目标 distinct、大小写/空白归一、同文不同 scope 与 OR 最小替代数。 |
| `L1-D15` | 不可验证/不完整；在 L1 层无法写有限测试证明方法真的可执行/独立；测试只能查字符串非空和端口引用。若把语义验证放 L1 会误把文本当验证 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D15；受影响：CA-06、CA-09、CI-08；设计：“节点须有……独立可执行/可核验验收方法”；SCHEMA：“`method` 是可核验的验收方法意图……实际结果由独立校验产生”；`_acceptance` 只要求非空字符串 | 须集成实验验证 | G13 | 重要 | A4 证据权限 | — | 明确 L1 只做结构检查，可执行/独立性由 NodeGraph/L2/L3/Validator 按层验收。 |
| `L1-D16` | 不完整；不能在本文件写来源/许可继承验收；当前 `safe` 只挡敏感内容，不能证明权限/许可沿 L1 feedback/proposal 传递 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D16；受影响：CI-13；P0：“上下游继承真实 source_refs、许可、污染、权限和禁训决议”；`record_feedback`/事件仅存文本字段，未定义 source/license/permission 承载字段 | 接口契约缺失 | G06 | 重要 | A4 证据权限 | R+C | 定义 L1 事件/反馈的来源许可信封或明确由 Runtime 统一注入并在导出前核验。 |
| `L1-D17` | 假定知识；`test_child_identity...` 只能把“删除后历史 ID 不可复用”当实现规则；无法判断新任务/新 run 是否允许同名 ID 或合法重建 | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §6 L1-D17；受影响：CA-03、CA-08、CI-09；SCHEMA：“`L1Decomposer._plan` 检查重名、分支归属和废弃 ID”；设计未解释“废弃 ID”何时产生（被移除节点及其后代？跨 revision？跨 run？）也未给 ID 字符/长度/大小写规则 | 可配置工程细节 | G09 | 一般 | 工程细节直接定 | R | 定义 ID 命名空间、字符长度、废弃条件与跨版本复用规则。 |

### 04 l2_reasoner（19 条）

| 编号 | 问题摘要 | 证据（文件/符号/原文） | 分类 | 同源组 | 优先级 | 归属 | 机制 | 建议处置 |
|---|---|---|---|---|---|---|---|---|
| `L2-D01` | 矛盾/不完整（动作表与角色实现不一致）；无法从设计书判断 `typed_hole` 是非法动作、仅递归动作还是通用动作；测试不能决定旧模式应拒绝还是接受，也无法确定 Typed Hole 的检查/状态字段。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D01；受影响：CA-06、CI-08；SCHEMA：“通过**六种**单键动作选择局部决策”（动作表只有 behavior/plan/bind/propose/ask/stop）；CORE02 动作表同样六种；CI-08 要求“保留 UNKNOWN、合法 Typed Hole”，CA-06 要求“可验证的 Typed Hole 或诚实未决”；`role_schema.L2_OUTPUT` 与 `l2_reasoner.OutputKind` 实际有第七种 `typed_hole`，且仅递归模式允许。 | 设计矛盾 | G02 | 重要 | A2 接口Schema | C | 把 typed_hole 纳入动作表并写清适用模式、payload、检查器与状态规则。 |
| `L2-D02` | 矛盾（`behavior` 类型与语义）；无法判断字符串行为是否可关闭、dict 行为在旧模式/新模式的合法类型及校验归属；测试只能锁当前模式分支。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D02；受影响：CA-06、CI-08；CORE02：“`behavior: string`\|提交局部行为”；SCHEMA：“`payload.behavior` … 局部中间行为，可有不同有效表述或方案”“`bind` 和 `behavior` 可以表达可供验收的局部结果”；CI-08 要求 BIR/BCS 显式行为；`role_schema` 允许 `object` 或 `string`；`l2_reasoner` 旧模式强制字符串、递归模式允许 dict 且不验证。 | 设计矛盾 | G01 | 阻断生产 | A2 接口Schema | C | 拆分自由文本候选与已验证 BIR/BCS bundle，或按模式声明类型/校验/关闭规则。 |
| `L2-D03` | 矛盾/优先级未定（关闭权与模式差异）；测试无法从设计推导 `close=True` 在非 PASS/STOP/非原子父节点时应“拒绝”还是“降级”；旧/递归 API 语义冲突会掩盖调用错误。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D03；受影响：CI-03；SCHEMA：“模型回包没有 `close`、`business_status` 或 PASS。Runtime 只在现行 `_admit` 的原子性、证据和绑定门禁全部通过后关闭”；CORE02：“`bind` … 关闭由独立检查及图门禁决定”；实现旧模式 `submit(close=True)` 在无 PASS 时拒绝，递归模式却静默把 `close` 降为 `False`，且允许有子节点的非原子父节点关闭。 | 设计矛盾 | G03 | 阻断生产 | A3 状态语义 | R | 统一 close 请求在两模式的拒绝/降级规则及非原子父节点的关闭门禁。 |
| `L2-D18` | 矛盾/歧义（OR 互斥与多证据）；当多个 OR 替代均有证据时，闭合选谁、是否应拒绝、是否保留历史替代无定义；测试只能避免断言具体被选项。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D18；受影响：CA-02、CA-04、CA-06、CI-02、CI-03；P0：“互斥候选为 OR，不把所有候选都当成已完成子节点”；NodeGraph 只要求 OR 选择一个 child 的 choice，不阻止多个 OR 子节点各自写入证据；`closure_choices` 取第一个有证据的子节点，没有排他/冲突检验。 | 设计矛盾 | G08 | 阻断生产 | A3 状态语义 | R | 规定 OR 恰好一个有效替代或多选时的拒绝/保留规则并由 Runtime 检查。 |
| `L2-D04` | 不完整/歧义（`local_results` 与字段命名）；无法确定 `local_results` 的精确形状（obligation_id → 列表？只含 outputs 还是 checks？顺序/去重？空义务是否出现键）、旧投影/新 wire 的规范字段名；直接 L2 测试无法据此构造精确期望。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D04；受影响：CA-04、CA-08、CI-03、CI-05；CORE02：“`role_schema.l2_input` 投影 `goal`…`applicable_obligations`、`boundary`、`dependencies`、`primitive_refs`、`feedback`，并按当前义务附已验收的 `local_results`。依赖和子结果使用工件引用。” SCHEMA 的 L2 可见字段列表只写 `applicable_obligations`，未写 `local_results`；`L2Reasoner.project` 实际返回 `ancestor_obligations`，由 `role_schema` 改名。 | 接口契约缺失 | G02 | 重要 | A2 接口Schema | C | 补 local_results 的精确 JSON 形状、顺序/去重/版本绑定及字段映射表。 |
| `L2-D05` | 不完整（`parts` 契约缺失与校验归属）；测试无法决定非法 `parts` 应在 `role_schema`、`L2Reasoner` 还是 `L1Decomposer.apply_local` 被拒绝；当前可在 L2 记录任意 `parts` 为 PROPOSED。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D05；受影响：CA-03、CA-06、CI-02、CI-03；CORE02：“`propose: {goal, checks, scope?, contract_change?, parts?}` … 可用 `parts` 显式声明多个局部责任、检查和端口连线，成员记录复用上文的部件契约”；SCHEMA L2 字段表没有 `parts`，只描述 `goal/scope/checks/contract_change`；`L2Reasoner` 只允许 `parts` 字段存在但不检查内容，旧模式也不消费它。 | 接口契约缺失 | G02 | 阻断生产 | A2 接口Schema | C | 在 L2 Schema 补 parts 契约并明确 role_schema/L2Reasoner/apply_local 的校验归属。 |
| `L2-D06` | 不完整（业务状态判定表）；无法推导未关闭但检查 PASS、STOP 在 FAIL/UNKNOWN 后、递归非原子父节点等组合的 `business_status`；测试只能锁当前实现，可能把状态语义当成正确。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D06；受影响：CA-01、CA-04、CI-03、CI-06；P0：“DONE 是工作结束而非业务 PASS；UNKNOWN 是缺证/未决，和 FAIL 及基础设施中断分别记录”；SCHEMA 只规定关闭门禁与 `stop` 不能关闭；CORE02 `bind` 关闭由独立检查/图门禁决定、`stop` 保留失败或缺证状态；设计没有定义 `(verdicts × kind × close × atomicity/children) → business_status` 的完整表（尤其 PASS 检查但 `close=False` 当前为 UNKNOWN）。 | 接口契约缺失 | G03 | 阻断生产 | A3 状态语义 | R | 增加 verdict × kind × close × atomicity 的 business_status 完整判定表。 |
| `L2-D07` | 不完整/假定知识（独立 checker 契约与证据校验）；无法写“伪造/不可读 evidence_ref 必须被 L2 拒绝”的设计测试；当前直接 L2Reasoner 可接受不存在的证据引用（运行时 wrapper 只对 PASS 读 Store）。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D07；受影响：CA-06；CORE02 只说“独立检查失败或补足事实后，Runtime 走同一 L2 输入输出 Schema。适用检查失败、缺口事实、修订后的局部产物分别由持久工件提供”；CA-06 要求“用冻结校验器检查授权和语义…交付引用同一份经验证工件”；设计未定义 checker 返回对象的键集合、verdict 枚举（PASS/FAIL/UNKNOWN）、`evidence_ref` 是否非空即可、是否必须存在于 Store/可读、是否必须覆盖全部 `goal.checks`、失败时错误契约。实现只做形状/枚举校验，不读 `evidence_ref`。 | 接口契约缺失 | G01 | 阻断生产 | A4 证据权限 | R+C | 定义 checker 返回 schema、证据可读/摘要校验责任及 verdict 对应必填字段。 |
| `L2-D08` | 不完整/歧义（反馈原因迁移矩阵）；无法判断 PASS+local_plan 重复是否合法、`gap_expired` 是否可消费、L1 修订后应使用何种 cause/可见字段、`feedback` 与 `independent_failure` 的区分；测试无法覆盖未定义格。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D08；受影响：CA-04、CI-06、CI-09、T6；P0：“再推理必须引用实际反馈、缺口、分解变化或独立失败，不能仅多采样”；CORE02 plan：“优先保留检查诊断，重复同一状态由轮次门禁终止”；实现额外有：`feedback` 在 PASS 时拒绝，但递归 local_plan 例外；`independent_failure` 必须含 FAIL；`gap` 必须前一请求+精确响应；`decomposition_change` 必须图/节点版本推进；递归 L1 续跑返回合成 reason；递归 `gap_expired` 在图推进后允许 feedback。设计没有完整 cause 表。 | 接口契约缺失 | G05 | 重要 | A3 状态语义 | R+C | 定义前轮角色/verdict/请求/版本 × change_kind 的反馈原因迁移矩阵与条件字段。 |
| `L2-D09` | 不完整（缺口队列前置条件）；测试无法从设计判断无队列表、`L0NodeQueue` 等待态、直接 L2 调用时 gap 是否应合法；需要手工 `claim` 才能写 gap 测试，且替换调度器可能被拒。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D09；受影响：CA-05、CI-05、CI-09、CI-14；P0：“同一节点提出缺口 request，绑定 task/node/work item/revision”；CORE02 L0：“Runtime 同时核对任务、节点、工单、图版本与节点版本”；SCHEMA 只写 `input_port` 可选、Runtime 校验并绑定身份；`L2Reasoner._claimed_gap_work` 额外要求 `node_queue_nodes`/`node_queue_work` 两张表存在，节点与工单均 `CLAIMED` 且版本匹配，否则拒绝。 | 接口契约缺失 | G05 | 重要 | A3 状态语义 | R | 明确 gap 提交的前置领取状态、无队列表行为及可替换调度器的边界。 |
| `L2-D10` | 不完整/歧义（投影清单、反馈变体与泄漏策略）；无法从设计写出精确投影 schema/反馈变体测试；无法判断合成 `l2_structure` 是否合法、哪些子串/字段算泄漏；测试可能把实现魔法值当设计。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D10；受影响：CA-05、CA-08、CI-05、CI-13；SCHEMA 列出可见 `goal/applicable_obligations/boundary/dependencies/primitive_refs/feedback`（Runtime 保留 `target`）；实现额外有 `ancestor_obligations`、`local_results`，`feedback` 有多种形状（`checks`、`prior_plan`、`gap_response`、`gap_expired`、`independent_failure`、`reason`），并存在 `goal.checks` 为空时合成 `["l2_structure"]`、8 字符子串泄漏阈值和固定 `_FORBIDDEN_FIELDS` 列表。 | 接口契约缺失 | G06 | 重要 | A4 证据权限 | R | 给出各模式投影 JSON Schema 与 feedback 变体表，并由 Runtime 统一做确定性过滤。 |
| `L2-D11` | 不完整/歧义（Primitive 白名单与版本）；无法推导白名单构造非法类、投影可见候选集合及版本漂移测试；实现“仅请求才可见”可能与 SCHEMA“已允许候选”读法不同。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D11；受影响：CA-06；CA-06：“合法 Primitive 候选及准入版本”；SCHEMA：“`primitive_refs` … 可选 `primitives` 选择使用哪个已投影候选；候选准入仍由 Runtime 管理”；docstring 写 `primitive_allowlist` 映射 `(task,node,node_version)` 且“已列候选只有请求时才可见”；设计没有定义 allowlist 输入格式、由谁持有、投影应暴露全部允许还是子集、重复/未知处理及节点版本变化时的失效规则。 | 接口契约缺失 | G07 | 阻断生产 | A4 证据权限 | R+C | 定义 allowlist 所有者/格式、可见策略、版本失效与 primitives 使用一致性。 |
| `L2-D12` | 假定知识/不完整（L2 工件、摘要与事件 schema）；只能按实现假设写工件篡改/摘要测试；若独立实现按设计书重做，无法判断引用/事件是否符合 CA-08；测试只能测不变量。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D12；受影响：CA-08；跨角色只写旧 Store 使用 `L2Reasoner.read_artifact`；CA-08 要求逐实体关联、所有必要动作/事件/工件有唯一合法来源；设计未说明 `l2:<digest>` 引用格式、三张表 schema、摘要算法、事件名/字段（`PROJECTED`/`PROJECTION_REJECTED`/`SUBMISSION_REJECTED`）、保留期与拒绝事件绑定规则。 | 接口契约缺失 | G09 | 阻断生产 | A4 证据权限 | R | 补充 L2 工件信封、摘要算法、事件最小字段与拒绝持久化规则。 |
| `L2-D13` | 不完整（STOP/TYPED_HOLE 的检查与 validator 语义）；无法推导 STOP/TYPED_HOLE 的 validator 期望、是否允许/要求 observation、业务状态；测试只能锁当前分支。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D13；受影响：CA-06、CI-08；SCHEMA 只写 `stop` “不能关闭节点，独立校验与 Runtime 决定实际终态”；CORE02 只写 `stop` “保留已有失败证据或缺证状态”；CI-08/CA-06 要求保留合法 Typed Hole/UNKNOWN；实现中 `TYPED_HOLE` 跳过 checker、`checks={}`，`STOP` 仍调用 checker，二者都写 validator 工件；设计未规定这类动作是否必须运行 checker、validator checks 形状与业务状态。 | 接口契约缺失 | G03 | 重要 | A3 状态语义 | R+C | 规定 STOP/TYPED_HOLE 的 checker 调用策略、validator 形状、条件字段与状态映射。 |
| `L2-D14` | 不完整（behavior 与输出端口关闭）；无法从设计写出 behavior 关闭有输出节点的预期；现有测试只覆盖无输出 `behavior` 与有输出 `bind`。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D14；受影响：CA-04、CA-06、CI-03、CI-08；SCHEMA 写 `bind` 用输出名选择结果归属并校验全覆盖，同时写“`bind` 和 `behavior` 可以表达可供验收的局部结果”；实现关闭门禁规定 `node.outputs and kind is not BINDING` 时拒绝 `behavior` 关闭。设计未说明有输出端口的节点能否以 `behavior` 直接关闭或必须再 `bind`。 | 接口契约缺失 | G02 | 重要 | A2 接口Schema | C | 明确有输出端口时 behavior 是否可关闭、是否必须后续 bind。 |
| `L2-D15` | 假定知识/不完整（数值、长度与规范化）；无法推导超长/零/负/布尔值/Unicode/嵌套深度边界；测试只能采用仓库 canonical 惯例与实现当前 errno。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D15；受影响：CA-06、CA-08、CI-08、CI-09、CI-10；设计未给输出大小、plan 步数、`goal.checks` 数量、evidence_ref/observation 长度、`attempt`/`tokens_used` 上界、超时；实现使用非空/去重/正整数/非负整数约束及 canonical JSON 排序（摘要/指纹）与 8 字符泄漏阈值，但算法/限额未在角色契约声明。 | 可配置工程细节 | G11 | 一般 | 工程细节直接定 | R | 把数值/长度/嵌套/attempt 限额与 canonical 规则写入配置/Schema。 |
| `L2-D16` | 不完整（无效信封与拒绝事件）；测试无法一致断言每个拒绝都有持久事件或哪些必须无事件；CA-08 对账分母和拒绝可查性有歧义。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D16；受影响：CA-01、CA-08；CA-01：“每项有入场、决策与验证事件”；CA-08：“已接受和被拒绝的提案均可查”；实现中空白 task/node 在事务前拒绝（无事件），其他非法参数在事务内记录 `SUBMISSION_REJECTED`，投影非法字段记录 `PROJECTION_REJECTED`；设计未区分“无法绑定身份的请求”与“可绑定 invocation 的拒绝”，也未规定拒绝事件保留原始载荷/摘要。 | 接口契约缺失 | G09 | 重要 | A4 证据权限 | R | 定义请求信封校验顺序、拒绝事件落点、最小字段与脱敏保留规则。 |
| `L2-D17` | 不完整/歧义（attempt 语义与默认）；测试无法断言默认 attempt 或重试递增规则；只能测显式正整数和非法值。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D17；受影响：CI-06；CI-06：“候选、尝试、轮次、图修订分开”；P0 要求记录 `round/attempt`；实现 `attempt=None` 时由 NodeRounds 默认 `next_round`（`effective_attempt = attempt if attempt is not None else next_round`），设计未定义 attempt 是重试序号、候选尝试还是调用尝试，也未定义默认值和上限。 | 接口契约缺失 | G05 | 一般 | 工程细节直接定 | R | 定义 attempt 是重试/候选/调用序号、默认值、与 round/candidate 关系和上限。 |
| `L2-D19` | 不可验证（自然语言泄漏）；无法写出有限成本、可判定“无隐藏答案/整题代码”的 L2 单测；现有测试只能放合成标记，不能签发 CA-05/CA-06 的隔离通过。 | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §6 L2-D19；受影响：CA-05、CA-06、CI-05；P0：“不把整个任务、全部兄弟任务或隐藏答案塞给一个 L2 调用”“不能把整题代码或最终方案隐藏在某个初始工件/候选请求内”；实现只能做禁用字段名归一化、已知跨节点契约/证据字符串或 ≥8 字符子串匹配，无法验证语义改写、同位语或编码隐藏。 | 须集成实验验证 | G06 | 阻断生产 | A4 证据权限 | — | 明确语义泄漏归独立审查与受控标记探针，L2 只承诺结构化字段防御。 |

### 05 l0_recovery（17 条）

| 编号 | 问题摘要 | 证据（文件/符号/原文） | 分类 | 同源组 | 优先级 | 归属 | 机制 | 建议处置 |
|---|---|---|---|---|---|---|---|---|
| `L0-D01` | 矛盾/职责边界；无法判定伪造来源/权限应由 `role_schema` 还是 `L0Recovery.respond` 拒绝；当前出现 5.1/5.2；直接 L0 测试与 Runtime 测试可能互相补洞。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D01；受影响：CA-05、CA-08、CI-05、CI-13；CORE02：“模型用 `fact` 摘要/选择实际观测值，Runtime 比对真实来源和原始值后回注”；SCHEMA：“`facts` Runtime 推导 / 模型填……Runtime 以请求中的 `requested_fact` 作为键，核对真实观察后生成可信事实信封”“`source_refs` Runtime 推导……回包无权编造工件来源”；但 `respond` 直接接收调用方的 `facts/source_refs/source_metadata`，同时 `role_schema.l0_answer` 又自行比较观察值。 | 设计矛盾 | G04 | 阻断生产 | A4 证据权限 | R | 把事实与来源/权限校验收口到唯一 Runtime 层并拒绝未记录来源。 |
| `L0-D02` | 歧义/判定表空格；现有 `test_exact_wake...`/`test_stale...` 在只记录 artifact 后成功 `respond`，但读者无法从设计书推导这是合法早停还是遗漏；新测试无法覆盖“found 后立即答复”的正反边界。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D02；受影响：CI-05、T5；T5：“制作事实初始可用、可由授权工具取得、必须澄清及拒绝授权的变体”“事实现成时不造缺口”；CI-05：“先工件，再授权工具，再必要澄清”；SCHEMA：“Runtime 保留先查项目工件、再走授权工具、最后才请求澄清的顺序。”未说明 `PROJECT_ARTIFACT` 为 `found` 后是否必须继续 tool/ask，还是可立即 `respond`。 | 接口契约缺失 | G04 | 重要 | A3 状态语义 | R | 补 artifact found 即答复、未命中才进 tool、拒绝才进 ASK_USER 的阶段表。 |
| `L0-D03` | 不完整（枚举未定义）；新增测试只能按实现常量选 `denied` 等代表；无法判断 `denied`/`unavailable` 是否必须继续 ASK_USER、`error` 是否终态、`found` 是否必须带 artifact_refs。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D03；受影响：CA-05、CA-08、CI-05、CI-09；SCHEMA 只说 stage/outcome 来自实际查询；CORE02 只列 `lookup/clarify/stop`；代码采用 `found/not_found`、`completed/unavailable/denied/error`、`asked`，设计书未给出集合、必填字段与转移结果。 | 接口契约缺失 | G05 | 重要 | A2 接口Schema | R+C | 定义 outcome 枚举、各 outcome 的下一步及 artifact_refs/tool_ref/authorization_ref 条件必填。 |
| `L0-D04` | 不完整（停止/放弃 API 与状态）；直接测试无法推导 `retry=True` 应回 READY 还是保持错误、`retry=False` 是否必须 `FAILED_TERMINAL`；5.3 的预算边界无参照；`abandon` 重入/未知请求的错误契约未定。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D04；受影响：CA-01、CA-05、CI-09、CI-10；CORE02 仅说“`stop` 结算挂起请求”；设计未定义 `abandon(request_id, *, reason, retry)`、`L0_ABANDONED`、ABANDONED 状态、`retry` 布尔语义、node/work 终态、幂等与失败补偿。 | 接口契约缺失 | G03 | 重要 | A3 状态语义 | R | 定义 stop/abandon 的状态迁移、retry 语义、补偿、重入与未知请求契约。 |
| `L0-D05` | 矛盾/不完整（失效粒度）；无法写“改 sibling 后 target 的旧 L0 请求应继续还是过期”的测试；现有 stale 测试只覆盖 target 自身被修订；可能造成无关修订扩大失效。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D05；受影响：CI-05、CI-09、CI-14；CI-09 禁止“节点版本变化后消费旧证据”，CI-14 要求“未受影响的合法工件可复用”；代码把所有 `graph.revision` 变化都视为请求/步骤/响应 stale，即使 target `node_version` 未变；`L0Recovery` 自身不自动 abandon，Runtime 在下一次 step 才做。 | 接口契约缺失 | G05 | 重要 | A3 状态语义 | R | 明确 graph revision 与 node_version 的失效比较规则，保持未变节点合法复用。 |
| `L0-D06` | 不完整/优先级未定（状态口径）；5.4 的双口径导致无法在 CA-01/CA-07/CA-08 判定 ABANDONED 请求应作为 UNKNOWN、排除行还是独立状态；`l0_not_woken` 原因无法区分未答复与已放弃。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D06；受影响：CA-01、CA-07、CA-08；P0 列 READY/CLAIMED/WAITING/DONE/FAILED/UNKNOWN，未列 L0 request 的 ABANDONED；SCHEMA 说 `L0Recovery.respond` 负责状态更新；实现 request 原列只允许 WAITING/WOKEN，ABANDONED 靠侧表叠加，而导出读原始列。 | 接口契约缺失 | G03 | 阻断生产 | A3 状态语义 | R | 统一 request 状态持久列与导出视图，显式区分 ABANDONED 与未答复。 |
| `L0-D07` | 不完整（校验优先级）；新负例只能锁定当前实现的优先级（payload 先于身份/状态），未来修复可能改变异常类型；`already resolved` 与 `bad payload` 的测试预期无法从设计书推出。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D07；受影响：CA-05、CA-08、CI-05、CI-09；设计列出 response 的精确门禁，但未规定同一请求同时存在未知字段、空 facts、无绑定 metadata、已 WOKEN、错 task/node/work/book revision 时的检查顺序与事件类型。 | 接口契约缺失 | G04 | 重要 | A3 状态语义 | R | 给出 response 校验顺序表及每格错误码/事件，避免负例锁死实现顺序。 |
| `L0-D08` | 不完整（来源信封）；5.1/5.2 的伪造来源/权限无法单测拦截；也不确定多工具同源 license 不同应合并、拒绝还是保留两条；`facts` 允许 list 还是仅 object 没有设计表。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D08；受影响：CI-05、CI-13；设计只说“真实 source_refs、许可、污染、权限和禁训决议”“source_metadata由 `_inherit_source_metadata` 继承”，未给 `source_ref` 命名空间/唯一性、metadata 字段、多个工具同源冲突、缺权/空来源、显式 metadata 与继承值不一致时的规则；实现只对工具继承做精确比较。 | 接口契约缺失 | G04 | 阻断生产 | A4 证据权限 | R+C | 定义 response 来源信封、metadata 为步骤投影、冲突/缺失策略及条件字段。 |
| `L0-D09` | 假定知识；无法仅按设计写 L2 gap 的合法/非法键测试，跨语言/独立实现也不知道必须遵守前缀与 receipt 结构；测试容易锁死实现细节。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D09；受影响：CA-05、CA-08、CI-05、CI-09；CORE02/SCHEMA 只说“`gap_key` 从 L2 挂起记录产生”；实现硬编码 `L2_GAP_PREFIX = "l2-gap:"` 并通过 `json_extract(receipt, '$.request.request_id')`、`work_item_id`、`revision`、`round_work_item_id IS NOT NULL` 验证回执。设计未写前缀、receipt JSON 路径或绑定字段。 | 可配置工程细节 | G12 | 一般 | 工程细节直接定 | R | 将 L2→L0 gap 绑定版本化或声明 gap_key 不透明并由 Runtime 回执映射。 |
| `L0-D10` | 歧义/不可验证（事实字段语义）；无法从设计书推导禁止字段完整性；`facts={"node_answer":...}` 与嵌套 `final_answer` 的测试依赖代码黑名单；独立模型可能输出未知但合法的推理字段。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D10；受影响：CI-05；设计要求“返回事实和来源而不是替节点推理出答案”，但未定义 facts 允许 object/list、空对象/列表、嵌套字段、键大小写/连字符规范化、哪些 token 构成“答案/推理”；实现使用名称黑名单和规范化，可能漏掉同义字段或误拒正当事实。 | 接口契约缺失 | G04 | 重要 | A2 接口Schema | R | 定义允许的事实/provenance Schema 与递归禁止规则，替代名称黑名单。 |
| `L0-D11` | 不完整（权限/摘要绑定归属）；在本文件无法证明 CA-05/CI-13 的可见权限矩阵、摘要校验、越权拒绝；可能出现只验证“有授权字段”而不验证实际 grant 的假覆盖。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D11；受影响：CA-05、CI-13；CORE02：“项目工件查询按任务、事实键和当前节点读范围授权，用 Store 读取并校验内容摘要。授权工具选择由同一读范围和显式注册的授权记录共同约束。”但 L0Recovery API 只接收字符串 `tool_ref/authorization_ref/source_refs`，无 task fact、读取范围、内容摘要或 grant 实体；测试使用任意合成字符串。 | 接口契约缺失 | G04 | 阻断生产 | A4 证据权限 | R+C | 明确项目工件/授权工具校验归属及步骤必须持久化的摘要/grant/scope 字段。 |
| `L0-D12` | 歧义（阶段重复）；无法决定第二个 tool/ask 是合法补充还是应拒；新增/既有测试都不能覆盖同阶段重复（只测回退）。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D12；受影响：CI-05；设计只说“先查项目工件、再走授权工具、最后才请求澄清”，未说明每阶段可否调用多次、允许多工具/多轮澄清、重复同阶段是否合法；实现禁止回退但允许同 rank 重复。 | 接口契约缺失 | G05 | 重要 | A3 状态语义 | R | 定义 L0 阶段状态机、同阶段重复次数、并行/顺序与推进/结束条件。 |
| `L0-D13` | 矛盾/歧义（中断与放弃）；本文件不能单独确定中断后的 pending/response 状态；跨层测试可能把“重算”与“不可重放”都当合法而无法对账。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D13；受影响：CA-05、T8；T8/CA-05 要“WAITING/在途调用时停进程”“在途隔离/重新结算”，CORE02 只说 `stop` 结算挂起；实现把中断调用/超版请求转 `ABANDONED`（`retry=False`）或 `retry=True` 重排，设计未规定何时保留 WAITING、何时 ABANDONED、在途调用是否重放。 | 接口契约缺失 | G03 | 重要 | A3 状态语义 | R | 给中断状态矩阵：pending/in-flight、各实体状态、重试次数、隔离与导出标记。 |
| `L0-D14` | 不可验证（职责错层）；无法在 `L0Recovery` 单元测试中证明“事实现成时不造缺口”，只能依赖上层 `RecursiveRuntime`/模型投影测试；容易把 L0 当责任层。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D14；受影响：CI-05、T5；T5：“事实现成时不造缺口”；CI-05：“先工件……再必要澄清”；`request_gap` 没有“初始事实是否已可用”的输入或检查，直接接受新 gap；设计未指定由 L2/模型还是 L0 拒绝。 | 接口契约缺失 | G04 | 重要 | A3 状态语义 | R | 明确初始事实可用性由 L2/Runtime 判定，L0 只处理已挂起缺口。 |
| `L0-D15` | 假定知识（版本来源）；测试只能以当前实现的版本变化构造 stale，无法判断“仅 sibling 修改”是否应使 target 请求过期，也无法独立实现同一规则。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D15；受影响：CI-05、CI-09、T8；设计要求绑定 graph revision/node version，但未说明 `NodeGraph.revise` 是否每次图编辑都增 graph revision、哪些编辑增 node_version、node_version 与图 revision 的比较优先级；代码/测试直接依赖当前 `NodeGraph` 行为。 | 可配置工程细节 | G05 | 重要 | 工程细节直接定 | R | 把 graph/node/port version 的生成递增与失效作用域写入设计并由 Runtime 持有。 |
| `L0-D16` | 不完整（幂等命名空间）；无法从设计书决定“同 invocation 用于另一个 request 是 replay 还是 conflict”，也无法判定响应字段顺序/None 归一化是否等价；测试只能按实现行为锁边界。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D16；受影响：CA-05、CI-09、T8；CI-09/T8 只说“重复消息幂等/回放去重”，未定义 invocation 的作用域（run/task/request）、JSON 键序规范化、同 invocation 跨请求复用、冲突事件的保留、拒绝后重试是否可复用 invocation；实现按 `run_id` 唯一并比较 canonical 后的字段。 | 可配置工程细节 | G05 | 一般 | 工程细节直接定 | R | 定义 invocation 作用域、canonical 归一、冲突/重试记录及跨 run/task 隔离。 |
| `L0-D17` | 不完整/不可验证（事实真值校验归属）；直接调用 `L0Recovery.respond` 可接受与 `requested_fact` 无关的 facts；测试无法知道哪一层必须拒绝“事实值漂移/缺失 requested_fact 键”，也容易在两层之间漏掉验证。 | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §6 L0-D17；受影响：CA-05、CA-08、CI-05、CI-13；SCHEMA 说“Runtime 以请求中的 `requested_fact` 作为键，核对真实观察后生成可信事实信封”；CORE02 说 Runtime 比较真实来源和原始值；但 `L0Recovery.respond` 接收任意 `facts`，没有 `requested_fact` 或 `observed_facts` 参数，实际比较在 `role_schema.l0_answer`。 | 接口契约缺失 | G04 | 阻断生产 | A4 证据权限 | R+C | 明确 L0Recovery.respond 是否校验事实观察，并定义 requested_fact 键、比对规则与错误。 |

### 06 l3_composition（22 条）

| 编号 | 问题摘要 | 证据（文件/符号/原文） | 分类 | 同源组 | 优先级 | 归属 | 机制 | 建议处置 |
|---|---|---|---|---|---|---|---|---|
| `L3-D01` | 矛盾/歧义（未验证 L3 DONE 能否作为组合输入）；无法从设计判断组合是否必须拒绝无 `NodeEvidence` 的 L3 输出，还是允许其进入 UNKNOWN 部分结果；不同读法导致 `not_terminal` 测试相反。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D01；受影响：CA-06；设计说 CA-06 拦截“缺证候选”，又说合法节点终态可组合且根未闭合报 UNKNOWN；实现允许仅有 `L3 DONE/PASS`、图未 VERIFIED 的叶作为 legal_terminal（既有测试 `test_composition_wires...` 与新 wired 测试都依赖）。 | 设计矛盾 | G10 | 阻断生产 | A3 状态语义 | R | 明确 L3 DONE/PASS 能否作为组合输入，以及未 VERIFIED 叶只产 UNKNOWN/partial。 |
| `L3-D02` | 矛盾/不完整（取消算哪类终态）；卡住取消后是否应重领、是否应落回流、下游如何区分“局部验证 FAIL”与“未执行取消”；新测试只能锁当前实现报告约定。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D02；受影响：CA-01、CA-06、CI-06、CI-12；取消把 `status='FAILED'` 但 `local_verification=NULL`、无 flowback/round；设计真源未出现取消终态规则。 | 设计矛盾 | G03 | 阻断生产 | A3 状态语义 | R | 在设计真源新增取消状态、可重领性、预算/flowback 与组合终态语义。 |
| `L3-D03` | 矛盾/假定知识（校验责任归属）；无法决定这些字段应由 L3Composition 校验内容/摘要，还是调用方（RecursiveRuntime）负责；测试无法写出独立“伪造 artifact_ref 必须被 L3 拒绝”的预期（现有测试可放合成引用）。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D03；受影响：CA-06、CI-12；设计称来自实际/运行时绑定，但 L3 模块接收字符串引用与 caller 布尔 `local_passed`，未读取 Store 工件内容或校验补丁真实存在；`artifact_refs` 与图 `NodeEvidence.outputs` 的关系直到组合才校验。 | 接口契约缺失 | G10 | 阻断生产 | A4 证据权限 | R | 明确 L3 输入信任边界，区分 Store 自证字段与允许的不透明引用。 |
| `L3-D04` | 不完整（组合输入契约缺失）；独立实现无法按设计构造/核对输入；不同实现对重复 artifact、`extra_inputs`、global_verification 的 `passed` 类型/check_refs 空集、original obligation 匹配键都会给出不同期望，卡住组合正确性验收。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D04；受影响：CA-05；设计只给概念“组合工单有输入工件、图版本、冲突检查、整体验证和结果”，未给这些对象的键、类型、必填、空集合、默认版本规则；实现自定 `_normalize_*`。 | 接口契约缺失 | G10 | 阻断生产 | A2 接口Schema | C | 补组合输入 JSON Schema：字段、必填、空值、默认版本、重复冲突与 extra_inputs。 |
| `L3-D05` | 不完整（组合状态判定表缺失）；无法判定组合 status/responsible/flowback 在未列出组合下应为何值；I4 已实测 requirement flowback 带 global 证据，可能被错误验收为符合设计。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D05；受影响：CA-06、CA-08、CI-12；`root_closed × global provided × global passed × original mapped/closed` 的完整表未写；global fail 与 original fail 同时发生谁优先、gv 无 responsible 时默认责任节点、原始义务匹配失败时 `flow_evidence` 选什么（现取 global check refs）。 | 接口契约缺失 | G10 | 阻断生产 | A3 状态语义 | R+C | 发布 root/global/original 组合状态判定表及 flowback evidence 的条件选择。 |
| `L3-D06` | 不完整（失败分类与责任约定）；无法为未定义 failure_class 写测试；新测试只能锁实现常量 `FAILURE_CLASSES`/`FAILURE_TARGETS`；独立实现可能与设计意图不同。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D06；受影响：CA-04、CA-08、CI-06、CI-12；设计未给出 `behavior\|requirement\|context → L2\|L1\|L0` 的正式枚举与边界（例如“上下文缺口”是否含测试夹具错误、工具失败），未规定组合 global fail 用哪类、`responsible_node_id` 必须为当前节点还是可见祖先/根、failure evidence refs 最少字段。 | 接口契约缺失 | G10 | 重要 | A3 状态语义 | R+C | 定义 failure_class/target 正式枚举、责任节点范围、证据结构与组合失败映射。 |
| `L3-D14` | 不完整/假定知识（原始义务语义）；无法写独立于实现的“原始义务核对”正反例；新测试只使用字符串匹配，不能证明语义正确。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D14；受影响：CA-03、CA-06、CA-08、CI-12；设计未定义原始义务是文本、ID、比例、集合，匹配是否必须精确；未定义未匹配是 FAIL 还是 UNKNOWN、一个原义务跨多节点时如何报告、空列表是否等于无义务核对。 | 接口契约缺失 | G10 | 阻断生产 | A2 接口Schema | R+C | 定义 original_obligations 结构、覆盖判定、多节点聚合、空集与未匹配状态。 |
| `L3-D15` | 不完整（整体验证可信来源）；无法验证“伪造 global passed 或不存在 check_ref”是否应在该层拒绝；CA-06 的独立验证可能被调用方自报穿透；新测试无法写出真实整体验证预期。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D15；受影响：CA-06；设计说“执行整体验证”，实现只记录 caller 的布尔与引用，不验证 ref 是否在 Store 可读、是否由独立检查产生、是否绑定当前工件；组合 `global_passed` 只是 `provided and passed and bool(check_refs)`。 | 接口契约缺失 | G10 | 阻断生产 | A4 证据权限 | R+C | 明确整体验证执行者、check_refs 来源/可读性及 passed/check_refs 条件绑定。 |
| `L3-D16` | 歧义/范围缺口（模型执行 vs 记录接口）；本文件测试只能覆盖记录与组合门禁，不能证明 CI-12 的“FIM/lowering”实际路径；容易被误读为 L3 已实现全量执行。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D16；受影响：CI-12；设计把“L3 实现/FIM”与“确定性 lowering”并列，但未说明 L3Composition 是记录/门禁层还是实际执行层，也未定义 FIM/lowering 工件类型、调用身份与证据格式；本模块完全没有教师/Provider 调用。 | 接口契约缺失 | G10 | 重要 | A3 状态语义 | — | 明确 L3Composition 记录门禁与 FIM/lowering 执行适配器的边界和工件合同。 |
| `L3-D21` | 不完整（BIR/BCS 校验归属）；无法判断直接调用 `claim_implementation` 传任意字符串是否违反 CA-06；本文件测试只能验证引用字符串传递，不能签发语义验收。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D21；受影响：CA-06、CI-08；`l3_composition.py` 不导入冻结 BIR/BCS、不解析 `behavior_ref`、不验证 `behavior_ref` 内容；设计未说明由上游 Runtime/L2 保证还是 L3 必须再验。 | 接口契约缺失 | G01 | 阻断生产 | A4 证据权限 | R | 规定 behavior_ref 必须为冻结校验工件并明确由上游或 L3 复核的职责。 |
| `L3-D22` | 不完整（来源/许可继承字段与验证）；无法写出“来源/许可缺失或污染工件进入 L3 被拒”的测试；CA-07/CA-13 可能只能在上游验证。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D22；受影响：CA-07、CA-13、CI-13；表结构未保存/核对 source_refs、license、contamination、权限来源的继承证明；`authority_ref` 仅为调用方字符串；设计没有定义 L3 层的来源/许可继承检查点。 | 接口契约缺失 | G06 | 阻断生产 | A4 证据权限 | R+C | 定义来源/许可/污染/权限继承的落表或引用及 L3 最小核对字段。 |
| `L3-D07` | 不完整（scope 规则与 OR 组合）；现有 OR 测试与新增 wired/unwired 测试只能锁实现规则；独立验收无法区分“OR 未选中 branch 缺 artifact”是冲突还是允许；可能把 OR 候选误当完成。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D07；受影响：CA-06、CI-05、CI-12；设计未规定：被依赖接线允许的读写共享（producer closure）是否合法；artifact 级 reads/writes 是否并入节点 scope；非选中 OR 替代是否必须有输出 artifact；多个 OR 候选均有证据时组合选谁。实现却强制所有叶 outputs 必须有 artifact，且允许 wired closure 共享。 | 接口契约缺失 | G10 | 阻断生产 | A3 状态语义 | R+C | 明确组合 scope 方程组、OR 未选替代 artifact 义务与条件要求，并补冲突规则。 |
| `L3-D08` | 假定知识/不完整（L3 claim 预算）；无法判断重领预算边界与默认值是否符合设计；本单只能显式传 `max_claims=2` 测边界，不能验证默认 3 的合法性。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D08；受影响：CI-10；设计提到“局部预算/限制重试”，但未定义 `max_claims` 这个每节点版本计数、默认 3、失败/取消是否计入、图修订后是否重置、耗尽时是否应落持久状态/事件；实现自定。 | 可配置工程细节 | G11 | 一般 | 工程细节直接定 | R | 把 L3 claim/retry 预算的计数对象、复位、计入规则、事件与默认值写入配置。 |
| `L3-D09` | 不完整（L3 重试 cause 契约）；无法确定 L3 失败后直接重领是否合法、应引用哪条前轮证据、取消后重试是否需 cause；测试只能锁 NodeRounds 的通用规则。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D09；受影响：CI-06；本模块把 `change_kind/change_ref/feedback_ref` 透传 NodeRounds；新测试发现失败后重领的第二次 L3 提交若无 cause 会被 `RoundCauseRejected` 拒绝，需 `independent_failure`+前轮 validator 引用；设计未写 L3 的 cause 表/是否必须 L2 修订后才可重试。 | 接口契约缺失 | G10 | 重要 | A3 状态语义 | R+C | 写清 L3 重领 cause 枚举、引用目标、与 L2 修订先后及取消后重试条件字段。 |
| `L3-D10` | 不完整/假定知识（失败反馈格式与脱敏算法）；无法写出独立于实现的脱敏边界测试；新测试锁定实现“只保留 observed、命中私有标记丢弃”的启发式，不能证明无任意命名 Oracle 泄露。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D10；受影响：CA-05、CI-05、CI-13；设计只给禁止泄露原则，未定义 L2 可见反馈是完整 facts、仅标量 observed、还是另一 schema；未定义 opaque 句柄格式、允许 key 白名单、私有标记算法（实现用 `expected/oracle/sealed` 子串 + 单标量启发式）。 | 接口契约缺失 | G06 | 重要 | A4 证据权限 | R+C | 定义失败反馈 JSON Schema、允许字段、句柄与脱敏规则，语义泄漏交独立探针。 |
| `L3-D11` | 不完整（拒绝事件策略与事件不可变性）；无法一致断言每个拒绝都有事件，无法验证历史事件不被篡改；测试只能分别断言部分路径（见 I6/I9）。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D11；受影响：CA-01、CA-05、CA-08；实现中部分非法输入落 `L3_REJECTED`/`COMPOSITION_REJECTED`，另一部分直接 `ValueError`（无事件）；`l3_comp_events` 无 append-only 触发器；设计未区分信封级/参数级拒绝，也未规定事件 schema、保留期/防改。 | 接口契约缺失 | G09 | 重要 | A4 证据权限 | R | 定义各入口校验顺序、必须落事件的拒绝、最小字段与事件 append-only 规则。 |
| `L3-D12` | 不完整（组合重放与版本漂移）；无法判断过期组合单是否应返回历史回执、拒绝为 stale，还是要求显式旧 revision；测试很难写出稳定预期。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D12；受影响：CI-14、T8；对同 invocation 已有 PASS 订单，重放时按旧 `existing["graph_revision"]` 重载图并只校验已 graph_verified 的 artifact；若图已修订但调用方省略 `graph_revision`，payload 相同仍返回旧 PASS；设计未规定历史回执幂等与当前版本失效的优先级。 | 接口契约缺失 | G09 | 重要 | A3 状态语义 | R | 明确组合回执历史只读与当前图重验的时间语义及版本漂移拒绝规则。 |
| `L3-D13` | 不完整（存储层准入契约未写）；无法从设计判断仅返回值过滤是否足够，还是必须数据库层拒绝；不同实现可能出现旧记录/测试绕过。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D13；受影响：CI-07、CI-12、CI-13；设计说禁训/禁生产，但未规定是否必须在表内保存列与 `CHECK` 约束/触发器、是否允许历史行迁移；实现用列默认 0 + `CHECK=0` + 返回字典强制 `False`，本单新增测试以直接 SQL 插入 1 验证。 | 接口契约缺失 | G10 | 重要 | A4 证据权限 | R | 规定禁训/禁生产标志在存储写入层强制并规定迁移与导出联动。 |
| `L3-D18` | 不完整（合成引用与真实工件验证边界）；无法从设计写“引用不存在/摘要不匹配/跨任务工件必须被 L3 拒绝”的测试；当前 L3 只检查字符串形状（`behavior_evidence_refs` 等），与 CA-06 有潜在落差。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D18；受影响：CA-06；设计要求交付引用经验证工件，但未规定 L3Composition 是否必须 `store.read` 每个 ref、校验摘要/存在性；现有测试及本单新增测试均使用合成字符串 ref（如 `artifact:a:value`、`validator:fail:*`）。 | 接口契约缺失 | G09 | 阻断生产 | A4 证据权限 | R | 列出 L3 必须读取核验的 ref 类别与存在性/摘要/跨任务校验责任层。 |
| `L3-D19` | 不可验证（语义级泄漏）；无法证明“无私有 Oracle 泄露”在语义层面成立；测试只能放合成标记探针，不能签发 CA-05/CA-06 的隔离通过。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D19；受影响：CA-05、CA-06、CI-05、CI-13；`contains_private_failure_value` 只能识别 key 名含 `expected/oracle/sealed` 的值及其子串；任意键名/编码/改写无法有限成本检测；设计没有有限可判定标准。 | 须集成实验验证 | G06 | 阻断生产 | A4 证据权限 | — | 将语义泄漏归独立审查/受控标记探针，结构层只承诺字段白名单和已知引用防御。 |
| `L3-D20` | 假定知识/魔法数字；无法推导超长/超大/超时边界，也无法判断默认值是否满足真实生产预算；独立实现会选不同常量。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D20；受影响：CA-05、CA-06、CI-10、CI-12；设计未给出领取次数上限、tokens 上限、字符串长度、超时、默认预算数值的来源；实现/测试用固定常数（本单测试显式参数 2/0，未依赖默认 3）。 | 可配置工程细节 | G11 | 一般 | 工程细节直接定 | R | 把限额/默认预算写入配置 Schema 并注明来源与继承，无限制字段显式声明。 |
| `L3-D17` | 歧义（“部分结果或 UNKNOWN”）；无法从设计写出根未闭合时 partial_result 的精确期望；测试只能锁当前结构，可能把实现选择当规范。 | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §5 L3-D17；受影响：CA-01、CA-06、CI-12；“或”未区分：根未闭合是否总为 UNKNOWN、partial_result 本身状态是否可为 PASS/FAIL、partial_result 字段表/分母是什么、terminal/pending 节点如何计算。 | 接口契约缺失 | G03 | 重要 | A2 接口Schema | R+C | 定义根未闭合时状态优先级、partial_result Schema 与 terminal/pending 定义。 |

### 07 node_export（15 条）

| 编号 | 问题摘要 | 证据（文件/符号/原文） | 分类 | 同源组 | 优先级 | 归属 | 机制 | 建议处置 |
|---|---|---|---|---|---|---|---|---|
| `NE:D-01` | 矛盾/语义未定；无法决定“隔离读回”是否允许 `positive_rows` 暴露给调用方，也无法决定 consumer 是否必须因 `training_eligible=False` 返回 0；正式准入与隔离预览混用同一字段名 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-01；受影响：CA-07、CI-07、CI-13；CA-07：“禁训……明确不可作正监督”“正式数据消费、隔离读回与训练效果分别验收”；MODEL §12：“继承上游禁训”；但 RD10 隔离导出的每一行都是 `training_eligible=False`（`BOUNDARY`），`NodeTrainingConsumer.positive_examples()` 仍输出 32 条“正向行”，`test_08` 也锁定这一结果 | 设计矛盾 | G14 | 阻断生产 | A6 训练数据 | R+C | 区分隔离预览与正式训练 scope，并按授权关系约束 positive_rows/training_eligible。 |
| `NE:D-02` | 矛盾/标签映射不完整；合成 UNKNOWN、预算停止、基础设施中断、未检查（validator UNKNOWN）时，无法从设计书推导应使用何标签；现有实现会错误地把它们当失败（I-01），测试无法写设计正确的预期 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-02；受影响：CA-07、CI-07；MODEL §12：“UNKNOWN、未进行检查、预算停止、基础设施故障不作为已判定失败标签”；TASK_QUEUE §2.2：“UNKNOWN 是缺证/未决，和 FAIL 及基础设施中断分别记录”；CA-07/CI-07 未定义 `negative_task_failure`、`negative_local_failure` 等精确标签及优先级；实现 `_finalize_row` 把任意非 PASS task/verdict 归入失败标签 | 设计矛盾 | G14 | 阻断生产 | A6 训练数据 | R+C | 发布标签决策表，区分 pass/fail/unknown/unverified/stopped/interrupted/quarantined。 |
| `NE:D-03` | 不完整（分组键/算法）；无法从设计书构造跨语言/同源异 root 的合法分组测试；当前 5 root→5 group 的样本把“不同 root 必不同组”锁死，可能掩盖同源跨语言泄漏 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-03；受影响：CA-07、CI-07；CI-07：“切分保持同源组隔离”；CA-07：“同一来源或题族跨运行和语言归同一切分组”；实现只有 `return "rd10-group:" + digest(["rd10-root-group-0.1", root_task_id])`，行内没有 source/family/translation lineage | 接口契约缺失 | G15 | 阻断生产 | A6 训练数据 | R | 定义来源、题族、跨语言血缘与连通分量分组键并纳入行/清单。 |
| `NE:D-04` | 不完整（角色监督行 schema）；测试无法仅靠设计书推导“合法 L2 输入结构”或“有/无监督条件”的精确判据；现实现 `validate_node_row` 只能检查非空 dict，无法验证角色特定条件；新增测试不得把实现 schema 当设计真源 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-04；受影响：CA-07；CA-07 只要求每行标明角色及监督条件；TASK_QUEUE §2.2 只列出 role/round/attempt/invocation/candidate/input/output/feedback/validator；具体 `rd10-node-view-0.1` 字段、`input` 结构、`validator.kind`、`row_kind`、`ROW_LABELS` 只在实现/RD10 历史文档中 | 接口契约缺失 | G14 | 阻断生产 | A6 训练数据 | C | 发布版本化导出行 Schema、角色必填字段、标签枚举及参考验证器。 |
| `NE:D-05` | 不完整（反馈链规则）；无法写完整反馈链非法矩阵；当前 L2 round 1 带反馈仍可被消费为正向，L3 只检查“任一 L2 validator”即可通过（I-07） | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-05；受影响：CA-04、CA-07、CI-06、CI-07；MODEL §3.1：“同节点旧版本输出、真实检查/失败反馈、当时有效条件”；TASK_QUEUE：“前一轮 feedback”；未定义 L3 是否可引用同节点任意更早 L2 validator、L2 是否必须紧邻 `round-1`、首轮是否禁止 `feedback_ref`、`change_kind` 是否须与反馈类型一致；实现对此只做部分检查 | 接口契约缺失 | G14 | 阻断生产 | A6 训练数据 | R+C | 定义反馈引用允许集合、严格前驱/同节点/同 run 条件与首轮禁止反馈。 |
| `NE:D-06` | 不完整（泄漏扫描契约）；无法决定含引号/换行 token 的必拒性（现漏检 I-05），也无法判定不传 `forbidden_tokens` 的导出能否被 consumer 当作有效；测试只能锁实现细节 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-06；受影响：CA-05、CA-07、CI-13；CA-05 要求导出输入无审查端标记；CA-07 要求泄漏行明确非正；未定义扫描范围（哪些字段/是否 manifest）、token 匹配规范化（canonical 转义/大小写/多行）、任务专属与 `*` 的并集语义、L3 output 默认跳过、无 token 时 `NOT_RUN` 是否允许消费 | 接口契约缺失 | G06 | 阻断生产 | A4 证据权限 | R | 明确扫描字段/规范化/通配符/manifest 范围及 NOT_RUN 对消费的强制拒绝。 |
| `NE:D-07` | 不完整（保留行 vs 排除记录）；`reconcile_with_store` 未把 `l0_rec_steps`、`l1_decomp_feedback`、`l3_comp_flows` 纳入配对，额外 run 也不改 `ok`（I-04）；CA-08 的“未解释孤儿=0”无法由当前输出机械判定 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-07；受影响：CA-08；CA-08 要“每个候选动作计算应出行、隔离行或无资格理由”；TASK_QUEUE §4.1 要导出/消费/Trace 对账；RD10 对有问题的行保留 `quarantine` 行，role/1 诊断把缺失调用放 `excluded_calls`；未规定两种记录的统一 schema、分母口径和孤立/额外 run 的 `ok` 规则 | 接口契约缺失 | G14 | 阻断生产 | A6 训练数据 | R | 统一 row/exclusion Schema、分母表与 ok 公式，把额外 run 与孤儿纳入失败。 |
| `NE:D-08` | 不完整（幂等/重复/部分失败）；当前重复行只在 consumer 报 invalid，`consume_rows` 仍输出重复正行（I-03）；RD10 exporter 不校验行、先写 nodes 后写 manifest、leak FAIL 仍落盘（I-08）；测试只能逆推实现行为 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-08；受影响：CA-08、T8；T8：“回放幂等且无重复导出”；CA-08：“重跑分开保存，旧行保留原判定”；未定义重复行的拒绝层（export/consumer）、`export_id` 组成、目标已存在时的契约、manifest/节点文件写入原子性、`leak_check=FAIL` 是否写出 | 接口契约缺失 | G14 | 阻断生产 | A6 训练数据 | R | 规定 export_id 唯一性、重复/损坏 fail-closed 及临时目录原子发布流程。 |
| `NE:D-09` | 不完整（版本选择器）；未知/混合版本 trace 无法从设计书判定应拒绝、隔离还是按旧解析器读取；诊断导出可把 `minari.role/other` 当当前行导出（I-06） | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-09；受影响：CA-07、CA-08、CI-09、CI-13；SCHEMA：“按轨迹入口及显式版本选择解析器，无需迁移 SQLite 表、篡改原判定或反向猜测缺失信息”；未给出支持的 `schema`/`VERSION` 集合、未知版本策略、RD09/EXP10 与 minari.role/1 的映射表；实现只记录 `raw["schema"]` 不校验 | 接口契约缺失 | G15 | 阻断生产 | A6 训练数据 | R | 给出显式版本注册表、未知/混合版本拒绝或隔离策略及测试向量。 |
| `NE:D-10` | 不完整（来源/权限/许可/污染继承）；无法从导出文件判定某行是否继承上游禁止训练/许可/污染/权限限制；boundary 三 false 不能替代来源与许可审核；H1–H20 保留集也没有可机械核查字段 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-10；受影响：CA-07、CI-13；TASK_QUEUE：“上下游继承真实 source_refs、许可、污染、权限和禁训决议；工具结果不自行赋权，真实执行/评价独立”；CA-07 要求消费者按原准入与角色证据过滤；当前行字段只有 `source_store/run_id/root_task_id`，无 source_refs/license/permissions/contamination/allowed-set 字段，consumer 也未验证这些 | 接口契约缺失 | G06 | 阻断生产 | A6 训练数据 | R+C | 规定导出行的来源/许可/权限/污染/禁训继承字段与逐行消费门禁。 |
| `NE:D-11` | 不完整（L0 统一行映射）；无法判断 L0 正例缺少 round/attempt/candidate 是否满足 CA-07；参考消费者无法统一按“角色×轮次”核对 L0；测试只能接受当前 null/合成引用 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-11；受影响：CA-07；TASK_QUEUE 要求每行记录 role、round/attempt、invocation/candidate、input/output、前轮 feedback、validator 证据；RD10 报告承认 L0 三表无 round/attempt/validator 列，导出 `round=null`、`attempt=null`、合成 `l0_rec_steps:<id>`；核心设计未定义 L0 例外 | 接口契约缺失 | G14 | 重要 | A6 训练数据 | R+C | 为 L0 定义专用轮次/证据映射，明确不可得字段原因及条件空值。 |
| `NE:D-12` | 不完整/歧义（实际可见输入的行形状）；不同导出路径的 `input` 形状不同，consumer/训练器无法从设计书写通用可见性/掩码校验；无法判断 `system` 是否进入监督/损失掩码；测试只能逐路径锁实现形状 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-12；受影响：CA-08；TASK_QUEUE：“记录实际发送内容或可重放引用”“输入只含当时可见事实”；MODEL §3.1 记 $x_{n,ell,k}$ 为实际可见输入；未定义导出 `input` 应包含 system prompt、工具列表、metadata 还是仅 visible；RD10 用 `{"system","visible"}`，L0 用 `{"request","steps"}`，role/1 诊断直接用 request artifact | 接口契约缺失 | G14 | 阻断生产 | A6 训练数据 | R+C | 定义各层 input 规范结构、模型可见字段、审计 metadata 与监督/损失掩码。 |
| `NE:D-13` | 歧义（切分策略）；无法从设计书判断全落 train 是否合格、hash 10 桶是否允许、重跑同源是否分到 test/validation、组冲突时是否重分；测试只能锁实现 magic numbers | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-13；受影响：CA-07、CI-07；CA-07 只要求同源组隔离；实现 `split_for_group` 用 `digest(["rd10-split-0.1", group_id])[:8] % 10`，0→test、1→validation、其余→train；当前 5 组全落 train；设计未定义切分名称、比例、哈希、种子、组重分配 | 可配置工程细节 | G15 | 重要 | A6 训练数据 | R | 定义 split 枚举、比例/最少样本、确定性种子与组冲突重分配审计。 |
| `NE:D-14` | 假定知识（魔法常量/格式）；独立实现者只读设计书无法生成兼容文件/验证摘要；测试断言 46/32/14 等固定夹具数字时容易把历史数据分布误当设计不变量 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-14；受影响：CA-07、CA-08、CI-07、CI-08；核心文档未定义 `SCHEMA_VERSION="rd10-node-view-0.1"`、`EXPORT_SCHEMA_VERSION="rd10-node-export-0.1"`、`ROW_LABELS`、`rd10-group:`/`rd10-split-0.1`、canonical JSON/digest 算法、artifact `artifacts/<64hex>.json` 路径、`minari.role/1` 行 schema 到 `rd10-node-view-0.1` 的映射；实现/测试必须依赖这些 | 可配置工程细节 | G15 | 一般 | 工程细节直接定 | — | 将版本常量、标签枚举、摘要算法与路径写入版本化导出规范。 |
| `NE:D-15` | 不可验证（范围）；无法用本文件单测写出 CA-07 正式消费、CA-08 全量轨迹、CA-09 独立变异、CA-10 训练效果结论；若把 46/32/14 的绿色结果写成核心验收通过会越权 | reports/data_factory/TEST_AUDIT_node_export_20261231.md §6 D-15；受影响：CA-07、CA-08、CA-09、CA-10、CI-07、CI-13；CA-07 要“逐行对账”“正式数据消费、隔离读回与训练效果分别验收”；CA-08 要“未解释孤儿…均为 0”；CA-09 要独立审查者固定变异/阈值；CA-10 要真实学生训练/预算/设备对照。当前 `node_export` 单测只验证固定 RD10 46 行与合成局部夹具，不能证明任意真实轨迹的 0 孤儿、跨语言题族归组或学生训练增益 | 须集成实验验证 | G14 | 重要 | A6 训练数据 | — | 把 CA-07/08/09/10 留给独立 Store 复核、独立变异与真实训练实验。 |

## 同源合并组索引（合并但保留映射）

合并只共享议题与处置批次，**原始编号逐条保留**；每条仍在上表单独给出优先级、归属和处置。

| 组 | 主题 | 条数 | 阻断数 | 成员（原号） |
|---|---|---:|---:|---|
| G01 | 行为语义与 BIR/BCS 校验/关闭门禁 | 7 | 6 | RR:D-01、RR:D-07、RR:D-16、R-D01、L2-D02、L2-D07、L3-D21 |
| G02 | 动作/字段 Schema 与适配边界 | 10 | 1 | RR:D-13、R-D02、R-D07、R-D09、R-D10、L1-D04、L2-D01、L2-D04、L2-D05、L2-D14 |
| G03 | 停止/中断/取消/终态与部分结果 | 12 | 8 | RR:D-02、RR:D-04、RR:D-08、RR:D-15、L2-D03、L2-D06、L2-D13、L0-D04、L0-D06、L0-D13、L3-D02、L3-D17 |
| G04 | L0 事实、观察、来源与初始可用性 | 12 | 6 | RR:D-03、RR:D-09、R-D08、R-D13、L0-D01、L0-D02、L0-D07、L0-D08、L0-D10、L0-D11、L0-D14、L0-D17 |
| G05 | 缺口阶段、队列、反馈、版本与幂等 | 9 | 0 | L1-D05、L2-D08、L2-D09、L2-D17、L0-D03、L0-D05、L0-D12、L0-D15、L0-D16 |
| G06 | 可见性、权限、来源许可继承与泄漏 | 10 | 7 | RR:D-10、RR:D-17、L1-D16、L2-D10、L2-D19、L3-D22、L3-D10、L3-D19、NE:D-06、NE:D-10 |
| G07 | Primitive 候选白名单与版本 | 2 | 2 | RR:D-11、L2-D11 |
| G08 | L1 分解、修订、原子性与 OR | 12 | 6 | RR:D-12、R-D03、R-D04、R-D05、R-D06、L1-D02、L1-D03、L1-D08、L1-D10、L1-D13、L1-D14、L2-D18 |
| G09 | 拒绝事件、工件物化与提案/回执因果绑定 | 10 | 5 | L1-D01、L1-D09、L1-D11、L1-D12、L1-D17、L2-D12、L2-D16、L3-D11、L3-D12、L3-D18 |
| G10 | L3 组合输入、失败分类、整体验证与责任定位 | 11 | 7 | L3-D01、L3-D03、L3-D04、L3-D05、L3-D06、L3-D14、L3-D15、L3-D16、L3-D07、L3-D09、L3-D13 |
| G11 | 预算、限额、默认值与事务边界 | 8 | 0 | RR:D-05、RR:D-06、RR:D-14、L1-D06、L1-D07、L2-D15、L3-D08、L3-D20 |
| G12 | Schema 规范化、版本、canonical/摘要格式 | 5 | 0 | R-D11、R-D12、R-D15、R-D16、L0-D09 |
| G13 | 方法/使用声明的可验证性与集成实验 | 2 | 0 | R-D14、L1-D15 |
| G14 | 导出行、标签、消费、幂等与训练范围 | 9 | 7 | NE:D-01、NE:D-02、NE:D-04、NE:D-05、NE:D-07、NE:D-08、NE:D-11、NE:D-12、NE:D-15 |
| G15 | 导出血缘、版本、切分与格式常量 | 4 | 2 | NE:D-03、NE:D-09、NE:D-13、NE:D-14 |

## 机制原则的可执行落点

- **R（交 Runtime / 默认机制）**：优先把权限过滤、预算/限额、状态迁移、版本失效、幂等去重、来源继承、工件/摘要校验、默认分派等确定性规则放 Runtime；默认值只作为可配置安全默认，不得让模型自报成功或让调用方替代门禁。
- **C（Schema 条件必填）**：动作/模式/轮次/状态驱动的可选字段，使用 JSON Schema 的条件分支表达；例如 `behavior+implement` 的字段组合、`typed_hole`/`stop` 的载荷、`PASS` 的 `evidence_ref`、`L0` outcome 对应的 `artifact_refs/tool_ref/authorization_ref`、`feedback_ref` 仅后轮必填、`check_refs` 仅整体验证时必填等。Schema 只表达可局部判定的条件，跨实体状态仍由 Runtime 复核。

## 实现-设计不一致矩阵（44 项口径 + 1 项观察）

### 44 项口径对账

| 来源 | 审查表实列 | 本矩阵计数 | 对账 |
|---|---:|---:|---|
| recursive_runtime §5 | 3 | 3 | `RR-I01..I03` |
| role_schema §5 | 3 | 3 | `RS-I01..RS-I03` |
| l1_decomposer §5 | 6 | 6 | `L1-I01..L1-I06` |
| l2_reasoner §5 | 10 | 10 | 计入 `L2-I10`，修正总报告/该单结论“9 项”的漏计 |
| l0_recovery §5 | 4 | 4 | `L0-I01..L0-I04` |
| l3_composition §4 | 11 | 10 | `I7` 自述“非设计反例”，列为观察、不计 44 |
| node_export §5 | 8 | 8 | `NE-I01..NE-I08` |
| **合计** | **45** | **44** | 逐条不漏；观察项单列 |

### 严重度 / 归属 / 机制统计（44 项口径）

| 维度 | 分布 |
|---|---|
| 严重度 | 无法追溯 27、污染训练素材 12、一般 5 |
| 归属 B1–B4 | B1 8、B2 13、B3 15、B4 8 |
| 机制标记 | R 36、R+C 5、C 3 |

> 严重度定义：**污染训练素材** = 可产生错误正监督、错误负标签、重复/泄漏/越权来源进入训练；**无法追溯** = 证据、事件、工件、幂等或版本链无法对账；**一般** = 不直接破坏训练或审计正确性的局部实现问题。

| 编号 | 实现/设计证据（文件/符号/原文） | 归属 | 严重度 | 机制 | 建议处置 |
|---|---|---|---|---|---|
| `RR-I01` | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §5；`recursive_runtime.py::RecursiveRuntime._implement`：`for check in checks.values(): self.store.read(check["evidence_ref"])` 未捕获异常；CA-06 原文：“缺证候选被拦截”。 | B3 | 无法追溯 | R | 把 L3 证据读取统一映射为可审计拒绝并落 REJECTED/TASK_TERMINAL。 |
| `RR-I02` | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §5；`RecursiveRuntime._implement` 先 `submit_implementation`，后检查 `if ref != artifact_ref`；CI-12 原文：“目标、证据、责任、产物四项守恒”。 | B2 | 污染训练素材 | R | 在提交终态前校验输出身份，不匹配时把 L3 work 标为失败/取消。 |
| `RR-I03` | reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md §5；`RecursiveRuntime._root_interaction` 先置 `visible["tools"] = ["project_artifact", ...]`；CORE02 L0 原文：“授权工具选择由同一读范围和显式注册的授权记录共同约束”。 | B3 | 一般 | R | 按 node.scope.reads 过滤可见工具，或在权限矩阵中明确列出但拒读规则。 |
| `RS-I01` | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §5；`role_schema.py::decomposition_proposal`：`purpose: "Consume the declared inherited input."` 与 `witnessed[0]`；SCHEMA 原文：“`purpose` 模型填”。 | B1 | 无法追溯 | R+C | 去掉伪造语义文本，改为显式输入字段或明确的 Runtime 默认规则并测试确定性。 |
| `RS-I02` | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §5；`role_schema.py::decomposition_proposal`：`if graph.children_of(parent.node_id): raise ValueError(...)`；CI-02 原文：“可重新领取非原子节点并按反馈修订”。 | B1 | 一般 | R | 明确 role/1 修订与 OR 表达路径并扩展适配器，保留旧 wire 回归。 |
| `RS-I03` | reports/data_factory/TEST_AUDIT_role_schema_20261231.md §5；`role_schema.py::decomposition_proposal`/`l2_output` 只做部分规范化；CORE02 原文：“全部原义务和子节点须被覆盖”。 | B1 | 无法追溯 | R | 规范“适配器后必须过 Runtime 门禁”或前移全部结构校验，补端到端负例。 |
| `L1-I01` | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §5；`l1_decomposer.py::L1Decomposer.submit`：`request.pop("proposal")`，注释“Keep its fingerprint only.”；CA-08 原文：“已接受和被拒绝的提案均可查”。 | B3 | 无法追溯 | R | 保存受控隔离/脱敏 rejected 提案工件，支持按权限审计重放。 |
| `L1-I02` | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §5；`l1_decomposer.py::L1Decomposer._apply`：`ref = "l1-decomp:" + digest([self.run_id, invocation_id])`，未调用 `Store.artifact`；CA-08 原文：“缺失原始工件或消费者证据即未证实”。 | B3 | 无法追溯 | R | 把规范化请求、输出和 validator 物化为可读 Store 工件并让 refs 指向摘要。 |
| `L1-I03` | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §5；`l1_decomposer.py::L1Decomposer.record_feedback` 先调 `_current(expected_revision)` 后查 `_feedback`；CI-09 原文：“重放去重”。 | B2 | 无法追溯 | R | 先按 `(run_id, ref)` 判幂等/冲突，再对新 ref 检查当前 revision。 |
| `L1-I04` | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §5；`l1_decomposer.py::L1Decomposer.apply_local` 只查 `intent["status"] != "PROPOSED"`，不比对 proposal；CA-03 原文：“每条业务边确认首次引入来自实际 L1/L2 结构提案”。 | B1 | 无法追溯 | R | 在回执保存提案摘要/output_ref，apply_local 等值校验后才改图。 |
| `L1-I05` | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §5；`NodeRounds._budget_rejection` 的 `status=STOPPED_BUDGET` 写入随后被 `ROLLBACK TO proposal`；T7 原文：“保留穷尽原因”。 | B2 | 无法追溯 | R | 把预算/拒绝事件放在独立提交事务，或明确 ACTIVE+remaining=0 唯一口径。 |
| `L1-I06` | reports/data_factory/TEST_AUDIT_l1_decomposer_20261231.md §5；`l1_decomposer.py::L1Decomposer._apply` 构造 `feedback_ref=(feedback_ref if previous_round and feedback_ref in previous_round["validator_refs"] else None)`；P0 原文：“前一轮 feedback”。 | B3 | 无法追溯 | R | 明确 feedback_ref 语义，并在采纳外部反馈时绑定 feedback_cause_ref。 |
| `L2-I01` | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §5；`l2_reasoner.py::_validate_output` 仅要求 dict，`L2Reasoner.submit` 不调用冻结校验；CI-08/CA-06 原文：“用冻结校验器检查授权和语义”。 | B1 | 污染训练素材 | R | 在 L2 提交门禁拒绝无可信语义校验证据的 dict behavior，或强制 Runtime/validator 绑定。 |
| `L2-I02` | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §5；`l2_reasoner.py::_admit` 非递归无 PASS 时 `L2Rejected`，递归时 `close = verdicts == {"PASS"} and ...` 静默降级；SCHEMA 原文：“Runtime 只在…门禁全部通过后关闭”。 | B2 | 无法追溯 | R | 统一两模式的 close 拒绝/降级规则并记录原因，不允许静默改写调用请求。 |
| `L2-I03` | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §5；`l2_reasoner.py::_feedback` 递归模式重建 `visible["checks"]` 仅含 `verdict`/`evidence_ref`，丢 `observation`；CA-04/T6 原文：“实际诊断回送 L2”。 | B3 | 无法追溯 | R+C | 定义反馈可见 schema，保留可公开诊断或要求模型可解析的工件引用。 |
| `L2-I04` | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §5；`l2_reasoner.py::_feedback` 在 `request["revision"] < graph.revision` 时直接给 `gap_expired`，不查旧 L0 是否已结算；T8 原文：“精确唤醒”。 | B2 | 无法追溯 | R | 只允许已 ABANDONED/结算的过期缺口进入 gap_expired，其余拒绝或等待。 |
| `L2-I05` | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §5；`l2_reasoner.py::_validate_output` 对 `parts` 仅处理字段名，非法 parts 可被 `_admit` 记为 PROPOSED；CORE02 原文：“可用 `parts` 显式声明多个局部责任、检查和端口连线”。 | B1 | 无法追溯 | C | 在 L2 或统一入口校验 parts 契约并拒绝非法结构，明确旧模式策略。 |
| `L2-I06` | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §5；`l2_reasoner.py::_feedback` 对 `prev["role"] == "L1"` 返回 `{"reason": "local child results are ready"}`，不读取提案/检查；CORE02 原文：“附上绑定该版本的局部提案及独立检查”。 | B3 | 无法追溯 | R | 定义 L1→L2 反馈载荷与绑定校验，不生成脱离工件的合成原因。 |
| `L2-I07` | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §5；`l2_reasoner.py::closure_choices` 用 `next(child for child in duty.children if evidence_for(child) is not None)`；P0 原文：“互斥候选为 OR”。 | B2 | 污染训练素材 | R | 由 Runtime 校验 OR 恰好一个已选替代，多证据时显式拒绝并保留历史候选。 |
| `L2-I08` | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §5；`l2_reasoner.py::_projection` 合成 `["l2_structure"]`，`_local_text` 使用 `len(item) >= 8`；SCHEMA 未列合成检查名/阈值。 | B3 | 一般 | R | 移除无契约合成检查名，并明示结构化防御与魔法阈值或改为配置。 |
| `L2-I09` | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §5；`l2_reasoner.py::_claimed_gap_work` 额外要求 `node_queue_nodes`/`node_queue_work` 均 `CLAIMED`；设计仅要求绑定 task/node/work/revision。 | B2 | 一般 | R | 明确该门禁仅 legacy 或上升为通用调度前置条件，支持替代队列。 |
| `L2-I10` | reports/data_factory/TEST_AUDIT_l2_reasoner_20261231.md §5；`l2_reasoner.py::project`/`submit` 空白 task/node 在事务前抛 `L2Rejected` 且不落事件；CA-01/CA-08 原文：“每项有入场、决策与验证事件”。 | B3 | 无法追溯 | R | 区分信封级无效请求与已绑定 invocation 拒绝，统一事件落点与字段。 |
| `L0-I01` | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §5；`l0_recovery.py::_validate_response` 直接 `_source_refs(source_refs)` 未校验属于已记录步骤；SCHEMA L0 原文：“回包无权编造工件来源”。 | B3 | 污染训练素材 | R | 响应来源必须是已记录步骤来源子集，否则拒绝且不得封装事实。 |
| `L0-I02` | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §5；`l0_recovery.py::_validate_response` 对无工具来源允许任意 license/permissions；SCHEMA L0 原文：“`source_metadata` 由 `_inherit_source_metadata` 继承”。 | B3 | 污染训练素材 | R | 仅允许继承自调查步骤的 metadata 投影，忽略/拒绝调用方新增许可与权限。 |
| `L0-I03` | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §5；`l0_recovery.py::L0Recovery.abandon` 先提交 ABANDONED，后 `queue.retry` 因 `claimCount >= max_claims` 抛错，节点停留 `FAILED_RETRYABLE`。 | B2 | 无法追溯 | R | 把请求结算与队列迁移纳入补偿事务，耗尽时安全转有原因终态。 |
| `L0-I04` | reports/data_factory/TEST_AUDIT_l0_recovery_20261231.md §5；`l0_recovery.py::SCHEMA` request 状态仅 `WAITING/WOKEN`，`abandon` 只写侧表，`node_export._l0_rows` 读原始列仍见 `WAITING`；CA-01/07/08。 | B3 | 无法追溯 | R | 采用单一权威状态列或在导出层显式解析 ABANDONED 并区分原因。 |
| `L3-I01` | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`l3_composition.py::L3Composition._claim_matches` 只查 `existing["behavior_verified"] is True`，不比较调用方 `behavior_verified`；CI-09/T8 重放一致。 | B2 | 无法追溯 | R | 幂等匹配纳入 behavior_verified 或显式声明幂等仅看已记录 payload。 |
| `L3-I02` | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`L3Composition.submit_implementation` 终态匹配未比较 `tokens_used`；CI-06/P0 要求记录真实 Token 并区分尝试。 | B2 | 无法追溯 | R | 把 tokens_used 与全部可回溯字段纳入重放冲突比对。 |
| `L3-I03` | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`L3Composition.submit_implementation` 提交前不再查 `graph.evidence_for(node_id) is None`；CI-12/CA-06 要求只实现未验证局部行为。 | B2 | 污染训练素材 | R | submit 时复核节点仍未验证，冲突则拒绝而非写 DONE/PASS。 |
| `L3-I04` | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`L3Composition._create_order_in_tx` 的 requirement flowback 复用 `global_verification["check_refs"]`；P0 §2.1 原文：“失败定位责任节点并回流”。 | B3 | 无法追溯 | R+C | 按失败类型选择并持久化未满足原始义务证据，定义条件必填证据字段。 |
| `L3-I05` | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`L3Composition.submit_implementation` 在 L3 SQLite 事务前调用 `self.rounds.submit(...)`；CI-09/CA-05 要求无孤儿与重复提交。 | B2 | 无法追溯 | R | 将轮次与 L3 行放入同一事务/补偿协议，并测并发 cancel/submit。 |
| `L3-I06` | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`L3Composition.submit_implementation` 混用 `reject()` 落 `L3_REJECTED` 与裸 `raise ValueError`；CA-01/CA-08 要求拒绝可查。 | B3 | 无法追溯 | R | 定义信封级与参数级拒绝边界并统一持久拒绝事件。 |
| `L3-I08` | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`L3Composition.create_composition_order` 不在结果返回 `extra_inputs`；`_normalize_artifact` 对完全相同 `(node_id, port)` 静默 `continue`。 | B1 | 一般 | C | 定义 extra_inputs 语义/回显及重复 artifact 的拒绝或合并条件。 |
| `L3-I09` | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`SCHEMA` 的 `l3_comp_events` 仅建表/index，无 `no_update`/`no_delete` 触发器；CI-09/CA-08 要求历史可追溯。 | B3 | 无法追溯 | R | 为 L3 事件添加 append-only 触发器，或明确保留期与清理审计契约。 |
| `L3-I10` | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`L3Composition.cancel_implementation` 仅 CLAIMED 可取消，写 `status="FAILED"`、`local_verification=NULL`、无 flowback/round。 | B2 | 无法追溯 | R | 新增显式取消状态或固定 FAILED+NULL 语义、flowback 与下游解释。 |
| `L3-I11` | reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`L3Composition._normalize_artifact`/`_normalize_global_verification`/`_normalize_original_obligations` 是唯一输入契约；设计未定义键、类型与空集语义。 | B1 | 无法追溯 | C | 把组合输入规范化为版本化 JSON Schema，并据此补独立实现测试。 |
| `NE-I01` | reports/data_factory/TEST_AUDIT_node_export_20261231.md §5；`node_export.py::_finalize_row`：`elif task_outcome != "PASS": label = "negative_task_failure"`；MODEL §12 原文：“UNKNOWN、未进行检查、预算停止、基础设施故障不作为已判定失败标签”。 | B4 | 污染训练素材 | R+C | 按标签决策表区分失败、未决、未验证、预算停止与中断，禁止一律负标签。 |
| `NE-I02` | reports/data_factory/TEST_AUDIT_node_export_20261231.md §5；`node_export.py::group_id_for`：`digest(["rd10-root-group-0.1", root_task_id])`；CA-07 原文：“同一来源或题族跨运行和语言归同一切分组”。 | B4 | 污染训练素材 | R | 引入 source/family/language lineage 并以连通分量生成组键。 |
| `NE-I03` | reports/data_factory/TEST_AUDIT_node_export_20261231.md §5；`node_export.py::consume_rows` 直接追加 positive，`positive_examples()` 不检查 `validation["ok"]`；CA-05 原文：“重复训练行允许数为 0”。 | B4 | 污染训练素材 | R | 重复/无效校验时默认不产出 positive_examples，并强制 fail-closed。 |
| `NE-I04` | reports/data_factory/TEST_AUDIT_node_export_20261231.md §5；`node_export.py::reconcile_with_store` 中 `extra_run_ids_in_export` 不影响 `ok`，且未配对 `l0_rec_steps`/`l1_decomp_feedback`/`l3_comp_flows`；CA-08。 | B4 | 无法追溯 | R | 把额外 run 纳入 ok=False，并补全三类表与分母/逐项检查。 |
| `NE-I05` | reports/data_factory/TEST_AUDIT_node_export_20261231.md §5；`node_export.py::leak_scan` 对 `canonical(scrubbed)` 做原 token 子串匹配；CI-13/CA-05 要求导出输入泄漏 0。 | B4 | 污染训练素材 | R | 对解码/未转义文本双重扫描并覆盖 manifest、引号、换行反例。 |
| `NE-I06` | reports/data_factory/TEST_AUDIT_node_export_20261231.md §5；`node_export.py::export_recursive_diagnostics` 只记录 `"adapter": raw["schema"]`，不校验兼容性；SCHEMA 原文：“按轨迹入口及显式版本选择解析器”。 | B4 | 无法追溯 | R | 建立显式版本注册表，未知/混合版本拒绝或隔离而非按当前行导出。 |
| `NE-I07` | reports/data_factory/TEST_AUDIT_node_export_20261231.md §5；`node_export.py::validate_node_row` 允许 L3 round/attempt=0、label/positive 不一致；`consume_rows` 接受 L2 round 1 带反馈；MODEL §3.1 首轮初始。 | B4 | 污染训练素材 | R+C | 补正整数、label↔positive 双向约束与首轮禁反馈条件校验。 |
| `NE-I08` | reports/data_factory/TEST_AUDIT_node_export_20261231.md §5；`node_export.py::export_node_views` 先写 `nodes.jsonl` 后写 manifest，未逐行 validate，`leak_scan` FAIL 仍落盘；CA-05/CA-07/CA-08。 | B4 | 污染训练素材 | R | 先构造/校验全部行与 manifest，leak PASS 后临时目录原子发布或整体隔离拒绝。 |

**不计入 44 的观察项（保留编号，不丢项）：**

- `L3-I07`（一般）：reports/data_factory/TEST_AUDIT_l3_composition_20261231.md §4；`L3Composition._claim_in_tx` 的 `if not node.verification_conditions` 与 `submit_implementation` 的 `if unauthorized:` 在当前公开 API 不可达；报告自述“属于实现冗余守卫，非设计反例”。 处置：保留防御时注明不可达原因；本项不计入 44 项设计不一致。

## 完整性自检与未验证范围

- 设计问题：保留原号并以源报告作用域消歧后共 123 个唯一编号，7 个源报告计数分别为 17/16/17/19/17/22/15，合计 123；每条均有分类、同源组、优先级、归属、机制标记与处置。
- 同源组：15 组，成员并集恰好等于 123 个编号；组内合并映射见“同源合并组索引”。
- 实现-设计不一致：实列 45 个标识；按 44 项任务口径计入 44（含 `L2-I10`，不含 `L3-I7`），并保留 `L3-I7` 观察行，无遗漏编号。
- **未验证范围：** 本单只产出分诊矩阵，未改设计书/代码/配置，未运行单测、全量双模、D1/D2 或冻结审计；分诊结论不构成 CA-01..CA-10 通过、正式生产或训练准入。B1–B4 展开为本报告为可执行分诊而固定的口径，若主队列另有定义需整体重映射。

## 依据文件

- `reports/data_factory/TEST_AUDIT_SUMMARY_20261231.md`
- 七份 `reports/data_factory/TEST_AUDIT_*_20261231.md`
- `docs/research/CORE_INVARIANTS.md`（CI-01..CI-14）
- `docs/research/CORE_ACCEPTANCE.md`（CA-01..CA-10、T1–T8）
- `docs/research/CORE02_ROLE_CONTRACT.md`、`docs/research/SCHEMA_RESPONSIBILITY.md`
