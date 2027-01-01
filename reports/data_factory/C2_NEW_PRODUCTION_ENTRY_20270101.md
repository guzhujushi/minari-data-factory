# C2 新生产入口实现

2027-01-01 · 工作区基线 `63f8357` 加 A2–A6、B1–B4、C1 既有未提交改动 · 开发验证使用内存 HTTP 假教师 · 正式生产、正式导出、训练资格保持关闭

**结论。** `ProductionRuntime.start/run` 已将自由拓扑 Runtime 与免费教师 HTTP 接线、模型守卫、资源账、来源审查、Store 和隔离诊断串联。定向探针从正常入口走通了 L2 单节点直入、L1 分出两个有依赖的节点及后续消费。证据等级为开发验证，真实教师执行及 CORE 独立验收未证实。附加深层探针已实际完成 L2 再拆分，根节点因初拆凭证绑定旧图版本而保留 UNKNOWN，C2 未达到深层闭合验收。目标角色接口中缺现行工件或授权的分支按原门禁停止。C4、C5、C6 的接口与落盘位置如下。

## 1. 实现清单和证据

| C1 能力 | 本单 | 文件、符号、原文或证据 |
|---|---|---|
| 1 教师客户端、重试和超时 | 已接通受控入口 | `data_factory/common/client.py::Client.request` 的 `task != "recursive_decision"` 约束专用结构请求，沿用 HTTP、状态码退避与超时。`"HTTP attempt outcome unknown"` 已发、未取得响应时关闭本次决策，保留账并禁止自动重发。正常配置需显式开启网络，离线探针只连 `httpx.MockTransport`。 |
| 2 模型守卫 | 已接通 | `recursive_production.py::ProductionRuntime.__init__` 的 `provider_model(provider) != expected_model` 拒绝配置不符；`TeacherCall.accepts_model` 的 `served == self.expected_model` 要求响应精确等值。缺 model、不同 model 都无 DECISION。 |
| 3 并发与分钟速率 | 已接通单请求并发 | `common/client.py::Client.endpoint_slot` 用 `flock(... LOCK_EX ...)` 和持久完成时间设共享最小间隔；同 Store 多 worker 共用 endpoint 锁，`requests_per_minute` 编译到 `60 / requests_per_minute`，并以截止时间约束等待。跨 Store 或主机的共享限流、吞吐和强制中止正在接收的流均未证实。 |
| 4 token 与字节代理 | 已接通两套计量 | `recursive_production.py::reported_usage` 条件 `type(value) is int and value >= 0` 只收响应中的整数；缺失留 null、零保留、字段不足保留原缺口。`recursive_runtime.py::_call` 的 `input_byte_proxy` / `byte_proxy` 单列 UTF-8 规范编码字节，继承 NodeRounds 的内部用量口径。HTTP 请求的 `max_tokens` 只取 provider 的独立输出上限。旧 SQLite NodeRounds 的 token 命名仍为兼容列，诊断以明确字节单位出账。RR:D-05 的可信 tokenizer 和精确输入 token 预留未证实。 |
| 5 预算、额度和重启 | 已接通 | `recursive_production.py::_decide` 调 `ModelBudget.reserve(invocation)`；`common/client.py::Client.request` 的 `INSERT INTO ledger(endpoint,cost,kind)` 与 `HTTP_RESERVED` 同事务；`HTTP_STARTED` / `HTTP_SETTLED` 区分保留额度、已发送、未知响应。字节、模型调用、HTTP 尝试、截止时间分账。额度空后写 `STOPPED_BUDGET`，模型缺证写 `UNKNOWN`，进程中断重启写 `INTERRUPTED`；禁止用这三类记录产生负样本。 |
| 6 同状态多候选 | 转交 C4 | `ProductionRuntime._decide` 中 `candidate_group`、`candidate_batch_ref` 可关联同一调用状态，当前每响应只收一条 choice。未实现采样、选择或重排。 |
| 7 Quality/Alignment 评分与反馈再生成 | 转交 C4 | 同一事件的 `scoring_event_refs` 隔离记录评分引用，当前为空。尚未执行、未选、UNKNOWN 均无负样本。 |
| 8 FIM 补全/修复 | 未接通 | B4 §7 和 C1 §4 #8 的可信 FIM 工件、L3 局检权限、组合与独立根检查尚欠接线；当前入口不注入 implementation runner，禁止将摆设视为 FIM 执行。登记给后续经审定的 C3/D 路径。 |
| 9 Primitive 检索/排序/三值 | 转交 C5 | `ProductionRuntime._decide` 的 `retrieval_evidence_ref` 当前为空。构造入口无 allowlist 参数，不能用名单冒充实际检索。 |
| 10 Primitive 提名、ingest、Review | 转交 C5 | 同一事件的 `nomination_event_refs` 为空。入口无审批、安装、晋升或自动补货调用。 |
| 11 来源许可门禁 | 部分接通 | `ProductionRuntime._source` 的 `"source permission does not match task and content"` 拒绝错任务/内容，`ExclusionTable.matches`、`classify_license` 复用冻结排除表和旧许可标准，`_project_teacher` 按角色、节点资源及上游授予的交集构造权限凭证。已登记许可、污染查验及实际来源随调用和诊断保存。受信操作端提供来源凭证，工件内容经独立 data message 到达有权角色，闭合 role/2 输入独立传输。全域撤权、私有 Oracle 的独立权限矩阵及 FIM/外部澄清完整来源沿袭未证实。 |
| 12 持久化 | 已接通 | `recursive_runtime.py::_start` 将 `route_ref` 和 `ADMITTED` 同事务保存；沿用 `Store.artifact`、NodeQueue/NodeRounds 的图、工单及证据。运行前核对原路由/策略；旧离线 Runtime 拒绝领取该工单。 |
| 13 隔离诊断导出 | 已接通 | `node_export.py::export_recursive_diagnostics` 按持久 `route_ref` 分流。`recursive_production.py::diagnostic_receipt` 逐级核对 `"HTTP request differs from authorized snapshot"` 等关系；导出 route、隔离回执、图摘要、队列状态变化和原始审计件引用。工件原文继续由持有 Store 访问授权的审计域读取；隔离回执不进入训练消费者。 |

`rd09_trial.py::run_trial` 和 `expansion_trial.py::run_trial` 的 `production=True` 在配置、任务构造、教师调用前写隔离拒绝；`BOUNDARY` 明示 `source_kind=fixed_template_control`。保留两入口原有对照用途，历史记录未回填。新入口源只接受 `recursive_runtime`，无从旧 guide/precheck 导入或调用固定角色序列的路径。其他 24 个 C1 入口未改标签。

C6 在 `ROUTE_SCHEMA` 预留并要求 `initial_state`、`entry`、`selection_basis`，`_start` 同事务固化且导出同时带 `execution_path`、`queue_path` 和图版本。当前入口由可信调用方根据已有契约选择。六维分级、L0 建议及 Runtime 裁决全部转交 C6，未加入等级与入口的映射。

## 2. 核心设计和验收

| 不变量 | 接线证据与未证实项 |
|---|---|
| CI-01、CI-11 | `TeacherCall.accepts_model` 区分教师身份与角色。Runtime 和 HTTP 客户端的责任分离落盘。独立学生、引擎异构与 CA-10 排除。 |
| CI-02、CI-03 | `RecursiveRuntime._initial_split/_local_split` 消费原模型动作，`_admit_split` 写 `GRAPH_REVISED`；直入和带依赖树经过正常入口验证。自主性、复杂深层配对、已接纳图目标修订仍需 CA-02/03 独立复核。 |
| CI-04、CI-06 | `step` 根据图、就绪工单与已有事件推进，使用 `STOPPED_BUDGET`、`INTERRUPTED`、`UNKNOWN` 区分资源和证据；已完成子任务的来源和实参可核。目标 L1 契约修订用 `target role projection unavailable` 停止。完整 L3 回流、旧反馈迁移和配对仍未证实，CA-01/04 未签发。 |
| CI-05、CI-10、CI-13 | `_project_teacher` 的 `upstream input permission does not carry to this role` 和 `_validate_route` 的 `missing or incompatible durable route` 先于继续调度。存在超时、权限和重启开发证据，CA-05 的完整权限矩阵、可信 tokenizer、撤权和审查域标记未独立验证。 |
| CI-07、CI-09 | `diagnostic_receipt` 的 `orphaned invocation, response or HTTP attempt`、`runtime return differs from accepted HTTP response` 校验关联；只产 quarantine。CA-07 的训练消费者与 CA-08 的独立原件/覆盖率复核未执行；CA-09 的六项本单变异仅为实现者开发反例。 |
| CI-08、CI-12、CI-14 | `RecursiveRuntime._check_behavior` 仍走 `validate_behavior(..., semantic_kernel=True)`，协议校验及准入门禁不变。直接 L3 实现、完整 FIM、局检/根验收、增量修订和 Primitive 正式准入的 CA-06 路径均未证实。 |

### 对 BIR/BCS 机制的改动

无。BIR v0.2、BCS v0.1、Primitive v0.2、Validator、coverage、冻结排除表与批准机制均未改动。L1 初拆与 L2 目标输入、输出使用 `minari.role/2`，旧 role/1 保留历史/离线入口。L0 已接上绑定事实名的项目工件观察动作，直接纯交互目前缺独立的受信来源与对应角色入口接线；旧澄清 API 在守卫入口明确拒绝，防止以裸 refs 回注。正式生产和导出开关未动，所有本单记录均保持 `training_eligible=false`。

## 3. 待用户决断及转交

- C4 `C1-SCORE-01`（基础设施异常标签），`02`（全 null 评分），`03`（选择权），`04`（UNKNOWN 的评分及偏好资格）。维持 C1 §3 的待裁决记录。
- C5 `C1-PRIM-01`（无受信合同的 UNKNOWN 展示），`02`（reference/formal 区分），`03`（建议与候选资格），`04`（未验证与独立失败），`05`（省略与失败分开）。维持 C1 §3 的待裁决记录。
- `RR:D-03`、`R-D03`、`L3-D14`、`L2-D18`、`L0-D05`、`L3-D06`、`L3-D07`、`R-D06`、`L1-D03`、`NE:D-01`、`NE:D-13` 均沿 B1 §1.1/B4 §7 登记，未采纳建议。C2 的工件上下文只接受受信操作端的逐内容授权，未引入 L2 首轮由 Runtime 自动发布已校验事实的接口。
- 所需后续授权和接线范围：真实教师试跑及预算由 C3 独立决策；目标 L1 修订、L3/FIM、受信澄清回注和正式来源/消费路径需完成门禁后独立验证。本单没有必须借降级通过的设计取舍。

## 4. 验收口径与测试改动

新增 `tests/test_recursive_production.py`。既有测试和断言未改，无跳过或放宽。主探针直接调用 `ProductionRuntime.start/run`，以 `httpx.MockTransport` 回放角色动作并捕获实际 HTTP body。直入 1 节点，第二形状 3 节点、1 条跨节点端口边；子节点实际读取获准上游工件。核对 HTTP 请求/响应、调度 DECISION、持久图和工件、隔离诊断读回。假教师、检查回执和探针使用开发用自造内容，无真实教师调用及保留集输入。

工单仅定向双模，未运行全量、D1/D2 和全量内冻结审计。静态冻结路径对 `HEAD` 的差异为空，`git diff --check` 通过。各变异在独立临时副本施加、逐个恢复，开发工作区保留原有未提交文件。测试结果见末尾计数。

| 变异 | 注入点 | 结果 |
|---|---|---|
| 固定模板混入 | `ProductionRuntime.start` 把旧入口名改作当前入口源 | 判红。两项固定模板准入断言均发现拒绝丢失。 |
| 模型不符仍放行 | `Client.request` 跳过响应身份检查 | 判红。缺 model 和错 model 原应 UNKNOWN，变异后运行得到 VERIFIED。 |
| 字节代理进入真实 token | `TeacherCall.settle_http` 用响应字节生成缺失的 usage | 判红。隔离证据校验拒绝 `provider usage differs from raw response`。 |
| 越权工件进入请求 | `ProductionRuntime._project_teacher` 移除角色/资源判断 | 判红。当前任务收到越权工件，权限探针拦截。 |
| 预算耗尽伪造完成 | `RecursiveRuntime.step` 将保护性停止替换成 VERIFIED | 判红。探针期望 STOPPED_BUDGET，发现伪完成。 |
| 路由依据缺失却继续 | `RecursiveRuntime._start` 省略 ADMITTED 的 route_ref | 判红。守卫在真正派发前拒绝缺少持久路由。 |

恢复核对 SHA-256（临时副本和工作区一致）：`recursive_production.py` 为 `0e80fcfbcf3737a63be6e955146f9eef261477dc605e775ddcaf05eb3f77ba89`，`recursive_runtime.py` 为 `9a7bcebf0f780ee1346e79603d3a0eb98b6249d83a1990c14fb89355ba8b6503`，`common/client.py` 为 `791e31f05cd7f4790bb1d977af3117112776436c4370330b7579f924a47ffa27`。

### 深层闭合阻塞

附加离线探针在既有两形状之外检验模型发起的 L2 再拆分。原始 L2 `propose` 实际引入第三版图，叶和中间节点各自发布独立 PASS 证据，根仍为 UNKNOWN。`data_factory/l2_reasoner.py::L2Reasoner._l1_continuation_feedback` 要求初拆 validator 的 `binding["graph_revision"]` 等于当前全图版本，根调用拒绝为 `L1 feedback validator binding is stale`。守卫入口的 `_l2_visible` 只把 Runtime 已复核的局部 `decomposition_change` 转成 role/2 闭合反馈，该转换已让中间节点实际重入，未将初拆凭证改绑到新图。既有离线 `tests/test_recursive_runtime.py::test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected` 的预期 VERIFIED 也观察到 UNKNOWN。用 `git show HEAD:data_factory/recursive_runtime.py` 仅在测试进程替换 Runtime，保留本工单前已有的 B2–B4 配套模块，同一 f03 仍报 `L1 feedback validator binding is stale`，复现既有接线冲突。

**需用户裁决的交接项。** 在保留精确版本绑定的前提下，须明确局部再拆分后由谁、依据哪些独立证据产生当前根继续执行所需的受信回执，并确定实施归属。现行 B2 L2-I06 要求核对 run/task/node/graph/node_version，本单保留该检查及根 UNKNOWN。受影响的深层根闭合、CA-03/04/06 和 C3 生产验证继续暂停。

补充旧入口回归曾并行运行 `test_recursive_runtime`、`test_node_export`、`test_role_schema`、`test_rd09_trial`、`test_expansion_trial`（同命令也加载当时的 C2 专用测试）。两种模式在历史 f03 出现失败后结束该补充轮次，退出码 130，未计为完成或通过。另以正常模式单独复现 f03，再以基线 Runtime 复现同一拒绝；既有断言保持原样。

## 5. 完成计数

| 指标 | 结果 |
|---|---|
| C1 的 13 项能力 | 接通 7；部分 1（来源许可完整沿袭）；C4 转交 2；C5 转交 2；C6 转交 0（13 项原清单未列入口分级，新增路由留痕契约 1 项，分级/裁决本体转交 C6）；FIM 未接通 1。 |
| 明确隔离的旧模板生产入口 | 2/2（RD-09、EXP-10）；两者生产入口误用均被拒绝并落盘。 |
| 离线主探针 | 2/2 形状通过，5 次假教师调用。四路对账覆盖单节点 L2 直入及带 1 条实质依赖边的三节点图。 |
| 附加深层探针 | 1 次，实际图推进至修订 3，L2 再拆、叶和中间节点均有执行证据；根 UNKNOWN，深层闭合失败，见上节。 |
| 变异 | 6/6 判红，逐字节恢复；权限变异额外复跑定位到两份越权正文进入请求。 |
| 常模和 `-O` 定向 | `test_recursive_production` 各 12/12 通过，skipped=0。后续加入受信局部变更的 role/2 反馈适配后，两个模式分别重跑受影响的两形状对账用例，各 1/1 通过；旧 f03 回归单列失败，补充旧套件未完成。 |
| 正式生产、导出及训练 | 教师真实调用 0；正式生产、正式导出、training_eligible 均为 false；无暂存、提交、推送。 |
| 待裁决 | C1 评分/Primitive 9 条、A 阶段 11 条语义继续登记；新增待明确 1 项，即局部再拆分后的现行根回执责任。 |
